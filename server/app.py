"""HTTP API + dashboard host. Standard library only; bind to localhost and proxy.

Every URL is relative to the page, so the app works under a path prefix such as
``/fsne-app/`` behind ``preview --proxy``.

    GET    /                          dashboard (latest completed run, or ?run=RUN-0001)
    GET    api/runs                   all runs, newest first
    POST   api/runs                   {"label", "archive_previous"} -> new draft run
    PUT    api/runs/<id>/files/<slot> raw body, X-Filename header
    POST   api/runs/<id>/config       {"fsne_month", "label"?} -> month-end configuration (legacy report_date accepted)
    POST   api/runs/<id>/start        queue the run; explicit override_unsettled for a history gap
    GET    api/runs/<id>              one run
    GET    api/runs/<id>/log          pipeline log (text)
    GET    api/runs/<id>/report.xlsx  protected action plan input workbook (action plan page notes pre-filled)
    GET    api/runs/<id>/export.xlsx  global Excel workbook containing every report as a sheet
    GET    api/export.xlsx            global Excel workbook for the bundled sample report
    GET    api/runs/<id>/notes        plans of all pages (each carries its "page") by brand / SKU / town + whether they can change
    POST   api/runs/<id>/notes        {"page": rescue|rebalance|loading-watch (default rescue), "scope", "brand", "material"?, "town"?, "categories", "remarks"}; empty removes
    PUT    api/runs/<id>/action-plan/check  returned workbook -> counts + acceptance token
    POST   api/runs/<id>/action-plan/accept  {"token", "decisions"} -> publish reviewed plan
    GET    api/runs/<id>/settlement-check   month, batches and blank statuses
    POST   api/runs/<id>/settle       confirmed local history export + commit
    POST   api/runs/<id>/reopen       confirmed export removal + dependent invalidation
    POST   api/runs/<id>/discard      delete an unstarted run (failed upload)
    POST   api/runs/<id>/archive      /restore
    GET    api/slots                  the file slots
"""

from __future__ import annotations

import gzip
import io
import json
import logging
import re
import select
import socket
import threading
import time
import zlib
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4

from desktop.contracts import ContractError
from server.boot import BootState, parse_boot_wait
from ui.render import extract_legacy, render, ui_asset
from ui.wire_cache import (
    VALID_SLICE_ENDPOINTS,
    cache_dir_for,
    is_valid,
    read_overview,
    write_wire_cache,
)

from . import global_filters, storage
from . import runs as runs_mod
from .diagnostics import Diagnostics
from .meta import (
    CURRENT_COLS,
    MOVEMENT_METHOD,
    MOVEMENT_SCOPE,
    NOT_ACTIONABLE_COLS,
    POLICY_VERSION,
    run_revision,
)
from .runs import ROOT, SLOTS, RunError, Store
from .updater import AppControl, UpdateError

FALLBACK_HTML = ROOT / "ui" / "index.html"
ROUTE = re.compile(r"^/api/runs/(?P<id>RUN-\d{4,})(?:/(?P<rest>.*))?$")
EVOLUTION = re.compile(r"^(?P<lens>[a-z]+)$")
EVOLUTION_ASSETS = ROOT / "ui" / "evolution"
ASSET_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".txt": "text/plain; charset=utf-8"}
_PROXY_HEADERS = ("X-Forwarded-For", "Forwarded", "Tailscale-User-Login", "Tailscale-User-Name")


def read_raw_reports(history_dir: Path):
    """Lazy wrapper so server.app stays free of polars at boot and tests can patch this boundary."""
    from src.movement import read_raw_reports as _read_raw_reports

    return _read_raw_reports(history_dir)


def _movement_measures_ready(series: dict) -> bool:
    measures = series.get('measures')
    return (series.get('measure_version') == 5
            and isinstance(series.get('balance_data'), dict)
            and series['balance_data'].get('version') == 1
            and isinstance(measures, dict)
            and set(measures) == {'stock', 'exposure', 'lnd'}
            and isinstance(series.get('categories'), list)
            and all(isinstance(value, dict) and isinstance(value.get('facets'), list)
                    and isinstance(value.get('available'), bool)
                    and (not value['available'] or (isinstance(value.get('missing_rows'), dict)
                                                    and isinstance(value.get('missing_detail'), list)))
                    for value in measures.values()))


def not_actionables_payload(history):
    """Lazy wrapper so server.app stays free of polars at boot and tests can patch this boundary."""
    from ui.not_actionables_data import build_payload

    return build_payload(history)


_GZIP_CACHE: dict[tuple[int, int], bytes] = {}


def stale_outcomes(pages: dict) -> bool:
    """Cached action-plan pages lacking the current outcome method or row schema."""
    from ui.rescue_data import OUTCOME_METHOD

    for page in pages.values():
        if page.get('outcomes_unavailable'):
            continue
        if page.get('outcome_method') != OUTCOME_METHOD:
            return True
        rows = [*page.get('trend', []), *page.get('outcomes', {}).get('rows', [])]
        if any(not isinstance(row, dict) or not {'planned', 'coverage'} <= row.keys() for row in rows):
            return True
    return False


def upgrade_report(data: dict, history_dir: Path, report_path: Path, input_dir: Path) -> bool:
    """Refresh derived views from frozen sources when available."""
    pages = data.get('ACTIONPLANS') or ({'rescue': data['RESCUE']} if 'RESCUE' in data else {})
    series = data.get('SERIES', {})
    status = data.get('STATUS', {})
    plan_upgrade = bool(pages and stale_outcomes(pages))
    plan_filter_upgrade = any(
        not page.get('outcomes_unavailable') and any(
            not isinstance(page.get(field), list) or any(
                not isinstance(row, dict) or not {'batch_keys', 'coverage', 'planned'} <= row.keys()
                for row in page[field]
            ) for field in ('filter_trend', 'filter_outcomes')
        ) for page in pages.values()
    )
    current_plans = any(not set(CURRENT_COLS) <= set(page.get('cols', [])) for page in pages.values())
    movement_upgrade = 'SERIES' in data and (
        series.get('scope') != MOVEMENT_SCOPE or series.get('method') != MOVEMENT_METHOD
        or series.get('global_filter_version') != 1 or not _movement_measures_ready(series)
        or series.get('classification_policy') != POLICY_VERSION
        or not {'facets', 'materials', 'regions'} <= series.keys()
        or any('mitigation' not in row for row in series.get('facets', []))
    )
    status_upgrade = bool(status.get('total') and (
        status.get('reporting_schema') != 2 or status.get('classification_policy') != POLICY_VERSION
        or 'facets' not in status
        or any('material' not in row for row in status.get('facets', []))
    ))
    other_upgrade = data.get('NOTACTIONABLES', {}).get('cols') != NOT_ACTIONABLE_COLS
    if not any((plan_upgrade, plan_filter_upgrade, current_plans, movement_upgrade, status_upgrade, other_upgrade)):
        return False

    history = []
    if any((plan_upgrade, plan_filter_upgrade, movement_upgrade, status_upgrade, other_upgrade)):
        with suppress(FileNotFoundError):
            history = read_raw_reports(history_dir)
    current = None
    if history and report_path.is_file() and (plan_upgrade or movement_upgrade):
        import polars as pl

        current = pl.read_parquet(report_path)

    changed = False
    if plan_upgrade or plan_filter_upgrade:
        from ui.filter_data import _action_plan_filters as action_plan_filters
        from ui.rescue_data import build_pages as action_plan_pages

        plan_columns = {'lnd_fc_bdt', 'lnd_fc_kl'}
        current_columns = plan_columns | {'report_date', 'batch_index', 'rsl_group', 'Brand Name',
            'parent_material_code', 'material_desc', 'Town', 'Material Code', 'Batch code',
            'rsl_days', 'exposure_kl', 'exposure_bdt', 'total_closing_stock_kl',
            'rotation_req_kl', 'rotation_req_bdt'}
        has_plan_history = history and all(plan_columns <= set(frame.columns) for frame in history)
        if has_plan_history and not plan_upgrade:
            pages = action_plan_filters(pages, history)
        elif (has_plan_history and current is not None and not current.is_empty()
              and current_columns <= set(current.columns)):
            pages = action_plan_filters(action_plan_pages(current, history, input_dir), history)
            current_plans = True
        else:
            reason = 'Historical plan outcomes are unavailable because this archive lacks the saved inputs needed to calculate them.'
            pages = {key: {**page, 'outcomes_unavailable': reason, 'trend': [],
                           'outcomes': {'rows': []}, 'filter_trend': [], 'filter_outcomes': []}
                     for key, page in pages.items()}
        data['ACTIONPLANS'] = pages
        data.pop('RESCUE', None)
        changed = True

    snapshot = history_dir / 'snapshot.xlsx'
    if current_plans and snapshot.is_file() and all('batch_index' in page.get('cols', ()) for page in pages.values()):
        from src.saved_reports import read_saved_report
        from ui.rescue_data import with_current_plans

        data['ACTIONPLANS'] = with_current_plans(pages, read_saved_report(snapshot))
        data.pop('RESCUE', None)
        changed = True
    if movement_upgrade and history and current is not None:
        from ui.filter_data import enrich_payload

        data.update(enrich_payload(data, history, current, input_dir))
        changed = True
    elif movement_upgrade and series.get('measure_version') != 5 and isinstance(series.get('measures'), dict):
        measures = series['measures']
        if 'good_stock' in measures and 'stock' not in measures:
            measures.pop('good_stock', None)
            measures['stock'] = {
                'available': False, 'facets': [],
                'reason': 'Total stock movement requires saved history and report data.',
            }
            changed = True
    if other_upgrade and history:
        data['NOTACTIONABLES'] = not_actionables_payload(history)
        changed = True
    if status_upgrade and history:
        from ui.status_data import with_categories

        data['STATUS'] = with_categories(status, history)
        changed = True
    return changed


def _gzipped(body: bytes) -> bytes:
    """Fast gzip (level 1) for remote/proxied responses; keep the last few results."""
    key = (len(body), zlib.crc32(body))
    if key not in _GZIP_CACHE:
        if len(_GZIP_CACHE) >= 8:
            _GZIP_CACHE.pop(next(iter(_GZIP_CACHE)))
        _GZIP_CACHE[key] = gzip.compress(body, compresslevel=1, mtime=0)
    return _GZIP_CACHE[key]


def _is_direct_loopback(client_ip: str, headers) -> bool:
    """True when the request arrived directly from localhost without a reverse proxy."""
    if client_ip not in {"127.0.0.1", "::1"}:
        return False
    return not any(headers.get(name) for name in _PROXY_HEADERS)


def _accepts_gzip(header: str) -> bool:
    for encoding in header.lower().split(','):
        name, *parameters = encoding.strip().split(';')
        if name.strip() != 'gzip':
            continue
        quality = next((p.split('=', 1)[1].strip() for p in parameters
                        if p.strip().startswith('q=')), '1')
        try:
            return 0 < float(quality) <= 1
        except ValueError:
            return False
    return False


def _length(header: str | None) -> int:
    """Content-Length as a non-negative int; anything malformed counts as 0."""
    return int(header) if header and header.isdigit() else 0


class _RequestReader(io.RawIOBase):
    """Poll socket input so ordinary shutdown can interrupt a stalled request."""

    def __init__(self, connection: socket.socket, store: Store):
        super().__init__()
        self.connection = connection
        self.store = store

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        deadline = time.monotonic() + 120
        while True:
            op = getattr(self.store._request, "operation", None)
            if op is not None and (self.store.lifecycle.cancel_event.is_set() or op.cancel_event.is_set()):
                raise InterruptedError("Request cancelled")
            # Header reads have no operation yet. Leave them available for status
            # probes; main() interrupts all remaining connections before close.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Request read timed out")
            readable, _, _ = select.select([self.connection], [], [], min(0.2, remaining))
            if readable:
                return self.connection.recv_into(buffer)


class AppServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = False
    block_on_close = True

    def __init__(self, *args, diagnostics=None, **kwargs):
        self.diagnostics = diagnostics or Diagnostics()
        self.app_control: AppControl | None = None
        self.serving = threading.Event()
        self._connections = set()
        self._connections_lock = threading.Lock()
        super().__init__(*args, **kwargs)

    def serve_forever(self, poll_interval: float = 0.5) -> None:
        self.serving.set()
        super().serve_forever(poll_interval=poll_interval)

    def process_request(self, request, client_address):
        with self._connections_lock:
            self._connections.add(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            with self._connections_lock:
                self._connections.discard(request)
            raise

    def shutdown_request(self, request):
        with self._connections_lock:
            self._connections.discard(request)
        super().shutdown_request(request)

    def interrupt_connections(self):
        with self._connections_lock:
            connections = tuple(self._connections)
        for connection in connections:
            with suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)



def make_handler(store: Store, *, diagnostics: Diagnostics | None = None,
                 boot: BootState | None = None) -> tuple[type[BaseHTTPRequestHandler], Diagnostics]:
    diag = diagnostics or Diagnostics()
    diagnostics = diag
    boot_state = boot if boot is not None else BootState(ready=True)
    sample_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "fsne"

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(120)
            self.rfile.close()
            self.rfile = io.BufferedReader(_RequestReader(self.connection, store))

        def handle_one_request(self) -> None:
            self._diagnostic_id = None
            self._diagnostic_started = time.monotonic()
            try:
                super().handle_one_request()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
                # Header/keep-alive reads also use _RequestReader, outside dispatch.
                self.close_connection = True
                logging.getLogger(__name__).info("HTTP client disconnected: %s", type(exc).__name__)

        def send_response(self, code, message=None):
            # Parsing can reject a malformed request before path/headers exist.
            headers = getattr(self, "headers", {})
            diag.record(
                "http", method=self.command, path=urlsplit(getattr(self, "path", "")).path, status=code,
                elapsed_ms=round((time.monotonic() - getattr(self, "_diagnostic_started", time.monotonic())) * 1000, 2),
                request_bytes=_length(headers.get("Content-Length")), request_id=getattr(self, "_diagnostic_id", None),
            )
            super().send_response(code, message)
            request_id = getattr(self, "_diagnostic_id", None)
            if request_id is not None:
                self.send_header("X-FSNE-Request-ID", request_id)

        # ---- helpers ---------------------------------------------------
        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            # Skip gzip on direct loopback (raw localhost transfer is >10x faster than gzip).
            # Compress large HTML/JSON responses for proxied or remote clients (e.g. Tailscale).
            client_ip = getattr(self, "client_address", ("", 0))[0]
            if (
                not _is_direct_loopback(client_ip, self.headers)
                and ctype.startswith(("text/html", "application/json"))
                and len(body) > 65536
                and "Content-Encoding" not in (extra or {})
            ):
                extra = {**(extra or {}), 'Vary': 'Accept-Encoding'}
                if _accepts_gzip(self.headers.get('Accept-Encoding', '')):
                    body = _gzipped(body)
                    extra['Content-Encoding'] = 'gzip'
            try:
                self.send_response(status)
                if self.command in {"POST", "PUT"} and 200 <= status < 300 and urlsplit(self.path).path.rstrip('/').split('/')[-1] not in {"inspect", "pick", "browse", "mkdir", "check-update", "page-ready", "window-ready"} and "/api/app" not in self.path:
                    self.send_header("X-FSNE-Revision", str(store.lifecycle.changed()))
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                if "Cache-Control" not in (extra or {}):
                    self.send_header("Cache-Control", "no-store")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # The client is gone; a second response would fail on the same socket.
                self.close_connection = True

        def _json(self, payload: object, status: int = 200) -> None:
            self._send(status, json.dumps(payload).encode(), "application/json")

        def _error(self, status: int, message: str) -> None:
            diagnostics.record("http_error", method=self.command, path=urlsplit(self.path).path,
                               status=status, message=message, request_id=getattr(self, "_diagnostic_id", None))
            # A rejected upload may leave an unread request body. Do not parse
            # those bytes as another HTTP request on this connection.
            self.close_connection = True
            self._json({"error": message}, status)

        def _file(self, path: Path, ctype: str, name: str | None = None) -> None:
            if not path.is_file():
                return self._error(404, "Not found")
            return self._send(200, path.read_bytes(), ctype, {"Content-Disposition": f'attachment; filename="{name}"'} if name else None)

        def _cached(self, path: Path, ctype: str, extra: dict | None = None) -> None:
            """A static file with an ETag, so repeat visits cost a 304."""
            if not path.is_file():
                return self._error(404, "Not found")
            stat = path.stat()
            etag = f'"{stat.st_size:x}-{stat.st_mtime_ns:x}"'
            headers = {"ETag": etag, "Cache-Control": "no-cache", **(extra or {})}
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                return None
            return self._send(200, path.read_bytes(), ctype, headers)

        def _evolution(self, run_id: str | None, rest: str, query: str) -> None:
            """Inventory graphs and replayable selected histories, with lazy trace details."""
            from src import evolution

            lens, _, part = rest.partition("/")
            if (lens != "filters" and not EVOLUTION.match(lens)) or part not in {"", "detail", "rsl", "rsl/detail", "selection", "selection/detail", "facts"} or (lens == "filters" and part):
                return self._error(404, "Not found")
            params = parse_qs(query, keep_blank_values=True)
            unit = params.get("unit", ["bdt"])[0]
            filters = {key: params[key] for key in evolution.FILTER_KEYS if key in params}
            as_of = params.get("as_of", [None])[0]
            selection = params.get("selection", [""])[0] if part.startswith("rsl") else None
            if run_id:
                run = store.path(run_id)
                history, data, out = run / "history", run / "input", run / "output" / "evolution"
            else:
                history, data, out = store.history_dir, ROOT / "sample_input", store.cache_dir / "evolution"
            try:
                rules = storage.load_global_filters()
                if rules:
                    available = evolution.filter_options(history, data, out)
                    filters = global_filters.intersect(filters, rules, available)
                if lens == "filters":
                    return self._json(evolution.filter_options(history, data, out, filters, as_of=as_of, quick=params.get('quick') == ['1']))
                selection_path = None
                if part.startswith("selection") or part == "facts":
                    try:
                        selection_path = json.loads(params.get("path", [""])[0])
                    except (ValueError, RecursionError) as exc:
                        raise evolution.InvalidFilter("Invalid drill-down path") from exc
                    selection_path = evolution.validate_selection_path(selection_path)
                if part == "facts":
                    if selection_path is None:
                        raise evolution.InvalidFilter("Choose a selection")
                    return self._json(evolution.query_selected_facts(history, data, lens, unit, filters, selection_path, as_of=as_of))
                with evolution.cached_artifact(history, data, out, lens, unit, filters, as_of=as_of, selection=selection, selection_path=selection_path) as path:
                    if part.endswith("detail"):
                        path = evolution.artifact_path(path.parent, lens, unit, "detail")
                    return self._cached(path, "application/json", {"Content-Encoding": "gzip"})
            except evolution.InvalidFilter as exc:
                return self._error(400, str(exc))
            except ValueError as exc:
                return self._error(404, str(exc))
            except FileNotFoundError as exc:
                raise RunError("No saved reports to chart") from exc

        def _body_json(self, *, limit: int = 1 << 16) -> dict:
            length = _length(self.headers.get("Content-Length"))
            if length > limit:
                raise RunError("Request too large")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw or b"{}")
            except ValueError as exc:
                raise RunError("Body must be JSON") from exc
            if not isinstance(data, dict):
                raise RunError("Body must be a JSON object")
            return data

        def _user(self) -> str:
            return self.headers.get("Tailscale-User-Name") or self.headers.get("Tailscale-User-Login") or "local"

        @contextmanager
        def _watch_disconnect(self):
            """Cancel staging if a client leaves while a child is running."""
            done = threading.Event()
            cancel_ref = store._request.cancel_ref

            def cancel():
                cancel_ref[1].set()
                cancel_ref[0].cancel_event.set()

            def watch():
                while not done.is_set():
                    try:
                        readable, _, _ = select.select([self.connection], [], [], 0.2)
                        if readable and not self.connection.recv(1, socket.MSG_PEEK):
                            cancel()
                            return
                        if readable:
                            done.wait(0.1)
                    except OSError:
                        cancel()
                        return

            watcher = threading.Thread(target=watch, name="fsne-disconnect")
            watcher.start()
            try:
                yield
            finally:
                done.set()
                watcher.join()

        def _dispatch(self, method: str) -> None:
            # Exclude time spent waiting for the next keep-alive request.
            self._diagnostic_started = time.monotonic()
            self._diagnostic_id = uuid4().hex
            diagnostics.record("request_start", method=method, path=urlsplit(self.path).path,
                               request_id=self._diagnostic_id, request_bytes=_length(self.headers.get("Content-Length")))
            path = urlsplit(self.path).path
            if path.startswith("/fsne/"):
                path = path[len("/fsne"):]
            if path == "/api/diagnostics" and method == "GET":
                server = cast(AppServer, self.server)
                try:
                    return self._json(server.diagnostics.report(store, server.app_control))
                except Exception as exc:  # noqa: BLE001 — Convert export failures at the HTTP boundary.
                    return self._unexpected_error(method, path, exc)
            if path == "/api/app" or path.startswith("/api/app/"):
                return self._app_control(method, path)
            if path in {"/__boot", "/__boot/wait"}:
                return self._boot(method, path)
            try:
                with store.lifecycle.write_request(method in {"POST", "PUT"}), store.operation(f"HTTP {method}"):
                    independent = path in {'/', '/index.html', '/api/export.xlsx'} or path.startswith(
                        ('/assets/', '/api/samples/', '/api/data/'))
                    if method in {'GET', 'HEAD'} and not independent:
                        # Run access recovers its own journal under this lock.
                        with store.lock:
                            return self._dispatch_admitted(method)
                    return self._dispatch_admitted(method)
            except ContractError as exc:
                return self._error(503, str(exc))
            except RunError as exc:
                return self._error(400, str(exc))

        def _boot(self, method: str, path: str) -> None:
            # Same contract as the boot server, so the loading page keeps working after handoff.
            if method in {"GET", "HEAD"} and path == "/__boot":
                return self._send(200, json.dumps(boot_state.snapshot()).encode(), "application/json",
                                  {"Cache-Control": "no-store"})
            if method in {"GET", "HEAD"} and path == "/__boot/wait":
                since, timeout = parse_boot_wait(self.path)
                payload = boot_state.wait_change(since=since, timeout=timeout)
                return self._send(200, json.dumps(payload).encode(), "application/json",
                                  {"Cache-Control": "no-store"})
            return self._error(404, "Not found")

        def _app_control(self, method: str, path: str) -> None:
            # Lifecycle requests must not admit themselves as active work, and
            # status must stay readable after ordinary work admission closes.
            control = cast(AppServer, self.server).app_control
            if control is None:
                return self._error(503, "Application controls are unavailable on this server.")
            control.runs_dir, control.history_dir = store.dir, store.history_dir
            if method == "GET" and path == "/api/app":
                return self._json(control.status())
            if method != "POST" or path not in {"/api/app/quit", "/api/app/check-update", "/api/app/update", "/api/app/page-ready", "/api/app/window-ready", "/api/app/copy-log"}:
                return self._error(404, "Not found")
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                return self._error(403, "Cross-origin writes are not allowed")
            if self.headers.get("X-FSNE-Control") != control.instance:
                return self._error(403, "This page belongs to an older FSNE session. Refresh before continuing.")
            try:
                body = self._body_json(limit=12 << 20 if path == "/api/app/copy-log" else 1 << 16)
                self.close_connection = True
                if path == "/api/app/copy-log":
                    if self.client_address[0] not in {"127.0.0.1", "::1"} or urlsplit("http://" + self.headers.get("Host", "")).hostname not in {"127.0.0.1", "localhost", "::1"}:
                        return self._error(403, "Copy log requires the local Windows app. Use Download log here.")
                    if not isinstance(body.get("browser"), dict):
                        return self._error(400, "Browser diagnostics are required.")
                    try:
                        filename = diagnostics.copy_report(store, control, body["browser"])
                    except OSError as exc:
                        return self._error(400, str(exc))
                    return self._json({"copied": True, "filename": filename})
                if path == "/api/app/check-update":
                    return self._json(control.check())
                if path == "/api/app/page-ready":
                    control.page_ready = True
                    return self._json({"accepted": True})
                if path == "/api/app/window-ready":
                    if self.client_address[0] != "127.0.0.1":
                        return self._error(403, "Desktop readiness requires a local launcher.")
                    control.set_window(body)
                    return self._json({"accepted": True})
                if body.get("confirm") is not True:
                    return self._error(400, "Confirm this action before continuing.")
                with store.lifecycle.guard_revision(body.get("revision")):
                    if path == "/api/app/update":
                        control.start(body.get("token"), body.get("backup"), body.get("confirm_active") is True)
                    else:
                        control.quit(body.get("confirm_active") is True)
                return self._json({"accepted": True, "updating": control.started, "state": control.lifecycle.state()})
            except ContractError as exc:
                return self._json({"error": str(exc), "code": exc.code}, 409)
            except (UpdateError, RunError) as exc:
                return self._error(400, str(exc))
            except Exception as exc:  # noqa: BLE001 - same boundary as ordinary API errors
                return self._unexpected_error(method, path, exc)

        def _global_filters(self, method: str, query: str) -> None:
            if method == 'POST':
                with store.lock:
                    rules = self._body_json()
                    store._request.operation.enter_publication()
                    return self._json({'filters': storage.save_global_filters(rules)})
            if method != 'GET':
                return self._error(404, 'Not found')
            run_id = parse_qs(query).get('run', [None])[0] or store.latest_ok()
            frames = []
            if run_id:
                store.get(run_id)
                folder = store.path(run_id)
                history, current = folder / 'history', folder / 'output/inferred_report.parquet'
            else:
                history, current = store.history_dir, ROOT / 'output/inferred_report.parquet'
            with suppress(FileNotFoundError):
                frames.extend(read_raw_reports(history))
            if current.is_file():
                import polars as pl

                frames.append(pl.read_parquet(current))
            result = {'filters': storage.load_global_filters(), 'options': global_filters.catalog(frames)}
            if parse_qs(query).get('quick') == ['1']:
                from src.filter_facts import count_facts

                result['options']['quick'] = count_facts(frames, global_filters.COLUMNS, noun='saved rows')
            return self._json(result)

        def _dispatch_admitted(self, method: str) -> None:
            parsed = urlsplit(self.path)
            url, query = parsed.path, parsed.query
            if url == "/fsne":
                return self._send(308, b"", "text/plain", {"Location": "fsne/" + ("?" + query if query else "")})
            if url.startswith("/fsne/"):
                url = url[len("/fsne"):]
            try:
                if method in {"POST", "PUT"}:
                    origin = self.headers.get("Origin")
                    # Browsers may send writes only from the app's own origin.
                    if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                        return self._error(403, "Cross-origin writes are not allowed")
                    self.connection.settimeout(120)
                if method in {"GET", "HEAD"} and url in {"/", "/index.html"}:
                    return self._page(query)
                if method == "GET" and url == "/api/context":
                    run_id = parse_qs(query).get("run", [None])[0] or store.latest_ok()
                    meta = store.get(run_id) if run_id else None
                    return self._json({
                        "run": meta,
                        "sample": meta is None,
                        "user": self._user(),
                        "storage": {"runs_dir": str(store.dir), "history_dir": str(store.history_dir)},
                        "custom_storage": storage.has_custom_storage(),
                    })
                if url == '/api/global-filters':
                    return self._global_filters(method, query)
                if url == "/api/storage" or url.startswith("/api/storage/"):
                    return self._storage_route(method, url, query)
                if url == "/api/slots" and method == "GET":
                    return self._json([{"slot": k, "label": v[0], "stem": v[1], "ext": v[2], "required": k != "config"} for k, v in SLOTS.items()])
                if url == "/api/runs":
                    if method == "GET":
                        return self._json(store.list())
                    if method == "POST":
                        body = self._body_json()
                        store._request.operation.enter_publication()
                        return self._json(
                            store.create(
                                str(body.get("label", "")),
                                archive_previous=bool(body.get("archive_previous")), started_by=self._user(),
                            ),
                            201,
                        )
                if method in {"GET", "HEAD"} and url.startswith("/assets/ui/"):
                    return self._ui_asset(unquote(url[len("/assets/ui/"):]))
                if method in {"GET", "HEAD"} and url.startswith("/assets/evolution/"):
                    name = unquote(url.rsplit("/", 1)[-1])
                    if name != Path(name).name:
                        return self._error(404, "Not found")
                    return self._cached(EVOLUTION_ASSETS / name, ASSET_TYPES.get(Path(name).suffix, "application/octet-stream"))
                if method in {"GET", "HEAD"} and url.startswith("/api/samples/"):
                    return self._sample_download(unquote(url[len("/api/samples/"):]))
                if method in {"GET", "HEAD"} and url.startswith("/api/data/"):
                    return self._sample_slice(unquote(url[len("/api/data/"):]))
                if method in {"GET", "HEAD"} and url == "/api/export.xlsx":
                    return self._export_xlsx(None)
                if method in {"GET", "HEAD"} and url.startswith("/api/evolution/"):
                    return self._evolution(None, url[len("/api/evolution/"):], query)
                m = ROUTE.match(url)
                if m:
                    return self._run_route(method, m["id"], m["rest"] or "", query)
                return self._error(404, "Not found")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
                self.close_connection = True
                logging.getLogger(__name__).info("HTTP client disconnected during %s %s: %s", method, url, type(exc).__name__)
                return None
            except ContractError as exc:
                return self._error(503, str(exc))
            except RunError as exc:
                status = 404 if str(exc) == "Unknown run" else 400
                return self._error(status, str(exc))
            except PermissionError:
                logging.getLogger(__name__).exception("File access denied during %s %s", method, url)
                return self._error(500, "File access was denied. Check the FSNE command window for the file and operation. Close other FSNE instances and retry; if it persists, check folder permissions.")
            except Exception as exc:  # noqa: BLE001 - never leak a traceback to the page
                return self._unexpected_error(method, url, exc)

        def _storage_route(self, method: str, url: str, query: str) -> None:
            if url == "/api/storage":
                if method == "GET":
                    return self._json(storage.storage_status(store))
                if method == "POST":
                    return self._json(self._update_storage(self._body_json()))
            if method == "GET" and url in {"/api/storage/history", "/api/storage/history/compare", "/api/storage/history/explore"}:
                return self._history_inspection(url.rsplit("/", 1)[-1], query)
            if url == "/api/storage/history/regenerate" and method == "POST":
                return self._regenerate_history(self._body_json())
            if url == "/api/storage/inspect" and method == "POST":
                body = self._body_json()
                return self._json(storage.inspect_path(str(body.get("kind", "")), str(body.get("path", ""))))
            if url == "/api/storage/browse" and method == "GET":
                params = parse_qs(query)
                return self._json(storage.browse_directory(params.get("path", [""])[0], params.get("kind", ["runs"])[0]))
            if url == "/api/storage/mkdir" and method == "POST":
                body = self._body_json()
                with store.lock:
                    store._request.operation.enter_publication()
                    return self._json(storage.create_subfolder(str(body.get("parent", "")), str(body.get("name", "")),
                                                               leases=store.leases))
            if url == "/api/storage/pick" and method == "POST":
                body = self._body_json()
                with self._watch_disconnect():
                    chosen = storage.pick_folder_windows(
                        str(body.get("initial_path", "")),
                        str(body.get("title", "Select folder")),
                        owner=store.child_owner,
                        cancel_event=store._request.operation.cancel_event,
                    )
                return self._json({"path": chosen, "cancelled": chosen is None})
            return self._error(404, "Not found")

        def _unexpected_error(self, method: str, url: str, exc: Exception) -> None:
            if isinstance(exc, InterruptedError):
                return self._error(503, "Request cancelled during shutdown")
            diagnostics.record(
                "server_error", method=method, path=url, exception=type(exc).__name__, detail=str(exc),
                request_id=getattr(self, "_diagnostic_id", None),
            )
            logging.getLogger(__name__).exception("Server error during %s %s", method, url)
            return self._error(500, f"Server error: {exc.__class__.__name__}")

        def _history_inspection(self, action: str, query: str) -> None:
            from . import history_inspector

            params = parse_qs(query)
            run_id = params.get("run", [""])[0]
            if run_id:
                store.get(run_id)
            root = store.path(run_id) / "history" if run_id else store.history_dir
            try:
                if action == "history":
                    return self._json({**history_inspector.catalog(root), "run": run_id or None})
                paging = {}
                for name, default, maximum in (("offset", 0, 100000000), ("limit", 50, 100)):
                    raw = params.get(name, [str(default)])[0]
                    if not raw.isascii() or not raw.isdigit() or len(raw) > 9:
                        raise RunError(f"Invalid {name}")
                    paging[name] = int(raw)
                    if not (0 if name == "offset" else 1) <= paging[name] <= maximum:
                        raise RunError(f"Invalid {name}")
                options = {"town": params.get("town", [""])[0], "sku": params.get("sku", [""])[0],
                           "query": params.get("q", [""])[0], **paging}
                name = params.get("file", [""])[0]
                if action == "compare":
                    result = history_inspector.compare(root, name, **options)
                else:
                    result = history_inspector.explore(root, name, columns=params.get("column"), **options)
                return self._json({**result, "root": str(root), "run": run_id or None})
            except OSError as exc:
                raise RunError(f"Could not access history: {exc.strerror or type(exc).__name__}") from exc

        def _regenerate_history(self, body: dict) -> None:
            name, excel, parquet = body.get("file"), body.get("excel_sha256"), body.get("parquet_sha256")
            run_id = body.get("run") or None
            if run_id is not None and not isinstance(run_id, str):
                raise RunError("run must be a run id")
            if body.get("confirm") is not True:
                raise RunError("Confirm the regeneration first")
            if not isinstance(name, str) or not isinstance(excel, str) or not (parquet is None or isinstance(parquet, str)):
                raise RunError("file, excel_sha256 and parquet_sha256 are required")
            try:
                from . import history_regeneration

                return self._json(history_regeneration.regenerate(store, name, excel_sha256=excel, parquet_sha256=parquet, run_id=run_id))
            except OSError as exc:
                raise RunError(f"Could not write history: {exc.strerror or type(exc).__name__}") from exc

        def _update_storage(self, body: dict) -> dict:
            settings_snapshot = storage.load_settings()
            status = storage.storage_status(store)
            base = runs_mod.default_data_dir()
            default_runs = (base / "runs").resolve()
            default_history = (base / "history").resolve()

            def resolve_slot(kind: str, field: str, current: Path, default_path: Path, locked: bool) -> tuple[Path, str | None]:
                if field not in body:
                    saved = settings_snapshot.get(field)
                    return current, saved
                raw = body.get(field)
                if raw is None or (isinstance(raw, str) and not raw.strip()):
                    if locked:
                        raise RunError(f"{status[kind]['env_var']} is set in the environment and cannot be changed in the UI.")
                    return default_path, None
                if not isinstance(raw, str):
                    raise RunError(f"{field} must be a folder path string or null")
                info = storage.inspect_path(kind, raw)
                if not info.get("valid"):
                    raise RunError(str(info.get("error") or f"Invalid {kind} folder"))
                resolved = Path(info["resolved"])
                if locked and resolved != current:
                    raise RunError(f"{status[kind]['env_var']} is set in the environment and cannot be changed in the UI.")
                saved_val = None if resolved == default_path else str(resolved)
                return resolved, saved_val

            new_runs, saved_runs = resolve_slot("runs", "runs_dir", store.dir, default_runs, status["runs"]["locked"])
            new_history, saved_history = resolve_slot("history", "history_dir", store.history_dir, default_history, status["history"]["locked"])
            seed = body.get("seed_history") is True
            store.reconfigure(new_runs, new_history, seed_history=seed, expected_settings=settings_snapshot,
                              save=lambda: storage.save_settings(saved_runs, saved_history))
            return storage.storage_status(store)

        def _ui_asset(self, name: str) -> None:
            if not name or name != Path(name).name:
                return self._error(404, "Not found")
            resolved = ui_asset(name)
            if resolved is None:
                return self._error(404, "Not found")
            path, body, ctype, etag = resolved
            if path is not None:
                return self._cached(path, ctype)
            assert body is not None
            headers = {"ETag": etag, "Cache-Control": "no-cache"}
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                return None
            return self._send(200, body, ctype, headers)

        def _sample_download(self, slot: str) -> None:
            if slot not in SLOTS:
                return self._error(404, "Not found")
            from ui.samples import files

            name, content, mime = files()[slot]
            return self._send(200, content, mime, {"Content-Disposition": f'attachment; filename="{name}"'})

        def _ensure_sample_wire(self, rules: dict) -> Path | None:
            if not FALLBACK_HTML.is_file():
                return None
            base_wire = store.cache_dir / "sample-wire"
            cache_dir = cache_dir_for(base_wire, rules)
            if is_valid(cache_dir, FALLBACK_HTML, rules):
                return cache_dir
            with sample_lock:
                if is_valid(cache_dir, FALLBACK_HTML, rules):
                    return cache_dir
                data = extract_legacy(FALLBACK_HTML.read_text(encoding="utf-8"))
                report_path = ROOT / 'output/inferred_report.parquet'
                upgrade_report(data, ROOT / 'history', report_path, ROOT / 'sample_input')
                if rules:
                    import polars as pl

                    from ui.global_filter_data import project as project_global_filters

                    data = project_global_filters(data, rules, pl.read_parquet(report_path))
                return write_wire_cache(data, FALLBACK_HTML, base_wire, rules=rules, publish=store.publication)

        def _ensure_run_wire(self, run_id: str, rules: dict) -> tuple[dict, Path | None]:
            run = store.path(run_id)
            meta = store.get(run_id)
            if meta["status"] != "ok":
                raise RunError("That run has no results")
            payload_path = run / "data.json"
            legacy = run / "index.html"
            base_wire = run / "wire"
            cache_dir = cache_dir_for(base_wire, rules)
            if is_valid(cache_dir, payload_path, rules):
                return meta, cache_dir
            with store.lock:
                meta = store.get(run_id)
                if meta["status"] != "ok":
                    raise RunError("That run has no results")
                if is_valid(cache_dir, payload_path, rules):
                    return meta, cache_dir
                converting = not payload_path.exists() and legacy.exists()
                if converting:
                    try:
                        data = extract_legacy(legacy.read_text(encoding="utf-8"))
                    except (ValueError, KeyError) as exc:
                        raise RunError("Could not read this older run's dashboard data") from exc
                else:
                    if not payload_path.exists():
                        return meta, None
                    try:
                        data = json.loads(payload_path.read_text(encoding="utf-8"))
                    except (OSError, ValueError) as exc:
                        raise RunError("Could not read this run's dashboard data") from exc
                changed = upgrade_report(data, run / 'history', run / 'output/inferred_report.parquet', run / 'input')
                changed = changed or converting
                if changed:
                    encoded = json.dumps(data, separators=(',', ':'), allow_nan=False)
                    store._request.operation.enter_publication()
                    tmp = run / 'data.json.tmp'
                    tmp.write_text(encoded, encoding="utf-8")
                    for attempt in range(10):
                        try:
                            tmp.replace(payload_path)
                            break
                        except OSError as exc:
                            if not (getattr(exc, "winerror", None) in (5, 32, 33) or isinstance(exc, PermissionError)) or attempt == 9:
                                raise
                            time.sleep(0.15 * (attempt + 1))
                    if converting:
                        legacy.unlink()
                target_payload = data
                if rules:
                    import polars as pl

                    from ui.global_filter_data import project as project_global_filters

                    target_payload = project_global_filters(
                        data, rules, pl.read_parquet(run / 'output/inferred_report.parquet'),
                    )
                cache_dir = write_wire_cache(
                    target_payload, payload_path, base_wire, rules=rules, publish=store.publication,
                )
            return meta, cache_dir

        def _sample_slice(self, name: str) -> None:
            if name not in VALID_SLICE_ENDPOINTS:
                return self._error(404, "Not found")
            rules = storage.load_global_filters()
            cache_dir = self._ensure_sample_wire(rules)
            if cache_dir is None:
                return self._error(404, "Not found")
            return self._cached(cache_dir / f"{name}.json", "application/json")

        def _run_slice(self, run_id: str, name: str, query: str) -> None:
            if name not in VALID_SLICE_ENDPOINTS:
                return self._error(404, "Not found")
            rules = storage.load_global_filters()
            meta, cache_dir = self._ensure_run_wire(run_id, rules)
            revision = parse_qs(query).get('revision', [None])[0]
            if revision is not None and revision != run_revision(meta):
                return self._error(409, 'The accepted report changed. Reload the dashboard.')
            if cache_dir is None:
                return self._error(404, "Results data not found")
            return self._cached(cache_dir / f"{name}.json", "application/json")

        def _export_xlsx(self, run_id: str | None) -> None:
            """Build and send the scoped reports workbook."""
            from ui.export_xlsx import (
                build_workbook,
                export_filename,
                load_payload_from_cache,
            )

            rules = storage.load_global_filters()
            meta: dict | None = None
            plan_notes_map: dict | None = None
            if run_id is not None:
                meta, cache_dir = self._ensure_run_wire(run_id, rules)
                if cache_dir is None:
                    return self._error(404, "Results data not found")
                run_dir = store.path(run_id)
                parquet_path = run_dir / "output/inferred_report.parquet"
                from . import plan_notes

                plan_notes_map = plan_notes.read(run_dir)
            else:
                cache_dir = self._ensure_sample_wire(rules)
                if cache_dir is None:
                    return self._error(404, "No report data available to export")
                parquet_path = ROOT / "output/inferred_report.parquet"

            payload = load_payload_from_cache(cache_dir)
            batch_frame = None
            if parquet_path.is_file():
                import polars as pl

                batch_frame = pl.read_parquet(parquet_path)
                if rules:
                    batch_frame = global_filters.frame_scope(batch_frame, rules)

            content = build_workbook(
                payload,
                batch_frame=batch_frame,
                meta=meta,
                global_filters=rules,
                plan_notes=plan_notes_map,
            )
            filename = export_filename(meta, payload)
            return self._send(
                200,
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                {"Content-Disposition": f'attachment; filename="{filename}"'},
            )

        def _page(self, query: str) -> None:
            run_id = parse_qs(query).get("run", [None])[0]
            if run_id:
                meta = store.get(run_id)
                if meta["status"] != "ok":
                    raise RunError("That run has no results")
            else:
                run_id = store.latest_ok()
            rules = storage.load_global_filters()
            if not run_id:
                overview = None
                cache_dir = cache_dir_for(store.cache_dir / 'sample-wire', rules)
                if is_valid(cache_dir, FALLBACK_HTML, rules):
                    overview = read_overview(cache_dir)
                elif FALLBACK_HTML.is_file():
                    overview = {'STATUS': {'labels': [], '_pending_upgrade': True}}
                return self._send(
                    200, render(None, None, global_filters=rules, inline=False, overview=overview).encode('utf-8'),
                    'text/html; charset=utf-8',
                )
            with store.lock:
                meta, cache_dir = self._ensure_run_wire(run_id, rules)
                if cache_dir is None:
                    return self._error(404, 'Results data not found')
                overview = read_overview(cache_dir)
            return self._send(
                200,
                render(None, meta, global_filters=rules, inline=False, overview=overview).encode("utf-8"),
                "text/html; charset=utf-8",
            )

        def _run_route(self, method: str, run_id: str, rest: str, query: str = "") -> None:
            body = self._body_json(limit=32 << 20 if rest in {"action-plan/accept", "conflicts/resolve"} else 1 << 16) if method == "POST" else {}
            store.get(run_id)
            if method == "POST" and rest not in {"start", "action-plan/accept", "conflicts/resolve", "settle", "reopen"}:
                store._request.operation.enter_publication()
            if rest.startswith("data/") and method in {"GET", "HEAD"}:
                return self._run_slice(run_id, unquote(rest[len("data/"):]), query)
            if rest.startswith("evolution/") and method in {"GET", "HEAD"}:
                return self._evolution(run_id, rest[len("evolution/"):], query)
            if not rest and method == "GET":
                return self._json(store.get(run_id))
            if rest == "log" and method == "GET":
                return self._send(200, store.log(run_id).encode(), "text/plain; charset=utf-8")
            if rest == "report.xlsx" and method == "GET":
                path = store.action_plan_path(run_id)
                run_date = store.get(run_id)["run_date"].replace("-", "_")
                return self._file(
                    path,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    f"action_plan_to_tm_{run_date}.xlsx",
                )
            if rest == "export.xlsx" and method in {"GET", "HEAD"}:
                return self._export_xlsx(run_id)
            if rest == "notes" and method == "GET":
                return self._json(store.plan_notes(run_id))
            if rest == "notes" and method == "POST":
                return self._json(store.save_plan_note(run_id, body, self._user()))
            if rest.startswith("files/") and method == "PUT":
                slot = rest[6:]
                filename = unquote(self.headers.get("X-Filename", ""))
                length = _length(self.headers.get("Content-Length"))
                return self._json(store.save_file(run_id, slot, filename, self.rfile, length))
            if rest == "config" and method == "POST":
                return self._json(store.configure(
                    run_id, str(body.get("report_date", "")), str(body["label"]) if "label" in body else None,
                    fsne_month=body.get("fsne_month"),
                ))
            if rest == "start" and method == "POST":
                return self._json(store.start(
                    run_id, str(body["label"]) if "label" in body else None, self._user(),
                    override_unsettled=body.get("override_unsettled") is True,
                ))
            if rest == "action-plan/check" and method == "PUT":
                return self._json(store.cycle.check(
                    run_id, unquote(self.headers.get("X-Filename", "")), self.rfile,
                    _length(self.headers.get("Content-Length")),
                ))
            if rest == "action-plan/accept" and method == "POST":
                with self._watch_disconnect():
                    return self._json(store.cycle.accept(run_id, str(body.get("token", "")), self._user(), decisions=body.get("decisions")))
            if rest == "conflicts" and method == "GET":
                with store.lock:
                    return self._json(store.cycle.conflicts_check(run_id))
            if rest == "conflicts/resolve" and method == "POST":
                with self._watch_disconnect():
                    return self._json(store.cycle.resolve_conflicts(
                        run_id, str(body.get("revision", "")), body.get("decisions"), self._user(),
                    ))
            if rest == "settlement-check" and method == "GET":
                with store.lock:
                    return self._json(store.cycle.settlement_check(run_id))
            if rest == "settle" and method == "POST":
                return self._json(store.cycle.settle(run_id, body, self._user()))
            if rest == "reopen" and method == "POST":
                return self._json(store.cycle.reopen(run_id, body.get("confirm") is True, self._user()))
            if rest == "cancel" and method == "POST":
                return self._json(store.cancel(run_id))
            if rest == "delete" and method == "POST":
                store.delete(run_id)
                return self._json({"deleted": run_id})
            if rest == "discard" and method == "POST":
                store.discard(run_id)
                return self._json({"discarded": run_id})
            if rest in {"archive", "restore"} and method == "POST":
                return self._json(store.archive(run_id, rest == "archive"))
            return self._error(404, "Not found")

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_HEAD(self) -> None:
            self._dispatch("HEAD")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PUT(self) -> None:
            self._dispatch("PUT")

        def log_message(self, format: str, *args: object) -> None:  # Base-class signature; keep request logs quiet.
            return None

    return Handler, diag


def make_server(store: Store, host: str = "127.0.0.1", port: int = 8770, *, listener=None,
                boot: BootState | None = None) -> AppServer:
    handler_cls, diagnostics = make_handler(store, boot=boot)
    if listener is None:
        return AppServer((host, port), handler_cls, diagnostics=diagnostics)
    server = AppServer((host, port), handler_cls, bind_and_activate=False, diagnostics=diagnostics)
    server.socket.close()
    server.socket = listener
    server.server_address = listener.getsockname()
    server.server_name = host
    server.server_port = server.server_address[1]
    return server


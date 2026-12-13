"""Regression tests for post-update startup responsiveness, crash isolation, and metadata caching."""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import polars as pl

from desktop.contracts import ChildResult
from desktop.instance import runtime_config, shell_executable
from desktop.windows_shell import Window
from server.app import WirePreparer, make_server
from server.meta import POLICY_VERSION, run_revision
from server.runs import Store
from server.updater import AppControl
from tests.test_startup_wave1 import _upgrade_ready_payload
from ui.wire_cache import SLICE_NAMES, cache_dir_for, is_valid, write_wire_cache

ROOT = Path(__file__).resolve().parent.parent


def _snapshot_frame(report_day: date) -> pl.DataFrame:
    return pl.DataFrame({
        "report_date": [report_day, report_day],
        "batch_index": ["b1", "b2"],
        "Brand Name": ["Parachute", "Parachute"],
        "Town": ["Dhaka", "Dhaka"],
        "Material Code": ["100", "101"],
        "parent_material_code": ["P1", "P1"],
        "material_desc": ["Oil 200ml", "Oil 400ml"],
        "rsl_group": ["3M - 6M", "> 10M"],
        "rsl_days": [120, 300],
        "total_closing_stock_bdt": [1000.0, 2000.0],
        "total_closing_stock_kl": [1.0, 2.0],
        "exposure_bdt": [500.0, 0.0],
        "exposure_kl": [0.5, 0.0],
        "lnd_fc_bdt": [100.0, 0.0],
        "lnd_fc_kl": [0.1, 0.0],
        "avg_sec_m": [1.0, 1.0],
        "mitigation_status": ["Actionable", "RSL>10M_Good stock"],
        "action_plan": ["Push", None],
    })


def _http_json(port: int, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read().decode("utf-8")
        return resp.status, json.loads(data) if data else {}
    finally:
        conn.close()


def _valid_run_payload(*, stale_policy: bool = False) -> dict:
    payload = _upgrade_ready_payload()
    payload["STATUS"]["labels"] = ["May 2026", "Jun 2026", "Jul 2026", "Aug 2026"]
    payload["STATUS"]["facets"] = []
    payload["SERIES"]["labels"] = ["May", "Jun", "Jul", "Aug"]
    payload["SERIES"]["dates"] = ["2026-05-31", "2026-06-30", "2026-07-31", "2026-08-31"]
    payload["SERIES"]["opening_date"] = "2026-04-30"
    payload["SERIES"]["year"] = 2026
    payload["SERIES"]["facets"] = []
    payload["SERIES"]["materials"] = {}
    payload["SERIES"]["regions"] = {}
    payload["SERIES"]["balance_data"] = {"version": 1, "dimensions": [], "series": {}}
    if stale_policy:
        payload["STATUS"]["classification_policy"] = POLICY_VERSION - 1
        payload["SERIES"]["classification_policy"] = POLICY_VERSION - 1
    return payload


class StartupRecoveryRegressionTests(unittest.TestCase):
    def _create_completed_run(
        self,
        store: Store,
        label: str,
        *,
        report_date: str = "2026-08-31",
        write_parquet: bool = True,
        stale_policy: bool = False,
    ) -> tuple[str, Path]:
        run = store.create(label)
        run_id = run["id"]
        folder = store.path(run_id)
        (folder / "history").mkdir(exist_ok=True)
        (folder / "output").mkdir(exist_ok=True)
        snap = _snapshot_frame(date.fromisoformat(report_date))
        snap.write_excel(folder / "history/snapshot.xlsx", worksheet="Sheet1", float_precision=15)
        if write_parquet:
            snap.write_parquet(folder / "history/snapshot.parquet")
        snap.write_parquet(folder / "output/inferred_report.parquet")
        payload = _valid_run_payload(stale_policy=stale_policy)
        data_path = folder / "data.json"
        data_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        if stale_policy:
            wire_dir = write_wire_cache(payload, data_path, folder / "wire")
            manifest = json.loads((wire_dir / "manifest.json").read_text(encoding="utf-8"))
            manifest["classification_policy"] = POLICY_VERSION - 1
            (wire_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        store.update(
            run_id,
            status="ok",
            report_date=report_date,
            summary={"mitigation_carried_batches": 2, "mitigation_unlabelled_batches": 0},
        )
        if not write_parquet:
            # store.update decorates completed runs; strip parquet & cache to simulate a cold xlsx-only run.
            (folder / "history/snapshot.parquet").unlink(missing_ok=True)
            store._classification_cache.pop(run_id, None)
        return run_id, folder

    def test_cold_stale_run_never_blocks_page_ready_or_context_or_runs(self):
        with tempfile.TemporaryDirectory(prefix="fsne-startup-nonblock-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            store.lifecycle.ready()
            # Older XLSX-only run + latest XLSX-only stale-policy run reproducing the post-update restart.
            self._create_completed_run(store, "Older xlsx-only", report_date="2026-07-31", write_parquet=False)
            latest_id, latest_dir = self._create_completed_run(
                store, "Latest stale", report_date="2026-08-31", write_parquet=False, stale_policy=True,
            )

            cfg = runtime_config(ROOT, "desktop", state_dir=root / "state", port=18810)
            control = AppControl(cfg, store.lifecycle, "inst-nonblock", store.dir, store.history_dir)
            server = make_server(store, port=0)
            server.app_control = control
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            worker_entered = threading.Event()
            release_worker = threading.Event()
            worker_calls = {"count": 0}
            real_run_worker = WirePreparer._run_worker

            def gated_worker(self_prep, spec_path, cancel_event):
                spec_mode = json.loads(spec_path.read_text(encoding="utf-8")).get("mode")
                if spec_mode == "run":
                    worker_calls["count"] += 1
                    worker_entered.set()
                    release_worker.wait(timeout=15)
                return real_run_worker(self_prep, spec_path, cancel_event)

            fake_window = Window(1234, 4321, "2026-01-01T00:00:00Z", shell_executable(ROOT))
            with (
                patch.object(WirePreparer, "_run_worker", gated_worker),
                patch("desktop.windows_shell.shell_window", return_value=fake_window),
                patch("desktop.windows_shell.matches_shell_window", return_value=True),
            ):
                t0 = time.monotonic()
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                try:
                    conn.request("GET", "/fsne/")
                    resp = conn.getresponse()
                    html = resp.read().decode("utf-8")
                finally:
                    conn.close()
                elapsed = time.monotonic() - t0

                self.assertEqual(resp.status, 200)
                self.assertLess(elapsed, 1.5, f"Cold GET /fsne/ blocked for {elapsed:.2f}s")
                self.assertIn('"_pending_upgrade":true', html)
                self.assertIn(f'const RUN_ID = "{latest_id}";', html)
                self.assertTrue(worker_entered.wait(timeout=5), "Background wire worker should have started")

                # Desktop readiness handshake completes immediately while the upgrade is still paused!
                hdrs = {"X-FSNE-Control": control.instance}
                st_win, _ = _http_json(
                    server.server_port, "POST", "/fsne/api/app/window-ready",
                    {"hwnd": 1234, "pid": 4321, "created": "2026-01-01T00:00:00Z"}, headers=hdrs,
                )
                st_page, _ = _http_json(server.server_port, "POST", "/fsne/api/app/page-ready", {}, headers=hdrs)
                st_app, app_status = _http_json(server.server_port, "GET", "/fsne/api/app")
                self.assertEqual((st_win, st_page, st_app), (200, 200, 200))
                self.assertTrue(app_status["desktop_ready"])

                # /api/context and /api/runs must NOT block on Store.lock or run Polars in-process!
                t_meta = time.monotonic()
                st_ctx, ctx = _http_json(server.server_port, "GET", "/fsne/api/context")
                st_runs, runs_list = _http_json(server.server_port, "GET", "/fsne/api/runs")
                self.assertEqual((st_ctx, st_runs), (200, 200))
                self.assertLess(time.monotonic() - t_meta, 5.0)
                self.assertEqual(ctx["run"]["id"], latest_id)
                self.assertEqual(len(runs_list), 2)

                # Two concurrent slice requests coalesce onto the single in-flight worker.
                results: dict[str, tuple[int, dict]] = {}

                def fetch(endpoint: str) -> None:
                    results[endpoint] = _http_json(
                        server.server_port, "GET", f"/fsne/api/runs/{latest_id}/data/{endpoint}",
                    )

                t1 = threading.Thread(target=fetch, args=("overview",))
                t2 = threading.Thread(target=fetch, args=("status",))
                t1.start()
                t2.start()
                time.sleep(0.15)
                release_worker.set()
                t1.join(timeout=30)
                t2.join(timeout=30)

                self.assertEqual(results["overview"][0], 200)
                self.assertEqual(results["status"][0], 200)
                self.assertEqual(worker_calls["count"], 1)

                # Wait briefly for background classification refresh to persist to meta.json.
                deadline = time.monotonic() + 15.0
                final_ctx = ctx
                final_runs = runs_list
                while time.monotonic() < deadline:
                    _, final_ctx = _http_json(server.server_port, "GET", "/fsne/api/context")
                    _, final_runs = _http_json(server.server_port, "GET", "/fsne/api/runs")
                    if (
                        isinstance(final_ctx["run"].get("classification"), dict)
                        and all(isinstance(r.get("classification"), dict) for r in final_runs)
                    ):
                        break
                    time.sleep(0.1)
                self.assertEqual(final_ctx["run"]["classification"]["conflicts"], 1)
                self.assertFalse(final_ctx["run"].get("classification_pending", False))
                saved_meta = json.loads((latest_dir / "meta.json").read_text(encoding="utf-8"))
                self.assertEqual(saved_meta["summary"]["classification_policy"], POLICY_VERSION)
                self.assertEqual(saved_meta["summary"]["classification"]["conflicts"], 1)

                wire_dir = cache_dir_for(latest_dir / "wire")
                self.assertTrue(is_valid(wire_dir, latest_dir / "data.json"))
                for name in ("overview", *SLICE_NAMES):
                    self.assertTrue((wire_dir / f"{name}.json").is_file(), name)

                # Subsequent warm GET /fsne/ returns full overview with zero worker spawns.
                conn2 = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                try:
                    conn2.request("GET", "/fsne/")
                    warm = conn2.getresponse()
                    warm_html = warm.read().decode("utf-8")
                finally:
                    conn2.close()
                self.assertEqual(warm.status, 200)
                self.assertNotIn('"_pending_upgrade":true', warm_html)
                self.assertEqual(worker_calls["count"], 1)

    def test_snapshot_classification_cache_key_does_not_flip_after_xlsx_to_parquet_repair(self):
        with tempfile.TemporaryDirectory(prefix="fsne-cls-cache-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            run_id, folder = self._create_completed_run(store, "XLSX only", write_parquet=False)
            self.assertFalse((folder / "history/snapshot.parquet").exists())

            from server import runs as runs_mod

            with patch.object(
                runs_mod, "snapshot_classification_summary", wraps=runs_mod.snapshot_classification_summary,
            ) as spy:
                first = store.get(run_id)
                self.assertTrue((folder / "history/snapshot.parquet").is_file())
                listed = store.list()
                second = store.get(run_id)
                self.assertEqual(spy.call_count, 1, "Cache key must track repaired snapshot.parquet without re-classifying")
            self.assertEqual(first["classification"], second["classification"])
            self.assertEqual(listed[0]["classification"], first["classification"])

    def test_latest_ok_does_not_classify_or_import_polars(self):
        with tempfile.TemporaryDirectory(prefix="fsne-latest-ok-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            run_id, _ = self._create_completed_run(store, "Unclassified cache", write_parquet=True)
            store.close()

            script = (
                "import sys\n"
                "from pathlib import Path\n"
                "from server.runs import Store\n"
                f"s = Store(Path({str(root / 'runs')!r}), Path({str(root / 'history')!r}), start_worker=False)\n"
                "latest = s.latest_ok()\n"
                f"assert latest == {run_id!r}, latest\n"
                "meta = s.get(latest, include_classification=False)\n"
                "assert meta['status'] == 'ok'\n"
                "heavy = [m for m in ('polars', 'fastexcel', 'openpyxl', 'xlsxwriter') if m in sys.modules]\n"
                "assert not heavy, f'Unexpected heavy imports: {heavy}'\n"
                "s.close()\n"
                "print('OK')\n"
            )
            res = subprocess.run(
                [sys.executable, "-c", script],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
            self.assertEqual(res.stdout.strip(), "OK")

    def test_wire_worker_crash_isolates_backend_and_allows_retry(self):
        with tempfile.TemporaryDirectory(prefix="fsne-worker-crash-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            store.lifecycle.ready()
            run_id, folder = self._create_completed_run(store, "Crash recovery")
            original_data = (folder / "data.json").read_bytes()

            cfg = runtime_config(ROOT, "desktop", state_dir=root / "state", port=18811)
            control = AppControl(cfg, store.lifecycle, "inst-crash", store.dir, store.history_dir)
            server = make_server(store, port=0)
            server.app_control = control
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            real_run_worker = WirePreparer._run_worker
            attempts = {"n": 0}

            def crash_once(self_prep, spec_path, cancel_event):
                attempts["n"] += 1
                if attempts["n"] == 1:
                    return ChildResult(
                        returncode=0xC0000005,
                        stdout=b"",
                        stderr=b"Windows fatal exception: access violation\n",
                    )
                return real_run_worker(self_prep, spec_path, cancel_event)

            with patch.object(WirePreparer, "_run_worker", crash_once):
                st1, err_body = _http_json(server.server_port, "GET", f"/fsne/api/runs/{run_id}/data/overview")
                self.assertEqual(st1, 500)
                self.assertIn("0xC0000005", err_body["error"])
                # Backend stays alive and frozen data.json is intact with no leftover stage dirs.
                st_app, app_body = _http_json(server.server_port, "GET", "/fsne/api/app")
                self.assertEqual(st_app, 200)
                self.assertEqual(app_body["state"], "ready")
                self.assertEqual((folder / "data.json").read_bytes(), original_data)
                self.assertEqual(list((folder / "wire").glob(".wire-stage-*")), [])

                # Retry succeeds cleanly.
                st2, ov_body = _http_json(server.server_port, "GET", f"/fsne/api/runs/{run_id}/data/overview")
                self.assertEqual(st2, 200)
                self.assertIn("STATUS", ov_body)
                self.assertTrue(is_valid(cache_dir_for(folder / "wire"), folder / "data.json"))

    def test_superseded_wire_upgrade_discards_stale_output_on_revision_change(self):
        with tempfile.TemporaryDirectory(prefix="fsne-supersede-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            run_id, folder = self._create_completed_run(store, "Superseded")
            data_path = folder / "data.json"

            server = make_server(store, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            entered = threading.Event()
            release = threading.Event()
            real_run_worker = WirePreparer._run_worker
            calls = {"n": 0}

            def slow_first_worker(self_prep, spec_path, cancel_event):
                calls["n"] += 1
                res = real_run_worker(self_prep, spec_path, cancel_event)
                if calls["n"] == 1:
                    entered.set()
                    release.wait(timeout=15)
                return res

            with patch.object(WirePreparer, "_run_worker", slow_first_worker):
                out: dict[str, tuple[int, dict]] = {}

                def fetch_overview():
                    out["res"] = _http_json(server.server_port, "GET", f"/fsne/api/runs/{run_id}/data/overview")

                t = threading.Thread(target=fetch_overview)
                t.start()
                self.assertTrue(entered.wait(timeout=15))

                # Mutate run revision + data.json while the first worker is paused before commit.
                newer = _valid_run_payload()
                newer["MEASURES"] = {"revision_marker": "rev-2"}
                with store.lock:
                    data_path.write_text(json.dumps(newer, separators=(",", ":")), encoding="utf-8")
                    store.update(run_id, accepted_revision="rev-2")
                release.set()
                t.join(timeout=30)

            self.assertEqual(out["res"][0], 200)
            self.assertEqual(out["res"][1]["MEASURES"], {"revision_marker": "rev-2"})
            self.assertEqual(json.loads(data_path.read_text(encoding="utf-8"))["MEASURES"], {"revision_marker": "rev-2"})
            self.assertGreaterEqual(calls["n"], 2)
            kinds = [event["kind"] for event in server.diagnostics.events]
            self.assertIn("wire_upgrade_superseded", kinds)

    def test_storage_reconfigure_cancels_background_wire_upgrade_without_blocking(self):
        with tempfile.TemporaryDirectory(prefix="fsne-reconf-wire-") as temp:
            root = Path(temp)
            store = Store(root / "runs-a", root / "history-a", start_worker=False)
            self.addCleanup(store.close)
            store.lifecycle.ready()
            run_id, _ = self._create_completed_run(store, "Reconfigure test")

            server = make_server(store, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            from desktop.contracts import ChildSpec

            started = threading.Event()

            def sleeping_worker(self_prep, spec_path, cancel_event):
                started.set()
                return self_prep.store.child_owner.run(
                    ChildSpec([sys.executable, "-c", "import time; time.sleep(60)"], ROOT, None, stdout="capture", stderr="capture"),
                    timeout=60,
                    cancel_event=cancel_event,
                )

            with patch.object(WirePreparer, "_run_worker", sleeping_worker):
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                try:
                    conn.request("GET", f"/fsne/?run={run_id}")
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 200)
                    resp.read()
                finally:
                    conn.close()
                self.assertTrue(started.wait(timeout=5))

                new_runs = root / "runs-b"
                new_history = root / "history-b"
                t0 = time.monotonic()
                store.reconfigure(new_runs, new_history)
                self.assertLess(time.monotonic() - t0, 3.0)
                self.assertEqual(store.dir, new_runs.resolve())

    def test_cold_boot_http_server_never_imports_polars_or_fastexcel_in_process(self):
        with tempfile.TemporaryDirectory(prefix="fsne-no-inproc-polars-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            older_id, _ = self._create_completed_run(
                store, "Legacy xlsx-only", report_date="2026-07-31", write_parquet=False, stale_policy=True,
            )
            latest_id, latest_dir = self._create_completed_run(
                store, "Latest xlsx-only", report_date="2026-08-31", write_parquet=False, stale_policy=True,
            )
            # Also strip mitigation_carried_batches to exercise legacy backfill isolation.
            for rid in (older_id, latest_id):
                mp = store.path(rid) / "meta.json"
                m = json.loads(mp.read_text(encoding="utf-8"))
                m["summary"] = {}
                mp.write_text(json.dumps(m), encoding="utf-8")
            store.close()

            script = (
                "import http.client, json, sys, threading, time\n"
                "from pathlib import Path\n"
                "from server.app import make_server\n"
                "from server.runs import Store\n"
                f"s = Store(Path({str(root / 'runs')!r}), Path({str(root / 'history')!r}), start_worker=False)\n"
                "s.lifecycle.ready()\n"
                "srv = make_server(s, port=0)\n"
                "t = threading.Thread(target=srv.serve_forever, daemon=True)\n"
                "t.start()\n"
                "def get(path):\n"
                "    c = http.client.HTTPConnection('127.0.0.1', srv.server_port, timeout=20)\n"
                "    try:\n"
                "        c.request('GET', path)\n"
                "        r = c.getresponse()\n"
                "        return r.status, r.read().decode('utf-8')\n"
                "    finally:\n"
                "        c.close()\n"
                "try:\n"
                "    assert get('/fsne/')[0] == 200\n"
                "    st_c, body_c = get('/fsne/api/context')\n"
                "    st_r, body_r = get('/fsne/api/runs')\n"
                "    assert (st_c, st_r) == (200, 200)\n"
                "    assert json.loads(body_c)['run']['classification_pending'] is True\n"
                "    deadline = time.monotonic() + 25\n"
                "    resolved = False\n"
                "    while time.monotonic() < deadline:\n"
                "        _, b = get('/fsne/api/runs')\n"
                "        items = json.loads(b)\n"
                "        if all(isinstance(it.get('classification'), dict) and not it.get('classification_pending') for it in items):\n"
                "            resolved = True\n"
                "            break\n"
                "        time.sleep(0.15)\n"
                "    assert resolved, 'background classification did not persist'\n"
                f"    assert get('/fsne/api/runs/{latest_id}/data/overview')[0] == 200\n"
                "    heavy = [m for m in ('polars', 'fastexcel', 'openpyxl', 'xlsxwriter') if m in sys.modules]\n"
                "    assert not heavy, f'Main backend imported heavy native modules: {heavy}'\n"
                "    print('ZERO_HEAVY_IMPORTS_OK')\n"
                "finally:\n"
                "    srv.shutdown()\n"
                "    srv.server_close()\n"
                "    s.close()\n"
            )
            res = subprocess.run(
                [sys.executable, "-B", "-c", script],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
            self.assertEqual(res.stdout.strip(), "ZERO_HEAVY_IMPORTS_OK")
            # Confirm persisted meta.json survives a fresh cold boot without recomputing!
            saved = json.loads((latest_dir / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["summary"]["classification_policy"], POLICY_VERSION)
            self.assertEqual(saved["summary"]["classification"]["conflicts"], 1)
            self.assertEqual(saved["summary"]["mitigation_carried_batches"], 2)

    def test_parquet_record_tolerates_concurrent_windows_ntfs_permission_error(self):
        from src import saved_reports

        with tempfile.TemporaryDirectory(prefix="fsne-ntfs-race-") as temp:
            folder = Path(temp)
            xlsx = folder / "snapshot.xlsx"
            parquet = folder / "snapshot.parquet"
            snap = _snapshot_frame(date(2026, 8, 31))
            snap.write_excel(xlsx, worksheet="Sheet1", float_precision=15)

            real_replace = Path.replace

            def simulate_concurrent_winner(self_path: Path, target: Path):
                # Another process publishes snapshot.parquet and locks it just before our replace().
                if target == parquet:
                    snap.write_parquet(parquet)
                    err = PermissionError(13, "Access is denied")
                    err.winerror = 5  # type: ignore[attr-defined]
                    raise err
                return real_replace(self_path, target)

            with patch.object(Path, "replace", simulate_concurrent_winner):
                out = saved_reports.read_saved_report(xlsx)
            self.assertEqual(out.height, 2)
            self.assertTrue(parquet.is_file())

    def test_run_slice_retries_transient_swap_file_not_found(self):
        with tempfile.TemporaryDirectory(prefix="fsne-slice-retry-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            run_id, _ = self._create_completed_run(store, "Slice retry")

            server = make_server(store, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            handler_cls = server.RequestHandlerClass
            real_cached = handler_cls._cached
            calls = {"n": 0}

            def fail_once(self_handler, path, ctype, extra=None):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise FileNotFoundError(str(path))
                return real_cached(self_handler, path, ctype, extra)

            with patch.object(handler_cls, "_cached", fail_once):
                st, body = _http_json(server.server_port, "GET", f"/fsne/api/runs/{run_id}/data/overview")
            self.assertEqual(st, 200)
            self.assertIn("STATUS", body)
            self.assertEqual(calls["n"], 2)

    def test_crashing_snapshot_classification_isolates_bad_run_and_stops_retry_storm(self):
        with tempfile.TemporaryDirectory(prefix="fsne-classify-isolate-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            store.lifecycle.ready()
            good_id, _ = self._create_completed_run(store, "Healthy run", report_date="2026-07-31", write_parquet=False)
            bad_id, _ = self._create_completed_run(store, "Crashing run", report_date="2026-08-31", write_parquet=False)

            server = make_server(store, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            real_run_worker = WirePreparer._run_worker
            worker_calls = {"classify": 0}

            def crash_on_bad(self_prep, spec_path, cancel_event):
                spec = json.loads(spec_path.read_text(encoding="utf-8"))
                if spec.get("mode") == "classify":
                    worker_calls["classify"] += 1
                    rids = [it["run_id"] for it in spec.get("items", [])]
                    if bad_id in rids:
                        return ChildResult(
                            returncode=0xC0000005,
                            stdout=b"",
                            stderr=b"Windows fatal exception: access violation\n",
                        )
                return real_run_worker(self_prep, spec_path, cancel_event)

            with patch.object(WirePreparer, "_run_worker", crash_on_bad):
                st, runs_list = _http_json(server.server_port, "GET", "/fsne/api/runs")
                self.assertEqual(st, 200)
                self.assertEqual(len(runs_list), 2)
                deadline = time.monotonic() + 15.0
                final_runs = runs_list
                while time.monotonic() < deadline:
                    _, final_runs = _http_json(server.server_port, "GET", "/fsne/api/runs")
                    if not any(r.get("classification_pending") for r in final_runs):
                        break
                    time.sleep(0.1)
                by_id = {r["id"]: r for r in final_runs}
                self.assertEqual(by_id[good_id]["classification"]["conflicts"], 1)
                self.assertNotIn("classification", by_id[bad_id])
                self.assertFalse(by_id[bad_id].get("classification_pending", False))
                # Batch failed (1), isolated good (2), isolated bad (3) -> repeat polls spawn 0 more!
                calls_after = worker_calls["classify"]
                for _ in range(3):
                    _http_json(server.server_port, "GET", "/fsne/api/runs")
                time.sleep(0.15)
                self.assertEqual(worker_calls["classify"], calls_after)

    def test_delete_archive_and_notes_on_corrupt_run_never_import_polars_in_process(self):
        with tempfile.TemporaryDirectory(prefix="fsne-corrupt-manage-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            store.lifecycle.ready()
            run_id, run_dir = self._create_completed_run(store, "Corrupt legacy run", write_parquet=False)
            # Corrupt snapshot.xlsx and clear summary label counts so _backfill_label_counts would fail if invoked.
            (run_dir / "history/snapshot.xlsx").write_bytes(b"NOT-A-VALID-XLSX")
            meta_path = run_dir / "meta.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["summary"] = {}
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            store.close()

            probe = textwrap.dedent(f"""
                import json, sys, threading, urllib.request
                from pathlib import Path
                from server.app import make_server
                from server.runs import Store

                store = Store(Path({str(root / 'runs')!r}), Path({str(root / 'history')!r}), start_worker=False)
                store.lifecycle.ready()
                server = make_server(store, port=0)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    base = f"http://127.0.0.1:{{server.server_port}}/fsne"
                    def req(method, path, payload=None):
                        data = json.dumps(payload).encode() if payload is not None else None
                        headers = {{"Content-Type": "application/json"}} if data is not None else {{}}
                        r = urllib.request.Request(base + path, data=data, headers=headers, method=method)
                        with urllib.request.urlopen(r, timeout=5) as resp:
                            return resp.status, json.loads(resp.read().decode())

                    s_notes, _ = req("GET", "/api/runs/{run_id}/notes")
                    s_arch, arch_body = req("POST", "/api/runs/{run_id}/archive", {{}})
                    s_del, del_body = req("POST", "/api/runs/{run_id}/delete", {{}})
                    loaded = [m for m in ("polars", "fastexcel", "openpyxl", "xlsxwriter") if m in sys.modules]
                    print(json.dumps({{
                        "notes": s_notes,
                        "archive": s_arch,
                        "archived": bool(arch_body.get("archived")),
                        "delete": s_del,
                        "deleted": del_body.get("deleted"),
                        "loaded": loaded,
                    }}))
                finally:
                    server.shutdown()
                    server.server_close()
                    store.close()
            """)
            env = {**os.environ, "POLARS_MAX_THREADS": "2"}
            proc = subprocess.run(
                [sys.executable, "-B", "-c", probe],
                cwd=str(Path(__file__).resolve().parent.parent),
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}\nstdout={proc.stdout}")
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(data["notes"], 200)
            self.assertEqual(data["archive"], 200)
            self.assertTrue(data["archived"])
            self.assertEqual(data["delete"], 200)
            self.assertEqual(data["deleted"], run_id)
            self.assertEqual(data["loaded"], [], f"Native extensions loaded during notes/archive/delete: {data['loaded']}")

    def test_mark_classification_unavailable_cannot_shadow_valid_or_newer_classification(self):
        with tempfile.TemporaryDirectory(prefix="fsne-unavail-race-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            store.lifecycle.ready()
            run_id, run_dir = self._create_completed_run(store, "Racing run", write_parquet=False)

            meta_before = store.get(run_id, include_classification=False)
            rev_before = run_revision(meta_before)
            fp_before = store.snapshot_fingerprint(run_id)
            self.assertIsNotNone(fp_before)
            self.assertEqual(fp_before[0], "snapshot.xlsx")

            # Simulate concurrent Worker R succeeding and creating snapshot.parquet + persisting valid classification.
            from server.wire_worker import _compute_classification
            info = _compute_classification(run_dir / "history")
            self.assertIsNotNone(info)
            self.assertTrue(store.persist_classification(run_id, info, expected_revision=rev_before))

            # Stale Worker C tries to mark unavailable with the pre-parquet snapshot fingerprint -> refused!
            self.assertFalse(
                store.mark_classification_unavailable(
                    run_id, expected_revision=rev_before, expected_snapshot=fp_before,
                )
            )
            # Even with the CURRENT snapshot fingerprint, valid cached/persisted classification cannot be shadowed!
            fp_now = store.snapshot_fingerprint(run_id)
            self.assertEqual(fp_now[0], "snapshot.parquet")
            self.assertFalse(
                store.mark_classification_unavailable(
                    run_id, expected_revision=rev_before, expected_snapshot=fp_now,
                )
            )
            # Even if RAM cache is cleared, persisted valid meta["summary"] still blocks shadowing!
            store._classification_cache.clear()
            self.assertFalse(
                store.mark_classification_unavailable(
                    run_id, expected_revision=rev_before, expected_snapshot=fp_now,
                )
            )
            decorated = store.get(run_id, allow_compute=False)
            self.assertEqual(decorated["classification"]["conflicts"], 1)
            self.assertFalse(decorated.get("classification_pending", False))

    def test_classify_staging_oserror_marks_unavailable_and_records_diagnostics(self):
        with tempfile.TemporaryDirectory(prefix="fsne-classify-oserror-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            store.lifecycle.ready()
            _run_id, _ = self._create_completed_run(store, "Disk-full run", write_parquet=False)

            server = make_server(store, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            with patch("server.app.tempfile.mkdtemp", side_effect=OSError("No space left on device")):
                st, runs = _http_json(server.server_port, "GET", "/fsne/api/runs")
                self.assertEqual(st, 200)
                self.assertTrue(runs[0].get("classification_pending"))
                deadline = time.monotonic() + 5.0
                final_runs = runs
                while time.monotonic() < deadline:
                    _, final_runs = _http_json(server.server_port, "GET", "/fsne/api/runs")
                    if not any(r.get("classification_pending") for r in final_runs):
                        break
                    time.sleep(0.05)
                self.assertFalse(final_runs[0].get("classification_pending", False))
                events = list(server.diagnostics.events)
                failed = [e for e in events if e.get("kind") == "classification_refresh_failed"]
                self.assertTrue(failed, f"Expected classification_refresh_failed event, got {events}")
                self.assertIn("No space left on device", str(failed[-1].get("error", "")))


if __name__ == "__main__":
    unittest.main()

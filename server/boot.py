"""First-response server: answers on the app's port while the backend is still starting.

Standard library only. It must be importable and serving before dependency
provisioning, the Polars import and ``Store()`` construction, so the desktop
window can show the loading animation immediately at the real app URL (which
keeps the browser's app identity unchanged). It owns no listener: the caller
binds the port, lends the socket here, stops this server, then hands the same
socket to the real server. Requests that arrive in the gap wait in the accept
queue.
"""
from __future__ import annotations

import json
import re
import socket
import threading
from collections import deque
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ANIMATION = Path(__file__).resolve().parent.parent / "ui" / "boot_animation.html"
PAGES = {"/", "/index.html"}
WINDOW_NAME = re.compile(r"[0-9a-f]{16}")


def painted_window(target: str) -> str:
    """The launcher's window name from a ``/__boot/painted?window=...`` request target, or ''."""
    name = parse_qs(urlsplit(target).query).get("window", [""])[0]
    return name if WINDOW_NAME.fullmatch(name) else ""


def parse_boot_wait(target: str) -> tuple[int | None, str, float]:
    """Parse ``since``, ``window``, and clamped ``timeout`` from ``/__boot/wait?...``."""
    params = parse_qs(urlsplit(target).query)
    raw_since = params.get("since", [""])[0]
    try:
        since: int | None = int(raw_since) if raw_since != "" else None
    except ValueError:
        since = None
    window = params.get("window", [""])[0]
    window = window if WINDOW_NAME.fullmatch(window) else ""
    raw_timeout = params.get("timeout", [""])[0]
    try:
        timeout = float(raw_timeout) if raw_timeout != "" else 10.0
    except ValueError:
        timeout = 10.0
    timeout = max(0.05, min(15.0, timeout))
    return since, window, timeout

_SHELL = """<!doctype html>
<html lang="en" data-theme="light"><head><meta charset="utf-8"><meta name="color-scheme" content="light">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>FSNE</title>
<style>html,body{margin:0;height:100%;background:#f5f6f8;overflow:hidden}</style></head><body>
<!--BOOT_ANIMATION-->
<script>
(function () {
  var msg = document.getElementById('fsne-boot-msg'), shown = null, fails = 0;
  function say(text, error) {
    if (text === shown) return;
    shown = text;
    msg.className = 'fb-msg' + (error ? ' err' : '');
    msg.textContent = text;
    if (!error) for (var i = 0; i < 3; i++) { var d = document.createElement('i'); d.textContent = '.'; msg.appendChild(d); }
  }
  function painted() {
    // Tell the launcher the animation is on screen: after the first contentful
    // frame has been presented (not merely produced), plus two more frames.
    // The launcher names its window in the URL fragment, so two windows opening
    // at once are each shown on their own paint. Keep the fragment until the
    // paint is sent so an early ready-redirect carries it to the real app page.
    var named = /^#fsne-window=([0-9a-f]{16})$/.exec(location.hash), sent = false;
    if (!named) return;
    function send() {
      if (sent) return;
      sent = true;
      history.replaceState(null, '', location.pathname + location.search);
      fetch('__boot/painted?window=' + named[1], {method: 'POST', keepalive: true}).catch(function () {});
    }
    function later() { requestAnimationFrame(function () { requestAnimationFrame(send); }); }
    try {
      new PerformanceObserver(function (list, obs) {
        if (list.getEntriesByName('first-contentful-paint').length) { obs.disconnect(); later(); }
      }).observe({type: 'paint', buffered: true});
    } catch (e) { later(); }
  }
  var seq = -1;
  function poll() {
    fetch('__boot/wait?since=' + seq, {cache: 'no-store'}).then(function (r) { return r.json(); }).then(function (s) {
      fails = 0;
      if (typeof s.seq === 'number') seq = s.seq;
      // Reload rather than replacing the current URL: while #fsne-window=... is still
      // present, same-URL replacement is a same-document hash no-op in Chromium/Edge.
      if (s.ready) { location.reload(); return; }
      if (s.error) { say(s.error, true); return; }
      say(s.progress || 'Starting');
      poll();
    }, function () {
      if (++fails >= 8) say('FSNE stopped before it finished starting. Close this window and open FSNE again.', true);
      setTimeout(poll, 250);
    });
  }
  painted();
  poll();
})();
</script></body></html>
"""


def splash_html() -> bytes:
    return _SHELL.replace("<!--BOOT_ANIMATION-->", ANIMATION.read_text(encoding="utf-8")).encode("utf-8")


class BootState:
    """Thread-safe status shared by the boot server and the real server."""

    def __init__(self, *, ready: bool = False) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._ready = ready
        self._progress = ""
        self._error: str | None = None
        self._painted: deque[str] = deque(maxlen=64)
        self._seq = 0
        self._closed = False

    def set_progress(self, text: str) -> None:
        with self._cond:
            self._progress = text
            self._seq += 1
            self._cond.notify_all()

    def fail(self, message: str) -> None:
        with self._cond:
            self._error = message
            self._seq += 1
            self._cond.notify_all()

    def set_ready(self) -> None:
        with self._cond:
            self._ready = True
            self._progress = "Ready"
            self._seq += 1
            self._cond.notify_all()

    def mark_painted(self, window: str) -> None:
        """Record that the page in the launcher's window ``window`` is on screen."""
        if not WINDOW_NAME.fullmatch(window):
            return
        with self._cond:
            self._painted.append(window)
            self._seq += 1
            self._cond.notify_all()

    def close(self) -> None:
        """Wake any waiting /__boot/wait listeners during server shutdown."""
        with self._cond:
            self._closed = True
            self._seq += 1
            self._cond.notify_all()

    @property
    def failed(self) -> bool:
        with self._lock:
            return self._error is not None

    def snapshot(self) -> dict:
        with self._lock:
            return {"ready": self._ready, "progress": self._progress, "error": self._error, "painted": list(self._painted)}

    def wait_change(self, *, since: int | None = None, window: str | None = None, timeout: float = 10.0) -> dict:
        """Block until boot state changes (or the named window reports paint), returning snapshot + seq."""
        clamped = max(0.0, min(15.0, timeout))
        with self._cond:
            def _done() -> bool:
                if self._closed or self._error is not None:
                    return True
                if window:
                    return window in self._painted
                if self._ready:
                    return True
                if since is not None:
                    return self._seq != since
                return False

            if not _done() and clamped > 0:
                self._cond.wait_for(_done, timeout=clamped)
            return {
                "ready": self._ready,
                "progress": self._progress,
                "error": self._error,
                "painted": list(self._painted),
                "seq": self._seq,
            }


class _Handler(BaseHTTPRequestHandler):
    server_version = "fsne-boot"

    def log_message(self, format: str, *args: object) -> None:  # Keep request logs quiet.
        return None

    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, payload: dict, extra: dict | None = None) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json", extra)

    def _route(self) -> None:
        path = urlsplit(self.path).path
        if path == "/fsne":
            return self._send(308, b"", "text/plain", {"Location": "fsne/"})
        if path.startswith("/fsne/"):
            path = path[len("/fsne"):]
        state: BootState = self.server.state  # type: ignore[attr-defined]
        if self.command in {"GET", "HEAD"} and path in PAGES:
            return self._send(200, self.server.splash, "text/html; charset=utf-8")  # type: ignore[attr-defined]
        if self.command in {"GET", "HEAD"} and path == "/__boot":
            return self._json(200, state.snapshot())
        if self.command in {"GET", "HEAD"} and path == "/__boot/wait":
            since, window, timeout = parse_boot_wait(self.path)
            return self._json(200, state.wait_change(since=since, window=window or None, timeout=timeout))
        if self.command == "POST" and path == "/__boot/painted":
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                return self._json(403, {"error": "Cross-origin writes are not allowed"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if 0 < length <= 4096:
                self.rfile.read(length)
            state.mark_painted(painted_window(self.path))
            return self._json(200, {"accepted": True})
        self._json(503, {"error": "FSNE is still starting"}, {"Retry-After": "1"})

    do_GET = do_HEAD = do_POST = do_PUT = _route


class BootServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, listener, state: BootState) -> None:
        # Mirrors server.app.make_server: serve on a socket bound by the caller.
        super().__init__(listener.getsockname(), _Handler, bind_and_activate=False)
        self.socket.close()
        self.socket = listener
        self.server_address = listener.getsockname()
        self.server_name = str(self.server_address[0])
        self.server_port = self.server_address[1]
        self.state = state
        self.splash = splash_html()
        self.serving = threading.Event()
        self._thread: threading.Thread | None = None

    def serve_forever(self, poll_interval: float = 0.5) -> None:
        self.serving.set()
        super().serve_forever(poll_interval=poll_interval)

    def start(self) -> None:
        self._thread = threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}, name="fsne-boot", daemon=True)
        self._thread.start()
        self.serving.wait(timeout=2.0)

    def stop(self) -> None:
        """Stop serving without closing the lent listener."""
        thread, self._thread = self._thread, None
        if thread is not None:
            self.shutdown()
            thread.join()

    def server_close(self) -> None:  # The listener belongs to the caller.
        return None


class UnifiedServer(ThreadingHTTPServer):
    """Single HTTP server that serves the boot splash on tick 0 and atomically switches to the app handler.

    Eliminates the two-server stop/restart handoff and signals ``serving`` immediately
    upon entering ``serve_forever`` (no 50 ms select timeout stall).
    """

    allow_reuse_address = False
    daemon_threads = True
    block_on_close = True

    def __init__(self, listener: socket.socket, state: BootState, *, host: str | None = None) -> None:
        super().__init__(listener.getsockname(), _Handler, bind_and_activate=False)
        self.socket.close()
        self.socket = listener
        self.server_address = listener.getsockname()
        self.server_name = host or str(self.server_address[0])
        self.server_port = self.server_address[1]
        self.state = state
        self.splash = splash_html()
        self.serving = threading.Event()
        self.diagnostics = None
        self.app_control = None
        self.store = None
        self._connections = set()
        self._connections_lock = threading.Lock()
        self._attach_lock = threading.Lock()

    def serve_forever(self, poll_interval: float = 0.5) -> None:
        self.serving.set()
        super().serve_forever(poll_interval=poll_interval)

    def service_actions(self) -> None:
        diagnostics = self.diagnostics
        store = self.store
        if diagnostics is not None and store is not None:
            diagnostics.sample_health(store)
        super().service_actions()

    def attach_app(self, handler_cls, *, diagnostics, app_control, store) -> None:
        """Atomically promote this running server from boot splash to full application handler."""
        with self._attach_lock:
            self.diagnostics = diagnostics
            self.app_control = app_control
            self.store = store
            self.daemon_threads = False
            self.RequestHandlerClass = handler_cls

    def process_request(self, request, client_address) -> None:
        with self._connections_lock:
            self._connections.add(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            with self._connections_lock:
                self._connections.discard(request)
            raise

    def shutdown_request(self, request) -> None:
        with self._connections_lock:
            self._connections.discard(request)
        super().shutdown_request(request)

    def interrupt_connections(self) -> None:
        with self._connections_lock:
            connections = tuple(self._connections)
        for connection in connections:
            with suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)

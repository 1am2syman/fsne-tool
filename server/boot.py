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
import threading
from collections import deque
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
  function poll() {
    fetch('__boot', {cache: 'no-store'}).then(function (r) { return r.json(); }).then(function (s) {
      fails = 0;
      // Reload rather than replacing the current URL: while #fsne-window=... is still
      // present, same-URL replacement is a same-document hash no-op in Chromium/Edge.
      if (s.ready) { location.reload(); return; }
      if (s.error) { say(s.error, true); return; }
      say(s.progress || 'Starting');
      setTimeout(poll, 300);
    }, function () {
      if (++fails >= 8) say('FSNE stopped before it finished starting. Close this window and open FSNE again.', true);
      setTimeout(poll, 400);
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
        self._ready = ready
        self._progress = ""
        self._error: str | None = None
        self._painted: deque[str] = deque(maxlen=64)

    def set_progress(self, text: str) -> None:
        with self._lock:
            self._progress = text

    def fail(self, message: str) -> None:
        with self._lock:
            self._error = message

    def set_ready(self) -> None:
        with self._lock:
            self._ready = True
            self._progress = "Ready"

    def mark_painted(self, window: str) -> None:
        """Record that the page in the launcher's window ``window`` is on screen."""
        if not WINDOW_NAME.fullmatch(window):
            return
        with self._lock:
            self._painted.append(window)

    @property
    def failed(self) -> bool:
        with self._lock:
            return self._error is not None

    def snapshot(self) -> dict:
        with self._lock:
            return {"ready": self._ready, "progress": self._progress, "error": self._error, "painted": list(self._painted)}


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
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}, name="fsne-boot", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop serving without closing the lent listener."""
        thread, self._thread = self._thread, None
        if thread is not None:
            self.shutdown()
            thread.join()

    def server_close(self) -> None:  # The listener belongs to the caller.
        return None

"""The first-response boot server and its handoff to the real server."""

import http.client
import json
import socket
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock, patch

from desktop import browser as desktop_browser
from desktop import launcher, windows_shell
from server.app import make_server
from server.boot import BootServer, BootState
from server.runs import Store


def listener() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(socket.SOMAXCONN)
    return sock


class BootServerTests(unittest.TestCase):
    def setUp(self):
        self.sock = listener()
        self.addCleanup(self.sock.close)
        self.state = BootState()
        self.boot = BootServer(self.sock, self.state)
        self.boot.start()
        self.addCleanup(self.boot.stop)
        self.port = self.sock.getsockname()[1]

    def request(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body, headers or {})
            response = conn.getresponse()
            return response.status, response, response.read()
        finally:
            conn.close()

    def test_every_page_route_serves_the_titled_animation_without_caching(self):
        for path in ("/", "/index.html", "/fsne/", "/fsne/index.html", "/fsne/?run=RUN-0001"):
            status, response, body = self.request("GET", path)
            self.assertEqual(status, 200, path)
            text = body.decode()
            self.assertIn("<title>FSNE</title>", text)
            self.assertIn('id="fsne-boot"', text)
            self.assertNotIn("127.0.0.1", text)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")

    def test_splash_uses_only_inline_resources(self):
        _, _, body = self.request("GET", "/fsne/")
        text = body.decode()
        for forbidden in ("http://fonts", "https://", "<link", "src=\"http"):
            self.assertNotIn(forbidden, text)

    def test_prefix_without_slash_redirects(self):
        status, response, _ = self.request("GET", "/fsne?x=1")
        self.assertEqual(status, 308)
        self.assertEqual(response.getheader("Location"), "fsne/")

    def test_status_reports_progress_error_and_painted_windows(self):
        self.state.set_progress("Opening your data")
        _, _, body = self.request("GET", "/fsne/__boot")
        self.assertEqual(json.loads(body), {"ready": False, "progress": "Opening your data", "error": None, "painted": []})
        token = "0123456789abcdef"
        status, _, _ = self.request("POST", f"/fsne/__boot/painted?window={token}", b"", {"Content-Length": "0"})
        self.assertEqual(status, 200)
        # Missing or malformed window tokens are ignored cleanly.
        for bad in ("", "not-hex", "0123456789abcde"):
            status, _, _ = self.request("POST", f"/fsne/__boot/painted?window={bad}", b"", {"Content-Length": "0"})
            self.assertEqual(status, 200)
        self.state.fail("Port 8770 is in use")
        _, _, body = self.request("GET", "/__boot")
        self.assertEqual(json.loads(body)["painted"], [token])
        self.assertEqual(json.loads(body)["error"], "Port 8770 is in use")

    def test_cross_origin_paint_is_refused(self):
        status, _, _ = self.request("POST", "/fsne/__boot/painted?window=0123456789abcdef", b"",
                                    {"Origin": "http://evil.example", "Host": "127.0.0.1"})
        self.assertEqual(status, 403)
        self.assertEqual(self.state.snapshot()["painted"], [])

    def test_other_requests_get_a_retryable_503(self):
        for method, path in (("GET", "/api/slots"), ("POST", "/fsne/api/runs"), ("PUT", "/x")):
            status, response, _ = self.request(method, path, b"{}" if method != "GET" else None)
            self.assertEqual(status, 503, path)
            self.assertEqual(response.getheader("Retry-After"), "1")

    def test_stop_keeps_the_listener_open_for_the_real_server(self):
        self.boot.stop()
        # The accept queue holds a request made after the boot server stopped.
        client = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(client.close)
        client.sendall(b"GET /fsne/__boot HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            state = BootState()
            state.set_ready()
            server = make_server(store, "127.0.0.1", self.port, listener=self.sock, boot=state)
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            self.addCleanup(server.shutdown)
            client.settimeout(5)
            data = b""
            while chunk := client.recv(4096):
                data += chunk
            self.assertIn(b"200", data.split(b"\r\n", 1)[0])
            self.assertTrue(json.loads(data.split(b"\r\n\r\n", 1)[1])["ready"])

    def test_real_server_keeps_the_boot_contract(self):
        self.boot.stop()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            state = BootState()
            state.set_ready()
            server = make_server(store, "127.0.0.1", self.port, listener=self.sock, boot=state)
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            self.addCleanup(server.shutdown)
            status, _, body = self.request("GET", "/fsne/__boot")
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body)["ready"])
            token = "fedcba9876543210"
            status, _, _ = self.request("POST", f"/fsne/__boot/painted?window={token}", b"{}", {"Content-Type": "application/json"})
            self.assertEqual(status, 200)
            self.assertEqual(state.snapshot()["painted"], [token])
            status, _, _ = self.request("POST", "/fsne/__boot/painted?window=0123456789abcdef", b"{}", {"Origin": "http://evil.example"})
            self.assertEqual(status, 403)
            self.assertEqual(state.snapshot()["painted"], [token])


def wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


WINDOW = SimpleNamespace(hwnd=2)


class LoadingWindowTests(unittest.TestCase):
    config = SimpleNamespace(host="127.0.0.1", port=8770, app_path="/fsne/", log_path=Path("backend.log"))
    token = "0123456789abcdef"

    def loading(self, statuses, *, window: Any = WINDOW):
        """A loading window whose page status polls return ``statuses`` (the last one repeats)."""
        browser = Mock()
        browser.open_concealed.return_value = window
        queue = list(statuses)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(launcher.secrets, "token_hex", return_value=self.token))
        stack.enter_context(patch.object(launcher, "_boot_status", side_effect=lambda _c: queue.pop(0) if len(queue) > 1 else queue[0]))
        stack.enter_context(patch.object(launcher, "_log"))
        loading = launcher._LoadingWindow(cast(Any, self.config), browser, {1})
        self.addCleanup(loading.close)
        return loading, browser

    def test_window_is_shown_only_after_its_own_page_reports_paint(self):
        loading, browser = self.loading([{"painted": []}, {"painted": ["aaaaaaaaaaaaaaaa"]}, {"painted": ["aaaaaaaaaaaaaaaa", self.token]}])
        browser.open_concealed.assert_called_once_with(f"http://127.0.0.1:8770/fsne/#fsne-window={self.token}")
        self.assertTrue(wait_until(lambda: browser.reveal.called))
        browser.reveal.assert_called_once_with(loading.window)

    def test_window_stays_hidden_when_only_another_window_has_painted(self):
        _, browser = self.loading([{"painted": ["bbbbbbbbbbbbbbbb"]}])
        time.sleep(0.2)
        browser.reveal.assert_not_called()

    def test_window_stays_hidden_when_the_backend_stops_answering(self):
        # Edge's own error page never reports a paint, so it is never shown.
        _, browser = self.loading([None])
        time.sleep(0.2)
        browser.reveal.assert_not_called()

    def test_failed_start_closes_the_window_even_after_it_was_shown(self):
        loading, browser = self.loading([{"painted": [self.token]}])
        self.assertTrue(wait_until(lambda: browser.reveal.called))
        loading.close()
        browser.close.assert_called_once_with(loading.window)

    def test_a_closed_window_is_never_shown_afterwards(self):
        loading, browser = self.loading([{"painted": []}])
        loading.close()
        loading.show(0)
        time.sleep(0.1)
        browser.reveal.assert_not_called()
        browser.close.assert_called_once_with(loading.window)

    def test_ready_app_shows_a_window_whose_page_never_reported_a_paint(self):
        loading, browser = self.loading([{"painted": []}])
        loading.show(0.05)
        browser.reveal.assert_called_once_with(loading.window)

    def test_uncaught_window_needs_no_showing_or_closing(self):
        loading, browser = self.loading([{"painted": []}], window=None)
        loading.show(5)
        loading.close()
        browser.reveal.assert_not_called()
        browser.close.assert_not_called()

    def test_no_window_when_the_backend_exits_before_answering(self):
        candidate = Mock()
        candidate.poll.return_value = 1
        with patch.object(launcher, "_boot_status", return_value=None), \
             patch.object(launcher, "EdgeBrowser") as edge:
            self.assertIsNone(launcher._open_loading(cast(Any, self.config), candidate))
        edge.assert_not_called()


class OpenAppTests(unittest.TestCase):
    """``open_app`` keeps the loading window and the launcher's message consistent."""

    def run_open(self, status, ready, *, loading=None):
        locks = Mock()
        locks.maintenance_shared.return_value.__enter__ = Mock()
        locks.maintenance_shared.return_value.__exit__ = Mock(return_value=False)
        locks.startup.return_value.__enter__ = Mock()
        locks.startup.return_value.__exit__ = Mock(return_value=False)
        loading = loading if loading is not None else Mock()
        with patch.object(launcher, "create_locks", return_value=locks), \
             patch.object(launcher, "_status", return_value=status), \
             patch.object(launcher, "_spawn", return_value=Mock(pid=5)), \
             patch.object(launcher, "_candidate_created", return_value="1"), \
             patch.object(launcher, "_open_loading", return_value=loading) as opened, \
             patch.object(launcher, "_ready", side_effect=ready), \
             patch.object(launcher, "_settle_candidate", return_value=None), \
             patch.object(launcher, "_open_ready") as open_ready, \
             patch.object(launcher.windows_shell, "message") as message, \
             patch.object(launcher, "os", SimpleNamespace(name="nt")):
            try:
                launcher.open_app(cast(Any, SimpleNamespace()))
                error = None
            except launcher.ContractError as exc:
                error = exc
        return SimpleNamespace(loading=loading, opened=opened, open_ready=open_ready, message=message, error=error)

    def test_failed_start_closes_the_loading_window_and_reports_the_error(self):
        failure = launcher.ContractError("startup_failed", "boom")
        result = self.run_open(None, failure)
        result.loading.close.assert_called_once_with()
        self.assertIs(result.error, failure)
        result.open_ready.assert_not_called()
        result.message.assert_not_called()  # No "FSNE is starting" box while the animation is up.

    def test_ready_start_hands_the_loading_window_on(self):
        ready = {"state": "ready"}
        result = self.run_open(None, lambda *a, **k: ready)
        result.loading.close.assert_not_called()
        self.assertIs(result.open_ready.call_args.args[2], result.loading)

    def test_second_click_while_starting_opens_its_window_on_the_animation(self):
        result = self.run_open({"state": "starting"}, lambda *a, **k: {"state": "ready"})
        result.opened.assert_called_once()
        self.assertIsNone(result.opened.call_args.args[1])  # No candidate of its own.

    def test_running_app_is_not_given_a_loading_window_before_readiness(self):
        result = self.run_open({"state": "ready"}, lambda *a, **k: {"state": "ready"})
        result.opened.assert_not_called()
        self.assertIsNone(result.open_ready.call_args.args[2])


class CatcherTests(unittest.TestCase):
    """The WinEvent filter conceals only the new app window, and only once."""

    def catcher(self, *, root: bool = True, owner: int = 0, style: int = 0x16CF0000, edge: bool = True,
                exclude: frozenset[int] = frozenset(), already_layered: frozenset[int] = frozenset()):
        api = Mock()
        api.GetAncestor.side_effect = lambda hwnd, _flag: hwnd if root else 1
        api.GetWindow.return_value = owner
        api.GetWindowLongPtrW.return_value = style
        windows = {}
        patches = [patch.object(windows_shell, "_window_api", return_value=api),
                   patch.object(windows_shell, "_edge_window",
                                side_effect=lambda hwnd, _e: windows.setdefault(hwnd, SimpleNamespace(hwnd=hwnd)) if edge else None),
                   patch.object(windows_shell, "_conceal",
                                side_effect=lambda window: window.hwnd not in already_layered)]
        stack = ExitStack()
        self.addCleanup(stack.close)
        conceal = [stack.enter_context(item) for item in patches][-1]
        return windows_shell.AppWindowCatcher(Path("msedge.exe"), exclude=exclude), conceal, stack

    def test_conceals_the_first_captioned_top_level_edge_window(self):
        catcher, conceal, _ = self.catcher()
        catcher._on_event(windows_shell._EVENT_OBJECT_CREATE, 7, 0, 0)
        catcher._on_event(windows_shell._EVENT_OBJECT_CREATE, 8, 0, 0)
        conceal.assert_called_once()
        self.assertEqual(catcher.wait(0), SimpleNamespace(hwnd=7))

    def test_skips_preexisting_and_already_concealed_windows(self):
        catcher, conceal, _ = self.catcher(exclude=frozenset({6}), already_layered=frozenset({7}))
        catcher._on_event(windows_shell._EVENT_OBJECT_SHOW, 6, 0, 0)
        conceal.assert_not_called()
        catcher._on_event(windows_shell._EVENT_OBJECT_CREATE, 7, 0, 0)
        self.assertIsNone(catcher.wait(0))
        catcher._on_event(windows_shell._EVENT_OBJECT_CREATE, 8, 0, 0)
        self.assertEqual(catcher.wait(0), SimpleNamespace(hwnd=8))

    def test_ignores_helper_child_owned_and_foreign_windows(self):
        cases: list[dict[str, Any]] = [{"root": False}, {"owner": 9}, {"style": 0x8C000000}, {"edge": False}]
        for kwargs in cases:
            with self.subTest(**kwargs):
                catcher, conceal, stack = self.catcher(**kwargs)
                catcher._on_event(windows_shell._EVENT_OBJECT_CREATE, 7, 0, 0)
                conceal.assert_not_called()
                self.assertIsNone(catcher.wait(0))
                stack.close()

    def test_ignores_child_objects_and_other_events(self):
        catcher, conceal, _ = self.catcher()
        catcher._on_event(windows_shell._EVENT_OBJECT_CREATE, 7, -4, 0)
        catcher._on_event(windows_shell._EVENT_OBJECT_CREATE, 7, 0, 3)
        catcher._on_event(0x8001, 7, 0, 0)  # Destroy.
        conceal.assert_not_called()


class WindowSizingTests(unittest.TestCase):
    def test_new_window_is_maximized_whether_edge_started_minimized_or_normal(self):
        window = windows_shell.Window(7, 42, "created", Path("msedge.exe"))
        for minimized, zoomed in ((True, False), (False, False), (True, True)):
            with self.subTest(minimized=minimized, zoomed=zoomed):
                api = Mock()
                api.IsIconic.return_value = minimized
                api.IsZoomed.return_value = zoomed
                api.ShowWindowAsync.return_value = True
                with patch.object(windows_shell.sys, "platform", "win32"), \
                     patch.object(windows_shell, "_edge_window", return_value=window), \
                     patch.object(windows_shell, "_window_api", return_value=api):
                    self.assertTrue(windows_shell.maximize_window(window))
                api.ShowWindowAsync.assert_called_once_with(window.hwnd, 3)  # SW_MAXIMIZE

    def test_already_maximized_window_needs_no_sizing_request(self):
        window = windows_shell.Window(7, 42, "created", Path("msedge.exe"))
        api = Mock()
        api.IsZoomed.return_value = True
        api.IsIconic.return_value = False
        with patch.object(windows_shell.sys, "platform", "win32"), \
             patch.object(windows_shell, "_edge_window", return_value=window), \
             patch.object(windows_shell, "_window_api", return_value=api):
            self.assertFalse(windows_shell.maximize_window(window))
        api.ShowWindowAsync.assert_not_called()
        api.AllowSetForegroundWindow.assert_not_called()

    def test_reused_handle_with_different_process_identity_is_not_resized(self):
        window = windows_shell.Window(7, 42, "old", Path("msedge.exe"))
        replacement = windows_shell.Window(7, 42, "new", Path("msedge.exe"))
        with patch.object(windows_shell.sys, "platform", "win32"), \
             patch.object(windows_shell, "_edge_window", return_value=replacement), \
             patch.object(windows_shell, "_window_api") as api:
            self.assertFalse(windows_shell.maximize_window(window))
        api.assert_not_called()


class ConcealedOpenTests(unittest.TestCase):
    def browser(self) -> tuple[desktop_browser.EdgeBrowser, Mock]:
        edge = object.__new__(desktop_browser.EdgeBrowser)
        edge.edge = Path("msedge.exe")
        launch = Mock()
        edge.open_unbound = launch
        edge.snapshot = Mock(return_value={1})
        return edge, launch

    def shell(self, catcher):
        stack = ExitStack()
        self.addCleanup(stack.close)
        shell = desktop_browser.windows_shell
        stack.enter_context(patch.object(shell, "AppWindowCatcher", return_value=catcher))
        maximize = stack.enter_context(patch.object(shell, "maximize_window"))
        windows = stack.enter_context(patch.object(shell, "edge_windows", return_value=["late"]))
        return maximize, windows

    def test_open_unbound_accepts_named_window_fragment_and_rejects_others(self):
        edge = object.__new__(desktop_browser.EdgeBrowser)
        edge.config = cast(Any, SimpleNamespace(host="127.0.0.1", port=8770, app_path="/fsne/", state_dir=Path("/nonexistent")))
        edge.edge = Path("msedge.exe")
        process = Mock()
        process.poll.return_value = None
        process.wait.return_value = 0
        with patch.object(desktop_browser.subprocess, "Popen", return_value=process) as popen:
            edge.open_unbound("http://127.0.0.1:8770/fsne/#fsne-window=0123456789abcdef")
        self.assertIn("--app=http://127.0.0.1:8770/fsne/#fsne-window=0123456789abcdef", popen.call_args.args[0])
        self.assertIn("--start-maximized", popen.call_args.args[0])
        for bad in (
            "http://127.0.0.1:8770/fsne/#other=1",
            "http://127.0.0.1:8770/fsne/#fsne-window=bad",
            "http://127.0.0.1:8771/fsne/",
        ):
            with self.assertRaises(desktop_browser.ContractError):
                edge.open_unbound(bad)

    def test_maximized_launch_preserves_minimized_startup_until_concealed(self):
        edge = object.__new__(desktop_browser.EdgeBrowser)
        edge.config = cast(Any, SimpleNamespace(host="127.0.0.1", port=8770, app_path="/fsne/", state_dir=Path("/nonexistent")))
        edge.edge = Path("msedge.exe")
        process = Mock()
        process.poll.return_value = None
        process.wait.return_value = 0
        startup = SimpleNamespace(dwFlags=0, wShowWindow=0)
        with patch.object(desktop_browser.sys, "platform", "win32"), \
             patch.object(desktop_browser.subprocess, "STARTUPINFO", return_value=startup, create=True), \
             patch.object(desktop_browser.subprocess, "STARTF_USESHOWWINDOW", 1, create=True), \
             patch.object(desktop_browser.subprocess, "Popen", return_value=process) as popen:
            edge.open_unbound("http://127.0.0.1:8770/fsne/", minimized=True)
        self.assertIn("--start-maximized", popen.call_args.args[0])
        self.assertIs(popen.call_args.kwargs["startupinfo"], startup)
        self.assertEqual(startup.dwFlags & 1, 1)
        self.assertEqual(startup.wShowWindow, 7)  # SW_SHOWMINNOACTIVE

    def test_hook_is_installed_before_edge_is_launched_and_removed_after(self):
        order = []
        catcher = Mock()
        catcher.start.side_effect = lambda: order.append("hook") or True
        catcher.wait.return_value = "window"
        catcher.stop.side_effect = lambda: order.append("unhook")
        edge, launch = self.browser()
        launch.side_effect = lambda _url, **_options: order.append("launch")
        maximize, _ = self.shell(catcher)
        maximize.side_effect = lambda _window: order.append("maximize")
        self.assertEqual(edge.open_concealed("http://127.0.0.1:8770/fsne/"), "window")
        self.assertEqual(order, ["hook", "launch", "unhook", "maximize"])

    def test_starting_edge_opens_minimized_and_is_maximized_once_transparent(self):
        # Concealing waits for Edge's UI thread, so a starting Edge could show the window
        # blank for a frame first; a minimized window is not drawn.
        catcher = Mock()
        catcher.start.return_value = True
        catcher.wait.return_value = "window"
        edge, launch = self.browser()
        maximize, _ = self.shell(catcher)
        edge.open_concealed("http://127.0.0.1:8770/fsne/")
        launch.assert_called_once_with("http://127.0.0.1:8770/fsne/", minimized=True)
        maximize.assert_called_once_with("window")

    def test_an_uncaught_window_is_never_left_minimized(self):
        catcher = Mock()
        catcher.start.return_value = True
        catcher.wait.return_value = None
        edge, _ = self.browser()
        maximize, windows = self.shell(catcher)
        self.assertIsNone(edge.open_concealed("http://127.0.0.1:8770/fsne/"))
        windows.assert_called_once_with(Path("msedge.exe"), exclude={1})
        maximize.assert_called_once_with("late")

    def test_without_a_hook_edge_still_opens_normally(self):
        catcher = Mock()
        catcher.start.return_value = False
        edge, launch = self.browser()
        maximize, _ = self.shell(catcher)
        self.assertIsNone(edge.open_concealed("http://127.0.0.1:8770/fsne/"))
        launch.assert_called_once_with("http://127.0.0.1:8770/fsne/")
        catcher.wait.assert_not_called()
        maximize.assert_not_called()

    def test_close_includes_a_window_edge_has_not_shown_yet(self):
        window = cast(Any, SimpleNamespace(hwnd=2))
        with patch.object(desktop_browser.windows_shell, "close_window") as close:
            self.browser()[0].close(window)
        close.assert_called_once_with(window, include_hidden=True)


class AppPageTests(unittest.TestCase):
    def test_app_page_opens_on_the_same_animation_and_does_not_block_on_fonts(self):
        from ui.render import render

        page = render()
        self.assertEqual(page.count('id="fsne-boot"'), 1)
        self.assertNotIn("<!--BOOT_ANIMATION-->", page)
        self.assertLess(page.index('id="fsne-boot"'), page.index('id="appControlDialog"'))
        head = page[:page.index("</head>")]
        self.assertNotIn("fonts.googleapis.com", head)
        self.assertIn("fonts.googleapis.com", page)
        self.assertIn("DOMContentLoaded", page)

    def test_both_pages_report_a_presented_paint_to_the_launcher(self):
        from server.boot import splash_html
        from ui.render import render

        splash = splash_html().decode()
        for page in (render(), splash):
            self.assertIn("__boot/painted?window=", page)
            self.assertIn("first-contentful-paint", page)
            self.assertIn("fsne-window=", page)
        # Splash strips the window fragment only when reporting paint, so an early
        # ready-redirect carries the token into the real app page.
        self.assertGreater(splash.index("history.replaceState"), splash.index("function send()"))
        # While #fsne-window=... is still present, location.replace(location.href) is a
        # same-document hash no-op in Chromium/Edge; reload() always fetches the app page.
        self.assertIn("location.reload()", splash)
        self.assertNotIn("location.replace(location.href)", splash)


if __name__ == "__main__":
    unittest.main()

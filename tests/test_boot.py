"""The first-response boot server, handoff to the real server, and native shell launch contract."""

from __future__ import annotations

import http.client
import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from desktop import launcher, windows_shell
from desktop.contracts import ContractError, RuntimeConfig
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
        for forbidden in ("http://fonts", "https://", "<link", 'src="http'):
            self.assertNotIn(forbidden, text)

    def test_prefix_without_slash_redirects(self):
        status, response, _ = self.request("GET", "/fsne?x=1")
        self.assertEqual(status, 308)
        self.assertEqual(response.getheader("Location"), "fsne/")

    def test_status_reports_progress_and_error(self):
        self.state.set_progress("Opening your data")
        _, _, body = self.request("GET", "/fsne/__boot")
        self.assertEqual(
            json.loads(body),
            {"ready": False, "progress": "Opening your data", "error": None},
        )
        self.state.fail("Port 8770 is in use")
        _, _, body = self.request("GET", "/__boot")
        self.assertEqual(json.loads(body)["error"], "Port 8770 is in use")

    def test_other_requests_get_a_retryable_503(self):
        for method, path in (("GET", "/api/slots"), ("POST", "/fsne/api/runs"), ("PUT", "/x")):
            status, response, _ = self.request(method, path, b"{}" if method != "GET" else None)
            self.assertEqual(status, 503, path)
            self.assertEqual(response.getheader("Retry-After"), "1")

    def test_stop_keeps_the_listener_open_for_the_real_server(self):
        self.boot.stop()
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
            status, _, _ = self.request("POST", "/fsne/__boot/painted?window=0123456789abcdef", b"{}")
            self.assertEqual(status, 404)  # The browser paint-report route no longer exists.


class NativeShellLauncherTests(unittest.TestCase):
    def test_open_app_launches_rust_webview2_shell_with_custom_args(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shell_exe = root / "desktop" / "windows" / "FSNE.exe"
            shell_exe.parent.mkdir(parents=True)
            shell_exe.write_bytes(b"stub")
            config = RuntimeConfig(
                "FSNE",
                "0123456789abcdef0123456789abcdef",
                root,
                root / "runtime/windows-x64/fsne.exe",
                root / "runtime/windows-x64/pythonw.exe",
                root / "custom-state",
                root / "custom-state/logs/backend.log",
                "desktop",
                port=8799,
            )
            with patch.object(launcher, "os", SimpleNamespace(name="nt")), \
                 patch.object(launcher, "create_default_state", return_value=root / "default-state"), \
                 patch.object(launcher.subprocess, "Popen") as popen:
                launcher.open_app(config)
            popen.assert_called_once()
            argv = popen.call_args.args[0]
            self.assertEqual(argv, [str(shell_exe), "--state-dir", str(root / "custom-state"), "--port", "8799"])
            self.assertEqual(popen.call_args.kwargs["cwd"], root)

    def test_open_app_fails_clearly_when_shell_binary_is_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = RuntimeConfig(
                "FSNE",
                "install-id",
                root,
                root / "runtime/windows-x64/fsne.exe",
                root / "runtime/windows-x64/pythonw.exe",
                root / "state",
                root / "state/logs/backend.log",
                "desktop",
            )
            with patch.object(launcher, "os", SimpleNamespace(name="nt")), \
                 self.assertRaises(ContractError) as err:
                launcher.open_app(config)
            self.assertEqual(err.exception.code, "startup_failed")
            self.assertIn("FSNE.exe", str(err.exception))

    def test_shell_window_class_and_exit_message_match_rust_contract(self):
        install_id = "9fee4d12d66e7234aba54a8ad422be7a0d53a5be681356e48afc20df5c0f458c"
        self.assertEqual(windows_shell.shell_window_class(install_id), "FSNEWebViewMainWnd_9fee4d12d66e7234")
        self.assertEqual(windows_shell.shell_exit_message_name(install_id), f"FSNE_SHELL_EXIT_{install_id}")

    def test_close_shell_window_posts_registered_exit_message_after_revalidation(self):
        win = windows_shell.Window(42, 999, "1337", Path("desktop/windows/FSNE.exe"))
        user = Mock()
        user.RegisterWindowMessageW.return_value = 0xC123
        user.PostMessageW.return_value = 1
        with patch.object(windows_shell.sys, "platform", "win32"), \
             patch.object(windows_shell, "matches_shell_window", return_value=True) as matches, \
             patch.object(windows_shell, "_libraries", return_value=(user, Mock())):
            windows_shell.close_shell_window(
                win,
                exit_message_name="FSNE_SHELL_EXIT_abc",
                class_name="FSNEWebViewMainWnd_abc",
                include_hidden=True,
            )
        matches.assert_called_once_with(
            win,
            win.executable,
            include_hidden=True,
            class_name="FSNEWebViewMainWnd_abc",
        )
        user.RegisterWindowMessageW.assert_called_once_with("FSNE_SHELL_EXIT_abc")
        user.PostMessageW.assert_called_once_with(42, 0xC123, 0, 0)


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

    def test_pages_have_no_browser_window_paint_handshake(self):
        from server.boot import splash_html
        from ui.render import render

        splash = splash_html().decode()
        for page in (render(), splash):
            self.assertNotIn("__boot/painted", page)
            self.assertNotIn("fsne-window", page)
        self.assertIn("location.reload()", splash)


if __name__ == "__main__":
    unittest.main()

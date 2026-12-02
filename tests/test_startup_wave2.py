"""Wave 2 startup optimization tests (W2-1 through W2-5)."""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from desktop import browser as desktop_browser
from desktop import launcher, registration, windows_shell
from desktop.contracts import BrowserIdentity, RuntimeConfig
from desktop.instance import runtime_config
from server import __main__ as server_main
from server.app import make_handler, make_server
from server.boot import BootState, UnifiedServer
from server.lifecycle import create_lifecycle
from server.runs import Store
from server.storage import save_settings
from server.updater import AppControl, _read_git_head
from ui.render import render

ROOT = Path(__file__).resolve().parent.parent


def _listener() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(socket.SOMAXCONN)
    return sock


class _CountingLinkBackend:
    def __init__(self, root: Path):
        self.desk = root / "Desktop"
        self.progs = root / "Programs"
        self.pinned = root / "UserPinned"
        for folder in (self.desk, self.progs, self.pinned):
            folder.mkdir(parents=True, exist_ok=True)
        self.links: dict[Path, registration.LinkInfo] = {}
        self.write_calls = 0
        self.read_calls = 0

    def desktop_dir(self) -> Path:
        return self.desk

    def programs_dir(self) -> Path:
        return self.progs

    def pinned_taskbar_dir(self) -> Path:
        return self.pinned

    def read(self, path: Path) -> registration.LinkInfo:
        self.read_calls += 1
        if not path.is_file() or path not in self.links:
            raise FileNotFoundError(path)
        return self.links[path]

    def write(self, path: Path, *, target: Path, arguments: str, working_dir: Path,
              icon: Path, description: str, app_id: str = "") -> None:
        self.write_calls += 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(description, encoding="utf-8")
        self.links[path] = registration.LinkInfo(
            path=path,
            target=str(target),
            arguments=arguments,
            working_dir=str(working_dir),
            icon=str(icon),
            app_id=app_id,
        )

    def write_app_id(self, path: Path, app_id: str) -> None:
        cur = self.read(path)
        self.links[path] = registration.LinkInfo(
            path=cur.path,
            target=cur.target,
            arguments=cur.arguments,
            working_dir=cur.working_dir,
            icon=cur.icon,
            app_id=app_id,
        )


class Wave2NamedEventTests(unittest.TestCase):
    """W2-1: Win32 named event boot wake + safe fallback."""

    def test_event_names_and_non_windows_noop(self):
        self.assertEqual(windows_shell.boot_event_name("abc123"), r"Local\FSNE-boot-abc123")
        self.assertEqual(windows_shell.ready_event_name("abc123"), r"Local\FSNE-ready-abc123")
        if sys.platform != "win32":
            self.assertIsNone(windows_shell.open_named_event(r"Local\FSNE-boot-abc123"))

    def test_open_loading_exits_immediately_when_named_event_reports_process_exit(self):
        fake_event = Mock()
        fake_event.wait.return_value = "process_exited"
        candidate = Mock(_handle=42)
        config = SimpleNamespace(host="127.0.0.1", port=18799, app_path="/fsne/", install_id="inst1")
        with patch.object(launcher, "os", SimpleNamespace(name="nt")), \
             patch.object(launcher.windows_shell, "open_named_event", return_value=fake_event) as open_ev, \
             patch.object(launcher, "_boot_status", side_effect=AssertionError("must not probe TCP after process_exited")):
            result = launcher._open_loading(config, candidate)  # type: ignore[arg-type]
        self.assertIsNone(result)
        open_ev.assert_called_once_with(r"Local\FSNE-boot-inst1")
        fake_event.wait.assert_called_once_with(30.0, process_handle=42)
        fake_event.close.assert_called_once_with()

    def test_open_loading_falls_back_cleanly_when_named_event_unavailable(self):
        candidate = Mock()
        candidate.poll.return_value = 1
        config = SimpleNamespace(host="127.0.0.1", port=18799, app_path="/fsne/", install_id="inst2")
        with patch.object(launcher, "os", SimpleNamespace(name="nt")), \
             patch.object(launcher.windows_shell, "open_named_event", return_value=None), \
             patch.object(launcher, "_boot_status", return_value=None) as boot_status:
            self.assertIsNone(launcher._open_loading(config, candidate))  # type: ignore[arg-type]
        boot_status.assert_called_once()


class Wave2UnifiedServerAndWaitTests(unittest.TestCase):
    """W2-2: Non-blocking Edge restore, UnifiedServer handoff, /__boot/wait Condition."""

    def test_open_concealed_does_not_block_500ms_in_process_wait(self):
        edge = object.__new__(desktop_browser.EdgeBrowser)
        edge.config = SimpleNamespace(host="127.0.0.1", port=8770, app_path="/fsne/", state_dir=Path("/nonexistent"))  # type: ignore[assignment]
        edge.edge = Path("msedge.exe")
        edge._last_process = None
        edge.snapshot = Mock(return_value={1})  # type: ignore[method-assign]

        proc = Mock()
        proc.poll.return_value = None
        proc.wait.side_effect = AssertionError("minimized launch must not block in process.wait(0.5)")
        catcher = Mock()
        catcher.start.return_value = True
        catcher.wait.return_value = SimpleNamespace(hwnd=99)

        with patch.object(desktop_browser.subprocess, "Popen", return_value=proc), \
             patch.object(desktop_browser.windows_shell, "AppWindowCatcher", return_value=catcher), \
             patch.object(desktop_browser.windows_shell, "maximize_window") as maximize:
            win = edge.open_concealed("http://127.0.0.1:8770/fsne/#fsne-window=0123456789abcdef")
        self.assertEqual(win, SimpleNamespace(hwnd=99))
        maximize.assert_called_once_with(SimpleNamespace(hwnd=99))
        proc.wait.assert_not_called()

    def test_open_concealed_raises_on_nonzero_edge_exit(self):
        edge = object.__new__(desktop_browser.EdgeBrowser)
        edge.config = SimpleNamespace(host="127.0.0.1", port=8770, app_path="/fsne/", state_dir=Path("/nonexistent"))  # type: ignore[assignment]
        edge.edge = Path("msedge.exe")
        edge._last_process = None
        edge.snapshot = Mock(return_value={1})  # type: ignore[method-assign]

        proc = Mock()
        proc.poll.return_value = 7
        catcher = Mock()
        catcher.start.return_value = True

        with patch.object(desktop_browser.subprocess, "Popen", return_value=proc), \
             patch.object(desktop_browser.windows_shell, "AppWindowCatcher", return_value=catcher), \
             self.assertRaises(desktop_browser.ContractError) as err:
            edge.open_concealed("http://127.0.0.1:8770/fsne/")
        self.assertEqual(err.exception.code, "browser_unavailable")

    def test_boot_state_wait_change_wakes_immediately_and_preserves_snapshot_schema(self):
        state = BootState()
        self.assertEqual(set(state.snapshot()), {"ready", "progress", "error", "painted"})

        result: dict = {}
        def waiter():
            result["data"] = state.wait_change(since=0, timeout=5.0)

        t0 = time.monotonic()
        thread = threading.Thread(target=waiter)
        thread.start()
        time.sleep(0.02)
        state.set_progress("Opening your data")
        thread.join(timeout=2.0)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 0.5)
        self.assertEqual(result["data"]["progress"], "Opening your data")
        self.assertGreaterEqual(result["data"]["seq"], 1)

        # Window-specific paint wakeup
        token = "0123456789abcdef"
        result.clear()
        def paint_waiter():
            result["data"] = state.wait_change(window=token, timeout=5.0)

        t1 = time.monotonic()
        thread2 = threading.Thread(target=paint_waiter)
        thread2.start()
        time.sleep(0.02)
        state.mark_painted(token)
        thread2.join(timeout=2.0)
        self.assertLess(time.monotonic() - t1, 0.5)
        self.assertIn(token, result["data"]["painted"])

    def test_unified_server_immediate_serving_and_atomic_boot_to_app_handoff(self):
        sock = _listener()
        state = BootState()
        httpd = UnifiedServer(sock, state, host="127.0.0.1")
        t0 = time.monotonic()
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            self.assertTrue(httpd.serving.wait(timeout=2.0))
            # Immediate serving.set() must not pay the 50 ms select timeout.
            self.assertLess(time.monotonic() - t0, 0.04)

            port = httpd.server_port
            # Boot phase: / serves splash, /api/runs returns 503, /__boot/wait wakes on painted.
            status, body = launcher._loopback_http("127.0.0.1", port, "GET", "/fsne/") or (0, b"")
            self.assertEqual(status, 200)
            self.assertIn(b'id="fsne-boot"', body)
            status, _ = launcher._loopback_http("127.0.0.1", port, "GET", "/fsne/api/runs") or (0, b"")
            self.assertEqual(status, 503)

            token = "fedcba9876543210"
            wait_res: list[dict | None] = []
            cfg = SimpleNamespace(host="127.0.0.1", port=port, app_path="/fsne/")
            wt = threading.Thread(target=lambda: wait_res.append(launcher._boot_wait(cfg, token, timeout=5.0)))  # type: ignore[arg-type]
            t_wait = time.monotonic()
            wt.start()
            time.sleep(0.02)
            p_status, _ = launcher._loopback_http("127.0.0.1", port, "POST", f"/fsne/__boot/painted?window={token}", body=b"") or (0, b"")
            self.assertEqual(p_status, 200)
            wt.join(timeout=2.0)
            self.assertLess(time.monotonic() - t_wait, 0.5)
            self.assertIsNotNone(wait_res[0])
            self.assertIn(token, wait_res[0]["painted"])  # type: ignore[index]

            # Atomic handoff to real app handler on the exact same server/socket!
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                store = Store(root / "runs", root / "history", start_worker=False)
                try:
                    store.lifecycle.ready()
                    handler_cls, diagnostics = make_handler(store, boot=state)
                    httpd.attach_app(handler_cls, diagnostics=diagnostics, app_control=None, store=store)
                    state.set_ready()

                    r_status, r_body = launcher._loopback_http("127.0.0.1", port, "GET", "/fsne/api/runs") or (0, b"")
                    self.assertEqual(r_status, 200)
                    self.assertEqual(json.loads(r_body), [])
                    b_status, b_body = launcher._loopback_http("127.0.0.1", port, "GET", "/fsne/__boot/wait?since=0&timeout=1.0") or (0, b"")
                    self.assertEqual(b_status, 200)
                    self.assertTrue(json.loads(b_body)["ready"])
                finally:
                    store.close()
        finally:
            state.close()
            httpd.shutdown()
            thread.join(timeout=5.0)
            httpd.interrupt_connections()
            httpd.server_close()


class Wave2FontAndBootDismissalTests(unittest.TestCase):
    """W2-3: Boot splash dismissal unblocked from external Google Fonts."""

    def test_offline_and_live_pages_defer_fonts_and_use_fast_fade(self):
        for inline in (True, False):
            page = render(inline=inline)
            head = page[:page.index("</head>")]
            self.assertNotIn("fonts.googleapis.com", head)
            self.assertIn("location.protocol !== 'http:' && location.protocol !== 'https:'", page)
            self.assertIn("transition:opacity .15s ease", page)
            self.assertIn("setTimeout(cleanup, 150)", page)
            self.assertNotIn("window.addEventListener('load', dismiss", page)


class Wave2SlimImportsAndGitHeadTests(unittest.TestCase):
    """W2-4: Slim launcher/backend imports + pure-Python .git/HEAD."""

    def test_launcher_import_boundary(self):
        code = (
            "import json, sys; import desktop.launcher; "
            "forbidden = [m for m in ('http.client', 'email', 'ssl', 'logging') if m in sys.modules]; "
            "print(json.dumps(forbidden))"
        )
        out = subprocess.check_output([sys.executable, "-c", code], cwd=ROOT, text=True).strip()
        self.assertEqual(json.loads(out), [])

    def test_server_main_import_boundary(self):
        code = (
            "import json, sys; import server.__main__; "
            "forbidden = [m for m in ('webbrowser', 'platform', 'importlib.metadata') if m in sys.modules]; "
            "print(json.dumps(forbidden))"
        )
        out = subprocess.check_output([sys.executable, "-c", code], cwd=ROOT, text=True).strip()
        self.assertEqual(json.loads(out), [])

    def test_read_git_head_handles_loose_packed_detached_worktree_and_non_repo(self):
        sha_main = "a" * 40
        sha_packed = "b" * 40
        sha_detached = "c" * 40
        sha_wt = "d" * 40

        with tempfile.TemporaryDirectory() as temp_str:
            root = Path(temp_str)

            # Non-repo -> None
            empty = root / "empty"
            empty.mkdir()
            self.assertIsNone(_read_git_head(empty))

            # 1. Loose ref
            repo1 = root / "loose"
            (repo1 / ".git" / "refs" / "heads").mkdir(parents=True)
            (repo1 / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (repo1 / ".git" / "refs" / "heads" / "main").write_text(sha_main + "\n", encoding="utf-8")
            self.assertEqual(_read_git_head(repo1), sha_main)

            # 2. Packed ref (loose ref missing)
            repo2 = root / "packed"
            (repo2 / ".git").mkdir(parents=True)
            (repo2 / ".git" / "HEAD").write_text("ref: refs/heads/release\n", encoding="utf-8")
            (repo2 / ".git" / "packed-refs").write_text(
                f"# pack-refs with: peeled\n{sha_main} refs/heads/other\n{sha_packed} refs/heads/release\n",
                encoding="utf-8",
            )
            self.assertEqual(_read_git_head(repo2), sha_packed)

            # 3. Detached HEAD
            repo3 = root / "detached"
            (repo3 / ".git").mkdir(parents=True)
            (repo3 / ".git" / "HEAD").write_text(sha_detached.upper() + "\n", encoding="utf-8")
            self.assertEqual(_read_git_head(repo3), sha_detached)

            # 4. Worktree (.git file -> gitdir + commondir packed-refs)
            common = root / "common-git"
            wt_gitdir = common / "worktrees" / "wt1"
            wt_gitdir.mkdir(parents=True)
            (wt_gitdir / "HEAD").write_text("ref: refs/heads/wt-branch\n", encoding="utf-8")
            (wt_gitdir / "commondir").write_text("../..\n", encoding="utf-8")
            (common / "packed-refs").write_text(f"{sha_wt} refs/heads/wt-branch\n", encoding="utf-8")
            wt_repo = root / "worktree-repo"
            wt_repo.mkdir()
            (wt_repo / ".git").write_text(f"gitdir: {wt_gitdir}\n", encoding="utf-8")
            self.assertEqual(_read_git_head(wt_repo), sha_wt)

            # 5. AppControl resolves build without spawning git
            cfg = runtime_config(repo1, "server", state_dir=root / "state", port=18791)
            lifecycle = create_lifecycle()
            with patch("server.updater.git", side_effect=AssertionError("must not spawn git for HEAD")):
                ctrl = AppControl(cfg, lifecycle, "inst", root / "runs", root / "history")
            self.assertEqual(ctrl.build, sha_main)


class Wave2StartupIoAndComTests(unittest.TestCase):
    """W2-5: custom_storage in /api/context, shortcut no-op skip, identity cache, stale cache pruning."""

    def test_api_context_reports_custom_storage_without_walking_dirs(self):
        with tempfile.TemporaryDirectory() as temp_str:
            root = Path(temp_str)
            settings_file = root / "settings.json"
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            server = make_server(store, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            def get_ctx() -> dict:
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    conn.request("GET", "/api/context")
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 200)
                    return json.loads(resp.read())
                finally:
                    conn.close()

            with patch.dict(os.environ, {"FSNE_SETTINGS_PATH": str(settings_file)}, clear=False):
                os.environ.pop("FSNE_RUNS_DIR", None)
                os.environ.pop("FSNE_HISTORY_DIR", None)
                self.assertFalse(get_ctx()["custom_storage"])
                save_settings(str(root / "custom-runs"), None)
                self.assertTrue(get_ctx()["custom_storage"])
                with patch.dict(os.environ, {"FSNE_RUNS_DIR": str(root / "env-runs")}):
                    self.assertFalse(get_ctx()["custom_storage"])

    def test_register_shortcuts_skips_noop_writes(self):
        with tempfile.TemporaryDirectory() as temp_str:
            root = Path(temp_str)
            checkout = root / "checkout"
            (checkout / "desktop" / "assets").mkdir(parents=True)
            (checkout / "desktop" / "assets" / "fsne.ico").write_bytes((ROOT / "desktop" / "assets" / "fsne.ico").read_bytes())
            pythonw = checkout / "pythonw.exe"
            pythonw.write_bytes(b"stub")
            cfg = RuntimeConfig(
                "FSNE", "inst", checkout, checkout / "python.exe", pythonw,
                root / "state", root / "state" / "logs" / "backend.log", "desktop", port=18793,
            )
            backend = _CountingLinkBackend(root / "shell")
            first = registration.register_shortcuts(cfg, backend=backend)
            self.assertEqual(len(first["registered"]), 3)  # type: ignore[arg-type]
            self.assertEqual(backend.write_calls, 3)

            # Repeat call with identical values must perform ZERO writes.
            second = registration.register_shortcuts(cfg, backend=backend)
            self.assertEqual(len(second["registered"]), 3)  # type: ignore[arg-type]
            self.assertEqual(backend.write_calls, 3)

    def test_shortcut_identity_cache_skips_repeat_repair_scan(self):
        with tempfile.TemporaryDirectory() as temp_str:
            root = Path(temp_str)
            cfg = runtime_config(ROOT, "desktop", state_dir=root / "state", port=18794)
            browser = Mock()
            identity = BrowserIdentity(Path("C:/Edge/msedge.exe"), ".P1", "MSEdge.127.0.0.1_/fsne/.P1")
            browser.shortcut_spec.return_value = Mock(app_id=identity.app_id)
            fake_reg = Mock()

            with patch.object(launcher, "_known_shortcuts_present", return_value=True), \
                 patch("importlib.util.find_spec", return_value=object()), \
                 patch("importlib.import_module", return_value=fake_reg):
                launcher.repair_observed_identity(cfg, browser, identity)
                self.assertEqual(fake_reg.repair_shortcuts.call_count, 1)
                # Second call with identical identity skips COM scan completely.
                launcher.repair_observed_identity(cfg, browser, identity)
                self.assertEqual(fake_reg.repair_shortcuts.call_count, 1)
                # Changed identity triggers repair again.
                identity2 = BrowserIdentity(Path("C:/Edge/msedge.exe"), ".P2", "MSEdge.127.0.0.1_/fsne/.P2")
                browser.shortcut_spec.return_value = Mock(app_id=identity2.app_id)
                launcher.repair_observed_identity(cfg, browser, identity2)
                self.assertEqual(fake_reg.repair_shortcuts.call_count, 2)

    def test_prune_stale_caches_keeps_active_and_newer_dirs(self):
        with tempfile.TemporaryDirectory() as temp_str:
            state = Path(temp_str)
            stale = state / "backend-cache-old"
            active = state / "backend-cache-active"
            newer = state / "backend-cache-newer"
            other = state / "logs"
            for d in (stale, active, newer, other):
                d.mkdir()
                (d / "file.txt").write_text("x", encoding="utf-8")
            now = time.time()
            os.utime(stale, (now - 120, now - 120))
            os.utime(active, (now - 120, now - 120))
            os.utime(newer, (now + 60, now + 60))

            server_main._prune_stale_caches(state, active, now)
            self.assertFalse(stale.exists())
            self.assertTrue(active.is_dir())
            self.assertTrue(newer.is_dir())
            self.assertTrue(other.is_dir())

    def test_storage_and_onboarding_js_avoid_startup_io_storms(self):
        storage_js = (ROOT / "ui" / "storage.js").read_text(encoding="utf-8")
        self.assertNotIn("loadStorage(true)", storage_js)
        onboarding_js = (ROOT / "ui" / "onboarding.js").read_text(encoding="utf-8")
        self.assertIn("context.custom_storage", onboarding_js)
        self.assertIn("pollTimer = setTimeout(poll, pollDelay())", onboarding_js)
        self.assertNotIn("\n      poll();\n", onboarding_js)


if __name__ == "__main__":
    unittest.main()

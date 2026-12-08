"""Real HTTP and process boundaries for the sidebar's application controls."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop.instance import runtime_config
from server.app import make_server
from server.runs import Store
from server.updater import AppControl, UpdateError


class AppControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "runs", self.root / "history", start_worker=False)
        self.store.lifecycle.ready()
        self.addCleanup(self.store.close)
        self.server = make_server(self.store, port=0)
        config = runtime_config(self.root, "server", state_dir=self.root / "state", port=self.server.server_port)
        self.control = AppControl(config, self.store.lifecycle, "test-instance", self.store.dir, self.store.history_dir)
        self.server.app_control = self.control
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02})
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.interrupt_connections()
        self.server.server_close()
        self.thread.join(5)

    def request(self, path="/fsne/api/app", body=None, headers=None, method=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request(method or ("GET" if body is None else "POST"), path,
                         body=None if body is None else json.dumps(body), headers=headers or {})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_status_is_not_counted_as_active_and_is_available_while_stopping(self):
        code, status = self.request()
        self.assertEqual(code, 200)
        self.assertEqual(status["operations"], [])
        self.assertEqual(status["instance"], "test-instance")
        self.assertEqual(status["pid"], os.getpid())
        self.control.quit(False)
        self.assertEqual(self.request()[1]["state"], "stopping")
        self.assertEqual(self.request("/api/runs")[0], 503)

    def test_foreign_missing_and_stale_control_headers_cannot_stop_or_update(self):
        for action in ("quit", "check-update", "update"):
            for headers in ({}, {"X-FSNE-Control": "old"},
                            {"X-FSNE-Control": "test-instance", "Origin": "https://foreign.example"}):
                code, _ = self.request("/fsne/api/app/" + action, {"confirm": True}, headers)
                self.assertEqual(code, 403)
                self.assertEqual(self.store.lifecycle.state(), "ready")
        self.assertEqual(self.request("/api/app/quit", method="GET")[0], 404)
        self.assertEqual(self.request("/api/app/quit", {}, {"X-FSNE-Control": "test-instance"})[0], 400)

    def test_active_work_needs_explicit_confirmation_and_publication_finishes(self):
        staging = self.store.lifecycle.admit("upload")
        publishing = self.store.lifecycle.admit("settlement")
        publishing.enter_publication()
        headers = {"X-FSNE-Control": "test-instance"}
        code, result = self.request("/api/app/quit", {"confirm": True, "revision": self.store.lifecycle.revision()}, headers)
        self.assertEqual((code, result["code"]), (409, "active_work"))
        self.assertFalse(staging.cancel_event.is_set())
        code, result = self.request("/api/app/quit", {"confirm": True, "confirm_active": True, "revision": self.store.lifecycle.revision()}, headers)
        self.assertEqual((code, result["accepted"]), (200, True))
        self.assertTrue(staging.cancel_event.is_set())
        self.assertFalse(publishing.cancel_event.is_set())
        staging.close()
        publishing.close()

    def test_handoff_rejects_changed_revision_and_in_flight_writes(self):
        headers = {"X-FSNE-Control": "test-instance"}
        revision = self.store.lifecycle.revision()
        self.store.lifecycle.changed()
        code, result = self.request("/api/app/quit", {"confirm": True, "revision": revision}, headers)
        self.assertEqual((code, result["code"]), (409, "invalid_request"))
        self.assertEqual(self.store.lifecycle.state(), "ready")
        with self.store.lifecycle.write_request(True):
            code, result = self.request("/api/app/quit", {"confirm": True, "revision": self.store.lifecycle.revision()}, headers)
        self.assertEqual((code, result["code"]), (409, "active_work"))
        self.assertEqual(self.store.lifecycle.state(), "ready")

    def test_update_errors_are_visible_and_status_is_unchanged(self):
        with patch.object(self.control, "check", side_effect=UpdateError("Network unavailable")):
            code, result = self.request("/api/app/check-update", {}, {"X-FSNE-Control": "test-instance"})
        self.assertEqual((code, result["error"]), (400, "Network unavailable"))
        self.assertEqual(self.request()[1]["state"], "ready")

    def test_ui_embeds_buttons_and_dialog_in_the_real_template(self):
        from ui.render import render
        html = render()
        self.assertIn('id="appUpdate"', html)
        self.assertIn('id="appQuit"', html)
        self.assertIn('id="appControlDialog"', html)
        self.assertIn("/check-update", html)
        self.assertNotIn("/*APP_CONTROLS*/", html)
        footer = html[html.index('<div class="foot">'):html.index('</aside>')]
        self.assertLess(footer.index('data-view="storage"'), footer.index('id="appUpdate"'))
        self.assertLess(footer.index('id="appUpdate"'), footer.index('id="appQuit"'))

    def test_confirmed_quit_exits_a_real_backend_and_releases_listener(self):
        env = {**os.environ, "FSNE_RUNS_DIR": str(self.root / "child-runs"),
               "FSNE_HISTORY_DIR": str(self.root / "child-history"), "POLARS_MAX_THREADS": "2"}
        log = self.root / "backend.log"
        state = self.root / "child-state"
        with log.open("w") as stream:
            proc = subprocess.Popen([sys.executable, "-m", "server", "--port", "0", "--state-dir", str(state)],
                                    cwd=Path(__file__).resolve().parent.parent, env=env,
                                    stdout=stream, stderr=subprocess.STDOUT)
        try:
            port = None
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                text = log.read_text()
                if "FSNE app on http://" in text:
                    port = int(text.split("FSNE app on http://127.0.0.1:")[1].split("/")[0])
                    break
                if proc.poll() is not None:
                    self.fail(text)
                time.sleep(0.05)
            self.assertIsNotNone(port, log.read_text())
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/fsne/api/app")
            response = conn.getresponse()
            status = json.loads(response.read())
            self.assertEqual(response.status, 200)
            conn.request("POST", "/fsne/api/app/quit", json.dumps({"confirm": True, "confirm_active": True, "revision": status["revision"]}),
                         {"X-FSNE-Control": status["instance"], "Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertTrue(json.loads(response.read())["accepted"])
            conn.close()
            self.assertEqual(proc.wait(timeout=15), 0, log.read_text())
            with self.assertRaises(OSError):
                http.client.HTTPConnection("127.0.0.1", port, timeout=1).connect()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()

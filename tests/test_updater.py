"""Consent and handoff tests use disposable Git repositories, never the app checkout."""
import http.server
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from desktop.instance import runtime_config
from server import update_finish
from server.lifecycle import create_lifecycle
from server.updater import AppControl, UpdateError, checkout_state, git, verify_update


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "app with spaces"
        self.repo.mkdir()
        self.run_git("init", "-b", "main")
        self.run_git("config", "user.name", "Test")
        self.run_git("config", "user.email", "test@localhost")
        (self.repo / "app.txt").write_text("original")
        (self.repo / "update.bat").write_text("@echo off\n")
        self.run_git("add", ".")
        self.run_git("commit", "-qm", "original")
        self.head = self.run_git("rev-parse", "HEAD").strip()
        self.remote = self.root / "remote.git"
        subprocess.run(["git", "clone", "--bare", str(self.repo), str(self.remote)], check=True, capture_output=True)
        self.run_git("remote", "add", "origin", str(self.remote))
        self.run_git("fetch", "origin")
        self.run_git("branch", "--set-upstream-to=origin/main")
        self.lifecycle = create_lifecycle()
        self.lifecycle.ready()
        self.config = runtime_config(self.repo, "server", state_dir=self.root / "state", port=8795)
        self.control = AppControl(self.config, self.lifecycle, "original-session", self.root / "runs", self.root / "history")
        self.control.enabled = True

    def run_git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True).stdout

    def publish(self):
        (self.repo / "app.txt").write_text("published")
        self.run_git("commit", "-qam", "published")
        target = self.run_git("rev-parse", "HEAD").strip()
        self.run_git("push", "origin", "main")
        self.run_git("reset", "--hard", self.head)
        return target

    def test_check_detects_latest_and_pins_the_exact_commit(self):
        target = self.publish()
        plan = self.control.check()
        self.assertTrue(plan["available"])
        self.assertEqual(plan["current"], self.head[:12])
        assert self.control.plan is not None
        self.assertEqual(self.control.plan["target"], target)
        self.assertFalse(plan["backup_required"])
        # Moving the remote-tracking name after consent cannot change the target.
        self.run_git("update-ref", "refs/remotes/origin/main", self.head)
        with patch.object(self.control, "_launch_helper") as helper:
            self.control.start(plan["token"], False, True)
        self.assertEqual(helper.call_args.args[0]["target"], target)
        self.assertEqual(self.lifecycle.state(), "stopping")

    def test_no_update_does_not_launch_or_stop(self):
        plan = self.control.check()
        self.assertFalse(plan["available"])
        with self.assertRaisesRegex(UpdateError, "up to date"):
            self.control.start(plan["token"], False, True)
        self.assertEqual(self.lifecycle.state(), "ready")

    def test_changed_files_need_backup_consent_and_are_not_modified_by_check(self):
        path = self.repo / "app.txt"
        path.write_text("local edits")
        plan = self.control.check()
        self.assertTrue(plan["backup_required"])
        self.assertTrue(plan["restore_only"])
        with self.assertRaisesRegex(UpdateError, "back up"):
            self.control.start(plan["token"], False, True)
        self.assertEqual(path.read_text(), "local edits")
        self.assertEqual(self.lifecycle.state(), "ready")
        with patch.object(self.control, "_launch_helper") as helper:
            self.control.start(plan["token"], True, True)
            helper.assert_called_once()

    def test_tracked_staged_and_untracked_contents_invalidate_approval(self):
        for kind in ("tracked", "staged", "untracked"):
            with self.subTest(kind=kind):
                self.run_git("reset", "--hard", self.head)
                path = self.repo / "new.txt"
                path.unlink(missing_ok=True)
                if kind == "untracked":
                    path.write_text("before")
                else:
                    path = self.repo / "app.txt"
                    path.write_text("before")
                    if kind == "staged":
                        self.run_git("add", ".")
                plan = self.control.check()
                path.write_text("after")
                with patch.object(self.control, "_launch_helper") as helper:
                    with self.assertRaisesRegex(UpdateError, "changed since"):
                        self.control.start(plan["token"], True, True)
                    helper.assert_not_called()
                self.assertEqual(self.lifecycle.state(), "ready")

    def test_expired_wrong_token_and_unconfirmed_action_do_not_stop(self):
        self.publish()
        plan = self.control.check()
        for token, confirm in [("wrong", True), (plan["token"], False)]:
            with self.assertRaises(UpdateError):
                self.control.start(token, False, confirm)
        assert self.control.plan is not None
        self.control.plan["expires"] = 0
        with self.assertRaisesRegex(UpdateError, "expired"):
            self.control.start(plan["token"], False, True)
        self.assertEqual(self.lifecycle.state(), "ready")

    def test_helper_failure_keeps_backend_and_active_work_alive(self):
        self.publish()
        plan = self.control.check()
        operation = self.lifecycle.admit("publication")
        operation.enter_publication()
        with (patch.object(self.control, "_launch_helper", side_effect=UpdateError("helper refused")),
              self.assertRaisesRegex(UpdateError, "helper refused")):
            self.control.start(plan["token"], False, True)
        self.assertFalse(self.control.started)
        self.assertEqual(self.lifecycle.state(), "ready")
        self.assertFalse(operation.cancel_event.is_set())
        operation.close()

    def test_duplicate_handoff_is_idempotent_and_preserves_publication(self):
        self.publish()
        plan = self.control.check()
        staging = self.lifecycle.admit("pipeline")
        publishing = self.lifecycle.admit("settlement")
        publishing.enter_publication()
        with patch.object(self.control, "_launch_helper") as helper:
            self.control.start(plan["token"], False, True)
            self.control.start(plan["token"], False, True)
            helper.assert_called_once()
        self.assertTrue(staging.cancel_event.is_set())
        self.assertFalse(publishing.cancel_event.is_set())
        staging.close()
        publishing.close()

    def test_external_storage_is_required_before_fetch_or_stop(self):
        for field in ("runs_dir", "history_dir"):
            original = getattr(self.control, field)
            setattr(self.control, field, self.repo / field)
            with self.assertRaisesRegex(UpdateError, "outside"):
                self.control.check()
            setattr(self.control, field, original)
        self.assertEqual(self.lifecycle.state(), "ready")

    def test_unpublished_branch_and_git_failures_keep_backend_running(self):
        self.run_git("branch", "--unset-upstream")
        with self.assertRaises(UpdateError):
            self.control.check()
        self.assertEqual(self.lifecycle.state(), "ready")
        with (patch("server.updater.subprocess.run", side_effect=FileNotFoundError),
              self.assertRaisesRegex(UpdateError, "Could not run Git")):
            git(self.repo, "status")

    def test_batch_verifier_rechecks_approval_after_parent_exit(self):
        state, _ = checkout_state(self.repo)
        with patch.dict(os.environ, {"FSNE_UPDATE_ROOT": str(self.repo), "FSNE_UPDATE_STATE": state}):
            verify_update()
            (self.repo / "app.txt").write_text("changed during shutdown")
            with self.assertRaisesRegex(UpdateError, "after approval"):
                verify_update()

    def test_helper_copies_scripts_and_retains_restart_configuration(self):
        self.publish()
        self.control.check()
        assert self.control.plan is not None
        process = Mock()
        process.poll.return_value = None
        captured = {}

        def spawn(argv, **kwargs):
            captured["argv"] = argv
            captured["env"] = kwargs["env"]
            job = kwargs["cwd"]
            (job / "ready").write_text("ready")
            return process

        with patch("server.updater.subprocess.Popen", side_effect=spawn):
            self.control._launch_helper(self.control.plan, False)
        job = next((self.config.state_dir / "updates").glob("update-*"))
        helper = (job / "update_helper.bat").read_text(encoding="utf-8")
        finish = (job / "finish.py").read_text(encoding="utf-8")
        self.assertEqual(captured["argv"][1:], ["/d", "/c", "call", "update_helper.bat"])
        self.assertTrue(captured["argv"][0].lower().endswith("cmd.exe"))
        self.assertEqual(captured["env"]["FSNE_UPDATE_ROOT"], str(self.repo))
        self.assertEqual(captured["env"]["FSNE_UPDATE_TARGET"], self.control.plan["target"])
        self.assertEqual(captured["env"]["FSNE_UPDATE_HEAD"], self.control.plan["head"])
        self.assertEqual(captured["env"]["FSNE_UPDATE_STATE"], self.control.plan["state"])
        self.assertEqual(captured["env"]["FSNE_UPDATE_BACKUP"], "")
        self.assertEqual(captured["env"]["FSNE_UPDATE_RESULT"], str(job / "installed"))
        self.assertEqual(captured["env"]["FSNE_UPDATE_PARENT"], str(os.getpid()))
        self.assertTrue(captured["env"]["FSNE_UPDATE_PARENT_IMAGE"])
        for forbidden in ("powershell", "pwsh", "wscript", "cscript", "mshta", "timeout /t"):
            self.assertNotIn(forbidden, helper.lower())
        self.assertIn(') 9>>"%FSNE_JOB%..\\update.lock"', helper)
        self.assertLess(helper.index(') 9>>"%FSNE_JOB%..\\update.lock"'), helper.index('"%FSNE_JOB%finish.py"'))
        self.assertIn('"desktop" / "windows" / "FSNE.exe"', finish)
        self.assertIn('"runtime" / "windows-x64" / "fsne.exe"', finish)
        self.assertEqual((job / "update.bat").read_bytes(), (self.repo / "update.bat").read_bytes())
        config = json.loads((job / "config.json").read_text())
        self.assertEqual(config["target"], self.control.plan["target"])
        self.assertEqual(config["state"], self.control.plan["state"])
        self.assertEqual(config["runsDir"], str(self.root / "runs"))
        self.assertIn("--port", config["launchArgs"])
        self.assertIn("8795", config["launchArgs"])
        self.assertIn("--port 8795", config["commandLine"])
        self.assertFalse(config["desktop"])
        process.kill.assert_not_called()

    def test_helper_launch_uses_cmd_without_requiring_path(self):
        windows = self.root / "Windows with spaces"
        cmd = windows / "System32/cmd.exe"
        process = Mock()
        process.poll.return_value = None

        def spawn(argv, **kwargs):
            if argv[0] != str(cmd):
                raise FileNotFoundError(2, "The system cannot find the file specified")
            (kwargs["cwd"] / "ready").write_text("ready")
            return process

        plan = {"target": self.head, "head": self.head, "state": "approved"}
        with (patch.dict(os.environ, {"SYSTEMROOT": str(windows), "PATH": ""}, clear=False),
              patch("server.updater.subprocess.Popen", side_effect=spawn)):
            self.control._launch_helper(plan, False)
        process.kill.assert_not_called()

    def test_helper_launch_falls_back_to_comspec_when_systemroot_missing(self):
        comspec = str(self.root / "custom/cmd.exe")
        process = Mock()
        process.poll.return_value = None

        def spawn(argv, **kwargs):
            self.assertEqual(argv[0], comspec)
            (kwargs["cwd"] / "ready").write_text("ready")
            return process

        plan = {"target": self.head, "head": self.head, "state": "approved"}
        env = {k: v for k, v in os.environ.items() if k.upper() != "SYSTEMROOT"}
        env["COMSPEC"] = comspec
        env["PATH"] = ""
        with (patch.dict(os.environ, env, clear=True),
              patch("server.updater.subprocess.Popen", side_effect=spawn)):
            self.control._launch_helper(plan, False)
        process.kill.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows process creation")
    def test_real_helper_becomes_ready_without_path(self):
        # Start the shipped cmd.exe helper, but never let it update the test checkout.
        # It waits for this process, so explicitly disarm it before leaving.
        spawn = subprocess.Popen
        processes = []

        def capture(*args, **kwargs):
            process = spawn(*args, **kwargs)
            processes.append(process)
            return process

        plan = {"target": self.head, "head": self.head, "state": "approved"}
        try:
            with (patch.dict(os.environ, {"PATH": ""}),
                  patch("server.updater.subprocess.Popen", side_effect=capture)):
                self.control._launch_helper(plan, False)
            self.assertEqual(len(processes), 1)
            self.assertIsNone(processes[0].poll())
        finally:
            for process in processes:
                if process.poll() is None:
                    subprocess.run(
                        [str(Path(os.environ["SYSTEMROOT"]) / "System32/taskkill.exe"), "/F", "/T", "/PID", str(process.pid)],
                        check=False, capture_output=True,
                    )
                process.wait(timeout=5)

    def test_launch_failure_records_the_reason_and_keeps_fsne_running(self):
        self.publish()
        plan = self.control.check()
        error = PermissionError(13, "Access is denied")
        spawn = subprocess.Popen

        def refuse_helper(argv, **kwargs):
            if str(argv[0]).lower().endswith("cmd.exe"):
                raise error
            return spawn(argv, **kwargs)

        with (patch("server.updater.subprocess.Popen", side_effect=refuse_helper),
              self.assertRaisesRegex(UpdateError, "Access is denied") as raised):
            self.control.start(plan["token"], False, True)
        self.assertEqual(self.lifecycle.state(), "ready")
        self.assertFalse(self.control.started)
        job = next((self.config.state_dir / "updates").glob("update-*"))
        self.assertIn("Access is denied", (job / "helper.log").read_text())
        self.assertIn(str(job), str(raised.exception))
        self.assertNotIn("run update.bat", str(raised.exception))

    def test_desktop_handoff_reuses_the_desktop_launcher_and_instance_settings(self):
        self.publish()
        self.control.check()
        assert self.control.plan is not None
        self.control.config = runtime_config(self.repo, "desktop", state_dir=self.root / "state", port=8795)
        process = Mock()
        process.poll.return_value = None

        def spawn(*args, **kwargs):
            (kwargs["cwd"] / "ready").write_text("ready")
            return process

        with patch("server.updater.subprocess.Popen", side_effect=spawn):
            self.control._launch_helper(self.control.plan, False)
        job = next((self.config.state_dir / "updates").glob("update-*"))
        config = json.loads((job / "config.json").read_text())
        self.assertTrue(config["desktop"])
        self.assertEqual(config["launchArgs"], ["--state-dir", str(self.config.state_dir), "--port", "8795"])
        self.assertIn("--port 8795", config["commandLine"])
        self.assertIn(str(self.config.state_dir), config["commandLine"])

    def test_failed_handshake_disarms_helper(self):
        self.publish()
        self.control.check()
        assert self.control.plan is not None
        process = Mock()
        process.poll.return_value = None
        with (patch("server.updater.subprocess.Popen", return_value=process),
              patch("server.updater.time.monotonic", side_effect=[0, 11]),
              self.assertRaisesRegex(UpdateError, "did not become ready")):
            self.control._launch_helper(self.control.plan, False)
        process.kill.assert_called_once()
        process.wait.assert_called_once_with(timeout=5)


class UpdateFinishTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.job = Path(self.temp.name) / "update-job"
        self.job.mkdir()
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()

    def _start_health_server(self, responses: list[dict]):
        remaining = list(responses)

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/fsne/api/app":
                    self.send_response(404)
                    self.end_headers()
                    return
                payload = remaining.pop(0) if len(remaining) > 1 else remaining[0]
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                return

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(5)))
        return server.server_port

    def test_clean_restart_env_strips_updater_vars_and_keeps_storage_overrides(self):
        cleaned = update_finish.clean_restart_env({
            "FSNE_UPDATE_ROOT": "C:/repo",
            "fsne_update_target": "abc",
            "FSNE_NO_PAUSE": "1",
            "FSNE_RUNS_DIR": "D:/runs",
            "FSNE_HISTORY_DIR": "D:/history",
        })
        self.assertEqual(cleaned, {"FSNE_RUNS_DIR": "D:/runs", "FSNE_HISTORY_DIR": "D:/history"})

    def test_restart_and_verify_confirms_health_and_writes_success(self):
        good = {
            "app": "fsne",
            "build": "target-sha",
            "instance": "new-instance",
            "state": "ready",
            "desktop_ready": True,
            "storage": {"runs_dir": "/data/runs", "history_dir": "/data/history"},
        }
        port = self._start_health_server([
            {**good, "instance": "old-instance"},  # old backend still shutting down
            {**good, "desktop_ready": False},      # Desktop window not ready yet
            {**good, "build": "wrong-sha"},        # wrong version
            good,
        ])
        config = {
            "repo": str(self.repo),
            "target": "target-sha",
            "instance": "old-instance",
            "desktop": True,
            "host": "127.0.0.1",
            "port": port,
            "runsDir": "/data/runs",
            "historyDir": "/data/history",
            "launchArgs": ["--state-dir", str(self.repo / "state"), "--port", str(port)],
        }
        (self.job / "config.json").write_text(json.dumps(config), encoding="utf-8")
        spawned = {}

        def fake_popen(argv, **kwargs):
            spawned["argv"] = argv
            spawned["cwd"] = kwargs["cwd"]
            spawned["env"] = kwargs["env"]
            spawned["close_fds"] = kwargs["close_fds"]
            return Mock()

        with (patch.dict(os.environ, {"FSNE_UPDATE_ROOT": "x", "FSNE_NO_PAUSE": "1", "FSNE_RUNS_DIR": "/data/runs"}),
              patch("server.update_finish.subprocess.Popen", side_effect=fake_popen)):
            update_finish.restart_and_verify(self.job, config, timeout=5.0, poll_interval=0.02)

        self.assertEqual(spawned["argv"][0], str(self.repo / "desktop/windows/FSNE.exe"))
        self.assertEqual(spawned["argv"][1:], config["launchArgs"])
        self.assertEqual(spawned["cwd"], str(self.repo))
        self.assertTrue(spawned["close_fds"])
        self.assertNotIn("FSNE_UPDATE_ROOT", spawned["env"])
        self.assertNotIn("FSNE_NO_PAUSE", spawned["env"])
        self.assertEqual(spawned["env"]["FSNE_RUNS_DIR"], "/data/runs")
        result = json.loads((self.job / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "success")

    def test_restart_uses_fsne_exe_in_server_mode_and_warns_on_timeout(self):
        port = self._start_health_server([{"app": "fsne", "state": "starting"}])
        config = {
            "repo": str(self.repo),
            "target": "target-sha",
            "instance": "old-instance",
            "desktop": False,
            "host": "127.0.0.1",
            "port": port,
            "runsDir": "/data/runs",
            "historyDir": "/data/history",
            "launchArgs": ["-B", "start.py", "--port", str(port)],
        }
        (self.job / "config.json").write_text(json.dumps(config), encoding="utf-8")
        spawned = {}

        def fake_popen(argv, **kwargs):
            spawned["argv"] = argv
            return Mock()

        with (patch("server.update_finish.subprocess.Popen", side_effect=fake_popen),
              patch("server.update_finish.wait_for_restart", return_value=False),
              patch("server.update_finish.show_warning") as warn):
            exit_code = update_finish.main([], job=self.job)

        self.assertEqual(exit_code, 1)
        self.assertEqual(spawned["argv"][0], str(self.repo / "runtime/windows-x64/fsne.exe"))
        result = json.loads((self.job / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "failed")
        self.assertIn("did not confirm a successful restart", result["message"])
        warn.assert_called_once()
        self.assertEqual(warn.call_args.args[0], "FSNE restart needs attention")

    def test_failed_mode_writes_result_and_warns(self):
        with patch("server.update_finish.show_warning") as warn:
            exit_code = update_finish.main(["--failed", "parent_timeout"], job=self.job)
        self.assertEqual(exit_code, 1)
        result = json.loads((self.job / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "failed")
        self.assertIn("did not close within two minutes", result["message"])
        warn.assert_called_once_with("FSNE update needs attention", result["message"], self.job)

    def test_restart_fails_fast_when_spawned_process_exits_nonzero(self):
        port = self._start_health_server([{"app": "fsne", "state": "starting"}])
        config = {
            "repo": str(self.repo),
            "target": "target-sha",
            "instance": "old-instance",
            "desktop": True,
            "host": "127.0.0.1",
            "port": port,
            "runsDir": "/data/runs",
            "historyDir": "/data/history",
            "launchArgs": [],
        }
        (self.job / "config.json").write_text(json.dumps(config), encoding="utf-8")
        crashed = Mock()
        crashed.poll.return_value = 3221225477
        started = time.monotonic()
        with (patch("server.update_finish.subprocess.Popen", return_value=crashed),
              patch("server.update_finish.show_warning") as warn):
            exit_code = update_finish.main([], job=self.job)
        elapsed = time.monotonic() - started
        self.assertEqual(exit_code, 1)
        self.assertLess(elapsed, 2.0)
        result = json.loads((self.job / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "failed")
        self.assertIn("exited unexpectedly on restart (code 3221225477)", result["message"])
        diag = json.loads((self.job / "restart-diagnostics.json").read_text(encoding="utf-8"))
        self.assertEqual(diag["exit_code"], 3221225477)
        self.assertIn("3221225477", diag["reason"])
        warn.assert_called_once()

    def test_restart_records_diagnostics_on_desktop_ready_timeout(self):
        not_ready = {
            "app": "fsne",
            "build": "target-sha",
            "instance": "new-instance",
            "state": "ready",
            "desktop_ready": False,
            "storage": {"runs_dir": "/data/runs", "history_dir": "/data/history"},
        }
        port = self._start_health_server([not_ready])
        config = {
            "repo": str(self.repo),
            "target": "target-sha",
            "instance": "old-instance",
            "desktop": True,
            "host": "127.0.0.1",
            "port": port,
            "runsDir": "/data/runs",
            "historyDir": "/data/history",
            "launchArgs": [],
        }
        alive = Mock()
        alive.poll.return_value = None
        with patch("server.update_finish.subprocess.Popen", return_value=alive):
            with self.assertRaises(RuntimeError) as ctx:
                update_finish.restart_and_verify(self.job, config, timeout=0.1, poll_interval=0.02)
        self.assertIn("did not confirm a successful restart", str(ctx.exception))
        diag = json.loads((self.job / "restart-diagnostics.json").read_text(encoding="utf-8"))
        self.assertEqual(diag["reason"], "desktop_ready is false")
        self.assertEqual(diag["last_health"]["state"], "ready")


if __name__ == "__main__":
    unittest.main()

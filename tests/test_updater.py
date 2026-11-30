"""Consent and handoff tests use disposable Git repositories, never the app checkout."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from desktop.instance import runtime_config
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

        def spawn(*args, **kwargs):
            job = kwargs["cwd"]
            (job / "ready").write_text("helper pid")
            return process

        with patch("server.updater.subprocess.Popen", side_effect=spawn):
            self.control._launch_helper(self.control.plan, False)
        job = next((self.config.state_dir / "updates").glob("update-*"))
        helper = (job / "update.ps1").read_text()
        self.assertIn("$runtime = if ($config.desktop) { 'runtime\\windows-x64\\pythonw.exe' } "
                      "else { 'runtime\\windows-x64\\fsne.exe' }", helper)
        self.assertEqual((job / "update.bat").read_bytes(), (self.repo / "update.bat").read_bytes())
        config = json.loads((job / "config.json").read_text())
        self.assertEqual(config["target"], self.control.plan["target"])
        self.assertEqual(config["state"], self.control.plan["state"])
        self.assertEqual(config["runsDir"], str(self.root / "runs"))
        self.assertIn("--port 8795", config["commandLine"])
        self.assertFalse(config["desktop"])
        process.kill.assert_not_called()

    def test_helper_launch_does_not_require_powershell_on_path(self):
        windows = self.root / "Windows with spaces"
        powershell = windows / "System32/WindowsPowerShell/v1.0/powershell.exe"
        process = Mock()
        process.poll.return_value = None

        def spawn(argv, **kwargs):
            if argv[0] != str(powershell):
                raise FileNotFoundError(2, "The system cannot find the file specified")
            (kwargs["cwd"] / "ready").write_text("helper pid")
            return process

        plan = {"target": self.head, "head": self.head, "state": "approved"}
        with (patch.dict(os.environ, {"SYSTEMROOT": str(windows), "PATH": ""}),
              patch("server.updater.subprocess.Popen", side_effect=spawn)):
            self.control._launch_helper(plan, False)
        process.kill.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows process creation")
    def test_real_helper_becomes_ready_without_powershell_on_path(self):
        # Start the shipped helper, but never let it update the test checkout.
        # It waits for this process, so explicitly disarm it before leaving.
        spawn = subprocess.Popen
        processes = []

        def capture(*args, **kwargs):
            process = spawn(*args, **kwargs)
            processes.append(process)
            return process

        plan = {"target": self.head, "head": self.head, "state": "approved"}
        try:
            with (patch.dict(os.environ, {"PATH": str(Path(os.environ["SYSTEMROOT"]) / "System32")}),
                  patch("server.updater.subprocess.Popen", side_effect=capture)):
                self.control._launch_helper(plan, False)
            self.assertEqual(len(processes), 1)
            self.assertIsNone(processes[0].poll())
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)

    def test_launch_failure_records_the_reason_and_keeps_fsne_running(self):
        self.publish()
        plan = self.control.check()
        error = PermissionError(13, "Access is denied")
        spawn = subprocess.Popen

        def refuse_helper(argv, **kwargs):
            if str(argv[0]).endswith("powershell.exe"):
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
            (kwargs["cwd"] / "ready").write_text("helper pid")
            return process

        with patch("server.updater.subprocess.Popen", side_effect=spawn):
            self.control._launch_helper(self.control.plan, False)
        job = next((self.config.state_dir / "updates").glob("update-*"))
        config = json.loads((job / "config.json").read_text())
        self.assertTrue(config["desktop"])
        self.assertIn("-m desktop", config["commandLine"])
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


if __name__ == "__main__":
    unittest.main()

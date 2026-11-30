"""Cross-process tests for data-root ownership and rollback."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop.contracts import ContractError, DataRoots
from server import ownership
from server.ownership import acquire_roots, resolve_roots, settings_lock, settings_path


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fsne-c3-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.roots = DataRoots(self.root / "runs", self.root / "history")
        self.processes = []
        self.addCleanup(self.stop_processes)

    def stop_processes(self):
        for process in self.processes:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def holder(self, roots):
        script = ("import sys; from pathlib import Path; "
                  "from desktop.contracts import DataRoots; from server.ownership import acquire_roots; "
                  "lease=acquire_roots(DataRoots(Path(sys.argv[1]),Path(sys.argv[2]))); "
                  "print('READY',flush=True); sys.stdin.readline(); lease.close()")
        process = subprocess.Popen([sys.executable, "-c", script, str(roots.runs), str(roots.history)],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.processes.append(process)
        assert process.stdout is not None and process.stderr is not None
        line = process.stdout.readline().strip()
        if line != "READY":
            self.fail(f"owner did not start: {line}, {process.stderr.read()}")
        return process

    def test_process_conflict_alias_and_death_release(self):
        self.roots.runs.mkdir()
        self.roots.history.mkdir()
        owner = self.holder(self.roots)
        with self.assertRaises(ContractError) as error:
            acquire_roots(self.roots)
        self.assertEqual(error.exception.code, "lease_conflict")
        alias = self.root / "runs-alias"
        try:
            alias.symlink_to(self.roots.runs, target_is_directory=True)
        except OSError:
            alias = self.roots.runs / ".." / self.roots.runs.name
        with self.assertRaises(ContractError) as error:
            acquire_roots(DataRoots(alias, self.root / "other"))
        self.assertEqual(error.exception.code, "lease_conflict")
        other = acquire_roots(DataRoots(self.root / "free1", self.root / "free2"))
        other.close()
        owner.kill()
        owner.wait(timeout=5)
        acquired = acquire_roots(self.roots)
        acquired.close()

    def test_uncreated_root_conflict_survives_creation(self):
        owner = self.holder(self.roots)
        self.roots.runs.mkdir()
        self.roots.history.mkdir()
        with self.assertRaises(ContractError) as error:
            acquire_roots(self.roots)
        self.assertEqual(error.exception.code, "lease_conflict")
        owner.kill()
        owner.wait(timeout=5)
        lease = acquire_roots(self.roots)
        lease.verify_roots()
        lease.close()

    @unittest.skipUnless(sys.platform == "win32", "requires native Windows")
    def test_windows_case_and_short_name_aliases(self):
        if sys.platform != "win32":
            self.skipTest("requires native Windows")
            return
        import ctypes

        self.roots.runs.mkdir()
        self.roots.history.mkdir()
        self.holder(self.roots)
        for alias in (Path(str(self.roots.runs).swapcase()),):
            with self.assertRaises(ContractError) as error:
                acquire_roots(DataRoots(alias, self.root / "other"))
            self.assertEqual(error.exception.code, "lease_conflict")
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetShortPathNameW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
        kernel.GetShortPathNameW.restype = ctypes.c_uint32
        buf = ctypes.create_unicode_buffer(32768)
        if not kernel.GetShortPathNameW(str(self.roots.runs), buf, len(buf)):
            self.skipTest("short path alias unavailable")
        if buf.value.lower() == str(self.roots.runs).lower():
            self.skipTest("8.3 names disabled on volume")
        with self.assertRaises(ContractError) as error:
            acquire_roots(DataRoots(Path(buf.value), self.root / "other"))
        self.assertEqual(error.exception.code, "lease_conflict")

    @unittest.skipUnless(sys.platform == "win32", "requires native Windows")
    def test_windows_absent_case_alias_before_and_after_creation(self):
        owner = self.holder(self.roots)
        alias = Path(str(self.roots.runs).swapcase())
        for created in (False, True):
            if created:
                self.roots.runs.mkdir()
            with self.assertRaises(ContractError) as error:
                acquire_roots(DataRoots(alias, self.root / "other"))
            self.assertEqual(error.exception.code, "lease_conflict")
        owner.kill()
        owner.wait(timeout=5)

    @unittest.skipUnless(sys.platform == "win32", "requires native Windows")
    def test_windows_junction_alias(self):
        self.roots.runs.mkdir()
        self.roots.history.mkdir()
        junction = self.root / "junction"
        result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(self.roots.runs)],
                                capture_output=True, text=True, timeout=10)
        if result.returncode:
            self.skipTest(f"junction creation unavailable: {result.stderr}")
        self.holder(self.roots)
        with self.assertRaises(ContractError) as error:
            acquire_roots(DataRoots(junction, self.root / "other"))
        self.assertEqual(error.exception.code, "lease_conflict")
        junction.rmdir()

    def test_failed_replacement_retains_old_and_rolls_back_addition(self):
        self.roots.runs.mkdir()
        meta = self.roots.runs / "meta.json"
        settings = self.root / "settings.json"
        meta.write_text('{"status":"running"}')
        settings.write_text('{"runs_dir":"old"}')
        def fingerprint():
            return tuple(hashlib.sha256(p.read_bytes()).hexdigest() for p in (meta, settings))

        before = fingerprint()
        old = acquire_roots(self.roots)
        self.addCleanup(old.close)
        conflict = DataRoots(self.root / "z-conflict", self.root / "occupied-history")
        self.holder(conflict)
        with self.assertRaises(ContractError):
            old.prepare_replacement(DataRoots(self.root / "a-added", conflict.runs))
        self.assertEqual(fingerprint(), before)
        with self.assertRaises(ContractError):
            acquire_roots(DataRoots(self.roots.runs, self.root / "third"))
        free = acquire_roots(DataRoots(self.root / "a-added", self.root / "fourth"))
        free.close()
        old.verify_roots()

    def test_inverse_switches_conflict_without_releasing_originals(self):
        script = '''
import sys
from pathlib import Path
from desktop.contracts import ContractError, DataRoots
from server.ownership import acquire_roots
p = [Path(v) for v in sys.argv[1:]]
lease = acquire_roots(DataRoots(p[0], p[1]))
print("READY", flush=True)
sys.stdin.readline()
try:
    lease.prepare_replacement(DataRoots(p[0], p[2]))
    print("UNEXPECTED", flush=True)
except ContractError as exc:
    print(exc.code, flush=True)
sys.stdin.readline()
lease.close()
'''
        a, b, c, d = (self.root / name for name in ("a", "b", "c", "d"))
        children = []
        for args in ((a, b, c), (c, d, a)):
            process = subprocess.Popen([sys.executable, "-c", script, *(str(p) for p in args)],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.processes.append(process)
            children.append(process)
            assert process.stdout is not None
            self.assertEqual(process.stdout.readline().strip(), "READY")
        for process in children:
            assert process.stdin is not None
            process.stdin.write("go\n")
            process.stdin.flush()
        for process in children:
            assert process.stdout is not None
            self.assertEqual(process.stdout.readline().strip(), "lease_conflict")
        for root in (a, b, c, d):
            with self.assertRaises(ContractError):
                acquire_roots(DataRoots(root, self.root / "free"))
        for process in children:
            assert process.stdin is not None
            process.stdin.write("done\n")
            process.stdin.flush()
            self.assertEqual(process.wait(timeout=5), 0)

    def test_replacement_reuses_and_transfers_leases(self):
        old = acquire_roots(self.roots)
        self.addCleanup(old.close)
        with old.prepare_replacement(DataRoots(self.roots.runs, self.root / "new-history")) as txn:
            with self.assertRaises(ContractError):
                acquire_roots(DataRoots(self.root / "new-history", self.root / "third"))
            new = txn.commit()
        self.addCleanup(new.close)
        old.close()
        new.verify_roots()
        released = acquire_roots(DataRoots(self.roots.history, self.root / "fourth"))
        released.close()
        with self.assertRaises(ContractError):
            acquire_roots(DataRoots(self.roots.runs, self.root / "third"))

    @unittest.skipIf(sys.platform == "win32", "portable file descriptor fault injection")
    def test_commit_continues_if_obsolete_close_fails(self):
        old = acquire_roots(self.roots)
        self.addCleanup(old.close)
        transaction = old.prepare_replacement(DataRoots(self.root / "new-runs", self.root / "new-history"))
        self.addCleanup(transaction.close)
        original = ownership._LockHandle.close
        attempted = []

        def close_with_failure(lock):
            attempted.append(lock)
            if len(attempted) == 1:
                raise OSError("injected close failure")
            original(lock)

        with patch.object(ownership._LockHandle, "close", close_with_failure):
            new = transaction.commit()
        self.addCleanup(new.close)
        self.assertEqual(len(attempted), 2)
        original(attempted[0])
        new.verify_roots()
        old.close()
        new.verify_roots()

    def test_missing_root_identity_stable_after_creation_and_nested_rejected(self):
        lease = acquire_roots(self.roots)
        self.addCleanup(lease.close)
        self.roots.runs.mkdir()
        self.roots.history.mkdir()
        lease.verify_roots()
        with self.assertRaises(ContractError):
            acquire_roots(DataRoots(self.root / "same", self.root / "same" / "nested"))

    def test_verify_detects_retargeted_alias_and_closed_lease(self):
        first, second = self.root / "first", self.root / "second"
        first.mkdir()
        second.mkdir()
        alias = self.root / "alias"
        try:
            alias.symlink_to(first, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        lease = acquire_roots(DataRoots(alias, self.root / "history"))
        self.addCleanup(lease.close)
        lease.verify_roots()
        alias.unlink()
        alias.symlink_to(second, target_is_directory=True)
        with self.assertRaises(ContractError) as error:
            lease.verify_roots()
        self.assertEqual(error.exception.code, "unsupported_root")
        lease.close()
        with self.assertRaises(ContractError):
            lease.verify_roots()

    def test_replacement_verifies_new_roots_and_rejects_alias_swap(self):
        first, second = self.root / "first", self.root / "second"
        first.mkdir()
        second.mkdir()
        alias = self.root / "alias"
        try:
            alias.symlink_to(first, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        old = acquire_roots(self.roots)
        self.addCleanup(old.close)
        with old.prepare_replacement(DataRoots(alias, self.root / "new-history")) as txn:
            (self.root / "new-history").mkdir()
            txn.verify_roots()
            alias.unlink()
            alias.symlink_to(second, target_is_directory=True)
            with self.assertRaises(ContractError) as error:
                txn.verify_roots()
            self.assertEqual(error.exception.code, "unsupported_root")
        with self.assertRaises(ContractError):
            txn.verify_roots()
        old.verify_roots()
        released = acquire_roots(DataRoots(self.root / "new-history", self.root / "free"))
        released.close()

    def test_guid_directory_walk_is_independent_of_pathlib_version(self):
        root = "\\\\?\\Volume{12345678-1234-1234-1234-123456789abc}\\"
        self.assertEqual(ownership._windows_volume_directories(root + "one\\two", is_directory=True),
                         [root, root + "one", root + "one\\two"])
        self.assertEqual(ownership._windows_volume_directories(root + "one\\file", is_directory=False),
                         [root, root + "one"])
        self.assertEqual(ownership._windows_volume_directories(root, is_directory=True), [root])

    def test_stopped_windows_owner_fails_verification(self):
        dead = ownership._WindowsLock.__new__(ownership._WindowsLock)
        dead._thread = threading.Thread(target=lambda: None)
        dead._thread.start()
        dead._thread.join()
        lease = ownership._LeaseSet(self.roots, {"dead": dead}, ("a", "b"))
        with self.assertRaises(ContractError) as error:
            lease.verify_roots()
        self.assertEqual(error.exception.code, "unsupported_root")
        replacement = ownership._Replacement(lease, self.roots, ("a", "b"), {})
        with self.assertRaises(ContractError) as error:
            replacement.verify_roots()
        self.assertEqual(error.exception.code, "unsupported_root")

    @unittest.skipUnless(sys.platform.startswith("linux"), "requires Linux filesystem classification")
    def test_network_filesystem_is_rejected(self):
        # statfs reports NFS magic; the ordinary tests exercise the real mount.
        with patch("server.ownership._linux_filesystem", return_value=0x6969), self.assertRaises(ContractError) as error:
            acquire_roots(self.roots)
        self.assertEqual(error.exception.code, "unsupported_root")

    def test_resolver_settings_cases(self):
        settings = self.root / "settings.json"
        default = self.root / "default"
        saved = str(self.root / "saved")
        env_value = str(self.root / "env")
        cases = [
            (json.dumps({"runs_dir": "  " + saved + "  "}), "", "settings", saved),
            (json.dumps({"runs_dir": " "}), "", "default", str(default / "runs")),
            (json.dumps({"runs_dir": 4}), "", "default", str(default / "runs")),
            ("broken", "", "default", str(default / "runs")),
            ("[]", "", "default", str(default / "runs")),
            (json.dumps({"runs_dir": saved}), env_value, "env", env_value),
        ]
        for contents, override, expected_source, expected_path in cases:
            with self.subTest(contents=contents, override=override):
                settings.write_text(contents, encoding="utf-8")
                with patch.dict(os.environ, {"FSNE_SETTINGS_PATH": str(settings), "FSNE_RUNS_DIR": override}, clear=True), \
                     patch("server.ownership._default_data_dir", return_value=default):
                    resolved = resolve_roots()
                    self.assertEqual(settings_path(), settings)
                self.assertEqual((resolved.runs_source, str(resolved.roots.runs)), (expected_source, expected_path))
                self.assertTrue(resolved.seed_default_history)

    def test_settings_lock_and_resolver_precedence(self):
        settings = self.root / "settings.json"
        settings.write_text('{"runs_dir":"' + str(self.root / "saved").replace('\\', '\\\\') + '"}')
        env = {"FSNE_SETTINGS_PATH": str(settings), "FSNE_HISTORY_DIR": str(self.root / "env")}
        with patch.dict(os.environ, env, clear=True):
            resolved = resolve_roots()
        self.assertEqual((resolved.runs_source, resolved.history_source), ("settings", "env"))
        self.assertFalse(resolved.seed_default_history)
        with settings_lock(settings), self.assertRaises(ContractError):
            settings_lock(settings)


if __name__ == "__main__":
    unittest.main()

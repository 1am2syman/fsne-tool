import ctypes
import dataclasses
import json
import os
import queue
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest import mock

from desktop.contracts import ContractError, Failure, LiveInstance
from desktop.control import (
    _creation,
    _path,
    _Server,
    _validate_response,
    connect,
    current_process_created,
    locate_force_target,
    serve,
)
from desktop.instance import _dacl_matches, _map_ntstatus, create_locks, runtime_config
from server.lifecycle import create_lifecycle


class LifecycleTests(unittest.TestCase):
    def test_desktop_port_override_requires_test_state(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaises(ContractError):
                runtime_config(root, "desktop", port=9999)
            self.assertEqual(runtime_config(root, "desktop", state_dir=root / "state", port=9999).port, 9999)

    def test_process_creation_identity_is_stable(self):
        self.assertTrue(current_process_created())
        self.assertEqual(current_process_created(), current_process_created())

    def test_stop_rejects_without_confirmation_then_cancels_only_staging(self):
        lifecycle = create_lifecycle()
        staging = lifecycle.admit("upload")
        publishing = lifecycle.admit("save")
        publishing.enter_publication()
        before = lifecycle.operations()
        with self.assertRaises(ContractError) as raised:
            lifecycle.request_stop()
        self.assertEqual(raised.exception.code, "active_work")
        self.assertEqual(lifecycle.state(), "starting")
        self.assertTrue(lifecycle.request_stop(confirm_active=True))
        self.assertTrue(staging.cancel_event.is_set())
        self.assertFalse(publishing.cancel_event.is_set())
        self.assertEqual(before[0].phase, "staging")
        with self.assertRaises(InterruptedError):
            staging.enter_publication()
        self.assertFalse(lifecycle.request_stop())
        self.assertFalse(lifecycle.wait_drained(0))
        with self.assertRaises(ContractError):
            lifecycle.ready()
        staging.close()
        staging.close()
        publishing.close()
        self.assertTrue(lifecycle.wait_drained(0))
        lifecycle.stopped()
        self.assertEqual(lifecycle.state(), "stopped")

    def test_stop_does_not_wait_for_store_lock(self):
        lifecycle = create_lifecycle()
        operation = lifecycle.admit("queued")
        store_lock = threading.Lock()
        store_lock.acquire()
        done = threading.Event()
        worker = threading.Thread(target=lambda: (lifecycle.request_stop(confirm_active=True), done.set()))
        worker.start()
        try:
            self.assertTrue(done.wait(1))
            self.assertTrue(operation.cancel_event.is_set())
        finally:
            store_lock.release()
            worker.join()
            operation.close()

    def test_publication_and_stop_are_serialized(self):
        for _ in range(100):
            lifecycle = create_lifecycle()
            operation = lifecycle.admit("save")
            barrier = threading.Barrier(2)
            result = []
            def publish(barrier=barrier, operation=operation, result=result):
                barrier.wait()
                try:
                    operation.enter_publication()
                    result.append("published")
                except InterruptedError:
                    result.append("cancelled")
            thread = threading.Thread(target=publish)
            thread.start()
            barrier.wait()
            lifecycle.request_stop(confirm_active=True)
            thread.join()
            self.assertEqual(operation.cancel_event.is_set(), result == ["cancelled"])
            operation.close()

    def test_admission_and_unconfirmed_quit_are_atomic(self):
        for _ in range(100):
            lifecycle = create_lifecycle()
            barrier = threading.Barrier(2)
            admitted = []
            errors = []
            def admit(barrier=barrier, lifecycle=lifecycle, admitted=admitted, errors=errors):
                barrier.wait()
                try:
                    admitted.append(lifecycle.admit("queued"))
                except ContractError as exc:
                    errors.append(exc.code)
            worker = threading.Thread(target=admit)
            worker.start()
            barrier.wait()
            try:
                stopped = lifecycle.request_stop()
            except ContractError as exc:
                self.assertEqual(exc.code, "active_work")
                stopped = False
            worker.join()
            self.assertNotEqual(stopped, bool(admitted))
            self.assertEqual(errors, ["stopping"] if stopped else [])
            if admitted:
                admitted[0].close()

    def test_snapshot_is_stable_across_stop(self):
        lifecycle = create_lifecycle()
        operation = lifecycle.admit("upload")
        state, failure, operations = lifecycle.snapshot()
        lifecycle.request_stop(confirm_active=True)
        operation.close()
        self.assertEqual((state, failure, len(operations)), ("starting", None, 1))
        self.assertEqual(lifecycle.snapshot(), ("stopping", None, ()))

    def test_startup_failure_does_not_override_stop(self):
        lifecycle = create_lifecycle()
        lifecycle.request_stop()
        lifecycle.fail_startup(Failure("startup_failed", "failure"))
        self.assertIsNone(lifecycle.failure())
        self.assertEqual(lifecycle.state(), "stopping")

    def test_ntstatus_mapping_and_dacl_matching(self):
        self.assertIsNone(_map_ntstatus(0, lambda s: 99, "open"))
        denied = _map_ntstatus(-1073741790, lambda s: 5, "open legacy")
        assert denied is not None
        self.assertEqual(getattr(denied, "winerror", denied.errno), 5)
        sharing = _map_ntstatus(-1073741757, lambda s: 32, "open legacy")
        assert sharing is not None
        self.assertEqual(getattr(sharing, "winerror", sharing.errno), 32)
        pending = _map_ntstatus(0x103, lambda s: 997, "open legacy")
        assert pending is not None
        self.assertEqual(getattr(pending, "winerror", pending.errno), 997)
        expected = "D:P(A;;FA;;;S-1-5-21-1-2-3-1001)"
        self.assertTrue(_dacl_matches(expected, expected))
        self.assertTrue(_dacl_matches("D:PAI(A;;FA;;;S-1-5-21-1-2-3-1001)", expected))
        self.assertFalse(_dacl_matches("D:(A;;FA;;;S-1-5-21-1-2-3-1001)", expected))
        self.assertFalse(_dacl_matches("D:P(A;ID;FA;;;S-1-5-21-1-2-3-1001)", expected))
        self.assertFalse(_dacl_matches("D:P(A;;FA;;;S-1-5-21-1-2-3-1001)(A;;FA;;;SY)", expected))
        self.assertFalse(_dacl_matches("D:P(A;;FA;;;S-1-5-5-0-999999)", expected))


@unittest.skipUnless(os.name == "posix" and hasattr(socket, "SO_PEERCRED"), "Linux peer credentials required")
class ControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.config = runtime_config(root, "desktop", state_dir=root / "state")
        self.lifecycle = create_lifecycle()
        self.instance = LiveInstance(os.getpid(), _creation(os.getpid()), "random-nonce", None)
        self.server = serve(self.config, self.lifecycle, self.instance)
        self.server.start()
        self.client = connect(self.config)

    def tearDown(self):
        self.server.close()
        self.temp.cleanup()

    def request(self, action="status", nonce="", confirm=False):
        return {"protocol": 1, "request_id": "r1", "product_id": "FSNE", "install_id": self.config.install_id,
                "instance_nonce": nonce, "action": action, "confirm_active": confirm}

    def test_control_uses_one_lifecycle_snapshot(self):
        with mock.patch.object(self.lifecycle, 'state', side_effect=AssertionError('separate state read')), \
             mock.patch.object(self.lifecycle, 'failure', side_effect=AssertionError('separate failure read')), \
             mock.patch.object(self.lifecycle, 'operations', side_effect=AssertionError('separate operation read')):
            response = self.client.request(self.request(), timeout=2)
        self.assertEqual(response['state'], 'starting')
        self.assertEqual(response['operations'], [])

    def test_discovery_quit_and_stopped_are_distinct(self):
        operation = self.lifecycle.admit("queued")
        status = self.client.request(self.request(), timeout=2)
        self.assertTrue(status["accepted"])
        self.assertEqual(status["state"], "starting")
        denied = self.client.request(self.request("quit", self.instance.nonce), timeout=2)
        self.assertEqual(denied["error"]["code"], "active_work")
        accepted = self.client.request(self.request("quit", self.instance.nonce, True), timeout=2)
        self.assertTrue(accepted["accepted"])
        self.assertEqual(accepted["state"], "stopping")
        operation.close()
        self.lifecycle.stopped()
        status = self.client.request(self.request(), timeout=2)
        self.assertEqual(status["state"], "stopped")
        self.assertEqual(status["pid"], os.getpid())

    def test_bad_nonce_protocol_and_oversize(self):
        if sys.platform == "win32":
            return
        with self.assertRaises(ContractError) as stale:
            self.client.request(self.request("quit", "wrong"), timeout=2)
        self.assertEqual(stale.exception.code, "stale_instance")
        request = self.request()
        request["protocol"] = 2
        with self.assertRaises(ContractError) as error:
            self.client.request(request, timeout=2)
        self.assertEqual(error.exception.code, "incompatible_protocol")
        with socket.socket(socket.AF_UNIX) as sock:
            sock.connect(_path(self.config))
            sock.sendall(struct.pack("!I", 65537))
            self.assertEqual(sock.recv(1), b"")
        self.assertTrue(self.client.request(self.request(), timeout=2)["accepted"])

    def test_response_validation_rejects_malformed_operation_and_endpoint(self):
        response = self.client.request(self.request(), timeout=2)
        response["endpoint"] = "http://127.0.0.1:8770/unrelated"
        with self.assertRaises(ContractError):
            _validate_response(response)
        response["endpoint"] = "http://example.com:8770/fsne/"
        with self.assertRaises(ContractError):
            _validate_response(response, self.config)
        response["endpoint"] = "http://127.0.0.1:9999/fsne/"
        with self.assertRaises(ContractError):
            _validate_response(response, self.config)
        response["endpoint"] = None
        response["operations"] = [{"operation_id": "incomplete"}]
        with self.assertRaises(ContractError):
            _validate_response(response)

    def test_listener_failure_stops_lifecycle(self):
        if sys.platform == "win32":
            return
        assert isinstance(self.server, _Server)
        listener = mock.Mock(spec=socket.socket)
        listener.accept.side_effect = OSError(9, "injected listener failure")
        self.server.close()
        self.server._closed.clear()
        self.server._sock = listener
        with self.assertLogs("desktop.control", level="ERROR"):
            self.server._run()
        self.assertEqual(self.lifecycle.state(), "stopping")
        self.server._sock = None

    def test_refuses_non_socket_at_control_path(self):
        self.server.close()
        path = Path(_path(self.config))
        path.write_text("foreign")
        try:
            self.server = serve(self.config, self.lifecycle, self.instance)
            with self.assertRaises(ContractError) as error:
                self.server.start()
            self.assertEqual(error.exception.code, "foreign_instance")
            self.assertEqual(path.read_text(), "foreign")
        finally:
            path.unlink()

    def test_long_state_path_uses_short_socket(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = root / ("a" * 90) / ("b" * 90)
            config = runtime_config(root, "desktop", state_dir=state)
            instance = LiveInstance(os.getpid(), _creation(os.getpid()), "long-path", None)
            server = serve(config, create_lifecycle(), instance)
            server.start()
            try:
                request = dict(self.request(), install_id=config.install_id)
                self.assertTrue(connect(config).request(request, timeout=2)["accepted"])
                self.assertLess(len(os.fsencode(_path(config))), 108)
            finally:
                server.close()

    def test_killed_server_leaves_recoverable_socket(self):
        self.server.close()
        script = ("from desktop.instance import runtime_config; from desktop.control import serve, current_process_created; "
                  "from desktop.contracts import LiveInstance; from server.lifecycle import create_lifecycle; "
                  "from pathlib import Path; import os,sys; "
                  "c=runtime_config(Path(sys.argv[1]),'desktop',state_dir=Path(sys.argv[2])); "
                  "s=serve(c,create_lifecycle(),LiveInstance(os.getpid(),current_process_created(),'child',None)); "
                  "s.start(); print('ready',flush=True); sys.stdin.read()")
        child = subprocess.Popen([sys.executable, "-c", script, str(self.config.checkout), str(self.config.state_dir)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            assert child.stdout is not None
            self.assertEqual(child.stdout.readline().strip(), "ready")
            child.kill()
            child.communicate(timeout=5)
            with self.assertRaises(ContractError) as error:
                self.client.request(self.request(), timeout=2)
            self.assertEqual(error.exception.code, "stale_instance")
            self.assertIsNone(locate_force_target(self.config))
            self.server = serve(self.config, self.lifecycle, self.instance)
            self.server.start()
            self.assertTrue(self.client.request(self.request(), timeout=2)["accepted"])
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=5)

    def test_partial_frame_does_not_block_other_clients(self):
        if sys.platform == "win32":
            return
        with socket.socket(socket.AF_UNIX) as stalled:
            stalled.connect(_path(self.config))
            stalled.sendall(b"\x00\x00")
            self.assertTrue(self.client.request(self.request(), timeout=2)["accepted"])

    @unittest.skipUnless(hasattr(os, "pidfd_open"), "pidfd required")
    def test_force_verifies_retained_process_and_rejects_tampered_record(self):
        self.server.close()
        script = ("from desktop.instance import runtime_config; from desktop.control import serve, _creation; "
                  "from desktop.contracts import LiveInstance; from server.lifecycle import create_lifecycle; "
                  "from pathlib import Path; import os,sys; "
                  "c=runtime_config(Path(sys.argv[1]), 'desktop', state_dir=Path(sys.argv[2])); "
                  "s=serve(c,create_lifecycle(),LiveInstance(os.getpid(),_creation(os.getpid()),'child-nonce',None)); "
                  "s.start(); print('ready',flush=True); sys.stdin.read(); s.close()")
        child = subprocess.Popen([sys.executable, "-c", script, str(self.config.checkout), str(self.config.state_dir)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            assert child.stdout is not None
            self.assertEqual(child.stdout.readline().strip(), "ready")
            target = locate_force_target(self.config)
            assert target is not None
            self.assertEqual(target.pid, child.pid)
            self.assertEqual(target.process_created, _creation(child.pid))
            self.assertFalse(target.wait(0))
            record = self.config.state_dir / "runtime/instance.lock"
            original = record.read_bytes()
            record.write_bytes(original.replace(b"child-nonce", b"other-nonce"))
            with self.assertRaises(ContractError) as denied:
                target.terminate()
            self.assertEqual(denied.exception.code, "force_refused")
            self.assertIsNone(child.poll())
            parsed = json.loads(original.decode("utf-8"))
            for field, bad_value in (("executable", 123), ("executable", ""), ("process_created", 123), ("process_created", "")):
                tampered = dict(parsed)
                tampered[field] = bad_value
                record.write_bytes(json.dumps(tampered).encode("utf-8"))
                with self.assertRaises(ContractError) as bad_field:
                    locate_force_target(self.config)
                self.assertEqual(bad_field.exception.code, "force_refused")
                self.assertIsNone(child.poll())
            record.write_bytes(original)
            target.terminate()
            self.assertTrue(target.wait(5))
            target.close()
        finally:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=5)

    def test_maintenance_released_on_process_exit(self):
        script = ("from desktop.instance import runtime_config, create_locks; from pathlib import Path; "
                  "import sys; c=runtime_config(Path(sys.argv[1]), 'desktop', state_dir=Path(sys.argv[2])); "
                  "h=create_locks(c).maintenance_shared(0); print('held', flush=True); sys.stdin.read()")
        process = subprocess.Popen([sys.executable, "-c", script, str(self.config.checkout), str(self.config.state_dir)],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            assert process.stdout is not None
            self.assertEqual(process.stdout.readline().strip(), "held")
            with self.assertRaises(ContractError):
                create_locks(self.config).maintenance_exclusive(0)
        finally:
            process.kill()
            process.communicate(timeout=5)
        with create_locks(self.config).maintenance_exclusive(0):
            pass

    def test_maintenance_and_startup_lock_conflict(self):
        locks = create_locks(self.config)
        with locks.maintenance_shared(0):
            with self.assertRaises(ContractError) as error:
                locks.maintenance_exclusive(0)
            self.assertEqual(error.exception.code, "maintenance_locked")
            with locks.maintenance_shared(0):
                pass
        with locks.maintenance_exclusive(0), self.assertRaises(ContractError):
            locks.maintenance_shared(0)
        with locks.startup(0), self.assertRaises(ContractError):
            locks.startup(0)


@unittest.skipUnless(os.name == "nt", "Windows native control probe")
class WindowsControlTests(unittest.TestCase):
    def test_graceful_stopped_and_actual_process_exit(self):
        if sys.platform != "win32":
            self.skipTest("Windows native control probe")
        sandbox = os.environ.get("FSNE_C4_SANDBOX")
        if not sandbox:
            self.fail("FSNE_C4_SANDBOX must identify the authorized native directory")
        with tempfile.TemporaryDirectory(dir=sandbox) as temp:
            root = Path(temp)
            config = dataclasses.replace(runtime_config(root, "desktop", state_dir=root / "state"),
                                         python=Path(sys.executable).resolve())
            script = ("from desktop.instance import runtime_config; from desktop.control import serve,current_process_created; "
                      "from desktop.contracts import LiveInstance; from server.lifecycle import create_lifecycle; "
                      "from pathlib import Path; import dataclasses,os,sys; "
                      "c=dataclasses.replace(runtime_config(Path(sys.argv[1]),'desktop',state_dir=Path(sys.argv[2])),python=Path(sys.executable).resolve()); "
                      "l=create_lifecycle(); s=serve(c,l,LiveInstance(os.getpid(),current_process_created(),'graceful',None)); "
                      "s.start(); print('ready',flush=True); l.cancel_event.wait(20); l.stopped(); "
                      "print('stopped',flush=True); sys.stdin.read(1); s.close()")
            child = subprocess.Popen([sys.executable, '-u', '-c', script, str(root), str(root / 'state')],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            target = None
            try:
                assert child.stdout is not None and child.stdin is not None
                self.assertEqual(child.stdout.readline().strip(), 'ready')
                target = locate_force_target(config)
                assert target is not None
                request = {'protocol': 1, 'request_id': 'quit', 'product_id': 'FSNE',
                           'install_id': config.install_id, 'instance_nonce': 'graceful',
                           'action': 'quit', 'confirm_active': False}
                self.assertTrue(connect(config).request(request, timeout=3)['accepted'])
                self.assertEqual(child.stdout.readline().strip(), 'stopped')
                request.update(action='status', instance_nonce='')
                self.assertEqual(connect(config).request(request, timeout=3)['state'], 'stopped')
                self.assertFalse(target.wait(0))
                child.stdin.write('x')
                child.stdin.flush()
                # The retained pipe is a partial request; server close joins its
                # worker through the five-second framing deadline.
                self.assertTrue(target.wait(10))
                self.assertEqual(child.wait(timeout=5), 0)
                self.assertIsNone(locate_force_target(config))
            finally:
                if target is not None:
                    target.close()
                if child.poll() is None:
                    child.kill()
                child.communicate(timeout=5)

    def test_native_control_and_retained_force(self):
        if sys.platform != "win32":
            self.skipTest("Windows native control probe")
        sandbox = os.environ.get("FSNE_C4_SANDBOX")
        if not sandbox:
            self.fail("FSNE_C4_SANDBOX must identify the authorized native directory")
        with tempfile.TemporaryDirectory(dir=sandbox) as temp:
            root = Path(temp)
            config = dataclasses.replace(runtime_config(root, "desktop", state_dir=root / "state"),
                                         python=Path(sys.executable).resolve())
            script = ("from desktop.instance import runtime_config; from desktop.control import serve; "
                      "from desktop.windows_pipe import _GetCurrentProcess,_process_details; "
                      "from desktop.contracts import LiveInstance; from server.lifecycle import create_lifecycle; "
                      "from pathlib import Path; import dataclasses,os,sys; "
                      "c=dataclasses.replace(runtime_config(Path(sys.argv[1]),'desktop',state_dir=Path(sys.argv[2])),python=Path(sys.executable).resolve()); "
                      "created,_=_process_details(_GetCurrentProcess()); "
                      "s=serve(c,create_lifecycle(),LiveInstance(os.getpid(),created,'native-test-nonce',None)); "
                      "s.start(); print('ready',flush=True); sys.stdin.read(); s.close()")
            child = subprocess.Popen([sys.executable, "-c", script, str(root), str(root / "state")],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            target = None
            try:
                stdout = child.stdout
                assert stdout is not None
                lines = queue.Queue()
                reader = threading.Thread(target=lambda: lines.put(stdout.readline()), daemon=True)
                reader.start()
                self.assertEqual(lines.get(timeout=15).strip(), "ready")
                request = {"protocol": 1, "request_id": "native-positive", "product_id": "FSNE",
                           "install_id": config.install_id, "instance_nonce": "", "action": "status", "confirm_active": False}
                response = connect(config).request(request, timeout=5)
                self.assertTrue(response["accepted"])
                self.assertEqual(response["pid"], child.pid)
                self.assertEqual(response["state"], "starting")
                # An anonymous thread token tests a real denied SID, not a separate logon session.
                import desktop.windows_pipe as windows_pipe
                identity = windows_pipe._own_identity()
                invalid = windows_pipe._open_pipe(config, identity, time.monotonic() + 2)
                try:
                    frame = struct.pack("!I", 65537)
                    windows_pipe._transfer(invalid, frame, len(frame), time.monotonic() + 2, True)
                finally:
                    windows_pipe._CloseHandle(invalid)
                self.assertTrue(connect(config).request(request, timeout=5)["accepted"])
                impersonate = ctypes.WinDLL("advapi32", use_last_error=True).ImpersonateAnonymousToken
                impersonate.argtypes = [wintypes.HANDLE]
                impersonate.restype = wintypes.BOOL
                self.assertTrue(impersonate(windows_pipe._GetCurrentThread()))
                try:
                    with self.assertRaises(OSError):
                        windows_pipe._open_pipe(config, identity, time.monotonic() + 2)
                finally:
                    self.assertTrue(windows_pipe._Revert())
                # Allow the live listener to replenish probes before freezing it.
                time.sleep(0.3)
                process = windows_pipe._OpenProcess(0x0800, False, child.pid)
                self.assertTrue(process)
                native = ctypes.WinDLL("ntdll")
                native.NtSuspendProcess.argtypes = [wintypes.HANDLE]
                native.NtSuspendProcess.restype = ctypes.c_long
                native.NtResumeProcess.argtypes = [wintypes.HANDLE]
                native.NtResumeProcess.restype = ctypes.c_long
                try:
                    self.assertEqual(native.NtSuspendProcess(process), 0)
                    for _ in range(6):
                        with self.assertRaises(ContractError) as timeout:
                            connect(config).request(request, timeout=0.15)
                        self.assertEqual(timeout.exception.code, "timeout")
                    target = locate_force_target(config)
                    assert target is not None
                    self.assertEqual(target.pid, child.pid)
                    self.assertEqual(target.process_created, response["process_created"])
                    self.assertFalse(target.wait(0))
                    with self.assertRaises(ContractError) as timeout:
                        connect(config).request(request, timeout=0.15)
                    self.assertEqual(timeout.exception.code, "timeout")
                    with self.assertRaises(ContractError) as exhausted:
                        locate_force_target(config)
                    self.assertEqual(exhausted.exception.code, "force_refused")
                    target.terminate()
                    self.assertTrue(target.wait(5))
                    child.wait(timeout=5)
                    self.assertIsNone(locate_force_target(config))
                finally:
                    if child.poll() is None:
                        native.NtResumeProcess(process)
                    windows_pipe._CloseHandle(process)
            finally:
                if target is not None:
                    target.close()
                if child.poll() is None:
                    child.kill()
                child.communicate(timeout=5)


if __name__ == "__main__":
    unittest.main()

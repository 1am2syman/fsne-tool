from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from desktop.contracts import ChildSpec
from desktop.processes import create_child_owner, noninteractive_git_env


class ChildOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.owner = create_child_owner()
        self.addCleanup(self.owner.close)

    def spec(self, code, **kwargs):
        return ChildSpec([sys.executable, '-c', code], Path(self.tmp.name), dict(os.environ), **kwargs)

    def test_capture_drains_large_output_and_preserves_nonzero_exit(self):
        result = self.owner.run(self.spec("import sys; sys.stdout.buffer.write(b'x'*200000); sys.stderr.write('error'); sys.exit(7)", stdout='capture', stderr='capture'), timeout=10)
        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.stdout, b'x' * 200000)
        self.assertEqual(result.stderr, b'error')

    def test_file_discard_and_environment(self):
        with (Path(self.tmp.name) / 'out').open('wb+') as output:
            env = dict(os.environ, C2_TEST='present')
            spec = ChildSpec([sys.executable, '-c', "import os,sys; print(os.environ['C2_TEST']); print('discard', file=sys.stderr)"],
                             Path(self.tmp.name), env, stdout='file', stdout_file=output)
            self.assertEqual(self.owner.run(spec, timeout=10).returncode, 0)
            output.seek(0)
            self.assertEqual(output.read().strip(), b'present')

    def test_wait_timeout_does_not_cancel_and_cancel_is_idempotent(self):
        child = self.owner.start(self.spec('import time; time.sleep(30)'))
        with self.assertRaises(TimeoutError):
            child.wait(0.05)
        child.cancel()
        self.assertNotEqual(child.wait().returncode, 0)
        child.cancel()
        child.close()

    def test_run_timeout_and_event_reap(self):
        with self.assertRaises(TimeoutError):
            self.owner.run(self.spec('import time; time.sleep(30)'), timeout=0.1)
        event = threading.Event()
        timer = threading.Timer(0.1, event.set)
        timer.start()
        try:
            with self.assertRaises(InterruptedError):
                self.owner.run(self.spec('import time; time.sleep(30)'), cancel_event=event)
        finally:
            timer.cancel()
            timer.join()

    def test_git_environment_is_noninteractive_and_preserves_custom_ssh(self):
        base = {'GIT_TERMINAL_PROMPT': '1', 'GIT_ASKPASS': 'prompt', 'GIT_SSH_COMMAND': 'custom'}
        env = noninteractive_git_env(base)
        self.assertEqual(env['GIT_TERMINAL_PROMPT'], '0')
        self.assertEqual(env['GCM_INTERACTIVE'], 'Never')
        self.assertEqual(env['GIT_ASKPASS'], '')
        self.assertEqual(env['SSH_ASKPASS_REQUIRE'], 'never')
        self.assertEqual(env['GIT_SSH_COMMAND'], 'custom')
        self.assertNotIn('GIT_SSH_COMMAND', noninteractive_git_env({'GIT_SSH': 'plink'}))
        self.assertEqual(base['GIT_TERMINAL_PROMPT'], '1')

    def test_close_fences_and_reaps_multiple_children(self):
        children = [self.owner.start(self.spec('import time; time.sleep(30)')) for _ in range(2)]
        self.owner.close()
        for child in children:
            self.assertNotEqual(child.wait().returncode, 0)
        with self.assertRaises(RuntimeError):
            self.owner.start(self.spec('pass'))

    def test_cancel_all_continues_after_one_cleanup_error(self):
        from unittest.mock import patch

        failed = self.owner.start(self.spec('import time; time.sleep(30)'))
        other = self.owner.start(self.spec('import time; time.sleep(30)'))
        with patch.object(failed, 'cancel', side_effect=OSError('injected cleanup failure')), self.assertRaises(ExceptionGroup):
            self.owner.cancel_all()
        self.assertNotEqual(other.wait().returncode, 0)
        failed.cancel()

    def test_cancel_joins_reader_after_expired_capture_grace(self):
        from desktop.processes import _Child

        release_reader = threading.Event()
        join_started = threading.Event()
        class Process:
            pid = 123
            stdout = None
            stderr = None
            def wait(self, timeout):
                return 0
            def terminate_tree(self):
                pass
            def close(self):
                pass
        class Reader:
            def __init__(self):
                self.thread = threading.Thread(target=release_reader.wait)
                self.thread.start()
            def join(self, timeout):
                if timeout > 0:
                    join_started.set()
                self.thread.join(timeout)
            def is_alive(self):
                return self.thread.is_alive()
        child = _Child(self.owner, Process())
        child._exit_at = time.monotonic() - 2
        reader = Reader()
        child._readers.append(reader)
        errors = []
        def cancel():
            try:
                child.cancel()
            except Exception as exc:
                errors.append(exc)
        thread = threading.Thread(target=cancel)
        thread.start()
        try:
            self.assertTrue(join_started.wait(2), 'cleanup never started a bounded reader join')
        finally:
            release_reader.set()
            thread.join(5)
            reader.thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertFalse(errors, str(errors))
        child.close()

    def test_wait_racing_cancel_unblocks(self):
        child = self.owner.start(self.spec('import time; time.sleep(30)', stdout='capture'))
        results = []
        thread = threading.Thread(target=lambda: results.append(child.wait()))
        thread.start()
        child.cancel()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(results), 1)
        self.assertNotEqual(results[0].returncode, 0)

    def test_invalid_and_failed_start(self):
        with self.assertRaises(ValueError):
            self.owner.start(self.spec('pass', stdin='capture'))
        with self.assertRaises(ValueError):
            self.owner.start(self.spec('pass', stdout='file'))
        spec = ChildSpec([str(Path(self.tmp.name) / 'missing')], Path(self.tmp.name), dict(os.environ))
        with self.assertRaises(OSError):
            self.owner.start(spec)
        self.assertEqual(self.owner.run(self.spec('pass'), timeout=10).returncode, 0)

    @unittest.skipIf(os.name == 'nt', 'POSIX signal escalation')
    def test_cancel_waits_for_term_resistant_descendant(self):
        marker = Path(self.tmp.name) / 'stubborn-pid'
        grand = "import os,pathlib,signal,sys,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)"
        leader = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]); time.sleep(30)"
        child = self.owner.start(ChildSpec([sys.executable, '-c', leader, grand, str(marker)], Path(self.tmp.name), dict(os.environ)))
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(marker.exists())
        pid = int(marker.read_text())
        child.cancel()
        stat = Path(f'/proc/{pid}/stat')
        if stat.exists():
            self.assertIn(stat.read_text().split(') ')[1][0], ('Z', 'X'))

    @unittest.skipIf(os.name == 'nt', 'POSIX pid proof')
    def test_run_timeout_reaps_leader_pid(self):
        marker = Path(self.tmp.name) / 'timeout-pid'
        code = "import os,pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)"
        spec = ChildSpec([sys.executable, '-c', code, str(marker)], Path(self.tmp.name), dict(os.environ))
        with self.assertRaises(TimeoutError):
            self.owner.run(spec, timeout=0.5)
        pid = int(marker.read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    @unittest.skipIf(os.name == 'nt', 'POSIX process-group proof')
    def test_natural_exit_descendant_and_inherited_capture_are_drained(self):
        for capture in (False, True):
            marker = Path(self.tmp.name) / f'grand-{capture}'
            grand = "import os,pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)"
            leader = ("import pathlib,subprocess,sys,time; "
                      "subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]); "
                      "p=pathlib.Path(sys.argv[2]); "
                      "exec('while not p.exists(): time.sleep(0.01)')")
            spec = ChildSpec([sys.executable, '-c', leader, grand, str(marker)], Path(self.tmp.name),
                             dict(os.environ), stdout='capture' if capture else 'discard')
            child = self.owner.start(spec)
            if capture:
                with self.assertRaises(TimeoutError):
                    child.wait()
            else:
                self.assertEqual(child.wait(5).returncode, 0)
            grand_pid = int(marker.read_text())
            if capture:
                self.assertTrue(Path(f'/proc/{grand_pid}').exists())
            child.cancel()
            self.assertEqual(child.wait().returncode, 0)
            child.close()
            stat = Path(f'/proc/{grand_pid}/stat')
            if stat.exists():
                self.assertIn(stat.read_text().split(') ')[1][0], ('Z', 'X'))
            if capture:
                marker.unlink()
                self.assertEqual(self.owner.run(spec, timeout=5).returncode, 0)
                run_pid = int(marker.read_text())
                stat = Path(f'/proc/{run_pid}/stat')
                if stat.exists():
                    self.assertIn(stat.read_text().split(') ')[1][0], ('Z', 'X'))

    @unittest.skipIf(os.name == 'nt', 'POSIX process-group proof')
    def test_cancel_kills_descendant_and_preserves_unrelated_process(self):

        marker = Path(self.tmp.name) / 'grandchild-ready'
        code = ("import subprocess,sys,time; "
                "subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]); "
                "time.sleep(30)")
        grandchild = "import os,pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)"
        spec = ChildSpec([sys.executable, '-c', code, grandchild, str(marker)], Path(self.tmp.name), dict(os.environ))
        child = self.owner.start(spec)
        unrelated = self.owner.start(self.spec('import time; time.sleep(30)'))
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(marker.exists())
        grandchild_pid = int(marker.read_text())
        child.cancel()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(grandchild_pid, 0)
                stat = Path(f'/proc/{grandchild_pid}/stat')
                if stat.exists() and stat.read_text().split(') ')[1].startswith('Z'):
                    break
            except ProcessLookupError:
                break
            time.sleep(0.01)
        else:
            self.fail('grandchild survived cancellation')
        with self.assertRaises(TimeoutError):
            unrelated.wait(0.05)
        unrelated.cancel()


@unittest.skipUnless(os.name == 'nt', 'native Windows job proof')
class WindowsJobTests(ChildOwnershipTests):
    def test_job_is_not_inherited_and_backend_is_outside(self):
        import ctypes
        from ctypes import wintypes

        from desktop import windows_jobs

        get_flags = windows_jobs._api('GetHandleInformation', wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        is_in_job = windows_jobs._api('IsProcessInJob', wintypes.BOOL, wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
        flags = wintypes.DWORD()
        self.assertTrue(get_flags(self.owner._job._job, ctypes.byref(flags)))
        self.assertEqual(flags.value & 1, 0)
        member = wintypes.BOOL()
        self.assertTrue(is_in_job(windows_jobs.GetCurrentProcess(), self.owner._job._job, ctypes.byref(member)))
        self.assertFalse(member.value)

    def test_concurrent_capture_streams_reach_eof_independently(self):
        barrier = threading.Barrier(3)
        failures = []
        def run(code):
            try:
                barrier.wait()
                result = self.owner.run(self.spec(code, stdout='capture'), timeout=5)
                self.assertIsNotNone(result.stdout)
                self.assertEqual(result.stdout.strip(), b'ok')
            except BaseException as exc:
                failures.append(exc)
        short = threading.Thread(target=run, args=("print('ok')",))
        long = threading.Thread(target=run, args=("import time; time.sleep(3); print('ok')",))
        short.start()
        long.start()
        barrier.wait()
        short.join(2)
        self.assertFalse(short.is_alive(), 'another child retained the short child output pipe')
        long.join(10)
        self.assertFalse(long.is_alive())
        self.assertFalse(failures, str(failures))

    def test_natural_exit_with_lingering_grandchild(self):
        from ctypes import wintypes

        from desktop import windows_jobs

        open_process = windows_jobs._api('OpenProcess', wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        grand = "import os,pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)"
        leader = ("import pathlib,subprocess,sys,time; subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]); "
                  "p=pathlib.Path(sys.argv[2]); exec('while not p.exists(): time.sleep(0.01)')")
        marker = Path(self.tmp.name) / 'natural-grandchild'
        for mode in ('capture', 'discard'):
            spec = ChildSpec([sys.executable, '-c', leader, grand, str(marker)], Path(self.tmp.name), dict(os.environ), stdout=mode)
            child = self.owner.start(spec)
            deadline = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(marker.exists())
            handle = open_process(0x101000, False, int(marker.read_text()))
            self.assertTrue(handle)
            try:
                if mode == 'capture':
                    with self.assertRaises(TimeoutError):
                        child.wait()
                    self.assertEqual(windows_jobs.WaitForSingleObject(handle, 0), 258)
                    child.cancel()
                else:
                    self.assertEqual(child.wait(5).returncode, 0)
                    child.close()
                self.assertEqual(windows_jobs.WaitForSingleObject(handle, 10000), 0)
                self.assertEqual(child.wait().returncode, 0)
                child.close()
            finally:
                windows_jobs.CloseHandle(handle)
            marker.unlink()
        for mode in ('capture', 'discard'):
            release = Path(self.tmp.name) / 'leader-release'
            leader_blocked = leader + "; exec('while not pathlib.Path(sys.argv[3]).exists(): time.sleep(0.01)')"
            spec = ChildSpec([sys.executable, '-c', leader_blocked, grand, str(marker), str(release)], Path(self.tmp.name), dict(os.environ), stdout=mode)
            results = []
            errors = []
            def run_child(spec=spec, results=results, errors=errors):
                try:
                    results.append(self.owner.run(spec, timeout=5))
                except Exception as exc:
                    errors.append(exc)
            thread = threading.Thread(target=run_child)
            thread.start()
            deadline = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(marker.exists())
            handle = open_process(0x101000, False, int(marker.read_text()))
            self.assertTrue(handle)
            try:
                release.touch()
                thread.join(10)
                self.assertFalse(thread.is_alive())
                self.assertFalse(errors, str(errors))
                self.assertEqual(results[0].returncode, 0)
                self.assertEqual(windows_jobs.WaitForSingleObject(handle, 10000), 0)
            finally:
                windows_jobs.CloseHandle(handle)
            marker.unlink()
            release.unlink()

    def test_assignment_failure_never_runs_child(self):
        from unittest.mock import patch

        from desktop import windows_jobs

        marker = Path(self.tmp.name) / 'first-action'
        code = "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text('executed')"
        spec = ChildSpec([sys.executable, '-c', code, str(marker)], Path(self.tmp.name), dict(os.environ))
        original = windows_jobs.AssignProcessToJobObject
        for failure in ('outer', 'inner', 'resume'):
            calls = []
            def assign(*args, calls=calls, failure=failure):
                calls.append(1)
                if failure == ('outer' if len(calls) == 1 else 'inner'):
                    raise OSError('injected assignment failure')
                return original(*args)
            def resume(*args):
                raise OSError('injected resume failure')
            with self.subTest(failure=failure):
                with (patch.object(windows_jobs, 'AssignProcessToJobObject', assign),
                      patch.object(windows_jobs, 'ResumeThread', resume if failure == 'resume' else windows_jobs.ResumeThread),
                      self.assertRaises(OSError)):
                    self.owner.start(spec)
                self.assertFalse(marker.exists())
                self.assertEqual(self.owner.run(spec, timeout=10).returncode, 0)
                self.assertEqual(marker.read_text(), 'executed')
                marker.unlink()

    def test_cancel_child_tree_preserves_owned_sibling(self):
        import ctypes
        from ctypes import wintypes

        from desktop import windows_jobs

        marker = Path(self.tmp.name) / 'grandchild-pid'
        grand = "import os,pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(60)"
        leader = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]); time.sleep(60)"
        spec = ChildSpec([sys.executable, '-c', leader, grand, str(marker)], Path(self.tmp.name), dict(os.environ))
        child = self.owner.start(spec)
        sibling = self.owner.start(self.spec('import time; time.sleep(60)'))
        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(marker.exists())
        pid = int(marker.read_text())
        open_process = windows_jobs._api('OpenProcess', wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        is_in_job = windows_jobs._api('IsProcessInJob', wintypes.BOOL, wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
        get_flags = windows_jobs._api('GetHandleInformation', wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        grand_handle = open_process(0x00100000 | 0x1000, False, pid)
        self.assertTrue(grand_handle)
        try:
            for job in (self.owner._job._job, child._process._job):
                member = wintypes.BOOL()
                self.assertTrue(is_in_job(grand_handle, job, ctypes.byref(member)))
                self.assertTrue(member.value)
            flags = wintypes.DWORD()
            self.assertTrue(get_flags(child._process._job, ctypes.byref(flags)))
            self.assertEqual(flags.value & 1, 0)
            child.cancel()
            self.assertEqual(windows_jobs.WaitForSingleObject(grand_handle, 10000), 0)
            accounting = windows_jobs.BASIC_ACCOUNTING()
            self.assertTrue(windows_jobs.QueryInformationJobObject(child._process._job, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None))
            self.assertEqual(accounting.ActiveProcesses, 0)
            with self.assertRaises(TimeoutError):
                sibling.wait(0.05)
        finally:
            windows_jobs.CloseHandle(grand_handle)

    def test_owner_death_kills_child_and_grandchild_only(self):
        from ctypes import wintypes

        from desktop import windows_jobs

        marker = Path(self.tmp.name) / 'descendant'
        owner_code = '''import os, pathlib, sys, time
from desktop.contracts import ChildSpec
from desktop.processes import create_child_owner
from pathlib import Path
owner = create_child_owner()
code = "import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]); print(p.pid, flush=True); time.sleep(60)"
grand = "import pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text('ready'); time.sleep(60)"
child = owner.start(ChildSpec([sys.executable,'-c',code,grand,sys.argv[1]], Path.cwd(), dict(os.environ), stdout='inherit'))
print('child', child.pid, flush=True)
time.sleep(60)
'''
        control = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        owner = subprocess.Popen([sys.executable, '-c', owner_code, str(marker)], cwd=str(Path(__file__).resolve().parents[1]), stdout=subprocess.PIPE, text=True)
        open_process = windows_jobs._api('OpenProcess', wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        handles = []
        try:
            self.assertIsNotNone(owner.stdout)
            assert owner.stdout is not None
            line1, line2 = owner.stdout.readline().strip(), owner.stdout.readline().strip()
            child_line = next(line for line in (line1, line2) if line.startswith('child '))
            grand_line = next(line for line in (line1, line2) if not line.startswith('child '))
            pids = [int(child_line.split()[1]), int(grand_line)]
            deadline = time.monotonic() + 10
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(marker.exists())
            for pid in pids:
                handle = open_process(0x00100000 | 0x1000, False, pid)
                self.assertTrue(handle)
                handles.append(handle)
                # Specific outer/inner membership is established by the tracked
                # owner-death probe, which holds those job handles.
            owner.terminate()
            owner.wait(timeout=10)
            for handle in handles:
                self.assertEqual(windows_jobs.WaitForSingleObject(handle, 10000), 0)
            self.assertIsNone(control.poll())
        finally:
            if owner.poll() is None:
                owner.terminate()
                owner.wait(timeout=10)
            control.terminate()
            control.wait(timeout=10)
            if owner.stdout:
                owner.stdout.close()
            for handle in handles:
                windows_jobs.CloseHandle(handle)


if __name__ == '__main__':
    unittest.main()

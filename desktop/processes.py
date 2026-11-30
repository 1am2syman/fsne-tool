"""Backend-owned subprocesses; browser launches must use a separate OS launch.

POSIX containment is a process group: descendants that call setsid() escape.
Once a group is empty, its numeric ID can eventually be reused; callers should
close children promptly. Linux drain treats /proc zombies as dead, not writers.
Windows cancellation is immediate: hidden-console processes have no general
safe graceful signal. Interrupted Git can leave index.lock for the caller to
report and handle. Captured output gets a short EOF grace after leader exit;
wait reports a timeout without cancelling, while run cancels lingering descendants.
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

from desktop.contracts import ChildResult, ChildSpec

_DRAIN_TIMEOUT = 5.0
_CAPTURE_GRACE = 0.5


def noninteractive_git_env(base: Mapping[str, str]) -> dict[str, str]:
    """Disable interactive Git/credential prompts; preserve custom SSH commands.

    SSH commands and Git configuration remain unchanged. A custom SSH command
    must avoid prompting. Git commit signing may still invoke pinentry; callers
    must handle that separately.
    """
    env = dict(base)
    env.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never', GIT_ASKPASS='',
               SSH_ASKPASS='', SSH_ASKPASS_REQUIRE='never')
    return env


def _validate(spec: ChildSpec) -> None:
    if not spec.argv or not Path(spec.cwd).is_absolute():
        raise ValueError('child argv must be nonempty and cwd absolute')
    if os.name == 'nt' and not Path(spec.argv[0]).is_absolute():
        raise ValueError('Windows executable path must be absolute')
    for key, value in spec.env.items():
        if not key or '\0' in key or '\0' in value or ('=' in key and not (key.startswith('=') and '=' not in key[1:])):
            raise ValueError('invalid child environment entry')
    for name in ('stdin', 'stdout', 'stderr'):
        mode = getattr(spec, name)
        if mode not in ('inherit', 'capture', 'discard', 'file'):
            raise ValueError(f'invalid {name} mode: {mode}')
        if name == 'stdin' and mode == 'capture':
            raise ValueError('stdin cannot be captured')
        if mode == 'file' and getattr(spec, name + '_file') is None:
            raise ValueError(f'{name} file is required')


def _stream(spec: ChildSpec, name: str):
    mode = getattr(spec, name)
    return {'inherit': None, 'capture': subprocess.PIPE, 'discard': subprocess.DEVNULL,
            'file': getattr(spec, name + '_file')}[mode]


def _group_has_live_processes(pgid: int) -> bool:
    proc = Path('/proc')
    if proc.is_dir():
        for entry in proc.iterdir():
            if not entry.name.isdecimal():
                continue
            try:
                fields = (entry / 'stat').read_text().rsplit(') ', 1)[1].split()
                if int(fields[2]) == pgid and fields[0] not in ('Z', 'X'):
                    return True
            except (FileNotFoundError, ProcessLookupError, IndexError, ValueError):
                # /proc entries can disappear or be truncated while scanned.
                continue
        return False
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    return True


class _PosixProcess:
    def __init__(self, spec: ChildSpec):
        self.process = subprocess.Popen(spec.argv, cwd=spec.cwd, env=dict(spec.env),
                                        stdin=_stream(spec, 'stdin'), stdout=_stream(spec, 'stdout'),
                                        stderr=_stream(spec, 'stderr'), start_new_session=True)
        self.pid = self.process.pid
        self.stdout = self.process.stdout
        self.stderr = self.process.stderr

    def wait(self, timeout):
        try:
            return self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError('child wait timed out') from exc

    def _drain_group(self, timeout):
        deadline = time.monotonic() + timeout
        while _group_has_live_processes(self.pid):
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)
        return True

    def terminate_tree(self):
        with suppress(ProcessLookupError):
            os.killpg(self.pid, signal.SIGTERM)
        if not self._drain_group(_DRAIN_TIMEOUT):
            with suppress(ProcessLookupError):
                os.killpg(self.pid, signal.SIGKILL)
            if not self._drain_group(_DRAIN_TIMEOUT):
                raise TimeoutError('owned process group did not drain')
        self.wait(_DRAIN_TIMEOUT)

    def close(self):
        pass


class _Child:
    def __init__(self, owner, process):
        self._owner = owner
        self._process = process
        self._lock = threading.Lock()
        self._control = threading.Lock()
        self._result = None
        self._exit_at = None
        self._closed = False
        self._terminated = threading.Event()
        self._buffers = {'stdout': bytearray(), 'stderr': bytearray()}
        self._readers = []
        for name in ('stdout', 'stderr'):
            stream = getattr(process, name)
            if stream is not None:
                thread = threading.Thread(target=self._drain, args=(name, stream), daemon=True)
                self._readers.append(thread)
                thread.start()

    @property
    def pid(self):
        return self._process.pid

    def _drain(self, name, stream):
        try:
            while data := stream.read(65536):
                self._buffers[name].extend(data)
        finally:
            stream.close()

    def _terminate(self):
        with self._control:
            if not self._closed and not self._terminated.is_set():
                self._process.terminate_tree()
                self._terminated.set()

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + max(0, timeout)
        with self._lock:
            if self._result is not None:
                return self._result
            remaining = None if deadline is None else max(0, deadline - time.monotonic())
            code = self._process.wait(remaining)
            if self._exit_at is None:
                self._exit_at = time.monotonic()
            grace = self._exit_at + _CAPTURE_GRACE
            for reader in self._readers:
                until = grace if deadline is None else min(grace, deadline)
                reader.join(max(0, until - time.monotonic()))
            if any(reader.is_alive() for reader in self._readers) and self._terminated.is_set():
                cleanup_deadline = deadline if deadline is not None else time.monotonic() + _DRAIN_TIMEOUT
                for reader in self._readers:
                    reader.join(max(0, cleanup_deadline - time.monotonic()))
            if any(reader.is_alive() for reader in self._readers):
                raise TimeoutError('child output drain timed out')
            self._result = ChildResult(code, bytes(self._buffers['stdout']) if self._process.stdout else None,
                                       bytes(self._buffers['stderr']) if self._process.stderr else None)
            return self._result

    def cancel(self):
        self._terminate()
        self.wait(_DRAIN_TIMEOUT)

    def close(self):
        self._terminate()
        self.wait(_DRAIN_TIMEOUT)
        with self._control:
            if not self._closed:
                self._process.close()
                self._closed = True
        self._owner._forget(self)


class _Owner:
    def __init__(self):
        self._lock = threading.RLock()
        self._children = set()
        self._closed = False
        if os.name == 'nt':
            from desktop.windows_jobs import WindowsJob
            self._job = WindowsJob()
        else:
            self._job = None

    def start(self, spec):
        _validate(spec)
        with self._lock:
            if self._closed:
                raise RuntimeError('child owner is closed')
            process = self._job.start(spec) if self._job else _PosixProcess(spec)
            child = _Child(self, process)
            self._children.add(child)
            return child

    def _forget(self, child):
        with self._lock:
            self._children.discard(child)

    def run(self, spec, *, timeout=None, cancel_event=None):
        child = self.start(spec)
        deadline = None if timeout is None else time.monotonic() + max(0, timeout)
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError('child cancelled')
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise TimeoutError('child timed out')
                try:
                    return child.wait(min(0.1, remaining) if remaining is not None else 0.1)
                except TimeoutError:
                    if child._exit_at is not None and time.monotonic() >= child._exit_at + _CAPTURE_GRACE:
                        child.cancel()
                        return child.wait(_DRAIN_TIMEOUT)
                    continue
        except BaseException:
            child.cancel()
            raise
        finally:
            child.close()

    def cancel_all(self):
        """Cancel the current snapshot; callers must stop admission first."""
        with self._lock:
            children = tuple(self._children)
        errors = []
        for child in children:
            try:
                child.cancel()
                child.close()
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise ExceptionGroup('child cleanup failed', errors)

    def close(self):
        """Fence new starts and cancel/reap every registered child."""
        with self._lock:
            if self._closed and not self._children:
                return
            self._closed = True
        try:
            self.cancel_all()
        finally:
            if self._job:
                self._job.close()


def create_child_owner():
    """Create the backend's outer child owner before starting provisioning."""
    return _Owner()

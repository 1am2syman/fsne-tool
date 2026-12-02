"""Bounded private lifecycle control; no application-server imports."""
from __future__ import annotations

import contextlib
import dataclasses
import errno
import hashlib
import json
import os
import select
import signal
import socket
import stat
import struct
import sys
import threading
import time
from pathlib import Path
from typing import get_args
from urllib.parse import urlsplit

from desktop.contracts import ContractError, ErrorCode, LiveInstance, RuntimeConfig

_MAX = 65536
_ACTIONS = {"status", "quit", "force_quit"}
_REQUEST_KEYS = {"protocol", "request_id", "product_id", "install_id", "instance_nonce", "action", "confirm_active"}
_RESPONSE_KEYS = {"protocol", "request_id", "product_id", "install_id", "instance_nonce", "accepted", "pid", "process_created", "state", "endpoint", "operations", "progress", "error"}


def _deadline_socket(sock: socket.socket, deadline: float) -> None:
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("control deadline expired")
    sock.settimeout(left)


def _read_exact(sock: socket.socket, size: int, deadline: float) -> bytes:
    data = bytearray()
    while len(data) < size:
        _deadline_socket(sock, deadline)
        part = sock.recv(size - len(data))
        if not part:
            raise ValueError("truncated frame")
        data.extend(part)
    return bytes(data)


def _receive(sock: socket.socket, deadline: float) -> dict:
    size = struct.unpack("!I", _read_exact(sock, 4, deadline))[0]
    if not 0 < size <= _MAX:
        raise ValueError("invalid frame size")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON field")
            result[key] = value
        return result
    try:
        value = json.loads(_read_exact(sock, size, deadline).decode("utf-8"), object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid control JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("frame must be an object")
    return value


def _send(sock: socket.socket, value: dict, deadline: float) -> None:
    payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(payload) > _MAX:
        raise ValueError("frame too large")
    _deadline_socket(sock, deadline)
    sock.sendall(struct.pack("!I", len(payload)) + payload)


def _validate_request(request: dict) -> None:
    if request.get("protocol") != 1 or type(request.get("protocol")) is not int:
        raise ContractError("incompatible_protocol", "Unsupported control protocol")
    if set(request) != _REQUEST_KEYS:
        raise ContractError("invalid_request", "Invalid control request fields")
    for key in ("request_id", "product_id", "install_id"):
        if not isinstance(request[key], str) or not request[key] or len(request[key]) > 256:
            raise ContractError("invalid_request", f"Invalid {key}")
    if not isinstance(request["instance_nonce"], str) or len(request["instance_nonce"]) > 256:
        raise ContractError("invalid_request", "Invalid instance nonce")
    if not isinstance(request["action"], str) or request["action"] not in _ACTIONS or type(request["confirm_active"]) is not bool:
        raise ContractError("invalid_request", "Invalid action or confirmation")
    if request["action"] != "quit" and request["confirm_active"]:
        raise ContractError("invalid_request", "Confirmation is only valid for quit")


def _validate_response(response: dict, config: RuntimeConfig | None = None) -> None:
    if set(response) != _RESPONSE_KEYS:
        raise ContractError("invalid_request", "Invalid control response fields")
    if type(response["protocol"]) is not int or response["protocol"] != 1:
        raise ContractError("incompatible_protocol", "Incompatible control protocol")
    if (type(response["accepted"]) is not bool or type(response["pid"]) is not int or response["pid"] <= 0
            or response["state"] not in ("starting", "ready", "stopping", "stopped", "failed")
            or not isinstance(response["operations"], list) or not isinstance(response["progress"], str)
            or not all(isinstance(response[key], str) and response[key] for key in ("request_id", "product_id", "install_id", "instance_nonce", "process_created"))):
        raise ContractError("invalid_request", "Malformed control response")
    endpoint = response["endpoint"]
    if endpoint is not None:
        if not isinstance(endpoint, str):
            raise ContractError("invalid_request", "Malformed endpoint")
        parsed = urlsplit(endpoint)
        try:
            invalid = (parsed.scheme != "http" or not parsed.netloc or parsed.path != "/fsne/"
                       or parsed.query or parsed.fragment or parsed.username is not None)
            if config is not None and config.mode == "desktop":
                invalid = invalid or parsed.hostname != config.host or parsed.port != config.port
        except ValueError as exc:
            raise ContractError("invalid_request", "Malformed endpoint") from exc
        if invalid:
            raise ContractError("invalid_request", "Malformed endpoint")
    error = response["error"]
    if error is not None and (not isinstance(error, dict) or set(error) != {"code", "message", "log_path"}
            or error["code"] not in get_args(ErrorCode) or not isinstance(error["message"], str)
            or (error["log_path"] is not None and not isinstance(error["log_path"], str))):
        raise ContractError("invalid_request", "Malformed failure")
    keys = {"operation_id", "kind", "phase", "detail", "run_id", "started_at", "progress"}
    for operation in response["operations"]:
        if (not isinstance(operation, dict) or set(operation) != keys
                or operation["phase"] not in ("staging", "publishing")
                or not all(isinstance(operation[key], str) for key in ("operation_id", "kind", "detail", "started_at", "progress"))
                or (operation["run_id"] is not None and not isinstance(operation["run_id"], str))):
            raise ContractError("invalid_request", "Malformed operation")


def _path(config: RuntimeConfig) -> str:
    if sys.platform == "win32":
        raise RuntimeError("Unix control path used on Windows")
    # The shared temporary root is safe only after _private_directory checks
    # ownership, mode, and symlinks on our per-user child before binding.
    directory = Path(os.path.sep) / "tmp" / f"fsne-control-{os.getuid()}"
    digest = hashlib.sha256((config.install_id + "|" + str(config.state_dir)).encode()).hexdigest()
    return str(directory / (digest + ".sock"))


def _private_directory(directory: Path) -> None:
    if sys.platform == "win32":
        raise RuntimeError("Unix directory used on Windows")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ContractError("foreign_instance", f"Control directory is not private: {directory}")


def _creation(pid: int) -> str:
    # /proc stat comm can include spaces and parentheses; fields after its final ')' start at field 3.
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]


def _peer(sock: socket.socket) -> tuple[int, int]:
    if sys.platform == "win32":
        raise RuntimeError("Unix peer credentials used on Windows")
    if not hasattr(socket, "SO_PEERCRED"):
        raise ContractError("foreign_instance", "Peer credentials unavailable")
    pid, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return pid, uid


class _Server:
    def __init__(self, config, lifecycle, instance):
        self.config, self.lifecycle, self.instance = config, lifecycle, instance
        self._lock = threading.Lock()
        self._endpoint = instance.endpoint
        self._progress = ""
        self._force_requested = False
        self._closed = threading.Event()
        self._sock = None
        self._thread = None
        self._workers: set[threading.Thread] = set()
        self._record = None

    def start(self):
        if sys.platform == "win32":
            raise RuntimeError("Unix control server used on Windows")
        directory = self.config.state_dir / "runtime"
        _private_directory(directory)
        _private_directory(Path(_path(self.config)).parent)
        if self.instance.pid != os.getpid() or self.instance.process_created != _creation(os.getpid()):
            raise ContractError("foreign_instance", "Instance must describe the current process")
        import fcntl
        record = os.fdopen(os.open(directory / "instance.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600), "r+b")
        try:
            os.fchmod(record.fileno(), 0o600)
            for attempt in range(5):
                try:
                    fcntl.flock(record, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if attempt == 4:
                        raise
                    time.sleep(0.02)
        except (OSError, BlockingIOError) as exc:
            record.close()
            raise ContractError("foreign_instance", "Instance record is already held") from exc
        self._record = record
        sock = None
        bound = False
        try:
            record.seek(0)
            record.truncate()
            record.write(json.dumps({"pid": self.instance.pid, "process_created": self.instance.process_created,
                                     "executable": str(Path('/proc/self/exe').resolve()), "install_id": self.config.install_id,
                                     "nonce": self.instance.nonce}).encode())
            record.flush()
            try:
                existing = os.lstat(_path(self.config))
            except FileNotFoundError:
                pass
            else:
                if not stat.S_ISSOCK(existing.st_mode) or existing.st_uid != os.getuid():
                    raise ContractError("foreign_instance", "Control path is not an owned socket")
                os.unlink(_path(self.config))
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.bind(_path(self.config))
            bound = True
            os.chmod(_path(self.config), 0o600)
            sock.listen(16)
            sock.settimeout(0.2)
        except (OSError, ContractError) as exc:
            if sock is not None:
                sock.close()
            if bound:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(_path(self.config))
            record.close()
            self._record = None
            if isinstance(exc, ContractError):
                raise
            raise ContractError("startup_failed", f"Cannot establish control listener: {exc}") from exc
        self._sock = sock
        self._thread = threading.Thread(target=self._run, name="fsne-control", daemon=True)
        self._thread.start()

    def set_endpoint(self, endpoint):
        with self._lock:
            self._endpoint = endpoint

    def set_progress(self, progress):
        with self._lock:
            self._progress = progress

    def _run(self):
        if sys.platform == "win32":
            raise RuntimeError("Unix listener used on Windows")
        listener = self._sock
        assert listener is not None
        failures = 0
        while not self._closed.is_set():
            try:
                client, _ = listener.accept()
                failures = 0
            except TimeoutError:
                continue
            except OSError as exc:
                if self._closed.is_set():
                    break
                failures += 1
                if exc.errno in (errno.EINTR, errno.EAGAIN, errno.EMFILE, errno.ENFILE, errno.ENOBUFS, errno.ENOMEM) and failures <= 3:
                    self._closed.wait(0.05 * failures)
                    continue
                self._listener_failed(exc)
                listener.close()
                break
            with self._lock:
                if len(self._workers) >= 16:
                    client.close()
                    continue
                worker = threading.Thread(target=self._handle, args=(client,), daemon=True)
                self._workers.add(worker)
                worker.start()

    def _listener_failed(self, exc):
        import logging

        logging.getLogger(__name__).error("Private control listener failed: %s", exc)
        self.lifecycle.request_stop(confirm_active=True)
        self._closed.set()

    def _handle(self, client):
        if sys.platform == "win32":
            raise RuntimeError("Unix peer used on Windows")
        try:
            with client:
                _, uid = _peer(client)
                if uid != os.getuid():
                    return
                deadline = time.monotonic() + 5
                request = _receive(client, deadline)
                response = self._response(request)
                _send(client, response, deadline)
        except (OSError, ValueError, UnicodeError, ContractError):
            pass
        finally:
            with self._lock:
                self._workers.discard(threading.current_thread())

    def _response(self, request):
        accepted = False
        error = None
        try:
            _validate_request(request)
            if request["product_id"] != self.config.product_id or request["install_id"] != self.config.install_id:
                raise ContractError("foreign_instance", "Different installation")
            if request["instance_nonce"] != self.instance.nonce and not (request["action"] == "status" and request["instance_nonce"] == ""):
                raise ContractError("stale_instance", "Instance nonce does not match")
            if request["action"] == "quit":
                self.lifecycle.request_stop(confirm_active=request["confirm_active"])
            elif request["action"] == "force_quit":
                with self._lock:
                    self._force_requested = True
            accepted = True
        except ContractError as exc:
            error = {"code": exc.code, "message": str(exc), "log_path": str(exc.log_path) if exc.log_path else None}
        state, failure, operations = self.lifecycle.snapshot()
        if error is None and failure is not None:
            error = {"code": failure.code, "message": failure.message, "log_path": str(failure.log_path) if failure.log_path else None}
        with self._lock:
            endpoint, progress = self._endpoint, self._progress
        return {"protocol": 1, "request_id": request.get("request_id", ""), "product_id": self.config.product_id,
                "install_id": self.config.install_id, "instance_nonce": self.instance.nonce,
                "accepted": accepted, "pid": self.instance.pid, "process_created": self.instance.process_created,
                "state": state, "endpoint": endpoint,
                "operations": [dataclasses.asdict(op) for op in operations], "progress": progress, "error": error}

    def close(self):
        self._closed.set()
        if self._sock is not None:
            self._sock.close()
        if self._thread is not None:
            self._thread.join()
        with self._lock:
            workers = tuple(self._workers)
        for worker in workers:
            worker.join(5.5)
        if self._record is not None:
            try:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(_path(self.config))
            finally:
                self._record.close()
                self._record = None


class _Client:
    def __init__(self, config):
        self.config = config

    def request(self, request, *, timeout):
        if sys.platform == "win32":
            raise RuntimeError("Unix client used on Windows")
        _validate_request(request)
        deadline = time.monotonic() + max(timeout, 0)
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                _deadline_socket(sock, deadline)
                sock.connect(_path(self.config))
                pid, uid = _peer(sock)
                if uid != os.getuid():
                    raise ContractError("foreign_instance", "Control server is another user")
                _send(sock, request, deadline)
                response = _receive(sock, deadline)
            _validate_response(response, self.config)
            if response["request_id"] != request["request_id"] or response["product_id"] != self.config.product_id or response["install_id"] != self.config.install_id:
                raise ContractError("foreign_instance", "Control response identity mismatch")
            if type(response["pid"]) is not int or response["pid"] != pid or response["process_created"] != _creation(pid):
                raise ContractError("foreign_instance", "Control process identity mismatch")
            if not isinstance(response["instance_nonce"], str) or not response["instance_nonce"] or (request["instance_nonce"] and response["instance_nonce"] != request["instance_nonce"]):
                raise ContractError("stale_instance", "Control nonce mismatch")
            return response
        except TimeoutError as exc:
            raise ContractError("timeout", "Control request timed out") from exc
        except (OSError, ValueError, UnicodeError) as exc:
            raise ContractError("stale_instance", f"Control connection failed: {exc}") from exc


def current_process_created() -> str:
    """Return the kernel creation identity used in LiveInstance and verification."""
    if os.name == "nt":
        from desktop.windows_pipe import _GetCurrentProcess, _process_details
        return _process_details(_GetCurrentProcess())[0]
    return _creation(os.getpid())


def connect(config: RuntimeConfig):
    if os.name == "nt":
        from desktop import windows_pipe
        return windows_pipe.connect(config)
    return _Client(config)


def serve(config: RuntimeConfig, lifecycle, instance: LiveInstance):
    if os.name == "nt":
        from desktop import windows_pipe
        return windows_pipe.serve(config, lifecycle, instance)
    return _Server(config, lifecycle, instance)


def _read_locked_record(config):
    if sys.platform == "win32":
        raise RuntimeError("Unix record used on Windows")
    import fcntl
    path = config.state_dir / "runtime" / "instance.lock"
    try:
        record = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        if os.path.lexists(_path(config)):
            raise ValueError("control socket exists without an instance record") from None
        return None
    try:
        info = os.fstat(record)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("record is not private")
        try:
            fcntl.flock(record, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            return None
        with os.fdopen(os.dup(record), "rb") as stream:
            data = json.load(stream)
        return data
    finally:
        os.close(record)


def _verify_posix(config, expected=None):
    if sys.platform == "win32":
        raise RuntimeError("Unix verification used on Windows")
    data = _read_locked_record(config)
    if data is None:
        return None
    if not isinstance(data, dict) or set(data) != {"pid", "process_created", "executable", "install_id", "nonce"}:
        raise ValueError("invalid instance record")
    pid = data["pid"]
    if (type(pid) is not int or pid <= 0 or data["install_id"] != config.install_id
            or not isinstance(data["nonce"], str) or not data["nonce"]
            or not isinstance(data["process_created"], str) or not data["process_created"]
            or not isinstance(data["executable"], str) or not data["executable"]
            or (expected is not None and data != expected)):
        raise ValueError("instance record mismatch")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        sock.connect(_path(config))
        peer_pid, peer_uid = _peer(sock)
    if peer_pid != pid or peer_uid != os.getuid():
        raise ValueError("pipe peer identity mismatch")
    if data["process_created"] != _creation(pid):
        raise ValueError("process creation identity mismatch")
    executable = Path(f"/proc/{pid}/exe").resolve(strict=True)
    if executable != Path(data["executable"]).resolve(strict=True) or executable != config.python.resolve(strict=True):
        raise ValueError("process executable mismatch")
    return data


class _PosixForceTarget:
    def __init__(self, config, data, handle):
        self._config, self._data, self._handle = config, data, handle
        self.pid = data["pid"]
        self.process_created = data["process_created"]
        self.executable = Path(data["executable"])

    def terminate(self):
        if sys.platform == "win32":
            raise RuntimeError("Unix force target used on Windows")
        try:
            if self._handle is None or _verify_posix(self._config, self._data) is None:
                raise ValueError("instance no longer holds its record")
            signal.pidfd_send_signal(self._handle, signal.SIGKILL)
        except (OSError, ValueError) as exc:
            raise ContractError("force_refused", f"Cannot verify force target: {exc}") from exc

    def wait(self, timeout):
        if self._handle is None:
            raise ContractError("force_refused", "Force target is closed")
        return bool(select.select([self._handle], [], [], timeout)[0])

    def close(self):
        if self._handle is not None:
            os.close(self._handle)
            self._handle = None


def _locate_posix(config):
    if sys.platform == "win32":
        raise RuntimeError("Unix locator used on Windows")
    try:
        if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
            raise ValueError("retained process handles are unavailable")
        data = _verify_posix(config)
        if data is None:
            return None
        handle = os.pidfd_open(data["pid"])
        try:
            if _verify_posix(config, data) is None:
                raise ValueError("instance disappeared during verification")
        except BaseException:
            os.close(handle)
            raise
        return _PosixForceTarget(config, data, handle)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise ContractError("force_refused", f"Cannot verify force target: {exc}") from exc


def locate_force_target(config: RuntimeConfig):
    if os.name == "nt":
        from desktop import windows_pipe
        return windows_pipe.locate_force_target(config)
    return _locate_posix(config)

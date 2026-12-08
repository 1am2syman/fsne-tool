"""Installation identity and process-lifetime maintenance and bootstrap locks.

Acquire in order: maintenance, startup, provisioning, data-root leases.
"""
from __future__ import annotations

import hashlib
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

from desktop.contracts import ContractError, LaunchMode, RuntimeConfig

SHELL_AUMID = "FSNE.Tool.Desktop"


def shell_executable(checkout: Path) -> Path:
    """Path to the shipped Rust WebView2 desktop shell binary."""
    return checkout / "desktop" / "windows" / "FSNE.exe"


def _dacl_matches(actual: str, expected: str) -> bool:
    if actual == expected:
        return True
    if expected.startswith("D:P(") and actual == "D:PAI(" + expected[4:]:
        return True
    return False


def _map_ntstatus(status: int, to_dos_error: Callable[[int], int], action: str) -> OSError | None:
    if status == 0:
        return None
    dos_error = int(to_dos_error(status))
    if sys.platform == "win32":
        import ctypes
        return ctypes.WinError(dos_error, action)
    return OSError(dos_error, f"{action}: Windows error {dos_error}")


def _local_app_data() -> Path:
    if sys.platform != "win32":
        return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    import ctypes
    from ctypes import wintypes
    from uuid import UUID

    class GUID(ctypes.Structure):
        _fields_ = [("data", ctypes.c_ubyte * 16)]

    guid = GUID((ctypes.c_ubyte * 16).from_buffer_copy(UUID("f1b32785-6fba-4fcf-9d55-7b8e7f157091").bytes_le))
    result = wintypes.LPWSTR()
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(wintypes.LPWSTR)]
    shell.SHGetKnownFolderPath.restype = ctypes.c_long
    if shell.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(result)) != 0:
        raise ContractError("internal_error", "Cannot resolve LocalAppData known folder")
    try:
        if result.value is None:
            raise ContractError("internal_error", "LocalAppData known folder returned no path")
        return Path(result.value)
    finally:
        ole = ctypes.WinDLL("ole32")
        ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole.CoTaskMemFree.restype = None
        ole.CoTaskMemFree(ctypes.cast(result, ctypes.c_void_p))


def runtime_config(checkout: Path, mode: LaunchMode, *, state_dir: Path | None = None,
                   host: str | None = None, port: int | None = None) -> RuntimeConfig:
    try:
        root = checkout.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("checkout is not a directory")
        canonical = os.path.normcase(str(root))
    except (OSError, ValueError) as exc:
        raise ContractError("internal_error", f"Cannot resolve checkout identity: {exc}") from exc
    if mode not in ("desktop", "server"):
        raise ContractError("invalid_request", "Invalid launch mode")
    host = host if host is not None else "127.0.0.1"
    if mode == "desktop" and host != "127.0.0.1":
        raise ContractError("invalid_request", "Desktop mode requires loopback")
    port = 8770 if port is None else port
    if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
        raise ContractError("invalid_request", "Invalid port")
    if mode == "desktop" and port != 8770 and state_dir is None:
        raise ContractError("invalid_request", "Desktop port override requires an isolated state directory")
    install_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    state = (state_dir.resolve() if state_dir is not None else _local_app_data() / "FSNE" / install_id)
    python = root / "runtime/windows-x64/fsne.exe" if os.name == "nt" else Path(sys.executable).resolve()
    pythonw = root / "runtime/windows-x64/pythonw.exe" if os.name == "nt" else python
    return RuntimeConfig("FSNE", install_id, root, python, pythonw, state, state / "logs/backend.log", mode, host, port)


def enable_bytecode_cache(state_dir: Path) -> Path:
    """Store repo .pyc files under state_dir so the git checkout stays clean even under -B."""
    cache = state_dir / "pycache"
    sys.pycache_prefix = str(cache)
    sys.dont_write_bytecode = False
    return cache


class _Handle:
    def __init__(self, close):
        self._close = close

    def close(self) -> None:
        if self._close is not None:
            close, self._close = self._close, None
            close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()


def _lock(path: Path, shared: bool, timeout: float | None, *, maintenance: bool = False) -> _Handle:
    deadline = None if timeout is None else time.monotonic() + max(0, timeout)
    runtime_file = False
    if sys.platform == "win32" and path.name == "startup.lock":
        runtime_file = True
        from desktop.windows_pipe import create_runtime_file, repair_runtime
        try:
            repair_runtime(path.parent)
            try:
                create_runtime_file(path)
            except OSError as exc:
                if getattr(exc, "winerror", exc.errno) not in (32, 33):
                    raise
        except (OSError, ValueError) as exc:
            raise ContractError("startup_failed", f"Cannot prepare runtime directory for {path}: {exc}") from exc
    else:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if sys.platform == "win32":
        return _windows_lock(path, shared, deadline, maintenance, existing_only=runtime_file)
    import fcntl
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        while True:
            try:
                fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
                return _Handle(lambda: os.close(fd))
            except BlockingIOError:
                if deadline is not None and time.monotonic() >= deadline:
                    raise ContractError("maintenance_locked" if maintenance else "timeout", f"Lock busy: {path}") from None
                time.sleep(0.02)
    except BaseException:
        os.close(fd)
        raise


def _windows_lock(path: Path, shared: bool, deadline: float | None, maintenance: bool,
                  *, existing_only: bool = False) -> _Handle:
    if sys.platform != "win32":
        raise RuntimeError("Windows lock used on another platform")
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    disposition = 3 if existing_only else 4
    flags = 0x00200080 if existing_only else 0x80
    # Exclusive share mode coordinates with cmd.exe write-redirection locks.
    while True:
        handle = kernel.CreateFileW(str(path), 0xC0000000, 3 if shared else 0, None, disposition, flags, None)
        if handle != wintypes.HANDLE(-1).value:
            return _Handle(lambda held=handle: kernel.CloseHandle(held))
        error = ctypes.get_last_error()
        if error not in (32, 33):
            raise ContractError("internal_error", f"Cannot acquire lock {path}: Windows error {error}")
        if deadline is not None and time.monotonic() >= deadline:
            raise ContractError("maintenance_locked" if maintenance else "timeout", f"Lock busy: {path}")
        time.sleep(0.02)


class _Locks:
    def __init__(self, config: RuntimeConfig):
        self._config = config

    def maintenance_shared(self, timeout: float | None) -> _Handle:
        return _lock(self._config.checkout / ".fsne-maintenance.lock", True, timeout, maintenance=True)

    def maintenance_exclusive(self, timeout: float | None) -> _Handle:
        return _lock(self._config.checkout / ".fsne-maintenance.lock", False, timeout, maintenance=True)

    def startup(self, timeout: float | None) -> _Handle:
        return _lock(self._config.state_dir / "runtime/startup.lock", False, timeout)

    def provisioning(self, timeout: float | None) -> _Handle:
        # Provisioning changes this checkout, regardless of per-user state.
        return _lock(self._config.checkout / ".fsne-provisioning.lock", False, timeout)


def create_locks(config: RuntimeConfig) -> _Locks:
    return _Locks(config)

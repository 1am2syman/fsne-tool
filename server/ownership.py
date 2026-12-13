"""Same-machine ownership of the effective runs and history roots.

The POSIX adapter coordinates processes of the same user. Across instances,
roots must be identical or disjoint; ancestor/descendant overlap is unsupported.
Windows uses machine-wide named mutexes and handle-resolved local paths.
Lock files are persistent names, not evidence of a live owner. Linux accepts
ext2/3/4, XFS, Btrfs, F2FS, tmpfs and overlayfs; other filesystem types fail
closed. Overlayfs backing is assumed local; this is not verified. Cross-user
POSIX and cross-machine exclusion are outside this adapter's guarantee.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import stat
import sys
import threading
import time
import uuid
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path

from desktop.contracts import ContractError, DataRoots, ResolvedRoots, RootSource


def _default_data_dir() -> Path:
    if sys.platform != "win32":
        return Path.home() / "Documents" / "FSNE"
    folder_id = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("fdd39ad0-238f-46af-adb4-6c85480369c7").bytes_le)
    result = ctypes.c_wchar_p()
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    shell.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
    shell.SHGetKnownFolderPath.restype = ctypes.c_long
    ole = ctypes.WinDLL("ole32", use_last_error=True)
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole.CoTaskMemFree.restype = None
    try:
        if shell.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(result)) != 0 or not result.value:
            raise ContractError("unsupported_root", "Windows could not locate Documents; set FSNE_RUNS_DIR and FSNE_HISTORY_DIR")
        return Path(result.value) / "FSNE"
    finally:
        if result:
            ole.CoTaskMemFree(ctypes.cast(result, ctypes.c_void_p))


def settings_path() -> Path:
    """Return the settings path used by root resolution and its shared lock."""
    override = os.environ.get("FSNE_SETTINGS_PATH")
    return Path(override) if override else _default_data_dir() / "settings.json"


def resolve_roots() -> ResolvedRoots:
    """Resolve the existing environment > settings > Documents policy without writes."""
    path = settings_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    saved = raw if isinstance(raw, dict) else {}

    def resolve(key: str, env: str, suffix: str) -> tuple[Path, RootSource]:
        override = os.environ.get(env)
        value = saved.get(key)
        if override:
            return Path(override).absolute(), "env"
        if isinstance(value, str) and value.strip():
            return Path(value.strip()).absolute(), "settings"
        return (_default_data_dir() / suffix).absolute(), "default"

    runs, runs_source = resolve("runs_dir", "FSNE_RUNS_DIR", "runs")
    history, history_source = resolve("history_dir", "FSNE_HISTORY_DIR", "history")
    return ResolvedRoots(DataRoots(runs, history), runs_source, history_source,
                         history_source == "default")


def _windows_volume_directories(final_path: str, *, is_directory: bool) -> list[str]:
    """Walk a GUID volume root without pathlib's version-dependent parsing."""
    match = re.fullmatch(r"(\\\\\?\\Volume\{[0-9a-fA-F-]+\}\\)(.*)", final_path, re.IGNORECASE)
    if not match:
        raise ContractError("unsupported_root", f"Invalid local volume path: {final_path}")
    root, remainder = match.groups()
    components = [part for part in remainder.split("\\") if part]
    if not is_directory and components:
        components.pop()
    result = [root]
    current = root.rstrip("\\")
    for component in components:
        current += "\\" + component
        result.append(current)
    return result


def _windows_uppercase(value: str) -> str:
    if sys.platform != "win32":
        raise ContractError("unsupported_root", "Windows case mapping requires Windows")
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LCMapStringEx.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, ctypes.c_int,
                                    wintypes.LPWSTR, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t]
    kernel.LCMapStringEx.restype = ctypes.c_int
    needed = kernel.LCMapStringEx("", 0x200, value, -1, None, 0, None, None, 0)
    if not needed:
        raise ContractError("unsupported_root", f"Cannot map Windows path case: {ctypes.get_last_error()}")
    output = ctypes.create_unicode_buffer(needed)
    if not kernel.LCMapStringEx("", 0x200, value, -1, output, needed, None, None, 0):
        raise ContractError("unsupported_root", f"Cannot map Windows path case: {ctypes.get_last_error()}")
    return output.value


def _windows_identity(path: Path) -> str:
    """Resolve existing components by handle and append absent components."""
    if sys.platform != "win32":
        raise ContractError("unsupported_root", "Windows root identity requires Windows")
    from ctypes import wintypes

    if not path.is_absolute() or str(path).startswith("\\\\"):
        raise ContractError("unsupported_root", f"Only absolute local Windows paths are supported: {path}")
    for part in path.parts[1:]:
        if part in (".", "..") or part.endswith((".", " ")) or any(c in part for c in ':*?"<>|'):
            raise ContractError("unsupported_root", f"Ambiguous Windows path component: {part}")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    kernel.GetDriveTypeW.restype = wintypes.UINT
    if kernel.GetDriveTypeW(path.anchor) != 3:  # DRIVE_FIXED; reject mapped, removable and unknown drives.
        raise ContractError("unsupported_root", f"Root must be on a fixed local drive: {path}")
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    kernel.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetVolumeInformationByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetVolumeInformationByHandleW.restype = wintypes.BOOL
    kernel.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
    missing: list[str] = []
    current = path
    while True:
        try:
            current.lstat()
            break
        except FileNotFoundError:
            if current == current.parent:
                raise ContractError("unsupported_root", f"Cannot resolve a local ancestor of {path}") from None
            missing.append(current.name)
            current = current.parent
        except OSError as exc:
            raise ContractError("unsupported_root", f"Cannot inspect {current}: {exc}") from exc
    handle = kernel.CreateFileW(str(current), 0, 7, None, 3, 0x02000000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ContractError("unsupported_root", f"Cannot open root ancestor {current}: Windows error {ctypes.get_last_error()}")
    try:
        filesystem = ctypes.create_unicode_buffer(32)
        if not kernel.GetVolumeInformationByHandleW(handle, None, 0, None, None, None, filesystem, len(filesystem)) or filesystem.value.upper() != "NTFS":
            raise ContractError("unsupported_root", f"Only verified local NTFS volumes are supported: {current}")
        size = kernel.GetFinalPathNameByHandleW(handle, None, 0, 1)  # VOLUME_NAME_GUID
        if not size:
            raise ContractError("unsupported_root", f"Cannot resolve local volume for {current}: Windows error {ctypes.get_last_error()}")
        buffer = ctypes.create_unicode_buffer(size + 1)
        written = kernel.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 1)
        if not written or written >= len(buffer) or not buffer.value.lower().startswith("\\\\?\\volume{"):
            raise ContractError("unsupported_root", f"Unsupported or unresolved volume for {current}")
        # A case-sensitive directory makes case-normalized names unsafe. Check
        # every resolved ancestor, including those reached through junctions.
        for directory in _windows_volume_directories(buffer.value, is_directory=current.is_dir()):
            directory_handle = kernel.CreateFileW(directory, 0, 7, None, 3, 0x02000000, None)
            if directory_handle == wintypes.HANDLE(-1).value:
                raise ContractError("unsupported_root", f"Cannot inspect directory identity: {directory}")
            try:
                flags = wintypes.DWORD()
                if not kernel.GetFileInformationByHandleEx(directory_handle, 23, ctypes.byref(flags), ctypes.sizeof(flags)) or flags.value & 1:
                    raise ContractError("unsupported_root", f"Cannot verify case-insensitive directory: {directory}")
            finally:
                kernel.CloseHandle(directory_handle)
        return _windows_uppercase(buffer.value.rstrip("\\") + ("\\" + "\\".join(reversed(missing)) if missing else ""))
    finally:
        kernel.CloseHandle(handle)


class _WindowsLock:
    def __init__(self, key: str, timeout: float | None) -> None:
        self._release = threading.Event()
        self._ready = threading.Event()
        self._error: Exception | None = None
        self._thread = threading.Thread(target=self._run, args=(key, timeout), daemon=True, name="fsne-root-mutex")
        self._thread.start()
        self._ready.wait()
        if self._error:
            raise self._error

    def _run(self, key: str, timeout: float | None) -> None:
        try:
            self._own(key, timeout)
        except BaseException as exc:
            if self._ready.is_set():
                os._exit(1)
            self._error = ContractError("unsupported_root", f"Windows mutex owner failed: {exc}")
            self._ready.set()

    def _own(self, key: str, timeout: float | None) -> None:
        if sys.platform != "win32":
            raise ContractError("unsupported_root", "Windows mutex ownership requires Windows")
        from ctypes import wintypes

        class SecurityAttributes(ctypes.Structure):
            _fields_ = [("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wintypes.BOOL)]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
        advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
        kernel.CreateMutexW.argtypes = [ctypes.POINTER(SecurityAttributes), wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        descriptor = ctypes.c_void_p()
        handle = None
        acquired = False
        try:
            if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW("D:(A;;GA;;;WD)", 1, ctypes.byref(descriptor), None):
                raise OSError(ctypes.get_last_error(), "Cannot create mutex security descriptor")
            security = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
            name = "Global\\FSNE-root-" + hashlib.sha256(key.encode("utf-8")).hexdigest()
            handle = kernel.CreateMutexW(ctypes.byref(security), False, name)
            if not handle:
                raise OSError(ctypes.get_last_error(), "Cannot create or open machine-wide mutex")
            milliseconds = 0xffffffff if timeout is None else min(0xfffffffe, max(0, int(timeout * 1000)))
            result = kernel.WaitForSingleObject(handle, milliseconds)
            if result == 0x102:
                raise ContractError("lease_conflict", f"Storage ownership is already held: {key}")
            if result not in (0, 0x80):
                raise OSError(ctypes.get_last_error(), "Cannot wait on machine-wide mutex")
            acquired = True
            self._ready.set()
            self._release.wait()
            if not kernel.ReleaseMutex(handle):
                os._exit(1)  # Never continue writing if an owned mutex was lost.
        except Exception as exc:
            if acquired:
                os._exit(1)
            self._error = exc if isinstance(exc, ContractError) else ContractError("unsupported_root", f"Cannot acquire Windows storage ownership: {exc}")
            self._ready.set()
        finally:
            if handle:
                kernel.CloseHandle(handle)
            if descriptor:
                kernel.LocalFree(descriptor)

    def close(self) -> None:
        self._release.set()
        self._thread.join()

    def __enter__(self) -> _WindowsLock:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()


def _windows_lock(key: str, timeout: float | None) -> _WindowsLock:
    return _WindowsLock(key, timeout)


def _linux_filesystem(path: Path) -> int:
    """Identify the filesystem of the nearest existing ancestor using statfs."""
    current = path
    while True:
        try:
            current.stat()
            break
        except FileNotFoundError:
            if current == current.parent:
                raise ContractError("unsupported_root", f"Cannot locate existing ancestor: {path}") from None
            current = current.parent
        except OSError as exc:
            raise ContractError("unsupported_root", f"Cannot inspect {current}: {exc}") from exc
    libc = ctypes.CDLL(None, use_errno=True)
    libc.statfs.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
    libc.statfs.restype = ctypes.c_int
    # statfs writes a platform-specific structure; 512 bytes exceeds Linux's
    # supported ABI sizes and the first field is the signed filesystem magic.
    buffer = (ctypes.c_long * 64)()
    if libc.statfs(os.fsencode(current), ctypes.byref(buffer)):
        error = ctypes.get_errno()
        raise ContractError("unsupported_root", f"Cannot identify filesystem for {current}: {os.strerror(error)}")
    return buffer[0] & 0xffffffff


def _identity(path: Path) -> str:
    if sys.platform == "win32":
        return _windows_identity(path)
    if not path.is_absolute():
        raise ContractError("unsupported_root", f"Root must be absolute: {path}")
    try:
        # realpath resolves aliases and preserves absent trailing components.
        resolved = Path(os.path.realpath(path, strict=os.path.ALLOW_MISSING) if hasattr(os.path, "ALLOW_MISSING") else path.resolve())
        if not sys.platform.startswith("linux"):
            raise ContractError("unsupported_root", "POSIX root leases are supported only on Linux")
        local_filesystems = {0xef53, 0x58465342, 0x9123683e, 0xf2f52010, 0x01021994, 0x794c7630}
        filesystem = _linux_filesystem(resolved)
        if filesystem not in local_filesystems:
            raise ContractError("unsupported_root", f"Unsupported or network filesystem 0x{filesystem:x}: {resolved}")
        return str(resolved)
    except (OSError, RuntimeError) as exc:
        raise ContractError("unsupported_root", f"Cannot resolve {path}: {exc}") from exc


def _root_identities(roots: DataRoots) -> dict[str, Path]:
    runs, history = _identity(roots.runs), _identity(roots.history)
    separator = "\\" if sys.platform == "win32" else os.sep
    if runs == history or runs.startswith(history.rstrip(separator) + separator) or history.startswith(runs.rstrip(separator) + separator):
        raise ContractError("unsupported_root", "Runs and history must be separate, non-nested folders")
    return {runs: roots.runs, history: roots.history}


def _lock_file(key: str, timeout: float | None) -> _LockHandle | _WindowsLock:
    if sys.platform == "win32":
        return _windows_lock(key, timeout)
    import fcntl

    # The contract mandates this shared location; ownership and mode are checked
    # on an O_NOFOLLOW directory handle before any lock file is opened.
    directory = os.path.join(os.path.sep, "tmp", f"fsne-root-leases-{os.getuid()}")
    try:
        with suppress(FileExistsError):
            os.mkdir(directory, 0o700)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        directory_fd = os.open(directory, flags)
        try:
            info = os.fstat(directory_fd)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise OSError("lease directory must be owned by the current user and mode 0700")
            name = hashlib.sha256(key.encode("utf-8")).hexdigest() + ".lock"
            fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=directory_fd)
        finally:
            os.close(directory_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            os.close(fd)
            raise OSError("lease file must be a private, singly linked regular file")
        deadline = None if timeout is None else time.monotonic() + max(0, timeout)
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return _LockHandle(fd)
                except BlockingIOError:
                    if deadline is not None and time.monotonic() >= deadline:
                        raise ContractError("lease_conflict", f"Storage ownership is already held: {key}") from None
                    time.sleep(0.05 if deadline is None else min(0.05, max(0, deadline - time.monotonic())))
        except BaseException:
            os.close(fd)
            raise
    except ContractError:
        raise
    except OSError as exc:
        raise ContractError("unsupported_root", f"Cannot safely acquire storage lock for {key}: {exc}") from exc


class _LockHandle:
    def __init__(self, fd: int) -> None:
        self._fd = fd

    def close(self) -> None:
        if self._fd >= 0:
            fd, self._fd = self._fd, -1
            os.close(fd)

    def __enter__(self) -> _LockHandle:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()


def settings_lock(settings_path: Path, *, timeout: float | None = 0) -> _LockHandle | _WindowsLock:
    return _lock_file("settings:" + _identity(settings_path), timeout)


def _close_locks(locks: Iterable[_LockHandle | _WindowsLock]) -> None:
    for lock in locks:
        with suppress(OSError):
            lock.close()


class _LeaseSet:
    def __init__(self, roots: DataRoots, locks: dict[str, _LockHandle | _WindowsLock], expected: tuple[str, str]) -> None:
        self._roots = roots
        self._expected = expected
        self._locks = locks
        self._transaction: _Replacement | None = None
        self._guard = threading.RLock()
        self._closed = False

    @property
    def roots(self) -> DataRoots:
        return self._roots

    def verify_roots(self) -> None:
        """Fail if a root resolves differently after creation or replacement."""
        with self._guard:
            if self._closed or any(isinstance(lock, _WindowsLock) and not lock._thread.is_alive() for lock in self._locks.values()):
                raise ContractError("unsupported_root", "Storage ownership is closed or its owner has stopped")
            actual = (_identity(self._roots.runs), _identity(self._roots.history))
            if actual != self._expected or set(actual) != set(self._locks):
                raise ContractError("unsupported_root", "Storage root identity changed")

    def prepare_replacement(self, roots: DataRoots) -> _Replacement:
        with self._guard:
            if self._closed or self._transaction is not None:
                raise ContractError("internal_error", "Ownership is closed or a replacement is already pending")
            self.verify_roots()
            identities = _root_identities(roots)
            additions: dict[str, _LockHandle | _WindowsLock] = {}
            try:
                for key in sorted(set(identities) - self._locks.keys()):
                    additions[key] = _lock_file("root:" + key, 0)
            except BaseException:
                _close_locks(additions.values())
                raise
            runs_identity, history_identity = identities
            self._transaction = _Replacement(self, roots, (runs_identity, history_identity), additions)
            return self._transaction

    def close(self) -> None:
        with self._guard:
            if self._transaction is not None:
                self._transaction.close()
            locks, self._locks = self._locks, {}
            self._closed = True
            _close_locks(locks.values())


class _Replacement:
    def __init__(self, owner: _LeaseSet, roots: DataRoots, identities: tuple[str, str], additions: dict[str, _LockHandle | _WindowsLock]) -> None:
        self._owner = owner
        self._roots = roots
        self._identities = identities
        self._additions = additions
        self._finished = False

    def verify_roots(self) -> None:
        """Recheck replacement identities before publishing any target changes."""
        with self._owner._guard:
            if self._finished or self._owner._closed:
                raise ContractError("unsupported_root", "Storage replacement is closed")
            locks = self._owner._locks | self._additions
            if any(isinstance(lock, _WindowsLock) and not lock._thread.is_alive() for lock in locks.values()):
                raise ContractError("unsupported_root", "A storage ownership thread has stopped")
            actual = (_identity(self._roots.runs), _identity(self._roots.history))
            if actual != self._identities or not set(actual).issubset(locks):
                raise ContractError("unsupported_root", "Replacement root identity changed")

    def commit(self) -> _LeaseSet:
        with self._owner._guard:
            if self._finished:
                raise ContractError("internal_error", "Replacement has already finished")
            combined = self._owner._locks | self._additions
            kept = {key: fd for key, fd in combined.items() if key in self._identities}
            result = _LeaseSet(self._roots, kept, self._identities)
            obsolete = [lock for key, lock in combined.items() if key not in self._identities]
            self._owner._locks = {}
            self._owner._closed = True
            self._owner._transaction = None
            self._finished = True
            self._additions = {}
            _close_locks(obsolete)
            return result

    def close(self) -> None:
        with self._owner._guard:
            if not self._finished:
                additions, self._additions = self._additions, {}
                self._owner._transaction = None
                self._finished = True
                _close_locks(additions.values())

    def __enter__(self) -> _Replacement:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()


def acquire_roots(roots: DataRoots, *, timeout: float | None = 0) -> _LeaseSet:
    identities = _root_identities(roots)
    locks: dict[str, _LockHandle | _WindowsLock] = {}
    deadline = None if timeout is None else time.monotonic() + max(0, timeout)
    try:
        for key in sorted(identities):
            remaining = None if deadline is None else max(0, deadline - time.monotonic())
            locks[key] = _lock_file("root:" + key, remaining)
        runs_identity, history_identity = identities
        return _LeaseSet(roots, locks, (runs_identity, history_identity))
    except BaseException:
        _close_locks(locks.values())
        raise

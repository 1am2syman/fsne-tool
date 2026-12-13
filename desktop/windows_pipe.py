"""Windows named-pipe control transport and retained-handle force verification.

The pipe DACL is scoped to the current logon SID. Every peer is additionally
checked for both the expected user SID and logon SID; pipe names and records
are discovery hints, never authority. This module is imported only on Windows.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import struct
import threading
import time
from ctypes import wintypes
from pathlib import Path

from desktop.contracts import ContractError
from desktop.control import _MAX, _Server, _validate_request, _validate_response
from desktop.instance import _dacl_matches, _map_ntstatus

if os.name != "nt":
    raise ImportError("Windows named pipes are only available on Windows")

_k = ctypes.WinDLL("kernel32", use_last_error=True)
_a = ctypes.WinDLL("advapi32", use_last_error=True)
_n = ctypes.WinDLL("ntdll")


def _api(dll, name, restype, *args):
    function = getattr(dll, name)
    function.restype = restype
    function.argtypes = list(args)
    return function


_HANDLE = wintypes.HANDLE
_DWORD = wintypes.DWORD
_BOOL = wintypes.BOOL
_PTR = ctypes.c_void_p
_LPWSTR = wintypes.LPWSTR
_INVALID = _HANDLE(-1).value
_CreateFile = _api(_k, "CreateFileW", _HANDLE, wintypes.LPCWSTR, _DWORD, _DWORD, _PTR, _DWORD, _DWORD, _HANDLE)
_CloseHandle = _api(_k, "CloseHandle", _BOOL, _HANDLE)
_CreateNamedPipe = _api(_k, "CreateNamedPipeW", _HANDLE, wintypes.LPCWSTR, _DWORD, _DWORD, _DWORD, _DWORD, _DWORD, _DWORD, _PTR)
_ConnectNamedPipe = _api(_k, "ConnectNamedPipe", _BOOL, _HANDLE, _PTR)
_DisconnectNamedPipe = _api(_k, "DisconnectNamedPipe", _BOOL, _HANDLE)
_ReadFile = _api(_k, "ReadFile", _BOOL, _HANDLE, _PTR, _DWORD, ctypes.POINTER(_DWORD), _PTR)
_WriteFile = _api(_k, "WriteFile", _BOOL, _HANDLE, _PTR, _DWORD, ctypes.POINTER(_DWORD), _PTR)
_SetEndOfFile = _api(_k, "SetEndOfFile", _BOOL, _HANDLE)
_SetPipeMode = _api(_k, "SetNamedPipeHandleState", _BOOL, _HANDLE, ctypes.POINTER(_DWORD), _PTR, _PTR)
_ServerPid = _api(_k, "GetNamedPipeServerProcessId", _BOOL, _HANDLE, ctypes.POINTER(_DWORD))
_ClientPid = _api(_k, "GetNamedPipeClientProcessId", _BOOL, _HANDLE, ctypes.POINTER(_DWORD))
_OpenProcess = _api(_k, "OpenProcess", _HANDLE, _DWORD, _BOOL, _DWORD)
_OpenProcessToken = _api(_a, "OpenProcessToken", _BOOL, _HANDLE, _DWORD, ctypes.POINTER(_HANDLE))
_OpenThreadToken = _api(_a, "OpenThreadToken", _BOOL, _HANDLE, _DWORD, _BOOL, ctypes.POINTER(_HANDLE))
_GetTokenInformation = _api(_a, "GetTokenInformation", _BOOL, _HANDLE, _DWORD, _PTR, _DWORD, ctypes.POINTER(_DWORD))
_ConvertSid = _api(_a, "ConvertSidToStringSidW", _BOOL, _PTR, ctypes.POINTER(_LPWSTR))
_Impersonate = _api(_a, "ImpersonateNamedPipeClient", _BOOL, _HANDLE)
_Revert = _api(_a, "RevertToSelf", _BOOL)
_LocalFree = _api(_k, "LocalFree", _PTR, _PTR)
_GetCurrentProcess = _api(_k, "GetCurrentProcess", _HANDLE)
_GetCurrentThread = _api(_k, "GetCurrentThread", _HANDLE)
_ConvertDescriptor = _api(_a, "ConvertStringSecurityDescriptorToSecurityDescriptorW", _BOOL, wintypes.LPCWSTR, _DWORD, ctypes.POINTER(_PTR), _PTR)
_SetFileSecurity = _api(_a, "SetFileSecurityW", _BOOL, wintypes.LPCWSTR, _DWORD, _PTR)
_CreateDirectory = _api(_k, "CreateDirectoryW", _BOOL, wintypes.LPCWSTR, _PTR)
_GetSecurityInfo = _api(_a, "GetSecurityInfo", _DWORD, _HANDLE, _DWORD, _DWORD, ctypes.POINTER(_PTR), _PTR, _PTR, _PTR, ctypes.POINTER(_PTR))
_SetSecurityInfo = _api(_a, "SetSecurityInfo", _DWORD, _HANDLE, _DWORD, _DWORD, _PTR, _PTR, _PTR, _PTR)
_GetDescriptorDacl = _api(_a, "GetSecurityDescriptorDacl", _BOOL, _PTR, ctypes.POINTER(_BOOL), ctypes.POINTER(_PTR), ctypes.POINTER(_BOOL))
_DescriptorString = _api(_a, "ConvertSecurityDescriptorToStringSecurityDescriptorW", _BOOL, _PTR, _DWORD, _DWORD, ctypes.POINTER(_LPWSTR), _PTR)
_GetFileAttributes = _api(_k, "GetFileAttributesW", _DWORD, wintypes.LPCWSTR)
_GetFileInfo = _api(_k, "GetFileInformationByHandle", _BOOL, _HANDLE, _PTR)
_GetProcessTimes = _api(_k, "GetProcessTimes", _BOOL, _HANDLE, _PTR, _PTR, _PTR, _PTR)
_QueryImage = _api(_k, "QueryFullProcessImageNameW", _BOOL, _HANDLE, _DWORD, _LPWSTR, ctypes.POINTER(_DWORD))
_Terminate = _api(_k, "TerminateProcess", _BOOL, _HANDLE, _DWORD)
_Wait = _api(_k, "WaitForSingleObject", _DWORD, _HANDLE, _DWORD)


class _SidAttributes(ctypes.Structure):
    _fields_ = [("sid", _PTR), ("attributes", _DWORD)]


class _TokenGroups(ctypes.Structure):
    _fields_ = [("count", _DWORD), ("groups", _SidAttributes * 1)]


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("length", _DWORD), ("descriptor", _PTR), ("inherit", _BOOL)]


class _FileInformation(ctypes.Structure):
    _fields_ = [("attributes", _DWORD), ("creation", wintypes.FILETIME), ("access", wintypes.FILETIME),
                ("write", wintypes.FILETIME), ("volume", _DWORD), ("size_high", _DWORD),
                ("size_low", _DWORD), ("links", _DWORD), ("index_high", _DWORD), ("index_low", _DWORD)]


class _UnicodeString(ctypes.Structure):
    _fields_ = [("length", wintypes.USHORT), ("maximum_length", wintypes.USHORT), ("buffer", _PTR)]


class _ObjectAttributes(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.ULONG),
        ("root_directory", _HANDLE),
        ("object_name", ctypes.POINTER(_UnicodeString)),
        ("attributes", wintypes.ULONG),
        ("security_descriptor", _PTR),
        ("security_quality_of_service", _PTR),
    ]


class _IoStatusBlock(ctypes.Structure):
    _fields_ = [("status", _PTR), ("information", ctypes.c_size_t)]


_RtlDosPathNameToNtPathName = _api(
    _n, "RtlDosPathNameToNtPathName_U", ctypes.c_ubyte,
    wintypes.LPCWSTR, ctypes.POINTER(_UnicodeString), _PTR, _PTR,
)
_RtlFreeUnicodeString = _api(_n, "RtlFreeUnicodeString", None, ctypes.POINTER(_UnicodeString))
_RtlNtStatusToDosError = _api(_n, "RtlNtStatusToDosError", _DWORD, ctypes.c_long)
_NtOpenFile = _api(
    _n, "NtOpenFile", ctypes.c_long,
    ctypes.POINTER(_HANDLE), _DWORD, ctypes.POINTER(_ObjectAttributes),
    ctypes.POINTER(_IoStatusBlock), _DWORD, _DWORD,
)


def _error(action):
    return ctypes.WinError(ctypes.get_last_error(), action)


def _check(value, action):
    if not value:
        raise _error(action)
    return value


def _sid_string(sid) -> str:
    text = _LPWSTR()
    _check(_ConvertSid(sid, ctypes.byref(text)), "ConvertSidToStringSidW")
    try:
        if text.value is None:
            raise ValueError("ConvertSidToStringSidW returned no string")
        return text.value
    finally:
        _LocalFree(text)


def _token_data(token, kind):
    needed = _DWORD()
    _GetTokenInformation(token, kind, None, 0, ctypes.byref(needed))
    if not needed.value:
        raise _error("GetTokenInformation size")
    buf = ctypes.create_string_buffer(needed.value)
    _check(_GetTokenInformation(token, kind, buf, needed, ctypes.byref(needed)), "GetTokenInformation")
    return buf


def _token_identity(token):
    user_buffer = _token_data(token, 1)
    user = _sid_string(ctypes.cast(user_buffer, ctypes.POINTER(_SidAttributes)).contents.sid)
    group_buffer = _token_data(token, 2)
    groups = ctypes.cast(group_buffer, ctypes.POINTER(_TokenGroups)).contents
    offset = _TokenGroups.groups.offset
    entries = (_SidAttributes * groups.count).from_buffer(group_buffer, offset)
    logons = [_sid_string(item.sid) for item in entries if item.attributes & 0xC0000000 == 0xC0000000]
    if len(logons) != 1:
        raise ValueError("token does not contain exactly one logon SID")
    return user, logons[0]


def _process_identity(handle):
    token = _HANDLE()
    _check(_OpenProcessToken(handle, 0x0008, ctypes.byref(token)), "OpenProcessToken")
    try:
        return _token_identity(token)
    finally:
        _CloseHandle(token)


def _own_identity():
    return _process_identity(_GetCurrentProcess())


def _client_identity(pipe):
    _check(_Impersonate(pipe), "ImpersonateNamedPipeClient")
    try:
        token = _HANDLE()
        _check(_OpenThreadToken(_GetCurrentThread(), 0x0008, True, ctypes.byref(token)), "OpenThreadToken")
        try:
            return _token_identity(token)
        finally:
            _CloseHandle(token)
    finally:
        if not _Revert():
            os._exit(70)  # Do not continue execution under a client's token.


def _security(sid: str, *, directory: bool = False, owner: str | None = None):
    descriptor = _PTR()
    ace = f"A;OICI;FA;;;{sid}" if directory else f"A;;FA;;;{sid}"
    prefix = f"O:{owner}" if owner else ""
    _check(_ConvertDescriptor(f"{prefix}D:P({ace})", 1, ctypes.byref(descriptor), None), "security descriptor")
    return descriptor


def _pipe_name(config, identity):
    scope = hashlib.sha256((config.product_id + "|" + config.install_id + "|" + "|".join(identity)).encode()).hexdigest()
    return r"\\.\pipe\FSNE-" + scope


def _open_process(pid, *, terminate=False):
    handle = _OpenProcess(0x1000 | 0x00100000 | (0x0001 if terminate else 0), False, pid)
    if not handle:
        raise _error("OpenProcess")
    return handle


def _process_details(handle):
    created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
    _check(_GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)), "GetProcessTimes")
    size = _DWORD(32768)
    image = ctypes.create_unicode_buffer(size.value)
    _check(_QueryImage(handle, 0, image, ctypes.byref(size)), "QueryFullProcessImageNameW")
    return str((created.dwHighDateTime << 32) | created.dwLowDateTime), Path(image.value)


def _pipe_pid(pipe, server):
    result = _DWORD()
    _check((_ServerPid if server else _ClientPid)(pipe, ctypes.byref(result)), "named pipe peer PID")
    return result.value


def _verify_process(pid, identity, expected_created=None, expected_image=None, *, terminate=False):
    handle = _open_process(pid, terminate=terminate)
    try:
        if _process_identity(handle) != identity:
            raise ValueError("process user or logon does not match")
        created, image = _process_details(handle)
        if expected_created is not None and created != expected_created:
            raise ValueError("process creation identity mismatch")
        if expected_image is not None and os.path.normcase(str(image.resolve())) != os.path.normcase(str(expected_image.resolve())):
            raise ValueError("process image mismatch")
        return handle, created, image
    except BaseException:
        _CloseHandle(handle)
        raise


def _open_pipe(config, identity, deadline):
    while True:
        handle = _CreateFile(_pipe_name(config, identity), 0xC0000000, 0, None, 3, 0x00110000, None)
        if handle != _INVALID:
            mode = _DWORD(1)  # PIPE_NOWAIT, byte mode
            try:
                _check(_SetPipeMode(handle, ctypes.byref(mode), None, None), "SetNamedPipeHandleState")
                return handle
            except BaseException:
                _CloseHandle(handle)
                raise
        error = ctypes.get_last_error()
        if error != 231:
            raise ctypes.WinError(error, "opening named pipe")
        if time.monotonic() >= deadline:
            raise TimeoutError("named pipe busy")
        time.sleep(0.01)


def _transfer(pipe, data, length, deadline, writing, *, stop_event=None):
    result = bytearray()
    position = 0
    while position < length:
        if stop_event is not None and stop_event.is_set():
            raise EOFError("named pipe server closing")
        if time.monotonic() >= deadline:
            raise TimeoutError("named pipe deadline expired")
        count = _DWORD()
        size = min(length - position, 16384)
        buffer = ctypes.create_string_buffer(data[position:position + size], size) if writing else ctypes.create_string_buffer(size)
        ok = (_WriteFile if writing else _ReadFile)(pipe, buffer, size, ctypes.byref(count), None)
        if not ok:
            error = ctypes.get_last_error()
            if error in (233, 109):
                raise EOFError("named pipe closed")
            if error not in (231, 232, 234, 536):
                raise ctypes.WinError(error, "named pipe I/O")
        if count.value:
            if not writing:
                result.extend(buffer.raw[:count.value])
            position += count.value
        else:
            time.sleep(0.01)
    return bytes(result)


def _recv(pipe, deadline, *, stop_event=None):
    size = struct.unpack("!I", _transfer(pipe, b"", 4, deadline, False, stop_event=stop_event))[0]
    if not 0 < size <= _MAX:
        raise ValueError("invalid control frame length")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON field")
            result[key] = value
        return result
    try:
        result = json.loads(
            _transfer(pipe, b"", size, deadline, False, stop_event=stop_event).decode("utf-8"),
            object_pairs_hook=unique,
        )
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid control JSON") from exc
    if not isinstance(result, dict):
        raise ValueError("frame is not an object")
    return result


def _send(pipe, value, deadline):
    payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(payload) > _MAX:
        raise ValueError("control frame too large")
    payload = struct.pack("!I", len(payload)) + payload
    _transfer(pipe, payload, len(payload), deadline, True)


def _descriptor_text(descriptor) -> str:
    text = _LPWSTR()
    _check(_DescriptorString(descriptor, 1, 4, ctypes.byref(text), None), "descriptor string")
    try:
        if text.value is None:
            raise ValueError("ConvertSecurityDescriptorToStringSecurityDescriptorW returned no string")
        return text.value
    finally:
        _LocalFree(text)


def _inspect_runtime_handle(handle, user: str, *, directory: bool) -> str:
    info = _FileInformation()
    _check(_GetFileInfo(handle, ctypes.byref(info)), "runtime file information")
    if bool(info.attributes & 0x10) != directory or info.attributes & 0x400:
        raise ValueError("runtime object has an unsafe type or reparse point")
    owner, current = _PTR(), _PTR()
    result = _GetSecurityInfo(handle, 1, 5, ctypes.byref(owner), None, None, None, ctypes.byref(current))
    if result:
        raise ctypes.WinError(result, "runtime owner and DACL")
    try:
        if _sid_string(owner) != user:
            raise ValueError("runtime object is not owned by the current user")
        return _descriptor_text(current)
    finally:
        _LocalFree(current)


def _verify_runtime_handle(handle, expected: str, user: str, *, directory: bool) -> None:
    actual = _inspect_runtime_handle(handle, user, directory=directory)
    if not _dacl_matches(actual, expected):
        raise ValueError(f"runtime DACL verification failed: {actual}")


def _repair_runtime_handle(handle, descriptor, expected: str, user: str, *, directory: bool) -> None:
    actual = _inspect_runtime_handle(handle, user, directory=directory)
    if _dacl_matches(actual, expected):
        return
    present, defaulted, dacl = _BOOL(), _BOOL(), _PTR()
    _check(_GetDescriptorDacl(descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)), "runtime DACL")
    result = _SetSecurityInfo(handle, 1, 0x80000004, None, None, dacl, None)
    if result:
        raise ctypes.WinError(result, "protect runtime object")
    _verify_runtime_handle(handle, expected, user, directory=directory)


def _open_owner_security_handle(path: Path, *, directory: bool):
    """Open an owned object with ONLY READ_CONTROL|WRITE_DAC via NtOpenFile.

    CreateFileW implicitly adds FILE_READ_ATTRIBUTES and SYNCHRONIZE, which
    fails with ERROR_ACCESS_DENIED when a legacy foreign-logon DACL grants no
    rights to the owner beyond implicit READ_CONTROL|WRITE_DAC.
    """
    nt_name = _UnicodeString()
    if not _RtlDosPathNameToNtPathName(str(path), ctypes.byref(nt_name), None, None):
        raise ValueError(f"cannot convert runtime path to NT name: {path}")
    try:
        attrs = _ObjectAttributes(ctypes.sizeof(_ObjectAttributes), None, ctypes.pointer(nt_name), 0x40, None, None)
        io_status = _IoStatusBlock()
        handle = _HANDLE()
        # FILE_OPEN_REPARSE_POINT | FILE_OPEN_FOR_BACKUP_INTENT | (FILE_DIRECTORY_FILE or FILE_NON_DIRECTORY_FILE)
        # Deliberately omit FILE_SYNCHRONOUS_IO_NONALERT because SYNCHRONIZE is not requested.
        options = 0x00204000 | (0x00000001 if directory else 0x00000040)
        status = _NtOpenFile(ctypes.byref(handle), 0x00060000, ctypes.byref(attrs), ctypes.byref(io_status), 7, options)
        mapped = _map_ntstatus(status, _RtlNtStatusToDosError, "open legacy runtime object for DACL repair")
        if mapped is not None:
            raise mapped
        if not handle.value:
            raise OSError("NtOpenFile returned null handle")
        return handle.value
    finally:
        _RtlFreeUnicodeString(ctypes.byref(nt_name))


def _repair_runtime(directory: Path, dir_descriptor, file_descriptor) -> Path:
    if directory.name != "runtime":
        raise ValueError("runtime security repair requires the runtime directory")
    user = _own_identity()[0]
    dir_expected = _descriptor_text(dir_descriptor)
    file_expected = _descriptor_text(file_descriptor)
    directory.parent.mkdir(parents=True, exist_ok=True)
    attrs = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), dir_descriptor, False)
    created = bool(_CreateDirectory(str(directory), ctypes.byref(attrs)))
    if not created:
        error = ctypes.get_last_error()
        if error != 183:
            raise ctypes.WinError(error, "create private runtime directory")
    if created:
        # Newly created directory must already carry the protected DACL from CreateDirectoryW.
        handle = _CreateFile(str(directory), 0x00020080, 7, None, 3, 0x02200000, None)
        if handle == _INVALID:
            raise _error("open new runtime directory for verification")
        try:
            _verify_runtime_handle(handle, dir_expected, user, directory=True)
        finally:
            _CloseHandle(handle)
        return directory

    def repair_existing(path: Path, descriptor, expected: str, is_directory: bool) -> None:
        handle = _CreateFile(str(path), 0x00060080, 7, None, 3, 0x02200000, None)
        if handle != _INVALID:
            try:
                _repair_runtime_handle(handle, descriptor, expected, user, directory=is_directory)
            finally:
                _CloseHandle(handle)
            return
        error = ctypes.get_last_error()
        if error == 32 and not is_directory:
            return  # Do not delete or replace a lock file held by another live logon.
        if error != 5:
            raise ctypes.WinError(error, "open runtime object for validation")
        # A legacy logon-only DACL denies FILE_READ_ATTRIBUTES/SYNCHRONIZE
        # added by CreateFileW; the owner still holds implicit READ_CONTROL|WRITE_DAC.
        file_attrs = _GetFileAttributes(str(path))
        if file_attrs == 0xFFFFFFFF:
            raise _error("inspect legacy runtime object attributes")
        if bool(file_attrs & 0x10) != is_directory or file_attrs & 0x400:
            raise ValueError("runtime object has an unsafe type or reparse point")
        try:
            handle = _open_owner_security_handle(path, directory=is_directory)
        except OSError as exc:
            if getattr(exc, "winerror", exc.errno) == 32 and not is_directory:
                return
            raise
        try:
            owner, current = _PTR(), _PTR()
            result = _GetSecurityInfo(handle, 1, 5, ctypes.byref(owner), None, None, None, ctypes.byref(current))
            if result:
                raise ctypes.WinError(result, "legacy runtime owner")
            try:
                if _sid_string(owner) != user:
                    raise ValueError("runtime object is not owned by the current user")
            finally:
                _LocalFree(current)
            present, defaulted, dacl = _BOOL(), _BOOL(), _PTR()
            _check(_GetDescriptorDacl(descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)), "runtime DACL")
            result = _SetSecurityInfo(handle, 1, 0x80000004, None, None, dacl, None)
            if result:
                raise ctypes.WinError(result, "repair legacy runtime DACL")
        finally:
            _CloseHandle(handle)
        after_attrs = _GetFileAttributes(str(path))
        if after_attrs == 0xFFFFFFFF:
            raise _error("recheck repaired runtime object attributes")
        if bool(after_attrs & 0x10) != is_directory or after_attrs & 0x400:
            raise ValueError("runtime object has an unsafe type or reparse point")
        verify = _CreateFile(str(path), 0x00020080, 7, None, 3, 0x02200000, None)
        if verify == _INVALID:
            raise _error("reopen repaired runtime object for verification")
        try:
            _verify_runtime_handle(verify, expected, user, directory=is_directory)
        finally:
            _CloseHandle(verify)

    repair_existing(directory, dir_descriptor, dir_expected, True)
    for path in directory.iterdir():
        if path.parent != directory:
            raise ValueError("unexpected path outside runtime directory")
        repair_existing(path, file_descriptor, file_expected, False)
    return directory


def repair_runtime(directory: Path) -> None:
    """Migrate owned legacy runtime DACLs to the stable user before opening locks."""
    user = _own_identity()[0]
    dir_descriptor = _security(user, directory=True, owner=user)
    file_descriptor = _security(user, directory=False, owner=user)
    try:
        _repair_runtime(directory, dir_descriptor, file_descriptor)
    finally:
        _LocalFree(file_descriptor)
        _LocalFree(dir_descriptor)


def create_runtime_file(path: Path) -> None:
    """Create a private runtime file atomically with protected user DACL, or verify existing."""
    if path.parent.name != "runtime":
        raise ValueError("runtime file must live inside the runtime directory")
    user = _own_identity()[0]
    descriptor = _security(user, directory=False, owner=user)
    expected = _descriptor_text(descriptor)
    attrs = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
    try:
        handle = _CreateFile(str(path), 0x00020080, 7, ctypes.byref(attrs), 4, 0x00200080, None)
        if handle == _INVALID:
            raise _error("create private runtime file")
        try:
            _verify_runtime_handle(handle, expected, user, directory=False)
        finally:
            _CloseHandle(handle)
    finally:
        _LocalFree(descriptor)


def _write_runtime_file(path: Path, payload: bytes) -> None:
    """Atomically create/verify a runtime file and overwrite its contents via the verified handle."""
    if path.parent.name != "runtime":
        raise ValueError("runtime file must live inside the runtime directory")
    user = _own_identity()[0]
    descriptor = _security(user, directory=False, owner=user)
    expected = _descriptor_text(descriptor)
    attrs = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
    try:
        handle = _CreateFile(str(path), 0x40020080, 1, ctypes.byref(attrs), 4, 0x00200080, None)
        if handle == _INVALID:
            raise _error("open private runtime file for write")
        try:
            _verify_runtime_handle(handle, expected, user, directory=False)
            _check(_SetEndOfFile(handle), "truncate private runtime file")
            position = 0
            while position < len(payload):
                chunk = payload[position:]
                written = _DWORD()
                buf = ctypes.create_string_buffer(chunk, len(chunk))
                _check(_WriteFile(handle, buf, len(chunk), ctypes.byref(written), None), "write private runtime file")
                if not written.value:
                    raise OSError("short write to private runtime file")
                position += written.value
        finally:
            _CloseHandle(handle)
    finally:
        _LocalFree(descriptor)


def _record_lock_held(config) -> bool:
    path = config.state_dir / "runtime" / "instance.lock"
    handle = _CreateFile(str(path), 0xC0000000, 0, None, 3, 0x00200080, None)
    if handle != _INVALID:
        _CloseHandle(handle)
        return False
    return ctypes.get_last_error() in (32, 33)


def _lock_file(path: Path, *, create: bool = True, retries: int = 0):
    if create:
        try:
            create_runtime_file(path)
        except OSError as exc:
            if getattr(exc, "winerror", exc.errno) not in (32, 33):
                raise
    for attempt in range(retries + 1):
        handle = _CreateFile(str(path), 0xC0000000, 0, None, 3, 0x00200080, None)
        if handle != _INVALID:
            return handle
        error = ctypes.get_last_error()
        if error not in (32, 33) or attempt == retries:
            raise ctypes.WinError(error, "instance lock")
        time.sleep(0.02)
    raise OSError("instance lock retry exhausted")


class _WindowsServer:
    def __init__(self, config, lifecycle, instance):
        self.config, self.instance = config, instance
        self.identity = _own_identity()
        self.handler = _Server(config, lifecycle, instance)
        self._closed = threading.Event()
        self._lock = threading.Lock()
        self._workers = set()
        self._pipes = []
        self._thread = None
        self._descriptor = None
        self._record_lock = None

    def _new_pipe(self, first=False):
        attrs = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), self._descriptor, False)
        handle = _CreateNamedPipe(_pipe_name(self.config, self.identity), 3 | (0x80000 if first else 0),
                                  1 | 8, 32, 65540, 65540, 0, ctypes.byref(attrs))
        if handle == _INVALID:
            raise _error("CreateNamedPipeW")
        return handle

    def _replacement_pipe(self):
        for attempt in range(4):
            try:
                return self._new_pipe()
            except OSError as exc:
                if getattr(exc, "winerror", exc.errno) not in (8, 14, 231, 1450) or attempt == 3:
                    raise
                self._closed.wait(0.05 * (attempt + 1))
        raise RuntimeError("replacement retry exhausted")

    def start(self):
        try:
            if self.instance.pid != os.getpid():
                raise ValueError("instance PID is not current process")
            created, image = _process_details(_GetCurrentProcess())
            if created != self.instance.process_created:
                raise ValueError("instance creation identity mismatch")
            if os.path.normcase(str(image.resolve())) != os.path.normcase(str(self.config.python.resolve())):
                raise ValueError("backend executable mismatch")
            self._descriptor = _security(self.identity[1], directory=False)
            directory = self.config.state_dir / "runtime"
            repair_runtime(directory)
            try:
                self._record_lock = _lock_file(directory / "instance.lock", retries=4)
            except OSError as exc:
                if getattr(exc, "winerror", exc.errno) in (32, 33):
                    raise ContractError(
                        "foreign_instance",
                        "Instance record is already held; FSNE may already be running in this or another Windows session",
                    ) from exc
                raise
            record = {"pid": self.instance.pid, "process_created": created, "executable": str(image),
                      "install_id": self.config.install_id, "nonce": self.instance.nonce}
            _write_runtime_file(directory / "instance.json", json.dumps(record).encode("utf-8"))
            self._pipes.append(self._new_pipe(first=True))
            for _ in range(7):
                self._pipes.append(self._new_pipe())
            self._thread = threading.Thread(target=self._run, name="fsne-named-pipe", daemon=True)
            self._thread.start()
        except ContractError:
            self.close()
            raise
        except (OSError, ValueError) as exc:
            self.close()
            raise ContractError("startup_failed", f"Cannot start private control: {exc}") from exc

    def set_endpoint(self, endpoint):
        self.handler.set_endpoint(endpoint)

    def set_progress(self, progress):
        self.handler.set_progress(progress)

    def _run(self):
        failures = 0
        while not self._closed.is_set():
            for index, pipe in enumerate(self._pipes):
                connected = _ConnectNamedPipe(pipe, None)
                if connected:
                    continue  # PIPE_NOWAIT can mean newly listening, not connected.
                error = ctypes.get_last_error()
                if error in (536, 231):
                    continue
                if error == 232:
                    _DisconnectNamedPipe(pipe)
                    continue
                if error != 535:
                    failures += 1
                    if error in (8, 14, 1450) and failures <= 3:
                        self._closed.wait(0.05 * failures)
                        continue
                    self.handler._listener_failed(OSError(error, "ConnectNamedPipe failed"))
                    self._closed.set()
                    break
                failures = 0
                try:
                    self._pipes[index] = self._replacement_pipe()
                except OSError as exc:
                    _DisconnectNamedPipe(pipe)
                    _CloseHandle(pipe)
                    self._pipes[index] = None
                    self.handler._listener_failed(exc)
                    self._closed.set()
                    break
                with self._lock:
                    if len(self._workers) >= 16:
                        _DisconnectNamedPipe(pipe)
                        _CloseHandle(pipe)
                        continue
                    worker = threading.Thread(target=self._handle, args=(pipe,), daemon=True)
                    self._workers.add(worker)
                    worker.start()
            self._closed.wait(0.01)
        for pipe in self._pipes:
            if pipe is not None:
                _CloseHandle(pipe)
        self._pipes.clear()

    def _handle(self, pipe):
        try:
            deadline = time.monotonic() + 5
            request = _recv(pipe, deadline, stop_event=self._closed)
            if _client_identity(pipe) != self.identity:
                return
            pid = _pipe_pid(pipe, False)
            handle, _, _ = _verify_process(pid, self.identity)
            _CloseHandle(handle)
            _send(pipe, self.handler._response(request), deadline)
            # DisconnectNamedPipe discards unread output. Wait for the client to
            # close after reading, bounded by the same overall deadline.
            _transfer(pipe, b"", 1, deadline, False)
        except (OSError, ValueError, EOFError, TimeoutError, ContractError):
            pass
        finally:
            _DisconnectNamedPipe(pipe)
            _CloseHandle(pipe)
            with self._lock:
                self._workers.discard(threading.current_thread())

    def close(self):
        self._closed.set()
        if self._thread is not None:
            self._thread.join(6)
            self._thread = None
        for pipe in self._pipes:
            if pipe is not None:
                _CloseHandle(pipe)
        self._pipes.clear()
        with self._lock:
            workers = tuple(self._workers)
        for worker in workers:
            worker.join(6)
        if self._record_lock is not None:
            _CloseHandle(self._record_lock)
            self._record_lock = None
        if self._descriptor is not None:
            _LocalFree(self._descriptor)
            self._descriptor = None


class _WindowsClient:
    def __init__(self, config):
        self.config = config

    def request(self, request, *, timeout):
        _validate_request(request)
        deadline = time.monotonic() + max(timeout, 0)
        pipe = None
        process = None
        try:
            identity = _own_identity()
            try:
                pipe = _open_pipe(self.config, identity, deadline)
            except OSError as exc:
                error = getattr(exc, "winerror", exc.errno)
                if error == 5:
                    raise ContractError("foreign_instance", f"Control pipe access denied: {exc}") from exc
                if error == 2 and _record_lock_held(self.config):
                    raise ContractError(
                        "foreign_instance",
                        "Control pipe is unavailable while the instance lock is held; FSNE may be running in another Windows session",
                    ) from exc
                raise
            pid = _pipe_pid(pipe, True)
            try:
                process, created, image = _verify_process(pid, identity, expected_image=self.config.python)
            except ValueError as exc:
                raise ContractError("foreign_instance", f"Control server identity mismatch: {exc}") from exc
            _send(pipe, request, deadline)
            response = _recv(pipe, deadline)
            _validate_response(response, self.config)
            if (response["request_id"] != request["request_id"] or response["product_id"] != self.config.product_id
                    or response["install_id"] != self.config.install_id or response["pid"] != pid
                    or response["process_created"] != created or _pipe_pid(pipe, True) != pid):
                raise ContractError("foreign_instance", "Control response process identity mismatch")
            nonce = response["instance_nonce"]
            if not isinstance(nonce, str) or not nonce or (request["instance_nonce"] and request["instance_nonce"] != nonce):
                raise ContractError("stale_instance", "Instance nonce mismatch")
            return response
        except TimeoutError as exc:
            raise ContractError("timeout", "Control request timed out") from exc
        except (OSError, ValueError, EOFError) as exc:
            raise ContractError("stale_instance", f"Control request failed: {exc}") from exc
        finally:
            if process is not None:
                _CloseHandle(process)
            if pipe is not None:
                _CloseHandle(pipe)


def _locked_record(config):
    directory = config.state_dir / "runtime"
    try:
        handle = _lock_file(directory / "instance.lock", create=False)
    except OSError as exc:
        error = getattr(exc, "winerror", exc.errno)
        if error in (2, 3):
            return None
        if error != 32:
            raise
    else:
        _CloseHandle(handle)
        return None
    try:
        data = json.loads((directory / "instance.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("cannot read instance record") from exc
    if not isinstance(data, dict) or set(data) != {"pid", "process_created", "executable", "install_id", "nonce"}:
        raise ValueError("invalid instance record")
    if (type(data["pid"]) is not int or data["pid"] <= 0 or data["install_id"] != config.install_id
            or not isinstance(data["nonce"], str) or not data["nonce"]
            or not isinstance(data["process_created"], str) or not data["process_created"]
            or not isinstance(data["executable"], str) or not data["executable"]):
        raise ValueError("invalid instance identity")
    return data


def _verify_record(config, identity, expected=None, pipe=None):
    data = _locked_record(config)
    if data is None:
        try:
            pipe = _open_pipe(config, identity, time.monotonic() + 1)
        except OSError as exc:
            if getattr(exc, "winerror", exc.errno) == 2:
                return None
            raise
        else:
            _CloseHandle(pipe)
            raise ValueError("control pipe exists without a locked instance record")
    if expected is not None and data != expected:
        raise ValueError("instance record changed")
    if pipe is None:
        raise ValueError("a retained pipe handle is required")
    if _pipe_pid(pipe, True) != data["pid"]:
        raise ValueError("kernel pipe PID differs from record")
    return data


class _WindowsForceTarget:
    def __init__(self, config, identity, data, handle, image, pipe):
        self._config, self._identity, self._data, self._handle = config, identity, data, handle
        self._pipe = pipe
        self.pid, self.process_created, self.executable = data["pid"], data["process_created"], image

    def terminate(self):
        try:
            if self._handle is None or self._pipe is None or _verify_record(self._config, self._identity, self._data, self._pipe) is None:
                raise ValueError("instance no longer holds its lock")
            if _process_identity(self._handle) != self._identity:
                raise ValueError("process token changed")
            created, image = _process_details(self._handle)
            if created != self.process_created or os.path.normcase(str(image.resolve())) != os.path.normcase(str(self.executable.resolve())):
                raise ValueError("retained process identity changed")
            _check(_Terminate(self._handle, 1), "TerminateProcess")
        except (OSError, ValueError) as exc:
            raise ContractError("force_refused", f"Force target verification failed: {exc}") from exc

    def wait(self, timeout):
        if self._handle is None:
            raise ContractError("force_refused", "Force target is closed")
        result = _Wait(self._handle, 0xFFFFFFFF if timeout is None else min(0xFFFFFFFE, max(0, int(timeout * 1000))))
        if result == 0:
            return True
        if result == 258:
            return False
        raise ContractError("force_refused", f"Process wait failed: {ctypes.get_last_error()}")

    def close(self):
        if self._handle is not None:
            _CloseHandle(self._handle)
            self._handle = None
        if self._pipe is not None:
            _CloseHandle(self._pipe)
            self._pipe = None


def connect(config):
    return _WindowsClient(config)


def serve(config, lifecycle, instance):
    try:
        return _WindowsServer(config, lifecycle, instance)
    except (OSError, ValueError) as exc:
        raise ContractError("startup_failed", f"Cannot establish current logon identity: {exc}") from exc


def locate_force_target(config):
    handle = None
    pipe = None
    try:
        identity = _own_identity()
        data = _locked_record(config)
        if data is None:
            _verify_record(config, identity)
            return None
        try:
            pipe = _open_pipe(config, identity, time.monotonic() + 1)
        except OSError as exc:
            if getattr(exc, "winerror", exc.errno) in (2, 5):
                raise ContractError(
                    "force_refused",
                    "Cannot authenticate force target: live instance lock is held, but no matching pipe exists in the current Windows logon session (FSNE may be running in another Windows session)",
                ) from exc
            raise
        _verify_record(config, identity, data, pipe)
        handle, _, image = _verify_process(data["pid"], identity, data["process_created"], config.python, terminate=True)
        if os.path.normcase(str(image.resolve())) != os.path.normcase(str(Path(data["executable"]).resolve())):
            raise ValueError("record image mismatch")
        if _verify_record(config, identity, data, pipe) is None:
            raise ValueError("instance disappeared")
        target = _WindowsForceTarget(config, identity, data, handle, image, pipe)
        handle = None
        pipe = None
        return target
    except (OSError, ValueError, TimeoutError) as exc:
        raise ContractError("force_refused", f"Cannot authenticate force target: {exc}") from exc
    finally:
        if handle is not None:
            _CloseHandle(handle)
        if pipe is not None:
            _CloseHandle(pipe)

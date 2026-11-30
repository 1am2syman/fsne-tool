"""Windows dialogs and read-only observation of Edge app-window identity."""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from desktop.contracts import ContractError


def message(text: str, *, question: bool = False, title: str = "FSNE") -> bool:
    if os.name != "nt":
        if question:
            return False
        print(f"{title}: {text}", file=sys.stderr)
        return True
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user.MessageBoxW.restype = ctypes.c_int
    result = user.MessageBoxW(None, text, title, (0x24 if question else 0x40) | 0x10000)
    return result == 6 if question else result != 0


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    created: str
    executable: Path


class _Guid(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    @classmethod
    def parse(cls, value: str):
        return cls((ctypes.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le))


class _PropertyKey(ctypes.Structure):
    _pack_ = 4
    _fields_ = [("fmtid", _Guid), ("pid", wintypes.DWORD)]


class _Variant(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3),
                ("value", ctypes.c_void_p), ("padding", ctypes.c_void_p)]


def _libraries():
    if os.name != "nt":
        raise ContractError("browser_unavailable", "FSNE desktop mode requires Windows and Microsoft Edge.")
    return (ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True),
            ctypes.WinDLL("shell32", use_last_error=True), ctypes.WinDLL("ole32", use_last_error=True))


def visible_windows() -> set[int]:
    if sys.platform != "win32":
        raise RuntimeError("Windows window enumeration is unavailable")
    user, _, _, _ = _libraries()
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    result: set[int] = set()
    @callback_type
    def collect(hwnd, _):
        if user.IsWindowVisible(hwnd):
            result.add(int(hwnd))
        return True
    if not user.EnumWindows(collect, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return result


def edge_windows(edge: Path) -> list[Window]:
    """Read visible Edge class, image, PID and creation identity; never titles."""
    if sys.platform != "win32":
        raise RuntimeError("Windows window enumeration is unavailable")
    user, kernel, _, _ = _libraries()
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    result = []
    for hwnd in visible_windows():
        name = ctypes.create_unicode_buffer(256)
        if not user.IsWindowVisible(hwnd) or not user.GetClassNameW(hwnd, name, len(name)) or name.value != "Chrome_WidgetWin_1":
            continue
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = kernel.OpenProcess(0x1000, False, pid.value)
        if not handle:
            continue
        try:
            image, length = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
            created, exited, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
            if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(length)):
                continue
            if os.path.normcase(os.path.realpath(image.value)) != os.path.normcase(os.path.realpath(edge)):
                continue
            if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel_time), ctypes.byref(user_time)):
                continue
            creation = (created.dwHighDateTime << 32) | created.dwLowDateTime
            result.append(Window(hwnd, pid.value, str(creation), Path(image.value)))
        finally:
            kernel.CloseHandle(handle)
    return result


def close_window(window: Window) -> None:
    """Close only the retained HWND after checking its process creation identity."""
    if sys.platform != "win32":
        return
    if window not in edge_windows(window.executable):
        return
    user, _, _, _ = _libraries()
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.PostMessageW.restype = wintypes.BOOL
    if not user.PostMessageW(window.hwnd, 0x0010, 0, 0):
        raise ctypes.WinError(ctypes.get_last_error())


def app_id(window: Window, edge: Path) -> str:
    """Read the observed AUMID after revalidating its window/process identity."""
    if sys.platform != "win32":
        raise RuntimeError("Windows shell properties are unavailable")
    if window not in edge_windows(edge):
        return ""
    _, _, shell, ole = _libraries()
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole.CoInitializeEx.restype = ctypes.c_long
    initialized = ole.CoInitializeEx(None, 2)
    if initialized < 0 and initialized != -2147417850:  # RPC_E_CHANGED_MODE
        return ""
    iid = _Guid.parse("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99")
    key = _PropertyKey(_Guid.parse("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3"), 5)
    store = ctypes.c_void_p()
    shell.SHGetPropertyStoreForWindow.argtypes = [wintypes.HWND, ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p)]
    shell.SHGetPropertyStoreForWindow.restype = ctypes.c_long
    try:
        if shell.SHGetPropertyStoreForWindow(window.hwnd, ctypes.byref(iid), ctypes.byref(store)) < 0 or not store.value:
            return ""
        vtable = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        get_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_PropertyKey), ctypes.POINTER(_Variant))(vtable[5])
        release = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtable[2])
        value = _Variant()
        ole.PropVariantClear.argtypes = [ctypes.POINTER(_Variant)]
        try:
            if get_value(store, ctypes.byref(key), ctypes.byref(value)) < 0:
                return ""
            return ctypes.wstring_at(value.value) if value.vt == 31 and value.value else ""
        finally:
            ole.PropVariantClear(ctypes.byref(value))
            release(store)
    finally:
        if initialized >= 0:
            ole.CoUninitialize()

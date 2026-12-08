"""Windows dialogs, named boot/ready events, and verified native-shell window control."""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from desktop.contracts import ContractError

SHELL_WINDOW_CLASS_PREFIX = "FSNEWebViewMainWnd"
_WAIT_OBJECT_0 = 0x00000000
_WAIT_TIMEOUT = 0x00000102
_WM_CLOSE = 0x0010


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


def _libraries():
    if os.name != "nt":
        raise ContractError("browser_unavailable", "FSNE desktop mode requires Windows.")
    return (
        ctypes.WinDLL("user32", use_last_error=True),
        ctypes.WinDLL("kernel32", use_last_error=True),
    )


def shell_window_class(install_id: str) -> str:
    """Unique Win32 window class registered by FSNE.exe for one checkout install_id."""
    return f"{SHELL_WINDOW_CLASS_PREFIX}_{install_id[:16]}"


def shell_exit_message_name(install_id: str) -> str:
    """Registered Win32 window message instructing FSNE.exe to exit cleanly (not hide to tray)."""
    return f"FSNE_SHELL_EXIT_{install_id}"


def boot_event_name(install_id: str) -> str:
    """Manual-reset Win32 named event signaled once the HTTP listener is accepting."""
    return f"Local\\FSNE-boot-{install_id}"


def ready_event_name(install_id: str) -> str:
    """Manual-reset Win32 named event signaled once the backend reaches ready state."""
    return f"Local\\FSNE-ready-{install_id}"


class NamedEvent:
    """Thin wrapper around a Windows manual-reset named Event handle."""

    def __init__(self, handle: int, name: str) -> None:
        self._handle: int | None = handle
        self.name = name

    def signal(self) -> bool:
        if self._handle is None or sys.platform != "win32":
            return False
        _, kernel = _libraries()
        kernel.SetEvent.argtypes = [wintypes.HANDLE]
        kernel.SetEvent.restype = wintypes.BOOL
        return bool(kernel.SetEvent(self._handle))

    def reset(self) -> bool:
        if self._handle is None or sys.platform != "win32":
            return False
        _, kernel = _libraries()
        kernel.ResetEvent.argtypes = [wintypes.HANDLE]
        kernel.ResetEvent.restype = wintypes.BOOL
        return bool(kernel.ResetEvent(self._handle))

    def wait(self, timeout: float, *, process_handle: int | None = None) -> str:
        """Wait for the event (or optional process exit). Returns signaled/process_exited/timeout/error."""
        if self._handle is None or sys.platform != "win32":
            return "error"
        _, kernel = _libraries()
        ms = max(0, int(timeout * 1000))
        if process_handle:
            handles = (wintypes.HANDLE * 2)(self._handle, process_handle)
            kernel.WaitForMultipleObjects.argtypes = [
                wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL, wintypes.DWORD,
            ]
            kernel.WaitForMultipleObjects.restype = wintypes.DWORD
            result = kernel.WaitForMultipleObjects(2, handles, False, ms)
            if result == _WAIT_OBJECT_0:
                return "signaled"
            if result == _WAIT_OBJECT_0 + 1:
                return "process_exited"
            if result == _WAIT_TIMEOUT:
                return "timeout"
            return "error"
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        result = kernel.WaitForSingleObject(self._handle, ms)
        if result == _WAIT_OBJECT_0:
            return "signaled"
        if result == _WAIT_TIMEOUT:
            return "timeout"
        return "error"

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle is None or sys.platform != "win32":
            return
        _, kernel = _libraries()
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle(handle)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def open_named_event(name: str) -> NamedEvent | None:
    """Create or open a Windows manual-reset named Event; None on non-Windows or failure."""
    if sys.platform != "win32":
        return None
    try:
        _, kernel = _libraries()
        kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateEventW.restype = wintypes.HANDLE
        handle = kernel.CreateEventW(None, True, False, name)
        return NamedEvent(int(handle), name) if handle else None
    except OSError:
        return None


def shell_window(hwnd: int, executable: Path, *, class_name: str | None = None) -> Window | None:
    """Verify one FSNE WebView2 shell HWND by class, image path, PID, and creation FILETIME."""
    if sys.platform != "win32":
        return None
    user, kernel = _libraries()
    user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    name = ctypes.create_unicode_buffer(256)
    if not user.GetClassNameW(hwnd, name, len(name)):
        return None
    if class_name is not None:
        if name.value != class_name:
            return None
    elif not name.value.startswith(SHELL_WINDOW_CLASS_PREFIX):
        return None

    pid = wintypes.DWORD()
    user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        image, length = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        created, exited, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(length)):
            return None
        if os.path.normcase(os.path.realpath(image.value)) != os.path.normcase(os.path.realpath(executable)):
            return None
        if not kernel.GetProcessTimes(
            handle, ctypes.byref(created), ctypes.byref(exited),
            ctypes.byref(kernel_time), ctypes.byref(user_time),
        ):
            return None
        creation = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return Window(hwnd, pid.value, str(creation), Path(image.value))
    finally:
        kernel.CloseHandle(handle)


def matches_shell_window(
    window: Window,
    executable: Path,
    *,
    include_hidden: bool = False,
    class_name: str | None = None,
) -> bool:
    """O(1) revalidation of a retained FSNE shell HWND's class, image, PID, and creation time."""
    if sys.platform != "win32":
        return False
    if not include_hidden:
        user, _ = _libraries()
        user.IsWindowVisible.argtypes = [wintypes.HWND]
        if not user.IsWindowVisible(window.hwnd):
            return False
    return shell_window(window.hwnd, executable, class_name=class_name) == window


def close_shell_window(
    window: Window,
    *,
    exit_message_name: str | None = None,
    class_name: str | None = None,
    include_hidden: bool = True,
) -> None:
    """Signal a verified FSNE shell window to exit cleanly (even when hidden to tray)."""
    if sys.platform != "win32":
        return
    if not matches_shell_window(
        window,
        window.executable,
        include_hidden=include_hidden,
        class_name=class_name,
    ):
        return
    user, _ = _libraries()
    msg = _WM_CLOSE
    if exit_message_name:
        user.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user.RegisterWindowMessageW.restype = wintypes.UINT
        registered = int(user.RegisterWindowMessageW(exit_message_name))
        if registered:
            msg = registered
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.PostMessageW.restype = wintypes.BOOL
    if not user.PostMessageW(window.hwnd, msg, 0, 0):
        raise ctypes.WinError(ctypes.get_last_error())

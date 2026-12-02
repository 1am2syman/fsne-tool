"""Windows dialogs and read-only observation of Edge app-window identity."""
from __future__ import annotations

import ctypes
import os
import sys
import threading
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Self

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
        from uuid import UUID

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


def visible_windows(*, include_hidden: bool = False) -> set[int]:
    if sys.platform != "win32":
        raise RuntimeError("Windows window enumeration is unavailable")
    user, _, _, _ = _libraries()
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    result: set[int] = set()
    @callback_type
    def collect(hwnd, _):
        if include_hidden or user.IsWindowVisible(hwnd):
            result.add(int(hwnd))
        return True
    if not user.EnumWindows(collect, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return result


def edge_windows(edge: Path, *, include_hidden: bool = False, exclude: frozenset[int] | set[int] = frozenset()) -> list[Window]:
    """Read Edge class, image, PID and creation identity; never titles. Visible windows only unless include_hidden."""
    if sys.platform != "win32":
        raise RuntimeError("Windows window enumeration is unavailable")
    user, _, _, _ = _libraries()
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    result = []
    for hwnd in visible_windows(include_hidden=include_hidden):
        if hwnd in exclude or (not include_hidden and not user.IsWindowVisible(hwnd)):
            continue
        window = _edge_window(hwnd, edge)
        if window is not None:
            result.append(window)
    return result


def _edge_window(hwnd: int, edge: Path) -> Window | None:
    """Identity of one Chrome_WidgetWin_1 HWND owned by ``edge``; None for any other window."""
    if sys.platform != "win32":
        return None
    user, kernel, _, _ = _libraries()
    user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    name = ctypes.create_unicode_buffer(256)
    if not user.GetClassNameW(hwnd, name, len(name)) or name.value != "Chrome_WidgetWin_1":
        return None
    pid = wintypes.DWORD()
    user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return None
    try:
        image, length = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        created, exited, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(length)):
            return None
        if os.path.normcase(os.path.realpath(image.value)) != os.path.normcase(os.path.realpath(edge)):
            return None
        if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel_time), ctypes.byref(user_time)):
            return None
        creation = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return Window(hwnd, pid.value, str(creation), Path(image.value))
    finally:
        kernel.CloseHandle(handle)


_GWL_STYLE = -16
_GWL_EXSTYLE = -20
_WS_CAPTION = 0x00C00000
_WS_EX_LAYERED = 0x00080000
_LWA_ALPHA = 0x2
_DWMWA_TRANSITIONS_FORCEDISABLED = 3
_EVENT_OBJECT_CREATE = 0x8000
_EVENT_OBJECT_SHOW = 0x8002
_WINEVENT_SKIPOWNPROCESS = 0x2  # Out of context (0) too: delivered to the hooking thread's queue, no DLL.
_QS_ALLINPUT = 0x04FF
_GA_ROOT = 2
_SW_MAXIMIZE = 3
_GW_OWNER = 4


def _window_api():
    if sys.platform != "win32":
        raise RuntimeError("Windows window styles are unavailable")
    user, _, _, _ = _libraries()
    user.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
    user.SetLayeredWindowAttributes.restype = wintypes.BOOL
    user.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
    user.GetAncestor.restype = wintypes.HWND
    user.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
    user.GetWindow.restype = wintypes.HWND
    return user


def _disable_transitions(window: Window, disabled: bool) -> None:
    """Switch Windows' show/hide animation for one HWND; the animation draws the blank pre-paint window."""
    if sys.platform != "win32":
        return
    dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
    dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    dwm.DwmSetWindowAttribute.restype = ctypes.c_long
    value = wintypes.BOOL(disabled)
    dwm.DwmSetWindowAttribute(window.hwnd, _DWMWA_TRANSITIONS_FORCEDISABLED, ctypes.byref(value), ctypes.sizeof(value))


def _conceal(window: Window) -> bool:
    """Make a just-identified Edge HWND fully transparent; True if changed.

    A transparent window keeps rendering (a minimized, hidden or off-screen one
    does not), so the page can paint before anything is visible. Windows' own
    show animation would still draw the blank window, so it is switched off.
    """
    user = _window_api()
    style = user.GetWindowLongPtrW(window.hwnd, _GWL_EXSTYLE)
    if style & _WS_EX_LAYERED:
        return False
    _disable_transitions(window, True)
    user.SetWindowLongPtrW(window.hwnd, _GWL_EXSTYLE, style | _WS_EX_LAYERED)
    return bool(user.SetLayeredWindowAttributes(window.hwnd, 0, 0, _LWA_ALPHA))


@contextmanager
def window_open_lock(timeout: float = 10.0):
    """Serialize concealed Edge window launches across concurrent launchers.

    Two launchers opening windows moments apart would otherwise race on Edge's
    creation events and could catch each other's window (breaking the 1-to-1
    mapping between a window and its paint token). Fails open if the mutex is
    unavailable or times out so launching never deadlocks.
    """
    if sys.platform != "win32":
        yield
        return
    _, kernel, _, _ = _libraries()
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.ReleaseMutex.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateMutexW(None, False, "Local\\fsne-open-window")
    if not handle:
        yield
        return
    acquired = False
    try:
        result = kernel.WaitForSingleObject(handle, max(0, int(timeout * 1000)))
        acquired = result in (0, 0x80)  # WAIT_OBJECT_0 or WAIT_ABANDONED
        yield
    finally:
        if acquired:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


class AppWindowCatcher:
    """Conceals the next Edge app window the moment Windows reports it, before Edge shows it.

    Edge creates an app window hidden and shows it 50-150 ms later. Polling the
    window list can lose that race, so a WinEvent hook (out of context, on a
    private thread that pumps messages) handles EVENT_OBJECT_CREATE, with
    EVENT_OBJECT_SHOW as a late backstop. Only the first new top-level, unowned,
    captioned Chrome_WidgetWin_1 window of ``edge`` (not in ``exclude`` and not
    already layered) is concealed; Edge's hidden helper windows have no caption
    or another class. ``start`` must return True before Edge is launched.
    Usage: ``start()``, launch, ``wait()``, ``stop()``.
    """

    def __init__(self, edge: Path, *, exclude: frozenset[int] | set[int] = frozenset()) -> None:
        self.edge = edge
        self._exclude = frozenset(exclude)
        self.window: Window | None = None
        self._installed = threading.Event()
        self._caught = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ok = False

    def start(self, timeout: float = 2.0) -> bool:
        """Install the hook; False when it is unavailable (the window then shows normally)."""
        if sys.platform != "win32":
            return False
        self._thread = threading.Thread(target=self._run, name="fsne-catch-window", daemon=True)
        self._thread.start()
        return self._installed.wait(timeout) and self._ok

    def wait(self, timeout: float) -> Window | None:
        """The concealed window, or None if none appeared in time."""
        self._caught.wait(timeout)
        return self.window

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(5)

    def _on_event(self, event: int, hwnd: int, object_id: int, child_id: int) -> None:
        if self._caught.is_set() or object_id != 0 or child_id != 0 or not hwnd or hwnd in self._exclude:
            return
        if event not in (_EVENT_OBJECT_CREATE, _EVENT_OBJECT_SHOW):
            return
        user = _window_api()
        if user.GetAncestor(hwnd, _GA_ROOT) != hwnd or user.GetWindow(hwnd, _GW_OWNER):
            return
        if user.GetWindowLongPtrW(hwnd, _GWL_STYLE) & _WS_CAPTION != _WS_CAPTION:
            return
        window = _edge_window(hwnd, self.edge)
        if window is None or not _conceal(window):
            return
        self.window = window
        self._caught.set()

    def _run(self) -> None:
        if sys.platform != "win32":
            return
        user = _window_api()
        procedure = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                       wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
        user.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, procedure,
                                         wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
        user.SetWinEventHook.restype = wintypes.HANDLE
        user.UnhookWinEvent.argtypes = [wintypes.HANDLE]
        user.MsgWaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD, wintypes.DWORD]
        user.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        user.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]

        def on_event(_hook, event, hwnd, object_id, child_id, _thread, _time):
            try:
                self._on_event(event, hwnd or 0, object_id, child_id)
            except OSError:
                return  # The window vanished or is inaccessible; it is not ours to conceal.

        callback = procedure(on_event)  # Kept referenced until unhooked.
        hook = user.SetWinEventHook(_EVENT_OBJECT_CREATE, _EVENT_OBJECT_SHOW, None, callback, 0, 0, _WINEVENT_SKIPOWNPROCESS)
        self._ok = bool(hook)
        self._installed.set()
        if not hook:
            return
        try:
            message = wintypes.MSG()
            while not self._stop.is_set() and not self._caught.is_set():
                user.MsgWaitForMultipleObjects(0, None, False, 20, _QS_ALLINPUT)
                while user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                    user.DispatchMessageW(ctypes.byref(message))
        finally:
            user.UnhookWinEvent(hook)


_WAIT_OBJECT_0 = 0x00000000
_WAIT_TIMEOUT = 0x00000102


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
        _, kernel, _, _ = _libraries()
        kernel.SetEvent.argtypes = [wintypes.HANDLE]
        kernel.SetEvent.restype = wintypes.BOOL
        return bool(kernel.SetEvent(self._handle))

    def reset(self) -> bool:
        if self._handle is None or sys.platform != "win32":
            return False
        _, kernel, _, _ = _libraries()
        kernel.ResetEvent.argtypes = [wintypes.HANDLE]
        kernel.ResetEvent.restype = wintypes.BOOL
        return bool(kernel.ResetEvent(self._handle))

    def wait(self, timeout: float, *, process_handle: int | None = None) -> str:
        """Wait for the event (or optional process exit). Returns signaled/process_exited/timeout/error."""
        if self._handle is None or sys.platform != "win32":
            return "error"
        _, kernel, _, _ = _libraries()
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
        _, kernel, _, _ = _libraries()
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
        _, kernel, _, _ = _libraries()
        kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateEventW.restype = wintypes.HANDLE
        handle = kernel.CreateEventW(None, True, False, name)
        return NamedEvent(int(handle), name) if handle else None
    except OSError:
        return None


def _matches_edge_window(window: Window, edge: Path, *, include_hidden: bool = False) -> bool:
    """O(1) revalidation of a single HWND's class, image, PID and creation time."""
    if sys.platform != "win32":
        return False
    if not include_hidden:
        user, _, _, _ = _libraries()
        user.IsWindowVisible.argtypes = [wintypes.HWND]
        if not user.IsWindowVisible(window.hwnd):
            return False
    return _edge_window(window.hwnd, edge) == window


def unconceal_window(window: Window) -> bool:
    """Make a window concealed by ``AppWindowCatcher`` visible; True if it was changed."""
    if sys.platform != "win32":
        return False
    if not _matches_edge_window(window, window.executable, include_hidden=True):
        return False
    user = _window_api()
    if not user.GetWindowLongPtrW(window.hwnd, _GWL_EXSTYLE) & _WS_EX_LAYERED:
        return False
    # The layered style stays: removing it re-creates the window surface, which flashes.
    changed = bool(user.SetLayeredWindowAttributes(window.hwnd, 0, 255, _LWA_ALPHA))
    _disable_transitions(window, False)
    return changed


def maximize_window(window: Window) -> bool:
    """Request maximization of a verified new Edge window; True if queued.

    Used once after launch, while the caught window is still transparent, so
    it can paint at the monitor's work-area size. Works whether Edge started
    minimized or reused a running browser's normal window placement.
    """
    if sys.platform != "win32":
        return False
    if not _matches_edge_window(window, window.executable, include_hidden=True):
        return False
    user = _window_api()
    user.IsZoomed.argtypes = [wintypes.HWND]
    user.IsZoomed.restype = wintypes.BOOL
    user.IsIconic.argtypes = [wintypes.HWND]
    user.IsIconic.restype = wintypes.BOOL
    user.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user.ShowWindowAsync.restype = wintypes.BOOL
    user.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    if user.IsZoomed(window.hwnd) and not user.IsIconic(window.hwnd):
        return False
    # The user's click lets this launcher bring a window forward; pass that on to Edge.
    user.AllowSetForegroundWindow(window.pid)
    return bool(user.ShowWindowAsync(window.hwnd, _SW_MAXIMIZE))


def close_window(window: Window, *, include_hidden: bool = False) -> None:
    """Close only the retained HWND after checking its process creation identity."""
    if sys.platform != "win32":
        return
    if not _matches_edge_window(window, window.executable, include_hidden=include_hidden):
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
    if not _matches_edge_window(window, edge):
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

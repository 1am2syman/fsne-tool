"""Put an existing file on the Windows clipboard as CF_HDROP (Explorer copy).

Clipboard data is a file reference, never CF_UNICODETEXT or a path string.
The file must remain on disk until the recipient has pasted it.
"""
from __future__ import annotations

import ctypes
import os
import struct
import threading
from ctypes import wintypes
from pathlib import Path

_LOCK = threading.Lock()


def file_drop_data(path: Path) -> bytes:
    # DROPFILES is 20 bytes on both Win32 and Win64; fWide selects UTF-16 paths.
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + (str(path) + "\0\0").encode("utf-16-le")


def copy_file(path: Path) -> None:
    """Transfer one movable HGLOBAL to Windows; free it ourselves on failure."""
    if os.name != "nt":
        raise OSError("Copying a log file requires the local Windows app. Use Download log here.")
    path = path.resolve(strict=True)
    if not path.is_file():
        raise OSError("The diagnostic log file does not exist.")
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    user.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
    user.CreateWindowExW.restype = wintypes.HWND
    user.DestroyWindow.argtypes = [wintypes.HWND]
    user.OpenClipboard.argtypes = [wintypes.HWND]
    user.OpenClipboard.restype = wintypes.BOOL
    user.EmptyClipboard.restype = wintypes.BOOL
    user.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user.SetClipboardData.restype = wintypes.HANDLE
    kernel.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalLock.restype = ctypes.c_void_p
    kernel.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalFree.restype = wintypes.HGLOBAL
    data = file_drop_data(path)
    with _LOCK:
        # EmptyClipboard needs a real owner window; using NULL can make the
        # following SetClipboardData fail even after OpenClipboard succeeded.
        hwnd = user.CreateWindowExW(0, "STATIC", "FSNE log clipboard", 0, 0, 0, 0, 0, None, None, None, None)
        if not hwnd:
            raise OSError("Could not create the Windows clipboard owner.")
        handle = None
        opened = False
        try:
            handle = kernel.GlobalAlloc(0x42, len(data))  # GMEM_MOVEABLE | GMEM_ZEROINIT
            if not handle:
                raise OSError("Could not allocate the file clipboard data.")
            pointer = kernel.GlobalLock(handle)
            if not pointer:
                raise OSError("Could not lock the file clipboard data.")
            try:
                ctypes.memmove(pointer, data, len(data))
            finally:
                kernel.GlobalUnlock(handle)
            if not user.OpenClipboard(hwnd):
                raise OSError("The clipboard is busy in another app. Try Copy log again.")
            opened = True
            if not user.EmptyClipboard() or not user.SetClipboardData(15, handle):  # CF_HDROP
                raise OSError("Windows could not copy the log file. Try Copy log again.")
            handle = None  # Windows owns this allocation now.
        finally:
            if opened:
                user.CloseClipboard()
            if handle:
                kernel.GlobalFree(handle)
            user.DestroyWindow(hwnd)

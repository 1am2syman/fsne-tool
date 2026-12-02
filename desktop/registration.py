"""Per-user Windows shortcut registration, sole-writer AUMID repair, and updater preflight.

This module is stdlib-only (no server/Polars imports) so it can be called by C6
after startup serialization is released and by update.bat as a short-lived
detection client without provisioning or spawning a backend.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import secrets
import subprocess
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import UUID

from desktop import control
from desktop.contracts import ContractError, RuntimeConfig, ShortcutSpec
from desktop.instance import create_locks, runtime_config


@dataclass(frozen=True)
class LinkInfo:
    path: Path
    target: str
    arguments: str
    working_dir: str
    icon: str
    app_id: str


class LinkBackend(Protocol):
    def desktop_dir(self) -> Path: ...
    def programs_dir(self) -> Path: ...
    def pinned_taskbar_dir(self) -> Path: ...
    def read(self, path: Path) -> LinkInfo: ...
    def write(self, path: Path, *, target: Path, arguments: str, working_dir: Path,
              icon: Path, description: str, app_id: str = "") -> None: ...
    def write_app_id(self, path: Path, app_id: str) -> None: ...


class _Guid(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    @classmethod
    def parse(cls, value: str) -> _Guid:
        return cls((ctypes.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le))


class _PropertyKey(ctypes.Structure):
    _pack_ = 4
    _fields_ = [("fmtid", _Guid), ("pid", wintypes.DWORD)]


class _PropVariant(ctypes.Structure):
    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("reserved", ctypes.c_ushort * 3),
        ("value", ctypes.c_void_p),
        ("padding", ctypes.c_void_p),
    ]


class _WindowsLinkBackend:
    """Pure-stdlib Windows COM ShellLink + PropertyStore adapter."""

    def _known_folder(self, guid_text: str) -> Path:
        if sys.platform != "win32":
            raise ContractError("internal_error", "Windows shell folders are only available on Windows.")
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        ole = ctypes.WinDLL("ole32", use_last_error=True)
        shell.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_Guid), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(wintypes.LPWSTR),
        ]
        shell.SHGetKnownFolderPath.restype = ctypes.c_long
        ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole.CoTaskMemFree.restype = None
        guid = _Guid.parse(guid_text)
        out = wintypes.LPWSTR()
        hr = shell.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
        if hr != 0 or not out.value:
            raise ContractError("internal_error", f"Cannot resolve Windows known folder {guid_text}: HRESULT {hr:#x}")
        try:
            return Path(out.value)
        finally:
            ole.CoTaskMemFree(ctypes.cast(out, ctypes.c_void_p))

    def desktop_dir(self) -> Path:
        return self._known_folder("B4BFCC3A-DB2C-424C-B029-7FE99A87C641")

    def programs_dir(self) -> Path:
        return self._known_folder("A77F5D77-2E2B-44C3-A6A2-ABA601054A51")

    def pinned_taskbar_dir(self) -> Path:
        return self._known_folder("3EB685DB-65F9-4CF6-A03A-E3EF65729F3D") / (
            r"Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"
        )

    def _com_call(self, fn):
        if sys.platform != "win32":
            raise ContractError("internal_error", "Windows shortcut operations require Windows.")
        ole = ctypes.WinDLL("ole32", use_last_error=True)
        ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole.CoInitializeEx.restype = ctypes.c_long
        hr = ole.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
        if hr < 0 and hr != -2147417850:  # RPC_E_CHANGED_MODE
            raise OSError(f"CoInitializeEx failed: HRESULT {hr:#x}")
        try:
            return fn(ole)
        finally:
            if hr >= 0:
                ole.CoUninitialize()

    def _read_app_id(self, ole, path: Path) -> str:
        if sys.platform != "win32":
            raise RuntimeError("Windows only")
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        shell.SHGetPropertyStoreFromParsingName.argtypes = [
            wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p),
        ]
        shell.SHGetPropertyStoreFromParsingName.restype = ctypes.c_long
        ole.PropVariantClear.argtypes = [ctypes.POINTER(_PropVariant)]
        iid = _Guid.parse("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99")
        key = _PropertyKey(_Guid.parse("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3"), 5)
        store = ctypes.c_void_p()
        hr = shell.SHGetPropertyStoreFromParsingName(str(path), None, 0, ctypes.byref(iid), ctypes.byref(store))
        if hr < 0 or not store.value:
            return ""
        vtable = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        get_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_PropertyKey), ctypes.POINTER(_PropVariant))(vtable[5])
        release = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtable[2])
        val = _PropVariant()
        try:
            if get_value(store, ctypes.byref(key), ctypes.byref(val)) < 0:
                return ""
            return ctypes.wstring_at(val.value) if val.vt == 31 and val.value else ""
        finally:
            ole.PropVariantClear(ctypes.byref(val))
            release(store)

    def _write_app_id_com(self, ole, path: Path, app_id: str) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Windows only")
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        shell.SHGetPropertyStoreFromParsingName.argtypes = [
            wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p),
        ]
        shell.SHGetPropertyStoreFromParsingName.restype = ctypes.c_long
        ole.CoTaskMemAlloc.argtypes = [ctypes.c_size_t]
        ole.CoTaskMemAlloc.restype = ctypes.c_void_p
        ole.PropVariantClear.argtypes = [ctypes.POINTER(_PropVariant)]
        iid = _Guid.parse("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99")
        key = _PropertyKey(_Guid.parse("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3"), 5)
        store = ctypes.c_void_p()
        # GPS_READWRITE = 2
        hr = shell.SHGetPropertyStoreFromParsingName(str(path), None, 2, ctypes.byref(iid), ctypes.byref(store))
        if hr < 0 or not store.value:
            code = hr & 0xFFFFFFFF
            err = OSError(f"Cannot open shortcut property store for {path}: HRESULT 0x{code:08x}")
            if code == 0x80070020:
                err.winerror = 32  # type: ignore[attr-defined]
            elif code == 0x80070005:
                err.winerror = 5  # type: ignore[attr-defined]
            raise err
        vtable = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        set_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_PropertyKey), ctypes.POINTER(_PropVariant))(vtable[6])
        commit = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vtable[7])
        release = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtable[2])
        raw = (app_id + "\0").encode("utf-16-le")
        mem = ole.CoTaskMemAlloc(len(raw))
        if not mem:
            release(store)
            raise MemoryError("CoTaskMemAlloc failed")
        ctypes.memmove(mem, raw, len(raw))
        val = _PropVariant(vt=31, value=mem)
        try:
            hr = set_value(store, ctypes.byref(key), ctypes.byref(val))
            if hr < 0:
                raise OSError(f"SetValue AUMID failed for {path}: HRESULT 0x{hr & 0xFFFFFFFF:08x}")
            hr = commit(store)
            if hr < 0:
                code = hr & 0xFFFFFFFF
                err = OSError(f"Commit AUMID failed for {path}: HRESULT 0x{code:08x}")
                if code == 0x80070020:
                    err.winerror = 32  # type: ignore[attr-defined]
                elif code == 0x80070005:
                    err.winerror = 5  # type: ignore[attr-defined]
                raise err
        finally:
            ole.PropVariantClear(ctypes.byref(val))
            release(store)

    def _create_shell_link(self, ole):
        ole.CoCreateInstance.argtypes = [
            ctypes.POINTER(_Guid), ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p),
        ]
        ole.CoCreateInstance.restype = ctypes.c_long
        clsid = _Guid.parse("00021401-0000-0000-C000-000000000046")
        iid_link = _Guid.parse("000214F9-0000-0000-C000-000000000046")
        link = ctypes.c_void_p()
        hr = ole.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid_link), ctypes.byref(link))
        if hr < 0 or not link.value:
            raise OSError(f"CoCreateInstance(IShellLinkW) failed: HRESULT {hr:#x}")
        return link

    def _query_persist_file(self, link):
        if sys.platform != "win32":
            raise RuntimeError("Windows only")
        vtable = ctypes.cast(link, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        qi = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p))(vtable[0])
        iid_pf = _Guid.parse("0000010b-0000-0000-C000-000000000046")
        pf = ctypes.c_void_p()
        hr = qi(link, ctypes.byref(iid_pf), ctypes.byref(pf))
        if hr < 0 or not pf.value:
            raise OSError(f"QueryInterface(IPersistFile) failed: HRESULT {hr:#x}")
        return pf

    def read(self, path: Path) -> LinkInfo:
        def _do(ole) -> LinkInfo:
            if sys.platform != "win32":
                raise RuntimeError("Windows only")
            link = self._create_shell_link(ole)
            vtable = ctypes.cast(link, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            release_link = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtable[2])
            pf = None
            try:
                pf = self._query_persist_file(link)
                pf_vt = ctypes.cast(pf, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                pf_load = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.DWORD)(pf_vt[5])
                hr = pf_load(pf, str(path), 0)  # STGM_READ
                if hr < 0:
                    raise OSError(f"IPersistFile::Load failed for {path}: HRESULT {hr:#x}")
                get_path = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPWSTR, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)(vtable[3])
                get_wd = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPWSTR, ctypes.c_int)(vtable[8])
                get_args = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPWSTR, ctypes.c_int)(vtable[10])
                get_icon = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPWSTR, ctypes.c_int, ctypes.POINTER(ctypes.c_int))(vtable[16])
                buf_target = ctypes.create_unicode_buffer(32768)
                buf_wd = ctypes.create_unicode_buffer(32768)
                buf_args = ctypes.create_unicode_buffer(32768)
                buf_icon = ctypes.create_unicode_buffer(32768)
                icon_idx = ctypes.c_int(0)
                get_path(link, buf_target, len(buf_target), None, 0)
                get_wd(link, buf_wd, len(buf_wd))
                get_args(link, buf_args, len(buf_args))
                get_icon(link, buf_icon, len(buf_icon), ctypes.byref(icon_idx))
            finally:
                if pf is not None:
                    pf_vt = ctypes.cast(pf, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                    ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(pf_vt[2])(pf)
                release_link(link)
            return LinkInfo(
                path=path,
                target=buf_target.value,
                arguments=buf_args.value,
                working_dir=buf_wd.value,
                icon=buf_icon.value,
                app_id=self._read_app_id(ole, path),
            )

        return self._com_call(_do)

    def write(self, path: Path, *, target: Path, arguments: str, working_dir: Path,
              icon: Path, description: str, app_id: str = "") -> None:
        def _do(ole) -> None:
            if sys.platform != "win32":
                raise RuntimeError("Windows only")
            path.parent.mkdir(parents=True, exist_ok=True)
            link = self._create_shell_link(ole)
            vtable = ctypes.cast(link, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            release_link = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(vtable[2])
            pf = None
            try:
                set_desc = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)(vtable[7])
                set_wd = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)(vtable[9])
                set_args = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)(vtable[11])
                set_icon = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_int)(vtable[17])
                set_path = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)(vtable[20])
                for label, hr in (
                    ("SetPath", set_path(link, str(target))),
                    ("SetArguments", set_args(link, arguments)),
                    ("SetWorkingDirectory", set_wd(link, str(working_dir))),
                    ("SetIconLocation", set_icon(link, str(icon), 0)),
                    ("SetDescription", set_desc(link, description)),
                ):
                    if hr < 0:
                        raise OSError(f"IShellLinkW::{label} failed for {path}: HRESULT {hr:#x}")
                pf = self._query_persist_file(link)
                pf_vt = ctypes.cast(pf, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                pf_save = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.BOOL)(pf_vt[6])
                hr = pf_save(pf, str(path), True)
                if hr < 0:
                    raise OSError(f"IPersistFile::Save failed for {path}: HRESULT {hr:#x}")
            finally:
                if pf is not None:
                    pf_vt = ctypes.cast(pf, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                    ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(pf_vt[2])(pf)
                release_link(link)
            if app_id:
                deadline = time.monotonic() + 10.0
                while True:
                    try:
                        self._write_app_id_com(ole, path, app_id)
                        break
                    except OSError as exc:
                        if not _is_transient_link_lock(exc) or time.monotonic() >= deadline:
                            raise
                        time.sleep(0.2)

        self._com_call(_do)

    def write_app_id(self, path: Path, app_id: str) -> None:
        self._com_call(lambda ole: self._write_app_id_com(ole, path, app_id))


def _default_backend() -> LinkBackend:
    return _WindowsLinkBackend()


def _norm_path(value: str | Path) -> str:
    return os.path.normcase(os.path.realpath(str(value)))


def _is_default_desktop_state(config: RuntimeConfig) -> bool:
    return config.port == 8770 and config.state_dir == runtime_config(config.checkout, "desktop").state_dir


def format_windows_args(args: tuple[str, ...]) -> str:
    return subprocess.list2cmdline(list(args))


def open_arguments(config: RuntimeConfig) -> tuple[str, ...]:
    base = ("-B", str(config.checkout / "desktop" / "__main__.py"))
    if _is_default_desktop_state(config):
        return base
    return (*base, "--state-dir", str(config.state_dir), "--port", str(config.port))


def quit_arguments(config: RuntimeConfig) -> tuple[str, ...]:
    return (*open_arguments(config), "--quit")


def icon_path(config: RuntimeConfig) -> Path:
    return config.checkout / "desktop" / "assets" / "fsne.ico"


def validate_observed_app_id(config: RuntimeConfig, app_id: str) -> str:
    stem = f"MSEdge.{config.host}_{config.app_path}"
    if not isinstance(app_id, str) or not app_id or not (app_id == stem or app_id.startswith(stem + ".")):
        raise ContractError("invalid_request", f"Observed FSNE Edge AUMID is required (expected stem {stem}).")
    return app_id


def is_owned_link(info: LinkInfo, config: RuntimeConfig, *, kind: str = "any") -> bool:
    if not info.target or not info.working_dir:
        return False
    if _norm_path(info.target) != _norm_path(config.pythonw):
        return False
    if _norm_path(info.working_dir) != _norm_path(config.checkout):
        return False
    open_arg_str = format_windows_args(open_arguments(config))
    quit_arg_str = format_windows_args(quit_arguments(config))
    if kind == "open":
        return info.arguments == open_arg_str
    if kind == "quit":
        return info.arguments == quit_arg_str
    return info.arguments in (open_arg_str, quit_arg_str)


def _owned_link_paths(
    backend: LinkBackend,
    *,
    link_name: str = "FSNE",
    quit_name: str = "Quit FSNE",
    desktop_dir: Path | None = None,
    programs_dir: Path | None = None,
) -> tuple[list[Path], Path]:
    desk = desktop_dir if desktop_dir is not None else backend.desktop_dir()
    progs = programs_dir if programs_dir is not None else backend.programs_dir()
    return [desk / f"{link_name}.lnk", progs / f"{link_name}.lnk"], progs / f"{quit_name}.lnk"


def _matching_links_in_dir(
    backend: LinkBackend,
    config: RuntimeConfig,
    folder: Path,
    *,
    kind: str = "open",
) -> list[LinkInfo]:
    if not folder.is_dir():
        return []
    matches: list[LinkInfo] = []
    for candidate in sorted(folder.glob("*.lnk")):
        try:
            info = backend.read(candidate)
        except OSError:
            continue
        if is_owned_link(info, config, kind=kind):
            matches.append(info)
    return matches


def _matching_pinned_links(
    backend: LinkBackend,
    config: RuntimeConfig,
    *,
    pinned_dir: Path | None = None,
) -> list[LinkInfo]:
    folder = pinned_dir if pinned_dir is not None else backend.pinned_taskbar_dir()
    return _matching_links_in_dir(backend, config, folder, kind="open")


def _is_transient_link_lock(exc: OSError) -> bool:
    if getattr(exc, "winerror", None) in (5, 32, 33):
        return True
    text = str(exc).lower()
    return any(tok in text for tok in ("0x80070020", "-0x7ff8ffe0", "0x80070005", "-0x7ff8fffb"))


def _write_app_id_with_retry(
    adapter: LinkBackend,
    path: Path,
    app_id: str,
    *,
    timeout: float = 10.0,
    step: float = 0.2,
) -> None:
    """Retry transient Explorer/shell sharing violations when updating a .lnk property store."""
    deadline = time.monotonic() + max(0.0, timeout)
    last_exc: OSError | None = None
    while True:
        try:
            adapter.write_app_id(path, app_id)
            return
        except OSError as exc:
            if not _is_transient_link_lock(exc):
                raise
            last_exc = exc
            if time.monotonic() >= deadline:
                raise ContractError(
                    "internal_error",
                    f"Shortcut {path} remained locked while updating AUMID: {last_exc}",
                ) from last_exc
            time.sleep(step)


def repair_shortcuts(
    config: RuntimeConfig,
    spec: ShortcutSpec,
    *,
    backend: LinkBackend | None = None,
    desktop_dir: Path | None = None,
    programs_dir: Path | None = None,
    pinned_dir: Path | None = None,
) -> None:
    """Sole shortcut writer called by C6 after startup serialization is released.

    Name-agnostic: scans Desktop, Start Menu Programs, and User Pinned\\TaskBar
    for already-existing verified-owned Open links (by target, cwd, and exact
    arguments) and updates their observed AUMID in-place. Never creates new
    links, never pins anything, and never touches foreign links.
    """
    app_id = validate_observed_app_id(config, spec.app_id)
    if _norm_path(spec.target) != _norm_path(config.pythonw) or _norm_path(spec.working_dir) != _norm_path(config.checkout):
        raise ContractError("invalid_request", "ShortcutSpec target or working directory does not match runtime config.")
    adapter = backend if backend is not None else _default_backend()
    desk = desktop_dir if desktop_dir is not None else adapter.desktop_dir()
    progs = programs_dir if programs_dir is not None else adapter.programs_dir()
    pinned = pinned_dir if pinned_dir is not None else adapter.pinned_taskbar_dir()
    owned: list[LinkInfo] = []
    seen: set[Path] = set()
    for folder in (desk, progs, pinned):
        for info in _matching_links_in_dir(adapter, config, folder, kind="open"):
            if info.path not in seen:
                seen.add(info.path)
                owned.append(info)
    errors: list[str] = []
    for info in owned:
        if info.app_id == app_id:
            continue
        try:
            _write_app_id_with_retry(adapter, info.path, app_id)
            verify = adapter.read(info.path)
            if verify.app_id != app_id:
                errors.append(f"Shortcut AUMID readback mismatch after repair: {info.path}")
        except (OSError, ContractError) as exc:
            errors.append(f"{info.path}: {exc}")
    if errors:
        raise ContractError("internal_error", "; ".join(errors))


def register_shortcuts(
    config: RuntimeConfig,
    *,
    app_id: str = "",
    backend: LinkBackend | None = None,
    link_name: str = "FSNE",
    quit_name: str = "Quit FSNE",
    desktop_dir: Path | None = None,
    programs_dir: Path | None = None,
) -> dict[str, object]:
    """Create or idempotently update owned Desktop/Start Open and Quit links."""
    validated_id = validate_observed_app_id(config, app_id) if app_id else ""
    ico = icon_path(config)
    if not ico.is_file():
        raise ContractError("startup_failed", f"FSNE icon asset is missing: {ico}")
    if not config.pythonw.is_file():
        raise ContractError("startup_failed", f"Bundled PythonW is missing: {config.pythonw}")
    adapter = backend if backend is not None else _default_backend()
    open_links, quit_link = _owned_link_paths(
        adapter,
        link_name=link_name,
        quit_name=quit_name,
        desktop_dir=desktop_dir,
        programs_dir=programs_dir,
    )
    open_arg_str = format_windows_args(open_arguments(config))
    quit_arg_str = format_windows_args(quit_arguments(config))
    targets = [
        (open_links[0], "open", open_arg_str, "Open FSNE", validated_id),
        (open_links[1], "open", open_arg_str, "Open FSNE", validated_id),
        (quit_link, "quit", quit_arg_str, "Quit FSNE", ""),
    ]
    # Refuse before mutating anything if any path is occupied by a foreign link.
    existing_by_path: dict[Path, LinkInfo] = {}
    for path, kind, _, _, _ in targets:
        if path.exists():
            if not path.is_file():
                raise ContractError("invalid_request", f"Refusing to overwrite non-file shortcut path: {path}")
            existing = adapter.read(path)
            if not is_owned_link(existing, config, kind=kind):
                raise ContractError("invalid_request", f"Refusing to overwrite foreign shortcut: {path}")
            existing_by_path[path] = existing

    written: list[dict[str, str]] = []
    for path, kind, args_str, desc, link_app_id in targets:
        prior = existing_by_path.get(path)
        # Preserve an already-observed AUMID during repeat registration if none was passed.
        effective_id = link_app_id
        if kind == "open" and not effective_id and prior is not None and prior.app_id:
            try:
                effective_id = validate_observed_app_id(config, prior.app_id)
            except ContractError:
                effective_id = ""
        if (
            prior is not None
            and _norm_path(prior.target) == _norm_path(config.pythonw)
            and _norm_path(prior.working_dir) == _norm_path(config.checkout)
            and _norm_path(prior.icon) == _norm_path(ico)
            and prior.arguments == args_str
            and prior.app_id == effective_id
        ):
            readback = prior
        else:
            adapter.write(
                path,
                target=config.pythonw,
                arguments=args_str,
                working_dir=config.checkout,
                icon=ico,
                description=desc,
                app_id=effective_id,
            )
            readback = adapter.read(path)
            if not is_owned_link(readback, config, kind=kind) or readback.app_id != effective_id:
                raise ContractError("internal_error", f"Shortcut readback verification failed: {path}")
        written.append({
            "kind": kind,
            "path": str(readback.path),
            "target": readback.target,
            "arguments": readback.arguments,
            "working_dir": readback.working_dir,
            "icon": readback.icon,
            "app_id": readback.app_id,
        })
    return {"registered": written}


def unregister_shortcuts(
    config: RuntimeConfig,
    *,
    backend: LinkBackend | None = None,
    link_name: str = "FSNE",
    quit_name: str = "Quit FSNE",
    desktop_dir: Path | None = None,
    programs_dir: Path | None = None,
) -> dict[str, object]:
    """Remove only verified-owned Desktop/Start shortcuts; preserve foreign links and data."""
    adapter = backend if backend is not None else _default_backend()
    open_links, quit_link = _owned_link_paths(
        adapter,
        link_name=link_name,
        quit_name=quit_name,
        desktop_dir=desktop_dir,
        programs_dir=programs_dir,
    )
    removed: list[str] = []
    skipped_foreign: list[str] = []
    missing: list[str] = []
    for path, kind in ((open_links[0], "open"), (open_links[1], "open"), (quit_link, "quit")):
        if not path.exists():
            missing.append(str(path))
            continue
        if not path.is_file():
            skipped_foreign.append(str(path))
            continue
        try:
            info = adapter.read(path)
        except OSError:
            skipped_foreign.append(str(path))
            continue
        if is_owned_link(info, config, kind=kind):
            path.unlink()
            removed.append(str(path))
        else:
            skipped_foreign.append(str(path))
    return {"removed": removed, "skipped_foreign": skipped_foreign, "missing": missing}


def readback_shortcuts(
    config: RuntimeConfig,
    *,
    backend: LinkBackend | None = None,
    link_name: str = "FSNE",
    quit_name: str = "Quit FSNE",
    desktop_dir: Path | None = None,
    programs_dir: Path | None = None,
    pinned_dir: Path | None = None,
) -> dict[str, object]:
    """Read back owned/candidate Desktop, Start, and TaskBar-pinned links."""
    adapter = backend if backend is not None else _default_backend()
    open_links, quit_link = _owned_link_paths(
        adapter,
        link_name=link_name,
        quit_name=quit_name,
        desktop_dir=desktop_dir,
        programs_dir=programs_dir,
    )
    items: list[dict[str, object]] = []
    for path, kind in ((open_links[0], "open"), (open_links[1], "open"), (quit_link, "quit")):
        if not path.is_file():
            items.append({"kind": kind, "path": str(path), "exists": False})
            continue
        info = adapter.read(path)
        items.append({
            "kind": kind,
            "path": str(info.path),
            "exists": True,
            "owned": is_owned_link(info, config, kind=kind),
            "target": info.target,
            "arguments": info.arguments,
            "working_dir": info.working_dir,
            "icon": info.icon,
            "app_id": info.app_id,
        })
    pinned = [
        {
            "path": str(info.path),
            "target": info.target,
            "arguments": info.arguments,
            "working_dir": info.working_dir,
            "icon": info.icon,
            "app_id": info.app_id,
        }
        for info in _matching_pinned_links(adapter, config, pinned_dir=pinned_dir)
    ]
    return {"shortcuts": items, "pinned": pinned}


def check_update_safe(config: RuntimeConfig) -> tuple[int, str]:
    """Short-lived stdlib-only detection client for update.bat.

    Does NOT acquire maintenance_shared (caller holds exclusive maintenance),
    does NOT provision, and does NOT start a backend.
    Returns:
      0: verified absent (no live target, no responding pipe, no provisioning lock)
      2: active backend or provisioning detected
      3: uncertain/ambiguous detection (foreign_instance, force_refused, timeout, etc.)
    """
    try:
        target = control.locate_force_target(config)
    except ContractError as exc:
        return 3, f"Uncertain backend state ({exc.code}): {exc}"
    except OSError as exc:
        return 3, f"Cannot verify backend state: {exc}"
    if target is not None:
        pid = target.pid
        target.close()
        return 2, f"FSNE backend (PID {pid}) is still running."

    try:
        reply = control.connect(config).request({
            "protocol": 1,
            "request_id": secrets.token_hex(16),
            "product_id": config.product_id,
            "install_id": config.install_id,
            "instance_nonce": "",
            "action": "status",
            "confirm_active": False,
        }, timeout=2.0)
    except ContractError as exc:
        if exc.code != "stale_instance":
            return 3, f"Uncertain control state ({exc.code}): {exc}"
    except OSError as exc:
        return 3, f"Cannot query control channel: {exc}"
    else:
        return 2, f"FSNE backend (PID {reply['pid']}, state={reply['state']}) is still active."

    try:
        with create_locks(config).provisioning(0):
            pass
    except ContractError as exc:
        return 2, f"Dependency provisioning is in progress: {exc}"
    except OSError as exc:
        return 3, f"Cannot check provisioning lock: {exc}"

    return 0, "FSNE is not running; safe to update."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Register, unregister, or inspect FSNE Windows shortcuts")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--register", action="store_true", help="create/update Desktop and Start shortcuts")
    action.add_argument("--unregister", action="store_true", help="remove owned Desktop and Start shortcuts")
    action.add_argument("--readback", action="store_true", help="print JSON readback of owned/candidate shortcuts")
    action.add_argument("--check-update-safe", action="store_true", help="verify no backend or provisioning is active")
    parser.add_argument("--checkout", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--state-dir", type=Path, default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--app-id", default="", help=argparse.SUPPRESS)
    parser.add_argument("--link-name", default="FSNE")
    parser.add_argument("--quit-name", default="Quit FSNE")
    parser.add_argument("--desktop-dir", type=Path, default=None)
    parser.add_argument("--programs-dir", type=Path, default=None)
    parser.add_argument("--pinned-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        state_dir = args.state_dir
        port = args.port
        if args.check_update_safe:
            if state_dir is None and os.environ.get("FSNE_STATE_DIR"):
                state_dir = Path(os.environ["FSNE_STATE_DIR"])
            if port is None and os.environ.get("FSNE_PORT"):
                try:
                    port = int(os.environ["FSNE_PORT"])
                except ValueError as exc:
                    raise ContractError("invalid_request", f"Invalid FSNE_PORT: {exc}") from exc
        if state_dir is not None and not state_dir.is_absolute():
            raise ContractError("invalid_request", "--state-dir must be an absolute path.")
        config = runtime_config(args.checkout, "desktop", state_dir=state_dir, port=port)
        if args.check_update_safe:
            code, message = check_update_safe(config)
            print(message, file=sys.stderr if code else sys.stdout, flush=True)
            return code
        if args.unregister:
            result = unregister_shortcuts(
                config,
                link_name=args.link_name,
                quit_name=args.quit_name,
                desktop_dir=args.desktop_dir,
                programs_dir=args.programs_dir,
            )
        elif args.readback:
            result = readback_shortcuts(
                config,
                link_name=args.link_name,
                quit_name=args.quit_name,
                desktop_dir=args.desktop_dir,
                programs_dir=args.programs_dir,
                pinned_dir=args.pinned_dir,
            )
        else:
            result = register_shortcuts(
                config,
                app_id=args.app_id,
                link_name=args.link_name,
                quit_name=args.quit_name,
                desktop_dir=args.desktop_dir,
                programs_dir=args.programs_dir,
            )
        print(json.dumps(result, indent=2), flush=True)
        return 0
    except ContractError as exc:
        print(f"FSNE registration error ({exc.code}): {exc}", file=sys.stderr, flush=True)
        return 1
    except OSError as exc:
        print(f"FSNE registration OS error: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())

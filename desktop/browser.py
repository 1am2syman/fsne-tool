"""Windows Edge app launch and the frozen browser adapter boundary.

An AUMID does not identify the port, so HWND activation stays disabled.
A bounded observation can supply a shortcut identity only when all visible
matching windows have the same observed profile identity.
"""
from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path

from desktop import windows_shell
from desktop.contracts import (
    BrowserIdentity,
    ContractError,
    LiveInstance,
    RuntimeConfig,
    ShortcutSpec,
)


def _edge_path() -> Path:
    if os.name != "nt":
        raise ContractError("browser_unavailable", "Install Microsoft Edge to use the Windows desktop launcher.")
    import winreg

    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (0, winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as entry:
                    value, _ = winreg.QueryValueEx(entry, "")
                candidate = Path(value.strip('"'))
                if candidate.is_absolute() and candidate.is_file():
                    return candidate.resolve()
            except (OSError, ValueError, AttributeError):
                continue
    raise ContractError("browser_unavailable", "Microsoft Edge was not found. Install or enable Edge, then launch FSNE again.")


class IdentityUnavailable(Exception):
    """Edge was launched but an unambiguous observed app identity is unavailable."""


def _identity(edge: Path, stem: str, before: set[int], observations: Sequence[tuple[windows_shell.Window, object]]) -> BrowserIdentity | None:
    if any(window.hwnd not in before and (not isinstance(app_id, str) or not app_id)
           for window, app_id in observations):
        return None
    matching = [(window, app_id) for window, app_id in observations
                if isinstance(app_id, str) and (app_id == stem or app_id.startswith(stem + "."))]
    identities = {app_id for _, app_id in matching}
    if len(identities) != 1 or not any(window.hwnd not in before for window, _ in matching):
        return None
    app_id = identities.pop()
    return BrowserIdentity(edge, app_id[len(stem):], app_id)


class EdgeBrowser:
    def __init__(self, config: RuntimeConfig):
        self.config = config
        self.edge = _edge_path()
        self.observed_windows: list[windows_shell.Window] = []

    def activate(self, instance: LiveInstance, identity: BrowserIdentity) -> bool:
        # The observed AUMID excludes port and cannot establish which backend
        # owns a candidate HWND. Do not focus or signal an unbound window.
        return False

    def open(self, url: str) -> BrowserIdentity:
        try:
            before = windows_shell.visible_windows()
        except (OSError, ContractError):
            self.open_unbound(url)
            raise IdentityUnavailable("Cannot snapshot windows before Edge launch") from None
        self.open_unbound(url)
        seen_at: dict[windows_shell.Window, float] = {}
        saw_new = False
        deadline = time.monotonic() + 10
        stem = f"MSEdge.{self.config.host}_{self.config.app_path}"
        while time.monotonic() < deadline:
            try:
                current = windows_shell.edge_windows(self.edge)
                now = time.monotonic()
                for window in current:
                    seen_at.setdefault(window, now)
                saw_new = saw_new or any(window.hwnd not in before for window in current)
                eligible = [window for window in current if now - seen_at[window] >= 2]
                observations = [(window, windows_shell.app_id(window, self.edge)) for window in eligible]
                observations = [(window, windows_shell.app_id(window, self.edge)
                                 if window.hwnd in before and not app_id else app_id)
                                for window, app_id in observations]
                # Every visible candidate must have had its own delay before the
                # single-profile decision, including windows appearing mid-poll.
                if len(eligible) == len(current):
                    identity = _identity(self.edge, stem, before, observations)
                    if identity is not None:
                        self.observed_windows = [window for window, app_id in observations
                                                 if app_id == identity.app_id and window.hwnd not in before]
                        return identity
            except (OSError, ContractError):
                raise IdentityUnavailable("Cannot inspect Edge window identity") from None
            time.sleep(0.25)
        if not saw_new:
            raise ContractError("browser_unavailable", "Edge did not show an FSNE app window. Check browser policy and try again.")
        raise IdentityUnavailable("Edge window identity was unavailable or matched multiple profiles")

    def open_unbound(self, url: str) -> None:
        expected = f"http://{self.config.host}:{self.config.port}{self.config.app_path}"
        if url != expected:
            raise ContractError("invalid_request", "Refusing to open an unexpected FSNE URL.")
        try:
            cwd = (
                self.config.state_dir
                if self.config.state_dir.is_dir()
                else (self.edge.parent if self.edge.parent.is_dir() else None)
            )
            process = subprocess.Popen([str(self.edge), "--app=" + url], cwd=cwd,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       close_fds=True)
            try:
                code = process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                code = 0
            if code:
                raise ContractError("browser_unavailable", f"Microsoft Edge exited with code {code}. Check browser installation or policy.")
        except OSError as exc:
            raise ContractError("browser_unavailable", f"Could not start Microsoft Edge. Check installation or browser policy: {exc}") from exc

    def shortcut_spec(self, config: RuntimeConfig, identity: BrowserIdentity) -> ShortcutSpec:
        return ShortcutSpec(config.pythonw, ("-B", str(config.checkout / "desktop" / "__main__.py")), config.checkout,
                            config.checkout / "desktop" / "assets" / "fsne.ico", identity.app_id)

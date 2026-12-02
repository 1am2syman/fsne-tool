"""Windows Edge app launch and the frozen browser adapter boundary.

An AUMID does not identify the port, so HWND activation stays disabled.
A bounded observation can supply a shortcut identity only when all visible
matching windows have the same observed profile identity.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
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
        self._last_process: subprocess.Popen | None = None

    def activate(self, instance: LiveInstance, identity: BrowserIdentity) -> bool:
        # The observed AUMID excludes port and cannot establish which backend
        # owns a candidate HWND. Do not focus or signal an unbound window.
        return False

    def snapshot(self) -> set[int] | None:
        """Visible window handles before a launch, or None when they cannot be read."""
        try:
            # Hidden windows count too, so a background Edge window is never mistaken for the new one.
            return windows_shell.visible_windows(include_hidden=True)
        except (OSError, ContractError, RuntimeError):
            return None

    def open_concealed(self, url: str, wait: float = 20.0) -> windows_shell.Window | None:
        """Open the app window fully transparent; returns it, or None when it was not caught.

        The page renders unseen; show it with ``reveal`` once it has painted, or
        ``close`` it if startup fails. When the window cannot be caught (no hook,
        or no window within ``wait``) Edge shows it normally.

        Concealing waits for Edge's busy UI thread, so a starting Edge can show
        the window blank for a frame before it turns transparent. A starting Edge
        is therefore asked to open the window minimized (a running Edge ignores
        this), and the new window is maximized once it is transparent.
        """
        with windows_shell.window_open_lock():
            before = self.snapshot()
            catcher = windows_shell.AppWindowCatcher(self.edge, exclude=before or frozenset())
            try:
                if not catcher.start():
                    self.open_unbound(url)
                    return None
                self._last_process = None
                self.open_unbound(url, minimized=True)
                process = getattr(self, "_last_process", None)
                self._last_process = None
                if process is None:
                    window = catcher.wait(wait)
                else:
                    window = None
                    deadline = time.monotonic() + wait
                    while window is None:
                        code = process.poll()
                        if code:
                            raise ContractError(
                                "browser_unavailable",
                                f"Microsoft Edge exited with code {code}. Check browser installation or policy.",
                            )
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        window = catcher.wait(min(0.05, remaining))
            finally:
                catcher.stop()
            try:
                if window is not None:
                    windows_shell.maximize_window(window)
                elif before is not None:
                    # Never leave an uncaught new window minimized or at a saved smaller size.
                    for other in windows_shell.edge_windows(self.edge, exclude=before):
                        windows_shell.maximize_window(other)
            except (OSError, ContractError):
                pass
            return window

    def reveal(self, window: windows_shell.Window) -> bool:
        """Show a window concealed by ``open_concealed``; True if it was changed."""
        try:
            return windows_shell.unconceal_window(window)
        except (OSError, ContractError):
            return False

    def close(self, window: windows_shell.Window) -> None:
        """Close a window opened by ``open_concealed``, shown or not; used when startup failed."""
        try:
            windows_shell.close_window(window, include_hidden=True)
        except (OSError, ContractError):
            return

    def open(self, url: str, *, launched_before: set[int] | None = None, launched: bool = False) -> BrowserIdentity:
        """Open the app window and observe its identity.

        ``launched`` means the window was already opened by ``open_unbound``;
        ``launched_before`` is the window snapshot taken before that launch.
        """
        before = launched_before
        if not launched:
            before = self.snapshot()
            self.open_unbound(url)
        if before is None:
            raise IdentityUnavailable("Cannot snapshot windows before Edge launch")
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

    def open_unbound(self, url: str, *, minimized: bool = False) -> None:
        """Launch Edge on ``url``; ``minimized`` asks a starting Edge to open its window minimized.

        ``url`` is the app URL, optionally with a ``#fsne-window=<16 hex>`` name for the
        loading window (Edge's app identity ignores the fragment).
        """
        expected = f"http://{self.config.host}:{self.config.port}{self.config.app_path}"
        page, _, fragment = url.partition("#")
        if page != expected or (fragment and not re.fullmatch(r"fsne-window=[0-9a-f]{16}", fragment)):
            raise ContractError("invalid_request", "Refusing to open an unexpected FSNE URL.")
        try:
            cwd = (
                self.config.state_dir
                if self.config.state_dir.is_dir()
                else (self.edge.parent if self.edge.parent.is_dir() else None)
            )
            startup = None
            if sys.platform == "win32" and minimized:
                startup = subprocess.STARTUPINFO()
                startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startup.wShowWindow = 7  # SW_SHOWMINNOACTIVE
            process = subprocess.Popen([str(self.edge), "--start-maximized", "--app=" + url], cwd=cwd,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       close_fds=True, startupinfo=startup)
            if minimized:
                # Caller (open_concealed) waits concurrently on the WinEvent catcher and process exit,
                # so the minimized window is restored immediately once caught instead of stalling 500 ms.
                self._last_process = process
                code = process.poll()
                if code:
                    raise ContractError("browser_unavailable", f"Microsoft Edge exited with code {code}. Check browser installation or policy.")
                return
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

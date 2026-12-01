"""Short-lived launcher; private control is the only backend authority."""
from __future__ import annotations

import http.client
import importlib
import importlib.util
import json
import logging
import os
import secrets
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from desktop import control, windows_shell
from desktop.browser import EdgeBrowser, IdentityUnavailable
from desktop.contracts import (
    BrowserIdentity,
    ContractError,
    ControlResponse,
    ErrorCode,
    LiveInstance,
    RuntimeConfig,
)
from desktop.instance import create_locks

_PIPE_TIMEOUT = 5.0


def _request(config: RuntimeConfig, action: str = "status", nonce: str = "", *, confirm: bool = False) -> ControlResponse:
    return control.connect(config).request({
        "protocol": 1, "request_id": secrets.token_hex(16), "product_id": config.product_id,
        "install_id": config.install_id, "instance_nonce": nonce, "action": action,
        "confirm_active": confirm,
    }, timeout=_PIPE_TIMEOUT)


def _status(config: RuntimeConfig) -> ControlResponse | None:
    try:
        return _request(config)
    except ContractError as exc:
        if exc.code != "stale_instance":
            raise
        # Only an OS-verified absent record permits a serialized spawn decision.
        target = control.locate_force_target(config)
        if target is not None:
            target.close()
            raise ContractError("stale_instance", "FSNE may still be running but its control channel is unavailable.") from exc
        return None


def _instance(response: ControlResponse) -> LiveInstance:
    return LiveInstance(response["pid"], response["process_created"], response["instance_nonce"], response["endpoint"])


def _describe(response: ControlResponse) -> str:
    return response["progress"] or response["state"].capitalize()


def _raise_failure(config: RuntimeConfig, response: ControlResponse) -> None:
    failure = response["error"]
    if failure:
        raise ContractError(failure["code"], failure["message"], Path(failure["log_path"]) if failure["log_path"] else config.log_path)
    raise ContractError("startup_failed", f"FSNE could not start ({_describe(response)}).", config.log_path)


def _spawn(config: RuntimeConfig) -> subprocess.Popen:
    if not config.python.is_file():
        raise ContractError("startup_failed", f"Bundled Python is missing: {config.python}", config.log_path)
    config.log_path.parent.mkdir(parents=True, exist_ok=True)
    argv = [str(config.python), "-B", str(config.checkout / "start.py"), "--desktop"]
    if config.port != 8770 or config.state_dir != create_default_state(config):
        argv += ["--state-dir", str(config.state_dir), "--port", str(config.port)]
    with config.log_path.open("ab", buffering=0) as log:
        try:
            return subprocess.Popen(argv, cwd=config.checkout, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                                    close_fds=True)
        except OSError as exc:
            raise ContractError("startup_failed", f"Cannot start the FSNE backend: {exc}", config.log_path) from exc


def create_default_state(config: RuntimeConfig) -> Path:
    from desktop.instance import runtime_config
    return runtime_config(config.checkout, "desktop").state_dir


@dataclass
class _Candidate:
    process: subprocess.Popen
    created: str
    authenticated: bool = False


def _candidate_created(process: subprocess.Popen) -> str:
    if os.name == "nt":
        from desktop.windows_pipe import _process_details
        return _process_details(process._handle)[0]  # type: ignore[attr-defined]
    return control._creation(process.pid)


def _last_log_line(path: Path) -> str | None:
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - 65536))
            chunk = stream.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in reversed(chunk.splitlines()):
        text = line.strip()
        if text:
            return text if text.startswith("FSNE_STARTUP_FAILURE ") else text[:240]
    return None


def _candidate_exit_error(config: RuntimeConfig, code: int) -> ContractError:
    detail = _last_log_line(config.log_path)
    if detail and detail.startswith("FSNE_STARTUP_FAILURE "):
        try:
            failure = json.loads(detail.removeprefix("FSNE_STARTUP_FAILURE "))
            failure_code: ErrorCode = failure["code"]
            if failure_code in {"bind_conflict", "lease_conflict"} and isinstance(failure["message"], str):
                return ContractError(failure_code, failure["message"], config.log_path)
        except (ValueError, KeyError, TypeError):
            pass
    message = f"FSNE backend exited with code {code}: {detail}" if detail else f"FSNE backend exited with code {code}."
    return ContractError("startup_failed", message, config.log_path)


def _boot_status(config: RuntimeConfig) -> dict | None:
    """Read the loading page status from the app port; None while nothing answers."""
    connection = http.client.HTTPConnection(config.host, config.port, timeout=2)
    try:
        connection.request("GET", config.app_path + "__boot")
        result = connection.getresponse()
        body = result.read()
        if result.status != 200:
            return None
        status = json.loads(body)
        return status if isinstance(status, dict) and isinstance(status.get("painted"), list) else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        connection.close()


class _LoadingWindow:
    """The app window, opened transparent on an FSNE page and shown only once that page has painted.

    The loading page and the app page both report their first paint to the
    app port (``/__boot/painted``), naming the window from the URL fragment the
    launcher opened it with. Until this window's paint is reported, the window
    stays transparent, so nothing Edge draws before it (blank frame, address
    title, its own error page) is ever visible. A watcher thread shows the
    window as soon as the paint arrives. ``close`` removes the window whether
    or not it was shown; ``show`` is the last resort once the app is ready.
    """

    def __init__(self, config: RuntimeConfig, browser: EdgeBrowser, before: set[int] | None) -> None:
        self.browser = browser
        self.before = before
        self._config = config
        self.name = secrets.token_hex(8)
        self._lock = threading.Lock()
        self._shown = threading.Event()
        self._stop = threading.Event()
        self._closed = False
        self.window = browser.open_concealed(f"http://{config.host}:{config.port}{config.app_path}#fsne-window={self.name}")
        if self.window is None:
            self._shown.set()  # Not concealed: Edge shows it by itself.
            return
        threading.Thread(target=self._watch, name="fsne-show-window", daemon=True).start()

    def _watch(self) -> None:
        while not self._stop.is_set():
            status = _boot_status(self._config)
            if status is not None and self.name in status["painted"]:
                self._reveal()
                return
            self._stop.wait(0.05)

    def _reveal(self) -> None:
        with self._lock:
            if self._closed or self._shown.is_set() or self.window is None:
                return
            self.browser.reveal(self.window)
            self._shown.set()

    def show(self, wait: float) -> None:
        """The app is ready: wait up to ``wait`` for the page to paint, then show the window anyway."""
        if not self._shown.wait(wait):
            _log(self._config, f"No paint reported by the FSNE page within {wait:.0f}s; showing the window anyway.")
            self._reveal()
        self._stop.set()

    def close(self) -> None:
        """Startup failed: close the window, shown or not, so Edge's error page is never left behind."""
        self._stop.set()
        with self._lock:
            self._closed = True
            if self.window is not None:
                self.browser.close(self.window)


def _open_loading(config: RuntimeConfig, candidate: subprocess.Popen | None) -> _LoadingWindow | None:
    """Open the app window on the loading page as soon as the app port answers.

    Returns None when nothing answered before the backend exited (or within
    30 s); the caller then opens the window after readiness, as before.
    """
    status = None
    deadline = time.monotonic() + 30
    while status is None and time.monotonic() < deadline:
        status = _boot_status(config)
        if status is None:
            if candidate is not None and candidate.poll() is not None:
                return None  # _ready reports why the backend exited.
            time.sleep(0.05)
    if status is None:
        return None
    browser = EdgeBrowser(config)
    return _LoadingWindow(config, browser, browser.snapshot())


def _ready(config: RuntimeConfig, candidate: subprocess.Popen | None, initial: ControlResponse | None,
           tracked: _Candidate | None = None, *, patient: bool = False) -> ControlResponse:
    response = initial
    spawned = candidate is not None
    retry_deadline = time.monotonic() + 30
    # With the loading page on screen, only ask after a long wait.
    notice = time.monotonic() + (120 if patient else 30)
    pipe_gap_error: ContractError | None = None
    while True:
        if pipe_gap_error is not None and time.monotonic() >= retry_deadline:
            raise pipe_gap_error
        if response is not None:
            if tracked is not None and response["pid"] == tracked.process.pid and response["process_created"] == tracked.created:
                tracked.authenticated = True
            if response["state"] == "ready" and response["endpoint"]:
                return response
            if response["state"] in ("failed", "stopped"):
                _raise_failure(config, response)
            if response["state"] == "stopping":
                raise ContractError("stopping", f"FSNE is still stopping: {_describe(response)}. Try again after it exits.")
        if candidate is not None:
            code = candidate.poll()
            if code is not None:
                if code == 75:
                    candidate = None  # Another candidate won; authenticate it below.
                else:
                    raise _candidate_exit_error(config, code)
        if time.monotonic() >= notice:
            if not windows_shell.message("FSNE is still starting. Continue waiting?\n\nLog: " + str(config.log_path), question=True):
                raise ContractError("timeout", "Stopped waiting for FSNE startup; the backend may still be running.", config.log_path)
            notice = time.monotonic() + 30
        time.sleep(0.2)
        if spawned:
            try:
                response = _request(config)
                pipe_gap_error = None
            except ContractError as exc:
                # During our own handoff the record may precede the pipe.
                # Stale is not absence and never causes another spawn.
                pipe_gap = (exc.code == "foreign_instance" and
                            str(exc).startswith("Control pipe is unavailable while the instance lock is held;"))
                code = candidate.poll() if candidate is not None else None
                if (exc.code == "stale_instance" or pipe_gap) and code is not None and code != 75:
                    raise _candidate_exit_error(config, code) from exc
                alive = candidate is not None and code is None
                if not (alive and time.monotonic() < retry_deadline and (exc.code == "stale_instance" or pipe_gap)):
                    raise
                pipe_gap_error = exc if pipe_gap else None
                response = None
        else:
            response = _status(config)


def launcher_log_path(config: RuntimeConfig) -> Path:
    return config.log_path.with_name("launcher.log")


def _log(config: RuntimeConfig, text: str) -> None:
    path = launcher_log_path(config)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as log:
            log.write(text + "\n")
    except OSError:
        logging.getLogger(__name__).exception("Could not write launcher log")


def repair_observed_identity(config: RuntimeConfig, browser: EdgeBrowser, identity: BrowserIdentity) -> None:
    """Pass a verified observed identity to the C7 sole writer after startup."""
    spec = browser.shortcut_spec(config, identity)
    _log(config, f"Observed Edge shortcut identity: {spec.app_id}")
    if importlib.util.find_spec("desktop.registration") is None:
        _log(config, "Shortcut registration helper is not installed; no shortcut was changed.")
        return
    try:
        registration = importlib.import_module("desktop.registration")
        registration.repair_shortcuts(config, spec)
    except Exception as exc:  # noqa: BLE001 - optional C7 failures must not close an open app.
        _log(config, f"Shortcut identity repair failed: {exc}")
        windows_shell.message(f"FSNE opened, but shortcut identity could not be updated. See {launcher_log_path(config)}.")


def _settle_candidate(config: RuntimeConfig, candidate: _Candidate | None) -> str | None:
    if candidate is None or candidate.authenticated or candidate.process.poll() is not None:
        return None
    try:
        candidate.process.wait(timeout=10)
        return None
    except subprocess.TimeoutExpired:
        text = (f"FSNE did not finish starting. A starting FSNE process (PID {candidate.process.pid}) is still running "
                "and will block updates until it exits. If it does not exit, sign out or restart Windows.")
        _log(config, f"Unverified starting candidate PID={candidate.process.pid} created={candidate.created}")
        return text


def open_app(config: RuntimeConfig) -> None:
    locks = create_locks(config)
    candidate = None
    tracked = None
    deferred_error = None
    stray_warning = None
    loading = None
    with locks.maintenance_shared(30):
        response = _status(config)
        if response is None:
            with locks.startup(30):
                response = _status(config)
                if response is None:
                    candidate = _spawn(config)
                    try:
                        created = _candidate_created(candidate)
                    except (OSError, ValueError):
                        created = "unavailable"
                    tracked = _Candidate(candidate, created)
        # Backend needs the startup lock itself: never wait while holding it.
        if os.name == "nt" and (response is None or response["state"] == "starting"):
            try:
                loading = _open_loading(config, candidate)
            except ContractError as exc:
                _log(config, f"Loading window failed ({exc.code}): {exc}")
        if candidate is not None and os.name == "nt" and loading is None:
            threading.Thread(
                target=windows_shell.message,
                args=(
                    "FSNE is starting. You may dismiss this message while it prepares.\n\n"
                    + f"Log: {config.log_path}\nLauncher log: {launcher_log_path(config)}",
                ),
                daemon=True,
            ).start()
        try:
            response = _ready(config, candidate, response, tracked, patient=loading is not None)
        except Exception as exc:  # noqa: BLE001 - settle a spawned candidate on any startup error.
            if loading is not None:
                loading.close()  # The launcher's message is the only thing left on screen.
            warning = _settle_candidate(config, tracked)
            if warning:
                deferred_error = ContractError("startup_failed", warning, config.log_path)
            else:
                deferred_error = exc
            response = None
        else:
            stray_warning = _settle_candidate(config, tracked)
    if deferred_error is not None:
        raise deferred_error
    if response is None:
        raise ContractError("startup_failed", "FSNE readiness was not established.", config.log_path)
    _open_ready(config, response, loading)
    if stray_warning and tracked is not None:
        windows_shell.message(
            f"FSNE opened, but an extra starting FSNE process (PID {tracked.process.pid}) is still running "
            f"and will block updates until it exits. If it does not exit, sign out or restart Windows.\n\n"
            f"Launcher log: {launcher_log_path(config)}"
        )


def _open_ready(config: RuntimeConfig, response: ControlResponse, loading: _LoadingWindow | None = None) -> None:
    instance = _instance(response)
    if not instance.endpoint:
        raise ContractError("startup_failed", "FSNE reported readiness without an endpoint.", config.log_path)
    _log(config, "Startup and maintenance locks released; activation disabled (AUMID excludes port); opening " + instance.endpoint)
    if loading is None and os.name == "nt":
        # A running app page reports its first paint too, so a reopened window is held the same way.
        loading = _open_loading(config, None)
    browser = loading.browser if loading is not None else EdgeBrowser(config)
    try:
        if loading is not None:
            loading.show(15)
            identity = browser.open(instance.endpoint, launched_before=loading.before, launched=True)
        else:
            identity = browser.open(instance.endpoint)
    except IdentityUnavailable as exc:
        _log(config, f"Edge opened; shortcut identity unavailable: {exc}")
        return
    for window in browser.observed_windows:
        _log(config, f"Observed Edge HWND={window.hwnd} PID={window.pid} created={window.created} image={window.executable}")
    if browser.observed_windows:
        window = browser.observed_windows[-1]
        connection = http.client.HTTPConnection(config.host, config.port, timeout=5)
        try:
            connection.request("POST", config.app_path + "api/app/window-ready",
                               json.dumps({"hwnd": window.hwnd, "pid": window.pid, "created": window.created}),
                               {"X-FSNE-Control": instance.nonce, "Content-Type": "application/json"})
            result = connection.getresponse()
            result.read()
            if result.status != 200:
                _log(config, "Desktop readiness could not be confirmed by the backend.")
        except OSError as exc:
            _log(config, f"Desktop readiness notification failed: {exc}")
        finally:
            connection.close()
    repair_observed_identity(config, browser, identity)


def show_status(config: RuntimeConfig) -> None:
    response = _status(config)
    if response is None:
        windows_shell.message(f"No responsive FSNE backend was found.\n\nLog: {config.log_path}")
        return
    windows_shell.message(f"FSNE: {_describe(response)}\nActive operations: {len(response['operations'])}")


def _force(config: RuntimeConfig, expected: tuple[int, str]) -> None:
    _log(config, f"Force confirmation requested for PID={expected[0]} created={expected[1]}")
    if not windows_shell.message(
        "FSNE is not responding or has not exited. Force quit may interrupt publication and lose unsaved page changes. "
        "Force quit the verified FSNE backend?", question=True
    ):
        _log(config, "Force confirmation declined; backend left running.")
        return
    _log(config, f"Force confirmation accepted for PID={expected[0]} created={expected[1]}")
    # A responsive pipe can disconnect a retained connection during the dialog.
    # Reacquire after confirmation and require the exact confirmed (pid, created).
    target = control.locate_force_target(config)
    if target is None:
        windows_shell.message("FSNE has already exited.")
        return
    try:
        if (target.pid, target.process_created) != expected:
            windows_shell.message("FSNE changed while confirming force; nothing was terminated.")
            return
        target.terminate()
        _log(config, f"Force termination sent through retained handle PID={target.pid} created={target.process_created}")
        if target.wait(10):
            windows_shell.message("FSNE has exited.")
        else:
            windows_shell.message("Force quit was requested, but FSNE has not exited yet.")
    finally:
        target.close()


def quit_app(config: RuntimeConfig) -> None:
    try:
        response = _status(config)
    except ContractError as exc:
        if exc.code == "timeout":
            pre = control.locate_force_target(config)
            if pre is None:
                windows_shell.message(f"No responsive FSNE backend was found.\n\nLog: {config.log_path}")
                return
            try:
                expected = (pre.pid, pre.process_created)
            finally:
                pre.close()
            _force(config, expected)
            return
        raise
    if response is None:
        windows_shell.message(f"No responsive FSNE backend was found.\n\nLog: {config.log_path}")
        return
    target = control.locate_force_target(config)
    if target is None:
        windows_shell.message("FSNE has already exited.")
        return
    expected = (response["pid"], response["process_created"])
    timed_out = False
    try:
        if (target.pid, target.process_created) != expected:
            raise ContractError("force_refused", "The backend changed while preparing to quit. Try again.")
        confirmed = False
        if response["operations"]:
            confirmed = windows_shell.message(
                "FSNE has active work. Quit and cancel work that has not entered publication? "
                "Unsaved page changes may be lost.", question=True)
            if not confirmed:
                return
        try:
            result = _request(config, "quit", response["instance_nonce"], confirm=confirmed)
            if not result["accepted"] and result["error"] and result["error"]["code"] == "active_work":
                if not windows_shell.message("Work started while Quit was being prepared. Cancel active work and quit?", question=True):
                    return
                result = _request(config, "quit", response["instance_nonce"], confirm=True)
            if not result["accepted"]:
                _raise_failure(config, result)
        except ContractError as exc:
            if exc.code != "timeout":
                raise
            timed_out = True
        if not timed_out and target.wait(30):
            windows_shell.message("FSNE has exited.")
            return
    finally:
        target.close()
    _force(config, expected)

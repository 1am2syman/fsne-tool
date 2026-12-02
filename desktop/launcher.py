"""Short-lived launcher; private control is the only backend authority."""
from __future__ import annotations

import json
import os
import secrets
import socket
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
_READY_BACKOFF = (0.02, 0.05, 0.1, 0.2)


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


def _loopback_http(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 2.0,
) -> tuple[int, bytes] | None:
    """Minimal raw-socket HTTP/1.0 client for loopback launcher probes (avoids importing http.client/email/ssl)."""
    req_headers = {"Host": f"{host}:{port}", "Connection": "close"}
    if headers:
        req_headers.update(headers)
    if body is not None:
        req_headers.setdefault("Content-Length", str(len(body)))
    head = f"{method} {path} HTTP/1.0\r\n" + "".join(f"{k}: {v}\r\n" for k, v in req_headers.items()) + "\r\n"
    payload = head.encode("ascii") + (body or b"")
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(payload)
            chunks: list[bytes] = []
            while True:
                chunk = sock.recv(8192)
                if not chunk:
                    break
                chunks.append(chunk)
    except OSError:
        return None
    raw = b"".join(chunks)
    header_block, sep, resp_body = raw.partition(b"\r\n\r\n")
    if not sep:
        return None
    status_line = header_block.split(b"\r\n", 1)[0].split(b" ", 2)
    if len(status_line) < 2:
        return None
    try:
        status = int(status_line[1])
    except ValueError:
        return None
    return status, resp_body


def _parse_boot_payload(response: tuple[int, bytes] | None) -> dict | None:
    if response is None or response[0] != 200:
        return None
    try:
        status = json.loads(response[1])
    except ValueError:
        return None
    return status if isinstance(status, dict) and isinstance(status.get("painted"), list) else None


def _boot_status(config: RuntimeConfig) -> dict | None:
    """Read the loading page status from the app port; None while nothing answers."""
    return _parse_boot_payload(_loopback_http(config.host, config.port, "GET", config.app_path + "__boot", timeout=2.0))


_DEFAULT_BOOT_STATUS = _boot_status


def _boot_wait(config: RuntimeConfig, window: str, *, timeout: float = 10.0) -> dict | None:
    """Long-poll /__boot/wait until ``window`` reports paint or timeout expires."""
    path = f"{config.app_path}__boot/wait?window={window}&timeout={timeout:.1f}"
    return _parse_boot_payload(_loopback_http(config.host, config.port, "GET", path, timeout=timeout + 2.0))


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
        use_long_poll = _boot_status is _DEFAULT_BOOT_STATUS
        while not self._stop.is_set():
            status = _boot_wait(self._config, self.name, timeout=10.0) if use_long_poll else _boot_status(self._config)
            if status is not None and self.name in status["painted"]:
                self._reveal()
                return
            if not use_long_poll or status is None:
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
    install_id = getattr(config, "install_id", "")
    if candidate is not None and install_id and os.name == "nt":
        boot_event = windows_shell.open_named_event(windows_shell.boot_event_name(install_id))
        if boot_event is not None:
            try:
                proc_handle = getattr(candidate, "_handle", None)
                outcome = boot_event.wait(30.0, process_handle=int(proc_handle) if proc_handle else None)
                if outcome == "process_exited":
                    return None
            finally:
                boot_event.close()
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
    install_id = getattr(config, "install_id", "")
    ready_event = (
        windows_shell.open_named_event(windows_shell.ready_event_name(install_id))
        if spawned and install_id and os.name == "nt"
        else None
    )
    attempt = 0
    try:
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
            step = _READY_BACKOFF[min(attempt, len(_READY_BACKOFF) - 1)]
            attempt += 1
            if ready_event is not None:
                proc_handle = getattr(candidate, "_handle", None) if candidate is not None else None
                ready_event.wait(step, process_handle=int(proc_handle) if proc_handle else None)
            else:
                time.sleep(step)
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
    finally:
        if ready_event is not None:
            ready_event.close()


def launcher_log_path(config: RuntimeConfig) -> Path:
    return config.log_path.with_name("launcher.log")


def _log(config: RuntimeConfig, text: str) -> None:
    path = launcher_log_path(config)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as log:
            log.write(text + "\n")
    except OSError:
        import logging

        logging.getLogger(__name__).exception("Could not write launcher log")


def _shortcut_identity_cache_path(config: RuntimeConfig) -> Path:
    return config.state_dir / "runtime" / "shortcut-identity.json"


def _shortcut_identity_record(config: RuntimeConfig, identity: BrowserIdentity) -> dict[str, object]:
    return {
        "edge": os.path.normcase(str(identity.executable)),
        "app_id": identity.app_id,
        "checkout": os.path.normcase(str(config.checkout)),
        "pythonw": os.path.normcase(str(config.pythonw)),
        "port": config.port,
    }


def _known_shortcuts_present() -> bool:
    """Fast check without COM that standard Desktop and Start Menu FSNE shortcuts exist."""
    if os.name != "nt":
        return True
    userprofile = os.environ.get("USERPROFILE")
    appdata = os.environ.get("APPDATA")
    if not userprofile or not appdata:
        return False
    desk = Path(userprofile) / "Desktop" / "FSNE.lnk"
    start = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "FSNE.lnk"
    return desk.is_file() and start.is_file()


def _identity_cache_matches(config: RuntimeConfig, record: dict[str, object]) -> bool:
    cache_path = _shortcut_identity_cache_path(config)
    if not cache_path.is_file():
        return False
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return cached == record and _known_shortcuts_present()


def _save_identity_cache(config: RuntimeConfig, record: dict[str, object]) -> None:
    cache_path = _shortcut_identity_cache_path(config)
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        tmp.replace(cache_path)
    except OSError:
        return


def repair_observed_identity(config: RuntimeConfig, browser: EdgeBrowser, identity: BrowserIdentity) -> None:
    """Pass a verified observed identity to the C7 sole writer after startup."""
    spec = browser.shortcut_spec(config, identity)
    _log(config, f"Observed Edge shortcut identity: {spec.app_id}")
    record = _shortcut_identity_record(config, identity)
    if _identity_cache_matches(config, record):
        _log(config, "Shortcut identity unchanged; skipping shortcut scan.")
        return
    import importlib
    import importlib.util

    if importlib.util.find_spec("desktop.registration") is None:
        _log(config, "Shortcut registration helper is not installed; no shortcut was changed.")
        return
    try:
        registration = importlib.import_module("desktop.registration")
        registration.repair_shortcuts(config, spec)
    except Exception as exc:  # noqa: BLE001 - optional C7 failures must not close an open app.
        _log(config, f"Shortcut identity repair failed: {exc}")
        windows_shell.message(f"FSNE opened, but shortcut identity could not be updated. See {launcher_log_path(config)}.")
    else:
        _save_identity_cache(config, record)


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


def _report_window_ready(config: RuntimeConfig, nonce: str, window: windows_shell.Window) -> None:
    payload = json.dumps({"hwnd": window.hwnd, "pid": window.pid, "created": window.created}).encode("utf-8")
    result = _loopback_http(
        config.host,
        config.port,
        "POST",
        config.app_path + "api/app/window-ready",
        body=payload,
        headers={"X-FSNE-Control": nonce, "Content-Type": "application/json"},
        timeout=5.0,
    )
    if result is None:
        _log(config, "Desktop readiness notification failed: connection error")
    elif result[0] != 200:
        _log(config, "Desktop readiness could not be confirmed by the backend.")


def _open_ready(config: RuntimeConfig, response: ControlResponse, loading: _LoadingWindow | None = None) -> None:
    instance = _instance(response)
    if not instance.endpoint:
        raise ContractError("startup_failed", "FSNE reported readiness without an endpoint.", config.log_path)
    _log(config, "Startup and maintenance locks released; activation disabled (AUMID excludes port); opening " + instance.endpoint)
    if loading is None and os.name == "nt":
        # A running app page reports its first paint too, so a reopened window is held the same way.
        loading = _open_loading(config, None)
    browser = loading.browser if loading is not None else EdgeBrowser(config)
    reported = False
    if loading is not None:
        loading.show(15)
        if loading.window is not None:
            _log(config, f"Caught Edge HWND={loading.window.hwnd} PID={loading.window.pid} created={loading.window.created} image={loading.window.executable}")
            _report_window_ready(config, instance.nonce, loading.window)
            reported = True
    try:
        if loading is not None:
            identity = browser.open(instance.endpoint, launched_before=loading.before, launched=True)
        else:
            identity = browser.open(instance.endpoint)
    except IdentityUnavailable as exc:
        _log(config, f"Edge opened; shortcut identity unavailable: {exc}")
        return
    for window in browser.observed_windows:
        _log(config, f"Observed Edge HWND={window.hwnd} PID={window.pid} created={window.created} image={window.executable}")
    if not reported and browser.observed_windows:
        _report_window_ready(config, instance.nonce, browser.observed_windows[-1])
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

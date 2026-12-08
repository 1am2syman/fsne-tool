"""Desktop launcher CLI entry: delegates Windows Open to FSNE.exe; owns Quit/Status via Named Pipe."""
from __future__ import annotations

import os
import secrets
import subprocess
from pathlib import Path

from desktop import control, windows_shell
from desktop.contracts import (
    ContractError,
    ControlResponse,
    RuntimeConfig,
)
from desktop.instance import runtime_config, shell_executable

_PIPE_TIMEOUT = 5.0


def _request(
    config: RuntimeConfig,
    action: str = "status",
    nonce: str = "",
    *,
    confirm: bool = False,
) -> ControlResponse:
    return control.connect(config).request(
        {
            "protocol": 1,
            "request_id": secrets.token_hex(16),
            "product_id": config.product_id,
            "install_id": config.install_id,
            "instance_nonce": nonce,
            "action": action,
            "confirm_active": confirm,
        },
        timeout=_PIPE_TIMEOUT,
    )


def _status(config: RuntimeConfig) -> ControlResponse | None:
    try:
        return _request(config)
    except ContractError as exc:
        if exc.code != "stale_instance":
            raise
        target = control.locate_force_target(config)
        if target is not None:
            target.close()
            raise ContractError(
                "stale_instance",
                "FSNE may still be running but its control channel is unavailable.",
            ) from exc
        return None


def _describe(response: ControlResponse) -> str:
    return response["progress"] or response["state"].capitalize()


def _raise_failure(config: RuntimeConfig, response: ControlResponse) -> None:
    failure = response["error"]
    if failure:
        raise ContractError(
            failure["code"],
            failure["message"],
            Path(failure["log_path"]) if failure["log_path"] else config.log_path,
        )
    raise ContractError("startup_failed", f"FSNE could not start ({_describe(response)}).", config.log_path)


def create_default_state(config: RuntimeConfig) -> Path:
    return runtime_config(config.checkout, "desktop").state_dir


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


def shell_launch_argv(config: RuntimeConfig) -> list[str]:
    """Command line to launch the Rust WebView2 shell (`desktop/windows/FSNE.exe`)."""
    exe = shell_executable(config.checkout)
    argv = [str(exe)]
    if config.port != 8770 or config.state_dir != create_default_state(config):
        argv += ["--state-dir", str(config.state_dir), "--port", str(config.port)]
    return argv


def open_app(config: RuntimeConfig) -> None:
    """Launch the native Rust WebView2 shell (`desktop/windows/FSNE.exe`)."""
    if os.name != "nt":
        raise ContractError("browser_unavailable", "FSNE desktop mode requires Windows.")
    exe = shell_executable(config.checkout)
    if not exe.is_file():
        raise ContractError(
            "startup_failed",
            f"FSNE desktop shell is missing: {exe}. Restore desktop/windows/FSNE.exe or run start-fsne.bat.",
            config.log_path,
        )
    argv = shell_launch_argv(config)
    try:
        subprocess.Popen(
            argv,
            cwd=config.checkout,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError as exc:
        raise ContractError("startup_failed", f"Cannot start FSNE desktop shell: {exc}", config.log_path) from exc
    _log(config, f"Launched native shell: {exe}")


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
        "Force quit the verified FSNE backend?",
        question=True,
    ):
        _log(config, "Force confirmation declined; backend left running.")
        return
    _log(config, f"Force confirmation accepted for PID={expected[0]} created={expected[1]}")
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
                "Unsaved page changes may be lost.",
                question=True,
            )
            if not confirmed:
                return
        try:
            result = _request(config, "quit", response["instance_nonce"], confirm=confirmed)
            if not result["accepted"] and result["error"] and result["error"]["code"] == "active_work":
                if not windows_shell.message(
                    "Work started while Quit was being prepared. Cancel active work and quit?",
                    question=True,
                ):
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

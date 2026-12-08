"""Post-update restart, health verification, and result reporting for Windows updates.

Copied into the private update job directory outside the checkout and executed by
update_helper.bat only AFTER update.bat has exited and released update.lock.
Must use Python's standard library only so it works across any checkout version.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

FAILURE_MESSAGES = {
    "missing_config": "The updater did not receive its configuration. Reopen FSNE and check for updates again.",
    "parent_timeout": "FSNE did not close within two minutes. Wait for publication to finish, then run update.bat.",
    "update_failed": "The update did not finish. Close programs using the FSNE folder, then run update.bat again.",
}

RESTART_TIMEOUT_MESSAGE = (
    "The update was installed, but FSNE did not confirm a successful restart. "
    "Open FSNE from its shortcut or run start-fsne.bat."
)


def write_result(job: Path, status: str, message: str) -> None:
    payload = json.dumps({"status": status, "message": message}, ensure_ascii=True, indent=2)
    (job / "result.json").write_text(payload + "\n", encoding="utf-8")


def _user_interactive() -> bool:
    if os.name != "nt" or os.environ.get("FSNE_NO_DIALOG") == "1":
        return False
    from ctypes import wintypes

    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetProcessWindowStation.restype = wintypes.HANDLE
    station = user.GetProcessWindowStation()
    if not station:
        return False

    class _UserObjectFlags(ctypes.Structure):
        _fields_ = [
            ("fInherit", wintypes.BOOL),
            ("fReserved", wintypes.BOOL),
            ("dwFlags", wintypes.DWORD),
        ]

    flags = _UserObjectFlags()
    user.GetUserObjectInformationW.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    user.GetUserObjectInformationW.restype = wintypes.BOOL
    if not user.GetUserObjectInformationW(station, 1, ctypes.byref(flags), ctypes.sizeof(flags), None):
        return False
    return bool(flags.dwFlags & 0x0001)  # WSF_VISIBLE


def show_warning(title: str, message: str, job: Path) -> None:
    if os.name != "nt" or not _user_interactive():
        return
    from ctypes import wintypes

    user = ctypes.WinDLL("user32", use_last_error=True)
    user.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user.MessageBoxW.restype = ctypes.c_int
    # MB_ICONWARNING (0x30) | MB_SETFOREGROUND (0x10000)
    user.MessageBoxW(None, f"{message}\n\nUpdate logs: {job}", title, 0x10030)


def clean_restart_env(env: dict[str, str]) -> dict[str, str]:
    """Strip updater handoff variables while preserving explicit storage overrides."""
    return {
        key: value
        for key, value in env.items()
        if not key.upper().startswith("FSNE_UPDATE_") and key.upper() != "FSNE_NO_PAUSE"
    }


def is_expected_health(health: object, config: dict) -> bool:
    if not isinstance(health, dict):
        return False
    storage = health.get("storage")
    if not isinstance(storage, dict):
        return False
    if health.get("app") != "fsne":
        return False
    if health.get("build") != config["target"]:
        return False
    if health.get("instance") == config["instance"]:
        return False
    if health.get("state") != "ready":
        return False
    if storage.get("runs_dir") != config["runsDir"]:
        return False
    if storage.get("history_dir") != config["historyDir"]:
        return False
    return not config.get("desktop") or bool(health.get("desktop_ready"))


def wait_for_restart(config: dict, *, timeout: float = 90.0, poll_interval: float = 0.25) -> bool:
    url = f"http://{config['host']}:{config['port']}/fsne/api/app"
    # Bypass corporate system proxies for loopback health polling.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=2) as response:
                if response.status == 200:
                    health = json.loads(response.read().decode("utf-8"))
                    if is_expected_health(health, config):
                        return True
        except (OSError, ValueError, urllib.error.URLError):
            # Startup can briefly refuse connections while the server binds.
            pass
        time.sleep(poll_interval)
    return False


def restart_and_verify(job: Path, config: dict, *, timeout: float = 90.0, poll_interval: float = 0.25) -> None:
    write_result(job, "installed", "Update installed. Restarting FSNE...")
    if config.get("desktop"):
        executable = Path(config["repo"]) / "desktop" / "windows" / "FSNE.exe"
    else:
        executable = Path(config["repo"]) / "runtime" / "windows-x64" / "fsne.exe"
    launch_args = config.get("launchArgs")
    if not isinstance(launch_args, list) or not all(isinstance(arg, str) for arg in launch_args):
        raise RuntimeError("The updater configuration is missing launch arguments.")
    child_env = clean_restart_env(dict(os.environ))
    with (job / "restart.log").open("wb") as out, (job / "restart-errors.log").open("wb") as err:
        subprocess.Popen(
            [str(executable), *launch_args],
            cwd=config["repo"],
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            close_fds=True,
            # CREATE_NO_WINDOW + CREATE_NEW_PROCESS_GROUP survives helper exit.
            creationflags=0x08000200 if os.name == "nt" else 0,
        )
    if not wait_for_restart(config, timeout=timeout, poll_interval=poll_interval):
        raise RuntimeError(RESTART_TIMEOUT_MESSAGE)
    write_result(job, "success", "FSNE updated and restarted successfully.")


def main(argv: list[str] | None = None, *, job: Path | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    job_dir = Path(__file__).resolve().parent if job is None else job
    if args and args[0] == "--failed":
        code = args[1] if len(args) > 1 else "update_failed"
        message = FAILURE_MESSAGES.get(code, FAILURE_MESSAGES["update_failed"])
        write_result(job_dir, "failed", message)
        show_warning("FSNE update needs attention", message, job_dir)
        return 1
    try:
        config = json.loads((job_dir / "config.json").read_text(encoding="utf-8"))
        restart_and_verify(job_dir, config)
        return 0
    except Exception as exc:  # noqa: BLE001 — Surface restart failure in result.json and dialog.
        message = str(exc) or RESTART_TIMEOUT_MESSAGE
        write_result(job_dir, "failed", message)
        show_warning("FSNE restart needs attention", message, job_dir)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

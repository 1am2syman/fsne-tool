"""Consented application shutdown and Windows update handoff.

The helper runs outside the checkout and waits for this process to exit before
invoking a private copy of update.bat. Git may then replace the bundled runtime.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from desktop.contracts import RuntimeConfig

_SHA_HEX = re.compile(r"^[0-9a-f]{40}$")


def _resolve_git_dir(repo: Path) -> Path | None:
    dot_git = repo / ".git"
    if dot_git.is_dir():
        return dot_git
    if not dot_git.is_file():
        return None
    try:
        line = dot_git.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not line.startswith("gitdir:"):
        return None
    raw = line.split(":", 1)[1].strip()
    if not raw:
        return None
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = (repo / candidate).resolve()
    return candidate if candidate.is_dir() else None


def _read_git_head(repo: Path) -> str | None:
    """Resolve HEAD commit SHA purely from .git files without spawning git.exe."""
    git_dir = _resolve_git_dir(repo)
    if git_dir is None:
        return None
    try:
        head_text = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    lower = head_text.lower()
    if _SHA_HEX.match(lower):
        return lower
    if not head_text.startswith("ref:"):
        return None
    ref_name = head_text.split(":", 1)[1].strip()
    if not ref_name or ".." in Path(ref_name).parts:
        return None

    search_dirs = [git_dir]
    commondir_file = git_dir / "commondir"
    if commondir_file.is_file():
        try:
            raw_common = commondir_file.read_text(encoding="utf-8").strip()
        except OSError:
            raw_common = ""
        if raw_common:
            common = Path(raw_common)
            if not common.is_absolute():
                common = (git_dir / common).resolve()
            if common.is_dir() and common != git_dir:
                search_dirs.append(common)

    for base in search_dirs:
        ref_file = base / ref_name
        if ref_file.is_file():
            try:
                sha = ref_file.read_text(encoding="utf-8").strip().lower()
            except OSError:
                continue
            if _SHA_HEX.match(sha):
                return sha

    for base in search_dirs:
        packed = base / "packed-refs"
        if not packed.is_file():
            continue
        try:
            for line in packed.read_text(encoding="utf-8").splitlines():
                if not line or line[0] in ("#", "^"):
                    continue
                parts = line.split(" ", 1)
                if len(parts) == 2 and parts[1].strip() == ref_name:
                    sha = parts[0].strip().lower()
                    if _SHA_HEX.match(sha):
                        return sha
        except OSError:
            continue
    return None


class UpdateError(Exception):
    """An update could not proceed; the running app can display the reason."""


def git(repo: Path, *args: str, timeout: int = 20) -> bytes:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "-c", "gc.auto=0", "-c", "maintenance.auto=false",
             "-c", "core.fsmonitor=false", *args],
            check=False, capture_output=True, env=env, timeout=timeout,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError("Could not run Git. Check that Git for Windows is installed and try again.") from exc
    if result.returncode:
        # Remote URLs and filenames may contain private information.
        raise UpdateError("Could not check the published version. Check the internet connection and that this copy follows a published Git branch.")
    return result.stdout


def checkout_state(repo: Path) -> tuple[str, bool]:
    """Bind approval to HEAD, tracked edits and the contents of untracked files."""
    digest = hashlib.sha256()
    status = git(repo, "status", "--porcelain=v1", "-uall")
    for args in [("rev-parse", "HEAD"), ("diff", "HEAD", "--binary"), ("diff", "--cached", "--binary")]:
        digest.update(git(repo, *args))
        digest.update(b"\0")
    digest.update(status)
    for name in git(repo, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
        if not name:
            continue
        path = repo / os.fsdecode(name)
        digest.update(b"\0" + name + b"\0")
        try:
            if path.is_symlink():
                digest.update(os.fsencode(os.readlink(path)))
            else:
                with path.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
        except OSError as exc:
            raise UpdateError("A changed app file could not be read. Close programs using the app folder, then check again.") from exc
    return digest.hexdigest(), bool(status.strip())


class AppControl:
    """Own one process's consent token and idempotent update handoff."""

    def __init__(self, config: RuntimeConfig, lifecycle, instance: str, runs_dir: Path, history_dir: Path):
        self.config = config
        self.lifecycle = lifecycle
        self.instance = instance
        self.runs_dir = runs_dir
        self.history_dir = history_dir
        self.lock = threading.Lock()
        self.plan: dict | None = None
        self.started = False
        self.page_ready = False
        self.window = None
        self.enabled = os.name == "nt"
        head = _read_git_head(config.checkout)
        if head is not None:
            self.build = head
        else:
            try:
                self.build = git(config.checkout, "rev-parse", "HEAD").decode("ascii").strip()
            except UpdateError:
                self.build = "unknown"

    def set_window(self, body: dict) -> None:
        """Accept only an observed, still-live FSNE.exe WebView2 shell window."""
        from desktop.instance import shell_executable
        from desktop.windows_shell import shell_window, shell_window_class

        hwnd = body.get("hwnd")
        if not isinstance(hwnd, int):
            raise UpdateError("The desktop window is no longer available.")
        window = shell_window(
            hwnd,
            shell_executable(self.config.checkout),
            class_name=shell_window_class(self.config.install_id),
        )
        if window is None or window.pid != body.get("pid") or window.created != body.get("created"):
            raise UpdateError("The desktop window is no longer available.")
        self.window = window

    def desktop_ready(self) -> bool:
        if self.config.mode != "desktop" or not self.page_ready or self.window is None:
            return False
        from desktop.windows_shell import matches_shell_window, shell_window_class

        return matches_shell_window(
            self.window,
            self.window.executable,
            include_hidden=False,
            class_name=shell_window_class(self.config.install_id),
        )

    def close_window(self) -> None:
        if self.window is not None:
            from desktop.windows_shell import (
                close_shell_window,
                shell_exit_message_name,
                shell_window_class,
            )

            close_shell_window(
                self.window,
                exit_message_name=shell_exit_message_name(self.config.install_id),
                class_name=shell_window_class(self.config.install_id),
                include_hidden=True,
            )

    def status(self) -> dict:
        state, _, operations = self.lifecycle.snapshot()
        return {
            "app": "fsne", "instance": self.instance, "build": self.build, "state": state,
            "pid": os.getpid(),
            "updating": self.started, "update_available": self.enabled,
            "revision": self.lifecycle.revision(), "desktop_ready": self.desktop_ready(),
            "operations": [{"kind": op.kind, "phase": op.phase, "progress": op.progress} for op in operations],
            "storage": {"runs_dir": str(self.runs_dir), "history_dir": str(self.history_dir)},
        }

    def _external_data(self) -> None:
        for path in (self.runs_dir, self.history_dir, self.config.state_dir):
            if path.resolve().is_relative_to(self.config.checkout):
                raise UpdateError("Move runs, history and app state outside the app folder before updating. Choose external folders on Storage, then check again.")

    def check(self) -> dict:
        if not self.enabled:
            raise UpdateError("In-app updates require Windows. Update this Git checkout from a terminal and restart FSNE.")
        if not self.lock.acquire(blocking=False):
            raise UpdateError("An update check is already in progress.")
        try:
            if self.started or self.lifecycle.state() != "ready":
                raise UpdateError("FSNE is already stopping or updating.")
            self.plan = None
            self._external_data()
            git(self.config.checkout, "rev-parse", "--verify", "@{u}")
            git(self.config.checkout, "fetch", "--prune", timeout=60)
            target = git(self.config.checkout, "rev-parse", "@{u}").decode("ascii").strip()
            head = git(self.config.checkout, "rev-parse", "HEAD").decode("ascii").strip()
            state, dirty = checkout_state(self.config.checkout)
            self.plan = {"token": secrets.token_urlsafe(24), "target": target, "head": head,
                         "state": state, "backup": dirty, "available": target != head or dirty,
                         "expires": time.monotonic() + 600}
            return {"token": self.plan["token"], "available": self.plan["available"],
                    "backup_required": dirty, "restore_only": head == target,
                    "current": head[:12], "target": target[:12]}
        finally:
            self.lock.release()

    def quit(self, confirm_active: bool) -> None:
        with self.lock:
            self.lifecycle.request_stop(confirm_active=confirm_active)

    def start(self, token: object, backup: object, confirm_active: bool) -> None:
        with self.lock:
            plan = self.plan
            if self.started:
                if plan and isinstance(token, str) and secrets.compare_digest(token, plan["token"]):
                    return
                raise UpdateError("FSNE is already updating.")
            if self.lifecycle.state() != "ready":
                raise UpdateError("FSNE is already stopping.")
            if not plan or not isinstance(token, str) or not secrets.compare_digest(token, plan["token"]) or time.monotonic() > plan["expires"]:
                raise UpdateError("The update check expired. Check for updates again.")
            if not plan["available"]:
                raise UpdateError("FSNE is already up to date.")
            if plan["backup"] and backup is not True:
                raise UpdateError("Choose to back up changed app files before updating.")
            self._external_data()
            if checkout_state(self.config.checkout)[0] != plan["state"]:
                self.plan = None
                raise UpdateError("App files changed since the check. Check for updates again.")
            if not confirm_active:
                raise UpdateError("Confirm cancellation of active work before updating and restarting.")
            self._launch_helper(plan, backup is True)
            self.started = True
            self.lifecycle.request_stop(confirm_active=True)

    def _launch_helper(self, plan: dict, backup: bool) -> None:
        directory = self.config.state_dir / "updates"
        directory.mkdir(parents=True, exist_ok=True)
        job = Path(tempfile.mkdtemp(prefix="update-", dir=directory))
        shutil.copyfile(Path(__file__).with_name("update_helper.bat"), job / "update_helper.bat")
        shutil.copyfile(Path(__file__).with_name("update_finish.py"), job / "finish.py")
        shutil.copyfile(self.config.checkout / "update.bat", job / "update.bat")
        if self.config.mode == "desktop":
            from desktop.instance import runtime_config
            default_state = runtime_config(self.config.checkout, "desktop").state_dir
            if self.config.port != 8770 or self.config.state_dir != default_state:
                launch = ["--state-dir", str(self.config.state_dir), "--port", str(self.config.port)]
            else:
                launch = []
        else:
            launch = ["-B", "start.py", "--state-dir", str(self.config.state_dir),
                      "--host", self.config.host, "--port", str(self.config.port)]
        config = {"repo": str(self.config.checkout), "parent": os.getpid(),
                  "target": plan["target"], "head": plan["head"], "state": plan["state"], "backup": backup,
                  "launchArgs": launch, "commandLine": subprocess.list2cmdline(launch),
                  "desktop": self.config.mode == "desktop",
                  "port": self.config.port, "host": self.config.host, "instance": self.instance,
                  "runsDir": str(self.runs_dir), "historyDir": str(self.history_dir)}
        (job / "config.json").write_text(json.dumps(config, ensure_ascii=True), encoding="utf-8")
        # Resolve Windows Command Prompt directly so a shortcut needs no PATH entry,
        # and avoid PowerShell which corporate group policies may block (WinError 1260).
        cmd = _cmd_executable()
        helper_env = {
            **os.environ,
            "FSNE_UPDATE_ROOT": str(self.config.checkout),
            "FSNE_UPDATE_PARENT": str(os.getpid()),
            "FSNE_UPDATE_PARENT_IMAGE": Path(sys.executable).name,
            "FSNE_UPDATE_TARGET": plan["target"],
            "FSNE_UPDATE_HEAD": plan["head"],
            "FSNE_UPDATE_STATE": plan["state"],
            "FSNE_UPDATE_BACKUP": "1" if backup else "",
            "FSNE_UPDATE_RESULT": str(job / "installed"),
            "FSNE_NO_PAUSE": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never",
        }
        proc = None
        ready = False
        try:
            with (job / "helper.log").open("wb") as log:
                try:
                    proc = subprocess.Popen(
                        [cmd, "/d", "/c", "call", "update_helper.bat"],
                        cwd=job, env=helper_env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                        # CREATE_NO_WINDOW + CREATE_NEW_PROCESS_GROUP survives backend exit.
                        creationflags=0x08000200 if os.name == "nt" else 0,
                    )
                except OSError as exc:
                    log.write(f"Could not start Windows Command Prompt: {exc}\n".encode())
                    raise
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if (job / "ready").exists():
                    ready = True
                    return
                if proc.poll() is not None:
                    break
                time.sleep(0.05)
        except OSError as exc:
            raise UpdateError(f"Could not start the updater: {exc}. FSNE is still open. Update logs: {job}") from exc
        finally:
            # A failed handshake must never leave an armed helper behind for a later Quit.
            if proc is not None and not ready:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=5)
        raise UpdateError(f"The updater did not become ready. FSNE is still open. Update logs: {job}")


def _cmd_executable() -> str:
    if windows := os.environ.get("SYSTEMROOT"):
        return str(Path(windows) / "System32/cmd.exe")
    if comspec := os.environ.get("COMSPEC"):
        return comspec
    return "cmd.exe"


def verify_update() -> None:
    """Short-lived preflight called by update.bat under the maintenance lock."""
    root = Path(os.environ["FSNE_UPDATE_ROOT"])
    if checkout_state(root)[0] != os.environ["FSNE_UPDATE_STATE"]:
        raise UpdateError("App files changed after approval. Reopen FSNE and check for updates again.")


if __name__ == "__main__":
    try:
        verify_update()
    except (UpdateError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from None

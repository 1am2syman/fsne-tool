"""Launch FSNE from a repository checkout using the bundled runtime."""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNTIME_DIR = ROOT / "runtime"
PACKAGES_DIR = ROOT / ".fsne-packages"
LOCK_FILE = ROOT / "uv.lock"
STAMP_NAME = ".deps-stamp"


def _deps_fingerprint(lock_file: Path, python_version: str) -> str:
    digest = hashlib.sha256()
    digest.update(python_version.encode("utf-8"))
    digest.update(b"\0pyc=1\0")
    digest.update(lock_file.read_bytes())
    return digest.hexdigest()


def ensure_packages(
    lock_file: Path = LOCK_FILE,
    packages_dir: Path = PACKAGES_DIR,
    *,
    python_version: str | None = None,
    python_platform: str = "x86_64-pc-windows-msvc",
    child_owner,
    cancel_event=None,
) -> Path:
    """Install locked dependencies from uv.lock into .fsne-packages via uv."""
    if not lock_file.is_file():
        raise RuntimeError(f"Lock file is missing: {lock_file}")
    py_ver = python_version or f"{sys.version_info.major}.{sys.version_info.minor}"
    fingerprint = _deps_fingerprint(lock_file, py_ver)
    stamp = packages_dir / STAMP_NAME
    if stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == fingerprint:
        return packages_dir

    uv = shutil.which("uv")
    if not uv:
        raise RuntimeError(
            "uv is required to install FSNE dependencies. "
            "Install it from https://docs.astral.sh/uv/getting-started/installation/"
        )

    print("Preparing dependencies with uv...", flush=True)
    packages_dir.parent.mkdir(parents=True, exist_ok=True)
    # Use mkdir rather than tempfile.mkdtemp for the published .fsne-packages directory:
    # Python 3.12+ mkdtemp enforces a 0o700 ACL on Windows, which strips inherited user
    # permissions if provisioning ever runs elevated (e.g. admin update.bat) and locks
    # normal desktop sessions out of reading .fsne-packages/.deps-stamp.
    staging = packages_dir.parent / f".fsne-packages-new-{secrets.token_hex(6)}"
    staging.mkdir(exist_ok=False)
    req_dir = Path(tempfile.mkdtemp(prefix=".fsne-req-", dir=packages_dir.parent))
    backup: Path | None = None
    installed = False
    from desktop.contracts import ChildSpec

    env = {**os.environ, "UV_PYTHON_DOWNLOADS": "never", "UV_LINK_MODE": "copy"}

    def run_uv(argv):
        return child_owner.run(
            ChildSpec(argv, lock_file.parent.resolve(), env, stdout="capture", stderr="capture"),
            cancel_event=cancel_event,
        )

    try:
        req_file = req_dir / "requirements.txt"
        export = run_uv(
            [
                uv, "export", "--frozen", "--no-emit-project", "--no-dev",
                "--no-header", "--no-annotate", "--output-file", str(req_file),
            ]
        )
        if export.returncode != 0:
            detail = (export.stderr or export.stdout or b"").decode(errors="replace")[-2000:]
            raise RuntimeError(f"uv export failed: {detail}")

        install = run_uv(
            [
                uv, "pip", "install",
                # The bundled runtime is not registered or necessarily on PATH.
                "--python", sys.executable,
                "--target", str(staging),
                "--python-version", py_ver,
                "--python-platform", python_platform,
                "--no-python-downloads",
                # Copy instead of hardlinking so installs inside OneDrive / cloud-synced
                # folders do not fail with Windows os error 396 (incompatible hardlinks).
                "--link-mode", "copy",
                "--require-hashes",
                "--only-binary", ":all:",
                "--compile-bytecode",
                "-r", str(req_file),
            ]
        )
        if install.returncode != 0:
            detail = (install.stderr or install.stdout or b"").decode(errors="replace")[-2000:]
            raise RuntimeError(f"uv pip install failed: {detail}")

        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Dependency provisioning cancelled")
        (staging / STAMP_NAME).write_text(fingerprint + "\n", encoding="utf-8")
        if packages_dir.exists():
            backup = packages_dir.parent / f".fsne-packages-old-{secrets.token_hex(6)}"
            packages_dir.rename(backup)
        staging.rename(packages_dir)
        installed = True
    except BaseException:
        if backup is not None and backup.exists() and not packages_dir.exists():
            backup.rename(packages_dir)
        raise
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        if req_dir.exists():
            shutil.rmtree(req_dir, ignore_errors=True)
        # If restoration failed, retain the only known-good installation.
        if installed and backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
    return packages_dir


def _using_bundled_runtime() -> bool:
    try:
        return Path(sys.executable).resolve().is_relative_to(RUNTIME_DIR.resolve())
    except OSError:
        return False


def _configure_early_bytecode_cache(argv: list[str]) -> None:
    """Enable external pycache_prefix before importing server modules so -B runs still reuse .pyc."""
    state_dir: Path | None = None
    for idx, arg in enumerate(argv):
        if arg == "--state-dir" and idx + 1 < len(argv):
            candidate = Path(argv[idx + 1])
            if candidate.is_absolute():
                state_dir = candidate
            break
        if arg.startswith("--state-dir="):
            candidate = Path(arg.split("=", 1)[1])
            if candidate.is_absolute():
                state_dir = candidate
            break
    from contextlib import suppress

    with suppress(Exception):
        from desktop.instance import enable_bytecode_cache, runtime_config

        config = runtime_config(ROOT, "server", state_dir=state_dir)
        enable_bytecode_cache(config.state_dir)


def main() -> None:
    bundled = _using_bundled_runtime()
    backend = RUNTIME_DIR / "windows-x64/fsne.exe"
    if sys.platform == "win32" and bundled and Path(sys.executable).resolve() != backend.resolve():
        # An updater copied before the rename can still restart via python.exe.
        # Replace that interpreter before establishing the backend's identity.
        os.execv(str(backend), [str(backend), "-B", str(ROOT / "start.py"), *sys.argv[1:]])

    root_str = str(ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    _configure_early_bytecode_cache(sys.argv[1:])

    from server.__main__ import main as server_main

    server_main(provision=bundled)


if __name__ == "__main__":
    main()

"""Durable run-local publication, recovered under Store.lock before reading.

A journal is the commit point. Staged source files remain immutable until every
replacement and directory entry is durable. Recovery rolls forward idempotently;
it never exposes a half-published run or silently falls back to old metadata.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import stat
import sys
import time
import uuid
from pathlib import Path

from .errors import RunError

JOURNAL = "plan-publication.json"
_IS_WINDOWS = os.name == "nt"
_TRANSIENT_WINERRORS = frozenset({5, 32, 33})
_WINDOWS_LOCK_ATTEMPTS = 20
_STAGE_CLEANUP_ATTEMPTS = 6
_LOG = logging.getLogger(__name__)


def _is_transient_windows_lock(exc: BaseException) -> bool:
    """True for transient Windows sharing/AV/sync locks (never plain POSIX/injected OSError)."""
    if not _IS_WINDOWS or not isinstance(exc, OSError):
        return False
    return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in _TRANSIENT_WINERRORS


def _retry_delay(attempt: int) -> float:
    return min(0.05 * (attempt + 1), 0.5)


def retry_windows_lock(action, *, attempts: int = _WINDOWS_LOCK_ATTEMPTS):
    """Run ``action`` with short progressive retries on transient Windows file locks."""
    for attempt in range(attempts):
        try:
            return action()
        except OSError as exc:
            if not _is_transient_windows_lock(exc) or attempt + 1 >= attempts:
                raise
            time.sleep(_retry_delay(attempt))


def _clear_readonly_if_private(path: Path) -> None:
    """Clear read-only bit on a private non-symlink file so Windows replace/unlink can proceed."""
    try:
        if path.is_symlink() or not path.exists():
            return
        info = path.stat()
        is_dir = stat.S_ISDIR(info.st_mode)
        if (not is_dir and info.st_nlink > 1) or (info.st_mode & stat.S_IWRITE):
            return
        os.chmod(path, info.st_mode | stat.S_IWRITE)
    except OSError:
        return


def replace_path(src: Path, dst: Path, *, attempts: int = _WINDOWS_LOCK_ATTEMPTS) -> None:
    """Atomically replace ``dst`` with ``src``, retrying transient Windows locks."""
    for attempt in range(attempts):
        try:
            src.replace(dst)
            return
        except OSError as exc:
            if not _is_transient_windows_lock(exc) or attempt + 1 >= attempts:
                raise
            _clear_readonly_if_private(dst)
            time.sleep(_retry_delay(attempt))


def unlink_path(path: Path, *, missing_ok: bool = True, attempts: int = _WINDOWS_LOCK_ATTEMPTS) -> None:
    """Remove ``path``, retrying transient Windows locks and clearing private read-only bits."""
    for attempt in range(attempts):
        try:
            path.unlink(missing_ok=missing_ok)
            return
        except OSError as exc:
            if not _is_transient_windows_lock(exc) or attempt + 1 >= attempts:
                raise
            _clear_readonly_if_private(path)
            time.sleep(_retry_delay(attempt))


def cleanup_stage(path: Path, *, attempts: int = _STAGE_CLEANUP_ATTEMPTS) -> None:
    """Best-effort removal of a private temporary/stage directory.

    Retries transient Windows locks and clears read-only attributes on private
    files, but never raises so cleanup cannot mask an upstream error or turn an
    already-committed publication into a failure.
    """
    if not path.exists():
        return

    def handle_error(operation, entry_path, exc) -> None:
        entry = Path(entry_path)
        if isinstance(exc, PermissionError) and not entry.is_symlink():
            try:
                info = entry.stat()
                is_dir = stat.S_ISDIR(info.st_mode)
                if (is_dir or info.st_nlink <= 1) and not (info.st_mode & stat.S_IWRITE):
                    os.chmod(entry, info.st_mode | stat.S_IWRITE)
                    operation(entry_path)
                    return
            except OSError:
                pass
        raise exc

    rmtree_kwargs = (
        {"onexc": handle_error}
        if sys.version_info >= (3, 12)
        else {"onerror": lambda op, p, info: handle_error(op, p, info[1])}
    )
    for attempt in range(attempts):
        if not path.exists():
            return
        try:
            shutil.rmtree(path, **rmtree_kwargs)
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            if not _is_transient_windows_lock(exc) or attempt + 1 >= attempts:
                _LOG.warning("Leftover staging directory could not be removed (%s): %s", path.name, exc)
                return
            time.sleep(_retry_delay(attempt))


def digest(path: Path) -> str:
    def _read_digest() -> str:
        with path.open("rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()

    return retry_windows_lock(_read_digest)


def _copy_sync_digest(source: Path, dest: Path) -> str:
    """Copy ``source`` to ``dest``, compute SHA-256, and flush the active writable handle."""
    hasher = hashlib.sha256()
    with source.open("rb") as src, dest.open("wb") as dst:
        while chunk := src.read(1 << 20):
            dst.write(chunk)
            hasher.update(chunk)
        dst.flush()
        os.fsync(dst.fileno())
    return hasher.hexdigest()


def sync_dir(path: Path) -> None:
    # Windows does not expose directory fsync through the Python CRT. File
    # flushes and same-volume replace are retained there; POSIX syncs entries.
    if not _IS_WINDOWS:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def sync_file(path: Path) -> None:
    """Flush a file's contents to disk on both POSIX and Windows.

    Windows ``FlushFileBuffers`` (behind CRT ``_commit`` / ``os.fsync``)
    requires ``GENERIC_WRITE``, so opening ``rb`` fails with ``EBADF``.
    Opening ``r+b`` uses the same writable-handle path across platforms without
    modifying file contents, retrying transient Windows AV/sync read locks.
    """
    if not _IS_WINDOWS:
        try:
            with path.open("r+b") as handle:
                os.fsync(handle.fileno())
        except PermissionError:
            with path.open("rb") as handle:
                os.fsync(handle.fileno())
        return

    def _flush_windows() -> None:
        try:
            with path.open("r+b") as handle:
                os.fsync(handle.fileno())
            return
        except PermissionError:
            mode = path.stat().st_mode
            if mode & stat.S_IWRITE:
                raise
            os.chmod(path, mode | stat.S_IWRITE)
            try:
                with path.open("r+b") as handle:
                    os.fsync(handle.fileno())
            finally:
                os.chmod(path, mode)

    retry_windows_lock(_flush_windows)


def sync_tree(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_file():
            sync_file(path)
    for path in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        sync_dir(path)
    sync_dir(root)


def atomic_json(path: Path, value: dict) -> None:
    temp = path.with_name(path.name + ".tmp")

    def _write_temp() -> None:
        if _IS_WINDOWS:
            _clear_readonly_if_private(temp)
        with temp.open("w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, allow_nan=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())

    retry_windows_lock(_write_temp)
    replace_path(temp, path)
    sync_dir(path.parent)


def preserve_revision(run: Path, revision: str, names: list[str]) -> None:
    """Keep the complete previous accepted bundle, not merely its labels."""
    root = run / "revisions"
    root.mkdir(exist_ok=True)
    target = root / revision
    if target.exists():
        # Revision IDs are content-bound, and a completed directory is immutable.
        return
    stage = root / (".staging-" + uuid.uuid4().hex)
    stage.mkdir()
    try:
        manifest = {}
        for name in names:
            source = run / name
            if source.is_file():
                dest = stage / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                # Copy, hash, and fsync on one active writable handle so we never
                # re-read large files or reopen them r+b against AV/sync scanners.
                manifest[name] = _copy_sync_digest(source, dest)
        atomic_json(stage / "manifest.json", {"revision": revision, "files": manifest})
        for path in sorted((p for p in stage.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            sync_dir(path)
        sync_dir(stage)
        replace_path(stage, target)
        sync_dir(root)
        sync_dir(run)
    finally:
        cleanup_stage(stage)


def recover(run: Path) -> None:
    """Caller holds Store.lock. Failure leaves the journal and denies readers."""
    journal = run / JOURNAL
    if not journal.exists():
        return
    try:
        record = json.loads(journal.read_text())
        stage = run / record["stage"]
        if stage.parent != run or not stage.name.startswith(".plan-stage-"):
            raise ValueError("invalid publication stage")
        for name, expected in record["files"].items():
            relative = Path(name)
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("invalid publication target")
            target = run / relative
            if expected is None:
                unlink_path(target, missing_ok=True)
                sync_dir(target.parent)
                continue
            source = stage / relative
            if digest(source) != expected:
                raise ValueError("staged publication digest differs")
            if target.is_file() and digest(target) == expected:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".publishing")

            def _stage_copy(src_path: Path = source, tmp_path: Path = temporary) -> None:
                if _IS_WINDOWS:
                    _clear_readonly_if_private(tmp_path)
                with src_path.open("rb") as src, tmp_path.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                    dst.flush()
                    os.fsync(dst.fileno())

            retry_windows_lock(_stage_copy)
            replace_path(temporary, target)
            sync_dir(target.parent)
        sync_dir(run)
        unlink_path(journal, missing_ok=False)
        sync_dir(run)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RunError("Run publication is temporarily unavailable; recovery must complete before reading") from exc
    # No journal references these files now. Leftover stages after a crash here
    # are harmless and are deliberately not mistaken for committed candidates.
    cleanup_stage(stage)


def publish(run: Path, stage: Path, names: list[str], *, previous_revision: str, operation=None) -> None:
    """Commit an already validated complete candidate under Store.lock.

    Missing staged targets mean deliberate deletion. Metadata is ordered last.
    Once journal writing begins this operation is noncancelable. The caller may
    delete stage only if no journal exists (including failures before commit).
    """
    if (run / JOURNAL).exists():
        raise RunError("Recover the previous publication before publishing")
    files = {name: digest(stage / name) if (stage / name).is_file() else None for name in names}
    preserve_revision(run, previous_revision, list(dict.fromkeys([
        *names, "accepted-plan.xlsx", "output/inferred_report.parquet", "plan_notes.json",
    ])))
    sync_tree(stage)
    sync_dir(run)
    if operation is not None:
        operation.enter_publication()
    atomic_json(run / JOURNAL, {"version": 1, "stage": stage.name, "files": files})
    recover(run)

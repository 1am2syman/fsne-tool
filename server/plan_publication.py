"""Durable run-local publication, recovered under Store.lock before reading.

A journal is the commit point. Staged source files remain immutable until every
replacement and directory entry is durable. Recovery rolls forward idempotently;
it never exposes a half-published run or silently falls back to old metadata.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import uuid
from pathlib import Path

from .errors import RunError

JOURNAL = "plan-publication.json"
_IS_WINDOWS = os.name == "nt"


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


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
    modifying file contents.
    """
    try:
        with path.open("r+b") as handle:
            os.fsync(handle.fileno())
        return
    except PermissionError:
        if not _IS_WINDOWS:
            with path.open("rb") as handle:
                os.fsync(handle.fileno())
            return
        mode = path.stat().st_mode
        if mode & stat.S_IWRITE:
            raise
        os.chmod(path, mode | stat.S_IWRITE)
        try:
            with path.open("r+b") as handle:
                os.fsync(handle.fileno())
        finally:
            os.chmod(path, mode)


def sync_tree(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_file():
            sync_file(path)
    for path in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        sync_dir(path)
    sync_dir(root)


def atomic_json(path: Path, value: dict) -> None:
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, allow_nan=False, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    temp.replace(path)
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
                shutil.copyfile(source, dest)
                manifest[name] = digest(dest)
        atomic_json(stage / "manifest.json", {"revision": revision, "files": manifest})
        sync_tree(stage)
        stage.replace(target)
        sync_dir(root)
        sync_dir(run)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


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
                target.unlink(missing_ok=True)
                sync_dir(target.parent)
                continue
            source = stage / relative
            if digest(source) != expected:
                raise ValueError("staged publication digest differs")
            if target.is_file() and digest(target) == expected:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".publishing")
            with source.open("rb") as src, temporary.open("wb") as dst:
                shutil.copyfileobj(src, dst)
                dst.flush()
                os.fsync(dst.fileno())
            temporary.replace(target)
            sync_dir(target.parent)
        sync_dir(run)
        journal.unlink()
        sync_dir(run)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RunError("Run publication is temporarily unavailable; recovery must complete before reading") from exc
    # No journal references these files now. Leftover stages after a crash here
    # are harmless and are deliberately not mistaken for committed candidates.
    shutil.rmtree(stage, ignore_errors=True)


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

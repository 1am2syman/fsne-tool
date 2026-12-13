"""Regenerate one settled month's Parquet record from its Excel workbook.

This is the only history-inspection path that writes. It targets the shared
history folder or one run's frozen history, needs the exact Excel and Parquet
bytes the user reviewed, keeps a timestamped backup of the replaced Parquet and
publishes with one atomic rename. Nothing derived from the record (a run's
built report, other runs' copies) is recalculated.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import polars as pl

from src.io import EXCEL_SUFFIXES
from src.saved_reports import _REPAIR_LOCK, publication_scope

from .history_inspector import KEY, _key_issues, _read, _record_path, file_sha256
from .runs import RunError


def _refuse_if_busy(store) -> None:
    pipeline = any(op.kind == "pipeline" for op in store.lifecycle.operations())
    if store.is_busy() or store._job_operations or pipeline:
        raise RunError("Wait for the active run to finish or cancel it before regenerating history.")


def regenerate(store, name: str, *, excel_sha256: str, parquet_sha256: str | None,
               run_id: str | None = None) -> dict:
    """Replace ``<month>.parquet`` with the values in ``<month>.xlsx``.

    The hashes are those shown by the comparison the user confirmed. If either
    file changed since, nothing is written.
    """
    if run_id:
        store.get(run_id, include_classification=False)  # Unknown runs fail before any path is built.
    root = store.path(run_id) / "history" if run_id else store.history_dir
    excel_path = _record_path(root, name)
    if excel_path.suffix.lower() not in EXCEL_SUFFIXES:
        raise RunError("Choose the Excel workbook to regenerate from")
    if not excel_path.is_file():
        raise RunError("History workbook no longer exists. Refresh the file list.")
    parquet = excel_path.with_suffix(".parquet")
    with store.lock, _REPAIR_LOCK:
        _refuse_if_busy(store)
        frame, meta = _read(excel_path)
        if meta["file_sha256"] != excel_sha256:
            raise RunError("The Excel workbook changed since it was reviewed. Check again.")
        old_hash = file_sha256(parquet) if parquet.is_file() else None
        if old_hash != parquet_sha256:
            raise RunError("The Parquet changed since it was reviewed. Check again.")
        if not frame.height:
            raise RunError("The Excel workbook has no rows; nothing to regenerate from.")
        keys = _key_issues(frame)
        if any(keys.values()):
            raise RunError("Excel batch keys are missing, blank or duplicated. Fix the workbook first.")
        if "report_date" not in frame.columns or frame["report_date"].null_count() == frame.height:
            raise RunError("Excel has no report_date values; it is not a saved report.")
        with tempfile.TemporaryDirectory(prefix=".history-regen-", dir=root) as directory:
            staged = Path(directory) / "record.parquet"
            frame.write_parquet(staged)
            if not pl.read_parquet(staged).equals(frame):
                raise RunError("The regenerated Parquet did not match the Excel after writing. Nothing was replaced.")
            backup = None
            with publication_scope():
                if old_hash is not None:
                    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
                    backup = parquet.with_name(f"{parquet.name}.bak-{stamp}")
                    shutil.copy2(parquet, backup)
                    if file_sha256(backup) != old_hash:
                        backup.unlink(missing_ok=True)
                        raise RunError("Could not back up the existing Parquet. Nothing was replaced.")
                os.replace(staged, parquet)
    return {"status": "regenerated", "file": excel_path.relative_to(root).as_posix(),
            "rows": frame.height, "columns": frame.width, "key": KEY,
            "excel_sha256": meta["file_sha256"], "previous_parquet_sha256": old_hash,
            "parquet_sha256": file_sha256(parquet),
            "backup": backup.name if backup else None, "run": run_id}

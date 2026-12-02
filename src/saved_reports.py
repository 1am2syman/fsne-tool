"""Reuse frozen Parquet records and repair Excel-only history on first use."""
from __future__ import annotations

import contextlib
import contextvars
import shutil
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import polars as pl

_REPAIR_LOCK = threading.Lock()
_PUBLICATION = contextvars.ContextVar("saved_report_publication", default=None)


@contextlib.contextmanager
def publication_hook(factory):
    """Install an optional per-context publication boundary for lazy caches."""
    token = _PUBLICATION.set(factory)
    try:
        yield
    finally:
        _PUBLICATION.reset(token)


def publication_scope():
    factory = _PUBLICATION.get()
    return factory() if factory is not None else contextlib.nullcontext()


def _parquet_record(path: Path) -> Path:
    """Cache a complete workbook once; never replace an existing record.

    Stage the write beside the workbook so a failed conversion cannot publish a
    partial Parquet. The lock shares first-use repairs across concurrent readers
    in the app process. Saving the cache requires a writable history directory.
    """
    parquet = path.with_suffix(".parquet")
    if parquet.is_file():
        return parquet
    with _REPAIR_LOCK:
        if not parquet.is_file():
            import polars as pl

            frame = pl.read_excel(path.read_bytes(), sheet_id=1, infer_schema_length=0)
            with tempfile.TemporaryDirectory(prefix=".history-parquet-", dir=path.parent) as directory:
                staged = Path(directory) / "record.parquet"
                frame.write_parquet(staged)
                # Another publisher may have supplied the authoritative record
                # while Excel was being parsed. Keep that record when present.
                with publication_scope():
                    if not parquet.is_file():
                        staged.replace(parquet)
    return parquet


def read_saved_report(path: Path, *, columns: list[str] | None = None) -> pl.DataFrame:
    """Read Parquet, persisting the full Excel fallback even for projected reads."""
    import polars as pl

    return pl.read_parquet(_parquet_record(path), columns=columns)


def canonical_history_sources(paths: list[Path]) -> list[tuple[Path, list]]:
    """Read each complete dated snapshot once, rejecting conflicting copies.

    Inspect only dates for ordinary unique sources. Load full rows only when two
    files claim the same snapshot; row order and date storage types are immaterial.
    Duplicated rows inside one complete snapshot remain part of that snapshot.
    """
    import polars as pl

    from .io import date as parse_date

    owners: dict = {}
    result = []

    def snapshot(path, date):
        frame = read_saved_report(path).with_columns(parse_date("report_date"))
        return frame.filter(pl.col("report_date") == date).select(sorted(frame.columns)).sort(sorted(frame.columns))

    for path in paths:
        dates = read_saved_report(path, columns=["report_date"]).select(parse_date("report_date"))["report_date"].drop_nulls().unique().sort().to_list()
        accepted = []
        for date in dates:
            if date in owners:
                previous = snapshot(owners[date], date)
                current = snapshot(path, date)
                if not previous.equals(current):
                    raise ValueError(f"Conflicting saved reports for {date}; keep one complete snapshot")
            else:
                owners[date] = path
                accepted.append(date)
        if accepted:
            result.append((path, accepted))
    return result


def copy_saved_report(source: Path, target: Path) -> None:
    """Repair the shared record first, then freeze both formats in a run."""
    parquet = _parquet_record(source)
    shutil.copyfile(source, target)
    shutil.copyfile(parquet, target.with_suffix(".parquet"))

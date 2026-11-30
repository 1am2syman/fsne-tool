"""Read-only inspection of the records selected by the history reader.

File SHA-256 identifies the exact bytes inspected. Content SHA-256 v1 compares
column names and canonical values, independent of row/column order. Numeric
report measures ignore numeric spelling (1 versus 1.0); identifiers, free text,
whitespace and nulls remain distinct. Midnight report/expiry dates use ISO days.
Never call the repairing saved-report reader from this diagnostic boundary.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import polars as pl

from src.io import EXCEL_SUFFIXES

from .runs import RunError

KEY = "batch_index"
IDS = {KEY, "parent_material_code", "Material Code", "Batch code"}
DATES = {"report_date", "Expiry Date"}
MEASURE = re.compile(r"(?:_kl|_bdt|_sales|_days|_rate|_pct|_%)$|^(?:doh|avg_sec_m|rsl_days)$")


def _record_path(root: Path, name: str) -> Path:
    relative = Path(name)
    if not name or relative.is_absolute() or ".." in relative.parts or "\\" in name:
        raise RunError("Choose a history file from the list")
    path = root / relative
    if not path.resolve().is_relative_to(root.resolve()):
        raise RunError("History file resolves outside the selected folder")
    if path.suffix.lower() not in EXCEL_SUFFIXES | {".parquet"} or path.name.startswith("~$"):
        raise RunError("Choose an Excel or Parquet history file")
    return path


def catalog(root: Path) -> dict:
    """List pairs without parsing Excel or creating a missing Parquet."""
    records = []
    candidates = sorted(p for p in root.rglob("*") if p.is_file()
                        and p.suffix.lower() in EXCEL_SUFFIXES | {".parquet"}
                        and not any(part.startswith(".") for part in p.relative_to(root).parts)
                        and not p.name.startswith("~$"))
    workbooks = {p.with_suffix("") for p in candidates if p.suffix.lower() in EXCEL_SUFFIXES}
    for path in candidates:
        if path.suffix.lower() == ".parquet" and path.with_suffix("") in workbooks:
            continue
        name = path.relative_to(root).as_posix()
        parquet = path.with_suffix(".parquet")
        excel = path if path.suffix.lower() in EXCEL_SUFFIXES else None
        records.append({"id": name, "name": name,
                        "excel": bool(excel and excel.is_file()), "parquet": parquet.is_file(),
                        "loaded_format": "Parquet" if parquet.is_file() else "Excel fallback",
                        "parquet_bytes": parquet.stat().st_size if parquet.is_file() else None})
    return {"path": str(root), "records": records}


def _stamp(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def _read(path: Path) -> tuple[pl.DataFrame, dict]:
    before = _stamp(path)
    raw = path.read_bytes()
    try:
        frame = (pl.read_parquet(io.BytesIO(raw)) if path.suffix.lower() == ".parquet"
                 else pl.read_excel(raw, sheet_id=1, infer_schema_length=0))
    except Exception as exc:  # Parser errors belong in the diagnostic response.
        raise RunError(f"Could not read {path.name}: {type(exc).__name__}") from exc
    if _stamp(path) != before:
        raise RunError("History changed during inspection. Check again.")
    return frame, {"path": str(path), "file_sha256": hashlib.sha256(raw).hexdigest(),
                   "bytes": len(raw), "rows": frame.height, "columns": frame.width,
                   "schema": [{"name": c, "type": str(t), "nulls": frame[c].null_count()}
                              for c, t in frame.schema.items()]}


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        number = Decimal(value)
        return number if number.is_finite() else None
    except InvalidOperation:
        return None


def _text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)
    return str(value)


def _canonical(frame: pl.DataFrame, numbers: set[str]) -> pl.DataFrame:
    columns = {}
    for c in frame.columns:
        values = []
        for value in frame[c].to_list():
            text = _text(value)
            if text is not None and c in numbers:
                number = _decimal(text)
                if number is not None:
                    text = format(number, "f")
                    if "." in text:
                        text = text.rstrip("0").rstrip(".")
                    if number == 0:
                        text = "0"
            if c in DATES and text is not None:
                text = re.sub(r"[ T]00:00:00(?:\.0+)?$", "", text)
            values.append(text)
        columns[c] = pl.Series(c, values, dtype=pl.String)
    return pl.DataFrame(columns)


def _fingerprint(frame: pl.DataFrame) -> str:
    names = sorted(frame.columns)
    ordered = frame.select(names).sort(names, nulls_last=False) if names else frame
    digest = hashlib.sha256(b"FSNE-content-v1\n")
    digest.update(json.dumps(names, ensure_ascii=False, separators=(",", ":")).encode())
    for row in ordered.iter_rows():
        digest.update(b"\n")
        digest.update(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode())
    return digest.hexdigest()


def _key_issues(frame: pl.DataFrame) -> dict:
    if KEY not in frame.columns:
        return {"missing_column": True, "nulls": 0, "duplicates": 0}
    keys = frame[KEY]
    return {"missing_column": False, "nulls": int(keys.is_null().sum()) + int((keys == "").sum()),
            "duplicates": keys.is_duplicated().sum()}


def _scope(frame: pl.DataFrame, town: str, sku: str) -> pl.DataFrame:
    if town:
        if "Town" not in frame.columns:
            return frame.clear()
        frame = frame.filter(pl.col("Town").str.to_lowercase() == town.lower())
    if sku:
        cols = [c for c in ("Material Code", "parent_material_code") if c in frame.columns]
        if not cols:
            return frame.clear()
        frame = frame.filter(pl.any_horizontal(pl.col(c) == sku for c in cols))
    return frame


def _dates(frame: pl.DataFrame) -> list[str]:
    return sorted(frame["report_date"].drop_nulls().unique().to_list()) if "report_date" in frame.columns else []


def _page(rows: list[dict], offset: int, limit: int, query: str) -> dict:
    tokens = query.lower().split()
    if tokens:
        rows = [r for r in rows if all(t in " ".join(str(v) for v in r.values()).lower() for t in tokens)]
    return {"total": len(rows), "offset": offset, "limit": limit, "rows": rows[offset:offset + limit]}


def compare(root: Path, name: str, *, town: str = "", sku: str = "", query: str = "",
            offset: int = 0, limit: int = 50) -> dict:
    """Compare all keyed cells; page only the details, never the analytics."""
    path = _record_path(root, name)
    if path.suffix.lower() == ".parquet":
        return {"status": "missing_excel", "message": "No Excel counterpart. This Parquet can still be explored."}
    parquet = _record_path(root, path.with_suffix(".parquet").relative_to(root).as_posix())
    if not path.is_file():
        raise RunError("History workbook no longer exists. Refresh the file list.")
    if not parquet.is_file():
        return {"status": "missing_parquet", "excel_file_sha256": file_sha256(path), "parquet_file_sha256": None,
                "message": "Excel fallback is selected; no Parquet exists. Inspection does not create one."}
    stamps = (_stamp(path), _stamp(parquet))
    excel, em = _read(path)
    try:
        saved, pm = _read(parquet)
    except RunError as exc:
        if "Could not read" not in str(exc):
            raise
        return {"status": "unreadable_parquet", "excel_file_sha256": em["file_sha256"],
                "parquet_file_sha256": file_sha256(parquet),
                "message": f"The loaded Parquet cannot be read. {exc}"}
    numbers = {c for f in (excel, saved) for c, dtype in f.schema.items()
               if c not in IDS and (dtype.is_numeric() or MEASURE.search(c))}
    e, p = _canonical(excel, numbers), _canonical(saved, numbers)
    for frame, meta in ((e, em), (p, pm)):
        meta["content_sha256"] = _fingerprint(frame)
        meta["report_dates"] = _dates(frame)
        meta["key_issues"] = _key_issues(frame)
    result = {"excel": em, "parquet": pm, "fingerprint_version": "FSNE-content-v1",
              "loaded_format": "Parquet", "same_content": em["content_sha256"] == pm["content_sha256"],
              "same_schema": excel.schema == saved.schema,
              "same_column_order": e.columns == p.columns,
              "row_order_matches": KEY in e.columns and KEY in p.columns and e[KEY].equals(p[KEY]),
              "excel_only_columns": [c for c in e.columns if c not in p.columns],
              "parquet_only_columns": [c for c in p.columns if c not in e.columns],
              "scope": {"town": town, "sku": sku}}
    result.update(excel_file_sha256=em["file_sha256"], parquet_file_sha256=pm["file_sha256"])
    if any(any(meta["key_issues"].values()) for meta in (em, pm)):
        result.update(status="invalid_keys", message="Batch keys are missing, blank or duplicated. A unique batch comparison cannot be confirmed.")
    else:
        result.update(_compare_rows(_scope(e, town, sku), _scope(p, town, sku), query, offset, limit))
        result["status"] = "match" if result["same_content"] else "different"
        if town or sku:
            result["scope_match"] = not (result["changed_cells"] or result["excel_only_count"] or result["parquet_only_count"]
                                         or result["excel_only_columns"] or result["parquet_only_columns"])
    if (_stamp(path), _stamp(parquet)) != stamps:
        raise RunError("History changed during inspection. Check again.")
    return result


def _compare_rows(e: pl.DataFrame, p: pl.DataFrame, query: str, offset: int, limit: int) -> dict:
    erows = {r[KEY]: r for r in e.to_dicts()}
    prows = {r[KEY]: r for r in p.to_dicts()}
    common = sorted(erows.keys() & prows.keys())
    excel_only, parquet_only = sorted(erows.keys() - prows.keys()), sorted(prows.keys() - erows.keys())
    changes, columns, changed_keys = [], [], set()
    for c in e.columns:
        if c == KEY or c not in p.columns:
            continue
        count, max_delta = 0, None
        for key in common:
            ev, pv = erows[key][c], prows[key][c]
            if ev == pv:
                continue
            count += 1
            changed_keys.add(key)
            en, pn = _decimal(ev), _decimal(pv)
            delta = pn - en if en is not None and pn is not None else None
            if delta is not None:
                max_delta = max(max_delta or Decimal(0), abs(delta))
            changes.append({KEY: key, "Town": erows[key].get("Town"),
                            "Material Code": erows[key].get("Material Code"), "column": c,
                            "excel": ev, "parquet": pv, "parquet_minus_excel": str(delta) if delta is not None else None})
        if not count:
            continue
        analytics = {"column": c, "changed": count, "max_absolute_delta": str(max_delta) if max_delta is not None else None}
        if c.endswith(("_kl", "_bdt", "_sales")):
            totals = []
            for f in (e, p):
                nums = [_decimal(v) for v in f[c].drop_nulls()]
                totals.append(sum((v for v in nums if v is not None), Decimal(0)) if all(v is not None for v in nums) else None)
            analytics.update(excel_total=str(totals[0]) if totals[0] is not None else None,
                             parquet_total=str(totals[1]) if totals[1] is not None else None,
                             total_delta=str(totals[1] - totals[0]) if totals[0] is not None and totals[1] is not None else None)
        columns.append(analytics)
    missing = [{KEY: k, "source": "Excel only", **{c: erows[k].get(c) for c in ("Town", "Material Code")}} for k in excel_only]
    missing += [{KEY: k, "source": "Parquet only", **{c: prows[k].get(c) for c in ("Town", "Material Code")}} for k in parquet_only]
    return {"matched_batches": len(common), "changed_batches": len(changed_keys), "changed_cells": len(changes),
            "excel_only_count": len(excel_only), "parquet_only_count": len(parquet_only),
            "column_differences": columns, "differences": _page(changes, offset, limit, query),
            "missing_batches": _page(missing, offset, limit, query)}


def explore(root: Path, name: str, *, town: str = "", sku: str = "", query: str = "",
            offset: int = 0, limit: int = 50, columns: list[str] | None = None) -> dict:
    path = _record_path(root, name).with_suffix(".parquet")
    _record_path(root, path.relative_to(root).as_posix())
    if not path.is_file():
        raise RunError("No Parquet exists for this record. Choose a record with Parquet.")
    frame, meta = _read(path)
    display = pl.DataFrame({c: pl.Series(c, [_text(v) for v in frame[c].to_list()], dtype=pl.String) for c in frame.columns})
    meta["report_dates"] = _dates(display)
    filtered = _scope(display, town, sku)
    for token in query.lower().split():
        filtered = filtered.filter(pl.any_horizontal(pl.col(c).str.to_lowercase().str.contains(token, literal=True).fill_null(False)
                                                     for c in filtered.columns))
    if columns:
        if any(c not in frame.columns for c in columns):
            raise RunError("Unknown column. Reload this record's schema.")
        filtered = filtered.select(columns)
    return {"file": meta, "total": filtered.height, "offset": offset, "limit": limit,
            "columns": filtered.columns, "rows": filtered.slice(offset, limit).to_dicts()}

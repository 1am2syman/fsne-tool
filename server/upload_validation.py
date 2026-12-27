"""Row-level upload validation and user-vs-developer remediation guidance.

Every failure carries ``guidance`` with an explicit ``audience``:

- ``"user"``: problems the user can resolve directly (missing/blank cells,
  invalid formats, wrong month, duplicate batches, locked files, disk space,
  history issues). Shown with exact locations and concrete fix steps.
- ``"developer"``: unexpected internal or application errors that the user
  cannot fix by editing their files. Shown with a concise technical reference
  and a direct prompt to share the FSNE diagnostic log with the developer.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .errors import RunError
from .meta import previous_month

SECONDARY_COLUMNS = (
    "area_name (city)",
    "parent_material_code",
    "material_code",
    "BATCH_NBR",
    "Month-Year",
    "sec_vol_kl_mth (billwise)",
)
HIERARCHY_COLUMNS = (
    "material_code",
    "material_desc",
    "volume",
    "parent_material_code",
)
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_YM_RE = re.compile(r"^(\d{4})-(\d{2})$")


def _format_row_ranges(rows: list[int], *, max_spans: int = 3) -> str:
    """Format 1-based Excel/CSV row numbers into concise ranges (e.g. 'rows 7–667')."""
    ordered = sorted({int(r) for r in rows if r is not None and int(r) > 0})
    if not ordered:
        return ""
    spans: list[tuple[int, int]] = []
    start = end = ordered[0]
    for row in ordered[1:]:
        if row == end + 1:
            end = row
        else:
            spans.append((start, end))
            start = end = row
    spans.append((start, end))

    shown = spans[:max_spans]
    covered = sum(b - a + 1 for a, b in shown)
    parts = [f"{a:,}" if a == b else f"{a:,}–{b:,}" for a, b in shown]
    prefix = "row" if len(ordered) == 1 else "rows"
    extra = len(ordered) - covered
    suffix = f" (+{extra:,} more)" if extra > 0 else ""
    return f"{prefix} {', '.join(parts)}{suffix}"


def _sample_values(series, *, limit: int = 3) -> list[str]:
    samples: list[str] = []
    seen: set[str] = set()
    for val in series.to_list():
        if val is None:
            continue
        text = str(val).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        samples.append(text[:40] + ("…" if len(text) > 40 else ""))
        if len(samples) >= limit:
            break
    return samples


def _month_label(ym: str) -> str:
    match = _YM_RE.fullmatch(ym or "")
    if not match:
        return ym
    year, month = int(match.group(1)), int(match.group(2))
    if 1 <= month <= 12:
        return f"{_MONTH_NAMES[month - 1]} {year}"
    return ym


def _next_month(ym: str) -> str | None:
    match = _YM_RE.fullmatch(ym or "")
    if not match:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        return None
    if month == 12:
        return f"{year + 1:04d}-01"
    return f"{year:04d}-{month + 1:02d}"


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    noun = plural or f"{singular}s"
    return f"{count:,} {singular if count == 1 else noun}"


def make_guidance(
    slot: str | None,
    code: str,
    title: str,
    summary: str,
    steps: list[str],
    *,
    audience: str = "user",
    short: str | None = None,
    location: dict[str, Any] | None = None,
    technical: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "audience": audience,
        "slot": slot,
        "code": code,
        "title": title,
        "summary": summary,
        "steps": [step for step in steps if step],
    }
    if short:
        out["short"] = short
    if location:
        clean = {k: v for k, v in location.items() if v is not None and v != ""}
        if clean:
            out["location"] = clean
    if technical:
        clean_tech = {k: v for k, v in technical.items() if v is not None and v != ""}
        if clean_tech:
            out["technical"] = clean_tech
    return out


def developer_guidance(
    title: str,
    detail: str,
    *,
    step: str | None = None,
    request_id: str | None = None,
    code: str = "unexpected_error",
) -> dict[str, Any]:
    """Structured guidance for unexpected internal errors outside user control."""
    return make_guidance(
        None,
        code,
        title,
        "This looks like an application error rather than a problem with your uploaded files.",
        [
            "Click Open FSNE log below (or Log in the left sidebar) and copy or download the diagnostic bundle.",
            "Share the log file with the developer along with the technical reference shown above.",
        ],
        audience="developer",
        short="Developer reference",
        technical={
            "step": step,
            "error": (detail or "").strip()[:240] or None,
            "request_id": request_id,
        },
    )


def _fsne_month_end(month: str) -> str:
    if not isinstance(month, str) or not _YM_RE.fullmatch(month):
        raise RunError("FSNE month: choose a valid month and year.")
    first = date.fromisoformat(month + "-01")
    return first.replace(day=calendar.monthrange(first.year, first.month)[1]).isoformat()


def _promote_with_row_index(raw_indexed, row_col: str = "_row"):
    """Promote row 0 of a raw frame to column headers while retaining 1-based source row numbers."""
    from src.io import promote_headers

    data_cols = [c for c in raw_indexed.columns if c != row_col]
    promoted = promote_headers(raw_indexed.select(data_cols))
    return promoted.with_columns(raw_indexed[row_col].slice(1).alias(row_col))


def _blank_expr(col: str):
    import polars as pl

    return pl.col(col).is_null() | (pl.col(col).cast(pl.String).str.strip_chars() == "")


def _non_numeric_expr(col: str, *, integer: bool = False):
    import polars as pl

    text = pl.col(col).cast(pl.String).str.replace_all(",", "").str.strip_chars()
    as_float = text.cast(pl.Float64, strict=False)
    if integer:
        direct_int = text.str.contains(r"^[+-]?\d+$") & text.cast(pl.Int64, strict=False).is_not_null()
        rounded_int = as_float.is_not_null() & as_float.is_finite() & as_float.round(0).cast(pl.Int64, strict=False).is_not_null()
        valid = direct_int | rounded_int
    else:
        valid = as_float.is_not_null() & as_float.is_finite()
    return ~_blank_expr(col) & ~valid


def _validate_secondary(data_dir: Path) -> str:
    import fastexcel
    import polars as pl

    from src import run_rate_parent, sec_history
    from src.io import date as parse_date
    from src.io import matching_files, raw_workbooks

    try:
        paths = matching_files(data_dir, lambda name: "sec_" in name or "Sec_" in name)
    except FileNotFoundError as exc:
        raise RunError(
            "Secondary sales: no secondary sales workbook was found.",
            guidance=make_guidance(
                "secondary",
                "file_missing",
                "Secondary sales file not found",
                "Upload the monthly secondary sales workbook (.xlsb, .xlsx or .xlsm).",
                ["Choose the secondary sales export (for example Mode_Sec_Month on Month.xlsb) and upload it again."],
                short="Missing file",
            ),
        ) from exc

    path = paths[0]
    try:
        book = fastexcel.read_excel(path)
        sheets = list(book.sheet_names)
    except Exception as exc:
        raise RunError(
            "Secondary sales: could not open this workbook. Save it as a valid .xlsb or .xlsx file and upload it again.",
            guidance=make_guidance(
                "secondary",
                "unreadable_workbook",
                "Workbook could not be opened",
                "The file is corrupted, password-protected, or not a valid Excel workbook.",
                [
                    "Open the file in Microsoft Excel to confirm it opens without a password or repair prompt.",
                    "Save a fresh copy as .xlsb or .xlsx and upload it again.",
                ],
                short="Unreadable file",
            ),
        ) from exc

    if "Sheet1" not in sheets:
        found_list = ", ".join(sheets[:4]) + ("…" if len(sheets) > 4 else "")
        raise RunError(
            f"Secondary sales: worksheet Sheet1 was not found (found: {found_list or 'no sheets'}). Rename the sales tab to Sheet1 and upload again.",
            guidance=make_guidance(
                "secondary",
                "missing_sheet",
                "Worksheet Sheet1 not found",
                f"Secondary sales must be on a worksheet named Sheet1. Found: {found_list or 'no worksheets'}.",
                [
                    "Open the workbook in Excel.",
                    "Rename the tab containing monthly secondary sales to Sheet1 (or copy the table onto Sheet1).",
                    "Save the workbook and upload it again.",
                ],
                short="Missing Sheet1",
                location={"sheet": found_list or "none"},
            ),
        )

    raw = raw_workbooks(paths, 6, sheet="Sheet1").with_row_index("_row", offset=1)
    filtered = raw.filter(pl.col("Column3").is_not_null())
    if filtered.is_empty():
        raise RunError(
            "Secondary sales: the file contains no data rows on Sheet1. Choose a complete file.",
            guidance=make_guidance(
                "secondary",
                "empty_file",
                "No sales table found on Sheet1",
                "Sheet1 does not contain a header row and sales rows in columns A–F.",
                [
                    "Check Sheet1 in Excel to confirm the secondary sales table is populated (not blank or filtered to zero rows).",
                    "Compare your headers against the downloadable sample if needed, save, and upload again.",
                ],
                short="No data",
                location={"sheet": "Sheet1"},
            ),
        )

    indexed = _promote_with_row_index(filtered)
    missing = [col for col in SECONDARY_COLUMNS if col not in indexed.columns]
    if missing:
        raise RunError(
            f"Secondary sales: missing required columns on Sheet1: {', '.join(missing)}. Check the column headers and upload again.",
            guidance=make_guidance(
                "secondary",
                "missing_columns",
                f"Missing {_plural(len(missing), 'required column')}",
                "Sheet1 is missing expected secondary sales column headers.",
                [
                    f"Open Sheet1 in Excel and confirm these exact column headers exist: {', '.join(missing)}.",
                    "Download the Secondary sales sample using the download icon on this row to compare the expected layout.",
                    "Save the updated workbook and upload it again.",
                ],
                short="Missing columns",
                location={"sheet": "Sheet1", "column": ", ".join(missing)},
            ),
        )

    if indexed.is_empty():
        raise RunError(
            "Secondary sales: the file contains no data rows. Choose a complete file.",
            guidance=make_guidance(
                "secondary",
                "empty_file",
                "No sales rows found",
                "Sheet1 has column headers but zero sales rows underneath.",
                [
                    "Open Sheet1 in Excel and verify that the PivotTable or export filters have not hidden all rows.",
                    "Save the workbook with data rows and upload it again.",
                ],
                short="No data rows",
                location={"sheet": "Sheet1"},
            ),
        )

    # 1) Empty / blank town (area_name (city)) — common in PivotTable exports.
    blank_town = indexed.filter(_blank_expr("area_name (city)"))
    if blank_town.height:
        count = blank_town.height
        row_label = _format_row_ranges(blank_town["_row"].to_list())
        kl_sum = blank_town.select(
            pl.col("sec_vol_kl_mth (billwise)")
            .cast(pl.String)
            .str.replace_all(",", "")
            .str.strip_chars()
            .cast(pl.Float64, strict=False)
            .clip(lower_bound=0)
            .sum()
        ).item()
        mat_count = blank_town["material_code"].drop_nulls().n_unique()
        detail_parts = []
        if kl_sum is not None and kl_sum > 0:
            detail_parts.append(f"{kl_sum:,.2f} KL")
        if mat_count:
            detail_parts.append(_plural(mat_count, "material"))
        detail = " across ".join(detail_parts) if detail_parts else None
        verb = "row has" if count == 1 else "rows have"
        raise RunError(
            f"Secondary sales: {count:,} {verb} an empty town in area_name (city) (Sheet1, {row_label}). "
            "Fill in the missing towns or exclude blank rows in Excel and upload again.",
            guidance=make_guidance(
                "secondary",
                "blank_town",
                f"{count:,} {verb} an empty town",
                "Town-level run rates and transfer plans need a town name in area_name (city) on every sales row.",
                [
                    "Open the secondary sales workbook in Excel and go to Sheet1.",
                    f"Filter area_name (city) to (Blanks) — currently {row_label}.",
                    "Fill in the missing town names (or uncheck (blank) in the PivotTable filter), save the file, and upload it again.",
                ],
                short=f"{count:,} blank {'town' if count == 1 else 'towns'}",
                location={
                    "sheet": "Sheet1",
                    "column": "area_name (city)",
                    "rows": row_label,
                    "count": count,
                    "detail": detail,
                },
            ),
        )

    # 2) Blank Month-Year (fails run_rate_parent.monthly_sales; blank BATCH_NBR/parent/volume are harmless)
    bad_blank_month = indexed.filter(_blank_expr("Month-Year"))
    if bad_blank_month.height:
        count = bad_blank_month.height
        row_label = _format_row_ranges(bad_blank_month["_row"].to_list())
        verb = "row has" if count == 1 else "rows have"
        raise RunError(
            f"Secondary sales: {count:,} {verb} a blank Month-Year (Sheet1, {row_label}). Fill in or remove incomplete rows and upload again.",
            guidance=make_guidance(
                "secondary",
                "blank_month",
                f"{count:,} {verb} a blank Month-Year",
                "Every sales row needs a valid calendar month in Month-Year.",
                [
                    "Open the secondary sales workbook in Excel on Sheet1.",
                    f"Filter Month-Year to (Blanks) — currently {row_label}.",
                    "Fill in the missing dates or remove subtotal/incomplete rows, save, and upload again.",
                ],
                short="Blank Month-Year",
                location={"sheet": "Sheet1", "column": "Month-Year", "rows": row_label, "count": count},
            ),
        )

    # 3) Non-numeric material codes or sales volumes (often PivotTable Grand Total rows)
    for col, label, is_int in (
        ("parent_material_code", "parent material code", True),
        ("material_code", "material code", True),
        ("sec_vol_kl_mth (billwise)", "sales volume", False),
    ):
        bad = indexed.filter(_non_numeric_expr(col, integer=is_int))
        if bad.height:
            count = bad.height
            row_label = _format_row_ranges(bad["_row"].to_list())
            samples = _sample_values(bad[col])
            sample_text = f"Found: {', '.join(repr(s) for s in samples)}" if samples else None
            verb = "row has" if count == 1 else "rows have"
            raise RunError(
                f"Secondary sales: {count:,} {verb} a non-numeric {col} (Sheet1, {row_label}). Remove text or total rows and upload again.",
                guidance=make_guidance(
                    "secondary",
                    f"invalid_{col.lower()}",
                    f"{count:,} {verb} an invalid {label}",
                    f"{col} must contain numeric values only (no text, errors, or total rows).",
                    [
                        "Open the secondary sales workbook in Excel on Sheet1.",
                        f"Inspect {col} at {row_label}" + (f" (values like {', '.join(samples)})" if samples else "") + ".",
                        "Remove PivotTable total/subtotal rows or fix invalid values, save, and upload again.",
                    ],
                    short=f"Invalid {label}",
                    location={"sheet": "Sheet1", "column": col, "rows": row_label, "count": count, "detail": sample_text},
                ),
            )

    # 4) Unreadable Month-Year dates
    try:
        date_text = pl.col("Month-Year").cast(pl.String)
        parsed = pl.coalesce(
            date_text.str.slice(0, 10).str.to_date("%Y-%m-%d", strict=False),
            date_text.str.to_date("%m/%d/%Y", strict=False),
            date_text.str.to_date("%m/%d/%y", strict=False),
            date_text.str.to_date("%d-%b-%Y", strict=False),
            date_text.str.to_date("%d-%b-%y", strict=False),
            pl.concat_str(pl.lit("01-"), date_text).str.to_date("%d-%b-%Y", strict=False),
            (
                pl.date(1899, 12, 30)
                + pl.duration(days=date_text.cast(pl.Float64, strict=False).floor().cast(pl.Int64))
            ),
        )
        bad_dates = indexed.filter(parsed.is_null())
    except (pl.exceptions.PolarsError, TypeError, ValueError):
        bad_dates = pl.DataFrame()
    if bad_dates.height:
        count = bad_dates.height
        row_label = _format_row_ranges(bad_dates["_row"].to_list())
        samples = _sample_values(bad_dates["Month-Year"])
        sample_text = f"Found: {', '.join(repr(s) for s in samples)}" if samples else None
        verb = "row has" if count == 1 else "rows have"
        raise RunError(
            f"Secondary sales: {count:,} {verb} an unreadable Month-Year date (Sheet1, {row_label}). Use month dates like Oct-2026 or 2026-10-01 and upload again.",
            guidance=make_guidance(
                "secondary",
                "invalid_month",
                f"{count:,} {verb} an unreadable Month-Year",
                "Every row in Month-Year must be a valid month or date (for example Oct-2026 or 2026-10-01).",
                [
                    "Open the secondary sales workbook in Excel on Sheet1.",
                    f"Check Month-Year at {row_label}" + (f" (found {', '.join(samples)})" if samples else "") + ".",
                    "Remove Grand Total / text rows or format Month-Year as valid dates, save, and upload again.",
                ],
                short="Invalid dates",
                location={"sheet": "Sheet1", "column": "Month-Year", "rows": row_label, "count": count, "detail": sample_text},
            ),
        )

    # 5) Full pipeline-parity transform check + next FSNE month detection
    frame = indexed.drop("_row")
    try:
        sec_history.transform(frame)
        latest = run_rate_parent.monthly_sales(frame)["month"].max()
        frame.select(parse_date("Month-Year"))
    except RunError:
        raise
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        raise RunError(
            f"Secondary sales: unexpected error while checking the file ({type(exc).__name__}). Share the FSNE log with the developer.",
            guidance=developer_guidance(
                "Unexpected error checking secondary sales",
                detail,
                step="Upload validation (secondary sales)",
                code="unexpected_upload_error",
            ),
        ) from exc

    if not isinstance(latest, date):
        raise RunError(
            "Secondary sales: no valid sales month was found.",
            guidance=make_guidance(
                "secondary",
                "no_sales_month",
                "No valid sales month found",
                "Month-Year did not yield a usable calendar month.",
                ["Check Month-Year on Sheet1 and upload a workbook with valid monthly sales dates."],
                short="No valid month",
                location={"sheet": "Sheet1", "column": "Month-Year"},
            ),
        )
    following = (latest.replace(day=28) + timedelta(days=4)).replace(day=1)
    return _fsne_month_end(following.isoformat()[:7])


def _validate_hierarchy(data_dir: Path) -> None:
    from src import ph
    from src.io import raw_workbooks

    target = data_dir / "PH_FG.xlsx"
    try:
        raw = raw_workbooks([target], 138).with_row_index("_row", offset=1)
    except Exception as exc:
        raise RunError(
            "Product hierarchy: could not open the workbook. Save it as a valid .xlsx file and upload again.",
            guidance=make_guidance(
                "hierarchy",
                "unreadable_workbook",
                "Workbook could not be opened",
                "The uploaded Product hierarchy file is corrupted, password-protected, or not a valid .xlsx workbook.",
                [
                    "Open PH_FG.xlsx in Microsoft Excel to confirm it opens normally.",
                    "Save a fresh .xlsx copy and upload it again.",
                ],
                short="Unreadable file",
            ),
        ) from exc

    if raw.is_empty():
        raise RunError(
            "Product hierarchy: the file contains no data rows. Choose a complete file.",
            guidance=make_guidance(
                "hierarchy",
                "empty_file",
                "Product hierarchy is empty",
                "No headers or rows were found in the uploaded workbook.",
                ["Open the workbook in Excel, verify the hierarchy sheet has data, save, and upload again."],
                short="No data",
            ),
        )

    indexed = _promote_with_row_index(raw)
    missing = [col for col in HIERARCHY_COLUMNS if col not in indexed.columns]
    if missing:
        raise RunError(
            f"Product hierarchy: missing required columns: {', '.join(missing)}. Check the column headers and upload again.",
            guidance=make_guidance(
                "hierarchy",
                "missing_columns",
                f"Missing {_plural(len(missing), 'required column')}",
                "The product hierarchy workbook is missing columns required to map materials to parent codes.",
                [
                    f"Open the workbook in Excel and confirm these headers exist in row 1: {', '.join(missing)}.",
                    "Download the Product hierarchy sample from this row to compare the expected headers.",
                    "Save the file and upload it again.",
                ],
                short="Missing columns",
                location={"column": ", ".join(missing)},
            ),
        )

    if indexed.is_empty():
        raise RunError(
            "Product hierarchy: the file contains no data rows. Choose a complete file.",
            guidance=make_guidance(
                "hierarchy",
                "empty_file",
                "No material rows found",
                "The workbook has column headers but zero product rows.",
                ["Export the full PH_FG product hierarchy workbook and upload it again."],
                short="No data rows",
            ),
        )

    for col, label in (
        ("material_code", "material code"),
        ("parent_material_code", "parent material code"),
        ("volume", "volume"),
    ):
        bad = indexed.filter(_non_numeric_expr(col, integer=True))
        if bad.height:
            count = bad.height
            row_label = _format_row_ranges(bad["_row"].to_list())
            samples = _sample_values(bad[col])
            sample_text = f"Found: {', '.join(repr(s) for s in samples)}" if samples else None
            verb = "row has" if count == 1 else "rows have"
            raise RunError(
                f"Product hierarchy: {count:,} {verb} a non-numeric {col} ({row_label}). Fix those cells and upload again.",
                guidance=make_guidance(
                    "hierarchy",
                    f"invalid_{col}",
                    f"{count:,} {verb} an invalid {label}",
                    f"{col} must contain whole numbers.",
                    [
                        "Open the Product hierarchy workbook in Excel.",
                        f"Check {col} at {row_label}" + (f" (found {', '.join(samples)})" if samples else "") + ".",
                        "Replace text or error values with whole numbers, save, and upload again.",
                    ],
                    short=f"Invalid {label}",
                    location={"column": col, "rows": row_label, "count": count, "detail": sample_text},
                ),
            )

    try:
        frame = ph.build(data_dir)
    except Exception as exc:
        raise RunError(
            f"Product hierarchy: unexpected error while checking the file ({type(exc).__name__}). Share the FSNE log with the developer.",
            guidance=developer_guidance(
                "Unexpected error checking product hierarchy",
                f"{type(exc).__name__}: {exc}",
                step="Upload validation (product hierarchy)",
                code="unexpected_upload_error",
            ),
        ) from exc
    if frame.is_empty():
        raise RunError(
            "Product hierarchy: the file contains no data rows. Choose a complete file.",
            guidance=make_guidance(
                "hierarchy",
                "empty_file",
                "No material rows found",
                "The product hierarchy produced zero rows after loading.",
                ["Check the workbook in Excel and upload a complete PH_FG export."],
                short="No data rows",
            ),
        )


def _validate_shelflife(data_dir: Path) -> None:
    import polars as pl

    from src import soh_db
    from src.io import raw_csvs

    csv_files = sorted(data_dir.glob("*.csv"))
    try:
        raw = raw_csvs(csv_files, 34).with_row_index("_row", offset=1)
    except Exception as exc:
        raise RunError(
            "Shelf-life report: could not read the CSV file. Export a standard UTF-8 CSV and upload it again.",
            guidance=make_guidance(
                "shelflife",
                "unreadable_csv",
                "CSV file could not be read",
                "The uploaded file could not be parsed as a valid comma-separated report.",
                [
                    "Open the shelf-life report and re-export it as a standard CSV file (not .xlsx renamed to .csv).",
                    "Upload the exported .csv file again.",
                ],
                short="Unreadable CSV",
            ),
        ) from exc

    if raw.is_empty():
        raise RunError(
            "Shelf-life report: the file contains no data rows. Choose a complete file.",
            guidance=make_guidance(
                "shelflife",
                "empty_file",
                "Shelf-life report is empty",
                "The CSV file has no headers or stock rows.",
                ["Export the full Product Shelflife Report CSV and upload it again."],
                short="No data",
            ),
        )

    indexed = _promote_with_row_index(raw)
    missing = [column for column in soh_db.COLUMNS if column not in indexed.columns]
    if missing:
        shown = ", ".join(missing[:6]) + (f" (+{len(missing) - 6} more)" if len(missing) > 6 else "")
        raise RunError(
            f"Shelf-life report: missing columns: {', '.join(missing)}. Choose a complete shelf-life report.",
            guidance=make_guidance(
                "shelflife",
                "missing_columns",
                f"Missing {_plural(len(missing), 'required column')}",
                "The CSV is missing columns expected from the Product Shelflife Report.",
                [
                    f"Re-export the full shelf-life report without removing or renaming columns (missing: {shown}).",
                    "Download the Shelf-life report sample from this row to compare expected column names.",
                    "Upload the complete CSV again.",
                ],
                short="Missing columns",
                location={"column": shown},
            ),
        )

    active = indexed.filter((pl.col("Closing Stock").cast(pl.String) != "0").fill_null(True))
    if active.is_empty():
        raise RunError(
            "Shelf-life report: the file contains no data rows. Choose a complete file.",
            guidance=make_guidance(
                "shelflife",
                "empty_file",
                "No active stock rows found",
                "Every row has 0 Closing Stock (or the report has no stock rows below the header).",
                [
                    "Check the CSV in Excel to confirm stock rows with positive Closing Stock are included.",
                    "Re-export the shelf-life report for the target month and upload it again.",
                ],
                short="No stock rows",
            ),
        )

    # Check required identity fields on active rows
    for col, label in (
        ("Town", "town"),
        ("Material Code", "material code"),
        ("Batch code", "batch code"),
        ("Expiry Date", "expiry date"),
        ("Closing Stock", "closing stock"),
    ):
        bad = active.filter(_blank_expr(col))
        if bad.height:
            count = bad.height
            row_label = _format_row_ranges(bad["_row"].to_list())
            verb = "row has" if count == 1 else "rows have"
            raise RunError(
                f"Shelf-life report: {count:,} {verb} a blank {col} (CSV {row_label}). Fill in or remove incomplete stock rows and upload again.",
                guidance=make_guidance(
                    "shelflife",
                    f"blank_{col.lower().replace(' ', '_')}",
                    f"{count:,} {verb} a blank {label}",
                    f"Every active stock batch needs a value in {col}.",
                    [
                        "Open the shelf-life CSV in Excel.",
                        f"Filter {col} to (Blanks) on rows with non-zero Closing Stock — currently {row_label}.",
                        "Fill in the missing values or remove summary/blank rows, save as CSV, and upload again.",
                    ],
                    short=f"Blank {label}",
                    location={"column": col, "rows": row_label, "count": count},
                ),
            )

    # Check Material Code numeric
    bad_mat = active.filter(_non_numeric_expr("Material Code", integer=True))
    if bad_mat.height:
        count = bad_mat.height
        row_label = _format_row_ranges(bad_mat["_row"].to_list())
        samples = _sample_values(bad_mat["Material Code"])
        verb = "row has" if count == 1 else "rows have"
        raise RunError(
            f"Shelf-life report: {count:,} {verb} an invalid Material Code (CSV {row_label}). Fix non-numeric codes and upload again.",
            guidance=make_guidance(
                "shelflife",
                "invalid_material_code",
                f"{count:,} {verb} an invalid material code",
                "Material Code must contain numeric material IDs only.",
                [
                    "Open the shelf-life CSV in Excel.",
                    f"Inspect Material Code at {row_label}" + (f" (found {', '.join(samples)})" if samples else "") + ".",
                    "Remove subtotal/text rows or fix the material code, save as CSV, and upload again.",
                ],
                short="Invalid material code",
                location={
                    "column": "Material Code",
                    "rows": row_label,
                    "count": count,
                    "detail": f"Found: {', '.join(repr(s) for s in samples)}" if samples else None,
                },
            ),
        )

    # Check Closing Stock numeric & strictly positive (matches report.py invariant)
    cs_text = pl.col("Closing Stock").cast(pl.String).str.replace_all(",", "").str.strip_chars()
    cs_num = cs_text.cast(pl.Float64, strict=False)
    bad_stock = active.filter(cs_num.is_null() | ~cs_num.is_finite() | (cs_num <= 0))
    if bad_stock.height:
        count = bad_stock.height
        row_label = _format_row_ranges(bad_stock["_row"].to_list())
        samples = _sample_values(bad_stock["Closing Stock"])
        verb = "row has" if count == 1 else "rows have"
        raise RunError(
            f"Shelf-life report: {count:,} {verb} a non-positive or invalid Closing Stock (CSV {row_label}). Remove or fix those rows and upload again.",
            guidance=make_guidance(
                "shelflife",
                "invalid_closing_stock",
                f"{count:,} {verb} invalid or non-positive Closing Stock",
                "Active stock rows must have a positive numeric Closing Stock (zero-stock rows should be 0 or omitted).",
                [
                    "Open the shelf-life CSV in Excel.",
                    f"Inspect Closing Stock at {row_label}" + (f" (found {', '.join(samples)})" if samples else "") + ".",
                    "Remove negative, zero-decimal (0.0), or text rows (or fix the quantity), save as CSV, and upload again.",
                ],
                short="Invalid Closing Stock",
                location={
                    "column": "Closing Stock",
                    "rows": row_label,
                    "count": count,
                    "detail": f"Found: {', '.join(repr(s) for s in samples)}" if samples else None,
                },
            ),
        )

    # Check Expiry Date parseable (matches soh_db.py apostrophe strip + io.date)
    exp_text = pl.col("Expiry Date").cast(pl.String).str.replace_all("'", "", literal=True)
    exp_parsed = pl.coalesce(
        exp_text.str.slice(0, 10).str.to_date("%Y-%m-%d", strict=False),
        exp_text.str.to_date("%m/%d/%Y", strict=False),
        exp_text.str.to_date("%m/%d/%y", strict=False),
        exp_text.str.to_date("%d-%b-%Y", strict=False),
        exp_text.str.to_date("%d-%b-%y", strict=False),
        pl.concat_str(pl.lit("01-"), exp_text).str.to_date("%d-%b-%Y", strict=False),
        (
            pl.date(1899, 12, 30)
            + pl.duration(days=exp_text.cast(pl.Float64, strict=False).floor().cast(pl.Int64))
        ),
    )
    bad_exp = active.filter(exp_parsed.is_null())
    if bad_exp.height:
        count = bad_exp.height
        row_label = _format_row_ranges(bad_exp["_row"].to_list())
        samples = _sample_values(bad_exp["Expiry Date"])
        verb = "row has" if count == 1 else "rows have"
        raise RunError(
            f"Shelf-life report: {count:,} {verb} an unreadable Expiry Date (CSV {row_label}). Format expiry dates cleanly and upload again.",
            guidance=make_guidance(
                "shelflife",
                "invalid_expiry_date",
                f"{count:,} {verb} an unreadable Expiry Date",
                "Every active stock batch needs a valid Expiry Date to calculate remaining shelf life (RSL).",
                [
                    "Open the shelf-life CSV in Excel.",
                    f"Check Expiry Date at {row_label}" + (f" (found {', '.join(samples)})" if samples else "") + ".",
                    "Correct invalid date text (for example to YYYY-MM-DD or DD-MMM-YYYY), save as CSV, and upload again.",
                ],
                short="Invalid Expiry Date",
                location={
                    "column": "Expiry Date",
                    "rows": row_label,
                    "count": count,
                    "detail": f"Found: {', '.join(repr(s) for s in samples)}" if samples else None,
                },
            ),
        )

    # Check non-blank DB Landing value is numeric/finite (blank is allowed and reported in Data gaps)
    bad_val = active.filter(_non_numeric_expr("DB Landing value", integer=False))
    if bad_val.height:
        count = bad_val.height
        row_label = _format_row_ranges(bad_val["_row"].to_list())
        samples = _sample_values(bad_val["DB Landing value"])
        verb = "row has" if count == 1 else "rows have"
        raise RunError(
            f"Shelf-life report: {count:,} {verb} a non-numeric DB Landing value (CSV {row_label}). Fix those cells or leave unpriced batches blank and upload again.",
            guidance=make_guidance(
                "shelflife",
                "invalid_db_landing_value",
                f"{count:,} {verb} an invalid DB Landing value",
                "DB Landing value must be a number (or left blank if unpriced).",
                [
                    "Open the shelf-life CSV in Excel.",
                    f"Check DB Landing value at {row_label}" + (f" (found {', '.join(samples)})" if samples else "") + ".",
                    "Replace error text (such as #N/A or #VALUE!) with a valid BDT value or clear the cell, save as CSV, and upload again.",
                ],
                short="Invalid BDT value",
                location={
                    "column": "DB Landing value",
                    "rows": row_label,
                    "count": count,
                    "detail": f"Found: {', '.join(repr(s) for s in samples)}" if samples else None,
                },
            ),
        )

    # Check all remaining strict numeric columns parsed by soh_db.py
    checked_numeric = {"Material Code", "Closing Stock", "DB Landing value"}
    numeric_checks = [
        *((col, True) for col in soh_db.INT_COLUMNS if col not in checked_numeric),
        *((col, False) for col in soh_db.FLOAT_COLUMNS if col not in checked_numeric),
    ]
    for col, is_int in numeric_checks:
        bad_num = active.filter(_non_numeric_expr(col, integer=is_int))
        if bad_num.height:
            count = bad_num.height
            row_label = _format_row_ranges(bad_num["_row"].to_list())
            samples = _sample_values(bad_num[col])
            verb = "row has" if count == 1 else "rows have"
            raise RunError(
                f"Shelf-life report: {count:,} {verb} a non-numeric {col} (CSV {row_label}). Fix those cells and upload again.",
                guidance=make_guidance(
                    "shelflife",
                    f"invalid_{col.lower().replace(' ', '_').replace('(', '').replace(')', '')}",
                    f"{count:,} {verb} an invalid {col}",
                    f"{col} must contain numeric values only (no Excel errors or text).",
                    [
                        "Open the shelf-life CSV in Excel.",
                        f"Inspect {col} at {row_label}" + (f" (found {', '.join(samples)})" if samples else "") + ".",
                        "Replace invalid text or error cells with numbers (or leave blank if applicable), save as CSV, and upload again.",
                    ],
                    short=f"Invalid {col}",
                    location={
                        "column": col,
                        "rows": row_label,
                        "count": count,
                        "detail": f"Found: {', '.join(repr(s) for s in samples)}" if samples else None,
                    },
                ),
            )

    # Check conflicting batch identities (same Town + Material Code + Batch code with differing Town case, Brand, or Expiry Date)
    conflicts = (
        active.with_columns(
            pl.col("Town").cast(pl.String).str.to_lowercase().alias("_town_lc"),
            pl.col("Material Code").cast(pl.String).str.replace_all(",", "").str.strip_chars().alias("_mat"),
            pl.col("Batch code").cast(pl.String).alias("_batch"),
            pl.col("Town").cast(pl.String).alias("_town"),
            pl.col("Brand Name").cast(pl.String).fill_null("").alias("_brand"),
            exp_parsed.alias("_exp"),
        )
        .with_columns(
            pl.col("_town").n_unique().over("_town_lc", "_mat", "_batch").alias("_n_town"),
            pl.col("_brand").n_unique().over("_town_lc", "_mat", "_batch").alias("_n_brand"),
            pl.col("_exp").n_unique().over("_town_lc", "_mat", "_batch").alias("_n_exp"),
        )
        .filter((pl.col("_n_town") > 1) | (pl.col("_n_brand") > 1) | (pl.col("_n_exp") > 1))
    )
    if conflicts.height:
        count = conflicts.height
        row_label = _format_row_ranges(conflicts["_row"].to_list())
        reasons = []
        if conflicts.filter(pl.col("_n_exp") > 1).height:
            reasons.append("Expiry Date")
        if conflicts.filter(pl.col("_n_brand") > 1).height:
            reasons.append("Brand Name")
        if conflicts.filter(pl.col("_n_town") > 1).height:
            reasons.append("Town capitalization")
        sample_batches = _sample_values(
            conflicts.select(
                pl.concat_str(pl.col("Town"), pl.lit(" / "), pl.col("Material Code"), pl.lit(" / "), pl.col("Batch code")).alias("_k")
            )["_k"]
        )
        conflict_desc = ", ".join(reasons)
        raise RunError(
            f"Shelf-life report: {count:,} rows have conflicting {conflict_desc} for the same Town, Material Code, and Batch code (CSV {row_label}). Reconcile duplicate batches and upload again.",
            guidance=make_guidance(
                "shelflife",
                "conflicting_batch_identity",
                f"Conflicting {conflict_desc} on duplicate batches",
                f"Rows with the same Town, Material Code, and Batch code must agree on {conflict_desc}.",
                [
                    "Open the shelf-life CSV in Excel.",
                    f"Inspect the conflicting rows at {row_label}" + (f" (e.g. {', '.join(sample_batches)})" if sample_batches else "") + ".",
                    f"Make {conflict_desc} consistent for each Town + Material Code + Batch code, save as CSV, and upload again.",
                ],
                short="Conflicting batches",
                location={
                    "column": conflict_desc,
                    "rows": row_label,
                    "count": count,
                    "detail": f"Examples: {', '.join(sample_batches)}" if sample_batches else None,
                },
            ),
        )


def _validate_config(data_dir: Path) -> str:
    from src import starting_date

    try:
        frame = starting_date.build(data_dir)
        value = frame.item(0, "starting_date")
        if value is None:
            raise ValueError("config_table has no starting_date")
        return value.isoformat()[:10]
    except Exception as exc:
        raise RunError(
            "Run configuration: check that config_table contains a valid starting_date.",
            guidance=make_guidance(
                "config",
                "invalid_config",
                "Configuration workbook is missing starting_date",
                "Run configuration expects an Excel table named config_table with a valid starting_date row.",
                [
                    "Open the configuration workbook and check that table config_table has a starting_date date value.",
                    "Or skip the workbook and choose the FSNE month directly in the run ticket.",
                ],
                short="Check config",
                location={"column": "config_table.starting_date"},
            ),
        ) from exc


def _validate_company_stock(data_dir: Path) -> None:
    from src.company_fg import find_company_stock_file, parse_zfsne

    target = find_company_stock_file(data_dir)
    if target is None:
        raise RunError(
            "MBL depot FG (ZFSNE): workbook not found.",
            guidance=make_guidance(
                "company_stock",
                "file_missing",
                "MBL depot FG workbook not found",
                "Upload the SAP ZFSNE all-depot stock workbook (.xlsx).",
                ["Export ZFSNE (all depots) as .xlsx and upload it again."],
                short="Missing file",
            ),
        )
    try:
        parsed = parse_zfsne(target)
    except ValueError as exc:
        raise RunError(
            f"MBL depot FG (ZFSNE): {exc}",
            guidance=make_guidance(
                "company_stock",
                "missing_columns",
                "ZFSNE columns could not be matched",
                str(exc),
                [
                    "Open the ZFSNE workbook and verify the Data tab includes Depot, Material Code, Unrestricted, and GIT Stock.",
                    "Download the sample ZFSNE workbook on this row to compare headers, then upload again.",
                ],
                short="Check columns",
            ),
        ) from exc
    except Exception as exc:
        raise RunError(
            "MBL depot FG (ZFSNE): could not open this workbook. Save it as a valid .xlsx file and upload again.",
            guidance=make_guidance(
                "company_stock",
                "unreadable_workbook",
                "Workbook could not be opened",
                "The uploaded ZFSNE file is corrupted, password-protected, or not a valid Excel workbook.",
                ["Open the workbook in Excel, save as a fresh .xlsx file, and upload it again."],
                short="Unreadable file",
            ),
        ) from exc
    if not parsed["slices"]:
        raise RunError(
            "MBL depot FG (ZFSNE): no active Unrestricted or GIT stock rows were found (Blocked stock is out of scope).",
            guidance=make_guidance(
                "company_stock",
                "empty_file",
                "No active Unrestricted or GIT stock found",
                "ZFSNE contained zero positive Unrestricted or GIT rows (Blocked stock is excluded).",
                ["Verify the ZFSNE export includes Unrestricted or GIT stock rows and upload again."],
                short="No active rows",
            ),
        )


def _validate_company_primary(data_dir: Path) -> None:
    from src.company_fg import find_company_primary_file, parse_primary_mcsi

    target = find_company_primary_file(data_dir)
    if target is None:
        raise RunError(
            "MBL primary sales (Mode_Pri): workbook not found.",
            guidance=make_guidance(
                "company_primary",
                "file_missing",
                "MBL primary sales workbook not found",
                "Upload the MCSI Mode_Pri month-on-month primary sales workbook (.xlsx).",
                ["Export Mode_Pri Month on Month as .xlsx and upload it again."],
                short="Missing file",
            ),
        )
    try:
        parse_primary_mcsi(target)
    except ValueError as exc:
        msg = str(exc)
        low_msg = msg.lower()
        collapsed = "collapsed" in low_msg or "partially expanded" in low_msg or "no populated latest_parent_material_code" in low_msg
        invalid_num = "invalid numeric" in low_msg or "non-finite" in low_msg or "non-numeric" in low_msg
        code = "invalid_numeric" if invalid_num else ("collapsed_pivot" if collapsed else "missing_columns")
        title = (
            "Mode_Pri contains invalid numeric values"
            if invalid_num
            else ("Mode_Pri PivotTable has no expanded parent or material rows" if collapsed else "Mode_Pri table headers not found")
        )
        short = "Invalid number" if invalid_num else ("Expand rows" if collapsed else "Check columns")
        raise RunError(
            f"MBL primary sales (Mode_Pri): {msg}",
            guidance=make_guidance(
                "company_primary",
                code,
                title,
                msg,
                [
                    "Export the long-horizon primary PivotTable with columns LATEST_PARENT_MATERIAL_CODE, Month-Year, and pri_vol_kl_mth (mcsi) (with rows expanded and finite numeric KL values).",
                    "Download the sample Mode_Pri workbook to compare the expected monthly layout, then upload again.",
                ],
                short=short,
            ),
        ) from exc
    except Exception as exc:
        raise RunError(
            "MBL primary sales (Mode_Pri): could not open this workbook. Save it as a valid .xlsx file and upload again.",
            guidance=make_guidance(
                "company_primary",
                "unreadable_workbook",
                "Workbook could not be opened",
                "The uploaded Mode_Pri file is corrupted, password-protected, or not a valid Excel workbook.",
                ["Open the workbook in Excel, save as a fresh .xlsx file, and upload it again."],
                short="Unreadable file",
            ),
        ) from exc


def validate_upload(slot: str, data_dir: Path) -> str | None:
    """Validate an uploaded source file in staging before accepting it into a draft run."""
    if slot == "config":
        return _validate_config(data_dir)
    if slot == "secondary":
        return _validate_secondary(data_dir)
    if slot == "hierarchy":
        _validate_hierarchy(data_dir)
        return None
    if slot == "shelflife":
        _validate_shelflife(data_dir)
        return None
    if slot == "company_stock":
        _validate_company_stock(data_dir)
        return None
    if slot == "company_primary":
        _validate_company_primary(data_dir)
        return None
    raise RunError(f"Unknown file slot: {slot}")


def validate_sales_month(data_dir: Path, report_date: str, *, slot: str = "secondary") -> None:
    """Ensure uploaded secondary sales ends in the calendar month before the chosen FSNE month."""
    from src.io import date as parse_date
    from src.secondary import load

    try:
        months = load(data_dir).select(parse_date("Month-Year").dt.truncate("1mo"))
        latest = months["Month-Year"].max()
        expected = previous_month(report_date)
        if latest is None or str(latest)[:7] != expected:
            found = str(latest)[:7] if latest is not None else "no valid month"
            found_label = _month_label(found) if latest is not None else "no valid month"
            expected_label = _month_label(expected)
            fsne_label = _month_label(report_date[:7])
            implied = _next_month(found) if latest is not None else None
            steps = []
            if implied:
                steps.append(f"Change the FSNE month in the run ticket to {_month_label(implied)} if this secondary sales export is for that cycle.")
            steps.append(f"Or upload a secondary sales file whose latest Month-Year is {expected_label} (one month before {fsne_label}).")
            raise RunError(
                f"Secondary sales: latest month is {found}. FSNE month {report_date[:7]} "
                f"requires sales through {expected}, the previous month.",
                guidance=make_guidance(
                    slot,
                    "sales_month_mismatch",
                    f"Sales end in {found_label}, but {fsne_label} needs {expected_label}",
                    f"FSNE month {fsne_label} uses secondary sales through the previous month ({expected_label}).",
                    steps,
                    short="Month mismatch",
                    location={
                        "column": "Month-Year",
                        "detail": f"File ends: {found_label} · Required: {expected_label}",
                    },
                ),
            )
    except RunError:
        raise
    except Exception as exc:
        raise RunError(
            "Secondary sales: check that Month-Year contains valid dates.",
            guidance=make_guidance(
                slot,
                "invalid_month",
                "Could not read Month-Year dates",
                "Secondary sales Month-Year values could not be parsed as calendar months.",
                [
                    "Open Sheet1 in the secondary sales workbook and check Month-Year formatting.",
                    "Remove non-date rows (such as totals), save, and upload again.",
                ],
                short="Invalid dates",
                location={"sheet": "Sheet1", "column": "Month-Year"},
            ),
        ) from exc


def pipeline_failure(detail: str, step: str | None = None) -> tuple[str, dict[str, Any]]:
    """Classify a pipeline failure as either user-actionable or developer-reference."""
    known_user: tuple[tuple[tuple[str, ...], str, dict[str, Any]], ...] = (
        (
            ("Latest run-rate source month",),
            "Secondary sales: choose a file ending in the month before the FSNE month.",
            make_guidance(
                "secondary",
                "sales_month_mismatch",
                "Secondary sales month does not match the FSNE month",
                "The uploaded secondary sales file does not end in the month immediately before the selected FSNE month.",
                [
                    "Start a new run in Setup.",
                    "Upload a secondary sales export ending in the month before your FSNE month (or adjust the FSNE month in the run ticket).",
                ],
            ),
        ),
        (
            ("Current source report date", "Final snapshot date differs"),
            "Run configuration: check the report date and choose files for that month.",
            make_guidance(
                "config",
                "report_date_mismatch",
                "Report date does not match the snapshot",
                "The configured report date differs from the snapshot saved in this run.",
                [
                    "Start a new run in Setup and confirm the FSNE month matches the uploaded shelf-life and secondary sales files.",
                ],
            ),
        ),
        (
            ("Current hierarchy differs",),
            "Product hierarchy: choose the hierarchy that matches the shelf-life report.",
            make_guidance(
                "hierarchy",
                "hierarchy_mismatch",
                "Product hierarchy does not match the shelf-life report",
                "Material-to-parent mapping differed between calculation steps.",
                [
                    "Start a new run in Setup using the PH_FG.xlsx file matching this month's shelf-life report.",
                ],
            ),
        ),
        (
            ("Current inputs do not reproduce", "Final snapshot batch identities differ"),
            "Shelf-life report: choose the stock report for the configured month.",
            make_guidance(
                "shelflife",
                "stock_identity_mismatch",
                "Shelf-life batches could not be matched consistently",
                "The shelf-life CSV produced batch keys that did not reproduce cleanly across steps (often caused by blank Town/Batch cells or duplicate rows).",
                [
                    "Open the shelf-life CSV in Excel and check for blank or conflicting Town, Material Code, or Batch code values.",
                    "Fix the file, start a new run in Setup, and upload it again.",
                ],
            ),
        ),
        (
            ("Current inputs differ from saved stock",),
            "Shelf-life report or stock on hand: check the files match the configured month.",
            make_guidance(
                "shelflife",
                "stock_value_mismatch",
                "Shelf-life stock quantities differed from the snapshot",
                "Closing stock quantities could not be reconciled cleanly across pipeline steps.",
                [
                    "Verify the shelf-life report CSV for this month, start a new run in Setup, and re-upload.",
                ],
            ),
        ),
        (
            ("Secondary sales need", "Monthly secondary sales must be finite"),
            "Secondary sales: check that the file contains valid sales months and finite sales volumes.",
            make_guidance(
                "secondary",
                "invalid_secondary_data",
                "Secondary sales has missing or invalid sales data",
                "One or more rows in Month-Year or sec_vol_kl_mth (billwise) could not be read cleanly.",
                [
                    "Open Sheet1 of the secondary sales workbook and check Month-Year and sec_vol_kl_mth (billwise) for blanks, text, or total rows.",
                    "Fix the file, start a new run in Setup, and upload again.",
                ],
            ),
        ),
        (
            ("Need at least two reports with an Actionable status",),
            "Saved history: at least two months need mitigation statuses marked Actionable.",
            make_guidance(
                "history",
                "insufficient_actionable_history",
                "Saved history needs at least two months with Actionable batches",
                "Stock movement requires at least two monthly snapshots containing batches marked Actionable.",
                [
                    "Open Settled months (or Settings → Settled history) to verify prior settled snapshots include Actionable statuses.",
                ],
            ),
        ),
        (
            ("Need at least two saved reports", "No saved reports", "No saved stock snapshots for movement"),
            "Saved history: at least two monthly snapshots are required for movement history.",
            make_guidance(
                "history",
                "insufficient_history",
                "Not enough settled history snapshots",
                "FSNE needs at least one prior settled snapshot in your history folder alongside this run to compute month-on-month movement.",
                [
                    "Open Settings → Settled history and confirm your settled history folder points to your existing monthly snapshots.",
                    "Once history snapshots are in place, start the run again in Setup.",
                ],
            ),
        ),
        (
            ("Conflicting saved reports for",),
            "Saved history: duplicate snapshot files exist for the same report date.",
            make_guidance(
                "history",
                "conflicting_history_snapshots",
                "Duplicate history workbooks for the same month",
                "Two different files in your Settled history folder claim the same report date.",
                [
                    "Open Settings → Settled history to see the snapshots in your history folder.",
                    "Move or remove the duplicate workbook for that date so only one snapshot remains per month, then start a new run.",
                ],
            ),
        ),
        (
            ("Saved history ", "Saved report has none of the columns"),
            "Saved history: one of the workbooks in the history folder is invalid or missing required columns.",
            make_guidance(
                "history",
                "invalid_history_file",
                "Invalid workbook in Settled history folder",
                "A workbook inside your Settled history folder is missing required report columns or has an unreadable report_date.",
                [
                    "Open Settings → Settled history and inspect the files listed in your history folder.",
                    "Remove any unrelated Excel files or fix the damaged snapshot, then start a new run.",
                ],
            ),
        ),
        (
            ("Closing stock must be positive", "Stock must be positive and finite"),
            "Shelf-life report: Closing Stock contains zero, negative, or non-numeric values on active rows.",
            make_guidance(
                "shelflife",
                "invalid_closing_stock",
                "Shelf-life report contains invalid or non-positive Closing Stock",
                "Active rows in the shelf-life CSV must have positive numeric Closing Stock.",
                [
                    "Open the shelf-life CSV and filter Closing Stock to <= 0 (including 0.0) or non-numeric entries.",
                    "Remove or correct those rows, start a new run in Setup, and upload the fixed CSV.",
                ],
                location={"column": "Closing Stock"},
            ),
        ),
        (
            ("DB Landing value must be finite",),
            "Shelf-life report: DB Landing value contains invalid or non-numeric entries.",
            make_guidance(
                "shelflife",
                "invalid_db_landing_value",
                "Shelf-life report contains invalid DB Landing value",
                "DB Landing value must be a finite number or left blank for unpriced batches.",
                [
                    "Open the shelf-life CSV and check DB Landing value for Excel errors (such as #N/A or #DIV/0!).",
                    "Fix or clear those cells, save as CSV, and start a new run in Setup.",
                ],
                location={"column": "DB Landing value"},
            ),
        ),
        (
            ("Every batch needs an expiry date",),
            "Shelf-life report: one or more active stock rows are missing an Expiry Date.",
            make_guidance(
                "shelflife",
                "blank_expiry_date",
                "Missing Expiry Date in shelf-life report",
                "Every active stock batch needs a valid Expiry Date.",
                [
                    "Open the shelf-life CSV and filter Expiry Date to (Blanks).",
                    "Fill in the missing expiry dates or remove summary rows, save as CSV, and start a new run.",
                ],
                location={"column": "Expiry Date"},
            ),
        ),
        (
            ("The uploaded files produced no stock rows", "Report has no batches", "No saved stock in the requested cohort"),
            "Shelf-life report: no active stock batches were found.",
            make_guidance(
                "shelflife",
                "empty_stock",
                "No active stock batches found",
                "The uploaded shelf-life report produced zero active stock rows for the configured month.",
                [
                    "Check the shelf-life CSV to confirm rows with positive Closing Stock are included.",
                    "Start a new run in Setup and upload the complete CSV.",
                ],
            ),
        ),
        (
            (
                "Transfer stock must have unique",
                "Saved batch identities must be unique",
                "batch_index must be nonblank and unique",
                "batch_index must uniquely identify a batch",
                "batch_index must be unique",
            ),
            "Shelf-life report: duplicate or conflicting Town, Material Code, and Batch code entries were found.",
            make_guidance(
                "shelflife",
                "conflicting_batch_identity",
                "Duplicate or conflicting batch entries in shelf-life report",
                "Each Town + Material Code + Batch code must resolve to one consistent batch identity (same Town capitalization, Brand Name, and Expiry Date).",
                [
                    "Open the shelf-life CSV in Excel and check for blank or conflicting Town, Material Code, Batch code, Brand Name, or Expiry Date rows.",
                    "Fix the conflicting rows, save as CSV, and start a new run in Setup.",
                ],
            ),
        ),
        (
            ("A town-parent rate cannot belong to multiple brands",),
            "Shelf-life report or Product hierarchy: the same Town and parent material code appears under multiple Brand Names.",
            make_guidance(
                "shelflife",
                "multiple_brands_per_parent",
                "One parent material is linked to multiple brands in the same town",
                "A town-parent sales rate cannot be split across two different Brand Names.",
                [
                    "Check your Shelf-life CSV (Brand Name) and PH_FG.xlsx (parent_material_code) for a parent code listed under two different brands (or a blank vs filled brand).",
                    "Make the Brand Name consistent for that parent material, save, and start a new run in Setup.",
                ],
                location={"column": "Brand Name / parent_material_code"},
            ),
        ),
        (
            ("config_table must contain one non-null starting_date", "config_table has no starting_date"),
            "Run configuration: check that config_table contains a valid starting_date.",
            make_guidance(
                "config",
                "invalid_config",
                "Missing or invalid FSNE report date",
                "The run configuration did not provide a valid starting_date.",
                [
                    "Start a new run in Setup and choose the FSNE month directly in the run ticket (or fix config_table.starting_date).",
                ],
                location={"column": "config_table.starting_date"},
            ),
        ),
        (
            ("not supported between instances of 'NoneType' and 'str'",),
            "Secondary sales or shelf-life report: one or more rows have a blank town name.",
            make_guidance(
                "secondary",
                "blank_town",
                "Blank town name found in uploaded files",
                "Transfer planning encountered a blank town (usually an empty area_name (city) in Secondary sales or a blank Town in the shelf-life report).",
                [
                    "Open Secondary sales (Sheet1) and filter area_name (city) to (Blanks); fill in missing towns or exclude blanks.",
                    "Also check the Shelf-life CSV for blank Town cells.",
                    "Start a new run in Setup and upload the fixed files.",
                ],
                location={"column": "area_name (city) / Town"},
            ),
        ),
        (
            ("PermissionError", "Access is denied", "File access was denied", "WinError 5", "WinError 32", "WinError 33"),
            "File access was denied while running the calculation. Close Excel or apps using FSNE files and try again.",
            make_guidance(
                None,
                "file_locked",
                "A file was locked or access was denied",
                "Another program (such as Excel, OneDrive sync, or another FSNE window) held a file open while FSNE tried to read or write it.",
                [
                    "Close any FSNE workbooks open in Microsoft Excel and wait a moment if OneDrive is syncing.",
                    "Confirm you have write permission to your Working runs and Settled history folders in Settings.",
                    "Start a new run in Setup once the files are free.",
                ],
            ),
        ),
        (
            ("No space left on device", "Disk quota exceeded", "WinError 112"),
            "Not enough free disk space to complete the calculation. Free up space and try again.",
            make_guidance(
                None,
                "disk_full",
                "Not enough free disk space",
                "The drive storing your runs, history, or temporary files ran out of space during the calculation.",
                [
                    "Free up disk space on the drive used by FSNE (or choose a drive with more free space under Settings → Storage folders).",
                    "Start a new run in Setup.",
                ],
            ),
        ),
        (
            ("Pipeline step timed out", "TimeoutError"),
            "The calculation timed out before completing. Ensure files are stored locally (not downloading from OneDrive) and retry.",
            make_guidance(
                None,
                "timeout",
                "Calculation timed out",
                "A calculation step took longer than expected, often when OneDrive is still downloading large files or the computer is heavily loaded.",
                [
                    "Make sure your input files and FSNE folders are marked 'Always keep on this device' if stored in OneDrive.",
                    "Close heavy applications and start a new run in Setup.",
                ],
            ),
        ),
        (
            ("No matching input files", "Input directory does not exist"),
            "One or more required input files were missing from the run folder. Re-upload the files in Setup.",
            make_guidance(
                None,
                "missing_input_files",
                "Required source file was missing",
                "An expected source file could not be found in the run's input folder.",
                [
                    "Go to Setup, upload all three source files (Secondary sales, Product hierarchy, Shelf-life report), and start a new run.",
                ],
            ),
        ),
    )
    for markers, message, guidance in known_user:
        if any(marker in detail for marker in markers):
            return message, guidance

    # Anything not matched as a user-resolvable issue is flagged for developer reference.
    where = f" during {step.lower()}" if step else ""
    message = (
        f"An unexpected application error occurred{where}. "
        "See the technical details and share the FSNE log with the developer."
    )
    title = f"Unexpected error during {step.lower()}" if step else "Unexpected application error"
    return message, developer_guidance(title, detail, step=step, code="unexpected_pipeline_error")


def pipeline_message(detail: str, step: str | None = None) -> str:
    """Translate recognized pipeline failures; the full traceback stays in the log."""
    return pipeline_failure(detail, step)[0]

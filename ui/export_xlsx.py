"""Build the scoped FSNE reports workbook on demand."""

from __future__ import annotations

import datetime as dt
import io
import json
import math
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, ClassVar
from xml.sax.saxutils import escape
from zipfile import ZipFile

from openpyxl.xml import functions as ET
from xlsxwriter.utility import xl_range

from ui.export_pivot import PivotWorkbook
from ui.export_pivot_reports import (
    MOVE_MEASURES,
    extract_status_leaves,
    write_report_pivots,
)
from ui.movement_balances import snapshot_missing_counts

EXCEL_EPOCH = dt.date(1899, 12, 30)

SHEET_NAMES: tuple[str, ...] = (
    "Overview",
    "total-batch-wise",
    "total-stock-movement",
    "town-status",
    "brand-status",
    "not-actionables",
)

_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
_XML_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _excel_serial_to_date(value: Any) -> dt.date | str | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, (int, float)) and math.isfinite(value):
        try:
            return EXCEL_EPOCH + dt.timedelta(days=round(value))
        except OverflowError:
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return dt.date.fromisoformat(text[:10])
        except ValueError:
            return text
    return str(value)


def _to_excel_serial(value: Any) -> int | str | None:
    if value is None:
        return None
    if type(value) is int:
        return value
    if type(value) is float:
        return round(value) if math.isfinite(value) else None
    if isinstance(value, dt.datetime):
        return (value.date() - EXCEL_EPOCH).days
    if isinstance(value, dt.date):
        return (value - EXCEL_EPOCH).days
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return (dt.date.fromisoformat(text[:10]) - EXCEL_EPOCH).days
        except ValueError:
            return text
    return str(value)


def _format_global_filters(rules: dict | None) -> str:
    if not rules:
        return "All data included"
    labels = (("town", "towns"), ("brand", "brands"), ("material", "materials"))
    parts = []
    for key, plural in labels:
        rule = rules.get(key)
        if not isinstance(rule, dict):
            continue
        values = list(rule.get("values") or ())
        mode = "Only" if rule.get("mode") == "include" else "Exclude"
        if len(values) == 1:
            parts.append(f"{mode} {values[0] or '(Blanks)'}")
        else:
            parts.append(f"{mode} {len(values)} {plural}")
    return " · ".join(parts) if parts else "All data included"


def export_filename(meta: dict | None, payload: dict) -> str:
    """Return a clean download filename for this run or sample workbook."""
    stem = str(meta["id"]) if meta and meta.get("id") else "sample"
    snapshot = ""
    if meta and meta.get("report_date"):
        snapshot = str(meta["report_date"])[:10]
    else:
        dates = (payload.get("SERIES") or {}).get("dates") or []
        if dates:
            snapshot = str(dates[-1])[:10]
        elif (payload.get("TRANSFER") or {}).get("snapshot"):
            snapshot = str(payload["TRANSFER"]["snapshot"])[:10]
    raw = f"fsne-reports-{stem}-{snapshot}" if snapshot else f"fsne-reports-{stem}"
    clean = _FILENAME_SAFE.sub("-", raw).strip("-")
    return f"{clean or 'fsne-reports'}.xlsx"


def _load_status_slice(path: Path) -> dict:
    """Parse status.json while skipping the huge unused facet_coverage array."""
    raw = path.read_text(encoding="utf-8")
    idx = raw.find(',"facet_coverage":')
    if idx != -1:
        end_idx = raw.find(',"bdt":', idx)
        if end_idx != -1:
            try:
                return json.loads(raw[:idx] + raw[end_idx:])
            except json.JSONDecodeError:
                pass
    return json.loads(raw)


def load_payload_from_cache(cache_dir: Path) -> dict:
    """Load the scoped export slices from a wire cache dir without unpacking _v: 2 blobs."""
    from ui.wire_cache import SLICE_TO_KEY

    packed: dict[str, Any] = {}
    overview_path = cache_dir / "overview.json"
    if overview_path.is_file():
        overview = json.loads(overview_path.read_text(encoding="utf-8"))
        if isinstance(overview, dict) and "MEASURES" in overview:
            packed["MEASURES"] = overview["MEASURES"]
    for slice_name in ("status", "series", "batch", "notactionables"):
        key = SLICE_TO_KEY[slice_name]
        path = cache_dir / f"{slice_name}.json"
        if path.is_file():
            packed[key] = _load_status_slice(path) if slice_name == "status" else json.loads(path.read_text(encoding="utf-8"))
    return packed


class _WorkbookWriter:
    """Thin xlsxwriter adapter owning shared formats and consistent table styling."""

    _KIND_WIDTHS: ClassVar[dict[str, int]] = {
        "date": 13,
        "bdt": 16,
        "kl": 13,
        "int": 11,
        "dec1": 11,
        "dec2": 12,
        "dec4": 13,
        "pct_ratio": 13,
    }

    def __init__(self, stream: io.BytesIO):
        import xlsxwriter

        self.book = xlsxwriter.Workbook(
            stream,
            {
                "in_memory": True,
                "constant_memory": False,
                "nan_inf_to_errors": True,
                "strings_to_urls": False,
            },
        )
        self.formats = {
            "header": self.book.add_format({
                "bold": True, "bg_color": "#EBF0F7", "font_color": "#14161B",
                "border": 1, "border_color": "#CBD5E1", "valign": "vcenter",
            }),
            "section": self.book.add_format({
                "bold": True, "font_size": 12, "font_color": "#1B2A4A",
                "bottom": 1, "bottom_color": "#CBD5E1",
            }),
            "meta_key": self.book.add_format({"bold": True, "font_color": "#475569"}),
            "meta_val": self.book.add_format({"font_color": "#14161B"}),
            "bdt": self.book.add_format({"num_format": "#,##0.00"}),
            "kl": self.book.add_format({"num_format": "#,##0.000"}),
            "int": self.book.add_format({"num_format": "#,##0"}),
            "dec1": self.book.add_format({"num_format": "#,##0.0"}),
            "dec2": self.book.add_format({"num_format": "#,##0.00"}),
            "dec4": self.book.add_format({"num_format": "#,##0.0000"}),
            "pct_ratio": self.book.add_format({"num_format": "0.00%"}),
            "date": self.book.add_format({"num_format": "yyyy-mm-dd"}),
            "text": None,
        }

    def close(self) -> None:
        self.book.close()

    def write_cell(self, sheet, row: int, col: int, value: Any, kind: str = "text") -> None:
        if value is None:
            return
        fmt = self.formats.get(kind)
        if kind == "date":
            parsed = _excel_serial_to_date(value)
            if isinstance(parsed, dt.date):
                sheet.write_datetime(row, col, dt.datetime(parsed.year, parsed.month, parsed.day), fmt)
            elif parsed is not None:
                sheet.write_string(row, col, str(parsed))
            return
        if isinstance(value, bool):
            sheet.write_boolean(row, col, value)
            return
        if isinstance(value, (int, float)):
            if math.isfinite(value):
                sheet.write_number(row, col, value, fmt)
            return
        sheet.write_string(row, col, str(value), fmt if kind in {"meta_key", "meta_val"} else None)


def _write_overview(
    writer: _WorkbookWriter,
    payload: dict,
    meta: dict | None,
    global_filters: dict | None,
    status_extracted: dict[str, Any],
) -> None:
    sheet = writer.book.add_worksheet("Overview")
    sheet.set_column(0, 0, 26)
    status = payload.get("STATUS") or {}
    series = payload.get("SERIES") or {}
    labels: list[str] = list(status.get("labels") or ())
    groups: list[str] = list(status.get("groups") or ())
    sheet.set_column(1, max(10 + len(groups) * 6, 8), 18)

    identity = f"{meta['id']} · {meta.get('label', '')}".strip(" ·") if meta and meta.get("id") else "Sample"
    snapshot_label = labels[-1] if labels else (series.get("dates") or [""])[-1]
    plan_state = (meta or {}).get("view_label") or (meta or {}).get("plan_state") or "Pre-action plan view"

    meta_rows = [
        ("Report source", identity),
        ("Latest snapshot", snapshot_label or "—"),
        ("View state", plan_state),
        ("Global filters", _format_global_filters(global_filters)),
        ("Units", "Monetary figures are raw BDT (2 decimals) and volumes are KL (4 decimals; no unit scaling applied)."),
        ("Exported sheets", ", ".join(SHEET_NAMES)),
    ]
    for measure, projection in series.get('measures', {}).items():
        label = MOVE_MEASURES.get(measure, measure)
        if not projection.get('available') and projection.get('reason'):
            meta_rows.append((label, projection['reason']))
        missing = (snapshot_missing_counts(series['balance_data'], measure) if series.get('balance_data')
                   else projection.get('missing_rows') or {})
        for unit, count in missing.items():
            if count:
                meta_rows.append((f'{label} ({unit.upper()})', f'{count:,} rows missing saved values (figures show known saved amounts)'))
    sheet.write_string(0, 0, "FSNE Export Summary", writer.formats["section"])
    row = 1
    for key, val in meta_rows:
        sheet.write_string(row, 0, key, writer.formats["meta_key"])
        sheet.write_string(row, 1, val, writer.formats["meta_val"])
        row += 1

    # Monthly overview summary across all saved snapshots (matches Overview hero & RSL cards).
    row += 1
    sheet.write_string(row, 0, "Monthly Portfolio Summary", writer.formats["section"])
    row += 1
    monthly_headers = [
        "month",
        "stock_bdt", "exposure_bdt", "exposure_bdt_%", "lnd_fc_bdt", "lnd_fc_bdt_%",
        "stock_kl", "exposure_kl", "exposure_kl_%", "lnd_fc_kl", "lnd_fc_kl_%",
        *[f"{g} stock_bdt" for g in groups],
        *[f"{g} exposure_bdt" for g in groups],
        *[f"{g} lnd_fc_bdt" for g in groups],
        *[f"{g} stock_kl" for g in groups],
        *[f"{g} exposure_kl" for g in groups],
        *[f"{g} lnd_fc_kl" for g in groups],
        'classification_conflict_rows', 'unclassified_rows',
        'exposure_bdt_unavailable_rows', 'exposure_kl_unavailable_rows',
    ]
    monthly_kinds = [
        "text",
        "bdt", "bdt", "pct_ratio", "bdt", "pct_ratio",
        "kl", "kl", "pct_ratio", "kl", "pct_ratio",
        *(["bdt"] * len(groups) * 3),
        *(["kl"] * len(groups) * 3),
        'int', 'int', 'int', 'int',
    ]
    for c, heading in enumerate(monthly_headers):
        sheet.write_string(row, c, heading, writer.formats["header"])
    row += 1

    bdt_months = (status.get("total") or {}).get("m") or []
    kl_months = (status.get("total_kl") or {}).get("m") or []
    coverage = status.get('coverage') or []
    for idx, label in enumerate(labels):
        bdt_cells = bdt_months[idx] if idx < len(bdt_months) else None
        kl_cells = kl_months[idx] if idx < len(kl_months) else None
        if bdt_cells is None and kl_cells is None:
            continue
        bdt_cells = bdt_cells or [[0.0, 0.0, 0.0] for _ in groups]
        kl_cells = kl_cells or [[0.0, 0.0, 0.0] for _ in groups]
        s_bdt = sum(c[0] for c in bdt_cells)
        e_bdt = sum(c[1] for c in bdt_cells)
        l_bdt = sum(c[2] for c in bdt_cells)
        s_kl = sum(c[0] for c in kl_cells)
        e_kl = sum(c[1] for c in kl_cells)
        l_kl = sum(c[2] for c in kl_cells)
        diagnostics = (coverage[idx] or {}) if idx < len(coverage) else {}
        units = diagnostics.get('units', {})
        values = [
            label,
            s_bdt, e_bdt, (e_bdt / s_bdt if s_bdt else None), l_bdt, (l_bdt / s_bdt if s_bdt else None),
            s_kl, e_kl, (e_kl / s_kl if s_kl else None), l_kl, (l_kl / s_kl if s_kl else None),
            *[c[0] for c in bdt_cells],
            *[c[1] for c in bdt_cells],
            *[c[2] for c in bdt_cells],
            *[c[0] for c in kl_cells],
            *[c[1] for c in kl_cells],
            *[c[2] for c in kl_cells],
            diagnostics.get('conflict_rows'), diagnostics.get('unclassified_rows'),
            units.get('bdt', {}).get('missing_rows'), units.get('kl', {}).get('missing_rows'),
        ]
        for c, val in enumerate(values):
            writer.write_cell(sheet, row, c, val, monthly_kinds[c])
        row += 1

    # Latest snapshot brand risk drivers (matches Overview Brand drivers card).
    row += 1
    sheet.write_string(row, 0, f"Latest Snapshot Brand Risk Summary ({snapshot_label or 'Latest'})", writer.formats["section"])
    row += 1
    brand_headers = [
        "brand", "stock_bdt", "exposure_bdt", "exposure_bdt_%", "lnd_fc_bdt", "lnd_fc_bdt_%",
        "stock_kl", "exposure_kl", "lnd_fc_kl",
    ]
    brand_kinds = ["text", "bdt", "bdt", "pct_ratio", "bdt", "pct_ratio", "kl", "kl", "kl"]
    for c, heading in enumerate(brand_headers):
        sheet.write_string(row, c, heading, writer.formats["header"])
    row += 1

    brand_bdt, brand_kl = _aggregate_latest_brands(status_extracted)
    for brand in sorted(brand_bdt, key=lambda b: (-brand_bdt[b][1], -brand_bdt[b][0], b)):
        sb, eb, lb = brand_bdt[brand]
        sk, ek, lk = brand_kl.get(brand, (0.0, 0.0, 0.0))
        values = [
            brand, sb, eb, (eb / sb if sb else None), lb, (lb / sb if sb else None),
            sk, ek, lk,
        ]
        for c, val in enumerate(values):
            writer.write_cell(sheet, row, c, val, brand_kinds[c])
        row += 1


def _aggregate_latest_brands(status_extracted: dict[str, Any]) -> tuple[dict[str, list[float]], dict[str, list[float]]]:
    brand_bdt: dict[str, list[float]] = {}
    brand_kl: dict[str, list[float]] = {}
    for (_, brand, _), acc in (status_extracted.get('leaves') or {}).items():
        cur_bdt = acc[2]
        if cur_bdt:
            dst = brand_bdt.setdefault(brand, [0.0, 0.0, 0.0])
            for cell in cur_bdt:
                dst[0] += cell[0]
                dst[1] += cell[1]
                dst[2] += cell[2]
        cur_kl = acc[4]
        if cur_kl:
            dst = brand_kl.setdefault(brand, [0.0, 0.0, 0.0])
            for cell in cur_kl:
                dst[0] += cell[0]
                dst[1] += cell[1]
                dst[2] += cell[2]
    return brand_bdt, brand_kl


def _batch_column_kind(col: str) -> str:
    lower = col.lower()
    if lower in {"report_date", "expiry date"}:
        return "date"
    if lower.endswith("_%"):
        return "pct_ratio"
    if lower.endswith("_bdt"):
        return "bdt"
    if lower.endswith("_kl") or lower in {"avg_sec_m", "total_pri_sales", "total_sec_sales", "consumable_kl_2x_rate"}:
        return "kl"
    if lower == "rsl_days":
        return "int"
    if lower == "doh":
        return "dec1"
    return "text"


_KIND_DECIMALS: dict[str, int] = {
    "bdt": 2,
    "kl": 4,
    "dec1": 1,
    "dec2": 2,
    "dec4": 4,
    "pct_ratio": 4,
}


def _fmt_batch_float(value: float, decimals: int) -> str:
    if value == 0.0:
        return "0"
    rounded = round(value, decimals)
    if rounded == 0.0:
        return "0"
    if rounded.is_integer() and abs(rounded) < 1e15:
        return str(int(rounded))
    return repr(rounded)


def _prepare_batch_wise(writer: _WorkbookWriter, payload: dict, batch_frame: Any) -> dict[str, Any] | None:
    """Create the styled total-batch-wise shell in XlsxWriter and return row-stream specs."""
    if batch_frame is not None and len(batch_frame.columns) > 0:
        if "total_closing_stock_bdt" in batch_frame.columns:
            batch_frame = batch_frame.sort("total_closing_stock_bdt", descending=True, nulls_last=True)
        headers = list(batch_frame.columns)
        kinds = [_batch_column_kind(c) for c in headers]
        row_count = batch_frame.height
        rows_iter: Iterable[Sequence[Any]] = batch_frame.iter_rows()
        empty_note = "No batch rows match the active global filters."
    else:
        rows_data: list[dict] = list(payload.get("BATCH") or ())
        if not rows_data:
            headers = ["batch_index"]
            kinds = ["text"]
            row_count = 0
            rows_iter = ()
            empty_note = "No batch rows available."
        else:
            headers = list(rows_data[0].keys())
            kinds = [_batch_column_kind(c) for c in headers]
            row_count = len(rows_data)
            rows_iter = ([row.get(c) for c in headers] for row in rows_data)
            empty_note = "No batch rows available."

    sheet = writer.book.add_worksheet("total-batch-wise")
    for c, heading in enumerate(headers):
        kind = kinds[c]
        min_w = writer._KIND_WIDTHS.get(kind, 16)
        width = min(40, max(min_w, len(str(heading)) + 3))
        sheet.set_column(c, c, width, writer.formats.get(kind))
    sheet.freeze_panes(1, 0)
    sheet.set_row(0, 22)
    header_fmt = writer.formats["header"]
    for c, heading in enumerate(headers):
        sheet.write_string(0, c, str(heading), header_fmt)
    if row_count == 0:
        sheet.write_string(1, 0, empty_note, writer.formats["meta_key"])
        if headers:
            sheet.autofilter(0, 0, 1, len(headers) - 1)
        return None
    if headers:
        sheet.autofilter(0, 0, row_count, len(headers) - 1)
    sheet_idx = sheet.index
    if sheet_idx is None:
        raise ValueError("Worksheet index unavailable before workbook close")
    return {
        "sheet_path": f"xl/worksheets/sheet{sheet_idx + 1}.xml",
        "headers": headers,
        "kinds": kinds,
        "row_count": row_count,
        "rows": rows_iter,
        "date_fmt": writer.formats["date"],
    }


def _build_batch_patches(stream: io.BytesIO, spec: dict[str, Any]) -> dict[str, Any]:
    """Stream total-batch-wise rows as minimal OOXML with shared strings and column styles."""
    with ZipFile(stream) as original:
        sst_raw = original.read("xl/sharedStrings.xml")
        sheet_raw = original.read(spec["sheet_path"]).decode("utf-8")

    sst_root = ET.fromstring(sst_raw)
    sst_list: list[str] = []
    sst_map: dict[str, int] = {}
    for si in sst_root:
        text = "".join(si.itertext())
        if text not in sst_map:
            sst_map[text] = len(sst_list)
        sst_list.append(text)
    existing_count = int(sst_root.attrib.get("count", str(len(sst_list))))
    added_refs = 0

    def intern(value: str) -> int:
        nonlocal added_refs
        added_refs += 1
        idx = sst_map.get(value)
        if idx is None:
            idx = len(sst_list)
            sst_map[value] = idx
            sst_list.append(value)
        return idx

    kinds: list[str] = spec["kinds"]
    n_cols = len(kinds)
    is_date = [k == "date" for k in kinds]
    decimals = [_KIND_DECIMALS.get(k, 4) for k in kinds]
    date_xf = spec["date_fmt"]._get_xf_index()
    date_cell_prefix = f'<c s="{date_xf}"><v>'

    row_parts: list[str] = []
    r_append = row_parts.append
    isfinite = math.isfinite
    fmt_float = _fmt_batch_float
    to_serial = _to_excel_serial

    actual_rows = 0
    for row in spec["rows"]:
        actual_rows += 1
        cells = ["<row>"]
        c_append = cells.append
        for c in range(n_cols):
            val = row[c]
            if val is None:
                c_append("<c/>")
            elif is_date[c]:
                serial = to_serial(val)
                if type(serial) is int:
                    c_append(f"{date_cell_prefix}{serial}</v></c>")
                elif serial is not None:
                    c_append(f'<c t="s"><v>{intern(str(serial))}</v></c>')
                else:
                    c_append("<c/>")
            elif type(val) is float:
                if isfinite(val):
                    c_append(f"<c><v>{fmt_float(val, decimals[c])}</v></c>")
                else:
                    c_append("<c/>")
            elif type(val) is int:
                c_append(f"<c><v>{val}</v></c>")
            elif type(val) is str:
                c_append(f'<c t="s"><v>{intern(val)}</v></c>')
            elif type(val) is bool:
                c_append(f'<c t="b"><v>{1 if val else 0}</v></c>')
            elif isinstance(val, (int, float)):
                fval = float(val)
                if isfinite(fval):
                    c_append(f"<c><v>{fmt_float(fval, decimals[c])}</v></c>")
                else:
                    c_append("<c/>")
            else:
                c_append(f'<c t="s"><v>{intern(str(val))}</v></c>')
        c_append("</row>")
        r_append("".join(cells))

    full_ref = xl_range(0, 0, actual_rows, n_cols - 1)
    patched_sheet = re.sub(r'<dimension ref="[^"]*"', f'<dimension ref="{full_ref}"', sheet_raw, count=1)
    patched_sheet = patched_sheet.replace("</sheetData>", "".join(row_parts) + "</sheetData>", 1)
    sheet_bytes = patched_sheet.encode("utf-8")

    # Rebuild sharedStrings.xml preserving existing entries verbatim at their original indices.
    sst_parts = [
        (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<sst xmlns="{_SHEET_NS}" count="{existing_count + added_refs}" uniqueCount="{len(sst_list)}">'
        ),
    ]
    s_append = sst_parts.append
    for text in sst_list:
        clean = _XML_ILLEGAL.sub("", text)
        esc = escape(clean)
        if clean != clean.strip() or "\n" in clean or "\t" in clean:
            s_append(f'<si><t xml:space="preserve">{esc}</t></si>')
        else:
            s_append(f"<si><t>{esc}</t></si>")
    s_append("</sst>")
    sst_bytes = "".join(sst_parts).encode("utf-8")

    return {
        spec["sheet_path"]: lambda _raw: sheet_bytes,
        "xl/sharedStrings.xml": lambda _raw: sst_bytes,
    }


def build_workbook(
    payload: dict,
    *,
    batch_frame: Any = None,
    meta: dict | None = None,
    global_filters: dict | None = None,
) -> bytes:
    """Return the workbook with report sheets and standalone embedded PivotTable caches."""
    stream = io.BytesIO()
    writer = _WorkbookWriter(stream)
    pivots = PivotWorkbook(writer.book, writer.formats)
    status_extracted = extract_status_leaves(payload.get("STATUS") or {})
    try:
        _write_overview(writer, payload, meta, global_filters, status_extracted)
        batch_spec = _prepare_batch_wise(writer, payload, batch_frame)
        write_report_pivots(pivots, payload, status_extracted=status_extracted)
    finally:
        writer.close()
    patches = _build_batch_patches(stream, batch_spec) if batch_spec is not None else None
    return pivots.attach(stream, patches=patches, compresslevel=6)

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

from ui.export_pivot import PivotWorkbook
from ui.export_pivot_reports import MOVE_MEASURES, write_report_pivots
from ui.movement_balances import snapshot_missing_counts

EXCEL_EPOCH = dt.date(1899, 12, 30)

SHEET_NAMES: tuple[str, ...] = (
    "Overview",
    "total-batch-wise",
    "total-stock-movement",
    "town-status",
    "brand-status",
    "not-actionables",
    "rescue",
    "rebalance",
    "loading-watch",
)

ACTION_PLAN_KEYS: tuple[str, ...] = ("rescue", "rebalance", "loading-watch")

_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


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


def load_payload_from_cache(cache_dir: Path) -> dict:
    """Reconstruct the canonical, global-filter-projected payload from a wire cache dir."""
    from ui.payload_codec import unpack_payload
    from ui.wire_cache import SLICE_TO_KEY

    packed: dict[str, Any] = {}
    overview_path = cache_dir / "overview.json"
    if overview_path.is_file():
        overview = json.loads(overview_path.read_text(encoding="utf-8"))
        if isinstance(overview, dict) and "MEASURES" in overview:
            packed["MEASURES"] = overview["MEASURES"]
    for slice_name in ("status", "series", "batch", "actionplans", "notactionables"):
        key = SLICE_TO_KEY[slice_name]
        path = cache_dir / f"{slice_name}.json"
        if path.is_file():
            packed[key] = json.loads(path.read_text(encoding="utf-8"))
    return unpack_payload(packed)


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
                "constant_memory": True,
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

    def write_table(
        self,
        sheet_name: str,
        headers: Sequence[str],
        rows: Iterable[Sequence[Any]],
        col_kinds: Sequence[str] | None = None,
        *,
        empty_note: str | None = None,
    ) -> None:
        sheet = self.book.add_worksheet(sheet_name)
        kinds = list(col_kinds) if col_kinds is not None else ["text"] * len(headers)
        fmts = [self.formats.get(k) for k in kinds]
        is_date = [k == "date" for k in kinds]

        # Set column widths and frozen header before streaming rows (required for constant_memory).
        for c, heading in enumerate(headers):
            kind = kinds[c] if c < len(kinds) else "text"
            min_w = self._KIND_WIDTHS.get(kind, 16)
            width = min(40, max(min_w, len(str(heading)) + 3))
            sheet.set_column(c, c, width)
        sheet.freeze_panes(1, 0)

        header_fmt = self.formats["header"]
        sheet.set_row(0, 22)
        for c, heading in enumerate(headers):
            sheet.write_string(0, c, str(heading), header_fmt)

        write_num = sheet.write_number
        write_str = sheet.write_string
        write_bool = sheet.write_boolean
        write_dt = sheet.write_datetime
        isfinite = math.isfinite

        row_idx = 0
        for row in rows:
            row_idx += 1
            for c, value in enumerate(row):
                if value is None:
                    continue
                fmt = fmts[c]
                if is_date[c]:
                    parsed = _excel_serial_to_date(value)
                    if isinstance(parsed, dt.date):
                        write_dt(row_idx, c, dt.datetime(parsed.year, parsed.month, parsed.day), fmt)
                    elif parsed is not None:
                        write_str(row_idx, c, str(parsed))
                elif type(value) is float or type(value) is int:
                    if isfinite(value):
                        write_num(row_idx, c, value, fmt)
                elif type(value) is str:
                    write_str(row_idx, c, value)
                elif type(value) is bool:
                    write_bool(row_idx, c, value)
                elif isinstance(value, (int, float)):
                    if isfinite(value):
                        write_num(row_idx, c, float(value), fmt)
                else:
                    write_str(row_idx, c, str(value))

        if row_idx == 0 and empty_note:
            sheet.write_string(1, 0, empty_note, self.formats["meta_key"])
        if headers:
            sheet.autofilter(0, 0, max(row_idx, 1), len(headers) - 1)


def _write_overview(
    writer: _WorkbookWriter,
    payload: dict,
    meta: dict | None,
    global_filters: dict | None,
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
        ("Units", "All monetary figures are raw BDT and all volumes are KL (no rounding/unit scaling applied)."),
        ("Exported sheets", ", ".join(SHEET_NAMES)),
    ]
    plan_warning = next((page['outcomes_unavailable'] for page in payload.get('ACTIONPLANS', {}).values()
                         if page.get('outcomes_unavailable')), None)
    if plan_warning:
        meta_rows.append(('Plan outcome availability', plan_warning))
    for measure, projection in series.get('measures', {}).items():
        label = MOVE_MEASURES.get(measure, measure)
        if not projection.get('available') and projection.get('reason'):
            meta_rows.append((label, projection['reason']))
        missing = (snapshot_missing_counts(series['balance_data'], measure) if series.get('balance_data')
                   else projection.get('missing_rows') or {})
        for unit, count in missing.items():
            if count:
                meta_rows.append((f'{label} ({unit.upper()})', f'{count:,} rows missing saved values'))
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

    latest_idx = _latest_month_index(bdt_months)
    if latest_idx is not None:
        brand_bdt = _aggregate_brands_at_month(status.get("total") or {}, latest_idx)
        brand_kl = _aggregate_brands_at_month(status.get("total_kl") or {}, latest_idx)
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


def _latest_month_index(months: Sequence[Any]) -> int | None:
    for idx in range(len(months) - 1, -1, -1):
        if months[idx] is not None:
            return idx
    return None


def _aggregate_brands_at_month(tree: dict, month_idx: int) -> dict[str, list[float]]:
    totals: dict[str, list[float]] = {}
    for town in tree.get("kids") or ():
        for brand in town.get("kids") or ():
            cells = brand.get("m", [None])[month_idx] if month_idx < len(brand.get("m") or ()) else None
            if not cells:
                continue
            acc = totals.setdefault(brand["name"], [0.0, 0.0, 0.0])
            for cell in cells:
                acc[0] += cell[0]
                acc[1] += cell[1]
                acc[2] += cell[2]
    return totals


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


def _write_batch_wise(writer: _WorkbookWriter, payload: dict, batch_frame: Any) -> None:
    if batch_frame is not None and len(batch_frame.columns) > 0:
        if "total_closing_stock_bdt" in batch_frame.columns:
            batch_frame = batch_frame.sort("total_closing_stock_bdt", descending=True, nulls_last=True)
        headers = list(batch_frame.columns)
        kinds = [_batch_column_kind(c) for c in headers]
        writer.write_table(
            "total-batch-wise",
            headers,
            batch_frame.iter_rows(),
            kinds,
            empty_note="No batch rows match the active global filters.",
        )
        return

    rows_data: list[dict] = list(payload.get("BATCH") or ())
    if not rows_data:
        writer.write_table("total-batch-wise", ["batch_index"], [], ["text"], empty_note="No batch rows available.")
        return
    headers = list(rows_data[0].keys())
    kinds = [_batch_column_kind(c) for c in headers]
    writer.write_table(
        "total-batch-wise",
        headers,
        ([row.get(c) for c in headers] for row in rows_data),
        kinds,
    )


def _write_not_actionables(writer: _WorkbookWriter, payload: dict) -> None:
    na = payload.get("NOTACTIONABLES") or {}
    cols: list[str] = list(na.get("cols") or ())
    headers = ["report_date", "month_label", *cols]
    col_kind_map = {
        "days": "int",
        "stock_bdt": "bdt",
        "stock_kl": "kl",
    }
    kinds = ["date", "text", *(col_kind_map.get(c, "text") for c in cols)]

    rows: list[list[Any]] = []
    for month in na.get("months") or ():
        report_date = month.get("date")
        month_label = month.get("label")
        for raw in month.get("rows") or ():
            rows.append([report_date, month_label, *raw])

    writer.write_table(
        "not-actionables",
        headers,
        rows,
        kinds,
        empty_note="No batches marked Not actionable in the saved snapshots.",
    )


def _resolve_draft_note(
    page_key: str,
    row: dict[str, Any],
    plan_notes: dict[str, dict] | None,
) -> tuple[str | None, str | None, str | None]:
    if not plan_notes or row.get("has_plan"):
        return None, None, None
    brand = row.get("brand")
    material = str(row.get("material")) if row.get("material") is not None else None
    town = row.get("town")
    candidates = (
        ("town", json.dumps([page_key, "town", brand, material, town])),
        ("sku", json.dumps([page_key, "sku", brand, material, None])),
        ("brand", json.dumps([page_key, "brand", brand, None, None])),
    )
    for scope, k in candidates:
        note = plan_notes.get(k)
        if note is not None:
            from src.rescue import plan_status, plan_text

            cats: list[str] = list(note.get('categories') or ())
            remarks = note.get("remarks")
            return plan_text(cats, remarks), plan_status(cats), scope
    return None, None, None


def _write_action_plan(
    writer: _WorkbookWriter,
    page_key: str,
    payload: dict,
    plan_notes: dict[str, dict] | None,
    meta: dict | None,
) -> None:
    pages = payload.get("ACTIONPLANS") or {}
    if not pages and page_key == "rescue" and "RESCUE" in payload:
        page = payload["RESCUE"]
    else:
        page = pages.get(page_key)

    has_rotation = bool(page and "rot_kl" in (page.get("cols") or ()))
    headers = [
        "snapshot_date", "batch_index", "brand", "parent_material_code", "parent_desc",
        "town", "material_code", "material_desc", "batch_code", "rsl_days",
        "exposure_kl", "exposure_bdt", "lnd_fc_kl", "lnd_fc_bdt",
        *(["rotation_req_kl", "rotation_req_bdt"] if has_rotation else []),
        "cases", "action_plan", "mitigation_status", "plan_counted",
        "lm_report_date", "lm_action_plan", "lm_mitigation_status", "lm_plan_counted",
        "new_action_plan", "new_mitigation_status", "new_plan_scope",
    ]
    kinds = [
        "date", "text", "text", "text", "text",
        "text", "text", "text", "text", "int",
        "kl", "bdt", "kl", "bdt",
        *(["kl", "bdt"] if has_rotation else []),
        "dec1", "text", "text", "text",
        "date", "text", "text", "text",
        "text", "text", "text",
    ]

    if not page:
        writer.write_table(page_key, headers, [], kinds, empty_note=f"This run has no {page_key} data.")
        return

    cols: list[str] = list(page.get("cols") or ())
    has_current = bool(meta and (meta.get("accepted_revision") or meta.get("plan_upload")))
    records = [dict(zip(cols, raw, strict=False)) for raw in (page.get("rows") or ())]
    records.sort(key=lambda r: -(r.get("lnd_bdt") or 0.0))

    rows: list[list[Any]] = []
    for r in records:
        new_plan, new_status, new_scope = _resolve_draft_note(page_key, r, plan_notes)
        rows.append([
            page.get("date"), r.get("batch_index"), r.get("brand"), r.get("parent"), r.get("pdesc"),
            r.get("town"), r.get("material"), r.get("mdesc"), r.get("batch"), r.get("rsl"),
            r.get("exp_kl"), r.get("exp_bdt"), r.get("lnd_kl"), r.get("lnd_bdt"),
            *([r.get("rot_kl"), r.get("rot_bdt")] if has_rotation else []),
            r.get("cs"),
            r.get("current_plan") if has_current else None,
            r.get("current_status") if has_current else None,
            bool(r.get("current_has_plan")) if has_current else False,
            page.get("lm_date"), r.get("plan"), r.get("status"), bool(r.get("has_plan")),
            new_plan, new_status, new_scope,
        ])

    writer.write_table(
        page_key,
        headers,
        rows,
        kinds,
        empty_note=f"No {page_key} batches match the active scope.",
    )


def build_workbook(
    payload: dict,
    *,
    batch_frame: Any = None,
    meta: dict | None = None,
    global_filters: dict | None = None,
    plan_notes: dict[str, dict] | None = None,
) -> bytes:
    """Return the workbook with report sheets and their hidden PivotTable sources."""
    stream = io.BytesIO()
    writer = _WorkbookWriter(stream)
    pivots = PivotWorkbook(writer.book, writer.formats)
    try:
        _write_overview(writer, payload, meta, global_filters)
        _write_batch_wise(writer, payload, batch_frame)
        write_report_pivots(pivots, payload)
        _write_not_actionables(writer, payload)
        for key in ACTION_PLAN_KEYS:
            _write_action_plan(writer, key, payload, plan_notes, meta)
        pivots.write_sources()
    finally:
        writer.close()
    return pivots.attach(stream)

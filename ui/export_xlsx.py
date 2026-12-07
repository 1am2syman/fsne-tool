"""Build a multi-sheet Excel (.xlsx) workbook containing every FSNE report.

Kept separate from server boot and HTML rendering so xlsxwriter/polars stay
lazy-loaded until an export is requested. Every sheet follows the corresponding
UI report's semantics and reflects the active global filter projection.
"""

from __future__ import annotations

import datetime as dt
import gzip
import io
import json
import math
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

EXCEL_EPOCH = dt.date(1899, 12, 30)

SHEET_NAMES: tuple[str, ...] = (
    "Overview",
    "total-batch-wise",
    "total-stock-movement",
    "town-status",
    "brand-status",
    "transfer-candidates",
    "sales-push",
    "inventory-evolution",
    "not-actionables",
    "rescue",
    "rebalance",
    "loading-watch",
)

ACTION_PLAN_KEYS: tuple[str, ...] = ("rescue", "rebalance", "loading-watch")

_MOVE_MEASURES: tuple[tuple[str, str], ...] = (
    ("exposure", "Exposure"),
    ("lnd", "LND FC"),
    ("good_stock", "Good stock"),
)

_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_num(value: Any) -> float | int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else None
    return None


def _excel_serial_to_date(value: Any) -> dt.date | str | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, (int, float)) and math.isfinite(value):
        try:
            return EXCEL_EPOCH + dt.timedelta(days=int(round(value)))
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
    for slice_name, key in SLICE_TO_KEY.items():
        path = cache_dir / f"{slice_name}.json"
        if path.is_file():
            packed[key] = json.loads(path.read_text(encoding="utf-8"))
    return unpack_payload(packed)


def collect_evolution_flows(
    history_dir: Path,
    data_dir: Path | None,
    out_dir: Path,
    rules: dict | None = None,
) -> list[dict[str, Any]]:
    """Collect Sankey flow rows across all five evolution lenses in both BDT and KL."""
    from server import global_filters
    from src import evolution

    filters: dict[str, list[str]] = {}
    if rules:
        available = evolution.filter_options(history_dir, data_dir, out_dir)
        filters = global_filters.intersect({}, rules, available)

    rows: list[dict[str, Any]] = []
    for lens in evolution.LENSES:
        lens_id = lens["id"]
        by_unit: dict[str, dict[str, Any]] = {}
        for unit in ("bdt", "kl"):
            with (evolution.cached_artifact(history_dir, data_dir, out_dir, lens_id, unit, filters) as path,
                  gzip.open(path, 'rt', encoding='utf-8') as stream):
                try:
                    by_unit[unit] = json.load(stream)
                except ValueError as exc:
                    raise ValueError(f'Cannot read saved {lens_id} evolution in {unit.upper()}') from exc
        bdt_data = by_unit["bdt"]
        kl_data = by_unit["kl"]
        nodes = {n["id"]: n for n in (*kl_data.get("nodes", ()), *bdt_data.get("nodes", ()))}
        bdt_links = {(link['source'], link['target']): link for link in bdt_data.get('links', ())}
        kl_links = {(link['source'], link['target']): link for link in kl_data.get('links', ())}
        kl_div = float(kl_data.get("unit_div") or 1000.0)
        ordered_keys = list(dict.fromkeys([*bdt_links.keys(), *kl_links.keys()]))
        for src, dst in ordered_keys:
            src_node = nodes.get(src, {})
            dst_node = nodes.get(dst, {})
            bdt_link = bdt_links.get((src, dst))
            kl_link = kl_links.get((src, dst))
            rows.append({
                "lens_id": lens_id,
                "lens": lens["label"],
                "measure": lens["measure"],
                "month": src_node.get("month") or dst_node.get("month") or "",
                "source_id": src,
                "source": src_node.get("label", src),
                "target_id": dst,
                "target": dst_node.get("label", dst),
                "amount_bdt": float(bdt_link["value"]) if bdt_link is not None else 0.0,
                "amount_kl": float(kl_link["value"]) / kl_div if kl_link is not None else 0.0,
            })
    return rows


class _WorkbookWriter:
    """Thin xlsxwriter adapter owning shared formats and consistent table styling."""

    _KIND_WIDTHS = {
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
        if not projection.get('available') and projection.get('reason'):
            meta_rows.append((dict(_MOVE_MEASURES).get(measure, measure), projection['reason']))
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


def _first_month_index(months: Sequence[Any]) -> int | None:
    for idx, entry in enumerate(months):
        if entry is not None:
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


def _merge_movement_cells(cells: Sequence[dict | None], missing: dict | None = None) -> dict[str, Any] | None:
    present = [c for c in cells if c is not None]
    if not present:
        return None

    def _add(objs: Sequence[dict], key: str) -> float | None:
        vals = [obj[key] for obj in objs if obj.get(key) is not None]
        return float(sum(vals)) if vals else None

    kl_objs = [c.get("kl") or {} for c in present]
    out: dict[str, Any] = {}
    for unit, objs in (("bdt", present), ("kl", kl_objs)):
        lm = _add(objs, "lm")
        carried = _add(objs, "o")
        added = _add(objs, "n")
        closing = (carried or 0.0) + (added or 0.0)
        reduction = None if lm is None else lm - (carried or 0.0)
        pct = ((closing - lm) / lm * 100.0) if (lm is not None and lm > 0) else None
        partial = missing and missing.get(unit)
        out[f'opening_{unit}'] = lm
        out[f'carried_{unit}'] = None if partial else carried
        out[f'new_{unit}'] = None if partial else added
        out[f'closing_{unit}'] = closing
        out[f'net_reduction_{unit}'] = None if partial else reduction
        out[f'net_change_pct_{unit}'] = None if partial else pct
    return out


def _aggregate_movement_facets(
    facets: Sequence[dict],
    n_months: int,
    n_groups: int,
) -> list[dict[str, Any]]:
    """Aggregate measure facets into Brand, Parent, and Total month arrays."""
    def _empty() -> list[list[dict | None] | None]:
        return [None] * n_months

    def _accumulate(target: list[list[dict | None] | None], source: Sequence[Any]) -> None:
        for i, month in enumerate(source):
            if i >= n_months or month is None:
                continue
            slot = target[i]
            if slot is None:
                empty_month: list[dict | None] = [None] * n_groups
                target[i] = empty_month
                slot = empty_month
            for g, cell in enumerate(month):
                if g >= n_groups or cell is None:
                    continue
                dest = slot[g]
                if dest is None:
                    dest = {
                        "lm": None, "o": None, "n": None, "r": None,
                        "kl": {"lm": None, "o": None, "n": None, "r": None},
                    }
                    slot[g] = dest
                src_kl = cell.get("kl") or {}
                for field in ("lm", "o", "n", "r"):
                    if cell.get(field) is not None:
                        dest[field] = (dest[field] or 0.0) + float(cell[field])
                    if src_kl.get(field) is not None:
                        dest["kl"][field] = (dest["kl"][field] or 0.0) + float(src_kl[field])

    total = _empty()
    brands: dict[str, dict[str, Any]] = {}
    for facet in facets:
        b_name = facet.get("brand", "")
        p_code = str(facet.get("parent", ""))
        p_desc = facet.get("pdesc", p_code)
        b_node = brands.setdefault(b_name, {"brand": b_name, "m": _empty(), "parents": {}})
        p_node = b_node["parents"].setdefault(p_code, {"parent": p_code, "desc": p_desc, "m": _empty()})
        src_m = facet.get("m") or ()
        _accumulate(total, src_m)
        _accumulate(b_node["m"], src_m)
        _accumulate(p_node["m"], src_m)

    entries: list[dict[str, Any]] = []
    for b_name in sorted(brands):
        b_node = brands[b_name]
        entries.append({"level": "brand", "brand": b_name, "parent": "", "description": "", "m": b_node["m"]})
        for p_code in sorted(b_node["parents"]):
            p_node = b_node["parents"][p_code]
            entries.append({
                "level": "parent", "brand": b_name, "parent": p_code,
                "description": p_node["desc"], "m": p_node["m"],
            })
    entries.append({"level": "total", "brand": "Total", "parent": "", "description": "", "m": total})
    return entries


def _write_movement(writer: _WorkbookWriter, payload: dict) -> None:
    series = payload.get("SERIES") or {}
    dates: list[str] = list(series.get("dates") or ())
    opening_date: str = str(series.get("opening_date") or "")
    groups: list[str] = list(series.get("groups") or ())
    n_months, n_groups = len(dates), len(groups)

    headers = [
        "measure", "level", "brand", "parent", "description", "opening_date", "closing_date",
        "opening_bdt", "carried_bdt", "new_bdt", "closing_bdt", "net_reduction_bdt", "net_change_pct_bdt",
        "opening_kl", "carried_kl", "new_kl", "closing_kl", "net_reduction_kl", "net_change_pct_kl",
        "missing_saved_bdt_rows", "missing_saved_kl_rows",
    ]
    kinds = [
        "text", "text", "text", "text", "text", "date", "date",
        "bdt", "bdt", "bdt", "bdt", "bdt", "dec2",
        "kl", "kl", "kl", "kl", "kl", "dec2", "int", "int",
    ]

    rows: list[list[Any]] = []
    measures = series.get("measures")
    if isinstance(measures, dict) and any(
        isinstance(v, dict) and v.get("available") for v in measures.values()
    ):
        for key, label in _MOVE_MEASURES:
            proj = measures.get(key)
            if not isinstance(proj, dict) or not proj.get("available"):
                continue
            entries = _aggregate_movement_facets(proj.get("facets") or (), n_months, n_groups)
            missing = proj.get('missing_rows', {})
            for entry in entries:
                for i, month_cells in enumerate(entry["m"]):
                    if not month_cells:
                        continue
                    merged = _merge_movement_cells(month_cells, missing)
                    if merged is None:
                        continue
                    rows.append([
                        label, entry["level"], entry["brand"], entry["parent"], entry["description"],
                        dates[i - 1] if i > 0 else opening_date, dates[i],
                        merged["opening_bdt"], merged["carried_bdt"], merged["new_bdt"],
                        merged["closing_bdt"], merged["net_reduction_bdt"], merged["net_change_pct_bdt"],
                        merged["opening_kl"], merged["carried_kl"], merged["new_kl"],
                        merged["closing_kl"], merged["net_reduction_kl"], merged["net_change_pct_kl"],
                        missing.get('bdt'), missing.get('kl'),
                    ])
    else:
        entries = []
        for brand in series.get("brands") or ():
            entries.append({"level": "brand", "brand": brand.get("b", ""), "parent": "", "description": "", "m": brand.get("m") or ()})
            for parent in brand.get("p") or ():
                entries.append({"level": "parent", "brand": brand.get("b", ""), "parent": str(parent.get("c", "")), "description": parent.get("d", ""), "m": parent.get("m") or ()})
        if series.get("total"):
            entries.append({"level": "total", "brand": "All stock", "parent": "", "description": "", "m": series["total"]})
        for entry in entries:
            for i, month_cells in enumerate(entry["m"]):
                if not month_cells or i >= len(dates):
                    continue
                merged = _merge_movement_cells(month_cells)
                if merged is None:
                    continue
                rows.append([
                    "All stock", entry["level"], entry["brand"], entry["parent"], entry["description"],
                    dates[i - 1] if i > 0 else opening_date, dates[i],
                    merged["opening_bdt"], merged["carried_bdt"], merged["new_bdt"],
                    merged["closing_bdt"], merged["net_reduction_bdt"], merged["net_change_pct_bdt"],
                    merged["opening_kl"], merged["carried_kl"], merged["new_kl"],
                    merged["closing_kl"], merged["net_reduction_kl"], merged["net_change_pct_kl"],
                    None, None,
                ])

    writer.write_table(
        "total-stock-movement",
        headers,
        rows,
        kinds,
        empty_note="No movement data available for the active scope.",
    )


def _compute_doh_map(pairs: Sequence[dict], groups: Sequence[str], *, view: str) -> dict[tuple[str, ...], float | str | None]:
    """Compute exact DOH (days) per hierarchy key, matching drawStatus() in template.html."""
    accs: dict[tuple[str, ...], list[float]] = {}  # [covered_stock, rate]

    def _add(key: tuple[str, ...], vol: float, rate: float | None) -> None:
        if rate is None:
            return
        acc = accs.get(key)
        if acc is None:
            accs[key] = [vol, rate]
        else:
            acc[0] += vol
            acc[1] += rate

    seen: set[tuple[str, str]] = set()
    for pair in pairs:
        stock_by_rsl = pair.get("stock") or {}
        vol = sum(float(stock_by_rsl.get(g) or 0.0) for g in groups)
        if not (vol > 0):
            continue
        town = str(pair.get("t") or "")
        brand = str(pair.get("b") or "")
        parent = str(pair.get("p") or "")
        tp = (town, parent)
        if tp in seen:
            continue
        seen.add(tp)
        rate = pair.get("rate")
        rate_f = float(rate) if rate is not None else None
        _add(("total",), vol, rate_f)
        if view == "town":
            _add(("0", town), vol, rate_f)
            _add(("1", town, brand), vol, rate_f)
            _add(("2", town, brand, parent), vol, rate_f)
        else:
            _add(("0", brand), vol, rate_f)
            _add(("1", brand, town), vol, rate_f)
            _add(("2", brand, town, parent), vol, rate_f)

    result: dict[tuple[str, ...], float | str | None] = {}
    for key, (covered, rate) in accs.items():
        if not covered:
            result[key] = None
        elif rate > 0:
            result[key] = covered / rate * 30.0
        else:
            result[key] = "∞"
    return result


def _status_cells_at(node: dict, idx: int | None, n_groups: int) -> list[list[float]]:
    if idx is None:
        return [[0.0, 0.0, 0.0] for _ in range(n_groups)]
    months = node.get("m") or ()
    cells = months[idx] if idx < len(months) else None
    if not cells:
        return [[0.0, 0.0, 0.0] for _ in range(n_groups)]
    return cells


def _add_rsl_matrix(dest: list[list[float]], src: Sequence[Sequence[float]]) -> None:
    for g, cell in enumerate(src):
        dest[g][0] += cell[0]
        dest[g][1] += cell[1]
        dest[g][2] += cell[2]


def _status_row_values(
    snapshot: str,
    level: str,
    town: str,
    brand: str,
    parent_code: str,
    parent_desc: str,
    bdt_cur: Sequence[Sequence[float]],
    bdt_open: Sequence[Sequence[float]],
    kl_cur: Sequence[Sequence[float]],
    kl_open: Sequence[Sequence[float]],
    doh: float | str | None,
) -> list[Any]:
    return [
        snapshot, level, town, brand, parent_code, parent_desc, doh,
        *[c[0] for c in bdt_cur], sum(c[0] for c in bdt_cur), sum(c[0] for c in bdt_open),
        *[c[1] for c in bdt_cur], sum(c[1] for c in bdt_cur), sum(c[1] for c in bdt_open),
        *[c[2] for c in bdt_cur], sum(c[2] for c in bdt_cur), sum(c[2] for c in bdt_open),
        *[c[0] for c in kl_cur], sum(c[0] for c in kl_cur), sum(c[0] for c in kl_open),
        *[c[1] for c in kl_cur], sum(c[1] for c in kl_cur), sum(c[1] for c in kl_open),
        *[c[2] for c in kl_cur], sum(c[2] for c in kl_cur), sum(c[2] for c in kl_open),
    ]


def _write_status_sheet(writer: _WorkbookWriter, payload: dict, *, view: str) -> None:
    sheet_name = "town-status" if view == "town" else "brand-status"
    status = payload.get("STATUS") or {}
    groups: list[str] = list(status.get("groups") or ())
    labels: list[str] = list(status.get("labels") or ())
    n_groups = len(groups)
    tree_bdt = status.get("total") or {}
    tree_kl = status.get("total_kl") or {}

    headers = [
        "snapshot", "level", "town", "brand", "parent_code", "parent_desc", "doh_days",
        *[f"{g} stock_bdt" for g in groups], "total_stock_bdt", "opening_stock_bdt",
        *[f"{g} exposure_bdt" for g in groups], "total_exposure_bdt", "opening_exposure_bdt",
        *[f"{g} lnd_bdt" for g in groups], "total_lnd_bdt", "opening_lnd_bdt",
        *[f"{g} stock_kl" for g in groups], "total_stock_kl", "opening_stock_kl",
        *[f"{g} exposure_kl" for g in groups], "total_exposure_kl", "opening_exposure_kl",
        *[f"{g} lnd_kl" for g in groups], "total_lnd_kl", "opening_lnd_kl",
    ]
    block_len = n_groups + 2
    kinds = [
        "text", "text", "text", "text", "text", "text", "dec1",
        *(["bdt"] * (block_len * 3)),
        *(["kl"] * (block_len * 3)),
    ]

    latest_idx = _latest_month_index(tree_bdt.get("m") or ())
    first_idx = _first_month_index(tree_bdt.get("m") or ())
    if latest_idx is None:
        writer.write_table(sheet_name, headers, [], kinds, empty_note="No saved snapshots available.")
        return

    snapshot = labels[latest_idx] if latest_idx < len(labels) else ""
    doh_pairs = ((payload.get("SERIES") or {}).get("doh") or {}).get("pairs") or ()
    doh_map = _compute_doh_map(doh_pairs, groups, view=view)

    # Index KL tree nodes by (town, brand, parent_code) for exact O(1) lookup.
    kl_by_key: dict[tuple[str, ...], dict] = {(): tree_kl}
    for t in tree_kl.get("kids") or ():
        kl_by_key[(t["name"],)] = t
        for b in t.get("kids") or ():
            kl_by_key[(t["name"], b["name"])] = b
            for p in b.get("kids") or ():
                kl_by_key[(t["name"], b["name"], str(p.get("code", "")))] = p

    rows: list[list[Any]] = []
    if view == "town":
        rows.append(_status_row_values(
            snapshot, "total", "All towns", "", "", "",
            _status_cells_at(tree_bdt, latest_idx, n_groups),
            _status_cells_at(tree_bdt, first_idx, n_groups),
            _status_cells_at(tree_kl, latest_idx, n_groups),
            _status_cells_at(tree_kl, first_idx, n_groups),
            doh_map.get(("total",)),
        ))
        towns = sorted(
            tree_bdt.get("kids") or (),
            key=lambda n: (-sum(c[0] for c in _status_cells_at(n, latest_idx, n_groups)), n["name"]),
        )
        for t in towns:
            t_name = t["name"]
            t_kl = kl_by_key.get((t_name,), {})
            rows.append(_status_row_values(
                snapshot, "town", t_name, "", "", "",
                _status_cells_at(t, latest_idx, n_groups), _status_cells_at(t, first_idx, n_groups),
                _status_cells_at(t_kl, latest_idx, n_groups), _status_cells_at(t_kl, first_idx, n_groups),
                doh_map.get(("0", t_name)),
            ))
            brands = sorted(
                t.get("kids") or (),
                key=lambda n: (-sum(c[0] for c in _status_cells_at(n, latest_idx, n_groups)), n["name"]),
            )
            for b in brands:
                b_name = b["name"]
                b_kl = kl_by_key.get((t_name, b_name), {})
                rows.append(_status_row_values(
                    snapshot, "brand", t_name, b_name, "", "",
                    _status_cells_at(b, latest_idx, n_groups), _status_cells_at(b, first_idx, n_groups),
                    _status_cells_at(b_kl, latest_idx, n_groups), _status_cells_at(b_kl, first_idx, n_groups),
                    doh_map.get(("1", t_name, b_name)),
                ))
                parents = sorted(
                    b.get("kids") or (),
                    key=lambda n: (-sum(c[0] for c in _status_cells_at(n, latest_idx, n_groups)), n["name"]),
                )
                for p in parents:
                    p_code = str(p.get("code", ""))
                    p_kl = kl_by_key.get((t_name, b_name, p_code), {})
                    rows.append(_status_row_values(
                        snapshot, "parent", t_name, b_name, p_code, p["name"],
                        _status_cells_at(p, latest_idx, n_groups), _status_cells_at(p, first_idx, n_groups),
                        _status_cells_at(p_kl, latest_idx, n_groups), _status_cells_at(p_kl, first_idx, n_groups),
                        doh_map.get(("2", t_name, b_name, p_code)),
                    ))
    else:
        # Brand -> Town -> Parent hierarchy (matches brand-status default order).
        def _zero() -> list[list[float]]:
            return [[0.0, 0.0, 0.0] for _ in range(n_groups)]

        by_brand: dict[str, dict[str, Any]] = {}
        for t in tree_bdt.get("kids") or ():
            t_name = t["name"]
            for b in t.get("kids") or ():
                b_name = b["name"]
                b_kl = kl_by_key.get((t_name, b_name), {})
                b_entry = by_brand.setdefault(b_name, {
                    "bdt_cur": _zero(), "bdt_open": _zero(), "kl_cur": _zero(), "kl_open": _zero(),
                    "towns": [],
                })
                b_bdt_cur = _status_cells_at(b, latest_idx, n_groups)
                b_bdt_open = _status_cells_at(b, first_idx, n_groups)
                b_kl_cur = _status_cells_at(b_kl, latest_idx, n_groups)
                b_kl_open = _status_cells_at(b_kl, first_idx, n_groups)
                _add_rsl_matrix(b_entry["bdt_cur"], b_bdt_cur)
                _add_rsl_matrix(b_entry["bdt_open"], b_bdt_open)
                _add_rsl_matrix(b_entry["kl_cur"], b_kl_cur)
                _add_rsl_matrix(b_entry["kl_open"], b_kl_open)
                b_entry["towns"].append((t_name, b, b_kl))

        rows.append(_status_row_values(
            snapshot, "total", "", "All brands", "", "",
            _status_cells_at(tree_bdt, latest_idx, n_groups),
            _status_cells_at(tree_bdt, first_idx, n_groups),
            _status_cells_at(tree_kl, latest_idx, n_groups),
            _status_cells_at(tree_kl, first_idx, n_groups),
            doh_map.get(("total",)),
        ))
        for b_name in sorted(by_brand, key=lambda name: (-sum(c[0] for c in by_brand[name]["bdt_cur"]), name)):
            b_entry = by_brand[b_name]
            rows.append(_status_row_values(
                snapshot, "brand", "", b_name, "", "",
                b_entry["bdt_cur"], b_entry["bdt_open"], b_entry["kl_cur"], b_entry["kl_open"],
                doh_map.get(("0", b_name)),
            ))
            towns_sorted = sorted(
                b_entry["towns"],
                key=lambda item: (-sum(c[0] for c in _status_cells_at(item[1], latest_idx, n_groups)), item[0]),
            )
            for t_name, b_node, b_kl in towns_sorted:
                rows.append(_status_row_values(
                    snapshot, "town", t_name, b_name, "", "",
                    _status_cells_at(b_node, latest_idx, n_groups), _status_cells_at(b_node, first_idx, n_groups),
                    _status_cells_at(b_kl, latest_idx, n_groups), _status_cells_at(b_kl, first_idx, n_groups),
                    doh_map.get(("1", b_name, t_name)),
                ))
                parents = sorted(
                    b_node.get("kids") or (),
                    key=lambda n: (-sum(c[0] for c in _status_cells_at(n, latest_idx, n_groups)), n["name"]),
                )
                for p in parents:
                    p_code = str(p.get("code", ""))
                    p_kl = kl_by_key.get((t_name, b_name, p_code), {})
                    rows.append(_status_row_values(
                        snapshot, "parent", t_name, b_name, p_code, p["name"],
                        _status_cells_at(p, latest_idx, n_groups), _status_cells_at(p, first_idx, n_groups),
                        _status_cells_at(p_kl, latest_idx, n_groups), _status_cells_at(p_kl, first_idx, n_groups),
                        doh_map.get(("2", b_name, t_name, p_code)),
                    ))

    writer.write_table(sheet_name, headers, rows, kinds)


def _transfer_status(src: dict, reasons: dict) -> str:
    before = src.get("before")
    after = src.get("after")
    if before is None:
        return "Needs sales evidence"
    if before <= 1e-9:
        return "Can sell locally"
    if after is not None and after <= 1e-9:
        return "No stock left at assessment"
    if src.get("sug"):
        return "Partial improvement · needs another action"
    rej = src.get("rej") or {}
    if rej:
        first_key = next(iter(rej))
        return str(reasons.get(first_key, first_key))
    return "No beneficial transfer found"


def _write_transfer(writer: _WorkbookWriter, payload: dict) -> None:
    transfer = payload.get("TRANSFER") or {}
    scols: list[str] = list(transfer.get("scols") or ())
    dcols: list[str] = list(transfer.get("dcols") or ())
    reasons: dict = transfer.get("reasons") or {}

    headers = [
        "snapshot_id", "source_town", "material_code", "material", "brand", "source_batch",
        "source_rsl_days", "source_stock_kl", "source_exposure_kl", "source_exposure_bdt",
        "assessment_kind", "assessment_days", "batch_remaining_keep_kl", "batch_remaining_plan_kl",
        "dest_town", "proposed_kl", "two_town_remaining_keep_kl", "two_town_remaining_move_kl",
        "net_improvement_kl", "spare_sales_kl", "existing_stock_kl", "child_rate_kl_month",
        "result", "rejection_counts", "policy_version",
    ]
    kinds = [
        "date", "text", "text", "text", "text", "text",
        "int", "kl", "kl", "bdt",
        "text", "int", "kl", "kl",
        "text", "kl", "kl", "kl",
        "kl", "kl", "kl", "kl",
        "text", "text", "text",
    ]

    rows: list[list[Any]] = []
    for raw in transfer.get("src") or ():
        s = dict(zip(scols, raw, strict=False))
        sug_list = [dict(zip(dcols, d, strict=False)) for d in (s.get("sug") or ())]
        dests: Sequence[dict | None] = sug_list or (None,)
        status_text = _transfer_status(s, reasons)
        rej_json = json.dumps(s.get("rej") or {}, separators=(",", ":"))
        for d in dests:
            rows.append([
                transfer.get("snapshot"), s.get("town"), s.get("code"), s.get("material"), s.get("brand"),
                s.get("batch"), s.get("rsl"), s.get("kl"), s.get("exp_kl"), s.get("exp_bdt"),
                s.get("assessment"), s.get("days"), s.get("before"), s.get("after"),
                d.get("town") if d else None, d.get("qty") if d else None,
                d.get("before") if d else None, d.get("after") if d else None,
                d.get("benefit") if d else None, d.get("room") if d else None,
                d.get("queue") if d else None, d.get("rate") if d else None,
                status_text, rej_json, transfer.get("policy"),
            ])

    writer.write_table(
        "transfer-candidates",
        headers,
        rows,
        kinds,
        empty_note="No transfer candidates available for the active scope.",
    )


def _write_sales_push(writer: _WorkbookWriter, payload: dict) -> None:
    sp = payload.get("SALESPUSH") or {}
    cols: list[str] = list(sp.get("cols") or ())
    scenarios: list[dict] = list(sp.get("scenarios") or ())

    scen_headers = [h for c in scenarios for h in (f"{c['id']}_sales_kl", f"{c['id']}_residual_kl")]
    headers = [
        "snapshot", "town", "material_code", "material", "brand", "batches", "stock_kl",
        "baseline_kl_week", "simple_required_kl_week", "required_total_kl_week",
        "required_incremental_kl_week", "required_uplift", "solver_status", "review_state",
        "reason_codes", "required_vs_observed_peak", "observed_peak_kl_week", "observed_peak_month",
        "recent_3m_kl_week", "recent_months_observed", "history_window_months",
        "history_observed_months", "calendar_gap_months", "winsorized_months", "ambiguous_peak_months",
        *scen_headers,
        "deadline_kind", "deadline_days", "deadline_date", "rate_basis", "max_uplift_searched",
        "uplift_tolerance", "history_caveats", "assumption_note", "policy_version",
    ]
    kinds = [
        "date", "text", "text", "text", "text", "int", "kl",
        "kl", "kl", "kl",
        "kl", "dec2", "text", "text",
        "text", "text", "dec4", "text",
        "dec4", "int", "int",
        "int", "int", "int", "int",
        *(["kl"] * len(scen_headers)),
        "text", "int", "date", "text", "dec2",
        "dec4", "text", "text", "text",
    ]

    assumption_note = "uplift multipliers are assumptions; modeled quantities, not financial outcomes"
    rows: list[list[Any]] = []
    for raw in sp.get("rows") or ():
        r = dict(zip(cols, raw, strict=False))
        sales = r.get("sales") or ()
        resid = r.get("resid") or ()
        scen_vals: list[Any] = []
        for idx in range(len(scenarios)):
            scen_vals.append(sales[idx] if idx < len(sales) else None)
            scen_vals.append(resid[idx] if idx < len(resid) else None)
        rows.append([
            sp.get("snapshot"), r.get("town"), r.get("code"), r.get("material"), r.get("brand"),
            r.get("batches"), r.get("kl"), r.get("week"), r.get("simple"), r.get("total"),
            r.get("incr"), r.get("uplift"), r.get("solver"), r.get("review"),
            r.get("reasons"), r.get("hcmp"), r.get("peak"), r.get("pkm"),
            r.get("recent"), r.get("rmo"), r.get("win"),
            r.get("obs"), r.get("gap"), r.get("adj"), r.get("amb"),
            *scen_vals,
            sp.get("deadline_kind"), sp.get("deadline_days"), sp.get("deadline_date"),
            sp.get("rate_basis"), sp.get("max_uplift"), sp.get("tolerance"),
            sp.get("hist_caveats"), assumption_note, sp.get("policy"),
        ])

    writer.write_table(
        "sales-push",
        headers,
        rows,
        kinds,
        empty_note="No sales-push pools available for the active scope.",
    )


def _write_evolution(writer: _WorkbookWriter, flows: Sequence[dict[str, Any]] | None) -> None:
    headers = [
        "lens_id", "lens", "measure", "month",
        "source_id", "source", "target_id", "target",
        "amount_bdt", "amount_kl",
    ]
    kinds = ["text", "text", "text", "text", "text", "text", "text", "text", "bdt", "kl"]
    rows = [
        [
            f.get("lens_id"), f.get("lens"), f.get("measure"), f.get("month"),
            f.get("source_id"), f.get("source"), f.get("target_id"), f.get("target"),
            f.get("amount_bdt"), f.get("amount_kl"),
        ]
        for f in (flows or ())
    ]
    writer.write_table(
        "inventory-evolution",
        headers,
        rows,
        kinds,
        empty_note="No inventory evolution flows available.",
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
    has_current = bool(meta and meta.get("plan_upload"))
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
    evolution_flows: Sequence[dict[str, Any]] | None = None,
) -> bytes:
    """Build the complete 12-sheet FSNE Excel workbook and return its raw .xlsx bytes."""
    stream = io.BytesIO()
    writer = _WorkbookWriter(stream)
    try:
        _write_overview(writer, payload, meta, global_filters)
        _write_batch_wise(writer, payload, batch_frame)
        _write_movement(writer, payload)
        _write_status_sheet(writer, payload, view="town")
        _write_status_sheet(writer, payload, view="brand")
        _write_transfer(writer, payload)
        _write_sales_push(writer, payload)
        _write_evolution(writer, evolution_flows)
        _write_not_actionables(writer, payload)
        for key in ACTION_PLAN_KEYS:
            _write_action_plan(writer, key, payload, plan_notes, meta)
    finally:
        writer.close()
    return stream.getvalue()

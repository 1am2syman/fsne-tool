"""MBL Company Depot FG (SAP ZFSNE) and Primary Sales (MCSI Mode_Pri) engine.

Scope invariants:
- Active inventory scope is strictly Unrestricted + GIT Stock.
  Blocked, In Quality, and Returns stocks are excluded from all active metrics,
  totals, charts, and batch tables.
- SAP's `Status M+1` column is quarantined as a broken diagnostic only; true
  Elapsed F-S-N-E is recomputed from MFG Date, SLED/BBD, and BBD thresholds.
- SAP Value (BDT) is factory/depot cost and is never summed with Distributor
  DB Landing value.
"""

from __future__ import annotations

import calendar
import math
import re
import zipfile
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.utils.exceptions import InvalidFileException

COMPANY_FG_VERSION = 3

# Exact SAP populated shelf-life thresholds (Fresh max, Slow max, Non max, Exp).
BBD_RULES: dict[int, tuple[float, float, float, float]] = {
    9: (3.0, 5.0, 6.0, 9.0),
    15: (4.5, 7.5, 11.25, 15.0),
    18: (5.0, 10.0, 13.0, 18.0),
    24: (7.0, 12.0, 18.0, 24.0),
    30: (9.0, 15.0, 23.0, 30.0),
    36: (11.0, 18.0, 25.0, 36.0),
}

FSNE_ORDER: tuple[str, ...] = ("Fresh", "Slow Moving", "Non Moving", "Expired")
AGE_BAND_ORDER: tuple[str, ...] = ("0-1M", "1-3M", "3-6M", "6-12M", "12-18M", ">18M", "Undated")
DOH_BAND_ORDER: tuple[str, ...] = (
    "0-30d",
    "30-60d",
    "60-90d",
    "90-180d",
    ">180d",
    "Zero Rate / ∞",
    "No Primary / Unmapped",
)
OVER_60D_BANDS: frozenset[str] = frozenset({"60-90d", "90-180d", ">180d", "Zero Rate / ∞"})

_MONTH_NUM = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MON_YYYY_RE = re.compile(r"^([A-Za-z]{3})[-/ ](\d{2,4})$")
_ISO_DATE_IN_NAME_RE = re.compile(r"(20\d{2})[._-](\d{2})[._-](\d{2})")
_DMY_DATE_IN_NAME_RE = re.compile(r"(?<!\d)(\d{2})[._-](\d{2})[._-](20\d{2})(?!\d)")


def find_company_stock_file(data_dir: Path) -> Path | None:
    """Find the company depot FG workbook (company_stock.xlsx or *zfsne*.xlsx)."""
    if not data_dir.is_dir():
        return None
    candidates = sorted(
        p for p in data_dir.iterdir()
        if p.is_file() and not p.name.startswith("~$") and p.suffix.lower() in {".xlsx", ".xlsm"}
    )
    for p in candidates:
        if p.stem.lower() == "company_stock":
            return p
    for p in candidates:
        if "zfsne" in p.name.lower():
            return p
    return None


def find_company_primary_file(data_dir: Path) -> Path | None:
    """Find the optional MCSI primary sales workbook (company_primary.xlsx or *mode_pri*.xlsx)."""
    if not data_dir.is_dir():
        return None
    candidates = sorted(
        p for p in data_dir.iterdir()
        if p.is_file() and not p.name.startswith("~$") and p.suffix.lower() in {".xlsx", ".xlsm"}
    )
    for p in candidates:
        if p.stem.lower() == "company_primary":
            return p
    for p in candidates:
        low = p.name.lower()
        if "mode_pri" in low or "pri_month" in low:
            return p
    return None


def _to_float(val: Any) -> float:
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        out = float(val)
        return out if math.isfinite(out) else 0.0
    text = str(val).replace(",", "").strip()
    if not text:
        return 0.0
    try:
        out = float(text)
        return out if math.isfinite(out) else 0.0
    except ValueError:
        return 0.0


def _parse_strict_float(val: Any, sheet_name: str, row_num: int) -> float:
    """Parse a required numeric volume cell, failing loudly on malformed or non-finite values."""
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        out = float(val)
        if not math.isfinite(out):
            raise ValueError(f"Primary sales cell on sheet '{sheet_name}' row {row_num} has non-finite value {val!r}.")
        return out
    text = str(val).replace(",", "").strip()
    if not text:
        return 0.0
    try:
        out = float(text)
    except ValueError as exc:
        raise ValueError(
            f"Primary sales cell on sheet '{sheet_name}' row {row_num} has invalid numeric value {text!r}."
        ) from exc
    if not math.isfinite(out):
        raise ValueError(f"Primary sales cell on sheet '{sheet_name}' row {row_num} has non-finite value {text!r}.")
    return out


def _to_code(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (int, float)):
        if math.isfinite(float(val)) and float(val).is_integer():
            return str(int(val))
        return str(val).strip()
    return str(val).strip()


def _parse_sap_date(val: Any) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    text = str(val).strip()
    if not text or text in {"00.00.0000", "00/00/0000", "0", "-"}:
        return None
    token = text.split()[0]
    for fmt in ("%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d-%b-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(token, fmt).date()
        except ValueError:
            continue
    return None


def parse_date_from_filename(name: str) -> date | None:
    """Extract YYYY-MM-DD or DD-MM-YYYY date from a workbook filename."""
    m = _ISO_DATE_IN_NAME_RE.search(name)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    m2 = _DMY_DATE_IN_NAME_RE.search(name)
    if m2:
        try:
            return date(int(m2.group(3)), int(m2.group(2)), int(m2.group(1)))
        except ValueError:
            pass
    return None


def _infer_as_of(path: Path, max_mfg: date | None) -> tuple[date, str]:
    from_name = parse_date_from_filename(path.name)
    if from_name is not None:
        return from_name, "filename"
    if max_mfg is not None:
        return max_mfg, "max_mfg"
    return date.today(), "today"


def _normalize_kl_per_unit(raw_unit: float, sku: str, kl_map: dict[str, float] | None) -> tuple[float, str]:
    """Return (kl_per_unit, source) normalizing SAP's mixed KL/Litre Unit column."""
    if kl_map and sku in kl_map and kl_map[sku] > 0:
        return kl_map[sku], "ph_fg"
    if raw_unit <= 0:
        return 0.0, "missing"
    # SAP ZFSNE stores small packs in KL (<=0.002) and larger packs in Litres (>0.002).
    if raw_unit <= 0.002:
        return raw_unit, "sap_kl"
    return raw_unit / 1000.0, "sap_litre"


def classify_elapsed_fsne(elapsed_m: float | None, bbd_m: float | None, rsl_days: int | None) -> tuple[str, float | None]:
    """Compute true Elapsed F-S-N-E status and % shelf-life elapsed."""
    if rsl_days is not None and rsl_days <= 0:
        pct = 100.0 if (elapsed_m is None or not bbd_m) else round((elapsed_m / bbd_m) * 100.0, 1)
        return "Expired", max(100.0, pct)
    if elapsed_m is None or bbd_m is None or bbd_m <= 0:
        return "Fresh", None
    pct = round(max(0.0, (elapsed_m / bbd_m) * 100.0), 1)
    bbd_int = round(bbd_m)
    if bbd_int in BBD_RULES:
        f_max, s_max, _, e_max = BBD_RULES[bbd_int]
        if elapsed_m >= e_max:
            return "Expired", pct
        if elapsed_m > s_max:
            return "Non Moving", pct
        if elapsed_m > f_max:
            return "Slow Moving", pct
        return "Fresh", pct
    if pct >= 100.0:
        return "Expired", pct
    if pct > 50.0:
        return "Non Moving", pct
    if pct > 30.0:
        return "Slow Moving", pct
    return "Fresh", pct


def classify_age_band(elapsed_m: float | None) -> str:
    if elapsed_m is None:
        return "Undated"
    if elapsed_m < 1.0:
        return "0-1M"
    if elapsed_m < 3.0:
        return "1-3M"
    if elapsed_m < 6.0:
        return "3-6M"
    if elapsed_m < 12.0:
        return "6-12M"
    if elapsed_m < 18.0:
        return "12-18M"
    return ">18M"


def classify_rsl_band(rsl_days: int | None) -> str:
    if rsl_days is None:
        return "Undated"
    if rsl_days <= 0:
        return "Expired"
    if rsl_days < 90:
        return "< 3M"
    if rsl_days < 180:
        return "3M - 6M"
    if rsl_days <= 300:
        return "6M - 10M"
    return "> 10M"


def classify_doh_band(doh_days: float | None, *, unresolved: bool = False) -> str:
    if unresolved:
        return "No Primary / Unmapped"
    if doh_days is None:
        return "Zero Rate / ∞"
    if doh_days <= 30.0:
        return "0-30d"
    if doh_days <= 60.0:
        return "30-60d"
    if doh_days <= 90.0:
        return "60-90d"
    if doh_days <= 180.0:
        return "90-180d"
    return ">180d"


def load_ph_maps(data_dir: Path) -> dict[str, Any]:
    """Load PH_FG.xlsx sheet 1 keeping first occurrence per material_code (matching src/ph.py)."""
    empty: dict[str, Any] = {
        "kl_map": {},
        "parent_map": {},
        "explicit_parent_skus": set(),
        "parent_desc": {},
    }
    ph_path = data_dir / "PH_FG.xlsx"
    if not ph_path.is_file():
        return empty
    try:
        wb = openpyxl.load_workbook(ph_path, read_only=True, data_only=True)
        ws = wb.worksheets[0] if wb.worksheets else None
        if ws is None:
            wb.close()
            return empty
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if not header:
            wb.close()
            return empty
        idx = {str(v).strip(): i for i, v in enumerate(header) if v is not None}
        if "material_code" not in idx:
            wb.close()
            return empty
        c_mat = idx["material_code"]
        c_vol = idx.get("volume")
        c_parent = idx.get("parent_material_code")
        c_desc = idx.get("material_desc")
        kl_map: dict[str, float] = {}
        parent_map: dict[str, str] = {}
        explicit_parent_skus: set[str] = set()
        parent_desc: dict[str, str] = {}
        seen_codes: set[str] = set()
        for row in rows:
            code = _to_code(row[c_mat] if c_mat < len(row) else None)
            if not code or code in seen_codes:
                continue
            seen_codes.add(code)
            if c_vol is not None and c_vol < len(row):
                vol_ml = _to_float(row[c_vol])
                if vol_ml > 0:
                    kl_map[code] = vol_ml / 1_000_000.0
            p_raw = _to_code(row[c_parent] if c_parent is not None and c_parent < len(row) else None)
            if p_raw:
                parent = p_raw
                explicit_parent_skus.add(code)
            else:
                parent = code
            parent_map[code] = parent
            if c_desc is not None and c_desc < len(row):
                desc = str(row[c_desc] or "").strip()
                if desc and (code == parent or parent not in parent_desc):
                    parent_desc[parent] = desc
        wb.close()
        return {
            "kl_map": kl_map,
            "parent_map": parent_map,
            "explicit_parent_skus": explicit_parent_skus,
            "parent_desc": parent_desc,
        }
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, InvalidFileException):
        return empty


def load_ph_kl_map(data_dir: Path) -> dict[str, float]:
    """Load material_code -> kl_per_unit from PH_FG.xlsx when present."""
    return load_ph_maps(data_dir)["kl_map"]


def parse_zfsne(
    path: Path,
    *,
    as_of: date | None = None,
    kl_per_unit_map: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Parse SAP ZFSNE depot FG workbook into strictly active (Unrestricted + GIT) slices."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet_name = "Data" if "Data" in wb.sheetnames else wb.sheetnames[0]
        ws = wb[sheet_name]
        header_idx: dict[str, int] | None = None
        header_row_num = 0
        raw_rows: list[tuple[Any, ...]] = []
        for r_num, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if header_idx is None:
                names = {str(v).strip(): i for i, v in enumerate(row) if v is not None and str(v).strip()}
                if {"Depot", "Material Code", "Unrestricted", "GIT Stock"} <= names.keys():
                    header_idx = names
                    header_row_num = r_num
            else:
                raw_rows.append(row)
        if header_idx is None:
            raise ValueError(
                "ZFSNE workbook is missing required columns (Depot, Material Code, Unrestricted, GIT Stock)."
            )
    finally:
        wb.close()

    def col(row: tuple[Any, ...], name: str) -> Any:
        i = header_idx.get(name)
        return row[i] if i is not None and i < len(row) else None

    # First pass: infer snapshot date if omitted, and capture complete SKU -> Brand map
    # (including retired 2025 predecessor SKUs) strictly for historical demand curves.
    max_mfg: date | None = None
    brand_sku_map: dict[str, str] = {}
    parsed_raw: list[dict[str, Any]] = []
    for row in raw_rows:
        depot = _to_code(col(row, "Depot"))
        sku = _to_code(col(row, "Material Code"))
        if not depot or not sku:
            continue
        brand = str(col(row, "Brand") or "").strip() or "UNKNOWN"
        brand_sku_map[sku] = brand
        unrest_qty = _to_float(col(row, "Unrestricted"))
        git_qty = _to_float(col(row, "GIT Stock"))
        mfg = _parse_sap_date(col(row, "MFG"))
        # Only active Unrestricted/GIT rows may inform max_mfg fallback so Blocked-only rows never shift as_of.
        if mfg and (unrest_qty > 0 or git_qty > 0) and (max_mfg is None or mfg > max_mfg):
            max_mfg = mfg
        parsed_raw.append({
            "depot": depot,
            "sku": sku,
            "desc": str(col(row, "Material Description") or "").strip() or sku,
            "brand": brand,
            "category": str(col(row, "Category") or "").strip(),
            "sloc": str(col(row, "Storage Loc.") or "").strip(),
            "batch": _to_code(col(row, "Batch")),
            "unit_raw": _to_float(col(row, "Unit")),
            "unit_val": _to_float(col(row, "Value")),
            "unrest_qty": unrest_qty,
            "git_qty": git_qty,
            "blocked_qty": _to_float(col(row, "Blocked")),
            "quality_qty": _to_float(col(row, "In Quality")),
            "returns_qty": _to_float(col(row, "Returns")),
            "sled": _parse_sap_date(col(row, "SLED/BBD")),
            "mfg": mfg,
            "actual_bbd": _to_float(col(row, "Actual BBD")),
            "sap_status_m1": str(col(row, "Status M+1") or "").strip(),
            "sap_exp_col": str(col(row, "Exp") or "").strip(),
        })

    if as_of is not None:
        snap_date, as_of_src = as_of, "explicit"
    else:
        snap_date, as_of_src = _infer_as_of(path, max_mfg)

    # Detect conflicting valid SLEDs for the same (Material, Batch) across depots.
    sled_by_mb: dict[tuple[str, str], set[date]] = defaultdict(set)
    for r in parsed_raw:
        if r["sled"] and (r["unrest_qty"] > 0 or r["git_qty"] > 0):
            sled_by_mb[(r["sku"], r["batch"])].add(r["sled"])
    conflicting_mb = {k for k, v in sled_by_mb.items() if len(v) > 1}

    active_slices: list[dict[str, Any]] = []
    excluded_blocked_rows = 0
    ph_kl_hits = 0

    for r in parsed_raw:
        if r["blocked_qty"] > 0 or r["quality_qty"] > 0 or r["returns_qty"] > 0:
            excluded_blocked_rows += 1

        kl_per_unit, kl_src = _normalize_kl_per_unit(r["unit_raw"], r["sku"], kl_per_unit_map)
        if kl_src == "ph_fg":
            ph_kl_hits += 1

        mfg: date | None = r["mfg"]
        sled: date | None = r["sled"]
        bbd_m = r["actual_bbd"] if r["actual_bbd"] > 0 else None
        if bbd_m is None and mfg and sled and sled > mfg:
            bbd_m = round((sled - mfg).days / 30.4375, 1)

        elapsed_m = round(max(0.0, (snap_date - mfg).days / 30.4375), 2) if mfg else None
        rsl_days = (sled - snap_date).days if sled else None
        fsne, elapsed_pct = classify_elapsed_fsne(elapsed_m, bbd_m, rsl_days)
        age_band = classify_age_band(elapsed_m)
        rsl_band = classify_rsl_band(rsl_days)
        days_to_300d = (rsl_days - 300) if rsl_days is not None else None
        is_conflict = (r["sku"], r["batch"]) in conflicting_mb

        for bucket, qty in (("Unrestricted", r["unrest_qty"]), ("GIT", r["git_qty"])):
            if qty <= 0:
                continue
            bdt = round(qty * r["unit_val"], 2)
            kl_exact = qty * kl_per_unit
            kl = round(kl_exact, 4)
            undated = sled is None
            active_slices.append({
                "depot": r["depot"],
                "sku": r["sku"],
                "desc": r["desc"],
                "brand": r["brand"],
                "sloc": r["sloc"],
                "batch": r["batch"],
                "bucket": bucket,
                "qty_units": round(qty, 3),
                "bdt": bdt,
                "kl": kl,
                "kl_exact": kl_exact,
                "kl_src": kl_src,
                "mfg": mfg.isoformat() if mfg else "",
                "sled": sled.isoformat() if sled else "",
                "undated": undated,
                "sled_conflict": is_conflict,
                "bbd_m": round(bbd_m, 1) if bbd_m is not None else None,
                "elapsed_m": elapsed_m,
                "elapsed_pct": elapsed_pct,
                "age_band": age_band,
                "rsl_days": rsl_days,
                "rsl_band": rsl_band,
                "days_to_300d": days_to_300d,
                "fsne": fsne,
                "sap_status_m1": r["sap_status_m1"],
            })

    return {
        "as_of": snap_date.isoformat(),
        "as_of_src": as_of_src,
        "sheet": sheet_name,
        "header_row": header_row_num,
        "slices": active_slices,
        "brand_sku_map": brand_sku_map,
        "excluded_blocked_rows": excluded_blocked_rows,
        "ph_kl_hits": ph_kl_hits,
        "conflicting_mb_count": len(conflicting_mb),
    }


def _parse_mon_yyyy(val: Any) -> str | None:
    if isinstance(val, (datetime, date)):
        return f"{val.year:04d}-{val.month:02d}"
    if val is None:
        return None
    m = _MON_YYYY_RE.fullmatch(str(val).strip())
    if not m:
        return None
    mon = _MONTH_NUM.get(m.group(1).lower())
    if not mon:
        return None
    yr = int(m.group(2))
    if yr < 100:
        yr += 2000
    return f"{yr:04d}-{mon:02d}"


def _ym_label(ym: str) -> str:
    yr, mo = int(ym[:4]), int(ym[5:7])
    return f"{_MONTH_ABBR[mo - 1]}-{yr % 100:02d}"


def _resolve_complete_months(
    all_months: list[str],
    national_by_month: dict[str, float],
    as_of: date | None = None,
) -> tuple[list[str], str | None]:
    """Return (complete_months, partial_month) using strict closed-month cutoff rules.

    When `as_of` is known:
    - Any month strictly after `as_of`'s month is excluded (no future leakage).
    - `as_of`'s own month is admitted ONLY when `as_of` is the last calendar day of that month;
      otherwise it is treated as partial MTD and excluded.
    When `as_of` is None (standalone validation), flag an obvious < 25% trailing MTD stub.
    """
    complete = list(all_months)
    partial_month: str | None = None

    if as_of is not None:
        snap_ym = f"{as_of.year:04d}-{as_of.month:02d}"
        complete = [ym for ym in complete if ym <= snap_ym]
        if complete and complete[-1] == snap_ym:
            dim = calendar.monthrange(as_of.year, as_of.month)[1]
            if as_of.day < dim:
                partial_month = complete.pop()
    elif len(complete) >= 4:
        last_ym = complete[-1]
        prior3 = [national_by_month[m] for m in complete[-4:-1] if national_by_month.get(m, 0.0) > 0]
        if prior3 and national_by_month.get(last_ym, 0.0) < 0.25 * (sum(prior3) / len(prior3)):
            partial_month = complete.pop()

    return complete, partial_month


def _find_long_volume_col(low: list[str]) -> int | None:
    for i, name in enumerate(low):
        if name == "pri_vol_kl_mth (mcsi)":
            return i
    for i, name in enumerate(low):
        if "pri_vol" in name:
            return i
    return None


def _parse_long_parent_primary(wb: openpyxl.Workbook, *, as_of: date | None = None) -> dict[str, Any] | None:
    """Parse long-format national primary workbook (LATEST_PARENT_MATERIAL_CODE x Month-Year)."""
    parent_month_kl: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    known_parents: set[str] = set()
    national_by_month_raw: dict[str, float] = defaultdict(float)
    seen_months: set[str] = set()
    seen_parent_months: set[tuple[str, str]] = set()
    sheets_read: list[str] = []
    blank_parent_kl = 0.0
    returns_kl = 0.0
    matched_header = False

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        c_parent: int | None = None
        c_month: int | None = None
        c_vol: int | None = None
        has_extra_grain = False
        current_parent = ""
        repeat_labels = False
        prev_raw_parent: str | None = None
        last_ym_for_parent: dict[str, str] = {}
        sheet_seen_pairs: set[tuple[str, str]] = set()

        for r_num, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if c_parent is None:
                low = [str(v).strip().lower() if v is not None else "" for v in row]
                p_idx = (
                    low.index("latest_parent_material_code")
                    if "latest_parent_material_code" in low
                    else (low.index("parent_material_code") if "parent_material_code" in low else None)
                )
                m_idx = low.index("month-year") if "month-year" in low else None
                v_idx = _find_long_volume_col(low)
                if p_idx is not None and m_idx is not None and v_idx is not None:
                    c_parent, c_month, c_vol = p_idx, m_idx, v_idx
                    has_extra_grain = any(k in low for k in ("depot_name", "material_code", "city_name", "region_name"))
                    matched_header = True
                    sheets_read.append(sheet_name)
                continue

            if all(v is None or (isinstance(v, str) and not v.strip()) for v in row):
                continue

            raw_p = row[c_parent] if c_parent < len(row) else None
            raw_m = row[c_month] if c_month is not None and c_month < len(row) else None
            raw_v = row[c_vol] if c_vol is not None and c_vol < len(row) else None

            ym = _parse_mon_yyyy(raw_m)

            if raw_p is not None:
                p_txt = _to_code(raw_p)
                p_low = p_txt.lower()
                if p_low in {"grand total", "total"} or p_low.endswith(" total"):
                    current_parent = ""
                    prev_raw_parent = None
                    continue
                if not p_txt or p_low in {"(blank)", "blank"}:
                    current_parent = ""
                    prev_raw_parent = ""
                else:
                    if prev_raw_parent == p_txt:
                        repeat_labels = True
                    current_parent = p_txt
                    prev_raw_parent = p_txt
            elif current_parent:
                # In repeat-label exports, or when a non-repeat month repeats or jumps backward
                # without an extra sub-grain column, None marks the OLAP (blank) parent group.
                prev_ym = last_ym_for_parent.get(current_parent)
                if repeat_labels or (not has_extra_grain and ym and prev_ym and ym <= prev_ym):
                    current_parent = ""

            if not ym:
                continue

            val = _parse_strict_float(raw_v, sheet_name, r_num)
            pair = (current_parent, ym)

            # Across sheets, skip already-recorded (parent, month) pairs to avoid overlap double-counting
            # while preserving distinct parents that appear on another tab for the same month.
            if pair in seen_parent_months and pair not in sheet_seen_pairs:
                continue
            sheet_seen_pairs.add(pair)
            seen_months.add(ym)
            if current_parent:
                known_parents.add(current_parent)
                last_ym_for_parent[current_parent] = ym

            if val == 0.0:
                continue
            if val < 0.0:
                returns_kl += val
            national_by_month_raw[ym] += val
            if current_parent:
                parent_month_kl[current_parent][ym] += val
            else:
                blank_parent_kl += val

        seen_parent_months.update(sheet_seen_pairs)

    if not matched_header:
        return None
    if not seen_months:
        raise ValueError(
            "Primary sales workbook has LATEST_PARENT_MATERIAL_CODE / Month-Year headers "
            "but contains no valid Mon-YYYY rows."
        )
    if not known_parents:
        raise ValueError(
            "Primary sales workbook has no populated LATEST_PARENT_MATERIAL_CODE rows. "
            "Expand LATEST_PARENT_MATERIAL_CODE and Month-Year before saving."
        )

    all_months = sorted(seen_months)
    national_by_month = {ym: round(national_by_month_raw.get(ym, 0.0), 4) for ym in all_months}
    complete_months, partial_month = _resolve_complete_months(all_months, national_by_month, as_of=as_of)

    return {
        "mode": "national_parent",
        "scale_factor": 1.0,
        "sheets": sheets_read,
        "all_months": all_months,
        "complete_months": complete_months,
        "partial_month": partial_month,
        "jash_share": None,
        "blank_parent_kl": round(blank_parent_kl, 4),
        "returns_kl": round(returns_kl, 4),
        "national_by_month": national_by_month,
        "jash_by_month": {},
        "known_parents": sorted(known_parents),
        "known_skus": [],
        "parent_month_kl": {k: dict(v) for k, v in parent_month_kl.items()},
        "sku_month_kl": {},
        "brand_month_kl": {},
    }


def _parse_wide_pivot_primary(
    wb: openpyxl.Workbook,
    *,
    brand_sku_map: dict[str, str] | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Parse legacy wide MCSI Mode_Pri OLAP PivotTable (depot_name x material_code x Mon-YYYY columns)."""
    depot_month_kl: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    sku_month_kl: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    parent_month_kl: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    expanded_depots: set[str] = set()
    seen_months: set[str] = set()
    sheets_read: list[str] = []

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        header_col_depot: int | None = None
        header_col_sku: int | None = None
        header_col_parent: int | None = None
        month_cols: list[tuple[int, str]] = []
        current_depot = ""
        sheet_new_months: set[str] = set()

        for row in ws.iter_rows(values_only=True):
            if header_col_depot is None:
                low = [str(v).strip().lower() if v is not None else "" for v in row]
                has_mat = "material_code" in low
                has_par = "latest_parent_material_code" in low or "parent_material_code" in low
                if "depot_name" in low and (has_mat or has_par):
                    header_col_depot = low.index("depot_name")
                    header_col_sku = low.index("material_code") if has_mat else None
                    if "latest_parent_material_code" in low:
                        header_col_parent = low.index("latest_parent_material_code")
                    elif "parent_material_code" in low:
                        header_col_parent = low.index("parent_material_code")
                    for idx, cell in enumerate(row):
                        ym = _parse_mon_yyyy(cell)
                        if ym and ym not in seen_months:
                            month_cols.append((idx, ym))
                            sheet_new_months.add(ym)
                    sheets_read.append(sheet_name)
                continue

            if not month_cols:
                break

            raw_depot = row[header_col_depot] if header_col_depot < len(row) else None
            raw_sku = row[header_col_sku] if header_col_sku is not None and header_col_sku < len(row) else None
            raw_parent = row[header_col_parent] if header_col_parent is not None and header_col_parent < len(row) else None
            dep_txt = str(raw_depot).strip() if raw_depot is not None else ""
            if dep_txt.lower() in {"grand total", "total"}:
                continue
            if dep_txt:
                current_depot = dep_txt
            if not current_depot:
                continue

            sku = _to_code(raw_sku)
            is_sku_row = bool(sku) and sku.lower() not in {"(blank)", "blank", "total", "grand total"}
            parent = _to_code(raw_parent)
            is_parent_row = bool(parent) and parent.lower() not in {"(blank)", "blank", "total", "grand total"}
            if is_sku_row or is_parent_row:
                expanded_depots.add(current_depot)

            for c_idx, ym in month_cols:
                val = _to_float(row[c_idx] if c_idx < len(row) else None)
                if val == 0.0:
                    continue
                depot_month_kl[current_depot][ym] += val
                if is_sku_row:
                    sku_month_kl[sku][ym] += val
                if is_parent_row:
                    parent_month_kl[parent][ym] += val

        seen_months.update(sheet_new_months)

    if not seen_months:
        raise ValueError(
            "Primary sales workbook must contain either long-format "
            "(LATEST_PARENT_MATERIAL_CODE, Month-Year, pri_vol_kl_mth (mcsi)) "
            "or a depot_name / material_code table with Mon-YYYY columns."
        )
    if not sku_month_kl and not parent_month_kl:
        raise ValueError(
            "Primary sales PivotTable is collapsed at depot level with no material or parent material rows. "
            "Export in long format (LATEST_PARENT_MATERIAL_CODE, Month-Year, pri_vol_kl_mth (mcsi)) "
            "or expand the depots before saving."
        )

    all_months = sorted(seen_months)
    national_by_month: dict[str, float] = {}
    jash_by_month: dict[str, float] = {}
    for ym in all_months:
        nat = sum(v.get(ym, 0.0) for v in depot_month_kl.values())
        jash = sum(v.get(ym, 0.0) for dep, v in depot_month_kl.items() if "jash" in dep.lower())
        if nat <= 0:
            base = parent_month_kl if parent_month_kl else sku_month_kl
            nat = sum(v.get(ym, 0.0) for v in base.values())
            jash = nat
        national_by_month[ym] = round(nat, 4)
        jash_by_month[ym] = round(jash, 4)

    complete_months, partial_month = _resolve_complete_months(all_months, national_by_month, as_of=as_of)

    active_depots = {
        dep for dep, md in depot_month_kl.items()
        if sum(abs(md.get(m, 0.0)) for m in complete_months) > 1e-6
    }
    all_expanded = bool(active_depots) and active_depots <= expanded_depots

    total_nat = sum(national_by_month[m] for m in complete_months)
    total_jash = sum(jash_by_month[m] for m in complete_months)
    jash_share = (total_jash / total_nat) if total_nat > 0 and total_jash > 0 else 1.0
    if jash_share <= 0.01:
        jash_share = 1.0

    brand_month_kl: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    if brand_sku_map:
        for sku, m_dict in sku_month_kl.items():
            brand = brand_sku_map.get(sku)
            if not brand:
                continue
            for ym, val in m_dict.items():
                brand_month_kl[brand][ym] += val

    if all_expanded and parent_month_kl:
        mode = "national_parent"
        scale_factor = 1.0
        reported_jash: float | None = None
    elif all_expanded:
        mode = "national_sku"
        scale_factor = 1.0
        reported_jash = None
    else:
        non_jash_expanded = [d for d in expanded_depots if "jash" not in d.lower()]
        if non_jash_expanded or not expanded_depots:
            raise ValueError(
                "Primary sales PivotTable is partially expanded across some depots while other depots remain collapsed. "
                "Export the standard long-format national parent table (LATEST_PARENT_MATERIAL_CODE, Month-Year, "
                "pri_vol_kl_mth (mcsi)) or expand all depots."
            )
        mode = "jash_proxy_sku"
        scale_factor = 1.0 / jash_share
        reported_jash = round(jash_share, 5)

    return {
        "mode": mode,
        "scale_factor": scale_factor,
        "sheets": sheets_read,
        "all_months": all_months,
        "complete_months": complete_months,
        "partial_month": partial_month,
        "jash_share": reported_jash,
        "blank_parent_kl": 0.0,
        "returns_kl": 0.0,
        "national_by_month": national_by_month,
        "jash_by_month": jash_by_month,
        "known_parents": sorted(parent_month_kl),
        "known_skus": sorted(sku_month_kl),
        "parent_month_kl": {k: dict(v) for k, v in parent_month_kl.items()},
        "sku_month_kl": {k: dict(v) for k, v in sku_month_kl.items()},
        "brand_month_kl": {k: dict(v) for k, v in brand_month_kl.items()},
    }


def parse_primary_mcsi(
    path: Path,
    *,
    brand_sku_map: dict[str, str] | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Sanitize MCSI Mode_Pri workbook into deduplicated national monthly KL series.

    Supports:
    - Standard monthly long-horizon national parent export:
      `LATEST_PARENT_MATERIAL_CODE`, `Month-Year`, `pri_vol_kl_mth (mcsi)` (e.g. 56M Apr-2022..Nov-2026).
    - Legacy wide OLAP depot x material PivotTable exports (multi-sheet overlap deduplication,
      additive blank-city rows, JASH proxy scaling when non-JASH depots are collapsed).
    """
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        long_result = _parse_long_parent_primary(wb, as_of=as_of)
        if long_result is not None:
            return long_result
        return _parse_wide_pivot_primary(wb, brand_sku_map=brand_sku_map, as_of=as_of)
    finally:
        wb.close()


def _shift_ym(ym: str, delta_months: int) -> str:
    yr, mo = int(ym[:4]), int(ym[5:7])
    total = yr * 12 + (mo - 1) + delta_months
    return f"{total // 12:04d}-{(total % 12) + 1:02d}"


def _classify_triplet_season(triplet: tuple[int, int, int]) -> str:
    """Tag Winter / Summer / Monsoon from a contiguous 3-month calendar window (1..12)."""
    winter_hits = sum(1 for m in triplet if m in (9, 10, 11, 12, 1))
    summer_hits = sum(1 for m in triplet if m in (2, 3, 4, 5))
    monsoon_hits = sum(1 for m in triplet if m in (6, 7, 8))
    if winter_hits >= 2:
        return "Winter"
    if summer_hits >= 2:
        return "Summer"
    if monsoon_hits >= 2:
        return "Monsoon"
    return "Seasonal"


def forward_deplete_days(
    unrest_kl: float,
    monthly_demand: dict[int, float],
    as_of: date,
    *,
    flat_monthly_rate: float = 0.0,
    max_days: float = 730.0,
) -> tuple[float | None, bool]:
    """Walk forward day-by-day from as_of consuming unrest_kl.

    Seasonal monthly_demand[mo] depletes at `month_KL / calendar_days(y, mo)` per day;
    flat_monthly_rate depletes consistently at `flat_monthly_rate / 30.0` per day across
    all calendar months (including 28-day February). Returns `(days, capped_at_max)`.
    """
    if unrest_kl <= 0:
        return 0.0, False
    has_seasonal = sum(max(0.0, v) for v in monthly_demand.values()) > 1e-9
    has_flat = flat_monthly_rate > 1e-9
    if not has_seasonal and not has_flat:
        return None, False

    rem = unrest_kl
    days_acc = 0.0
    cur_y, cur_m, cur_day = as_of.year, as_of.month, as_of.day
    for step in range(25):
        dim = calendar.monthrange(cur_y, cur_m)[1]
        avail_days = (dim - cur_day + 1) if step == 0 else dim
        seas_cap = max(0.0, monthly_demand.get(cur_m, 0.0)) * (avail_days / dim) if has_seasonal else 0.0
        flat_cap = (flat_monthly_rate / 30.0) * avail_days if has_flat else 0.0
        month_cap = seas_cap + flat_cap
        if month_cap >= rem and month_cap > 1e-9:
            exact = days_acc + (rem / month_cap) * avail_days
            if exact >= max_days:
                return round(max_days, 1), True
            return round(exact, 1), False
        rem -= month_cap
        days_acc += avail_days
        if days_acc >= max_days:
            return round(max_days, 1), True
        cur_m += 1
        if cur_m > 12:
            cur_m = 1
            cur_y += 1
    return round(max_days, 1), True


def expected_kl_over_days(
    monthly_demand: dict[int, float],
    as_of: date,
    horizon_days: int = 60,
    *,
    flat_monthly_rate: float = 0.0,
) -> float:
    """Compute cumulative expected demand (KL) over the next `horizon_days` starting at `as_of`."""
    if horizon_days <= 0:
        return 0.0
    rem_days = float(horizon_days)
    total = 0.0
    cur_y, cur_m, cur_day = as_of.year, as_of.month, as_of.day
    step = 0
    while rem_days > 1e-9:
        dim = calendar.monthrange(cur_y, cur_m)[1]
        avail = float((dim - cur_day + 1) if step == 0 else dim)
        take = min(avail, rem_days)
        total += max(0.0, monthly_demand.get(cur_m, 0.0)) * (take / dim)
        if flat_monthly_rate > 0:
            total += (flat_monthly_rate / 30.0) * take
        rem_days -= take
        step += 1
        cur_m += 1
        if cur_m > 12:
            cur_m = 1
            cur_y += 1
    return round(total, 2)


def compute_seasonal_profile(
    monthly_kl: dict[str, float],
    complete_months: list[str],
    unrest_kl: float,
    as_of: date,
    scale_factor: float = 1.0,
) -> dict[str, Any]:
    """Approach C: 2-year contiguous 3-month seasonality rule + forward calendar-matched DOH.

    Rule (zero statistical jargon):
    1. Take the 2 most recent consecutive complete 12-month windows (L = latest 12M, P = prior 12M).
       Require all 24 months present, L > 0.1 KL, P > 0.1 KL, and L >= P / 2.
    2. Test all 12 contiguous 3-month calendar sets (Jan-Mar ... Dec-Feb, wrapping Dec-Jan).
       Flag Seasonal iff the same 3 neighboring months make up >= 40% in BOTH years.
    3. Seasonal forward demand: expected KL(m) = L * (latest_share[m] + prior_share[m]) / 2,
       walked forward day-by-day from `as_of` (capped at 730d with `doh_capped` flag).
    4. Everything else uses Trailing 3M national primary rate (`30 * KL / avg_3m`, capped at 730d).
    """
    if not complete_months:
        return {
            "is_seasonal": False,
            "season_tag": "",
            "peak_window": "",
            "peak_months": [],
            "latest_peak_pct": None,
            "prior_peak_pct": None,
            "yoy_pct": None,
            "first_sale_ym": None,
            "next_60d_kl": 0.0,
            "trailing3_doh": None,
            "trailing3_capped": False,
            "annual12_doh": None,
            "annual12_capped": False,
            "forward_doh": None,
            "forward_capped": False,
            "peak_trough": None,
            "top3_share": None,
            "cycles_used": 0,
            "l12_kl": 0.0,
            "p12_kl": 0.0,
            "rate_3m": 0.0,
            "rate_3m_exact": 0.0,
            "recommended_doh": None,
            "doh_capped": False,
            "method": "No Rate",
            "history_status": "no_primary",
            "expected_monthly_kl": {},
            "curve": [],
        }

    month_set = set(complete_months)
    pos_months = [m for m in complete_months if monthly_kl.get(m, 0.0) > 1e-6]
    first_sale_ym = pos_months[0] if pos_months else None

    last3 = complete_months[-3:]
    rate_3m_exact = (sum(max(0.0, monthly_kl.get(m, 0.0)) for m in last3) / max(1, len(last3))) * scale_factor

    end_ym = complete_months[-1]
    l_win = [_shift_ym(end_ym, o) for o in range(-11, 1)]
    p_win = [_shift_ym(end_ym, o) for o in range(-23, -11)]
    has_l12 = all(m in month_set for m in l_win)
    has_24m = has_l12 and all(m in month_set for m in p_win)

    if has_l12:
        l_by_mo = {int(m[5:7]): max(0.0, monthly_kl.get(m, 0.0)) * scale_factor for m in l_win}
        l12_kl = sum(l_by_mo.values())
        rate_12m = l12_kl / 12.0
    else:
        last12 = complete_months[-12:]
        rate_12m = (sum(max(0.0, monthly_kl.get(m, 0.0)) for m in last12) / max(1, len(last12))) * scale_factor
        l12_kl = rate_12m * 12.0
        l_by_mo = {}

    if has_24m:
        p_by_mo = {int(m[5:7]): max(0.0, monthly_kl.get(m, 0.0)) * scale_factor for m in p_win}
        p12_kl = sum(p_by_mo.values())
    else:
        p_by_mo = {}
        p12_kl = 0.0

    # Trailing 3M DOH (full precision, consistent 730d cap).
    trailing3_doh: float | None = None
    trailing3_capped = False
    if rate_3m_exact > 1e-9:
        raw_t3 = (unrest_kl / rate_3m_exact) * 30.0
        if raw_t3 >= 730.0:
            trailing3_doh, trailing3_capped = 730.0, True
        else:
            trailing3_doh = round(raw_t3, 1)

    annual12_doh: float | None = None
    annual12_capped = False
    if rate_12m > 1e-9:
        raw_a12 = (unrest_kl / rate_12m) * 30.0
        if raw_a12 >= 730.0:
            annual12_doh, annual12_capped = 730.0, True
        else:
            annual12_doh = round(raw_a12, 1)

    is_seasonal = False
    season_tag = ""
    peak_window = ""
    peak_months: list[str] = []
    latest_peak_pct: float | None = None
    prior_peak_pct: float | None = None
    top3_share: float | None = None
    peak_trough: float | None = None
    expected_monthly_kl: dict[int, float] = {}
    cycles_used = 0
    history_status = "ok"

    if not has_24m:
        history_status = "insufficient_history"
    elif l12_kl <= 0.1 or p12_kl <= 0.1:
        history_status = "no_sales" if l12_kl <= 0.1 else "recent_launch"
    elif l12_kl < p12_kl / 2.0:
        history_status = "volume_drop"
    else:
        cycles_used = 2
        sh_l = {mo: l_by_mo[mo] / l12_kl for mo in range(1, 13)}
        sh_p = {mo: p_by_mo[mo] / p12_kl for mo in range(1, 13)}

        # Test all 12 contiguous 3-month calendar windows (wrapping Dec-Jan).
        best_triplet: tuple[int, int, int] = (1, 2, 3)
        best_min_share = -1.0
        best_sl = 0.0
        best_sp = 0.0
        for start_mo in range(1, 13):
            triplet = (start_mo, (start_mo % 12) + 1, ((start_mo + 1) % 12) + 1)
            sl = sum(sh_l[m] for m in triplet)
            sp = sum(sh_p[m] for m in triplet)
            mn = min(sl, sp)
            if mn > best_min_share or (mn == best_min_share and (sl + sp) > (best_sl + best_sp)):
                best_min_share = mn
                best_triplet = triplet
                best_sl = sl
                best_sp = sp

        avg_sh = {mo: (sh_l[mo] + sh_p[mo]) / 2.0 for mo in range(1, 13)}
        expected_monthly_kl = {mo: l12_kl * avg_sh[mo] for mo in range(1, 13)}
        latest_peak_pct = round(best_sl * 100.0, 1)
        prior_peak_pct = round(best_sp * 100.0, 1)
        top3_share = round(((best_sl + best_sp) / 2.0) * 100.0, 1)

        sorted_shares = sorted(avg_sh.values(), reverse=True)
        bottom6_avg = sum(sorted_shares[-6:]) / 6.0
        peak_avg = sum(sorted_shares[:3]) / 3.0
        peak_trough = round(peak_avg / max(bottom6_avg, 1e-4), 1)

        if best_min_share >= 0.40:
            is_seasonal = True
            season_tag = _classify_triplet_season(best_triplet)
            peak_months = [_MONTH_ABBR[m - 1] for m in best_triplet]
            peak_window = f"{peak_months[0]}–{peak_months[2]}"

    forward_doh: float | None = None
    forward_capped = False
    if expected_monthly_kl:
        forward_doh, forward_capped = forward_deplete_days(unrest_kl, expected_monthly_kl, as_of)

    if is_seasonal:
        recommended_doh = forward_doh
        doh_capped = forward_capped
        method = "Fwd Seasonal"
        next_60d_kl = expected_kl_over_days(expected_monthly_kl, as_of, 60)
    elif trailing3_doh is not None:
        recommended_doh = trailing3_doh
        doh_capped = trailing3_capped
        method = "Trailing 3M"
        next_60d_kl = round(rate_3m_exact * 2.0, 2)
    else:
        recommended_doh = None
        doh_capped = False
        method = "Zero Rate"
        next_60d_kl = 0.0

    yoy_pct = round(((l12_kl / p12_kl) - 1.0) * 100.0, 1) if (has_24m and p12_kl > 0.1) else None
    curve = [
        {"ym": ym, "label": _ym_label(ym), "kl": round(max(0.0, monthly_kl.get(ym, 0.0)) * scale_factor, 3)}
        for ym in complete_months
    ]
    return {
        "is_seasonal": is_seasonal,
        "season_tag": season_tag,
        "peak_window": peak_window,
        "peak_months": peak_months,
        "latest_peak_pct": latest_peak_pct,
        "prior_peak_pct": prior_peak_pct,
        "yoy_pct": yoy_pct,
        "first_sale_ym": first_sale_ym,
        "next_60d_kl": next_60d_kl,
        "trailing3_doh": trailing3_doh,
        "trailing3_capped": trailing3_capped,
        "annual12_doh": annual12_doh,
        "annual12_capped": annual12_capped,
        "forward_doh": forward_doh,
        "forward_capped": forward_capped,
        "peak_trough": peak_trough,
        "top3_share": top3_share,
        "cycles_used": cycles_used,
        "l12_kl": round(l12_kl, 2),
        "p12_kl": round(p12_kl, 2),
        "rate_3m": round(rate_3m_exact, 4),
        "rate_3m_exact": rate_3m_exact,
        "recommended_doh": recommended_doh,
        "doh_capped": doh_capped,
        "method": method,
        "history_status": history_status,
        "expected_monthly_kl": expected_monthly_kl,
        "curve": curve,
    }

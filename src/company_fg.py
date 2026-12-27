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
import re
import zipfile
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.utils.exceptions import InvalidFileException

COMPANY_FG_VERSION = 1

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
DOH_BAND_ORDER: tuple[str, ...] = ("0-30d", "30-60d", "60-90d", "90-180d", ">180d", "No Rate / ∞")

_MONTH_NUM = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MON_YYYY_RE = re.compile(r"^([A-Za-z]{3})[-/ ](\d{2,4})$")
_ISO_DATE_IN_NAME_RE = re.compile(r"(20\d{2})[_-](\d{2})[_-](\d{2})")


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
        return float(val)
    text = str(val).replace(",", "").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def _to_code(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (int, float)):
        if float(val).is_integer():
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
    for fmt in ("%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _infer_as_of(path: Path, max_mfg: date | None) -> date:
    m = _ISO_DATE_IN_NAME_RE.search(path.name)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    return max_mfg or date.today()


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


def classify_doh_band(doh_days: float | None) -> str:
    if doh_days is None:
        return "No Rate / ∞"
    if doh_days <= 30.0:
        return "0-30d"
    if doh_days <= 60.0:
        return "30-60d"
    if doh_days <= 90.0:
        return "60-90d"
    if doh_days <= 180.0:
        return "90-180d"
    return ">180d"


def load_ph_kl_map(data_dir: Path) -> dict[str, float]:
    """Load material_code -> kl_per_unit from PH_FG.xlsx when present."""
    ph_path = data_dir / "PH_FG.xlsx"
    if not ph_path.is_file():
        return {}
    try:
        wb = openpyxl.load_workbook(ph_path, read_only=True, data_only=True)
        ws = wb.active
        if ws is None:
            wb.close()
            return {}
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if not header:
            wb.close()
            return {}
        idx = {str(v).strip(): i for i, v in enumerate(header) if v is not None}
        if "material_code" not in idx or "volume" not in idx:
            wb.close()
            return {}
        c_mat, c_vol = idx["material_code"], idx["volume"]
        out: dict[str, float] = {}
        for row in rows:
            code = _to_code(row[c_mat] if c_mat < len(row) else None)
            vol_ml = _to_float(row[c_vol] if c_vol < len(row) else None)
            if code and vol_ml > 0:
                out[code] = vol_ml / 1_000_000.0
        wb.close()
        return out
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, InvalidFileException):
        return {}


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
        mfg = _parse_sap_date(col(row, "MFG"))
        if mfg and (max_mfg is None or mfg > max_mfg):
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
            "unrest_qty": _to_float(col(row, "Unrestricted")),
            "git_qty": _to_float(col(row, "GIT Stock")),
            "blocked_qty": _to_float(col(row, "Blocked")),
            "quality_qty": _to_float(col(row, "In Quality")),
            "returns_qty": _to_float(col(row, "Returns")),
            "sled": _parse_sap_date(col(row, "SLED/BBD")),
            "mfg": mfg,
            "actual_bbd": _to_float(col(row, "Actual BBD")),
            "sap_status_m1": str(col(row, "Status M+1") or "").strip(),
            "sap_exp_col": str(col(row, "Exp") or "").strip(),
        })

    snap_date = as_of or _infer_as_of(path, max_mfg)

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
            kl = round(qty * kl_per_unit, 4)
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


def parse_primary_mcsi(path: Path, *, brand_sku_map: dict[str, str] | None = None) -> dict[str, Any]:
    """Sanitize MCSI Mode_Pri OLAP workbook into deduplicated monthly KL series.

    Handles:
    - Multi-sheet exports (`Primary`, `Primary (2)`) with overlapping months (e.g. Jan-2026).
    - Additive blank-city rows inside expanded depots (never treated as subtotals).
    - Zero-volume blank-depot OLAP artifacts.
    - Partial MTD final month detection (excluded from completed run-rate averages).
    """
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    depot_month_kl: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    sku_month_kl: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    seen_months: set[str] = set()
    sheets_read: list[str] = []

    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            header_col_depot: int | None = None
            header_col_sku: int | None = None
            month_cols: list[tuple[int, str]] = []
            current_depot = ""
            # Avoid double-counting overlapping months across sheets (e.g. Jan-2026 in both).
            sheet_new_months: set[str] = set()

            for row in ws.iter_rows(values_only=True):
                if header_col_depot is None:
                    low = [str(v).strip().lower() if v is not None else "" for v in row]
                    if "depot_name" in low and "material_code" in low:
                        header_col_depot = low.index("depot_name")
                        header_col_sku = low.index("material_code")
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
                dep_txt = str(raw_depot).strip() if raw_depot is not None else ""
                if dep_txt.lower() in {"grand total", "total"}:
                    continue
                if dep_txt:
                    current_depot = dep_txt
                if not current_depot:
                    continue

                sku = _to_code(raw_sku)
                is_sku_row = bool(sku) and sku.lower() not in {"(blank)", "blank", "total", "grand total"}
                for c_idx, ym in month_cols:
                    val = _to_float(row[c_idx] if c_idx < len(row) else None)
                    if val == 0.0:
                        continue
                    depot_month_kl[current_depot][ym] += val
                    if is_sku_row:
                        sku_month_kl[sku][ym] += val

            seen_months.update(sheet_new_months)
    finally:
        wb.close()

    if not seen_months:
        raise ValueError("Primary sales workbook has no depot_name / material_code table with Mon-YYYY columns.")

    all_months = sorted(seen_months)
    national_by_month: dict[str, float] = {}
    jash_by_month: dict[str, float] = {}
    for ym in all_months:
        nat = sum(v.get(ym, 0.0) for v in depot_month_kl.values())
        jash = sum(
            v.get(ym, 0.0) for dep, v in depot_month_kl.items() if "jash" in dep.lower()
        )
        # Fallback if a simplified workbook only lists SKU rows without depot rollup rows.
        if nat <= 0:
            nat = sum(v.get(ym, 0.0) for v in sku_month_kl.values())
            jash = nat
        national_by_month[ym] = round(nat, 4)
        jash_by_month[ym] = round(jash, 4)

    # Identify partial MTD trailing month (< 25% of prior 3-month average).
    complete_months = list(all_months)
    partial_month: str | None = None
    if len(complete_months) >= 4:
        last_ym = complete_months[-1]
        prior3 = [national_by_month[m] for m in complete_months[-4:-1] if national_by_month[m] > 0]
        if prior3 and national_by_month[last_ym] < 0.25 * (sum(prior3) / len(prior3)):
            partial_month = complete_months.pop()

    total_nat = sum(national_by_month[m] for m in complete_months)
    total_jash = sum(jash_by_month[m] for m in complete_months)
    jash_share = (total_jash / total_nat) if total_nat > 0 and total_jash > 0 else 1.0
    if jash_share <= 0.01:
        jash_share = 1.0

    # Aggregate SKU monthly curves to Brand level (including retired predecessor SKUs).
    brand_month_kl: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    if brand_sku_map:
        for sku, m_dict in sku_month_kl.items():
            brand = brand_sku_map.get(sku)
            if not brand:
                continue
            for ym, val in m_dict.items():
                brand_month_kl[brand][ym] += val

    return {
        "sheets": sheets_read,
        "all_months": all_months,
        "complete_months": complete_months,
        "partial_month": partial_month,
        "jash_share": round(jash_share, 5),
        "national_by_month": national_by_month,
        "jash_by_month": jash_by_month,
        "sku_month_kl": {k: dict(v) for k, v in sku_month_kl.items()},
        "brand_month_kl": {k: dict(v) for k, v in brand_month_kl.items()},
    }


def compute_seasonal_profile(
    monthly_kl: dict[str, float],
    complete_months: list[str],
    unrest_kl: float,
    as_of: date,
    scale_factor: float,
) -> dict[str, Any]:
    """Compare Trailing 3M, 12M Annual Avg, and Forward Calendar-Matched Depletion DOH."""
    if not complete_months:
        return {
            "is_seasonal": False,
            "trailing3_doh": None,
            "annual12_doh": None,
            "forward_doh": None,
            "peak_trough": None,
            "top3_share": None,
            "recommended_doh": None,
            "method": "No Rate",
            "curve": [],
        }

    # Build calendar month-of-year (1..12) national-scaled average KL from all complete months.
    cal_vals: dict[int, list[float]] = defaultdict(list)
    for ym in complete_months:
        mo = int(ym[5:7])
        cal_vals[mo].append(max(0.0, monthly_kl.get(ym, 0.0)) * scale_factor)
    cal_avg: dict[int, float] = {
        mo: (sum(vals) / len(vals)) if vals else 0.0 for mo, vals in cal_vals.items()
    }
    # Fill missing calendar month (e.g. Jul-2026 absent) using adjacent months if 11 months exist.
    for mo in range(1, 13):
        if mo not in cal_avg:
            prev_m = 12 if mo == 1 else mo - 1
            next_m = 1 if mo == 12 else mo + 1
            cal_avg[mo] = (cal_avg.get(prev_m, 0.0) + cal_avg.get(next_m, 0.0)) / 2.0

    last3 = complete_months[-3:]
    rate_3m = (sum(max(0.0, monthly_kl.get(m, 0.0)) for m in last3) / max(1, len(last3))) * scale_factor

    last12 = complete_months[-12:]
    rate_12m = (sum(max(0.0, monthly_kl.get(m, 0.0)) for m in last12) / max(1, len(last12))) * scale_factor

    trailing3_doh = round((unrest_kl / rate_3m) * 30.0, 1) if rate_3m > 1e-6 else None
    annual12_doh = round((unrest_kl / rate_12m) * 30.0, 1) if rate_12m > 1e-6 else None

    # Seasonality metrics: require repeating concentration across >= 2 calendar years
    # so recent promo/OVD SKU code launches (e.g. BPCNO-LP) are never misclassified as seasonal.
    mo_list = sorted(cal_avg.values(), reverse=True)
    total_cal = sum(mo_list)
    top3_share = round((sum(mo_list[:3]) / total_cal) * 100.0, 1) if total_cal > 1e-6 else 0.0
    bottom6_avg = (sum(mo_list[-6:]) / 6.0) if len(mo_list) >= 6 else 0.0
    peak_avg = sum(mo_list[:3]) / 3.0 if len(mo_list) >= 3 else 0.0
    peak_trough = round(peak_avg / max(bottom6_avg, 1e-4), 1) if total_cal > 1e-6 else 0.0

    by_year: dict[str, list[float]] = defaultdict(list)
    for ym in complete_months:
        by_year[ym[:4]].append(max(0.0, monthly_kl.get(ym, 0.0)))
    years_sorted = sorted(by_year)
    repeating_seasonal = False
    if len(years_sorted) >= 2:
        y1_vals = sorted(by_year[years_sorted[-2]], reverse=True)
        y2_vals = sorted(by_year[years_sorted[-1]], reverse=True)
        s1, s2 = sum(y1_vals), sum(y2_vals)
        if s1 > 0.5 and s2 > 0.5 and min(s1, s2) >= 0.20 * max(s1, s2):
            c1 = sum(y1_vals[:3]) / s1
            c2 = sum(y2_vals[:3]) / s2
            repeating_seasonal = (c1 >= 0.75 and c2 >= 0.75)

    is_seasonal = bool(repeating_seasonal and total_cal > 0.5)

    # Forward calendar-matched depletion day-by-day starting from `as_of` (capped at 730d).
    forward_doh: float | None = None
    if unrest_kl <= 0:
        forward_doh = 0.0
    elif total_cal > 1e-6:
        rem = unrest_kl
        days_acc = 0.0
        cur_y, cur_m = as_of.year, as_of.month
        cur_day = as_of.day
        for step in range(24):
            dim = calendar.monthrange(cur_y, cur_m)[1]
            avail_days = (dim - cur_day + 1) if step == 0 else dim
            month_rate = cal_avg.get(cur_m, 0.0)
            month_cap = month_rate * (avail_days / dim)
            if month_cap >= rem and month_cap > 1e-9:
                days_acc += (rem / month_cap) * avail_days
                rem = 0.0
                break
            rem -= month_cap
            days_acc += avail_days
            cur_m += 1
            if cur_m > 12:
                cur_m = 1
                cur_y += 1
        forward_doh = round(days_acc, 1) if rem <= 1e-6 else 730.0

    recommended_doh = forward_doh if is_seasonal else trailing3_doh
    method = "Fwd Seasonal" if is_seasonal else ("Trailing 3M" if trailing3_doh is not None else "No Rate")

    curve = [
        {"ym": ym, "label": _ym_label(ym), "kl": round(max(0.0, monthly_kl.get(ym, 0.0)), 3)}
        for ym in complete_months
    ]
    return {
        "is_seasonal": is_seasonal,
        "trailing3_doh": trailing3_doh,
        "annual12_doh": annual12_doh,
        "forward_doh": forward_doh,
        "peak_trough": peak_trough,
        "top3_share": top3_share,
        "recommended_doh": recommended_doh,
        "method": method,
        "curve": curve,
    }

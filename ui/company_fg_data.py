"""Build the COMPANYFG dashboard JSON payload from ZFSNE (+ optional Mode_Pri).

Returns {} when no company stock workbook is present in data_dir so
distributor-only runs stay clean and lightweight.
"""

from __future__ import annotations

import json
import logging
import zipfile
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from openpyxl.utils.exceptions import InvalidFileException

from src.company_fg import (
    AGE_BAND_ORDER,
    COMPANY_FG_VERSION,
    DOH_BAND_ORDER,
    FSNE_ORDER,
    OVER_60D_BANDS,
    classify_doh_band,
    compute_seasonal_profile,
    find_company_primary_file,
    find_company_stock_file,
    forward_deplete_days,
    load_ph_maps,
    parse_date_from_filename,
    parse_primary_mcsi,
    parse_zfsne,
)

FSNE_RULES_LABEL: dict[str, str] = {
    "Fresh": "0–30% life elapsed",
    "Slow Moving": "30–50% life elapsed",
    "Non Moving": "50–100% life elapsed",
    "Expired": "≥100% / past SLED",
}


def _date_from_run_meta(data_dir: Path) -> tuple[date | None, str | None]:
    """Recover ZFSNE snapshot date from sibling run meta.json (filename first, then report_date)."""
    meta_path = data_dir.parent / "meta.json"
    if not meta_path.is_file():
        return None, None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        name = str((meta.get("files") or {}).get("company_stock", {}).get("name") or "")
        from_name = parse_date_from_filename(name)
        if from_name is not None:
            return from_name, "run_meta_filename"
        rep_date = str(meta.get("report_date") or "").strip()[:10]
        if rep_date:
            return date.fromisoformat(rep_date), "run_meta_report_date"
    except (OSError, ValueError, TypeError):
        return None, None
    return None, None


def build_payload(
    data_dir: Path,
    *,
    as_of: date | None = None,
    allow_primary_fallback: bool = False,
) -> dict[str, Any]:
    """Build compact COMPANYFG JSON slice for template.html + Quick Filter.

    When allow_primary_fallback=True (used only when upgrading or rebuilding
    already-completed runs), an unreadable or legacy-invalid Mode_Pri workbook
    is skipped with scope.primary_warning instead of aborting the whole run.
    """
    stock_path = find_company_stock_file(data_dir)
    if stock_path is None:
        return {}

    file_date = parse_date_from_filename(stock_path.name) if as_of is None else None
    meta_date, meta_date_src = (
        (None, None) if (as_of is not None or file_date is not None) else _date_from_run_meta(data_dir)
    )
    resolved_as_of = as_of or file_date or meta_date
    ph_maps = load_ph_maps(data_dir)
    kl_map: dict[str, float] = ph_maps["kl_map"]
    ph_parent_map: dict[str, str] = ph_maps["parent_map"]
    explicit_parent_skus: set[str] = ph_maps["explicit_parent_skus"]
    ph_desc_map: dict[str, str] = ph_maps["parent_desc"]

    parsed = parse_zfsne(stock_path, as_of=resolved_as_of, kl_per_unit_map=kl_map)
    slices: list[dict[str, Any]] = parsed["slices"]
    snap_date = date.fromisoformat(parsed["as_of"])
    as_of_src = (
        "explicit"
        if as_of is not None
        else ("filename" if file_date is not None else (meta_date_src or parsed["as_of_src"]))
    )

    # Attach resolved parent_material_code from PH_FG.xlsx distinguishing explicit mapping from unmapped fallback.
    ph_explicit_skus_hit: set[str] = set()
    ph_in_table_skus: set[str] = set()
    for s in slices:
        sku = s["sku"]
        if sku in explicit_parent_skus:
            s["parent_code"] = ph_parent_map[sku]
            s["parent_src"] = "ph_fg"
            ph_explicit_skus_hit.add(sku)
            ph_in_table_skus.add(sku)
        elif sku in ph_parent_map:
            s["parent_code"] = ph_parent_map[sku]
            s["parent_src"] = "ph_fg_self"
            ph_in_table_skus.add(sku)
        else:
            s["parent_code"] = sku
            s["parent_src"] = "unmapped"

    primary_path = find_company_primary_file(data_dir)
    primary = None
    primary_warning: str | None = None
    if primary_path is not None:
        try:
            primary = parse_primary_mcsi(primary_path, brand_sku_map=parsed["brand_sku_map"], as_of=snap_date)
        except (ValueError, OSError, KeyError, zipfile.BadZipFile, InvalidFileException) as exc:
            if not allow_primary_fallback:
                raise
            logging.getLogger(__name__).warning(
                "Skipping legacy/invalid Mode_Pri workbook %s during COMPANYFG upgrade: %s",
                primary_path,
                exc,
            )
            primary_warning = str(exc)

    primary_mode: str | None = primary["mode"] if primary else None
    scale_factor = float(primary["scale_factor"]) if primary else 1.0
    complete_months: list[str] = primary["complete_months"] if primary else []
    known_parents: set[str] = set(primary.get("known_parents") or ()) if primary else set()
    known_skus: set[str] = set(primary.get("known_skus") or ()) if primary else set()

    # Pool Unrestricted KL (full unrounded precision) by child SKU, Parent SKU, Brand, and (Brand, Parent).
    sku_unrest_kl: dict[str, float] = defaultdict(float)
    parent_unrest_kl: dict[str, float] = defaultdict(float)
    parent_unrest_bdt: dict[str, float] = defaultdict(float)
    parent_slow_non_bdt: dict[str, float] = defaultdict(float)
    parent_skus: dict[str, set[str]] = defaultdict(set)
    parent_unrest_skus: dict[str, set[str]] = defaultdict(set)
    parent_brand_bdt: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    parent_desc_bdt: dict[str, tuple[float, str]] = {}

    brand_unrest_kl: dict[str, float] = defaultdict(float)
    brand_unrest_bdt: dict[str, float] = defaultdict(float)
    brand_slow_non_bdt: dict[str, float] = defaultdict(float)
    brand_skus: dict[str, set[str]] = defaultdict(set)
    brand_parents: dict[str, set[str]] = defaultdict(set)
    brand_parent_unrest_kl: dict[tuple[str, str], float] = defaultdict(float)

    for s in slices:
        pcode = s["parent_code"]
        brand = s["brand"]
        kl_ex = float(s.get("kl_exact", s["kl"]))
        brand_skus[brand].add(s["sku"])
        brand_parents[brand].add(pcode)
        parent_skus[pcode].add(s["sku"])
        parent_brand_bdt[pcode][brand] += s["bdt"]
        prev_desc = parent_desc_bdt.get(pcode)
        if prev_desc is None or s["bdt"] > prev_desc[0]:
            parent_desc_bdt[pcode] = (s["bdt"], s["desc"])
        if s["fsne"] in {"Slow Moving", "Non Moving", "Expired"}:
            brand_slow_non_bdt[brand] += s["bdt"]
            parent_slow_non_bdt[pcode] += s["bdt"]
        if s["bucket"] == "Unrestricted":
            parent_unrest_skus[pcode].add(s["sku"])
            parent_unrest_bdt[pcode] += s["bdt"]
            brand_unrest_bdt[brand] += s["bdt"]
            if kl_ex > 0:
                sku_unrest_kl[s["sku"]] += kl_ex
                parent_unrest_kl[pcode] += kl_ex
                brand_unrest_kl[brand] += kl_ex
                brand_parent_unrest_kl[(brand, pcode)] += kl_ex

    parent_brand: dict[str, str] = {
        p: max(bm.items(), key=lambda kv: kv[1])[0] for p, bm in parent_brand_bdt.items()
    }
    # Prefer the highest-BDT active stocked SKU description in ZFSNE over arbitrary PH_FG freebie rows.
    parent_desc: dict[str, str] = {
        p: (parent_desc_bdt[p][1] if p in parent_desc_bdt else ph_desc_map.get(p, p)) for p in parent_skus
    }

    parent_profiles: dict[str, dict[str, Any]] = {}
    parent_resolved: dict[str, bool] = {}
    brand_doh_summary: dict[str, dict[str, Any]] = {}
    seasonal_items: list[dict[str, Any]] = []
    matched_unrest_skus: set[str] = set()

    if primary and primary_mode == "national_parent":
        for pcode, skus in parent_skus.items():
            pm = primary["parent_month_kl"].get(pcode, {})
            # A parent has known demand status iff it exists in Mode_Pri OR was mapped in PH_FG.xlsx.
            is_known = (pcode in known_parents) or any(sk in ph_in_table_skus for sk in skus)
            parent_resolved[pcode] = is_known
            pp = compute_seasonal_profile(
                pm, complete_months, parent_unrest_kl.get(pcode, 0.0), snap_date, scale_factor=1.0
            )
            parent_profiles[pcode] = pp

        for s in slices:
            pcode = s["parent_code"]
            pp = parent_profiles[pcode]
            kl_ex = float(s.get("kl_exact", s["kl"]))
            if s["bucket"] == "GIT":
                s["doh"] = None
                s["doh_capped"] = False
                s["doh_method"] = "GIT (In Transit)"
                s["doh_band"] = "GIT"
                s["seasonal"] = bool(pp["is_seasonal"])
                s["season_tag"] = pp["season_tag"]
                continue
            if kl_ex <= 0:
                s["doh"] = None
                s["doh_capped"] = False
                s["doh_method"] = "Missing Unit"
                s["doh_band"] = classify_doh_band(None, unresolved=True)
                s["seasonal"] = False
                s["season_tag"] = ""
                continue
            if not parent_resolved[pcode]:
                s["doh"] = None
                s["doh_capped"] = False
                s["doh_method"] = "Unmapped SKU"
                s["doh_band"] = classify_doh_band(None, unresolved=True)
                s["seasonal"] = False
                s["season_tag"] = ""
                continue

            s["doh"] = pp["recommended_doh"]
            s["doh_capped"] = bool(pp["doh_capped"])
            s["doh_method"] = pp["method"]
            s["doh_band"] = classify_doh_band(pp["recommended_doh"], unresolved=False)
            s["seasonal"] = bool(pp["is_seasonal"])
            s["season_tag"] = pp["season_tag"]
            if pp["recommended_doh"] is not None:
                matched_unrest_skus.add(s["sku"])

        # Brand rollup: include ALL resolved stocked parents (including known zero-rate dead stock!)
        # in covered_kl, using each brand's own stock and exact flat_rate/30 daily depletion.
        for brand, p_set in brand_parents.items():
            covered_kl = 0.0
            unmapped_kl = 0.0
            monthly_demand: dict[int, float] = {mo: 0.0 for mo in range(1, 13)}
            flat_monthly_rate = 0.0
            has_seas = False
            has_steady = False
            seas_parents_for_tag: list[tuple[float, str]] = []
            for pcode in p_set:
                ukl = brand_parent_unrest_kl.get((brand, pcode), 0.0)
                if ukl <= 0:
                    continue
                if not parent_resolved.get(pcode, False):
                    unmapped_kl += ukl
                    continue
                covered_kl += ukl
                pp = parent_profiles[pcode]
                if pp["is_seasonal"] and pp["expected_monthly_kl"]:
                    has_seas = True
                    seas_parents_for_tag.append((ukl, pp["season_tag"]))
                    for mo in range(1, 13):
                        monthly_demand[mo] += pp["expected_monthly_kl"].get(mo, 0.0)
                elif pp["rate_3m_exact"] > 1e-9:
                    has_steady = True
                    flat_monthly_rate += pp["rate_3m_exact"]
                # Known zero-rate parent: ukl stays in covered_kl while contributing 0 demand!

            b_doh: float | None = None
            b_capped = False
            if covered_kl > 0:
                if has_seas:
                    b_doh, b_capped = forward_deplete_days(
                        covered_kl, monthly_demand, snap_date, flat_monthly_rate=flat_monthly_rate
                    )
                    b_method = "Mixed Fwd" if has_steady else "Fwd Seasonal"
                elif flat_monthly_rate > 1e-9:
                    raw_b = (covered_kl / flat_monthly_rate) * 30.0
                    if raw_b >= 730.0:
                        b_doh, b_capped = 730.0, True
                    else:
                        b_doh = round(raw_b, 1)
                    b_method = "Trailing 3M"
                else:
                    b_method = "Zero Rate"
            else:
                b_method = "Unmapped" if unmapped_kl > 0 else "No Stock"

            dom_tag = max(seas_parents_for_tag, key=lambda x: x[0])[1] if seas_parents_for_tag else ""
            brand_doh_summary[brand] = {
                "recommended_doh": b_doh,
                "doh_capped": b_capped,
                "method": b_method,
                "is_seasonal": has_seas,
                "season_tag": dom_tag,
                "rated_kl": round(covered_kl, 2),
                "unmapped_kl": round(unmapped_kl, 2),
            }

        for pcode, pp in parent_profiles.items():
            if not pp["is_seasonal"]:
                continue
            ubdt = parent_unrest_bdt.get(pcode, 0.0)
            ukl = parent_unrest_kl.get(pcode, 0.0)
            if ubdt <= 0 or ukl <= 0:
                continue
            seasonal_items.append({
                "key": pcode,
                "grain": "parent",
                "parent_code": pcode,
                "brand": parent_brand.get(pcode, ""),
                "desc": parent_desc.get(pcode, pcode),
                "season_tag": pp["season_tag"],
                "peak_window": pp["peak_window"],
                "peak_months": pp["peak_months"],
                "latest_peak_pct": pp["latest_peak_pct"],
                "prior_peak_pct": pp["prior_peak_pct"],
                "yoy_pct": pp["yoy_pct"],
                "first_sale_ym": pp["first_sale_ym"],
                "next_60d_kl": pp["next_60d_kl"],
                "unrest_bdt": round(ubdt, 2),
                "unrest_kl": round(ukl, 2),
                "slow_non_bdt": round(parent_slow_non_bdt.get(pcode, 0.0), 2),
                "trailing3_doh": pp["trailing3_doh"],
                "trailing3_capped": pp["trailing3_capped"],
                "annual12_doh": pp["annual12_doh"],
                "annual12_capped": pp["annual12_capped"],
                "forward_doh": pp["forward_doh"],
                "forward_capped": pp["forward_capped"],
                "peak_trough": pp["peak_trough"],
                "top3_share": pp["top3_share"],
                "cycles_used": pp["cycles_used"],
                "l12_kl": pp["l12_kl"],
                "p12_kl": pp["p12_kl"],
                "sku_count": len(parent_unrest_skus.get(pcode, set())),
                "curve": pp["curve"],
            })
        seasonal_items.sort(key=lambda x: -x["unrest_bdt"])

    elif primary:
        # Legacy wide-pivot SKU mode (JASH-only proxy or all-depot expanded child-SKU export).
        brand_profiles: dict[str, dict[str, Any]] = {}
        for brand, skus in brand_skus.items():
            bm = primary["brand_month_kl"].get(brand, {})
            b_ukl = brand_unrest_kl.get(brand, 0.0)
            bp = compute_seasonal_profile(
                bm, complete_months, b_ukl, snap_date, scale_factor
            )
            brand_profiles[brand] = bp
            if b_ukl <= 0:
                b_rec, b_cap, b_meth = None, False, "No Stock"
            elif not bm and not any(sk in known_skus for sk in skus):
                b_rec, b_cap, b_meth = None, False, "Unmapped"
            else:
                b_rec, b_cap, b_meth = bp["recommended_doh"], bool(bp["doh_capped"]), bp["method"]
            brand_doh_summary[brand] = {
                "recommended_doh": b_rec,
                "doh_capped": b_cap,
                "method": b_meth,
                "is_seasonal": bool(bp["is_seasonal"]),
                "season_tag": bp["season_tag"],
                "rated_kl": round(b_ukl, 2) if b_meth not in {"Unmapped", "No Stock"} else 0.0,
                "unmapped_kl": round(b_ukl, 2) if b_meth == "Unmapped" else 0.0,
            }

        sku_doh: dict[str, tuple[float | None, bool, str, bool, str, bool]] = {}
        last3 = complete_months[-3:]
        for sku in {s["sku"] for s in slices}:
            brand = parsed["brand_sku_map"].get(sku, "")
            bp = brand_profiles.get(brand)
            if bp and bp["is_seasonal"]:
                sku_doh[sku] = (bp["forward_doh"], bool(bp["forward_capped"]), "Fwd Seasonal", True, bp["season_tag"], False)
                if sku_unrest_kl.get(sku, 0.0) > 0:
                    matched_unrest_skus.add(sku)
                continue
            sm = primary["sku_month_kl"].get(sku, {})
            if sku not in known_skus and not sm:
                sku_doh[sku] = (None, False, "Unmapped SKU", False, "", True)
                continue
            rate_3m = (sum(max(0.0, sm.get(m, 0.0)) for m in last3) / max(1, len(last3))) * scale_factor
            if rate_3m > 1e-9:
                raw_d = (sku_unrest_kl.get(sku, 0.0) / rate_3m) * 30.0
                if raw_d >= 730.0:
                    sku_doh[sku] = (730.0, True, "Trailing 3M", False, "", False)
                else:
                    sku_doh[sku] = (round(raw_d, 1), False, "Trailing 3M", False, "", False)
                if sku_unrest_kl.get(sku, 0.0) > 0:
                    matched_unrest_skus.add(sku)
            else:
                sku_doh[sku] = (None, False, "Zero Rate", False, "", False)

        for s in slices:
            kl_ex = float(s.get("kl_exact", s["kl"]))
            doh_val, doh_cap, doh_method, is_seas, s_tag, is_unres = sku_doh.get(
                s["sku"], (None, False, "Unmapped SKU", False, "", True)
            )
            if s["bucket"] == "GIT":
                s["doh"] = None
                s["doh_capped"] = False
                s["doh_method"] = "GIT (In Transit)"
                s["doh_band"] = "GIT"
                s["seasonal"] = is_seas
                s["season_tag"] = s_tag
            elif kl_ex <= 0:
                s["doh"] = None
                s["doh_capped"] = False
                s["doh_method"] = "Missing Unit"
                s["doh_band"] = classify_doh_band(None, unresolved=True)
                s["seasonal"] = False
                s["season_tag"] = ""
            else:
                s["doh"] = doh_val
                s["doh_capped"] = doh_cap
                s["doh_method"] = doh_method
                s["doh_band"] = classify_doh_band(doh_val, unresolved=is_unres)
                s["seasonal"] = is_seas
                s["season_tag"] = s_tag

        for brand, bp in brand_profiles.items():
            if not bp.get("is_seasonal"):
                continue
            ubdt = brand_unrest_bdt.get(brand, 0.0)
            ukl = brand_unrest_kl.get(brand, 0.0)
            if ubdt <= 0 or ukl <= 0:
                continue
            seasonal_items.append({
                "key": brand,
                "grain": "brand",
                "parent_code": "",
                "brand": brand,
                "desc": brand,
                "season_tag": bp["season_tag"],
                "peak_window": bp["peak_window"],
                "peak_months": bp["peak_months"],
                "latest_peak_pct": bp["latest_peak_pct"],
                "prior_peak_pct": bp["prior_peak_pct"],
                "yoy_pct": bp["yoy_pct"],
                "first_sale_ym": bp["first_sale_ym"],
                "next_60d_kl": bp["next_60d_kl"],
                "unrest_bdt": round(ubdt, 2),
                "unrest_kl": round(ukl, 2),
                "slow_non_bdt": round(brand_slow_non_bdt.get(brand, 0.0), 2),
                "trailing3_doh": bp["trailing3_doh"],
                "trailing3_capped": bp["trailing3_capped"],
                "annual12_doh": bp["annual12_doh"],
                "annual12_capped": bp["annual12_capped"],
                "forward_doh": bp["forward_doh"],
                "forward_capped": bp["forward_capped"],
                "peak_trough": bp["peak_trough"],
                "top3_share": bp["top3_share"],
                "cycles_used": bp["cycles_used"],
                "l12_kl": bp["l12_kl"],
                "p12_kl": bp["p12_kl"],
                "sku_count": len(brand_skus.get(brand, set())),
                "curve": bp["curve"],
            })
        seasonal_items.sort(key=lambda x: -x["unrest_bdt"])

    else:
        for s in slices:
            s["doh"] = None
            s["doh_capped"] = False
            if s["bucket"] == "GIT":
                s["doh_method"] = "GIT (In Transit)"
                s["doh_band"] = "GIT"
            else:
                s["doh_method"] = "No Primary"
                s["doh_band"] = classify_doh_band(None, unresolved=True)
            s["seasonal"] = False
            s["season_tag"] = ""

    # Aggregate hero scope, depots, F-S-N-E, age bands, DOH bands, 90d cliff, brands, SAP audit.
    total_bdt = sum(s["bdt"] for s in slices)
    total_kl = sum(float(s.get("kl_exact", s["kl"])) for s in slices)
    unrest = [s for s in slices if s["bucket"] == "Unrestricted"]
    git = [s for s in slices if s["bucket"] == "GIT"]
    undated_git = [s for s in git if s["undated"]]

    dep_agg: dict[str, dict[str, Any]] = {}
    for s in slices:
        kl_ex = float(s.get("kl_exact", s["kl"]))
        d = dep_agg.setdefault(
            s["depot"],
            {
                "code": s["depot"], "bdt": 0.0, "kl": 0.0,
                "unrest_bdt": 0.0, "git_bdt": 0.0, "slow_non_bdt": 0.0, "slow_non_kl": 0.0, "slices": 0,
            },
        )
        d["bdt"] += s["bdt"]
        d["kl"] += kl_ex
        d["slices"] += 1
        if s["bucket"] == "Unrestricted":
            d["unrest_bdt"] += s["bdt"]
        else:
            d["git_bdt"] += s["bdt"]
        if s["fsne"] in {"Slow Moving", "Non Moving", "Expired"}:
            d["slow_non_bdt"] += s["bdt"]
            d["slow_non_kl"] += kl_ex
    depots = sorted(
        (
            {
                **v,
                "bdt": round(v["bdt"], 2),
                "kl": round(v["kl"], 2),
                "unrest_bdt": round(v["unrest_bdt"], 2),
                "git_bdt": round(v["git_bdt"], 2),
                "slow_non_bdt": round(v["slow_non_bdt"], 2),
                "slow_non_kl": round(v["slow_non_kl"], 2),
            }
            for v in dep_agg.values()
        ),
        key=lambda x: -x["bdt"],
    )

    fsne_cards = []
    for name in FSNE_ORDER:
        grp = [s for s in slices if s["fsne"] == name]
        b = sum(s["bdt"] for s in grp)
        k = sum(float(s.get("kl_exact", s["kl"])) for s in grp)
        fsne_cards.append({
            "name": name,
            "bdt": round(b, 2),
            "kl": round(k, 2),
            "slices": len(grp),
            "pct_bdt": round((b / total_bdt) * 100.0, 1) if total_bdt > 0 else 0.0,
            "pct_kl": round((k / total_kl) * 100.0, 1) if total_kl > 0 else 0.0,
            "rule": FSNE_RULES_LABEL[name],
        })

    age_bands = []
    for band in AGE_BAND_ORDER:
        grp = [s for s in slices if s["age_band"] == band]
        age_bands.append({
            "band": band,
            "bdt": round(sum(s["bdt"] for s in grp), 2),
            "kl": round(sum(float(s.get("kl_exact", s["kl"])) for s in grp), 2),
            "slices": len(grp),
        })

    # 90-day 300d GT-gate cliff (Unrestricted stock crossing RSL <= 300d within 0..90 days).
    cliff_by_day: dict[int, dict[str, Any]] = {}
    cliff_total_bdt = 0.0
    cliff_total_kl = 0.0
    cliff_rows = 0
    for s in unrest:
        d300 = s["days_to_300d"]
        if d300 is not None and 0 <= d300 <= 90:
            kl_ex = float(s.get("kl_exact", s["kl"]))
            cliff_total_bdt += s["bdt"]
            cliff_total_kl += kl_ex
            cliff_rows += 1
            entry = cliff_by_day.setdefault(
                d300,
                {"day": d300, "date": (snap_date + timedelta(days=d300)).isoformat(), "bdt": 0.0, "kl": 0.0, "slices": 0},
            )
            entry["bdt"] += s["bdt"]
            entry["kl"] += kl_ex
            entry["slices"] += 1
    cliff_days = sorted(
        ({**v, "bdt": round(v["bdt"], 2), "kl": round(v["kl"], 2)} for v in cliff_by_day.values()),
        key=lambda x: x["day"],
    )
    peak_day = max(cliff_days, key=lambda x: x["bdt"], default=None)

    # DOH cover bands (Unrestricted stock only; strictly separates Zero Rate from No Primary / Unmapped).
    unrest_total_bdt = sum(s["bdt"] for s in unrest)
    unrest_total_kl = sum(float(s.get("kl_exact", s["kl"])) for s in unrest)
    doh_bands = []
    for band in DOH_BAND_ORDER:
        grp = [s for s in unrest if s["doh_band"] == band]
        b = sum(s["bdt"] for s in grp)
        k = sum(float(s.get("kl_exact", s["kl"])) for s in grp)
        doh_bands.append({
            "band": band,
            "bdt": round(b, 2),
            "kl": round(k, 2),
            "slices": len(grp),
            "pct_bdt": round((b / unrest_total_bdt) * 100.0, 1) if unrest_total_bdt > 0 else 0.0,
            "pct_kl": round((k / unrest_total_kl) * 100.0, 1) if unrest_total_kl > 0 else 0.0,
        })

    # Brand DOH & Ageing leaderboard (top 14 by risk/value).
    brand_agg: dict[str, dict[str, Any]] = {}
    for s in slices:
        kl_ex = float(s.get("kl_exact", s["kl"]))
        b = brand_agg.setdefault(
            s["brand"],
            {"brand": s["brand"], "bdt": 0.0, "kl": 0.0, "slow_non_bdt": 0.0, "slow_non_kl": 0.0, "slices": 0},
        )
        b["bdt"] += s["bdt"]
        b["kl"] += kl_ex
        b["slices"] += 1
        if s["fsne"] in {"Slow Moving", "Non Moving", "Expired"}:
            b["slow_non_bdt"] += s["bdt"]
            b["slow_non_kl"] += kl_ex
    brands_list = []
    for name, b in brand_agg.items():
        bp = brand_doh_summary.get(name, {})
        brands_list.append({
            "brand": name,
            "bdt": round(b["bdt"], 2),
            "kl": round(b["kl"], 2),
            "slow_non_bdt": round(b["slow_non_bdt"], 2),
            "slow_non_kl": round(b["slow_non_kl"], 2),
            "slices": b["slices"],
            "doh": bp.get("recommended_doh"),
            "doh_capped": bool(bp.get("doh_capped")),
            "doh_method": bp.get("method", "No Primary" if not primary else "Unmapped"),
            "seasonal": bool(bp.get("is_seasonal")),
            "season_tag": bp.get("season_tag", ""),
            "rated_kl": bp.get("rated_kl", 0.0),
            "unmapped_kl": bp.get("unmapped_kl", 0.0),
        })
    brands_list.sort(key=lambda x: (-x["slow_non_bdt"], -x["bdt"]))

    # SAP Status M+1 audit (active slices only).
    sap_non = [s for s in slices if "non" in s["sap_status_m1"].lower()]
    true_non = [s for s in slices if s["fsne"] == "Non Moving"]
    mislabeled = [
        s for s in slices
        if s["sap_status_m1"] and s["sap_status_m1"].strip().lower() != s["fsne"].lower()
    ]
    sap_audit = {
        "sap_non_bdt": round(sum(s["bdt"] for s in sap_non), 2),
        "sap_non_pct": round((sum(s["bdt"] for s in sap_non) / total_bdt) * 100.0, 1) if total_bdt > 0 else 0.0,
        "true_non_bdt": round(sum(s["bdt"] for s in true_non), 2),
        "true_non_pct": round((sum(s["bdt"] for s in true_non) / total_bdt) * 100.0, 1) if total_bdt > 0 else 0.0,
        "mislabeled_rows": len(mislabeled),
        "mislabeled_pct": round((len(mislabeled) / len(slices)) * 100.0, 1) if slices else 0.0,
    }

    # Drop internal kl_exact before serializing compact rows; sort largest value first.
    rows = sorted(
        ({k: v for k, v in s.items() if k != "kl_exact"} for s in slices),
        key=lambda x: (-x["bdt"], x["depot"], x["sku"]),
    )

    unique_skus = {s["sku"] for s in slices}
    jash_pct = (
        round(primary["jash_share"] * 100.0, 2)
        if primary and primary.get("jash_share") is not None
        else None
    )
    over_60d_bdt = sum(x["bdt"] for x in doh_bands if x["band"] in OVER_60D_BANDS)
    over_60d_kl = sum(x["kl"] for x in doh_bands if x["band"] in OVER_60D_BANDS)
    unresolved_band = next((x for x in doh_bands if x["band"] == "No Primary / Unmapped"), None)
    unmapped_unrest_bdt = unresolved_band["bdt"] if unresolved_band else 0.0
    unmapped_unrest_kl = unresolved_band["kl"] if unresolved_band else 0.0
    unmapped_skus = len({s["sku"] for s in unrest if s["doh_band"] == "No Primary / Unmapped"})

    return {
        "version": COMPANY_FG_VERSION,
        "available": True,
        "as_of": parsed["as_of"],
        "as_of_src": as_of_src,
        "sources": {
            "stock_file": stock_path.name,
            "primary_file": primary_path.name if primary is not None and primary_path else None,
            **({"primary_skipped_file": primary_path.name} if primary_warning and primary_path else {}),
            "ph_kl_hits": parsed["ph_kl_hits"],
            "ph_parent_hits": len(ph_explicit_skus_hit),
            "ph_in_table_skus": len(ph_in_table_skus),
        },
        "scope": {
            "total_bdt": round(total_bdt, 2),
            "total_kl": round(total_kl, 2),
            "slices": len(slices),
            "skus": len(unique_skus),
            "parents": len(parent_skus),
            "unrest_bdt": round(unrest_total_bdt, 2),
            "unrest_kl": round(unrest_total_kl, 2),
            "unrest_slices": len(unrest),
            "git_bdt": round(sum(s["bdt"] for s in git), 2),
            "git_kl": round(sum(float(s.get("kl_exact", s["kl"])) for s in git), 2),
            "git_slices": len(git),
            "undated_git_bdt": round(sum(s["bdt"] for s in undated_git), 2),
            "undated_git_kl": round(sum(float(s.get("kl_exact", s["kl"])) for s in undated_git), 2),
            "undated_git_slices": len(undated_git),
            "blocked_excluded_rows": parsed["excluded_blocked_rows"],
            "conflicting_mb_count": parsed["conflicting_mb_count"],
            "primary_available": primary is not None,
            **({"primary_warning": primary_warning} if primary_warning else {}),
            "primary_mode": primary_mode,
            "jash_share_pct": jash_pct,
            "primary_complete_months": len(complete_months),
            "primary_start_month": complete_months[0] if complete_months else None,
            "primary_end_month": complete_months[-1] if complete_months else None,
            "primary_partial_month": primary["partial_month"] if primary else None,
            "parent_matched_skus": len(matched_unrest_skus),
            "unmapped_skus": unmapped_skus,
            "unmapped_unrest_bdt": round(unmapped_unrest_bdt, 2),
            "unmapped_unrest_kl": round(unmapped_unrest_kl, 2),
            "rated_unrest_bdt": round(unrest_total_bdt - unmapped_unrest_bdt, 2),
            "rated_unrest_kl": round(unrest_total_kl - unmapped_unrest_kl, 2),
            "seasonal_count": len(seasonal_items),
            "over_60d_bdt": round(over_60d_bdt, 2),
            "over_60d_kl": round(over_60d_kl, 2),
        },
        "depots": depots,
        "fsne": fsne_cards,
        "age_bands": age_bands,
        "cliff": {
            "total_90d_bdt": round(cliff_total_bdt, 2),
            "total_90d_kl": round(cliff_total_kl, 2),
            "total_90d_slices": cliff_rows,
            "peak_date": peak_day["date"] if peak_day else None,
            "peak_day": peak_day["day"] if peak_day else None,
            "peak_bdt": peak_day["bdt"] if peak_day else 0.0,
            "peak_kl": peak_day["kl"] if peak_day else 0.0,
            "peak_slices": peak_day["slices"] if peak_day else 0,
            "days": cliff_days,
        },
        "doh_bands": doh_bands,
        "brands": brands_list[:14],
        "sap_audit": sap_audit,
        "seasonal": seasonal_items,
        "rows": rows,
    }


def build_payload_for_upgrade(data_dir: Path, existing: object = None) -> dict[str, Any]:
    """Upgrade COMPANYFG on an already-completed run without ever bricking distributor reports.

    - Legacy/invalid Mode_Pri degrades to ZFSNE-only with scope.primary_warning.
    - Unreadable/incompatible ZFSNE preserves any prior available COMPANYFG (stamped to
      COMPANY_FG_VERSION to prevent retry loops) or records an unavailable stub.
    """
    try:
        return build_payload(data_dir, allow_primary_fallback=True)
    except (ValueError, OSError, KeyError, zipfile.BadZipFile, InvalidFileException) as exc:
        logging.getLogger(__name__).warning("Skipping COMPANYFG upgrade for %s: %s", data_dir, exc)
        if isinstance(existing, dict) and existing.get("available"):
            return {**existing, "version": COMPANY_FG_VERSION, "upgrade_warning": str(exc)}
        return {"version": COMPANY_FG_VERSION, "available": False, "upgrade_warning": str(exc)}

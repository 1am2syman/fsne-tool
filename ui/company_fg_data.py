"""Build the COMPANYFG dashboard JSON payload from ZFSNE (+ optional Mode_Pri).

Returns {} when no company stock workbook is present in data_dir so
distributor-only runs stay clean and lightweight.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from src.company_fg import (
    AGE_BAND_ORDER,
    COMPANY_FG_VERSION,
    DOH_BAND_ORDER,
    FSNE_ORDER,
    classify_doh_band,
    compute_seasonal_profile,
    find_company_primary_file,
    find_company_stock_file,
    load_ph_kl_map,
    parse_primary_mcsi,
    parse_zfsne,
)

_ISO_DATE_RE = re.compile(r"(20\d{2})[_-](\d{2})[_-](\d{2})")

FSNE_RULES_LABEL: dict[str, str] = {
    "Fresh": "0–30% life elapsed",
    "Slow Moving": "30–50% life elapsed",
    "Non Moving": "50–100% life elapsed",
    "Expired": "≥100% / past SLED",
}


def _date_from_run_meta(data_dir: Path) -> date | None:
    """Recover original uploaded ZFSNE snapshot date from sibling run meta.json if present."""
    meta_path = data_dir.parent / "meta.json"
    if not meta_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        name = str((meta.get("files") or {}).get("company_stock", {}).get("name") or "")
        m = _ISO_DATE_RE.search(name)
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except (OSError, ValueError, TypeError):
        return None
    return None


def build_payload(data_dir: Path, *, as_of: date | None = None) -> dict[str, Any]:
    """Build compact COMPANYFG JSON slice for template.html + Quick Filter."""
    stock_path = find_company_stock_file(data_dir)
    if stock_path is None:
        return {}

    resolved_as_of = as_of or _date_from_run_meta(data_dir)
    kl_map = load_ph_kl_map(data_dir)
    parsed = parse_zfsne(stock_path, as_of=resolved_as_of, kl_per_unit_map=kl_map)
    slices: list[dict[str, Any]] = parsed["slices"]
    snap_date = date.fromisoformat(parsed["as_of"])

    primary_path = find_company_primary_file(data_dir)
    primary = (
        parse_primary_mcsi(primary_path, brand_sku_map=parsed["brand_sku_map"])
        if primary_path is not None
        else None
    )

    scale_factor = (1.0 / primary["jash_share"]) if primary else 1.0
    complete_months: list[str] = primary["complete_months"] if primary else []

    # Group Unrestricted KL by SKU and by Brand for DOH computation.
    sku_unrest_kl: dict[str, float] = defaultdict(float)
    brand_unrest_kl: dict[str, float] = defaultdict(float)
    brand_unrest_bdt: dict[str, float] = defaultdict(float)
    brand_slow_non_bdt: dict[str, float] = defaultdict(float)
    brand_skus: dict[str, set[str]] = defaultdict(set)

    for s in slices:
        brand_skus[s["brand"]].add(s["sku"])
        if s["fsne"] in {"Slow Moving", "Non Moving", "Expired"}:
            brand_slow_non_bdt[s["brand"]] += s["bdt"]
        if s["bucket"] == "Unrestricted":
            sku_unrest_kl[s["sku"]] += s["kl"]
            brand_unrest_kl[s["brand"]] += s["kl"]
            brand_unrest_bdt[s["brand"]] += s["bdt"]

    # Compute brand-level seasonal profiles first so seasonal brands get calendar-matched DOH.
    brand_profiles: dict[str, dict[str, Any]] = {}
    if primary:
        for brand in brand_skus:
            bm = primary["brand_month_kl"].get(brand, {})
            brand_profiles[brand] = compute_seasonal_profile(
                bm, complete_months, brand_unrest_kl.get(brand, 0.0), snap_date, scale_factor
            )

    # Compute per-SKU DOH: seasonal brands use calendar-matched forward depletion on the
    # brand's seasonal curve; non-seasonal SKUs use trailing 3M primary rate.
    sku_doh: dict[str, tuple[float | None, str]] = {}
    if primary:
        last3 = complete_months[-3:]
        for sku in {s["sku"] for s in slices}:
            brand = parsed["brand_sku_map"].get(sku, "")
            bp = brand_profiles.get(brand)
            if bp and bp["is_seasonal"]:
                sku_doh[sku] = (bp["forward_doh"], "Fwd Seasonal")
                continue
            sm = primary["sku_month_kl"].get(sku, {})
            rate_3m = (sum(max(0.0, sm.get(m, 0.0)) for m in last3) / max(1, len(last3))) * scale_factor
            if rate_3m > 1e-6:
                sku_doh[sku] = (round((sku_unrest_kl.get(sku, 0.0) / rate_3m) * 30.0, 1), "Trailing 3M")
            else:
                sku_doh[sku] = (None, "No Rate")

    # Attach DOH + DOH band to every active slice (Unrestricted & GIT).
    for s in slices:
        if primary:
            doh_val, doh_method = sku_doh.get(s["sku"], (None, "No Rate"))
            s["doh"] = doh_val
            s["doh_method"] = doh_method
            s["doh_band"] = classify_doh_band(doh_val)
            s["seasonal"] = bool(brand_profiles.get(s["brand"], {}).get("is_seasonal"))
        else:
            s["doh"] = None
            s["doh_method"] = "No Primary"
            s["doh_band"] = "No Rate / ∞"
            s["seasonal"] = False

    # Aggregate hero scope, depots, F-S-N-E, age bands, DOH bands, 90d cliff, brands, SAP audit.
    total_bdt = sum(s["bdt"] for s in slices)
    total_kl = sum(s["kl"] for s in slices)
    unrest = [s for s in slices if s["bucket"] == "Unrestricted"]
    git = [s for s in slices if s["bucket"] == "GIT"]
    undated_git = [s for s in git if s["undated"]]

    dep_agg: dict[str, dict[str, Any]] = {}
    for s in slices:
        d = dep_agg.setdefault(
            s["depot"],
            {"code": s["depot"], "bdt": 0.0, "kl": 0.0, "unrest_bdt": 0.0, "git_bdt": 0.0, "slow_non_bdt": 0.0, "slices": 0},
        )
        d["bdt"] += s["bdt"]
        d["kl"] += s["kl"]
        d["slices"] += 1
        if s["bucket"] == "Unrestricted":
            d["unrest_bdt"] += s["bdt"]
        else:
            d["git_bdt"] += s["bdt"]
        if s["fsne"] in {"Slow Moving", "Non Moving", "Expired"}:
            d["slow_non_bdt"] += s["bdt"]
    depots = sorted(
        (
            {
                **v,
                "bdt": round(v["bdt"], 2),
                "kl": round(v["kl"], 2),
                "unrest_bdt": round(v["unrest_bdt"], 2),
                "git_bdt": round(v["git_bdt"], 2),
                "slow_non_bdt": round(v["slow_non_bdt"], 2),
            }
            for v in dep_agg.values()
        ),
        key=lambda x: -x["bdt"],
    )

    fsne_cards = []
    for name in FSNE_ORDER:
        grp = [s for s in slices if s["fsne"] == name]
        b = sum(s["bdt"] for s in grp)
        k = sum(s["kl"] for s in grp)
        fsne_cards.append({
            "name": name,
            "bdt": round(b, 2),
            "kl": round(k, 2),
            "slices": len(grp),
            "pct_bdt": round((b / total_bdt) * 100.0, 1) if total_bdt > 0 else 0.0,
            "rule": FSNE_RULES_LABEL[name],
        })

    age_bands = []
    for band in AGE_BAND_ORDER:
        grp = [s for s in slices if s["age_band"] == band]
        age_bands.append({
            "band": band,
            "bdt": round(sum(s["bdt"] for s in grp), 2),
            "kl": round(sum(s["kl"] for s in grp), 2),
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
            cliff_total_bdt += s["bdt"]
            cliff_total_kl += s["kl"]
            cliff_rows += 1
            entry = cliff_by_day.setdefault(
                d300,
                {"day": d300, "date": (snap_date + timedelta(days=d300)).isoformat(), "bdt": 0.0, "kl": 0.0, "slices": 0},
            )
            entry["bdt"] += s["bdt"]
            entry["kl"] += s["kl"]
            entry["slices"] += 1
    cliff_days = sorted(
        ({**v, "bdt": round(v["bdt"], 2), "kl": round(v["kl"], 2)} for v in cliff_by_day.values()),
        key=lambda x: x["day"],
    )
    peak_day = max(cliff_days, key=lambda x: x["bdt"], default=None)

    # DOH cover bands (Unrestricted stock only).
    unrest_total_bdt = sum(s["bdt"] for s in unrest)
    doh_bands = []
    for band in DOH_BAND_ORDER:
        grp = [s for s in unrest if s["doh_band"] == band]
        b = sum(s["bdt"] for s in grp)
        k = sum(s["kl"] for s in grp)
        doh_bands.append({
            "band": band,
            "bdt": round(b, 2),
            "kl": round(k, 2),
            "slices": len(grp),
            "pct_bdt": round((b / unrest_total_bdt) * 100.0, 1) if unrest_total_bdt > 0 else 0.0,
        })

    # Brand DOH & Ageing leaderboard (top 12 by risk/value).
    brand_agg: dict[str, dict[str, Any]] = {}
    for s in slices:
        b = brand_agg.setdefault(
            s["brand"],
            {"brand": s["brand"], "bdt": 0.0, "kl": 0.0, "slow_non_bdt": 0.0, "slow_non_kl": 0.0, "slices": 0},
        )
        b["bdt"] += s["bdt"]
        b["kl"] += s["kl"]
        b["slices"] += 1
        if s["fsne"] in {"Slow Moving", "Non Moving", "Expired"}:
            b["slow_non_bdt"] += s["bdt"]
            b["slow_non_kl"] += s["kl"]
    brands_list = []
    for name, b in brand_agg.items():
        bp = brand_profiles.get(name, {})
        brands_list.append({
            "brand": name,
            "bdt": round(b["bdt"], 2),
            "kl": round(b["kl"], 2),
            "slow_non_bdt": round(b["slow_non_bdt"], 2),
            "slow_non_kl": round(b["slow_non_kl"], 2),
            "slices": b["slices"],
            "doh": bp.get("recommended_doh"),
            "doh_method": bp.get("method", "No Rate"),
            "seasonal": bool(bp.get("is_seasonal")),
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

    # Seasonal DOH validation panel (brands flagged seasonal with active Unrestricted stock).
    seasonal_brands = []
    for brand, bp in brand_profiles.items():
        if not bp.get("is_seasonal"):
            continue
        ubdt = brand_unrest_bdt.get(brand, 0.0)
        ukl = brand_unrest_kl.get(brand, 0.0)
        if ubdt <= 0 and ukl <= 0:
            continue
        seasonal_brands.append({
            "brand": brand,
            "unrest_bdt": round(ubdt, 2),
            "unrest_kl": round(ukl, 2),
            "slow_non_bdt": round(brand_slow_non_bdt.get(brand, 0.0), 2),
            "trailing3_doh": bp["trailing3_doh"],
            "annual12_doh": bp["annual12_doh"],
            "forward_doh": bp["forward_doh"],
            "peak_trough": bp["peak_trough"],
            "top3_share": bp["top3_share"],
            "sku_count": len(brand_skus.get(brand, set())),
            "curve": bp["curve"],
        })
    seasonal_brands.sort(key=lambda x: -x["unrest_bdt"])

    # Sort rows by value descending so the sheet opens on the largest active batches.
    rows = sorted(slices, key=lambda x: (-x["bdt"], x["depot"], x["sku"]))

    return {
        "version": COMPANY_FG_VERSION,
        "available": True,
        "as_of": parsed["as_of"],
        "sources": {
            "stock_file": stock_path.name,
            "primary_file": primary_path.name if primary_path else None,
            "ph_kl_hits": parsed["ph_kl_hits"],
        },
        "scope": {
            "total_bdt": round(total_bdt, 2),
            "total_kl": round(total_kl, 2),
            "slices": len(slices),
            "skus": len({s["sku"] for s in slices}),
            "unrest_bdt": round(unrest_total_bdt, 2),
            "unrest_kl": round(sum(s["kl"] for s in unrest), 2),
            "unrest_slices": len(unrest),
            "git_bdt": round(sum(s["bdt"] for s in git), 2),
            "git_kl": round(sum(s["kl"] for s in git), 2),
            "git_slices": len(git),
            "undated_git_bdt": round(sum(s["bdt"] for s in undated_git), 2),
            "undated_git_kl": round(sum(s["kl"] for s in undated_git), 2),
            "undated_git_slices": len(undated_git),
            "blocked_excluded_rows": parsed["excluded_blocked_rows"],
            "conflicting_mb_count": parsed["conflicting_mb_count"],
            "primary_available": primary is not None,
            "jash_share_pct": round(primary["jash_share"] * 100.0, 2) if primary else None,
            "primary_complete_months": len(complete_months),
            "primary_partial_month": primary["partial_month"] if primary else None,
            "over_60d_bdt": round(sum(x["bdt"] for x in doh_bands if x["band"] in {"60-90d", "90-180d", ">180d", "No Rate / ∞"}), 2),
            "over_60d_kl": round(sum(x["kl"] for x in doh_bands if x["band"] in {"60-90d", "90-180d", ">180d", "No Rate / ∞"}), 2),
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
        "seasonal": seasonal_brands,
        "rows": rows,
    }

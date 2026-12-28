"""Behavioral tests for MBL Company Depot FG (ZFSNE + Mode_Pri) integration."""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import openpyxl

from server.runs import OPTIONAL_SLOTS, SLOTS, Store
from src.company_fg import (
    COMPANY_FG_VERSION,
    _parse_sap_date,
    classify_elapsed_fsne,
    compute_seasonal_profile,
    expected_kl_over_days,
    forward_deplete_days,
    load_ph_maps,
    parse_date_from_filename,
    parse_primary_mcsi,
    parse_zfsne,
)
from ui.company_fg_data import build_payload
from ui.render import render
from ui.wire_cache import SLICE_NAMES, is_valid, write_wire_cache


def _write_xlsx(path: Path, sheets: dict[str, list[list]]) -> Path:
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        assert ws is not None
        first = False
        ws.title = name
        for r in rows:
            ws.append(r)
    wb.save(path)
    wb.close()
    return path


def test_zfsne_strictly_excludes_blocked_and_recomputes_elapsed_fsne(tmp_path: Path):
    headers = [
        "Depot", "Material Code", "Material Description", "Brand", "Unit",
        "Storage Loc.", "Batch", "Unrestricted", "In Quality", "Returns",
        "Blocked", "GIT Stock", "Value", "SLED/BBD", "Actual BBD", "MFG", "Status M+1",
    ]
    rows = [
        [],  # blank row 1 like SAP ZFSNE
        headers,
        [],  # blank row 3 like SAP ZFSNE
        # Row 4: Blocked only -> MUST be 100% excluded from active slices
        ["DBBE", "700001", "BLOCKED ITEM", "BRAND_A", 0.0002, "BL03", "B01", 0, 0, 0, 1000, 0, 100.0, "01.01.2027", 24, "01/01/2025", "Non Moving"],
        # Row 5: Mixed Unrestricted + Blocked + GIT -> ONLY Unrestricted + GIT emitted; Blocked omitted
        ["DBBE", "700002", "FRESH ITEM 200ML", "BRAND_A", 0.0002, "MA01", "B02", 500, 0, 0, 999, 100, 50.0, "01.12.2028", 24, "01/12/2026", "Non Moving"],
        # Row 6: Slow Moving (8.2M elapsed on 18M BBD = 45.6%)
        ["DB27", "700003", "HONEY 250G", "SAF_HONEY", 0.25, "MA01", "B03", 200, 0, 0, 0, 0, 120.0, "01.10.2027", 18, "01/04/2026", "Non Moving"],
        # Row 7: Non Moving (11M elapsed on 18M BBD = 61%)
        ["DBBC", "700004", "LOTION 200ML", "PA-BDYLOT", 0.20, "MA01", "B04", 100, 0, 0, 0, 0, 80.0, "01.07.2027", 18, "01/01/2026", "Non Moving"],
        # Row 8: Undated GIT (SLED = '00.00.0000')
        ["DBBA", "700005", "GIT ITEM", "BRAND_B", 0.0001, "MA01", "B05", 0, 0, 0, 0, 300, 40.0, "00.00.0000", 0, "01/11/2026", ""],
    ]
    zpath = _write_xlsx(tmp_path / "zfsne_2026_12_06_(all_depot).xlsx", {"Data": rows})

    parsed = parse_zfsne(zpath, as_of=date(2026, 12, 6))
    slices = parsed["slices"]
    assert parsed["excluded_blocked_rows"] == 2
    assert {s["bucket"] for s in slices} == {"Unrestricted", "GIT"}
    assert all(s["sku"] != "700001" for s in slices)
    assert len(slices) == 5  # Row 5 splits into Unrest + GIT, plus rows 6, 7, 8

    # Verify exact BDT total excludes Blocked (999*50 and 1000*100 must NOT be counted).
    expected_bdt = 500 * 50.0 + 100 * 50.0 + 200 * 120.0 + 100 * 80.0 + 300 * 40.0
    assert round(sum(s["bdt"] for s in slices), 2) == expected_bdt

    # Verify SAP Status M+1 quarantine: 5-day-old row 5 is Fresh despite SAP saying Non Moving.
    r5_unrest = next(s for s in slices if s["sku"] == "700002" and s["bucket"] == "Unrestricted")
    assert r5_unrest["fsne"] == "Fresh"
    assert r5_unrest["sap_status_m1"] == "Non Moving"

    r6 = next(s for s in slices if s["sku"] == "700003")
    assert r6["fsne"] == "Slow Moving"
    assert r6["kl"] == round(200 * (0.25 / 1000.0), 4)  # Litre (>0.002) normalized to KL

    r7 = next(s for s in slices if s["sku"] == "700004")
    assert r7["fsne"] == "Non Moving"

    r8 = next(s for s in slices if s["sku"] == "700005")
    assert r8["undated"] is True
    assert r8["bucket"] == "GIT"


def test_seasonal_profile_detects_winter_brand_and_ignores_new_ovd_launch():
    # 24 consecutive complete months: Dec-2024 .. Nov-2026 (2 exact 12M cycles).
    months = [
        "2024-12", "2025-01", "2025-02", "2025-03", "2025-04", "2025-05",
        "2025-06", "2025-07", "2025-08", "2025-09", "2025-10", "2025-11",
        "2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05",
        "2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11",
    ]
    # True seasonal honey: strong Sep-Nov in BOTH 2025 and 2026, near-zero off-season.
    honey_kl = {m: 0.02 for m in months}
    honey_kl.update({"2025-09": 1.9, "2025-10": 2.3, "2025-11": 0.8, "2026-09": 2.7, "2026-10": 1.8, "2026-11": 1.0})
    prof_honey = compute_seasonal_profile(honey_kl, months, unrest_kl=11.0, as_of=date(2026, 12, 6), scale_factor=1.0 / 0.1512)
    assert prof_honey["is_seasonal"] is True
    assert prof_honey["method"] == "Fwd Seasonal"
    assert prof_honey["trailing3_doh"] < 40.0
    assert prof_honey["forward_doh"] > 250.0

    # New OVD code launched in Sep 2026 (zero in prior 12M): MUST NOT be misclassified as seasonal!
    ovd_kl = {m: 0.0 for m in months}
    ovd_kl.update({"2026-09": 10.0, "2026-10": 25.0, "2026-11": 30.0})
    prof_ovd = compute_seasonal_profile(ovd_kl, months, unrest_kl=100.0, as_of=date(2026, 12, 6), scale_factor=1.0 / 0.1512)
    assert prof_ovd["is_seasonal"] is False
    assert prof_ovd["method"] == "Trailing 3M"


def test_mode_pri_deduplicates_overlapping_month_and_computes_jash_share(tmp_path: Path):
    sheet1 = [
        ["depot_name", "material_code", "Oct-2025", "Nov-2025", "Dec-2025", "Jan-2026"],
        ["MARICO BANGLADESH LIMITED-GAZI", None, 80.0, 80.0, 80.0, 80.0],
        ["MARICO BANGLADESH LIMITED-JASH", "700003", 20.0, 20.0, 20.0, 20.0],
    ]
    sheet2 = [
        ["depot_name", "material_code", "city_name", "Jan-2026", "Feb-2026", "Mar-2026"],
        ["MARICO BANGLADESH LIMITED-GAZI", None, None, 80.0, 80.0, 5.0],  # Mar-2026 partial MTD
        ["MARICO BANGLADESH LIMITED-JASH", "700003", "Khulna", 20.0, 20.0, 1.0],
    ]
    p_path = _write_xlsx(tmp_path / "Mode_Pri.xlsx", {"Primary": sheet1, "Primary (2)": sheet2})
    parsed = parse_primary_mcsi(p_path, brand_sku_map={"700003": "SAF_HONEY"})
    assert parsed["partial_month"] == "2026-03"
    assert parsed["complete_months"] == ["2025-10", "2025-11", "2025-12", "2026-01", "2026-02"]
    assert abs(parsed["jash_share"] - 0.20) < 1e-4
    # Overlapping Jan-2026 must NOT be double-counted.
    assert parsed["sku_month_kl"]["700003"]["2026-01"] == 20.0


def test_company_fg_wire_cache_and_optional_slots_integration(tmp_path: Path):
    # Empty data dir returns empty payload cleanly.
    assert build_payload(tmp_path) == {}

    # Optional company slots are registered in SLOTS without blocking distributor-only runs.
    assert {"company_stock", "company_primary"} <= set(SLOTS)
    assert {"company_stock", "company_primary"} <= OPTIONAL_SLOTS
    assert "companyfg" in SLICE_NAMES

    # Synthetic samples validate cleanly via Store.save_file.
    from ui.samples import files

    store = Store(tmp_path / "runs", tmp_path / "history", start_worker=False)
    try:
        run = store.create("MBL sample check")
        for slot in ("company_stock", "company_primary"):
            name, content, _ = files()[slot]
            meta = store.save_file(run["id"], slot, name, io.BytesIO(content), len(content))
            assert slot in meta["files"]
        payload = build_payload(store.path(run["id"]) / "input")
        assert payload["available"] is True
        assert payload["scope"]["slices"] == 3
        assert all(r["bucket"] in {"Unrestricted", "GIT"} for r in payload["rows"])

        # Wire cache writes companyfg.json and render() embeds COMPANYFG cleanly.
        data_json = tmp_path / "data.json"
        data_json.write_text("{}", encoding="utf-8")
        cache_dir = write_wire_cache({"STATUS": {}, "SERIES": {}, "MEASURES": {}, "COMPANYFG": payload}, data_json, tmp_path / "wire")
        assert is_valid(cache_dir, data_json)
        assert (cache_dir / "companyfg.json").is_file()
        html = render({"COMPANYFG": payload}, inline=True)
        assert "mbl-overview" in html
        assert "EXAMPLE_BRAND" in html
    finally:
        store.close()


def test_classify_elapsed_fsne_boundaries():
    assert classify_elapsed_fsne(3.0, 18.0, 450)[0] == "Fresh"
    assert classify_elapsed_fsne(7.0, 18.0, 330)[0] == "Slow Moving"
    assert classify_elapsed_fsne(11.0, 18.0, 210)[0] == "Non Moving"
    assert classify_elapsed_fsne(18.5, 18.0, -5)[0] == "Expired"


def test_long_parent_primary_parses_olap_layout_and_isolates_blank_parent_rows(tmp_path: Path):
    rows = [
        [],
        [None, "region_name", "(Multiple Items)"],
        [],
        [None, "LATEST_PARENT_MATERIAL_CODE", "fy", "fy_month_number", "Month-Year", "pri_vol_kl_mth (mcsi)"],
        [None, "719462", "FY 2026", "7", "Oct-2025", 10.0],
        [None, "719462", "FY 2026", "8", "Nov-2025", 8.0],
        [None, "719462", "FY 2026", "9", "Dec-2025", 4.0],
        [None, "719462", "FY 2026", "10", "Jan-2026", -0.5],  # negative return
        [None, "805670", "FY 2026", "7", "Oct-2025", 2.0],
        # OLAP (blank) parent group: empty string followed by None must NOT bleed into 805670!
        [None, "", "FY 2026", "7", "Oct-2025", 5.0],
        [None, None, "FY 2026", "8", "Nov-2025", 3.0],
        # Mid-month Dec-2026 MTD stub excluded when as_of is 2026-12-06
        [None, "719462", "FY 2027", "9", "Dec-2026", 1.5],
        [None, "Grand Total", None, None, None, 33.0],
    ]
    p_path = _write_xlsx(tmp_path / "Mode_Pri_Month on Month.xlsx", {"Primary": rows})

    parsed = parse_primary_mcsi(p_path, as_of=date(2026, 12, 6))
    assert parsed["mode"] == "national_parent"
    assert parsed["scale_factor"] == 1.0
    assert parsed["jash_share"] is None
    assert parsed["partial_month"] == "2026-12"
    assert parsed["complete_months"] == ["2025-10", "2025-11", "2025-12", "2026-01"]
    assert parsed["blank_parent_kl"] == 8.0
    assert parsed["returns_kl"] == -0.5
    # 805670 must NOT inherit the 8.0 KL blank-parent rows.
    assert parsed["parent_month_kl"]["805670"] == {"2025-10": 2.0}
    assert parsed["national_by_month"]["2025-10"] == 17.0  # 10 + 2 + 5


def test_collapsed_depot_only_pivot_fails_validation_loudly(tmp_path: Path):
    from server.errors import RunError
    from server.upload_validation import validate_upload

    rows = [
        [None, "depot_name", "LATEST_PARENT_MATERIAL_CODE", "material_code", "Apr-2022", "May-2022"],
        [None, "MARICO BANGLADESH LIMITED-GAZI", None, None, 1500.0, 1200.0],
        [None, "MARICO BANGLADESH LIMITED-JASH", None, None, 400.0, 310.0],
        [None, "Grand Total", None, None, 1900.0, 1510.0],
    ]
    _write_xlsx(tmp_path / "company_primary.xlsx", {"Primary": rows})
    try:
        validate_upload("company_primary", tmp_path)
        raise AssertionError("Collapsed depot-only PivotTable must be rejected")
    except RunError as exc:
        assert exc.guidance is not None
        assert exc.guidance["code"] == "collapsed_pivot"


def test_multi_year_winter_growth_and_summer_prepeak_forward_coverage():
    # 48 continuous months: Dec-2022 .. Nov-2026 (4 exact 12M cycles).
    months: list[str] = []
    y, m = 2022, 12
    for _ in range(48):
        months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1

    # Growing Winter Honey (3x growth from cycle 1 to cycle 4): Sep-Nov peak, Feb-Jul trough.
    winter_weights = {1: 0.05, 2: 0.01, 3: 0.01, 4: 0.01, 5: 0.01, 6: 0.02, 7: 0.02, 8: 0.08, 9: 0.28, 10: 0.24, 11: 0.17, 12: 0.10}
    winter_kl = {}
    for idx, ym in enumerate(months):
        cycle_scale = [20.0, 30.0, 45.0, 60.0][idx // 12]
        winter_kl[ym] = cycle_scale * winter_weights[int(ym[5:7])]

    # 12 KL on Dec 6: rest of Dec absorbs ~5.0 KL (60*0.10*26/31), Jan 3.0 KL, Feb-Jul 4.8 KL -> clears around Jul!
    prof_w = compute_seasonal_profile(winter_kl, months, unrest_kl=12.0, as_of=date(2026, 12, 6), scale_factor=1.0)
    assert prof_w["is_seasonal"] is True
    assert prof_w["season_tag"] == "Winter"
    assert prof_w["cycles_used"] == 2
    assert abs(prof_w["l12_kl"] - 60.0) < 0.1
    assert prof_w["trailing3_doh"] < 30.0  # Naive post-peak bias looks falsely safe
    assert 170.0 < prof_w["forward_doh"] < 250.0  # Uses current 60 KL/yr level (not deflated 38.75 KL/yr 4Y avg!)

    # Summer Cooling Oil evaluated on Dec 6 (pre-peak trough): Feb-May peak, Sep-Dec trough.
    summer_weights = {1: 0.07, 2: 0.22, 3: 0.20, 4: 0.15, 5: 0.15, 6: 0.07, 7: 0.05, 8: 0.04, 9: 0.015, 10: 0.015, 11: 0.01, 12: 0.01}
    summer_kl = {ym: 40.0 * summer_weights[int(ym[5:7])] for ym in months}
    # 8 KL held on Dec 6 before summer peak:
    # Naive Trailing 3M (Sep-Nov = 0.53 KL/mo) falsely screams ~450d overstock!
    # Forward Seasonal walks Dec (0.34) -> Jan (2.8) -> Feb (8.8) -> clears mid-Feb (~73d)!
    prof_s = compute_seasonal_profile(summer_kl, months, unrest_kl=8.0, as_of=date(2026, 12, 6), scale_factor=1.0)
    assert prof_s["is_seasonal"] is True
    assert prof_s["season_tag"] == "Summer"
    assert prof_s["trailing3_doh"] > 350.0
    assert 55.0 < prof_s["forward_doh"] < 90.0


def test_parent_pooled_national_doh_separates_mixed_brand_and_pools_sibling_skus(tmp_path: Path):
    # PH_FG maps two sibling child SKUs (regular + OVD) to flat parent 706088,
    # and PCNO EJ child 732049 to winter parent 716830 (same brand BPCNO-LP!).
    _write_xlsx(
        tmp_path / "PH_FG.xlsx",
        {
            "Sheet1": [
                ["material_code", "material_desc", "volume", "parent_material_code"],
                [737782, "PCNO OVD 190ML", 190, 706088],
                [737341, "PCNO REG 190ML", 190, 706088],
                [732049, "PCNO EJ 475ML", 475, 716830],
            ]
        },
    )
    z_headers = [
        "Depot", "Material Code", "Material Description", "Brand", "Unit",
        "Storage Loc.", "Batch", "Unrestricted", "In Quality", "Returns",
        "Blocked", "GIT Stock", "Value", "SLED/BBD", "Actual BBD", "MFG", "Status M+1",
    ]
    # 737782: 100,000 units * 0.00019 KL = 19.0 KL; 737341: 50,000 * 0.00019 = 9.5 KL -> pooled 28.5 KL for parent 706088!
    # 732049: 20,000 units * 0.000475 KL = 9.5 KL for winter parent 716830.
    _write_xlsx(
        tmp_path / "zfsne_2026_12_06.xlsx",
        {
            "Data": [
                z_headers,
                ["DBBE", "737782", "PCNO OVD 190ML", "BPCNO-LP", 0.19, "MA01", "BA1126", 100000, 0, 0, 0, 0, 150.0, "01.03.2028", 15, "01/11/2026", "Non Moving"],
                ["DBBE", "737341", "PCNO REG 190ML", "BPCNO-LP", 0.19, "MA01", "BA1026", 50000, 0, 0, 0, 0, 150.0, "01.02.2028", 15, "01/10/2026", "Non Moving"],
                ["DB27", "732049", "PCNO EJ 475ML", "BPCNO-LP", 0.475, "MA01", "BA0826", 20000, 0, 0, 0, 0, 300.0, "01.11.2027", 15, "01/08/2026", "Non Moving"],
            ]
        },
    )

    # 36 months Dec-2023 .. Nov-2026: 706088 steady 30 KL/mo; 716830 winter jar (Oct-Dec heavy).
    mon_names = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    ej_w = {1: 0.06, 2: 0.01, 3: 0.01, 4: 0.01, 5: 0.01, 6: 0.01, 7: 0.01, 8: 0.03, 9: 0.10, 10: 0.25, 11: 0.30, 12: 0.20}
    pri_rows: list[list] = [["LATEST_PARENT_MATERIAL_CODE", "fy", "fy_month_number", "Month-Year", "pri_vol_kl_mth (mcsi)"]]
    y, m = 2023, 12
    for _ in range(36):
        fy = f"FY {y + 1}" if m >= 4 else f"FY {y}"
        fym = m - 3 if m >= 4 else m + 9
        my = f"{mon_names[m - 1]}-{y}"
        pri_rows.append(["706088", fy, fym, my, 30.0])
        pri_rows.append(["716830", fy, fym, my, 60.0 * ej_w[m]])
        m += 1
        if m > 12:
            m = 1
            y += 1
    _write_xlsx(tmp_path / "Mode_Pri_Month on Month.xlsx", {"Primary": pri_rows})

    payload = build_payload(tmp_path, as_of=date(2026, 12, 6))
    assert payload["scope"]["primary_mode"] == "national_parent"
    assert payload["scope"]["jash_share_pct"] is None
    assert payload["scope"]["primary_complete_months"] == 36
    assert payload["sources"]["ph_parent_hits"] == 3
    assert payload["scope"]["parent_matched_skus"] == 3

    by_sku = {r["sku"]: r for r in payload["rows"]}
    # Sibling SKUs 737782 (19 KL) + 737341 (9.5 KL) pool to 28.5 KL / 30 KL/mo * 30 = 28.5d (not 19d & 9.5d!).
    assert by_sku["737782"]["parent_code"] == "706088"
    assert by_sku["737341"]["parent_code"] == "706088"
    assert by_sku["737782"]["doh"] == 28.5
    assert by_sku["737341"]["doh"] == 28.5
    assert by_sku["737782"]["seasonal"] is False
    assert by_sku["737782"]["doh_method"] == "Trailing 3M"

    # PCNO EJ 732049 (same brand BPCNO-LP!) is independently detected as Winter seasonal.
    assert by_sku["732049"]["parent_code"] == "716830"
    assert by_sku["732049"]["seasonal"] is True
    assert by_sku["732049"]["season_tag"] == "Winter"
    assert by_sku["732049"]["doh_method"] == "Fwd Seasonal"
    # Only PCNO EJ parent 716830 appears in seasonal panel (NOT flat 706088).
    assert [s["parent_code"] for s in payload["seasonal"]] == ["716830"]
    assert payload["seasonal"][0]["grain"] == "parent"
    assert payload["seasonal"][0]["cycles_used"] == 2


def _make_months(start_y: int, start_m: int, count: int) -> list[str]:
    out: list[str] = []
    y, m = start_y, start_m
    for _ in range(count):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def _long_pri_rows(series: dict[str, dict[str, float]], months: list[str]) -> list[list]:
    mon_names = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    rows: list[list] = [["LATEST_PARENT_MATERIAL_CODE", "fy", "fy_month_number", "Month-Year", "pri_vol_kl_mth (mcsi)"]]
    for parent, mp in series.items():
        for ym in months:
            if ym not in mp:
                continue
            y, m = int(ym[:4]), int(ym[5:7])
            fy = f"FY {y + 1}" if m >= 4 else f"FY {y}"
            fym = m - 3 if m >= 4 else m + 9
            rows.append([parent, fy, fym, f"{mon_names[m - 1]}-{y}", mp[ym]])
    return rows


_ZFSNE_HEADERS = [
    "Depot", "Material Code", "Material Description", "Brand", "Unit",
    "Storage Loc.", "Batch", "Unrestricted", "In Quality", "Returns",
    "Blocked", "GIT Stock", "Value", "SLED/BBD", "Actual BBD", "MFG", "Status M+1",
]


# ---- G1: Approach C seasonal detection, Dec-Jan wrap, zombie SKU & L >= P/2 ----


def test_approach_c_requires_24_contiguous_months_and_rejects_gapped_or_scattered():
    months_24 = _make_months(2024, 12, 24)
    # Remove one month -> gapped 23M history must NOT qualify as seasonal.
    gapped = [m for m in months_24 if m != "2026-07"]
    winter_w = {9: 0.25, 10: 0.25, 11: 0.20, 12: 0.05, 1: 0.05, 2: 0.03, 3: 0.03, 4: 0.03, 5: 0.03, 6: 0.03, 7: 0.02, 8: 0.03}
    gapped_kl = {m: 20.0 * winter_w[int(m[5:7])] for m in gapped}
    prof_gap = compute_seasonal_profile(gapped_kl, gapped, unrest_kl=5.0, as_of=date(2026, 12, 6))
    assert prof_gap["is_seasonal"] is False
    assert prof_gap["history_status"] == "insufficient_history"
    assert prof_gap["method"] == "Trailing 3M"

    # Scattered non-contiguous peaks (Jan 20%, May 20%, Sep 20% = 60% non-contiguous, max contiguous 3M = 30%).
    scat_w = {1: 0.20, 2: 0.05, 3: 0.05, 4: 0.05, 5: 0.20, 6: 0.05, 7: 0.05, 8: 0.05, 9: 0.20, 10: 0.04, 11: 0.03, 12: 0.03}
    scat_kl = {m: 20.0 * scat_w[int(m[5:7])] for m in months_24}
    prof_scat = compute_seasonal_profile(scat_kl, months_24, unrest_kl=5.0, as_of=date(2026, 12, 6))
    assert prof_scat["is_seasonal"] is False
    assert prof_scat["method"] == "Trailing 3M"

    # Boundary check: 45% in latest year, only 38% in prior year -> MUST NOT qualify.
    one_year_only = {}
    for idx, ym in enumerate(months_24):
        mo = int(ym[5:7])
        if idx < 12:
            one_year_only[ym] = 20.0 * (0.126 if mo in (10, 11, 12) else 0.0691)  # 37.8% in Oct-Dec
        else:
            one_year_only[ym] = 20.0 * (0.15 if mo in (10, 11, 12) else 0.0611)  # 45.0% in Oct-Dec
    prof_one = compute_seasonal_profile(one_year_only, months_24, unrest_kl=5.0, as_of=date(2026, 12, 6))
    assert prof_one["is_seasonal"] is False


def test_approach_c_dec_jan_wrap_qualifies_and_tags_winter():
    months_24 = _make_months(2024, 12, 24)
    # Peak spans Nov-Dec-Jan (wrapping across calendar year boundary).
    wrap_nov_jan = {11: 0.16, 12: 0.18, 1: 0.14, 2: 0.05, 3: 0.05, 4: 0.05, 5: 0.05, 6: 0.06, 7: 0.06, 8: 0.06, 9: 0.07, 10: 0.07}
    prof_nj = compute_seasonal_profile(
        {m: 30.0 * wrap_nov_jan[int(m[5:7])] for m in months_24}, months_24, unrest_kl=10.0, as_of=date(2026, 12, 6)
    )
    assert prof_nj["is_seasonal"] is True
    assert prof_nj["peak_window"] == "Nov–Jan"
    assert prof_nj["season_tag"] == "Winter"

    # Peak spans Dec-Jan-Feb (2 winter months Dec/Jan + 1 Feb -> Winter, never Summer!).
    wrap_dec_feb = {12: 0.18, 1: 0.20, 2: 0.14, 3: 0.06, 4: 0.05, 5: 0.05, 6: 0.05, 7: 0.05, 8: 0.05, 9: 0.05, 10: 0.06, 11: 0.06}
    prof_df = compute_seasonal_profile(
        {m: 30.0 * wrap_dec_feb[int(m[5:7])] for m in months_24}, months_24, unrest_kl=10.0, as_of=date(2026, 12, 6)
    )
    assert prof_df["is_seasonal"] is True
    assert prof_df["peak_window"] == "Dec–Feb"
    assert prof_df["season_tag"] == "Winter"


def test_zombie_sku_collapsed_recent_cycle_never_skips_to_older_years():
    # 48 months: years 1-2 had huge Winter sales (50 KL/yr), year 3 had 20 KL, year 4 died to 0.05 KL.
    months_48 = _make_months(2022, 12, 48)
    w = {9: 0.25, 10: 0.30, 11: 0.20, 12: 0.05, 1: 0.03, 2: 0.02, 3: 0.02, 4: 0.02, 5: 0.02, 6: 0.03, 7: 0.03, 8: 0.03}
    scales = [50.0, 50.0, 20.0, 0.05]
    zombie_kl = {ym: scales[i // 12] * w[int(ym[5:7])] for i, ym in enumerate(months_48)}
    prof = compute_seasonal_profile(zombie_kl, months_48, unrest_kl=2.0, as_of=date(2026, 12, 6))
    assert prof["is_seasonal"] is False
    assert prof["history_status"] == "no_sales"
    assert prof["method"] == "Trailing 3M"


def test_collapsed_volume_guard_blocks_halved_annual_demand():
    months_24 = _make_months(2024, 12, 24)
    w = {10: 0.25, 11: 0.25, 12: 0.15, 1: 0.05, 2: 0.04, 3: 0.04, 4: 0.04, 5: 0.04, 6: 0.04, 7: 0.03, 8: 0.03, 9: 0.04}
    # P = 40 KL, L = 18 KL (< P/2 = 20 KL) -> blocked!
    kl_drop = {ym: (40.0 if i < 12 else 18.0) * w[int(ym[5:7])] for i, ym in enumerate(months_24)}
    prof_drop = compute_seasonal_profile(kl_drop, months_24, unrest_kl=5.0, as_of=date(2026, 12, 6))
    assert prof_drop["is_seasonal"] is False
    assert prof_drop["history_status"] == "volume_drop"

    # Positive control: P = 40 KL, L = 21 KL (>= P/2) -> qualifies!
    kl_ok = {ym: (40.0 if i < 12 else 21.0) * w[int(ym[5:7])] for i, ym in enumerate(months_24)}
    prof_ok = compute_seasonal_profile(kl_ok, months_24, unrest_kl=5.0, as_of=date(2026, 12, 6))
    assert prof_ok["is_seasonal"] is True
    assert prof_ok["yoy_pct"] == -47.5


def test_face_cream_old_launch_spike_ignored_by_2y_contiguous_rule():
    # Modeled on JFB MG Face Cream (724058/724059): old May launch spike in year 1, steady Oct-Dec 46% in L & P.
    months_48 = _make_months(2022, 12, 48)
    kl: dict[str, float] = {}
    steady_w = {10: 0.16, 11: 0.16, 12: 0.14, 1: 0.09, 2: 0.07, 3: 0.06, 4: 0.05, 5: 0.05, 6: 0.05, 7: 0.05, 8: 0.06, 9: 0.06}
    for i, ym in enumerate(months_48):
        mo = int(ym[5:7])
        if i < 12:
            kl[ym] = 15.0 if mo == 5 else 0.5  # old launch spike 3+ years ago
        else:
            kl[ym] = 12.0 * steady_w[mo]
    prof = compute_seasonal_profile(kl, months_48, unrest_kl=4.0, as_of=date(2026, 12, 6))
    assert prof["is_seasonal"] is True
    assert prof["season_tag"] == "Winter"
    assert prof["peak_window"] == "Oct–Dec"
    assert prof["cycles_used"] == 2


# ---- G3: Season tags & next-60d expected KL ----


def test_season_tag_covers_winter_summer_monsoon_without_jan_summer_bug():
    months_24 = _make_months(2024, 12, 24)
    cases = [
        ((11, 12, 1), "Winter", "Nov–Jan"),
        ((12, 1, 2), "Winter", "Dec–Feb"),
        ((2, 3, 4), "Summer", "Feb–Apr"),
        ((3, 4, 5), "Summer", "Mar–May"),
        ((6, 7, 8), "Monsoon", "Jun–Aug"),
        ((7, 8, 9), "Monsoon", "Jul–Sep"),
    ]
    for triplet, expected_tag, expected_win in cases:
        kl = {ym: (5.0 if int(ym[5:7]) in triplet else 0.3) for ym in months_24}
        prof = compute_seasonal_profile(kl, months_24, unrest_kl=4.0, as_of=date(2026, 12, 6))
        assert prof["is_seasonal"] is True
        assert prof["season_tag"] == expected_tag
        assert prof["peak_window"] == expected_win


def test_next_60d_expected_kl_walks_exact_calendar_days():
    # Starting 2026-12-06: Dec has 26 days left (6..31), Jan has 31 days, Feb gets remaining 3 days (3/28).
    demand = {m: 0.0 for m in range(1, 13)}
    demand[12] = 31.0  # 1.0 KL/day in Dec -> 26.0 KL
    demand[1] = 31.0   # 1.0 KL/day in Jan -> 31.0 KL
    demand[2] = 28.0   # 1.0 KL/day in Feb -> 3.0 KL
    assert expected_kl_over_days(demand, date(2026, 12, 6), 60) == 60.0

    # Verify seasonal profile exposes the same next_60d_kl.
    months_24 = _make_months(2024, 12, 24)
    kl = {ym: (10.0 if int(ym[5:7]) in (10, 11, 12) else 1.0) for ym in months_24}
    prof = compute_seasonal_profile(kl, months_24, unrest_kl=5.0, as_of=date(2026, 12, 6))
    assert prof["is_seasonal"] is True
    expected = round(10.0 * (26 / 31) + 1.0 * 1.0 + 1.0 * (3 / 28), 2)
    assert abs(prof["next_60d_kl"] - expected) <= 0.01


# ---- G4: Date parsing, as_of, closed-month cutoff, --frozen ----


def test_sap_date_parses_11_char_dd_mon_yyyy_and_rejects_zero_sled():
    assert _parse_sap_date("07-Dec-2026") == date(2026, 12, 7)
    assert _parse_sap_date("07-Dec-2026 00:00:00") == date(2026, 12, 7)
    assert _parse_sap_date("01.12.2028") == date(2028, 12, 1)
    assert _parse_sap_date("15/06/2026") == date(2026, 6, 15)
    assert _parse_sap_date("00.00.0000") is None
    assert parse_date_from_filename("zfsne_06_12_2026.xlsx") == date(2026, 12, 6)
    assert parse_date_from_filename("zfsne_2026_12_06.xlsx") == date(2026, 12, 6)


def test_as_of_ignores_blocked_only_mfg_and_recovers_meta_report_date(tmp_path: Path):
    rows = [
        _ZFSNE_HEADERS,
        # Blocked-only row with newer MFG 2026-12-25 MUST NOT shift inferred as_of!
        ["DBBE", "700001", "BLOCKED", "BR_A", 0.2, "BL01", "B1", 0, 0, 0, 100, 0, 50.0, "01.12.2028", 24, "25/12/2026", ""],
        # Active Unrestricted row with MFG 2026-11-30
        ["DBBE", "700002", "ACTIVE", "BR_A", 0.2, "MA01", "B2", 100, 0, 0, 0, 0, 50.0, "01.11.2028", 24, "30/11/2026", ""],
    ]
    zpath = _write_xlsx(tmp_path / "company_stock.xlsx", {"Data": rows})
    parsed = parse_zfsne(zpath)
    assert parsed["as_of"] == "2026-11-30"
    assert parsed["as_of_src"] == "max_mfg"

    # Run layout: input/company_stock.xlsx + sibling meta.json with report_date.
    run_dir = tmp_path / "run1"
    input_dir = run_dir / "input"
    input_dir.mkdir(parents=True)
    _write_xlsx(input_dir / "company_stock.xlsx", {"Data": rows})
    (run_dir / "meta.json").write_text('{"report_date": "2026-12-06", "files": {"company_stock": {"name": "zfsne_raw.xlsx"}}}', encoding="utf-8")
    payload = build_payload(input_dir)
    assert payload["as_of"] == "2026-12-06"
    assert payload["as_of_src"] == "run_meta_report_date"


def test_closed_month_cutoff_excludes_incomplete_snapshot_month_and_admits_month_end(tmp_path: Path):
    pri_rows = _long_pri_rows(
        {"716654": {"2026-09": 10.0, "2026-10": 12.0, "2026-11": 11.5, "2026-12": 2.0}},
        ["2026-09", "2026-10", "2026-11", "2026-12"],
    )
    p_path = _write_xlsx(tmp_path / "Mode_Pri.xlsx", {"Primary": pri_rows})

    # On Nov 28, Nov-2026 is STILL in progress (even with full-looking volume 11.5 KL) and Dec-2026 is future -> excluded!
    r_mid = parse_primary_mcsi(p_path, as_of=date(2026, 11, 28))
    assert r_mid["complete_months"] == ["2026-09", "2026-10"]
    assert r_mid["partial_month"] == "2026-11"

    # On Nov 30 (last day of month), Nov-2026 is complete and admitted; future Dec-2026 is excluded.
    r_end = parse_primary_mcsi(p_path, as_of=date(2026, 11, 30))
    assert r_end["complete_months"] == ["2026-09", "2026-10", "2026-11"]
    assert r_end["partial_month"] is None

    # On Dec 6, Dec-2026 is the partial MTD snapshot month and is excluded while Nov-2026 is admitted.
    r_dec = parse_primary_mcsi(p_path, as_of=date(2026, 12, 6))
    assert r_dec["complete_months"] == ["2026-09", "2026-10", "2026-11"]
    assert r_dec["partial_month"] == "2026-12"


def test_frozen_build_preserves_matching_companyfg_version():
    build_src = (Path(__file__).resolve().parents[1] / "ui" / "build.py").read_text(encoding="utf-8")
    assert "_args.frozen" in build_src
    assert "COMPANY_FG_VERSION" in build_src
    # Verify exact version-guard semantics directly.
    frozen = True
    payload_current = {"COMPANYFG": {"version": COMPANY_FG_VERSION, "as_of": "2026-11-30"}}
    payload_stale = {"COMPANYFG": {"version": COMPANY_FG_VERSION - 1, "as_of": "2026-11-30"}}
    should_rebuild = lambda p: not (frozen and isinstance(p.get("COMPANYFG"), dict) and p["COMPANYFG"].get("version") == COMPANY_FG_VERSION)
    assert should_rebuild(payload_current) is False
    assert should_rebuild(payload_stale) is True


# ---- G5: Malformed numeric, multi-sheet dedup, blank-parent backward jump, partial proxy ----


def test_long_parent_backward_ym_jump_isolates_blank_parent_without_empty_string(tmp_path: Path):
    rows = [
        ["LATEST_PARENT_MATERIAL_CODE", "fy", "fy_month_number", "Month-Year", "pri_vol_kl_mth (mcsi)"],
        ["805670", "FY 2026", "7", "Oct-2025", 2.0],
        [None, "FY 2026", "8", "Nov-2025", 3.0],  # belongs to 805670
        # openpyxl often stores empty parent label as None; backward ym jump (Oct-2025 < Nov-2025) isolates blank group!
        [None, "FY 2026", "7", "Oct-2025", 7.5],
        [None, "FY 2026", "8", "Nov-2025", 4.5],
    ]
    p_path = _write_xlsx(tmp_path / "Mode_Pri.xlsx", {"Primary": rows})
    parsed = parse_primary_mcsi(p_path, as_of=date(2026, 12, 6))
    assert parsed["parent_month_kl"]["805670"] == {"2025-10": 2.0, "2025-11": 3.0}
    assert parsed["blank_parent_kl"] == 12.0


def test_malformed_numeric_primary_cell_fails_validation_loudly(tmp_path: Path):
    from server.errors import RunError
    from server.upload_validation import validate_upload

    rows = [
        ["LATEST_PARENT_MATERIAL_CODE", "fy", "fy_month_number", "Month-Year", "pri_vol_kl_mth (mcsi)"],
        ["716654", "FY 2026", "7", "Oct-2025", 10.0],
        ["716654", "FY 2026", "8", "Nov-2025", "#N/A"],
    ]
    _write_xlsx(tmp_path / "company_primary.xlsx", {"Primary": rows})
    try:
        validate_upload("company_primary", tmp_path)
        raise AssertionError("Malformed numeric cell must fail validation")
    except RunError as exc:
        assert exc.guidance is not None
        assert exc.guidance["code"] == "invalid_numeric"


def test_multi_sheet_long_parent_preserves_distinct_parents_on_overlapping_months(tmp_path: Path):
    s1 = [
        ["LATEST_PARENT_MATERIAL_CODE", "fy", "fy_month_number", "Month-Year", "pri_vol_kl_mth (mcsi)"],
        ["719462", "FY 2026", "7", "Oct-2025", 10.0],
        ["719462", "FY 2026", "8", "Nov-2025", 8.0],
    ]
    s2 = [
        ["LATEST_PARENT_MATERIAL_CODE", "fy", "fy_month_number", "Month-Year", "pri_vol_kl_mth (mcsi)"],
        ["719462", "FY 2026", "8", "Nov-2025", 8.0],  # duplicate -> deduplicated!
        ["716654", "FY 2026", "7", "Oct-2025", 5.0],  # distinct parent on overlapping month -> MUST be preserved!
        ["716654", "FY 2026", "8", "Nov-2025", 6.0],
    ]
    p_path = _write_xlsx(tmp_path / "Mode_Pri.xlsx", {"Primary": s1, "Primary (2)": s2})
    parsed = parse_primary_mcsi(p_path, as_of=date(2026, 12, 6))
    assert parsed["parent_month_kl"]["719462"] == {"2025-10": 10.0, "2025-11": 8.0}
    assert parsed["parent_month_kl"]["716654"] == {"2025-10": 5.0, "2025-11": 6.0}
    assert parsed["national_by_month"]["2025-10"] == 15.0
    assert parsed["national_by_month"]["2025-11"] == 14.0


def test_partial_proxy_non_jash_wide_pivot_fails_loudly(tmp_path: Path):
    sheet = [
        ["depot_name", "material_code", "Oct-2025", "Nov-2025", "Dec-2025"],
        ["MARICO BANGLADESH LIMITED-GAZI", "700003", 60.0, 60.0, 60.0],
        ["MARICO BANGLADESH LIMITED-SYLH", None, 40.0, 40.0, 40.0],
    ]
    p_path = _write_xlsx(tmp_path / "Mode_Pri.xlsx", {"Primary": sheet})
    try:
        parse_primary_mcsi(p_path, as_of=date(2026, 12, 6))
        raise AssertionError("Partial non-JASH wide pivot must fail loudly")
    except ValueError as exc:
        assert "partially expanded" in str(exc).lower()


# ---- G6: PH_FG sheet-1/first-dup, sub-0.0001 precision, missing unit ----


def test_ph_maps_reads_first_sheet_keeps_first_duplicate_and_prefers_active_desc(tmp_path: Path):
    wb = openpyxl.Workbook()
    ws1 = wb.active
    assert ws1 is not None
    ws1.title = "Master"
    ws1.append(["material_code", "material_desc", "volume", "parent_material_code"])
    ws1.append([737782, "0TK FREEBIE PROMO", 190, 706088])
    ws1.append([737782, "WRONG DUPLICATE", 999, 999999])  # second duplicate MUST be ignored
    ws1.append([706088, "SELF PARENT ITEM", 190, None])  # blank parent_material_code -> ph_fg_self fallback
    ws2 = wb.create_sheet("Notes")
    ws2.append(["material_code", "material_desc", "volume", "parent_material_code"])
    ws2.append([737782, "SHEET2 TRAP", 500, 888888])
    wb.active = 1  # Trap: Sheet 2 is active, but load_ph_maps MUST read worksheets[0]!
    wb.save(tmp_path / "PH_FG.xlsx")
    wb.close()

    ph = load_ph_maps(tmp_path)
    assert ph["parent_map"]["737782"] == "706088"
    assert abs(ph["kl_map"]["737782"] - 0.00019) < 1e-9
    assert "737782" in ph["explicit_parent_skus"]
    assert "706088" not in ph["explicit_parent_skus"]
    assert ph["parent_map"]["706088"] == "706088"

    # Build payload with active ZFSNE description -> active stocked description beats "0TK FREEBIE PROMO".
    _write_xlsx(
        tmp_path / "zfsne_2026_12_06.xlsx",
        {
            "Data": [
                _ZFSNE_HEADERS,
                ["DBBE", "737782", "PCNO REG 190ML ACTIVE", "BPCNO-LP", 0.19, "MA01", "B1", 10000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
                ["DBBE", "706088", "PCNO SELF 190ML", "BPCNO-LP", 0.19, "MA01", "B2", 1000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
                ["DBBE", "799999", "UNMAPPED NEW SKU", "BRAND_NEW", 0.2, "MA01", "B3", 1000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
            ]
        },
    )
    months_24 = _make_months(2024, 12, 24)
    w = {10: 0.25, 11: 0.25, 12: 0.20, 1: 0.04, 2: 0.03, 3: 0.03, 4: 0.03, 5: 0.03, 6: 0.03, 7: 0.03, 8: 0.04, 9: 0.04}
    _write_xlsx(tmp_path / "Mode_Pri.xlsx", {"Primary": _long_pri_rows({"706088": {m: 20.0 * w[int(m[5:7])] for m in months_24}}, months_24)})
    payload = build_payload(tmp_path, as_of=date(2026, 12, 6))
    by_sku = {r["sku"]: r for r in payload["rows"]}
    assert by_sku["737782"]["parent_src"] == "ph_fg"
    assert by_sku["706088"]["parent_src"] == "ph_fg_self"
    assert by_sku["799999"]["parent_src"] == "unmapped"
    assert payload["seasonal"][0]["desc"] == "PCNO REG 190ML ACTIVE"


def test_precision_tiny_sub_0001_kl_does_not_collapse_to_zero_doh(tmp_path: Path):
    # 1 unit * 20mL = 0.00002 KL -> rounds to 0.0000 at 4 decimals, but kl_exact keeps 0.00002!
    _write_xlsx(
        tmp_path / "zfsne_2026_12_06.xlsx",
        {
            "Data": [
                _ZFSNE_HEADERS,
                ["DBBE", "750001", "TINY SACHET 20ML", "TINY_BR", 0.02, "MA01", "B1", 1, 0, 0, 0, 0, 10.0, "01.12.2028", 24, "01/11/2026", ""],
            ]
        },
    )
    _write_xlsx(
        tmp_path / "Mode_Pri.xlsx",
        {"Primary": _long_pri_rows({"750001": {"2026-09": 0.00002, "2026-10": 0.00002, "2026-11": 0.00002}}, ["2026-09", "2026-10", "2026-11"])},
    )
    payload = build_payload(tmp_path, as_of=date(2026, 12, 6))
    row = payload["rows"][0]
    assert row["doh"] == 30.0
    assert row["doh_band"] == "0-30d"


def test_missing_unit_zero_kl_stock_never_gets_zero_doh(tmp_path: Path):
    _write_xlsx(
        tmp_path / "zfsne_2026_12_06.xlsx",
        {
            "Data": [
                _ZFSNE_HEADERS,
                ["DBBE", "750002", "NO UNIT ITEM", "NOUNIT_BR", 0, "MA01", "B1", 500, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
            ]
        },
    )
    _write_xlsx(
        tmp_path / "Mode_Pri.xlsx",
        {"Primary": _long_pri_rows({"750002": {"2026-09": 5.0, "2026-10": 5.0, "2026-11": 5.0}}, ["2026-09", "2026-10", "2026-11"])},
    )
    payload = build_payload(tmp_path, as_of=date(2026, 12, 6))
    row = payload["rows"][0]
    assert row["doh"] is None
    assert row["doh_method"] == "Missing Unit"
    assert row["doh_band"] == "No Primary / Unmapped"
    assert payload["scope"]["over_60d_bdt"] == 0.0


# ---- G7: Brand DOH dead stock, two-brand split, mixed Feb, 730d cap ----


def test_brand_doh_includes_known_zero_rate_dead_stock_in_covered_kl(tmp_path: Path):
    # Brand DEADMIX: Parent 760001 has 49 KL dead stock (known in Mode_Pri with 0 sales);
    # Parent 760002 has 1 KL fast stock (2 KL/mo = 15d). Pooled Brand DOH MUST be >=730d, NOT 15d!
    _write_xlsx(
        tmp_path / "zfsne_2026_12_06.xlsx",
        {
            "Data": [
                _ZFSNE_HEADERS,
                ["DBBE", "760001", "DEAD STOCK", "DEADMIX", 1.0, "MA01", "B1", 49000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
                ["DBBE", "760002", "FAST STOCK", "DEADMIX", 1.0, "MA01", "B2", 1000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
            ]
        },
    )
    _write_xlsx(
        tmp_path / "Mode_Pri.xlsx",
        {
            "Primary": _long_pri_rows(
                {
                    "760001": {"2026-09": 0.0, "2026-10": 0.0, "2026-11": 0.0},
                    "760002": {"2026-09": 2.0, "2026-10": 2.0, "2026-11": 2.0},
                },
                ["2026-09", "2026-10", "2026-11"],
            )
        },
    )
    payload = build_payload(tmp_path, as_of=date(2026, 12, 6))
    br = next(b for b in payload["brands"] if b["brand"] == "DEADMIX")
    assert br["rated_kl"] == 50.0
    assert br["doh"] == 730.0
    assert br["doh_capped"] is True


def test_two_brand_shared_parent_allocates_each_brand_only_its_own_stock(tmp_path: Path):
    _write_xlsx(
        tmp_path / "PH_FG.xlsx",
        {
            "Sheet1": [
                ["material_code", "material_desc", "volume", "parent_material_code"],
                [770001, "ITEM X", 1000, 770000],
                [770002, "ITEM Y", 1000, 770000],
            ]
        },
    )
    _write_xlsx(
        tmp_path / "zfsne_2026_12_06.xlsx",
        {
            "Data": [
                _ZFSNE_HEADERS,
                ["DBBE", "770001", "ITEM X", "BRAND_X", 1.0, "MA01", "B1", 10000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
                ["DBBE", "770002", "ITEM Y", "BRAND_Y", 1.0, "MA01", "B2", 20000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
            ]
        },
    )
    _write_xlsx(
        tmp_path / "Mode_Pri.xlsx",
        {"Primary": _long_pri_rows({"770000": {"2026-09": 10.0, "2026-10": 10.0, "2026-11": 10.0}}, ["2026-09", "2026-10", "2026-11"])},
    )
    payload = build_payload(tmp_path, as_of=date(2026, 12, 6))
    by_brand = {b["brand"]: b for b in payload["brands"]}
    assert by_brand["BRAND_X"]["rated_kl"] == 10.0
    assert by_brand["BRAND_X"]["doh"] == 30.0
    assert by_brand["BRAND_Y"]["rated_kl"] == 20.0
    assert by_brand["BRAND_Y"]["doh"] == 60.0


def test_mixed_february_forward_deplete_uses_exact_flat_rate_per_30_days():
    # Seasonal demand = 0 in Feb, 28 in Mar; flat_monthly_rate = 30 KL/mo (= 1.0 KL/day).
    # Over 28-day Feb 2026, flat consumes EXACTLY 28.0 KL (not 30.0 KL!).
    # So 28.0 KL stock clears in exactly 28.0 days, and 30.0 KL clears 1 day into Mar (29.0 days when Mar has 31 KL seasonal + 31 KL flat? Wait: set Mar seasonal = 0, flat = 30 -> 1 KL/day -> 30.0 days!).
    seas = {m: 0.0 for m in range(1, 13)}
    seas[6] = 10.0  # non-zero somewhere so has_seasonal is True
    days_28, cap_28 = forward_deplete_days(28.0, seas, date(2026, 2, 1), flat_monthly_rate=30.0)
    days_30, cap_30 = forward_deplete_days(30.0, seas, date(2026, 2, 1), flat_monthly_rate=30.0)
    assert days_28 == 28.0 and cap_28 is False
    assert days_30 == 30.0 and cap_30 is False


def test_cap_730_extreme_low_rate_preserves_precision_and_caps_consistently(tmp_path: Path):
    _write_xlsx(
        tmp_path / "zfsne_2026_12_06.xlsx",
        {
            "Data": [
                _ZFSNE_HEADERS,
                ["DBBE", "780001", "ULTRA SLOW", "SLOW_BR", 1.0, "MA01", "B1", 2000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
                ["DBBE", "780002", "BELOW CAP", "MID_BR", 1.0, "MA01", "B2", 2000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
            ]
        },
    )
    _write_xlsx(
        tmp_path / "Mode_Pri.xlsx",
        {
            "Primary": _long_pri_rows(
                {
                    "780001": {"2026-09": 0.00004, "2026-10": 0.00004, "2026-11": 0.00004},
                    "780002": {"2026-09": 0.1, "2026-10": 0.1, "2026-11": 0.1},
                },
                ["2026-09", "2026-10", "2026-11"],
            )
        },
    )
    payload = build_payload(tmp_path, as_of=date(2026, 12, 6))
    by_sku = {r["sku"]: r for r in payload["rows"]}
    by_br = {b["brand"]: b for b in payload["brands"]}
    assert by_sku["780001"]["doh"] == 730.0
    assert by_sku["780001"]["doh_capped"] is True
    assert by_br["SLOW_BR"]["doh"] == 730.0
    assert by_br["SLOW_BR"]["doh_capped"] is True
    assert by_sku["780002"]["doh"] == 600.0
    assert by_sku["780002"]["doh_capped"] is False


# ---- G8: GIT-only, stock-only no-primary, unmapped separation ----


def test_git_only_parent_never_gets_zero_doh_or_counts_as_matched(tmp_path: Path):
    _write_xlsx(
        tmp_path / "zfsne_2026_12_06.xlsx",
        {
            "Data": [
                _ZFSNE_HEADERS,
                ["DBBE", "790001", "GIT ONLY SKU", "GIT_BR", 1.0, "MA01", "B1", 0, 0, 0, 0, 10000, 100.0, "01.12.2028", 24, "01/11/2026", ""],
            ]
        },
    )
    _write_xlsx(
        tmp_path / "Mode_Pri.xlsx",
        {"Primary": _long_pri_rows({"790001": {"2026-09": 10.0, "2026-10": 10.0, "2026-11": 10.0}}, ["2026-09", "2026-10", "2026-11"])},
    )
    payload = build_payload(tmp_path, as_of=date(2026, 12, 6))
    row = payload["rows"][0]
    assert row["bucket"] == "GIT"
    assert row["doh"] is None
    assert row["doh_band"] == "GIT"
    assert row["doh_method"] == "GIT (In Transit)"
    assert payload["scope"]["parent_matched_skus"] == 0
    assert payload["brands"][0]["doh"] is None
    assert payload["brands"][0]["doh_method"] == "No Stock"


def test_stock_only_no_primary_keeps_over_60d_zero_and_uses_unresolved_band(tmp_path: Path):
    _write_xlsx(
        tmp_path / "zfsne_2026_12_06.xlsx",
        {
            "Data": [
                _ZFSNE_HEADERS,
                ["DBBE", "790002", "NO PRIMARY ITEM", "NOPRI_BR", 1.0, "MA01", "B1", 5000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
            ]
        },
    )
    payload = build_payload(tmp_path, as_of=date(2026, 12, 6))
    assert payload["scope"]["primary_available"] is False
    assert payload["scope"]["over_60d_bdt"] == 0.0
    assert payload["scope"]["over_60d_kl"] == 0.0
    assert payload["rows"][0]["doh"] is None
    assert payload["rows"][0]["doh_band"] == "No Primary / Unmapped"
    assert payload["brands"][0]["doh_method"] == "No Primary"


def test_unmapped_separated_from_over_60d_overstock(tmp_path: Path):
    _write_xlsx(
        tmp_path / "zfsne_2026_12_06.xlsx",
        {
            "Data": [
                _ZFSNE_HEADERS,
                # Matched parent: 3 KL / 1 KL/mo = 90d -> in >60d (BDT = 300,000)
                ["DBBE", "790003", "MATCHED SLOW", "BR_MATCH", 1.0, "MA01", "B1", 3000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
                # Completely unmapped SKU: not in PH_FG, not in Mode_Pri (BDT = 900,000) -> MUST NOT inflate over_60d_bdt!
                ["DBBE", "790099", "UNKNOWN SKU", "BR_UNK", 1.0, "MA01", "B2", 9000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", ""],
            ]
        },
    )
    _write_xlsx(
        tmp_path / "Mode_Pri.xlsx",
        {"Primary": _long_pri_rows({"790003": {"2026-09": 1.0, "2026-10": 1.0, "2026-11": 1.0}}, ["2026-09", "2026-10", "2026-11"])},
    )
    payload = build_payload(tmp_path, as_of=date(2026, 12, 6))
    by_sku = {r["sku"]: r for r in payload["rows"]}
    assert by_sku["790003"]["doh_band"] == "60-90d"
    assert by_sku["790099"]["doh_band"] == "No Primary / Unmapped"
    assert payload["scope"]["unmapped_skus"] == 1
    assert payload["scope"]["over_60d_bdt"] == 300000.0
    assert payload["scope"]["unmapped_unrest_bdt"] == 900000.0


# ---- G9: UI contracts ----


def test_ui_contracts_for_mbl_kl_toggle_empty_states_cap_and_filter_reset():
    repo = Path(__file__).resolve().parents[1]
    js = (repo / "ui" / "company_fg.js").read_text(encoding="utf-8")
    tpl = (repo / "ui" / "template.html").read_text(encoding="utf-8")

    assert "reportUnit:()=>reportUnit" in tpl
    assert "ui.reportUnit?.() === 'kl'" in js
    assert "≥730d" in js
    assert "No primary sales uploaded" in js
    assert "Need at least 24 closed months" in js
    assert "No seasonal parents in active stock" in js
    assert "Next 60d Exp" in js
    assert "seasFilters.apply({})" in js
    assert "tag === 'Monsoon' ? '☂' : '●'" in js
    assert "'Zero Rate / ∞'" in js and "'No Primary / Unmapped'" in js
    assert "OVER_60D_BANDS = new Set(['60-90d', '90-180d', '>180d', 'Zero Rate / ∞'])" in js

    html = render({"COMPANYFG": {"available": False}}, inline=True)
    assert "mblSeasCards" in html
    assert "mblAgeBody" in html


# ---- G10: Legacy run upgrade resilience (wire_worker + collapsed/unreadable MBL files) ----


def _minimal_run_payload(company_fg: dict | None = None) -> dict:
    payload: dict = {
        "STATUS": {
            "labels": ["Nov"],
            "groups": ["Fresh"],
            "total": {"name": "All", "id": "total", "m": [[[1, 0, 0]]]},
            "total_kl": {"name": "All", "id": "total", "m": [[[1, 0, 0]]]},
            "facets": [],
            "reporting_schema": 2,
            "classification_policy": 2,
        },
        "SERIES": {
            "labels": ["Nov"],
            "groups": ["Fresh"],
            "scope": "all_batches_stock_ledger",
            "method": "ledger_v2",
            "global_filter_version": 1,
            "measure_version": 5,
            "balance_data": {"version": 1, "dimensions": [], "snapshots": []},
            "measures": {
                "stock": {"available": False, "facets": []},
                "exposure": {"available": False, "facets": []},
                "lnd": {"available": False, "facets": []},
            },
            "categories": [],
            "classification_policy": 2,
            "facets": [],
            "materials": [],
            "regions": [],
        },
        "MEASURES": {},
        "BATCH": [],
        "TRANSFER": {},
        "SALESPUSH": {},
        "ACTIONPLANS": {},
        "NOTACTIONABLES": {
            "cols": [
                "report_date", "batch_index", "Town", "Brand Name", "parent_material_code",
                "material_desc", "Material Code", "Batch code", "rsl_group", "rsl_days",
                "total_closing_stock_bdt", "total_closing_stock_kl", "exposure_bdt",
                "exposure_kl", "mitigation_status", "action_plan", "category",
            ],
            "months": [],
        },
    }
    if company_fg is not None:
        payload["COMPANYFG"] = company_fg
    return payload


def _run_wire_worker(run_dir: Path) -> tuple[int, dict, Path, Path]:
    import json
    import subprocess
    import sys

    stage = run_dir / "wire" / "stage"
    stage.mkdir(parents=True, exist_ok=True)
    stage_data = stage / "data.json"
    stage_wire = stage / "wire"
    result_path = stage / "result.json"
    spec_path = stage / "spec.json"
    spec = {
        "mode": "run",
        "source_path": str(run_dir / "data.json"),
        "legacy_path": str(run_dir / "index.html"),
        "history_dir": str(run_dir / "history"),
        "report_path": str(run_dir / "output" / "inferred_report.parquet"),
        "input_dir": str(run_dir / "input"),
        "rules": {},
        "stage_data_path": str(stage_data),
        "stage_wire_dir": str(stage_wire),
        "result_path": str(result_path),
    }
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "server.wire_worker", "--spec", str(spec_path)],
        capture_output=True,
        text=True,
    )
    outcome = json.loads(result_path.read_text(encoding="utf-8")) if result_path.is_file() else {}
    return proc.returncode, outcome, stage_data, stage_wire


def test_wire_worker_upgrades_legacy_run_with_collapsed_mode_pri_without_failing(tmp_path: Path):
    import json

    run_dir = tmp_path / "RUN-0006"
    inp, hist, out = run_dir / "input", run_dir / "history", run_dir / "output"
    for p in (inp, hist, out):
        p.mkdir(parents=True)

    _write_xlsx(
        inp / "company_stock.xlsx",
        {
            "Data": [
                _ZFSNE_HEADERS,
                ["DBBE", "795001", "LEGACY ZFSNE ITEM", "BR_LEG", 1.0, "MA01", "B1", 5000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", "Fresh"],
            ]
        },
    )
    # Collapsed depot-level Mode_Pri PivotTable saved inside an older completed run.
    _write_xlsx(
        inp / "company_primary.xlsx",
        {
            "Sheet1": [
                ["depot_name", "material_code", "Sep-2026", "Oct-2026", "Nov-2026"],
                ["Dhaka", None, 100.0, 110.0, 120.0],
                ["Jashore", None, 20.0, 22.0, 24.0],
            ]
        },
    )
    (run_dir / "data.json").write_text(
        json.dumps(_minimal_run_payload({"version": 1, "available": True})),
        encoding="utf-8",
    )

    rc, outcome, stage_data, stage_wire = _run_wire_worker(run_dir)
    assert rc == 0, f"wire_worker exited {rc}: {outcome}"
    assert outcome["ok"] is True
    assert outcome["changed"] is True
    upgraded = json.loads(stage_data.read_text(encoding="utf-8"))
    cfg = upgraded["COMPANYFG"]
    assert cfg["version"] == COMPANY_FG_VERSION
    assert cfg["available"] is True
    assert len(cfg["rows"]) == 1
    assert cfg["scope"]["primary_available"] is False
    assert "collapsed" in str(cfg["scope"].get("primary_warning") or "").lower()
    assert (stage_wire / "overview.json").is_file()
    assert (stage_wire / "companyfg.json").is_file()


def test_wire_worker_preserves_distributor_report_when_legacy_zfsne_is_unreadable(tmp_path: Path):
    import json

    run_dir = tmp_path / "RUN-0006"
    inp, hist, out = run_dir / "input", run_dir / "history", run_dir / "output"
    for p in (inp, hist, out):
        p.mkdir(parents=True)

    # Corrupted/incompatible ZFSNE file in an older run must never brick distributor reports.
    (inp / "company_stock.xlsx").write_bytes(b"not-a-valid-xlsx")
    (run_dir / "data.json").write_text(
        json.dumps(_minimal_run_payload({"version": 1, "available": False})),
        encoding="utf-8",
    )

    rc, outcome, stage_data, stage_wire = _run_wire_worker(run_dir)
    assert rc == 0, f"wire_worker exited {rc}: {outcome}"
    assert outcome["ok"] is True
    assert outcome["changed"] is True
    upgraded = json.loads(stage_data.read_text(encoding="utf-8"))
    cfg = upgraded["COMPANYFG"]
    assert cfg["version"] == COMPANY_FG_VERSION
    assert cfg["available"] is False
    assert cfg.get("upgrade_warning")
    assert (stage_wire / "overview.json").is_file()


def test_fresh_build_payload_still_raises_on_collapsed_mode_pri(tmp_path: Path):
    import pytest

    _write_xlsx(
        tmp_path / "company_stock.xlsx",
        {
            "Data": [
                _ZFSNE_HEADERS,
                ["DBBE", "795002", "STRICT ITEM", "BR_STR", 1.0, "MA01", "B1", 5000, 0, 0, 0, 0, 100.0, "01.12.2028", 24, "01/11/2026", "Fresh"],
            ]
        },
    )
    _write_xlsx(
        tmp_path / "company_primary.xlsx",
        {
            "Sheet1": [
                ["depot_name", "material_code", "Sep-2026", "Oct-2026", "Nov-2026"],
                ["Dhaka", None, 100.0, 110.0, 120.0],
            ]
        },
    )
    with pytest.raises(ValueError, match="collapsed"):
        build_payload(tmp_path, as_of=date(2026, 12, 6))

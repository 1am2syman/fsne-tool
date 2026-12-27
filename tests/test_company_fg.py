"""Behavioral tests for MBL Company Depot FG (ZFSNE + Mode_Pri) integration."""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import openpyxl

from server.runs import OPTIONAL_SLOTS, SLOTS, Store
from src.company_fg import (
    classify_elapsed_fsne,
    compute_seasonal_profile,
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
    months = [
        "2025-02", "2025-03", "2025-04", "2025-05", "2025-06", "2025-07",
        "2025-08", "2025-09", "2025-10", "2025-11", "2025-12",
        "2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06",
        "2026-08", "2026-09", "2026-10", "2026-11",
    ]
    # True seasonal honey: strong Sep-Nov in BOTH 2025 and 2026, near-zero off-season.
    honey_kl = {m: 0.02 for m in months}
    honey_kl.update({"2025-09": 1.9, "2025-10": 2.3, "2025-11": 0.8, "2026-09": 2.7, "2026-10": 1.8, "2026-11": 1.0})
    prof_honey = compute_seasonal_profile(honey_kl, months, unrest_kl=11.0, as_of=date(2026, 12, 6), scale_factor=1.0 / 0.1512)
    assert prof_honey["is_seasonal"] is True
    assert prof_honey["method"] == "Fwd Seasonal"
    assert prof_honey["trailing3_doh"] < 40.0
    assert prof_honey["forward_doh"] > 250.0

    # New OVD code launched in Sep 2026 (zero in 2025): MUST NOT be misclassified as seasonal!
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

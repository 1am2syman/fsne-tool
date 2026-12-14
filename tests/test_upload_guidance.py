"""Upload validation guidance, HTTP error payloads, and off-lock Step 3 staging."""

from __future__ import annotations

import csv
import http.client
import io
import json
import threading
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import polars as pl
import pytest
from openpyxl import Workbook

from server.app import make_server
from server.errors import RunError
from server.runs import Store
from server.upload_validation import (
    pipeline_failure,
    validate_sales_month,
    validate_upload,
)
from src.soh_db import COLUMNS as SHELFLIFE_COLUMNS
from ui.samples import files as sample_files


def _guidance(exc: pytest.ExceptionInfo[RunError]) -> dict[str, Any]:
    guidance = exc.value.guidance
    assert guidance is not None
    return guidance


@pytest.fixture
def owned_store():
    stores: list[Store] = []

    def create(runs_dir: Path, history_dir: Path, *, start_worker: bool = False) -> Store:
        store = Store(runs_dir, history_dir, start_worker=start_worker)
        stores.append(store)
        return store

    yield create
    for store in reversed(stores):
        store.close()


def _xlsx_bytes(rows: list[list[object]], *, sheet_name: str = "Sheet1") -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = sheet_name
    for row in rows:
        sheet.append(row)
    buf = io.BytesIO()
    book.save(buf)
    book.close()
    return buf.getvalue()


def _shelflife_csv(rows: list[dict[str, object]]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=SHELFLIFE_COLUMNS)
    writer.writeheader()
    for overrides in rows:
        base: dict[str, object] = dict.fromkeys(SHELFLIFE_COLUMNS, 0)
        base.update({
            "Distributor code": 101,
            "Distributor Name": "Example distributor",
            "Brand Name": "Example brand",
            "Material Code": 1001,
            "Child Sku": "Example 100 ml",
            "Pack Size": 100,
            "Batch code": "B001",
            "Primary First Date": "2026-06-01",
            "Primary Latest Date": "2026-08-01",
            "Expiry Date": "2027-08-30",
            "Closing Stock": 1.0,
            "Primary Sales": 0.2,
            "Secondary Sales": 0.1,
            "Expiry Slab": "> 10M",
            "Town": "Dhaka",
            "KL per unit": 0.0001,
            "NOS": 10000,
            "CS": 10,
            "Shelf Life (DAYS)": 730,
            "Shelf Life (Months)": 24,
            "DB Landing value": 500000.0,
        })
        base.update(overrides)
        writer.writerow(base)
    return stream.getvalue().encode("utf-8")


def test_secondary_blank_town_reports_exact_excel_rows_and_http_guidance(tmp_path, owned_store):
    """PivotTable-style secondary file with blank towns at rows 7-9 returns actionable guidance over HTTP."""
    payload = _xlsx_bytes([
        ["region_name", "(Multiple Items)", None, None, None, None],
        ["fy", "(Multiple Items)", None, None, None, None],
        ["fy_month_number", "All", None, None, None, None],
        ["Bill_type", "Regular", None, None, None, None],
        [None, None, None, None, None, None],
        ["area_name (city)", "parent_material_code", "material_code", "BATCH_NBR", "Month-Year", "sec_vol_kl_mth (billwise)"],
        [None, 702082, 732001, "BA0126", "Oct-2026", 0.5],
        ["   ", 702082, 732001, "BA0226", "Oct-2026", 0.25],
        [None, 706059, 730614, "BA0326", "Oct-2026", 0.75],
        ["Adamjee", 702082, 732001, "BA0126", "Oct-2026", 2.0],
    ])
    store = owned_store(tmp_path / "runs", tmp_path / "history")
    run = store.create("Nov close")
    server = make_server(store, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    try:
        conn.request(
            "PUT",
            f"/api/runs/{run['id']}/files/secondary",
            body=payload,
            headers={"X-Filename": "Mode_Sec_Month%20on%20Month.xlsx", "Content-Length": str(len(payload))},
        )
        res = conn.getresponse()
        body = json.loads(res.read())
        assert res.status == 400
        assert "area_name (city)" in body["error"]
        assert "rows 7–9" in body["error"]
        g = body["guidance"]
        assert g["slot"] == "secondary"
        assert g["code"] == "blank_town"
        assert g["short"] == "3 blank towns"
        assert g["location"]["sheet"] == "Sheet1"
        assert g["location"]["column"] == "area_name (city)"
        assert g["location"]["rows"] == "rows 7–9"
        assert g["location"]["count"] == 3
        assert "1.50 KL" in g["location"]["detail"]
        assert "2 materials" in g["location"]["detail"]
        assert len(g["steps"]) == 3
        assert "secondary" not in store.get(run["id"])["files"]
    finally:
        conn.close()
        server.shutdown()
        server.server_close()
        thread.join()


def test_secondary_missing_sheet_missing_columns_and_bad_dates_give_specific_guidance(tmp_path):
    # Missing Sheet1
    d1 = tmp_path / "no_sheet1"
    d1.mkdir()
    (d1 / "Mode_Sec_Month on Month.xlsx").write_bytes(_xlsx_bytes([["a"]], sheet_name="SalesExport"))
    with pytest.raises(RunError) as exc1:
        validate_upload("secondary", d1)
    g1 = _guidance(exc1)
    assert g1["code"] == "missing_sheet"
    assert "SalesExport" in g1["summary"]

    # Missing required columns
    d2 = tmp_path / "missing_cols"
    d2.mkdir()
    (d2 / "Mode_Sec_Month on Month.xlsx").write_bytes(_xlsx_bytes([
        ["area_name (city)", "parent_material_code", "material_code"],
        ["Dhaka", 1000, 1001],
    ]))
    with pytest.raises(RunError) as exc2:
        validate_upload("secondary", d2)
    g2 = _guidance(exc2)
    assert g2["code"] == "missing_columns"
    assert "Month-Year" in g2["location"]["column"]

    # Unreadable Month-Year (e.g. PivotTable Grand Total row)
    d3 = tmp_path / "bad_date"
    d3.mkdir()
    (d3 / "Mode_Sec_Month on Month.xlsx").write_bytes(_xlsx_bytes([
        ["area_name (city)", "parent_material_code", "material_code", "BATCH_NBR", "Month-Year", "sec_vol_kl_mth (billwise)"],
        ["Dhaka", 1000, 1001, "B1", "Oct-2026", 1.2],
        ["Dhaka", 1000, 1001, "B2", "Grand Total", 1.2],
    ]))
    with pytest.raises(RunError) as exc3:
        validate_upload("secondary", d3)
    g3 = _guidance(exc3)
    assert g3["code"] == "invalid_month"
    assert g3["location"]["rows"] == "row 3"
    assert "Grand Total" in g3["location"]["detail"]


def test_shelflife_validation_catches_blank_town_nonpositive_stock_bad_expiry_and_allows_blank_value(tmp_path):
    # Blank DB Landing value IS allowed (tracked as unvalued batch)
    d_ok = tmp_path / "sl_ok"
    d_ok.mkdir()
    (d_ok / "Product Shelflife Report.csv").write_bytes(_shelflife_csv([{"DB Landing value": ""}]))
    assert validate_upload("shelflife", d_ok) is None

    # Blank Town on row 2
    d_town = tmp_path / "sl_town"
    d_town.mkdir()
    (d_town / "Product Shelflife Report.csv").write_bytes(_shelflife_csv([{"Town": ""}]))
    with pytest.raises(RunError) as exc_t:
        validate_upload("shelflife", d_town)
    gt = _guidance(exc_t)
    assert gt["code"] == "blank_town"
    assert gt["location"]["rows"] == "row 2"

    # Non-positive Closing Stock ("0.0") on row 3
    d_cs = tmp_path / "sl_cs"
    d_cs.mkdir()
    (d_cs / "Product Shelflife Report.csv").write_bytes(_shelflife_csv([{}, {"Closing Stock": "0.0"}]))
    with pytest.raises(RunError) as exc_cs:
        validate_upload("shelflife", d_cs)
    gcs = _guidance(exc_cs)
    assert gcs["code"] == "invalid_closing_stock"
    assert gcs["location"]["rows"] == "row 3"

    # Invalid Expiry Date on row 2
    d_exp = tmp_path / "sl_exp"
    d_exp.mkdir()
    (d_exp / "Product Shelflife Report.csv").write_bytes(_shelflife_csv([{"Expiry Date": "not-a-date"}]))
    with pytest.raises(RunError) as exc_exp:
        validate_upload("shelflife", d_exp)
    gexp = _guidance(exc_exp)
    assert gexp["code"] == "invalid_expiry_date"
    assert "not-a-date" in gexp["location"]["detail"]

    # Non-numeric DB Landing value (#N/A)
    d_val = tmp_path / "sl_val"
    d_val.mkdir()
    (d_val / "Product Shelflife Report.csv").write_bytes(_shelflife_csv([{"DB Landing value": "#N/A"}]))
    with pytest.raises(RunError) as exc_val:
        validate_upload("shelflife", d_val)
    gval = _guidance(exc_val)
    assert gval["code"] == "invalid_db_landing_value"
    assert "#N/A" in gval["location"]["detail"]


def test_harmless_blanks_are_accepted_without_nagging_user(tmp_path):
    """Blank fields that the pipeline handles safely must not block upload."""
    # Secondary sales: blank BATCH_NBR, parent_material_code, sec_vol_kl_mth do not break the run.
    d_sec = tmp_path / "sec_harmless"
    d_sec.mkdir()
    (d_sec / "Mode_Sec_Month on Month.xlsx").write_bytes(_xlsx_bytes([
        ["area_name (city)", "parent_material_code", "material_code", "BATCH_NBR", "Month-Year", "sec_vol_kl_mth (billwise)"],
        ["Dhaka", None, 1001, None, "Oct-2026", None],
        ["Dhaka", 1000, 1001, "B1", "Oct-2026", 1.5],
    ]))
    assert validate_upload("secondary", d_sec) == "2026-11-30"

    # Hierarchy: blank material_code / parent_material_code / volume are handled by ph.py.
    d_ph = tmp_path / "ph_harmless"
    d_ph.mkdir()
    (d_ph / "PH_FG.xlsx").write_bytes(_xlsx_bytes([
        ["material_code", "material_desc", "volume", "parent_material_code"],
        [1001, "Oil", None, None],
        [None, "Trailing note", None, None],
    ]))
    assert validate_upload("hierarchy", d_ph) is None


def test_hierarchy_validation_catches_missing_columns_and_non_numeric_codes(tmp_path):
    d1 = tmp_path / "ph_cols"
    d1.mkdir()
    (d1 / "PH_FG.xlsx").write_bytes(_xlsx_bytes([["material_code", "material_desc"], [1001, "Oil"]]))
    with pytest.raises(RunError) as exc1:
        validate_upload("hierarchy", d1)
    g1 = _guidance(exc1)
    assert g1["audience"] == "user"
    assert g1["code"] == "missing_columns"
    assert "parent_material_code" in g1["location"]["column"]

    d2 = tmp_path / "ph_bad"
    d2.mkdir()
    (d2 / "PH_FG.xlsx").write_bytes(_xlsx_bytes([
        ["material_code", "material_desc", "volume", "parent_material_code"],
        [1001, "Oil", 100, 1000],
        ["TOTAL", "Bad code", 100, 1000],
    ]))
    with pytest.raises(RunError) as exc2:
        validate_upload("hierarchy", d2)
    g2 = _guidance(exc2)
    assert g2["audience"] == "user"
    assert g2["code"] == "invalid_material_code"
    assert g2["location"]["rows"] == "row 3"


def test_shelflife_catches_invalid_numeric_columns_and_conflicting_duplicate_batches(tmp_path):
    # Non-numeric NOS (fails soh_db strict int parse)
    d_nos = tmp_path / "sl_nos"
    d_nos.mkdir()
    (d_nos / "Product Shelflife Report.csv").write_bytes(_shelflife_csv([{"NOS": "bad"}]))
    with pytest.raises(RunError) as exc_nos:
        validate_upload("shelflife", d_nos)
    gnos = _guidance(exc_nos)
    assert gnos["audience"] == "user"
    assert gnos["location"]["column"] == "NOS"
    assert gnos["location"]["rows"] == "row 2"

    # Duplicate Town/Material/Batch with DIFFERENT Expiry Date (fails Step 5 uniqueness)
    d_dup = tmp_path / "sl_dup"
    d_dup.mkdir()
    (d_dup / "Product Shelflife Report.csv").write_bytes(_shelflife_csv([
        {"Town": "Dhaka", "Material Code": 1001, "Batch code": "B1", "Expiry Date": "2027-08-30"},
        {"Town": "Dhaka", "Material Code": 1001, "Batch code": "B1", "Expiry Date": "2027-09-30"},
    ]))
    with pytest.raises(RunError) as exc_dup:
        validate_upload("shelflife", d_dup)
    gdup = _guidance(exc_dup)
    assert gdup["audience"] == "user"
    assert gdup["code"] == "conflicting_batch_identity"
    assert "Expiry Date" in gdup["location"]["column"]

    # Same Town/Material/Batch with IDENTICAL Expiry Date & Brand (valid multi-distributor rows)
    d_same = tmp_path / "sl_same"
    d_same.mkdir()
    (d_same / "Product Shelflife Report.csv").write_bytes(_shelflife_csv([
        {"Distributor code": 101, "Town": "Dhaka", "Material Code": 1001, "Batch code": "B1"},
        {"Distributor code": 102, "Town": "Dhaka", "Material Code": 1001, "Batch code": "B1"},
    ]))
    assert validate_upload("shelflife", d_same) is None


def test_user_vs_developer_classification_in_pipeline_and_http(tmp_path, owned_store):
    # User-actionable pipeline errors -> audience == "user"
    for detail, expected_code in [
        ("ValueError: A town-parent rate cannot belong to multiple brands", "multiple_brands_per_parent"),
        ("ValueError: Conflicting saved reports for 2026-10-31; keep one complete snapshot", "conflicting_history_snapshots"),
        ("PermissionError: [WinError 32] The process cannot access the file", "file_locked"),
        ("OSError: [Errno 28] No space left on device", "disk_full"),
        ("TimeoutError: Pipeline step timed out", "timeout"),
    ]:
        _, g = pipeline_failure(detail, "Step 5 of 5: building the dashboard")
        assert g["audience"] == "user", detail
        assert g["code"] == expected_code

    # Unrecognized internal crash -> audience == "developer" with technical reference
    msg, dev_g = pipeline_failure("ZeroDivisionError: division by zero", "Step 5 of 5: building the dashboard")
    assert "developer" in msg.lower()
    assert "technical details" in msg.lower()
    assert dev_g["audience"] == "developer"
    assert dev_g["technical"]["error"] == "ZeroDivisionError: division by zero"
    assert dev_g["technical"]["step"] == "Step 5 of 5: building the dashboard"

    # HTTP 500 unexpected error -> developer reference; HTTP 500 PermissionError -> user action
    store = owned_store(tmp_path / "runs", tmp_path / "history")
    server = make_server(store, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        with patch.object(store, "list", side_effect=RuntimeError("unexpected boom")):
            conn.request("GET", "/api/runs")
            res = conn.getresponse()
            body = json.loads(res.read())
            assert res.status == 500
            assert body["guidance"]["audience"] == "developer"
            assert "RuntimeError: unexpected boom" in body["guidance"]["technical"]["error"]
            assert body["guidance"]["technical"]["request_id"]

        conn.close()
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        with patch.object(store, "list", side_effect=PermissionError(13, "Access is denied", "snapshot.xlsx")):
            conn.request("GET", "/api/runs")
            res = conn.getresponse()
            body = json.loads(res.read())
            assert res.status == 500
            assert body["guidance"]["audience"] == "user"
            assert body["guidance"]["code"] == "file_locked"
    finally:
        conn.close()
        server.shutdown()
        server.server_close()
        thread.join()


def test_sales_month_mismatch_guidance_suggests_both_fixes(tmp_path):
    with (
        patch("src.secondary.load", return_value=pl.DataFrame({"Month-Year": ["2026-09-01", "2026-10-01"]})),
        pytest.raises(RunError) as exc,
    ):
        validate_sales_month(tmp_path, "2026-10-31", slot="config")
    g = _guidance(exc)
    assert g["slot"] == "config"
    assert g["code"] == "sales_month_mismatch"
    assert any("Nov 2026" in step for step in g["steps"])
    assert any("Sep 2026" in step for step in g["steps"])


def test_pipeline_failure_and_worker_persist_structured_guidance(tmp_path, owned_store):
    msg, guidance = pipeline_failure(
        "TypeError: '<' not supported between instances of 'NoneType' and 'str'",
        "Step 5 of 5: building the dashboard",
    )
    assert "blank town" in msg.lower()
    assert guidance["code"] == "blank_town"
    assert guidance["steps"]

    store = owned_store(tmp_path / "runs", tmp_path / "history", start_worker=False)
    run = store.create("Failed guidance")
    store.update(run["id"], status="queued", step="Step 5 of 5: building the dashboard")
    store.jobs.put(run["id"])
    store.jobs.put(None)
    with patch.object(store, "_execute", side_effect=RunError(msg, guidance=guidance)):
        store._worker()
    failed = store.get(run["id"])
    assert failed["status"] == "bad"
    assert failed["error"] == msg
    assert failed["error_guidance"] == guidance


def test_step_3_snapshot_does_not_hold_store_lock_for_readers(tmp_path, owned_store):
    """GET /api/runs (store.list) must stay responsive while Step 3 snapshot runs."""
    store = owned_store(tmp_path / "runs", tmp_path / "history", start_worker=False)
    run = store.create("Responsive Step 3")
    for slot, (name, payload, _) in sample_files().items():
        if slot != "config":
            store.save_file(run["id"], slot, name, io.BytesIO(payload), len(payload))
    (store.path(run["id"]) / "history-source").mkdir(exist_ok=True)
    store.update(run["id"], status="running", report_date="2026-09-30")

    entered = threading.Event()
    release = threading.Event()

    def slow_snapshot(report_parquet, report_date, hist_dir, xlsx_out, history_paths, *, label_counts=None, carry_labels=True):
        entered.set()
        assert release.wait(timeout=5)
        hist_dir.mkdir(parents=True, exist_ok=True)
        (hist_dir / "snapshot.xlsx").write_bytes(b"xlsx")
        xlsx_out.write_bytes(b"plan")
        if label_counts is not None:
            label_counts["mitigation_calculated_batches"] = 2
        return 2

    def fake_sh(run_id, *cmd):
        if "starting_date" in cmd:
            return
        if "report" in cmd:
            (store.path(run_id) / "output/inferred_report.parquet").write_bytes(b"p")

    err: list[BaseException] = []

    def runner():
        try:
            with patch.object(store, "_sh", side_effect=fake_sh), \
                 patch("server.runs.read_report_date", return_value="2026-09-30"), \
                 patch("server.runs.snapshot", side_effect=slow_snapshot), \
                 patch("server.runs.run_summary", return_value={"batches": 2}):
                store._execute(run["id"])
        except BaseException as exc:  # noqa: BLE001
            err.append(exc)

    worker = threading.Thread(target=runner, daemon=True)
    worker.start()
    assert entered.wait(timeout=5), "snapshot did not start"
    try:
        t0 = time.monotonic()
        listed = store.list(include_classification=False)
        elapsed = time.monotonic() - t0
        assert any(item["id"] == run["id"] for item in listed)
        assert elapsed < 0.5, f"store.list blocked while Step 3 snapshot ran ({elapsed:.2f}s)"
    finally:
        release.set()
        worker.join(timeout=5)

    assert not err, f"_execute failed: {err}"
    assert (store.path(run["id"]) / "history/snapshot.xlsx").is_file()
    assert (store.path(run["id"]) / "output/action_plan.xlsx").is_file()

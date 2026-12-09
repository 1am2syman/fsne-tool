import threading
from datetime import date
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import polars as pl

from server.runs import (
    RunError,
    Store,
    pipeline_message,
    snapshot,
    validate_sales_month,
)


def test_snapshot_does_not_synthesize_labels_from_ambiguous_prior_pairs(tmp_path):
    stock = pl.DataFrame({
        "report_date": [date(2026, 8, 30)] * 3,
        "Expiry Date": [date(2027, 1, 1)] * 3,
        "batch_index": ["old-3-4", "old-5-6", "new-1-2"],
    })
    previous = pl.DataFrame({
        "report_date": [date(2026, 7, 30)] * 2,
        "batch_index": ["old-1-2", "old-7-8"],
        "mitigation_status_category": [None, "Actionable"],
        "action_plan_remarks": ["Sell", None],
    })
    old = tmp_path / "old.xlsx"
    previous.write_excel(old)
    source = tmp_path / "report.parquet"
    stock.with_columns(
        (pl.col(c) - date(1899, 12, 30)).dt.total_days().alias(c)
        for c in ("report_date", "Expiry Date")
    ).write_parquet(source)
    counts = {}
    snapshot(source, "2026-08-30", tmp_path / "history", tmp_path / "report.xlsx", [old], label_counts=counts)
    result = pl.read_excel(tmp_path / "history" / "snapshot.xlsx")
    assert result["mitigation_status"].to_list() == [None, None, None]
    assert result["action_plan"].to_list() == [None, None, None]
    assert result["lm_mitigation_status"].to_list() == [None, None, None]
    assert result["lm_action_plan"].to_list() == [None, None, None]
    assert counts == {
        "mitigation_calculated_batches": 0,
        "mitigation_unclassified_batches": 3,
        "mitigation_carried_batches": 0,
        "mitigation_unlabelled_batches": 3,
    }


def test_invalid_uploads_are_rejected_without_replacing_previous_files(tmp_path):
    store = Store(tmp_path / "runs", tmp_path / "history", start_worker=False)
    run = store.create("test")
    for slot, name in [("hierarchy", "bad.xlsx"),
                       ("secondary", "bad.xlsx"), ("shelflife", "bad.csv")]:
        with TestCase().assertRaisesRegex(RunError, {"hierarchy": "Product hierarchy",
                                         "secondary": "Secondary sales", "shelflife": "Shelf-life"}[slot]):
            store.save_file(run["id"], slot, name, BytesIO(b"wrong data"), 10)
    assert store.get(run["id"])["files"] == {}


def test_sales_month_mismatch_rejects_either_upload_order(tmp_path):
    store = Store(tmp_path / "runs", tmp_path / "history", start_worker=False)
    def validate(slot, _):
        return "2026-08-30" if slot == "config" else None
    with patch("server.runs.validate_upload", side_effect=validate), \
         patch("server.runs.validate_sales_month", side_effect=RunError("month mismatch")):
        for first, second in [("config", "secondary"), ("secondary", "config")]:
            run = store.create("test")
            store.save_file(run["id"], first, "file.xlsx", BytesIO(b"x"), 1)
            with TestCase().assertRaisesRegex(RunError, "month mismatch"):
                store.save_file(run["id"], second, "file.xlsx", BytesIO(b"x"), 1)
            assert second not in store.get(run["id"])["files"]


def test_queued_cancel_and_delete_preserve_run_ids(tmp_path):
    store = Store(tmp_path / "runs", tmp_path / "history", start_worker=False)
    run = store.create("cancel")
    store.update(run["id"], status="queued")
    store.jobs.put(run["id"])
    assert store.cancel(run["id"])["status"] == "cancelled"
    store.delete(run["id"])
    next_run = store.create("next")
    assert next_run["id"] != run["id"]
    store.jobs.put(None)
    store._worker()
    assert store.get(next_run["id"])["status"] == "draft"
    store.update(next_run["id"], status="running")
    operation = SimpleNamespace(cancel_event=threading.Event())
    store._job_operations[next_run["id"]] = operation
    assert store.cancel(next_run["id"])["cancel_requested"]
    assert operation.cancel_event.is_set()
    with TestCase().assertRaisesRegex(RunError, "cancelled"):
        store._check_cancel(next_run["id"])


def test_sales_month_and_pipeline_error_messages(tmp_path):
    with patch("src.secondary.load", return_value=pl.DataFrame({"Month-Year": ["2026-07-01", "2026-08-01"]})):
        validate_sales_month(tmp_path, "2026-09-30")
        with TestCase().assertRaisesRegex(RunError, "2026-08.*2026-10.*2026-09"):
            validate_sales_month(tmp_path, "2026-10-31")
    assert "Secondary sales" in pipeline_message("ValueError: Latest run-rate source month does not match stock snapshot")
    assert "technical details" in pipeline_message("RuntimeError: unexpected")


def test_history_link_falls_back_when_symlinks_are_not_permitted(tmp_path):
    """Windows without symlink privilege raises WinError 1314 (an OSError)."""
    from server.runs import link_history

    target = tmp_path / "2026_07_06.xlsx"
    target.write_bytes(b"history")
    link = tmp_path / "saved-0000.xlsx"
    with patch.object(Path, "symlink_to", side_effect=OSError(1314, "privilege not held")):
        link_history(link, target)
    assert link.read_bytes() == b"history" and not link.is_symlink()
    other = tmp_path / "saved-0001.xlsx"
    with patch.object(Path, "symlink_to", side_effect=OSError), patch("os.link", side_effect=OSError):
        link_history(other, target)
    assert other.read_bytes() == b"history"

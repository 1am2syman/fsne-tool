"""Returned-plan status normalization through real Excel checks and snapshot writes."""

import io
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from unittest.mock import patch

import polars as pl

from desktop.contracts import ChildResult
from server.action_plans import STATUSES, check_plan
from server.runs import RunError, Store
from tests.test_plan_import import returned, seed


class ActionPlanStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fsne-plan-status-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.plan = self.root / "returned.xlsx"
        self.report = self.root / "report.parquet"
        self.report_date = "2026-11-30"

    def write_plan(self, statuses, remarks=None):
        frame = pl.DataFrame({
            "batch_index": [f"batch-{i}" for i in range(len(statuses))],
            "report_date": [date.fromisoformat(self.report_date)] * len(statuses),
            "action_plan": remarks if remarks is not None else ["Keep stock"] * len(statuses),
            "mitigation_status": statuses,
        })
        frame.write_excel(self.plan)
        frame.drop("action_plan", "mitigation_status").with_columns(
            (pl.col("report_date") - date(1899, 12, 30)).dt.total_days(),
            pl.lit(47000).alias("Expiry Date"),
            pl.lit(123.45).alias("total_closing_stock_bdt"),
        ).write_parquet(self.report)
        return frame

    def test_supported_statuses_are_trimmed_before_validation(self):
        whitespace = ("", " ", "\t", "\n", "\r\n", "\u00a0", "\u202f", "\u2003", " \t\u00a0")
        statuses = [padding + status + padding for status in STATUSES for padding in whitespace]
        self.write_plan(statuses)
        entries, counts = check_plan(self.plan, self.report, self.report_date)
        self.assertEqual(counts["unrecognised_statuses"], 0)
        self.assertEqual(counts["unrecognised_values"], [])
        self.assertEqual(counts["blank_statuses"], 0)
        self.assertEqual(entries["mitigation_status"].to_list(), [s for s in STATUSES for _ in whitespace])

    def test_blank_statuses_remain_blank_and_unknown_labels_still_warn(self):
        self.write_plan([None, "", " \t\u00a0\n", " Needs review \u00a0", " Needs review ", "RSL>10M_Goodstock"])
        entries, counts = check_plan(self.plan, self.report, self.report_date)
        self.assertEqual(entries["mitigation_status"].to_list(),
                         [None, None, None, "Needs review", "Needs review", "RSL>10M_Goodstock"])
        self.assertEqual(counts["blank_statuses"], 3)
        self.assertEqual(counts["unrecognised_statuses"], 3)
        self.assertEqual(counts["unrecognised_values"], ["Needs review", "RSL>10M_Goodstock"])

    def test_free_text_remarks_keep_their_spacing(self):
        self.write_plan([" Actionable "] * 3, ["  Sales push  ", " \t\u00a0", None])
        entries, counts = check_plan(self.plan, self.report, self.report_date)
        self.assertEqual(entries["action_plan"].to_list(), ["  Sales push  ", None, None])
        self.assertEqual(counts["blank_remarks"], 2)
        self.assertEqual(entries["batch_index"].to_list(), ["batch-0", "batch-1", "batch-2"])

    def test_acceptance_saves_trimmed_statuses_in_both_snapshot_formats(self):
        store = Store(self.root / "runs", self.root / "shared-history", start_worker=False)
        self.addCleanup(store.close)
        run_id, run = seed(store, (None, None, None), exposure=0.0, volume=0.0)
        content = returned(store, run_id, {
            0: {"mitigation_status": "\u00a0RSL>10M_Good stock \t"},
            1: {"mitigation_status": " Actionable "}, 2: {"mitigation_status": " Needs review "},
        })
        decisions = {"item-0-0-0": {"choice": "use"}, "item-1-0-0": {"choice": "use"},
                     "item-2-0-0": {"choice": "set", "status": "Incorrect Stock", "reason": "Reviewed unknown label"}}
        original_report = (run / "output" / "inferred_report.parquet").read_bytes()
        reading, release_upload = threading.Event(), threading.Event()

        class PausedUpload:
            def read(self, size):
                reading.set()
                if not release_upload.wait(5):
                    raise TimeoutError("test did not release upload")
                return content

        def stale_check():
            with store.operation("check", run_id=run_id):
                return store.cycle.check(run_id, "returned.xlsx", PausedUpload(), len(content))

        with ThreadPoolExecutor(1) as pool:
            pending_check = pool.submit(stale_check)
            try:
                self.assertTrue(reading.wait(5))
                store.update(run_id, label="changed during upload")
            finally:
                release_upload.set()
            with self.assertRaisesRegex(RunError, "changed during upload"):
                pending_check.result(timeout=5)
        self.assertFalse((run / "pending-plan.xlsx").exists())
        checked = store.cycle.check(run_id, "returned.xlsx", io.BytesIO(content), len(content))
        self.assertEqual(checked["unrecognised_statuses"], 1)
        original_snapshot = (run / "history" / "snapshot.xlsx").read_bytes()
        with patch.object(store.child_owner, "run", side_effect=InterruptedError("cancelled")), self.assertRaises(InterruptedError):
            store.cycle.accept(run_id, checked["token"], "test", decisions=decisions)
        self.assertEqual((run / "history" / "snapshot.xlsx").read_bytes(), original_snapshot)
        self.assertTrue((run / "pending-plan.xlsx").exists())
        self.assertFalse((run / "accepted-plan.xlsx").exists())
        with self.assertRaisesRegex(RunError, "expired"):
            store.cycle.accept(run_id, "stale-token", "test")
        # Hold the first replacement after publication has been entered.
        entered, release = threading.Event(), threading.Event()
        original_replace = Path.replace

        def paused_replace(source, target):
            if source.name == "snapshot.parquet.publishing":
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("test did not release publication")
            return original_replace(source, target)

        def accept():
            with store.operation("accept", run_id=run_id):
                return store.cycle.accept(run_id, checked["token"], "test", decisions=decisions)

        with (patch.object(store.child_owner, "run", return_value=ChildResult(0, b"", b"")),
              patch.object(Path, "replace", paused_replace), ThreadPoolExecutor(1) as pool):
            future = pool.submit(accept)
            try:
                self.assertTrue(entered.wait(5))
                store.lifecycle.request_stop(confirm_active=True)
                self.assertFalse(store.lifecycle.wait_drained(0))
            finally:
                release.set()
            meta = future.result(timeout=5)
        self.assertTrue(store.lifecycle.wait_drained(0))
        expected = ["RSL>10M_Good stock", "Actionable", "Incorrect Stock"]
        for name, read in (("snapshot.xlsx", pl.read_excel), ("snapshot.parquet", pl.read_parquet)):
            with self.subTest(snapshot=name):
                self.assertEqual(read(run / "history" / name)["mitigation_status"].to_list(), expected)
        self.assertEqual(meta["plan_upload"]["checks"]["unrecognised_values"], ["Needs review"])
        self.assertEqual(meta["plan_state"], "plan_uploaded")
        self.assertEqual((run / "output" / "inferred_report.parquet").read_bytes(), original_report)
        self.assertEqual(json.loads((run / "meta.json").read_text())["plan_upload"]["checks"]["unrecognised_statuses"], 1)


class CachedOutcomeSchemaTests(unittest.TestCase):
    """Cached pages from before planned/coverage outcomes rebuild from frozen facts."""

    def setUp(self):
        from tests.test_current_action_plans import frozen, previous, snapshot

        temp = tempfile.TemporaryDirectory(prefix="fsne-outcome-schema-")
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "runs", Path(temp.name) / "settled", start_worker=False)
        self.addCleanup(self.store.close)
        self.run_id = self.store.create("October plans")["id"]
        self.store.update(self.run_id, status="ok", report_date="2026-10-31", plan_state="plan_uploaded",
                          plan_upload={"revision": "accepted-october"})
        self.run_path = self.store.path(self.run_id)
        (self.run_path / "history").mkdir()
        (self.run_path / "output").mkdir()
        frozen(snapshot()).write_parquet(self.run_path / "output/inferred_report.parquet")
        for name, frame in (("saved-0000", previous()), ("snapshot", snapshot())):
            frame.write_parquet(self.run_path / f"history/{name}.parquet")
            frame.write_excel(self.run_path / f"history/{name}.xlsx")
        from src.movement import read_raw_reports
        from ui.filter_data import enrich_payload
        from ui.rescue_data import build_pages

        series = {"labels": ["Sep", "Oct"], "year": 2026, "groups": ["3M - 6M", "6M - 10M", "> 10M"], "brands": []}
        current = pl.read_parquet(self.run_path / "output/inferred_report.parquet")
        self.fresh = enrich_payload({"ACTIONPLANS": build_pages(current, read_raw_reports(self.run_path / "history")),
                                     "SERIES": series, "NOTACTIONABLES": {}, "STATUS": {"labels": ["Oct 2026"]}},
                                    read_raw_reports(self.run_path / "history"), current)

    def serve(self, data):
        import http.client

        from server.app import make_server

        (self.run_path / "data.json").write_text(json.dumps(data))
        server = make_server(self.store, port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=20)
        self.addCleanup(conn.close)
        conn.request("GET", "/?run=" + self.run_id)
        response = conn.getresponse()
        html = response.read().decode()
        self.assertEqual(response.status, 200, html[-500:])
        conn.request('GET', f'/api/runs/{self.run_id}/data/actionplans')
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        return conn, json.loads(response.read())

    def stale(self, *, method_present):
        data = json.loads(json.dumps(self.fresh))
        for page in data["ACTIONPLANS"].values():
            if not method_present:
                page.pop("outcome_method")
            for row in [*page["trend"], *page["outcomes"]["rows"], *page["filter_trend"], *page["filter_outcomes"]]:
                row.pop("planned")
                row.pop("coverage")
        return data

    def test_stale_outcome_pages_rebuild_from_frozen_facts_once(self):
        from server.app import stale_outcomes
        from ui.rescue_data import OUTCOME_METHOD

        self.assertFalse(stale_outcomes(self.fresh["ACTIONPLANS"]))
        # The fixture must exercise nonempty unfiltered and filtered outcome rows.
        self.assertTrue(all(page[field] for page in self.fresh["ACTIONPLANS"].values()
                            for field in ("trend", "filter_trend", "filter_outcomes")))
        frozen_files = {p: p.read_bytes() for p in self.run_path.rglob("*") if p.is_file() and p.name != "meta.json"}
        for method_present in (False, True):
            with self.subTest(method_present=method_present):
                data = self.stale(method_present=method_present)
                self.assertTrue(stale_outcomes(data["ACTIONPLANS"]))
                conn, pages = self.serve(data)
                self.assertEqual(set(pages), set(self.fresh["ACTIONPLANS"]))
                for key, page in pages.items():
                    fresh = self.fresh["ACTIONPLANS"][key]
                    self.assertEqual(page["outcome_method"], OUTCOME_METHOD)
                    for field in ("trend", "outcomes", "filter_trend", "filter_outcomes", "rows", "cols"):
                        self.assertEqual(page[field], fresh[field], (key, field))
                self.assertFalse(stale_outcomes(pages))
                self.assertEqual(json.loads((self.run_path / "data.json").read_text())["ACTIONPLANS"], pages)
                for path, content in frozen_files.items():
                    if path.name != "data.json":
                        self.assertEqual(path.read_bytes(), content, path)
                self.assertEqual(sorted(p.name for p in (self.run_path / "output").iterdir()), ["inferred_report.parquet"])
                with patch("ui.rescue_data.build_pages", side_effect=AssertionError("Already upgraded")):
                    conn.request("GET", "/?run=" + self.run_id)
                    response = conn.getresponse()
                    response.read()
                    self.assertEqual(response.status, 200)


if __name__ == "__main__":
    unittest.main()

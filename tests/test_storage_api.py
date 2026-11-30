"""Tests for UI-configurable storage paths, folder browsing, and live switching."""

from __future__ import annotations

import concurrent.futures
import hashlib
import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import polars as pl

from desktop.contracts import ContractError, DataRoots
from server.app import make_server
from server.ownership import acquire_roots
from server.runs import RunError, Store, default_history_dir, default_runs_dir
from server.storage import (
    browse_directory,
    create_subfolder,
    inspect_path,
    load_settings,
    save_settings,
)


class StorageSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def test_settings_precedence_env_over_settings_over_default(self):
        settings_file = self.root / "settings.json"
        saved_runs = self.root / "saved-runs"
        saved_hist = self.root / "saved-hist"
        env_runs = self.root / "env-runs"
        fake_data = self.root / "default-fsne"

        with patch.dict(os.environ, {"FSNE_SETTINGS_PATH": str(settings_file)}, clear=False):
            os.environ.pop("FSNE_RUNS_DIR", None)
            os.environ.pop("FSNE_HISTORY_DIR", None)
            with patch("server.runs.default_data_dir", return_value=fake_data):
                self.assertEqual(default_runs_dir(), fake_data / "runs")
                self.assertEqual(default_history_dir(), fake_data / "history")

                save_settings(str(saved_runs), str(saved_hist))
                self.assertEqual(load_settings(), {"runs_dir": str(saved_runs), "history_dir": str(saved_hist)})
                self.assertEqual(default_runs_dir(), saved_runs)
                self.assertEqual(default_history_dir(), saved_hist)

                with patch.dict(os.environ, {"FSNE_RUNS_DIR": str(env_runs)}):
                    self.assertEqual(default_runs_dir(), env_runs)
                    self.assertEqual(default_history_dir(), saved_hist)

    def test_inspect_path_validates_and_summarizes_runs_and_history(self):
        self.assertFalse(inspect_path("runs", "relative/path")["valid"])
        a_file = self.root / "not-a-dir.txt"
        a_file.write_text("x")
        self.assertFalse(inspect_path("runs", str(a_file))["valid"])

        runs = self.root / "runs"
        (runs / "RUN-0001").mkdir(parents=True)
        (runs / "RUN-0001" / "meta.json").write_text("{}")
        r_info = inspect_path("runs", str(runs))
        self.assertTrue(r_info["valid"])
        self.assertEqual(r_info["count"], 1)
        self.assertEqual(r_info["count_label"], "1 run")

        hist = self.root / "hist"
        hist.mkdir()
        (hist / "2026_07_06.xlsx").write_bytes(b"a")
        (hist / "2026_08_24.xlsx").write_bytes(b"b")
        h_info = inspect_path("history", str(hist))
        self.assertTrue(h_info["valid"])
        self.assertEqual(h_info["count"], 2)
        self.assertEqual(h_info["months"], ["2026-07", "2026-08"])

        self.assertEqual([i["name"] for i in h_info["items"]], ["2026_08_24.xlsx", "2026_07_06.xlsx"])
        self.assertEqual(h_info["items"][0]["month"], "2026-08")
        self.assertEqual(h_info["items"][0]["bytes"], 1)
        self.assertFalse(h_info["items"][0]["parquet"])
        (hist / "2026_08_24.parquet").write_bytes(b"p")
        self.assertTrue(inspect_path("history", str(hist))["items"][0]["parquet"])

        (runs / "RUN-0001" / "meta.json").write_text('{"fsne_month": "2026-10", "status": "ok", "label": "Oct"}')
        (runs / "RUN-0001" / "input").mkdir()
        (runs / "RUN-0001" / "input" / "a.xlsx").write_bytes(b"12345")
        (runs / "RUN-0002").mkdir()
        (runs / "RUN-0002" / "meta.json").write_text("not json")
        run_items = inspect_path("runs", str(runs))["items"]
        self.assertEqual([i["id"] for i in run_items], ["RUN-0002", "RUN-0001"])
        self.assertEqual((run_items[1]["month"], run_items[1]["status"]), ("2026-10", "ok"))
        self.assertEqual(run_items[1]["parts"][0], {"name": "input/", "bytes": 5})
        self.assertEqual(run_items[0]["status"], "")

        new_dir = self.root / "brand-new" / "history"
        n_info = inspect_path("history", str(new_dir))
        self.assertEqual(n_info["items"], [])
        self.assertTrue(n_info["valid"])
        self.assertTrue(n_info["will_create"])
        self.assertFalse(new_dir.exists())

    def test_inspection_and_browsing_are_read_only_before_lease(self):
        candidate = self.root / "candidate"
        candidate.mkdir()
        (candidate / "existing.txt").write_text("unchanged")
        before = {p.name: p.read_bytes() for p in candidate.iterdir()}
        with patch("server.storage._can_write_directory", side_effect=AssertionError("unleased write probe")):
            self.assertTrue(inspect_path("runs", str(candidate))["valid"])
            self.assertEqual(browse_directory(str(candidate))["path"], str(candidate))
        self.assertEqual({p.name: p.read_bytes() for p in candidate.iterdir()}, before)

    def test_browse_and_create_subfolder_guard_traversal(self):
        (self.root / "alpha").mkdir()
        (self.root / "beta").mkdir()
        listing = browse_directory(str(self.root), "runs")
        self.assertEqual([f["name"] for f in listing["folders"]], ["alpha", "beta"])
        self.assertTrue(listing["writable"])

        store = Store(self.root / "runs-root", self.root / "history-root", start_worker=False)
        self.addCleanup(store.close)
        created = create_subfolder(str(self.root), "gamma", leases=store.leases)
        self.assertEqual(Path(created["path"]), (self.root / "gamma").resolve())
        self.assertTrue((self.root / "gamma").is_dir())

        for bad in ("", "..", "a/b", "a\\b", "CON"):
            with self.assertRaises(RunError):
                create_subfolder(str(self.root), bad, leases=store.leases)

    def test_injected_lease_is_retained_by_caller_on_constructor_failure(self):
        roots = DataRoots(self.root / "runs", self.root / "history")
        leases = acquire_roots(roots)
        try:
            with (patch.object(Store, "_recover_interrupted", side_effect=OSError("test failure")),
                  self.assertRaisesRegex(OSError, "test failure")):
                Store(roots.runs, roots.history, start_worker=False, leases=leases)
            leases.verify_roots()
            with self.assertRaises(ContractError):
                acquire_roots(roots)
        finally:
            leases.close()
        replacement = acquire_roots(roots)
        replacement.close()

    def test_store_reconfigure_rejects_nested_and_busy_and_seeds_when_requested(self):
        store = Store(self.root / "r1", self.root / "h1", start_worker=False)
        self.addCleanup(store.close)
        with self.assertRaisesRegex(RunError, "separate"):
            store.reconfigure(self.root / "same", self.root / "same")
        with self.assertRaisesRegex(RunError, "separate"):
            store.reconfigure(self.root / "parent", self.root / "parent" / "child")

        run = store.create("Active")
        store.update(run["id"], status="running")
        with self.assertRaisesRegex(RunError, "active run"):
            store.reconfigure(self.root / "r2", self.root / "h2")
        store.update(run["id"], status="ok")

        bundled = self.root / "bundled"
        bundled.mkdir()
        (bundled / "2026_02_03.xlsx").write_bytes(b"baseline")
        with patch("server.runs.BUNDLED_HISTORY", bundled):
            store.reconfigure(self.root / "r2", self.root / "h2", seed_history=True)
        self.assertEqual(store.dir, (self.root / "r2").resolve())
        self.assertEqual(store.history_dir, (self.root / "h2").resolve())
        self.assertTrue((self.root / "h2" / "2026_02_03.xlsx").is_file())


class StorageHttpApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.settings_file = self.root / "settings.json"
        self.store = Store(self.root / "r1", self.root / "h1", start_worker=False)
        self.addCleanup(self.store.close)
        self.server = make_server(self.store, port=0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            raw = json.dumps(body) if body is not None else None
            headers = {"Content-Type": "application/json"} if raw is not None else {}
            conn.request(method, path, raw, headers)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read())
        finally:
            conn.close()

    def test_history_catalog_compare_explore_and_frozen_run_source(self):
        frame = pl.DataFrame({"batch_index": ["uttara1"], "Town": ["Uttara"],
                              "Material Code": ["736293"], "total_closing_stock_kl": ["2.5"]})
        name = "2026_09_21.xlsx"
        self.store.history_dir.mkdir(parents=True, exist_ok=True)
        frame.write_excel(self.store.history_dir / name)
        frame.write_parquet((self.store.history_dir / name).with_suffix(".parquet"))
        status, listing = self._req("GET", "/api/storage/history")
        self.assertEqual(status, 200)
        self.assertEqual([r["id"] for r in listing["records"]], [name])
        status, comparison = self._req("GET", f"/fsne/api/storage/history/compare?file={name}")
        self.assertEqual(status, 200)
        self.assertEqual(comparison["status"], "match")
        status, rows = self._req("GET", f"/api/storage/history/explore?file={name}&town=Uttara&sku=736293")
        self.assertEqual(status, 200)
        self.assertEqual(rows["total"], 1)
        run = self.store.create("Frozen run")
        private = self.store.path(run["id"]) / "history"
        private.mkdir(exist_ok=True)
        frame.with_columns(pl.lit("7").alias("total_closing_stock_kl")).write_parquet(private / "snapshot.parquet")
        status, listing = self._req("GET", f'/api/storage/history?run={run["id"]}')
        self.assertEqual(status, 200)
        self.assertEqual(listing["records"][0]["id"], "snapshot.parquet")
        status, rows = self._req("GET", f'/api/storage/history/explore?run={run["id"]}&file=snapshot.parquet')
        self.assertEqual(status, 200)
        self.assertEqual(rows["rows"][0]["total_closing_stock_kl"], "7")
        self.assertEqual(rows["run"], run["id"])
        self.store.reconfigure(self.root / "r2", self.root / "h2")
        self.assertEqual(self._req("GET", "/api/storage/history")[1]["records"], [])

    def test_history_api_rejects_paths_bad_paging_and_corrupt_files_without_writes(self):
        for suffix in ("file=../outside.xlsx", "file=%2Ftmp%2Foutside.xlsx", "file=a.xlsx&limit=0",
                       "file=a.xlsx&limit=101", "file=a.xlsx&offset=-1", "file=a.xlsx&offset=bad"):
            self.assertEqual(self._req("GET", "/api/storage/history/compare?" + suffix)[0], 400)
        self.assertEqual(self._req("GET", "/api/storage/history?run=RUN-9999")[0], 404)
        frame = pl.DataFrame({"batch_index": ["a"]})
        self.store.history_dir.mkdir(parents=True, exist_ok=True)
        frame.write_excel(self.store.history_dir / "only.xlsx")
        status, data = self._req("GET", "/api/storage/history/compare?file=only.xlsx")
        self.assertEqual((status, data["status"]), (200, "missing_parquet"))
        self.assertFalse((self.store.history_dir / "only.parquet").exists())
        (self.store.history_dir / "only.parquet").write_bytes(b"corrupt")
        status, data = self._req("GET", "/api/storage/history/explore?file=only.xlsx")
        self.assertEqual(status, 400)
        self.assertIn("Could not read", data["error"])

    def _seed_month(self, parquet_frame, *, corrupt: bool = False):
        frame = pl.DataFrame({"batch_index": ["a", "b"], "report_date": ["2026-08-30"] * 2,
                              "doh": ["1.5", "2"], "Town": ["Uttara", "Dhaka"]})
        self.store.history_dir.mkdir(parents=True, exist_ok=True)
        xlsx = self.store.history_dir / "2026_09_21.xlsx"
        frame.write_excel(xlsx)
        if corrupt:
            xlsx.with_suffix(".parquet").write_bytes(b"broken")
        elif parquet_frame is not None:
            parquet_frame.write_parquet(xlsx.with_suffix(".parquet"))
        return frame, xlsx

    def _regen(self, xlsx, **overrides):
        status, cmp = self._req("GET", f"/api/storage/history/compare?file={xlsx.name}")
        self.assertEqual(status, 200)
        body = {"file": xlsx.name, "confirm": True, "excel_sha256": cmp["excel_file_sha256"],
                "parquet_sha256": cmp["parquet_file_sha256"], **overrides}
        return cmp, *self._req("POST", "/api/storage/history/regenerate", body)

    def test_regenerate_replaces_different_parquet_with_backup_and_match(self):
        frame, xlsx = self._seed_month(None)
        frame.with_columns(pl.lit("9").alias("doh")).write_parquet(xlsx.with_suffix(".parquet"))
        old = hashlib.sha256(xlsx.with_suffix(".parquet").read_bytes()).hexdigest()
        cmp, status, result = self._regen(xlsx)
        self.assertEqual(cmp["status"], "different")
        self.assertEqual((status, result["status"], result["rows"]), (200, "regenerated", 2))
        backup = self.store.history_dir / result["backup"]
        self.assertEqual(hashlib.sha256(backup.read_bytes()).hexdigest(), old)
        self.assertEqual(result["previous_parquet_sha256"], old)
        self.assertEqual(self._req("GET", f"/api/storage/history/compare?file={xlsx.name}")[1]["status"], "match")
        self.assertEqual([p.name for p in self.store.history_dir.iterdir() if p.name.startswith(".")], [])
        listing = self._req("GET", "/api/storage/history")[1]["records"]
        self.assertEqual([r["id"] for r in listing], [xlsx.name])

    def test_regenerate_creates_missing_and_repairs_corrupt_parquet(self):
        _, xlsx = self._seed_month(None)
        cmp, status, result = self._regen(xlsx)
        self.assertEqual((cmp["status"], status, result["backup"]), ("missing_parquet", 200, None))
        xlsx.with_suffix(".parquet").write_bytes(b"broken")
        cmp, status, result = self._regen(xlsx)
        self.assertEqual((cmp["status"], status), ("unreadable_parquet", 200))
        self.assertEqual((self.store.history_dir / result["backup"]).read_bytes(), b"broken")
        self.assertEqual(self._req("GET", f"/api/storage/history/compare?file={xlsx.name}")[1]["status"], "match")

    def test_regenerate_refuses_stale_hashes_unconfirmed_and_busy_without_writing(self):
        frame, xlsx = self._seed_month(None)
        frame.with_columns(pl.lit("9").alias("doh")).write_parquet(xlsx.with_suffix(".parquet"))
        before = xlsx.with_suffix(".parquet").read_bytes()
        for override in ({"excel_sha256": "0" * 64}, {"parquet_sha256": "0" * 64}, {"parquet_sha256": None},
                         {"confirm": False}, {"confirm": "yes"}, {"file": "2026_09_21.parquet"}, {"file": "../x.xlsx"}):
            status, data = self._regen(xlsx, **override)[1:]
            self.assertEqual(status, 400, override)
        op = self.store.lifecycle.admit("pipeline", run_id="RUN-0001")
        try:
            status, data = self._regen(xlsx)[1:]
            self.assertEqual(status, 400)
            self.assertIn("active run", data["error"])
        finally:
            op.close()
        self.assertEqual(xlsx.with_suffix(".parquet").read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.store.history_dir.iterdir()), ["2026_09_21.parquet", xlsx.name])

    def test_regenerate_refuses_invalid_excel_keys(self):
        frame, xlsx = self._seed_month(None)
        frame.with_columns(pl.lit("dup").alias("batch_index")).write_excel(xlsx)
        frame.write_parquet(xlsx.with_suffix(".parquet"))
        status, data = self._regen(xlsx)[1:]
        self.assertEqual(status, 400)
        self.assertIn("batch keys", data["error"])

    def test_regenerate_frozen_run_history_changes_only_that_run(self):
        frame, _ = self._seed_month(frame_shared := pl.DataFrame({"batch_index": ["z"], "report_date": ["2026-08-30"]}))
        shared_before = {p.name: p.read_bytes() for p in self.store.history_dir.iterdir()}
        run = self.store.create("Frozen run")
        other = self.store.create("Other run")
        private = self.store.path(run["id"]) / "history"
        other_private = self.store.path(other["id"]) / "history"
        for folder in (private, other_private):
            folder.mkdir(exist_ok=True)
            frame.write_excel(folder / "snapshot.xlsx")
            frame_shared.write_parquet(folder / "snapshot.parquet")
        other_before = (other_private / "snapshot.parquet").read_bytes()
        base = f'file=snapshot.xlsx&run={run["id"]}'
        status, cmp = self._req("GET", "/api/storage/history/compare?" + base)
        self.assertEqual((status, cmp["status"]), (200, "different"))
        body = {"file": "snapshot.xlsx", "run": run["id"], "confirm": True,
                "excel_sha256": cmp["excel"]["file_sha256"], "parquet_sha256": cmp["parquet"]["file_sha256"]}
        status, result = self._req("POST", "/api/storage/history/regenerate", body)
        self.assertEqual((status, result["run"], result["rows"]), (200, run["id"], 2))
        self.assertTrue((private / result["backup"]).is_file())
        self.assertEqual(self._req("GET", "/api/storage/history/compare?" + base)[1]["status"], "match")
        self.assertEqual({p.name: p.read_bytes() for p in self.store.history_dir.iterdir()}, shared_before)
        self.assertEqual((other_private / "snapshot.parquet").read_bytes(), other_before)
        self.assertEqual(sorted(p.name for p in other_private.iterdir()), ["snapshot.parquet", "snapshot.xlsx"])
        self.assertEqual(self._req("POST", "/api/storage/history/regenerate", {**body, "run": "RUN-9999"})[0], 404)
        self.assertEqual(self._req("POST", "/api/storage/history/regenerate", {**body, "run": 7})[0], 400)

    def test_switch_during_pipeline_rejects_without_blocking_http(self):
        op = self.store.lifecycle.admit("pipeline", run_id="RUN-0001")
        with self.store._admission:
            self.store._root_active += 1
        try:
            status, result = self._req("POST", "/api/storage", {
                "runs_dir": str(self.root / "r2"), "history_dir": str(self.root / "h2")})
            self.assertEqual(status, 400)
            self.assertIn("active run", result["error"])
            self.assertEqual(self._req("GET", "/api/runs")[0], 200)
            self.assertFalse(self.store._switching)
        finally:
            op.close()
            with self.store._admission:
                self.store._root_active -= 1
                self.store._admission.notify_all()

    def test_switch_waits_for_admitted_work_before_releasing_old_leases(self):
        entered, release = threading.Event(), threading.Event()
        old_runs, old_history = self.store.dir, self.store.history_dir

        def old_work():
            with self.store.operation("held-reader"):
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("test did not release operation")

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            old_future = pool.submit(old_work)
            self.assertTrue(entered.wait(5))
            switch = pool.submit(self.store.reconfigure, self.root / "r2", self.root / "h2")
            with self.store._admission:
                self.assertTrue(self.store._admission.wait_for(lambda: self.store._switching, timeout=5))
            with self.assertRaises(ContractError):
                acquire_roots(DataRoots(old_runs, self.root / "other-history"))
            self.assertFalse(switch.done())
            release.set()
            old_future.result(timeout=5)
            switch.result(timeout=5)
        old_leases = acquire_roots(DataRoots(old_runs, old_history))
        try:
            self.assertEqual(self.store.dir, (self.root / "r2").resolve())
        finally:
            old_leases.close()

    def test_conflicting_target_does_not_change_roots_or_settings(self):
        other = Store(self.root / "owned-runs", self.root / "owned-history", start_worker=False)
        self.addCleanup(other.close)
        original = (self.store.dir, self.store.history_dir)
        with patch.dict(os.environ, {"FSNE_SETTINGS_PATH": str(self.settings_file)}):
            save_settings("previous-runs", "previous-history")
            before = self.settings_file.read_bytes()
            status, _ = self._req("POST", "/api/storage", {
                "runs_dir": str(other.dir), "history_dir": str(self.root / "unused"),
            })
            self.assertEqual(status, 503)
            self.assertEqual((self.store.dir, self.store.history_dir), original)
            self.assertEqual(self.settings_file.read_bytes(), before)
            self.assertFalse((self.root / "unused").exists())

    def test_http_storage_roundtrip_and_env_lock(self):
        with patch.dict(os.environ, {"FSNE_SETTINGS_PATH": str(self.settings_file)}, clear=False):
            os.environ.pop("FSNE_RUNS_DIR", None)
            os.environ.pop("FSNE_HISTORY_DIR", None)
            with patch("server.runs.default_data_dir", return_value=self.root / "default-fsne"):
                status, data = self._req("GET", "/api/storage")
                self.assertEqual(status, 200)
                self.assertEqual(Path(data["runs"]["path"]), (self.root / "r1").resolve())

                new_runs = self.root / "custom-runs"
                new_hist = self.root / "custom-hist"
                status, updated = self._req("POST", "/api/storage", {
                    "runs_dir": str(new_runs),
                    "history_dir": str(new_hist),
                    "seed_history": False,
                })
                self.assertEqual(status, 200)
                self.assertEqual(Path(updated["runs"]["path"]), new_runs.resolve())
                self.assertEqual(updated["runs"]["source"], "settings")
                self.assertEqual(Path(updated["history"]["path"]), new_hist.resolve())
                self.assertTrue(new_runs.is_dir())
                self.assertTrue(new_hist.is_dir())

                # Reset back to default via null
                status, reset = self._req("POST", "/api/storage", {"runs_dir": None, "history_dir": None})
                self.assertEqual(status, 200)
                self.assertEqual(reset["runs"]["source"], "default")
                self.assertEqual(reset["history"]["source"], "default")

                # Env lock refuses changing that slot
                with patch.dict(os.environ, {"FSNE_RUNS_DIR": str(self.root / "locked")}):
                    status, err = self._req("POST", "/api/storage", {"runs_dir": str(new_runs)})
                    self.assertEqual(status, 400)
                    self.assertIn("FSNE_RUNS_DIR", err["error"])


if __name__ == "__main__":
    unittest.main()

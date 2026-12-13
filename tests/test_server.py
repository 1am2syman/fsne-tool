"""Upload/run boundary tests; numerical business rules stay in the existing suites."""

import concurrent.futures
import http.client
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

import openpyxl
import polars as pl
from openpyxl.worksheet.table import Table

from desktop.contracts import ContractError
from desktop.control import connect
from desktop.instance import runtime_config
from server.app import make_server
from server.runs import SLOTS, RunError, Store, snapshot


def config_bytes() -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(["variable", "value"])
    sheet.append(["starting_date", "2026-08-30"])
    sheet.add_table(Table(displayName="config_table", ref="A1:B2"))
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "runs", self.root / "history", start_worker=False)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.store.close)

    def uploaded(self):
        run = self.store.create("August close")
        for slot, (_, _, extensions) in SLOTS.items():
            data = config_bytes() if slot == "config" else b"test placeholder"
            # Lifecycle tests use placeholders; validation has its own focused tests.
            with patch("server.runs.validate_upload", return_value="2026-08-30" if slot == "config" else None), \
                 patch("server.runs.validate_sales_month"):
                self.store.save_file(run["id"], slot, "uploaded" + extensions[0], io.BytesIO(data), len(data))
        return self.store.get(run["id"])

    def test_start_requires_all_files_and_is_accepted_once(self):
        draft = self.store.create("Incomplete")
        with self.assertRaisesRegex(RunError, "Missing files"):
            self.store.start(draft["id"])
        run = self.uploaded()
        self.assertEqual(run["report_date"], "2026-08-30")
        def start():
            try:
                return self.store.start(run["id"], override_unsettled=True)["status"]
            except RunError:
                return "rejected"
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda _: start(), range(2)))
        self.assertCountEqual(outcomes, ["queued", "rejected"])
        with self.assertRaisesRegex(RunError, "before the run starts"):
            self.store.save_file(run["id"], "hierarchy", "x.xlsx", io.BytesIO(b"x"), 1)
        with self.assertRaisesRegex(RunError, "cannot be archived"):
            self.store.archive(run["id"], True)

    def test_invalid_replacement_keeps_the_accepted_file_and_date(self):
        run = self.uploaded()
        path = self.store.path(run["id"]) / "input" / "config.xlsx"
        original = path.read_bytes()
        for data, length in [(b"bad xlsx", 8), (b"truncated", 20)]:
            with self.assertRaises(RunError):
                self.store.save_file(run["id"], "config", "wrong.xlsx", io.BytesIO(data), length)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(self.store.get(run["id"])["report_date"], "2026-08-30")
        for slot, filename in [("hierarchy", "bad.csv"), ("../../oops", "bad.xlsx")]:
            with self.assertRaises(RunError):
                self.store.save_file(run["id"], slot, filename, io.BytesIO(b"x"), 1)

    def test_restart_persists_archive_and_marks_interrupted_runs_failed(self):
        done = self.store.create("Completed")
        self.store.update(done["id"], status="ok", rows=123)
        self.store.archive(done["id"], True)
        pending = self.uploaded()
        self.store.start(pending["id"], override_unsettled=True)
        self.store.close()
        meta_path = self.store.path(pending["id"]) / "meta.json"
        interrupted = json.loads(meta_path.read_text())
        interrupted.update(status="queued", error=None)
        meta_path.write_text(json.dumps(interrupted))
        restored = Store(self.store.dir, self.store.history_dir, start_worker=False)
        self.addCleanup(restored.close)
        self.assertIsNotNone(restored.get(done["id"])["archived"])
        self.assertEqual(restored.get(pending["id"])["status"], "bad")
        self.assertIn("Interrupted", restored.get(pending["id"])["error"])
        restored.archive(done["id"], False)
        self.assertEqual(restored.latest_ok(), done["id"])

    def test_stop_cancels_and_reaps_active_pipeline_child(self):
        run = self.uploaded()
        self.store.start(run["id"], override_unsettled=True)
        marker = self.root / "child-started"

        def execute(run_id):
            self.store._sh(run_id, "-c", "import pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text('started'); time.sleep(60)", str(marker))
            return 1

        self.store.jobs.put(None)
        with patch.object(self.store, "_execute", side_effect=execute):
            worker = threading.Thread(target=self.store._worker)
            worker.start()
            try:
                deadline = time.monotonic() + 10
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(marker.exists())
                self.store.lifecycle.request_stop(confirm_active=True)
                worker.join(timeout=10)
                self.assertFalse(worker.is_alive())
                self.assertEqual(self.store.get(run["id"])["status"], "cancelled")
                self.assertFalse(self.store.child_owner._children)
            finally:
                if worker.is_alive():
                    self.store.lifecycle.request_stop(confirm_active=True)
                    self.store.child_owner.cancel_all()
                    worker.join(timeout=10)

    def test_worker_records_a_failure_and_log(self):
        run = self.uploaded()
        self.store.start(run["id"], override_unsettled=True)
        self.store.jobs.put(None)
        with patch.object(self.store, "_execute", side_effect=RunError("Missing Batch code column")):
            self.store._worker()
        failed = self.store.get(run["id"])
        self.assertEqual(failed["status"], "bad")
        self.assertIn("Missing Batch code", failed["error"])
        self.assertIn("Missing Batch code", self.store.log(run["id"]))

    def test_private_snapshot_dates_manual_labels_and_asof_history(self):
        source = self.root / "source"
        source.mkdir()
        stock = pl.DataFrame({
            "report_date": [date(2026, 8, 30)], "batch_index": ["b"],
            "Expiry Date": [date(2027, 8, 30)], "total_closing_stock_kl": [1.0],
            "total_closing_stock_bdt": [100.0], "avg_sec_m": [0.5],
            "rsl_days": [120], "exposure_bdt": [50.0], "exposure_kl": [0.5],
            "lnd_fc_bdt": [0.0], "lnd_fc_kl": [0.0],
        })
        saved = stock.with_columns(pl.lit("Incorrect Stock").alias("mitigation_status"), pl.lit("Sell").alias("action_plan"))
        paths = []
        for name, dt in [("old", date(2026, 7, 30)), ("same", date(2026, 8, 30)), ("future", date(2026, 9, 30))]:
            path = source / f"{name}.xlsx"
            saved.with_columns(pl.lit(dt).alias("report_date")).write_excel(path)
            paths.append(path)
        serial = stock.with_columns((pl.col(c) - date(1899,12,30)).dt.total_days().alias(c) for c in ("report_date", "Expiry Date"))
        parquet = self.root / "report.parquet"
        serial.write_parquet(parquet)
        history = self.root / "private"
        self.assertEqual(snapshot(parquet, "2026-08-30", history, self.root / "report.xlsx", paths), 1)
        self.assertEqual(len(list(history.glob("*.xlsx"))), 2)
        current = pl.read_excel(history / "snapshot.xlsx")
        self.assertEqual(current["report_date"][0], date(2026,8,30))
        self.assertEqual(current["lm_mitigation_status"][0], "Incorrect Stock")
        self.assertEqual(current["lm_action_plan"][0], "Sell")
        self.assertEqual(current["mitigation_status"][0], "Actionable")
        self.assertIsNone(current["action_plan"][0])
        self.assertEqual(len(list(source.glob("*.xlsx"))), 3)

    def test_desktop_backend_cannot_open_browser(self):
        from server.__main__ import main

        with (patch("sys.argv", ["server", "--desktop", "--open-browser"]), patch("sys.stderr", new_callable=io.StringIO),
              patch("webbrowser.open") as open_browser, self.assertRaises(SystemExit)):
            main()
        open_browser.assert_not_called()

    def test_foreign_listener_fails_before_store_recovery(self):
        runs = self.root / "other-runs"
        run = runs / "RUN-0001"
        run.mkdir(parents=True)
        meta = run / "meta.json"
        contents = json.dumps({"id": "RUN-0001", "status": "queued"})
        meta.write_text(contents)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            env = {**os.environ, "FSNE_RUNS_DIR": str(runs), "FSNE_HISTORY_DIR": str(self.root / "other-history"),
                   "FSNE_SETTINGS_PATH": str(self.root / "isolated-settings.json"), "POLARS_MAX_THREADS": "2"}
            result = subprocess.run([sys.executable, "start.py", "--desktop", "--state-dir", str(self.root / "state"),
                                     "--port", str(port)], cwd=Path(__file__).resolve().parent.parent,
                                    env=env, capture_output=True, timeout=20, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'"code": "bind_conflict"', result.stderr)
        self.assertIn(str(port).encode(), result.stderr)
        self.assertIn(b"--port", result.stderr)
        self.assertEqual(meta.read_text(), contents)
        self.assertFalse((self.root / "other-history").exists())

    def test_lease_conflict_preserves_code_and_actionable_roots_through_launcher(self):
        from desktop.launcher import _candidate_exit_error

        state = self.root / "conflict-state"
        config = runtime_config(Path(__file__).resolve().parent.parent, "desktop", state_dir=state, port=18819)
        env = {**os.environ, "FSNE_RUNS_DIR": str(self.store.dir), "FSNE_HISTORY_DIR": str(self.store.history_dir),
               "FSNE_SETTINGS_PATH": str(self.root / "isolated-settings.json"), "POLARS_MAX_THREADS": "2"}
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        result = subprocess.run(
            [sys.executable, "start.py", "--desktop", "--state-dir", str(state), "--port", str(port)],
            cwd=config.checkout, env=env, capture_output=True, timeout=20, check=False,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        config.log_path.parent.mkdir(parents=True, exist_ok=True)
        config.log_path.write_bytes(result.stderr)
        failure = _candidate_exit_error(config, result.returncode)
        self.assertEqual(failure.code, "lease_conflict")
        self.assertIn(str(self.store.dir), str(failure))
        self.assertIn(str(self.store.history_dir), str(failure))
        self.assertIn("Quit the other FSNE", str(failure))

    def test_windows_bind_errors_keep_actionable_code_in_launcher_dialog_path(self):
        from desktop.launcher import _candidate_exit_error
        from server.__main__ import _listener

        config = runtime_config(Path(__file__).resolve().parent.parent, "desktop", state_dir=self.root / "bind-state", port=18819)
        config.log_path.parent.mkdir(parents=True, exist_ok=True)
        class WindowsBindError(OSError):
            def __init__(self, winerror: int):
                super().__init__("Windows bind failure")
                self.winerror = winerror

        for winerror in (10048, 10013):
            error = WindowsBindError(winerror)
            with patch("server.__main__.socket.socket") as sock:
                sock.return_value.bind.side_effect = error
                with self.assertRaises(ContractError) as raised:
                    _listener("127.0.0.1", config.port)
            self.assertEqual(raised.exception.code, "bind_conflict")
            config.log_path.write_text("FSNE_STARTUP_FAILURE " + json.dumps({
                "code": raised.exception.code, "message": str(raised.exception),
            }))
            failure = _candidate_exit_error(config, 1)
            self.assertEqual(failure.code, "bind_conflict")
            self.assertIn("18819", str(failure))
            self.assertIn("--port", str(failure))

    def test_duplicate_candidate_exits_without_recovering_live_roots(self):
        root = Path(__file__).resolve().parent.parent
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        state = self.root / "desktop-state"
        runs = self.root / "desktop-runs"
        env = {**os.environ, "FSNE_RUNS_DIR": str(runs), "FSNE_HISTORY_DIR": str(self.root / "desktop-history"),
               "FSNE_SETTINGS_PATH": str(self.root / "desktop-settings.json"), "POLARS_MAX_THREADS": "2"}
        argv = [sys.executable, "start.py", "--desktop", "--state-dir", str(state), "--port", str(port)]
        config = runtime_config(root, "desktop", state_dir=state, port=port)
        first = subprocess.Popen(argv, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            request = {"protocol": 1, "request_id": uuid.uuid4().hex, "product_id": config.product_id,
                       "install_id": config.install_id, "instance_nonce": "", "action": "status", "confirm_active": False}
            deadline = time.monotonic() + 15
            response = None
            while time.monotonic() < deadline:
                if first.poll() is not None:
                    self.fail(f"Backend exited during startup: {first.communicate()}")
                try:
                    response = connect(config).request(request, timeout=0.3)
                    if response["state"] == "ready":
                        break
                except ContractError:
                    pass
                time.sleep(0.05)
            self.assertIsNotNone(response)
            assert response is not None
            self.assertEqual(response["state"], "ready")
            for method, path in (("GET", "/fsne/"), ("GET", "/api/context"),
                                 ("GET", "/fsne/assets/evolution/evolution.js"),
                                 ("POST", "/fsne/api/quit"), ("POST", "/api/force_quit")):
                web_conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    web_conn.request(method, path, "{}" if method == "POST" else None)
                    web_response = web_conn.getresponse()
                    headers = repr(web_response.getheaders()).encode()
                    body = web_response.read()
                    self.assertNotIn(response["instance_nonce"].encode(), headers + body)
                    if method == "POST":
                        self.assertEqual(web_response.status, 404)
                finally:
                    web_conn.close()
            self.assertEqual(connect(config).request(request, timeout=3)["state"], "ready")
            marker = runs / "RUN-0001"
            marker.mkdir()
            data = json.dumps({"id": "RUN-0001", "status": "queued"})
            (marker / "meta.json").write_text(data)
            duplicate = subprocess.run(argv, cwd=root, env=env, capture_output=True, timeout=15, check=False)
            self.assertEqual(duplicate.returncode, 75, duplicate.stderr)
            self.assertEqual((marker / "meta.json").read_text(), data)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/fsne/api/runs", '{"label":"stalled upload"}')
            reply = conn.getresponse()
            self.assertEqual(reply.status, 201)
            run_id = json.loads(reply.read())["id"]
            conn.close()
            stalled = socket.create_connection(("127.0.0.1", port), timeout=5)
            stalled.sendall((f"PUT /fsne/api/runs/{run_id}/files/hierarchy HTTP/1.1\r\n"
                             "Host: 127.0.0.1\r\nContent-Length: 100\r\n"
                             "X-Filename: test.xlsx\r\n\r\nx").encode())
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                current = connect(config).request(request, timeout=1)
                if any(item["kind"] == "HTTP PUT" for item in current["operations"]):
                    break
                time.sleep(0.05)
            else:
                self.fail("stalled upload was not admitted")
            request.update(request_id=uuid.uuid4().hex, instance_nonce=response["instance_nonce"],
                           action="quit", confirm_active=True)
            self.assertTrue(connect(config).request(request, timeout=3)["accepted"])
            first.communicate(timeout=15)
            stalled.close()
            self.assertEqual(first.returncode, 0)
            self.assertFalse((runs / run_id / "input" / "PH_FG.xlsx").exists())
            self.assertEqual(list((runs / run_id).glob("tmp*")), [])
        finally:
            if first.poll() is None:
                first.kill()
                first.communicate()

    def test_slow_partial_json_body_is_not_cancelled(self):
        server = make_server(self.store, port=0)
        serving = threading.Thread(target=server.serve_forever)
        serving.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        body = b'{"label":"slow request"}'
        with socket.create_connection(("127.0.0.1", server.server_port), timeout=5) as client:
            client.sendall(f'POST /api/runs HTTP/1.1\r\nHost: localhost\r\nContent-Length: {len(body)}\r\n\r\n'.encode())
            client.sendall(body[:5])
            time.sleep(0.35)
            client.sendall(body[5:])
            response = http.client.HTTPResponse(client)
            response.begin()
            self.assertEqual(response.status, 201)
            self.assertEqual(json.loads(response.read())["label"], "slow request")

    def test_stalled_upload_exits_on_stop_without_socket_interrupt(self):
        run = self.store.create("Stalled")
        server = make_server(self.store, port=0)
        serving = threading.Thread(target=server.serve_forever)
        serving.start()
        stalled = socket.create_connection(("127.0.0.1", server.server_port), timeout=5)
        closer = None
        try:
            stalled.sendall((f'PUT /api/runs/{run["id"]}/files/hierarchy HTTP/1.1\r\n'
                             'Host: 127.0.0.1\r\nContent-Length: 100\r\n'
                             'X-Filename: test.xlsx\r\n\r\nx').encode())
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if any(item.kind == "HTTP PUT" for item in self.store.lifecycle.operations()):
                    break
                time.sleep(0.02)
            else:
                self.fail("upload was not admitted")
            self.store.lifecycle.request_stop(confirm_active=True)
            server.shutdown()
            closer = threading.Thread(target=server.server_close)
            closer.start()
            closer.join(timeout=4)
            self.assertFalse(closer.is_alive(), "stalled handler did not observe cancellation")
            self.assertTrue(self.store.lifecycle.wait_drained(1))
            self.assertFalse((self.store.path(run["id"]) / "input" / "PH_FG.xlsx").exists())
        finally:
            stalled.close()
            if closer is not None:
                closer.join(timeout=5)
            if serving.is_alive():
                server.shutdown()
            server.server_close()
            serving.join(timeout=5)

    @unittest.skipIf(os.name == "nt", "POSIX socket reuse semantics")
    def test_listener_reuses_time_wait_but_not_live_port(self):
        from server.__main__ import _listener

        listener = _listener("127.0.0.1", 0)
        port = listener.getsockname()[1]
        with self.assertRaises(ContractError) as raised:
            _listener("127.0.0.1", port)
        self.assertEqual(raised.exception.code, "bind_conflict")
        client = socket.create_connection(("127.0.0.1", port), timeout=5)
        accepted, _ = listener.accept()
        accepted.close()
        client.close()
        listener.close()
        replacement = _listener("127.0.0.1", port)
        replacement.close()

    def test_cancelled_lazy_export_does_not_publish_or_change_metadata(self):
        run = self.store.create("Export cancellation")
        folder = self.store.path(run["id"])
        (folder / "output").mkdir()
        (folder / "history").mkdir()
        pl.DataFrame({"batch_index": ["batch"]}).write_parquet(folder / "output" / "inferred_report.parquet")
        self.store.update(run["id"], status="ok", report_date="2026-08-30")
        before = (folder / "meta.json").read_bytes()

        def cancelled_export(frame, report_date, target, history, entries, **kwargs):
            target.write_bytes(b"partial")
            self.store.lifecycle.request_stop(confirm_active=True)
            return frame

        with (self.store.operation("export", run_id=run["id"]),
              patch("server.runs.write_action_plan", side_effect=cancelled_export),
              self.assertRaises(InterruptedError)):
            self.store.action_plan_path(run["id"])
        self.assertEqual((folder / "meta.json").read_bytes(), before)
        self.assertFalse((folder / "output" / "action_plan.xlsx").exists())
        self.assertEqual(list((folder / "output").glob(".export-*")), [])

    def test_stop_during_export_history_repair_prevents_export_publication(self):
        run = self.store.create("Export repair cancellation")
        folder = self.store.path(run["id"])
        (folder / "output").mkdir()
        (folder / "history").mkdir()
        pl.DataFrame({"batch_index": ["batch"]}).write_parquet(folder / "output" / "inferred_report.parquet")
        saved = folder / "history" / "saved-0000.xlsx"
        pl.DataFrame({"report_date": [date(2026, 7, 31)], "batch_index": ["batch"]}).write_excel(saved)
        self.store.update(run["id"], status="ok", report_date="2026-08-30")
        before = (folder / "meta.json").read_bytes()
        original_replace = Path.replace

        def stop_after_repair(source, target):
            result = original_replace(source, target)
            if target == saved.with_suffix(".parquet"):
                self.store.lifecycle.request_stop(confirm_active=True)
            return result

        with (self.store.operation("export", run_id=run["id"]) as op,
              patch.object(Path, "replace", stop_after_repair), self.assertRaises(InterruptedError)):
            try:
                self.store.action_plan_path(run["id"])
            finally:
                self.assertIs(self.store._request.operation, op)
                self.assertEqual(len(self.store.lifecycle.operations()), 1)
        self.assertTrue(saved.with_suffix(".parquet").exists())
        self.assertFalse((folder / "output" / "action_plan.xlsx").exists())
        self.assertEqual((folder / "meta.json").read_bytes(), before)

    def test_cancelled_lazy_page_upgrade_preserves_frozen_data(self):
        from desktop.contracts import ChildResult
        from server.app import WirePreparer

        run = self.store.create("Upgrade cancellation")
        folder = self.store.path(run["id"])
        (folder / "history").mkdir()
        payload = folder / "data.json"
        original = b'{"STATUS":{"labels":["August 2026"]},"NOTACTIONABLES":{}}'
        payload.write_bytes(original)
        self.store.update(run["id"], status="ok")
        server = make_server(self.store, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def cancel_upgrade(self_prep, spec_path, cancel_event):
            self.store.lifecycle.request_stop(confirm_active=True)
            return ChildResult(returncode=1, stdout=b"", stderr=b"cancelled")

        with patch.object(WirePreparer, "_run_worker", cancel_upgrade):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request("GET", f'/fsne/api/runs/{run["id"]}/data/overview')
                response = conn.getresponse()
                self.assertEqual(response.status, 503)
                response.read()
            finally:
                conn.close()
        self.assertEqual(payload.read_bytes(), original)
        self.assertFalse((folder / "data.json.tmp").exists())
        self.assertEqual(list((folder / "wire").glob(".wire-stage-*")), [])

    def test_staged_upload_rejects_changed_run_without_holding_store_lock(self):
        run = self.store.create("Staged")
        reading, release = threading.Event(), threading.Event()

        class PausedStream:
            def read(self, size):
                reading.set()
                if not release.wait(5):
                    raise TimeoutError("test did not release upload")
                return b"x"

        def upload():
            try:
                with self.store.operation("upload"), patch("server.runs.validate_upload", return_value=None):
                    self.store.save_file(run["id"], "hierarchy", "source.xlsx", PausedStream(), 1)
            except RunError as exc:
                return str(exc)
            return "accepted"

        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            future = pool.submit(upload)
            self.assertTrue(reading.wait(5))
            self.store.update(run["id"], label="Changed while uploading")
            release.set()
            self.assertIn("changed during upload", future.result(timeout=5))
        self.assertFalse((self.store.path(run["id"]) / "input" / "PH_FG.xlsx").exists())

    def test_fsne_prefix_redirect_and_root_api_compatibility(self):
        server = make_server(self.store, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("GET", "/fsne?run=RUN-0001")
        response = conn.getresponse()
        self.assertEqual(response.status, 308)
        self.assertEqual(response.getheader("Location"), "fsne/?run=RUN-0001")
        response.read()
        for route in ("/api/slots", "/fsne/api/slots"):
            conn.request("GET", route)
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertTrue(json.loads(response.read()))

    def test_post_actions_consume_the_body_on_a_persistent_connection(self):
        run = self.store.create("Keep-alive")
        server = make_server(self.store, port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("POST", f'/api/runs/{run["id"]}/archive', "{}")
        first = conn.getresponse()
        self.assertEqual(first.status, 200)
        first.read()
        conn.request("GET", "/api/runs")
        second = conn.getresponse()
        self.assertEqual(second.status, 200)
        self.assertIsNotNone(json.loads(second.read())[0]["archived"])

    def test_fresh_install_opens_upload_without_building_sample_reports(self):
        server = make_server(self.store, port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        self.addCleanup(conn.close)
        # Fresh checkouts have no generated dashboard; sample dates may differ
        # from saved history, so starting uploads must not calculate a sample.
        with patch("server.app.FALLBACK_HTML", self.root / "missing-index.html"):
            conn.request("GET", "/")
            response = conn.getresponse()
            page = response.read().decode()
        self.assertEqual(response.status, 200)
        self.assertIn("Monthly upload", page)
        self.assertIn("const HAS_REPORT = false;", page)
        self.assertNotIn("/*ONBOARDING*/", page)
        conn.request("POST", "/api/runs", '{"label":"First real month"}')
        response = conn.getresponse()
        self.assertEqual(response.status, 201)
        self.assertEqual(json.loads(response.read())["status"], "draft")

    def test_disconnect_during_response_does_not_send_a_second_response(self):
        server = make_server(self.store, port=0)
        self.addCleanup(server.server_close)

        def disconnecting_writer(error_type, fail_at):
            writes = []

            def write(data):
                writes.append(data)
                if len(writes) >= fail_at:
                    raise error_type('Simulated client disconnect')
                return len(data)

            return writes, Mock(write=write)

        handler_class = server.RequestHandlerClass
        assert isinstance(handler_class, type)
        for error_type in (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            for fail_at in (1, 2):  # header flush, then body write
                for route in ('page', 'not-found', 'rejected'):
                    with self.subTest(error=error_type.__name__, fail_at=fail_at, route=route):
                        handler = object.__new__(handler_class)
                        handler.command = 'GET'
                        handler.path = '/missing' if route == 'not-found' else '/'
                        handler.request_version = 'HTTP/1.1'
                        handler.requestline = 'GET ' + handler.path + ' HTTP/1.1'
                        handler.headers = {}
                        handler.close_connection = False
                        writes, handler.wfile = disconnecting_writer(error_type, fail_at)
                        page = Mock(side_effect=RunError('Rejected request')) if route == 'rejected' else \
                            Mock(side_effect=lambda _, handler=handler: handler._send(200, b'dashboard', 'text/html'))
                        with patch.object(handler, '_page', page), \
                                patch.object(handler, '_error', wraps=handler._error) as send_error:
                            handler.do_GET()
                        self.assertTrue(handler.close_connection)
                        self.assertEqual(len(writes), fail_at)
                        self.assertEqual(send_error.call_count, 0 if route == 'page' else 1)

    def test_upload_disconnect_and_next_request_read_are_quiet(self):
        server = make_server(self.store, port=0)
        self.addCleanup(server.server_close)
        handler_class = server.RequestHandlerClass
        assert isinstance(handler_class, type)
        run = self.store.create("Disconnected upload")
        for error_type in (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            for phase in ("upload", "next-request"):
                with self.subTest(error=error_type.__name__, phase=phase):
                    handler = object.__new__(handler_class)
                    handler.command = "PUT"
                    handler.path = f'/api/runs/{run["id"]}/files/hierarchy'
                    handler.request_version = "HTTP/1.1"
                    handler.headers = {"Content-Length": "100", "X-Filename": "test.xlsx"}
                    handler.connection = Mock()
                    handler.rfile = Mock(read=Mock(side_effect=error_type("Client left")),
                                         readline=Mock(side_effect=error_type("Client left")))
                    handler.wfile = Mock()
                    handler.close_connection = False
                    with self.assertLogs("server.app", level="INFO") as logged:
                        if phase == "upload":
                            handler.do_PUT()
                        else:
                            handler.handle_one_request()
                    self.assertTrue(handler.close_connection)
                    self.assertEqual(len(logged.records), 1)
                    self.assertIsNone(logged.records[0].exc_info)
                    handler.wfile.write.assert_not_called()
                    self.assertEqual(list(self.store.path(run["id"]).glob("tmp*")), [])
                    self.assertEqual(self.store.get(run["id"])["files"], {})

    def test_permission_failure_before_graph_builder_is_logged(self):
        server = make_server(self.store, port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        self.addCleanup(conn.close)
        error = PermissionError(13, 'Access is denied', 'private-run/meta.json')
        with patch.object(self.store, 'get', side_effect=error), self.assertLogs('server.app', level='ERROR') as logged:
            conn.request('GET', '/api/runs/RUN-0001/evolution/exposure')
            response = conn.getresponse()
            self.assertEqual(response.status, 500)
            message = json.loads(response.read())['error']
            self.assertIn('command window', message)
            self.assertNotIn('private-run', message)
            self.assertIn('private-run/meta.json', '\n'.join(logged.output))

    def test_http_roundtrip_error_controls_and_download_guard(self):
        server = make_server(self.store, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def request(method, path, body=None, headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            conn.request(method, path, body, headers or {})
            response = conn.getresponse()
            data = json.loads(response.read())
            conn.close()
            return response.status, data
        status, run = request("POST", "/api/runs", '{"label":"HTTP run"}')
        self.assertEqual(status, 201)
        self.assertEqual(request("GET", "/api/runs")[1][0]["id"], run["id"])
        self.assertEqual(request("POST", "/api/runs", "[]")[0], 400)
        self.assertEqual(request("POST", "/api/runs", "{bad")[0], 400)
        self.assertEqual(request("POST", "/api/runs", "{}", {"Origin":"https://evil.invalid"})[0], 403)
        self.assertEqual(request("GET", "/api/runs/RUN-9999/log")[0], 404)
        self.assertEqual(request("GET", f'/api/runs/{run["id"]}/report.xlsx')[0], 400)
        data = config_bytes()
        status, uploaded = request("PUT", f'/api/runs/{run["id"]}/files/config', data, {"X-Filename":"my%20config.xlsx"})
        self.assertEqual(status, 200)
        self.assertEqual(uploaded["report_date"], "2026-08-30")
        self.assertEqual(uploaded["files"]["config"]["name"], "my config.xlsx")
        self.assertEqual(request("POST", f'/api/runs/{run["id"]}/start')[0], 400)


if __name__ == "__main__":
    unittest.main()

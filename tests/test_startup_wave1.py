"""Wave 1 startup optimization tests: package boundaries, wire cache, thin shell, loopback gzip, bytecode."""
from __future__ import annotations

import gzip
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start
from desktop.contracts import ChildResult
from desktop.instance import enable_bytecode_cache
from server.app import make_server
from server.meta import (
    CURRENT_COLS,
    MOVEMENT_METHOD,
    MOVEMENT_SCOPE,
    NOT_ACTIONABLE_COLS,
    POLICY_VERSION,
)
from server.runs import Store
from tests.test_payload_codec import _sample_payload
from ui.payload_codec import unpack_payload
from ui.render import UI_SCRIPTS, extract_legacy, render
from ui.wire_cache import SLICE_NAMES, cache_dir_for, is_valid, write_wire_cache

ROOT = Path(__file__).resolve().parent.parent


def _upgrade_ready_payload() -> dict:
    payload = _sample_payload(4)
    payload["SERIES"]["scope"] = MOVEMENT_SCOPE
    payload["SERIES"]["method"] = MOVEMENT_METHOD
    from ui.rescue_data import OUTCOME_METHOD

    payload["SERIES"]["global_filter_version"] = 1
    payload['SERIES']['measure_version'] = 5
    payload['SERIES']['categories'] = ['Actionable', 'Non actionable', 'Incorrect stock', 'Good stock', 'Classification conflict', 'Unclassified']
    payload['SERIES']['measures'] = {key: {'available': True, 'missing_rows': {'bdt': 0, 'kl': 0}, 'missing_detail': [], 'facets': []}
                                     for key in ('stock', 'exposure', 'lnd')}
    payload['SERIES']['classification_policy'] = POLICY_VERSION
    payload['STATUS']['reporting_schema'] = 2
    payload['STATUS']['classification_policy'] = POLICY_VERSION
    payload["NOTACTIONABLES"] = {"cols": list(NOT_ACTIONABLE_COLS), "groups": ["< 3M"], "months": []}
    payload["ACTIONPLANS"] = {
        "rescue": {
            "page": {"key": "rescue"},
            "cols": ["batch_index", *CURRENT_COLS],
            "rows": [],
            "filter_trend": [],
            "filter_outcomes": [],
            "outcome_method": OUTCOME_METHOD,
        }
    }
    return payload


class Wave1StartupTests(unittest.TestCase):
    def test_server_and_renderer_imports_avoid_heavy_data_packages(self):
        script = (
            "import sys\n"
            "import server.app\n"
            "import server.runs\n"
            "import ui.render\n"
            "import ui.wire_cache\n"
            "import ui.samples\n"
            "heavy = [m for m in ('polars', 'openpyxl', 'fastexcel', 'xlsxwriter') if m in sys.modules]\n"
            "assert not heavy, f'Heavy packages imported at boot: {heavy}'\n"
            "print('OK')\n"
        )
        res = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
        self.assertEqual(res.stdout.strip(), "OK")

    def test_store_startup_with_legacy_completed_run_missing_summary_avoids_polars(self):
        import polars as pl

        with tempfile.TemporaryDirectory(prefix="fsne-w1-legacy-boot-") as temp:
            root = Path(temp)
            run_dir = root / "runs" / "RUN-0001"
            (run_dir / "history").mkdir(parents=True)
            (root / "history").mkdir(parents=True)
            pl.DataFrame({
                "batch_index": ["b1", "b2"],
                "mitigation_status": ["Actionable", None],
                "exposure_bdt": [10.0, 20.0],
                "exposure_kl": [0.1, 0.2],
            }).write_excel(run_dir / "history" / "snapshot.xlsx")
            (run_dir / "meta.json").write_text(json.dumps({
                "id": "RUN-0001", "label": "Legacy run", "status": "ok",
                "plan_state": "provisional", "report_date": "2026-08-31",
                "created": "2026-09-01T00:00:00+00:00", "summary": {},
            }))
            script = (
                "import sys\n"
                "from pathlib import Path\n"
                "from server.runs import Store\n"
                f"s = Store(Path({str(root / 'runs')!r}), Path({str(root / 'history')!r}), start_worker=False)\n"
                "heavy = [m for m in ('polars', 'openpyxl', 'fastexcel', 'xlsxwriter') if m in sys.modules]\n"
                "assert not heavy, f'Heavy packages imported during legacy Store startup: {heavy}'\n"
                "meta = s.get('RUN-0001')\n"
                "assert meta['summary']['mitigation_carried_batches'] == 1\n"
                "assert meta['summary']['mitigation_unlabelled_batches'] == 1\n"
                "s.close()\n"
                "print('OK')\n"
            )
            res = subprocess.run(
                [sys.executable, "-c", script],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr or res.stdout)
            self.assertEqual(res.stdout.strip(), "OK")

    def test_live_wire_cache_thin_shell_assets_samples_and_zero_data_reread(self):
        with tempfile.TemporaryDirectory(prefix="fsne-w1-wire-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            run = store.create("Wave 1 run")
            run_id = run["id"]
            run_dir = store.path(run_id)
            (run_dir / "history").mkdir()
            (run_dir / "output").mkdir()
            store.update(run_id, status="ok", report_date="2026-08-31")
            payload = _upgrade_ready_payload()
            data_path = run_dir / "data.json"
            data_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

            server = make_server(store, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            self.addCleanup(conn.close)

            # First GET /: returns thin shell immediately without blocking on wire/ build.
            conn.request("GET", f"/?run={run_id}")
            resp = conn.getresponse()
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIsNone(resp.getheader("Content-Encoding"))
            self.assertIn("const WIRE_SLICES = true;", html)
            self.assertIn('"_pending_upgrade":true', html)
            self.assertIn('href="assets/ui/app.css"', html)
            for filename in UI_SCRIPTS.values():
                self.assertIn(f'src="assets/ui/{filename}"', html)
            self.assertIn('"href":"api/samples/config"', html)
            self.assertNotIn("data:application/vnd.openxmlformats", html)

            # Overview endpoint awaits isolated wire preparation and populates wire/.
            conn.request("GET", f"/api/runs/{run_id}/data/overview")
            ov_resp = conn.getresponse()
            self.assertEqual(ov_resp.status, 200)
            ov_payload = json.loads(ov_resp.read().decode("utf-8"))
            self.assertEqual(ov_payload["MEASURES"], payload["MEASURES"])

            wire_dir = cache_dir_for(run_dir / "wire")
            self.assertEqual(wire_dir, run_dir / "wire" / "base")
            self.assertTrue(is_valid(wire_dir, data_path))
            for name in ("overview", *SLICE_NAMES):
                self.assertTrue((wire_dir / f"{name}.json").is_file(), name)

            # Second GET /: must NEVER read data.json!
            original_read_text = Path.read_text

            def forbid_data_json_read(self_path: Path, *args, **kwargs):
                if self_path.resolve() == data_path.resolve():
                    raise AssertionError("Warm GET / must not read run/data.json")
                return original_read_text(self_path, *args, **kwargs)

            with patch.object(Path, "read_text", forbid_data_json_read):
                conn.request("GET", f"/?run={run_id}")
                resp2 = conn.getresponse()
                self.assertEqual(resp2.status, 200)
                resp2.read()

                # Slices serve directly from wire/ with ETag + 304 support.
                conn.request("GET", f"/api/runs/{run_id}/data/status")
                s_resp = conn.getresponse()
                self.assertEqual(s_resp.status, 200)
                etag = s_resp.getheader("ETag")
                self.assertTrue(etag)
                status_packed = json.loads(s_resp.read().decode("utf-8"))
                self.assertEqual(status_packed["_v"], 2)
                self.assertEqual(unpack_payload({"STATUS": status_packed})["STATUS"], payload["STATUS"])

                conn.request("GET", f"/api/runs/{run_id}/data/status", headers={"If-None-Match": etag or ""})
                s_304 = conn.getresponse()
                self.assertEqual(s_304.status, 304)
                s_304.read()

            # External UI assets (app.css + JS) serve with ETag + 304.
            for asset in ("app.css", "onboarding.js", "doh_overlay.js", "payload_codec.js"):
                conn.request("GET", f"/assets/ui/{asset}")
                a_resp = conn.getresponse()
                body = a_resp.read()
                self.assertEqual(a_resp.status, 200, asset)
                self.assertTrue(body)
                a_etag = a_resp.getheader("ETag")
                self.assertTrue(a_etag)
                conn.request("GET", f"/assets/ui/{asset}", headers={"If-None-Match": a_etag or ""})
                a_304 = conn.getresponse()
                self.assertEqual(a_304.status, 304, asset)
                a_304.read()

            # Unknown UI asset / slice -> 404 (errors close keep-alive connections).
            for bad in ("/assets/ui/nope.js", "/assets/ui/../render.py", f"/api/runs/{run_id}/data/bogus"):
                err_conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                try:
                    err_conn.request("GET", bad)
                    b_resp = err_conn.getresponse()
                    self.assertEqual(b_resp.status, 404, bad)
                    b_resp.read()
                finally:
                    err_conn.close()

            # Lazy sample download route works on demand.
            conn.request("GET", "/api/samples/config")
            sm_resp = conn.getresponse()
            sm_body = sm_resp.read()
            self.assertEqual(sm_resp.status, 200)
            self.assertTrue(sm_body.startswith(b"PK"))
            self.assertIn("config-sample.xlsx", sm_resp.getheader("Content-Disposition") or "")

            # Modifying data.json invalidates manifest automatically.
            payload["MEASURES"] = {"updated": 123}
            data_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
            self.assertFalse(is_valid(wire_dir, data_path))
            conn.request("GET", f"/?run={run_id}")
            resp3 = conn.getresponse()
            html3 = resp3.read().decode("utf-8")
            self.assertEqual(resp3.status, 200)
            self.assertIn('"_pending_upgrade":true', html3)
            conn.request("GET", f"/api/runs/{run_id}/data/overview")
            ov2 = conn.getresponse()
            self.assertEqual(ov2.status, 200)
            self.assertEqual(json.loads(ov2.read().decode("utf-8"))["MEASURES"], {"updated": 123})
            self.assertTrue(is_valid(wire_dir, data_path))
            conn.request("GET", f"/?run={run_id}")
            resp4 = conn.getresponse()
            html4 = resp4.read().decode("utf-8")
            self.assertEqual(resp4.status, 200)
            self.assertIn('"updated":123', html4)

    def test_loopback_skips_gzip_while_proxied_requests_compress(self):
        with tempfile.TemporaryDirectory(prefix="fsne-w1-gzip-") as temp:
            root = Path(temp)
            store = Store(root / "runs", root / "history", start_worker=False)
            self.addCleanup(store.close)
            run = store.create("Gzip test")
            run_id = run["id"]
            run_dir = store.path(run_id)
            (run_dir / "history").mkdir()
            (run_dir / "output").mkdir()
            store.update(run_id, status="ok", report_date="2026-08-31")
            payload = _upgrade_ready_payload()
            # Make batch slice > 64 KB so gzip threshold triggers when proxied.
            payload["BATCH"] = [{"id": i, "pad": "x" * 200} for i in range(500)]
            data_path = run_dir / "data.json"
            data_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
            write_wire_cache(payload, data_path, run_dir / "wire")

            server = make_server(store, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            self.addCleanup(conn.close)

            # Direct loopback skips gzip even when client advertises Accept-Encoding: gzip.
            conn.request("GET", f"/api/runs/{run_id}/data/batch", headers={"Accept-Encoding": "gzip"})
            direct = conn.getresponse()
            direct_body = direct.read()
            self.assertEqual(direct.status, 200)
            self.assertIsNone(direct.getheader("Content-Encoding"))
            self.assertEqual(len(json.loads(direct_body)), 500)

            # Proxied request (Tailscale / X-Forwarded-For) gets gzip + Vary.
            for proxy_hdr in ({"X-Forwarded-For": "100.64.0.5"}, {"Tailscale-User-Login": "user@example.com"}):
                conn.request(
                    "GET",
                    f"/api/runs/{run_id}/data/batch",
                    headers={"Accept-Encoding": "gzip", **proxy_hdr},
                )
                proxied = conn.getresponse()
                proxied_body = proxied.read()
                self.assertEqual(proxied.status, 200)
                self.assertEqual(proxied.getheader("Content-Encoding"), "gzip")
                self.assertEqual(proxied.getheader("Vary"), "Accept-Encoding")
                self.assertEqual(len(json.loads(gzip.decompress(proxied_body))), 500)

    def test_offline_render_large_payload_uses_json_parse_and_roundtrips(self):
        payload = _upgrade_ready_payload()
        payload["BATCH"] = [{"i": i, "note": "<script>safe</script>" + "a" * 200} for i in range(600)]
        html = render(payload)
        self.assertIn('const BATCH = JSON.parse("', html)
        self.assertNotIn("<script>safe</script>", html)
        extracted = extract_legacy(html)
        self.assertEqual(extracted["BATCH"], payload["BATCH"])
        self.assertEqual(extracted["STATUS"], payload["STATUS"])
        self.assertEqual(extracted["SERIES"], payload["SERIES"])

    def test_global_filter_wire_cache_is_isolated_by_rules_hash(self):
        with tempfile.TemporaryDirectory(prefix="fsne-w1-gf-") as temp:
            root = Path(temp)
            data_path = root / "data.json"
            payload = _upgrade_ready_payload()
            data_path.write_text(json.dumps(payload), encoding="utf-8")
            base_wire = root / "wire"
            rules_a = {"town": {"mode": "include", "values": ["Dhaka"]}}
            rules_b = {"town": {"mode": "exclude", "values": ["Sylhet"]}}
            dir_base = write_wire_cache(payload, data_path, base_wire)
            dir_a = write_wire_cache(payload, data_path, base_wire, rules=rules_a)
            dir_b = write_wire_cache(payload, data_path, base_wire, rules=rules_b)
            self.assertEqual(dir_base, base_wire / "base")
            self.assertNotEqual(dir_a, dir_base)
            self.assertNotEqual(dir_a, dir_b)
            self.assertEqual(dir_a, cache_dir_for(base_wire, rules_a))
            # Rewriting base with unchanged data.json keeps sibling gf-* caches intact.
            write_wire_cache(payload, data_path, base_wire)
            self.assertTrue(is_valid(dir_base, data_path))
            self.assertTrue(is_valid(dir_a, data_path, rules_a))
            self.assertTrue(is_valid(dir_b, data_path, rules_b))
            self.assertFalse(is_valid(dir_a, data_path, rules_b))

    def test_wire_cache_swap_retries_transient_permission_error(self):
        with tempfile.TemporaryDirectory(prefix="fsne-w1-retry-") as temp:
            root = Path(temp)
            data_path = root / "data.json"
            payload = _upgrade_ready_payload()
            data_path.write_text(json.dumps(payload), encoding="utf-8")
            base_wire = root / "wire"
            write_wire_cache(payload, data_path, base_wire)
            real_rename = Path.rename
            failures = {"count": 0}

            def flaky_rename(self_path, target):
                if failures["count"] < 2:
                    failures["count"] += 1
                    raise PermissionError(13, "OneDrive sync lock")
                return real_rename(self_path, target)

            with patch.object(Path, "rename", flaky_rename), patch("ui.wire_cache.time.sleep"):
                out = write_wire_cache(payload, data_path, base_wire)
            self.assertEqual(failures["count"], 2)
            self.assertTrue(is_valid(out, data_path))

    def test_ensure_packages_compiles_bytecode_and_external_pycache_works_under_dash_B(self):
        with tempfile.TemporaryDirectory(prefix="fsne-w1-pyc-") as temp:
            root = Path(temp)
            lock_file = root / "uv.lock"
            lock_file.write_text("version = 1\n", encoding="utf-8")
            packages = root / ".fsne-packages"
            seen_pip_cmd: list[str] = []

            def fake_run(spec, **kwargs):
                if spec.argv[1] == "export":
                    Path(spec.argv[spec.argv.index("--output-file") + 1]).write_text("demo==1.0\n", encoding="utf-8")
                elif spec.argv[1] == "pip":
                    seen_pip_cmd.extend(spec.argv)
                return ChildResult(0)

            with patch("start.shutil.which", return_value="/usr/bin/uv"):
                start.ensure_packages(lock_file, packages, python_version="3.14", child_owner=SimpleNamespace(run=fake_run))
            self.assertIn("--compile-bytecode", seen_pip_cmd)

            # Verify -B + enable_bytecode_cache writes .pyc outside the source dir.
            pkg_dir = root / "src_mod"
            pkg_dir.mkdir()
            (pkg_dir / "tiny_mod.py").write_text("VALUE = 42\n", encoding="utf-8")
            state_dir = root / "state"
            probe = (
                "import sys\n"
                "from pathlib import Path\n"
                f"sys.path.insert(0, {str(ROOT)!r})\n"
                f"sys.path.insert(0, {str(pkg_dir)!r})\n"
                "from desktop.instance import enable_bytecode_cache\n"
                f"enable_bytecode_cache(Path({str(state_dir)!r}))\n"
                "import tiny_mod\n"
                "assert tiny_mod.VALUE == 42\n"
            )
            res = subprocess.run(
                [sys.executable, "-B", "-c", probe],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse((pkg_dir / "__pycache__").exists())
            pycs = list((state_dir / "pycache").rglob("tiny_mod*.pyc"))
            self.assertEqual(len(pycs), 1)
            self.assertEqual(enable_bytecode_cache(state_dir), state_dir / "pycache")


if __name__ == "__main__":
    unittest.main()

"""Tests for the global multi-sheet Excel (.xlsx) workbook export."""

from __future__ import annotations

import datetime as dt
import http.client
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import openpyxl
import polars as pl

from server import storage
from server.app import make_server
from server.runs import Store
from ui.export_xlsx import SHEET_NAMES, build_workbook, export_filename
from ui.render import render


def _sample_payload() -> dict:
    groups = ["< 3M", "3M - 6M", "6M - 10M", "> 10M"]
    labels = ["Jul 2026", "Aug 2026"]
    m_bdt_dhaka = [
        [[10.0, 10.0, 5.0], [100.0, 80.0, 20.0], [50.0, 10.0, 0.0], [300.0, 0.0, 0.0]],
        [[5.0, 5.0, 2.0], [90.0, 70.0, 15.0], [40.0, 5.0, 0.0], [250.0, 20.0, 4.0]],
    ]
    m_kl_dhaka = [
        [[0.1, 0.1, 0.05], [1.0, 0.8, 0.2], [0.5, 0.1, 0.0], [3.0, 0.0, 0.0]],
        [[0.05, 0.05, 0.02], [0.9, 0.7, 0.15], [0.4, 0.05, 0.0], [2.5, 0.2, 0.04]],
    ]
    m_bdt_sylhet = [
        [[0.0, 0.0, 0.0], [40.0, 40.0, 10.0], [0.0, 0.0, 0.0], [100.0, 0.0, 0.0]],
        [[0.0, 0.0, 0.0], [20.0, 20.0, 5.0], [0.0, 0.0, 0.0], [80.0, 0.0, 0.0]],
    ]
    m_kl_sylhet = [
        [[0.0, 0.0, 0.0], [0.4, 0.4, 0.1], [0.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
        [[0.0, 0.0, 0.0], [0.2, 0.2, 0.05], [0.0, 0.0, 0.0], [0.8, 0.0, 0.0]],
    ]

    def _sum_months(a, b):
        return [[[a[m][g][k] + b[m][g][k] for k in range(3)] for g in range(4)] for m in range(2)]

    move_cell = {"lm": 100.0, "o": 60.0, "n": 20.0, "r": 40.0, "rem": None,
                 "kl": {"lm": 1.0, "o": 0.6, "n": 0.2, "r": 0.4}}

    return {
        "MEASURES": {"total_closing_stock_bdt": 485.0, "exposure_bdt": 120.0, "rotation_req_bdt": 50.0, "lnd_fc_bdt": 26.0},
        "BATCH": [
            {
                "report_date": 46264, "batch_index": "dhaka1001B1", "Town": "Dhaka",
                "Brand Name": "BrandA", "parent_material_code": 101, "Material Code": 1001,
                "material_desc": "SKU 1001", "Batch code": "B1", "Expiry Date": 46500,
                "rsl_group": "3M - 6M", "rsl_days": 120,
                "total_closing_stock_kl": 0.9, "total_closing_stock_bdt": 90.0,
                "doh": 45.0, "exposure_kl": 0.7, "exposure_bdt": 70.0,
                "lnd_fc_kl": 0.15, "lnd_fc_bdt": 15.0, "exposure_bdt_%": 0.7778, "lnd_fc_bdt_%": 0.1667,
            },
        ],
        "STATUS": {
            "labels": labels,
            "groups": groups,
            "categories": ["Good stock", "Actionable"],
            "total": {
                "name": "All towns", "id": "total", "m": _sum_months(m_bdt_dhaka, m_bdt_sylhet),
                "kids": [
                    {
                        "name": "Dhaka", "id": "t0", "level": 0, "m": m_bdt_dhaka,
                        "kids": [{
                            "name": "BrandA", "id": "b0", "level": 1, "town": "Dhaka", "m": m_bdt_dhaka,
                            "kids": [{"name": "Parent 101", "id": "p0", "level": 2, "town": "Dhaka", "brand": "BrandA", "code": "101", "m": m_bdt_dhaka, "kids": []}],
                        }],
                    },
                    {
                        "name": "Sylhet", "id": "t1", "level": 0, "m": m_bdt_sylhet,
                        "kids": [{
                            "name": "BrandB", "id": "b1", "level": 1, "town": "Sylhet", "m": m_bdt_sylhet,
                            "kids": [{"name": "Parent 202", "id": "p1", "level": 2, "town": "Sylhet", "brand": "BrandB", "code": "202", "m": m_bdt_sylhet, "kids": []}],
                        }],
                    },
                ],
            },
            "total_kl": {
                "name": "All towns", "id": "total", "m": _sum_months(m_kl_dhaka, m_kl_sylhet),
                "kids": [
                    {
                        "name": "Dhaka", "id": "t0", "level": 0, "m": m_kl_dhaka,
                        "kids": [{
                            "name": "BrandA", "id": "b0", "level": 1, "town": "Dhaka", "m": m_kl_dhaka,
                            "kids": [{"name": "Parent 101", "id": "p0", "level": 2, "town": "Dhaka", "brand": "BrandA", "code": "101", "m": m_kl_dhaka, "kids": []}],
                        }],
                    },
                    {
                        "name": "Sylhet", "id": "t1", "level": 0, "m": m_kl_sylhet,
                        "kids": [{
                            "name": "BrandB", "id": "b1", "level": 1, "town": "Sylhet", "m": m_kl_sylhet,
                            "kids": [{"name": "Parent 202", "id": "p1", "level": 2, "town": "Sylhet", "brand": "BrandB", "code": "202", "m": m_kl_sylhet, "kids": []}],
                        }],
                    },
                ],
            },
            "facets": [
                {"town": "Dhaka", "brand": "BrandA", "parent": "101", "pdesc": "Parent 101", "category": "Actionable", "material": "1001", "m": m_bdt_dhaka, "m_kl": m_kl_dhaka},
                {"town": "Sylhet", "brand": "BrandB", "parent": "202", "pdesc": "Parent 202", "category": "Good stock", "material": "2002", "m": m_bdt_sylhet, "m_kl": m_kl_sylhet},
            ],
        },
        "SERIES": {
            "scope": "all-stock", "method": "batch-delta", "global_filter_version": 1, "measure_version": 4,
            "categories": ["Actionable", "Non actionable", "Incorrect stock", "Good stock", "Classification conflict", "Unclassified"],
            "labels": ["Aug"], "dates": ["2026-08-31"], "opening_date": "2026-07-31", "start": "Jul", "year": 2026,
            "groups": groups,
            "total": [[None, move_cell, None, None]],
            "brands": [{"b": "BrandA", "m": [[None, move_cell, None, None]], "p": [{"c": "101", "d": "Parent 101", "m": [[None, move_cell, None, None]]}]}],
            "materials": {"1001": {"parent": "101", "pdesc": "Parent 101"}, "2002": {"parent": "202", "pdesc": "Parent 202"}},
            "regions": {"Dhaka": "Dhaka", "Sylhet": "Sylhet"},
            "facets": [{"brand": "BrandA", "parent": "101", "mitigation": "Actionable", "pdesc": "Parent 101", "town": "Dhaka", "material": "1001", "m": [[None, move_cell, None, None]]}],
            "measures": {
                "exposure": {"available": True, "facets": [{"brand": "BrandA", "parent": "101", "mitigation": "Actionable", "pdesc": "Parent 101", "town": "Dhaka", "material": "1001", "m": [[None, move_cell, None, None]]}]},
                "lnd": {"available": True, "facets": [{"brand": "BrandA", "parent": "101", "mitigation": "Actionable", "pdesc": "Parent 101", "town": "Dhaka", "material": "1001", "m": [[None, {"lm": 30, "o": 10, "n": 5, "r": 20, "kl": {"lm": 0.3, "o": 0.1, "n": 0.05, "r": 0.2}}, None, None]]}]},
                "stock": {"available": True, "facets": [{"brand": "BrandB", "parent": "202", "mitigation": "Good stock", "pdesc": "Parent 202", "town": "Sylhet", "material": "2002", "m": [[None, None, None, move_cell]]}]},
            },
            "doh": {
                "date": "2026-08-31",
                "source_months": 12,
                "pairs": [
                    {"t": "Dhaka", "b": "BrandA", "p": "101", "rate": 2.0, "stock": {"< 3M": 0.05, "3M - 6M": 0.9, "6M - 10M": 0.4, "> 10M": 2.5}},
                    {"t": "Sylhet", "b": "BrandB", "p": "202", "rate": 0.0, "stock": {"3M - 6M": 0.2, "> 10M": 0.8}},
                ],
            },
        },
        "TRANSFER": {
            "snapshot": "2026-08-31", "policy": "v1", "reasons": {"no_room": "No spare room"},
            "scols": ["town", "code", "material", "brand", "batch", "rsl", "kl", "exp_kl", "exp_bdt", "sug", "rej", "assessment", "days", "before", "after", "checked"],
            "dcols": ["town", "qty", "room", "queue", "rate", "kl", "rsl", "older", "before", "after", "benefit"],
            "src": [
                ["Dhaka", "1001", "SKU 1001", "BrandA", "B1", 120, 0.9, 0.7, 70.0, [["Sylhet", 0.5, 0.6, 0.1, 0.3, 0.2, 200, False, 0.9, 0.4, 0.5]], {}, "before_expiry", 120, 0.7, 0.2, 1],
                ["Sylhet", "2002", "SKU 2002", "BrandB", "B2", 140, 0.2, 0.2, 20.0, [], {"no_room": 2}, "before_expiry", 140, 0.2, 0.2, 2],
            ],
        },
        "SALESPUSH": {
            "snapshot": "2026-08-31", "policy": "v1", "rate_basis": "12m", "deadline_kind": "expiry",
            "deadline_days": 90, "deadline_date": "2026-11-29", "hist_caveats": "caveat",
            "max_uplift": 5.0, "tolerance": 0.01,
            "scenarios": [{"id": "base", "mult": 1.0, "delay": 0, "duration": None}, {"id": "push_2x", "mult": 2.0, "delay": 7, "duration": 60}],
            "cols": ["town", "code", "material", "brand", "batches", "kl", "week", "simple", "total", "incr", "uplift", "solver", "review", "reasons", "resid", "sales", "hcmp", "peak", "recent", "win", "obs", "gap", "rmo", "adj", "amb", "pkm"],
            "rows": [
                ["Dhaka", "1001", "SKU 1001", "BrandA", 1, 0.9, 0.05, 0.07, 0.08, 0.03, 1.6, "solved", "supported_assumptions", "", [0.25, 0.0], [0.65, 0.9], "within_observed_range", 0.1, 0.06, 12, 12, 0, 3, 0, 0, "2026-05"],
            ],
        },
        "NOTACTIONABLES": {
            "cols": ["batch_index", "brand", "parent", "pdesc", "material", "mdesc", "town", "batch", "rsl", "days", "stock_bdt", "stock_kl", "status", "plan"],
            "groups": groups,
            "months": [
                {"date": "2026-08-31", "label": "Aug 2026", "rows": [["sylhet2002B2", "BrandB", "202", "Parent 202", "2002", "SKU 2002", "Sylhet", "B2", "3M - 6M", 140, 20.0, 0.2, "Not actionable", "Hold"]]},
            ],
        },
        "ACTIONPLANS": {
            "rescue": {
                "page": {"key": "rescue", "label": "3M–6M"}, "date": "2026-08-31", "lm_date": "2026-07-31", "lm_label": "Jul 2026",
                "cols": ["batch_index", "brand", "parent", "pdesc", "town", "material", "mdesc", "batch", "rsl", "exp_kl", "exp_bdt", "lnd_kl", "lnd_bdt", "cs", "plan", "status", "has_plan", "current_plan", "current_status", "current_has_plan"],
                "rows": [
                    ["dhaka1001B1", "BrandA", "101", "Parent 101", "Dhaka", "1001", "SKU 1001", "B1", 120, 0.7, 70.0, 0.15, 15.0, 12.5, None, None, False, "Sales push", "Actionable", True],
                    ["dhaka1001B3", "BrandA", "101", "Parent 101", "Dhaka", "1001", "SKU 1001", "B3", 130, 0.2, 20.0, 0.05, 5.0, 3.0, "Existing LM plan", "Actionable", True, "Existing LM plan", "Actionable", True],
                ],
                "trend": [], "outcomes": {"window": [], "rows": []}, "filter_trend": [], "filter_outcomes": [],
            },
            "rebalance": {
                "page": {"key": "rebalance", "label": "6M–10M"}, "date": "2026-08-31", "lm_date": "2026-07-31", "lm_label": "Jul 2026",
                "cols": ["batch_index", "brand", "parent", "pdesc", "town", "material", "mdesc", "batch", "rsl", "exp_kl", "exp_bdt", "lnd_kl", "lnd_bdt", "cs", "plan", "status", "has_plan", "current_plan", "current_status", "current_has_plan"],
                "rows": [],
                "trend": [], "outcomes": {"window": [], "rows": []}, "filter_trend": [], "filter_outcomes": [],
            },
            "loading-watch": {
                "page": {"key": "loading-watch", "label": ">10M"}, "date": "2026-08-31", "lm_date": "2026-07-31", "lm_label": "Jul 2026",
                "cols": ["batch_index", "brand", "parent", "pdesc", "town", "material", "mdesc", "batch", "rsl", "exp_kl", "exp_bdt", "lnd_kl", "lnd_bdt", "cs", "plan", "status", "has_plan", "rot_kl", "rot_bdt", "current_plan", "current_status", "current_has_plan"],
                "rows": [
                    ["dhaka1001B9", "BrandA", "101", "Parent 101", "Dhaka", "1001", "SKU 1001", "B9", 400, 0.2, 20.0, 0.04, 4.0, 4.0, None, None, False, 0.1, 10.0, None, None, False],
                ],
                "trend": [], "outcomes": {"window": [], "rows": []}, "filter_trend": [], "filter_outcomes": [],
            },
        },
    }


def _assert_report_sheets(case, workbook):
    case.assertEqual(tuple(sheet.title for sheet in workbook if sheet.sheet_state == 'visible'), SHEET_NAMES)
    for omitted in ('inventory-evolution', 'transfer-candidates', 'sales-push'):
        case.assertNotIn(omitted, workbook.sheetnames)


def _pivot(sheet: Any):
    # The openpyxl stubs omit the collection used by its PivotTable reader.
    pivot, = sheet._pivots
    return pivot


def _pivot_rows(sheet):
    pivot = _pivot(sheet)
    headers, *rows = [[cell.value for cell in row] for row in sheet[pivot.location.ref]]
    return {row[0]: dict(zip(headers[1:], row[1:], strict=True)) for row in rows}


class GlobalExportWorkbookTests(unittest.TestCase):
    def test_build_workbook_emits_report_sheets_with_dashboard_pivots(self):
        payload = _sample_payload()
        batch_frame = pl.DataFrame({
            "report_date": [46264, 46264],
            "batch_index": ["dhaka1001B1", "sylhet2002B2"],
            "Town": ["Dhaka", "Sylhet"],
            "Brand Name": ["BrandA", "BrandB"],
            "Material Code": [1001, 2002],
            "Expiry Date": [46500, 46520],
            "total_closing_stock_bdt": [90.0, 120.0],
            "total_closing_stock_kl": [0.9, 1.2],
            "exposure_bdt_%": [0.75, 0.25],
        })
        plan_notes = {
            json.dumps(["rescue", "brand", "BrandA", None, None]): {
                "page": "rescue", "scope": "brand", "brand": "BrandA", "material": None, "town": None,
                "categories": ["Sales push"], "remarks": "brand note",
            },
            json.dumps(["rescue", "town", "BrandA", "1001", "Dhaka"]): {
                "page": "rescue", "scope": "town", "brand": "BrandA", "material": "1001", "town": "Dhaka",
                "categories": ["Stock rotation"], "remarks": "town note",
            },
        }
        meta = {"id": "RUN-0001", "label": "Aug close", "report_date": "2026-08-31", "plan_state": "plan_uploaded", "plan_upload": {"filename": "p.xlsx"}}

        payload['SERIES']['measures']['exposure']['missing_rows'] = {'bdt': 0, 'kl': 2}
        raw = build_workbook(
            payload,
            batch_frame=batch_frame,
            meta=meta,
            global_filters={"town": {"mode": "exclude", "values": ["Barisal"]}},
            plan_notes=plan_notes,
        )
        book = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
        _assert_report_sheets(self, book)

        # Overview metadata & monthly summary
        ov = book["Overview"]
        ov_values = list(ov.iter_rows(values_only=True))
        self.assertEqual(ov_values[1][1], "RUN-0001 · Aug close")
        self.assertEqual(ov_values[4][1], "Exclude Barisal")
        self.assertTrue(any(r[0] == "Aug 2026" and r[1] == 485.0 for r in ov_values))

        # total-batch-wise uses full parquet sorted by stock_bdt descending with real dates
        bw = list(book["total-batch-wise"].iter_rows(values_only=True))
        self.assertEqual(len(bw), 3)  # header + 2 rows
        self.assertEqual(bw[1][1], "sylhet2002B2")
        self.assertEqual(bw[1][0], dt.datetime(2026, 8, 30, 0, 0))

        for name, expected_rows, expected_measure in [
            ('total-stock-movement', ['Brand', 'Parent', 'Town'], 'Exposure'),
            ('town-status', ['Town', 'Brand', 'Parent'], 'Stock'),
            ('brand-status', ['Brand', 'Town', 'Parent'], 'Stock'),
        ]:
            sheet = book[name]
            pivot = _pivot(sheet)
            fields = pivot.cache.cacheFields
            self.assertEqual([fields[f.x].name for f in pivot.rowFields], expected_rows)
            self.assertEqual([fields[f.fld].name for f in pivot.pageFields][:2], ['Measure', 'Unit'])
            measure = pivot.pageFields[0]
            cache_index = pivot.pivotFields[measure.fld].items[measure.item].x
            self.assertEqual(fields[measure.fld].sharedItems._fields[cache_index].v, expected_measure)
            self.assertFalse(pivot.pivotFields[pivot.rowFields[0].x].items[0].sd)
            self.assertEqual(book[pivot.cache.cacheSource.worksheetSource.sheet].sheet_state, 'hidden')

        mv = book['total-stock-movement']
        total = _pivot_rows(mv)['Grand Total']
        self.assertEqual(total['Jul opening'], 100)
        self.assertEqual(total['Net reduction'], 40)
        self.assertEqual(total['Aug closing'], 80)
        self.assertAlmostEqual(total['Net change %'], -0.2)
        self.assertAlmostEqual(total['Avg reduction %'], 0.4)
        source = book['_Movement data']
        headers, *records = source.values
        self.assertEqual({str(row[0]) for row in records}, {'Exposure', 'LND FC', 'Total stock'})
        kl = dict(zip(headers, next(row for row in records if row[:2] == ('Exposure', 'KL')), strict=True))
        self.assertEqual(kl['Missing saved values'], 1)
        self.assertEqual(kl['Latest closing'], 0.8)
        self.assertIsNone(kl['Carried amount'])

        ts, bs = (_pivot_rows(book[name]) for name in ('town-status', 'brand-status'))
        self.assertEqual(list(ts), ['Dhaka', 'Sylhet', 'Grand Total'])
        self.assertEqual(list(bs), ['BrandA', 'BrandB', 'Grand Total'])
        self.assertEqual(ts['Dhaka']['Total'], 385)
        self.assertAlmostEqual(ts['Dhaka']['DOH (days)'], 3.85 / 2.0 * 30)
        self.assertEqual(ts['Sylhet']['DOH (days)'], -1)  # Number format displays ∞.
        self.assertAlmostEqual(bs['Grand Total']['DOH (days)'], (3.85 + 1.0) / 2.0 * 30)
        self.assertEqual(ts['Grand Total']['Total'], 485)
        self.assertEqual(ts['Grand Total'], bs['Grand Total'])
        self.assertEqual(_pivot(book['town-status']).cacheId, _pivot(book['brand-status']).cacheId)

        # not-actionables includes report_date + month_label + row values
        na = list(book["not-actionables"].iter_rows(values_only=True))
        self.assertEqual(len(na), 2)
        self.assertEqual(na[1][1], "Aug 2026")
        self.assertEqual(na[1][2], "sylhet2002B2")

        # rescue applies nearest-scope draft note (town > brand) only to uncovered batches & includes accepted plan
        rc = list(book["rescue"].iter_rows(values_only=True))
        hdr = rc[0]
        b1 = next(r for r in rc[1:] if r[1] == "dhaka1001B1")
        b3 = next(r for r in rc[1:] if r[1] == "dhaka1001B3")
        self.assertEqual(b1[hdr.index("action_plan")], "Sales push")
        self.assertEqual(b1[hdr.index("new_plan_scope")], "town")
        self.assertIn('town note', str(b1[hdr.index('new_action_plan')]))
        self.assertIsNone(b3[hdr.index("new_plan_scope")])  # already had LM plan

        # loading-watch includes rotation_req columns
        lw = list(book["loading-watch"].iter_rows(values_only=True))
        self.assertIn("rotation_req_kl", lw[0])
        self.assertIn("rotation_req_bdt", lw[0])

    def test_export_filename_sanitizes_run_and_sample(self):
        self.assertEqual(export_filename({"id": "RUN-0007", "report_date": "2026-08-31"}, {}), "fsne-reports-RUN-0007-2026-08-31.xlsx")
        self.assertEqual(export_filename(None, {"SERIES": {"dates": ["2026-08-31"]}}), "fsne-reports-sample-2026-08-31.xlsx")


class GlobalExportHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.runs_dir = self.root / "runs"
        self.hist_dir = self.root / "history"
        self.runs_dir.mkdir()
        self.hist_dir.mkdir()
        self.settings_patch = mock.patch.object(storage, "settings_path", return_value=self.root / "settings.json")
        self.settings_patch.start()
        self.store = Store(self.runs_dir, self.hist_dir)
        self.server = make_server(self.store, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.settings_patch.stop()
        self.tmp.cleanup()

    def _get(self, path: str) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            body = resp.read()
            headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, headers, body
        finally:
            conn.close()

    def test_run_export_endpoint_serves_scoped_workbook(self):
        run_id = "RUN-0001"
        run_dir = self.runs_dir / run_id
        (run_dir / "output").mkdir(parents=True)
        (run_dir / "history").mkdir(parents=True)
        (run_dir / "input").mkdir(parents=True)

        payload = _sample_payload()
        (run_dir / "data.json").write_text(json.dumps(payload), encoding="utf-8")
        (run_dir / "meta.json").write_text(json.dumps({
            "id": run_id, "label": "Aug Close", "status": "ok", "report_date": "2026-08-31",
            "run_date": "2026-08-31", "plan_state": "provisional", "created": "2026-08-31T00:00:00Z",
        }), encoding="utf-8")
        pl.DataFrame({
            "report_date": [46264, 46264],
            "batch_index": ["dhaka1001B1", "sylhet2002B2"],
            "Town": ["Dhaka", "Sylhet"],
            "Brand Name": ["BrandA", "BrandB"],
            "Material Code": [1001, 2002],
            "Expiry Date": [46500, 46520],
            "total_closing_stock_bdt": [90.0, 20.0],
            "total_closing_stock_kl": [0.9, 0.2],
        }).write_parquet(run_dir / "output/inferred_report.parquet")

        # Apply a global filter and verify the exported workbook respects it.
        storage.save_global_filters({"town": {"mode": "include", "values": ["Dhaka"]}})

        status, headers, body = self._get(f"/api/runs/{run_id}/export.xlsx")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn("fsne-reports-RUN-0001-2026-08-31.xlsx", headers["content-disposition"])

        book = openpyxl.load_workbook(io.BytesIO(body), data_only=True)
        _assert_report_sheets(self, book)

        bw = list(book["total-batch-wise"].iter_rows(values_only=True))
        self.assertEqual([r[2] for r in bw[1:]], ["Dhaka"])

        self.assertEqual(list(_pivot_rows(book['town-status'])), ['Dhaka', 'Grand Total'])
        self.assertEqual(list(_pivot_rows(book['brand-status'])), ['BrandA', 'Grand Total'])
        self.assertEqual(_pivot_rows(book['town-status'])['Grand Total']['Total'], 385)

        ov = list(book["Overview"].iter_rows(values_only=True))
        self.assertEqual(ov[4][1], "Only Dhaka")
        self.assertTrue(any(r[0] == 'Plan outcome availability' and 'unavailable' in str(r[1]) for r in ov))

    def test_unready_run_export_returns_400_and_template_embeds_controls(self):
        draft = self.store.create("Draft run")
        status, _, body = self._get(f"/api/runs/{draft['id']}/export.xlsx")
        self.assertEqual(status, 400)
        self.assertIn("no results", json.loads(body)["error"].lower())

        html = render()
        self.assertNotIn('id="exportAllBtn"', html)
        self.assertIn('id="navExportAll"', html)
        self.assertNotIn("<!--SCRIPT:GLOBAL_EXPORT-->", html)

        status_js, _, body_js = self._get("/assets/ui/global_export.js")
        self.assertEqual(status_js, 200)
        self.assertIn(b"export.xlsx", body_js)


if __name__ == "__main__":
    unittest.main()

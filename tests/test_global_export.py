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
    for omitted in ('inventory-evolution', 'transfer-candidates', 'sales-push', 'rescue', 'rebalance', 'loading-watch'):
        case.assertNotIn(omitted, workbook.sheetnames)


def _pivots(sheet: Any) -> list[Any]:
    # The openpyxl stubs omit the collection used by its PivotTable reader.
    return list(sheet._pivots)


def _pivot(sheet: Any):
    pivot, = _pivots(sheet)
    return pivot


def _pivot_rows(sheet):
    pivot = _pivot(sheet)
    headers, *rows = [[cell.value for cell in row] for row in sheet[pivot.location.ref]]
    return {row[0]: dict(zip(headers[1:], row[1:], strict=True)) for row in rows}


def _cache_records(raw: bytes, cache_id: int) -> list[dict[str, Any]]:
    import zipfile

    from openpyxl.xml import functions as ET

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        defn = ET.fromstring(zf.read(f'xl/pivotCache/pivotCacheDefinition{cache_id}.xml'))
        recs = ET.fromstring(zf.read(f'xl/pivotCache/pivotCacheRecords{cache_id}.xml'))
    ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    fields = []
    shared: list[list[str] | None] = []
    for cf in defn.find(f'{ns}cacheFields') or ():
        if cf.attrib.get('databaseField') == '0':
            continue
        fields.append(cf.attrib['name'])
        si = cf.find(f'{ns}sharedItems')
        items = [el.attrib['v'] for el in (si or ()) if el.tag == f'{ns}s']
        shared.append(items if items else None)
    out = []
    for r in recs:
        row: dict[str, Any] = {}
        for i, el in enumerate(r):
            tag = el.tag.rsplit('}', 1)[-1]
            if tag == 'x':
                row[fields[i]] = shared[i][int(el.attrib['v'])]  # type: ignore[index]
            elif tag == 'n':
                v = float(el.attrib['v'])
                row[fields[i]] = int(v) if v.is_integer() else v
            else:
                row[fields[i]] = None
        out.append(row)
    return out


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
        meta = {"id": "RUN-0001", "label": "Aug close", "report_date": "2026-08-31", "plan_state": "plan_uploaded", "plan_upload": {"filename": "p.xlsx"}}

        payload['SERIES']['measures']['exposure']['missing_rows'] = {'bdt': 5, 'kl': 2}
        raw = build_workbook(
            payload,
            batch_frame=batch_frame,
            meta=meta,
            global_filters={"town": {"mode": "exclude", "values": ["Barisal"]}},
        )
        book = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
        _assert_report_sheets(self, book)

        # Overview metadata & monthly summary
        ov = book["Overview"]
        ov_values = list(ov.iter_rows(values_only=True))
        self.assertEqual(ov_values[1][1], "RUN-0001 · Aug close")
        self.assertEqual(ov_values[4][1], "Exclude Barisal")
        self.assertTrue(any(r[0] == "Exposure (BDT)" and "5 rows missing" in str(r[1]) for r in ov_values))
        self.assertTrue(any(r[0] == "Aug 2026" and r[1] == 485.0 for r in ov_values))

        # total-batch-wise uses full parquet sorted by stock_bdt descending with real dates
        bw = list(book["total-batch-wise"].iter_rows(values_only=True))
        self.assertEqual(len(bw), 3)  # header + 2 rows
        self.assertEqual(bw[1][1], "sylhet2002B2")
        self.assertEqual(bw[1][0], dt.datetime(2026, 8, 30, 0, 0))

        self.assertEqual(tuple(book.sheetnames), SHEET_NAMES)
        for name, expected_rows, expected_pages, expected_first in [
            ('total-stock-movement', ['Brand', 'Parent'], ['Measure', 'Unit', 'Cohort'], 'Exposure'),
            ('town-status', ['Town', 'Brand', 'Parent'], ['Measure', 'Unit'], 'Stock'),
            ('brand-status', ['Brand', 'Town', 'Parent'], ['Measure', 'Unit'], 'Stock'),
            ('not-actionables', ['Brand', 'Parent', 'Town', 'Batch'], ['Month', 'Unit', 'RSL', 'Action-plan remarks'], 'Aug 2026'),
        ]:
            sheet = book[name]
            pivot = _pivot(sheet)
            fields = pivot.cache.cacheFields
            self.assertEqual([fields[f.x].name for f in pivot.rowFields], expected_rows)
            self.assertEqual([fields[f.fld].name for f in pivot.pageFields], expected_pages)
            first_page = pivot.pageFields[0]
            cache_index = pivot.pivotFields[first_page.fld].items[first_page.item].x
            self.assertEqual(fields[first_page.fld].sharedItems._fields[cache_index].v, expected_first)
            self.assertFalse(pivot.pivotFields[pivot.rowFields[0].x].items[0].sd)
            self.assertTrue(pivot.cache.saveData)

        # Missing saved values in the window never blank movement comparisons or breakdown figures.
        mv = book['total-stock-movement']
        total = _pivot_rows(mv)['Grand Total']
        self.assertEqual(total['Jul opening'], 100)
        self.assertEqual(total['Net reduction'], 40)
        self.assertEqual(total['Carried over'], 60)
        self.assertEqual(total['Increase'], 20)
        self.assertEqual(total['Aug closing'], 80)
        self.assertAlmostEqual(total['Net change %'], -0.2)
        self.assertAlmostEqual(total['Avg reduction %'], 0.4)
        mv_records = _cache_records(raw, _pivot(mv).cacheId)
        self.assertNotIn('Missing saved values', mv_records[0])
        self.assertEqual({r['Measure'] for r in mv_records}, {'Exposure', 'LND FC', 'Total stock'})
        kl = next(r for r in mv_records if r['Measure'] == 'Exposure' and r['Unit'] == 'KL')
        self.assertEqual(kl['Latest closing'], 0.8)
        self.assertEqual(kl['Carried amount'], 0.6)
        self.assertEqual(kl['Increased amount'], 0.2)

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

        # not-actionables is a PivotTable matching the app hierarchy, filters and totals.
        na_sheet = book['not-actionables']
        na_pivot = _pivot(na_sheet)
        self.assertIsNone(na_pivot.pageFields[2].item)  # RSL defaults to (All)
        self.assertIsNone(na_pivot.pageFields[3].item)  # Action-plan remarks defaults to (All)
        self.assertEqual(na_sheet['B5'].value, '(All)')
        self.assertEqual(na_sheet['B6'].value, '(All)')
        na_rows = _pivot_rows(na_sheet)
        self.assertEqual(list(na_rows), ['BrandB', 'Grand Total'])
        self.assertEqual(na_rows['BrandB']['Stock'], 20.0)
        self.assertEqual(na_rows['BrandB']['Batches'], 1)
        self.assertEqual(na_rows['Grand Total']['Stock'], 20.0)
        self.assertEqual(na_rows['Grand Total']['Batches'], 1)
        na_records = _cache_records(raw, na_pivot.cacheId)
        na_kl = next(r for r in na_records if r['Unit'] == 'KL')
        self.assertEqual(na_kl['Month'], 'Aug 2026')
        self.assertEqual(na_kl['RSL'], '3M - 6M')
        self.assertEqual(na_kl['Action-plan remarks'], 'Hold')
        self.assertIn('B2', na_kl['Batch'])
        self.assertIn('SKU 2002', na_kl['Batch'])
        self.assertEqual(na_kl['Stock'], 0.2)
        self.assertEqual(na_kl['Batches'], 1)

    def test_movement_keeps_all_period_comparisons_when_missing_rows_exist(self):
        payload = _sample_payload()
        m1 = {"lm": 200.0, "o": 150.0, "n": 10.0, "r": 50.0, "rem": None,
              "kl": {"lm": 2.0, "o": 1.5, "n": 0.1, "r": 0.5}}
        m2 = {"lm": 160.0, "o": 100.0, "n": 20.0, "r": 60.0, "rem": None,
              "kl": {"lm": 1.6, "o": 1.0, "n": 0.2, "r": 0.6}}
        payload['SERIES'].update({
            'labels': ['Jul', 'Aug'],
            'dates': ['2026-07-31', '2026-08-31'],
            'opening_date': '2026-06-30',
            'start': 'Jun',
        })
        payload['SERIES']['measures']['exposure'] = {
            'available': True,
            'missing_rows': {'bdt': 1935, 'kl': 0},
            'facets': [{
                'brand': 'BrandA', 'parent': '101', 'mitigation': 'Actionable',
                'pdesc': 'Parent 101', 'town': 'Dhaka', 'material': '1001',
                'm': [[None, m1, None, None], [None, m2, None, None]],
            }],
        }
        book = openpyxl.load_workbook(io.BytesIO(build_workbook(payload)), data_only=True)
        mv = book['total-stock-movement']
        rows = _pivot_rows(mv)
        brand = rows['BrandA']
        self.assertAlmostEqual(brand['Jul net change %'], -0.2)
        self.assertEqual(brand['Jul opening'], 160.0)
        self.assertEqual(brand['Net reduction'], 60.0)
        self.assertEqual(brand['Carried over'], 100.0)
        self.assertEqual(brand['Increase'], 20.0)
        self.assertEqual(brand['Aug closing'], 120.0)
        self.assertAlmostEqual(brand['Net change %'], -0.25)
        self.assertEqual(brand['Jun opening'], 200.0)
        self.assertAlmostEqual(brand['Avg reduction %'], 110.0 / 360.0)
        formulas = [f.formula for f in _pivot(mv).cache.cacheFields if f.formula]
        self.assertTrue(formulas)
        self.assertFalse(any('Missing saved values' in f for f in formulas))

    def test_not_actionables_pivot_handles_empty_latest_month_and_empty_cohort(self):
        payload = _sample_payload()
        payload['NOTACTIONABLES']['months'] = [
            {"date": "2026-07-31", "label": "Jul 2026", "rows": [
                ["dhaka1001B1", "BrandA", "101", "Parent 101", "1001", "SKU 1001", "Dhaka", "B1", "< 3M", 40, 50.0, 0.5, "Not actionable", None],
            ]},
            {"date": "2026-08-31", "label": "Aug 2026", "rows": []},
        ]
        raw_na = build_workbook(payload)
        book = openpyxl.load_workbook(io.BytesIO(raw_na), data_only=True)
        na_sheet = book['not-actionables']
        self.assertEqual(na_sheet['A1'].value, 'Not actionables · Jul 2026')
        self.assertEqual(na_sheet['B3'].value, 'Jul 2026')
        self.assertEqual(_pivot_rows(na_sheet)['BrandA']['Stock'], 50.0)
        na_records = _cache_records(raw_na, _pivot(na_sheet).cacheId)
        self.assertEqual(na_records[0]['Action-plan remarks'], 'No remarks')

        payload['NOTACTIONABLES']['months'] = [{"date": "2026-08-31", "label": "Aug 2026", "rows": []}]
        empty_book = openpyxl.load_workbook(io.BytesIO(build_workbook(payload)), data_only=True)
        empty_na = empty_book['not-actionables']
        self.assertEqual(len(_pivots(empty_na)), 0)
        self.assertIn('Not actionable', empty_na['A2'].value)

    def test_packed_wire_cache_matches_canonical_workbook(self):
        from ui.export_xlsx import load_payload_from_cache
        from ui.wire_cache import write_wire_cache

        payload = _sample_payload()
        payload['STATUS']['facets'][0]['coverage'] = {'bdt': {'missing': 0}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / 'data.json'
            marker.write_text('{}', encoding='utf-8')
            cache_dir = write_wire_cache(payload, marker, root / 'wire')
            packed = load_payload_from_cache(cache_dir)
            self.assertEqual(packed['STATUS'].get('_v'), 2)
            self.assertNotIn('facet_coverage', packed['STATUS'])
            self.assertEqual(packed['SERIES']['measures']['exposure'].get('_v'), 2)
            canonical_book = openpyxl.load_workbook(io.BytesIO(build_workbook(payload)), data_only=True)
            packed_book = openpyxl.load_workbook(io.BytesIO(build_workbook(packed)), data_only=True)
            for name in ('total-stock-movement', 'town-status', 'brand-status', 'not-actionables'):
                self.assertEqual(_pivot_rows(packed_book[name]), _pivot_rows(canonical_book[name]))
            self.assertEqual(
                list(packed_book['Overview'].iter_rows(values_only=True)),
                list(canonical_book['Overview'].iter_rows(values_only=True)),
            )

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
        self.assertEqual(len(_pivots(book['not-actionables'])), 0)  # Sylhet filtered out by Only Dhaka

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

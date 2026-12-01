"""Real workbook/Parquet comparisons at the read-only diagnostic boundary."""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

import polars as pl

from server.history_inspector import catalog, compare, explore
from server.runs import RunError
from ui.render import render


class HistoryInspectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.excel = self.root / "2026_09_21.xlsx"
        self.frame = pl.DataFrame({
            "batch_index": ["uttara736293BA0626-220-163", "uttara736293BA0726-220-163", "dhaka1"],
            "Town": ["Uttara", "Uttara", "Dhaka"],
            "Material Code": ["736293", "736293", "000123"],
            "parent_material_code": ["706088", "706088", "100"],
            "report_date": ["2026-08-30 00:00:00"] * 3,
            "total_closing_stock_kl": ["2.5", "0.5", "1"],
            "exposure_bdt": ["100.00", "50", "0"],
            "action_plan": [None, "Check shipment ", "<script>alert(1)</script>"],
        })
        self.frame.write_excel(self.excel)
        self.frame.write_parquet(self.excel.with_suffix(".parquet"))

    def hashes(self):
        return {p.relative_to(self.root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.root.rglob("*") if p.is_file()}

    def test_match_fingerprints_schema_report_dates_and_no_writes(self):
        before = self.hashes()
        data = compare(self.root, self.excel.name)
        self.assertEqual(data["status"], "match")
        self.assertEqual(data["changed_cells"], 0)
        self.assertEqual(data["parquet"]["content_sha256"], data["excel"]["content_sha256"])
        self.assertNotEqual(data["parquet"]["file_sha256"], data["excel"]["file_sha256"])
        self.assertEqual(data["parquet"]["report_dates"], ["2026-08-30"])
        self.assertEqual(before, self.hashes())

    def test_row_column_order_and_numeric_spelling_do_not_change_content(self):
        self.frame.reverse().select(self.frame.columns[::-1]).with_columns(
            pl.col("total_closing_stock_kl").cast(pl.Float64),
            pl.lit("2026-08-30").alias("report_date"),
        ).write_parquet(self.excel.with_suffix(".parquet"))
        data = compare(self.root, self.excel.name)
        self.assertEqual(data["status"], "match")
        self.assertFalse(data["row_order_matches"])
        self.assertFalse(data["same_schema"])
        self.assertEqual(data["changed_cells"], 0)

    def test_changes_analytics_search_paging_and_scope(self):
        self.frame.with_columns(
            pl.when(pl.col("Town") == "Uttara").then(pl.lit("200")).otherwise(pl.col("exposure_bdt")).alias("exposure_bdt")
        ).write_parquet(self.excel.with_suffix(".parquet"))
        data = compare(self.root, self.excel.name, limit=1)
        self.assertEqual(data["status"], "different")
        self.assertEqual(data["changed_cells"], 2)
        self.assertEqual(data["changed_batches"], 2)
        self.assertEqual(data["differences"]["total"], 2)
        self.assertEqual(len(data["differences"]["rows"]), 1)
        stat = data["column_differences"][0]
        self.assertEqual(stat["column"], "exposure_bdt")
        self.assertEqual(stat["total_delta"], "250")
        page = compare(self.root, self.excel.name, offset=1, limit=1)
        self.assertNotEqual(data["differences"]["rows"], page["differences"]["rows"])
        scoped = compare(self.root, self.excel.name, town="Dhaka", sku="100")
        self.assertTrue(scoped["scope_match"])
        self.assertFalse(scoped["same_content"])
        self.assertEqual(scoped["matched_batches"], 1)
        search = compare(self.root, self.excel.name, query="Uttara BA0626")
        self.assertEqual(search["changed_cells"], 2)  # Search pages details, not analytics.
        self.assertEqual(search["differences"]["total"], 1)

    def test_missing_keys_and_columns_are_reported_separately(self):
        self.frame.slice(1).with_columns(pl.lit("new").alias("extra")).drop("action_plan").write_parquet(self.excel.with_suffix(".parquet"))
        data = compare(self.root, self.excel.name)
        self.assertEqual(data["status"], "different")
        self.assertEqual(data["excel_only_count"], 1)
        self.assertEqual(data["parquet_only_count"], 0)
        self.assertEqual(data["excel_only_columns"], ["action_plan"])
        self.assertEqual(data["parquet_only_columns"], ["extra"])
        self.assertEqual(data["missing_batches"]["rows"][0]["source"], "Excel only")
        self.frame.with_columns(pl.lit("newbatch").alias("batch_index")).head(1).write_parquet(self.excel.with_suffix(".parquet"))
        data = compare(self.root, self.excel.name)
        self.assertEqual((data["excel_only_count"], data["parquet_only_count"]), (3, 1))

    def test_duplicate_blank_or_missing_keys_never_claim_a_match(self):
        for frame in (self.frame.with_columns(pl.lit("duplicate").alias("batch_index")),
                      self.frame.with_columns(pl.lit(None, dtype=pl.String).alias("batch_index")),
                      self.frame.drop("batch_index")):
            frame.write_parquet(self.excel.with_suffix(".parquet"))
            data = compare(self.root, self.excel.name)
            self.assertEqual(data["status"], "invalid_keys")
            self.assertNotIn("matched_batches", data)

    def test_free_text_nulls_and_identifier_zeroes_are_not_normalized(self):
        altered = self.frame.with_columns(
            pl.col("action_plan").fill_null("").str.strip_chars(),
            pl.col("Material Code").str.strip_chars_start("0"),
        )
        altered.write_parquet(self.excel.with_suffix(".parquet"))
        data = compare(self.root, self.excel.name)
        self.assertEqual(data["status"], "different")
        self.assertEqual(data["changed_cells"], 3)

    def test_missing_counterpart_and_corrupt_file_do_not_trigger_repair(self):
        self.excel.with_suffix(".parquet").unlink()
        self.assertEqual(compare(self.root, self.excel.name)["status"], "missing_parquet")
        self.assertFalse(self.excel.with_suffix(".parquet").exists())
        self.frame.write_parquet(self.root / "only.parquet")
        self.assertEqual(compare(self.root, "only.parquet")["status"], "missing_excel")
        self.excel.with_suffix(".parquet").write_bytes(b"broken")
        data = compare(self.root, self.excel.name)
        self.assertEqual(data["status"], "unreadable_parquet")
        self.assertEqual(data["parquet_file_sha256"], hashlib.sha256(b"broken").hexdigest())
        self.assertTrue(data["excel_file_sha256"])
        self.excel.write_bytes(b"not a workbook")
        with self.assertRaisesRegex(RunError, "Could not read"):
            compare(self.root, self.excel.name)

    def test_catalog_covers_nested_pairs_and_parquet_only_without_parsing(self):
        nested = self.root / "nested"
        nested.mkdir()
        (nested / "bad.parquet").write_bytes(b"invalid")
        (self.root / "~$temporary.xlsx").write_bytes(b"ignored")
        before = self.hashes()
        listing = catalog(self.root)
        self.assertEqual([r["id"] for r in listing["records"]], [self.excel.name, "nested/bad.parquet"])
        self.assertEqual(listing["records"][0]["loaded_format"], "Parquet")
        self.assertEqual(listing["records"][1]["excel"], False)
        self.assertEqual(before, self.hashes())

    def test_explorer_searches_all_columns_and_pages_with_schema(self):
        before = self.hashes()
        data = explore(self.root, self.excel.name, query="uttara 736293", limit=1)
        self.assertEqual(data["total"], 2)
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual(data["file"]["rows"], 3)
        self.assertEqual(data["file"]["schema"][0]["name"], "batch_index")
        page = explore(self.root, self.excel.name, town="Uttara", sku="706088", offset=1, limit=1, columns=["batch_index"])
        self.assertEqual(page["columns"], ["batch_index"])
        self.assertIn("BA0726", page["rows"][0]["batch_index"])
        self.assertEqual(explore(self.root, self.excel.name, query="no-match")["total"], 0)
        self.assertEqual(before, self.hashes())
        with self.assertRaisesRegex(RunError, "Unknown column"):
            explore(self.root, self.excel.name, columns=["missing"])

    def test_traversal_absolute_paths_and_symlink_escapes_are_rejected(self):
        for name in ("../escape.xlsx", str(self.root.parent / "escape.xlsx"), "a\\b.xlsx", "name.txt"):
            with self.assertRaises(RunError):
                compare(self.root, name)
        try:
            (self.root / "escape.parquet").symlink_to(self.root.parent / "escape.parquet")
        except (OSError, NotImplementedError):
            return
        with self.assertRaisesRegex(RunError, "outside"):
            explore(self.root, "escape.parquet")

    def test_normal_app_shell_includes_overlay_and_safe_dom_renderer(self):
        html = render()
        self.assertIn('id="hiDialog"', html)
        self.assertIn('id="stVerifyHistory"', html)
        self.assertIn("api/storage/history", html)
        self.assertNotIn("/*HISTORY_INSPECTOR*/", html)
        js = (Path(__file__).resolve().parent.parent / "ui/history_inspector.js").read_text()
        self.assertNotIn("innerHTML", js)


if __name__ == "__main__":
    unittest.main()

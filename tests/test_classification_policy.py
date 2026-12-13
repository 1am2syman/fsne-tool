"""Frozen amounts and label integrity are independent policy facts."""
import json
from datetime import date

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from src import classification, report
from src.stock_categories import CATEGORIES, category, status_column


def facts(status: str | None = "Good stock", bdt: float | None = 0.0,
          kl: float | None = 0.0, **extra):
    return pl.DataFrame({"mitigation_status": [status], "exposure_bdt": [bdt],
                         "exposure_kl": [kl], **{k: [v] for k, v in extra.items()}})


def label(frame):
    return frame.select(classification.report_category(frame)).item()


@pytest.mark.parametrize(("raw", "canonical", "expected"), [
    ("\u00a0Actionable\t", "Actionable", "Actionable"),
    ("Actionable - rotation", "Actionable", "Actionable"),
    ("NON actionable", "Not actionable", "Non actionable"),
    ("Not actionable", "Not actionable", "Non actionable"),
    ("incorrect STOCK", "Incorrect Stock", "Incorrect stock"),
    (" RSL>10M_Good stock ", "RSL>10M_Good stock", "Good stock"),
    ("Good stock", "RSL>10M_Good stock", "Good stock"),
    (None, None, "Unclassified"),
    ("\t\u00a0", None, "Unclassified"),
    ("Unclassified", None, "Unclassified"),
    ("  Another label  ", "Another label", "Unclassified"),
    ("Not actionable - review", "Not actionable - review", "Unclassified"),
])
def test_scalar_and_vector_labels_agree_and_preserve_original(raw, canonical, expected):
    frame = facts(raw)
    annotated = classification.annotate(frame)
    assert classification.canonical_status(raw) == canonical
    assert label(frame) == expected
    assert label(annotated) == expected
    assert_frame_equal(annotated.select(frame.columns), frame)
    assert annotated["classification_conflict"].to_list() == [False]
    assert bool(annotated.item(0, "classification_issue")) == (canonical is not None and canonical not in classification.STATUS_VALUES)


@pytest.mark.parametrize("column", ["exposure_bdt", "exposure_kl", "lnd_fc_bdt", "lnd_fc_kl"])
def test_any_positive_risk_in_either_unit_conflicts_even_below_drawing_threshold(column):
    frame = facts(lnd_fc_bdt=0., lnd_fc_kl=0.).with_columns(pl.lit(1e-12).alias(column))
    annotated = classification.annotate(frame)
    assert label(frame) == "Classification conflict"
    assert annotated.item(0, "classification_conflict") is True
    assert "positive" in annotated.item(0, "classification_issue")
    assert_frame_equal(frame, annotated.select(frame.columns))


@pytest.mark.parametrize("amount", [None, float("nan"), float("inf"), -float("inf"), "bad"])
@pytest.mark.parametrize("unit", ["bdt", "kl"])
def test_unavailable_amounts_do_not_hide_known_other_unit(amount, unit):
    other = "kl" if unit == "bdt" else "bdt"
    frame = facts().with_columns(pl.lit(amount).alias(f"exposure_{unit}"),
                                 pl.lit(13.).alias(f"exposure_{other}"))
    result = classification.annotate(frame)
    assert result.item(0, f"exposure_{unit}_missing") is True
    assert result.item(0, f"exposure_{other}_missing") is False
    assert label(frame) == "Classification conflict"
    coverage = classification.coverage(frame)
    assert coverage["units"][unit]["missing_rows"] == 1
    assert coverage["units"][unit]["known_rows"] == 0
    assert coverage["units"][other]["known_total"] == 13.
    json.dumps(coverage, allow_nan=False)


@pytest.mark.parametrize("unit", ["bdt", "kl"])
@pytest.mark.parametrize("absent", [False, True])
def test_one_known_zero_cannot_certify_good_when_other_unit_is_missing(unit, absent):
    frame = facts().drop(f"exposure_{unit}") if absent else facts().with_columns(
        pl.lit(None, dtype=pl.Float64).alias(f"exposure_{unit}"))
    assert label(frame) == "Classification conflict"
    assert "missing exposure" in classification.annotate(frame).item(0, "classification_issue")
    assert classification.coverage(frame)["units"][unit]["missing_rows"] == 1


@pytest.mark.parametrize("column", ["avg_sec_m", "avg_sec", "total_closing_stock_kl",
                                    "total_closing_stock_bdt", "Closing Stock", "DB Landing value", "rsl_days"])
def test_present_missing_source_inputs_prevent_zero_good(column):
    extra = {column: None}
    if column == "rsl_days":
        extra.update(lnd_fc_bdt=0., lnd_fc_kl=0., total_closing_stock_kl=1., total_closing_stock_bdt=100.)
    frame = facts(**extra)
    assert label(frame) == "Classification conflict"
    assert classification.coverage(frame)["incomplete_input_rows"] == 1
    assert "source inputs" in classification.annotate(frame).item(0, "classification_issue")


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1., "bad"])
def test_invalid_source_demand_prevents_zero_good(value):
    frame = facts(avg_sec_m=value)
    assert label(frame) == "Classification conflict"
    assert classification.coverage(frame)["incomplete_input_rows"] == 1


@pytest.mark.parametrize("status", [None, "", "Unknown label"])
@pytest.mark.parametrize("amount", [0., 1e-12])
def test_unclassified_never_becomes_good_or_hides_exposure(status, amount):
    frame = facts(status, bdt=amount)
    assert label(frame) == "Unclassified"
    annotated = classification.annotate(frame)
    assert annotated.item(0, "classification_conflict") is False
    stats = classification.coverage(frame)
    assert stats["units"]["bdt"]["known_total"] == amount
    assert stats["units"]["bdt"]["unclassified_known_total"] == amount


def test_known_zero_good_with_complete_sources_and_nullable_doh_is_valid():
    frame = facts(avg_sec_m=0., total_closing_stock_kl=0., total_closing_stock_bdt=0.,
                  rsl_days=400, doh=None, lnd_fc_bdt=0., lnd_fc_kl=0.)
    assert label(frame) == "Good stock"
    assert classification.coverage(frame)["incomplete_input_rows"] == 0


def test_real_report_missing_demand_on_over_10m_stock_is_valid_good():
    stock = pl.DataFrame({"batch_index": ["batch"], "Town": ["Town"], "Brand Name": ["Brand"],
                          "parent_material_code": [1], "Material Code": [1], "material_desc": ["SKU"],
                          "Batch code": ["B"], "Expiry Date": [date(2028, 1, 1)],
                          "Closing Stock": [10.], "NOS": [100.], "DB Landing value": [1000.],
                          "avg_sec": [None], "Primary Sales": [0.], "Secondary Sales": [0.]})
    calculated = report.transform(stock, date(2026, 1, 1)).with_columns(pl.lit("Good stock").alias("mitigation_status"))
    assert calculated.item(0, "rsl_days") > 300
    assert calculated.item(0, "exposure_kl") == 0.
    assert calculated.item(0, "exposure_bdt") == 0.
    assert label(calculated) == "Good stock"
    annotated = classification.annotate(calculated)
    assert annotated.item(0, "classification_conflict") is False
    assert annotated.item(0, "classification_issue") is None
    assert classification.coverage(calculated)["incomplete_input_rows"] == 1


@pytest.mark.parametrize("raw_demand", [None, "", "   "])
def test_over_10m_absent_demand_from_excel_strings_is_valid_good(raw_demand):
    frame = pl.DataFrame({
        "mitigation_status": ["RSL>10M_Good stock"],
        "exposure_bdt": ["0"], "exposure_kl": ["0"],
        "lnd_fc_bdt": ["0"], "lnd_fc_kl": ["0"],
        "avg_sec_m": pl.Series([raw_demand], dtype=pl.String),
        "total_closing_stock_kl": ["1.5"], "total_closing_stock_bdt": ["1000"],
        "rsl_days": ["305"],
    })
    assert label(frame) == "Good stock"
    assert classification.annotate(frame).item(0, "classification_conflict") is False
    assert classification.coverage(frame)["incomplete_input_rows"] == 1


@pytest.mark.parametrize("rsl_days", [300, 180, None])
def test_missing_demand_without_over_10m_rsl_still_conflicts(rsl_days):
    frame = facts(avg_sec_m=None, total_closing_stock_kl=1., total_closing_stock_bdt=100.,
                  lnd_fc_bdt=0., lnd_fc_kl=0., rsl_days=rsl_days)
    assert label(frame) == "Classification conflict"
    assert "source inputs" in classification.annotate(frame).item(0, "classification_issue")
    assert classification.coverage(frame)["incomplete_input_rows"] == 1


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1., "bad"])
def test_invalid_demand_on_over_10m_stock_still_conflicts(value):
    frame = facts(avg_sec_m=value, total_closing_stock_kl=1., total_closing_stock_bdt=100.,
                  lnd_fc_bdt=0., lnd_fc_kl=0., rsl_days=400)
    assert label(frame) == "Classification conflict"
    assert "source inputs" in classification.annotate(frame).item(0, "classification_issue")
    assert classification.coverage(frame)["incomplete_input_rows"] == 1


@pytest.mark.parametrize("missing_col", ["total_closing_stock_kl", "total_closing_stock_bdt"])
def test_missing_stock_inputs_on_over_10m_stock_still_conflict(missing_col):
    extra = {"avg_sec_m": None, "total_closing_stock_kl": 1., "total_closing_stock_bdt": 100.,
             "lnd_fc_bdt": 0., "lnd_fc_kl": 0., "rsl_days": 400}
    extra[missing_col] = None
    frame = facts(**extra)
    assert label(frame) == "Classification conflict"
    assert "source inputs" in classification.annotate(frame).item(0, "classification_issue")


def test_aliases_and_authoritative_schema_precedence():
    frame = pl.DataFrame({"mitigation_status_category": ["Good stock"], "exposure": [1e-12], "exp_vol": [0.]})
    assert label(frame) == "Classification conflict"
    assert classification.coverage(frame)["units"]["bdt"]["known_total"] == 1e-12
    frame = frame.with_columns(pl.lit(None, dtype=pl.Float64).alias("exposure_bdt"),
                               pl.lit("Not actionable").alias("mitigation_status"))
    assert label(frame) == "Non actionable"
    assert classification.annotate(frame).item(0, "exposure_bdt_missing") is True
    assert frame.select(category(status_column(frame))).item() == "Non actionable"


def test_coverage_partitions_rows_without_adding_subsets_to_gross_totals():
    frame = pl.DataFrame({"mitigation_status": ["Good stock", None, "Unknown", "Actionable", "Good stock"],
                          "exposure_bdt": [10., 20., None, 40., 0.], "exposure_kl": [1., None, 3., 4., 0.]})
    stats = classification.coverage(frame)
    assert stats == {"rows": 5, "conflict_rows": 1, "unclassified_rows": 2,
                     "unknown_status_rows": 1, "incomplete_input_rows": 0,
                     "units": {"bdt": {"known_rows": 4, "missing_rows": 1, "known_total": 70.,
                                       "conflict_known_total": 10., "unclassified_known_total": 20.,
                                       "unclassified_known_rows": 1, "unclassified_missing_rows": 1},
                               "kl": {"known_rows": 4, "missing_rows": 1, "known_total": 8.,
                                      "conflict_known_total": 1., "unclassified_known_total": 3.,
                                      "unclassified_known_rows": 1, "unclassified_missing_rows": 1}}}
    grouped = frame.with_columns(classification.report_category(frame)).group_by("category").agg(pl.col("exposure_bdt").sum())
    assert grouped["exposure_bdt"].sum() == stats["units"]["bdt"]["known_total"]
    assert classification.coverage(classification.annotate(frame)) == stats


def test_annotations_are_recomputed_after_plan_or_measure_edits():
    frame = classification.annotate(facts(bdt=5.))
    assert label(frame) == "Classification conflict"
    changed = frame.with_columns(pl.lit("Actionable").alias("mitigation_status"))
    assert label(changed) == "Actionable"
    assert classification.annotate(changed).item(0, "classification_conflict") is False
    assert classification.annotate(changed).item(0, "classification_issue") is None


def test_absent_columns_and_empty_frames_count_actual_rows():
    for n in [0, 1, 3]:
        frame = pl.DataFrame({"id": list(range(n))})
        result = classification.annotate(frame)
        assert result.height == n
        assert result["classification_conflict"].to_list() == [False] * n
        assert frame.select(classification.report_category(frame)).height == n
        stats = classification.coverage(frame)
        assert stats["rows"] == n
        assert stats["unclassified_rows"] == n
        for unit in ["bdt", "kl"]:
            assert stats["units"][unit]["known_rows"] == 0
            assert stats["units"][unit]["missing_rows"] == n
        json.dumps(stats, allow_nan=False)
    assert classification.annotate(pl.DataFrame()).height == 0


def test_negative_finite_amount_remains_visible_but_never_certifies_good():
    frame = facts(bdt=-2.)
    assert label(frame) == "Classification conflict"
    assert classification.coverage(frame)["units"]["bdt"]["known_total"] == -2.
    assert classification.annotate(frame).item(0, "exposure_bdt_missing") is False


def test_explicit_invalid_lnd_prevents_good_but_absent_lnd_supports_thin_frames():
    assert label(facts()) == "Good stock"
    for value in [None, float("nan"), float("inf"), -1.]:
        assert label(facts(lnd_fc_bdt=value)) == "Classification conflict"
    assert label(facts(lnd=1e-12, lnd_vol=0.)) == "Classification conflict"
    assert "Classification conflict" in CATEGORIES


@pytest.mark.parametrize("rsl_days", [300, 180, 90, 0, -10])
def test_good_stock_requires_rsl_strictly_above_300_on_full_reports(rsl_days):
    frame = facts(avg_sec_m=1.0, total_closing_stock_kl=1.0, total_closing_stock_bdt=100.0,
                  lnd_fc_bdt=0.0, lnd_fc_kl=0.0, rsl_days=rsl_days)
    annotated = classification.annotate(frame)
    assert label(frame) == "Classification conflict"
    assert annotated.item(0, "classification_conflict") is True
    assert "rsl_days > 300" in annotated.item(0, "classification_issue")
    assert frame.select(classification.good_eligible(frame)).item() is False


@pytest.mark.parametrize(("kwargs", "expected"), [
    # Fresh >10M zero-risk stock (with known or genuinely absent demand) -> Good stock
    ({"bdt": 0., "kl": 0., "lnd_fc_bdt": 0., "lnd_fc_kl": 0., "avg_sec_m": 1., "total_closing_stock_kl": 1., "total_closing_stock_bdt": 10., "rsl_days": 301}, "RSL>10M_Good stock"),
    ({"bdt": 0., "kl": 0., "lnd_fc_bdt": 0., "lnd_fc_kl": 0., "avg_sec_m": None, "total_closing_stock_kl": 1., "total_closing_stock_bdt": 10., "rsl_days": 301}, "RSL>10M_Good stock"),
    # Positive known risk -> Not actionable (<=90d, including expired) or Actionable (>90d)
    ({"bdt": 50., "kl": 1., "lnd_fc_bdt": 50., "lnd_fc_kl": 1., "avg_sec_m": 1., "total_closing_stock_kl": 1., "total_closing_stock_bdt": 50., "rsl_days": 90}, "Not actionable"),
    ({"bdt": 50., "kl": 1., "lnd_fc_bdt": 50., "lnd_fc_kl": 1., "avg_sec_m": 1., "total_closing_stock_kl": 1., "total_closing_stock_bdt": 50., "rsl_days": -5}, "Not actionable"),
    ({"bdt": 50., "kl": 1., "lnd_fc_bdt": 0., "lnd_fc_kl": 0., "avg_sec_m": 1., "total_closing_stock_kl": 1., "total_closing_stock_bdt": 50., "rsl_days": 91}, "Actionable"),
    ({"bdt": None, "kl": 1., "lnd_fc_bdt": None, "lnd_fc_kl": 0., "avg_sec_m": 1., "total_closing_stock_kl": 1., "total_closing_stock_bdt": None, "rsl_days": 120}, "Actionable"),
    # Insufficient or contradictory evidence -> None (Unclassified)
    ({"bdt": 0., "kl": 0., "lnd_fc_bdt": 0., "lnd_fc_kl": 0., "avg_sec_m": 1., "total_closing_stock_kl": 1., "total_closing_stock_bdt": 10., "rsl_days": 300}, None),
    ({"bdt": None, "kl": 0., "lnd_fc_bdt": None, "lnd_fc_kl": 0., "avg_sec_m": 1., "total_closing_stock_kl": 1., "total_closing_stock_bdt": None, "rsl_days": 400}, None),
    ({"bdt": -1., "kl": 1., "lnd_fc_bdt": 0., "lnd_fc_kl": 0., "avg_sec_m": 1., "total_closing_stock_kl": 1., "total_closing_stock_bdt": 10., "rsl_days": 120}, None),
    ({"bdt": float("inf"), "kl": 1., "lnd_fc_bdt": 0., "lnd_fc_kl": 0., "avg_sec_m": 1., "total_closing_stock_kl": 1., "total_closing_stock_bdt": 10., "rsl_days": 120}, None),
    ({"bdt": 50., "kl": 1., "lnd_fc_bdt": 0., "lnd_fc_kl": 0., "avg_sec_m": 1., "total_closing_stock_kl": 1., "total_closing_stock_bdt": 50., "rsl_days": None}, None),
    ({"bdt": 0., "kl": 0., "lnd_fc_bdt": 0., "lnd_fc_kl": 0., "avg_sec_m": -1., "total_closing_stock_kl": 1., "total_closing_stock_bdt": 10., "rsl_days": 400}, None),
])
def test_rule_a_suggest_status_and_zero_conflict_invariant(kwargs, expected):
    frame = facts(status=None, **kwargs)
    suggested = frame.select(classification.suggest_status(frame)).item()
    assert suggested == expected
    applied = frame.with_columns(pl.lit(suggested, dtype=pl.String).alias("mitigation_status"))
    assert classification.annotate(applied).item(0, "classification_conflict") is False


@pytest.mark.parametrize("dropped", ["lnd_fc_bdt", "lnd_fc_kl", "total_closing_stock_kl", "total_closing_stock_bdt"])
def test_dropped_lnd_or_stock_columns_on_full_report_block_good_and_suggestion(dropped):
    full = facts(bdt=0., kl=0., lnd_fc_bdt=0., lnd_fc_kl=0., avg_sec_m=1.,
                 total_closing_stock_kl=1., total_closing_stock_bdt=100., rsl_days=350)
    assert label(full) == "Good stock"
    assert full.select(classification.good_eligible(full)).item() is True
    assert full.select(classification.suggest_status(full)).item() == "RSL>10M_Good stock"

    partial = full.drop(dropped)
    assert partial.select(classification.good_eligible(partial)).item() is False
    assert partial.select(classification.suggest_status(partial)).item() is None
    assert label(partial) == "Classification conflict"
    assert classification.annotate(partial).item(0, "classification_conflict") is True


def test_full_report_supported_aliases_satisfy_good_and_absent_demand_counts_in_coverage():
    aliased = pl.DataFrame({
        "mitigation_status": ["RSL>10M_Good stock"],
        "exposure": [0.0], "exp_vol": [0.0],
        "lnd": [0.0], "lnd_vol": [0.0],
        "Closing Stock": [2.0], "DB Landing value": [200.0],
        "rsl_days": [350],
    })
    assert aliased.select(classification.good_eligible(aliased)).item() is True
    assert aliased.select(classification.suggest_status(aliased)).item() == "RSL>10M_Good stock"
    assert label(aliased) == "Good stock"
    assert classification.annotate(aliased).item(0, "classification_incomplete_inputs") is True
    assert classification.coverage(aliased)["incomplete_input_rows"] == 1
    # Dropping avg_sec_m on <=300d still conflicts.
    aged = aliased.with_columns(pl.lit(300).alias("rsl_days"))
    assert aged.select(classification.good_eligible(aged)).item() is False
    assert label(aged) == "Classification conflict"


@pytest.mark.parametrize("col", ["exposure_bdt", "exposure_kl", "lnd_fc_bdt", "lnd_fc_kl"])
@pytest.mark.parametrize("corrupt", ["bad", "N/A", "nan", "inf"])
def test_corrupt_nonblank_risk_string_blocks_rule_a_suggestion(col, corrupt):
    frame = pl.DataFrame({
        "mitigation_status": [None],
        "exposure_bdt": ["0.0"], "exposure_kl": ["2.0"],
        "lnd_fc_bdt": ["0.0"], "lnd_fc_kl": ["0.0"],
        "avg_sec_m": [1.0], "total_closing_stock_kl": [2.0], "total_closing_stock_bdt": [100.0],
        "rsl_days": [120],
    }).with_columns(pl.lit(corrupt, dtype=pl.String).alias(col))
    if col == "exposure_kl":
        frame = frame.with_columns(pl.lit("50.0", dtype=pl.String).alias("exposure_bdt"))
    assert frame.select(classification.suggest_status(frame)).item() is None


@pytest.mark.parametrize("missing_val", [None, "", "   "])
def test_genuinely_missing_or_blank_bdt_with_positive_kl_still_suggests(missing_val):
    frame = pl.DataFrame({
        "mitigation_status": [None],
        "exposure_bdt": pl.Series([missing_val], dtype=pl.String),
        "exposure_kl": ["2.0"],
        "lnd_fc_bdt": pl.Series([missing_val], dtype=pl.String),
        "lnd_fc_kl": ["0.0"],
        "avg_sec_m": [1.0], "total_closing_stock_kl": [2.0], "total_closing_stock_bdt": [100.0],
        "rsl_days": [120],
    })
    assert frame.select(classification.suggest_status(frame)).item() == "Actionable"


def test_aged_batch_issue_surfaces_rsl_and_positive_risk_separately_from_over_10m_excess():
    aged = facts(
        "RSL>10M_Good stock", bdt=0.0, kl=0.000045,
        lnd_fc_bdt=0.0, lnd_fc_kl=0.0, avg_sec_m=0.0008,
        total_closing_stock_kl=0.000045, total_closing_stock_bdt=0.0, rsl_days=232,
    )
    over_10m = facts(
        "RSL>10M_Good stock", bdt=5000.0, kl=0.2,
        lnd_fc_bdt=0.0, lnd_fc_kl=0.0, avg_sec_m=0.1,
        total_closing_stock_kl=1.0, total_closing_stock_bdt=25000.0, rsl_days=350,
    )
    aged_missing = aged.with_columns(pl.lit(None, dtype=pl.Float64).alias("exposure_bdt"))
    aged_issue = classification.annotate(aged).item(0, "classification_issue")
    over_issue = classification.annotate(over_10m).item(0, "classification_issue")
    triple_issue = classification.annotate(aged_missing).item(0, "classification_issue")
    assert aged_issue == "Good stock requires >10M RSL (rsl_days > 300); has positive exposure or LND"
    assert over_issue == "Good stock has positive exposure or LND"
    assert aged_issue != over_issue
    assert "requires >10M RSL (rsl_days > 300)" in triple_issue
    assert "has positive exposure or LND" in triple_issue
    assert "has missing exposure amounts" in triple_issue


def test_blocking_input_diagnostics_separates_missing_from_invalid_and_matches_policy():
    frame = pl.DataFrame({
        "mitigation_status": ["RSL>10M_Good stock"] * 4,
        "exposure_bdt": [0.0, 0.0, 0.0, 0.0],
        "exposure_kl": [0.0, 0.0, 0.0, 0.0],
        "lnd_fc_bdt": [0.0, 0.0, 0.0, 0.0],
        "lnd_fc_kl": [0.0, 0.0, 0.0, 0.0],
        "total_closing_stock_kl": [1.0, 1.0, -2.0, 1.0],
        "total_closing_stock_bdt": [None, -50.0, 100.0, 100.0],
        "rsl_days": [400, 400, 200, 400],
        "avg_sec_m": [None, -1.0, None, float("nan")],
    })
    missing, invalid = classification.blocking_input_diagnostics(frame)
    # Row 0: >300d absent demand is allowed; only Closing stock BDT is missing.
    assert missing[0] == ["Closing stock BDT"]
    assert invalid[0] == []
    # Row 1: negative Closing stock BDT and negative demand are invalid, never reported as Missing.
    assert missing[1] == []
    assert invalid[1] == ["Closing stock BDT", "Sales rate (avg_sec_m)"]
    # Row 2: <=300d absent demand is missing; negative Closing stock KL is invalid.
    assert missing[2] == ["Sales rate (avg_sec_m)"]
    assert invalid[2] == ["Closing stock KL"]
    # Row 3: NaN demand on >300d still blocks as invalid.
    assert missing[3] == []
    assert invalid[3] == ["Sales rate (avg_sec_m)"]


def test_good_plan_placeholders_shared_across_modules():
    from server import plan_import
    from src import rescue

    expected = {"rsl>10m_good stock", "good stock", "good"}
    assert classification.GOOD_PLAN_PLACEHOLDERS == expected
    assert rescue.GOOD_PLAN_PLACEHOLDERS == expected
    for text in ("RSL>10M_Good stock", " Good stock ", "GOOD"):
        assert plan_import.is_good_plan_placeholder(text) is True
    for text in ("Good stock; rotate 9 cases", "Sales push", None, ""):
        assert plan_import.is_good_plan_placeholder(text) is False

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
    frame = facts(**{column: None})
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


def test_real_report_missing_demand_is_not_risk_free_good():
    stock = pl.DataFrame({"batch_index": ["batch"], "Town": ["Town"], "Brand Name": ["Brand"],
                          "parent_material_code": [1], "Material Code": [1], "material_desc": ["SKU"],
                          "Batch code": ["B"], "Expiry Date": [date(2028, 1, 1)],
                          "Closing Stock": [10.], "NOS": [100.], "DB Landing value": [1000.],
                          "avg_sec": [None], "Primary Sales": [0.], "Secondary Sales": [0.]})
    calculated = report.transform(stock, date(2026, 1, 1)).with_columns(pl.lit("Good stock").alias("mitigation_status"))
    assert calculated.item(0, "exposure_kl") == 0.
    assert calculated.item(0, "exposure_bdt") == 0.
    assert label(calculated) == "Classification conflict"
    assert classification.coverage(calculated)["incomplete_input_rows"] == 1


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
                                       "conflict_known_total": 10., "unclassified_known_total": 20.},
                               "kl": {"known_rows": 4, "missing_rows": 1, "known_total": 8.,
                                      "conflict_known_total": 1., "unclassified_known_total": 3.}}}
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

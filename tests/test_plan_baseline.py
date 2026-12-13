"""Working-plan precedence, provenance and conflicts over frozen current facts."""
import polars as pl
import pytest
from polars.testing import assert_frame_equal

from server.errors import RunError
from server.plan_baseline import build_baseline

A = "Dhaka-123-batch-A-25.000-16.2"
A_OLD = "Dhaka-123-batch-A-30.000-20.0"
A_OTHER = "Dhaka-123-batch-A-40.000-21.0"
B = "Dhaka-123-batch-B-25.000-16.2"


def facts(*keys: str, exposure: float | None = 5.0, exposure_kl: float | None = 0.5,
          rsl_days: int | None = 120) -> pl.DataFrame:
    return pl.DataFrame({
        "batch_index": list(keys),
        "exposure_bdt": [exposure] * len(keys),
        "exposure_kl": [exposure_kl] * len(keys),
        "lnd_fc_bdt": [0.0] * len(keys),
        "lnd_fc_kl": [0.0] * len(keys),
        "avg_sec_m": [1.0] * len(keys),
        "total_closing_stock_kl": [1.0] * len(keys),
        "total_closing_stock_bdt": [50.0] * len(keys),
        "rsl_days": [rsl_days] * len(keys),
    }, schema_overrides={"batch_index": pl.String, "exposure_bdt": pl.Float64,
                         "exposure_kl": pl.Float64, "rsl_days": pl.Int64})


def entries(*rows: tuple[str | None, str | None, str | None]) -> pl.DataFrame:
    return pl.DataFrame(rows, schema={
        "batch_index": pl.String, "mitigation_status": pl.String, "action_plan": pl.String,
    }, orient="row")


def row(current=None, **sources) -> dict:
    return build_baseline(facts(A) if current is None else current, **sources).row(0, named=True)


def test_exact_previous_populates_lm_reference_while_current_uses_calculation_and_blank_plan():
    result = row(previous=entries((A_OLD, "Incorrect Stock", "old"), (A, "Incorrect Stock", " exact ")))
    assert result["lm_action_plan"] == " exact "
    assert result["lm_mitigation_status"] == "Incorrect Stock"
    assert result["action_plan"] is None
    assert result["mitigation_status"] == "Actionable"
    assert result["planning_source"] == "calculated"
    assert result["planning_issue"] is None
    assert result["classification_conflict"] is False


def test_shortened_key_never_populates_lm_columns_or_current_entries():
    result = row(previous=entries((A_OLD, "Incorrect Stock", "old remark")))
    assert result["lm_action_plan"] is None
    assert result["lm_mitigation_status"] is None
    assert result["action_plan"] is None
    assert result["mitigation_status"] == "Actionable"
    assert result["planning_source"] == "calculated"
    assert result["planning_issue"] is None


def test_stale_good_stock_in_previous_does_not_create_conflict_on_exposed_current_batch():
    result = row(facts(A, exposure=50.0, exposure_kl=1.0, rsl_days=120),
                 previous=entries((A, "RSL>10M_Good stock", "RSL>10M_Good stock")))
    assert result["lm_mitigation_status"] == "RSL>10M_Good stock"
    assert result["lm_action_plan"] == "RSL>10M_Good stock"
    assert result["mitigation_status"] == "Actionable"
    assert result["action_plan"] is None
    assert result["classification_conflict"] is False


def test_calculated_defaults_cover_good_actionable_not_actionable_and_insufficient_evidence():
    fresh = row(facts(A, exposure=0.0, exposure_kl=0.0, rsl_days=350))
    assert fresh["mitigation_status"] == "RSL>10M_Good stock"
    assert fresh["planning_source"] == "calculated"
    assert fresh["classification_conflict"] is False

    short = row(facts(A, exposure=50.0, exposure_kl=1.0, rsl_days=90))
    assert short["mitigation_status"] == "Not actionable"
    assert short["planning_source"] == "calculated"

    insufficient = row(facts(A, exposure=0.0, exposure_kl=0.0, rsl_days=300))
    assert insufficient["mitigation_status"] is None
    assert insufficient["planning_source"] == "blank"
    assert insufficient["classification_conflict"] is False


@pytest.mark.parametrize("legacy,canonical", [
    (" Actionable - Sales push ", "Actionable"),
    ("non actionable", "Not actionable"),
    (" incorrect stock ", "Incorrect Stock"),
    ("Good stock", "RSL>10M_Good stock"),
    ("Something unknown", "Something unknown"),
    ("Unclassified", None),
    ("   ", None),
])
def test_legacy_columns_and_labels_are_normalized_without_losing_source_text(legacy, canonical):
    accepted = pl.DataFrame({"batch_index": [A], "mitigation_status_category": [legacy],
                             "action_plan_remarks": ["  keep\nspacing  "]})
    result = row(accepted=accepted)
    assert result["mitigation_status"] == canonical
    assert result["original_status"] == legacy
    assert result["action_plan"] == "  keep\nspacing  "
    previous = pl.DataFrame({"batch_index": [A], "mitigation_status_category": [legacy],
                             "action_plan_remarks": ["  prev\nspacing  "]})
    lm_result = row(previous=previous)
    assert lm_result["lm_mitigation_status"] == canonical
    assert lm_result["lm_action_plan"] == "  prev\nspacing  "


def test_baseline_roundtrip_preserves_original_source_label_and_saved_lm_columns():
    saved = build_baseline(
        facts(A),
        previous=entries((A, "Incorrect Stock", "last month")),
        accepted=entries((A, " Actionable - Sales push ", "  keep  ")),
    )
    result = build_baseline(saved, accepted=saved).row(0, named=True)
    assert result["mitigation_status"] == "Actionable"
    assert result["original_status"] == " Actionable - Sales push "
    assert result["action_plan"] == "  keep  "
    assert result["lm_mitigation_status"] == "Incorrect Stock"
    assert result["lm_action_plan"] == "last month"


@pytest.mark.parametrize("status", ["Incorrect Stock", None])
def test_changed_accepted_status_does_not_reuse_stale_original_label(status):
    saved = build_baseline(facts(A), accepted=entries((A, "Actionable - Sales push", "keep")))
    changed = saved.with_columns(pl.lit(status, dtype=pl.String).alias("mitigation_status"))
    result = row(accepted=changed)
    assert result["mitigation_status"] == status
    assert result["original_status"] == status


def test_canonical_column_presence_beats_stale_legacy_values():
    accepted = entries((A, None, None)).with_columns(
        pl.lit("Actionable").alias("mitigation_status_category"),
        pl.lit("stale").alias("action_plan_remarks"),
    )
    result = row(accepted=accepted)
    assert result["mitigation_status"] is None
    assert result["action_plan"] is None


def test_accepted_row_overrides_calculated_and_keeps_separate_lm_pair():
    result = row(previous=entries((A, "Actionable", "previous")),
                 accepted=entries((A, " non actionable ", "  accepted  ")))
    assert result["mitigation_status"] == "Not actionable"
    assert result["original_status"] == " non actionable "
    assert result["action_plan"] == "  accepted  "
    assert result["lm_mitigation_status"] == "Actionable"
    assert result["lm_action_plan"] == "previous"
    assert result["planning_source"] == "accepted"


@pytest.mark.parametrize("status,plan", [(None, None), ("", ""), (None, "kept"), ("Actionable", None)])
def test_accepted_clears_are_not_repopulated_by_calculation_or_notes(status, plan):
    result = row(previous=entries((A, "Incorrect Stock", "old")),
                 accepted=entries((A, status, plan)), notes=entries((A, "Not actionable", "draft")))
    assert result["mitigation_status"] == (status or None)
    assert result["action_plan"] == plan
    assert result["original_status"] == status
    assert result["note_proposed_status"] == "Not actionable"
    assert result["note_proposed_plan"] == "draft"
    assert result["planning_source"] == "accepted"
    assert "Draft note" in result["planning_issue"]


def test_accepted_and_notes_match_only_exact_identities():
    result = row(facts(A, rsl_days=None),
                 accepted=entries((A_OLD, "Actionable", "accepted old")),
                 notes=entries((A_OTHER, "Incorrect Stock", "notes old")))
    assert result["action_plan"] is None
    assert result["mitigation_status"] is None
    assert result["planning_source"] == "blank"


def test_partial_accepted_snapshot_leaves_other_rows_calculated():
    result = build_baseline(facts(B, A), previous=entries((A, "Actionable", "A"), (B, "Incorrect Stock", "B")),
                            accepted=entries((A, None, None)))
    assert result["batch_index"].to_list() == [B, A]
    assert result["mitigation_status"].to_list() == ["Actionable", None]
    assert result["lm_mitigation_status"].to_list() == ["Incorrect Stock", "Actionable"]
    assert result["planning_source"].to_list() == ["calculated", "accepted"]


def test_notes_overlay_calculated_default_as_a_coherent_pair():
    result = row(notes=entries((A, " incorrect stock ", "Stock adjustment; checked")))
    assert result["action_plan"] == "Stock adjustment; checked"
    assert result["mitigation_status"] == "Incorrect Stock"
    assert result["original_status"] == " incorrect stock "
    assert result["planning_source"] == "calculated+notes"
    assert result["planning_issue"] is None
    assert result["note_proposed_status"] is None
    assert result["note_proposed_plan"] is None


def test_notes_fill_blank_when_calculation_is_insufficient():
    result = row(facts(A, rsl_days=None), notes=entries((A, " actionable ", "  draft  ")))
    assert result["action_plan"] == "  draft  "
    assert result["mitigation_status"] == "Actionable"
    assert result["original_status"] == " actionable "
    assert result["planning_source"] == "notes"
    assert result["planning_issue"] is None


def test_remark_only_note_overlays_calculated_row_as_coherent_pair():
    result = row(notes=entries((A, None, "remark only")))
    assert result["action_plan"] == "remark only"
    assert result["mitigation_status"] is None
    assert result["original_status"] is None
    assert result["planning_source"] == "calculated+notes"


def test_blank_notes_do_not_clear_calculated_or_accepted_entries():
    calc = row(notes=entries((A, " ", None)))
    assert calc["mitigation_status"] == "Actionable"
    assert calc["action_plan"] is None
    assert calc["planning_source"] == "calculated"
    acc = row(accepted=entries((A, "Incorrect Stock", "keep")), notes=entries((A, " ", None)))
    assert acc["mitigation_status"] == "Incorrect Stock"
    assert acc["action_plan"] == "keep"
    assert acc["planning_issue"] is None


def test_conflicting_notes_against_accepted_stay_unapplied_proposals():
    result = row(accepted=entries((A, "Actionable - Sales push", "old remark")),
                 notes=entries((A, " Actionable ", "new remark")))
    assert result["action_plan"] == "old remark"
    assert result["original_status"] == "Actionable - Sales push"
    assert result["note_proposed_status"] is None
    assert result["note_proposed_plan"] == "new remark"
    assert result["planning_source"] == "accepted"


@pytest.mark.parametrize("source", ["accepted", "notes"])
def test_positive_good_conflict_is_annotated_when_asserted_by_accepted_or_notes(source):
    result = row(**{source: entries((A, "Good stock", "unchanged"))})
    assert result["mitigation_status"] == "RSL>10M_Good stock"
    assert result["original_status"] == "Good stock"
    assert result["classification_conflict"] is True
    assert "positive" in result["classification_issue"]
    assert result["exposure_bdt"] == 5.0
    assert result["exposure_kl"] == 0.5


@pytest.mark.parametrize("exposure,conflict", [(0.0, False), (1e-15, True), (None, True)])
def test_good_conflicts_use_source_precision_and_known_measures(exposure, conflict):
    current = facts(A, exposure=exposure, exposure_kl=0.0, rsl_days=350)
    result = row(current, accepted=entries((A, "Good stock", "keep")))
    assert result["classification_conflict"] is conflict
    assert result["exposure_bdt"] == exposure
    assert result["mitigation_status"] == "RSL>10M_Good stock"


def test_current_manual_fields_are_not_reused_unless_passed_as_accepted():
    current = facts(A).with_columns(pl.lit("Good stock").alias("mitigation_status"),
                                    pl.lit("stale").alias("action_plan"),
                                    pl.lit(True).alias("classification_conflict"))
    result = row(current)
    assert result["mitigation_status"] == "Actionable"
    assert result["action_plan"] is None
    assert result["classification_conflict"] is False
    explicit = row(current, accepted=current)
    assert explicit["action_plan"] == "stale"
    assert explicit["classification_conflict"] is True


def test_missing_risk_and_unknown_accepted_label_remain_visible():
    result = row(facts(A, exposure=None), accepted=entries((A, "unreviewed", None)))
    assert result["mitigation_status"] == "unreviewed"
    assert result["original_status"] == "unreviewed"
    assert result["exposure_bdt_missing"] is True
    assert result["exposure_kl_missing"] is False
    assert result["classification_issue"] == "Unknown classification"


@pytest.mark.parametrize("source", ["current", "previous", "accepted", "notes"])
@pytest.mark.parametrize("invalid", ["duplicate", "blank", "null", "missing"])
def test_invalid_keys_fail_validation_for_every_source(source, invalid):
    bad = {"duplicate": entries((A, None, None), (A, "Actionable", "plan")),
           "blank": entries((" \t ", None, None)),
           "null": entries((None, None, None)),
           "missing": pl.DataFrame({"action_plan": ["plan"]})}[invalid]
    kwargs = {"current": facts(A), source: bad}
    with pytest.raises(RunError, match=source + ":.*batch_index"):
        build_baseline(**kwargs)


def test_inputs_and_facts_remain_unchanged_including_internal_looking_columns():
    current = facts(B, A).with_columns(pl.lit("fact").alias("short_key"),
                                       pl.lit(42).alias("previous"))
    previous = entries((A, "Actionable", "  old  "), (B, None, None))
    accepted = entries((A, None, "accepted"))
    notes = entries((B, "Good stock", "note"))
    inputs = [current, previous, accepted, notes]
    copies = [f.clone() for f in inputs]
    output = build_baseline(*inputs)
    for original, copy in zip(inputs, copies, strict=True):
        assert_frame_equal(original, copy)
    assert_frame_equal(output.select(current.columns), current)
    assert output.height == 2


def test_empty_frames_return_typed_empty_baseline():
    output = build_baseline(facts(), entries(), entries(), entries())
    assert output.height == 0
    assert output.schema["mitigation_status"] == pl.String
    assert output.schema["action_plan"] == pl.String
    assert output.schema["classification_conflict"] == pl.Boolean


def test_absent_optional_planning_columns_mean_blank_not_zero_rows():
    result = row(facts(A, rsl_days=None), previous=pl.DataFrame({"batch_index": [A]}))
    assert result["mitigation_status"] is None
    assert result["action_plan"] is None
    assert result["lm_mitigation_status"] is None
    assert result["planning_source"] == "blank"


def test_accepted_saved_lm_preserved_when_previous_is_absent():
    accepted = entries((A, "Actionable", "Keep push"), (B, "Not actionable", None)).with_columns(
        pl.Series("lm_action_plan", ["Last push", "Old claim"], dtype=pl.String),
        pl.Series("lm_mitigation_status", ["Actionable", "Not actionable"], dtype=pl.String),
    )
    result = build_baseline(facts(B, A), previous=None, accepted=accepted)
    assert result["batch_index"].to_list() == [B, A]
    assert result["lm_action_plan"].to_list() == ["Old claim", "Last push"]
    assert result["lm_mitigation_status"].to_list() == ["Not actionable", "Actionable"]
    assert result["action_plan"].to_list() == [None, "Keep push"]


def test_clear_lm_exclude_fallback_lm_and_honest_legacy_default_source():
    saved = entries((A, "Actionable", "Keep"), (B, "Not actionable", "Carried")).with_columns(
        pl.Series("lm_action_plan", ["Other batch plan", "Exact prior plan"], dtype=pl.String),
        pl.Series("lm_mitigation_status", ["Actionable", "Not actionable"], dtype=pl.String),
        pl.Series("planning_source", ["previous_fallback", "previous_exact"], dtype=pl.String),
    )
    cleared = build_baseline(facts(A, B), previous=None, accepted=saved, clear_lm=True)
    assert cleared["lm_action_plan"].to_list() == [None, None]
    assert cleared["lm_mitigation_status"].to_list() == [None, None]

    excluded = build_baseline(facts(A, B), previous=None, accepted=saved, exclude_fallback_lm=True)
    assert excluded["lm_action_plan"].to_list() == [None, "Exact prior plan"]
    assert excluded["lm_mitigation_status"].to_list() == [None, "Not actionable"]

    # Legacy defaults without planning_source must not claim exact prior provenance.
    legacy_defaults = entries((A, "Actionable", "Old remark"), (B, None, None))
    result = build_baseline(facts(A, B), previous=None, defaults=legacy_defaults)
    assert result["planning_source"].to_list() == ["legacy_provisional", "blank"]


def test_lm_source_persists_independently_and_diagnostic_drop_preserves_thin_schema():
    # Accepted rows retain explicit lm_source="fallback" even after planning_source becomes "accepted".
    accepted = entries((A, "Actionable", "Keep A"), (B, "Not actionable", "Keep B")).with_columns(
        pl.Series("lm_action_plan", ["Fallback A", "Exact B"], dtype=pl.String),
        pl.Series("lm_mitigation_status", ["Actionable", "Not actionable"], dtype=pl.String),
        pl.Series("lm_source", ["fallback", "exact"], dtype=pl.String),
        pl.Series("planning_source", ["accepted", "accepted"], dtype=pl.String),
    )
    kept = build_baseline(facts(A, B), previous=None, accepted=accepted)
    assert kept["lm_source"].to_list() == ["fallback", "exact"]
    excluded = build_baseline(facts(A, B), previous=None, accepted=accepted, exclude_fallback_lm=True)
    assert excluded["lm_action_plan"].to_list() == [None, "Exact B"]
    assert excluded["lm_mitigation_status"].to_list() == [None, "Not actionable"]
    assert excluded["lm_source"].to_list() == [None, "exact"]

    # Thin-snapshot export keeps blank rsl_days/lnd columns while evaluating diagnostics on thin schema.
    thin_like = facts(A, exposure=0.0, exposure_kl=0.0, rsl_days=None).with_columns(
        pl.lit(None, dtype=pl.Float64).alias("lnd_fc_bdt"),
        pl.lit(None, dtype=pl.Float64).alias("lnd_fc_kl"),
        pl.lit(None, dtype=pl.Float64).alias("total_closing_stock_bdt"),
        pl.lit(None, dtype=pl.Float64).alias("total_closing_stock_kl"),
        pl.lit(None, dtype=pl.Float64).alias("avg_sec_m"),
    )
    acc_good = entries((A, "RSL>10M_Good stock", None))
    full_diag = build_baseline(thin_like, accepted=acc_good)
    assert full_diag["classification_conflict"][0] is True
    thin_diag = build_baseline(
        thin_like,
        accepted=acc_good,
        diagnostic_drop_columns={
            "rsl_days", "lnd_fc_bdt", "lnd_fc_kl",
            "total_closing_stock_bdt", "total_closing_stock_kl", "avg_sec_m",
        },
    )
    assert thin_diag["rsl_days"][0] is None
    assert thin_diag["classification_conflict"][0] is False
    assert thin_diag["classification_issue"][0] is None


def test_shared_lm_provenance_helpers_and_independent_saved_lm_and_diagnostic_facts():
    from server.plan_baseline import lm_source_expr, lm_source_value

    # Shared scalar and vectorized LM provenance helpers agree on whitespace and precedence.
    cases = [
        (" fallback ", "previous_exact", True, "fallback"),
        ("exact", " previous_fallback+notes ", True, "fallback"),
        (" exact ", "accepted", True, "exact"),
        (None, " previous_exact ", True, "exact"),
        (" ", "accepted", True, None),
        ("fallback", "previous_fallback", False, None),
    ]
    for explicit, ps, has_lm, expected in cases:
        assert lm_source_value(explicit, ps, has_lm=has_lm) == expected
    frame = pl.DataFrame({
        "lm_source": [c[0] for c in cases[:5]],
        "planning_source": [c[1] for c in cases[:5]],
    })
    assert frame.select(lm_source_expr(frame).alias("s"))["s"].to_list() == [c[3] for c in cases[:5]]

    # Independent saved_lm carries exact LM onto unaccepted provisional rows while suppressing fallback.
    ref = entries((A, "Actionable", "A"), (B, "Not actionable", "B")).with_columns(
        pl.Series("lm_action_plan", ["Exact A", "Fallback B"], dtype=pl.String),
        pl.Series("lm_mitigation_status", ["Actionable", "Not actionable"], dtype=pl.String),
        pl.Series("lm_source", ["exact", "fallback"], dtype=pl.String),
    )
    out = build_baseline(facts(A, B), previous=None, saved_lm=ref, exclude_fallback_lm=True)
    assert out["planning_source"].to_list() == ["calculated", "calculated"]
    assert out["action_plan"].to_list() == [None, None]
    assert out["lm_action_plan"].to_list() == ["Exact A", None]
    assert out["lm_source"].to_list() == ["exact", None]
    cleared = build_baseline(facts(A, B), previous=None, saved_lm=ref, clear_lm=True)
    assert cleared["lm_action_plan"].to_list() == [None, None]
    assert cleared["lm_source"].to_list() == [None, None]

    # diagnostic_facts evaluates classification on unaltered authoritative snapshot + effective plan.
    auth = facts(A, exposure=0.0, exposure_kl=0.0, rsl_days=230)
    thinner = auth.drop("rsl_days")
    acc_good = entries((A, "RSL>10M_Good stock", None))
    diagnosed = build_baseline(thinner, accepted=acc_good, diagnostic_facts=auth)
    assert diagnosed["classification_conflict"][0] is True
    assert "rsl_days > 300" in diagnosed["classification_issue"][0]


def test_r3_1_atomic_lm_tuple_prevents_mixing_report_and_snapshot_lm():
    # Contradictory report (fallback + Wrong A/Not B) vs authoritative snapshot (exact + A/B).
    report_with_stale = facts(A, B).with_columns(
        pl.Series("lm_action_plan", ["Wrong A", "Not B"], dtype=pl.String),
        pl.Series("lm_mitigation_status", ["Incorrect Stock", "Incorrect Stock"], dtype=pl.String),
        pl.Series("lm_source", ["fallback", "fallback"], dtype=pl.String),
    )
    snap_exact = entries((A, "RSL>10M_Good stock", "A"), (B, "RSL>10M_Good stock", "B")).with_columns(
        pl.Series("lm_action_plan", ["A", "B"], dtype=pl.String),
        pl.Series("lm_mitigation_status", ["RSL>10M_Good stock", "RSL>10M_Good stock"], dtype=pl.String),
        pl.Series("lm_source", ["exact", "exact"], dtype=pl.String),
    )
    out = build_baseline(report_with_stale, previous=None, saved_lm=snap_exact, exclude_fallback_lm=True)
    assert out["lm_action_plan"].to_list() == ["A", "B"]
    assert out["lm_mitigation_status"].to_list() == ["RSL>10M_Good stock", "RSL>10M_Good stock"]
    assert out["lm_source"].to_list() == ["exact", "exact"]

    # Reverse contradiction: report claims exact while snapshot marks row A fallback -> row A suppressed, B keeps snap.
    report_exact = report_with_stale.with_columns(pl.lit("exact").alias("lm_source"))
    snap_mixed = snap_exact.with_columns(pl.Series("lm_source", [" fallback ", " exact "], dtype=pl.String))
    out_mixed = build_baseline(report_exact, previous=None, saved_lm=snap_mixed, exclude_fallback_lm=True)
    assert out_mixed["lm_action_plan"].to_list() == [None, "B"]
    assert out_mixed["lm_mitigation_status"].to_list() == [None, "RSL>10M_Good stock"]
    assert out_mixed["lm_source"].to_list() == [None, "exact"]

    # Explicitly blank snapshot or snapshot without LM columns must never backfill from report LM.
    snap_blank = snap_exact.with_columns(
        pl.lit(None, dtype=pl.String).alias("lm_action_plan"),
        pl.lit(None, dtype=pl.String).alias("lm_mitigation_status"),
    )
    out_blank = build_baseline(report_exact, previous=None, saved_lm=snap_blank, exclude_fallback_lm=True)
    assert out_blank["lm_action_plan"].to_list() == [None, None]
    assert out_blank["lm_mitigation_status"].to_list() == [None, None]
    assert out_blank["lm_source"].to_list() == [None, None]

    snap_no_lm = entries((A, "Actionable", "Plan A"), (B, "Actionable", "Plan B"))
    out_no_lm = build_baseline(report_exact, previous=None, saved_lm=snap_no_lm, exclude_fallback_lm=True)
    assert out_no_lm["lm_action_plan"].to_list() == [None, None]
    assert out_no_lm["lm_source"].to_list() == [None, None]

    # True prior lookup and explicit clear_lm still override saved_lm.
    prior = entries((A, "Not actionable", "True prior A"), (B, None, None))
    out_prior = build_baseline(report_with_stale, previous=prior, saved_lm=snap_mixed, exclude_fallback_lm=True)
    assert out_prior["lm_action_plan"].to_list() == ["True prior A", None]
    assert out_prior["lm_source"].to_list() == ["exact", None]
    out_clear = build_baseline(report_with_stale, previous=prior, saved_lm=snap_exact, clear_lm=True)
    assert out_clear["lm_action_plan"].to_list() == [None, None]
    assert out_clear["lm_source"].to_list() == [None, None]


def test_r3_4_canonical_keys_project_float32_and_scientific_float64_consistently():
    from server.plan_baseline import canonical_keys

    f32 = pl.DataFrame({"batch_index": pl.Series([42.1, 43.2], dtype=pl.Float32)})
    tiny = pl.DataFrame({"batch_index": pl.Series([1e-7, 1e-8], dtype=pl.Float64)})
    large = pl.DataFrame({"batch_index": pl.Series([123456789012345678, 123456789012345679], dtype=pl.Int64)})
    assert canonical_keys(f32) == ["42.1", "43.2"]
    assert canonical_keys(tiny) == ["1e-7", "1e-8"]
    assert canonical_keys(large) == ["123456789012345678", "123456789012345679"]

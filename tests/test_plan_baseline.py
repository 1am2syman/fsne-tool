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


def facts(*keys: str, exposure: float | None = 5.0) -> pl.DataFrame:
    return pl.DataFrame({
        "batch_index": list(keys),
        "exposure_bdt": [exposure] * len(keys),
        "exposure_kl": [0.5] * len(keys),
        "total_closing_stock_bdt": [50.0] * len(keys),
    }, schema_overrides={"batch_index": pl.String, "exposure_bdt": pl.Float64})


def entries(*rows: tuple[str | None, str | None, str | None]) -> pl.DataFrame:
    return pl.DataFrame(rows, schema={
        "batch_index": pl.String, "mitigation_status": pl.String, "action_plan": pl.String,
    }, orient="row")


def row(current=None, **sources) -> dict:
    return build_baseline(facts(A) if current is None else current, **sources).row(0, named=True)


def test_exact_pair_beats_other_short_key_pairs():
    result = row(previous=entries((A_OLD, "Incorrect Stock", "old"), (A, "Actionable", " exact ")))
    assert result["action_plan"] == result["lm_action_plan"] == " exact "
    assert result["mitigation_status"] == result["lm_mitigation_status"] == "Actionable"
    assert result["planning_source"] == "previous_exact"
    assert result["planning_issue"] is None


def test_blank_exact_pair_wins_over_populated_fallback():
    result = row(previous=entries((A, None, None), (A_OLD, "Actionable", "old")))
    assert result["action_plan"] is None
    assert result["mitigation_status"] is None
    assert result["planning_source"] == "previous_exact"
    assert result["planning_issue"] is None


@pytest.mark.parametrize("status,plan", [("Actionable", "  original\nremark  "),
                                         (None, "remark only"), ("Actionable", None), (None, None)])
def test_unique_fallback_preserves_one_source_pair_including_nulls(status, plan):
    result = row(previous=entries((A_OLD, status, plan)))
    assert result["mitigation_status"] == result["lm_mitigation_status"] == status
    assert result["action_plan"] == result["lm_action_plan"] == plan
    assert result["planning_source"] == "previous_fallback"
    assert result["planning_issue"] is None


def test_identical_pairs_on_distinct_prior_keys_are_safe_to_inherit():
    result = row(previous=entries((A_OLD, "Actionable", "same"), (A_OTHER, "Actionable", "same")))
    assert result["mitigation_status"] == "Actionable"
    assert result["action_plan"] == "same"
    assert result["planning_source"] == "previous_fallback"


@pytest.mark.parametrize("pairs", [
    [("Actionable", "first"), ("Incorrect Stock", "second")],
    [("Actionable", "first"), ("Actionable", "second")],
    [("Actionable", None), (None, "second")],
    [(None, None), ("Actionable", "second")],
    [("Actionable", "remark"), (" Actionable ", "remark")],
])
def test_ambiguous_fallback_never_synthesizes_or_selects_a_pair(pairs):
    previous = entries((A_OLD, *pairs[0]), (A_OTHER, *pairs[1]))
    result = row(previous=previous)
    for field in ("mitigation_status", "action_plan", "lm_mitigation_status", "lm_action_plan", "original_status"):
        assert result[field] is None
    assert result["planning_source"] == "blank"
    assert "Ambiguous" in result["planning_issue"]
    assert_frame_equal(build_baseline(facts(A), previous), build_baseline(facts(A), previous.reverse()))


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
    previous = pl.DataFrame({"batch_index": [A], "mitigation_status_category": [legacy],
                             "action_plan_remarks": ["  keep\nspacing  "]})
    result = row(previous=previous)
    assert result["mitigation_status"] == result["lm_mitigation_status"] == canonical
    assert result["original_status"] == legacy
    assert result["action_plan"] == "  keep\nspacing  "


@pytest.mark.parametrize("source", ["previous", "accepted"])
def test_baseline_roundtrip_preserves_original_source_label(source):
    saved = build_baseline(facts(A), previous=entries((A, " Actionable - Sales push ", "  keep  ")))
    result = row(**{source: saved})
    assert result["mitigation_status"] == "Actionable"
    assert result["original_status"] == " Actionable - Sales push "
    assert result["action_plan"] == "  keep  "


@pytest.mark.parametrize("status", ["Incorrect Stock", None])
def test_changed_accepted_status_does_not_reuse_stale_original_label(status):
    saved = build_baseline(facts(A), previous=entries((A, "Actionable - Sales push", "keep")))
    changed = saved.with_columns(pl.lit(status, dtype=pl.String).alias("mitigation_status"))
    result = row(accepted=changed)
    assert result["mitigation_status"] == status
    assert result["original_status"] == status


def test_canonical_column_presence_beats_stale_legacy_values():
    previous = entries((A, None, None)).with_columns(
        pl.lit("Actionable").alias("mitigation_status_category"),
        pl.lit("stale").alias("action_plan_remarks"),
    )
    result = row(previous=previous)
    assert result["mitigation_status"] is None
    assert result["action_plan"] is None


def test_accepted_row_overrides_previous_and_keeps_separate_inherited_pair():
    result = row(previous=entries((A, "Actionable", "previous")),
                 accepted=entries((A, " non actionable ", "  accepted  ")))
    assert result["mitigation_status"] == "Not actionable"
    assert result["original_status"] == " non actionable "
    assert result["action_plan"] == "  accepted  "
    assert result["lm_mitigation_status"] == "Actionable"
    assert result["lm_action_plan"] == "previous"
    assert result["planning_source"] == "accepted"


@pytest.mark.parametrize("status,plan", [(None, None), ("", ""), (None, "kept"), ("Actionable", None)])
def test_accepted_clears_are_not_repopulated_by_history_or_notes(status, plan):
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
    result = row(accepted=entries((A_OLD, "Actionable", "accepted old")),
                 notes=entries((A_OTHER, "Incorrect Stock", "notes old")))
    assert result["action_plan"] is None
    assert result["mitigation_status"] is None
    assert result["planning_source"] == "blank"


def test_partial_accepted_snapshot_does_not_suppress_other_rows_inheritance():
    result = build_baseline(facts(B, A), entries((A, "Actionable", "A"), (B, "Incorrect Stock", "B")),
                            entries((A, None, None)))
    assert result["batch_index"].to_list() == [B, A]
    assert result["mitigation_status"].to_list() == ["Incorrect Stock", None]
    assert result["planning_source"].to_list() == ["previous_exact", "accepted"]


def test_notes_fill_new_blanks_and_preserve_raw_note_status():
    result = row(notes=entries((A, " actionable ", "  draft  ")))
    assert result["action_plan"] == "  draft  "
    assert result["mitigation_status"] == "Actionable"
    assert result["original_status"] == " actionable "
    assert result["planning_source"] == "notes"
    assert result["planning_issue"] is None
    assert result["note_proposed_status"] is None


def test_notes_fill_only_blank_fields_of_inherited_pair():
    result = row(previous=entries((A, "Actionable", "   ")),
                 notes=entries((A, "Incorrect Stock", "new plan")))
    assert result["mitigation_status"] == "Actionable"
    assert result["original_status"] == "Actionable"
    assert result["action_plan"] == "new plan"
    assert result["lm_action_plan"] == "   "
    assert result["note_proposed_status"] == "Incorrect Stock"
    assert result["note_proposed_plan"] is None
    assert result["planning_source"] == "previous_exact+notes"


def test_notes_can_fill_a_missing_status_while_proposing_a_conflicting_remark():
    result = row(previous=entries((A_OLD, None, "old remark")),
                 notes=entries((A, "non actionable", "different remark")))
    assert result["mitigation_status"] == "Not actionable"
    assert result["original_status"] == "non actionable"
    assert result["action_plan"] == "old remark"
    assert result["note_proposed_plan"] == "different remark"
    assert result["planning_source"] == "previous_fallback+notes"


def test_conflicting_notes_are_unapplied_and_matching_semantic_status_is_not_a_proposal():
    result = row(previous=entries((A, "Actionable - Sales push", "old remark")),
                 notes=entries((A, " Actionable ", "new remark")))
    assert result["action_plan"] == "old remark"
    assert result["original_status"] == "Actionable - Sales push"
    assert result["note_proposed_status"] is None
    assert result["note_proposed_plan"] == "new remark"
    assert result["planning_source"] == "previous_exact"


def test_blank_notes_do_not_clear_inherited_entries():
    result = row(previous=entries((A, "Actionable", "keep")), notes=entries((A, " ", None)))
    assert result["mitigation_status"] == "Actionable"
    assert result["action_plan"] == "keep"
    assert result["planning_issue"] is None


def test_ambiguous_inheritance_requires_review_before_notes_can_fill():
    result = row(previous=entries((A_OLD, "Actionable", None), (A_OTHER, None, "old")),
                 notes=entries((A, "Incorrect Stock", "new")))
    assert result["action_plan"] is None
    assert result["mitigation_status"] is None
    assert result["note_proposed_plan"] == "new"
    assert result["note_proposed_status"] == "Incorrect Stock"
    assert "Ambiguous" in result["planning_issue"]
    assert "draft note" in result["planning_issue"]


@pytest.mark.parametrize("source", ["previous", "accepted", "notes"])
def test_positive_good_conflict_is_annotated_at_baseline_creation(source):
    result = row(**{source: entries((A, "Good stock", "unchanged"))})
    assert result["mitigation_status"] == "RSL>10M_Good stock"
    assert result["original_status"] == "Good stock"
    assert result["classification_conflict"] is True
    assert "positive" in result["classification_issue"]
    assert result["exposure_bdt"] == 5.0
    assert result["exposure_kl"] == 0.5


@pytest.mark.parametrize("exposure,conflict", [(0.0, False), (1e-15, True), (None, True)])
def test_good_conflicts_use_source_precision_and_known_measures(exposure, conflict):
    current = facts(A, exposure=exposure).with_columns(pl.lit(0.0).alias("exposure_kl"))
    result = row(current, previous=entries((A, "Good stock", "keep")))
    assert result["classification_conflict"] is conflict
    assert result["exposure_bdt"] == exposure
    assert result["mitigation_status"] == "RSL>10M_Good stock"


def test_blank_new_rows_never_become_good_and_current_manual_fields_are_not_reused():
    current = facts(A).with_columns(pl.lit("Good stock").alias("mitigation_status"),
                                   pl.lit("stale").alias("action_plan"),
                                   pl.lit(True).alias("classification_conflict"))
    result = row(current)
    assert result["mitigation_status"] is None
    assert result["action_plan"] is None
    assert result["original_status"] is None
    assert result["classification_conflict"] is False
    explicit = row(current, accepted=current)
    assert explicit["action_plan"] == "stale"
    assert explicit["classification_conflict"] is True


def test_missing_risk_and_unknown_label_remain_visible():
    result = row(facts(A, exposure=None), previous=entries((A, "unreviewed", None)))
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
    result = row(previous=pl.DataFrame({"batch_index": [A]}))
    assert result["mitigation_status"] is None
    assert result["action_plan"] is None
    assert result["planning_source"] == "previous_exact"

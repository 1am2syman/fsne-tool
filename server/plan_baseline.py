"""One working plan over current facts, shared by snapshots and exports.

Prior-month reference columns (`lm_action_plan`, `lm_mitigation_status`) match
exact `batch_index` against the previous calendar month (matching the planning
pages). Unaccepted rows start with a Rule A calculation-merit `mitigation_status`
and a blank `action_plan`, overlaid coherently by any current-month draft notes.
Accepted rows (including explicit clears) always win over calculated defaults
and draft notes.
"""
from __future__ import annotations

import polars as pl

from src.classification import annotate, canonical_status, suggest_status

from .errors import RunError

_KEY = "batch_index"
_PAIR = pl.Struct({"plan": pl.String, "status": pl.String, "original_status": pl.String})
_ALIASES = {
    "plan": ("action_plan", "action_plan_remarks"),
    "status": ("mitigation_status", "mitigation_status_category"),
}


def _keys(frame: pl.DataFrame, source: str) -> pl.DataFrame:
    if _KEY not in frame.columns:
        raise RunError(f"{source}: missing batch_index column")
    keys = frame.select(pl.col(_KEY).cast(pl.String))
    values = keys[_KEY]
    if values.null_count() or (values.str.strip_chars() == "").any():
        raise RunError(f"{source}: batch_index must not be blank")
    if values.n_unique() != frame.height:
        raise RunError(f"{source}: duplicate batch_index")
    return keys


def _entries(frame: pl.DataFrame | None, source: str) -> pl.DataFrame:
    if frame is None:
        return pl.DataFrame(schema={_KEY: pl.String, source: _PAIR})
    keys = _keys(frame, source)
    fields = frame.select(
        (pl.col(next(c for c in names if c in frame.columns)).cast(pl.String)
         if any(c in frame.columns for c in names) else pl.repeat(None, pl.len(), dtype=pl.String)
         ).alias(field)
        for field, names in _ALIASES.items()
    )
    # Normalize distinct labels through the shared policy; preserve source text
    # separately. Column presence wins over a populated but stale legacy alias.
    labels = {s: canonical_status(s) for s in fields["status"].drop_nulls().unique()}
    fields = fields.with_columns(
        pl.col("status").alias("original_status"),
        pl.col("status").replace_strict(labels, default=None, return_dtype=pl.String),
    )
    if "original_status" in frame.columns:
        original = frame["original_status"].cast(pl.String)
        original_labels = {s: canonical_status(s) for s in original.drop_nulls().unique()}
        fields = fields.with_columns(original.alias("saved_original")).with_columns(
            pl.when(pl.col("saved_original").is_not_null()
                    & pl.col("saved_original").replace_strict(
                        original_labels, default=None, return_dtype=pl.String,
                    ).eq_missing(pl.col("status")))
            .then(pl.col("saved_original")).otherwise(pl.col("original_status")).alias("original_status"),
        ).drop("saved_original")
    return keys.with_columns(fields.select(pl.struct(pl.all()).alias(source)).to_series())


def _field(pair: str, field: str) -> pl.Expr:
    return pl.col(pair).struct.field(field)


def _blank(value: pl.Expr) -> pl.Expr:
    return value.is_null() | (value.str.strip_chars() == "").fill_null(False)


def _saved_lm(frame: pl.DataFrame | None, prefix: str) -> pl.DataFrame:
    schema = {_KEY: pl.String, f"_{prefix}_lm_plan": pl.String, f"_{prefix}_lm_status": pl.String}
    if frame is None or not any(c in frame.columns for c in ("lm_action_plan", "lm_mitigation_status")):
        return pl.DataFrame(schema=schema)
    return frame.select(
        pl.col(_KEY).cast(pl.String),
        (pl.col("lm_action_plan").cast(pl.String) if "lm_action_plan" in frame.columns
         else pl.repeat(None, pl.len(), dtype=pl.String)).alias(f"_{prefix}_lm_plan"),
        (pl.col("lm_mitigation_status").cast(pl.String) if "lm_mitigation_status" in frame.columns
         else pl.repeat(None, pl.len(), dtype=pl.String)).alias(f"_{prefix}_lm_status"),
    )


def build_baseline(
    current: pl.DataFrame,
    previous: pl.DataFrame | None = None,
    accepted: pl.DataFrame | None = None,
    notes: pl.DataFrame | None = None,
    *,
    defaults: pl.DataFrame | None = None,
) -> pl.DataFrame:
    """Return current facts and one effective plan per exact ``batch_index``.

    - All supplied frames require unique, nonblank exact identities.
    - ``lm_action_plan`` and ``lm_mitigation_status`` come from an exact
      ``batch_index`` match to ``previous`` (preserving existing ``lm_*`` on
      ``current`` / ``accepted`` / ``defaults`` when ``previous`` is omitted).
    - Unaccepted rows start with ``defaults`` (when preserving an unaccepted
      legacy pre-v3 snapshot) or Rule A ``suggest_status(current)`` + blank
      ``action_plan``.
    - Current-month ``notes`` on unaccepted rows overlay the default as a
      coherent ``(action_plan, mitigation_status)`` pair.
    - ``accepted`` exact row presence overrides defaults and draft notes,
      including explicit clears; differing notes become unapplied
      ``note_proposed_status`` / ``note_proposed_plan`` proposals.
    - Classification diagnostics are recomputed from the effective plan and
      frozen facts. No input frame is mutated.
    """
    keys = _keys(current, "current")
    prior = _entries(previous, "previous")
    accepted_entries = _entries(accepted, "accepted")
    default_entries = _entries(defaults, "defaults")
    note_entries = _entries(notes, "notes")
    calculated = current.select(suggest_status(current).alias("_calc_status"))

    preserved_lm = current.select(
        (pl.col("lm_action_plan").cast(pl.String) if "lm_action_plan" in current.columns
         else pl.repeat(None, pl.len(), dtype=pl.String)).alias("_saved_lm_plan"),
        (pl.col("lm_mitigation_status").cast(pl.String) if "lm_mitigation_status" in current.columns
         else pl.repeat(None, pl.len(), dtype=pl.String)).alias("_saved_lm_status"),
    )
    accepted_lm = _saved_lm(accepted, "acc")
    default_lm = _saved_lm(defaults, "def")
    default_source = (
        defaults.select(
            pl.col(_KEY).cast(pl.String),
            (pl.col("planning_source").cast(pl.String) if "planning_source" in defaults.columns
             else pl.repeat(None, pl.len(), dtype=pl.String)).alias("_def_source"),
        )
        if defaults is not None
        else pl.DataFrame(schema={_KEY: pl.String, "_def_source": pl.String})
    )
    resolved = (
        keys.with_columns(calculated["_calc_status"], preserved_lm["_saved_lm_plan"], preserved_lm["_saved_lm_status"])
        .join(prior, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(accepted_entries, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(default_entries, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(accepted_lm, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(default_lm, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(default_source, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(note_entries, on=_KEY, how="left", validate="1:1", maintain_order="left")
    )

    accepted_row = pl.col("accepted").is_not_null()
    defaults_row = pl.col("defaults").is_not_null()
    note_plan = _field("notes", "plan")
    note_status = _field("notes", "status")
    note_orig = _field("notes", "original_status")
    has_note_plan = ~_blank(note_plan)
    has_note_status = ~_blank(note_status)
    has_note = has_note_plan | has_note_status
    has_calc = ~_blank(pl.col("_calc_status"))

    # On unaccepted rows, any populated current-month meeting draft overlays the
    # default as a coherent (action_plan, mitigation_status) pair. On accepted
    # rows, accepted values always win and differing draft notes stay unapplied.
    note_applied = ~accepted_row & has_note

    eff_plan = (
        pl.when(accepted_row).then(_field("accepted", "plan"))
        .when(note_applied).then(note_plan)
        .when(defaults_row).then(_field("defaults", "plan"))
        .otherwise(pl.lit(None, dtype=pl.String))
    )
    eff_status = (
        pl.when(accepted_row).then(_field("accepted", "status"))
        .when(note_applied).then(note_status)
        .when(defaults_row).then(_field("defaults", "status"))
        .otherwise(pl.col("_calc_status"))
    )
    eff_orig = (
        pl.when(accepted_row).then(_field("accepted", "original_status"))
        .when(note_applied).then(note_orig)
        .when(defaults_row).then(_field("defaults", "original_status"))
        .otherwise(pl.col("_calc_status"))
    )

    prop_plan = accepted_row & has_note_plan & (_field("accepted", "plan") != note_plan).fill_null(True)
    prop_status = accepted_row & has_note_status & (_field("accepted", "status") != note_status).fill_null(True)
    proposed = prop_plan | prop_status

    lm_plan = (_field("previous", "plan") if previous is not None
               else pl.coalesce("_saved_lm_plan", "_acc_lm_plan", "_def_lm_plan"))
    lm_status = (_field("previous", "status") if previous is not None
                 else pl.coalesce("_saved_lm_status", "_acc_lm_status", "_def_lm_status"))

    default_fallback_source = (
        pl.coalesce(
            pl.col("_def_source"),
            pl.when(~_blank(_field("defaults", "plan")) | ~_blank(_field("defaults", "status")))
            .then(pl.lit("previous_exact"))
            .otherwise(pl.lit("blank")),
        )
    )

    result = resolved.select(
        eff_plan.alias("action_plan"),
        eff_status.alias("mitigation_status"),
        lm_plan.alias("lm_action_plan"),
        lm_status.alias("lm_mitigation_status"),
        eff_orig.alias("original_status"),
        pl.when(accepted_row).then(pl.lit("accepted"))
        .when(note_applied & ~defaults_row & has_calc).then(pl.lit("calculated+notes"))
        .when(note_applied).then(pl.lit("notes"))
        .when(defaults_row).then(default_fallback_source)
        .when(has_calc).then(pl.lit("calculated"))
        .otherwise(pl.lit("blank")).alias("planning_source"),
        pl.when(proposed).then(pl.lit("Draft note differs from baseline"))
        .otherwise(pl.lit(None, dtype=pl.String)).alias("planning_issue"),
        pl.when(prop_status).then(note_status).otherwise(pl.lit(None, dtype=pl.String)).alias("note_proposed_status"),
        pl.when(prop_plan).then(note_plan).otherwise(pl.lit(None, dtype=pl.String)).alias("note_proposed_plan"),
    )
    return annotate(current.with_columns(result.get_columns()))

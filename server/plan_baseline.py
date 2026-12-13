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
_LM_TUPLE = pl.Struct({"plan": pl.String, "status": pl.String, "source": pl.String})
_LM_COLS = ("lm_action_plan", "lm_mitigation_status", "lm_source")
_ALIASES = {
    "plan": ("action_plan", "action_plan_remarks"),
    "status": ("mitigation_status", "mitigation_status_category"),
}


def canonical_key_series(frame: pl.DataFrame, column: str = _KEY) -> pl.Series:
    """Single canonical string identity projection shared by Polars, Excel and Python lookups.

    Uses Polars' native column-to-String cast (exact for Int64, shortest decimal
    for Float32/Float64, verbatim for String) so exports, joins, lookups and
    decisions never diverge across Polars vs Python float string formatting.
    """
    return frame[column].cast(pl.String)


def canonical_keys(frame: pl.DataFrame, column: str = _KEY) -> list[str]:
    """Canonical string identity list aligned 1:1 with frame rows."""
    return canonical_key_series(frame, column).to_list()


def _keys(frame: pl.DataFrame, source: str) -> pl.DataFrame:
    if _KEY not in frame.columns:
        raise RunError(f"{source}: missing batch_index column")
    keys = frame.select(canonical_key_series(frame, _KEY).alias(_KEY))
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


_ANNOTATION_COLS = (
    "classification_conflict",
    "classification_issue",
    "classification_unknown_status",
    "classification_incomplete_inputs",
    "exposure_bdt_missing",
    "exposure_kl_missing",
)


def _lm_tuple_frame(frame: pl.DataFrame | None, name: str, *, authoritative: bool = False) -> pl.DataFrame:
    """Project (lm_action_plan, lm_mitigation_status, lm_source) as one atomic struct per row.

    When ``authoritative`` is True (an explicit saved snapshot), every row in
    ``frame`` produces a struct even when LM columns are absent or blank so
    lower-priority frames (e.g. an inferred report carrying stale LM columns)
    cannot backfill blank snapshot rows.
    """
    schema = {_KEY: pl.String, name: _LM_TUPLE}
    if frame is None:
        return pl.DataFrame(schema=schema)
    if not authoritative and not any(c in frame.columns for c in _LM_COLS):
        return pl.DataFrame(schema=schema)
    plan_expr = (
        pl.col("lm_action_plan").cast(pl.String)
        if "lm_action_plan" in frame.columns
        else pl.repeat(None, pl.len(), dtype=pl.String)
    )
    status_expr = (
        pl.col("lm_mitigation_status").cast(pl.String)
        if "lm_mitigation_status" in frame.columns
        else pl.repeat(None, pl.len(), dtype=pl.String)
    )
    source_expr = (
        lm_source_expr(frame)
        if any(c in frame.columns for c in ("lm_source", "planning_source"))
        else pl.repeat(None, pl.len(), dtype=pl.String)
    )
    return frame.select(
        canonical_key_series(frame, _KEY).alias(_KEY),
        pl.struct(
            plan_expr.alias("plan"),
            status_expr.alias("status"),
            source_expr.alias("source"),
        ).alias(name),
    )


def _saved_source(frame: pl.DataFrame | None, prefix: str) -> pl.DataFrame:
    schema = {_KEY: pl.String, f"_{prefix}_source": pl.String}
    if frame is None or "planning_source" not in frame.columns:
        return pl.DataFrame(schema=schema)
    return frame.select(
        canonical_key_series(frame, _KEY).alias(_KEY),
        pl.col("planning_source").cast(pl.String).alias(f"_{prefix}_source"),
    )


def lm_source_value(
    explicit_lm_source: object,
    planning_source: object = None,
    *,
    has_lm: bool = True,
) -> str | None:
    """Canonical LM match provenance ('exact' / 'fallback' / None) for one row."""
    if not has_lm:
        return None
    explicit = None if explicit_lm_source is None else str(explicit_lm_source).strip()
    src = None if planning_source is None else str(planning_source).strip()
    if explicit == "fallback" or (src is not None and "previous_fallback" in src):
        return "fallback"
    if explicit == "exact" or (src is not None and "previous_exact" in src):
        return "exact"
    return None


def lm_source_expr(frame: pl.DataFrame) -> pl.Expr:
    """Vectorized LM match provenance ('exact' / 'fallback' / None), matching lm_source_value."""
    if "lm_source" in frame.columns:
        explicit = pl.col("lm_source").cast(pl.String).str.strip_chars().replace("", None)
        explicit = pl.when(explicit.is_in(["exact", "fallback"])).then(explicit).otherwise(pl.lit(None, dtype=pl.String))
    else:
        explicit = pl.repeat(None, pl.len(), dtype=pl.String)
    if "planning_source" in frame.columns:
        ps = pl.col("planning_source").cast(pl.String).str.strip_chars()
        ps_fallback = ps.str.contains("previous_fallback", literal=True).fill_null(False)
        ps_exact = ps.str.contains("previous_exact", literal=True).fill_null(False)
        return (
            pl.when(ps_fallback | (explicit == "fallback").fill_null(False)).then(pl.lit("fallback"))
            .when(explicit.is_not_null()).then(explicit)
            .when(ps_exact).then(pl.lit("exact"))
            .otherwise(pl.lit(None, dtype=pl.String))
        )
    return explicit


def build_baseline(
    current: pl.DataFrame,
    previous: pl.DataFrame | None = None,
    accepted: pl.DataFrame | None = None,
    notes: pl.DataFrame | None = None,
    *,
    defaults: pl.DataFrame | None = None,
    saved_lm: pl.DataFrame | None = None,
    clear_lm: bool = False,
    exclude_fallback_lm: bool = False,
    diagnostic_facts: pl.DataFrame | None = None,
    diagnostic_drop_columns: set[str] | frozenset[str] | None = None,
) -> pl.DataFrame:
    """Return current facts and one effective plan per exact ``batch_index``.

    - All supplied frames require unique, nonblank exact identities.
    - ``lm_action_plan`` and ``lm_mitigation_status`` come from an exact
      ``batch_index`` match to ``previous`` (or stay empty when ``clear_lm`` is
      set, e.g. explicit history override; otherwise legitimate saved ``lm_*``
      on ``current`` / ``accepted`` / ``defaults`` / ``saved_lm`` is preserved
      when ``previous`` is omitted). ``lm_source`` independently persists
      ``"exact"`` or ``"fallback"`` provenance so fallback LM stays identifiable
      across subsequent acceptances and rebuilds even without a prior-month
      file, while stored exact LM reaches provisional v3 exports independently
      of current-entry acceptance.
    - Unaccepted rows start with ``defaults`` (when preserving an unaccepted
      legacy pre-v3 snapshot) or Rule A ``suggest_status`` + blank
      ``action_plan``.
    - Current-month ``notes`` on unaccepted rows overlay the default as a
      coherent ``(action_plan, mitigation_status)`` pair.
    - ``accepted`` exact row presence overrides defaults and draft notes,
      including explicit clears; differing notes become unapplied
      ``note_proposed_status`` / ``note_proposed_plan`` proposals.
    - Classification diagnostics are recomputed from the effective plan and
      frozen facts. When ``diagnostic_facts`` is supplied (the aligned
      authoritative snapshot in ``current``'s row order), ``suggest_status`` and
      ``annotate`` evaluate on those unaltered authoritative facts plus the
      effective plan so Excel presentation cannot alter policy diagnostics.
    - No input frame is mutated.
    """
    keys = _keys(current, "current")
    prior = _entries(previous, "previous")
    accepted_entries = _entries(accepted, "accepted")
    default_entries = _entries(defaults, "defaults")
    note_entries = _entries(notes, "notes")
    drop_cols = [c for c in (diagnostic_drop_columns or ()) if c in current.columns]
    if diagnostic_facts is not None:
        if diagnostic_facts.height != current.height:
            raise RunError("diagnostic_facts row count differs from current facts")
        diag_current = diagnostic_facts
    else:
        diag_current = current.drop(drop_cols) if drop_cols else current
    calculated = diag_current.select(suggest_status(diag_current).alias("_calc_status"))

    cur_lm = _lm_tuple_frame(current, "_cur_lm")
    acc_lm = _lm_tuple_frame(accepted, "_acc_lm")
    def_lm = _lm_tuple_frame(defaults, "_def_lm")
    ref_lm = _lm_tuple_frame(saved_lm, "_ref_lm", authoritative=True)
    default_source = _saved_source(defaults, "def")
    resolved = (
        keys.with_columns(calculated["_calc_status"])
        .join(prior, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(accepted_entries, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(default_entries, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(cur_lm, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(acc_lm, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(def_lm, on=_KEY, how="left", validate="1:1", maintain_order="left")
        .join(ref_lm, on=_KEY, how="left", validate="1:1", maintain_order="left")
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

    # Choose saved LM (plan, status, provenance) as one atomic row tuple so a
    # snapshot's exact provenance can never pair with stale inferred-report text.
    chosen_lm = pl.coalesce("_acc_lm", "_def_lm", "_ref_lm", "_cur_lm")
    raw_lm_plan = chosen_lm.struct.field("plan")
    raw_lm_status = chosen_lm.struct.field("status")
    saved_lm_source = chosen_lm.struct.field("source")
    is_saved_fallback = (saved_lm_source == "fallback").fill_null(False)
    if clear_lm:
        lm_plan = pl.lit(None, dtype=pl.String)
        lm_status = pl.lit(None, dtype=pl.String)
        lm_source = pl.lit(None, dtype=pl.String)
    elif previous is not None:
        lm_plan = _field("previous", "plan")
        lm_status = _field("previous", "status")
        has_prev_lm = ~_blank(lm_plan) | ~_blank(lm_status)
        lm_source = pl.when(has_prev_lm).then(pl.lit("exact")).otherwise(pl.lit(None, dtype=pl.String))
    else:
        has_raw_lm = ~_blank(raw_lm_plan) | ~_blank(raw_lm_status)
        if exclude_fallback_lm:
            lm_plan = pl.when(is_saved_fallback).then(pl.lit(None, dtype=pl.String)).otherwise(raw_lm_plan)
            lm_status = pl.when(is_saved_fallback).then(pl.lit(None, dtype=pl.String)).otherwise(raw_lm_status)
            lm_source = (
                pl.when(is_saved_fallback | ~has_raw_lm)
                .then(pl.lit(None, dtype=pl.String))
                .otherwise(saved_lm_source)
            )
        else:
            lm_plan = raw_lm_plan
            lm_status = raw_lm_status
            lm_source = pl.when(has_raw_lm).then(saved_lm_source).otherwise(pl.lit(None, dtype=pl.String))

    default_fallback_source = (
        pl.coalesce(
            pl.col("_def_source"),
            pl.when(~_blank(_field("defaults", "plan")) | ~_blank(_field("defaults", "status")))
            .then(pl.lit("legacy_provisional"))
            .otherwise(pl.lit("blank")),
        )
    )

    result = resolved.select(
        eff_plan.alias("action_plan"),
        eff_status.alias("mitigation_status"),
        lm_plan.alias("lm_action_plan"),
        lm_status.alias("lm_mitigation_status"),
        lm_source.alias("lm_source"),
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
    effective = current.with_columns(result.get_columns())
    if diagnostic_facts is not None:
        plan_cols = ("action_plan", "mitigation_status", "original_status",
                     "action_plan_remarks", "mitigation_status_category")
        diag_input = diagnostic_facts.drop([c for c in plan_cols if c in diagnostic_facts.columns]).with_columns(
            result["action_plan"], result["mitigation_status"], result["original_status"],
        )
        diag = annotate(diag_input).select(_ANNOTATION_COLS)
        return effective.with_columns(diag.get_columns())
    if drop_cols:
        diag = annotate(effective.drop(drop_cols)).select(_ANNOTATION_COLS)
        return effective.with_columns(diag.get_columns())
    return annotate(effective)

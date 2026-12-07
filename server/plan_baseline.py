"""One working plan over current facts, shared by snapshots and exports."""
from __future__ import annotations

import polars as pl

from src.classification import annotate, canonical_status
from src.movement import batch_key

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
    return value.is_null() | (value.str.strip_chars() == "")


def build_baseline(
    current: pl.DataFrame,
    previous: pl.DataFrame | None = None,
    accepted: pl.DataFrame | None = None,
    notes: pl.DataFrame | None = None,
) -> pl.DataFrame:
    """Return current facts and one effective plan per exact ``batch_index``.

    All supplied frames require unique, nonblank exact identities. Legacy
    planning column names are accepted; canonical column presence takes priority
    even when its cells are null. ``current`` supplies facts only: manual fields
    are replaced, never treated as accepted unless passed as ``accepted`` too.

    Previous exact rows win, including blank pairs. Otherwise movement.batch_key
    may inherit a single distinct whole source pair (including null fields).
    Different pairs are ambiguous; neither cell is chosen. Identical pairs on
    several prior identities are safe; differing original text is conservative
    ambiguity so no original label or remark is arbitrarily discarded.

    Accepted exact row presence overrides inheritance, including explicit clears.
    Notes fill blank unaccepted fields only; disagreements become unapplied
    note_proposed_status/plan. Accepted clears and ambiguous inheritance are not
    empty drafts and cannot be filled by notes. Blank notes never clear entries.
    Remarks retain their exact spacing. original_status is the effective source
    label before canonicalization; lm_* retain the selected previous pair. A
    saved original_status survives rebuilding only while it still canonicalizes
    to the source status, so later edits cannot retain an unrelated old label.

    planning_source is blank, previous_exact, previous_fallback, accepted, notes,
    or previous_exact/previous_fallback+notes when notes fill inherited blanks.
    planning_issue flags ambiguous history and unapplied note disagreements;
    classification diagnostics are recomputed from the effective plan and facts.
    No input frame is mutated; row order and current fact columns are retained.
    """
    keys = _keys(current, "current")
    prior = _entries(previous, "previous")
    accepted_entries = _entries(accepted, "accepted")
    note_entries = _entries(notes, "notes")

    fallback = (prior.with_columns(batch_key().alias("short_key"))
                .group_by("short_key")
                .agg(pl.col("previous").n_unique().alias("pair_count"),
                     pl.col("previous").first().alias("fallback")))
    resolved = (keys.with_columns(batch_key().alias("short_key"))
                .join(prior, on=_KEY, how="left", validate="1:1", maintain_order="left")
                .join(fallback, on="short_key", how="left", validate="m:1", maintain_order="left")
                .join(accepted_entries, on=_KEY, how="left", validate="1:1", maintain_order="left")
                .join(note_entries, on=_KEY, how="left", validate="1:1", maintain_order="left"))
    exact = pl.col("previous").is_not_null()
    unique = (pl.col("pair_count") == 1).fill_null(False)
    accepted_row = pl.col("accepted").is_not_null()
    ambiguous = ~exact & (pl.col("pair_count") > 1).fill_null(False)
    resolved = resolved.with_columns(
        pl.when(exact).then(pl.col("previous"))
        .when(unique).then(pl.col("fallback")).otherwise(pl.lit(None, dtype=_PAIR)).alias("inherited"),
        pl.when(accepted_row).then(pl.lit("accepted"))
        .when(exact).then(pl.lit("previous_exact"))
        .when(unique).then(pl.lit("previous_fallback"))
        .otherwise(pl.lit("blank")).alias("planning_source"),
        ambiguous.alias("ambiguous"),
    ).with_columns(
        pl.when(accepted_row).then(pl.col("accepted"))
        .otherwise(pl.col("inherited")).alias("effective"),
    )

    fills = {}
    proposals = {}
    for field in ("plan", "status"):
        value, note = _field("effective", field), _field("notes", field)
        fills[field] = ~accepted_row & ~pl.col("ambiguous") & _blank(value) & ~_blank(note)
        proposals[field] = (~_blank(note) & ~fills[field]
                            & (value != note).fill_null(True))
    filled = fills["plan"] | fills["status"]
    proposed = proposals["plan"] | proposals["status"]
    result = resolved.select(
        pl.when(fills["plan"]).then(_field("notes", "plan"))
        .otherwise(_field("effective", "plan")).alias("action_plan"),
        pl.when(fills["status"]).then(_field("notes", "status"))
        .otherwise(_field("effective", "status")).alias("mitigation_status"),
        _field("inherited", "plan").alias("lm_action_plan"),
        _field("inherited", "status").alias("lm_mitigation_status"),
        pl.when(fills["status"]).then(_field("notes", "original_status"))
        .otherwise(_field("effective", "original_status")).alias("original_status"),
        pl.when(filled & (pl.col("planning_source") == "blank")).then(pl.lit("notes"))
        .when(filled).then(pl.col("planning_source") + pl.lit("+notes"))
        .otherwise(pl.col("planning_source")).alias("planning_source"),
        pl.when(pl.col("ambiguous") & proposed)
        .then(pl.lit("Ambiguous previous planning pair; draft note differs from baseline"))
        .when(pl.col("ambiguous")).then(pl.lit("Ambiguous previous planning pair"))
        .when(proposed).then(pl.lit("Draft note differs from baseline"))
        .otherwise(pl.lit(None, dtype=pl.String)).alias("planning_issue"),
        pl.when(proposals["status"]).then(_field("notes", "status")).alias("note_proposed_status"),
        pl.when(proposals["plan"]).then(_field("notes", "plan")).alias("note_proposed_plan"),
    )
    return annotate(current.with_columns(result.get_columns()))

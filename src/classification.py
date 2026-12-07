"""Classification consistency over frozen facts, independent of drawing thresholds.

Labels never change calculated amounts. Unknown labels remain reviewable, and a
Good label is valid only with two known zero exposure amounts and no contrary
source evidence. Annotation preserves every original column, including labels.
"""
from dataclasses import dataclass

import polars as pl

from .stock_categories import category, status_column

STATUS_VALUES = (
    "Actionable", "Not actionable", "Incorrect Stock", "RSL>10M_Good stock",
)
_STATUS_ALIASES = {
    "actionable": STATUS_VALUES[0],
    "not actionable": STATUS_VALUES[1],
    "non actionable": STATUS_VALUES[1],
    "incorrect stock": STATUS_VALUES[2],
    "rsl>10m_good stock": STATUS_VALUES[3],
    "good stock": STATUS_VALUES[3],
}
_EXPOSURE = {"bdt": ("exposure_bdt", "exposure"), "kl": ("exposure_kl", "exp_vol")}
_LND = {"bdt": ("lnd_fc_bdt", "lnd"), "kl": ("lnd_fc_kl", "lnd_vol")}
# These inputs are retained by reports/history. Absent fields permit thin fact
# frames; present but invalid fields must not certify a calculated zero as safe.
_INPUTS = (
    ("avg_sec_m", "avg_sec"),
    ("total_closing_stock_kl", "Closing Stock"),
    ("total_closing_stock_bdt", "DB Landing value"),
    ("rsl_days",),
)


def canonical_status(value: object) -> str | None:
    """Normalize recognized legacy labels; retain unknown text for review.

    Unclassified is the display name for a blank label, not a valid status.
    """
    if value is None:
        return None
    text = str(value).strip()
    lower = text.lower()
    if not text or lower == "unclassified":
        return None
    if lower.startswith("actionable -"):
        return STATUS_VALUES[0]
    return _STATUS_ALIASES.get(lower, text)


def _number(frame: pl.DataFrame, names: tuple[str, ...]) -> pl.Expr:
    # Schema precedence is deliberate: a null authoritative measure must not be
    # silently replaced by a stale alias from a joined table.
    name = next((name for name in names if name in frame.columns), None)
    return pl.col(name).cast(pl.Float64, strict=False) if name else pl.repeat(None, pl.len(), dtype=pl.Float64)


def _known(value: pl.Expr) -> pl.Expr:
    return value.is_finite().fill_null(False)


def _incomplete_inputs(frame: pl.DataFrame) -> pl.Expr:
    checks = []
    for names in _INPUTS:
        if any(name in frame.columns for name in names):
            value = _number(frame, names)
            valid = _known(value)
            if names != ("rsl_days",):
                valid = valid & (value >= 0).fill_null(False)
            checks.append(~valid)
    return pl.any_horizontal(checks) if checks else pl.lit(False)


@dataclass(frozen=True)
class _Policy:
    category: pl.Expr
    conflict: pl.Expr
    issue: pl.Expr
    incomplete: pl.Expr
    unknown: pl.Expr


def _policy(frame: pl.DataFrame) -> _Policy:
    status = status_column(frame).cast(pl.String).str.strip_chars()
    label = category(status)
    blank = status.is_null() | status.str.to_lowercase().is_in(["", "unclassified"])
    unknown = (label == "Unclassified") & ~blank
    good = label == "Good stock"
    exposure = [_number(frame, names) for names in _EXPOSURE.values()]
    lnd = [_number(frame, names) for names in _LND.values()]
    positive = pl.any_horizontal([(_known(v) & (v > 0)).fill_null(False) for v in exposure + lnd])
    missing = pl.any_horizontal([~_known(v) for v in exposure])
    # Missing optional LND fields do not invalidate thin exposure-only frames,
    # but explicitly invalid LND amounts are contrary evidence in full reports.
    lnd_checks = [
        ~_known(_number(frame, names)) for names in _LND.values()
        if any(name in frame.columns for name in names)
    ]
    invalid_lnd = pl.any_horizontal(lnd_checks) if lnd_checks else pl.lit(False)
    negative = pl.any_horizontal([(_known(v) & (v < 0)).fill_null(False) for v in exposure + lnd])
    incomplete = _incomplete_inputs(frame)
    conflict = good & (positive | missing | invalid_lnd | negative | incomplete)
    issue = (pl.when(unknown).then(pl.lit("Unknown classification"))
             .when(good & positive).then(pl.lit("Good stock has positive exposure or LND"))
             .when(good & missing).then(pl.lit("Good stock has missing exposure amounts"))
             .when(good & (invalid_lnd | negative)).then(pl.lit("Good stock has invalid risk amounts"))
             .when(good & incomplete).then(pl.lit("Good stock has incomplete source inputs"))
             .otherwise(pl.lit(None, dtype=pl.String)))
    return _Policy(label, conflict, issue, incomplete, unknown)


def annotate(frame: pl.DataFrame) -> pl.DataFrame:
    """Add/recompute diagnostics without replacing original labels or amounts.

    Missing flags describe unavailable/nonfinite calculated amounts, separately
    from source completeness and label consistency. Known amounts in the other
    unit remain usable. Negative finite amounts remain visible for investigation.
    """
    policy = _policy(frame)
    return frame.with_columns(
        policy.conflict.alias("classification_conflict"),
        policy.issue.alias("classification_issue"),
        policy.unknown.alias("classification_unknown_status"),
        policy.incomplete.alias("classification_incomplete_inputs"),
        *[(~_known(_number(frame, names))).alias(f"exposure_{unit}_missing")
          for unit, names in _EXPOSURE.items()],
    )


def report_category(frame: pl.DataFrame) -> pl.Expr:
    """Derive a display category from current facts, even without annotation.

    Recompute instead of trusting potentially stale annotation after plan edits.
    Unknown/blank classifications remain Unclassified; only inconsistent Good
    labels enter Classification conflict.
    """
    policy = _policy(frame)
    return (pl.when(policy.conflict).then(pl.lit("Classification conflict"))
            .otherwise(policy.category).alias("category"))


def coverage(frame: pl.DataFrame) -> dict:
    """JSON diagnostics over rows and independent BDT/KL calculated measures.

    Unit totals are gross signed sums of finite frozen amounts across every
    category. Conflict/unclassified totals are subsets, never additional amounts.
    An empty known subset sums to zero and carries known_rows=0. Source-input
    uncertainty is reported separately; a finite calculated zero is not proof
    of safe Good stock. No per-row Python functions or renderer cutoffs are used.
    """
    policy = _policy(frame)
    counts = frame.select(
        pl.len().alias("rows"),
        policy.conflict.sum().alias("conflict_rows"),
        (policy.category == "Unclassified").sum().alias("unclassified_rows"),
        policy.unknown.sum().alias("unknown_status_rows"),
        policy.incomplete.sum().alias("incomplete_input_rows"),
    ).row(0, named=True)
    units = {}
    for unit, names in _EXPOSURE.items():
        amount = _number(frame, names)
        known = _known(amount)
        units[unit] = frame.select(
            known.sum().alias("known_rows"),
            (~known).sum().alias("missing_rows"),
            amount.filter(known).sum().alias("known_total"),
            amount.filter(known & policy.conflict).sum().alias("conflict_known_total"),
            amount.filter(known & (policy.category == "Unclassified")).sum().alias("unclassified_known_total"),
        ).row(0, named=True)
    return {**counts, "units": units}

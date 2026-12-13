"""Classification consistency over frozen facts, independent of drawing thresholds.

Labels never change calculated amounts. Unknown labels remain reviewable, and a
Good label is valid only with two known zero exposure amounts and no contrary
source evidence. On fresh >10M stock (rsl_days > 300), genuinely absent demand
history (null/blank avg_sec_m) still counts in incomplete-input coverage but
does not contradict Good stock because the FSNE schedule assigns zero risk.
Annotation preserves every original column, including labels.
"""
from dataclasses import dataclass

import polars as pl

from .stock_categories import category, status_column

STATUS_VALUES = (
    "Actionable", "Not actionable", "Incorrect Stock", "RSL>10M_Good stock",
)
GOOD_PLAN_PLACEHOLDERS = frozenset({"rsl>10m_good stock", "good stock", "good"})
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
_RSL_NOT_ACTIONABLE_DAYS = 90
_RSL_GOOD_DAYS = 300
_DEMAND_INPUT = ("avg_sec_m", "avg_sec")
# These inputs are retained by reports/history. Absent fields permit thin fact
# frames; present but invalid fields must not certify a calculated zero as safe.
_INPUT_SPECS = (
    ("Closing stock KL", ("total_closing_stock_kl", "Closing Stock"), True),
    ("Closing stock BDT", ("total_closing_stock_bdt", "DB Landing value"), True),
    ("RSL days", ("rsl_days",), False),
)
_DEMAND_LABEL = "Sales rate (avg_sec_m)"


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


def _has_any(frame: pl.DataFrame, names: tuple[str, ...]) -> bool:
    return any(name in frame.columns for name in names)


def _number(frame: pl.DataFrame, names: tuple[str, ...]) -> pl.Expr:
    # Schema precedence is deliberate: a null authoritative measure must not be
    # silently replaced by a stale alias from a joined table.
    name = next((name for name in names if name in frame.columns), None)
    return pl.col(name).cast(pl.Float64, strict=False) if name else pl.repeat(None, pl.len(), dtype=pl.Float64)


def _known(value: pl.Expr) -> pl.Expr:
    return value.is_finite().fill_null(False)


def _absent(frame: pl.DataFrame, name: str) -> pl.Expr:
    raw = pl.col(name)
    if frame.schema[name] == pl.String:
        return raw.is_null() | (raw.str.strip_chars() == "").fill_null(False)
    return raw.is_null()


def _corrupt_number(frame: pl.DataFrame, names: tuple[str, ...]) -> pl.Expr:
    """True for NaN/Inf or nonblank cells that fail numeric conversion."""
    name = next((n for n in names if n in frame.columns), None)
    if name is None:
        return pl.repeat(False, pl.len(), dtype=pl.Boolean)
    num = pl.col(name).cast(pl.Float64, strict=False)
    nonfinite = (num.is_nan() | num.is_infinite()).fill_null(False)
    unparseable = (~_absent(frame, name)) & num.is_null()
    return nonfinite | unparseable


def _input_specs(frame: pl.DataFrame) -> list[tuple[str, pl.Expr, pl.Expr, pl.Expr]]:
    """Shared per-input completeness rules for Good-stock validation and UI diagnostics.

    Each item is ``(label, any_incomplete, blocking_missing, blocking_invalid)``.
    On full reports (frames carrying ``rsl_days``), both closing-stock inputs and
    the demand column are expected through their supported aliases: absent stock
    columns block Good stock, and an absent demand column is counted in
    incomplete-input coverage. Thin exposure-only frames lacking ``rsl_days``
    retain compatibility by checking only present input columns.

    Fresh >10M stock (``rsl_days > 300``) without prior secondary-sales history
    has a genuinely absent ``avg_sec_m`` and zero FSNE risk by rule; it stays in
    ``any_incomplete`` coverage without blocking Good stock. Corrupt, negative,
    or non-finite demand rates still block Good stock.
    """
    has_rsl = "rsl_days" in frame.columns
    rsl_num = _number(frame, ("rsl_days",))
    always_true = pl.repeat(True, pl.len(), dtype=pl.Boolean)
    always_false = pl.repeat(False, pl.len(), dtype=pl.Boolean)
    rsl_over_10m = (
        _known(rsl_num) & (rsl_num > _RSL_GOOD_DAYS).fill_null(False)
        if has_rsl
        else always_false
    )
    specs: list[tuple[str, pl.Expr, pl.Expr, pl.Expr]] = []
    for label, names, non_negative in _INPUT_SPECS:
        col = next((name for name in names if name in frame.columns), None)
        if col is None:
            if has_rsl:
                specs.append((label, always_true, always_true, always_false))
            continue
        absent = _absent(frame, col)
        num = pl.col(col).cast(pl.Float64, strict=False)
        valid = _known(num) & ((num >= 0).fill_null(False) if non_negative else pl.lit(True))
        specs.append((label, ~valid, absent, (~absent) & (~valid)))

    demand_col = next((name for name in _DEMAND_INPUT if name in frame.columns), None)
    if demand_col is None:
        if has_rsl:
            specs.append((_DEMAND_LABEL, always_true, ~rsl_over_10m, always_false))
    else:
        absent = _absent(frame, demand_col)
        num = pl.col(demand_col).cast(pl.Float64, strict=False)
        valid = _known(num) & (num >= 0).fill_null(False)
        specs.append((_DEMAND_LABEL, ~valid, absent & (~rsl_over_10m), (~absent) & (~valid)))
    return specs


def _incomplete_inputs(frame: pl.DataFrame) -> tuple[pl.Expr, pl.Expr]:
    """Return (any_incomplete, blocking_incomplete) over source inputs."""
    specs = _input_specs(frame)
    always_false = pl.repeat(False, pl.len(), dtype=pl.Boolean)
    all_checks = [any_inc for _, any_inc, _, _ in specs]
    blocking_checks = [missing | invalid for _, _, missing, invalid in specs]
    return (
        pl.any_horizontal(all_checks) if all_checks else always_false,
        pl.any_horizontal(blocking_checks) if blocking_checks else always_false,
    )


def blocking_input_diagnostics(frame: pl.DataFrame) -> tuple[list[list[str]], list[list[str]]]:
    """Return per-row (missing_inputs, invalid_inputs) using the shared Good-stock policy.

    Separates absent/blank source fields from present negative, non-finite, or
    unparseable values so staff are never sent looking for empty cells when an
    input is corrupt or negative.
    """
    if frame.is_empty():
        return [], []
    specs = _input_specs(frame)
    select_exprs = [
        *[missing.alias(f"m_{i}") for i, (_, _, missing, _) in enumerate(specs)],
        *[invalid.alias(f"v_{i}") for i, (_, _, _, invalid) in enumerate(specs)],
    ]
    flags = frame.select(select_exprs) if select_exprs else pl.DataFrame()
    missing_rows: list[list[str]] = []
    invalid_rows: list[list[str]] = []
    for row_idx in range(frame.height):
        missing_rows.append([label for i, (label, _, _, _) in enumerate(specs) if flags.item(row_idx, f"m_{i}")])
        invalid_rows.append([label for i, (label, _, _, _) in enumerate(specs) if flags.item(row_idx, f"v_{i}")])
    return missing_rows, invalid_rows


@dataclass(frozen=True)
class _Policy:
    category: pl.Expr
    conflict: pl.Expr
    issue: pl.Expr
    incomplete: pl.Expr
    unknown: pl.Expr
    good_valid: pl.Expr
    suggested: pl.Expr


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
    has_rsl = "rsl_days" in frame.columns
    # On full reports (with rsl_days), both LND measures must be present and
    # finite; thin exposure-only frames lacking rsl_days check only present LND.
    lnd_checks = [
        ~_known(_number(frame, names)) for names in _LND.values()
        if has_rsl or _has_any(frame, names)
    ]
    invalid_lnd = pl.any_horizontal(lnd_checks) if lnd_checks else pl.repeat(False, pl.len(), dtype=pl.Boolean)
    negative = pl.any_horizontal([(_known(v) & (v < 0)).fill_null(False) for v in exposure + lnd])
    corrupt_risk = pl.any_horizontal([
        _corrupt_number(frame, names) for names in (*_EXPOSURE.values(), *_LND.values())
    ])
    rsl = _number(frame, ("rsl_days",))
    rsl_known = _known(rsl) if has_rsl else pl.repeat(False, pl.len(), dtype=pl.Boolean)
    rsl_over_10m = rsl_known & (rsl > _RSL_GOOD_DAYS).fill_null(False)
    rsl_not_over_10m = rsl_known & (rsl <= _RSL_GOOD_DAYS).fill_null(False)
    incomplete, blocking_incomplete = _incomplete_inputs(frame)
    # Full reports (with rsl_days) require rsl_days > 300, both LND measures,
    # and both stock inputs for Good stock; thin exposure-only frames without
    # rsl_days retain zero-risk validation only.
    good_valid = ~(positive | missing | invalid_lnd | negative | blocking_incomplete | rsl_not_over_10m)
    conflict = good & ~good_valid
    # Report every active Good-stock violation rather than letting positive
    # exposure mask rsl_days <= 300 (which always forces exposure_kl > 0).
    conflict_clauses = pl.concat_str(
        [
            pl.when(rsl_not_over_10m).then(pl.lit("requires >10M RSL (rsl_days > 300)")),
            pl.when(positive).then(pl.lit("has positive exposure or LND")),
            pl.when(missing).then(pl.lit("has missing exposure amounts")),
            pl.when(invalid_lnd | negative).then(pl.lit("has invalid risk amounts")),
            pl.when(blocking_incomplete).then(pl.lit("has incomplete source inputs")),
        ],
        separator="; ",
        ignore_nulls=True,
    )
    issue = (
        pl.when(unknown).then(pl.lit("Unknown classification"))
        .when(conflict).then(pl.lit("Good stock ") + conflict_clauses)
        .otherwise(pl.lit(None, dtype=pl.String))
    )
    risk_suggest_ok = positive & ~negative & ~corrupt_risk & rsl_known
    suggested = (
        pl.when(good_valid & rsl_over_10m).then(pl.lit(STATUS_VALUES[3]))
        .when(risk_suggest_ok & (rsl <= _RSL_NOT_ACTIONABLE_DAYS).fill_null(False)).then(pl.lit(STATUS_VALUES[1]))
        .when(risk_suggest_ok).then(pl.lit(STATUS_VALUES[0]))
        .otherwise(pl.lit(None, dtype=pl.String))
    )
    return _Policy(label, conflict, issue, incomplete, unknown, good_valid, suggested)


def good_eligible(frame: pl.DataFrame) -> pl.Expr:
    """True where frozen facts satisfy every Good-stock requirement."""
    return _policy(frame).good_valid.alias("good_valid")


def suggest_status(frame: pl.DataFrame) -> pl.Expr:
    """Rule A calculation-merit status with explicit None (Unclassified) fallback.

    - Finite rsl_days > 300, zero finite Exposure and LND in both units, and
      valid required inputs -> RSL>10M_Good stock.
    - Known positive Exposure or LND (with no negative/nonfinite risk anomaly)
      and finite rsl_days -> Not actionable (<= 90) or Actionable (> 90).
    - Insufficient or contradictory evidence -> None (displayed as Unclassified).
    """
    return _policy(frame).suggested.alias("suggested_status")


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
    unclassified = policy.category == "Unclassified"
    for unit, names in _EXPOSURE.items():
        amount = _number(frame, names)
        known = _known(amount)
        units[unit] = frame.select(
            known.sum().alias("known_rows"),
            (~known).sum().alias("missing_rows"),
            amount.filter(known).sum().alias("known_total"),
            amount.filter(known & policy.conflict).sum().alias("conflict_known_total"),
            amount.filter(known & unclassified).sum().alias("unclassified_known_total"),
            (known & unclassified).sum().alias("unclassified_known_rows"),
            ((~known) & unclassified).sum().alias("unclassified_missing_rows"),
        ).row(0, named=True)
    return {**counts, "units": units}

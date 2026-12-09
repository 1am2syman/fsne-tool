"""Inventory Evolution: month-to-month stock flow graphs for the five Sankey lenses.

A batch's stock is carried month to month by its batch total first; its category mix is then
explained from the two snapshots. Every carried amount belongs to a lineage, one per batch and
month in which the batch grew:

    alive(lineage, month) = growth in its entry month x product of keep ratios since
    keep(batch, month)    = min(1, stock this month / stock last month)

so every lens reduces to Polars joins over a (lineage x month) table, with no per-slice loop.

    uv run python -m src.evolution --history-dir history --data-dir sample_input --output-dir output/evolution
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import shutil
import threading
import time
import weakref
from pathlib import Path

import polars as pl

from .classification import annotate, coverage, report_category
from .filter_facts import count_facts
from .io import EXCEL_SUFFIXES, resolve_path
from .io import date as parse_date
from .movement import batch_key
from .saved_reports import (
    canonical_history_sources,
    publication_scope,
    read_saved_report,
)
from .stock_categories import CATEGORIES as STOCK_CATEGORIES
from .stock_categories import category

EPS = 0.0  # strict business positivity; display cutoffs are applied only in _assemble
CR = 1e7
RSL_ORDER = [">10M", "6M–10M", "3M–6M", "<3M", "Unknown"]
RSL_COLOR = {"<3M": "#DC2626", "3M–6M": "#F59E0B", "6M–10M": "#2563EB", ">10M": "#059669", "Unknown": "#64748B"}
# Policy order, top to bottom, for category nodes and for the bands in each month pillar; Added/New always sorts after these.
CATEGORIES = [
    ("sales_push", "Sales push", "#2f80ed"),
    ("rotation", "Rotation", "#9b51e0"),
    ("strategic_misc", "Strategic Misc", "#8b5cf6"),
    ("incorrect_stock", "Incorrect stock", "#f2994a"),
    ("tbc", "TBC", "#f2c94c"),
    ("not_actionable", "Not actionable", "#27ae60"),
    ("good_stock", "Good stock", "#059669"),
    ("classification_conflict", "Classification conflict", "#9a7428"),
    ("unclassified", "Unclassified", "#64748B"),
]
CATEGORY_ORDER = {key: i + 1 for i, (key, _, _) in enumerate(CATEGORIES)}
CATEGORY_INFO = {key: (label, color) for key, label, color in CATEGORIES}
EXITS = {
    "resolved": ("Observed reduction", "#00a896", 91),
    "sec_sales": ("Sec Sales", "#00A896", 91),
    "sales_unavailable": ("Sales unavailable", "#94A3B8", 91.5),
    "rotated_adjusted": ("Other/unattributed reduction", "#64748B", 92),
    "scope_exit": ("Left selected scope", "#7c6f9b", 93),
    "amount_unavailable": ("Next amount unavailable", "#94A3B8", 94),
}
ADDED_COLOR = "#eb5757"
# Inflow nodes; an unknown earlier amount is not a measured increase.
ENTRIES = {
    "added": ("Increase", ADDED_COLOR, 90),
    "scope_entry": ("Entered selected scope", ADDED_COLOR, 90),
    "prior_unavailable": ("Earlier amount unavailable", "#94A3B8", 90.5),
}
HUB_COLOR = "#23395d"

LENSES = [
    {"id": "exposure", "key": "exposure_bdt", "label": "Exposure — Mitigation Categories", "short": "Exposure", "measure": "Exposure", "hub": "exposure", "base": "exposure", "rsl": False, "split": False, "cohort": False},
    {"id": "lnd", "key": "lnd_fc_bdt", "label": "L&D FC — Mitigation Categories", "short": "L&D FC", "measure": "L&D FC", "hub": "L&D FC", "base": "lnd_fc", "rsl": False, "split": False, "cohort": False},
    {"id": "stock", "key": "total_closing_stock_bdt", "label": "Total Closing Stock — Mitigation Categories", "short": "Closing stock", "measure": "Closing stock", "hub": "stock", "base": "total_closing_stock", "rsl": False, "split": True, "cohort": False},
    {"id": "rsl", "key": "rsl_group_total_closing_stock_bdt", "label": "RSL Group — Total Closing Stock", "short": "RSL", "measure": "Closing stock", "hub": "stock", "base": "total_closing_stock", "rsl": True, "split": True, "cohort": False},
    {"id": "cohort", "key": "over_10m_exposure_cohort_bdt", "label": "Exposure Originating in >10M Cohort", "short": ">10M cohort", "measure": "Exposure", "hub": "exposure", "base": "exposure", "rsl": False, "split": False, "cohort": True},
]
LENS_BY_ID = {lens["id"]: lens for lens in LENSES}
UNITS = {"bdt": {"div": CR, "label": "Cr", "title": "Cr BDT", "scale": 1.0}, "kl": {"div": 1000.0, "label": "KL", "title": "KL", "scale": 1000.0}}

SCHEMA = 27  # Policy v3: Good stock requires >10M RSL (rsl_days > 300) and complete stock/LND inputs.
MAX_SELECTION_DEPTH = 32
FILTER_KEYS = ("town", "parent", "material", "brand", "rsl", "category", "mitigation")
MIN_LINK = 0.5  # a link below half a BDT (or half a litre) is rounding noise; the cut is made after summing the link
LINEAGE_FLOOR = {"bdt": 100.0, "kl": 0.12}  # smaller lineage slivers stay in totals but not in the hover-trace lists
_NUMBERS = ["total_closing_stock_bdt", "total_closing_stock_kl", "exposure_bdt", "exposure_kl", "lnd_fc_bdt", "lnd_fc_kl"]


# ---------------------------------------------------------------- history loading

def _cache_dir() -> Path:
    root = os.environ.get("FSNE_CACHE_DIR")
    return Path(root) if root else Path(__file__).resolve().parent.parent / ".cache" / "evolution"


def _first(frame: pl.DataFrame, names: tuple[str, ...]) -> str | None:
    return next((n for n in names if n in frame.columns), None)


def _text(frame: pl.DataFrame, names: tuple[str, ...]) -> pl.Expr:
    name = _first(frame, names)
    return pl.col(name).cast(pl.String).str.strip_chars() if name else pl.lit(None, dtype=pl.String)


def _number(frame: pl.DataFrame, name: str) -> pl.Expr:
    if name in frame.columns:
        value = pl.col(name).cast(pl.Float64, strict=False)
        return pl.when(value.is_finite()).then(value).otherwise(None).alias(name)
    return pl.lit(None, dtype=pl.Float64).alias(name)


def _normalise(frame: pl.DataFrame) -> pl.DataFrame:
    frame = annotate(frame)
    return frame.select(
        report_category(frame),
        "classification_conflict", "classification_issue", "exposure_bdt_missing", "exposure_kl_missing",
        "classification_unknown_status", "classification_incomplete_inputs",
        # Preserve optional source inputs so every view applies the same policy.
        *[pl.col(n) for n in ("avg_sec_m", "avg_sec") if n in frame.columns],
        parse_date("report_date").alias("date"),
        batch_key().str.strip_chars().alias("batch"),
        (pl.col("Brand Name").cast(pl.String) if "Brand Name" in frame.columns
         else pl.lit(None, dtype=pl.String)).fill_null("Unknown brand").alias("brand"),
        _text(frame, ("Town",)).fill_null("").alias("town"),
        pl.coalesce(_text(frame, ("parent_material_code",)).replace("", None),
                    _text(frame, ("Material Code", "material_code")), pl.lit("")).alias("parent"),
        _text(frame, ("material_desc",)).fill_null("").alias("material"),
        _text(frame, ("Material Code", "material_code")).fill_null("").alias("material_code"),
        _text(frame, ("Batch code",)).fill_null("").alias("batch_code"),
        _text(frame, ("rsl_group",)).alias("rsl_text"),
        pl.col("rsl_days").cast(pl.Float64, strict=False).alias("rsl_days") if "rsl_days" in frame.columns else pl.lit(None, dtype=pl.Float64).alias("rsl_days"),
        _text(frame, ("mitigation_status", "mitigation_status_category")).fill_null("").alias("status"),
        _text(frame, ("action_plan", "action_plan_remarks")).fill_null("").alias("remarks"),
        *[_number(frame, n) for n in _NUMBERS],
    )


def history_files(history_dir: str | Path) -> list[Path]:
    root = resolve_path(history_dir)
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*") if p.suffix.lower() in EXCEL_SUFFIXES and not p.name.startswith("~$"))


def _stat_key(path: Path) -> str:
    st = path.stat()
    return f"{path.resolve()}:{st.st_size}:{st.st_mtime_ns}"


def authoritative_history_files(history_dir: str | Path) -> list[Path]:
    """The exact saved inputs consumed by both loading and cache identity."""
    return [p.with_suffix(".parquet") if p.with_suffix(".parquet").is_file() else p for p in history_files(history_dir)]


def load_history(history_dir: str | Path, cache_dir: Path | None = None) -> pl.DataFrame:
    """Normalised rows of every saved report. Each workbook is parsed once and cached as parquet."""
    paths = authoritative_history_files(history_dir)
    if not paths:
        raise FileNotFoundError(f"No saved reports in {history_dir}")
    cache = cache_dir or _cache_dir()
    with publication_scope():
        cache.mkdir(parents=True, exist_ok=True)
    frames = []
    for path, dates in canonical_history_sources(paths):
        digest = hashlib.blake2b(f"{SCHEMA}:{path.resolve()}:{_stat_key(path)}".encode(), digest_size=10).hexdigest()
        owner = hashlib.blake2b(str(path.resolve()).encode(), digest_size=6).hexdigest()
        target = cache / f"{owner}-{path.stem}-{digest}.parquet"
        if target.exists():
            frames.append(pl.read_parquet(target).filter(pl.col("date").is_in(dates)))
            continue
        frame = _normalise(read_saved_report(path))
        tmp = target.with_suffix(f".{os.getpid()}.tmp")
        try:
            frame.write_parquet(tmp, compression="zstd")
            with publication_scope():
                tmp.replace(target)
                for stale in cache.glob(f"{owner}-{path.stem}-*.parquet"):
                    if stale != target:
                        with contextlib.suppress(FileNotFoundError, PermissionError):
                            stale.unlink(missing_ok=True)
        finally:
            tmp.unlink(missing_ok=True)
        frames.append(frame.filter(pl.col("date").is_in(dates)))
    for old in cache.glob("*.parquet"):  # this module's own files from before the per-path prefix: <report stem>-<20 hex>.parquet
        if re.fullmatch(r"\d{4}_\d{2}_\d{2}-[0-9a-f]{20}\.parquet", old.name):
            with publication_scope(), contextlib.suppress(FileNotFoundError, PermissionError):
                old.unlink(missing_ok=True)
    return pl.concat(frames, how="diagonal_relaxed").filter(pl.col("date").is_not_null() & (pl.col("batch") != ""))


def load_sales(data_dir: str | Path | None) -> pl.DataFrame | None:
    """Monthly secondary sales by batch (KL), or None when the run has no secondary-sales workbook."""
    if data_dir is None:
        return None
    from . import secondary

    try:
        raw = secondary.load(data_dir)
    except (FileNotFoundError, ValueError, pl.exceptions.PolarsError):
        return None
    if raw.width < 6 or raw.is_empty():
        return None
    raw = raw.select(raw.columns[:6]).rename(dict(zip(raw.columns[:6], ["town", "parent", "material", "batch_nbr", "month", "kl"], strict=True)))
    return (
        raw.select(
            (pl.col("town").cast(pl.String).str.strip_chars().str.to_lowercase() + pl.col("material").cast(pl.String).str.strip_chars() + pl.col("batch_nbr").cast(pl.String).str.strip_chars()).alias("batch"),
            (pl.lit("01-") + pl.col("month").cast(pl.String).str.strip_chars()).str.to_date("%d-%b-%Y", strict=False).alias("month"),
            pl.col("kl").cast(pl.Float64, strict=False).fill_null(0.0).clip(lower_bound=0.0),
        )
        .filter(pl.col("month").is_not_null())
        .with_columns((pl.col("month").dt.year() * 12 + pl.col("month").dt.month()).alias("ym"))
        .group_by("batch", "ym")
        .agg(pl.col("kl").sum())
    )


# ---------------------------------------------------------------- classification

def _rsl_bucket() -> pl.Expr:
    compact = pl.col("rsl_text").fill_null("").str.to_lowercase().str.replace_all(r"\s", "").str.replace_all("–", "-")
    days = pl.col("rsl_days")
    from_days = (
        pl.when(days.is_null() | days.is_nan() | (days < 0)).then(pl.lit("Unknown"))
        .when(days < 90).then(pl.lit("<3M")).when(days < 180).then(pl.lit("3M–6M"))
        .when(days < 300).then(pl.lit("6M–10M")).otherwise(pl.lit(">10M"))
    )
    return (
        pl.when(compact.is_in([">10m", ">=10m"])).then(pl.lit(">10M"))
        .when(compact == "6m-10m").then(pl.lit("6M–10M")).when(compact == "3m-6m").then(pl.lit("3M–6M"))
        .when(compact == "<3m").then(pl.lit("<3M")).when(compact == "unknown").then(pl.lit("Unknown"))
        .otherwise(from_days)
    )


def _mitigation() -> pl.Expr:
    """Display category id; blended plans split equally without changing facts."""
    status = pl.col("category")
    remark = pl.col("remarks").fill_null("").str.strip_chars().str.to_lowercase()
    sales = remark.str.contains("sales push", literal=True) | remark.str.replace_all(" ", "").str.contains("salespush", literal=True)
    rotation = remark.str.contains("rotation", literal=True) | remark.str.contains("rotate", literal=True)
    action = (
        pl.when(remark == "").then(pl.lit("tbc"))
        .when(sales & rotation).then(pl.lit("blended"))
        .when(sales).then(pl.lit("sales_push")).when(rotation).then(pl.lit("rotation"))
        .otherwise(pl.lit("strategic_misc"))
    )
    return (
        pl.when(status == "Classification conflict").then(pl.lit("classification_conflict"))
        .when(status == "Good stock").then(pl.lit("good_stock"))
        .when(status == "Non actionable").then(pl.lit("not_actionable"))
        .when(status == "Actionable").then(action)
        .when(status == "Incorrect stock").then(pl.lit("incorrect_stock"))
        .otherwise(pl.lit("unclassified"))
    )


class Prepared:
    """History rows with batch and month indexes, classification and the report-date calendar."""

    def __init__(self, history: pl.DataFrame, sales: pl.DataFrame | None):
        self.history = history
        history = history.filter(pl.col("date") == pl.col("date").max().over(pl.col("date").dt.truncate("1mo")))
        self.dates: list[dt.date] = sorted(history["date"].unique().to_list())
        index = {d: i for i, d in enumerate(self.dates)}
        batches = history.select("batch", "town", "material_code").unique().sort("batch", "town", "material_code").with_row_index("b").with_columns(pl.col("b").cast(pl.Int64))
        self.batches = batches
        # Thin normalized callers also use the shared policy. Full normalization
        # already captured input completeness before absent columns were added.
        if "category" not in history.columns:
            facts = history.with_columns(pl.col("status").alias("mitigation_status"))
            history = annotate(facts).with_columns(report_category(facts))
        self.frame = (
            history.join(batches, on=["batch", "town", "material_code"])
            .with_columns(
                pl.col("date").replace_strict(index, return_dtype=pl.Int64).alias("j"),
                _rsl_bucket().alias("rsl"),
                _mitigation().alias("mit"),
                category(pl.col("status")).alias("original_category"),
            )
        )
        self.reference = self.frame
        self.sales = sales
        self.sales_months = set(sales["ym"].unique().to_list()) if sales is not None else set()
        rate = (
            self.frame.group_by("b", "j").agg(pl.col("total_closing_stock_bdt").sum().alias("bdt"), pl.col("total_closing_stock_kl").sum().alias("kl"))
            .filter(pl.col("kl") > EPS).with_columns((pl.col("bdt") / pl.col("kl")).alias("rate")).select("b", "j", "rate")
        )
        self.rate = rate

    def scoped(self, filters: dict[str, list[str]], as_of: dt.date | None = None) -> Prepared:
        """Match each snapshot's rows, preserving batch ids and the calendar through the report date."""
        base = self
        if as_of is not None and any(d > as_of and d.replace(day=1) == as_of.replace(day=1) for d in self.dates):
            base = Prepared(self.history.filter(pl.col("date") <= as_of), self.sales)
        scoped = copy.copy(base)
        if as_of is not None:
            scoped.dates = [date for date in base.dates if date <= as_of]
            scoped.frame = scoped.frame.filter(pl.col("date") <= as_of)
        for name, values in filters.items():
            column = {"material": "material_code", "mitigation": "status"}.get(name, name)
            scoped.frame = scoped.frame.filter(pl.col(column).is_in(values))
        return scoped

    @property
    def months(self) -> int:
        return len(self.dates)


def display_month(date: dt.date) -> dt.date:
    """A snapshot is the closing stock of its month; the chart shows it as the next month's opening."""
    return (date.replace(day=1) + dt.timedelta(days=32)).replace(day=1)


def month_labels(dates: list[dt.date]) -> list[str]:
    shown = [display_month(d) for d in dates]
    with_year = len(dates) > 12 or len({d.year for d in shown}) > 1
    return [d.strftime("%b %y") if with_year else d.strftime("%b") for d in shown]


# ---------------------------------------------------------------- one lens

def _effective_filters(lens: dict, filters: dict[str, list[str]] | None) -> dict[str, list[str]]:
    """Normalise filters for a lens; >10M cohort tracks batches across RSL aging so RSL is not applied."""
    cleaned = {name: sorted(set(values)) for name, values in (filters or {}).items() if name in FILTER_KEYS}
    if lens["cohort"]:
        cleaned.pop("rsl", None)
    return cleaned


def _lens_eligible(frame: pl.DataFrame, lens: dict, unit: str) -> pl.DataFrame:
    """Rows eligible for a lens before user/report filters."""
    amount = pl.col(f"{lens['base']}_{unit}")
    rows = frame.filter(amount.is_finite() & (amount > 0))
    if lens["cohort"]:
        rows = rows.filter(~pl.col("original_category").is_in(["Good stock", "Unclassified"]))
    return rows


def _cohort_scope(prep: Prepared, frame: pl.DataFrame | None = None) -> pl.DataFrame:
    """Batch-months in the >10M exposure cohort: admitted while >10M, kept while exposure stays includable."""
    f = prep.frame if frame is None else frame
    includable = f.filter(
        (pl.col("exposure_bdt") > 0) & ~pl.col("original_category").is_in(["Good stock", "Unclassified"])
    ).select("j", "b", "rsl")
    active: set[int] = set()
    parts = []
    for j in range(prep.months):
        month = includable.filter(pl.col("j") == j)
        present = set(month["b"].to_list())
        entry = set(month.filter(pl.col("rsl") == ">10M")["b"].to_list())
        active = (active | entry) & present
        parts.append(pl.DataFrame({"j": [j] * len(active), "b": sorted(active)}, schema={"j": pl.Int64, "b": pl.Int64}))
    return pl.concat(parts)


def _category_rows(prep: Prepared, lens: dict, unit: str) -> tuple[pl.DataFrame, list[dict]]:
    """Ordinary lenses retain every known positive amount, irrespective of label."""
    rows = _history_rows(prep, lens, unit)
    excluded = [{} for _ in prep.dates]
    if lens["cohort"]:
        scope = _cohort_scope(prep)
        rows = rows.join(scope, on=["j", "b"], how="semi").filter(
            ~pl.col("mit").is_in(["good_stock", "classification_conflict", "unclassified"]))
        # Excluded amounts use the same strict positivity as included ones.
        raw = prep.frame.with_columns(pl.col(f"{lens['base']}_{unit}").alias("v")).filter(pl.col("v") > 0)
        outside = raw.join(scope, on=["j", "b"], how="anti")
        for j in range(prep.months):
            month = raw.filter(pl.col("j") == j)
            excluded[j] = {
                "good": month.filter(pl.col("original_category") == "Good stock")["v"].sum(),
                "unclassified": month.filter(pl.col("original_category") == "Unclassified")["v"].sum(),
                "outside": outside.filter((pl.col("j") == j) & ~pl.col("original_category").is_in(["Good stock", "Unclassified"]))["v"].sum(),
            }
    return _group_history(rows, lens["rsl"]), excluded


def _diagnostics(frame: pl.DataFrame) -> dict:
    """Coverage retains missing amounts; classification was frozen at normalization."""
    facts = frame.with_columns(pl.col("status").alias("mitigation_status"))
    result = coverage(facts)
    conflict = frame.filter(pl.col("category") == "Classification conflict")
    result["conflict_rows"] = conflict.height
    for source, target in (("classification_unknown_status", "unknown_status_rows"),
                           ("classification_incomplete_inputs", "incomplete_input_rows")):
        if source in frame.columns:
            result[target] = frame[source].sum()
    for unit in ("bdt", "kl"):
        result["units"][unit]["conflict_known_total"] = conflict[f"exposure_{unit}"].sum()
    return result


def _month_facts(prep: Prepared, lens: dict, unit: str, long: pl.DataFrame) -> list[dict]:
    """Unrounded business totals; drawing thresholds only affect visible links.

    A flow graph cannot draw negative amounts, so finite negative rows are
    disclosed separately instead of silently netting against known_total.
    """
    totals = dict(long.group_by("j").agg(pl.col("v").sum()).iter_rows())
    measure = pl.col(f"{lens['base']}_{unit}")
    negative = {j: (rows, total) for j, rows, total in prep.frame.filter(measure < 0).group_by("j").agg(
        pl.len(), measure.sum()).iter_rows()}
    labels = month_labels(prep.dates)
    return [{"key": f"M{j + 1}", "date": date.isoformat(), "label": labels[j],
             "known_total": totals.get(j, 0.0) * UNITS[unit]["scale"],
             "negative_rows": negative.get(j, (0, 0.0))[0],
             "negative_total": negative.get(j, (0, 0.0))[1] * UNITS[unit]["scale"],
             "coverage": _diagnostics(prep.frame.filter(pl.col("j") == j))}
            for j, date in enumerate(prep.dates)]


def _wide_totals(long: pl.DataFrame, months: int) -> pl.DataFrame:
    wide = long.group_by("b", "j").agg(pl.col("v").sum()).pivot(on="j", index="b", values="v").fill_null(0.0)
    for j in range(months):
        if str(j) not in wide.columns:
            wide = wide.with_columns(pl.lit(0.0).alias(str(j)))
    wide = wide.select(pl.col("b").cast(pl.Int64), *[pl.col(str(j)).cast(pl.Float64).alias(f"T{j}") for j in range(months)])
    keeps = [
        pl.when(pl.col(f"T{j}") > 0).then(pl.min_horizontal(f"T{j}", f"T{j + 1}") / pl.col(f"T{j}")).otherwise(0.0).alias(f"K{j}")
        for j in range(months - 1)
    ]
    return wide.with_columns(*keeps, pl.lit(0.0).alias(f"K{months - 1}"))


def _layers(wide: pl.DataFrame, months: int) -> pl.DataFrame:
    """One row per (batch, entry month e, month j >= e) while the lineage still holds stock."""
    rows = []
    for e in range(months):
        alive = pl.col("T0") if e == 0 else (pl.col(f"T{e}") - pl.col(f"T{e - 1}")).clip(lower_bound=0.0)
        for j in range(e, months):
            rows.append(
                wide.select(
                    "b", pl.lit(e, dtype=pl.Int64).alias("e"), pl.lit(j, dtype=pl.Int64).alias("j"),
                    alive.alias("alive"), pl.col(f"K{j}").alias("keep"), pl.col(f"T{j}").alias("total"),
                ).filter(pl.col("alive") > EPS)
            )
            alive = alive * pl.col(f"K{j}")
    return pl.concat(rows)


def build_lens(prep: Prepared, lens: dict, unit: str) -> dict:
    started = time.perf_counter()
    long, excluded = _category_rows(prep, lens, unit)
    if long.is_empty():
        payload = _empty_payload(prep, lens, unit)
        payload["months"] = _month_facts(prep, lens, unit, long)
        payload["coverage"] = _diagnostics(prep.frame)
        payload["excluded"] = excluded
        return payload
    links, transitions, attrs = _flow_rows(prep, lens, unit, long)
    payload = _assemble(prep, lens, unit, links, transitions, attrs, excluded, UNITS[unit]["scale"])
    payload["months"] = _month_facts(prep, lens, unit, long)
    payload["coverage"] = _diagnostics(prep.frame)
    payload["timing"] = {"link_rows": links.height, "transition_rows": transitions.height, "lineages": attrs.height}
    payload["_compute_s"] = round(time.perf_counter() - started, 3)
    return payload


def _scope_fractions(prep: Prepared, lens: dict, unit: str, wide: pl.DataFrame) -> pl.DataFrame:
    """Fraction of scoped growth/reduction caused by user filters rather than lens rules or measure change."""
    measure = f"{lens['base']}_{unit}"
    ref_window = prep.reference.filter(pl.col("j") < prep.months)
    ref = _lens_eligible(ref_window, lens, unit)
    if lens["cohort"]:
        ref = ref.join(_cohort_scope(prep, ref_window), on=["j", "b"], how="semi")
    raw = ref.group_by("b", "j").agg(pl.col(measure).sum().alias("v"))
    full = _wide_totals(raw, prep.months).select("b", *[pl.col(f"T{j}").alias(f"F{j}") for j in range(prep.months)])
    joined = wide.join(full, on="b", how="left").fill_null(0)
    parts = []
    for j in range(prep.months):
        growth = pl.col(f"T{j}") if not j else (pl.col(f"T{j}") - pl.col(f"T{j-1}")).clip(lower_bound=0)
        full_growth = pl.col(f"F{j}") if not j else (pl.col(f"F{j}") - pl.col(f"F{j-1}")).clip(lower_bound=0)
        reduction = (pl.col(f"T{j}") - pl.col(f"T{j+1}")).clip(lower_bound=0) if j+1 < prep.months else pl.lit(0.0)
        full_reduction = (pl.col(f"F{j}") - pl.col(f"F{j+1}")).clip(lower_bound=0) if j+1 < prep.months else pl.lit(0.0)
        parts.append(joined.select("b", pl.lit(j, dtype=pl.Int64).alias("j"),
                     ((growth-full_growth).clip(lower_bound=0)/growth.replace(0, None)).fill_null(0).alias("entry_scope"),
                     ((reduction-full_reduction).clip(lower_bound=0)/reduction.replace(0, None)).fill_null(0).alias("exit_scope")))
    result = pl.concat(parts)
    if lens["key"].startswith("selected_"):
        result = result.with_columns(pl.lit(0.0).alias("entry_scope"), pl.lit(0.0).alias("exit_scope"))
    return result


def _flow_rows(prep: Prepared, lens: dict, unit: str, long: pl.DataFrame) -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame]:
    """Unrounded flow quantities shared by the overview and exact selection resolver."""
    months = prep.months
    scale = UNITS[unit]["scale"]
    wide = _wide_totals(long, months)
    layers = _layers(wide, months)
    scope_fractions = _scope_fractions(prep, lens, unit, wide)
    entries = layers.filter(pl.col("e") == pl.col("j")).select("b", "e").sort("b", "e").with_row_index("lid").with_columns(pl.col("lid").cast(pl.Int64))
    layers = layers.join(entries, on=["b", "e"])
    share = long.with_columns((pl.col("v") / pl.col("v").sum().over("b", "j")).alias("share")).select("b", "j", "cat", "share")
    x = layers.join(share, on=["b", "j"])

    def node(kind: str, month: pl.Expr | int, cat: pl.Expr | str | None = None) -> pl.Expr:
        month_expr = month if isinstance(month, pl.Expr) else pl.lit(month)
        if kind == "month":
            return pl.format("month:M{}", month_expr + 1)
        if kind == "category":
            return pl.format("category:M{}:{}", month_expr + 1, cat)
        return pl.format("outcome:M{}:{}", month_expr + 1, cat)

    last = months - 1
    link_parts = [
        # opening stock of a month -> its categories
        x.select("lid", node("month", pl.col("j")).alias("s"), node("category", pl.col("j"), pl.col("cat")).alias("t"), (pl.col("alive") * pl.col("share")).alias("val")),
    ]
    moving = x.filter(pl.col("j") < last)
    link_parts.append(
        moving.select("lid", node("category", pl.col("j"), pl.col("cat")).alias("s"), node("month", pl.col("j") + 1).alias("t"), (pl.col("alive") * pl.col("keep") * pl.col("share")).alias("val"))
    )
    # Unknown physical amounts are neither increases nor reductions. Missing
    # rows are already absent from `long`, so classify the apparent change at
    # either side of an unknown month as unavailable, never as a measured move.
    measure = f"{lens['base']}_{unit}"
    unknown = prep.reference.filter(~pl.col(measure).is_finite().fill_null(False))
    prior_unknown = unknown.select("b", (pl.col("j") + 1).alias("j"), pl.lit(True).alias("prior_unknown")).unique()
    added = layers.filter((pl.col("e") == pl.col("j")) & (pl.col("e") > 0)).join(scope_fractions, on=["b", "j"])
    added = added.join(prior_unknown, on=["b", "j"], how="left").with_columns(
        pl.when(pl.col("prior_unknown").fill_null(False)).then(pl.lit("prior_unavailable")).otherwise(pl.lit("added")).alias("increase_kind"))
    added = pl.concat([
        added.with_columns(origin, (pl.col("alive") * fraction).alias("alive"))
        for origin, fraction in ((pl.col("increase_kind").alias("origin"), 1-pl.col("entry_scope")),
                                 (pl.lit("scope_entry").alias("origin"), pl.col("entry_scope")))
    ]).filter(pl.col("alive") > EPS)
    link_parts.append(added.select("lid", pl.format("outcome:M{}:{}", pl.col("e"), pl.col("origin")).alias("s"), node("month", pl.col("e")).alias("t"), pl.col("alive").alias("val")))

    exits = moving.select("lid", "b", "j", "cat", (pl.col("alive") * (1 - pl.col("keep")) * pl.col("share")).alias("val")).filter(pl.col("val") > EPS)
    exits = exits.join(scope_fractions, on=["b", "j"])
    link_parts.append(exits.select("lid", node("category", pl.col("j"), pl.col("cat")).alias("s"), node("outcome", pl.col("j"), pl.lit("scope_exit")).alias("t"), (pl.col("val") * pl.col("exit_scope")).alias("val")))
    exits = exits.with_columns(pl.col("val") * (1-pl.col("exit_scope")))
    # A present batch with an unknown next amount is not an observed reduction.
    # Conservatively mark the whole apparent decrease as unavailable when any
    # contributing physical row is unknown; do not fabricate the missing amount.
    unavailable = unknown.select("b", (pl.col("j") - 1).alias("j")).unique()
    unknown_exits = exits.join(unavailable, on=["b", "j"], how="semi")
    link_parts.append(unknown_exits.select("lid", node("category", pl.col("j"), pl.col("cat")).alias("s"),
                      node("outcome", pl.col("j"), pl.lit("amount_unavailable")).alias("t"), "val"))
    exits = exits.join(unavailable, on=["b", "j"], how="anti")
    if lens["split"]:
        exits = _split_exits(prep, wide, exits, unit)
        for kind in ("sec_sales", "rotated_adjusted", "sales_unavailable"):
            link_parts.append(
                exits.filter(pl.col(kind) > EPS).select("lid", node("category", pl.col("j"), pl.col("cat")).alias("s"), node("outcome", pl.col("j"), pl.lit(kind)).alias("t"), pl.col(kind).alias("val"))
            )
    else:
        link_parts.append(exits.select("lid", node("category", pl.col("j"), pl.col("cat")).alias("s"), node("outcome", pl.col("j"), pl.lit("resolved")).alias("t"), "val"))

    carried = moving.select(
        "lid", node("month", pl.col("j") + 1).alias("junction"), node("category", pl.col("j"), pl.col("cat")).alias("s"),
        pl.col("b"), pl.col("j"), (pl.col("alive") * pl.col("keep")).alias("carry"), pl.col("share").alias("share_src"),
    )
    nxt = share.select("b", (pl.col("j") - 1).alias("j"), pl.col("cat").alias("dcat"), pl.col("share").alias("share_dst"))
    transitions = carried.join(nxt, on=["b", "j"]).select(
        "lid", "junction", "s", node("category", pl.col("j") + 1, pl.col("dcat")).alias("t"), (pl.col("carry") * pl.col("share_src") * pl.col("share_dst")).alias("val"),
    )
    added_tr = added.join(share.rename({"cat": "dcat", "share": "share_dst"}), on=["b", "j"]).select(
        "lid", node("month", pl.col("e")).alias("junction"), pl.format("outcome:M{}:{}", pl.col("e"), pl.col("origin")).alias("s"), node("category", pl.col("e"), pl.col("dcat")).alias("t"), (pl.col("alive") * pl.col("share_dst")).alias("val"),
    )
    # the first month has no earlier month, so its opening stock is its own source (keeps every month hub covered)
    opening_tr = x.filter(pl.col("j") == 0).select(
        "lid", pl.lit("month:M1").alias("junction"), pl.lit("month:M1").alias("s"), node("category", 0, pl.col("cat")).alias("t"), (pl.col("alive") * pl.col("share")).alias("val"),
    )
    transitions = pl.concat([transitions, added_tr, opening_tr])

    # a fixed row order makes every float sum below add in the same order, so rebuilds are byte-identical
    links = pl.concat(link_parts).with_columns(pl.col("val") * scale).sort("s", "t", "lid")
    transitions = transitions.with_columns(pl.col("val") * scale).sort("junction", "s", "t", "lid")

    attrs = _lineage_attributes(prep, entries, lens, unit)
    return links, transitions, attrs


def validate_selection_path(path: object) -> list[dict]:
    """Only selectors are accepted from clients; quantities are resolved from saved history."""
    if not isinstance(path, list) or not 1 <= len(path) <= MAX_SELECTION_DEPTH:
        raise InvalidFilter(f"Choose between 1 and {MAX_SELECTION_DEPTH} drill-down steps")
    result = []
    for step in path:
        if not isinstance(step, dict):
            raise InvalidFilter("Invalid drill-down step")
        fields = set(step) - {"hide10"}
        if fields not in ({"node"}, {"source", "target"}) or any(
            not isinstance(step[key], str) or not 0 < len(step[key]) <= 240 for key in fields
        ) or ("hide10" in step and not isinstance(step["hide10"], bool)):
            raise InvalidFilter("Choose a category, RSL group or flow band")
        result.append({key: step[key] for key in sorted(fields)})
        if step.get("hide10"):
            result[-1]["hide10"] = True
    return result


def _history_rows(prep: Prepared, lens: dict, unit: str) -> pl.DataFrame:
    """Keep both monthly classifications, including stock omitted by mitigation overviews."""
    rows = prep.frame.filter(pl.col(f"{lens['base']}_{unit}") > EPS).select(
        "b", "j", "rsl", pl.col("mit").fill_null("unclassified"), pl.col(f"{lens['base']}_{unit}").alias("v"),
    )
    plain = rows.filter(pl.col("mit") != "blended")
    blended = rows.filter(pl.col("mit") == "blended")
    halves = [blended.with_columns(pl.lit(cat).alias("mit"), pl.col("v") * 0.5) for cat in ("sales_push", "rotation")]
    return pl.concat([plain, *halves]).group_by("b", "j", "rsl", "mit").agg(pl.col("v").sum())


def _group_history(history: pl.DataFrame, rsl: bool) -> pl.DataFrame:
    cat = "rsl:" + pl.col("rsl") if rsl else pl.col("mit")
    return history.select("b", "j", cat.alias("cat"), "v").group_by("b", "j", "cat").agg(pl.col("v").sum())


def _selection_rows(prep: Prepared, lens: dict, unit: str, step: dict, long: pl.DataFrame, *, allow_objects: bool = False) -> tuple[pl.DataFrame, int, str, str]:
    """Resolve a visible node/band against unrounded source flows, never the hover lists."""
    if long.is_empty():
        raise InvalidFilter("The selection has no stock in this report scope")
    links, transitions, attrs = _flow_rows(prep, lens, unit, long)
    source = step["source"] if "source" in step else step["node"]
    target = step.get("target")
    mode = "present"
    if target is None:
        if not allow_objects and not source.startswith("category:"):
            raise InvalidFilter("Choose a category, RSL group or flow band")
        if not re.fullmatch(r"(?:category:M\d+:.+|month:M\d+|outcome:M\d+:.+)", source):
            raise InvalidFilter("Choose a category, RSL group or flow band")
        if source.startswith("month:"):
            selected = links.filter(pl.col("s") == source)
        elif source.startswith("outcome:") and source.split(":", 2)[2] in ENTRIES:
            selected = links.filter(pl.col("s") == source)
            mode = "added"
        else:
            selected = links.filter(pl.col("t") == source)
            if source.startswith("outcome:"):
                mode = "exited"
        if step.get("hide10") and lens["rsl"]:
            if mode == "added":
                selected = transitions.filter((pl.col("s") == source) & ~pl.col("t").str.ends_with(":rsl:>10M"))
            elif mode == "exited":
                selected = selected.filter(~pl.col("s").str.ends_with(":rsl:>10M"))
            else:
                selected = selected.filter(~pl.col("t").str.ends_with(":rsl:>10M"))
        anchor_id = source
        if mode == "added":
            anchor_id = f"month:M{int(source.split(':')[1][1:]) + 1}"
    else:
        selected = links.filter((pl.col("s") == source) & (pl.col("t") == target))
        anchor_id = source
        if source.startswith("outcome:") and source.split(":", 2)[2] in ENTRIES and target.startswith("month:"):
            mode, anchor_id = "added", target
        elif source.startswith("category:"):
            mode = "carried" if target.startswith("month:") else "exited"
        elif not source.startswith("month:"):
            raise InvalidFilter("Choose a category, RSL group or flow band")
        # Hiding >10M replaces some visible bands with only their non->10M destinations.
        if step.get("hide10") and lens["rsl"] and mode in {"carried", "added"}:
            selected = transitions.filter(
                (pl.col("s") == source) & (pl.col("junction") == target) & ~pl.col("t").str.ends_with(":rsl:>10M")
            )
    selected = selected.filter(pl.col("val") > EPS)
    if selected.is_empty():
        raise InvalidFilter("This category or band is not present in the selected report scope")
    anchor = int(anchor_id.split(":")[1][1:]) - 1
    if source.endswith(":scope_entry"):
        mode = "scope_enter"
    if source.endswith(":scope_exit") or (target or "").endswith(":scope_exit"):
        mode = "scope_left"
    amounts = selected.join(attrs.select("lid", "b"), on="lid").group_by("b").agg((pl.col("val").sum() / UNITS[unit]["scale"]).alias("selected"))
    category_id = source if source.startswith("category:") else target or ""
    category = category_id.split(":", 2)[-1]
    if category.startswith("rsl:"):
        label = category[4:]
    elif category in CATEGORY_INFO:
        label = CATEGORY_INFO[category][0]
    elif source.endswith(":prior_unavailable"):
        label = ENTRIES["prior_unavailable"][0]
    elif mode == "added":
        label = f"{lens['measure']} increase"
    elif mode == "scope_enter":
        label = "Entered selected scope"
    elif mode == "scope_left":
        label = "Left selected scope"
    elif source.startswith("outcome:"):
        kind = source.split(":", 2)[2]
        label = "Reduced/Exited" if kind == "resolved" and lens["rsl"] else EXITS.get(kind, ("Flow",))[0]
    elif target is None and source.startswith("month:"):
        label = f"Opening {lens['hub']}"
    else:
        label = "Flow"
    return amounts, anchor, mode, label


def _allocate_selection(raw: pl.DataFrame, source_long: pl.DataFrame, amounts: pl.DataFrame, anchor: int, mode: str, months: int) -> pl.DataFrame:
    """Allocate within the parent's quantity history; later growth never enters.

    Before the anchor, show only the selected surviving quantity from each layer's birth.
    Carry bands condition survival; scope exits distinguish a real reduction from an RSL move.
    """
    wide = _wide_totals(raw, months)
    source_wide = _wide_totals(source_long, months)
    layers = _layers(wide, months)
    pools = layers.filter(pl.col("j") == anchor).select("b", "e", pl.col("alive").alias("anchor_alive"))
    totals = wide.select("b", pl.col(f"T{anchor}").alias("total"), pl.col(f"K{anchor}").alias("keep"))
    if anchor:
        totals = totals.join(wide.select("b", pl.col(f"T{anchor - 1}").alias("previous")), on="b")
    else:
        totals = totals.with_columns(pl.lit(0.0).alias("previous"))
    scoped = source_wide.select("b", pl.col(f"T{anchor}").alias("scope_total"), pl.col(f"K{anchor}").alias("scope_keep"),
                               (pl.col(f"T{anchor - 1}") if anchor else pl.lit(0.0)).alias("scope_previous"))
    pools = pools.join(totals, on="b").join(scoped, on="b").join(amounts, on="b")
    fraction = pl.col("selected") / pl.col("total")
    if mode == "added":
        growth = (pl.col("total") - pl.col("previous")).clip(lower_bound=0.0)
        fraction = pl.when(pl.col("e") == anchor).then(pl.col("selected") / growth.replace(0, None)).otherwise(0.0)
    if mode == "scope_enter":
        growth = (pl.col("total") - pl.col("previous")).clip(lower_bound=0)
        carried = pl.col("total") - growth
        # A report category bound may hide the batch before entry. Its newly
        # visible layer still belongs to this scope entry, rather than receipts.
        fraction = pl.when(pl.col("e") < anchor).then(
            pl.min_horizontal("selected", carried) / carried.replace(0, None)
        ).otherwise((pl.col("selected") - carried).clip(lower_bound=0) / growth.replace(0, None))
    survival = pl.col("keep")
    if mode in {"carried", "scope_left"}:
        survival = pl.lit(1.0)
    elif mode == "exited":
        survival = pl.lit(0.0)
    allocation = pools.with_columns((pl.col("anchor_alive") * fraction).alias("allocation"), survival.alias("survival")).select(
        "b", "e", "allocation", "survival", (pl.col("anchor_alive") * pl.col("keep")).alias("next_alive"))
    chosen = layers.join(allocation, on=["b", "e"]).with_columns(
        pl.when(pl.col("j") <= anchor).then(pl.col("allocation")).otherwise(
            pl.col("allocation") * pl.col("survival") * pl.col("alive") / pl.col("next_alive").replace(0, None)).fill_null(0).alias("selected_v")
    ).group_by("b", "j").agg(pl.col("selected_v").sum())
    return chosen


def _condition_history(history: pl.DataFrame, lens: dict, step: dict, anchor: int, mode: str, anchor_rsl: list[str]) -> pl.DataFrame:
    """Retain prior conditions and the selected classification at this step's anchor."""
    source = step["source"] if "source" in step else step["node"]
    target = step.get("target", "")
    category_id = source if source.startswith("category:") else target
    keep = pl.lit(True)
    if category_id.startswith("category:"):
        category = category_id.split(":", 2)[2]
        matches = pl.col("rsl") == category[4:] if lens["rsl"] else pl.col("mit") == category
        keep = keep & ((pl.col("j") != anchor) | matches)
    if anchor_rsl:
        keep = keep & ((pl.col("j") != anchor) | pl.col("rsl").is_in(anchor_rsl))
    if lens["cohort"]:
        keep = keep & ((pl.col("j") != anchor) | ~pl.col("mit").is_in(["good_stock", "classification_conflict", "unclassified"]))
    if step.get("hide10") and lens["rsl"]:
        destination = anchor + 1 if mode == "carried" else anchor
        keep = keep & ((pl.col("j") != destination) | (pl.col("rsl") != ">10M"))
    return history.filter(keep)


def _selected_lens(lens: dict, rsl: bool) -> dict:
    grouping = "rsl" if rsl else "category"
    measure = lens["measure"]
    return {**lens, "key": f"selected_{grouping}_" + lens["key"],
            "label": measure + (" — Selected RSL evolution" if rsl else " — Selected category evolution"),
            "rsl": rsl, "split": False, "cohort": False}


def _resolve_selection_path(prep: Prepared, lens: dict, unit: str, filters: dict[str, list[str]], path: list[dict], *, allow_objects: bool = False) -> tuple:
    """Replay selectors into exact batch/month/classification quantities for all consumers."""
    path = validate_selection_path(path)
    filters = _effective_filters(lens, filters)
    source = prep.scoped(filters)
    full = prep.scoped({key: values for key, values in filters.items() if key != "rsl"})
    history = _history_rows(full, lens, unit)
    long, _ = _category_rows(source, lens, unit)
    current_lens = lens
    selections = []
    for index, step in enumerate(path):
        amounts, anchor, mode, label = _selection_rows(full, current_lens, unit, step, long, allow_objects=allow_objects)
        chosen = _allocate_selection(_group_history(history, current_lens["rsl"]), long, amounts, anchor, mode, full.months)
        conditioned = _condition_history(history, current_lens, step, anchor, mode, filters.get("rsl", []) if index == 0 else [])
        if index == 0 and lens["cohort"]:
            eligible = _cohort_scope(source).filter(pl.col("j") == anchor).select("b")
            conditioned = pl.concat([conditioned.filter(pl.col("j") != anchor),
                                     conditioned.filter(pl.col("j") == anchor).join(eligible, on="b", how="semi")])
        # Category bounds already constrain the quantity history. Normalize the
        # selected mix once; a carried destination must not lose its share twice.
        mix = conditioned.with_columns((pl.col("v") / pl.col("v").sum().over("b", "j")).alias("share"))
        history = mix.join(chosen, on=["b", "j"]).select(
            "b", "j", "rsl", "mit", (pl.col("share") * pl.col("selected_v")).alias("v"),
        ).filter(pl.col("v") > EPS)
        identifier = step.get("node") or step["source"] + ">" + step["target"]
        selections.append({"id": identifier, "label": label, "kind": "category" if "node" in step else "band", "mode": mode,
                           "anchor": f"M{anchor + 1}", "month": month_labels(full.dates)[anchor], "date": full.dates[anchor].isoformat(),
                           "value": amounts["selected"].sum() * UNITS[unit]["scale"],
                           "measure": lens["measure"]})
        current_lens = _selected_lens(lens, not current_lens["rsl"])
        long = _group_history(history, current_lens["rsl"])
    return full, history, current_lens, selections


def build_selection_path(prep: Prepared, lens: dict, unit: str, filters: dict[str, list[str]], path: list[dict]) -> dict:
    """Replay exact selections on their parent histories, alternating the displayed grouping."""
    full, history, current_lens, selections = _resolve_selection_path(prep, lens, unit, filters, path)
    long = _group_history(history, current_lens["rsl"])
    links, transitions, attrs = _flow_rows(full, current_lens, unit, long)
    payload = _assemble(full, current_lens, unit, links, transitions, attrs, [{} for _ in full.dates], UNITS[unit]["scale"])
    payload["months"] = _month_facts(full, current_lens, unit, long)
    payload["metadata"]["lens"]["tooltip_mix_mode"] = "none"
    payload["metadata"]["lens"]["included_good_stock_policy"] = "included"
    payload["selection"] = selections[-1]
    payload["selections"] = selections
    payload["selection_path"] = path
    payload["anchor_filters"] = filters
    return payload


def selected_facts(prep: Prepared, lens: dict, unit: str, filters: dict[str, list[str]], path: list[dict]) -> dict:
    """Exact selected source facts, before parent aggregation, at saved snapshot prices.

    The selected measure determines row shares; the same shares apply to all six
    saved measures. Blended plans split the source facts before applying shares.
    No client amounts or truncated hover lineage lists participate in this query.
    """
    full, history, _, selections = _resolve_selection_path(prep, lens, unit, filters, path, allow_objects=True)
    rows = full.frame.with_columns(pl.col("mit").fill_null("unclassified"))
    blended = rows.filter(pl.col("mit") == "blended")
    rows = pl.concat([rows.filter(pl.col("mit") != "blended"), *[
        blended.with_columns(pl.lit(cat).alias("mit"), *[pl.col(n) * 0.5 for n in _NUMBERS])
        for cat in ("sales_push", "rotation")
    ]])
    keys = ["b", "j", "rsl", "mit"]
    measure = f"{lens['base']}_{unit}"
    rows = rows.with_columns(pl.col(measure).sum().over(keys).alias("pool"))
    selected = rows.join(history.rename({"v": "selected"}), on=keys).filter(pl.col("pool") > EPS)
    selected = selected.with_columns(*[(pl.col(n) * pl.col("selected") / pl.col("pool")).alias(n) for n in _NUMBERS])
    last = selections[-1]
    snapshot = int(last["anchor"][1:]) - 1 + (last["mode"] == "carried")
    snapshot = min(snapshot, full.months - 1)
    groups = list(reversed(RSL_ORDER[:-1])) + ["Unknown"]
    labels = [d.strftime("%b %Y") for d in full.dates]
    facets: dict[tuple, dict] = {}
    for row in selected.sort("j", "town", "brand", "parent", "batch", "mit").iter_rows(named=True):
        key = (row["town"], row["brand"], row["parent"], row["category"])
        facet = facets.setdefault(key, {"town": row["town"], "brand": row["brand"], "parent": row["parent"],
                                      "pdesc": row["material"] or row["parent"], "category": row["category"],
                                      "m": [None] * full.months, "m_kl": [None] * full.months})
        for suffix, field in (("bdt", "m"), ("kl", "m_kl")):
            cells = facet[field][row["j"]]
            if cells is None:
                cells = facet[field][row["j"]] = [[0.0, 0.0, 0.0] for _ in groups]
            cell = cells[groups.index(row["rsl"])]
            for i, name in enumerate(("total_closing_stock", "exposure", "lnd_fc")):
                cell[i] += row[f"{name}_{suffix}"] or 0.0
    def total(field):
        values = [[[0.0, 0.0, 0.0] for _ in groups] for _ in labels]
        for facet in facets.values():
            for j, cells in enumerate(facet[field]):
                if cells:
                    for g, cell in enumerate(cells):
                        for i, value in enumerate(cell):
                            values[j][g][i] += value
        return {"name": "Selected stock", "id": "total", "kids": [], "m": values}
    present = selected.filter(pl.col("j") == snapshot)["rsl"].unique().to_list()
    return {"snapshot": full.dates[snapshot].isoformat(), "snapshotIndex": snapshot,
            "group": present[0] if len(present) == 1 else None, "selection": last,
            "facts": {"labels": labels, "groups": groups, "categories": STOCK_CATEGORIES,
                      "facets": list(facets.values()), "total": total("m"), "total_kl": total("m_kl"),
                      "coverage": [_diagnostics(selected.filter(pl.col("j") == j)) for j in range(full.months)],
                      "basis": "Selected shares of accepted saved snapshot"},
            "rows": selected.select("batch", "material_code", "j", "rsl", "mit", "category", *_NUMBERS).to_dicts()}


def query_selected_facts(history_dir: Path, data_dir: Path | None, lens: str, unit: str,
                         filters: dict[str, list[str]], path: list[dict], *, as_of: str | None = None) -> dict:
    if lens not in LENS_BY_ID or unit not in UNITS:
        raise InvalidFilter("Unknown lens or unit")
    prep = _prepared(history_dir, data_dir, _signature(history_dir, data_dir))
    for name, values in filters.items():
        if not set(values).issubset(_filter_catalog(prep)[name]):
            raise InvalidFilter(f"Unknown {name} filter value")
    spec = LENS_BY_ID[lens]
    return selected_facts(prep.scoped({}, _report_cutoff(as_of)), spec, unit, _effective_filters(spec, filters), path)


def build_selection(prep: Prepared, lens: dict, unit: str, filters: dict[str, list[str]], selection: str) -> dict:
    """The original category-to-RSL endpoint accepts one legacy node/band identifier."""
    if lens["rsl"]:
        raise InvalidFilter("Choose a mitigation category or band for RSL evolution")
    parts = re.split(r">(?=(?:category|month|outcome):)", selection, maxsplit=1)
    step = {"node": selection} if len(parts) == 1 else {"source": parts[0], "target": parts[1]}
    return build_selection_path(prep, lens, unit, filters, [step])


def _split_exits(prep: Prepared, wide: pl.DataFrame, exits: pl.DataFrame, unit: str) -> pl.DataFrame:
    """Split each reduction between secondary sales and rotation/adjustment, batch by batch.

    Sales of the newer snapshot's calendar month explain a batch's reduction up to the observed
    reduction; the rest is Rotated/Adjusted. A month with no sales rows at all is "Sales unavailable".
    """
    months = prep.months
    if prep.sales is None:
        return exits.with_columns(pl.lit(0.0).alias("sec_sales"), pl.lit(0.0).alias("rotated_adjusted"), pl.col("val").alias("sales_unavailable"))
    ym = [snapshot_ym(d) for d in prep.dates]
    covered = pl.DataFrame(
        {"j": list(range(months - 1)), "covered": [ym[j + 1] in prep.sales_months for j in range(months - 1)], "ym": [ym[j + 1] for j in range(months - 1)]},
        schema={"j": pl.Int64, "covered": pl.Boolean, "ym": pl.Int32},
    )
    sales = prep.sales.join(covered.select("j", "ym"), on="ym").select("j", "batch", "kl").join(prep.batches, on="batch").select("b", "j", "kl")
    per_batch = exits.group_by("b", "j").agg(pl.col("val").sum().alias("reduction"))
    if unit == "bdt":
        # price per KL: the batch's nearest snapshot that reports litres (the newer one first, then the closest earlier one)
        nearest = (
            per_batch.select("b", "j").join(prep.rate.rename({"j": "k"}), on="b")
            .with_columns((pl.col("k") - pl.col("j") - 1).abs().alias("dist"))
            .sort("b", "j", "dist", "k").group_by("b", "j", maintain_order=True).first().select("b", "j", "rate")
        )
        per_batch = per_batch.join(nearest, on=["b", "j"], how="left")
    per_batch = (
        per_batch.join(sales, on=["b", "j"], how="left").join(covered.select("j", "covered"), on="j", how="left")
        .with_columns(pl.col("kl").fill_null(0.0), pl.col("covered").fill_null(False))
    )
    if unit == "bdt":
        per_batch = per_batch.with_columns((pl.col("kl") * pl.col("rate").fill_null(0.0)).alias("sold"))
    else:
        per_batch = per_batch.with_columns(pl.col("kl").alias("sold"))
    per_batch = per_batch.with_columns(
        pl.when(pl.col("reduction") > EPS).then(pl.min_horizontal(pl.col("sold") / pl.col("reduction"), pl.lit(1.0))).otherwise(0.0).alias("ratio")
    ).select("b", "j", "ratio", "covered")
    joined = exits.join(per_batch, on=["b", "j"], how="left").with_columns(pl.col("covered").fill_null(False), pl.col("ratio").fill_null(0.0))
    return joined.with_columns(
        pl.when(pl.col("covered")).then(pl.col("val") * pl.col("ratio")).otherwise(0.0).alias("sec_sales"),
        pl.when(pl.col("covered")).then(pl.col("val") * (1 - pl.col("ratio"))).otherwise(0.0).alias("rotated_adjusted"),
        pl.when(pl.col("covered")).then(0.0).otherwise(pl.col("val")).alias("sales_unavailable"),
    )


def snapshot_ym(date: dt.date) -> int:
    """Year-month key of the snapshot's own calendar month (the month whose sales explain the next reduction)."""
    return date.year * 12 + date.month


def _lineage_attributes(prep: Prepared, entries: pl.DataFrame, lens: dict, unit: str) -> pl.DataFrame:
    """Brand, town, parent, RSL group and exposure share of each lineage, fixed at the month it entered."""
    f = prep.frame.group_by("b", "j").agg(
        pl.col("brand").sort().first(), pl.col("town").sort().first(), pl.col("parent").sort().first(), pl.col("rsl").sort().first(),
        pl.col(f"exposure_{unit}").sum().alias("exp"), pl.col(f"total_closing_stock_{unit}").sum().alias("stock"),
    ).with_columns(pl.when(pl.col("stock") > EPS).then((pl.col("exp") / pl.col("stock")).clip(0.0, 1.0)).otherwise(0.0).alias("exp_share"))
    return entries.join(f.rename({"j": "e"}), on=["b", "e"], how="left").with_columns(
        pl.col("brand").fill_null("Unknown brand"), pl.col("town").fill_null("Unknown town"), pl.col("parent").fill_null("Unknown parent"), pl.col("rsl").fill_null("Unknown"), pl.col("exp_share").fill_null(0.0)
    )


# ---------------------------------------------------------------- payload

def _kept(lids: list, vals: list, digits: int) -> tuple[list, list]:
    """Round lineage values and drop the ones that round to nothing."""
    rounded = sorted((i, round(v, digits)) for i, v in zip(lids, vals, strict=True))
    rounded = [(i, v) for i, v in rounded if v > 0]
    return [i for i, _ in rounded], [v for _, v in rounded]


def _pairs(rows: list, digits: int) -> list:
    return [[k, round(v, digits)] for k, v in rows if v > 10 ** -digits]


def _snapshot_attributes(prep: Prepared, attrs: pl.DataFrame, lens: dict, unit: str) -> pl.DataFrame:
    """Weighted facts for each snapshot and category, including split physical rows."""
    rows = _lens_eligible(prep.frame, lens, unit)
    if lens["cohort"]:
        rows = rows.join(_cohort_scope(prep), on=["b", "j"], how="semi")
    rows = rows.with_columns(pl.col("mit").fill_null("unclassified"))
    blended = rows.filter(pl.col("mit") == "blended")
    rows = pl.concat([rows.filter(pl.col("mit") != "blended"), *[
        blended.with_columns(pl.lit(cat).alias("mit"), *[pl.col(n) * 0.5 for n in _NUMBERS])
        for cat in ("sales_push", "rotation")
    ]])
    cat = "rsl:" + pl.col("rsl") if lens["rsl"] else pl.col("mit")
    rows = rows.with_columns(cat.alias("cat"))
    # Hubs/carry bands use the whole destination; category nodes/exits use that category.
    rows = pl.concat([rows, rows.with_columns(pl.lit("*").alias("cat"))])
    facts = rows.group_by("b", "j", "cat", "rsl").agg(
        pl.col("brand").sort().first(),
        pl.col(f"{lens['base']}_{unit}").sum().alias("weight"),
        pl.col(f"exposure_{unit}").sum().alias("exp"),
        pl.col(f"total_closing_stock_{unit}").sum().alias("stock"),
    ).with_columns(
        (pl.col("weight") / pl.col("weight").sum().over("b", "j", "cat")).alias("weight"),
        pl.when(pl.col("stock") > EPS).then((pl.col("exp") / pl.col("stock")).clip(0, 1)).otherwise(0.0).alias("exp_share"),
    )
    return attrs.select("lid", "b").join(facts, on="b")


def _aggregate(links: pl.DataFrame, attrs: pl.DataFrame, keys: list[str], rsl_lens: bool) -> dict[tuple, dict]:
    """Mixes use the destination snapshot, except exits which use their source."""
    context = pl.when(pl.col("t").str.starts_with("outcome:")).then(pl.col("s")).otherwise(pl.col("t"))
    timed = links.with_columns(
        (context.str.extract(r":M(\d+)", 1).cast(pl.Int64) - 1).alias("j"),
        context.str.extract(r"^category:M\d+:(.+)$", 1).fill_null("*").alias("cat"),
    )
    joined = timed.join(attrs.select("lid", "j", "cat", "brand", "rsl", "exp_share", "weight"), on=["lid", "j", "cat"])
    joined = joined.with_columns((pl.col("val") * pl.col("weight")).alias("val")).sort(*keys, "lid")
    out: dict[tuple, dict] = {}
    for name, column in (("rsl", "rsl"), ("brand", "brand")):
        for row in joined.group_by(*keys, column).agg(pl.col("val").sum()).sort(*keys, column).iter_rows():
            out.setdefault(tuple(row[:-2]), {}).setdefault(name, []).append((row[-2], row[-1]))
    if rsl_lens:
        for row in joined.group_by(*keys).agg((pl.col("val") * pl.col("exp_share")).sum().alias("e"), (pl.col("val") * (1 - pl.col("exp_share"))).sum().alias("n")).sort(*keys).iter_rows():
            out.setdefault(tuple(row[:-2]), {})["exposure"] = [("Exposure", row[-2]), ("Non-exposure closing stock", row[-1])]
    return out


def _snapshot_mixes(attributes: pl.DataFrame, rsl_index: dict[str, int]) -> dict:
    contexts: dict[tuple, dict] = {}
    for lid, j, cat, rsl, weight, exposure in attributes.select("lid", "j", "cat", "rsl", "weight", "exp_share").sort("j", "lid", "cat", "rsl").iter_rows():
        contexts.setdefault((lid, j), {}).setdefault(cat, []).append([rsl_index.get(rsl, 4), round(weight, 9), round(exposure, 6)])
    snapshots: dict[str, dict] = {}
    for (lid, j), mixes in contexts.items():
        base = mixes["*"]
        dominant = max(base, key=lambda row: row[1])[0]
        entry = [dominant, round(sum(row[1] * row[2] for row in base), 6)]
        if len(base) > 1 or any(mix != base for mix in mixes.values()):
            entry.append(mixes)
        snapshots.setdefault(f"M{j + 1}", {})[str(lid)] = entry
    return snapshots


def _assemble(prep: Prepared, lens: dict, unit: str, links: pl.DataFrame, transitions: pl.DataFrame, attrs: pl.DataFrame, excluded: list[dict], scale: float) -> dict:
    digits = 1 if unit == "kl" else 0  # whole BDT, tenths of a litre: both far below the Cr/KL display precision
    labels = month_labels(prep.dates)
    months = prep.months
    rsl_lens = lens["rsl"]
    hub_name = lens["hub"]
    nodes: dict[str, dict] = {}

    def month_info(j: int) -> dict:
        return {"month_key": f"M{j + 1}", "month": labels[j]}

    for j in range(months):
        nodes[f"month:M{j + 1}"] = {"id": f"month:M{j + 1}", "label": f"{labels[j]} opening {hub_name}", "kind": "month", "column": 2 * j, "color": HUB_COLOR, "sort": 0, **month_info(j)}

    def category_node(identifier: str) -> dict:
        _, month_part, cat = identifier.split(":", 2)
        j = int(month_part[1:]) - 1
        if rsl_lens:
            name = cat[4:]
            label, color, order, key = name, RSL_COLOR.get(name, "#64748B"), RSL_ORDER.index(name) + 1, name
        else:
            label, color = CATEGORY_INFO[cat]
            order, key = CATEGORY_ORDER[cat], cat
        return {"id": identifier, "label": label, "kind": "category", "column": 2 * j + 1, "color": color, "sort": order, "category": key, **month_info(j)}

    def outcome_node(identifier: str) -> dict:
        _, month_part, kind = identifier.split(":", 2)
        j = int(month_part[1:]) - 1
        if kind in ENTRIES:
            label = {"scope_entry": "Entered selected scope", "added": f"{lens['measure']} increase"}.get(kind, ENTRIES[kind][0])
            return {"id": identifier, "label": f"{label} after {labels[j]}", "kind": kind, "column": 2 * j + 1, "color": ENTRIES[kind][1], "sort": ENTRIES[kind][2], "category": kind, **month_info(j)}
        name, color, order = EXITS[kind]
        prefix = ("Reduced/Exited after " if rsl_lens else "Observed reduction after ") if kind == "resolved" else f"{name} after "
        return {"id": identifier, "label": prefix + labels[j], "kind": kind, "column": 2 * j + 2, "color": color, "sort": order, "category": kind, "hatch": kind == "sales_unavailable", **month_info(j)}

    for frame in (links, transitions):
        for identifier in sorted(set(frame["s"].to_list()) | set(frame["t"].to_list())):
            if identifier in nodes:
                continue
            nodes[identifier] = category_node(identifier) if identifier.startswith("category:") else outcome_node(identifier)

    floor = LINEAGE_FLOOR[unit]
    snapshot_attrs = _snapshot_attributes(prep, attrs, lens, unit)
    link_agg = _aggregate(links, snapshot_attrs, ["s", "t"], rsl_lens)
    link_rows = (
        links.group_by("s", "t").agg(pl.col("val").sum().alias("value"), pl.col("lid").filter(pl.col("val") >= floor), pl.col("val").filter(pl.col("val") >= floor)).filter(pl.col("value") >= MIN_LINK).sort("s", "t")
    )
    out_links = []
    for s, t, value, lids, vals in link_rows.iter_rows():
        mix = link_agg.get((s, t), {})
        out_links.append({
            "id": f"{s}>{t}", "source": s, "target": t, "value": round(value, 2),
            "li": (kept := _kept(lids, vals, digits))[0], "lv": kept[1],
            "rsl_values": _pairs(mix.get("rsl", []), digits), "brand_values": _pairs(mix.get("brand", []), digits),
            "exposure_mix_values": _pairs(mix.get("exposure", []), digits),
        })
    tr_agg = _aggregate(transitions, snapshot_attrs, ["junction", "s", "t"], rsl_lens)
    tr_rows = transitions.group_by("junction", "s", "t").agg(pl.col("val").sum().alias("value"), pl.col("lid").filter(pl.col("val") >= floor), pl.col("val").filter(pl.col("val") >= floor)).filter(pl.col("value") >= MIN_LINK).sort("junction", "s", "t")
    out_trs = []
    for i, (junction, s, t, value, lids, vals) in enumerate(tr_rows.iter_rows()):
        mix = tr_agg.get((junction, s, t), {})
        out_trs.append({
            "id": f"T{i}", "junction": junction, "source": s, "target": t, "value": round(value, 2),
            "li": (kept := _kept(lids, vals, digits))[0], "lv": kept[1],
            "rsl_values": _pairs(mix.get("rsl", []), digits), "brand_values": _pairs(mix.get("brand", []), digits),
            "exposure_mix_values": _pairs(mix.get("exposure", []), digits),
        })

    # node tooltips use the dominant side of the node's links
    incoming: dict[str, list[dict]] = {}
    outgoing: dict[str, list[dict]] = {}
    for link in out_links:
        incoming.setdefault(link["target"], []).append(link)
        outgoing.setdefault(link["source"], []).append(link)
    for identifier, nd in nodes.items():
        i, o = incoming.get(identifier, []), outgoing.get(identifier, [])
        side = i if sum(x["value"] for x in i) >= sum(x["value"] for x in o) else o
        for field in ("rsl_values", "brand_values", "exposure_mix_values"):
            totals: dict[str, float] = {}
            for link in side:
                for k, v in link[field]:
                    totals[k] = totals.get(k, 0.0) + v
            nd[field] = _pairs(list(totals.items()), digits)

    used = {k["source"] for k in out_links} | {k["target"] for k in out_links}
    brands = sorted(attrs["brand"].unique().to_list())
    brand_index = {b: i for i, b in enumerate(brands)}
    towns = sorted(attrs["town"].unique().to_list())
    town_index = {t: i for i, t in enumerate(towns)}
    parents = sorted(attrs["parent"].unique().to_list())
    parent_index = {p: i for i, p in enumerate(parents)}
    rsl_index = {g: i for i, g in enumerate(RSL_ORDER)}
    lineage = attrs.sort("lid")
    snapshots = _snapshot_mixes(snapshot_attrs, rsl_index)
    lens_meta = {
        "key": lens["key"], "lens_key": lens["key"], "label": lens["label"], "measure": lens["measure"],
        "category_dimension": "rsl_group" if rsl_lens else "mitigation_category",
        "tooltip_mix_mode": "exposure_non_exposure" if rsl_lens else "rsl_mix",
        "included_good_stock_policy": "excluded" if lens["cohort"] else "included",
        "classification_policy": "Good requires known zero risk; contradictory labels are Classification conflict",
        "basis": "Accepted saved snapshot; known units summed independently",
    }
    if lens["cohort"]:
        lens_meta["drilldown_scope_column"] = "included_in_over_10m_exposure_cohort_lens"
    uncovered = [labels[j] for j in range(months - 1) if lens["split"] and (prep.sales is None or snapshot_ym(prep.dates[j + 1]) not in prep.sales_months)]
    return {
        "schema": SCHEMA, "lens": lens["id"], "unit": unit, "unit_div": UNITS[unit]["div"], "unit_label": UNITS[unit]["label"],
        "metadata": {"lens": lens_meta, "uses_secondary_sales_exit_split": bool(lens["split"])},
        "months": [{"key": f"M{j + 1}", "date": prep.dates[j].isoformat(), "label": labels[j]} for j in range(months)],
        "nodes": [nd for identifier, nd in nodes.items() if identifier in used],
        "links": out_links, "transitions": out_trs,
        "outcome_flows": [{"source": s, "target": t, "value": value}
                          for s, t, value in links.filter(pl.col("s").str.starts_with("category:")).group_by("s", "t").agg(pl.col("val").sum()).sort("s", "t").iter_rows()],
        "lineages": {
            "brand": [brand_index[b] for b in lineage["brand"].to_list()],
            "town": [town_index[t] for t in lineage["town"].to_list()],
            "parent": [parent_index[p] for p in lineage["parent"].to_list()],
            "rsl": [rsl_index.get(g, 4) for g in lineage["rsl"].to_list()],
            "exp": [round(v, 3) for v in lineage["exp_share"].to_list()],
            "entry": lineage["e"].to_list(),
            "snapshots": snapshots,
        },
        "brands": brands, "towns": towns, "parents": parents, "rsl_groups": RSL_ORDER,
        "excluded": [{k: round(v * scale, digits) for k, v in row.items()} for row in excluded],
        "sales_unavailable_months": uncovered,
        "drawing_note": "Links below 0.5 BDT / 0.5 litre are hidden; rounded links may not sum to the unrounded known totals.",
        "hidden_flow": {f"M{j + 1}": links.filter(pl.col("s") == f"month:M{j + 1}").group_by("s", "t").agg(pl.col("val").sum()).filter(pl.col("val") < MIN_LINK)["val"].sum() for j in range(months)},
        "coverage": _diagnostics(prep.frame),
    }


def _empty_payload(prep: Prepared, lens: dict, unit: str) -> dict:
    return {
        "schema": SCHEMA, "lens": lens["id"], "unit": unit, "unit_div": UNITS[unit]["div"], "unit_label": UNITS[unit]["label"],
        "metadata": {"lens": {"key": lens["key"], "lens_key": lens["key"], "label": lens["label"], "measure": lens["measure"]}}, "months": [], "nodes": [], "links": [], "transitions": [],
        "lineages": {"brand": [], "town": [], "parent": [], "rsl": [], "exp": [], "entry": []}, "brands": [], "towns": [], "parents": [], "rsl_groups": RSL_ORDER, "excluded": [], "sales_unavailable_months": [],
    }


# ---------------------------------------------------------------- artifacts

def _signature(history_dir: Path, data_dir: Path | None) -> str:
    parts = [str(SCHEMA), str(history_dir.resolve()), str(data_dir.resolve()) if data_dir else ""] + [_stat_key(p) for p in authoritative_history_files(history_dir)]
    if data_dir is not None:
        from .io import matching_files

        with contextlib.suppress(FileNotFoundError, ValueError):
            parts += [_stat_key(Path(p)) for p in matching_files(data_dir, lambda name: "sec_" in name or "Sec_" in name)]
    return hashlib.blake2b("|".join(parts).encode(), digest_size=12).hexdigest()


def artifact_path(out_dir: Path, lens: str, unit: str, part: str = "") -> Path:
    return out_dir / f"{lens}.{unit}{'.' + part if part else ''}.json.gz"


def split_detail(payload: dict) -> dict:
    """Move per-lineage trace lists out of the first-paint payload; returns them as the lazy detail payload."""
    detail = {"links": {}, "transitions": {}, "lineages": payload.pop("lineages"), "brands": payload.pop("brands"), "towns": payload.pop("towns"), "parents": payload.pop("parents"), "rsl_groups": payload["rsl_groups"]}
    for name in ("links", "transitions"):
        for record in payload[name]:
            detail[name][record["id"]] = [record.pop("li"), record.pop("lv")]
    return detail


def _write_gz(path: Path, payload: dict) -> None:
    raw = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(gzip.compress(raw, compresslevel=4, mtime=0))
        with publication_scope():
            tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text)
        with publication_scope():
            tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


_LOCK = threading.Lock()  # short critical sections only: manifest reset and the per-key lock table
_KEY_LOCKS: weakref.WeakValueDictionary[str, threading.Lock] = weakref.WeakValueDictionary()
_ACTIVE_SCOPES: dict[Path, int] = {}
MAX_FILTER_SCOPES = 200


class InvalidFilter(ValueError):
    """A dropdown value is not present in this run’s catalog."""
_PREP_LOCK = threading.Lock()
_PREPARED: dict[str, Prepared] = {}


def _prepared(history_dir: Path, data_dir: Path | None, signature: str) -> Prepared:
    with _PREP_LOCK:  # the parsed history is shared by every lens, so it is built once
        if signature not in _PREPARED:
            _PREPARED.clear()
            _PREPARED[signature] = Prepared(load_history(history_dir), load_sales(data_dir))
        return _PREPARED[signature]


def _read_manifest(path: Path) -> dict:
    """The manifest dict, or {} when it is missing or unreadable."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _report_cutoff(as_of: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat(as_of) if as_of else None
    except ValueError as exc:
        raise InvalidFilter("Invalid report date; use YYYY-MM-DD") from exc


def filter_options(history_dir: Path, data_dir: Path | None, out_dir: Path, filters: dict[str, list[str]] | None = None, *, as_of: str | None = None, quick: bool = False) -> dict:
    """Catalogs for the matching report scope, optionally with joint snapshot-row counts."""
    cutoff = _report_cutoff(as_of)
    signature = _signature(history_dir, data_dir)
    manifest = _read_manifest(out_dir / "cached" / signature / "manifest.json")
    if not quick and not filters and not cutoff and manifest.get("signature") == signature and "filters" in manifest:
        return manifest["filters"]
    prep = _prepared(history_dir, data_dir, signature)
    scoped = prep.scoped(filters or {}, cutoff)
    result = _filter_catalog(scoped, scoped=bool(filters or cutoff))
    if quick:
        result['quick'] = count_facts([scoped.frame],
            {key: {'material': 'material_code', 'mitigation': 'status'}.get(key, key) for key in FILTER_KEYS},
            noun='snapshot rows')
    return result


def _filter_catalog(prep: Prepared, *, scoped: bool = False) -> dict:
    catalog: dict = {
        name: (RSL_ORDER if name == "rsl" else prep.frame[{"material": "material_code", "mitigation": "status"}.get(name, name)].unique().sort().to_list())
        for name in FILTER_KEYS
    }
    catalog['category'] = [value for value in STOCK_CATEGORIES if not scoped or value in catalog['category']]
    if scoped:
        present = set(prep.frame["rsl"].unique().to_list())
        catalog["rsl"] = [value for value in RSL_ORDER if value in present]
    materials = prep.frame.select("material_code", "material").unique().sort("material_code", "material")
    catalog["material"] = [code for code in catalog["material"] if code]
    catalog["material_labels"] = {
        row["material_code"]: f'{row["material"]} · {row["material_code"]}' if row["material"] else row["material_code"]
        for row in materials.to_dicts() if row["material_code"]
    }
    return catalog


def _prune_scopes(root: Path, keep: Path) -> None:
    """Under _LOCK: retention is optional; Windows may hold old cache files open."""
    with contextlib.suppress(FileNotFoundError, PermissionError):
        scopes = [p for p in root.iterdir() if p.is_dir()]
        excess = len(scopes) - MAX_FILTER_SCOPES
        if excess <= 0:
            return
        candidates = [p for p in scopes if p != keep and p not in _ACTIVE_SCOPES]
        for old in sorted(candidates, key=lambda p: p.stat().st_mtime_ns)[:excess]:
            try:
                shutil.rmtree(old)
            except (FileNotFoundError, PermissionError):
                continue


@contextlib.contextmanager
def _lease_cache(out: Path):
    """Keep current files leased; a new input signature never replaces old files."""
    with _LOCK:
        with publication_scope():
            out.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(PermissionError):
                os.utime(out, None)  # retention hint, not a prerequisite for reading a graph
        _ACTIVE_SCOPES[out] = _ACTIVE_SCOPES.get(out, 0) + 1
    try:
        yield out
    finally:
        with _LOCK:
            _ACTIVE_SCOPES[out] -= 1
            if not _ACTIVE_SCOPES[out]:
                del _ACTIVE_SCOPES[out]
            try:
                with publication_scope():
                    _prune_scopes(out.parent, keep=out)
            except InterruptedError:
                pass  # Retention cleanup is optional during shutdown.


@contextlib.contextmanager
def cached_artifact(history_dir: str | Path, data_dir: str | Path | None, out_dir: str | Path, lens: str, unit: str, filters: dict[str, list[str]] | None = None, *, as_of: str | None = None, selection: str | None = None, selection_path: list[dict] | None = None):
    """Lease a payload through the response read, protecting it from concurrent cache eviction."""
    if lens not in LENS_BY_ID or unit not in UNITS:
        raise ValueError("Unknown lens or unit")
    spec = LENS_BY_ID[lens]
    raw_filters = {name: sorted(set(values)) for name, values in (filters or {}).items() if name in FILTER_KEYS}
    cutoff = _report_cutoff(as_of)
    if selection is not None and (not selection or len(selection) > 240):
        raise InvalidFilter("Invalid category or band selection")
    if selection_path is not None:
        selection_path = validate_selection_path(selection_path)
        if selection is not None:
            raise InvalidFilter("Choose one selection format")
    base = Path(out_dir).resolve()
    history_dir = Path(history_dir)
    data_dir = Path(data_dir) if data_dir else None
    signature = _signature(history_dir, data_dir)
    if raw_filters:
        catalog = filter_options(history_dir, data_dir, base)
        for name, values in raw_filters.items():
            if not set(values).issubset(catalog[name]):
                raise InvalidFilter(f"Unknown {name} filter value")
    filters = _effective_filters(spec, raw_filters)
    scoped_request = bool(filters or cutoff or selection or selection_path)
    scope = signature
    if scoped_request:
        scope = hashlib.blake2b(json.dumps({"signature": signature, "filters": filters, "as_of": as_of, "selection": selection, "selection_path": selection_path}, sort_keys=True).encode(), digest_size=12).hexdigest()
    # Legacy root/filtered caches are never read or deleted during an upgrade.
    out = base / "cached" / scope
    with _lease_cache(out):
        with _LOCK:
            key_lock = _KEY_LOCKS.setdefault(f"{out}|{lens}|{unit}", threading.Lock())
        target = artifact_path(out, lens, unit)
        if not target.exists():
            with key_lock:  # one cold build per lens and unit; ready payloads bypass the build lock
                if not target.exists():
                    prep = _prepared(history_dir, data_dir, signature)
                    if selection_path:
                        payload = build_selection_path(prep.scoped({}, cutoff), LENS_BY_ID[lens], unit, filters, selection_path)
                    elif selection:
                        payload = build_selection(prep.scoped({}, cutoff), LENS_BY_ID[lens], unit, filters, selection)
                    else:
                        payload = build_lens(prep.scoped(filters, cutoff) if scoped_request else prep, LENS_BY_ID[lens], unit)
                    payload["filters"] = {key: values for key, values in filters.items() if not (selection or selection_path) or key != "rsl"}
                    payload["as_of"] = as_of
                    _write_payload(out, payload, lens, unit)
        yield target


def ensure(history_dir: str | Path, data_dir: str | Path | None, out_dir: str | Path, lens: str, unit: str, filters: dict[str, list[str]] | None = None) -> Path:
    """Build/cache one artifact. HTTP callers use cached_artifact to keep it leased while reading."""
    with cached_artifact(history_dir, data_dir, out_dir, lens, unit, filters) as path:
        return path


def _write_payload(out: Path, payload: dict, lens: str, unit: str) -> None:
    payload.pop("_compute_s", None)  # keeps payload bytes identical across rebuilds of the same input
    detail = split_detail(payload)
    _write_gz(artifact_path(out, lens, unit, "detail"), detail)
    _write_gz(artifact_path(out, lens, unit), payload)


def build_all(history_dir: str | Path, data_dir: str | Path | None, out_dir: str | Path, units: tuple[str, ...] = ("bdt", "kl")) -> dict:
    """Write every lens and unit as gzip JSON; skip work when the inputs are unchanged."""
    started = time.perf_counter()
    history_dir = Path(history_dir)
    data_dir = Path(data_dir) if data_dir else None
    signature = _signature(history_dir, data_dir)
    out = Path(out_dir).resolve() / "cached" / signature
    with _lease_cache(out):
        manifest_path = out / "manifest.json"
        manifest = _read_manifest(manifest_path)
        if manifest.get("signature") == signature and manifest.get("snapshots") and all(artifact_path(out, spec["id"], u).exists() for spec in LENSES for u in units):
            return {**manifest, "cached": True}
        prep = Prepared(load_history(history_dir), load_sales(data_dir))
        if _signature(history_dir, data_dir) != signature:
            # First Excel read may publish its authoritative sibling record.
            # Publish the warm graph under that resulting manifest, not the old one.
            return build_all(history_dir, data_dir, out_dir, units)
        timings = {}
        for lens in LENSES:
            for unit in units:
                payload = build_lens(prep, lens, unit)
                timings[f"{lens['id']}.{unit}"] = payload.get("_compute_s")
                _write_payload(out, payload, lens["id"], unit)
        manifest = {
            "signature": signature, "schema": SCHEMA, "snapshots": [d.isoformat() for d in prep.dates],
            "lenses": [{k: lens[k] for k in ("id", "key", "label", "short", "measure", "rsl", "split", "cohort")} for lens in LENSES],
            "filters": _filter_catalog(prep),
            "has_sales": prep.sales is not None, "build_s": round(time.perf_counter() - started, 3), "timings": timings,
        }
        _write_text_atomic(manifest_path, json.dumps(manifest))
        return {**manifest, "cached": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history-dir", default="history")
    parser.add_argument("--data-dir", default="sample_input")
    parser.add_argument("--output-dir", default="output/evolution")
    args = parser.parse_args()
    result = build_all(args.history_dir, args.data_dir, args.output_dir)
    print(json.dumps({k: v for k, v in result.items() if k != "lenses"}, indent=1))


if __name__ == "__main__":
    main()

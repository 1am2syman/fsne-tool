"""Saved-report stock, exposure and liquidation by town / brand / parent / RSL.

All stock is included, not just Actionable stock. Each calendar month uses its
latest saved snapshot; missing snapshots remain gaps, never fabricated zeroes.
Percentages are calculated from summed BDT, never averaged from batch percentages.
"""
import polars as pl

from .classification import annotate, report_category
from .io import date as parse_date

ORDER = ['< 3M', '3M - 6M', '6M - 10M', '> 10M']
METRICS = ['stock', 'exposure', 'lnd']
KEYS = ['month', 'town', 'brand', 'parent', 'description', 'rsl', 'category']
COVERAGE = [
    'rows', 'conflict_rows', 'unclassified_rows', 'unknown_status_rows', 'incomplete_input_rows',
    'missing_rows', 'conflict_known_total', 'unclassified_known_total',
    'unclassified_known_rows', 'unclassified_missing_rows',
]
_MEASURES = {
    'bdt': (
        ('stock', ('total_closing_stock_bdt', 'DB Landing value'), True),
        ('exposure', ('exposure_bdt', 'exposure'), False),
        ('lnd', ('lnd_fc_bdt', 'lnd'), False),
    ),
    'kl': (
        ('stock', ('total_closing_stock_kl', 'Closing Stock'), True),
        ('exposure', ('exposure_kl', 'exp_vol'), False),
        ('lnd', ('lnd_fc_kl', 'lnd_vol'), False),
    ),
}


def _measure(frame: pl.DataFrame, names: tuple[str, ...], *, strict: bool, alias: str) -> pl.Expr:
    source = next((name for name in names if name in frame.columns), None)
    if source is None:
        return pl.repeat(None, pl.len(), dtype=pl.Float64).alias(alias)
    value = pl.col(source).cast(pl.Float64, strict=strict)
    return pl.when(value.is_finite()).then(value).otherwise(None).alias(alias)


def normalise(frame: pl.DataFrame, unit: str = "bdt") -> pl.DataFrame:
    def text(name: str) -> pl.Expr:
        return pl.col(name).cast(pl.String).str.strip_chars().replace('', None)

    annotated = annotate(frame)
    return annotated.select(
        parse_date('report_date').alias('date'),
        text('Town').fill_null('Unknown town').alias('town'),
        text('Brand Name').fill_null('Unknown brand').alias('brand'),
        pl.coalesce(text('parent_material_code'), text('Material Code')).fill_null('Unknown parent').alias('parent'),
        text('Material Code').alias('material'),
        text('material_desc').alias('description'),
        text('rsl_group').fill_null('Unknown').alias('rsl'),
        report_category(frame),
        'classification_conflict', 'classification_issue', 'exposure_bdt_missing', 'exposure_kl_missing',
        pl.col('classification_unknown_status').cast(pl.Int64).alias('unknown_status_rows'),
        pl.col('classification_incomplete_inputs').cast(pl.Int64).alias('incomplete_input_rows'),
        *[_measure(frame, names, strict=strict, alias=target)
          for target, names, strict in _MEASURES[unit]],
    ).filter(pl.col('date').is_not_null()).with_columns(
        pl.lit(1).alias('rows'),
        pl.col('classification_conflict').cast(pl.Int64).alias('conflict_rows'),
        (pl.col('category') == 'Unclassified').cast(pl.Int64).alias('unclassified_rows'),
        pl.col(f'exposure_{unit}_missing').cast(pl.Int64).alias('missing_rows'),
        pl.when(pl.col('classification_conflict')).then(pl.col('exposure')).otherwise(0).alias('conflict_known_total'),
        pl.when(pl.col('category') == 'Unclassified').then(pl.col('exposure')).otherwise(0).alias('unclassified_known_total'),
        ((pl.col('category') == 'Unclassified') & ~pl.col(f'exposure_{unit}_missing')).cast(pl.Int64).alias('unclassified_known_rows'),
        ((pl.col('category') == 'Unclassified') & pl.col(f'exposure_{unit}_missing')).cast(pl.Int64).alias('unclassified_missing_rows'),
    )


def aggregate(history: pl.DataFrame, *, materials: bool = False) -> pl.DataFrame:
    """Latest snapshot per calendar month, with canonical parent descriptions."""
    h = history.with_columns(pl.col('date').dt.truncate('1mo').alias('month'))
    h = h.filter(pl.col('date') == pl.col('date').max().over('month'))
    descriptions = h.sort('date', descending=True).group_by('brand', 'parent').agg(
        pl.col('description').filter(pl.col('material') == pl.col('parent')).drop_nulls().first().alias('own'),
        pl.col('description').drop_nulls().first().alias('fallback'),
    ).select('brand', 'parent', pl.coalesce('own', 'fallback', 'parent').alias('description'))
    return (h.drop('description').join(descriptions, on=['brand', 'parent'])
            .group_by([*KEYS, *(['material'] if materials else [])]).agg(pl.col([*METRICS, *[c for c in COVERAGE if c in h.columns]]).sum()).sort(KEYS))



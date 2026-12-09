"""Add filter projections from saved facts without rebuilding or pricing a report."""

from __future__ import annotations

import calendar
from collections.abc import Sequence
from pathlib import Path

import polars as pl

from server.meta import POLICY_VERSION
from src.classification import report_category
from src.movement import (
    BRAND,
    KEY,
    PARENT,
    RSL,
    normalise,
    transform_parent_series,
    transform_series,
)
from src.movement import (
    monthly as movement_monthly,
)
from src.rescue import (
    PAGES,
    _cohorts,
    category,
    monthly,
    outcome_aggregations,
    saved_report,
)
from src.stock_categories import CATEGORIES
from ui.movement_balances import endpoint_payload
from ui.movement_data import METHOD, SCOPE
from ui.movement_data import payload as movement_payload
from ui.rescue_data import OUTCOME_METHOD, outcome_values, shelf_life_facts

_FIELDS = {'lm': 'lm_stock_bdt', 'o': 'cm_no_new_bdt', 'n': 'cm_new_bdt', 'r': 'reduced_bdt'}


def _materials(current: pl.DataFrame) -> dict:
    """Use the full frozen report, including stock outside the displayed batch cap."""
    rows = current.select(
        pl.col('Material Code').cast(pl.String).str.strip_chars().alias('code'),
        pl.col('parent_material_code').cast(pl.String).str.strip_chars().replace('', None).alias('parent'),
        pl.col('material_desc').cast(pl.String).alias('desc'),
    ).with_columns(pl.coalesce('parent', 'code').alias('parent'))
    descriptions = rows.group_by('parent').agg(
        pl.col('desc').filter(pl.col('code') == pl.col('parent')).drop_nulls().first().alias('own'),
        pl.col('desc').drop_nulls().mode().sort().first().alias('mode'),
    ).select('parent', pl.coalesce('own', 'mode', 'parent').alias('pdesc'))
    return {r['code']: {'parent': r['parent'], 'pdesc': r['pdesc']}
            for r in rows.join(descriptions, on='parent', how='left').drop_nulls('code')
            .unique('code', keep='first', maintain_order=True).iter_rows(named=True)}


def _action_plan_filters(pages: dict, raw_history: Sequence[pl.DataFrame]) -> dict:
    """Attach allocated exact LM row contributions to their own LM dimensions.

    Physical matching/allocation happens before filtering. Filtering a planned
    member can therefore never pull in an unplanned member's opening amount.
    """
    saved = pl.concat([saved_report(frame) for frame in raw_history], how='vertical_relaxed')
    dimensions = pl.concat([normalise(frame) for frame in raw_history], how='vertical_relaxed').with_columns(
        pl.col(BRAND).alias('brand'),
        pl.coalesce(pl.col(PARENT).replace('', None), 'material_code').fill_null('').alias('parent'),
    )
    dimensions = monthly(dimensions).with_columns(
        pl.col('report_date').rank('dense').cast(pl.Int32).alias('_i'),
    )
    result = dict(pages)
    for key, original in pages.items():
        page = PAGES.get(key)
        if page is None:
            continue
        filters = {}
        for field, bands, category_field in [
            ('filter_trend', (page.band,), None),
            ('filter_outcomes', page.outcome_bands, 'c'),
        ]:
            lm = dimensions.select('_i', 'batch_index', 'brand', 'parent', 'town', 'material_code',
                                   pl.lit(True).alias('_dimensioned'))
            cohorts = _cohorts(saved, bands).with_columns(category()).join(
                lm, on=['_i', 'batch_index'], how='left', validate='1:1',
            )
            if cohorts['_dimensioned'].null_count():
                raise ValueError('Action plan cohort rows must resolve to their own LM dimensions')
            by = ['brand', 'parent', 'town', 'material_code', 'cm_date'] + (['category'] if category_field else [])
            grouped = cohorts.group_by(by).agg(
                *outcome_aggregations(), pl.col(KEY).unique().sort().alias('batch_keys'),
            ).sort(by)
            records = []
            for row in grouped.iter_rows(named=True):
                record = {k: row[k] for k in ('brand', 'parent', 'town')}
                record['material'] = row['material_code']
                record.update({
                    'date': row['cm_date'].isoformat(),
                    'batch_keys': row['batch_keys'],
                    **outcome_values(row),
                })
                if category_field:
                    record.update(c=row['category'], n=row['batches'])
                else:
                    record.update(m=row['cm_date'].strftime('%b'), batches=row['batches'])
                records.append(record)
            filters[field] = records
        result[key] = {**original, 'outcome_method': dict(OUTCOME_METHOD), **filters}
    return result


def _movement_facets(history: pl.DataFrame, series: dict, descriptions: dict,
                     columns: tuple[str, str], *, measure: bool = False) -> list[dict]:
    """Project saved measures with the same batch matching and calendar as movement."""
    history = history.with_columns(pl.col('category').fill_null('Unclassified').alias('mitigation'))
    if measure:
        history = history.with_columns(pl.when(pl.col(c).is_finite()).then(pl.col(c)).alias(c) for c in columns)
        has_value = pl.any_horizontal(*[pl.col(c).fill_null(0) > 0 for c in columns])
        history = history.with_columns(pl.when(has_value).then(pl.col('remarks')).otherwise(None).alias('remarks'))
    keys = (BRAND, PARENT, 'town', 'mitigation', 'material_code', RSL)
    year, previous, month_slots = series['year'], 13, {}
    for i in range(len(series['labels']) - 1, -1, -1):
        month = list(calendar.month_abbr).index(series['labels'][i])
        if month > previous:
            year -= 1
        month_slots[(year, month)] = i
        previous = month
    group_slots = {g: i for i, g in enumerate(series['groups'])}
    frames = [transform_series(history, months=len(series['labels']), keys=keys, stock_column=column)
              for column in columns]
    volume = {(r['brand'], r[PARENT], r['town'], r['mitigation'], r['material_code'], r[RSL], r['month']): r
              for r in frames[1].iter_rows(named=True)}
    facets = {}
    for row in frames[0].iter_rows(named=True):
        date = row['month']
        slot, group = month_slots.get((date.year, date.month)), group_slots.get(row[RSL])
        if slot is None or group is None:
            continue
        key = (row['brand'], row[PARENT], row['town'], row['mitigation'], row['material_code'])
        kl = volume[(*key, row[RSL], date)]
        if measure and not any((r[c] or 0) != 0 for r in (row, kl) for c in _FIELDS.values()):
            continue
        facet = facets.setdefault(key, {
            'brand': row['brand'], 'parent': row[PARENT], 'mitigation': row['mitigation'],
            'pdesc': descriptions.get(row[PARENT], row[PARENT]), 'town': row['town'],
            'material': row['material_code'], 'm': [None] * len(series['labels']),
        })
        if facet['m'][slot] is None:
            facet['m'][slot] = [None] * len(series['groups'])
        facet['m'][slot][group] = {
            **{k: row[c] for k, c in _FIELDS.items()},
            'rem': row['remarks'], 'kl': {k: kl[c] for k, c in _FIELDS.items()},
        }
    return list(facets.values())


def enrich_payload(payload: dict, raw_history: Sequence[pl.DataFrame], current: pl.DataFrame,
                   data_dir: Path | None = None) -> dict:
    """Derive all-stock movement/filters without changing frozen report measures.

    Older Actionable-only SERIES data is replaced once from private snapshots;
    saved DOH and other reports are retained. Facets follow SERIES labels/groups. Both
    units retain saved precision so rounding many town cells cannot change the
    all-filter totals. Action-plan filters use LM cohort dimensions and retain
    the original trend/outcome matching and measures. Regions come from the
    run's input shelf-life export when available. Input payloads are not mutated.
    """
    series = payload['SERIES']
    normalized = [normalise(frame).with_columns(frame.select(report_category(frame))['category'])
                  for frame in raw_history]
    history = pl.concat(normalized, how='vertical_relaxed')
    history = history.with_columns(
        pl.coalesce(pl.col(PARENT).replace('', None), 'material_code').fill_null('').alias(PARENT),
    )
    if series.get('scope') != SCOPE or series.get('method') != METHOD:
        series = {**series, **movement_payload(history, months=len(series.get('labels', [])) or 6)}
    materials = _materials(current)
    descriptions = {r['parent_code']: r['parent_desc'] for r in
                    transform_parent_series(history).iter_rows(named=True)}
    descriptions.update({p['c']: p['d'] for b in series.get('brands', []) for p in b.get('p', [])})
    stock_columns = ('total_closing_stock_bdt', 'total_closing_stock_kl')
    facets = _movement_facets(history, series, descriptions, stock_columns)
    measures = {}
    dates = movement_monthly(history)['report_date'].drop_nulls().unique().sort().to_list()[-(len(series['labels']) + 1):]
    window = history.filter(pl.col('report_date').is_in(dates))
    active = [raw for raw, frame in zip(raw_history, normalized, strict=True)
              if frame['report_date'].is_in(dates).any()]
    for name, columns in (('stock', stock_columns),
                          ('exposure', ('exposure_bdt', 'exposure_kl')),
                          ('lnd', ('lnd_fc_bdt', 'lnd_fc_kl'))):
        missing = sorted({column for frame in active for column in columns if column not in frame.columns})
        if missing:
            measures[name] = {'available': False, 'reason': 'Missing saved columns: ' + ', '.join(missing), 'facets': []}
            continue
        missing_rows = {unit: window.filter(~pl.col(column).is_finite().fill_null(False)).height
                        for unit, column in zip(('bdt', 'kl'), columns, strict=True)}
        bdt_col, kl_col = columns
        missing_frame = window.with_columns(
            (~pl.col(bdt_col).is_finite().fill_null(False)).cast(pl.Int64).alias('_mb'),
            (~pl.col(kl_col).is_finite().fill_null(False)).cast(pl.Int64).alias('_mk'),
        ).filter((pl.col('_mb') > 0) | (pl.col('_mk') > 0))
        missing_detail = []
        if not missing_frame.is_empty():
            grouped = missing_frame.group_by('report_date', 'category', RSL).agg(
                pl.col('_mb').sum().alias('bdt'),
                pl.col('_mk').sum().alias('kl'),
            ).sort('report_date', 'category', RSL)
            missing_detail = [
                {'date': r['report_date'].isoformat(), 'month': r['report_date'].strftime('%b %Y'),
                 'category': r['category'], 'rsl': r[RSL], 'bdt': int(r['bdt']), 'kl': int(r['kl'])}
                for r in grouped.iter_rows(named=True)
            ]
        measures[name] = {'available': True, 'missing_rows': missing_rows, 'missing_detail': missing_detail,
                          'facets': _movement_facets(history, series, descriptions, columns, measure=True)}
    regions, _ = shelf_life_facts(data_dir)
    region_map = {r['Town']: r['Region Name'] for r in regions.iter_rows(named=True)} if regions is not None else {}
    result = {**payload, 'SERIES': {**series, 'facets': facets, 'categories': list(CATEGORIES),
                                    'balance_data': endpoint_payload(history, len(series['labels']), descriptions),
                                    'measure_version': 5, 'measures': measures,
                                    'classification_policy': POLICY_VERSION,
                                    'materials': materials, 'regions': region_map, 'global_filter_version': 1}}
    pages = payload.get('ACTIONPLANS', {})
    pending = {key: page for key, page in pages.items()
               if key in PAGES and not page.get('outcomes_unavailable')
               and (page.get('outcome_method') != OUTCOME_METHOD
                    or not {'filter_trend', 'filter_outcomes'} <= page.keys())}
    if pending:
        missing = sorted({column for frame in raw_history for column in ('lnd_fc_bdt', 'lnd_fc_kl')
                          if column not in frame.columns})
        if missing:
            if any(not {'filter_trend', 'filter_outcomes'} <= page.keys() for page in pending.values()):
                raise ValueError('Cannot upgrade legacy action-plan filters: missing saved columns: ' + ', '.join(missing))
        else:
            result['ACTIONPLANS'] = {**pages, **_action_plan_filters(pending, raw_history)}
    return result

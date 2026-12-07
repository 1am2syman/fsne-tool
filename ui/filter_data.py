"""Add filter projections from saved facts without rebuilding or pricing a report."""

from __future__ import annotations

import calendar
from collections.abc import Sequence
from pathlib import Path

import polars as pl

from src.movement import (
    BRAND,
    PARENT,
    RSL,
    normalise,
    transform_parent_series,
    transform_series,
)
from src.rescue import (
    PAGES,
    _cohorts,
    category,
    monthly,
    outcome_aggregations,
    saved_report,
)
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
            grouped = cohorts.group_by(by).agg(outcome_aggregations()).sort(by)
            records = []
            for row in grouped.iter_rows(named=True):
                record = {k: row[k] for k in ('brand', 'parent', 'town')}
                record['material'] = row['material_code']
                record.update({
                    'date': row['cm_date'].isoformat(),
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
    history = pl.concat([normalise(frame) for frame in raw_history], how='vertical_relaxed')
    history = history.with_columns(
        pl.coalesce(pl.col(PARENT).replace('', None), 'material_code').fill_null('').alias(PARENT),
    )
    if series.get('scope') != SCOPE or series.get('method') != METHOD:
        series = {**series, **movement_payload(history, months=len(series.get('labels', [])) or 6)}
    materials = _materials(current)
    descriptions = {r['parent_code']: r['parent_desc'] for r in
                    transform_parent_series(history).iter_rows(named=True)}
    descriptions.update({p['c']: p['d'] for b in series.get('brands', []) for p in b.get('p', [])})
    # Add category as a grouping dimension after physical batch matching. Surviving
    # keys use CM status; exited keys retain LM status, just like RSL alignment.
    history = history.with_columns(pl.col('status').fill_null('').alias('mitigation'))
    keys = (BRAND, PARENT, 'town', 'mitigation', 'material_code', RSL)
    # Keep the saved calendar, including a year boundary and empty-cohort months.
    year = series['year']
    previous = 13
    month_slots = {}
    for i in range(len(series['labels']) - 1, -1, -1):
        month = list(calendar.month_abbr).index(series['labels'][i])
        if month > previous:
            year -= 1
        month_slots[(year, month)] = i
        previous = month
    group_slots = {g: i for i, g in enumerate(series['groups'])}
    frames = [transform_series(history, months=len(series['labels']), keys=keys, stock_column=column)
              for column in ('total_closing_stock_bdt', 'total_closing_stock_kl')]
    volume = {(r['brand'], r[PARENT], r['town'], r['mitigation'], r['material_code'], r[RSL], r['month']): r
              for r in frames[1].iter_rows(named=True)}
    facets = {}
    for row in frames[0].iter_rows(named=True):
        date = row['month']
        slot = month_slots.get((date.year, date.month))
        group = group_slots.get(row[RSL])
        if slot is None or group is None:
            continue
        key = (row['brand'], row[PARENT], row['town'], row['mitigation'], row['material_code'])
        facet = facets.setdefault(key, {
            'brand': row['brand'], 'parent': row[PARENT], 'mitigation': row['mitigation'],
            'pdesc': descriptions.get(row[PARENT], row[PARENT]), 'town': row['town'],
            'material': row['material_code'],
            'm': [None] * len(series['labels']),
        })
        if facet['m'][slot] is None:
            facet['m'][slot] = [None] * len(series['groups'])
        kl = volume[(*key, row[RSL], date)]
        facet['m'][slot][group] = {
            **{k: row[c] for k, c in _FIELDS.items()},
            'rem': row['remarks'], 'kl': {k: kl[c] for k, c in _FIELDS.items()},
        }
    regions, _ = shelf_life_facts(data_dir)
    region_map = {r['Town']: r['Region Name'] for r in regions.iter_rows(named=True)} if regions is not None else {}
    result = {**payload, 'SERIES': {**series, 'facets': list(facets.values()),
                                  'materials': materials, 'regions': region_map, 'global_filter_version': 1}}
    if payload.get('ACTIONPLANS'):
        result['ACTIONPLANS'] = _action_plan_filters(payload['ACTIONPLANS'], raw_history)
    return result

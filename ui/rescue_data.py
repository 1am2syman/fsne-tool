"""Serialize the Action plans pages (rescue, rebalance, loading-watch) for the dashboard.

Aggregation by brand / parent / town happens in the page from the batch rows, so
every hierarchy order and search shows sums of the same facts.
"""
from pathlib import Path

import polars as pl

from src.io import date as parse_date
from src.io import matching_files
from src.rescue import (
    PAGES,
    PLAN_CATEGORIES,
    Page,
    batches,
    has_usable_plan,
    incumbent_trend,
    lots,
    previous_month_plans,
    remark_outcomes,
    saved_report,
)

COLS = ['batch_index', 'brand', 'parent', 'pdesc', 'town', 'material', 'mdesc', 'batch', 'rsl',
        'exp_kl', 'exp_bdt', 'lnd_kl', 'lnd_bdt', 'cs', 'plan', 'status', 'has_plan']
ROTATION = ['rot_kl', 'rot_bdt']  # loading-watch only: the report's rotation_req_*, after LND FC
CURRENT_COLS = ['current_plan', 'current_status', 'current_has_plan']


def with_current_plans(pages: dict[str, dict], snapshot: pl.DataFrame) -> dict[str, dict]:
    """Attach private snapshot entries by exact batch key, without changing frozen measures or LM plans.

    Snapshot entries can be carried labels before acceptance; the renderer exposes
    upload provenance separately so they never count as accepted current plans.
    Also upgrades cached page payloads without rebuilding any calculations.
    """
    entries = saved_report(snapshot)
    result = {}
    for key, page in pages.items():
        current = entries.filter(pl.col('report_date').cast(pl.String) == page['date'])
        keys = current['batch_index']
        if keys.null_count() or (keys.str.strip_chars() == '').any() or keys.n_unique() != current.height:
            raise ValueError('Current snapshot batch_index must be nonblank and unique')
        current = current.with_columns(has_usable_plan().alias('has_plan'))
        plans = {r['batch_index']: (r['action_plan'], r['mitigation_status'], r['has_plan'])
                 for r in current.iter_rows(named=True)}
        # Replace these columns when refreshing an already upgraded projection.
        keep = [i for i, c in enumerate(page['cols']) if c not in CURRENT_COLS]
        batch = page['cols'].index('batch_index')
        result[key] = {**page, 'cols': [page['cols'][i] for i in keep] + CURRENT_COLS,
                       'rows': [[row[i] for i in keep] + list(plans.get(str(row[batch]), (None, None, False)))
                                for row in page['rows']]}
    return result


def shelf_life_facts(data_dir: Path | None) -> tuple[pl.DataFrame | None, pl.DataFrame | None]:
    """Town → Region and batch → cases (CS) from the shelf-life export.

    The report keeps neither column. Batch identity follows soh_db exactly:
    lower-case town + material code + batch code. Either frame is None when
    the export lacks its columns.
    """
    if data_dir is None:
        return None, None
    try:
        paths = matching_files(data_dir, lambda n: 'shelflife' in n or 'Shelflife' in n, excel=False)
        frame = pl.concat([pl.read_csv(p, infer_schema=False) for p in paths], how='diagonal')
    except FileNotFoundError:
        return None, None
    regions = cases = None
    if {'Town', 'Region Name'} <= set(frame.columns):
        regions = frame.drop_nulls('Town').group_by('Town').agg(pl.col('Region Name').drop_nulls().first())
    if {'Town', 'Material Code', 'Batch code', 'CS'} <= set(frame.columns):
        cases = frame.select(
            pl.concat_str(pl.col('Town').str.to_lowercase(),
                          pl.col('Material Code').cast(pl.Int64, strict=False).cast(pl.String),
                          pl.col('Batch code')).alias('batch_index'),
            pl.col('CS').cast(pl.Float64, strict=False).alias('cs'),
        ).group_by('batch_index').agg(pl.col('cs').sum())
    return regions, cases


def _pair(kl, bdt) -> dict:
    return {'kl': float(kl) if kl is not None else None,
            'bdt': float(bdt) if bdt is not None else None}


OUTCOME_METHOD = {
    'scope': 'all-risk',
    'planned_scope': 'usable-plan-rows',
    'allocation': 'lm-unit-share-of-physical-key',
    'planned_cm': 'capped-survival',
    'interpretation': 'observed-change-not-proven-plan-success',
    'count_unit': 'exact-lm-row-observations',
    'batches_additive': False,
    'filtered_batch_identity': 'month-and-physical-key',
}


def outcome_values(row: dict) -> dict:
    """One outcome schema for unfiltered and filtered views.

    lm/cm are all-risk observations. planned.cm is capped survival, and
    planned.increase is allocated same-key growth. Coverage counts are additive
    exact LM row observations; a nonzero unit missing count forbids treating the
    corresponding total/difference as complete. Numeric zeros on an empty
    planned subset have planned.rows=0. Physical batch counts are not additive
    across categories/dimensions when one key has multiple LM member rows.
    """
    return {
        'lm': _pair(row['lm_kl'], row['lm_bdt']),
        'cm': _pair(row['cm_kl'], row['cm_bdt']),
        'planned': {
            'rows': row['planned_rows'],
            **{side: _pair(row[f'planned_{side}_kl'], row[f'planned_{side}_bdt'])
               for side in ('lm', 'cm', 'increase')},
        },
        'coverage': {
            'rows': row['rows'], 'planned_rows': row['planned_rows'],
            'unplanned_rows': row['rows'] - row['planned_rows'],
            **{f'{prefix}_missing': {unit: row[f'{prefix}_{unit}_missing'] for unit in ('kl', 'bdt')}
               for prefix in ('lm', 'cm', 'planned_lm', 'planned_cm', 'planned_increase')},
        },
    }


def build_pages(current: pl.DataFrame, history: list[pl.DataFrame], data_dir: Path | None = None,
                output_dir: Path | None = None) -> dict[str, dict]:
    """Payload per page key; with ``output_dir`` also each page's batch population plan notes resolve against."""
    snapshot = current.select(parse_date('report_date')).item(0, 0)
    saved = pl.concat([saved_report(f) for f in history], how='vertical_relaxed')
    plans, lm_date = previous_month_plans(saved, snapshot)
    regions, cases = shelf_life_facts(data_dir)
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
    pages = {key: _page(page, current, saved, plans, snapshot, lm_date, regions, cases, output_dir)
             for key, page in PAGES.items()}
    return with_current_plans(pages, saved)


def _page(page: Page, current: pl.DataFrame, saved: pl.DataFrame, plans: pl.DataFrame, snapshot, lm_date,
          regions: pl.DataFrame | None, cases: pl.DataFrame | None, output_dir: Path | None) -> dict:
    rows = batches(current, plans, page)
    rows = rows.join(cases, on='batch_index', how='left', validate='m:1') if cases is not None \
        else rows.with_columns(pl.lit(None, dtype=pl.Float64).alias('cs'))
    if output_dir is not None:
        rows.select('batch_index', pl.col('Brand Name').alias('brand'), pl.col('Material Code').cast(pl.String).alias('material'),
                    pl.col('Town').alias('town'), 'has_plan').write_parquet(output_dir / page.batches_file)
    trend = incumbent_trend(saved, page)
    outcomes, window = remark_outcomes(saved, page)
    return {
        'page': page.meta,
        'date': snapshot.isoformat(),
        'lm_date': lm_date.isoformat() if lm_date else None,
        'lm_label': lm_date.strftime('%b %Y') if lm_date else 'Last month',
        'cols': COLS + (ROTATION if page.rotation else []),
        'rows': rows.select(
            'batch_index', 'Brand Name', pl.col('parent_material_code').cast(pl.String), 'parent_desc', 'Town',
            pl.col('Material Code').cast(pl.String), 'material_desc', 'Batch code', 'rsl_days',
            'exposure_kl', 'exposure_bdt', 'lnd_fc_kl', 'lnd_fc_bdt', 'cs',
            'lm_action_plan', 'lm_mitigation_status', 'has_plan',
            *(['rotation_req_kl', 'rotation_req_bdt'] if page.rotation else []),
        ).rows(),
        'cases_missing': int(rows['cs'].null_count()),
        'categories': [{'c': c, 'status': st} for c, st in PLAN_CATEGORIES],
        'lots': lots(rows, regions),
        'outcome_method': dict(OUTCOME_METHOD),
        'trend': [{'m': r['cm_date'].strftime('%b'), 'date': r['cm_date'].isoformat(), 'batches': r['batches'],
                   **outcome_values(r)} for r in trend.iter_rows(named=True)],
        'outcomes': {'window': [d.strftime('%b') for d in window],
                     'rows': [{'c': r['category'], 'n': r['batches'], **outcome_values(r)}
                              for r in outcomes.iter_rows(named=True)]},
    }

"""Assemble the already-aggregated brand-status rows into UI JSON."""
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path

import polars as pl

from server.meta import POLICY_VERSION
from src.brand_status import METRICS, ORDER, aggregate, normalise
from src.classification import annotate, coverage, suggest_status
from src.io import date as parse_date
from src.movement import read_raw_reports
from src.stock_categories import CATEGORIES


def finalize_snapshot(current: pl.DataFrame, history_dir: Path) -> pl.DataFrame:
    """Finalize a new run's current snapshot once, after final inference.

    Call only while the run is unpublished. Earlier saved months are untouched.
    Exact identities must match; every final report fact wins. Unaccepted
    calculated defaults (`planning_source` in `{"calculated", "blank"}`) are
    recomputed from the finalized facts, while accepted/manual planning columns
    and `lm_*` references stay preserved.
    """
    target = history_dir / 'snapshot.parquet'
    saved = pl.read_parquet(target)
    if (current['batch_index'].n_unique() != current.height
            or saved['batch_index'].n_unique() != saved.height
            or set(current['batch_index']) != set(saved['batch_index'])):
        raise ValueError('Final snapshot batch identities differ from final report')
    current = current.with_columns(parse_date('report_date'))
    if 'Expiry Date' in current.columns:
        current = current.with_columns(parse_date('Expiry Date'))
    dates = saved.select(parse_date('report_date'))['report_date'].unique().to_list()
    if len(dates) != 1 or current['report_date'].unique().to_list() != dates:
        raise ValueError('Final snapshot date differs from final report')
    manual = [c for c in saved.columns if c not in current.columns
              or c in {'mitigation_status', 'action_plan', 'mitigation_status_category', 'action_plan_remarks', 'original_status'}
              or c.startswith(('planning_', 'lm_', 'note_proposed_'))]
    facts = current.drop([c for c in manual if c in current.columns])
    joined = facts.join(saved.select('batch_index', *manual), on='batch_index', validate='1:1')
    if 'planning_source' in joined.columns:
        recalc = pl.col('planning_source').cast(pl.String).is_in(['calculated', 'blank']).fill_null(False)
        suggested = suggest_status(joined)
        joined = joined.with_columns(
            pl.when(recalc).then(suggested).otherwise(pl.col('mitigation_status')).alias('mitigation_status'),
            pl.when(recalc).then(suggested).otherwise(
                pl.col('original_status') if 'original_status' in joined.columns else pl.col('mitigation_status')
            ).alias('original_status'),
            pl.when(recalc & suggested.is_not_null()).then(pl.lit('calculated'))
            .when(recalc).then(pl.lit('blank'))
            .otherwise(pl.col('planning_source')).alias('planning_source'),
        )
    finalized = annotate(joined)
    # Stage both files fully before replacing. Readers prefer Parquet, which is
    # replaced last, so an earlier failure leaves the read snapshot unchanged.
    staged_excel = history_dir / 'snapshot.xlsx.finalizing'
    staged_parquet = history_dir / 'snapshot.parquet.finalizing'
    try:
        from server.runs import write_snapshot_excel

        write_snapshot_excel(finalized, staged_excel)
        finalized.write_parquet(staged_parquet)
        staged_excel.replace(history_dir / 'snapshot.xlsx')
        staged_parquet.replace(target)
    finally:
        staged_excel.unlink(missing_ok=True)
        staged_parquet.unlink(missing_ok=True)
    return finalized


def payload(rows: pl.DataFrame, months: list) -> dict:
    present = set(rows['rsl'].unique().to_list())
    groups = [g for g in ORDER if g in present] + sorted(present - set(ORDER))
    mi, gi = {m: i for i, m in enumerate(months)}, {g: i for i, g in enumerate(groups)}

    def node(name, key, **extra):
        return {'name': name, 'id': key, 'm': [None] * len(months), 'kids': [], **extra}

    def add(n, r):
        i = mi[r['month']]
        if n['m'][i] is None:
            n['m'][i] = [[0.0, 0.0, 0.0] for _ in groups]
        cell = n['m'][i][gi[r['rsl']]]
        for j, metric in enumerate(METRICS):
            cell[j] += r[metric]

    total = node('All towns', 'total')
    towns, brands, parents = {}, {}, {}
    for r in rows.iter_rows(named=True):
        if r['month'] not in mi:
            continue
        t, b, p = r['town'], r['brand'], r['parent']
        if t not in towns:
            towns[t] = node(t, f't{len(towns)}', level=0)
            total['kids'].append(towns[t])
        if (t, b) not in brands:
            brands[t, b] = node(b, f'b{len(brands)}', level=1, town=t)
            towns[t]['kids'].append(brands[t, b])
        if (t, b, p) not in parents:
            parents[t, b, p] = node(r['description'], f'p{len(parents)}', level=2, town=t, brand=b, code=p)
            brands[t, b]['kids'].append(parents[t, b, p])
        for n in [total, towns[t], brands[t, b], parents[t, b, p]]:
            add(n, r)
    return {'labels': [m.strftime('%b %Y') for m in months], 'groups': groups, 'total': total}


def build_payload(history_dir: Path, months: list, current: pl.DataFrame | None = None) -> dict:
    """Status payload from accepted saved snapshots; ``current`` is ignored."""
    frames = read_raw_reports(history_dir)
    if not frames:
        raise FileNotFoundError(f'No saved reports in {history_dir}')
    return with_categories({'labels': [m.strftime('%b %Y') for m in months]}, frames, current=current)


def _category_frames(history: Sequence[pl.DataFrame], current: pl.DataFrame | None) -> list[pl.DataFrame]:
    # The accepted snapshot is the canonical measure and label basis, including
    # legacy runs whose inferred report was refreshed after snapshot creation.
    # New runs finalize their snapshot explicitly before calling this reader.
    return list(history)


def with_categories(status: dict, history: Sequence[pl.DataFrame], *, current: pl.DataFrame | None = None) -> dict:
    """Rebuild all totals and category facts on immutable accepted snapshot amounts.

    ``current`` remains accepted for legacy callers, but never overrides saved
    measures. Units are independent: rounded KL cannot erase positive BDT.
    """
    frames = _category_frames(history, current)
    months = {datetime.strptime(label, '%b %Y').date(): i for i, label in enumerate(status['labels'])}
    month_dates = list(months)
    facts = {unit: pl.concat([normalise(f, unit) for f in frames], how='vertical_relaxed') for unit in ('bdt', 'kl')}
    totals = payload(aggregate(facts['bdt']), month_dates)
    volume = payload(aggregate(facts['kl']), month_dates)
    if totals['groups'] != volume['groups']:
        raise ValueError('Value and volume RSL groups differ')
    # Facet cells index the rebuilt groups, never a legacy payload's group list.
    groups = {group: i for i, group in enumerate(totals['groups'])}
    facets = {}
    for unit in ('bdt', 'kl'):
        rows = aggregate(facts[unit], materials=True)
        for row in rows.iter_rows(named=True):
            i, g = months.get(row['month']), groups.get(row['rsl'])
            if i is None or g is None:
                continue
            key = (row['town'], row['brand'], row['parent'], row['category'], row['material'])
            facet = facets.setdefault(key, {
                'town': row['town'], 'brand': row['brand'], 'parent': row['parent'],
                'pdesc': row['description'], 'category': row['category'], 'material': row['material'],
                'm': [None] * len(months), 'm_kl': [None] * len(months),
                'coverage': [None] * len(months),
            })
            field = 'm' if unit == 'bdt' else 'm_kl'
            if facet[field][i] is None:
                facet[field][i] = [[0.0, 0.0, 0.0] for _ in groups]
            facet[field][i][g] = [row[metric] for metric in METRICS]
            if facet['coverage'][i] is None:
                facet['coverage'][i] = {'rows': 0, 'conflict_rows': 0, 'unclassified_rows': 0,
                                        'unknown_status_rows': 0, 'incomplete_input_rows': 0, 'units': {}}
            diagnostics = facet['coverage'][i]
            if unit == 'bdt':
                for name in ('rows', 'conflict_rows', 'unclassified_rows', 'unknown_status_rows', 'incomplete_input_rows'):
                    diagnostics[name] += row[name]
            counts = diagnostics['units'].setdefault(unit, dict.fromkeys(
                ('known_rows', 'missing_rows', 'known_total', 'conflict_known_total',
                 'unclassified_known_total', 'unclassified_known_rows', 'unclassified_missing_rows'), 0))
            counts['known_rows'] += row['rows'] - row['missing_rows']
            counts['missing_rows'] += row['missing_rows']
            counts['known_total'] += row['exposure']
            counts['conflict_known_total'] += row['conflict_known_total']
            counts['unclassified_known_total'] += row['unclassified_known_total']
            counts['unclassified_known_rows'] += row['unclassified_known_rows']
            counts['unclassified_missing_rows'] += row['unclassified_missing_rows']
    # Evaluate monthly coverage against each snapshot's original schema so an
    # older frame lacking rsl_days does not inherit null rsl_days from later months.
    parsed = [f.with_columns(parse_date('report_date').alias('_report_date')) for f in frames]
    diagnostics = []
    for month in month_dates:
        slices = [f.filter(pl.col('_report_date').dt.truncate('1mo') == month) for f in parsed]
        slices = [s for s in slices if not s.is_empty()]
        if not slices:
            diagnostics.append(coverage(pl.DataFrame()))
            continue
        dates = [d for s in slices if isinstance((d := s['_report_date'].max()), date)]
        if not dates:
            diagnostics.append(coverage(pl.DataFrame()))
            continue
        latest_day = max(dates)
        latest = [s.filter(pl.col('_report_date') == latest_day).drop('_report_date') for s in slices]
        latest = [s for s in latest if not s.is_empty()]
        selected = latest[0] if len(latest) == 1 else pl.concat(latest, how='diagonal_relaxed')
        diagnostics.append(coverage(selected))
    return {**status, **totals, 'total_kl': volume['total'], 'categories': CATEGORIES,
            'facets': list(facets.values()), 'coverage': diagnostics, 'reporting_schema': 2,
            'classification_policy': POLICY_VERSION,
            'basis': 'Accepted saved snapshot; known BDT and KL summed independently'}

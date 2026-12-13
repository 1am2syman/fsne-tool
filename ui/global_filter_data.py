"""Project an app-wide viewing scope from frozen, exact-material facts."""
from __future__ import annotations

import copy
import json
from collections import defaultdict

import polars as pl

from server.global_filters import frame_scope, matches


def _movement(rows: list[dict], months: int, groups: int) -> dict:
    def empty():
        return [None] * months

    def add(target, source):
        for i, month in enumerate(source):
            if month is None:
                continue
            if target[i] is None:
                target[i] = [None] * groups
            for g, cell in enumerate(month):
                if cell is None:
                    continue
                if target[i][g] is None:
                    target[i][g] = {**dict.fromkeys(('lm', 'o', 'n', 'r', 'rem')),
                                    'kl': dict.fromkeys(('lm', 'o', 'n', 'r'))}
                dest = target[i][g]
                for field in ('lm', 'o', 'n', 'r'):
                    for a, b in ((dest, cell), (dest['kl'], cell['kl'])):
                        if b[field] is not None:
                            a[field] = (a[field] or 0) + b[field]
                remarks = dict.fromkeys(', '.join(filter(None, [dest['rem'], cell['rem']])).split(', '))
                dest['rem'] = ', '.join(filter(None, remarks)) or None

    total, brands = empty(), {}
    for row in rows:
        brand = brands.setdefault(row['brand'], {'b': row['brand'], 'm': empty(), 'p': {}})
        parent = brand['p'].setdefault(row['parent'], {'c': row['parent'], 'd': row['pdesc'], 'm': empty()})
        for target in (total, brand['m'], parent['m']):
            add(target, row['m'])
    return {'total': total, 'brands': [{**b, 'p': list(b['p'].values())} for b in brands.values()]}


def _status(rows: list[dict], calendar: list, groups: int, field: str) -> dict:
    months = len(calendar)
    def node(name, path, **extra):
        return {'name': name, 'id': json.dumps(path), 'm': [None] * months, 'kids': [], **extra}

    def add(n, source):
        for i, month in enumerate(source):
            if month is None:
                continue
            if n['m'][i] is None:
                n['m'][i] = [[0., 0., 0.] for _ in range(groups)]
            for g, cell in enumerate(month):
                for j, value in enumerate(cell):
                    n['m'][i][g][j] += value

    root = node('All towns', ['total'])
    root['id'] = 'total'
    # No matches in a saved snapshot means zero stock, while an absent snapshot remains a gap.
    root['m'] = [[[0., 0., 0.] for _ in range(groups)] if month is not None else None for month in calendar]
    nodes = {}
    for row in rows:
        path = ()
        parent = root
        add(root, row[field])
        for level, key in enumerate(('town', 'brand', 'parent')):
            path = (*path, row[key])
            if path not in nodes:
                extra = {'level': level}
                if level >= 1:
                    extra['town'] = row['town']
                if level == 2:
                    extra.update(brand=row['brand'], code=row['parent'])
                nodes[path] = node(row['pdesc'] if level == 2 else row[key], path, **extra)
                parent['kids'].append(nodes[path])
            parent = nodes[path]
            add(parent, row[field])
    return root


def _coverage(rows: list[dict], calendar: list) -> list:
    """Sum disjoint facet diagnostics over the selected population and calendar."""
    result = []
    for i, month in enumerate(calendar):
        if month is None:
            result.append(None)
            continue
        total = {'rows': 0, 'conflict_rows': 0, 'unclassified_rows': 0,
                 'units': {unit: dict.fromkeys(('known_rows', 'missing_rows', 'known_total',
                                                'conflict_known_total', 'unclassified_known_total',
                                                'unclassified_known_rows', 'unclassified_missing_rows'), 0)
                           for unit in ('bdt', 'kl')}}
        for row in rows:
            values = row.get('coverage', [])
            item = values[i] if i < len(values) else None
            if item is None:
                continue
            for name, value in item.items():
                if name != 'units':
                    total[name] = total.get(name, 0) + value
            for unit, fields in item.get('units', {}).items():
                for name, value in fields.items():
                    total['units'][unit][name] = total['units'][unit].get(name, 0) + value
        result.append(total)
    return result


def _add_outcome(target: dict, source: dict) -> None:
    """Add known observations recursively; unavailable amounts stay unavailable."""
    for name, value in source.items():
        if isinstance(value, dict):
            _add_outcome(target.setdefault(name, {}), value)
        elif value is None:
            target.setdefault(name, None)
        else:
            target[name] = (target.get(name) or 0) + value


def _empty_outcome(source: dict) -> dict:
    return {name: _empty_outcome(value) if isinstance(value, dict) else 0
            for name, value in source.items()}


def _cohorts(rows: list[dict], keys: tuple[str, ...], count: str) -> list[dict]:
    grouped = {}
    batch_keys = defaultdict(set)
    for row in rows:
        key = tuple(row[k] for k in keys)
        dest = grouped.setdefault(key, {**{k: row[k] for k in keys}, count: 0})
        if 'batch_keys' in row:
            batch_keys[key].update((row['date'], batch) for batch in row['batch_keys'])
        else:
            dest[count] += row[count]
        for field in ('lm', 'cm', 'coverage'):
            if field in row:
                _add_outcome(dest.setdefault(field, {}), row[field])
        if 'planned' in row:
            planned = dest.setdefault('planned', {'rows': 0})
            if row['planned']['rows']:
                _add_outcome(planned, row['planned'])
    for key, dest in grouped.items():
        dest[count] += len(batch_keys[key])
        if 'planned' in dest and not dest['planned']['rows']:
            dest['planned'] = {'rows': 0, **{side: {'bdt': 0., 'kl': 0.}
                                          for side in ('lm', 'cm', 'increase')}}
    return list(grouped.values())


def project(payload: dict, rules: dict, current: pl.DataFrame) -> dict:
    """Scope every projection, retaining calendar slots, saved measures and prices.

    Operational workbooks and settlement always retain their complete population.
    This function only constructs a view and never mutates its inputs.
    """
    if not rules:
        return payload
    data = copy.deepcopy(payload)
    scoped = frame_scope(current, rules)
    data['BATCH'] = scoped.sort('total_closing_stock_bdt', descending=True, nulls_last=True).head(400).to_dicts()
    data['MEASURES'] = {name: scoped[name].sum() or 0 for name in data.get('MEASURES', {}) if name in scoped.columns}
    series = data['SERIES']
    series['facets'] = [r for r in series['facets'] if matches(r, rules)]
    series.update(_movement(series['facets'], len(series['labels']), len(series['groups'])))
    for measure in series.get('measures', {}).values():
        measure['facets'] = [r for r in measure['facets'] if matches(r, rules)]
    if 'balance_data' in series:
        endpoints = series['balance_data']
        allowed = {i for i, d in enumerate(endpoints['dimensions']) if matches(d, rules)}
        for snapshot in endpoints['snapshots']:
            # Preserve physical presence to distinguish vanished keys from scope exits.
            snapshot['rows'] = [r for r in snapshot['rows'] if r[1] in allowed]
    status = data['STATUS']
    status['facets'] = [r for r in status['facets'] if matches(r, rules)]
    for key, field in (('total', 'm'), ('total_kl', 'm_kl')):
        status[key] = _status(status['facets'], payload['STATUS'][key]['m'], len(status['groups']), field)
    if status.get('reporting_schema') == 2:
        status['coverage'] = _coverage(status['facets'], payload['STATUS']['total']['m'])

    # DOH keeps the original distinct town-parent demand; only its stock cohort narrows.
    stock = defaultdict(lambda: defaultdict(float))
    for row in status['facets']:
        latest = row['m_kl'][-1]
        if latest is not None:
            for group, cell in zip(status['groups'], latest, strict=True):
                stock[row['town'], row['brand'], str(row['parent'])][group] += cell[0]
    doh = series.get('doh', {})
    doh['pairs'] = [{**p, 'stock': dict(stock[p['t'], p['b'], str(p['p'])])}
                    for p in doh.get('pairs', []) if (p['t'], p['b'], str(p['p'])) in stock]
    pairs = {(p['t'], str(p['p'])) for p in doh['pairs']}
    if 'audit' in doh:
        doh['audit']['traces'] = [t for t in doh['audit']['traces'] if (t['t'], str(t['p'])) in pairs]

    for page in data.get('ACTIONPLANS', {}).values():
        cols = page['cols']
        page['rows'] = [r for r in page['rows'] if matches(dict(zip(cols, r, strict=True)), rules)]
        if 'cs' in cols:
            page['cases_missing'] = sum(r[cols.index('cs')] is None for r in page['rows'])
        if page.get('outcomes_unavailable'):
            continue
        for field in ('filter_trend', 'filter_outcomes'):
            page[field] = [r for r in page.get(field, []) if matches(r, rules)]
        # Retain the original dates/window even if the selected scope has no cohort.
        trend = {r['date']: r for r in _cohorts(page['filter_trend'], ('date', 'm'), 'batches')}
        page['trend'] = [trend.get(r['date'], {
            **r, 'batches': 0,
            **{field: _empty_outcome(r[field]) for field in ('lm', 'cm', 'planned', 'coverage') if field in r},
        }) for r in page['trend']]
        # The outcome window is the latest three actual cohort months, not the selected subset's months.
        all_dates = sorted({r['date'] for r in payload['ACTIONPLANS'][page['page']['key']]['filter_outcomes']})[-3:]
        selected = [r for r in page['filter_outcomes'] if r['date'] in all_dates]
        page['outcomes']['rows'] = _cohorts(selected, ('c',), 'n')

    na = data.get('NOTACTIONABLES', {})
    for month in na.get('months', []):
        month['rows'] = [r for r in month['rows'] if matches(dict(zip(na['cols'], r, strict=True)), rules)]
    sales = data.get('SALESPUSH', {})
    sales['rows'] = [r for r in sales.get('rows', []) if matches({**dict(zip(sales['cols'], r, strict=True)),
                                                               'material': r[sales['cols'].index('code')]}, rules)]
    transfer = data.get('TRANSFER', {})
    sources = []
    for values in transfer.get('src', []):
        row = dict(zip(transfer['scols'], values, strict=True))
        if not matches({**row, 'material': row['code']}, rules):
            continue
        if 'town' in rules:
            row['sug'] = [d for d in row['sug'] if matches({'town': d[0]}, {'town': rules['town']})]
            # Benefits are additive frozen steps; do not reallocate shared demand.
            row['after'] = max(0., row['before'] - sum(d[10] for d in row['sug'])) if row['before'] is not None else None
            row['checked'] = len(row['sug'])
            row['rej'] = {}
        sources.append([row[c] for c in transfer['scols']])
    transfer['src'] = sources
    return data

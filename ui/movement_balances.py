"""Continuous saved balances, matched after filtering each endpoint's own dimensions.

Gross movements depend on the selected boundary and are recomputed at each node.
"""
from __future__ import annotations

import json
from collections.abc import Callable

import polars as pl

from src.movement import BRAND, KEY, PARENT, RSL, batch_key, monthly

VERSION = 1
MEASURES = {'stock': 2, 'exposure': 4, 'lnd': 6}
COLUMNS = ('total_closing_stock_bdt', 'total_closing_stock_kl',
           'exposure_bdt', 'exposure_kl', 'lnd_fc_bdt', 'lnd_fc_kl')
PARTS = ('decrease', 'scope_out', 'absent', 'increase', 'scope_in', 'new')
DIMENSIONS = ('brand', 'parent', 'pdesc', 'town', 'mitigation', 'material', 'rsl')


def endpoint_payload(history: pl.DataFrame, months: int, descriptions: dict) -> dict:
    """Rows hold key, dimension, six saved amounts, per-measure remarks and missing counts.

    Preserve different dimension rows for one physical key. Retain source-row
    missingness and remark eligibility before aggregating duplicate rows.
    """
    h = monthly(history)
    dates = h['report_date'].drop_nulls().unique().sort().to_list()[-(months + 1):]
    h = h.filter(pl.col('report_date').is_in(dates)).with_columns(batch_key())
    columns = [BRAND, PARENT, 'town', 'category', 'material_code', RSL]
    grouped = h.group_by('report_date', KEY, *columns).agg(
        *[pl.when(pl.col(c).is_finite().any()).then(
            pl.when(pl.col(c).is_finite()).then(pl.col(c).clip(lower_bound=0)).sum()).alias(c)
          for c in COLUMNS],
        *[(~pl.col(c).is_finite().fill_null(False)).sum().alias('_missing_' + c) for c in COLUMNS],
        *[pl.col('remarks').filter(
            (pl.col(COLUMNS[i]).is_finite() & (pl.col(COLUMNS[i]) > 0))
            | (pl.col(COLUMNS[i + 1]).is_finite() & (pl.col(COLUMNS[i + 1]) > 0))
        ).drop_nulls().unique(maintain_order=True).str.join(', ').alias('_remark_' + str(i))
          for i in (0, 2, 4)],
    ).sort('report_date', KEY, *columns)
    keys, key_slots, dimensions, slots = [], {}, [], {}
    snapshots = {d: {'date': d.isoformat(), 'present': [], 'rows': []} for d in dates}
    for row in grouped.iter_rows(named=True):
        physical = row[KEY]
        if physical not in key_slots:
            key_slots[physical] = len(keys)
            keys.append(physical)
        ki = key_slots[physical]
        dim = (row[BRAND] or '', row[PARENT] or '', descriptions.get(row[PARENT], row[PARENT]) or '',
               row['town'] or '', row['category'] or 'Unclassified', row['material_code'] or '',
               row[RSL] if row[RSL] is not None else 'Unknown')
        if dim not in slots:
            slots[dim] = len(dimensions)
            dimensions.append(dict(zip(DIMENSIONS, dim, strict=True)))
        snapshots[row['report_date']]['rows'].append([
            ki, slots[dim], *[row[c] for c in COLUMNS],
            [row['_remark_' + str(i)] or None for i in (0, 2, 4)],
            [row['_missing_' + c] for c in COLUMNS],
        ])
    for snapshot in snapshots.values():
        snapshot['present'] = sorted({r[0] for r in snapshot['rows']})
    return {'version': VERSION, 'keys': keys, 'dimensions': dimensions, 'snapshots': list(snapshots.values())}


def _missing(record: list, offset: int) -> int:
    return record[9][offset - 2] if len(record) > 9 else (1 if record[offset] is None else 0)


def snapshot_missing_counts(data: dict, measure: str) -> dict[str, int]:
    """Count globally selected source missing values once per saved snapshot."""
    offset = MEASURES[measure]
    return {unit: sum(_missing(row, offset + i) for snapshot in data['snapshots'] for row in snapshot['rows'])
            for i, unit in enumerate(('bdt', 'kl'))}


def _remark(record: list, offset: int) -> str | None:
    remarks = record[8]
    return remarks[(offset - 2) // 2] if isinstance(remarks, list) else remarks


def balance_tree(data: dict, measure: str, selections: dict | None = None,
                 groups: list[str] | None = None, order: str = 'bpt',
                 predicate: Callable[[dict], bool] | None = None) -> dict:
    """One combined cell per comparison; no additive RSL or child gross subtotals.

    Build the topology and dimension routes once. Keep zero endpoint membership
    for matching while displaying only scopes with positive or unknown coverage.
    """
    axes = {'bpt': ('brand', 'parent', 'town'), 'btp': ('brand', 'town', 'parent')}[order]
    offset = MEASURES[measure]
    snapshots = data['snapshots']
    count, available = max(1, len(snapshots) - 1), len(snapshots) > 1
    selections = selections or {}

    def selected(dim):
        return ((groups is None or dim['rsl'] in groups)
                and all(chosen is None or dim.get(k, '') in chosen for k, chosen in selections.items())
                and (predicate is None or predicate(dim)))

    def node(path):
        values = dict(path)
        dimension, name = path[-1] if path else ('total', 'All stock')
        return {'id': 'total' if not path else json.dumps(path, separators=(',', ':')),
                'name': name, 'dimension': dimension, 'path': [list(p) for p in path],
                'level': len(path) - 1, 'parentCode': values.get('parent'), 'pdesc': values.get('parent'),
                'm': [None] * count, 'kids': [], '_children': {}, '_amounts': {}, '_missing': [0, 0, 0, 0]}

    root = node(())
    active = {r[1] for s in snapshots for r in s['rows']
              if any((r[offset + u] or 0) > 0 or _missing(r, offset + u) for u in (0, 1))}
    dims = [(i, dim) for i, dim in enumerate(data['dimensions']) if selected(dim)]
    for i, dim in dims:
        if i not in active:
            continue
        parent, path = root, ()
        for axis in axes:
            path = (*path, (axis, dim[axis]))
            child = parent['_children'].get(dim[axis])
            if child is None:
                child = node(path)
                parent['_children'][dim[axis]] = child
                parent['kids'].append(child)
            if 'parent' in dict(path):
                child['pdesc'] = dim['pdesc']
                if axis == 'parent':
                    child['name'] = dim['pdesc']
            parent = child
    routes = {}
    for i, dim in dims:
        route, parent = [root], root
        for axis in axes:
            child = parent['_children'].get(dim[axis])
            if child is None:
                break
            route.append(child)
            parent = child
        routes[i] = route

    def empty():
        return {'lm': 0. if available else None, 'o': 0., 'n': 0., 'r': 0. if available else None,
                'parts': dict.fromkeys(PARTS, 0. if available else None),
                'missing': {'opening': 0, 'closing': 0}}

    for mi in range(count):
        previous = snapshots[mi] if available else None
        current = snapshots[mi + 1] if available else snapshots[0] if snapshots else None
        if current is None:
            continue
        present = [set(previous['present']) if previous else set(), set(current['present'])]
        touched = {id(root): root}
        for side, snapshot in enumerate((previous, current)):
            if snapshot is None:
                continue
            for record in snapshot['rows']:
                route = routes.get(record[1])
                if route is None:
                    continue
                remark = _remark(record, offset) if side and any((record[offset + u] or 0) > 0 for u in (0, 1)) else None
                for n in route:
                    touched[id(n)] = n
                    amounts = n['_amounts'].get(record[0])
                    if amounts is None:
                        amounts = [[0., 0., False, None], [0., 0., False, None]]
                        n['_amounts'][record[0]] = amounts
                    amounts[side][2] = True
                    for unit in (0, 1):
                        amounts[side][unit] += record[offset + unit] or 0
                        n['_missing'][side * 2 + unit] += _missing(record, offset + unit)
                    if remark:
                        if amounts[side][3] is None:
                            amounts[side][3] = set()
                        amounts[side][3].update(remark.split(', '))
        for n in touched.values():
            cell = {**empty(), 'kl': empty(), 'rem': None}
            remarks = set()
            for key, (a, b) in n['_amounts'].items():
                remarks.update(b[3] or ())
                for unit, values in enumerate((cell, cell['kl'])):
                    opening, closing = a[unit], b[unit]
                    carried = min(opening, closing)
                    reduction, increase = opening - carried, closing - carried
                    if available:
                        values['lm'] += opening
                        values['r'] += reduction
                        out = 'decrease' if b[2] else 'scope_out' if key in present[1] else 'absent'
                        inc = 'increase' if a[2] else 'scope_in' if key in present[0] else 'new'
                        values['parts'][out] += reduction
                        values['parts'][inc] += increase
                    values['o'] += carried
                    values['n'] += increase
            for unit, values in enumerate((cell, cell['kl'])):
                values['missing'] = {'opening': n['_missing'][unit], 'closing': n['_missing'][2 + unit]}
            cell['rem'] = ', '.join(sorted(remarks, key=str.casefold)) or None
            n['m'][mi] = [cell]
            n['_amounts'].clear()
            n['_missing'] = [0, 0, 0, 0]

    def finish(n):
        for key in ('_children', '_amounts', '_missing'):
            n.pop(key)
        n['m'] = [value if value is not None else [{**empty(), 'kl': empty(), 'rem': None}] for value in n['m']]
        for child in n['kids']:
            finish(child)
    finish(root)
    return root

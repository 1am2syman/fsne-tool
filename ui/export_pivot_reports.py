"""Project saved dashboard reports onto compact standalone Excel PivotTable caches."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from itertools import groupby
from typing import Any

from ui.export_pivot import PivotSource, PivotValue, PivotWorkbook
from ui.movement_balances import PARTS, balance_tree

MOVE_MEASURES = {'exposure': 'Exposure', 'lnd': 'LND FC', 'stock': 'Total stock'}
_UNITS = ('BDT', 'KL')
_MOVE_DIMENSIONS = ('Measure', 'Unit', 'Brand', 'Parent', 'Cohort')
_STATUS_DIMENSIONS = ('Measure', 'Unit', 'Brand', 'Town', 'Parent')
_NA_DIMENSIONS = ('Month', 'Unit', 'RSL', 'Action-plan remarks', 'Brand', 'Parent', 'Town', 'Batch')
_DEFAULT_COHORT = 'Dashboard default'
_PERCENT = '0.0%;-0.0%;0.0%'
_INTEGER = '#,##0'


def _label(value) -> str:
    return str(value) if value not in (None, '') else '(Blanks)'


def _parent(code, description) -> str:
    return f'{description} ({code})' if code and description and code != description else _label(code or description)


def _is_actionable(mitigation: str | None) -> bool:
    text = (mitigation or '').strip().lower()
    return text == 'actionable' or text.startswith('actionable -')


def _round_amount(value: float | None, unit: str) -> float | None:
    if value is None:
        return None
    rounded = round(value, 2 if unit == 'BDT' else 4)
    return 0.0 if rounded == 0 else rounded


def _round_sparse(value: float | None, unit: str) -> float | None:
    if not value:
        return None
    rounded = round(value, 2 if unit == 'BDT' else 4)
    return None if rounded == 0 else rounded


def _legacy_movement_leaves(series: dict) -> Iterator[dict]:
    facets = series.get('facets') or ()
    if facets:
        yield from facets
        return
    for brand in series.get('brands') or ():
        for parent in brand.get('p') or ({'m': brand.get('m')},):
            yield {'brand': brand.get('b'), 'parent': parent.get('c'), 'pdesc': parent.get('d'), 'm': parent.get('m')}


def _accumulate_packed_movement(proj: dict, groups: Sequence[str], n_periods: int, measure: str) -> dict:
    """Aggregate packed _v: 2 movement facets directly into (unit, brand, parent, cohort) slots."""
    d = proj['fdict']
    b_arr, p_arr, d_arr, g_arr = d['B'], d['P'], d['D'], d['G']
    frows, fcells = proj['frows'], proj['fcells']
    n_groups = len(groups)
    not_gt10m = [g.replace(' ', '') != '>10M' for g in groups]
    is_all = measure in ('all', 'stock')
    act_arr = [_is_actionable(s) for s in g_arr]
    brand_labels = [_label(s) for s in b_arr]

    parent_labels: dict[tuple[str, str | None], str] = {}
    accumulated: dict[tuple[str, str, str, str], list[list[float | None] | None]] = {}
    pos = 0
    n_facets = len(frows) // 6
    for idx in range(n_facets):
        base = idx * 6
        bi, pi, di, gi = frows[base], frows[base + 1], frows[base + 2], frows[base + 4]
        brand = brand_labels[bi] if bi >= 0 else '(Blanks)'
        code = None if pi < 0 else p_arr[pi]
        pdesc = None if di < 0 else d_arr[di]
        pkey = (brand, code)
        parent = parent_labels.get(pkey)
        if parent is None:
            parent = _parent(code, pdesc)
            parent_labels[pkey] = parent
        actionable = act_arr[gi] if gi >= 0 else False

        m_cnt = fcells[pos]
        pos += 1
        for _ in range(m_cnt):
            mi = fcells[pos]
            g_mask = fcells[pos + 1]
            pos += 2
            for g in range(n_groups):
                if not (g_mask & (1 << g)):
                    continue
                fl = fcells[pos]
                pos += 1
                lm = fcells[pos] if (fl & 1) else None
                if fl & 1:
                    pos += 1
                o = fcells[pos] if (fl & 2) else None
                if fl & 2:
                    pos += 1
                n = fcells[pos] if (fl & 4) else None
                if fl & 4:
                    pos += 1
                rc = (fl >> 3) & 3
                if rc == 0:
                    r = None
                elif rc == 1:
                    r = lm
                elif rc == 2:
                    if lm is None or o is None:
                        raise ValueError('Packed movement reduction lacks opening or carried amount')
                    r = lm - o
                else:
                    r = fcells[pos]
                    pos += 1
                klm = ko = kn = kr = None
                if fl & 32:
                    if fl & 64:
                        klm = fcells[pos]
                        pos += 1
                    if fl & 128:
                        ko = fcells[pos]
                        pos += 1
                    if fl & 256:
                        kn = fcells[pos]
                        pos += 1
                    krc = (fl >> 9) & 3
                    if krc == 0:
                        kr = None
                    elif krc == 1:
                        kr = klm
                    elif krc == 2:
                        if klm is None or ko is None:
                            raise ValueError('Packed volume reduction lacks opening or carried amount')
                        kr = klm - ko
                    else:
                        kr = fcells[pos]
                        pos += 1
                if fl & 2048:
                    pos += 1
                if mi >= n_periods:
                    continue
                cohort = _DEFAULT_COHORT if (is_all or (actionable and not_gt10m[g])) else 'Other saved stock'
                for unit, ulm, uo, un, ur in (('BDT', lm, o, n, r), ('KL', klm, ko, kn, kr)):
                    if ulm is None and uo is None and un is None and ur is None:
                        continue
                    key = (unit, brand, parent, cohort)
                    periods = accumulated.get(key)
                    if periods is None:
                        new_periods: list[list[float | None] | None] = [None] * n_periods
                        accumulated[key] = new_periods
                        periods = new_periods
                    slot = periods[mi]
                    if slot is None:
                        periods[mi] = [ulm, uo, un, ur]
                    else:
                        if ulm is not None:
                            slot[0] = (slot[0] or 0.0) + ulm
                        if uo is not None:
                            slot[1] = (slot[1] or 0.0) + uo
                        if un is not None:
                            slot[2] = (slot[2] or 0.0) + un
                        if ur is not None:
                            slot[3] = (slot[3] or 0.0) + ur
    return accumulated


def _accumulate_canonical_movement(facets, groups: Sequence[str], n_periods: int, measure: str) -> dict:
    """Aggregate canonical movement facets into (unit, brand, parent, cohort) slots."""
    accumulated: dict[tuple[str, str, str, str], list[list[float | None] | None]] = {}
    parent_labels: dict[tuple[str, Any], str] = {}
    is_all = measure in ('all', 'stock')
    not_gt10m = [g.replace(' ', '') != '>10M' for g in groups]
    for facet in facets:
        brand = _label(facet.get('brand'))
        code = facet.get('parent')
        parent = parent_labels.setdefault((brand, code), _parent(code, facet.get('pdesc')))
        actionable = _is_actionable(facet.get('mitigation'))
        for mi, month in enumerate((facet.get('m') or ())[:n_periods]):
            for gi, cell in enumerate(month or ()):
                if cell is None or gi >= len(not_gt10m):
                    continue
                cohort = _DEFAULT_COHORT if (is_all or (actionable and not_gt10m[gi])) else 'Other saved stock'
                kl = cell.get('kl') or {}
                for unit, amounts in (('BDT', cell), ('KL', kl)):
                    ulm, uo, un, ur = amounts.get('lm'), amounts.get('o'), amounts.get('n'), amounts.get('r')
                    if ulm is None and uo is None and un is None and ur is None:
                        continue
                    key = (unit, brand, parent, cohort)
                    periods = accumulated.get(key)
                    if periods is None:
                        new_periods: list[list[float | None] | None] = [None] * n_periods
                        accumulated[key] = new_periods
                        periods = new_periods
                    slot = periods[mi]
                    if slot is None:
                        periods[mi] = [ulm, uo, un, ur]
                    else:
                        if ulm is not None:
                            slot[0] = (slot[0] or 0.0) + ulm
                        if uo is not None:
                            slot[1] = (slot[1] or 0.0) + uo
                        if un is not None:
                            slot[2] = (slot[2] or 0.0) + un
                        if ur is not None:
                            slot[3] = (slot[3] or 0.0) + ur
    return accumulated


def _movement_columns(labels: Sequence[str], start: str) -> list[PivotValue]:
    values = []
    for i, label in enumerate(labels[:-1]):
        values.append(PivotValue(f'{label} net change %', f'Change {i + 1}', _PERCENT, divisor=f'Opening {i + 1}'))
    previous = labels[-2] if len(labels) > 1 else start
    latest = labels[-1]
    last = len(labels)
    values.extend([
        PivotValue(f'{previous} opening', f'Opening {last}'),
        PivotValue('Net reduction', 'Reduced amount'),
        PivotValue('Carried over', 'Carried amount'),
        PivotValue('Increase', 'Increased amount'),
        PivotValue(f'{latest} closing', 'Latest closing'),
        PivotValue('Net change %', f'Change {last}', _PERCENT, divisor=f'Opening {last}'),
    ])
    if last > 1:
        values.append(PivotValue(f'{start} opening', 'Opening 1'))
    values.append(PivotValue('Avg reduction %', 'Total reductions', _PERCENT, divisor='Total openings'))
    return values


def _movement_headers(n_periods: int) -> tuple[str, ...]:
    cols: list[str] = list(_MOVE_DIMENSIONS)
    for i in range(1, n_periods + 1):
        cols.append(f'Opening {i}')
        cols.append(f'Change {i}')
        if i == n_periods:
            cols.extend(('Reduced amount', 'Carried amount', 'Increased amount', 'Latest closing'))
    cols.extend(('Total reductions', 'Total openings'))
    return tuple(cols)


def _movement_row_amounts(periods: list[list[float | None] | None], unit: str) -> list[float | None]:
    out: list[float | None] = []
    reduction_sum = opening_sum = 0.0
    last = len(periods)
    for i, slot in enumerate(periods, start=1):
        if slot is not None:
            opening, carried, increase, reduced = slot
            closing = (carried or 0.0) + (increase or 0.0)
            change = closing - (opening or 0.0)
            reduction = opening - (carried or 0.0) if opening is not None else None
            if opening and opening > 0:
                reduction_sum += reduced or 0.0
                opening_sum += opening
        else:
            opening = carried = increase = closing = change = reduction = None
        out.append(_round_amount(opening, unit))
        out.append(_round_amount(change, unit))
        if i == last:
            out.append(_round_amount(reduction, unit))
            out.append(_round_amount(carried, unit))
            out.append(_round_amount(increase, unit))
            out.append(_round_amount(closing, unit))
    out.append(_round_amount(reduction_sum, unit) if opening_sum > 0 else None)
    out.append(_round_amount(opening_sum, unit) if opening_sum > 0 else None)
    return out


def _movement_source(series: dict) -> tuple[PivotSource, dict[str, str | None], str]:
    periods = list(series.get('dates') or ())
    if not periods:
        return PivotSource('_Movement data', _MOVE_DIMENSIONS, _MOVE_DIMENSIONS, [], []), {}, 'Stock movement'

    labels = series.get('labels') or periods
    values = _movement_columns(labels, series.get('start') or 'First')
    last = len(periods)
    headers = _movement_headers(last)
    groups = series.get('groups') or ()
    modern = series.get('measures')
    measures = MOVE_MEASURES if modern else {'all': 'All stock'}

    rows: list[tuple[str | float | int | None, ...]] = []
    for key, label in measures.items():
        projection = (modern or {}).get(key) or {}
        if modern and not projection.get('available'):
            continue
        if modern and projection.get('_v') == 2:
            cells = _accumulate_packed_movement(projection, groups, last, key)
        elif not modern and series.get('_v') == 2:
            cells = _accumulate_packed_movement(series, groups, last, key)
        else:
            facets = (projection.get('facets') or ()) if modern else _legacy_movement_leaves(series)
            cells = _accumulate_canonical_movement(facets, groups, last, key)
        for dims in sorted(cells, key=lambda d: (d[0], d[3], d[1], d[2])):
            unit, brand, parent, cohort = dims
            rows.append((label, unit, brand, parent, cohort, *_movement_row_amounts(cells[dims], unit)))

    selected: dict[str, str | None] = {}
    if rows:
        first = next((r for r in rows if r[4] == _DEFAULT_COHORT), rows[0])
        selected = {'Measure': str(first[0]), 'Unit': 'BDT', 'Cohort': str(first[4])}
    return PivotSource('_Movement data', _MOVE_DIMENSIONS, headers, rows, values), selected, f'Stock movement · {periods[-1]}'


def _read_two_packed_status_months(
    buf: list, pos: int, first_m: int, last_m: int, n_groups: int,
) -> tuple[list[tuple[float, float, float]] | None, list[tuple[float, float, float]] | None, int]:
    cnt = buf[pos]
    pos += 1
    first_cells = last_cells = None
    for _ in range(cnt):
        mi = buf[pos]
        g_code = buf[pos + 1]
        pos += 2
        if mi in (first_m, last_m):
            cells: list[tuple[float, float, float]] = []
            for g in range(n_groups):
                code = (g_code >> (g * 2)) & 3
                if code == 0:
                    cells.append((0.0, 0.0, 0.0))
                elif code == 1:
                    cells.append((buf[pos], 0.0, 0.0))
                    pos += 1
                elif code == 2:
                    v = buf[pos]
                    cells.append((v, v, 0.0))
                    pos += 1
                else:
                    cells.append((buf[pos], buf[pos + 1], buf[pos + 2]))
                    pos += 3
            if mi == first_m:
                first_cells = cells
            if mi == last_m:
                last_cells = cells
        else:
            for g in range(n_groups):
                code = (g_code >> (g * 2)) & 3
                if code == 1 or code == 2:
                    pos += 1
                elif code == 3:
                    pos += 3
    return first_cells, last_cells, pos


def _status_tree_leaves(tree: dict) -> dict[tuple[str, str, str], dict]:
    return {
        (town['name'], brand['name'], str(parent.get('code') or '')): parent
        for town in tree.get('kids') or ()
        for brand in town.get('kids') or ()
        for parent in brand.get('kids') or (brand,)
    }


def _status_node_month(node: dict, month: int, group_count: int) -> Sequence[Sequence[float]] | None:
    months = node.get('m') or ()
    if month >= len(months) or months[month] is None:
        return None
    if len(months[month]) != group_count:
        raise ValueError('Saved status cells do not match the report RSL groups')
    return months[month]


def extract_status_leaves(status: dict) -> dict[str, Any]:
    """Extract first and latest snapshot leaves from either packed _v: 2 or canonical STATUS."""
    groups = list(status.get('groups') or ())
    labels = list(status.get('labels') or ())
    total_m = (status.get('total') or {}).get('m') or ()
    months = [i for i, month in enumerate(total_m) if month is not None]
    if not groups or not months:
        return {'groups': groups, 'labels': labels, 'months': [], 'leaves': {}}

    first, last = months[0], months[-1]
    n_groups = len(groups)
    leaves: dict[tuple[str, str, str], list[Any]] = {}
    # Each leaf value: [pdesc, open_bdt, cur_bdt, open_kl, cur_kl]

    if status.get('_v') == 2:
        d = status['dict']
        t_arr, b_arr, p_arr, d_arr = d['T'], d['B'], d['P'], d['D']
        f_rows, bdt_buf, kl_buf = status['f'], status['bdt'], status['kl']
        b_pos = k_pos = 0
        for idx in range(len(f_rows) // 6):
            base = idx * 6
            ti, bi, pi, di = f_rows[base], f_rows[base + 1], f_rows[base + 2], f_rows[base + 3]
            fb, lb, b_pos = _read_two_packed_status_months(bdt_buf, b_pos, first, last, n_groups)
            fk, lk, k_pos = _read_two_packed_status_months(kl_buf, k_pos, first, last, n_groups)
            key = (
                '' if ti < 0 else t_arr[ti],
                '' if bi < 0 else b_arr[bi],
                '' if pi < 0 else str(p_arr[pi]),
            )
            acc = leaves.get(key)
            if acc is None:
                acc = [None if di < 0 else d_arr[di], None, None, None, None]
                leaves[key] = acc
            for slot_i, cells in ((1, fb), (2, lb), (3, fk), (4, lk)):
                if cells is None:
                    continue
                dst = acc[slot_i]
                if dst is None:
                    acc[slot_i] = [[c[0], c[1], c[2]] for c in cells]
                else:
                    for g in range(n_groups):
                        dst[g][0] += cells[g][0]
                        dst[g][1] += cells[g][1]
                        dst[g][2] += cells[g][2]
    else:
        bdt_leaves = _status_tree_leaves(status.get('total') or {})
        kl_leaves = _status_tree_leaves(status.get('total_kl') or {})
        for key in dict.fromkeys([*bdt_leaves, *kl_leaves]):
            bnode = bdt_leaves.get(key, {})
            knode = kl_leaves.get(key, {})
            name = (bnode or knode).get('name')
            leaves[key] = [
                name,
                _status_node_month(bnode, first, n_groups),
                _status_node_month(bnode, last, n_groups),
                _status_node_month(knode, first, n_groups),
                _status_node_month(knode, last, n_groups),
            ]

    return {
        'groups': groups,
        'labels': labels,
        'months': months,
        'first': first,
        'last': last,
        'snapshot': labels[last] if last < len(labels) else 'Latest snapshot',
        'start': labels[first] if first < len(labels) else 'First snapshot',
        'leaves': leaves,
    }


def _doh_rates(doh: dict | None) -> dict[tuple[str, str, str], float | None]:
    if not isinstance(doh, dict):
        return {}
    if doh.get('_pv') == 2:
        d = doh['pdict']
        t_arr, b_arr, p_arr = d['T'], d['B'], d['P']
        prows = doh['prows']
        rates: dict[tuple[str, str, str], float | None] = {}
        for i in range(0, len(prows), 4):
            ti, bi, pi, rate = prows[i], prows[i + 1], prows[i + 2], prows[i + 3]
            rates[(
                '' if ti < 0 else t_arr[ti],
                '' if bi < 0 else b_arr[bi],
                '' if pi < 0 else str(p_arr[pi]),
            )] = rate
        return rates
    return {(p['t'], p['b'], str(p['p'])): p.get('rate') for p in (doh.get('pairs') or ())}


def _status_source(status: dict, doh: dict | None, *, extracted: dict[str, Any] | None = None) -> tuple[PivotSource, str]:
    info = extracted if extracted is not None else extract_status_leaves(status)
    groups: list[str] = info['groups']
    if not groups or not info['months']:
        return PivotSource('_Status data', _STATUS_DIMENSIONS, _STATUS_DIMENSIONS, [], []), ''

    first, last = info['first'], info['last']
    snapshot, start = info['snapshot'], info['start']
    rsl_fields = tuple(f'RSL {group}' for group in groups)
    headers = (*_STATUS_DIMENSIONS, *rsl_fields, 'Opening amount', 'Stock with demand', 'Demand per month')
    values = [PivotValue(group, f'RSL {group}') for group in groups]
    values.extend([
        PivotValue('Total', 'Closing amount', sum_fields=rsl_fields),
        PivotValue('DOH (days)', 'Stock with demand', '0.0;"∞";0.0', divisor='Demand per month', multiplier=30,
                   infinity_when_zero=True),
    ])
    if first != last:
        values.extend([
            PivotValue(f'{start} opening', 'Opening amount'),
            PivotValue(f'{snapshot} closing', 'Closing amount', sum_fields=rsl_fields),
        ])

    leaves: dict[tuple[str, str, str], list[Any]] = info['leaves']
    rates = _doh_rates(doh)
    counted: set[tuple[str, str]] = set()
    prepared: list[tuple[str, str, str, list[Any], float | None, float | None]] = []
    for key, acc in leaves.items():
        town, brand, parent = key
        cur_kl = acc[4]
        volume = sum(cell[0] for cell in cur_kl) if cur_kl is not None else 0.0
        rate = rates.get(key)
        known_demand = volume > 0 and rate is not None and (town, parent) not in counted
        if known_demand:
            counted.add((town, parent))
            vol_val = _round_sparse(volume, 'KL')
            rate_val = round(rate, 5) if rate else None
        else:
            vol_val = rate_val = None
        prepared.append((_label(brand), _label(town), _parent(parent, acc[0]), acc, vol_val, rate_val))
    prepared.sort(key=lambda item: (item[0], item[1], item[2]))

    rows: list[tuple[str | float | int | None, ...]] = []
    append = rows.append
    for unit_i, unit in enumerate(_UNITS):
        open_slot = 1 if unit_i == 0 else 3
        cur_slot = 2 if unit_i == 0 else 4
        for meas_i, measure in enumerate(('Stock', 'Exposure', 'LND FC')):
            for brand_lbl, town_lbl, parent_lbl, acc, vol_val, rate_val in prepared:
                cur = acc[cur_slot]
                opn = acc[open_slot]
                if cur is not None:
                    rsl_vals = tuple(_round_sparse(cell[meas_i], unit) for cell in cur)
                else:
                    rsl_vals = (None,) * len(groups)
                opn_val = _round_sparse(sum(cell[meas_i] for cell in opn), unit) if opn is not None else None
                append((measure, unit, brand_lbl, town_lbl, parent_lbl, *rsl_vals, opn_val, vol_val, rate_val))

    return PivotSource('_Status data', _STATUS_DIMENSIONS, headers, rows, values), snapshot


def _not_actionables_batch_label(record: dict, rsl: str, remarks: str) -> str:
    batch = _label(record.get('batch') or record.get('batch_index'))
    sku = _parent(record.get('material'), record.get('mdesc'))
    return f'{batch} · {sku} · {rsl} · {remarks}'


def _not_actionables_source(na: dict) -> tuple[PivotSource, dict[str, str | None], str]:
    cols: list[str] = list(na.get('cols') or ())
    headers = (*_NA_DIMENSIONS, 'Stock', 'Batches')
    values = [PivotValue('Stock', 'Stock'), PivotValue('Batches', 'Batches', _INTEGER)]
    rows: list[tuple[str | float | int | None, ...]] = []
    latest_month = ''
    for month in na.get('months') or ():
        month_rows = month.get('rows') or ()
        if not month_rows:
            continue
        month_label = _label(month.get('label') or month.get('date'))
        latest_month = month_label
        for raw in month_rows:
            record: dict[str, Any] = dict(zip(cols, raw, strict=False))
            rsl = _label(record.get('rsl'))
            raw_plan = record.get('plan')
            remarks = str(raw_plan).strip() if raw_plan not in (None, '') else ''
            remarks = remarks or 'No remarks'
            brand = _label(record.get('brand'))
            parent = _parent(record.get('parent'), record.get('pdesc'))
            town = _label(record.get('town'))
            batch = _not_actionables_batch_label(record, rsl, remarks)
            for unit, stock_key in zip(_UNITS, ('stock_bdt', 'stock_kl'), strict=True):
                rows.append((
                    month_label, unit, rsl, remarks, brand, parent, town, batch,
                    _round_amount(record.get(stock_key), unit), 1,
                ))

    rows.sort(key=lambda r: (str(r[0]), str(r[1]), str(r[2]), str(r[3]), str(r[4]), str(r[5]), str(r[6]), str(r[7])))
    selected: dict[str, str | None] = (
        {'Month': latest_month, 'Unit': 'BDT', 'RSL': None, 'Action-plan remarks': None} if rows else {}
    )
    heading = f'Not actionables · {latest_month}' if latest_month else 'Not actionables'
    return PivotSource('_Not actionable data', _NA_DIMENSIONS, headers, rows, values), selected, heading


def _iter_balance_rows(series: dict) -> Iterator[dict]:
    """Stream independently calculated scopes; never add child gross flows."""
    data = series['balance_data']
    snapshots = data['snapshots']
    if not snapshots:
        return
    for measure, label in MOVE_MEASURES.items():
        projection = series.get('measures', {}).get(measure, {})
        if not projection.get('available'):
            continue
        for preset in ((_DEFAULT_COHORT,) if measure == 'stock' else (_DEFAULT_COHORT, 'All saved stock')):
            limited = preset == _DEFAULT_COHORT and measure != 'stock'
            selected = {'mitigation': ['Actionable']} if limited else {}
            groups = [g for g in series['groups'] if not limited or g.replace(' ', '') != '>10M']
            tree = balance_tree(data, measure, selected, groups)
            def visit(n, label=label, preset=preset) -> Iterator[dict]:
                path = dict(n['path'])
                for i, month in enumerate(n['m']):
                    cell = month[0]
                    for unit, amount in (('BDT', cell), ('KL', cell['kl'])):
                        opening, carried, increase = amount['lm'], amount['o'], amount['n']
                        closing = carried + increase
                        row = {'Measure': label, 'Unit': unit, 'View': preset, 'Level': n['dimension'],
                               'Brand': path.get('brand', ''), 'Parent': path.get('parent', ''), 'Town': path.get('town', ''),
                               'Opening date': snapshots[i]['date'] if len(snapshots) > 1 else '',
                               'Closing date': snapshots[i + 1]['date'] if len(snapshots) > 1 else snapshots[0]['date'],
                               'Opening': opening, 'Reduction': amount['r'], 'Carried': carried if opening is not None else None,
                               'Increase': increase if opening is not None else None, 'Closing': closing,
                               'Net change %': (closing - opening) / opening if opening else None,
                               'Reduction %': amount['r'] / opening if opening else None}
                        row.update({part: amount['parts'][part] for part in PARTS})
                        missing = amount['missing']
                        row['Missing opening values'] = missing['opening']
                        row['Missing closing values'] = missing['closing']
                        row['Missing saved values'] = missing['opening'] + missing['closing']
                        yield row
                for child in n['kids']:
                    yield from visit(child)
            yield from visit(tree)


def movement_balance_rows(series: dict) -> list[dict]:
    """Small-data convenience projection; the workbook streams the iterator directly."""
    return list(_iter_balance_rows(series))


_MOVEMENT_SHEET_ROWS = 1048576


def _write_balance_sheet(pivots: PivotWorkbook, series: dict) -> None:
    """One row per scope/unit, with dated comparison columns instead of repeated scope rows."""
    base = ('Measure', 'Unit', 'View', 'Level', 'Brand', 'Parent', 'Town')
    metrics = ('Opening', 'Reduction', 'Carried', 'Increase', 'Closing', 'Net change %', 'Reduction %',
               *PARTS, 'Missing opening values', 'Missing closing values')
    snapshots = series['balance_data']['snapshots']
    comparisons = [(snapshots[i]['date'] if len(snapshots) > 1 else '', s['date'])
                   for i, s in enumerate(snapshots[1:] if len(snapshots) > 1 else snapshots)]
    columns = len(base) + len(metrics) * len(comparisons)
    if columns > 16384:
        raise ValueError('The movement history exceeds Excel’s column limit. Export a shorter comparison window.')
    percent = pivots.book.add_format({'num_format': '0.0%;-0.0%;0.0%'})
    number = pivots.book.add_format({'num_format': '#,##0.000'})
    group_format = pivots.book.add_format({'bold': True, 'align': 'center', 'bg_color': '#EBF0F7'})
    header = pivots.book.add_format({'bold': True, 'text_wrap': True, 'bg_color': '#EBF0F7',
                                    'font_color': '#14161B', 'border': 1, 'border_color': '#CBD5E1'})

    def page(index):
        name = 'total-stock-movement' + (f' {index}' if index > 1 else '')
        sheet = pivots.book.add_worksheet(name)
        sheet.write_string(0, 0, 'Stock movement · continuous selected balances', pivots.formats['section'])
        sheet.write_string(1, 0, 'Each row is an independently calculated scope. Filter View, Level, Measure and Unit; do not sum hierarchy levels or child gross movements.')
        sheet.write_string(2, 0, 'Reduction/Increase are not proven sales or disposal. Missing counts belong to each scope and dated comparison. Total stock default includes all saved stock.')
        sheet.write_string(3, 0, 'Comparisons run from the left snapshot date to the right. Amounts are raw BDT or saved KL; percentages use unrounded opening.')
        sheet.freeze_panes(6, len(base))
        sheet.set_column(0, len(base) - 1, 20)
        sheet.set_column(len(base), max(len(base), columns - 1), 15)
        sheet.set_row(5, 34)
        sheet.merge_range(4, 0, 4, len(base) - 1, 'Measure and selected scope', group_format)
        for i, (opening, closing) in enumerate(comparisons):
            col = len(base) + i * len(metrics)
            sheet.merge_range(4, col, 4, col + len(metrics) - 1,
                              f'{opening or "Opening unavailable"} → {closing}', group_format)
        sheet.write_row(5, 0, [*base, *(name for _ in comparisons for name in metrics)], header)
        return sheet

    index, r = 1, 6
    sheet = page(index)
    scope_fields = tuple(name for name in base if name != 'Unit')
    for _, records in groupby(_iter_balance_rows(series), lambda row: tuple(row[name] for name in scope_fields)):
        units = {}
        for record in records:
            unit = units.setdefault(record['Unit'], {'base': record, 'months': {}})
            unit['months'][record['Closing date']] = record
        for unit in units.values():
            if r >= _MOVEMENT_SHEET_ROWS:
                sheet.autofilter(5, 0, r - 1, columns - 1)
                index += 1
                sheet, r = page(index), 6
            cells = [(name, unit['base'][name]) for name in base]
            cells.extend((name, unit['months'][closing][name]) for _, closing in comparisons for name in metrics)
            for c, (name, value) in enumerate(cells):
                if value is None:
                    status = sheet.write_string(r, c, '—')
                elif isinstance(value, str):
                    status = sheet.write_string(r, c, value)
                else:
                    status = sheet.write_number(r, c, value, percent if name.endswith('%') else number)
                if status != 0:
                    raise ValueError(f'Movement export cell could not be written: {sheet.name}!{r + 1}:{c + 1}')
            r += 1
    if r == 6:
        sheet.write_string(6, 0, 'No saved movement measures available.')
    sheet.autofilter(5, 0, max(6, r - 1), columns - 1)


def write_report_pivots(
    pivots: PivotWorkbook, payload: dict, *, status_extracted: dict[str, Any] | None = None,
) -> None:
    series = payload.get('SERIES') or {}
    if series.get('balance_data'):
        _write_balance_sheet(pivots, series)
    else:
        movement, selected, heading = _movement_source(series)
        pivots.add_sheet('total-stock-movement', movement, ('Brand', 'Parent'), selected,
                         heading=heading, sort_by='Latest closing')
    status, snapshot = _status_source(payload.get('STATUS') or {}, series.get('doh'), extracted=status_extracted)
    rsl_sort = tuple(f'RSL {g}' for g in (payload.get('STATUS') or {}).get('groups') or ()) or ('Closing amount',)
    for first, second in [('Town', 'Brand'), ('Brand', 'Town')]:
        heading = f'{first} status · {snapshot}' if snapshot else f'{first} status'
        pivots.add_sheet(f'{first.lower()}-status', status, (first, second, 'Parent'),
                         {'Measure': 'Stock', 'Unit': 'BDT'}, heading=heading, sort_by=rsl_sort)
    na_source, na_selected, na_heading = _not_actionables_source(payload.get('NOTACTIONABLES') or {})
    pivots.add_sheet(
        'not-actionables',
        na_source,
        ('Brand', 'Parent', 'Town', 'Batch'),
        na_selected,
        heading=na_heading,
        sort_by='Stock',
        empty_note='No batches marked Not actionable in the saved snapshots.',
    )

"""Project saved dashboard reports onto the source rows for their Excel PivotTables."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from itertools import groupby

from ui.export_pivot import PivotSource, PivotValue, PivotWorkbook
from ui.movement_balances import PARTS, balance_tree

MOVE_MEASURES = {'exposure': 'Exposure', 'lnd': 'LND FC', 'stock': 'Total stock'}
_UNITS = ('BDT', 'KL')
_DIMENSIONS = ('Measure', 'Unit', 'Brand', 'Town', 'Parent')
_DEFAULT_COHORT = 'Dashboard default'
_PERCENT = '0.0%;-0.0%;0.0%'


def _label(value) -> str:
    return str(value) if value not in (None, '') else '(Blanks)'


def _parent(code, description) -> str:
    return f'{description} ({code})' if code and description and code != description else _label(code or description)


def _legacy_movement_leaves(series: dict) -> Iterator[dict]:
    facets = series.get('facets') or ()
    if facets:
        yield from facets
        return
    for brand in series.get('brands') or ():
        for parent in brand.get('p') or ({'m': brand.get('m')},):
            yield {'brand': brand.get('b'), 'parent': parent.get('c'), 'pdesc': parent.get('d'), 'm': parent.get('m')}


def _movement_cells(facets, groups, n_periods, measure):
    """Sum the additive components once per hierarchy leaf, unit and default cohort."""
    accumulated = {}
    parent_labels = {}
    components = ('lm', 'o', 'n', 'r')
    for facet in facets:
        brand = _label(facet.get('brand'))
        town = _label(facet.get('town'))
        code = facet.get('parent')
        parent = parent_labels.setdefault((brand, code), _parent(code, facet.get('pdesc')))
        mitigation = (facet.get('mitigation') or '').strip().lower()
        actionable = mitigation == 'actionable' or mitigation.startswith('actionable -')
        for i, month in enumerate((facet.get('m') or ())[:n_periods]):
            for group, cell in zip(groups, month or (), strict=False):
                if cell is None:
                    continue
                in_default = (
                    measure in ('all', 'stock') or (actionable and group.replace(' ', '') != '>10M')
                )
                cohort = _DEFAULT_COHORT if in_default else 'Other saved stock'
                for unit, amounts in zip(_UNITS, (cell, cell.get('kl') or {}), strict=True):
                    periods = accumulated.setdefault((unit, brand, town, parent, cohort), [None] * n_periods)
                    if periods[i] is None:
                        periods[i] = {}
                    values = periods[i]
                    for key in components:
                        if amounts.get(key) is not None:
                            values[key] = values.get(key, 0) + amounts[key]
    return accumulated


def _movement_columns(labels: Sequence[str], start: str) -> list[PivotValue]:
    values = []
    for i, label in enumerate(labels[:-1]):
        values.append(PivotValue(f'{label} net change %', f'Change {i + 1}', _PERCENT, divisor=f'Opening {i + 1}',
                                 unavailable_when='Missing saved values'))
    previous = labels[-2] if len(labels) > 1 else start
    latest = labels[-1]
    last = len(labels)
    values.extend([
        PivotValue(f'{previous} opening', f'Opening {last}'),
        PivotValue('Net reduction', 'Reduced amount', unavailable_when='Missing saved values'),
        PivotValue('Carried over', 'Carried amount', unavailable_when='Missing saved values'),
        PivotValue('Increase', 'Increased amount', unavailable_when='Missing saved values'),
        PivotValue(f'{latest} closing', 'Latest closing'),
        PivotValue('Net change %', f'Change {last}', _PERCENT, divisor=f'Opening {last}',
                   unavailable_when='Missing saved values'),
    ])
    if last > 1:
        values.append(PivotValue(f'{start} opening', 'Opening 1'))
    values.append(PivotValue('Avg reduction %', 'Total reductions', _PERCENT, divisor='Total openings',
                             unavailable_when='Missing saved values'))
    return values


def _movement_amounts(periods, partial: bool) -> dict[str, float | None]:
    row = {}
    reduction_sum = opening_sum = 0.0
    for i, month in enumerate(periods, start=1):
        amounts = month or {}
        opening = amounts.get('lm')
        carried = amounts.get('o')
        increase = amounts.get('n')
        closing = (carried or 0) + (increase or 0) if month is not None else None
        change = closing - (opening or 0) if closing is not None else None
        reduction = opening - (carried or 0) if opening is not None else None
        row[f'Opening {i}'] = opening
        row[f'Change {i}'] = change
        if opening and opening > 0:
            reduction_sum += amounts.get('r', 0)
            opening_sum += opening
        if i == len(periods):
            row.update({
                'Reduced amount': reduction,
                'Carried amount': None if partial else carried,
                'Increased amount': None if partial else increase,
                'Latest closing': closing,
            })
    row.update({'Total reductions': reduction_sum, 'Total openings': opening_sum,
                'Missing saved values': 1 if partial else 0})
    return row


def _movement_source(series: dict) -> tuple[PivotSource, dict, str]:
    periods = list(series.get('dates') or ())
    dimensions = (*_DIMENSIONS, 'Cohort')
    rows = []
    selected = {}
    if not periods:
        return PivotSource('_Movement data', dimensions, rows, []), selected, 'Stock movement'

    labels = series.get('labels') or periods
    values = _movement_columns(labels, series.get('start') or 'First')
    last = len(periods)
    modern = series.get('measures')
    measures = MOVE_MEASURES if modern else {'all': 'All stock'}
    for key, label in measures.items():
        projection = (modern or {}).get(key) or {}
        if modern and not projection.get('available'):
            continue
        facets = (projection.get('facets') or ()) if modern else _legacy_movement_leaves(series)
        missing = projection.get('missing_rows') or {}
        groups = series.get('groups') or ()
        for dims, amounts in _movement_cells(facets, groups, last, key).items():
            row: dict[str, str | float | None] = dict(zip(dimensions, (label, *dims), strict=True))
            partial = bool(missing.get(dims[0].lower()))
            row.update(_movement_amounts(amounts, partial))
            rows.append(row)

    if rows:
        default_rows = [r for r in rows if r['Cohort'] == _DEFAULT_COHORT]
        first = (default_rows or rows)[0]
        selected = {'Measure': first['Measure'], 'Unit': 'BDT', 'Cohort': first['Cohort']}
    return PivotSource('_Movement data', dimensions, rows, values), selected, f'Stock movement · {periods[-1]}'


def _status_leaves(tree: dict) -> dict[tuple[str, str, str], dict]:
    return {
        (town['name'], brand['name'], str(parent.get('code') or '')): parent
        for town in tree.get('kids') or ()
        for brand in town.get('kids') or ()
        for parent in brand.get('kids') or (brand,)
    }


def _status_month(node: dict, month: int, group_count: int) -> Sequence[Sequence[float]] | None:
    months = node.get('m') or ()
    if month >= len(months) or months[month] is None:
        return None
    if len(months[month]) != group_count:
        raise ValueError('Saved status cells do not match the report RSL groups')
    return months[month]


def _status_source(status: dict, pairs: Sequence[dict]) -> tuple[PivotSource, str]:
    rows = []
    values = []
    source = PivotSource('_Status data', _DIMENSIONS, rows, values)
    groups = status.get('groups') or ()
    labels = status.get('labels') or ()
    trees = [status.get(key) or {} for key in ('total', 'total_kl')]
    months = [i for i, month in enumerate(trees[0].get('m') or ()) if month is not None]
    if not groups or not months:
        return source, ''
    first, last = months[0], months[-1]
    snapshot = labels[last] if last < len(labels) else 'Latest snapshot'
    start = labels[first] if first < len(labels) else 'First snapshot'
    values.extend(PivotValue(group, f'RSL {group}') for group in groups)
    values.extend([
        PivotValue('Total', 'Closing amount'),
        PivotValue('DOH (days)', 'Stock with demand', '0.0;"∞";0.0', divisor='Demand per month', multiplier=30,
                   infinity_when_zero=True),
    ])
    if first != last:
        values.extend([PivotValue(f'{start} opening', 'Opening amount'), PivotValue(f'{snapshot} closing', 'Closing amount')])

    leaves = [_status_leaves(tree) for tree in trees]
    rates = {(p['t'], p['b'], str(p['p'])): p.get('rate') for p in pairs}
    counted = set()
    for key in dict.fromkeys([*leaves[0], *leaves[1]]):
        town, brand, parent = key
        name = (leaves[0].get(key) or leaves[1].get(key) or {}).get('name')
        current_kl = _status_month(leaves[1].get(key, {}), last, len(groups))
        volume = sum(cell[0] for cell in current_kl or ())
        rate = rates.get(key)
        known_demand = volume > 0 and rate is not None and (town, parent) not in counted
        if known_demand:
            counted.add((town, parent))
        for unit, unit_leaves in zip(_UNITS, leaves, strict=True):
            node = unit_leaves.get(key, {})
            current = _status_month(node, last, len(groups))
            opening = _status_month(node, first, len(groups))
            for i, measure in enumerate(('Stock', 'Exposure', 'LND FC')):
                row: dict[str, str | float | None] = dict(zip(
                    _DIMENSIONS, (measure, unit, _label(brand), _label(town), _parent(parent, name)), strict=True,
                ))
                row.update({f'RSL {group}': current[g][i] if current is not None else None for g, group in enumerate(groups)})
                row.update({
                    'Closing amount': sum(cell[i] for cell in current) if current is not None else None,
                    'Opening amount': sum(cell[i] for cell in opening) if opening is not None else None,
                    'Stock with demand': volume if known_demand else 0,
                    'Demand per month': rate if known_demand else 0,
                })
                rows.append(row)
    return source, snapshot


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


def write_report_pivots(pivots: PivotWorkbook, payload: dict) -> None:
    series = payload.get('SERIES') or {}
    if series.get('balance_data'):
        _write_balance_sheet(pivots, series)
    else:
        movement, selected, heading = _movement_source(series)
        pivots.add_sheet('total-stock-movement', movement, ('Brand', 'Parent', 'Town'), selected,
                         heading=heading, sort_by='Latest closing')
    status, snapshot = _status_source(payload.get('STATUS') or {}, (series.get('doh') or {}).get('pairs') or ())
    for first, second in [('Town', 'Brand'), ('Brand', 'Town')]:
        heading = f'{first} status · {snapshot}' if snapshot else f'{first} status'
        pivots.add_sheet(f'{first.lower()}-status', status, (first, second, 'Parent'),
                         {'Measure': 'Stock', 'Unit': 'BDT'}, heading=heading, sort_by='Closing amount')

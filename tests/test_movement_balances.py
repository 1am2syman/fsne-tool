"""Continuous movement uses each endpoint's own dimensions and frozen amounts."""

import copy
import io
import json
from datetime import date
from http.client import HTTPConnection
from unittest.mock import patch
from zipfile import ZipFile

import openpyxl
import polars as pl

from src.movement import BRAND, PARENT, RSL, transform_series
from ui.movement_balances import balance_tree, endpoint_payload


def history():
    rows = []
    for month in (8, 9, 10):
        for key, amount in [('stay', 600000.), ('move', 1200000.)]:
            rows.append({'report_date': date(2026, month, 28), 'batch_index': key + '-10-1',
                         BRAND: 'BPCNO-LP', PARENT: 'P', 'town': 'North', 'material_code': 'M',
                         'material_desc': 'Product', 'category': 'Non actionable' if month == 10 and key == 'move' else 'Actionable',
                         RSL: '> 10M' if month == 10 and key == 'move' else '3M - 6M', 'remarks': None,
                         'total_closing_stock_bdt': amount, 'total_closing_stock_kl': amount / 100000,
                         'exposure_bdt': amount, 'exposure_kl': amount / 100000,
                         'lnd_fc_bdt': amount, 'lnd_fc_kl': amount / 100000})
    return pl.DataFrame(rows, schema_overrides={'remarks': pl.String})


def data(frame=None):
    return endpoint_payload(history() if frame is None else frame, 2, {'P': 'Product'})


def cell(tree, month=-1):
    return next(c for c in tree['m'][month] if c is not None)


def test_scope_exit_and_continuity():
    tree = balance_tree(data(), 'lnd', {'mitigation': ['Actionable']}, ['3M - 6M'])
    before, after = cell(tree, 0), cell(tree, 1)
    assert before['o'] + before['n'] == after['lm'] == 1800000
    assert (after['o'], after['n'], after['r']) == (600000, 0, 1200000)
    assert after['parts']['scope_out'] == 1200000
    assert after['parts']['absent'] == 0
    assert after['lm'] - after['r'] + after['n'] == after['o'] + after['n']
    category_only = data()
    category_only['dimensions'][1]['rsl'] = '3M - 6M'
    pure = cell(balance_tree(category_only, 'lnd', {'mitigation': ['Actionable']}, ['3M - 6M']))
    assert pure['parts']['scope_out'] == pure['r'] == 1200000


def test_internal_transfers_cancel_and_units_are_independent():
    payload = data()
    tree = balance_tree(payload, 'lnd')
    c = cell(tree)
    assert (c['lm'], c['o'], c['n'], c['r']) == (1800000, 1800000, 0, 0)
    assert c['kl']['lm'] == 18
    rsl_only = data()
    rsl_only['dimensions'][1]['mitigation'] = 'Actionable'
    rsl_only['dimensions'][1]['rsl'] = '6M - 10M'
    combined = cell(balance_tree(rsl_only, 'lnd', groups=['3M - 6M', '6M - 10M']))
    assert combined['r'] == combined['n'] == 0
    boundary = cell(balance_tree(rsl_only, 'lnd', groups=['3M - 6M']))
    assert boundary['r'] == boundary['parts']['scope_out'] == 1200000
    h = history().with_columns(pl.when((pl.col('report_date').dt.month() == 10) & pl.col('batch_index').str.starts_with('stay'))
                               .then(900000.).otherwise(pl.col('lnd_fc_bdt')).alias('lnd_fc_bdt'))
    c = cell(balance_tree(data(h), 'lnd'))
    assert c['n'] == 300000
    assert c['kl']['n'] == 0


def test_duplicate_rows_keep_independent_dimensions_before_matching():
    h = history()
    duplicate = h.filter(pl.col('batch_index').str.starts_with('stay')).with_columns(
        pl.lit('South').alias('town'), pl.lit(100000.).alias('lnd_fc_bdt'))
    p = data(pl.concat([h, duplicate]))
    c = cell(balance_tree(p, 'lnd', {'town': ['South']}))
    assert c['lm'] == 100000
    assert c['o'] == 100000
    assert cell(balance_tree(p, 'lnd'))['lm'] == 1900000


def test_calendar_and_single_snapshot():
    h = history().filter(pl.col('report_date').dt.month() == 10)
    p = data(h)
    assert len(p['snapshots']) == 1
    c = cell(balance_tree(p, 'lnd'))
    assert c['lm'] is None and c['r'] is None
    assert c['o'] == 0 and c['n'] == 1800000
    assert balance_tree(p, 'lnd', {'brand': []})['kids'] == []


def test_scope_entry_uses_current_amount_and_exit_uses_prior_amount():
    p = data()
    c = cell(balance_tree(p, 'lnd', {'mitigation': ['Non actionable']}))
    assert (c['lm'], c['o'], c['n'], c['r']) == (0, 0, 1200000, 0)
    assert c['parts']['scope_in'] == 1200000
    h = history().with_columns(pl.when((pl.col('report_date').dt.month() == 10) & pl.col('batch_index').str.starts_with('move'))
                               .then(900000.).otherwise(pl.col('lnd_fc_bdt')).alias('lnd_fc_bdt'))
    assert cell(balance_tree(data(h), 'lnd', {'mitigation': ['Actionable']}))['r'] == 1200000
    assert cell(balance_tree(data(h), 'lnd'))['r'] == 300000


def test_hierarchy_parent_recomputes_gross_movements():
    h = history().with_columns(pl.when((pl.col('report_date').dt.month() == 10) & pl.col('batch_index').str.starts_with('move'))
                               .then(pl.lit('South')).otherwise(pl.col('town')).alias('town'))
    for order in ('bpt', 'btp'):
        tree = balance_tree(data(h), 'lnd', order=order)
        assert cell(tree)['r'] == cell(tree)['n'] == 0
        brand = tree['kids'][0]
        towns = brand['kids'][0]['kids'] if order == 'bpt' else brand['kids']
        assert sum(cell(t)['r'] for t in towns) == 1200000
        assert sum(cell(t)['n'] for t in towns) == 1200000
        assert sum(cell(t)['lm'] for t in towns) == cell(tree)['lm']


def test_missing_finite_and_negative_values_follow_saved_known_amount_convention():
    h = history().with_columns(pl.when(pl.col('batch_index').str.starts_with('move')).then(float('nan'))
                               .otherwise(-5.).alias('lnd_fc_kl'))
    p = data(h)
    assert all(row[7] is None or row[7] == 0 for s in p['snapshots'] for row in s['rows'])
    c = cell(balance_tree(p, 'lnd'))
    assert c['kl']['lm'] == c['kl']['n'] == c['kl']['r'] == 0


def test_latest_snapshot_and_price_suffix_normalization():
    h = history()
    old = h.filter(pl.col('report_date').dt.month() == 9).with_columns(pl.lit(date(2026, 9, 1)).alias('report_date'))
    h = pl.concat([h, old]).with_columns(pl.when(pl.col('report_date').dt.month() == 10)
                                       .then(pl.col('batch_index').str.replace('-10-1$', '-99-7')).otherwise(pl.col('batch_index')).alias('batch_index'))
    p = data(h)
    assert len(p['keys']) == 2
    assert [s['date'] for s in p['snapshots']] == ['2026-08-28', '2026-09-28', '2026-10-28']
    assert cell(balance_tree(p, 'lnd'))['r'] == 0


def test_negative_control_detects_original_restated_opening():
    h = history().rename({'category': 'mitigation'})
    old = transform_series(h, months=2, keys=(BRAND, PARENT, 'town', 'mitigation', 'material_code', RSL), stock_column='lnd_fc_bdt')
    selected = old.filter(pl.col('mitigation') == 'Actionable').sort('month').to_dicts()
    assert selected[0]['cm_no_new_bdt'] + (selected[0]['cm_new_bdt'] or 0) != selected[1]['lm_stock_bdt']
    new = balance_tree(data(), 'lnd', {'mitigation': ['Actionable']})
    assert cell(new, 0)['o'] + cell(new, 0)['n'] == cell(new, 1)['lm']


def series_fixture():
    return {'labels': ['Sep', 'Oct'], 'dates': ['2026-09-28', '2026-10-28'], 'start': 'Aug',
            'opening_date': '2026-08-28', 'groups': ['3M - 6M', '> 10M'],
            'balance_data': data(), 'facets': [], 'brands': [], 'total': [], 'doh': {'pairs': []},
            'measures': {k: {'available': True, 'facets': [], 'missing_rows': {'bdt': 0, 'kl': 0}, 'missing_detail': []}
                         for k in ('stock', 'exposure', 'lnd')}}


def test_lossless_codec_and_wire_slice_retain_both_endpoints(tmp_path):
    from ui.payload_codec import pack_payload, unpack_payload
    from ui.wire_cache import write_wire_cache

    payload = {'SERIES': series_fixture()}
    assert unpack_payload(pack_payload(payload)) == payload
    source = tmp_path / 'data.json'
    source.write_text(json.dumps(payload))
    folder = write_wire_cache(payload, source, tmp_path / 'wire')
    wire = json.loads((folder / 'series.json').read_text())
    assert wire['balance_data'] == payload['SERIES']['balance_data']


def test_global_scope_filters_endpoints_independently_and_preserves_presence():
    from ui.global_filter_data import project

    series = series_fixture()
    p = series['balance_data']
    # The moving batch crosses the globally selected town, category and RSL boundary.
    p['dimensions'][1]['town'] = 'South'
    current = history().filter(pl.col('report_date').dt.month() == 10).rename({'town': 'Town'})
    payload = {'SERIES': series, 'STATUS': {'facets': [], 'total': {'m': [None]}, 'total_kl': {'m': [None]}, 'groups': []}}
    before = copy.deepcopy(payload)
    for rule in ({'town': {'mode': 'include', 'values': ['North']}}, {'town': {'mode': 'exclude', 'values': ['South']}}):
        scoped = project(payload, rule, current)
        c = cell(balance_tree(scoped['SERIES']['balance_data'], 'lnd'))
        assert c['r'] == c['parts']['scope_out'] == 1200000
        assert c['parts']['absent'] == 0
        assert scoped['SERIES']['balance_data']['snapshots'][-1]['present'] == [0, 1]
    assert payload == before


def workbook_movement_rows(workbook):
    """Expand the dated Excel matrix back into comparable scope/endpoint records."""
    records = []
    for sheet in workbook.worksheets:
        if not sheet.title.startswith('total-stock-movement'):
            continue
        values = list(sheet.values)
        headers = values[5]
        starts = [i for i, value in enumerate(values[4]) if i >= 7 and value is not None]
        for row in values[6:]:
            base = dict(zip(headers[:7], row[:7], strict=True))
            for key in ('Brand', 'Parent', 'Town'):
                base[key] = base[key] or ''
            for j, start in enumerate(starts):
                opening, closing = str(values[4][start]).split(' → ')
                end = starts[j + 1] if j + 1 < len(starts) else len(headers)
                record = {**base, 'Opening date': '' if opening == 'Opening unavailable' else opening,
                          'Closing date': closing}
                record.update({headers[i]: None if row[i] == '—' else row[i] for i in range(start, end)})
                record['Missing saved values'] = record['Missing opening values'] + record['Missing closing values']
                records.append(record)
    return records


def test_excel_scopes_match_continuous_balances_and_do_not_sum_child_gross():
    from tests.test_global_export import _sample_payload
    from ui.export_pivot_reports import movement_balance_rows
    from ui.export_xlsx import build_workbook

    series = series_fixture()
    rows = movement_balance_rows(series)
    r = next(r for r in rows if r['Measure'] == 'LND FC' and r['Unit'] == 'BDT' and r['View'] == 'Dashboard default'
             and r['Level'] == 'total' and r['Closing date'] == '2026-10-28')
    assert (r['Opening'], r['Reduction'], r['Increase'], r['Closing']) == (1800000, 1200000, 0, 600000)
    assert r['scope_out'] == 1200000
    r = next(r for r in rows if r['Measure'] == 'LND FC' and r['Unit'] == 'BDT' and r['View'] == 'All saved stock'
             and r['Level'] == 'total' and r['Closing date'] == '2026-10-28')
    assert r['Reduction'] == r['Increase'] == 0
    payload = _sample_payload()
    payload['SERIES'] = series
    content = build_workbook(payload)
    workbook = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    sheet = next(s for s in workbook.worksheets if s.title == 'total-stock-movement')
    assert 'independently calculated scope' in str(sheet.cell(2, 1).value)
    with ZipFile(io.BytesIO(content)) as archive:
        sheet_number = workbook.sheetnames.index(sheet.title) + 1
        assert b'<pivotTableParts' not in archive.read(f'xl/worksheets/sheet{sheet_number}.xml')
    assert sheet.auto_filter.ref
    assert sheet.cell(6, 1).value == 'Measure'
    assert '→' in str(sheet.cell(5, 8).value)
    exported = workbook_movement_rows(workbook)
    assert any(r['Opening'] == 1800000 and r['Reduction'] == 1200000 and r['scope_out'] == 1200000 for r in exported)


def test_completed_run_adds_endpoints_once_without_modifying_frozen_sources(tmp_path):
    from server.runs import Store
    from src.movement import read_raw_reports
    from tests.test_filter_data import running_server
    from tests.test_movement_measures import facts
    from ui.filter_data import enrich_payload
    from ui.not_actionables_data import COLS
    from ui.wire_cache import write_wire_cache

    lm, cm, original = facts()
    payload = enrich_payload(original, [lm, cm], cm)
    payload['NOTACTIONABLES'] = {'cols': COLS}
    payload['SERIES'].pop('balance_data')  # Valid v5 cache predating continuous balances.
    store = Store(tmp_path / 'runs', tmp_path / 'history', start_worker=False)
    run = store.create('Frozen endpoint upgrade')
    store.update(run['id'], status='ok')
    folder = store.path(run['id'])
    (folder / 'history').mkdir()
    (folder / 'output').mkdir()
    for name, frame in [('prior', lm), ('snapshot', cm)]:
        frame.write_parquet(folder / 'history' / (name + '.parquet'))
        frame.write_excel(folder / 'history' / (name + '.xlsx'))
    cm.write_parquet(folder / 'output' / 'inferred_report.parquet')
    frozen = {p: p.read_bytes() for p in folder.rglob('*') if p.suffix in {'.xlsx', '.parquet'}}
    source = folder / 'data.json'
    source.write_text(json.dumps(payload))
    cache = write_wire_cache(payload, source, folder / 'wire')
    manifest_path = cache / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['version'] = 6  # Last released wire cache can be valid without endpoint facts.
    manifest_path.write_text(json.dumps(manifest))
    from server.app import WirePreparer

    with running_server(store) as port, patch.object(
        WirePreparer, '_run_worker', autospec=True, wraps=WirePreparer._run_worker,
    ) as worker:
        conn = HTTPConnection('127.0.0.1', port, timeout=30)
        try:
            for _ in range(2):
                conn.request('GET', '/?run=' + run['id'])
                response = conn.getresponse()
                response.read()
                assert response.status == 200
                conn.request('GET', f'/api/runs/{run["id"]}/data/overview')
                ov = conn.getresponse()
                ov.read()
                assert ov.status == 200
        finally:
            conn.close()
        assert worker.call_count == 1
    upgraded = json.loads(source.read_text())
    assert upgraded['SERIES']['balance_data']['version'] == 1
    assert upgraded['MEASURES'] == original['MEASURES']
    assert all(p.read_bytes() == content for p, content in frozen.items())


def test_blank_whitespace_and_null_rsl_all_groups_reconcile_to_saved_totals():
    from tests.test_movement_measures import facts
    from ui.filter_data import enrich_payload

    lm, cm, payload = facts()
    lm = lm.with_columns(pl.Series(RSL, ['', '  ', None]))
    cm = cm.with_columns(pl.Series(RSL, ['', None, '3M - 6M']))
    series = enrich_payload(payload, [lm, cm], cm)['SERIES']
    advertised = cell(balance_tree(series['balance_data'], 'stock', groups=series['groups']))
    unrestricted = cell(balance_tree(series['balance_data'], 'stock'))
    assert advertised == unrestricted
    assert advertised['lm'] == 240 and advertised['o'] + advertised['n'] == 270
    assert {d['rsl'] for d in series['balance_data']['dimensions']} == {'', 'Unknown', '3M - 6M'}


def test_missing_counts_follow_source_duplicates_each_endpoint_and_scope():
    h = history().with_columns(pl.when(pl.col('report_date').dt.month() == 10)
                              .then(pl.lit('South')).otherwise(pl.col('town')).alias('town'))
    extra = h.filter((pl.col('report_date').dt.month() == 10) & pl.col('batch_index').str.starts_with('move'))
    extra = extra.with_columns(pl.lit(None, dtype=pl.Float64).alias('lnd_fc_kl'))
    p = endpoint_payload(pl.concat([h, extra]), 2, {})
    all_cell = cell(balance_tree(p, 'lnd'))['kl']
    north = cell(balance_tree(p, 'lnd', {'town': ['North']}))['kl']
    south = cell(balance_tree(p, 'lnd', {'town': ['South']}))['kl']
    assert all_cell['missing'] == south['missing'] == {'opening': 0, 'closing': 1}
    assert north['missing'] == {'opening': 0, 'closing': 0}
    assert all_cell['o'] + all_cell['n'] == 18  # The missing duplicate adds no invented quantity.
    series = series_fixture()
    series['balance_data'] = p
    from ui.export_pivot_reports import movement_balance_rows
    rows = movement_balance_rows(series)
    assert all(r['Missing saved values'] == 0 for r in rows if r['Town'] == 'North')
    assert any(r['Missing closing values'] == 1 for r in rows if r['Town'] == 'South' and r['Unit'] == 'KL')


def test_duplicate_remarks_are_eligible_for_their_own_measure():
    h = history().with_columns(pl.lit('keep').alias('remarks'))
    extra = h.filter(pl.col('batch_index').str.starts_with('stay')).with_columns(
        pl.lit(0.).alias('lnd_fc_bdt'), pl.lit(0.).alias('lnd_fc_kl'),
        pl.lit(0.).alias('exposure_bdt'), pl.lit(0.).alias('exposure_kl'),
        pl.lit('zero unrelated').alias('remarks'))
    p = endpoint_payload(pl.concat([h, extra]), 2, {})
    assert cell(balance_tree(p, 'lnd'))['rem'] == 'keep'
    assert cell(balance_tree(p, 'exposure'))['rem'] == 'keep'
    assert cell(balance_tree(p, 'stock'))['rem'] == 'keep, zero unrelated'


def test_first_snapshot_reasons_are_unknown_and_empty_history_is_safe():
    from ui.export_pivot_reports import movement_balance_rows

    series = series_fixture()
    series['balance_data']['snapshots'] = series['balance_data']['snapshots'][-1:]
    c = cell(balance_tree(series['balance_data'], 'lnd'))
    assert c['lm'] is None and c['r'] is None
    assert all(value is None for value in c['parts'].values())
    rows = movement_balance_rows(series)
    assert all(r['Opening date'] == '' and r['Increase'] is None and r['Carried'] is None for r in rows)
    assert all(r['new'] is None for r in rows)
    series['balance_data']['snapshots'] = []
    assert cell(balance_tree(series['balance_data'], 'lnd'))['lm'] is None
    assert movement_balance_rows(series) == []


def test_excel_continuation_sheets_stream_all_scopes_without_dropping_the_tail(monkeypatch):
    import ui.export_pivot_reports as exports
    from tests.test_global_export import _sample_payload
    from ui.export_xlsx import build_workbook

    series = series_fixture()
    expected = exports.movement_balance_rows(series)
    monkeypatch.setattr(exports, '_MOVEMENT_SHEET_ROWS', 17)
    payload = _sample_payload()
    payload['SERIES'] = series
    content = build_workbook(payload)
    workbook = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    sheets = [s for s in workbook.worksheets if s.title.startswith('total-stock-movement')]
    assert len(sheets) > 1
    for sheet in sheets:
        assert len(list(sheet.values)) <= 17
    actual = workbook_movement_rows(workbook)
    assert len(actual) == len(expected)
    assert actual[-1] == expected[-1]
    assert not any(r['View'] == 'All saved stock' and r['Measure'] == 'Total stock' for r in actual)


def test_globally_filtered_workbook_summary_and_matrix_share_endpoint_missingness():
    from tests.test_global_export import _sample_payload
    from tests.test_movement_measures import facts
    from ui.export_xlsx import build_workbook
    from ui.filter_data import enrich_payload
    from ui.global_filter_data import project

    lm, cm, original = facts()
    cm = cm.with_columns(pl.when(pl.col('Town') == 'South').then(None)
                         .otherwise(pl.col('lnd_fc_kl')).alias('lnd_fc_kl'))
    payload = _sample_payload()
    payload['SERIES'] = enrich_payload(original, [lm, cm], cm)['SERIES']
    rule = {'town': {'mode': 'include', 'values': ['North']}}
    scoped = project(payload, rule, cm)
    for selected, filters, expected_count in ((payload, {}, 1), (scoped, rule, 0)):
        content = build_workbook(selected, global_filters=filters)
        workbook = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        overview = next(s for s in workbook.worksheets if s.title == 'Overview')
        warnings = [row[1] for row in overview.values if row[0] == 'LND FC (KL)']
        assert warnings == (['1 rows missing saved values (figures show known saved amounts)'] if expected_count else [])
        rows = workbook_movement_rows(workbook)
        assert max(r['Missing saved values'] for r in rows if r['Measure'] == 'LND FC' and r['Unit'] == 'KL') == expected_count


def test_negative_control_rejects_additive_child_internal_transfer_accounting():
    p = data()
    p['dimensions'][1]['town'] = 'South'
    tree = balance_tree(p, 'lnd')
    parent = tree['kids'][0]['kids'][0]
    candidate = sum(cell(child)['r'] for child in parent['kids'])
    assert cell(parent)['r'] == 0
    assert candidate == 1200000
    import pytest
    with pytest.raises(AssertionError):
        assert candidate == cell(parent)['r']  # Deliberately wrong additive gross control.

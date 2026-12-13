"""Frozen stock movement measure and upgrade contracts."""
import copy
import http.client
import json
from datetime import date
from unittest.mock import patch

import polars as pl
import pytest

from server.runs import Store
from src.movement import read_raw_reports
from src.stock_categories import CATEGORIES
from tests.test_filter_data import running_server, snapshot
from ui.filter_data import enrich_payload
from ui.global_filter_data import project
from ui.not_actionables_data import COLS
from ui.payload_codec import pack_payload, unpack_payload
from ui.rescue_data import CURRENT_COLS, OUTCOME_METHOD
from ui.wire_cache import write_wire_cache


def facts():
    lm = snapshot(date(2026, 8, 31), [
        ('enter', 'North', '1', 'P', 100., 10., '> 10M', 'Actionable', None),
        ('exit', 'South', '2', 'P', 80., 8., '> 10M', ' RSL>10M_Good stock ', None),
        ('stay', 'North', '3', 'P', 60., 6., '3M - 6M', 'good stock', None),
    ])
    cm = snapshot(date(2026, 9, 30), [
        ('enter', 'North', '1', 'P', 100., 10., '> 10M', 'Good stock', None),
        ('exit', 'South', '2', 'P', 80., 8., '> 10M', 'Actionable', None),
        ('stay', 'North', '3', 'P', 90., 3., '3M - 6M', 'GOOD STOCK', None),
    ])
    lm = lm.with_columns(pl.Series('exposure_bdt', [70., 20., 5.]),
                         pl.Series('exposure_kl', [7., 2., .5]),
                         pl.Series('lnd_fc_bdt', [40., 10., 2.]),
                         pl.Series('lnd_fc_kl', [4., 1., .2]))
    cm = cm.with_columns(pl.Series('exposure_bdt', [50., 30., 9.]),
                         pl.Series('exposure_kl', [5., 3., .9]),
                         pl.Series('lnd_fc_bdt', [30., 15., 4.]),
                         pl.Series('lnd_fc_kl', [3., 1.5, .4]))
    payload = {'SERIES': {'labels': ['Sep'], 'year': 2026, 'groups': ['3M - 6M', '> 10M'],
                          'brands': [], 'total': [], 'doh': {}},
               'STATUS': {'frozen': True}, 'MEASURES': {'frozen': 10}}
    return lm, cm, payload


def validated_good(frame):
    is_good = pl.col('mitigation_status').str.strip_chars().str.to_lowercase().str.ends_with('good stock')
    return frame.with_columns(pl.when(is_good).then(0.).otherwise(pl.col(column)).alias(column)
                              for column in ('exposure_bdt', 'exposure_kl', 'lnd_fc_bdt', 'lnd_fc_kl'))


def selected(measure, material):
    row = next(row for row in measure['facets'] if row['material'] == material)
    return next(cell for cell in row['m'][0] if cell is not None)


def test_snapshot_membership_and_independent_saved_units():
    lm, cm, original = facts()
    before = copy.deepcopy(original)
    result = enrich_payload(original, [lm, cm], cm)
    assert original == before
    series = result['SERIES']
    assert series['measure_version'] == 5
    assert series['categories'] == CATEGORIES
    assert set(series['measures']) == {'stock', 'exposure', 'lnd'}
    # Conflicting Good-stock rows (positive exposure) classify as Classification conflict, never Good stock.
    stock_conflict = series['measures']['stock']
    assert stock_conflict['available']
    assert {row['mitigation'] for row in stock_conflict['facets']} == {'Actionable', 'Classification conflict'}
    validated = enrich_payload(original, [validated_good(lm), validated_good(cm)], cm)['SERIES']
    stock = validated['measures']['stock']
    assert {row['mitigation'] for row in stock['facets']} == {'Good stock', 'Actionable'}
    enter, leave, stay = (selected(stock, material) for material in ('1', '2', '3'))
    assert (enter['lm'], enter['o'], enter['n'], enter['r']) == (100, 100, None, 0)
    assert (leave['lm'], leave['o'], leave['n'], leave['r']) == (80, 80, None, 0)
    assert (stay['lm'], stay['o'], stay['n'], stay['r']) == (60, 60, 30, 0)
    assert (stay['kl']['lm'], stay['kl']['o'], stay['kl']['n'], stay['kl']['r']) == (6, 3, None, 3)
    exposure = selected(series['measures']['exposure'], '1')
    lnd = selected(series['measures']['lnd'], '1')
    assert (exposure['lm'], exposure['o'], exposure['r'], exposure['kl']['r']) == (70, 50, 20, 2)
    assert (lnd['lm'], lnd['o'], lnd['r'], lnd['kl']['r']) == (40, 30, 10, 1)
    assert result['STATUS'] == original['STATUS'] and result['MEASURES'] == original['MEASURES']
    assert unpack_payload(pack_payload(result)) == result
    assert json.loads(json.dumps(result, allow_nan=False))['SERIES']['measure_version'] == 5


def test_partial_saved_units_report_missing_rows_without_discarding_known_values():
    lm, cm, payload = facts()
    cm = cm.with_columns(pl.Series('exposure_kl', [None, 3., float('nan')]))
    exposure = enrich_payload(payload, [lm, cm], cm)['SERIES']['measures']['exposure']
    assert exposure['missing_rows'] == {'bdt': 0, 'kl': 2}
    assert exposure['missing_detail'] == [
        {'date': '2026-09-30', 'month': 'Sep 2026', 'category': 'Classification conflict', 'rsl': '3M - 6M', 'bdt': 0, 'kl': 1},
        {'date': '2026-09-30', 'month': 'Sep 2026', 'category': 'Classification conflict', 'rsl': '> 10M', 'bdt': 0, 'kl': 1},
    ]
    assert selected(exposure, '1')['o'] == 50
    assert selected(exposure, '2')['kl']['n'] == 1


def test_missing_saved_columns_are_unavailable_not_zero():
    lm, cm, payload = facts()
    out = enrich_payload(payload, [lm.drop('exposure_kl'), cm], cm)['SERIES']['measures']
    assert out['exposure']['available'] is False
    assert out['exposure']['facets'] == []
    assert 'exposure_kl' in out['exposure']['reason']
    assert out['lnd']['available'] and out['stock']['available']


@pytest.mark.parametrize('missing_snapshot', ['opening', 'closing', 'outside'])
def test_stock_measure_requires_saved_kl_in_active_window(missing_snapshot):
    column = 'total_closing_stock_kl'
    lm, cm, payload = facts()
    lm, cm = validated_good(lm), validated_good(cm)
    plan = {'rescue': {'outcome_method': OUTCOME_METHOD, 'filter_trend': [], 'filter_outcomes': []}}
    payload['ACTIONPLANS'] = copy.deepcopy(plan)
    old = lm.with_columns(pl.lit(date(2026, 7, 31)).alias('report_date'))
    history = [old.drop(column) if missing_snapshot == 'outside' else old,
               lm.drop(column) if missing_snapshot == 'opening' else lm,
               cm.drop(column) if missing_snapshot == 'closing' else cm]
    result = enrich_payload(payload, history, cm)
    stock = result['SERIES']['measures']['stock']
    assert result['ACTIONPLANS'] == plan
    assert result['SERIES']['facets']  # Legacy root remains populated.
    assert stock['available'] is (missing_snapshot == 'outside')
    if missing_snapshot == 'outside':
        assert selected(stock, '3')['kl']['lm'] == 6
    else:
        assert stock['facets'] == []
        assert stock['reason'] == 'Missing saved columns: ' + column
    assert result['SERIES']['measures']['exposure']['available']
    assert result['SERIES']['measures']['lnd']['available']


def test_missing_stock_bdt_retains_legacy_root_error():
    lm, cm, payload = facts()
    with pytest.raises(pl.exceptions.ColumnNotFoundError, match='total_closing_stock_bdt'):
        enrich_payload(payload, [lm.drop('total_closing_stock_bdt'), cm], cm)


def test_zero_measure_cells_and_remarks_do_not_pollute_facets():
    lm, cm, payload = facts()
    zero = snapshot(date(2026, 9, 30), [
        ('zero', 'North', '1', 'P', 100., 10., '> 10M', 'Good stock', 'unrelated'),
        ('zero-only', 'West', '4', 'P', 100., 10., '> 10M', 'Good stock', 'unrelated only'),
    ]).with_columns(*[pl.lit(0.).alias(c) for c in ('exposure_bdt', 'exposure_kl', 'lnd_fc_bdt', 'lnd_fc_kl')])
    cm = pl.concat([cm, zero], how='vertical_relaxed')
    data = enrich_payload(payload, [lm, cm], cm)['SERIES']
    for name in ('exposure', 'lnd'):
        facets = data['measures'][name]['facets']
        assert not any(row['material'] == '4' for row in facets)
        assert 'unrelated' not in (selected(data['measures'][name], '1')['rem'] or '')
    assert any(row['material'] == '4' for row in data['facets'])


def test_missing_column_before_active_window_does_not_disable_measure():
    lm, cm, payload = facts()
    old = lm.with_columns(pl.lit(date(2026, 7, 31)).alias('report_date')).drop('exposure_kl')
    result = enrich_payload(payload, [old, lm, cm], cm)
    assert result['SERIES']['measures']['exposure']['available'] is True


@pytest.mark.parametrize('column', ['lnd_fc_bdt', 'lnd_fc_kl'])
@pytest.mark.parametrize('outside', [False, True])
def test_missing_lnd_preserves_frozen_action_plan_filters(column, outside):
    lm, cm, payload = facts()
    plan = {'rescue': {'cols': CURRENT_COLS, 'rows': [], 'trend': ['frozen'],
                       'outcomes': {'window': ['Sep']}, 'filter_trend': [{'saved': 'trend'}],
                       'filter_outcomes': [{'saved': 'outcomes'}]}}
    payload['ACTIONPLANS'] = copy.deepcopy(plan)
    if outside:
        old = lm.with_columns(pl.lit(date(2026, 7, 31)).alias('report_date')).drop(column)
        history = [old, lm, cm]
    else:
        history = [lm.drop(column), cm]
    out = enrich_payload(payload, history, cm)
    assert out['ACTIONPLANS'] == plan
    assert out['SERIES']['measures']['lnd']['available'] is outside
    if not outside:
        assert column in out['SERIES']['measures']['lnd']['reason']


def test_legacy_plan_filter_upgrade_reports_missing_saved_lnd():
    lm, cm, payload = facts()
    payload['ACTIONPLANS'] = {'rescue': {'cols': CURRENT_COLS, 'rows': [], 'trend': ['frozen'],
                                         'outcomes': {'window': ['Sep']}}}
    before = copy.deepcopy(payload)
    with pytest.raises(ValueError, match='Cannot upgrade legacy action-plan filters: missing saved columns: lnd_fc_kl'):
        enrich_payload(payload, [lm.drop('lnd_fc_kl'), cm], cm)
    assert payload == before


def test_global_scope_filters_all_measure_facets():
    lm, cm, payload = facts()
    data = enrich_payload(payload, [lm, cm], cm)
    data.update(BATCH=[], STATUS={'facets': [], 'groups': [],
        'total': {'m': []}, 'total_kl': {'m': []}})
    scoped = project(data, {'town': {'mode': 'include', 'values': ['North']}}, cm)
    for measure in scoped['SERIES']['measures'].values():
        assert all(row['town'] == 'North' for row in measure['facets'])
    assert {r['town'] for r in data['SERIES']['measures']['exposure']['facets']} == {'North', 'South'}


@pytest.mark.parametrize('missing', ['lnd_fc_bdt', 'lnd_fc_kl'])
def test_old_valid_wire_upgrades_private_snapshots_once(tmp_path, missing):
    lm, cm, payload = facts()
    payload['NOTACTIONABLES'] = {'cols': COLS}
    data = enrich_payload(payload, [lm, cm], cm)
    plan = {'rescue': {'cols': CURRENT_COLS, 'rows': [], 'trend': ['saved trend'],
                       'outcomes': {'window': ['Sep']}, 'filter_trend': [], 'filter_outcomes': []}}
    data['ACTIONPLANS'] = copy.deepcopy(plan)
    lm = lm.drop(missing)
    data['SERIES']['measure_version'] = 1
    data['SERIES']['measures']['exposure']['facets'] = []  # earlier version-1 projection
    store = Store(tmp_path / 'runs', tmp_path / 'history', start_worker=False)
    run = store.create('Old cache')
    store.update(run['id'], status='ok')
    folder = store.path(run['id'])
    (folder / 'history').mkdir()
    (folder / 'output').mkdir()
    for name, frame in [('prior', lm), ('snapshot', cm)]:
        frame.write_parquet(folder / 'history' / (name + '.parquet'))
        frame.with_columns(pl.lit(1.).alias('exposure_bdt')).write_excel(folder / 'history' / (name + '.xlsx'))
    cm.write_parquet(folder / 'output' / 'inferred_report.parquet')
    frozen = {p: p.read_bytes() for p in folder.rglob('*') if p.suffix in {'.xlsx', '.parquet'}}
    path = folder / 'data.json'
    path.write_text(json.dumps(data))
    cache = write_wire_cache(data, path, folder / 'wire')
    manifest = cache / 'manifest.json'
    old = json.loads(manifest.read_text())
    old['version'] = 2
    manifest.write_text(json.dumps(old))
    from server.app import WirePreparer

    with running_server(store) as port, patch.object(
        WirePreparer, '_run_worker', autospec=True, wraps=WirePreparer._run_worker,
    ) as worker:
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=30)
        try:
            for _ in range(2):
                connection.request('GET', '/?run=' + run['id'])
                response = connection.getresponse()
                response.read()
                assert response.status == 200
                connection.request('GET', f'/api/runs/{run["id"]}/data/overview')
                ov = connection.getresponse()
                ov.read()
                assert ov.status == 200
        finally:
            connection.close()
        assert worker.call_count == 1
    upgraded = json.loads(path.read_text())
    assert upgraded['SERIES']['measure_version'] == 5
    assert upgraded['SERIES']['categories'] == CATEGORIES
    assert set(upgraded['SERIES']['measures']) == {'stock', 'exposure', 'lnd'}
    assert upgraded['SERIES']['measures']['lnd']['available'] is False
    assert missing in upgraded['SERIES']['measures']['lnd']['reason']
    page = upgraded['ACTIONPLANS']['rescue']
    assert page['rows'] == plan['rescue']['rows']
    assert page['outcomes_unavailable']
    assert page['trend'] == []
    assert selected(upgraded['SERIES']['measures']['exposure'], '1')['lm'] == 70
    assert all(p.read_bytes() == content for p, content in frozen.items())

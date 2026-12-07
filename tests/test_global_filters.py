"""Global scope reaches frozen reports, saved history and lazy evolution APIs."""
import copy
import gzip
import http.client
import json

import polars as pl
import pytest

from server import global_filters as gf
from server import storage
from server.app import make_server
from server.runs import RunError, Store
from src import evolution
from src.brand_status import aggregate
from src.brand_status import normalise as status_normalise
from src.movement import normalise
from tests.test_evolution import history_rows, opening
from tests.test_filter_data import running_server
from ui.filter_data import enrich_payload
from ui.global_filter_data import _cohorts, project
from ui.movement_data import payload as movement_payload
from ui.status_data import payload as status_payload
from ui.status_data import with_categories


def rule(mode, *values):
    return {'mode': mode, 'values': list(values)}


@pytest.fixture
def dashboard():
    history = history_rows().with_columns(pl.lit('101').alias('parent_material_code'))
    frames = [f for _, f in history.group_by('report_date', maintain_order=True)]
    current = frames[-1]
    series = movement_payload(pl.concat([normalise(f) for f in frames]))
    months = sorted(history['report_date'].unique().to_list())
    months = [d.replace(day=1) for d in months]
    status = status_payload(aggregate(status_normalise(history)), months)
    status['total_kl'] = status_payload(aggregate(status_normalise(history, 'kl')), months)['total']
    status = with_categories(status, frames)
    series['doh'] = {'date': '2026-08-28', 'pairs': [
        {'t': 'Dhaka', 'b': 'Brand A', 'p': '101', 'rate': 2., 'stock': {'3M - 6M': 6.}},
        {'t': 'Dhaka', 'b': 'Brand B', 'p': '101', 'rate': 8., 'stock': {'3M - 6M': 24.}},
        {'t': 'Sylhet', 'b': 'Brand A', 'p': '101', 'rate': 4., 'stock': {'3M - 6M': 12.}}],
        'audit': {'traces': [{'t': 'Dhaka', 'p': '101'}, {'t': 'Sylhet', 'p': '101'}]}}
    cols = ['town', 'brand', 'material', 'cs']
    rows = [[r['Town'], r['Brand Name'], r['Material Code'], 1.] for r in current.iter_rows(named=True)]
    payload = {'BATCH': current.head(1).to_dicts(), 'SERIES': series, 'STATUS': status,
               'MEASURES': {'total_closing_stock_bdt': current['total_closing_stock_bdt'].sum()},
               'ACTIONPLANS': {'rescue': {'page': {'key': 'rescue'}, 'cols': cols, 'rows': rows,
                    'trend': [{'date': '2026-08-28', 'm': 'Aug', 'batches': 3,
                               'lm': {'bdt': 4550., 'kl': 45.5}, 'cm': {'bdt': 4200., 'kl': 42.}}],
                    'outcomes': {'window': ['Jul', 'Aug'], 'rows': []}}},
               'NOTACTIONABLES': {'cols': cols, 'months': [{'date': str(d), 'rows': rows} for d in months]},
               'SALESPUSH': {'cols': ['town', 'brand', 'code'], 'rows': [r[:3] for r in rows]},
               'TRANSFER': {'scols': ['town', 'brand', 'code', 'sug', 'before', 'after', 'checked', 'rej'],
                            'src': [['Dhaka', 'Brand A', '1001', [['Sylhet', 1., 0, 0, 0, 0, 0, 0, 0, 0, .5]], 2., 1.5, 1, {}]]}}
    return enrich_payload(payload, frames, current), current, history


def test_exact_material_scope_reaches_all_views_and_preserves_frozen_inputs(dashboard):
    original, current, _ = dashboard
    before = copy.deepcopy(original)
    scoped = project(original, {'material': rule('include', '1002')}, current)
    assert original == before
    # The selected row was outside the old batch cap, but remains available globally.
    assert scoped['BATCH'][0]['Material Code'] == '1002'
    assert len(scoped['BATCH']) == 1
    assert scoped['MEASURES']['total_closing_stock_bdt'] == 1200.
    assert {r['material'] for r in scoped['STATUS']['facets']} == {'1002'}
    assert scoped['STATUS']['total']['m'][-1][0][0] == 1200.
    assert scoped['STATUS']['total_kl']['m'][-1][0][0] == 12.
    assert scoped['STATUS']['total']['kids'][0]['name'] == 'Sylhet'
    assert {r['material'] for r in scoped['SERIES']['facets']} == {'1002'}
    assert scoped['SERIES']['total'][-1][0]['o'] == 1200.
    assert scoped['SERIES']['doh']['pairs'] == [{'t': 'Sylhet', 'b': 'Brand A', 'p': '101', 'rate': 4., 'stock': {'6M - 10M': 0., '3M - 6M': 12.}}]
    page = scoped['ACTIONPLANS']['rescue']
    assert page['rows'] == [['Sylhet', 'Brand A', '1002', 1.]]
    assert page['trend'][0]['batches'] == 1
    assert page['trend'][0]['cm']['bdt'] == 600.  # LND cohort, not stock
    assert scoped['SALESPUSH']['rows'] == [['Sylhet', 'Brand A', '1002']]
    assert scoped['TRANSFER']['src'] == []
    assert all(m['rows'] == page['rows'] for m in scoped['NOTACTIONABLES']['months'])


def test_intersection_exclusion_and_empty_scope_keep_calendar_and_zero_totals(dashboard):
    payload, current, _ = dashboard
    scoped = project(payload, {'town': rule('exclude', 'Sylhet'), 'brand': rule('include', 'Brand A')}, current)
    assert [r['Material Code'] for r in scoped['BATCH']] == ['1001']
    assert scoped['TRANSFER']['src'][0][3] == []  # No excluded receiving town leaks.
    assert scoped['TRANSFER']['src'][0][5] == 2.
    empty = project(payload, {'material': rule('include')}, current)
    assert empty['BATCH'] == []
    assert empty['STATUS']['labels'] == payload['STATUS']['labels']
    assert empty['STATUS']['total']['kids'] == []
    assert empty['STATUS']['total']['id'] == 'total'
    assert all(month == [[0., 0., 0.]] * len(payload['STATUS']['groups'])
               for month in empty['STATUS']['total']['m'])
    with_gap = copy.deepcopy(payload)
    with_gap['STATUS']['total']['m'][1] = None
    for facet in with_gap['STATUS']['facets']:
        facet['m'][1] = None
    assert project(with_gap, {'material': rule('include')}, current)['STATUS']['total']['m'][1] is None
    assert empty['SERIES']['dates'] == payload['SERIES']['dates']
    assert empty['SERIES']['total'] == [None] * len(payload['SERIES']['labels'])
    assert empty['MEASURES']['total_closing_stock_bdt'] == 0
    assert empty['ACTIONPLANS']['rescue']['trend'][0]['batches'] == 0
    assert len(empty['NOTACTIONABLES']['months']) == 3
    assert project(payload, {}, current) is payload


def test_scoped_coverage_excludes_national_conflicts_and_keeps_empty_months(dashboard):
    payload, current, _ = dashboard
    # Synthetic diagnostics are independent of display amounts: a missing value
    # must not be manufactured from the known amount in the other unit.
    payload['STATUS']['reporting_schema'] = 2
    slots = len(payload['STATUS']['labels'])
    for facet in payload['STATUS']['facets']:
        chosen = facet['material'] == '1002'
        facet['coverage'] = [{
            'rows': 1, 'conflict_rows': int(not chosen), 'unclassified_rows': 0,
            'unknown_status_rows': 0, 'incomplete_input_rows': int(chosen),
            'units': {unit: {'known_rows': int(unit == 'kl'), 'missing_rows': int(unit == 'bdt'),
                             'known_total': 2 if unit == 'kl' else 0,
                             'conflict_known_total': 0, 'unclassified_known_total': 0}
                      for unit in ('bdt', 'kl')},
        } for _ in range(slots)]
    before = copy.deepcopy(payload)
    result = project(payload, {'material': rule('include', '1002')}, current)
    assert payload == before
    expected_rows = sum(r['material'] == '1002' for r in payload['STATUS']['facets'])
    for month in result['STATUS']['coverage']:
        assert month['rows'] == expected_rows
        assert month['conflict_rows'] == 0
        assert month['incomplete_input_rows'] == expected_rows
        assert month['units']['bdt']['missing_rows'] == expected_rows
        assert month['units']['kl']['known_total'] == 2 * expected_rows
    empty = project(payload, {'material': rule('include')}, current)
    assert all(m['rows'] == m['units']['bdt']['missing_rows'] == 0 for m in empty['STATUS']['coverage'])
    payload['STATUS']['total']['m'][0] = None
    assert project(payload, {'material': rule('include')}, current)['STATUS']['coverage'][0] is None
    assert payload['STATUS']['facets'] == before['STATUS']['facets']


def test_planned_subset_aggregation_does_not_turn_missing_amounts_into_zero():
    def observation(planned_rows, amount):
        return {'c': 'Sales push', 'n': 1,
                'lm': {'bdt': None, 'kl': 2.}, 'cm': {'bdt': None, 'kl': 1.},
                'planned': {'rows': planned_rows,
                            'lm': {'bdt': amount, 'kl': planned_rows * 2.},
                            'cm': {'bdt': amount, 'kl': planned_rows * 1.},
                            'increase': {'bdt': amount, 'kl': 0.}},
                'coverage': {'rows': 1, 'planned_rows': planned_rows,
                             'planned_lm_missing': {'bdt': planned_rows, 'kl': 0}}}
    for observations in ([observation(0, 0.), observation(1, None)],
                         [observation(1, None), observation(0, 0.)]):
        result = _cohorts(observations, ('c',), 'n')[0]
        assert result['planned']['rows'] == 1
        assert result['planned']['lm']['bdt'] is None
        assert result['planned']['cm']['bdt'] is None
        assert result['planned']['lm']['kl'] == 2.
        assert result['coverage']['planned_lm_missing']['bdt'] == 1
        assert result['lm']['bdt'] is None
    empty = _cohorts([observation(0, 0.)], ('c',), 'n')[0]
    assert empty['planned']['rows'] == 0
    assert empty['planned']['lm']['bdt'] == 0.


def test_validation_catalog_and_global_local_intersection(dashboard):
    _, _, history = dashboard
    catalog = gf.catalog([history])
    assert catalog['material'][0] == {'value': '1001', 'label': 'Pack a · 1001'}
    assert gf.normalise({'town': rule('exclude'), 'brand': rule('include', ' Brand A ', 'Brand A')}) == {'brand': rule('include', 'Brand A')}
    for bad in ([], {'parent': rule('include', '101')}, {'town': {'mode': 'other', 'values': []}}, {'brand': rule('include', 42)}):
        with pytest.raises(RunError):
            gf.normalise(bad)
    available = {'town': ['Dhaka', 'Sylhet'], 'brand': ['Brand A', 'Brand B'], 'material': ['1001', '1002']}
    assert gf.intersect({'town': ['Sylhet'], 'parent': ['101']}, {'town': rule('exclude', 'Sylhet')}, available) == {'town': [], 'parent': ['101']}
    assert gf.intersect({}, {'material': rule('include', 'missing')}, available) == {'material': []}


def request(port, method, path, body=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        conn.request(method, path, json.dumps(body) if body is not None else None,
                     {'Content-Type': 'application/json'} if body is not None else {})
        response = conn.getresponse()
        raw = response.read()
        if response.getheader('Content-Encoding') == 'gzip':
            raw = gzip.decompress(raw)
        return response.status, json.loads(raw)
    finally:
        conn.close()


def test_persistence_and_evolution_routes_cannot_broaden_global_scope(tmp_path, monkeypatch, dashboard):
    _, _, history = dashboard
    monkeypatch.setenv('FSNE_SETTINGS_PATH', str(tmp_path / 'settings.json'))
    storage.save_settings('previous-runs', 'previous-history')
    store = Store(tmp_path / 'runs', tmp_path / 'history', start_worker=False)
    try:
        run = store.create('Saved')
        folder = store.path(run['id'])
        (folder / 'history').mkdir()
        (folder / 'output').mkdir()
        history.write_excel(folder / 'history/snapshots.xlsx')
        history.filter(pl.col('report_date') == history['report_date'].max()).write_parquet(folder / 'output/inferred_report.parquet')
        filters = {'town': rule('exclude', 'Sylhet'), 'brand': rule('include', 'Brand A')}
        with running_server(store) as port:
            assert request(port, 'POST', '/fsne/api/global-filters', filters) == (200, {'filters': filters})
            storage.save_settings('new-runs', None)
            assert storage.load_global_filters() == filters
            assert storage.load_settings() == {'runs_dir': 'new-runs'}
            status, data = request(port, 'GET', f'/api/global-filters?run={run["id"]}')
            assert status == 200 and data['filters'] == filters
            assert len(data['options']['town']) == 2  # Catalog remains available for editing.
            assert 'quick' not in data['options']
            status, counted = request(port, 'GET', f'/api/global-filters?run={run["id"]}&quick=1')
            assert status == 200
            facts = counted['options']['quick']
            assert facts['noun'] == 'saved rows'
            assert sum(row[-1] for row in facts['rows']) == history.height + 3
            assert {row[0] for row in facts['rows']} == {'Dhaka', 'Sylhet'}
            base = f'/api/runs/{run["id"]}/evolution/'
            status, data = request(port, 'GET', base + 'exposure')
            assert status == 200 and opening(data, 3) == 600.
            status, data = request(port, 'GET', base + 'exposure?town=Sylhet')
            assert status == 200 and opening(data, 3) == 0
            status, data = request(port, 'GET', base + 'filters')
            assert status == 200 and data['town'] == ['Dhaka'] and data['brand'] == ['Brand A']
            status, counted = request(port, 'GET', base + 'filters?quick=1&as_of=2026-07-28')
            assert status == 200
            facts = counted['quick']
            assert facts['rows'] and all(row[0] == 'Dhaka' and row[3] == 'Brand A' for row in facts['rows'])
            status, _ = request(port, 'POST', '/api/global-filters', {'bad': {}})
            assert status == 400 and storage.load_global_filters() == filters
            assert request(port, 'POST', '/api/global-filters', {}) == (200, {'filters': {}})
            assert storage.load_settings() == {'runs_dir': 'new-runs'}
        # A new server instance uses the same persisted preference.
        storage.save_global_filters(filters)
        server = make_server(store, port=0)
        server.server_close()
        assert storage.load_global_filters() == filters
    finally:
        store.close()


def test_empty_evolution_scope_is_cached_separately_from_all_data(tmp_path, dashboard):
    _, _, history = dashboard
    history.write_excel(tmp_path / 'snapshots.xlsx')
    paths = []
    for filters in ({}, {'material': []}):
        with evolution.cached_artifact(tmp_path, None, tmp_path / 'graphs', 'exposure', 'bdt', filters) as path:
            data = json.loads(gzip.decompress(path.read_bytes()))
            paths.append(path)
            assert opening(data, 3) == (4200. if not filters else 0)
    assert paths[0] != paths[1]

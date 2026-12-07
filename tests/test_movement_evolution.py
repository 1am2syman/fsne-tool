"""Movement's raw saved status bounds must survive every evolution consumer."""
import datetime as dt
import gzip
import json

import polars as pl
import pytest

from src import evolution as evo
from tests.test_evolution import opening


@pytest.fixture
def history():
    rows = []
    for month in (6, 7):
        for i, status in enumerate(['Actionable - A', 'Actionable - B', None, 'Good stock', 'RSL>10M_Good stock']):
            rows.append({'report_date': dt.date(2026, month, 28), 'batch_index': str(i),
                         'Brand Name': 'Brand', 'Town': None if i == 0 else 'Town',
                         'parent_material_code': '' if i == 0 else 'P', 'Material Code': str(100 + i),
                         'material_desc': 'Pack', 'rsl_group': '3M - 6M',
                         'mitigation_status': status, 'action_plan': 'Sales push',
                         'total_closing_stock_bdt': (i + 1) * 100., 'total_closing_stock_kl': (i + 1) * 10.,
                         'exposure_bdt': (i + 1) * 100., 'exposure_kl': (i + 1) * 10.,
                         'lnd_fc_bdt': (i + 1) * 50., 'lnd_fc_kl': (i + 1) * 5.})
    return pl.DataFrame(rows)


def test_raw_status_category_intersection_blank_and_parent_fallback(history):
    prep = evo.Prepared(evo._normalise(history), None)
    assert set(prep.scoped({'mitigation': ['Actionable - A']}).frame['status']) == {'Actionable - A'}
    assert prep.scoped({'mitigation': ['Actionable - A'], 'category': ['Non actionable']}).frame.is_empty()
    assert set(prep.scoped({'mitigation': ['']}).frame['material_code']) == {'102'}
    assert set(prep.scoped({'town': [''], 'parent': ['100']}).frame['material_code']) == {'100'}
    assert prep.scoped({'category': ['Good stock']}).frame.is_empty()
    assert set(prep.scoped({'category': ['Classification conflict']}).frame['status']) == {'Good stock', 'RSL>10M_Good stock'}
    assert set(prep.scoped({'category': ['Classification conflict'], 'mitigation': ['Good stock']}).frame['status']) == {'Good stock'}
    assert evo._filter_catalog(prep)['mitigation'] == ['', 'Actionable - A', 'Actionable - B', 'Good stock', 'RSL>10M_Good stock']


def test_raw_brand_identity_survives_catalog_graph_and_selected_facts(history, tmp_path, monkeypatch):
    history = history.with_columns(
        pl.when(pl.col('batch_index') == '0').then(pl.lit(' Brand '))
        .otherwise(pl.lit('Brand')).alias('Brand Name')
    )
    history.write_excel(tmp_path / 'history.xlsx')
    monkeypatch.setenv('FSNE_CACHE_DIR', str(tmp_path / 'parsed'))
    out = tmp_path / 'graphs'
    assert evo.filter_options(tmp_path, None, out)['brand'] == [' Brand ', 'Brand']
    paths = []
    for brand, expected, codes in [(' Brand ', 100, {'100'}), ('Brand', 1400, {'101', '102', '103', '104'})]:
        scope = {'brand': [brand]}
        catalog = evo.filter_options(tmp_path, None, out, scope)
        assert catalog['brand'] == [brand]
        with evo.cached_artifact(tmp_path, None, out, 'rsl', 'bdt', scope) as path:
            paths.append(path)
            payload = json.loads(gzip.decompress(path.read_bytes()))
            assert payload['filters'] == scope
            assert opening(payload, 2) == expected
        selector = [{'node': 'category:M2:rsl:3M–6M'}]
        facts = evo.query_selected_facts(tmp_path, None, 'rsl', 'bdt', scope, selector)
        assert {row['material_code'] for row in facts['rows']} == codes
    assert paths[0] != paths[1]


def test_status_is_evaluated_per_snapshot_for_all_measures(history):
    history = history.with_columns(
        pl.when((pl.col('batch_index') == '0') & (pl.col('report_date') == dt.date(2026, 6, 28)))
        .then(pl.lit('Actionable - B')).otherwise(pl.col('mitigation_status')).alias('mitigation_status')
    )
    prep = evo.Prepared(evo._normalise(history), None).scoped({'mitigation': ['Actionable - A']})
    for lens, unit, expected in [('rsl', 'bdt', 100), ('rsl', 'kl', 10000),
                                  ('exposure', 'bdt', 100), ('lnd', 'bdt', 50)]:
        graph = evo.build_lens(prep, evo.LENS_BY_ID[lens], unit)
        assert opening(graph, 1) == 0
        assert opening(graph, 2) == expected
    conflict = evo.Prepared(evo._normalise(history), None).scoped({'category': ['Classification conflict']})
    for lens, expected in [('rsl', 900), ('exposure', 900), ('lnd', 450)]:
        assert opening(evo.build_lens(conflict, evo.LENS_BY_ID[lens], 'bdt'), 2) == expected


def test_graph_drill_facts_and_cache_keep_exact_status(history, tmp_path, monkeypatch):
    history.write_excel(tmp_path / 'history.xlsx')
    monkeypatch.setenv('FSNE_CACHE_DIR', str(tmp_path / 'parsed'))
    out = tmp_path / 'graphs'
    paths = {}
    for status, expected in [('Actionable - A', 100), ('Actionable - B', 200), ('', 300)]:
        scope = {'mitigation': [status]}
        with evo.cached_artifact(tmp_path, None, out, 'rsl', 'bdt', scope) as path:
            paths[status] = path
            payload = json.loads(gzip.decompress(path.read_bytes()))
            assert opening(payload, 2) == expected
            assert payload['filters'] == scope
        selector = [{'node': 'category:M2:rsl:3M–6M'}]
        with evo.cached_artifact(tmp_path, None, out, 'rsl', 'bdt', scope, selection_path=selector) as path:
            payload = json.loads(gzip.decompress(path.read_bytes()))
            assert payload['anchor_filters'] == scope
            assert payload['selection']['value'] == expected
        facts = evo.query_selected_facts(tmp_path, None, 'rsl', 'bdt', scope, selector)
        assert {row['material_code'] for row in facts['rows']} == {str(100 + expected // 100 - 1)}
    assert len(set(paths.values())) == 3
    with pytest.raises(evo.InvalidFilter, match='mitigation'), evo.cached_artifact(
        tmp_path, None, out, 'rsl', 'bdt', {'mitigation': ['Actionable - C']}
    ):
        pass

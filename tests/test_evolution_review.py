"""Independent-review regressions for exact scope, eligibility and saved sources."""
import datetime as dt
import math

import polars as pl
import pytest

from src import evolution as evo
from src.movement import read_reports
from tests.test_evolution_fixes import prepared, stock, total
from ui.status_data import build_payload


def anchor_rows(result):
    return [row for row in result['rows'] if row['j'] == result['snapshotIndex']]


@pytest.mark.parametrize('unit', ['bdt', 'kl'])
@pytest.mark.parametrize('band', [False, True])
def test_category_scope_entry_retains_anchor_and_report_boundary(unit, band):
    prep = prepared([stock(6, status='Good stock'), stock(7), stock(8)])
    step = {'source': 'outcome:M1:scope_entry', 'target': 'month:M2'} if band else {'node': 'outcome:M1:scope_entry'}
    facts = evo.selected_facts(prep, evo.LENS_BY_ID['stock'], unit, {'category': ['Actionable']}, [step])
    assert facts['snapshot'] == '2026-07-28'
    assert sum(row['total_closing_stock_bdt'] for row in anchor_rows(facts)) == 1000
    assert {row['category'] for row in facts['rows']} == {'Actionable'}
    assert not any(row['j'] == 0 for row in facts['rows'])
    graph = evo.build_selection_path(prep, evo.LENS_BY_ID['stock'], unit, {'category': ['Actionable']}, [step]) if band else None
    if graph:
        assert total(graph, 2) == (1000 if unit == 'bdt' else 10000)


@pytest.mark.parametrize('unit', ['bdt', 'kl'])
@pytest.mark.parametrize('lens', ['exposure', 'lnd', 'cohort'])
@pytest.mark.parametrize('selector', ['month:M1', 'outcome:M1:resolved'])
def test_hub_and_exit_eligibility_preserves_all_saved_measures(unit, lens, selector):
    # Separate physical rows share one batch; eligibility must not be pooled away.
    rows = [stock(m, amount=400, status='Good stock', rsl='>10M') for m in (6, 7)]
    rows += [stock(6, amount=600, rsl='>10M'), stock(7, amount=300, rsl='3M–6M')]
    prep = prepared(rows)
    facts = evo.selected_facts(prep, evo.LENS_BY_ID[lens], unit, {}, [{'node': selector}])
    selected = anchor_rows(facts)
    expected_categories = {'Actionable'} if lens == 'cohort' else {'Actionable', 'Classification conflict'}
    assert selected and {row['category'] for row in selected} == expected_categories
    opening = 600 if lens == 'cohort' else 1000
    fraction = 1 if selector.startswith('month:') else 300 / opening
    for measure, amount in [('total_closing_stock', opening), ('exposure', opening / 2), ('lnd_fc', opening / 4)]:
        assert math.isclose(sum(row[measure + '_bdt'] for row in selected), amount * fraction)
        assert math.isclose(sum(row[measure + '_kl'] for row in selected), amount * fraction / 100)


@pytest.mark.parametrize('unit', ['bdt', 'kl'])
def test_hidden_hubs_added_and_exit_nodes_keep_visible_rows(unit):
    prep = prepared([stock(6, amount=400, rsl='>10M'), stock(6, amount=600, rsl='3M–6M'),
                     stock(7, amount=800, rsl='>10M'), stock(7, amount=1200, rsl='3M–6M'),
                     stock(8, amount=400, rsl='>10M'), stock(8, amount=600, rsl='3M–6M')])
    for node, amount in [('month:M1', 600), ('outcome:M1:added', 600), ('outcome:M2:sales_unavailable', 600)]:
        facts = evo.selected_facts(prep, evo.LENS_BY_ID['rsl'], unit, {}, [{'node': node, 'hide10': True}])
        rows = anchor_rows(facts)
        assert {row['rsl'] for row in rows} == {'3M–6M'}
        assert math.isclose(sum(row['total_closing_stock_bdt'] for row in rows), amount)
        assert facts['selection']['value'] == amount * (1 if unit == 'bdt' else 10)


@pytest.mark.parametrize('unit', ['bdt', 'kl'])
def test_category_scope_entry_and_mixed_carry_use_one_population(unit):
    prep = prepared([stock(6), stock(7, amount=600), stock(7, amount=400, status='Good stock')])
    path = [{'source': 'category:M1:sales_push', 'target': 'month:M2'}]
    filters = {'category': ['Actionable']}
    facts = evo.selected_facts(prep, evo.LENS_BY_ID['stock'], unit, filters, path)
    rows = anchor_rows(facts)
    assert facts['snapshot'] == '2026-07-28'
    assert {row['category'] for row in rows} == {'Actionable'}
    for metric, amount in [('total_closing_stock', 600), ('exposure', 300), ('lnd_fc', 150)]:
        assert math.isclose(sum(row[metric + '_bdt'] for row in rows), amount)
        assert math.isclose(sum(row[metric + '_kl'] for row in rows), amount / 100)
    graph = evo.build_selection_path(prep, evo.LENS_BY_ID['stock'], unit, filters, path)
    assert total(graph, 2) == 600 * (1 if unit == 'bdt' else 10)


@pytest.mark.parametrize('saved_date', ['06/28/2026', '28-Jun-2026', 46201])
def test_duplicate_shared_sources_preserve_supported_dates(tmp_path, monkeypatch, saved_date):
    history = tmp_path / 'history'
    history.mkdir()
    monkeypatch.setenv('FSNE_CACHE_DIR', str(tmp_path / 'parsed'))
    frame = pl.DataFrame([stock(report_date=saved_date)])
    for name in ('one', 'two'):
        frame.write_excel(history / (name + '.xlsx'))
        frame.write_parquet(history / (name + '.parquet'))
    assert evo.load_history(history)['total_closing_stock_bdt'].sum() == 1000
    assert read_reports(history)['total_closing_stock_bdt'].sum() == 1000
    payload = build_payload(history, [dt.date(2026, 6, 1)])
    assert sum(cell[0] for cell in payload['total']['m'][0]) == 1000


def test_duplicate_snapshots_agree_across_saved_report_consumers(tmp_path, monkeypatch):
    history = tmp_path / 'history'
    history.mkdir()
    monkeypatch.setenv('FSNE_CACHE_DIR', str(tmp_path / 'parsed'))
    # Repeated physical rows are valid within a snapshot and must both survive.
    frame = pl.DataFrame([stock(amount=400), stock(amount=600)])
    for name in ('one', 'two'):
        frame.write_excel(history / (name + '.xlsx'))
        frame.write_parquet(history / (name + '.parquet'))
    months = [dt.date(2026, 6, 1)]
    assert evo.load_history(history)['total_closing_stock_bdt'].sum() == 1000
    assert read_reports(history)['total_closing_stock_bdt'].sum() == 1000
    payload = build_payload(history, months)
    assert sum(cell[0] for cell in payload['total']['m'][0]) == 1000
    frame.with_columns(pl.col('total_closing_stock_bdt') * 2).write_parquet(history / 'two.parquet')
    for load in (lambda: evo.load_history(history), lambda: read_reports(history), lambda: build_payload(history, months)):
        with pytest.raises(ValueError, match='Conflicting saved reports'):
            load()

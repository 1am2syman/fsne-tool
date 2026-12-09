"""Reporting reconciliation on immutable amounts, independently of chart cutoffs."""
import datetime as dt
import json

import polars as pl
import pytest

from src import brand_status
from src import evolution as evo
from src.classification import report_category
from tests.test_evolution_fixes import prepared, stock
from ui.status_data import build_payload, finalize_snapshot, with_categories


@pytest.mark.parametrize('unit', ['bdt', 'kl'])
@pytest.mark.parametrize('lens', ['exposure', 'lnd'])
def test_all_categories_reconcile_facts_and_graph(unit, lens):
    labels = ['Actionable', 'Not actionable', 'Incorrect Stock', 'Good stock', '', 'unknown']
    frame = pl.DataFrame([stock(batch=f'b{i}', status=label, amount=1000 + 100 * i)
                          for i, label in enumerate(labels)])
    prep = prepared(frame.to_dicts())
    graph = evo.build_lens(prep, evo.LENS_BY_ID[lens], unit)
    column = f"{evo.LENS_BY_ID[lens]['base']}_{unit}"
    expected = frame[column].sum()
    assert graph['months'][0]['known_total'] == pytest.approx(expected * evo.UNITS[unit]['scale'])
    assert set(prep.frame['category']) == set(frame.select(report_category(frame))['category'])
    assert 'classification_conflict' in {n.get('category') for n in graph['nodes']}
    assert 'good_stock' not in {n.get('category') for n in graph['nodes']}
    facts = evo.selected_facts(prep, evo.LENS_BY_ID[lens], unit, {}, [{'node': 'month:M1'}])
    assert sum(row[column] for row in facts['rows']) == pytest.approx(expected)
    assert brand_status.aggregate(brand_status.normalise(frame, unit))[lens if lens == 'exposure' else 'lnd'].sum() == pytest.approx(expected)
    assert graph['coverage']['conflict_rows'] == 1
    assert graph['coverage']['unclassified_rows'] == 2
    json.dumps(graph, allow_nan=False)


@pytest.mark.parametrize('unit', ['bdt', 'kl'])
@pytest.mark.parametrize('lens', ['exposure', 'lnd'])
def test_classification_only_transfer_and_filtered_scope(unit, lens):
    prep = prepared([stock(m, status=s) for m, s in [(6, 'Actionable'), (7, 'Good stock'), (8, 'Actionable')]])
    definition = evo.LENS_BY_ID[lens]
    graph = evo.build_lens(prep, definition, unit)
    assert len({month['known_total'] for month in graph['months']}) == 1
    assert not any(n['kind'] in ('added', 'resolved', 'scope_entry', 'scope_exit') for n in graph['nodes'])
    assert any(t['source'].endswith('sales_push') and t['target'].endswith('classification_conflict') for t in graph['transitions'])
    filtered = evo.build_lens(prep.scoped({'category': ['Actionable']}), definition, unit)
    assert any(n['kind'] == 'scope_exit' for n in filtered['nodes'])
    assert not any(n['kind'] == 'resolved' for n in filtered['nodes'])
    facts = evo.selected_facts(prep, definition, unit, {'category': ['Classification conflict']},
                               [{'node': 'category:M2:classification_conflict'}])
    assert {r['category'] for r in facts['rows']} == {'Classification conflict'}
    selected = evo.build_selection_path(prep, definition, unit, {}, [{'node': 'category:M2:classification_conflict'}])
    assert selected['months'][1]['known_total'] == graph['months'][1]['known_total']


@pytest.mark.parametrize('unit', ['bdt', 'kl'])
def test_unknown_return_keeps_risk(unit):
    prep = prepared([stock(6), stock(7, status='mystery'), stock(8, status=None)])
    graph = evo.build_lens(prep, evo.LENS_BY_ID['exposure'], unit)
    assert len({month['known_total'] for month in graph['months']}) == 1
    assert not any(n['kind'] in ('added', 'resolved') for n in graph['nodes'])
    facts = evo.selected_facts(prep, evo.LENS_BY_ID['exposure'], unit, {}, [{'node': 'category:M2:unclassified'}])
    assert {r['category'] for r in facts['rows'] if r['j'] == 1} == {'Unclassified'}


def test_independent_units_missing_coverage_and_valid_good():
    frame = pl.DataFrame([
        stock(batch='rounded', status='Good stock', exposure_bdt=0.1, exposure_kl=0, lnd_fc_bdt=0, lnd_fc_kl=0),
        stock(batch='missing-bdt', status='Good stock', exposure_bdt=None, exposure_kl=2),
        stock(batch='missing-kl', exposure_bdt=3, exposure_kl=None),
        stock(batch='safe', status='Good stock', exposure_bdt=0, exposure_kl=0, lnd_fc_bdt=0, lnd_fc_kl=0),
    ])
    prep = prepared(frame.to_dicts())
    assert prep.frame.filter(pl.col('batch') == 'safe')['mit'][0] == 'good_stock'
    for unit, expected in [('bdt', 3.1), ('kl', 2)]:
        graph = evo.build_lens(prep, evo.LENS_BY_ID['exposure'], unit)
        assert graph['months'][0]['known_total'] == pytest.approx(expected * evo.UNITS[unit]['scale'])
        assert graph['months'][0]['coverage']['units'][unit]['missing_rows'] == 1
        assert graph['coverage']['conflict_rows'] == 2
        assert graph['coverage']['units'][unit]['known_total'] == pytest.approx(expected)
        json.dumps(graph, allow_nan=False)
    stock_graph = evo.build_lens(prep, evo.LENS_BY_ID['stock'], 'bdt')
    assert any(n.get('category') == 'good_stock' for n in stock_graph['nodes'])


@pytest.mark.parametrize('unit,amount', [('bdt', 1e-12), ('kl', 1e-12)])
def test_tiny_values_count_before_renderer_threshold_and_selection(unit, amount):
    rows = [stock(batch=f'tiny{i}', status='Good stock', exposure_bdt=0, exposure_kl=0,
                  lnd_fc_bdt=0, lnd_fc_kl=0) for i in range(100)]
    for row in rows:
        row[f'exposure_{unit}'] = amount
    prep = prepared(rows)
    graph = evo.build_lens(prep, evo.LENS_BY_ID['exposure'], unit)
    expected = amount * 100 * evo.UNITS[unit]['scale']
    assert graph['months'][0]['known_total'] == pytest.approx(expected, rel=1e-12, abs=0)
    assert graph['coverage']['conflict_rows'] == 100
    assert graph['links'] == []
    assert graph['hidden_flow']['M1'] == pytest.approx(expected, rel=1e-12, abs=0)
    facts = evo.selected_facts(prep, evo.LENS_BY_ID['exposure'], unit, {}, [{'node': 'month:M1'}])
    assert facts['selection']['value'] == pytest.approx(expected, rel=1e-12, abs=0)
    assert len(facts['rows']) == 100


def test_cohort_definition_retains_original_exclusion_and_entry_tracking():
    rows = [stock(m, batch='entry', rsl=rsl) for m, rsl in [(6, '>10M'), (7, '3M–6M')]]
    rows += [stock(m, batch='conflict', status='Good stock', rsl='>10M') for m in (6, 7)]
    rows += [stock(m, batch='unknown', status='unknown', rsl='>10M') for m in (6, 7)]
    prep = prepared(rows)
    graph = evo.build_lens(prep, evo.LENS_BY_ID['cohort'], 'bdt')
    assert [m['known_total'] for m in graph['months']] == [500, 500]
    assert graph['excluded'] == [{'good': 500, 'unclassified': 500, 'outside': 0}] * 2
    assert not any(n['kind'] == 'resolved' for n in graph['nodes'])


def test_status_legacy_read_uses_accepted_snapshot_not_overlay(tmp_path):
    raw = pl.DataFrame([stock(status='Good stock', exposure_bdt=17, exposure_kl=0), stock(batch='unknown', status='', exposure_bdt=None)])
    raw.write_parquet(tmp_path / 'snapshot.parquet')
    raw.write_excel(tmp_path / 'snapshot.xlsx')
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    overlay = raw.with_columns(pl.lit(999.0).alias('exposure_bdt'), pl.lit(12.0).alias('exposure_kl'))
    status = build_payload(tmp_path, [dt.date(2026, 6, 1)], current=overlay)
    assert sum(c[1] for c in status['total']['m'][0]) == 17
    assert sum(c[1] for c in status['total_kl']['m'][0]) == 5
    assert sum(sum(c[1] for c in f['m'][0]) for f in status['facets']) == 17
    assert status['coverage'][0]['units']['bdt']['missing_rows'] == 1
    assert status['coverage'][0]['conflict_rows'] == 1
    upgraded = with_categories({**status, 'total': {'m': [[[1, 999, 2]]]}}, [raw], current=overlay)
    assert upgraded['total'] == status['total']
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_finalization_uses_final_report_facts_and_preserves_manual_columns(tmp_path):
    saved = pl.DataFrame([stock(status='Good stock', planning_source='accepted', original_status='Good stock')])
    saved.write_parquet(tmp_path / 'snapshot.parquet')
    saved.write_excel(tmp_path / 'snapshot.xlsx')
    old = pl.DataFrame([stock(5)])
    old.write_parquet(tmp_path / 'saved.parquet')
    old.write_excel(tmp_path / 'saved.xlsx')
    frozen = (tmp_path / 'saved.parquet').read_bytes(), (tmp_path / 'saved.xlsx').read_bytes()
    final = saved.drop('mitigation_status', 'action_plan', 'planning_source', 'original_status').with_columns(
        pl.lit(19.25).alias('exposure_bdt'), pl.lit(0.0).alias('exposure_kl'), pl.lit(1200.0).alias('total_closing_stock_bdt'))
    result = finalize_snapshot(final, tmp_path)
    assert result['exposure_bdt'][0] == 19.25
    assert result['exposure_kl'][0] == 0
    assert result['total_closing_stock_bdt'][0] == 1200
    assert result['mitigation_status'][0] == 'Good stock'
    assert result['planning_source'][0] == 'accepted'
    assert result['classification_conflict'][0]
    assert pl.read_parquet(tmp_path / 'snapshot.parquet').equals(result)
    assert pl.read_excel(tmp_path / 'snapshot.xlsx')['exposure_bdt'][0] == 19.25
    assert frozen == ((tmp_path / 'saved.parquet').read_bytes(), (tmp_path / 'saved.xlsx').read_bytes())
    with pytest.raises(ValueError, match='identities'):
        finalize_snapshot(final.with_columns(pl.lit('other').alias('batch_index')), tmp_path)


def test_finalization_recomputes_calculated_provisional_status_from_final_facts(tmp_path):
    saved = pl.DataFrame([stock(
        status='RSL>10M_Good stock', plan=None, planning_source='calculated',
        original_status='RSL>10M_Good stock', lm_mitigation_status='RSL>10M_Good stock',
        lm_action_plan='Last month', rsl_days=350, exposure_bdt=0.0, exposure_kl=0.0,
        lnd_fc_bdt=0.0, lnd_fc_kl=0.0, avg_sec_m=1.0,
    )])
    saved.write_parquet(tmp_path / 'snapshot.parquet')
    saved.write_excel(tmp_path / 'snapshot.xlsx')
    final = saved.drop(
        'mitigation_status', 'action_plan', 'planning_source', 'original_status',
        'lm_mitigation_status', 'lm_action_plan',
    ).with_columns(pl.lit(42.5).alias('exposure_bdt'), pl.lit(0.5).alias('exposure_kl'))
    result = finalize_snapshot(final, tmp_path)
    assert result['mitigation_status'][0] == 'Actionable'
    assert result['original_status'][0] == 'Actionable'
    assert result['planning_source'][0] == 'calculated'
    assert result['lm_mitigation_status'][0] == 'RSL>10M_Good stock'
    assert result['lm_action_plan'][0] == 'Last month'
    assert result['action_plan'][0] is None
    assert result['classification_conflict'][0] is False


@pytest.mark.parametrize('unit', ['bdt', 'kl'])
def test_missing_next_amount_never_claims_observed_reduction(unit):
    later = stock(7)
    later[f'exposure_{unit}'] = None
    prep = prepared([stock(6), later])
    graph = evo.build_lens(prep, evo.LENS_BY_ID['exposure'], unit)
    assert not any(n['kind'] == 'resolved' for n in graph['nodes'])
    assert any(n['kind'] == 'amount_unavailable' for n in graph['nodes'])
    assert graph['months'][1]['coverage']['units'][unit]['missing_rows'] == 1
    assert sum(x['value'] for x in graph['outcome_flows'] if x['target'].endswith('amount_unavailable')) == graph['months'][0]['known_total']


@pytest.mark.parametrize('unit', ['bdt', 'kl'])
def test_missing_earlier_amount_never_claims_increase(unit):
    earlier = stock(6)
    earlier[f'exposure_{unit}'] = None
    prep = prepared([earlier, stock(7)])
    graph = evo.build_lens(prep, evo.LENS_BY_ID['exposure'], unit)
    kinds = {n['kind'] for n in graph['nodes']}
    assert 'added' not in kinds and 'prior_unavailable' in kinds
    assert graph['months'][0]['coverage']['units'][unit]['missing_rows'] == 1
    node = next(n for n in graph['nodes'] if n['kind'] == 'prior_unavailable')
    assert node['label'].startswith('Earlier amount unavailable after ')
    facts = evo.selected_facts(prep, evo.LENS_BY_ID['exposure'], unit, {}, [{'node': node['id']}])
    assert facts['selection']['label'] == 'Earlier amount unavailable'
    assert facts['selection']['value'] == pytest.approx(graph['months'][1]['known_total'])


def test_legacy_status_groups_never_misindex_rebuilt_facets(tmp_path):
    raw = pl.DataFrame([stock(batch='a', exposure_bdt=7, rsl='6M - 10M'), stock(batch='b', exposure_bdt=11, rsl='< 3M')])
    rebuilt = with_categories({'labels': ['Jun 2026'], 'groups': ['legacy only'], 'total': {}}, [raw])
    assert rebuilt['groups'] == ['< 3M', '6M - 10M']
    for facet in rebuilt['facets']:
        assert len(facet['m'][0]) == len(rebuilt['groups'])
    by_group = [sum(f['m'][0][g][1] for f in rebuilt['facets']) for g in range(len(rebuilt['groups']))]
    assert by_group == [c[1] for c in rebuilt['total']['m'][0]]


def test_facet_coverage_reconciles_every_count_and_unit(tmp_path):
    raw = pl.DataFrame([stock(status='Good stock', avg_sec_m=None),
                        stock(batch='unknown', status='unknown', exposure_bdt=None, avg_sec_m=2),
                        stock(batch='valid', status='Actionable', avg_sec_m=2)])
    raw.write_excel(tmp_path / 'snapshot.xlsx')
    raw.write_parquet(tmp_path / 'snapshot.parquet')
    status = build_payload(tmp_path, [dt.date(2026, 6, 1)])
    parts = [facet['coverage'][0] for facet in status['facets']]
    for name in ('rows', 'conflict_rows', 'unclassified_rows', 'unknown_status_rows', 'incomplete_input_rows'):
        assert sum(part[name] for part in parts) == status['coverage'][0][name]
    for unit in ('bdt', 'kl'):
        for name, value in status['coverage'][0]['units'][unit].items():
            assert sum(part['units'][unit][name] for part in parts) == pytest.approx(value)


def test_negative_amounts_are_disclosed_not_netted():
    prep = prepared([stock(batch='a', exposure_bdt=10), stock(batch='b', exposure_bdt=-4)])
    month = evo.build_lens(prep, evo.LENS_BY_ID['exposure'], 'bdt')['months'][0]
    assert month['known_total'] == 10
    assert (month['negative_rows'], month['negative_total']) == (1, -4)
    assert month['coverage']['units']['bdt']['known_total'] == 6


def test_missing_only_payload_retains_calendar_and_coverage():
    prep = prepared([stock(exposure_bdt=None, exposure_kl=None, status='Good stock')])
    graph = evo.build_lens(prep, evo.LENS_BY_ID['exposure'], 'bdt')
    assert graph['links'] == []
    assert len(graph['months']) == 1
    assert graph['months'][0]['coverage']['units']['bdt']['missing_rows'] == 1
    assert graph['coverage']['conflict_rows'] == 1
    json.dumps(graph, allow_nan=False)


def test_status_upgrade_survives_missing_lnd_column_and_flags_conflict():
    from server.meta import POLICY_VERSION

    frame = pl.DataFrame([stock(
        status='RSL>10M_Good stock', exposure_bdt=0.0, exposure_kl=0.0,
        lnd_fc_bdt=0.0, lnd_fc_kl=0.0, rsl_days=350, avg_sec_m=1.0,
    )]).drop('lnd_fc_kl')
    rebuilt = with_categories({'labels': ['Jun 2026']}, [frame])
    assert rebuilt['classification_policy'] == POLICY_VERSION
    assert rebuilt['coverage'][0]['conflict_rows'] == 1
    assert {f['category'] for f in rebuilt['facets']} == {'Classification conflict'}


def test_mixed_schema_history_evaluates_monthly_coverage_on_each_original_schema():
    older = pl.DataFrame([stock(
        month=6, status='RSL>10M_Good stock', exposure_bdt=0.0, exposure_kl=0.0,
        lnd_fc_bdt=0.0, lnd_fc_kl=0.0, avg_sec_m=1.0,
    )])
    assert 'rsl_days' not in older.columns
    newer = pl.DataFrame([stock(
        month=7, status='RSL>10M_Good stock', exposure_bdt=0.0, exposure_kl=0.0,
        lnd_fc_bdt=0.0, lnd_fc_kl=0.0, avg_sec_m=1.0, rsl_days=350,
    )])
    rebuilt = with_categories({'labels': ['Jun 2026', 'Jul 2026']}, [older, newer])
    assert rebuilt['coverage'][0]['conflict_rows'] == 0
    assert rebuilt['coverage'][1]['conflict_rows'] == 0
    jun_cats = {f['category'] for f in rebuilt['facets'] if f['m'][0] is not None}
    jul_cats = {f['category'] for f in rebuilt['facets'] if f['m'][1] is not None}
    assert jun_cats == {'Good stock'}
    assert jul_cats == {'Good stock'}


def test_snapshot_classification_summary_distinguishes_measured_zero_from_unavailable(tmp_path):
    from server.runs import snapshot_classification_summary

    zero_bdt = tmp_path / 'zero_bdt.parquet'
    pl.DataFrame([stock(
        status='RSL>10M_Good stock', exposure_bdt=0.0, exposure_kl=0.25,
        lnd_fc_bdt=0.0, lnd_fc_kl=0.0, rsl_days=350, avg_sec_m=1.0,
    )]).write_parquet(zero_bdt)
    s_zero = snapshot_classification_summary(zero_bdt)
    assert s_zero['conflict_bdt'] == 0.0
    assert s_zero['conflict_kl'] == 0.25
    assert s_zero['conflict_bdt_known_rows'] == 1

    missing_bdt = tmp_path / 'missing_bdt.parquet'
    pl.DataFrame([stock(
        status='RSL>10M_Good stock', exposure_bdt=None, exposure_kl=0.25,
        lnd_fc_bdt=0.0, lnd_fc_kl=0.0, rsl_days=350, avg_sec_m=1.0,
    )]).write_parquet(missing_bdt)
    s_miss = snapshot_classification_summary(missing_bdt)
    assert s_miss['conflict_bdt'] is None
    assert s_miss['conflict_kl'] == 0.25
    assert s_miss['conflict_bdt_known_rows'] == 0

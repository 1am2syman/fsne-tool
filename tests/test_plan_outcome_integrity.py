"""Hand-computed controls for plan denominators, physical matching and missing units."""
from datetime import date

import polars as pl
import pytest

from src.report import EXCEL_EPOCH
from src.rescue import (
    _cohorts,
    has_usable_plan,
    incumbent_trend,
    remark_outcomes,
    saved_report,
)
from ui.filter_data import _action_plan_filters
from ui.global_filter_data import _cohorts as global_cohorts
from ui.rescue_data import OUTCOME_METHOD, build_pages, outcome_values


def history(lm, cm):
    """Rows: exact key, KL, BDT, plan, classification (frozen LND facts)."""
    frames = []
    for day, rows in [(date(2026, 7, 31), lm), (date(2026, 8, 31), cm)]:
        frames.append(pl.DataFrame({
            'report_date': [day] * len(rows), 'batch_index': [r[0] for r in rows],
            'rsl_group': ['3M - 6M'] * len(rows),
            'lnd_fc_kl': pl.Series([r[1] for r in rows], dtype=pl.Float64),
            'lnd_fc_bdt': pl.Series([r[2] for r in rows], dtype=pl.Float64),
            'action_plan': pl.Series([r[3] for r in rows], dtype=pl.String),
            'mitigation_status': pl.Series([r[4] for r in rows], dtype=pl.String),
            'Brand Name': ['Brand'] * len(rows), 'Town': ['Town'] * len(rows),
            'Material Code': ['SKU'] * len(rows), 'parent_material_code': ['Parent'] * len(rows),
            'material_desc': ['Description'] * len(rows),
            'total_closing_stock_kl': pl.Series([r[1] for r in rows], dtype=pl.Float64),
            'total_closing_stock_bdt': pl.Series([r[2] for r in rows], dtype=pl.Float64),
        }))
    return frames, pl.concat([saved_report(f) for f in frames])


def test_mixed_plan_key_uses_exact_row_amounts_and_caps_survival():
    _, saved = history([
        ('same-1-1', 8, 80, None, 'Actionable'),
        ('same-2-2', 2, 20, 'Sales push', 'Actionable'),
    ], [('same-3-3', 5, 50, None, 'Not actionable'),
        ('new-1-1', 100, 1000, 'Sales push', 'Actionable')])
    row = incumbent_trend(saved).row(0, named=True)
    assert (row['lm_kl'], row['cm_kl'], row['batches']) == (10, 5, 1)
    assert (row['rows'], row['planned_rows']) == (2, 1)
    assert (row['planned_lm_kl'], row['planned_cm_kl']) == (2, 1)
    assert (row['planned_lm_bdt'], row['planned_cm_bdt']) == (20, 10)
    outcomes, _ = remark_outcomes(saved)
    groups = {r['category']: r for r in outcomes.iter_rows(named=True)}
    assert groups['No action plan']['lm_kl'] == 8
    assert groups['No action plan']['cm_kl'] == 4
    assert groups['Sales push']['lm_kl'] == 2
    assert groups['Sales push']['cm_kl'] == 1


@pytest.mark.parametrize('cm_amount', [5., 10., 15.])
@pytest.mark.parametrize('status', ['Actionable', 'Not actionable', 'RSL>10M_Good stock', 'mystery', None])
def test_numeric_observation_independent_of_current_classification(cm_amount, status):
    _, saved = history([('same-1-1', 10, 100, 'Sales push', 'Actionable')],
                       [('same-2-2', cm_amount, cm_amount * 10, 'new remark', status)])
    row = incumbent_trend(saved).row(0, named=True)
    assert row['cm_kl'] == cm_amount
    assert row['planned_cm_kl'] == min(10, cm_amount)
    assert row['planned_increase_kl'] == max(0, cm_amount - 10)
    assert OUTCOME_METHOD['interpretation'] == 'observed-change-not-proven-plan-success'


@pytest.mark.parametrize('plan,status,eligible,category', [
    (' ', 'Actionable', False, 'No action plan'),
    (None, 'Actionable', False, 'No action plan'),
    (' RSL>10M_Good stock ', 'Actionable', False, 'No action plan'),
    ('Good stock', 'Actionable', False, 'No action plan'),
    ('Sales push', 'Good stock', False, 'Classification conflict'),
    ('Sales push', 'mystery', False, 'Unclassified'),
    ('Sales push', None, False, 'Unclassified'),
    ('Sales push', ' Actionable - Sales ', True, 'Sales push'),
    ('L&D claim', 'Not actionable', True, 'L&D risk'),
    ('Check', 'Incorrect Stock', True, 'Verify (Incorrect Stock)'),
])
def test_usable_plan_requires_real_remark_and_recognized_classification(plan, status, eligible, category):
    _, saved = history([('same-1-1', 10, 100, plan, status)],
                       [('same-1-1', 5, 50, None, None)])
    assert saved.head(1).select(has_usable_plan()).item() is eligible
    row = remark_outcomes(saved)[0].row(0, named=True)
    assert row['category'] == category
    assert row['planned_rows'] == int(eligible)
    assert row['planned_lm_kl'] == (10 if eligible else 0)
    assert saved.item(0, 'mitigation_status') == (status.strip() if status else None)


def test_missing_money_never_erases_known_volume_or_certifies_zero():
    _, saved = history([('same-1-1', 10, None, 'Sales push', 'Actionable')],
                       [('same-1-1', 4, None, None, None)])
    row = incumbent_trend(saved).row(0, named=True)
    values = outcome_values(row)
    assert values['lm'] == {'kl': 10, 'bdt': None}
    assert values['cm'] == {'kl': 4, 'bdt': None}
    assert values['planned']['cm'] == {'kl': 4, 'bdt': None}
    assert values['coverage']['lm_missing'] == {'kl': 0, 'bdt': 1}
    assert values['coverage']['planned_cm_missing'] == {'kl': 0, 'bdt': 1}


def test_positive_money_with_zero_volume_and_unknown_risk_are_admitted():
    _, saved = history([
        ('money-1-1', 0, 100, 'Sales push', 'Actionable'),
        ('unknown-1-1', None, None, None, None),
        ('zero-1-1', 0, 0, 'Sales push', 'Actionable'),
    ], [('money-2-2', 0, 40, None, None)])
    rows = _cohorts(saved, ('3M - 6M',))
    assert set(rows['batch_index']) == {'money-1-1', 'unknown-1-1'}
    row = incumbent_trend(saved).row(0, named=True)
    assert row['planned_lm_bdt'] == 100
    assert row['planned_cm_bdt'] == 40
    assert row['lm_bdt_missing'] == 1


def test_zero_unit_opening_growth_is_split_not_dropped_from_planned_increase():
    _, saved = history([
        ('money-1-1', 0, 100, 'Sales push', 'Actionable'),
        ('money-2-2', 0, 50, None, 'Actionable'),
    ], [('money-3-3', 6, 90, None, None)])
    row = incumbent_trend(saved).row(0, named=True)
    assert row['cm_kl'] == 6
    assert (row['planned_lm_kl'], row['planned_cm_kl'], row['planned_increase_kl']) == (0, 0, 3)
    assert (row['planned_cm_bdt'], row['planned_increase_bdt']) == (60, 0)


def test_filters_refuse_cohort_rows_without_their_own_dimensions(monkeypatch):
    import ui.filter_data as filter_data
    raw, _ = history([('same-1-1', 8, 80, 'Sales push', 'Actionable')],
                     [('same-1-1', 5, 50, None, None)])
    real = filter_data._cohorts
    monkeypatch.setattr(filter_data, '_cohorts', lambda saved, bands: real(saved, bands).with_columns(
        pl.lit('orphan-1-1').alias('batch_index')))
    with pytest.raises(ValueError, match='own LM dimensions'):
        _action_plan_filters({'rescue': {}}, raw)


def test_missing_cm_is_not_a_disappeared_physical_key():
    _, saved = history([
        ('unknown-1-1', 10, 100, 'Sales push', 'Actionable'),
        ('exit-1-1', 2, 20, 'Stock rotation', 'Actionable'),
    ], [('unknown-1-1', 4, None, None, None)])
    rows = {r['batch_index']: r for r in _cohorts(saved, ('3M - 6M',)).iter_rows(named=True)}
    assert rows['unknown-1-1']['cm_bdt'] is None
    assert rows['unknown-1-1']['planned_cm_bdt'] is None
    assert rows['exit-1-1']['cm_bdt'] == rows['exit-1-1']['planned_cm_bdt'] == 0


def test_physical_cap_accounts_for_members_outside_cohort_band():
    raw, _ = history([
        ('same-1-1', 2, 20, 'Sales push', 'Actionable'),
        ('same-2-2', 8, 80, None, 'Actionable'),
    ], [('same-3-3', 5, 50, None, None)])
    raw[0] = raw[0].with_columns(pl.Series('rsl_group', ['3M - 6M', '> 10M']))
    saved = pl.concat([saved_report(f) for f in raw])
    row = incumbent_trend(saved).row(0, named=True)
    assert row['lm_kl'] == 2
    assert row['cm_kl'] == 5  # legacy all-risk physical-key observation
    assert row['planned_cm_kl'] == 1  # half of this row's opening survives


def test_partial_cm_keeps_known_totals_but_cannot_certify_planned_survival():
    _, saved = history([
        ('same-1-1', 10, 100, 'Sales push', 'Actionable'),
    ], [('same-2-2', 2, 20, None, None), ('same-3-3', 3, None, None, None)])
    row = incumbent_trend(saved).row(0, named=True)
    assert row['cm_bdt'] == 20  # known contribution is never discarded
    assert row['cm_bdt_missing'] == 1
    assert row['planned_cm_bdt'] is None
    assert row['planned_cm_bdt_missing'] == 1
    assert row['planned_cm_kl'] == 5


def test_missing_lm_member_retains_cm_observation_and_blocks_allocation():
    _, saved = history([
        ('same-1-1', 8, None, 'Sales push', 'Actionable'),
        ('same-2-2', 2, 20, None, 'Actionable'),
    ], [('same-3-3', 5, 50, None, None)])
    row = incumbent_trend(saved).row(0, named=True)
    assert row['lm_bdt'] == 20
    assert row['lm_bdt_missing'] == 1
    assert row['cm_bdt'] == 50
    assert row['cm_bdt_missing'] == 2  # both exact row allocations are uncertain
    assert row['planned_lm_bdt'] is None  # unplanned zero cannot mask planned null
    assert row['planned_cm_bdt'] is None
    assert row['planned_cm_kl'] == 4


def test_nonfinite_units_are_missing_not_json_nan_or_infinite():
    _, saved = history([('same-1-1', 10, float('nan'), 'Sales push', 'Actionable')],
                       [('same-1-1', 4, float('inf'), None, None)])
    row = outcome_values(incumbent_trend(saved).row(0, named=True))
    assert row['lm']['bdt'] is None
    assert row['cm']['bdt'] is None
    assert row['planned']['cm']['kl'] == 4


def test_filters_keep_exact_lm_dimensions_and_same_planning_schema():
    raw, saved = history([
        ('same-1-1', 8, 80, None, 'Actionable'),
        ('same-2-2', 2, 20, 'Sales push', 'Actionable'),
    ], [('same-3-3', 5, 50, None, None)])
    raw[0] = raw[0].with_columns(pl.Series('parent_material_code', ['Unplanned', 'Planned']))
    result = _action_plan_filters({'rescue': {}}, raw)['rescue']
    selected = next(r for r in result['filter_trend'] if r['parent'] == 'Planned')
    assert selected['lm']['kl'] == selected['planned']['lm']['kl'] == 2
    assert selected['cm']['kl'] == selected['planned']['cm']['kl'] == 1
    assert selected['coverage']['rows'] == selected['coverage']['planned_rows'] == 1
    overall = outcome_values(incumbent_trend(saved).row(0, named=True))
    for side in ('lm', 'cm', 'increase'):
        for unit in ('kl', 'bdt'):
            assert sum(r['planned'][side][unit] for r in result['filter_trend']) == overall['planned'][side][unit]
    assert sum(r['coverage']['rows'] for r in result['filter_trend']) == overall['coverage']['rows']
    combined = global_cohorts(result['filter_trend'], ('date', 'm'), 'batches')[0]
    assert combined['batches'] == 1
    assert combined['lm']['bdt'] == 100
    assert combined['coverage']['rows'] == 2
    assert result['outcome_method'] == OUTCOME_METHOD


def test_built_payload_and_global_projection_preserve_planned_nulls():
    raw, saved = history([
        ('planned-1-1', 8, None, 'Sales push', 'Actionable'),
        ('unplanned-1-1', 2, 20, None, 'Actionable'),
    ], [('planned-2-2', 4, None, None, None), ('unplanned-2-2', 1, 10, None, None)])
    raw[0] = raw[0].with_columns(pl.Series('parent_material_code', ['Planned', 'Unplanned']))
    current = raw[1].with_columns(
        pl.lit((date(2026, 8, 31) - EXCEL_EPOCH).days).alias('report_date'),
        pl.lit('Batch').alias('Batch code'), pl.lit(150).alias('rsl_days'),
        pl.col('lnd_fc_kl').alias('exposure_kl'), pl.col('lnd_fc_bdt').alias('exposure_bdt'),
        pl.col('lnd_fc_kl').alias('rotation_req_kl'), pl.col('lnd_fc_bdt').alias('rotation_req_bdt'),
    )
    pages = build_pages(current, raw)
    page = _action_plan_filters(pages, raw)['rescue']
    expected = outcome_values(incumbent_trend(saved).row(0, named=True))
    for field in ('lm', 'cm', 'planned', 'coverage'):
        assert page['trend'][0][field] == expected[field]
    projected = global_cohorts(page['filter_trend'], ('date', 'm'), 'batches')[0]
    for field in ('lm', 'cm', 'planned', 'coverage'):
        assert projected[field] == expected[field]
    assert projected['planned']['lm']['bdt'] is None
    assert projected['planned']['cm']['bdt'] is None
    assert projected['coverage']['planned_lm_missing']['bdt'] == 1
    outcomes = global_cohorts(page['filter_outcomes'], ('c',), 'n')
    assert sorted(outcomes, key=lambda r: r['c']) == sorted(page['outcomes']['rows'], key=lambda r: r['c'])

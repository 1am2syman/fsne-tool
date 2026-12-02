"""Count facts retain joint dimensions, scope cutoffs and row multiplicity."""
import datetime as dt

import polars as pl

from src import evolution
from src.filter_facts import count_facts
from tests.test_evolution import history_rows


def test_grouped_facts_count_source_rows_and_normalise_values_without_mutation():
    frame = pl.DataFrame({'Town': [' Dhaka ', 'Dhaka', None, 'Sylhet'],
                          'Brand Name': ['A', 'A', 'B', 'B'],
                          'Material Code': [1001, 1001, 1002, 1003]})
    original = frame.clone()
    facts = count_facts([frame, frame.head(1)],
                        {'town': 'Town', 'brand': 'Brand Name', 'material': 'Material Code'},
                        noun='saved rows')
    assert frame.equals(original)
    assert facts == {'keys': ['town', 'brand', 'material'], 'noun': 'saved rows',
                     'rows': [['', 'B', '1002', 1], ['Dhaka', 'A', '1001', 3], ['Sylhet', 'B', '1003', 1]]}
    assert count_facts([], {'town': 'Town'}, noun='saved rows')['rows'] == []


def test_evolution_facts_are_opt_in_and_obey_joint_scope_and_report_date(tmp_path):
    frame = history_rows().with_columns(pl.lit('101').alias('parent_material_code'))
    frame.write_excel(tmp_path / 'snapshots.xlsx')
    normal = evolution.filter_options(tmp_path, None, tmp_path / 'cache')
    assert 'quick' not in normal
    scoped = evolution.filter_options(tmp_path, None, tmp_path / 'cache',
                                      {'town': ['Dhaka'], 'brand': ['Brand A']},
                                      as_of='2026-07-28', quick=True)
    prep = evolution.Prepared(evolution.load_history(tmp_path), None).scoped(
        {'town': ['Dhaka'], 'brand': ['Brand A']}, dt.date(2026, 7, 28))
    facts = scoped['quick']
    assert facts['noun'] == 'snapshot rows'
    assert sum(row[-1] for row in facts['rows']) == prep.frame.height
    assert all(row[facts['keys'].index('town')] == 'Dhaka' for row in facts['rows'])
    assert all(row[facts['keys'].index('brand')] == 'Brand A' for row in facts['rows'])
    assert prep.frame.height > 0
    empty = evolution.filter_options(tmp_path, None, tmp_path / 'cache', {'material': []}, quick=True)
    assert empty['quick']['rows'] == []

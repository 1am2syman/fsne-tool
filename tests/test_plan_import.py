"""Real tagged Excel returns exercise the public check/accept lifecycle."""
from __future__ import annotations

import io
import json
from datetime import date
from unittest.mock import patch

import openpyxl
import polars as pl
import pytest
from openpyxl.styles import Font

from server.errors import RunError
from server.plan_import import TAG_SHEET
from server.runs import Store, snapshot


@pytest.fixture
def cycle(tmp_path):
    store = Store(tmp_path / "runs", tmp_path / "shared", start_worker=False)
    try:
        yield store
    finally:
        store.close()


def seed(store, statuses=("Actionable",), *, exposure=12.0, volume: float | None = 1.0, plans=None):
    run_id = store.create("Classification return")['id']
    run = store.path(run_id)
    out, hist = run / 'output', run / 'history'
    out.mkdir()
    hist.mkdir()
    keys = [f'item-{i}-0-0' for i in range(len(statuses))]
    report = pl.DataFrame({
        'batch_index': keys, 'report_date': [date(2026, 11, 30)] * len(keys),
        'Expiry Date': [date(2027, 12, 31)] * len(keys),
        'exposure_bdt': [exposure] * len(keys), 'exposure_kl': [volume] * len(keys),
        'lnd_fc_bdt': [0.0] * len(keys), 'lnd_fc_kl': [0.0] * len(keys),
        'total_closing_stock_bdt': [100.0] * len(keys),
        'total_closing_stock_kl': [10.0] * len(keys),
    })
    report.with_columns((pl.col(c) - date(1899, 12, 30)).dt.total_days() for c in ('report_date', 'Expiry Date')).write_parquet(out / 'inferred_report.parquet')
    previous = report.with_columns(pl.lit(date(2026, 10, 31)).alias('report_date'),
                                   pl.Series('mitigation_status', statuses, dtype=pl.String),
                                   pl.Series('action_plan', plans or ['Original NPD remarks'] * len(keys), dtype=pl.String))
    previous.write_excel(hist / 'saved-0000.xlsx')
    previous.write_parquet(hist / 'saved-0000.parquet')
    snapshot(out / 'inferred_report.parquet', '2026-11-30', run / 'new-history', out / 'action_plan.xlsx', [hist / 'saved-0000.xlsx'])
    for path in (run / 'new-history').iterdir():
        path.replace(hist / path.name)
    (run / 'new-history').rmdir()
    for name in ('movement_series', 'movement_parents'):
        pl.DataFrame({'revision': ['old']}).write_parquet(out / (name + '.parquet'))
    (run / 'data.json').write_text('{"revision":"old"}')
    store.update(run_id, status='ok', report_date='2026-11-30',
                 summary={'mitigation_carried_batches': len(statuses), 'mitigation_unlabelled_batches': 0})
    return run_id, run


def returned(store, run_id, edits=None, mutate=None):
    book = openpyxl.load_workbook(store.action_plan_path(run_id))
    sheet = book['Sheet1']
    headers = {c.value: column for column, c in enumerate(sheet[1], start=1) if isinstance(c.value, str)}
    for row, changes in (edits or {}).items():
        for column, value in changes.items():
            sheet.cell(row + 2, headers[column]).value = value
    if mutate:
        mutate(book, sheet, headers)
    buffer = io.BytesIO()
    book.save(buffer)
    book.close()
    return buffer.getvalue()


def check(store, run_id, content):
    return store.cycle.check(run_id, 'returned.xlsx', io.BytesIO(content), len(content))


def fake_rebuild(run_id, saved, stage, op):
    saved.write_excel(stage / 'history/snapshot.xlsx')
    saved.write_parquet(stage / 'history/snapshot.parquet')
    for name in ('movement_series', 'movement_parents'):
        pl.DataFrame({'revision': ['new']}).write_parquet(stage / 'output' / (name + '.parquet'))
    (stage / 'data.json').write_text('{"revision":"new"}')


def accept(store, run_id, checked, decisions=None):
    with patch.object(store.cycle, 'rebuild', side_effect=fake_rebuild):
        return store.cycle.accept(run_id, checked['token'], 'Reviewer', decisions=decisions)


def test_unchanged_legacy_good_requires_decision_and_cannot_settle(cycle):
    ident, run = seed(cycle, ('Good stock',), volume=None)
    checked = check(cycle, ident, returned(cycle, ident))
    row = checked['review'][0]
    assert row['before_status'] == row['proposed_status'] == 'RSL>10M_Good stock'
    assert row['exposure_bdt'] == 12 and row['exposure_kl'] is None
    assert row['requires_resolution'] and checked['conflicts'] == 1
    before = (run / 'history/snapshot.xlsx').read_bytes()
    with pytest.raises(RunError, match='Explicit classification'):
        accept(cycle, ident, checked)
    assert (run / 'history/snapshot.xlsx').read_bytes() == before
    key = row['batch_index']
    with pytest.raises(RunError, match='reason'):
        accept(cycle, ident, checked, {key: {'choice': 'keep'}})
    accept(cycle, ident, checked, {key: {'choice': 'keep', 'reason': 'Retain pending investigation'}})
    status = cycle.cycle.settlement_check(ident)
    assert status['conflicts'] == 1
    assert status['coverage']['units']['bdt']['known_total'] == 12
    assert status['coverage']['units']['kl']['missing_rows'] == 1
    with pytest.raises(RunError, match='Resolve every Good'):
        cycle.cycle.settle(ident, {**status, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
    audit = json.loads((run / 'plan-audit.json').read_text())
    assert audit['decisions'][0]['before']['original_status'] == 'Good stock'
    assert audit['decisions'][0]['before']['action_plan'] == 'Original NPD remarks'


def test_new_good_cannot_be_confirmed_but_actionable_resolves(cycle):
    ident, run = seed(cycle)
    checked = check(cycle, ident, returned(cycle, ident, {0: {'mitigation_status': 'Good stock'}}))
    key = checked['review'][0]['batch_index']
    before = (run / 'history/snapshot.parquet').read_bytes()
    with pytest.raises(RunError, match='Good stock conflicts'):
        accept(cycle, ident, checked, {key: {'choice': 'use'}})
    assert (run / 'history/snapshot.parquet').read_bytes() == before
    accept(cycle, ident, checked, {key: {'choice': 'set', 'status': 'Actionable', 'reason': 'Positive exposure'}})
    assert cycle.cycle.settlement_check(ident)['conflicts'] == 0
    reexport = returned(cycle, ident)
    assert check(cycle, ident, reexport)['review'] == []


@pytest.mark.parametrize('status', [None, 'Mystery label', 'Incorrect Stock'])
def test_classification_clear_unknown_change_requires_explicit_review(cycle, status):
    ident, run = seed(cycle)
    checked = check(cycle, ident, returned(cycle, ident, {0: {'mitigation_status': status}}))
    key = checked['review'][0]['batch_index']
    with pytest.raises(RunError, match='Explicit classification'):
        accept(cycle, ident, checked)
    if status == 'Mystery label':
        with pytest.raises(RunError, match='Unknown classification'):
            accept(cycle, ident, checked, {key: {'choice': 'use'}})
        accept(cycle, ident, checked, {key: {'choice': 'set', 'status': 'Not actionable', 'reason': 'Reviewed'}})
    else:
        accept(cycle, ident, checked, {key: {'choice': 'use'}})
    saved = pl.read_parquet(run / 'history/snapshot.parquet')
    assert saved['mitigation_status'][0] == ('Not actionable' if status == 'Mystery label' else status)
    checked_again = check(cycle, ident, returned(cycle, ident))
    assert checked_again['review'] == []


def test_numeric_provenance_edits_ignored_and_flagged(cycle):
    ident, run = seed(cycle)
    checked = check(cycle, ident, returned(cycle, ident, {0: {
        'exposure_bdt': 0, 'lm_mitigation_status': 'Good stock', 'planning_source': 'invented',
        'action_plan': 'Sales push',
    }}))
    assert checked['protected_changes'] == 3
    assert checked['routine_plan_edits']['count'] == 1
    accept(cycle, ident, checked)
    saved = pl.read_parquet(run / 'history/snapshot.parquet')
    assert saved['exposure_bdt'][0] == 12 and saved['mitigation_status'][0] == 'Actionable'
    assert saved['action_plan'][0] == 'Sales push'


@pytest.mark.parametrize('column,value', [('batch_index', 'other'), ('report_date', '2026-12-31')])
def test_identity_edits_rejected(cycle, column, value):
    ident, _ = seed(cycle)
    with pytest.raises(RunError, match='identity|identities'):
        check(cycle, ident, returned(cycle, ident, {0: {column: value}}))


def test_row_order_style_alias_and_blank_equivalence_no_changes(cycle):
    ident, _ = seed(cycle, ('Actionable - Sales push', None), plans=['Retain NPD', ' '])
    def reorder(book, sheet, headers):
        first, second = [c.value for c in sheet[2]], [c.value for c in sheet[3]]
        sheet.delete_rows(2, 2)
        sheet.append(second)
        sheet.append(first)
        sheet.cell(2, headers['action_plan']).value = None
        sheet.cell(3, headers['mitigation_status']).value = ' actionable '
        sheet.cell(3, headers['action_plan']).font = Font(bold=True)
    checked = check(cycle, ident, returned(cycle, ident, mutate=reorder))
    assert checked['review'] == [] and checked['protected_changes'] == 0


def test_untagged_wrong_run_copied_tag_and_stale_rejected(cycle):
    ident, run = seed(cycle)
    other, _ = seed(cycle)
    original = returned(cycle, ident)
    with pytest.raises(RunError, match='different run'):
        check(cycle, other, original)
    with pytest.raises(RunError, match='Untagged'):
        check(cycle, ident, returned(cycle, ident, mutate=lambda book, *_: book.remove(book[TAG_SHEET])))
    def change_tag(book, *_):
        value = json.loads(book[TAG_SHEET].cell(1, 2).value)
        value['snapshot_revision'] = 'forged'
        book[TAG_SHEET].cell(1, 2).value = json.dumps(value)
    with pytest.raises(RunError, match='identity was changed'):
        check(cycle, ident, returned(cycle, ident, mutate=change_tag))
    report = run / 'output/inferred_report.parquet'
    pl.read_parquet(report).with_columns(pl.lit(13.0).alias('exposure_bdt')).write_parquet(report)
    with pytest.raises(RunError, match='Stale'):
        check(cycle, ident, original)
    fresh = returned(cycle, ident)
    assert fresh != original
    assert check(cycle, ident, fresh)['protected_changes'] == 0


def test_notes_prefill_reviewed_against_accepted_not_export(cycle):
    ident, run = seed(cycle, (None,), plans=[' '])
    notes = pl.DataFrame({'batch_index': ['item-0-0-0'], 'action_plan': ['NPD launch'], 'mitigation_status': ['Actionable']})
    with patch('server.plan_notes.entries', return_value=notes):
        content = returned(cycle, ident)
    checked = check(cycle, ident, content)
    row = checked['review'][0]
    assert row['before_status'] is None and row['proposed_status'] == 'Actionable'
    assert row['before_plan'] is None and row['source'] == 'previous_exact+notes'
    with pytest.raises(RunError, match='Explicit classification'):
        accept(cycle, ident, checked)
    accept(cycle, ident, checked, {row['batch_index']: {'choice': 'use'}})
    assert pl.read_parquet(run / 'history/snapshot.parquet')['action_plan'][0] == 'NPD launch'


def test_keep_status_accepts_plan_independently(cycle):
    ident, run = seed(cycle)
    checked = check(cycle, ident, returned(cycle, ident, {0: {'mitigation_status': 'Not actionable', 'action_plan': 'New plan'}}))
    accept(cycle, ident, checked, {'item-0-0-0': {'choice': 'keep'}})
    saved = pl.read_parquet(run / 'history/snapshot.parquet')
    assert saved['mitigation_status'][0] == 'Actionable'
    assert saved['action_plan'][0] == 'New plan'


def test_accepted_explicit_clear_and_notes_disagreement_survive_reexport(cycle):
    ident, _ = seed(cycle)
    checked = check(cycle, ident, returned(cycle, ident, {0: {'mitigation_status': None, 'action_plan': None}}))
    accept(cycle, ident, checked, {'item-0-0-0': {'choice': 'use'}})
    notes = pl.DataFrame({'batch_index': ['item-0-0-0'], 'action_plan': ['NPD proposed'], 'mitigation_status': ['Actionable']})
    with patch('server.plan_notes.entries', return_value=notes):
        content = returned(cycle, ident)
    row = check(cycle, ident, content)['review'][0]
    assert row['before_status'] is row['proposed_status'] is None
    assert row['before_plan'] is row['proposed_plan'] is None
    assert row['note_proposed_status'] == 'Actionable'


def test_unknown_existing_can_be_explicitly_retained_unclassified(cycle):
    ident, run = seed(cycle, ('Legacy mystery',))
    checked = check(cycle, ident, returned(cycle, ident))
    accept(cycle, ident, checked, {'item-0-0-0': {'choice': 'keep'}})
    saved = pl.read_parquet(run / 'history/snapshot.parquet')
    assert saved['mitigation_status'][0] is None
    assert json.loads((run / 'plan-audit.json').read_text())['decisions'][0]['before']['original_status'] == 'Legacy mystery'

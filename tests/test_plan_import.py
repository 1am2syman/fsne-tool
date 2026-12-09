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
from server.meta import POLICY_VERSION
from server.plan_import import TAG_SHEET
from server.runs import Store, snapshot


@pytest.fixture
def cycle(tmp_path):
    store = Store(tmp_path / "runs", tmp_path / "shared", start_worker=False)
    try:
        yield store
    finally:
        store.close()


def seed(store, statuses=("Actionable",), *, exposure=12.0, volume: float | None = 1.0,
         plans=None, rsl_days: int = 396, accepted_snapshot: bool = True):
    run_id = store.create("Classification return")['id']
    run = store.path(run_id)
    out, hist = run / 'output', run / 'history'
    out.mkdir()
    hist.mkdir()
    keys = [f'item-{i}-0-0' for i in range(len(statuses))]
    report = pl.DataFrame({
        'batch_index': keys, 'report_date': [date(2026, 11, 30)] * len(keys),
        'Expiry Date': [date(2027, 12, 31)] * len(keys),
        'Town': ['Dhaka'] * len(keys), 'Brand Name': ['BrandA'] * len(keys),
        'material_desc': ['Pack 100'] * len(keys),
        'rsl_group': ['> 10M' if rsl_days > 300 else '3M - 6M'] * len(keys),
        'rsl_days': [rsl_days] * len(keys),
        'avg_sec_m': [1.0] * len(keys),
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
    if accepted_snapshot:
        from server.plan_baseline import build_baseline

        manual = build_baseline(report, previous=previous, accepted=previous)
        manual.write_excel(hist / 'snapshot.xlsx', worksheet='Sheet1', float_precision=15)
        manual.write_parquet(hist / 'snapshot.parquet')
    for name in ('movement_series', 'movement_parents'):
        pl.DataFrame({'revision': ['old']}).write_parquet(out / (name + '.parquet'))
    (run / 'data.json').write_text('{"revision":"old"}')
    extra_meta = {'baseline_policy': POLICY_VERSION} if not accepted_snapshot else {}
    store.update(run_id, status='ok', report_date='2026-11-30', **extra_meta,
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
    ident, run = seed(cycle, (None,), plans=[' '], accepted_snapshot=False)
    notes = pl.DataFrame({'batch_index': ['item-0-0-0'], 'action_plan': ['NPD launch'], 'mitigation_status': ['Incorrect Stock']})
    with patch('server.plan_notes.entries', return_value=notes):
        content = returned(cycle, ident)
    checked = check(cycle, ident, content)
    row = checked['review'][0]
    assert row['before_status'] == 'Actionable' and row['proposed_status'] == 'Incorrect Stock'
    assert row['before_plan'] is None and row['source'] == 'calculated+notes'
    assert row['good_valid'] is False and row['suggested_status'] == 'Actionable'
    assert row['rsl_days'] == 396 and row['lnd_fc_bdt'] == 0.0 and row['lnd_fc_kl'] == 0.0
    with pytest.raises(RunError, match='Explicit classification'):
        accept(cycle, ident, checked)
    accept(cycle, ident, checked, {row['batch_index']: {'choice': 'use'}})
    saved = pl.read_parquet(run / 'history/snapshot.parquet')
    assert saved['action_plan'][0] == 'NPD launch'
    assert saved['mitigation_status'][0] == 'Incorrect Stock'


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


def test_over_10m_good_stock_with_absent_demand_has_no_conflict_and_settles(cycle):
    ident, run = seed(cycle, ('RSL>10M_Good stock',), exposure=0.0, volume=0.0)
    for stem in ('snapshot.parquet', 'snapshot.xlsx'):
        path = run / 'history' / stem
        frame = pl.read_parquet(path) if stem.endswith('.parquet') else pl.read_excel(path)
        updated = frame.with_columns(
            pl.lit(None, dtype=pl.Float64).alias('avg_sec_m'),
            pl.lit(396, dtype=pl.Int64).alias('rsl_days'),
        )
        if stem.endswith('.parquet'):
            updated.write_parquet(path)
        else:
            updated.write_excel(path, worksheet='Sheet1', float_precision=15)
    status = cycle.cycle.settlement_check(ident)
    assert status['conflicts'] == 0
    assert status['coverage']['incomplete_input_rows'] == 1
    settled = cycle.cycle.settle(ident, {**status, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
    assert settled['plan_state'] == 'settled'


def test_in_app_conflict_resolution_preserves_state_remarks_and_accepted_plan(cycle):
    ident, run = seed(cycle, ('RSL>10M_Good stock', 'Actionable'), plans=['NPD_ will be liquidated', 'Sales push'],
                      exposure=25.0, volume=0.5, rsl_days=350)
    # Simulate an already-uploaded run (like October 2026) with an archived returned workbook.
    (run / 'accepted-plan.xlsx').write_bytes(b'original-returned-workbook')
    cycle.update(ident, plan_state='plan_uploaded',
                 plan_upload={'time': '2026-11-30T10:00:00+00:00', 'revision': 'rev-upload',
                              'uploader': 'sales', 'filename': 'oct.xlsx', 'checks': {}})
    meta_before = cycle.get(ident)
    assert meta_before['classification']['conflicts'] == 1
    assert meta_before['classification']['conflict_bdt'] == 25.0
    check_res = cycle.cycle.conflicts_check(ident)
    assert check_res['conflicts'] == 1
    row = check_res['rows'][0]
    assert row['batch_index'] == 'item-0-0-0'
    assert row['suggested_status'] == 'Actionable'
    assert row['good_valid'] is False
    assert row['action_plan'] == 'NPD_ will be liquidated'
    assert row['lm_mitigation_status'] == 'RSL>10M_Good stock'
    # Invalid decisions fail cleanly without mutating the run.
    with pytest.raises(RunError, match='changed while you were reviewing'):
        cycle.cycle.resolve_conflicts(ident, 'stale-rev', {'item-0-0-0': {'status': 'Actionable', 'reason': 'Fixed'}}, 'Reviewer')
    with pytest.raises(RunError, match='not a classification conflict'):
        cycle.cycle.resolve_conflicts(ident, check_res['revision'], {'item-1-0-0': {'status': 'Not actionable', 'reason': 'No'}}, 'Reviewer')
    with pytest.raises(RunError, match='Good stock conflicts'):
        cycle.cycle.resolve_conflicts(ident, check_res['revision'], {'item-0-0-0': {'status': 'RSL>10M_Good stock', 'reason': 'Still good'}}, 'Reviewer')
    with pytest.raises(RunError, match='status and reason'):
        cycle.cycle.resolve_conflicts(ident, check_res['revision'], {'item-0-0-0': {'status': 'Actionable', 'reason': '   '}}, 'Reviewer')
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        updated = cycle.cycle.resolve_conflicts(
            ident, check_res['revision'],
            {'item-0-0-0': {'status': 'Actionable', 'reason': 'Positive frozen exposure'}},
            'Reviewer',
        )
    assert updated['plan_state'] == 'plan_uploaded'
    assert updated['plan_upload']['filename'] == 'oct.xlsx'
    assert updated['classification']['conflicts'] == 0
    assert (run / 'accepted-plan.xlsx').read_bytes() == b'original-returned-workbook'
    saved = pl.read_parquet(run / 'history/snapshot.parquet')
    assert saved['mitigation_status'].to_list() == ['Actionable', 'Actionable']
    assert saved['action_plan'].to_list() == ['NPD_ will be liquidated', 'Sales push']
    audit = json.loads((run / 'plan-audit.json').read_text())
    assert audit['source'] == 'in_app'
    assert audit['decisions'][0]['reason'] == 'Positive frozen exposure'
    # Archived previous workbook revision keeps accepted-plan.xlsx alongside live copy.
    prev_rev = run / 'revisions' / audit['previous_revision']
    assert (prev_rev / 'accepted-plan.xlsx').read_bytes() == b'original-returned-workbook'
    assert 'accepted-plan.xlsx' in json.loads((prev_rev / 'manifest.json').read_text())['files']
    # Stale revision from before the publish is rejected.
    with pytest.raises(RunError, match='changed while you were reviewing'):
        cycle.cycle.resolve_conflicts(ident, check_res['revision'], {'item-0-0-0': {'status': 'Not actionable', 'reason': 'Late'}}, 'Reviewer')
    settle_status = cycle.cycle.settlement_check(ident)
    assert settle_status['conflicts'] == 0
    settled = cycle.cycle.settle(ident, {**settle_status, 'confirm': True}, 'Reviewer')
    assert settled['plan_state'] == 'settled'


def test_provisional_in_app_resolution_keeps_provisional_state_and_survives_export(cycle):
    ident, run = seed(cycle, ('RSL>10M_Good stock',), plans=[None], exposure=20.0, volume=0.4, rsl_days=80)
    check_res = cycle.cycle.conflicts_check(ident)
    assert check_res['plan_state'] == 'provisional'
    assert check_res['rows'][0]['suggested_status'] == 'Not actionable'
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        updated = cycle.cycle.resolve_conflicts(
            ident, check_res['revision'],
            {'item-0-0-0': {'status': 'Not actionable', 'reason': '<3M RSL exposure'}},
            'Reviewer',
        )
    assert updated['plan_state'] == 'provisional'
    assert not updated.get('plan_upload')
    assert not (run / 'accepted-plan.xlsx').exists()
    assert updated['classification']['conflicts'] == 0
    # Re-exporting the workbook preserves the provisional in-app resolution.
    content = returned(cycle, ident)
    recheck = check(cycle, ident, content)
    assert recheck['review'] == []
    assert recheck['conflicts'] == 0


def test_http_conflicts_and_resolve_routes(cycle):
    import http.client
    import threading

    from server.app import make_server

    ident, _run = seed(cycle, ('RSL>10M_Good stock',), plans=['NPD remark'], exposure=30.0, volume=0.6, rsl_days=340)
    server = make_server(cycle, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=20)
        try:
            conn.request('GET', f'/api/runs/{ident}')
            resp = conn.getresponse()
            meta = json.loads(resp.read())
            assert resp.status == 200 and meta['classification']['conflicts'] == 1

            conn.request('GET', f'/api/runs/{ident}/conflicts')
            resp = conn.getresponse()
            data = json.loads(resp.read())
            assert resp.status == 200 and data['conflicts'] == 1
            assert data['rows'][0]['suggested_status'] == 'Actionable'

            with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
                body = json.dumps({
                    'revision': data['revision'],
                    'decisions': {'item-0-0-0': {'status': 'Actionable', 'reason': 'HTTP resolved'}},
                })
                conn.request('POST', f'/api/runs/{ident}/conflicts/resolve', body, {'Content-Type': 'application/json'})
                resp = conn.getresponse()
                updated = json.loads(resp.read())
                assert resp.status == 200, updated
                assert updated['classification']['conflicts'] == 0
                assert updated['plan_state'] == 'provisional'
        finally:
            conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_in_app_conflict_resolution_preserves_untouched_provenance_and_rejects_malformed_decisions(cycle):
    ident, run = seed(cycle, ('RSL>10M_Good stock', 'Actionable'), plans=['Conflict remark', 'Carried remark'],
                      exposure=25.0, volume=0.5, rsl_days=350)
    # Give untouched row explicit pre-existing provenance and issue that must stay verbatim.
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.Series('planning_source', ['previous_exact', 'previous_exact'], dtype=pl.String),
        pl.Series('planning_issue', ['Old conflict note', 'Draft note differs from baseline'], dtype=pl.String),
        pl.Series('original_status', ['Good stock', 'Actionable - Sales push'], dtype=pl.String),
        pl.Series('note_proposed_plan', [None, 'Meeting note'], dtype=pl.String),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    check_res = cycle.cycle.conflicts_check(ident)
    rev = check_res['revision']

    # Strict validation rejects non-conflict null entries, whitespace status, non-string reasons, and bad mixtures.
    for bad in [
        {'item-1-0-0': None},
        {'item-0-0-0': None},
        {'item-0-0-0': {'status': '   ', 'reason': 'Blank status'}},
        {'item-0-0-0': {'status': 'Unclassified', 'reason': 'Must use null'}},
        {'item-0-0-0': {'status': 'Actionable', 'reason': True}},
        {'item-0-0-0': {'status': 'Actionable', 'reason': 123}},
        {'item-0-0-0': {'status': True, 'reason': 'Bad status type'}},
        {'item-0-0-0': {'status': 'Actionable', 'reason': 'Valid'}, 'item-1-0-0': None},
    ]:
        with pytest.raises(RunError):
            cycle.cycle.resolve_conflicts(ident, rev, bad, 'Reviewer')

    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        cycle.cycle.resolve_conflicts(
            ident, rev,
            {'item-0-0-0': {'status': 'Actionable', 'reason': 'Verified positive exposure'}},
            'Reviewer',
        )
    after = pl.read_parquet(run / 'history/snapshot.parquet')
    rows = {r['batch_index']: r for r in after.to_dicts()}
    assert rows['item-0-0-0']['mitigation_status'] == 'Actionable'
    assert rows['item-0-0-0']['planning_source'] == 'accepted'
    assert rows['item-0-0-0']['planning_issue'] is None
    # Untouched row keeps every provenance and planning field verbatim.
    assert rows['item-1-0-0']['planning_source'] == 'previous_exact'
    assert rows['item-1-0-0']['planning_issue'] == 'Draft note differs from baseline'
    assert rows['item-1-0-0']['original_status'] == 'Actionable - Sales push'
    assert rows['item-1-0-0']['note_proposed_plan'] == 'Meeting note'
    assert rows['item-1-0-0']['action_plan'] == 'Carried remark'


def test_legacy_all_blank_provisional_run_and_saved_lm_without_previous_on_export(cycle):
    ident, run = seed(cycle, (None,), plans=[None], exposure=25.0, volume=0.5, rsl_days=120, accepted_snapshot=True)
    # Pre-v3 provisional run: no baseline_policy marker, all-blank planning_source, saved lm_* present, no saved-*.xlsx.
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.lit('blank').alias('planning_source'),
        pl.lit(None, dtype=pl.String).alias('mitigation_status'),
        pl.lit(None, dtype=pl.String).alias('action_plan'),
        pl.lit('Prior status').alias('lm_mitigation_status'),
        pl.lit('Prior plan').alias('lm_action_plan'),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    for prior in (run / 'history').glob('saved-*.xlsx'):
        prior.unlink()
    for prior in (run / 'history').glob('saved-*.parquet'):
        prior.unlink()

    book = openpyxl.load_workbook(cycle.action_plan_path(ident), data_only=True)
    try:
        sheet = book['Sheet1']
        headers = [c.value for c in sheet[1]]
        row = [c.value for c in sheet[2]]
    finally:
        book.close()
    got = dict(zip(headers, row, strict=True))
    # Legacy blanks are preserved (not auto-filled by Rule A), and saved lm_* survive without saved-*.xlsx.
    assert got['mitigation_status'] is None
    assert got['action_plan'] is None
    assert got['lm_mitigation_status'] == 'Prior status'
    assert got['lm_action_plan'] == 'Prior plan'


def test_accept_missing_pending_workbook_raises_expired_error_not_file_not_found(cycle):
    ident, run = seed(cycle, ('Actionable',))
    content = returned(cycle, ident, {0: {'mitigation_status': 'Not actionable'}})
    checked = check(cycle, ident, content)
    decisions = {checked['review'][0]['batch_index']: {'choice': 'use'}}
    real_recheck_pass = True

    orig_publish = cycle.cycle._publish_revision

    def drop_pending_before_publish(*args, **kwargs):
        nonlocal real_recheck_pass
        if real_recheck_pass:
            real_recheck_pass = False
            (run / 'pending-plan.xlsx').unlink()
            (run / 'pending-plan.json').unlink()
        return orig_publish(*args, **kwargs)

    with (
        patch.object(cycle.cycle, '_publish_revision', side_effect=drop_pending_before_publish),
        pytest.raises(RunError, match='expired'),
    ):
        cycle.cycle.accept(ident, checked['token'], 'Reviewer', decisions=decisions)


def test_legacy_unaccepted_provisional_run_allows_coherent_meeting_note_overlay(cycle):
    from server import plan_notes

    ident, run = seed(cycle, (None,), plans=[None], exposure=25.0, volume=0.5, rsl_days=120, accepted_snapshot=True)
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.lit('blank').alias('planning_source'),
        pl.lit(None, dtype=pl.String).alias('mitigation_status'),
        pl.lit(None, dtype=pl.String).alias('action_plan'),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    pl.DataFrame({
        'batch_index': ['item-0-0-0'], 'brand': ['BrandA'], 'material': ['1'], 'town': ['Dhaka'], 'has_plan': [False],
    }).write_parquet(run / 'output/rescue_batches.parquet')
    plan_notes.save(run, cycle.get(ident), {
        'page': 'rescue', 'scope': 'brand', 'brand': 'BrandA', 'categories': [], 'remarks': 'Call distributor',
    }, 'sales')
    book = openpyxl.load_workbook(cycle.action_plan_path(ident), data_only=True)
    try:
        sheet = book['Sheet1']
        headers = [c.value for c in sheet[1]]
        got = dict(zip(headers, [c.value for c in sheet[2]], strict=True))
    finally:
        book.close()
    assert got['action_plan'] == 'Call distributor'
    assert got['mitigation_status'] is None


def test_conflict_routes_validate_numeric_and_duplicate_keys_and_resolve_risk_aliases(cycle):
    from server import plan_import

    ident, run = seed(cycle, ('RSL>10M_Good stock',), plans=[None], exposure=0.0, volume=0.0, rsl_days=350)
    # Numeric batch_index + legacy LND aliases (lnd / lnd_vol) with canonical lnd_fc_* absent.
    snap = pl.read_parquet(run / 'history/snapshot.parquet').drop('lnd_fc_bdt', 'lnd_fc_kl').with_columns(
        pl.lit(42).alias('batch_index'),
        pl.lit(12500.0).alias('lnd'),
        pl.lit(0.0).alias('lnd_vol'),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    check_res = cycle.cycle.conflicts_check(ident)
    assert check_res['conflicts'] == 1
    assert check_res['rows'][0]['batch_index'] == '42'
    assert check_res['rows'][0]['lnd_fc_bdt'] == 12500.0
    assert check_res['rows'][0]['lnd_fc_kl'] == 0.0
    # Canonical None still takes precedence over a stale legacy alias.
    assert plan_import.risk_cell({'lnd_fc_bdt': None, 'lnd': 12500.0}, {'lnd_fc_bdt', 'lnd'}, 'lnd_fc_bdt') is None
    assert plan_import.risk_cell({'lnd': 12500.0}, {'lnd'}, 'lnd_fc_bdt') == 12500.0
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        updated = cycle.cycle.resolve_conflicts(
            ident, check_res['revision'],
            {'42': {'status': 'Actionable', 'reason': 'Verified alias LND'}},
            'Reviewer',
        )
    assert updated['classification']['conflicts'] == 0

    # Duplicate batch_index in raw snapshot is rejected on both GET and POST.
    dup = pl.concat([snap, snap.with_columns(pl.lit('Actionable').alias('mitigation_status'))])
    dup.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    dup.write_parquet(run / 'history/snapshot.parquet')
    with pytest.raises(RunError, match='duplicate batch_index'):
        cycle.cycle.conflicts_check(ident)
    with pytest.raises(RunError, match='duplicate batch_index'):
        plan_import.resolve_conflict_decisions(dup, {'42': {'status': 'Actionable', 'reason': 'No'}})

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
from server.runs import Store, snapshot, write_snapshot_excel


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
        write_snapshot_excel(manual, hist / 'snapshot.xlsx')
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
    write_snapshot_excel(saved, stage / 'history/snapshot.xlsx')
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


def test_conflicts_check_recovers_missing_lm_sorts_by_exposure_and_clears_good_plan_placeholder(cycle):
    ident, run = seed(
        cycle,
        ('RSL>10M_Good stock', 'RSL>10M_Good stock', 'RSL>10M_Good stock'),
        plans=['RSL>10M_Good stock ', 'NPD_ will be liquidated', 'Good stock'],
        exposure=0.0, volume=0.0, rsl_days=350, accepted_snapshot=True,
    )
    # Give saved-0000.xlsx real prior-month statuses/plans, then strip lm_* from snapshot
    # (simulating a pre-d77dbf7 snapshot) and vary exposure/RSL across the 3 conflicts.
    prev = pl.read_parquet(run / 'history/saved-0000.parquet').with_columns(
        pl.Series('mitigation_status', ['Actionable', 'RSL>10M_Good stock', None], dtype=pl.String),
        pl.Series('action_plan', ['Sales Push', 'Monitor >10M', None], dtype=pl.String),
    )
    prev.write_excel(run / 'history/saved-0000.xlsx', worksheet='Sheet1', float_precision=15)
    prev.write_parquet(run / 'history/saved-0000.parquet')

    snap = pl.read_parquet(run / 'history/snapshot.parquet').drop('lm_mitigation_status', 'lm_action_plan', 'planning_source').with_columns(
        pl.Series('rsl_days', [232, 340, 400], dtype=pl.Int64),
        pl.Series('exposure_bdt', [0.0, 250000.0, None], dtype=pl.Float64),
        pl.Series('exposure_kl', [0.000045, 0.85, 0.0], dtype=pl.Float64),
        pl.Series('lnd_fc_bdt', [0.0, 10000.0, None], dtype=pl.Float64),
        pl.Series('lnd_fc_kl', [0.0, 0.05, 0.0], dtype=pl.Float64),
        pl.Series('total_closing_stock_bdt', [0.0, 500000.0, None], dtype=pl.Float64),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    cycle.update(ident, plan_state='plan_uploaded',
                 plan_upload={'time': '2026-11-30T10:00:00+00:00', 'revision': 'rev-upload',
                              'uploader': 'sales', 'filename': 'oct.xlsx', 'checks': {}})

    res = cycle.cycle.conflicts_check(ident)
    assert res['plan_filename'] == 'oct.xlsx'
    # Highest BDT first, then positive KL (0 BDT), then missing-exposure row.
    assert [r['batch_index'] for r in res['rows']] == ['item-1-0-0', 'item-0-0-0', 'item-2-0-0']
    # Exposure summary reports known partial total alongside missing count.
    assert res['conflict_exposure'] == {
        'bdt': 250000.0, 'kl': pytest.approx(0.850045),
        'bdt_known_rows': 2, 'bdt_missing_rows': 1,
        'kl_known_rows': 3, 'kl_missing_rows': 0,
    }
    by_key = {r['batch_index']: r for r in res['rows']}
    # Pre-d77dbf7 snapshot recovered real LM values from saved-0000.xlsx.
    assert by_key['item-0-0-0']['lm_mitigation_status'] == 'Actionable'
    assert by_key['item-0-0-0']['lm_action_plan'] == 'Sales Push'
    assert by_key['item-1-0-0']['lm_mitigation_status'] == 'RSL>10M_Good stock'
    assert by_key['item-2-0-0']['lm_mitigation_status'] is None
    assert by_key['item-0-0-0']['source'] == 'returned'
    assert by_key['item-0-0-0']['action_plan_placeholder'] is True
    assert by_key['item-1-0-0']['action_plan_placeholder'] is False
    assert 'Closing stock BDT' in by_key['item-2-0-0']['missing_inputs']
    assert 'requires >10M RSL (rsl_days > 300)' in by_key['item-0-0-0']['issue']
    assert 'has positive exposure or LND' in by_key['item-0-0-0']['issue']

    # Upload review also recovers real LM values from saved-0000.xlsx.
    recheck = check(cycle, ident, returned(cycle, ident))
    review_by_key = {r['batch_index']: r for r in recheck['review']}
    assert review_by_key['item-0-0-0']['lm_mitigation_status'] == 'Actionable'
    assert review_by_key['item-0-0-0']['lm_action_plan'] == 'Sales Push'

    # Resolving clears Good-stock placeholder remarks while preserving real remarks and audit before.
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        cycle.cycle.resolve_conflicts(
            ident, res['revision'],
            {
                'item-0-0-0': {'status': 'Actionable', 'reason': 'Aged below 300d RSL'},
                'item-1-0-0': {'status': 'Actionable', 'reason': 'Positive >10M exposure'},
                'item-2-0-0': {'status': None, 'reason': 'Missing DB landing value'},
            },
            'Reviewer',
        )
    after = {r['batch_index']: r for r in pl.read_parquet(run / 'history/snapshot.parquet').to_dicts()}
    assert after['item-0-0-0']['action_plan'] is None
    assert after['item-1-0-0']['action_plan'] == 'NPD_ will be liquidated'
    assert after['item-2-0-0']['action_plan'] is None
    audit = {d['batch_index']: d for d in json.loads((run / 'plan-audit.json').read_text())['decisions']}
    assert audit['item-0-0-0']['before']['action_plan'] == 'RSL>10M_Good stock '
    assert audit['item-0-0-0']['accepted_plan'] is None
    assert audit['item-1-0-0']['accepted_plan'] == 'NPD_ will be liquidated'


def test_conflicts_check_reports_unavailable_bdt_when_all_conflicts_miss_bdt(cycle):
    ident, _run = seed(cycle, ('RSL>10M_Good stock',), plans=[None], exposure=None, volume=0.25, rsl_days=350)
    res = cycle.cycle.conflicts_check(ident)
    assert res['conflict_exposure']['bdt'] is None
    assert res['conflict_exposure']['bdt_known_rows'] == 0
    assert res['conflict_exposure']['bdt_missing_rows'] == 1
    assert res['conflict_exposure']['kl'] == pytest.approx(0.25)


def test_provisional_partial_in_app_resolution_keeps_untouched_rows_open_to_draft_notes_and_honest_banner(cycle):
    from server import plan_notes

    ident, run = seed(
        cycle,
        ('RSL>10M_Good stock', 'Actionable'),
        plans=['RSL>10M_Good stock', None],
        exposure=25.0, volume=0.5, rsl_days=120, accepted_snapshot=True,
    )
    # Pre-v3 provisional run: neither row is accepted yet (planning_source='previous_exact' / 'blank').
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.Series('planning_source', ['previous_exact', 'blank'], dtype=pl.String),
        pl.Series('mitigation_status', ['RSL>10M_Good stock', None], dtype=pl.String),
        pl.Series('action_plan', ['RSL>10M_Good stock', None], dtype=pl.String),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')

    res = cycle.cycle.conflicts_check(ident)
    assert [r['batch_index'] for r in res['rows']] == ['item-0-0-0']
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        updated = cycle.cycle.resolve_conflicts(
            ident, res['revision'],
            {'item-0-0-0': {'status': 'Actionable', 'reason': 'Resolved conflict'}},
            'Reviewer',
        )
    # Pre-v3 provisional run must NOT be falsely labelled "calculated from current report"
    # or "carried over / new unlabelled" after in-app review.
    assert 'mitigation_calculated_batches' not in (updated.get('summary') or {})
    assert 'mitigation_carried_batches' not in (updated.get('summary') or {})
    assert 'mitigation_unlabelled_batches' not in (updated.get('summary') or {})
    assert updated['view_flag'] == 'Pre-action plan view: current statuses (1 classified, 1 unclassified, 1 reviewed)'

    # Add a meeting draft note touching the untouched row item-1-0-0 and export the workbook.
    pl.DataFrame({
        'batch_index': ['item-0-0-0', 'item-1-0-0'],
        'brand': ['BrandA', 'BrandA'], 'material': ['1', '2'], 'town': ['Dhaka', 'Dhaka'], 'has_plan': [False, False],
    }).write_parquet(run / 'output/rescue_batches.parquet')
    plan_notes.save(run, cycle.get(ident), {
        'page': 'rescue', 'scope': 'sku', 'brand': 'BrandA', 'material': '2',
        'categories': ['Sales push'], 'remarks': 'Call distributor',
    }, 'sales')

    book = openpyxl.load_workbook(cycle.action_plan_path(ident), data_only=True)
    try:
        sheet = book['Sheet1']
        headers = [c.value for c in sheet[1]]
        rows = {
            row[headers.index('batch_index')]: dict(zip(headers, row, strict=True))
            for row in sheet.iter_rows(min_row=2, values_only=True)
        }
    finally:
        book.close()
    # Resolved row keeps its accepted resolution and cleared placeholder plan.
    assert rows['item-0-0-0']['mitigation_status'] == 'Actionable'
    assert rows['item-0-0-0']['action_plan'] is None
    assert rows['item-0-0-0']['planning_source'] == 'accepted'
    # Untouched provisional row stays unaccepted and receives the draft note overlay cleanly!
    assert rows['item-1-0-0']['mitigation_status'] == 'Actionable'
    assert rows['item-1-0-0']['action_plan'] == 'Sales push; Call distributor'
    assert rows['item-1-0-0']['planning_source'] == 'notes'
    assert rows['item-1-0-0']['planning_issue'] is None


def test_s1_pre_upgrade_v3_cached_export_and_pending_check_are_invalidated(cycle):
    from server import plan_import, plan_notes

    assert POLICY_VERSION == 3
    assert plan_import.FORMAT == 4

    ident, run = seed(
        cycle,
        ('RSL>10M_Good stock', 'Actionable'),
        plans=['RSL>10M_Good stock', None],
        exposure=25.0, volume=0.5, rsl_days=120, accepted_snapshot=True,
    )
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.Series('planning_source', ['previous_exact', 'blank'], dtype=pl.String),
        pl.Series('mitigation_status', ['RSL>10M_Good stock', None], dtype=pl.String),
        pl.Series('action_plan', ['RSL>10M_Good stock', None], dtype=pl.String),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')

    # Resolve A in-app, then add a draft note for untouched B.
    res = cycle.cycle.conflicts_check(ident)
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        cycle.cycle.resolve_conflicts(
            ident, res['revision'],
            {'item-0-0-0': {'status': 'Actionable', 'reason': 'Resolved A'}},
            'Reviewer',
        )
    pl.DataFrame({
        'batch_index': ['item-0-0-0', 'item-1-0-0'],
        'brand': ['BrandA', 'BrandA'], 'material': ['1', '2'], 'town': ['Dhaka', 'Dhaka'], 'has_plan': [False, False],
    }).write_parquet(run / 'output/rescue_batches.parquet')
    plan_notes.save(run, cycle.get(ident), {
        'page': 'rescue', 'scope': 'sku', 'brand': 'BrandA', 'material': '2',
        'categories': ['Sales push'], 'remarks': '10 cases',
    }, 'sales')

    # Simulate a pre-upgrade format=3 cached export where untouched B had been mis-treated as accepted.
    fresh_bytes = returned(cycle, ident)
    meta_after = cycle.get(ident)
    old_export_id = meta_after['action_plan_export_id']
    old_sig = {**meta_after['action_plan_signature'], 'format': 3}
    old_identity = {**old_sig, 'run_id': ident, 'export_id': old_export_id}
    # Rewrite stored export identity and cached workbook tag to format=3 (simulating pre-upgrade artifact).
    baseline_json = run / 'exports' / old_export_id / 'baseline.json'
    stored = json.loads(baseline_json.read_text())
    stored['identity'] = old_identity
    baseline_json.write_text(json.dumps(stored))
    book = openpyxl.load_workbook(io.BytesIO(fresh_bytes))
    book[TAG_SHEET].cell(1, 2).value = json.dumps(old_identity, sort_keys=True)
    # Also simulate stale cached output/action_plan.xlsx carrying B's old empty plan under format=3.
    sheet = book['Sheet1']
    headers = {c.value: idx for idx, c in enumerate(sheet[1], start=1) if isinstance(c.value, str)}
    sheet.cell(3, headers['action_plan']).value = None
    sheet.cell(3, headers['mitigation_status']).value = None
    old_buf = io.BytesIO()
    book.save(old_buf)
    book.close()
    old_bytes = old_buf.getvalue()
    (run / 'output/action_plan.xlsx').write_bytes(old_bytes)
    cycle.update(ident, action_plan_format=3, action_plan_signature=old_sig, action_plan_export_id=old_export_id)

    # Returning the pre-upgrade format=3 workbook is rejected with a fresh-download prompt.
    with pytest.raises(RunError, match='download a fresh workbook'):
        check(cycle, ident, old_bytes)

    # An outstanding pending check created under format=3 is also rejected on accept with a fresh-download prompt.
    (run / 'pending-plan.xlsx').write_bytes(old_bytes)
    (run / 'pending-plan.json').write_text(json.dumps({
        'token': 'a' * 32, 'filename': 'old.xlsx', 'counts': {'review': []},
        'signature': old_sig, 'identity': old_identity, 'entries': [],
        'workbook_digest': plan_import.digest(run / 'pending-plan.xlsx'),
    }))
    with pytest.raises(RunError, match='download a fresh workbook'):
        cycle.cycle.accept(ident, 'a' * 32, 'Reviewer')

    # Re-downloading invalidates the format=3 cache and produces a fresh format=4 export with B's draft note.
    upgraded_path = cycle.action_plan_path(ident)
    upgraded_meta = cycle.get(ident)
    assert upgraded_meta['action_plan_format'] == 4
    assert upgraded_meta['action_plan_export_id'] != old_export_id
    book = openpyxl.load_workbook(upgraded_path, data_only=True)
    try:
        sh = book['Sheet1']
        hdrs = [c.value for c in sh[1]]
        rows = {
            r[hdrs.index('batch_index')]: dict(zip(hdrs, r, strict=True))
            for r in sh.iter_rows(min_row=2, values_only=True)
        }
    finally:
        book.close()
    assert rows['item-1-0-0']['planning_source'] == 'notes'
    assert rows['item-1-0-0']['action_plan'] == 'Sales push; 10 cases'
    assert rows['item-1-0-0']['mitigation_status'] == 'Actionable'
    # Checking the fresh format=4 export requires an explicit decision for B's draft prefill.
    recheck = check(cycle, ident, upgraded_path.read_bytes())
    by_key = {r['batch_index']: r for r in recheck['review']}
    assert by_key['item-1-0-0']['requires_resolution'] is True
    assert by_key['item-1-0-0']['proposed_status'] == 'Actionable'


def test_s2_serial_date_history_works_and_settlement_ignores_unusable_history(cycle):
    ident, run = seed(cycle, ('RSL>10M_Good stock',), plans=[None], exposure=20.0, volume=0.5, rsl_days=232)
    # Strip lm_* from snapshot and replace saved-0000 with an Excel-only serial report_date (46326 = 2026-10-31).
    snap = pl.read_parquet(run / 'history/snapshot.parquet').drop('lm_mitigation_status', 'lm_action_plan')
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    (run / 'history/saved-0000.parquet').unlink(missing_ok=True)
    serial_prev = pl.DataFrame({
        'report_date': [46326],
        'batch_index': ['item-0-0-0'],
        'mitigation_status_category': ['Actionable'],
        'action_plan_remarks': ['Serial October push'],
    })
    serial_prev.write_excel(run / 'history/saved-0000.xlsx', worksheet='Sheet1')

    # Conflicts check, settlement check, export, and upload check all parse Excel serial dates cleanly.
    cc = cycle.cycle.conflicts_check(ident)
    assert cc['history_warning'] is None
    assert cc['rows'][0]['lm_mitigation_status'] == 'Actionable'
    assert cc['rows'][0]['lm_action_plan'] == 'Serial October push'
    sc = cycle.cycle.settlement_check(ident)
    assert sc['conflicts'] == 1
    exported_bytes = returned(cycle, ident)
    recheck = check(cycle, ident, exported_bytes)
    assert recheck['review'][0]['lm_action_plan'] == 'Serial October push'

    # Corrupt saved-0000 alongside a valid earlier September file: never silently pick September,
    # surface specific diagnostics, and keep settlement_check independent of saved-*.xlsx.
    (run / 'history/saved-0000.parquet').unlink(missing_ok=True)
    pl.DataFrame({
        'report_date': ['not-a-date'], 'batch_index': ['item-0-0-0'],
        'mitigation_status': ['Actionable'], 'action_plan': ['Broken'],
    }).write_excel(run / 'history/saved-0000.xlsx', worksheet='Sheet1')
    pl.DataFrame({
        'report_date': [date(2026, 9, 30)], 'batch_index': ['item-0-0-0'],
        'mitigation_status': ['Incorrect Stock'], 'action_plan': ['Wrong September month'],
    }).write_excel(run / 'history/saved-0001.xlsx', worksheet='Sheet1')

    assert cycle.cycle.settlement_check(ident)['conflicts'] == 1
    cc_bad = cycle.cycle.conflicts_check(ident)
    assert cc_bad['history_warning'] is not None and 'saved-0000.xlsx' in cc_bad['history_warning']
    assert cc_bad['rows'][0]['lm_action_plan'] is None
    cycle.update(ident, action_plan_format=0, action_plan_signature=None)
    with pytest.raises(RunError, match='saved-0000.xlsx'):
        cycle.action_plan_path(ident)


def test_s3_exact_key_lm_projection_overrides_v2_fallback_recovers_mixed_and_respects_override(cycle):
    ident, run = seed(
        cycle,
        ('RSL>10M_Good stock', 'RSL>10M_Good stock', 'RSL>10M_Good stock'),
        plans=[None, None, None], exposure=25.0, volume=0.5, rsl_days=232,
    )
    # Prior frozen history has shortened-key item-0-1-2 (NOT item-0-0-0) plus exact matches for item-1-0-0 and item-2-0-0.
    prev = pl.read_parquet(run / 'history/saved-0000.parquet').with_columns(
        pl.Series('batch_index', ['item-0-1-2', 'item-1-0-0', 'item-2-0-0'], dtype=pl.String),
        pl.Series('mitigation_status', ['Actionable', 'Not actionable', 'Incorrect Stock'], dtype=pl.String),
        pl.Series('action_plan', ['Rotate 40 cases', 'Exact item 1 plan', 'Exact item 2 plan'], dtype=pl.String),
    )
    prev.write_excel(run / 'history/saved-0000.xlsx', worksheet='Sheet1', float_precision=15)
    prev.write_parquet(run / 'history/saved-0000.parquet')

    # V2 snapshot persisted previous_fallback LM on item-0-0-0, omitted LM on item-1-0-0 (mixed), and kept item-2-0-0.
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.Series('planning_source', ['previous_fallback', 'previous_exact', 'previous_exact'], dtype=pl.String),
        pl.Series('lm_mitigation_status', ['Actionable', None, 'Incorrect Stock'], dtype=pl.String),
        pl.Series('lm_action_plan', ['Rotate 40 cases', None, 'Exact item 2 plan'], dtype=pl.String),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')

    # With frozen prior history present, resolver, upload review and export all share exact-key LM.
    cc = {r['batch_index']: r for r in cycle.cycle.conflicts_check(ident)['rows']}
    assert cc['item-0-0-0']['lm_mitigation_status'] is None and cc['item-0-0-0']['lm_action_plan'] is None
    assert cc['item-0-0-0']['lm_fallback'] is False
    assert cc['item-1-0-0']['lm_mitigation_status'] == 'Not actionable'
    assert cc['item-1-0-0']['lm_action_plan'] == 'Exact item 1 plan'
    assert cc['item-2-0-0']['lm_action_plan'] == 'Exact item 2 plan'

    exported_bytes = returned(cycle, ident)
    recheck = {r['batch_index']: r for r in check(cycle, ident, exported_bytes)['review']}
    assert recheck['item-0-0-0']['lm_mitigation_status'] is None and recheck['item-0-0-0']['lm_action_plan'] is None
    assert recheck['item-1-0-0']['lm_action_plan'] == 'Exact item 1 plan'
    assert recheck['item-2-0-0']['lm_action_plan'] == 'Exact item 2 plan'

    book = openpyxl.load_workbook(io.BytesIO(exported_bytes), data_only=True)
    try:
        sh = book['Sheet1']
        hdrs = [c.value for c in sh[1]]
        exp_rows = {
            r[hdrs.index('batch_index')]: dict(zip(hdrs, r, strict=True))
            for r in sh.iter_rows(min_row=2, values_only=True)
        }
    finally:
        book.close()
    assert exp_rows['item-0-0-0']['lm_action_plan'] is None
    assert exp_rows['item-1-0-0']['lm_action_plan'] == 'Exact item 1 plan'

    # When frozen prior history is absent, saved fallback is explicitly distinguished while legitimate saved LM stays.
    (run / 'history/saved-0000.xlsx').unlink()
    (run / 'history/saved-0000.parquet').unlink()
    cycle.update(ident, action_plan_format=0, action_plan_signature=None)
    cc_no_hist = {r['batch_index']: r for r in cycle.cycle.conflicts_check(ident)['rows']}
    assert cc_no_hist['item-0-0-0']['lm_action_plan'] == 'Rotate 40 cases'
    assert cc_no_hist['item-0-0-0']['lm_fallback'] is True
    assert cc_no_hist['item-2-0-0']['lm_action_plan'] == 'Exact item 2 plan'
    assert cc_no_hist['item-2-0-0']['lm_fallback'] is False
    exp_no_hist = returned(cycle, ident)
    recheck_no_hist = {r['batch_index']: r for r in check(cycle, ident, exp_no_hist)['review']}
    assert recheck_no_hist['item-0-0-0']['lm_fallback'] is True
    assert recheck_no_hist['item-2-0-0']['lm_fallback'] is False
    book = openpyxl.load_workbook(io.BytesIO(exp_no_hist), data_only=True)
    try:
        sh = book['Sheet1']
        hdrs = [c.value for c in sh[1]]
        exp_rows_no_hist = {
            r[hdrs.index('batch_index')]: dict(zip(hdrs, r, strict=True))
            for r in sh.iter_rows(min_row=2, values_only=True)
        }
    finally:
        book.close()
    assert exp_rows_no_hist['item-0-0-0']['lm_action_plan'] is None
    assert exp_rows_no_hist['item-2-0-0']['lm_action_plan'] == 'Exact item 2 plan'

    # Explicit history_override clears LM across resolver, upload review and export.
    cycle.update(ident, history_override=True, action_plan_format=0, action_plan_signature=None)
    cc_override = {r['batch_index']: r for r in cycle.cycle.conflicts_check(ident)['rows']}
    assert all(r['lm_mitigation_status'] is None and r['lm_action_plan'] is None and r['lm_fallback'] is False for r in cc_override.values())
    exp_override = returned(cycle, ident)
    recheck_override = {r['batch_index']: r for r in check(cycle, ident, exp_override)['review']}
    assert all(r['lm_mitigation_status'] is None and r['lm_action_plan'] is None for r in recheck_override.values())


def test_s4_legacy_banner_clears_stale_keys_and_honest_missing_source_fallback(cycle):
    ident, run = seed(
        cycle,
        ('RSL>10M_Good stock', 'RSL>10M_Good stock'),
        plans=[None, None], exposure=25.0, volume=0.5, rsl_days=232,
    )
    snap = pl.read_parquet(run / 'history/snapshot.parquet').drop('planning_source')
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    # Inject stale mutually exclusive summary keys from pre-upgrade metadata.
    cycle.update(ident, summary={
        'mitigation_calculated_batches': 2, 'mitigation_unclassified_batches': 0,
        'mitigation_carried_batches': 2, 'mitigation_unlabelled_batches': 0,
    })

    # Missing planning_source on legacy provisional run shows legacy_provisional (never previous_exact).
    cc = cycle.cycle.conflicts_check(ident)
    assert all(r['source'] == 'legacy_provisional' for r in cc['rows'])
    # Under history_override, missing planning_source shows source_unavailable.
    cycle.update(ident, history_override=True)
    cc_override = cycle.cycle.conflicts_check(ident)
    assert all(r['source'] == 'source_unavailable' for r in cc_override['rows'])
    cycle.update(ident, history_override=False)

    # Resolve row 0 as Actionable and clear row 1 to Unclassified.
    cc = cycle.cycle.conflicts_check(ident)
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        updated = cycle.cycle.resolve_conflicts(
            ident, cc['revision'],
            {
                'item-0-0-0': {'status': 'Actionable', 'reason': 'Confirmed positive exposure'},
                'item-1-0-0': {'status': None, 'reason': 'Cleared pending review'},
            },
            'Reviewer',
        )
    summary = updated['summary']
    assert 'mitigation_calculated_batches' not in summary
    assert 'mitigation_carried_batches' not in summary
    assert 'mitigation_unlabelled_batches' not in summary
    assert updated['view_flag'] == 'Pre-action plan view: current statuses (1 classified, 1 unclassified, 2 reviewed)'
    # Reloading via store.get() must NOT backfill obsolete carried/unlabelled keys.
    reloaded = cycle.get(ident)
    assert 'mitigation_carried_batches' not in reloaded['summary']
    assert reloaded['view_flag'] == 'Pre-action plan view: current statuses (1 classified, 1 unclassified, 2 reviewed)'


def test_s6_conflicts_check_distinguishes_invalid_from_missing_inputs(cycle):
    ident, run = seed(cycle, ('RSL>10M_Good stock', 'RSL>10M_Good stock'), plans=[None, None], exposure=0.0, volume=0.0, rsl_days=350)
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.Series('total_closing_stock_bdt', [-50.0, None], dtype=pl.Float64),
        pl.Series('avg_sec_m', [-1.0, -0.5], dtype=pl.Float64),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    by_key = {r['batch_index']: r for r in cycle.cycle.conflicts_check(ident)['rows']}
    assert by_key['item-0-0-0']['missing_inputs'] == []
    assert by_key['item-0-0-0']['invalid_inputs'] == ['Closing stock BDT', 'Sales rate (avg_sec_m)']
    assert by_key['item-1-0-0']['missing_inputs'] == ['Closing stock BDT']
    assert by_key['item-1-0-0']['invalid_inputs'] == ['Sales rate (avg_sec_m)']


def test_b1_settlement_check_unclassified_exposure_covers_unavailable_zero_mixed_and_none(cycle):
    # Case 1: all-unpriced Unclassified row -> bdt is None (never 0.0), known_rows=0, missing_rows=1.
    ident1, run1 = seed(cycle, (None, 'Actionable'), plans=[None, None], exposure=0.0, volume=0.0, rsl_days=350)
    snap1 = pl.read_parquet(run1 / 'history/snapshot.parquet').with_columns(
        pl.Series('exposure_bdt', [None, 195000.0], dtype=pl.Float64),
        pl.Series('exposure_kl', [0.433333, 0.433333], dtype=pl.Float64),
        pl.Series('total_closing_stock_bdt', [None, 300000.0], dtype=pl.Float64),
    )
    snap1.write_excel(run1 / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap1.write_parquet(run1 / 'history/snapshot.parquet')
    sc1 = cycle.cycle.settlement_check(ident1)
    assert sc1['without_status'] == 1
    assert sc1['unclassified_exposure'] == {
        'bdt': None, 'kl': pytest.approx(0.433333),
        'bdt_known_rows': 0, 'bdt_missing_rows': 1,
        'kl_known_rows': 1, 'kl_missing_rows': 0,
    }
    assert sc1['coverage']['units']['bdt']['unclassified_known_rows'] == 0
    assert sc1['coverage']['units']['bdt']['unclassified_missing_rows'] == 1

    # Case 2: genuine zero Unclassified row -> bdt is 0.0 with known_rows=1.
    ident2, _ = seed(cycle, (None,), plans=[None], exposure=0.0, volume=0.0, rsl_days=350)
    sc2 = cycle.cycle.settlement_check(ident2)
    assert sc2['unclassified_exposure'] == {
        'bdt': 0.0, 'kl': 0.0,
        'bdt_known_rows': 1, 'bdt_missing_rows': 0,
        'kl_known_rows': 1, 'kl_missing_rows': 0,
    }

    # Case 3: mixed priced + unpriced Unclassified rows -> partial sum with missing count.
    ident3, run3 = seed(cycle, (None, None), plans=[None, None], exposure=0.0, volume=0.0, rsl_days=350)
    snap3 = pl.read_parquet(run3 / 'history/snapshot.parquet').with_columns(
        pl.Series('exposure_bdt', [2500.0, None], dtype=pl.Float64),
        pl.Series('exposure_kl', [0.125, 0.433], dtype=pl.Float64),
    )
    snap3.write_excel(run3 / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap3.write_parquet(run3 / 'history/snapshot.parquet')
    sc3 = cycle.cycle.settlement_check(ident3)
    assert sc3['unclassified_exposure'] == {
        'bdt': pytest.approx(2500.0), 'kl': pytest.approx(0.558),
        'bdt_known_rows': 1, 'bdt_missing_rows': 1,
        'kl_known_rows': 2, 'kl_missing_rows': 0,
    }

    # Case 4: no Unclassified rows -> without_status=0 and zero known/missing counts.
    ident4, _ = seed(cycle, ('Actionable',), plans=[None], exposure=100.0, volume=0.5, rsl_days=200)
    sc4 = cycle.cycle.settlement_check(ident4)
    assert sc4['without_status'] == 0
    assert sc4['unclassified_exposure'] == {
        'bdt': None, 'kl': None,
        'bdt_known_rows': 0, 'bdt_missing_rows': 0,
        'kl_known_rows': 0, 'kl_missing_rows': 0,
    }


def test_b2_legacy_diverged_snapshot_facts_authoritative_across_download_review_and_settlement(cycle):
    ident, run = seed(cycle, ('RSL>10M_Good stock',), plans=[None], exposure=12.0, volume=0.1, rsl_days=350)
    # Diverge frozen snapshot measures from inferred_report.parquet (same batch identity & dates).
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.lit(3000.0).alias('exposure_bdt'),
        pl.lit(2.5).alias('exposure_kl'),
        pl.lit(500.0).alias('lnd_fc_bdt'),
        pl.lit(0.4).alias('lnd_fc_kl'),
        pl.lit(232).alias('rsl_days'),
        pl.lit('6M - 10M').alias('rsl_group'),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')

    # Download must export authoritative snapshot measures (3000 BDT, 2.5 KL, 500 LND, 232d RSL), not 12 BDT.
    exported_bytes = returned(cycle, ident)
    book = openpyxl.load_workbook(io.BytesIO(exported_bytes), data_only=True)
    try:
        sh = book['Sheet1']
        hdrs = [c.value for c in sh[1]]
        got = dict(zip(hdrs, [c.value for c in sh[2]], strict=True))
    finally:
        book.close()
    assert got['exposure_bdt'] == pytest.approx(3000.0)
    assert got['exposure_kl'] == pytest.approx(2.5)
    assert got['lnd_fc_bdt'] == pytest.approx(500.0)
    assert got['lnd_fc_kl'] == pytest.approx(0.4)
    assert got['rsl_days'] == 232
    assert got['rsl_group'] == '6M - 10M'

    # Resolver, upload review (with 0 protected changes on unmodified return), and settlement all agree.
    cc = cycle.cycle.conflicts_check(ident)['rows'][0]
    assert cc['exposure_bdt'] == pytest.approx(3000.0) and cc['lnd_fc_bdt'] == pytest.approx(500.0) and cc['rsl_days'] == 232
    recheck = check(cycle, ident, exported_bytes)
    assert recheck['protected_changes'] == 0
    rev = recheck['review'][0]
    assert rev['exposure_bdt'] == pytest.approx(3000.0) and rev['lnd_fc_bdt'] == pytest.approx(500.0) and rev['rsl_days'] == 232
    sc = cycle.cycle.settlement_check(ident)
    assert sc['coverage']['units']['bdt']['known_total'] == pytest.approx(3000.0)
    assert sc['coverage']['units']['kl']['known_total'] == pytest.approx(2.5)

    # Incompatible identity (e.g. Town mismatch or batch set mismatch) fails explicitly on export.
    bad_town = snap.with_columns(pl.lit('Chittagong').alias('Town'))
    bad_town.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    bad_town.write_parquet(run / 'history/snapshot.parquet')
    cycle.update(ident, action_plan_format=0, action_plan_signature=None)
    with pytest.raises(RunError, match='disagree on identity column Town'):
        cycle.action_plan_path(ident)

    bad_key = snap.with_columns(pl.lit('other-key').alias('batch_index'))
    bad_key.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    bad_key.write_parquet(run / 'history/snapshot.parquet')
    with pytest.raises(RunError, match='batch identities differ'):
        cycle.action_plan_path(ident)


def test_b3_workbook_accept_audit_preserves_original_provenance_and_issues(cycle):
    ident, run = seed(cycle, ('Actionable', 'Not actionable'), plans=['Prior A', None], exposure=25.0, volume=0.5, rsl_days=200)
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.Series('planning_source', ['previous_exact', None], dtype=pl.String),
        pl.Series('planning_issue', ['Original carry note', None], dtype=pl.String),
        pl.Series('original_status', ['Actionable - Sales push', 'Not actionable'], dtype=pl.String),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')

    content = returned(cycle, ident, {
        0: {'mitigation_status': 'Incorrect Stock', 'action_plan': 'Updated A'},
        1: {'mitigation_status': 'Actionable', 'action_plan': 'Updated B'},
    })
    checked = check(cycle, ident, content)
    accept(cycle, ident, checked, {
        'item-0-0-0': {'choice': 'use'},
        'item-1-0-0': {'choice': 'use'},
    })
    audit = {d['batch_index']: d for d in json.loads((run / 'plan-audit.json').read_text())['decisions']}
    assert audit['item-0-0-0']['before']['planning_source'] == 'previous_exact'
    assert audit['item-0-0-0']['before']['planning_issue'] == 'Original carry note'
    assert audit['item-0-0-0']['before']['original_status'] == 'Actionable - Sales push'
    assert audit['item-1-0-0']['before']['planning_source'] is None


def test_b4_alias_only_and_mixed_alias_snapshots_normalize_on_publication(cycle):
    # Case 1: alias-only snapshot (mitigation_status_category & action_plan_remarks) resolved in-app.
    ident, run = seed(
        cycle,
        ('RSL>10M_Good stock', 'RSL>10M_Good stock'),
        plans=['Good stock', 'Good stock; rotate 9 cases'],
        exposure=25.0, volume=0.5, rsl_days=232,
    )
    alias_only = (
        pl.read_parquet(run / 'history/snapshot.parquet')
        .rename({'mitigation_status': 'mitigation_status_category', 'action_plan': 'action_plan_remarks'})
        .with_columns(pl.lit('Good stock').alias('mitigation_status_category'))
    )
    alias_only.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    alias_only.write_parquet(run / 'history/snapshot.parquet')

    cc = cycle.cycle.conflicts_check(ident)
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        cycle.cycle.resolve_conflicts(
            ident, cc['revision'],
            {
                'item-0-0-0': {'status': 'Actionable', 'reason': 'Resolve placeholder row'},
                'item-1-0-0': {'status': 'Actionable', 'reason': 'Resolve real remark row'},
            },
            'Reviewer',
        )
    after_pq = pl.read_parquet(run / 'history/snapshot.parquet')
    after_xlsx = pl.read_excel(run / 'history/snapshot.xlsx')
    for frame in (after_pq, after_xlsx):
        assert 'mitigation_status_category' not in frame.columns
        assert 'action_plan_remarks' not in frame.columns
        assert frame['mitigation_status'].to_list() == ['Actionable', 'Actionable']
        assert frame['action_plan'].to_list() == [None, 'Good stock; rotate 9 cases']
    # Immutable audit retains raw legacy aliases.
    audit = {d['batch_index']: d for d in json.loads((run / 'plan-audit.json').read_text())['decisions']}
    assert audit['item-0-0-0']['before']['mitigation_status_category'] == 'Good stock'
    assert audit['item-0-0-0']['before']['action_plan_remarks'] == 'Good stock'
    assert audit['item-1-0-0']['before']['action_plan_remarks'] == 'Good stock; rotate 9 cases'

    # Case 2: mixed canonical + stale legacy alias on an untouched explicit-blank row must NEVER resurrect alias.
    ident2, run2 = seed(
        cycle,
        ('RSL>10M_Good stock', None),
        plans=['Good stock', None],
        exposure=25.0, volume=0.5, rsl_days=232,
    )
    mixed = pl.read_parquet(run2 / 'history/snapshot.parquet').with_columns(
        pl.Series('mitigation_status_category', ['Good stock', 'Good stock'], dtype=pl.String),
        pl.Series('action_plan_remarks', ['Stale A', 'Stale B'], dtype=pl.String),
    )
    mixed.write_excel(run2 / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    mixed.write_parquet(run2 / 'history/snapshot.parquet')
    cc2 = cycle.cycle.conflicts_check(ident2)
    assert [r['batch_index'] for r in cc2['rows']] == ['item-0-0-0']
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        cycle.cycle.resolve_conflicts(
            ident2, cc2['revision'],
            {'item-0-0-0': {'status': 'Actionable', 'reason': 'Resolve conflict only'}},
            'Reviewer',
        )
    after2 = pl.read_parquet(run2 / 'history/snapshot.parquet')
    assert 'mitigation_status_category' not in after2.columns
    assert 'action_plan_remarks' not in after2.columns
    assert after2['mitigation_status'].to_list() == ['Actionable', None]
    assert after2['action_plan'].to_list() == [None, None]

    # Case 3: workbook acceptance also drops stale legacy alias columns while keeping raw originals in audit.
    ident3, run3 = seed(cycle, ('RSL>10M_Good stock',), plans=['Push'], exposure=25.0, volume=0.5, rsl_days=232)
    with_stale = pl.read_parquet(run3 / 'history/snapshot.parquet').with_columns(
        pl.lit('Good stock').alias('mitigation_status_category'),
        pl.lit('Legacy remark').alias('action_plan_remarks'),
    )
    with_stale.write_excel(run3 / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    with_stale.write_parquet(run3 / 'history/snapshot.parquet')
    checked3 = check(cycle, ident3, returned(cycle, ident3, {0: {'mitigation_status': 'Actionable'}}))
    accept(cycle, ident3, checked3, {'item-0-0-0': {'choice': 'use'}})
    after3 = pl.read_parquet(run3 / 'history/snapshot.parquet')
    assert 'mitigation_status_category' not in after3.columns
    assert 'action_plan_remarks' not in after3.columns
    assert after3['mitigation_status'].to_list() == ['Actionable']
    audit3 = json.loads((run3 / 'plan-audit.json').read_text())['decisions'][0]
    assert audit3['before']['mitigation_status_category'] == 'Good stock'
    assert audit3['before']['action_plan_remarks'] == 'Legacy remark'


def test_s3_fallback_lm_persists_across_second_cycle_both_paths_without_prior_file(cycle):
    def read_export_rows(run_id: str) -> dict[str, dict]:
        book = openpyxl.load_workbook(cycle.action_plan_path(run_id), data_only=True)
        try:
            sheet = book['Sheet1']
            headers = [c.value for c in sheet[1]]
            return {
                str(r[headers.index('batch_index')]): dict(zip(headers, r, strict=True))
                for r in sheet.iter_rows(min_row=2, values_only=True)
            }
        finally:
            book.close()

    # Path A: in-app resolution -> second download -> workbook review -> accept -> third download & review.
    ident, run = seed(
        cycle,
        ('RSL>10M_Good stock', 'RSL>10M_Good stock', 'RSL>10M_Good stock'),
        plans=[None, None, None], exposure=25.0, volume=0.5, rsl_days=200,
    )
    for prior in (run / 'history').glob('saved-*'):
        prior.unlink()
    snap = pl.read_parquet(run / 'history/snapshot.parquet').drop('lm_source', strict=False).with_columns(
        pl.Series('planning_source', ['previous_fallback', 'previous_fallback', 'previous_exact'], dtype=pl.String),
        pl.Series('lm_mitigation_status', ['Actionable', 'Not actionable', 'Incorrect Stock'], dtype=pl.String),
        pl.Series('lm_action_plan', ['Fallback A', 'Fallback B', 'Exact C'], dtype=pl.String),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    cycle.update(ident, action_plan_format=0, action_plan_signature=None)

    cc1 = cycle.cycle.conflicts_check(ident)
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        cycle.cycle.resolve_conflicts(
            ident, cc1['revision'],
            {'item-0-0-0': {'status': 'Actionable', 'reason': 'Resolve A in app'}},
            'Reviewer',
        )
    after_in_app = pl.read_parquet(run / 'history/snapshot.parquet')
    assert after_in_app['planning_source'].to_list() == ['accepted', 'previous_fallback', 'previous_exact']
    assert after_in_app['lm_source'].to_list() == ['fallback', 'fallback', 'exact']

    # Second download after in-app resolution still omits fallback LM for BOTH resolved A and untouched B, keeping exact C.
    exp1 = read_export_rows(ident)
    assert exp1['item-0-0-0']['lm_action_plan'] is None and exp1['item-0-0-0']['lm_mitigation_status'] is None
    assert exp1['item-1-0-0']['lm_action_plan'] is None and exp1['item-1-0-0']['lm_mitigation_status'] is None
    assert exp1['item-2-0-0']['lm_action_plan'] == 'Exact C' and exp1['item-2-0-0']['lm_mitigation_status'] == 'Incorrect Stock'

    # Workbook check + accept (edit A plan, keep B conflict, set C) must keep lm_source independently.
    chk1 = check(cycle, ident, returned(cycle, ident, {0: {'action_plan': 'Updated A'}}))
    rev1 = {r['batch_index']: r for r in chk1['review']}
    assert rev1['item-0-0-0']['lm_fallback'] is True
    assert rev1['item-1-0-0']['lm_fallback'] is True
    assert rev1['item-2-0-0']['lm_fallback'] is False
    accept(cycle, ident, chk1, {
        'item-1-0-0': {'choice': 'keep', 'reason': 'Keep B conflict'},
        'item-2-0-0': {'choice': 'set', 'status': 'Actionable', 'reason': 'Set C'},
    })
    after_accept = pl.read_parquet(run / 'history/snapshot.parquet')
    assert after_accept['planning_source'].to_list() == ['accepted', 'accepted', 'accepted']
    assert after_accept['lm_source'].to_list() == ['fallback', 'fallback', 'exact']

    # Third download, second check, and second conflicts_check all still know A & B are fallback while C is exact.
    exp2 = read_export_rows(ident)
    assert exp2['item-0-0-0']['lm_action_plan'] is None and exp2['item-0-0-0']['lm_mitigation_status'] is None
    assert exp2['item-1-0-0']['lm_action_plan'] is None and exp2['item-1-0-0']['lm_mitigation_status'] is None
    assert exp2['item-2-0-0']['lm_action_plan'] == 'Exact C'

    cc2 = {r['batch_index']: r for r in cycle.cycle.conflicts_check(ident)['rows']}
    assert cc2['item-1-0-0']['lm_action_plan'] == 'Fallback B'
    assert cc2['item-1-0-0']['lm_fallback'] is True

    chk2 = check(cycle, ident, returned(cycle, ident, {0: {'action_plan': 'Second edit A'}, 2: {'action_plan': 'Edit C'}}))
    rev2 = {r['batch_index']: r for r in chk2['review']}
    assert rev2['item-0-0-0']['lm_fallback'] is True
    assert rev2['item-1-0-0']['lm_fallback'] is True
    assert rev2['item-2-0-0']['lm_fallback'] is False


def test_b2_thin_snapshot_dependent_shares_legacy_aliases_and_strict_dates(cycle):
    def read_export_rows(run_id: str) -> list[dict]:
        book = openpyxl.load_workbook(cycle.action_plan_path(run_id), data_only=True)
        try:
            sheet = book['Sheet1']
            headers = [c.value for c in sheet[1]]
            return [dict(zip(headers, r, strict=True)) for r in sheet.iter_rows(min_row=2, values_only=True)]
        finally:
            book.close()

    # 1. Thin snapshot (absent rsl_days and LND/stock/demand inputs): export diagnostics match resolver & settlement.
    ident_thin, run_thin = seed(cycle, ('RSL>10M_Good stock',), plans=[None], exposure=0.0, volume=0.0, rsl_days=400)
    thin_snap = pl.read_parquet(run_thin / 'history/snapshot.parquet').select(
        'batch_index', 'report_date', 'exposure_bdt', 'exposure_kl', 'mitigation_status', 'action_plan', 'planning_source',
    )
    thin_snap.write_excel(run_thin / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    thin_snap.write_parquet(run_thin / 'history/snapshot.parquet')
    cycle.update(ident_thin, action_plan_format=0, action_plan_signature=None)

    assert cycle.cycle.conflicts_check(ident_thin)['conflicts'] == 0
    assert cycle.cycle.settlement_check(ident_thin)['conflicts'] == 0
    thin_row = read_export_rows(ident_thin)[0]
    assert thin_row['rsl_days'] is None
    assert thin_row['classification_conflict'] is False
    assert thin_row['classification_issue'] is None

    # 2. Absent dependent shares / derived schedule columns stay None instead of stale inferred values.
    ident_share, run_share = seed(cycle, ('RSL>10M_Good stock', 'RSL>10M_Good stock'), exposure=12.0, volume=1.0, rsl_days=200)
    rep_share = pl.read_parquet(run_share / 'output/inferred_report.parquet').with_columns(
        pl.lit(0.12).alias('exposure_bdt_%'),
        pl.lit(0.08).alias('lnd_fc_bdt_%'),
        pl.lit(42.0).alias('consumable_bdt'),
        pl.lit(15.0).alias('doh'),
    )
    rep_share.write_parquet(run_share / 'output/inferred_report.parquet')
    snap_share = pl.read_parquet(run_share / 'history/snapshot.parquet').with_columns(
        pl.Series('exposure_bdt', [None, 3500.0], dtype=pl.Float64),
        pl.Series('lnd_fc_bdt', [None, 900.0], dtype=pl.Float64),
    )
    snap_share.write_excel(run_share / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap_share.write_parquet(run_share / 'history/snapshot.parquet')
    cycle.update(ident_share, action_plan_format=0, action_plan_signature=None)
    share_rows = read_export_rows(ident_share)
    assert [r['exposure_bdt'] for r in share_rows] == [None, 3500.0]
    assert [r['lnd_fc_bdt'] for r in share_rows] == [None, 900.0]
    assert [r['exposure_bdt_%'] for r in share_rows] == [None, None]
    assert [r['lnd_fc_bdt_%'] for r in share_rows] == [None, None]
    assert [r['consumable_bdt'] for r in share_rows] == [None, None]
    assert [r['doh'] for r in share_rows] == [None, None]

    # 3. Legacy alias destination columns in report populate from canonical snapshot; redundant aliases drop.
    ident_alias, run_alias = seed(cycle, ('RSL>10M_Good stock',), exposure=12.0, volume=1.0, rsl_days=200)
    rep_legacy = pl.read_parquet(run_alias / 'output/inferred_report.parquet').rename({
        'exposure_bdt': 'exposure', 'lnd_fc_bdt': 'lnd',
    })
    rep_legacy.write_parquet(run_alias / 'output/inferred_report.parquet')
    snap_canon = pl.read_parquet(run_alias / 'history/snapshot.parquet').with_columns(
        pl.lit(3000.0).alias('exposure_bdt'), pl.lit(450.0).alias('lnd_fc_bdt'),
    )
    snap_canon.write_excel(run_alias / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap_canon.write_parquet(run_alias / 'history/snapshot.parquet')
    cycle.update(ident_alias, action_plan_format=0, action_plan_signature=None)
    alias_row = read_export_rows(ident_alias)[0]
    assert alias_row['exposure'] == 3000.0 and alias_row['lnd'] == 450.0

    # Mixed canonical + stale alias in report: keep canonical authoritative measure and drop redundant alias.
    rep_mixed = rep_legacy.rename({'exposure': 'exposure_bdt', 'lnd': 'lnd_fc_bdt'}).with_columns(
        pl.lit(220.0).alias('exposure'),
    )
    rep_mixed.write_parquet(run_alias / 'output/inferred_report.parquet')
    cycle.update(ident_alias, action_plan_format=0, action_plan_signature=None)
    mixed_row = read_export_rows(ident_alias)[0]
    assert mixed_row['exposure_bdt'] == 3000.0
    assert 'exposure' not in mixed_row

    # 4. Both snapshot and report carrying a wrong date under run metadata fail explicitly.
    ident_dt, run_dt = seed(cycle, ('RSL>10M_Good stock',), exposure=12.0, volume=1.0, rsl_days=200)
    wrong_day = date(2026, 9, 30)
    pl.read_parquet(run_dt / 'output/inferred_report.parquet').with_columns(
        pl.lit((wrong_day - date(1899, 12, 30)).days).alias('report_date'),
    ).write_parquet(run_dt / 'output/inferred_report.parquet')
    wrong_snap = pl.read_parquet(run_dt / 'history/snapshot.parquet').with_columns(pl.lit(wrong_day).alias('report_date'))
    wrong_snap.write_excel(run_dt / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    wrong_snap.write_parquet(run_dt / 'history/snapshot.parquet')
    cycle.update(ident_dt, action_plan_format=0, action_plan_signature=None)
    with pytest.raises(RunError, match='report date differs from this run'):
        cycle.action_plan_path(ident_dt)


def test_s4_pre_upgrade_multi_revision_derives_cumulative_reviewed_count(cycle):
    from server.meta import decorate

    ident, run = seed(
        cycle, ('Actionable', 'Not actionable', 'Incorrect Stock'),
        plans=['A', 'B', 'C'], exposure=25.0, volume=0.5, rsl_days=200,
    )
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.Series('planning_source', ['accepted', 'accepted', 'calculated'], dtype=pl.String),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    stat = (run / 'history/snapshot.parquet').stat()

    # Pre-upgrade meta: cached summary.classification lacks "reviewed", and last_conflict_resolution.resolved=1.
    meta_path = run / 'meta.json'
    raw_meta = json.loads(meta_path.read_text())
    raw_meta['accepted_revision'] = 'rev-2'
    raw_meta['last_conflict_resolution'] = {'revision': 'rev-2', 'resolved': 1, 'user': 'Reviewer', 'time': '2026-12-01T00:00:00Z'}
    raw_meta['summary'] = {
        'classification_policy': POLICY_VERSION,
        'classification_snapshot_mtime': stat.st_mtime_ns,
        'classification_snapshot_size': stat.st_size,
        'classification': {'rows': 3, 'conflicts': 0, 'unclassified': 0, 'unknown_status': 0, 'classified': 3},
        'mitigation_classified_batches': 3,
        'mitigation_unclassified_batches': 0,
    }
    meta_path.write_text(json.dumps(raw_meta, indent=1))
    cycle._classification_cache.pop(ident, None)

    loaded = cycle.get(ident)
    assert loaded['classification']['reviewed'] == 2
    assert loaded['view_flag'] == 'Pre-action plan view: current statuses (3 classified, 0 unclassified, 2 reviewed)'

    # Standalone decorate() without live classification omits reviewed count instead of misreporting single-request 1.
    standalone = decorate(dict(raw_meta))
    assert standalone['view_flag'] == 'Pre-action plan view: current statuses (3 classified, 0 unclassified)'


def test_b3_raw_audit_preserves_original_issue_and_null_original_status_separately_from_diagnostics(cycle):
    # Path 1: workbook accept
    ident, run = seed(cycle, ('RSL>10M_Good stock',), plans=['Push'], exposure=25.0, volume=0.5, rsl_days=232)
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.lit('Good stock has positive exposure or LND').alias('classification_issue'),
        pl.lit('Original carry note').alias('planning_issue'),
        pl.lit(None, dtype=pl.String).alias('original_status'),
    )
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')

    checked = check(cycle, ident, returned(cycle, ident))
    accept(cycle, ident, checked, {'item-0-0-0': {'choice': 'keep', 'reason': 'Inspect raw audit'}})
    book_entry = json.loads((run / 'plan-audit.json').read_text())['decisions'][0]
    assert book_entry['before']['classification_issue'] == 'Good stock has positive exposure or LND'
    assert book_entry['before']['planning_issue'] == 'Original carry note'
    assert book_entry['before']['original_status'] is None
    assert book_entry['before_diagnostics']['classification_conflict'] is True
    assert 'rsl_days > 300' in book_entry['before_diagnostics']['classification_issue']
    assert 'positive exposure or LND' in book_entry['before_diagnostics']['classification_issue']

    # Path 2: in-app conflict resolution
    ident2, run2 = seed(cycle, ('RSL>10M_Good stock',), plans=['Good stock'], exposure=25.0, volume=0.5, rsl_days=232)
    snap2 = pl.read_parquet(run2 / 'history/snapshot.parquet').with_columns(
        pl.lit('Good stock has positive exposure or LND').alias('classification_issue'),
        pl.lit('Legacy note').alias('planning_issue'),
        pl.lit(None, dtype=pl.String).alias('original_status'),
    )
    snap2.write_excel(run2 / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap2.write_parquet(run2 / 'history/snapshot.parquet')

    cc = cycle.cycle.conflicts_check(ident2)
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        cycle.cycle.resolve_conflicts(
            ident2, cc['revision'],
            {'item-0-0-0': {'status': 'Actionable', 'reason': 'Resolve in app'}},
            'Reviewer',
        )
    app_entry = json.loads((run2 / 'plan-audit.json').read_text())['decisions'][0]
    assert app_entry['before']['classification_issue'] == 'Good stock has positive exposure or LND'
    assert app_entry['before']['planning_issue'] == 'Legacy note'
    assert app_entry['before']['original_status'] is None
    assert app_entry['before_diagnostics']['classification_conflict'] is True
    assert 'rsl_days > 300' in app_entry['before_diagnostics']['classification_issue']


def test_numeric_batch_ids_workbook_roundtrip_and_null_typed_planning_source_resolution(cycle):
    # 1. Numeric Int64 batch_index through export -> check -> accept preserves Int64 in snapshot and audit.
    ident, run = seed(cycle, ('RSL>10M_Good stock', 'Actionable'), plans=['Good stock', 'Push'], exposure=25.0, volume=0.5, rsl_days=200)
    ids = pl.Series('batch_index', [42, 43], dtype=pl.Int64)
    pl.read_parquet(run / 'output/inferred_report.parquet').with_columns(ids).write_parquet(run / 'output/inferred_report.parquet')
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(ids)
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    cycle.update(ident, action_plan_format=0, action_plan_signature=None)

    workbook = returned(cycle, ident, {0: {'mitigation_status': 'Actionable', 'action_plan': 'Numeric push'}})
    checked = check(cycle, ident, workbook)
    assert [r['batch_index'] for r in checked['review']] == ['42']
    accept(cycle, ident, checked, {'42': {'choice': 'use'}})
    published = pl.read_parquet(run / 'history/snapshot.parquet')
    assert published.schema['batch_index'] == pl.Int64
    assert published['batch_index'].to_list() == [42, 43]
    assert published['mitigation_status'].to_list() == ['Actionable', 'Actionable']
    audit = json.loads((run / 'plan-audit.json').read_text())['decisions'][0]
    assert audit['before']['batch_index'] == 42

    # 2. All-null (pl.Null) typed planning_source resolves cleanly in-app and through store/export reads.
    ident_null, run_null = seed(cycle, ('RSL>10M_Good stock', 'RSL>10M_Good stock'), plans=['Good stock', 'Keep'], exposure=25.0, volume=0.5, rsl_days=232)
    null_snap = pl.read_parquet(run_null / 'history/snapshot.parquet').with_columns(
        pl.lit(None).alias('planning_source'),
    )
    assert null_snap.schema['planning_source'] == pl.Null
    null_snap.write_excel(run_null / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    null_snap.write_parquet(run_null / 'history/snapshot.parquet')
    cycle._classification_cache.pop(ident_null, None)

    meta_before = cycle.get(ident_null)
    assert meta_before['classification']['reviewed'] == 0
    cc = cycle.cycle.conflicts_check(ident_null)
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        updated = cycle.cycle.resolve_conflicts(
            ident_null, cc['revision'],
            {'item-0-0-0': {'status': 'Actionable', 'reason': 'Resolve null-typed source'}},
            'Reviewer',
        )
    after_null = pl.read_parquet(run_null / 'history/snapshot.parquet')
    assert after_null.schema['planning_source'] == pl.String
    assert after_null['planning_source'].to_list() == ['accepted', None]
    assert updated['classification']['reviewed'] == 1
    assert cycle.action_plan_path(ident_null).exists()


def test_f1_settlement_rejects_date_disagreement_and_preserves_valid_month_history(cycle):
    # Prepare valid November settled record in shared history that must survive rejected settlements.
    cycle.history_dir.mkdir(parents=True, exist_ok=True)
    valid_nov = pl.DataFrame({
        'batch_index': ['nov-1'],
        'report_date': [date(2026, 11, 15)],
        'exposure_bdt': [0.0], 'exposure_kl': [0.0],
        'mitigation_status': ['Actionable'], 'action_plan': ['Valid Nov plan'],
    })
    valid_xlsx = cycle.history_dir / '2026_11_15.xlsx'
    valid_parquet = cycle.history_dir / '2026_11_15.parquet'
    valid_nov.write_excel(valid_xlsx, worksheet='Sheet1', float_precision=15)
    valid_nov.write_parquet(valid_parquet)
    nov_xlsx_bytes = valid_xlsx.read_bytes()
    nov_parquet_bytes = valid_parquet.read_bytes()

    # Case 1: Both snapshot formats and inferred report carry Sep 30 under Nov 30 metadata.
    ident, run = seed(cycle, ('Actionable', 'Not actionable'), exposure=0.0, volume=0.0, rsl_days=350)
    wrong_day = date(2026, 9, 30)
    wrong_serial = (wrong_day - date(1899, 12, 30)).days
    pl.read_parquet(run / 'output/inferred_report.parquet').with_columns(
        pl.lit(wrong_serial).alias('report_date'),
    ).write_parquet(run / 'output/inferred_report.parquet')
    wrong_snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.lit(wrong_day).alias('report_date'),
    )
    wrong_snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    wrong_snap.write_parquet(run / 'history/snapshot.parquet')
    meta_before = (run / 'meta.json').read_bytes()

    with pytest.raises(RunError, match='report date differs from this run'):
        cycle.cycle.settlement_check(ident)
    with pytest.raises(RunError, match='report date differs from this run'):
        cycle.cycle.settle(ident, {'confirm': True, 'confirm_without_plan': True, 'snapshot': 'any'}, 'Reviewer')
    assert valid_xlsx.read_bytes() == nov_xlsx_bytes
    assert valid_parquet.read_bytes() == nov_parquet_bytes
    assert not (cycle.history_dir / '2026_11_30.xlsx').exists()
    assert not (cycle.history_dir / '2026_11_30.parquet').exists()
    assert (run / 'meta.json').read_bytes() == meta_before

    # Case 2: Valid digest issued first, then locked recheck catches divergence in Excel copy,
    # source report, or authoritative Parquet before mutating valid November history or meta.json.
    ident2, run2 = seed(cycle, ('Actionable', 'Not actionable'), exposure=0.0, volume=0.0, rsl_days=350)
    valid_check = cycle.cycle.settlement_check(ident2)
    meta2_before = (run2 / 'meta.json').read_bytes()
    orig_xlsx = (run2 / 'history/snapshot.xlsx').read_bytes()
    orig_parquet = (run2 / 'history/snapshot.parquet').read_bytes()
    orig_rep = (run2 / 'output/inferred_report.parquet').read_bytes()

    # 2a. Only publication Excel copy diverges to Sep 30 while Parquet stays Nov 30.
    pl.read_parquet(run2 / 'history/snapshot.parquet').with_columns(
        pl.lit(wrong_day).alias('report_date'),
    ).write_excel(run2 / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    with pytest.raises(RunError, match='Snapshot Excel report date differs'):
        cycle.cycle.settle(ident2, {**valid_check, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
    assert valid_xlsx.read_bytes() == nov_xlsx_bytes and valid_parquet.read_bytes() == nov_parquet_bytes
    assert (run2 / 'meta.json').read_bytes() == meta2_before

    # 2b. Only inferred_report.parquet diverges to Sep 30 while both snapshot files stay Nov 30.
    (run2 / 'history/snapshot.xlsx').write_bytes(orig_xlsx)
    pl.read_parquet(run2 / 'output/inferred_report.parquet').with_columns(
        pl.lit(wrong_serial).alias('report_date'),
    ).write_parquet(run2 / 'output/inferred_report.parquet')
    with pytest.raises(RunError, match='Source report report date differs'):
        cycle.cycle.settle(ident2, {**valid_check, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
    assert valid_xlsx.read_bytes() == nov_xlsx_bytes and valid_parquet.read_bytes() == nov_parquet_bytes
    assert (run2 / 'meta.json').read_bytes() == meta2_before

    # 2c. Restoring consistent Nov 30 dates succeeds even if prior-month saved-0000.xlsx is corrupt (S2 preserved).
    (run2 / 'output/inferred_report.parquet').write_bytes(orig_rep)
    (run2 / 'history/snapshot.parquet').write_bytes(orig_parquet)
    (run2 / 'history/saved-0000.parquet').unlink(missing_ok=True)
    (run2 / 'history/saved-0000.xlsx').write_bytes(b'corrupt prior history')
    rechecked = cycle.cycle.settlement_check(ident2)
    settled = cycle.cycle.settle(ident2, {**rechecked, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
    assert settled['plan_state'] == 'settled'
    assert pl.read_parquet(cycle.history_dir / '2026_11_30.parquet')['report_date'].to_list() == [date(2026, 11, 30)] * 2


def test_f2_export_includes_missing_snapshot_policy_cols_and_matches_padded_strings(cycle):
    def read_export_rows(run_id: str) -> list[dict]:
        book = openpyxl.load_workbook(cycle.action_plan_path(run_id), data_only=True)
        try:
            sheet = book['Sheet1']
            headers = [c.value for c in sheet[1]]
            return [dict(zip(headers, r, strict=True)) for r in sheet.iter_rows(min_row=2, values_only=True)]
        finally:
            book.close()

    # 1. Thinner inferred report omits rsl_days while snapshot has rsl_days=230 -> Excel includes rsl_days & conflicts.
    ident_rsl, run_rsl = seed(cycle, ('RSL>10M_Good stock', 'RSL>10M_Good stock'), exposure=0.0, volume=0.0, rsl_days=350)
    pl.read_parquet(run_rsl / 'output/inferred_report.parquet').drop('rsl_days').write_parquet(run_rsl / 'output/inferred_report.parquet')
    snap_rsl = pl.read_parquet(run_rsl / 'history/snapshot.parquet').with_columns(pl.lit(230).alias('rsl_days'))
    snap_rsl.write_excel(run_rsl / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap_rsl.write_parquet(run_rsl / 'history/snapshot.parquet')
    cycle.update(ident_rsl, action_plan_format=0, action_plan_signature=None)

    assert cycle.cycle.conflicts_check(ident_rsl)['conflicts'] == 2
    assert cycle.cycle.settlement_check(ident_rsl)['conflicts'] == 2
    rsl_rows = read_export_rows(ident_rsl)
    assert [r['rsl_days'] for r in rsl_rows] == [230, 230]
    assert [r['classification_conflict'] for r in rsl_rows] == [True, True]

    # 2. Thinner inferred report omits exposure_bdt & lnd_fc_bdt while snapshot has 2600 & 300 -> Excel discloses both.
    ident_risk, run_risk = seed(cycle, ('RSL>10M_Good stock', 'RSL>10M_Good stock'), exposure=0.0, volume=0.0, rsl_days=350)
    pl.read_parquet(run_risk / 'output/inferred_report.parquet').drop('exposure_bdt', 'lnd_fc_bdt').write_parquet(
        run_risk / 'output/inferred_report.parquet',
    )
    snap_risk = pl.read_parquet(run_risk / 'history/snapshot.parquet').with_columns(
        pl.lit(2600.0).alias('exposure_bdt'), pl.lit(300.0).alias('lnd_fc_bdt'),
    )
    snap_risk.write_excel(run_risk / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap_risk.write_parquet(run_risk / 'history/snapshot.parquet')
    cycle.update(ident_risk, action_plan_format=0, action_plan_signature=None)

    risk_rows = read_export_rows(ident_risk)
    assert [r['exposure_bdt'] for r in risk_rows] == [2600.0, 2600.0]
    assert [r['lnd_fc_bdt'] for r in risk_rows] == [300.0, 300.0]
    assert [r['classification_conflict'] for r in risk_rows] == [True, True]

    # 3. Padded strings (' 350 ', '0 ') keep consistent strict numeric interpretation across every surface and audit.
    ident_pad, run_pad = seed(cycle, ('RSL>10M_Good stock', 'RSL>10M_Good stock'), exposure=0.0, volume=0.0, rsl_days=350)
    snap_pad = pl.read_parquet(run_pad / 'history/snapshot.parquet').with_columns(
        pl.Series('rsl_days', [' 350 ', '350'], dtype=pl.String),
        pl.Series('exposure_bdt', ['0 ', '0'], dtype=pl.String),
    )
    snap_pad.write_excel(run_pad / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap_pad.write_parquet(run_pad / 'history/snapshot.parquet')
    cycle.update(ident_pad, action_plan_format=0, action_plan_signature=None)

    assert cycle.cycle.conflicts_check(ident_pad)['conflicts'] == 1
    assert cycle.cycle.settlement_check(ident_pad)['conflicts'] == 1
    pad_rows = read_export_rows(ident_pad)
    assert [(r['rsl_days'], r['exposure_bdt'], r['classification_conflict']) for r in pad_rows] == [
        (' 350 ', '0 ', True), ('350', '0', False),
    ]
    chk_pad = check(cycle, ident_pad, cycle.action_plan_path(ident_pad).read_bytes())
    assert chk_pad['protected_changes'] == 0
    assert [(r['batch_index'], r['classification_conflict'], r['rsl_days'], r['exposure_bdt']) for r in chk_pad['review']] == [
        ('item-0-0-0', True, ' 350 ', '0 '),
    ]
    accept(cycle, ident_pad, chk_pad, {'item-0-0-0': {'choice': 'set', 'status': 'Actionable', 'reason': 'Padded input'}})
    pad_audit = json.loads((run_pad / 'plan-audit.json').read_text())['decisions'][0]
    assert pad_audit['before']['rsl_days'] == ' 350 '
    assert pad_audit['before']['exposure_bdt'] == '0 '


def test_f3_provisional_v3_export_carries_exact_lm_without_prior_file_and_sparse_resolution(cycle):
    def read_export_rows(run_id: str) -> dict[str, dict]:
        book = openpyxl.load_workbook(cycle.action_plan_path(run_id), data_only=True)
        try:
            sheet = book['Sheet1']
            headers = [c.value for c in sheet[1]]
            return {
                str(r[headers.index('batch_index')]): dict(zip(headers, r, strict=True))
                for r in sheet.iter_rows(min_row=2, values_only=True)
            }
        finally:
            book.close()

    # Policy 3 provisional snapshot built via planner: lm_source='exact', planning_source='calculated'.
    ident, run = seed(
        cycle, ('RSL>10M_Good stock', 'RSL>10M_Good stock'),
        plans=['LM Plan A', 'LM Plan B'], exposure=0.0, volume=0.0, rsl_days=350, accepted_snapshot=False,
    )
    for prior in (run / 'history').glob('saved-*'):
        prior.unlink()
    cycle.update(ident, action_plan_format=0, action_plan_signature=None)

    first_rows = read_export_rows(ident)
    assert first_rows['item-0-0-0']['planning_source'] == 'calculated'
    assert first_rows['item-0-0-0']['action_plan'] is None
    assert first_rows['item-0-0-0']['lm_action_plan'] == 'LM Plan A'
    assert first_rows['item-0-0-0']['lm_source'] == 'exact'
    assert first_rows['item-1-0-0']['lm_action_plan'] == 'LM Plan B'
    assert first_rows['item-1-0-0']['lm_source'] == 'exact'

    # Sparse in-app resolution on Row 0 keeps untouched Row 1 carrying exact LM AND accepting draft notes.
    ident_sp, run_sp = seed(
        cycle, ('RSL>10M_Good stock', 'RSL>10M_Good stock'),
        plans=['LM Plan A', 'LM Plan B'], exposure=25.0, volume=0.5, rsl_days=200, accepted_snapshot=False,
    )
    for prior in (run_sp / 'history').glob('saved-*'):
        prior.unlink()
    snap_sp = pl.read_parquet(run_sp / 'history/snapshot.parquet').with_columns(
        pl.Series('mitigation_status', ['RSL>10M_Good stock', 'Actionable'], dtype=pl.String),
        pl.Series('lm_source', ['exact', 'exact'], dtype=pl.String),
    )
    snap_sp.write_excel(run_sp / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap_sp.write_parquet(run_sp / 'history/snapshot.parquet')
    cycle.update(ident_sp, action_plan_format=0, action_plan_signature=None)
    cc = cycle.cycle.conflicts_check(ident_sp)
    with patch.object(cycle.cycle, 'rebuild', side_effect=fake_rebuild):
        cycle.cycle.resolve_conflicts(
            ident_sp, cc['revision'],
            {'item-0-0-0': {'status': 'Actionable', 'reason': 'Resolve sparse conflict'}},
            'Reviewer',
        )
    notes = pl.DataFrame({'batch_index': ['item-1-0-0'], 'action_plan': ['Draft B'], 'mitigation_status': ['Not actionable']})
    with patch('server.plan_notes.entries', return_value=notes):
        sp_rows = read_export_rows(ident_sp)
    assert sp_rows['item-0-0-0']['planning_source'] == 'accepted'
    assert sp_rows['item-0-0-0']['lm_action_plan'] == 'LM Plan A' and sp_rows['item-0-0-0']['lm_source'] == 'exact'
    assert sp_rows['item-1-0-0']['planning_source'] == 'calculated+notes'
    assert sp_rows['item-1-0-0']['action_plan'] == 'Draft B'
    assert sp_rows['item-1-0-0']['lm_action_plan'] == 'LM Plan B' and sp_rows['item-1-0-0']['lm_source'] == 'exact'

    # Explicit history_override still clears LM; fallback LM row stays suppressed while exact sibling stays.
    cycle.update(ident_sp, history_override=True, action_plan_format=0, action_plan_signature=None)
    ov_rows = read_export_rows(ident_sp)
    assert ov_rows['item-0-0-0']['lm_action_plan'] is None and ov_rows['item-1-0-0']['lm_action_plan'] is None

    snap_fb = pl.read_parquet(run_sp / 'history/snapshot.parquet').with_columns(
        pl.Series('lm_source', ['fallback', 'exact'], dtype=pl.String),
    )
    snap_fb.write_excel(run_sp / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap_fb.write_parquet(run_sp / 'history/snapshot.parquet')
    cycle.update(ident_sp, history_override=False, action_plan_format=0, action_plan_signature=None)
    fb_rows = read_export_rows(ident_sp)
    assert fb_rows['item-0-0-0']['lm_action_plan'] is None and fb_rows['item-0-0-0']['lm_source'] is None
    assert fb_rows['item-1-0-0']['lm_action_plan'] == 'LM Plan B' and fb_rows['item-1-0-0']['lm_source'] == 'exact'


@pytest.mark.parametrize(('raw_ids', 'expected_dtype'), [
    ([42, 43], pl.Int64),
    ([42.0, 43.0], pl.Float64),
    ([123456789012345678, 123456789012345679], pl.Int64),
])
def test_f4_numeric_int64_large_and_float_batch_ids_export_as_protected_text(cycle, raw_ids, expected_dtype):
    ident, run = seed(cycle, ('RSL>10M_Good stock', 'RSL>10M_Good stock'), exposure=25.0, volume=0.5, rsl_days=232)
    id_series = pl.Series('batch_index', raw_ids, dtype=expected_dtype)
    pl.read_parquet(run / 'output/inferred_report.parquet').with_columns(id_series).write_parquet(
        run / 'output/inferred_report.parquet',
    )
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(id_series)
    snap.write_excel(run / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(run / 'history/snapshot.parquet')
    cycle.update(ident, action_plan_format=0, action_plan_signature=None)

    workbook_path = cycle.action_plan_path(ident)
    book = openpyxl.load_workbook(workbook_path)
    try:
        sheet = book['Sheet1']
        headers = [c.value for c in sheet[1]]
        id_col = headers.index('batch_index') + 1
        exported_cells = [sheet.cell(r, id_col) for r in range(2, 4)]
        assert [c.value for c in exported_cells] == [str(v) for v in raw_ids]
        assert all(isinstance(c.value, str) for c in exported_cells)
        assert all(c.number_format == '@' for c in exported_cells)
        assert all(c.protection.locked is True for c in exported_cells)
    finally:
        book.close()

    # Unchanged workbook bytes pass check and accept cleanly while preserving native IDs in snapshot and audit.
    chk = check(cycle, ident, workbook_path.read_bytes())
    assert chk['protected_changes'] == 0
    assert [r['batch_index'] for r in chk['review']] == [str(v) for v in raw_ids]
    decisions = {str(v): {'choice': 'set', 'status': 'Actionable', 'reason': 'Numeric ID check'} for v in raw_ids}
    accept(cycle, ident, chk, decisions)

    published = pl.read_parquet(run / 'history/snapshot.parquet')
    assert published.schema['batch_index'] == expected_dtype
    assert published['batch_index'].to_list() == raw_ids
    audit_ids = [d['before']['batch_index'] for d in json.loads((run / 'plan-audit.json').read_text())['decisions']]
    assert audit_ids == raw_ids

    # Second download + edit check continues to round-trip cleanly with 0 protected changes.
    chk2 = check(cycle, ident, returned(cycle, ident, {0: {'action_plan': 'Follow-up plan'}}))
    assert chk2['protected_changes'] == 0
    assert [r['batch_index'] for r in chk2['review']] == [str(raw_ids[0])]

    # Mutating an integral float ID ("42.0" -> 42) is still strictly rejected.
    if expected_dtype == pl.Float64:
        tampered = returned(cycle, ident, mutate=lambda _b, sh, h: setattr(sh.cell(2, h['batch_index']), 'value', 42))
        with pytest.raises(RunError, match='Batch mismatch'):
            check(cycle, ident, tampered)


def test_r3_1_contradictory_report_and_snapshot_lm_never_mix_provenance_and_text(cycle):
    def read_export_rows(run_id: str) -> list[dict]:
        book = openpyxl.load_workbook(cycle.action_plan_path(run_id), data_only=True)
        try:
            sheet = book['Sheet1']
            headers = [c.value for c in sheet[1]]
            return [dict(zip(headers, r, strict=True)) for r in sheet.iter_rows(min_row=2, values_only=True)]
        finally:
            book.close()

    # 1. Provisional v3 with exact snapshot LM A/B vs inferred report carrying fallback Wrong A/Not B.
    ident, run = seed(
        cycle, ('RSL>10M_Good stock', 'RSL>10M_Good stock'),
        plans=['A', 'B'], exposure=12.0, volume=0.0, rsl_days=230, accepted_snapshot=False,
    )
    for prior in (run / 'history').glob('saved-*'):
        prior.unlink()
    rep = pl.read_parquet(run / 'output/inferred_report.parquet').with_columns(
        pl.Series('lm_action_plan', ['Wrong A', 'Not B'], dtype=pl.String),
        pl.Series('lm_source', ['fallback', 'fallback'], dtype=pl.String),
        pl.lit('Incorrect Stock').alias('lm_mitigation_status'),
    )
    rep.write_parquet(run / 'output/inferred_report.parquet')
    cycle.update(ident, action_plan_format=0, action_plan_signature=None)

    rows = read_export_rows(ident)
    assert [(r['lm_action_plan'], r['lm_source'], r['lm_mitigation_status']) for r in rows] == [
        ('A', 'exact', 'RSL>10M_Good stock'),
        ('B', 'exact', 'RSL>10M_Good stock'),
    ]

    # 2. Mixed snapshot provenance ([fallback, exact]) vs report fallback suppresses row 0 and keeps snapshot B on row 1.
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(
        pl.Series('lm_source', [' fallback ', ' exact '], dtype=pl.String),
    )
    write_snapshot_excel(snap, run / 'history/snapshot.xlsx')
    snap.write_parquet(run / 'history/snapshot.parquet')
    cycle.update(ident, action_plan_format=0, action_plan_signature=None)
    mixed_rows = read_export_rows(ident)
    assert [(r['lm_action_plan'], r['lm_source'], r['lm_mitigation_status']) for r in mixed_rows] == [
        (None, None, None),
        ('B', 'exact', 'RSL>10M_Good stock'),
    ]

    # 3. Explicitly blank snapshot LM stays blank even if report carries exact LM text.
    rep.with_columns(pl.lit('exact').alias('lm_source')).write_parquet(run / 'output/inferred_report.parquet')
    blank_snap = snap.with_columns(
        pl.lit(None, dtype=pl.String).alias('lm_action_plan'),
        pl.lit(None, dtype=pl.String).alias('lm_mitigation_status'),
    )
    write_snapshot_excel(blank_snap, run / 'history/snapshot.xlsx')
    blank_snap.write_parquet(run / 'history/snapshot.parquet')
    cycle.update(ident, action_plan_format=0, action_plan_signature=None)
    blank_rows = read_export_rows(ident)
    assert [(r['lm_action_plan'], r['lm_source'], r['lm_mitigation_status']) for r in blank_rows] == [
        (None, None, None),
        (None, None, None),
    ]


def test_r3_2_settlement_rejects_blank_excel_dates_truncated_xlsx_stale_parquet_and_compact_meta(cycle):
    cycle.history_dir.mkdir(parents=True, exist_ok=True)
    valid_nov = pl.DataFrame({
        'batch_index': ['nov-1'], 'report_date': [date(2026, 11, 15)],
        'exposure_bdt': [0.0], 'exposure_kl': [0.0],
        'mitigation_status': ['Actionable'], 'action_plan': ['Valid Nov'],
    })
    valid_xlsx = cycle.history_dir / '2026_11_15.xlsx'
    valid_pq = cycle.history_dir / '2026_11_15.parquet'
    write_snapshot_excel(valid_nov, valid_xlsx)
    valid_nov.write_parquet(valid_pq)
    orig_nov_xlsx = valid_xlsx.read_bytes()
    orig_nov_pq = valid_pq.read_bytes()

    def assert_valid_nov_intact(run_path, meta_bytes):
        assert valid_xlsx.read_bytes() == orig_nov_xlsx
        assert valid_pq.read_bytes() == orig_nov_pq
        assert not (cycle.history_dir / '2026_11_30.xlsx').exists()
        assert not (cycle.history_dir / '2026_11_30.parquet').exists()
        assert (run_path / 'meta.json').read_bytes() == meta_bytes

    # 1. Blank report_date cell in Excel (first row or last row) must be rejected without touching history/meta.
    for blank_row in (2, 3):
        ident, run = seed(cycle, ('Actionable', 'Actionable'), exposure=0.0, volume=0.0, rsl_days=350)
        q_valid = cycle.cycle.settlement_check(ident)
        meta_before = (run / 'meta.json').read_bytes()
        book = openpyxl.load_workbook(run / 'history/snapshot.xlsx')
        sh = book.active
        rd_col = [c.value for c in sh[1]].index('report_date') + 1
        sh.cell(blank_row, rd_col).value = None
        book.save(run / 'history/snapshot.xlsx')
        book.close()
        with pytest.raises(RunError, match='Snapshot Excel report date differs'):
            cycle.cycle.settlement_check(ident)
        with pytest.raises(RunError, match='Snapshot Excel report date differs'):
            cycle.cycle.settle(ident, {**q_valid, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
        assert_valid_nov_intact(run, meta_before)

    # 2. Truncated 1-row Excel workbook vs 2-row authoritative Parquet must be rejected.
    ident_inc, run_inc = seed(cycle, ('Actionable', 'Actionable'), exposure=0.0, volume=0.0, rsl_days=350)
    q_inc = cycle.cycle.settlement_check(ident_inc)
    meta_inc = (run_inc / 'meta.json').read_bytes()
    write_snapshot_excel(pl.read_parquet(run_inc / 'history/snapshot.parquet').head(1), run_inc / 'history/snapshot.xlsx')
    with pytest.raises(RunError, match='Snapshot Excel row count differs'):
        cycle.cycle.settlement_check(ident_inc)
    with pytest.raises(RunError, match='Snapshot Excel row count differs'):
        cycle.cycle.settle(ident_inc, {**q_inc, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
    assert_valid_nov_intact(run_inc, meta_inc)

    # 3. Already-lossy legacy numeric XLSX (collapsed 18-digit keys) is explicitly rejected before settlement.
    ident_lossy, run_lossy = seed(cycle, ('Actionable', 'Actionable'), exposure=0.0, volume=0.0, rsl_days=350)
    lossy_ids = pl.Series('batch_index', [123456789012345678, 123456789012345679], dtype=pl.Int64)
    pl.read_parquet(run_lossy / 'output/inferred_report.parquet').with_columns(lossy_ids).write_parquet(
        run_lossy / 'output/inferred_report.parquet',
    )
    lossy_snap = pl.read_parquet(run_lossy / 'history/snapshot.parquet').with_columns(lossy_ids)
    lossy_snap.write_parquet(run_lossy / 'history/snapshot.parquet')
    lossy_snap.write_excel(run_lossy / 'history/snapshot.xlsx')
    meta_lossy = (run_lossy / 'meta.json').read_bytes()
    with pytest.raises(RunError, match=r'Snapshot Excel.*rebuild snapshot\.xlsx with exact text batch_index values'):
        cycle.cycle.settlement_check(ident_lossy)
    assert_valid_nov_intact(run_lossy, meta_lossy)

    # 4. Same-day Parquet mutation invalidates earlier confirmation digest; settling with fresh digest syncs both files.
    ident_chg, run_chg = seed(cycle, ('Actionable', 'Actionable'), exposure=0.0, volume=0.0, rsl_days=350)
    q1 = cycle.cycle.settlement_check(ident_chg)
    assert q1['without_status'] == 0
    meta_chg = (run_chg / 'meta.json').read_bytes()
    pl.read_parquet(run_chg / 'history/snapshot.parquet').with_columns(
        pl.lit(None, dtype=pl.String).alias('mitigation_status'),
    ).write_parquet(run_chg / 'history/snapshot.parquet')
    q2 = cycle.cycle.settlement_check(ident_chg)
    assert q2['without_status'] == 2
    assert q2['snapshot'] != q1['snapshot']
    with pytest.raises(RunError, match='Review and confirm'):
        cycle.cycle.settle(ident_chg, {**q1, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
    assert_valid_nov_intact(run_chg, meta_chg)

    # 5. Compact non-canonical metadata date ('20261130') is rejected cleanly before month selection or naming.
    ident_cmp, run_cmp = seed(cycle, ('Actionable', 'Actionable'), exposure=0.0, volume=0.0, rsl_days=350)
    cycle.update(ident_cmp, report_date='20261130')
    meta_cmp = (run_cmp / 'meta.json').read_bytes()
    with pytest.raises(RunError, match='expected YYYY-MM-DD'):
        cycle.action_plan_path(ident_cmp)
    with pytest.raises(RunError, match='expected YYYY-MM-DD'):
        cycle.cycle.settlement_check(ident_cmp)
    with pytest.raises(RunError, match='expected YYYY-MM-DD'):
        cycle.cycle.settle(ident_cmp, {'confirm': True, 'confirm_without_plan': True, 'snapshot': 'any'}, 'Reviewer')
    assert_valid_nov_intact(run_cmp, meta_cmp)


@pytest.mark.parametrize(('raw_ids', 'dtype', 'expected_keys'), [
    ([42.1, 43.2], pl.Float32, ['42.1', '43.2']),
    ([1e-7, 1e-8], pl.Float64, ['1e-7', '1e-8']),
    ([1e20, 2e20], pl.Float64, ['1e+20', '2e+20']),
])
def test_r3_4_float32_and_scientific_float64_batch_ids_roundtrip_and_settle(cycle, raw_ids, dtype, expected_keys):
    ident, run = seed(cycle, ('RSL>10M_Good stock', 'RSL>10M_Good stock'), exposure=25.0, volume=0.5, rsl_days=232)
    id_series = pl.Series('batch_index', raw_ids, dtype=dtype)
    pl.read_parquet(run / 'output/inferred_report.parquet').with_columns(id_series).write_parquet(
        run / 'output/inferred_report.parquet',
    )
    snap = pl.read_parquet(run / 'history/snapshot.parquet').with_columns(id_series)
    write_snapshot_excel(snap, run / 'history/snapshot.xlsx')
    snap.write_parquet(run / 'history/snapshot.parquet')
    cycle.update(ident, action_plan_format=0, action_plan_signature=None)

    cc = cycle.cycle.conflicts_check(ident)
    assert sorted(r['batch_index'] for r in cc['rows']) == sorted(expected_keys)
    wb_path = cycle.action_plan_path(ident)
    chk = check(cycle, ident, wb_path.read_bytes())
    assert chk['protected_changes'] == 0
    assert [r['batch_index'] for r in chk['review']] == expected_keys
    accept(cycle, ident, chk, {k: {'choice': 'set', 'status': 'Actionable', 'reason': 'Float ID'} for k in expected_keys})

    published = pl.read_parquet(run / 'history/snapshot.parquet')
    assert published.schema['batch_index'] == dtype
    q = cycle.cycle.settlement_check(ident)
    assert q['conflicts'] == 0
    with patch('server.action_plans.commit_history', return_value={'ok': True}):
        settled = cycle.cycle.settle(ident, {'confirm': True, 'snapshot': q['snapshot']}, 'Reviewer')
    settled_xlsx = cycle.history_dir / settled['settlement']['history_file']
    settled_pq = cycle.history_dir / settled['settlement']['history_parquet']
    assert pl.read_parquet(settled_pq).schema['batch_index'] == dtype
    book = openpyxl.load_workbook(settled_xlsx)
    try:
        sh = book.active
        id_col = [c.value for c in sh[1]].index('batch_index') + 1
        assert [sh.cell(r, id_col).value for r in (2, 3)] == expected_keys
        assert all(sh.cell(r, id_col).number_format == '@' for r in (2, 3))
    finally:
        book.close()


def test_r4_1_settlement_requires_source_report_batch_agreement_and_preserves_valid_history(cycle):
    """R4.1: settlement rejects snapshot/source key drift, truncation, post-check mutation and bad source keys."""
    from server.runs import write_snapshot_excel

    _, ref_run = seed(cycle, ('Actionable', 'Not actionable'), exposure=125.0, volume=1.0, rsl_days=230)
    valid_nov = pl.read_parquet(ref_run / 'history/snapshot.parquet').with_columns(
        pl.lit(date(2026, 11, 15)).alias('report_date'),
        pl.lit('Actionable').alias('mitigation_status'),
    )
    cycle.history_dir.mkdir(parents=True, exist_ok=True)
    valid_xlsx = cycle.history_dir / '2026_11_15.xlsx'
    valid_pq = cycle.history_dir / '2026_11_15.parquet'

    def reset_valid_nov():
        for existing in cycle.history_dir.glob('*'):
            existing.unlink()
        write_snapshot_excel(valid_nov, valid_xlsx)
        valid_nov.write_parquet(valid_pq)
        return valid_xlsx.read_bytes(), valid_pq.read_bytes()

    orig_nov_xlsx, orig_nov_pq = reset_valid_nov()

    def assert_valid_nov_intact(run_path, meta_bytes):
        assert valid_xlsx.read_bytes() == orig_nov_xlsx
        assert valid_pq.read_bytes() == orig_nov_pq
        assert not (cycle.history_dir / '2026_11_30.xlsx').exists()
        assert not (cycle.history_dir / '2026_11_30.parquet').exists()
        assert (run_path / 'meta.json').read_bytes() == meta_bytes

    def write_both(base, frame: pl.DataFrame):
        write_snapshot_excel(frame, base.with_suffix('.xlsx'))
        frame.write_parquet(base.with_suffix('.parquet'))

    # 1. Jointly truncated private snapshot (Parquet + XLSX shortened to 1 row, omitting Good conflict) is rejected.
    ident_trunc, run_trunc = seed(
        cycle, ('Actionable', 'RSL>10M_Good stock'), plans=['Route A', 'Route B'],
        exposure=125.0, volume=1.0, rsl_days=230,
    )
    q_before_trunc = cycle.cycle.settlement_check(ident_trunc)
    assert q_before_trunc['batches'] == 2 and q_before_trunc['conflicts'] == 1
    meta_trunc = (run_trunc / 'meta.json').read_bytes()
    write_both(run_trunc / 'history/snapshot', pl.read_parquet(run_trunc / 'history/snapshot.parquet').head(1))
    with pytest.raises(RunError, match='Snapshot batch identities differ from the source report'):
        cycle.cycle.settlement_check(ident_trunc)
    with pytest.raises(RunError, match='Snapshot batch identities differ from the source report'):
        cycle.cycle.settle(ident_trunc, {**q_before_trunc, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
    assert_valid_nov_intact(run_trunc, meta_trunc)

    # 2. Excel-only truncated snapshot (snapshot.parquet absent) is also rejected against 2-row source report.
    ident_xl_trunc, run_xl_trunc = seed(cycle, ('Actionable', 'Not actionable'), exposure=125.0, volume=1.0, rsl_days=230)
    q_xl = cycle.cycle.settlement_check(ident_xl_trunc)
    meta_xl = (run_xl_trunc / 'meta.json').read_bytes()
    write_snapshot_excel(pl.read_parquet(run_xl_trunc / 'history/snapshot.parquet').head(1), run_xl_trunc / 'history/snapshot.xlsx')
    (run_xl_trunc / 'history/snapshot.parquet').unlink()
    with pytest.raises(RunError, match='Snapshot batch identities differ from the source report'):
        cycle.cycle.settlement_check(ident_xl_trunc)
    with pytest.raises(RunError, match='Snapshot batch identities differ from the source report'):
        cycle.cycle.settle(ident_xl_trunc, {**q_xl, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
    assert_valid_nov_intact(run_xl_trunc, meta_xl)

    # 3. Same-count key substitution (both snapshot-side and source-side) is rejected.
    for side in ('snapshot', 'source'):
        ident_sub, run_sub = seed(cycle, ('Actionable', 'Not actionable'), exposure=125.0, volume=1.0, rsl_days=230)
        q_sub = cycle.cycle.settlement_check(ident_sub)
        meta_sub = (run_sub / 'meta.json').read_bytes()
        rep_path = run_sub / 'output/inferred_report.parquet'
        sub_keys = pl.Series('batch_index', ['item-0-0-0', 'other'])
        if side == 'snapshot':
            write_both(run_sub / 'history/snapshot', pl.read_parquet(run_sub / 'history/snapshot.parquet').with_columns(sub_keys))
        else:
            pl.read_parquet(rep_path).with_columns(sub_keys).write_parquet(rep_path)
        with pytest.raises(RunError, match='Snapshot batch identities differ from the source report'):
            cycle.cycle.settlement_check(ident_sub)
        with pytest.raises(RunError, match='Snapshot batch identities differ from the source report'):
            cycle.cycle.settle(ident_sub, {**q_sub, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
        assert_valid_nov_intact(run_sub, meta_sub)

    # 4. Source-only key mutation AFTER confirmation digest is rejected by locked settle() using old digest.
    ident_post, run_post = seed(cycle, ('Actionable', 'Not actionable'), exposure=125.0, volume=1.0, rsl_days=230)
    q_post = cycle.cycle.settlement_check(ident_post)
    meta_post = (run_post / 'meta.json').read_bytes()
    rep_post = run_post / 'output/inferred_report.parquet'
    pl.read_parquet(rep_post).with_columns(pl.Series('batch_index', ['item-0-0-0', 'other'])).write_parquet(rep_post)
    with pytest.raises(RunError, match='Snapshot batch identities differ from the source report'):
        cycle.cycle.settle(ident_post, {**q_post, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
    assert_valid_nov_intact(run_post, meta_post)

    # 5. Blank and duplicate batch_index values in inferred_report.parquet are rejected.
    for bad_keys, expected_err in (
        (['item-0-0-0', '   '], 'Source report: batch_index must not be blank'),
        (['item-0-0-0', None], 'Source report: batch_index must not be blank'),
        (['item-0-0-0', 'item-0-0-0'], 'Source report: duplicate batch_index'),
    ):
        ident_bad, run_bad = seed(cycle, ('Actionable', 'Not actionable'), exposure=125.0, volume=1.0, rsl_days=230)
        q_bad = cycle.cycle.settlement_check(ident_bad)
        meta_bad = (run_bad / 'meta.json').read_bytes()
        rep_bad = run_bad / 'output/inferred_report.parquet'
        pl.read_parquet(rep_bad).with_columns(pl.Series('batch_index', bad_keys, dtype=pl.String)).write_parquet(rep_bad)
        with pytest.raises(RunError, match=expected_err):
            cycle.cycle.settlement_check(ident_bad)
        with pytest.raises(RunError, match=expected_err):
            cycle.cycle.settle(ident_bad, {**q_bad, 'confirm': True, 'confirm_without_plan': True}, 'Reviewer')
        assert_valid_nov_intact(run_bad, meta_bad)

    # 6. Legacy numeric lossy snapshot.xlsx (Float64 42.0/43.0 written numerically as 42/43) is strictly rejected
    #    with actionable recovery guidance, preserves valid history, and recovers cleanly via action-plan re-accept.
    ident_num, run_num = seed(cycle, ('Actionable', 'Not actionable'), exposure=125.0, volume=1.0, rsl_days=230)
    float_ids = pl.Series('batch_index', [42.0, 43.0], dtype=pl.Float64)
    pl.read_parquet(run_num / 'output/inferred_report.parquet').with_columns(float_ids).write_parquet(
        run_num / 'output/inferred_report.parquet',
    )
    snap_num = pl.read_parquet(run_num / 'history/snapshot.parquet').with_columns(float_ids)
    snap_num.write_parquet(run_num / 'history/snapshot.parquet')
    snap_num.write_excel(run_num / 'history/snapshot.xlsx')
    cycle.update(ident_num, action_plan_format=0, action_plan_signature=None)
    meta_num = (run_num / 'meta.json').read_bytes()
    with pytest.raises(RunError, match=r'Snapshot Excel.*rebuild snapshot\.xlsx with exact text batch_index values'):
        cycle.cycle.settlement_check(ident_num)
    with pytest.raises(RunError, match=r'Snapshot Excel.*rebuild snapshot\.xlsx with exact text batch_index values'):
        cycle.cycle.settle(ident_num, {'confirm': True, 'confirm_without_plan': True, 'snapshot': 'stale'}, 'Reviewer')
    assert_valid_nov_intact(run_num, meta_num)

    # Follow the recovery guidance: re-download action plan workbook and accept fresh revision.
    recovered_wb = cycle.action_plan_path(ident_num)
    recovered_chk = check(cycle, ident_num, recovered_wb.read_bytes())
    accept(cycle, ident_num, recovered_chk)
    q_num = cycle.cycle.settlement_check(ident_num)
    assert q_num['batches'] == 2 and q_num['conflicts'] == 0
    with patch('server.action_plans.commit_history', return_value={'ok': True}):
        settled_num = cycle.cycle.settle(ident_num, {'confirm': True, 'snapshot': q_num['snapshot']}, 'Reviewer')
    settled_num_pq = cycle.history_dir / settled_num['settlement']['history_parquet']
    assert pl.read_parquet(settled_num_pq)['batch_index'].to_list() == [42.0, 43.0]
    assert pl.read_parquet(settled_num_pq).schema['batch_index'] == pl.Float64
    book = openpyxl.load_workbook(cycle.history_dir / settled_num['settlement']['history_file'])
    try:
        sh = book.active
        id_col = [c.value for c in sh[1]].index('batch_index') + 1
        assert [sh.cell(r, id_col).value for r in (2, 3)] == ['42.0', '43.0']
        assert all(sh.cell(r, id_col).number_format == '@' for r in (2, 3))
    finally:
        book.close()

    # 7. Reordered valid source report settles cleanly using authoritative snapshot measures (not inferred measures).
    orig_nov_xlsx, orig_nov_pq = reset_valid_nov()
    ident_reord, run_reord = seed(cycle, ('Actionable', 'Not actionable'), exposure=125.0, volume=1.0, rsl_days=230)
    rep_reord = run_reord / 'output/inferred_report.parquet'
    pl.read_parquet(rep_reord).reverse().with_columns(pl.lit(99999.0).alias('exposure_bdt')).write_parquet(rep_reord)
    q_reord = cycle.cycle.settlement_check(ident_reord)
    assert q_reord['batches'] == 2 and q_reord['conflicts'] == 0
    with patch('server.action_plans.commit_history', return_value={'ok': True}):
        settled_reord = cycle.cycle.settle(
            ident_reord, {'confirm': True, 'confirm_without_plan': True, 'snapshot': q_reord['snapshot']}, 'Reviewer',
        )
    settled_reord_pq = pl.read_parquet(cycle.history_dir / settled_reord['settlement']['history_parquet'])
    assert settled_reord_pq['exposure_bdt'].to_list() == [125.0, 125.0]
    assert not valid_xlsx.exists() and not valid_pq.exists()

    # 8. Compatible run without inferred_report.parquet still settles cleanly.
    orig_nov_xlsx, orig_nov_pq = reset_valid_nov()
    ident_norep, run_norep = seed(cycle, ('Actionable', 'Not actionable'), exposure=125.0, volume=1.0, rsl_days=230)
    (run_norep / 'output/inferred_report.parquet').unlink()
    q_norep = cycle.cycle.settlement_check(ident_norep)
    assert q_norep['batches'] == 2 and q_norep['conflicts'] == 0
    with patch('server.action_plans.commit_history', return_value={'ok': True}):
        settled_norep = cycle.cycle.settle(
            ident_norep, {'confirm': True, 'confirm_without_plan': True, 'snapshot': q_norep['snapshot']}, 'Reviewer',
        )
    assert (cycle.history_dir / settled_norep['settlement']['history_parquet']).is_file()
    assert not valid_xlsx.exists() and not valid_pq.exists()

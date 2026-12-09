"""Real frozen dashboard rebuild across a reviewed classification revision."""
import io
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from server.errors import RunError
from server.runs import Store
from src import report, soh_db
from src.classification import coverage
from tests.test_plan_import import returned
from ui.samples import files

ROOT = Path(__file__).resolve().parents[1]


def build(folder):
    result = subprocess.run([
        sys.executable, 'ui/build.py', '--frozen', '--data-dir', str(folder / 'input'),
        '--history-dir', str(folder / 'history'), '--output-dir', str(folder / 'output'),
        '--payload', str(folder / 'data.json'),
    ], check=False, cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture
def completed(tmp_path):
    store = Store(tmp_path / 'runs', tmp_path / 'settled', start_worker=False)
    try:
        ident = store.create('Reviewed frozen calculation')['id']
        folder = store.path(ident)
        for slot, (name, content, _) in files().items():
            store.save_file(ident, slot, name, io.BytesIO(content), len(content))
        hist, out = folder / 'history', folder / 'output'
        hist.mkdir()
        out.mkdir()
        current = report.transform(soh_db.build(folder / 'input'), date(2026, 9, 30)).with_columns(
            pl.lit(100.0).alias('exposure_bdt'), pl.lit(1.0).alias('exposure_kl'),
            pl.lit(20.0).alias('lnd_fc_bdt'), pl.lit(0.2).alias('lnd_fc_kl'),
        )
        current.write_parquet(out / 'inferred_report.parquet')
        manual = current.with_columns(pl.lit('Good stock').alias('mitigation_status'),
                                      pl.lit('Original NPD remark').alias('action_plan'))
        for name, day in [('saved-0000', date(2026, 8, 31)), ('snapshot', date(2026, 9, 30))]:
            saved = manual.with_columns(pl.lit(day).alias('report_date'))
            saved.write_excel(hist / f'{name}.xlsx')
            saved.write_parquet(hist / f'{name}.parquet')
        (folder / 'data.json').write_text(json.dumps({'SERIES': {'doh': {}}, 'STATUS': {}}))
        store.update(ident, status='ok', report_date='2026-09-30')
        build(folder)
        yield store, ident, folder
    finally:
        store.close()


def totals(payload):
    return {key: payload['STATUS'][key] for key in ('total', 'total_kl')}


def test_reviewed_revision_rebuilds_real_reports_without_recalculating_facts(completed):
    store, ident, folder = completed
    before = json.loads((folder / 'data.json').read_text())
    preserved = {name: (folder / name).read_bytes() for name in [
        'output/inferred_report.parquet', 'history/saved-0000.xlsx', 'history/saved-0000.parquet',
    ]}
    assert store.cycle.settlement_check(ident)['conflicts'] == 2
    content = returned(store, ident, {i: {'mitigation_status': 'Actionable'} for i in range(2)})
    check = store.cycle.check(ident, 'returned.xlsx', io.BytesIO(content), len(content))
    assert len(check['review']) == 2
    with pytest.raises(RunError, match='Explicit classification decision'):
        store.cycle.accept(ident, check['token'], 'Reviewer')
    assert json.loads((folder / 'data.json').read_text()) == before
    decisions = {row['batch_index']: {'choice': 'use'} for row in check['review']}
    accepted = store.cycle.accept(ident, check['token'], 'Reviewer', decisions=decisions)
    after = json.loads((folder / 'data.json').read_text())
    assert totals(before) == totals(after)
    for name, content in preserved.items():
        assert (folder / name).read_bytes() == content, name
    snapshot = pl.read_parquet(folder / 'history/snapshot.parquet')
    assert snapshot['mitigation_status'].to_list() == ['Actionable', 'Actionable']
    assert snapshot['action_plan'].to_list() == ['Original NPD remark'] * 2
    assert coverage(snapshot)['conflict_rows'] == 0
    assert store.cycle.settlement_check(ident)['conflicts'] == 0
    assert list(store.history_dir.glob('*')) == []
    audit = json.loads((folder / 'plan-audit.json').read_text())
    assert audit['revision'] == accepted['accepted_revision']
    assert {r['choice'] for r in audit['decisions']} == {'use'}
    assert (folder / 'revisions' / audit['previous_revision'] / 'manifest.json').exists()
    # Re-export must contain the accepted current labels and require no repeat decisions.
    again = returned(store, ident)
    recheck = store.cycle.check(ident, 'again.xlsx', io.BytesIO(again), len(again))
    assert not any(row['requires_resolution'] for row in recheck['review'])


def test_keep_conflict_is_explicit_and_never_unblocks_settlement(completed):
    store, ident, folder = completed
    content = returned(store, ident)
    check = store.cycle.check(ident, 'unchanged.xlsx', io.BytesIO(content), len(content))
    decisions = {row['batch_index']: {'choice': 'keep', 'reason': 'Source correction pending'}
                 for row in check['review']}
    store.cycle.accept(ident, check['token'], 'Reviewer', decisions=decisions)
    diagnostics = store.cycle.settlement_check(ident)
    assert diagnostics['conflicts'] == 2
    with pytest.raises(RunError, match='Resolve every Good stock'):
        store.cycle.settle(ident, {'confirm': True, 'snapshot': diagnostics['snapshot']}, 'Reviewer')
    assert list(store.history_dir.glob('*')) == []
    assert coverage(pl.read_parquet(folder / 'history/snapshot.parquet'))['units']['bdt']['known_total'] == 200


def test_in_app_conflict_resolution_rebuilds_real_reports_and_conserves_totals(completed):
    store, ident, folder = completed
    before = json.loads((folder / 'data.json').read_text())
    preserved = {name: (folder / name).read_bytes() for name in [
        'output/inferred_report.parquet', 'history/saved-0000.xlsx', 'history/saved-0000.parquet',
    ]}
    conflicts = store.cycle.conflicts_check(ident)
    assert conflicts['conflicts'] == 2
    decisions = {row['batch_index']: {'status': row['suggested_status'] or 'Actionable', 'reason': 'Resolved in app'}
                 for row in conflicts['rows']}
    updated = store.cycle.resolve_conflicts(ident, conflicts['revision'], decisions, 'Reviewer')
    assert updated['plan_state'] == 'provisional'
    assert updated['classification']['conflicts'] == 0
    after = json.loads((folder / 'data.json').read_text())
    assert totals(before) == totals(after)
    for name, content in preserved.items():
        assert (folder / name).read_bytes() == content, name
    snapshot = pl.read_parquet(folder / 'history/snapshot.parquet')
    assert snapshot['action_plan'].to_list() == ['Original NPD remark'] * 2
    assert store.cycle.settlement_check(ident)['conflicts'] == 0
    assert not (folder / 'accepted-plan.xlsx').exists()
    audit = json.loads((folder / 'plan-audit.json').read_text())
    assert audit['source'] == 'in_app'
    assert len(audit['decisions']) == 2


def test_policy_upgrade_invalidates_stale_wire_cache_and_upgrades_300d_good_stock(completed):
    import http.client
    import threading

    from server.app import make_server
    from server.meta import POLICY_VERSION
    from ui.payload_codec import unpack_payload
    from ui.wire_cache import write_wire_cache

    store, ident, folder = completed
    # Craft a completed pre-v3 run: Good stock at exactly rsl_days=300 with zero risk and complete inputs.
    snap = pl.read_parquet(folder / 'history/snapshot.parquet').with_columns(
        pl.lit(300).alias('rsl_days'),
        pl.lit(0.0).alias('exposure_bdt'), pl.lit(0.0).alias('exposure_kl'),
        pl.lit(0.0).alias('lnd_fc_bdt'), pl.lit(0.0).alias('lnd_fc_kl'),
        pl.lit(1.0).alias('avg_sec_m'),
        pl.lit('RSL>10M_Good stock').alias('mitigation_status'),
    )
    snap.write_excel(folder / 'history/snapshot.xlsx', worksheet='Sheet1', float_precision=15)
    snap.write_parquet(folder / 'history/snapshot.parquet')
    store._classification_cache.pop(ident, None)

    # Simulate stale pre-v3 data.json (reporting_schema=2, no classification_policy, Good stock category) and wire cache.
    stale_payload = json.loads((folder / 'data.json').read_text())
    stale_payload['STATUS'].pop('classification_policy', None)
    stale_payload['SERIES'].pop('classification_policy', None)
    for facet in stale_payload['STATUS'].get('facets', []):
        facet['category'] = 'Good stock'
    (folder / 'data.json').write_text(json.dumps(stale_payload, separators=(',', ':')))
    wire_dir = write_wire_cache(stale_payload, folder / 'data.json', folder / 'wire')
    manifest_path = wire_dir / 'manifest.json'
    old_manifest = json.loads(manifest_path.read_text())
    old_manifest.pop('classification_policy', None)
    manifest_path.write_text(json.dumps(old_manifest))

    # Settlement and live run card see the v3 300-day conflict; opening the dashboard must upgrade to match.
    assert store.get(ident)['classification']['conflicts'] == 2
    assert store.cycle.settlement_check(ident)['conflicts'] == 2

    server = make_server(store, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=30)
        try:
            conn.request('GET', f'/?run={ident}')
            resp = conn.getresponse()
            assert resp.status == 200
            resp.read()
            conn.request('GET', f'/api/runs/{ident}/data/status')
            sr = conn.getresponse()
            assert sr.status == 200
            status = unpack_payload({'STATUS': json.loads(sr.read())})['STATUS']
            assert status['classification_policy'] == POLICY_VERSION
            assert status['coverage'][-1]['conflict_rows'] == 2
            assert {f['category'] for f in status['facets'] if f['m'][-1] is not None} == {'Classification conflict'}
            new_manifest = json.loads(manifest_path.read_text())
            assert new_manifest['classification_policy'] == POLICY_VERSION
        finally:
            conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_policy_upgrade_succeeds_when_legacy_snapshot_misses_stock_bdt_and_lnd_kl(completed):
    import http.client
    import threading

    from server.app import make_server
    from server.meta import POLICY_VERSION
    from ui.payload_codec import unpack_payload

    store, ident, folder = completed
    # Legacy snapshot lacking both total_closing_stock_bdt and lnd_fc_kl triggers both movement and status upgrades.
    for stem in ('saved-0000', 'snapshot'):
        dropped = pl.read_parquet(folder / f'history/{stem}.parquet').drop('total_closing_stock_bdt', 'lnd_fc_kl')
        dropped.write_excel(folder / f'history/{stem}.xlsx', worksheet='Sheet1', float_precision=15)
        dropped.write_parquet(folder / f'history/{stem}.parquet')
    stale = json.loads((folder / 'data.json').read_text())
    stale['STATUS'].pop('classification_policy', None)
    stale['SERIES'].pop('classification_policy', None)
    (folder / 'data.json').write_text(json.dumps(stale, separators=(',', ':')))

    server = make_server(store, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=30)
        try:
            conn.request('GET', f'/?run={ident}')
            resp = conn.getresponse()
            assert resp.status == 200
            resp.read()
            conn.request('GET', f'/api/runs/{ident}/data/status')
            sr = conn.getresponse()
            assert sr.status == 200
            status = unpack_payload({'STATUS': json.loads(sr.read())})['STATUS']
            assert status['classification_policy'] == POLICY_VERSION
            assert status['coverage'][-1]['conflict_rows'] == 2
        finally:
            conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_in_app_resolution_real_rebuild_succeeds_with_numeric_batch_index(completed):
    store, ident, folder = completed
    # Store integer batch_index in both inferred_report.parquet and saved history snapshots.
    inferred = pl.read_parquet(folder / 'output/inferred_report.parquet')
    ids = pl.Series('batch_index', [42 + i for i in range(inferred.height)], dtype=pl.Int64)
    inferred.with_columns(ids).write_parquet(folder / 'output/inferred_report.parquet')
    for stem in ('saved-0000', 'snapshot'):
        frame = pl.read_parquet(folder / f'history/{stem}.parquet').with_columns(ids)
        frame.write_excel(folder / f'history/{stem}.xlsx', worksheet='Sheet1', float_precision=15)
        frame.write_parquet(folder / f'history/{stem}.parquet')
    store._classification_cache.pop(ident, None)

    conflicts = store.cycle.conflicts_check(ident)
    assert conflicts['conflicts'] == 2
    assert [row['batch_index'] for row in conflicts['rows']] == ['42', '43']
    decisions = {row['batch_index']: {'status': 'Actionable', 'reason': 'Numeric key real rebuild'}
                 for row in conflicts['rows']}
    # Real rebuild (not fake_rebuild) exercises ui/build.py --frozen and src/rescue.py joins end-to-end.
    updated = store.cycle.resolve_conflicts(ident, conflicts['revision'], decisions, 'Reviewer')
    assert updated['classification']['conflicts'] == 0
    assert store.cycle.settlement_check(ident)['conflicts'] == 0

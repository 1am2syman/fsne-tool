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

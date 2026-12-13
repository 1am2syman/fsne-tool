"""Crash recovery and admission tests for the accepted run revision boundary."""
from __future__ import annotations

import http.client
import json
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from unittest.mock import patch

import polars as pl
import pytest

from server.app import make_server
from server.errors import RunError
from server.plan_publication import JOURNAL, digest
from server.runs import Store
from tests.test_plan_import import accept, check, fake_rebuild, returned, seed


@pytest.fixture
def cycle(tmp_path):
    store = Store(tmp_path / 'runs', tmp_path / 'shared', start_worker=False)
    try:
        yield store
    finally:
        store.close()


def candidate(store):
    ident, run = seed(store)
    checked = check(store, ident, returned(store, ident, {0: {'action_plan': 'Reviewed NPD plan'}}))
    return ident, run, checked


def accepted_bundle(run):
    names = ['history/snapshot.xlsx', 'history/snapshot.parquet', 'data.json',
             'output/movement_series.parquet', 'output/movement_parents.parquet',
             'output/action_plan.xlsx', 'accepted-plan.xlsx', 'plan-audit.json', 'meta.json']
    return {name: digest(run / name) if (run / name).exists() else None for name in names}


def assert_published(store, ident, run):
    meta = store.get(ident)
    assert meta['plan_state'] == 'plan_uploaded'
    assert json.loads((run / 'data.json').read_text())['revision'] == 'new'
    for name in ('movement_series', 'movement_parents'):
        assert pl.read_parquet(run / 'output' / (name + '.parquet'))['revision'][0] == 'new'
    for name, reader in [('snapshot.xlsx', pl.read_excel), ('snapshot.parquet', pl.read_parquet)]:
        assert reader(run / 'history' / name)['action_plan'][0] == 'Reviewed NPD plan'
    audit = json.loads((run / 'plan-audit.json').read_text())
    assert audit['revision'] == meta['accepted_revision'] == meta['plan_upload']['revision']
    assert json.loads((run / 'decision-history' / (audit['revision'] + '.json')).read_text()) == audit
    assert not (run / JOURNAL).exists()
    assert not (run / 'pending-plan.json').exists()
    assert not (run / 'output/action_plan.xlsx').exists()


def test_failed_candidate_build_leaves_entire_accepted_bundle_unchanged(cycle):
    ident, run, checked = candidate(cycle)
    before = accepted_bundle(run)
    def broken(*args):
        fake_rebuild(*args)
        raise RunError('failed dashboard build')
    with patch.object(cycle.cycle, 'rebuild', side_effect=broken), pytest.raises(RunError, match='failed dashboard'):
        cycle.cycle.accept(ident, checked['token'], 'Reviewer')
    assert accepted_bundle(run) == before
    assert not list(run.glob('.plan-stage-*'))
    assert (run / 'pending-plan.json').exists()


# Every changed target, both immediately before and after its replace. The
# immutable source remains recoverable even when a replace reports late failure.
@pytest.mark.parametrize('target', ['history/snapshot.xlsx', 'history/snapshot.parquet',
    'output/movement_series.parquet', 'output/movement_parents.parquet', 'data.json',
    'accepted-plan.xlsx', 'plan-audit.json', 'decision-history', 'meta.json'])
@pytest.mark.parametrize('after', [False, True])
def test_each_partial_swap_recovers_complete_revision(cycle, target, after):
    ident, run, checked = candidate(cycle)
    before = accepted_bundle(run)
    original = Path.replace
    hit = False
    def failing(source, destination):
        nonlocal hit
        dest = Path(destination)
        match = (dest.parent == run / 'decision-history' if target == 'decision-history' else dest == run / target)
        if source.name.endswith('.publishing') and match and not hit:
            hit = True
            if after:
                original(source, destination)
            raise OSError('injected swap failure')
        return original(source, destination)
    with patch.object(Path, 'replace', failing), pytest.raises(RunError, match='temporarily unavailable'):
        accept(cycle, ident, checked)
    assert hit and (run / JOURNAL).exists()
    assert list(run.glob('.plan-stage-*'))
    # All entry points, including path(), must recover before returning.
    cycle.path(ident)
    assert_published(cycle, ident, run)
    revisions = list((run / 'revisions').iterdir())
    assert len(revisions) == 1
    for name, previous in before.items():
        if previous is not None:
            assert digest(revisions[0] / name) == previous


@pytest.mark.parametrize('target', ['output/action_plan.xlsx', 'pending-plan.xlsx', 'pending-plan.json'])
def test_failed_deletion_stays_recoverable(cycle, target):
    ident, run, checked = candidate(cycle)
    native = Path.unlink
    def failing(path, *args, **kwargs):
        if path == run / target:
            raise OSError('cannot delete yet')
        return native(path, *args, **kwargs)
    with patch.object(Path, 'unlink', failing), pytest.raises(RunError, match='temporarily unavailable'):
        accept(cycle, ident, checked)
    cycle.get(ident)
    assert_published(cycle, ident, run)


def test_reader_fails_closed_when_recovery_cannot_finish(cycle):
    ident, run, checked = candidate(cycle)
    native = Path.replace
    def failing(path, destination):
        if path.name.endswith('.publishing'):
            raise OSError('disk unavailable')
        return native(path, destination)
    with patch.object(Path, 'replace', failing):
        with pytest.raises(RunError, match='temporarily unavailable'):
            accept(cycle, ident, checked)
        for read in (lambda: cycle.get(ident), cycle.list, lambda: cycle.path(ident),
                     lambda: cycle.plan_notes(ident), lambda: cycle.cycle.settlement_check(ident)):
            with pytest.raises(RunError, match='temporarily unavailable'):
                read()
    cycle.get(ident)
    assert_published(cycle, ident, run)


class SimulatedCrash(BaseException):
    pass


def test_restart_rolls_forward_before_interrupted_run_recovery(cycle):
    ident, run, checked = candidate(cycle)
    native = Path.replace
    def crash(path, destination):
        result = native(path, destination)
        if path.name == 'data.json.publishing':
            raise SimulatedCrash()
        return result
    with patch.object(Path, 'replace', crash), pytest.raises(SimulatedCrash):
        accept(cycle, ident, checked)
    assert (run / JOURNAL).exists()
    cycle.close()
    with Store(cycle.dir, cycle.history_dir, start_worker=False) as restarted:
        assert_published(restarted, ident, run)


def test_failure_before_journal_commit_changes_no_accepted_files(cycle):
    ident, run, checked = candidate(cycle)
    before = accepted_bundle(run)
    native = Path.replace
    def fail(path, destination):
        if Path(destination) == run / JOURNAL:
            raise OSError('journal failed before commit')
        return native(path, destination)
    with patch.object(Path, 'replace', fail), pytest.raises(OSError, match='journal failed'):
        accept(cycle, ident, checked)
    assert accepted_bundle(run) == before
    assert not (run / JOURNAL).exists()


def test_stale_pending_token_and_revision_rechecked_after_build(cycle):
    ident, run, checked = candidate(cycle)
    before = accepted_bundle(run)
    def replaced_check(*args):
        fake_rebuild(*args)
        check(cycle, ident, returned(cycle, ident, {0: {'action_plan': 'newer check'}}))
    with patch.object(cycle.cycle, 'rebuild', side_effect=replaced_check), pytest.raises(RunError, match='expired'):
        cycle.cycle.accept(ident, checked['token'], 'Reviewer')
    assert accepted_bundle(run) == before
    checked = check(cycle, ident, returned(cycle, ident))
    def revised(*args):
        fake_rebuild(*args)
        cycle.update(ident, label='Changed while staging')
    with patch.object(cycle.cycle, 'rebuild', side_effect=revised), pytest.raises(RunError, match='expired'):
        cycle.cycle.accept(ident, checked['token'], 'Reviewer')
    assert (run / 'data.json').read_text() == '{"revision":"old"}'


def test_cancel_before_commit_preserves_old_and_during_commit_drains(cycle):
    ident, run, checked = candidate(cycle)
    before = accepted_bundle(run)
    with cycle.operation('accept', run_id=ident) as op:
        def cancelled(*args):
            fake_rebuild(*args)
            op.cancel_event.set()
        with patch.object(cycle.cycle, 'rebuild', side_effect=cancelled), pytest.raises(InterruptedError):
            cycle.cycle.accept(ident, checked['token'], 'Reviewer')
    assert accepted_bundle(run) == before
    native = Path.replace
    entered, release = threading.Event(), threading.Event()
    def pause(path, destination):
        if path.name == 'snapshot.xlsx.publishing':
            entered.set()
            assert release.wait(10)
        return native(path, destination)
    def publish():
        with cycle.operation('accept', run_id=ident):
            return accept(cycle, ident, checked)
    with patch.object(Path, 'replace', pause), ThreadPoolExecutor(1) as pool:
        future = pool.submit(publish)
        try:
            assert entered.wait(10)
            cycle.lifecycle.request_stop(confirm_active=True)
            assert not cycle.lifecycle.wait_drained(0)
        finally:
            release.set()
        future.result(timeout=10)
    assert cycle.lifecycle.wait_drained(0)
    assert_published(cycle, ident, run)


def test_http_reads_wait_for_complete_publication(cycle):
    ident, run, checked = candidate(cycle)
    server = make_server(cycle, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    native = Path.replace
    entered, release = threading.Event(), threading.Event()
    def pause(path, destination):
        if path.name == 'data.json.publishing':
            entered.set()
            assert release.wait(10)
        return native(path, destination)
    def read(rest):
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
        try:
            conn.request('GET', f'/api/runs/{ident}{rest}')
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()
    try:
        with patch.object(Path, 'replace', pause), ThreadPoolExecutor(5) as pool:
            publication = pool.submit(accept, cycle, ident, checked)
            assert entered.wait(10)
            futures = [pool.submit(read, rest) for rest in ('', '/notes', '/settlement-check', '/report.xlsx')]
            try:
                # Readers get ample time, yet cannot complete mid-publication.
                finished, _ = wait(futures, timeout=1.5)
                assert not finished and (run / JOURNAL).exists()
            finally:
                release.set()
            publication.result(timeout=10)
            responses = [future.result(timeout=10) for future in futures]
            assert all(code == 200 for code, _ in responses)
            assert json.loads(responses[0][1])['plan_state'] == 'plan_uploaded'
            assert json.loads(responses[2][1])['without_plan'] is False
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join()


def test_revision_bundle_and_decision_history_remain_reviewable(cycle):
    ident, run, checked = candidate(cycle)
    accept(cycle, ident, checked)
    first = json.loads((run / 'plan-audit.json').read_text())
    first_revision = cycle.get(ident)['accepted_revision']
    checked = check(cycle, ident, returned(cycle, ident, {0: {'action_plan': 'Second reviewed plan'}}))
    accept(cycle, ident, checked)
    prior = run / 'revisions' / first_revision
    assert (prior / 'accepted-plan.xlsx').exists()
    assert json.loads((prior / 'plan-audit.json').read_text()) == first
    assert len(list((run / 'decision-history').glob('*.json'))) == 2


def test_windows_fsync_requires_writable_descriptor_in_publish_sync_tree_and_recover(cycle, tmp_path):
    """Windows CRT _commit/FlushFileBuffers rejects read-only fds with EBADF."""
    import errno
    import os
    import stat

    from server import plan_publication

    real_fsync = os.fsync
    fsync_calls = 0

    def windows_like_fsync(fd: int) -> None:
        nonlocal fsync_calls
        fsync_calls += 1
        if os.name != 'nt':
            import fcntl

            access_mode = fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE
            if access_mode == os.O_RDONLY:
                raise OSError(errno.EBADF, 'Bad file descriptor')
        real_fsync(fd)

    ident, run, checked = candidate(cycle)
    with patch.object(plan_publication, '_IS_WINDOWS', True), patch.object(plan_publication.os, 'fsync', windows_like_fsync):
        accept(cycle, ident, checked)
        assert_published(cycle, ident, run)
        assert fsync_calls > 0

        # Also cover read-only files inside sync_tree (e.g. copied stage files with READONLY attribute).
        readonly_dir = tmp_path / 'readonly-stage'
        readonly_dir.mkdir()
        ro_file = readonly_dir / 'data.bin'
        ro_file.write_bytes(b'frozen')
        ro_file.chmod(stat.S_IREAD)
        try:
            before_calls = fsync_calls
            plan_publication.sync_tree(readonly_dir)
            assert fsync_calls == before_calls + 1
            assert not (ro_file.stat().st_mode & stat.S_IWRITE)
        finally:
            ro_file.chmod(stat.S_IREAD | stat.S_IWRITE)

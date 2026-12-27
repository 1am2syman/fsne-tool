"""Run storage and the pipeline worker.

Each run lives in ``runs/RUN-0001/``::

    input/     the uploaded files under the names the queries look for
    history/   private copies of settled history plus this run's own snapshot
    output/    pipeline outputs
    data.json  dashboard data rendered with the shared current template
    meta.json  status, timings, detected report date
    log.txt    stdout/stderr of every pipeline step
"""

from __future__ import annotations

import calendar
import ctypes
import json
import os
import queue
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import traceback
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from . import plan_publication
from .errors import RunError
from .meta import (
    POLICY_VERSION,
    STATUSES,
    TRANSIENT_META,
    decorate,
    previous_month,
    run_revision,
)
from .upload_validation import (
    make_guidance,
    pipeline_failure,
    pipeline_message,  # noqa: F401 - re-exported for callers and tests
    validate_sales_month,
    validate_upload,
)

if TYPE_CHECKING:
    from .action_plans import ActionPlanCycle

ROOT = Path(__file__).resolve().parent.parent
BUNDLED_HISTORY = ROOT / "history"


def default_data_dir() -> Path:
    """Keep user runs and settled history outside the repository checkout."""
    if sys.platform == "win32":
        # FOLDERID_Documents resolves redirected/OneDrive Documents and Unicode paths.
        folder_id = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("fdd39ad0-238f-46af-adb4-6c85480369c7").bytes_le)
        result = ctypes.c_wchar_p()
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        shell.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
        shell.SHGetKnownFolderPath.restype = ctypes.c_long
        ole = ctypes.WinDLL("ole32", use_last_error=True)
        ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole.CoTaskMemFree.restype = None
        try:
            status = shell.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(result))
            if status != 0 or not result.value:
                raise OSError("Windows could not locate Documents; set FSNE_RUNS_DIR and FSNE_HISTORY_DIR")
            return Path(result.value) / "FSNE"
        finally:
            if result:
                ole.CoTaskMemFree(ctypes.cast(result, ctypes.c_void_p))
    return Path.home() / "Documents" / "FSNE"


def default_runs_dir() -> Path:
    override = os.environ.get("FSNE_RUNS_DIR")
    if override:
        return Path(override)
    from .storage import load_settings

    saved = load_settings().get("runs_dir")
    return Path(saved) if saved else default_data_dir() / "runs"


def default_history_dir() -> Path:
    override = os.environ.get("FSNE_HISTORY_DIR")
    if override:
        return Path(override)
    from .storage import load_settings

    saved = load_settings().get("history_dir")
    return Path(saved) if saved else default_data_dir() / "history"


def _seed_history(target: Path, bundled: Path = BUNDLED_HISTORY) -> None:
    """Seed a brand-new external history directory once from the bundled baseline snapshots."""
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".history-seed-", dir=target.parent))
    try:
        if bundled.is_dir():
            for source in sorted(bundled.glob("*.xlsx")):
                shutil.copyfile(source, staging / source.name)
        try:
            staging.rename(target)
        except OSError:
            if not target.exists():
                raise
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _seed_empty_history(target: Path, bundled: Path = BUNDLED_HISTORY) -> None:
    """Copy bundled baseline snapshots into an empty history directory."""
    target.mkdir(parents=True, exist_ok=True)
    if any(p.is_file() and not p.name.startswith("~$") for p in target.glob("*.xlsx")):
        return
    if not bundled.is_dir():
        return
    for source in sorted(bundled.glob("*.xlsx")):
        dest = target / source.name
        if not dest.exists():
            shutil.copyfile(source, dest)


RUN_ID = re.compile(r"^RUN-\d{4,}$")

# slot -> (label, canonical file stem, allowed extensions). The stems are what
# the translated queries match on (see src/io.matching_files callers).
SLOTS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "config": ("Run configuration", "config", (".xlsx", ".xlsm")),
    "secondary": ("Secondary sales, month on month", "Mode_Sec_Month on Month", (".xlsb", ".xlsx", ".xlsm")),
    "hierarchy": ("Product hierarchy", "PH_FG", (".xlsx",)),
    "shelflife": ("Shelf-life report", "Product Shelflife Report", (".csv",)),
    "company_stock": ("MBL depot FG (ZFSNE)", "company_stock", (".xlsx", ".xlsm")),
    "company_primary": ("MBL primary sales (Mode_Pri)", "company_primary", (".xlsx", ".xlsm")),
}
OPTIONAL_SLOTS: frozenset[str] = frozenset({"config", "company_stock", "company_primary"})
MAX_UPLOAD = 1 << 30  # 1 GiB


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(
        self,
        runs_dir: Path | None = None,
        history_dir: Path | None = None,
        *,
        start_worker: bool = True,
        leases=None,
        lifecycle=None,
        child_owner=None,
        cache_dir: Path | None = None,
    ) -> None:
        """Acquire root leases by default; injected leases transfer only on success.

        The caller retains responsibility for an injected lease if construction fails.
        Call close() (or use the context manager) to release successful ownership.
        """
        from desktop.contracts import DataRoots

        from .ownership import (
            acquire_roots,
            resolve_roots,
            settings_lock,
            settings_path,
        )

        with settings_lock(settings_path(), timeout=30):
            resolved = resolve_roots()
        roots = DataRoots(Path(runs_dir or resolved.roots.runs).absolute(),
                          Path(history_dir or resolved.roots.history).absolute())
        seed = history_dir is None and resolved.seed_default_history
        owned_here = leases is None
        held = acquire_roots(roots) if owned_here else leases
        created_owner = None
        try:
            if held.roots != roots:
                raise ValueError("injected leases do not match requested roots")
            if runs_dir is None or history_dir is None:
                with settings_lock(settings_path(), timeout=30):
                    current = resolve_roots()
                    if ((runs_dir is None and current.roots.runs != roots.runs)
                            or (history_dir is None and current.roots.history != roots.history)):
                        raise RunError("Storage settings changed during startup; retry")
            held.verify_roots()
            self.dir = roots.runs.resolve()
            self.history_dir = roots.history.resolve()
            self._private_cache = cache_dir is None
            self.cache_dir = cache_dir or self.dir / ".fsne-cache"
            self.dir.mkdir(parents=True, exist_ok=True)
            held.verify_roots()
            if seed and self.history_dir != BUNDLED_HISTORY.resolve():
                _seed_history(self.history_dir, BUNDLED_HISTORY)
                held.verify_roots()
            from desktop.processes import create_child_owner

            from .lifecycle import create_lifecycle

            self.lifecycle = lifecycle or create_lifecycle()
            if child_owner is None:
                created_owner = create_child_owner()
                self.child_owner = created_owner
            else:
                self.child_owner = child_owner
            self._owns_child_owner = child_owner is None
            self._admission = threading.Condition()
            self._root_active = 0
            self._switching = False
            self._request = threading.local()
            self.lock = threading.RLock()
            self._classification_cache: dict[str, tuple[tuple[int, int, int, str], dict | None]] = {}
            self._cycle: ActionPlanCycle | None = None
            self.jobs: queue.Queue[str | None] = queue.Queue()
            self._job_operations = {}
            self.process = None
            self.process_run: str | None = None
            self.recover_publications()
            self._recover_interrupted()
            self.worker = threading.Thread(target=self._worker, daemon=True, name="fsne-runs")
            if start_worker:
                self.worker.start()
            self.leases = held
            self._closed = False
        except BaseException:
            if created_owner is not None:
                created_owner.close()
            if owned_here:
                held.close()
            raise

    @property
    def cycle(self) -> ActionPlanCycle:
        if self._cycle is None:
            from .action_plans import ActionPlanCycle

            self._cycle = ActionPlanCycle(self)
        return self._cycle

    def _recover_interrupted(self) -> None:
        for meta in self.list(include_classification=False):
            if meta["status"] in {"queued", "running"}:
                meta.update(
                    status="bad",
                    error="Interrupted: the server restarted during this run",
                    error_guidance=make_guidance(
                        None,
                        "interrupted",
                        "Run interrupted when FSNE restarted",
                        "The app restarted before this run finished.",
                        ["Open Setup and start a new run with your files."],
                        audience="user",
                    ),
                )
                self._write(meta)

    def is_busy(self) -> bool:
        with self.lock:
            if self.process is not None or self.process_run is not None:
                return True
            return any(m["status"] in {"queued", "running"} for m in self.list(include_classification=False))

    def reconfigure(self, runs_dir: Path, history_dir: Path, *, seed_history: bool = False,
                    save=None, expected_settings=None) -> None:
        """Drain root-bound work, retain old leases, then switch under replacement leases."""
        from desktop.contracts import ContractError, DataRoots

        from .ownership import settings_lock, settings_path

        roots = DataRoots(runs_dir.expanduser().absolute(), history_dir.expanduser().absolute())
        with self.lock, self._admission:
            if self._switching:
                raise RunError("Storage is already changing")
            if self.is_busy() or self._job_operations or any(op.kind == "pipeline" for op in self.lifecycle.operations()):
                raise RunError("Wait for the active run to finish or cancel it before changing storage folders.")
            self._switching = True
            self._admission.notify_all()
        self.lifecycle.cancel_staging(kind="wire_upgrade")
        try:
            with self._admission:
                own = 1 if getattr(self._request, "operation", None) is not None else 0
                if not self._admission.wait_for(lambda: self._root_active <= own, timeout=3):
                    raise RunError("Storage is busy; retry after current requests finish.")
            with self.lock:
                if self.is_busy():
                    raise RunError("Wait for the active run to finish or cancel it before changing storage folders.")
                with settings_lock(settings_path(), timeout=0):
                    from .storage import load_settings

                    if expected_settings is not None and load_settings() != expected_settings:
                        raise RunError("Storage settings changed; reload and retry")
                    replacement = self.leases.prepare_replacement(roots)
                    with replacement:
                        self._apply_replacement(roots, replacement, seed_history, save)
        except ContractError as exc:
            if exc.code == "unsupported_root":
                raise RunError(str(exc)) from exc
            raise
        finally:
            with self._admission:
                self._switching = False
                self._admission.notify_all()

    def _apply_replacement(self, roots, replacement, seed_history, save) -> None:
        op = getattr(self._request, "operation", None)
        if op is not None and op.cancel_event.is_set():
            raise RunError("Storage change cancelled")
        replacement.verify_roots()
        roots.runs.mkdir(parents=True, exist_ok=True)
        roots.history.mkdir(parents=True, exist_ok=True)
        replacement.verify_roots()
        from .storage import _can_write_directory

        if not _can_write_directory(roots.runs) or not _can_write_directory(roots.history):
            raise RunError("FSNE cannot write to the selected storage folders")
        if seed_history and roots.history.resolve() != BUNDLED_HISTORY.resolve():
            _seed_empty_history(roots.history, BUNDLED_HISTORY)
            replacement.verify_roots()
        if op is not None and op.cancel_event.is_set():
            raise RunError("Storage change cancelled")
        old = self.dir, self.history_dir, self.cache_dir
        self.dir, self.history_dir = roots.runs.resolve(), roots.history.resolve()
        if self._private_cache:
            self.cache_dir = self.dir / ".fsne-cache"
        self._classification_cache.clear()
        try:
            self.recover_publications()
            self._recover_interrupted()
            replacement.verify_roots()
            if save is not None:
                request_op = getattr(self._request, "operation", None)
                if request_op is not None:
                    request_op.enter_publication()
                save()
        except BaseException:
            self.dir, self.history_dir, self.cache_dir = old
            raise
        self.leases = replacement.commit()

    def close(self) -> None:
        """Finish accepted jobs and then stop the worker."""
        if self._closed:
            return
        self.lifecycle.request_stop(confirm_active=True)
        self.jobs.put(None)
        if self.worker.is_alive():
            self.worker.join()
        else:
            for run_id, op in list(self._job_operations.items()):
                with self.lock:
                    if self.get(run_id, include_classification=False)["status"] == "queued":
                        self.update(run_id, status="cancelled", step=None, error="Cancelled during shutdown")
                op.close()
                del self._job_operations[run_id]
                with self._admission:
                    self._root_active -= 1
                    self._admission.notify_all()
        with self._admission:
            while self._root_active:
                self._admission.wait()
        if self._owns_child_owner:
            self.child_owner.close()
        else:
            self.child_owner.cancel_all()
        self.leases.close()
        self._closed = True

    @contextmanager
    def operation(self, kind: str, *, run_id: str | None = None):
        """Pin current roots while an admitted operation and its response complete."""
        op = self.lifecycle.admit(kind, run_id=run_id)
        try:
            with self._admission:
                if self._switching:
                    raise RunError("Storage is changing; retry the request")
                self._root_active += 1
            self._request.operation = op
            self._request.cancel_ref = [op, threading.Event()]
            try:
                from src.saved_reports import publication_hook

                self.leases.verify_roots()
                with publication_hook(self.publication):
                    yield op
            finally:
                current = self._request.operation
                self._request.operation = None
                self._request.cancel_ref = None
                if current is not op and current is not None:
                    current.close()
                with self._admission:
                    self._root_active -= 1
                    self._admission.notify_all()
        finally:
            op.close()

    @contextmanager
    def publication(self):
        """Bound one lazy cache replacement, retaining admission between writes."""
        op = getattr(self._request, "operation", None)
        if op is None:
            if self.lifecycle.cancel_event.is_set():
                raise InterruptedError("operation cancelled before publication")
            yield
            return
        self.leases.verify_roots()
        summary = next((item for item in self.lifecycle.operations() if item.operation_id == op.operation_id), None)
        if summary is None:
            raise InterruptedError("operation no longer admitted")
        if summary.phase == "publishing":
            yield
            return
        op.enter_publication()
        try:
            yield
        finally:
            self.continue_after_publication(summary.kind, summary.run_id)

    def continue_after_publication(self, kind: str, run_id: str | None):
        """Finish bounded publication before starting cancellable follow-up work."""
        from desktop.contracts import ContractError

        previous = getattr(self._request, "operation", None)
        if previous is None:
            return None
        try:
            following = self.lifecycle.admit(kind, run_id=run_id)
        except ContractError as exc:
            if exc.code == "stopping":
                previous.cancel_event.set()
                raise InterruptedError("operation cancelled after publication") from exc
            raise
        self._request.operation = following
        previous.close()
        cancel_ref = getattr(self._request, "cancel_ref", None)
        if cancel_ref is not None:
            cancel_ref[0] = following
            if cancel_ref[1].is_set():
                following.cancel_event.set()
        return following

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    # ---- storage -------------------------------------------------------
    def path(self, run_id: str) -> Path:
        if not RUN_ID.fullmatch(run_id):
            raise RunError("Unknown run")
        with self.lock:
            run = self.dir / run_id
            plan_publication.recover(run)
            return run

    def recover_publications(self) -> None:
        with self.lock:
            for run in self.dir.glob("RUN-*"):
                if run.is_dir() and RUN_ID.fullmatch(run.name):
                    plan_publication.recover(run)

    def _write(self, meta: dict) -> None:
        with self.lock:
            target = self.path(meta["id"]) / "meta.json"
            tmp = target.with_suffix(".tmp")
            record = {key: value for key, value in meta.items() if key not in TRANSIENT_META}
            tmp.write_text(json.dumps(record, indent=1))
            for attempt in range(10):
                try:
                    tmp.replace(target)
                    return
                except OSError as exc:
                    if not (getattr(exc, "winerror", None) in (5, 32, 33) or isinstance(exc, PermissionError)) or attempt == 9:
                        raise
                    time.sleep(0.15 * (attempt + 1))

    @staticmethod
    def _snapshot_file(run: Path) -> Path | None:
        parquet = run / "history/snapshot.parquet"
        if parquet.is_file():
            return parquet
        xlsx = run / "history/snapshot.xlsx"
        return xlsx if xlsx.is_file() else None

    def _snapshot_classification(self, run_id: str, meta: dict, *, allow_compute: bool = True) -> dict | None:
        if meta.get("status") != "ok":
            return None
        run = self.dir / run_id
        target = self._snapshot_file(run)
        if target is None:
            return None
        try:
            stat = target.stat()
        except OSError:
            return None
        key = (POLICY_VERSION, stat.st_mtime_ns, stat.st_size, target.name)
        cached = self._classification_cache.get(run_id)
        if cached is not None and cached[0] == key:
            return dict(cached[1]) if cached[1] is not None else None
        summary = meta.get("summary") or {}
        persisted_cls = summary.get("classification")
        if (summary.get("classification_policy") == POLICY_VERSION
                and summary.get("classification_snapshot_mtime") == stat.st_mtime_ns
                and summary.get("classification_snapshot_size") == stat.st_size
                and isinstance(persisted_cls, dict)
                and "reviewed" in persisted_cls):
            diag = dict(persisted_cls)
            self._classification_cache[run_id] = (key, diag)
            return dict(diag)
        if not allow_compute:
            return None
        import fastexcel
        import polars as pl

        try:
            diag = snapshot_classification_summary(target)
        except (OSError, ValueError, KeyError, RuntimeError, RunError,
                pl.exceptions.PolarsError, fastexcel.FastExcelError):
            return None
        # read_saved_report(snapshot.xlsx) atomically creates snapshot.parquet;
        # cache under the post-read authoritative target so the next call hits.
        final_target = run / "history/snapshot.parquet"
        if not final_target.is_file():
            final_target = target
        try:
            final_stat = final_target.stat()
            final_key = (POLICY_VERSION, final_stat.st_mtime_ns, final_stat.st_size, final_target.name)
        except OSError:
            final_key = key
        self._classification_cache[run_id] = (final_key, diag)
        return dict(diag)

    def persist_classification(self, run_id: str, info: dict, *, expected_revision: str) -> bool:
        """Persist subprocess-computed classification diagnostics onto meta.json after revalidation."""
        diag = info.get("classification")
        if not isinstance(diag, dict) or info.get("classification_policy") != POLICY_VERSION:
            return False
        snap_name = info.get("snapshot_name")
        snap_mtime = info.get("classification_snapshot_mtime")
        snap_size = info.get("classification_snapshot_size")
        if not isinstance(snap_name, str) or not isinstance(snap_mtime, int) or not isinstance(snap_size, int):
            return False
        with self.lock:
            try:
                meta = self.get(run_id, include_classification=False)
            except RunError:
                return False
            if meta.get("status") != "ok" or run_revision(meta) != expected_revision:
                return False
            target = self._snapshot_file(self.path(run_id))
            if target is None or target.name != snap_name:
                return False
            try:
                st = target.stat()
            except OSError:
                return False
            if st.st_mtime_ns != snap_mtime or st.st_size != snap_size:
                return False
            summary = dict(meta.get("summary") or {})
            changed = (
                summary.get("classification_policy") != POLICY_VERSION
                or summary.get("classification_snapshot_mtime") != snap_mtime
                or summary.get("classification_snapshot_size") != snap_size
                or summary.get("classification") != diag
            )
            summary["classification"] = dict(diag)
            summary["classification_policy"] = POLICY_VERSION
            summary["classification_snapshot_mtime"] = snap_mtime
            summary["classification_snapshot_size"] = snap_size
            # Preserve pre-v3 vs v3 view_flag semantics: only backfill carried/unlabelled if absent.
            if (not ({"mitigation_carried_batches", "mitigation_unlabelled_batches"} <= summary.keys())
                    and isinstance(info.get("mitigation_carried_batches"), int)
                    and isinstance(info.get("mitigation_unlabelled_batches"), int)):
                summary["mitigation_carried_batches"] = info["mitigation_carried_batches"]
                summary["mitigation_unlabelled_batches"] = info["mitigation_unlabelled_batches"]
                changed = True
            key = (POLICY_VERSION, snap_mtime, snap_size, snap_name)
            self._classification_cache[run_id] = (key, dict(diag))
            if changed:
                self._write({**meta, "summary": summary})
            return changed

    def snapshot_fingerprint(self, run_id: str) -> tuple[str, int, int] | None:
        """Return (filename, mtime_ns, size) for the authoritative snapshot file, if any."""
        target = self._snapshot_file(self.dir / run_id)
        if target is None:
            return None
        try:
            st = target.stat()
        except OSError:
            return None
        return (target.name, st.st_mtime_ns, st.st_size)

    def mark_classification_unavailable(
        self,
        run_id: str,
        *,
        expected_revision: str | None = None,
        expected_snapshot: tuple[str, int, int] | None = None,
    ) -> bool:
        """Cache a negative lookup only when the run/snapshot still match and no valid classification exists."""
        with self.lock:
            try:
                meta = self.get(run_id, include_classification=False)
            except RunError:
                return False
            if meta.get("status") != "ok":
                return False
            if expected_revision is not None and run_revision(meta) != expected_revision:
                return False
            fp = self.snapshot_fingerprint(run_id)
            if fp is None:
                return False
            if expected_snapshot is not None and fp != expected_snapshot:
                return False
            snap_name, snap_mtime, snap_size = fp
            key = (POLICY_VERSION, snap_mtime, snap_size, snap_name)
            cached = self._classification_cache.get(run_id)
            if cached is not None and cached[0] == key and cached[1] is not None:
                return False
            summary = meta.get("summary") or {}
            if (summary.get("classification_policy") == POLICY_VERSION
                    and summary.get("classification_snapshot_mtime") == snap_mtime
                    and summary.get("classification_snapshot_size") == snap_size
                    and isinstance(summary.get("classification"), dict)
                    and "reviewed" in summary["classification"]):
                self._classification_cache[run_id] = (key, dict(summary["classification"]))
                return False
            self._classification_cache[run_id] = (key, None)
            return True

    def _has_cached_unavailable(self, run_id: str) -> bool:
        target = self._snapshot_file(self.dir / run_id)
        if target is None:
            return False
        try:
            stat = target.stat()
        except OSError:
            return False
        key = (POLICY_VERSION, stat.st_mtime_ns, stat.st_size, target.name)
        cached = self._classification_cache.get(run_id)
        return cached is not None and cached[0] == key and cached[1] is None

    def _decorate_run(self, meta: dict, *, include_classification: bool = True, allow_compute: bool = True) -> dict:
        if include_classification and meta.get("status") == "ok":
            meta = self._backfill_label_counts(meta, allow_compute=allow_compute)
            diag = self._snapshot_classification(meta["id"], meta, allow_compute=allow_compute)
            if diag is not None:
                meta["classification"] = diag
            elif (
                not allow_compute
                and self._snapshot_file(self.dir / meta["id"]) is not None
                and not self._has_cached_unavailable(meta["id"])
            ):
                meta["classification_pending"] = True
        return decorate(meta)

    def _backfill_label_counts(self, meta: dict, *, allow_compute: bool = True) -> dict:
        summary = meta.get("summary") or {}
        if (meta.get("baseline_policy") == POLICY_VERSION
                or meta.get("accepted_revision")
                or meta.get("plan_upload")
                or "mitigation_classified_batches" in summary
                or "mitigation_calculated_batches" in summary
                or {"mitigation_carried_batches", "mitigation_unlabelled_batches"} <= summary.keys()):
            return meta
        if not allow_compute or self._has_cached_unavailable(meta["id"]):
            return meta
        snapshot = self.path(meta["id"]) / "history/snapshot.xlsx"
        if not snapshot.is_file():
            return meta
        import fastexcel
        import polars as pl

        try:
            statuses = pl.read_excel(snapshot, columns=["batch_index", "mitigation_status"], infer_schema_length=0)["mitigation_status"]
            labelled = int(statuses.is_not_null().sum())
        except (OSError, ValueError, KeyError, RuntimeError,
                pl.exceptions.PolarsError, fastexcel.FastExcelError):
            return meta
        updated = {
            **meta,
            "summary": {**summary, "mitigation_carried_batches": labelled,
                        "mitigation_unlabelled_batches": len(statuses) - labelled},
        }
        self._write(updated)
        return updated

    def get(self, run_id: str, *, include_classification: bool = True, allow_compute: bool = True) -> dict:
        with self.lock:
            try:
                return self._decorate_run(
                    json.loads((self.path(run_id) / "meta.json").read_text()),
                    include_classification=include_classification,
                    allow_compute=allow_compute,
                )
            except FileNotFoundError:
                raise RunError("Unknown run") from None

    def update(self, run_id: str, **fields: object) -> dict:
        with self.lock:
            meta = self.get(run_id, include_classification=False)
            meta.update(fields)
            self._write(meta)
            return self._decorate_run(
                meta,
                include_classification=meta.get("status") == "ok",
                allow_compute=False,
            )

    def list(self, *, include_classification: bool = True, allow_compute: bool = True) -> list[dict]:
        with self.lock:
            self.recover_publications()
            metas = []
            for p in sorted(self.dir.glob("RUN-*/meta.json"), reverse=True):
                try:
                    metas.append(self._decorate_run(
                        json.loads(p.read_text()),
                        include_classification=include_classification,
                        allow_compute=allow_compute,
                    ))
                except (OSError, ValueError):
                    continue
            return sorted(metas, key=lambda m: int(m["id"][4:]), reverse=True)

    # ---- lifecycle -----------------------------------------------------
    def create(self, label: str, *, archive_previous: bool = False, started_by: str = "local") -> dict:
        with self.lock:
            sequence = self.dir / ".last-run-id"
            last = int(sequence.read_text()) if sequence.exists() else 0
            n = 1 + max(last, max((int(m["id"][4:]) for m in self.list(include_classification=False)), default=0))
            sequence.write_text(str(n))
            run_id = f"RUN-{n:04d}"
            (self.dir / run_id / "input").mkdir(parents=True)
            meta = {
                "id": run_id,
                "label": label.strip()[:80] or "Untitled run",
                "status": "draft",
                "plan_state": "provisional",
                "step": None,
                "created": _now(),
                "started_by": started_by[:255] or "local",
                "report_date": None,
                "rows": None,
                "seconds": None,
                "error": None,
                "archived": None,
                "archive_previous": bool(archive_previous),
                "files": {},
            }
            self._write(meta)
            return meta

    def save_file(self, run_id: str, slot: str, filename: str, stream, length: int) -> dict:
        with self.lock:
            meta = self.get(run_id, include_classification=False)
            if meta["status"] != "draft":
                raise RunError("Files can only be added before the run starts")
            if slot not in SLOTS:
                raise RunError(f"Unknown file slot: {slot}")
            label, stem, allowed = SLOTS[slot]
            ext = Path(filename).suffix.lower()
            if ext not in allowed:
                raise RunError(
                    f"{label}: expected {' / '.join(allowed)}, got {ext or 'no extension'}",
                    guidance=make_guidance(
                        slot,
                        "wrong_extension",
                        f"Unsupported file type ({ext or 'no extension'})",
                        f"{label} accepts {' or '.join(allowed)} files.",
                        [f"Export or save {label} as {' or '.join(allowed)} and upload it again."],
                        short="Wrong file type",
                    ),
                )
            if not 0 < length <= MAX_UPLOAD:
                raise RunError(
                    f"{label}: file is empty or larger than {MAX_UPLOAD >> 20} MB",
                    guidance=make_guidance(
                        slot,
                        "invalid_size",
                        "File is empty" if not length else f"File exceeds {MAX_UPLOAD >> 20} MB",
                        f"{label} must be nonempty and at most {MAX_UPLOAD >> 20} MB.",
                        ["Check that the exported file contains data and upload it again."],
                        short="Empty file" if not length else "Too large",
                    ),
                )
            run = self.path(run_id)
            original = json.dumps(meta, sort_keys=True)
        op = getattr(self._request, "operation", None)
        with tempfile.TemporaryDirectory(dir=run) as staging:
            tmp = Path(staging) / f"{stem}{ext}"
            remaining = length
            with tmp.open("wb") as out:
                while remaining:
                    if op is not None and op.cancel_event.is_set():
                        raise RunError("Upload cancelled")
                    chunk = stream.read(min(1 << 20, remaining))
                    if not chunk:
                        raise RunError(
                            f"{label}: upload was cut short",
                            guidance=make_guidance(
                                slot,
                                "upload_cut_short",
                                "Upload was interrupted",
                                f"{label} did not finish uploading.",
                                ["Drop or choose the file again to retry the upload."],
                                short="Upload cut short",
                            ),
                        )
                    out.write(chunk)
                    remaining -= len(chunk)
            report_date = validate_upload(slot, Path(staging))
            with self.lock:
                meta = self.get(run_id, include_classification=False)
                if json.dumps(meta, sort_keys=True) != original or self.path(run_id) != run:
                    raise RunError("Run changed during upload; retry")
                folder = run / "input"
                automatic = slot == "secondary" and report_date and (
                    not meta.get("report_date") or meta.get("configuration_source") == "secondary"
                )
                if slot in {"config", "secondary"}:
                    config_date = report_date if slot == "config" or automatic else meta.get("report_date")
                    secondary_dir = Path(staging) if slot == "secondary" else folder
                    if config_date and (slot == "secondary" or "secondary" in meta["files"]):
                        if slot == "secondary":
                            validate_sales_month(secondary_dir, config_date)
                        else:
                            validate_sales_month(secondary_dir, config_date, slot="config")
                if slot == "config" and report_date:
                    write_configuration(tmp, report_date)
                if automatic and report_date:
                    write_configuration(Path(staging) / "config.xlsx", report_date)
                if op is not None:
                    op.enter_publication()
                for old in folder.glob(f"{stem}.*"):
                    old.unlink()
                tmp.replace(folder / f"{stem}{ext}")
                if automatic:
                    (Path(staging) / "config.xlsx").replace(folder / "config.xlsx")
                    for old in folder.glob("config.*"):
                        if old.name != "config.xlsx":
                            old.unlink()
                    meta["files"]["config"] = {
                        "name": "Detected from secondary sales", "size": (folder / "config.xlsx").stat().st_size,
                        "generated": True,
                    }
                meta["files"][slot] = {"name": filename[:255], "size": length}
                if report_date and (slot == "config" or automatic):
                    meta["report_date"] = report_date
                    meta["fsne_month"] = report_date[:7]
                    meta["configuration_source"] = "secondary" if automatic else "workbook"
                self._write(meta)
                return meta

    def configure(
        self, run_id: str, report_date: str = "", label: str | None = None, *, fsne_month: str | None = None,
    ) -> dict:
        """Save form settings as the config workbook consumed by the pipeline.

        Validate against uploaded sales before replacing any accepted settings.
        This shares the upload/start lock so a worker cannot read a partial file.
        """
        with self.lock:
            meta = self.get(run_id, include_classification=False)
            if meta["status"] != "draft":
                raise RunError("Settings can only be changed before the run starts")
            if fsne_month is not None:
                report_date = fsne_month_end(fsne_month)
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", report_date):
                    raise ValueError("Expected an ISO date")
                date.fromisoformat(report_date)
            except (ValueError, TypeError):
                raise RunError(
                    "Report date: choose a valid calendar date.",
                    guidance=make_guidance(
                        "config",
                        "invalid_date",
                        "Choose a valid FSNE month",
                        "Select a valid month and year in the run ticket.",
                        ["Click Choose month in the run ticket and select the target FSNE month."],
                        short="Invalid month",
                    ),
                ) from None
            folder = self.path(run_id) / "input"
            if "secondary" in meta["files"]:
                validate_sales_month(folder, report_date, slot="config")
            with tempfile.TemporaryDirectory(dir=self.path(run_id)) as staging:
                target = Path(staging) / "config.xlsx"
                size = write_configuration(target, report_date)
                target.replace(folder / "config.xlsx")
            # Remove a previous macro workbook only after its replacement exists.
            for old in folder.glob("config.*"):
                if old.name != "config.xlsx":
                    old.unlink()
            meta["files"]["config"] = {"name": "Entered in form", "size": size, "generated": True}
            meta["report_date"] = report_date
            meta["fsne_month"] = report_date[:7]
            meta["configuration_source"] = "form"
            if label is not None:
                meta["label"] = label.strip()[:80] or "Untitled run"
            self._write(meta)
            return meta

    def start(
        self, run_id: str, label: str | None = None, started_by: str | None = None, *, override_unsettled: bool = False,
    ) -> dict:
        with self.lock:
            meta = self.get(run_id, include_classification=False)
            if meta["status"] != "draft":
                raise RunError("This run has already started")
            missing = [SLOTS[s][0] for s in SLOTS if s not in OPTIONAL_SLOTS and s not in meta["files"]]
            if missing:
                raise RunError("Missing files: " + ", ".join(missing))
            if not meta.get("report_date") or "config" not in meta["files"]:
                raise RunError("Choose an FSNE month or upload secondary sales to detect it.")
            by_date = history_by_date(self.history_paths())
            prior_month = previous_month(meta["report_date"])
            has_previous = any(dt[:7] == prior_month for dt in by_date)
            if not has_previous and not override_unsettled:
                raise RunError(f"Previous month {prior_month} has no settled history. Settle it first, or explicitly start without carried statuses.")
            meta["history_override"] = not has_previous and override_unsettled
            # Freeze the chosen sources at acceptance, before a queued run can
            # race a settlement/reopen. Later changes flag this dependency.
            from src.saved_reports import copy_saved_report

            sources = self.path(run_id) / "history-source"
            with tempfile.TemporaryDirectory(prefix=".history-source-", dir=self.path(run_id)) as directory:
                staged = Path(directory) / "history-source"
                staged.mkdir()
                dependencies = []
                for dt, source in sorted(by_date.items()):
                    if dt[:7] >= meta["report_date"][:7]:
                        continue
                    copy_saved_report(source, staged / (dt + ".xlsx"))
                    dependencies.append({"report_date": dt, "source": str(source)})
                meta["history_dependencies"] = dependencies
                if label is not None:
                    meta["label"] = label.strip()[:80] or "Untitled run"
                if started_by is not None:
                    meta["started_by"] = started_by[:255] or "local"
                op = self.lifecycle.admit("pipeline", run_id=run_id)
                with self._admission:
                    if self._switching:
                        op.close()
                        raise RunError("Storage is changing; retry the request")
                    self._root_active += 1
                try:
                    request_op = getattr(self._request, "operation", None)
                    if request_op is not None:
                        request_op.enter_publication()
                    if sources.exists():
                        shutil.rmtree(sources)
                    staged.replace(sources)
                    meta.update(status="queued", step="Waiting for a free worker", run_date=date.today().isoformat())
                    self._write(meta)
                    self._job_operations[run_id] = op
                    self.jobs.put(run_id)
                    return meta
                except BaseException:
                    op.close()
                    with self._admission:
                        self._root_active -= 1
                        self._admission.notify_all()
                    raise

    def archive(self, run_id: str, archived: bool) -> dict:
        meta = self.get(run_id, include_classification=False)
        if meta["status"] in {"queued", "running"}:
            raise RunError("A running run cannot be archived")
        return self.update(run_id, archived=_now() if archived else None)

    def cancel(self, run_id: str) -> dict:
        with self.lock:
            meta = self.get(run_id, include_classification=False)
            if meta["status"] not in {"queued", "running"}:
                raise RunError("Only a queued or running run can be cancelled")
            if meta["status"] == "queued":
                return self.update(run_id, status="cancelled", step=None, error=None)
            meta = self.update(run_id, cancel_requested=True, step="Cancelling")
            op = self._job_operations.get(run_id)
            if op is not None:
                op.cancel_event.set()
            return meta

    def delete(self, run_id: str) -> None:
        with self.lock:
            meta = self.get(run_id, include_classification=False)
            if meta["status"] not in {"ok", "bad", "cancelled"}:
                raise RunError("Only completed, failed or cancelled runs can be deleted")
            if meta["plan_state"] == "settled":
                raise RunError("Reopen this settled month before deleting its run")
            try:
                # Later runs must keep their own history after this source is deleted.
                self._detach_history(run_id)
                remove_run_tree(self.path(run_id))
                self._classification_cache.pop(run_id, None)
            except OSError as exc:
                # rmtree may have removed meta.json before encountering a locked
                # file. Keep the run visible so the user can close it and retry.
                self._write(meta)
                raise RunError(
                    f"Could not delete {run_id}: {exc.strerror}. Close any files from this run in Excel and try again.",
                    guidance=make_guidance(
                        None,
                        "file_locked",
                        f"Could not delete {run_id}",
                        f"A file in {run_id} is open or locked ({exc.strerror}).",
                        ["Close any workbooks from this run in Excel and try deleting again."],
                        audience="user",
                    ),
                ) from exc

    def _detach_history(self, run_id: str) -> None:
        source = self.path(run_id).resolve()
        for other in self.list(include_classification=False):
            if other["id"] == run_id:
                continue
            for link in (self.path(other["id"]) / "history").glob("*.xlsx"):
                if link.is_symlink() and link.resolve().is_relative_to(source):
                    with tempfile.TemporaryDirectory(dir=link.parent) as staging:
                        copy = Path(staging) / link.name
                        shutil.copyfile(link, copy)
                        copy.replace(link)

    def freeze_history_links(self, sources: list[Path]) -> None:
        """Keep older runs readable when a shared export is replaced or removed."""
        targets = {p.resolve() for p in sources}
        for meta in self.list(include_classification=False):
            for folder in ("history", "history-source"):
                for link in (self.path(meta["id"]) / folder).glob("*.xlsx"):
                    if link.is_symlink() and link.resolve() in targets:
                        with tempfile.TemporaryDirectory(dir=link.parent) as staging:
                            copy = Path(staging) / link.name
                            shutil.copyfile(link, copy)
                            copy.replace(link)

    def action_plan_path(self, run_id: str) -> Path:
        """Export the final frozen facts and retain a server-owned tagged baseline."""
        from src.saved_reports import read_saved_report

        from . import plan_import, plan_notes

        with self.lock:
            meta = self.get(run_id)
            if meta["status"] != "ok":
                raise RunError("That run has no completed report")
            run = self.path(run_id)
            target = run / "output/action_plan.xlsx"
            parquet = run / "output/inferred_report.parquet"
            if not parquet.is_file():
                raise RunError("This run's source report is missing; calculate it again to export an action plan.")
            plans = plan_notes.read(run)
            noted = plan_notes.stamp(plans)
            signature = plan_import.signature(run, noted)
            run_date = meta.get("run_date")
            if not run_date:
                started = datetime.fromisoformat(meta.get("started") or meta["created"])
                run_date = started.astimezone().date().isoformat()
            if (target.exists() and meta.get("action_plan_format") == plan_import.FORMAT
                    and meta.get("action_plan_signature") == signature):
                if not meta.get("run_date"):
                    self.update(run_id, run_date=run_date)
                return target
            import polars as pl

            paths = sorted((run / "history").glob("saved-*.xlsx"))
            snapshot_xlsx = run / "history/snapshot.xlsx"
            snapshot_parquet = run / "history/snapshot.parquet"
            accepted = None
            defaults = None
            saved_lm = None
            diagnostic_facts = None
            export_frame = pl.read_parquet(parquet)
            if snapshot_parquet.is_file() or snapshot_xlsx.is_file():
                snap = read_saved_report(snapshot_xlsx)
                export_frame, diagnostic_facts = _authoritative_export_frame(export_frame, snap, meta["report_date"])
                saved_lm = snap
                if meta.get("plan_upload"):
                    accepted = snap
                elif meta.get("accepted_revision"):
                    # Sparse provisional in-app resolution marks only resolved rows
                    # as accepted; keep untouched rows unaccepted so draft notes
                    # can still overlay them and provenance stays honest.
                    if "planning_source" in snap.columns:
                        is_acc = (pl.col("planning_source").cast(pl.String) == "accepted").fill_null(False)
                        accepted = snap.filter(is_acc)
                        if meta.get("baseline_policy") != POLICY_VERSION:
                            defaults = snap.filter(~is_acc)
                    else:
                        accepted = snap
                elif meta.get("baseline_policy") != POLICY_VERSION:
                    # Pre-v3 legacy unaccepted snapshot: keep saved entries as
                    # defaults while still allowing current draft notes to overlay.
                    defaults = snap
            else:
                expected_day = _require_iso_report_date(meta.get("report_date"), action="export a consistent action plan") if meta.get("report_date") else None
                _validate_frame_report_date(export_frame, "Source report", expected_day)
            identity = {**signature, "run_id": run_id, "export_id": uuid.uuid4().hex}
            exports = run / "exports"
            exports.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".export-", dir=exports, ignore_cleanup_errors=True) as directory:
                staged = Path(directory)
                override = bool(meta.get("history_override"))
                frame = write_action_plan(
                    export_frame, meta["report_date"], staged / "workbook.xlsx",
                    {} if override else history_by_date(paths),
                    entries=plan_notes.entries(run, plans), accepted=accepted, defaults=defaults,
                    saved_lm=saved_lm, clear_lm=override, exclude_fallback_lm=True,
                    diagnostic_facts=diagnostic_facts,
                )
                op = getattr(self._request, "operation", None)
                if op is not None and op.cancel_event.is_set():
                    # Do not validate, tag or retain a workbook from a cancelled export.
                    raise InterruptedError("operation cancelled before publication")
                frame.write_parquet(staged / "baseline.parquet")
                plan_publication.atomic_json(staged / "baseline.json", {
                    "identity": identity, "baseline_digest": plan_publication.digest(staged / "baseline.parquet"),
                })
                plan_import.tag_workbook(staged / "workbook.xlsx", identity)
                plan_publication.sync_tree(staged)
                if op is not None:
                    op.enter_publication()
                baseline = exports / identity["export_id"]
                plan_publication.replace_path(staged, baseline)
                plan_publication.sync_dir(exports)
                temporary = target.with_suffix(".tmp")
                shutil.copyfile(baseline / "workbook.xlsx", temporary)
                plan_publication.replace_path(temporary, target)
                self.update(run_id, run_date=run_date, action_plan_format=plan_import.FORMAT,
                            action_plan_notes=noted, action_plan_signature=signature,
                            action_plan_export_id=identity["export_id"])
            return target

    def plan_notes(self, run_id: str) -> dict:
        from . import plan_notes

        with self.lock:
            meta = self.get(run_id, include_classification=False)
            return {"plans": plan_notes.read(self.path(run_id)),
                    "editable": meta["status"] == "ok" and meta.get("plan_state") != "settled"}

    def save_plan_note(self, run_id: str, body: dict, user: str) -> dict:
        from . import plan_notes

        with self.lock:
            plans = plan_notes.save(self.path(run_id), self.get(run_id, include_classification=False), body, user)
        return {"plans": plans}

    def discard(self, run_id: str) -> None:
        """Delete a draft whose upload failed; started runs are history and stay."""
        with self.lock:
            meta = self.get(run_id, include_classification=False)
            if meta["status"] != "draft":
                raise RunError("Only an unstarted run can be discarded")
            try:
                remove_run_tree(self.path(run_id))
            except OSError as exc:
                self._write(meta)
                raise RunError(f"Could not discard {run_id}: {exc.strerror}") from exc

    def log(self, run_id: str) -> str:
        try:
            return (self.path(run_id) / "log.txt").read_text(errors="replace")
        except FileNotFoundError:
            return ""

    def latest_ok(self) -> str | None:
        for meta in self.list(include_classification=False):
            if meta["status"] == "ok" and not meta["archived"]:
                return meta["id"]
        return None

    # ---- worker --------------------------------------------------------
    def _worker(self) -> None:
        while True:
            run_id = self.jobs.get()
            if run_id is None:
                return
            began = time.monotonic()
            try:
                with self.lock:
                    try:
                        meta = self.get(run_id)
                    except RunError:
                        continue
                    if meta["status"] != "queued":
                        continue
                    op = self._job_operations.get(run_id)
                    if op is not None and op.cancel_event.is_set():
                        self.update(run_id, status="cancelled", step=None, error="Cancelled during shutdown")
                        continue
                    self.update(run_id, status="running", started=_now())
                rows = self._execute(run_id)
                with self.lock:
                    self._check_cancel(run_id)
                    self.update(run_id, status="ok", step=None, error=None, error_guidance=None, rows=rows, seconds=round(time.monotonic() - began))
            except Exception as exc:  # noqa: BLE001 - persist any pipeline failure and keep the worker alive
                with self.lock:
                    meta = self.get(run_id)
                    operation = self._job_operations.get(run_id)
                    if meta.get("cancel_requested") or (operation is not None and operation.cancel_event.is_set()):
                        self.update(run_id, status="cancelled", step=None, error="Cancelled during shutdown" if self.lifecycle.cancel_event.is_set() else None, error_guidance=None, seconds=round(time.monotonic() - began))
                        continue
                    if isinstance(exc, RunError):
                        msg = str(exc) or exc.__class__.__name__
                        guidance = exc.guidance
                    else:
                        msg, guidance = pipeline_failure(str(exc), meta.get("step"))
                    with (self.path(run_id) / "log.txt").open("a") as log:
                        traceback.print_exc(file=log)
                    self.update(run_id, status="bad", step=None, error=msg, error_guidance=guidance, seconds=round(time.monotonic() - began))
            finally:
                op = self._job_operations.pop(run_id, None)
                if op is not None:
                    op.close()
                    with self._admission:
                        self._root_active -= 1
                        self._admission.notify_all()

    def _check_cancel(self, run_id: str) -> None:
        op = self._job_operations.get(run_id)
        if self.get(run_id).get("cancel_requested") or (op is not None and op.cancel_event.is_set()):
            raise RunError("Run cancelled")

    def _step(self, run_id: str, n: int, total: int, text: str) -> None:
        self._check_cancel(run_id)
        self.update(run_id, step=f"Step {n} of {total}: {text}")
        with (self.path(run_id) / "log.txt").open("a") as log:
            log.write(f"\n=== Step {n} of {total}: {text} ===\n")

    def _sh(self, run_id: str, *cmd: str) -> None:
        run = self.path(run_id)
        with (run / "log.txt").open("ab") as log:
            log.write(("$ " + " ".join(cmd) + "\n").encode("utf-8"))
            log.flush()
            from desktop.contracts import ChildSpec

            with self.lock:
                self._check_cancel(run_id)
                env = {**os.environ, "PYTHONWARNINGS": "ignore::FutureWarning"}
                proc = self.child_owner.start(ChildSpec([sys.executable, *cmd], ROOT, env,
                                                        stdout="file", stderr="file",
                                                        stdout_file=log, stderr_file=log))
                self.process, self.process_run = proc, run_id
            deadline = time.monotonic() + 3600
            try:
                while True:
                    self._check_cancel(run_id)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Pipeline step timed out")
                    try:
                        result = proc.wait(min(0.2, remaining))
                        break
                    except TimeoutError:
                        continue
            finally:
                proc.close()
                with self.lock:
                    self.process = None
                    self.process_run = None
            self._check_cancel(run_id)
        if result.returncode:
            lines = [ln for ln in self.log(run_id).strip().splitlines() if ln.strip()]
            exceptions = [ln for ln in lines if re.match(r"^[\w.]+(?:Error|Exception):", ln)]
            detail = exceptions[-1] if exceptions else lines[-1] if lines else "see log"
            msg, guidance = pipeline_failure(detail, self.get(run_id).get("step"))
            raise RunError(msg, guidance=guidance)

    def _execute(self, run_id: str) -> int:
        run = self.path(run_id)
        data, out, hist = run / "input", run / "output", run / "history"
        out.mkdir(exist_ok=True)
        total = 5
        self._step(run_id, 1, total, "checking the inputs")
        self._sh(run_id, "-m", "src", "starting_date", "--data-dir", str(data), "--output", str(out / "starting_date.csv"))
        report_date = read_report_date(data)
        self.update(run_id, report_date=report_date)

        self._step(run_id, 2, total, "building the 30-column report")
        self._sh(run_id, "-m", "src", "report", "--data-dir", str(data), "--output", str(out / "inferred_report.parquet"))

        self._step(run_id, 3, total, "saving this report as a snapshot")
        label_counts: dict[str, int] = {}
        # Build snapshot and action plan workbook off-lock in a private staging
        # folder so GET /api/runs and Cancel stay responsive; only the brief
        # directory/file swap touches Store.lock.
        with self.lock:
            self._check_cancel(run_id)
            carry_labels = not self.get(run_id, include_classification=False).get("history_override", False)
            history_sources = sorted((run / "history-source").glob("*.xlsx"))
        with tempfile.TemporaryDirectory(prefix=".snapshot-", dir=run, ignore_cleanup_errors=True) as staging:
            stage = Path(staging)
            staged_hist = stage / "history"
            staged_plan = stage / "action_plan.xlsx"
            rows = snapshot(
                out / "inferred_report.parquet", report_date, staged_hist, staged_plan,
                history_sources, label_counts=label_counts, carry_labels=carry_labels,
            )
            with self.lock:
                self._check_cancel(run_id)
                plan_publication.replace_path(staged_plan, out / "action_plan.xlsx")
                if hist.exists():
                    plan_publication.replace_path(hist, stage / "history-old")
                plan_publication.replace_path(staged_hist, hist)
        self.update(run_id, action_plan_format=0, baseline_policy=POLICY_VERSION,
                    summary={**self.get(run_id, include_classification=False).get("summary", {}), **label_counts})

        self._step(run_id, 4, total, "building the stock-movement history")
        for query, name in (("movement_series", "movement_series"), ("movement_parents", "movement_parents")):
            self._sh(run_id, "-m", "src", query, "--history-dir", str(hist), "--output", str(out / f"{name}.parquet"))

        self._step(run_id, 5, total, "building the dashboard")
        self._sh(
            run_id, "ui/build.py", "--data-dir", str(data), "--history-dir", str(hist),
            "--output-dir", str(out), "--payload", str(run / "data.json"), "--finalize-snapshot",
        )
        self._classification_cache.pop(run_id, None)
        final_snap = hist / "snapshot.parquet"
        snap_meta = snapshot_summary_fields(final_snap) if final_snap.is_file() else {}
        self.update(run_id, summary={**self.get(run_id, include_classification=False).get("summary", {}),
                                     **run_summary(out, hist, report_date), **snap_meta})
        return rows

    def history_paths(self) -> list[Path]:
        """Existing shared workbooks count as settled; only settled runs add history."""
        paths = sorted(self.history_dir.glob("*.xlsx"))
        paths.extend(
            self.path(m["id"]) / "history" / "snapshot.xlsx"
            for m in reversed(self.list(include_classification=False)) if m["status"] == "ok" and m["plan_state"] == "settled"
        )
        return paths


def run_summary(out: Path, hist: Path, report_date: str) -> dict:
    import polars as pl

    from src.saved_reports import read_saved_report

    current = pl.read_parquet(out / "inferred_report.parquet")
    totals = current.select(pl.col("total_closing_stock_bdt").sum(), pl.col("exposure_bdt").sum()).row(0, named=True)
    previous = None
    for path in hist.glob("saved-*.xlsx"):
        dates = _read_report_dates(path)
        if dates and (previous is None or dates[-1] > previous[0]):
            previous = (dates[-1], read_saved_report(path))
    previous_totals = None
    if previous:
        previous_totals = previous[1].select(
            pl.col("total_closing_stock_bdt").cast(pl.Float64, strict=False).sum(),
            pl.col("exposure_bdt").cast(pl.Float64, strict=False).sum(),
        ).row(0, named=True)
    try:
        impact = json.loads((out / "run_rate_impact.json").read_text())
    except (OSError, ValueError, KeyError) as exc:
        raise RunError("The run summary could not be read. Check the run log for details.") from exc
    return {
        "report_date": report_date, "batches": current.height, **totals,
        "previous_report_date": previous[0] if previous else None,
        "stock_change_bdt": totals["total_closing_stock_bdt"] - previous_totals["total_closing_stock_bdt"] if previous_totals else None,
        "exposure_change_bdt": totals["exposure_bdt"] - previous_totals["exposure_bdt"] if previous_totals else None,
        "materials_missing_hierarchy": current.filter(pl.col("parent_material_code").is_null())["Material Code"].drop_nulls().n_unique(),
        "batches_missing_value": current.filter(pl.col("total_closing_stock_bdt").is_null()).height,
        "winsorized_months": impact["winsorized_months"],
    }


def link_history(link: Path, target: Path) -> None:
    """Expose a shared history file inside a run without duplicating it where possible.

    Symlinks need a privilege Windows users usually lack (WinError 1314), so
    Windows uses writable private copies. Elsewhere fall back to a hard link,
    then a copy when symlinks are unavailable.
    """
    # Windows symlinks usually need elevation. A private copy also avoids
    # inheriting a shared file's read-only attribute (copy2 preserves it).
    if os.name == "nt":
        shutil.copyfile(target, link)
        return
    try:
        link.symlink_to(target)
    except OSError:
        try:
            os.link(target, link)
        except OSError:
            shutil.copy2(target, link)


def fsne_month_end(month: str) -> str:
    """Resolve the sole month selection to a calendar month-end calculation date."""
    try:
        if not isinstance(month, str) or not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ValueError("Expected YYYY-MM")
        first = date.fromisoformat(month + "-01")
        return first.replace(day=calendar.monthrange(first.year, first.month)[1]).isoformat()
    except (ValueError, TypeError):
        raise RunError("FSNE month: choose a valid month and year.") from None


def write_configuration(target: Path, report_date: str) -> int:
    """Mark new configurations explicitly; legacy snapshots keep their old date rule."""
    from openpyxl import Workbook
    from openpyxl.worksheet.table import Table

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(["variable", "value"])
    sheet.append(["starting_date", report_date])
    sheet.append(["fsne_month", report_date[:7]])
    sheet.add_table(Table(displayName="config_table", ref="A1:B3"))
    workbook.save(target)
    workbook.close()
    return target.stat().st_size


def read_report_date(data_dir: Path) -> str:
    """ISO date from config.xlsx, via the same query the pipeline uses."""
    from src import starting_date

    frame = starting_date.build(data_dir)
    value = frame.item(0, "starting_date")
    if value is None:
        raise ValueError("config_table has no starting_date")
    return value.isoformat()[:10]


def remove_run_tree(folder: Path) -> None:
    """Retry read-only private files; never chmod a symlink/shared hard link."""
    def retry_readonly(operation, path, exc_info):
        error = exc_info[1]
        entry = Path(path)
        if not isinstance(error, PermissionError) or entry.is_symlink():
            raise error
        info = entry.stat()
        if info.st_nlink > 1 or info.st_mode & stat.S_IWUSR:
            raise error
        entry.chmod(info.st_mode | stat.S_IWUSR)
        operation(path)

    shutil.rmtree(folder, onerror=retry_readonly)


_EXPORT_PLANNING_AND_DIAG = frozenset({
    "batch_index", "report_date", "Expiry Date",
    "action_plan", "mitigation_status", "action_plan_remarks", "mitigation_status_category",
    "lm_action_plan", "lm_mitigation_status", "lm_source", "original_status",
    "planning_source", "planning_issue", "note_proposed_status", "note_proposed_plan",
    "classification_conflict", "classification_issue", "classification_unknown_status",
    "classification_incomplete_inputs", "exposure_bdt_missing", "exposure_kl_missing",
})
_EXPORT_LEGACY_PLAN_ALIASES = frozenset({"mitigation_status_category", "action_plan_remarks"})
_EXPORT_LM_COLS = frozenset({"lm_action_plan", "lm_mitigation_status", "lm_source"})
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_EXPORT_FACT_ALIASES: dict[str, tuple[str, ...]] = {
    "exposure_bdt": ("exposure_bdt", "exposure"),
    "exposure_kl": ("exposure_kl", "exp_vol"),
    "lnd_fc_bdt": ("lnd_fc_bdt", "lnd"),
    "lnd_fc_kl": ("lnd_fc_kl", "lnd_vol"),
    "total_closing_stock_kl": ("total_closing_stock_kl", "Closing Stock"),
    "total_closing_stock_bdt": ("total_closing_stock_bdt", "DB Landing value"),
    "avg_sec_m": ("avg_sec_m", "avg_sec"),
}
_EXPORT_ALIAS_TO_CANONICAL: dict[str, str] = {
    alias: canonical
    for canonical, aliases in _EXPORT_FACT_ALIASES.items()
    for alias in aliases[1:]
}
_EXPORT_DERIVED_MEASURES = frozenset({
    "rsl_days", "rsl_group", "doh",
    "total_pri_sales", "total_sec_sales",
    "consumable_kl", "consumable_bdt", "consumable_kl_2x_rate",
    "rotation_req_kl", "rotation_req_bdt",
    "exposure_kl_%", "exposure_bdt_%", "lnd_fc_kl_%", "lnd_fc_bdt_%",
})
_EXPORT_CORE_MEASURES = frozenset({
    *_EXPORT_FACT_ALIASES,
    *_EXPORT_ALIAS_TO_CANONICAL,
    *_EXPORT_DERIVED_MEASURES,
})
_EXPORT_IDENTITY_COLS = (
    "Town", "Brand Name", "parent_material_code", "Material Code", "material_desc",
    "Batch", "Batch code", "Distributor Code", "Distributor code",
)


def _norm_identity_values(series) -> list[str | None]:
    out: list[str | None] = []
    for val in series.to_list():
        if val is None:
            out.append(None)
        elif isinstance(val, (bool, int)):
            out.append(str(val))
        elif isinstance(val, float):
            if val.is_integer():
                out.append(str(int(val)))
            else:
                out.append(str(val))
        else:
            s = str(val)
            out.append(None if not s.strip() else s)
    return out


def _align_column_dtype(series, target_dtype, name: str):
    import polars as pl

    if series.dtype == target_dtype:
        return series.alias(name)
    if series.dtype == pl.Null:
        return series.cast(target_dtype).alias(name)
    if target_dtype.is_numeric():
        if series.dtype == pl.String:
            # Whitespace-only cells are absent (matching classification._absent),
            # while padded strings like " 350 " stay unparsed strings so Excel
            # matches Polars strict numeric interpretation across every surface.
            cleaned = series.to_frame("_v").select(
                pl.when(pl.col("_v").str.strip_chars() == "").then(None).otherwise(pl.col("_v")).alias("_v")
            )["_v"]
            try:
                return cleaned.cast(target_dtype, strict=True).alias(name)
            except pl.exceptions.PolarsError:
                if target_dtype.is_integer():
                    try:
                        return cleaned.cast(pl.Float64, strict=True).alias(name)
                    except pl.exceptions.PolarsError:
                        return cleaned.alias(name)
                return cleaned.alias(name)
        if target_dtype.is_float() and series.dtype.is_integer():
            return series.cast(pl.Float64).alias(name)
        if target_dtype.is_integer() and series.dtype.is_float():
            non_null = series.drop_nulls()
            if non_null.is_empty() or (non_null.is_finite() & (non_null == non_null.floor())).all():
                return series.cast(target_dtype).alias(name)
            return series.alias(name)
    return series.alias(name)


def _require_iso_report_date(value: object, *, action: str) -> date:
    """Require canonical YYYY-MM-DD run metadata date before month selection or naming."""
    if not isinstance(value, str) or not value.strip():
        raise RunError(f"Run metadata has no report date; cannot {action}.")
    if not _ISO_DATE.fullmatch(value):
        raise RunError(f"Run metadata has an invalid report date ({value}); expected YYYY-MM-DD to {action}.")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise RunError(f"Run metadata has an invalid report date ({value}); cannot {action}.") from exc


def _validate_frame_report_date(
    frame, label: str, expected_day: date | None, *, require_column: bool = False,
    action: str = "export a consistent action plan",
) -> date | None:
    """Require a frame's report_date column to parse to one date matching expected_day."""
    if "report_date" not in frame.columns:
        if require_column:
            raise RunError(f"{label} is missing report_date; cannot {action}.")
        return None
    import polars as pl

    from src.io import date as parse_date

    try:
        col = frame["report_date"]
        if col.dtype == pl.String:
            rd_frame = frame.select(pl.col("report_date").str.strip_chars().replace("", None))
        else:
            rd_frame = frame.select("report_date")
        parsed = rd_frame.select(parse_date("report_date"))["report_date"]
    except (ValueError, TypeError, OverflowError, pl.exceptions.PolarsError) as exc:
        raise RunError(f"{label} has an unreadable or invalid report_date") from exc
    unique = parsed.drop_nulls().unique().to_list()
    if parsed.null_count() or len(unique) != 1:
        raise RunError(f"{label} report date differs from this run; cannot {action}.")
    if expected_day is not None and unique[0] != expected_day:
        raise RunError(f"{label} report date differs from this run ({expected_day.isoformat()}); cannot {action}.")
    return unique[0]


def _authoritative_export_frame(report, snap, report_date: str):
    """Overlay authoritative frozen snapshot measures onto the export frame.

    Preserves the report's row order and Excel-serial date representation while
    ensuring sales, upload review, the in-app resolver and settlement all see
    the exact same frozen risk, stock and RSL facts. Includes snapshot policy
    columns absent from a thinner inferred report so authoritative risk/RSL
    evidence is never hidden. Returns ``(export_frame, aligned_snapshot)`` where
    ``aligned_snapshot`` keeps the unaltered authoritative snapshot schema and
    values in ``report``'s row order for classification diagnostics.
    """
    import polars as pl

    from src.io import date as parse_date

    from .plan_baseline import _keys

    rep_keys = _keys(report, "report")["batch_index"].to_list()
    snap_keys = _keys(snap, "snapshot")["batch_index"].to_list()
    if set(rep_keys) != set(snap_keys):
        raise RunError("Snapshot batch identities differ from the source report; cannot export a consistent action plan.")

    expected_day = _require_iso_report_date(report_date, action="export a consistent action plan") if report_date else None
    snap_day = _validate_frame_report_date(snap, "Snapshot", expected_day)
    rep_day = _validate_frame_report_date(report, "Source report", expected_day)
    if snap_day is not None and rep_day is not None and rep_day != snap_day:
        raise RunError("Snapshot report date differs from the source report; cannot export a consistent action plan.")

    aligned = report.select(pl.col("batch_index").cast(pl.String).alias("_join_key")).join(
        snap.with_columns(pl.col("batch_index").cast(pl.String).alias("_join_key")),
        on="_join_key", how="left", validate="1:1", maintain_order="left",
    ).drop("_join_key")

    if "Expiry Date" in report.columns and "Expiry Date" in aligned.columns:
        try:
            rep_exp = report.select(parse_date("Expiry Date"))["Expiry Date"]
            snap_exp_raw = aligned["Expiry Date"]
            if snap_exp_raw.dtype == pl.String:
                snap_exp_frame = aligned.select(pl.col("Expiry Date").str.strip_chars().replace("", None))
            else:
                snap_exp_frame = aligned.select("Expiry Date")
            snap_exp = snap_exp_frame.select(parse_date("Expiry Date"))["Expiry Date"]
        except (ValueError, TypeError, OverflowError, pl.exceptions.PolarsError) as exc:
            raise RunError("Snapshot has an unreadable or invalid Expiry Date") from exc
        if not rep_exp.eq_missing(snap_exp).all():
            raise RunError("Snapshot and source report disagree on Expiry Date; cannot export a consistent action plan.")

    for col in _EXPORT_IDENTITY_COLS:
        if col in report.columns and col in aligned.columns and _norm_identity_values(report[col]) != _norm_identity_values(aligned[col]):
            raise RunError(f"Snapshot and source report disagree on identity column {col}; cannot export a consistent action plan.")

    drop_redundant = [
        col for col in report.columns
        if col in _EXPORT_LEGACY_PLAN_ALIASES
        or col in _EXPORT_LM_COLS
        or (col in _EXPORT_ALIAS_TO_CANONICAL and _EXPORT_ALIAS_TO_CANONICAL[col] in report.columns)
    ]
    base = report.drop(drop_redundant) if drop_redundant else report

    updates = []
    for col in base.columns:
        if col in _EXPORT_PLANNING_AND_DIAG or col in _EXPORT_IDENTITY_COLS:
            continue
        canonical = _EXPORT_ALIAS_TO_CANONICAL.get(col, col)
        if canonical in _EXPORT_FACT_ALIASES:
            src = next((c for c in _EXPORT_FACT_ALIASES[canonical] if c in aligned.columns), None)
        else:
            src = col if col in aligned.columns else None
        if src is None:
            if col in _EXPORT_CORE_MEASURES:
                updates.append(pl.repeat(None, base.height, dtype=base.schema[col]).alias(col))
            continue
        updates.append(_align_column_dtype(aligned[src], base.schema[col], col))

    # Include authoritative snapshot policy/risk columns omitted from a thinner inferred report.
    for canonical, aliases in _EXPORT_FACT_ALIASES.items():
        if not any(alias in base.columns for alias in aliases):
            src = next((c for c in aliases if c in aligned.columns), None)
            if src is not None:
                updates.append(aligned[src].alias(canonical))
    if "rsl_days" not in base.columns and "rsl_days" in aligned.columns:
        updates.append(aligned["rsl_days"].alias("rsl_days"))

    return (base.with_columns(updates) if updates else base), aligned


def _read_report_dates(path: Path) -> list[str]:
    """Parse unique ISO report dates from a saved snapshot (ISO, locale or Excel serial)."""
    import fastexcel
    import polars as pl

    from src.io import date as parse_date
    from src.saved_reports import read_saved_report

    try:
        frame = read_saved_report(path, columns=["report_date"])
        if frame["report_date"].dtype == pl.String:
            frame = frame.with_columns(pl.col("report_date").str.strip_chars().replace("", None))
        parsed = frame.select(parse_date("report_date"))["report_date"]
    except InterruptedError:
        raise
    except (OSError, ValueError, TypeError, OverflowError, KeyError,
            pl.exceptions.PolarsError, fastexcel.FastExcelError) as exc:
        raise RunError(f"Saved history {path.name} has an unreadable or invalid report_date") from exc
    return [d.isoformat() for d in parsed.drop_nulls().unique().sort().to_list()]


def history_by_date(paths: list[Path]) -> dict[str, Path]:
    """One source per report date; later supplied versions win."""
    result: dict[str, Path] = {}
    for path in paths:
        unique = _read_report_dates(path)
        if len(unique) != 1:
            raise RunError(f"Saved history {path.name} must contain exactly one report date")
        date.fromisoformat(unique[0])
        result[unique[0]] = path
    return result


def previous_plan(report_date: str, by_date: dict[str, Path]):
    from src.saved_reports import read_saved_report

    candidates = [dt for dt in by_date if dt[:7] == previous_month(report_date)]
    return read_saved_report(by_date[max(candidates)]) if candidates else None


def write_snapshot_excel(frame, target: Path) -> None:
    """Write a snapshot or settled Excel workbook with canonical text batch_index.

    Prevents IEEE-754 double precision loss on 18-digit Int64 IDs and collapse
    of Float IDs in Excel while keeping native identities untouched in caller
    DataFrames, Parquet files and audits.
    """
    import polars as pl

    target = Path(target)
    excel_frame = (
        frame.with_columns(pl.col("batch_index").cast(pl.String))
        if "batch_index" in frame.columns and frame.schema["batch_index"] != pl.String
        else frame
    )
    column_formats = (
        {"batch_index": "@"}
        if "batch_index" in excel_frame.columns and excel_frame.height > 0
        else None
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.stem}.{uuid.uuid4().hex[:8]}.xlsx")
    try:
        excel_frame.write_excel(
            temporary,
            worksheet="Sheet1",
            float_precision=15,
            column_formats=column_formats,
        )
        plan_publication.replace_path(temporary, target)
    except BaseException:
        plan_publication.unlink_path(temporary, missing_ok=True)
        raise


def write_action_plan(
    frame, report_date: str, target: Path, by_date: dict[str, Path], entries=None,
    *, accepted=None, defaults=None, saved_lm=None, clear_lm: bool = False,
    exclude_fallback_lm: bool = False, diagnostic_facts=None,
    diagnostic_drop_columns: set[str] | frozenset[str] | None = None,
):
    """Use the same exact/fallback pair as snapshots; notes are draft prefills."""
    import polars as pl

    from .plan_baseline import build_baseline

    columns = ("action_plan", "mitigation_status")
    planning = [f"lm_{c}" for c in columns] + list(columns)
    frame = build_baseline(
        frame, previous_plan(report_date, by_date), accepted=accepted, notes=entries,
        defaults=defaults, saved_lm=saved_lm, clear_lm=clear_lm,
        exclude_fallback_lm=exclude_fallback_lm, diagnostic_facts=diagnostic_facts,
        diagnostic_drop_columns=diagnostic_drop_columns,
    )
    frame = frame.select(*[c for c in frame.columns if c not in planning], *planning)
    # Write canonical batch_index as protected text in Excel so 18-digit Int64
    # IDs never lose precision in IEEE-754 doubles and integral Float IDs never
    # collapse ("42.0" -> 42). Snapshots and audits retain native IDs.
    if frame.schema["batch_index"] != pl.String:
        frame = frame.with_columns(pl.col("batch_index").cast(pl.String))
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, ignore_cleanup_errors=True) as staging:
        temporary = Path(staging) / target.name
        frame.write_excel(temporary, worksheet="Sheet1", float_precision=15)
        # Excel protection is an editing aid. Uploads still discard every
        # report column and validate identities independently.
        from openpyxl import load_workbook
        from openpyxl.styles import Protection
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.datavalidation import DataValidation

        workbook = load_workbook(temporary)
        sheet = workbook.active
        assert sheet is not None
        id_index = frame.columns.index("batch_index") + 1
        for row in sheet.iter_rows(min_row=2, min_col=id_index, max_col=id_index):
            row[0].number_format = "@"
        for name in columns:
            index = frame.columns.index(name) + 1
            for row in sheet.iter_rows(min_row=2, min_col=index, max_col=index):
                row[0].protection = Protection(locked=False)
        status_column = get_column_letter(frame.columns.index("mitigation_status") + 1)
        dropdown = DataValidation(type="list", formula1='"' + ','.join(STATUSES) + '"', allow_blank=True)
        dropdown.errorTitle = "Choose a mitigation status"
        dropdown.error = "Choose a value from the dropdown."
        dropdown.showErrorMessage = True
        dropdown.errorStyle = "stop"
        sheet.add_data_validation(dropdown)
        dropdown.add(f"{status_column}2:{status_column}{sheet.max_row}")
        sheet.protection.sheet = True
        sheet.protection.autoFilter = False
        sheet.protection.selectLockedCells = False
        sheet.protection.selectUnlockedCells = False
        workbook.save(temporary)
        workbook.close()
        plan_publication.replace_path(temporary, target)
    return frame


def snapshot(
    report_parquet: Path, report_date: str, hist_dir: Path, xlsx_out: Path, history_paths: list[Path],
    *, label_counts: dict[str, int] | None = None, carry_labels: bool = True,
) -> int:
    """Freeze prior settled months and inherit only previous-calendar-month labels.

    Snapshot and export share exact identities and unambiguous fallback pairs.
    An explicit gap override leaves inherited labels empty.
    """
    import polars as pl

    from src.saved_reports import copy_saved_report

    from .plan_baseline import build_baseline

    frame = pl.read_parquet(report_parquet)
    if frame.is_empty():
        raise RunError("The uploaded files produced no stock rows")
    by_date = {dt: path for dt, path in history_by_date(history_paths).items() if dt[:7] < report_date[:7]}
    write_action_plan(frame, report_date, xlsx_out, by_date if carry_labels else {})
    epoch = pl.lit(date(1899, 12, 30))
    saved = frame.with_columns(
        (epoch + pl.duration(days=pl.col(c))).cast(pl.Date).alias(c) for c in ("report_date", "Expiry Date")
    )
    saved = build_baseline(saved, previous_plan(report_date, by_date) if carry_labels else None)
    if label_counts is not None:
        classified = int(saved["mitigation_status"].is_not_null().sum())
        lm_matched = int(saved["lm_mitigation_status"].is_not_null().sum())
        label_counts.update(
            mitigation_calculated_batches=classified,
            mitigation_unclassified_batches=saved.height - classified,
            mitigation_carried_batches=lm_matched,
            mitigation_unlabelled_batches=saved.height - classified,
        )
    hist_dir.mkdir(parents=True, exist_ok=True)
    for old in hist_dir.iterdir():
        old.unlink()
    for i, (_, path) in enumerate(sorted(by_date.items())):
        copy_saved_report(path, hist_dir / f"saved-{i:04d}.xlsx")
    write_snapshot_excel(saved, hist_dir / "snapshot.xlsx")
    saved.write_parquet(hist_dir / "snapshot.parquet")
    return frame.height


def snapshot_classification_summary(path: Path) -> dict:
    """Live classification diagnostics derived from an authoritative snapshot file."""
    import polars as pl

    from src.classification import annotate, coverage, report_category
    from src.saved_reports import read_saved_report

    frame = pl.read_parquet(path) if path.suffix == ".parquet" else read_saved_report(path)
    ann = annotate(frame).with_columns(report_category(frame))
    cov = coverage(frame)
    bdt = cov["units"]["bdt"]
    kl = cov["units"]["kl"]
    conflict_mask = ann["classification_conflict"]
    unclass_mask = ann["category"] == "Unclassified"
    conflict_bdt_known = int((conflict_mask & ~ann["exposure_bdt_missing"]).sum())
    conflict_kl_known = int((conflict_mask & ~ann["exposure_kl_missing"]).sum())
    unclass_bdt_known = int((unclass_mask & ~ann["exposure_bdt_missing"]).sum())
    unclass_kl_known = int((unclass_mask & ~ann["exposure_kl_missing"]).sum())
    reviewed = (
        int((frame["planning_source"].cast(pl.String) == "accepted").fill_null(False).sum())
        if "planning_source" in frame.columns
        else None
    )
    return {
        "rows": int(cov["rows"]),
        "conflicts": int(cov["conflict_rows"]),
        "unclassified": int(cov["unclassified_rows"]),
        "unknown_status": int(cov["unknown_status_rows"]),
        "classified": int(cov["rows"] - cov["unclassified_rows"]),
        "reviewed": reviewed,
        "incomplete_inputs": int(cov["incomplete_input_rows"]),
        "conflict_bdt": float(bdt["conflict_known_total"]) if conflict_bdt_known else None,
        "conflict_kl": float(kl["conflict_known_total"]) if conflict_kl_known else None,
        "unclassified_bdt": float(bdt["unclassified_known_total"]) if unclass_bdt_known else None,
        "unclassified_kl": float(kl["unclassified_known_total"]) if unclass_kl_known else None,
        "conflict_bdt_known_rows": conflict_bdt_known,
        "conflict_kl_known_rows": conflict_kl_known,
        "unclassified_bdt_known_rows": unclass_bdt_known,
        "unclassified_kl_known_rows": unclass_kl_known,
        "unclassified_bdt_missing_rows": int(bdt["unclassified_missing_rows"]),
        "unclassified_kl_missing_rows": int(kl["unclassified_missing_rows"]),
        "bdt_missing": int(bdt["missing_rows"]),
        "kl_missing": int(kl["missing_rows"]),
    }


def snapshot_summary_fields(path: Path, *, calculated_baseline: bool = True, reviewed: bool = False) -> dict:
    """Persist policy-stamped classification diagnostics beside snapshot mtime/size."""
    stat = path.stat()
    diag = snapshot_classification_summary(path)
    if reviewed:
        counts = {
            "mitigation_classified_batches": diag["classified"],
            "mitigation_unclassified_batches": diag["unclassified"],
            "mitigation_reviewed_batches": diag["reviewed"],
        }
    elif calculated_baseline:
        counts = {
            "mitigation_calculated_batches": diag["classified"],
            "mitigation_unclassified_batches": diag["unclassified"],
            "mitigation_unlabelled_batches": diag["unclassified"],
            "mitigation_reviewed_batches": diag["reviewed"],
        }
    else:
        counts = {
            "mitigation_carried_batches": diag["classified"],
            "mitigation_unlabelled_batches": diag["unclassified"],
            "mitigation_reviewed_batches": diag["reviewed"],
        }
    return {
        **counts,
        "classification": diag,
        "classification_policy": POLICY_VERSION,
        "classification_snapshot_mtime": stat.st_mtime_ns,
        "classification_snapshot_size": stat.st_size,
    }

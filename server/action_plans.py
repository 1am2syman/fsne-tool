"""Returned plans and settlement, always anchored to a run's frozen report.

Checks are staged without changing the accepted run. Acceptance builds a private
replacement before publishing it. The run snapshot is authoritative; shared
history is an export, and git failures are recorded separately from settlement.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import uuid
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import polars as pl
from openpyxl.utils.datetime import from_excel

from src.classification import (
    annotate,
    canonical_status,
    coverage,
    good_eligible,
    suggest_status,
)
from src.saved_reports import read_saved_report

from . import plan_import, plan_publication
from .errors import RunError
from .meta import (
    ENTRIES,
    LABELS,
    STATUSES,
    TRANSIENT_META,
    decorate,
    now,
    previous_month,
)
from .plan_baseline import _keys, build_baseline
from .plan_publication import digest

if TYPE_CHECKING:
    from .runs import Store

__all__ = ["ENTRIES", "LABELS", "STATUSES", "ActionPlanCycle", "check_plan", "commit_history", "decorate", "digest", "now", "previous_month", "report_frame"]


def report_frame(path: Path) -> pl.DataFrame:
    frame = pl.read_parquet(path)
    return frame.with_columns(
        (pl.lit(date(1899, 12, 30)) + pl.duration(days=pl.col(c))).cast(pl.Date).alias(c)
        for c in ("report_date", "Expiry Date")
    )


def check_plan(path: Path, report: Path, report_date: str) -> tuple[pl.DataFrame, dict]:
    try:
        frame = pl.read_excel(path, infer_schema_length=0)
    except Exception as exc:
        raise RunError("Could not read the action plan. Choose an Excel workbook (.xlsx).") from exc
    required = ("batch_index", *ENTRIES, "report_date")
    missing_columns = [c for c in required if c not in frame.columns]
    if missing_columns:
        raise RunError("Missing columns: " + ", ".join(missing_columns))
    frame = frame.with_columns(pl.col("batch_index").cast(pl.String))
    keys = frame["batch_index"]
    if keys.null_count() or (keys.str.strip_chars() == "").any():
        raise RunError("batch_index must not be blank")
    duplicates = keys.filter(keys.is_duplicated()).unique().sort().to_list()
    if duplicates:
        raise RunError("Duplicate batch_index: " + ", ".join(duplicates))
    expected = set(pl.read_parquet(report, columns=["batch_index"])["batch_index"])
    actual = set(keys)
    missing, extra = sorted(expected - actual), sorted(actual - expected)
    if missing or extra:
        raise RunError("Batch mismatch. Missing batches: " + (", ".join(missing) or "none")
                       + ". Extra batches: " + (", ".join(extra) or "none"))
    dates = frame["report_date"].to_list()
    def normalize(value) -> str:
        if value is None:
            return "blank"
        text = str(value)
        try:
            return from_excel(float(text)).date().isoformat()
        except (ValueError, TypeError, OverflowError, AttributeError):
            return text[:10]
    wrong = sorted({normalize(value) for value in dates} - {report_date})
    if wrong:
        raise RunError(f"Report date differs from this run ({report_date}): " + ", ".join(wrong))
    # Use the same trimmed status for validation and the accepted snapshot.
    labels = {value: canonical_status(value) for value in frame["mitigation_status"].drop_nulls().unique()}
    frame = frame.with_columns(pl.col("mitigation_status").replace_strict(labels, default=None, return_dtype=pl.String))
    entries = frame.select("batch_index", *[
        pl.when(pl.col(c).cast(pl.String).str.strip_chars() == "").then(None)
        .otherwise(pl.col(c).cast(pl.String)).alias(c) for c in ENTRIES
    ])
    statuses = entries["mitigation_status"]
    unknown = statuses.filter(statuses.is_not_null() & ~statuses.is_in(STATUSES))
    counts = {"batches_matched": len(expected), "blank_remarks": entries["action_plan"].null_count(),
              "blank_statuses": statuses.null_count(), "unrecognised_statuses": len(unknown),
              "unrecognised_values": sorted(unknown.unique().to_list())}
    return entries, counts


def _in_git_repo(directory: Path) -> bool:
    resolved = directory.resolve()
    return any((parent / ".git").exists() for parent in (resolved, *resolved.parents))


def commit_history(history_dir: Path, paths: list[Path], message: str, *, owner, cancel_event) -> dict:
    """Commit exported history using cancellable, noninteractive owned children."""
    from desktop.contracts import ChildSpec
    from desktop.processes import noninteractive_git_env

    if not _in_git_repo(history_dir):
        return {"ok": True, "skipped": True}
    try:
        git = shutil.which("git")
        if git is None:
            raise OSError("Git was not found")
        def run(*args):
            result = owner.run(ChildSpec([git, *args], history_dir.resolve(), noninteractive_git_env(os.environ),
                                         stdout="capture", stderr="capture"), timeout=30, cancel_event=cancel_event)
            if result.returncode:
                raise RuntimeError((result.stderr or result.stdout or b"Git failed").decode(errors="replace").strip())
            return (result.stdout or b"").decode(errors="replace").strip()
        root = run("-C", str(history_dir), "rev-parse", "--show-toplevel")
        relative = [str(p.relative_to(Path(root).resolve())) for p in paths]
        run("-C", root, "add", "--", *relative)
        run("-C", root, "commit", "--only", "-m", message, "--", *relative)
        return {"ok": True, "sha": run("-C", root, "rev-parse", "HEAD")}
    except (OSError, ValueError, RuntimeError, TimeoutError, InterruptedError) as exc:
        return {"ok": False, "error": str(exc)[-2000:]}


class ActionPlanCycle:
    def __init__(self, store: Store):
        self.store = store

    def completed(self, run_id: str, *, settled: bool = False) -> dict:
        meta = self.store.get(run_id)
        if meta["status"] != "ok":
            raise RunError("That run has no completed report")
        if (meta["plan_state"] == "settled") != settled:
            raise RunError("Reopen this month before changing its plan" if not settled else "This run is not settled")
        if meta.get("out_of_date") and not settled:
            raise RunError("This run is out of date. Calculate a new run before uploading or settling.")
        return meta

    def _signature(self, run: Path) -> dict:
        from . import plan_notes

        return plan_import.signature(run, plan_notes.stamp(plan_notes.read(run)))

    def _accepted(self, run: Path) -> pl.DataFrame:
        # Preserve frozen snapshot amounts, including historical calculations.
        saved = read_saved_report(run / "history/snapshot.xlsx")
        return build_baseline(saved, accepted=saved)

    def _persisted_meta(self, meta: dict) -> dict:
        return {k: v for k, v in meta.items() if k not in TRANSIENT_META}

    def _publish_revision(
        self,
        run_id: str,
        saved: pl.DataFrame,
        expected_signature: dict,
        original_meta: str,
        *,
        revision: str,
        source: str,
        user: str,
        audit_extra: dict,
        meta_updates: dict,
        copy_pending_to_accepted: bool = False,
        remove_pending: bool = False,
        recheck=None,
        stale_error: str = "The plan check has expired. Check the file again",
    ) -> dict:
        """Stage, rebuild and atomically publish one snapshot revision."""
        from .runs import snapshot_summary_fields

        run = self.store.path(run_id)
        stage = Path(tempfile.mkdtemp(prefix=".plan-stage-", dir=run))
        try:
            with self.store.lock:
                current = self.completed(run_id)
                persisted = self._persisted_meta(current)
                valid = (
                    self.store.path(run_id) == run
                    and json.dumps(persisted, sort_keys=True) == original_meta
                    and self._signature(run) == expected_signature
                    and (recheck is None or recheck())
                )
                if not valid:
                    raise RunError(stale_error)
                shutil.copytree(run / "history", stage / "history")
                shutil.copytree(run / "output", stage / "output")
                shutil.copyfile(run / "data.json", stage / "data.json")
                if copy_pending_to_accepted:
                    shutil.copyfile(run / "pending-plan.xlsx", stage / "accepted-plan.xlsx")
        except BaseException:
            shutil.rmtree(stage)
            raise
        op = getattr(self.store._request, "operation", None)
        try:
            self.rebuild(run_id, saved, stage, op)
            with self.store.lock:
                current = self.completed(run_id)
                persisted = self._persisted_meta(current)
                valid = (
                    self.store.path(run_id) == run
                    and json.dumps(persisted, sort_keys=True) == original_meta
                    and self._signature(run) == expected_signature
                    and (recheck is None or recheck())
                )
                if not valid:
                    raise RunError(stale_error)
                time = now()
                audit = {
                    "revision": revision,
                    "previous_revision": expected_signature["snapshot_revision"],
                    "source": source,
                    "user": user[:255],
                    "time": time,
                    **audit_extra,
                }
                # JSON boundary supports dates in original snapshot provenance.
                audit = {key: plan_import.audit_value(value) for key, value in audit.items()}
                plan_publication.atomic_json(stage / "plan-audit.json", audit)
                history = stage / "decision-history" / (revision + ".json")
                history.parent.mkdir()
                shutil.copyfile(stage / "plan-audit.json", history)
                summary = {**(persisted.get("summary") or {}), **snapshot_summary_fields(stage / "history/snapshot.parquet")}
                persisted.update(
                    accepted_revision=revision,
                    action_plan_format=0,
                    action_plan_signature=None,
                    action_plan_export_id=None,
                    summary=summary,
                    **{k: v(time) if callable(v) else v for k, v in meta_updates.items()},
                )
                plan_publication.atomic_json(stage / "meta.json", self._persisted_meta(persisted))
                # A stale export is always removed in the same journal.
                (stage / "output/action_plan.xlsx").unlink(missing_ok=True)
                outputs = sorted({str(path.relative_to(root))
                                  for root in (run, stage) for path in (root / "output").rglob("*")
                                  if path.is_file()})
                names = ["history/snapshot.xlsx", "history/snapshot.parquet", *outputs,
                         "data.json", "plan-audit.json",
                         "decision-history/" + revision + ".json",
                         "meta.json"]
                if copy_pending_to_accepted:
                    names.append("accepted-plan.xlsx")
                if remove_pending:
                    names.extend(["pending-plan.xlsx", "pending-plan.json"])
                plan_publication.publish(run, stage, names,
                    previous_revision=expected_signature["snapshot_revision"], operation=op)
                self.store._classification_cache.pop(run_id, None)
                return self.store.get(run_id)
        finally:
            if stage.exists() and not (run / plan_publication.JOURNAL).exists():
                shutil.rmtree(stage)

    def check(self, run_id: str, filename: str, stream, length: int) -> dict:
        from .runs import MAX_UPLOAD

        with self.store.lock:
            meta = self.completed(run_id)
            if Path(filename).suffix.lower() != ".xlsx" or not 0 < length <= MAX_UPLOAD:
                raise RunError("Choose a nonempty .xlsx action plan, up to 1 GB")
            run = self.store.path(run_id)
            accepted = self._accepted(run)
            signature = self._signature(run)
            original = json.dumps(self._persisted_meta(meta), sort_keys=True)
        op = getattr(self.store._request, "operation", None)
        with tempfile.TemporaryDirectory(dir=run) as directory:
            path = Path(directory) / "plan.xlsx"
            remaining = length
            with path.open("wb") as handle:
                while remaining:
                    if op is not None and op.cancel_event.is_set():
                        raise RunError("Action plan upload cancelled")
                    chunk = stream.read(min(1 << 20, remaining))
                    if not chunk:
                        raise RunError("Action plan upload was cut short")
                    handle.write(chunk)
                    remaining -= len(chunk)
            entries, identity, protected, exported = plan_import.read_return(path, run, run_id, signature)
            counts = plan_import.review_proposal(accepted, entries, exported, protected)
            token = uuid.uuid4().hex
            pending = {"token": token, "filename": Path(filename).name[:255], "counts": counts,
                       "signature": signature, "identity": identity, "entries": entries.to_dicts(),
                       "workbook_digest": digest(path)}
            with self.store.lock:
                current = self.completed(run_id)
                if (self.store.path(run_id) != run or json.dumps(self._persisted_meta(current), sort_keys=True) != original
                        or self._signature(run) != signature):
                    raise RunError("Run changed during upload; check the file again")
                if op is not None:
                    op.enter_publication()
                path.replace(run / "pending-plan.xlsx")
                plan_publication.atomic_json(run / "pending-plan.json", pending)
            return {"token": token, **counts}

    def accept(self, run_id: str, token: str, user: str, *, decisions: dict | None = None) -> dict:
        """Accept routine plans and explicitly resolved classifications as one revision."""
        with self.store.lock:
            meta = self.completed(run_id)
            run = self.store.path(run_id)
            try:
                pending = json.loads((run / "pending-plan.json").read_text())
            except (OSError, ValueError) as exc:
                raise RunError("Check the returned file before accepting it") from exc
            if (token != pending["token"] or pending["signature"] != self._signature(run)
                    or pending["workbook_digest"] != digest(run / "pending-plan.xlsx")):
                raise RunError("The plan check has expired. Check the file again")
            original = json.dumps(self._persisted_meta(meta), sort_keys=True)
            saved, audit_rows = plan_import.resolve_decisions(
                self._accepted(run), pending["entries"], pending["counts"]["review"], decisions,
            )

        def recheck() -> bool:
            try:
                return (
                    json.loads((run / "pending-plan.json").read_text()) == pending
                    and digest(run / "pending-plan.xlsx") == pending["workbook_digest"]
                )
            except (OSError, ValueError):
                return False

        return self._publish_revision(
            run_id,
            saved,
            pending["signature"],
            original,
            revision=token,
            source="workbook",
            user=user,
            audit_extra={
                "export_id": pending["identity"]["export_id"],
                "identity": pending["identity"],
                "decisions": audit_rows,
                "protected_changes": pending["counts"]["protected_changes_list"],
            },
            meta_updates={
                "plan_state": "plan_uploaded",
                "plan_upload": lambda t: {
                    "time": t,
                    "revision": token,
                    "uploader": user[:255],
                    "filename": pending["filename"],
                    "checks": pending["counts"],
                    "workbook_role": "returned proposal; decisions in plan-audit.json",
                },
            },
            copy_pending_to_accepted=True,
            remove_pending=True,
            recheck=recheck,
            stale_error="The plan check has expired. Check the file again",
        )

    def conflicts_check(self, run_id: str) -> dict:
        """List current Good-stock conflicts with frozen risk facts and Rule A suggestions."""
        with self.store.lock:
            meta = self.completed(run_id)
            run = self.store.path(run_id)
            saved = read_saved_report(run / "history/snapshot.xlsx")
            _keys(saved, "snapshot")
            signature = self._signature(run)
            diagnostics = coverage(saved)
            annotated = annotate(saved).with_columns(good_eligible(saved), suggest_status(saved))
            conflicts = annotated.filter(pl.col("classification_conflict"))
            cols = set(saved.columns)
            has_status_col = "mitigation_status" in cols
            has_plan_col = "action_plan" in cols
            rows = []
            for row in conflicts.to_dicts():
                cur_status = row.get("mitigation_status") if has_status_col else row.get("mitigation_status_category")
                cur_plan = row.get("action_plan") if has_plan_col else row.get("action_plan_remarks")
                rows.append({
                    "batch_index": str(row["batch_index"]),
                    "town": plan_import.text(row.get("Town")),
                    "brand": plan_import.text(row.get("Brand Name")),
                    "material_desc": plan_import.text(row.get("material_desc")),
                    "rsl_days": plan_import.cell(row.get("rsl_days"), "rsl_days"),
                    "rsl_group": plan_import.text(row.get("rsl_group")),
                    "exposure_bdt": plan_import.risk_cell(row, cols, "exposure_bdt"),
                    "exposure_kl": plan_import.risk_cell(row, cols, "exposure_kl"),
                    "lnd_fc_bdt": plan_import.risk_cell(row, cols, "lnd_fc_bdt"),
                    "lnd_fc_kl": plan_import.risk_cell(row, cols, "lnd_fc_kl"),
                    "lm_mitigation_status": canonical_status(row.get("lm_mitigation_status")),
                    "lm_action_plan": plan_import.text(row.get("lm_action_plan")),
                    "current_status": canonical_status(cur_status),
                    "action_plan": plan_import.text(cur_plan),
                    "issue": row.get("classification_issue"),
                    "suggested_status": row.get("suggested_status"),
                    "good_valid": bool(row.get("good_valid")),
                })
            return {
                "run_id": run_id,
                "month": meta["report_date"][:7],
                "revision": signature["snapshot_revision"],
                "snapshot": digest(run / "history/snapshot.xlsx"),
                "plan_state": meta["plan_state"],
                "batches": saved.height,
                "conflicts": conflicts.height,
                "coverage": diagnostics,
                "rows": rows,
            }

    def resolve_conflicts(self, run_id: str, revision: str, decisions: dict | None, user: str) -> dict:
        """Resolve current snapshot conflicts in-app without changing plan_state or accepted-plan.xlsx."""
        with self.store.lock:
            meta = self.completed(run_id)
            run = self.store.path(run_id)
            signature = self._signature(run)
            if not revision or revision != signature["snapshot_revision"]:
                raise RunError("This run changed while you were reviewing. Refresh conflicts and try again.")
            original = json.dumps(self._persisted_meta(meta), sort_keys=True)
            raw_saved = read_saved_report(run / "history/snapshot.xlsx")
            saved, audit_rows = plan_import.resolve_conflict_decisions(raw_saved, decisions)
            new_revision = uuid.uuid4().hex
        return self._publish_revision(
            run_id,
            saved,
            signature,
            original,
            revision=new_revision,
            source="in_app",
            user=user,
            audit_extra={"decisions": audit_rows},
            meta_updates={
                "last_conflict_resolution": lambda t: {
                    "time": t,
                    "revision": new_revision,
                    "user": user[:255],
                    "resolved": len(audit_rows),
                },
            },
            copy_pending_to_accepted=False,
            remove_pending=False,
            stale_error="This run changed while you were reviewing. Refresh conflicts and try again.",
        )

    def rebuild(self, run_id: str, saved: pl.DataFrame, stage: Path, op) -> None:
        """Build a private replacement; the caller revalidates before publication."""
        from desktop.contracts import ChildSpec

        from .runs import ROOT

        run = self.store.path(run_id)
        hist, out = stage / "history", stage / "output"
        saved.write_excel(hist / "snapshot.xlsx", worksheet="Sheet1", float_precision=15)
        saved.write_parquet(hist / "snapshot.parquet")
        commands = [["-m", "src", name, "--history-dir", str(hist), "--output", str(out / f"{name}.parquet")]
                    for name in ("movement_series", "movement_parents")]
        commands.append(["ui/build.py", "--data-dir", str(run / "input"), "--history-dir", str(hist),
                         "--output-dir", str(out), "--payload", str(stage / "data.json"), "--frozen"])
        for command in commands:
            result = self.store.child_owner.run(
                ChildSpec([sys.executable, *command], ROOT, dict(os.environ), stdout="capture", stderr="capture"),
                timeout=3600, cancel_event=op.cancel_event if op is not None else None,
            )
            with (run / "log.txt").open("a") as log:
                log.write("\nAction plan rebuild: " + " ".join(command) + "\n"
                          + (result.stdout or b"").decode(errors="replace") + (result.stderr or b"").decode(errors="replace"))
            if result.returncode:
                raise RunError("Could not rebuild the action plan view. The accepted run is unchanged; see its log.")

    def settlement_check(self, run_id: str) -> dict:
        with self.store.lock:
            meta = self.completed(run_id)
            run = self.store.path(run_id)
            saved = self._accepted(run)
            diagnostics = coverage(saved)
            conflicts = annotate(saved).filter(pl.col("classification_conflict"))
            return {"month": meta["report_date"][:7], "batches": saved.height,
                    "without_status": diagnostics["unclassified_rows"],
                    "without_plan": not bool(meta.get("plan_upload")),
                    "snapshot": digest(run / "history/snapshot.xlsx"),
                    "conflicts": conflicts.height,
                    "conflict_rows": conflicts.select("batch_index", "mitigation_status", "classification_issue").to_dicts(),
                    "coverage": diagnostics}

    def settle(self, run_id: str, body: dict, user: str) -> dict:
        with self.store.lock:
            check = self.settlement_check(run_id)
            if check["conflicts"]:
                raise RunError("Resolve every Good stock classification conflict before settling")
            if body.get("confirm") is not True or body.get("snapshot") != check["snapshot"]:
                raise RunError("Review and confirm the month, batch count and blank statuses before settling")
            if check["without_plan"] and body.get("confirm_without_plan") is not True:
                raise RunError("No plan uploaded. Explicitly confirm settling with carried-over statuses")
            meta = self.store.get(run_id)
            history = self.store.history_dir
            history.mkdir(parents=True, exist_ok=True)
            target = history / (meta["report_date"].replace("-", "_") + ".xlsx")
            # Existing filenames may describe an export day, so inspect report dates.
            from .runs import history_by_date

            replaced = [p for p in history.glob("*.xlsx")
                        if next(iter(history_by_date([p])))[:7] == check["month"] and p != target]
            # Prepare both formats before replacing either published file.
            parquet = target.with_suffix(".parquet")
            with tempfile.TemporaryDirectory(dir=history) as directory:
                stage = Path(directory)
                snapshot = self.store.path(run_id) / "history/snapshot.xlsx"
                shutil.copyfile(snapshot, stage / target.name)
                read_saved_report(snapshot).write_parquet(stage / parquet.name)
                originals = [p for p in (target, parquet) if p.exists()]
                for original in originals:
                    shutil.copyfile(original, stage / (original.name + ".backup"))
                op = getattr(self.store._request, "operation", None)
                if op is not None:
                    op.enter_publication()
                self.store.freeze_history_links([target, *replaced])
                try:
                    (stage / target.name).replace(target)
                    (stage / parquet.name).replace(parquet)
                except OSError:
                    for published in (target, parquet):
                        if published in originals:
                            shutil.copyfile(stage / (published.name + ".backup"), published)
                        else:
                            published.unlink(missing_ok=True)
                    raise
            replaced_parquets = [p.with_suffix(".parquet") for p in replaced if p.with_suffix(".parquet").exists()]
            for old in [*replaced, *replaced_parquets]:
                old.unlink(missing_ok=True)
            settlement = {"time": now(), "settler": user[:255], "history_file": target.name, "history_parquet": parquet.name,
                          "without_plan": check["without_plan"], "commit": {"ok": False, "error": "Commit pending"}}
            self.store.update(run_id, plan_state="settled", settlement=settlement, archived=None, superseded_by=None)
            for other in self.store.list(include_classification=False):
                if other["id"] != run_id and (other.get("report_date") or "")[:7] == check["month"]:
                    fields = {"archived": now()}
                    if other["plan_state"] == "settled":
                        fields.update(plan_state="plan_uploaded" if other.get("plan_upload") else "provisional", superseded_by=run_id)
                    self.store.update(other["id"], **fields)
        followup = self.store.continue_after_publication("settlement commit", run_id)
        if followup is None and self.store.lifecycle.cancel_event.is_set():
            return self.store.get(run_id)
        pending_settlement = dict(settlement)
        settlement["commit"] = commit_history(history, [target, parquet, *replaced, *replaced_parquets],
                                              f"Settle {check['month']} ({run_id})", owner=self.store.child_owner,
                                              cancel_event=self.store.lifecycle.cancel_event)
        with self.store.lock:
            current = self.store.get(run_id)
            if current.get("plan_state") != "settled" or current.get("settlement") != pending_settlement:
                return current
            if followup is not None:
                try:
                    followup.enter_publication()
                except InterruptedError:
                    return current
            return self.store.update(run_id, settlement=settlement)

    def reopen(self, run_id: str, confirm: bool, user: str) -> dict:
        with self.store.lock:
            meta = self.completed(run_id, settled=True)
            if confirm is not True:
                raise RunError("Confirm reopening this month and removing its settled history")
            target = self.store.history_dir / meta["settlement"]["history_file"]
            op = getattr(self.store._request, "operation", None)
            if op is not None:
                op.enter_publication()
            self.store.freeze_history_links([target])
            target.unlink(missing_ok=True)
            parquet = target.with_suffix(".parquet")
            removed = [target, parquet] if parquet.exists() else [target]
            parquet.unlink(missing_ok=True)
            reopened = {"time": now(), "user": user[:255], "commit": {"ok": False, "error": "Commit pending"}}
            self.store.update(run_id, plan_state="plan_uploaded" if meta.get("plan_upload") else "provisional", reopened=reopened, archived=None)
            month = meta["report_date"][:7]
            for other in self.store.list(include_classification=False):
                if other["id"] == run_id:
                    continue
                dependencies = other.get("history_dependencies")
                if dependencies is None:
                    from .runs import history_by_date

                    dates = history_by_date(list((self.store.path(other["id"]) / "history").glob("saved-*.xlsx")))
                    dependencies = [{"report_date": dt} for dt in dates]
                if any(d["report_date"][:7] == month for d in dependencies):
                    self.store.update(other["id"], out_of_date={"month": month, "reopened_run": run_id, "time": now()})
        followup = self.store.continue_after_publication("reopen commit", run_id)
        if followup is None and self.store.lifecycle.cancel_event.is_set():
            return self.store.get(run_id)
        pending_reopened = dict(reopened)
        reopened["commit"] = commit_history(self.store.history_dir, removed, f"Reopen {month} ({run_id})",
                                            owner=self.store.child_owner, cancel_event=self.store.lifecycle.cancel_event)
        with self.store.lock:
            current = self.store.get(run_id)
            if current.get("reopened") != pending_reopened:
                return current
            if followup is not None:
                try:
                    followup.enter_publication()
                except InterruptedError:
                    return current
            return self.store.update(run_id, reopened=reopened)

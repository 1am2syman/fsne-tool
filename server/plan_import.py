"""Tagged return validation and explicit classification decisions.

Excel is an untrusted proposal. Only the two entry columns can become accepted
facts; every comparison and diagnostic uses the immutable server export and the
run's frozen report. Keeping a classification still accepts routine plan edits.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, datetime
from pathlib import Path

import polars as pl
from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel

from src.classification import (
    GOOD_PLAN_PLACEHOLDERS,
    STATUS_VALUES,
    annotate,
    canonical_status,
    good_eligible,
    suggest_status,
)

from .errors import RunError
from .meta import POLICY_VERSION
from .plan_baseline import _keys, canonical_key_series, canonical_keys, lm_source_value
from .plan_publication import digest

_RISK_ALIASES = {
    "exposure_bdt": ("exposure_bdt", "exposure"),
    "exposure_kl": ("exposure_kl", "exp_vol"),
    "lnd_fc_bdt": ("lnd_fc_bdt", "lnd"),
    "lnd_fc_kl": ("lnd_fc_kl", "lnd_vol"),
}


def risk_cell(row: dict, columns: set[str] | list[str] | tuple[str, ...], canonical: str):
    """Read a risk measure using classification's column-precedence rules.

    When the canonical column exists, preserve its value (even None); only fall
    back to a supported legacy alias when the canonical column is absent.
    """
    name = next((col for col in _RISK_ALIASES[canonical] if col in columns), None)
    return cell(row.get(name), canonical) if name else None

# Export semantics version (independent of classification POLICY_VERSION):
# v4 reflects provisional partial-resolution partitioning, authoritative
# snapshot export measures, exact-key LM projection and multi-cause issue text.
FORMAT = 4
TAG_SHEET = "_fsne_identity"
ENTRIES = ("action_plan", "mitigation_status")
_LEGACY_PLAN_ALIASES = ("mitigation_status_category", "action_plan_remarks")
_WRITABLE_STRING_PLAN_COLS = (
    "action_plan",
    "mitigation_status",
    "original_status",
    "planning_source",
    "planning_issue",
    "note_proposed_status",
    "note_proposed_plan",
    "lm_source",
)
_DIAG_COLS = (
    "classification_conflict",
    "classification_issue",
    "classification_unknown_status",
    "classification_incomplete_inputs",
    "exposure_bdt_missing",
    "exposure_kl_missing",
)
IDENTITIES = {
    "batch_index", "batch_key", "report_date", "Town", "Brand Name", "parent_material_code",
    "Material Code", "material_desc", "Batch", "Batch code", "Expiry Date",
    "Distributor Code", "Distributor code",
}


def _row_lm_source(raw_row: dict) -> str | None:
    """Resolve independent LM match quality ('exact' / 'fallback' / None) for one row."""
    has_lm = text(raw_row.get("lm_action_plan")) is not None or text(raw_row.get("lm_mitigation_status")) is not None
    return lm_source_value(raw_row.get("lm_source"), raw_row.get("planning_source"), has_lm=has_lm)


def _promote_plan_schema(schema: dict) -> dict:
    """Strip legacy planning aliases and promote missing or pl.Null planning columns to String."""
    promoted = {col: dtype for col, dtype in schema.items() if col not in _LEGACY_PLAN_ALIASES}
    for col in _WRITABLE_STRING_PLAN_COLS:
        if col not in promoted or promoted[col] == pl.Null:
            promoted[col] = pl.String()
    for col in ("lm_action_plan", "lm_mitigation_status"):
        if col in promoted and promoted[col] == pl.Null:
            promoted[col] = pl.String()
    return promoted


def is_good_plan_placeholder(value: object) -> bool:
    """True for sales' non-action Good-stock labels typed into action_plan."""
    return isinstance(value, str) and value.strip().lower() in GOOD_PLAN_PLACEHOLDERS


def audit_value(value):
    """Portable audit JSON, retaining nonfinite source values explicitly."""
    if isinstance(value, dict):
        return {key: audit_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [audit_value(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return {"nonfinite": str(value)}
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def text(value):
    return None if value is None or not str(value).strip() else str(value)


def cell(value, column):
    if column == "mitigation_status":
        return canonical_status(value)
    if value is None or isinstance(value, str) and not value.strip():
        return None
    if column in {"report_date", "Expiry Date"}:
        if isinstance(value, (int, float)):
            try:
                return from_excel(value).date().isoformat()
            except (ValueError, OverflowError, AttributeError):
                return str(value)
        if isinstance(value, (date, datetime)):
            return value.isoformat()[:10]
        return str(value)[:10]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def signature(run: Path, notes_stamp: str) -> dict:
    snapshot = run / "history/snapshot.parquet"
    if not snapshot.exists():
        snapshot = run / "history/snapshot.xlsx"
    snapshot_digest = digest(snapshot) if snapshot.exists() else "none"
    meta = json.loads((run / "meta.json").read_text())
    return {"report_digest": digest(run / "output/inferred_report.parquet"),
            "snapshot_revision": meta.get("accepted_revision") or snapshot_digest,
            "snapshot_digest": snapshot_digest,
            "notes_stamp": notes_stamp, "policy_version": POLICY_VERSION, "format": FORMAT}


def tag_workbook(path: Path, identity: dict) -> None:
    book = load_workbook(path)
    try:
        sheet = book.create_sheet(TAG_SHEET)
        sheet.append(["identity", json.dumps(identity, sort_keys=True)])
        sheet.sheet_state = "veryHidden"
        book.save(path)
    finally:
        book.close()


def read_return(path: Path, run: Path, run_id: str, expected_signature: dict) -> tuple[pl.DataFrame, dict, list[dict], dict]:
    try:
        book = load_workbook(path, read_only=True, data_only=False)
        try:
            if TAG_SHEET not in book.sheetnames:
                raise RunError("Untagged action plan; download a fresh workbook from this run")
            identity_text = book[TAG_SHEET].cell(1, 2).value
            if not isinstance(identity_text, str):
                raise RunError("Invalid action plan export identity")
            identity = json.loads(identity_text)
            if not isinstance(identity, dict) or identity.get("run_id") != run_id:
                raise RunError("Action plan belongs to a different run")
            export_id = identity.get("export_id", "")
            if not isinstance(export_id, str) or not re.fullmatch(r"[0-9a-f]{32}", export_id):
                raise RunError("Invalid action plan export identity")
            root = run / "exports" / export_id
            stored = json.loads((root / "baseline.json").read_text())
            if identity != stored["identity"]:
                raise RunError("Action plan identity was changed")
            if any(identity.get(key) != value for key, value in expected_signature.items()):
                raise RunError("Stale action plan; download a fresh workbook and check it again")
            baseline_path = root / "baseline.parquet"
            if digest(baseline_path) != stored["baseline_digest"]:
                raise RunError("Server export baseline is damaged")
            baseline = pl.read_parquet(baseline_path)
            sheet = book["Sheet1"]
            rows = iter(sheet.values)
            headers = next(rows)
            if len(set(headers)) != len(headers) or set(headers) != set(baseline.columns):
                raise RunError("Returned columns differ from the exported workbook")
            returned = []
            for values in rows:
                if not any(v is not None for v in values):
                    continue
                returned.append(dict(zip(headers, values, strict=True)))
        finally:
            book.close()
    except RunError:
        raise
    except Exception as exc:
        raise RunError("Could not validate this tagged action plan. Download a fresh workbook.") from exc
    exported = dict(zip(canonical_keys(baseline), baseline.to_dicts(), strict=True))
    keys = [str(row["batch_index"]) if row.get("batch_index") is not None else "" for row in returned]
    if any(not k.strip() for k in keys) or len(set(keys)) != len(keys):
        raise RunError("batch_index must be nonempty and unique")
    if set(keys) != set(exported):
        raise RunError("Batch mismatch: returned batch_index identities differ from the export")
    protected = []
    entries = []
    for key, row in zip(keys, returned, strict=True):
        base = exported[key]
        for column in baseline.columns:
            if column in ENTRIES:
                if isinstance(row[column], str) and row[column].startswith("="):
                    raise RunError("Entry formulas are not accepted; return literal status and plan text")
                continue
            before_cell = cell(base[column], column)
            returned_cell = cell(row[column], column)
            if column == "batch_index":
                before_cell = str(before_cell) if before_cell is not None else None
                returned_cell = str(returned_cell) if returned_cell is not None else None
            # Excel stores only 15 significant digits; compare its own roundtrip
            # precision for protected numeric cells, not binary float noise.
            if isinstance(before_cell, float) and isinstance(returned_cell, (int, float)):
                before_cell = float(format(before_cell, '.15g'))
                returned_cell = float(format(returned_cell, '.15g'))
            if returned_cell != before_cell:
                if column in IDENTITIES:
                    raise RunError(f"Immutable identity changed: {key} / {column}")
                protected.append({"batch_index": key, "column": column,
                                  "before": cell(base[column], column), "returned": cell(row[column], column)})
        entries.append({"batch_index": key, "action_plan": text(row["action_plan"]),
                        "mitigation_status": canonical_status(row["mitigation_status"]),
                        "original_status": text(row["mitigation_status"])})
    frame = pl.DataFrame(entries, schema={"batch_index": pl.String, "action_plan": pl.String,
                                         "mitigation_status": pl.String, "original_status": pl.String})
    return frame, identity, protected, exported


def review_proposal(
    accepted: pl.DataFrame,
    proposed: pl.DataFrame,
    exported: dict,
    protected: list[dict],
    *,
    lm_fallback_keys: set[str] | None = None,
) -> dict:
    """Include all affected rows, including inherited conflicts and draft prefills."""
    proposals = dict(zip(canonical_keys(proposed), proposed.to_dicts(), strict=True))
    facts = accepted.drop([c for c in ("action_plan", "mitigation_status", "original_status") if c in accepted.columns])
    left = facts.with_columns(canonical_key_series(facts).alias("_join_key"))
    right = proposed.with_columns(canonical_key_series(proposed).alias("_join_key")).drop("batch_index")
    checked = annotate(left.join(right, on="_join_key", validate="1:1", maintain_order="left").drop("_join_key"))
    diagnostics = dict(zip(canonical_keys(checked), checked.to_dicts(), strict=True))
    review, routine = [], []
    unknown = sorted({v for v in proposed["mitigation_status"].drop_nulls() if v not in STATUS_VALUES})
    annotated_before = annotate(accepted).with_columns(good_eligible(accepted), suggest_status(accepted))
    cols = set(accepted.columns)
    fallback_keys = lm_fallback_keys or set()
    for key, before in zip(canonical_keys(annotated_before), annotated_before.to_dicts(), strict=True):
        proposal, export, diag = proposals[key], exported[key], diagnostics[key]
        old_status, new_status = canonical_status(before.get("mitigation_status")), proposal["mitigation_status"]
        old_plan, new_plan = text(before.get("action_plan")), proposal["action_plan"]
        changed = old_status != new_status
        status_returned = cell(export.get("mitigation_status"), "mitigation_status") != new_status
        plan_returned = text(export.get("action_plan")) != new_plan
        conflict = bool(before.get("classification_conflict") or diag.get("classification_conflict"))
        unknown_row = new_status is not None and new_status not in STATUS_VALUES
        required = changed or conflict or unknown_row
        note_issue = export.get("planning_issue")
        note_proposal = export.get("note_proposed_status") is not None or export.get("note_proposed_plan") is not None
        if old_plan != new_plan:
            routine.append({"batch_index": key, "before_plan": old_plan, "proposed_plan": new_plan})
        if required or old_plan != new_plan or status_returned or plan_returned or note_proposal or note_issue:
            source = "returned" if status_returned or plan_returned else export.get("planning_source") or "accepted"
            issue = diag.get("classification_issue") or before.get("classification_issue") or note_issue
            lm_status = canonical_status(before.get("lm_mitigation_status"))
            lm_plan = text(before.get("lm_action_plan"))
            review.append({"batch_index": key, "before_status": old_status, "proposed_status": new_status,
                           "before_plan": old_plan, "proposed_plan": new_plan, "source": source,
                           "issue": issue, "exposure_bdt": risk_cell(before, cols, "exposure_bdt"),
                           "exposure_kl": risk_cell(before, cols, "exposure_kl"),
                           "lnd_fc_bdt": risk_cell(before, cols, "lnd_fc_bdt"),
                           "lnd_fc_kl": risk_cell(before, cols, "lnd_fc_kl"),
                           "rsl_days": cell(before.get("rsl_days"), "rsl_days"),
                           "lm_mitigation_status": lm_status,
                           "lm_action_plan": lm_plan,
                           "lm_fallback": bool(key in fallback_keys and (lm_status is not None or lm_plan is not None)),
                           "suggested_status": before.get("suggested_status"),
                           "good_valid": bool(before.get("good_valid")),
                           "requires_resolution": required, "classification_conflict": conflict,
                           "change_kind": "cleared" if changed and new_status is None else "classification" if changed else "conflict" if conflict else "plan",
                           "note_proposed_status": export.get("note_proposed_status"),
                           "note_proposed_plan": export.get("note_proposed_plan")})
    return {"batches_matched": accepted.height, "blank_remarks": proposed["action_plan"].null_count(),
            "blank_statuses": proposed["mitigation_status"].null_count(),
            "unrecognised_statuses": sum(v is not None and v not in STATUS_VALUES for v in proposed["mitigation_status"]),
            "unrecognised_values": unknown, "review": review,
            "conflicts": sum(row["classification_conflict"] for row in review),
            "protected_changes": len(protected), "protected_changes_list": protected,
            "routine_plan_edits": {"count": len(routine), "rows": routine}}


def resolve_decisions(
    accepted: pl.DataFrame,
    proposals: list[dict],
    review: list[dict],
    decisions: dict | None,
    *,
    raw_snapshot: pl.DataFrame | None = None,
) -> tuple[pl.DataFrame, list[dict]]:
    """Resolve all classifications together; a failure publishes nothing.

    keep preserves the accepted status, while plan edits are always independent.
    Existing unknowns can be explicitly retained as Unclassified with original
    text in the audit. set and retaining an existing Good conflict need a reason.
    A new inconsistent Good label cannot be confirmed through any choice.
    When ``raw_snapshot`` is provided, audit ``before`` records preserve the
    original snapshot provenance, labels, aliases and issues rather than the
    normalized comparison projection. Legacy alias columns are dropped on
    publication so downstream consumers never see contradictory labels.
    """
    if decisions is None:
        decisions = {}
    if not isinstance(decisions, dict):
        raise RunError("decisions must be an object keyed by batch_index")
    ann_accepted = annotate(accepted)
    before = dict(zip(canonical_keys(ann_accepted), ann_accepted.to_dicts(), strict=True))
    raw_source = raw_snapshot if raw_snapshot is not None else accepted
    raw_before = {key: dict(row) for key, row in zip(canonical_keys(raw_source), raw_source.to_dicts(), strict=True)}
    ann_raw = annotate(raw_source)
    before_diag = dict(zip(canonical_keys(ann_raw), ann_raw.to_dicts(), strict=True))
    reviews = {str(row["batch_index"]): row for row in review}
    if set(decisions) - set(before):
        raise RunError("Decision refers to an unknown batch_index")
    out_schema = _promote_plan_schema(accepted.schema)
    result, audit = [], []
    for proposal in proposals:
        key = str(proposal["batch_index"])
        old = before[key]
        status = canonical_status(proposal["mitigation_status"])
        decision = decisions.get(key)
        required = reviews.get(key, {}).get("requires_resolution", False)
        if required and decision is None:
            raise RunError(f"Explicit classification decision required: {key}")
        choice, reason = "use", "Reviewed returned classification"
        if decision is not None:
            if not isinstance(decision, dict) or decision.get("choice") not in {"keep", "use", "set"}:
                raise RunError(f"Invalid classification decision: {key}")
            choice = decision["choice"]
            reason = str(decision.get("reason") or "").strip()
            if choice == "set":
                if "status" not in decision or not reason:
                    raise RunError(f"An explicit status and reason are required: {key}")
                status = canonical_status(decision["status"])
            elif choice == "keep":
                status = canonical_status(old.get("mitigation_status"))
                if status is not None and status not in STATUS_VALUES:
                    status = None
                if old.get("classification_conflict") and not reason:
                    raise RunError(f"A reason is required to retain a classification conflict: {key}")
            reason = reason or "Reviewed returned classification"
        if status is not None and status not in STATUS_VALUES:
            raise RunError(f"Unknown classification must be resolved: {key}")
        accepted_row = {
            **{k: v for k, v in old.items() if k not in _LEGACY_PLAN_ALIASES},
            "action_plan": proposal["action_plan"], "mitigation_status": status,
            "original_status": old.get("original_status", old.get("mitigation_status")) if choice == "keep"
            else proposal.get("original_status") if choice == "use" else status,
            "planning_source": "accepted", "planning_issue": None,
            "note_proposed_status": None, "note_proposed_plan": None,
            "lm_source": _row_lm_source(old),
        }
        result.append(accepted_row)
        if key in reviews or decision is not None:
            diag_row = before_diag[key]
            audit.append({
                "batch_index": key,
                "before": raw_before[key],
                "before_diagnostics": {c: diag_row.get(c) for c in _DIAG_COLS},
                "proposed": proposal,
                "accepted_status": status, "accepted_plan": proposal["action_plan"],
                "source": reviews.get(key, {}).get("source", "accepted"), "choice": choice, "reason": reason,
            })
    frame = annotate(pl.DataFrame(result, schema=out_schema, strict=False))
    for key in canonical_keys(frame.filter(pl.col("classification_conflict"))):
        if decisions.get(key, {}).get("choice") != "keep" or not before[key].get("classification_conflict"):
            raise RunError(f"Good stock conflicts with frozen risk facts; choose another classification: {key}")
    return frame, audit


def resolve_conflict_decisions(saved: pl.DataFrame, decisions: dict | None) -> tuple[pl.DataFrame, list[dict]]:
    """Apply sparse in-app resolutions to current conflict rows only.

    Untouched rows keep every original column and provenance field verbatim
    (including planning_source, planning_issue, action_plan, lm_* and frozen
    measures). On resolved conflict rows, real action_plan remarks stay intact,
    while non-action Good-stock placeholders (e.g. ``RSL>10M_Good stock``) are
    cleared to ``None`` (with the original text retained in the audit ``before``
    record). Every supplied decision key/value is strictly validated upfront:
    only current conflict rows may be named, each value must be a dict carrying
    an explicit canonical non-Good status or JSON null plus a nonblank string
    reason. Any invalid entry rejects the entire request.
    """
    if not isinstance(decisions, dict) or not decisions:
        raise RunError("Choose at least one conflict resolution")
    key_strings = _keys(saved, "snapshot")["batch_index"].to_list()
    raw_rows = saved.to_dicts()
    annotated = annotate(saved).with_columns(good_eligible(saved))
    ann_rows = annotated.to_dicts()
    before = {key: row for key, row in zip(key_strings, ann_rows, strict=True)}

    validated: dict[str, tuple[str | None, str]] = {}
    for key, decision in decisions.items():
        if not isinstance(key, str) or key not in before:
            raise RunError(f"Resolution refers to an unknown batch_index: {key}")
        old = before[key]
        if not old.get("classification_conflict"):
            raise RunError(f"Batch is not a classification conflict: {key}")
        if not isinstance(decision, dict) or "status" not in decision:
            raise RunError(f"An explicit status and reason are required: {key}")
        raw_reason = decision.get("reason")
        if not isinstance(raw_reason, str) or not raw_reason.strip():
            raise RunError(f"An explicit status and reason are required: {key}")
        raw_status = decision["status"]
        if raw_status is None:
            status: str | None = None
        elif isinstance(raw_status, str):
            if raw_status in STATUS_VALUES[:3]:
                status = raw_status
            elif canonical_status(raw_status) == STATUS_VALUES[3]:
                raise RunError(f"Good stock conflicts with frozen risk facts; choose another classification: {key}")
            else:
                raise RunError(f"Unknown classification must be resolved: {key}")
        else:
            raise RunError(f"An explicit status and reason are required: {key}")
        validated[key] = (status, raw_reason.strip()[:500])

    schema = _promote_plan_schema(saved.schema)
    has_status_col = "mitigation_status" in saved.columns
    has_plan_col = "action_plan" in saved.columns

    result, audit = [], []
    for key, raw_row, old in zip(key_strings, raw_rows, ann_rows, strict=True):
        row_lm_source = _row_lm_source(raw_row)
        if key not in validated:
            untouched = {k: v for k, v in raw_row.items() if k not in _LEGACY_PLAN_ALIASES}
            if not has_status_col:
                untouched["mitigation_status"] = raw_row.get("mitigation_status_category")
            if not has_plan_col:
                untouched["action_plan"] = raw_row.get("action_plan_remarks")
            untouched["lm_source"] = row_lm_source
            for col in _WRITABLE_STRING_PLAN_COLS:
                untouched.setdefault(col, None)
            result.append(untouched)
            continue
        status, reason = validated[key]
        raw_plan = raw_row.get("action_plan") if has_plan_col else raw_row.get("action_plan_remarks")
        plan_cleared = is_good_plan_placeholder(raw_plan)
        plan_text = None if plan_cleared else raw_plan
        updated = {k: v for k, v in raw_row.items() if k not in _LEGACY_PLAN_ALIASES}
        updated.update(
            action_plan=plan_text,
            mitigation_status=status,
            original_status=status,
            planning_source="accepted",
            planning_issue=None,
            note_proposed_status=None,
            note_proposed_plan=None,
            lm_source=row_lm_source,
        )
        result.append(updated)
        audit.append({
            "batch_index": key,
            "before": dict(raw_row),
            "before_diagnostics": {c: old.get(c) for c in _DIAG_COLS},
            "proposed": {"batch_index": key, "mitigation_status": status, "action_plan": plan_text},
            "accepted_status": status,
            "accepted_plan": plan_text,
            "source": "in_app",
            "choice": "set",
            "reason": reason,
        })
    frame = annotate(pl.DataFrame(result, schema=schema, strict=False))
    for key in canonical_keys(frame.filter(pl.col("classification_conflict"))):
        if key in validated:
            raise RunError(f"Good stock conflicts with frozen risk facts; choose another classification: {key}")
    return frame, audit

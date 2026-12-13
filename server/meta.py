"""Stdlib-only run metadata helpers and schema constants shared by server boot and rendering.

Kept free of third-party imports (polars, openpyxl, etc.) so importing the HTTP
server, store, or renderer never pulls data-pipeline packages during startup.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

STATUSES = ("Actionable", "Not actionable", "Incorrect Stock", "RSL>10M_Good stock")
POLICY_VERSION = 3
TRANSIENT_META = frozenset({"view_label", "view_flag", "classification", "classification_pending"})
LABELS = {
    "provisional": "Pre-action plan view",
    "plan_uploaded": "Action plan view (not settled)",
    "settled": "Final view",
}
ENTRIES = ("action_plan", "mitigation_status")

# Schema constants mirrored from ui/*_data.py so server/app.py can check whether
# a legacy run needs an upgrade without importing polars-backed builders.
MOVEMENT_SCOPE = "all-stock"
MOVEMENT_METHOD = "batch-delta"
CURRENT_COLS = ["current_plan", "current_status", "current_has_plan"]
NOT_ACTIONABLE_COLS = [
    "batch_index", "brand", "parent", "pdesc", "material", "mdesc", "town", "batch",
    "rsl", "days", "stock_bdt", "stock_kl", "status", "plan",
]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def run_revision(meta: dict) -> str:
    return meta.get('accepted_revision') or (meta.get('plan_upload') or {}).get('revision') or 'provisional'


def decorate(meta: dict) -> dict:
    state = meta.setdefault("plan_state", "provisional")
    meta["view_label"] = LABELS[state]
    summary = meta.get("summary", {})
    flag = LABELS[state]
    if state == "provisional":
        if summary.get("mitigation_calculated_batches") is not None:
            flag += (
                f": calculated from current report "
                f"({summary.get('mitigation_calculated_batches', 0):,} classified, "
                f"{summary.get('mitigation_unclassified_batches', 0):,} unclassified)"
            )
        else:
            flag += (
                f": statuses carried over from the previous month "
                f"({summary.get('mitigation_carried_batches', 0):,} batches), "
                f"{summary.get('mitigation_unlabelled_batches', 0):,} new batches unlabelled"
            )
    meta["view_flag"] = flag
    return meta


def previous_month(report_date: str) -> str:
    return (date.fromisoformat(report_date).replace(day=1) - timedelta(days=1)).isoformat()[:7]

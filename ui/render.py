"""Render the current dashboard template with an isolated run's data."""

import json
from html import escape
from pathlib import Path

from server.action_plans import decorate
from ui.payload_codec import pack_payload, unpack_payload
from ui.samples import downloads

UI = Path(__file__).resolve().parent
NAMES = ("BATCH", "SERIES", "STATUS", "MEASURES", "TRANSFER", "SALESPUSH", "ACTIONPLANS", "NOTACTIONABLES")


def render(payload: dict | None = None, run: dict | None = None, *, global_filters: dict | None = None) -> str:
    """Render reports when available, otherwise open the upload workspace."""
    has_report = payload is not None
    if payload is not None and "ACTIONPLANS" not in payload and "RESCUE" in payload:
        # Runs built before rebalance and loading-watch existed hold the rescue page alone.
        payload = {**payload, "ACTIONPLANS": {"rescue": payload["RESCUE"]}}
    if payload is None:
        payload = {name: ([] if name == "BATCH" else {}) for name in NAMES}
    template = ((UI / "template.html").read_text(encoding="utf-8")
                .replace("<!--BOOT_ANIMATION-->", (UI / "boot_animation.html").read_text(encoding="utf-8"))
                .replace("/*DIAGNOSTICS*/", (UI / "diagnostics.js").read_text(encoding="utf-8"))
                .replace("/*DIAGNOSTIC_VIEWER*/", (UI / "diagnostic_viewer.js").read_text(encoding="utf-8"))
                .replace("/*DOH_OVERLAY*/", (UI / "doh_overlay.js").read_text(encoding="utf-8"))
                .replace("/*PLAN_REVIEW*/", (UI / "plan_review.js").read_text(encoding="utf-8") if (UI / "plan_review.js").is_file() else "")
                .replace("/*ONBOARDING*/", (UI / "onboarding.js").read_text(encoding="utf-8"))
                .replace("/*STORAGE*/", (UI / "storage.js").read_text(encoding="utf-8"))
                .replace("/*HISTORY_INSPECTOR*/", (UI / "history_inspector.js").read_text(encoding="utf-8"))
                .replace("/*APP_CONTROLS*/", (UI / "app_controls.js").read_text(encoding="utf-8"))
                .replace("/*SAVE_BARRIER*/", (UI / "save_barrier.js").read_text(encoding="utf-8"))
                .replace("/*PAYLOAD_CODEC*/", (UI / "payload_codec.js").read_text(encoding="utf-8"))
                .replace("/*REPORT_FILTERS*/", (UI / "report_filters.js").read_text(encoding="utf-8"))
                .replace("/*QUICK_FILTER*/", (UI / "quick_filter.js").read_text(encoding="utf-8"))
                .replace("/*GLOBAL_FILTER_UI*/", (UI / "global_filters.js").read_text(encoding="utf-8"))
                .replace("/*GLOBAL_FILTERS*/{}", json.dumps(global_filters or {}, separators=(",", ":")).replace("<", "\\u003c"))
                .replace("/*SAMPLES*/{}", json.dumps(downloads(), separators=(",", ":")))
                .replace("/*HAS_REPORT*/true", json.dumps(has_report))
                .replace("/*RUN_ID*/null", json.dumps(run["id"] if run else None)))
    identity = f"{run['id']} · {run['label']}" if run else "Sample" if has_report else "No report yet"
    snapshot = f"{payload['STATUS']['labels'][-1]} snapshot" if has_report else ""
    flag = decorate(dict(run)) if run else {"plan_state": "provisional", "view_flag": "Sample report · Pre-action plan view"}
    if global_filters and flag["plan_state"] == "provisional":
        flag["view_flag"] = "Pre-action plan view: carried statuses and new unlabelled batches within the global scope"
    if run and run.get("out_of_date"):
        flag["view_flag"] += " · Out of date: a history month was reopened. Calculate a new run."
    if run and run.get("settlement") and run["plan_state"] == "settled" and not run["settlement"]["commit"].get("ok"):
        flag["view_flag"] += " · settled, not committed"
    template = (template.replace("<!--REPORT_IDENTITY-->Sample", escape(identity))
                .replace("<!--REPORT_SNAPSHOT-->", escape(snapshot))
                .replace("<!--PLAN_STATE-->", flag["plan_state"])
                .replace("<!--PLAN_ACCEPTED-->", str(bool(run and run.get("plan_upload"))).lower())
                .replace("<!--PLAN_FLAG-->", escape(flag["view_flag"])))
    wire = pack_payload(payload)
    for name in NAMES:
        empty = "[]" if name == "BATCH" else "{}"
        # Runs calculated before a report existed render it as unavailable.
        data = json.dumps(wire.get(name, [] if name == "BATCH" else {}), separators=(",", ":"), allow_nan=False, default=str).replace("<", "\\u003c")
        template = template.replace(f"/*{name}*/{empty}", data)
    return template


def extract_legacy(html: str) -> dict:
    """Extract the embedded data from an existing generated run page."""
    result = {}
    for name in NAMES:
        prefix = f"const {name} = "
        if prefix not in html:
            continue
        start = html.index(prefix) + len(prefix)
        end = html.index(";\n", start)
        try:
            result[name] = json.loads(html[start:end])
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid saved {name} data") from exc
    return unpack_payload(result)

"""Render the current dashboard template with an isolated run's data."""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

from server.meta import decorate, run_revision
from ui.payload_codec import pack_payload, unpack_payload

UI = Path(__file__).resolve().parent
NAMES = ("BATCH", "SERIES", "STATUS", "MEASURES", "TRANSFER", "SALESPUSH", "ACTIONPLANS", "NOTACTIONABLES", "COMPANYFG")

UI_SCRIPTS: dict[str, str] = {
    "DIAGNOSTICS": "diagnostics.js",
    "DIAGNOSTIC_VIEWER": "diagnostic_viewer.js",
    "PAYLOAD_CODEC": "payload_codec.js",
    "REPORT_FILTERS": "report_filters.js",
    "MOVEMENT_BALANCES": "movement_balances.js",
    "QUICK_FILTER": "quick_filter.js",
    "QUICK_FILTER_PANE": "quick_filter_pane.js",
    "SAVE_BARRIER": "save_barrier.js",
    "PLAN_REVIEW": "plan_review.js",
    "ONBOARDING": "onboarding.js",
    "STORAGE": "storage.js",
    "HISTORY_INSPECTOR": "history_inspector.js",
    "GLOBAL_FILTER_UI": "global_filters.js",
    "GLOBAL_EXPORT": "global_export.js",
    "APP_CONTROLS": "app_controls.js",
    "DOH_OVERLAY": "doh_overlay.js",
    "COMPANY_FG": "company_fg.js",
}
UI_SCRIPT_FILES: frozenset[str] = frozenset(UI_SCRIPTS.values())

# Cache parsed template.html + extracted app.css keyed by (mtime_ns, size).
_TEMPLATE_CACHE: tuple[int, int, str, str, bytes] | None = None


def _template_parts() -> tuple[int, int, str, str, bytes]:
    global _TEMPLATE_CACHE
    path = UI / "template.html"
    st = path.stat()
    cached = _TEMPLATE_CACHE
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached
    raw = path.read_text(encoding="utf-8")
    style_open = raw.index("<style>")
    style_close = raw.index("</style>", style_open)
    css_bytes = raw[style_open + len("<style>"):style_close].encode("utf-8")
    live_html = raw[:style_open] + '<link rel="stylesheet" href="assets/ui/app.css">' + raw[style_close + len("</style>"):]
    _TEMPLATE_CACHE = (st.st_mtime_ns, st.st_size, raw, live_html, css_bytes)
    return _TEMPLATE_CACHE


def ui_asset(name: str) -> tuple[Path | None, bytes | None, str, str] | None:
    """Resolve a cacheable /assets/ui/<name> asset.

    Returns (file_path_or_none, inline_bytes_or_none, content_type, etag) or None.
    """
    if name == "app.css":
        mtime_ns, _, _, _, css_bytes = _template_parts()
        etag = f'"{len(css_bytes):x}-{mtime_ns:x}"'
        return (None, css_bytes, "text/css; charset=utf-8", etag)
    if name in UI_SCRIPT_FILES:
        path = UI / name
        if path.is_file():
            st = path.stat()
            etag = f'"{st.st_size:x}-{st.st_mtime_ns:x}"'
            return (path, None, "text/javascript; charset=utf-8", etag)
    return None


def _encode_inline_js(obj: object, *, use_json_parse_threshold: int = 100_000) -> str:
    """Encode JSON for inline <script> embedding; large offline blobs use JSON.parse("...")."""
    encoded = json.dumps(obj, separators=(",", ":"), allow_nan=False, default=str).replace("<", "\\u003c")
    if use_json_parse_threshold and len(encoded) > use_json_parse_threshold:
        return "JSON.parse(" + json.dumps(encoded) + ")"
    return encoded


def render(
    payload: dict | None = None,
    run: dict | None = None,
    *,
    global_filters: dict | None = None,
    inline: bool = True,
    overview: dict | None = None,
) -> str:
    """Render reports when available, otherwise open the upload workspace.

    When inline=True (default), emits a 100% self-contained offline HTML document
    with all JS, CSS, samples, and report data inlined.
    When inline=False (live server mode), emits a thin HTML shell referencing
    cacheable /assets/ui/* scripts/styles, /api/samples/* links, and only the
    tiny Overview payload inline (remaining report slices load lazily via API).
    """
    has_report = overview is not None or payload is not None
    if payload is not None and "ACTIONPLANS" not in payload and "RESCUE" in payload:
        # Runs built before rebalance and loading-watch existed hold the rescue page alone.
        payload = {**payload, "ACTIONPLANS": {"rescue": payload["RESCUE"]}}

    _, _, raw_template, live_template, _ = _template_parts()
    template = (raw_template if inline else live_template).replace(
        "<!--BOOT_ANIMATION-->",
        (UI / "boot_animation.html").read_text(encoding="utf-8"),
    )
    for token, filename in UI_SCRIPTS.items():
        placeholder = f"<!--SCRIPT:{token}-->"
        if inline:
            template = template.replace(placeholder, "<script>" + (UI / filename).read_text(encoding="utf-8") + "</script>")
        else:
            template = template.replace(placeholder, f'<script src="assets/ui/{filename}"></script>')

    if inline:
        from ui.samples import downloads

        samples_data = downloads()
    else:
        from ui.samples import live_downloads

        samples_data = live_downloads()

    template = (
        template
        .replace("/*GLOBAL_FILTERS*/{}", json.dumps(global_filters or {}, separators=(",", ":")).replace("<", "\\u003c"))
        .replace("/*SAMPLES*/{}", json.dumps(samples_data, separators=(",", ":")))
        .replace("/*HAS_REPORT*/true", json.dumps(has_report))
        .replace("/*RUN_ID*/null", json.dumps(run["id"] if run else None))
        .replace("/*RUN_REVISION*/null", json.dumps(run_revision(run) if run else None))
        .replace("/*WIRE_SLICES*/null", json.dumps(bool(not inline and has_report)))
    )

    identity = f"{run['id']} · {run['label']}" if run else "Sample" if has_report else "No report yet"
    if overview is not None:
        snapshot = f"{overview['snapshot']} snapshot" if overview.get("snapshot") else ""
    elif payload is not None:
        labels = payload.get("STATUS", {}).get("labels") or []
        snapshot = f"{labels[-1]} snapshot" if labels else ""
    else:
        snapshot = ""

    flag = decorate(dict(run)) if run else {"plan_state": "provisional", "view_flag": "Sample report · Pre-action plan view"}
    if global_filters and flag["plan_state"] == "provisional":
        flag["view_flag"] = "Pre-action plan view: current statuses within the global scope"
    if run and run.get("out_of_date"):
        flag["view_flag"] += " · Out of date: a history month was reopened. Calculate a new run."
    if run and run.get("settlement") and run["plan_state"] == "settled" and not run["settlement"]["commit"].get("ok"):
        flag["view_flag"] += " · settled, not committed"

    template = (
        template
        .replace("<!--REPORT_IDENTITY-->Sample", escape(identity))
        .replace("<!--REPORT_SNAPSHOT-->", escape(snapshot))
        .replace("<!--PLAN_STATE-->", flag["plan_state"])
        .replace("<!--PLAN_ACCEPTED-->", str(bool(run and (run.get("accepted_revision") or run.get("plan_upload")))).lower())
        .replace("<!--PLAN_FLAG-->", escape(flag["view_flag"]))
    )

    if overview is not None:
        wire: dict = {
            "STATUS": overview.get("STATUS", {}),
            "SERIES": overview.get("SERIES", {}),
            "MEASURES": overview.get("MEASURES", {}),
            "COMPANYFG": overview.get("COMPANYFG", {}),
        }
        threshold = 0
    elif payload is not None:
        wire = pack_payload(payload)
        threshold = 100_000 if inline else 0
    else:
        wire = {}
        threshold = 0

    for name in NAMES:
        empty = "[]" if name == "BATCH" else "{}"
        default_val: object = [] if name == "BATCH" else {}
        data = _encode_inline_js(wire.get(name, default_val), use_json_parse_threshold=threshold)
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
        raw = html[start:end]
        try:
            if raw.startswith("JSON.parse(") and raw.endswith(")"):
                encoded = json.loads(raw[len("JSON.parse("):-1])
                result[name] = json.loads(encoded)
            else:
                result[name] = json.loads(raw)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError(f"Invalid saved {name} data") from exc
    return unpack_payload(result)

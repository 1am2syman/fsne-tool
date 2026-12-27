"""Persistent pre-packed wire/ split cache per run (stdlib-only).

Canonical run/data.json stays untouched and authoritative. On first load (or at
the end of ui/build.py --payload), this module atomically populates run/wire/
with:
  - manifest.json: cache version + source stat fingerprint + global filter hash
  - overview.json: tiny (~26 KB) summary needed synchronously for initial paint
  - status.json, series.json, batch.json, transfer.json, salespush.json,
    actionplans.json, notactionables.json: pre-packed report slices

Repeat GET / requests only stat() data.json, verify manifest.json, and read
overview.json — never loading or parsing the full 96 MB data.json into RAM.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import tempfile
import time
from pathlib import Path

from server.meta import POLICY_VERSION
from ui.payload_codec import _brand_risk_from_tree, pack_payload

WIRE_VERSION = 10  # Approach C 2-year contiguous seasonal DOH + dead-stock/GIT/unknown-band fixes.
CODEC_VERSION = 4

SLICE_TO_KEY: dict[str, str] = {
    "status": "STATUS",
    "series": "SERIES",
    "batch": "BATCH",
    "transfer": "TRANSFER",
    "salespush": "SALESPUSH",
    "actionplans": "ACTIONPLANS",
    "notactionables": "NOTACTIONABLES",
    "companyfg": "COMPANYFG",
}
SLICE_NAMES: tuple[str, ...] = tuple(SLICE_TO_KEY)
VALID_SLICE_ENDPOINTS: frozenset[str] = frozenset(("overview", *SLICE_NAMES))


def global_filters_hash(rules: dict | None) -> str:
    if not rules:
        return ""
    canonical = json.dumps(rules, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:16]


def cache_dir_for(base_wire_dir: Path, rules: dict | None = None) -> Path:
    gf_hash = global_filters_hash(rules)
    return base_wire_dir / f"gf-{gf_hash}" if gf_hash else base_wire_dir / "base"


def _dump_json(obj: object) -> str:
    return json.dumps(obj, separators=(",", ":"), allow_nan=False, default=str)


def _overview_tree_summary(tree: object, n_months: int) -> dict:
    if not isinstance(tree, dict):
        return {}
    out: dict = {
        "name": tree.get("name", "All towns"),
        "id": tree.get("id", "total"),
        "m": tree.get("m", []),
    }
    if "brand_risk" in tree:
        out["brand_risk"] = tree["brand_risk"]
    elif "kids" in tree:
        out["brand_risk"] = _brand_risk_from_tree(tree, n_months)
    return out


def build_overview(packed: dict) -> dict:
    """Extract the minimal metadata + Overview payload needed synchronously at paint."""
    raw_status = packed.get("STATUS")
    status: dict = raw_status if isinstance(raw_status, dict) else {}
    raw_series = packed.get("SERIES")
    series: dict = raw_series if isinstance(raw_series, dict) else {}
    raw_labels = status.get("labels")
    labels: list = raw_labels if isinstance(raw_labels, list) else []
    n_months = len(labels)

    ov_status: dict = {"_overview_only": True}
    for key in ("labels", "groups", "categories", "coverage", "reporting_schema", "classification_policy"):
        if key in status:
            ov_status[key] = status[key]
    if isinstance(status.get("total"), dict):
        ov_status["total"] = _overview_tree_summary(status["total"], n_months)
    if isinstance(status.get("total_kl"), dict):
        ov_status["total_kl"] = _overview_tree_summary(status["total_kl"], n_months)

    ov_series: dict = {"_overview_only": True}
    for key in ("labels", "dates", "opening_date", "start", "year", "groups", "categories"):
        if key in series:
            ov_series[key] = series[key]
    doh = series.get("doh")
    if isinstance(doh, dict):
        ov_doh = {k: doh[k] for k in ("date", "source_months") if k in doh}
        if ov_doh:
            ov_series["doh"] = ov_doh

    raw_measures = packed.get("MEASURES")
    raw_company = packed.get("COMPANYFG")
    company_meta = (
        {"available": True, "as_of": raw_company.get("as_of"), "_overview_only": True}
        if isinstance(raw_company, dict) and raw_company.get("available")
        else {"available": False}
    )
    return {
        "STATUS": ov_status,
        "SERIES": ov_series,
        "MEASURES": raw_measures if isinstance(raw_measures, dict) else {},
        "COMPANYFG": company_meta,
        "snapshot": labels[-1] if labels else "",
    }


def is_valid(cache_dir: Path, source_path: Path, rules: dict | None = None) -> bool:
    """Return True iff cache_dir matches source_path stat, codec version, and global filters."""
    manifest_path = cache_dir / "manifest.json"
    if not manifest_path.is_file() or not source_path.is_file():
        return False
    try:
        st = source_path.stat()
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(manifest, dict):
        return False
    if (
        manifest.get("version") != WIRE_VERSION
        or manifest.get("codec_version") != CODEC_VERSION
        or manifest.get("classification_policy") != POLICY_VERSION
        or manifest.get("data_mtime_ns") != st.st_mtime_ns
        or manifest.get("data_size") != st.st_size
        or manifest.get("global_filters_hash") != global_filters_hash(rules)
        or manifest.get("upgraded") is not True
        or manifest.get("slices") != list(SLICE_NAMES)
    ):
        return False
    if not (cache_dir / "overview.json").is_file():
        return False
    return all((cache_dir / f"{name}.json").is_file() for name in SLICE_NAMES)


def read_overview(cache_dir: Path) -> dict:
    return json.loads((cache_dir / "overview.json").read_text(encoding="utf-8"))


def _is_transient_windows_lock(exc: OSError) -> bool:
    return getattr(exc, "winerror", None) in (5, 32, 33) or isinstance(exc, PermissionError)


def _rename_with_retry(src: Path, dst: Path, *, attempts: int = 10, delay: float = 0.15) -> None:
    """Retry transient Windows/OneDrive/Defender locks during atomic directory swaps."""
    for attempt in range(attempts):
        try:
            src.rename(dst)
            return
        except OSError as exc:
            if not _is_transient_windows_lock(exc) or attempt + 1 >= attempts:
                raise
            time.sleep(delay * (attempt + 1))


def replace_file_with_retry(src: Path, dst: Path, *, attempts: int = 10, delay: float = 0.15) -> None:
    """Retry transient Windows/OneDrive/Defender locks during atomic file replacement."""
    for attempt in range(attempts):
        try:
            src.replace(dst)
            return
        except OSError as exc:
            if not _is_transient_windows_lock(exc) or attempt + 1 >= attempts:
                raise
            time.sleep(delay * (attempt + 1))


def _swap_dir(staging: Path, target: Path, *, publish=None) -> None:
    """Atomically replace target directory with staging on both POSIX and Windows."""
    backup: Path | None = None
    swapped = False
    scope = publish() if publish is not None else contextlib.nullcontext()
    try:
        with scope:
            if target.exists():
                backup = Path(tempfile.mkdtemp(prefix=f".{target.name}-old-", dir=target.parent))
                backup.rmdir()
                _rename_with_retry(target, backup)
            _rename_with_retry(staging, target)
            swapped = True
    except BaseException:
        if backup is not None and backup.exists() and not target.exists():
            with contextlib.suppress(OSError):
                _rename_with_retry(backup, target, attempts=3, delay=0.1)
        raise
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        if swapped and backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)


def write_wire_slices(payload: dict, staging: Path) -> None:
    """Pack payload and write overview.json plus all slice JSON files into staging."""
    if "ACTIONPLANS" not in payload and "RESCUE" in payload:
        payload = {**payload, "ACTIONPLANS": {"rescue": payload["RESCUE"]}}
    packed = pack_payload(payload)
    overview = build_overview(packed)
    staging.mkdir(parents=True, exist_ok=True)
    (staging / "overview.json").write_text(_dump_json(overview), encoding="utf-8")
    for slice_name, key in SLICE_TO_KEY.items():
        default: object = [] if key == "BATCH" else {}
        (staging / f"{slice_name}.json").write_text(_dump_json(packed.get(key, default)), encoding="utf-8")


def publish_wire_slices(
    staging: Path,
    source_path: Path,
    base_wire_dir: Path,
    *,
    rules: dict | None = None,
    publish=None,
) -> Path:
    """Stamp manifest.json against source_path and atomically publish staging into base_wire_dir."""
    st = source_path.stat()
    target = cache_dir_for(base_wire_dir, rules)
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "version": WIRE_VERSION,
        "codec_version": CODEC_VERSION,
        "classification_policy": POLICY_VERSION,
        "data_mtime_ns": st.st_mtime_ns,
        "data_size": st.st_size,
        "global_filters_hash": global_filters_hash(rules),
        "upgraded": True,
        "slices": list(SLICE_NAMES),
    }
    (staging / "manifest.json").write_text(_dump_json(manifest), encoding="utf-8")
    _swap_dir(staging, target, publish=publish)
    if not rules:
        # Best-effort prune of sibling gf-* caches whose manifest no longer matches source_path.
        for sibling in base_wire_dir.glob("gf-*"):
            if sibling.is_dir():
                try:
                    sib_manifest = json.loads((sibling / "manifest.json").read_text(encoding="utf-8"))
                    if (
                        sib_manifest.get("classification_policy") == POLICY_VERSION
                        and sib_manifest.get("data_mtime_ns") == st.st_mtime_ns
                        and sib_manifest.get("data_size") == st.st_size
                    ):
                        continue
                except (OSError, ValueError):
                    pass
                shutil.rmtree(sibling, ignore_errors=True)
    return target


def write_wire_cache(
    payload: dict,
    source_path: Path,
    base_wire_dir: Path,
    *,
    rules: dict | None = None,
    publish=None,
) -> Path:
    """Stage and atomically publish a pre-packed wire/ split cache for payload."""
    target = cache_dir_for(base_wire_dir, rules)
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}-new-", dir=target.parent))
    try:
        write_wire_slices(payload, staging)
        return publish_wire_slices(staging, source_path, base_wire_dir, rules=rules, publish=publish)
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise

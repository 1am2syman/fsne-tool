"""Isolated subprocess worker for report upgrades and wire-cache staging.

Runs heavy JSON parsing, Polars/fastexcel report upgrades, global-filter
projections, and wire-slice packing outside the long-lived HTTP server process
so peak memory is reclaimed immediately on exit and native faults cannot take
down the desktop backend.

Staged outputs are written solely inside the caller-owned staging directory;
the parent backend revalidates revisions and atomically publishes under
Store.lock.
"""
from __future__ import annotations

import argparse
import faulthandler
import json
import os
import sys
import time
from pathlib import Path


def _write_result(path: Path, payload: dict[str, object]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def _compute_classification(history_dir: Path) -> dict[str, object] | None:
    """Compute policy-stamped snapshot classification + backfill counts in this worker process."""
    target = history_dir / "snapshot.parquet"
    if not target.is_file():
        target = history_dir / "snapshot.xlsx"
    if not target.is_file():
        return None
    import fastexcel
    import polars as pl

    from server.errors import RunError
    from server.meta import POLICY_VERSION
    from server.runs import snapshot_classification_summary

    try:
        diag = snapshot_classification_summary(target)
    except (OSError, ValueError, KeyError, RuntimeError, RunError,
            pl.exceptions.PolarsError, fastexcel.FastExcelError):
        return None
    final_target = history_dir / "snapshot.parquet"
    if not final_target.is_file():
        final_target = target
    try:
        stat = final_target.stat()
    except OSError:
        return None
    labelled: int | None = None
    unlabelled: int | None = None
    try:
        frame = (
            pl.read_parquet(final_target, columns=["mitigation_status"])
            if final_target.suffix == ".parquet"
            else pl.read_excel(final_target, columns=["batch_index", "mitigation_status"], infer_schema_length=0)
        )
        statuses = frame["mitigation_status"]
        labelled = int(statuses.is_not_null().sum())
        unlabelled = len(statuses) - labelled
    except (OSError, ValueError, KeyError, RuntimeError,
            pl.exceptions.PolarsError, fastexcel.FastExcelError):
        pass
    out: dict[str, object] = {
        "classification": diag,
        "classification_policy": POLICY_VERSION,
        "classification_snapshot_mtime": stat.st_mtime_ns,
        "classification_snapshot_size": stat.st_size,
        "snapshot_name": final_target.name,
    }
    if labelled is not None and unlabelled is not None:
        out["mitigation_carried_batches"] = labelled
        out["mitigation_unlabelled_batches"] = unlabelled
    return out


def execute_spec(spec: dict[str, object]) -> dict[str, object]:
    """Execute one wire-preparation or classification spec inside this worker process."""
    started = time.monotonic()
    mode = str(spec["mode"])
    if mode == "classify":
        raw_items = spec.get("items")
        items = raw_items if isinstance(raw_items, list) else []
        results: dict[str, dict[str, object] | None] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            run_id = str(item.get("run_id") or "")
            history_raw = item.get("history_dir")
            if not run_id or not history_raw:
                continue
            results[run_id] = _compute_classification(Path(str(history_raw)))
        return {
            "ok": True,
            "results": results,
            "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
        }

    source_path = Path(str(spec["source_path"]))
    legacy_raw = spec.get("legacy_path")
    legacy_path = Path(str(legacy_raw)) if legacy_raw else None
    history_dir = Path(str(spec["history_dir"]))
    report_path = Path(str(spec["report_path"]))
    input_dir = Path(str(spec["input_dir"]))
    rules_raw = spec.get("rules")
    rules: dict = rules_raw if isinstance(rules_raw, dict) else {}
    stage_data_raw = spec.get("stage_data_path")
    stage_data_path = Path(str(stage_data_raw)) if stage_data_raw else None
    stage_wire_dir = Path(str(spec["stage_wire_dir"]))

    from server.app import upgrade_report
    from ui.render import extract_legacy
    from ui.wire_cache import write_wire_slices

    converting = False
    classification_info: dict[str, object] | None = None
    if mode == "sample":
        data = extract_legacy(source_path.read_text(encoding="utf-8"))
        changed = upgrade_report(data, history_dir, report_path, input_dir)
    elif mode == "run":
        converting = not source_path.exists() and legacy_path is not None and legacy_path.exists()
        if converting:
            assert legacy_path is not None
            try:
                data = extract_legacy(legacy_path.read_text(encoding="utf-8"))
            except (ValueError, KeyError) as exc:
                return {
                    "ok": False,
                    "error_kind": "run_error",
                    "error": "Could not read this older run's dashboard data",
                    "detail": str(exc),
                }
        else:
            if not source_path.exists():
                return {"ok": False, "error_kind": "missing", "error": "Results data not found"}
            try:
                data = json.loads(source_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                return {
                    "ok": False,
                    "error_kind": "run_error",
                    "error": "Could not read this run's dashboard data",
                    "detail": str(exc),
                }
        changed = upgrade_report(data, history_dir, report_path, input_dir)
        changed = changed or converting
        if changed and stage_data_path is not None:
            # Stream JSON directly to disk to avoid holding both the dict and a
            # 250+ MB serialized Python string in RAM simultaneously.
            stage_data_path.parent.mkdir(parents=True, exist_ok=True)
            with stage_data_path.open("w", encoding="utf-8") as handle:
                json.dump(data, handle, separators=(",", ":"), allow_nan=False, default=str)
                handle.flush()
        classification_info = _compute_classification(history_dir)
    else:
        raise ValueError(f"Unsupported wire worker mode: {mode!r}")

    target_payload = data
    if rules:
        import polars as pl

        from ui.global_filter_data import project as project_global_filters

        target_payload = project_global_filters(data, rules, pl.read_parquet(report_path))
        del data

    write_wire_slices(target_payload, stage_wire_dir)
    del target_payload
    out: dict[str, object] = {
        "ok": True,
        "changed": bool(changed),
        "converting": bool(converting),
        "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
    }
    if classification_info is not None:
        out["classification_info"] = classification_info
    return out


def main(argv: list[str] | None = None) -> int:
    os.environ.setdefault("POLARS_MAX_THREADS", "2")
    try:
        if sys.stderr is not None:
            faulthandler.enable(all_threads=True)
    except (OSError, ValueError, RuntimeError):
        pass

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, required=True)
    args = parser.parse_args(argv)

    root_str = str(Path(__file__).resolve().parent.parent)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    result_path = Path(str(spec["result_path"]))
    try:
        outcome = execute_spec(spec)
    except Exception as exc:  # Record structured failure before non-zero exit
        _write_result(result_path, {
            "ok": False,
            "error_kind": "unexpected",
            "error_type": type(exc).__name__,
            "error": str(exc) or type(exc).__name__,
        })
        raise
    _write_result(result_path, outcome)
    return 0 if outcome.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

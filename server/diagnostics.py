"""Bounded troubleshooting facts. Never collect request bodies or arbitrary files.

The exported report contains paths and filenames, but excludes workbook data,
cookies, headers, environment secrets and control nonces. Each optional collector
fails independently so a broken component is itself evidence in the report.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
import traceback
from collections import deque
from contextlib import suppress
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import overload

LIMITS = {"events": 1000, "runs": 30, "log_bytes": 96 * 1024, "log_files": 24, "files_per_folder": 150}
_SECRET = re.compile(r"(?i)([\"']?(?:password|passwd|token|secret|authorization|api[_-]?key|cookie|instance_nonce|x-fsne-control)[\"']?\s*[:=]\s*)(?:Bearer\s+)?(?:[\"'][^\"'\r\n]*[\"']|[^\s,;}]+)")
_URL_SECRET = re.compile(r"(?i)(https?://)([^\s/@]+@)|([?&](?:token|key|secret|password|code|signature|access_token)=)[^\s&#\"']+")


@overload
def redact(value: dict) -> dict: ...


@overload
def redact(value: str) -> str: ...


@overload
def redact(value: list | tuple) -> list: ...


@overload
def redact(value: object) -> object: ...


def redact(value):
    """Best-effort credential scrubbing at capture and export boundaries."""
    if isinstance(value, dict):
        return {str(k): "[redacted]" if re.search(r"(?i)password|passwd|token|secret|authorization|api.?key|cookie|nonce|x-fsne-control", str(k))
                else redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        value = _SECRET.sub(r"\1[redacted]", value)
        return _URL_SECRET.sub(lambda m: (m[1] or m[3]) + "[redacted]" + ("@" if m[1] else ""), value)
    return value


def now():
    return datetime.now(UTC).isoformat()


class _LogFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps(redact({"time": now(), "pid": os.getpid(), "level": record.levelname,
                                  "logger": record.name, "thread": record.threadName,
                                  "message": super().format(record)}), ensure_ascii=True)


def _platform_summary() -> str:
    """Fast OS version summary without importing platform (saves ~48 ms on Windows)."""
    if sys.platform == "win32":
        v = sys.getwindowsversion()
        return f"Windows-{v.major}.{v.minor}.{v.build}"
    if hasattr(os, "uname"):
        u = os.uname()
        return f"{u.sysname}-{u.release}-{u.machine}"
    return sys.platform


def start_logging(state_dir: Path):
    """Attach one rotating app log; caller removes/closes it on server exit."""
    from logging.handlers import RotatingFileHandler

    handler = RotatingFileHandler(state_dir / "diagnostics.jsonl", maxBytes=2 * 1024 * 1024,
                                  backupCount=3, encoding="utf-8")
    handler.setFormatter(_LogFormatter("%(message)s"))
    logging.getLogger().addHandler(handler)
    # Set only FSNE namespaces; unrelated libraries keep their existing levels.
    for namespace in ("server", "desktop", "fsne"):
        logging.getLogger(namespace).setLevel(logging.INFO)
    logging.getLogger(__name__).info("Backend starting: pid=%s Python=%s platform=%s", os.getpid(), sys.version, _platform_summary())
    return handler


def tail(path: Path):
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - LIMITS["log_bytes"]))
        content = stream.read(LIMITS["log_bytes"]).decode("utf-8", errors="replace")
    return {"path": str(path), "bytes": size, "truncated": size > LIMITS["log_bytes"], "text": content}


def folder(path: Path):
    try:
        result = {"path": str(path), "exists": path.exists(), "writable": os.access(path, os.W_OK)}
    except OSError as exc:
        return {"path": str(path), "error": str(exc)}
    ancestor = path
    while not ancestor.exists() and ancestor != ancestor.parent:
        ancestor = ancestor.parent
    result["disk"] = shutil.disk_usage(ancestor)._asdict()
    entries = []
    if path.is_dir():
        for entry in path.iterdir():
            if len(entries) >= LIMITS["files_per_folder"]:
                result["truncated"] = True
                break
            try:
                stat = entry.stat()
                entries.append({"name": entry.name, "directory": entry.is_dir(), "bytes": stat.st_size,
                                "modified_utc": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat()})
            except OSError as exc:
                entries.append({"name": entry.name, "error": str(exc)})
    result["entries"] = entries
    return result


def memory():
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load_percent", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in ("total_physical", "available_physical", "total_pagefile", "available_pagefile", "total_virtual", "available_virtual", "extended_virtual")]
        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            raise ctypes.WinError()
        return {name: getattr(status, name) for name, _ in status._fields_ if name != "length"}
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        return dict(line.split(":", 1) for line in meminfo.read_text().splitlines())
    return {"available": False, "reason": "No supported system memory API"}


class Diagnostics:
    def __init__(self):
        self.started_at = now()
        self.started = time.monotonic()
        self.events = deque(maxlen=LIMITS["events"])
        self.lock = threading.Lock()
        self.total = 0
        self.next_health_sample = 0.0
        self.export_lock = threading.Lock()

    def sample_health(self, store):
        """Cheap host/worker history once a minute, driven by the server loop."""
        current = time.monotonic()
        if current < self.next_health_sample:
            return
        self.next_health_sample = current + 60
        try:
            self.record("health", memory=memory(), cpu_seconds={"user": os.times().user, "system": os.times().system},
                        disk_free_bytes=shutil.disk_usage(store.dir).free,
                        worker_alive=store.worker.is_alive(), queue_size=store.jobs.qsize(),
                        process_run=store.process_run, thread_count=threading.active_count())
        except Exception as exc:  # noqa: BLE001 — A failed optional probe must not stop the server.
            self.record("health_error", error=f"{type(exc).__name__}: {exc}")

    def record(self, kind, **detail):
        event = redact({"time": now(), "kind": kind, **detail})
        with self.lock:
            self.total += 1
            self.events.append(event)
        logging.getLogger(__name__).info("%s", json.dumps(event))

    def copy_report(self, store, control, browser: dict) -> str:
        """Keep the file alive after copying; retain the ten newest exports."""
        from uuid import uuid4

        from desktop.clipboard import copy_file

        report = redact({"app": "FSNE", "schema_version": 1, "generated_at": now(), "server_available": True,
                         "server_error": None, "browser": browser, "server": self.report(store, control)})
        with self.export_lock:
            directory = control.config.state_dir / "diagnostic-exports"
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / ("fsne-log-" + datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%S") + "-" + uuid4().hex[:8] + ".json")
            try:
                path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
                copy_file(path)
            except OSError:
                with suppress(OSError):
                    path.unlink()
                raise
            # Never remove the file that the clipboard currently references,
            # including multiple exports made within the same clock second.
            # Clipboard success is independent of old-file cleanup.
            with suppress(OSError):
                previous = sorted((p for p in directory.glob("fsne-log-*.json") if p != path),
                                  key=lambda p: p.stat().st_mtime_ns, reverse=True)
                for old in previous[9:]:
                    with suppress(OSError):
                        old.unlink()
        return path.name

    def report(self, store, control=None) -> dict:
        import importlib.metadata
        import platform

        result = {"schema_version": 1, "generated_at": now(), "started_at": self.started_at,
                  "uptime_seconds": round(time.monotonic() - self.started, 2), "limits": LIMITS,
                  "collection_errors": {}, "scope": "FSNE and its host; no workbook contents, cookies, request bodies or arbitrary environment values"}

        def collect(name, callback):
            try:
                result[name] = callback()
            except Exception as exc:  # noqa: BLE001 — Preserve partial evidence when any collector fails.
                result["collection_errors"][name] = f"{type(exc).__name__}: {exc}"

        with self.lock:
            result["events"] = list(self.events)
            result["events_dropped"] = max(0, self.total - len(self.events))
        collect("machine", lambda: {"system": platform.system(), "release": platform.release(), "version": platform.version(),
                                     "architecture": platform.machine(), "processor": platform.processor(), "cpu_count": os.cpu_count(),
                                     "hostname": platform.node(), "timezone": time.tzname,
                                     "load_average": os.getloadavg() if hasattr(os, "getloadavg") else None})
        collect("memory", memory)
        collect("runtime", lambda: {"python": sys.version, "executable": sys.executable, "pid": os.getpid(),
                                     "parent_pid": os.getppid(), "cwd": str(Path.cwd()), "filesystem_encoding": sys.getfilesystemencoding(),
                                     "default_encoding": sys.getdefaultencoding(), "frozen": bool(getattr(sys, "frozen", False)),
                                     "dependencies": {name: importlib.metadata.version(name) for name in ("polars", "fastexcel", "openpyxl", "xlsxwriter")}})
        collect("configuration", lambda: {key: os.environ[key] for key in (
            "FSNE_RUNS_DIR", "FSNE_HISTORY_DIR", "FSNE_SETTINGS_PATH", "FSNE_CACHE_DIR", "POLARS_MAX_THREADS", "PYTHONUTF8", "PYTHONIOENCODING") if key in os.environ})
        collect("lifecycle", lambda: {"state": store.lifecycle.state(), "revision": store.lifecycle.revision(),
                                       "failure": asdict(store.lifecycle.failure()) if store.lifecycle.failure() else None,
                                       "operations": [asdict(op) for op in store.lifecycle.operations()]})
        collect("worker", lambda: {"alive": store.worker.is_alive(), "queue_size": store.jobs.qsize(),
                                    "process_run": store.process_run, "child_pid": getattr(store.process, "pid", None)})
        collect("threads", lambda: [{"name": t.name, "id": t.ident, "daemon": t.daemon,
                                      "stack": traceback.format_stack(frames[t.ident])[-20:] if t.ident in frames else []}
                                     for frames in [sys._current_frames()] for t in threading.enumerate()][:64])
        for name, path in (("runs_storage", store.dir), ("history_storage", store.history_dir), ("cache_storage", store.cache_dir)):
            collect(name, lambda path=path: folder(path))
        if control:
            config = control.config
            collect("app", lambda: {"build": control.build, "mode": config.mode, "checkout": str(config.checkout),
                                     "host": config.host, "port": config.port, "state_dir": str(config.state_dir),
                                     "page_ready": control.page_ready, "updating": control.started})
            collect("state_storage", lambda: folder(config.state_dir))
        logs = []
        remaining = LIMITS["log_files"]

        def add_log(path):
            nonlocal remaining
            if remaining <= 0 or not path.is_file():
                return
            remaining -= 1
            try:
                logs.append(tail(path))
            except OSError as exc:
                logs.append({"path": str(path), "error": str(exc)})

        def runs():
            metadata = sorted(store.dir.glob("RUN-*/meta.json"), reverse=True)
            selected = metadata[:LIMITS["runs"]]
            items = []
            for path in selected:
                try:
                    if path.stat().st_size > 256 * 1024:
                        raise ValueError("Run metadata exceeds diagnostic size limit")
                    meta = json.loads(path.read_text(encoding="utf-8"))
                    # Operational fields only; notes and user-entered workbook values stay out.
                    fields = ("id", "status", "step", "progress", "error", "created", "started", "finished", "report_date", "run_date", "fsne_month", "out_of_date", "archived")
                    items.append({key: meta[key] for key in fields if key in meta})
                except (OSError, ValueError) as exc:
                    items.append({"path": str(path), "error": str(exc)})
                add_log(path.parent / "log.txt")
            return {"total": len(metadata), "truncated": len(metadata) > len(selected), "items": items}

        if control:
            config = control.config
            for path in (config.state_dir / "diagnostics.jsonl", config.state_dir / "diagnostics.jsonl.1",
                         config.state_dir / "diagnostics.jsonl.2", config.state_dir / "diagnostics.jsonl.3", config.log_path, config.log_path.with_name("launcher.log")):
                add_log(path)
            collect("update_logs", lambda: [str(p) for p in sorted((config.state_dir / "updates").glob("update-*/*.log"), reverse=True)[:4]])
            for path in result.get("update_logs", []):
                add_log(Path(path))
        collect("runs", runs)
        result["logs"] = logs
        result["log_file_limit_reached"] = remaining == 0
        sanitized = redact(result)
        assert isinstance(sanitized, dict)
        return sanitized

"""Measure the current CLI server using isolated, empty storage on Linux.

This is proposal evidence, not a Windows wrapper benchmark. Run from this
worktree with its locked Python environment. No existing app process or user
storage is inspected. Each measured child is stopped before the next starts.
"""

from __future__ import annotations

import http.client
import json
import os
import selectors
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def one_sample() -> dict:
    with tempfile.TemporaryDirectory(prefix="fsne-wrapper-baseline-") as folder:
        scratch = Path(folder)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        env = {
            **os.environ,
            "FSNE_RUNS_DIR": str(scratch / "runs"),
            "FSNE_HISTORY_DIR": str(scratch / "history"),
            "FSNE_SETTINGS_PATH": str(scratch / "settings.json"),
            "POLARS_MAX_THREADS": "2",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        began = time.perf_counter()
        proc = subprocess.Popen(
            [sys.executable, "-B", "start.py", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            assert proc.stdout is not None
            with selectors.DefaultSelector() as ready:
                ready.register(proc.stdout, selectors.EVENT_READ)
                if not ready.select(timeout=20):
                    raise RuntimeError("Server did not announce startup within 20 seconds")
            announcement = proc.stdout.readline().strip()
            if not announcement.startswith(f"FSNE app on http://127.0.0.1:{port}/"):
                raise RuntimeError(f"Unexpected startup output: {announcement}")
            announced = time.perf_counter()
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                connection.request("GET", "/api/runs")
                response = connection.getresponse()
                assert response.status == 200 and json.loads(response.read()) == []
            finally:
                connection.close()
            api_ready = time.perf_counter()
            page_times = []
            html_size = None
            for _ in range(2):
                page_start = time.perf_counter()
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                try:
                    connection.request("GET", "/")
                    response = connection.getresponse()
                    body = response.read()
                    assert response.status == 200
                    assert b"<!DOCTYPE html>" in body or b"<!doctype html>" in body
                    html_size = len(body)
                finally:
                    connection.close()
                page_times.append(round((time.perf_counter() - page_start) * 1000, 3))
            status = Path(f"/proc/{proc.pid}/status").read_text()
            rss_kib = int(next(line for line in status.splitlines() if line.startswith("VmRSS:")).split()[1])
            return {
                "process_to_announcement_ms": round((announced - began) * 1000, 3),
                "process_to_empty_runs_response_ms": round((api_ready - began) * 1000, 3),
                "empty_workspace_get_ms": page_times,
                "empty_workspace_html_bytes": html_size,
                "server_rss_kib_after_empty_workspace": rss_kib,
            }
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()


def main() -> None:
    if not sys.platform.startswith("linux"):
        raise SystemExit("This evidence probe uses Linux selectors and /proc; run it on Linux only.")
    samples = [one_sample() for _ in range(5)]
    result = {
        "recorded_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "python": sys.version,
        "platform": sys.platform,
        "method": "Five sequential fresh CLI server processes; filesystem caches not flushed; no renderer; isolated empty runs/history/settings; POLARS_MAX_THREADS=2; no dependency provisioning or baseline history seeding.",
        "limitations": "Linux diagnostic baseline only. Not Windows, not native shell/WebView2 timings, not a cold boot, not a populated report or full first-install measurement.",
        "samples": samples,
        "median_process_to_empty_runs_response_ms": statistics.median(s["process_to_empty_runs_response_ms"] for s in samples),
        "median_server_rss_kib_after_empty_workspace": statistics.median(s["server_rss_kib_after_empty_workspace"] for s in samples),
    }
    target = Path(__file__).with_name("baseline-linux.json")
    target.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

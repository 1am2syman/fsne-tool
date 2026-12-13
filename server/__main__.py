"""Start the FSNE server, or its explicit desktop backend mode."""
from __future__ import annotations

import argparse
import errno
import faulthandler
import importlib
import json
import logging
import os
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import cast

from desktop import windows_shell
from desktop.contracts import ContractError, ErrorCode, Failure, LiveInstance
from desktop.control import connect, current_process_created, locate_force_target, serve
from desktop.instance import create_locks, enable_bytecode_cache, runtime_config
from desktop.processes import create_child_owner
from server.boot import BootState, UnifiedServer
from server.diagnostics import start_logging
from server.lifecycle import create_lifecycle
from server.updater import AppControl

ROOT = Path(__file__).resolve().parent.parent


def _prune_stale_caches(
    state_dir: Path,
    active_cache: Path | None,
    started_at: float,
    *,
    runs_dir: Path | None = None,
) -> None:
    """Best-effort cleanup of orphaned cache and wire staging dirs left by crashed runs."""
    try:
        active_resolved = active_cache.resolve() if active_cache is not None else None
    except OSError:
        active_resolved = active_cache
    candidates: list[Path] = []
    try:
        candidates.extend(state_dir.glob("backend-cache-*"))
    except OSError:
        pass
    if active_cache is not None:
        with suppress(OSError):
            candidates.extend((active_cache / "sample-wire").glob(".sample-wire-stage-*"))
            candidates.extend((active_cache / "classify-stage").glob(".classify-*"))
    if runs_dir is not None:
        with suppress(OSError):
            candidates.extend(runs_dir.glob("RUN-*/wire/.wire-stage-*"))
    for entry in candidates:
        try:
            if not entry.is_dir():
                continue
            if active_resolved is not None and entry.resolve() == active_resolved:
                continue
            if entry.stat().st_mtime >= started_at:
                continue
            shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            continue


def _listener(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.listen(socket.SOMAXCONN)
        return sock
    except OSError as exc:
        sock.close()
        if exc.errno in {errno.EADDRINUSE, errno.EACCES} or getattr(exc, "winerror", None) in {10048, 10013}:
            raise ContractError(
                "bind_conflict", f"FSNE cannot use {host}:{port}. Port {port} is in use or blocked. "
                "Close the program using it, or choose another port with --port."
            ) from exc
        raise
    except BaseException:
        sock.close()
        raise


def main(*, provision: bool = False) -> None:
    os.environ.setdefault("POLARS_MAX_THREADS", "2")
    try:
        if sys.stderr is not None:
            faulthandler.enable(all_threads=True)
    except (OSError, ValueError, RuntimeError):
        pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", action="store_true", help="run the private desktop backend")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--state-dir", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--open-browser", action="store_true", help="open the app in the default browser")
    args = parser.parse_args()
    if args.desktop and (args.host is not None or args.open_browser):
        parser.error("--host and --open-browser are server-mode options")
    if args.state_dir is not None and not args.state_dir.is_absolute():
        parser.error("--state-dir must be absolute")
    config = runtime_config(ROOT, "desktop" if args.desktop else "server", state_dir=args.state_dir,
                            host=args.host, port=args.port)
    enable_bytecode_cache(config.state_dir)
    locks = create_locks(config)
    lifecycle = create_lifecycle()
    owner = create_child_owner()
    maintenance = startup = control = listener = store = httpd = thread = None
    boot_state = BootState()
    boot_event = windows_shell.open_named_event(windows_shell.boot_event_name(config.install_id))
    ready_event = windows_shell.open_named_event(windows_shell.ready_event_name(config.install_id))
    if boot_event is not None:
        boot_event.reset()
    if ready_event is not None:
        ready_event.reset()
    cache_dir = None
    diagnostic_handler = None
    started_at = time.time()
    try:
        maintenance = locks.maintenance_shared(30)
        startup = locks.startup(30)
        target = locate_force_target(config)
        if target is not None:
            try:
                response = connect(config).request({"protocol": 1, "request_id": secrets.token_hex(16),
                                         "product_id": config.product_id, "install_id": config.install_id,
                                         "instance_nonce": "", "action": "status", "confirm_active": False}, timeout=5)
            finally:
                target.close()
            print(f"FSNE is already running: {response.get('endpoint') or 'starting'}", file=sys.stderr, flush=True)
            raise SystemExit(75)
        config.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            diagnostic_handler = start_logging(config.state_dir)
        except OSError as exc:
            print(f"FSNE diagnostic logging unavailable: {exc}", file=sys.stderr, flush=True)
        cache_dir = Path(tempfile.mkdtemp(prefix="backend-cache-", dir=config.state_dir))
        os.environ["FSNE_CACHE_DIR"] = str(cache_dir / "parsed")
        instance = LiveInstance(os.getpid(), current_process_created(), secrets.token_hex(32), None)
        control = serve(config, lifecycle, instance)
        control.start()
        # Bind first and start the single unified HTTP server immediately, so the window
        # opens on the loading animation at the real URL without a later stop/restart gap.
        listener = _listener(config.host, config.port)
        httpd = UnifiedServer(listener, boot_state, host=config.host)
        listener = None
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, name="fsne-http")
        thread.start()
        if not httpd.serving.wait(5) or not thread.is_alive():
            raise RuntimeError("HTTP serving loop failed to start")
        if boot_event is not None:
            boot_event.signal()
        control.set_progress("Preparing dependencies")
        boot_state.set_progress("Preparing")
        if provision:
            from start import ensure_packages
            with locks.provisioning(30):
                packages = ensure_packages(child_owner=owner, cancel_event=lifecycle.cancel_event)
            if str(packages) not in sys.path:
                sys.path.insert(0, str(packages))
            sys.path_importer_cache.clear()
            importlib.invalidate_caches()
        if lifecycle.cancel_event.is_set():
            raise InterruptedError("Startup cancelled")
        control.set_progress("Opening listener and storage")
        boot_state.set_progress("Opening your data")
        from server.app import make_handler
        from server.runs import Store, default_history_dir, default_runs_dir

        if lifecycle.cancel_event.is_set():
            raise InterruptedError("Startup cancelled")
        try:
            store = Store(lifecycle=lifecycle, child_owner=owner, cache_dir=cache_dir)
        except ContractError as exc:
            if exc.code != "lease_conflict":
                raise
            raise ContractError(
                "lease_conflict", f"FSNE storage is in use. Runs folder: {default_runs_dir()}; "
                f"history folder: {default_history_dir()}. Quit the other FSNE instance using these folders, "
                "or choose different storage folders.", config.log_path,
            ) from exc
        port = httpd.server_port
        handler_cls, diagnostics = make_handler(store, boot=boot_state)
        app_control = AppControl(replace(config, port=port), lifecycle, instance.nonce, store.dir, store.history_dir)
        httpd.attach_app(handler_cls, diagnostics=diagnostics, app_control=app_control, store=store)
        control.set_endpoint(f"http://{config.host}:{port}/fsne/")
        lifecycle.ready()
        boot_state.set_ready()
        if ready_event is not None:
            ready_event.signal()
        control.set_progress("Ready")
        startup.close()
        startup = None
        threading.Thread(
            target=_prune_stale_caches,
            args=(config.state_dir, cache_dir, started_at),
            kwargs={"runs_dir": store.dir},
            name="fsne-prune-cache",
            daemon=True,
        ).start()
        print(f"FSNE app on http://{config.host}:{port}/  (runs in {store.dir}, history in {store.history_dir})", flush=True)
        if args.open_browser:
            import webbrowser

            webbrowser.open(f"http://{config.host}:{port}/")
        while not lifecycle.cancel_event.wait(0.2):
            if not thread.is_alive():
                lifecycle.request_stop(confirm_active=True)
    except KeyboardInterrupt:
        lifecycle.request_stop(confirm_active=True)
    except SystemExit:
        raise
    except InterruptedError:
        if lifecycle.state() != "stopping":
            raise
    except Exception as exc:
        failure = Failure(cast(ErrorCode, exc.code) if isinstance(exc, ContractError) else "startup_failed", str(exc), config.log_path)
        if lifecycle.state() == "starting":
            lifecycle.fail_startup(failure)
        logging.getLogger(__name__).exception("FSNE startup failed")
        if httpd is not None and httpd.store is None:
            # Let an open loading page read the reason before the port closes.
            boot_state.fail(failure.message)
            time.sleep(1.0)
        print(f"FSNE startup failed: {exc}", file=sys.stderr, flush=True)
        if isinstance(exc, ContractError):
            # The launcher may observe process exit before reading the failed status.
            print("FSNE_STARTUP_FAILURE " + json.dumps({"code": failure.code, "message": failure.message}),
                  file=sys.stderr, flush=True)
            raise SystemExit(1) from None
        raise
    finally:
        if lifecycle.state() in ("starting", "ready"):
            lifecycle.request_stop(confirm_active=True)
        boot_state.close()
        if ready_event is not None:
            ready_event.reset()
            ready_event.close()
        if boot_event is not None:
            boot_event.reset()
            boot_event.close()
        if httpd is not None:
            if thread is not None and thread.is_alive() and httpd.serving.is_set():
                httpd.shutdown()
                thread.join()
            httpd.interrupt_connections()
            httpd.server_close()
        if listener is not None:
            listener.close()
        if store is not None:
            store.close()
        if httpd is not None and httpd.app_control is not None:
            try:
                httpd.app_control.close_window()
            except OSError as exc:
                print(f"FSNE window could not be closed: {exc}", file=sys.stderr)
        owner.close()
        if cache_dir is not None:
            shutil.rmtree(cache_dir, ignore_errors=True)
        if lifecycle.state() == "stopping" and lifecycle.wait_drained(None):
            lifecycle.stopped()
        if startup is not None:
            startup.close()
        if maintenance is not None:
            maintenance.close()
        if control is not None:
            control.close()
        if diagnostic_handler is not None:
            logging.getLogger("server").info("Backend stopped")
            logging.getLogger().removeHandler(diagnostic_handler)
            diagnostic_handler.close()


if __name__ == "__main__":
    main()

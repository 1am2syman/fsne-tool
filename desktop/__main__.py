"""Windows desktop entry; no application or dependency provisioning imports."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    # Direct pythonw execution must work independently of the caller's directory.
    checkout = str(Path(__file__).resolve().parent.parent)
    if checkout not in sys.path:
        sys.path.insert(0, checkout)

    import traceback

    from desktop.contracts import ContractError
    from desktop.instance import enable_bytecode_cache, runtime_config

    parser = argparse.ArgumentParser(description="Open or quit FSNE desktop")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--quit", action="store_true")
    action.add_argument("--status", action="store_true")
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    config = None
    try:
        if args.state_dir is not None and not args.state_dir.is_absolute():
            raise ContractError("invalid_request", "Test state directory must be an absolute path.")
        config = runtime_config(Path(__file__).resolve().parent.parent, "desktop", state_dir=args.state_dir, port=args.port)
        enable_bytecode_cache(config.state_dir)
        from desktop import windows_shell
        from desktop.launcher import (
            _log,
            launcher_log_path,
            open_app,
            quit_app,
            show_status,
        )

        if args.quit:
            quit_app(config)
        elif args.status:
            show_status(config)
        else:
            open_app(config)
        return 0
    except ContractError as exc:
        from desktop import windows_shell
        from desktop.launcher import _log, launcher_log_path

        detail = f"\n\nLog: {exc.log_path}" if exc.log_path else ""
        if config is not None:
            _log(config, f"Launcher error ({exc.code}): {exc}")
            detail += f"\nLauncher log: {launcher_log_path(config)}"
        windows_shell.message(f"{exc}{detail}", title="FSNE")
        return 1
    except OSError as exc:
        from desktop import windows_shell
        from desktop.launcher import _log, launcher_log_path

        detail = ""
        if config is not None:
            _log(config, f"Launcher OS error: {exc}")
            detail = f"\n\nLauncher log: {launcher_log_path(config)}"
        windows_shell.message(f"FSNE could not complete the request: {exc}{detail}", title="FSNE")
        return 1
    except Exception as exc:  # noqa: BLE001 - pythonw has no console; surface unexpected errors.
        from desktop import windows_shell
        from desktop.launcher import _log, launcher_log_path

        detail = ""
        if config is not None:
            _log(config, f"Unhandled launcher error:\n{traceback.format_exc()}")
            detail = f"\n\nLauncher log: {launcher_log_path(config)}"
        windows_shell.message(f"FSNE encountered an unexpected error: {exc}{detail}", title="FSNE")
        return 1


if __name__ == "__main__":
    sys.exit(main())

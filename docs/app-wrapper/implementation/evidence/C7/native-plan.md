# C7 native Windows validation plan and operator actions

Status: **updated after `C7-review-1.md` (`H1`, `H2`, `M1`–`M4`, `L1`–`L7`)**. Runs strictly inside `%LOCALAPPDATA%\Temp\fsne-wrapper-validation\C7`.

## Key isolation & fidelity rules

- **H1 (name-agnostic repair):** `desktop/registration.py::repair_shortcuts(config, spec)` scans Desktop, Start Menu Programs, and `User Pinned\TaskBar` by content (`is_owned_link`), so `FSNE C7 Test.lnk` is repaired directly by the real C6 launcher handoff without colliding with any production `FSNE.lnk`.
- **H2 (data isolation):** `native-c7-probes.py` sets `FSNE_RUNS_DIR`, `FSNE_HISTORY_DIR`, `FSNE_SETTINGS_PATH`, and `FSNE_CACHE_DIR` in `os.environ` **before** `os.startfile`, so shell-launched backends inherit sandbox data roots and never touch live `Documents\FSNE`.
- **Pin-click data-root note (owner/parent decision):** Taskbar pin clicks inherit Explorer's user environment (not the probe's `os.environ`). Because Windows 10 has no programmatic Shell pin verb, `--with-pin` is opt-in. Before any manual pin-click test, parent/owner must choose one of: (1) explicit authorization against live `Documents\FSNE` with real FSNE closed and before/after fingerprints; (2) temporary `HKCU\Environment` override + `WM_SETTINGCHANGE` with guaranteed restore; or (3) leaving pin-restart OPEN as an untested/owner-manual item.
- **L1 (CRLF `.bat` fidelity):** The probe clones `FSNE C7 checkout Ω` from a local bare remote with `.gitattributes`, verifying CRLF line endings on `update.bat`.
- **Viewport scope:** Any UI/taskbar crops use only `1920x1080` or `1280x720` laptop screens, cropped to the taskbar before copying into the repo.

## Command & dialog-watcher protocol

```powershell
& "$base\checkout\runtime\windows-x64\python.exe" -B "$base\native-c7-probes.py" --checkout "$base\checkout" --sandbox "$base"
```

Scope watcher strictly to `#32770` `"FSNE"` dialogs whose owning process command line references `Temp\fsne-wrapper-validation\C7` (default Yes/No -> No `7`):
- Info `"FSNE"` dialogs (cold startup, Quit exited, `race-b-launcher-started` maintenance-locked error, `offline-cache-launcher-started`, `dep-rollback-launcher-started`): **`WM_CLOSE`**.
- `stopping-quit-confirm-started` (exact PID ONLY): (a) Yes/No active-work -> **Yes (`6`)**; (b) info `"FSNE has exited."` -> **`WM_CLOSE`**.

## On mid-run abort (L7)

`finally:` removes only verified-owned test shortcuts and lists newly observed Edge HWNDs. It never kills processes or closes Edge windows: on an unexpected exception, run `--quit` on any still-running test backend and close only visually verified test Edge windows.

# C8 G1 Prep — Linux Reverification of C0–C7 Gates

- **Date:** 2026-11-30
- **Worktree:** `/home/acer_vps/.herdr/worktrees/fsne-tool/worktree-app-wrapper`
- **Base commit:** `8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18` (joined uncommitted C0–C7 worktree; read-only verification — no production source modified)
- **Environment:** Linux (`x86_64`), Python `3.11.16`, `ruff 0.17.6`, `pyright 1.1.414`, `POLARS_MAX_THREADS=2`, `UV_NO_SYNC=1`, `PYTHONDONTWRITEBYTECODE=1`

---

## 1. Per-Gate Linux `CHECK` Commands (`leaf-C0.md`..`leaf-C7.md`)

All 9 explicit `CHECK` commands defined in `docs/app-wrapper/implementation/gates/leaf-C0.md` through `leaf-C7.md` — plus C6's `portable_checks.py` referenced by `C6:G3` — were re-executed on the current joined worktree.

| Gate | Command | Exit | Duration | Counts (Total / Ran / Skipped) | Result |
| --- | --- | ---: | ---: | --- | --- |
| `C0:G2` | `uv run --frozen python -c "import sys; import desktop.contracts; assert not any(n == 'server' or n.startswith('server.') or n == 'polars' for n in sys.modules); print('STDLIB_CONTRACT_OK')"` | `0` | `<1s` | `STDLIB_CONTRACT_OK` | **PASS** |
| `C2:G1` | `uv run --frozen python -m unittest discover -s tests -p test_desktop_processes.py` | `0` | `7.514s` | `34 / 14 / 20` (Windows skips) | **PASS** |
| `C3:G1` | `uv run --frozen python -m unittest discover -s tests -p test_storage_ownership.py` | `0` | `0.358s` | `17 / 14 / 3` (Windows skips) | **PASS** |
| `C4:G1` | `uv run --frozen python -m unittest tests.test_desktop_lifecycle -v` | `0` | `2.981s` | `23 / 21 / 2` (Windows skips) | **PASS** |
| `C5:G1` | `uv run --frozen python -m unittest discover -s tests -p test_server.py` | `0` | `5.721s` | `22 / 22 / 0` | **PASS** |
| `C5:G2` | `uv run --frozen python -m unittest discover -s tests -p test_storage_api.py` | `0` | `2.055s` | `10 / 10 / 0` | **PASS** |
| `C5:G3` | `uv run --frozen python -m unittest discover -s tests -p test_action_plans.py` | `0` | `0.151s` | `4 / 4 / 0` | **PASS** |
| `C5:G4` | `uv run --frozen python -m unittest discover -s tests -p test_runtime.py` | `0` | `0.665s` | `7 / 6 / 1` (Windows skip) | **PASS** |
| `C6:G3` (portable) | `uv run --frozen python -m unittest discover -s docs/app-wrapper/implementation/evidence/C6 -p portable_checks.py` | `0` | `0.339s` | `29 / 29 / 0` | **PASS** |
| `C7:G1` | `uv run --frozen python -m unittest discover -s tests -p test_launcher_storage.py` | `0` | `0.210s` | `18 / 18 / 0` | **PASS** |

### Linux Test Summary
- **Explicit `CHECK` commands:** `9 / 9 PASS` (`10 / 10 PASS` including `C6:G3` `portable_checks.py`).
- **Aggregate unittest counts:** `164` total tests, `138` executed on Linux, `26` platform/Windows skips, **`0` failures, `0` errors**.
- **Warnings observed (non-failing):** Polars `FutureWarning: from_arrow(<ArrowStreamExportable>)` in `src/saved_reports.py:42`, `server/action_plans.py:70`, `tests/test_server.py:169`, `tests/test_action_plans.py:149`.

---

## 2. Static Analysis (`ruff` + `pyright` Linux & Windows)

Scope: all 26 C0–C7 Python source and test files (`desktop/*.py`, `start.py`, `server/lifecycle.py`, `server/ownership.py`, `server/__main__.py`, `server/app.py`, `server/runs.py`, `server/action_plans.py`, `server/storage.py`, `tests/test_desktop_processes.py`, `tests/test_storage_ownership.py`, `tests/test_desktop_lifecycle.py`, `tests/test_server.py`, `tests/test_storage_api.py`, `tests/test_action_plans.py`, `tests/test_runtime.py`, `tests/test_launcher_storage.py`).

### `ruff check` (`ruff 0.17.6`)
- **Exit:** `1` (`19` findings, `0` syntax/name/import/bugbear `E`/`F`/`B`/`W` errors).
- **C5, C6, C7 files:** `0` findings across `desktop/__main__.py`, `desktop/launcher.py`, `desktop/browser.py`, `desktop/windows_shell.py`, `desktop/registration.py`, `start.py`, `server/__main__.py`, `server/app.py`, `server/runs.py`, `server/action_plans.py`, `server/storage.py`, `tests/test_server.py`, `tests/test_storage_api.py`, `tests/test_action_plans.py`, `tests/test_runtime.py`, `tests/test_launcher_storage.py`.
- **Pre-existing stylistic findings in frozen C0/C2/C3/C4 files (19 total):**
  - `PYI034` (`__enter__` returning class name instead of `Self`, 7): `desktop/contracts.py:95,162,168`, `server/lifecycle.py:49`, `server/ownership.py:263,379,488`.
  - `BLE001` (broad `except Exception`/`BaseException`, 6): `desktop/processes.py:253`, `server/ownership.py:201,248`, `tests/test_desktop_processes.py:125,281,337`.
  - `TRY004` (`ValueError` vs `TypeError`, 2): `desktop/control.py:65`, `desktop/windows_pipe.py:316`.
  - `SIM103` (return condition directly, 1): `desktop/instance.py:20`.
  - `RUF059` (unused unpacked variable `image`, 1): `desktop/windows_pipe.py:764`.
  - `PLR0402` (import alias, 1): `tests/test_desktop_lifecycle.py:484`.
  - `PLW1510` (`subprocess.run` without explicit `check`, 1): `tests/test_storage_ownership.py:129`.

### `pyright --pythonplatform Linux` (`pyright 1.1.414`)
- **Exit:** `1` (`24` errors, `0` warnings).
- **Production files:** `14` errors, **all** in `desktop/windows_jobs.py` (Windows-only `ctypes.WinDLL`, `ctypes.WinError`, `ctypes.get_last_error`, `msvcrt.get_osfhandle` checked under `--pythonplatform Linux`; `0` errors under `--pythonplatform Windows`). All other 17 production files: **`0` errors**.
- **Test files:** `10` errors — `7` in `tests/test_desktop_processes.py` (`_job` on `_PosixProcess`/`None` and `.strip` on `Optional[str]` at lines 266, 269, 280, 410, 415, 420) and `3` in `tests/test_server.py` (`reportOptionalSubscript` at lines 231, 241, 272).

### `pyright --pythonplatform Windows` (`pyright 1.1.414`)
- **Exit:** `1` (`11` errors, `0` warnings).
- **Production files:** `4` errors, **all** in `desktop/processes.py` (POSIX-only `os.killpg` and `signal.SIGKILL` at lines 80, 111, 114 checked under `--pythonplatform Windows`; `0` errors under `--pythonplatform Linux`). `desktop/windows_jobs.py` and all other 16 production files: **`0` errors**.
- **Test files:** `7` errors — `4` in `tests/test_desktop_processes.py` (lines 280, 410, 415, 420) and `3` in `tests/test_server.py` (lines 231, 241, 272).

---

## 3. Gates Requiring Native / Windows Proof (or Non-CHECK Evidence)

| Gate | Gate Status in `leaf-C*.md` | Native / Non-CHECK Evidence File(s) | Notes / Open Carry-Forward |
| --- | --- | --- | --- |
| `C0:G1` | `[x]` Interface accepted | `docs/app-wrapper/implementation/contract.md`, `docs/app-wrapper/implementation/evidence/C0/delivery.md`, `.unlazy/fsne-browser/reviews/C0-review-final-2.md` (+ v1.1–v1.4 amendment reviews) | Interface acceptance only; native behavior certified by C1–C8. |
| `C1:G1` | `[x]` Mechanism verified | `docs/app-wrapper/implementation/evidence/C1/followup.md` (+ `reviews/C1-followup-review.md`) | Win10 19045 / Edge 158 mechanism spike only; continuous no-flash carried to C6/C8. |
| `C1:G2` | `[x]` Mechanism verified | `docs/app-wrapper/implementation/evidence/C1/followup.md` | Existing-pin repair and real Norm coexistence carried to C7/C8 (`C8:G4`). |
| `C1:G3` | `[x]` Mechanism verified | `docs/app-wrapper/implementation/evidence/C1/followup.md` | Provisional GO accepted; crop `cleanup.png` before any commit. |
| `C2:G2` | `[x]` Helper verified | `docs/app-wrapper/implementation/evidence/C2/native-unittest-review2.txt`, `docs/app-wrapper/implementation/evidence/C8/parent-C2-owner-death-output.txt`, `docs/app-wrapper/implementation/evidence/C8/parent-C2-death-ready.json`, `docs/app-wrapper/implementation/evidence/C8/parent-C2-owner-death.ps1` | Helper-level on Win10 19045 Python 3.14.10; application callsites covered in C5/C8. |
| `C2:G3` | `[x]` Helper verified | `docs/app-wrapper/implementation/evidence/C2/review2-native.md`, `docs/app-wrapper/implementation/evidence/C2/no-flash-transcript-final.txt`, `docs/app-wrapper/implementation/evidence/C8/parent-C2-native.md`, `docs/app-wrapper/implementation/evidence/C8/parent-C2-no-flash-results.json` | ConsoleWindowClass-only helper probe; full app callsites in C5/C8. |
| `C3:G2` | `[x]` Helper verified | `docs/app-wrapper/implementation/evidence/C3/final-native-output.txt`, `docs/app-wrapper/implementation/evidence/C3/unicode-native-transcript.txt`, `docs/app-wrapper/implementation/evidence/C3/native-extra-transcript.txt` | Redirected Documents accepted as documented untested limit; multi-port real backends in C5/C8. |
| `C3:G3` | `[x]` Helper verified | `docs/app-wrapper/implementation/evidence/C3/final-native-output.txt` (+ `reviews/C3-review-3.md`) | Helper-level rollback/inverse/transfer; Store wiring in C5/C8. |
| `C4:G2a` | `[x]` Helper verified | `docs/app-wrapper/implementation/evidence/C4/native-transcript-post-R2-1.txt`, `docs/app-wrapper/implementation/evidence/C4/native-transcript-final-verified.txt`, `docs/app-wrapper/implementation/evidence/C8/parent-C4-native.md` | Single-host Windows control verified post-R2-1 (`23 tests OK, 12 Linux skips`). |
| `C4:G2b` | **`[ ]` OPEN (NOT PROVEN)** | *(None — carried forward to `C8:G6`)* | Genuine different-user/logon/session, independent remote client, and actual sign-out/sign-in persistence remain **OPEN / UNMET** per `reviews/C4-dependency-amendment-review.md`. |
| `C4:G3` | `[x]` Helper verified | `docs/app-wrapper/implementation/evidence/C4/native-transcript-post-R2-1.txt`, `docs/app-wrapper/implementation/evidence/C4/handoff.md`, `docs/app-wrapper/implementation/evidence/C8/parent-C4-native.md` | Native process-death lock release, suspended-backend timeouts, retained-handle force, and `force_refused`. |
| `C5:G5` | `[x]` Backend verified | `docs/app-wrapper/implementation/evidence/C8/parent-C5-native-fixes-run6.md`, `docs/app-wrapper/implementation/evidence/C8/parent-C5-native-final-run5.md`, `docs/app-wrapper/implementation/evidence/C8/parent-C5-native-lifecycle-run4.md`, `docs/app-wrapper/implementation/evidence/C8/parent-C5-native-focused-run3.md` | Backend scope PASS-qualified (`reviews/C5-review-1.md` R1-1); hidden launch/browser survival in C6/C8. |
| `C5:G6` | `[x]` Verified (Linux live + proxy) | `docs/app-wrapper/implementation/evidence/C5/portable-verification.md`, `docs/app-wrapper/implementation/evidence/C5/check-routes.py`, `docs/app-wrapper/implementation/evidence/C5/check-browser.mjs` | Joined `/fsne/`, legacy root, external proxy mount, and Chromium navigation verified; Windows joined proxy recheck is in `C8:G3`. |
| `C6:G1` | `[x]` Verified | `docs/app-wrapper/implementation/evidence/C8/parent-C6-postfix-native-r7.md`, `docs/app-wrapper/implementation/evidence/C8/parent-C6-focused-native.md` | Real C5 backend cold/warm/quit, zero forbidden warm imports, maintenance-lock exclusion. |
| `C6:G2` | `[x]` Verified (C6 scope) | `docs/app-wrapper/implementation/evidence/C8/parent-C6-active-browser-native.md`, `docs/app-wrapper/implementation/evidence/C8/parent-C6-postfix-native-r7.md`, `docs/app-wrapper/implementation/evidence/C6/relaunch-property-probe.md` | Real generated-report title, real policy-blocked Edge, and real Norm coexistence carried to `C8:G2`/`C8:G4`. |
| `C6:G3` | `[x]` Verified | `docs/app-wrapper/implementation/evidence/C8/parent-C6-postfix-native-r7.md`, `docs/app-wrapper/implementation/evidence/C8/parent-C6-starting-force-native.md`, `docs/app-wrapper/implementation/evidence/C6/portable_checks.py` | Idle/active/STARTING Quit and stalled force No/Yes/mismatch verified; documented limits carried to README/`C8:G5`. |
| `C7:G2` | **`[ ]` PARTIAL (OPEN pin)** | `docs/app-wrapper/implementation/evidence/C8/parent-C7-native.md` | Registration/readback/repeat/C6 repair handoff/unregister x2/spaced Unicode checkout verified in run10; **taskbar launcher-pin restart & pinned-copy repair UNVERIFIED** (no Shell pin verb on Win10) and transferred to `C8:G4`. |
| `C7:G3` | `[x]` Verified | `docs/app-wrapper/implementation/evidence/C8/parent-C7-native.md` | Run10 pure `cmd.exe` + `git` updater verified (zero PowerShell): Race A/B, ambiguous/image-in-use/STARTING/STOPPING refusals, reset barrier, disposable update + stash contents, offline cache launch, offline dep-change rollback. |

---

## 4. Leaf Gate Rollup (`C0`–`C7`)

- **Total leaf gates (`C0`–`C7`):** `22`
- **Marked `[x]` (verified / qualified-verified):** `20` (`C0:G1–G2`, `C1:G1–G3`, `C2:G1–G3`, `C3:G1–G3`, `C4:G1,G2a,G3`, `C5:G1–G6`, `C6:G1–G3`, `C7:G1,G3`)
- **Open `[ ]` (unmet / partial, carried forward to C8):** `2`
  - `C4:G2b` -> `C8:G6` (cross-user/logon/session, independent remote client, sign-out/sign-in persistence)
  - `C7:G2` (partial) -> `C8:G4` (manual user taskbar-pin restart after Quit + pinned-copy repair)
- **Linux `CHECK` regressions on joined worktree:** **`0`** (all 9 gate `CHECK` commands + `C6:G3` `portable_checks.py` passed with `0` failures).

# C8 review closure preparation for parent t19y

Probe follow-up: see `c8-probe-fix2-handoff.md`. Current probe SHA is `0217fddccab79ca23410a1bdf110c4a7ec1987a4ed7c7a39d2c69f2c3773d3d4`; it fixes G1 sandbox setup, watcher accounting and long-command backend classification and adds pre-assertion diagnostics. The application bundle, manifest and watcher below remain unchanged. The older probe identity/results below describe the original preparation.

Prepared solo in `worktree-app-wrapper`. No Windows execution, subagents, commits, pushes, merges, or frozen C0–C4 source edits. This is a source/probe handoff, not a release verdict. Parent retains the native slot and C8 release gates.

## Frozen artifacts

All paths below are in `docs/app-wrapper/implementation/evidence/C8/`. Each current artifact also has a full-SHA-named archive beside it. Previous zip/manifest identities were preserved before replacement.

| Artifact | SHA-256 |
|---|---|
| `native-source.zip` (147 members) | `d777bae326471a6dc39ee5a99c408d964a413b6537c0590267d7a30573fa6243` |
| `native-manifest.json` | `2b0df7b6b77442d23df802ea4fdf2fe30afdd648767d68a7f850d119fff718ef` |
| `native-c8-probes.py` | `05e1ad2521605c567e5296632f7539d691da7630423393592c9d3fffd176d24b` |
| `c8-watch.ps1` (validation only; outside application bundle) | `ee3f4691ce0e60e48485f8250ad5fbda7071cbb53dc916251e64dca74369c816` |

Git HEAD remains `8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18`; this is a dirty joined worktree. `c8-fix-source-identity.json` records the worktree state and hashes of this worker's changed files. The manifest is the exact runtime-source identity; a later change to any member needs a new bundle/probe pin and affected verification.

## Changes

- **O1:** `install_rebuild_barrier` wraps the real `ActionPlanCycle.rebuild`. After its private snapshot writes, the first real rebuild command is wrapped in an owned child that records its PID and waits. The product child owner receives the genuine operation cancellation event. R1 is accepted before arming. Both Quit and disconnect assert a non-null unchanged revision, equal SHA maps for `data.json`, all history/output files, no `tmp*` stage directories, dead child, non-200 accept outcome, and a subsequent successful accept with a different revision. Native Quit restarts the actual backend; the portable oracle swaps its drained lifecycle fixture only.
- **O2:** 3.8 now invokes real `desktop/__main__.py --quit` twice on a stalled backend. No first force -> backend and owned child remain alive. Yes second force -> only the launcher terminates through its verified retained handle. The probe only waits. It requires No/Yes dialog records, product force log lines, child death and unchanged accepted-data fingerprints. The fixture contains an earlier accepted run copied from this task's completed 3.6 run. The separate 3.7 crash case still deliberately terminates its validated backend and now also preserves an earlier accepted run/history.
- **O3:** 3.1 runs four concurrent real launcher entries using shortcut argv, counts the final unique Edge HWND set, records four launcher opens, each launcher rc, a single backend/listener and repair-log excerpts. It reports whether 0x80070020 was actually observed. Historical evidence contained four opens/four HWNDs and a nonfatal Start Menu sharing violation; the old two-window claim was removed from `parent-C8-native.md`. The bundle also includes the parent's current shortcut-repair retry change; this worker did not edit registration.
- **O4:** 2.4 polls `IsWindow` until false, then requires the run still running and the same real pipeline child alive by PID+creation, before waiting for `ok`. The Windows identity helper now declares handle prototypes and checks live process state using `WaitForSingleObject`.
- **O5:** 2.5 measures launch-to-new-HWND and launch-to-observed-caption, records GetWindowText and `/api/context` run ID, and requires a nontrivial FSNE caption plus the expected run and unchanged backend identity. It does not report `os.startfile` return as reopen time. These observations still need the parent's visual report screenshot.
- **O6/O8:** Every mode archives its exact probe/watcher by full SHA beside results and writes `probe-identity.json`. Dialog logs are per-run, with PID/creation, launcher command line, step label, caption, UIA text or its unreadability limit, Win32 child/button ids/classes/text and the actual PostMessage result. 3.2/3.3 fingerprint both A and B/foreign runs and history roots before/after; 3.2 proves its foreign listener still accepts connections. Unrelated Edge HWNDs are checked after every G3 case. 3.5 additionally compares its entire run directory to catch partial files; it remains a held-chunk/disconnect check, not a trickled-throttle benchmark.
- **O7:** 2.12 and 2.13 record settlement commit and history Git status before/after restart. Source inspection confirms `Store._recover_interrupted` has no pending-settlement-commit reconcile. The probe records the actual state and reason rather than asserting a reconcile that does not exist. Historical pending state and HTTP disconnect are now explicit in the parent evidence note and native plan. No new reconciliation behavior was added.
- **P1:** `server/__main__.py` wraps address-in-use/access bind errors (including Windows 10048/10013) as `bind_conflict` with host/port/remedy. It preserves `lease_conflict` and names both data folders plus the instruction to quit the other instance. Structured terminal startup-log records preserve codes and untruncated messages when the launcher sees process exit before failed status. `desktop/launcher.py` decodes these in the same error path used by the native dialog. Portable tests cover actual bind/root conflicts and the fast-exit dialog path, plus simulated Windows bind errors.
- **P2:** `server/app.py` catches broken-pipe/reset/aborted errors around `handle_one_request`, including header/keep-alive reads outside dispatch, and logs one informational line without traceback. Upload dispatch also logs one line. Tests inject all three errors during an upload and the next request read, assert no response retry, unchanged metadata and no stages.
- **G1/P3:** Bundle includes the missing lifecycle/process/storage suites and referenced C2/C3/C4 native probe sources. `--g1-unit` uses the bundled Python, writes per-suite counts/skips/failures/logs, runs additional leaf checks, and refuses skipped required Windows tests. `desktop/spike/c1_shell.ps1` and `c1_probe.py` remain untracked and untouched, explicitly excluded from this bundle; keep them out of the release payload. Validation PowerShell under evidence is not an application dependency.

Worker-edited production/test paths: `server/__main__.py`, `server/app.py`, `desktop/launcher.py`, `tests/test_server.py`. Worker-edited evidence paths: `native-c8-probes.py`, `prepare-native.py`, new `c8-watch.ps1`, `native-plan-C8.md`, `parent-C8-native.md`, plus generated archives/manifest, source identity and verification artifacts. Task ledger/scripts live under `.unlazy/fsne-browser/c8-fix-*` and `check-c8-fix.sh`. No UI files changed.

## Linux verification

Ran the three runnable preparation gates through `gate-check.mjs --approve --reverify`, using `/bin/sh` in this worktree with a task-owned temporary approval directory. All three commands exited 0 and matched their expectations. The aggregate checker initially exited 1 only because the manual parent-handoff gate was pending, which is recorded in `c8-fix-linux-gates.log`.

- `POLARS_MAX_THREADS=2 UV_NO_SYNC=1 uv run --frozen python -m unittest tests.test_server tests.test_action_plans tests.test_runtime tests.test_launcher_storage -v`: **54 tests, OK, one expected Windows-interpreter execution skip**. The server suite itself has 25 tests. Existing Polars FutureWarnings remain.
- `native-c8-probes.py --dry-run-portable`: **PASS, 24 recorded events**. Full-SHA probe and watcher archives, source pins and detailed hash/revision/outcome evidence are in `c8-fix-portable/`. Both cancellation modes reaped children, removed stages and preserved accepted hashes/revisions; disconnect produced RemoteDisconnected, Quit produced HTTP 503; both later accepts succeeded.
- Ruff: **all checks passed** on the four changed production/test files plus both Python evidence scripts. Pyright targeting **Linux and Windows: 0 errors, 0 warnings** on the same set. These Windows-target results are static analysis on Linux, not native execution.
- Byte verification: all **147** zip members match both manifest and current worktree, required suites are present, no `desktop/spike/` member, and probe pins match zip/manifest. `C8_BUNDLE_IDENTITY_AND_CHECKS_PASS` was emitted only after these assertions.
- The active LSP probe could not obtain primary Python diagnostics. The explicit Ruff/Pyright runs above supply the language checks; generic auxiliary ast-grep findings on existing probe JSON parsing/nested callbacks are not native or language-server proof.

## Parent Windows execution

Use a fresh task-owned subdirectory of `%LOCALAPPDATA%\Temp\fsne-wrapper-validation\C8` (do not overwrite the historical run folders). Copy the four frozen artifacts above, extract the bundle into a fresh checkout, and provision/copy the already authorized official runtime and matching `.fsne-packages` there with pristine `_pth`, following the previous C8 procedure. Do not alter live Documents data or reuse live FSNE state. Keep all paths inside C8. The source zip intentionally does not vendor the interpreter/package binaries.

Example PowerShell variables after preparing the fresh checkout (substitute only the task-owned path):

```powershell
$base = Join-Path $env:LOCALAPPDATA 'Temp\fsne-wrapper-validation\C8\review-fix-1'
$checkout = Join-Path $base 'checkout'
$python = Join-Path $checkout 'runtime\windows-x64\python.exe'
$probe = Join-Path $base 'native-c8-probes.py'
$watcher = Join-Path $base 'c8-watch.ps1'
$zip = Join-Path $base 'native-source.zip'
$manifest = Join-Path $base 'native-manifest.json'
```

Run each mode with a separate sandbox directory, created before launching it:

```powershell
& $python -B $probe --g1-unit --sandbox "$base\g1" --checkout $checkout --bundle-zip $zip --bundle-manifest $manifest
& $python -B $probe --g2 --skip-oper --sandbox "$base\g2" --checkout $checkout --bundle-zip $zip --bundle-manifest $manifest
& $python -B $probe --g3 --skip-oper --sandbox "$base\g3" --checkout $checkout --bundle-zip $zip --bundle-manifest $manifest
```

For **each G2/G3 run**, start the watcher in a separate parent-owned native terminal **before** launching that mode, with respectively:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File $watcher -RunRoot "$base\g2\g2-run"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File $watcher -RunRoot "$base\g3\g3-run"
```

This process-scoped execution-policy flag does not change the user's policy. The watcher tolerates its run directory not existing yet. It stops at the complete event, a `watch.stop` file in that run directory, or its 900-second deadline. Keep the watcher beside the probe so `archive_probe` preserves its exact bytes. Parse/run the watcher natively first; no PowerShell parser/runtime was available on this Linux worker. `--skip-oper` skips marker-only visual/download steps; it does **not** skip product confirmations or make CSV/screenshots pass.

Expected native pass criteria:

1. **G1-unit:** zero exit, `g1-unit-run/summary.json` says PASS; four suites have nonzero counts, no failures/errors and no required Windows-native skips. Counts and allowed POSIX skips are recorded, not inferred from prior leaf totals. Additional checks: C2 shapes, no-flash/Git controls, specific outer/inner job owner death, pythonw inherit fail-closed; C3 Unicode/alias/abandoned mutex/separate checkout; C4 native/followup. All eight additional checks must pass. This mode does not prove genuine second-logon/remote denial or actual sign-out/sign-in.
2. **G2 AUTO:** zero exit plus `c8-g2-complete`; 2.4 window-destroyed/child-alive event before ok, 2.5 actual HWND/caption timing and expected context run ID, 2.12/2.13 settlement commit/history status captured, zero backend/helper survivors and unchanged live Documents/baseline browser. CSV/operator screenshots remain unmet when skipped. Do not call full G2 met from AUTO alone.
3. **G3:** zero exit plus `c8-g3-complete`; actual unique HWND counts, one backend/listener, actionable bind/lease logs/dialogs and all root fingerprints preserved, both real rebuild cancellations with successful retry, crash preservation, force No-survival then exact-PID Yes via product launcher with log/handle/child evidence, proxy positive/negative controls, zero survivors and baseline browser intact. There must be no probe-driven termination in 3.8.
4. Copy each run directory including its full-SHA probe/watcher archives, `probe-identity.json`, events, per-run dialogs and raw launcher/backend logs. Stop on identity mismatch, changed live Documents, lost unrelated browser, unexpected survivors or failed watcher/probe assertions. Report the actual failing case; do not rescue a 3.8 failure with a probe kill.

## Remaining release limits for parent

Native execution of this new bundle is intentionally pending. Windows screenshots (light mode, 1920x1080 and 1280x720 only), CSV/UI actions, G4 pin/grouping/update evidence and G6 genuine second-logon/remote/session evidence remain the parent's release work. The old 1600x900 host cannot establish a 1920x1080 screenshot by resizing a clipped window. A pending settlement history commit is not reconciled on restart and must remain explicit in release instructions/G5 until separately implemented and verified. No acceptance or waiver is implied by this handoff.

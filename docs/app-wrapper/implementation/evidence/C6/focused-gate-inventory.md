# C6 joined native inventory and focused extension

This maps the literal `.unlazy/fsne-browser/gates/leaf-C6.md` requirements; helper or portable tests alone do not close the C6 gates. Run 3/4 and standalone stub evidence are parent reports until incorporated into the evidence ledger and independently reviewed.

## G1 — real cold/warm and startup serialization

Observed in joined runs: real C5 backend reaches ready, a cold and warm Desktop shortcut return 0, their observed backend PID/creation identity matches, and an idle real Quit exits. The standalone pre-maintenance stub showed that a launcher can exit while its unauthenticated candidate remains alive and that an exclusive maintenance lock is then available; the candidate later exited naturally. This is failure-handoff evidence, not proof that updates may overwrite live images (C7 owns the image-in-use preflight).

Open: concurrent launches against a cold starting backend; launch while the real backend is STOPPING; maintenance exclusion during the real backend lifetime; unrelated caller cwd containing spaces/non-ASCII; and evidence that the warm launcher does not import the full app or Polars, provision, or open another Store. Stable sampled backend PID alone cannot exclude a short-lived duplicate candidate or establish import and Store behavior. Cold startup feedback and an actionable error log path need explicit observation.

## G2 — browser, title, work and ownership

Observed: two post-launch validated Edge windows had the same observed AUMID; a screenshot was reported to show one taskbar group; both windows survived idle backend Quit and test-window cleanup completed. The other-port helper logged sampled foreground transitions. It does not bind an Edge HWND to a port; 50 ms samples cannot prove the absence of a shorter activation. Activation is intentionally disabled under the approved binding review, so do not assert that validated activation targets an existing window.

Open: dynamic report title and reopen; explicit unaffected unrelated browser control, within the approved no-URL-binding limitations; closing the task-owned browser window while an actual accepted operation and its Python-owned child continue; verification of the child and work completion independently of the browser; and an actionable missing/policy-blocked browser failure. Any concurrent new Edge HWNDs in the focused probe are ambiguous: do not automatically close or title-inspect them; the operator must visually identify task-owned windows.

## G3 — launcher Quit and force cases

Observed: real idle `--quit` and actual backend process exit; browser windows remained until separate cleanup. The independently run failure stub is not a stalled authenticated-backend force test.

Open: actual launcher `--quit` while active with cancellation refused and then confirmed, including accepted operation/owned-child outcome; `--quit` during real STARTING and STOPPING; repeated Quit; response/target PID or creation mismatch refusal with target survival; unresponsive/status-timeout prompt with No preserving the backend and separately Yes reacquiring and terminating only the verified owned backend tree; actual process exit after force; and dialog wording covering unsaved page state and interrupted publication. Avoid interpreting direct control requests or synthetic helper tests as launcher confirmation proof. Native controlled tests need a task-owned backend fixture and explicit operator dialog decisions; no production installation or unrelated process may be used.

## One focused joined extension

`native-focused-joined.py` is a separate evidence file; **do not rebuild or change frozen source ZIP** `b7faac493966932970bb9471ff411167a6ce0e0693ef3e760701dc132c0cbe3d` / manifest `5a460b20435b533f2953b7f112c6c270aeb9d27bc505eb7c5257a19219a5e0b1`. Transfer the extension separately into the authorized C6 sandbox. It verifies those input hashes, all archived source-file hashes in the checkout, and pristine runtime `_pth`, refuses an existing `focused-joined` directory, and uses state/data/port 18776 exclusively beneath that directory. It starts three real unmodified C6 launchers from an unrelated cwd named `unrelated working directory Ω`, holding then releasing the startup lock to create a controlled collision. It samples private backend PID/creation/state, verifies all launcher exits, observes exclusive maintenance refusal while the backend lives, invokes real idle `--quit`, waits for actual exit, and observes exclusive maintenance acquisition after exit.

After the concurrent case, the same extension starts one task-owned real C5 backend on port 18777 using a disclosed in-memory hook: immediately after `lifecycle.ready`, it admits a synthetic operation and delays releasing it for 15 seconds after cancellation. The production source and actual C6 launcher, control pipe, native dialogs and process handles remain unchanged. The operator must choose **No** at the first active-work prompt, then **Yes** at the second, and dismiss subsequent Quit dialogs. The probe checks that No leaves the same backend and synthetic operation alive, observes STOPPING after Yes, launches another real Quit during STOPPING, retains a verified handle through backend exit, then invokes Quit again after exit. Record the STOPPING Quit's actual exit and dialog outcome; it is not assumed. The injected operation is not accepted user work, does not start a child and does not prove browser-close behavior.

The parent must dismiss the FSNE startup and Quit completion dialogs, and record the answers and dialog outcomes. The probe never force-kills a process or closes a browser; it reports new HWND/PID candidates for the parent to visually identify and close. It intentionally refuses to infer exclusive browser ownership from simultaneous launches. On a failure leave candidates and state for inspection; do not run cleanup against unrelated processes. The trace is `focused-joined/events.jsonl`; the controlled backend log is `focused-joined/active-case/backend.log`. Run only after parent reserves the slot, with the same checkout that was prepared from the frozen source and pristine runtime:

```powershell
& "$base\checkout\runtime\windows-x64\python.exe" -B "$base\native-focused-joined.py" --checkout "$base\checkout" --sandbox "$base"
```

A successful run is evidence only for the cases it actually observes. Three zero exits and sampled identity do not alone prove no short-lived duplicate candidate, imports/provisioning, or a Store count. The synthetic active case does not prove actual accepted work, child ownership, startup Quit, stalled backend, target mismatch, or force behavior.

## Next focused accepted-work and browser-close probe

`native-active-browser.py` is a separate helper using the same frozen checkout and the C6 sandbox on port 18778. It seeds a task-owned run, starts the real C5 backend with a disclosed in-memory replacement for `Store._execute`, then submits a real pipeline start HTTP request. The replacement runs a controlled Python child through the real `Store._sh` and child owner; it waits for a task-owned marker instead of computing a real report. The helper checks the accepted pipeline operation and recorded child-owner membership, retains a child process handle, and opens the app through the real C6 warm launcher. It requires one newly observed validated Edge HWND and asks the parent to **visually identify and close only that test window**, then create `active-browser/browser-closed`. Afterward it checks the same backend, active pipeline and retained child remain alive, releases the controlled child naturally, verifies the accepted run reaches `ok`, and uses the real idle Quit launcher.

This is evidence for acceptance, lifecycle and ownership around a controlled pipeline step; it is not proof that the real FSNE calculation or dynamic report title completed. The helper never closes a browser window or kills a process. On ambiguity or failure it leaves state and processes for the parent to inspect. The child's five-minute timeout prevents an unattended sleeper from persisting indefinitely, but the backend still requires deliberate cleanup on failure. Only run it in the parent's reserved slot, after transferring the helper separately and verifying its SHA-256:

```powershell
& "$base\checkout\runtime\windows-x64\python.exe" -B "$base\native-active-browser.py" --checkout "$base\checkout" --sandbox "$base"
```

Both focused extensions remain untested on Windows until the parent records a native result. The remaining dynamic-title, STARTING Quit, stalled backend, target mismatch, and force cases remain open; no extension silently certifies the G1–G3 gates.

## Next focused G1/G2 gaps probe

`native-g1-g2-gaps.py` is a separate sandbox-only helper using the same frozen bundle (`b7faac49…` / `5a460b20…` / pristine `_pth`) on port `18781` under `g1-g2-gaps/`. Production source is unchanged. It covers three remaining G1/G2 gaps in one run without modifying the Windows Registry, killing processes, or closing browser windows:

1. **Spaced + non-ASCII checkout path copy (`g1-g2-gaps/FSNE checkout Ω`) + unrelated Unicode cwd (`g1-g2-gaps/caller dir Ω`):** copies the verified frozen checkout (excluding `.fsne-*.lock`, `__pycache__`, `.git`), re-verifies `_pth` and `desktop/__main__.py`, runs the real unmodified bundled `pythonw.exe` cold launcher, and retains a verified `ForceTarget` proving the live C5 backend executable resolves inside `FSNE checkout Ω`.
2. **Warm launcher import / spawn trace (`--warm-trace`):** runs real `desktop.__main__.main()` warm from `FSNE checkout Ω` under a disclosed in-memory `subprocess.Popen` spy and `sys.modules` snapshot (`g1-g2-gaps/warm-trace.json`). Verifies exit `0`, zero forbidden imports (`polars`, `server`, `start`, `ui`, `xlsxwriter`, `openpyxl`, `pyarrow`, `numpy`), zero non-Edge spawns (no `start.py` / `python.exe` / `uv`), exactly one `msedge.exe --app=http://127.0.0.1:18781/fsne/` spawn, and unchanged backend PID/creation identity.
3. **Missing & policy-blocked Edge actionable failures (`--browser-failure missing` and `policy`):** runs real `desktop.__main__.main()` against the live backend under disclosed in-memory `winreg.OpenKey` (`FileNotFoundError`) and `msedge.exe` `subprocess.Popen` (`PermissionError`) hooks with a pass-through `windows_shell.message` spy (`g1-g2-gaps/browser-missing.json`, `g1-g2-gaps/browser-policy.json`). Verifies exit `1`, native `"FSNE"` informational error dialogs containing the actionable browser/policy text, and backend survival. Ends with real idle `--quit` from `FSNE checkout Ω` and reports newly observed Edge HWNDs for manual visual identification and cleanup.

Dialog-watcher protocol (scoped strictly to C6 sandbox command lines; no Yes/No questions are expected, keep default No=`7` for safety):
- `cold-launcher-started` (PID): info dialog `"FSNE"` (`"FSNE is starting..."`) if still visible → `WM_CLOSE`.
- `warm-trace-started` (PID): no dialogs expected.
- `browser-missing-started` (PID): 1 info dialog `"FSNE"` (`"Microsoft Edge was not found..."`) → `WM_CLOSE`.
- `browser-policy-started` (PID): 1 info dialog `"FSNE"` (`"Could not start Microsoft Edge. Check installation or browser policy:..."`) → `WM_CLOSE`.
- `quit-started` (PID): 1 info dialog `"FSNE"` (`"FSNE has exited."`) → `WM_CLOSE`.

Run only in the parent's reserved slot after transferring `native-g1-g2-gaps.py` and verifying its SHA-256:

```powershell
& "$base\checkout\runtime\windows-x64\python.exe" -B "$base\native-g1-g2-gaps.py" --checkout "$base\checkout" --sandbox "$base"
```

Limits: missing/policy Edge hooks simulate registry/execution denial in memory without altering Windows Registry or Group Policy; dynamic generated-report title reopen, `open_app` during `STOPPING`, C7 pin/update, and independent Opus review remain separate.

## Next focused G1/G2 closeout probe

`native-g1-g2-closeout.py` is a separate sandbox-only helper using the rebuilt bundle (`0b709127…` / `1fdbca8c…` / pristine `_pth`) on isolated ports `18782`–`18785` under `g1-g2-closeout/`. It never kills a process, modifies the Registry, or closes a browser window. It covers:

1. **Cold-start dialog text capture (port `18782`):** runs real `desktop.__main__.main()` cold via a pass-through `windows_shell.message` spy (`--capture-launcher`), verifying `cold-dialog/capture.json` records `"FSNE is starting"` with both `backend.log` and `launcher.log` paths, followed by real idle `--quit`.
2. **Dependency-failure launcher dialog (port `18784`):** copies only `start.py`, `uv.lock`, `desktop/`, `server/`, `runtime/` (omitting `.fsne-packages`) into `dep-fail/checkout` and launches with `PATH=""` so unmodified `start.py` fails provisioning (`uv is required...`). Verifies exit `1`, captured `"FSNE"` error dialog citing both `backend.log` and `launcher.log`, and `Launcher error (startup_failed):` in `launcher.log` (L3).
3. **Open during STOPPING (port `18783`):** starts the 15 s synthetic-operation fixture backend, confirms real `--quit` (Yes) so state enters `STOPPING`, then runs real `desktop.__main__.main()` via `--capture-launcher` (pass-through dialog + `Popen` spy). Verifies exit `1`, zero subprocess spawns, `"FSNE is still stopping"` dialog text, L3 `launcher.log` entry, and natural backend exit.
4. **Synthetic dynamic-title reload + warm reopen (port `18785`):** seeds `RUN-0001` in `draft` with a no-op `Store._execute` fixture, opens warm window 1 (title `FSNE`), posts `POST /api/runs/RUN-0001/start` so status reaches `ok`, waits for the operator to reload window 1 (caption changes to `Done · FSNE`) and create `dynamic-title/title-reloaded`, then runs unmodified warm launch 2 and verifies `launcher.log` records the exact URL, single stem AUMID `MSEdge.127.0.0.1_/fsne/`, and `>= 2` observed Edge HWNDs across both windows, followed by real idle `--quit`.

Dialog-watcher protocol (C6 sandbox cmdlines only; default Yes/No to No=`7`):
- `cold-dialog-launcher-started` (PID): info dialog `"FSNE"` (`"FSNE is starting..."`) → `WM_CLOSE`.
- `cold-quit-started` (PID): info dialog `"FSNE"` (`"FSNE has exited."`) → `WM_CLOSE`.
- `dep-fail-launcher-started` (PID): info dialog(s) `"FSNE"` (startup notice if shown + dependency error) → `WM_CLOSE`.
- `stopping-quit-confirm-started` (PID): (a) Yes/No active-work prompt → **Yes (`6`)** *only for this exact PID*; (b) info dialog `"FSNE"` (`"FSNE has exited."`) → `WM_CLOSE`.
- `open-during-stopping-started` (PID): 1 info dialog `"FSNE"` (`"FSNE is still stopping..."`) → `WM_CLOSE`.
- `title-quit-started` (PID): info dialog `"FSNE"` (`"FSNE has exited."`) → `WM_CLOSE`.

```powershell
& "$base\checkout\runtime\windows-x64\python.exe" -B "$base\native-g1-g2-closeout.py" --checkout "$base\checkout" --sandbox "$base"
```

## Documented C6 operational limits (cross-reference for C7 README / C8)

- **Unsaved browser-page state:** page-owned unsaved state is lost on Quit or force Quit.
- **Interrupted publication:** force Quit (`TerminateProcess`) can interrupt entered publication; no transactional journal exists.
- **Dead page after Quit:** already-open browser windows stay open after Quit (API fetches fail until closed by the user); C6 never closes or terminates Edge.
- **Fully hung backend (L1):** 8 pre-created `PIPE_NOWAIT` instances and up to 3 connections per status-timeout force attempt allow ~2 complete force attempts against an all-threads-hung backend before `locate_force_target` fails closed with `force_refused` (never targeting a wrong process). Native stall fixtures blocked only the response handler.
- **Missing / policy-blocked Edge & URL blocklists:** execution blocks (`OSError`) and missing App Paths registry entries were exercised via in-memory hooks without mutating Windows Registry or Group Policy. A URL-blocklist policy opens a visible Edge blocked page that FSNE cannot detect without reading page content (forbidden by design).
- **Concurrent launch window count:** 3 simultaneous cold launches can produce up to 2 Edge windows (Edge `--app` behavior); C6 does not bind or deduplicate windows.
- **Repeated Quit during STOPPING (L2):** repeated `--quit` while `STOPPING` with operations still listed re-prompts for active-work cancellation even though cancellation is already underway; behavior is safe and idempotent.
- **Single Store by construction:** warm launch imports no `server`/Polars and spawns only Edge; concurrent cold losers exit `75` before Store construction (C5-verified order), not by a Store-count probe.

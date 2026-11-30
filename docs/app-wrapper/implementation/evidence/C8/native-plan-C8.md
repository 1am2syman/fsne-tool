# C8 native joined-workflow plan: G2, G3, G4 (draft for parent review)

Status: **DRAFT plan. Nothing in it has been executed.** It covers the native parts of `node-C8` G2, G3 and G4. G1 (reverify all leaf gates), G5 (instructions, cleanup, measurements) and G6 (cross-session/remote) appear only where this run produces or limits their evidence.

## 0. Scope and fixed constraints

**Owner scope:**
- Only two window sizes: 1920x1080 and 1280x720, each an Edge `--app` window on a laptop screen.
- Light mode only.
- No `tests/e2e_*`, no mobile, tablet or dark mode, and no broad suites.
- Screenshots are taken only for UI or taskbar evidence, and are cropped to the FSNE window or the taskbar before being copied into the repository.

**Platform:** Windows 10 x64 is the only available host. Evidence certifies Windows 10 plus installed Edge with its default profile, and nothing else (see §5 for G4 narrowing).

**Source identity:**
- Run one frozen bundle that contains every member and is hashed against the joined worktree, as C5–C7 did.
- Record the bundle zip and manifest SHA-256, the probe SHA-256, `git rev-parse HEAD` together with the worktree diff state, and the hash of every changed file. Each mode archives the exact probe and watcher by full SHA next to its results (`probe-identity.json`); keep all prior run versions. `prepare-native.py` preserves old zip/manifest identities before replacing the current bundle. The untracked `desktop/spike/c1_shell.ps1` stays outside the bundle and must stay outside the release payload.
- Any source change after the run invalidates the affected steps (G1 stale-evidence rule).

**Sandbox:** `%LOCALAPPDATA%\Temp\fsne-wrapper-validation\C8`. Never use live `Documents\FSNE`, live `LocalAppData` FSNE state, or production port 8770 unless decision D1 or D2 (§6) says otherwise.

Before the first launch, the probe sets these in `os.environ` (C7 H2 rule):
- `FSNE_RUNS_DIR`
- `FSNE_HISTORY_DIR`
- `FSNE_SETTINGS_PATH`
- `FSNE_CACHE_DIR`
- `--state-dir`, with a per-scenario `--port`

**Preflight checks (read-only):**
- No real FSNE backend, pipe or 8770 listener is running.
- List any real `FSNE.lnk` or pinned FSNE copies, for information only.
- Record the live `Documents\FSNE` fingerprint (names, sizes, mtimes) before and after the whole run. A changed fingerprint is a reportable incident, not just a footnote.

**Kill rules:**
- Browser processes are never kill targets.
- FSNE Edge windows are closed only through `WM_CLOSE` on an HWND re-validated as task-owned: PID, creation time, image, and the window appearing after the probe's baseline.
- Backend termination happens only in the explicit crash and force cases, and only through a retained, creation-validated handle.

**Shortcuts:**
- Test links are named `FSNE C8 Test` and `Quit FSNE C8 Test`. They are created by the real `register-fsne.bat`, with sandbox `--state-dir`/`--port` arguments.
- They are removed by `--unregister` in `finally`.
- Test links never use the name `FSNE.lnk`.

**Dialogs:** `c8-watch.ps1 -RunRoot <this-run-directory>` handles only `#32770` "FSNE" dialogs whose owning command line references `fsne-wrapper-validation\C8`. Logs are per run and include launcher PID/creation/command line, step label, caption, UIA text or the explicit unreadable-text limit, Win32 child/button ids/classes/text, chosen command and PostMessage success. Every Yes/No question defaults to No. Yes is allowed only for the exact PID named by the `force-confirm-launcher-started` event in that run's `events.jsonl`. The first stalled-backend Quit uses `force-cancel-launcher-started` and receives No. Other active-work/operator confirmations still require the operator; `--skip-oper` never grants force permission or bypasses product force.

**Legend:**
- **AUTO**: a probe performs and asserts the step.
- **OPER**: needs an operator or Windows MCP action (clicks, pins, visual inspection, screenshots). The probe waits on a marker file and asserts whatever it can observe.
- **DECISION**: blocked until parent/owner records a choice (§6).

**Port plan (all loopback):**

| Port | Use |
|---|---|
| 18801 | Main workflow instance A |
| 18802 | Second instance B (other checkout, other port) |
| 18803 | Foreign listener |
| 18804 | Task-owned proxy mount |
| 18805 | Startup-Quit fixture |
| 18806 | Crash fixture |
| 18807 | Force fixture |

Each instance gets its own `--state-dir`.

## 1. Fixture

- **Checkouts:**
  - Checkout A is a real CRLF Git clone of the bundle, cloned from a sandbox bare remote as in C7. It is used for G2, most of G3, and G4 update.
  - Checkout B is a second clone at a different path, used for the shared-root case.
  - The bundled runtime and `.fsne-packages` are provisioned once. Provisioning is not on the measured warm path.
- **Inputs:**
  - Use the repository's own embedded sample workbooks (`ui.samples.files()`, the same bytes the page offers for download).
  - These samples are proven to validate and calculate together (`tests/test_upload_samples.py`).
  - Record the size of each input and of the resulting report (`data.json`, `report.xlsx`) for G5.
  - If parent supplies an authorized realistic month-size input set, use that instead. Record which was used, because a sample-size report limits what can be said about performance.
- **History:** a sandbox history root seeded by the normal first-launch path. Record its fingerprint before and after.
- **Returned plan:**
  - Download the generated `report.xlsx` (the action plan to TM).
  - The probe fills mitigation-status cells in a copy, using the bundled `openpyxl` from `.fsne-packages`.
  - The cell edits follow `tests/test_action_plans.py` conventions, so `action-plan/check` accepts the file and the settlement check then shows fewer blank statuses.
- **Evidence written per step:** an `events.jsonl` line, raw stdout and stderr, and the launcher and backend logs copied out.
  - Process identities are PID plus creation time for the backend, its owned children, the launcher and Edge windows (HWND, PID, created).
  - The run record includes `meta.json` status, revision and timestamps.
  - File fingerprints cover the runs root, history root and run folder (SHA-256, size, mtime) before and after each mutating step.

## 2. G2: representative workflow (one continuous run on instance A)

| # | Step | Mode | Assertions and evidence |
|---|---|---|---|
| 2.1 | Register test links; cold launch via Desktop link (`os.startfile`) | AUTO (+ OPER: dismiss startup dialog) | One backend PID and creation time. One Edge app window on `/fsne/`. Shortcut AUMID stamped by the C6 handoff. Launcher log order: locks released, then browser opened. |
| 2.2 | Size window to 1920x1080, then 1280x720 (`SetWindowPos` on the validated HWND) and screenshot the Upload page | AUTO resize + OPER visual check | Light theme, layout usable at both sizes. Record the display resolution and DPI scale. If the display is smaller than 1920x1080, record that the 1920 window was clipped instead of claiming it. |
| 2.3 | Create run, upload the four slots, set config, `POST start` | AUTO via HTTP to the same backend (same calls the page makes) + one OPER upload of one slot through the UI to prove the page path | Run moves to `queued`, then `running`. An owned pipeline child appears inside the backend's job (child PID and creation time; job membership if queryable). |
| 2.4 | **Close the Edge window during the accepted calculation** (`WM_CLOSE` on the validated FSNE HWND while status is `running`) | AUTO | The window is gone. The backend PID and creation time are unchanged. The child keeps running. The run reaches `ok`. No lifecycle state change. Unrelated Edge windows (baseline set) are untouched. |
| 2.5 | Reopen via Desktop link while the calc is still running (preferred) or right after `ok` | AUTO (+ OPER dialog if any) | **Same backend** PID and creation time. No provisioning and no second Store (launcher log; one listener). The window shows the report for the same run ID. Screenshot of the real generated-report title (C6 residual). Record reopen latency (G5). |
| 2.6 | Download Excel (`GET /api/runs/<id>/report.xlsx`) | AUTO (HTTP) + OPER one click-download in the window | The workbook opens with `openpyxl`; record its SHA-256 and size. The UI download uses the same route. |
| 2.7 | Download a CSV (client-side Blob export from a report page, e.g. transfer candidates) | OPER, **DECISION D3** (download location) | File exists, parses as CSV, and its row count matches the toast. CSV export has no server route, so only a browser action proves it. |
| 2.8 | Return the plan: `PUT action-plan/check` with the modified workbook, then `POST action-plan/accept {token}` | AUTO (+ OPER: one accept through the UI) | Check returns a token. Accept triggers the cancellable rebuild, which completes. The run revision increments. `plan_upload` is recorded. The report view reflects the statuses. |
| 2.9 | Settle: `GET settlement-check`, then `POST settle {confirm, snapshot}` | AUTO | The history root gains `<date>.xlsx` + `.parquet` from staged publication. No temp leftovers. The history fingerprint changes only by those files, plus any history Git commit metadata (record it). |
| 2.10 | Reopen month: `POST reopen {confirm:true}` | AUTO | The settled `<date>.xlsx` and `.parquet` are removed from history. `plan_state` returns to `plan_uploaded`. `reopened.commit` reports the history Git commit result: an owned Git child inside the job. Dependent runs are marked `out_of_date`. The fingerprint delta equals exactly those removals. |
| 2.11 | Ordinary Quit during controlled staging: start a second rebuild or upload staging held at a barrier, then Quit FSNE link | AUTO barrier + OPER confirm "Yes" in active-work dialog | Staging is cancelled cleanly. Staged files are discarded. Accepted data is unchanged (fingerprints). |
| 2.12 | Entered short publication finishes: hold at a publication barrier, request Quit, then release | AUTO | Publication completes before exit. Record settle HTTP status/error, `settlement.commit`, and history Git status. The current server has no settlement-commit reconciliation; `Commit pending` may persist after restart, and is a documented limit. |
| 2.13 | Restart, inspect settlement state, final Quit (idle) and survivor check | AUTO (+ OPER close the "exited" dialog) | Record exact settlement commit state and history Git status after restart; explain retained pending state from `Store._recover_interrupted`. Backend exit observed through the handle, with exit code. **No survivors:** no process whose image or command line references the sandbox checkout or runtime, and no live job members. Pipe gone, port free, leases released (a second backend can take them). Edge app window still open but dead (documented). |

**Pass for G2:** every row's assertions hold in one run. Two claims are explicitly out of scope: crash-atomic multi-file settlement, and retained unsent DOM state. G2 cannot pass if 2.7 is skipped. If D3 cannot be resolved, record 2.7 as unmet.

## 3. G3: joined boundary and failure cases

Every case records before/after fingerprints of the affected runs, history and settings, plus process identities. An "unrelated Edge" baseline window must survive every case: the operator opens one normal Edge window to `about:blank` before §3, and its PID/HWND are re-checked after each case.

| # | Case | Mode | Assertions |
|---|---|---|---|
| 3.1 | **Duplicate launch:** four concurrent real launcher entries, using the registered shortcut's argv | AUTO | Exactly one backend and one listener; record each launcher rc, final unique Edge HWND set and launcher.log opens. Report the actual window count without a two-window ceiling. Record concurrent Start Menu repair errors/log excerpts, including 0x80070020 if observed. |
| 3.2 | **Foreign port:** a non-FSNE listener on 18803, launch an instance configured for 18803 | AUTO (+ OPER dialog) | Actionable error naming the port. No Store construction. Runs/history fingerprints unchanged. Foreign listener unaffected. |
| 3.3 | **Shared data root from another port/checkout:** A running on 18801; B (checkout B, port 18802) configured with A's runs/history roots | AUTO | B refuses with a lease conflict and an actionable message. No recovery, seeding or metadata change. Positive control: B with disjoint roots starts and runs concurrently. Identical roots through an alias (short path or case) also refuse, if cheap to set up. |
| 3.4 | **Startup Quit:** Quit during STARTING/provisioning (barrier in provisioning, as in C6 starting-force) | AUTO | Stop intent is recorded. Provisioning is cancelled before Store construction. No metadata change. Backend exits. Launcher reports it. |
| 3.5 | **Partial upload:** hold one body chunk while concurrently issuing `GET /api/runs`, then disconnect | AUTO | Concurrent GET stays responsive; compare the whole run-directory fingerprint to detect partial/staged leftovers. This is a held-chunk check, not a trickled-throttle measurement. Quit mid-body is checked separately in 2.11. |
| 3.6 | **Rebuild cancellation:** first accept R1, then hold an owned child inside real rebuild after private snapshot writes; cancel by Quit and separately by client disconnect | AUTO | R1 is non-null and unchanged after cancellation; hash `data.json`, history and output before/after; assert no tmp stage, child dead, accept HTTP outcome not 200, and successful later accept with a different revision. The child wrapper holds the first real rebuild command; the product child owner/cancel event handles its cleanup. |
| 3.7 | **Backend crash:** during a running calc, `TerminateProcess` on the validated backend handle (simulated crash) | AUTO | Job teardown kills owned children (no survivors). Leases are released. The next launch recovers: the interrupted run is marked `bad` ("Interrupted: the server restarted…"). Earlier accepted runs and history fingerprints are unchanged. Unrelated Edge survives. |
| 3.8 | **Explicit forced exit:** a hung backend, product Quit times out, decline force first, then confirm force for the exact next launcher PID | AUTO + scoped watcher | The No branch leaves backend and child alive. Only the real launcher may terminate the force target. The probe only waits through its retained handle. Record dialog answer/text limits and launcher force log lines, then assert backend/child exit and unchanged prior accepted files. The run state matches the documented power-loss/force limits, stated explicitly. |
| 3.9 | **Proxy-mount remote UI:** a task-owned stdlib reverse proxy on 18804 serving `/mount/fsne/`, rewriting Host, forwarding from the loopback peer | AUTO | Over the proxy: HTML, JS, `/api/context` and a report page load. Responses (bodies + headers) contain no instance nonce, pipe name, install ID or other lifecycle credential (grep against values read from the private instance record). Probes such as `POST /api/quit`, `/quit`, `/api/lifecycle`, `/api/force`, `/fsne/api/quit` return 404/403, and the backend stays READY with unchanged PID. A cross-origin write is rejected with 403. **Positive control:** the authorized local Quit FSNE action then succeeds and the backend exits. |

**Pass for G3:** every case holds without harming unrelated browser processes or silently corrupting accepted data. 3.7 and 3.8 state the limits that remain: no crash-atomic multi-file publication, and interrupted runs are marked, not resumed.

## 4. G4: launch, pin, group, close, reopen, update (Windows 10 only)

**Versions recorded:** Windows edition and build (`winver` / `RtlGetVersion`), Edge version and profile (default), bundled Python 3.14.10 runtime manifest hash, Git version, display resolution and scale, light/dark app-mode setting (read-only registry read).

| # | Step | Mode | Assertions |
|---|---|---|---|
| 4.1 | Pin the registered `FSNE C8 Test` link to the taskbar. Windows 10 has no supported programmatic pin verb. | OPER, **DECISION D1** | `User Pinned\TaskBar` copy exists and is verified-owned (readback: target, args, cwd, AUMID). |
| 4.2 | Pin click, cold | OPER + AUTO observe | New backend (PID and creation time). Window opens. **One taskbar group** under the pinned FSNE icon, separate from the unrelated normal Edge group. Taskbar crop at 1920x1080 and 1280x720. |
| 4.3 | Dynamic titles: navigate Upload, then a report page, then another report tab | OPER | Window caption changes. The group stays stable (crop before/after). |
| 4.4 | Close (X), then pin click | OPER + AUTO | Close leaves the backend alive. Pin click reuses the **same backend**. Same group. |
| 4.5 | **Full Quit, then pin click** | OPER + AUTO | Quit: backend exit observed, no survivors. Pin click: **new** backend (restart after Quit). Pinned target unchanged. |
| 4.6 | **Stale pinned-copy repair:** seed a wrong AUMID into the pinned copy, take the negative-control crop (ungrouped), then pin click | AUTO seed + OPER crop | C6 handoff repairs the pinned copy in place (readback). After the next launch, grouping is restored (crop). |
| 4.7 | **Update:** Quit, then `update.bat` in checkout A against a new upstream commit (C7 disposable remote), then pin click | AUTO update + OPER pin click | `update.bat` exits 0. Pin target and args unchanged. The launch runs the updated code (marker). Unchanged `uv.lock` means **offline subsequent launch** (no provisioning in the launcher log; uv not invoked). |
| 4.8 | Policy-failure guidance | **DECISION D2** | Either a real policy-blocked Edge (policy registry change, not currently authorized) or a recorded limit that reuses C6 simulated evidence plus README guidance. |
| 4.9 | Unpin (operator), unregister | OPER + AUTO | Owned links removed; the pin is removed by the operator. Data untouched. |

**G4 narrowing (DECISION D4, required):**
- Windows 11 has no host, Chrome is not validated here, and real Norm coexistence needs an authorized clean Norm installation. A root-path stand-in is not real Norm.
- G4 can be met only if the release explicitly narrows its advertised support to "Windows 10 x64 + Microsoft Edge (default profile)". That decision must be recorded, and README and C8:G5 must state that Windows 11, Chrome and Norm are unverified.
- If the owner keeps Windows 11, Chrome or Norm advertised without evidence, G4 stays unmet.
- Running-window pin, foreign-HWND rewriting, PWA and native host stay optional and are not tested.

## 5. What cannot be proven here

- **G6 (other user/logon/session rejection, independent remote client, sign-out/sign-in persistence):** cannot be proven on this host without an existing owner-authorized second logon or remote environment, and no account, session or security changes are authorized. 3.9 proves only the proxy/HTTP boundary, not G6. G6 stays OPEN, or becomes owner-accepted-limit, which is counted unmet or accepted-limit and **never met**. README must say cross-session/remote rejection is not verified.
- **Pin verb:** pinning is operator-only on Windows 10. Pin evidence is operator action plus readback, process observation and crops. Grouping is evidenced by screenshot only (the C6 qualification carries forward).
- **URL-blocklist page:** FSNE cannot detect it by design. Document it only.
- **Power loss:** not simulated. Crash and force (3.7, 3.8) bound the claim.
- **Windows 11, Chrome, real Norm:** see D4.

## 6. Decisions required before running

| ID | Decision | Options |
|---|---|---|
| D1 | Data roots for **pin clicks**, which inherit Explorer's environment, not the probe's | (a) Authorize live `Documents\FSNE` with real FSNE closed, plus before/after fingerprint and backup. (b) Authorize a temporary `HKCU\Environment` override of `FSNE_RUNS_DIR`, `FSNE_HISTORY_DIR`, `FSNE_SETTINGS_PATH` and `FSNE_CACHE_DIR`, plus `WM_SETTINGCHANGE`, with guaranteed restore and verification. A failed restore would redirect the user's real FSNE, so the restore step is a hard gate. (c) Leave 4.1–4.7 pin clicks OPEN, which means G4 unmet. |
| D2 | Real policy-blocked Edge | Authorize a temporary Edge policy registry value with restore, or accept the limit (C6 simulation + README guidance), which leaves G4 qualified. |
| D3 | CSV and UI download destination: Edge app windows save to the user's real Downloads | Authorize task-owned files in Downloads with exact cleanup, or have the operator use "Save as" into the sandbox if Edge prompts. Otherwise 2.7 stays unmet. |
| D4 | Release support narrowing | Narrow to Windows 10 + Edge (required for G4 to pass), or provide Windows 11, Chrome and authorized clean Norm environments. |
| D5 | Production origin | PLAN requires release checks at `127.0.0.1:8770`. AUMID excludes the port, so sandbox ports prove grouping. Decide whether one 4.2/4.5 pass must use default links at 8770 (requires D1(a) or (b) and 8770 free) or whether sandbox ports are accepted with this rationale. |

## 7. G1 counts rule (applies to the final report)

- Run `native-c8-probes.py --g1-unit` with the bundled runtime against the hash-verified joined bundle. It records counts/skips/failures per suite for desktop lifecycle, desktop processes, storage ownership and server regressions. It also runs the bundled C2 shapes/no-flash/Git controls, specific-job owner death and pythonw inherit control, C3 final probe, and C4 native/followup probes. A Linux pyright Windows target is a static check, not Windows execution.
- G1 needs every leaf gate C0–C7 reverified on the **joined** revision and the required environment. Re-run runnable CHECKs with `unlazy --reverify` after reviewing scripts. Reproduce consequential native outcomes on this joined bundle, which is where §2–§4 contributes.
- `--status` only parses old evidence and cannot close G1.
- Report measured counts as **met / unmet / accepted-limit / abandoned**.
  - An owner acceptance (G6, any D2 or D4 narrowing, an unproven pin under D1(c)) is counted as unmet or accepted-limit or abandoned, **never met**.
  - Stale evidence (source changed after the run) counts as unmet until rerun.
  - The C4:G2b/C8:G6 carry-forward and the C7 G2 pin transfer (resolved only by 4.1–4.6) must appear explicitly.

## 8. G5 capture hooks (same run, no extra workflow)

- Record raw same-machine numbers:
  - cold start: launcher start to READY to window;
  - warm reopen: 2.5 and 4.4;
  - backend and child working-set or private bytes at idle, during the calculation, and after the report.
- Each number is recorded with its report size and its cache/version conditions.
- No percentile, winner or threshold claims.
- §0 and the §2.13 survivor check are the cleanup inventory.
- Final README, registration, Quit and update instructions are read against the observed behaviour.

## 9. Stop conditions and cleanup

- **Stop on:**
  - any change to the live `Documents\FSNE` fingerprint;
  - any unrelated Edge window or process disappearing;
  - a hash mismatch;
  - an unexpected survivor.
- **On stop or exit, in this order:**
  1. `--quit` each task-owned backend.
  2. Close only re-validated task-owned FSNE windows.
  3. `--unregister` the test links.
  4. The operator unpins the test pin.
  5. Restore every authorized D1/D2/D3 change and verify the restore.
  6. List leftovers.
- Evidence goes to `docs/app-wrapper/implementation/evidence/C8/C8-native-runN/` plus `parent-C8-native.md`, recording the bundle, probe, versions, decisions taken, per-gate results and limits.

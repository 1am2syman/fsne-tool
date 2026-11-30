# Parent C8 native run: closure bundle (fix1)

Bundle `native-source.zip` d777bae3... (147 members), manifest 2b0df7b6..., watcher ee3f4691..., probe **0217fddc...** (G2/G3/G1 final runs). Windows 10, Edge, 1600x900 display, sandbox `%TEMP%\fsne-wrapper-validation\C8\review-fix-1\r2`. Evidence: `C8-native-fix1/` (jsonl, logs, probe/watcher archives, per-suite logs).

Failed attempts (kept honest): g1 with probe 05e1ad25 (no FSNE_C4_SANDBOX for tests), g2 with 05e1ad25 (survivor check counted the watcher; passed only via junction path), g3 with 05e1ad25 (3.1 backend misclassified, cmdline truncated at 240 chars). All fixed in probe 0217fddc; bundle unchanged. Final runs below used 0217fddc, watcher started on the real run path.

## Results
- **G1-unit PASS**: lifecycle 23 (12 skip: Linux peer creds), processes 34 (8 POSIX skips), storage 17 (3 skips), server 25 (1 skip); no failures; C2 native/no-flash/git-prompt, C3 final, C4 native/followup all exit 0 (summary.json).
- **G2 AUTO PASS** (`--skip-oper`): 2.4 window destroyed (IsWindow false) with owned calc child alive, run then ok; 2.5 warm reopen window ~1.1 s, title 'Done · FSNE' ~2.1 s, context run RUN-0001; 2.13 restart gives new backend, 0 survivors. **2.12/2.13: settlement commit stays 'Commit pending', history git status shows untracked xlsx/parquet after restart; Store has no reconcile (product limit, to document).**
- **G3 PASS**: 3.1 four concurrent launches: all rc 0, 4 launcher opens, 1 backend/listener, **2 distinct new Edge HWNDs** (launcher log observed 4 HWND lines); 3.2-3.5 ok; 3.6 two real rebuild-child cancellations (Quit + disconnect), later accepts ok; 3.7 crash recovery; 3.8 product force path: No keeps backend+child alive, Yes exits backend rc 1 with child dead, no probe terminate; 3.9 proxy controls; c8-g3-complete.

## Still open
G4 update-without-pin/pins (skipped by owner), G6 second-logon/remote, real report title, real Norm/Win11/Chrome (narrowed out of support).

## Addendum: headless screenshots, CSV and report-in-window (no screen used)
Method: Edge `--headless=new` with its own throwaway profile, driven over the DevTools protocol by a stdlib client (`screenshots/cdp.py`, `prep.py`); metrics 1920x1080 and 1280x720, `prefers-color-scheme: light`. Separate backend on port 18803 in `C8\shots2` (sample run RUN-0001, status ok); backend stopped afterwards, no listeners/processes. The user's screen and own Edge were not touched.
- Screenshots: `screenshots/upload-{1920,1280}.png` (Monthly upload), `overview-{1920,1280}.png`, `movement-{1920,1280}.png` (report pages of RUN-0001). Light mode confirmed visually.
- Report-in-window: the real report page (Overview, 'Pre-action plan', RUN-0001 snapshot) rendered; document.title 'Done · FSNE'; overview section visible.
- 2.7 CSV: clicking 'Export CSV' on total-stock-movement downloaded `total-stock-movement-2026-09-30.csv` (597 bytes, header + brand + parent rows) -> `screenshots/movement.csv`. Download via headless browser, not a manual save-as dialog.
- Observation (UI, not fixed here): at 1280x720 the right-hand cards of Overview ('Exposure trend') are cut off at the right edge and the header text is truncated. Report to the UI task owner; not a wrapper defect.
- Limit: this is a headless render, not the Edge --app window chrome; the window-title/caption proof is from the earlier native 2.5 event.

## G5 observations (raw, one machine, no performance claim)
Same Windows 10 PC (Edge, 1600x900), bundled Python runtime, `.fsne-packages` already installed (warm package cache), embedded sample workbooks only (inputs 0.7-6.7 KB each; far smaller than a real monthly report, so NOT representative). Single runs each, no percentiles or comparisons:
- Cold launch to READY + Edge window: 4.0 s (g2 run, `g2-2.1-cold-ready`; earlier runs 3.6-6.6 s).
- Warm reopen (backend already running): new window present 1.08 s, caption 'Done · FSNE' 2.10 s.
- Sample run RUN-0001: queued to ok within the 2.3-2.4 window of the probe; `data.json` 12.5 KB, action-plan workbook 6.99 KB.
- Process memory not measured (no shell-only memory comparison per gate).
Limits to state in delivery: Windows 10 x64 + Edge default profile only; no pins; second-logon/remote rejection and real sign-out persistence unverified (G6); Win11/Chrome/real Norm unverified; a settle followed by Quit leaves the git commit pending/untracked (README); 1920x1080 evidence is headless rendering, not an Edge app window on a 1920x1080 display; 1280x720 Overview clips its right-hand cards (UI task).
Cleanup: sandbox `%TEMP%\fsne-wrapper-validation\C8` holds only task-owned artifacts (no live Documents/FSNE touched; shortcuts removed by probes). Remove after final review.

## Addendum 2 (Recheck-2 R2-1/R2-2/R2-3): provenance, memory, wording
- Final driver archived: `C8-native-fix1/screenshots/cdp-final.py` (sha 411d4fca...), `prep.py` (8b2e4560...), stdout `cdp-final.out`, `prep.out`, hash index `idx.txt`. The final run re-created the sandbox (`C8\shots2`) and regenerated all six PNGs and both CSVs: it sets `Browser.setDownloadBehavior`, clicks `#exportBtn` on total-stock-movement at 1920x1080 and 1280x720; both downloads `total-stock-movement-2026-09-30.csv` have identical sha256 100503a5... (movement-1920.csv/movement-1280.csv). Checkout = review-fix-1 bundle d777bae3 / manifest 2b0df7b6 (same checkout verified by the G1 `_verify_bundle`). Earlier screenshots from the first draft were replaced.
- Memory (raw, working set / private MiB, one sample each, sample data RUN-0001, backend idle then with report page open): backend python 79.6/79.4 idle, 79.8/78.7 with the Overview open; (a second python row, PID 2332, is most likely the cdp-final.py driver itself, not a worker; discarded per Recheck-3 R3-1); headless Edge (separate throwaway profile, ~15 processes) listed per-process in `cdp-final.out` (largest browser process ~159/58). Headless Edge is not the Edge app window: not a user-memory claim. No comparison or percentile.
- Representative size: sample workbooks only (0.7-6.7 KB); no real-size report run was performed, so timings/memory say nothing about production report size. Explicit statement for delivery.
- README wording fixed (UI label 'Settled · not committed').
- Cleanup: headless Edge profiles removed; backend stopped, no processes. C8-native-fix1 (7.9 MB incl. checkout logs) is kept as evidence. `desktop/spike/c1_shell.ps1` and `c1_probe.py` are untracked developer probes and stay out of the release payload (not part of the bundle).

- Evidence trim: the sandbox checkout copies under g2-run/g3-run (`FSNE C8 G*` folders, ~460 files) were removed from the repo copy; logs/events/probe archives kept. The probe-archive `native-c8-probes.edb16a6a.py` is hash-pinned and deliberately not edited (static-analysis flags there are accepted).

## Addendum 3: taskbar pin session (owner-authorized 2026-11-29, computer use; screenshots in C8-pin-session/)
Setup: registered "FSNE C8 Pin" Desktop/Start/Quit links from the review-fix-1 checkout (state-dir and port 18811 in sandbox C8\pin; default links untouched). Live Documents\FSNE listing unchanged before/after (runs/history dirs mtime 2026-11-29 23:47:40, 2 items). Windows 10 here DOES offer "Pin to taskbar" in the file context menu (screenshot not kept); clicked with coordinates; pinned copy appeared in User Pinned\TaskBar with the same target/arguments.
Observed:
- Pin click cold (no backend): new backend, Edge app window "FSNE", one taskbar button. PASS.
- Close window (X) then pin click: same backend (PID 10120, same creation time), window reopened, one group. PASS.
- Quit (pythonw --quit): "FSNE has exited" info dialog, backend gone; next pin click started a NEW backend. PASS.
- DEFECT/LIMIT: after the launcher's post-launch in-place repair rewrote the pinned copy and Desktop link (15:24:10), several taskbar-icon clicks showed Explorer "Can't open this item ... moved, renamed, or deleted" although the .lnk existed, its target existed and launching the .lnk file directly worked. Dismissing with Yes, then the icon worked again on a later click (new backend after Quit, 15:30). Cause not isolated (Explorer stale pin item vs in-place rewrite is the hypothesis). The pinned-copy repair therefore is NOT certified; the README warns pin behaviour is untested.
- Not done: seeded stale-AUMID negative control, update-then-pin (update w/o pin proven by C7 run10).
- Side effect: I quit 4 Explorer "Desktop" windows via Shell.Application during cleanup (could include the user's own folder windows).
Cleanup: backend quit, FSNE windows closed (user Edge 'Preserved workspace' untouched), pin removed via "Unpin from taskbar", links unregistered (skipped_foreign empty), leftover pinned .lnk deleted, no wrapper-validation processes. Sandbox C8\pin kept (state logs).

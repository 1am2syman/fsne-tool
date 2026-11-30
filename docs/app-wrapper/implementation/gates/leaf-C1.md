# Gates: C1 actual Windows feasibility

OWNS: desktop/spike/**, docs/app-wrapper/implementation/gates/leaf-C1.md, docs/app-wrapper/implementation/evidence/C1/**

Scope: Bounded browser/shortcut mechanism spike. Needs C0 VERIFIED; requires actual Windows. No application source modification and no performance winner claim.

- [x] G1: On the recorded Windows/browser/profile, test-owned Desktop, Start and supported launcher-pin entries start hidden Python after full backend exit and open the correct branded/grouped FSNE app window.
  EVIDENCE: docs/app-wrapper/implementation/evidence/C1/followup.md records matching AUMID/brand readbacks, cold pin/Desktop-link/Start-menu launches, grouped taskbar screenshots and zero console HWND. Independent Opus reviews/C1-followup-review.md GREEN at mechanism scope (Win10 19045/Edge158 only); raw readbacks and all 9 screenshots checked. Desktop invoked by path; no continuous flash detector in C1 (production no-flash is C6/C8 obligation).

- [x] G2: Distinct app path avoids grouping/relaunch/focus collisions with a root-path app, and duplicate activation creates no second server; browser identity repair is bounded and outside the startup lock.
  EVIDENCE: docs/app-wrapper/implementation/evidence/C1/followup.md records title/reload, running-pin activation, duplicate backend reuse and distinct root/profile IDs. Fresh matching registration worked after test startup release. Existing-pin in-place repair is NOT proven and is not a C1/C6 blocker: it is a C7 design input and C7:G2/C8:G4 obligation (optional bounded stale-pin IPropertyStore rewrite experiment, review section 5). Root control does not prove real Norm coexistence (C8 needs user authorization).

- [x] G3: A written go/no-go names the simplest mechanism that passed required shortcut/pin/group behavior, all failures, tested version limits and spike cleanup.
  EVIDENCE: docs/app-wrapper/implementation/evidence/C1/followup.md records a provisional mechanism go, observed limits and cleanup; GO accepted by parent after independent review: plain msedge --app=http://127.0.0.1:<port>/fsne/ in the user own profile + PythonW launcher shortcuts carrying the OBSERVED window AUMID + owned ICO; no static/guessed profile ID; C6 returns ShortcutSpec.app_id, C7 sole writer after startup release. Carry-forward (review section 4): production continuous no-flash, cold concurrent spawn race, HWND-validated reads, stale window after Quit, other Edge channels/Win11/Chrome, real Norm, port excluded from AUMID; crop cleanup.png before any commit.

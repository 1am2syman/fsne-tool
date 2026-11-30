# Gates: C8 joined Windows release

OWNS: docs/app-wrapper/implementation/gates/node-C8.md, docs/app-wrapper/implementation/evidence/C8/**, docs/app-wrapper/implementation/PLAN.md, docs/app-wrapper/implementation/status.log

Scope: Parent verifies authorized joined C1–C7 and their C0 contract. No implementation gate has been executed at planning time. Branch starts OPEN, blocked on its children.

- [ ] G1: Every required leaf gate is reverified against the joined source revision and actual required environment; no stale evidence, skipped native proof, abandonment or unresolved contract/conflict remains.
  EVIDENCE: ACCEPTED-LIMIT (never met): native suites 23/34/17/25 + 8 checks PASS on the joined bundle d777bae3 (Recheck-1). Leaf CHECKs were NOT re-run through gate-check --reverify; the joined-bundle native/Linux reverify (164 tests, G1-linux-reverify.md) is recorded as the equivalence, and owner (2026-11-29) accepted the C4:G2b and C7:G2 carry-forwards as documented limits.

- [x] G2: A real representative Windows workflow preserves business behavior: upload/start, close during accepted calculation, reopen the same backend/report, download Excel/CSV, return/accept a plan, settle/reopen, then Quit with no owned backend/helper survivors.
  EVIDENCE: MET (qualified; Recheck-2/3): headless 1920x1080/1280x720 light screenshots, real report page, CSV via exportBtn, memory table (parent-C8-native-fix1.md Addendum 2). Qualifications: HTTP-driven actions except CSV; headless Edge not --app pixels/download UX; reopen lands on Monthly upload; sample-size data only; commit-pending after Quit is a documented product limit; 1280x720 clipping to the UI owner (owner accepted).

- [ ] G3: Joined startup/shutdown/control boundaries survive duplicate launch, foreign port, shared data root from another port/checkout, startup Quit, slow upload, rebuild cancellation, backend crash and explicit forced exit without harming unrelated browser processes or silently corrupting accepted data.
  EVIDENCE: MET (qualified; C8-review-1.md Recheck-1, native fix1 bundle d777bae3/probe 0217fddc, evidence/C8/C8-native-fix1, parent-C8-native-fix1.md): 3.1 is four concurrent launches (rc0, 4 opens, 2 distinct HWNDs, 1 backend/listener; warm dup not repeated); 3.2/3.3 roots had no accepted data; 3.6 real rebuild child cancelled by Quit+disconnect; 3.8 product force No/Yes. Superseded earlier text: 3.1-3.5, 3.7, 3.9 ran natively but 3.6 does not exercise rebuild cancel (barrier at accept entry, rc-only assert) and 3.8 force path was probe-driven TerminateProcess (--skip-oper), not the product Quit-timeout/confirm-force dialog; 3.1 cold window count unsupported (launcher log shows 4 opens for 4 launches; 0x80070020 Start Menu repair sharing violation under concurrent launch). Earlier note: all 9 cases 3.1-3.9 PASS natively (C8-native-g3-pass/); 3.6 revision assertion weak (null); power-loss/force limits stated. Original: controlled processes/barriers and before/after metadata fingerprints. Exercise remote UI through a task-owned proxy mount with rewritten Host/loopback peer: ordinary HTML/public routes reveal no lifecycle secret and cannot invoke Quit, while the authorized local action succeeds. Public-route rejection has a positive local-action control. Power-loss/force interruption limits remain explicit.

- [ ] G4: Required launch/pin/group/close/reopen/update behavior works on the Windows versions and browser/profile configurations advertised for release, including real authorized clean Norm coexistence.
  EVIDENCE: ACCEPTED-LIMIT (never met): support narrowed by owner to Windows 10 x64 + Edge default profile (README). Pin session 2026-11-30 (owner-authorized, Addendum 3): pin, cold launch, close-reopen on same backend, Quit-then-pin PASS; in-place pinned-copy repair then intermittent Explorer "Can't open this item" (cause not isolated), stale-AUMID control and update-then-pin not run -> unverified. Update without pin: C7 run10.

- [ ] G5: Final delivery instructions match observed behavior, validation resources are cleaned up, and measurements/limits are reported without unsupported performance or compatibility claims.
  EVIDENCE: ACCEPTED-LIMIT for representative size: README/registration/Quit/update read against observed behavior; measurements are sample-size only (no real-size run, no performance claim); cleanup and business-data check recorded (no task processes/links; live Documents\FSNE listing unchanged; 4 Explorer windows closed during pin cleanup, disclosed); desktop/spike excluded from the commit.

- [ ] G6: The genuine control boundary rejects another existing user/logon/session and an independent remote client, and runtime records survive actual sign-out/sign-in.
  EVIDENCE: ACCEPTED-LIMIT (owner 2026-11-29: not required; unverified, never met). Original: OPEN, NOT PROVEN; carried forward from C4:G2b by reviews/C4-dependency-amendment-review.md. Needs an existing owner-authorized environment; no account/session/security-policy changes are authorized. Anonymous impersonation, synthetic legacy DACL repair and localhost UNC denial are bounded controls only. An explicit recorded release-owner decision may accept a residual limit, but G1 counts must record it unmet/accepted-limit or abandoned, never met; C7 README and G5 must state that cross-session/remote rejection is not verified. No silent waiver.

## Owner decisions recorded 2026-11-29 (session with parent t19y)
- D1 revised: run the taskbar pin session via computer use (screenshots + coordinate clicks); previously skipped. Result recorded below when run.
- C4:G2b and C7:G2 carry-forwards: ACCEPTED as documented limits (owner).
- G6 (second logon/other user, independent remote client, real sign-out/sign-in persistence): NOT required; accepted limit, unverified, stated in README.
- 1280x720 Overview right-card clipping: accepted, belongs to the UI task, not the wrapper.
- D4: release support narrowed to Windows 10 x64 + Edge default profile (README).
Counts rule: these acceptances are counted as accepted-limit, never met.

## Pin session result (2026-11-30, owner-authorized in the 2026-11-29 session)
G4 pin portion: pin/cold launch/close-reopen same backend/Quit-then-pin new backend PASS; in-place pinned-copy repair followed by intermittent Explorer "Can't open this item" on the taskbar icon (cause unisolated) -> pinned-copy repair and stale-AUMID control remain UNVERIFIED (accepted limit per owner, never met). Evidence: evidence/C8/C8-pin-session, parent-C8-native-fix1.md Addendum 3.

## Final counts (Recheck-4)
met 2 (G2, G3; both qualified) / accepted-limit 4 (G1, G4, G5-representative-size, G6) / unmet 0 / abandoned 0. C8 = met with accepted limits, never fully met.

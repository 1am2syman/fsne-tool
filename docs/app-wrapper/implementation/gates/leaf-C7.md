# Gates: C7 registration and checkout updates

OWNS: desktop/registration.py, desktop/assets/**, register-fsne.bat, start-fsne.bat, update.bat, tests/test_launcher_storage.py, .gitignore, README.md, runtime/README.md, docs/app-wrapper/implementation/gates/leaf-C7.md, docs/app-wrapper/implementation/evidence/C7/**

Scope: Reversible user shortcuts and safe checkout updates after C5/C6 VERIFIED. No installer/service/autopin, no business-data removal.

- [x] G1: Relevant launcher/storage/update regression checks pass after intentional entry changes, preserving update stash/cleanup boundaries and external data defaults.
  CHECK: uv run --frozen python -m unittest discover -s tests -p test_launcher_storage.py
  EXPECT: /Ran [1-9][0-9]* tests? in/
  EVIDENCE: MET. 18 tests OK (bundle bbb55747 == worktree); native run10 C8/parent-C7-native.md. Destructive update/clean cases run only in disposable repositories. Source-text assertions do not certify real Windows updater behavior.

- [ ] G2: Actual Windows registration creates correctly branded Desktop/Start/Open/Quit actions and a supported user launcher pin that restarts the backend after Quit; unregister removes only owned shortcuts and preserves data.
  EVIDENCE: PARTIAL (VERIFIED with pin portion transferred to C8:G4, not met): run10 verified registration/readback/repeat/repair by C6 handoff/unregister x2/spaced Unicode checkout; launcher pin restart + pinned-copy repair UNVERIFIED (no pin verb on this Win10); icon by path+ICO test only. Original: read back shortcut target/args/icon/working-directory/AUMID, repeat registration, launch from non-ASCII/spaced checkout and test supported pin before/after update. Record running-window pin separately if tested; do not claim a native executable or automatic pinning exists.

- [x] G3: Actual Windows update refuses hidden/starting/stopping/provisioning instances and ambiguous detection, excludes concurrent launches through its maintenance lock, succeeds after verified Quit, and preserves business data and a working offline cached-dependency launch.
  EVIDENCE: MET (run10, pure cmd+git, no PowerShell: weaker cmd image/lock probes disclosed). Original: use a disposable checkout and test-owned data/shortcuts. Exercise updater-versus-launch race with a controlled barrier, record runtime/process exit, before/after data fingerprints, stale desktop source cleanup and lock lifetime through the update. Dependency-change failure preserves the last working packages; no live repository reset/clean is permitted for validation.

Carry-forward from C4 reviewed dependency split: write only flat regular runtime files. The updater detects cross-logon/session occupancy through the exclusive checkout maintenance lock, never through a successful pipe lookup alone. foreign_instance, force_refused or access-denied mean uncertain detection and must refuse update. C4:G2b/C8:G6 remain required and open. If the release owner explicitly accepts these as residual untested limits, README and C8:G5 must state the limits and cannot claim verified cross-session/remote rejection; counts remain unmet/accepted-limit or abandoned, never met. Existing pinned-copy identity repair is C7:G2/C8:G4 proof, per C1-followup-review.md; C7 is the sole shortcut writer after startup release.


Correction (C8 pin session, 2026-11-30): earlier text that this Windows 10 PC has no pin verb is wrong; Explorer offers "Pin to taskbar" on the shortcut context menu and the pin session ran (evidence/C8 parent-C8-native-fix1.md Addendum 3). Pinned-copy repair remains unverified.

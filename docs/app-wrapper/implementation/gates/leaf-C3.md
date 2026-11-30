# Gates: C3 data-root ownership

OWNS: server/ownership.py, tests/test_storage_ownership.py, docs/app-wrapper/implementation/gates/leaf-C3.md, docs/app-wrapper/implementation/evidence/C3/**

Scope: OS-backed canonical root leases, deterministic acquisition and replacement; needs C0 VERIFIED. No Store wiring here.

- [x] G1: Independent processes cannot acquire conflicting data roots concurrently, and failed multi-root acquisition/switch retains old ownership with no business metadata changes.
  CHECK: uv run --frozen python -m unittest discover -s tests -p test_storage_ownership.py
  EXPECT: /Ran [1-9][0-9]* tests? in/
  EVIDENCE: exit=0; shell=/bin/sh; cwd=/home/acer_vps/.herdr/worktrees/fsne-tool/worktree-app-wrapper; path=8e87fed3ff98/5 entries; output=Ran 17 tests in 0.625s | OK (skipped=3)

- [x] G2: Actual Windows roots cannot bypass ownership through supported case/path aliases, different ports/checkouts or redirected Documents; process death releases the OS lease.
  EVIDENCE: Opus reviews/C3-review-3.md GREEN qualified-helper plus parent read of raw C3/final-native-output.txt (sha 8ded7129...), exact source ownership.py 2b86e189..., tests 78d89b0f...: Windows10 19045 Python3.14.10 17 tests OK skipped=3; case/junction/symlink/death/Unicode keys (e-acute same, others distinct)/abandoned-mutex acquire/separate-checkout and real PROGRA~1 alias lease_conflict. User explicitly accepted redirected Documents as UNTESTED documented limit; symlink alias by inference from retargeting tests; ports covered by key-only identity design (C5 to run two real backends on different ports); UNC/device/ADS rejected, no cross-machine claim. PowerShell host version unrecorded (non-blocking).

- [x] G3: Lease replacement acquires all new roots before settings/state changes or old release, rolls back a conflict, and releases only after writers have stopped.
  EVIDENCE: C3-review-3 helper-level native rollback/inverse/transfer/alias-swap pass. Helper-level only: C5 still owns writer-drain before release, settings/state publication after acquire, and verify_roots after mkdir/rename before writes; C7 README must cover UNC/redirected fail-closed + override.

# Gates: C4 lifecycle and private local control

OWNS: server/lifecycle.py, desktop/control.py, desktop/instance.py, desktop/windows_pipe.py, tests/test_desktop_lifecycle.py, docs/app-wrapper/implementation/gates/leaf-C4.md, docs/app-wrapper/implementation/evidence/C4/**

Scope: State, admission, cancellation, shared startup/bootstrap/install-maintenance locks and bounded private transport; needs C0 VERIFIED. Server orchestration and user dialogs belong to C5/C6.

- [x] G1: Focused behavior checks pass lifecycle, control identity and framing, stale-socket recovery, long-path operation, listener failure, and lock regressions after C4 iteration.
  CHECK: UV_NO_SYNC=1 /home/acer_vps/.local/bin/uv run --frozen python -m unittest tests.test_desktop_lifecycle -v
  EXPECT: /Ran [1-9][0-9]* tests? in/
  EVIDENCE: exit=0; shell=/bin/sh; cwd=/home/acer_vps/.herdr/worktrees/fsne-tool/worktree-app-wrapper; path=c9ba28ca1202/12 entries; output=Ran 23 tests in 3.147s | OK (skipped=2)

- [x] G2a: Actual Windows single-host helper control allows the intended user/logon, denies anonymous-token controls, uses verified protected runtime/pipe descriptors, refuses reparse/contention hazards, and bounds malformed/slow clients.
  EVIDENCE: Decisive pre-R2-1 transcript native-transcript-final-verified.txt (2f0ef02f93867bc3058b545d7652042c1a5ae88bdeeb0e9d02b53ab1076c3d58) passed all single-host checks on 3a81fdfe... (`Ran 23 tests, OK (skipped=12)`, `SUMMARY unittest=0 native_probe=0 native_followup=0`, `C4_NATIVE_RUNNER_EXIT=0`). Post-R2-1 hash-locked bundle ready for parent rerun: c4.zip (b87292790c894727f4d79e02a682953077dbbd469ff28f85da101cc089e8819f) + run_native.ps1 (9fce18e1e79ded3742f5ce5feeb603ffb6706596fea911c46813e3637d92ac2e) on http://100.75.179.120:39471/. Parent moved the ordinary-HTTP credential/control audit to C5:G6 and C8.

- [x] G3: Control status distinguishes request accepted, stopping, stopped and process exit; graceful timeout never silently forces termination or claims a hung backend remains responsive. Shared startup/bootstrap/maintenance locks obey the frozen ordering and refuse simultaneous maintenance/bootstrap.
  EVIDENCE: Linux checks pass (23 tests, 2 Windows skips); parent t19y natively verified Windows process-death lock release (maintenance_shared, startup, provisioning, record lock), overlapping shared handoff, bidirectional Python/PowerShell exclusive lock conflict, 6 suspended-backend timeouts + retained-handle force + exhausted-budget force_refused, and graceful stopped vs actual process exit. Awaiting parent/reviewer final gate signoff on exact final hashes in docs/app-wrapper/implementation/evidence/C4/handoff.md.

- [ ] G2b: Genuine different-user/logon/session and independent-remote clients are rejected, and actual sign-out/sign-in persistence works.
  EVIDENCE: OPEN, NOT PROVEN. Anonymous denial, synthetic legacy-logon DACL repair and localhost UNC error5 are controls, not substitutes. Required release evidence is mirrored in C8:G6. Approved scheduling split reviews/C4-dependency-amendment-review.md permits helper acceptance only on G1/G2a/G3 after source R2-1 correction/reverification; full C4 release stays open. No new account/session/security-policy changes authorized.

Parent acceptance: helper-VERIFIED G1/G2a/G3 after reviews/C4-review-2.md post-R2-1 CODE_GREEN addendum. Current control319705f39c1e8209ba31b5aec762dd842abdf92522c9df066100ef51bf995f6a, windows_pipec1ca26a45483f930a2f67a91820cb50dfb220637c77d67ed4d9b1b2bbdf78e7f, testsf718e401e6eabb10a5bb4832d1fd47360a7d90b22908cab9e8a9a4c88421966a. Decisive native-transcript-post-R2-1.txt SHAf66d916d577cd241fe5b4b3278eabac2e2f449f951c669de10d4c991428a6536 (parent byte-hash verified), exact source/hash-locked bundled Windows run:23testsOK12Linuxskips, bothprobesexit0,cleanaggregate0. Parent Linuxrerun23OK2Win skips3.164s; reviewer independentG1/pyrightL+W0err. Windowsmalformed-record guard verified by source;4variant regressionPOSIX. G2b remains unproven requiredreleaseitem, not met.

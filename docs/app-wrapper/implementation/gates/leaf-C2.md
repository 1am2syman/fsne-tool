# Gates: C2 owned children and Windows Job Object

OWNS: desktop/processes.py, desktop/windows_jobs.py, tests/test_desktop_processes.py, docs/app-wrapper/implementation/gates/leaf-C2.md, docs/app-wrapper/implementation/evidence/C2/**

Scope: One stdlib child ownership helper; needs C0 VERIFIED. New focused tests protect actual cancellation/reap/error behavior, not method names.

- [x] G1: Focused process checks execute nonzero cases and pass cancellation, timeout, failed-start and reap behavior without orphaning their controlled children.
  CHECK: UV_NO_SYNC=1 /home/acer_vps/.local/bin/uv run --frozen python -m unittest discover -s tests -p test_desktop_processes.py
  EXPECT: /Ran [1-9][0-9]* tests? in/
  EVIDENCE: exit=0; shell=/bin/sh; cwd=/home/acer_vps/.herdr/worktrees/fsne-tool/worktree-app-wrapper; path=c9ba28ca1202/12 entries; output=Ran 34 tests in 7.730s | OK (skipped=20)

- [x] G2: Actual Windows suspended-assignment flow contains child and grandchild before execution, kills owned children on backend-owner termination, and keeps an unrelated browser/control process alive.
  EVIDENCE: Independent Opus reviews/C2-review-3.md GREEN helper-only with R1-R3 closed. Exact source processes.py 3cf166e1c6edce08063df0e5559edf815740c27fb7a26f99f038df59544b1427; windows_jobs.py 639aa44868f53dd4e109e6167fae59853b6f848891328f394131de389b942791; tests fa76f4d5c033e36061a4f2f378873348ee83c1e3262ace1d356f1cea9fd58aaa. Bundled Windows Python3.14.10 native suite34total/26executed/8POSIXskips exit0 in C2/native-unittest-review2.txt: assignment-before-resume fault/positive marker, sibling preservation, backend outside specific job, noninheritance, capture/grandchild natural exit. Parent reproduced exact-hash suite and owner-death probe; C8/parent-C2-owner-death.ps1, -output.txt and parent-C2-death-ready.json retain specific outer/inner membership+creation checks, child/grandchild handle waits[0,0], conhosts15876/10644 gone, unrelated control14900 alive. This certifies helper behavior on recorded Windows10 build19045 only; application callsites remain C5/C8.

- [x] G3: Actual Windows Python, uv and Git child shapes work with file/capture/DEVNULL streams and produce no console flash; the backend remains outside its children-only job.
  EVIDENCE: C2/review2-native.md with corrected historical artifact provenance, exact probe94a8a3b0658e20f3688519a9d3c437356dced22cbf868264ee8a63a53d440bf4 and final JSON/transcript. Five repetitions Python/uv/Git capture/file/discard plus loopback401 Git prompt control, direct sanity and5/5 short job-grandchild controls observed; no unresolved/unclassified/test console events. Parent independently reproduced suite+probe; C8/parent-C2-native.md and full parent-C2-no-flash-results.json show130identities/10control events and no later owned console events. Reviewer accepted attribution with both client/conhost window owners and documented nonlossless/ConsoleWindowClass-only limits. PythonW inherit fails closed versus Python positive control. No full application callsite or nonconsole credential-dialog claim; C5/C8 remain required.

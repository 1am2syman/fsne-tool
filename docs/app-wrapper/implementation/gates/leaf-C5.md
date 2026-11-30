# Gates: C5 integrated backend lifecycle

OWNS: start.py, server/__main__.py, server/app.py, server/runs.py, server/action_plans.py, server/storage.py, tests/test_server.py, tests/test_storage_api.py, tests/test_action_plans.py, tests/test_runtime.py, tests/test_form_config.py, tests/test_fsne_month.py, tests/test_run_export_regression.py, tests/test_saved_report_cache.py, ui/onboarding.js, ui/storage.js, ui/render.py, ui/template.html, ui/index.html, docs/app-wrapper/implementation/gates/leaf-C5.md, docs/app-wrapper/implementation/evidence/C5/**

Scope: Join C2/C3 VERIFIED and C4 helper-VERIFIED (G1/G2a/G3 with R2-1 corrected and independently reverified). C4:G2b remains OPEN and required in C8:G6 under reviews/C4-dependency-amendment-review.md; C5 cannot certify its cross-session/remote properties. One writer owns existing server/Store files. Add only behavior regressions for changed concurrency/ownership/routes; do not run broad e2e/calculation suites.

- [x] G1: Server behavior checks pass, including duplicate/foreign-port startup before recovery, stopping admission, staged-upload cancellation/revalidation and configured-prefix/root route compatibility.
  CHECK: uv run --frozen python -m unittest discover -s tests -p test_server.py
  EXPECT: /Ran [1-9][0-9]* tests? in/
  EVIDENCE: exit=0; shell=/bin/sh; cwd=/home/acer_vps/.herdr/worktrees/fsne-tool/worktree-app-wrapper; path=82e9e0b0aac1/4 entries; output=Ran 22 tests in 6.414s | OK

- [x] G2: Storage checks pass real reconfiguration integration: denied target ownership changes neither settings nor active roots; successful switch keeps leases until admitted work finishes.
  CHECK: uv run --frozen python -m unittest discover -s tests -p test_storage_api.py
  EXPECT: /Ran [1-9][0-9]* tests? in/
  EVIDENCE: exit=0; shell=/bin/sh; cwd=/home/acer_vps/.herdr/worktrees/fsne-tool/worktree-app-wrapper; path=82e9e0b0aac1/4 entries; output=Ran 10 tests in 2.077s | OK

- [x] G3: Action-plan checks pass cancelled/failed staging without publishing partial results, stale-revision rejection and completion of an entered short publication before ordinary shutdown.
  CHECK: uv run --frozen python -m unittest discover -s tests -p test_action_plans.py
  EXPECT: /Ran [1-9][0-9]* tests? in/
  EVIDENCE: exit=0; shell=/bin/sh; cwd=/home/acer_vps/.herdr/worktrees/fsne-tool/worktree-app-wrapper; path=82e9e0b0aac1/4 entries; output=Ran 4 tests in 0.218s | OK

- [x] G4: Relevant bundled-runtime/provisioning checks still pass after routing child creation through C2; unchanged dependencies skip uv, and failure preserves the previous package installation.
  CHECK: uv run --frozen python -m unittest discover -s tests -p test_runtime.py
  EXPECT: /Ran [1-9][0-9]* tests? in/
  EVIDENCE: exit=0; shell=/bin/sh; cwd=/home/acer_vps/.herdr/worktrees/fsne-tool/worktree-app-wrapper; path=82e9e0b0aac1/4 entries; output=Ran 7 tests in 0.430s | OK (skipped=1)

- [x] G5: The actual Windows backend starts containment before provisioning, exclusively binds before Store recovery, reports usable nonce-checked readiness, and quits without live owned children, request writers or worker threads before releasing data leases.
  EVIDENCE: Parent native Windows PowerShell 5.1 interactive run6 on final source (pkg zip 3d2c0e02a36c856a9851bd1e94096f48d315b54d5ee5580dae6d0be7d296442b, manifest 3fa8da9d002ef29b, runner f42abcc2): focused suites + lifecycle probes passed (idle Quit desktop+server, startup Quit exit 0, provisioning failure roots untouched, pipeline child reaped/cancelled/leases reacquired, request-thread rebuild frozen unchanged, native picker visible 1->0, stalled-download Quit), both sentinels, no leftover processes; evidence/C8/parent-C5-native-fixes-run6.md. Fresh Opus recheck CODE_GREEN (reviews/C5-review-1.md addendum R1-1): G5 PASS-qualified backend scope. Open and NOT claimed: C6/C8 hidden launch and browser survival, C4:G2b other-logon, real Norm. Residual R1/R2 non-blocking.

- [x] G6: The joined /fsne/ app path, legacy root and an external proxy mount support actual report/query navigation, assets, upload and downloads without breaking existing frozen data or granting desktop control; ordinary HTTP content exposes no lifecycle credential or Quit/force authority.
  EVIDENCE: Task-owned Linux live server and separate local reverse proxy: check-routes.py passed root, /fsne and /mount/fsne queries, HTML, JS GET/HEAD, errors, upload, workbook download, nonce/private-marker absence and 404 HTTP quit/force; frozen sample Parquet SHA unchanged (hc c5-route-final). Isolated Chromium clicked Overview, movement and batch without runtime exceptions (hc c5-browser-nav-poll). Fixture uses real saved report data, with empty optional-report placeholders. See docs/app-wrapper/implementation/evidence/C5/portable-verification.md; no UI/template changes.

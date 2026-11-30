# Narrow C5 naming-fixture amendment

Parent authorizes one additional change in C5-owned tests/test_run_export_regression.py:naming: send `{"override_unsettled": true}` in the synthetic start request, retain the new assertion that its response is200, and preserve the filename/run-date/restart assertions.

Parent also authorizes `export()` to remove only the fixture's `saved-0000.parquet` before rewriting `saved-0000.xlsx` in the duplicate-retry case. Frozen Parquet is authoritative and rewriting the workbook does not invalidate it. The assertions and production behavior are unchanged.

Reason: this fixture uses isolated empty shared history. HEAD server/runs.py already required a previous settled month or explicit override; no production business rule was introduced by C5 here. The HEAD naming fixture ignored the POST status and could pass from its pre-seeded start timestamp even though actual start failed. Explicit override makes the synthetic request valid and the response assertion meaningful. This amendment is restricted to the fixture request, not production calculation or settlement behavior. Existing mandatory-lease cleanup/restart amendments remain in scope.

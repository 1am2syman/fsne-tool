# C5 cache publication seam amendment

Parent approved narrow ownership of `src/saved_reports.py`, `src/evolution.py`, and targeted tests to put lifecycle and lease checks immediately around lazy cache publication. This covers adjacent Excel-to-Parquet repair and evolution cache writes reached by ordinary GET/HEAD requests. The original C5 scope excluded these modules.

`src.saved_reports.publication_hook` is an optional context-local hook; with no hook installed, its scope is a no-op. The server installs it only for an admitted request. Each bounded cache replacement verifies current root leases and enters publication; afterward the request returns to cancellable staging. Failed/cancelled staging removes temporary artifacts, and optional eviction is skipped on shutdown. The hook does not change the process-wide cache directory policy, schemas, calculations, or dependencies.

Evidence: `tests/test_saved_report_cache.py` checks the existing repair/reuse/failure behavior and shutdown before repair publication; targeted `tests/test_evolution.py` checks cache behavior, graph bytes with and without the hook, and cancellation before graph publication. Run and native evidence must be recorded in the gate ledger after validation; this note is not itself a gate certificate.

# Action plan cycle: upload, settle, final view

The original lifecycle acceptance evidence is recorded in [acceptance gates](../ACTION_PLAN_GATES.md) and `validation-artifacts/action-plan/`. The reviewed return and classification rules below supersede the original upload checks; see [Classification integrity](classification-integrity.md) for the current contract and verification.

## Why

Each month the run's Excel goes to the sales team, who fill `action_plan` and `mitigation_status` beside the `lm_` columns and send it back. Today that file reaches the tool only by hand: someone deletes the `lm_` columns, drops the file into `history/` and re-runs. Until then the dashboard shows last month's statuses carried forward by batch key, with nothing on screen saying so.

This change makes the round trip a first-class part of a run and makes it visible which view a reader is looking at.

## Run lifecycle

| State | Trigger | "Open results" label | Tab flag | History |
| --- | --- | --- | --- | --- |
| Provisional | Run completes | Pre-action plan view | Pre-action plan view: calculated from current report (N classified, M unclassified) | Nothing written to `history/` |
| Plan uploaded | Sales file uploaded | Action plan view (not settled) | Action plan view (not settled) | Nothing written to `history/` |
| Settled | "Settle month" confirmed | Final view | Final view | Written to the configured history folder; committed locally when it lives inside a Git repository |

The state is stored in the run's metadata (state, upload time, uploader, file name, check counts, settle time, settler, commit result). Every label and flag is derived from it.

## Runs page

- The "Excel" action is renamed "Action plan input file".
- "Open results" takes the label for the run's state. If that run is already in the browser's address bar, the link reloads its saved dashboard and opens Overview. After pulling this change, refresh the browser; no server restart is needed.
- "Upload action plan" is available on a completed run that is not settled. Uploading again replaces the previous upload.
- "Settle month" is available on a completed run that is not settled.
- "Reopen" is available on a settled run.
- Anyone using the app may upload, settle and reopen.

## Action plan input file

- Same rows and columns as today: the report, `lm_action_plan`, `lm_mitigation_status`, `action_plan`, `mitigation_status`.
- `lm_action_plan` and `lm_mitigation_status` hold the previous calendar month's settled values matched by exact `batch_index` (matching the Rescue, Rebalance and Loading-Watch action plan pages).
- `mitigation_status` has a dropdown (`Actionable`, `Not actionable`, `Incorrect Stock`, `RSL>10M_Good stock`). Before acceptance, unaccepted rows start with a Rule A calculation-merit status from the finalized report (`RSL>10M_Good stock` when `rsl_days > 300` with zero Exposure and LND in both units; `Not actionable` for positive risk at `rsl_days <= 90`; `Actionable` for positive risk at `rsl_days > 90`; blank `Unclassified` when evidence is insufficient).
- `action_plan` starts blank on unaccepted rows (never copied from `lm_action_plan`). Current-month meeting draft notes (`plan_notes.json`) overlay unaccepted rows as a coherent `(action_plan, mitigation_status)` pair.
- Every column except `action_plan` and `mitigation_status` is locked.
- A hidden identity binds the exact download to this run, frozen report, accepted revision, draft-note stamp and policy version. Keep it when returning the file. Accepted labels, remarks and explicit clears—from either an accepted workbook or an in-app conflict resolution—survive fresh downloads.

## Upload and direct conflict resolution

- One file, as returned by sales. Nobody removes the `lm_` columns by hand.
- Entry columns are joined to the run's frozen facts by `batch_index`. Identity columns are validated against the server's exact exported baseline. Protected numeric edits are listed and ignored; sorting and Excel precision noise do not count as semantic changes.
- The file must hold exactly the run's batches: the set of `batch_index` values equals the run's, with none missing, none extra and none repeated. Row order does not matter.
- Before acceptance, one review table shows current versus proposed classifications, frozen amounts, provenance, issues and routine remark edits. Every new, changed, cleared, unknown or contradictory classification needs an explicit Keep, Use proposed or Set status decision. Nothing is selected by default. A partly filled plan is acceptable after its required decisions are resolved.
- Blocking: untagged/stale/wrong-run files, changed identities or columns, duplicate/missing/extra batches, unresolved decisions, and new inconsistent Good stock labels. Unknown labels must be resolved to a recognized status or explicitly retained as Unclassified.
- An unchanged inherited or retained Good conflict still needs review. Keeping it requires a reason and leaves settlement blocked. Correcting it changes classification only; frozen risk amounts remain intact.
- **Direct in-app conflict resolution:** When an unsettled run has Good stock conflicts, the run card shows the live conflict count (instead of "Ready to settle") with a **Resolve conflicts** button, and the settlement blocker links directly to the same in-app modal (`GET /api/runs/<id>/conflicts`, `POST /api/runs/<id>/conflicts/resolve`). Conflicts are sorted by frozen exposure descending and display current status & source provenance, secondary prior-month context (falling back to `history/saved-*.xlsx` on older snapshots), frozen Exposure/LND (with honest unavailable/missing-row coverage), dedicated Rule A calculated merit, and full multi-reason conflict issues. Reviewers can resolve rows individually or in bulk with a shared reason and Undo, and publish through the same atomic revision journal and `plan-audit.json` (`source: "in_app"`). Real remarks stay intact while Good-stock placeholder remarks (`RSL>10M_Good stock`) clear automatically on resolution (preserving the original text in the audit). Resolving conflicts in-app advances `accepted_revision` without altering `plan_state` (`provisional` stays `provisional`; `plan_uploaded` stays `plan_uploaded`) or creating/overwriting `accepted-plan.xlsx`, and provisional downloads keep untouched rows open to draft-note overlays.
- Acceptance and in-app conflict resolution stage the complete snapshot, movement, dashboard, caches and audit revision, recheck the revision/source identity, then publish under a durable recovery journal and reader lock. The numeric report and earlier snapshots are not recalculated. A fresh download reflects resolved entries; the archived returned workbook remains a proposal.

## Settle month

- Confirmation shows the month, batch count, blank statuses, Unclassified exposure amounts (BDT and KL), per-unit measurement coverage and classification conflicts. Every unresolved Good stock conflict blocks settlement and offers direct in-app resolution.
- Settling with no plan uploaded is allowed behind a stronger confirmation, so a month where sales never responds does not block the next one. The settled file holds the run's current calculated and reviewed statuses (with blank remarks unless accepted).
- One settled run per calendar month. Settling a run archives the month's other runs.
- Settling writes the run's complete frozen snapshot to `<history folder>/<report date>.parquet` and an Excel export to `<history folder>/<report date>.xlsx` (`Documents/FSNE/history` by default; change it on the Storage page or with `FSNE_HISTORY_DIR`). When that folder lives inside a Git repository, both files and any replaced exports for that month are committed locally together; otherwise the files are written without a commit. It never pushes.
- When a commit is expected and fails (no git, no identity, any other error), the run stays settled and shows "settled, not committed".
- The run's snapshot is the authority. New runs retain both `snapshot.parquet` and `snapshot.xlsx`, including accepted statuses and remarks. Shared history readers prefer the Parquet record beside an Excel export; older Excel-only months still work. New runs freeze both formats before queueing. Replacing a settlement removes both formats of the old shared record, and reopening removes both formats of the current one. Existing months are not automatically converted or recalculated.

## Reopen

- Needs a confirmation.
- Returns the run to "plan uploaded" (or "provisional" if it was settled without a plan), removes its settled history file (in a new local commit when the history folder lives inside a Git repository), and marks later runs built on that month as out of date.

## Next month

- Start run stops when the previous calendar month has no settled history.
- An explicit override starts the run anyway. Its `lm_` columns are empty and no statuses are carried over.
- Files already in `history/` when this ships (February to September 2026) count as settled.

## Out of scope

- Pushing to a remote.
- Several returned files per month, or merging files.
- Arbitrary free-form status editing outside returned-plan review and in-app Good-stock conflict resolution. Reviewers resolve returned proposals in the review table and current Good-stock conflicts in the in-app resolver. Plan notes overlay unaccepted workbook entries; differing notes remain unapplied proposals once a revision is accepted. See [action-plan-pages.md](action-plan-pages.md).
- Roles or permissions.

## Original lifecycle acceptance gates

These record the original release. For current upload identity, review decisions and publication recovery, use the verification suites in [Classification integrity](classification-integrity.md).

- [x] A1: A completed run shows "Action plan input file" and "Pre-action plan view"; every dashboard tab carries the pre-action plan flag with the carried and unlabelled counts.
- [x] A2: The input file has a dropdown on `mitigation_status` and rejects edits to every other column except `action_plan`.
- [x] A3: Uploading the returned file with rows sorted, numbers altered and `lm_` columns present yields a snapshot whose report columns equal the run's own report and whose two entry columns equal the file's.
- [x] A4: The pre-accept check reports correct counts for matched batches, blank remarks, blank statuses and unrecognised statuses on a prepared file, and a file with blank remarks is accepted.
- [x] A5: A file with one batch removed, one batch added, a duplicate `batch_index`, a missing entry column or a different report date is refused, names the offending batches, and leaves the run unchanged.
- [x] A6: After upload the run shows "Action plan view (not settled)" on the button and every tab, the movement view reflects the uploaded statuses, and `history/` is unchanged.
- [x] A7: Settle writes exactly one file to `history/`, creates one local commit containing only that file, pushes nothing, and the run shows "Final view" everywhere.
- [x] A8: Settle with git unavailable leaves the run settled, the history file written, and shows "settled, not committed".
- [x] A9: Settling a second run of the same month archives the first and leaves one history file for that month.
- [x] A10: Settling with no upload requires the stronger confirmation and produces a history file with the carried-over statuses.
- [x] A11: Reopen restores the earlier state, removes the history file in a local commit, and flags a later run built on that month as out of date.
- [x] A12: Start run is refused when the previous month is unsettled; the override runs with empty `lm_` columns and no carried statuses.
- [x] A13: With the existing `history/` files and no settled flags, a new run for the following month starts without the override.
- [x] A14: Widescreen screenshots of the runs page in all three states and of one dashboard tab in each state are reviewed.

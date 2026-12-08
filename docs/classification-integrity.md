# Classification integrity

Returned workbooks propose classification changes. They do not replace accepted labels until the reviewer makes the required decisions and accepts the complete revision.

## Baseline and return

The dashboard and input workbook use one working baseline. Exact batch identity takes precedence. A shortened physical batch key can carry a prior entry only when it identifies one complete status/remark pair; ambiguous pairs remain blank with a planning issue. Status and remark values are never independently combined from different prior rows. Draft notes fill blank entries; a differing note is shown as an unapplied proposal. Accepted entries, including explicit clears, survive regenerated downloads.

Each download contains a hidden identity bound to its run, final frozen report digest, accepted snapshot revision, draft-note stamp and policy version. The server retains that exact export baseline. Download a fresh file after acceptance or changed notes. Untagged, stale and wrong-run returns are rejected. Row sorting and normal Excel numeric precision do not produce changes. Identity edits are rejected; edits to protected numeric cells are listed and ignored.

The review compares the proposal with accepted entries as well as the exported baseline. An unchanged inherited contradiction therefore still needs attention. New, changed, cleared and unknown classifications require explicit decisions. Plan remarks are routine edits and are accepted independently of the classification choice.

| Choice | Result |
| --- | --- |
| Keep accepted | Retain the accepted status. Keeping a pre-existing Good conflict requires a reason and still blocks settlement. An unknown accepted label becomes Unclassified, with its original text retained in the audit. |
| Use proposed | Accept the returned recognized status. A new Good label inconsistent with frozen facts is refused. |
| Set status | Choose a canonical status or Unclassified, with a reason. The same Good consistency rule applies. |

Grouped approval applies only to eligible routine classification changes, after an explicit user action. Nothing is selected by default. Review decisions belong to one check token; the server revalidates the token and source revision at commit. No partial set of decisions becomes a live report.

## Risk accounting

Known calculated Exposure and LND remain visible across classifications. A Good-labelled row with positive risk, unavailable risk measures or incomplete available calculation inputs is shown as **Classification conflict**. Blank and unknown statuses appear as **Unclassified**. Neither category silently removes known risk. The original label and remarks remain available in source records and decision audits.

Good consistency checks both BDT and KL independently, including LND. A rounded zero in one unit cannot cancel a positive amount in the other. Non-finite values are unavailable. No chart drawing threshold defines business zero. Snapshot diagnostics include per-unit known and missing amounts, conflicts, unknown statuses and incomplete inputs. Known partial sums remain visible with missingness coverage. Movement shows known saved amounts and comparisons while disclosing scoped missing values by month whenever the selected categories and RSL groups include missing rows. CSV and XLSX include the window-wide missing-row counts.

Overview, status reports, ordinary Exposure/LND evolution and selected facts read the same frozen snapshot amounts and category policy. New runs finalize the current snapshot after the final inference is built. Existing completed runs upgrade derived report caches from their own private snapshots; settled months and frozen prices are not recalculated. The >10M cohort retains its separate membership definition.

A classification-only change moves an unchanged amount between categories. It does not manufacture an increase or reduction. An unavailable earlier amount is not a measured increase, and an unavailable later amount is not a measured reduction. Evolution discloses omitted tiny drawing amounts, unavailable coverage and finite negative amounts separately from the positive flow graph.

Outcome percentages describe **observed reductions**, not proven sales or plan success. The Overview headline uses the Sales push, Rotation and Strategic Misc planned categories and explicitly states their coverage of all categories. Scope exits and unavailable amounts remain outside observed reduction. Action-plan cohort payloads additionally carry planned opening, capped remaining amount, separate increases and per-unit missingness. Exact last-month rows retain their own plan and dimensions when several rows share a physical key. Allocation is proportional, not physical item tracking; distinct batch counts are not additive across category groups.

## Publication and recovery

Acceptance builds a complete private candidate: snapshot formats, movement, dashboard and graph caches, metadata and decision audit. It preserves the previous accepted bundle, writes a durable publication journal and installs the candidate while holding the store lock. Readers recover a committed journal before reading; a recovery failure makes the run temporarily unavailable. No reader is allowed to observe a mixed accepted revision. A journal is the commit point; several file replacements are not assumed atomic.

`plan-audit.json` and `decision-history/<revision>.json` record who accepted which before/proposed values, decision, reason, protected edits and source identity. `accepted-plan.xlsx` archives the returned proposal; it is not the resolved final workbook. A fresh input-file download reflects resolved accepted entries. Good conflicts may be explicitly retained for an unsettled draft, but settlement refuses every unresolved Good conflict.

Run reads hold the store lock while resolving their revision. Lazy dashboard slices carry the shell’s accepted revision and reload the page if that revision has changed. Bundled sample preparation uses a separate lock and starts when a sample report is opened. Older archives with insufficient inputs still serve readable report pages and explain unavailable historical plan outcomes in the dashboard and workbook. Restart the backend and refresh the browser after installing these changes. POSIX directory entries are fsynced. Windows retains file flushes and same-volume replacements; Python does not provide equivalent directory fsync there.

## Verification

The classification suites cover ambiguous baselines, immutable return identity, decision validation, frozen facts, both units and unavailable values, classification-only transitions, planned subsets and failure injection around publication. `tests/test_classification_integration.py` runs the real frozen dashboard rebuild through acceptance and verifies prior history/report bytes, repeat exports and settlement blocking. `tests/plan_review.test.cjs` covers the review model; `tests/plan_review_browser.cjs` exercises the rendered review dialog at a widescreen laptop size. Project UI validation uses light mode only.

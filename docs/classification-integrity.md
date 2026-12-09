# Classification integrity

Returned workbooks propose classification changes. They do not replace accepted labels until the reviewer makes the required decisions and accepts the complete revision.

## Baseline and return

The dashboard and input workbook share one working baseline (`server/plan_baseline.py`). Prior-month reference columns (`lm_action_plan`, `lm_mitigation_status`) use an exact `batch_index` match against the latest settled report in the previous calendar month, matching the planning pages (`src/rescue.py`).

For unaccepted rows, `mitigation_status` starts from a deterministic Rule A calculation over the finalized current report (`src/classification.py:suggest_status`):
- `RSL>10M_Good stock`: finite `rsl_days > 300`, valid required stock inputs, and finite zero Exposure and LND in both BDT and KL (with the fresh-stock absent-demand exception kept visible in `incomplete_input_rows`).
- `Not actionable`: known positive Exposure or LND with no negative/nonfinite risk anomaly and finite `rsl_days <= 90` (including expired stock).
- `Actionable`: known positive Exposure or LND with no negative/nonfinite risk anomaly and finite `rsl_days > 90`.
- Blank (`Unclassified`): insufficient or contradictory evidence (missing RSL, zero KL with unavailable BDT, negative/nonfinite risk, or `rsl_days <= 300` with zero risk).

Unaccepted `action_plan` remarks start blank and never copy `lm_action_plan`. Current-month meeting draft notes (`plan_notes.json`) overlay unaccepted rows as a coherent `(action_plan, mitigation_status)` pair. Once a revision is accepted (through workbook review or in-app conflict resolution), accepted entries—including explicit clears—always win over calculated defaults and draft notes; differing notes are surfaced as unapplied `note_proposed_status` / `note_proposed_plan` proposals.

Each download contains a hidden identity bound to its run, final frozen report digest, accepted snapshot revision, draft-note stamp and policy version (`POLICY_VERSION = 3`). The server retains that exact export baseline. Download a fresh file after acceptance, in-app resolution or changed notes. Untagged, stale and wrong-run returns are rejected. Row sorting and normal Excel numeric precision do not produce changes. Identity edits are rejected; edits to protected numeric cells are listed and ignored.

The review compares the proposal with accepted/current entries as well as the exported baseline, and carries server-computed `good_valid`, `suggested_status`, `rsl_days`, `lnd_fc_*` and `lm_*` fields so the browser never guesses Good-stock eligibility. Valid sales overrides (such as `Actionable` ↔ `Not actionable` ↔ `Incorrect Stock` or clears) trigger explicit review and are valid once approved; only contradictions with frozen facts constitute Good-stock **Classification conflicts** that block settlement. Plan remarks are routine edits and are accepted independently of the classification choice.

| Choice | Result |
| --- | --- |
| Keep accepted | Retain the accepted status. Keeping a pre-existing Good conflict requires a reason and still blocks settlement. An unknown accepted label becomes Unclassified, with its original text retained in the audit. |
| Use proposed | Accept the returned recognized status. A new Good label inconsistent with frozen facts is refused. |
| Set status | Choose a canonical status or Unclassified, with a reason. The same Good consistency rule applies. |

Grouped approval applies only after an explicit user action, with nothing selected by default: routine classification changes use one grouped action, and valid resolutions of pre-existing Good stock conflicts use a separate explicit grouped action. Unresolved conflicts and unrecognised statuses still require individual decisions. Review decisions belong to one check token; the server revalidates the token and source revision at commit. No partial set of decisions becomes a live report.

## Risk accounting

Known calculated Exposure and LND remain visible across classifications. A Good-labelled row with positive risk, unavailable risk measures, `rsl_days <= 300` on a full report, or incomplete required calculation inputs is shown as **Classification conflict**; validator (`annotate`) and suggester (`suggest_status`) share the same `good_eligible` predicate. On fresh >10M stock (`rsl_days > 300`), genuinely absent secondary-sales history (null or blank `avg_sec_m`) has zero calculated risk under the FSNE schedule, so it stays visible in `incomplete_input_rows` coverage without turning Good stock into a conflict; corrupt, negative or non-finite demand rates and missing demand at `rsl_days <= 300` still conflict. Blank and unknown statuses appear as **Unclassified**. Neither category silently removes known risk. The original label and remarks remain available in source records and decision audits.

Good consistency checks both BDT and KL independently, including LND. A rounded zero in one unit cannot cancel a positive amount in the other. Non-finite values are unavailable. No chart drawing threshold defines business zero. Snapshot diagnostics include per-unit known and missing amounts, conflicts, unknown statuses and incomplete inputs. Known partial sums remain visible with missingness coverage. Movement shows known saved amounts and comparisons while disclosing scoped missing values by month whenever the selected categories and RSL groups include missing rows. CSV and XLSX include the window-wide missing-row counts.

Overview, status reports, ordinary Exposure/LND evolution and selected facts read the same frozen snapshot amounts and category policy. New runs finalize the current snapshot after the final inference is built. Existing completed runs upgrade derived report caches from their own private snapshots; settled months and frozen prices are not recalculated. The >10M cohort retains its separate membership definition.

A classification-only change moves an unchanged amount between categories. It does not manufacture an increase or reduction. An unavailable earlier amount is not a measured increase, and an unavailable later amount is not a measured reduction. Evolution discloses omitted tiny drawing amounts, unavailable coverage and finite negative amounts separately from the positive flow graph.

Outcome percentages describe **observed reductions**, not proven sales or plan success. The Overview headline uses the Sales push, Rotation and Strategic Misc planned categories and explicitly states their coverage of all categories. Scope exits and unavailable amounts remain outside observed reduction. Action-plan cohort payloads additionally carry planned opening, capped remaining amount, separate increases and per-unit missingness. Exact last-month rows retain their own plan and dimensions when several rows share a physical key. Allocation is proportional, not physical item tracking; distinct batch counts are not additive across category groups.

## Publication, in-app resolution and recovery

Both workbook acceptance (`POST /api/runs/<id>/action-plan/accept`, `source: "workbook"`) and direct in-app conflict resolution (`POST /api/runs/<id>/conflicts/resolve`, `source: "in_app"`) use one atomic revision publisher (`ActionPlanCycle._publish_revision`). Each publication builds a complete private candidate (snapshot formats, movement, dashboard and graph caches, live classification summary, metadata and decision audit), preserves the previous accepted bundle, writes a durable publication journal and installs the candidate while holding the store lock. Readers recover a committed journal before reading; no reader observes a mixed revision.

`plan-audit.json` and `decision-history/<revision>.json` record `source` (`workbook` or `in_app`), who accepted which before/proposed values, decision, reason, protected edits and source identity. `accepted-plan.xlsx` archives only the returned sales proposal and is never created or overwritten by an in-app conflict resolution. In-app resolution advances `accepted_revision` while keeping `plan_state` (`provisional` stays `provisional`; `plan_uploaded` stays `plan_uploaded`), and fresh downloads preserve resolved entries whenever `accepted_revision` or `plan_upload` is set. The run card surfaces live snapshot conflict and Unclassified counts/amounts from the current published snapshot rather than stale upload counts, and links directly to the in-app resolver alongside the settlement blocker. Good conflicts may be explicitly retained during workbook review for an unsettled draft, but settlement refuses every unresolved Good conflict.

Run reads hold the store lock while resolving their revision. Lazy dashboard slices carry the shell’s accepted revision and reload the page if that revision has changed. Bundled sample preparation uses a separate lock and starts when a sample report is opened. Older archives with insufficient inputs still serve readable report pages and explain unavailable historical plan outcomes in the dashboard and workbook. Restart the backend and refresh the browser after installing these changes. POSIX directory entries are fsynced. Windows retains file flushes and same-volume replacements; Python does not provide equivalent directory fsync there.

## Verification

The classification suites cover ambiguous baselines, immutable return identity, decision validation, frozen facts, both units and unavailable values, classification-only transitions, planned subsets and failure injection around publication. `tests/test_classification_integration.py` runs the real frozen dashboard rebuild through acceptance and verifies prior history/report bytes, repeat exports and settlement blocking. `tests/plan_review.test.cjs` covers the review model; `tests/plan_review_browser.cjs` exercises the rendered review dialog at a widescreen laptop size. Project UI validation uses light mode only.

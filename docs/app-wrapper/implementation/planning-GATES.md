# Gates: implementation planning deliverable

OWNS: docs/app-wrapper/implementation/**, docs/app-wrapper/proposal.md

Scope: Save an actionable parallel implementation plan and honest future acceptance ledgers; do not implement or dispatch agents.

- [x] P1: Plan follows the corrected browser-first proposal and distinguishes required behavior, optional experiments, native-only behavior and unverified Windows outcomes.
  EVIDENCE: Manual review of corrected proposal, better-launcher-synthesis.md and PLAN sections 1/3/4/6. Browser-first checkout delivery retained; default separate local Quit satisfies the requirement; tray, retained DOM, running-window pin, PWA, foreign-HWND rewrite and native host remain conditional. No Windows result or performance winner is claimed. proposal.md section 7 now points to this execution plan.

- [x] P2: Every implementation chunk has exact ownership, explicit dependencies, a coherent deliverable and a pending gate ledger; simultaneous chunks have disjoint write ownership and isolated validation resources.
  EVIDENCE: Reviewed eight leaf briefs, eight leaf ledgers and C8 branch ledger. Python static audit confirmed nine pairwise-disjoint ownership scopes and an acyclic nine-chunk/15-edge graph, including C5 -> C6 final verification. C0 precedes fan-out, C1-C4 permit parallel work, C5/C6 overlap with explicit joining, C7/C8 follow. Shared server files have one owner; C4 owns shared locks, C7 the sole shortcut writer. PLAN section 5 requires authorized dependency revisions and isolated app/data/ports/previews, respecting AGENTS.md worktree isolation.

- [x] P3: Future gates measure concrete risks with focused existing checks, justified new behavior checks or specific Windows observations; no broad e2e suite, fabricated measurement, missing-command success or skipped-Windows certification is permitted.
  EVIDENCE: Read every future ledger and CHECK. Nine proposed runnable checks cover one import boundary, three focused new behavior files and five relevant existing files; 22 manual gates specify concrete native/integration evidence. No implementation check was executed. Regex expectations reject zero-test runs; native evidence is required separately from mocks/Linux/skips. PLAN section 6 excludes broad e2e/calculation/JS/mobile/dark suites and mandatory percentile benchmarking. Parent re-verification, positive controls and visible blockers/abandonments are explicit.

- [x] P4: All local document links resolve, all ledgers parse, the dependency graph is acyclic, future gates remain pending and tracked application source is unchanged.
  EVIDENCE: Python static audit from this worktree resolved 64 local Markdown links, verified 31 future gates all unchecked with zero abandonments, nine disjoint ownership scopes and the acyclic dependency graph. Unlazy --status parsed all ten ledgers without syntax errors; its exit 1 reflected unmet future outcomes, not an executed check failure. git diff --check passed; tracked application source unchanged at 8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18; additions confined to docs/app-wrapper. All final leaf/root ledgers and modified proposal section reread.

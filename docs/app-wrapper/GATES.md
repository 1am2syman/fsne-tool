# Gates: FSNE wrapper architecture proposal

OWNS: docs/app-wrapper/**

Scope: Study this worktree's app lifecycle, research current lightweight Windows wrapper options, obtain interactive Opus 5.5 and Antigravity Neon reviews at high effort, and produce a concrete architecture proposal without implementing a wrapper. Follow-up: the user explicitly authorized read-only comparison with the implemented launcher in the clean norm-tool-release release checkout, with the same three reviewers.

- [x] G1: The proposal traces startup, HTTP/rendering, worker subprocesses, storage, recovery and update behavior to this worktree's source.
  EVIDENCE: proposal.md §2 source/behavior table, researched against unchanged revision 8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18. Startup, Store recovery, both subprocess paths, storage switch, upload locks, rendering and updater studied directly.

- [x] G2: The parent and both requested reviewers independently research current options against primary sources and record citations, dates and limitations.
  EVIDENCE: research.md primary source register and dated opus-review.md/neon-review.md sources. review-synthesis.md records challenged claims, source-based corrections and limits; framework status rechecked against current official sources.

- [x] G3: Both requested interactive foreground agents use the exact requested harness/model and high effort, receive the parent's conclusions, and return substantive challenges.
  EVIDENCE: interactive terminal t1b0 ran cliproxyapi/claude-opus-5-5 --thinking high; t1b1 ran agy/gemini-4-neon-high --effort high, with user-requested YOLO. Both read parent-conclusions.md and returned full critiques. Provenance and disagreements are recorded in review-synthesis.md.

- [x] G4: The proposal defines close, reopen, duplicate launch, quit, crashes, readiness, process-tree cleanup, busy writes and update semantics, with a smallest viable recommendation and alternatives.
  EVIDENCE: proposal.md §3 lifecycle sequence/contract, §4 icons/shortcuts/pinning and updates, §5 narrow IPC seam, §6 alternatives and §7 staged Windows acceptance plan. After the authorized Norm comparison, test the Norm-style launcher first with shared FSNE lifecycle hardening; native WebView2 remains the stronger-control candidate, Python/ctypes another embedded-host option, and Tauri the maintained-framework fallback.

- [x] G5: The final deliverables distinguish measured evidence, design targets and unverified platform claims; unresolved product decisions and agent disagreements are explicit.
  EVIDENCE: baseline-linux.json stores all five isolated runs and measurement limits; proposal.md §2/§7/§8 separate measurements, goals and Windows implementation gates; review-synthesis.md adjudicates reviewer claims without forced consensus. Final verification checked baseline medians/revision, measurement-script syntax, local documentation links and unchanged tracked source. No Windows wrapper or pinning/performance validation is claimed.

- [x] G6: Parent, foreground Opus and foreground Neon each inspect Norm's actual launcher, identity/shortcut handling, startup, shutdown and relevant tests against a recorded release revision, and return a separate comparison.
  EVIDENCE: parent-norm-comparison.md, opus-norm-comparison.md and neon-norm-comparison.md inspect clean reference revision 7aa1f2210a29dc252b3a0b37c4066b165b1549f5. Same requested interactive high-effort model sessions returned substantive judgments. Norm GATES.md historical native Windows G6/G8 records were checked and distinguished from our source-only comparison and remaining G9/platform/performance gaps.

- [x] G7: The comparison corrects unsupported superiority/pinning claims, distinguishes required behavior from optional native conveniences and lifecycle hardening from renderer choice, and updates the current proposal accordingly.
  EVIDENCE: norm-comparison.md adjudicates all three reports, launcher-targeted pin versus browser pin, normal grouped-taskbar activation versus launcher re-execution, protected loopback Quit versus private control, and Chromium's portless identity coexistence risk. proposal.md now recommends Norm-style feasibility first with common FSNE hardening; initial review-synthesis.md points to the follow-up rather than presenting its earlier native preference as the current conclusion.

- [x] G8: Follow-up evidence is verified, FSNE application source stays unchanged, and the Norm checkout remains read-only and unchanged.
  EVIDENCE: final local Markdown-link/gate/baseline checks and git diff --check passed. FSNE tracked source is unchanged, additions remain inside docs/app-wrapper, and the reference checkout stays clean at its recorded revision. No new Windows execution, reference-app tests or comparative timing/memory measurement is claimed; independent reports and the final synthesis have been read.

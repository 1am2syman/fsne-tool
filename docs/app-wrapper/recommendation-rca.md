# RCA: Why the initial FSNE proposal did not lead with a smaller launcher

## Finding

The initial recommendation was overengineered relative to the stated requirements. I treated a preference for native window ownership as a necessary condition for Desktop/Start shortcuts and taskbar pinning, communicated that condition to the reviewers, and narrowed the comparison before establishing whether a launcher-targeted shortcut could meet the requirement. An unresolved browser integration question became a reason to exclude the simpler candidate.

This was an architecture decision and review-process failure. It was not a demonstrated runtime failure, so this RCA uses the conversation record, original reports and revised comparisons rather than an artificial executable reproduction. It establishes what was said and which reasoning steps were unsupported; it cannot establish the models' internal motivations.

The correction is **Norm-style feasibility first, with FSNE-specific lifecycle hardening**, not a finding that Norm is universally faster, lighter or sufficient without adaptation.

## Requirements and the error boundary

The user originally requested the lightest and fastest practical wrapper/launcher/shim, a hidden server that survives window close, and a Quit option that stops it. The subsequent clarification requested a desktop feel with Desktop and Start icons and taskbar pinning.

A native executable, embedded WebView2, system tray, retained DOM, Task Manager branding, and pinning specifically from the running window were not explicit requirements. They can be valuable choices, but they should have appeared as optional capabilities and costs. The first proposal instead made several of them part of the required experience.

The crucial distinction was between:

- A pin whose target merely opens a browser URL, which cannot by itself start a stopped Python server.
- A pin whose target runs a launcher, which can start/reuse Python before opening a browser app window. Matching its shell identity to the browser window is a separate integration problem.

The initial review generalized a limitation of the first design to the second. Norm's implementation and recorded Windows evidence subsequently refuted that generalization for its prescribed shortcut-pinning route.

## Evidence timeline

Times and entry IDs below come from this session's recoverable history. They identify recorded statements, not newly reproduced Windows behavior.

| Recorded event | Evidence | Significance |
| --- | --- | --- |
| 05:45:47: original request | History entry `6b5852a4`: “lightest and fastest acting wrapper launcher/shim”; server survives close; explicit Quit; three researchers | The optimization target was a minimal practical launcher, without a native-host prerequisite. |
| 05:52:00: desktop clarification | History entry `083f3988`: “real icons in desktop, start menu and pin to taksbar feature” | Adds shell integration, without specifying how to implement it. |
| 05:52:13: my response and reviewer messages | History entry `7e02afe0`: “the main comparison is now a native WebView2 shell against the lightest viable Python-based shell”; messages to both reviewers: “Browser-only is insufficient unless it demonstrably fulfills native desktop expectations” and a provisional native WebView2 preference | I narrowed the candidate set within about 13 seconds of the clarification. The provisional preference was allowed to shape eligibility. |
| Original parent conclusions | [parent-conclusions.md](parent-conclusions.md), paragraphs beginning “The user's additional requirement is decisive” and “Brand native FSNE.exe” | Explicitly says the shortcut target “must be FSNE.exe, not cmd/python/URL.” This is stronger than the requirement or evidence supports. |
| Neon's initial report | History entry `1b062af2`, retrieved at 06:00:12 | Initially recommends Python/ctypes plus an Edge/Chrome app window and even describes a zero-console launcher shortcut. The simpler family of solutions was present in the review. Its unmeasured performance, trust and zero-memory claims also required correction; the alternative should have been refined rather than categorically excluded. |
| Opus's initial report | [opus-review.md](opus-review.md), opening verdict | Says browser/Edge app approaches fail pinning because relaunch does not start the backend. Later in the same report it explains that matching shortcut identity supplies the relaunch command. That mechanism should have prompted investigation of a launcher-targeted browser shortcut. |
| Initial selection and gates | History entry `6bfa2a77`; [review-synthesis.md](review-synthesis.md); [GATES.md](GATES.md) G4/G5 | Selects native WebView2 and proposes comparing native versus Python-hosted WebView2 first. The decisive browser exclusion was not an acceptance check. Caveats about unmeasured performance did not repair the selection error. |
| 06:14:46: user introduces the implementation | History entry `dc6c0985` requests comparison with `norm-tool-release` | The user supplied the counterexample that our process should have actively sought at the mechanism level. |
| Source-based reassessment | [parent-norm-comparison.md](parent-norm-comparison.md), [opus-norm-comparison.md](opus-norm-comparison.md), [neon-norm-comparison.md](neon-norm-comparison.md) | Confirms launcher-targeted pinning, identity matching/healing, close-with-server-running, protected Quit, and attributed historical Windows validation. Parent and Opus change the order of implementation; Neon retains a stronger native preference while rejecting blanket superiority. |

## Causes and failed controls

### 1. Primary root cause: unsupported requirement translation

I translated “desktop feel plus icons and pinning” into “native-owned window and native executable.” That was an implementation choice presented as a constraint. It created an unfair comparison: native options were evaluated against a product definition built around their strengths, while browser options had to prove additional behavior the user had not requested.

Correct translation would have been behavioral: branded shortcuts, reliable supported pin route, restart after Quit, background survival on X, explicit stop, and acceptable startup/reopen cost. Each candidate should have been tested against those same behaviors.

### 2. Technical reasoning error: confusing pin targets

The initial reports correctly identified that a bare browser URL pin cannot start Python, then incorrectly treated that as an inherent limit of browser app windows. We did not follow the entire chain from pinned shortcut target through startup/reuse to browser identity/grouping.

Microsoft's shell documentation already discussed shortcut relaunch metadata; our own reports cited it. Norm added a concrete implementation of the missing composition. The error was not a complete absence of relevant information. It was a failure to connect that information and test the exclusion claim.

### 3. Review-process contributor: a shared unproven premise

The user explicitly asked me to pass my conclusions to the reviewers. Sharing conclusions was appropriate. The mistake was sending the interpretation as “Browser-only is insufficient,” then centering the challenge on native versus Python WebView2 controllers.

The reviewers did challenge genuine details: ctypes versus C++, signing, installer ownership, idle memory, cancellation and console suppression. However, disagreement within that narrowed space did not validate the shared browser exclusion. Three researched reports were not three independent confirmations of that premise. I owned the brief and final synthesis and should have challenged it explicitly.

The record supports an anchoring risk and observable convergence around the shared premise. It does not prove that either reviewer would have reached a different conclusion without my messages.

### 4. Research contributor: breadth exceeded decision relevance

The research surveyed many current frameworks and found important backend defects. That work was useful, but the highest-impact decision depended on a narrower question: **can a shortcut that starts the existing server also provide acceptable browser-window grouping and relaunch?**

We did not resolve that question before ranking solutions. More framework documentation did not compensate for a missing check on the claim eliminating the cheapest architecture.

### 5. Validation contributor: unequal burden of proof

The browser design's integration uncertainty was treated as disqualifying. Native implementation uncertainty was deferred to a later Windows spike. The native proposal was unimplemented and had no comparative Windows timing or total-memory evidence. Its smaller executable and greater control were reasons to consider it, not proof that it best met “lightest and fastest.”

The documentation correctly disclosed those measurement limits. The selection still exceeded the evidence: it directed the first spike toward two embedded-host variants before giving the smaller launcher a fair feasibility attempt.

### 6. Acceptance-control failure

The gates checked source study, requested reviewers, citations, lifecycle coverage and evidence labels. They did not require proof of each candidate's decisive rejection reason or a comparison against the smallest plausible implementation. We satisfied much of the documented process while missing the central decision error.

A “smallest viable recommendation” check was too subjective without a concrete requirement-to-mechanism comparison and recorded evidence for exclusions.

## Explanations that do not excuse the failure

- **Norm was named later.** True. The initial brief also restricted reviewers to this worktree, and cross-task isolation forbade browsing unrelated worktrees without authorization. We should not have inspected Norm earlier without authority. We could still have proposed the generic launcher-targeted shortcut design and researched its public shell mechanisms. Missing Norm specifically is not the root cause.
- **Windows was not measured.** That limits a final implementation choice. It should have produced a conditional recommendation and fair feasibility order, not a categorical browser rejection.
- **FSNE has more demanding lifecycle needs.** True: subprocess containment, recovery/storage ownership, request-thread rebuilds and the remote-access boundary need attention. These are largely independent of which process renders the page. They justify backend hardening, not necessarily an embedded renderer.
- **The reviewers agreed.** Agreement about native benefits cannot substitute for validating the premise that alternatives fail the user's requirements.

## Impact and correction

No launcher implementation was delivered, and application source remains unchanged. The actual impact was a misleading first recommendation, an unnecessarily narrow initial spike plan, extra comparison work, and requiring the user to surface the counterexample. No measured runtime regression, implementation cost or data loss is claimed.

Already corrected: [proposal.md](proposal.md) and [norm-comparison.md](norm-comparison.md) recommend testing the Norm-style launcher first, separate common FSNE hardening from shell selection, and keep native WebView2 available for demonstrated integration failures or valuable additional behavior. Historical initial reports remain evidence of the mistake, rather than being rewritten to appear correct in retrospect.

Before implementation, the decision should pass these checks:

1. Map every mandatory behavior to the user's request; label tray, retained state, native branding and running-window pinning as choices unless explicitly required.
2. Evaluate the smallest candidate first: stdlib launcher, existing Python and installed browser app window. Trace the actual shortcut target through server startup and pin grouping.
3. Require a source-backed mechanism or observed test for any categorical rejection. Mark untested integration as unresolved and give competing options the same burden of proof.
4. Include an adversarial review question: “What is the smallest design that satisfies the literal requirements, and what evidence rules it out?” Record each reviewer's initial position before sharing a preferred architecture.
5. Put shared lifecycle hardening in its own workstream. Do not use it as evidence for a particular renderer.
6. Compare the supported pin/relaunch path, Norm/FSNE coexistence, active-work close/Quit, full-process memory and representative-report startup/reopen on Windows before claiming a performance winner.

These are preventive checks and future implementation gates, not tests that this documentation-only RCA has completed.

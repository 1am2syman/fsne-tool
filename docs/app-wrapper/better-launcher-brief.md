# Fresh comparison: can FSNE do better than Norm's launcher?

User request: after the RCA correction, all three of us (parent, foreground cliproxyapi Opus 5.5 high, foreground agy Neon high) should investigate whether an even better practical design exists than norm-tool-release. This is architecture/research only, not permission to implement or change application source.

## Corrected requirements

- Windows x64 local app, real branded Desktop and Start menu icons, supported taskbar pinning.
- Window X leaves the hidden Python server and its accepted work running.
- Explicit Quit stops the server and owned calculation children, with honest handling of active work and writes.
- Optimize added dependencies, actual launch/reopen cost, total memory and maintenance together. Do not substitute tiny executable size for total application cost.
- Preserve existing browser-compatible FSNE UI, saved data and checkout/update model unless a concrete improvement justifies a change.
- Tray, native-owned HWND, Task Manager name, retained DOM on X, a custom installer, automatic pinning and pinning specifically from the running window are NOT mandatory. They may be optional tradeoffs.

## Independence and ownership

Do not receive or read the parent's new recommendation or the other reviewer's new report until your initial report is saved. All reviewers already saw the previous comparison, so this is independent new work from a shared corrected baseline, not a claim of fresh blind contexts. Read recommendation-rca.md for the known reasoning failures. A conclusion of 'no better architecture established; improve Norm locally' is acceptable. Do not reverse-anchor on Norm: test its assumptions too.

- Opus OWNS docs/app-wrapper/better-launcher-opus.md ONLY.
- Neon OWNS docs/app-wrapper/better-launcher-neon.md ONLY.
- Parent OWNS better-launcher-parent.md, better-launcher-brief.md, better-launcher-synthesis.md, better-launcher-gates.md and updates to the proposal if warranted.
- Work in /home/acer_vps/.herdr/worktrees/fsne-tool/worktree-app-wrapper. No subagents, other task agents/processes/worktrees, installs, app runs, updates or external machine changes.
- Explicit reference read permission remains ONLY the clean /home/acer_vps/GitHub/norm-tool-release at 7aa1f2210a29dc252b3a0b37c4066b165b1549f5. Read source/tests/docs there; do not run them or change them. FSNE source revision 8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18.

## Deliverable

Do fresh primary-source web research of mechanisms that could materially improve on Norm, not merely repeat framework marketing or previous conclusions. Read actual FSNE/Norm code when needed. Independently generate multiple candidate strategies before ranking them; pursue at least one plausible improvement that changes Norm's architecture or removes a fragile mechanism. No demand to invent novelty or add complexity.

For each serious candidate explain:

1. Exact chain: shortcut/pin -> start/reuse -> browser/window identity/grouping -> X -> reopen -> Quit; include pin after Quit, duplicate launch and coexistence with Norm.
2. What improves over Norm's source, and what extra mechanism/dependency/cost is required. Distinguish proven platform mechanism, implemented Norm evidence, untested composition and speculation. Do not claim comparative speed/memory without measuring it.
3. The strongest reason it might fail, and the smallest Windows experiment that could falsify it. Candidate rejection must cite a requirement conflict or evidence, not 'desktop means native'.
4. The least complex sufficient FSNE-specific lifecycle topology, keeping shared safety work separate from rendering. Job/process ownership and local lifecycle authorization must be explicit if discussed.
5. A ranked recommendation, strongest opposing case, independent source URLs/retrieval date, and a clear answer: better architecture, better implementation of the same architecture, or no demonstrated improvement.

You may add an optional safer/faster native path if it earns its costs. Validate any suggested browser flags/identity trick against current upstream source and docs; unsupported browser flags or policy-sensitive PWA/protocol automation must not become an asserted solution.

Write a concise but substantive report (aim 1000-1800 words; extend only where evidence needs it). Preserve your initial conclusion; add follow-up critiques as a separate section. Before reporting, reread as a maintainer, hunt unsupported claims, and remove unnecessary machinery. Send report path and decisive conclusion via hc send t19y when done; stay interactive for the evidence review. Do not merely acknowledge.

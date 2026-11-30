# FSNE wrapper: three-reviewer synthesis

Date: 2026-11-29. This document records the initial research/review round. The subsequent user-authorized [Norm launcher comparison](norm-comparison.md) changed the recommendation: test the smaller implemented browser-launcher pattern before committing to the native WebView2 host. [proposal.md](proposal.md) now reflects that update. The independent reports below remain review inputs, not interchangeable specifications. FSNE source revision: `8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18`.

## Requested review process and provenance

| Researcher | Execution | Independent work and returned artifact |
| --- | --- | --- |
| Parent | Main interactive session | Studied this worktree's startup, server/rendering, Store/worker, request-thread plan rebuilds, storage and updater; independently researched official sources; ran an isolated Linux backend baseline. [Research](research.md), [baseline](baseline-linux.json), [proposal](proposal.md). |
| Opus | Foreground interactive Pi terminal `wrapper-opus` / `t1b0`; `--provider cliproxyapi --model claude-opus-5-5 --thinking high` | Independently studied the app and fetched Microsoft/framework/CPython sources; received [parent conclusions](parent-conclusions.md) and the desktop/Start/taskbar requirement; returned a detailed critique and corrected a challenged console-inheritance claim. [Full report](opus-review.md). |
| Neon | Foreground interactive Antigravity terminal `wrapper-neon` / `t1b1`; `--model gemini-4-neon-high --effort high --dangerously-skip-permissions -i` | Independently studied the app and researched primary sources; subsequently received the parent's conclusions and desktop requirement, revised its recommendation and produced an adversarial critique. YOLO was explicitly requested by the user. [Full report](neon-review.md). |

These were long-lived interactive terminal agents, not one-shot print agents or workflow children. `hc --bg` returned terminal control to the parent while their foreground TUI processes ran and remained available for follow-up. The brief restricted each reviewer to this worktree and its own report. No other task's changes were used.

Each reviewer was asked to think outside the box, evaluate current alternatives and distinguish cleverness from suitability. The parent did not simply count votes: it checked consequential disagreements against primary sources and the app code.

## Where the reviews converge

- Separate controller, backend and window lifetimes. Keep the backend alive on X; make Quit a distinct action.
- Reuse FSNE's Python runtime and existing browser-compatible interface; avoid rewriting the data pipeline.
- Prefer the shared Evergreen WebView2 engine for a controlled native window; do not bundle an entire browser merely to show this UI.
- Guard duplicate startup and data ownership before `Store()` can perform recovery.
- Make the Windows listener exclusive; current `allow_reuse_address` is not a safe occupied-port check.
- Acknowledge readiness and shutdown through a private local interface rather than sleep delays, port-only detection or an unauthenticated Quit URL.
- Own the backend's process tree with a Job Object, retaining its handle across window close and preventing child breakaway.
- Cover worker jobs **and** request-thread rebuilds/settlement, with honest interruption limits for multi-file publication.
- Preserve the HTTP origin/profile, correct app/shortcut identity, native downloads and folder-picker behavior, and revise update instructions to require Quit.

## Genuine disagreements and the resulting decision

| Decision | Parent | Opus | Neon, after full requirements | Adopted conclusion |
| --- | --- | --- | --- | --- |
| Controller implementation | Small C++ Win32/WebView2 `FSNE.exe` | Spike separate bundled Python/ctypes controller hosting WebView2; use C++ if bindings/signing tradeoff favors it | Native C++ or thin Rust `FSNE.exe` | Keep native executable as the preferred product architecture, but compare the two minimal WebView2 controllers before selecting implementation. No measured winner yet. |
| Meaning of desktop identity | Native executable is the cleanest branding anchor | A Python-hosted HWND can also receive explicit AppUserModelID, shortcut identity and relaunch properties | Prefers native executable for complete identity and maintainability | **Opus is correct that Python hosting is not inherently excluded by pinning; Neon's calibrated report now acknowledges this too.** Task Manager/executable branding and COM maintenance are separate tradeoffs. Native identity still requires Windows validation. |
| Close policy | Retain/hide for fastest reopen; suspend safely; release later if justified | Tiered hide → low memory → safe suspend → long-idle release; suggested 60 seconds/20 minutes are unmeasured policy | Hide/quiesce → release after 2–5 minutes | Start with retain/hide and safe quiescence. A tiered idle-release policy is worthwhile only after restoring UI state and measuring real report reloads. No arbitrary timeout is presented as proven optimal. |
| Delivery | Initially considered per-user installer | Preserve checkout/Git updates and register shortcuts first | Resolve installer versus Git ownership explicitly | Preserve checkout delivery for the smallest initial change. A later installer is a separate release channel; do not mix Git reset with an installer-managed payload. |
| Framework fallback | Tauri is a credible maintained fallback | Framework overhead and lifecycle adaptation not needed if a minimal host passes | Tauri may reduce maintenance risk enough to justify it | Keep Tauri v2 as fallback if native bindings/packaging create a larger maintenance surface. No framework is declared slower from hello-world marketing numbers. |
| Browser app mode, initial round | Alternative requiring proof of identity/activation/ownership | Fails the desired controlled relaunch path without further integration | Initially preferred it, then rejected it for the full desktop requirement | At this point we had not inspected Norm's launcher-targeted pin and identity healing. The later [Norm comparison](norm-comparison.md) corrects the generalization: its launcher pin can start Python after Quit. |

## Findings that changed the proposal

1. **Upload locking is a concrete lifecycle defect.** `Store.save_file` and `ActionPlanCycle.check` hold the Store lock while reading bodies. Move streaming to staging outside that lock, keep admitted-operation tracking, then revalidate/publish under the lock. Page-side suspension checks alone are insufficient.
2. **Exclusive bind must be explicit.** Both reviewers identified the Windows `SO_REUSEADDR` issue. The proposal now treats exclusive binding as a prerequisite, not a future diagnostic improvement.
3. **Python-controller identity deserves a fair test.** Microsoft's AppUserModelID documentation explicitly supports hosted applications. The proposal now distinguishes a Python-owned WebView2 HWND from a separate Edge app window and includes Opus's controller alternative.
4. **A real desktop shell does not force an installer migration.** Start/desktop shortcut registration and a stable checkout can satisfy the initial delivery path. Installer-managed updates are documented separately.
5. **Python's subprocess abstraction has a relevant limit.** For a truly suspended launch/assign/resume sequence, retain the primary thread handle through native `CreateProcessW` or an explicit binding; do not assume ordinary `Popen` gives a resumable thread.
6. **Logs and foreground dialogs are part of the product.** The hidden app needs persistent logs and an Open logs action, updated errors that currently mention a command window, and native folder dialog ownership.

## Source-based corrections and claims not adopted

The reviews contain useful challenges alongside estimates and draft judgments. The final proposal deliberately excludes the following overclaims:

- **“CREATE_NO_WINDOW creates a hidden console that children inherit.”** It leaves the console handle unset. The parent checked Microsoft's process-creation and console docs; Opus withdrew its earlier claim and now agrees on deliberate no-window flags/handles at child launch sites.
- **“Assign the job after Popen; the race is benign.”** Not adopted. Launch suspended, assign successfully, resume; do not depend on import time preventing child creation. Opus corrected its report accordingly.
- **“Python/ctypes cannot support proper taskbar pinning.”** Not adopted. A Python-hosted native window can use the documented host-process identity and shortcut/relaunch mechanism. It remains untested on target Windows here; raw bindings and Task Manager branding are real separate costs.
- **“Closing the browser/webview means guaranteed zero MB UI RAM immediately.”** Not adopted. Controller release, COM references, shared environments, browser background behavior and asynchronous process exit matter. Measure the actual process group. Hiding and suspension retain some resources.
- **“A Python UI controller forces the backend's worker interpreter to become pythonw.exe.”** Not true for Opus's separate-process design: it can launch a distinct hidden `python.exe` backend, preserving the backend's `sys.executable`. Avoiding an in-process Python UI/server design is an important part of that alternative.
- **“Python crashing automatically triggers KILL_ON_JOB_CLOSE.”** Not while the surviving controller retains the job handle. It must detect the backend exit, terminate/reap remaining job members and close the handle before offering recovery. Controller death is the automatic last-handle cleanup case.
- **“All WebView2 downloads need a custom DownloadStarting handler.”** Not adopted. WebView2 supplies default download behavior. Test FSNE's Blob/data/attachment workflows; customize destination/feedback only when needed, and avoid inadvertently disabling the default UI.
- **“Signed Python guarantees no prompts or policy blocks; an unsigned native shell is always blocked.”** Neither is true universally. Deployment policy, signature trust/reputation and distribution source matter. Signing/eligibility has not been verified for this product.
- **“Window messages authenticate a Quit request.”** A registered message name is not authorization; other processes in the session may send messages. Use protected local IPC for privileged lifecycle control. Harmless Open activation is a different operation.
- **“Wails v3 is still alpha / Electrobun always bundles Bun.”** Current official sources contradict both. The parent and reviewers updated their comparisons.
- **Specific controller byte counts, 4–6 browser processes, sub-50-ms reopen, framework RAM ranges and percentage-of-total-package figures.** These are not FSNE Windows measurements. No such estimate is used to declare the fastest or lightest deployed application. The proposal's numerical goals are explicitly labeled goals.

Neon's detailed report went through a requirement-driven revision and a subsequent calibration correcting identity, console, download and IPC claims. Some estimates and historical arguments remain. Its general support for native WebView2 and its upload/locking/update challenges are retained; unsupported guarantees are superseded by this synthesis. Opus's alternative is retained without adopting a claim that reused interpreter signatures automatically establish deployment trust.

## Evidence and limits

The only app timing/memory measurement is the parent's five-process [Linux baseline](baseline-linux.json): 788.43 ms median start-to-empty-API response and 65,112 KiB median backend RSS after the empty workspace. It is reproducible with [measure_baseline.py](measure_baseline.py), used isolated temporary data/ports and cleaned up its children, and excludes Windows, WebView2, full report rendering, provisioning and initial history seeding.

Source study establishes the current process and mutation paths. Official docs establish available mechanisms. They do **not** establish correct Windows pinning, no-flash behavior, actual WebView2 memory, signature policy compatibility, atomic settlement recovery or fastest startup for a future wrapper. The proposal includes explicit Windows acceptance work for those outcomes.

A foreground review is an opinion with evidence, not a substitute for the Windows spike. The recommendation is actionable now without presenting agreement on every implementation detail or unmeasured performance as fact.

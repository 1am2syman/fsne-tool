# FSNE browser launcher: implementation plan

Status: **implementation authorized and in progress.** C0-v1.4 is VERIFIED for interfaces/import. C1 is VERIFIED at mechanism scope on Windows10/Edge158 with production obligations retained in C6–C8. C2 and C3 are VERIFIED as qualified helpers (C3 redirected Documents remains user-accepted UNTESTED). C4 is helper-VERIFIED (G1/G2a/G3) after the R2-1 correction, exact-hash parent native rerun and focused independent Opus approval; G2b remains OPEN in C4 and C8:G6. C5 backend integration is VERIFIED (6/6 gates), including the focused independent review corrections and parent Windows rerun. C6 launcher is VERIFIED (3/3, independent Opus review CODE_GREEN with native evidence on bundle d76904b4; qualifications: single Store by construction, real report title / real policy-blocked Edge / URL-blocklist page left to C8, concurrent launches may leave up to two windows, grouping by screenshot only). C7 registration/update is VERIFIED (G1, G3 met; G2 met except launcher pin restart and pinned-copy repair, transferred to C8:G4; pure cmd+git, no PowerShell; native run10, Opus CODE_GREEN). C8 remains OPEN. Full release remains open.

Execution: user authorized three interactive foreground Terra 6.1 high workers (syman-oracle/codex/gpt-6.1-terra) and one Opus 5.5 high reviewer (cliproxyapi/claude-opus-5-5). Parent t19y owns routing, context refresh, independent verification and state changes. Exact disjoint ownership applies within this worktree. No commit/push or other task integration is requested. Windows test sandbox C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation and named FSNE Wrapper Test Desktop/Start shortcuts/temporary launcher pin were explicitly authorized; Parent t19y currently holds the exclusive native slot. The authorized Gemini4Neon fallback completed C4 after Terra hit its limit; that worker is now closed. New C5/C6/C7-preparation workers use the requested Terra model again. Windows 10/Edge is reachable; the official bundled Python 3.14.10 runtime is verified and preserved in task sandboxes. This does not certify joined launcher behavior. Runtime gates under .unlazy/fsne-browser/gates are authoritative during execution; parent synchronizes saved ledgers after review.

User storage support decision: instances may use identical or disjoint actual data roots. Canonical-root OS locks must exclude identical/aliased roots. Across-instance parent/child root layouts are unsupported and are not detected by those locks. Nested runs/history within one configuration are rejected. No machine-wide ProgramData overlap catalog is required. C7 must document this restriction.

Native coverage decision: the user explicitly authorized read-only metadata at C:\Program Files / C:\PROGRA~1 and transient named mutexes for absent nonce descendants (no filesystem writes there), and accepted an actually redirected Documents folder as an untested environment case. A genuine existing short alias was subsequently exercised successfully. No Documents/registry/account/security changes are authorized. C7 must document the redirected-folder test limit and that UNC roots fail closed; this acceptance does not waive any other required native gate.

Based on the [corrected proposal](../proposal.md) and [three-reviewer decision](../better-launcher-synthesis.md), against FSNE `8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18`. Rebase the plan against the actual implementation starting revision before dispatch. The prior [RCA](../recommendation-rca.md) explains why optional native capabilities must not become invented requirements.

## 1. Outcome and scope

Deliver a checkout-based Windows 10/11 x64 launcher using the bundled runtime:

```text
Desktop / Start / supported launcher pin
  -> short-lived, stdlib-only pythonw launcher
  -> reuse one hidden python.exe backend, or start it
  -> restore a validated FSNE browser window, or open Edge/Chrome --app

X / Alt+F4 closes the page; accepted backend work continues.
Quit FSNE explicitly cancels safe work, finishes entered publication, and exits.
```

Required: branded Desktop/Start shortcuts; a supported user-pinned launcher that restarts Python after Quit; separate FSNE/Norm grouping; no extra server on duplicate launch; no console flashes; real upload/report/download/planning/storage behavior; data ownership before recovery; cleanup of owned calculation/helper children; local-only lifecycle permission; safe update exclusion.

The default explicit Quit option is a separately registered **Quit FSNE** action invoking `--quit` through a private same-user/logon control channel. Show active-work cancellation confirmation and progress through a small native dialog/message flow. Window X never means Quit. An in-page Quit button, tray, retained DOM, Task Manager branding, running-window pin support, dedicated browser profile, installed PWA, foreign-HWND identity rewriting and a native WebView2 host are optional or conditional. Do not implement them to make the baseline look more complete.

Keep the existing origin/default port `http://127.0.0.1:8770`; test `/fsne/` as the canonical app path. Preserve `/` and root API compatibility for existing command-line/proxy users. Do not rewrite calculations, migrate business data, add an account system/service/autostart, replace the bundled runtime, introduce a JS build system or create a new installer channel.

## 2. Chunks and dependency graph

Each C0–C7 row is a leaf with its own [ledger](gates/leaf-C0.md). C8 is the integration branch, not a ninth independent coding leaf. `READY` means dispatchable after assignment and ownership claim; it does not mean authorized work has started. Initial states are recorded below, not inferred from draft code.

| ID | Deliverable | Dependency gates | Initial state | Primary environment |
| --- | --- | --- | --- | --- |
| C0 | Freeze the small lifecycle/process/launcher contract | None | VERIFIED C0-v1.2 | Current worktree; Windows design review |
| C1 | Bounded Windows browser/shortcut feasibility spike | C0 | IN-FLIGHT, baseline parked; follow-up pending | Actual Windows 10/11 x64, installed Edge/Chrome |
| C2 | Owned child processes and Windows children-only Job Object | C0 | IN-FLIGHT t1bd, native slot; code review pending | Linux behavior checks plus actual Windows |
| C3 | Data-root leases and storage-switch ownership | C0 | IN-FLIGHT t1b9, native queue after C2 | Independent OS processes; actual Windows paths |
| C4 | Admission/cancellation state and private local control | C0 | IN-FLIGHT t1bg; native queue after C3 | Linux state checks plus actual Windows pipe ACLs |
| C5 | Integrate backend startup, mutations, routes and shutdown | C2, C3, C4 | WAITING | Task-owned app/data; Windows process checks |
| C6 | Production short-lived launcher, browser activation and identity | C1, C2, C4 to start; C5 to verify | VERIFIED 3/3 | Actual Windows; joined backend for final verification |
| C7 | Shortcut registration, checkout entry/update guard and instructions | C5, C6 | VERIFIED (pin portion → C8:G4) | Disposable Windows checkout and pinned shortcuts |
| C8 | Reverify joined result and Windows release walkthrough | C1–C7 | OPEN branch, blocked | Integrated task revision on actual Windows |

```mermaid
flowchart LR
    C0["C0 · contract"] --> C1["C1 · Windows spike"]
    C0 --> C2["C2 · child ownership"]
    C0 --> C3["C3 · storage leases"]
    C0 --> C4["C4 · lifecycle + control"]
    C2 --> C5["C5 · backend integration"]
    C3 --> C5
    C4 --> C5
    C1 --> C6["C6 · launcher + browser"]
    C2 --> C6
    C4 --> C6
    C5 -. "joined verification only" .-> C6
    C5 --> C7["C7 · delivery + update"]
    C6 --> C7
    C7 --> C8["C8 · joined Windows release gates"]
    C1 --> C8
```

**Useful parallel schedule:** C0 first; then C1/C2/C3/C4 can run concurrently if a Windows validation slot is available. Start C5 after C2/C3 VERIFIED and C4 helper-VERIFIED (G1/G2a/G3, R2-1 fixed and independently reverified). Start C6 after C1/C2 VERIFIED and C4 helper-VERIFIED, overlapping C5. C6 can self-check against the frozen protocol; it cannot become VERIFIED until the real C5 backend is available and its launcher/backend integration gate passes. C7 follows both; C8 follows joined verification. With two agents, prioritize C1 on Windows alongside C2, then C3/C4; do not occupy a Windows slot with work that can be done on Linux.

Windows unavailability blocks C1's feasibility result and all native proof; it does not justify claiming a spike passed or prevent useful module work. The full C2/C3/C4 ledgers also remain unverified until their Windows evidence exists. C5/C6 may not bypass these declared dependencies. If useful portable work is to continue while native checks are blocked, explicitly split the affected leaf into portable/native subleaves, revise dependencies and ownership, and review the revised plan before dispatch; do not silently use partial completion as VERIFIED.

C4 scheduling amendment (independently approved in reviews/C4-dependency-amendment-review.md): G2a is single-host helper proof; G2b (genuine other-user/logon/session and independent-remote denial, actual sign-out/sign-in persistence) remains OPEN in C4 and as required C8:G6. C5/C6 consume C4 helper gates only after source CODE_GREEN and reruns. Full C4/release acceptance remains open. An owner acceptance decision never changes missing proof to met: count unmet/accepted-limit or abandoned and state the limit in C7 README/C8:G5. Updater cross-logon exclusion relies on maintenance locks; foreign_instance/force_refused/access-denied refuses update. C1 mechanism qualification cites C1-followup-review.md; C2 helper qualification cites C2-review-3.md; C3 helper qualification cites C3-review-3.md and the user-accepted redirected-Documents limit. Their application obligations remain C5–C8. No additional native waiver or account/session authorization is implied.

## 3. Contract fixed in C0

These are proposed interfaces to freeze, not implemented APIs. C0 chooses concrete types/signatures in `desktop/contracts.py` and documents them in `contract.md` before fan-out. Keep adapters small; do not build a generic plugin or RPC framework.

| Boundary | Contract to freeze |
| --- | --- |
| Product/config | Product ID, per-user/logon instance scope, absolute checkout/runtime paths, host/port, `/fsne/`, existing settings/environment precedence, explicit server versus desktop mode. Distinguish per-product activation from leases on actual data roots and the install/bootstrap lock. |
| Lifecycle | `STARTING -> READY -> STOPPING -> STOPPED`, plus terminal startup failure. Quit accepted during STARTING records stop intent and cancels provisioning before Store construction. A cancellation event and operation registry do not require `Store.lock`. STOPPING rejects new work; no implicit restart or unsafe return to READY. |
| Operations | Scoped admission tokens with stable operation ID, phase `staging` or `publishing`, cancellation event and completion/release. Inventory worker, HTTP mutations, request rebuilds and GET/HEAD paths that write caches/exports/legacy upgrades. Only bounded entered publication is protected from ordinary cancellation. |
| Processes | One stdlib helper for owned child start/run/wait/cancel/reap, valid standard handles, environment/cwd/timeouts and result/error shape. Backend owns sole non-inheritable children-only job handle before provisioning. Suspended -> assign -> resume; failure terminates/reaps before any child code runs. Browser launch is explicitly outside that ownership tree. |
| Storage | Resolve effective runs/history before constructing Store; acquire canonical root leases in deterministic order, retain until writers/children exit. Acquire replacement leases before committing settings or releasing old leases. Startup bind/lease failure must not recover/seed/change run metadata. |
| Bootstrap/listener | Stdlib entry establishes install/bootstrap serialization and Windows child ownership before uv; claim exclusive loopback listener before Store recovery; load heavy modules and construct Store only under required leases. Usable readiness follows initialization and an active serve loop. Release startup guard before browser/shortcut repair. |
| Control v1 | Private local pipe with explicit user **and logon-session** ACL, local-client restriction and bounded framing/read timeouts. Messages carry protocol, request ID, product/install identity and backend instance nonce; status carries endpoint, PID, state, active operation summaries and error/progress. Actions: status, graceful Quit and separately confirmed force Quit. Distinguish request receipt, STOPPED and actual process exit. Incompatible/stale/foreign endpoint is an error. Public readiness contains no Quit secret. |
| Activation | Live private handshake is authority; PID/cache/window hints alone are not. Match observed browser/profile app identity plus validated executable/PID/HWND; never exact dynamic title. Foreground is best effort; attention/open fallback must not signal another app. No browser process becomes a kill target. |
| Failure/force | Preserve structured actionable error and log location. Normal timeout reports waiting; never silently force termination. Explicit force operation must authenticate the live instance and validate a retained process handle/creation identity; never kill by PID file, name or port. Hung-backend fallback and stale-instance cleanup are proven Windows work, not assumed pipe responsiveness. |

C0 must settle a launch-versus-update race: an updater takes an installation maintenance lock through the update operation; launcher/backend bootstrap honors it, including CLI entry. Also distinguish dependency provisioning serialization from data-root leases. No lock remains held while optional shortcut healing waits. For an explicit nonloopback server bind, retain current deliberate CLI behavior while desktop mode remains loopback-only.

## 4. Leaf briefs and exact write ownership

Paths below are relative to the implementation worktree. Proposed new paths do not exist yet. Every leaf also owns only its own `docs/app-wrapper/implementation/gates/leaf-Cn.md` and `docs/app-wrapper/implementation/evidence/Cn/**`. Parent alone owns PLAN/root ledger/status and records state transitions. If a file outside a leaf's list is needed, stop that edit, report the dependency and amend ownership before continuing. Reading another leaf's unmerged work across worktrees is forbidden.

### C0 — Contract and skeleton

**OWNS:** `desktop/__init__.py`, `desktop/contracts.py`, `docs/app-wrapper/implementation/contract.md`.

Deliver the frozen table above as small stdlib types/data and interface documentation. No imports of server/Polars and no process spawning on import. Specify lock ordering, control schemas, timeouts with rationale, operation phases, force ownership and path compatibility. Resolve the exact location of LocalAppData logs/runtime state without moving Documents data. Mark chosen browser identity strategy provisional until C1. [C0 gates](gates/leaf-C0.md).

### C1 — Windows feasibility, before production browser work

**OWNS:** `desktop/spike/**`.

Use a tiny disposable loopback page/server and test-owned shortcuts/metadata; do not mutate a live FSNE or Norm install. Implement just enough to test bundled PythonW shortcut -> hidden Python -> Edge/Chrome app window, observed AUMID and launcher-targeted shortcut. Use a distinct path, confirm Desktop/Start/launcher-pin cold restart after actual backend exit, grouping and duplicate activation. Test Norm coexistence using an authorized clean reference installation or a separate minimal root-path control page; a stand-in proves the mechanism only and cannot certify real Norm coexistence. Do not read other task worktrees. Restore only spike-owned shell artifacts and server processes.

First test existing matching-shortcut behavior. Record running-window pin as an optional finding. Freeze whether the passing strategy needs shortcut identity refresh: C6 returns an observed shortcut specification; if refresh is necessary, C7's registration helper is invoked after startup serialization is released. Do not create separate competing shortcut writers. If required supported launcher pin/grouping fails, record failure and block C6; propose one bounded direct-HWND or composed-PWA experiment addressing that failure. Do not automatically build three native alternatives. Private logs capture browser/Windows/profile versions, actual shortcut targets/AUMIDs and process/port identity. No performance winner follows from this small spike. [C1 gates](gates/leaf-C1.md).

### C2 — Child ownership primitive

**OWNS:** `desktop/processes.py`, `desktop/windows_jobs.py`, `tests/test_desktop_processes.py`.

Implement the frozen child helper, registry and Windows Job Object adapter. Keep startup stdlib-only. Backend remains outside its children-only job. Cover uv/export/install, Python pipeline and request rebuild, Git, cancellation and capture/file/DEVNULL stream modes. Direct child creation is suspended and assigned before resume on Windows; descendants remain contained, no breakaway. Assignment failure never runs an uncontained child. Registry closes/reaps handles on success, failure and cancellation. Browser spawning has a separate explicit noncontained path. Portable behavior checks cover cleanup/cancellation/error handling; real Windows proves native ownership, valid standard handles and no flashes. [C2 gates](gates/leaf-C2.md).

### C3 — Data leases primitive

**OWNS:** `server/ownership.py`, `tests/test_storage_ownership.py`.

Implement context-managed OS-backed leases keyed to actual runs/history roots and transactional lease replacement. Design same-machine Windows redirected paths, case/alias identity and deterministic multi-root acquisition; provide only the portable implementation necessary for current CLI support. A persistent lock file's existence is not an owner. Release follows process death; failed acquisition changes no business metadata. Reject unsupported alias/network semantics explicitly rather than imply cross-machine protection. Cross-machine concurrent writing is outside this release. Helpers must not instantiate Store or seed history. Store wiring belongs to C5. [C3 gates](gates/leaf-C3.md).

### C4 — Lifecycle state and local control primitive

**OWNS:** `server/lifecycle.py`, `desktop/control.py`, `desktop/instance.py`, `desktop/windows_pipe.py`, `tests/test_desktop_lifecycle.py`.

Implement admission, operation phases, cancellation intent, deadlines/progress and private control transport without importing the full app in the client. `desktop/instance.py` supplies the shared product-startup, dependency-bootstrap and install-maintenance lock primitives used by C5/C6/C7; document their ordering and keep the ordinary path stdlib-only. Include startup Quit, idempotent repeated requests, startup failure and STOPPING Open behavior. Do not acquire Store.lock while requesting cancellation; no hook for arbitrary filesystem/shell commands. Implement user/logon ACL and remote-pipe rejection; ordinary proxy HTTP cannot request Quit. Graceful timeout leaves state honestly STOPPING and offers separately confirmed force action; no claim that a hung backend can service its own pipe. C6 owns the user dialog and verified force fallback; C5 owns server orchestration. [C4 gates](gates/leaf-C4.md).

### C5 — Backend integration, single owner of shared server files

**OWNS:** `start.py`, `server/__main__.py`, `server/app.py`, `server/runs.py`, `server/action_plans.py`, `server/storage.py`, `tests/test_server.py`, `tests/test_storage_api.py`, `tests/test_action_plans.py`, `tests/test_runtime.py`, `tests/test_form_config.py`, `tests/test_fsne_month.py`, `tests/test_run_export_regression.py`, `tests/test_saved_report_cache.py`, `ui/onboarding.js`, `ui/storage.js`, `ui/render.py`, `ui/template.html`; generated validation output `ui/index.html`.

Parent ownership amendment after C0 independent review: C5 also owns the four named existing fixture files solely to close/restructure direct Store restart/shared-history cases under mandatory leases. C7 owns its existing launcher-storage fixture updates and now .gitignore to ignore .fsne-maintenance.lock and C4's checkout-scoped .fsne-provisioning.lock before updater status/stash; exclude both from update clean/stash paths. No broad fixture or e2e changes are authorized.

This is deliberately one integration leaf: recovery, worker state, uploads, rebuild publication and storage updates currently share these files/locks. Do not pretend that five agents can independently patch them safely. If source review shows this is too large, split it sequentially at lease/startup versus admission/publication boundaries; retain one writer per file and add integration gates.

Wire C2–C4 into both desktop and CLI paths. Create containment before any uv child, serialize provisioning, reserve the listener exclusively on Windows before Store mutation, acquire data leases before Store seeding/recovery, then publish nonce-checked cheap readiness only when usable. Store construction on supported entry paths must never bypass ownership; audit direct Store callers and deliberately update fixtures where needed, without giving production an unguarded bypass.

Inventory all subprocesses and mutable operations. Stage **both** ordinary file uploads and returned action-plan uploads outside the long Store lock, with bounded socket waits and cancellation/disconnect cleanup. Track staged work until publication or rejection; revalidate run identity/state/revision under lock before publish. Move expensive acceptance rebuilds into cancellable staging with optimistic revalidation; keep final replacement/metadata publication bounded. Track lazy GET/HEAD writes and export rebuilds too. Do not hold an uncancellable Git/network wait inside protected publication. Preserve existing multi-file interruption limits; this plan adds no transactional journal guarantee.

Shutdown stops admission, cancels/reaps safe-stage children, marks queued/running work truthfully, finishes entered publication, stops HTTP from a separate thread, joins tracked handlers/worker, and releases leases only after writes/children end. CLI KeyboardInterrupt uses the same coordinator. There is no resident controller and no native-host self-job topology here.

Handle `/fsne/`, `/fsne/index.html`, relative assets/API/downloads and query navigation as well as legacy root routes and an external proxy mount. Normalize only the configured prefix, not arbitrary path segments. Existing frontend helpers already use pathname; change them only where route evidence requires it. No visual redesign. If template/JS edits are necessary, rerender the bundled page with its existing data and keep generated `ui/index.html` as task-owned validation output, not a new concurrent owner's source edit. Use one light widescreen screenshot for the joined mounted page if UI output changes. [C5 gates](gates/leaf-C5.md).

### C6 — Production launcher and browser adapter

**OWNS:** `desktop/__main__.py`, `desktop/launcher.py`, `desktop/browser.py`, `desktop/windows_shell.py`.

Short-lived bundled PythonW entry resolves absolute paths and checks authenticated live state before provisioning/heavy imports/Store construction. Start hidden Python backend with logs on cold launch; release serialization at usable readiness. Show meaningful starting/provisioning/error feedback and a log path using native dialogs; no permanent progress/controller process. Warm launch attempts validated best-effort activation, otherwise opens the app URL with an installed supported browser. Missing/policy-blocked browser is an actionable error, not a silent claim that an ordinary tab met desktop requirements.

Implement the C1-selected observed app-identity strategy and bounded optional repair. The observed identity is not guessed from a port, static title or stale `--focus` syntax. C7 consumes a shortcut specification; C6 does not write shortcuts itself. If C1 establishes that identity healing is needed, C6 calls the sole registration helper supplied by C7 after startup guard release. Keep that call optional until C7 exists: C6's pre-C7 gate uses explicitly pre-registered test shortcuts, and C7/C8 must prove the final repair path. Support Open, status, Quit/cancel confirmation and separately confirmed force Quit. Validate process ownership through live handshake and process creation identity before force fallback; do not terminate personal browser processes. Browser close and launcher exit cannot close the backend's job handle. If force fallback cannot safely identify a stalled instance, report that limit and leave the gate open. [C6 gates](gates/leaf-C6.md).

### C7 — Registration and checkout updates

**OWNS:** `desktop/registration.py`, `desktop/assets/**`, `register-fsne.bat`, `start-fsne.bat`, `update.bat`, `tests/test_launcher_storage.py`, `.gitignore`, `README.md`, `runtime/README.md`.

Create reversible per-user Desktop/Start shortcuts and a visible Quit FSNE action targeting the bundled PythonW launcher with correct quoting, working directory, observed identity and branded multi-size ICO. No elevated installer, auto-pin or file association. Do not delete business data on unregister. Preserve the explicit console/server entry documented by C0 rather than accidentally removing CLI usage.

Update behavior: require Quit; acquire the installation maintenance lock and retain it through the existing update operation so launch cannot race the check. Verify the authenticated backend is gone plus no owned runtime/provisioning process still holds the checkout. Detection failure refuses to update; no blind kill or forced Quit. Exercise existing reset/stash/clean behavior only in a disposable update checkout; do not expand its destructive scope. Confirm obsolete new desktop source is handled without deleting logs/data and adjust relevant existing contract tests for intentional entry changes. Test unchanged cached-dependency offline launch and dependency-change failure recovery. [C7 gates](gates/leaf-C7.md).

### C8 — Join, reverify and release decision

**OWNS:** `docs/app-wrapper/implementation/gates/node-C8.md`, `docs/app-wrapper/implementation/evidence/C8/**`, PLAN state/status updates. Parent performs only conflict/contract repairs required to join the authorized leaf results; substantive repair returns to the file owner, with its gates reopened.

Reverify exact joined commits, then run the [release ledger](gates/node-C8.md). Never infer integration from independent leaf summaries. On native failure, leave the corresponding gate open and name the observed failure. Optional identity experiments may be deferred with rationale; required pin/Quit/data/cleanup behavior cannot. Native-host fallback is a new scoped decision after evidence, not hidden scope growth.

## 5. Isolation and dispatch rules

- This repository's AGENTS.md takes priority: no reading/copying another task's unmerged work, touching another task's processes or preview route, or integrating branches without user authorization. This plan alone starts no agents or merges. Future explicitly assigned leaves coordinate only within that authorized implementation task.
- Use isolated worktrees when outputs may collide. Each leaf has its own temporary data, settings path, logs, loopback port and preview slug; never touch live Documents/FSNE data. Parent validation uses the parent worktree's own app process. Production 8770/coexistence checks require a reserved Windows slot; do not silently move the release test to a different origin.
- One authoritative ownership map is the table/briefs above. The per-leaf ledgers include source, test and evidence paths. Freeze and distribute C0 through an authorized integration commit/snapshot before dependent dispatch. Pass only the contract, leaf brief, verified dependency revisions and its ledger. A dependency report without consumable authorized source is insufficient.
- Use unlazy ownership claims before concurrent dispatch and release after parent verification. Claims coordinate cooperating agents; they neither isolate files nor grant cross-worktree permissions. Separate worktrees have separate local claim directories, so the parent must also enforce this global disjoint map. Follow the installed skill's checker instructions; do not assume its machine-local path exists on Windows.
- Initialize a task-local `.unlazy/fsne-browser/PLAN.md`, root ledger and `gates/` from these saved planning artifacts when execution begins, keeping that runtime state untracked. Assign the exact same source/evidence ownership as these ledgers, not a wildcard over all docs. Parent alone updates shared status. Keep the checked-in planning ledgers synchronized deliberately; do not let agents edit both ledgers independently.
- If an interface changes, reopen affected gates, revise the contract/dependencies and communicate the new authorized revision before dispatching consumers. Parent alone updates `WAITING -> READY -> IN-FLIGHT -> VERIFIED`; `ABANDONED` is a visible blocker/handoff, never completion. C8 remains OPEN until every required child and joined gate is verified.

## 6. Gate discipline and minimum necessary verification

The [planning ledger](planning-GATES.md) checks only this document. The [root release ledger](gates/node-C8.md) and eight leaf ledgers prove future implementation and are intentionally unchecked. Evidence must identify revision, platform/browser/runtime versions, command or reproduction, own test process/data, exit status and decisive result. Screenshots alone cannot prove hidden process cleanup or data integrity. Source reading, syntactic compilation and a successful TCP connect cannot prove Windows behavior.

Before work, parse inherited ledgers with the unlazy checker `--status` and inspect every CHECK/script. Approve understood commands only. Re-run runnable gates with `--reverify` on return; inspect native evidence and reproduce consequential outcomes on the joined Windows revision. A zero-test run, all-skipped Windows run, known failure hidden by a success marker or absent runtime is not success. A Linux result is labelled Linux. Future commands below require project uv/dependencies; native checks use the bundled Python 3.14.10 and actual Windows. The checker itself needs Node where used; Node is an agent verification tool, not an end-user dependency.

Keep checks narrow:

| Area | Necessary check | What to avoid |
| --- | --- | --- |
| C2 ownership | One focused process-check file exercising cancellation/reap/error and Windows containment; controlled child/grandchild processes | Per-function mock tests claiming native job proof |
| C3 ownership | One focused lease-check file using independent processes, conflicting/aliased roots and failed switch rollback | Thread-only locks or asserting a lock file exists |
| C4 lifecycle | One focused state/control file exercising admission/stop/publication boundaries; actual Windows ACL/local-control probe | Generic RPC/session/auth framework or pretending same-user checks reject other users |
| C5 integration | Extend existing server/storage/action-plan checks only for changed behavior; rerun relevant runtime checks because provisioning changes | Whole repository, calculation-algorithm, browser e2e or unrelated JS suites |
| C6/C7 shell | Real Windows walkthrough, shortcut target/property readback, process observations and existing launcher/update checks | New broad UI suite, screenshot-only cleanup claims, live destructive update tests |
| C8 release | One shared realistic workflow and controlled failure/conflict probes, covering multiple gates per run | Repeating the same workflow independently for every leaf |

New tests are justified for concurrency, cleanup and authority boundaries where the failure matters. Extend existing files instead of duplicating fixtures. Do not add tests that merely assert filenames, docs, constants or implementation strings except adapting the repository's already existing delivery contracts. Manual gates below are concrete native experiments, not permission to substitute a prose opinion. Convert a repeatedly executed native observation to a small reusable probe only if that makes verification more reliable; no general test harness is required.

No new `tests/e2e_*`, mobile/tablet/dark-mode validation or broad benchmark suite. A normal browser page closes on X and stops its own JS; this design adds no hidden retained renderer/polling system. Do not add visibility plumbing solely to imitate the native alternative.

For measurements, collect an initial same-machine baseline and candidate sample with real saved-report size and process accounting. Report raw values and conditions without declaring a statistically established winner. Thirty-run percentile comparisons from the proposal apply only if a comparative performance claim is pursued; they are not required to ship a correctness improvement. No arbitrary RAM/time threshold gates this plan. Warm-path evidence must show no dependency provisioning or second Store/backend; that is distinct from proving lower latency.

## 7. Closeout contract

Each leaf does four passes: complete deliverable, expert reread, defect hunt, then low-cost polish until a pass finds no unresolved defect. Return owned paths/commit, gate counts, exact evidence, observed limits and anything not implemented. Parent independently reruns runnable checks and verifies manual/native evidence before VERIFIED, then reopens stale evidence after consequential changes.

Do not silently remove a failed gate. Record `ABANDON: <id> <reason and handoff>` in its ledger if genuinely impossible; preserve the checkbox and report the abandonment. A missing Windows host, blocked browser policy or unresolved data race is a blocker. Do not call the release complete while any required gate is unmet or abandoned.

Current implementation gate results: C0 2/2, C1 3/3 mechanism scope, C2 3/3 helper scope, C3 3/3 helper scope verified; no abandonment. C4 helper gates G1/G2a/G3 accepted on post-R2-1 exact source (native-transcript-post-R2-1.txt SHAf66d916d...), source CODE_GREEN under C4-review-2.md focused addendum. Actual second-logon and remote-client coverage remain open; ordinary HTTP audit belongs to C5:G6/C8. C5 is VERIFIED 6/6 after C5-review-1.md focused CODE_GREEN addendum and parent native run6. C6 remains unverified with required native scenarios and independent full review outstanding; both requested Opus review attempts returned a provider usage-limit error before a response. C7 is VERIFIED with the G2 pin portion transferred to C8:G4; C8 remains open.

Backend/launcher handoff agreed by C5/C6 via parent: bundled absolute python.exe -B <absolute checkout>/start.py --desktop; isolated test options --state-dir ABS --port N (port override only with state-dir), --host only for server mode. Launcher retains shared maintenance through authenticated readiness or failed-child exit, releases startup immediately after spawning; backend takes its own shared maintenance before startup and repeats authenticated discovery before exclusive bind/Store construction. Existing root environment precedence is retained.

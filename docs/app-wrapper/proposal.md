# FSNE desktop launcher architecture proposal

**Updated recommendation after studying Norm's implemented launcher: harden FSNE's backend lifecycle, then test a Norm-style browser-app launcher first before committing to a native WebView2 host.** Norm creates real Desktop/Start shortcuts that start Python, then matches their taskbar identity to the browser window. Its prescribed launcher pin can restart the server after Quit. A native executable is therefore not inherently required by the user's icon/pinning requirement. The [three-reviewer Norm comparison](norm-comparison.md) records the evidence and revised judgments.

The [fresh three-reviewer search for a better-than-Norm approach](better-launcher-synthesis.md) refines that first candidate: a short-lived stdlib-only `pythonw.exe` launcher starts or reuses hidden `python.exe`, with a distinct `/fsne/` app URL, validated best-effort window activation, and a backend-owned Job Object containing only calculation/helper children. No reviewer demonstrated a better replacement architecture. Matching-shortcut running-window pinning, direct browser-window identity assignment and installed PWA identity remain experiments, not prerequisites or proven improvements.

Keep FSNE's HTML, HTTP interface, calculation pipeline and saved data model. Both candidates must leave the hidden server and accepted calculation work alive when the window closes, and **Quit FSNE** must stop the owned backend tree. Data ownership, safe shutdown and child containment are required with either renderer.

The stronger window-control candidate remains a small **C++/Win32 `FSNE.exe` with WebView2 Evergreen**, its own stable app identity and tray, and the existing hidden Python server. It can retain the page for fast, state-preserving reopen and avoid browser-ID shortcut repair. Select it if real Windows coexistence/pinning/reopen tests justify its extra native integration. Opus's separate bundled `pythonw.exe`/`ctypes` WebView2 controller is another host implementation to compare; Tauri v2 is the maintained-framework fallback. No Windows wrapper benchmark has established a fastest or lowest-total-memory implementation.

Prepared and updated 2026-11-29 against FSNE revision `8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18`, with the user's authorized read-only Norm reference at `7aa1f2210a29dc252b3a0b37c4066b165b1549f5`. Scope: architecture and implementation plan, not a working wrapper. The [initial review synthesis](review-synthesis.md) preserves the first research round; [Norm comparison](norm-comparison.md) is the subsequent decision update. Supporting framework research is in [research.md](research.md).

## 1. The required user experience

- Install/open **FSNE**, with a branded icon and correct taskbar grouping.
- Provide real Desktop and Start menu shortcuts targeting the selected FSNE launcher, with a branded icon.
- Allow user **Pin to taskbar** and relaunch after Quit. Norm's supported route pins the launcher shortcut; pinning the running browser window is a separate behavior to test. A native-owned window is the stronger option for normal running-window pin/relaunch.
- The window's **X** and Alt+F4 leave the hidden server and accepted calculations running. The browser candidate closes its page; the native candidate can hide/retain it. Preserving the page's unsent state and providing a tray are additional native-design capabilities, not requirements the user already imposed.
- Reopen from Desktop/Start or the pin reuses the server. Native mode also restores the retained window from its tray. A click on an already-grouped taskbar button normally activates its window without rerunning the launcher; re-executing a launcher is a different case.
- An explicit **Quit FSNE** action stops FSNE. Its lifecycle permission must remain local even when the existing UI is accessible through a trusted-tailnet proxy. If calculation work is active, explain cancellation; publication already at its short commit boundary finishes before orderly exit. A separate **Force quit** is available only when orderly shutdown stalls.
- No console window flashes during server startup, calculations, action-plan rebuilds or Git operations.
- No launch-at-login, elevated service, account system or cross-platform support is required for the first version. Existing command-line/server use remains a supported explicit mode with the same storage-ownership protections.

## 2. What the app actually is

This is a local data application with a browser frontend, not a standalone HTML report or JavaScript SPA that can simply be put into an executable.

```mermaid
flowchart LR
    BAT[start-fsne.bat] --> START[start.py]
    START --> DEPS[Check lock fingerprint\nProvision .fsne-packages only if needed]
    DEPS --> MAIN[server.__main__]
    MAIN --> STORE[Store\nRecover metadata + start worker]
    MAIN --> HTTP[ThreadingHTTPServer\n127.0.0.1:8770]
    HTTP <--> WEB[Browser\nHTML + inline report data + JS]
    WEB --> UP[Upload / start / plans / settlement]
    UP --> STORE
    STORE --> PIPE[Python calculation subprocesses]
    HTTP --> REBUILD[Request-thread rebuild subprocesses]
    STORE <--> DATA[Documents/FSNE\nruns + history + settings]
    REBUILD <--> DATA
```

| Area | Source and observed behavior | Consequence for the wrapper |
| --- | --- | --- |
| Delivery | `start-fsne.bat:7` calls the bundled `runtime/windows-x64/python.exe -B start.py`; `runtime/README.md` identifies Windows 10/11 x64 and CPython 3.14.10. | Reuse the interpreter already shipped; build a Windows x64 GUI launcher. |
| Dependencies | `start.py:29–108` fingerprints `uv.lock` and Python minor version, installs hash-verified wheels into staged `.fsne-packages`, then atomically swaps the folder. | Separate first-use provisioning from ordinary launch. Show progress/errors, and never invoke uv on a normal unchanged offline launch. |
| Entry | `server/__main__.py:6–24` eagerly imports the app, constructs `Store`, binds the server and optionally opens the default browser. | Desktop mode must omit `--open-browser`, guard singleton/data ownership before construction, and expose a real readiness signal. |
| HTTP | `server/app.py:94–469` serves HTML and mutable run/storage/planning interfaces with `ThreadingHTTPServer`. No desktop health/shutdown protocol exists. | Preserve real loopback HTTP and relative routes. Add a narrow private lifecycle interface rather than loading a file or exposing an unauthenticated Quit URL. |
| Display | `ui/render.py:14–47` combines template/JS/sample downloads and report JSON; `server/app.py:317–388` loads/re-enriches older completed runs before rendering. | A ready server is not the same as a ready report. Retain frozen results and report identity; do not rebuild business calculations on launch. |
| Delivery cost | `server/app.py:60–70,101–110` caches gzip for large HTML; completed report pages can contain substantial inline data. | A lighter shell alone cannot eliminate JSON parsing, derived-view upgrades, rendering or first gzip cost. |
| Frontend state | `ui/onboarding.js:31–38,650–731` derives URLs from the page's origin/path, polls every 2.5 seconds and restores drafts; `ui/template.html:2030` remembers sidebar state in localStorage. | Preserve the HTTP origin, persist the WebView profile, pause hidden polling, refresh status on resume. A `file://` or unrelated custom origin changes behavior. |
| Jobs | `server/runs.py:160–174,562–667` owns a daemon queue worker and runs Python children for report, movement and dashboard steps, with up-to-hour process waits. | Hidden mode must retain the backend. Quit needs cancellation/admission control and descendant cleanup. |
| Other subprocesses | `server/action_plans.py:174–232` rebuilds accepted plans in a request thread using `subprocess.run`; `:121–140` launches Git. | Tracking only `Store.process` misses real work. All child creation and mutation phases must participate in desktop shutdown. |
| Persistence | `server/runs.py:49–105` resolves actual Windows Documents, including redirection; `server/storage.py:36–81` persists settings. Run snapshots, accepted inputs and history live outside the checkout. | Keep business data paths and precedence. Use LocalAppData for shell logs/profile/runtime state, not to silently migrate Documents data. |
| Recovery | `server/runs.py:173–184` marks queued/running records failed during Store construction. | A duplicate launcher must never instantiate another Store against active data. A second instance currently can alter metadata before its port bind fails. |
| Current stop | `server/runs.py:212–216` drains accepted work on `close()`, but `server/__main__.py` does not call it. Its interrupt path is not a complete lifecycle coordinator. | Do not equate `close()` with cancel-and-quit, or wait indefinitely for all jobs. |
| Updates | `update.bat:12–17` detects runtime Python/PythonW, and its instructions tell users to close the launcher window. | That wording becomes wrong with close-to-background. Require **Quit FSNE**, verify actual process exit, and preserve user data. |

The calculation core is Polars plus Calamine/fastexcel, openpyxl and xlsxwriter. Files go through draft uploads, configuration, queued/running calculation, a frozen completed report, returned-plan acceptance and finally settlement/reopening. The shell should not acquire responsibility for interpreting those states or calculating reports; Python remains their sole owner.

### Measured current backend baseline

An isolated probe launched this worktree's unchanged `start.py` five times, each with new empty runs/history/settings folders and its own free loopback port. It stopped each owned child before the next launch. Results:

| Measurement | Observation |
| --- | --- |
| Median process start → successful empty `/api/runs` response | **788.43 ms** |
| Median server RSS after opening the empty workspace | **65,112 KiB**, approximately **63.6 MiB** |
| Empty workspace HTML | **563,857–563,861 bytes** |
| First empty-page GET in each fresh server | **32.688–37.826 ms** |
| Second empty-page GET | **9.951–11.241 ms** |

Evidence: [baseline-linux.json](baseline-linux.json), reproduced with `uv run --frozen python docs/app-wrapper/measure_baseline.py`.

These are **Linux, Python 3.11.16, warm-filesystem diagnostic measurements**. They exclude Windows launch, WebView2, full reports, browser parsing, initial dependency installation and baseline history seeding. They do not establish Windows startup time or a framework winner. They do establish that backend startup and retained Python memory must appear in any honest performance account.

## 3. Browser-launcher candidate, native alternative and shared lifecycle contract

### Browser launcher to test first

Use the bundled `pythonw.exe` for a short-lived stdlib entry that checks the live instance before provisioning or importing the application. A cold launch starts hidden `python.exe` with redirected logs; a warm launch reuses it. Start/desktop/pinned shortcuts target this entry, so launching after Quit can start Python again. Serialize startup until usable readiness, then release the guard before optional browser identity repair.

Test `http://127.0.0.1:8770/fsne/` as the canonical app-window launch URL to distinguish FSNE from Norm's root-path browser identity while preserving the existing origin. This requires explicit prefix handling for pages, APIs and downloads. Observe the actual browser/profile AppUserModelID and validate it plus a live browser HWND/executable when attempting focus; exact page-title matching is unsuitable and foreground activation remains best effort. A correctly matched shortcut may also support pinning from the running window; test it rather than assert failure or success.

The backend owns the sole non-inheritable kill-on-close job handle and assigns only owned Python/Git/uv children before resuming them. Keep both the backend and the personal browser outside this children-only job. This avoids a permanent native supervisor while preserving crash cleanup and permitting child termination without terminating the backend before it records cancellation. All owned spawn sites must use the helper; no breakaway. Storage/recovery leases, exclusive bind and admission/drain apply on every entry path.

For local control, use a user/session-restricted pipe or an explicitly scoped desktop capability. If an in-page Quit button is chosen, its capability must come only from the local launcher and must never appear in ordinary shared HTML; a proxy can rewrite Host and appear as a loopback peer. Private local `--quit` is a compliant Quit option too. Cookie/session exchange, a tray and a permanent controller are not automatically required. See [the new synthesis](better-launcher-synthesis.md) for alternatives, residual limits and the Windows experiments.

### Native host alternative

The diagram and native launch/window mechanics below specify the WebView2 candidate. Storage leases, exclusive bind, readiness, mutation admission, cancellation and child containment are shared requirements. The browser candidate reuses an external Edge/Chrome app window and implements lifecycle control in Python; a WebView2 host is not a prerequisite for those backend guarantees.

```mermaid
flowchart TB
    ENTRY[Desktop / Start / pinned shortcut\nStable FSNE.exe + AppUserModelID] --> CTRL
    TRAY[Native tray\nOpen · Status · Logs · Quit] <--> CTRL
    CTRL[Native controller\nsingle instance + activation + message loop]
    CTRL <--> VIEW[WebView2 HWND\nEvergreen engine + persistent profile]
    CTRL <--> IPC[Private lifecycle channel\nready / status / stop / stopped]
    IPC <--> PY[Hidden bundled python.exe\nHTTP server + Store + worker]
    VIEW <-->|Existing HTTP interface| PY
    PY --> CHILD[Calculation + rebuild + Git children]
    PY <--> DISK[Existing Documents/FSNE data]
    JOB[Backend-only Win32 Job Object] -. contains .-> PY
    JOB -. contains .-> CHILD
    CTRL -. owns non-inheritable job handle .-> JOB
```

**Three lifetimes, three owners:** the controller lasts until Quit; the backend tree lasts until coordinated shutdown; the window/webview is visible, hidden or released independently. The initial version can keep controller and WebView in the same executable process. A separate window-renderer executable or extra supervisor daemon is unnecessary unless measurement proves a need.

The desktop controller owns Windows identity, window/tray behavior, activation, backend process handles and cleanup. Python owns request admission, mutable-operation tracking, worker cancellation, storage leases and safe publication. The web frontend owns presentation and unsent page state. These responsibilities cross a small lifecycle interface rather than a general native bridge.

### Launch sequence

1. `FSNE.exe` sets a stable AppUserModelID before showing UI. Resolve its own install path directly; do not depend on the current working directory or shell PATH.
2. Acquire a per-user product singleton. A second launch sends **Open** to the live instance, then exits without importing Python or touching run metadata. Show a native starting/error window promptly; the UI thread never waits synchronously on uv or Python.
3. Resolve effective settings/environment paths without constructing `Store`. Acquire OS-backed leases for the canonical runs/history roots before recovery or mutation. Protect command-line entry and live Storage reconfiguration too; a second checkout/port must not bypass ownership. Lease acquisition order must be deterministic. When switching folders, acquire new leases before releasing old ones or changing settings. For redirected/UNC/shared folders, handle path aliases and test real cross-process exclusion; if cross-machine writing is intended, that requires a separate supported locking design.
4. Create a backend-only Job Object with `KILL_ON_JOB_CLOSE`, without allowing backend breakaway. Provisioning must also run inside this containment: do not launch an unowned uv/bootstrap process before the job exists.
5. Spawn bundled **`python.exe -B start.py`** suspended with `CREATE_NO_WINDOW`, valid redirected standard handles, a fixed working directory and explicit paths. Assign it to the job, verify success, then resume. Use native `CreateProcessW` (or an equivalent explicit binding): Python's public `subprocess.Popen` does not preserve a resumable primary-thread handle for this sequence. Only intended IPC/log handles may be inherited; the job handle must not be inherited. The contained startup child checks/provisions dependencies using the existing lock/fingerprint mechanism before loading the server. All Python/uv/Git launch sites use one deliberate no-window/standard-handle helper, with no breakaway. First installation may need network access; show its progress distinctly from routine launch. Setup should ideally provision once so normal launch stays short.
6. Backend claims the configured loopback listener before mutating recovery state, then constructs the Store under its storage leases and starts the HTTP loop. On Windows, verify exclusive bind behavior; the current global `allow_reuse_address=True` deserves an explicit desktop-mode check. A foreign port conflict is an error, never a reason to terminate an arbitrary process.
7. In parallel with backend startup, initialize the WebView2 environment off the critical native-first-frame path. Use a persistent custom UDF under `%LOCALAPPDATA%\FSNE\WebView2`. Check for Evergreen at setup/start and provide a clear missing-runtime recovery action.
8. Backend emits a versioned **Ready** event only after initialization and serving are usable. Verify instance nonce, protocol version and endpoint; successful TCP connection alone is insufficient. Then navigate to `http://127.0.0.1:8770/`. A cheap new health route may support diagnostics; avoid using the expensive report page as a health probe.

**First-version port policy:** preserve 8770 by default and explicit configuration rather than silently choosing a different origin. Existing URLs and frontend storage are origin-sensitive. A new WebView profile still starts with its own browser preferences; drafts and reports remain server-side. Supporting dynamic ports later requires moving/restoring relevant client state deliberately.

### Close and reopen

Default to **retain-and-hide for fast reopen**. On X/Alt+F4, hide the HWND and set WebView2 controller visibility false; retain the native message loop, tray icon, job handle and Python server. Avoid treating WM_CLOSE/last-window destruction as application exit.

Tell the frontend it is hidden and pause its timer-based polling and avoidable refresh/render work. Do not abort accepted backend jobs. Page-owned uploads, unresolved requests, local files and unsent text need explicit handling: continue pending work or retain the page until it reaches a safe quiescent point. Native/tray status comes from the lifecycle channel, not from an active hidden page.

At a safe page boundary, request the low memory target and optionally `TrySuspend`; both are best effort and version-checked. Do not suspend while relying on page JavaScript to finish an upload, acknowledge a save, receive a dialog response or complete shutdown coordination. If suspension fails, remaining hidden is a valid state.

On reopen, resume, restore normal memory target, show/foreground the existing window, and request fresh authoritative run status before enabling actions. Preserve selected report/filter/navigation state in the retained page. If backend identity/version changed, refresh through an explicit reconnect path rather than showing a stale writable dashboard.

**Lower-memory alternative:** close/release the webview after a chosen idle period, persist a small versioned UI-state record, and recreate it on Open. This must account for filters that currently exist only in memory, unsent notes, file inputs and sessionStorage. Do not implement it as a default before restoration and populated-report reload costs are measured. Hiding or suspending does not promise zero WebView processes or memory.

### Quit and process-tree cleanup

Use **Quit FSNE** in the tray and native menu. The window X remains a hide action. When active calculation work exists, offer **Cancel work and quit** or **Keep running**; do not silently drain every queued job. If idle, quit directly.

The shutdown path is a coordinated state transition:

1. Set lifecycle state to **Stopping** using a lifecycle lock separate from `Store.lock`. Refuse new uploads, starts, notes, plan acceptance, settlement/reopening and storage changes. Stop accepting duplicate Open as a request to start another instance.
2. Track all admitted mutable operations and phase boundaries, including request-thread action-plan rebuilds, downloads that lazily rebuild exports, page upgrades/cache writes and worker subprocesses. `Store.is_busy()` alone is insufficient and may itself wait behind a long Store lock.
3. Cancel queued calculation jobs with persisted metadata; request cancellation of running calculation/staging work. Terminate and reap the owned child through a common subprocess registry, then let Python finalize its operation. Keep non-cancellable publication sections short and visible. A long lock-held rebuild must expose a cancellable staging phase, rather than requiring Quit to obtain the same lock before it can request cancellation. Uploads currently stream network bodies while holding `Store.lock`; stage those bodies outside the lock, then revalidate run state and publish under the lock. Retain admission/operation tracking while staging, and clean up rejected or interrupted uploads.
4. Allow already-entered publication/settlement sections to finish. Existing multi-file replacement is not a crash-atomic transaction. Normal Quit must not deliberately interrupt between related file replacements and metadata updates. Stop UI-owned downloads or warn before ending them; their files are outside the app's ability to recover automatically.
5. Outside the serving thread, call `httpd.shutdown()`, then `server_close()`. Finish the worker's explicit stop policy, close logs/control channels, and emit **Stopped** after the backend no longer accepts or writes work. Acknowledge completion rather than just acknowledging receipt of the Quit request.
6. Controller waits for actual backend exit and checks remaining job membership. After graceful completion, terminate/reap any remaining owned descendants as needed; close the final job handle, destroy WebView/tray resources and exit. Do not assume waiting on a job handle signals ordinary graceful emptiness; use job accounting/notifications and retained process handles.

Set a short target budget for ordinary cancellation and display progress. A stalled publication requires an explicit **Force quit** choice, not an automatic hard kill disguised as a safe shutdown. Force quit/controller crash uses the Job Object to terminate the backend tree. On next launch, use existing interrupted-run recovery and report interrupted operations honestly.

**Known data-safety limit:** current plan acceptance, settlement and reopening perform multiple file/metadata changes. Forced termination or power failure can leave an incomplete publication. If unconditional recovery from those events becomes a release requirement, add a small publication journal/backup-and-recovery protocol in Python before claiming that guarantee. A wrapper or Job Object cannot create transactionality retroactively.

### Lifecycle contract

| Event | Required behavior |
| --- | --- |
| First launch | One controller, one backend; branded native starting window; explicit provisioning/error state. |
| X / Alt+F4 / close while calculating | Window hides; backend and accepted calculation continue; tray remains. |
| Shortcut/pinned launch while hidden | Existing controller resumes/shows window; no second Store or server. |
| Second launch while starting/stopping | Existing instance reports state; no duplicate backend or data recovery. |
| Quit while idle | Stop admission and HTTP, stop worker, reap owned children and exit. |
| Quit while calculating | Explain cancellation; stop queued/running calculation and staging work; finish short publication boundaries. |
| Quit while write is stalled | Show why shutdown is waiting; allow Keep running or explicit Force quit. |
| WebView renderer crash | Controller/server remain; recreate view and refresh state. Page-owned unsaved state may be lost. |
| Python crash | Show an error and logs. Restart only through an explicit recovery path after old tree cleanup; do not loop or rerun failed jobs silently. |
| Controller crash/forced termination | Job's last handle closes and owned backend tree is terminated. Next launch reports interrupted work. This differs from normal X/hide. |
| Explorer restart | Re-add tray icon on `TaskbarCreated`. Singleton and backend remain valid. |
| Foreign process owns 8770 | Clear startup error with configuration/log guidance; do not kill by port or process name. |
| Windows sign-out/shutdown | Attempt bounded normal shutdown; no promise to survive OS session end. Resume calculation is outside current app behavior. |
| Update | Require Quit and verified quiescence. An invisible running server still blocks update. |

## 4. Windows delivery and native-candidate identity

For the smallest delivery change, keep the existing checkout as the installation for the first release, with a reversible shortcut-registration command and revised Quit/update instructions. A Norm-style shortcut targets the bundled Python GUI launcher and preserves that target when matching browser identity; its exact Windows behavior must pass the feasibility gate. Avoid copying Norm's port-agnostic app ID and static-title matcher unchanged. A distinct launch path such as `/fsne/` needs real local route support; changing only the URL without adding server handling would fail. See [Norm comparison](norm-comparison.md) for coexistence and profile tradeoffs.

If the native candidate is selected, add its trusted executable/build artifact. Its location must remain stable after shortcut creation. An HKCU Installed apps entry is optional; its removal action must not delete a user-maintained checkout or business data without an explicit data-removal choice. The remaining resource/AppUserModelID/installer mechanics in this section describe that native candidate.

For a later consumer-style installer, use a stable per-user location such as `%LOCALAPPDATA%\Programs\FSNE\FSNE.exe`, without admin access. Treat that as a separate delivery-channel decision: it replaces checkout-based Git updates. A setup package can include the app code, existing Python runtime and dependency wheels/packages; first-run uv provisioning is the compatible fallback, while a fully offline installer must include those dependencies and an Evergreen offline prerequisite when needed.

Embed a real multi-size Windows `.ico` and version/product metadata in `FSNE.exe`, with per-monitor DPI awareness. The tray icon, title-bar icon, taskbar icon and shortcut icon all derive from the same branded resource. The current HTML favicon is not a replacement for a Windows executable icon.

Use one stable AppUserModelID, for example `FSNE.Tool.Desktop`, shared by the process/window and installed shortcuts. Omit a release number so upgrades keep the same identity. Create Desktop and Start menu `.lnk` entries targeting the stable executable, with correct working directory, icon resource and AppUserModelID. Keep mutable state out of the installation tree.

The user pins FSNE from Start or its running taskbar button. The pin launches `FSNE.exe`; the singleton forwards Open to a hidden instance or starts a fresh instance after Quit. Validate that there is one taskbar group and no Python/Edge duplicate icon. A custom in-app pin prompt is optional and must follow Windows eligibility/user-gesture rules; it is unnecessary to deliver normal pinning.

Inno Setup is a suitable small installation tool; it adds no resident runtime. Signing, reputation and enterprise policy behavior require a real deployment check; an unsigned executable is not universally guaranteed to run or universally guaranteed to be blocked. Signing eligibility/cost and the distribution channel are unresolved deployment choices.

For the first wrapper release, preserve the existing update mechanism only in developer/check-out installs, revise its instructions to **Quit FSNE**, and make it detect the native controller too. A separately installed app needs an external post-exit updater/installer because a running `FSNE.exe` cannot replace itself normally. Do not run the repository's reset/stash updater inside an end-user installed bundle. A stable installation path, stopped-process check and staged installer are sufficient initially; a permanent update daemon is unnecessary.

## 5. Keep the native/web seam narrow

Continue serving the existing app over loopback. Preserve Excel/CSV downloads, file input dialogs, JavaScript confirmation dialogs, keyboard controls and native folder browsing. Give the COM folder picker the app window as an owner where appropriate so it cannot disappear behind FSNE.

The native bridge should expose only named presentation actions needed by this product: show/open logs, request Quit and report visibility/resume. Validate the expected origin and sender for every privileged message. Keep calculation/storage routes in Python; do not re-expose filesystem/shell execution through a broad native bridge. External navigation and new windows need an explicit policy so an arbitrary web page cannot acquire FSNE's host privileges.

Private local lifecycle IPC carries protocol version, instance nonce, Ready/Status/Stopping/Stopped and shutdown requests. An inherited private channel between controller and child is a small first choice; a secured local named pipe is also valid. Do not mix structured lifecycle messages with `start.py`'s dependency output or pipeline logs. A local activation pipe for subsequent launches must have explicit user/session access control and reject remote clients. Persistent PID/endpoint files are diagnostic hints; a live authenticated channel plus retained process handles establishes ownership.

Keep browser-mode and mounted-prefix behavior available. Desktop-only bridge calls must be optional in `ui/onboarding.js`/the template, so ordinary trusted-tailnet access continues to use the existing interface without gaining a desktop shutdown capability.

## 6. Why this recommendation beats adding a large wrapper

The requirement is Windows desktop identity plus control of an already functioning Python/browser application. Norm demonstrates a smaller implementation path using a Python launcher, real shortcuts and an external browser app window. Test that candidate first against FSNE's actual requirements. The native shell buys direct control of the HWND, explicit app-owned identity, retained UI state and background controls, while adding host/build/distribution work. Those benefits must earn their cost; they are not proof of better total speed or memory.

For an embedded native host, the strongest framework alternative is **Tauri v2**: it supplies maintained tray/window/single-instance/installer integration and can reduce handwritten native code. It still needs FSNE-specific data locking, cancellation, subprocess ownership and shutdown work. Choose it if the direct-native spike reveals a significant maintenance burden; do not pay for handwritten COM solely to win a few unmeasured kilobytes.

Among embedded WebView2 designs, the smallest added-toolchain alternative is a **separate** controller written with the already bundled `pythonw.exe` and `ctypes`, hosting WebView2 through the Microsoft loader. This can satisfy Desktop/Start/taskbar identity through process/window/shortcut AppUserModelID and relaunch properties; it does not require sharing the server's GIL or UI loop. Opus initially favored spiking it before choosing C++; after inspecting Norm, it recommends the browser-launcher feasibility test first. Its risks are asynchronous COM callback/refcount correctness, untyped bindings and an additional Python controller's memory/startup cost; its advantages are source-based updates and reuse of existing interpreter binaries. Neither option has proven a performance win here. A Python launcher plus a browser app window is a distinct alternative. Norm implements launcher-targeted shortcut pin/relaunch and browser-derived AUMID healing, so it is more complete than an ordinary URL launcher. Its real Windows behavior, coexistence with other loopback apps, browser-profile changes and FSNE's dynamic page titles still need validation; do not confuse this design with Python-hosted WebView2.

Wails v3, Electrobun's native modes, Neutralino and pywebview are credible alternatives, with current features and caveats compared in [research.md](research.md). None has been proven slower or heavier for this specific payload. Electron/CEF/Qt can work but add more renderer/runtime distribution than this goal currently warrants.

An Edge/Chrome app window is now a first feasibility candidate, informed by Norm's implemented launcher. It still needs an owner for Python startup/control, but that owner can be Python code rather than a new native executable. Browser processes must not be treated as owned merely because they show an FSNE URL. A PWA is a related but separate installation model.

## 7. Implementation sequence and evidence gates

The [parallel implementation plan](implementation/PLAN.md) is the execution breakdown for the corrected browser-first candidate. It declares exact file ownership, dependencies, a frozen interface boundary, isolated validation resources and [pending per-leaf/release gates](implementation/gates/node-C8.md). Its [planning gates](implementation/planning-GATES.md) certify only preparation of that plan.

| Chunk | Concrete deliverable | Parallel/dependency boundary |
| --- | --- | --- |
| C0 | Freeze lifecycle, process, storage, control and installation-lock contracts | Before fan-out |
| C1 | Bounded actual-Windows browser/shortcut/pin feasibility spike | After C0; parallel with C2–C4 |
| C2 | Common owned-child helper and backend-owned children-only Windows Job Object | After C0; separate new modules |
| C3 | Data-root leases and transactional lease replacement | After C0; separate new module |
| C4 | Admission/cancellation state, private local control and startup/update locks | After C0; separate new modules |
| C5 | Wire startup, Store ownership, all mutations/children, routes and shutdown | After C2–C4; one writer for shared existing files |
| C6 | Short-lived PythonW launcher, validated browser activation and explicit Quit | Start after C1/C2/C4; final verification joins C5 |
| C7 | Branded registration, checkout entry, update exclusion and instructions | After C5/C6 |
| C8 | Parent re-verification and joined Windows release walkthrough | After all required children |

The first spike does not require building native competitors. Required browser failures can justify a bounded identity/PWA/native follow-up; optional running-window pinning, retained DOM, tray and in-page Quit do not become baseline requirements. The selected browser topology keeps the backend outside its own children-only Job Object, with the personal browser outside containment. Native-host process/job mechanics earlier in this proposal describe the conditional native alternative.

Implementation has not started. Proposed locations include `desktop/` stdlib adapters, `server/lifecycle.py`, `server/ownership.py` and the existing server/startup files. Minimal frontend changes are conditional on real prefix/route needs. A native target/resources/build or installer channel requires a separately justified selection.

Avoid rewriting the data pipeline, introducing a JS build system merely to show the existing HTML, freezing another copy of Python, or adding a Windows service. Centralize platform process flags and lifecycle behavior instead of duplicating them across every subprocess call.

### Performance protocol

Measure on a representative low-spec Windows x64 laptop, plugged-in and battery where relevant, with Defender enabled and real saved-report sizes. Separate first install, first app launch, fresh process with warm files, closed-page reopen and any native-candidate retained-view reopen. A correctness release needs raw same-machine baseline/candidate observations with explicit limits; it does not require a broad benchmark suite. If claiming percentile performance comparisons, record at least 30 runs, describe cache conditions and runtime versions, and report total process-tree memory/private bytes rather than shell-only working set.

Record:

- Click → first app window/feedback; backend Ready; report first paint; report interaction ready; closed/hidden → restored interaction. Record native-first-frame separately when that candidate is used.
- Controller/backend/browser/helper/active-calculation process counts and memory, visible and after 60 seconds hidden.
- Hidden idle CPU, background polling and pending-request behavior; fully idle state separately from running calculations.
- Release binary, installed app/dependencies, first-download bytes and prerequisite runtime bytes separately.
- Quit latency and owned surviving-process count for idle, active calculation, request-thread rebuild and short settlement publication.
- Behavior after repeated close/open, renderer/backend/controller crashes, Explorer restart, stale activation hints, port/data conflicts, non-ASCII/OneDrive paths and updates while hidden.

Initial native-candidate **goals, not measurements or promises**: feedback within 150 ms, hidden reopen within 250 ms before any required authoritative refresh, controller executable near or below 1 MiB, and no recurring backend polling from a quiescent hidden renderer. Both candidates require zero owned backend/calculation processes after completed Quit; choose browser-candidate timing goals from the measured baseline. Adjust numerical goals after the Windows spike; the release gate is correctness plus an evidenced improvement over the baseline user experience, not an invented universal RAM limit.

Bundle or cache licensed fonts locally if offline appearance/startup is important: the template currently requests Google Fonts. Defer template/payload optimization until profiling attributes a visible delay to it; wrapper size is not a proxy for report responsiveness.

## 8. Decisions and limits

The current proposal assumes Windows 10/11 x64, one local desktop instance per user/data store, close-to-background within the logged-in session, and explicit cancellation when Quit meets calculation work. Retaining a webview for fast reopen is a native-candidate policy; closing the browser page is the smaller candidate's policy. Neither startup-at-login nor calculation recovery after OS restart is assumed.

Choose the shell after the Windows feasibility gate. In particular, do not silently promote a tray, retained DOM, branded Task Manager executable or pinning from the running window into requirements the user has already accepted. The user supplied real Desktop/Start icons and taskbar pinning; those remain acceptance criteria. If the simpler launcher passes them and the measured reopen experience is acceptable, the native build/signing burden needs a separate practical justification.

This work includes source study, independent official-source research, requested model reviews and the isolated backend baseline. It does not include a Windows executable, validated pinning, signed installer, real Windows memory/startup results, or a guarantee of crash-atomic settlement. Those are explicit implementation gates above.

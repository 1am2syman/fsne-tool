# Opus review: FSNE Windows desktop wrapper (architecture proposal only)

Reviewer: Opus (interactive foreground reviewer). Date: 2026-11-29. Scope: this worktree only. Application source was read, not modified. **I took no performance measurements.** The only numbers below are file sizes taken from the repository or lockfile, one byte count from Microsoft's NuGet package, and the parent's Linux baseline, which is labelled as theirs. Everything else is a design target or a claim from a cited source.

---

## 1. Verdict

**Use two processes with three separate lifetimes. The parent proposes the same split, and I agree with it. Where I disagree is which binary runs the desktop controller.**

1. **Backend:** the existing `runtime\windows-x64\python.exe` running `start.py`. Launch it with `CREATE_NO_WINDOW`, put it in a kill-on-close Job Object, and give it a private control pipe. It has no UI.
2. **Controller (desktop identity, tray, window, Quit):** this owns the process-wide AppUserModelID, the tray icon, the single-instance gate and the top-level window hosting Evergreen WebView2. It holds the job handle and lives until Quit.
3. **Window/WebView:** this can be created, hidden, suspended or destroyed independently. Closing it never stops the backend.

**For the controller binary I recommend a time-boxed spike first, then a choice:**

- **Option A, my preference if the spike passes:** a stdlib-only `ctypes` controller run by the bundled, PSF-signed `pythonw.exe`. It hosts the tray and the WebView2 window by loading Microsoft's signed `WebView2Loader.dll`. Under this option the repository gains no new compiled executable, toolchain or release channel. The controller is a `.pyw` file that `update.bat` updates like any other source.
- **Option B, the parent's choice and my fallback:** a small native C++ `FSNE.exe` with Win32 and WebView2. Choose it if the ctypes spike fails its acceptance checks, or if the project accepts code signing as part of its release process. That is a deployment constraint whose eligibility and budget are unknown to me. It is not a defect of native code.

Both options meet the new requirement for real Desktop and Start menu shortcuts and correct taskbar pinning. Both do it through the same shell mechanism: an explicit AppUserModelID on the process, the window and the `.lnk`, plus window-level relaunch properties (§4).

**Browser-only and Edge `--app` approaches fail that requirement.** The taskbar button and any pin belong to Edge's identity, and relaunching the pin does not start the FSNE backend.

Electron, Tauri, Wails, Electrobun, Neutralino and pywebview are all viable. Each adds a toolchain or runtime and solves nothing this app needs that the two options above leave unsolved (§5).

**The biggest risks are in today's server code, not the shell.** These are code bugs, and they must be fixed whichever shell is chosen:

- **Duplicate launches corrupt state.** A second launch constructs a `Store` before any singleton check and marks the first instance's running job as failed.
- **The port can be bound twice.** The server sets `SO_REUSEADDR`, which on Windows lets a second same-user process bind the occupied port without an error. Neither "port in use" detection nor the singleton can rely on that bind failing.
- **Mutations hold the global store lock during network reads.** Upload handling holds the lock while the request body arrives, so any window suspension or close during an upload can stall the whole store.

These are detailed in §3.

### Novel versus suitable

| Idea | Novel? | Suitable here? |
|---|---|---|
| Controller in the existing signed `pythonw.exe` via ctypes, with WebView2 via the MS loader | Moderately | **Yes, if the spike passes** (no new binary trust class, updates via git) |
| Copy `pythonw.exe` to `FSNE.exe` so Task Manager shows "FSNE" while the PSF signature stays valid | Yes | **No as a default.** Endpoint-protection rules commonly flag renamed interpreters (OriginalFilename mismatch). It also breaks `update.bat`'s process check. At most an opt-in. |
| Installed PWA (Edge) plus a localhost service worker | Somewhat | **No.** A pinned PWA relaunches `msedge_proxy.exe --app-id`, which cannot start the backend. The dashboard is `no-store`, tens of MB of inline data, so the service worker adds nothing. |
| Edge `--app=` window owned by a ctypes tray | No | **Only as a degraded fallback** when WebView2 is missing. It fails the pinning requirement. |
| Folder picker hosted by the controller (owner = FSNE window) via a `chrome.webview.postMessage` bridge | Small | **Yes.** It fixes foreground and owner problems for the backend-hosted dialog. |
| Tiered window idling: hide → Low memory target → TrySuspend → destroy after long idle | Small | **Yes**, gated on no in-flight page operation |
| Writing an HKCU Uninstall entry so FSNE appears in Settings › Installed apps without an installer | Small | **Yes** (cheap desktop feel) |

---

## 2. What the app does today: process, data and lifecycle trace

| Fact | Evidence |
|---|---|
| The launcher runs the bundled console interpreter `python.exe -B start.py --port 8770 --open-browser` in a cmd window. Closing the window stops the server. | `start-fsne.bat:6`; `README.md:29` ("close it to stop the server") |
| The embeddable CPython 3.14.10 runtime (24 MB on disk, `du`) ships both `python.exe` and `pythonw.exe` and has `_ctypes.pyd`, but no `_tkinter`. | `runtime/windows-x64.manifest.json`; `runtime/README.md:3` |
| `python314._pth` adds the repository and `.fsne-packages` to `sys.path`. Child interpreters inherit this. | `runtime/windows-x64/python314._pth`; `runtime/README.md:3` |
| On a lock-fingerprint mismatch, `start.py` runs `uv export` / `uv pip install` with inherited stdio and prints progress. A hidden process therefore needs a visible progress path for first run. | `start.py:29-109` (`ensure_packages`; `print` at 52; `subprocess.run` at 60, 72) |
| The largest dependency wheel is `polars_runtime_32` win_amd64 at 51,297,967 bytes (lockfile metadata). Backend size dwarfs any shell's size. | `uv.lock` |
| `server.__main__` constructs `Store()` before it binds the port, then calls `webbrowser.open`. Readiness is effectively "bound". There is no orderly shutdown other than `KeyboardInterrupt`, and `Store.close()` is never called. | `server/__main__.py:15-24` |
| `Store.__init__` mutates user data during construction. `_recover_interrupted()` rewrites every `queued`/`running` run as `bad`/"Interrupted", and `_backfill_label_counts` may read Excel. | `server/runs.py:144-176, 178-184, 232-244` |
| ⇒ A second launch corrupts the first instance's live job state before it learns the port is taken. | combination of the two rows above |
| The server sets `allow_reuse_address = True` on `ThreadingHTTPServer`. CPython 3.14 then sets `SO_REUSEADDR` before bind, and `http.server.HTTPServer` already defaults to it. | `server/app.py:466-468`; CPython `Lib/socketserver.py:469-470`, `Lib/http/server.py:143` (3.14 branch, fetched 2026-11-29) |
| ⇒ On Windows, `SO_REUSEADDR` lets a second socket forcibly bind a port already in use, and routing becomes indeterminate. The same-user exception keeps this possible even under "enhanced socket security". Microsoft says server applications must set `SO_EXCLUSIVEADDRUSE`. "Port 8770 must be available" is therefore not enforced. | [MS: Using SO_REUSEADDR and SO_EXCLUSIVEADDRUSE] |
| The worker is one daemon thread with one queued job at a time. Each step is `Popen([sys.executable, …], stdout=log, stderr=STDOUT)` with no creation flags, no job and no stdin. There is a one-hour timeout and kill, and cancel calls `terminate()` on the direct child only. | `server/runs.py:561-589, 601-627, 442-453` |
| Step 3 (`snapshot()`) runs **in-process** under `store.lock` and writes the run's history files. | `server/runs.py:642-652, 939-989` |
| `is_busy()` sees only the worker process or queued/running metadata. | `server/runs.py:186-190` |
| `ActionPlanCycle.accept()` runs `rebuild()` **inside an HTTP request thread while holding `store.lock`**. `rebuild()` runs up to three `subprocess.run([sys.executable,…], capture_output=True, timeout=3600)` children, then performs five sequential `replace()` publishes. `is_busy()` does not see this work. | `server/action_plans.py:182-199, 201-230` (subprocess at 219, publishes 226-230) |
| `settle()` (also under the lock) stages, then replaces the shared history `.xlsx`/`.parquet`, unlinks replaced months, updates several runs' metadata, then runs `git add/commit` with `capture_output` and 30 s timeouts. `reopen()` behaves similarly. | `server/action_plans.py:239-289, 291-317`; git at `121-139` |
| `save_file()` and `ActionPlanCycle.check()` **stream the request body while holding `store.lock`**, up to 1 GiB. The socket timeout is 120 s per read for writes. | `server/runs.py:296-322`; `server/action_plans.py:156-180`; `server/app.py:208-213` |
| ⇒ A stalled client upload blocks every other mutation, and also the worker's `update()` step bookkeeping, for up to the socket timeout per stalled read. | inference from the rows above |
| The folder picker is a COM `IFileOpenDialog` on a backend STA thread, called with `Show(NULL)` (no owner window). The ctypes vtable-call style is already established in this repository. | `server/storage.py:371-394, 396-500` (Show via `vcall(dialog, 3, …)` at 457) |
| Error text tells users to "Check the FSNE command window". Under a hidden backend that text is false. Under `pythonw`, `logging` output and `print` disappear (`sys.stderr`/`sys.stdout` are `None`). | `server/app.py:277-279` |
| Writes are guarded only by an `Origin` vs `Host` comparison. There is no Host allowlist or authentication, so an HTTP `/quit` would be exposed to cross-site request and DNS-rebinding abuse. | `server/app.py:207-213`; `README.md:88` |
| The page is the full dashboard with inline data ("tens of MB … compresses about 6x"). Every load re-renders from `data.json` and gzips it, keeping a three-item cache. | `server/app.py:62-72, 317-387`; `ui/render.py:14-48` |
| The frontend polls `api/runs` every 2.5 s. `api()` calls have a 5 min abort timeout. Uploads use `fetch` PUT. Drag-and-drop and `<input type=file>` are used, and blob `a.download` produces CSV exports. | `ui/onboarding.js:38, 99-123, 215-217, 657-668`; `ui/template.html:2321, 2380, 4145, 4262, 4270` |
| UI preferences (`rail`, `theme`) are in origin-scoped `localStorage`, and the return hint is in `sessionStorage`. A WebView2 user data folder starts empty, so a one-time preference loss is expected. | `ui/template.html:2030-2034`; `ui/onboarding.js:474, 643-649` |
| Fonts load from Google Fonts in `<head>`. Offline or on a slow network this can delay first paint whatever the shell. | `ui/template.html:8-10` |
| User data lives outside the repository, in `Documents/FSNE/{runs,history,settings.json}` (Known Folder, possibly OneDrive-redirected). The folders can be reconfigured live while idle. | `server/runs.py:49-89, 192-210`; `server/storage.py:37-81`; `README.md:37` |
| `update.bat` refuses to run if any `python`/`pythonw` image under `runtime\` is running (PowerShell). Its message says "Close the FSNE launcher window", which is wrong once the server is hidden. It then runs `git reset --hard @{u}` and cleans `src server ui`. | `update.bat:13, 95, 53, 64` |

**Process ownership today.** The console host is the de facto supervisor. Closing the cmd window delivers a close event to every process attached to that console, so pipeline children die with the server. **A hidden backend loses that safety net.** A Job Object therefore becomes mandatory, not an optional nicety.

---

## 3. Required backend changes (shell-independent)

1. **Singleton before any data access.** The first lines of `start.py`, before any heavy import or `Store()`, must create a named mutex such as `Local\FSNE.{sha256(install root)}`. On `ERROR_ALREADY_EXISTS`, the process activates the existing controller and exits. Separately, `Store` should open `<runs_dir>\.fsne-owner.lock` with an exclusive share mode (`msvcrt.locking` or `CreateFileW`, share=0) for its lifetime. Re-take that lock on `reconfigure()` before switching directories. This also protects two different checkouts or ports that point at the same Documents folders.
   - Because the handle is closed at process death, there is no PID file and no PID-reuse hazard.
   - A sync client such as OneDrive may report the held file as "in use". That is cosmetic; never put state in the lock file.
2. **Bind exclusively, and bind before recovery.** Set `allow_reuse_address = False`, and in `server_bind` call `setsockopt(SOL_SOCKET, SO_EXCLUSIVEADDRUSE, 1)` on Windows.
   - If the bind fails, report "port 8770 is used by another program" and never kill the owner. Name the owner via `GetExtendedTcpTable` if that is cheap, but only for display.
   - Order: bind → recover → start the worker → start `serve_forever` → send `READY` on the control pipe.
3. **Recover only under the ownership lock.** `_recover_interrupted()` may run only after steps 1 and 2 succeed.
4. **Quiesce primitive.**
   - Add `Store.begin_shutdown()`. It sets a `closing` flag so new mutations get HTTP 503 and no new jobs are accepted.
   - It cancels queued jobs (marking them `cancelled`, not "Interrupted"). It requests cancel on the running worker step, which today calls `terminate()` on the direct child; the job covers any grandchildren.
   - It then acquires `store.lock` with a bounded wait. Every request-thread critical section (settle, reopen, accept/rebuild, upload staging) runs under that lock, so acquiring it means they have finished.
   - Separate method from `Store.close()`, which currently drains every queued job (`runs.py:212-216`).
5. **Stop holding `store.lock` across network reads.** Stream the upload into the run's staging directory **without** the lock, then take the lock only to validate and publish (`save_file`, `cycle.check`). This one change removes the worst interaction with window suspension, closing and Quit.
6. **Logs.** Write a server log to `%LOCALAPPDATA%\FSNE\logs\server.log` (rotating), enable `faulthandler` to a file, and correct the "command window" message.
7. **Subprocess hygiene.** Add `stdin=subprocess.DEVNULL` everywhere.
   - **Console suppression (corrected after parent review):** Microsoft documents `CREATE_NO_WINDOW` as "a console application that is being run without a console window. Therefore, the console handle for the application is not set" [MS: Process Creation Flags]. Microsoft also says a console process inherits its parent's console by default, and that the system creates a new console when it starts a console process [MS: Creation of a Console]. So a console child of a parent without a console may get a new, visible console. The docs do **not** establish that a `CREATE_NO_WINDOW` backend gives its children a hidden console to inherit. My earlier claim that per-site flags are unnecessary is withdrawn.
   - Until a Windows test proves otherwise, **pass `creationflags=CREATE_NO_WINDOW` (via one shared helper) at every console-child site**: `runs.py:609`, `action_plans.py:126-135, 219`, `start.py:60, 72`. Do not use `CREATE_BREAKAWAY_FROM_JOB`.
   - The Windows test: launch the backend exactly as the controller will, run a pipeline step, an accept/rebuild, a settle (git) and a dependency install, and confirm that no console window appears and that every child is in the job.
   - Ownership still comes from job inheritance, not from per-site code.

---

## 4. Desktop identity and pinning (the new user requirement)

The mechanism comes from Microsoft's documentation [MS: AppUserModelIDs; RelaunchCommand; RelaunchIconResource; System.AppUserModel.ID]:

- Pick one explicit AUMID, for example `FSNE.Dashboard`. The form is `Company.Product[.SubProduct]`, with no spaces and at most 128 characters. Leave out the version so upgrades keep their pins.
- **Process:** call `SetCurrentProcessExplicitAppUserModelID` at controller start, before any UI.
- **Shortcuts:** create Desktop and Start menu `.lnk` files (`%APPDATA%\Microsoft\Windows\Start Menu\Programs\FSNE.lnk`) through `IShellLinkW` + `IPropertyStore`, with `System.AppUserModel.ID` set to the same AUMID.
  - Set the target, arguments, working directory and an `.ico` (`IconLocation`).
  - Microsoft states that the taskbar uses the shortcut carrying the matching AUMID to decide what to pin. If such a shortcut exists, its command line, icon and name supply the relaunch information.
  - PowerShell's `WScript.Shell` cannot set the AUMID property. Use COM, either via ctypes (as in `storage.py`) or natively.
- **Window:** set the AUMID through `SHGetPropertyStoreForWindow`, plus `RelaunchCommand`, `RelaunchDisplayNameResource` and `RelaunchIconResource` as a belt-and-braces measure. Set these before the ID; the command and display name must be set together.
  - This is exactly the documented "host process" scenario. **It is why a `pythonw.exe`-hosted window pins and relaunches as FSNE rather than as Python.**
- **Window icon:** `WM_SETICON` with a multi-size `.ico` (16/24/32/48/256) for title bar and taskbar.
- **Programmatic pinning:** `TaskbarManager.RequestPinCurrentAppAsync` requires the app to be in the foreground, have a Start menu entry and get a user confirmation. It was a Limited Access Feature until KB5074105 (OS builds 26100/26200.7705) [MS: Pin your app to the taskbar]. Recommendation: **do not auto-pin**. Offer a one-time "Pin FSNE to taskbar" hint, and optionally call the API only where it is available. Calling it from Python requires WinRT activation, which is a stretch goal.
- **Settings › Installed apps:** writing `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\FSNE` (`DisplayName`, `DisplayIcon`, `UninstallString` = `pythonw.exe desktop\fsne_shell.pyw --uninstall` or `FSNE.exe --uninstall`) gives an uninstall entry without an installer. The uninstaller removes shortcuts and the entry, never user data.
- **Pinned relaunch:**
  - Pin clicked while the controller is running in the background: the second process sees the mutex and calls `AllowSetForegroundWindow` for the owner process, then posts `WM_APP_OPEN` to the controller's hidden top-level window. The controller shows or recreates its window, and the second process exits.
  - Pin clicked after Quit: the controller starts, then the backend, splash, window.
  - The pin's target is the shortcut target, so **the checkout path must not move after the shortcuts are created**. Re-run "Create shortcuts" if it does.
- **Tray icon:** identify it by `hWnd` + `uID`, not `guidItem`. A GUID registration is bound to the binary's path; with `pythonw.exe` inside a movable checkout, a moved checkout would break the GUID [MS: NOTIFYICONDATAW, troubleshooting]. Re-add the icon on the `TaskbarCreated` broadcast, which goes to top-level windows after an Explorer restart and also on DPI change [MS: Taskbar]. The tray message window must therefore be a hidden top-level window, not a message-only window.

**What a `pythonw.exe` controller cannot fully hide:** Task Manager's process list shows `pythonw.exe` with the "Python" file description. Taskbar, Start, Alt+Tab, pins and Settings › Installed apps all show FSNE. Only a native `FSNE.exe` with its own version resource makes Task Manager show "FSNE" too. This is the one strongest identity argument for Option B. It is real, but only Task Manager users will see it.

---

## 5. Options assessed against this app

Shell bytes are not the cost driver. Every option keeps the 24 MB runtime, the ~51 MB compressed polars wheel (larger installed), the backend RSS, and one Chromium-family renderer holding a tens-of-MB inline page. I make no memory or startup claims for any option. The parent's Linux baseline (backend only, empty storage) is a median of 788 ms from process start to `/api/runs` and ~64 MiB RSS (`docs/app-wrapper/baseline-linux.json`). Its own caveat is that it says nothing about Windows or a renderer.

| Option | Meets desktop/pin requirement | New toolchain / runtime | Binary trust class | Window/backend lifetime split | Main costs |
|---|---|---|---|---|---|
| Default browser tab / Edge `--app` + ctypes tray | **No.** The window is Edge's; the pin is Edge's (or `msedge_proxy --app-id` for a PWA) and does not start the backend. Edge is uninstallable on EEA-configured Windows [Windows Insider blog, DMA] | none | existing PSF python | natural | fails the requirement |
| **A. ctypes controller in bundled `pythonw.exe` + WebView2 via `WebView2Loader.dll`** | **Yes** (process, window and `.lnk` AUMID plus relaunch properties) | none (one MS-signed DLL vendored with a hash, like the runtime) | PSF-signed interpreter + MS-signed loader | yes | hand-written COM vtables: create environment, controller, bounds, visibility, `TrySuspend`/`MemoryUsageTargetLevel`, `NewWindowRequested`, `WebMessageReceived`; no compiler type-checking; Task Manager shows Python |
| **B. C++ Win32 `FSNE.exe` + WebView2 (parent)** | **Yes**, fullest (own exe icon and version resource) | MSVC + WebView2 SDK (static loader possible [MS: static loader]) | **new unsigned exe unless signed** | yes | build/CI, signing decision, binary in git (locked while running, so update needs Quit) |
| Rust Win32/WRY or Tauri v2 | Yes | Rust + cargo; Tauri bundler/updater | new exe | Tauri exits when the last window is destroyed. `prevent_exit` interferes with normal process termination, so close-to-tray means hiding, not destroying [tauri-apps/tauri#13511] | fights the destroy-on-idle tier; updater/bundler duplicates git updates |
| pywebview (WinForms/EdgeChromium) | Mostly (AUMID via ctypes) | pythonnet + .NET Framework ≥ 4.6.2 in the controller [pywebview docs] | PSF python + pythonnet DLLs | `start()` must own the main thread and returns when the last window closes [pywebview AGENTS.md], so a destroy/recreate tier is awkward; no tray (needs pystray or ctypes) | CLR load in controller; dependency in `uv.lock`; embeddable-runtime compatibility unverified |
| Wails v3 (stable 3.0.0, 2026-10-26) | Yes | Go ≥ 1.26 | new exe | tray and services are first-class [Wails v3.0.0 release] | Go toolchain; weekly releases |
| Electrobun 2.0.x (native-runtime option; v2.0.7 2026-11-19) | Yes | Bun or Zig/Rust/Go plus Hutch | new exe | yes | young ecosystem; adds a JS/native runtime the app does not need [Electrobun compat/changelog] |
| Neutralino | Partial | Neutralino binary + extensions | new exe | via extension | process supervision is an extension concern |
| Electron | Yes | Node + bundled Chromium | new exe | yes | second Chromium copy; heaviest |

**Signing is a deployment constraint, not a verdict.**

- **SmartScreen Application Reputation** concerns files carrying Mark-of-the-Web, typically downloads such as an installer `.exe`. Signing helps, but reputation builds over time [MS: SmartScreen reputation; MS: code signing options]. A `git clone` does not itself add MOTW to checked-out files, but a downloaded Inno Setup installer would carry it.
- **Smart App Control** is separate. It is on only on some Windows 11 installs (clean install or reset, after an evaluation mode; recent updates allow enabling it from Windows Security). When in enforcement, it blocks binaries that Microsoft's cloud service cannot predict as safe **and** that are not validly signed. Its signature checks "apply to all executable files, not just those downloaded from the Internet" [MS: SmartScreen reputation; MS: SAC overview; MS Support: SAC FAQ]. It is commonly off on enterprise-managed devices, where WDAC or AppLocker policy governs instead. I make **no** blanket claim that an unsigned `FSNE.exe` will be blocked.
- **What Option A buys** is that the new code runs inside binaries that already pass whatever policy currently lets `start-fsne.bat` run `python.exe` from the checkout. The x64 `WebView2Loader.dll` in NuGet `Microsoft.Web.WebView2` 1.0.4370.26 is 195,424 bytes and carries an Authenticode certificate table naming Microsoft Corporation. I checked that string in the PE certificate directory; I did not validate the chain.
- **Option B is unproblematic** if the project can sign releases (for example Artifact Signing, whose eligibility is region- and entity-restricted [MS: Artifact Signing quickstart]) or if the target machines' policy allows the unsigned binary.

---

## 6. Recommended runtime behaviour

**Topology.** The controller (A or B) owns the job, the control pipe, the tray, the window and the user data folder `%LOCALAPPDATA%\FSNE\WebView2`. The backend `python.exe` runs `start.py --port 8770 --control-handle=<h>`.

**Job containment.**

- The controller creates a job with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` and keeps the only handle, which is non-inheritable [MS: Job Objects; JOBOBJECT_BASIC_LIMIT_INFORMATION].
- **In C++ (B):** `CreateProcess(CREATE_SUSPENDED | CREATE_NO_WINDOW)` → `AssignProcessToJobObject` → `ResumeThread`.
- **In Python (A):** the stdlib cannot do this, because `subprocess.Popen` closes the primary thread handle immediately (CPython `Lib/subprocess.py:1576`). Call `CreateProcessW` through ctypes with `CREATE_SUSPENDED | CREATE_NO_WINDOW` (no `CREATE_BREAKAWAY_FROM_JOB`), then assign to the job, then `ResumeThread`. Do **not** rely on assigning after `Popen`. That leaves a window in which the process runs outside the job; if the controller dies in that window, the backend is orphaned. Its correctness would also depend on backend start-up behaviour that this design should not have to assume.
- Nested jobs work on Windows 8+. If the controller was itself started inside a job, assignment nests unless UI restrictions forbid it [MS: Nested Jobs; AssignProcessToJobObject].
- **Never place the user's browser or Explorer in the job.** Under A, the WebView2 runtime processes are children of the controller, not the backend, so they are outside the backend job anyway. The controller always holds process handles, so it never kills anything by PID, name or port.

**Control channel.**

- Use an anonymous pipe pair inherited by handle value, which `STARTUPINFO.lpAttributeList` `handle_list` supports in CPython. It carries line-framed messages.
- Backend → controller: `READY port=…`, `BUSY …`, `STOPPING`, `STOPPED`.
- Controller → backend: `STATUS?`, `SHUTDOWN mode=graceful|cancel-jobs`.
- Do not mix it with stdout or stderr, which go to the log file (dependency-install output included).
- There is no HTTP control route at all. The pipe needs no ACL work because only the inherited handle can reach it.
- Second-instance activation goes to the **controller** through the mutex plus the window message, never to the backend.

**Readiness and cold start.**

- The controller shows its window at once with a local splash (`NavigateToString`).
- If `.deps-stamp` mismatches, a dependency install is pending. The splash then tails `%LOCALAPPDATA%\FSNE\logs\setup.log`, and the controller shows "Preparing dependencies (first run)…".
- On `READY`, navigate to `http://127.0.0.1:8770/`.
- Keep the fixed port 8770 in v1 for a stable origin and existing URLs, as the parent proposes. Ephemeral ports are future work and require state migration.

**Close (X).** Hide the window and keep the controller and backend running. Show a one-time tray balloon: "FSNE keeps running; right-click › Quit to stop". If a job is running, the balloon says so.

**Idle tiers (policy, all unmeasured).**

| Time hidden | Action |
|---|---|
| 0 s | `IsVisible=false` and `MemoryUsageTargetLevel=Low` (best effort; scripts continue) |
| after N s | `TrySuspend` (requires `IsVisible=false`; best effort; a running script finishes first; auto-resumes when shown) [MS: ICoreWebView2_3/_19; performance best practices] |
| after M min | destroy the controller and WebView (the WebView2 browser process group exits when no WebView uses the environment) |

- **Gate both suspension and destruction on "no in-flight page operation".** The page must tell the controller, through `chrome.webview.postMessage`, when an upload, accept, settle, reopen or long fetch starts and ends. Until §3.5 lands, a suspended page in mid-upload could hold `store.lock` server-wide for up to the socket timeout.
- Fast reopen comes from tiers 0 and 1. Tier 2 reclaims renderer memory at the cost of a full page re-render, gzip and parse on reopen.
- **Default N and M are a user decision** (§10). My default would be N = 60 s and M = 20 min.

**Reopen** (tray click, Start or Desktop shortcut, pinned icon): show and resume, or recreate and navigate. Then trigger an immediate `refresh()`, since the page polls every 2.5 s anyway.

**Quit** (tray menu, or `FSNE --quit` used by `update.bat`):

1. The controller asks `STATUS?`.
2. **If idle:** send `SHUTDOWN graceful`.
3. **If a calculation is running or queued:** show a native dialog naming the run and step, with **Cancel the calculation and quit** / **Keep running**. There is no silent wait-for-all-jobs; steps can run for up to an hour (`runs.py:613`).
4. **If a request-thread critical section is active** (settle, reopen, accept/rebuild): show "Finishing <operation>…". It is bounded by the lock acquisition in §3.4.
5. The backend shuts down in this order: `begin_shutdown()` → cancel → wait for the worker (bounded, about 10 s) → `httpd.shutdown(); server_close()` → `STOPPED` → exit.
6. The controller waits on the process handle. On timeout it offers **Force Quit**, an honest message that recovery may be needed, then `TerminateJobObject`.
7. Finally: `NIM_DELETE`, release the mutex, exit. Closing the job handle kills any stragglers.

**I agree with the parent:** never promise corruption-free hard kills. The publish sequences in `rebuild()` and `settle()` are multi-file and are not transactions.

**Crashes.**

- **Backend crash:** the controller sees the process handle signal, shows "FSNE stopped unexpectedly" with **Restart** and **Open log**. On the next start, the existing `_recover_interrupted` marks the run interrupted.
- **Controller crash:** the job closes and kills the backend and pipeline (intended). The tray ghost disappears on hover.
- **No watchdog daemon.**

**Logoff/shutdown.**

- The controller handles `WM_QUERYENDSESSION`/`WM_ENDSESSION` and calls `ShutdownBlockReasonCreate` while a critical section completes, then sends `SHUTDOWN cancel-jobs`.
- The backend is a console process and may receive `CTRL_LOGOFF_EVENT`/`CTRL_SHUTDOWN_EVENT` itself. It should install a `SetConsoleCtrlHandler` that begins quiesce rather than dying instantly.
- *Unverified ordering detail; needs a Windows test.*

**Folder picker.** Host `IFileOpenDialog` in the controller with the FSNE window as owner, via a WebView message bridge, so it is always in front. Keep the backend picker (`storage.py`) for plain-browser mode. The backend-hosted dialog lacks an owner and foreground rights once the server is hidden; *needs a Windows test*.

**WebView2 behaviour checks for this frontend:**

- Downloads (`report.xlsx`, blob CSVs) use WebView2's built-in download UI.
- Route `NewWindowRequested` and non-local navigations to the default browser.
- Keep browser accelerator keys enabled; the quick filter avoids them by design (`README.md:114`).
- Verify file drag-and-drop into the upload slots (`onboarding.js:215-217`).
- Check for the Runtime at start. It is preinstalled on Windows 11 and on most Windows 10 devices, but not all [MS: Evergreen vs fixed; Distribution]. Fall back to the default browser plus the tray, with a "WebView2 Runtime missing" notice.

**Update.**

- `update.bat` calls `FSNE --quit --wait` first. Under A that is `pythonw desktop\fsne_shell.pyw --quit`, which signals the controller window.
- Then keep the existing runtime-process check, extended to `FSNE.exe` under B.
- Replace the "Close the FSNE launcher window" text with "Quit FSNE from its tray icon".
- Under B, `FSNE.exe` is locked while running, so Quit is mandatory before `git reset` can replace it.
- After updating, offer "Start FSNE", optionally from the tray as Quit → update → relaunch.

**Install.**

- Keep the git checkout as the per-user install for v1. "Install" means a first-run, user-confirmed "Create Desktop and Start menu shortcuts" step plus the HKCU Uninstall entry, all reversible.
- Moving to an Inno Setup per-user installer under `%LOCALAPPDATA%\Programs\FSNE` is a **separate delivery-channel change**. It conflicts with `update.bat`'s git model, and a downloaded installer meets SmartScreen. Do it only together with a decision to replace git updates.
- No Windows service and no autostart.

---

## 7. Cost accounting (honest framing)

- **Constant across options:** the bundled runtime (24 MB on disk), `.fsne-packages` (polars runtime wheel alone is 51.3 MB compressed), backend RSS (parent's Linux figure ~64 MiB for an empty workspace; real reports more), and one Chromium-family renderer holding the inline dashboard.
- **Controller delta:**
  - A adds one interpreter process, the ctypes code and a 195 KB DLL.
  - B adds a small native exe.
  - Both add the WebView2 browser-process group, the same cost class as an Edge tab but in a separate user data folder, so no sharing with the user's Edge profile. Microsoft notes that Evergreen WebView2 and Edge are hard-linked when on the same version, which saves disk and memory [MS: Evergreen vs fixed].
  - I did not measure either.
- **Cold start is dominated by backend import, recovery and render plus the page parse**, not by the shell. The parent says the same; so does `baseline-linux.json`. The cheapest wins are binding early, the splash, and the in-flight gate so warm reopen avoids a reload.
- **Package and update complexity:**
  - A: one `.pyw` and one hashed DLL, delivered by git.
  - B: a build pipeline, a binary committed or released, and a signing decision.
  - Tauri/Wails/Electrobun: B plus a framework release cadence.
- **Maintenance burden:**
  - A's risk is hand-maintained COM vtable indices, which are silent crashes if wrong. Mitigate with a Windows CI smoke test that creates the WebView, navigates, hides, suspends and destroys.
  - B's risk is a C++ codebase in a Python/JS team.

---

## 8. Critique of the parent's conclusions (`parent-conclusions.md`)

**Agree:**

- The three lifetimes (§2 of theirs).
- Backend `python.exe` with `CREATE_NO_WINDOW` and redirected handles rather than a global `pythonw` swap. `sys.executable` is reused by children (`runs.py:609`, `action_plans.py:219`).
- Job containment that excludes browser and shared WebView processes.
- A singleton plus storage ownership before `Store`.
- No unauthenticated `/quit`.
- Cancel-and-quit rather than drain-all.
- No hard-kill corruption guarantees.
- Fixed 8770 for v1.
- Not silently pinning.
- Update must require Quit.
- The AUMID on process, window and `.lnk`.

**Disagree, or missing:**

1. **The controller binary choice is presented as decisive without addressing trust or signing.** A new compiled `FSNE.exe` is a new binary trust class. Whether that matters depends on SmartScreen (MOTW downloads, reputation), Smart App Control state on Windows 11, and enterprise WDAC/AppLocker policy. Those are deployment facts we do not know.
   - Option A meets the same desktop and pinning requirement inside already-trusted binaries: the documented host-process AUMID plus relaunch-property mechanism.
   - I recommend running a ctypes spike before committing to C++, and making a signing decision before shipping B.
2. **`SO_REUSEADDR` is missing.** The parent's plan says "occupied foreign port → clear diagnostic", but today's code will often *succeed* binding an occupied port on Windows (`app.py:466` plus CPython `socketserver.py:469`). Exclusive binding is a prerequisite for both the diagnostic and the singleton fallback.
3. **Per-site console suppression (withdrawn disagreement).** I originally called the parent's "wrap all subprocess sites" over-scoped. Microsoft's docs do not support my reasoning that children inherit a hidden console (`CREATE_NO_WINDOW` leaves the console handle unset [MS: Process Creation Flags; Creation of a Console]). **I now agree with the parent:** use one shared helper that passes `CREATE_NO_WINDOW` and `stdin=DEVNULL` at every console-child site, pending a Windows test (§3.7). Ownership still comes from job inheritance.
4. **"Launch suspended, assign, resume"** is right for C++. It is not available through `subprocess.Popen` (thread handle closed, `subprocess.py:1576`). Option A must therefore call `CreateProcessW` through ctypes with `CREATE_SUSPENDED` and no breakaway. Assigning to the job after `Popen` is not acceptable.
5. **The lock held across uploads** (`runs.py:296-322`, `action_plans.py:156-180`) is the concrete reason suspension or destruction is dangerous today. Fixing it (§3.5) is a cheaper and more robust answer than relying only on page-side "safe boundary" detection. Keep both.
6. **Warm hidden by default versus "lightest":** the parent's default (hide, quiesce, optional suspend) is right for "fastest reopen". The user asked for both "lightest" and "fastest". A tiered policy with a long-idle destroy reconciles them, and the thresholds belong to the user (§10).
7. **Per-user Inno Setup install under LocalAppData** silently changes the delivery channel away from git and `update.bat`. Keep the checkout as the install for v1, with shortcuts and an HKCU Uninstall entry created by the app.
8. **Tray identity:** use `uID`, not `guidItem` (path-bound GUID), and handle `TaskbarCreated`. The parent did not specify this.
9. **Folder picker ownership** (backend `Show(NULL)` once the backend is hidden) and **log/error text** (`app.py:279`) are user-visible regressions that the wrapper must address. Neither is in the conclusions.

**Answers to the parent's direct questions:**

- **Is a ctypes controller lighter without losing identity or responsiveness?** Identity: yes, per the AUMID documentation; the only gap is the Task Manager name. Responsiveness: the controller's UI thread does only message-loop and COM work, and the backend is a separate process, so there is no GIL contention with the server. "Lighter" in bytes and RAM is unmeasured and probably immaterial. The real gain is no new toolchain or trust class.
- **C++ versus Tauri?** C++ (or WRY without Tauri) is better here. Tauri's exit-when-last-window-destroyed model (#13511) fights the destroy tier, and its bundler and updater duplicate git updates.
- **Does suspension interact badly with outstanding requests?** Yes, today. A suspended uploader can pin `store.lock`. Fix the server (§3.5) and gate suspension on page-reported in-flight state. Microsoft documents `TrySuspend` as best effort, with a running script allowed to finish first.
- **Is warm hidden the right default?** For the first N seconds or minutes, yes. Not indefinitely, given "lightest".
- **Unsolved failure modes:** see §11.

---

## 9. Strongest opposing case (for B, C++ `FSNE.exe`)

- Hand-written COM vtables in Python are fragile and untyped, and they crash the controller silently when an interface index is wrong. Microsoft's WebView2 samples, headers and static loader are first-class in C++.
- Task Manager, Defender and IT inventory see a real "FSNE" product with a version resource.
- Startup has no interpreter cost.
- A single small signed binary is also a clean anchor for a future installer or MSIX.
- If the organisation can sign releases, the trust-class objection largely disappears, and B is the more conventional, better-supported build.

**My response:** this is a legitimate choice. It is why B is the named fallback and the spike has explicit acceptance criteria. A minimal WebView2 host needs only about a dozen interface methods and three completion handlers, which keeps the ctypes surface small and testable.

---

## 10. Assumptions that would change the recommendation

- **Signing is available and acceptable to the project:** prefer B.
- **Target machines enforce WDAC/AppLocker with publisher rules that do not include the PSF signer** (meaning today's launcher already fails there): no shell option helps without IT involvement.
- **The WebView2 Runtime is frequently missing on target PCs** (Windows 10 LTSC or managed images): ship the bootstrapper flow or accept the browser fallback.
- **Users must never see "Python" anywhere:** B.
- **The team moves away from git delivery:** an installer-based design (B plus per-user installer, possibly signed MSIX) becomes the natural fit.
- **Measured reopen after destroy is acceptable on target laptops:** destroy-on-close as the default (lightest); otherwise keep the tiers.

---

## 11. Unresolved questions for the user, and unsolved failure modes

**Questions for the user:**

1. Can releases be code-signed (and by which entity), or must the wrapper run without signing?
2. Idle policy: how long hidden before suspend, and before destroy? Is reopen speed or memory the priority?
3. Is Quit allowed to cancel a running calculation after confirmation, or must it refuse while one is running?
4. Is a first-run "Create shortcuts" prompt acceptable, versus an installer?
5. Should the tray offer "Update FSNE" (Quit → update → relaunch)?
6. Is a one-time loss of sidebar and theme preferences acceptable (new WebView2 origin storage)?

**Unsolved or needs a Windows test:**

- The ordering of console control events versus `WM_ENDSESSION` at logoff.
- Folder-picker foreground behaviour from a backend without an owner.
- Whether console children of a `CREATE_NO_WINDOW` backend flash a window without per-site flags (the design assumes per-site flags anyway, §3.7), and whether behaviour differs when Windows Terminal is the default console host.
- OneDrive "file in use" noise on the ownership lock.
- WebView2 file drag-and-drop into the upload slots.
- Google Fonts delay when offline.
- Two Windows sessions of the same user (the `Local\` mutex is per session, the storage lock is not; the storage lock wins, which is correct).
- Mid-publish crashes in `rebuild()`/`settle()`, which remain non-transactional. A recovery check for half-published runs is out of scope but recommended.

---

## 12. Sources (all retrieved 2026-11-29)

**Microsoft Win32 and shell:**

- Using SO_REUSEADDR and SO_EXCLUSIVEADDRUSE — https://learn.microsoft.com/en-us/windows/win32/winsock/using-so-reuseaddr-and-so-exclusiveaddruse
- Process Creation Flags (CREATE_NO_WINDOW, CREATE_BREAKAWAY_FROM_JOB) — https://learn.microsoft.com/en-us/windows/win32/procthread/process-creation-flags
- Creation of a Console — https://learn.microsoft.com/en-us/windows/console/creation-of-a-console
- Job Objects — https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects
- Nested Jobs — https://learn.microsoft.com/en-us/windows/win32/procthread/nested-jobs
- AssignProcessToJobObject — https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject
- JOBOBJECT_BASIC_LIMIT_INFORMATION — https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information
- Application User Model IDs — https://learn.microsoft.com/en-us/windows/win32/shell/appids
- System.AppUserModel.RelaunchCommand — https://learn.microsoft.com/en-us/windows/win32/properties/props-system-appusermodel-relaunchcommand
- System.AppUserModel.RelaunchIconResource — https://learn.microsoft.com/en-us/windows/win32/properties/props-system-appusermodel-relaunchiconresource
- System.AppUserModel.ID — https://learn.microsoft.com/en-us/windows/win32/properties/props-system-appusermodel-id
- NOTIFYICONDATAW (guidItem path binding) — https://learn.microsoft.com/en-us/windows/win32/api/shellapi/ns-shellapi-notifyicondataw
- The Taskbar (TaskbarCreated) — https://learn.microsoft.com/en-us/windows/win32/shell/taskbar
- Pin your app to the taskbar (TaskbarManager, LAF removal KB5074105) — https://learn.microsoft.com/en-us/windows/apps/develop/windows-integration/pin-to-taskbar

**Microsoft WebView2:**

- Evergreen vs fixed version — https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/evergreen-vs-fixed-version
- Distribute your app and the WebView2 Runtime — https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution
- Single-executable / static loader — https://learn.microsoft.com/en-us/microsoft-edge/webview2/how-to/static
- Performance best practices — https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/performance
- ICoreWebView2_3 TrySuspend — https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/icorewebview2_3
- ICoreWebView2_19 MemoryUsageTargetLevel — https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/icorewebview2_19
- NuGet Microsoft.Web.WebView2 1.0.4370.26 (loader size and certificate-table inspection) — https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4370.26/microsoft.web.webview2.1.0.4370.26.nupkg

**Microsoft trust and platform:**

- SmartScreen reputation for app developers — https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation
- Smart App Control overview — https://github.com/MicrosoftDocs/windows-dev-docs/blob/docs/hub/apps/develop/smart-app-control/overview.md
- Smart App Control FAQ — https://support.microsoft.com/en-us/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions
- Code signing options — https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options
- Artifact Signing quickstart — https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart
- Edge PWAs on Windows — https://learn.microsoft.com/en-us/microsoft-edge/progressive-web-apps/ux
- DMA changes (Edge removal in EEA) — https://blogs.windows.com/windows-insider/2025/06/02/updates-to-windows-for-the-digital-markets-act/
- VBScript deprecation (why not to use a `.vbs` hidden launcher) — https://techcommunity.microsoft.com/blog/windows-itpro-blog/vbscript-deprecation-timelines-and-next-steps/4148301

**CPython:**

- `Lib/socketserver.py`, `Lib/http/server.py`, `Lib/subprocess.py` (3.14 branch) — https://github.com/python/cpython/tree/3.14/Lib

**Frameworks:**

- pywebview web engine and install docs — https://pywebview.flowrl.com/guide/web_engine ; https://github.com/r0x0r/pywebview/blob/master/AGENTS.md
- Tauri window API — https://v2.tauri.app/reference/javascript/api/namespacewindow/
- Tauri exit-on-last-window issue — https://github.com/tauri-apps/tauri/issues/13511
- Wails v3.0.0 release — https://github.com/wailsapp/wails/releases/tag/v3.0.0
- Wails status — https://wails.io/status/
- Electrobun compatibility — https://docs.electrobun.dev/electrobun/guides/compatability/
- Electrobun v2.0.7 changelog — https://docs.electrobun.dev/electrobun/guides/changelog/v2-0-7/
- webview/webview built-in WebView2 loader — https://github.com/webview/webview/pull/783

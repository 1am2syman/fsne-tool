# Lightweight Windows wrappers: primary-source research

Researched 2026-11-29 for FSNE, source revision `8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18`. This is the parent reviewer's independent web research. The other requested researchers maintain [Opus's review](opus-review.md) and [Neon's review](neon-review.md). Framework features below are documentation claims; no wrapper was compiled or benchmarked during this proposal.

## What current sources change about the decision

1. **Shared Chromium is the relevant minimum for this app's existing UI.** WebView2 Evergreen reuses a runtime shared with other WebView2 apps; it still creates browser, renderer and helper processes. A small shell binary does not imply a small total running application. Fixed Version WebView2 adds over 250 MB according to Microsoft, so it does not fit the minimum-download objective. Detect/install Evergreen during setup, not on every launch. [M1–M3]
2. **A hidden webview is not a released webview.** Current WebView2 supports a low memory target and best-effort suspension. `TrySuspend` requires controller `IsVisible=false`; it can fail even with a successful HRESULT, and it pauses web activity. `Close` releases the controller; browser exit and file release are asynchronous. These give a spectrum between fast reopen and minimum retained renderer memory. [M4–M7]
3. **Windows identity is a first-class part of the architecture.** Explicit AppUserModelID must agree across the app process/windows and shortcuts. A proper Start shortcut supplies pin/relaunch information. Merely assigning an icon to a shortcut targeting Python does not establish a correct app identity. Windows taskbar pin requests are user-approved; Microsoft explicitly says not to request pinning from an installer. Manual user pinning is sufficient for the requested feature. [M8–M9]
4. **New frameworks deserve an up-to-date evaluation.** Wails v3 is released, not still alpha: its changelog records v3.0.0 on 2026-10-26 and v3.1.0 on 2026-11-01. Electrobun's current docs support native Zig/Rust/Go/Odin main processes in addition to default Bun and experimental Cottontail. However, native SDK tray menu/click coverage varies. Neither framework should be dismissed using old talking points. [F5–F8]
5. **The useful innovation is removing redundant layers.** FSNE already ships Python and has an HTTP/browser interface. Native WebView2 can preserve both; a framework binding that adds an extra HTTP broker, JS runtime, Python copy or renderer engine needs a concrete benefit to justify it. This is architectural judgment, not a universal framework ranking.

## Candidate comparison

These are qualitative expectations from process/dependency structure. They are not measured size, RAM or speed rankings.

| Candidate | What FSNE would add | Desktop integration | Main reason to choose or reject |
| --- | --- | --- | --- |
| Direct Win32 + WebView2, C++ | One GUI executable and SDK loader strategy; shared Evergreen runtime when absent | Full control of HWND icon, AppUserModelID, tray, shortcuts, activation and Job Objects | Leading fit for Windows-only minimum overhead. We own COM callbacks, DPI/accessibility details, process supervision and packaging. |
| Small Rust Win32/WRY host | Rust native executable, WRY/webview integration and tray integration | Same Windows identity obligations | Strong alternative if Rust expertise improves maintenance. WRY is a webview abstraction, not a complete background-server supervisor. |
| Existing Python + `ctypes` | Potentially no new runtime/dependency for a tray/browser controller | Native tray is possible; embedded webview and robust pin/relaunch require more work | Lowest added dependency floor. A browser launcher alone falls short of the dedicated desktop window requirement. Raw WebView2 COM in Python is possible but moves complexity into manually maintained bindings. |
| `pywebview` | Python wrapper and Windows pythonnet/.NET dependencies; WebView2 for Chromium | Native window, with additional tray/identity/supervision work | Fast Python implementation route. Verify current CPython 3.14 embeddable compatibility and wheels before choosing; do not assume compatibility. Existing Python being present does not make pythonnet free. |
| Tauri v2 | Rust/Tauri shell, selected plugins, build pipeline; existing Python as child | Maintained tray, single-instance and installer facilities | Best documented framework fallback if reduced custom native work is worth its added framework. Sidecar launch does not by itself guarantee descendant cleanup or safe FSNE shutdown. |
| Wails v3 | Compiled Go/Wails shell, existing Python child | Current tray and window-lifecycle support | Credible current option, especially for a Go maintainer or cross-platform roadmap. Go runtime and framework provide no automatic reduction in the existing Python/renderer costs. |
| Neutralinojs | Native shell/framework plus its interface and extension machinery | Window/browser modes and native operations | Small general-purpose shell; an extension path introduces a WebSocket protocol beside FSNE's existing HTTP app. Need prove value of that extra contract. Chrome mode's documented flags alter browser protections/throttling and are unsuitable to copy wholesale. |
| Electrobun | Launcher, native core/wrapper and selected main-process runtime; optional updater | Native window/tray features, with runtime-specific coverage | Interesting current contender for integrated cross-platform packaging/updates. Native SDK docs presently list gaps in tray click/menu access. Default Bun adds another runtime; native variants still add core/updater machinery. |
| Edge/Chrome app window or installed PWA | Browser launch/installation integration plus a separate lifecycle owner | PWA identity/shortcuts can feel desktop-like | Strong zero-extra-renderer-package alternative, but browser identity, activation, pinning and backend lifetime must all be proved. PWA installation cannot own an arbitrary Python process tree or guarantee its shutdown. |
| Electron/CEF/Qt | Additional browser/runtime or GUI distribution alongside Python | Mature shell integration | Can satisfy the behavior; larger duplication is hard to justify for this Windows-only minimum-wrapper objective. No universal RAM claims are made. |

## Native lifecycle findings

**Process containment.** Win32 Job Objects manage groups of processes, and descendants join by default unless breakaway policy permits escape. `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` terminates members when the last job handle closes. Make the controller's job handle non-inheritable, keep it across window close, and place only the backend subtree in that job. Create the backend suspended, assign it successfully, then resume it; assigning after a running server can spawn work leaves a containment race. Handle job-assignment failure rather than quietly continuing without containment. Job containment is a final cleanup mechanism, not graceful file persistence. [M10–M12]

**Activation/control.** Named pipes can carry local launch/quit/status messages. The default pipe ACL grants read access to Everyone and anonymous users; it is not an appropriate default for lifecycle commands. Explicit user/logon ACLs and `PIPE_REJECT_REMOTE_CLIENTS` avoid treating a guessable pipe name as authorization. The controller must check instance state through a live authenticated channel, not a port or stale PID file. A separate inherited private channel can simplify controller-to-backend messaging. [M13–M14]

**Tray reliability.** A Win32 tray controller needs a message loop and must re-add its notification icon after the registered `TaskbarCreated` message when Explorer restarts. Closing the visible window must not destroy that controller. Show/Open, status, logs and Quit remain accessible while the browser content is hidden. [M15]

**Safe HTTP-server shutdown.** Python documents that `BaseServer.shutdown()` must run while `serve_forever()` is running on a different thread, otherwise it deadlocks. FSNE's current `KeyboardInterrupt` path does not implement a separate graceful desktop shutdown coordinator. A control thread/coordinator must stop admission, settle/cancel owned work, call shutdown from outside the serving thread and finally close the server. [P1]

**Console-free Python.** Python documents that `stdin`, `stdout` and `stderr` can be `None` under `pythonw`. FSNE uses `sys.executable` for calculation children and prints progress. A console-subsystem `python.exe` launched with `CREATE_NO_WINDOW` and valid redirected handles avoids changing the executable type of every pipeline subprocess. Microsoft specifies that this flag leaves the console handle unset; do not assume it creates a hidden console that later children inherit. Apply intentional no-window flags/handles through one shared process-launch helper, and verify every child path on Windows. [P2, M18]

**Exclusive Windows listener.** Microsoft's Winsock documentation says `SO_REUSEADDR` can allow a socket to bind an already used address/port, with indeterminate delivery. FSNE currently enables `allow_reuse_address`. Desktop mode must explicitly use the Windows exclusive-listener policy before bind and test it under supported Windows versions. A singleton does not itself fix an unsafe listener. [M19]

## WebView integration findings

Keep the app at its real loopback HTTP origin. FSNE constructs routes with `location.origin + basePath`; a `file://` load is not an equivalent wrapper. A fixed first-release port preserves same-origin browser storage and known URLs, although a new WebView2 profile will not automatically inherit the user's normal browser storage.

Restrict privileged host messages to a tiny set of named commands; verify the sending frame's origin, validate arguments, and prevent untrusted top-level/frame navigation from gaining host privileges. External links can open through the system shell after validation. Existing JS `confirm`, file inputs, Blob CSV downloads and Excel attachment downloads must remain functional. WebView2's `DownloadStarting` event permits a native destination/dialog integration, including deferrals; handlers must not block the UI thread. [M16–M17]

Use a persistent, writable, per-user WebView data folder under LocalAppData. Microsoft recommends setting a custom folder rather than relying on the default adjacent to the executable. Keep it distinct from Documents/FSNE business data and avoid deleting it while browser processes still use it. [M3]

The default WebView2 profile and renderer can live across hide/show for quick reopen. A hidden page must pause its polling and avoid expensive render refreshes. It may still own uploads, requests or unsaved edits: quiesce safely before suspension, and refresh authoritative server status on resume. Release/destroy is a separate lower-memory policy with state restoration and reload cost. No approach can guarantee both zero retained renderer memory and no renderer reinitialization cost. [M4–M7]

## Source register

All sources below were retrieved or directly inspected through official-source web search/fetch on 2026-11-29. API availability and framework status must be pinned and rechecked when implementation begins.

| ID | Primary source | Claim used |
| --- | --- | --- |
| M1 | [WebView2 distribution](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution) | Evergreen shared runtime, bootstrapper/offline deployment, Fixed Version size. |
| M2 | [WebView2 process model](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/process-model) | Browser, renderer, helper processes; environment/UDF sharing; controller Close. |
| M3 | [User data folders](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/user-data-folder) | Persistent custom UDF, write access, lifetime and browser-exit constraints. |
| M4 | [Performance best practices](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/performance) | Native initial UI, startup costs, memory targets, suspension and profiling. |
| M5 | [ICoreWebView2_3](https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/icorewebview2_3#trysuspend) | TrySuspend preconditions, best-effort result and Resume. |
| M6 | [ICoreWebView2_19](https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/icorewebview2_19#put_memoryusagetargetlevel) | Low/normal memory usage target. |
| M7 | [ICoreWebView2Controller](https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/icorewebview2controller#close) | Close/release controller; lifecycle. |
| M8 | [AppUserModelIDs](https://learn.microsoft.com/en-us/windows/win32/shell/appids) | Stable process/window/shortcut identity and relaunch metadata. |
| M9 | [Pin to taskbar](https://learn.microsoft.com/en-us/windows/apps/develop/windows-integration/pin-to-taskbar) | User-mediated pinning, foreground/Start-entry requirements, no installer pin prompt. |
| M10 | [Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects) | Tree containment, child inheritance and last-handle termination. |
| M11 | [AssignProcessToJobObject](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-assignprocesstojobobject) | Assignment rights, failure modes, nested jobs. |
| M12 | [JOBOBJECT_BASIC_LIMIT_INFORMATION](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information) | KILL_ON_JOB_CLOSE and breakaway flags. |
| M13 | [Named pipe security](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights) | Explicit pipe ACL and logon/user access. |
| M14 | [CreateNamedPipeW](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-createnamedpipew) | Remote-client rejection and default security descriptor. |
| M15 | [Notification area](https://learn.microsoft.com/en-us/windows/win32/shell/notification-area) | Native notification icon behavior and Explorer restart recovery. |
| M16 | [WebView2 security](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/security) | Origin checks, narrow messages, navigation restrictions, standard-user host. |
| M17 | [ICoreWebView2_4](https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/icorewebview2_4) | DownloadStarting, destination override, deferral and native UI integration. |
| M18 | [Process creation flags](https://learn.microsoft.com/en-us/windows/win32/procthread/process-creation-flags) and [creation of a console](https://learn.microsoft.com/en-us/windows/console/creation-of-a-console) | CREATE_NO_WINDOW semantics and child console behavior. |
| M19 | [SO_REUSEADDR and SO_EXCLUSIVEADDRUSE](https://learn.microsoft.com/en-us/windows/win32/winsock/using-so-reuseaddr-and-so-exclusiveaddruse) | Windows occupied-port behavior and exclusive server binding. |
| P1 | [socketserver](https://docs.python.org/3/library/socketserver.html#socketserver.BaseServer.shutdown) | Correct shutdown threading and server_close. |
| P2 | [Python sys streams](https://docs.python.org/3/library/sys.html#sys.__stdin__) | PythonW streams can be None. |
| F1 | [Tauri v2](https://v2.tauri.app/start/) | OS webview architecture and native core. |
| F2 | [Tauri system tray](https://v2.tauri.app/learn/system-tray/) | Native tray integration. |
| F3 | [Tauri single instance](https://v2.tauri.app/plugin/single-instance/) | Early single-instance registration and activation callback. |
| F4 | [Tauri Windows installer](https://v2.tauri.app/distribute/windows-installer/) | Installer and WebView2 distribution choices. |
| F5 | [Wails changelog](https://wails.io/changelog/) and [releases](https://github.com/wailsapp/wails/releases) | Released v3 status as of research date. |
| F6 | [Wails lifecycle](https://wails.io/concepts/lifecycle/) and [tray](https://wails.io/features/menus/systray/) | Close interception, stay-alive behavior and tray. |
| F7 | [Electrobun compatibility](https://docs.electrobun.dev/electrobun/guides/compatability/) and [build configuration](https://docs.electrobun.dev/electrobun/apis/cli/build-configuration/) | Default Bun, native main-process choices, Windows WebView2. |
| F8 | [Electrobun main API](https://docs.electrobun.dev/electrobun/apis/main/) and [events](https://docs.electrobun.dev/electrobun/apis/events/) | Native SDK coverage gaps and synchronous quit hooks. |
| F9 | [Electrobun architecture](https://docs.electrobun.dev/electrobun/guides/architecture/overview/) | Packaged native core/wrapper, runtime selection and updater. |
| F10 | [pywebview installation](https://pywebview.flowrl.com/guide/installation), [engines](https://pywebview.flowrl.com/guide/web_engine), [freezing](https://pywebview.flowrl.com/guide/freezing) | Windows dependencies and packaging considerations. |
| F11 | [Neutralino modes](https://neutralino.js.org/docs/configuration/modes/) and [extensions](https://neutralino.js.org/docs/how-to/extensions-overview/) | Window/browser/chrome modes and WebSocket extensions. |
| F12 | [WRY](https://github.com/tauri-apps/wry) and [webview](https://github.com/webview/webview) | Thin native-webview abstractions. |
| F13 | [Inno Setup](https://jrsoftware.org/isinfo.php) | Windows installation packaging candidate; not a resident runtime. |

## Evidence limits

No credible like-for-like benchmark of these shells hosting this FSNE payload was found or conducted. Published framework hello-world numbers would omit Python, Polars, report memory, browser helpers and existing-user data. The [Linux baseline](baseline-linux.json) measures only this app's current backend in an isolated empty workspace. Windows native app identity, pinning, console suppression, job containment, signature reputation and full-report rendering remain implementation acceptance work.

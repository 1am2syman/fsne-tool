# FSNE Windows x64 Wrapper Architecture Review (Neon)

**Reviewer:** Gemini 4 Neon (High effort)  
**Date:** 2026-11-29  
**Scope:** Independent architecture proposal and research only (no code changes, no runtime execution, no dependency installation).  
**Worktree:** `/home/acer_vps/.herdr/worktrees/fsne-tool/worktree-app-wrapper`

---

## 1. Executive Recommendation (Calibrated for Desktop/Start/Taskbar Requirement)

> **Ranking Context:** The user explicitly requires FSNE to feel like a real desktop application with **Desktop and Start Menu icons and Windows taskbar pinning**. Ranked directly against that requirement (not a hypothetical future upgrade), **browser-only (`msedge.exe --app=`) is insufficient** because pinning the browser window pins Edge rather than FSNE's backend lifecycle (and pinning a separate launcher causes duplicate icons or broken relaunch after Quit). A **branded native `FSNE.exe` Win32/WebView2 controller** is therefore the primary recommendation.

**Primary Recommendation:**  
**A small branded native Windows x64 Win32 executable (`FSNE.exe`) hosting an on-demand Evergreen WebView2 window and native system tray controller, supervising the existing bundled `runtime\windows-x64\python.exe` (`CREATE_NO_WINDOW`, redirected logs, Win32 Job Object) over private same-user local IPC—with TWO-STAGE window close (hide + JS quiesce → timed idle `ICoreWebView2Controller::Close()`), rather than indefinite warm hidden WebView2.**

Why this is the strongest architectural fit under the full requirements:
1. **Clean native desktop shell identity & pinning (`[Design Target — verify on Windows x64]`):** A dedicated `FSNE.exe` with embedded multi-size `.ico`, `VS_VERSION_INFO`, `PerMonitorV2` DPI manifest, and explicit `AppUserModelID` matching its Desktop & Start Menu `.lnk` shortcuts is designed to provide clean Task Manager/Start Menu branding, single taskbar button grouping, and reliable **pinned-taskbar relaunch after Quit** (starting `FSNE.exe` + backend + UI cleanly). *(Note: `pythonw.exe`-hosted WebView2 can also support documented AUMID + `RelaunchCommand`/`IconResource` pinning—see Section 5.7—but `FSNE.exe` avoids `pythonw.exe` branding leaks, `sys.executable` worker hazards, and raw Python COM or `.NET` CLR complexity.)*
2. **Minimal native shell without a second heavy application runtime:** Uses Windows 10/11's **Evergreen WebView2 Runtime** (`[Official Docs]`) and preserves FSNE's existing HTML/JS UI and bundled Python/Polars backend—avoiding Electron/Node, .NET CLR (`pythonnet`), Go (Wails v3), or Hutch/Electrobun.
3. **Targets low idle memory during multi-hour tray residency (`[Design Target — unmeasured on Windows]`):** Keeping a WebView2 controller alive indefinitely retains WebView2's multi-process Chromium tree (browser manager, GPU, utility, renderer) in memory. **Two-stage hide/quiesce → timed idle `ICoreWebView2Controller::Close()` (e.g., 2–5 min)** targets fast recovery from accidental clicks of `×` while allowing WebView2 processes to exit asynchronously during long background tray stays (leaving only the native tray controller and warm Python server + `_GZIP_CACHE`).
4. **C++ Win32 vs. Rust / Tauri v2 implementation trade-off:** Hand-rolled C++ Win32 + WIL + WebView2 targets the smallest shell binary (`[Unverified Est.]`), **but** carries non-trivial COM/DPI/WebView2-bootstrapper/IPC maintenance burden. If the team prefers memory safety and maintained installer/lifecycle plumbing over raw C++ COM, **Rust (`windows-rs`) or Tauri v2** (still supervising hidden `python.exe` inside a Rust Win32 Job Object) is a strong pragmatic alternative whose shell binary is small relative to FSNE's Python/Polars runtime (`[Unverified Est.]`).

---

## 2. Codebase Lifecycle, Ownership & Hazard Trace

Every architectural constraint below is traced directly to this worktree's source files.

### 2.1 Bundled Runtime & Launch Flow
- **Entrypoint (`start-fsne.bat:6-8`):** Invokes `"runtime\windows-x64\python.exe" -B "start.py" --port 8770 --open-browser %*`. Keeps a visible `cmd.exe` console open for the lifetime of the server; closing the console kills the server (`README.md:29`).
- **Bundled interpreter (`runtime/README.md:3-13`, `runtime/windows-x64/`):** Official CPython 3.14.10 Windows x64 embeddable distribution (**24 MB** `[Measured via du -sh runtime/windows-x64]`). The directory contains:
  - `python.exe` (106,208 B) and `pythonw.exe` (104,672 B)
  - `_ctypes.pyd` (143,072 B), `libffi-8.dll` (39,696 B), `_socket.pyd` (87,776 B)
  - `python.cat` (602,294 B — catalog file present in the archive; Windows Authenticode signature verification and SmartScreen/AppLocker/WDAC behavior were **not** tested on Windows here)
  - `python314._pth`: isolates `sys.path` to `python314.zip`, `.`, `..\..`, `..\..\.fsne-packages` with `#import site` disabled (verified by `tests/test_runtime.py:73-93`).
- **Dependency bootstrap (`start.py:29-109`):** `ensure_packages()` hashes `py_ver + "\0" + uv.lock` against `.fsne-packages/.deps-stamp`. On mismatch (first run or after `update.bat` changes `uv.lock`), it runs `uv export` (`start.py:60-68`) and `uv pip install --python <sys.executable> --target <staging> --require-hashes --only-binary :all:` (`start.py:72-88`), then atomically swaps `.fsne-packages`.
  - **Hazard — `pythonw.exe` & hidden stream semantics (`start.py:52,76`):** Under `pythonw.exe`, `sys.stdout` and `sys.stderr` can be `None`; `print()` may silently discard output (rather than necessarily raising), while code touching `.fileno()` or unredirected subprocess handle inheritance can trigger `WinError 6`, `uv` spawned without `CREATE_NO_WINDOW` can flash console windows, and passing `--python pythonw.exe` risks broken stdout interpreter probing by `uv`. Running the backend as `python.exe` with `CREATE_NO_WINDOW` and explicit redirected `stdin=DEVNULL` + UTF-8 log `stdout`/`stderr` avoids these hazards cleanly.

### 2.2 Critical Startup-Order & Socket-Binding Bugs Found in Current Server
1. **Store mutation happens BEFORE singleton check or socket bind (`server/__main__.py:16-17`):**
   - Line 16 executes `store = Store()` *before* line 17 executes `httpd = make_server(store, args.host, args.port)`.
   - `Store.__init__` (`server/runs.py:166-176`) immediately calls `_seed_history()`, calls **`_recover_interrupted()`** (`server/runs.py:173,178-185`), and starts the background worker thread.
   - `_recover_interrupted()` scans every `RUN-*/meta.json` and **overwrites every `queued` or `running` run to `status="bad", error="Interrupted: the server restarted during this run"`**.
   - **Consequence:** A duplicate launch while FSNE is running a pipeline calculation corrupts the live run's `meta.json` *before* discovering that another server is already running.
2. **Windows `SO_REUSEADDR` port-hijacking / dual-bind hazard (`server/app.py:466`):**
   - `ThreadingHTTPServer.allow_reuse_address = True` enables `SO_REUSEADDR`.
   - Per Microsoft Winsock documentation, unlike POSIX, Windows `SO_REUSEADDR` permits a second process to forcibly bind the **same `(127.0.0.1, 8770)` address/port** while the first server is still listening, causing silent split-brain routing instead of failing with `WSAEADDRINUSE` (`10048`).
   - **Fix required regardless of wrapper:** On Windows (`os.name == "nt"`), set `allow_reuse_address = False` and set `socket.SO_EXCLUSIVEADDRUSE` before `bind()`.
3. **Daemon HTTP threads (`server/app.py:467`):**
   - `ThreadingHTTPServer.daemon_threads = True` means abrupt main-thread exit kills active HTTP handlers mid-write (including multi-file `settle()`, `reopen()`, `action-plan/accept`, and 1 GiB `save_file()` uploads).

### 2.3 Complete Process-Spawning Inventory
Every subprocess spawned by the application (traced via codebase scan):

| Call Site | Command | Trigger / Thread | Current Hazard Under Hidden Wrapper |
| --- | --- | --- | --- |
| `start.py:60-88` | `uv export`, `uv pip install` | Startup on lockfile mismatch (main thread) | Uses `sys.executable` (unsafe if `pythonw.exe`); no `CREATE_NO_WINDOW`; no `stdin=DEVNULL`; console `print()` |
| `server/runs.py:609` | `[sys.executable, -m src ... / ui/build.py ...]` | Pipeline Steps 1, 2, 4, 5 (`fsne-runs` worker thread, timeout 3600s) | No `-B` (creates `__pycache__`); no `CREATE_NO_WINDOW` (flashes 5 consoles from `pythonw.exe`); no `stdin=DEVNULL`; `cancel()` (`runs.py:452`) calls `terminate()` on direct child only |
| `server/action_plans.py:219` | `[sys.executable, -m src ... / ui/build.py --frozen]` | `POST /api/runs/<id>/action-plan/accept` (**HTTP request thread** holding `store.lock`, timeout 3600s) | **Not tracked in `store.process` or `store.is_busy()`** (`runs.py:186-190`); no `-B`; no `CREATE_NO_WINDOW`; no `stdin=DEVNULL` |
| `server/action_plans.py:126-136` | `git -C ... rev-parse / add / commit` | `settle()` and `reopen()` when `history_dir` is inside Git (**HTTP request thread** holding `store.lock`, timeout 30s) | **Not tracked in `store.is_busy()`**; no `CREATE_NO_WINDOW` (flashes up to 4 consoles from `pythonw.exe`) |

### 2.4 HTTP Rendering, Frontend APIs & Native OS Integration
- **Heavy server-rendered HTML with inlined JSON (`ui/render.py:14-48`, `server/app.py:65-72,103-107`):** Dashboard HTML embeds tens of MB of JSON (`BATCH`, `SERIES`, `STATUS`, `MEASURES`, `TRANSFER`, `SALESPUSH`, `ACTIONPLANS`, `NOTACTIONABLES`). `server/app.py:62-72` caches up to 3 gzipped responses (~6× compression) in `_GZIP_CACHE`. Keeping the server warm makes reopen renders fast.
- **Browser API dependencies in `ui/`:**
  - Relative `fetch()` API calls (`ui/onboarding.js:31-32`, `ui/storage.js:6-9`, `ui/template.html:3909`) — preserves compatibility with mounted reverse proxies like `/fsne-app/` (`server/app.py:3-4`).
  - Client-side `Blob` CSV exports via `URL.createObjectURL(new Blob(...))` + synthetic `<a download>` clicks in **6 places**: `ui/template.html:2320,2379,4144,4261,4269` and `ui/evolution/page.js:391-392`.
  - Server-streamed Excel downloads (`Content-Disposition: attachment`) at `server/app.py:135,398-405` (`action_plan_to_tm_YYYY_MM_DD.xlsx`) and data-URI sample downloads (`ui/onboarding.js:122`).
  - `<input type="file">` + HTML5 drag-and-drop uploads up to **1 GiB** (`server/runs.py:137`, `ui/onboarding.js:123,189,214-218,482`).
  - Native browser modals: `window.confirm()` (`ui/onboarding.js:617,621,673,683,692`) and `<dialog>.showModal()` (`ui/storage.js:476`, `ui/onboarding.js:461,533`).
  - `navigator.clipboard.writeText()` (`ui/storage.js:520,547` — requires a secure context; `http://127.0.0.1` qualifies in Chromium/WebView2).
  - `localStorage` (`rail`, `theme` at `ui/template.html:2030-2034`) and `sessionStorage` (`ui/onboarding.js:474,643`) — tied to origin (`http://127.0.0.1:<port>`). Changing ports on every launch would wipe user preferences!
  - Live polling every **2.5 seconds** (`ui/onboarding.js:668`) + 1s elapsed timer (`ui/onboarding.js:638`) while a page is open — destroying the window on close stops all polling CPU/socket traffic.
  - Keyboard shortcuts explicitly avoid Chrome/Edge shortcuts (`README.md:114`).
  - Native Windows Explorer folder picker already implemented via pure-stdlib `ctypes` COM `IFileOpenDialog` (`server/storage.py:371-501`, `POST /api/storage/pick`), running in an STA thread (`storage.py:384`) with `hwndOwner = None` (`storage.py:476`).
  - External Google Fonts stylesheet (`ui/template.html:8-10`); gracefully degrades offline.
  - Error message at `server/app.py:279` tells users to *"Check the FSNE command window"* — must be updated to reference the persistent server log file once headless.

### 2.5 Mutable Data, Caches & `update.bat` Lock Surface
- **External user data (outside repo by default):** `<FOLDERID_Documents>\FSNE\{runs,history,settings.json}` (`server/runs.py:49-89`, `server/storage.py:37-41`), overridable live via Storage UI or locked via `FSNE_RUNS_DIR` / `FSNE_HISTORY_DIR` / `FSNE_SETTINGS_PATH`.
- **In-repo mutable/ignored paths (`.gitignore`):** `.fsne-packages/` (`start.py:16`), `.cache/evolution/` (`src/evolution.py:87`, overridable via `FSNE_CACHE_DIR`), and `__pycache__/` (created whenever child Python lacks `-B`).
- **Multi-file write transactions vulnerable to mid-flight kill:**
  - `settle()` (`server/action_plans.py:239-290`): replaces `.xlsx` + `.parquet`, unlinks superseded files, updates `meta.json` across runs, runs `git commit`.
  - `reopen()` (`server/action_plans.py:291-317`): unlinks `.xlsx` + `.parquet`, updates `meta.json` + marks dependent runs `out_of_date`, runs `git commit`.
  - `rebuild()` (`server/action_plans.py:201-231`): runs 3 subprocesses then sequentially replaces 4 files (`movement_series.parquet`, `movement_parents.parquet`, `data.json`, `snapshot.xlsx`, `snapshot.parquet`).
  - `_parquet_record()` (`src/saved_reports.py:12-32`): first-use Excel→Parquet repair in `history_dir` under `_REPAIR_LOCK`.
- **Update lock behavior (`update.bat:12-14,40-84,94-97`):**
  - Checks `Get-Process python, pythonw` whose `.Path` starts with `<FSNE_DIR>\runtime\` (`update.bat:13`).
  - **Gap 1:** Because closing the app window will now leave FSNE running hidden in the tray, `:running_error` (`update.bat:95` — *"Close the FSNE launcher window"*) becomes misleading unless updated to instruct quitting via the tray (or offering automatic idle-quit via local IPC).
  - **Gap 2:** Any new compiled wrapper `.exe` stored inside the repo would NOT be caught by `update.bat:13` unless `update.bat` is extended, and Windows file locking on a running `.exe` would cause `git reset --hard` (`update.bat:53`) to fail.

---

## 3. Independent Assessment of Current Wrapper Alternatives

**Honest Total-Cost Accounting:** Every architecture below still carries FSNE's **mandatory backend footprint**:
- Bundled CPython 3.14.10 x64 runtime: **24 MB** on disk `[Measured in worktree]`.
- `.fsne-packages/` (`polars`, `fastexcel`, `openpyxl`, `xlsxwriter`): `[Unverified Est. — typically ~100–160 MB on disk; not installed per task rules]`.
- Backend baseline *(parent Linux measurement, NOT a Windows x64 / WebView2 / full-report benchmark)*: on isolated Linux with Python 3.11.16, warm filesystem, and empty storage, median process-to-`/api/runs` was **788.43 ms**, median RSS **65,112 KiB (~63.6 MiB)**, and empty HTML **~564 KB** *(excludes dependency installation, first-use history seeding, real multi-MB dashboard payloads, and Windows NTFS/Defender scan overhead)* `[Measured on Linux by parent; Windows unmeasured]`.
- Active UI rendering: Chromium (Edge/Chrome or Evergreen WebView2) multi-process tree (Browser, GPU, Network/Utility, Renderer holding tens of MB of parsed dashboard JSON/DOM).

*Evidence labels used below:* `[Measured]` = measured directly in this worktree; `[Official Docs]` = verified from primary docs/PyPI on 2026-11-29; `[Design Target]` = architectural intent requiring Windows x64 validation; `[Unverified Est.]` = order-of-magnitude estimate not benchmarked on target Windows hardware. **No shell binary sizes, startup latencies, or RAM figures below were measured on Windows x64.**

| Architecture | Added Disk Overhead (Beyond Existing 24 MB Python + Deps) | Desktop / Start / Taskbar Pinning Fidelity `[Design Target — verify on Win x64]` | Hidden / Idle RAM (Window Closed) `[Design Target / Unverified Est.]` | Web Fidelity (Blob CSV, 1 GiB Upload, Excel DL) | Packaging, `update.bat` & Maintenance Burden | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| **1. Small Native C++ (or Rust `windows-rs`) Win32 `FSNE.exe` + On-Demand Evergreen WebView2 (Two-Stage Hide → Idle Destroy)** *(Recommended)* | Small native binary (`[Unverified Est.]` ~0.2–0.5 MB C++ + WIL + `WebView2LoaderStatic.lib`, or ~1–3 MB Rust `windows-rs`) | Strong native shell fit: embedded `.ico`, version info, Per-Monitor V2 DPI, explicit AUMID matching Desktop/Start `.lnk`, pinned relaunch after Quit | Targets releasing WebView2 processes asynchronously after 2–5 min idle `Close()` (leaving tray controller + warm Python backend); fast reopen during grace window `[Design Target]` | High; WebView2 downloads work by default (`DownloadStarting` optional customization); verify FSNE's 6 `Blob` CSV exports + `hwndOwner` parenting on Windows | **Medium-High:** adds C++/Rust Windows toolchain, per-user installer (e.g., Inno Setup), Authenticode code signing / SmartScreen planning, and updater unification | **Primary Recommendation** under explicit Desktop/Start/Taskbar requirement |
| **2. Tauri v2 (`wry` + `tray-icon` + `single-instance` + supervised hidden `python.exe`)** | Typical stripped Rust exe ~3–10 MB `[Official Docs]` + Evergreen WebView2 | Strong native shell fit: NSIS/WiX per-user installer handles Start Menu/Desktop shortcuts, `.ico`, AUMID, and Win 10 WebView2 bootstrapper | Retains WebView2 processes while hidden; destroying window on idle allows WebView2 teardown leaving Rust host + Python backend `[Design Target]` | Same WebView2 baseline as #1 (verify `Blob` downloads + `IFileOpenDialog` parenting on Windows) | **Medium:** Rust + Tauri CLI + Authenticode signing, but offloads raw Win32 COM/DPI/WebView2 bootstrapper maintenance | **Strong Pragmatic Alternative** if avoiding raw Win32/COM C++ |
| **3. `pythonw.exe` Hosting WebView2 Directly (`ctypes` COM or `pywebview` 6.2.1 + `pythonnet` 3.2.1)** | `ctypes`: `WebView2Loader.dll` only; `pywebview`: adds `pythonnet`, `clr_loader`, `cffi`, `bottle`, `proxy_tools` (`cp314` wheel confirmed `[Official Docs]`) + tray dep | **Documented-possible, ergonomics-weak:** Windows documents host-process AUMID + window/`.lnk` `RelaunchCommand`/`RelaunchIconResource` support `[Official Docs]`, but still exposes `pythonw.exe` in Task Manager/Properties and fragile script-arg relaunch | `pywebview` keeps .NET CLR + WinForms loaded; `ctypes` avoids CLR but requires fragile manual COM callback/refcount lifecycle | WebView2 baseline; `pywebview` wraps via .NET which complicates debugging | **High:** `pywebview` adds .NET CLR + 6+ deps with no built-in tray; raw `ctypes` COM WebView2 is brittle to maintain | **Not Suitable** (`pywebview` heavy; `ctypes` COM novel but fragile) |
| **4. `pythonw.exe` `ctypes` Tray + Edge/Chrome `--app=` Window** *(Browser-only)* | Minimal (no wrapper exe; optional `.ico`) | **Insufficient for pinning:** pinning the visible Edge `--app=` window pins `msedge.exe` (hits `ERR_CONNECTION_REFUSED` after Quit); pinning a `pythonw.exe` shortcut risks duplicate taskbar icons when Edge opens | Closing dedicated `--user-data-dir` Edge window targets exiting UI processes (subject to Edge background/Startup Boost behavior), leaving Python backend | Standard Chromium behavior (subject to enterprise Edge policies / custom profile restrictions) | **Lowest** toolchain burden, though bundled Python still faces enterprise policy/AV rules (signatures not verified on Windows here) | **Insufficient** under native Desktop/Start/Taskbar pinning requirement |
| **5. Wails v3 (Released `v3.0.0` 2026-10-26, `v3.1.0` 2026-11-01 `[Official Docs]`)** | Typical Go binary ~10–15 MB `[Official Docs]` (embeds `WebView2Loader.dll`) | Strong native shell fit (branded `.exe`, first-class `SystemTray` API in v3 `[Official Docs]`) | Same WebView2 hide-vs-destroy trade-off + Go runtime | Same WebView2 baseline as #1 | **Medium-High:** Go toolchain + signing + installer; embeds full Go runtime solely to supervise Python | **Unnecessary** — Go runtime adds weight with no backend benefit |
| **6. Neutralinojs (C++ core + WebView2 + WebSocket)** | Typical base bundle ~2–10 MB `[Official Docs]` | Branded `.exe` + `Neutralino.os.setTray()`, weaker Win32 shell/installer integration | Same WebView2 hide-vs-destroy trade-off | Medium — designed around its own static server + WebSocket IPC rather than proxying 1 GiB uploads to Python | **Medium-High:** mismatches FSNE's stateful HTTP server; weak Win32 Job Object supervision | **Architectural mismatch** |
| **7. Electrobun v2 (`v2.0.7` `[Official Docs]`)** | Typical Bun bundle ~12–14 MB `[Official Docs]`; native main processes (`zig`/`rust`/`go`/`odin`) smaller `[Unverified Est.]` | Branded `.exe`, **but** official docs note native SDKs have narrower high-level API/tray ergonomics than the TypeScript SDK `[Official Docs]` | Depends on chosen main-process runtime + WebView2 lifecycle | Same WebView2 baseline as #1 | **High:** Hutch build system + VS Build Tools/Win SDK for native Rust/Odin; custom updater conflicts with FSNE's install/Python model | **Unnecessary complexity** for a Windows-only thin shim |
| **8. Electron** | Typical ~100–150+ MB bundled Chromium + Node.js `[Official Docs]` | Strong native shell fit | Highest (Node + Electron + Chromium + Python) | Chromium | Very high binary bloat + update friction | **Disqualified** |

### Specific Notes on Key Findings from Primary Docs (Retrieved 2026-11-29)
- **Wails v3 Status:** Official changelog (`https://v3.wails.io/changelog/`, retrieved 2026-11-29) confirms **Wails v3 is released** (`v3.0.0` on 2026-10-26, `v3.1.0` on 2026-11-01, `v3.2.0-nightly.20261123`) with first-class `SystemTray` support (`https://v3.wails.io/features/menus/systray/`). It is rejected here solely because embedding a Go runtime adds toolchain and binary weight without replacing Python/Polars.
- **Electrobun v2 Status:** Official docs (`https://docs.electrobun.dev/electrobun/guides/native-main-process/`, retrieved 2026-11-29, `v2.0.7`) confirm Electrobun supports **six main-process runtimes**—Bun (default), experimental Cottontail, Zig, Rust, Go, and Odin—via `Hutch`. However, official *Native limitations* state that native SDKs mirror the lower-level core contract with narrower high-level API coverage than the TypeScript SDK (runtime-specific tray/lifecycle gaps) and Windows Rust/Odin builds require Visual Studio Build Tools + Windows SDK.
- **`pythonnet` & Python 3.14:** Live PyPI metadata confirms **`pythonnet 3.2.1`** (`requires_python: <3.16,>=3.11`) ships `pythonnet-3.2.1-cp311.cp312.cp313.cp314.cp315-none-any.whl`, and **`pywebview 6.2.1`** pulls `pythonnet` + `clr_loader` + `cffi` + `bottle` + `proxy_tools` + `typing_extensions` on `win32`. Installable on CPython 3.14.10, but boots .NET CLR + WinForms inside Python with no built-in tray.
- **WebView2 Memory & Process Model:** Official Microsoft Learn docs confirm WebView2 runs a multi-process Chromium architecture (browser manager, GPU, utility, renderer) and shuts down its browser process asynchronously **only when all `ICoreWebView2Controller` instances sharing that User Data Folder have been closed (`Close()`) and references released**. `ICoreWebView2_3::TrySuspendAsync` and `ICoreWebView2_19::MemoryUsageTargetLevel = Low` trim hidden renderer usage, but do not terminate the WebView2 browser/GPU/utility processes; exact memory reclamation is asynchronous and unmeasured on Windows here.
- **WebView2 Downloads:** WebView2 downloads **work by default** (including WebView2's built-in download UI for standard HTTP downloads). `ICoreWebView2_4::add_DownloadStarting` is an **optional** customization hook (e.g., for custom default paths or silent/custom UI). FSNE's 6 client-side `URL.createObjectURL(new Blob(...))` CSV exports, `data:` sample links, and `Content-Disposition: attachment` `.xlsx` downloads should be verified on Windows during a spike rather than assumed broken or assumed identical to standalone Edge.

---

## 4. Thinking Outside the Box: Novel vs. Suitable Solutions

To distinguish cleverness from fitness for FSNE under the explicit desktop-app requirement:

| Idea | Why It Is Novel / Outside-the-Box | Suitable for FSNE? |
| --- | --- | --- |
| **1. Two-Stage Hide/Quiesce → Timed Idle `Close()` WebView2 inside a Small Native `FSNE.exe`** *(Recommended)* | Bridges the Hide-vs-Destroy trade-off: closing `×` hides + pauses JS polling (fast reopen with preserved UI filter state on accidental close `[Design Target]`), then after 2–5 minutes idle calls `ICoreWebView2Controller::Close()` so WebView2 processes exit asynchronously while keeping the Python server + `_GZIP_CACHE` warm. | **YES — Most Suitable.** Directly meets Desktop/Start/Taskbar branding and pinning targets while avoiding indefinite background Chromium residency. |
| **2. Pure-Python `ctypes` Direct COM WebView2 Hosting inside `pythonw.exe`** | Calls `WebView2Loader.dll` directly from Python via COM vtables (like `server/storage.py` does for `IFileOpenDialog`), avoiding `pythonnet`/.NET CLR *and* a C/Rust compiler; can theoretically pair with host-process AUMID + `RelaunchCommand`/`RelaunchIconResource`. | **NO — Novel, Not Suitable.** Fragile async COM vtable callbacks + manual refcounting in Python, still exposes `pythonw.exe` in Task Manager/Explorer, complicates `sys.executable` for child workers, and still requires shipping `WebView2Loader.dll`. |
| **3. `pythonw.exe` `ctypes` Tray + Edge/Chrome `--app=` Mode** *(Browser-only)* | Eliminates a compiled wrapper binary by reusing bundled `pythonw.exe` + OS Edge `--app=`. | **NO under explicit pinning requirement** (separate-process `msedge.exe` breaks pinned relaunch after Quit or causes duplicate taskbar icons; see Section 5.7). |
| **4. Installed Edge PWA + Windows Scheduled Task / Background Service** | Treats FSNE as an OS-installed PWA backed by a Windows service/login task; zero tray code. | **NO — Novel, Not Suitable.** Obscures server lifecycle, breaks explicit user "Quit stops server" mental model, requires service/task management during updates, and risks elevation/ACL friction. |
| **5. `mshta.exe` (HTML Application) Shell** | Zero-byte Windows built-in HTML host. | **NO — Disqualified.** Legacy MSHTML/Trident engine cannot run FSNE's modern JS/CSS/D3 UI and is heavily restricted by Defender/ASR policies. |

---

## 5. Detailed Operational Semantics & Lifecycle Design

The following design specifies the recommended **native `FSNE.exe` Win32/WebView2 controller supervising hidden `runtime\windows-x64\python.exe`**.

### 5.1 Strict Startup Sequence & Single-Instance Guarantee
Never construct `Store()` before proving exclusive instance/storage ownership and binding the HTTP port.

1. **App Identity & Controller Singleton (`FSNE.exe` entry):**
   - Call `SetCurrentProcessExplicitAppUserModelID(L"FSNE.DesktopApp")` at the very start of `wWinMain` before creating any window, tray icon, or toast `[Official Docs]`.
   - Acquire the per-installation controller singleton mutex via `CreateMutexW`: `Local\FSNE-Controller-v1-<install_hash>` (scoped to current Windows logon session).
   - **If `GetLastError() == ERROR_ALREADY_EXISTS` (Duplicate Launch / Pinned Taskbar Reopen While Hidden):**
     - Do **NOT** spawn `python.exe`, do **NOT** run `ensure_packages()`, do **NOT** instantiate `Store()`, do **NOT** touch port `8770`.
     - Connect to the running controller's **same-user-SID secured activation named pipe** (`\\.\pipe\FSNE-activate-<install_hash>`) to send `OPEN_UI` (passing `AllowSetForegroundWindow(controller_pid)` so the running controller can bring its window to the foreground), retrying briefly if the first instance is mid-startup.
     - Exit `0`.
2. **Create Hidden Controller Window + Tray Icon (`Shell_NotifyIconW`) + Immediate Startup Feedback:**
   - Register the tray icon (`NIM_ADD` with stable `guidItem`; call `NIM_DELETE` first to clear any stale icon after a prior hard crash) and handle `RegisterWindowMessageW("TaskbarCreated")` so Explorer restarts restore the tray icon.
   - Open the `FSNE.exe` window immediately with a lightweight startup/status view (*"Starting FSNE..."* / *"Updating packages..."*) so first-run `uv` syncs or cold Polars imports never look like a silent hang.
3. **Create Private Control Named Pipe & Backend Job Object (`FSNE.exe`):**
   - Create a per-launch random named pipe `\\.\pipe\FSNE-ctrl-<random_guid>` with **`FILE_FLAG_FIRST_PIPE_INSTANCE`** (prevents pipe squatting) and a **current-user-SID-only DACL**.
   - Create an anonymous Win32 Job Object (`CreateJobObjectW`) with **`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`** via `SetInformationJobObject(JobObjectExtendedLimitInformation)` (non-inheritable handle held open by `FSNE.exe` across window closes). Do **not** place WebView2 or user browsers in this Job Object.
   - Spawn `runtime\windows-x64\python.exe -B start.py --control-pipe <pipe_name> --port 8770` with **`CREATE_SUSPENDED | CREATE_NO_WINDOW`**, `stdin=DEVNULL`, and `stdout`/`stderr` redirected to a rotating UTF-8 log file in `%LOCALAPPDATA%\FSNE\server.log` (never multiplexed with control IPC!).
   - Assign the child process handle to the Backend Job Object (`AssignProcessToJobObject`), then call `ResumeThread`.
   - Verify the connecting client PID on the control pipe using `GetNamedPipeClientProcessId` matches the exact spawned `PROCESS_INFORMATION.dwProcessId`.
   - Integrate the child `hProcess` handle into `FSNE.exe`'s `MsgWaitForMultipleObjects` event loop for zero-polling crash detection.
4. **Backend Storage Claim, Dependency Sync, Socket Bind, Then `Store()` (`python.exe`):**
   - **Per-`runs_dir` ownership lock (before `Store()`):** Read-only resolve `runs_dir` (`server/runs.py:72-79`) and acquire `Local\FSNE-RunsLock-<sha256(canonical_runs_dir)>` so two different installs/ports can never corrupt the same `runs_dir`. If already held, report a clear diagnostic over the control pipe and exit cleanly.
   - **Dependency sync (`start.py:29-109`):** If `.deps-stamp` mismatches `uv.lock`, emit `{"phase": "syncing_deps"}` on the control pipe; run `uv export` + `uv pip install --python <python.exe>` with `CREATE_NO_WINDOW`, `stdin=DEVNULL`, and log redirection. On failure, emit `{"phase": "error", ...}` so `FSNE.exe` surfaces the error visually with *"Open server.log"*.
   - **Bind socket BEFORE `Store()` (with `SO_EXCLUSIVEADDRUSE`):** On Windows (`os.name == "nt"`), set `allow_reuse_address = False`, track request threads explicitly rather than abandoning them as daemon threads, and set `socket.SO_EXCLUSIVEADDRUSE` before `bind()` on `127.0.0.1:8770`. If `WSAEADDRINUSE` (`10048`) or `WSAEACCES` (`10013`) occurs (foreign port owner), **NEVER kill the port owner**—emit a clear port-conflict diagnostic over the control pipe and exit cleanly.
   - **Initialize `Store()` & signal readiness:** Only after both `RunsLock` and exclusive socket bind succeed, instantiate `Store()` (`_seed_history()` + `_recover_interrupted()`), start the HTTP serving loop, and emit `{"phase": "ready", "url": "http://127.0.0.1:8770/"}` over the control pipe. `FSNE.exe` then navigates its WebView2 window to the ready URL.

### 5.2 Window Lifecycle: Open, Two-Stage Close, Reopen & Crash Recovery
- **Closing the app window (`×`):**
  - Intercept `WM_CLOSE`:
    1. If a browser-initiated file upload (`PUT /api/runs/<id>/files/<slot>` or `PUT action-plan/check`) is actively streaming, warn before closing (*"File upload in progress — closing will cancel this upload"*).
    2. Otherwise hide the window (`ShowWindow(SW_HIDE)`) and let standard Page Visibility (`document.visibilityState === 'hidden'`) quiesce `ui/onboarding.js:668`'s 2.5s polling and `ui/onboarding.js:638`'s 1s timer—**avoiding `TrySuspendAsync` mid-upload socket stalls**.
    3. Start an idle-destroy timer (e.g., **2–5 minutes**). If the user reopens FSNE within the grace period, `ShowWindow(SW_SHOW)` + `SetForegroundWindow` restores the live DOM and filter state immediately (`[Design Target]`).
    4. When the idle timer expires (and no upload/unsaved dialog is active), call **`ICoreWebView2Controller::Close()`** and destroy the WebView2 host window, allowing WebView2's browser/GPU/utility/renderer processes to exit asynchronously once all controller references are released (`[Official Docs]`). The `FSNE.exe` tray controller and `python.exe` server remain alive and warm (`_GZIP_CACHE` intact).
- **Reopening:**
  - Triggered by tray left/double-click, tray menu **Open FSNE**, or clicking the Desktop/Start/pinned taskbar icon. If the hidden window still exists (within grace period), show and focus it; if it was idle-destroyed, create a fresh HWND + WebView2 controller pointed at `http://127.0.0.1:8770/` (keeping a tray menu **"Open in Default Browser"** escape hatch for users who want multi-tab comparison or browser extensions).
- **Crash isolation:**
  - *WebView2 renderer crash:* Handled via `ICoreWebView2::add_ProcessFailed` (offer reload/recreate; Python backend is untouched).
  - *Python backend crash:* Detected immediately via `MsgWaitForMultipleObjects` on `hProcess` (kernel also cleans up all child workers via `KILL_ON_JOB_CLOSE`); tray icon updates to *"FSNE — Server stopped"* with **Restart Server** and **Open Server Log** actions.
  - *`FSNE.exe` controller crash:* Kernel closes the non-inheritable Job Object handle → `KILL_ON_JOB_CLOSE` automatically tears down `python.exe` and all owned pipeline/git/uv descendants with **zero PID reuse hazard**. Next launch cleanly acquires the mutex and runs `_recover_interrupted()`.

### 5.3 Subprocess Hardening (Hidden `python.exe` → Child `python.exe` / `git` / `uv`)
Every `subprocess.Popen` / `subprocess.run` in `start.py:60,72`, `server/runs.py:609`, and `server/action_plans.py:126-136,219` must use a shared helper (`server/proc.py`):
- **Interpreter & flags:** Because the backend runs under `python.exe` (not `pythonw.exe`), `sys.executable` already resolves to `runtime\windows-x64\python.exe`; always pass **`-B`** to child Python invocations (`server/runs.py:609`, `server/action_plans.py:219`) so runs do not litter `__pycache__`.
- **Hidden console & valid handles on Windows:** Always pass `creationflags=subprocess.CREATE_NO_WINDOW`, `stdin=subprocess.DEVNULL`, and explicit `stdout`/`stderr` handles (log file or pipe) across `uv`, pipeline `python.exe`, and `git` calls (`server/action_plans.py:126-136`) to prevent console flashes and invalid-handle errors.
- **Inherited Job containment:** Because `python.exe` itself runs inside `FSNE.exe`'s Backend Job Object (without breakaway), every child and grandchild (`src`, `ui/build.py`, `uv`, `git`) automatically inherits membership in the same Job Object (`[Official Docs]`).

### 5.4 Safe Quit, Active Writes/Settlements & Busy-Job Semantics
Current `store.is_busy()` (`server/runs.py:186-190`) is **insufficient** because it ignores synchronous HTTP write/rebuild/settlement transactions (`action-plan/accept`, `settle`, `reopen`, `save_file`, `save_plan_note`, `reconfigure`), and `Store.close()` (`server/runs.py:212-216`) drains queued jobs indefinitely (up to hour-long steps).

**Required backend instrumentation (small, surgical):**
- Add an `active_mutations` counter / `draining` state covering all mutating endpoints (`POST`/`PUT` writes, especially `save_file`, `action-plan/check`, `action-plan/accept`, `settle`, `reopen`, `save_plan_note`, `reconfigure`), and report structured busy state (`running_job` vs `short_mutation`) over the control pipe on `STATUS` / `PREPARE_QUIT`.

**Quit State Machine (Triggered ONLY by Tray → Quit, secured activation/control IPC, or `WM_QUERYENDSESSION`/`WM_ENDSESSION`):**
1. **Query busy state via control pipe (`PREPARE_QUIT`):**
   - **Long calculation/rebuild active** (pipeline step in `runs.py:_execute` OR `action-plan/accept` `rebuild()`):
     - Show Win32 confirmation dialog (`TaskDialogIndirect` / `MessageBoxW`):  
       *"FSNE is currently calculating RUN-000X (Step N of 5). Quitting now will cancel this run (your uploaded files and earlier runs remain safe). Quit anyway?"*  
       Default button = **Keep Running**; explicit secondary action = **Cancel Run & Quit**.
     - Never silently turn ordinary Quit into an hour-long wait for queued jobs.
   - **Short critical write in flight** (`settle`, `reopen`, `save_plan_note`, `save_file`, `reconfigure`):
     - Enter `draining = True` (reject new `POST`/`PUT` with `503`), show *"Finishing save/settlement..."* in UI/tray, and wait for `active_mutations == 0` within a bounded budget (e.g., 15–20s). Only if a write stalls beyond the budget, offer explicit **Force Quit** with an honest warning that forced interruption during multi-file publication may require recovery (FSNE has no cross-file atomic transactions across `action_plans.py:267-289`).
2. **Orderly Shutdown Sequence:**
   - Send `QUIT` (with `cancel_jobs=true` if confirmed) over the private control pipe.
   - Backend stops accepting new writes (`draining = True`), cancels queued/running job (`store.cancel(...)`), terminates active worker children, records `status="cancelled"` in `meta.json`, drains short `store.lock` sections, calls `httpd.shutdown()` + `httpd.server_close()` to release port `8770`, emits `STOPPED`, and exits `0`.
   - `FSNE.exe` waits up to a bounded timeout (e.g., 5–10s) for `hProcess` exit; if hung after explicit Force Quit, calls `TerminateJobObject` / closes the Job Object handle (kernel cleans up the entire backend tree).
   - Close WebView2 (`ICoreWebView2Controller::Close()`), remove tray icon (`Shell_NotifyIconW(NIM_DELETE)`), close mutex/pipe handles, exit `0`.
3. **Windows Shutdown / Logoff (`WM_QUERYENDSESSION` / `WM_ENDSESSION`):**
   - If a short `settle()`/`reopen()` write is in flight, briefly register `ShutdownBlockReasonCreate("Finishing FSNE save...")` until `active_mutations == 0` (bounded ~5s), then release. On `WM_ENDSESSION`, execute fast non-modal teardown (cancel/terminate Backend Job Object, remove tray icon, exit) without hanging OS shutdown.

### 5.5 Security: Private Local IPC (No HTTP Shutdown & No `PostMessageW` Trust)
- **No `/api/shutdown` HTTP endpoint:** FSNE has no authentication (`README.md:88`), supports Tailscale proxying (`server/app.py:3-4`), and only checks `Origin` when present (`server/app.py:209-212`). Any HTTP shutdown route would be trivially exploitable.
- **Do NOT treat Win32 `PostMessageW` as an authorization mechanism:** Any process running in the same Windows logon session at equal integrity level can send window messages (`PostMessageW`) to another window. Therefore:
  - **Privileged lifecycle & control traffic (`PREPARE_QUIT`, `QUIT`, `STATUS`, `READY`, `STOPPED`)** MUST travel exclusively over a **per-launch random named pipe** (`\\.\pipe\FSNE-ctrl-<guid>`) created with **`FILE_FLAG_FIRST_PIPE_INSTANCE`**, a **current-user-SID-only DACL**, and **`GetNamedPipeClientProcessId` verification** against the exact spawned child `python.exe` PID (or inherited non-inheritable anonymous pipes between `FSNE.exe` and `python.exe`).
  - **Single-instance activation (`OPEN_UI`)** from a relaunched `FSNE.exe` should likewise use a **current-user-SID DACL named pipe** (`\\.\pipe\FSNE-activate-<install_hash>`) rather than trusting arbitrary `PostMessageW` broadcasts (and never expose `QUIT` via unauthenticated `PostMessageW`).

### 5.6 Update (`update.bat`) Coordination
- Because closing the window leaves `FSNE.exe` + `python.exe` running hidden in the tray:
  1. Keep `update.bat:13` checking `python, pythonw` under `\runtime\` **and** extend it to detect `FSNE.exe` (by executable path under the install root, never by arbitrary port owner) if `update.bat` remains supported alongside `FSNE.exe`.
  2. Update `:running_error` (`update.bat:95`) to say: *"FSNE is running in the system tray. Right-click the FSNE icon near the Windows clock and choose Quit, then run update.bat again."*
  3. **Optional smooth-update enhancement:** Before failing at `:running_error`, `update.bat` can invoke `FSNE.exe --quit-if-idle` (using the secured same-user activation pipe, never HTTP or raw `PostMessageW`). If idle, FSNE shuts down cleanly and the update proceeds; if busy, it refuses safely.
  4. **Installer-vs-Git unification (critical open decision):** If `FSNE.exe` is installed per-user into `%LOCALAPPDATA%\Programs\FSNE\` via Inno Setup, decide explicitly whether updates ship via signed installer upgrades or `git`/`update.bat` (see Section 10, Challenge 4).

### 5.7 Desktop Identity, AppUserModelID, Shortcuts, Per-User Install & Pinned Relaunch Semantics
The explicit requirement that FSNE feel like a native desktop app—with real **Desktop** and **Start Menu** icons and **Windows taskbar pinning**—imposes strict Win32 Shell rules verified against Microsoft Learn (`appids`, `SetCurrentProcessExplicitAppUserModelID`, `System.AppUserModel.ID`, `System.AppUserModel.RelaunchCommand`):

1. **Executable Branding (`FSNE.exe`):**
   - Multi-size `.ico` resource (`16, 24, 32, 48, 64, 128, 256 px`, derived from the brand SVG in `ui/template.html:7`) embedded as the primary Win32 icon resource.
   - Win32 `VS_VERSION_INFO` resource (`FileDescription = "FSNE"`, `ProductName = "FSNE"`, `CompanyName`, semantic version) so Task Manager, Notification settings, and File Properties identify **FSNE**, not "Python" or "Microsoft Edge".
   - Embedded application manifest declaring `PerMonitorV2` DPI awareness and Windows 10/11 compatibility.
2. **Consistent Explicit `AppUserModelID` (AUMID) `[Design Target — verify on Windows x64]`:**
   - Choose one stable AUMID (e.g., `FSNE.DesktopApp` — format `CompanyName.ProductName[.SubProduct][.VersionInformation]`, max 128 chars, no spaces `[Official Docs]`).
   - Call `SetCurrentProcessExplicitAppUserModelID(L"FSNE.DesktopApp")` at the start of `wWinMain` before creating any window, tray icon, or toast `[Official Docs]`.
   - Write the exact same `System.AppUserModel.ID` property onto the **Start Menu** (`%APPDATA%\Microsoft\Windows\Start Menu\Programs\FSNE.lnk`) and **Desktop** (`%USERPROFILE%\Desktop\FSNE.lnk`) shortcuts via `IPropertyStore` (or Inno Setup's `AppUserModelID` parameter in `[Icons]` `[Official Docs]`).
   - **Why both matter:** Microsoft's AUMID docs explain that matching `System.AppUserModel.ID` across the shortcut and running process is how Windows Shell correlates a pinned taskbar button with its running window (preventing duplicate taskbar icons) and enables desktop toast notifications. Exact pin-grouping behavior across Windows 10 and Windows 11 must be **verified on Windows x64** before claiming a guarantee.
3. **Stable Per-User Install Location (No Admin Elevation Required):**
   - Install `FSNE.exe` + bundled `runtime\windows-x64\` + app code into a stable per-user path such as **`%LOCALAPPDATA%\Programs\FSNE\`** (e.g., via per-user **Inno Setup** with `PrivilegesRequired=lowest`).
   - Keep **mutable user data** untouched in `Documents\FSNE\{runs,history,settings.json}` (`server/runs.py:49-89`) and keep **machine-local runtime state** (WebView2 User Data Folder, `server.log`, `.cache`) in **`%LOCALAPPDATA%\FSNE\`** (outside `Documents`, avoiding OneDrive syncing WebView2 cache files).
   - Never silently auto-pin to the taskbar during installation; let the user pin via Start Menu or the running taskbar button right-click → *Pin to taskbar*.
4. **Pinned Relaunch State Machine (All 3 Cases — `[Design Target — verify on Windows x64]`):**
   - **Window open & visible:** Clicking the pinned taskbar button minimizes/restores normally without creating a second taskbar icon.
   - **Window closed (server hidden in tray):** Clicking the pinned taskbar icon launches a second `FSNE.exe`, which detects the controller mutex, sends `OPEN_UI` over the secured activation pipe (+ `AllowSetForegroundWindow`), and exits `0`; the running controller shows/recreates the WebView2 window.
   - **After explicit Quit (server stopped):** Clicking the pinned taskbar icon launches `FSNE.exe`, starts the hidden `python.exe` backend in its Job Object, shows immediate startup feedback, and opens the dashboard once ready.
5. **Serious Evaluation of `ctypes`-in-Existing-Runtime (`pythonw.exe`) vs. Browser `--app=` vs. `FSNE.exe`:**
   - **Browser `--app=` (`pythonw.exe` tray + `msedge.exe --app=`):** Fundamentally mismatched for taskbar pinning because `msedge.exe` owns the visible window. Pinning the visible window pins Edge (`ERR_CONNECTION_REFUSED` after Quit); pinning a `pythonw.exe` `.lnk` risks duplicate taskbar buttons when Edge opens.
   - **`pythonw.exe`-hosted WebView2 (via `ctypes` COM or `pywebview`):** Unlike the browser `--app=` approach, **this CAN support custom taskbar icons and pinning** using Windows-documented host-process `AppUserModelID` (`SetCurrentProcessExplicitAppUserModelID`) plus window `IPropertyStore` and `.lnk` properties (`System.AppUserModel.ID`, `System.AppUserModel.RelaunchCommand`, `System.AppUserModel.RelaunchIconResource`, `System.AppUserModel.RelaunchDisplayNameResource` `[Official Docs]`). **Note:** A bare `.lnk` to `pythonw.exe` alone is NOT proof of clean AUMID/pinned relaunch—both the shortcut properties and window/process properties must be explicitly configured and verified on Windows.
   - **Why native `FSNE.exe` supervising hidden `python.exe` still beats `pythonw.exe`-hosted WebView2:** Even with documented AUMID/`RelaunchCommand` properties, `pythonw.exe` still (a) appears as `pythonw.exe` ("Python") in Task Manager/Properties/security prompts, (b) relies on brittle script-argument `RelaunchCommand` strings, (c) forces every child-worker / `uv --python` call site to override `sys.executable` away from `pythonw.exe`, and (d) requires either raw `ctypes` COM async callback vtables (fragile) or `pywebview`+`pythonnet` (.NET CLR overhead), while still needing `WebView2Loader.dll`. A small native `FSNE.exe` supervising `python.exe` (`CREATE_NO_WINDOW`) is cleaner across every one of those axes.

---

## 6. Strongest Opposing Cases

With the primary recommendation set to a **small native Win32/WebView2 `FSNE.exe` controller (C++ or Rust `windows-rs`) with two-stage hide → timed idle `Close()`**, there are **two** opposing cases worth steelmanning:

### 6.1 Opposing Case A — Tauri v2 Instead of Hand-Rolled C++ Win32
- **Argument:** Hand-rolling raw C++ Win32 + COM WebView2 + `PerMonitorV2` DPI resize + `Shell_NotifyIconW` (high-DPI icons, `TaskbarCreated`) + `IPropertyStore`/AUMID + optional `DownloadStarting` + named-pipe SID ACLs + Win10 WebView2 missing-runtime bootstrapper is non-trivial systems C++ (`[Unverified Est.]` ~1,000–2,000 LOC) where COM refcount leaks or buffer errors crash the supervisor. Tauri v2 provides memory-safe Rust, maintained `tray-icon`/`single-instance`/`wry`, and an NSIS per-user installer with built-in WebView2 runtime bootstrapping—for a typical stripped shell of ~3–10 MB (`[Official Docs]`), a modest fraction of FSNE's total Python+Polars footprint (`[Unverified Est.]`).
- **Why raw C++ (with Microsoft WIL) or thin Rust `windows-rs` still edges ahead if the team has systems expertise:** Zero Tauri/frontend build ceremony, complete direct control over Win32 Job Objects, `FILE_FLAG_FIRST_PIPE_INSTANCE` named-pipe ACLs, `WM_QUERYENDSESSION`, and two-stage WebView2 close/destroy without fighting framework abstractions. **If the team lacks C++/Win32 COM comfort, Tauri v2 is the smarter maintenance bet.**

### 6.2 Opposing Case B — `pythonw.exe` Hosting WebView2 Directly (`ctypes` COM / `pywebview`)
- **Argument:** Avoids compiling a separate `FSNE.exe` while still using Windows-documented host-process AUMID + window/`.lnk` `RelaunchCommand`/`RelaunchIconResource` properties to attempt taskbar icon/pinning support.
- **Why it loses here:** Requires either fragile raw Python `ctypes` COM callback vtables or `.NET`/`pythonnet` CLR overhead (`pywebview`), still exposes `pythonw.exe` in Task Manager/Properties/security prompts, complicates `sys.executable` for child workers, and still requires shipping `WebView2Loader.dll`—offering worse ergonomics and higher fragility than a small native `FSNE.exe`.

---

## 7. Assumptions That Would Change the Recommendation

1. **If the team does NOT want to maintain raw Win32/COM C++ or build a custom WebView2 bootstrapper:** Switch the `FSNE.exe` implementation from hand-rolled C++ Win32 to **Tauri v2** (still supervising the existing hidden `python.exe` inside a Rust Win32 Job Object—not Tauri's default kill-by-handle sidecar).
2. **If no Windows code-signing certificate (e.g., Azure Trusted Signing) or enterprise allowlisting is available and SmartScreen/AppLocker/WDAC blocks unsigned `FSNE.exe` / Inno Setup on users' laptops:** Budget for Authenticode signing alongside the installer (note that even the bundled Python runtime was not signature-tested on Windows here and is not immune to enterprise policy restrictions).
3. **If target Windows 10 machines lack Evergreen WebView2 and are air-gapped/offline:** Evergreen bootstrapper download fails offline; the installer must bundle the WebView2 Fixed Version or standalone offline installer (adding significant disk size) or fall back to browser mode.
4. **If cross-platform desktop wrappers (macOS + Linux + Windows) become a requirement:** A Windows-only C++ Win32 controller is the wrong foundation; switch to **Tauri v2** (or **Wails v3** if a Go backend were also desired).
5. **If benchmarked Windows x64 reopen latency after idle `Close()` proves unacceptably slow on target laptops AND users reopen FSNE frequently:** Raise the idle-destroy grace timer (e.g., 15–30 minutes) or offer a user setting for warm-hidden WebView2.

---

## 8. Unresolved User & Product Questions

1. **Distribution, Updates & Code Signing:** Moving to per-user `%LOCALAPPDATA%\Programs\FSNE\` + Inno Setup + `FSNE.exe` requires deciding: (a) Do updates move from `git`/`update.bat` to installer releases, or does `update.bat` remain? (b) Will `FSNE.exe` and the installer be Authenticode-signed (e.g., Azure Trusted Signing) to address Windows Defender SmartScreen and enterprise policy warnings?
2. **First-Run Dependency Strategy (`uv` vs. Pre-Packaged):** If users install via an Inno Setup `.exe` instead of `git clone`, do they still install `uv` separately (as in `README.md:19`), or should the installer/first-run bundle or bootstrap dependencies without requiring developer tools?
3. **Window Close Default (Timed Idle `Close()` vs. Indefinite Warm Hidden):** Confirm whether 2–5 min hide/quiesce → idle `ICoreWebView2Controller::Close()` (targeting fast accidental-close reopen and asynchronous WebView2 teardown during long background stays) matches user workflow better than keeping WebView2 resident indefinitely.
4. **Port 8770 Conflict Policy:** If another non-FSNE application occupies port `8770`, should FSNE (a) fail with a clear diagnostic dialog (preserving `localStorage` origin stability for v1), or (b) auto-fallback to `8771..8789`?
5. **Tray Notifications & Close Hint:** Should first close show a one-time *"Still running in system tray"* toast (requiring matching AUMID verification on Windows), and should background run completion notify the user?
6. **Offline Windows 10 WebView2 Policy:** Are all target machines guaranteed Windows 11 / updated Windows 10 with Evergreen WebView2 pre-installed, or must the installer handle missing Evergreen WebView2 offline?
7. **Live Storage Reconfiguration Across Multiple Installs:** Should v1 forbid two concurrent instances from pointing at the same `runs_dir` via a per-`runs_dir` lock (recommended), or restrict to one FSNE instance per Windows user session?

---

## 9. Primary Official Sources (Independently Retrieved & Verified 2026-11-29)

All URLs below were fetched and verified directly on **2026-11-29 UTC**:

1. **Microsoft Learn — Distribute your app and the WebView2 Runtime:**  
   <https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution>  
   *(Evergreen runtime pre-installed on Windows 11 and modern Windows 10; Fixed Version vs Evergreen trade-offs.)*
2. **Microsoft Learn — Process model for WebView2 apps:**  
   <https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/process-model>  
   *(Multi-process Chromium architecture: browser, GPU, utility, renderer processes per User Data Folder.)*
3. **Microsoft Learn — `ICoreWebView2Controller` (Win32 C++):**  
   <https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/icorewebview2controller?view=webview2-1.0.4314.35>  
   *(`Close()` lifecycle and automatic browser-process teardown once all controllers close.)*
4. **Microsoft Learn — `ICoreWebView2_3` (`TrySuspend` / `Resume`):**  
   <https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/icorewebview2_3?view=webview2-1.0.4314.35>  
   *(Suspending hidden WebView2 instances to pause timers and trim renderer memory.)*
5. **Microsoft Learn — `ICoreWebView2_4` (`DownloadStarting`):**  
   <https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/icorewebview2_4?view=webview2-1.0.4314.35>  
   *(Intercepting and handling WebView2 downloads.)*
6. **Microsoft Learn — `ICoreWebView2_19` (`MemoryUsageTargetLevel`):**  
   <https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/icorewebview2_19?view=webview2-1.0.4314.35>  
   *(Low-memory hint for backgrounded WebView2 instances.)*
7. **Microsoft Learn — Application User Model IDs, Taskbar Pinning, Shortcuts & Toast Identity:**  
   <https://learn.microsoft.com/en-us/windows/win32/shell/appids>  
   <https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-setcurrentprocessexplicitappusermodelid>  
   <https://learn.microsoft.com/en-us/windows/win32/properties/props-system-appusermodel-id>  
   <https://learn.microsoft.com/en-us/windows/win32/properties/props-system-appusermodel-relaunchcommand>  
   <https://learn.microsoft.com/en-us/windows/win32/shell/taskbar-extensions>  
   <https://learn.microsoft.com/en-us/windows/win32/shell/enable-desktop-toast-with-appusermodelid>
8. **Microsoft Learn — Using `SO_REUSEADDR` and `SO_EXCLUSIVEADDRUSE`:**  
   <https://learn.microsoft.com/en-us/windows/win32/winsock/using-so-reuseaddr-and-so-exclusiveaddruse>  
   *(Confirms Windows `SO_REUSEADDR` allows dual binding / port hijacking and mandates `SO_EXCLUSIVEADDRUSE` for exclusive server ports.)*
9. **Microsoft Learn — Job Objects (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`):**  
   <https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects>  
   *(Kernel-guaranteed process-tree cleanup and nested jobs on Windows 8+.)*
10. **Microsoft Learn — Process Creation Flags (`CREATE_NO_WINDOW`, `CREATE_BREAKAWAY_FROM_JOB`, `CREATE_SUSPENDED`):**  
    <https://learn.microsoft.com/en-us/windows/win32/procthread/process-creation-flags>
11. **Microsoft Learn — `Shell_NotifyIconW`, `TaskbarCreated`, `CreateMutexW`, `WM_QUERYENDSESSION`:**  
    <https://learn.microsoft.com/en-us/windows/win32/api/shellapi/nf-shellapi-shell_notifyiconw>  
    <https://learn.microsoft.com/en-us/windows/win32/shell/taskbar#taskbar-creation-notification>  
    <https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-registerwindowmessagew>  
    <https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-createmutexw>  
    <https://learn.microsoft.com/en-us/windows/win32/shutdown/wm-queryendsession>
12. **Microsoft Learn — Progressive Web Apps on Microsoft Edge:**  
    <https://learn.microsoft.com/en-us/microsoft-edge/progressive-web-apps/how-to/>
13. **Python Official Documentation — Using Python on Windows (`pythonw.exe`) & `subprocess` (`CREATE_NO_WINDOW`):**  
    <https://docs.python.org/3/using/windows.html>  
    <https://docs.python.org/3/library/subprocess.html>  
    <https://docs.python.org/3/library/socket.html>
14. **Inno Setup Official Documentation (Per-User Installer & `[Icons]` `AppUserModelID`):**  
    <https://jrsoftware.org/inno-setup>  
    <https://jrsoftware.org/inno-setup/documentation/?topic=iconssection>
15. **Tauri v2 Official Documentation (System Tray, Sidecars, Windows Installer, Single Instance):**  
    <https://v2.tauri.app/learn/system-tray/>  
    <https://v2.tauri.app/develop/sidecar/>  
    <https://v2.tauri.app/distribute/windows-installer/>  
    <https://v2.tauri.app/plugin/single-instance/>
16. **`pywebview` Official Documentation & PyPI Metadata (retrieved 2026-11-29):**  
    <https://pywebview.flowrl.com/guide/installation.html>  
    <https://pywebview.flowrl.com/guide/web_engine.html>  
    <https://pypi.org/pypi/pywebview/json> (`pywebview 6.2.1`)  
    <https://pypi.org/pypi/pythonnet/json> (`pythonnet 3.2.1`, `cp314` wheel confirmed; depends on `clr_loader 0.3.1` → `cffi>=1.17`)  
    <https://pypi.org/pypi/pystray/json> (`pystray 0.19.5`; depends on `Pillow`, `six`)
17. **Wails v3 Official Documentation & Changelog (retrieved 2026-11-29):**  
    <https://v3.wails.io/>  
    <https://v3.wails.io/features/menus/systray/>  
    <https://v3.wails.io/changelog/> *(Confirms `v3.0.0` released 2026-10-26, `v3.1.0` released 2026-11-01, `v3.2.0-nightly.20261123`.)*
18. **Neutralinojs Official Documentation:**  
    <https://neutralino.js.org/docs/>  
    <https://neutralino.js.org/docs/api/os/>  
    <https://neutralino.js.org/docs/how-to/extensions-overview/>
19. **Electrobun v2 Official Documentation (retrieved 2026-11-29, `v2.0.7`):**  
    <https://docs.electrobun.dev/>  
    <https://docs.electrobun.dev/electrobun/guides/native-main-process/> *(Confirms 6 main-process runtimes—Bun, experimental Cottontail, Zig, Rust, Go, Odin—and documents native SDK limitations/build-tool requirements.)*
20. **Lightweight Native WebView Libraries (`wry`, `webview/webview`):**  
    <https://github.com/tauri-apps/wry>  
    <https://github.com/webview/webview>

---

## 10. Adversarial Critique of Parent Provisional Conclusions (`docs/app-wrapper/parent-conclusions.md`)

I reviewed `docs/app-wrapper/parent-conclusions.md` (dated 2026-11-29) against the worktree codebase and independently verified Microsoft, Wails v3, Electrobun v2, Tauri v2, and Inno Setup primary documentation.

### 10.1 Where I Concur (Including Where Parent's Analysis Changed My Position)
1. **Native `FSNE.exe` Win32/WebView2 controller beats browser-only and `pythonw.exe`-hosted WebView2 once Desktop/Start/Taskbar pinning is required:** Browser-only (`msedge.exe --app=`) fails pinned relaunch after Quit (`ERR_CONNECTION_REFUSED` or duplicate taskbar icons). While `pythonw.exe`-hosted WebView2 *can* support custom taskbar icons and pinning via Windows-documented host-process AUMID + window/`.lnk` `RelaunchCommand`/`RelaunchIconResource` properties, it still leaks `pythonw.exe` identity in Task Manager/Properties, complicates `sys.executable` for child workers, and requires fragile raw `ctypes` COM callbacks or `.NET` CLR (`pywebview`). A branded native `FSNE.exe` is cleaner overall.
2. **Supervising hidden `python.exe` (`CREATE_NO_WINDOW`) instead of global `pythonw.exe`:** Strong design choice. Keeping the backend on `python.exe` with `CREATE_NO_WINDOW` + explicit redirected handles preserves `sys.executable` for pipeline children (`server/runs.py:609`, `server/action_plans.py:219`) and `uv --python` (`start.py:76`) without risking `pythonw.exe` `None`-stream silent drops or handle errors. (Still pass `-B` to child Python processes and wrap `git` + `uv` with `CREATE_NO_WINDOW` and `stdin=DEVNULL`!)
3. **Three separated lifetimes + suspended launch → Job Object assignment → resume (`KILL_ON_JOB_CLOSE`):** Sound Windows systems engineering. Keeping WebView2/user browsers *outside* the backend Job Object avoids catastrophic collateral termination.
4. **Singleton & storage claim before `Store()` + `SO_EXCLUSIVEADDRUSE` + fixed port 8770 for v1:** Directly addresses the severe `_recover_interrupted()` corruption bug in `server/__main__.py:16-17` and Windows `SO_REUSEADDR` dual-bind hazard in `server/app.py:466`.
5. **Private local IPC (no unauthenticated `/quit`) + explicit Cancel-and-Quit for long jobs while draining short settlement/write critical sections + honest non-claim of cross-file crash atomicity:** Accurate and grounded in `server/action_plans.py:226-230,267-289`.
6. **Transparent framing of Linux baseline measurements (`baseline-linux.json`):** Properly scoped as non-Windows, empty-workspace backend data rather than conflated with Windows WebView2 performance.

### 10.2 Substantive Disagreements & Challenges

#### Challenge 1 (Primary Disagreement): Indefinite Warm Hidden WebView2 Default Conflicts with Low-Idle-Memory Goal and Carries Suspension Hazards
- **Parent position (`parent-conclusions.md:7`):** Default to keeping the WebView2 window hidden and warm (`MemoryUsageTargetLevel = Low` / `TrySuspend` at safe boundaries), treating destroy/recreate as a separate low-memory option.
- **Critique:**
  1. **Background RAM during FSNE's usage pattern:** FSNE is a monthly/weekly operational review tool, not a chat client toggled constantly. Leaving WebView2 hidden indefinitely retains its multi-process Chromium architecture (browser manager, GPU, utility, renderer holding tens of MB of inlined JSON dashboard DOM) for hours. Per Microsoft's `ICoreWebView2Controller` docs, WebView2's browser process exits asynchronously **only after all controllers for that UDF are closed (`Close()`) and references released**.
  2. **Suspension vs. in-flight `fetch()` nuance:** Parent warns *"Don't blindly kill or suspend a renderer whose fetch request may be rebuilding action plans."* Look closely at the codebase:
     - Once a small JSON `POST` (`action-plan/accept` at `ui/onboarding.js:487`, `settle` at `ui/onboarding.js:497`, `reopen` at `ui/onboarding.js:508`) reaches `server/app.py`, the Python thread runs to completion even if the client socket closes (`server/app.py:119-121` catches `BrokenPipeError`). Closing the renderer does **not** abort an already-received server-side rebuild.
     - What *actually* breaks on suspend OR destroy is an **in-flight multi-MB request body upload** (`PUT /api/runs/<id>/files/<slot>` up to 1 GiB at `ui/onboarding.js:205`, or `PUT action-plan/check` at `ui/onboarding.js:485`) — and calling `TrySuspendAsync` mid-upload risks stalling the upload socket rather than failing cleanly.
  3. **Counter-proposal:** Make **Two-Stage Hide/Quiesce → Timed Idle `Close()` (e.g., 2–5 minutes)** the *default* (`[Design Target — measure reopen latency and RAM on Windows x64]`):
     - On `×`: warn if a `PUT` upload is streaming; otherwise hide immediately and pause `onboarding.js:668`'s 2.5s polling via standard `document.visibilityState === 'hidden'` (avoiding `TrySuspend` mid-upload hazards).
     - If reopened within 2–5 min: fast show with exact filter/scroll state preserved.
     - If still hidden after 2–5 min (and no active upload/unsaved dialog): call `ICoreWebView2Controller::Close()` + destroy the HWND so WebView2 processes exit asynchronously while the Python server and `_GZIP_CACHE` remain warm. No claim of simultaneous instant-reopen and guaranteed zero RAM; each phase optimizes its time horizon and must be benchmarked on Windows.

#### Challenge 2: Unverified Frontend-to-WebView2 Integration Details (`Blob` CSV Exports + `IFileOpenDialog` Parenting + Accelerators)
- **Parent position (`parent-conclusions.md:5`):** *"Keep the existing HTML and relative HTTP app interface; don't rewrite rendering or business logic."*
- **Windows verification items parent left open:**
  1. **Downloads (6 `Blob` CSV exports + `data:` samples + `.xlsx` attachments):** While WebView2 downloads **work by default** (and `ICoreWebView2_4::add_DownloadStarting` is optional customization), FSNE has 6 client-side `URL.createObjectURL(new Blob(...))` CSV export call sites (`ui/template.html:2320,2379,4144,4261,4269`, `ui/evolution/page.js:391-392`), `data:` sample links (`ui/onboarding.js:122`), and `Content-Disposition: attachment` `.xlsx` responses (`server/app.py:401-405`). All three download paths must be explicitly verified on Windows x64 WebView2 (and optionally customized via `DownloadStarting` if default save UX is insufficient).
  2. **Native folder picker modal z-order (`server/storage.py:476`):** `storage.py:476` passes `hwndOwner = None` to `IFileOpenDialog::Show()`. Inside a native `FSNE.exe` desktop window, an unowned Explorer dialog can pop *behind* `FSNE.exe` or fail to behave modally. Pass the controller `HWND` (or invoke `IFileOpenDialog` from `FSNE.exe` / use `AllowSetForegroundWindow`).
  3. **Browser accelerators & offline fonts:** Verify `AreBrowserAcceleratorKeysEnabled` keeps `Ctrl+F`, `Ctrl+P`, and zoom working (`README.md:114`), and confirm offline fallback for Google Fonts (`ui/template.html:8-10`) does not stall initial WebView2 paint.

#### Challenge 3: Underestimating Raw C++ Win32/COM Maintenance Risk vs. Tauri v2
- **Parent position (`parent-conclusions.md:5,23`):** Recommends hand-rolled C++ Win32 + Evergreen WebView2; asks whether native C++ is worthwhile versus Tauri's maintained lifecycle integration.
- **Critique:**
  - Parent rightly avoids Rust/Tauri "smaller bytes" myths, **but underweights the engineering surface of raw C++ Win32 + COM**: `WebView2LoaderStatic.lib` + `wil::com_ptr`, `PerMonitorV2` DPI + `WM_DPICHANGED` bounds scaling, high-DPI tray icons + `TaskbarCreated`, `IPropertyStore` AUMID, `ConvertStringSecurityDescriptorToSecurityDescriptorW` named-pipe SID ACLs, **and detecting/bootstrapping missing Evergreen WebView2 on older Windows 10 machines**.
  - Meanwhile, **Tauri v2's typical stripped shell (~3–10 MB `[Official Docs]`) is a modest fraction of FSNE's total Python+Polars footprint (`[Unverified Est.]`)** and gives memory-safe Rust + maintained `tray-icon`/`single-instance` + NSIS per-user installer with automatic Evergreen WebView2 bootstrapping.
  - **Refined judgment:** Choose **C++ Win32 (with WIL) or thin Rust `windows-rs`** *only* if the maintainer is comfortable owning raw Win32/COM code (`[Unverified Est.]` ~1,000–2,000 LOC) and an Inno Setup WebView2-check script. Otherwise, **Tauri v2 supervising hidden `python.exe` inside a Rust Win32 Job Object** is the lower-risk production choice.

#### Challenge 4: Unresolved Contradiction Between Per-User Inno Setup (`%LOCALAPPDATA%`), `git`/`update.bat`, `uv`, and Windows SmartScreen / Enterprise Policy
- **Parent position (`parent-conclusions.md:17`):** Suggests per-user Inno Setup under `LocalAppData` *and* mentions updating `update.bat` to require Quit.
- **Unsolved failure modes:**
  1. **Delivery-model split:** Today FSNE installs via `git clone` + `uv` + `update.bat` (`README.md:19-31`). If Inno Setup installs `FSNE.exe` into `%LOCALAPPDATA%\Programs\FSNE\`, is that folder a Git clone (meaning `update.bat` must detect and never clobber/lock `FSNE.exe`) or an installer-managed payload (meaning `update.bat` is retired in favor of installer updates, and first-run `uv` dependency installation for non-developer users must be reconsidered)? Mixing both without an explicit boundary will break updates.
  2. **Authenticode signing / SmartScreen / enterprise policies (unmentioned in `parent-conclusions.md`):** An unsigned `FSNE.exe` and unsigned Inno Setup installer downloaded from GitHub risk Windows Defender SmartScreen warnings and AppLocker/WDAC blocks on corporate Windows 10/11 laptops. Authenticode signing (e.g., Azure Trusted Signing) or explicit enterprise allowlisting should be planned up front.

#### Challenge 5: Unsolved Race Condition in Live Storage Reconfiguration (`Store.reconfigure`)
- **Parent position (`parent-conclusions.md:11`):** Notes *"Protect shared data folders across two installs/ports, accounting for live Storage reconfiguration"* without specifying the locking mechanism.
- **Concrete failure mode:** `Store.reconfigure()` (`server/runs.py:192-210`) switches `self.dir` live and immediately calls `self._recover_interrupted()` (`runs.py:210`). If Instance B starts with `Folder B` and later reconfigures via the Storage UI to `Folder A` (owned by running Instance A), a startup-only mutex will NOT prevent Instance B from overwriting Instance A's active run to `status="bad"`.
- **Required fix:** Separate two locks:
  1. **Install/controller singleton mutex** (`Local\FSNE-Controller-<install_hash>`) for taskbar/relaunch activation.
  2. **Per-`runs_dir` ownership lock** (`Local\FSNE-RunsDir-<sha256(canonical_runs_dir)>` mutex or exclusive OS lockfile) acquired **before** `Store.__init__` *and* atomically acquired for the new target **inside `Store.reconfigure()` before switching `self.dir` and running `_recover_interrupted()`** (releasing the old lock only after the switch succeeds). Reject live switch with a clear `RunError` if another instance holds the target folder lock.

#### Challenge 6: Headless First-Run `uv` Dependency Install & Startup Latency UX Gap
- **Parent position (`parent-conclusions.md:13,21`):** Notes `start.py` dependency progress must not mix with IPC framing and notes eager imports (~788 ms Linux baseline) dominate perceived start.
- **Unsolved failure mode:** On first launch or after `uv.lock` changes, `start.py:29-109` runs `uv export` + `uv pip install` (downloading Polars/Fastexcel/Openpyxl, potentially tens of seconds depending on network `[Unverified Est.]`), and Windows NTFS + Defender scanning of `.fsne-packages` may slow cold imports compared to the Linux baseline (`[Unverified Est. — benchmark on Windows]`). Under a hidden `python.exe` (`CREATE_NO_WINDOW`), waiting for HTTP readiness before showing any UI leaves the user staring at nothing after clicking the Desktop/taskbar icon.
- **Required fix:** `FSNE.exe` must immediately display a lightweight **native startup splash or local WebView2 loading page** driven by structured phase messages over the control pipe (`syncing_deps` → `starting_server` → `ready` / `error`), with visible error diagnostics (*"uv not found"*, *"Port 8770 occupied by another program"*, *"Open server.log"*). Additionally, deferring heavy eager imports in `server/app.py:38-49` (importing `polars`/`src.evolution` lazily or after binding) targets a larger cold-start improvement than micro-optimizing the wrapper binary.

#### Challenge 7: Hardening Control IPC (Not `PostMessageW`) & Server-Crash Watchdog Semantics
- **Parent position (`parent-conclusions.md:13`):** Leaves anonymous/inherited handles vs. secured named pipe open to a spike.
- **Concrete refinement:** Standardize on a **per-launch random Windows named pipe** (`\\.\pipe\FSNE-ctrl-<random_guid>`) created by `FSNE.exe` with **`FILE_FLAG_FIRST_PIPE_INSTANCE`** (prevents squatting), a **current-user-SID-only DACL**, and **`GetNamedPipeClientProcessId` verification** against the exact spawned `PROCESS_INFORMATION.dwProcessId` (never multiplex control framing over `stdout`/`stdin`, and never rely on Win32 `PostMessageW` as an authorization boundary since any same-session process at equal integrity can send it). Integrate the child `hProcess` handle into `FSNE.exe`'s `MsgWaitForMultipleObjects` loop so unexpected Python server crashes immediately surface a tray alert + *"Restart Server / Open Log"* action instead of leaving a dead tray icon.

### 10.3 Summary Table of Key Disagreements for Synthesis

| Topic | Parent Provisional Conclusion | Neon Position / Refinement |
| --- | --- | --- |
| **Window close default** | Hide warm WebView2 indefinitely + `TrySuspend` at safe boundary; destroy is optional | **Disagree:** Default to **two-stage Hide/Quiesce → Timed Idle `Close()` (2–5 min)** so WebView2 processes exit asynchronously during long background stays (unmeasured on Windows; verify both reopen time & RAM); avoid `TrySuspend` mid-upload hazards via `visibilityState` + upload guard |
| **C++ Win32 vs. Tauri v2** | Strongly favors raw C++ Win32 | **Qualify:** Raw C++ (with WIL) or Rust `windows-rs` targets the smallest shell, **but** if raw COM/DPI/WebView2-bootstrapper maintenance is undesirable, **Tauri v2** + Rust Job Object is a strong pragmatic choice |
| **WebView2 frontend verification** | Assumes HTML/HTTP works unchanged | **Add verification gate:** Downloads work by default (`DownloadStarting` optional), **but** explicitly verify FSNE's 6 `Blob` CSV exports on Windows, pass controller `HWND` to `IFileOpenDialog` (`server/storage.py:476`), and keep `Ctrl+F`/`Ctrl+P` accelerators |
| **Install vs. `update.bat` + signing** | Mentions both Inno Setup and `update.bat`; omits signing/SmartScreen | **Flag blocker:** Must unify Inno Setup vs. `git`/`update.bat` + `uv` and plan **Authenticode code signing** (SmartScreen/policy) before shipping `FSNE.exe` |
| **Live storage switch race** | Mentions shared-data protection | **Specify fix:** Separate controller singleton mutex from **per-`runs_dir` lock** enforced both before `Store()` and inside `Store.reconfigure()` |
| **Headless first-run UX** | Notes `start.py` progress separation | **Specify fix:** Immediate `FSNE.exe` startup/progress/error UI driven by structured control-pipe phases (`syncing_deps` / `starting` / `ready` / `error`) |
| **IPC transport & crash watchdog** | Inherited handles or named pipe | **Specify winner:** Per-launch `FILE_FLAG_FIRST_PIPE_INSTANCE` named pipe with user-SID DACL + `GetNamedPipeClientProcessId` check (never `PostMessageW` for privileged actions) + `MsgWaitForMultipleObjects` crash watchdog |


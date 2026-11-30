# Can FSNE Do Better Than Norm's Launcher? (Neon Independent Assessment)

**Reviewer:** Gemini 4 Neon (High effort)  
**Date:** 2026-11-29  
**Scope:** Independent architecture research from the corrected baseline (`docs/app-wrapper/recommendation-rca.md`), formed before reading the parent's or Opus's new reports. Read-only reference: `/home/acer_vps/GitHub/norm-tool-release` (`7aa1f2210a29dc252b3a0b37c4066b165b1549f5`); FSNE source (`8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18`).

---

## 1. Decisive Verdict

**Answer: Better implementation of the same browser-launcher architecture — NOT a fundamentally new wrapper architecture.**

Once `recommendation-rca.md` removed unrequested mandates (system tray, native HWND ownership, Task Manager branding, retained hidden DOM, and pinning specifically from the open window), **Norm's core architecture**—launcher-targeted `.lnk` shortcuts + OS-installed Edge/Chrome `--app=` window + zero compiled wrapper binaries—already sits at the minimal dependency and maintenance boundary. No new Windows shell or Chromium primitive replaces it without paying real WebView2/COM, signing, or second-browser-profile costs.

However, **FSNE can materially improve on Norm's *implementation* without adding a compiled binary, third-party package, or persistent supervisor daemon** via **Candidate A**:

> **Split stdlib-only `pythonw.exe` launcher (`fsne_launch.py`, short-lived) → single persistent hidden `python.exe` server (holding its own Worker Job Object) + Edge/Chrome `--app=http://127.0.0.1:8770/fsne/` + AUMID-keyed window focus + named-pipe/handoff-cookie Quit.**

This eliminates five concrete weaknesses observed in Norm's source (`norm_web.py`, `norm_desktop.py`, `norm_windows_shell.py`) while keeping **exactly one** persistent Python process when the window is closed.

---

## 2. Shared FSNE Lifecycle Topology (Independent of Rendering Shell)

Per the RCA, FSNE's backend safety fixes belong in a shared workstream regardless of whether Edge `--app=` or WebView2 renders the UI. The **least complex sufficient topology** avoids a second resident supervisor process completely:

1. **Single persistent backend process (`runtime\windows-x64\python.exe -B start.py --desktop`):**
   - Spawned with `CREATE_NO_WINDOW`, `stdin=DEVNULL`, and `stdout`/`stderr` redirected to a rotating UTF-8 log (`%LOCALAPPDATA%\FSNE\server.log`). Keeping the server on `python.exe` (not `pythonw.exe`) preserves `sys.executable` for `server/runs.py:609`, `server/action_plans.py:219`, and `start.py:76` (`uv --python`).
   - **Self-owned Worker Job Object (`[Proven Platform Mechanism]`):** The server creates one non-inheritable Win32 Job Object (`CreateJobObjectW` + `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, no breakaway) and assigns **only its spawned children** (`src`, `ui/build.py`, `git`, `uv`) via `CreateProcessW(CREATE_SUSPENDED | CREATE_NO_WINDOW)` → `AssignProcessToJobObject` → `ResumeThread` (stdlib `ctypes`). When the server exits on Quit *or* crashes / is hard-killed in Task Manager, the kernel closes the server's sole handle to the Job Object and terminates all child/grandchild workers—eliminating the need for a separate resident controller daemon.
2. **Pre-`Store()` ownership & exclusivity (`[Proven Platform Mechanism]`):**
   - Bind `127.0.0.1:8770` with `allow_reuse_address = False` and `socket.SO_EXCLUSIVEADDRUSE` on Windows (`server/app.py:466` currently enables `SO_REUSEADDR`). Foreign port owner → visible error, never kill.
   - Acquire OS-held lifetime locks (`msvcrt.locking` on persistent lockfiles, never unlinked) for canonical `runs_dir` and `history_dir` *before* constructing `Store()` (which calls `_recover_interrupted()` at `server/runs.py:173`) and atomically acquire new leases inside `Store.reconfigure()` (`server/runs.py:192-210`) before switching folders.
3. **Admission gate, bounded drain & local-only Quit authorization:**
   - Adopt Norm's `mutation_condition` + `mutations_in_flight` pattern (`norm_web.py:181-183, 505-518, 1700-1718`)—moving `Store.save_file` / `ActionPlanCycle.check` body streaming outside `Store.lock`—**with** a bounded drain timeout and explicit Force Quit for stalled writes. Multi-file publication (`server/action_plans.py:226-230, 267-289`) remains non-atomic under forced kill and must be documented honestly.
   - **Tailscale-safe local Quit authorization (`[Untested Composition]`):** Unlike loopback-only Norm, FSNE supports Tailscale proxying (`server/app.py:3-4, 201-202`, `README.md:88`), so `GET /` must **not** embed a Quit token in HTML. Instead, the server listens on a per-user **same-user-SID DACL named pipe** (`\\.\pipe\FSNE-ctrl-<runs_hash>`, `FILE_FLAG_FIRST_PIPE_INSTANCE`). Local `fsne_launch.py` fetches a single-use CSPRNG handoff code over that pipe and opens `--app=http://127.0.0.1:8770/fsne/#desktop-code=<one-time>`. Because fragments are excluded from `GURL::path()`, Chromium's `--app=` AUMID stays cleanly `127.0.0.1_/fsne/`; page JS immediately strips the fragment via `history.replaceState` and exchanges it via `POST /fsne/api/desktop-session` (verifying `Host`/`Origin == 127.0.0.1:8770`) for an `HttpOnly; SameSite=Strict` desktop cookie + session CSRF token. `POST /fsne/api/quit` requires both—so remote Tailscale viewers never gain Quit authority. Out-of-band Quit (`fsne_launch.py --quit`, usable by `update.bat` or if the browser fails) speaks directly over the same named pipe.

---

## 3. Candidate Strategies Compared

### Candidate A (Rank #1 — Recommended): Split Zero-Import `fsne_launch.py` + Path-Scoped `/fsne/` Edge `--app=` + AUMID Focus

- **Exact lifecycle chain:**
  - *Shortcut / Pin:* `Desktop\FSNE.lnk` and `Start Menu\Programs\FSNE.lnk` (written via stdlib `ctypes` COM `IShellLinkW`/`IPropertyStore`/`SHGetKnownFolderPath`, like `norm_windows_shell.py:150-172`) target `runtime\windows-x64\pythonw.exe -B fsne_launch.py` with FSNE's `.ico` and initial `System.AppUserModel.ID = "MSEdge.127.0.0.1_/fsne/"`. User pins from Desktop/Start shortcut.
  - *Start / Reuse:* `fsne_launch.py` imports **stdlib only** (never `polars`, `openpyxl`, `src.*`). It acquires a short startup lock and probes the server's named pipe (plus cheap in-memory `GET /fsne/api/health`). If stopped, it spawns `python.exe -B start.py --desktop` (`CREATE_NO_WINDOW`, log redirected), waits for readiness (surfacing `uv` provisioning or startup errors via `MessageBoxW`), and gets a one-time handoff code. If already running, it skips server startup completely.
  - *Browser / Window Identity & Grouping:* Opens Edge (then Chrome, then default browser) with `--app=http://127.0.0.1:8770/fsne/#desktop-code=<one-time>`. In Chromium upstream (`web_app_helpers.cc:31-33` + `shell_integration_win.cc:78-122, 157-170`, verified 2026-11-29), `--app=` sets `PKEY_AppUserModel_ID` from the CLI URL using `<BaseAppId>.<host>_<path>[.<ProfileId>]` (`MSEdge.127.0.0.1_/fsne/` on default Edge profile, since `GURL::path()` excludes the `#desktop-code` fragment). FSNE's frontend already uses strictly relative URLs (`ui/onboarding.js:31-32`, `ui/storage.js:6-9`, `ui/template.html:2063,3909`), requiring only a small `/fsne/` prefix strip in `server/app.py`.
  - *Duplicate Launch / Reopen:* Clicking an already-*grouped* pinned taskbar button activates/minimizes the open window via Explorer without running `pythonw.exe` (`[Proven Platform Mechanism]`). When the launcher *does* re-execute (Desktop/Start icon, new instance, or after `×`), `fsne_launch.py` scans visible `Chrome_WidgetWin_1` windows via `SHGetPropertyStoreForWindow` for `PKEY_AppUserModel_ID` containing `127.0.0.1_/fsne/`: if found, restores (`SW_RESTORE`) and focuses (`SetForegroundWindow`) it directly (`[Untested Composition]`); if closed, launches a new `--app=` window. On non-default Edge profile or Chrome, a short non-blocking healing pass updates `.lnk` AUMIDs targeting this checkout (never blocking 21s like `norm_desktop.py:171`).
  - *Close (`×`) & Quit:* `×` closes the Edge app window while the single `python.exe` server and accepted runs continue. Explicit in-app **Quit FSNE** (or `fsne_launch.py --quit`) stops admission, cancels active calculation/terminates the Worker Job Object on user confirmation, drains short mutations with a bounded timeout, closes port `8770`, and exits. Clicking the pinned shortcut after Quit starts `python.exe` fresh.
  - *Coexistence with Norm:* Chromium's `127.0.0.1_/fsne/` app name is disjoint from Norm's `127.0.0.1_/` (`norm_desktop.py:17`) even in the same default Edge profile (`[Proven Platform Mechanism]` in Chromium source; `[Untested Composition]` on live Edge).
- **Improvements over Norm & cost:** Removes Norm's eager Polars+18-module import on relaunch (`norm_web.py:38-58`), fixes dynamic-title matching (`ui/onboarding.js:586` vs `norm_windows_shell.py:247`), removes Norm's 21s blocking heal join (`norm_desktop.py:171`), prevents Norm/FSNE loopback AUMID collision, adds deterministic launcher focus, and closes the Tailscale Quit exposure. Extra cost: small `/fsne/` prefix routing + desktop-session handshake in `server/app.py` and stdlib `ctypes` named-pipe/Job/window helpers; zero new binaries or packages.
- **Strongest failure mode & smallest falsification experiment:** Proprietary Edge builds could diverge from Chromium's `shell_integration_win.cc` path-in-AUMID formula, `SetForegroundWindow` from short-lived `pythonw.exe` to `msedge.exe` could hit Windows foreground-lock limits, or non-default Edge profiles could still drift on browser updates. **Falsification test (15 min on Windows 10/11):** Launch two `--app=` windows simultaneously (`http://127.0.0.1:8791/` and `http://127.0.0.1:8770/fsne/#desktop-code=test`) in default Edge, read both HWNDs' `PKEY_AppUserModel_ID` via `SHGetPropertyStoreForWindow`, pin both Desktop `.lnk`s, verify two distinct taskbar groups, test `SetForegroundWindow` from a second `pythonw.exe` process, and test close/reopen/Quit/pin-relaunch.

### Candidate B (Rank #2 — Escalation Path): Minimal Owned WebView2 Host (C++ `FSNE.exe` OR Separate `pythonw.exe` + `ctypes` WebView2)

- **Exact lifecycle chain:** `.lnk` targets `FSNE.exe` (or separate `pythonw.exe` WebView2 host with host-process AUMID + `RelaunchCommand`/`RelaunchIconResource`) with app-owned explicit `AppUserModelID = "FSNE.Tool.Desktop"`. Controller holds singleton mutex + spawns hidden `python.exe` inside a Job Object + hosts Evergreen WebView2 at `http://127.0.0.1:8770/`. `×` hides (or idle-closes) WebView2 while backend survives; reopen focuses/recreates HWND; Quit sends IPC over private pipe, cancels/drains backend, and exits; pin after Quit relaunches controller + backend; completely immune to Norm AUMID collisions.
- **Improvements over Candidate A & cost:** Zero dependence on Chromium's internal `--app=` AUMID conventions or Edge policies; supports pinning from the running taskbar button, optional tray icon, and `IFileOpenDialog` HWND parenting. **Cost:** Adds either a C++ Windows build/signing/SmartScreen/update-lock surface (`FSNE.exe`) or fragile raw Python `ctypes` async COM callbacks + `WebView2Loader.dll` + a second persistent Python process, plus Windows verification of FSNE's 6 `Blob` CSV exports in WebView2.
- **Strongest failure mode & smallest falsification experiment:** Maintenance/signing friction outweighs benefits if Candidate A passes Windows validation; for `ctypes` WebView2, COM refcount/STA bugs or `pythonw.exe` branding leaks. **Falsification test:** Run Candidate A's 15-minute Windows test first; escalate to Candidate B's spike *only* if Candidate A fails grouping/coexistence or the user explicitly opts into tray/open-window-pinning/retained-DOM extras.

### Candidate C (Rank #3 — Rejected): Dedicated `--user-data-dir` Edge `--app=` Profile

- **Mechanism:** Same as Candidate A, adding `--user-data-dir="%LOCALAPPDATA%\FSNE\EdgeProfile"` + `--profile-directory=Default` so Chromium's `GetProfileIdFromPath` (`shell_integration_win.cc:78-109`) produces a deterministic profile suffix (`FSNEProfile.Default`), aiming to eliminate multi-profile AUMID drift and isolate browser state.
- **Why rejected:** Upstream `shell_integration_win.cc:138` (`policy::path_parser::CheckUserDataDirPolicy`) overrides `--user-data-dir` under enterprise Group Policy; spawns a separate Edge browser/GPU/utility process tree instead of reusing the user's running Edge process (`[Proven Platform Mechanism]`, memory unmeasured); adds profile disk state and Edge First-Run prompts. Candidate A's `/fsne/` path achieves Norm coexistence without `--user-data-dir`.

### Candidate D (Rank #4 — Rejected): `http://fsne.localhost:8770/` (RFC 6761 Subdomain)

- **Mechanism:** Uses `fsne.localhost` so `GenerateApplicationNameFromURL` produces `fsne.localhost_/` and gives a separate browser origin from `127.0.0.1`.
- **Why rejected:** Documented Windows DNS suffix devolution and corporate PAC `dnsResolve()`/`isResolvable()` scripts can leak or stall `*.localhost` resolution in enterprise networks, whereas `127.0.0.1` bypasses DNS and triggers Chromium's built-in loopback proxy bypass. `/fsne/` on `127.0.0.1` gives equivalent AUMID separation with zero DNS/PAC exposure.

---

## 4. Ranked Recommendation & Strongest Opposing Case

| Rank | Strategy | Classification | Adopt When |
| --- | --- | --- | --- |
| **1** | **Candidate A:** Split stdlib `fsne_launch.py` + single hidden `python.exe` (self-owned Worker Job Object) + `/fsne/` Edge `--app=` + AUMID focus + fragment-code/named-pipe Quit | **Better implementation of Norm's architecture** | **Default first step:** validate on Windows 10/11 in a 15-minute check before writing any C++/COM WebView2 code. |
| **2** | **Candidate B:** Minimal C++ `FSNE.exe` (or separate `pythonw`+`ctypes`) WebView2 host | **Different architecture** | Escalate **only** if Candidate A fails Windows grouping/coexistence/policy tests, or if the user later explicitly wants a tray icon, open-window pinning, or retained hidden DOM. |
| **3** | **Candidate C:** Edge `--app=` with `--user-data-dir` | Variant of Norm | Only if default-profile enterprise Edge extensions break FSNE UI and `UserDataDir` policy permits overrides. |
| **4** | **Candidate D:** `fsne.localhost` | Rejected | Not recommended (enterprise DNS/PAC risk without benefit over `/fsne/`). |

### Strongest Opposing Case (Against Candidate A, For Candidate B)
Candidate A still depends on **an undocumented Chromium/Edge internal convention** (`<BaseAppId>.<host>_<path>[.<ProfileId>]` in `shell_integration_win.cc`) and on **users following the prescribed Desktop/Start pinning path** rather than right-clicking the running taskbar button. If a future Edge update changes `--app=` AUMID formatting, or if non-technical users repeatedly pin the open Edge window (creating dead URL shortcuts after Quit), or if `SetForegroundWindow` across `pythonw.exe` → `msedge.exe` hits Windows foreground-lock restrictions (`AllowSetForegroundWindow` quirks), Candidate A accumulates brittle shell workarounds—whereas Candidate B owns its HWND and AUMID directly. That is a real risk, **not** an upfront disqualification: testing Candidate A first on Windows takes minutes and falsifies those exact points cheaply before committing to C++/signing or raw WebView2 COM maintenance.

---

## 5. Primary Official Sources (Independently Retrieved 2026-11-29)

1. **Chromium Upstream — `web_app_helpers.cc` (`GenerateApplicationNameFromURL`):**  
   <https://raw.githubusercontent.com/chromium/chromium/main/chrome/browser/web_applications/web_app_helpers.cc> *(L31–33: `base::StrCat({url.host(), "_", url.path()})`, omitting port and fragment.)*
2. **Chromium Upstream — `shell_integration_win.cc` (`GetProfileIdFromPath`, `GetAppUserModelIdImpl`, `GetExpectedAppId`):**  
   <https://raw.githubusercontent.com/chromium/chromium/main/chrome/browser/shell_integration_win.cc> *(L78–170: `--app` AUMID assembly, `CheckUserDataDirPolicy` override.)*
3. **Chromium Upstream — `browser_window_property_manager_win.cc` & `ui/base/win/shell.cc`:**  
   <https://raw.githubusercontent.com/chromium/chromium/main/chrome/browser/ui/views/frame/browser_window_property_manager_win.cc> *(L52–129)*  
   <https://raw.githubusercontent.com/chromium/chromium/main/ui/base/win/shell.cc> *(L123–179: `SetAppDetailsForWindow` writes AUMID + relaunch details onto Chromium HWNDs.)*
4. **Chromium Upstream — `chrome_switches.h` (`kApp`, `kFocus`):**  
   <https://raw.githubusercontent.com/chromium/chromium/main/chrome/common/chrome_switches.h> *(L89, L579–586; note Edge support for `--focus` is unverified, so Win32 AUMID lookup is preferred.)*
5. **Microsoft Learn — Win32 Job Objects, `SO_EXCLUSIVEADDRUSE`, Process Creation Flags, `SHGetPropertyStoreForWindow`, AppUserModelIDs:**  
   <https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects>  
   <https://learn.microsoft.com/en-us/windows/win32/winsock/using-so-reuseaddr-and-so-exclusiveaddruse>  
   <https://learn.microsoft.com/en-us/windows/win32/procthread/process-creation-flags>  
   <https://learn.microsoft.com/en-us/windows/win32/shell/appids>
6. **Codebase References (Read-Only):**  
   - FSNE: `start.py:29-109`, `server/app.py:3-4,201-212,466-467`, `server/runs.py:173-216,609`, `server/action_plans.py:126-136,219-289`, `ui/onboarding.js:31-32,586`, `ui/template.html:2063,3909`, `ui/storage.js:6-9`, `update.bat:12-14,95`.  
   - Norm (`7aa1f2210a29dc252b3a0b37c4066b165b1549f5`): `norm_desktop.py:17-198`, `norm_windows_shell.py:150-285`, `norm_web.py:38-64,181-183,458,505-526,1462,1700-1718,1839-1845,2065-2182`, `GATES.md:26-41`.

---

## 6. Follow-Up Critique (After Reading Parent & Opus Reports + Fresh Upstream Checks)

*Initial Sections 1–5 above are preserved unchanged. This section records calibrations to my initial claims and substantive disagreements with `better-launcher-parent.md` and `better-launcher-opus.md`, backed by fresh Chromium upstream checks on 2026-11-29.*

### 6.1 Calibrations to My Initial Report
1. **Window matching & foreground focus (`§3 Candidate A`):** Matching `Chrome_WidgetWin_1` by AUMID substring (`127.0.0.1_/fsne/`) is **not** sufficient for unique identification across browser profiles or apps, and `SetForegroundWindow` is **best-effort**, not deterministic (Microsoft's `SetForegroundWindow` docs confirm Windows can deny foreground activation even when eligibility conditions appear satisfied). **Correction:** Validate the **exact observed product/browser/profile AUMID** plus HWND existence and browser executable/PID, treat focus as best-effort (falling back to taskbar attention or opening a window), and never describe focus as deterministic.
2. **Simplifying local Quit authorization (`§2.3` & `§3`):** My initial `#desktop-code` → `POST /desktop-session` → `HttpOnly; SameSite=Strict` cookie + CSRF header design adds unnecessary cookie/session machinery. **Simpler options compared:**
   - *Simplest unambiguous local boundary (aligns with Parent §4):* Same-user-SID named pipe used by `fsne_launch.py --quit` (Start Menu shortcut + `update.bat`)—no HTTP Quit route or browser cookies at all.
   - *If an in-page Quit button is desired:* Never embed a local Quit token automatically in generic rendered HTML (which also reaches Tailscale proxy viewers). Instead, pass a per-session desktop-only capability from the launcher (e.g., fragment stripped immediately via `history.replaceState` into memory and sent in a custom request header with exact `Host`/`Origin`/`application/json`), explicitly documenting residual bearer-credential / extension / history exposure rather than building cookie-exchange machinery.
3. **`fsne.localhost` rejection (`§3 Candidate D`):** My enterprise DNS/PAC rejection relied on secondary summaries rather than inspecting Chromium's actual `HostResolver` / WinHTTP PAC code path. **Correction:** Label enterprise DNS/PAC friction as an **unverified risk**; the clean primary reason to prefer `/fsne/` on `127.0.0.1` is simply that it **preserves FSNE's existing `127.0.0.1:8770` origin and `localStorage`** without adding hostname resolution complexity.
4. **Native WebView2 policy dependence (`§3 Candidate B`):** Native Evergreen WebView2 is subject to its **own** enterprise runtime/update policies—it does not have "zero policy dependence."
5. **Running-window pin warning & Chromium `--focus` verified upstream (retrieved 2026-11-29):**
   - *Running-window pin (`browser_window_property_manager_win.cc:95-114`):* Independently verified that for plain `TYPE_APP` URL windows (no installed extension), Chromium leaves `icon_path`, `command_line_string`, and `pinned_name` **empty** and writes only `PKEY_AppUserModel_ID`. Combined with Microsoft's `appids` docs, a matching Desktop/Start shortcut *plausibly* supplies relaunch metadata when pinning the open window—so Norm's README warning is **not definitive** until tested on Windows.
   - *`--focus` switch (`startup_browser_creator.cc:632-665`, `focus/match_candidate.cc:56-72,155-160`):* Independently verified that `MaybeHandleFocusRequest` runs only in an already-running browser process (`IsProcessStartup::kNo`), returns early without launching if no match is found and `command_line.GetArgs().empty()`, and for `TYPE_APP` calls `MatchAppByManifestId` via `AsWebAppBrowserController()`—matching **installed WebApps**, not plain `--app=<url>` windows. Therefore `--focus` cannot be assumed to focus plain `--app=` windows, and downstream Edge behavior is untested.

### 6.2 Strongest Disagreements With Opus (`better-launcher-opus.md`)
1. **Self-assigned Job Object (`opus §6`) vs. Child-only Job Object (`parent §3`, `neon §2`):** Opus assigns `python.exe` to its own `KILL_ON_JOB_CLOSE` Job Object before spawning children. If the backend itself is inside that Job, it **cannot call `TerminateJobObject`** to sweep hung calculation/rebuild children during graceful Cancel-and-Quit without terminating itself before flushing `meta.json`, removing markers, or completing shutdown logs! Keeping the backend **outside** the Job (holding the sole non-inheritable handle while assigning only child `python.exe`/`git`/`uv` processes via suspended `CreateProcessW`) still guarantees kernel cleanup on backend crash *and* allows orderly `TerminateJobObject` during Quit.
2. **Exact window title `"FSNE"` breaks in real use (`opus §3.1 #4`):** Opus matches *"a window titled exactly 'FSNE'"*. In `ui/onboarding.js:586`, FSNE dynamically sets `document.title` to `'Running · FSNE'` or `'Done · FSNE'` whenever a run is active or any completed run exists—so an exact `"FSNE"` title matcher will miss almost every active FSNE window! Matching on the exact observed browser/profile AUMID + executable/PID avoids title brittleness.
3. **HTML-embedded Quit token leaks under FSNE's Tailscale proxy (`opus §3.1 #8, §6`):** Opus embeds a Quit token in rendered HTML when in desktop mode. Because FSNE's documented `preview --proxy 8770 fsne-ui` (`README.md:88`, `server/app.py:3-4`) proxies the running local server, a desktop-started FSNE server shared over Tailscale would serve that HTML-embedded token to remote tailnet viewers. Never emit a Quit token in generic rendered HTML.
4. **External HWND AUMID/relaunch tagging (`opus Candidate C`):** Worth at most a narrowly bounded Windows experiment, not a relied-upon mechanism—`browser_window_property_manager_win.cc:127-129` re-applies Chromium's own properties on `OnProfileIconVersionChange`, Microsoft does not support cross-process HWND property-store lifecycle management (`VT_EMPTY` cleanup belongs to the window owner), and Edge downstream behavior is untested.

### 6.3 Strongest Disagreements With Parent (`better-launcher-parent.md`)
1. **Cold launch continuing inside the `pythonw.exe` entry process (`parent §2`):** If the Desktop/Start shortcut invokes `pythonw.exe` (to prevent a console flash) and cold launch *continues inside that same process*, the persistent server runs as `pythonw.exe`—forcing `sys.executable` overrides for child workers (`server/runs.py:609`, `server/action_plans.py:219`) and `uv --python` (`start.py:76`) plus `None`-stream wrapping. Having short-lived `pythonw.exe` spawn hidden `runtime\windows-x64\python.exe` (`CREATE_NO_WINDOW`, redirected log handles) and exit immediately still leaves **exactly one resident Python process** while keeping the backend cleanly on `python.exe`.
2. **Installed PWA + launcher as strongest opposing case (`parent §5`):** Installed PWAs add profile-coupled registration, manifest lifecycle, and browser-generated shortcut conflicts with no mandatory requirement gain unless `/fsne/` plain `--app=` fails its Windows grouping/coexistence check. Keep plain `/fsne/` `--app=` ahead of PWA installation (and keep a minimal WebView2 host as the escalation path if browser policies or Edge updates break `--app=`).

### 6.4 Additional Primary Sources Verified (2026-11-29)
- **Chromium `startup_browser_creator.cc` (`MaybeHandleFocusRequest`):** <https://raw.githubusercontent.com/chromium/chromium/main/chrome/browser/ui/startup/startup_browser_creator.cc> *(L632–665)*
- **Chromium `focus/match_candidate.cc` (`MatchAppByManifestId` / `AsWebAppBrowserController`):** <https://chromium.googlesource.com/chromium/src/+/refs/heads/main/chrome/browser/ui/startup/focus/match_candidate.cc> *(L56–72, L155–160)*
- **Chromium `browser_window_property_manager_win.cc` (empty relaunch props on plain `TYPE_APP`):** <https://raw.githubusercontent.com/chromium/chromium/main/chrome/browser/ui/views/frame/browser_window_property_manager_win.cc> *(L95–114)*
- **Microsoft Learn — `SetForegroundWindow` (activation denial conditions):** <https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setforegroundwindow>

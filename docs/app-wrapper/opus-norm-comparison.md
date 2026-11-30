# Opus: Norm launcher vs FSNE wrapper proposal

Reviewer: Opus. Date: 2026-11-29. I studied the Norm reference read-only at `/home/acer_vps/GitHub/norm-tool-release`, commit `7aa1f2210a29dc252b3a0b37c4066b165b1549f5` (verified with `git rev-parse HEAD`). I did not run, install or modify anything there.

The FSNE side is this worktree's [proposal.md](proposal.md), [review-synthesis.md](review-synthesis.md) and my earlier [opus-review.md](opus-review.md).

I ran no Windows test and took no measurements. Norm's own native-Windows evidence is quoted from its `GATES.md` and labelled as such.

---

## 1. Verdict (revised)

**I no longer recommend building a WebView2 controller first. Norm's implemented pattern meets every requirement the user actually stated, with less new code, and it already has native Windows evidence.**

The pattern:

1. Real Desktop and Start shortcuts target the checkout's `pythonw.exe`.
2. Launching a shortcut either reuses a verified running server or starts a hidden one.
3. The page opens in an Edge app window (Chrome app window, then the default browser, as fallbacks).
4. The shortcuts' AppUserModelID (AUMID) is healed to match the browser window's actual ID.
5. Closing the window leaves the server running.
6. Quit is an authenticated HTTP request with admission control and draining.

The FSNE proposal adds a tray, hide-and-retain, persistent DOM state, a pin made from the running window, and Task Manager branding. These are **interface extras the user never asked for**. They do not justify a new binary, toolchain, signing decision or hand-written WebView2 COM layer before a cheaper design has been tried.

**I agree with t19y's current position:** run a Norm-style feasibility test for FSNE first. FSNE's own lifecycle hardening (exclusive bind, singleton and storage lease before `Store()`, job containment, cancel-and-quit, upload lock fix) is independent of the shell and goes with either one. Keep the native WebView2 controller as the fallback if the identity, coexistence or reopen tests fail.

**Where I still disagree with simply copying Norm:** FSNE's process model differs from Norm's in ways that matter.
- FSNE runs its calculation pipeline as subprocesses lasting up to an hour; in Norm, calculation runs in a thread inside the server process.
- FSNE is also reached over a tailnet proxy.
- Two Norm gaps visible in its code would be serious for FSNE: N1 and N2 in §4.

So "Norm-style" must mean the Norm launcher plus FSNE's backend hardening, not Norm's code as-is.

---

## 2. How Norm actually works (source-traced)

| Behaviour | Evidence |
|---|---|
| **Shortcut target.** `.venv\Scripts\pythonw.exe "<repo>\norm_web.py" --app-window --port 8791`, with the checkout as working directory and the bundled favicon as icon. Its AUMID defaults to `MSEdge.127.0.0.1_/`. | `norm_desktop.py:17,31-37` |
| **Shortcuts written via COM.** `IShellLinkW` plus `IPropertyStore` (`System.AppUserModel.ID` = PKEY fmtid `9F4C2855…`, pid 5), placed in the Known Folders Desktop and Programs, so OneDrive redirection is respected. | `norm_windows_shell.py:46,119-171,150-154` |
| **Shortcut install is part of visible setup.** `start_norm_web_gui.bat` runs `uv sync --frozen` with output visible, then `--install-shortcut`, then a terminal server. It prints "Right-click the Norm desktop icon to Pin to taskbar. Do not pin the open window." | `start_norm_web_gui.bat:16-37` |
| **Reuse or start**, serialized under `.norm-web-startup.lock` (`msvcrt.locking`, 120 s wait, file kept). | `norm_desktop.py:40-82`; `norm_web.py:2122-2139` |
| The lock covers the check-then-start step and is released after the marker is published, before `serve_forever`. | |
| **"Server running" means all of the following:** <br>• a marker exists with schema-checked pid, repository and port; <br>• the pid is alive (via a Windows liveness probe that needs no terminate rights); <br>• a GET to `/api/progress` returns the exact JSON shape, sent with an exact loopback Host header and no redirects or proxies. | `norm_desktop.py:85-122`; `norm_monthly.py:437-481`; `norm_web.py:2050-2062` |
| **Pin relaunch after Quit works.** The pin is a copy of the Desktop shortcut. Windows copies it into `User Pinned\TaskBar`, which Norm's healing code also scans. The pin's target stays `pythonw.exe … --app-window`, so clicking it after Quit starts Python again. | `norm_windows_shell.py:270-276`; README `73-79` |
| **Pin grouping.** The shortcut's AUMID is set to the browser window's AUMID. On each launch, a daemon thread reads the actual AUMID of the visible window titled "Norm — Monthly planning" via `SHGetPropertyStoreForWindow`. It accepts only `MSEdge.`/`Chrome.` prefixes and prefers windows that were not already open. If the ID differs, it rewrites the Desktop, Start and pinned `Norm*.lnk` files, but **only those whose target resolves to this checkout's pythonw**. It polls for up to 80 × 0.25 s. | `norm_windows_shell.py:174-205,208-285` |
| **Why `127.0.0.1_/`.** Chromium names a URL app window `host + "_" + path` and **omits the port**: `GenerateApplicationNameFromURL` (chromium `chrome/browser/web_applications/web_app_helpers.cc`, fetched 2026-11-29). The `MSEdge.` prefix and the profile suffix are browser internals, not a Microsoft-documented contract; that is why Norm heals from the observed window instead of trusting the constant. | Chromium source; `test_norm_windows_shell.py:30-47` (profile and Chrome variants are mocked) |
| **Browser launch.** Edge, then Chrome, via `--app=URL` with `CREATE_NO_WINDOW`. If the process exits non-zero within 250 ms, Norm tries the next browser. Otherwise it treats the launch as successful and never tracks browser lifetime. Last fallback is `webbrowser.open`. | `norm_desktop.py:125-174` |
| **Close vs Quit.** Closing the window affects nothing. Quit is `POST /api/quit`, checked against a per-process `secrets.token_urlsafe(32)` token injected into the page, an exact Host (421 on mismatch), the Origin, a JSON Content-Type and body limits. | `norm_web.py:1462,1614-1640,2080`; ADR 0012 addendum `docs/adr/0012…:86-114` |
| **Quit sequence.** Quit refuses while the worker is active and offers "Interrupt and quit". Interrupt is cooperative and stops at a durable boundary. Otherwise Quit closes admission, waits for in-flight mutations to finish, replies 202, and calls `server.shutdown()` from a separate thread. Session stop is logged and the marker is removed only if its pid matches this process. | `norm_web.py:505-528,1700-1718,1839-1845,2167-2181` |
| **Running under pythonw.** stdout and stderr are teed into a diagnostic log even when the streams are `None`. Startup errors are shown in a `MessageBox`. | `norm_web.py:60-62,2143-2163`; `norm_desktop.py:189-198`; `tests/test_norm_desktop.py:222-247` |
| **Data mutation lock.** Each operation takes `.operation.lock` (an `O_EXCL` file holding a PID, with stale-PID cleanup). It is not a lease held for the server's lifetime. | `norm_monthly.py:484-510` |
| **Updater.** Refuses while the console is running and tells the user to Quit; refreshes shortcuts after an update. | README `290-305` |
| **Processes.** Calculation runs on a worker thread inside the server. The only subprocesses are `git`, plus Marimo explorers, which ADR 0012 deliberately lets survive Quit (since retired by ADR 0031). | `norm_web.py:463-501`; ADR 0012:109 |

### Evidence types: code, mocked tests and real Windows runs

- **Code-level tests on Linux:**
  - Startup-lock serialization across real processes (`test_norm_desktop.py:123`).
  - Marker and probe rules (`:22-68`).
  - Browser fallback (`:144-208`).
  - Quit protection, refusal during calculation, draining, and shutdown on a separate thread (`test_norm_web_quit.py`).
  - Security: Host, token, Origin, Content-Type (`test_norm_web_security.py`).
- **Mocked tests:** shortcut writes and healing (`test_norm_windows_shell.py:11-47`, `nullcontext`, patched `_call`/`_known_folder`). One native round-trip test of `.lnk` save, load and ID refresh exists but is skipped off Windows (`:57-66`).
- **Real Windows, per Norm's GATES.md only** (I did not reproduce it). G6, on Windows 10 22H2 with Edge 158, records:
  - COM readback of the Desktop and Start links, including `MSEdge.127.0.0.1_/`;
  - a manual pin of the Desktop shortcut, launch from the pin, and **one taskbar group**;
  - a chromeless titled window with a pythonw server;
  - two immediate launches producing one server and **two app windows**;
  - close and reopen keeping the same server PID;
  - Quit leaving no process, no marker and a free port;
  - the updater refusing to run while the server runs.

  G8 repeats the setup batch, shortcut readback and Quit natively. G9's fixes were **not** re-run on Windows.
- **Not natively evidenced:**
  - Windows 11;
  - healing with non-default Edge profiles or Chrome (mocked only);
  - grouping after a browser update;
  - in-progress calculation under the desktop path (G6: "Native in-progress calculation … use Linux unit/Playwright coverage");
  - any memory or startup measurement.

---

## 3. Norm strengths that FSNE's proposal has not matched (implemented beats specified)

1. **Pinning that survives Quit, using a documented mechanism:** a shortcut carrying an explicit AUMID is what the taskbar pins and relaunches [MS: Application User Model IDs, "Where to Assign"]. Healing is limited to links targeting this checkout. This answers the "pin opens a dead URL after Quit" objection for the prescribed route. I withdraw that objection as a criticism of Norm's path; it applies only to pinning the running window, which Norm's README forbids.
2. **No new trust class:** no new executable, compiler, signing or WebView2 loader. The only new code is Python plus shell COM calls of the kind FSNE already makes in `server/storage.py`.
3. **Implemented reuse protocol:** startup lock, then marker, then pid liveness, then a shape-checked exact-Host probe. This is tested, and the probe is cheap by design (G9: the cold workspace scan was removed from readiness).
4. **Authenticated HTTP Quit:** token, exact Host, Origin and Content-Type, with admission, draining and an interrupt path that is not blocked by other POSTs (`test_norm_web_quit.py:71-106`). My earlier statement that there should be "no HTTP control route at all" was too strong. With a per-process token and an exact-Host check, an HTTP Quit is defensible for a loopback-only server.
5. **Honest Quit semantics:** Quit refuses during calculation, cooperative interrupt is offered, and no hard kill is presented as safe.
6. **Visible first-run and repair path** (the setup batch file), with a quiet daily path that falls back to a MessageBox. This sidesteps "a hidden process has no progress UI" without adding a splash window.
7. **Browser profile continuity:** no separate profile is created, so origin-scoped `localStorage` is kept in the user's browser. A new WebView2 user data folder would start empty (my earlier review flagged that preference loss).
8. **Real native evidence of grouping, pin relaunch, close/reopen with the server kept, and Quit cleanup** on one Windows 10 configuration. FSNE's proposal has none of these yet.

---

## 4. Concrete gaps observed in Norm's code (not just theoretical Windows risks)

| # | Gap | Evidence | Relevance to FSNE |
|---|---|---|---|
| N1 | **The terminal launch path skips the lock and the reuse check.** Only `--app-window` takes the startup lock and checks the marker. The `.bat` path binds straight away, and Norm's `ConsoleHTTPServer` inherits CPython `HTTPServer.allow_reuse_address = 1`, which sets `SO_REUSEADDR` before bind (`socketserver.TCPServer.server_bind`). On Windows that allows a same-user second bind of a port already in use [MS: Using SO_REUSEADDR and SO_EXCLUSIVEADDRUSE]. The README only says to close an earlier terminal console first. Per-operation `.operation.lock` limits damage to mutations. | `norm_web.py:2065,2124-2131`; README `89` | FSNE has the same `allow_reuse_address` problem and **no** operation lock, and `Store()` rewrites run state at construction. FSNE must bind exclusively and take the lease before `Store()` on **every** entry path. |
| N2 | **Probable console flash during calculation.** `norm_artifact_package._software_state` runs `git rev-parse` and `git status` with no `creationflags`. It is called from `write_candidate_artifact_package` during calculation. Under pythonw (no console), a console child is likely to get a new console [MS: Creation of a Console; Process Creation Flags]. `release_identity.py:24-30` *does* pass `CREATE_NO_WINDOW` and explains why, so the discipline exists but is applied per call site. Not tested natively (see §2). | `norm_artifact_package.py:318-335,601` | FSNE has many more console-child sites (`runs.py:609`, `action_plans.py:126-135,219`, `start.py:60,72`). Use one shared helper, plus a native no-flash test. |
| N3 | **No ownership of descendant processes.** Norm doesn't need it: calculation is in-process. | — | FSNE does need it. Pipeline steps last up to an hour, and rebuilds run subprocesses inside request threads. A pythonw backend that crashes today orphans them. |
| N4 | **Desktop/Start relaunch always opens another browser window; there is no path to focus the existing one.** A normal click on an *already grouped* pinned button activates the existing window without rerunning the launcher (standard taskbar behaviour), so this applies to Desktop/Start icons, new-instance clicks, or a pin that isn't grouped. | `norm_desktop.py:143-172`; GATES G6 "two app windows" | Cheap fix: `norm_windows()` already enumerates the windows. The launcher process just received the user's click, so it can try `SetForegroundWindow` on an existing match before spawning (needs a native test). |
| N5 | **Each relaunch imports the full Norm stack** (polars and the rest) before it learns a server is already running. `norm_desktop` itself is dependency-free, but `norm_web` imports everything first. | `norm_web.py:36-58,2122-2129` | For FSNE, run the reuse check in a stdlib-only entry point (`start.py` before the `server` import). The cost is unmeasured. |
| N6 | **The AUMID is browser-derived and port-agnostic.** Any other loopback app opened as an Edge `--app=http://127.0.0.1:<any port>/` in the same profile computes the same `MSEdge.127.0.0.1_/` (Chromium source above). Grouping and pin selection could then mix Norm and FSNE. This is source-based reasoning, not a reproduction. | `norm_desktop.py:17`; Chromium `GenerateApplicationNameFromURL` | **FSNE must not reuse `/`.** Launch `--app=http://127.0.0.1:8770/fsne/`, giving app name `127.0.0.1_/fsne/`. The server must then accept that prefix; the frontend already uses page-relative URLs (`server/app.py:3-4`). Changing only the path leaves the origin, and so `localStorage`, unchanged. Whether Chromium keeps the launch-URL app name after in-app navigation needs a native test. |
| N7 | **Healing is best-effort.** <br>• It relies on an exact window title. <br>• It polls for up to about 20 s, inside the region where the reuse path still holds the startup lock (`open_app` → `join(timeout=21)`). <br>• It writes `.lnk` files inside the shell-managed `User Pinned` folder. <br>• After a browser update, the documented recovery is "quit, unpin, re-pin". | `norm_desktop.py:171`; `norm_web.py:2126-2128`; README `78-79` | Accept for v1 with native tests on Windows 10 **and** 11, Edge default and secondary profile, and Chrome fallback. Do the healing after releasing the startup lock. |
| N8 | **Quit drain has no time limit.** `wait_for(lambda: mutations_in_flight == 0)` has no timeout, and the handler sets no socket timeout, so a stalled upload holds Quit. | `norm_web.py:505-518` | FSNE: bound the drain, show what is blocking, and offer an explicit Force Quit. |
| N9 | **Pinning the running window gives an Edge pin** (Norm's README says so), which will not restart Python after Quit. This is a user trap, not a failure of the prescribed route. | README `73-74` | Keep Norm's instruction. Optionally detect a broken pin while healing and warn. |
| N10 | **Depends on the user's browser:** shared profile, extensions and enterprise Edge policies. With neither Edge nor Chrome installed, the fallback is a default-browser tab with no app identity. | `norm_desktop.py:143-174` | Native test needed on managed images. This is the strongest trigger for the WebView2 fallback. |

---

## 5. FSNE proposal: real advantages and real costs

**Advantages that are not just extras:**
- An explicit, product-owned AUMID set on the process, window and `.lnk` through documented APIs. There is no dependence on Chromium's naming scheme and no healing that writes into pinned shortcuts.
- Either pin route works.
- The app is independent of the user's browser presence, profile, extensions and policies.
- A single window with a focus path.
- Owner-correct folder picker and download handling.
- With the C++ option, Task Manager shows "FSNE".

**Extras the user has not asked for:** tray, hide-and-retain, `TrySuspend`/memory tiers, persistent DOM, pinning the running window.

**Costs:**
- A new binary and toolchain plus a signing and policy decision (C++), or hand-written asynchronous WebView2 COM bindings (ctypes).
- A second long-lived process.
- A separate WebView2 browser-process group that cannot share an already-running Edge (unmeasured either way).
- A new user data folder, so a one-time loss of preferences.
- All of it untested.

**Not WebView2 advantages:** job containment, storage leases, admission/draining, exclusive bind, upload lock fix. Each of these goes equally well with a Norm-style browser shell.

---

## 6. Recommended FSNE design: Norm launcher plus FSNE hardening

1. **Entry.** Desktop and Start `.lnk` → `runtime\windows-x64\pythonw.exe -B start.py --desktop`, created through COM with an explicit AUMID, using the Known Folders for Desktop and Programs. Installed from the visible `start-fsne.bat`, which keeps showing dependency progress, as Norm does.
2. **Stdlib-only fast path** in `start.py`, before any heavy import:
   - take the startup lock;
   - check the marker, pid and exact-Host probe;
   - if a server is running, focus the existing app window or open one;
   - if the `.deps-stamp` doesn't match, show a MessageBox telling the user to run `start-fsne.bat`.
3. **Backend.**
   - `pythonw` cannot show console output, so give every console child one shared `CREATE_NO_WINDOW` + `stdin=DEVNULL` helper with no breakaway. Run a native no-flash test.
   - **Self-contained process tree without a separate controller:** as the very first action, before any child is spawned, the backend creates a job with `KILL_ON_JOB_CLOSE`, holds its only non-inheritable handle, and assigns itself to it. Children inherit the job. A backend crash or exit closes the handle and kills the children [MS: Job Objects; AssignProcessToJobObject; Nested Jobs]. There is no launch race because nothing has been spawned yet. *Not validated natively.*
   - Bind exclusively (`SO_EXCLUSIVEADDRUSE`, no reuse), then take the storage lease, then run `Store()` recovery, then publish the marker.
4. **Window.** Edge, then Chrome, via `--app=http://127.0.0.1:8770/fsne/` (gap N6). Use Norm-style AUMID healing on links targeting this checkout, after releasing the lock. Set the window title to a fixed "FSNE" title.
5. **Quit.** Token, exact Host, Origin and Content-Type, enabled **only in desktop mode on a loopback Host**. FSNE is also reached via the tailnet proxy, where Quit must be absent.
   - Admission and draining include the request-thread rebuild and settle operations.
   - Cancel-and-quit for subprocess jobs, after confirmation.
   - A bounded drain, then Force Quit.
   - Fix uploads holding `store.lock` (from my earlier review).
6. **Update.** Refuse while running and tell the user to use **Quit**; refresh the shortcuts afterwards (Norm README `290-305`).

**Native feasibility gates** (FSNE build, real Windows 10 and Windows 11):
- One taskbar group, and launching from the pin after Quit.
- Coexistence with a running Norm: separate groups.
- Desktop-icon relaunch focuses rather than duplicates.
- No console flash during calculation, rebuild, settle (git) and dependency checks.
- A backend crash leaves no orphaned child.
- Duplicate launch from both entry paths leaves run metadata unchanged.
- Quit while idle, while calculating and while uploading.
- Grouping after an Edge update, and with a secondary profile.
- Total memory and startup time, measured against the browser-tab baseline.

## 7. Evidence that would overturn this (switch to the WebView2 controller)

- Grouping or healing fails on Windows 11 or after Edge updates, or the FSNE path-specific AUMID does not keep FSNE and Norm apart.
- Target machines lack Edge and Chrome, or policy or extensions disrupt the app window.
- Users find duplicate windows or the "don't pin the running window" rule unacceptable even with the focus fix.
- The user later requires a tray, hide-and-retain, single-window behaviour or Task Manager branding.
- Self-assignment to the job proves unreliable, so an external owner is needed anyway.
- Measured memory or reopen time favours a dedicated WebView2 host (no such data exists today for either design).

## Sources

- Norm reference at `7aa1f22`: `norm_desktop.py`, `norm_windows_shell.py`, `start_norm_web_gui.bat`, `norm_web.py`, `norm_monthly.py`, `norm_artifact_package.py`, `release_identity.py`, `tests/test_norm_desktop.py`, `tests/test_norm_windows_shell.py`, `tests/test_norm_web_quit.py`, `tests/test_norm_web_security.py`, `README.md`, `docs/operator-runbook.md:36-62`, `docs/adr/0012-local-web-operator-console.md:86-114`, `GATES.md` (G6, G8, G9).
- Chromium `chrome/browser/web_applications/web_app_helpers.cc` — https://raw.githubusercontent.com/chromium/chromium/main/chrome/browser/web_applications/web_app_helpers.cc
- Microsoft: Application User Model IDs — https://learn.microsoft.com/en-us/windows/win32/shell/appids ; Using SO_REUSEADDR and SO_EXCLUSIVEADDRUSE — https://learn.microsoft.com/en-us/windows/win32/winsock/using-so-reuseaddr-and-so-exclusiveaddruse ; Process Creation Flags — https://learn.microsoft.com/en-us/windows/win32/procthread/process-creation-flags ; Creation of a Console — https://learn.microsoft.com/en-us/windows/console/creation-of-a-console ; Job Objects / Nested Jobs / AssignProcessToJobObject — https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects
- CPython `Lib/socketserver.py` (`TCPServer.server_bind`), `Lib/http/server.py` (`HTTPServer.allow_reuse_address = 1`).

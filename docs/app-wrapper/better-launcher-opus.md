# Can FSNE do better than Norm's launcher? (Opus, initial independent report)

Date: 2026-11-29. FSNE revision `8e3404a5`; Norm reference `7aa1f22` (read-only).

I wrote this before reading the parent's or Neon's new opinions. It is architecture only. I ran nothing on Windows and give no speed or memory comparisons.

Evidence labels used below:
- **[doc]** Microsoft or Python documentation
- **[src]** upstream Chromium source or FSNE/Norm source
- **[Norm-native]** Norm's `GATES.md` Windows records, quoted, not reproduced
- **[untested]** a composition nobody has run
- **[spec]** speculation

---

## 1. Decisive conclusion

**I found no better architecture. What I found is a better implementation of the same architecture**, plus one Windows experiment that could remove Norm's most fragile mechanism.

The architecture:

1. A stdlib Python launcher is the target of the Desktop and Start shortcuts.
2. The launcher reuses or starts a hidden server.
3. The UI is an installed browser in app-window mode.
4. Quit is an authenticated HTTP request.

That chain is the least costly topology I found that meets every corrected requirement. Each alternative I examined adds a resident process, a renderer, a toolchain, or a policy-sensitive browser feature, and buys nothing the requirements need.

Two findings change how Norm's design should be adapted:

- **Pinning the running window may already work.** Upstream Chromium gives URL app windows an explicit AUMID but **no relaunch command, icon or display name** [src]. Microsoft says that when a shortcut with a matching AUMID exists, that shortcut's command line, icon and name supply the relaunch information [doc]. So pinning the running app window plausibly pins the launcher shortcut, not Edge. That contradicts Norm's README warning, which has no recorded test behind it. One Windows test settles this.
- **The app can own its taskbar ID instead of copying the browser's.** Microsoft documents that a window's AUMID and relaunch properties can be set at runtime through `SHGetPropertyStoreForWindow`, and that the taskbar regroups immediately [doc]. Doing this **from another process** (the launcher tagging the Edge window) is not documented either way [untested]. If it works, FSNE can use a fixed `FSNE.Desktop` ID on its shortcuts. Norm's healing, its writes into the pinned-shortcut folder, its dependence on browser profile naming, and the port-agnostic collision with Norm all disappear.

---

## 2. Candidates generated

| # | Candidate | Disposition |
|---|---|---|
| A | Norm's chain as-is, plus FSNE's backend hardening | Baseline that is known to work (Windows 10 + Edge [Norm-native]) |
| **B** | **Same chain, better implementation** (fast path, focus the existing window, distinct app URL, healing outside the lock, nonce probe) | **Recommended** |
| **C** | B, plus the launcher writes a product-owned AUMID and relaunch properties onto the browser window; shortcuts get a fixed AUMID; no healing | **Optional experiment.** Adopt only if the cross-process write passes on Windows 10 and 11 |
| D | "Socket activation": an always-running stdlib listener on 8770 starts the full backend on demand and hands over the socket (`socket.share`/`fromshare` [doc]). A plain Edge pin then always works | Rejected. It needs a resident process plus a logon autostart entry. After a reboot without autostart, the pin opens a dead URL. Quit no longer stops everything the user sees as FSNE. Its only gain is pinning from the running window, which is not required and C may provide anyway |
| E | Installed Edge PWA, or a custom `fsne:` protocol handler that starts Python | Rejected. The PWA's own pin relaunches the browser, not Python. Protocol launch is a browser permission prompt and is policy-controlled. The brief rules out asserting this kind of trick |
| F | Native host (WebView2 window in C++ or Python/ctypes) owning identity | Fallback. It removes the browser dependency but adds a renderer process group, a new user data folder and native code (§5) |
| G | Dedicated Edge profile (`--user-data-dir`) for isolation | Rejected. A separate browser process tree, lost `localStorage`, and a profile-dependent AUMID. It isolates extensions but buys nothing the requirements ask for |

---

## 3. Candidate B: the recommended implementation

### 3.1 Chain

1. **Shortcut.** `runtime\windows-x64\pythonw.exe -B start.py --desktop`. Written through COM with an explicit AUMID into the Desktop and Programs Known Folders, from visible `start-fsne.bat` setup. This is Norm's mechanism (`norm_windows_shell.py:157-171`) [src].
2. **Fast path.** The launcher uses only the stdlib. FSNE's `start.py:1-19` already imports only stdlib modules [src]. It:
   - takes a per-user lock (a `Local\` named mutex, or `msvcrt` locking in `%LOCALAPPDATA%\FSNE`, not in a possibly OneDrive-backed Documents folder);
   - reads the marker `{pid, port, nonce, repo}`;
   - probes `GET /desktop/health`, sending the exact Host and no proxy, and requires the nonce to match.

   This improves on Norm in two ways. Norm imports polars and everything else before it learns a server is already running (`norm_web.py:36-58,2122-2129`) [src]. Norm's probe also accepts any server returning the right JSON shape.
3. **Start.** When no server is running and `.deps-stamp` matches, the launcher starts the backend `python.exe` with `CREATE_NO_WINDOW` and exits. When the stamp doesn't match, it shows a MessageBox telling the user to run `start-fsne.bat` (Norm's split between visible setup and quiet daily launch).
4. **Window.** If a window titled exactly "FSNE" with an `MSEdge.`/`Chrome.` AUMID exists, the launcher brings it to the front. The launcher was just started by the user's click, so it should hold foreground rights; this is [untested]. Otherwise it runs `msedge --app=http://127.0.0.1:8770/fsne/`, falling back to Chrome, then to the default browser.
   - Chromium names a URL app `host_path` without the port [src: `web_app_helpers.cc`], so `/fsne/` keeps FSNE's group apart from Norm's `127.0.0.1_/`.
   - The name comes from the launch parameters, so in-app navigation does not change it [src: `create_params().app_name` in `browser_window_property_manager_win.cc`].
   - The origin is unchanged, so `localStorage` survives.
   - The server must accept the `/fsne/` prefix. Page-relative URLs already support prefixes (`server/app.py:3-4`) [src].
5. **Grouping.** Norm-style healing copies the observed window AUMID onto links that target this checkout, but runs **after** releasing the startup lock. Norm holds the lock during a healing wait of up to 21 s (`norm_desktop.py:171`; `norm_web.py:2126-2128`) [src].
6. **X.** Only the browser window closes. The server and any accepted work continue.
7. **Reopen.**
   - A grouped pinned button activates the existing window. This is standard taskbar behaviour; the launcher does not run.
   - Desktop, Start, a new-instance click, or a pin while no window is open runs the launcher (step 2) and focuses the window or opens one.
8. **Quit.** `POST /desktop/quit` requires:
   - a per-process token injected into the page;
   - the exact Host `127.0.0.1:8770`;
   - a matching Origin;
   - a JSON content type.

   This is Norm's protection (`norm_web.py:1614-1640`) [src]. It exists only in desktop mode, never through the tailnet proxy, so a remote viewer cannot stop the server. Then:
   - Admission closes. Queued jobs are cancelled. The user confirms cancel-and-quit for a running subprocess step.
   - In-flight mutations get a bounded drain; Norm's drain is unbounded (`norm_web.py:517`) [src].
   - Then shutdown, and the marker is removed.
9. **Pin after Quit.** The pin is a copy of the launcher shortcut (Norm README `73-79`, [Norm-native] G6), so step 3 starts Python again.
10. **Duplicate launch.**
    - Launches from shortcuts serialize on the lock.
    - Terminal and CLI starts take the same storage lease and an exclusive bind (`SO_EXCLUSIVEADDRUSE`, with no `allow_reuse_address`) before `Store()`.
    - This closes Norm's terminal-path gap (`norm_web.py:2124-2131`, CPython `HTTPServer.allow_reuse_address = 1`) [src][doc].
11. **Running-window pin.** Possibly correct already (§1); test it.

### 3.2 Strongest failure risk and smallest test

**Risk:** healing depends on Chromium-internal naming and an exact window title. Grouping may break after Edge updates, on Windows 11, or with a secondary profile. Norm only has native evidence for default-profile Edge on Windows 10 [Norm-native].

**Smallest test.** On Windows 11 with current Edge, using a 20-line stdlib script:
- create the shortcuts with the observed AUMID;
- launch `--app=http://127.0.0.1:8770/fsne/`;
- pin the **Desktop shortcut**, check that there is one taskbar button, then Quit and click the pin;
- repeat with Norm running, checking for two separate groups;
- repeat with a second Edge profile.

The same test answers the running-window pin question: pin the open window, quit, click.

---

## 4. Candidate C: a product-owned taskbar ID (the architecture-changing experiment)

**Chain change.**
- Shortcuts always carry `FSNE.Desktop`.
- After the window appears, the launcher calls `SHGetPropertyStoreForWindow` on the Edge window and sets:
  1. `RelaunchCommand` (the launcher command line);
  2. `RelaunchDisplayNameResource` ("FSNE");
  3. `RelaunchIconResource`;
  4. then `System.AppUserModel.ID = FSNE.Desktop`.

  This order follows Microsoft: relaunch properties are set before the ID, and the command and display name must be set together [doc].

**What it removes:**
- copying the browser's AUMID;
- writes into `User Pinned\TaskBar`;
- profile and Chrome variants;
- the port and path collision with Norm;
- the "re-pin after a browser update" recovery step.

It would also make pinning the running window explicitly target the launcher.

**Mechanism status:**
- Setting a window's AUMID at runtime and having the taskbar regroup is documented. Microsoft's sample changes window identities live [doc].
- Setting it on **another process's** window is not documented. The only source I found says reading works and setting was untried [Stack Overflow 5141568, not primary].
- In `browser_window_property_manager_win.cc`, Chromium sets the window AUMID at creation, re-applies it on a profile-icon-version change, and clears the store when the window is destroyed [src]. I did not audit other callers. So an external tag should persist for most of the window's lifetime [untested]. Edge's downstream code may differ [spec].

**Failure modes:**
- The cross-process write fails or is blocked (for example by UIPI if integrity levels differ).
- Edge re-applies its own ID.
- A window that Edge restores outside the launcher stays untagged and groups separately. That is cosmetic, and the next launcher run re-tags it.

**Falsifying test:** in the same Windows session, tag a running `--app` window from a separate pythonw process. Then check:
- that the window moves to the `FSNE.Desktop` pin's group;
- that it stays there after 10 minutes and after a page reload;
- that pinning it and clicking the pin after Quit runs the launcher.

**Cost:** about 30 lines of ctypes beyond Norm's existing property-store code (`norm_windows_shell.py:208-226`). No new dependency.

---

## 5. Candidate F (native host): fair comparison

The native host changes the chain to: shortcut → host process → host-owned window with its own AUMID → its own WebView2 → its own Quit.

**Requirements only it delivers:** none of the corrected mandatory list. Its real gains:
- identity that is fully owned and documented;
- no dependency on an installed browser, its profile, extensions or policy;
- single-window control.

**Costs:**
- a renderer process group that cannot share an already-running Edge;
- a new user data folder, so a one-time loss of preferences;
- either hand-written WebView2 COM (ctypes) or a compiled, possibly signed binary;
- a second long-lived process.

**Strongest reason to adopt it:** target machines with no Edge or Chrome, or with policies or extensions that break app windows.

**Falsifying test for B:** run B's script on a managed target image.

Until that test fails, F's costs are unearned.

---

## 6. Least complex FSNE topology

```
Shortcut/pin → pythonw launcher (stdlib, short-lived: lock → marker+nonce probe → focus/open/start)
                       └─ starts python.exe backend (CREATE_NO_WINDOW), exits
python.exe backend: self-owned Job (KILL_ON_JOB_CLOSE, non-inheritable handle, assigned to itself
                    before any child) → exclusive bind → storage lease → Store() recovery → marker
                    → HTTP; children via one no-window helper, no breakaway
Browser app window: presentation only; never owned, never killed
```

- **Rendering:** launcher plus browser. Replaceable by C or F without touching the backend.
- **Shared safety work** is the same under every renderer:
  - the job;
  - the lease;
  - exclusive bind;
  - admission and bounded drain;
  - cancel-and-quit;
  - streaming uploads outside `store.lock`;
  - desktop-only Quit authorisation.
- **Process ownership:** the backend owns its descendants through a job it assigns itself to before spawning anything [doc: Job Objects, AssignProcessToJobObject; untested here]. A backend crash closes the handle and kills its children. No long-lived controller is needed.
- **Lifecycle authorisation:** the page token plus exact Host plus Origin plus content type (Norm's tested pattern), enabled only in desktop mode. The launcher does not need Quit at all. `update.bat` can use the same token via the marker if a CLI quit is wanted; this is optional.

---

## 7. Ranking

1. **B.** Norm's architecture with FSNE's hardening and the implementation fixes above. Proven mechanisms plus Norm's native evidence; the remaining risks are listed with tests.
2. **C.** Adopt inside B only if its falsifying test passes. It is the only candidate that removes a fragile mechanism without adding a process or dependency.
3. **F.** Native host. Fallback if browser presence, policy or identity tests fail on target machines.
4. Rejected: D (resident process, autostart, dead pin after reboot), E (pin relaunches the browser; protocol and policy prompts), G (memory and preference cost for no required gain).

**Strongest opposing case.** Healing and window tagging both act on a browser the app does not control, so any Edge release could change behaviour silently. A native host makes identity the product's own responsibility, using documented APIs and with no title matching. That is a maintenance argument, not a requirements argument. B degrades to a separate taskbar group, which is cosmetic, not to a broken launch: the shortcut still starts Python. And Edge changes can be caught with the 10-minute test above on each Edge channel update.

**Answer:** a better implementation of the same architecture. No better architecture has been demonstrated. C is a candidate improvement that removes Norm's most fragile mechanism, pending one Windows test.

---

## Sources (retrieved 2026-11-29)

- Chromium `chrome/browser/ui/views/frame/browser_window_property_manager_win.cc`, `ui/base/win/shell.cc`, `chrome/browser/shell_integration_win.cc` — https://chromium.googlesource.com/chromium/src/+/main/ (`?format=TEXT`)
- Chromium `chrome/browser/web_applications/web_app_helpers.cc` — https://raw.githubusercontent.com/chromium/chromium/main/chrome/browser/web_applications/web_app_helpers.cc
- Application User Model IDs — https://learn.microsoft.com/en-us/windows/win32/shell/appids
- SHGetPropertyStoreForWindow — https://learn.microsoft.com/en-us/windows/win32/api/shellapi/nf-shellapi-shgetpropertystoreforwindow
- System.AppUserModel.ID — https://learn.microsoft.com/en-us/windows/win32/properties/props-system-appusermodel-id
- System.AppUserModel.RelaunchCommand — https://learn.microsoft.com/en-us/windows/win32/properties/props-system-appusermodel-relaunchcommand
- AppUserModelID Window Property Sample — https://learn.microsoft.com/en-us/windows/win32/shell/samples-appusermodelidwindowproperty
- Using SO_REUSEADDR and SO_EXCLUSIVEADDRUSE — https://learn.microsoft.com/en-us/windows/win32/winsock/using-so-reuseaddr-and-so-exclusiveaddruse
- Job Objects — https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects
- Python `socket.share`/`fromshare` — https://docs.python.org/3/library/socket.html
- Secondary, non-primary: https://stackoverflow.com/questions/5141568/setting-application-user-model-id-of-other-process
- Norm `7aa1f22`: `norm_desktop.py`, `norm_windows_shell.py`, `norm_web.py`, README, `GATES.md` G6/G8. FSNE `8e3404a5`: `start.py`, `server/app.py`.

## Follow-up critiques

### Follow-up 1 (2026-11-29, after reading `better-launcher-parent.md` and t19y's five points)

The initial conclusion above stands unchanged: a better implementation of the same architecture, with no better architecture demonstrated. The points below correct parts of how §3–§6 would be implemented. Where I disagree, I say so.

**1. Window finder: accepted. My exact-title matcher was wrong.**
- `ui/onboarding.js:586` sets the title to `Running · FSNE`, `Done · FSNE` or `FSNE` [src]. §3.1 step 4 would miss the window exactly when work is active.
- A bare `MSEdge.`/`Chrome.` prefix also matches any browser app window.
- Norm's healing uses the same exact title, so the healing step inherits this flaw.

Replacement, which is a best-effort hint, not authority:
- Enumerate visible top-level windows.
- Read each window's `System.AppUserModel.ID` via `SHGetPropertyStoreForWindow`, and accept only an ID whose suffix is the expected `host_path` (`127.0.0.1_/fsne/`), with or without a profile suffix.
- Check that the owning process image is the selected `msedge.exe`/`chrome.exe`.
- After first sighting, record the full observed ID, then require an exact match.

Focusing:
- Restore the window and call `SetForegroundWindow` once.
- Windows may refuse even when the launcher appears eligible [doc: SetForegroundWindow]. On refusal, flash the taskbar button; no input-injection tricks.
- If no window matches, open a new one. One window is preferred, not required.
- An HWND is never used as a kill target or as authorization.

**2. Quit authorization: accepted. A "desktop-mode" boolean is not a boundary.**

If the same server process serves both the desktop window and a proxied route, a token in served HTML reaches every proxied viewer. A proxy can also present a loopback peer and a rewritten Host. So the boundary must be defined by **who can receive the credential**, not by a server mode. Concrete options:

| Boundary | Mechanism | Who can Quit | Cost |
|---|---|---|---|
| (a) Dedicated unproxied listener | A second loopback port only for lifecycle requests, never published | Any local process; a remote viewer only if someone later proxies that port | Weakest. It relies on an operator rule, not a mechanism |
| (b) Launcher-only capability | The backend writes a random capability to the marker in `%LOCALAPPDATA%\FSNE` (user-private). The launcher opens `--app=http://127.0.0.1:8770/fsne/#cap=…`. The page moves it to `sessionStorage` and strips the fragment with `history.replaceState`. HTML never contains it. Quit requires the capability plus exact Host, Origin and JSON content type | The window the launcher opened, and same-user local processes (which can already read the marker) | Small. It is still a bearer secret visible to same-origin script and extensions, and a manually opened window has no Quit button |
| (c) Local IPC | A named pipe restricted to the user, used by a `start.py --quit` Start-menu entry and `update.bat` | Same-user local processes only | Unambiguous, but Quit leaves the page, which in-page Quit wanted to avoid |

Threat model: protect against remote proxy viewers and cross-site requests. Same-user local code is out of scope, because it can already end the process.

Recommendation: (b) for the in-page button plus (c) for scripts. My one disagreement with the parent's preference: the requirement is an explicit Quit in the app, so IPC alone moves Quit out of the UI. Use (b) for that, and keep (c) as the non-browser path.

**3. Job topology: accepted. My self-job is unsafe in current FSNE, and the costs differ by design.**

My self-job assumed that only the external launcher starts the browser. Current FSNE breaks that: `server/__main__.py:4,20` calls `webbrowser.open` from the backend [src]. If Edge is not already running, the new `msedge.exe` becomes the browser's main process inside the job, and Quit or a crash would kill the user's whole browser. Any future `os.startfile` of a report (Excel) would behave the same.

Current owned spawn sites:
- `server/runs.py:609` (`Popen`);
- `server/action_plans.py:126-135` (four `git` `subprocess.run` calls);
- `server/action_plans.py:219` (a Python step);
- `start.py:60,72` (`uv`, which runs before the backend exists).

| | Self-assigned job (mine) | Children-only job (parent) |
|---|---|---|
| Coverage | Automatic for every spawn, including library-internal ones; no window between process creation and assignment | Only spawns routed through the helper. A stray `subprocess` call escapes silently |
| Browser and user-visible launches | Captured unless the job has `BREAKAWAY_OK` and every such launch uses `CREATE_BREAKAWAY_FROM_JOB`. Breakaway is an exception list to maintain, and the backend's `webbrowser.open` must be removed or converted | Naturally outside; nothing to maintain |
| Implementation | About 15 lines: create the job, set limits, assign self | Suspended create, assign, resume for every site. `subprocess.run` with `capture_output`/`timeout` has to become `Popen` plus `communicate`. Resuming needs either a `CreateProcessW` binding that keeps the thread handle, or `Popen(creationflags=CREATE_SUSPENDED)` plus resuming the threads found by a Toolhelp thread snapshot |
| Startup in an outer job | Nested jobs work (Windows 8+) | Same |
| Backend crash | The last handle closes and children die | Same |

Verdict: **children-only is the right default for FSNE**, because the backend legitimately starts processes it must not own. Self-job is acceptable only if the backend is made never to start a non-owned process, a rule that is easy to break later. The children-only job's real cost is one spawn helper, converting all six sites, and a test that fails when a new `subprocess` call bypasses the helper.

**4. Window tagging (C): accepted, with the costs restated.**
- Persistence is unknown. Chromium re-applies its own ID at creation and on profile-icon changes, and I did not audit other callers [src]. Edge downstream is unknown.
- Without a resident watcher, a rewrite cannot be undone until the next launcher run. The backend is resident and could re-check windows periodically, but that adds a polling loop to the server.
- My "about 30 lines" covered only the setter. The full lifecycle is larger:
  - window identification (point 1);
  - waiting for the window to appear;
  - ordered property writes;
  - verifying them by reading back;
  - re-tagging on drift;
  - a fallback to the browser-derived ID plus healing when the write fails.

  Realistically that is a few hundred lines with tests.
- Correction on running-window pinning: the claim that it may already pin the launcher rests on Microsoft documentation plus upstream Chromium source only. Norm's native record covers pinning the Desktop shortcut manually, not pinning a running window. My "no recorded test" wording was accurate, but should not be read as Norm evidence either way.

C stays a research spike below B. It is not a default.

**5. PWA launched after Python: accepted. The composed design deserves a fair rank.**

Plain PWA, with no bootstrap: fails cold restart, because its pin starts the browser and not Python. Rejected, as before.

Composed PWA: the launcher shortcut (`pythonw start.py --desktop`) carries the installed PWA's observed AUMID. It starts or reuses the backend, then runs `msedge --app-id=<id>`. Pinning that launcher shortcut after Quit restarts Python, so it meets the mandatory chain on the supported pin path. My §2 E rejection was too broad.

Gains:
- an AUMID based on the app ID and profile rather than on `host_path`, so it should be more stable across URL changes;
- the manifest's name and icon in the window.

Costs:
- an install step for each profile (a user click, or policy);
- a manifest to maintain;
- browser-created Start/Desktop shortcuts with the same AUMID that bypass Python, so there are two shortcuts with one ID;
- pinning the running window is at best ambiguous. I re-checked `browser_window_property_manager_win.cc`: it sets explicit relaunch details only for app windows backed by a legacy *extension*. Otherwise it writes an empty relaunch command [src]. I did not find where, or whether, current Chromium sets relaunch properties for installed web apps. So the relaunch target probably comes from whichever matching-AUMID shortcut the shell picks [doc: appids]. That is either the browser-created `--app-id` shortcut (which bypasses Python) or the launcher. Unless the browser-created shortcuts are removed, this is no better than plain `--app`, and plausibly worse;
- healing or recorded-identity verification is still needed.

Rank: equal to B on requirements and not better on cost. Worth testing alongside B, as the parent proposes, with the same backend held constant. I do not rank it above B.

**Net change to §7 ranking:**
1. B, with points 1–3 applied.
2. The composed PWA as a peer experiment.
3. C as a spike.
4. F as a fallback.

Plain PWA, D and G remain rejected.

### Follow-up 2 (2026-11-29, final calibration)

**Browser `--focus` is not a replacement for the HWND focus hint.**

Current Chromium declares `--focus`: "Activates an existing tab or app window by URL or app id before creating anything new … `app:<app-id>` targets PWAs" (`chrome/common/chrome_switches.h`) [src]. I re-fetched `chrome/browser/ui/startup/focus/match_candidate.cc` [src]. For a `TYPE_APP` window it matches **only** the manifest ID, through `AsWebAppBrowserController()`. The comment reads "Apps should only match by their manifest ID". So a plain `--app=URL` window has no web-app controller and appears unmatchable.

I did not re-read the handler myself. t19y reports that `startup_browser_creator.cc` handles focus requests only when the browser process already exists, and that a request with no match and no URL argument is consumed without opening the app.

Consequences:
- **For B**, the launcher's best-effort HWND hint (Follow-up 1, point 1) stays. `--focus` does not replace it.
- **For the composed PWA**, `--focus=app:<id>` is a plausible browser-native focus path. It always needs a fallback launch when nothing matches, and Edge's support for the flag is unverified [untested].

This is a small point in favour of the composed PWA's experiment, not a change in rank.

**Running-window pin.** The parent independently confirmed two things from upstream source:
- `ui/base/win/shell.cc` writes relaunch properties only when they are non-empty;
- the property manager's first call for a plain URL app passes empty relaunch arguments.

We agree that pinning the running window is plausible and deserves the Windows experiment in §3.2. It is neither proven to work nor proven to fail, and Edge's downstream behaviour is unknown.

**Correction to §5, where I said F only helps "with policies or extensions that break app windows":** WebView2 has its own enterprise policies [doc: Microsoft Edge WebView2 policy documentation]. They are separate from normal Edge browser policies, but a managed machine can still restrict a native host. The F fallback should therefore be tested against the same target-image policy check as B. It is not policy-immune.

**Final boundaries (unchanged unless stated):**
- No Windows run, no timing or memory data. Every Windows composition remains [untested].
- Ranking:
  1. B, with Follow-up 1 points 1–3: AUMID-validated focus hint; launcher-only `#cap` plus a user-only pipe for Quit; a job containing only children.
  2. The composed PWA, as a peer experiment (`--focus=app:` is relevant there only).
  3. C, window tagging, as a spike.
  4. F, native WebView2, as a fallback that is subject to WebView2 policy.
- Still rejected: plain PWA without bootstrap, the resident activator (D), and the dedicated profile (G).

### Follow-up 3 (2026-11-29, two factual corrections)

1. **Quit requirement wording.** The user asked for an **explicit Quit option**, not specifically a Quit button inside the page. Follow-up 1, point 2 said "the requirement is an explicit Quit in the app". That overstated the requirement. Restated:
   - Any explicit Quit option satisfies it. A launcher `--quit` Start-menu entry backed by the user-only pipe qualifies.
   - An in-page button (the launcher-only `#cap` capability) is my **UX preference**, not a requirement.
   - The parent's IPC-only choice is therefore requirement-compliant, so my disagreement there is a preference, not a correctness objection.
2. **`--focus` selector syntax.** Per t19y and the parent's full fetch of `chrome/browser/ui/startup/focus/selector.cc`, the current parser accepts only URL selectors (a GURL with host and path), not `app:<id>`. The `app:<id>` example in the `chrome_switches.h` comment is stale relative to the implementation. I did not fetch `selector.cc` myself.
   - Corrected guidance for the composed-PWA experiment: target the installed app with a **URL selector equal to its manifest ID**. `match_candidate.cc` compares app windows against the manifest ID.
   - Do not assume `--focus=app:<id>` works.
   - Browser version and Edge support are untested.
   - Follow-up 2's `--focus=app:<id>` wording is superseded by this point.

Ranking and conclusions are otherwise unchanged.

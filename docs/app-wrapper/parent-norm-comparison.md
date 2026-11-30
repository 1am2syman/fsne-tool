# Parent review: Norm launcher versus FSNE's native proposal

2026-11-29. Read-only source comparison against the clean Norm release checkout at `/home/acer_vps/GitHub/norm-tool-release`, commit `7aa1f2210a29dc252b3a0b37c4066b165b1549f5`. FSNE source remains `8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18`. No Norm app, tests or updater were run; no reference files were modified. Source and test inspection establish implementation intent and coverage, not observed Windows behavior.

**Judgment: the previous proposal has stronger explicit control of the application, but it has not earned a blanket claim of superiority. Norm is a credible, already implemented alternative with less shell machinery. Your stated requirements do not inherently require a native WebView2 executable.**

The earlier comparison was too broad when it treated browser-based pin/relaunch as insufficient without accounting for a shortcut that launches the server. Norm implements that missing layer. The right next step is a small comparison on Windows, with FSNE lifecycle hardening shared by both shell choices.

## What Norm actually implements

| Mechanism | Source in Norm release checkout | Consequence |
| --- | --- | --- |
| Desktop/Start `.lnk` targeting Python, not just a URL | `norm_desktop.py:17–38`; `norm_windows_shell.py:151–173` | The shortcut runs `.venv/Scripts/pythonw.exe norm_web.py --app-window --port 8791`, has the branded icon, uses Windows Known Folders and sets its AppUserModelID. A pin made from this launcher can restart Python after Quit. |
| Browser-native app window | `norm_desktop.py:125–174` | Tries Edge, then Chrome, then default browser; does not ship another renderer or create another browser profile. A normal browser tab is a documented fallback, so full app-window behavior is conditional. |
| Match launcher identity to browser identity | `norm_windows_shell.py:176–285` | Reads the visible browser app's AUMID and updates this checkout's Desktop/Start/pinned Norm shortcut IDs, preserving target/arguments. This is materially more complete than assigning a favicon or a bare Python shortcut. |
| Prescribed pin route | `README.md:73–79`; `start_norm_web_gui.bat:36` | Pin the Desktop launcher, not the open browser window. The README admits browser-update grouping repairs may require unpin/re-pin. Do not call the supported launcher pin a dead-URL pin. |
| Duplicate launch | `norm_desktop.py:41–122`; `norm_web.py:2122–2139` | OS-backed startup lock serializes launches; marker repository/port/PID checks plus a loopback health probe decide reuse. Existing server skips second history initialization. |
| Readiness and diagnostics | `norm_desktop.py:85–101`; `norm_web.py:2142–2184`; `norm_diagnostics.py` | Uses a cheap progress route instead of projecting the workspace; tees PythonW output to a diagnostic log; reports failed app launch visibly. |
| Protected HTTP mutations and Quit | `norm_web.py:1613–1642,1683–1718,1839–1845,2070–2081` | Exact Host, matching Origin when supplied, per-server random request token and content-type checks precede mutations. Quit runs shutdown on another thread. This is not the unauthenticated HTTP Quit route rejected by our proposal. |
| Admission/drain and cooperative stop | `norm_web.py:505–525`; `web/src/api.ts:283–310`; `norm_monthly.py:663–735` | Refuses Quit while the worker is active; Interrupt requests cancellation at durable boundaries, waits for the worker, then Quit closes mutation admission and drains accepted operations. This is a useful pattern to adapt. |

The two shell modules total 483 source lines, using stdlib/native Windows interfaces without a new desktop framework. This is a source-complexity observation, not a package-size or speed benchmark.

## Where the native proposal has a concrete advantage

1. **Own the window and its identity.** FSNE would assign its own stable app ID and relaunch target before showing a window. Norm follows a browser-derived ID and scans windows by exact title (`norm_windows_shell.py:229–285`), then heals shortcut IDs best effort. A native-owned window removes that discovery/repair mechanism and supports normal pinning from its running taskbar button. This is an architectural advantage; our implementation has not demonstrated it yet.
2. **Restore the existing UI instead of reopening a URL.** Norm's `open_app` launches `--app=` again; the code does not implement a deterministic focus/restore of an already-open app window. Browser behavior may reuse or create windows. Its X destroys the page, which leaves Python running but discards page-only state and makes reopen load the page again. Our retained WebView2 plan preserves the DOM and can resume quickly, at the cost of retaining renderer memory. Which feels faster depends on actual FSNE report sizes.
3. **Control FSNE's distinct process tree.** Norm's reviewed worker calls the Python calculation directly in-process (`norm_web.py:452–503`). FSNE launches calculation and request-thread rebuild subprocesses. Our Job Object and shared child registry target that actual difference. A browser shell can also use a small supervisor/Job binding; this is not an exclusive WebView2 benefit.
4. **Reach background controls without reopening the page.** Native tray Open/Status/Logs/Quit remains accessible when the view is absent or broken. Norm has no tray in these shell modules; the operator reopens the page to Quit. A tray is useful, but the user originally requested a Quit option, not specifically a tray.
5. **Separate lifecycle access from FSNE's existing remote/browser route.** Norm supports loopback only; its request token is available to a same-user local reader of the page and is not an OS identity boundary. It is sensible browser request protection in that product boundary. FSNE's trusted-tailnet/mounted-browser use means blindly adding the same HTTP Quit to its existing route would grant remote page clients lifecycle power. A desktop-only private channel avoids that additional exposure.

## Where Norm is better or simpler

- It already has source, operator instructions and behavioral tests. Our proposed native executable has none of its Windows acceptance evidence yet.
- It reuses the installed browser's default download/print/file-dialog behavior and profile. Direct WebView2 needs integration/acceptance work for these paths and starts with separate browser state.
- It adds no custom C++/Rust executable build, WebView2 host bindings or native-shell signing pipeline. Existing Python/interpreter distribution policies still apply; no policy exemption is assumed.
- Its page closes naturally, avoiding retained hidden DOM/polling without adding a suspension/idle-release state machine. Browser processes may remain for other tabs/background tasks; no zero-RAM claim follows.
- Its mutation admission condition, cooperative cancellation and tests are concrete patterns worth adapting regardless of which renderer is chosen.

## Specific gaps and risks when adapting it to FSNE

These are compatibility questions and observed design limits, not claims that Norm fails its own product contract.

- **Window detection:** exact-title matching does not prove process/origin ownership. Healing tries 80 times at 250 ms intervals, with a join budget of 21 seconds (`norm_windows_shell.py:256–285`, `norm_desktop.py:171`). This is a maximum best-effort repair path, not measured ordinary startup latency.
- **Possible cross-app grouping:** Norm initially uses `MSEdge.127.0.0.1_/`. Chromium's current `GenerateApplicationNameFromURL` returns `host + "_" + path`, omitting the port, and its Windows integration adds browser/profile identity. Two loopback apps at `/` in the same profile therefore deserve an explicit coexistence test; changing only 8791 to 8770 may not isolate their groups. This is grounded in Chromium source, not a reproduced Edge bug. A distinct URL path/profile or a native app ID is a possible mitigation, each with its own cost.
- **Marker/probe strength:** a live PID plus schema-compatible HTTP response does not cryptographically tie that PID to that listener. It does not terminate the PID, so this is not an arbitrary-process kill bug. A nonce/retained handle/private channel would give FSNE stronger ownership evidence.
- **Port exclusivity:** Norm subclasses the stdlib `ThreadingHTTPServer` without setting Windows `SO_EXCLUSIVEADDRUSE` (`norm_web.py:2064–2081`). Its foreign-port test runs against platform behavior; source inspection does not establish Windows exclusivity. FSNE should set/test its own exclusive bind policy regardless of renderer.
- **Stop latency:** cooperative cancellation only checks recorded phase boundaries; the frontend waits without a fixed completion deadline. `begin_quit` also waits for accepted mutations without a timeout. That protects orderly writes, but it is not a bounded or force-capable stop contract.
- **Startup scope:** the startup lock is per workspace and only used with `--app-window`; operation locking is separate (`norm_monthly.py:485–515`). FSNE's Store recovery/live storage switches need their own leases and admission semantics, not a mechanical transplant.
- **Local-server visibility:** a failed browser open leaves a hidden server alive with error feedback. A native controller could offer Restart/Open logs/Quit independently; a browser version needs its own recovery affordance.

## What the tests prove and do not prove

`tests/test_norm_desktop.py` covers marker validation, cheap health, startup serialization, no second initialization, browser fallback, PythonW streams and foreign-port handling. `tests/test_norm_web_quit.py` covers protected Quit, interruption, independent requests and admission/drain. `tests/test_norm_windows_shell.py` checks shortcut properties and healing with mocks; its real COM link test is skipped off Windows and does not simulate the Windows taskbar or browser relaunch.

I inspected these tests; I did not run them for this comparison. Opus also located Norm's committed `GATES.md`, which I then read independently. G6 records native Windows 10 22H2/Edge 158 validation: shortcut COM readback, manual Desktop pin and launch from pin with one taskbar group, two launches with one server/two windows, close/reopen preserving the server PID, and in-app Quit leaving no owned server, marker or occupied port. G8 records another actual batch/shortcut/Quit pass and 93 native affected tests. This is meaningful historical evidence that our unimplemented native host lacks.

Those are the reference project's recorded results, not tests repeated by us. They cover earlier launcher revisions; G9 explicitly says its subsequent readiness/fallback fixes were not repeated on Windows. Windows 11, profile/Chrome/browser-update grouping, in-progress calculation console behavior and comparative speed/RAM remain unestablished by this evidence. Do not collapse “no new Windows run in this comparison” into “Norm has never been tested on Windows.”

## Revised parent recommendation

**Keep the lifecycle design; make the shell selection an evidence gate.** Give the Norm-style launcher the first feasibility attempt because it is the smallest existing implementation pattern. Adapt concepts, not whole files: FSNE has a different runtime path, subprocess model, data recovery and remote-access boundary. Move duplicate activation checks before heavy imports, and solve data ownership, child containment and shutdown independently of the browser/WebView2 choice.

Choose the native WebView2 controller if the browser route cannot reliably provide FSNE's icon/grouping/relaunch across the supported Edge/Chrome profiles and Windows versions, if ordinary pinning from the running window is required, or if measured state-preserving reopen/background controls justify its resident cost. Otherwise, the extra native host is not justified merely by saying “desktop.”

Windows acceptance must include both Norm and FSNE installed at once, pin from the supported launcher and from a running window, reopen while visible/closed/after Quit, multiple profiles/browser updates, active FSNE calculation/rebuild/upload/settlement during close/Quit, and total process-tree timing/memory. No current evidence establishes which shell is fastest or uses the least total RAM.

## Primary sources checked for the identity question

Retrieved 2026-11-29:

- [Chromium Windows shortcut and taskbar handling](https://github.com/chromium/chromium/blob/main/docs/windows_shortcut_and_taskbar_handling.md): grouping uses app-window and shortcut AUMID; profiles affect identity.
- [Chromium web_app_helpers.cc](https://raw.githubusercontent.com/chromium/chromium/main/chrome/browser/web_applications/web_app_helpers.cc): `GenerateApplicationNameFromURL` uses host/path, not port. Directly fetched code.
- [Chromium Windows shell integration](https://chromium.googlesource.com/chromium/src/+/refs/heads/main/chrome/browser/shell_integration_win.cc): constructs app identity from browser, app name and profile.
- [Microsoft AppUserModelID guidance](https://learn.microsoft.com/en-us/windows/win32/shell/appids): matching shortcut/window IDs and shortcut relaunch metadata. A shortcut targeting a host executable is supported; a native FSNE binary is not a universal prerequisite.

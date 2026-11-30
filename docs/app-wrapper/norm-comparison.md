# Norm launcher comparison: all three reviewers

**The native FSNE proposal is not unconditionally superior. After reviewing Norm's actual implementation, the recommended next step is a hardened Norm-style launcher feasibility test, with native WebView2 retained as the alternative if it earns its added cost.** The [current proposal](proposal.md) has been updated accordingly. This comparison supersedes the earlier implication that desktop icons and taskbar pinning inherently require a new native executable.

2026-11-29. Reference: clean `/home/acer_vps/GitHub/norm-tool-release` at `7aa1f2210a29dc252b3a0b37c4066b165b1549f5`. FSNE: `8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18`. The user explicitly authorized this read-only comparison. We did not change or run the Norm app, contact its agents, use another task's unmerged implementation, or implement an FSNE launcher.

## The three judgments

The same interactive foreground Opus and Neon sessions reviewed the implementation at high effort. Each received the [comparison brief](norm-comparison-brief.md), inspected the actual launcher/server/tests and returned its own report. No additional subagents or workflow run were used.

| Reviewer | Judgment after inspecting Norm | Position on the native design |
| --- | --- | --- |
| **Parent** | Norm is the first implementation pattern to test for the lightest practical delivery. Its launcher-targeted shortcuts answer the after-Quit relaunch objection. | Direct ownership of identity/window and state-preserving reopen can be worthwhile, but are not established performance wins or automatic requirements. [Full review](parent-norm-comparison.md). |
| **Opus 5.5, cliproxyapi, high** | Explicitly revises its recommendation: do the Norm-style launcher first. Norm already implements the requested core behavior and has recorded native Windows evidence. | Keep WebView2 for failed coexistence/grouping/reopen/policy tests or newly chosen native conveniences. Backend containment/leases are independent of renderer. [Full review](opus-norm-comparison.md). |
| **Neon, Antigravity, high** | Rejects blanket superiority; credits Norm's small stdlib implementation and concrete backend patterns. | Gives more weight to app-owned identity and controlled activation, but presents native versus hardened Norm as an evidence-based product tradeoff. Tray, warm DOM and running-window pinning are added capabilities. [Full review](neon-norm-comparison.md). |

We agree on the relevant mechanisms and that an unimplemented native design cannot claim measured speed/memory superiority. We do not need unanimous preference for a particular renderer to select the cheaper first feasibility test.

## The detail that changes the answer

Norm does **not** simply pin an Edge URL and hope Python is running:

```text
Desktop / Start shortcut (and a pin made from that shortcut)
    → .venv/Scripts/pythonw.exe norm_web.py --app-window --port 8791
    → lock + verify/reuse existing server, or start hidden server
    → Edge/Chrome --app window
```

`norm_desktop.py:31–38` defines the Python launcher target. `norm_windows_shell.py:157–173` writes branded Known Folder shortcuts. Its `:256–285` reads the browser window's actual AppUserModelID and adjusts this checkout's Desktop/Start/pinned shortcut IDs while preserving their target and arguments. The prescribed pin therefore still executes Python after Quit. `README.md:73–79` tells users to pin the **Desktop launcher**, not the running browser window.

My earlier general objection about a pin opening a dead URL after Quit does not apply to this prescribed route. Pinning the running Edge window remains a separate unsupported route in Norm's instructions. A normal click on an already-grouped taskbar button activates/minimizes its window; it does not necessarily execute the launcher. Desktop/Start/new-instance re-execution is a separate case.

## What each approach buys

| Concern | Norm implementation | Native WebView2 candidate | Implication for FSNE |
| --- | --- | --- | --- |
| Delivery effort | 483 lines across two stdlib Python shell modules; no custom native shell executable/compiler/WebView2 host build | New host build or raw Python WebView2 bindings, runtime checks, distribution and policy validation | **Norm is the smaller existing implementation pattern.** Python signing/policy constraints still apply. |
| Desktop and Start icons | Implemented through `IShellLinkW`, explicit shortcut AUMID, Known Folders and branded icon | Planned native resource/shortcuts with app-owned AUMID | Both can satisfy the requirement; a new native executable is not inherently necessary. |
| Taskbar pin/relaunch | Launcher shortcut pin + browser-ID matching; documented unpin/re-pin repair after browser changes | App owns stable window/process/shortcut identity; targets normal running-window pin/relaunch | Native removes a browser-identity dependency. Both need FSNE acceptance; native has not been built. |
| Close leaves server running | Browser page closes; Python survives | Window can hide/retain; controller and Python survive | Both match the user's core close behavior. Retained DOM is optional. |
| Reopen | Can reuse server, but launcher re-execution has no focus-existing-window path and imports the full app first | Small controller activation can restore existing page without importing Python again | Native has a useful target; browser design can improve activation/import order too. Measure FSNE report reload cost. |
| Idle resources | No app-retained page after close; shared browser may remain for unrelated use/background activity | Retaining page preserves state but retains renderer resources; release adds restore/reload logic | No zero-RAM or universal speed winner. |
| Quit | Protected HTTP request; worker interrupt, mutation admission/drain and separate shutdown thread already implemented | Private local control and native menu/tray planned | Norm provides concrete patterns. FSNE must prevent its proxy clients from gaining lifecycle power accidentally. |
| Child cleanup, data leases, exclusive bind | Norm's main calculation is in-process; its launcher is not an FSNE subprocess supervisor | Proposal explicitly covers FSNE's long-lived children and storage recovery | **These are backend requirements with either shell**, not evidence that WebView2 is superior. |
| Background controls | Reopen the page to Quit; no tray in these modules | Tray can provide status/logs/Quit even if page fails | Useful added resilience, not an original hard requirement. |
| Evidence | Source, regression suites and recorded Windows 10 launch/grouping/close/Quit validation | Architecture plus Linux backend baseline; no native host built | Norm is further along in implementation and validation. Neither establishes comparative Windows speed/RAM. |

## What the Windows evidence actually says

Opus located Norm's committed `GATES.md`; the parent then read it independently. **G6 records Windows 10 22H2 with Edge 158**: Desktop/Start COM readback, manual Desktop shortcut pin and launch from pin with one taskbar group, rapid launches producing one server and two allowed windows, close/reopen preserving the PID, and in-app Quit with server/marker gone and port free. G8 records another actual setup/shortcut/Quit pass and 93 native affected tests.

These are **attributed historical validation records**, not runs performed by us during this comparison. They tested earlier launcher revisions. G9 explicitly says its subsequent readiness/fallback changes were not repeated on Windows. Windows 11, browser-update/profile/Chrome identity, in-progress calculation console behavior, Norm/FSNE coexistence and comparative startup/RAM remain unestablished. We did not read task-external temporary artifacts or inspect the prior validation machine.

The test sources also distinguish mocked shortcut/healing tests from a Windows-only COM `.lnk` round-trip. Neither a COM round-trip nor the historical native record should be inflated into coverage of every pin/relaunch case on the current revision.

## What FSNE must change with either launcher

1. **Own storage before recovery.** Guard every entry path before `Store()` can mark active runs interrupted; retain OS-backed runs/history leases through live storage reconfiguration. Norm's startup lock and per-operation lock are useful patterns, not a complete transplant.
2. **Own the child tree and suppress consoles deliberately.** FSNE runs Python pipelines and request-thread rebuilds as children, unlike Norm's principal in-process worker. Use a common no-window/standard-handle helper and Job containment. A native supervisor is one topology; Opus proposes backend self-assignment to a non-inheritable kill-on-close job before any children exist as a smaller alternative. That alternative needs native validation and deliberate exit ordering.
3. **Fix admission and shutdown around real work.** Adapt Norm's separate mutation condition/counter and cheap health route. Track queued/active calculation, request rebuilds and publication; stage uploads outside the Store lock; make cancellation and Force Quit limits explicit. Norm's cooperative stop and unbounded drain are insufficient as FSNE's final stop contract.
4. **Bind exclusively on Windows.** Norm and current FSNE use the stdlib reuse-address behavior; test `SO_EXCLUSIVEADDRUSE` and conflicts, on all entry paths. Never kill arbitrary port owners.
5. **Keep lifecycle permissions separate from remote UI access.** Norm's token/Host/Origin protection is appropriate within its loopback-only product boundary. Merely exposing a tokenized page through a trusted proxy does not make Quit local-only; forwarding may also rewrite Host. A desktop-only private channel or genuinely separate, non-proxied local control surface is needed. Loopback peer address alone is insufficient when a local proxy connects on behalf of remote clients.
6. **Adapt identity rather than copy the constant/title matcher.** FSNE updates `document.title`; Norm's exact-title match cannot be pasted unchanged. Chromium's URL app name uses host/path **without port**, making shared `127.0.0.1/` app identity a coexistence risk for Norm and FSNE in one browser profile. Test a distinct `/fsne/` launch path or isolated profile; do not assert a reproduced Edge collision. The current FSNE backend routes `/`, not `/fsne/`, so a distinct path needs explicit route/prefix handling. The path alone preserves the HTTP origin/localStorage; a new profile does not.

## Revised implementation order

- **First:** prototype the Norm-style branded launcher for FSNE with a stdlib-only early activation path, application-specific identity strategy and explicit Windows acceptance. No native WebView2 layer merely to satisfy the word “desktop.”
- **In parallel with either shell choice:** implement and validate FSNE's shared lifecycle hardening above. Reuse Norm's admission, diagnostics, cheap readiness, shortcut registration and update guidance conceptually, with FSNE-specific boundaries.
- **Choose native WebView2 when warranted:** unreliable browser identity/coexistence under supported Windows/browser profiles, unacceptable pin/activation UX, disruptive browser policy, or measured report-reload costs that justify retaining the page. Tray and executable branding can also justify the host if selected as product requirements.
- **Measure before claiming fastest:** compare first install, ordinary start, hidden/closed reopen, total backend/browser/controller memory, idle CPU and Quit cleanup on the same Windows hardware and real FSNE reports.

The previous native design remains valuable as the stronger-control alternative. Its backend-safety work is still needed. Its custom window host should now earn its place against Norm's smaller, already implemented pattern.

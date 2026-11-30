# Can FSNE do better than Norm's launcher? Three-reviewer decision

**Yes, we identified a better FSNE adaptation to test. No reviewer established a better replacement architecture than a small launcher plus the installed browser.** The practical choice remains a Norm-style design, improved at its startup, identity and process-ownership boundaries. This is a source-based recommendation, not a new Windows performance result.

This round follows the [RCA](recommendation-rca.md). The parent, foreground cliproxyapi Opus 5.5 at high effort (`t1b0`), and foreground Antigravity Neon at high effort (`t1b1`) each did fresh mechanism research and saved an initial recommendation before reading the others' new reports. These were the existing interactive sessions with shared prior context, not fresh blind reviewers. They then challenged specific mechanisms and appended corrections. Their initial mistakes and disagreements remain visible in the reports.

FSNE source: `8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18`. Authorized read-only Norm reference: `7aa1f2210a29dc252b3a0b37c4066b165b1549f5`. Neither application's source was changed or run in this round.

## What all three recommend

| Reviewer | Initial answer | Result after source checks and critique |
| --- | --- | --- |
| [Parent](better-launcher-parent.md) | Improve the same architecture; investigate the smallest launcher and eliminate unnecessary identity/activation work | Prefer a short-lived stdlib entry plus hidden `python.exe`; backend owns a children-only job. Give PWA identity and foreign-window identity assignment bounded experiments rather than adopting them on documentation alone. |
| [Opus](better-launcher-opus.md) | Better implementation of the same architecture; investigate whether existing shortcut matching already supports running-window pinning and whether direct window tagging removes healing | Retains plain browser app mode first. Accepts children-only containment, stronger window matching and a genuinely separate desktop Quit credential. Gives composed PWA a peer experiment; direct HWND tagging remains a spike. Prefers an in-page Quit button as UX. |
| [Neon](better-launcher-neon.md) | Better implementation of the same architecture; short-lived PythonW entry and one hidden Python backend | Retains plain browser app mode first. Simplifies its initial cookie/session proposal to private local control, with an optional in-page capability. Gives PWA less priority because it adds registration and shortcut state. |

The agreement is about the smallest plausible topology. It is not proof of browser compatibility or performance. Tray, retained DOM, Task Manager branding and pinning specifically from a running window remain optional capabilities; an explicit Quit option does not itself require an in-page button.

## The proposed first candidate

```text
Desktop / Start / launcher pin
  → short-lived stdlib-only pythonw entry
  → validate/reuse the live instance, or start hidden python.exe
  → restore a validated browser window if possible, otherwise open Edge/Chrome --app

X closes the page; Python and accepted calculation work continue.
Explicit local Quit stops admission, cancels safe stages, finishes short publication,
cleans up owned children and exits Python.
```

This uses the Python runtime FSNE already ships. It adds no mandatory compiled shell, third-party desktop framework, service, login autostart or persistent supervisor. A fallback browser tab remains a fallback and must not silently be described as satisfying all app-window expectations.

| Improvement over Norm's reviewed implementation | Mechanism and practical benefit | Evidence limit / cost |
| --- | --- | --- |
| Early reuse path | Check instance identity/readiness before dependency provisioning, Polars imports or `Store()` construction. Norm reaches reuse after full-app imports. | Removes work from the warm-launch path; actual timing gain unmeasured. A separate hidden backend adds a transient process on cold launch, preserving `sys.executable` and logging behavior. |
| Separate FSNE and Norm identity | Try `http://127.0.0.1:8770/fsne/` rather than another app at `/`. Chromium app naming uses host and path, omitting port. | Preserves the existing origin/localStorage. Requires prefix handling for page, API, downloads and navigation; downstream Edge coexistence still needs a test. |
| Associate windows without exact title | Observe product/browser/profile AUMID, validate exact identity and browser executable/PID, and use a live HWND only as a focus hint. FSNE's title changes with run status. | Windows can deny foreground activation. Fall back to attention/opening a window; no HWND or browser PID becomes a kill target or privileged authority. |
| Short startup critical section | Release startup serialization after the backend is ready, before any browser identity repair. Verify/cache observed identity; repair on relevant changes rather than assume a permanent browser convention. | Norm's repair can wait up to 21 seconds. Removing that wait from the lock is not a promise that all startup becomes faster by that amount. |
| One resident backend owns calculation children | Backend holds the sole non-inheritable kill-on-close Job Object handle. Assign only owned Python/Git/uv children, suspended before execution, through one helper; browser stays outside. | No extra supervisor is needed. Every spawn path must use the helper; test failure and crash paths. A hung backend has no independent controller unless one is added. |
| Local Quit remains local in permission | Use user/session-restricted local control for launcher/updater commands. If an in-page Quit button is selected, pass a per-backend desktop capability only through the local launcher, never through ordinary shared HTML. | A desktop-mode boolean, loopback peer or Host check cannot distinguish a local proxy's remote viewer. Bearer capability handling needs explicit residual limits; cookie/session machinery is not automatically necessary. |

Storage leases before recovery, exclusive Windows bind, tracking request-thread rebuilds, staging uploads outside the Store lock, bounded cancellation/drain, and honest forced-interruption limits remain common FSNE work. They do not establish that any particular renderer is better.

## The strongest opportunities to improve identity further

### 1. Test existing matching-shortcut behavior before adding more machinery

Opus found a useful gap in our assumptions. Current Chromium's ordinary URL app-window property setup passes empty relaunch fields; the parent independently checked that `ui/base/win/shell.cc` writes those fields only when nonempty. Microsoft's guidance says a matching AppUserModelID shortcut supplies relaunch command, icon and name.

**It is therefore plausible that pinning a running browser app window could already select the Python launcher shortcut when its identity matches correctly.** Norm's README warning does not prove that this must fail. Nor do those source snippets prove that it works: other browser code, competing matching shortcuts, Edge changes and Windows shell selection can matter.

First experiment: install the launcher shortcut with the observed identity, pin from Desktop and separately from the running window, Quit completely, and verify that each pin starts Python and produces one correct FSNE group with Norm also installed. Norm's historical native G6/G8 records cover its prescribed Desktop pin route; they do not settle this new running-window question.

### 2. Try assigning FSNE's identity directly to the browser window

Instead of copying Edge's identity onto FSNE shortcuts, the launcher could set `FSNE.Desktop` plus launcher relaunch metadata on the correct browser HWND. If reliable, this could remove routine identity healing and edits to pinned shortcuts.

Win32 exposes window property stores. **The complete cross-process browser composition is unvalidated**, and Chromium re-applies its own properties on profile-icon changes. Identification, correct property ordering, readback, restored windows, lifetime cleanup and drift all cost more than the setter calls. Do not add an always-running watcher merely to make a fragile spike look successful.

This is the most direct mechanism-removing experiment. All three keep it conditional; it is not the default architecture.

## Other alternatives received a fair comparison

- **Installed PWA plus a Python launcher:** a legitimate peer experiment. The launcher can start Python before opening the installed app ID, and its supported launcher pin can restart after Quit. Potential benefit: browser-maintained app identity, manifest and icon. Cost: per-profile installation, manifest lifecycle, browser-generated competing shortcuts and uncertain pin target selection. Parent and Opus give this experiment more weight than Neon; nobody ranks it above refined plain app mode on current evidence.
- **Dedicated browser profile:** can isolate state/extensions but adds profile/process cost and starts with separate browser storage; policy can override its location. Keep it available for demonstrated isolation needs. It is not inherently invalid, and a unique path alone does not replace every profile-isolation benefit.
- **PWA offline bootstrap, custom protocol or browser extension/native messaging:** can compose browser launch with native startup, but require extra installation, permission or protocol machinery. We found no net gain for the literal requirements. A plain PWA with no native bootstrap cannot independently start Python.
- **Resident activator/service/scheduled task:** can keep something listening or arrange login startup, but adds an owner/registration and complicates explicit Quit. It is unnecessary for the current launch-on-demand contract.
- **Native WebView2:** remains a credible choice for app-owned window control, chosen retained-state behavior or failed browser integration. It has its own runtime/update policies, host/build/integration costs, and unmeasured process/memory tradeoffs. It has no exclusive claim to meeting the current requirements.

### A new browser flag is not yet an escape hatch

Current upstream declares `--focus`, but implementation matters. The parent checked its selector, handler and startup code; Neon independently checked the app-matching and startup paths. Matching `TYPE_APP` goes through installed WebApp manifest identity, so plain URL `--app` matching cannot be assumed. Handling only occurs in an existing browser process; a no-match call without positional URL can return without opening anything. The header's `app:<id>` example is inconsistent with the current URL-selector parser. Installed-browser version and Edge support require testing. Do not ship a guessed flag as a replacement for validated activation.

## Evidence required before choosing an implementation

| Experiment | Pass condition | What would change the decision |
| --- | --- | --- |
| Plain app mode; Desktop and running-window pins | Pins start the backend after Quit and group correctly; cold/warm duplicate launches preserve one server | Existing shortcut matching may eliminate the running-window concern without a host or window rewriting. |
| Norm and FSNE together; browser profiles and supported Windows versions | Separate groups, correct relaunch targets, no focus of unrelated windows | Failures justify profile/PWA/native alternatives, based on the failing mechanism. |
| Direct HWND identity spike | Correct launcher pin after Quit; stable behavior through reload, profile-icon update, browser restart and restored windows | Adopt only if it removes maintenance rather than creating a watcher/recovery system. |
| Composed PWA peer test | Correct launcher pin despite browser-created shortcuts; works after backend Quit and profile/browser update | Prefer only if improved identity/activation offsets installation state and shortcut conflicts. |
| Backend lifecycle | X preserves real work; normal Quit finishes required publication and exits; crash cleans up children without touching browser; remote proxy viewers cannot acquire desktop Quit permission | Required for every shell. A failure cannot be dismissed as a renderer detail. |
| Same-machine performance comparison | Ordinary launch, report-ready time, closed-page reopen, total process memory/idle CPU and Quit measured with real saved reports | Determines whether optional retained WebView2 state or another tradeoff earns its cost. |

These are proposed experiments, not completed checks. No time estimate for a minimal spike is evidence of its implementation or compatibility. The only existing native results discussed remain Norm's attributed historical Windows validation, with the limitations in [the prior comparison](norm-comparison.md).

**Decision:** refine Norm's pattern first; test whether matching shortcuts already give better pinning, and keep direct browser-window identity and composed PWA as bounded alternatives. Do not add another resident layer until a specific requirement or test result justifies it. The [main proposal](proposal.md) points to this refinement; the independent reports above preserve both the initial judgments and their corrections.

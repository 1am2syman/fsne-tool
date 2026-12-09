# FSNE Power Query → Polars

Every query in `queries/` has a matching Python module in `src/`:

| Module | Inputs / dependencies |
| --- | --- |
| `history.py` | Recursive history Excel filenames starting with `20`; all sheets |
| `ph.py` | `PH_FG.xlsx`; all sheets |
| `run_rate_parent.py` | Excel filenames containing `sec_` or `Sec_`; `Sheet1` |
| `run_rate_town.py` | `run_rate_parent` |
| `sec_history.py` | Same secondary-sales source as `run_rate_parent` |
| `soh_db.py` | Filenames containing `shelflife` or `Shelflife`, parsed as CSV; `ph` and `run_rate_parent` |
| `starting_date.py` | Excel filenames containing `config` or `Config`; named Excel table `config_table` with `variable` / `value` columns |

## Upload and run in the browser

### First installation on Windows

Install [Git for Windows](https://git-scm.com/install/windows) and [uv](https://docs.astral.sh/uv/getting-started/installation/), then open a new Command Prompt in the folder where you want to install the app and run:

```cmd
git clone https://github.com/1am2syman/fsne-tool.git
cd fsne-tool
register-fsne.bat
```

Then double-click the **FSNE** shortcut on your Desktop (or in Start Menu). The first launch needs `uv` and internet access to install the locked dependencies into `.fsne-packages/`. The explicit console route (`start-fsne.bat`) also remains available, and it creates or refreshes the same shortcuts (best effort, silently skipped if registration is refused) before starting, so `register-fsne.bat` is only needed to see its messages or to unregister.

On **64-bit Windows 10/11** with **Microsoft Edge WebView2 Runtime (Evergreen)**, run `register-fsne.bat` inside the repository folder to create per-user **FSNE** (Desktop and Start Menu, targeting `desktop\windows\FSNE.exe` with native AppUserModelID `FSNE.Tool.Desktop`) and **Quit FSNE** (Start Menu, targeting `runtime\windows-x64\pythonw.exe`) shortcuts with the branded `desktop\assets\fsne.ico` icon. Run `register-fsne.bat --unregister` to remove only FSNE-owned shortcuts without deleting any runs, history, or logs.

- **Desktop shell (`FSNE` shortcut / `desktop\windows\FSNE.exe`):** a memory-safe Rust Win32 + WebView2 executable (linked against Microsoft's official `WebView2LoaderStatic.lib` with Control Flow Guard) that paints a light-mode Frame-1 splash immediately, starts or reuses one hidden `fsne.exe` backend (description **FSNE Server**, with the FSNE icon in Task Manager) on `http://127.0.0.1:8770/fsne/`, and opens a normal maximized native window (`F11` or `Alt+Enter` toggles borderless fullscreen). Clicking **FSNE** again focuses and restores the existing window instead of opening duplicates. Closing the window (`X` / `Alt+F4`) hides it to the Windows system tray while keeping the DOM state and accepted backend work alive; reopen instantly from the tray icon, Desktop, Start Menu, or pinned taskbar icon. Use **Quit FSNE** (in-app, tray menu, or Start Menu shortcut) to cancel safe-stage work, finish entered publication, and cleanly exit both the backend and `FSNE.exe`.
- **Startup animation:** `FSNE.exe` paints an antialiased Direct2D + DirectWrite Selling Queue splash (<5 ms from Frame 1, paced to monitor VSync via `DwmFlush`) while initializing WebView2 and starting the backend in parallel, transitioning directly into the live app once WebView2 signals `fsne:ready` (no double splash). Browser launches (`start-fsne.bat`) still serve the matching HTML/CSS animation (`ui/boot_animation.html`) via `server/boot.py`. If startup or WebView2 initialization fails, the native splash displays the error with **Retry** and **Open Logs** buttons.
- **Pinning & shortcuts:** because `FSNE.exe` owns its native window and static `FSNE.Tool.Desktop` AppUserModelID, pinning from Desktop, Start Menu, or the running taskbar icon all target `FSNE.exe` directly without post-launch shortcut rewriting. `register-fsne.bat` seamlessly upgrades older `pythonw.exe` Open shortcuts while refusing to overwrite foreign shortcuts. `register-fsne.bat --unregister` leaves taskbar pins in place (unpin them manually). Moving or re-cloning a checkout leaves old shortcuts owned by the old path—run `register-fsne.bat --unregister` before moving or delete the old links manually.
- **Explicit console/server route (`start-fsne.bat`):** double-click `start-fsne.bat` inside the repository folder to run `runtime\windows-x64\fsne.exe -B start.py --port 8770 --open-browser %*` directly in a console window (forwarding extra arguments such as `--port 8771`). On first launch (or whenever `uv.lock` changes after an update), `start.py` uses your installed `uv` to install the locked packages into the ignored `.fsne-packages/` folder without downloading Python; subsequent launches start offline without invoking `uv`. If a dependency-change reinstall fails, the previous working `.fsne-packages/` folder is preserved. See [runtime/README.md](runtime/README.md). Port 8770 must be available. A fresh checkout opens Monthly upload without calculating sample reports, so startup does not depend on matching sample inputs to saved history.
- **Lifecycle limits:** page-owned unsaved state is lost on Quit or force Quit; force Quit (`TerminateProcess`) can interrupt entered publication (there is no transactional journal). A fully hung (all-threads) backend allows ~2 force attempts before failing closed (`force_refused`). Hiding the window to the tray (`X`) never stops the backend; only **Quit FSNE** does.

Use **Update** near the bottom of the left sidebar to check for updates on Windows. The dialog shows the installed and published versions and asks for **Update & restart**. If app files have changed, explicitly choose to back them up in Git stash before replacing them; the stash is kept and is not reapplied automatically. Cancelling leaves FSNE running. Before the plan is shown and again on confirmation, FSNE saves the open draft settings and action-plan edits; if one cannot be saved (for example a run label with no FSNE month, an unapplied Storage folder change, or an upload still in progress) the update or quit stops and says why. If another window saves work while the dialog is open, or a save or upload is in flight, the request is refused and the dialog must be reopened. On the desktop app the update only reports success once the new `FSNE.exe` window has loaded the page, and Quit closes that window; `FSNE.exe` watches the backend via its OS process handle so heavy first-load upgrades do not trigger false shell exits, and shows Retry/Open Logs if the backend exits unexpectedly. Saved reports and accepted uploads are kept. Runs, history and app state must be outside the checkout. The updater installs the exact version approved in the dialog, checks again for changed files before modifying the checkout, waits for the old backend to exit, and restarts with the same launch mode, port and storage settings. The page refreshes when the new backend is ready. A private Windows Command Prompt (`cmd.exe`) helper runs the copied `update.bat` outside the checkout without calling PowerShell, then uses the updated bundled Python runtime (`finish.py`) to restart FSNE and verify readiness (failing fast if the restarted process exits non-zero and writing `restart-diagnostics.json` on failure); update and restart logs remain under the installation's local state directory in `updates/update-*`, and a failed update displays a separate message with that location. In-app updates require a Windows Git checkout; Linux users can update from a terminal and restart.

The in-app updater starts Windows Command Prompt directly from `%SystemRoot%\System32\cmd.exe` (falling back to `COMSPEC`), so it works even when PowerShell is blocked by Group Policy (`WinError 1260`) or omitted from a shortcut's `PATH`. If Windows refuses to start the helper, FSNE stays open and the dialog shows the system error and update-log folder; `helper.log` records the launch error. If the helper starts but does not become ready, the dialog shows the log folder and FSNE disarms that helper before allowing another attempt. Server-side updater changes take effect after restarting FSNE with the updated files; refreshing the page alone does not reload the updater.

The manual fallback remains available: run **Quit FSNE** (in the sidebar or Start Menu), wait for the backend to exit, and double-click `update.bat` inside the cloned repository. `update.bat` uses plain `cmd.exe` and `git` only (no PowerShell): it holds a write-redirection lock on `.fsne-maintenance.lock` for the entire update block, runs a zero-byte append probe on `runtime\windows-x64\python.exe`, `fsne.exe`, `pythonw.exe`, and `python314.dll` (skipped when the runtime is absent, since no backend from this checkout can run without it), runs the short-lived stdlib preflight (`--check-update-safe`, refusing without killing processes on any running backend, provisioning, or uncertain detection such as `foreign_instance`, `force_refused`, timeout, or access denied), clears any stale `.git\index.lock` only after those checks pass and no `git.exe` is running, runs `git` with `-c gc.auto=0 -c maintenance.auto=false -c core.fsmonitor=false` (to prevent detached background Git helpers from inheriting the lock handle), sets aside local edits in Git stash before `git reset --hard @{u}`, and cleans only the code directories (`src`, `server`, `ui`, `desktop`). Cleanup preserves Python cache directories (`__pycache__/`), bytecode (`*.pyc`, `*.pyo`), `.fsne-packages/`, `.cache/`, `.fsne-maintenance.lock`, `.fsne-provisioning.lock`, and the retired `vendor/` folder (including when updating an older checkout). If a user opens FSNE *during* an update that replaces runtime binaries, `pythonw.exe` may briefly map the binary while waiting on the lock and cause `git reset` to report a dirty file—wait or Quit FSNE and re-run `update.bat`. If a detached Git child ever inherits `.fsne-maintenance.lock`, later launches fail safe (`maintenance_locked`) until that child exits. A Git checkout and access to its remote are required.

When updating for the first time from an older checkout whose `update.bat` predates the cache-cleanup fix, the old cleanup command may ask `Deletion of directory 'server/__pycache__/' failed. Should I try again?`. Answer **n** for each cache-directory prompt, let the updater finish, then run `update.bat` again so the replacement batch file runs with cache exclusions.

If an older updater repeatedly asks `Deletion of directory 'vendor/' failed. Should I try again?`, answer **n** and stop with **Ctrl+C** if it keeps prompting. Close the FSNE launcher and any terminals or Explorer windows open inside `vendor/`. For an untracked leftover `vendor/` folder, run `echo /vendor/>>.git/info/exclude` from Command Prompt in the repository folder, then retry `update.bat`; this local exclusion keeps the old updater from stashing and deleting that folder without changing tracked files. A failed stash cleanup may already have saved local files: inspect them with `git stash list`.

By default, user runs and settled history live outside the repository under `Documents/FSNE/runs` and `Documents/FSNE/history` (using the Windows Documents known folder on Windows), so repository updates never overwrite user data. On first launch, a new external `history/` folder is seeded with the baseline snapshots shipped in the repository's `history/` folder. You can inspect or change both folders live from **Settings** in the sidebar (saved to `Documents/FSNE/settings.json`), or lock them at startup with `FSNE_RUNS_DIR` and `FSNE_HISTORY_DIR` (existing in-repo `runs/` folders can be pointed to directly or moved to `Documents/FSNE/runs`).

The Storage page is an explorer: one tab per folder (*Working runs*, *Settled history*), a path bar with Browse, and a contents list (runs expand to their input/output/log files; history lists each workbook and whether its Parquet exists). The status bar shows both folders at all times, edits are marked with a blue dot, and *Apply folders* lists each from → to change for confirmation before switching.

### Storage & platform support limits

- **Multi-instance storage roots:** concurrent instances may use identical or disjoint actual data roots (identical or aliased roots are excluded by OS leases). Across-instance parent/child nested roots are unsupported and are not detected by those locks; nested runs/history within one instance are rejected.
- **Network / redirected roots:** UNC and network data roots fail closed (cross-machine concurrent writing is unsupported). An actually redirected Windows Documents folder (for example OneDrive) was accepted as an **untested** environment case in validation.
- **Unverified environments & boundaries:** genuine second-logon/other-user and independent-remote control-pipe rejection and real sign-out/sign-in persistence remain **unverified** (do not assume certified cross-session or remote rejection). **Supported release scope: Windows 10/11 x64 with the Microsoft Edge WebView2 Runtime.**

### Troubleshooting with Log

Open **Log** in the left sidebar to inspect **Overview**, **Errors**, **Activity**, **Run logs**, and **System**. Each section scrolls independently of the dialog controls. Search filters the selected section; **Refresh** collects the latest snapshot. **Download log** always exports the complete combined JSON report, including entries hidden by the current search or section. Send that file with a short description of what went wrong and approximately when it happened.

In the **local Windows app**, **Copy log** places the JSON **file** on the Windows clipboard as a file attachment. Paste it with **Ctrl+V** into a chat or folder that accepts files. It does not copy the log text or a path string. Copies are kept in the installation state directory under `diagnostic-exports/`, retaining the ten most recent files so they remain available for pasting. Hosted/remote browser sessions use **Download log**; they cannot put a file onto your computer’s native file clipboard. A busy Windows clipboard produces a retry message.

Recording begins when the page opens. The report combines JavaScript errors and rejected promises, console messages, recent button/field activity (without field values), fetch status and timings, resource/page timings, browser/display/network details, backend requests and error tracebacks, worker/lifecycle state, recent pipeline and launcher/update logs, Python/dependency/build versions, OS/CPU/memory details, folder metadata and free disk space. Backend memory, CPU time, disk space and worker health are sampled every minute while the server runs. Optional collectors report their own failures instead of preventing the export. If the server is unreachable, the viewer and download still provide the available browser evidence.

Browser recording keeps the newest 1,000 events and periodically saves up to 300 in the same tab’s session storage for reload recovery. Server request/health history keeps 1,000 in-memory events and writes rotating `diagnostics.jsonl` files under the installation state directory (2 MiB each, three backups). Exports include the latest 30 run statuses, at most 24 log tails of 96 KiB each, and up to 150 immediate entries per inspected folder; limits and truncation are recorded in the report. Download promptly after a problem, before closing the page or older evidence rotates out.

Reports include machine names, paths and filenames. They exclude workbook/report cell data, request bodies, cookies and arbitrary environment variables; known credential fields and common secret patterns in log messages are redacted. Review free-form error/log text before sharing externally, since redaction cannot recognize every possible secret format. These diagnostics cover FSNE and its host, rather than unrelated applications or a full OS event-log dump. Restart the backend and refresh the page after installing this feature.

Diagnostics regression checks use temporary data and require no sample workbooks:

```bash
POLARS_MAX_THREADS=2 uv run python -m unittest tests.test_diagnostics tests.test_app_controls tests.test_server -q
node --test tests/diagnostics.test.cjs tests/app_controls.test.cjs
```

The HTTP and browser checks cover capture, redaction, bounded retention, offline exports and copy permissions. Win32 clipboard format, memory ownership and failures are tested with mocked Windows APIs; an actual Windows file paste remains unverified from the Linux validation host.

### Upgrading from in-repository data folders

Before updating an existing installation, close the app and **copy the complete `runs/` and `history/` folders to a safe location outside the repository**. Preserve every run's subfolders, metadata and outputs, and all history files, including locally settled months. The updater resets tracked files to upstream, so local history commits alone are not a backup.

For the new defaults, copy the folders to `FSNE/runs` and `FSNE/history` inside your actual Documents folder (which may be redirected to OneDrive on Windows). Copy into new folders rather than overwriting another installation's data. Keep the original folders or a separate backup until you have verified the copied data. Then update and start the app, confirm the paths in **Settings**, and check your run list, saved results and settled months. If you copied elsewhere, select those folders in Settings or set `FSNE_RUNS_DIR` and `FSNE_HISTORY_DIR` before starting. Changing a storage path selects that folder; it does not move or merge its contents. An existing external history folder is not replaced by baseline seeding.

**History verification and Parquet explorer:** the Storage page's *Verify history* compares each saved Excel workbook with the Parquet FSNE actually loads (Parquet takes precedence when both exist), for the shared history folder or any run's frozen history. It reports file SHA-256 (exact bytes) and Content SHA-256 v1 (column names and values, independent of row/column order; numeric spelling in measures such as `1` vs `1.0` and midnight dates are normalized, while identifiers, text, whitespace and nulls are not). Differences are keyed by `batch_index` with matched/changed/missing counts, per-column changed cells, totals and deltas, and a searchable paged cell list; Town and SKU filters scope the analytics but fingerprints always cover the whole file. Missing, blank or duplicate batch keys are reported instead of a match. The stored `report_date` is shown beside the filename month. *Parquet explorer* browses a record's schema, null counts and rows with Town/SKU/text search and paging. Inspection is read-only. **Regenerating a settled month:** put the corrected Excel workbook in the active history folder, click that month on the Settled history calendar (or open *Verify history*) and choose *Regenerate Parquet* (or *Create Parquet* when none exists; it is also offered for an unreadable Parquet). You must tick the confirmation. FSNE rewrites the whole `.parquet` from the workbook's first sheet, writes it to a staging file, checks it matches the Excel exactly, saves the old file beside it as `<name>.parquet.bak-<UTC time>` and swaps the new one in atomically. It refuses if the Excel or Parquet changed after you reviewed them, a run or calculation is active, Excel batch keys are missing, blank or duplicated, or `report_date` is empty. It works on the active shared history and, by choosing a run as *History source*, on that run's frozen history copy. Regenerating shared history does not change existing runs' private copies, and regenerating a run's copy changes neither shared history nor other runs; derived outputs such as a run's already-built report are not recalculated. New runs and reports built afterwards read the regenerated record. To undo, rename the `.bak` file back to `.parquet`.

Windows runs use private copies of history. On Linux, older runs may contain symlinks into the original checkout: when copying those runs, dereference the links so the backup contains the actual files before removing or changing their targets. Move or back up Excel and Parquet history files together. Existing Excel-only months remain readable.

Alternatively, start the app from the repository checkout:

```bash
uv sync
uv run python -m server --port 8770
```

Open `http://127.0.0.1:8770/`. In **Monthly upload**, select the three source files, optionally name the run and choose **Start run**. The only period input is **FSNE month** (month and year). Uploading secondary sales detects it from the latest `Month-Year` in the workbook **plus one month**: August 2026 sales sets September 2026 FSNE. Calculations use the last calendar day of the FSNE month; the sales file must end in the previous month. There are no separate PH, stock or secondary-sales date inputs. You can choose the FSNE month before uploading, or import it from `config_table.starting_date` under **Import settings from Excel**. An explicit choice is checked against uploaded sales; replacing sales updates an automatically detected month. Settings and accepted uploads survive reloads. Restart the app server and refresh the browser after updating this logic; completed runs retain their frozen dates and results.

Stock value in BDT comes from the shelf-life report's `DB Landing value` column; no landing-rate workbook is needed (see [docs/stock-valuation.md](docs/stock-valuation.md)). Upload slots accept arbitrary filenames and save them under the names the queries expect. Each slot has a small sample-download button with synthetic rows in the accepted schema, including the optional configuration import. Sample downloads also work in saved dashboards. Secondary sales `.xlsb`/`.xlsx`/`.xlsm`, hierarchy `.xlsx`, shelf life `.csv`, and optional configuration `.xlsx`/`.xlsm` (up to 1 GiB each).

**Ongoing runs** shows unsettled work, including drafts, queued/running/completed/failed states and the current pipeline step. **Settled months** holds the official monthly results, with access to the final view, action plan input file, log and Reopen. Settled records appear here even if an older archive flag is present. **Archived runs** holds earlier or abandoned attempts, with results, downloads and logs available; restore an attempt to continue working, or explicitly delete it to free storage. These views do not move run folders. Completed runs open as **Pre-action plan view**, **Action plan view (not settled)** or **Final view** according to their stored lifecycle state. A flag on every dashboard tab identifies the view; provisional flags include carried and unlabelled batch counts when all data is included. **Action plan input file** downloads the full frozen report plus four planning columns. The file is named `action_plan_to_tm_YYYY_MM_DD.xlsx` using the app machine's local date when Start run is accepted; downloading it later keeps that date. Older exports are upgraded on first download. Only `action_plan` and `mitigation_status` cells are unlocked, and mitigation statuses have a dropdown. **Log** shows validation and calculation errors. Run metadata and accepted inputs survive reloads and server restarts. Jobs execute one at a time; an interrupted job is marked failed with its inputs retained.

The planning columns are appended in this order: `lm_action_plan`, `lm_mitigation_status`, `action_plan`, `mitigation_status`. The LM values come from the latest settled report date in the previous calendar month relative to the **report date**. The baseline matches exact `batch_index` first and uses the shortened batch key only when it identifies one unambiguous prior status and remark pair. The workbook keeps every current row in order and leaves unmatched or ambiguous LM values blank. Duplicate or null history keys fail visibly rather than multiplying report rows. Legacy history column names are accepted. The current-entry columns share the dashboard baseline: prior entries carry as complete pairs, accepted entries and clears take precedence, and ambiguous fallback matches stay blank with an issue. Draft notes from the action-plan pages fill blanks only; differing notes remain unapplied proposals. See [Classification integrity](docs/classification-integrity.md). Start run stops if the previous month has no settled history; an explicit confirmation overrides this with empty LM columns and no carried statuses. Existing workbooks in shared `history/` count as settled without run metadata.

**Upload action plan** checks a tagged workbook against its immutable server export baseline and rejects stale, wrong-run, untagged or identity-altered files. One review table compares accepted and proposed classifications, provenance, issues and frozen amounts. Changed, cleared, unknown and contradictory classifications require explicit decisions; routine remark edits are summarized. Protected numeric edits are listed and ignored. Acceptance publishes a complete snapshot/movement/dashboard/audit revision with recovery and reader locking, without recalculating the report or writing shared history. A retained Good stock conflict requires a reason and blocks settlement. See [Classification integrity](docs/classification-integrity.md) for decisions and recovery.

**Settle month** confirms month, batches and missing statuses. Settlement without an upload needs an additional explicit confirmation and exports carried-over statuses. It writes the frozen monthly record as `YYYY_MM_DD.parquet` and its Excel export as `YYYY_MM_DD.xlsx` to the configured history directory (`Documents/FSNE/history` by default) using the report date and archives other runs for that calendar month. When `FSNE_HISTORY_DIR` points inside a Git repository, settlement also commits only that month's history changes locally (and removes any previous export for that month in the same commit), never pushing and leaving unrelated staged files untouched; a missing git executable, missing identity or other commit failure leaves the snapshot settled and exported, visibly marked **settled, not committed**. If the app is quit or killed while settlement is committing, the published `.xlsx`/`.parquet` stay on disk but the commit is not retried on restart: the run keeps its **Settled · not committed** label (tooltip: Commit pending) and the two files appear as untracked in the history repository until you commit them with Git yourself. Quitting during publication finishes the file writes first, so the browser request may end with a dropped connection instead of a reply. **Reopen** confirms removal of the export (in a new local commit when inside a Git repo), returns the run to Ongoing runs in its uploaded/provisional state, and marks later dependent runs out of date. Anyone using the app may perform these actions.

New calculations save both `history/snapshot.parquet` (the frozen monthly data with carried-over or accepted action-plan values) and its Excel export inside each run. **Settle month** publishes both `YYYY_MM_DD.parquet` and `YYYY_MM_DD.xlsx` to the configured shared history folder. History readers prefer the Parquet record when both exist. If a user brings Excel-only history, the first read parses the complete workbook and stores a matching `.parquet` beside it, including when the caller only asks for one column. Later reads and runs reuse that file instead of parsing Excel again. A run that copies history also repairs the shared source first, then freezes both formats before queueing. The history folder must be writable for this remedy; a failed conversion leaves the workbook untouched and publishes no partial Parquet. Replacing a settlement or reopening a month removes both shared files while preserving existing runs’ private copies. Keep both files together when moving or backing up history; edit returned action plans through the upload flow, since changing the Excel export alone does not update its Parquet record. Existing Excel-only months acquire their missing Parquet record when first consumed, without reopening, recalculating or repricing the month. The conversion preserves the same values and types returned by the existing Excel reader. Supplied Parquets are reused as authoritative records and are never regenerated from Excel automatically; replace one only through the confirmed *Regenerate Parquet* action described above.

After updating this version, restart the app server and refresh the browser to load the storage behavior and current UI.

Each run is isolated under `<FSNE_RUNS_DIR>/RUN-0001/` (`Documents/FSNE/runs/RUN-0001/` by default) with `input/`, `output/`, `history-source/`, private `history/`, `data.json`, `meta.json` and `log.txt`. Start run freezes copies of settled prior months before queueing. The run's frozen `history/snapshot.parquet` is authoritative when present, with `history/snapshot.xlsx` retained for Excel workflows and older runs; the shared history files are its published records. Planning baselines match exact identities first and use shortened batch keys only for an unambiguous complete prior status/remark pair; the export and snapshot use that shared policy. New batches stay unlabelled. Movement measures **all saved stock**, including Good stock, Not actionable, Incorrect Stock, blank and unrecognised statuses, using **batch-level delta accounting** per physical batch key: carried over is `min(LM, CM)`, reductions on existing batches are `LM − carried over` (never negative; measures saved inventory change, not proven sales or disposal), and new inclusions combine new keys plus any stock added to previously present keys. Each calendar month uses its latest saved snapshot; status edits cannot change stock totals or physical batch membership. When the unit has complete saved values, clicking a movement cell opens the interactive multi-month waterfall bridge overlay (supporting inline BDT/KL switching, hover reconciliation cards, and `←`/`→` month stepping). CSV exports the matching Brand, Parent SKU, Town and RSL scope for all months in both BDT and KL at saved precision. On first open after this update, an older completed run refreshes its cached movement and filters from its private snapshots, retaining its frozen stock, prices, report and demand data; restart the app server and refresh the browser to load both the updated movement logic and waterfall overlay. Archiving sets aside an unsettled attempt in Archived runs; settled records remain in Settled months. All run folders stay under the same runs directory. A settled run must be reopened before deletion. Replacing or removing a shared export materializes older runs' symlinks so those dashboards remain readable. Deletion retries read-only private files; a still-open Excel file yields a close-and-retry message and the run stays listed. The server never modifies `sample_input/`.

The cycle's E2E checks use real HTTP requests, pipeline calculations, Excel downloads and temporary git repositories, followed by widescreen browser interactions and screenshots. Run `uv run python -m tests.e2e_action_plan_cycle`, then `node tests/e2e_action_plan_cycle.cjs`. The browser script needs Chromium and `playwright-core` (install with `npm install --prefix validation-artifacts/run-upload playwright-core`). Evidence is saved under `validation-artifacts/action-plan/`. Both checks exercise the cycle end to end.

**Settings → Global filters** sets one persistent viewing scope for all runs, including settled and archived dashboards. For Towns, Brands and exact material codes, choose **Exclude** or **Only**, search/select values, then **Apply**. Values within a dimension combine with OR; dimensions combine with AND. An empty inclusion matches nothing. **Reset**, followed by Apply, removes the global scope. The banner on every page shows the applied scope; report-level filters narrow it further. Preferences are saved beside storage preferences in `settings.json` and survive app restarts. Refresh an already-open window to load a scope changed in another window.

Global filters constrain report rows, totals, both units, historical charts, DOH stock cohorts, inventory-evolution requests, drill-downs and report CSV exports. Historical material selections use exact child material codes, including pack sizes; the batch cap is applied after the global selection. Catalogs include saved history so historical-only values remain selectable. Frozen quantities, prices, run rates and settled files are retained. Transfer views retain precomputed comparison steps for the allowed sources/destinations without reallocating shared demand. Action-plan input workbooks retain the complete batch population because acceptance and settlement validate the full run. Run lists and lifecycle actions continue to manage complete runs. Restart the server and refresh the browser after installing this change.

**Export all (.xlsx)** in the sidebar downloads a single workbook for the open report. Inventory Evolution, Transfer Candidates and Sales Push are excluded. Total Stock Movement provides filterable rows for each independently calculated scope, measure and unit, with dated comparison columns. Filter **View**, **Level**, **Measure** and **Unit** to choose the movement scope; do not sum child gross movements to calculate a parent. Town Status and Brand Status use Excel PivotTables with **Measure** and **Unit** in the Filters area, and open on Stock. Expand their row labels to drill into Town → Brand → Parent or Brand → Town → Parent. The status sheets show the latest shelf-life bands, totals, days on hand and opening-to-closing amounts. The workbook uses the applied global filters, and amounts are stored in BDT or KL. Restart the app server and refresh the browser after updating the export.

The current dashboard needs saved history for movement comparisons and secondary sales ending one month before the FSNE month; unsuitable inputs fail visibly instead of falling back to sample data. Legacy sample configurations without an `fsne_month` entry retain their original same-month convention when explicitly rebuilt. The static `ui/index.html` and static preview can display results, but uploads require the live server. The batch table is the top 400 stock rows; the Excel download contains all rows. Rotation stays at 2×, rates use all supplied months through the report date, and batch-key whitespace follows the source queries.

In **brand-status** and **town-status**, **Stock category** is a checkbox multiselect alongside Brand, Parent SKU and Town. Both reports start on stock-bdt with Incorrect stock deselected; Actionable, Non actionable, Good stock, Classification conflict and Unclassified are selected. Incorrect stock remains available in the dropdown, and Select All includes it. Legacy `Actionable - …` labels belong to Actionable; Non actionable matches the saved `Not actionable` status. Blank or unknown labels stay Unclassified. Categories combine with OR and the other filters with AND. Rows, totals, RSL amounts, stock trends, monthly charts and DOH follow the selection in both units. Town and brand retain independent selections through metric, unit, sort and hierarchy changes. Each month uses its own latest saved snapshot and status; accepted plans refresh category facts while frozen quantities and prices stay unchanged. Existing completed runs acquire category data from their own private snapshots on first load. Linked evolution and Show data retain the selected category boundary.

In **brand-status** and **town-status**, **RSL group** is a checkbox dropdown, initially set to All. Deselecting a group removes its column and excludes it from row and footer totals, percentage denominators, selected-metric trends, monthly charts, DOH and linked evolution scopes. Clear the RSL filter to restore all groups. Town and brand keep independent selections when changing metrics, units, sorting or hierarchy. DOH counts demand once per town-parent with stock in the selected groups.

In **brand-status** and **town-status**, **Sort by** offers the displayed metric's total, explicit Stock/Exposure/LND FC totals, each RSL band's Stock/Exposure/LND FC, DOH and Name. The adjacent direction button switches high/low or A/Z. Explicit metric sorts keep their measure when the displayed metric changes, so Stock can remain visible while ranking by **>10M Exposure** or **>10M LND FC**. Sorting follows the current filters, BDT/KL units and displayed snapshot, within each level of the hierarchy; missing values come last and equal amounts sort alphabetically. Deselected RSL bands cannot be used for sorting; deselecting the sorted band restores the displayed metric's total, high to low. Column-header clicks synchronize the controls. Town and brand keep separate selections. DOH sorts the latest saved stock cohort, including in historical detail views.

In **brand-status** and **town-status**, **Exposure** mode treats each cell as 100% of that cell's exposure, including **>10M**. Exposure uses the same light red as Stock mode's Exposure tail. The darker red segment has width = L&D FC ÷ that cell's Exposure. Its tooltip labels this denominator explicitly. **<3M** cells remain unshaded in every mode. Data labels are aligned inside the left edge of each status-report cell. **L&D FC** mode shows plain values without colour coding. **Stock** mode retains its RSL colours: each nonzero **>10M** bar spans the full cell and represents that cell's stock, with a light red Exposure tail and red L&D FC tip, each divided by that cell's stock. Hover an RSL cell for all three values. Displayed values, the trend line and the rightmost first-to-last-month amounts follow the selected metric and units, including the total row. DOH continues to describe stock cover.

The status tables are built to scroll smoothly on slow machines. Their rows have no hover highlight, the RSL bars and the Exposure-mode L&D segment are drawn as cell backgrounds rather than layered elements, and the cell tooltip pauses while the table scrolls and returns on the next pointer movement. Keep new cell decorations as backgrounds of the value cell: positioned children in every cell make each scroll frame re-test thousands of boxes under the pointer.

Reports render on first visit and refresh when their unit or scope changes. Status and movement expansion inserts or removes the affected child rows while keeping the other rows in place. Filter vocabularies and hierarchy aggregates are reused for unchanged scopes, and Overview resizes its charts without rebuilding the whole report. Run polling pauses in hidden browser tabs; while visible it checks every 2.5 seconds for active jobs, every 5 seconds in an idle upload workspace, and every 15 seconds in other views.

Dashboard HTML embeds compact, versioned STATUS and SERIES facts, including DOH pairs, and expands them in the browser when needed. The canonical `data.json` and frozen report files retain their existing format and values. `ui/payload_codec.py` packs the HTML data and restores saved pages for re-rendering; `ui/payload_codec.js` lazily decodes the same format, while older verbose pages remain supported. Restart the app server and refresh the browser after updating these rendering changes; completed runs keep their frozen calculations.

In **rescue**, **rebalance** and **loading-watch**, right-click an **Exposure** or **LND FC** cell and choose **Show evolution**. The chart carries the row scope, units, report date and the report’s RSL group (3M–6M, 6M–10M or >10M). The same action works on Stock, Exposure and LND RSL cells and totals in **brand-status** and **town-status**. Stock opens closing-stock evolution by RSL, preserving Good stock and Unclassified within the selected categories; totals retain the selected RSL groups. Within the Sankey, right-click a category or band and choose **Show RSL evolution**, or right-click an RSL group or band and choose **Show category evolution**. You can drill further within either selected view; **Back** restores the preceding graph, and Close returns to the report. Keyboard menus use **Shift+F10**. Any node or band also offers **Show data**, a full-screen brand-status view (Brand → Parent → Town by default, reorderable) limited to the rows behind that selection, at that node's snapshot month and scaled to the traced amount; see `docs/inventory-evolution.md`.

Overview, status reports and ordinary Exposure/LND evolution share frozen snapshot amounts. Known positive or uncertain risk on a Good-labelled row appears as Classification conflict; unknown labels remain Unclassified. Per-unit missingness and tiny drawing omissions are disclosed. Classification-only transfers do not create numeric growth or reduction, and observed reductions do not prove plan success. The >10M cohort retains its separate membership rule. See [Inventory evolution](docs/inventory-evolution.md) for scopes, lenses, units, CSV export, API routes, caching and validation.

The server binds to localhost. Large HTML dashboards are gzip-compressed when the browser accepts gzip, so previews and live runs share the same delivery path without a separate preview server. For another device, use the `preview` helper's tailnet-only proxy mode. No authentication is included: keep the writable app on the trusted tailnet. Override `FSNE_RUNS_DIR` and `FSNE_HISTORY_DIR` with absolute paths when needed. A mounted URL such as `/fsne-app/` is supported.

## Sidebar

Press `[` or choose **Collapse** to shrink the sidebar to its icon rail; the width stays fixed and the choice is remembered. The collapsed rail keeps the main report shortcuts under **Reports**: **O** overview, **S** total-stock-movement, **T** town-status, **B** brand-status, a Sankey icon for inventory-evolution and **N** not-actionables. Other reports and action plans are reachable from the expanded sidebar.

**Update** and **Quit FSNE** sit directly below **Storage** and remain accessible as icons in the collapsed sidebar. Quit asks for confirmation, cancels active work where safe, lets entered file publication finish, then stops the backend for all open FSNE windows. The page becomes inactive and shows shutdown status; you can close the window afterwards. A cancelled prompt leaves the backend running. Static HTML pages disable both server controls.

## BDT display units

Every monetary report has a **BDT / KL** switch. Selecting BDT reveals a **Cr / Lac** child toggle inside the selected BDT segment: 1 Cr = 10,000,000 BDT and 1 Lac = 100,000 BDT. Cr is the default; the browser remembers your choice across reports, chart overlays and reloads. Selecting KL hides the sub-toggle and retains the BDT preference for when you switch back. Sales-push quantities remain in KL.

The setting changes displayed amounts, chart axes, tooltips and unit labels. Saved calculations, prices, percentages, DOH and filter thresholds retain their original values. Report CSV files retain base BDT/KL columns; inventory-evolution CSV follows the selected display scale with an explicit `amount_cr_bdt`, `amount_lac_bdt` or `amount_kl` column.

## Report filters

Detailed reports use three connected value filters: **Brand**, **Parent SKU**, and **Town**. Open a dropdown, search names or parent codes, and check the values to include. **(Select All)** toggles the displayed values; during search it applies to the search results. **Add current selection to filter** combines search results with the previous selection. **OK** applies changes; **Cancel**, Escape or clicking outside discards them. An empty selection cannot be applied. Use **Clear filter from…** for one field or the × button to clear the three fields.

Values within a field combine with OR; fields combine with AND. Each dropdown offers values matching the other two fields and the report’s month, RSL or review controls. Existing selections are retained when another filter excludes them, so incompatible selections show an empty result instead of silently broadening the report. Filters persist when changing units, sorting or hierarchy and remain separate between reports. Table totals, related charts, DOH explanations, evolution scopes and connected CSV exports follow the selected facts. The batch-wise report remains a top-400 preview; its filters and filtered cards apply to that preview population. The national Overview retains its national scope. Inventory evolution uses the same dropdown interaction for its additional Material and RSL fields.

In **total-stock-movement**, choose **Brand → Parent → Town** or **Brand → Town → Parent** to expand the same filtered facts in either order. Each order retains its own expanded rows. All brands in the selected scope are included, with no minimum amount cutoff. Totals include collapsed rows; CSV includes every hierarchy level, Town and the selected measure in both BDT and KL. The compact metric dropdown switches between **Net reduction %**, **Net change %** and **Amount**; its adjacent help follows the selected percentage. Clear individual fields from their dropdowns, or use the formula bar to clear the full scope.

The measure dropdown offers **Total stock**, **Exposure** and **LND FC**, using the saved quantities and prices independently in each unit. First open selects **Exposure**, **Net change %**, **Actionable** mitigation category and all RSL groups except **>10M**. Switching to **Total stock** selects all categories and all RSL groups; switching to **Exposure** or **LND FC** restores the Actionable/shorter-RSL preset while preserving Brand, Parent SKU and Town. Redraws and revisits retain subsequent edits. A missing saved measure column makes that measure unavailable with a reason.

**Mitigation category** is a searchable checkbox dropdown of the six standard stock categories (**Actionable**, **Non actionable**, **Incorrect stock**, **Good stock**, **Classification conflict**, **Unclassified**), matching brand-status, town-status and inventory-evolution. All six categories stay visible across every measure and RSL selection (so selecting **Good stock** under **Total stock** shows Good stock movement, while selecting it under **Exposure** honestly shows zero/empty when Good stock has no exposure). Movement applies the filters to each snapshot’s own classifications. Each opening equals the preceding selected closing; scope exits count in Reduction and scope entries in Increase. Transfers between selected groups cancel. Gross movements are recomputed at each hierarchy scope, so child Reduction/Increase values need not sum to the parent’s; opening, closing and net change remain additive. The waterfall’s **What changed** detail separates continuing-batch amount changes, scope transfers and new/absent physical keys. Existing completed runs acquire endpoint facts from their private snapshots without recalculating frozen reports. See [continuous movement accounting](docs/movement-waterfall.md).

**Total stock** replaces percentages in the earlier-month columns with closing amounts for the selected measure in Cr/Lac BDT or KL. The table layout, latest-month breakdown, overview amounts and reduction average stay the same. Clicking a numeric movement cell opens its waterfall; right-clicking an eligible monthly cell or using Shift+F10 opens the shared evolution menu for the row and selected filters. Evolution shows saved-snapshot context at that comparison’s closing date. Its chart does not trace the waterfall’s matched-batch cohort; the context note explains that distinction, including when the source cell is an opening balance.

Town-level stock movement and action-plan cohort projections are derived from saved snapshots. Opening an older completed run adds these derived fields without changing its frozen report calculations or prices. After updating, restart the app server and refresh the browser to load both the filter data support and the new controls.

### Quick filter

Every report table with these dropdowns (total-batch-wise, transfer-candidates, sales-push, total-stock-movement, brand-status, town-status, the action-plan pages and not-actionables) also has a quick filter in its formula bar. Inventory evolution and **Settings → Global filters** use the same compact ƒx pane in their existing filter row or header. It sets the same filter controls, so the dropdowns, totals and exports always agree with it. The small **?** help icon opens a contextual quick filter guide; its Try examples use the open report, chart or catalog. The report header icon is hidden on Overview.

- **Type:** press `/`, click the formula bar, or type a letter (`!`, `^` or `*` too) while the table has focus. Already-applied filters stay in the **ACTIVE** strip at the bottom of the pane so the input opens clean (click `×` to drop an active chip or click a chip to edit its text; typing a new field combines with AND, an exclusion narrows the same field, and a positive value replaces it). `bpcno,shmp+sylhet` or `bpcno or shmp in sylhet` means (Brand containing BPCNO or SHMP) and Town Sylhet: `,`/`or` is OR within one field, `+`/`and`/`in` is AND, and `!word` (including space-prefixed mid-query `!word`, while hyphens like `BPCNO-LP` are always literal), `not`, `except`, `without`, or `excluding` excludes (English group negators like `all jfb except soap, wash` apply across `,`/`or` within that group and reset after `+`/`and`/`in`). Wildcards (`*`, `?`), start/end anchors (`^`, `$`), plain-English pattern phrases (`brands starting with bpc`, `skus ending with 200ml`, `skus containing (f`, `brands not starting with bpc`), and case-insensitive regular expressions (`sku:/(100|200)ml/`, `brand:/^(bpc|jfb)/`) select multiple matching values without silent truncation; invalid or unsafe regexes show an inline diagnostic instead of crashing. Quote a name that itself contains `+`, `,` or keywords (`"SAF ACTV+ 100G"`, `"JFB TPST GEL OR 100TK 48X45G"`); picking a suggestion adds the quotes. Words match by prefix, contained text or one typo; `"Exact name"` names one value and `town:`, `brand:`, `sku:`/`parent:`, `cat:` or `mit:` force a field (carried across `,`/`or` in the same group). Pills, suggestions and exact row count update instantly as you type without reflowing or redrawing the table; Enter applies once, Esc cancels immediately. Tab switches the field of an ambiguous word or pattern, or applies the suggested fix when the bar warns (for example two brands joined by `+`). Two fields joined by `,` or `or` cannot be expressed as dropdown values, so the bar warns instead of applying them.
- **Select:** Ctrl+click (⌘+click on Mac) cells, Shift+click a block, click a row number for the whole row, Space for the clicked cell, or Alt+click a tree row for its own level only. Then **F** keeps the selection (hold F to peek, tap F again to flip between filtered and everything), **X** excludes the clicked values, **+** adds them to the current filter. Plain click still opens each table's details.
- **Chips:** the formula bar lists each field's filter; click one to edit it, × or Backspace removes one, Shift+Backspace clears all. Ctrl+Z / Ctrl+Shift+Z (Ctrl+Y on Windows and Linux) undo and redo any filter change in that report, including dropdown changes.

On tables, Ctrl+click (⌘+click on Mac), Shift+click, Alt+click, row numbers and Space keep their cell-selection meanings. In the Evolution and Settings panes, the same modifier selection works on catalog suggestions; **F** keeps, previews and toggles selected values, **X** excludes them and **+** adds them. Counts report matching saved rows or snapshot rows rather than chart amounts. Evolution quick filters stay inside the report's inherited dimensions, category, RSL and date bounds; the cohort lens omits RSL. Settings Enter stages choices only. The existing **Apply** button saves the global scope, and Reset still needs Apply.

Keys act only while a report table or the applicable filter pane has focus, never inside text boxes. Ctrl/Cmd+Z and Ctrl/Cmd+Shift+Z (Ctrl+Y on Windows/Linux) undo and redo filter changes, including dropdown edits. Browser shortcuts such as Ctrl+K/E/P/F/L, Ctrl+1–9 and Shift+Esc retain their normal behavior. The shared parser lives in `ui/quick_filter.js`; the catalog pane controller lives in `ui/quick_filter_pane.js`. Focused regressions are `tests/quick_filter.test.cjs`, `tests/quick_filter_pane.test.cjs`, `tests/quick_filter_controller.test.cjs`, `tests/global_filters.test.cjs` and `tests/evolution_page.test.cjs`.

## Not-actionables

**Reports → not-actionables** lists stock explicitly marked `Not actionable`, across all RSL bands, with Stock, Batches, RSL and Action-plan remarks in its expandable table. Expand Brand → Parent SKU → Town → Batch, select Brand, Parent SKU and Town in the searchable multiselect dropdowns, filter by RSL, switch BDT/KL or export matching batches to CSV. Accepted action plans refresh the population; earlier months retain their own values and prices. Existing completed runs load the report from their private snapshots on first visit. See [Not-actionables](docs/not-actionables.md) for the selection rule and lifecycle behavior.

## National overview

**Reports → Overview** is the national stock view. The selected saved month controls the stock total, RSL table, four stock-trend cards, and the three lower panels (brand risk drivers, prior-month plan clearance, and Exposure/LND FC trends). Choose a month in the header or on the national stock chart; the header also supports left/right arrow keys. BDT/KL changes the displayed amounts and all ratios are calculated from those amounts. Refresh the browser to pick up template-only Overview changes; no server restart is needed.

- The hero table has one row per RSL group and a Total row. Stock percentages use national stock; Exposure and LND FC percentages use that row’s own stock.
- Each RSL card shows stock, its share of national stock and its change from the previous saved month. Trend lines use a separate scale per card, with subtle month labels and peak/trough values.
- **Top Brand Risk Drivers** (bottom-left) lists the six brands with the highest positive **Exposure**, descending, for the selected month and BDT/KL unit. Each full light-pink bar represents that brand’s own Exposure; the dark-red segment is **LND FC ÷ Exposure**. Equal bar lengths represent different amounts, shown explicitly in the **Exposure** and **LND FC** columns. The card labels its unit and bar meaning, and each brand opens its detailed breakdown. It has no grey remainder, concentration summaries, stock ratios, town counts or ranking toggle.
- **Did [PrevMonth]’s plans clear it?** (bottom-middle) summarizes the `Resolved/Reduced` flows from `inventory-evolution` by mitigation category, comparing the selected month’s clearance rate against its historical average and linking directly to **inventory-evolution**. The small funnel/count selector beside the plan-column heading includes checked categories and excludes unchecked ones; **All**, **None** and **Reset to all** apply immediately. Rows, the headline total and its clearance percentage follow the same selection. Exclusions stay local to this card and survive month, metric and unit changes during the session. The brand-risk card and the trend cards retain their national scope. Its dropdown floats over its own rows within the card; click outside or press Escape to close it. Switch between **Exposure** and **LND FC**; data loads lazily from `/api/evolution/{exposure|lnd}?unit={bdt|kl}` (or the active run’s evolution route).
- Two small trend charts sit stacked on the bottom-right: **Exposure trend** (total Exposure, with the > 10M group’s Exposure as a second line on the same scale) and **LND FC trend**. Both mark the selected month and label the peak and trough.
- Every visual drills down into a full-screen overlay without leaving Overview:
  - Hero KPI/RSL cells (cell-level Stock, Exposure, or LND FC), RSL card headers, Top Brand Risk Drivers rows (auto-expanded one level in color-coded Exposure mode), and Exposure/LND FC trend headers/legends open a scoped **brand-status** / **town-status** overlay (`Brand → Town → Parent` by default, switchable inside the overlay; **All stock categories** by default so totals match Overview).
  - Clicking any month slice on the four RSL trend charts, Exposure trend, or LND FC trend opens that clicked month’s snapshot directly.
  - The status overlay includes a **BDT / KL** unit toggle that inherits from and stays synced with the page.
  - Clicking any category row in **Did [PrevMonth]’s plans clear it?** opens the **inventory-evolution** Sankey overlay scoped to that plan category node (keeping the active lens and unit, with **← Back to categories** and **Back to overview**).
- Stock changes are neutral. Falling Exposure/LND FC is green and rising is red.
- The layout fits widescreen laptop viewports without scrolling in light mode.

Saved months retain their own prices. Stock, Exposure and LND FC in a historical row must use the same batch price. Newly calculated reports use the uploaded shelf-life file’s `DB Landing value`; earlier settled snapshots and completed runs are not repriced when a new month is calculated. See [stock valuation](docs/stock-valuation.md).

## Sample data

The sample files and reference workbook are available separately as [fsne-sample-data-v1.zip](https://github.com/1am2syman/fsne-tool/releases/download/sample-data-v1/fsne-sample-data-v1.zip). Download and extract the ZIP into the repository root so that `sample_input/` and `sample_output/` sit alongside `README.md`. These directories are ignored by Git. The archive's SHA-256 is `688a8acdf6fb126184cdebef60a68ea67a3f28e272dfdbe2f1db81dfd90977f9`.

The app's upload workflow does not require these samples. The sample report, static dashboard build, full sample comparison and tests that use the real sample do require them.

## Generate the inferred final sample report

```bash
uv sync
uv run python -m src report --data-dir sample_input --output output/inferred_report.xlsx
# Verify raw rates against the reference, reporting valuation and queue differences:
uv run python -m src.compare_report --legacy --output-dir output/legacy-compare
```

`src/report.py` infers the missing final calculation layer from the supplied sample, without reading reference data during generation. Its raw-rate comparison checks all 27,891 rows and 30 columns; valuation and the approved queue correction differ explicitly from the reference. Exposure and LND FC now use the same 90-day selling queue, so Exposure cannot be below LND FC. Rotation req uses that queue at 2× rate. Saved reports retain their original figures, so comparisons across the first corrected month include a method change. Production rates also apply seasonality-aware upper-tail winsorization, so rate-dependent outputs intentionally differ from the original reference. See [docs/inference.md](docs/inference.md) for original formulas and [docs/run-rates.md](docs/run-rates.md) for the adjustment policy, audits and DOH column.

This is sample-matched inference, not a verified translation of the missing original formulas. Historical measures shown in `measures.png` require prior-period inputs that are not supplied.

## Run individual translated queries

Install [uv](https://docs.astral.sh/uv/), then:

```bash
uv sync
uv run python -m src soh_db --data-dir data/current --output output/soh_db.parquet
uv run python -m src.history --history-dir data/history --output output/history.csv
uv run python -m src.run_rate_parent --data-dir data/current
# Equivalent installed entry point:
uv run fsne-queries starting_date --data-dir data/current
```

Use any query name from the table with `python -m src QUERY`. Individual scripts run as modules (`python -m src.ph`), not `python src/ph.py`.

Default layout (input files are not bundled):

```text
data/
  current/                 # replacement for Excel Table2.final_path
    PH_FG.xlsx
    sec_sales.xlsx
    shelflife.csv
    config.xlsx
  history/                 # replacement for Excel Table2.history_path
    2025-01.xlsx
output/
```

All relative input/output paths are resolved with `pathlib` against the repository root derived from `__file__`, independent of the working directory. Absolute overrides are also accepted. No Excel `Table2` or Windows drive paths are required. Outputs support CSV, Parquet and XLSX; omit `--output` to print a preview.

## Python use

```python
from pathlib import Path
from src.soh_db import build

stock = build(Path("data/current"))
```

Each query exposes `build(...)` for file loading and dependency resolution, and `transform(...)` for already-loaded Polars DataFrames. `soh_db.transform(source, hierarchy, rates)` takes its dependencies explicitly; `run_rate_town.transform(source)` accepts the parent-rate result.

## Transformation behavior

- The translated query modules use native, chained Polars lazy expressions for filters, casts, text operations, aggregation, deduplication and joins. They avoid pandas, Python row loops, `map_elements`, `map_rows`, and row-wise UDFs; Python iteration handles filesystem/workbook metadata, column expressions and the single header row. Other application modules may iterate over aggregated results when assembling views.
- Run rates clamp negative sales **before** monthly aggregation, then conservatively winsorize isolated positive spikes after a leave-one-town-out product/month seasonal adjustment. Sparse histories and ambiguous peaks are preserved. The adjusted sum is divided by the **global** distinct month count; missing pair-months count as zero. Raw `sec_history` is unchanged. See [the complete policy](docs/run-rates.md).
- Headers are promoted once after source concatenation, matching the M scripts. Only `history` explicitly removes repeated header rows. Other sources containing repeated headers can therefore raise conversion errors, just as the original queries do; they are not silently cleaned.
- `ph` fills missing parents with material codes and keeps the first duplicate material. Files use sorted recursive paths for deterministic selection; M's unspecified folder/deduplication ordering may choose a different duplicate.
- `soh_db` uses left joins (including null-key matching). Its batch key lowercases town names without replacing spaces. `sec_history` additionally replaces spaces with underscores. These intentionally different source rules are preserved.
- Stock filtering preserves the original pre-cast literal comparison: CSV `"0"` is removed, but `"0.0"` is retained. The subsequent M comparison of a text cell to numeric `0` does not remove it.
- `history.batch_index_short` removes the two rightmost hyphen-delimited suffixes. `Expiry Date` remains an integer in `history`, but is a date in `soh_db`.
- Numeric conversions are strict; Int64 conversions use half-to-even rounding. Nulls are retained. Dates accept ISO dates/timestamps, US month/day dates, `DD-Mon-YYYY` / `DD-Mon-YY`, `Mon-YYYY` (first of month), and Excel serial days (1899-12-30 epoch). Invalid non-null dates raise errors. The M scripts omit culture; ambiguous dates use **en-US**, which may differ from your Excel locale.

## Excel boundary and limitations

Polars' Calamine reader handles worksheet/table data. `openpyxl` is used only to discover named tables in modern workbooks, not to transform rows. Legacy `.xls` / `.xlsb` worksheets are supported by Calamine; `config_table` discovery requires `.xlsx` / `.xlsm`. Cached formula values must be available: Python does not recalculate Excel formulas.

Exotic named ranges, Excel-specific error cells, quoted hyphens inside history batch identifiers, and 1904-date-system numeric serials are not emulated. Inputs containing these need workbook-specific validation. The date epoch and locale can be adjusted in `src/io.py`.

The optional sample download supplies the inputs and final reference report in `sample_input/` and `sample_output/`. Tests cover synthetic boundaries and generated Excel/CSV integration; `src.compare_report` checks the complete real sample and Excel serialization. No independent second-period reference or original final formulas are available.

## Verify

The type checker uses the project's `.venv`. After `uv sync`, run `uv pip install pytest` to make the test imports available there; `uv run --with pytest` provides pytest only for that command.

```bash
uv run python -m unittest discover -s tests -v
uv run --with pytest python -m pytest -q tests/test_fsne_month.py tests/test_form_config.py tests/test_upload_samples.py tests/test_onboarding_must_have.py tests/test_server.py tests/test_run_rates.py
uv run python -m unittest tests.test_saved_report_cache tests.test_history_parquet -v
uv run python -m unittest tests.test_history_inspector tests.test_storage_api -v   # history verification, Parquet explorer and regeneration
uv run python -m unittest tests.test_action_plans -v
uv run python -m unittest tests.test_updater tests.test_app_controls tests.test_launcher_storage -v
uv run python -m unittest tests.test_boot -v   # boot handoff, window concealment and maximized launch
POLARS_MAX_THREADS=2 uv run python -m pytest tests/test_global_filters.py tests/test_filter_data.py tests/test_movement.py tests/test_server.py -q
uv run python -m unittest tests.test_payload_codec -v
POLARS_MAX_THREADS=2 uv run python -m unittest tests.test_global_export -v
node --test tests/global_export.test.cjs
POLARS_MAX_THREADS=2 uv run --with pytest python -m pytest -q tests/test_quick_filter_facts.py tests/test_global_filters.py tests/test_upload_samples.py
node --unhandled-rejections=strict --test tests/quick_filter.test.cjs tests/quick_filter_pane.test.cjs tests/quick_filter_controller.test.cjs tests/global_filters.test.cjs tests/report_filters.test.cjs tests/evolution_page.test.cjs tests/evolution_context.test.cjs tests/evolution_layout.test.cjs tests/evolution_retry.test.cjs tests/evolution_trace.test.cjs
uvx ruff check src tests ui server
uvx pyright --project pyrightconfig.json
```

The focused pytest checks cover FSNE-month detection, previous-month sales validation, month-end and year rollover, upload persistence and calculation integration. The history tests cover settlement and reopening, first-use Parquet repair, full-record caching after projected reads, reuse across runs, concurrent readers, preservation of supplied Parquets, and failed-write cleanup. Filter regressions cover connected catalogs, Excel selection/search behavior, persistent global include/exclude rules, exact material history, empty scopes and calendar gaps, local/global intersections, frozen movement reconciliation in both units, completed-run upgrades and filtered DOH/evolution scopes. Overview regressions in `tests/overview.test.cjs` verify hero table percentages, `Top Brand Risk Drivers` top-six Exposure ranking across towns and RSL groups, per-brand LND FC/Exposure bar proportions, amounts, selected months, KL and empty states, and `Did [PrevMonth]’s plans clear it?` evolution link parsing, monthly vs average clearance rates, KL litre-to-KL scaling, category exclusions and headline denominators, reset, selection persistence across months/lenses/units, and empty-plan or empty-selection states. Status regressions in `tests/status_cells.test.cjs` verify that the trend and first-to-last-month amounts use the selected metric in rows and totals, including missing snapshots, zero amounts and scoped month endpoints. Status sorting regressions in `tests/status_sort.test.cjs` cover explicit metric totals and RSL sorts, direction and header synchronization, filters, units, historical snapshots, missing values, DOH and hierarchy state. RSL regressions in that suite and `tests/stock_categories.test.cjs` check hidden columns, footer and evolution-column alignment, filtered totals across every hierarchy and metric in both units, DOH demand counting and preservation of saved facts. UI validation uses light-mode screenshots at widescreen laptop widths; use `validation-artifacts/` for temporary screenshots and browser evidence, then remove task-owned artifacts before delivery. The `tests/e2e_*` suites are separate and are not required for UI-only work.

Workbook export regressions reopen the downloaded XLSX and check the report sheets, global filter scope, native PivotTable fields and totals. Browser checks cover the download action. Interactive measure and unit changes and row expansion were verified in LibreOffice Calc.

Payload codec regressions cover Python pack/unpack and saved-page re-rendering, Python-to-JavaScript decoding, lazy buffer release, null versus zero, both units, calendars longer than 32 months, and fallback for unknown facet fields. The cross-language Node checks require `uv` and the project's Python dependencies.

Desktop startup regressions in `tests.test_boot` cover the boot server, its handoff to the app server, the native-shell launch command, and the shell window class and exit-message names shared with `FSNE.exe`. Native window behavior (splash, tray, fullscreen) needs a run on Windows.

Updater regressions cover consent, approved-file checks, restart settings, failed handshakes, launch diagnostics, `cmd.exe` lookup without `PATH`, and post-update restart verification. On Windows, `tests.test_updater` also starts the shipped `cmd.exe` helper without `PATH` and verifies its ready handshake. That test terminates its own helper before any installation; it does not exercise a complete update and restart. The native helper test is skipped on other platforms.

## Rebuild generated outputs and the UI

For a template-only change (`ui/template.html`, `ui/onboarding.js`, `ui/doh_overlay.js`, `ui/report_filters.js`, `ui/quick_filter.js`), a completed live run picks up the current template on reload and keeps its frozen data. For the bundled sample, re-render an existing built page without recalculating the pipeline:

```bash
uv run python -m ui.rerender ui/index.html
```

`ui/index.html` must already contain sample results; `--html PATH` selects another output file. This command intentionally rejects a completed run’s page, which must retain its run identity through the live server. If the sample page is absent or report data changed, use the full build below. On a memory-constrained server, set `POLARS_MAX_THREADS=2` for the build and run it in the background.

Only the final report files in `output/` (`inferred_report.*`, `comparison.*`, `current_measures.json`) and the sources are tracked.
Everything else is regenerable and gitignored: the other `output/*` files, `output/legacy-compare/`, `ui/index.html` and `validation-artifacts/`.

```bash
# 1. optional movement exports from the saved reports in history/
uv run python -m src movement_series  --history-dir history --output output/movement_series.parquet
uv run python -m src movement_parents --history-dir history --output output/movement_parents.parquet
# 2. adjusted report + run-rate/transfer/sales-push outputs + ui/index.html
uv run python ui/build.py
# 3. serve the dashboard and its run API together
uv run python -m server --port 8770
# On a preview host, publish this localhost server with the preview helper:
# preview --proxy 8770 fsne-ui
# An optional static copy can display saved reports, but cannot run the upload API.
# cp ui/index.html ~/previews/fsne-ui/index.html
# optional: parity of the original unadjusted formulas (separate output dir)
uv run python -m src.compare_report --legacy --output-dir output/legacy-compare
```

`ui/build.py` also writes `run_rate_audit.parquet`, `run_rate_flags.csv`, `run_rate_impact.json`, `run_rates.parquet`,
`legacy_report.parquet`, `transfer_comparison.parquet` and `current_measures.json`. See `docs/run-rates.md`.

## total-stock-movement (LM vs CM, by brand)

```bash
uv run python -m src movement --history-dir history --output output/movement.parquet
uv run python -m src movement_series --history-dir history --output output/movement_series.parquet   # last 6 months, every brand
uv run python ui/build.py   # embeds the series in ui/index.html (brand x month heatmap)
```

`src/movement.py` uses columnar Polars joins and aggregations over **all saved stock**. The latest snapshot in each calendar month is selected before comparing the last two months (`movement`) or the last six comparisons (`movement_series`). Planning labels do not filter the calendar or stock population. A single snapshot has closing stock but no available opening balance or reduction percentage.

A CM batch is a *new inclusion* when its physical key (`batch_index` minus two validated numeric price suffixes) is absent from **all LM stock**. Non-price hyphenated batch segments remain part of the key. `Net reduction on existing batches = LM stock − CM stock on keys present in LM`; `Net reduction % = Net reduction / LM stock`. Negative reduction means existing keys grew. `Net change % = (CM closing stock − LM stock) / LM stock`, including new keys. These are inventory differences, not proven sales or disposal. These optional legacy Parquet comparisons assign matched opening stock to the key's closing RSL group. The dashboard uses continuous selected-snapshot accounting instead: each endpoint retains its own classifications, and each hierarchy scope recalculates gross movements from matched endpoint amounts.

The dashboard derives its BDT and KL movement directly from private saved snapshots through `ui/movement_balances.py` and `ui/filter_data.py`; the optional Parquet movement exports are not build prerequisites. The global Excel movement sheet contains filterable, independently calculated hierarchy scopes in both units, for the dashboard default and all saved stock. It uses explicit scope rows instead of an additive gross-movement PivotTable; status sheets retain their PivotTables. Values retain saved precision and snapshot prices. Filters and CSV use the same facts, with CSV including both units for every month, brand, parent and total in the selected scope.

Regression checks cover status-only edits, monthly snapshot selection, units, filters and cached upgrades of provisional, accepted and settled runs. To run the Python suite, install pytest into the development environment with `uv pip install pytest`, then run:

```bash
POLARS_MAX_THREADS=2 uv run python -m pytest -q tests
node --test tests/*.test.cjs
```

The focused total-stock-movement regressions cover hierarchy insertion/sorting/CSV, hydrated defaults and presets, both saved measures and units, sparse or unavailable snapshots, exact raw filters, contextual evolution, cache upgrades, and Python/JavaScript payload codecs:

```bash
POLARS_MAX_THREADS=2 uv run --with pytest python -m pytest -q tests/test_movement.py tests/test_movement_data.py tests/test_movement_measures.py tests/test_filter_data.py tests/test_global_filters.py tests/test_payload_codec.py tests/test_movement_evolution.py tests/test_evolution.py tests/test_evolution_review.py tests/test_evolution_fixes.py
node --unhandled-rejections=strict --test tests/movement_*.test.cjs tests/payload_codec.test.cjs tests/bdt_units.test.cjs tests/evolution_*.test.cjs
```

These commands exclude the separately invoked `tests/e2e_*` scripts. For status UI changes, also validate a completed run in light mode at a widescreen laptop size. Keep temporary runs, exports, logs and screenshots in a task-owned temporary directory and remove them after validation; retain the maintained regression tests.

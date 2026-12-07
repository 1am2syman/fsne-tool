# Inventory evolution and report drill-downs

Inventory evolution follows saved inventory between report snapshots. Open **Reports → inventory-evolution**, or enter from a report cell to carry its measure and row scope into the chart. It reads saved figures without recalculating or repricing historical reports. Every open — the standalone page, a report overlay or a drill-down — starts scrolled to the latest months, so the newest flows are visible first.

## Open from a report

Right-click an **Exposure** or **LND FC** cell and choose **Show evolution**. In **brand-status / town-status**, **Stock** cells also offer this action. The action works on expanded parent/town rows and totals, including the same status tables opened from **Overview** visuals, historical month charts and evolution's **Show data** menu. Select a sheet cell and press **Shift+F10** for the keyboard menu.

| Report | Initial RSL scope |
| --- | --- |
| rescue | 3M–6M |
| rebalance | 6M–10M |
| loading-watch | >10M |
| brand-status / town-status | Clicked RSL column, or the selected RSL groups for a total; Stock, Exposure and LND are supported |

Stock cells open the existing **RSL** lens, which follows closing stock and includes Good stock and Unclassified within the report's category selection. Right-click a group or flow in that chart to choose **Show category evolution** or **Show data**. Exposure and LND cells open their respective mitigation-category lenses. Row-label cells do not have an evolution menu; use the arrows beside row names to expand the hierarchy.

The full-page overlay carries the selected measure, BDT/KL display, report date and available Brand, Parent and Town dimensions. When opened from town-status or brand-status, it also carries the Stock category selection (Actionable, Non actionable, Incorrect stock, Good stock, Classification conflict or Unclassified). This category boundary applies to each saved snapshot and survives Clear filters, further drilling and Back. Show data retains that boundary and lets its category dropdown narrow within it. Its dropdowns stay within that report scope: Town, Parent and Material options reflect the other active filters and the report date. **Clear filter from…** restores that field's report bound; **Clear filters** restores all opened report bounds; they do not broaden a brand or town drill-down to the entire company. Material options show the description and exact child code, and filter by that code. A total omits row dimensions that do not apply. The report RSL condition filters each saved snapshot at this first level. Closing the overlay returns to the report with its expanded rows, selection and scroll intact; the standalone evolution chart retains its previous filter state.

Status drill-downs open evolution through the month displayed in their table, retaining the selected measure, row dimensions, RSL and stock categories. **Back to data** returns to that table with its filters, expanded rows and scroll intact. When **Show data** sits above another evolution overlay, returning also preserves the source chart's selection and scroll. Tables behind a traced node or band show scaled quantities; their evolution action is labelled **Saved row history** and opens the saved history of the row dimensions and categories, which can include more stock than the traced portion.

A snapshot is closing stock for its report month and appears as the **next month’s opening**. For example, an August snapshot appears as September opening stock. The report date limits which saved snapshots are available.

Overview, status reports and ordinary Exposure/L&D evolution use the same frozen snapshot measures. New runs finalize their snapshot after final inference; existing completed runs rebuild derived views from private snapshots without recalculating historical amounts. Known positive risk on Good-labelled rows appears as **Classification conflict**; unknown labels appear as **Unclassified**, and neither removes known risk. Missing amounts remain unavailable with per-unit coverage. The >10M cohort keeps its separate membership rule and exclusion disclosure. See [Classification integrity](classification-integrity.md).

## Follow selected stock through RSL groups and categories

Right-click a mitigation category or flow band and choose **Show RSL evolution**. Right-click an RSL group or band and choose **Show category evolution**. The same menu works inside either selected view, so each further drill follows only stock from its parent selection. Keyboard users can focus a node or band and press **Shift+F10**. Clicking without opening the menu locks the highlighted flows.

These views keep the original measure (Exposure, LND FC or Closing stock), units, report date and Town, Parent, Material and Brand scope. The original RSL filter selects the first anchor quantity; it does not restrict that quantity’s RSL groups in other snapshots. Report category bounds continue to intersect that physical history at each snapshot, including when stock enters the selected category from an earlier excluded category. The backend resolves every step from complete source flows, independently of truncated hover summaries.

Blended Sales push/Rotation categories retain their selected share. If you select the Sales push half, returning to categories at that anchor still shows only Sales push. Other months use their saved classifications. Carry, exit and added bands retain their own conditioning. Later stock increases do not enter the selected quantity. Category drill-downs explicitly show **Good stock** and **Unclassified** where present, so switching from RSL does not drop part of the selection. Flow allocation describes the model’s batch-level proportional attribution, not physical tracking of individual items.

Selected views hide the lens and scope controls to keep the selection fixed. The toolbar shows the selection trail; hover it to read the full trail. **Back to categories** or **Back to RSL** restores the immediate parent graph, filters, selected node/band, keyboard focus, spacing and scroll. Back remains available during loading or after an error; **Retry** repeats the complete selected request. Superseded requests cannot replace the active view after Back or Close. A trail supports up to 32 selections; at that limit, go Back to choose another branch.

## Show data behind a node or band

Every evolution chart, including the standalone page, report-cell overlays and selected RSL/category views, adds **Show data** to the right-click menu for any node or band. It opens a full-screen overlay that is the brand-status page itself — same filters, metric, sort, expand, stock trend and DOH explanation — limited to the exact saved batches and classification shares behind the chosen node or band, aggregated into brand · parent · town rows after selection. Exact selected facts default to Brand → Town → Parent; the order selector also offers Brand → Parent → Town and Town → Brand → Parent. The metric starts on the chart's lens (Exposure, L&D FC or Closing stock).

The server resolves the same complete selector path as selected-history drilling. Month hubs, category nodes and exits use their own snapshot; carry bands, added stock and synthetic >10M entry nodes use the destination snapshot and its actual RSL distribution. A hub labelled Mar opening refers to the February closing snapshot. Several destination RSL groups remain several groups in the table.

Selected batch/month/category/RSL shares apply to all six saved BDT/KL measures before aggregation. Unselected materials and Good stock sharing a parent SKU cannot enter the table through parent-wide scaling. Trends use the selected quantity history; later growth stays excluded. DOH describes the latest selected stock using available current demand rates and retains missing-rate warnings. Exact table facts include tiny contributors omitted from hover summaries. Historical facts load on demand even when the dashboard embeds a shorter table history. **Back to chart** or **Esc** returns to the chart with its selection intact; the brand-status page keeps its own filters and view.

## Lenses, display and export

| Lens | Measure and grouping |
| --- | --- |
| Exposure | Exposure by mitigation category |
| L&D FC | Forecast L&D by mitigation category |
| Closing stock | All closing stock by category, including Good stock and Unclassified |
| RSL | Closing stock by RSL group, including good stock |
| >10M cohort | Eligible Exposure originating in >10M, retained while eligible |

The standalone chart offers **Brand**, **Parent SKU**, **Town**, **Material** and **RSL** filters, in that order. Each dropdown lists options compatible with the other selections and provides the same Excel-style search, checkboxes, Select All, **OK** and **Cancel** as the report filters. The compact **EV ƒx** pane shares those fields and inherited report bounds; Enter applies the quick filter to the chart without broadening its scope. Counts describe matching snapshot rows, not Sankey amounts. See [Quick filter](../README.md#quick-filter) for query and keyboard behavior. Empty selections cannot be applied, and incompatible selections remain visible until explicitly changed. See [Report filters](../README.md#report-filters) for search and clearing behavior. The chart keeps separate timeline columns even when filtered stock disappears and reappears in disconnected periods; label widths set a minimum column spacing so tight spacing cannot overlap adjacent labels. Ordinary Exposure/L&D includes known positive amounts across classifications. Good contradictions appear as Classification conflict. The >10M cohort retains its distinct eligibility rule; Closing stock and RSL include every category within the selected scope. **Entered selected scope** and **Left selected scope** identify changes caused by per-snapshot filter/category eligibility rather than changes in the underlying measure. Other increases name the chosen measure. BDT changes can include valuation effects at each snapshot's frozen price; Exposure and L&D changes can reflect forecast eligibility. These amounts are not proof of physical receipts. Sales attribution uses available secondary-sales inputs; missing months remain unavailable. **Other/unattributed reduction** is the residual after sales attribution, without evidence of a physical transfer. Ordinary Exposure/L&D decreases are labelled **observed reductions**, without claiming plan success or sales. An unknown earlier amount is labelled **Earlier amount unavailable**, and an unknown later amount is **Amount unavailable**; neither is a measured increase or reduction. Classification-only transfers do not change numeric totals. The footer discloses unavailable coverage, finite negative values outside the positive graph, and tiny amounts omitted only from drawing.

Report overlays and the standalone chart share the report's **Cr BDT / Lac BDT** scale or **KL** unit. BDT display divides the raw amount by 10,000,000 for crore or 100,000 for lac. API graph values are BDT or litres; API consumers must apply the published `unit_div` and `unit_label`, including division by 1,000 for KL, rather than treating raw `unit=kl` values as displayed KL.

**Export CSV** exports the current graph’s flow links, filter scope and report date. Selected views also include `selection_id`, `selection_month` (the latest anchor snapshot date) and the full structured `selection_path`. Amount column names identify Cr BDT, Lac BDT or KL.

## Runtime and API

- `src/evolution.py` loads saved history, classifies rows, builds flows and selected histories in both groupings, and caches graph/detail payloads.
- `ui/template.html` owns report-cell scopes, the dialog and lazy asset loading. Edit this template rather than generated `ui/index.html`.
- `ui/report_filters.js` owns the shared searchable checkbox dropdown and its draft/apply behavior.
- `ui/evolution/page.js` connects those dropdowns to bounded catalogs and owns data requests, selection state, Back navigation and CSV export.
- `ui/evolution/refchart.js` and `refchart.css` own the Sankey renderer and interactions. The adapted renderer is maintained here; no external generator is required.
- `server/app.py` serves the local assets and gzip JSON with ETag revalidation. Each run uses its own frozen `history/` and `input/`; sample endpoints use the configured shared history and bundled sample inputs.

The assets include D3 **7.9.2** and d3-sankey **0.12.3**, with their licenses beside the scripts. There is no runtime CDN dependency.

Run routes start at `/api/runs/<id>/evolution/`. Sample routes start at `/api/evolution/`. Both expose:

| Route suffix | Result |
| --- | --- |
| `filters` | Brand, Parent, Town, Material and RSL catalogs |
| `<lens>` | Graph summary |
| `<lens>/detail` | Lineage details for that graph |
| `<lens>/selection` | Selected history, alternating RSL and category grouping at each step |
| `<lens>/selection/detail` | Details for that selected history |
| `<lens>/facts` | Exact selected source rows, all six frozen measures, explicit snapshot/RSL context and a scoped status-table payload |
| `<lens>/rsl` | Original single-step category-to-RSL route |
| `<lens>/rsl/detail` | Details for the original single-step route |

Lens IDs are `exposure`, `lnd`, `stock`, `rsl` and `cohort`. Graph and catalog queries accept repeated `town`, `parent`, `material` (exact child code), `brand`, `rsl` and `category` (stock-category labels) values, and optional `as_of=YYYY-MM-DD`. The `filters` route intersects those conditions and returns arrays plus `material_labels` keyed by child code. Graph queries also accept `unit=bdt` or `unit=kl`.

Selected-history routes require `path`, a URL-encoded JSON array of 1–32 steps. Each step is either `{"node":"category:M2:sales_push"}` or `{"source":"category:M2:sales_push","target":"month:M3"}`. The first step refers to the base lens, and each subsequent step refers to the preceding selected graph. Grouping alternates automatically. RSL node IDs such as `category:M1:rsl:>10M` are passed intact; do not split IDs at `>`. A first-level selection from the RSL view with >10M hidden includes `"hide10":true`; hubs, categories, intake and exit nodes retain only their displayed population, and carry/added bands select only their visible destinations. The synthetic **Transitioned from >10M** source maps to its original >10M carry band with that flag. The legacy `/rsl` route accepts `selection`, the original category node/link ID. Graph and detail requests must use identical parameters. Cache identity includes the complete path. The facts route uses the same `path` and filters; its final selector may also be a month hub or outcome node. Clients send selectors, never trusted amounts. Summary and hover mixes describe their own saved snapshot; lineage entry attributes are not used as current RSL/exposure facts. Split physical rows retain their weighted RSL and exposure mixtures, conditioned on the category when selected. A failed lazy detail load can retry on the next selection without reopening the page.

Batch continuity uses the shared physical batch identity: Town, exact Material Code and the batch index without two validated numeric price suffixes. Distinct material codes remain distinct. Duplicate physical rows aggregate before allocation. Current `mitigation_status` and `action_plan` fields take precedence over their legacy aliases. Classification uses the same rules as status reports, with unknown labels retained as Unclassified. Each calendar month uses its latest eligible complete snapshot before row filters; identical duplicate snapshots are read once and conflicting duplicate snapshots produce an error. Evolution, movement and ordinary status reports share that complete-snapshot source check. Repeated physical rows within one snapshot remain valid and are preserved.

Parsed history lives in ignored `.cache/evolution/` (override with `FSNE_CACHE_DIR`). Graphs live under `output/evolution/cached/`, or the run’s `output/evolution/cached/`. Cache directory names include the input signature and complete report/selection scope. Input signatures track the authoritative Parquet record when present, Excel otherwise, and relevant secondary-sales files. A Parquet-only replacement invalidates both prepared data and graph caches. A schema or input change writes to a new directory; it does not require deleting the old cache first. Old root-level and `filtered/` graph caches are ignored after updating. Retention bounds ready directories where Windows permits deletion; locked old files and denied timestamp updates do not block a graph. Active reads and builds remain protected from eviction. Parsed-history cleanup also skips locked obsolete files. Cache generation never modifies saved reports.

After pulling an update, close the FSNE command window, start `start-fsne.bat` again, and refresh the browser. Existing runs are rebuilt into the new cache automatically; you do not need to delete runs, history or uploaded files. If a required file read/write is denied, the graph asks you to check the FSNE command window, where the traceback identifies the file and operation. This also covers reading run metadata before the graph builder starts. Close any other FSNE instance and retry; persistent errors may require correcting permissions on that folder.

`ConnectionAbortedError` / Windows error 10053 while sending a response means the local connection was aborted. It does not identify a file-permission failure or explain what aborted the connection. The server closes that connection without attempting another response. For a graph that still reports file access denied, capture the file-access traceback produced when you click **Retry**.

The server builds missing graphs on demand. `ui/build.py` also warms all lenses and units. To warm only evolution artifacts:

```bash
POLARS_MAX_THREADS=2 uv run python -m src.evolution --history-dir history --data-dir sample_input --output-dir output/evolution
```

Serve the normal app for interactive charts; a copied static HTML file does not supply the evolution API. For template-only updates, preserve existing sample data with `uv run python -m ui.rerender ui/index.html`.

## Verification

```bash
POLARS_MAX_THREADS=2 uv run python -m unittest tests.test_evolution -v
POLARS_MAX_THREADS=2 uv run --with pytest python -m pytest tests/test_evolution_fixes.py tests/test_evolution_review.py -q
node --check ui/evolution/page.js
node --check ui/evolution/refchart.js
node --unhandled-rejections=strict --test tests/report_filters.test.cjs tests/doh_summary.test.cjs tests/status_cells.test.cjs tests/evolution_layout.test.cjs tests/evolution_page.test.cjs tests/evolution_context.test.cjs tests/evolution_retry.test.cjs tests/evolution_trace.test.cjs
```

The regression suite covers intersecting scopes, units, report dates, full-path cache isolation, sample/run HTTP routes, exact forward/reverse/nested quantities, blended anchor shares, good/unclassified stock, >10M identifiers, and exclusion of later growth. Cache regressions inject Windows-style permission failures for obsolete files, retention, timestamps and required writes; they cover schema upgrades, warm-build reuse and active-read protection. These injections run on Linux and do not replace verification on a Windows machine. Selected-facts regressions cover exact materials and category shares, blended plans, contributors below the hover floor, all six saved measures, source/destination snapshot context, split-row tooltip mixtures, price-independent batch continuity, canonical monthly snapshots and history beyond the embedded table window. Review regressions also check category scope entries, Exposure/LND/cohort hub and exit provenance, hidden >10M hubs/intakes/exits, all six saved measures and duplicate-source agreement across status, movement and evolution. Page tests cover opening at the latest months, parent restoration, delayed facts and renderer-detail errors after selection changes, concurrent detail retries, 30-month branching traces, partial carry/exit conservation, Retry and CSV provenance.

Status-cell tests cover historical cutoffs, inherited category/material/RSL filters, menus inside modal dialogs and restoring source-page visibility. Page tests also cover restoring a nested chart's scope, selection, scroll and Show data callback. After template or evolution-script changes, refresh the browser and reopen a completed live run to load the updated UI while retaining its saved figures. Keep one-off browser scripts, fixture runs, screenshots and logs in a task-owned temporary directory, and remove them before delivery; retain the regression tests above.

For UI changes, validate at widescreen laptop widths. In both BDT and KL, check Exposure and LND from all three action-plan reports, including expanded rows and totals. Drill from a category and a band, compare the anchor to the selected quantity, then verify Back and Close restore their prior views. Include brand/town status cells, keyboard menus, CSV provenance, Retry and a delayed response after Back or Close. Capture and inspect screenshots. Mobile/tablet and `tests/e2e_*` are outside routine UI validation.

# Continuous movement accounting

The movement table, trend, waterfall and CSV show the selected saved balance at each snapshot. September closing is October opening when the selected filters are unchanged. Saved amounts retain each snapshot’s own price, forecast and classification; movement does not reprice historical reports.

For each physical batch key, apply global and local filters to the previous snapshot’s own dimensions and separately to the current snapshot’s own dimensions. An endpoint outside the selected scope contributes zero. Aggregate duplicate rows after evaluating membership, retaining legitimate differences in their dimensions. Match physical keys only after this aggregation.

For selected endpoint amounts A and B:

| Component | Amount |
| --- | --- |
| Opening | A |
| Carried over | min(A, B) |
| Reduction | max(A − B, 0) |
| Increase | max(B − A, 0) |
| Closing | B |

Sum the per-key components after calculating them. A rise on one key must not hide a fall on another. The same rule applies independently to Total stock, Exposure and LND FC, in saved BDT and KL. Finite negative values follow the existing nonnegative movement convention. Missing saved amounts remain null in endpoint facts; known amounts can be displayed with an explicit partial-data notice. A missing value is not evidence of a physical reduction. If only one snapshot exists, its closing is known; opening, movements, net change, reasons and percentages are unavailable. A known zero opening followed by positive closing is an entry; zero followed by zero is neutral. Zero-only scopes are omitted from both the catalog and hierarchy, while prior positive activity and unknown coverage remain visible.

## Scope changes

A selected 0.12 Cr batch moving from Actionable to Non actionable contributes its previous 0.12 Cr amount to Reduction in an Actionable-only view. A batch entering that view contributes its current selected amount to Increase. A category change and RSL change on the same batch count once. A physically absent key is distinguished from a surviving key that leaves the selected filters.

A batch moving from 3M–6M to 6M–10M contributes no movement if both groups are selected and its amount is unchanged. Moving to an excluded >10M group contributes a reduction. The same principle applies to brand, parent, town, material and global include/exclude filters.

The four waterfall bars remain Opening, Reduction, Increase and Closing. **What changed** shows a breakdown of Reduction into lower continuing amounts, scope exits and keys absent from the later snapshot. Increase separates higher continuing amounts, scope entries and new physical keys. These are accounting explanations, not proof of sales, disposal or plan success. Current remarks describe plans and do not establish transactions.

Net change % is (Closing − Opening) ÷ Opening. Reduction % is Reduction ÷ Opening. Percentages are calculated before rounding and unavailable when opening is zero or unknown. Amount trends use consecutive saved selected endpoints. Closing amounts must reconcile to the independently filtered saved snapshots.

## Hierarchy and exports

Each hierarchy node is a separate scope. Suppose an unchanged 0.12 Cr moves from Town A to Town B. Town A has a 0.12 Cr reduction; Town B has a 0.12 Cr increase. Their combined parent has neither movement because the transfer stayed inside that parent. Opening, closing and net change add across disjoint children. Gross reductions and increases depend on the scope boundary and are recalculated at each node in both hierarchy orders.

CSV uses the same scope calculation as the displayed table, including both units, dates, percentages and movement breakdown fields. It includes every hierarchy level regardless of expansion. Do not sum different hierarchy levels.

The global Excel **total-stock-movement** sheet provides explicit filterable scope rows for all three measures, both units, the dashboard default selection and all saved stock. Every total, brand, parent and town row is calculated independently. It deliberately avoids an additive gross-flow PivotTable, whose subtotals would count transfers internal to the combined scope. Filter **View**, **Level**, **Measure** and **Unit** to compare like scopes; do not sum child gross movements to derive a parent. Status sheets retain their native PivotTables. Known partial amounts carry missing counts for that node, unit and pair of endpoints. Total stock’s dashboard default already includes all saved stock, so it is exported once. Each scope and unit occupies one row, with dated column groups for its comparisons. Rows stream to the workbook; runs exceeding Excel’s sheet limit continue on numbered movement sheets with repeated headers. An excessive history window is rejected explicitly before Excel’s column limit can lose data.

## Data lifecycle

`SERIES.balance_data` version 1 stores dictionary-coded endpoint dimensions and numeric physical-key identities, each saved snapshot’s presence list, saved amounts, source-eligible remarks for each measure and per-unit source missingness. Physical presence survives global filtering so scope exits are distinguishable from vanished keys. Endpoint rows can retain different dimensions for the same physical key, avoiding arbitrary attribution through a first-row choice.

The lossless payload codec and series API slice preserve these facts. Completed-run upgrades derive them from the run’s private saved reports without changing frozen calculations, quantities or prices. Legacy comparison facets and optional Parquet exports retain their documented closing-classification convention for compatibility; current movement views use endpoint facts. An archive lacking usable private sources explicitly labels its fallback as a legacy comparison view and explains why adjacent bars may differ. The browser reuses its last two-unit endpoint tree for unit switching and CSV.

Python and JavaScript implement the same per-key scope projection. Cross-language tests, negative controls against the previous restated-opening method, scope-transfer fixtures, hierarchy tests, CSV/Excel tests, codec/global-filter checks and immutable-source checks cover the contract. UI validation uses light widescreen layouts.

## Investigation boundary

The original screenshot showed September closing around 0.18 Cr and October opening around 0.06 Cr. The observed gap is a net difference between the old opening bases, not a proven gross scope exit. Prior amounts of surviving scope exits minus prior amounts of surviving scope entries explain that restatement when endpoint dimensions are consistent. Exact attribution requires the original run, its active filters and unrounded September/October records. Synthetic fixtures reproduce the defect but are not presented as the screenshot’s actual batch decomposition.

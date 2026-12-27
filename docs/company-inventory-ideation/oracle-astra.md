# MBL company depot finished goods | Which stock needs a decision first?

**Recommendation for 6 December 2026** — Build one **dispatch deadline and exception ledger** first. Start with the lots behind the 28 February warning, the short-dated stock at DBBE and exceptions that prevent a decision. The first release can answer “how much must move, by when, and who can unblock it?” from ZFSNE alone. A demand forecast can follow once the primary sales extract is usable.

**Today’s ageing bands hide a concentration of upcoming warnings.** Only BDT 3,267,688.31 of unrestricted stock is already at or below 300 days. Another **BDT 122,868,387.73** reaches that warning in the next 90 days if still held. Of this, **BDT 98,245,199.67** reaches it on **28 February 2027** alone. Three materials account for 85.25% of that day's value. Ask Planning for a dated allocation plan for those three before making further production commitments. Dispatch into an overstocked distributor could simply move the problem downstream.

Stock valuations use the source row's `Value` as a per-unit amount. BDT is the currency basis specified in the brief. The sheet labels the fields `Value` and `Total Value` without a currency code. Confirm currency and valuation basis at upload. Neither realized savings, a provision rate nor a financial cost basis can be inferred from the workbooks. Modules overlap and their values must never be added. One crore equals 10 million BDT. All dates and findings refer to this snapshot.

## Priority by decision value, effort and readiness

Effort is relative. Small means a rule on validated stock, medium adds a new input or workflow, large requires a multi-location simulation and operational controls. Rankings reflect current data availability as well as potential impact.

| Rank | Decision | Evidence in scope, BDT | Owner | Effort and first usable result |
|---|---|---:|---|---|
| 1 | Set dispatch deadlines and minimum throughput | 98,245,199.67 at one warning date | Supply Planning | Medium, stock alone, **Phase 1 MVP** |
| 2 | Prioritize QA disposition by time remaining | 9,265,570.19 blocked | QA and Finance | Small for triage, medium with hold events |
| 3 | Resolve undated goods in transit before promising them | 14,060,013.96 | Logistics | Small for exceptions, medium with shipment records |
| 4 | Prevent earlier-expiring lots being bypassed | 25,152,297.45 in wide-spread unrestricted pools | Depot Ops | Small for pick review, issue log for proof |
| 5 | Set replenishment quantities from verified primary cover | 975,435.84 in the worked SKU across four depots | Planning and Sales Operations | Medium, needs mapping and complete sales |
| 6 | Retire old price packs and close promotions | 8,354,337.12 unrestricted in one potential predecessor | Trade Marketing | Small for discovery, medium with approved product relationships |
| 7 | Decide whether to transfer or cancel a replenishment | 29,768,104.57 in SKUs with unequal oldest lots | Network Planning | Large, needs lanes, orders and costs |
| 8 | Limit billing to downstream sell-through capacity | 96,822,931.05 unrestricted in three-source SKU overlap | Customer Development | Large, needs synchronized downstream evidence |

## What the files support

I read both Excel files locally with Python using stored cell values and inspected the pivot cache definitions. No cube refresh. The controls below use the displayed rows, including numeric zeroes. The report date comes from the supplied ZFSNE filename and brief, consistent with the month and age fields. Require an explicit as-of date in production.

### A. Reconcile stock before assigning risk

`zfsne_2026_12_06_(all_depot).xlsx` → `Data`, headers row 2, blank row 3, rows 4–761. There are 758 records, 246 material codes, 64,117,911 stock units and **BDT 369,816,791.70**. Parse comma-grouped text numerics. Columns M–Q sum to R and R × T equals U to the paisa on every row. Unpivot positive bucket quantities and multiply each by T before any grouping. In Quality and Returns both sum to zero.

| SAP depot | Rows | Unrestricted | Blocked | GIT | Total BDT |
|---|---:|---:|---:|---:|---:|
| DBBE | 309 | 152,326,233.50 | 7,925,118.97 | 12,771,319.76 | 173,022,672.23 |
| DB27 | 157 | 88,222,838.23 | 91,226.80 | 6,551,622.12 | 94,865,687.15 |
| DBBC | 147 | 42,658,939.52 | 25,612.05 | 8,848,163.70 | 51,532,715.27 |
| DBBA | 145 | 43,708,853.90 | 1,223,612.37 | 5,463,250.78 | 50,395,717.05 |
| **Total** | **758** | **326,916,865.15** | **9,265,570.19** | **33,634,356.36** | **369,816,791.70** |

- **Prevent double counting.** 640 unrestricted, 171 blocked and 40 GIT occurrences give 851 positive bucket records. 83 rows have two buckets and five have three. Filtering for any blocked units then summing Total Value yields BDT 134,862,733.29. Row 729 alone has 423,839 unrestricted, 205 blocked and 29,400 GIT units of DBBE `737782 / BA1026`.
- **Keep location and identity.** `(depot, location, material, batch)` is unique here. Dropping location produces six duplicate occurrences beyond the first. Keep blank locations explicit. MA01 even includes BDT 51,186.72 of expired blocked stock. RB01 contains BDT 11,130,423.96 unrestricted plus BDT 1,191,075.84 GIT. Confirm location eligibility before promising either location's inventory.
- **Discard SAP status as a decision input.** All 599 rows with blank Category, Fresh, Slow and Non and Exp = `00` split into **565 Non Moving** worth BDT 350,153,567.44 and **34 Expired**. Across all rows 605 say Non Moving, BDT 350,713,174.30 or 94.83%. Eleven carry Age 0.17, including row 556 manufactured 1 December. The thresholds are incomplete and movement cannot be inferred from age. All 758 show Dec/26 → Jan/26 → Feb/26. Compute future dates from the snapshot, rolling to 2027.
- **Preserve date conflicts.** Read SLED/BBD as DD.MM.YYYY and MFG as DD/MM/YYYY. Nine material × batch combinations have multiple valid SLEDs across depots, covering 30 rows worth BDT 34,148,354.57. For `736274 / GA0926` rows 321, 324, 327 and 329 show 16 August versus 15 September 2029. Five batch suffixes disagree with the recorded MFG month. Retain each reported date for screening, flag these identities for QA before pooling, and never infer a plant, expiry or issue sequence from a prefix or suffix alone.

### B. Demonstrate the unit error with an independent denominator

Raw SUM(Volume) is **374,809.358** in mixed scales. For descriptions ending in `X([0-9]+(?:[.][0-9]+)?)ML$` take the terminal mL per piece, treat Total Stock as pieces for this test and set `K = pieces × mL / 1,000,000`. Compare Volume with K and 1,000K independently, allowing half of the displayed 0.001 quantum plus floating-point tolerance.

| Exclusive match | Rows | Materials | Computed KL | Raw Volume |
|---|---:|---:|---:|---:|
| KL scale | 242 | 58 | 846.062156 | 846.070 |
| L scale | 119 | 47 | 38.876669 | 38,876.669 |
| **Matched subset** | **361** | **105** | **884.938825** | **39,722.739** |

Row 576, `737223`, 1,584 × 200 mL gives 0.3168 KL, displayed 0.317 with Unit 0.00020. Row 516, `736825`, 1,728 × 200 mL gives 0.3456 KL, displayed 345.600 with Unit 0.20000. Even the smaller scale loses precision. Row 187, `732049`, 4,536 × 475 mL gives 2.1546 KL, consistent with Volume 2.155, while multiplying by Unit 0.00047 gives 2.13192 KL.

Treat this as a diagnostic sample. **No full-file KL total is defensible from this test.** The other 397 rows represent BDT 98,724,512.05. Require one effective-dated material/UOM record with stock unit, pieces per case, exact KL per piece on the MCSI basis, source and approval. Keep fractional packs decimal. Do not convert grams, kits, free goods or pieces to litres by assumption. Quarantine ambiguous factors from KL, preserve their native units and BDT, and show excluded coverage. No `PH_FG.xlsx` was present in this worktree. Check raw hierarchy duplicates and decimals before `src/ph.py::transform`, which keeps the first material and casts volume to Int64.

### C. Reconcile primary sales without inventing a depot join

`Mode_Pri_Month on Month.xlsx` contains the measure `[Measures].[pri_vol_kl_mth (mcsi)]` in both pivot cache definitions. Row 14 holds calendar labels. Both sheets show `region_name = (Multiple Items)` on row 6. Verify the filter scope with the owner before treating it as national coverage.

| Sheet and displayed period | BOGU KL | CTG KL | GAZI KL | JASH KL | Grand total KL |
|---|---:|---:|---:|---:|---:|
| Primary, Feb 2025–Jan 2026 | 5,885.12876 | 3,484.10370 | 17,746.32683 | 4,681.34014 | 31,796.89943 |
| Primary (2), Jan–Dec 2026 with July absent | 5,675.71706 | 3,027.71893 | 16,263.59027 | 4,591.34719 | 29,558.37345 |

1. The first three named depots are **collapsed** on both sheets, rows 15–17 and 108–110 respectively. JASH has 760 material rows on Primary, rows 18–777. Primary (2) rows 111–14425 are 14,315 distinct material/city pairs, 639 codes and 40 cities. Exclude 93 unlabeled-depot rows 15–107, which only show April zeroes. Never forward-fill them. Sum leaves once and check against rows 778 and 14426. Both reconcile by month.
2. Count January 2026 once. Both grand totals equal 2,207.39108 KL for January, including JASH 331.03313. **July 2026 is missing**. Preserve that gap. **December is partial** per the brief, 261.41229 KL versus the median 3,000.37836 for the ten other displayed 2026 months. Its exact cutoff is unverified. Exclude it from full-month rates. Primary (2) has 558 negative JASH city/month cells summing to −9.01196 KL. Preserve signed net, positive entries and negative adjustments separately. Transaction reasons are unavailable.
3. **No verified crosswalk.** Every SAP Depot Name is MARICO BANGLADESH LIMITED. Neither workbook supplies a key to BOGU, CTG, GAZI or JASH. Require an approved `depot_master(sap_depot, mcsi_depot, valid_from, valid_to, scope)`. Reject overlapping assignments or duplicate demand. A shared territory needs explicit conserving allocation weights. Require expanded depot × exact material × month exports with scope, close status and zero semantics for every modeled depot. Never apportion collapsed totals by stock share.
4. JASH matches 203 of 246 SAP codes. For Sep–Nov 2026, aggregate Primary (2) L–N by material using at least one numeric city cell per month. Among the 246, only 158 have three observed sums. At five decimal KL precision 91 have positive three-month net, 47 zero, 20 negative and 88 lack a full window. A numeric observation alone cannot establish complete reporting. **No SAP depot has verified cover yet.**

## Eight decisions to add to FSNE

### 1. Dispatch deadlines and minimum throughput

**Planning decision.** Review the next 90 days before ranking by existing exposure. Use the following disjoint calendar for unrestricted stock. The clock runs from 6 December, with no depletion in this table.

| Time until reaching 300 days of remaining shelf life (RSL) | Positive unrestricted rows | BDT today |
|---|---:|---:|
| Already at or below | 39 | 3,267,688.31 |
| 1–30 days | 4 | 2,741,090.26 |
| 31–60 days | 12 | 3,472,455.97 |
| 61–90 days | 41 | 116,654,841.50 |
| Later | 544 | 200,780,789.11 |

All BDT 1,566,206.52 of unrestricted 91–180 day stock is at DBBE. Start there with `730184 / HA0525`, BDT 578,430.72 at 146 days, and `728723 / HA0625`, BDT 404,501.76 at 177 days. For the 28 February event, 30 unrestricted rows expire 25 December 2027. Lead with `737782` BDT 46,677,366.44, `737590` BDT 20,593,901.41 and `737778` BDT 16,480,358.53 **in that event only**.

**Two clocks.** Let D be snapshot date, E expiry, T = E − MFG in calendar days, R = E − D. The distributor warning is E − 300. A 300-day minimum imposed universally would flag even new `732578`, whose entire reported life is 270 days (row 198, BDT 305,221.70). Separately screen R/T where T is valid. 21 dated rows differ from BBD × 30. Under an illustrative **70%** remaining rule, 175 rows worth BDT 11,251,577.17 fall below it, including BDT 10,514,036.84 unrestricted. Of that unrestricted amount **BDT 7,246,348.53 is above 300 days**. PA-BDYLOT alone has BDT 4,353,205.92 unrestricted below 70%.

For an inclusive receipt requirement of at least A days and fraction f, set `minimum = max(1, A, ceil(f × T))` using exact rational arithmetic. Last dispatch = E − minimum − transit days. Subtract handling days for the last action date. Use only applicable terms from an approved SKU/channel policy with a specified denominator, inclusivity and calendar. Missing required fields mean eligibility unknown. A strict >300 at receipt means minimum 301. Keep internal warnings, customer acceptance and expiry separate.

**Reverse calculation without a sales join.** For each depot and exact SKU, accumulate stock due by each deadline, including earlier competing lots. With h available shipping days including today and the last permitted day, required daily throughput is cumulative units / h. Take the maximum across deadlines. Show overdue quantities separately when h ≤ 0. This estimates the capacity required under a common route. Confirm actual customer demand separately.

Rows 725–730 hold 841,851 unrestricted units of `737782 / BA1026` or 159.95169 KL on the 190 mL pack test. To move this whole network cohort **before** the warning takes 57.12560 KL per 30 days over 84 days. With an illustrative 70% of 450 days at receipt and seven days in transit, the last departure is 6 February 2027, 63 inclusive days, requiring **76.16747 KL per 30 days**. Both assume all locations eligible, daily dispatch and no additional competition. JASH only shows November 30.16517 KL and partial December 4.21353 for this code in the recent window. Never compare one depot's rate to the network requirement as if it measured a shortfall.

**Build.** Proposed `src/company/deadlines.py` emits lot, reason, due date, units/day, BDT and uncertainty. Mirror `src/risk_calendar.py::band` and `ui/risk_calendar_data.py::build_payload` with native units and an unknown-date queue. The current calendar transform requires positive KL, expiry and a distributor schema. Although described in `docs/risk-calendar.md`, the calendar is absent from the current `ui/template.html` report menu and `ui/wire_cache.py::SLICE_TO_KEY`. Add an explicit Company FG view. Put warning and policy dates side by side, never sum across clocks.

### 2. QA queue ordered by the cost of waiting

**Decision.** QA should separate expired disposition from time-sensitive release review. The 35 expired rows (BDT 406,607.13) and 22 rows with 1–90 days left (BDT 149,921.23) are entirely blocked. Yet **BDT 8,611,610.99**, 92.94% of blocked value, has over 365 days left. DBBE owns 85.53% of all blocked value. DBBA `737575 / GZ0926` has BDT 1,186,776.00 blocked with 624 days left. DBBE `737778 / BA1126` has BDT 1,113,141.12 blocked and 144 units unrestricted. Verify the reason and scope of the partial hold before picking siblings.

**Velocity available today.** Compute value crossing a rule during a delay of k days as the sum of blocked BDT where `R/T ≥ f and (R−k)/T < f`. At 70%, a 30-day delay would move **BDT 998,221.05** below the screen if still blocked. Four DBBE lots drive it. Rows 283, 291 and 299 (`IA0226`) cross on day 17 and row 449 (`736421 / NA0626`, BDT 606,286.08) on day 29. Expedite testing before these dates. An approved release still needs demand and route checks.

**Velocity requiring history.** One stock file cannot measure hold duration, clearance rate or cause. Capture hold ID, quantity, reason, entry, SLA, release/reblock/disposal timestamps and approver. Reconcile opening + new holds + reblocks − releases − disposals ± documented corrections = closing by lot. Report overdue value, still-open ages and cohort fraction released within SLA using only cohorts old enough to observe. With snapshots alone show net change and first observed date. Never call a disappearance a release.

**Build.** Proposed `src/company/holds.py` feeds a QA worklist and, with history, a bridge patterned on `src/movement.py::transform_series` and `ui/movement_data.py::payload`. Follow the review pattern in `server/action_plans.py::ActionPlanCycle` to assign a case, investigate it and record a signed outcome. No automatic release, write-off or accounting entry.

### 3. GIT receipt control and supply reliability

**Decision.** Ask Logistics for documents before promising stock. 16 rows with `00.00.0000` and Actual BBD 0 represent **41.80% of GIT value**. Start with `736368 / GA1226` at DB27 and DBBC, rows 749 and 753, BDT 6,170,204.16 together. Blank location is an unreliable shortcut. There are 17 blank-location rows, while 23 rows carry both GIT and unrestricted quantities.

**Calculation.** Report unrestricted eligible stock, undated GIT and dated GIT separately. Join transfer order, line, source, destination, material, verified lot, shipped quantity, receipt quantity, ETA and release gate. Outstanding = shipped − accepted receipts − documented cancellations/adjustments under the agreed sign convention. Require unique event IDs, nonnegative balances and a single owner for each transit quantity. Reconcile to the snapshot before adding any receipt. Suppress ambiguous duplicates. Show arrival RSL = E − ETA and latest acceptable ETA. Missing SLED blocks eligibility even if another depot has a similar batch. Missing ETA keeps stock outside the time-phased base case.

**Build.** Proposed `src/company/receipts.py` supplies a missing-document queue from day one. Model a verified arrival only on its available day. `src/inventory_projection.py::deplete` uses received dates for tie order, so inserting future arrivals into its opening pool would sell them early. Add a dated event layer and an ETA-delay comparison in the Company FG ledger, with upload issues styled after `server/upload_validation.py::make_guidance`.

### 4. FEFO pick review and proof of bypass

**Decision.** Depot Ops should challenge a proposed pick when a compatible lot expires earlier. Across all buckets 41 depot/material groups have a ≥90-day range of known expiry dates. Restricting to positive unrestricted quantities leaves **33 of 478 groups**, BDT 25,152,297.45 across their lots. These are review pools. A spread alone cannot prove a first-expired-first-out violation.

DB27 `736294`, rows 348–350, has 1,980, 29,040 and 28,739 unrestricted units at 292, 323 and 415 days respectively. The oldest two total 31,020 units. The first is already inside the warning. To clear both before the second reaches 300 days on 29 December requires **7.68757 KL per 30 days** over 23 days at 190 mL. The observed JASH Sep–Nov mean for this code is 0.68021 KL (1.48203, 0, 0.55860). If a lane had that rate it would need **11.30×** the pace. That stress test suggests checking alternatives early. It assigns no depot to JASH.

**Calculation and build.** Proposed `src/company/picks.py` pools by depot and exact SKU after excluding holds, reservations and incompatible locations or customers. Sort eligible lots by expiry, receipt then stable ID. For each issue line compare actual picks against this order using stock just before issue. Flag at most the lesser of later units picked and interchangeable earlier units skipped, consume reservations once and log permitted exceptions. Show a pick sequence now, a verified bypass KPI only with time-stamped issues, balances and override reasons. Adapt `src/inventory_projection.py::deplete` ordering and `src/sales_push_feasibility.py::queue_ahead_kl` to a lot drawer beside the existing batch view. Keep older lots rejected by a customer in a separate routing queue.

### 5. Primary cover and replenishment decisions

**Decision.** Planning should see when a mapping or unit error can reverse an order. JASH `736825` (Primary (2) rows 12654–12692) has 0.94560, 0.84000 and 0.50400 KL in Sep–Nov, a mean of 0.76320 KL per 30-day month. For each hypothetical mapping below, use only that plant's unrestricted 200 mL pieces from rows 516–519. These are mutually exclusive sensitivity cases. **No row is the identified JASH depot.**

| Candidate SAP plant | Units | KL | Days at JASH pace | Difference from illustrative 30-day target, KL |
|---|---:|---:|---:|---:|
| DB27 | 1,728 | 0.34560 | 13.58 | −0.41760 |
| DBBA | 1,536 | 0.30720 | 12.08 | −0.45600 |
| DBBC | 1,296 | 0.25920 | 10.19 | −0.50400 |
| DBBE | 13,272 | 2.65440 | 104.34 | +1.89120 |

Even the fastest observed month gives DBBE 84.21 days, while the slowest gives DB27 only 20.57. The DBBE over-target scenario represents 9,456 units × BDT 54.70 = **BDT 517,243.20** before reservations or inbound supply. Do not cancel an order from this illustration.

**Rules.** Require approved mapping, matching units, scope and three complete consecutive closed months. Keep blanks unknown until export semantics are certified. Aggregate signed city entries first. Show negative net as an investigation, verified zero outflow with positive stock as unbounded cover, and missing data as unknown. Positive monthly rate r gives `cover = 30 × eligible KL / r`. Primary billing is an outflow proxy exposed to loading and stockouts. Show recent range and launch flags. Backtest on later closed months before changing the window.

Project dated receipts and commitments once. For a lead-time plus review horizon H, use `target = r × H/30 + approved safety stock` and inventory position = eligible opening + confirmed usable inbound by H − commitments excluded from forecast. Round positive target gaps up to feasible cases after checking daily stockouts. Flag excess for deferment review capped by unfirmed supply. Block automation when seasonality, eligibility or completeness is unresolved.

**Build.** Proposed `src/company/primary.py` provides an auditable depot/material/month table and `src/company/cover.py` emits suggested cases and reason codes. Keep separate from `src/run_rate_parent.py::monthly_sales`, which clamps negative secondary rows and aggregates by town/parent. Use a coverage column and demand drill-down in the style of `ui/status_data.py::payload`. Add a dedicated primary validator alongside `server/upload_validation.py::validate_upload`.

### 6. Price-pack transitions and promotion closeout

**Decision.** Trade Marketing should confirm successor relationships and stop replenishing obsolete codes before offering discounts. One high-value pair has the **same** price in both descriptions. `736292` PCNO 120TK 144X95ML carries BDT 8,354,337.12 unrestricted. `737590` PCNO OVD 120TK 144X95ML carries BDT 34,324,304.07. JASH Sep → Oct → Nov for the former is 48.59569 → 3.14996 → 0.00304 KL and for the latter blank → 32.42233 → 38.31835 KL (rows 11399–11438 and 14182–14221). This is a transition hypothesis. The extract cannot establish substitution or where those sales originated in SAP.

Two other review patterns are directly visible.

- DBBE 32×250G honey shows 230TK `728220` expired and blocked BDT 27,594.00, 250TK `731304` unrestricted BDT 411,377.36 at 291 days, and 275TK `737108` and 300TK `738701` both at 474 days (rows 99, 168, 567, 744). Confirm version priority against effective dates. Price order alone cannot date a version.
- Rows 144–145, DBBE `730491` and `730492` JFB SOAP CO descriptions with free-pack markers, carry BDT 27,432.00 unrestricted at 106 days. Check scheme validity and the free component's expiry before approving billing or repacking.

**Calculation and build.** Proposed `src/company/variants.py` suggests candidates from brand, formulation, pack, TK and promo tokens. Require an approved predecessor → successor, sales-stop date, channel, scheme ID, component dates and substitution permission. Use the earliest applicable contractual, component and expiry deadline. Show projected predecessor units left at stop × frozen unit value. Maintain exact-SKU rates by default. Where substitution is approved, allocate each eligible family order once with a hard family cap. Never overwrite the price with printed MRP. Link the transition table to `src/ph.py` hierarchy context and a dedicated commercial decision import modeled on `server/plan_import.py::review_proposal`. Surface close, rework review or retain with an owner and date.

### 7. Rebalance only when the network improves

**Decision.** Compare a local pick, redirection of planned inbound supply and a physical transfer. Of 108 SKUs with unrestricted stock in multiple depots, 27 have a pooled RSL range ≥60 days. Comparing **each depot's earliest** lot instead yields 22 SKUs covering BDT 29,768,104.57. This stricter measure avoids selecting a depot merely because it also has fresh stock. For `737579`, BDT 6,658,981.92 unrestricted, the oldest RSLs are DBBA 532, DB27 624, DBBC 685 and DBBE 685. Inspect DBBA's 1,632 units of GZ0626 (BDT 115,447.68) before paying to move anything. Conversely `730380 / GA0925` has 259 days at all four depots, BDT 344,411.51 unrestricted. Geography by itself cannot fix that age profile.

**Calculation.** Proposed `src/company/rebalance.py` runs keep versus move with identical demand, commitments, expiry, shipment calendars and existing inbound orders. Limit cases by source excess after service reserve, route capacity, recipient headroom after its earlier lots and minimum life on arrival. Reserve accepted cases and demand across the plan. Re-simulate both depots including transit. Reject any new service breach or increase in other lots' unsold quantities at their deadlines. Rank by incremental avoided expiry cost less freight, handling and rework, with deterministic ID tie breaks. Use Finance-approved net loss per unit after recovery. If costs are missing, report physical improvement only. A warning reduction is a separate KPI. Evaluate the final portfolio at one common horizon including stock still in transit.

**Integration.** Adapt the shared reservation and displacement checks of `src/transfer_opportunities.py::_safe_quantity` and `transform`. The existing `transfer-benefit-v2` model assumes immediate town transfers per `docs/transfer-opportunities.md`. Add lane time, cost and case constraints before offering a recommendation. Show a keep/redirect/move comparison with rejection reasons using `ui/transfer_data.py::build_payload` as a pattern. No executable transfers on the current extract.

### 8. Downstream billing limit and end-to-end follow-up

**Decision.** Customer Development should challenge a primary push that reduces depot age while increasing distributor exposure. In `history/2026_09_21.xlsx`, Sheet1 contains 27,891 populated report rows dated **30 August 2026**, 98 days earlier than the depot stock. 138 SAP materials match distributor codes and 132 also occur in Primary (2) JASH, representing BDT 96,822,931.05 of current unrestricted company value. There are zero exact material plus full batch-string matches. Distributor strings include suffixes such as `GA0825-95.000-64.035`. SKU overlap establishes feasibility of a comparison only. Suppress current combined cover and routing from this history.

**Calculation.** Require aligned as-of snapshots, a verified route/customer/town bridge, compatible UOMs, exact-child secondary rates, open orders and shipment/receipt IDs. For a common horizon H, cap a proposed allocation by `max(0, forecast secondary through H + approved ending reserve − usable downstream opening − other confirmed arrivals)`, then enforce case, acceptance and dated FEFO constraints. Compare baseline and proposed downstream residuals at every existing warning and expiry. Reject displacement, unconfirmed demand or double-reserved orders. Reconcile physical network stock in a common unit with one owner per shipment. Internal billing and receipts cancel in the network bridge. Retain separate SAP and distributor valuations. Verify realized improvement with subsequent secondary sales and matched movement records.

**Build.** Keep `src/soh_db.py::transform` and `src/report.py::transform` as the distributor boundary. The latter groups by Town × Material Code for the queue, uses 300/90-day risk calculations and can assume full consumption for a missing rate above the reserve. Proposed `src/company/pipeline.py` must propagate unknown demand and use the child-share logic of `src/inventory_projection.py::child_shares` only on the distributor side. Show two synchronized balances plus a reconciliation gap. Use the `src/evolution.py` and `ui/evolution/page.js` flow display pattern only for documented movements. Distributor DB Landing values follow `docs/stock-valuation.md` and must retain their own snapshot basis.

## Delivery and acceptance

**Phase 1 — one ZFSNE ledger, one decision per stock slice.** Build rank 1 and route blocked and undated slices to named owners in that same table. Include the simple spread flag. No primary extract, PH or depot crosswalk dependency. Keep the richer QA history, arrival model and issue audit for Phase 2. A light widescreen view should open at depot → material → location → lot → bucket with source row, units, BDT, expiry, percentage, due date, required pace, owner and reason. Show excluded amounts next to every filtered total and export all matching rows. The first meeting should end with three dated allocation reviews, a QA testing list and a request for the missing GIT documents.

- **Ingestion.** Create a separate company run type and proposed `src/company/stock.py` transform. `server/runs.py::SLOTS` and `server/upload_validation.py::validate_upload` currently cover config, secondary, hierarchy and shelflife. Give the company run independent requirements and storage. Freeze file digest, sheet/row, snapshot date, policy and master versions, exact prices and quantities. Keep the reporting key separate from a persistent hold or shipment ID. Reject malformed schemas, duplicate physical keys pending resolution, nonfinite or negative stock and failed quantity/value controls. Keep missing date, factor and price coverage visible, with unavailable metrics null. Do not silently drop facts or rewrite distributor history.
- **Routing.** Give each positive bucket record one primary task. Send expired stock to QA for disposition, undated stock to its data owner, holds and returns to QA, dated GIT to Logistics, and eligible unrestricted lots to Planning. Keep unclear eligibility on review hold. Retain all secondary flags. Within each queue sort overdue first, then by earliest action date, descending BDT and stable identity. Show unknown dates in a separate visible group. A split across actions must conserve units and BDT.
- **Presentation and decisions.** Use a dedicated payload builder alongside `ui/build.py`. Its current BATCH preview takes 400 rows and its build reads distributor history. Compute from the full company ledger with a standalone build path. Register the slice for live and offline use through `ui/wire_cache.py`, `ui/render.py` and `ui/template.html`. Bind each decision to run, stock slice and revision with actor, date, amount, evidence and reason. If Excel round-tripping is added, follow `docs/action-plan-cycle.md` and `server/plan_publication.py::publish` with a separate identity schema. Reject stale returns. A recorded decision does not change frozen stock.
- **Release checks.** Reproduce the 851 bucket records, exact depot and bucket totals, all 16 missing dates, five triple-bucket rows, the 28 February concentration and row 187's rounding discrepancy. Test equality at 0/90/180/300 days and exactly 70%, leap dates, missing MFG, unknown depot, missing July, January overlap, negative net, partial December and no eligible demand. Reordering rows or applying display filters must preserve totals and allocations.

**Phase 2 — unlock automation in dependency order.** First collect daily snapshots, hold/issue records and shipment IDs for ranks 2–4. In parallel request signed UOM, depot and channel masters, expanded closed-month primary including July and finalized December, and approved transition data for ranks 5–6. Validate forecasts against later complete months and track missed deadlines, overdue QA value and documented exceptions. Only then pilot ranks 7–8 on mapped lanes with synchronized distributor snapshots, freight economics and confirmed orders. Require quantity conservation, no demand reused, no sale before release or on expiry, no increased downstream residual and human approval before execution. Report achieved benefit separately from modeled opportunities.

Repository references above were checked at `e81e4c8`. Paths under `src/company/` are proposals. No application changes are part of this analysis.

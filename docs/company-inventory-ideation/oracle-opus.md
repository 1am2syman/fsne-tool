# Company depot FG inventory: proposal from Oracle #3 (Opus)

**Snapshot:** ZFSNE all-depot, 2026-12-06. **Values:** BDT lakh (L) at the SAP `Value` rate unless marked "landing". 100L = 1 Cr.
**Status:** proposal only. No app file was changed.

## 1. The answer in one page

**The depots are not overstocked. They hold a small, stuck tail that nobody has been asked to decide on.**

- Unrestricted depot stock is about 1,143 KL. National primary averaged 2,953 KL a month over Sep–Nov 2026, so that is roughly **12 days of cover**.
- **376L (10.2% of the 3,698L total)** falls into five groups that each need a named owner and a decision. The rest needs disciplined flow, not intervention.
- SAP's own status column cannot find that tail: it labels 605 of 758 rows, worth 3,507L, `Non Moving`.

Every BDT in the file falls into exactly one lane below, and the lanes add up to the SAP total.

| Lane | Rule | SKUs | BDT L | Decision needed | Owner |
|---|---|---:|---:|---|---|
| 1. Expired | RSL ≤ 0 (all blocked) | 20 | 4.07 | Destroy and write off | QA + Finance |
| 2. Blocked, still in life | Blocked, RSL > 0 | 89 | 88.59 | Release, rework or reject | QA |
| 3. Past the gate | Unrestricted, RSL ≤ 300d | 25 | 32.68 | Choose a route other than normal billing | Commercial |
| 4. Closing window | Unrestricted, RSL 301–360d | 8 | 62.14 | Ship first, within the window | Depot Ops |
| 5. Stalled (RAZE) | Unrestricted, demand has stopped | 3 | 188.56 | Relaunch, divert or exit | Marketing + Supply Planning |
| **Needs a decision** | | | **376.04** | | |
| 6. Flowing | All other unrestricted | 168 | 2,985.80 | FEFO only | Depot Ops |
| 7. In transit | GIT | 18 | 336.34 | Confirm receipt and expiry date | Depot Ops + Supply Planning |
| **Total** | | | **3,698.17** | | |

SKU counts overlap between lanes; values do not. Lane 5 is RAZE only because it is the one case I could confirm from two independent sources (Idea 4).

**Recommended Phase 1 MVP:** the **Depot Decision Board** (Idea 1): the lanes above, with an owner, a decision and a due date on every line. It works from the ZFSNE file alone.

## 2. How company stock differs from distributor stock

| | Distributor stock (FSNE today) | Company depot stock |
|---|---|---|
| Key question | Will it sell before it expires? | Can we still ship it, and should we? |
| Critical line | 90 days (L&D) | **300 days**: below it, stock lands in the distributor's `<10M` exposure band on arrival |
| Who can act | Sales, town by town | QA, depots, planning, marketing and finance |
| Main levers | Sales push, transfer | Release, FEFO, depot transfer, stop production, alternative channel, write-off |
| Cost of a bad decision | Distributor loss, claimed back | Marico's own loss, or a loss pushed to the distributor and claimed back later |

The last row matters most. **Billing old stock out of a depot improves the depot report and worsens the FSNE report.** Company modules should never count that as a success.

## 3. Facts that shape the design

### Corrections and additions to the context brief

| Topic | What I found |
|---|---|
| Volume units | `Unit` is in litres on **415** rows and KL on **343** (the brief said ~177 and ~180). There is a clean gap: KL values are ≤ 0.002 and litre values are ≥ 0.0025. Normalised total: **1,304.8 KL**. |
| FEFO spread | On unrestricted stock only, **33** depot-SKU pairs worth 251.5L have a ≥ 90-day spread. The brief's 41 includes blocked stock. |
| Status M+1 | 605 rows are `Non Moving`; 599 of those have blank category fields. |
| History files | `history/` holds `.xlsx` files, not parquet. `2026_09_21.xlsx` carries `report_date` 2026-08-30, which is **98 days before** the ZFSNE date. |
| Risk calendar | `src/risk_calendar.py` and `ui/risk_calendar_data.py` exist, but I found no risk-calendar item in the current sidebar. |
| Primary, blank cities | In the JASH pivot, rows with a blank `city_name` are real volume, not subtotals: 838 of 4,591 KL. Dropping them breaks the JASH total. |

### Two valuations that must never be added

SAP `Value` is far below distributor landing value for the same SKU. Across 137 matched SKUs the median ratio is 0.33. The same depot stock is worth 10.89 Cr at SAP value and 23.90 Cr at landing.

- Show SAP value for company exposure and landing value for distributor exposure, with separate labels.
- Use **KL** for any end-to-end total.
- 17 SKUs have a SAP `Value` that differs by more than 5% between depots. Finance should confirm what the field represents.

### Data gaps

| Gap | Consequence | Handling |
|---|---|---|
| No mapping from `DBBE`, `DB27`, `DBBC`, `DBBA` to GAZI, BOGU, JASH, CTG | No depot-level cover or transfer recommendation | User-supplied `depot_master`; never inferred. Stock/sales correlation does not identify a match. |
| BOGU, CTG and GAZI collapsed in the primary export | SKU demand visible for JASH only | Ask for an expanded depot × material export; until then label JASH figures "one depot" |
| Jul-2026 missing | Breaks trends and three-month averages | Show as missing, never as zero |
| Dec-2026 partial (261 KL against ~3,000 a month) | Understates demand | Exclude from rates; show as month-to-date |
| 16 GIT rows without SLED (140.6L) | RSL unknown | Show "Unknown"; offer an estimate from manufacturing month + `BBD`, labelled as an estimate |
| `Today='Dec/26'` with `M1='Jan/26'` | SAP's forward buckets are wrong | Ignore SAP buckets; compute from `SLED/BBD` |
| `In Quality` and `Returns` are empty | Cannot tell "none" from "not extracted" | Ask SAP support once; show "no data" until answered |
| One ZFSNE snapshot | No trend, dwell time or time-on-hold | Start archiving snapshots now |

## 4. Shared foundation: a trusted depot stock table

All the ideas need this. It is plumbing, so I do not count it as an idea.

**Output:** one row per `depot × storage location × material × batch`, with quantities by bucket.

| Field | Rule |
|---|---|
| `as_of` | From the filename, confirmed by the user at upload |
| `pack_kl` | `Unit` if ≤ 0.002, else `Unit / 1000`; compare with PH_FG `volume` and stop on conflict |
| `rsl_days` | `SLED/BBD − as_of`; null when SLED is `00.00.0000` |
| `life_pct` | `rsl_days / (BBD × 30.4375)` |
| `bucket` | Unrestricted, Blocked, GIT, Quality, Returns; kept separate |
| `value_sap_bdt` | `quantity × Value`, reconciled to `Total Value` |
| `sap_status` | Stored for audit, never used in a calculation |

**Upload gates:** 758 rows, 246 materials and BDT 369,816,791.70 must reconcile for this file. Unknown depot codes stop the depot-level views, not the upload.

**Integration:** add optional slots to `SLOTS` in `server/runs.py` and branches to `validate_upload` in `server/upload_validation.py`. Put the transform in a new `src/depot_stock.py`. A missing company file must not block the monthly distributor run.

## 5. The ideas

### Idea 1. Depot Decision Board

**1. Problem.** ZFSNE is a 758-row list. It does not say which lines need a decision, whose decision it is, or whether last month's was carried out.

**2. Evidence.** The five action lanes hold 376L, and a few lines carry most of it:

| Line | Depot | BDT L | Why it is here |
|---|---|---:|---|
| RAZE, three variants | All four | 188.56 | Demand has stopped |
| `737587` PCNO OVD 190ML, batch `BA0926` | DB27 | 21.22 | 354d; 54 days to the gate |
| `736294` PCNO EJ 190ML, batch `BA0826` | DB27 | 17.69 | 323d; 23 days to the gate |
| `737575` BELI OVD 200ML, batch `GZ0926` | DBBA | 11.87 | Blocked at 624d |
| `737778` PCNO NPK OVD 450ML, batch `BA1126` | DBBE | 11.13 | Blocked at 415d |
| `732049` PCNO EJ 475ML, batch `BA0726` | DB27 | 7.10 | 292d; already past the gate |

**3. Logic.**
- Assign each row's bucket quantity to the first matching lane, in the order of the section 1 table. No BDT appears twice.
- Compute days to gate as `rsl_days − 300`. The gate is a setting, not a constant.
- Rank within a lane by days left, then value. Do not blend them into a hidden score.
- Lane 5 starts as a user-tagged watchlist. Idea 4 later proposes candidates.
- Fold lines under 1,000 BDT into one "residue" row per depot. The blocked bucket alone has 55 such rows.
- Decisions are keyed to `depot + material + batch + bucket`. A line closes only when a later snapshot shows the stock has gone.

**4. Action and value.** This is the agenda for a weekly depot review and the first page of the monthly S&OP pack. Each lane has one accountable function. **At stake: 376L under decision.** That is exposure, not a savings forecast.

**5. App integration and UX.** New sidebar group **Company stock**, first item `depot-decisions`.

```text
Company stock · 06 Dec 2026                       SAP value ▾   All depots ▾   Export
Needs a decision  376.0L of 3,698.2L   │  Unassigned 376.0L   │  Overdue 0
─────────────────────────────────────────────────────────────────────────────────────
Lane               BDT L   Lines   Next deadline   Owner          Decided
Expired             4.07      35   Past            QA + Finance   0%
Blocked, in life   88.59     136   –               QA             0%
Past the gate      32.68      39   Past            Commercial     0%
Closing window     62.14      16   23 days         Depot Ops      0%
Stalled           188.56      22   –               Marketing      0%
─────────────────────────────────────────────────────────────────────────────────────
▾ Closing window
  Depot  SKU                    Batch    RSL  To gate   BDT L   Decision ▾  Owner  Due
  DB27   PCNO EJ 220TK 190ML    BA0826   323      23    17.69   Ship first  –      –
  DB27   PCNO OVD 220TK 190ML   BA0926   354      54    21.22   Ship first  –      –
```

- Reuse the spreadsheet tables, the filters, the Excel round-trip and its conflict review.
- Store decisions separately from `server/plan_notes.py`. That file is keyed by brand, material and town, and its categories are distributor sales actions.
- Company decisions: Release, Rework, Reject, Ship first, Transfer, Alternative channel, Stop production, Destroy, Hold until a date.

**6. Effort, readiness, risks.** Effort: **medium**. Works today from ZFSNE. Main risk: without a named owner per function, it becomes another report. Agree the owners before release.

---

### Idea 2. Dispatch gate and FEFO release list

**1. Problem.** A batch can look healthy in the depot and be a problem the day it is billed. Below 300 days it enters the distributor's `<10M` band immediately.

**2. Evidence.**

| Unrestricted stock, if nothing ships | BDT L |
|---|---:|
| Already at or below 300 days | 32.68 |
| Crosses within 30 days | 27.4 |
| Crosses within 60 days (includes the 30-day figure) | 62.1 |
| Crosses within 90 days (includes the 60-day figure) | 1,228.7 |

- The 90-day jump is mostly October coconut oil at 384 days. At 12 days of overall cover it should clear, **provided depots ship in date order**.
- **DB27 holds 56.8L of the 62.1L** in the closing window, nearly all coconut oil.
- DB27 holds `736294` at both 292 and 415 days (36.4L). DBBE holds only 415-day stock (12.4L).
- Shelf life varies by product. SKUs with a 15-month life hold 1,574L; for them 300 days is about 66% of life. `732578` SAF ACTV+ has a 9-month life, so it **can never pass a 300-day gate**.

**3. Logic.**
- The gate is a small policy table by channel and shelf-life class: minimum days **and** minimum percentage of life. Commercial supplies the values. FSNE's 300-day line is the default.
- `latest_ship_date = SLED − gate_days − transit_days`. Transit days are an input; I have no source for them.
- Release order: earliest SLED first within `depot × material`, unrestricted only.
- Report co-existing old and new batches as a **FEFO risk**, not a breach. Proving a breach needs dispatch lines by batch.
- Missing SLED: exclude from the release order and list separately.

**4. Action and value.** Depot Ops gets a pick list. Commercial decides on the 32.7L already past the gate: modern trade, e-commerce, staff sale, bundle or a consented billing. **At stake: 62.1L that is still saleable through normal billing for up to 60 days.**

**5. App integration and UX.** Sidebar item `dispatch-gate`. A 12-week strip shows value reaching the gate each week, with the release list below. Reuse the event logic in `src/risk_calendar.py`, which already models threshold dates. Export one sheet per depot.

**6. Effort, readiness, risks.** Effort: **small** once the foundation exists. Works today with a single 300-day gate. Needs the policy table for channel-specific gates and dispatch-by-batch data to measure compliance.

---

### Idea 3. Blocked stock review

**1. Problem.** Blocked stock has no visible reason, owner or clock. Fresh stock loses shelf life while it waits.

**2. Evidence.** 92.66L is blocked across 171 rows; DBBE holds 79.25L.

| Group | Rows | BDT L | Suggested default |
|---|---:|---:|---|
| Expired | 35 | 4.07 | Destroy |
| 1–90 days left | 22 | 1.50 | Reject unless QA objects |
| Whole lot held (≥ 90% of the row blocked) | 53 | 54.94 | QA decision on the lot |
| Part of a lot held | 35 | 32.07 | Check for damage or a count issue |
| Residue under 1,000 BDT | 26 | 0.08 | Clear in bulk |

- **It is concentrated:** among rows with more than 300 days left, the top 10 hold 56.0L.
- **The same lot is often free elsewhere.** 68 of the 142 blocked material-batches, holding 78.1L of blocked value, also have unrestricted stock. `737575` batch `GZ0926` is blocked at DBBA (11.87L) and free at DB27 (18.21L).
- **Expired stock is lingering:** 29 rows (3.63L) are more than 60 days past expiry. Nine expired rows (0.51L) still sit in `MA01`, the main saleable location.
- 89.1L of blocked stock sits in `MA01`, not in a separate hold location.

**3. Logic.**
- Classify in the table's order. For each batch, list where it is blocked and where it is free.
- Record reason, date blocked and QA reference. ZFSNE has none of these. Until SAP supplies them, `first_seen_blocked` comes from archived snapshots and is labelled as such.
- Show days to the 300-day gate as the cost of waiting.
- A split status is a question for QA, not proof of an error. Damage in one depot is a legitimate reason.

**4. Action and value.** QA rules on the ten largest lines first. Depot Ops moves expired stock out of `MA01`. Finance gets a write-off list. **At stake: 86.7L of blocked stock with more than 300 days left**, which could return to normal sale if QA clears it.

**5. App integration and UX.** Sidebar item `blocked-stock`. Rows group by batch, with the four depots as columns showing blocked and free side by side, so split status is visible without a click. Decisions feed Idea 1.

**6. Effort, readiness, risks.** Effort: **small**. Works today. The app must never suggest release as a default: it shows evidence and QA decides.

---

### Idea 4. One pipeline: depot plus distributor

**1. Problem.** Depot and distributor stock are reviewed separately. Planning can push stock towards distributors who already cannot sell what they have.

**2. Evidence.**

**RAZE is the clearest case**, and shelf-life reports miss it because it has 772–892 days left.

| RAZE, all three variants | KL | Source |
|---|---:|---|
| Depot, unrestricted, 6 Dec | 11.63 | ZFSNE |
| Distributor, 30 Aug | 5.27 | FSNE history |
| Distributor sales rate per month | 1.49 | FSNE history |
| **Combined cover** | **about 11 months** | Dates differ by 98 days |

JASH primary confirms it: 1.31 and 1.75 KL in March and April, then 0.02 KL in October and 0.01 KL in November.

**JFB MG soap `730184`:** the depots hold 5.78L at 146 days. All 6.12L (landing) at distributors was already exposed in August. More billing would only move the loss.

**The stop-feed problem is real but small in JASH.** 760 town-SKUs were exposed on 30 August (52.0L landing). Only 80 of them, holding 5.5L of that exposure, were billed again in Sep–Nov. This covers the 35 of 40 cities whose names match FSNE towns.

**3. Logic.**
- Join on `Material Code` for stock and on parent code for the sales rate. Report unmatched codes as unmatched, never as zero demand.
- `combined_cover = (depot_kl + distributor_kl) / monthly_secondary_kl`. KL only; never add the two BDT values.
- The first six characters of the distributor batch code match the SAP batch. **126 of 143** unrestricted pre-September batches (352.5L) match, with expiry dates within 14 days. This gives true batch tracing.
- Flags: **Stop feed** (distributor already exposed), **Stalled** (cover above a set limit), **Pull** (distributor cover low, depot stock healthy).
- Print both snapshot dates. Suppress flags when the gap exceeds a set limit. **98 days is too old for live decisions.**

**4. Action and value.** Supply Planning cuts or stops production, Commercial pauses billing by SKU and town, Marketing decides on RAZE. **At stake: 188.6L of free RAZE plus 12.8L blocked.** Across the 57 SKUs with over 1L in the depots and distributor stock, distributor exposure is 80.7L (landing).

**5. App integration and UX.** Sidebar item `pipeline`. One row per parent SKU, with a horizontal bar in KL: in transit, depot, distributor, then months of cover. Selecting a row opens the existing `brand-status` view with the same filter. Add a depot stage to `inventory-evolution` only after several snapshots exist.

**6. Effort, readiness, risks.** Effort: **medium**. Works today for the 148 of 246 materials (10.92 Cr) that appear in distributor history. The other 98 hold 26.06 Cr, largely recent codes, and need Idea 5's code links.

---

### Idea 5. Code changeover control

**1. Problem.** Products change code when the price, promotion or pack changes. Demand then looks like zero for the new code and dead for the old one, and old stock can be stranded.

**2. Evidence.**
- **20 "OVD" codes hold 2,147.6L, 58% of all depot value.** They had no JASH primary before September, 172.9 KL in October and 231.7 KL in November. I do not know what OVD stands for; MBL should confirm.
- `737341` PCNO NPK 220TK 190ML holds **98.9L** and is absent from the JASH primary list. Its apparent twin `737782` PCNO NPK **OVD** 220TK 190ML holds 497.9L. This is the largest single changeover question in the file.
- Matching on descriptions finds 46 product groups with more than one live code, covering 99 materials. This is a text match and needs review.
- 29 bundle or price-off codes hold 244.3L. Their shelf life is limited by the shorter-lived component.

**3. Logic.**
- A `code_links` table: old code, new code, reason, effective date, approver. PH_FG parents seed it; description matches are **suggestions a person must approve**.
- Run-out date for the old code uses the linked family's sales rate, not the old code's own rate.
- Flag when the new code is being shipped while old stock remains, when the old code has no recent primary, or when old stock will reach the gate before it runs out.
- JASH cannot prove national inactivity. Label it "no JASH primary".

**4. Action and value.** Supply Planning sets the last production date and the switch date. Commercial sells out the old code first. Marketing sees leftover stock before approving another price or promotion code. **At stake: 98.9L on `737341` alone.** It has at least 384 days left, so there is still time to act.

**5. App integration and UX.** Sidebar item `code-changeover`. Old and new codes appear as paired rows: stock, RSL, last primary month and run-out date. Approval uses the same review pattern as plan conflicts. Approved links also improve FSNE's existing parent-level rates.

**6. Effort, readiness, risks.** Effort: **medium**, mostly in reviewing links. Suggestions work today; reliable run-out needs the expanded primary export. A wrong link hides dead stock, so none may be applied automatically.

---

### Idea 6. Season-end and launch checkpoints

**1. Problem.** Seasonal and launch stock fails on a calendar, not on an expiry date. By the time it enters an RSL band, the selling window has closed.

**2. Evidence: winter lotion (`PA-BDYLOT`).**
- 44.2L is below 70% of its life, all at DBBE; 43.5L of it is unrestricted. Of that, 42.8L has 469–530 days left, so it looks safe. Another 0.7L is already past the gate.
- JASH lotion primary is concentrated in Aug–Nov: 1.00, 2.87, 7.40 and 2.74 KL in 2026.
- By 1 August 2027 that 42.8L will have **231–292 days left, so it will all be below the 300-day gate when next season's loading starts.**
- The older codes are not being billed in JASH. They show net returns of 3.02 KL in September 2026, while newer codes sell.
- Distributors held another 20.2 KL of the same codes on 30 August.

**So the rest of this winter is the last normal selling window for this stock.** The main lines are `731452` (19.9L), `731453` (13.2L) and `730923` (3.4L).

**Launches.** RAZE's drop was visible in JASH primary by May 2026: 1.75 KL in April, then 0.06 KL. Nothing in the reviewed inputs turned that into a decision.

**3. Logic.**
- **Season test:** `rsl_at_next_season = SLED − next_season_start`. If it is below the gate, the stock must clear this season. Season dates per brand are user-set.
- **Launch test:** compare depot and distributor cover with sales 60, 90 and 120 days after first primary. Marketing sets the thresholds before launch.
- Missing July is shown as missing. A checkpoint that depends on it is "not assessable".

**4. Action and value.** Marketing and Commercial choose a price-off, bundle or channel deal while demand exists. Supply Planning holds new production of the same pack until old stock clears. **At stake: 43.5L of unrestricted older lotion**, plus the 188.6L of RAZE already counted in Idea 4.

**5. App integration and UX.** Sidebar item `season-and-launch`. A 12-month timeline per brand shows the selling season as a band, with a marker where each stock group crosses the gate. A marker before the next band means "clear now". Reuse the seasonality in `src/run_rate_parent.py`, not a second model.

**6. Effort, readiness, risks.** Effort: **small** for the season test, **medium** for launch checkpoints. The lotion decision can be taken now, outside the app. JASH is one depot, so confirm the pattern nationally first.

---

### Idea 7. Depot rebalancing and in-transit control

**1. Problem.** One depot can hold ageing stock while another receives fresh stock of the same SKU. In-transit stock is invisible to shelf-life control.

**2. Evidence.**
- 27 SKUs have a gap of 60 days or more between depots on unrestricted stock. `737579` BELI OVD 300ML ranges from 532 days at DBBA to 685 at DBBC and DBBE.
- 336.3L is in transit. **140.6L of it (42%) has no expiry date**, across 16 rows.
- Six depot-SKUs have stock in transit and none unrestricted, worth 31.6L. The largest is `738868` PCNO OVD 35ML to DBBE (14.8L).
- 126 SKUs sit in only one depot, worth 130L.

**3. Logic.**
- Recommend a transfer only if the receiving depot would sell it before the gate **after** its own stock and incoming GIT, and the sender would not.
- Require depot-level SKU demand, transit days, freight cost and case multiples. If any is missing, show "review", not a quantity.
- Compare three routes for each lot: ship from here, transfer, or change what is sent next. **Redirecting the next inbound load is often cheaper than moving stock twice.**
- `src/transfer_opportunities.py` is a useful pattern, but its town-level rules should not be copied unchanged.

**4. Action and value.** Supply Planning redirects inbound loads or approves transfers. Depot Ops completes missing dates at goods receipt. **At stake: 140.6L without an expiry date today.** Transfer value cannot be calculated from the current files.

**5. App integration and UX.** Sidebar item `depot-balance`: a SKU × depot grid with RSL and KL per cell, in-transit stock in a separate column, and a from/to panel for the selected SKU.

**6. Effort, readiness, risks.** In-transit list: **small**, works today. Transfer engine: **large**, blocked until the depot mapping and expanded primary export arrive.

---

### Idea 8. S&OP and Finance close pack

**1. Problem.** There is no agreed monthly record of how much company stock is at risk, what changed and whether decisions worked. Finance and operations can also quote different values for the same stock.

**2. Evidence.**
- SAP value and landing value differ by more than two times for the same stock (section 3).
- SAP's status would put 3,507L under `Non Moving`. The five action lanes hold 376L. **Provisioning from the SAP label would be wrong by an order of magnitude.**
- Expired stock is 4.07L; most of it is more than 60 days past expiry.

**3. Logic.**
- Month-to-month bridge: opening, received, dispatched, newly blocked, released, crossed the gate, written off, closing.
- ZFSNE gives balances only. With two snapshots the bridge shows **net change**; splitting it into receipts and dispatches needs SAP movement data.
- Provision by lane uses rates **Finance enters and approves**. The app ships with none.
- Outcome per decision: cleared, partly cleared, unchanged or worse. Stock that was billed is checked against FSNE exposure the following month. If it reappears there, it counts as **moved, not cleared**.
- Closed months are frozen, matching FSNE's existing settlement rule.

**4. Action and value.** Finance books provisions from an agreed base. The S&OP chair reviews overdue decisions by function. **At stake: the credibility of the 376L figure**, and early sight of any write-off.

**5. App integration and UX.** Sidebar item `company-close`: one printable page with the bridge, lanes against last month, the ten largest open decisions and overdue items by owner. Reuse ideas from `src/movement.py` for the bridge and `ui/export_xlsx.py` for the workbook.

**6. Effort, readiness, risks.** Effort: **medium**. A static page works today; the bridge needs a second snapshot. Risk: provision rates become contentious, so keep them visible and versioned.

## 6. How the loop closes

| Step | Function | Input | Output |
|---|---|---|---|
| 1. Snapshot | Depot Ops | ZFSNE upload | Reconciled stock |
| 2. Triage | FSNE | Lanes and gate dates | Assigned lines |
| 3. Rule on holds | QA | Blocked list | Release, rework or reject |
| 4. Choose a route | Commercial + Marketing | Past gate, stalled and season-end stock | Channel, offer or exit |
| 5. Adjust supply | Supply Planning | Stop-feed, run-out and transfer flags | Production and dispatch changes |
| 6. Value | Finance | Rejected and expired stock | Provision or write-off |
| 7. Verify | FSNE | Next ZFSNE **and** next distributor snapshot | Cleared, moved or unchanged |

**Suggested rhythm:** weekly for lanes 2–4, monthly for lane 5 and the close pack. This needs a weekly ZFSNE export; the distributor side can stay monthly.

## 7. Ranking

Scores are my judgement, 1 (low) to 5 (high). "Ready" means it works with the files in hand.

| Rank | Idea | Value | Ease | Ready | At stake (BDT L) | Phase |
|---:|---|---:|---:|---:|---|---|
| 1 | Depot Decision Board | 5 | 4 | 5 | 376.0 | **1** |
| 2 | Dispatch gate and FEFO list | 5 | 4 | 4 | 32.7 past, 62.1 closing | **1** (single gate) |
| 3 | Blocked stock review | 4 | 5 | 5 | 92.7 | **1** (evidence view) |
| 4 | One pipeline | 5 | 3 | 3 | 188.6 on RAZE | 2A |
| 5 | Season-end and launch checkpoints | 4 | 4 | 3 | 43.5 on lotion | 2A |
| 6 | Code changeover control | 4 | 3 | 3 | 98.9 on one code | 2A |
| 7 | S&OP and Finance close pack | 4 | 3 | 2 | Governs all lanes | 2B |
| 8 | Depot rebalancing and in-transit | 3 | 2 | 2 | 140.6 undated GIT | 2B |

Amounts overlap between ideas and must not be added together.

## 8. Recommendation

### Phase 1 MVP: the Depot Decision Board

**Scope**
1. ZFSNE upload, unit repair and reconciliation.
2. Seven lanes with one 300-day gate, set in configuration.
3. Drill-down for closing-window stock (release order) and blocked stock (blocked and free by depot).
4. Owner, decision, due date and remark on each line, with Excel export and re-import.
5. A watchlist tag for stalled stock, seeded by users with RAZE and older lotion.
6. Snapshot archiving from day one.

**Left out:** depot cover, transfers, provisions, automatic code links and any total that mixes SAP and landing BDT.

**Why this first:** it needs no new master data, covers the whole 376L and creates the snapshot history the later ideas depend on.

**Acceptance checks**
- Lanes add up to BDT 369,816,791.70 with no row-bucket counted twice.
- Normalised volume is 1,304.8 KL.
- The 16 undated GIT rows show as Unknown, not expired.
- No calculation reads SAP's `Status M+1`.
- The distributor reports are unchanged when no company file is uploaded.

### Phase 2

- **2A, insight:** One pipeline, season-end and launch checkpoints, code changeover. Needs a distributor snapshot close in date to ZFSNE, and the expanded primary export.
- **2B, governance and optimisation:** close pack, then depot rebalancing. Needs at least two ZFSNE snapshots, `depot_master` and transit data.

### Decisions MBL can take now, without any software

1. **QA:** rule on the ten largest blocked lines, 56.0L.
2. **DB27:** ship the 56.8L in the closing window first, starting with `736294` batch `BA0826`.
3. **Marketing:** decide on RAZE, 188.6L.
4. **Commercial:** clear older lotion this winter, 43.5L.
5. **Supply Planning:** explain `737341`, 98.9L.

### Inputs to request

| Input | Owner | Unlocks |
|---|---|---|
| SAP plant to MCSI depot mapping | Supply Planning | Ideas 4 and 7 by depot |
| Primary export expanded for all depots, including Jul-2026 | Commercial / MCSI owner | Ideas 4, 5, 6 and 7 |
| Shelf-life rules by channel | Commercial | Idea 2 beyond one gate |
| Block reason and block date | QA / SAP | Idea 3 ageing |
| Meaning of `Value` and of "OVD" | Finance / Marketing | Valuation and code links |
| Dispatch lines by batch | Depot Ops / SAP | FEFO compliance |

## 9. Method and limits

- I read both workbooks directly and recomputed quantities, values, RSL and volumes from row level. Analysis scripts were temporary and are not in the repository.
- "At stake" is the stock value affected, not a saving. I have no recovery rates, freight costs or margins.
- The 12-day cover figure compares unrestricted KL with total primary for all four MCSI depots. It assumes both files cover the same business scope.
- Distributor figures are from 30 August 2026 and will have changed.
- JASH demand is one depot, about 15% of Sep–Nov primary. It supports a question, not a national conclusion.
- Product groupings based on descriptions are approximate.

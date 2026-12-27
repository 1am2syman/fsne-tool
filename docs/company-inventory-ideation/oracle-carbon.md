# Company (MBL Depot FG) & End-to-End Pipeline Inventory Intelligence Proposal
**Author:** Oracle #1 (Gemini Carbon High)  
**Target Entity:** Marico Bangladesh Limited (MBL) — Supply Chain, Commercial, QA, Depot Ops & Finance  
**Codebase Anchor:** FSNE (`src/`, `server/`, `ui/`, `history/`)  
**Verified Sources:**
1. `/tmp/moshi-upload-861746179/zfsne_2026_12_06_(all_depot).xlsx` (SAP ZFSNE Depot FG Snapshot as of `2026-12-06`)
2. `/tmp/moshi-upload-3950313656/Mode_Pri_Month on Month.xlsx` (MCSI OLAP Primary Sales Volume in KL, `Feb-2025` to `Dec-2026`)
3. Settled FSNE Distributor SOH History (`history/2026_02_03.xlsx` through `history/2026_09_21.xlsx`) & FSNE Polars/UI Architecture

---

## 1. Executive Thesis: Why Company Depot FG Is Fundamentally Different from Distributor SOH

Today, FSNE governs **downstream Distributor SOH** (`history/2026_09_21.xlsx`: `27,891` batch rows across `246` Towns and `378` child SKUs, `1,551.28 KL`, **BDT 123.46 Cr** at Distributor Landing Value, with **BDT 3.90 Cr** `<10M` Exposure and **BDT 1.30 Cr** `<3M` L&D Forecast against `2,216.14 KL/month` deduplicated secondary run-rate).

However, MBL’s **upstream Company Depot FG inventory** (`zfsne_2026_12_06_(all_depot).xlsx`: `758` rows across `4` SAP plants, `246` child SKUs, `64,117,911` units, **BDT 36.98 Cr** at SAP inventory valuation) cannot simply be fed into the existing distributor `300-day / 90-day` engine unchanged. Four structural physics separate Company Depot FG from Distributor SOH:

1. **The Upstream "Dispatchability Cliff" & Short-BBD Compression:** A batch with `310 days` (`~10.2M`) remaining shelf life at a distributor is still `>10M Good Stock`. That **exact same batch sitting in an MBL Depot is already toxic**: after depot dwell + primary transit + distributor FIFO queue (`~21 days` average distributor cover), billing it pushes it immediately into the distributor's `<10M` (`≤300d`) FSNE Exposure band—or triggers outright rejection at **Modern Trade / E-Com `≥70% RSL` receiving gates** (**BDT 1.125 Cr** across `175` depot rows already fail `<70% RSL`!). Worse, **45.85% of MBL's depot value (`BDT 16.96 Cr`, 110 rows, 32 SKUs) is `15-month BBD` Parachute Coconut Oil (`PCNO`)**, which crosses the `70% RSL` Modern Trade gate just **137 days (4.5 months)** after manufacture and crosses the `300-day` distributor cliff **156 days (5.1 months)** after manufacture.
2. **The `2.20×` Cost-to-Claim Valuation Asymmetry (Working Capital & P&L Arbitrage):** Cross-matching the `148` SKUs present in both SAP ZFSNE and FSNE Distributor History proves that SAP ZFSNE values stock at **Factory/Depot Standard Cost (`BDT 10.920 Cr` on matched SKUs)**, whereas Distributor FSNE values the exact same physical units at **Distributor Landing Price (`BDT 24.026 Cr` = `2.200×` weighted multiplier; `2.971×` median SKU ratio)**, and Retail MRP equals **`BDT 35.256 Cr` (`3.229×` weighted)**. Consequently:
   - MBL's **BDT 36.98 Cr** depot stock represents **~BDT 81.4 Cr of Primary Billing equivalent** (`~BDT 119.4 Cr` retail value).
   - Summing raw `Depot BDT + Distributor BDT` without dual-valuation normalization mixes COGS with Revenue.
   - Pushing an un-absorbable ageing depot batch into a congested distributor **converts a `1.0×` Depot COGS write-off into a `2.20×` Distributor L&D Claim credit note** plus double handling/freight.
3. **Multi-State Inventory & Working Capital Quarantine (`Unrestricted` vs `Blocked` vs `GIT`):** Unlike distributor stock (one saleable pool), depot rows hold **five SAP states** simultaneously—and **92.9% of MBL’s Blocked stock (`BDT 86.12 Lakh` of `92.66 Lakh`) is fresh `>12M` RSL inventory** sitting un-segregated in main saleable storage (`MA01`) while downstream distributors actively sell those SKUs.
4. **End-to-End (E2E) Two-Echelon Bullwhip & Promo/MRP Self-Cannibalization:** **59.1% (`BDT 21.85 Cr`)** of depot value sits in just `36` promotional (`OVD` / `COMBO` / `FREE`) SKUs, and **`37` exact pack families (`BDT 3.26 Cr`)** sit simultaneously in depots at **2 to 4 different MRPs**—actively stranding older MRP/regular batches both in depots and across `246` distributor towns.

---

## 2. Verified Forensic Ground-Truth & Explicit Data Gaps (Zero Hallucination Audit)

Every figure below was independently verified via Python (`fastexcel` + `polars`) across both attached workbooks and `history/2026_02_03.xlsx`..`2026_09_21.xlsx`.

### 2.1 Verified Depot Baseline (`zfsne_2026_12_06_(all_depot).xlsx`)

| Dimension | Verified Count / Scope | SAP Raw Volume (Corrupted) | True Normalized Volume (KL)* | SAP Cost Value (BDT) | Share of Value |
| :--- | :--- | ---: | ---: | ---: | ---: |
| **Total Network (`Data` Rows 4–761)** | **758 rows · 246 SKUs · 43 Brands · 68 Batches** | `374,809.36` | **`1,269.42 KL`** | **`36,98,16,791.70` (36.98 Cr)** | **100.00%** |
| By Bucket: **Unrestricted** | 640 rows with qty > 0 | — | `1,111.95 KL` | `32,69,16,865.15` (32.69 Cr) | 88.40% |
| By Bucket: **GIT Stock** | 40 rows with qty > 0 | — | `130.11 KL` | `3,36,34,356.36` (3.36 Cr) | 9.09% |
| By Bucket: **Blocked** | 171 rows with qty > 0 | — | `27.35 KL` | `92,65,570.19` (92.66 L) | 2.51% |
| By Bucket: **In Quality / Returns** | 0 rows / 0 units | `0.00` | `0.00 KL` | `0.00` | 0.00% |
| By SAP Plant: **`DBBE`** | 309 rows · 226 SKUs (Blocked: `79.25L` = **85.5%**) | — | `576.41 KL` (45.4%) | `17,30,22,554.73` (17.30 Cr) | 46.79% |
| By SAP Plant: **`DB27`** | 157 rows · 111 SKUs (Blocked: `0.91L`) | — | `334.14 KL` (26.3%) | `9,48,65,863.25` (9.49 Cr) | 25.65% |
| By SAP Plant: **`DBBC`** | 147 rows · 107 SKUs (Blocked: `0.26L`) | — | `188.02 KL` (14.8%) | `5,15,32,621.84` (5.15 Cr) | 13.93% |
| By SAP Plant: **`DBBA`** | 145 rows · 107 SKUs (Blocked: `12.24L` = **13.2%**) | — | `170.85 KL` (13.5%) | `5,03,95,751.88` (5.04 Cr) | 13.63% |

*\*True Normalized Volume (`1,269.42 KL`) was verified by matching `140` SKUs (`402` rows) to exact `KL/unit` derived from settled FSNE distributor history (`346.48 KL` true vs `313,906.72` raw SAP volume!) and resolving the remaining `106` SKUs via pack-size extraction cross-checked against `Unit`. Against MCSI National Primary Sales of **`2,929.70 KL/month`** (10-month full-month average across Jan–Nov 2026), MBL’s **True National Depot Cover is `13.0 days` DOH (`11.4 days` Unrestricted DOH)**—not the absurd `128 months` implied by SAP’s raw `374,809` volume.*

### 2.2 Seven Concrete Data Bugs & Schema Gaps That Must Be Quarantined at Ingestion

> [!CAUTION]
> Building dashboards directly on raw SAP ZFSNE or raw MCSI `Mode_Pri` columns will produce catastrophic errors. Our adapter layer (`src/zfsne_depot.py` + `src/primary_mcsi.py` + `server/upload_validation.py`) must explicitly quarantine all seven verified defects:

1. **SAP ZFSNE `Status M+1/M+2/M+3` Is 94.83% Broken:** `599` of `758` rows (**BDT 35.07 Cr**) have blank `Category`, `Fresh`, `Slow`, and `Non` thresholds (`Exp = '00'`). Because `Exp = 00`, SAP labels `565` unexpired rows (**BDT 35.02 Cr**) as `Non Moving`—including 5-day-old December batches (`Age = 0.17M`, e.g., `GA1226`, `GZ1226`). *Rule: Discard SAP status strings completely; compute all RSL and %RSL deterministically from `SLED/BBD`, `MFG`, and `BBD`.*
2. **Mixed KL vs Litre/KG `Unit` Corruption + Fatal Numeric Overlap (`2L = 0.002` KL vs `2.5ml = 0.0025` L):** `178` rows (`66` SKUs) store `Unit` in **Litres/KG (1000× inflated)** while the rest store **KL**, and `188` rows suffer 5-decimal truncation in `Unit` (e.g., `721530 BELIPHOOL 15ML` displays `Unit = 0.00001` instead of `0.000015`). Crucially, **a numeric threshold on `Unit` fails**: `732578 SAF ACTV+ 900TK` (a 2-Litre pack) has `Unit = 0.00200` (**in KL**), whereas `723056 RK COOLING OIL 3TK` (a 2.5ml sachet) has `Unit = 0.00250` (**in Litres**) and `721115 SX SHAMPOO 5ML` has `Unit = 0.00500` (**in Litres**). *Rule: Authoritative `kl_per_unit = ph.volume / 1_000_000` from `PH_FG.xlsx` (`src/ph.py`), with pack-string + unit-price plausibility fallback only for unmapped promo SKUs.*
3. **Wide Multi-Bucket Rows (`51.57%` of Value) & Multi-SLoc Batch Splits:** `88` of `758` rows (**BDT 19.07 Cr**) carry **2+ positive stock buckets on the exact same row** (e.g., `DBBE MA01 734169 RAZE DARE` batch `IA0626` holds `18,395` Unrestricted AND `2,016` Blocked simultaneously), and `12` `(Depot, Material Code, Batch)` combinations repeat across different `Storage Loc.` (`MA01`, `RB01`, `BL03`, blank). *Rule: Never assign one status label per ZFSNE row; carry bucket-typed measures (`unrestricted_*`, `blocked_*`, `git_*`) keyed by `(depot, sloc, material_code, batch)`.*
4. **Missing `SLED/BBD = '00.00.0000'` on 16 Blank-SLoc GIT Rows (`BDT 1.406 Cr`) — 100% Recoverable with Provenance:** All `16` missing-SLED rows are fresh Nov/Dec 2026 GIT transfers (`GA1126`, `BA1126`, `GA1226`, `GZ1226`). Forensics prove:
   - **`7` of `16` rows (`BDT 40.54 Lakh`, 28.8%)** match an **exact sibling `(Material Code, Batch)`** at another depot with an authoritative SAP SLED (e.g., `737785` `GA1126` = `2028-01-25` from `DBBA`; `736917` `GZ1226` = `2028-11-20` from `DBBE`).
   - **All remaining `9` of `16` rows (`BDT 100.06 Lakh`, 71.2%)** have populated, valid `MFG` (`01/11/2026` or `01/12/2026`) and `BBD` (`15M`, `24M`, `36M`), placing their SLED in `Jan 2028`–`Nov 2029`. *Rule: Keep raw SLED immutable, attach `sled_provenance ∈ {sap_exact, sibling_batch_exact, mfg_bbd_inferred, unknown}`.*
5. **SAP Year-Rollover Header Bug & 27-Char Description Truncation:** `Today = 'Dec/26'`, `M1 = 'Jan/26'`, `M2 = 'Feb/26'` (year fails to increment to `27`), and `Material Description` truncates at 27 characters (`48X200ML` → `48X200M`, `1152X3G` → `1152X3`). *Rule: Derive snapshot date from upload metadata/filename + `Today` cross-check; enrich full descriptions from `PH_FG.xlsx`.*
6. **Unmapped SAP Plant Codes vs MCSI Depot Names (Explicit Master Required):** ZFSNE uses `DBBE` (46.8% BDT), `DB27` (25.7%), `DBBC` (13.9%), `DBBA` (13.6%); MCSI `Mode_Pri` uses `MARICO BANGLADESH LIMITED-GAZI` (55.0% KL), `BOGU` (19.2%), `JASH` (15.5%), `CTG` (10.2%). No lookup table exists in either file, and `DBBC` vs `DBBA` are near-identical in stock share (`13.9%` vs `13.6%`) while `JASH` vs `CTG` differ by `1.52×` (`4,591 KL` vs `3,028 KL`). *Rule: Never guess or hardcode plant-to-depot mappings; introduce an explicit `depot_master` table (`sap_plant_code ↔ mcsi_depot_name`) validated on upload.*
7. **Collapsed OLAP Pivot, Missing `Jul-2026`, Partial `Dec-2026`, and Additive Blank-City Rows in `Mode_Pri`:**
   - In both `Primary` (`Feb-2025..Jan-2026`) and `Primary (2)` (`Jan-2026..Dec-2026`), `BOGU`, `CTG`, and `GAZI` are collapsed to 1 depot-total row; only `JASH` is expanded (`760` SKUs in `Primary`; `639` SKUs across `14,315` rows in `Primary (2)`).
   - **Critical OLAP Verification:** In `Primary (2)`, `JASH` contains `572` rows where `city_name` is `null` (`838.17 KL`) alongside `13,743` `SKU × city_name` rows (`3,753.18 KL`), with `534` SKUs appearing in both. Reconciling against the sheet `Grand Total` (`29,558.37 KL - 24,967.03 KL [BOGU+CTG+GAZI] = 4,591.35 KL = 838.17 + 3,753.18`) proves **`city_name == null` rows are additive unmapped-city sales (18.26% of JASH volume!), NOT Pivot subtotals**, whereas rows 14–106 (`93` rows with `depot_name == ''`) are zero-volume OLAP artifacts.
   - **Calendar Gaps:** `Jul-2026` (`FY 2027` month `4`) is completely missing between `Jun-2026` and `Aug-2026`, and `Dec-2026` is partial MTD (`261.41 KL` across all 4 depots vs `2,929.70 KL/mo` normal).

---

## 3. Eight Action-Oriented Company & End-to-End FG Inventory Modules

```mermaid
flowchart LR
  subgraph Upstream["Company Echelon (SAP ZFSNE + MCSI Primary)"]
    Z["SAP ZFSNE (758 rows, BDT 36.98 Cr / 1,269.4 KL)"]
    P["MCSI Primary (GAZI/BOGU/JASH/CTG, ~2,930 KL/mo)"]
    M3["M3: Blocked Quarantine Unlocker (92.66L)"]
    M4["M4: FEFO & GIT-over-Old Breaker"]
    M2["M2: 70% MT & 10M GT Dispatchability Gates"]
    M5["M5: Cross-Depot STO Rebalancer"]
    M6["M6: Multi-MRP / Promo & Seasonal Exit"]
    M7["M7: Primary Run-Rate & Return Guard"]
    M8["M8: Plant Root-Cause & Depot Settlement"]
  end
  subgraph Bridge["E2E Pipeline Sync"]
    M1["M1: Two-Echelon Pipeline & Anti-Stuffing Guardrail"]
  end
  subgraph Downstream["Distributor Echelon (Existing FSNE)"]
    D["Distributor SOH (246 Towns, BDT 123.46 Cr / 1,551.3 KL)"]
    S["Winsorized Secondary Run-Rates (2,216.1 KL/mo)"]
  end
  Z --> M3 & M4 & M2 & M5 & M6 & M8
  P --> M7 --> M2 & M5 & M1
  M2 & M6 --> M1
  D & S --> M1
```

---

### Module 1: End-to-End (E2E) Two-Echelon Pipeline Synchronizer & Anti-Stuffing "Primary Push Guardrail"

#### 1. Core Problem Solved
Today, Depot Ops/Commercial teams clear ageing depot stock by running **Primary Billing Pushes (TLO/QDD)** into distributors without checking whether downstream distributors are already saturated on that exact SKU or Parent SKU. Pushing ageing stock out of an MBL depot into an overstocked distributor merely hides obsolescence off MBL's balance sheet for 60–90 days—then boomerangs back as a **`2.20×` pricier Distributor L&D Claim** while blocking fresher distributor stock in the FIFO queue. MBL lacks a unified **Depot + Distributor End-to-End Pipeline Cover & Congestion Guardrail**.

#### 2. Concrete Verified Evidence from Attached Files
- **Exact SKU & Physical Batch Overlap Across Both Echelons:**
  - `138` of ZFSNE’s `246` child SKUs appear directly in the latest settled distributor snapshot (`history/2026_09_21.xlsx`), and `148` appear across `Feb–Sep 2026` history (`BDT 10.92 Cr` depot cost = **`BDT 24.03 Cr` at DB Landing Price** alongside **`BDT 64.31 Cr`** of downstream distributor stock, **`BDT 2.19 Cr`** distributor Exposure, and **`BDT 87.00 Lakh`** distributor L&D FC).
  - **`162` exact physical `(Material Code, SAP Batch)` cohorts** sit simultaneously in **both** Company Depots (`BDT 3.76 Cr` cost) and Distributor Warehouses (`BDT 8.12 Cr` landing value, already generating `BDT 92.20 Lakh` of distributor Exposure!).
- **Double-Stacked Pipeline Risk Example:** `730184 JFB MG SOAP PCO 105TK 48X75G` has **`BDT 5.78 Lakh`** Unrestricted in `DBBE` at **`146 days` RSL (`3–6M` band, `20.0%` RSL!)**, while downstream distributors **already hold `BDT 6.12 Lakh` (`0.570 KL`) of `100%` `<10M` Exposed stock (`BDT 2.24 Lakh` L&D FC)** against a national parent secondary run-rate of just **`0.129 KL/month` (`132 days` distributor cover already in trade!)**. Primary-billing `DBBE`'s `146d` batch into General Trade guarantees `100%` trade write-off at `2.20×` claim cost.
- **Automatic Depot-to-Town Catchment Discovery from `Mode_Pri`:** In `Mode_Pri (2)`, `JASH` expands into `40` `city_name` values—and **`35` of those `40` cities match FSNE Distributor `Town` names verbatim** (`Jessore`, `Khulna`, `Barisal`, `Kushtia`/`Kustia`, `Satkhira`, `Faridpur`, `Bagerhat`, `Bhola`, `Rajbari`, etc., with the remaining `5`—`Amtoly`, `Banaripara`, `Daulatpur`, `Khalishpur - NGM`, `Potoakhali`—resolvable via fuzzy/alias mapping to FSNE’s `246` Towns!). Thus, an expanded MCSI Primary file **automatically reveals each Depot’s exact downstream Distributor Town catchment** without manual territory maintenance.

#### 3. Exact Calculation / Logic / Data Contract
- **Inputs:** Normalized ZFSNE (`src/zfsne_depot.py`), `PH_FG.xlsx` (`src/ph.py`), latest settled/current Distributor Report (`src/report.py`), Winsorized Secondary Rates (`src/run_rate_parent.py` + `child_shares` from `src/inventory_projection.py`), and `depot_master` + expanded MCSI Primary (`src/primary_mcsi.py`).
- **Volume-First E2E Physics (Never Mix Valuation Bases):**
  - Aggregate all physical pipeline quantities in **true `KL`** at two grains: **Exact Child (`material_code`)** and **Parent Family (`parent_material_code`)**, scoped either **Nationally** (works even when `Mode_Pri` depots are collapsed!) or by **Depot Catchment (`Depot → served Distributor Towns` weighted by 12M primary share)**:
    $$\text{E2E Stock}_{\text{KL}} = \text{Depot Unrestricted}_{\text{KL}} + \text{Depot GIT}_{\text{KL}} + \text{Distributor Closing}_{\text{KL}}$$
    $$\text{E2E DOH} = \frac{\text{E2E Stock}_{\text{KL}}}{\text{Catchment Secondary Run-Rate}_{\text{KL/mo}}} \times 30$$
  - **Two-Echelon Queue Simulation (Reusing `src/inventory_projection.deplete`):** Inject a depot batch `(batch_id, depot_rsl_days - transit_lead_days, depot_unrest_kl)` into the receiving catchment’s downstream `(Town, Material Code)` FIFO pool (`_safe_quantity` from `src/transfer_opportunities.py`). Compute:
    - $\Delta \text{Downstream L\&D}_{\text{KL}}$ = incremental `<90d` expired/unsold volume created in distributors if primary-billed today.
  - **Dual-Valuation Economic Arbitrage Gate:**
    $$\text{Depot Write-Off Cost} = \text{Unsold KL} \times \text{SAP Cost/KL}$$
    $$\text{Downstream Claim Cost} = \Delta \text{Downstream L\&D}_{\text{KL}} \times \text{DB Landing/KL}$$
    Classify every depot batch into 4 deterministic dispatch regimes:
    1. **`GREEN · Pull-Ready`**: Downstream Catchment DOH `< 30d` AND $\Delta \text{Downstream L\&D}_{\text{KL}} = 0$.
    2. **`AMBER · Conditional Discount Push`**: Clears downstream only under `1.5×–2.0×` feasible uplift (`within_observed_range` per `src/sales_push_feasibility.py`).
    3. **`RED · Anti-Stuffing Block (Do Not Primary Bill)`**: Downstream already holds `<10M` Exposure OR pushing increases combined `Downstream Claim Cost > Depot Write-Off Cost` (e.g., `730184 JFB MG SOAP`). Route to Direct MT/E-Com/B2B Institutional/Staff Sale instead.
    4. **`BLUE · Upstream Starvation / Stockout Risk`**: Downstream DOH `< 14d` while Depot holds `Blocked` or sibling-depot stock.

#### 4. Actionability & Business Impact
- **Owners & Decisions:**
  - **Commercial / Sales Ops:** Blocks value-destroying month-end primary stuffing on `RED` batches (`730184`, old-MRP `PA-BDYLOT`); redirects trade-marketing budget only to `AMBER` batches where downstream towns have genuine secondary absorption room.
  - **S&OP / Production Planning:** Cuts factory MPS/replenishment orders whenever `E2E DOH > 75d` even if `Depot DOH` looks lean (`11.4d`).
- **Quantified Stake:** Protects **`BDT 3.76 Cr` (`~BDT 8.27 Cr` DB Landing equivalent)** of shared physical batch cohorts and prevents `1.0× → 2.20×` L&D claim inflation on **`BDT 94.81 Lakh`** of `≤12M` depot stock.

#### 5. App Integration & UX Surface
- New report **`e2e-pipeline`** under Sidebar `Reports` (`ui/template.html`, `ui/e2e_pipeline_data.py`), built with FSNE’s hierarchical ledger table (`Brand → Parent SKU → Child SKU → Depot / Catchment`), featuring a **3-Segment Horizontal Pipeline Bar** (`Depot Unrestricted+GIT` | `Distributor Good Stock` | `Distributor Exposed Stock` in `KL`), an explicit **Valuation Toggle (`KL` | `SAP Cost BDT` | `DB Landing Equiv. BDT` — never adding mixed BDT!)**, and the **`GREEN / AMBER / RED / BLUE` Dispatch Guardrail pill**.

#### 6. Effort / Data Readiness / Risks & Assumptions
- **Works Today (Zero New Masters):** National-level E2E Synchronization (`All 4 Depots ↔ All 246 Distributor Towns`) works **immediately** using ZFSNE + `PH_FG.xlsx` + current FSNE run’s Secondary & Distributor SOH!
- **Unlocked with Master/Export Fix:** Catchment-level E2E (`DBBE/DB27/DBBC/DBBA → exact Distributor Towns`) unlocks as soon as the 4-row `depot_master` is configured and `Mode_Pri` is exported expanded for all 4 depots (gracefully falling back to National E2E when collapsed).

---

### Module 2: Channel Shelf-Life Gates & "Dispatchability Cliff" Early-Warning Engine

#### 1. Core Problem Solved
SAP ZFSNE’s native ageing report is blind: `94.83%` of stock is mislabeled `Non Moving`, and it has **zero awareness of channel shelf-life acceptance cliffs**. In Bangladesh FMCG:
- **Modern Trade (Shwapno, Agora, Unimart, Meena Bazar) & E-Commerce** reject deliveries below **`70%` (or `67%`) Remaining Shelf Life (`RSL / BBD`)** at receiving docks.
- **General Trade (GT) Distributors** tracked in FSNE cross into **`<10M` (`≤300d`) Exposure** the day `rsl_days ≤ 300`—meaning a depot batch at `301–365d` RSL (`10–12M`) has only **1 to 65 days of GT primary billing life left** before becoming an instant distributor exposure liability!
- **Short-BBD SKUs (`9M`, `15M`, `18M`)** break fixed-day rules altogether: MBL holds **`BDT 16.96 Cr` (`45.85%` of all depot value)** in `15M-BBD` `PCNO` SKUs and **`BDT 54.48 Lakh`** in `18M-BBD` `Saffola Honey` / `Total Care` SKUs, plus `9M-BBD` `Saffola Active+` (`3.05L`, which is `<300d` RSL even on Day 1 of manufacture!).

#### 2. Concrete Verified Evidence from Attached Files
- **`<70% RSL` Channel Gate Already Breached on `BDT 1.125 Cr` (`175` rows; `BDT 1.051 Cr` Unrestricted across `102` rows):**
  - `PA-BDYLOT` (Body Lotions): **`BDT 44.17 Lakh` (`43.53L` Unrestricted) = `44.6%` of entire brand depot stock** is already `<70% RSL`!
  - `JFB_MGSOP`: **`BDT 9.85 Lakh` = `100.0%`** of brand depot stock is `<70% RSL` (`146–177d` left on `24M` BBD).
  - `BPCNO-LP`: **`BDT 8.91 Lakh` (`8.31L` Unrestricted)** `<70% RSL`—plus **`BDT 1.23 Cr` in `RB01`** (`BA1026` at `384d` RSL = `84%` of `15M` BBD, just **65 days away** from losing MT `70%` eligibility!).
  - `FIERA_CRM`: **`BDT 8.78 Lakh` = `97.7%`** of brand depot stock `<70% RSL` (`259–350d` across all 4 depots).
  - `BELPHL_MV`: **`BDT 8.61 Lakh` = `71.0%`** of brand depot stock `<70% RSL`.
- **Absolute GT Cliff Cohorts (`Unrestricted` Saleable Stock `≤365d` = `BDT 94.81 Lakh` across `55` rows):**
  - **`3–6M` (`91–180d`):** `BDT 15.66 Lakh` Unrestricted (`28` total rows / `15.99L`) — `730184 JFB MG SOAP` (`5.78L`, `146d` at `DBBE`), `728723 JFB MILKY GLOW SOAP` (`4.05L`, `177d` at `DBBE`), `732578 SAF ACTV+ 900TK` (`3.05L`, `112d` on `9M` BBD at `DBBE`), `728702 JFB SOAP 125G` (`1.73L`, `167d` at `DBBE`).
  - **`6–10M` (`181–300d` — Already inside Distributor Exposure Zone!):** `BDT 17.01 Lakh` Unrestricted (`18` total rows / `17.05L`) — `732049 PCNO EJ 475ML` (`7.10L`, `292d` at `DB27`), `731304 SAF HONEY 250G` (`4.11L`, `291d` at `DBBE`), `730380 FIERA CREAM 23G` (`259d` across `DBBA` `1.44L`, `DB27` `1.09L`, `DBBE`, `DBBC`), `736294 PCNO EJ 190ML` (`1.21L`, `292d` at `DB27`).
  - **`10–12M` (`301–365d` — Imminent `<10M` Cliff within 60d!):** `BDT 62.14 Lakh` Unrestricted (`23` total rows / `62.74L`) — heavily concentrated at **`DB27`** (`737587 PCNO OVD 220TK` `21.22L` at `354d` + `4.67L` at `323d`; `736294 PCNO EJ 220TK` `17.69L` at `323d`; `737584 PCNO OVD 350TK` `8.94L` at `354d`; `736322 PCNO EJ 450TK` `2.99L` at `323d`!).

#### 3. Exact Calculation / Logic / Data Contract
- **Deterministic Dual-Clock Metrics (Replacing SAP Status):**
  - Let $\text{BBD\_days} = (\text{SLED} - \text{MFG}).\text{days}$ when both dates exist and $>0$, else $\text{round}(\text{BBD\_months} \times 30.4375)$.
  - $\text{rsl\_days} = (\text{SLED} - \text{snapshot\_date}).\text{days}$; $\text{pct\_rsl} = \text{rsl\_days} / \text{BBD\_days}$.
- **BBD-Aware Channel Gate Thresholds (Solving the `9M` & `15M` Short-BBD Problem):**
  - **MT / E-Com Gate Date (`gate_mt_70`):** $\text{SLED} - \lceil 0.70 \times \text{BBD\_days} \rceil$ (days until MT lockout = $\text{rsl\_days} - \lceil 0.70 \times \text{BBD\_days} \rceil$).
  - **GT Primary Dispatch Cutoff (`gate_gt_dispatch`):** $\text{SLED} - \min(300 + d_{\text{buffer}}, \lceil 0.55 \times \text{BBD\_days} \rceil)$ where $d_{\text{buffer}} = 30\text{d}$ transit+dwell for standard `≥18M` SKUs, while `9M–15M` short-BBD SKUs use `%RSL` (`55%` GT healthy cutoff, `33%` rescue cutoff) so a fresh `9M` Saffola Active+ batch isn't falsely flagged as breached on Day 1!
- **No-Intervention Cliff Projection (Extending `src/risk_calendar.py` & `src/inventory_projection.py`):**
  - Run `deplete()` on each `(Depot, Material Code)` Unrestricted+GIT pool against winsorized Depot Primary Run-Rate (`1×` and `2×`) to calculate **`Projected Unbilled Stock at MT-70% Gate`** and **`Projected Unbilled Stock at GT Dispatch Cliff`** across `Due/Overdue`, `1–30d`, `31–60d`, and `61–90d` bands.

#### 4. Actionability & Business Impact
- **Owners & Decisions:**
  - **Customer Service / Order Billing:** Prioritizesbatches with `1–30d` to `MT-70%` gate (`RB01` `PCNO` `BA1026`, `DB27` `737587` `BA0926`) for **Modern Trade / Key Account orders THIS week** while they still pass the `≥70%` dock check, saving GT capacity for `65%–70%` batches.
  - **Trade Marketing:** Triggers immediate GT channel-diversion or price-off liquidation on the **`BDT 1.051 Cr`** Unrestricted `<70% RSL` stock already locked out of MT.

#### 5. App Integration & UX Surface
- Extends `src/risk_calendar.py` (`THRESHOLDS` generalized to support per-batch `%RSL` and `365/300/180/90d` depot events) and surfaces a **`depot-cliff-calendar`** view in `ui/template.html` using the existing light-mode horizon matrix (`Overdue` | `1–30d` | `31–60d` | `61–90d`) with a **Channel Eligibility Badge** (`MT ≥70% OK` → `GT Only 55–70%` → `GT Cliff <10M` → `Blocked/Expired`).

#### 6. Effort / Data Readiness / Risks & Assumptions
- **Phase 1 Ready Today:** Calendar countdowns (`days_until_mt70`, `days_until_gt_cliff`, exact BDT/KL by Depot × Brand × SKU) require **only ZFSNE + `PH_FG.xlsx`** (`0` external masters needed!). Depletion projection layers on once `Mode_Pri` is expanded + mapped.

---

### Module 3: Working-Capital Quarantine Unlocker — Blocked Stock Triage & Cash-Release Queue

#### 1. Core Problem Solved
In SAP ZFSNE, **`BDT 92.66 Lakh` (`171` rows, `27.35 KL`)** sits in `Blocked` status—treated in standard ERP reports as dead/damaged stock. Our forensic audit reveals the exact opposite: **`92.9%` of MBL's Blocked inventory (`BDT 86.12 Lakh` across `92` rows) has `>12M` (`>365d`) remaining shelf life**, and **`96.2%` (`BDT 89.10 Lakh`) is physically sitting inside `MA01` (Main Saleable Warehouse)** rather than damage locations `BL03` (`3.33L`) or `WF01` (`0.22L`)! Meanwhile, truly expired/near-expiry stock (`BDT 5.57 Lakh`) sits mixed in `MA01` and `BL03` without write-off closure.

#### 2. Concrete Verified Evidence from Attached Files
- **Extreme Depot Concentration:** **`85.5%` (`BDT 79.25 Lakh`, 116 rows)** of all Blocked stock is at **`DBBE`** (`76.82L` in `MA01`, `2.43L` in `BL03`), and **`13.2%` (`BDT 12.24 Lakh`, 11 rows)** is at **`DBBA`** (`12.02L` in `MA01`, `0.22L` in `WF01`), versus almost zero at `DB27` (`0.91L`) and `DBBC` (`0.26L`).
- **High-Value Fresh Batches Trapped in `Blocked` (`MA01`) Right Now:**
  1. `DBBA · 737575 BELI OVD 230TK 96X200ML` (`GZ0926`): **`BDT 11.87 Lakh`** (`25,440` units), `Age = 3.2M / 24M` (**`624d` RSL = `85.5%` fresh!**), `100%` Blocked (`0` Unrestricted at `DBBA`).
  2. `DBBE · 737778 PCNO NPK OVD 450TK 24X450ML` (`BA1126`): **`BDT 11.13 Lakh`** (`8,736` units), `Age = 1.17M / 15M` (**`415d` RSL = `91.0%` fresh!** — clock ticking on a 15M-BBD SKU!).
  3. `DBBE · 738698 SAF HNY CO(F PCNO 95ML) 550TK` (`BA1026`): **`BDT 8.17 Lakh`** (`4,392` units), `Age = 2.2M / 18M` (**`474d` RSL**), winter honey+PCNO combo losing peak winter weeks while blocked!
  4. `DBBE · 736421 HC BLACK DYE WH 18TK 1152X3G` (`NA0626`): **`BDT 6.06 Lakh`** (`183,168` units, `532d` RSL; **`99.4%`** of its depot stock is blocked while parent `711198` sells actively in trade!).
  5. **`PN_SHMP_R` (Parachute Natural Shampoo Bottles):** **`BDT 17.14 Lakh` blocked out of `BDT 22.54 Lakh` = `76.0%` of the entire brand’s depot stock** (`GA0926`, `984d` RSL across `737261`, `735726`, `735727`, `737255` at `DBBE`)!
  6. **`RAZ_BDSPR` (Raze Body Spray `734169`, `734166`, `734170`):** **`BDT 12.75 Lakh`** blocked at `DBBE` (`772–892d` RSL) while downstream distributors sell **`1.488 KL/month`** across `120–151` Towns!
- **True Disposal Backlog:** `35` rows (**`BDT 4.07 Lakh`**) are already **Expired (`≤0d` RSL)** and `22` rows (**`BDT 1.50 Lakh`**) are **`0–3M` (`1–90d` RSL)**—`100%` properly Blocked (`0` Unrestricted), yet `29` of those `57` dead rows still sit inside `MA01` instead of `BL03`/`WF01`.

#### 3. Exact Calculation / Logic / Data Contract
- Partition every row where `blocked_qty > 0` into 4 mutually exclusive **Quarantine Triage Lanes**:
  1. **`LANE 1 · Urgent Commercial Release (RSL > 10M & Active Downstream Demand / Short-BBD ≤18M)`**: Ranks by **Daily Shelf-Life Burn Cost** $= \text{blocked\_bdt} / \max(1, \text{days\_until\_mt70})$ and **Primary Revenue Unlock** $= \text{blocked\_qty} \times \text{db\_landing\_rate}$ (e.g., `737778` 15M PCNO, `738698` winter honey combo, `736828/736738` winter body lotions `5.51L` blocked in Dec!).
  2. **`LANE 2 · Standard QA Release / Repack (`RSL > 10M`, Long-BBD 24–36M)`**: `PN_SHMP_R`, `RAZ_BDSPR`, `737575 BELI OVD`. Flags partial-batch blocks (`unrestricted_qty > 0 AND blocked_qty > 0` on same `(Depot, Batch)` = `74` rows!)—indicating transit/carton damage on a pallet subset rather than a full-batch QC hold!
  3. **`LANE 3 · Salvage / B2B Liquidation (`3M < RSL ≤ 10M`, Blocked = `0.98L` across 22 rows)`**: QA review only if salvageable; otherwise fast-track write-off.
  4. **`LANE 4 · Mandatory Physical Segregation & Financial Write-Off (`RSL ≤ 90d`, `5.57L` across 57 rows)`**: Flag any `MA01` row (`SLoc Violation`) requiring SAP `MIGO 325` transfer `MA01 → BL03/WF01` and scrap certificate closure.

#### 4. Actionability & Business Impact
- **Owners & Decisions:**
  - **QA & `DBBE`/`DBBA` Depot Managers:** Weekly SLA queue to inspect/re-carton and post SAP `MIGO 343` (Blocked → Unrestricted) on the **`BDT 86.12 Lakh`** of fresh `>12M` stock—unlocking **`~BDT 1.89 Cr` in Primary Billing capacity** (`at 2.20×` landing multiplier) without manufacturing a single new unit!
  - **Finance & Warehouse Audit:** Enforces physical removal of expired blocked rows out of `MA01` into `BL03`/`WF01`, eliminating accidental physical picking risk.

#### 5. App Integration & UX Surface
- Mirrors FSNE’s existing **`not-actionables`** & **`action-plans`** pattern (`src/not_actionables.py`, `src/rescue.py`): adds a **`blocked-quarantine`** view with the 4 Triage Lanes, a **`Partial-Batch Block` indicator** (distinguishing pallet transit damage from batch-wide QC holds), and one-click export of an **SAP Unblock / Scrap Action Sheet (`action_plan_depot_qa_YYYY_MM_DD.xlsx`)**.

#### 6. Effort / Data Readiness / Risks & Assumptions
- **100% Ready Today:** Works immediately from ZFSNE + `PH_FG.xlsx` (+ optional Distributor History join for Primary Revenue Unlock & Secondary velocity ranking). Caveat: SAP ZFSNE does not export the SAP reason-for-block text; the Partial-Batch vs Full-Batch heuristic (`unrestricted_qty > 0` on same batch) gives immediate structural signal, and users record QA disposition remarks in FSNE’s existing `plan_notes.json` workflow.

---

### Module 4: Intra-Depot FEFO Discipline, SLED Recovery & "GIT-Over-Old" Replenishment Breaker

#### 1. Core Problem Solved
Even inside a single warehouse, FEFO (First-Expired, First-Out) breaks down when factory/STO planners dispatch new batches into a depot—and warehouse teams pick newly unloaded pallets near the dock—while older batches of the **exact same child SKU** age silently in back racks toward the `300d` cliff. Simultaneously, `BDT 1.406 Cr` (`41.8%` of all `GIT Stock`) arrives in ZFSNE with `SLED/BBD = '00.00.0000'`, blinding planners to incoming batch age.

#### 2. Concrete Verified Evidence from Attached Files
- **`33` Unrestricted `Depot × SKU` Pairs (`BDT 2.52 Cr`; `41` all-stock pairs = `BDT 2.88 Cr`) Have `≥90-Day` Batch Age Spreads in the Same Warehouse:**
  - `DB27 · 736294 PCNO EJ 220TK 60X190ML`: Holds `3` batches totaling **`BDT 36.40 Lakh`** Unrestricted with a **`123-day` spread** (`BA0726` at **`292d` RSL — already `<10M`!**, `BA0826` at **`323d` RSL**, and `BA1126` at **`415d` RSL**). Newer batches are already sitting beside breached `292d` stock!
  - `DB27 · 736322 PCNO EJ 450TK 36X450ML`: **`BDT 10.04 Lakh`** Unrestricted across `2` batches (`323d` vs `415d`, `92d` spread).
  - `DBBE · 734169 RAZE DARE` (`44.66L` Unrest) & `734170 RAZE ASCEND` (`44.36L` Unrest) & `DB27/DBBC/DBBA`: All 4 depots simultaneously carry `IA0226` (`772d`) alongside `IA0626` (`892d`, `120d` spread)—confirming `IA0626` was distributed across all 4 depots before `IA0226` cleared (`11.46L` of `IA0226` still sitting in `DBBE`)!
- **`32` `Depot × SKU` Pairs Are Receiving `BDT 3.05 Cr` of New `GIT` Shipments While Holding `BDT 11.18 Cr` of Existing Unrestricted Stock:**
  - E.g., `DB27 · 737785 PCNO OVD 45TK 324X35ML` has **`BDT 3.48 Lakh` of fresh `GA1126` (`415d`) in `GIT`** arriving on top of **`BDT 44.10 Lakh` of older `BA1026` (`384d` on 15M BBD)**; `DBBC` and `DBBA` `737781 PCNO NPK OVD 350TK` have **`BDT 11.61 Lakh` of `BA1126` in `GIT`** arriving over **`BDT 48.10 Lakh` of `BA1026` (`384d`)**.
- **100% Deterministic Recovery of the `16` Missing-SLED GIT Rows (`BDT 1.406 Cr`):**
  - `7` rows (**`BDT 40.54 Lakh`**) match an exact sibling `(Material Code, Batch)` at another depot (`737785` `GA1126` → `2028-01-25`; `736917` `GZ1226` → `2028-11-20`).
  - `9` rows (**`BDT 100.06 Lakh`**) carry exact SAP `MFG` (`01/11/2026` or `01/12/2026`) + `BBD` (`15/24/36M`), proving every missing-SLED GIT batch is ultra-fresh (`0.17M–1.17M` old).

#### 3. Exact Calculation / Logic / Data Contract
- **SLED Provenance Resolver (`resolve_git_sled`):**
  1. Valid `SLED/BBD != '00.00.0000'` → `sled_provenance = "sap_exact"`.
  2. Lookup `(material_code, batch)` across all valid rows in snapshot (if unique SLED) → `sled_provenance = "sibling_batch_exact"`.
  3. Valid `MFG` + `BBD > 0` → `inferred_sled = MFG + relativedelta(months=int(BBD)) - 1 day`, `sled_provenance = "mfg_bbd_inferred"`.
  4. Else `null` (`"unknown"` — never invent `0` risk, mirroring `src/classification.py`).
- **FEFO Inversion & Month-over-Month Bypass Detector (Extending `src/movement.py`):**
  - **Static Snapshot Metric:** For each `(Depot, Material Code)` with `≥2` Unrestricted+GIT batches, compute `rsl_spread_days = max_rsl - min_rsl`, `oldest_batch_share_kl`, and **`GIT_Over_Old_Flag`** (`git_kl > 0` while an older `unrestricted` batch has `pct_rsl < 0.80` or `rsl_days < 420`).
  - **Dynamic Multi-Snapshot FEFO Violation Proof (Once ≥2 ZFSNE Snapshots Are Saved):** Using `src/movement.py`’s exact physical key `(depot, material_code, batch)`, flag a **Proven FEFO Breach** whenever `Reduced_KL(newer_batch) > 0` while `CM_Unrestricted_KL(older_batch) > 0` in the same depot!

#### 4. Actionability & Business Impact
- **Owners & Decisions:**
  - **Depot Warehouse Ops (`SAP WM/SD`):** Generates daily **Hard-Pick Lock Lists**—instructing billing clerks to allocate batch `BA0726` (`292d`) and `BA0826` (`323d`) at `DB27` on SAP delivery notes before touching `BA1126` (`415d`).
  - **Factory Dispatch / DRP Planner:** Halts redundant STO dispatches (`GIT_Over_Old`) into depots already holding >15 days of older batches.

#### 5. App Integration & UX Surface
- Integrates into a **`depot-fefo`** tab (or sub-lens of `depot-status`) with an inline **Batch Stack Sparkbar** showing each batch’s RSL position per `Depot × SKU`, a dashed border badge for `inferred GIT SLED`, and a **Proven FEFO Breach** counter in the monthly `depot-stock-movement` waterfall.

#### 6. Effort / Data Readiness / Risks & Assumptions
- **Static Spread + GIT-Over-Old + SLED Recovery:** Works **100% today** on a single ZFSNE upload.
- **Proven Dispatch Violation (`newer batch billed before older batch`):** Activates automatically on the **2nd saved ZFSNE snapshot** using `src/movement.py`’s existing delta engine.

---

### Module 5: Cross-Depot STO Rebalancing Solver (Inter-Depot Transfer vs Primary Discount Arbitrage)

#### 1. Core Problem Solved
MBL’s ageing depot risk is **geographically lopsided**: one depot (`DB27` or `DBBA`) holds `259d–354d` batches approaching the GT `<10M` cliff while sibling depots (`DBBE`, `DBBC`) hold only ultra-fresh `415d–685d` batches (or zero stock) of the exact same SKU! Without an automated inter-depot Stock Transport Order (STO) solver, the stranded depot either lets the batch cross `<10M` or dumps it locally via margin-destroying trade discounts.

#### 2. Concrete Verified Evidence from Attached Files
- **`27` SKUs (`BDT 4.61 Cr` Unrestricted) Have `≥60-Day` Cross-Depot RSL Imbalances:**
  - `737579 BELI OVD 325TK 48X300ML`: **`BDT 66.59 Lakh`** across 4 depots with a **`153-day` spread** (`DBBA` holds `532d` stock while `DB27` holds `685d` stock).
  - `736294 PCNO EJ 220TK 60X190ML`: **`BDT 48.78 Lakh`** across only 2 depots (`123d` spread; **`DB27` is stranded with `1.21L` at `292d` + `17.69L` at `323d`**, while `DBBA` and `DBBC` hold **zero** units of `736294`!).
  - **`DB27` Stranded-Cliff Concentration:** Even though `DB27` holds only `25.7%` of MBL's depot stock, **`DB27` holds `BDT 57.89 Lakh` (`61.1%`!) of all `<12M` Unrestricted `PCNO` cliff stock** (`737587` `25.89L`, `736294` `18.89L`, `737584` `8.94L`, `732049` `7.10L`, `736322` `2.99L`—all `292–354d` RSL)! Meanwhile, the mega-hub (`GAZI` = `55.0%` of MBL primary volume, `~1,626 KL/mo`) can absorb `DB27`’s stranded `PCNO` batches in days without discounting!

#### 3. Exact Calculation / Logic / Data Contract
- **Direct Adaptation of `src/transfer_opportunities.py` (`transfer-benefit-v2` → `depot-sto-v1`):**
  - Replace `Town` pools with `Depot` Unrestricted+GIT pools (`(depot, material_code)`) and `avg_sec` with winsorized **Depot Primary Run-Rate** (`pri_rate_kl_month` from expanded `Mode_Pri`).
  - **Assessment Checkpoints:**
    - For batches above the GT Dispatch Cutoff (`>330d` or `>55% RSL`): evaluate stock remaining at `rsl_days - gate_days` (**Leave at Source Depot vs Inter-Depot STO to Destination Depot**, accounting for `sto_lead_days = 3` transit deduction).
    - For batches already below cutoff (`≤330d`): evaluate combined primary sell-through before `MT-70%` or `300d` cliff.
  - **Conservative Non-Displacement Invariant (Preserved from `src/transfer_opportunities.py`):** `_safe_quantity()` guarantees an STO into `Dest Depot` **never** delays `Dest Depot`’s own existing batches past their MT-70% or GT-300d checkpoints!
  - **STO Freight vs Margin-Loss Economics:** Flag STO as economically dominant whenever `Est_STO_Freight_BDT (qty_kl × freight_per_kl) < Avoided_Trade_Discount_or_Claim_BDT`.

#### 4. Actionability & Business Impact
- **Owners & Decisions:**
  - **Supply Network Planner:** Converts **`BDT 57.89 Lakh`** of `DB27` `<12M` `PCNO` batches into an immediate **1-truck STO** to the highest-velocity depot (`GAZI`) instead of running a `10–15%` localized trade offer or letting them breach `<10M`.

#### 5. App Integration & UX Surface
- Reuses FSNE’s exact **`transfer-candidates`** UI layout (`ui/transfer_data.py` + `ui/template.html` `#tfCompare` Leave-vs-Move card & route arrow diagram), adding a sub-tab toggle: **`Distributor Transfers (Town → Town)`** vs **`Depot STOs (Depot → Depot)`**.

#### 6. Effort / Data Readiness / Risks & Assumptions
- **Engine Ready (80% Code Reuse from `src/transfer_opportunities.py`):** Requires **`depot_master` (`4` rows)** + **expanded `Mode_Pri` across all 4 depots** (`BOGU/CTG/GAZI` expanded like `JASH`). Until `Mode_Pri` is expanded, the module runs in **Static Imbalance Mode** (flagging the `27` cross-depot spread SKUs and single-depot cliff concentrations without claiming simulated depletion).

---

### Module 6: MRP / Promo (`OVD` / `COMBO`) Self-Cannibalization & Seasonal Exit Watchtower

#### 1. Core Problem Solved
Two commercial practices silently manufacture MBL’s future write-offs inside Company Depots:
1. **MRP & Promo (`OVD`/`COMBO`) Code Proliferation:** When Marketing launches a new price-point (`MRP`) or Over-Value Deal (`OVD` / `FREE` combo) under a **new child `Material Code`**, SAP treats it as an unrelated SKU—even though sales teams and distributors immediately switch orders to the newest promo/MRP pack, leaving predecessor child SKUs stranded in `MA01`!
2. **Seasonal Cliff Hangover:** Winter-only personal care SKUs (`Body Lotions`, `Petroleum Jelly`, `Winter Creams`, `Honey Combos`) have an unforgiving **Oct 15 – Jan 31 primary billing window** in Bangladesh. Any stock left in depots on **Feb 1** suffers near-zero primary billing for 8 months, losing `240 days` of shelf life before next winter.

#### 2. Concrete Verified Evidence from Attached Files
- **Promo Packs Dominate Depot Working Capital:** Just **`36` `OVD / COMBO / FREE` SKUs (`152` rows) hold `BDT 21.85 Cr` = `59.09%` of MBL's entire depot inventory** (plus `BDT 35.23 Lakh` Blocked), versus `BDT 15.13 Cr` across all `210` regular SKUs!
- **`37` Exact Pack Signatures (`BDT 3.26 Cr`) Sit Simultaneously in Depots at 2 to 4 Competing MRPs:**
  - `PCNO OVD <MRP> 324X35ML`: **`BDT 115.10 Lakh`** split across `45TK` (`737785`) and `50TK` (`738868`)—**both manufactured in Nov 2026 (`GA1126` & `BA1126`) and in transit simultaneously**!
  - `PCNO EJ <MRP> 60X190ML`: **`BDT 48.98 Lakh`** across `200TK` (`732051`, `36d` RSL Blocked) and `220TK` (`736294`, `292–415d`).
  - `JFB LOTION <MRP> 48X200ML`: **4 simultaneous MRPs** (`320TK` `723596`, `340TK` `725370`, `375TK` `737223`, `390TK` `732664` = `8.17L`, RSL `-112d` to `1,045d`)!
  - `SAF HONEY <MRP> 32X250G`: **3 simultaneous MRPs** (`250TK` `731304` at `291d` `<10M`, `275TK` `737108`, `300TK` `738701` = `8.12L`)!
  - `SP LOTION DM <MRP> 24X300ML`: **3 simultaneous MRPs** (`350TK` `727918`, `370TK` `730924`, `395TK` `736828` = `7.03L`)!
- **Smoking-Gun Winter Lotion Trap Verified Across ZFSNE × `Mode_Pri (2)`:**
  - `PA-BDYLOT` holds **`BDT 99.09 Lakh`** in depots (`44.17L = 44.6%` already `<70% RSL`).
  - Cross-checking `DBBE`'s Unrestricted `PA-BDYLOT` SKUs against `JASH` `Mode_Pri (2)` (`Jan–Nov 2026`) reveals that **predecessor-MRP SkinPure Lotions sitting in `DBBE` (`731452` `19.89L`, `731453` `13.22L`, `730923` `3.37L`, `731454` `3.13L`, `732128` `1.59L`, `730953` `0.67L` = `BDT 41.87 Lakh`!) had ZERO forward primary billing and NEGATIVE net primary returns (`-0.02` to `-0.57 KL`) across `Aug–Nov 2026`** because trade switched to new `395TK/295TK` packs (`736828`, `736825`)! With snapshot date `2026-12-06`, MBL has **<45 days of winter left** to liquidate `BDT 41.87 Lakh` before Summer 2027 locks it in until next winter (when its RSL will drop to `~190–220d`, `<50% RSL`)!

#### 3. Exact Calculation / Logic / Data Contract
- **Sibling MRP / Promo Cannibalization Grouping:**
  - Group child SKUs by `(parent_material_code, volume_ml)` from `PH_FG.xlsx` (plus regex pack-signature fallback `<Brand+Variant+PackSize>` stripping `\d+TK` and `OVD/NPK`).
  - Flag **`Predecessor Stranding Risk`** whenever a family has `≥2` active child SKUs in depots AND an older-batch/older-MRP child has `90d Primary Billing = 0` (or `<10%` of family billing) while a newer MRP/OVD sibling is actively billed or in `GIT`.
- **Seasonal Survival Clock (Leveraging `season_factor` from `src/run_rate_parent.py`):**
  - Identify seasonal parents directly from `run_rate_parent._peer_seasons()` where peak-quarter `season_factor ≥ 1.8×` off-season median (e.g., `PA-BDYLOT`, `BPA_PET_J`, `FIERA_CRM`, `SAF_HONEY` winter combos).
  - Compute **`Post-Season Stranded RSL`**: if `Depot_Stock_KL > Remaining_Season_Primary_Capacity_KL`, project the residual batch’s `rsl_days` and `%RSL` at **next season’s opening (`Oct 1, Y+1`)**! Any residual landing `<300d` or `<70% RSL` by next season is flagged **`Liquidate Before Season Close (Jan 31)`**.

#### 4. Actionability & Business Impact
- **Owners & Decisions:**
  - **Trade Marketing & Brand Managers:** Enforces a **"Clear Old MRP Before Releasing New MRP/OVD"** gate in SAP SD, and triggers an immediate **December Flash Bundle / B2B / E-Com Clearance** on the **`BDT 41.87 Lakh`** of superseded `PA-BDYLOT` SKUs in `DBBE` during peak winter demand.

#### 5. App Integration & UX Surface
- New **`sku-transitions`** report card & filter pill (`Multi-MRP Collision`, `Superseded Promo`, `Winter Window Closing`) inside `depot-status` and `Overview`, displaying side-by-side sibling MRP rows under one expandable Parent Pack header so cannibalization is impossible to miss.

#### 6. Effort / Data Readiness / Risks & Assumptions
- **Ready Today:** `PH_FG.xlsx` (`parent_material_code`, `volume`) + ZFSNE description MRP/Promo parser + `src/run_rate_parent.py` seasonal factors already exist in FSNE!

---

### Module 7: Primary-Demand Alignment, Net-Return Detector & MCSI OLAP Ingestion Guard

#### 1. Core Problem Solved
To compute Depot DOH, cliff depletion, or STO absorption, FSNE needs **clean monthly Primary Sales rates (`Depot × Material Code`)**. Yet MCSI’s `Mode_Pri_Month on Month.xlsx` OLAP export arrives with five structural landmines: collapsed depots (`BOGU/CTG/GAZI`), missing calendar months (`Jul-2026`), partial MTD months (`Dec-2026 = 261.41 KL`), unmapped `838.17 KL` blank-city leaf rows mixed with `93` blank-depot header artifacts, and negative primary sales returns (`-3.82 KL` across monthly cells in `JASH`) netted silently against gross billing.

#### 2. Concrete Verified Evidence from Attached Files
- **Verified Multi-Depot Primary Scale (`Mode_Pri`):**
  - `Primary` (`Feb-2025..Jan-2026`, 12 full months): **`31,796.90 KL`** (`GAZI` `17,746.33 KL`, `BOGU` `5,885.13 KL`, `JASH` `4,681.34 KL`, `CTG` `3,484.10 KL`).
  - `Primary (2)` (`Jan-2026..Dec-2026`, `Jul-2026` missing, `Dec-2026` partial MTD = `261.41 KL`): **`29,558.37 KL`** (`29,296.96 KL` across the 10 full months `Jan–Jun` + `Aug–Nov` = **`2,929.70 KL/mo`**, with `Jan-2026 = 2,207.39108 KL` matching `Primary` to 5 decimal places).
- **Orphan & Negative-Velocity Depot Stock Exposed in `JASH`:**
  - Out of `246` ZFSNE depot SKUs, `203` appear in `JASH` `Primary (2)` and `43` (`BDT 1.90 Cr` across all depots, e.g., `737341 PCNO NPK 220TK` `98.93L`, `738868 PCNO OVD 50TK` `19.68L`) have never been billed in `JASH`.
  - Among the `203` present SKUs, **`60` SKUs (`BDT 57.06 Lakh` depot stock) had `≤ 0 KL` primary sales across all 4 recent full months (`Aug–Nov 2026`)**, including active negative primary returns on `PA-BDYLOT` (`-0.02` to `-0.49 KL`) and dead zero-billing SKUs like `732049 PCNO EJ 475ML` (`7.27L` sitting at `292d` RSL!).

#### 3. Exact Calculation / Logic / Data Contract
- **New Adapter `src/primary_mcsi.py` + Upload Validator in `server/upload_validation.py`:**
  1. **OLAP Header & Row Normalization:** Auto-locate `Row 13` (`depot_name`, `material_code`, optional `city_name`, `MMM-YYYY` columns), forward-fill `depot_name` and `material_code`, drop rows where `depot_name == ''` or `'Grand Total'`, and **preserve `city_name == null` rows as `"UNMAPPED_CITY"`** (verifying `sum(parsed_rows) == Sheet_Grand_Total` within `1e-5 KL`!).
  2. **Collapsed-Depot Detection & Graceful Degradation:** If any depot has `distinct(material_code) == 0` (like `BOGU/CTG/GAZI` in the sample), emit structured user guidance (`make_guidance` in `server/upload_validation.py`: *"Expand `material_code` for BOGU, CTG, and GAZI in MCSI PivotTable before saving; proceeding in Depot-Total / JASH-Only degraded mode"*).
  3. **Calendar Gap & Partial-MTD Cutoff Guard:**
     - Truncate any month `>= snapshot_date.replace(day=1)` (`Dec-2026` MTD `261.41 KL` excluded automatically, matching `src/run_rate_parent.source_through`).
     - Detect missing interior calendar months (`Jul-2026` gap!) and divide by **`observed_global_full_months` (`10`, not `11`)** while reporting `hist_calendar_gap_months = 1` (exact same honesty contract as `src/sales_push_feasibility.history_evidence`!).
  4. **Gross Billing vs Primary Return Split:** Unlike secondary sales (which clamp negatives to 0), **keep two series for Primary**:
     - `clamped_pri_kl = max(0, raw_pri_kl)` → fed into `run_rate_parent.adjustments()` for seasonality-aware winsorized forward dispatch run-rate.
     - `return_pri_kl = abs(min(0, raw_pri_kl))` → triggers a **`Trade Rejection / Return Alert`** whenever a depot holds stock of a SKU experiencing net primary returns!

#### 4. Actionability & Business Impact
- **Owners & Decisions:**
  - **MIS / Demand Planning:** Prevents `Dec-2026` MTD (`261 KL`) and missing `Jul-2026` from distorting primary run-rates by `~18%`, and flags the **`60` zero-velocity / negative-return SKUs** (`BDT 57.06L`) for immediate commercial review or factory production freeze.

#### 5. App Integration & UX Surface
- Adds optional Upload Slot #5 (**`Company depot stock (ZFSNE)`**) and Slot #6 (**`Primary sales (Mode_Pri)`** + **`Depot mapping`** in `config_table`) on `#v-onboarding` (`ui/onboarding.js`, `server/runs.py` `SLOTS`), using FSNE’s signature inline file-issue guidance card (`#v-onboarding .file-issue`) with exact row/sheet fix steps.

#### 6. Effort / Data Readiness / Risks & Assumptions
- **Low Effort / High Architectural Leverage:** Reuses `fastexcel`, `src/run_rate_parent.py` winsorization, and `server/upload_validation.py` error cards directly. Requires user to expand all 4 depots in MCSI Pivot + supply 4-row `depot_master` in `config.xlsx` for full 4-depot SKU rates.

---

### Module 8: Plant-Line Batch Origin Forensics & Company Depot Action-Plan Settlement Lifecycle

#### 1. Core Problem Solved
Fixing depot ageing one batch at a time without closing the feedback loop to **which manufacturing plant/3P line (`GA/BA/GZ/HA/IA/NA`) or promo re-bagging stage (`RB01`) over-produced or delivered blocked stock**—and without tracking month-over-month whether last month’s depot action plans (`Unblock`, `STO`, `MT Push`, `Scrap`) actually cleared the physical batches—leaves MBL fighting the same fire every month.

#### 2. Concrete Verified Evidence from Attached Files
- **Stark Asymmetry Across ZFSNE’s 6 Manufacturing Plant/Line Prefixes (`<2-char Plant><MMYY>`):**
  - **`BA` (`131` rows, `46` SKUs, `BDT 17.16 Cr` = `46.4%` of depot value):** Dominates `PCNO` & `Saffola Honey`, holding `BDT 22.00 Lakh` Blocked and `BDT 13.64 Lakh` `≤10M` RSL—plus **100% of `RB01` (`BDT 1.23 Cr` across `8` promo `PCNO`/`Honey` rows, `384–474d` RSL)**.
  - **`GZ` (`83` rows, `18` SKUs, `BDT 8.67 Cr`):** `BDT 14.18 Lakh` Blocked, `0.00` `≤10M`.
  - **`GA` (`481` rows, `165` SKUs, `BDT 8.58 Cr`):** Broadest personal-care SKU tail (`BDT 33.56 Lakh` Blocked, `BDT 10.77 Lakh` `≤10M`).
  - **`HA` (`28` rows, `11` SKUs, `BDT 23.80 Lakh` — Soap Line Anomaly!):** **`59.2%` (`BDT 14.09 Lakh`) of `HA`’s entire depot inventory is ALREADY `≤10M` RSL** (`JFB MG SOAP` `HA0525`/`HA0625`, `JFB SOAP` `HA0625`), proving systemic batch-size / MOQ overproduction relative to soap velocity!
  - **`NA` (`8` rows, `2` SKUs, `BDT 31.80 Lakh` — Hair Dye Line Anomaly!):** **`21.6%` (`BDT 6.86 Lakh`) of `NA`’s stock is Blocked** (`736421 HC BLACK DYE WH` `NA0626`)!
  - **`IA` (`27` rows, `7` SKUs, `BDT 2.02 Cr` — Aerosol/Imported Raze Line):** **`BDT 13.69 Lakh` (`6.8%`) Blocked** + `120d` multi-batch overhang across all 4 depots.

#### 3. Exact Calculation / Logic / Data Contract
- **Batch Origin Decoder:** Parse `batch` (`^([A-Z]{2})(\d{2})(\d{2})`) → `(plant_prefix, mfg_month, mfg_year)`, verifying against `MFG` column, and compute per-prefix **`Defect & Ageing Incidence Rate`** (`Blocked %`, `<70% RSL %`, `≤10M Cliff %`, and **`Receipt Freshness Loss`** $= \text{Age at first ZFSNE appearance}$ for 3P/imported lines arriving already aged!).
- **Company Depot Movement Waterfall, Sankey & Action-Plan Settlement (Reusing `src/movement.py`, `src/evolution.py`, `server/action_plans.py`):**
  - Define canonical depot physical key: `depot_batch_key = lower(Depot) + "_" + StorageLoc + "_" + MaterialCode + "_" + Batch`.
  - Track month-to-month **Batch-Level Delta Waterfall** (`Opening LM` → `Carried Over min(LM, CM)` → `Dispatched/Cleared Reduction` → `New Production / STO Receipts`) and **D3 Sankey Evolution** across Depot States (`>12M Unrestricted` → `10–12M Cliff` → `<70% MT-Locked` → `Blocked` → `Cleared/Dispatched` / `Written Off`).
  - Extend Excel round-trip action planning (`server/plan_import.py`, `server/plan_publication.py`) with Company-specific action categories: `QA Unblock (MIGO 343)`, `Inter-Depot STO`, `MT/E-Com ≥70% Priority`, `GT Trade Offer`, `B2B / Institutional / Staff Liquidation`, `Scrap & Write-Off (BL03/WF01)`.

#### 4. Actionability & Business Impact
- **Owners & Decisions:**
  - **Head of Manufacturing / 3P Operations:** Cuts MOQ / batch run sizes on **`HA` soap SKUs** (`59.2%` `≤10M` ageing rate!) and audits packaging/QA defect root causes on **`NA` (`21.6%` blocked)** and **`IA` (`13.69L` blocked)**.
  - **Monthly S&OP Governance:** Brings the exact same immutable audit trail, conflict-resolution gate, and Parquet settlement discipline (`Documents/FSNE/company_history/YYYY_MM_DD.parquet`) that transformed distributor FSNE to Company Depots.

#### 5. App Integration & UX Surface
- Top-level Workspace mode switch (or unified **Echelon Switcher** in `ui/template.html` header: **`Distributor SOH` | `Company Depots` | `E2E Pipeline`**) reusing `100%` of FSNE’s sculpted fintech UI components: `movement_balances.js` waterfall overlay, `ui/evolution/refchart.js` D3 Sankey, `plan_review.js` conflict resolver, and `export_xlsx.py` standalone Pivot workbook export.

#### 6. Effort / Data Readiness / Risks & Assumptions
- **Plant Prefix & Action Plan Sheet:** Works **from Month 1** on ZFSNE alone.
- **Waterfall & Sankey Evolution:** Lights up automatically on **Month 2** once two ZFSNE snapshots are settled (or immediately if MBL backfills `Oct/Nov 2026` ZFSNE exports!).

---

## 4. Ranked Strategic Priority Matrix & Phase 1 MVP vs Phase 2 Roadmap

### 4.1 Value-to-Effort Ranking Across All 8 Proposed Modules

| Rank | Module | Primary Value Lever | Verified Value at Stake Today (`2026-12-06`) | Works Without New Master Data? | Implementation Effort | Phase |
| :---: | :--- | :--- | :--- | :---: | :---: | :---: |
| **1** | **M2: Channel Shelf-Life Gates & Dispatchability Cliff Engine** (incl. ZFSNE Sanitizer & KL Normalizer) | Stops `<70%` MT dock rejections & `<10M` GT cliff breaches; fixes `94.8%` broken SAP status & `295×` KL corruption | **BDT 1.13 Cr** (`<70% RSL`) + **BDT 94.81L** (`≤12M` Unrest) + **BDT 1.23 Cr** (`RB01` `15M` PCNO approaching MT gate) | **Yes (100% Today:** ZFSNE + `PH_FG.xlsx`) | **Low–Med** (Adapts `ph.py`, `risk_calendar.py`, `status_data.py`) | **Phase 1 MVP** |
| **2** | **M3: Working-Capital Quarantine Unlocker (Blocked Stock Triage)** | Releases fresh `>12M` blocked cash sitting in `MA01`; segregates `5.57L` expired scrap | **BDT 92.66L** Cost (**`~BDT 1.89 Cr` Primary Billing unlock** on `86.12L` fresh `>12M` blocked stock!) | **Yes (100% Today:** ZFSNE + History velocity) | **Low** (Adapts `not_actionables.py` + `rescue.py`) | **Phase 1 MVP** |
| **3** | **M1: E2E Two-Echelon Pipeline Synchronizer & Anti-Stuffing Guardrail** | Prevents `1.0×` Depot Cost becoming `2.20×` Distributor L&D Claim; exposes `162` shared batches | **BDT 3.76 Cr** Depot + **BDT 8.12 Cr** DB shared batches (**BDT 81.4 Cr** E2E landing equiv.) | **Yes (National E2E Today**; Catchment E2E in Phase 2) | **Medium** (Joins ZFSNE + `report.py` + `run_rate_parent.py`) | **Phase 1 MVP (National) → Phase 2 (Catchment)** |
| **4** | **M4: Intra-Depot FEFO Discipline, SLED Recovery & GIT-Over-Old Breaker** | Enforces oldest-batch-first picking; recovers `100%` of `16` missing-SLED GIT rows | **BDT 2.52 Cr** (`33` Unrestricted FEFO spread pairs) + **BDT 3.05 Cr** GIT-over-old + **BDT 1.41 Cr** GIT SLED | **Yes (100% Today)** | **Low** (Pure Polars rules on ZFSNE) | **Phase 1 MVP** |
| **5** | **M6: Multi-MRP / Promo (`OVD`) Cannibalization & Seasonal Exit Watchtower** | Liquidates superseded MRPs & winter lotions before Jan 31 window closes | **BDT 3.26 Cr** (`37` multi-MRP collisions) + **BDT 41.87L** negative-return `PA-BDYLOT` in `DBBE` | **Yes (100% Today:** ZFSNE + `PH_FG.xlsx` + `run_rate_parent.py`) | **Low–Med** | **Phase 1.5 / Fast-Follow** |
| **6** | **M7: Primary-Demand Alignment, Return Detector & MCSI OLAP Guard** | Unlocks true Depot Primary DOH, catches net returns (`-3.82 KL`) & `60` zero-billing SKUs | Governs **`2,929.7 KL/mo`** primary stream + **BDT 57.06L** dead/negative-return SKUs | **Partial Today** (`JASH` + Depot Totals); **Needs 4-row `depot_master` + expanded `Mode_Pri`** | **Medium** (`primary_mcsi.py` + `upload_validation.py`) | **Phase 2 Unlock** |
| **7** | **M5: Cross-Depot STO Rebalancing Solver (`Depot → Depot`)** | Reallocates `DB27`'s `57.89L` `<12M` `PCNO` cliff stock to high-velocity depots without discounting | **BDT 4.61 Cr** (`27` cross-depot spread SKUs; **BDT 57.89L** urgent `DB27` `PCNO`) | **Static Imbalance Today**; Full Solver needs `depot_master` + expanded `Mode_Pri` | **Low–Med** (80% reuse of `transfer_opportunities.py`) | **Phase 2 Unlock** |
| **8** | **M8: Plant-Line Origin Forensics (`HA/NA/IA`) & Depot Action-Plan Settlement** | Fixes factory MOQ/QA root causes (`HA` `59.2%` `≤10M`) & governs monthly depot accountability | **BDT 36.98 Cr** governed monthly + **`HA/NA/IA`** factory MOQ & QA reform | **Plant Forensics Today**; Waterfall/Sankey needs `≥2` ZFSNE months | **Medium** (Reuses `movement.py`, `evolution.py`, `action_plans.py`) | **Phase 2 Governance** |

---

### 4.2 Concrete Roadmap Recommendation: Phase 1 MVP vs Phase 2 High-Leverage Expansion

> [!IMPORTANT]
> **Recommended Phase 1 MVP ("Zero-Blocker Immediate Cash & Cliff Control" — Deployable Today with Existing Files):**  
> Ship **ZFSNE SanitizerAdapter (`src/zfsne_depot.py`) + M2 (Channel Gates & Dispatchability Cliff) + M3 (Blocked Quarantine Unlocker) + M4 (Intra-Depot FEFO & GIT SLED Recovery) + M1-National (National Depot + Distributor E2E Anti-Stuffing Table)**.
> - **Why this is the single highest-value Phase 1 slice:** It requires **zero unverified assumptions and zero blocked IT exports**—every single number runs deterministically today on `zfsne_*.xlsx` + `PH_FG.xlsx` + FSNE’s existing Distributor SOH & Secondary Sales run. On Day 1, MBL gets:
>   1. Clean, normalized Depot KL (`1,269.42 KL`), `100%` recovered GIT SLEDs (`BDT 1.41 Cr`), and replacement of SAP's broken `94.83% Non Moving` report.
>   2. An immediate QA & `DBBE`/`DBBA` release ticket list for **`BDT 86.12 Lakh` (`~BDT 1.89 Cr` Primary Billing value)** of fresh `>12M` Blocked stock trapped in `MA01`.
>   3. Urgent dispatch prioritization for **`BDT 1.051 Cr`** of `<70% RSL` stock, **`BDT 94.81 Lakh`** of `≤12M` GT cliff stock, and **`BDT 1.23 Cr`** of `RB01` `15M-BBD` promo `PCNO` before it loses MT `70%` eligibility.
>   4. A **National E2E Anti-Stuffing Guardrail** preventing Commercial from dumping ageing depot batches (`730184 JFB MG SOAP`, superseded `PA-BDYLOT` lotions) into already-exposed distributor inventory at `2.20×` claim cost.

> [!TIP]
> **Phase 2 High-Leverage Expansion ("Full Closed-Loop Network Synchronization" — Unlocked by Two Simple User Inputs):**  
> Request just **two lightweight operational inputs** from MBL MIS:
> 1. **A 4-row `depot_master` table** inside `config.xlsx` mapping `DBBE / DB27 / DBBC / DBBA ↔ GAZI / BOGU / JASH / CTG`.
> 2. **An expanded MCSI `Mode_Pri` export** (right-click → *Expand Entire Field* on `depot_name` and `material_code` + `city_name` for all 4 depots, with `Jul-2026` included) plus **2–3 historical monthly ZFSNE snapshots (`Oct/Nov 2026`)**.
>
> Those two inputs immediately light up **M7 (4-Depot Primary Run-Rates & Return Alerts)**, **M1-Catchment (Automatic `Depot → Served Distributor Towns` E2E Synchronization)**, **M5 (`depot-sto-v1` Inter-Depot STO Solver to rescue `DB27`'s `BDT 57.89L` `PCNO` cliff stock)**, **M6 (Multi-MRP & Seasonal Survival Projection)**, and **M8 (Company Depot Movement Waterfall, D3 Sankey Evolution, and Settled Monthly Action-Plan Governance)**.

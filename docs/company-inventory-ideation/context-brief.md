# Ground-Truth Context Brief: Company (MBL Depot FG) Inventory Analysis

**Workspace:** `/home/acer_vps/.herdr/worktrees/fsne-tool/worktree-mbl-fg`  
**Parent Coordinator Terminal:** `$HC_TERMINAL_ID` (`t21j`)  
**Attached Input Files (READ THESE DIRECTLY TO VERIFY EVERYTHING):**
1. `/tmp/moshi-upload-861746179/zfsne_2026_12_06_(all_depot).xlsx`
2. `/tmp/moshi-upload-3950313656/Mode_Pri_Month on Month.xlsx`

---

## 1. Existing FSNE App Architecture (Distributor / Customer Inventory Side)

The current FSNE app (`src/`, `server/`, `ui/`, `docs/`, `history/`) exclusively analyzes **Distributor/Customer SOH** (`soh_db.py`) using:
- **Inputs per monthly run:**
  1. Secondary sales workbook (`sec_*.xlsb/.xlsx`) → `src/run_rate_parent.py` (seasonality-aware upper-tail winsorized monthly KL per `Town × parent_material_code`).
  2. Product hierarchy (`PH_FG.xlsx`) → `src/ph.py` (`material_code`, `material_desc`, `volume`, `parent_material_code`).
  3. Distributor shelf-life CSV (`*shelflife*.csv`) → `src/soh_db.py` (Closing Stock KL, NOS, CS, `DB Landing value` BDT, `Batch code`, `Expiry Date`, `Town`, `Distributor code`).
  4. Historical settled snapshots (`history/YYYY_MM_DD.parquet` / `.xlsx`, e.g. Feb–Sep 2026).
- **Core Calculation Engine (`src/report.py`):**
  - Batch key: `batch_index = lower(Town) + MaterialCode + BatchCode`.
  - RSL bands: `< 3M` (≤90d), `3M - 6M` (91–180d), `6M - 10M` (181–300d), `> 10M` (>300d).
  - Queue simulation (`TOWN × Material Code`, earliest expiry first, 90-day selling queue cap) → `consumable_kl`, `exposure_kl/bdt` (unsold at 300d RSL), `rotation_req_kl/bdt` (unsold at 300d under 2× rate), `lnd_fc_kl/bdt` (unsold at 90d RSL), `doh`.
- **Existing UI Views (`ui/template.html` + `ui/*_data.py`):**
  - `Overview`, `total-batch-wise`, `total-stock-movement` (batch-level delta waterfall bridge), `town-status`, `brand-status` (hierarchical spreadsheet tables with BDT/KL switch, stock categories, RSL filter, DOH overlay), `transfer-candidates` (`transfer-benefit-v2` greedy cross-town reallocation), `sales-push` (bisection uplift feasibility + historical peak plausibility), `risk-calendar` (`src/risk_calendar.py` + `src/inventory_projection.py`), `inventory-evolution` (D3 Sankey), `not-actionables`, and Action Plans (`rescue 3M-6M`, `rebalance 6M-10M`, `loading-watch >10M`) with Excel round-trip + conflict resolution + settlement lifecycle (`server/action_plans.py`, `server/plan_*.py`).
- **Design Language (`ui/template.html`):** Light mode only, widescreen laptop layout, crisp financial-ledger aesthetics (`--canvas:#f5f6f8`, `--surface:#fff`, `--ink:#14161b`, `--accent:#2243d8`, `--ok:#15803d`, `--warn:#b4690e`, `--bad:#c62d3a`), spreadsheet-grade tables, zero fluff, rigorous provenance & explicit disclosure of missingness/assumptions.

---

## 2. Verified Forensic Facts from the Attached Company Inventory Inputs

### Input A: `zfsne_2026_12_06_(all_depot).xlsx` (SAP ZFSNE Depot FG Stock Snapshot, 2026-12-06)
- **Scale:** 758 non-empty rows (sheet `Data`, headers on Row 2, blank Row 3, data Rows 4–761), **246 unique Material Codes**, **64,117,911 total units**, **BDT 369,816,791.70 (BDT 36.98 Cr)**.
- **4 Depots (SAP plant codes):**
  - `DBBE`: 309 rows, **BDT 17.30 Cr (46.8%)**, Blocked = BDT 79.25L (85.5% of all blocked!), Expired M+1 = BDT 2.79L.
  - `DB27`: 157 rows, **BDT 9.49 Cr (25.7%)**, Blocked = BDT 0.91L, Expired M+1 = BDT 0.85L.
  - `DBBC`: 147 rows, **BDT 5.15 Cr (13.9%)**, Blocked = BDT 0.26L, Expired M+1 = BDT 0.14L.
  - `DBBA`: 145 rows, **BDT 5.04 Cr (13.6%)**, Blocked = BDT 12.24L, Expired M+1 = BDT 0.29L.
- **5 SAP Stock Buckets (exact value = `qty × Value`):**
  - `Unrestricted`: 640 rows, **BDT 32.69 Cr (88.40%)**.
  - `GIT Stock` (Goods In Transit): 40 rows, **BDT 3.36 Cr (9.09%)**.
  - `Blocked`: 171 rows, **BDT 92.66 Lakh (0.927 Cr, 2.51%)** — heavily concentrated in `DBBE` (79.25L) and `DBBA` (12.24L); includes fresh batches sitting blocked (e.g. `737575 BELI OVD 230TK` 11.87L Age 3.2M/24M at DBBA; `737778 PCNO NPK OVD 450TK` 11.13L Age 1.17M/15M at DBBE; `PN_SHMP_R` has 17.14L blocked out of 22.54L = 76%!).
  - `In Quality`: 0 rows / 0 BDT.
  - `Returns`: 0 rows / 0 BDT.
- **Storage Locations (`Storage Loc.`):**
  - `MA01` (Main saleable): 707 rows, BDT 34.30 Cr.
  - `(blank)` (In-transit GIT rows): 17 rows, BDT 1.42 Cr (16 of these have `SLED/BBD = '00.00.0000'` and `Actual BBD = 0`, BDT 1.41 Cr!).
  - `RB01` (8 rows, **BDT 1.23 Cr** — all fresh `PCNO OVD` / `PCNO NPK OVD` batches `BA1026`/`BA1126` Unrestricted + GIT).
  - `BL03` (23 rows, BDT 3.33L — all Blocked, expired/near-expiry).
  - `WF01` (3 rows, BDT 0.22L — DBBA Blocked expired soap batches).
- **CRITICAL DATA-QUALITY BUGS IN SAP'S OWN ZFSNE REPORT:**
  1. **Broken SAP Ageing/Status Classification:** 599 of 758 rows (BDT 35.07 Cr = **94.83% of inventory!**) are mislabeled `Non Moving` in `Status M+1` (even 5-day-old batches with `Age = 0.17M`!) because `Category` and `Fresh`/`Slow`/`Non` threshold columns are blank (`Exp = '00'`) for those 599 rows!
  2. **Corrupted Mixed Volume Units (`Unit` & `Volume`):** ~180 rows store `Unit` in **KL** (e.g., 200ml = `0.00020`), while ~177 rows store `Unit` in **Litres (1000× inflated!)** (e.g., 5ml = `0.00500`, 150ml = `0.15000`), corrupting raw `SUM(Volume)` to `374,809`!
  3. **Year Rollover Bug:** `Today='Dec/26'`, `M1='Jan/26'`, `M2='Feb/26'` (instead of Jan/27, Feb/27).
  4. **Missing SLED on 16 GIT rows:** `SLED/BBD = '00.00.0000'`, `Actual BBD = 0` (BDT 1.41 Cr), though batch codes (`GA1126`, `GA1226`) and `BBD` (15/24/36M) exist.
- **True Computed RSL (from `SLED/BBD` vs `2026-12-06`):**
  - `Expired (≤0d)`: 35 rows, **4.07L** (all Blocked).
  - `0–3M (1–90d)`: 22 rows, **1.50L** (all Blocked).
  - `3–6M (91–180d)`: 28 rows, **15.99L** (15.66L Unrestricted — e.g., JFB soaps `730184` 5.78L, `728723` 4.05L; Saffola Active `732578` 3.05L with 9M BBD).
  - `6–10M (181–300d)`: 18 rows, **17.05L** (17.01L Unrestricted — e.g., `732049 PCNO EJ 475ML` 7.10L at DB27, `731304 SAF HONEY 250G` 4.11L at DBBE, `730380 FIERA CREAM` across 4 depots).
  - `10–12M (301–365d)`: 23 rows, **62.74L** (62.14L Unrestricted — imminent entry into distributor `<10M` warning zone once dispatched!).
  - `>12M (>365d)`: 616 rows, **34.56 Cr** (includes **86.12L Blocked** & **1.96 Cr GIT**).
  - `Unknown SLED (00.00.0000)`: 16 rows, **1.41 Cr** (all GIT).
- **True % Remaining Shelf Life (`RSL / BBD`):**
  - `<70% RSL` (critical for Modern Trade / GT dispatch acceptance & shelf-life gates!): **BDT 1.13 Cr** across 175 rows (`PA-BDYLOT` winter lotion alone is **44.17L = 44.6%** of its depot stock!; `JFB_MGSOP` 100%; `FIERA_CRM` 97.7%; `BELPHL_MV` 71.0%; `JFB_SOAP` 59.5%).
- **FEFO & Cross-Depot Anomalies:**
  - **41 Depot×SKU pairs** have ≥90-day batch age spreads sitting simultaneously in the same depot (e.g., `DB27 736294` 36.4L spread 123d: minRSL 292d vs maxRSL 415d).
  - **28 SKUs** have ≥60-day cross-depot RSL spreads across Unrestricted stock (e.g., `737579 BELI OVD 300ML` 66.6L with 153d spread across 4 depots; `736294` 48.8L with 123d spread).
  - **Batch prefixes:** `GA` (481), `BA` (131), `GZ` (83), `HA` (28), `IA` (27), `NA` (8) — encoding manufacturing plant/line + MMYY!
  - **SKU / MRP / Promo Proliferation:** Multiple MRP versions of the same pack sit simultaneously in depots (e.g. JFB Lotion 200ml at 320TK, 340TK, 390TK; Saffola Honey 250g at 230TK expired vs 250TK active).
  - **Overlap with Existing Distributor History (`history/2026_09_21.xlsx`):** 138 of 246 ZFSNE Material Codes appear directly in the distributor history's `Material Code` column!

### Input B: `Mode_Pri_Month on Month.xlsx` (MCSI OLAP PivotTable of Primary Sales Volume in KL)
- **Structure:** OLAP cube export (`[Measures].[pri_vol_kl_mth (mcsi)]`), 2 sheets:
  - `Primary`: Feb-2025 to Jan-2026 (12 months). Depots `BOGU` (5,885 KL), `CTG` (3,484 KL), `GAZI` (17,746 KL) are **collapsed** to depot-level monthly totals; `JASH` (4,681 KL) is **expanded** to 760 `material_code` rows.
  - `Primary (2)`: Jan-2026 to Dec-2026 (**Jul-2026 is missing**, Dec-2026 is partial MTD = 261.4 KL across all depots vs ~3,000 KL/mo normal!). `BOGU` (5,676 KL), `CTG` (3,028 KL), `GAZI` (16,264 KL) are collapsed; `JASH` (4,591 KL) is expanded to **639 `material_code` × 40 `city_name` rows** (14,315 rows, including negative primary returns totaling -9.01 KL in JASH!).
  - **203 of 246 ZFSNE Material Codes** appear in `Primary (2)` JASH SKU list.
- **Important Caveat (Do NOT Hallucinate):**
  - Neither file contains an explicit lookup table mapping SAP plant codes (`DBBE`, `DB27`, `DBBC`, `DBBA`) to MCSI depot names (`GAZI`, `BOGU`, `JASH`, `CTG`), nor does `Mode_Pri` have expanded SKU-level rows for BOGU/CTG/GAZI in this sample export (only JASH is expanded). Any proposed design MUST explicitly handle depot-code mapping (`depot_master` / upload validation) and require expanded `depot × material_code` primary sales export (or degrade gracefully when a depot is collapsed / missing).

---

## 3. Your Mandate as an Oracle Agent

1. **Independently inspect** the codebase (`src/`, `ui/`, `server/`, `docs/`) and **both Excel files** to verify every fact and uncover insights we haven't listed above. Never fabricate numbers, SKU names, depot mappings, or existing code features.
2. **Propose AT LEAST 5 (ideally 6–8) distinct, deeply concrete, insightful, valuable, and action-oriented ideas/modules** for **Company (MBL Depot FG) Inventory Analysis (Ageing / Obsolescence / Health)** that would integrate into or extend this FSNE app to deliver **MAXIMUM VALUE to the company (Marico Bangladesh Limited)**.
3. Think like a world-class FMCG Supply Chain Director + Principal Analytics Engineer:
   - What is fundamentally different between **Company Depot FG inventory** and **Distributor inventory**? (e.g., Depot→Distributor shelf-life gate / "dispatchability cliff" — a batch at 10M RSL in a depot is ALREADY toxic because once billed to a distributor it lands in the distributor's `<10M` exposure band immediately! Plus Blocked stock quarantine value, GIT visibility, FEFO discipline, Plant/Batch origin root-cause, MRP/Promo SKU cannibalization, Depot-to-Depot stock transfer vs primary billing push, Company+Distributor Combined "End-to-End Pipeline Health"!).
   - Ground EVERY idea in **exact numbers/examples from the attached files** AND **exact integration points in the existing FSNE codebase** (`src/`, `ui/`, `server/`).
   - For each idea, provide:
     1. **Title & Core Problem Solved** (the real pain/blind spot for MBL today)
     2. **Concrete Evidence from Attached Files** (verified numbers, SKUs, depots, anomalies — zero hallucination)
     3. **Exact Calculation / Logic / Data Contract** (inputs required, edge cases, data-quality guardrails like Unit KL/L normalization, missing SLED, broken SAP status, depot mapping, partial-month / missing-month handling)
     4. **Actionability & Business Impact** (who acts — Supply Planning, Depot Ops, QA, Commercial/Trade Marketing, Finance — what exact decision/action it triggers, and quantified BDT/working-capital/write-off value at stake)
     5. **App Integration & UX Surface** (how it fits into FSNE's existing navigation, workflows, spreadsheet tables, Sankey/waterfall/action-plan lifecycle, and light-mode widescreen UI)
     6. **Effort / Data Readiness / Risks & Assumptions** (what works *today* with ZFSNE + Mode_Pri + PH_FG + Distributor History vs what needs 1 small master table like Depot-Code mapping or expanded Primary export)
4. Also rank your proposals by **Value-to-Effort / Strategic Priority** and recommend the **single highest-value Phase 1 MVP** vs **Phase 2 High-Leverage Expansions**.
5. **Save your complete proposal** to your assigned markdown file path (do NOT modify any existing app source files!).
6. **Do NOT spawn subagents.** When finished, notify the coordinator with `hc send $HC_TERMINAL_ID "<summary + file path>"`.

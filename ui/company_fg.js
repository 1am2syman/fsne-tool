/* MBL Company Depot FG views (MBL Overview, mbl-ageing-doh, mbl-seasonal-doh).
 * Reuses FSNE's native table(), FSNEFilters.Group, FSNEQuick.attach(), and .ov-* layout primitives.
 * Scope invariant: Active stock is strictly Unrestricted + GIT; Blocked stock is excluded everywhere. */
(() => {
  const ui = window.__FSNE_UI__;
  if (!ui) return;
  const {$, $$, esc, f, toast} = ui;

  const FSNE_COLOR = {
    'Fresh': '#15803d',
    'Slow Moving': '#d97706',
    'Non Moving': '#ea580c',
    'Expired': '#9f1239',
  };
  const DOH_COLOR = {
    '0-30d': '#15803d',
    '30-60d': '#0d9488',
    '60-90d': '#d97706',
    '90-180d': '#ea580c',
    '>180d': '#c62d3a',
    'Zero Rate / ∞': '#7c2d12',
    'No Primary / Unmapped': '#94a3b8',
  };
  const OVER_60D_BANDS = new Set(['60-90d', '90-180d', '>180d', 'Zero Rate / ∞']);
  const AGE_COLOR = {
    '0-1M': '#38bdf8',
    '1-3M': '#15803d',
    '3-6M': '#d97706',
    '6-12M': '#ea580c',
    '12-18M': '#c62d3a',
    '>18M': '#9f1239',
    'Undated': '#64748b',
  };

  let heroMode = 'age'; // 'age' | 'cliff'
  let agePreset = 'all'; // 'all' | 'slow_non' | 'doh60' | 'cliff' | 'undated'
  let agePg = 0;
  let ageSort = {k: 'bdt', d: -1};
  const AGE_PS = 40;
  let drilledFromOverview = false;

  let seasKey = '';
  let seasSort = {k: 'bdt', d: -1};
  let seasPg = 0;
  const SEAS_PS = 30;

  let ageFilters = null;
  let seasFilters = null;
  let quickRegistered = false;

  const cfg = () => ui.COMPANYFG || {};
  const hasData = () => Boolean(cfg().available && Array.isArray(cfg().rows));
  const isNationalParent = () => cfg().scope?.primary_mode === 'national_parent';
  const isKl = () => ui.reportUnit?.() === 'kl';
  const seasonIcon = tag => (tag === 'Winter' ? '❄' : tag === 'Summer' ? '☀' : tag === 'Monsoon' ? '☂' : '●');
  const ymShort = ym => {
    if (!ym || ym.length < 7) return ym || '';
    const mos = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const mo = Number(ym.slice(5, 7));
    return (mos[mo - 1] || ym.slice(5, 7)) + '-' + ym.slice(2, 4);
  };
  const primaryRangeText = sc => (
    sc?.primary_start_month && sc?.primary_end_month
      ? `${ymShort(sc.primary_start_month)}–${ymShort(sc.primary_end_month)}`
      : ''
  );
  const bdtDiv = () => (ui.bdtScale?.() === 'lac' ? 1e5 : 1e7);
  const bdtUnit = () => (ui.bdtScale?.() === 'lac' ? 'Lac' : 'Cr');
  const fmtBdtVal = v => {
    if (v == null || !Number.isFinite(Number(v))) return '–';
    const scaled = Number(v) / bdtDiv();
    return scaled.toLocaleString('en-US', {
      minimumFractionDigits: Math.abs(scaled) >= 100 ? 1 : 2,
      maximumFractionDigits: Math.abs(scaled) >= 100 ? 1 : 2,
    });
  };
  const fmtKlNum = v => Number(v || 0).toLocaleString('en-US', {minimumFractionDigits: 1, maximumFractionDigits: 1});
  const fmtLac = v => (Number(v || 0) / 1e5).toLocaleString('en-US', {minimumFractionDigits: 1, maximumFractionDigits: 1}) + 'L';
  const fmtKl = v => fmtKlNum(v) + ' KL';
  const fmtKl3 = v => Number(v || 0).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const fmtMainNum = (bdt, kl) => (isKl() ? fmtKlNum(kl) : fmtBdtVal(bdt));
  const mainUnit = () => (isKl() ? 'KL' : `${bdtUnit()} BDT`);
  const mainShortUnit = () => (isKl() ? 'KL' : bdtUnit());
  const fmtSubPair = (bdt, kl) => (isKl() ? `${fmtBdtVal(bdt)} ${bdtUnit()} BDT` : fmtKl(kl));
  const fmtCompact = (bdt, kl) => (isKl() ? `${fmtKlNum(kl)} KL` : fmtLac(bdt));
  const fmtCompactTbl = (bdt, kl) => (isKl() ? fmtKlNum(kl) : fmtLac(bdt));
  const fmtDoh = (v, capped = false) => {
    if (v == null) return '∞';
    if (capped) return '≥730d';
    return Number(v).toLocaleString('en-US', {maximumFractionDigits: 0}) + 'd';
  };
  const fmtRowDohCell = r => {
    if (r.bucket === 'GIT' || r.doh_band === 'GIT') return '<span class="dim" title="In-transit GIT stock (not included in Unrestricted cover)">–</span>';
    if (r.doh_band === 'No Primary / Unmapped') return `<span class="dim" title="${esc(r.doh_method || 'No Primary / Unmapped')}">–</span>`;
    if (r.doh == null) return `<span class="badc" title="${esc(r.doh_method || 'Zero Rate')}">∞</span>`;
    const txt = r.doh_capped ? '≥730' : f(r.doh, 0);
    const tip = `${r.doh_method || ''}${r.season_tag ? ' (' + r.season_tag + ')' : ''}${r.doh_capped ? ' · capped at 730d' : ''}`;
    return `<span class="${r.doh > 60 ? 'badc' : ''}" title="${esc(tip)}">${txt}${r.seasonal ? seasonIcon(r.season_tag) : ''}</span>`;
  };
  const fmtBrandDoh = b => {
    if (b.doh_method === 'No Primary' || b.doh_method === 'Unmapped' || b.doh_method === 'No Stock') {
      return {txt: '–', cls: 'var(--ink3)'};
    }
    if (b.doh == null) return {txt: '∞', cls: 'var(--bad)'};
    return {txt: fmtDoh(b.doh, b.doh_capped), cls: b.doh > 60 ? 'var(--bad)' : 'var(--ok)'};
  };

  /* ---------- Visual-only ? Help Guides (SVG + worked examples, no prose walls) ---------- */
  const qBtn = (key, label) =>
    `<button type="button" class="mbl-qbtn" data-mbl-help="${esc(key)}" aria-label="How to read ${esc(label)}" title="Visual reading guide">?</button>`;

  function helpContent(key) {
    const data = cfg();
    const sc = data.scope || {};
    const sap = data.sap_audit || {};
    const cliff = data.cliff || {};
    const sampleSeas = (data.seasonal || [])[0] || null;

    const guides = {
      hero: {
        title: 'Active Depot Stock — Visual Scope Key',
        html: `
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Active Formula (Blocked 100% Excluded)</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node is-ok">${fmtMainNum(sc.unrest_bdt, sc.unrest_kl)} ${mainShortUnit()}<small>Unrestricted · ${fmtSubPair(sc.unrest_bdt, sc.unrest_kl)}</small></div>
              <span class="mbl-vg-op">+</span>
              <div class="mbl-vg-node is-info">${fmtMainNum(sc.git_bdt, sc.git_kl)} ${mainShortUnit()}<small>GIT · ${fmtSubPair(sc.git_bdt, sc.git_kl)}</small></div>
              <span class="mbl-vg-op">=</span>
              <div class="mbl-vg-node is-dark">${fmtMainNum(sc.total_bdt, sc.total_kl)} ${mainShortUnit()}<small>${fmtSubPair(sc.total_bdt, sc.total_kl)} Active</small></div>
              <span class="mbl-vg-op">|</span>
              <div class="mbl-vg-node is-out">Blocked<small>${f(sc.blocked_excluded_rows || 0)} rows excluded</small></div>
            </div>
          </div>
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Valuation Boundary (Never Mix BDT Scales)</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">1.00× SAP Value<small>MBL Depot Cost (this view)</small></div>
              <span class="mbl-vg-op">≠</span>
              <div class="mbl-vg-node is-warn">~2.20× DB Landing<small>Distributor FSNE views</small></div>
              <span class="mbl-vg-op">→</span>
              <div class="mbl-vg-node">Compare in KL<small>Same physical unit</small></div>
            </div>
          </div>`,
      },
      heroChart: {
        title: 'Elapsed Age vs 90-Day Cliff — Visual Key',
        html: `
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Mode 1 · Elapsed Age = Snapshot (${esc(data.as_of || '')}) − MFG Date</div>
            <svg viewBox="0 0 560 66" class="mbl-vg-svg">
              <rect x="6" y="14" width="84" height="20" rx="4" fill="#38bdf8"/><text x="48" y="28" text-anchor="middle" fill="#fff" font-family="var(--mono)" font-size="10" font-weight="600">0–1M</text>
              <rect x="96" y="14" width="176" height="20" rx="4" fill="#15803d"/><text x="184" y="28" text-anchor="middle" fill="#fff" font-family="var(--mono)" font-size="10" font-weight="600">1–3M Core Fresh</text>
              <rect x="278" y="14" width="86" height="20" rx="4" fill="#d97706"/><text x="321" y="28" text-anchor="middle" fill="#fff" font-family="var(--mono)" font-size="10" font-weight="600">3–6M</text>
              <rect x="370" y="14" width="184" height="20" rx="4" fill="#c62d3a"/><text x="462" y="28" text-anchor="middle" fill="#fff" font-family="var(--mono)" font-size="10" font-weight="600">6M+ Watch</text>
              <text x="6" y="54" fill="var(--ink2)" font-family="var(--mono)" font-size="10">Click any bar → drills into mbl-ageing-doh sheet with Quick Filter chip</text>
            </svg>
          </div>
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Mode 2 · 90d GT Gate Cliff (SLED − 300d)</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">SLED Date<small>Batch expiry</small></div>
              <span class="mbl-vg-op">−</span>
              <div class="mbl-vg-node">300 Days<small>FSNE &lt;10M gate</small></div>
              <span class="mbl-vg-op">=</span>
              <div class="mbl-vg-node is-bad">${esc(cliff.peak_date || 'Peak Day')}<small>${fmtMainNum(cliff.peak_bdt, cliff.peak_kl)} ${mainShortUnit()} · ${fmtSubPair(cliff.peak_bdt, cliff.peak_kl)}</small></div>
            </div>
          </div>`,
      },
      fsne: {
        title: 'Elapsed F-S-N-E Cards — Visual Reading Key',
        html: `
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Elapsed % = (Snapshot − MFG) ÷ Shelf Life (BBD)</div>
            <div class="mbl-vg-swatches">
              <div class="mbl-vg-sw"><i style="background:#15803d"></i><b>Fresh</b><span>0–30% life</span></div>
              <div class="mbl-vg-sw"><i style="background:#d97706"></i><b>Slow Moving</b><span>30–50% life</span></div>
              <div class="mbl-vg-sw"><i style="background:#ea580c"></i><b>Non Moving</b><span>50–100% life</span></div>
              <div class="mbl-vg-sw"><i style="background:#9f1239"></i><b>Expired</b><span>≥100% / past SLED</span></div>
            </div>
          </div>
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Worked Example · 18M Shelf-Life SKU at 8.2M Elapsed</div>
            <svg viewBox="0 0 560 72" class="mbl-vg-svg">
              <text x="90" y="13" text-anchor="middle" fill="#15803d" font-family="var(--mono)" font-size="9.5" font-weight="600">Fresh 0–5M</text>
              <text x="228" y="13" text-anchor="middle" fill="#b4690e" font-family="var(--mono)" font-size="9.5" font-weight="600">Slow 5–10M</text>
              <text x="418" y="13" text-anchor="middle" fill="#c62d3a" font-family="var(--mono)" font-size="9.5" font-weight="600">Non Moving 10–18M</text>
              <rect x="8" y="20" width="164" height="16" rx="3" fill="#e6f4ea" stroke="#15803d"/>
              <rect x="174" y="20" width="108" height="16" rx="3" fill="#fef3c7" stroke="#d97706"/>
              <rect x="284" y="20" width="268" height="16" rx="3" fill="#fbe9eb" stroke="#c62d3a"/>
              <circle cx="244" cy="28" r="6" fill="#0f1c38" stroke="#fff" stroke-width="2"/>
              <text x="244" y="58" text-anchor="middle" fill="#0f1c38" font-family="var(--mono)" font-size="10.5" font-weight="600">▲ 8.2M ÷ 18M = 45.6% → Slow Moving</text>
            </svg>
          </div>`,
      },
      brandDoh: {
        title: 'Brand DOH & Ageing — Visual Reading Key',
        html: `
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Pooled Brand Cover (Includes Known Zero-Rate Stock)</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">Rated Unrest KL<small>Incl. 0-rate parents</small></div>
              <span class="mbl-vg-op">÷</span>
              <div class="mbl-vg-node">Summed Demand<small>Seasonal + flat 3M/30d</small></div>
              <span class="mbl-vg-op">=</span>
              <div class="mbl-vg-node is-warn">Pooled Brand DOH<small>Capped at ≥730d</small></div>
            </div>
          </div>
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Badge Legend</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">❄ Winter / ☀ Summer<small>Fwd seasonal parent</small></div>
              <div class="mbl-vg-node is-info">Blue Track<small>DOH ≤ 60d</small></div>
              <div class="mbl-vg-node is-bad">Pink Track<small>DOH &gt; 60d or ∞</small></div>
            </div>
          </div>`,
      },
      dohBands: {
        title: 'DOH Cover Bands — Formula Visual',
        html: `
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Non-Seasonal ${isNationalParent() ? 'Parent SKU' : 'SKU'} Formula (Unrestricted Only · GIT Excluded)</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">Unrestricted KL<small>${isNationalParent() ? 'Pooled by Parent SKU' : 'Active depot stock'}</small></div>
              <span class="mbl-vg-op">÷</span>
              <div class="mbl-vg-node">3M Primary Avg<small>${isNationalParent() ? `Direct Parent · ${sc.primary_complete_months || 0}M closed` : sc.primary_mode === 'national_sku' ? `Direct SKU · ${sc.primary_complete_months || 0}M` : `JASH ÷ ${esc(sc.jash_share_pct ?? '15.1')}%`}</small></div>
              <span class="mbl-vg-op">× 30 =</span>
              <div class="mbl-vg-node is-warn">DOH Days<small>Capped at ≥730d</small></div>
            </div>
          </div>
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Seasonal Forward Coverage &amp; Unresolved Boundary</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">Last 12M KL (L)<small>Require L ≥ P / 2</small></div>
              <span class="mbl-vg-op">×</span>
              <div class="mbl-vg-node">2-Year Avg Month %<small>3-mo peak ≥ 40% in both</small></div>
              <span class="mbl-vg-op">→</span>
              <div class="mbl-vg-node is-ok">Walk Forward<small>Unmapped stays out of &gt;60d</small></div>
            </div>
          </div>`,
      },
      sapAudit: {
        title: 'SAP M+1 Bug vs True Elapsed F-S-N-E',
        html: `
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Why SAP Status M+1 Is Quarantined</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node is-bad">${sap.sap_non_pct ?? 0}% Non Moving<small>SAP M+1 (${fmtBdtVal(sap.sap_non_bdt)} ${bdtUnit()})</small></div>
              <span class="mbl-vg-op">vs</span>
              <div class="mbl-vg-node is-ok">${sap.true_non_pct ?? 0}% Non Moving<small>True Elapsed (${fmtBdtVal(sap.true_non_bdt)} ${bdtUnit()})</small></div>
            </div>
          </div>
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Root Cause Example (Blank SAP Thresholds)</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">5-Day-Old Batch<small>0.7% shelf life</small></div>
              <span class="mbl-vg-op">→</span>
              <div class="mbl-vg-node is-bad">SAP Exp = '00'<small>Flags Non Moving ❌</small></div>
              <span class="mbl-vg-op">→</span>
              <div class="mbl-vg-node is-ok">FSNE Recompute<small>Fresh ✅</small></div>
            </div>
          </div>`,
      },
      seasonal: {
        title: 'Seasonal Forward Coverage — Simple 2-Year Rule',
        html: `
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Qualification Rule (Zero Statistical Jargon)</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">Last 2 Closed Years<small>L &gt; 0.1, P &gt; 0.1, L ≥ P/2</small></div>
              <span class="mbl-vg-op">+</span>
              <div class="mbl-vg-node">Same 3 Adjacent Months<small>≥ 40% in BOTH years</small></div>
              <span class="mbl-vg-op">=</span>
              <div class="mbl-vg-node is-ok">Fwd Seasonal<small>L × 2Y Avg Month %</small></div>
            </div>
          </div>
          ${sampleSeas ? `
            <div class="mbl-vg-box">
              <div class="mbl-vg-k">Live Example · ${esc(sampleSeas.parent_code ? `${sampleSeas.brand} · ${sampleSeas.parent_code}` : sampleSeas.brand)} (${fmtKl(sampleSeas.unrest_kl)} Unrestricted)</div>
              <div class="mbl-vg-flow">
                <div class="mbl-vg-node">Trailing 3M<small>${fmtDoh(sampleSeas.trailing3_doh, sampleSeas.trailing3_capped)}</small></div>
                <span class="mbl-vg-op">vs</span>
                <div class="mbl-vg-node is-warn">Flat 12M Avg<small>${fmtDoh(sampleSeas.annual12_doh, sampleSeas.annual12_capped)}</small></div>
                <span class="mbl-vg-op">vs</span>
                <div class="mbl-vg-node is-info">Forward (${esc(sampleSeas.peak_window || sampleSeas.season_tag)})<small>${fmtDoh(sampleSeas.forward_doh, sampleSeas.forward_capped)}</small></div>
              </div>
            </div>` : ''}`,
      },
      sheet: {
        title: 'MBL Spreadsheet + Quick Filter — Visual Key',
        html: `
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Quick Filter Bar (Press / Anywhere)</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">dbbe + slow<small>Depot AND F-S-N-E</small></div>
              <div class="mbl-vg-node">honey, lotion<small>Brand OR Brand</small></div>
              <div class="mbl-vg-node">!git<small>Exclude GIT bucket</small></div>
              <div class="mbl-vg-node">doh:&gt;180d<small>Force field filter</small></div>
            </div>
          </div>
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Cell Selection Shortcuts</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">Ctrl+Click<small>Select cell</small></div>
              <span class="mbl-vg-op">→</span>
              <div class="mbl-vg-node is-ok">F = Keep</div>
              <div class="mbl-vg-node is-bad">X = Exclude</div>
              <div class="mbl-vg-node is-info">Ctrl+Z = Undo</div>
            </div>
          </div>`,
      },
    };
    return guides[key] || guides.fsne;
  }

  function openHelp(key) {
    const dlg = $('#mblHelpDialog');
    if (!dlg) return;
    const g = helpContent(key);
    $('#mblHelpTitle').textContent = g.title;
    $('#mblHelpBody').html = g.html;
    if (!dlg.open) dlg.showModal();
  }

  function initHelpDialog() {
    const dlg = $('#mblHelpDialog');
    if (!dlg || dlg._bound) return;
    dlg._bound = true;
    $('#mblHelpClose').onclick = () => dlg.close();
    dlg.addEventListener('click', e => {
      if (e.target === dlg) dlg.close();
    });
    document.addEventListener('click', e => {
      const btn = e.target.closest?.('[data-mbl-help]');
      if (!btn) return;
      e.preventDefault();
      e.stopPropagation();
      openHelp(btn.dataset.mblHelp);
    });
  }

  /* ---------- Empty State Helpers (distinguish no-stock vs no-primary vs <24M vs no-qualifiers) ---------- */
  function renderEmptyBox(container, heading, message, showUploadBtn = true) {
    container.html = `
      <div class="ov-prep mbl-empty">
        <h2>${esc(heading)}</h2>
        <p>${message}</p>
        ${showUploadBtn ? `<div class="ov-prep-actions"><button type="button" class="btn primary" data-mbl-go-upload>Open Monthly upload</button></div>` : ''}
      </div>`;
    const btn = container.querySelector('[data-mbl-go-upload]');
    if (btn) btn.onclick = () => $('[data-view="onboarding"]')?.click();
  }

  function renderEmpty(container, title) {
    renderEmptyBox(
      container,
      `${title} · No MBL ZFSNE uploaded`,
      'Upload SAP ZFSNE (all-depot FG) — and optionally Mode_Pri primary sales — in <b>Monthly upload</b> under <i>Company depot FG (Optional)</i> to analyze company stock alongside Distributor FSNE.',
      true,
    );
  }

  function renderSeasonalEmpty(container) {
    if (!hasData()) {
      renderEmpty(container, 'mbl-seasonal-doh');
      return;
    }
    const sc = cfg().scope || {};
    if (!sc.primary_available) {
      if (sc.primary_warning) {
        renderEmptyBox(
          container,
          'mbl-seasonal-doh · Legacy primary sales workbook skipped',
          `Active MBL depot stock is loaded, but this run’s attached <b>Mode_Pri</b> workbook could not be used for DOH (${esc(sc.primary_warning)}). Start a new run with the long-horizon national parent primary export (24+ closed months) to evaluate seasonal forward coverage.`,
          true,
        );
        return;
      }
      renderEmptyBox(
        container,
        'mbl-seasonal-doh · No primary sales uploaded',
        'Active MBL depot stock is loaded, but no <b>Mode_Pri</b> primary sales workbook was attached. Upload long-horizon national parent primary sales (24+ closed months) under <i>Company depot FG (Optional)</i> to evaluate seasonal forward coverage.',
        true,
      );
      return;
    }
    if ((sc.primary_complete_months || 0) < 24) {
      renderEmptyBox(
        container,
        'mbl-seasonal-doh · Need at least 24 closed months',
        `Loaded primary sales has <b>${f(sc.primary_complete_months || 0)} closed months</b> (${esc(primaryRangeText(sc) || '–')}). Seasonal detection requires <b>2 consecutive complete 12-month years (24 months)</b> so one-off spikes and new launches are never misclassified as seasonal.`,
        true,
      );
      return;
    }
    renderEmptyBox(
      container,
      'mbl-seasonal-doh · No seasonal parents in active stock',
      `Evaluated <b>${f(sc.primary_complete_months || 0)} closed months</b> (${esc(primaryRangeText(sc))}). None of the parents currently holding Unrestricted stock met the recurring 2-year season rule (same 3 neighboring calendar months ≥ 40% in both years with L ≥ P/2). All stocked parents use Trailing 3M.`,
      false,
    );
  }

  /* ---------- Drilldown from MBL Overview into exact native FSNE sheet with Quick Filter ---------- */
  function drillToAgeing({preset = 'all', filters = {}} = {}) {
    drilledFromOverview = true;
    agePreset = preset;
    agePg = 0;
    ensureAgeingSetup();
    const state = {};
    for (const [k, vals] of Object.entries(filters)) {
      if (vals && vals.length) state[k] = new Set(vals);
    }
    $('.item[data-r="mbl-ageing"]')?.click();
    ageFilters.apply(state);
  }

  /* ---------- VIEW 1: MBL EXECUTIVE OVERVIEW (100% native .ov-* architecture) ---------- */
  function renderHeroSvg(data) {
    const W = 540, H = 166, L = 8, R = 10, T = 20, B = 28;
    const pw = W - L - R, ph = H - T - B;
    const klMode = isKl();
    if (heroMode === 'age') {
      const bands = (data.age_bands || []).filter(b => b.bdt > 0 || b.kl > 0 || b.band !== 'Undated');
      const metric = b => (klMode ? b.kl : b.bdt);
      const mx = Math.max(1e-6, ...bands.map(metric));
      const slot = pw / Math.max(1, bands.length);
      const bw = Math.min(54, slot * 0.62);
      return `<svg viewBox="0 0 ${W} ${H}" aria-label="Active stock by elapsed age since MFG">
        ${bands.map((b, i) => {
          const x = L + i * slot + (slot - bw) / 2;
          const bh = Math.max(3, (metric(b) / mx) * ph);
          const y = T + ph - bh;
          const fill = AGE_COLOR[b.band] || '#93c5fd';
          const topLbl = klMode ? `${fmtKlNum(b.kl)} KL` : fmtLac(b.bdt);
          const botLbl = klMode ? fmtLac(b.bdt) : `${fmtKlNum(b.kl)} KL`;
          return `<g class="mbl-bar-hit" data-mbl-drill-age="${esc(b.band)}" tabindex="0" role="button" aria-label="${esc(b.band)}: ${fmtMainNum(b.bdt, b.kl)} ${mainUnit()}">
            <rect x="${x.toFixed(1)}" y="${T}" width="${bw.toFixed(1)}" height="${ph}" fill="transparent"/>
            <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="4" fill="${fill}"/>
            <text x="${(x + bw / 2).toFixed(1)}" y="${Math.max(11, y - 4).toFixed(1)}" text-anchor="middle" fill="#fff" font-family="var(--mono)" font-size="10" font-weight="600">${topLbl}</text>
            <text x="${(x + bw / 2).toFixed(1)}" y="${H - 12}" text-anchor="middle" fill="rgba(255,255,255,.85)" font-family="var(--mono)" font-size="10">${esc(b.band)}</text>
            <text x="${(x + bw / 2).toFixed(1)}" y="${H - 1}" text-anchor="middle" fill="#93c5fd" font-family="var(--mono)" font-size="9">${botLbl}</text>
          </g>`;
        }).join('')}
      </svg>`;
    }
    const days = data.cliff?.days || [];
    if (!days.length) {
      return `<svg viewBox="0 0 ${W} ${H}"><text x="${W / 2}" y="${H / 2}" text-anchor="middle" fill="rgba(255,255,255,.7)" font-size="12">No stock crosses 300d gate in next 90 days</text></svg>`;
    }
    const metric = d => (klMode ? d.kl : d.bdt);
    const mx = Math.max(1e-6, ...days.map(metric));
    const peakDay = data.cliff.peak_day;
    return `<svg viewBox="0 0 ${W} ${H}" aria-label="90-day 300d GT-gate cliff">
      <line x1="${L}" y1="${T + ph}" x2="${W - R}" y2="${T + ph}" stroke="rgba(255,255,255,.2)"/>
      ${[0, 30, 60, 90].map(d => {
        const x = L + (d / 90) * pw;
        return `<text x="${x.toFixed(1)}" y="${H - 6}" text-anchor="middle" fill="rgba(255,255,255,.6)" font-family="var(--mono)" font-size="9.5">D+${d}</text>`;
      }).join('')}
      ${days.map(d => {
        const x = L + (d.day / 90) * (pw - 10);
        const bh = Math.max(4, (metric(d) / mx) * ph);
        const y = T + ph - bh;
        const isPeak = d.day === peakDay;
        return `<g class="mbl-bar-hit" data-mbl-drill-cliff="1" tabindex="0" role="button" aria-label="${esc(d.date)}: ${fmtMainNum(d.bdt, d.kl)} ${mainShortUnit()}">
          <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${isPeak ? 12 : 7}" height="${bh.toFixed(1)}" rx="2.5" fill="${isPeak ? '#fb7185' : '#fbbf24'}"/>
          ${isPeak ? `<text x="${Math.min(W - 68, Math.max(72, x)).toFixed(1)}" y="${Math.max(12, y - 5).toFixed(1)}" text-anchor="middle" fill="#fecdd3" font-family="var(--mono)" font-size="10" font-weight="700">${esc(d.date)} · ${fmtMainNum(d.bdt, d.kl)} ${mainShortUnit()}</text>` : ''}
        </g>`;
      }).join('')}
    </svg>`;
  }

  function renderOverview() {
    const root = $('#r-mbl-overview');
    if (!root) return;
    if (!hasData()) {
      renderEmpty(root, 'MBL Overview');
      return;
    }
    const data = cfg();
    const sc = data.scope;
    const sap = data.sap_audit;
    const cliff = data.cliff;
    const depots = data.depots || [];
    const fsne = data.fsne || [];
    const klMode = isKl();
    const brands = (data.brands || []).slice(0, 7);
    const bMetric = b => (klMode ? b.kl : b.bdt);
    const bSnMetric = b => (klMode ? (b.slow_non_kl ?? 0) : b.slow_non_bdt);
    const maxBrand = Math.max(1e-6, ...brands.map(bMetric));
    const dohBands = (data.doh_bands || []).filter(b => b.bdt > 0 || b.kl > 0 || b.band !== 'No Primary / Unmapped');
    const dMetric = d => (klMode ? d.kl : d.bdt);
    const maxDoh = Math.max(1e-6, ...dohBands.map(dMetric));
    const over60Denom = klMode ? sc.unrest_kl : sc.unrest_bdt;
    const over60Num = klMode ? sc.over_60d_kl : sc.over_60d_bdt;
    const over60Pct = over60Denom > 0 ? ((over60Num / over60Denom) * 100).toFixed(1) : '0.0';
    const topSeasonal = (data.seasonal || [])[0];
    const dohMetaText = !sc.primary_available
      ? (sc.primary_warning ? 'Legacy primary skipped' : 'No primary uploaded')
      : `${fmtMainNum(sc.over_60d_bdt, sc.over_60d_kl)} ${mainShortUnit()} (${over60Pct}%) >60d/∞`;

    const primaryFootText = !sc.primary_available
      ? (sc.primary_warning
        ? `Attached Mode_Pri skipped: ${sc.primary_warning}`
        : 'Upload Mode_Pri primary sales to compute Unrestricted DOH cover (stock without primary is excluded from >60d).')
      : sc.primary_mode === 'national_parent'
        ? `Direct parent primary (${sc.primary_complete_months}M closed: ${primaryRangeText(sc)}) · Pooled by Parent SKU + 2Y Forward Seasonal.${sc.unmapped_skus ? ` ${sc.unmapped_skus} unmapped SKUs separated.` : ''}`
        : sc.primary_mode === 'national_sku'
          ? `Direct SKU primary (${sc.primary_complete_months}M closed: ${primaryRangeText(sc)}) + 2Y Forward Seasonal.`
          : `Proxy rate from JASH (${sc.jash_share_pct}% of total · ${sc.primary_complete_months}M closed) + Forward Seasonal.`;

    root.html = `
      <section class="ov-hero mbl-hero">
        <div class="ov-hero-l">
          <div class="mbl-k-row">
            <span class="ov-k">MBL Active Depot FG · ${esc(data.as_of)} (Unrestricted + GIT · 0 Blocked)</span>
            ${qBtn('hero', 'Active depot stock')}
          </div>
          <div class="ov-vr">
            <div class="mbl-v-stack" data-mbl-drill-all="1" tabindex="0" role="button" title="Click to open all active batches in FSNE spreadsheet">
              <div class="ov-v">${fmtMainNum(sc.total_bdt, sc.total_kl)}<span>${mainUnit()}</span></div>
              <div class="mbl-hero-kl">${fmtSubPair(sc.total_bdt, sc.total_kl)} · ${f(sc.slices)} active slices · ${f(sc.skus)} SKUs</div>
            </div>
            <div class="ov-ch">
              <span class="ov-chip flat">Unrest ${fmtMainNum(sc.unrest_bdt, sc.unrest_kl)} ${mainShortUnit()} · ${fmtSubPair(sc.unrest_bdt, sc.unrest_kl)}</span>
              <span class="ov-chip warn" data-mbl-drill-preset="undated" style="cursor:pointer" title="Filter undated GIT batches">GIT ${fmtMainNum(sc.git_bdt, sc.git_kl)} ${mainShortUnit()} · ${fmtSubPair(sc.git_bdt, sc.git_kl)}${sc.undated_git_slices ? ` (${sc.undated_git_slices} undated)` : ''}</span>
            </div>
          </div>
          <div class="ov-ms mbl-dep-ms">
            <div class="ov-m h"><span>Depot</span><b>${klMode ? 'Qty (KL)' : `Value (${bdtUnit()})`}</b><em>${klMode ? `Val (${bdtUnit()})` : 'Qty (KL)'}</em><b>Slow+Non</b><em>Slices</em></div>
            ${depots.map(d => `
              <div class="ov-m mbl-dep-row" data-mbl-drill-depot="${esc(d.code)}" tabindex="0" role="button" title="Filter spreadsheet to depot ${esc(d.code)}">
                <span class="ov-ml">${esc(d.code)}</span>
                <b>${klMode ? fmtKlNum(d.kl) : fmtBdtVal(d.bdt)}</b>
                <em>${klMode ? fmtBdtVal(d.bdt) : fmtKlNum(d.kl)}</em>
                <b style="color:${d.slow_non_bdt > 0 ? '#fde68a' : '#fff'}">${fmtCompact(d.slow_non_bdt, d.slow_non_kl)}</b>
                <em>${f(d.slices)}</em>
              </div>`).join('')}
          </div>
        </div>
        <div class="ov-hero-r">
          <div class="mbl-hero-rh">
            <b>${heroMode === 'age' ? 'Elapsed Age Since MFG (Months)' : '90-Day 300d GT-Gate Cliff'}</b>
            ${qBtn('heroChart', 'Elapsed age vs 90d cliff')}
            <div class="seg mbl-dark-seg" role="group" aria-label="Hero chart mode">
              <button type="button" data-mbl-hmode="age" aria-pressed="${heroMode === 'age'}">Elapsed Age</button>
              <button type="button" data-mbl-hmode="cliff" aria-pressed="${heroMode === 'cliff'}">90d Cliff</button>
            </div>
            <span class="mbl-hero-sub">${heroMode === 'cliff' && cliff.peak_date ? `Peak ${esc(cliff.peak_date)}: ${fmtMainNum(cliff.peak_bdt, cliff.peak_kl)} ${mainShortUnit()}` : `${fmtMainNum(cliff.total_90d_bdt, cliff.total_90d_kl)} ${mainShortUnit()} hits ≤300d in 90d`}</span>
          </div>
          <div class="ov-plot">${renderHeroSvg(data)}</div>
        </div>
      </section>

      <div class="ov-rsl mbl-fsne-deck">
        ${fsne.map(c => {
          const col = FSNE_COLOR[c.name] || '#64748b';
          const pct = klMode ? (c.pct_kl ?? c.pct_bdt) : c.pct_bdt;
          const chipCls = c.name === 'Fresh' ? 'good' : c.name === 'Slow Moving' ? 'warn' : (c.bdt > 0 || c.kl > 0) ? 'bad' : 'flat';
          return `<section class="ov-card ov-rc mbl-fsne-card" data-mbl-drill-fsne="${esc(c.name)}" tabindex="0" role="button" title="Click to inspect ${esc(c.name)} batches in spreadsheet">
            <div class="ov-rc-h">
              <span class="ov-rc-n"><i style="background:${col}"></i>${esc(c.name)}</span>
              <span class="ov-chip ${chipCls}">${pct}%</span>
              ${qBtn('fsne', c.name + ' card')}
            </div>
            <div class="mbl-big-val">${fmtMainNum(c.bdt, c.kl)}<span>${mainUnit()}</span></div>
            <div class="mbl-sub-kl">${fmtSubPair(c.bdt, c.kl)} <small>· ${f(c.slices)} slices · ${esc(c.rule)}</small></div>
            <div class="mbl-mini-bar"><i style="width:${Math.max(pct > 0 ? 4 : 0, Math.min(100, pct))}%;background:${col}"></i></div>
          </section>`;
        }).join('')}
      </div>

      <div class="ov-cards mbl-ov-cards">
        <section class="ov-card ov-bd">
          <div class="ov-card-h">
            <b>Brand DOH &amp; Ageing Watch</b>
            ${qBtn('brandDoh', 'Brand DOH and ageing')}
            <span class="ov-meta">Click brand → Quick Filter</span>
          </div>
          <div class="ov-bd-tbl">
            <div class="ov-bd-r h mbl-bd-r"><span>Brand</span><span>Slow+Non share · ${klMode ? 'KL' : 'Value'}</span><span>${klMode ? 'KL' : 'Value'}</span><span>Slow+N</span><span>DOH</span></div>
            ${brands.map(b => {
              const totM = bMetric(b);
              const snM = bSnMetric(b);
              const wTot = Math.max(4, (totM / maxBrand) * 100);
              const wSn = totM > 0 ? Math.min(100, (snM / totM) * 100) : 0;
              const dInfo = fmtBrandDoh(b);
              const hi = dInfo.cls === 'var(--bad)';
              return `<div class="ov-bd-r mbl-bd-r" data-mbl-drill-brand="${esc(b.brand)}" tabindex="0" role="button" title="${esc(b.brand)}: ${fmtMainNum(b.bdt, b.kl)} ${mainShortUnit()} · DOH ${dInfo.txt} (${esc(b.doh_method)})">
                <span class="ov-bd-name">${esc(b.brand)}${b.seasonal ? ' ' + seasonIcon(b.season_tag) : ''}</span>
                <span class="ov-bd-track mbl-bd-track"><i class="mbl-act${hi ? ' hi' : ''}" style="width:${wTot.toFixed(1)}%"></i><i class="mbl-urg" style="width:${((wTot * wSn) / 100).toFixed(1)}%"></i></span>
                <span class="ov-bd-amount">${fmtCompactTbl(b.bdt, b.kl)}</span>
                <span class="mbl-bd-sn">${snM > 0 ? fmtCompactTbl(b.slow_non_bdt, b.slow_non_kl) : '–'}</span>
                <span class="mbl-bd-doh" style="color:${dInfo.cls}">${dInfo.txt}</span>
              </div>`;
            }).join('')}
          </div>
          <div class="ov-bd-legend">
            <span><i style="background:#b01f2c"></i>Slow+Non share</span>
            <span><i style="background:#efb0b8"></i>DOH &gt; 60d / ∞</span>
            <span><i style="background:#93c5fd"></i>DOH ≤ 60d</span>
            <span>❄☀ Fwd seasonal</span>
          </div>
        </section>

        <section class="ov-card ov-pl-card">
          <div class="ov-card-h">
            <b>Unrestricted DOH Cover</b>
            ${qBtn('dohBands', 'DOH cover bands')}
            <span class="ov-meta">${dohMetaText}</span>
          </div>
          <div class="ov-pls">
            <div class="ov-pl h mbl-doh-r"><span>DOH Band</span><b>${klMode ? 'KL' : 'Value'}</b><span>Share</span><b>${klMode ? 'Val' : 'KL'}</b><b>%</b></div>
            <div class="ov-pl-list">
            ${dohBands.map(d => {
              const col = DOH_COLOR[d.band] || '#64748b';
              const valM = dMetric(d);
              const pct = klMode ? (d.pct_kl ?? d.pct_bdt) : d.pct_bdt;
              const w = Math.max(valM > 0 ? 3 : 0, (valM / maxDoh) * 100);
              return `<div class="ov-pl mbl-doh-r" data-mbl-drill-doh="${esc(d.band)}" tabindex="0" role="button" title="Filter spreadsheet to DOH band ${esc(d.band)}">
                <span class="ov-pl-nm"><i style="background:${col}"></i>${esc(d.band)}</span>
                <b>${klMode ? fmtKlNum(d.kl) : fmtLac(d.bdt)}</b>
                <span class="ov-pl-bar"><u style="background:#eef0f5"><s style="width:${w.toFixed(1)}%;background:${col}"></s></u></span>
                <b class="av">${klMode ? fmtLac(d.bdt) : Number(d.kl).toFixed(0)}</b>
                <b class="av">${pct}%</b>
              </div>`;
            }).join('')}
            </div>
          </div>
          <div class="ov-pl-foot">${primaryFootText}</div>
        </section>

        <div class="ov-trends mbl-trends">
          <section class="ov-card ov-trend mbl-audit-card">
            <div class="ov-card-h">
              <b>SAP M+1 Bug Audit</b>
              ${qBtn('sapAudit', 'SAP M+1 audit')}
              <span class="ov-meta">${f(sap.mislabeled_rows)} mislabeled</span>
            </div>
            <div class="mbl-myth-wrap">
              <div>
                <div class="mbl-myth-h"><span>SAP Status M+1 (Broken)</span><b style="color:var(--bad)">${sap.sap_non_pct}% Non</b></div>
                <div class="mbl-myth-bar"><i style="width:${sap.sap_non_pct}%;background:var(--bad)"></i><i style="width:${Math.max(0, 100 - sap.sap_non_pct)}%;background:#15803d"></i></div>
              </div>
              <div>
                <div class="mbl-myth-h"><span>Recomputed Elapsed F-S-N-E</span><b style="color:var(--ok)">${sap.true_non_pct}% Non</b></div>
                <div class="mbl-myth-bar"><i style="width:${sap.true_non_pct}%;background:var(--bad)"></i><i style="width:${Math.max(0, 100 - sap.true_non_pct)}%;background:#15803d"></i></div>
              </div>
            </div>
          </section>

          <section class="ov-card ov-trend mbl-seas-card" data-mbl-go-seasonal="1" tabindex="0" role="button" title="Open Seasonal DOH Validation view">
            <div class="ov-card-h">
              <b>Seasonal DOH Check ❄☀</b>
              ${qBtn('seasonal', 'Seasonal DOH validation')}
              <span class="ov-meta">${(data.seasonal || []).length} ${sc.primary_mode === 'national_parent' ? 'parents' : 'brands'} →</span>
            </div>
            ${topSeasonal ? `
              <div class="mbl-seas-mini">
                ${(data.seasonal || []).slice(0, 3).map(s => `
                  <div class="mbl-seas-mini-r">
                    <b title="${esc(s.parent_code ? `${s.brand} · ${s.parent_code}` : s.brand)}">${esc(s.parent_code ? `${s.brand}·${s.parent_code}` : s.brand)} ${seasonIcon(s.season_tag)}</b>
                    <span class="mono" style="color:var(--ink3);flex:none">${fmtCompact(s.unrest_bdt, s.unrest_kl)}</span>
                    <span class="mono" style="flex:none"><s style="color:var(--ink3)">${fmtDoh(s.trailing3_doh, s.trailing3_capped)}</s>→<b style="color:${(s.forward_doh ?? 0) > 60 ? 'var(--bad)' : 'var(--ok)'}">${fmtDoh(s.forward_doh, s.forward_capped)}</b></span>
                  </div>`).join('')}
              </div>` : `<div class="ov-bd-empty">${!sc.primary_available ? 'Upload Mode_Pri (≥24M) for seasonal check' : 'No qualifying seasonal parents in active stock'}</div>`}
          </section>
        </div>
      </div>

      <p class="classification-note">Active MBL scope strictly excludes Blocked stock (${f(sc.blocked_excluded_rows)} rows with blocked/quality/returns omitted). SAP Value BDT is factory/depot cost — compare against Distributor FSNE in KL only.</p>
    `;

    $$('[data-mbl-hmode]', root).forEach(btn => {
      btn.onclick = () => {
        heroMode = btn.dataset.mblHmode;
        renderOverview();
      };
    });
    root.querySelector('[data-mbl-drill-all]')?.addEventListener('click', e => { if (e.target.closest('[data-mbl-help]')) return; drillToAgeing({preset: 'all', filters: {}}); });
    root.querySelector('[data-mbl-drill-preset="undated"]')?.addEventListener('click', e => { if (e.target.closest('[data-mbl-help]')) return; drillToAgeing({preset: 'undated', filters: {bucket: ['GIT']}}); });
    $$('[data-mbl-drill-depot]', root).forEach(el => {
      el.onclick = e => { if (e.target.closest('[data-mbl-help]')) return; drillToAgeing({preset: 'all', filters: {depot: [el.dataset.mblDrillDepot]}}); };
    });
    $$('[data-mbl-drill-age]', root).forEach(el => {
      el.onclick = e => { if (e.target.closest('[data-mbl-help]')) return; drillToAgeing({preset: 'all', filters: {age_band: [el.dataset.mblDrillAge]}}); };
    });
    $$('[data-mbl-drill-cliff]', root).forEach(el => {
      el.onclick = e => { if (e.target.closest('[data-mbl-help]')) return; drillToAgeing({preset: 'cliff', filters: {bucket: ['Unrestricted']}}); };
    });
    $$('[data-mbl-drill-fsne]', root).forEach(el => {
      el.onclick = e => { if (e.target.closest('[data-mbl-help]')) return; drillToAgeing({preset: 'all', filters: {fsne: [el.dataset.mblDrillFsne]}}); };
    });
    $$('[data-mbl-drill-brand]', root).forEach(el => {
      el.onclick = e => { if (e.target.closest('[data-mbl-help]')) return; drillToAgeing({preset: 'all', filters: {brand: [el.dataset.mblDrillBrand]}}); };
    });
    $$('[data-mbl-drill-doh]', root).forEach(el => {
      el.onclick = e => { if (e.target.closest('[data-mbl-help]')) return; drillToAgeing({preset: 'all', filters: {doh_band: [el.dataset.mblDrillDoh], bucket: ['Unrestricted']}}); };
    });
    root.querySelector('[data-mbl-go-seasonal]')?.addEventListener('click', e => { if (e.target.closest('[data-mbl-help]')) return; $('.item[data-r="mbl-seasonal"]')?.click(); });
  }

  /* ---------- VIEW 2: mbl-ageing-doh (Exact Native FSNE .sheet + FSNEFilters + FSNEQuick!) ---------- */
  const AGE_DIMS = [
    {key: 'depot', label: 'Depot'},
    {key: 'brand', label: 'Brand'},
    {key: 'parent_code', label: 'Parent'},
    {key: 'sku', label: 'SKU'},
    {key: 'fsne', label: 'F-S-N-E'},
    {key: 'age_band', label: 'Age'},
    {key: 'doh_band', label: 'DOH'},
    {key: 'bucket', label: 'Bucket'},
  ];

  const AGE_COLS = [
    {k: 'depot', h: 'Depot', cls: 'name mono', r: r => esc(r.depot)},
    {k: 'brand', h: 'Brand', r: r => esc(r.brand) + (r.seasonal ? ' ' + seasonIcon(r.season_tag) : '')},
    {k: 'sku', h: 'Material', cls: 'dim', r: r => `<span class="mono">${esc(r.sku)}</span>${r.parent_code && r.parent_code !== r.sku ? ` <span class="mono" style="color:var(--ink3);font-size:10.5px" title="Parent SKU (${esc(r.parent_src || 'ph_fg')})">P:${esc(r.parent_code)}</span>` : ''} · ${esc(r.desc)}`},
    {k: 'batch', h: 'Batch', cls: 'mono', r: r => esc(r.batch || '–')},
    {k: 'bucket', h: 'Bucket', r: r => `<span class="mbl-tag ${r.bucket === 'GIT' ? 'is-info' : 'is-slate'}">${esc(r.bucket)}</span>`},
    {k: 'mfg', h: 'MFG', cls: 'mono dim', r: r => esc(r.mfg || '–')},
    {k: 'sled', h: 'SLED', cls: 'mono dim', r: r => r.undated ? '<span class="badc">Undated</span>' : esc(r.sled)},
    {k: 'elapsed_pct', h: 'Elapsed %', num: 1, r: r => r.elapsed_pct == null ? '–' : `<span class="mbl-elbar"><i style="width:${Math.min(100, r.elapsed_pct)}%;background:${FSNE_COLOR[r.fsne] || '#64748b'}"></i></span>${r.elapsed_pct.toFixed(0)}%`},
    {k: 'fsne', h: 'Elapsed F-S-N-E', r: r => `<span class="mbl-tag" style="background:color-mix(in srgb,${FSNE_COLOR[r.fsne] || '#64748b'} 14%,white);color:${FSNE_COLOR[r.fsne] || '#64748b'}">${esc(r.fsne)}</span>`},
    {k: 'rsl_days', h: 'RSL (d)', num: 1, r: r => r.rsl_days == null ? '–' : `<span class="${r.rsl_days <= 300 ? 'badc' : ''}">${f(r.rsl_days)}</span>`},
    {k: 'doh', h: 'DOH (d)', num: 1, r: fmtRowDohCell},
    {k: 'bdt', h: 'Value (Cr BDT)', num: 1, r: r => fmtBdtVal(r.bdt)},
    {k: 'kl', h: 'Qty (KL)', num: 1, r: r => fmtKl3(r.kl)},
  ];

  function agePresetRows() {
    const all = cfg().rows || [];
    if (agePreset === 'slow_non') return all.filter(r => r.fsne === 'Slow Moving' || r.fsne === 'Non Moving' || r.fsne === 'Expired');
    if (agePreset === 'doh60') return all.filter(r => r.bucket === 'Unrestricted' && OVER_60D_BANDS.has(r.doh_band));
    if (agePreset === 'cliff') return all.filter(r => r.bucket === 'Unrestricted' && r.days_to_300d != null && r.days_to_300d >= 0 && r.days_to_300d <= 90);
    if (agePreset === 'undated') return all.filter(r => r.undated);
    return all;
  }

  function ensureAgeingSetup() {
    if (ageFilters) return;
    ageFilters = new FSNEFilters.Group({
      container: $('#mblAgeFilters'),
      dimensions: AGE_DIMS,
      rows: agePresetRows,
      onChange: () => {
        agePg = 0;
        drawAgeing();
      },
    });
    $$('#mblAgePreset button').forEach(btn => {
      btn.onclick = () => {
        agePreset = btn.dataset.preset;
        agePg = 0;
        ageFilters.refresh();
        $$('#mblAgePreset button').forEach(x => x.setAttribute('aria-pressed', String(x === btn)));
        drawAgeing();
      };
    });
    $('#mblAgePrev').onclick = () => { agePg = Math.max(0, agePg - 1); drawAgeing(); };
    $('#mblAgeNext').onclick = () => { agePg++; drawAgeing(); };
    $('#mblBackOverview').onclick = () => {
      drilledFromOverview = false;
      $('.item[data-r="mbl-overview"]')?.click();
    };
    ui.deferQuick('#mblAgeT', {
      group: ageFilters,
      sheetState: () => ui.SHEETS['#mblAgeT'],
      path: r => [
        ['depot', r.depot],
        ['brand', r.brand],
        ['parent_code', r.parent_code || r.sku],
        ['sku', r.sku],
        ['fsne', r.fsne],
        ['age_band', r.age_band],
        ['doh_band', r.doh_band],
        ['bucket', r.bucket],
      ],
      colDim: c => ({depot: 'depot', brand: 'brand', sku: 'sku', bucket: 'bucket', fsne: 'fsne', doh: 'doh_band'}[AGE_COLS[c]?.k]),
      noun: 'active batches',
      vocabKey: () => agePreset + '|' + (cfg().rows?.length || 0),
    });
  }

  function drawAgeing() {
    const emptyEl = $('#mblAgeEmpty'), bodyEl = $('#mblAgeBody');
    if (!hasData()) {
      emptyEl.hidden = false;
      bodyEl.hidden = true;
      renderEmpty(emptyEl, 'mbl-ageing-doh');
      return;
    }
    emptyEl.hidden = true;
    bodyEl.hidden = false;
    ensureAgeingSetup();
    ui.ensureQuick('#mblAgeT');

    $('#mblBackOverview').hidden = !drilledFromOverview;
    $$('#mblAgePreset button').forEach(x => x.setAttribute('aria-pressed', String(x.dataset.preset === agePreset)));

    const filtered = ageFilters.rows();
    const totBdt = filtered.reduce((s, r) => s + r.bdt, 0);
    const totKl = filtered.reduce((s, r) => s + r.kl, 0);
    const slowNon = filtered.filter(r => r.fsne === 'Slow Moving' || r.fsne === 'Non Moving' || r.fsne === 'Expired');
    const snBdt = slowNon.reduce((s, r) => s + r.bdt, 0);
    const snKl = slowNon.reduce((s, r) => s + r.kl, 0);
    const doh60 = filtered.filter(r => r.bucket === 'Unrestricted' && OVER_60D_BANDS.has(r.doh_band));
    const d60Bdt = doh60.reduce((s, r) => s + r.bdt, 0);
    const d60Kl = doh60.reduce((s, r) => s + r.kl, 0);
    const cliff = filtered.filter(r => r.bucket === 'Unrestricted' && r.days_to_300d != null && r.days_to_300d >= 0 && r.days_to_300d <= 90);
    const clBdt = cliff.reduce((s, r) => s + r.bdt, 0);
    const clKl = cliff.reduce((s, r) => s + r.kl, 0);

    const cards = [
      ['Matching active stock', totBdt, totKl, `${f(filtered.length)} slices`, 'hero'],
      ['Slow + Non Moving', snBdt, snKl, `${f(slowNon.length)} slices`, 'fsne'],
      ['Unrestricted DOH > 60d / ∞', d60Bdt, d60Kl, `${f(doh60.length)} slices`, 'dohBands'],
      ['90-Day 300d Cliff', clBdt, clKl, `${f(cliff.length)} slices`, 'heroChart'],
    ];
    $('#mblAgeStrip').html = cards.map(([lbl, bdt, kl, sub, hkey]) => `
      <div class="stat mbl-stat">
        <div class="mbl-stat-h"><small>${esc(lbl)}</small>${qBtn(hkey, lbl)}</div>
        <div class="v">${fmtMainNum(bdt, kl)}<i>${mainUnit()}</i></div>
        <div class="d mbl-stat-kl">${fmtSubPair(bdt, kl)} · <span>${sub}</span></div>
      </div>`).join('');

    AGE_COLS.find(c => c.k === 'bdt').h = `Value (${bdtUnit()} BDT)`;
    const sorted = filtered.slice().sort(ui.cmp(ageSort.k, ageSort.d));
    const pageRows = sorted.slice(agePg * AGE_PS, agePg * AGE_PS + AGE_PS);
    const foot = [
      'Total',
      `${f(filtered.length)} active`,
      '', '', '', '', '', '', '', '', '',
      fmtBdtVal(totBdt),
      fmtKl3(totKl),
    ];

    ui.table({
      t: '#mblAgeT',
      cols: AGE_COLS,
      rows: pageRows,
      sort: ageSort,
      onSort: k => {
        ageSort = ageSort.k === k ? {k, d: -ageSort.d} : {k, d: -1};
        agePg = 0;
        drawAgeing();
      },
      foot,
      emptyMsg: 'No active MBL batches match these filters.',
    });
    $('#mblAgeCount').textContent = sorted.length
      ? `${agePg * AGE_PS + 1}–${Math.min(sorted.length, (agePg + 1) * AGE_PS)} of ${sorted.length}`
      : '0 results';
    $('#mblAgePrev').disabled = agePg === 0;
    $('#mblAgeNext').disabled = (agePg + 1) * AGE_PS >= sorted.length;
  }

  /* ---------- VIEW 3: mbl-seasonal-doh (Multi-Year Curve + Method Comparison + Native .sheet + Quick Filter) ---------- */
  const SEAS_DIMS = [
    {key: 'depot', label: 'Depot'},
    {key: 'brand', label: 'Brand'},
    {key: 'parent_code', label: 'Parent'},
    {key: 'sku', label: 'SKU'},
    {key: 'fsne', label: 'F-S-N-E'},
    {key: 'bucket', label: 'Bucket'},
  ];

  function selectedSeasonalItem() {
    const list = cfg().seasonal || [];
    if (!list.length) return null;
    return list.find(s => (s.key || s.brand) === seasKey) || list[0];
  }

  function seasonalBatchRows() {
    const list = cfg().seasonal || [];
    const cur = selectedSeasonalItem();
    if (!cur) return [];
    const rows = cfg().rows || [];
    if (cur.grain === 'parent' && cur.parent_code) {
      return rows.filter(r => r.parent_code === cur.parent_code);
    }
    const seasonalSet = new Set(list.map(s => s.brand));
    return rows.filter(r => seasonalSet.has(r.brand) && (!cur.brand || r.brand === cur.brand));
  }

  function ensureSeasonalSetup() {
    if (seasFilters) return;
    seasFilters = new FSNEFilters.Group({
      container: $('#mblSeasFilters'),
      dimensions: SEAS_DIMS,
      rows: seasonalBatchRows,
      onChange: () => {
        seasPg = 0;
        drawSeasonalSheet();
      },
    });
    $('#mblSeasPrev').onclick = () => { seasPg = Math.max(0, seasPg - 1); drawSeasonalSheet(); };
    $('#mblSeasNext').onclick = () => { seasPg++; drawSeasonalSheet(); };
    ui.deferQuick('#mblSeasT', {
      group: seasFilters,
      sheetState: () => ui.SHEETS['#mblSeasT'],
      path: r => [
        ['depot', r.depot],
        ['brand', r.brand],
        ['parent_code', r.parent_code || r.sku],
        ['sku', r.sku],
        ['fsne', r.fsne],
        ['bucket', r.bucket],
      ],
      colDim: c => ({depot: 'depot', brand: 'brand', sku: 'sku', bucket: 'bucket', fsne: 'fsne'}[AGE_COLS[c]?.k]),
      noun: 'seasonal batches',
      vocabKey: () => seasKey + '|' + (cfg().rows?.length || 0),
    });
  }

  function renderSeasonalChart(item) {
    const curve = item.curve || [];
    const W = 760, H = 190, L = 42, R = 16, T = 22, B = 32;
    const pw = W - L - R, ph = H - T - B;
    const mx = Math.max(0.1, ...curve.map(p => p.kl));
    const slot = pw / Math.max(1, curve.length);
    const bw = Math.max(4, Math.min(24, slot * 0.72));
    const peakCol = item.season_tag === 'Summer' ? '#d97706' : item.season_tag === 'Monsoon' ? '#0284c7' : '#c62d3a';
    const peakSet = new Set((item.peak_months || []).map(m => m.toLowerCase()));
    const labelStride = curve.length > 40 ? 6 : curve.length > 24 ? 4 : 2;
    const unitTag = cfg().scope?.primary_mode === 'jash_proxy_sku' ? 'JASH-scaled KL (nonnegative)' : 'Primary KL (nonnegative)';
    return `<svg viewBox="0 0 ${W} ${H}" class="mbl-seas-svg" aria-label="${esc(item.brand)} monthly primary sales KL">
      ${[0, 0.5, 1].map(fr => {
        const y = T + ph * (1 - fr);
        return `<line x1="${L}" x2="${W - R}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}" stroke="var(--line)" stroke-dasharray="3 3"/>
          <text x="${L - 6}" y="${(y + 3.5).toFixed(1)}" text-anchor="end" fill="var(--ink3)" font-family="var(--mono)" font-size="9.5">${(mx * fr).toFixed(1)}</text>`;
      }).join('')}
      ${curve.map((p, i) => {
        const x = L + i * slot + (slot - bw) / 2;
        const bh = Math.max(p.kl > 0 ? 2 : 0, (p.kl / mx) * ph);
        const y = T + ph - bh;
        const monAbbr = (p.label || '').slice(0, 3).toLowerCase();
        const inPeak = peakSet.size ? peakSet.has(monAbbr) : p.kl >= mx * 0.40;
        const isJan = p.ym && p.ym.endsWith('-01') && i > 0;
        const showTick = (i % labelStride === 0) || (i === curve.length - 1 && (curve.length - 1) % labelStride >= Math.floor(labelStride / 2));
        const prevKl = i > 0 ? curve[i - 1].kl : -1;
        const nextKl = i + 1 < curve.length ? curve[i + 1].kl : -1;
        const isLocalPeak = p.kl >= prevKl && (p.kl > nextKl || (p.kl >= nextKl && i === curve.length - 1));
        const showVal = inPeak && isLocalPeak && p.kl >= mx * 0.35;
        return `<g>
          ${isJan ? `<line x1="${(L + i * slot).toFixed(1)}" x2="${(L + i * slot).toFixed(1)}" y1="${T}" y2="${T + ph}" stroke="var(--line2)" stroke-dasharray="2 3"/>` : ''}
          <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="${bw >= 8 ? 3 : 1.5}" fill="${inPeak ? peakCol : '#94a3b8'}"><title>${esc(p.label)}: ${p.kl.toFixed(2)} KL (${unitTag})</title></rect>
          ${showVal ? `<text x="${(x + bw / 2).toFixed(1)}" y="${Math.max(12, y - 4).toFixed(1)}" text-anchor="middle" fill="${peakCol}" font-family="var(--mono)" font-size="8.5" font-weight="600">${p.kl.toFixed(1)}</text>` : ''}
          ${showTick ? `<text x="${(x + bw / 2).toFixed(1)}" y="${H - 12}" text-anchor="middle" fill="var(--ink3)" font-family="var(--mono)" font-size="9">${esc(p.label)}</text>` : ''}
        </g>`;
      }).join('')}
    </svg>`;
  }

  function drawSeasonalSheet() {
    const filtered = seasFilters.rows();
    AGE_COLS.find(c => c.k === 'bdt').h = `Value (${bdtUnit()} BDT)`;
    const sorted = filtered.slice().sort(ui.cmp(seasSort.k, seasSort.d));
    const pageRows = sorted.slice(seasPg * SEAS_PS, seasPg * SEAS_PS + SEAS_PS);
    const totBdt = filtered.reduce((s, r) => s + r.bdt, 0);
    const totKl = filtered.reduce((s, r) => s + r.kl, 0);
    ui.table({
      t: '#mblSeasT',
      cols: AGE_COLS,
      rows: pageRows,
      sort: seasSort,
      onSort: k => {
        seasSort = seasSort.k === k ? {k, d: -seasSort.d} : {k, d: -1};
        seasPg = 0;
        drawSeasonalSheet();
      },
      foot: ['Total', `${f(filtered.length)} active`, '', '', '', '', '', '', '', '', '', fmtBdtVal(totBdt), fmtKl3(totKl)],
      emptyMsg: 'No active seasonal batches match these filters.',
    });
    $('#mblSeasCount').textContent = sorted.length
      ? `${seasPg * SEAS_PS + 1}–${Math.min(sorted.length, (seasPg + 1) * SEAS_PS)} of ${sorted.length}`
      : '0 results';
    $('#mblSeasPrev').disabled = seasPg === 0;
    $('#mblSeasNext').disabled = (seasPg + 1) * SEAS_PS >= sorted.length;
  }

  function drawSeasonal() {
    const emptyEl = $('#mblSeasEmpty'), bodyEl = $('#mblSeasBody');
    if (!hasData() || !(cfg().seasonal || []).length) {
      emptyEl.hidden = false;
      bodyEl.hidden = true;
      renderSeasonalEmpty(emptyEl);
      return;
    }
    emptyEl.hidden = true;
    bodyEl.hidden = false;
    ensureSeasonalSetup();
    ui.ensureQuick('#mblSeasT');

    const list = cfg().seasonal || [];
    if (!seasKey || !list.some(s => (s.key || s.brand) === seasKey)) seasKey = list[0].key || list[0].brand;
    const cur = list.find(s => (s.key || s.brand) === seasKey) || list[0];
    const sc = cfg().scope;
    const mode = sc.primary_mode;
    const isDirect = mode === 'national_parent' || mode === 'national_sku';

    $('#mblSeasCards').html = list.map(s => {
      const k = s.key || s.brand;
      const title = s.parent_code ? `${s.brand} · ${s.parent_code}` : s.brand;
      const chipCls = (s.forward_doh ?? 0) > 60 ? 'bad' : 'good';
      return `<button type="button" class="mbl-seas-pick${k === seasKey ? ' on' : ''}" data-mbl-skey="${esc(k)}">
        <div class="mbl-seas-pick-h"><b title="${esc(title)}">${esc(title)} ${seasonIcon(s.season_tag)}</b><span class="ov-chip ${chipCls}">${fmtDoh(s.forward_doh, s.forward_capped)} Fwd</span></div>
        ${s.desc && s.desc !== s.brand ? `<div class="mbl-seas-pick-sub" title="${esc(s.desc)}">${esc(s.desc)}</div>` : ''}
        <div class="mbl-big-val">${fmtMainNum(s.unrest_bdt, s.unrest_kl)}<span>${mainUnit()}</span></div>
        <div class="mbl-sub-kl">${fmtSubPair(s.unrest_bdt, s.unrest_kl)} <small>· 3M: <s>${fmtDoh(s.trailing3_doh, s.trailing3_capped)}</s> · 12M: ${fmtDoh(s.annual12_doh, s.annual12_capped)}</small></div>
      </button>`;
    }).join('');

    $$('[data-mbl-skey]', $('#mblSeasCards')).forEach(btn => {
      btn.onclick = () => {
        seasKey = btn.dataset.mblSkey;
        seasPg = 0;
        if (seasFilters) {
          seasFilters.controls?.forEach(c => c.close?.());
          seasFilters.apply({});
          seasFilters.refresh();
        }
        drawSeasonal();
        $(`[data-mbl-skey="${CSS.escape(seasKey)}"]`, $('#mblSeasCards'))?.scrollIntoView({inline: 'nearest', block: 'nearest'});
      };
    });

    const mxD = Math.max(1, cur.trailing3_doh || 0, cur.annual12_doh || 0, cur.forward_doh || 0);
    const fwdColor = (cur.forward_doh ?? 0) > 60 ? '#c62d3a' : '#15803d';
    const curTitle = cur.parent_code ? `${cur.brand} · Parent ${cur.parent_code}` : cur.brand;
    const peakWin = cur.peak_window || (cur.peak_months || []).join('–');
    const unitLbl = mode === 'jash_proxy_sku' ? 'JASH-scaled KL' : 'Primary KL';
    const yoyText = cur.yoy_pct != null ? `${cur.yoy_pct >= 0 ? '+' : ''}${cur.yoy_pct}% YoY` : '';

    const disclosureHtml = mode === 'national_parent'
      ? `<b>Direct Parent Primary (${sc.primary_complete_months}M closed: ${primaryRangeText(sc)} · as of ${esc(cfg().as_of)}):</b> Uses the last 2 closed years' average monthly % share at Last 12M volume (${fmtKl(cur.l12_kl)}), pooled by Parent SKU via <b>PH_FG</b>.`
      : mode === 'national_sku'
        ? `<b>Direct SKU Primary (${sc.primary_complete_months}M closed: ${primaryRangeText(sc)}):</b> Uses the last 2 closed years' average monthly % share at Last 12M volume (${fmtKl(cur.l12_kl)}).`
        : `<b>Proxy Disclosure:</b> Scaled from JASH (${sc.jash_share_pct}% of total) over ${sc.primary_complete_months} closed months. Upload long-horizon <b>LATEST_PARENT_MATERIAL_CODE × Month-Year</b> primary sales to remove the JASH proxy.`;

    $('#mblSeasViz').html = `
      <div class="mbl-seas-left">
        <div class="ov-card-h">
          <b>${esc(curTitle)} · ${sc.primary_complete_months}M History (${unitLbl})</b>
          ${qBtn('seasonal', 'Seasonal DOH validation')}
          <span class="ov-meta">${esc(cur.season_tag || 'Seasonal')} · Peak ${esc(peakWin)} (${cur.top3_share}%)</span>
        </div>
        ${renderSeasonalChart(cur)}
        <div class="mbl-seas-diag">
          <span>${esc(cur.season_tag || 'Seasonal')} ${seasonIcon(cur.season_tag)}</span>
          ${peakWin ? `<span>Peak ${esc(peakWin)}: ${cur.latest_peak_pct ?? '–'}% / ${cur.prior_peak_pct ?? '–'}% (2Y)</span>` : ''}
          ${cur.l12_kl ? `<span>L12M: ${fmtKl(cur.l12_kl)}${yoyText ? ` (${yoyText})` : ''}</span>` : ''}
          ${cur.next_60d_kl != null ? `<span>Next 60d Exp: ${fmtKl(cur.next_60d_kl)}</span>` : ''}
          ${cur.first_sale_ym ? `<span>Since ${esc(ymShort(cur.first_sale_ym))}</span>` : ''}
        </div>
      </div>
      <div class="mbl-seas-right">
        <div class="ov-card-h"><b>DOH Method Comparison</b><span class="ov-meta">Unrestricted ${fmtKl(cur.unrest_kl)}</span></div>
        <div class="mbl-cmp-list">
          <div class="mbl-cmp-row"><span>Trailing 3M (Recent flat rate)</span><b>${fmtDoh(cur.trailing3_doh, cur.trailing3_capped)}</b><div class="mbl-cmp-bar"><i style="width:${((cur.trailing3_doh || 0) / mxD * 100).toFixed(1)}%;background:#94a3b8"></i></div></div>
          <div class="mbl-cmp-row"><span>Flat 12M Avg (Calendar-blind)</span><b>${fmtDoh(cur.annual12_doh, cur.annual12_capped)}</b><div class="mbl-cmp-bar"><i style="width:${((cur.annual12_doh || 0) / mxD * 100).toFixed(1)}%;background:#d97706"></i></div></div>
          <div class="mbl-cmp-row is-rec"><span>Forward Seasonal (2Y Calendar)</span><b>${fmtDoh(cur.forward_doh, cur.forward_capped)}</b><div class="mbl-cmp-bar"><i style="width:${((cur.forward_doh || 0) / mxD * 100).toFixed(1)}%;background:${fwdColor}"></i></div></div>
        </div>
        <div class="mbl-data-ask${isDirect ? ' is-ok' : ''}">${disclosureHtml}</div>
      </div>`;

    drawSeasonalSheet();
  }

  /* ---------- CSV Export ---------- */
  function exportCsv(rep) {
    if (!hasData()) { toast('No MBL data to export'); return; }
    const rows = rep === 'mbl-seasonal'
      ? (seasFilters ? seasFilters.rows() : seasonalBatchRows())
      : (ageFilters ? ageFilters.rows() : agePresetRows());
    if (!rows.length) { toast('No rows to export'); return; }
    const cols = [
      'depot', 'brand', 'parent_code', 'parent_src', 'sku', 'desc', 'batch', 'bucket',
      'mfg', 'sled', 'elapsed_m', 'elapsed_pct', 'fsne', 'rsl_days',
      'doh', 'doh_capped', 'doh_method', 'season_tag', 'doh_band', 'kl_src', 'bdt', 'kl',
    ];
    const csvCell = v => {
      const s = v == null ? '' : String(v);
      return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    };
    const body = [cols.join(','), ...rows.map(r => cols.map(k => csvCell(r[k])).join(','))].join('\n');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([body], {type: 'text/csv;charset=utf-8'}));
    a.download = `${rep}-${cfg().as_of || 'snapshot'}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    toast(`Exported ${rows.length} MBL rows`);
  }

  function render(rep) {
    initHelpDialog();
    if (!quickRegistered && hasData()) quickRegistered = true;
    if (rep === 'mbl-overview') renderOverview();
    else if (rep === 'mbl-ageing') drawAgeing();
    else if (rep === 'mbl-seasonal') drawSeasonal();
  }

  function onDataLoaded() {
    if (ageFilters) { ageFilters.refresh(); }
    if (seasFilters) { seasFilters.refresh(); }
  }

  window.FSNECompanyFG = {render, exportCsv, onDataLoaded};
})();

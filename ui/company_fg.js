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
    'No Rate / ∞': '#64748b',
  };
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

  let seasBrand = '';
  let seasSort = {k: 'bdt', d: -1};
  let seasPg = 0;
  const SEAS_PS = 30;

  let ageFilters = null;
  let seasFilters = null;
  let quickRegistered = false;

  const cfg = () => ui.COMPANYFG || {};
  const hasData = () => Boolean(cfg().available && Array.isArray(cfg().rows));
  const bdtDiv = () => (ui.bdtScale?.() === 'lac' ? 1e5 : 1e7);
  const bdtUnit = () => (ui.bdtScale?.() === 'lac' ? 'Lac' : 'Cr');
  const fmtBdtVal = v => {
    if (v == null || !Number.isFinite(Number(v))) return '–';
    const d = bdtDiv();
    const scaled = Number(v) / d;
    return scaled.toLocaleString('en-US', {
      minimumFractionDigits: Math.abs(scaled) >= 100 ? 1 : 2,
      maximumFractionDigits: Math.abs(scaled) >= 100 ? 1 : 2,
    });
  };
  const fmtLac = v => (Number(v || 0) / 1e5).toLocaleString('en-US', {minimumFractionDigits: 1, maximumFractionDigits: 1}) + 'L';
  const fmtKl = v => Number(v || 0).toLocaleString('en-US', {minimumFractionDigits: 1, maximumFractionDigits: 1}) + ' KL';
  const fmtKl3 = v => Number(v || 0).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const fmtDoh = v => (v == null ? '∞' : Number(v).toLocaleString('en-US', {maximumFractionDigits: 0}) + 'd');

  /* ---------- Visual-only ? Help Guides (SVG + worked examples, no prose walls) ---------- */
  const qBtn = (key, label) =>
    `<button type="button" class="mbl-qbtn" data-mbl-help="${esc(key)}" aria-label="How to read ${esc(label)}" title="Visual reading guide">?</button>`;

  function helpContent(key) {
    const data = cfg();
    const sc = data.scope || {};
    const sap = data.sap_audit || {};
    const cliff = data.cliff || {};
    const honey = (data.seasonal || []).find(s => /honey/i.test(s.brand)) || (data.seasonal || [])[0];

    const guides = {
      hero: {
        title: 'Active Depot Stock — Visual Scope Key',
        html: `
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Active Formula (Blocked 100% Excluded)</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node is-ok">${fmtBdtVal(sc.unrest_bdt)} ${bdtUnit()}<small>Unrestricted · ${fmtKl(sc.unrest_kl)}</small></div>
              <span class="mbl-vg-op">+</span>
              <div class="mbl-vg-node is-info">${fmtBdtVal(sc.git_bdt)} ${bdtUnit()}<small>GIT · ${fmtKl(sc.git_kl)}</small></div>
              <span class="mbl-vg-op">=</span>
              <div class="mbl-vg-node is-dark">${fmtBdtVal(sc.total_bdt)} ${bdtUnit()}<small>${fmtKl(sc.total_kl)} Active</small></div>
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
              <div class="mbl-vg-node is-bad">${esc(cliff.peak_date || 'Peak Day')}<small>${fmtBdtVal(cliff.peak_bdt)} ${bdtUnit()} · ${fmtKl(cliff.peak_kl)}</small></div>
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
            <div class="mbl-vg-k">Anatomy of One Brand Row</div>
            <svg viewBox="0 0 560 76" class="mbl-vg-svg">
              <text x="8" y="28" fill="var(--ink)" font-family="var(--mono)" font-size="11.5" font-weight="600">PA-BDYLOT ❄</text>
              <rect x="116" y="18" width="256" height="11" rx="5.5" fill="#eef0f5"/>
              <rect x="116" y="18" width="244" height="11" rx="5.5" fill="#efb0b8"/>
              <rect x="116" y="18" width="116" height="11" rx="5.5" fill="#b01f2c"/>
              <text x="386" y="28" fill="var(--ink)" font-family="var(--mono)" font-size="11" font-weight="600">92.0L</text>
              <text x="444" y="28" fill="#b4690e" font-family="var(--mono)" font-size="11">43.5L</text>
              <text x="502" y="28" fill="#c62d3a" font-family="var(--mono)" font-size="11" font-weight="700">308d</text>
              <line x1="170" y1="31" x2="170" y2="50" stroke="#b01f2c"/>
              <text x="170" y="63" text-anchor="middle" fill="#b01f2c" font-family="var(--font)" font-size="10" font-weight="600">Dark red = Slow+Non share</text>
              <line x1="304" y1="31" x2="304" y2="50" stroke="#c62d3a"/>
              <text x="328" y="63" text-anchor="middle" fill="#c62d3a" font-family="var(--font)" font-size="10" font-weight="600">Pink = DOH &gt; 60d (Blue = ≤60d)</text>
            </svg>
          </div>
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Badge Legend</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">❄ Seasonal<small>Fwd calendar depletion</small></div>
              <div class="mbl-vg-node is-info">Blue Track<small>DOH ≤ 60d</small></div>
              <div class="mbl-vg-node is-bad">Pink Track<small>DOH &gt; 60d or ∞</small></div>
            </div>
          </div>`,
      },
      dohBands: {
        title: 'DOH Cover Bands — Formula Visual',
        html: `
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Non-Seasonal SKU Formula</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">Unrestricted KL<small>Active depot stock</small></div>
              <span class="mbl-vg-op">÷</span>
              <div class="mbl-vg-node">3M Primary Rate*<small>JASH ÷ ${esc(sc.jash_share_pct ?? '15.1')}%</small></div>
              <span class="mbl-vg-op">× 30 =</span>
              <div class="mbl-vg-node is-warn">DOH Days<small>Cover horizon</small></div>
            </div>
          </div>
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Seasonal Brand Formula (e.g. ${esc(honey?.brand || 'SAF_HONEY')})</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">Dec–Aug Off-Peak<small>Minimal drain</small></div>
              <span class="mbl-vg-op">→</span>
              <div class="mbl-vg-node">Next Sep–Nov Peak<small>Calendar depletion</small></div>
              <span class="mbl-vg-op">=</span>
              <div class="mbl-vg-node is-bad">${fmtDoh(honey?.forward_doh)}<small>vs ${fmtDoh(honey?.trailing3_doh)} naive 3M</small></div>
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
        title: 'Seasonal DOH Validation — 3 Methods Visual',
        html: `
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">${esc(honey?.brand || 'SAF_HONEY')} · ${fmtKl(honey?.unrest_kl || 11.0)} Unrestricted</div>
            <svg viewBox="0 0 560 96" class="mbl-vg-svg">
              <text x="6" y="21" fill="var(--ink2)" font-family="var(--font)" font-size="11" font-weight="600">Trailing 3M (Sep–Nov)</text>
              <rect x="164" y="9" width="32" height="16" rx="4" fill="#94a3b8"/>
              <text x="204" y="21" fill="#c62d3a" font-family="var(--mono)" font-size="11" font-weight="700">${fmtDoh(honey?.trailing3_doh)} ❌ Peak loading bias</text>
              <text x="6" y="53" fill="var(--ink2)" font-family="var(--font)" font-size="11" font-weight="600">Flat 12M Annual Avg</text>
              <rect x="164" y="41" width="110" height="16" rx="4" fill="#d97706"/>
              <text x="282" y="53" fill="#b4690e" font-family="var(--mono)" font-size="11" font-weight="700">${fmtDoh(honey?.annual12_doh)} ⚠️ Assumes summer sales</text>
              <text x="6" y="85" fill="var(--ink)" font-family="var(--font)" font-size="11" font-weight="700">Fwd Seasonal Depletion</text>
              <rect x="164" y="73" width="308" height="16" rx="4" fill="#c62d3a"/>
              <text x="480" y="85" fill="#15803d" font-family="var(--mono)" font-size="11" font-weight="700">${fmtDoh(honey?.forward_doh)} ✅</text>
            </svg>
          </div>
          <div class="mbl-vg-box">
            <div class="mbl-vg-k">Detection Guardrail (No False Positives on OVD Launches)</div>
            <div class="mbl-vg-flow">
              <div class="mbl-vg-node">≥2 Calendar Years<small>Active in both years</small></div>
              <span class="mbl-vg-op">+</span>
              <div class="mbl-vg-node">Top 3M ≥ 75%<small>In BOTH years</small></div>
              <span class="mbl-vg-op">=</span>
              <div class="mbl-vg-node is-ok">❄ True Seasonal<small>Ignores new OVD codes</small></div>
            </div>
          </div>`,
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

  /* ---------- Empty State (distributor-only runs) ---------- */
  function renderEmpty(container, title) {
    container.html = `
      <div class="ov-prep mbl-empty">
        <h2>${esc(title)} · No MBL ZFSNE uploaded</h2>
        <p>Upload SAP ZFSNE (all-depot FG) — and optionally Mode_Pri primary sales — in <b>Monthly upload</b> under <i>Company depot FG (Optional)</i> to analyze company stock alongside Distributor FSNE.</p>
        <div class="ov-prep-actions">
          <button type="button" class="btn primary" data-mbl-go-upload>Open Monthly upload</button>
        </div>
      </div>`;
    const btn = container.querySelector('[data-mbl-go-upload]');
    if (btn) btn.onclick = () => $('[data-view="onboarding"]')?.click();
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
    if (heroMode === 'age') {
      const bands = (data.age_bands || []).filter(b => b.bdt > 0 || b.band !== 'Undated');
      const mx = Math.max(1, ...bands.map(b => b.bdt));
      const slot = pw / Math.max(1, bands.length);
      const bw = Math.min(54, slot * 0.62);
      return `<svg viewBox="0 0 ${W} ${H}" aria-label="Active stock by elapsed age since MFG">
        ${bands.map((b, i) => {
          const x = L + i * slot + (slot - bw) / 2;
          const bh = Math.max(3, (b.bdt / mx) * ph);
          const y = T + ph - bh;
          const fill = AGE_COLOR[b.band] || '#93c5fd';
          return `<g class="mbl-bar-hit" data-mbl-drill-age="${esc(b.band)}" tabindex="0" role="button" aria-label="${esc(b.band)}: ${fmtBdtVal(b.bdt)} ${bdtUnit()}, ${fmtKl(b.kl)}">
            <rect x="${x.toFixed(1)}" y="${T}" width="${bw.toFixed(1)}" height="${ph}" fill="transparent"/>
            <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="4" fill="${fill}"/>
            <text x="${(x + bw / 2).toFixed(1)}" y="${Math.max(11, y - 4).toFixed(1)}" text-anchor="middle" fill="#fff" font-family="var(--mono)" font-size="10" font-weight="600">${fmtLac(b.bdt)}</text>
            <text x="${(x + bw / 2).toFixed(1)}" y="${H - 12}" text-anchor="middle" fill="rgba(255,255,255,.85)" font-family="var(--mono)" font-size="10">${esc(b.band)}</text>
            <text x="${(x + bw / 2).toFixed(1)}" y="${H - 1}" text-anchor="middle" fill="#93c5fd" font-family="var(--mono)" font-size="9">${fmtKl(b.kl).replace(' KL', 'k')}</text>
          </g>`;
        }).join('')}
      </svg>`;
    }
    const days = data.cliff?.days || [];
    if (!days.length) {
      return `<svg viewBox="0 0 ${W} ${H}"><text x="${W / 2}" y="${H / 2}" text-anchor="middle" fill="rgba(255,255,255,.7)" font-size="12">No stock crosses 300d gate in next 90 days</text></svg>`;
    }
    const mx = Math.max(1, ...days.map(d => d.bdt));
    const peakDay = data.cliff.peak_day;
    return `<svg viewBox="0 0 ${W} ${H}" aria-label="90-day 300d GT-gate cliff">
      <line x1="${L}" y1="${T + ph}" x2="${W - R}" y2="${T + ph}" stroke="rgba(255,255,255,.2)"/>
      ${[0, 30, 60, 90].map(d => {
        const x = L + (d / 90) * pw;
        return `<text x="${x.toFixed(1)}" y="${H - 6}" text-anchor="middle" fill="rgba(255,255,255,.6)" font-family="var(--mono)" font-size="9.5">D+${d}</text>`;
      }).join('')}
      ${days.map(d => {
        const x = L + (d.day / 90) * (pw - 10);
        const bh = Math.max(4, (d.bdt / mx) * ph);
        const y = T + ph - bh;
        const isPeak = d.day === peakDay;
        return `<g class="mbl-bar-hit" data-mbl-drill-cliff="1" tabindex="0" role="button" aria-label="${esc(d.date)}: ${fmtBdtVal(d.bdt)} ${bdtUnit()}">
          <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${isPeak ? 12 : 7}" height="${bh.toFixed(1)}" rx="2.5" fill="${isPeak ? '#fb7185' : '#fbbf24'}"/>
          ${isPeak ? `<text x="${Math.min(W - 68, Math.max(72, x)).toFixed(1)}" y="${Math.max(12, y - 5).toFixed(1)}" text-anchor="middle" fill="#fecdd3" font-family="var(--mono)" font-size="10" font-weight="700">${esc(d.date)} · ${fmtBdtVal(d.bdt)} ${bdtUnit()}</text>` : ''}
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
    const brands = (data.brands || []).slice(0, 7);
    const maxBrandBdt = Math.max(1, ...brands.map(b => b.bdt));
    const dohBands = data.doh_bands || [];
    const maxDohBdt = Math.max(1, ...dohBands.map(b => b.bdt));
    const over60Pct = sc.unrest_bdt > 0 ? ((sc.over_60d_bdt / sc.unrest_bdt) * 100).toFixed(1) : '0.0';
    const topSeasonal = (data.seasonal || [])[0];

    root.html = `
      <section class="ov-hero mbl-hero">
        <div class="ov-hero-l">
          <div class="mbl-k-row">
            <span class="ov-k">MBL Active Depot FG · ${esc(data.as_of)} (Unrestricted + GIT · 0 Blocked)</span>
            ${qBtn('hero', 'Active depot stock')}
          </div>
          <div class="ov-vr">
            <div class="mbl-v-stack" data-mbl-drill-all="1" tabindex="0" role="button" title="Click to open all active batches in FSNE spreadsheet">
              <div class="ov-v">${fmtBdtVal(sc.total_bdt)}<span>${bdtUnit()} BDT</span></div>
              <div class="mbl-hero-kl">${fmtKl(sc.total_kl)} · ${f(sc.slices)} active slices · ${f(sc.skus)} SKUs</div>
            </div>
            <div class="ov-ch">
              <span class="ov-chip flat">Unrest ${fmtBdtVal(sc.unrest_bdt)} ${bdtUnit()} · ${fmtKl(sc.unrest_kl)}</span>
              <span class="ov-chip warn" data-mbl-drill-preset="undated" style="cursor:pointer" title="Filter undated GIT batches">GIT ${fmtBdtVal(sc.git_bdt)} ${bdtUnit()} · ${fmtKl(sc.git_kl)}${sc.undated_git_slices ? ` (${sc.undated_git_slices} undated)` : ''}</span>
            </div>
          </div>
          <div class="ov-ms mbl-dep-ms">
            <div class="ov-m h"><span>Depot</span><b>Value (${bdtUnit()})</b><em>Qty (KL)</em><b>Slow+Non</b><em>Slices</em></div>
            ${depots.map(d => `
              <div class="ov-m mbl-dep-row" data-mbl-drill-depot="${esc(d.code)}" tabindex="0" role="button" title="Filter spreadsheet to depot ${esc(d.code)}">
                <span class="ov-ml">${esc(d.code)}</span>
                <b>${fmtBdtVal(d.bdt)}</b>
                <em>${fmtKl(d.kl).replace(' KL', '')}</em>
                <b style="color:${d.slow_non_bdt > 0 ? '#fde68a' : '#fff'}">${fmtLac(d.slow_non_bdt)}</b>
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
            <span class="mbl-hero-sub">${heroMode === 'cliff' && cliff.peak_date ? `Peak ${esc(cliff.peak_date)}: ${fmtBdtVal(cliff.peak_bdt)} ${bdtUnit()}` : `${fmtBdtVal(cliff.total_90d_bdt)} ${bdtUnit()} hits ≤300d in 90d`}</span>
          </div>
          <div class="ov-plot">${renderHeroSvg(data)}</div>
        </div>
      </section>

      <div class="ov-rsl mbl-fsne-deck">
        ${fsne.map(c => {
          const col = FSNE_COLOR[c.name] || '#64748b';
          const chipCls = c.name === 'Fresh' ? 'good' : c.name === 'Slow Moving' ? 'warn' : c.bdt > 0 ? 'bad' : 'flat';
          return `<section class="ov-card ov-rc mbl-fsne-card" data-mbl-drill-fsne="${esc(c.name)}" tabindex="0" role="button" title="Click to inspect ${esc(c.name)} batches in spreadsheet">
            <div class="ov-rc-h">
              <span class="ov-rc-n"><i style="background:${col}"></i>${esc(c.name)}</span>
              <span class="ov-chip ${chipCls}">${c.pct_bdt}%</span>
              ${qBtn('fsne', c.name + ' card')}
            </div>
            <div class="mbl-big-val">${fmtBdtVal(c.bdt)}<span>${bdtUnit()} BDT</span></div>
            <div class="mbl-sub-kl">${fmtKl(c.kl)} <small>· ${f(c.slices)} slices · ${esc(c.rule)}</small></div>
            <div class="mbl-mini-bar"><i style="width:${Math.max(c.bdt > 0 ? 4 : 0, Math.min(100, c.pct_bdt))}%;background:${col}"></i></div>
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
            <div class="ov-bd-r h mbl-bd-r"><span>Brand</span><span>Slow+Non share · Value</span><span>Value</span><span>Slow+N</span><span>DOH</span></div>
            ${brands.map(b => {
              const wTot = Math.max(4, (b.bdt / maxBrandBdt) * 100);
              const wSn = b.bdt > 0 ? Math.min(100, (b.slow_non_bdt / b.bdt) * 100) : 0;
              const hi = b.doh == null || b.doh > 60;
              return `<div class="ov-bd-r mbl-bd-r" data-mbl-drill-brand="${esc(b.brand)}" tabindex="0" role="button" title="${esc(b.brand)}: ${fmtBdtVal(b.bdt)} ${bdtUnit()} · ${fmtKl(b.kl)} · DOH ${fmtDoh(b.doh)} (${esc(b.doh_method)})">
                <span class="ov-bd-name">${esc(b.brand)}${b.seasonal ? ' ❄' : ''}</span>
                <span class="ov-bd-track mbl-bd-track"><i class="mbl-act${hi ? ' hi' : ''}" style="width:${wTot.toFixed(1)}%"></i><i class="mbl-urg" style="width:${((wTot * wSn) / 100).toFixed(1)}%"></i></span>
                <span class="ov-bd-amount">${fmtLac(b.bdt)}</span>
                <span class="mbl-bd-sn">${b.slow_non_bdt > 0 ? fmtLac(b.slow_non_bdt) : '–'}</span>
                <span class="mbl-bd-doh" style="color:${hi ? 'var(--bad)' : 'var(--ok)'}">${fmtDoh(b.doh)}</span>
              </div>`;
            }).join('')}
          </div>
          <div class="ov-bd-legend">
            <span><i style="background:#b01f2c"></i>Slow+Non share</span>
            <span><i style="background:#efb0b8"></i>DOH &gt; 60d / ∞</span>
            <span><i style="background:#93c5fd"></i>DOH ≤ 60d</span>
            <span>❄ Fwd seasonal</span>
          </div>
        </section>

        <section class="ov-card ov-pl-card">
          <div class="ov-card-h">
            <b>Unrestricted DOH Cover</b>
            ${qBtn('dohBands', 'DOH cover bands')}
            <span class="ov-meta">${fmtBdtVal(sc.over_60d_bdt)} ${bdtUnit()} (${over60Pct}%) &gt;60d/∞</span>
          </div>
          <div class="ov-pls">
            <div class="ov-pl h mbl-doh-r"><span>DOH Band</span><b>Value</b><span>Share</span><b>KL</b><b>%</b></div>
            <div class="ov-pl-list">
            ${dohBands.map(d => {
              const col = DOH_COLOR[d.band] || '#64748b';
              const w = Math.max(d.bdt > 0 ? 3 : 0, (d.bdt / maxDohBdt) * 100);
              return `<div class="ov-pl mbl-doh-r" data-mbl-drill-doh="${esc(d.band)}" tabindex="0" role="button" title="Filter spreadsheet to DOH band ${esc(d.band)}">
                <span class="ov-pl-nm"><i style="background:${col}"></i>${esc(d.band)}</span>
                <b>${fmtLac(d.bdt)}</b>
                <span class="ov-pl-bar"><u style="background:#eef0f5"><s style="width:${w.toFixed(1)}%;background:${col}"></s></u></span>
                <b class="av">${Number(d.kl).toFixed(0)}</b>
                <b class="av">${d.pct_bdt}%</b>
              </div>`;
            }).join('')}
            </div>
          </div>
          <div class="ov-pl-foot">${sc.primary_available ? `Proxy rate from JASH (${sc.jash_share_pct}% national · ${sc.primary_complete_months}M complete) + Forward Seasonal depletion.` : 'Upload Mode_Pri primary sales to compute DOH cover.'}</div>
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
              <b>Seasonal DOH Check ❄</b>
              ${qBtn('seasonal', 'Seasonal DOH validation')}
              <span class="ov-meta">${(data.seasonal || []).length} brands →</span>
            </div>
            ${topSeasonal ? `
              <div class="mbl-seas-mini">
                ${(data.seasonal || []).slice(0, 3).map(s => `
                  <div class="mbl-seas-mini-r">
                    <b>${esc(s.brand)}</b>
                    <span class="mono" style="color:var(--ink3)">${fmtLac(s.unrest_bdt)} · ${fmtKl(s.unrest_kl)}</span>
                    <span class="mono"><s style="color:var(--ink3)">${fmtDoh(s.trailing3_doh)}</s> → <b style="color:var(--bad)">${fmtDoh(s.forward_doh)}</b></span>
                  </div>`).join('')}
              </div>` : `<div class="ov-bd-empty">Upload Mode_Pri (≥24M) for seasonal check</div>`}
          </section>
        </div>
      </div>

      <p class="classification-note">Active MBL scope strictly excludes Blocked stock (${f(sc.blocked_excluded_rows)} blocked rows omitted). SAP Value BDT is factory/depot cost — compare against Distributor FSNE in KL only.</p>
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
    {key: 'sku', label: 'SKU'},
    {key: 'fsne', label: 'F-S-N-E'},
    {key: 'age_band', label: 'Age'},
    {key: 'doh_band', label: 'DOH'},
    {key: 'bucket', label: 'Bucket'},
  ];

  const AGE_COLS = [
    {k: 'depot', h: 'Depot', cls: 'name mono', r: r => esc(r.depot)},
    {k: 'brand', h: 'Brand', r: r => esc(r.brand) + (r.seasonal ? ' ❄' : '')},
    {k: 'sku', h: 'Material', cls: 'dim', r: r => `<span class="mono">${esc(r.sku)}</span> · ${esc(r.desc)}`},
    {k: 'batch', h: 'Batch', cls: 'mono', r: r => esc(r.batch || '–')},
    {k: 'bucket', h: 'Bucket', r: r => `<span class="mbl-tag ${r.bucket === 'GIT' ? 'is-info' : 'is-slate'}">${esc(r.bucket)}</span>`},
    {k: 'mfg', h: 'MFG', cls: 'mono dim', r: r => esc(r.mfg || '–')},
    {k: 'sled', h: 'SLED', cls: 'mono dim', r: r => r.undated ? '<span class="badc">Undated</span>' : esc(r.sled)},
    {k: 'elapsed_pct', h: 'Elapsed %', num: 1, r: r => r.elapsed_pct == null ? '–' : `<span class="mbl-elbar"><i style="width:${Math.min(100, r.elapsed_pct)}%;background:${FSNE_COLOR[r.fsne] || '#64748b'}"></i></span>${r.elapsed_pct.toFixed(0)}%`},
    {k: 'fsne', h: 'Elapsed F-S-N-E', r: r => `<span class="mbl-tag" style="background:color-mix(in srgb,${FSNE_COLOR[r.fsne] || '#64748b'} 14%,white);color:${FSNE_COLOR[r.fsne] || '#64748b'}">${esc(r.fsne)}</span>`},
    {k: 'rsl_days', h: 'RSL (d)', num: 1, r: r => r.rsl_days == null ? '–' : `<span class="${r.rsl_days <= 300 ? 'badc' : ''}">${f(r.rsl_days)}</span>`},
    {k: 'doh', h: 'DOH (d)', num: 1, r: r => r.doh == null ? '<span class="badc">∞</span>' : `<span class="${r.doh > 60 ? 'badc' : ''}" title="${esc(r.doh_method)}">${f(r.doh, 0)}${r.seasonal ? '❄' : ''}</span>`},
    {k: 'bdt', h: 'Value (Cr BDT)', num: 1, r: r => fmtBdtVal(r.bdt)},
    {k: 'kl', h: 'Qty (KL)', num: 1, r: r => fmtKl3(r.kl)},
  ];

  function agePresetRows() {
    const all = cfg().rows || [];
    if (agePreset === 'slow_non') return all.filter(r => r.fsne === 'Slow Moving' || r.fsne === 'Non Moving' || r.fsne === 'Expired');
    if (agePreset === 'doh60') return all.filter(r => r.bucket === 'Unrestricted' && (r.doh == null || r.doh > 60));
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
    const doh60 = filtered.filter(r => r.bucket === 'Unrestricted' && (r.doh == null || r.doh > 60));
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
        <div class="v">${fmtBdtVal(bdt)}<i>${bdtUnit()} BDT</i></div>
        <div class="d mbl-stat-kl">${fmtKl(kl)} · <span>${sub}</span></div>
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

  /* ---------- VIEW 3: mbl-seasonal-doh (21M Curve + Method Comparison + Native .sheet + Quick Filter) ---------- */
  const SEAS_DIMS = [
    {key: 'depot', label: 'Depot'},
    {key: 'brand', label: 'Brand'},
    {key: 'sku', label: 'SKU'},
    {key: 'fsne', label: 'F-S-N-E'},
    {key: 'bucket', label: 'Bucket'},
  ];

  function seasonalBatchRows() {
    const seasonalSet = new Set((cfg().seasonal || []).map(s => s.brand));
    return (cfg().rows || []).filter(r => seasonalSet.has(r.brand) && (!seasBrand || r.brand === seasBrand));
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
        ['sku', r.sku],
        ['fsne', r.fsne],
        ['bucket', r.bucket],
      ],
      colDim: c => ({depot: 'depot', brand: 'brand', sku: 'sku', bucket: 'bucket', fsne: 'fsne'}[AGE_COLS[c]?.k]),
      noun: 'seasonal batches',
      vocabKey: () => seasBrand + '|' + (cfg().rows?.length || 0),
    });
  }

  function renderSeasonalChart(brandObj) {
    const curve = brandObj.curve || [];
    const W = 760, H = 190, L = 40, R = 16, T = 22, B = 32;
    const pw = W - L - R, ph = H - T - B;
    const mx = Math.max(0.1, ...curve.map(p => p.kl));
    const slot = pw / Math.max(1, curve.length);
    const bw = Math.max(8, slot * 0.66);
    return `<svg viewBox="0 0 ${W} ${H}" class="mbl-seas-svg" aria-label="${esc(brandObj.brand)} monthly JASH primary sales KL">
      ${[0, 0.5, 1].map(fr => {
        const y = T + ph * (1 - fr);
        return `<line x1="${L}" x2="${W - R}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}" stroke="var(--line)" stroke-dasharray="3 3"/>
          <text x="${L - 6}" y="${(y + 3.5).toFixed(1)}" text-anchor="end" fill="var(--ink3)" font-family="var(--mono)" font-size="9.5">${(mx * fr).toFixed(1)}</text>`;
      }).join('')}
      ${curve.map((p, i) => {
        const x = L + i * slot + (slot - bw) / 2;
        const bh = Math.max(p.kl > 0 ? 2 : 0, (p.kl / mx) * ph);
        const y = T + ph - bh;
        const peak = p.kl >= mx * 0.35;
        return `<g>
          <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="3" fill="${peak ? '#c62d3a' : '#94a3b8'}"><title>${esc(p.label)}: ${p.kl.toFixed(2)} KL (JASH)</title></rect>
          ${peak ? `<text x="${(x + bw / 2).toFixed(1)}" y="${Math.max(12, y - 4).toFixed(1)}" text-anchor="middle" fill="#c62d3a" font-family="var(--mono)" font-size="9" font-weight="600">${p.kl.toFixed(1)}</text>` : ''}
          ${i % 2 === 0 || i === curve.length - 1 ? `<text x="${(x + bw / 2).toFixed(1)}" y="${H - 12}" text-anchor="middle" fill="var(--ink3)" font-family="var(--mono)" font-size="9">${esc(p.label)}</text>` : ''}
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
      renderEmpty(emptyEl, 'mbl-seasonal-doh');
      return;
    }
    emptyEl.hidden = true;
    bodyEl.hidden = false;
    ensureSeasonalSetup();
    ui.ensureQuick('#mblSeasT');

    const list = cfg().seasonal || [];
    if (!seasBrand || !list.some(s => s.brand === seasBrand)) seasBrand = list[0].brand;
    const cur = list.find(s => s.brand === seasBrand) || list[0];
    const sc = cfg().scope;

    $('#mblSeasCards').html = list.map(s => `
      <button type="button" class="mbl-seas-pick${s.brand === cur.brand ? ' on' : ''}" data-mbl-sbrand="${esc(s.brand)}">
        <div class="mbl-seas-pick-h"><b>${esc(s.brand)} ❄</b><span class="ov-chip bad">${fmtDoh(s.forward_doh)} Fwd</span></div>
        <div class="mbl-big-val">${fmtBdtVal(s.unrest_bdt)}<span>${bdtUnit()} BDT</span></div>
        <div class="mbl-sub-kl">${fmtKl(s.unrest_kl)} <small>· Trail 3M: <s>${fmtDoh(s.trailing3_doh)}</s> · 12M: ${fmtDoh(s.annual12_doh)}</small></div>
      </button>`).join('');

    $$('[data-mbl-sbrand]', $('#mblSeasCards')).forEach(btn => {
      btn.onclick = () => {
        seasBrand = btn.dataset.mblSbrand;
        seasPg = 0;
        drawSeasonal();
      };
    });

    const mxD = Math.max(1, cur.trailing3_doh || 0, cur.annual12_doh || 0, cur.forward_doh || 0);
    $('#mblSeasViz').html = `
      <div class="mbl-seas-left">
        <div class="ov-card-h">
          <b>${esc(cur.brand)} · ${sc.primary_complete_months}M Monthly Primary Curve (JASH KL)</b>
          ${qBtn('seasonal', 'Seasonal DOH validation')}
          <span class="ov-meta">Top 3M = ${cur.top3_share}% of annual</span>
        </div>
        ${renderSeasonalChart(cur)}
      </div>
      <div class="mbl-seas-right">
        <div class="ov-card-h"><b>DOH Method Comparison</b><span class="ov-meta">Unrestricted ${fmtKl(cur.unrest_kl)}</span></div>
        <div class="mbl-cmp-list">
          <div class="mbl-cmp-row"><span>Trailing 3M (Peak bias ❌)</span><b>${fmtDoh(cur.trailing3_doh)}</b><div class="mbl-cmp-bar"><i style="width:${((cur.trailing3_doh || 0) / mxD * 100).toFixed(1)}%;background:#94a3b8"></i></div></div>
          <div class="mbl-cmp-row"><span>Flat 12M Avg (Off-peak bias ⚠️)</span><b>${fmtDoh(cur.annual12_doh)}</b><div class="mbl-cmp-bar"><i style="width:${((cur.annual12_doh || 0) / mxD * 100).toFixed(1)}%;background:#d97706"></i></div></div>
          <div class="mbl-cmp-row is-rec"><span>Forward Seasonal Depletion ✅</span><b>${fmtDoh(cur.forward_doh)}</b><div class="mbl-cmp-bar"><i style="width:${((cur.forward_doh || 0) / mxD * 100).toFixed(1)}%;background:#c62d3a"></i></div></div>
        </div>
        <div class="mbl-data-ask">
          <b>Data Disclosure:</b> Scaled from JASH (${sc.jash_share_pct}% of national) over ${sc.primary_complete_months} complete months. Provide <b>24–36M all-depot Parent Primary</b> to upgrade from proxy to exact depot-level seasonal DOH.
        </div>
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
    const cols = ['depot', 'brand', 'sku', 'desc', 'batch', 'bucket', 'mfg', 'sled', 'elapsed_m', 'elapsed_pct', 'fsne', 'rsl_days', 'doh', 'doh_method', 'doh_band', 'bdt', 'kl'];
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

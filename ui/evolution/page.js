/* Inventory evolution page: lens, unit and spacing controls around the reference Sankey renderer (refchart.js).
 * Loaded on first visit by ui/template.html. Payloads come from api/evolution (src/evolution.py):
 * a small graph first, then the per-lineage lists that make hover and lock tracing exact. */
(function (root) {
  'use strict';
  const FSNE = root.FSNE || (root.FSNE = {});
  const $ = (selector) => document.querySelector(selector);
  const RSL_ORDER = ['>10M', '6M–10M', '3M–6M', '<3M', 'Unknown'];
  const GAP = { min: 160, max: 420, start: 240 };
  const LENSES = [
    { id: 'exposure', key: 'exposure_bdt', short: 'Exposure', measure: 'Exposure', label: 'Exposure — Mitigation Categories', dimension: 'mitigation_category', policy: 'included' },
    { id: 'lnd', key: 'lnd_fc_bdt', short: 'L&D FC', measure: 'L&D FC', label: 'L&D FC — Mitigation Categories', dimension: 'mitigation_category', policy: 'included' },
    { id: 'stock', key: 'total_closing_stock_bdt', short: 'Closing stock', measure: 'Closing stock', label: 'Total Closing Stock — Mitigation Categories', dimension: 'mitigation_category', policy: 'included' },
    { id: 'rsl', key: 'rsl_group_total_closing_stock_bdt', short: 'RSL', measure: 'Closing stock', label: 'RSL Group — Total Closing Stock', dimension: 'rsl_group', policy: 'included' },
    { id: 'cohort', key: 'over_10m_exposure_cohort_bdt', short: '>10M cohort', measure: 'Exposure', label: 'Exposure Originating in >10M Cohort', dimension: 'mitigation_category', policy: 'excluded' },
  ];
  const FILTER_LABELS = { brand: 'Brand', parent: 'Parent SKU', town: 'Town', material: 'Material', rsl: 'RSL', category: 'Category', mitigation: 'Mitigation status' };
  const state = { lens: 'exposure', unit: 'bdt', hide10: false, gap: GAP.start, asOf: null, bdtScale: 'cr' };
  const cache = new Map();
  const filters = { town: [], parent: [], material: [], brand: [], rsl: [], category: [], mitigation: [] };
  let reportScope = {}, filterSeq = 0, materialLabels = {};
  const filterCatalogs = new Map();
  const filterDropdowns = new Map();
  let quick = null, quickCatalog = {}, quickRules = {};
  const DATASETS = { default_metric: LENSES[0].key, metric_options: LENSES.map((l) => ({ key: l.key, label: l.label, measure: l.measure, category_dimension: l.dimension, included_good_stock_policy: l.policy })), metrics: {} };
  let env = null, ctrl = null, mounted = false, seq = 0, lockSeq = 0, pendingLockId = null, current = null, observer = null, lastWidth = 0, drill = null;

  const host = {
    svg: null, tooltip: null, menu: null, legend: null, scroller: null,
    layoutHeight: 760, cropHeight: true, minHeight: 420,
    unit: { div: 1e7, label: 'Cr' }, pctOnly: false, includeOver10: true, spacing: GAP.start,
    onLock: () => syncSelection(),
    openSelection: (datum) => openSelection(datum),
    openData: (datum) => showData(datum),
    detailsReady: () => (current ? loadDetails(current) : Promise.resolve()),
    fillLineage: (records) => { if (current) current.fill(records); },
    lineageRows: (record, kind) => (current ? current.lineageRows(record, kind) : []),
  };

  /* ---------- data ---------- */
  const lensById = (id) => LENSES.find((l) => l.id === id);
  const activeLens = () => {
    const base = lensById(state.lens);
    if (!drill) return base;
    const rsl = drill.dimension === 'rsl_group';
    return { ...base, key: `selected_${rsl ? 'rsl' : 'category'}_${base.key}`, dimension: drill.dimension,
      label: `${base.measure} — Selected ${rsl ? 'RSL' : 'category'} evolution` };
  };
  const displayUnit = payload => state.unit === 'kl' ? { div: payload.unit_div, label: payload.unit_label }
    : { div: state.bdtScale === 'lac' ? 1e5 : 1e7, label: state.bdtScale === 'lac' ? 'Lac BDT' : 'Cr BDT' };
  const refHeight = () => Math.max(760, Math.floor(Math.min(innerHeight * 0.84, 920) * 64) / 64);
  const clampGap = (v) => Math.max(GAP.min, Math.min(GAP.max, Math.round(+v || GAP.start)));

  async function getJson(path) {
    const response = await fetch(env.api(path), { cache: 'no-cache' });
    if (!response.ok) {
      let message = 'Request failed';
      try { message = (await response.json()).error || message; } catch { /* keep the generic message */ }
      throw new Error(message);
    }
    return response.json();
  }

  function entryFor(lens, unit) {
    const query = filterQuery() + (drill ? '&path=' + encodeURIComponent(JSON.stringify(drill.path)) : '');
    const route = lens.id + (drill ? '/selection' : '');
    const key = route + '|' + unit + '|' + query;
    if (cache.has(key)) return cache.get(key);
    const entry = { key, lens, unit, detailPath: `evolution/${route}/detail?unit=${unit}${query}`, payload: null, detail: null, detailsPromise: null, main: null };
    entry.main = getJson(`evolution/${route}?unit=${unit}${query}`).then((payload) => { entry.payload = payload; return payload; });
    entry.main.catch(() => cache.delete(key));
    loadDetails(entry).catch(() => {});
    entry.fill = (records) => fillRecords(entry, records);
    entry.lineageRows = (record, kind) => lineageRows(entry, record, kind);
    if (cache.size >= 16) cache.delete(cache.keys().next().value);
    cache.set(key, entry);
    return entry;
  }

  function loadDetails(entry) {
    if (entry.detail) return Promise.resolve(entry);
    if (!entry.detailsPromise) {
      const pending = entry.main.then(() => getJson(entry.detailPath)).then(detail => attach(entry, detail));
      entry.detailsPromise = pending;
      pending.catch(() => {
        if (entry.detailsPromise === pending) entry.detailsPromise = null;
      });
    }
    return entry.detailsPromise;
  }

  /* the detail payload holds [lineage ids, values] per link and transition id; the chart wants [id, value] pairs */
  function attach(entry, detail) {
    entry.detail = detail;
    const pairs = (ids, values) => ids.map((id, i) => [id, values[i]]);
    ['links', 'transitions'].forEach((name) => entry.payload[name].forEach((record) => {
      const row = detail[name][record.id];
      record.lineage_values = row ? pairs(row[0], row[1]) : [];
    }));
    return entry;
  }

  function fillRecords(entry, records) {
    const byId = new Map([...entry.payload.links, ...entry.payload.transitions].map((r) => [r.id, r]));
    (records || []).forEach((record) => {
      const source = byId.get(record.id);
      if (source && !(record.lineage_values && record.lineage_values.length)) record.lineage_values = source.lineage_values;
    });
  }

  function lineageRows(entry, record, kind) {
    const cacheKey = '_rows_' + kind;
    if (record[cacheKey]) return record[cacheKey];
    const detail = entry.detail;
    const rows = [];
    if (detail) {
      const { brand, rsl, exp, snapshots } = detail.lineages;
      const target = typeof record.target === 'object' ? record.target.id : record.target;
      const source = typeof record.source === 'object' ? record.source.id : record.source;
      const endpoint = (target?.startsWith('outcome:') ? source : target) || record.id;
      const month = endpoint?.match(/:M(\d+)/)?.[1] || record.month_key?.slice(1);
      const category = endpoint?.match(/^category:M\d+:(.+)$/)?.[1] || '*';
      (record.lineage_values || []).forEach(([id, value]) => {
        const fact = snapshots?.['M' + month]?.[id];
        if (kind === 'brand') { rows.push([id, detail.brands[brand[id]], value]); return; }
        const mixes = fact?.[2]?.[category] || fact?.[2]?.['*'] || [[fact ? fact[0] : rsl[id], 1, fact ? fact[1] : exp[id]]];
        mixes.forEach(([group, weight, exposure]) => {
          const amount = value * weight;
          if (kind === 'rsl') rows.push([id, RSL_ORDER[group] || 'Unknown', amount]);
          else {
            rows.push([id, 'Exposure', amount * exposure]);
            rows.push([id, 'Non-exposure closing stock', amount * (1 - exposure)]);
          }
        });
      });
    }
    record[cacheKey] = rows;
    return rows;
  }

  /* ---------- dropdown filters ---------- */
  function effectiveFilters(values = filters) {
    return state.lens === 'cohort' ? { ...values, rsl: [] } : values;
  }

  function filterQuery(values = effectiveFilters()) {
    const params = new URLSearchParams();
    Object.entries(values).forEach(([key, selected]) => selected.forEach(value => params.append(key, value)));
    if (state.asOf) params.set('as_of', state.asOf);
    return params.size ? '&' + params.toString() : '';
  }

  function filterLabel(key, value) {
    if (value === '') return '(Blanks)';
    if (key === 'material') return materialLabels[value] || value;
    if (key === 'parent') return env.parents?.[value] || value;
    return value;
  }

  function updateFilterLabels() {
    const cohort = state.lens === 'cohort';
    filterDropdowns.forEach((dropdown, key) => {
      dropdown.refresh();
      const disabled = cohort && key === 'rsl';
      if (disabled) dropdown.close();
      dropdown.button.disabled = disabled;
      dropdown.button.dataset.scoped = String(!disabled && Boolean(reportScope[key]?.length));
      if (disabled) {
        dropdown.button.dataset.active = 'false';
        dropdown.summary.textContent = 'All (cohort)';
        dropdown.button.title = 'RSL filter is not used on >10M cohort — this tab follows batches that originated in >10M as they age across RSL groups';
        dropdown.button.setAttribute('aria-label', 'RSL: Not used on >10M cohort');
      }
    });
    $('#evFilterClear').hidden = !Object.entries(filters).some(([key, values]) => !(cohort && key === 'rsl') && JSON.stringify(values) !== JSON.stringify(reportScope[key] || []));
    quick?.refresh();
  }

  function mountFilters() {
    const container = $('#evFilters');
    const dimensions = [
      { key: 'brand', label: 'Brand' }, { key: 'parent', label: 'Parent SKU' },
      { key: 'town', label: 'Town' }, { key: 'material', label: 'Material' },
      { key: 'rsl', label: 'RSL', hint: 'applied to each monthly snapshot independently (use >10M cohort or right-click a bar to follow stock as it ages)' },
    ];
    container.replaceChildren();
    dimensions.forEach(({ key, label, hint }) => {
      const dropdown = new root.FSNEFilters.Dropdown({
        container, key, label, hint,
        options: () => filterOptions(key),
        selection: () => filters[key].length ? new Set(filters[key]) : null,
        apply: selected => {
          filters[key] = selected === null ? [...(reportScope[key] || [])] : [...selected].sort();
          applyFilters();
        },
      });
      dropdown.button.id = 'evFilter-' + key;
      filterDropdowns.set(key, dropdown);
    });
    const clear = document.createElement('button');
    clear.id = 'evFilterClear';
    clear.className = 'btn ghost';
    clear.type = 'button';
    clear.textContent = 'Clear filters';
    clear.hidden = true;
    clear.onclick = () => {
      Object.keys(filters).forEach(key => { if (state.lens === 'cohort' && key === 'rsl') return; filters[key] = [...(reportScope[key] || [])]; });
      applyFilters();
    };
    container.append(clear);
    const dock = document.createElement('div');
    dock.id = 'evQuickFilter';container.append(dock);
    quick = root.FSNEQuickPane?.attach({
      container: dock, box: 'EV', label: 'This chart', commitLabel: 'Apply filter',
      dimensions: () => dimensions.filter(d => state.lens !== 'cohort' || d.key !== 'rsl')
        .map(d => ({ ...d, aliases: d.key === 'material' ? ['material', 'materials', 'code', 'codes'] : [] })),
      scopeKey: () => env ? env.api('evolution/filters?' + filterQuery(effectiveFilters(reportScope)).slice(1)) + '|' + state.lens : 'detached',
      disabled: () => !env,
      rules: () => Object.fromEntries(dimensions.filter(d => !(state.lens === 'cohort' && d.key === 'rsl') && filters[d.key].length && JSON.stringify(filters[d.key]) !== JSON.stringify(reportScope[d.key] || []))
        .map(({ key }) => {
          const prior = quickRules[key], bounds = reportScope[key] || [];
          const selected = prior && (prior.mode === 'include' ? prior.values : (quickCatalog[key] || []).filter(value => !prior.values.includes(value)))
            .filter(value => !bounds.length || bounds.includes(value)).sort();
          return [key, selected && JSON.stringify(selected) === JSON.stringify(filters[key])
            ? { mode: prior.mode, values: [...prior.values] } : { mode: 'include', values: [...filters[key]] }];
        })),
      control: key => filterDropdowns.get(key)?.button,
      catalog: async () => {
        const catalog = await filterCatalog(effectiveFilters(reportScope), true);
        quickCatalog = catalog;
        return { ...Object.fromEntries(dimensions.map(({ key }) => [key, (catalog[key] || []).map(value => ({ value, label: filterLabel(key, value) }))])), quick: catalog.quick };
      },
      apply: rules => {
        const next = {};
        dimensions.forEach(({ key }) => {
          if (state.lens === 'cohort' && key === 'rsl') return;
          const rule = rules[key], bounds = reportScope[key] || [];
          if (!rule) { next[key] = [...bounds]; return; }
          const chosen = rule.mode === 'include' ? rule.values : (quickCatalog[key] || []).filter(value => !rule.values.includes(value));
          next[key] = chosen.filter(value => !bounds.length || bounds.includes(value)).sort();
          if (!next[key].length) throw new Error('Nothing is left for ' + FILTER_LABELS[key] + ' within this report scope — change the query');
        });
        quickRules = Object.fromEntries(Object.entries(rules).map(([key, rule]) => [key, { mode: rule.mode, values: [...rule.values] }]));
        Object.assign(filters, next);applyFilters();
      },
      message: text => root.__FSNE_UI__?.toast(text),
    });
  }

  async function filterCatalog(context, includeFacts = false) {
    const request = filterSeq;
    const path = 'evolution/filters?' + filterQuery(context).slice(1) + (includeFacts ? '&quick=1' : '');
    const cacheKey = env.api(path);
    if (!filterCatalogs.has(cacheKey)) {
      const pending = getJson(path).catch(error => { filterCatalogs.delete(cacheKey); throw error; });
      filterCatalogs.set(cacheKey, pending);
      if (filterCatalogs.size > 64) filterCatalogs.delete(filterCatalogs.keys().next().value);
    }
    const options = await filterCatalogs.get(cacheKey);
    if (request !== filterSeq) throw new Error('Filter scope changed');
    materialLabels = { ...materialLabels, ...options.material_labels };
    return options;
  }

  async function filterOptions(key) {
    // Keep the clicked report bounds while letting each dropdown expand its own selection.
    const options = await filterCatalog({ ...effectiveFilters(), [key]: reportScope[key] || [] });
    return (options[key] || []).map(value => ({ value, label: filterLabel(key, value) }));
  }

  function loadFilters() {
    ++filterSeq;
    filterDropdowns.forEach(dropdown => dropdown.close());
    updateFilterLabels();
  }

  function applyFilters() {
    updateFilterLabels();
    clearLock();
    loadFilters();
    draw();
  }

  /* ---------- page ---------- */
  function setStatus(markup) {
    env.root.dataset.state = markup ? 'status' : 'chart';
    $('#evStatus').html = markup || '';
  }

  function syncToolbar() {
    document.querySelectorAll('#evLens button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.lens === state.lens)));
    $('#evFilters').hidden = Boolean(drill);
    $('#evLens').hidden = Boolean(drill);
    $('#evDrill').hidden = !drill;
    if (drill) {
      $('#evDrillScope').textContent = drill.trail.join(' → ');
      $('#evDrillScope').title = drill.trail.join(' → ');
      $('#evDrillTitle').textContent = drill.dimension === 'rsl_group' ? 'RSL evolution' : 'Category evolution';
      const parent = drill.parent.scope;
      const dimension = parent.drill?.dimension || lensById(parent.lens).dimension;
      $('#evBack').textContent = dimension === 'rsl_group' ? '← Back to RSL' : '← Back to categories';
    }
    const ten = $('#evTen');
    ten.hidden = Boolean(drill) || state.lens !== 'rsl';
    ten.setAttribute('aria-pressed', String(!state.hide10));
    $('#evGap').value = state.gap;
    $('#evGapOut').textContent = state.gap;
    $('#evGapReset').disabled = state.gap === GAP.start;
    if (env?.onDrillChange) env.onDrillChange(drill, activeLens());
  }

  async function draw({ scrollToEnd = false } = {}) {
    const mySeq = ++seq;
    const lens = activeLens();
    const entry = entryFor(lens, state.unit);
    syncToolbar();
    if (!entry.payload) { current = null; setStatus('<div class="evo-skel" role="status">Loading graph</div>'); }
    let payload;
    try {
      payload = await entry.main;
      if (mySeq !== seq) return;
      // The >10M scope is derived from lineage lists, so wait for them in that one case.
      if (!drill && lens.id === 'rsl' && state.hide10) await loadDetails(entry);
    } catch (error) {
      if (mySeq !== seq) return;
      setStatus(`<div class="evo-state"><h3>Graph unavailable</h3><p>${escapeHtml(error.message)}</p><button class="btn primary" id="evRetry">Retry</button></div>`);
      $('#evRetry').onclick = () => { cache.delete(entry.key); return draw({ scrollToEnd }); };
      return;
    }
    if (mySeq !== seq) return;
    if (!payload.nodes.length) {
      current = null;
      setStatus('<div class="evo-state"><h3>No matching stock</h3><p>Change the filters or choose another lens.</p></div>');
      return;
    }
    setStatus('');
    current = entry;
    DATASETS.metrics = { [lens.key]: payload };
    DATASETS.default_metric = lens.key;
    Object.assign(host, {
      layoutHeight: refHeight(),
      unit: displayUnit(payload),
      includeOver10: Boolean(drill) || !state.hide10, spacing: state.gap,
      drillDepth: drill ? drill.path.length : 0,
    });
    if (!ctrl) ctrl = FSNE.refChart.create(host, DATASETS);
    const visible = ctrl.update({ lens: lens.key, includeOver10: host.includeOver10, spacing: state.gap });
    if (!visible.nodes.length || !visible.links.length) {
      current = null;
      setStatus('<div class="evo-state"><h3>No matching stock in this view</h3><p>Show &gt;10M stock or change the filters.</p></div>');
      syncSelection();
      return;
    }
    if (drill && payload.selection) {
      const selected = payload.selection;
      const description = `${drill.trail.join(' → ')} · ${selected.month} · ${formatAmount(selected.value, host.unit.div)} ${host.unit.label} ${selected.measure}`;
      $('#evDrillScope').textContent = description;
      $('#evDrillScope').title = description;
    }
    drawNote(payload);
    syncSelection();
    if (scrollToEnd) host.scroller.scrollLeft = Math.max(0, host.scroller.scrollWidth - host.scroller.clientWidth);
    return entry;
  }

  function drawNote(payload) {
    const lens = activeLens();
    const unit = host.unit.label;
    const parts = [`Values in ${unit}`];
    if (state.asOf) parts.push(`snapshots through ${state.asOf}`);
    const active = effectiveFilters();
    Object.entries(active).forEach(([key, values]) => {
      if (values.length && (!drill || key !== 'rsl')) {
        parts.push(`${FILTER_LABELS[key] || key}: ${values.map(value => value || '(Blanks)').join(', ')}${key === 'rsl' ? ' (each month)' : ''}`);
      }
    });
    if (drill && active.rsl.length) parts.push(`selected in RSL ${active.rsl.join(', ')}`);
    const last = payload.excluded[payload.excluded.length - 1] || {};
    const shown = v => formatAmount(v, host.unit.div);
    if (drill) parts.push('Selected stock only; later increases excluded');
    else if (lens.id === 'cohort') parts.push(`outside the cohort ${shown(last.outside || 0)} · Good-labelled ${shown(last.good || 0)} and unclassified ${shown(last.unclassified || 0)} excluded by cohort definition`);
    else if (lens.policy === 'excluded') parts.push(`left out: good stock ${shown(last.good || 0)} · unclassified ${shown(last.unclassified || 0)}`);
    else parts.push('All stock categories included within the selected report scope');
    if (!drill && lens.id === 'rsl' && state.hide10) parts.push('>10M hidden, shown only where it moved into a lower bucket');
    const hasForecast = lens.id === 'exposure' || lens.id === 'lnd' || lens.id === 'cohort';
    if (state.unit === 'bdt') parts.push(hasForecast ? 'Changes include snapshot price and forecast effects' : 'Changes include snapshot price effects');
    else if (hasForecast) parts.push('Changes include forecast effects');
    if (payload.sales_unavailable_months.length) parts.push(`no secondary sales for exits after ${payload.sales_unavailable_months.join(', ')}`);
    const latest = payload.months?.at(-1), coverage = latest?.coverage;
    if (latest?.known_total != null) parts.push(`Latest known total ${shown(latest.known_total)} ${unit}`);
    if (latest?.negative_rows) parts.push(`${latest.negative_rows} negative rows (${shown(latest.negative_total)} ${unit}) not drawn`);
    if (coverage) parts.push(`${coverage.conflict_rows || 0} classification conflicts · ${coverage.unclassified_rows || 0} unclassified · exposure unavailable: ${coverage.units?.bdt?.missing_rows || 0} BDT / ${coverage.units?.kl?.missing_rows || 0} KL rows; missing is not zero risk`);
    if (payload.drawing_note) parts.push(payload.drawing_note);
    $('#evNote').textContent = parts.join(' · ');
  }

  function formatAmount(raw, divisor) {
    const value = raw / divisor;
    const small = value > 0 && value < 0.01;
    return value.toLocaleString('en-US', { minimumFractionDigits: small ? 0 : 2, maximumFractionDigits: small ? 8 : 2 });
  }

  function syncSelection() {
    const bar = $('#evSel');
    const info = ctrl && ctrl.current ? ctrl.current.describe() : null;
    if (!info) { bar.hidden = true; bar.html = ''; return; }
    const unit = host.unit.label;
    const value = formatAmount(info.value, host.unit.div);
    bar.hidden = false;
    bar.html = `<span class="evo-sw" style="background:${escapeHtml(info.color || '#64748b')}"></span><b class="stitle">${escapeHtml(info.label)}</b>` +
      `<span class="sv">${value} ${unit} · ${(info.share * 100).toFixed(1)}% of selection</span><span class="meta">${info.lineage.length.toLocaleString('en-US')} batch lineages</span>` +
      '<span class="sp"></span><button class="btn" id="evClear" type="button">Clear <kbd>Esc</kbd></button>';
    $('#evClear').onclick = () => { ctrl.clear(); syncSelection(); };
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  }

  function mount() {
    if (mounted) return;
    mounted = true;
    mountFilters();
    $('#evLens').html = LENSES.map((l) => `<button type="button" data-lens="${l.id}" aria-pressed="false" title="${escapeHtml(l.label)}">${escapeHtml(l.short)}</button>`).join('');
    $('#evBack').onclick = backToParent;
    $('#evGap').min = GAP.min; $('#evGap').max = GAP.max;
    $('#evLens').addEventListener('click', (e) => { const b = e.target.closest('button[data-lens]'); if (b && b.dataset.lens !== state.lens) { state.lens = b.dataset.lens; clearLock(); loadFilters(); draw(); } });
    $('#evTen').addEventListener('click', () => { state.hide10 = !state.hide10; clearLock(); draw(); });
    $('#evGap').addEventListener('input', (e) => setGap(e.target.value));
    $('#evGapReset').addEventListener('click', () => setGap(GAP.start));
    document.addEventListener('keydown', (e) => {
      if (!e.defaultPrevented && e.key === 'Escape' && !document.querySelector('#scopeDialog[open]') && !$('#r-evolution').hidden && ctrl && ctrl.current && ctrl.current.describe()) { ctrl.clear(); syncSelection(); }
    });
    let resizeTimer = 0;
    observer = new ResizeObserver(() => {
      const el = $('#evScroll');
      const width = el ? el.clientWidth : 0;
      if (!width || Math.abs(width - lastWidth) < 3) return;
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        const w = el ? el.clientWidth : 0;
        if (!w || Math.abs(w - lastWidth) < 3) return;
        lastWidth = w;
        if (ctrl && current && !$('#r-evolution').hidden) { host.layoutHeight = refHeight(); keepingLock(() => ctrl.render()); }
      }, 100);
    });
    observer.observe($('#evScroll'));
    Object.assign(host, { svg: $('#evSvg'), tooltip: $('#evTip'), menu: $('#evMenu'), legend: $('#evLegend'), scroller: $('#evScroll') });
  }

  function setGap(value) {
    state.gap = clampGap(value);
    syncToolbar();
    if (!ctrl || !current) return;
    host.spacing = state.gap;
    keepingLock(() => ctrl.update({ lens: activeLens().key, includeOver10: Boolean(drill) || !state.hide10, spacing: state.gap }));
  }

  /* a re-layout rebuilds the SVG, so remember the locked node or link and lock it again afterwards */
  async function keepingLock(redraw) {
    const info = ctrl.current && ctrl.current.describe();
    const id = (info && info.id) || pendingLockId;
    pendingLockId = id || null;
    const mySeq = ++lockSeq;
    redraw();
    syncSelection();
    if (!id || !ctrl.current || !ctrl.current.hasId(id)) { pendingLockId = null; return; }
    try { await ctrl.lockById(id); } finally { if (mySeq === lockSeq) pendingLockId = null; }
    if (mySeq === lockSeq) syncSelection();
  }

  function setUnit(unit, bdtScale = state.bdtScale) {
    if (unit === state.unit && bdtScale === state.bdtScale) return;
    const scaleOnly = unit === state.unit;
    state.unit = unit;
    state.bdtScale = bdtScale === 'lac' ? 'lac' : 'cr';
    if (mounted && env) {
      if (scaleOnly && current) {
        host.unit = displayUnit(current.payload);
        keepingLock(() => ctrl.render());
        drawNote(current.payload);
      } else { clearLock(); draw(); }
    }
  }

  function clearLock() {
    pendingLockId = null;
    if (ctrl) ctrl.clear();
    syncSelection();
  }

  function exportCsv() {
    if (!ctrl || !current) return false;
    const data = ctrl.data();
    const labels = new Map(data.nodes.map((n) => [n.id, n.label]));
    const digits = state.unit === 'kl' ? 6 : 9;
    const quote = (v) => (/[",\n]/.test(v) ? '"' + String(v).replace(/"/g, '""') + '"' : v);
    const months = new Map(data.nodes.map((n) => [n.id, n.month || '']));
    const header = ['lens', 'unit', ...Object.keys(filters).map(key => key + '_filter'), 'as_of', 'selection_id', 'selection_month', 'selection_path', 'month', 'source_id', 'source', 'target_id', 'target', state.unit === 'kl' ? 'amount_kl' : state.bdtScale === 'lac' ? 'amount_lac_bdt' : 'amount_cr_bdt'];
    const active = effectiveFilters();
    const lines = [header.join(',')].concat(data.links.map((l) => [
      activeLens().label, state.unit, ...Object.entries(active).map(([key, values]) => state.lens === 'cohort' && key === 'rsl' ? 'All (>10M cohort)' : drill && key === 'rsl' ? 'All (selection anchored in ' + (values.join('; ') || 'All') + ')' : values.length ? values.map(value => value || '(Blanks)').join('; ') : 'All'), state.asOf || '', current.payload.selection?.id || '', current.payload.selection?.date || '', drill ? JSON.stringify(drill.path) : '', months.get(l.source) || months.get(l.target), l.source, labels.get(l.source), l.target, labels.get(l.target), (l.value / host.unit.div).toFixed(digits),
    ].map(quote).join(',')));
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([lines.join('\n') + '\n'], { type: 'text/csv' }));
    a.download = `inventory-evolution-${state.lens}${drill ? '-selected-' + (drill.dimension === 'rsl_group' ? 'rsl' : 'category') : ''}-${state.unit}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
    return data.links.length;
  }

  async function openSelection(datum) {
    if (!current || (drill && drill.path.length >= 32)) return;
    const rsl = activeLens().dimension === 'rsl_group';
    const step = selectorOf(datum);
    if (!step) return;
    const label = datum.source ? `${datum.source.label} → ${datum.target.label}` : datum.label;
    const selection = {
      id: datum.id, label,
      dimension: rsl ? 'mitigation_category' : 'rsl_group',
      path: [...(drill?.path || []), step],
      trail: [...(drill?.trail || []), `${datum.month || datum.source?.month || ''} ${label}`.trim()],
      parent: { scope: captureScope(), id: datum.id, x: $('#evScroll').scrollLeft, y: $('#evScroll').scrollTop },
    };
    drill = selection;
    clearLock();
    $('#evMenu').classList.remove('open');
    await draw({ scrollToEnd: true });
    if (drill === selection) { $('#evScroll').scrollTop = 0; $('#evBack').focus({ preventScroll: true }); }
  }

  function selectorOf(datum) {
    let step;
    if (datum.kind === 'rsl_downgrade') {
      const [, source, target] = datum.id.split(':');
      step = { source: `category:${source}:rsl:>10M`, target: `month:${target}` };
    } else if (datum.source && datum.target) {
      const edge = datum.raw_edges?.[0];
      step = { source: edge?.source || datum.source.id, target: edge?.target || datum.target.id };
    } else {
      step = { node: datum.id };
    }
    if (!drill && activeLens().dimension === 'rsl_group' && state.hide10) step.hide10 = true;
    return step;
  }

  /* Resolve table facts from the same complete selector path as selected history. */
  async function showData(datum) {
    if (!current || !env.showData) return;
    const entry = current;
    const requestSeq = seq;
    const stillSelected = () => current === entry && requestSeq === seq && ctrl.current?.describe()?.id === datum.id;
    try {
      await ctrl.lockById(datum.id);
      await loadDetails(entry);
      const info = ctrl.current && ctrl.current.describe();
      if (!info || !stillSelected()) return;
      const path = [...(drill?.path || []), selectorOf(datum)];
      const facts = await getJson(`evolution/${state.lens}/facts?unit=${state.unit}${filterQuery()}&path=${encodeURIComponent(JSON.stringify(path))}`);
      if (!stillSelected()) return;
      const month = datum.month || datum.source?.month || '';
      const trail = drill ? [...drill.trail] : [];
      env.showData({
        ...facts, lens: state.lens, title: info.label,
        categories: [...(entry.payload.filters?.category || [])],
        evolutionFilters: Object.fromEntries(Object.entries(filters).filter(([key, values]) => values.length && !(state.lens === 'cohort' && key === 'rsl')).map(([key, values]) => [key, [...values]])),
        scope: [lensById(state.lens).short, month, ...trail].filter(Boolean).join(' · '),
        leaves: null,
        note: `${lensById(state.lens).short} · ${facts.snapshot} snapshot · exact selected batches and shares · ${facts.facts.facets.length} category rows`,
        showUnit: true,
      });
    } catch (error) {
      if (!stillSelected()) return;
      $('#evTip').textContent = 'Could not show data: ' + error.message;
      $('#evTip').style.opacity = 1;
    }
  }

  async function backToParent() {
    if (!drill) return;
    const parent = drill.parent;
    restoreScope(parent.scope);
    const restoredDrill = drill;
    const entry = await draw();
    if (!entry || current !== entry || drill !== restoredDrill) return;
    const backSeq = seq;
    try { await ctrl.lockById(parent.id); } catch { /* the source graph remains usable if details fail */ }
    if (backSeq !== seq || current !== entry || drill !== restoredDrill) return;
    syncSelection();
    $('#evTip').style.opacity = 0;
    $('#evScroll').scrollLeft = parent.x;
    $('#evScroll').scrollTop = parent.y;
    [...$('#evSvg').querySelectorAll('[data-id]')].find(node => node.dataset.id === parent.id)?.focus({ preventScroll: true });
  }

  function captureScope() {
    return { ...state, drill: structuredClone(drill), bounds: structuredClone(reportScope), filters: Object.fromEntries(Object.entries(filters).filter(([key, values]) => key !== 'mitigation' || values.length).map(([key, values]) => [key, [...values]])) };
  }

  function restoreScope(scope) {
    ++seq;
    drill = structuredClone(scope.drill || null);
    clearLock();
    ['lens', 'unit', 'hide10', 'gap', 'asOf'].forEach(key => { state[key] = scope[key]; });
    reportScope = structuredClone(scope.bounds || {});
    Object.keys(filters).forEach(key => { filters[key] = [...(scope.filters[key] || [])]; });
    loadFilters();
    $('#evTip').style.opacity = 0;
    $('#evMenu').classList.remove('open');
    updateFilterLabels();
    syncToolbar();
  }

  // A report can open another evolution view while Show data is above its source chart.
  // Keep the renderer's lock, scroll and callbacks alongside the serializable chart scope.
  function captureView() {
    return { scope: captureScope(), env, id: ctrl?.current?.describe()?.id,
      x: $('#evScroll').scrollLeft, y: $('#evScroll').scrollTop };
  }

  async function restoreView(view) {
    env = view.env;
    restoreScope({ ...view.scope, unit: state.unit });
    if (!env) return;
    const entry = await draw(), restoredSeq = seq;
    if (!entry || current !== entry) return;
    if (view.id) {
      try { await ctrl.lockById(view.id); } catch { /* the restored chart remains usable */ }
    }
    if (seq !== restoredSeq || current !== entry) return;
    syncSelection();
    $('#evScroll').scrollLeft = view.x;
    $('#evScroll').scrollTop = view.y;
  }

  FSNE.evolution = {
    open(options) {
      env = options;
      mount();
      if (options.scope) restoreScope({ ...state, hide10: false, ...options.scope, bounds: options.scope.filters || {} });
      else loadFilters();
      state.unit = options.unit || state.unit;
      state.bdtScale = options.bdtScale === 'lac' ? 'lac' : 'cr';
      updateFilterLabels();
      $('#evTip').style.opacity = 0;
      return draw({ scrollToEnd: true });
    },
    captureScope,
    restoreScope,
    captureView,
    restoreView,
    setUnit,
    exportCsv,
  };
})(typeof window !== 'undefined' ? window : globalThis);

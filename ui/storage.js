// Storage path configuration, live preflight inspection, 12-month coverage matrix, and folder navigator.
(() => {
  const $ = s => document.querySelector(s);
  const $$ = s => [...document.querySelectorAll(s)];
  const apiUrl = path => {
    const u = new URL('api/' + path, location.href);
    return u.pathname + u.search;
  };

  const SVG_NS = 'http://www.w3.org/2000/svg';

  // Build elements directly (never parse HTML from data): DOM('div', 'cls', 'text').
  const DOM = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  // Icons as attribute tables; iconEl builds the <svg> without any HTML string.
  const ICON_SHAPES = {
    default: [['path', 'd', 'M12 3l8 4v5c0 5-3.5 8.5-8 9-4.5-.5-8-4-8-9V7l8-4z']],
    documents: [['path', 'd', 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z'], ['path', 'd', 'M14 3v5h5']],
    home: [['path', 'd', 'M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z']],
    baseline: [['path', 'd', 'M4 7h16M4 12h16M4 17h10']],
    drive: [['rect', 'x', '3', 'y', '6', 'width', '18', 'height', '12', 'rx', '2'], ['circle', 'cx', '7.5', 'cy', '12', 'r', '1', 'fill', 'currentColor'], ['path', 'd', 'M12 12h5']],
    folder: [['path', 'd', 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z']],
    runs: [['path', 'd', 'M4 6h16M4 12h16M4 18h10'], ['circle', 'cx', '18', 'cy', '18', 'r', '2.5']],
    history: [['path', 'd', 'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z'], ['path', 'd', 'M8 13h8M8 16h5']],
    chevron: [['path', 'd', 'm9 6 6 6-6 6']],
    file: [['path', 'd', 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z'], ['path', 'd', 'M14 3v5h5']],
    shield: [['path', 'd', 'M12 3l8 4v5c0 5-3.5 8.5-8 9-4.5-.5-8-4-8-9V7l8-4z'], ['path', 'd', 'm9 12 2 2 4-4']],
  };

  function iconEl(kind) {
    const svg = document.createElementNS(SVG_NS, 'svg');
    for (const shape of ICON_SHAPES[kind] || ICON_SHAPES.folder) {
      const part = document.createElementNS(SVG_NS, shape[0]);
      for (let i = 1; i < shape.length; i += 2) part.setAttribute(shape[i], shape[i + 1]);
      svg.append(part);
    }
    return svg;
  }

  async function api(path, options) {
    const response = await fetch(apiUrl(path), {cache: 'no-store', ...options});
    const text = await response.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = {error: text || response.statusText}; }
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  }

  const fmtBytes = b => {
    if (!b) return '0 B';
    if (b >= 1e9) return (b / 1e9).toFixed(2) + ' GB';
    if (b >= 1e6) return (b / 1e6).toFixed(1) + ' MB';
    if (b >= 1e3) return Math.round(b / 1e3) + ' KB';
    return b + ' B';
  };

  const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  const ICONS = {
    default: 'default',
    documents: 'documents',
    home: 'home',
    baseline: 'baseline',
    drive: 'drive',
    folder: 'folder',
  };

  let state = null;
  let draft = {runs: '', history: ''};
  let preview = {runs: null, history: null};
  const inspectTimers = {runs: 0, history: 0};
  const inspectSeq = {runs: 0, history: 0};
  let saving = false;

  window.FSNESaves?.register('storage', async () => {
    if (saving) throw new Error('Storage settings are still being saved. Wait for confirmation before continuing.');
    if ($('#folderDialog')?.open) throw new Error('Finish or cancel the folder selection before continuing.');
    if (state && (!samePath(draft.runs, state.runs.path) || !samePath(draft.history, state.history.path))) {
      throw new Error('Apply or reset the unsaved Storage folder choices before quitting or updating.');
    }
  });

  // Folder browser dialog state
  let browserKind = 'runs';
  let browserState = null;
  let browseSeq = 0;

  const samePath = (a, b) => {
    const na = String(a || '').trim().replace(/[\\/]+$/, '');
    const nb = String(b || '').trim().replace(/[\\/]+$/, '');
    return na.toLowerCase() === nb.toLowerCase();
  };

  const isNested = (a, b) => {
    const na = String(a || '').trim().replace(/[\\/]+$/, '').toLowerCase();
    const nb = String(b || '').trim().replace(/[\\/]+$/, '').toLowerCase();
    if (!na || !nb) return false;
    if (na === nb) return true;
    return na.startsWith(nb + '\\') || na.startsWith(nb + '/') || nb.startsWith(na + '\\') || nb.startsWith(na + '/');
  };

  function pathSegments(raw) {
    const text = String(raw || '').trim();
    if (!text) return [];
    const winDrive = /^([A-Za-z]:)[\\/](.*)$/.exec(text);
    if (winDrive) {
      const root = winDrive[1] + '\\';
      const rest = winDrive[2].split(/[\\/]+/).filter(Boolean);
      const segs = [{label: winDrive[1], path: root}];
      let acc = root;
      for (const part of rest) {
        acc = acc.endsWith('\\') ? acc + part : acc + '\\' + part;
        segs.push({label: part, path: acc});
      }
      return segs;
    }
    if (text.startsWith('/')) {
      const rest = text.split('/').filter(Boolean);
      const segs = [{label: '/', path: '/'}];
      let acc = '';
      for (const part of rest) {
        acc += '/' + part;
        segs.push({label: part, path: acc});
      }
      return segs;
    }
    return [];
  }

  function showStorageError(msg) {
    const el = $('#stError');
    if (!el) return;
    el.textContent = msg || '';
    el.hidden = !msg;
  }

  function showStorageNotice(msg) {
    const el = $('#stNotice');
    if (!el) return;
    el.textContent = msg || '';
    el.hidden = !msg;
  }

  function sourceBadge(slot) {
    if (slot.locked) return ['is-lock', `Locked · ${slot.env_var}`];
    if (slot.source === 'settings') return ['is-custom', 'Custom path'];
    return ['is-def', 'Default'];
  }

  const KIND_LABEL = {runs: 'Working runs', history: 'Settled history'};
  const RUN_STATE = {
    ok: ['Complete', ''], draft: ['Draft', 'mute'], queued: ['Queued', 'warn'], running: ['Running', 'warn'],
    bad: ['Failed', 'bad'], cancelled: ['Cancelled', 'mute'],
  };
  const openRuns = new Set();

  // Compact label for a folder: the last two segments, with a leading ellipsis when it was shortened.
  function shortPath(raw) {
    const segs = pathSegments(raw);
    if (!segs.length) return String(raw || '').trim() || '—';
    if (segs.length <= 3) return String(raw).trim();
    const sep = String(raw).includes('\\') ? '\\' : '/';
    return '…' + sep + segs.slice(-2).map(s => s.label).join(sep);
  }

  function monthLabel(ym) {
    const m = /^(\d{4})-(\d{2})$/.exec(ym || '');
    return m ? `${MONTH_NAMES[Number(m[2]) - 1]} ${m[1]}` : '—';
  }

  function setText(sel, text) {
    const el = $(sel);
    if (el) el.textContent = text;
  }

  function renderTrail(kind) {
    const trail = $(`#stTrail-${kind}`);
    const addr = $(`#stCard-${kind}`);
    if (!trail || !state) return;
    const segs = pathSegments(draft[kind]);
    if (addr) addr.dataset.trail = segs.length ? 'on' : 'off';
    trail.replaceChildren();
    if (!segs.length) return;
    // Keep the trail concise on deep paths: root + ellipsis + last 3 segments
    const shown = segs.length > 4 ? [segs[0], {ellipsis: true}, ...segs.slice(-3)] : segs;
    const locked = state[kind].locked;
    shown.forEach((seg, idx) => {
      if (idx) trail.append(DOM('span', 'st-trail-sep', '›'));
      if (seg.ellipsis) {
        trail.append(DOM('span', 'st-trail-ell', '…'));
        return;
      }
      const isLast = idx === shown.length - 1;
      const node = locked ? DOM('span', 'st-trail-seg', seg.label) : DOM('button', 'st-trail-seg', seg.label);
      if (!locked) {
        node.type = 'button';
        node.dataset.trailKind = kind;
        node.dataset.trailPath = seg.path;
        node.title = `Browse ${seg.path}`;
      }
      if (isLast) node.classList.add('is-cur');
      trail.append(node);
    });
  }

  function renderCalendarMatrix(info) {
    const box = $('#stCalendar');
    const yearEl = $('#stCalYear');
    const seedBox = $('#stSeedRow');
    if (!box || !seedBox || !state) return;

    const months = (info && info.valid && Array.isArray(info.months)) ? info.months : [];
    const latestYear = months.length ? months[months.length - 1].slice(0, 4) : String(new Date().getFullYear());
    const activeSet = new Set(months.filter(m => m.startsWith(latestYear + '-')).map(m => Number(m.slice(5, 7))));
    const otherYears = [...new Set(months.map(m => m.slice(0, 4)))].filter(y => y !== latestYear);

    if (yearEl) {
      yearEl.textContent = `${latestYear} · ${activeSet.size} of 12` + (otherYears.length ? ` (+${otherYears.join(', ')})` : '');
    }
    box.replaceChildren();
    MONTH_NAMES.forEach((name, i) => {
      const hit = activeSet.has(i + 1);
      const cell = hit ? DOM('button', 'st-mcell is-hit') : DOM('div', 'st-mcell');
      if (hit) {
        cell.type = 'button';
        cell.dataset.month = `${latestYear}-${String(i + 1).padStart(2, '0')}`;
        cell.title = `${name} ${latestYear}: settled snapshot present. Verify, or regenerate its Parquet from Excel`;
      } else {
        cell.title = `${name} ${latestYear}: No snapshot`;
      }
      cell.append(DOM('span', null, name), DOM('i'));
      box.append(cell);
    });
    box.querySelectorAll('button[data-month]').forEach(b => b.addEventListener('click', () => window.fsneHistoryInspector?.open('compare', {month: b.dataset.month})));

    const emptyTarget = info && info.valid && (info.will_create || info.count === 0);
    const changed = !samePath(draft.history, state.history.path);
    const canSeed = !state.history.locked && state.bundled_history_count > 0 && emptyTarget && changed;
    seedBox.hidden = !canSeed;
    if (canSeed) {
      $('#stSeedLabel').textContent = `Copy the ${state.bundled_history_count} bundled baseline months into this empty folder`;
    }
  }

  function runRow(run) {
    const [label, tone] = RUN_STATE[run.status] || [run.status || 'Unknown', 'mute'];
    const open = openRuns.has(run.id);
    const group = DOM('div', 'st-rg');
    group.dataset.open = String(open);
    group.dataset.run = run.id;
    const row = DOM('button', 'st-li');
    row.type = 'button';
    row.setAttribute('aria-expanded', String(open));
    row.dataset.toggle = '';
    const ico = DOM('span', 'st-li-ico');
    ico.append(iconEl('chevron'));
    const note = DOM('span', 'st-li-n', label);
    if (tone) note.dataset.tone = tone;
    row.append(ico, DOM('b', null, run.id), DOM('span', 'st-li-m', monthLabel(run.month) + (run.label ? ' · ' + run.label : '')), DOM('span', 'st-li-s', fmtBytes(run.bytes)), note);
    const kids = DOM('div', 'st-kids');
    const parts = run.parts || [];
    for (const part of parts) {
      const kid = DOM('div', 'st-kid');
      const name = DOM('b');
      name.append(iconEl(part.name.endsWith('/') ? 'folder' : 'file'), document.createTextNode(part.name));
      kid.append(name, DOM('span', 'mono', fmtBytes(part.bytes)));
      kids.append(kid);
    }
    if (!parts.length) {
      const kid = DOM('div', 'st-kid');
      kid.append(DOM('b', null, 'Empty'));
      kids.append(kid);
    }
    group.append(row, kids);
    return group;
  }

  function fileRow(file) {
    const row = DOM('div', 'st-li');
    const ico = DOM('span', 'st-li-ico');
    ico.append(iconEl('file'));
    const note = DOM('span', 'st-li-n', file.parquet ? 'Parquet ready' : 'Excel only');
    if (!file.parquet) note.dataset.tone = 'warn';
    row.append(ico, DOM('b', null, file.name), DOM('span', 'st-li-m', monthLabel(file.month)), DOM('span', 'st-li-s', fmtBytes(file.bytes)), note);
    return row;
  }

  function renderList(kind) {
    const list = $(`#stList-${kind}`);
    if (!list) return;
    const info = preview[kind];
    const items = info && info.valid && Array.isArray(info.items) ? info.items : [];
    list.replaceChildren();
    if (!info) {
      list.append(DOM('div', 'st-empty', 'Checking folder…'));
      return;
    }
    if (!info.valid) {
      list.append(DOM('div', 'st-empty', 'This folder cannot be used. See the message above.'));
      return;
    }
    if (!items.length) {
      list.append(DOM('div', 'st-empty', 'Empty — nothing saved here yet.'));
      return;
    }
    if (kind === 'runs') {
      for (const run of items) list.append(runRow(run));
      if (info.count > items.length) {
        const older = info.count - items.length;
        list.append(DOM('div', 'st-more', `+ ${older} older run${older === 1 ? '' : 's'} not listed`));
      }
      return;
    }
    for (const file of items) list.append(fileRow(file));
  }

  function renderTelemetry(kind) {
    const info = preview[kind];
    const active = state?.[kind];
    const tel = $(`#stTel-${kind}`);
    const addr = $(`#stCard-${kind}`);
    const seg = $(`#stSeg-${kind}`);
    const tab = $(`#stTab-${kind}`);
    if (!tel || !addr || !active) return;

    renderTrail(kind);
    renderList(kind);

    const changed = !samePath(draft[kind], active.path);
    const shown = info?.resolved || draft[kind];
    setText(`#stPath-${kind}`, changed ? '→ ' + shortPath(shown) : shortPath(active.path));
    setText(`#stSegPath-${kind}`, shortPath(shown));
    const segText = $(`#stSegText-${kind}`);

    let tone = '';
    let message = '';
    let state_ = changed ? 'new' : 'ok';
    if (!info) {
      addr.dataset.status = 'checking';
      segText.textContent = 'Checking…';
      tel.hidden = true;
    } else if (!info.valid) {
      addr.dataset.status = 'bad';
      state_ = 'bad';
      tone = 'bad';
      message = info.error || 'Invalid folder path';
      segText.textContent = 'Not usable';
    } else if (info.will_create) {
      addr.dataset.status = 'create';
      message = 'New folder — it will be created when you apply.';
      segText.textContent = 'Will create';
    } else {
      addr.dataset.status = 'ok';
      segText.textContent = `Writable · ${info.count_label}${info.bytes ? ' · ' + fmtBytes(info.bytes) : ''}`;
      if (kind === 'history' && info.in_git_repo) {
        tone = 'git';
        message = 'Inside a Git repository — settling a month will commit its history file.';
      }
    }
    if (info) {
      tel.dataset.tone = tone;
      tel.hidden = !message;
      tel.replaceChildren();
      if (message) tel.append(DOM('span', 'st-dot' + (tone === 'bad' ? ' is-bad' : ' is-warn')), DOM('span', null, message));
    }
    seg.dataset.state = state_;
    tab.dataset.state = state_;
    if (kind === 'history') renderCalendarMatrix(info);
  }

  function renderTopologyAndDock() {
    if (!state) return;
    const rInfo = preview.runs;
    const hInfo = preview.history;
    const rChanged = !samePath(draft.runs, state.runs.path);
    const hChanged = !samePath(draft.history, state.history.path);
    const dirty = rChanged || hChanged;

    const rCount = rInfo?.valid ? rInfo.count : state.runs.count;
    const hCount = hInfo?.valid ? hInfo.count : state.history.count;
    const rBytes = rInfo?.valid ? rInfo.bytes : state.runs.bytes;

    setText('#stCountRuns', String(rCount));
    setText('#stCountHistory', String(hCount));
    setText('#stStatRuns', String(rCount));
    setText('#stStatSize', rInfo?.will_create ? '—' : fmtBytes(rBytes));
    setText('#stStatLatest', (rInfo?.valid && rInfo.items?.[0]?.id) || '—');

    const inGit = Boolean(hInfo?.valid && hInfo.in_git_repo);
    setText('#stIsoText', inGit ? 'History in Git' : 'Outside Git');
    $('#stIsoValue')?.classList.toggle('is-git', inGit);
    const copySettings = $('#stCopySettings');
    if (copySettings) copySettings.title = state.settings_file;

    // Sidebar custom indicator dot
    const customActive = state.runs.source === 'settings' || state.history.source === 'settings';
    $('#storageNavDot')?.classList.toggle('on', customActive);

    const rResolved = rInfo?.resolved || draft.runs;
    const hResolved = hInfo?.resolved || draft.history;
    const overlap = Boolean(rInfo?.valid && hInfo?.valid && isNested(rResolved, hResolved));

    const pill = $('#stVaultPill');
    const applyBtn = $('#stApply');
    const dock = $('#stDock');
    const hint = $('#stApplyHint');
    const resetAll = $('#stResetAll');

    const anyEditable = !state.runs.locked || !state.history.locked;
    const atDefault = (state.runs.locked || samePath(draft.runs, state.runs.default_path))
      && (state.history.locked || samePath(draft.history, state.history.default_path));
    resetAll.disabled = saving || !anyEditable || atDefault;

    if (state.busy) {
      pill.textContent = 'Run active';
      pill.className = 'st-hpill is-warn';
      dock.dataset.state = 'warn';
      applyBtn.disabled = true;
      hint.textContent = 'Wait for the running calculation to finish before changing storage folders.';
      return;
    }
    if (overlap) {
      pill.textContent = 'Path conflict';
      pill.className = 'st-hpill is-bad';
      dock.dataset.state = 'bad';
      applyBtn.disabled = true;
      hint.textContent = 'Working runs and settled history must be separate, non-nested folders.';
      return;
    }
    if ((rInfo && !rInfo.valid) || (hInfo && !hInfo.valid)) {
      pill.textContent = 'Check path';
      pill.className = 'st-hpill is-bad';
      dock.dataset.state = 'bad';
      applyBtn.disabled = true;
      hint.textContent = 'Fix the highlighted folder path before applying.';
      return;
    }
    if (!dirty) {
      pill.textContent = 'Synced';
      pill.className = 'st-hpill is-ok';
      dock.dataset.state = 'synced';
      applyBtn.disabled = true;
      hint.textContent = 'Active folders match your current selection. Switching never moves or deletes existing files.';
      return;
    }
    const changedLabel = rChanged && hChanged ? 'Both folders' : (rChanged ? 'Runs' : 'History');
    pill.textContent = `${changedLabel} changed`;
    pill.className = 'st-hpill is-dirty';
    dock.dataset.state = 'dirty';
    applyBtn.disabled = saving || !rInfo || !hInfo;
    hint.textContent = `Ready to switch ${[rChanged && 'Working runs', hChanged && 'Settled history'].filter(Boolean).join(' & ')} live without restarting FSNE.`;
  }

  function renderSlots() {
    if (!state) return;
    for (const kind of ['runs', 'history']) {
      const slot = state[kind];
      const [cls, label] = sourceBadge(slot);
      const badge = $(`#stBadge-${kind}`);
      badge.className = `st-src st-act ${cls}`;
      badge.textContent = label;

      const input = $(`#stInput-${kind}`);
      if (document.activeElement !== input) input.value = draft[kind];
      input.disabled = slot.locked || saving;
      $(`#stBrowse-${kind}`).disabled = slot.locked || saving;
      const nativeBtn = $(`#stNative-${kind}`);
      if (nativeBtn) {
        nativeBtn.hidden = !state.can_native_browse;
        nativeBtn.disabled = slot.locked || saving;
      }
      const defBtn = $(`#stDefault-${kind}`);
      defBtn.disabled = slot.locked || saving || samePath(draft[kind], slot.default_path);
      renderTelemetry(kind);
    }
    renderTopologyAndDock();
  }

  function showTab(kind) {
    $('#stWin').dataset.tab = kind;
    $$('.st-tab').forEach(b => b.setAttribute('aria-selected', String(b.dataset.k === kind)));
  }

  function confirmApply() {
    if (!state || saving) return;
    const changed = ['runs', 'history'].filter(k => !samePath(draft[k], state[k].path));
    if (!changed.length) return;
    const box = $('#stChg');
    box.replaceChildren();
    for (const k of changed) {
      const row = DOM('div');
      const head = DOM('div', 'k');
      head.append(iconEl(k), DOM('span', null, KIND_LABEL[k]));
      const detail = DOM('div', 'r');
      detail.append(DOM('span', null, 'from'), DOM('b', null, state[k].path), DOM('span', null, 'to'), DOM('span', 'new', preview[k]?.resolved || draft[k]));
      row.append(head, detail);
      box.append(row);
    }
    $('#stConfirm').showModal();
  }

  function scheduleInspect(kind, value, immediate = false) {
    clearTimeout(inspectTimers[kind]);
    draft[kind] = value;
    if (state && samePath(value, state[kind].path)) {
      preview[kind] = {
        valid: state[kind].valid !== false,
        resolved: state[kind].path,
        exists: state[kind].exists,
        will_create: state[kind].will_create,
        writable: state[kind].writable,
        count: state[kind].count,
        count_label: state[kind].count_label,
        months: state[kind].months,
        in_git_repo: state[kind].in_git_repo,
        bytes: state[kind].bytes,
        items: state[kind].items,
        error: state[kind].error,
      };
      renderSlots();
      return;
    }
    preview[kind] = null;
    renderSlots();
    const run = async () => {
      const seq = ++inspectSeq[kind];
      try {
        const res = await api('storage/inspect', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({kind, path: value}),
        });
        if (seq !== inspectSeq[kind]) return;
        preview[kind] = res;
        renderSlots();
      } catch (e) {
        if (seq !== inspectSeq[kind]) return;
        preview[kind] = {valid: false, error: e.message};
        renderSlots();
      }
    };
    if (immediate) run();
    else inspectTimers[kind] = setTimeout(run, 220);
  }

  async function loadStorage(silent = false) {
    try {
      const data = await api('storage');
      state = data;
      draft = {runs: data.runs.path, history: data.history.path};
      preview = {
        runs: {...data.runs, resolved: data.runs.path},
        history: {...data.history, resolved: data.history.path},
      };
      $('#stSeedCheck').checked = true;
      showStorageError('');
      renderSlots();
    } catch {
      if (!silent) showStorageError('Storage settings are only available when running the live FSNE app.');
    }
  }

  async function applyStorage() {
    if (!state || saving) return;
    saving = true;
    showStorageError('');
    showStorageNotice('');
    renderSlots();
    try {
      const payload = {seed_history: !$('#stSeedRow').hidden && $('#stSeedCheck').checked};
      if (!state.runs.locked) payload.runs_dir = samePath(draft.runs, state.runs.default_path) ? null : draft.runs.trim();
      if (!state.history.locked) payload.history_dir = samePath(draft.history, state.history.default_path) ? null : draft.history.trim();
      const updated = await api('storage', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload),
      });
      state = updated;
      draft = {runs: updated.runs.path, history: updated.history.path};
      preview = {
        runs: {...updated.runs, resolved: updated.runs.path},
        history: {...updated.history, resolved: updated.history.path},
      };
      showStorageNotice('Storage folders updated and saved. Active runs list refreshed.');
      window.dispatchEvent(new CustomEvent('fsne:storage-changed', {detail: updated}));
      if (typeof toast === 'function') toast('Storage folders updated');
    } catch (e) {
      showStorageError(e.message);
    } finally {
      saving = false;
      renderSlots();
    }
  }

  // ---- In-app Folder Navigator Dialog -----------------------------------
  async function loadBrowser(targetPath) {
    const seq = ++browseSeq;
    browserState = null;
    $('#fbError').hidden = true;
    $('#fbChoose').disabled = true;
    $('#fbNewBtn').disabled = true;
    $('#fbUp').disabled = true;
    $('#fbList').replaceChildren(DOM('div', 'fb-empty', 'Loading folders…'));
    try {
      const qs = new URLSearchParams({kind: browserKind});
      if (targetPath) qs.set('path', targetPath);
      const data = await api('storage/browse?' + qs.toString());
      if (seq !== browseSeq) return;
      browserState = data;
      $('#fbFilter').value = '';
      renderBrowser();
    } catch (e) {
      if (seq !== browseSeq) return;
      $('#fbError').textContent = e.message;
      $('#fbError').hidden = false;
      $('#fbList').replaceChildren(DOM('div', 'fb-empty', 'Could not read this folder.'));
    }
  }

  function renderBrowser() {
    if (!browserState) return;
    const {path, parent, writable, breadcrumbs, bookmarks} = browserState;
    $('#fbCurrentPath').textContent = path;
    $('#fbCurrentPath').title = path;
    $('#fbUp').disabled = !parent;
    $('#fbChoose').disabled = !writable;
    $('#fbNewBtn').disabled = !writable;
    $('#fbWriteNote').textContent = writable ? 'Writable folder' : 'Read-only — choose another folder';
    $('#fbWriteNote').className = 'fb-write ' + (writable ? 'is-ok' : 'is-bad');

    const crumbs = $('#fbCrumbs');
    crumbs.replaceChildren();
    breadcrumbs.forEach((c, idx) => {
      if (idx && breadcrumbs[idx - 1].label !== '/') crumbs.append(DOM('span', 'fb-sep', '/'));
      const crumb = DOM('button', 'fb-crumb', c.label);
      crumb.type = 'button';
      crumb.dataset.bpath = c.path;
      crumbs.append(crumb);
    });

    const marks = $('#fbBookmarks');
    marks.replaceChildren();
    for (const b of bookmarks) {
      const mark = DOM('button', 'fb-bm' + (samePath(b.path, path) ? ' is-on' : ''));
      mark.type = 'button';
      mark.dataset.bpath = b.path;
      mark.title = b.path;
      mark.append(iconEl(ICONS[b.role] || 'folder'), DOM('span', null, b.label));
      marks.append(mark);
    }

    renderBrowserFolders();
  }

  function renderBrowserFolders() {
    if (!browserState) return;
    const q = $('#fbFilter').value.trim().toLowerCase();
    const list = browserState.folders.filter(f => !q || f.name.toLowerCase().includes(q));
    const rows = $('#fbList');
    if (!list.length) {
      rows.replaceChildren(DOM('div', 'fb-empty', q ? 'No subfolders match your filter.' : 'No subfolders here. Create one below or select this folder.'));
      return;
    }
    rows.replaceChildren();
    for (const f of list) {
      const row = DOM('button', 'fb-row');
      row.type = 'button';
      row.dataset.fpath = f.path;
      row.append(iconEl('folder'), DOM('span', 'fb-name', f.name));
      if (f.hint) row.append(DOM('span', 'fb-hint', f.hint));
      const go = DOM('span', 'fb-go', '›');
      go.setAttribute('aria-hidden', 'true');
      row.append(go);
      rows.append(row);
    }
  }

  function openBrowser(kind, startPath) {
    if (!state || state[kind].locked) return;
    browserKind = kind;
    $('#fbTitle').textContent = kind === 'runs' ? 'Choose working runs folder' : 'Choose settled history folder';
    $('#fbNative').hidden = !state.can_native_browse;
    $('#fbNewRow').hidden = true;
    $('#fbNewName').value = '';
    $('#folderDialog').showModal();
    loadBrowser(startPath || draft[kind] || state[kind].path);
  }

  async function openNativePicker(kind) {
    if (!state || !state.can_native_browse || state[kind].locked) return;
    try {
      const res = await api('storage/pick', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          initial_path: draft[kind] || state[kind].path,
          title: kind === 'runs' ? 'Select FSNE working runs folder' : 'Select FSNE settled history folder',
        }),
      });
      if (!res.cancelled && res.path) {
        if ($('#folderDialog').open) $('#folderDialog').close();
        $(`#stInput-${kind}`).value = res.path;
        scheduleInspect(kind, res.path, true);
      }
    } catch (e) {
      showStorageError(e.message);
    }
  }

  // ---- Event wiring -----------------------------------------------------
  for (const kind of ['runs', 'history']) {
    const input = $(`#stInput-${kind}`);
    if (!input) continue;
    input.addEventListener('input', () => scheduleInspect(kind, input.value, false));
    input.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !$('#stApply').disabled) confirmApply();
    });
    $(`#stBrowse-${kind}`).addEventListener('click', () => openBrowser(kind));
    $(`#stNative-${kind}`)?.addEventListener('click', () => openNativePicker(kind));
    $(`#stDefault-${kind}`).addEventListener('click', () => {
      if (!state || state[kind].locked) return;
      input.value = state[kind].default_path;
      scheduleInspect(kind, state[kind].default_path, true);
    });
    $(`#stCopy-${kind}`).addEventListener('click', async () => {
      const val = input.value || state?.[kind]?.path || '';
      if (!val) return;
      try {
        await navigator.clipboard.writeText(val);
        if (typeof toast === 'function') toast('Copied folder path');
      } catch {
        input.select();
        document.execCommand('copy');
        if (typeof toast === 'function') toast('Copied folder path');
      }
    });
    $(`#stTrail-${kind}`)?.addEventListener('click', e => {
      const btn = e.target.closest('[data-trail-path]');
      if (btn) openBrowser(btn.dataset.trailKind, btn.dataset.trailPath);
    });
  }

  $('#stApply')?.addEventListener('click', confirmApply);
  $('#stConfirmCancel')?.addEventListener('click', () => $('#stConfirm').close());
  $('#stConfirmApply')?.addEventListener('click', () => {
    $('#stConfirm').close();
    applyStorage();
  });
  $$('.st-tab').forEach(b => b.addEventListener('click', () => showTab(b.dataset.k)));
  $$('.st-ss').forEach(b => b.addEventListener('click', () => showTab(b.dataset.k)));
  $('#stList-runs')?.addEventListener('click', e => {
    const row = e.target.closest('[data-toggle]');
    if (!row) return;
    const group = row.parentElement;
    const open = group.dataset.open !== 'true';
    group.dataset.open = String(open);
    row.setAttribute('aria-expanded', String(open));
    if (open) openRuns.add(group.dataset.run); else openRuns.delete(group.dataset.run);
  });
  $('#stResetAll')?.addEventListener('click', () => {
    if (!state) return;
    for (const kind of ['runs', 'history']) {
      if (!state[kind].locked) {
        $(`#stInput-${kind}`).value = state[kind].default_path;
        scheduleInspect(kind, state[kind].default_path, true);
      }
    }
  });
  $('#stCopySettings')?.addEventListener('click', async () => {
    if (!state?.settings_file) return;
    try {
      await navigator.clipboard.writeText(state.settings_file);
      if (typeof toast === 'function') toast('Copied settings.json path');
    } catch {}
  });

  // Folder navigator interactions
  $('#fbClose')?.addEventListener('click', () => $('#folderDialog').close());
  $('#fbCancel')?.addEventListener('click', () => $('#folderDialog').close());
  $('#fbUp')?.addEventListener('click', () => browserState?.parent && loadBrowser(browserState.parent));
  $('#fbFilter')?.addEventListener('input', renderBrowserFolders);
  $('#fbCrumbs')?.addEventListener('click', e => {
    const b = e.target.closest('[data-bpath]');
    if (b) loadBrowser(b.dataset.bpath);
  });
  $('#fbBookmarks')?.addEventListener('click', e => {
    const b = e.target.closest('[data-bpath]');
    if (b) loadBrowser(b.dataset.bpath);
  });
  $('#fbList')?.addEventListener('click', e => {
    const row = e.target.closest('[data-fpath]');
    if (row) loadBrowser(row.dataset.fpath);
  });
  $('#fbNewBtn')?.addEventListener('click', () => {
    const row = $('#fbNewRow');
    row.hidden = !row.hidden;
    if (!row.hidden) { $('#fbNewName').value = ''; $('#fbNewName').focus(); }
  });
  $('#fbNewCreate')?.addEventListener('click', async () => {
    if (!browserState) return;
    const name = $('#fbNewName').value.trim();
    if (!name) return;
    $('#fbError').hidden = true;
    try {
      browserState = await api('storage/mkdir', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({parent: browserState.path, name}),
      });
      $('#fbNewRow').hidden = true;
      $('#fbNewName').value = '';
      renderBrowser();
    } catch (e) {
      $('#fbError').textContent = e.message;
      $('#fbError').hidden = false;
    }
  });
  $('#fbNewName')?.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); $('#fbNewCreate').click(); }
    if (e.key === 'Escape') { $('#fbNewRow').hidden = true; }
  });
  $('#fbChoose')?.addEventListener('click', () => {
    if (!browserState) return;
    $(`#stInput-${browserKind}`).value = browserState.path;
    scheduleInspect(browserKind, browserState.path, true);
    $('#folderDialog').close();
  });
  $('#fbNative')?.addEventListener('click', () => openNativePicker(browserKind));

  $$('.item[data-view="storage"]').forEach(b => b.addEventListener('click', () => loadStorage(false)));
  loadStorage(true);
})();

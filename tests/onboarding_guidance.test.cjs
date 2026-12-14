const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class ClassList {
  constructor(initial = []) { this.set = new Set(initial); }
  add(...names) { names.forEach(n => this.set.add(n)); }
  remove(...names) { names.forEach(n => this.set.delete(n)); }
  toggle(name, force) {
    if (force === undefined) {
      if (this.set.has(name)) { this.set.delete(name); return false; }
      this.set.add(name); return true;
    }
    if (force) this.set.add(name); else this.set.delete(name);
    return !!force;
  }
  contains(name) { return this.set.has(name); }
}

class El {
  constructor(tag = 'div', attrs = {}) {
    this.tagName = tag.toUpperCase();
    this.dataset = {};
    this.classList = new ClassList();
    this.hidden = false;
    this.disabled = false;
    this.open = false;
    this.value = '';
    this.textContent = '';
    this._html = '';
    this.validity = { valid: true };
    this.listeners = {};
    this.children = new Map();
    Object.assign(this, attrs);
  }
  get html() { return this._html; }
  set html(v) { this._html = String(v); }
  set innerHTML(v) { this._html = String(v); }
  get innerHTML() { return this._html; }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  dispatchEvent(name, evt = {}) { (this.listeners[name] || []).forEach(fn => fn(evt)); }
  setAttribute(k, v) { this[k] = v; }
  focus() {}
  click() { this.onclick?.({}); this.dispatchEvent('click', {}); }
  showModal() { this.open = true; }
  close() { this.open = false; }
  contains() { return false; }
  closest() { return null; }
  querySelector(sel) {
    if (sel === '[data-keep-slot]') {
      const m = /data-keep-slot="([^"]+)"/.exec(this._html);
      if (!m) return null;
      if (!this._keepBtn) this._keepBtn = new El('button', { dataset: { keepSlot: m[1] } });
      return this._keepBtn;
    }
    return this.children.get(sel) || null;
  }
}

function makeFileRow(slot) {
  const row = new El('div', { dataset: { slot } });
  row.children.set('.file-meta', new El('div'));
  row.children.set('.file-name', new El('span'));
  row.children.set('.file-upload-status', new El('span'));
  row.children.set('.file-choose', new El('span'));
  row.children.set('.file-issue', new El('div', { hidden: true }));
  row.children.set('input', new El('input'));
  return row;
}

const tick = async () => { for (let i = 0; i < 30; i++) await new Promise(setImmediate); };

function mountOnboarding({ runs = [], onFetch } = {}) {
  const fileRows = ['secondary', 'hierarchy', 'shelflife', 'config'].map(makeFileRow);
  const segs = [new El('i'), new El('i'), new El('i')];
  const tabs = ['setup', 'runs', 'settled', 'archive'].map(t => new El('button', { dataset: { t } }));
  const bySelector = {
    '#onboardingError': new El('div', { hidden: true }),
    '#appNotice': new El('p'),
    '#sDate': new El('input', { value: '', validity: { valid: true } }),
    '#sLabel': new El('input', { value: '' }),
    '#dateStamp': new El('span'),
    '#dateHint': new El('small'),
    '#datePick': new El('button'),
    '#startReason': new El('p'),
    '#discardDraft': new El('button', { hidden: true }),
    '#ticketRun': new El('p'),
    '#fileProg': new El('p'),
    '#fileChecklist': new El('ul'),
    '#runBtn': new El('button'),
    '#files': new El('div'),
    '#configFile': new El('div'),
    '#runsT': new El('div'),
    '#settledT': new El('div'),
    '#archiveT': new El('div'),
    '#runsN': new El('span'),
    '#settledN': new El('span'),
    '#archN': new El('span'),
    '#runCount': new El('span'),
    '#v-onboarding': new El('section'),
    '#v-onboarding>.head .lede': new El('p', { textContent: 'Add exports' }),
    '#v-reports': new El('section'),
    '#reportIdentity': new El('span'),
    '#repRun': new El('span'),
    '#storageNavDot': new El('span'),
    '.who b': new El('b'),
    '#planDialog': new El('dialog'),
    '#planDialogBusy': new El('p'),
    '#planTitle': new El('h2'),
    '#planBody': new El('div'),
    '#planDialogError': new El('div', { hidden: true }),
    '#planConfirm': new El('button'),
    '#planCancel': new El('button'),
    '#planClose': new El('button'),
    '#runLogPanel': new El('dialog'),
    '#runLogRun': new El('p'),
    '#runLogSummary': new El('ol'),
    '#runLog': new El('pre'),
    '#closeRunLog': new El('button'),
    '#appLog': new El('button'),
  };
  bySelector['#v-onboarding'].classList.add('on');
  tabs.forEach(t => { bySelector[`#obTabs [data-t="${t.dataset.t}"]`] = t; });

  const $ = sel => bySelector[sel] || null;
  const $$ = sel => {
    if (sel === '#ob-setup .file') return fileRows;
    if (sel === '#ob-setup input[type="file"]') return fileRows.map(r => r.querySelector('input'));
    if (sel === '#ob-setup .ob-segs i') return segs;
    if (sel === '#obTabs .tab') return tabs;
    return [];
  };
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const samples = Object.fromEntries(['config', 'secondary', 'hierarchy', 'shelflife'].map(s => [s, { href: '#', name: s }]));
  const state = { runs: runs.slice() };

  const context = {
    window: {
      __FSNE_UI__: { $, $$, esc, f: n => Number(n).toLocaleString('en-GB'), HAS_REPORT: false, SAMPLES: samples, STATUS: {} },
      addEventListener() {},
      FSNESaves: { register() {} },
    },
    document: {
      hidden: false,
      activeElement: null,
      title: 'FSNE',
      addEventListener() {},
    },
    location: { origin: 'http://127.0.0.1:8770', pathname: '/fsne/', search: '', hash: '', reload() {} },
    sessionStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    history: { state: null, replaceState() {} },
    AbortSignal,
    setTimeout: () => 0,
    clearTimeout() {},
    setInterval: () => 0,
    confirm: () => true,
    CSS: { escape: s => s },
    fetch: async (url, options = {}) => {
      const rel = url.replace('http://127.0.0.1:8770/fsne/api/', '');
      if (onFetch) {
        const custom = await onFetch(rel, options, state);
        if (custom) return custom;
      }
      if (rel.startsWith('context')) return { ok: true, status: 200, json: async () => ({ run: null, user: 'ryhan' }) };
      if (rel === 'runs' && (!options.method || options.method === 'GET')) return { ok: true, status: 200, json: async () => state.runs };
      if (rel === 'runs' && options.method === 'POST') {
        const draft = { id: 'RUN-0005', label: 'Untitled run', status: 'draft', plan_state: 'provisional', files: {}, report_date: null, created: '2026-12-14T07:00:00Z' };
        state.runs = [draft, ...state.runs];
        return { ok: true, status: 200, json: async () => draft };
      }
      return { ok: true, status: 200, json: async () => ({}), text: async () => '' };
    },
  };
  vm.runInNewContext(fs.readFileSync('ui/onboarding.js', 'utf8'), context);
  return { $, fileRows, bySelector, state };
}

test('rejected secondary upload renders inline guidance card and survives sibling uploads', async () => {
  const guidance = {
    slot: 'secondary',
    code: 'blank_town',
    title: '661 rows have an empty town',
    short: '661 blank towns',
    summary: 'Town-level run rates and transfer plans need a town name in area_name (city) on every sales row.',
    location: { sheet: 'Sheet1', column: 'area_name (city)', rows: 'rows 7–667', count: 661, detail: '49.01 KL across 147 materials' },
    steps: [
      'Open the secondary sales workbook in Excel and go to Sheet1.',
      'Filter area_name (city) to (Blanks) — currently rows 7–667.',
      'Fill in the missing town names or uncheck (blank), save, and upload again.',
    ],
  };
  const ui = mountOnboarding({
    onFetch: async (rel, options, state) => {
      if (rel === 'runs/RUN-0005/files/secondary') {
        return { ok: false, status: 400, json: async () => ({ error: 'Secondary sales: 661 rows have an empty town', guidance }) };
      }
      if (rel === 'runs/RUN-0005/files/hierarchy') {
        state.runs[0].files.hierarchy = { name: 'PH_FG.xlsx', size: 2048 };
        return { ok: true, status: 200, json: async () => state.runs[0] };
      }
    },
  });
  await tick();

  const secRow = ui.fileRows.find(r => r.dataset.slot === 'secondary');
  const hierRow = ui.fileRows.find(r => r.dataset.slot === 'hierarchy');

  // Upload bad secondary file
  await secRow.querySelector('input').onchange({ target: { files: [{ name: 'Mode_Sec_Month on Month.xlsb', size: 5537613 }] } });
  await tick();

  assert.equal(secRow.classList.contains('bad'), true);
  assert.equal(secRow.querySelector('.file-issue').hidden, false);
  assert.match(secRow.querySelector('.file-issue').html, /661 rows have an empty town/);
  assert.match(secRow.querySelector('.file-issue').html, /Sheet1/);
  assert.match(secRow.querySelector('.file-issue').html, /area_name \(city\)/);
  assert.match(secRow.querySelector('.file-issue').html, /rows 7–667/);
  assert.match(secRow.querySelector('.file-issue').html, /49\.01 KL across 147 materials/);
  assert.equal(secRow.querySelector('.file-choose').textContent, 'Choose fixed file');
  // Top error banner stays hidden so the error is not duplicated
  assert.equal(ui.$('#onboardingError').hidden, true);
  assert.match(ui.$('#fileChecklist').html, /661 blank towns/);
  assert.equal(ui.$('#runBtn').disabled, true);

  // Upload valid hierarchy file: secondary issue must remain visible!
  await hierRow.querySelector('input').onchange({ target: { files: [{ name: 'PH_FG.xlsx', size: 2048 }] } });
  await tick();

  assert.equal(hierRow.classList.contains('done'), true);
  assert.equal(secRow.classList.contains('bad'), true);
  assert.equal(secRow.querySelector('.file-issue').hidden, false);
  assert.equal(ui.$('#runBtn').disabled, true);
});

test('rejected replacement offers Keep previous file and restores valid upload', async () => {
  const existingDraft = {
    id: 'RUN-0006',
    label: 'Nov close',
    status: 'draft',
    plan_state: 'provisional',
    report_date: '2026-11-30',
    fsne_month: '2026-11',
    configuration_source: 'secondary',
    created: '2026-12-14T07:00:00Z',
    files: {
      config: { name: 'Detected from secondary sales', size: 100, generated: true },
      secondary: { name: 'good_sec.xlsb', size: 4096 },
      hierarchy: { name: 'PH_FG.xlsx', size: 2048 },
      shelflife: { name: 'shelflife.csv', size: 8192 },
    },
  };
  const ui = mountOnboarding({
    runs: [existingDraft],
    onFetch: async rel => {
      if (rel === 'runs/RUN-0006/files/secondary') {
        return {
          ok: false,
          status: 400,
          json: async () => ({
            error: 'Secondary sales: 2 rows have an empty town',
            guidance: { slot: 'secondary', code: 'blank_town', title: '2 rows have an empty town', short: '2 blank towns', summary: 'Fix blanks', steps: ['Fix in Excel'] },
          }),
        };
      }
    },
  });
  await tick();
  assert.equal(ui.$('#runBtn').disabled, false);

  const secRow = ui.fileRows.find(r => r.dataset.slot === 'secondary');
  await secRow.querySelector('input').onchange({ target: { files: [{ name: 'broken_sec.xlsb', size: 4096 }] } });
  await tick();

  assert.equal(secRow.classList.contains('bad'), true);
  assert.equal(ui.$('#runBtn').disabled, true);
  assert.match(secRow.querySelector('.file-issue').html, /Keep previous file/);
  assert.match(secRow.querySelector('.file-issue').html, /good_sec\.xlsb/);

  secRow.querySelector('.file-issue').querySelector('[data-keep-slot]').click();
  assert.equal(secRow.classList.contains('bad'), false);
  assert.equal(secRow.classList.contains('done'), true);
  assert.equal(ui.$('#runBtn').disabled, false);
});

test('failed run renders structured guidance card with Fix files in Setup button', async () => {
  const failedRun = {
    id: 'RUN-0004',
    label: 'Nov close',
    status: 'bad',
    plan_state: 'provisional',
    report_date: '2026-11-30',
    created: '2026-12-14T07:12:13Z',
    started: '2026-12-14T07:12:45Z',
    error: 'Secondary sales: 661 rows have an empty town',
    error_guidance: {
      slot: 'secondary',
      code: 'blank_town',
      title: '661 rows have an empty town',
      summary: 'Town-level run rates and transfer plans need a town name.',
      location: { sheet: 'Sheet1', column: 'area_name (city)', rows: 'rows 7–667' },
      steps: ['Filter blanks in Excel.', 'Upload the fixed file in Setup.'],
    },
  };
  const ui = mountOnboarding({ runs: [failedRun] });
  await tick();

  const html = ui.$('#runsT').html;
  assert.match(html, /Action needed/);
  assert.match(html, /661 rows have an empty town/);
  assert.match(html, /Sheet1/);
  assert.match(html, /rows 7–667/);
  assert.match(html, /What to do next/);
  assert.match(html, /Fix files in Setup/);
  assert.doesNotMatch(html, /Developer reference/);
});

test('developer-reference run failure renders technical reference card with Open FSNE log CTA', async () => {
  const devFailedRun = {
    id: 'RUN-0007',
    label: 'Dec close',
    status: 'bad',
    plan_state: 'provisional',
    report_date: '2026-12-31',
    created: '2026-12-14T07:12:13Z',
    started: '2026-12-14T07:12:45Z',
    error: 'An unexpected application error occurred during step 5 of 5: building the dashboard.',
    error_guidance: {
      audience: 'developer',
      slot: null,
      code: 'unexpected_pipeline_error',
      title: 'Unexpected error during step 5 of 5: building the dashboard',
      summary: 'This looks like an application error rather than a problem with your uploaded files.',
      technical: {
        step: 'Step 5 of 5: building the dashboard',
        error: 'ZeroDivisionError: division by zero',
      },
      steps: ['Click Open FSNE log below and share it with the developer.'],
    },
  };
  const ui = mountOnboarding({ runs: [devFailedRun] });
  await tick();

  const html = ui.$('#runsT').html;
  assert.match(html, /run-failure is-dev/);
  assert.match(html, /Developer reference/);
  assert.match(html, /ZeroDivisionError: division by zero/);
  assert.match(html, /Report to developer/);
  assert.match(html, /Open FSNE log/);
  assert.doesNotMatch(html, /Fix files in Setup/);
});

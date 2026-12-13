'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');
const TEMPLATE = fs.readFileSync(path.join(ROOT, 'ui', 'template.html'), 'utf8');
const ONBOARDING_JS = fs.readFileSync(path.join(ROOT, 'ui', 'onboarding.js'), 'utf8');

function extractPendingReportFn() {
  const start = TEMPLATE.indexOf('let pendingReportLoad,pendingReportReady=false;');
  const end = TEMPLATE.indexOf('// Uploads and run management work while the sample is prepared.', start);
  assert.ok(start > 0 && end > start, 'openPendingReport block must exist in ui/template.html');
  return TEMPLATE.slice(start, end);
}

function makeHarness({runId, runRevision, onReports = true, pendingUpgrade = true, fetchImpl}) {
  const elements = new Map();
  const getEl = sel => {
    if (!elements.has(sel)) {
      const classes = new Set(sel === '#v-reports' && onReports ? ['on'] : []);
      elements.set(sel, {
        textContent: '',
        innerHTML: '',
        hidden: false,
        onclick: null,
        classList: {
          contains: name => classes.has(name),
          add: name => classes.add(name),
          remove: name => classes.delete(name),
        },
      });
    }
    return elements.get(sel);
  };
  const storage = new Map();
  let reloads = 0;
  const ctx = {
    $: sel => getEl(sel),
    esc: s => String(s ?? '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
    ACTION_PLANS: ['rescue', 'rebalance', 'loading-watch'],
    curRep: 'status',
    RUN_ID: runId,
    RUN_REVISION: runRevision,
    STATUS: {_pending_upgrade: pendingUpgrade},
    rcApi: p => 'http://127.0.0.1:8770/fsne/api/' + p,
    fetch: fetchImpl,
    sessionStorage: {
      setItem: (k, v) => storage.set(k, String(v)),
      getItem: k => storage.get(k) ?? null,
      removeItem: k => storage.delete(k),
    },
    location: {
      reload: () => { reloads += 1; },
    },
  };
  vm.createContext(ctx);
  vm.runInContext(extractPendingReportFn(), ctx);
  return {ctx, getEl, storage, reloads: () => reloads};
}

test('openPendingReport requests live run overview with revision and preserves selected tab on reload', async () => {
  const urls = [];
  const harness = makeHarness({
    runId: 'RUN-0003',
    runRevision: 'rev-abc',
    onReports: true,
    fetchImpl: async url => {
      urls.push(url);
      return {ok: true, status: 200, json: async () => ({STATUS: {}})};
    },
  });
  harness.ctx.openPendingReport();
  await new Promise(r => setImmediate(r));
  assert.deepEqual(urls, ['http://127.0.0.1:8770/fsne/api/runs/RUN-0003/data/overview?revision=rev-abc']);
  assert.equal(harness.reloads(), 1);
  assert.deepEqual(
    JSON.parse(harness.storage.get('fsne.pending-report')),
    {runId: 'RUN-0003', rep: 'status'},
  );
  assert.equal(harness.getEl('#r-status').hidden, true);
  assert.equal(harness.getEl('#r-overview').hidden, false);
});

test('openPendingReport does not interrupt upload/onboarding when user leaves Reports while waiting', async () => {
  let resolveFetch;
  const harness = makeHarness({
    runId: 'RUN-0003',
    runRevision: 'rev-abc',
    onReports: true,
    fetchImpl: () => new Promise(resolve => { resolveFetch = resolve; }),
  });
  harness.ctx.openPendingReport();
  // User navigates back to Upload/Onboarding while report preparation runs.
  harness.getEl('#v-reports').classList.remove('on');
  resolveFetch({ok: true, status: 200, json: async () => ({STATUS: {}})});
  await new Promise(r => setImmediate(r));
  assert.equal(harness.reloads(), 0);

  // Returning to Reports immediately reloads into the prepared report without a second fetch.
  harness.getEl('#v-reports').classList.add('on');
  harness.ctx.curRep = 'move';
  harness.ctx.openPendingReport();
  assert.equal(harness.reloads(), 1);
  assert.deepEqual(
    JSON.parse(harness.storage.get('fsne.pending-report')),
    {runId: 'RUN-0003', rep: 'move'},
  );
});

test('openPendingReport surfaces backend error detail and wires Retry cleanly', async () => {
  let calls = 0;
  const harness = makeHarness({
    runId: 'RUN-0004',
    runRevision: null,
    onReports: true,
    fetchImpl: async () => {
      calls += 1;
      if (calls === 1) {
        return {ok: false, status: 500, json: async () => ({error: 'Worker exited 0xC0000005'})};
      }
      return {ok: true, status: 200, json: async () => ({STATUS: {}})};
    },
  });
  harness.ctx.openPendingReport();
  await new Promise(r => setImmediate(r));
  assert.equal(harness.reloads(), 0);
  assert.match(harness.getEl('#r-overview').innerHTML, /Worker exited 0xC0000005/);
  assert.equal(typeof harness.getEl('#retryPendingReport').onclick, 'function');

  harness.getEl('#retryPendingReport').onclick();
  await new Promise(r => setImmediate(r));
  assert.equal(calls, 2);
  assert.equal(harness.reloads(), 1);
});

test('openPendingReport stops infinite reload loops after 2 consecutive reloads for the same revision', async () => {
  const harness = makeHarness({
    runId: 'RUN-0005',
    runRevision: 'rev-loop',
    onReports: true,
    fetchImpl: async () => ({ok: false, status: 409, json: async () => ({error: 'changed'})}),
  });
  harness.ctx.openPendingReport();
  await new Promise(r => setImmediate(r));
  assert.equal(harness.reloads(), 1);

  harness.ctx.openPendingReport();
  await new Promise(r => setImmediate(r));
  assert.equal(harness.reloads(), 2);

  // Third consecutive reload for the same run + revision hits circuit breaker instead of looping.
  harness.ctx.openPendingReport();
  await new Promise(r => setImmediate(r));
  assert.equal(harness.reloads(), 2);
  assert.match(harness.getEl('#r-overview').innerHTML, /changed repeatedly while reloading/);
  assert.equal(typeof harness.getEl('#retryPendingReport').onclick, 'function');
});

test('template restores pending-report tab even when a 409 reload is still pending upgrade', () => {
  const earlyReturn = TEMPLATE.indexOf('if(!HAS_REPORT||STATUS._pending_upgrade)return;');
  const pendingRestore = TEMPLATE.indexOf("if(WIRE_SLICES&&STATUS._pending_upgrade){");
  assert.ok(pendingRestore > 0 && pendingRestore < earlyReturn, 'pending-report restore must run before _pending_upgrade early return');
});

test('onboarding guards empty STATUS.labels and does not reload page when classification_pending resolves', () => {
  assert.doesNotMatch(ONBOARDING_JS, /HAS_REPORT \? STATUS\.labels\.at\(-1\) \+ ' snapshot'/);
  assert.match(ONBOARDING_JS, /STATUS\.labels\?\.length/);
  assert.match(ONBOARDING_JS, /STATUS\?\._pending_upgrade/);
  assert.match(ONBOARDING_JS, /loadedRun\.classification_pending && !current\.classification_pending/);
  assert.match(ONBOARDING_JS, /runs\.some\(r => r\.classification_pending\)/);
});

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  hidden = false; disabled = false; checked = false; open = false; inert = false; textContent = ''; title = '';
  listeners = {};
  addEventListener(name, fn) { this.listeners[name] = fn; }
  setAttribute() {}
  focus() {}
  showModal() { this.open = true; }
  close() { this.open = false; }
  async click() { if (!this.disabled) await this.listeners.click?.(); }
}
const tick = async () => { for (let i = 0; i < 20; i++) await new Promise(setImmediate); };
function app(options = {}) {
  const selectors = ['#appQuit', '#appUpdate', '#appControlDialog', '#app', 'h2', '[data-app-summary]',
    '[data-app-detail]', '[data-app-error]', '[data-app-backup-row]', '[data-app-backup]', '[data-app-confirm]', '[data-app-cancel]'];
  const els = Object.fromEntries(selectors.map(key => [key, new Element()]));
  const $ = key => els[key];
  $('#appControlDialog').querySelector = $;
  const session = {app: 'fsne', instance: 'one', state: 'ready', revision: 7, build: '111111111111', update_available: true, operations: []};
  const plan = {token: 'approved', available: true, current: '111111111111', target: '222222222222', backup_required: false};
  const requests = [];
  let reloads = 0;
  const context = {
    document: {querySelector: $, activeElement: new Element(), title: '', readyState: options.readyState || 'loading'},
    window: {addEventListener() {}, FSNESaves: options.saves}, requestAnimationFrame: fn => fn(),
    location: {origin: 'https://example.test', pathname: '/mounted/fsne/index.html', reload: () => reloads++},
    AbortSignal, setTimeout: () => {},
    fetch: async (url, config) => {
      const body = config.body && JSON.parse(config.body);
      requests.push({url, config, body});
      const result = await options.respond?.(url, body, requests.length);
      if (result instanceof Error) throw result;
      return result || {ok: true, json: async () => body === undefined ? session : url.endsWith('/check-update') ? plan : {accepted: true}};
    },
  };
  vm.runInNewContext(fs.readFileSync('ui/app_controls.js', 'utf8'), context);
  return {$, session, plan, requests, reloads: () => reloads};
}

test('left-nav actions use the mounted API, confirmation and a session header; Cancel sends no shutdown', async () => {
  const a = app(); await tick();
  await a.$('#appQuit').click(); await tick();
  assert.equal(a.$('#appControlDialog').open, true);
  assert.equal(a.$('h2').textContent, 'Quit FSNE?');
  await a.$('[data-app-cancel]').click();
  assert.equal(a.$('#appControlDialog').open, false);
  assert.ok(a.requests.every(r => r.body === undefined));
  await a.$('#appQuit').click(); await tick();
  await a.$('[data-app-confirm]').click();
  const quit = a.requests.find(r => r.url.endsWith('/quit'));
  assert.equal(quit.url, 'https://example.test/mounted/fsne/api/app/quit');
  assert.equal(quit.config.headers['X-FSNE-Control'], 'one');
  assert.equal(quit.body.confirm, true);
  assert.equal(quit.body.confirm_active, true);
  assert.equal(quit.body.revision, 7);
  assert.equal(a.$('#app').inert, true);
});

test('active work is explained and Quit shows an inert screen after the accepted backend exits', async () => {
  let accepted = false;
  const a = app({respond: async url => {
    if (url.endsWith('/quit')) accepted = true;
    else if (accepted) return new Error('listener closed');
  }});
  a.session.operations = [{kind: 'settlement', phase: 'publishing'}];
  await tick(); await a.$('#appQuit').click(); await tick();
  assert.match(a.$('[data-app-summary]').textContent, /publication.*finish/);
  await a.$('[data-app-confirm]').click(); await tick();
  assert.equal(a.$('h2').textContent, 'FSNE has shut down');
  assert.equal(a.$('[data-app-cancel]').hidden, true);
});

test('an update needs backup consent, and Cancel never installs', async () => {
  const a = app(); a.plan.backup_required = true;
  await tick(); await a.$('#appUpdate').click(); await tick();
  assert.equal(a.$('[data-app-backup-row]').hidden, false);
  assert.equal(a.$('[data-app-confirm]').disabled, true);
  a.$('[data-app-backup]').checked = true;
  a.$('[data-app-backup]').listeners.change();
  assert.equal(a.$('[data-app-confirm]').disabled, false);
  await a.$('[data-app-cancel]').click();
  assert.ok(a.requests.every(r => !r.url.endsWith('/update')));
});

test('up-to-date and network errors leave the app usable', async () => {
  const a = app(); a.plan.available = false;
  await tick(); await a.$('#appUpdate').click(); await tick();
  assert.match(a.$('[data-app-summary]').textContent, /up to date/);
  assert.equal(a.$('[data-app-confirm]').hidden, true);
  await a.$('[data-app-cancel]').click();
  const b = app({respond: async url => url.endsWith('/check-update') ? {ok: false, json: async () => ({error: 'Offline'})} : undefined});
  await tick(); await b.$('#appUpdate').click(); await tick();
  assert.equal(b.$('[data-app-error]').textContent, 'Offline');
  assert.equal(b.$('[data-app-cancel]').disabled, false);
  assert.ok(b.requests.every(r => !r.url.endsWith('/update')));
});

test('accepted update carries the approved token and reloads only a new matching ready server', async () => {
  let accepted = false;
  const a = app({respond: async (url, body) => {
    if (url.endsWith('/update')) accepted = true;
    else if (body === undefined && accepted) return {ok: true, json: async () => ({instance: 'two', state: 'ready', revision: 7, build: '222222222222abcdef'})};
  }});
  await tick(); await a.$('#appUpdate').click(); await tick();
  await a.$('[data-app-confirm]').click(); await tick();
  assert.equal(a.requests.find(r => r.url.endsWith('/update')).body.token, 'approved');
  assert.equal(a.reloads(), 1);
});

test('lost update response offers status inspection and never resubmits blindly', async () => {
  let submitted = false;
  const a = app({respond: async (url, body) => {
    if (url.endsWith('/update')) { submitted = true; return new Error('connection lost'); }
    if (body === undefined && submitted) return new Error('restarting');
  }});
  await tick(); await a.$('#appUpdate').click(); await tick();
  await a.$('[data-app-confirm]').click(); await tick();
  assert.equal(a.$('[data-app-confirm]').textContent, 'Check status');
  assert.equal(a.$('[data-app-cancel]').disabled, true);
  await a.$('[data-app-confirm]').click(); await tick();
  assert.equal(a.requests.filter(r => r.url.endsWith('/update')).length, 1);
});

test('stale pages refuse a different backend and static pages disable server actions', async () => {
  const a = app(); await tick(); a.session.instance = 'new-server';
  // Replace the server response object without updating the session held by the page.
  const b = app({respond: async (_url, body, count) => count > 1 && body === undefined
    ? {ok: true, json: async () => ({instance: 'new-server'})} : undefined});
  await tick(); await b.$('#appQuit').click(); await tick();
  assert.match(b.$('[data-app-error]').textContent, /restarted.*Refresh/);
  assert.equal(b.$('[data-app-confirm]').hidden, true);
  const c = app({respond: async () => new Error('no API')}); await tick();
  assert.equal(c.$('#appQuit').disabled, true);
  assert.equal(c.$('#appUpdate').disabled, true);
});

test('a failed browser save stops Quit and Update before any lifecycle request', async () => {
  const a = app({saves: {flush: async () => { throw new Error('Draft settings were not saved: invalid month'); }}});
  await tick(); await a.$('#appQuit').click(); await tick();
  assert.match(a.$('[data-app-error]').textContent, /Draft settings were not saved/);
  assert.ok(a.requests.every(r => !r.url.endsWith('/quit') && !r.url.endsWith('/update')));
});

test('the page announces readiness once it has loaded', async () => {
  const loading = app(); await tick();
  assert.ok(loading.requests.every(r => !r.url.endsWith('/page-ready')));
  const a = app({readyState: 'complete'}); await tick();
  assert.ok(a.requests.some(r => r.url.endsWith('/page-ready')));
});

test('WebView2 skips rAF throttling and retries transient /page-ready failures', async () => {
  const selectors = ['#appQuit', '#appUpdate', '#appControlDialog', '#app', 'h2', '[data-app-summary]',
    '[data-app-detail]', '[data-app-error]', '[data-app-backup-row]', '[data-app-backup]', '[data-app-confirm]', '[data-app-cancel]'];
  const els = Object.fromEntries(selectors.map(key => [key, new Element()]));
  const $ = key => els[key];
  $('#appControlDialog').querySelector = $;
  const session = {app: 'fsne', instance: 'one', state: 'ready', revision: 7, build: '111111111111', update_available: true, operations: []};
  let pageReadyCalls = 0;
  let rafCalled = false;
  const timers = [];
  const context = {
    document: {querySelector: $, activeElement: new Element(), title: '', readyState: 'complete'},
    window: {addEventListener() {}, chrome: {webview: {postMessage() {}}}},
    requestAnimationFrame: () => { rafCalled = true; },
    location: {origin: 'https://example.test', pathname: '/fsne/', reload: () => {}},
    AbortSignal,
    setTimeout: fn => { timers.push(fn); },
    fetch: async (url, config) => {
      if (url.endsWith('/page-ready')) {
        pageReadyCalls++;
        if (pageReadyCalls === 1) throw new Error('server briefly busy');
        return {ok: true, json: async () => ({accepted: true})};
      }
      return {ok: true, json: async () => session};
    },
  };
  vm.runInNewContext(fs.readFileSync('ui/app_controls.js', 'utf8'), context);
  await tick();
  assert.equal(rafCalled, false);
  assert.equal(pageReadyCalls, 1);
  assert.equal(timers.length, 1);
  timers.shift()();
  await tick();
  assert.equal(pageReadyCalls, 2);
});

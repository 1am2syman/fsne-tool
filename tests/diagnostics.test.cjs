const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function browser(options = {}) {
  const listeners = {}, docListeners = {}, saved = options.saved || {};
  const storage = {getItem: key => saved[key] || null, setItem: (key, value) => { saved[key] = value; }};
  const requests = [], blobs = [], links = [];
  const elements = {};
  const element = () => ({listeners: {}, textContent: '', disabled: false, value: '', dataset: {}, children: [],
    addEventListener(name, fn) { this.listeners[name] = fn; }, showModal() { this.open = true; }, close() { this.open = false; },
    append(...items) { this.children.push(...items); }, replaceChildren() { this.children = []; }, setAttribute() {},
    click() { links.push(this); }, remove() {}});
  for (const name of ['appLog', 'diagnosticDialog', '[data-log-status]', '[data-log-download]', '[data-log-close]',
    '[data-log-copy]', '[data-log-refresh]', '[data-log-search]', '[data-log-pane]']) elements[name] = element();
  const tabs = ['overview', 'errors', 'activity', 'runs', 'system'].map(name => Object.assign(element(), {dataset: {logTab: name}}));
  elements.diagnosticDialog.querySelector = selector => elements[selector];
  elements.diagnosticDialog.querySelectorAll = () => tabs;
  const response = {ok: true, status: 200, headers: {get: () => 'request-one'}, json: async () => ({schema_version: 1, machine: {system: 'test'}})};
  const window = {addEventListener: (name, fn) => { (listeners[name] ||= []).push(fn); }, isSecureContext: true,
    fetch: async (...args) => { requests.push(args); if (options.error) throw options.error; return options.respond ? options.respond(...args) : options.response || response; }};
  const document = {readyState: 'loading', visibilityState: 'visible', documentElement: {dataset: {theme: 'light'}},
    addEventListener: (name, fn) => { docListeners[name] = fn; }, querySelector: () => ({id: 'v-onboarding'}),
    getElementById: name => elements[name], body: {append: () => {}, appendChild: () => {}},
    createElement: element};
  const context = {window, document, location: {hostname: options.hostname || 'example.test', href: 'https://example.test/mounted/fsne/?run=RUN-0001&token=private'},
    navigator: {userAgent: 'test', platform: 'test', language: 'en', languages: ['en'], onLine: true},
    console: Object.fromEntries(['log', 'info', 'debug', 'warn', 'error'].map(k => [k, () => {}])),
    sessionStorage: storage, localStorage: {}, crypto: {randomUUID: () => 'session-one'},
    performance: {now: () => 123, getEntriesByType: () => []}, screen: {}, devicePixelRatio: 1, innerWidth: 1440, innerHeight: 900,
    URL, AbortController, AbortSignal, Error, setInterval: () => {}, setTimeout: () => 1, clearTimeout: () => {},
    Blob: class { constructor(parts) { blobs.push(parts.join('')); } }};
  // Keep Node's global URL untouched.
  context.URL = class extends URL { static createObjectURL() { return 'blob:test'; } static revokeObjectURL() {} };
  vm.runInNewContext(fs.readFileSync('ui/diagnostics.js', 'utf8'), context);
  vm.runInNewContext(fs.readFileSync('ui/diagnostic_viewer.js', 'utf8'), context);
  return {window, document, context, elements, requests, response, saved, blobs, links, tabs,
    ready: () => docListeners.DOMContentLoaded(),
    emit: (name, event = {}) => { for (const fn of listeners[name] || []) fn(event); }};
}

test('early errors, rejected promises, console and requests are exported with timings and sanitized paths', async () => {
  const b = browser();
  b.emit('error', {message: 'broken password=private', filename: 'https://example.test/app.js?token=private', error: new Error('boom')});
  b.emit('unhandledrejection', {reason: new Error('promise failure')});
  b.context.console.error('token=private', {workbook: 'PRIVATE_WORKBOOK'});
  const response = await b.window.fetch('/api/runs?token=private');
  assert.equal(response, b.response);
  const report = await b.window.fsneDiagnostics.report();
  assert.equal(report.server_available, true);
  assert.equal(report.browser.run, 'RUN-0001');
  for (const kind of ['error', 'promise_error', 'console_error', 'request']) assert.ok(report.browser.events.some(e => e.kind === kind));
  assert.ok(report.browser.events.some(e => e.kind === 'request' && e.status === 200 && e.elapsed_ms === 0 && e.request_id === 'request-one'));
  const text = JSON.stringify(report);
  assert.doesNotMatch(text, /private|PRIVATE_WORKBOOK/);
});

test('network errors keep their original identity and offline export still downloads browser evidence', async () => {
  const error = new Error('Backend unavailable');
  const b = browser({error});
  await assert.rejects(b.window.fetch('/api/runs'), err => err === error);
  b.ready();
  b.elements.appLog.listeners.click();
  assert.equal(b.elements.diagnosticDialog.open, true);
  await new Promise(setImmediate);
  await b.elements['[data-log-download]'].listeners.click();
  assert.equal(b.links.length, 1);
  assert.match(b.links[0].download, /^fsne-log-.*\.json$/);
  assert.equal(b.elements['[data-log-download]'].disabled, false);
  const report = JSON.parse(b.blobs[0]);
  assert.equal(report.server_available, false);
  assert.equal(report.server, null);
  assert.match(report.server_error, /Backend unavailable/);
  assert.ok(report.browser.events.some(e => e.kind === 'network_error'));
});

test('HTTP failures record status without consuming the response body', async () => {
  let consumed = false;
  const response = {ok: false, status: 503, json: async () => { consumed = true; return {}; }};
  const b = browser({response});
  assert.equal(await b.window.fetch(new URL('https://example.test/api/test')), response);
  assert.equal(consumed, false);
  const data = await b.window.fsneDiagnostics.report();
  assert.match(data.server_error, /503/);
  assert.ok(data.browser.events.some(e => e.kind === 'request_error' && e.status === 503));
});

test('recent evidence survives a reload and the recorder stays bounded', async () => {
  const saved = {};
  const b = browser({saved});
  b.emit('error', {message: 'before reload'});
  const next = browser({saved});
  for (let i = 0; i < 1100; i++) next.context.console.log('event ' + i);
  const data = await next.window.fsneDiagnostics.report();
  assert.equal(data.browser.events.length, 1000);
  assert.ok(data.browser.events_dropped > 0);
  const reloaded = browser({saved});
  assert.ok((await reloaded.window.fsneDiagnostics.report()).browser.events.some(e => e.message === 'before reload'));
});

test('Copy log sends a browser snapshot to the native file clipboard route, never text clipboard', async () => {
  const b = browser({hostname: '127.0.0.1', respond: async url => ({ok: true, status: 200, json: async () =>
    String(url).endsWith('/copy-log') ? {copied: true, filename: 'fsne-log.json'} :
    String(url).endsWith('/api/app') ? {instance: 'control-secret'} : {schema_version: 1, machine: {system: 'Windows'}}})});
  b.ready(); b.elements.appLog.listeners.click(); await new Promise(setImmediate);
  assert.equal(b.elements['[data-log-copy]'].disabled, false);
  await b.elements['[data-log-copy]'].listeners.click();
  const request = b.requests.find(([url]) => String(url).endsWith('/copy-log'));
  assert.equal(request[1].headers['X-FSNE-Control'], 'control-secret');
  assert.ok(JSON.parse(request[1].body).browser.events.length > 0);
  assert.match(b.elements['[data-log-status]'].textContent, /file copied.*Ctrl\+V/);
  assert.equal(b.context.navigator.clipboard, undefined);
});

test('viewer search and section changes retain the complete report for exports', async () => {
  const b = browser(); b.ready(); b.elements.appLog.listeners.click(); await new Promise(setImmediate);
  for (const tab of b.tabs) { tab.listeners.click(); assert.ok(b.elements['[data-log-pane]'].children.length); }
  b.elements['[data-log-search]'].value = 'nonexistent-unique-value';
  b.elements['[data-log-search]'].listeners.input();
  await b.elements['[data-log-download]'].listeners.click();
  assert.ok(JSON.parse(b.blobs[0]).browser.events.length > 0);
  assert.equal(b.elements['[data-log-copy]'].disabled, true);
});

test('a malformed successful diagnostic response becomes an explicit partial report', async () => {
  const b = browser({response: {ok: true, status: 200, json: async () => ({unexpected: true})}});
  const data = await b.window.fsneDiagnostics.report();
  assert.equal(data.server_available, false);
  assert.match(data.server_error, /Unsupported/);
});

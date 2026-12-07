const test = require('node:test');
const assert = require('node:assert/strict');
const globalExport = require('../ui/global_export.js');

class FakeButton {
  constructor(label) {
    this.disabled = false;
    this.title = '';
    this.attrs = {};
    this.listeners = {};
    this.span = { textContent: label };
  }
  querySelector(sel) { return sel === 'span' ? this.span : null; }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  async click() { if (!this.disabled && this.listeners.click) await this.listeners.click(); }
}

function makeDoc(buttons) {
  const clicks = [];
  return {
    clicks,
    querySelectorAll(sel) { return sel === '[data-global-export]' ? buttons : []; },
    createElement(tag) {
      assert.equal(tag, 'a');
      const link = { href: '', download: '', click() { clicks.push({ href: this.href, download: this.download }); } };
      return link;
    },
  };
}

test('exportUrl handles mounted prefixes, index.html, and optional run IDs', () => {
  assert.equal(
    globalExport.exportUrl('RUN-0009', { origin: 'https://host.ts.net', pathname: '/fsne-export/' }),
    'https://host.ts.net/fsne-export/api/runs/RUN-0009/export.xlsx',
  );
  assert.equal(
    globalExport.exportUrl(null, { origin: 'https://host.ts.net', pathname: '/fsne-export/index.html' }),
    'https://host.ts.net/fsne-export/api/export.xlsx',
  );
  assert.equal(
    globalExport.exportUrl(null, { origin: 'http://127.0.0.1:8770', pathname: '/' }),
    'http://127.0.0.1:8770/api/export.xlsx',
  );
});

test('parseFilename extracts quoted, bare, and RFC5987 filenames', () => {
  assert.equal(globalExport.parseFilename('attachment; filename="fsne-reports-RUN-0001-2026-08-31.xlsx"'), 'fsne-reports-RUN-0001-2026-08-31.xlsx');
  assert.equal(globalExport.parseFilename('attachment; filename=sample.xlsx'), 'sample.xlsx');
  assert.equal(globalExport.parseFilename("attachment; filename*=UTF-8''fsne%20all.xlsx"), 'fsne all.xlsx');
  assert.equal(globalExport.parseFilename(null), 'fsne-reports.xlsx');
});

test('attach disables buttons without a report or under file: protocol', () => {
  const b1 = new FakeButton('Export all (.xlsx)');
  globalExport.attach(makeDoc([b1]), { HAS_REPORT: false, RUN_ID: null }, {
    location: { protocol: 'http:', origin: 'http://127.0.0.1:8770', pathname: '/' },
    fetch: async () => { throw new Error('should not fetch'); },
  });
  assert.equal(b1.disabled, true);
  assert.match(b1.title, /Complete a run/);

  const b2 = new FakeButton('Export all (.xlsx)');
  globalExport.attach(makeDoc([b2]), { HAS_REPORT: true, RUN_ID: null }, {
    location: { protocol: 'file:', origin: 'null', pathname: '/tmp/index.html' },
    fetch: async () => { throw new Error('should not fetch'); },
  });
  assert.equal(b2.disabled, true);
  assert.match(b2.title, /live FSNE app/);
});

test('attach flushes saves, locks buttons while exporting, and downloads the xlsx blob', async () => {
  const b1 = new FakeButton('Export all (.xlsx)');
  const b2 = new FakeButton('Export all (.xlsx)');
  const doc = makeDoc([b1, b2]);
  const toasts = [];
  let flushed = 0;
  let revoked = [];
  let resolveFetch;
  const fetchPromise = new Promise(r => { resolveFetch = r; });

  const ctrl = globalExport.attach(
    doc,
    { HAS_REPORT: true, RUN_ID: 'RUN-0003', toast: msg => toasts.push(msg) },
    {
      location: { protocol: 'https:', origin: 'https://host.ts.net', pathname: '/fsne-export/' },
      saves: { flush: async () => { flushed += 1; } },
      URL: {
        createObjectURL: () => 'blob:xlsx-1',
        revokeObjectURL: u => revoked.push(u),
      },
      fetch: async url => {
        assert.equal(url, 'https://host.ts.net/fsne-export/api/runs/RUN-0003/export.xlsx');
        return fetchPromise;
      },
    },
  );

  const pending = ctrl.exportAll();
  // Wait for flush microtask so busy state is active
  await new Promise(setImmediate);
  assert.equal(b1.disabled, true);
  assert.equal(b2.disabled, true);
  assert.equal(b1.span.textContent, 'Exporting…');
  // Second concurrent call is ignored
  assert.equal(await ctrl.exportAll(), false);

  resolveFetch({
    ok: true,
    headers: new Headers({ 'Content-Disposition': 'attachment; filename="fsne-reports-RUN-0003-2026-08-31.xlsx"' }),
    blob: async () => new Blob(['xlsx-bytes']),
  });
  assert.equal(await pending, true);

  assert.equal(flushed, 1);
  assert.equal(b1.disabled, false);
  assert.equal(b2.disabled, false);
  assert.equal(b1.span.textContent, 'Export all (.xlsx)');
  assert.deepEqual(doc.clicks, [{ href: 'blob:xlsx-1', download: 'fsne-reports-RUN-0003-2026-08-31.xlsx' }]);
  assert.deepEqual(revoked, ['blob:xlsx-1']);
  assert.ok(toasts.some(t => t.includes('fsne-reports-RUN-0003-2026-08-31.xlsx')));
});

test('attach surfaces server JSON error messages via toast and restores buttons', async () => {
  const b1 = new FakeButton('Export all (.xlsx)');
  const doc = makeDoc([b1]);
  const toasts = [];

  const ctrl = globalExport.attach(
    doc,
    { HAS_REPORT: true, RUN_ID: null, toast: msg => toasts.push(msg) },
    {
      location: { protocol: 'http:', origin: 'http://127.0.0.1:8770', pathname: '/' },
      saves: null,
      URL: { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} },
      fetch: async () => ({
        ok: false,
        status: 404,
        json: async () => ({ error: 'No report data available to export' }),
      }),
    },
  );

  assert.equal(await ctrl.exportAll(), false);
  assert.equal(b1.disabled, false);
  assert.equal(doc.clicks.length, 0);
  assert.ok(toasts.includes('No report data available to export'));
});

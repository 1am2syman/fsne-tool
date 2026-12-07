/* Global multi-sheet Excel export: downloads every report as sheets in one .xlsx workbook. */
(() => {
  function apiBase(loc = window.location) {
    const pathname = (loc?.pathname || '/').replace(/\/index\.html$/, '').replace(/\/?$/, '/');
    return (loc?.origin || '') + pathname;
  }

  function exportUrl(runId, loc = window.location) {
    const rel = runId ? `api/runs/${encodeURIComponent(runId)}/export.xlsx` : 'api/export.xlsx';
    return apiBase(loc) + rel;
  }

  function parseFilename(disposition, fallback = 'fsne-reports.xlsx') {
    if (!disposition) return fallback;
    const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
    if (utf8) {
      try { return decodeURIComponent(utf8[1].trim()); } catch { /* fall through */ }
    }
    const quoted = /filename="([^"]+)"/i.exec(disposition);
    if (quoted) return quoted[1].trim();
    const bare = /filename=([^;]+)/i.exec(disposition);
    if (bare) return bare[1].trim();
    return fallback;
  }

  function attach(root = document, ui = window.__FSNE_UI__, env = {}) {
    const buttons = Array.from(root.querySelectorAll('[data-global-export]'));
    if (!buttons.length) return { exportAll: async () => false };

    const win = typeof window !== 'undefined' ? window : globalThis;
    const loc = env.location || win.location;
    const fetchFn = env.fetch || (typeof win.fetch === 'function' ? win.fetch.bind(win) : null);
    const toast = ui?.toast || (() => {});
    const hasReport = Boolean(ui?.HAS_REPORT);
    const runId = ui?.RUN_ID || null;
    const saves = env.saves !== undefined ? env.saves : win.FSNESaves;
    const urlApi = env.URL || win.URL;
    const defaultLabels = new Map(buttons.map(btn => [btn, btn.querySelector('span')?.textContent || btn.textContent.trim()]));
    let busy = false;

    const isHttp = loc?.protocol === 'http:' || loc?.protocol === 'https:';

    function syncState() {
      for (const btn of buttons) {
        const label = btn.querySelector('span');
        if (!hasReport) {
          btn.disabled = true;
          btn.title = 'Complete a run to export reports';
        } else if (!isHttp) {
          btn.disabled = true;
          btn.title = 'Open the live FSNE app to export all reports to Excel';
        } else {
          btn.disabled = busy;
          btn.setAttribute('aria-busy', String(busy));
          if (label) label.textContent = busy ? 'Exporting…' : defaultLabels.get(btn);
          btn.title = busy
            ? 'Building Excel workbook…'
            : 'Export every report as sheets in one Excel (.xlsx) workbook';
        }
      }
    }

    async function exportAll() {
      if (busy) return false;
      if (!hasReport) {
        toast('Complete a run to export reports');
        return false;
      }
      if (!isHttp) {
        toast('Open the live FSNE app to export all reports to Excel');
        return false;
      }
      busy = true;
      syncState();
      toast('Building Excel workbook for all reports…');
      try {
        if (saves?.flush) {
          try { await saves.flush(); } catch { /* Export still proceeds with saved server state. */ }
        }
        const response = await fetchFn(exportUrl(runId, loc), { method: 'GET', cache: 'no-store' });
        if (!response.ok) {
          let message = `Export failed (HTTP ${response.status})`;
          try {
            const payload = await response.json();
            if (payload?.error) message = payload.error;
          } catch { /* Non-JSON error body; keep status message. */ }
          throw new Error(message);
        }
        const blob = await response.blob();
        const filename = parseFilename(response.headers?.get?.('Content-Disposition'));
        const href = urlApi.createObjectURL(blob);
        try {
          const link = root.createElement('a');
          link.href = href;
          link.download = filename;
          link.click();
        } finally {
          urlApi.revokeObjectURL(href);
        }
        toast(`Exported all reports to ${filename}`);
        return true;
      } catch (error) {
        toast(error?.message || 'Could not export Excel workbook');
        return false;
      } finally {
        busy = false;
        syncState();
      }
    }

    for (const btn of buttons) {
      btn.addEventListener('click', () => { void exportAll(); });
    }
    syncState();
    return { exportAll };
  }

  const api = { apiBase, exportUrl, parseFilename, attach };
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  } else {
    window.FSNEGlobalExport = api;
    attach();
  }
})();

/* Independent troubleshooting viewer; text-only rendering of diagnostic data. */
(() => {
  'use strict';
  document.addEventListener('DOMContentLoaded', () => {
    const dialog = document.getElementById('diagnosticDialog'), button = document.getElementById('appLog');
    if (!dialog || !button) return;
    const find = selector => dialog.querySelector(selector);
    const pane = find('[data-log-pane]'), status = find('[data-log-status]'), search = find('[data-log-search]');
    const download = find('[data-log-download]'), copy = find('[data-log-copy]'), refresh = find('[data-log-refresh]');
    const tabs = [...dialog.querySelectorAll('[data-log-tab]')];
    let data = null, tab = 'overview', busy = false;
    const node = (tag, text, className) => {
      const element = document.createElement(tag);
      if (text !== undefined) element.textContent = String(text);
      if (className) element.className = className;
      return element;
    };
    const pretty = value => JSON.stringify(value, null, 2);
    const matches = value => !search.value.trim() || JSON.stringify(value).toLowerCase().includes(search.value.trim().toLowerCase());
    const localWindows = () => data?.server?.machine?.system === 'Windows' && ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
    const allEvents = () => [...(data?.browser?.events || []).map(event => ({source: 'Browser', ...event})),
      ...(data?.server?.events || []).map(event => ({source: 'Server', ...event}))].sort((a, b) => String(b.time).localeCompare(String(a.time)));
    const errors = () => allEvents().filter(event => /error|warn|rejection/.test(event.kind) || event.status >= 400);
    function section(title, value) {
      if (!matches({title, value})) return;
      const block = node('section', undefined, 'log-section');
      block.append(node('h3', title), node('pre', typeof value === 'string' ? value : pretty(value)));
      pane.append(block);
    }
    function overview() {
      const server = data.server || {}, machine = server.machine || {};
      const facts = [
        ['Backend', data.server_available ? server.lifecycle?.state || 'Connected' : 'Unreachable'],
        ['Errors & warnings', errors().length], ['Recent events', allEvents().length],
        ['Operating system', [machine.system, machine.release, machine.architecture].filter(Boolean).join(' ') || 'Server unavailable'],
        ['App build', server.app?.build?.slice(0, 12) || 'Unavailable'],
        ['CPU cores', machine.cpu_count ?? 'Unavailable'],
      ];
      const grid = node('div', undefined, 'log-facts');
      for (const [label, value] of facts.filter(matches)) {
        const card = node('div'); card.append(node('small', label), node('strong', value)); grid.append(card);
      }
      pane.append(grid);
      if (data.server_error) section('Server connection', data.server_error);
      if (Object.keys(server.collection_errors || {}).length) section('Collection problems', server.collection_errors);
      section('Capture details', {generated_at: data.generated_at, browser_session: data.browser?.session,
        server_uptime_seconds: server.uptime_seconds, browser_events_dropped: data.browser?.events_dropped,
        server_events_dropped: server.events_dropped, limits: server.limits,
        note: 'Newest activity appears first. Browser activity begins when the page opens; server health is sampled every minute. Logs rotate and old entries can be truncated.'});
    }
    function activity(events) {
      const table = node('table', undefined, 'log-events'), head = node('thead'), header = node('tr');
      for (const title of ['Time (UTC)', 'Source', 'Event', 'Details']) header.append(node('th', title));
      head.append(header); table.append(head);
      const body = node('tbody');
      for (const event of events.filter(matches)) {
        const {time, source, kind, ...detail} = event, row = node('tr');
        const timestamp = Number.isNaN(Date.parse(time)) ? String(time || '') : new Date(time).toISOString();
        row.append(node('td', timestamp.replace('T', ' ').replace('Z', '')), node('td', source), node('td', kind));
        const cell = node('td'); cell.append(node('pre', pretty(detail))); row.append(cell); body.append(row);
      }
      table.append(body); pane.append(table);
      if (!body.children.length) pane.append(node('p', 'No matching events in this capture.', 'log-empty'));
    }
    function render() {
      pane.replaceChildren();
      for (const item of tabs) item.setAttribute('aria-pressed', String(item.dataset.logTab === tab));
      if (!data) { pane.append(node('p', 'Collecting diagnostics…', 'log-empty')); return; }
      if (tab === 'overview') overview();
      else if (tab === 'activity') activity(allEvents());
      else if (tab === 'errors') {
        if (data.server_error) section('Server connection', data.server_error);
        if (Object.keys(data.server?.collection_errors || {}).length) section('Collection problems', data.server.collection_errors);
        activity(errors());
      } else if (tab === 'runs') {
        section('Run status', data.server?.runs || 'No server run information available.');
        for (const log of data.server?.logs || []) {
          if (!matches(log)) continue;
          const details = node('details', undefined, 'log-section');
          details.append(node('summary', log.path + (log.truncated ? ' · latest portion' : '')),
            node('pre', log.text || log.error || 'Empty log'));
          pane.append(details);
        }
      } else {
        for (const [key, value] of Object.entries(data.server || {})) {
          if (!['events', 'logs', 'runs'].includes(key)) section(key.replaceAll('_', ' '), value);
        }
        const {events: _events, resources, ...browser} = data.browser || {};
        section('Browser & display', browser);
        section('Resource timing', resources || []);
      }
      pane.scrollTop = 0;
    }
    async function collect() {
      data = await window.fsneDiagnostics.report();
      render();
      return data;
    }
    function setBusy(value) {
      busy = value;
      download.disabled = refresh.disabled = value;
      copy.disabled = value || !localWindows();
      copy.title = localWindows() ? 'Copy the JSON file for pasting as an attachment' : 'File copying is available in the local Windows app. Use Download log here.';
    }
    async function perform(action) {
      if (busy) return;
      setBusy(true);
      status.textContent = 'Collecting app, browser and machine diagnostics…';
      try { await action(); }
      catch (error) { status.textContent = error.message || String(error); }
      finally { setBusy(false); }
    }
    button.addEventListener('click', () => {
      dialog.showModal();
      perform(async () => { await collect(); status.textContent = 'Captured ' + new Date(data.generated_at).toLocaleTimeString() + ' · recording continues · refresh for the latest events.'; });
    });
    find('[data-log-close]').addEventListener('click', () => dialog.close());
    refresh.addEventListener('click', () => perform(async () => { await collect(); status.textContent = 'Log refreshed. Newest activity appears first.'; }));
    search.addEventListener('input', render);
    for (const item of tabs) item.addEventListener('click', () => { tab = item.dataset.logTab; render(); });
    download.addEventListener('click', () => perform(async () => {
      await collect();
      const blob = new Blob([pretty(data)], {type: 'application/json'});
      const url = URL.createObjectURL(blob), link = document.createElement('a');
      link.href = url; link.download = 'fsne-log-' + new Date().toISOString().replace(/[:.]/g, '-') + '.json';
      document.body.appendChild(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      status.textContent = data.server_available ? 'Log downloaded. Send the JSON file with a short description of the problem.' :
        'Browser log downloaded. The server could not be reached: ' + data.server_error;
    }));
    copy.addEventListener('click', () => perform(async () => {
      await collect();
      if (!localWindows()) throw new Error('Copying a file requires the local Windows app. Use Download log here.');
      const appResponse = await window.fetch(new URL('api/app', location.href), {cache: 'no-store'});
      if (!appResponse.ok) throw new Error('Could not connect to the app clipboard service.');
      const app = await appResponse.json();
      const response = await window.fetch(new URL('api/app/copy-log', location.href), {
        method: 'POST', headers: {'Content-Type': 'application/json', 'X-FSNE-Control': app.instance},
        body: JSON.stringify({browser: data.browser}), signal: AbortSignal.timeout(20000)});
      const result = await response.json();
      if (!response.ok || !result.copied) throw new Error(result.error || 'The file could not be copied.');
      status.textContent = 'Log file copied. Paste it into a chat or folder with Ctrl+V. ' + result.filename;
    }));
    setBusy(false);
  });
})();

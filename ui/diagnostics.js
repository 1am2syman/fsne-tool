/* Starts in <head>, independently of report initialization. No form values or bodies. */
(() => {
  'use strict';
  const LIMIT = 1000, STORAGE = 'fsne.diagnostics.v1';
  const session = typeof crypto.randomUUID === 'function' ? crypto.randomUUID() : String(Date.now());
  const events = [];
  let dropped = 0;
  const clean = value => String(value).slice(0, 8000)
    .replace(/(["']?(?:password|passwd|token|secret|authorization|api[_-]?key|cookie|instance_nonce|x-fsne-control)["']?\s*[:=]\s*)(?:Bearer\s+)?(?:["'][^"'\r\n]*["']|[^\s,;}]+)/gi, '$1[redacted]')
    .replace(/(https?:\/\/)[^\s/@]+@/gi, '$1[redacted]@')
    .replace(/([?&](?:token|key|secret|password|code|signature|access_token)=)[^\s&#"']+/gi, '$1[redacted]');
  const urlPath = value => {
    try { const url = new URL(value, location.href); return url.origin + url.pathname; }
    catch { return '[invalid URL]'; }
  };
  let dirty = false;
  const save = () => {
    if (!dirty) return;
    dirty = false;
    try { sessionStorage.setItem(STORAGE, JSON.stringify({events: events.slice(-300), dropped: dropped + Math.max(0, events.length - 300)})); }
    catch { /* Recording continues when storage is unavailable. */ }
  };
  const record = (kind, detail = {}) => {
    events.push({time: new Date().toISOString(), session, kind, ...detail});
    if (events.length > LIMIT) { events.shift(); dropped++; }
    dirty = true;
    if (kind.includes('error') || kind === 'pagehide') save();
  };
  try {
    const previous = JSON.parse(sessionStorage.getItem(STORAGE) || 'null');
    if (previous && Array.isArray(previous.events)) {
      events.push(...previous.events.slice(-300));
      dropped = Number(previous.dropped) || 0;
    }
  } catch { /* Corrupt or disabled session storage cannot break the app. */ }
  window.addEventListener('error', event => {
    const target = event.target;
    record('error', {message: clean(event.message || 'Resource failed to load'),
      source: urlPath(event.filename || (target && (target.src || target.href)) || location.href),
      line: event.lineno, column: event.colno, stack: clean(event.error && event.error.stack || '')});
  }, true);
  window.addEventListener('unhandledrejection', event => record('promise_error', {
    message: clean(event.reason && event.reason.message || event.reason), stack: clean(event.reason && event.reason.stack || '')}));
  for (const level of ['debug', 'info', 'log', 'warn', 'error']) {
    const original = console[level];
    console[level] = function (...args) {
      try {
        // Objects can contain workbook records or secrets; record only their type.
        record('console_' + level, {message: args.map(v => v instanceof Error ? clean(v.stack || v.message) :
          v !== null && typeof v === 'object' ? '[object omitted]' : clean(v)).join(' ').slice(0, 8000)});
      } catch { /* Diagnostics must preserve console behavior. */ }
      return original.apply(console, args);
    };
  }
  const nativeFetch = window.fetch;
  window.fetch = async function (...args) {
    const input = args[0], options = args[1] || {};
    const path = urlPath(typeof input === 'string' || input instanceof URL ? input : input.url);
    const method = String(options.method || input.method || 'GET').toUpperCase();
    const started = performance.now();
    record('request_start', {method, path});
    try {
      const response = await nativeFetch.apply(window, args);
      record(response.ok ? 'request' : 'request_error', {method, path, status: response.status,
        request_id: response.headers?.get('X-FSNE-Request-ID'), elapsed_ms: Math.round(performance.now() - started)});
      return response;
    } catch (error) {
      record('network_error', {method, path, elapsed_ms: Math.round(performance.now() - started), message: clean(error && error.message || error)});
      throw error;
    }
  };
  document.addEventListener('click', event => {
    const target = event.target && event.target.closest && event.target.closest('button,a,summary,[role="tab"]');
    if (target) record('click', {tag: target.tagName, id: target.id, view: target.dataset.view,
      report: target.dataset.r, action: target.getAttribute('aria-label') ? clean(target.getAttribute('aria-label')) : undefined});
  }, true);
  document.addEventListener('change', event => {
    const target = event.target;
    if (target) record('change', {tag: target.tagName, id: target.id, type: target.type});
  }, true);
  for (const name of ['online', 'offline', 'pageshow', 'pagehide']) window.addEventListener(name, () => record(name));
  document.addEventListener('visibilitychange', () => { record('visibility', {state: document.visibilityState}); save(); });
  window.addEventListener('pagehide', save);
  setInterval(save, 15000);
  record('page_start', {path: urlPath(location.href), ready_state: document.readyState});

  function browserSnapshot() {
    const connection = navigator.connection;
    let storageKeys;
    try { storageKeys = {local: Object.keys(localStorage), session: Object.keys(sessionStorage).filter(k => k !== STORAGE)}; }
    catch (error) { storageKeys = {error: clean(error.message)}; }
    const run = new URL(location.href).searchParams.get('run');
    return {generated_at: new Date().toISOString(), session, path: urlPath(location.href),
      run: /^RUN-\d+$/.test(run || '') ? run : null, user_agent: navigator.userAgent, platform: navigator.platform,
      language: navigator.language, languages: navigator.languages, online: navigator.onLine,
      cookies_enabled: navigator.cookieEnabled, hardware_concurrency: navigator.hardwareConcurrency,
      device_memory_gb: navigator.deviceMemory, secure_context: window.isSecureContext,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone, timezone_offset_minutes: new Date().getTimezoneOffset(),
      screen: {width: screen.width, height: screen.height, available_width: screen.availWidth, available_height: screen.availHeight, pixel_ratio: devicePixelRatio},
      viewport: {width: innerWidth, height: innerHeight}, visibility: document.visibilityState,
      theme: document.documentElement.dataset.theme, active_view: document.querySelector('.view.on')?.id,
      storage_keys: storageKeys, memory: performance.memory ? {used_js_heap: performance.memory.usedJSHeapSize, total_js_heap: performance.memory.totalJSHeapSize, heap_limit: performance.memory.jsHeapSizeLimit} : null,
      connection: connection ? {type: connection.effectiveType, downlink: connection.downlink, rtt: connection.rtt, save_data: connection.saveData} : null,
      navigation: performance.getEntriesByType('navigation').map(entry => ({type: entry.type, duration_ms: entry.duration,
        response_start_ms: entry.responseStart, dom_ready_ms: entry.domContentLoadedEventEnd, load_ms: entry.loadEventEnd, transfer_bytes: entry.transferSize})),
      resources: performance.getEntriesByType('resource').slice(-150).map(entry => ({path: urlPath(entry.name), type: entry.initiatorType,
        duration_ms: Math.round(entry.duration), transfer_bytes: entry.transferSize, decoded_bytes: entry.decodedBodySize})),
      events: events.slice(), events_dropped: dropped, event_limit: LIMIT};
  }

  async function report() {
    let server = null, serverError = null;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await window.fetch(new URL('api/diagnostics', location.href), {signal: controller.signal, cache: 'no-store'});
      if (!response.ok) throw new Error('Server returned HTTP ' + response.status);
      server = await response.json();
      if (server.schema_version !== 1) throw new Error('Unsupported diagnostic response');
    } catch (error) {
      server = null;
      serverError = clean(error && error.message || error);
    } finally { clearTimeout(timeout); }
    return {app: 'FSNE', schema_version: 1, generated_at: new Date().toISOString(),
      server_available: server !== null, server_error: serverError, browser: browserSnapshot(), server};
  }

  // The viewer also works when the main application script fails.
  window.fsneDiagnostics = Object.freeze({report});
})();

/* Application lifecycle controls. URLs follow the app's mounted path. */
(() => {
  const quit = document.querySelector('#appQuit');
  const update = document.querySelector('#appUpdate');
  const dialog = document.querySelector('#appControlDialog');
  const title = dialog.querySelector('h2');
  const summary = dialog.querySelector('[data-app-summary]');
  const detail = dialog.querySelector('[data-app-detail]');
  const error = dialog.querySelector('[data-app-error]');
  const backupRow = dialog.querySelector('[data-app-backup-row]');
  const backup = dialog.querySelector('[data-app-backup]');
  const confirm = dialog.querySelector('[data-app-confirm]');
  const cancel = dialog.querySelector('[data-app-cancel]');
  const base = location.pathname.replace(/\/index\.html$/, '').replace(/\/?$/, '/');
  let session = null, action = null, plan = null, pending = false, handedOff = false, uncertain = false;
  let previousFocus = null, revision = null;
  const status = () => request('');

  async function request(path, body) {
    const response = await fetch(location.origin + base + 'api/app' + path, {
      method: body === undefined ? 'GET' : 'POST', cache: 'no-store',
      headers: body === undefined ? {} : {'Content-Type': 'application/json', 'X-FSNE-Control': session?.instance || ''},
      ...(body === undefined ? {} : {body: JSON.stringify(body)}),
      signal: AbortSignal.timeout(path === '/check-update' ? 70000 : 20000),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'The request failed.');
    return result;
  }

  function busy(value) {
    pending = value;
    cancel.disabled = value;
    backup.disabled = value;
    confirm.disabled = value || (action === 'update' && plan?.backup_required && !backup.checked);
    dialog.setAttribute('aria-busy', String(value));
  }

  function close() {
    if (pending || handedOff || uncertain) return;
    dialog.close();
    previousFocus?.focus();
  }
  cancel.addEventListener('click', close);
  dialog.addEventListener('cancel', event => {event.preventDefault(); close();});
  backup.addEventListener('change', () => busy(false));

  function stopped() {
    handedOff = true;
    document.querySelector('#app').inert = true;
    document.title = 'FSNE — Shut down';
    title.textContent = 'FSNE is shutting down';
    summary.textContent = 'Active work is stopping. File publication already in progress will finish before the server exits.';
    detail.textContent = 'Saved reports and accepted uploads are kept.';
    error.textContent = '';
    backupRow.hidden = true;
    confirm.hidden = true;
    cancel.hidden = true;
    busy(true);
    void waitForQuit();
  }

  async function waitForQuit() {
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline) {
      try {
        const current = await status();
        if (current.instance !== session.instance) {
          title.textContent = 'FSNE restarted in another window';
          summary.textContent = 'Refresh this page to reconnect to the new server.';
          return;
        }
      } catch {
        title.textContent = 'FSNE has shut down';
        summary.textContent = 'You can close this window. Open FSNE from its shortcut or start command when you need it again.';
        return;
      }
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
    summary.textContent = 'FSNE is still finishing active work. Wait for it to exit before reopening.';
  }

  async function waitForRestart() {
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline) {
      try {
        const current = await status();
        if (current.instance !== session.instance && current.state === 'ready' && current.build.startsWith(plan.target)) {
          location.reload();
          return;
        }
      } catch { /* The listener disappears while the runtime is replaced. */ }
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
    busy(false);
    cancel.disabled = true;
    confirm.hidden = false;
    confirm.disabled = false;
    confirm.textContent = 'Check restart';
    error.textContent = 'FSNE has not confirmed a restart yet. Check the separate update message and logs if it needs attention, then check again.';
  }

  function updating() {
    handedOff = true;
    uncertain = false;
    title.textContent = plan.restore_only ? 'Restoring FSNE…' : 'Updating FSNE…';
    summary.textContent = 'FSNE will restart automatically. Keep this window open; it will refresh when the server is ready.';
    detail.textContent = 'Saved reports and accepted uploads are kept. If the update needs attention, a separate window will show the result and log location.';
    error.textContent = '';
    backupRow.hidden = true;
    confirm.hidden = true;
    cancel.hidden = true;
    busy(true);
    void waitForRestart();
  }

  async function reconcile(failureMessage = '') {
    busy(true);
    try {
      const current = await status();
      if (action === 'update' && current.updating) { updating(); return; }
      if (action === 'update' && current.instance !== session.instance && current.state === 'ready' && current.build.startsWith(plan.target)) {
        location.reload(); return;
      }
      if (action === 'quit' && current.state === 'stopping') { stopped(); return; }
      if (current.instance !== session.instance) throw new Error('FSNE restarted. Refresh this page before continuing.');
      uncertain = false;
      error.textContent = failureMessage || 'The action has not started. You can try again.';
      confirm.textContent = action === 'quit' ? 'Quit FSNE' : plan.restore_only ? 'Restore & restart' : 'Update & restart';
      busy(false);
    } catch {
      uncertain = true;
      error.textContent = 'The response was lost. FSNE may be stopping or restarting. Check status before trying again.';
      busy(false);
      cancel.disabled = true;
      confirm.disabled = false;
      confirm.textContent = 'Check status';
    }
  }

  async function open(kind) {
    if (dialog.open || handedOff) return;
    action = kind; plan = null; uncertain = false;
    previousFocus = document.activeElement;
    title.textContent = kind === 'quit' ? 'Quit FSNE?' : 'Update FSNE';
    summary.textContent = kind === 'quit' ? 'Checking active work…' : 'Checking for updates…';
    detail.textContent = '';
    error.textContent = '';
    backupRow.hidden = true; backup.checked = false;
    confirm.hidden = true; cancel.hidden = false; cancel.textContent = 'Cancel';
    dialog.showModal();
    busy(true);
    try {
      await window.FSNESaves?.flush();
      const current = await status();
      revision = current.revision;
      // Never silently adopt a new process for a destructive action from an old page.
      if (session && current.instance !== session.instance) throw new Error('FSNE restarted. Refresh this page before continuing.');
      session = current;
      if (current.updating) { throw new Error('An update is already in progress. Wait for FSNE to restart.'); }
      if (current.state !== 'ready') throw new Error('FSNE is stopping. Open it again after it exits.');
      if (kind === 'update' && !current.update_available) throw new Error('In-app updates are available on Windows. Update this Git checkout from a terminal, then restart FSNE.');
      const work = current.operations.length ? 'Active work will be cancelled where safe; file publication already in progress will finish first. ' : '';
      if (kind === 'quit') {
        summary.textContent = work + 'This stops the server for every open FSNE window.';
        confirm.textContent = 'Quit FSNE';
      } else {
        plan = await request('/check-update', {});
        if (!plan.available) {
          summary.textContent = 'FSNE is up to date (' + plan.current + ').';
          cancel.textContent = 'Close';
          busy(false);
          return;
        }
        summary.textContent = work + (plan.restore_only
          ? 'The latest version is installed, but app files have changed. Restore the published files and restart FSNE?'
          : 'Install the published update and restart FSNE? All open FSNE windows will disconnect during the restart.');
        detail.textContent = 'Version ' + plan.current + (plan.restore_only ? '' : ' → ' + plan.target) + '. ';
        backupRow.hidden = !plan.backup_required;
        confirm.textContent = plan.restore_only ? 'Restore & restart' : 'Update & restart';
      }
      detail.textContent += 'Draft settings and action-plan edits have been saved. Saved reports and accepted uploads are kept. New saves from another window will require a fresh confirmation.';
      confirm.hidden = false;
      busy(false);
      cancel.focus();
    } catch (failure) {
      summary.textContent = 'FSNE could not prepare this action.';
      error.textContent = failure.message;
      cancel.textContent = 'Close';
      busy(false);
    }
  }

  confirm.addEventListener('click', async () => {
    if (pending) return;
    if (handedOff) { busy(true); void waitForRestart(); return; }
    if (uncertain) { await reconcile(); return; }
    busy(true);
    error.textContent = '';
    try { await window.FSNESaves?.flush(); }
    catch (failure) { error.textContent = failure.message; busy(false); return; }
    try {
      await request(action === 'quit' ? '/quit' : '/update', {
        confirm: true, confirm_active: true, revision, ...(action === 'update' ? {token: plan.token, backup: backup.checked} : {}),
      });
      if (action === 'quit') stopped();
      else updating();
    } catch (failure) {
      error.textContent = failure.message;
      await reconcile(failure.message);
    }
  });

  quit.addEventListener('click', () => { void open('quit'); });
  update.addEventListener('click', () => { void open('update'); });
  quit.disabled = update.disabled = true;
  void status().then(current => {
    session = current;
    quit.disabled = update.disabled = false;
    update.title = current.update_available ? 'Check for updates' : 'Windows updates · click for details';
    const sendPageReady = (remaining = 5) => {
      void request('/page-ready', {}).catch(() => {
        if (remaining > 1) setTimeout(() => sendPageReady(remaining - 1), 1000);
      });
    };
    const ready = () => {
      // Avoid rAF inside WebView2 because Chromium throttles rAF while IsVisible=false.
      if (window.chrome && window.chrome.webview) sendPageReady();
      else requestAnimationFrame(() => sendPageReady());
    };
    if (document.readyState !== 'loading') ready();
    else if (typeof document.addEventListener === 'function') document.addEventListener('DOMContentLoaded', ready, {once: true});
    else window.addEventListener('load', ready, {once: true});
  }).catch(() => {
    quit.title = update.title = 'Open the live FSNE app to use server controls';
  });
})();

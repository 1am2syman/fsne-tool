/* Real onboarding. All requests stay relative to the app's mounted path. */
(() => {
  const {$, $$, esc, f, HAS_REPORT, SAMPLES, STATUS} = window.__FSNE_UI__;
  const selected = new Map();
  const slotIssues = new Map();
  const slots = [
    ['config', 'Run configuration', '.xlsx,.xlsm'],
    ['secondary', 'Secondary sales', '.xlsb,.xlsx,.xlsm'],
    ['hierarchy', 'Product hierarchy', '.xlsx'],
    ['shelflife', 'Shelf-life report', '.csv'],
    ['company_stock', 'MBL depot FG (ZFSNE)', '.xlsx,.xlsm'],
    ['company_primary', 'MBL primary sales (Mode_Pri)', '.xlsx,.xlsm'],
  ];
  const slotLabel = slot => slots.find(s => s[0] === slot)?.[1] || 'Source file';
  const optionalSlots = new Set(['config', 'company_stock', 'company_primary']);
  const requiredSlots = slots.filter(([slot]) => !optionalSlots.has(slot));
  const companySlots = slots.filter(([slot]) => slot === 'company_stock' || slot === 'company_primary');
  const descriptions = {
    config: 'Fill the FSNE month from a workbook.',
    secondary: 'Monthly sales through the month before FSNE.',
    hierarchy: 'Material codes, products and parent mapping.',
    shelflife: 'Stock, expiry dates and DB Landing value.',
    company_stock: 'SAP ZFSNE all-depot FG stock (Blocked excluded).',
    company_primary: 'Long-horizon national parent primary sales for MBL DOH & forward seasonal coverage.',
  };
  const help = {
    config: 'Optional import: uses the month of config_table.starting_date as the FSNE month.',
    secondary: 'Monthly sales history ending one month before FSNE, including Month-Year, town, material, batch and sales volume. The latest sales month sets the next FSNE month automatically. Example: Mode_Sec_Month on Month.xlsb',
    hierarchy: 'Excel product hierarchy with material code, description, volume and parent material code. Example: PH_FG.xlsx',
    shelflife: 'CSV stock and shelf-life report for the report month, including material, batch, town, expiry, stock and DB Landing value (the source of stock value in BDT). Example: Product Shelflife Report Multiple FSNE  (03-08-2026)  (03-09-2026).csv',
    company_stock: 'Optional SAP ZFSNE all-depot FG workbook (.xlsx). Active scope includes Unrestricted and GIT stock only; Blocked stock is excluded.',
    company_primary: 'Optional long-horizon MCSI Mode_Pri primary sales workbook (.xlsx) with LATEST_PARENT_MATERIAL_CODE, Month-Year, and pri_vol_kl_mth (mcsi) columns. Used to detect recurring 2-year 3-month seasonality and calculate forward coverage DOH pooled by parent SKU.',
  };
  const formats = {config: ['XLSX', '#1E7A4C'], secondary: ['XLSB', '#1E7A4C'], hierarchy: ['XLSX', '#1E7A4C'], shelflife: ['CSV', '#3D5A99'], company_stock: ['XLSX', '#2243D8'], company_primary: ['XLSX', '#2243D8']};
  const MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'];
  let online = false, busy = false, runs = [], polling = false, reloadingReport = false, loadedRun = null, draft = null, checkingSlot = null, configIssue = null, trackedRun = null;
  // The ticket stamp spells the month out so 08/09 can never be read the wrong way round.
  const stampText = value => value ? value.slice(8, 10) + ' ' + MONTHS[Number(value.slice(5, 7)) - 1] + ' ' + value.slice(0, 4) : 'DD MMM YYYY';
  const monthStampText = value => value ? MONTHS[Number(value.slice(5, 7)) - 1] + ' ' + value.slice(0, 4) : 'MMM YYYY';
  const sizeText = bytes => bytes < 1024 ** 2 ? Math.max(1, Math.ceil(bytes / 1024)).toLocaleString('en-GB') + ' KB' : (bytes / 1024 ** 2).toLocaleString('en-GB', {maximumFractionDigits: 1}) + ' MB';
  const dateText = value => value ? new Date(value.slice(0,10) + 'T00:00:00Z').toLocaleDateString('en-GB', {day:'numeric',month:'short',year:'numeric',timeZone:'UTC'}) : '—';
  const basePath = location.pathname.replace(/\/index\.html$/, '').replace(/\/?$/, '/');
  const apiUrl = path => location.origin + basePath + 'api/' + path;
  const isDeveloperGuidance = guidance => guidance?.audience === 'developer';
  function bindGuidanceActions(root) {
    if (!root?.querySelectorAll) return;
    root.querySelectorAll('[data-open-app-log]').forEach(btn => {
      btn.onclick = () => {
        if ($('#runLogPanel')?.open) $('#runLogPanel').close();
        if ($('#planDialog')?.open) closePlanDialog();
        $('#appLog')?.click();
      };
    });
  }
  function technicalBox(guidance) {
    const tech = guidance?.technical;
    if (!tech) return '';
    const meta = [tech.step, tech.request_id ? 'Request ' + tech.request_id.slice(0, 8) : ''].filter(Boolean).join(' · ');
    const err = tech.error || '';
    if (!meta && !err) return '';
    return `<div class="issue-tech">${meta ? `<span>${esc(meta)}</span>` : ''}${esc(err)}</div>`;
  }
  function guidanceBody(guidance, fallbackMessage, {keepSlot = '', keepFile = '', stepsLabel = ''} = {}) {
    const isDev = isDeveloperGuidance(guidance);
    const title = guidance?.title || fallbackMessage || (isDev ? 'Unexpected application error' : 'Check this file');
    const summary = guidance?.summary && guidance.summary !== title ? guidance.summary : '';
    const loc = guidance?.location || {};
    const chips = [loc.sheet, loc.column, loc.rows].filter(Boolean).map(v => `<span class="issue-chip">${esc(v)}</span>`).join('');
    const detail = loc.detail ? `<span class="issue-detail">${esc(loc.detail)}</span>` : '';
    const locBar = chips || detail ? `<div class="issue-loc">${chips}${detail}</div>` : '';
    const tag = `<span class="issue-tag">${isDev ? 'Developer reference' : 'Action needed'}</span>`;
    const headingLabel = stepsLabel || (isDev ? 'Report to developer' : 'How to fix');
    const steps = Array.isArray(guidance?.steps) && guidance.steps.length
      ? `<p class="issue-steps-h">${esc(headingLabel)}</p><ol class="issue-steps">${guidance.steps.map(step => `<li><span>${esc(step)}</span></li>`).join('')}</ol>`
      : '';
    const devAction = isDev
      ? `<div class="issue-actions"><button type="button" class="btn sm run-btn" data-open-app-log>${ICON.log}Open FSNE log</button></div>`
      : '';
    const keepAction = keepSlot ? `<button type="button" class="issue-keep" data-keep-slot="${esc(keepSlot)}">Keep previous file</button>` : '';
    const keepNote = keepFile ? `<p class="issue-note">Previous valid upload kept: <b>${esc(keepFile)}</b>. Fix and re-upload to replace it, or keep the previous file.</p>` : '';
    return `${tag}<div class="issue-head"><b class="issue-title">${esc(title)}</b>${keepAction}</div>`
      + locBar
      + (summary ? `<p class="issue-summary">${esc(summary)}</p>` : '')
      + technicalBox(guidance)
      + steps
      + devAction
      + keepNote;
  }
  const error = (message, guidance = null) => {
    const box = $('#onboardingError');
    if (!message && !guidance) {
      box.classList.remove('is-dev');
      box.html = '';
      box.hidden = true;
      return;
    }
    box.classList.toggle('is-dev', isDeveloperGuidance(guidance));
    if (guidance) {
      box.html = guidanceBody(guidance, message);
      bindGuidanceActions(box);
    } else {
      box.html = `<b class="issue-title">${esc(message)}</b>`;
    }
    box.hidden = false;
  };
  async function api(path, options = {}) {
    const response = await fetch(apiUrl(path), {cache: 'no-store', signal: AbortSignal.timeout(300000), ...options});
    const data = await response.json().catch(() => ({error: 'The run service returned an unreadable response'}));
    if (!response.ok) {
      const failure = new Error(data.error || 'The request failed');
      failure.guidance = data.guidance || null;
      failure.previousUnsettled = response.status === 400 && failure.message.startsWith('Previous month ');
      throw failure;
    }
    return data;
  }
  const post = (path, body = {}) => api(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  let pendingSettings = Promise.resolve();
  /** Median duration of completed runs in seconds, or null before the first completed run. */
  function medianSeconds() {
    const durations = runs.filter(r => r.status === 'ok' && r.seconds != null).map(r => r.seconds).sort((a, b) => a - b);
    if (!durations.length) return null;
    const mid = Math.floor(durations.length / 2);
    return durations.length % 2 ? durations[mid] : Math.round((durations[mid - 1] + durations[mid]) / 2);
  }
  function startMessage(missing, hasDate) {
    if (!online) return 'Open the live app to start a run.';
    if (busy) return checkingSlot ? 'Checking ' + slotLabel(checkingSlot).toLowerCase() + '…' : 'Saving and checking your files…';
    if (slotIssues.size === 1) {
      const [[slot, issue]] = [...slotIssues];
      const short = issue.guidance?.short ? ' (' + issue.guidance.short.toLowerCase() + ')' : '';
      return 'Fix ' + slotLabel(slot).toLowerCase() + short + ' to continue.';
    }
    if (slotIssues.size > 1) return 'Fix ' + slotIssues.size + ' source files to continue.';
    if (configIssue) return 'Check the FSNE month or configuration workbook.';
    if (!hasDate) return 'Upload secondary sales to detect the FSNE month, or choose it.';
    if (missing === 1) return 'Add the ' + requiredSlots.find(([slot]) => !selected.has(slot))[1].toLowerCase() + ' to continue.';
    if (missing) return 'Add ' + missing + ' more files to continue.';
    const median = medianSeconds();
    return median == null ? 'Ready to calculate and save your report.' : 'Ready. A run usually takes about ' + Math.max(1, Math.round(median / 60)) + ' min.';
  }
  function showStamp() {
    const value = $('#sDate').validity.valid ? $('#sDate').value : '';
    $('#dateStamp').textContent = monthStampText(value);
    $('#dateStamp').classList.toggle('empty', !value);
  }
  /** Ticket checklist entry for one required file: [row class, short note]. */
  function checklistEntry(slot) {
    if (checkingSlot === slot) return ['', 'Checking…'];
    const issue = slotIssues.get(slot);
    if (issue) return ['bad', issue.guidance?.short || 'Check file'];
    const file = selected.get(slot);
    return file ? ['ok', sizeText(file.size)] : ['', 'Missing'];
  }
  function showChecklist() {
    $('#fileChecklist').html = requiredSlots.map(([slot, label]) => {
      const [state, note] = checklistEntry(slot);
      return `<li class="${state}"><span class="ob-tick" aria-hidden="true"></span>${label}<em>${esc(note)}</em></li>`;
    }).join('');
  }
  function controls() {
    const missing = requiredSlots.filter(([slot]) => !selected.has(slot)).length;
    const hasDate = !!$('#sDate').value && $('#sDate').validity.valid;
    const hasIssues = slotIssues.size > 0 || !!configIssue;
    $('#runBtn').disabled = !online || busy || missing > 0 || !hasDate || hasIssues;
    let dateHint = 'Detected from secondary sales + 1 month.';
    if (hasDate) dateHint = draft?.configuration_source === 'secondary' ? 'Detected from secondary sales · uses month-end.' : 'Calculations use this month’s last day.';
    $('#dateHint').textContent = dateHint;
    $('#startReason').textContent = startMessage(missing, hasDate);
    $('#discardDraft').hidden = !draft;
    $('#discardDraft').disabled = busy;
    $('#sLabel').disabled = busy || !online;
    $('#sDate').disabled = busy || !online;
    $('#datePick').disabled = busy || !online;
    $('#datePick').textContent = hasDate ? 'Change' : 'Choose month';
    $('#ticketRun').textContent = draft ? draft.id + ' · Draft' : 'New run';
    $$('#ob-setup input[type="file"]').forEach(input => input.disabled = busy || !online);
    const readyCount = requiredSlots.filter(([slot]) => selected.has(slot) && !slotIssues.has(slot)).length;
    $('#fileProg').textContent = readyCount + ' of ' + requiredSlots.length + ' ready';
    $$('#ob-setup .ob-segs i').forEach((segment, i) => segment.classList.toggle('on', i < readyCount));
    showStamp();
    showChecklist();
  }
  $('#runBtn').disabled = true;
  function fileGlyph(slot) {
    const [tag, color] = formats[slot];
    const lines = tag === 'CSV' ? 'M8 18h22M8 23h16M8 28h20' : 'M8 18h22M8 23h22M8 28h22M15.5 15v15M23 15v15';
    return `<svg viewBox="-4 0 46 50" aria-hidden="true"><path class="fg-page" d="M7 1.5h18.6L38.5 14.4V43A5.5 5.5 0 0 1 33 48.5H7A5.5 5.5 0 0 1 1.5 43V7A5.5 5.5 0 0 1 7 1.5Z"/><path class="fg-fold" d="M25.6 1.5V9a5.4 5.4 0 0 0 5.4 5.4h7.5"/><path class="fg-grid" d="${lines}"/><g class="fg-tag"><rect x="-3" y="31.5" width="${tag.length * 6 + 8}" height="12" rx="3" fill="${color}"/><text x="${tag.length * 3 + 1}" y="40.2" text-anchor="middle">${tag}</text></g></svg>`;
  }
  const fileRow = ([slot, label, ext]) => `
    <div class="file" data-slot="${slot}">
      <span class="st">${fileGlyph(slot)}</span>
      <div class="file-body">
        <div class="file-heading"><b>${label}</b><details class="file-info"><summary aria-label="${label} file requirements" title="File requirements">i</summary><div class="file-help">${esc(help[slot])}</div></details></div>
        <span class="file-description" id="${slot}-description">${descriptions[slot]}</span>
        <div class="file-meta" hidden><span class="file-name"></span><span class="file-upload-status"></span></div>
        <span class="file-ext">${ext.split(',').map(e => e.slice(1).toUpperCase()).join(' · ')}</span>
      </div>
      <div class="file-actions">
        <a class="btn sm ghost file-sample" href="${esc(SAMPLES[slot].href)}" download="${esc(SAMPLES[slot].name)}" aria-label="Download ${label.toLowerCase()} sample" title="Download sample · synthetic example"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11m-4.5-4.5L12 15l4.5-4.5M5 19h14"/></svg></a>
        <label class="btn sm"><span class="file-choose">Choose file</span><input type="file" aria-label="${label}" aria-describedby="${slot}-description" accept="${ext}"></label>
      </div>
      <div class="file-issue" role="alert" hidden></div>
    </div>`;
  $('#files').html = requiredSlots.map(fileRow).join('');
  if ($('#companyFiles')) $('#companyFiles').html = companySlots.map(fileRow).join('');
  $('#configFile').html = fileRow(slots[0]);
  // Requirement notes and the ticket's option popovers close on an outside click or Escape.
  const popovers = '.file-info[open], .ob-pop[open]';
  document.addEventListener('click', event => {
    $$(popovers).forEach(pop => {if (!pop.contains(event.target)) pop.open = false;});
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') $$(popovers).forEach(pop => pop.open = false);
  });
  const openDatePicker = () => {try {$('#sDate').showPicker();} catch {/* Older browsers open the picker from the field itself. */}};
  $('#datePick').onclick = () => {$('#sDate').focus(); openDatePicker();};
  $('#sDate').addEventListener('click', openDatePicker);
  $('#sDate').addEventListener('input', showStamp);
  function renderFileRow(el) {
    const slot = el.dataset.slot;
    const file = selected.get(slot);
    const issue = slotIssues.get(slot);
    const hasUploaded = !!file && !file.generated;
    el.classList.toggle('done', hasUploaded && !issue);
    el.classList.toggle('bad', !!issue);
    const metadata = el.querySelector('.file-meta');
    metadata.hidden = !file && !issue;
    if (issue) {
      const isDev = isDeveloperGuidance(issue.guidance);
      el.querySelector('.file-name').textContent = issue.fileName || (hasUploaded ? file.name : slotLabel(slot));
      el.querySelector('.file-upload-status').textContent = isDev ? 'Unexpected application error' : 'Needs fix before upload can be accepted';
      el.querySelector('.file-choose').textContent = isDev ? 'Retry upload' : 'Choose fixed file';
    } else {
      el.querySelector('.file-name').textContent = file?.generated ? 'Using the FSNE month above.' : file?.name || '';
      el.querySelector('.file-upload-status').textContent = hasUploaded ? sizeText(file.size) + ' · Uploaded' : '';
      el.querySelector('.file-choose').textContent = hasUploaded ? 'Replace' : 'Choose file';
    }
    metadata.tabIndex = file || issue ? 0 : -1;
    const issueBox = el.querySelector('.file-issue');
    if (issue) {
      issueBox.classList.toggle('is-dev', isDeveloperGuidance(issue.guidance));
      issueBox.html = guidanceBody(issue.guidance, issue.message, {
        keepSlot: hasUploaded ? slot : '',
        keepFile: hasUploaded ? file.name : '',
      });
      issueBox.hidden = false;
      bindGuidanceActions(issueBox);
      const keepBtn = issueBox.querySelector('[data-keep-slot]');
      if (keepBtn) keepBtn.onclick = () => {
        slotIssues.delete(slot);
        renderFileRow(el);
        $('#appNotice').textContent = 'Kept previous ' + slotLabel(slot).toLowerCase() + ' upload.';
        controls();
      };
    } else {
      issueBox.classList.remove('is-dev');
      issueBox.html = '';
      issueBox.hidden = true;
    }
  }
  function renderAllFileRows() {
    $$('#ob-setup .file').forEach(renderFileRow);
  }
  function setSlotIssue(slot, message, guidance, fileName = '') {
    const normalized = guidance || {
      slot,
      code: 'upload_error',
      title: message,
      summary: '',
      steps: ['Check the file against the downloadable sample and upload it again.'],
      short: 'Check file',
    };
    slotIssues.set(slot, {fileName, message, guidance: normalized});
    error('');
    renderAllFileRows();
    $('#appNotice').textContent = slotLabel(slot) + ' rejected: ' + (normalized.title || message);
    controls();
  }
  function showDraft(run, keepFields = false) {
    draft = run;
    selected.clear();
    for (const [slot, file] of Object.entries(run?.files || {})) selected.set(slot, file);
    renderAllFileRows();
    if (!keepFields) {
      $('#sDate').value = run?.report_date?.slice(0, 7) || '';
      $('#sLabel').value = run && run.label !== 'Untitled run' ? run.label : '';
    }
    controls();
  }
  async function persistSettings() {
    if (!draft) draft = await post('runs', {label: $('#sLabel').value});
    const fsne_month = $('#sDate').value;
    const label = $('#sLabel').value;
    if (fsne_month && (draft.report_date?.slice(0, 7) !== fsne_month || !draft.fsne_month || draft.label !== (label.trim() || 'Untitled run'))) {
      draft = await post('runs/' + draft.id + '/config', {fsne_month, label});
    }
    return draft;
  }
  function saveSettings() {
    controls();
    if (!online || busy || !$('#sDate').value || !$('#sDate').validity.valid) return;
    pendingSettings = pendingSettings.then(async () => {
      await persistSettings();
      configIssue = null;
      if (slotIssues.get('secondary')?.guidance?.code === 'sales_month_mismatch') slotIssues.delete('secondary');
      if (slotIssues.get('config')?.guidance?.code === 'sales_month_mismatch') slotIssues.delete('config');
      showDraft(draft, true); error('');
      $('#appNotice').textContent = 'FSNE month saved: ' + monthText(draft.report_date.slice(0, 7)) + '.';
      await refresh();
    }).catch(e => {
      configIssue = {message: e.message, guidance: e.guidance || null};
      error(e.message, e.guidance);
      controls();
    });
  }
  window.FSNESaves?.register('monthly upload', async () => {
    await pendingSettings;
    if (busy) throw new Error('An upload or file check is still in progress. Wait for it to finish.');
    if (slotIssues.size || configIssue) throw new Error('Correct the rejected file or settings before quitting or updating.');
    const month = $('#sDate').value, label = $('#sLabel').value.trim() || 'Untitled run';
    const changed = month !== (draft?.report_date?.slice(0, 7) || '') || label !== (draft?.label || 'Untitled run');
    if (!changed) return;
    if (!month || !$('#sDate').validity.valid) throw new Error('Choose a valid FSNE month to save the draft before quitting or updating.');
    try {
      await persistSettings();
      showDraft(draft, true);
    } catch (failure) {
      error(failure.message, failure.guidance);
      throw new Error('Draft settings were not saved: ' + failure.message);
    }
  });
  $('#sDate').onchange = saveSettings;
  $('#sLabel').onchange = saveSettings;
  $$('#ob-setup .file').forEach(el => {
    const slot = el.dataset.slot;
    async function choose(file) {
      await pendingSettings;
      if (!file || busy || !online) return;
      const allowed = slots.find(s => s[0] === slot)[2].split(',');
      const suffix = file.name.includes('.') ? '.' + file.name.split('.').at(-1).toLowerCase() : '';
      if (!allowed.includes(suffix) || !file.size || file.size > 1024 ** 3) {
        const wrongType = !allowed.includes(suffix);
        const guidance = {
          slot,
          code: wrongType ? 'wrong_extension' : 'invalid_size',
          title: wrongType ? `Unsupported file type (${suffix || 'no extension'})` : !file.size ? 'File is empty' : 'File is larger than 1 GB',
          short: wrongType ? 'Wrong file type' : !file.size ? 'Empty file' : 'Too large',
          summary: 'Choose a nonempty ' + allowed.join(' / ') + ' file, up to 1 GB.',
          steps: ['Export or save ' + slotLabel(slot) + ' as ' + allowed.join(' or ') + ' and upload it onto this row again.'],
        };
        setSlotIssue(slot, guidance.summary, guidance, file.name);
        el.querySelector('input').value = '';
        return;
      }
      busy = true; checkingSlot = slot; error(''); controls();
      try {
        if (slot === 'config') {
          if (!draft) draft = await post('runs', {label: $('#sLabel').value});
        } else {
          await persistSettings();
        }
        $('#appNotice').textContent = 'Uploading and checking ' + slotLabel(slot) + '…';
        let meta = await api('runs/' + draft.id + '/files/' + slot, {method:'PUT',headers:{'X-Filename':encodeURIComponent(file.name)},body:file});
        if (slot === 'config') meta = await post('runs/' + draft.id + '/config', {fsne_month: meta.report_date.slice(0, 7), label: $('#sLabel').value});
        $('#sDate').value = meta.report_date?.slice(0, 7) || '';
        slotIssues.delete(slot);
        if (slot === 'secondary' && configIssue?.guidance?.code === 'sales_month_mismatch') configIssue = null;
        if (slot === 'config') configIssue = null;
        showDraft(meta, true);
        $('#appNotice').textContent = meta.configuration_source === 'secondary' ? 'Draft ' + draft.id + ' saved. FSNE month detected: ' + monthText(meta.report_date.slice(0, 7)) + '.' : 'Draft ' + draft.id + ' saved. You can return to it later.';
        await refresh();
      } catch (e) {
        setSlotIssue(slot, e.message, e.guidance, file.name);
      } finally {
        busy = false; checkingSlot = null; el.querySelector('input').value = ''; controls();
      }
    }
    el.querySelector('input').onchange = e => choose(e.target.files[0]);
    el.ondragover = e => {e.preventDefault(); if (online && !busy) el.classList.add('over');};
    el.ondragleave = () => el.classList.remove('over');
    el.ondrop = e => {e.preventDefault(); el.classList.remove('over'); choose(e.dataTransfer.files[0]);};
  });
  /* ---- Each run has one home; settlement takes precedence over old archive flags. ---- */
  function runTab(r) {
    if (r.plan_state === 'settled') return 'settled';
    return r.archived ? 'archive' : 'runs';
  }
  const RUN_LISTS = {runs: '#runsT', settled: '#settledT', archive: '#archiveT'};
  const ICON = {
    open: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14m-5-5 5 5-5 5"/></svg>',
    download: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11m-4.5-4.5L12 15l4.5-4.5M5 19h14"/></svg>',
    upload: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 15V4M7.5 8.5 12 4l4.5 4.5M5 19h14"/></svg>',
    settle: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>',
    reopen: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 7.6-1.7"/></svg>',
    log: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3.5h7l4 4v13H7zM14 3.5v4h4M10 12h5m-5 4h5"/></svg>',
    archive: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="4.5" rx="1"/><path d="M5.5 9v10.5h13V9M10 13h4"/></svg>',
    trash: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4.5 7h15M10 7V4.5h4V7M6.5 7l1 13h9l1-13"/></svg>',
    stop: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="1.5"/></svg>',
    alert: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4 2.8 19.5h18.4zM12 10v4.5M12 17v.2"/></svg>',
  };
  /** Local day of an ISO timestamp, with the year only when it is not the current one. */
  const shortDate = value => {
    const day = new Date(value);
    return day.toLocaleDateString('en-GB', {day: 'numeric', month: 'short', ...(day.getFullYear() === new Date().getFullYear() ? {} : {year: 'numeric'})});
  };
  const stamp = value => new Date(value).toLocaleString('en-GB', {day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit'});
  const monthText = month => new Date(month + '-01T00:00:00Z').toLocaleDateString('en-GB', {month: 'long', year: 'numeric', timeZone: 'UTC'});
  const duration = seconds => seconds < 60 ? seconds + ' s' : Math.floor(seconds / 60) + ' min' + (seconds % 60 ? ' ' + seconds % 60 + ' s' : '');
  const elapsed = iso => duration(Math.max(0, Math.floor((Date.now() - Date.parse(iso)) / 1000)));
  const plural = (n, one, many = one + 's') => f(n) + ' ' + (n === 1 ? one : many);
  const millions = n => Math.abs(n / 1e6).toLocaleString('en-GB', {minimumFractionDigits: 1, maximumFractionDigits: 1}) + 'M';
  const formatUnitAmount = (value, unit) => {
    if (value == null || value === '' || !Number.isFinite(Number(value))) return null;
    const n = Number(value);
    if (unit === 'BDT' && Math.abs(n) >= 1e6) return (n < 0 ? '−' : '') + millions(n) + ' BDT';
    const formatted = window.FSNEPlanReview?.amountText
      ? FSNEPlanReview.amountText(n, unit)
      : (n < 0 ? '−' : '') + Math.abs(n).toLocaleString('en-GB', {maximumFractionDigits: unit === 'KL' ? 3 : 0});
    return formatted == null ? null : `${formatted} ${unit}`;
  };
  const exposurePair = (bdt, kl) => {
    const parts = [formatUnitAmount(bdt, 'BDT'), formatUnitAmount(kl, 'KL')].filter(Boolean);
    return parts.length ? ` (${parts.join(' · ')})` : '';
  };
  const sentence = text => text ? text[0].toUpperCase() + text.slice(1) : '';

  function resultsUrl(id) {
    return basePath + '?run=' + encodeURIComponent(id) + '#results';
  }
  const runConflicts = r => Number(r?.classification?.conflicts || 0);
  /** Row and pane status for one run, from its stored lifecycle facts: [badge class, text]. */
  function runState(r) {
    switch (r.status) {
      case 'draft': return ['', 'Draft'];
      case 'queued': return ['', 'Queued'];
      case 'running': {
        const step = /^Step (\d+) of (\d+)/.exec(r.step || '');
        return ['is-run', step ? `Step ${step[1]} of ${step[2]}` : 'Running'];
      }
      case 'bad': return ['is-bad', 'Failed'];
      case 'cancelled': return ['', 'Cancelled'];
    }
    if (r.plan_state === 'settled') return r.settlement?.commit?.ok ? ['is-ok', 'Settled'] : ['is-warn', 'Settled · not committed'];
    if (r.superseded_by) return ['', 'Replaced by ' + r.superseded_by];
    if (r.out_of_date) return ['is-warn', 'Out of date'];
    // Archived runs are set aside: describe them, do not nudge.
    if (runTab(r) === 'archive') return ['', r.plan_upload ? 'Plan returned' : 'Pre-action plan'];
    const conflicts = runConflicts(r);
    if (conflicts > 0) return ['is-warn', plural(conflicts, 'conflict')];
    return r.plan_upload ? ['is-next', 'Ready to settle'] : ['', 'Awaiting plan'];
  }
  /** A report month's headline from all of its runs, active and archived: [node, badge class, badge, note HTML].
   *  Archived attempts report history membership; next steps belong to Ongoing runs. */
  function monthState(month, monthRuns, tab) {
    const id = run => `<span class="run-id-text">${esc(run.id)}</span>`;
    if (!month) return ['todo', '', 'No report date', 'Drafts without a report date yet.'];
    const settled = monthRuns.find(r => r.plan_state === 'settled');
    if (settled) {
      return settled.settlement?.commit?.ok ? ['done', 'is-ok', 'Settled', `In history from ${id(settled)}.`]
        : ['warn', 'is-warn', 'Not committed', `Settled from ${id(settled)}, but the local history commit failed.`];
    }
    if (tab === 'archive') return ['todo', '', 'Not settled', 'Not in history yet.'];
    const current = monthRuns.filter(r => r.status === 'ok' && !r.out_of_date && !r.archived);
    const others = current.length > 1 ? ' Settling archives the month’s other runs.' : '';
    const planned = current.find(r => r.plan_upload);
    if (planned && runConflicts(planned) > 0) {
      return ['warn', 'is-warn', plural(runConflicts(planned), 'conflict'),
        `Resolve classification conflicts in ${id(planned)} before settling.` + others];
    }
    if (planned) return ['current', 'is-next', 'Ready to settle', `Settle ${id(planned)} to put this month in history.` + others];
    const conflicted = current.find(r => runConflicts(r) > 0);
    if (conflicted) {
      return ['warn', 'is-warn', plural(runConflicts(conflicted), 'conflict'),
        `Resolve classification conflicts in ${id(conflicted)} before settling.` + others];
    }
    if (current.length) return ['current', '', 'Awaiting plan', `Send ${id(current[0])}’s input file to sales, then upload what they return.` + others];
    if (monthRuns.some(r => ['queued', 'running'].includes(r.status))) return ['todo', 'is-run', 'Calculating', 'Not in history yet.'];
    return ['todo', '', 'Not settled', 'No completed run for this month yet.'];
  }
  /** One step of the action plan cycle in the pane. `meta` holds escaped HTML lines. */
  function runStep(state, name, meta, actions = '') {
    const spoken = {done: 'done', current: 'next step', todo: 'not started', warn: 'needs attention', skipped: 'skipped', locked: 'locked'}[state];
    return `<li class="is-${state}"><span class="run-node" aria-hidden="true"></span><div><b>${name}</b>${state === 'current' ? '<em aria-hidden="true">Next</em>' : ''}<span class="sr-only">, ${spoken}</span>`
      + `${meta.filter(Boolean).map(line => `<p>${line}</p>`).join('')}${actions ? `<div class="run-step-actions">${actions}</div>` : ''}</div></li>`;
  }
  /** Calculated → action plan returned → month settled, with each action on the step it advances. */
  function runSteps(r) {
    const id = esc(r.id), plan = r.plan_upload, settlement = r.settlement || {};
    const settled = r.plan_state === 'settled', archived = runTab(r) === 'archive';
    const locked = (!!r.out_of_date || archived) && !settled;
    const inputFile = `<a class="btn run-btn" href="${esc(apiUrl('runs/' + r.id + '/report.xlsx'))}" download>${ICON.download}Action plan input file</a>`;
    const upload = settled || locked ? '' : `<button type="button" class="btn run-btn${plan ? '' : ' soft'}" data-plan="${id}"${plan ? ' title="Uploading again replaces the earlier plan"' : ''}>${ICON.upload}${plan ? 'Replace plan' : 'Upload action plan'}</button>`;
    const calculated = runStep('done', 'Calculated', [esc(shortDate(r.started || r.created)) + (r.seconds == null ? '' : ' · took ' + duration(r.seconds))]);
    let returned;
    if (plan) returned = runStep('done', 'Action plan returned', [`${esc(shortDate(plan.time))} · ${esc(plan.uploader || 'local')}`, `<span class="run-file" title="${esc(plan.filename)}">${esc(plan.filename)}</span>`], inputFile + upload);
    else if (settled) returned = runStep('skipped', 'Action plan returned', ['Skipped: settled without a returned plan (using current statuses)'], inputFile);
    else if (locked) returned = runStep('locked', 'Action plan returned', [r.out_of_date ? 'Locked while this run is out of date' : 'Restore this run to upload an action plan.'], inputFile);
    else returned = runStep('current', 'Action plan returned', ['Send the input file to sales, then upload the file they return.'], inputFile + upload);
    let close;
    if (settled) {
      const committed = settlement.commit?.ok;
      const commitLabel = settlement.commit?.skipped ? 'Saved to history' : 'Committed locally';
      close = runStep(committed ? 'done' : 'warn', 'Month settled', [
        `${esc(shortDate(settlement.time))} · history/${esc(settlement.history_file)}`,
        committed ? commitLabel : `<span class="run-warn" title="${esc(settlement.commit?.error || '')}">Settled, not committed</span>`,
      ], `<button type="button" class="btn run-btn" data-reopen="${id}">${ICON.reopen}Reopen</button>`);
    } else if (locked) {
      close = runStep('locked', 'Month settled', [r.out_of_date ? 'Calculate a new run to settle this month.' : 'Archived attempt. Restore it to continue working.']);
    } else {
      const reopened = r.reopened ? `Reopened ${esc(shortDate(r.reopened.time))}` + (r.reopened.commit?.ok ? '' : ` · <span class="run-warn" title="${esc(r.reopened.commit?.error || '')}">history removal not committed</span>`) : '';
      const conflicts = runConflicts(r);
      if (conflicts > 0) {
        const expText = exposurePair(r.classification?.conflict_bdt, r.classification?.conflict_kl);
        close = runStep('warn', 'Month settled', [
          reopened,
          `<span class="run-warn">${esc(plural(conflicts, 'Good stock conflict'))}${esc(expText)} must be resolved before settling.</span>`,
        ], `<button type="button" class="btn run-btn soft" data-resolve="${id}">${ICON.alert}Resolve conflicts</button>`
          + `<button type="button" class="btn run-btn" data-settle="${id}">${ICON.settle}Settle month</button>`);
      } else {
        close = runStep(plan ? 'current' : 'todo', 'Month settled', [reopened, plan ? 'Publishes this snapshot to history.' : 'Settling without a returned plan keeps current calculated/reviewed statuses.'],
          `<button type="button" class="btn run-btn soft" data-settle="${id}">${ICON.settle}Settle month</button>`);
      }
    }
    return `<ol class="run-steps" aria-label="Action plan cycle for ${id}">${calculated}${returned}${close}</ol>`;
  }
  /** The figures a completed run produced. Older runs show only what they recorded. */
  function runFacts(r) {
    const s = r.summary || {}, checks = r.plan_upload?.checks, c = r.classification;
    const missing = '<dd class="is-missing" title="Not recorded for this run">—</dd>';
    const fact = (label, dd, help = '') => `<dt${help ? ` title="${esc(help)}"` : ''}>${label}</dt>${dd ?? missing}`;
    const change = n => {
      if (n == null || !s.previous_report_date) return '';
      return `<small class="${n > 0 ? 'up' : n < 0 ? 'down' : ''}">${n > 0 ? '+' : n < 0 ? '−' : '±'}${millions(n)}</small>`;
    };
    const money = (value, delta) => value == null ? null : `<dd>${millions(value)} BDT${change(delta)}</dd>`;
    let statuses = null;
    if (c) {
      const parts = [
        `${f(c.unclassified)} unclassified${c.unclassified ? exposurePair(c.unclassified_bdt, c.unclassified_kl) : ''}`,
        c.conflicts ? `<b class="run-warn">${esc(plural(c.conflicts, 'conflict'))}</b>` : '0 conflicts',
      ];
      statuses = `<dd>${f(c.classified)} classified<span>${parts.join(' · ')}</span></dd>`;
    } else if (r.classification_pending) statuses = '<dd>Checking statuses…<span>Updating snapshot classification</span></dd>';
    else if (checks) statuses = `<dd>${f(checks.batches_matched - checks.blank_statuses)} filled<span>${f(checks.blank_statuses)} blank · ${f(checks.unrecognised_statuses)} unrecognised</span></dd>`;
    else if (s.mitigation_classified_batches != null) statuses = `<dd>${f(s.mitigation_classified_batches)} classified<span>${f(s.mitigation_unclassified_batches)} unclassified${s.mitigation_reviewed_batches != null ? ` · ${f(s.mitigation_reviewed_batches)} reviewed` : ''}</span></dd>`;
    else if (s.mitigation_calculated_batches != null) statuses = `<dd>${f(s.mitigation_calculated_batches)} calculated<span>${f(s.mitigation_unclassified_batches)} unclassified</span></dd>`;
    else if (s.mitigation_carried_batches != null) statuses = `<dd>${f(s.mitigation_carried_batches)} carried<span>${f(s.mitigation_unlabelled_batches)} new, unlabelled</span></dd>`;
    let gaps = null;
    if (s.materials_missing_hierarchy != null) {
      const found = [s.materials_missing_hierarchy ? plural(s.materials_missing_hierarchy, 'unmapped material') : '', s.batches_missing_value ? plural(s.batches_missing_value, 'unvalued batch', 'unvalued batches') : ''].filter(Boolean);
      gaps = `<dd class="is-text">${found.join(' · ') || 'None found'}${s.winsorized_months == null ? '' : `<span>${plural(s.winsorized_months, 'sales month')} capped</span>`}</dd>`;
    }
    const note = s.previous_report_date && (s.stock_change_bdt != null || s.exposure_change_bdt != null) ? `<p class="run-facts-note">Changes are against the ${esc(dateText(s.previous_report_date))} report.</p>` : '';
    return `<dl class="run-facts">${fact('Batches', r.rows == null ? null : `<dd>${f(r.rows)}</dd>`)}${fact('Closing stock', money(s.total_closing_stock_bdt, s.stock_change_bdt))}`
      + `${fact('Exposure', money(s.exposure_bdt, s.exposure_change_bdt))}${fact(c ? 'Snapshot statuses' : checks ? 'Returned statuses' : 'Statuses', statuses)}`
      + `${fact('Data gaps', gaps, 'Materials missing from the product hierarchy, batches without a DB Landing value, and sales months capped as outliers')}</dl>${note}`;
  }
  function runProgress(r) {
    const step = /^Step (\d+) of (\d+): (.*)$/.exec(r.step || '');
    const [n, total, text] = step ? [Number(step[1]), Number(step[2]), step[3]] : [0, 5, r.step || runState(r)[1]];
    const done = r.status === 'running' ? n - 1 : 0, median = medianSeconds();
    const segments = Array.from({length: total}, (_, i) => `<i class="${i < done ? 'on' : i === done && step && r.status === 'running' ? 'now' : ''}"></i>`).join('');
    return `<div class="run-progress"><div class="run-progress-line">${step ? `<b>Step ${n} of ${total}</b>` : ''}<span>${esc(sentence(text))}</span>`
      + `${r.status === 'running' && r.started ? `<span class="run-elapsed"><span data-since="${esc(r.started)}">${elapsed(r.started)}</span> elapsed</span>` : ''}</div>`
      + `<div class="run-segs" role="progressbar" aria-label="Pipeline steps finished" aria-valuemin="0" aria-valuemax="${total}" aria-valuenow="${Math.max(0, done)}">${segments}</div>`
      + `${median == null ? '' : `<p>A run usually takes about ${Math.max(1, Math.round(median / 60))} min.</p>`}</div>`;
  }
  function runDraft(r) {
    const have = requiredSlots.filter(([slot]) => r.files?.[slot]).length;
    return `<div class="run-progress"><div class="run-progress-line"><b>${have} of ${requiredSlots.length} source files</b><span>${r.report_date ? 'FSNE month set' : 'No FSNE month yet'}</span></div>`
      + `<div class="run-segs" aria-hidden="true">${requiredSlots.map(([slot]) => `<i class="${r.files?.[slot] ? 'on' : ''}"></i>`).join('')}</div></div>`;
  }
  function runNotices(r) {
    const notes = [];
    if (r.out_of_date && r.plan_state !== 'settled') notes.push(['warn', monthText(r.out_of_date.month) + ' was reopened after this run used it. Calculate a new run for current figures.']);
    if (r.history_override) notes.push(['info', 'Started without last month’s settled history: last-month columns are empty and no statuses carried over.']);
    return notes.map(([kind, text]) => `<p class="run-notice is-${kind}">${ICON.alert}<span>${esc(text)}</span></p>`).join('');
  }
  function runFailureCard(r) {
    const g = r.error_guidance;
    const isDev = isDeveloperGuidance(g);
    const title = g?.title || (isDev ? 'Unexpected application error' : 'Run failed');
    const summary = g?.summary || r.error || 'The run stopped without an error message. Open View log for technical details.';
    const loc = g?.location || {};
    const chips = [loc.sheet, loc.column, loc.rows].filter(Boolean).map(v => `<span class="issue-chip">${esc(v)}</span>`).join('');
    const detail = loc.detail ? `<span class="issue-detail">${esc(loc.detail)}</span>` : '';
    const locBar = chips || detail ? `<div class="issue-loc">${chips}${detail}</div>` : '';
    const steps = Array.isArray(g?.steps) && g.steps.length
      ? g.steps
      : isDev
        ? ['Open the FSNE log and share it with the developer.']
        : ['Open View log to inspect the step that stopped.', 'Fix the highlighted input file in Setup and start a new run.'];
    const tag = `<span class="issue-tag">${isDev ? 'Developer reference' : 'Action needed'}</span>`;
    const stepsHeading = isDev ? 'Report to developer' : 'What to do next';
    const cta = isDev
      ? `<div class="run-failure-actions"><button type="button" class="btn run-btn" data-open-app-log>${ICON.log}Open FSNE log</button></div>`
      : online
        ? `<div class="run-failure-actions"><button type="button" class="btn run-btn soft" data-goto-setup>Fix files in Setup${ICON.open}</button></div>`
        : '';
    return `<div class="run-failure${isDev ? ' is-dev' : ''}">${tag}<div class="run-failure-head">${ICON.alert}<b>${esc(title)}</b></div>`
      + locBar
      + `<p class="issue-summary">${esc(summary)}</p>`
      + technicalBox(g)
      + `<p class="issue-steps-h">${esc(stepsHeading)}</p><ol class="issue-steps">${steps.map(step => `<li><span>${esc(step)}</span></li>`).join('')}</ol>`
      + cta
      + '</div>';
  }
  function runBody(r) {
    switch (r.status) {
      case 'ok': return runSteps(r) + runFacts(r);
      case 'bad': return runFailureCard(r);
      case 'cancelled': return '<p class="run-quiet">Cancelled before it finished.</p>';
      case 'draft': return runDraft(r);
      default: return runProgress(r);
    }
  }
  /** The pane's one way into the run, then housekeeping. Each data-* hook appears once. */
  function runPaneActions(r) {
    const id = esc(r.id), live = ['running', 'queued'].includes(r.status);
    let lead = '';
    if (r.status === 'ok') lead = `<a class="btn run-open" data-open="${id}" href="${esc(resultsUrl(r.id))}">${esc(r.view_label)}${ICON.open}</a>`;
    else if (r.status === 'bad') lead = `<button type="button" class="btn run-open is-outline" data-log="${id}">${ICON.log}View log</button>`;
    else if (live) lead = `<button type="button" class="btn run-open is-outline is-stop" data-cancel="${id}"${r.cancel_requested ? ' disabled' : ''}>${ICON.stop}Cancel run</button>`;
    else if (r.status === 'draft' && !r.archived && draft?.id === r.id) lead = `<button type="button" class="btn run-open is-outline" data-resume>Continue in Setup${ICON.open}</button>`;
    // Housekeeping is icon-only beside the lead action so the pane fits a laptop screen without scrolling.
    const icon = (attrs, svg, label, cls = '') => `<button type="button" class="btn${cls}" ${attrs} aria-label="${label}" title="${label}">${svg}</button>`;
    const house = [
      r.status === 'bad' ? '' : icon(`data-log="${id}"`, ICON.log, 'Log'),
      live || r.plan_state === 'settled' ? '' : icon(`data-archive="${id}" data-value="${runTab(r) !== 'archive'}"`, ICON.archive, runTab(r) === 'archive' ? 'Restore' : 'Archive'),
      ['ok', 'bad', 'cancelled'].includes(r.status) && r.plan_state !== 'settled' ? icon(`data-delete="${id}"`, ICON.trash, 'Delete', ' is-danger') : '',
    ].join('');
    return lead || house ? `<div class="run-lead">${lead}${house ? `<div class="run-house">${house}</div>` : ''}</div>` : '';
  }
  function runPane(r, paneId) {
    const [badgeClass, badge] = runState(r), actions = runPaneActions(r);
    const by = esc(r.started_by || 'local') + ' · ' + (r.status === 'draft' ? 'draft created ' + esc(stamp(r.created)) : 'started ' + esc(stamp(r.started || r.created)))
      + (runTab(r) === 'archive' && r.archived ? ' · archived ' + esc(shortDate(r.archived)) : '');
    return `<section class="run-pane${runTab(r) === 'archive' ? ' is-archived' : ''}" id="${paneId}" aria-label="Selected run ${esc(r.id)}"><div class="run-pane-top">`
      + `<p class="run-pane-date${r.report_date ? '' : ' empty'}"><span class="sr-only">FSNE report date </span>${esc(stampText(r.report_date))}</p><p class="run-pane-eyebrow">${esc(r.id)}</p></div>`
      + `<h2>${esc(r.label)}</h2><p class="run-pane-by">${by}</p>${r.status === 'ok' ? '' : `<p style="margin-top:12px"><span class="run-badge ${badgeClass}">${esc(badge)}</span></p>`}`
      + `${actions}${runNotices(r)}${runBody(r)}</section>`;
  }
  function runRow(r, selectedId, paneId, fresh) {
    const [badgeClass, badge] = runState(r), s = r.summary || {};
    let figure = '';
    if (s.total_closing_stock_bdt != null) figure = `${millions(s.total_closing_stock_bdt)} BDT<small>closing stock</small>`;
    else if (r.rows != null) figure = `${f(r.rows)}<small>batches</small>`;
    const quiet = r.superseded_by || ['cancelled', 'draft'].includes(r.status);
    return `<button type="button" class="run-row${quiet ? ' is-quiet' : ''}${fresh ? ' is-new' : ''}" data-select="${esc(r.id)}" aria-current="${r.id === selectedId}" aria-controls="${paneId}">`
      + `<span><b>${esc(r.label)}</b><span class="run-row-by"><span>${esc(r.id)}</span> · ${esc(r.started_by || 'local')} · ${r.status === 'draft' ? 'draft' : 'started'} ${esc(shortDate(r.started || r.created))}</span></span>`
      + `<span class="run-badge ${badgeClass}">${esc(badge)}</span><span class="run-row-fig">${figure}</span></button>`;
  }
  /** Report months newest first, with undated drafts on top; runs keep their newest-first order. */
  function byMonth(list) {
    const months = new Map();
    for (const r of list) {
      const month = r.report_date?.slice(0, 7) || '';
      if (!months.has(month)) months.set(month, []);
      months.get(month).push(r);
    }
    return [...months].sort(([a], [b]) => (a === '' ? -1 : b === '' ? 1 : b.localeCompare(a)));
  }
  function runLedger(list, tab, fresh) {
    const paneId = 'runPane-' + tab, selectedId = selectedRun[tab];
    const months = byMonth(list).map(([month, monthRuns]) => {
      const [node, badgeClass, badge, note] = monthState(month, runs.filter(r => (r.report_date?.slice(0, 7) || '') === month), tab);
      const title = month ? `${MONTHS[Number(month.slice(5, 7)) - 1][0]}${MONTHS[Number(month.slice(5, 7)) - 1].slice(1).toLowerCase()}<small>${month.slice(0, 4)}</small>` : '—<small>NO DATE</small>';
      return `<section class="run-month is-${node}" aria-label="${month ? esc(monthText(month)) : 'No report date'}"><div class="run-gutter is-${node}"><span class="run-node" aria-hidden="true"></span><h3>${title}</h3>`
        + `<span class="run-badge ${badgeClass}">${esc(badge)}</span><p>${note}</p></div>`
        + `<div class="run-rows">${monthRuns.map(r => runRow(r, selectedId, paneId, fresh.has(r.id))).join('')}</div></section>`;
    }).join('');
    const selected = list.find(r => r.id === selectedId);
    return `<div class="run-ledger"><div class="run-months">${months}</div>${selected ? runPane(selected, paneId) : ''}</div>`;
  }
  /* One cycle dialog at a time. Each call starts a new generation: a running action may open the
   * next dialog, and its completion must not re-enable controls that now belong to that dialog.
   * Confirm is enabled only while `ready()` holds and no write is running; close and cancel are
   * available except during a write. Returns `sync`, called whenever `ready()` may have changed. */
  let dialogGeneration = 0, writingGeneration = 0, reloadAfterDialog = false, requestDialogClose = () => {};
  // Chrome may skip the cancelable `cancel` event for a repeated Escape, and focus can sit outside the
  // dialog after a redraw, so Escape is decided here first; `cancel` covers other close requests.
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && $('#planDialog').open) {e.preventDefault(); requestDialogClose();}
  }, true);
  function closePlanDialog() {
    const dialog = $('#planDialog');
    dialogGeneration++;
    dialog.setAttribute('aria-busy', 'false');
    if ($('#planDialogBusy')) {
      $('#planDialogBusy').hidden = true;
      $('#planDialogBusy').textContent = '';
    }
    if (dialog.open) dialog.close();
  }
  function cycleDialog(title, content, label, action, {ready = () => true, runId = null, review = false, closeWarning = () => '', busyLabel = '', busyText = ''} = {}) {
    const dialog = $('#planDialog'), generation = ++dialogGeneration;
    const sync = () => {
      if (generation !== dialogGeneration) return;
      const writing = writingGeneration === generation;
      dialog.setAttribute('aria-busy', writing ? 'true' : 'false');
      $('#planConfirm').disabled = writing || !ready();
      $('#planConfirm').textContent = writing ? (busyLabel || label + '…') : label;
      $('#planCancel').disabled = writing;
      if ($('#planClose')) $('#planClose').disabled = writing;
      if ($('#planDialogBusy')) {
        $('#planDialogBusy').hidden = !writing;
        $('#planDialogBusy').textContent = writing ? (busyText || 'Saving changes…') : '';
      }
    };
    dialog.classList.toggle('is-review', review);
    $('#planTitle').textContent = title;
    $('#planBody').html = content;
    $('#planDialogError').hidden = true;
    $('#planConfirm').textContent = label;
    const mayClose = () => writingGeneration !== generation && (!closeWarning() || confirm(closeWarning()));
    const requestClose = () => {
      if (generation === dialogGeneration && mayClose()) closePlanDialog();
    };
    requestDialogClose = requestClose;
    $('#planCancel').onclick = requestClose;
    if ($('#planClose')) $('#planClose').onclick = requestClose;
    const outsideDialog = e => {
      if (e.target !== dialog) return false;
      const rect = dialog.getBoundingClientRect();
      return e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom;
    };
    let backdropDown = false;
    dialog.onmousedown = e => {backdropDown = outsideDialog(e);};
    dialog.onclick = e => {
      const wasBackdrop = backdropDown;
      backdropDown = false;
      if (wasBackdrop && outsideDialog(e)) requestClose();
    };
    dialog.oncancel = e => {e.preventDefault(); requestClose();};
    $('#planConfirm').onclick = async () => {
      if (generation !== dialogGeneration || writingGeneration === generation || !ready()) return;
      writingGeneration = generation;
      sync();
      $('#planDialogError').hidden = true;
      try {await action();}
      catch (e) {if (generation === dialogGeneration) dialogError(e.message, runId, e.guidance);}
      finally {
        if (writingGeneration === generation) writingGeneration = 0;
        sync();
      }
    };
    sync();
    if (!dialog.open) dialog.showModal();
    return sync;
  }
  /** Plain server message, with a fresh-download, check-again, refresh-conflicts, or developer-log prompt. */
  function dialogError(message, runId, guidance = null) {
    if (isDeveloperGuidance(guidance)) {
      const ref = guidance?.technical?.error ? ` (${guidance.technical.error})` : '';
      $('#planDialogError').html = `<b>Developer reference:</b> ${esc(message)}${esc(ref)} <span>Share the FSNE log with the developer.</span> <button type="button" class="btn sm" data-open-app-log>Open FSNE log</button>`;
      $('#planDialogError').hidden = false;
      bindGuidanceActions($('#planDialogError'));
      return;
    }
    const {kind, advice} = FSNEPlanReview.failureAdvice(message);
    const link = kind === 'export' && runId ? ` <a href="${esc(apiUrl('runs/' + runId + '/report.xlsx'))}" download>Download a fresh input file</a>` : '';
    const again = kind === 'recheck' && runId ? ' <button type="button" class="btn sm" data-recheck>Check a file again</button>' : '';
    const refreshBtn = kind === 'refresh-conflicts' && runId ? ' <button type="button" class="btn sm" data-refresh-conflicts>Refresh conflicts</button>' : '';
    $('#planDialogError').html = esc(message) + (advice ? ` <span>${esc(advice)}</span>` : '') + link + again + refreshBtn;
    $('#planDialogError').hidden = false;
    const recheck = $('#planDialogError [data-recheck]');
    if (recheck) recheck.onclick = () => uploadPlan(runId);
    const refreshConflicts = $('#planDialogError [data-refresh-conflicts]');
    if (refreshConflicts) refreshConflicts.onclick = () => resolveConflicts(runId);
  }
  function reloadReport() {
    if (reloadingReport) return;
    // Never discard an open review or confirmation; reload once it closes.
    if ($('#planDialog').open) {reloadAfterDialog = true; return;}
    reloadingReport = true;
    location.reload();
  }
  $('#planDialog').addEventListener('close', () => {
    $('#planDialog').setAttribute('aria-busy', 'false');
    if ($('#planDialogBusy')) $('#planDialogBusy').hidden = true;
    if (reloadAfterDialog) {reloadAfterDialog = false; reloadReport();}
  });
  async function cycleDone(meta, message) {
    reloadAfterDialog = false;
    closePlanDialog();
    $('#appNotice').textContent = message + (meta.plan_state === 'settled' && !meta.settlement.commit.ok ? ' · settled, not committed' : '');
    const tab = runTab(meta);
    selectedRun[tab] = meta.id;
    if (loadedRun?.id === meta.id) {
      sessionStorage.setItem('fsne-return-run:' + basePath, JSON.stringify({tab, id: meta.id}));
      reloadReport();
    } else {
      await refresh();
      $(`#obTabs [data-t="${tab}"]`).click();
    }
  }
  function uploadPlan(id) {
    const sync = cycleDialog('Upload action plan', '<p>Choose the file returned by sales. Only action_plan and mitigation_status are taken from it; classification changes are reviewed next.</p><input id="returnedPlan" type="file" accept=".xlsx" aria-label="Returned action plan">', 'Check file', async () => {
      const file = $('#returnedPlan').files[0];
      const check = await api('runs/' + id + '/action-plan/check', {method:'PUT', headers:{'X-Filename':encodeURIComponent(file.name)}, body:file});
      reviewPlan(id, file.name, check);
    }, {ready: () => !!$('#returnedPlan')?.files.length, runId: id, busyLabel: 'Checking file…', busyText: 'Checking the returned action plan…'});
    $('#returnedPlan').onchange = sync;
  }
  /** Review one check token. Decisions live only with this token; a new check starts empty. */
  function reviewPlan(id, filename, check) {
    const review = new FSNEPlanReview.PlanReview(check);
    let controller = null;
    const sync = cycleDialog('Review returned plan', '', 'Accept reviewed plan', async () => {
      try {
        // Accept rebuilds the run's view; allow the server's full rebuild time.
        const meta = await api('runs/' + id + '/action-plan/accept', {method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(review.payload()), signal: AbortSignal.timeout(65 * 60 * 1000)});
        await cycleDone(meta, id + ' · Action plan view (not settled)');
      } catch (e) {
        if (FSNEPlanReview.failureAdvice(e.message).kind) review.expire();
        const key = FSNEPlanReview.errorBatch(e.message, review);
        if (key && review.reveal(key)) controller.draw();
        else controller.summary();
        throw e;
      }
    }, {ready: () => review.ready(), runId: id, review: true, busyLabel: 'Accepting plan…', busyText: 'Applying reviewed plan and rebuilding reports…',
      closeWarning: () => review.decisions.size && !review.expired ? 'Close this review? Your classification decisions for this check will be discarded.' : ''});
    controller = FSNEPlanReview.mountReview($('#planBody'), review, {filename, onChange: sync, announce: text => {$('#appNotice').textContent = text;}});
    sync();
  }
  async function resolveConflicts(id) {
    const startGen = dialogGeneration;
    try {
      const data = await api('runs/' + id + '/conflicts');
      if (dialogGeneration !== startGen) return;
      if (!Number(data.conflicts || 0)) {
        if ($('#planDialog').open) closePlanDialog();
        await refresh();
        $('#appNotice').textContent = id + ' · No classification conflicts remain.';
        return;
      }
      const resolver = new FSNEPlanReview.ConflictResolver(data);
      let controller = null;
      const sync = cycleDialog('Resolve classification conflicts', '', 'Apply resolutions', async () => {
        try {
          const meta = await api('runs/' + id + '/conflicts/resolve', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(resolver.payload()), signal: AbortSignal.timeout(65 * 60 * 1000),
          });
          const remaining = Number(meta.classification?.conflicts || 0);
          await cycleDone(meta, id + (remaining ? ` · ${plural(remaining, 'conflict')} remaining` : ' · All conflicts resolved'));
        } catch (e) {
          if (FSNEPlanReview.failureAdvice(e.message).kind === 'refresh-conflicts') resolver.expire();
          const key = FSNEPlanReview.errorBatch(e.message, resolver);
          if (key && resolver.reveal(key)) controller.draw();
          else controller.summary();
          throw e;
        }
      }, {ready: () => resolver.ready(), runId: id, review: true, busyLabel: 'Applying resolutions…', busyText: 'Applying resolutions and rebuilding reports…',
        closeWarning: () => resolver.decisions.size && !resolver.expired ? 'Close this conflict resolver? Your unsaved resolutions will be discarded.' : ''});
      controller = FSNEPlanReview.mountConflictResolver($('#planBody'), resolver, {
        onChange: sync, announce: text => {$('#appNotice').textContent = text;},
      });
      sync();
    } catch (e) {error(e.message);}
  }
  async function settleMonth(id) {
    try {
      const check = await api('runs/' + id + '/settlement-check');
      const blocked = Number(check.conflicts || 0) > 0;
      const sync = cycleDialog('Settle month', FSNEPlanReview.settlementMarkup(check) + (check.without_plan && !blocked ? '<p class="plan-warning"><b>No action plan has been uploaded.</b> The final file will contain the run’s current calculated and reviewed statuses.</p><label class="plan-confirmation"><input id="settleWithoutPlan" type="checkbox">I confirm settlement without a returned plan, using the current statuses.</label>' : ''), check.without_plan ? 'Settle without a plan' : 'Confirm settlement', async () => {
        const meta = await post('runs/' + id + '/settle', {confirm:true, snapshot:check.snapshot, confirm_without_plan:check.without_plan});
        await cycleDone(meta, id + ' · Final view');
      }, {ready: () => !blocked && (!check.without_plan || !!$('#settleWithoutPlan')?.checked), runId: id, busyLabel: 'Settling month…', busyText: 'Publishing settled snapshot to history…'});
      if (check.without_plan && !blocked) $('#settleWithoutPlan').onchange = sync;
      const openResolver = $('#planBody [data-resolve-conflicts]');
      if (openResolver) openResolver.onclick = () => resolveConflicts(id);
    } catch (e) {error(e.message);}
  }
  function reopenMonth(id) {
    cycleDialog('Reopen month', '<p>Remove this month’s settled history in a new local commit and return to the earlier view. Later runs that used this month will be marked out of date.</p>', 'Confirm reopen', async () => {
      const meta = await post('runs/' + id + '/reopen', {confirm:true});
      await cycleDone(meta, id + ' reopened' + (!meta.reopened.commit.ok ? ' · history removal not committed' : ''));
    }, {busyLabel: 'Reopening month…', busyText: 'Reopening settled month…'});
  }
  /** Log drawer steps, read from the pipeline's own step markers. A failure is attached to the step it stopped at. */
  function logFailureMarkup(run) {
    if (!run) return '';
    if (run.error_guidance) {
      const isDev = isDeveloperGuidance(run.error_guidance);
      return `<div class="run-log-guide${isDev ? ' is-dev' : ''}">${guidanceBody(run.error_guidance, run.error, {stepsLabel: isDev ? 'Report to developer' : 'What to do next'})}</div>`;
    }
    return run.error ? `<p>${esc(run.error)}</p>` : '';
  }
  function logSteps(raw, run) {
    const steps = [...raw.matchAll(/^=== Step (\d+) of (\d+): (.*?) ===$/gm)];
    const failed = run?.status === 'bad', items = steps.map((m, i) => {
      const last = i === steps.length - 1;
      const state = !last || run?.status === 'ok' ? 'done' : failed ? 'bad' : run?.status === 'running' ? 'current' : 'skipped';
      return `<li class="is-${state}"><span class="run-node" aria-hidden="true"></span><div><b>Step ${m[1]} of ${m[2]}</b><p>${esc(sentence(m[3]))}</p>${last && failed ? logFailureMarkup(run) : ''}</div></li>`;
    });
    if (!steps.length && (run?.error || run?.error_guidance)) items.push(`<li class="is-bad"><span class="run-node" aria-hidden="true"></span><div><b>Error</b>${logFailureMarkup(run)}</div></li>`);
    return items.join('') || '<li class="run-log-empty">No pipeline steps have run yet.</li>';
  }
  async function openLog(button) {
    const id = button.dataset.log;
    try {
      const response = await fetch(apiUrl('runs/' + id + '/log'), {cache:'no-store'});
      if (!response.ok) throw new Error('Could not load the run log');
      const raw = await response.text();
      const run = runs.find(r => r.id === id);
      $('#runLogRun').textContent = id + (run ? ' · ' + run.label : '');
      $('#runLogSummary').html = logSteps(raw, run);
      bindGuidanceActions($('#runLogSummary'));
      $('#runLog').textContent = raw || 'No technical details yet.';
      if (!$('#runLogPanel').open) $('#runLogPanel').showModal();
    } catch (e) {error(e.message, e.guidance);}
  }
  $('#closeRunLog').onclick = () => $('#runLogPanel').close();
  $('#runLogPanel').addEventListener('click', e => {if (e.target === e.currentTarget) e.currentTarget.close();});

  // Polling redraws only when a run or the selection changed, so focus and scroll survive.
  let drawnKey = '', drawnIds = null;
  const selectedRun = {runs: null, settled: null, archive: null};
  const FOCUS_KEYS = ['select', 'open', 'plan', 'resolve', 'settle', 'reopen', 'log', 'archive', 'delete', 'cancel'];
  /** Selector that finds the focused run control again after a redraw, or null. */
  function focusTarget(el) {
    const list = el?.closest?.(Object.values(RUN_LISTS).join(', '));
    if (!list) return null;
    const name = FOCUS_KEYS.find(k => el.dataset[k] != null);
    return name ? `#${list.id} [data-${name}="${CSS.escape(el.dataset[name])}"]` : null;
  }
  /** Keep each tab's selection. A run that just appeared is selected so its progress is in view;
   *  otherwise start on a run in flight, then one waiting for its action plan or settlement. */
  function keepSelection(tab, list, fresh) {
    const arrived = list.find(r => fresh.has(r.id));
    if (arrived) {selectedRun[tab] = arrived.id; return;}
    if (list.some(r => r.id === selectedRun[tab])) return;
    const pending = list.find(r => ['running', 'queued'].includes(r.status))
      || list.find(r => r.status === 'ok' && r.plan_state !== 'settled' && !r.out_of_date && !r.superseded_by);
    selectedRun[tab] = (pending || list[0])?.id ?? null;
  }
  function drawRuns() {
    const active = runs.filter(r => runTab(r) === 'runs');
    const settled = runs.filter(r => runTab(r) === 'settled');
    const archived = runs.filter(r => runTab(r) === 'archive');
    const fresh = new Set(drawnIds ? runs.filter(r => !drawnIds.has(r.id)).map(r => r.id) : []);
    keepSelection('runs', active, fresh);
    keepSelection('settled', settled, fresh);
    keepSelection('archive', archived, fresh);
    const key = JSON.stringify([online, draft?.id ?? null, runs, selectedRun]);
    if (key === drawnKey) return;
    drawnKey = key;
    drawnIds = new Set(runs.map(r => r.id));
    const refocus = focusTarget(document.activeElement);
    const empty = (title, text, action = '') => `<div class="runs-empty"><span class="runs-empty-stub" aria-hidden="true"><b>DD</b><b>MMM</b><small>YYYY</small></span><div><b>${title}</b><p>${text}</p>${action}</div></div>`;
    $('#runsT').html = active.length ? runLedger(active, 'runs', fresh) : online
      ? empty('No ongoing runs', 'Start a new month in Setup, or reopen a month from Settled months.', `<button type="button" class="btn run-btn" data-goto-setup>Go to Setup${ICON.open}</button>`)
      : empty('Runs live in the app', 'Open the live app to see each run and move it through the month.');
    $('#settledT').html = settled.length ? runLedger(settled, 'settled', fresh)
      : empty('No settled months yet', 'Settle a completed run from Ongoing runs to save the official monthly result.');
    $('#archiveT').html = archived.length ? runLedger(archived, 'archive', fresh)
      : empty('No archived runs', 'Earlier attempts appear here when another run settles the same month, or when you archive them.');
    if (refocus) $(refocus)?.focus({preventScroll: true});
    $('#runsN').textContent = active.length || ''; $('#settledN').textContent = settled.length || ''; $('#archN').textContent = archived.length || '';
    const running = runs.filter(r => ['queued', 'running'].includes(r.status)).length;
    $('#runCount').textContent = running ? running + ' running' : '';
    const newest = runs.find(r => r.status !== 'draft');
    document.title = running ? 'Running · FSNE' : newest?.status === 'ok' ? 'Done · FSNE' : 'FSNE';
    $$('[data-select]').forEach(b => b.onclick = () => {
      const tab = Object.keys(RUN_LISTS).find(key => b.closest(RUN_LISTS[key])), id = b.dataset.select;
      selectedRun[tab] = id;
      drawRuns();
      $(`${RUN_LISTS[tab]} [data-select="${CSS.escape(id)}"]`)?.focus({preventScroll: true});
    });
    $$('[data-open]').forEach(link => link.onclick = e => {
      if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      if (link.pathname !== location.pathname || link.search !== location.search) return;
      // A fragment-only link does not reload the dashboard or run its startup navigation.
      e.preventDefault();
      history.replaceState(history.state, '', link.href);
      reloadReport();
    });
    $$('[data-plan]').forEach(b => b.onclick = () => uploadPlan(b.dataset.plan));
    $$('[data-resolve]').forEach(b => b.onclick = () => resolveConflicts(b.dataset.resolve));
    $$('[data-settle]').forEach(b => b.onclick = () => settleMonth(b.dataset.settle));
    $$('[data-reopen]').forEach(b => b.onclick = () => reopenMonth(b.dataset.reopen));
    $$('[data-archive]').forEach(b => b.onclick = async () => {
      b.disabled = true;
      try {
        const meta = await post('runs/' + b.dataset.archive + '/' + (b.dataset.value === 'true' ? 'archive' : 'restore'));
        await refresh();
        const tab = runTab(meta);
        selectedRun[tab] = meta.id;
        drawRuns();
        $(`#obTabs [data-t="${tab}"]`).click();
      }
      catch (e) {error(e.message); b.disabled = false;}
    });
    $$('[data-cancel]').forEach(b => b.onclick = async () => {
      if (!confirm('Cancel this run?')) return;
      try {await post('runs/' + b.dataset.cancel + '/cancel'); await refresh();} catch (e) {error(e.message);}
    });
    $$('[data-delete]').forEach(b => b.onclick = async () => {
      if (!confirm('Delete this run and its files? Later runs may have used it as history.')) return;
      try {await post('runs/' + b.dataset.delete + '/delete'); await refresh();} catch (e) {error(e.message);}
    });
    $$('[data-log]').forEach(b => b.onclick = () => openLog(b));
    $$('[data-goto-setup], [data-resume]').forEach(b => b.onclick = () => $('#obTabs [data-t="setup"]').click());
    $$('[data-open-app-log]').forEach(b => b.onclick = () => $('#appLog')?.click());
  }
  // Up and down arrows move the selection through a ledger's runs.
  for (const list of Object.values(RUN_LISTS)) {
    $(list).addEventListener('keydown', e => {
      const row = e.target.closest('.run-row'), step = {ArrowDown: 1, ArrowUp: -1}[e.key];
      if (!row || !step) return;
      e.preventDefault();
      const rows = $$(list + ' .run-row');
      rows[Math.max(0, Math.min(rows.length - 1, rows.indexOf(row) + step))].click();
    });
  }
  // Running runs count their elapsed time between polls only while visible and active.
  setInterval(() => {
    if (document.hidden || !$('#v-onboarding').classList.contains('on')) return;
    if (!runs.some(r => r.status === 'running' || r.status === 'queued')) return;
    $$('[data-since]').forEach(el => {el.textContent = elapsed(el.dataset.since);});
  }, 1000);
  const ledes = {setup: $('#v-onboarding>.head .lede').textContent, runs: 'Current work: calculate a report, return its action plan, then settle the month.', settled: 'Official monthly results, preserved with their inputs and final action plans. Reopen a month to make changes.', archive: 'Earlier attempts kept for reference. Restore a run to continue, or delete it to free storage.'};
  $$('#obTabs .tab').forEach(tab => tab.addEventListener('click', () => {$('#v-onboarding>.head .lede').textContent = ledes[tab.dataset.t];}));
  const returnKey = 'fsne-return-run:' + basePath;
  try {
    const returnRun = JSON.parse(sessionStorage.getItem(returnKey) || 'null');
    if (RUN_LISTS[returnRun?.tab]) {
      selectedRun[returnRun.tab] = returnRun.id;
      $(`#obTabs [data-t="${returnRun.tab}"]`).click();
    }
  } catch { /* Ignore an expired navigation hint. */ }
  sessionStorage.removeItem(returnKey);
  async function refresh() {
    if (reloadingReport) return;
    runs = await api('runs'); drawRuns();
    const current = runs.find(r => r.id === loadedRun?.id);
    const coreVersion = r => JSON.stringify([r?.plan_state, r?.accepted_revision, r?.plan_upload?.revision, r?.out_of_date, r?.settlement?.commit, r?.reopened]);
    if (current && loadedRun) {
      if (coreVersion(current) !== coreVersion(loadedRun)) {reloadReport(); return;}
      if (loadedRun.classification_pending && !current.classification_pending) {
        loadedRun = current;
      } else if (!loadedRun.classification_pending && !current.classification_pending
          && current.classification?.conflicts !== loadedRun.classification?.conflicts) {
        reloadReport(); return;
      }
    }
    const run = runs.find(r => r.id === trackedRun);
    if (run && !busy && !draft && ['ok', 'bad', 'cancelled'].includes(run.status)) {
      $('#appNotice').textContent = run.id + (run.status === 'ok' ? ' completed. Open results in Runs.' : run.status === 'bad' ? ' failed. See Runs for details.' : ' was cancelled.');
    }
  }
  let pollTimer = 0;
  function pollDelay() {
    if (runs.some(r => r.classification_pending)) return 1200;
    if (runs.some(r => r.status === 'running' || r.status === 'queued')) return 2500;
    return $('#v-onboarding').classList.contains('on') ? 5000 : 15000;
  }
  async function poll() {
    clearTimeout(pollTimer);
    if (polling || reloadingReport || document.hidden) return;
    polling = true;
    try {await refresh();}
    catch (e) {error('Could not refresh runs: ' + e.message);}
    finally {
      polling = false;
      if (!reloadingReport && !document.hidden) pollTimer = setTimeout(poll, pollDelay());
    }
  }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && online && !reloadingReport) poll();
  });
  $('#discardDraft').onclick = async () => {
    await pendingSettings;
    if (!draft || busy || !confirm('Discard this draft and its uploaded files?')) return;
    busy = true; controls();
    try {await post('runs/' + draft.id + '/discard'); slotIssues.clear(); configIssue = null; showDraft(null); $('#sLabel').value = ''; error(''); $('#appNotice').textContent = 'Draft discarded. Upload files to start a new run.'; await refresh();}
    catch (e) {error(e.message, e.guidance);}
    finally {busy = false; controls();}
  };
  $('#runBtn').onclick = async () => {
    await pendingSettings;
    if (busy || !online || !draft || slotIssues.size || configIssue || !$('#sDate').value || requiredSlots.some(([slot]) => !selected.has(slot))) return;
    const previous = runs.find(r => r.status === 'ok' && r.report_date?.slice(0, 7) === $('#sDate').value);
    if (previous && !confirm('A completed run already exists for this FSNE month (' + previous.id + '). Start another run? History changes only when you settle it.')) return;
    busy = true; error(''); controls();
    try {
      await persistSettings();
      const id = draft.id;
      try {
        await post('runs/' + id + '/start', {label: $('#sLabel').value});
      } catch (e) {
        if (!e.previousUnsettled) throw e;
        if (!confirm(e.message + '\n\nStart anyway? Last-month entry columns will be empty and no statuses will carry over.')) return;
        await post('runs/' + id + '/start', {label: $('#sLabel').value, override_unsettled:true});
      }
      trackedRun = id;
      slotIssues.clear(); configIssue = null;
      showDraft(null); $('#sLabel').value = '';
      $('#appNotice').textContent = id + ' accepted. Follow its progress in Runs.';
      $$('#obTabs .tab')[1].click();
      await refresh();
    } catch (e) {error(e.message, e.guidance);}
    finally {busy = false; controls(); refresh().catch(() => {});}
  };
  async function init() {
    try {
      const context = await api('context' + location.search);
      loadedRun = context.run;
      $('#storageNavDot')?.classList.toggle('on', Boolean(context.custom_storage));
      $('#reportIdentity').textContent = loadedRun ? loadedRun.id + ' · ' + loadedRun.label : HAS_REPORT ? 'Sample' : 'No report yet';
      $('#repRun').textContent = HAS_REPORT && STATUS.labels?.length ? STATUS.labels.at(-1) + ' snapshot' : (STATUS?._pending_upgrade ? 'Preparing report…' : '');
      $('.who b').textContent = context.user || 'local';
      online = true;
      $('#appNotice').textContent = loadedRun ? 'Upload your files to calculate a new run.' : HAS_REPORT ? 'Reports currently show the bundled sample. Upload your files to calculate a new run.' : 'No report yet. Upload three source files; secondary sales detects the next FSNE month.';
      await refresh();
      showDraft(runs.find(r => r.status === 'draft' && !r.archived) || null);
      if (draft) $('#appNotice').textContent = 'Draft ' + draft.id + ' resumed. Continue uploading files or start the run.';
      if (location.hash === '#results' && loadedRun && !$('#v-reports').classList.contains('on')) $('.item[data-r="overview"]').click();
      if (!reloadingReport && !document.hidden) pollTimer = setTimeout(poll, pollDelay());
    } catch {
      online = false;
      $('#appNotice').textContent = 'This is a saved report. Open the live app to upload files and run calculations.';
      drawRuns();
    }
    controls();
  }
  window.addEventListener('fsne:storage-changed', async () => {
    if (!online) return;
    selected.clear(); slotIssues.clear(); configIssue = null; showDraft(null); error('');
    await refresh();
    showDraft(runs.find(r => r.status === 'draft' && !r.archived) || null);
  });
  init();
})();

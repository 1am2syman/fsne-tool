// Read-only history verification and Parquet explorer, mounted with the normal app.
(() => {
  const $ = s => document.querySelector(s);
  const dialog = $('#hiDialog');
  if (!dialog) return;
  const fmt = n => Number(n).toLocaleString(undefined, {maximumFractionDigits: 7});
  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  const empty = msg => el('div', msg, 'hi-empty');
  let records = [], mode = 'compare', offset = 0, seq = 0, timer = 0, last = null;
  let controller = null, active = document.activeElement, pendingMonth = null;
  const limit = 50;

  async function api(part, params = {}, signal) {
    const url = new URL('api/storage/history' + part, location.href);
    for (const [k, v] of Object.entries(params)) if (v !== '') url.searchParams.set(k, v);
    const response = await fetch(url, {cache:'no-store', signal});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  }
  async function post(part, body) {
    const response = await fetch(new URL('api/storage/history' + part, location.href), {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  }
  const run = () => $('#hiSource').value;
  const filters = () => ({run: run(), file: $('#hiFile').value, town: $('#hiTown').value.trim(), sku: $('#hiSku').value.trim(), q: $('#hiSearch').value.trim(), offset, limit});

  function table(columns, rows, cls = '') {
    const wrap = el('div',undefined,'hi-table ' + cls);
    if (!rows.length) { wrap.append(empty('No rows match this selection.')); return wrap; }
    const grid = el('table'), head = el('thead'), header = el('tr'), body = el('tbody');
    for (const c of columns) { const th=el('th',c); th.scope='col'; header.append(th); }
    head.append(header);
    for (const row of rows) {
      const tr=el('tr');
      for (const c of columns) {
        const td=el('td', row[c] === null ? 'null' : String(row[c] ?? ''));
        td.title=td.textContent;
        if (row[c] === null) td.className='hi-null';
        tr.append(td);
      }
      body.append(tr);
    }
    grid.append(head,body); wrap.append(grid); return wrap;
  }

  function renderRecordNote() {
    const record = records.find(r => r.id === $('#hiFile').value);
    $('#hiRecordNote').textContent = record ? `${record.loaded_format} takes precedence for this record${!record.excel ? ' · no Excel counterpart' : ''}.` : '';
  }

  async function catalog() {
    const ticket = ++seq;
    controller?.abort(); controller = new AbortController();
    $('#hiError').hidden = true; $('#hiNotice').hidden = true;
    $('#hiContent').replaceChildren(empty('Reading history files…'));
    $('#hiFile').disabled = true;
    $('#hiPrev').disabled = $('#hiNext').disabled = true;
    $('#hiDownload').disabled = true; last = null;
    try {
      const data = await api('', {run:run()}, controller.signal);
      if (ticket !== seq || !dialog.open) return;
      records = data.records;
      $('#hiPath').textContent = data.path; $('#hiPath').title = data.path;
      $('#hiFile').replaceChildren(...records.map(r => new Option(`${r.name}${!r.parquet ? ' · Excel only' : !r.excel ? ' · Parquet only' : ''}`,r.id)));
      if (records.length) {
        const wanted = pendingMonth && new RegExp(`(?:^|[^0-9])${pendingMonth.replace('-', '[-_]')}`);
        const matches = wanted ? records.map((r, i) => wanted.test(r.id) ? i : -1).filter(i => i >= 0) : [];
        $('#hiFile').selectedIndex = matches.length ? matches[matches.length - 1] : records.length - 1;
      }
      pendingMonth = null;
      $('#hiFile').disabled = !records.length;
      offset = 0; renderRecordNote();
      if (!records.length) {
        $('#hiContent').replaceChildren(empty('No Excel or Parquet records in this history folder.'));
        $('#hiPage').textContent = '0 records';
      } else await load();
    } catch (e) { fail(e, ticket); }
  }

  function fail(error, ticket) {
    if (error.name === 'AbortError' || ticket !== seq || !dialog.open) return;
    $('#hiError').textContent = error.message; $('#hiError').hidden = false;
    $('#hiContent').replaceChildren(empty('Inspection could not finish. Check the file and try again.'));
    $('#hiPage').textContent = '';
    $('#hiPrev').disabled = $('#hiNext').disabled = true;
  }

  function hashes(data) {
    const box=el('details',undefined,'hi-hashes');
    box.append(el('summary','Fingerprints & source details'),el('p','Content SHA-256 v1 compares values independently of row and column order. Numeric spelling in measures and midnight dates is normalized; identifiers, text, whitespace and nulls stay distinct. File hashes identify bytes and differ across formats.'));
    for (const side of ['excel','parquet']) {
      const item=el('div');
      item.append(el('b',side==='excel' ? 'Excel' : 'Parquet · loaded'),el('code',data[side].path));
      for (const [name,key] of [['Content SHA-256','content_sha256'],['File SHA-256','file_sha256']]) {
        const label=el('label',name); label.append(el('code',data[side][key])); item.append(label);
      }
      item.append(el('span',`${fmt(data[side].rows)} rows · ${data[side].columns} columns`)); box.append(item);
    }
    return box;
  }

  function regeneration(data) {
    const box = el('div', undefined, 'hi-regen');
    const excel = data.excel?.file_sha256 ?? data.excel_file_sha256;
    const parquet = data.parquet?.file_sha256 ?? data.parquet_file_sha256 ?? null;
    const file = $('#hiFile').value;
    const verb = data.status === 'missing_parquet' ? 'Create' : 'Regenerate';
    const scope = run()
      ? `This changes the frozen copy inside ${run()} only. That run's already-built report is not recalculated, and shared history and other runs are not changed.`
      : 'This changes the shared history used by new runs. Frozen copies inside existing runs are not changed; choose a run as History source to regenerate those.';
    box.append(el('strong', `${verb} this ${run() ? 'frozen' : 'settled'} month's Parquet from its Excel`),
      el('p', `The whole Parquet record is rewritten from ${file}. ${parquet ? 'The current Parquet is kept beside it as a timestamped .bak file. ' : ''}${scope}`));
    const label = el('label', undefined, 'hi-regen-ack'), check = el('input');
    check.type = 'checkbox';
    label.append(check, el('span', `I understand this changes the settled numbers for ${file}.`));
    const go = el('button', `${verb} Parquet`, 'btn sm danger'); go.type = 'button'; go.disabled = true;
    check.addEventListener('change', () => { go.disabled = !check.checked; });
    go.addEventListener('click', async () => {
      go.disabled = check.disabled = true; go.textContent = 'Regenerating…';
      try {
        const result = await post('/regenerate', {file, run: run(), excel_sha256: excel, parquet_sha256: parquet, confirm: true});
        $('#hiNotice').textContent = `${verb === 'Create' ? 'Created' : 'Regenerated'} ${result.file.replace(/\.[^.]+$/, '.parquet')}: ${fmt(result.rows)} rows × ${result.columns} columns. ${result.backup ? 'Previous Parquet saved as ' + result.backup + '. ' : ''}New file SHA-256 ${result.parquet_sha256.slice(0, 16)}…`;
        $('#hiNotice').hidden = false;
        await load();
      } catch (e) {
        $('#hiError').textContent = e.message; $('#hiError').hidden = false;
        go.textContent = `${verb} Parquet`; check.disabled = false; go.disabled = !check.checked;
      }
    });
    box.append(label, go);
    return box;
  }

  function comparison(data) {
    const content=$('#hiContent'); content.replaceChildren();
    if (!data.excel) {
      content.append(empty(data.message));
      if (['missing_parquet', 'unreadable_parquet'].includes(data.status)) content.append(regeneration(data));
      return 0;
    }
    const scoped = data.scope.town || data.scope.sku;
    const invalid = data.status === 'invalid_keys';
    const verdict=el('div',undefined,`hi-verdict ${data.same_content && !invalid ? 'is-ok' : 'is-diff'}`);
    verdict.append(el('strong',invalid ? 'Cannot confirm: invalid batch keys' : data.same_content ? 'Data matches' : 'Data differs'));
    verdict.append(el('span',`${scoped ? `Selection: ${data.scope_match ? 'matches' : invalid ? 'cannot compare' : 'differs'} · ` : ''}Full-file fingerprints ${data.same_content ? 'match' : 'differ'}`));
    const dates=[...new Set([...data.excel.report_dates,...data.parquet.report_dates])];
    content.append(verdict,el('p',`Stored report date: ${dates.join(', ') || 'unavailable'}. Movement uses this date, not the filename month.`,'hi-date'));
    if (!invalid) {
      const metrics=el('div',undefined,'hi-metrics');
      for (const [k,v] of [['Matched batches',data.matched_batches],['Changed batches',data.changed_batches],['Changed cells',data.changed_cells],['Excel only',data.excel_only_count],['Parquet only',data.parquet_only_count]]) {
        const item=el('div'); item.append(el('span',k),el('b',fmt(v))); metrics.append(item);
      }
      content.append(metrics);
    }
    const issues=[];
    if (!data.same_schema) issues.push('Column types or order differ.');
    if (!data.row_order_matches) issues.push('Batch row order differs.');
    if (data.excel_only_columns.length) issues.push('Excel-only columns: '+data.excel_only_columns.join(', '));
    if (data.parquet_only_columns.length) issues.push('Parquet-only columns: '+data.parquet_only_columns.join(', '));
    if (invalid) for (const side of ['excel','parquet']) {
      const k=data[side].key_issues;
      issues.push(`${side}: ${k.missing_column ? 'batch_index column missing' : `${k.nulls} blank keys, ${k.duplicates} rows with duplicate keys`}.`);
    }
    if (issues.length) { const warning=el('div',undefined,'hi-warning'); issues.forEach(i=>warning.append(el('p',i))); content.append(warning); }
    const excelKeysOk = !Object.values(data.excel.key_issues).some(Boolean);
    if (['different', 'invalid_keys'].includes(data.status) && (excelKeysOk || data.status === 'different')) content.append(regeneration(data));
    content.append(hashes(data));
    if (scoped) content.append(el('p','Counts, totals and details below use the Town / SKU selection. Fingerprints always cover the full file.','hi-caption'));
    const stats=(data.column_differences || []).map(r=>({Column:r.column,'Changed cells':fmt(r.changed),'Excel total':r.excel_total == null ? '—' : fmt(r.excel_total),'Parquet total':r.parquet_total == null ? '—' : fmt(r.parquet_total),'Δ Parquet − Excel':r.total_delta == null ? '—' : fmt(r.total_delta),'Largest cell Δ':r.max_absolute_delta == null ? '—' : fmt(r.max_absolute_delta)}));
    if (stats.length) content.append(el('h3','Differences by column'),table(Object.keys(stats[0]),stats,'hi-stats'));
    if (data.differences) {
      content.append(el('h3',`Changed cells · ${fmt(data.differences.total)} matching search`),table(['batch_index','Town','Material Code','column','excel','parquet','parquet_minus_excel'],data.differences.rows));
      content.append(el('h3',`Missing batches · ${fmt(data.missing_batches.total)} matching search`),table(['batch_index','source','Town','Material Code'],data.missing_batches.rows));
    }
    return Math.max(data.differences?.total || 0,data.missing_batches?.total || 0);
  }

  function explorer(data) {
    const meta=el('div',undefined,'hi-explorer-meta');
    meta.append(el('strong',`${fmt(data.file.rows)} rows × ${data.file.columns} columns`),el('span',`Report date: ${data.file.report_dates.join(', ') || 'unavailable'}`));
    const schema=data.file.schema.map(c=>({Column:c.name,Type:c.type,Nulls:fmt(c.nulls)}));
    const details=el('details',undefined,'hi-hashes');
    details.append(el('summary','Schema & file SHA-256'),el('code',data.file.path),el('code',data.file.file_sha256),table(['Column','Type','Nulls'],schema));
    $('#hiContent').replaceChildren(meta,details,table(data.columns,data.rows,'hi-data'));
    return data.total;
  }

  async function load() {
    clearTimeout(timer);
    if (!$('#hiFile').value || !dialog.open) return;
    const ticket=++seq;
    controller?.abort(); controller=new AbortController();
    $('#hiError').hidden=true;
    $('#hiContent').replaceChildren(empty(mode==='compare' ? 'Comparing every batch and column…' : 'Reading Parquet rows…'));
    $('#hiPrev').disabled=$('#hiNext').disabled=true;
    $('#hiDownload').disabled=true; $('#hiPage').textContent='Checking…'; last=null;
    try {
      const data=await api('/'+mode,filters(),controller.signal);
      if (ticket!==seq || !dialog.open) return;
      last=data; $('#hiDownload').disabled=false;
      const total=mode==='compare' ? comparison(data) : explorer(data);
      $('#hiPage').textContent=total ? `${fmt(offset+1)}–${fmt(Math.min(offset+limit,total))} of ${fmt(total)} ${mode==='compare' ? 'detail rows' : 'rows'}` : 'No detail rows';
      $('#hiPrev').disabled=offset===0; $('#hiNext').disabled=offset+limit>=total;
    } catch (e) { fail(e,ticket); }
  }

  async function open(initialMode, options = {}) {
    active=document.activeElement; mode=initialMode; pendingMonth=options.month || null;
    $('#hiSource').replaceChildren(new Option('Active shared history',''));
    const current=new URL(location.href).searchParams.get('run');
    if (current) $('#hiSource').append(new Option(current+' · frozen history',current));
    for (const tab of document.querySelectorAll('[data-hi-mode]')) tab.setAttribute('aria-selected',String(tab.dataset.hiMode===mode));
    dialog.showModal(); catalog();
    try {
      const response=await fetch(new URL('api/runs',location.href),{cache:'no-store'});
      if (!response.ok) return;
      const runs=await response.json();
      if (!dialog.open) return;
      for (const r of runs) if (r.id!==current) $('#hiSource').append(new Option(`${r.id} · ${r.label || 'frozen history'}`,r.id));
    } catch { /* Shared history remains usable if the run list cannot load. */ }
  }

  window.fsneHistoryInspector = {open};
  $('#stVerifyHistory')?.addEventListener('click',()=>open('compare'));
  $('#stExploreHistory')?.addEventListener('click',()=>open('explore'));
  $('#hiClose').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',()=>{ ++seq; controller?.abort(); clearTimeout(timer); active?.focus(); });
  $('#hiSource').addEventListener('change',catalog);
  $('#hiFile').addEventListener('change',()=>{ offset=0; renderRecordNote(); load(); });
  $('#hiRefresh').addEventListener('click',()=>{ offset=0; load(); });
  for (const tab of document.querySelectorAll('[data-hi-mode]')) tab.addEventListener('click',()=>{
    mode=tab.dataset.hiMode; offset=0;
    for (const t of document.querySelectorAll('[data-hi-mode]')) t.setAttribute('aria-selected',String(t===tab));
    load();
  });
  for (const id of ['hiTown','hiSku','hiSearch']) $('#'+id).addEventListener('input',()=>{ offset=0; clearTimeout(timer); ++seq; controller?.abort(); timer=setTimeout(load,350); });
  $('#hiPrev').addEventListener('click',()=>{ offset=Math.max(0,offset-limit); load(); });
  $('#hiNext').addEventListener('click',()=>{ offset+=limit; load(); });
  $('#hiDownload').addEventListener('click',()=>{
    if (!last) return;
    const url=URL.createObjectURL(new Blob([JSON.stringify(last,null,2)],{type:'application/json'}));
    const link=document.createElement('a'); link.href=url; link.download='history-inspection.json'; link.click(); URL.revokeObjectURL(url);
  });
})();

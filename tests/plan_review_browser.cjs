// Widescreen browser check of the returned-plan review and settlement dialogs in the real rendered page.
// Run: node tests/plan_review_browser.cjs   (needs .venv Python and Chromium; FSNE_CHROMIUM overrides the binary)
// The run API is stubbed inside the page, so no server, run data or network is used. Screenshots go to
// FSNE_REVIEW_SHOTS (default: <tmp>/fsne-plan-review-browser). Not part of `node --test tests/*.test.cjs`.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const http = require('node:http');
const {spawn, execFileSync} = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const OUT = process.env.FSNE_REVIEW_SHOTS || path.join(os.tmpdir(), 'fsne-plan-review-browser');
const python = process.env.FSNE_PYTHON || path.join(ROOT, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const chromiumPath = process.env.FSNE_CHROMIUM || '/usr/bin/chromium';
const GOOD = 'RSL>10M_Good stock';
const RUN = 'RUN-0001';

/** Server-shaped review rows: 130 required changes plus conflicts, unknowns, notes and plan-only edits. */
function fixture() {
  const base = {before_plan: 'Push sales', proposed_plan: 'Push sales', source: 'returned', issue: null, exposure_bdt: 15000, exposure_kl: 0.42,
    lnd_fc_bdt: 1200, lnd_fc_kl: 0.04, rsl_days: 232, lm_mitigation_status: 'Actionable', lm_action_plan: 'Sales Push',
    suggested_status: 'Actionable', good_valid: false,
    requires_resolution: true, classification_conflict: false, change_kind: 'classification', note_proposed_status: null, note_proposed_plan: null};
  const review = [
    {...base, batch_index: 'DHK|4410021|B771', before_status: GOOD, proposed_status: GOOD, change_kind: 'conflict', classification_conflict: true, rsl_days: 340, issue: 'Good stock has positive exposure or LND'},
    {...base, batch_index: 'CTG|4410055|C102', before_status: 'Actionable', proposed_status: GOOD, classification_conflict: true, rsl_days: 232, issue: 'Good stock requires >10M RSL (rsl_days > 300); has positive exposure or LND; has missing exposure amounts', exposure_bdt: null, exposure_kl: 0.003, lnd_fc_bdt: null, lnd_fc_kl: 0},
    {...base, batch_index: 'SYL|4410090|A008', before_status: 'Actionable', proposed_status: 'Pending TM', issue: 'Unknown classification', exposure_bdt: 0.4, rsl_days: 80, suggested_status: 'Not actionable'},
    {...base, batch_index: 'KHL|4410120|D310', before_status: 'Not actionable', proposed_status: null, change_kind: 'cleared', rsl_days: 75, suggested_status: 'Not actionable'},
    {...base, batch_index: 'DHK|4410022|B772', before_status: GOOD, proposed_status: 'Actionable', classification_conflict: true, rsl_days: 360, issue: 'Good stock has positive exposure or LND'},
    {...base, batch_index: 'RAJ|4410150|E555', before_status: 'Actionable', proposed_status: 'Actionable', proposed_plan: 'Transfer to Bogura', requires_resolution: false, change_kind: 'plan'},
    {...base, batch_index: 'BAR|4410180|F020', before_status: 'Actionable', proposed_status: 'Actionable', requires_resolution: false, change_kind: 'plan', source: 'previous_exact+notes', issue: 'Draft note differs from baseline', note_proposed_status: 'Not actionable'},
  ];
  for (let i = 0; i < 126; i++) review.push({...base, batch_index: `DHK|${4420000 + i}|G${String(i).padStart(3, '0')}`, before_status: 'Actionable', proposed_status: i % 2 ? 'Not actionable' : 'Incorrect Stock', exposure_bdt: 1000 + i, exposure_kl: i ? 0.01 * i : 0});
  return {token: 'c'.repeat(32), batches_matched: 4210, blank_remarks: 12, blank_statuses: 3, unrecognised_statuses: 1, unrecognised_values: ['Pending TM'],
    review, conflicts: 3, protected_changes: 2, protected_changes_list: [{batch_index: 'DHK|4410021|B771', column: 'exposure_bdt', before: 15000, returned: 0},
      {batch_index: 'SYL|4410090|A008', column: 'Closing Stock', before: 12.5, returned: 10}],
    routine_plan_edits: {count: 1, rows: [{batch_index: 'RAJ|4410150|E555', before_plan: 'Push sales', proposed_plan: 'Transfer to Bogura'}]}};
}
const run = {id: RUN, label: 'August close', status: 'ok', plan_state: 'plan_uploaded', view_label: 'Action plan view (not settled)', report_date: '2026-08-31', run_date: '2026-09-03',
  created: '2026-09-03T08:00:00+00:00', started: '2026-09-03T08:00:00+00:00', seconds: 420, rows: 4210, started_by: 'tester',
  plan_upload: {time: '2026-09-03T08:30:00+00:00', revision: 'rev-0', uploader: 'sales', filename: 'returned.xlsx', checks: {}},
  classification: {rows: 4210, conflicts: 2, unclassified: 3, classified: 4207, conflict_bdt: 1500000, conflict_kl: 1.25, unclassified_bdt: 350000, unclassified_kl: 0.42},
  summary: {total_closing_stock_bdt: 48200000, exposure_bdt: 6400000}};
const settlement = {month: '2026-08', batches: 4210, without_status: 3, without_plan: false, snapshot: 'd'.repeat(64), conflicts: 2,
  conflict_rows: [{batch_index: 'DHK|4410021|B771', mitigation_status: GOOD, classification_issue: 'Good stock has positive exposure or LND'},
    {batch_index: 'CTG|4410055|C102', mitigation_status: GOOD, classification_issue: 'Good stock has missing exposure amounts'}],
  coverage: {rows: 4210, conflict_rows: 2, unclassified_rows: 3, unknown_status_rows: 1, incomplete_input_rows: 0,
    units: {bdt: {known_rows: 4208, missing_rows: 2, known_total: 6400000, conflict_known_total: 1500000, unclassified_known_total: 350000, unclassified_known_rows: 3, unclassified_missing_rows: 0},
      kl: {known_rows: 4210, missing_rows: 0, known_total: 4.5, conflict_known_total: 1.25, unclassified_known_total: 0.42, unclassified_known_rows: 3, unclassified_missing_rows: 0}}},
  unclassified_exposure: {bdt: 350000, kl: 0.42, bdt_known_rows: 3, bdt_missing_rows: 0, kl_known_rows: 3, kl_missing_rows: 0}};
const conflictsFixture = {
  run_id: RUN, month: '2026-08', revision: 'rev-0', snapshot: 'd'.repeat(64), plan_state: 'plan_uploaded',
  plan_filename: 'returned.xlsx',
  batches: 4210, conflicts: 2,
  conflict_exposure: {bdt: 1500000, kl: 1.25, bdt_known_rows: 2, bdt_missing_rows: 0, kl_known_rows: 2, kl_missing_rows: 0},
  coverage: settlement.coverage,
  rows: [
    {batch_index: 'DHK|4410021|B771', town: 'Dhaka', brand: 'Brand A', material_desc: 'Pack 250ml', rsl_days: 232, rsl_group: '6M - 10M',
      exposure_bdt: 1500000, exposure_kl: 1.25, lnd_fc_bdt: 120000, lnd_fc_kl: 0.1, lm_mitigation_status: 'Actionable',
      lm_action_plan: 'Prior month monitor',
      current_status: GOOD, action_plan: GOOD, action_plan_placeholder: true, source: 'returned', missing_inputs: [],
      issue: 'Good stock requires >10M RSL (rsl_days > 300); has positive exposure or LND',
      suggested_status: 'Actionable', good_valid: false},
    {batch_index: 'CTG|4410055|C102', town: 'Chittagong', brand: 'Brand B', material_desc: 'Pack 500ml', rsl_days: 410, rsl_group: '> 10M',
      exposure_bdt: 0, exposure_kl: 0, lnd_fc_bdt: null, lnd_fc_kl: 0, lm_mitigation_status: null,
      lm_action_plan: null,
      current_status: GOOD, action_plan: null, action_plan_placeholder: false, source: 'accepted', missing_inputs: [],
      issue: 'Good stock has invalid risk amounts',
      suggested_status: null, good_valid: false},
  ],
};

/** In-page run API. Tests change __stub fields to script server answers and inspect __stub.requests. */
const STUB = `<script>window.__stub={run:${JSON.stringify(run)},check:${JSON.stringify(fixture())},settlement:${JSON.stringify(settlement)},
conflicts:${JSON.stringify(conflictsFixture)},requests:[],acceptDelay:0,conflictsDelay:0,resolveDelay:0,acceptError:null,resolveError:null};
(()=>{const realFetch=window.fetch.bind(window);const json=(body,status=200)=>new Response(JSON.stringify(body),{status,headers:{'Content-Type':'application/json'}});
window.fetch=async(input,options={})=>{const url=String(input instanceof Request?input.url:input),s=window.__stub,method=(options.method||'GET').toUpperCase();
 if(!url.includes('/api/'))return realFetch(input,options);
 const route=url.split('/api/')[1].split('?')[0];s.requests.push({route,method,body:typeof options.body==='string'?options.body:null});
 if(route==='context')return json({run:null,sample:true,user:'tester',storage:{}});
 if(route==='runs')return json([s.run]);
 if(route==='runs/${RUN}/action-plan/check')return json(s.check);
 if(route==='runs/${RUN}/action-plan/accept'){await new Promise(r=>setTimeout(r,s.acceptDelay));if(s.acceptError)return json({error:s.acceptError},400);return json({...s.run,plan_state:'plan_uploaded',plan_upload:{time:'2026-09-03T09:00:00+00:00',revision:'x',uploader:'tester',filename:'plan.xlsx',checks:{}}});}
 if(route==='runs/${RUN}/conflicts'){if(s.conflictsDelay)await new Promise(r=>setTimeout(r,s.conflictsDelay));return json(s.conflicts);}
 if(route==='runs/${RUN}/conflicts/resolve'){if(s.resolveDelay)await new Promise(r=>setTimeout(r,s.resolveDelay));if(s.resolveError)return json({error:s.resolveError},400);s.run={...s.run,accepted_revision:'rev-1',classification:{...s.run.classification,conflicts:0,conflict_bdt:null,conflict_kl:null}};s.settlement={...s.settlement,conflicts:0,conflict_rows:[]};s.conflicts={...s.conflicts,revision:'rev-1',conflicts:0,rows:[]};return json(s.run);}
 if(route==='runs/${RUN}/settlement-check')return json(s.settlement);
 return json({error:'Not stubbed: '+route},404);};})();</script>`;

function renderPage() {
  const html = execFileSync(python, ['-W', 'ignore', '-c', 'import sys; from ui.render import render; sys.stdout.write(render())'], {cwd: ROOT, encoding: 'utf8', maxBuffer: 64 << 20});
  assert.ok(html.includes('.plan-review-table'), 'the rendered template must carry the review CSS');
  return html.replace('<head>', '<head>' + STUB);
}

/** Minimal Chrome DevTools Protocol client over Node's WebSocket. */
async function launch() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'fsne-review-chrome-'));
  const browser = spawn(chromiumPath, ['--headless=new', '--remote-debugging-port=0', '--no-first-run', '--no-default-browser-check',
    '--disable-gpu', '--force-color-profile=srgb', `--user-data-dir=${profile}`, 'about:blank'], {stdio: ['ignore', 'ignore', 'pipe']});
  const wsUrl = await new Promise((resolve, reject) => {
    let err = '';
    const timer = setTimeout(() => reject(Error('Chromium did not start: ' + err)), 20000);
    browser.stderr.on('data', d => {
      err += d;
      const m = /DevTools listening on (ws:\/\/\S+)/.exec(err);
      if (m) {clearTimeout(timer); resolve(m[1]);}
    });
    browser.once('exit', code => {clearTimeout(timer); reject(Error('Chromium exited ' + code + ': ' + err));});
  });
  const port = new URL(wsUrl).port;
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const socket = new WebSocket(targets.find(t => t.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {socket.onopen = resolve; socket.onerror = reject;});
  let id = 0;
  const pending = new Map(), listeners = [];
  socket.onmessage = event => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const {resolve, reject} = pending.get(message.id);
      pending.delete(message.id);
      message.error ? reject(Error(message.error.message)) : resolve(message.result);
    } else if (message.method) listeners.forEach(fn => fn(message));
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    pending.set(++id, {resolve, reject});
    socket.send(JSON.stringify({id, method, params}));
  });
  const close = () => {socket.close(); browser.kill(); fs.rmSync(profile, {recursive: true, force: true});};
  return {send, on: fn => listeners.push(fn), close};
}

(async () => {
  fs.mkdirSync(OUT, {recursive: true});
  const page = renderPage();
  const server = http.createServer((req, res) => {res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8'}); res.end(page);});
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const cdp = await launch();
  const errors = [], dialogs = [];
  let dialogAnswer = false;
  cdp.on(message => {
    if (message.method === 'Runtime.exceptionThrown') errors.push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text);
    if (message.method === 'Page.javascriptDialogOpening') {
      dialogs.push(message.params.message);
      cdp.send('Page.handleJavaScriptDialog', {accept: dialogAnswer});
    }
  });
  // The app's $ and $$ live inside its script closure; give evaluated snippets the same helpers.
  const evaluate = async snippet => {
    const expression = `(() => {const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)]; return eval(${JSON.stringify(snippet)});})()`;
    const result = await cdp.send('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
    if (result.exceptionDetails) throw Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  };
  const waitFor = async (expression, label, timeout = 10000) => {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      if (await evaluate(`!!(${expression})`)) return;
      await new Promise(r => setTimeout(r, 50));
    }
    throw Error('Timed out waiting for ' + label);
  };
  const key = async (code, keyName = code) => {
    for (const type of ['keyDown', 'keyUp']) await cdp.send('Input.dispatchKeyEvent', {type, key: keyName, code, windowsVirtualKeyCode: {ArrowDown: 40, ArrowRight: 39, Escape: 27, Space: 32}[code]});
  };
  const shot = async name => {
    const {data} = await cdp.send('Page.captureScreenshot', {format: 'png'});
    fs.writeFileSync(path.join(OUT, name + '.png'), Buffer.from(data, 'base64'));
  };
  const state = () => evaluate(`({open: $('#planDialog').open, title: $('#planTitle').textContent, confirm: $('#planConfirm').disabled, cancel: $('#planCancel').disabled,
    pending: $('#prPending')?.textContent, error: $('#planDialogError').hidden ? '' : $('#planDialogError').textContent, rows: $$('#prRows tr').length})`);
  const accepts = () => evaluate(`__stub.requests.filter(r => r.route.endsWith('/action-plan/accept')).map(r => JSON.parse(r.body))`);
  try {
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', {width: 1524, height: 980, deviceScaleFactor: 1, mobile: false});
    await cdp.send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-color-scheme', value: 'light'}]});
    await cdp.send('Page.navigate', {url: `http://127.0.0.1:${server.address().port}/`});
    await waitFor(`document.querySelector('[data-plan="${RUN}"]')`, 'the run pane upload button', 20000);
    await evaluate(`$('#obTabs [data-t="runs"]')?.click()`);
    await waitFor(`!$('#ob-runs').hidden && !document.querySelector('#bootSplash:not([hidden])')`, 'ongoing runs tab visible', 10000).catch(() => {});
    await new Promise(r => setTimeout(r, 350));

    // Honest run card: shows live conflict badge (not "Ready to settle"), live snapshot counts, and Resolve conflicts button.
    assert.match(await evaluate(`$('.run-row .run-badge').textContent`), /2 conflicts/);
    assert.doesNotMatch(await evaluate(`$('#runsT').textContent`), /Ready to settle/);
    assert.equal(await evaluate(`!!$('[data-resolve="${RUN}"]')`), true, 'run card offers Resolve conflicts');
    assert.match(await evaluate(`$('.run-facts').textContent`), /4,207 classified/);
    assert.match(await evaluate(`$('.run-facts').textContent`), /3 unclassified/);
    await shot('run-card-conflicts');

    // Upload dialog: Check stays disabled until a file is chosen.
    await evaluate(`$('[data-plan="${RUN}"]').click()`);
    assert.equal((await state()).confirm, true, 'Check file must wait for a file');
    const {root} = await cdp.send('DOM.getDocument');
    const {nodeId} = await cdp.send('DOM.querySelector', {nodeId: root.nodeId, selector: '#returnedPlan'});
    const upload = path.join(OUT, 'returned-plan.xlsx');
    fs.writeFileSync(upload, 'stub workbook');
    await cdp.send('DOM.setFileInputFiles', {nodeId, files: [upload]});
    await waitFor(`!$('#planConfirm').disabled`, 'Check file to enable');
    await evaluate(`$('#planConfirm').click()`);
    await waitFor(`$('#planTitle').textContent === 'Review returned plan' && $('#prRows')`, 'the review dialog');
    await new Promise(r => setTimeout(r, 50));
    // The upload action's completion must not re-enable the nested review's confirm button.
    let s = await state();
    assert.equal(s.confirm, true, 'Accept must stay disabled while decisions are missing');
    assert.equal(s.cancel, false);
    assert.equal(s.rows, 50, 'only one page of rows is in the DOM');
    assert.match(s.pending, /^131 classification decisions still needed, of 131\./);
    assert.equal(await evaluate(`$$('#prRows input[type=radio]:checked').length`), 0, 'nothing is preselected');
    assert.equal(await evaluate(`$('#planDialog').classList.contains('is-review')`), true);
    assert.equal(await evaluate(`$('#prRows tr[data-i="1"] input[value="use"]').disabled`), true, 'contradicted Good proposal cannot be used');
    assert.equal(await evaluate(`$('#prRows tr[data-i="2"] input[value="use"]').disabled`), true, 'unrecognised proposal cannot be used');
    assert.match(await evaluate(`$('#prRows tr[data-i="1"] .pr-amounts').textContent`), /Unavailable BDT0.003 KL/);
    assert.match(await evaluate(`$('#prRows tr[data-i="1"] .pr-amounts').textContent`), /LND:.*Unavailable BDT/);
    assert.match(await evaluate(`$('#prRows tr[data-i="1"]').textContent`), /232d RSL/);
    assert.match(await evaluate(`$('#prRows tr[data-i="1"]').textContent`), /Rule A: Actionable/);
    assert.match(await evaluate(`$('#prRows tr[data-i="1"]').textContent`), /Last month: Actionable/);
    await shot('review-initial');

    // Keyboard: arrow keys move within a row's radio group and record the choice.
    await evaluate(`$('#prRows tr[data-i="3"] input[value="keep"]').focus()`);
    await key('Space', ' ');
    await key('ArrowDown');
    assert.equal(await evaluate(`$('#prRows tr[data-i="3"] input[value="use"]').checked`), true);
    // Keeping the inherited conflict reveals a required reason and a settlement warning; focus stays put.
    await evaluate(`$('#prRows tr[data-i="0"] input[value="keep"]').focus(); $('#prRows tr[data-i="0"] input[value="keep"]').click()`);
    assert.equal(await evaluate(`document.activeElement.matches('#prRows tr[data-i="0"] input[value="keep"]')`), true);
    assert.equal(await evaluate(`$('#prRows tr[data-i="0"] [data-role=reason]').hidden`), false);
    assert.match(await evaluate(`$('#pr-note-0').textContent`), /Give a reason for keeping this conflict/);
    await evaluate(`$('#prRows tr[data-i="0"] [data-role=reason]').focus()`);
    for (const ch of 'Under review') await cdp.send('Input.insertText', {text: ch});
    assert.match(await evaluate(`$('#pr-note-0').textContent`), /Settlement remains blocked/);
    // Set status: choose, then reason; the Good option is disabled for risky exposure.
    await evaluate(`$('#prRows tr[data-i="1"] input[value="set"]').click()`);
    assert.equal(await evaluate(`$('#prRows tr[data-i="1"] option[value="${GOOD}"]').disabled`), true);
    await evaluate(`(() => {const s = $('#prRows tr[data-i="1"] [data-role=status]'); s.value = 'Actionable'; s.dispatchEvent(new Event('change', {bubbles: true}));})()`);
    await evaluate(`$('#prRows tr[data-i="1"] [data-role=reason]').focus()`);
    await cdp.send('Input.insertText', {text: 'Positive exposure'});
    await evaluate(`$('#prRows tr[data-i="2"] input[value="keep"]').click()`);

    // Grouped use decides only eligible routine rows; valid conflict resolutions have their own explicit button.
    assert.match(await evaluate(`$('#prGroupUse').textContent`), /Use proposed for all 126 eligible rows across pages/);
    assert.match(await evaluate(`$('#prGroupResolve').textContent`), /Use proposed for 1 resolved conflict/);
    await evaluate(`$('#prGroupUse').click()`);
    s = await state();
    assert.match(s.pending, /^1 classification decision still needed, of 131\./);
    assert.equal(s.confirm, true);
    await evaluate(`$('#prGroupResolve').click()`);
    s = await state();
    assert.match(s.pending, /^All 131 classification decisions are complete\./);
    assert.equal(s.confirm, false);
    // Undo reverts only the conflict-resolution group, keeping the earlier routine group.
    await evaluate(`$('#prUndoGroup').click()`);
    assert.match((await state()).pending, /^1 classification decision still needed, of 131\./);
    await evaluate(`$('#prGroupResolve').click()`);
    s = await state();
    assert.match(s.pending, /^All 131 classification decisions are complete\./);
    assert.equal(s.confirm, false);
    // Paging and filtering keep decisions.
    await evaluate(`(() => {const f = $('#prFilter'); f.value = 'required'; f.dispatchEvent(new Event('change', {bubbles: true}));})()`);
    await evaluate(`$('#prPager [data-dir=next]').click()`);
    await evaluate(`$('#prPager [data-dir=next]').click()`);
    assert.match(await evaluate(`$('#prPager .pr-page-info').textContent`), /101–131 of 131 · page 3 of 3/);
    assert.equal(await evaluate(`document.activeElement.dataset.dir`), 'previous', 'focus stays on the pager');
    await evaluate(`$('#prPager [data-dir=previous]').click(); $('#prPager [data-dir=previous]').click()`);
    assert.equal(await evaluate(`$('#prRows tr[data-i="0"] [data-role=reason]').value`), 'Under review');
    assert.equal(await evaluate(`$('#prRows tr[data-i="3"] input[value="use"]').checked`), true);
    await evaluate(`(() => {const q = $('#prSearch'); q.value = 'C102'; q.dispatchEvent(new Event('input', {bubbles: true}));})()`);
    assert.equal((await state()).rows, 1);
    await evaluate(`(() => {const q = $('#prSearch'); q.value = ''; q.dispatchEvent(new Event('input', {bubbles: true}));})()`);
    await shot('review-decided');

    // Escape asks before discarding decisions; declining keeps the dialog.
    dialogAnswer = false;
    await key('Escape');
    await new Promise(r => setTimeout(r, 100));
    assert.equal((await state()).open, true);
    assert.match(dialogs.at(-1), /classification decisions for this check will be discarded/);

    // A server decision error names a batch: the table jumps to it and the token stays usable.
    await evaluate(`__stub.acceptError = 'Good stock conflicts with frozen risk facts; choose another classification: CTG|4410055|C102'`);
    await evaluate(`$('#planConfirm').click()`);
    await waitFor(`!$('#planDialogError').hidden`, 'the decision error');
    s = await state();
    assert.equal(s.rows, 1);
    assert.equal(await evaluate(`$('#prSearch').value`), 'CTG|4410055|C102');
    assert.equal(s.confirm, false, 'a decision error keeps the review submittable');
    // Double submission: one request while the write runs; cancel and Escape are unavailable.
    await evaluate(`__stub.acceptError = null; __stub.acceptDelay = 600`);
    await evaluate(`$('#planConfirm').click(); $('#planConfirm').click(); $('#planConfirm').click()`);
    s = await state();
    assert.equal(s.confirm, true);
    assert.equal(s.cancel, true);
    await key('Escape');
    assert.equal((await state()).open, true, 'Escape cannot close during a write');
    await waitFor(`!$('#planDialog').open`, 'the accepted review to close', 5000);
    const sent = await accepts();
    assert.equal(sent.length, 2, 'one failed and one successful accept request');
    const body = sent[1];
    assert.equal(body.token, 'c'.repeat(32));
    assert.equal(Object.keys(body.decisions).length, 131);
    assert.deepEqual(body.decisions['DHK|4410021|B771'], {choice: 'keep', reason: 'Under review'});
    assert.deepEqual(body.decisions['CTG|4410055|C102'], {choice: 'set', status: 'Actionable', reason: 'Positive exposure'});
    assert.deepEqual(body.decisions['SYL|4410090|A008'], {choice: 'keep'});
    assert.deepEqual(body.decisions['KHL|4410120|D310'], {choice: 'use'});
    assert.deepEqual(body.decisions['DHK|4410022|B772'], {choice: 'use'});
    assert.equal(body.decisions['RAJ|4410150|E555'], undefined, 'plan-only rows need no decision');

    // A new check has a new token and starts with no decisions; an expired check offers a new check, not a forced accept.
    await evaluate(`__stub.check = {...__stub.check, token: 'e'.repeat(32)}; __stub.acceptDelay = 0`);
    await evaluate(`$('[data-plan="${RUN}"]').click()`);
    await cdp.send('DOM.setFileInputFiles', {nodeId: (await cdp.send('DOM.querySelector', {nodeId: (await cdp.send('DOM.getDocument')).root.nodeId, selector: '#returnedPlan'})).nodeId, files: [upload]});
    await waitFor(`!$('#planConfirm').disabled`, 'Check file to enable again');
    await evaluate(`$('#planConfirm').click()`);
    await waitFor(`$('#planTitle').textContent === 'Review returned plan' && $('#prRows')`, 'the second review');
    assert.equal(await evaluate(`$$('#prRows input[type=radio]:checked').length`), 0, 'no decision carried to the new token');
    await evaluate(`$('#prGroupUse').click()`);
    await evaluate(`$('#prGroupResolve').click()`);
    for (const [i, choice] of [[0, 'set'], [1, 'set'], [2, 'keep']]) await evaluate(`$('#prRows tr[data-i="${i}"] input[value="${choice}"]').click()`);
    for (const i of [0, 1]) {
      await evaluate(`(() => {const s = $('#prRows tr[data-i="${i}"] [data-role=status]'); s.value = 'Not actionable'; s.dispatchEvent(new Event('change', {bubbles: true}));
        const r = $('#prRows tr[data-i="${i}"] [data-role=reason]'); r.value = 'Reviewed'; r.dispatchEvent(new Event('input', {bubbles: true}));})()`);
    }
    assert.equal((await state()).confirm, false);
    await evaluate(`__stub.acceptError = 'The plan check has expired. Check the file again'`);
    await evaluate(`$('#planConfirm').click()`);
    await waitFor(`!$('#planDialogError').hidden`, 'the expired-check error');
    s = await state();
    assert.equal(s.confirm, true, 'an expired check cannot be submitted again');
    assert.match(s.error, /Check the returned file again to start a fresh review/);
    assert.equal(await evaluate(`!!$('#planDialogError [data-recheck]')`), true);
    assert.match(s.pending, /This check has expired/);
    await shot('review-expired');
    dialogAnswer = true;
    await evaluate(`$('#planCancel').click()`);
    assert.equal((await state()).open, false);

    // Settlement with conflicts: blocker before confirm, unclassified exposure, in-app resolve button.
    await evaluate(`$('[data-settle="${RUN}"]').click()`);
    await waitFor(`$('#planDialog').open && $('#planTitle').textContent === 'Settle month'`, 'the settlement dialog');
    s = await state();
    assert.equal(s.confirm, true);
    assert.match(await evaluate(`$('.plan-blocker').textContent`), /Settlement is blocked by 2 Good stock classification conflicts/);
    assert.match(await evaluate(`$('.plan-coverage').textContent`), /4,208 batches · 2 unavailable/);
    assert.match(await evaluate(`$('.plan-coverage').textContent`), /350,000 BDT · 0.42 KL/);
    assert.equal(await evaluate(`!!$('#planBody [data-resolve-conflicts]')`), true, 'blocker links to in-app resolver');
    await shot('settle-blocked');

    // Open in-app conflict resolver directly from the settlement blocker.
    // Verify run card displays both independent BDT & KL amounts (including small BDT without 0.0M rounding).
    assert.match(await evaluate(`$('#runsT').textContent`), /1\.5M BDT · 1\.25 KL/);
    assert.match(await evaluate(`$('#runsT').textContent`), /350,000 BDT · 0\.42 KL/);
    await evaluate(`$('#planBody [data-resolve-conflicts]').click()`);
    await waitFor(`$('#planTitle').textContent === 'Resolve classification conflicts' && $('#crRows')`, 'the conflict resolver');
    assert.equal((await state()).confirm, true, 'Apply resolutions stays disabled while 0 rows are decided');
    assert.match(await evaluate(`$('.conflict-table thead').textContent`), /Current & source.*Frozen risk.*Calculated \(Rule A\).*Conflict issue/);
    assert.match(await evaluate(`$('#crRows').textContent`), /Prior month monitor/, 'lm_action_plan visible as Last month reference');
    assert.match(await evaluate(`$('#crRows').textContent`), /Last month: —/, 'missing last month renders em-dash rather than Unclassified');
    assert.match(await evaluate(`$('#crRows').textContent`), /Source: Returned workbook/, 'source provenance visible');
    assert.match(await evaluate(`$('#crRows').textContent`), /\(clears on resolve\)/, 'placeholder Good-stock plan clear hint visible');
    assert.match(await evaluate(`$('#crRows').textContent`), /LND:.*Unavailable BDT/, 'missing BDT LND visible on zero-exposure conflict');
    await shot('conflict-resolver-initial');
    // Also verify reopening after a 1-row resolver onto a 2-row resolver disposes old listeners cleanly,
    // and verify top-right exit button (#planClose) and backdrop click outside dismiss cleanly.
    const clickPoint = async (x, y) => {
      await cdp.send('Input.dispatchMouseEvent', {type: 'mousePressed', x, y, button: 'left', clickCount: 1});
      await cdp.send('Input.dispatchMouseEvent', {type: 'mouseReleased', x, y, button: 'left', clickCount: 1});
    };
    assert.equal(await evaluate(`!!$('#planClose') && !$('#planClose').disabled`), true, 'top-right close button is present and enabled');
    assert.equal(await evaluate(`getComputedStyle($('#planDialogBusy')).display`), 'none', 'busy spinner is visually hidden while idle');
    await evaluate(`$('#planClose').click()`);
    await waitFor(`!$('#planDialog').open`, 'top-right close button closes resolver');
    await evaluate(`(() => {window.__savedConflicts = __stub.conflicts; __stub.conflicts = {...__stub.conflicts, conflicts: 1, rows: [__stub.conflicts.rows[0]]};})()`);
    await evaluate(`$('[data-resolve="${RUN}"]').click()`);
    await waitFor(`$('#planDialog').open && $$('#crRows tr').length === 1`, '1-row conflict resolver');
    // Clicking inside dialog padding must NOT close; clicking on the backdrop outside MUST close.
    const insidePt = await evaluate(`(() => {const r = $('#planDialog').getBoundingClientRect(); return {x: Math.round(r.left + 8), y: Math.round(r.top + r.height / 2)};})()`);
    await clickPoint(insidePt.x, insidePt.y);
    await new Promise(r => setTimeout(r, 80));
    assert.equal((await state()).open, true, 'clicking inside dialog padding keeps dialog open');
    await clickPoint(5, 5);
    await waitFor(`!$('#planDialog').open`, 'backdrop click closes undecided conflict resolver');
    await evaluate(`__stub.conflicts = window.__savedConflicts`);
    await evaluate(`$('[data-resolve="${RUN}"]').click()`);
    await waitFor(`$('#planDialog').open && $$('#crRows tr').length === 2`, 'reopened 2-row conflict resolver');
    // Editing row index 1 must work without invoking the closed 1-row controller.
    await evaluate(`(() => {const sel = $('select[data-cr-role="status"][data-i="1"]'); sel.value = 'Actionable'; sel.dispatchEvent(new Event('change', {bubbles: true}));})()`);
    await evaluate(`(() => {const sel = $('select[data-cr-role="status"][data-i="1"]'); sel.value = ''; sel.dispatchEvent(new Event('change', {bubbles: true}));})()`);
    // Also capture 1440x900 widescreen laptop width to verify zero horizontal overflow.
    await cdp.send('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
    await new Promise(r => setTimeout(r, 50));
    assert.equal(await evaluate(`document.documentElement.scrollWidth <= window.innerWidth`), true, 'no page overflow at 1440px');
    await shot('conflict-resolver-1440');
    await cdp.send('Emulation.setDeviceMetricsOverride', {width: 1524, height: 980, deviceScaleFactor: 1, mobile: false});
    // Bulk apply suggested with shared reason, undo, then resolve both conflicts (suggested + clear to Unclassified).
    await evaluate(`(() => {const r = $('#crBulkReason'); r.value = 'Verified frozen risk'; r.dispatchEvent(new Event('input', {bubbles: true}));})()`);
    assert.equal(await evaluate(`$('#crApplySuggested').disabled`), false);
    await evaluate(`$('#crApplySuggested').click()`);
    assert.match(await evaluate(`$('#crPending').textContent`), /1 of 2 conflicts decided/);
    await evaluate(`$('#crUndoBulk').click()`);
    assert.match(await evaluate(`$('#crPending').textContent`), /0 of 2 conflicts decided/);
    await evaluate(`$('#crApplySuggested').click()`);
    await evaluate(`(() => {const s = $('#crBulkStatus'); s.value = '__unclassified'; s.dispatchEvent(new Event('change', {bubbles: true}));})()`);
    assert.match(await evaluate(`$('#crApplyBulk').textContent`), /Clear 1 conflict to Unclassified/);
    await evaluate(`$('#crApplyBulk').click()`);
    assert.match(await evaluate(`$('#crPending').textContent`), /All 2 conflicts decided/);
    assert.equal((await state()).confirm, false);
    await shot('conflict-resolver-decided');
    // Backdrop click and #planClose with unsaved decisions ask before discarding; declining keeps the dialog.
    dialogAnswer = false;
    await clickPoint(5, 5);
    await new Promise(r => setTimeout(r, 80));
    assert.equal((await state()).open, true, 'declining backdrop close preserves unsaved resolutions');
    assert.match(dialogs.at(-1), /unsaved resolutions will be discarded/);
    await evaluate(`$('#planClose').click()`);
    await new Promise(r => setTimeout(r, 80));
    assert.equal((await state()).open, true, 'declining top-right close preserves unsaved resolutions');
    // Stale revision error offers Refresh conflicts, disables submit, and stays visible inside the sticky footer on 1280x760.
    await cdp.send('Emulation.setDeviceMetricsOverride', {width: 1280, height: 760, deviceScaleFactor: 1, mobile: false});
    await evaluate(`__stub.resolveError = 'This run changed while you were reviewing. Refresh conflicts and try again.'`);
    await evaluate(`$('#planConfirm').click()`);
    await waitFor(`!$('#planDialogError').hidden`, 'the stale-revision error');
    assert.equal((await state()).confirm, true);
    assert.equal(await evaluate(`!!$('#planDialogError [data-refresh-conflicts]')`), true);
    const errInView = await evaluate(`(() => {const r = $('#planDialogError').getBoundingClientRect(); return r.height > 0 && r.top >= 0 && r.bottom <= window.innerHeight;})()`);
    assert.equal(errInView, true, 'dialog error stays visible inside sticky footer on 1280x760 viewport');
    await shot('conflict-resolver-error-1280');
    await cdp.send('Emulation.setDeviceMetricsOverride', {width: 1524, height: 980, deviceScaleFactor: 1, mobile: false});
    // Refreshing when another reviewer already cleared all conflicts must close the stale dialog cleanly.
    await evaluate(`(() => {window.__savedConflicts2 = __stub.conflicts; __stub.conflicts = {...__stub.conflicts, revision: 'rev-other', conflicts: 0, rows: []};})()`);
    await evaluate(`$('#planDialogError [data-refresh-conflicts]').click()`);
    await waitFor(`!$('#planDialog').open`, 'stale conflict dialog closes on zero-conflict refresh');
    assert.match(await evaluate(`$('#appNotice').textContent`), /No classification conflicts remain/);
    // A delayed zero-conflict refresh MUST NOT close a newer dialog opened while the GET was in flight.
    await evaluate(`(() => {__stub.conflicts = {...window.__savedConflicts2, revision: 'rev-zero-delayed', conflicts: 0, rows: []}; __stub.conflictsDelay = 120;})()`);
    await evaluate(`$('[data-resolve="${RUN}"]').click()`);
    await evaluate(`$('[data-settle="${RUN}"]').click()`);
    await waitFor(`$('#planDialog').open && $('#planTitle').textContent === 'Settle month'`, 'newer settlement dialog opened');
    await new Promise(r => setTimeout(r, 200));
    assert.equal(await evaluate(`$('#planDialog').open && $('#planTitle').textContent === 'Settle month'`), true, 'stale delayed zero-conflict GET did not close newer dialog');
    await evaluate(`(() => {__stub.conflictsDelay = 0; $('#planCancel').click();})()`);
    await waitFor(`!$('#planDialog').open`, 'close settlement dialog');
    // Measured zero BDT alongside positive KL renders "0 BDT · 0.25 KL", distinguishable from unavailable BDT.
    await evaluate(`(() => {window.__origCls = __stub.run.classification; __stub.run = {...__stub.run, classification: {...__stub.run.classification, conflict_bdt: 0, conflict_kl: 0.25}};})()`);
    await evaluate(`$('[data-resolve="${RUN}"]').click()`);
    await waitFor(`!$('#planDialog').open`, 'zero-conflict refresh triggers run list refresh');
    await waitFor(`/0 BDT · 0\\.25 KL/.test($('#runsT').textContent)`, 'measured zero BDT renders explicitly');
    await evaluate(`(() => {__stub.run = {...__stub.run, classification: {...__stub.run.classification, conflict_bdt: null, conflict_kl: 0.25}};})()`);
    await evaluate(`$('[data-resolve="${RUN}"]').click()`);
    await waitFor(`/\\(0\\.25 KL\\)/.test($('#runsT').textContent)`, 'unavailable BDT omits BDT rather than showing 0 BDT');
    await evaluate(`(() => {__stub.run = {...__stub.run, classification: window.__origCls};})()`);
    // Restore conflicts and verify full refresh -> resolve (with visible busy state) -> Ready to settle flow.
    await evaluate(`(() => {__stub.conflicts = window.__savedConflicts2; __stub.resolveError = null; __stub.resolveDelay = 500;})()`);
    await evaluate(`$('[data-resolve="${RUN}"]').click()`);
    await waitFor(`$('#planDialog').open && $('#crRows')`, 'reopened conflict resolver for apply');
    await evaluate(`(() => {const r = $('#crBulkReason'); r.value = 'Resolved in app'; r.dispatchEvent(new Event('input', {bubbles: true}));})()`);
    await evaluate(`$('#crApplySuggested').click()`);
    await evaluate(`(() => {const s = $('#crBulkStatus'); s.value = '__unclassified'; s.dispatchEvent(new Event('change', {bubbles: true}));})()`);
    await evaluate(`$('#crApplyBulk').click()`);
    await evaluate(`$('#planConfirm').click()`);
    await waitFor(`$('#planDialog').getAttribute('aria-busy') === 'true'`, 'busy state while applying resolutions');
    const busySnap = await evaluate(`({
      confirmDisabled: $('#planConfirm').disabled,
      confirmText: $('#planConfirm').textContent,
      cancelDisabled: $('#planCancel').disabled,
      closeDisabled: $('#planClose').disabled,
      busyHidden: $('#planDialogBusy').hidden,
      busyText: $('#planDialogBusy').textContent,
    })`);
    assert.deepEqual(busySnap, {
      confirmDisabled: true,
      confirmText: 'Applying resolutions…',
      cancelDisabled: true,
      closeDisabled: true,
      busyHidden: false,
      busyText: 'Applying resolutions and rebuilding reports…',
    });
    await shot('conflict-resolver-applying');
    await clickPoint(5, 5);
    assert.equal((await state()).open, true, 'backdrop click cannot close while applying resolutions');
    await waitFor(`!$('#planDialog').open`, 'conflict resolution submit to close');
    assert.equal(await evaluate(`$('#planDialog').getAttribute('aria-busy')`), 'false');
    await evaluate(`__stub.resolveDelay = 0`);
    await waitFor(`/Ready to settle/.test($('#runsT').textContent)`, 'run card to update to Ready to settle');
    await shot('run-card-resolved');
    const resolves = await evaluate(`__stub.requests.filter(r => r.route.endsWith('/conflicts/resolve')).map(r => JSON.parse(r.body))`);
    assert.equal(resolves.length, 2);
    assert.deepEqual(resolves[1], {
      revision: 'rev-0',
      decisions: {
        'DHK|4410021|B771': {status: 'Actionable', reason: 'Resolved in app'},
        'CTG|4410055|C102': {status: null, reason: 'Resolved in app'},
      },
    });
    // Without a plan and without conflicts, confirmation still requires the checkbox, then submits once.
    // Also verify B1: all-unpriced Unclassified BDT renders "Unavailable BDT · 0.433 KL", NEVER "0 BDT".
    await evaluate(`__stub.settlement = {...__stub.settlement, conflicts: 0, conflict_rows: [], without_plan: true, without_status: 1,
      unclassified_exposure: {bdt: null, kl: 0.433333, bdt_known_rows: 0, bdt_missing_rows: 1, kl_known_rows: 1, kl_missing_rows: 0},
      coverage: {...__stub.settlement.coverage, unclassified_rows: 1,
        units: {bdt: {known_rows: 4209, missing_rows: 1, known_total: 6400000, unclassified_known_total: 0, unclassified_known_rows: 0, unclassified_missing_rows: 1},
          kl: {known_rows: 4210, missing_rows: 0, known_total: 4.5, unclassified_known_total: 0.433333, unclassified_known_rows: 1, unclassified_missing_rows: 0}}}}`);
    await evaluate(`$('[data-settle="${RUN}"]').click()`);
    await waitFor(`$('#planDialog').open && $('#settleWithoutPlan')`, 'the settle-without-plan dialog');
    assert.match(await evaluate(`$('.plan-coverage').textContent`), /Unavailable BDT · 0\.433 KL/);
    assert.doesNotMatch(await evaluate(`$('.plan-coverage').textContent`), /Unclassified exposure0 BDT/);
    await shot('settle-unpriced-unclassified');
    assert.equal((await state()).confirm, true);
    await evaluate(`$('#settleWithoutPlan').click()`);
    assert.equal((await state()).confirm, false);
    await evaluate(`$('#settleWithoutPlan').click()`);
    assert.equal((await state()).confirm, true);
    await evaluate(`$('#planCancel').click()`);

    // S5 + S6 browser check at 1440x900: 58 conflicts filtered to 56 across 2 pages shows honest "across pages" label,
    // preserves partial manual choice on bulk Apply Rule A, and shows exact tooltip + Invalid input label.
    await cdp.send('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
    await evaluate(`(() => {
      const rows = Array.from({length: 58}, (_, i) => ({
        batch_index: 'MP|' + String(i).padStart(3, '0'), town: i < 56 ? 'Dhaka' : 'Sylhet',
        brand: 'Brand A', material_desc: 'Pack', rsl_days: 232, rsl_group: '6M - 10M',
        exposure_bdt: i === 0 ? 0.45678 : 1000 - i, exposure_kl: i === 0 ? 0.000045678 : 0.1,
        lnd_fc_bdt: 0, lnd_fc_kl: 0, lm_mitigation_status: null, lm_action_plan: null, lm_fallback: false,
        current_status: '${GOOD}', action_plan: null, action_plan_placeholder: false,
        source: i === 0 ? 'legacy_provisional' : 'returned',
        missing_inputs: [], invalid_inputs: i === 0 ? ['Closing stock BDT'] : [],
        issue: 'Good stock has positive exposure or LND', suggested_status: 'Actionable', good_valid: false,
      }));
      __stub.conflicts = {...window.__savedConflicts2, revision: 'rev-mp', conflicts: 58, rows};
      __stub.settlement = {...__stub.settlement, conflicts: 58, conflict_rows: [{batch_index: 'MP|000', mitigation_status: '${GOOD}', classification_issue: 'Good stock has positive exposure or LND'}]};
    })()`);
    await evaluate(`$('[data-settle="${RUN}"]').click()`);
    await waitFor(`$('#planDialog').open && $('#planBody [data-resolve-conflicts]')`, 'blocker resolve button for multi-page check');
    await evaluate(`$('#planBody [data-resolve-conflicts]').click()`);
    await waitFor(`$('#planDialog').open && $$('#crRows tr').length === 50`, '50 rows on page 1 of multi-page resolver');
    assert.equal(await evaluate(`$('#crRows tr[data-i="0"] .pr-exp .pr-amount:nth-child(2)').getAttribute('title')`), '0.000045678 KL');
    assert.match(await evaluate(`$('#crRows tr[data-i="0"]').textContent`), /Invalid: Closing stock BDT/);
    assert.match(await evaluate(`$('#crRows tr[data-i="0"]').textContent`), /Source: Legacy provisional/);
    await evaluate(`(() => {const q = $('#crSearch'); q.value = 'Dhaka'; q.dispatchEvent(new Event('input', {bubbles: true}));})()`);
    assert.match(await evaluate(`$('#crApplySuggested').textContent`), /Apply Rule A to all 56 matching conflicts across pages/);
    // Start a partial manual edit on row 0 (status only, no reason), then apply Rule A in bulk.
    await evaluate(`(() => {const sel = $('select[data-cr-role="status"][data-i="0"]'); sel.value = 'Incorrect Stock'; sel.dispatchEvent(new Event('change', {bubbles: true}));})()`);
    assert.match(await evaluate(`$('#crApplySuggested').textContent`), /Apply Rule A to all 55 matching conflicts across pages/);
    await evaluate(`(() => {const r = $('#crBulkReason'); r.value = 'Bulk check'; r.dispatchEvent(new Event('input', {bubbles: true}));})()`);
    await evaluate(`$('#crApplySuggested').click()`);
    assert.equal(await evaluate(`$('select[data-cr-role="status"][data-i="0"]').value`), 'Incorrect Stock', 'partial manual choice preserved');
    assert.equal(await evaluate(`$('select[data-cr-role="status"][data-i="1"]').value`), 'Actionable', 'untouched row received Rule A');
    assert.equal(await evaluate(`document.documentElement.scrollWidth <= window.innerWidth`), true, 'no overflow at 1440px');
    await shot('conflict-resolver-multipage-1440');
    dialogAnswer = true;
    await evaluate(`$('#planCancel').click()`);

    assert.deepEqual(errors, [], 'no page errors');
    console.log(JSON.stringify({ok: true, screenshots: OUT, accept_requests: sent.length, decisions: Object.keys(body.decisions).length}));
  } finally {
    cdp.close();
    server.close();
  }
})().catch(error => {console.error(error); process.exit(1);});

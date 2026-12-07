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
    requires_resolution: true, classification_conflict: false, change_kind: 'classification', note_proposed_status: null, note_proposed_plan: null};
  const review = [
    {...base, batch_index: 'DHK|4410021|B771', before_status: GOOD, proposed_status: GOOD, change_kind: 'conflict', classification_conflict: true, issue: 'Good stock has positive exposure or LND'},
    {...base, batch_index: 'CTG|4410055|C102', before_status: 'Actionable', proposed_status: GOOD, classification_conflict: true, issue: 'Good stock has missing exposure amounts', exposure_bdt: null, exposure_kl: 0.003},
    {...base, batch_index: 'SYL|4410090|A008', before_status: 'Actionable', proposed_status: 'Pending TM', issue: 'Unknown classification', exposure_bdt: 0.4},
    {...base, batch_index: 'KHL|4410120|D310', before_status: 'Not actionable', proposed_status: null, change_kind: 'cleared'},
    {...base, batch_index: 'RAJ|4410150|E555', before_status: 'Actionable', proposed_status: 'Actionable', proposed_plan: 'Transfer to Bogura', requires_resolution: false, change_kind: 'plan'},
    {...base, batch_index: 'BAR|4410180|F020', before_status: 'Actionable', proposed_status: 'Actionable', requires_resolution: false, change_kind: 'plan', source: 'previous_exact+notes', issue: 'Draft note differs from baseline', note_proposed_status: 'Not actionable'},
  ];
  for (let i = 0; i < 126; i++) review.push({...base, batch_index: `DHK|${4420000 + i}|G${String(i).padStart(3, '0')}`, before_status: 'Actionable', proposed_status: i % 2 ? 'Not actionable' : 'Incorrect Stock', exposure_bdt: 1000 + i, exposure_kl: i ? 0.01 * i : 0});
  return {token: 'c'.repeat(32), batches_matched: 4210, blank_remarks: 12, blank_statuses: 3, unrecognised_statuses: 1, unrecognised_values: ['Pending TM'],
    review, conflicts: 2, protected_changes: 2, protected_changes_list: [{batch_index: 'DHK|4410021|B771', column: 'exposure_bdt', before: 15000, returned: 0},
      {batch_index: 'SYL|4410090|A008', column: 'Closing Stock', before: 12.5, returned: 10}],
    routine_plan_edits: {count: 1, rows: [{batch_index: 'RAJ|4410150|E555', before_plan: 'Push sales', proposed_plan: 'Transfer to Bogura'}]}};
}
const run = {id: RUN, label: 'August close', status: 'ok', plan_state: 'provisional', view_label: 'Pre-action plan view', report_date: '2026-08-31', run_date: '2026-09-03',
  created: '2026-09-03T08:00:00+00:00', started: '2026-09-03T08:00:00+00:00', seconds: 420, rows: 4210, started_by: 'tester', summary: {}};
const settlement = {month: '2026-08', batches: 4210, without_status: 3, without_plan: false, snapshot: 'd'.repeat(64), conflicts: 2,
  conflict_rows: [{batch_index: 'DHK|4410021|B771', mitigation_status: GOOD, classification_issue: 'Good stock has positive exposure or LND'},
    {batch_index: 'CTG|4410055|C102', mitigation_status: GOOD, classification_issue: 'Good stock has missing exposure amounts'}],
  coverage: {rows: 4210, conflict_rows: 2, unclassified_rows: 3, unknown_status_rows: 1, incomplete_input_rows: 0,
    units: {bdt: {known_rows: 4208, missing_rows: 2, known_total: 1}, kl: {known_rows: 4210, missing_rows: 0, known_total: 1}}}};

/** In-page run API. Tests change __stub fields to script server answers and inspect __stub.requests. */
const STUB = `<script>window.__stub={run:${JSON.stringify(run)},check:${JSON.stringify(fixture())},settlement:${JSON.stringify(settlement)},
requests:[],acceptDelay:0,acceptError:null};
(()=>{const realFetch=window.fetch.bind(window);const json=(body,status=200)=>new Response(JSON.stringify(body),{status,headers:{'Content-Type':'application/json'}});
window.fetch=async(input,options={})=>{const url=String(input instanceof Request?input.url:input),s=window.__stub,method=(options.method||'GET').toUpperCase();
 if(!url.includes('/api/'))return realFetch(input,options);
 const route=url.split('/api/')[1].split('?')[0];s.requests.push({route,method,body:typeof options.body==='string'?options.body:null});
 if(route==='context')return json({run:null,sample:true,user:'tester',storage:{}});
 if(route==='runs')return json([s.run]);
 if(route==='runs/${RUN}/action-plan/check')return json(s.check);
 if(route==='runs/${RUN}/action-plan/accept'){await new Promise(r=>setTimeout(r,s.acceptDelay));if(s.acceptError)return json({error:s.acceptError},400);return json({...s.run,plan_state:'plan_uploaded',plan_upload:{time:'2026-09-03T09:00:00+00:00',revision:'x',uploader:'tester',filename:'plan.xlsx',checks:{}}});}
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
    assert.match(s.pending, /^130 classification decisions still needed, of 130\./);
    assert.equal(await evaluate(`$$('#prRows input[type=radio]:checked').length`), 0, 'nothing is preselected');
    assert.equal(await evaluate(`$('#planDialog').classList.contains('is-review')`), true);
    assert.equal(await evaluate(`$('#prRows tr[data-i="1"] input[value="use"]').disabled`), true, 'contradicted Good proposal cannot be used');
    assert.equal(await evaluate(`$('#prRows tr[data-i="2"] input[value="use"]').disabled`), true, 'unrecognised proposal cannot be used');
    assert.match(await evaluate(`$('#prRows tr[data-i="1"] .pr-amounts').textContent`), /Unavailable BDT0.003 KL/);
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

    // Grouped use decides only eligible undecided rows; conflicts and unknowns were decided individually.
    assert.match(await evaluate(`$('#prGroupUse').textContent`), /Use proposed for 126 eligible rows/);
    await evaluate(`$('#prGroupUse').click()`);
    s = await state();
    assert.match(s.pending, /^All 130 classification decisions are complete\./);
    assert.equal(s.confirm, false);
    // Paging and filtering keep decisions.
    await evaluate(`(() => {const f = $('#prFilter'); f.value = 'required'; f.dispatchEvent(new Event('change', {bubbles: true}));})()`);
    await evaluate(`$('#prPager [data-dir=next]').click()`);
    await evaluate(`$('#prPager [data-dir=next]').click()`);
    assert.match(await evaluate(`$('#prPager .pr-page-info').textContent`), /101–130 of 130 · page 3 of 3/);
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
    assert.equal(Object.keys(body.decisions).length, 130);
    assert.deepEqual(body.decisions['DHK|4410021|B771'], {choice: 'keep', reason: 'Under review'});
    assert.deepEqual(body.decisions['CTG|4410055|C102'], {choice: 'set', status: 'Actionable', reason: 'Positive exposure'});
    assert.deepEqual(body.decisions['SYL|4410090|A008'], {choice: 'keep'});
    assert.deepEqual(body.decisions['KHL|4410120|D310'], {choice: 'use'});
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

    // Settlement with conflicts: blocker before confirm, per-unit coverage, confirm disabled.
    await evaluate(`$('[data-settle="${RUN}"]').click()`);
    await waitFor(`$('#planDialog').open && $('#planTitle').textContent === 'Settle month'`, 'the settlement dialog');
    s = await state();
    assert.equal(s.confirm, true);
    assert.match(await evaluate(`$('.plan-blocker').textContent`), /Settlement is blocked by 2 Good stock classification conflicts/);
    assert.match(await evaluate(`$('.plan-coverage').textContent`), /4,208 batches · 2 unavailable/);
    await shot('settle-blocked');
    await evaluate(`$('#planCancel').click()`);
    // Without a plan and without conflicts, confirmation still requires the checkbox, then submits once.
    await evaluate(`__stub.settlement = {...__stub.settlement, conflicts: 0, conflict_rows: [], without_plan: true}`);
    await evaluate(`$('[data-settle="${RUN}"]').click()`);
    await waitFor(`$('#planDialog').open && $('#settleWithoutPlan')`, 'the settle-without-plan dialog');
    assert.equal((await state()).confirm, true);
    await evaluate(`$('#settleWithoutPlan').click()`);
    assert.equal((await state()).confirm, false);
    await evaluate(`$('#settleWithoutPlan').click()`);
    assert.equal((await state()).confirm, true);
    await evaluate(`$('#planCancel').click()`);

    assert.deepEqual(errors, [], 'no page errors');
    console.log(JSON.stringify({ok: true, screenshots: OUT, accept_requests: sent.length, decisions: Object.keys(body.decisions).length}));
  } finally {
    cdp.close();
    server.close();
  }
})().catch(error => {console.error(error); process.exit(1);});

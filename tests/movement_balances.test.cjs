const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {spawnSync}=require('node:child_process');
const balances=require('../ui/movement_balances.js');
function fixture(){
  const dim={brand:'BPCNO-LP',parent:'P',pdesc:'Product',town:'North',material:'M',mitigation:'Actionable',rsl:'3M - 6M'};
  const row=(key,d,value,kl=value/100000)=>[key,d,value,kl,value,kl,value,kl,'Sales Push'];
  return {version:1,keys:['stay','move'],dimensions:[dim,{...dim,mitigation:'Non actionable',rsl:'> 10M',town:'South'}],
    snapshots:[{date:'2026-08-28',present:[0,1],rows:[row(0,0,600000),row(1,0,1200000)]},
      {date:'2026-09-28',present:[0,1],rows:[row(0,0,600000),row(1,0,1200000)]},
      {date:'2026-10-28',present:[0,1],rows:[row(0,0,600000),row(1,1,1200000)]}]};
}
const cell=(tree,i=-1)=>tree.m.at(i)[0];

test('scope exit preserves continuity and uses prior amount once across simultaneous category/RSL changes',()=>{
  const t=balances.tree(fixture(),'lnd',{mitigation:new Set(['Actionable'])},new Set(['3M - 6M']));
  assert.equal(cell(t,0).o+cell(t,0).n,cell(t,1).lm);
  assert.deepEqual([cell(t).lm,cell(t).o,cell(t).n,cell(t).r],[1800000,600000,0,1200000]);
  assert.equal(cell(t).parts.scope_out,1200000);
  assert.equal(Object.values(cell(t).parts).reduce((a,b)=>a+b,0),1200000);
});

test('scope entry uses current amount, internal multiselect transfers cancel and all-scope hierarchy recomputes',()=>{
  const data=fixture();data.snapshots.at(-1).rows[1][6]=900000;
  const entry=cell(balances.tree(data,'lnd',{mitigation:new Set(['Non actionable'])}));
  assert.deepEqual([entry.lm,entry.n,entry.parts.scope_in],[0,900000,900000]);
  const t=balances.tree(data,'lnd');assert.equal(cell(t).r,300000);assert.equal(cell(t).n,0);
  const towns=t.kids[0].kids[0].kids;
  assert.equal(towns.reduce((s,t)=>s+cell(t).r,0),1200000);
  assert.equal(towns.reduce((s,t)=>s+cell(t).n,0),900000);
  assert.equal(cell(t).kl.r,0);
  assert.equal(cell(t).lm-cell(t).r+cell(t).n,cell(t).o+cell(t).n);
});

test('duplicate dimensional rows are selected before key aggregation, empty scope and unavailable opening',()=>{
  const d=fixture();d.snapshots.forEach(s=>s.rows.push([0,1,100000,1,100000,1,100000,1,null]));
  const south=cell(balances.tree(d,'lnd',{town:new Set(['South'])}));assert.equal(south.lm,100000);
  assert.equal(cell(balances.tree(d,'lnd')).lm,1900000);
  assert.equal(balances.tree(d,'lnd',{brand:new Set()}).kids.length,0);
  d.snapshots=d.snapshots.slice(-1);const c=cell(balances.tree(d,'lnd'));
  assert.equal(c.lm,null);assert.equal(c.r,null);assert.equal(c.n,1900000);
});

test('gross per-key reductions and increases do not net and missing values follow exact endpoint filters',()=>{
  const d=fixture();d.snapshots.at(-1).rows[0][6]=900000;d.snapshots.at(-1).rows[1][6]=1000000;
  let c=cell(balances.tree(d,'lnd'));assert.equal(c.r,200000);assert.equal(c.n,300000);
  d.snapshots.at(-1).rows[1][7]=null;
  assert.equal(balances.missing(d,'lnd',{town:new Set(['South'])},null,'kl').count,1);
  assert.equal(balances.missing(d,'lnd',{town:new Set(['North'])},null,'kl').count,0);
});

test('new keys and vanished keys are distinguished from scope entry and exit',()=>{
  const d=fixture();d.snapshots.at(-1).present=[0,2];d.snapshots.at(-1).rows[1][0]=2;
  const c=cell(balances.tree(d,'lnd'));
  assert.equal(c.parts.absent,1200000);assert.equal(c.parts.new,1200000);
  assert.equal(c.parts.scope_in+c.parts.scope_out,0);
});

test('Python export and JavaScript UI agree on all scope components and both hierarchy orders',()=>{
  const py=process.platform==='win32'?'.venv/Scripts/python.exe':'.venv/bin/python';
  const r=spawnSync(py,['-c',`import json\nfrom tests.test_movement_balances import data\nfrom ui.movement_balances import balance_tree\np=data()\nprint(json.dumps({'data':p,'trees':[balance_tree(p,'lnd',{'mitigation':['Actionable']},order=o) for o in ['bpt','btp']]}))`],{encoding:'utf8',env:{...process.env,POLARS_MAX_THREADS:'2'}});
  assert.equal(r.status,0,r.stderr);const p=JSON.parse(r.stdout);
  for(const [i,order] of ['bpt','btp'].entries()){
    const js=balances.tree(p.data,'lnd',{mitigation:new Set(['Actionable'])},null,order);
    function compare(a,b){assert.deepEqual(a.m,b.m);assert.deepEqual(a.path,b.path);assert.equal(a.kids.length,b.kids.length);a.kids.forEach((c,i)=>compare(c,b.kids[i]));}
    compare(js,p.trees[i]);
  }
});

test('actual movement chart/table and CSV use the endpoint tree, matching rates, units and breakdowns',()=>{
  const source=fs.readFileSync('tests/movement_hierarchy.test.cjs','utf8');
  const harness=new Function('require',`${source.slice(0,source.indexOf("test('actual expansion"))}\nreturn harness;`)(require);
  // NM is captured at harness construction; use its supported two-month fixture.
  const h2=harness(true);h2.ctx.FSNEBalances=balances;Object.assign(h2.series,{balance_data:fixture(),groups:['3M - 6M','> 10M'],labels:['Sep','Oct'],dates:['2026-09-28','2026-10-28']});
  h2.start();const value=expr=>vm.runInContext(expr,h2.ctx);
  assert.equal(value('TOT[1].lm'),1800000);assert.equal(value('TOT[1].r'),1200000);
  assert.equal(value('TPTS[1]'),1800000);assert.equal(value('TPTS[2]'),600000);
  const row=h2.SHEETS['#mT'].rows[0];value(`sel={id:${JSON.stringify(row.id)},mi:1};drawDetail()`);
  assert.match(h2.element('#mvFoot').html,/Left selected scope: 1,200,000/);
  assert.match(h2.element('#mvBody').html,/−67%/);
  const csv=value("movementCsvRows(moveTree(),new Set([0]),SERIES.dates,SERIES.opening_date,'LND FC')");
  const total=csv.find(r=>r.level==='total'&&r.closing_date==='2026-10-28');
  assert.equal(total.opening_bdt,1800000);assert.equal(total.scope_out_bdt,1200000);assert.equal(total.closing_kl,6);
  value("reportUnit='kl';buildData()");assert.equal(value('TOT[1].lm'),18);assert.equal(value('TOT[1].r'),12);
});

function uiFixture(data,twoMonths=data.snapshots.length>2){
  const source=fs.readFileSync('tests/movement_hierarchy.test.cjs','utf8');
  const harness=new Function('require',`${source.slice(0,source.indexOf("test('actual expansion"))}\nreturn harness;`)(require);
  const h=harness(twoMonths);h.ctx.FSNEBalances=balances;
  Object.assign(h.series,{balance_data:data,groups:[...new Set(data.dimensions.map(d=>d.rsl))],
    labels:twoMonths?['Sep','Oct']:['Oct'],dates:twoMonths?['2026-09-28','2026-10-28']:['2026-10-28']});
  h.value=expr=>vm.runInContext(expr,h.ctx);return h;
}

test('CSV total Increase retains continuing growth, scope entry and new keys in both units',()=>{
  const d=fixture();d.snapshots=d.snapshots.slice(1);d.snapshots[0].rows[1][1]=1;
  const current=d.snapshots[1];
  for(const [i,amount] of [[0,900000],[1,1500000]]){current.rows[i][1]=0;current.rows[i][6]=amount;current.rows[i][7]=amount/100000}
  d.keys.push('new');current.present.push(2);current.rows.push([2,0,200000,2,200000,2,200000,2,null]);
  const h=uiFixture(d);h.start();h.value("moveMeasure='lnd';buildData()");
  const r=h.value("movementCsvRows(moveTree(),new Set([0]),SERIES.dates,SERIES.opening_date,'LND FC')").find(r=>r.level==='total');
  for(const unit of ['bdt','kl']){
    assert.equal(r['carried_'+unit]+r['new_'+unit],r['closing_'+unit]);
    assert.equal(r['increase_'+unit]+r['scope_in_'+unit]+r['new_key_'+unit],r['new_'+unit]);
  }
  assert.deepEqual([r.new_bdt,r.increase_bdt,r.scope_in_bdt,r.new_key_bdt],[2000000,300000,1500000,200000]);
});

test('source missingness follows each exported scope and comparison and warns in selected detail',()=>{
  const d=fixture();d.snapshots.at(-1).rows[1][7]=null;
  const h=uiFixture(d);h.start();h.value("moveMeasure='lnd';moveFilters.state={};gsel=new Set([0,1]);reportUnit='kl';buildData()");
  const rows=h.value("movementCsvRows(moveTree(),new Set([0]),SERIES.dates,SERIES.opening_date,'LND FC',{kl:99})");
  assert.equal(rows.find(r=>r.level==='total'&&r.closing_date==='2026-10-28').missing_saved_kl_rows,1);
  assert.ok(rows.filter(r=>r.town==='North').every(r=>r.missing_saved_kl_rows===0));
  assert.ok(rows.filter(r=>r.closing_date==='2026-09-28').every(r=>r.missing_saved_kl_rows===0));
  h.value("sel={id:'total',mi:1};drawDetail()");
  assert.match(h.element('#mvFoot').html,/coverage changes can affect the apparent movement/);
});

test('first opening is unavailable across table, chart, tooltip, detail and CSV; known zero is not new',()=>{
  const d=fixture();d.snapshots=d.snapshots.slice(-1);const h=uiFixture(d);
  h.start();assert.equal(h.value('TPTS[0]'),null);assert.equal(h.value('cell(TOT[0]).t'),'—');
  const col={dataset:{mi:'0'},getBoundingClientRect:()=>({left:20,right:100})};
  h.ctx.$$=selector=>selector==='#mvBody [data-mi]'?[col]:[];
  h.element('#mvBody').getBoundingClientRect=()=>({left:0,width:500});
  h.element('#mvTip').style={};
  h.value("sel={id:'total',mi:0};drawDetail()");col.onmouseenter();
  assert.match(h.element('#mvBody').html,/opening unavailable/);
  assert.match(h.element('#mvBody').html,/Opening unavailable/);
  assert.doesNotMatch(h.element('#mvBody').html,/NEW \+/);
  assert.match(h.element('#mvFoot').html,/movements, net change and their reasons are unavailable/);
  assert.doesNotMatch(h.element('#mvFoot').html,/New physical batch keys:/);
  assert.ok((h.element('#mvTip').html.match(/Unavailable/g)||[]).length>=5);
  const r=h.value("movementCsvRows(moveTree(),new Set([0]),SERIES.dates,SERIES.opening_date)").find(r=>r.level==='total');
  assert.equal(r.opening_date,null);assert.equal(r.new_bdt,null);assert.equal(r.new_key_bdt,null);assert.equal(r.closing_bdt,600000);
  const z=fixture();z.snapshots=z.snapshots.slice(1);z.snapshots.forEach(s=>s.rows.forEach(r=>{for(let i=2;i<8;i++)r[i]=0}));
  const hz=uiFixture(z);hz.start();hz.value("sel={id:'total',mi:0};drawDetail()");
  assert.equal(hz.value('cell(TOT[0]).t'),'—');assert.match(hz.element('#mvBody').html,/No change/);assert.doesNotMatch(hz.element('#mvBody').html,/NEW \+/);
});

test('catalog and hierarchy exclude zero-only scopes, retain unknown coverage and genuine exits',()=>{
  const d=fixture();d.dimensions.push({...d.dimensions[0],brand:'Zero'},{...d.dimensions[0],brand:'Missing'});
  d.snapshots.forEach(s=>{s.present.push(2,3);s.rows.push([2,2,0,0,0,0,0,0,null],[3,3,0,0,0,0,null,null,null])});
  d.snapshots.at(-1).rows[0][6]=0;d.snapshots.at(-1).rows[0][7]=0;
  const catalog=[...new Set(balances.catalog(d,'lnd').map(r=>r.brand))].sort();
  const tree=balances.tree(d,'lnd');
  assert.deepEqual(tree.kids.map(n=>n.name).sort(),catalog);assert.deepEqual(catalog,['BPCNO-LP','Missing']);
  assert.ok(cell(tree.kids.find(n=>n.name==='BPCNO-LP')).r>0);
});

test('unit-independent tree is reused for unit switching and CSV without another reducer run',()=>{
  const h=uiFixture(fixture());let calls=0;
  h.ctx.FSNEBalances={...balances,tree(...args){calls++;return balances.tree(...args)}};
  h.start();assert.equal(calls,1);
  h.value("reportUnit='kl';buildData();movementCsvRows(moveTree(),new Set([0]),SERIES.dates,SERIES.opening_date)");
  assert.equal(calls,1);
});

test('actual legacy new-material facet keeps real prior date, zero opening and saved increase',()=>{
  const py=process.platform==='win32'?'.venv/Scripts/python.exe':'.venv/bin/python';
  const result=spawnSync(py,['-c',`import json\nfrom tests.test_filter_data import facts\nfrom ui.filter_data import enrich_payload\nh,c,p=facts.__wrapped__()\ns=enrich_payload(p,h,c)['SERIES']\ns.pop('balance_data')\nprint(json.dumps(s))`],{encoding:'utf8',env:{...process.env,POLARS_MAX_THREADS:'2'}});
  assert.equal(result.status,0,result.stderr);const series=JSON.parse(result.stdout);
  const h=uiFixture(fixture(),false);delete h.series.balance_data;Object.assign(h.series,series);
  h.start();h.value("moveMeasure='stock';moveFilters.state={material:new Set(['Q']),town:new Set(['North'])};gsel=new Set(GROUPS.map((_,i)=>i));buildData();sel={id:'total',mi:0};drawDetail()");
  assert.equal(h.value('TOT[0].lm'),0);assert.equal(h.value('TOT[0].n'),10);
  assert.match(h.element('#mvBody').html,/NEW \+10.00/);assert.doesNotMatch(h.element('#mvBody').html,/Opening unavailable/);
  const r=h.value("movementCsvRows(moveTree(),gsel,SERIES.dates,SERIES.opening_date,'Total stock')").find(r=>r.level==='total');
  assert.equal(r.opening_date,'2025-12-31');assert.equal(r.new_bdt,10);assert.equal(r.new_kl,.25);assert.equal(r.opening_bdt,0);
});

test('legacy archives describe their restated classification basis honestly',()=>{
  const h=uiFixture(fixture());delete h.series.balance_data;h.start();h.value('drawNote()');
  assert.match(h.element('#mNote').html,/Legacy comparison view/);
  assert.match(h.element('#mNote').html,/Adjacent closing and opening bars can differ/);
  assert.doesNotMatch(h.element('#mNote').html,/Each snapshot uses its own filter membership/);
});

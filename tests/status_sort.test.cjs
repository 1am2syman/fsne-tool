const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {matches}=require('../ui/report_filters.js');
const template=fs.readFileSync('ui/template.html','utf8');
const groups=['< 3M','3M - 6M','6M - 10M','> 10M'];
const cells=(stock,exposure,lnd)=>[[0,0,0],[0,0,0],[0,0,0],[stock,exposure,lnd]];
function facet(town,brand,parent,values,scale=1,category='Actionable'){
  const prior=values.map(c=>c.map(v=>v*(town==='A'?0.1:2)));
  return {town,brand,parent,pdesc:parent,category,m:[prior,values],m_kl:[prior,values].map(cs=>cs.map(c=>c.map(v=>v*scale)))};
}
function fixture(){
  return [facet('A','Alpha','P1',cells(100,5,1),0.01),facet('A','Zeta','P2',cells(30,25,20),0.01),
    facet('B','Alpha','P1',cells(50,20,10),10),facet('B','Beta','P3',cells(250,1,0),10),
    facet('B','Beta','P3',cells(1000,999,998),10,'Non actionable')];
}
function harness(facets=fixture()){
  const elements=new Map();
  function element(selector){
    if(!elements.has(selector))elements.set(selector,{value:'',hidden:true,html:'',textContent:'',classList:{add(){}},
      setAttribute(k,v){this[k]=v},addEventListener(){},closest(){return this},querySelector(){return this}});
    return elements.get(selector);
  }
  element('#sOrder').value='town';
  const statusFilters={states:new Map([['town',{category:new Set(['Actionable'])}],['brand',{category:new Set(['Actionable'])}]]),
    scope:'town',use(scope){this.scope=scope},
    matches(row,exclude){return matches(row,this.states.get(this.scope)||{},exclude)},
    selection(){return Object.fromEntries(Object.entries(this.states.get(this.scope)||{}).map(([k,v])=>[k,[...v]]))}};
  let rendered;
  const ctx=vm.createContext({STATUS:{groups,labels:['Sep 2026','Oct 2026'],facets,total:{m:[[],[]]},total_kl:{m:[[],[]]}},
    SERIES:{doh:{date:'2026-10-31',pairs:facets.map(r=>({t:r.town,b:r.brand,p:r.parent,rate:1}))}},
    reportUnit:'bdt',statusMetric:0,statusMetricNames:['stock-bdt','exposure-bdt','lnd-bdt'],statusSort:{k:'total',d:-1},
    statusView:'town',statusStates:new Map(),statusRslSelections:new Map(),statusRslFilter:{refresh(){}},
    statusOpen:new Set(),statusFilters,statusScope:null,statusSnap:null,statusGroup:null,statusCategoryScope:null,statusSaved:null,
    statusTip:{},SHEETS:{},indexStatus(){},statusName:n=>n.name,statusCell:()=>'',statusDohCell:()=>'',bindEvolutionCells(){},
    normalizeEvolutionRsl:g=>g.replace(/\s/g,''),spark:()=>'',amount:String,esc:s=>String(s).replaceAll('<','&lt;'),unitLabel:()=>'Cr BDT',
    sum:a=>a.reduce((s,v)=>s+(v??0),0),$:element,$$:()=>[],table:options=>{rendered=options}});
  ctx.statusFacts=null;
  ctx.statusData=()=>ctx.statusFacts||ctx.STATUS;
  function load(start,end){vm.runInContext(template.slice(template.indexOf(start),template.indexOf(end)),ctx)}
  load('const cmp=','// Uploads and run management');
  load('function dohSummary(','let B,TOT,TPTS;');
  load('const statusSortMetrics=','const statusFilters=');
  load('const statusCategoryLabel=','function statusCell(');
  load('function drawStatus(',"const statusColors=");
  return {ctx,element,draw(){ctx.drawStatus();return rendered},names(){return Array.from(rendered.rows,r=>r.name)},
    select(k){element('#sSort').onchange({target:{value:k}});return rendered},reverse(){element('#sSortDirection').onclick();return rendered},
    filters(state){statusFilters.states.set(statusFilters.scope,state)},rsl(selected){ctx.statusRslSelections.set(statusFilters.scope,new Set(selected))}};
}

test('the menu offers totals, every RSL metric, DOH and name, with excluded bands disabled',()=>{
  const h=harness();h.rsl(['> 10M']);h.draw();
  const html=h.element('#sSort').html;
  for(const key of ['total','m0','m1','m2','doh','name'])assert.match(html,new RegExp(`value="${key}"`));
  for(let g=0;g<4;g++)for(let m=0;m<3;m++){
    assert.match(html,new RegExp(`value="g${g}m${m}"${g===3?'':' disabled'}`));
  }
  assert.ok(html.indexOf('label="> 10M"')<html.indexOf('label="6M - 10M"'));
  assert.equal((html.match(/<option /g)||[]).length,18);
});

test('explicit Exposure and LND sorts rank risk while Stock remains displayed',()=>{
  const h=harness();h.draw();assert.deepEqual(h.names(),['B','A']);
  for(const key of ['m1','m2','g3m1','g3m2']){
    const rendered=h.select(key);assert.deepEqual(h.names(),['A','B']);
    assert.equal(h.ctx.statusMetric,0);
    assert.equal(rendered.rows[0].total,130);
    assert.equal(h.element('#sSort').value,key);
    assert.equal(rendered.sort.k,null,'a different displayed measure must not receive a sort arrow');
  }
  h.ctx.statusMetric=1;h.draw();assert.equal(h.ctx.statusSort.k,'g3m2');assert.deepEqual(h.names(),['A','B']);
  h.ctx.statusMetric=2;assert.equal(h.draw().sort.k,'g3');
});

test('selected total follows the display metric and direction can be reversed',()=>{
  const h=harness();h.draw();h.ctx.statusMetric=1;h.draw();assert.deepEqual(h.names(),['A','B']);
  h.reverse();assert.deepEqual(h.names(),['B','A']);assert.equal(h.element('#sSortDirection').textContent,'Low → high');
  h.select('name');assert.deepEqual(h.names(),['A','B']);assert.equal(h.element('#sSortDirection').textContent,'A → Z');
  h.reverse();assert.deepEqual(h.names(),['B','A']);assert.equal(h.element('#sSortDirection').textContent,'Z → A');
});

test('sorts use filtered facts and the active source unit',()=>{
  const h=harness();h.draw();h.select('g3m1');assert.deepEqual(h.names(),['A','B']);
  h.filters({category:new Set(['Actionable','Non actionable'])});h.draw();assert.deepEqual(h.names(),['B','A']);
  h.filters({category:new Set(['Actionable']),brand:new Set(['Alpha'])});h.draw();assert.deepEqual(h.names(),['B','A']);
  h.filters({category:new Set(['Actionable'])});h.ctx.reportUnit='kl';h.draw();assert.deepEqual(h.names(),['B','A']);
});

test('deselecting the sorted RSL falls back to the selected total and keeps the menu synchronized',()=>{
  const h=harness();h.draw();h.select('g3m1');h.rsl(groups.slice(0,3));
  const rendered=h.draw();assert.equal(h.ctx.statusSort.k,'total');assert.equal(h.element('#sSort').value,'total');
  assert.equal(rendered.sort.k,'total');assert.equal(h.element('#sSortDirection').textContent,'High → low');
  assert.match(h.element('#sSort').html,/value="g3m1" disabled/);
  assert.ok(rendered.rows.every(r=>r.total===0));
});

test('header clicks select the displayed metric and synchronize direction and sort indicators',()=>{
  const h=harness();h.draw();h.select('g3m1');h.ctx.statusMetric=2;
  h.draw().onSort('g3');assert.equal(h.ctx.statusSort.k,'g3m2');assert.equal(h.ctx.statusSort.d,-1);
  assert.equal(h.element('#sSort').value,'g3m2');assert.equal(h.draw().sort.k,'g3');
  h.draw().onSort('g3');assert.equal(h.ctx.statusSort.d,1);assert.deepEqual(h.names(),['B','A']);
  h.draw().onSort('total');assert.equal(h.ctx.statusSort.k,'total');assert.equal(h.element('#sSort').value,'total');
});

test('expanded children sort within their own parent and equal amounts sort alphabetically',()=>{
  const h=harness();let rendered=h.draw();for(const row of rendered.rows)h.ctx.statusOpen.add(row.id);
  rendered=h.select('g3m2');assert.deepEqual(h.names(),['A','Zeta','Alpha','B','Alpha','Beta']);
  assert.deepEqual(Array.from(rendered.rows,r=>r.level),[0,1,1,0,1,1]);
  h.ctx.setStatusView('status');h.select('g3m1');assert.deepEqual(h.names(),['Alpha','Zeta','Beta']);
});

test('town and brand sort states stay independent and survive a brand hierarchy switch',()=>{
  const h=harness();h.draw();h.select('g3m1');h.reverse();
  h.ctx.setStatusView('status');assert.equal(h.ctx.statusSort.k,'total');
  h.select('g3m2');h.element('#sOrder').value='parent';h.ctx.setStatusView('status');
  assert.equal(h.ctx.statusSort.k,'g3m2');
  h.select('m1');h.element('#sOrder').value='town';h.ctx.setStatusView('status');
  assert.equal(h.ctx.statusSort.k,'m1','changing back to an existing hierarchy retains the active brand sort');
  h.select('g3m2');
  h.ctx.setStatusView('town');assert.equal(h.ctx.statusSort.k,'g3m1');assert.equal(h.ctx.statusSort.d,1);
  h.ctx.setStatusView('status');assert.equal(h.ctx.statusSort.k,'g3m2');assert.equal(h.ctx.statusSort.d,-1);
});

test('historical scopes rank their snapshot rather than the latest month',()=>{
  const h=harness();h.draw();h.select('g3m1');assert.deepEqual(h.names(),['A','B']);
  h.ctx.statusSnap=0;h.draw();assert.deepEqual(h.names(),['B','A']);
  assert.match(h.element('#sSort').title,/Sep 2026/);
});

test('unavailable snapshots sort last in both directions and remain distinct from zero',()=>{
  const missing=facet('Missing','M','P4',cells(0,0,0));missing.m[1]=null;missing.m_kl[1]=null;
  const zero=facet('Zero','Z','P5',cells(1,0,0));
  const h=harness([...fixture(),zero,missing]);h.draw();h.select('g3m2');
  assert.deepEqual(h.names(),['A','B','Zero','Missing']);h.reverse();assert.deepEqual(h.names(),['Zero','B','A','Missing']);
});

test('DOH sorts numeric cover, keeps infinite cover meaningful, and puts unknown cover last',()=>{
  const data=[facet('Finite','A','P1',cells(30,1,0)),facet('Infinite','B','P2',cells(30,1,0)),facet('Unknown','C','P3',cells(30,1,0))];
  const h=harness(data);h.ctx.SERIES.doh.pairs[1].rate=0;h.ctx.SERIES.doh.pairs[2].rate=null;
  h.draw();h.select('doh');assert.deepEqual(h.names(),['Infinite','Finite','Unknown']);
  h.reverse();assert.deepEqual(h.names(),['Finite','Infinite','Unknown']);
  assert.match(h.element('#sSort').title,/2026-10-31 · days/);
});

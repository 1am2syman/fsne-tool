const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const template=fs.readFileSync('ui/template.html','utf8');
const FSNEFilters=require('../ui/report_filters.js');
const mkcell=(lm,o,n)=>({lm,o,n,r:lm-o,rem:null,kl:{lm:lm/10,o:o/10,n:n/10,r:(lm-o)/10}});
const fixture=()=>[
  {brand:'A',parent:'P',pdesc:'Product',town:'North',mitigation:'Actionable',m:[[mkcell(100,80,10)]]},
  {brand:'A',parent:'P',pdesc:'Product',town:'',mitigation:'Actionable',m:[[mkcell(40,30,0)]]},
  {brand:'A',parent:'Q',pdesc:'Other',town:'North',mitigation:'Actionable',m:[[mkcell(20,10,0)]]},
  {brand:'B',parent:'P',pdesc:'Product',town:'North',mitigation:'Actionable',m:[[mkcell(10,5,0)]]},
];
function harness(twoMonths=false){
  const elements=new Map(),SHEETS={},events={};let quick,rendered;
  const body={rows:[]};
  function domRow(){const row={cells:[{textContent:''}],querySelector:()=>null,remove(){body.rows.splice(body.rows.indexOf(row),1)}};return row}
  function element(key){
    if(!elements.has(key))elements.set(key,{dataset:{},hidden:true,value:'',classList:{add(){}},setAttribute(){},focus(){},contains(){return false},
      addEventListener(type,fn){events[key+':'+type]=fn},closest(){return element(key+':wrap')},querySelector(){return null}});
    return elements.get(key);
  }
  const tableEl=element('#mT');tableEl.tBodies=[body];tableEl.dispatchEvent=()=>{};
  const series={labels:['Sep'],start:'Aug',year:2026,dates:['2026-09-30'],opening_date:'2026-08-31',groups:['< 3M'],
    categories:['Actionable','Non actionable','Incorrect stock','Good stock','Classification conflict','Unclassified'],measure_version:4,facets:fixture()};
  if(twoMonths){series.labels=['Aug','Sep'];series.dates=['2026-08-28','2026-09-30'];for(const row of series.facets)row.m=[row.m[0],row.m[0]]}
  series.measures={exposure:{available:true,facets:series.facets},lnd:{available:true,facets:[]},stock:{available:true,facets:[]}};
  class Group{constructor(opts){this.source=opts.rows;this.state={};this.scope=undefined;this.states=new Map();this.h={}}get active(){return Object.values(this.state).some(v=>v!=null)}rows(){return this.source().filter(r=>Object.entries(this.state).every(([k,s])=>s==null||s.has(r[k])))}snapshot(){return JSON.stringify(Object.entries(this.state).map(([k,v])=>[k,[...v]]))}history(){return this.h}refresh(){} }
  const api={...FSNEFilters,Group};
  const ctx=vm.createContext({SERIES:series,FSNEFilters:api,reportUnit:'bdt',repDirty:{},SHEETS,console,
    $:element,$$:()=>[],document:{addEventListener(){}},CustomEvent:function(){},CSS:{escape:s=>s},
    esc:s=>String(s??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),
    amount:String,unitLabel:()=>'BDT',unitDivisor:()=>1,f:String,closeDohExplanation(){},
    cmp:(k,d)=>(a,b)=>{const x=a[k],y=b[k];if(x==null&&y==null)return 0;if(x==null)return 1;if(y==null)return -1;return (typeof x==='string'?x.localeCompare(y):x-y)*d},
    deferQuick:(id,cfg)=>{quick=cfg},bindEvolutionCells:(...args)=>{ctx.bindings.push(args)},
    normalizeEvolutionRsl:g=>g.replace(/\s/g,'').replaceAll('-','–'),bindings:[],
    table:o=>{rendered=o;SHEETS['#mT']={rows:o.rows,nr:o.rows.length,on:false,r:0,paint(){}};body.rows=o.rows.map(domRow)},
    insertRowsFragment:(tb,html,next)=>{const count=(html.match(/<tr class=/g)||[]).length;const index=next?tb.rows.indexOf(next):tb.rows.length;tb.rows.splice(index,0,...Array.from({length:count},domRow))},
  });
  const start=template.indexOf('/* stock movement: brand x month'),end=template.indexOf('/* overview report:',start);
  vm.runInContext(template.slice(start,end),ctx);
  const csv=template.slice(template.indexOf('function movementCsvRows('),template.indexOf('function exportNotActionables('));
  vm.runInContext(csv,ctx);
  // DOM rows expose their current successor like actual table rows.
  function sync(){for(const [i,row] of body.rows.entries()){row.sectionRowIndex=i;row.nextSibling=body.rows[i+1]||null}}
  return {ctx,series,element,SHEETS,events,get quick(){return quick},get rendered(){return rendered},sync,
    start(){ctx.initMovementDefaults();ctx.buildData();ctx.drawM();sync()},
    toggle(index){sync();const row=SHEETS['#mT'].rows[index],button={dataset:{tg:encodeURIComponent(row.id)},closest:()=>body.rows[index],setAttribute(){}};events['#mT:wrap:click']({target:{closest:()=>button},stopPropagation(){}});sync()},
    order(order){element('#mOrder').onchange({target:{value:order}});sync()}};
}

test('actual expansion handler inserts and removes nested rows, restoring each order independently',()=>{
  const h=harness();h.start();assert.deepEqual(Array.from(h.SHEETS['#mT'].rows,r=>r.name),['A','B']);
  h.toggle(0);assert.deepEqual(Array.from(h.SHEETS['#mT'].rows,r=>r.name),['A','Product','Other','B']);
  h.toggle(1);assert.deepEqual(Array.from(h.SHEETS['#mT'].rows,r=>r.name),['A','Product','North','','Other','B']);
  const leaf=h.SHEETS['#mT'].rows[3];assert.deepEqual(JSON.parse(JSON.stringify(h.quick.path(leaf))),[['brand','A'],['parent','P'],['town','']]);
  h.toggle(0);assert.deepEqual(Array.from(h.SHEETS['#mT'].rows,r=>r.name),['A','B']);
  h.toggle(0);assert.equal(h.SHEETS['#mT'].rows.length,6);
  h.order('btp');assert.deepEqual(Array.from(h.SHEETS['#mT'].rows,r=>r.name),['A','B']);
  h.toggle(0);h.toggle(1);assert.equal(h.SHEETS['#mT'].rows[2].dimension,'parent');
  h.order('bpt');assert.equal(h.SHEETS['#mT'].rows.length,6);
});

test('live sort and select callbacks use current path and exact scoped node',()=>{
  const h=harness();h.start();h.toggle(0);h.toggle(1);
  const blank=h.SHEETS['#mT'].rows.find(r=>r.dimension==='town'&&r.name==='');
  h.rendered.onSelect(blank,0);
  assert.match(h.element('#mvTitle').html,/A.*Product.*P.*\(Blanks\)/);
  h.rendered.onSort('brand');assert.deepEqual(Array.from(h.SHEETS['#mT'].rows.slice(0,2),r=>r.name),['A','Other']);
  h.rendered.onSort('brand');assert.equal(h.SHEETS['#mT'].rows[0].name,'B');
  h.series.measures.exposure.facets=h.series.facets.filter(r=>r.town!=='');h.ctx.buildData();h.ctx.drawDetail();assert.equal(h.element('#mv').hidden,true);
});

test('CSV walks full scoped hierarchy in either order regardless of expansion',()=>{
  const h=harness();h.start();
  for(const order of ['bpt','btp']){
    const tree=FSNEFilters.movementTree(h.series.facets.filter(r=>r.brand==='A'),1,1,order);
    const rows=h.ctx.movementCsvRows(tree,new Set([0]),h.series.dates,h.series.opening_date,'Exposure');
    const leaf=rows.find(r=>r.level===(order==='bpt'?'town':'parent')&&r.parent==='P'&&r.town==='North');
    assert.equal(leaf.opening_bdt,100);assert.equal(leaf.closing_bdt,90);assert.equal(leaf.closing_kl,9);
    assert.equal(leaf.measure,'Exposure');assert.equal(rows.at(-1).closing_bdt,130);
    assert.ok(rows.some(r=>r.town===''&&r.parent==='P'));
  }
});

test('footer ignores brand threshold and nested expansion while CSV ignores visible rows',()=>{
  const h=harness();h.start();const footer=h.rendered.foot.slice();
  vm.runInContext('minStock=50;drawM()',h.ctx);
  assert.deepEqual(Array.from(h.SHEETS['#mT'].rows,r=>r.name),['A']);
  assert.deepEqual(h.rendered.foot,footer);
  h.toggle(0);h.toggle(1);assert.deepEqual(h.rendered.foot,footer);
  const tree=FSNEFilters.movementTree(h.series.facets,1,1,'bpt');
  const rows=h.ctx.movementCsvRows(tree,new Set([0]),h.series.dates,h.series.opening_date);
  assert.ok(rows.some(r=>r.brand==='B'));assert.equal(rows.at(-1).closing_bdt,135);
});

test('defaults defer overview-only and missing facets until hydration',()=>{
  const h=harness();h.series._overview_only=true;h.series.facets=undefined;h.ctx.initMovementDefaults();
  assert.equal(vm.runInContext('movementDefaultsInitialized',h.ctx),false);
  delete h.series._overview_only;h.series.facets=fixture();h.ctx.initMovementDefaults();
  assert.equal(vm.runInContext('movementDefaultsInitialized',h.ctx),true);
  assert.deepEqual(Array.from(vm.runInContext('moveFilters.state.mitigation',h.ctx)),['Actionable']);
});

const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('ui/evolution/page.js','utf8');
const template=fs.readFileSync('ui/template.html','utf8');
const selector=source.slice(source.indexOf('  function selectorOf('),source.indexOf('  /* Resolve table facts'));
test('synthetic entry, carry, hub and exit share the exact backend selector contract',()=>{
  const ctx=vm.createContext({drill:null,state:{hide10:true},activeLens:()=>({dimension:'rsl_group'})});
  vm.runInContext(selector,ctx);
  const select=d=>JSON.parse(JSON.stringify(ctx.selectorOf(d)));
  assert.deepEqual(select({id:'rsl-downgrade:M1:M2',kind:'rsl_downgrade'}),{source:'category:M1:rsl:>10M',target:'month:M2',hide10:true});
  assert.deepEqual(select({id:'hub',kind:'month',month_key:'M2',id:'month:M2'}),{node:'month:M2',hide10:true});
  assert.deepEqual(select({source:{id:'category:M1:rsl:>10M'},target:{id:'month:M2'}}),{source:'category:M1:rsl:>10M',target:'month:M2',hide10:true});
});
test('Show data forwards server context and exact facts instead of inferring a source RSL',async()=>{
  let request;
  const facts={snapshot:'2026-07-28',snapshotIndex:1,group:'6M–10M',facts:{facets:[{category:'Actionable'}]}};
  const datum={id:'carry',source:{id:'category:M1:rsl:>10M'},target:{id:'month:M2'}};
  const entry={detailsPromise:Promise.resolve(),payload:{filters:{}}};
  const ctx=vm.createContext({current:entry,seq:1,ctrl:{lockById:async()=>{},current:{describe:()=>({id:'carry',label:'Carry'})}},
    env:{showData:r=>{request=r}},state:{lens:'rsl',unit:'bdt'},drill:null,filters:{},activeLens:()=>({dimension:'rsl_group'}),
    lensById:()=>({short:'RSL'}),loadDetails:async()=>{},filterQuery:()=>'',getJson:async()=>facts,$:()=>({style:{}})});
  vm.runInContext(selector+source.slice(source.indexOf('  async function showData('),source.indexOf('  async function backToParent(')),ctx);
  await ctx.showData(datum);
  assert.equal(request.snapshot,'2026-07-28');
  assert.equal(request.group,'6M–10M');
  assert.equal(request.facts,facts.facts);
  assert.equal(request.leaves,null);
});
test('historical details use their supplied calendar and groups beyond the embedded dashboard window',()=>{
  let opened;
  const nodes=new Map();
  const $=key=>{
    if(!nodes.has(key))nodes.set(key,{open:false,hidden:true,before(){},append(){},focus(){},showModal(){this.open=true}});
    return nodes.get(key);
  };
  const ctx=vm.createContext({$,STATUS:{labels:['Apr 2026'],groups:['> 10M']},statusSaved:null,scopeHomes:[],SCOPE_MODALS:[],
    document:{createComment:()=>({})},captureOverviewReturn:()=>null,scopeOpener:null,scopeActive:null,
    normalizeEvolutionRsl:g=>g,openStatusScope:r=>{opened=r},syncScopeDialogControls:()=>{},toast:m=>{throw new Error(m)}});
  vm.runInContext(template.slice(template.indexOf('function showScopedData('),template.indexOf('function closeScopedData(')),ctx);
  const facts={labels:['Jan 2026'],groups:['6M–10M'],facets:[]};
  ctx.showScopedData({snapshot:'2026-01-28',group:'6M–10M',facts,title:'Selected',note:'Exact source rows'});
  assert.equal(opened.snapshot,0);
  assert.equal(opened.group,0);
  assert.equal(opened.facts,facts);
});
test('locked tooltip mixtures preserve split rows and use their category context',()=>{
  const ctx=vm.createContext({RSL_ORDER:['>10M','6M–10M','3M–6M','<3M','Unknown']});
  vm.runInContext(source.slice(source.indexOf('  function lineageRows('),source.indexOf('  /* ---------- dropdown filters')),ctx);
  const entry={detail:{brands:['A'],lineages:{brand:[0],rsl:[0],exp:[0],snapshots:{M1:{0:[2,.3,{
    '*':[[0,.4,0],[2,.6,.5]],good_stock:[[0,1,0]],sales_push:[[2,1,.5]],
  }]}}}}};
  const rows=(id,kind)=>JSON.parse(JSON.stringify(ctx.lineageRows(entry,{id,month_key:'M1',lineage_values:[[0,1000]]},kind)));
  assert.deepEqual(rows('month:M1','rsl'),[[0,'>10M',400],[0,'3M–6M',600]]);
  assert.deepEqual(rows('category:M1:good_stock','rsl'),[[0,'>10M',1000]]);
  assert.deepEqual(rows('category:M1:sales_push','exposure'),[[0,'Exposure',500],[0,'Non-exposure closing stock',500]]);
});
test('refchart legend and tooltip kind labels use domain measure names instead of raw internal kinds',()=>{
  const chart=fs.readFileSync('ui/evolution/refchart.js','utf8');
  const helpers=chart.slice(chart.indexOf('    function activeLensOption('),chart.indexOf('    function activeCategoryDimension('));
  const ctx=vm.createContext({
    lensOptions:[{key:'rsl_group_total_closing_stock_bdt',measure:'Closing stock'}],
    activeLens:'rsl_group_total_closing_stock_bdt',
    DATA:{metadata:{lens:{measure:'Closing stock'}}},
    isRslGroupLens:()=>true,
    RSL_DOWNGRADE_LABEL:'Transitioned from >10M',
  });
  vm.runInContext(helpers,ctx);
  assert.equal(ctx.activeMeasureLabel(),'Closing stock');
  assert.equal(ctx.nodeKindLabel({kind:'category'}),'RSL group');
  assert.equal(ctx.nodeKindLabel({kind:'added'}),'Closing stock increase');
  assert.equal(ctx.nodeKindLabel({kind:'scope_entry'}),'Entered selected scope');
  assert.equal(ctx.nodeKindLabel({kind:'scope_exit'}),'Left selected scope');
  assert.equal(ctx.nodeKindLabel({kind:'rotated_adjusted'}),'Other/unattributed reduction');
  assert.equal(ctx.nodeKindLabel({kind:'sec_sales'}),'Sec Sales');
  assert.equal(ctx.nodeKindLabel({kind:'sales_unavailable'}),'Sales unavailable');
  assert.equal(ctx.nodeKindLabel({kind:'rsl_downgrade'}),'Transitioned from >10M');
  assert.equal(ctx.nodeKindLabel({kind:'resolved'}),'Reduced/Exited');
  ctx.DATA={metadata:{lens:{measure:'Exposure'}}};
  ctx.isRslGroupLens=()=>false;
  assert.equal(ctx.nodeKindLabel({kind:'category'}),'Mitigation category');
  assert.equal(ctx.nodeKindLabel({kind:'added'}),'Exposure increase');
  assert.equal(ctx.nodeKindLabel({kind:'resolved'}),'Observed reduction');
});

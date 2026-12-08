const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('tests/movement_hierarchy.test.cjs','utf8');
const harness=new Function('require',source.slice(0,source.indexOf("test('actual expansion"))+'\nreturn harness;')(require);

function setup(){
  const h=harness(),c=(lm,o,n,kl)=>({lm,o,n,r:lm-o,rem:null,kl});
  const row=(brand,town,mitigation,cell,group=0)=>({brand,parent:'P',pdesc:'Product',town,mitigation,m:[[group?null:cell,group?cell:null]]});
  h.series.groups=['3M - 6M','> 10M'];
  h.series.measures={
    exposure:{available:true,facets:[row('A','', 'Actionable',c(100,70,10,{lm:2,o:1,n:.5,r:1})),row('B','North','Non actionable',c(500,400,0,{lm:5,o:4,n:0,r:1})),row('C','North','Actionable',c(300,300,0,{lm:3,o:3,n:0,r:0}),1)]},
    stock:{available:true,facets:[row('A','', 'Good stock',c(80,0,0,{lm:8,o:0,n:0,r:8}),1),row('B','North','Good stock',c(0,0,90,{lm:0,o:0,n:9,r:0}),1),row('A','', 'Actionable',c(100,70,10,{lm:2,o:1,n:.5,r:1}))]},
    lnd:{available:true,facets:[row('A','','Actionable',c(40,30,5,{lm:4,o:3,n:.5,r:1}))]},
  };
  h.start();return h;
}
const value=(h,expr)=>vm.runInContext(expr,h.ctx);
const select=(h,name)=>h.element('#mMeasure').onchange({target:{value:name}});

test('selector exposes Total stock, Exposure and LND FC with Exposure initial',()=>{
  const markup=fs.readFileSync('ui/template.html','utf8').match(/<select id="mMeasure"[\s\S]*?<\/select>/)[0];
  assert.deepEqual([...markup.matchAll(/<option value="([^"]+)"(?: selected)?>([^<]+)<\/option>/g)].map(x=>[x[1],x[2]]),[['stock','Total stock'],['exposure','Exposure'],['lnd','LND FC']]);
  assert.match(markup,/<option value="exposure" selected>/);
});

test('actual selection switches frozen amounts, presets and both independent units',()=>{
  const h=setup();
  assert.equal(value(h,'moveRoot.now'),80);assert.equal(value(h,'TOT[0].lm'),100);
  assert.deepEqual(Array.from(value(h,'gsel')),[0]);
  assert.deepEqual(Array.from(value(h,'moveFilters.state.mitigation')),['Actionable']);
  value(h,"moveFilters.state.brand=new Set(['A']); metric='red'");
  select(h,'stock');
  // Total stock defaults to all categories and all RSL groups, preserving Brand.
  assert.equal(value(h,'moveRoot.now'),80);assert.equal(value(h,'TOT[0].lm'),180);
  assert.deepEqual(Array.from(value(h,'gsel')),[0,1]);
  assert.equal(value(h,'moveFilters.state.mitigation'),undefined);
  assert.equal(value(h,'metric'),'red');
  // Filtering Total stock to Good stock isolates Good stock movement across all RSL groups.
  value(h,"delete moveFilters.state.brand; moveFilters.state.mitigation=new Set(['Good stock']); buildData()");
  assert.equal(value(h,'moveRoot.now'),90);assert.equal(value(h,'TOT[0].lm'),80);
  value(h,"reportUnit='kl';buildData()");
  assert.equal(value(h,'moveRoot.now'),9);assert.equal(value(h,'TOT[0].lm'),8);
  select(h,'lnd');assert.equal(value(h,'moveRoot.now'),3.5);
  assert.deepEqual(Array.from(value(h,'gsel')),[0]);
  assert.deepEqual(Array.from(value(h,'moveFilters.state.mitigation')),['Actionable']);
  const tree=h.ctx.FSNEFilters.movementTree(value(h,'moveFilters.rows()'),1,2,'btp');
  const rows=h.ctx.movementCsvRows(tree,new Set([0]),h.series.dates,h.series.opening_date,'LND FC');
  assert.equal(rows.at(-1).measure,'LND FC');assert.equal(rows.at(-1).closing_bdt,35);assert.equal(rows.at(-1).closing_kl,3.5);
});

test('same choice and revisit retain edited mitigation and RSL; switching preserves other dimensions',()=>{
  const h=setup();
  value(h,"moveFilters.state={brand:new Set(['A']),mitigation:new Set(['Non actionable'])};gsel=new Set([1]);metric='stock'");
  select(h,'exposure');h.ctx.initMovementDefaults();
  assert.deepEqual(Array.from(value(h,'gsel')),[1]);
  assert.deepEqual(Array.from(value(h,'moveFilters.state.mitigation')),['Non actionable']);
  select(h,'stock');
  assert.deepEqual(Array.from(value(h,'moveFilters.state.brand')),['A']);
  assert.equal(value(h,'metric'),'stock');
  value(h,"moveFilters.state.mitigation=new Set();gsel=new Set()");
  select(h,'stock');h.ctx.initMovementDefaults();
  assert.equal(value(h,'moveFilters.state.mitigation.size'),0);assert.equal(value(h,'gsel.size'),0);
});

test('unavailable measures show the saved reason and never use root facets',()=>{
  const h=setup();h.series.measures.lnd={available:false,reason:'Missing saved columns: lnd_fc_kl',facets:[]};
  select(h,'lnd');
  assert.equal(h.element('#mUnavailable').hidden,false);
  assert.match(h.element('#mUnavailable').textContent,/Missing saved columns: lnd_fc_kl/);
  assert.equal(h.element('#mT:wrap').hidden,true);
  assert.equal(value(h,'moveFilters.rows().length'),0);
  select(h,'exposure');assert.equal(h.element('#mUnavailable').hidden,true);
});

test('unit switching updates the threshold and redraws after its selector value changes',()=>{
  const h=setup(),template=fs.readFileSync('ui/template.html','utf8');
  const size={dataset:{s:'500000'},textContent:''},all={dataset:{s:'0'}};
  const originalDollar=h.ctx.$;
  h.ctx.$=selector=>{
    const match=selector.match(/^#mSize \[data-s="([^"]+)"\]$/);
    return match?(size.dataset.s===match[1]?size:null):originalDollar(selector);
  };
  h.ctx.$$=selector=>selector==='#mSize button'?[all,size]:[];
  Object.assign(h.ctx,{bdtScale:'cr',bdtDivisor:()=>h.ctx.bdtScale==='cr'?1e7:1e5,bdtLabel:()=>h.ctx.bdtScale==='cr'?'Cr BDT':'Lac BDT',f:(n,d)=>Number(n).toFixed(d||0),syncUnitControls(){},statusSaved:false,curRep:'move',ensureReportData:()=>null,ensureRep:()=>{h.ctx.buildData();h.ctx.drawM()},window:{},localStorage:{}});
  const start=template.indexOf('function applyReportUnit('),end=template.indexOf("$$('#reportUnit [data-unit]')",start);
  vm.runInContext(template.slice(start,end),h.ctx);
  value(h,"applyReportUnit('kl',false)");
  assert.equal(size.dataset.s,'0.5');assert.equal(size.textContent,'Amount ≥ 0.5 KL');
  assert.equal(value(h,'moveRoot.now'),1.5);
  value(h,"applyReportUnit('bdt',false)");
  assert.equal(size.dataset.s,'500000');assert.equal(size.textContent,'Amount ≥ 0.05 Cr BDT');
  value(h,"applyBdtScale('lac')");assert.equal(size.textContent,'Amount ≥ 5 Lac BDT');
});

test('scoped missing saved values disclose a notice without hiding comparisons or waterfall',()=>{
  const h=setup();
  h.series.measures.stock.missing_rows={bdt:1529,kl:0};
  h.series.measures.stock.missing_detail=[{date:'2026-08-30',month:'Aug 2026',category:'Classification conflict',rsl:'> 10M',bdt:1529,kl:0}];
  select(h,'stock');
  // All categories + All RSL includes Classification conflict > 10M -> notice shown, comparisons still populated!
  assert.equal(h.element('#mUnavailable').hidden,false);
  assert.equal(h.element('#mUnavailable').className,'classification-note');
  assert.match(h.element('#mUnavailable').textContent,/1529 saved BDT values are missing in Aug 2026/);
  assert.notEqual(h.rendered.foot[3],'–');
  assert.match(h.rendered.foot[6],/hm/);
  // Filtering to Good stock excludes the missing rows -> notice disappears cleanly.
  value(h,"moveFilters.state.mitigation=new Set(['Good stock']); buildData(); drawM()");
  assert.equal(h.element('#mUnavailable').hidden,true);
});

test('initialization waits for hydration and does not decode unused projections',()=>{
  const h=harness();let stockReads=0,lndReads=0;
  h.series._overview_only=true;h.series.measures=undefined;h.ctx.initMovementDefaults();
  assert.equal(value(h,'movementDefaultsInitialized'),false);
  delete h.series._overview_only;
  h.series.measures={exposure:{available:true,facets:[]},stock:{available:true,get facets(){stockReads++;return []}},lnd:{available:true,get facets(){lndReads++;return []}}};
  h.ctx.initMovementDefaults();assert.equal(value(h,'movementDefaultsInitialized'),true);
  assert.equal(stockReads,0);assert.equal(lndReads,0);
});

const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('tests/movement_hierarchy.test.cjs','utf8');
const harness=new Function('require',source.slice(0,source.indexOf("test('actual expansion"))+'\nreturn harness;')(require);
const value=(h,expr)=>vm.runInContext(expr,h.ctx);

test('full and incremental bindings carry typed hierarchy, exact filters and cutoff',()=>{
  for(const order of ['bpt','btp'])for(const unit of ['bdt','kl']){
    const h=harness(true);
    h.start();value(h,`reportUnit='${unit}';buildData();drawM()`);if(order==='btp')h.order(order);
    h.toggle(0);h.toggle(1);
    const last=h.ctx.bindings.at(-1), [table,rows,specs,total,start,count]=last;
    assert.equal(table,'#mT');assert.equal(total,null);assert.ok(count>0);
    const child=rows[start], scoped=specs[0].scope(child);
    assert.equal(scoped.asOf,'2026-08-28');assert.equal(specs[0].lens,'exposure');
    for(const [key,v] of child.path)assert.deepEqual(Array.from(scoped.filters[key]),[v]);
    assert.deepEqual(Array.from(scoped.filters.category),['Actionable']);
    assert.match(scoped.note,/Saved snapshot context/);assert.match(scoped.note,/not traced cohorts/);
    assert.equal(specs.at(-1).scope(child).asOf,'2026-09-30');
    assert.match(specs[1].scope(child).note,/opening amount is not traced, chart ends at comparison closing date/);
    assert.doesNotMatch(specs[0].scope(child).note,/opening amount is not traced/);
    assert.deepEqual(Array.from(specs,s=>s.column),[1,2,3,4,5,6,7]);
    h.ctx.drawM();const full=h.ctx.bindings.at(-1);assert.equal(full[3].id,'total');
    assert.equal(full[2][0].scope(full[3]).label,'Total');
    const all=h.SHEETS['#mT'].rows;
    const blank=all.find(row=>row.path.some(([k,v])=>k==='town'&&v===''));
    if(blank)assert.deepEqual(Array.from(full[2][0].scope(blank).filters.town),['']);
  }
});

test('Total stock and canonical categories carry category filters cleanly and empty scopes suppress bindings',()=>{
  const h=harness();h.series.groups=['3M - 6M','> 10M'];
  for(const r of h.series.facets){r.m[0]=[r.m[0][0],null]}
  h.series.measures.stock={available:true,facets:h.series.facets.map(r=>({...r,mitigation:'Good stock'}))};
  h.start();
  value(h,"moveFilters.state.mitigation=new Set(['Non actionable']); buildData();drawM()");
  assert.equal(h.ctx.bindings.at(-1)[2].length,0);
  value(h,"moveFilters.state.mitigation=new Set(['Actionable']); buildData();drawM()");
  let specs=h.ctx.bindings.at(-1)[2],scope=specs[0].scope(h.ctx.bindings.at(-1)[3]);
  assert.deepEqual(Array.from(scope.filters.category),['Actionable']);
  assert.deepEqual(Array.from(scope.filters.rsl),['3M–6M']);
  h.element('#mMeasure').onchange({target:{value:'stock'}});
  specs=h.ctx.bindings.at(-1)[2];scope=specs[0].scope(h.ctx.bindings.at(-1)[3]);
  assert.equal(specs[0].lens,'rsl');
  assert.equal('category' in scope.filters,false);assert.equal('mitigation' in scope.filters,false);assert.equal('rsl' in scope.filters,false);
  value(h,"moveFilters.state.mitigation=new Set(['Good stock']);buildData();drawM()");
  specs=h.ctx.bindings.at(-1)[2];scope=specs[0].scope(h.ctx.bindings.at(-1)[3]);
  assert.deepEqual(Array.from(scope.filters.category),['Good stock']);
  value(h,"moveFilters.state.mitigation=new Set();buildData();drawM()");assert.equal(h.ctx.bindings.at(-1)[2].length,0);
  value(h,"delete moveFilters.state.mitigation;gsel=new Set();buildData();drawM()");assert.equal(h.ctx.bindings.at(-1)[2].length,0);
  h.series.measures.stock.available=false;assert.equal(value(h,'movementEvolutionSpecs().length'),0);
});

test('legacy raw statuses still remain exact and incompatible paths are refused',()=>{
  const h=harness();delete h.series.categories;delete h.series.measure_version;
  h.series.facets[0].mitigation='';h.series.facets[1].mitigation='Actionable - A';h.start();
  value(h,"moveFilters.state={mitigation:new Set(['', 'Actionable - A']),town:new Set(['','North'])};buildData();drawM()");
  const [,,specs,root]=h.ctx.bindings.at(-1),scope=specs[0].scope(root);
  assert.deepEqual(Array.from(scope.filters.mitigation),['','Actionable - A']);
  assert.deepEqual(Array.from(scope.filters.town),['','North']);
  assert.equal(specs[0].scope({path:[['town','Other']]}),null);
  assert.deepEqual(Array.from(specs[0].scope({path:[['town','']]}).filters.town),['']);
});

test('shared keyboard handler opens the current annotated sheet cell',()=>{
  const template=fs.readFileSync('ui/template.html','utf8'),handlers={};
  const cell={getBoundingClientRect:()=>({left:10,width:20,bottom:40})};
  const table={id:'mT',tBodies:[{rows:[{cells:[{},cell]}]}]},wrap={querySelector:()=>table};
  let shown;
  const ctx=vm.createContext({document:{addEventListener:(name,fn)=>{handlers[name]=fn}},addEventListener(){},
    $:()=>({hidden:true}),SHEETS:{'#mT':{on:true,r:0,c:0}},evolutionCells:new Map([[cell,{}]]),
    showEvolutionMenu:(...args)=>{shown=args},closeEvolutionMenu(){}});
  const begin=template.indexOf("document.addEventListener('contextmenu',e=>{const td=e.target.closest('td[data-evolution]')");
  vm.runInContext(template.slice(begin,template.indexOf('/* batch report */',begin)),ctx);
  for(const event of [{key:'ContextMenu'},{key:'F10',shiftKey:true}]){
    let prevented=false;
    handlers.keydown({...event,target:{closest:selector=>selector==='.tw'?wrap:null},preventDefault(){prevented=true}});
    assert.equal(prevented,true);assert.equal(shown[0],cell);assert.deepEqual(shown.slice(1),[20,40]);
  }
  let prevented=false;
  handlers.contextmenu({target:{closest:()=>cell},clientX:33,clientY:44,preventDefault(){prevented=true}});
  assert.equal(prevented,true);assert.deepEqual(shown,[cell,33,44]);
});

test('movement opening context keeps its note and updates subtitle units',()=>{
  const template=fs.readFileSync('ui/template.html','utf8');
  const note='Saved snapshot context; opening amount is not traced, chart ends at comparison closing date';
  const cell={closest:()=>({closest:()=>null})},dialog={open:true},label={textContent:''},size={dataset:{}};
  let unit='Cr BDT';
  const ctx=vm.createContext({evolutionCells:new Map([[cell,{lens:'exposure',label:'A',asOf:'2026-09-30',note}]]),
    evoMenuCell:cell,closeEvolutionMenu(){},unitLabel:()=>unit,
    openEvolutionDialog:(_scope,opts)=>{label.textContent=opts.subtitle},
    $:selector=>selector==='#evoDialog'?dialog:label,
    $$:selector=>selector==='#mSize button'?[{},size]:[],reportUnit:'bdt',bdtScale:'cr',
    bdtDivisor:()=>1e7,bdtLabel:()=>'Cr BDT',f:String,minStock:0});
  vm.runInContext(template.slice(template.indexOf('function showCellEvolution('),template.indexOf("\n$('#showCellEvolution').onclick")),ctx);
  vm.runInContext(template.slice(template.indexOf('function syncReportUnitLabels('),template.indexOf('function applyBdtScale(')),ctx);
  ctx.showCellEvolution();
  for(const next of ['Cr BDT','Lac BDT','KL','Cr BDT']){
    unit=next;ctx.reportUnit=next==='KL'?'kl':'bdt';ctx.syncReportUnitLabels();
    assert.equal(label.textContent,`Exposure · A · 2026-09-30 · ${note} · ${next}`);
  }
});

test('shared binder annotates only permitted body and footer cells',()=>{
  const template=fs.readFileSync('ui/template.html','utf8');
  const mkrow=()=>({cells:Array.from({length:4},()=>({dataset:{},title:'',classList:{contains:()=>false}}))});
  const body=[mkrow(),mkrow()],foot=mkrow(),el={tBodies:[{rows:body}],tFoot:{rows:[foot]}};
  const ctx=vm.createContext({$:()=>el});
  vm.runInContext(template.slice(template.indexOf('const evolutionCells=new WeakMap();'),template.indexOf('function closeEvolutionMenu(')),ctx);
  const specs=[{column:1,lens:'lnd',scope:n=>n.ok?{label:n.label}:null}];
  ctx.bindEvolutionCells('#mT',[{ok:true,label:'A'},{ok:false}],specs,{ok:true,label:'Total'});
  assert.equal(body[0].cells[2].dataset.evolution,'lnd');assert.equal(body[1].cells[2].dataset.evolution,undefined);
  assert.equal(foot.cells[2].dataset.evolution,'lnd');assert.match(body[0].cells[2].title,/Right-click/);
});

const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const template=fs.readFileSync('ui/template.html','utf8');

function harness(facets,groups=['< 3M','3M - 6M','> 10M']){
  class Element{
    constructor(){this.children=[];this.dataset={};this.classList={add(){}};this.hidden=false}
    append(...nodes){this.children.push(...nodes)}
    setAttribute(){}
  }
  const document={createElement:()=>new Element(),addEventListener(){}};
  const context=vm.createContext({document,addEventListener(){},console});
  vm.runInContext(fs.readFileSync('ui/report_filters.js','utf8'),context);
  const series={facets,groups,measures:{exposure:{available:true,facets},lnd:{available:true,facets},good_stock:{available:true,facets:[{mitigation:'Good stock'}]}}};
  const group=new context.FSNEFilters.Group({container:new Element(),rows:()=>series.measures.exposure.facets,dimensions:[...context.FSNEFilters.dimensions,{key:'mitigation',label:'Mitigation category'}],onChange(){}});
  Object.assign(context,{SERIES:series,GROUPS:[],gsel:new Set(),moveFilters:group,moveMeasure:'exposure',moveProjection:()=>series.measures.exposure,moveFacets:()=>series.measures.exposure.facets});
  const start=template.indexOf('let movementDefaultsInitialized=false;');
  const end=template.indexOf('/* Merge selected RSL',start);
  assert.ok(start>=0&&end>start);
  vm.runInContext(template.slice(start,end),context);
  return {group,context,init:()=>context.initMovementDefaults(),selected:()=>Array.from(vm.runInContext('[...gsel]',context))};
}
const labels=group=>Array.from(group.committed().mitigation).sort();

test('hydrated raw Actionable labels are an exact committed baseline with >10M excluded',()=>{
  const rows=['Actionable',' actionable - Rotation ','ACTIONABLE - TBC','Not actionable','Actionableish','',null,'Good stock'].map(mitigation=>({mitigation}));
  const h=harness([]);
  h.context.SERIES.facets=rows;h.context.SERIES.measures.exposure.facets=rows;
  h.init();
  assert.deepEqual(labels(h.group),[' actionable - Rotation ','ACTIONABLE - TBC','Actionable'].sort());
  assert.deepEqual(h.selected(),[0,1]);
  assert.equal(h.group.active,true);
  assert.equal(h.group.undo(),false);
  assert.equal(h.group.controls[3].button.dataset.active,'true');
  assert.deepEqual(Array.from(h.group.rows(),r=>r.mitigation),['Actionable',' actionable - Rotation ','ACTIONABLE - TBC']);
  const quick=require('../ui/quick_filter.js');
  const vocabulary=quick.vocabulary(h.group.defs,rows);
  const chips=quick.serialize(vocabulary,h.group.committed());
  assert.equal(chips.length,1);
  assert.equal(chips[0].dim,'mitigation');
  assert.equal(quick.countState(vocabulary,h.group.committed()),3);
});

test('clear, undo, redo and revisit preserve the user selection and RSL',()=>{
  const h=harness([{mitigation:'Actionable'},{mitigation:'Not actionable'}]);
  h.init();
  h.group.clear.onclick();
  assert.equal(h.group.active,false);
  assert.equal(h.group.rows().length,2);
  assert.equal(h.group.undo(),true);
  assert.deepEqual(labels(h.group),['Actionable']);
  assert.equal(h.group.redo(),true);
  assert.equal(h.group.active,false);
  h.init();
  assert.equal(h.group.active,false);
  assert.deepEqual(h.selected(),[0,1]);
  assert.equal(h.group.undo(),true);
  assert.deepEqual(labels(h.group),['Actionable']);
});

test('empty cohort stays restrictive and RSL selection handles missing or sole long band',()=>{
  for(const [groups,expected] of [[['>10M'],[]],[['< 3M'],[0]],[[' > 10M ','Unknown'],[1]]]){
    const h=harness([{mitigation:'Not actionable'}],groups);
    h.init();
    assert.deepEqual(labels(h.group),[]);
    assert.equal(h.group.active,true);
    assert.equal(h.group.rows().length,0);
    assert.deepEqual(h.selected(),expected);
    h.group.clear.onclick();
    assert.equal(h.group.rows().length,1);
    assert.equal(h.group.undo(),true);
    assert.equal(h.group.rows().length,0);
  }
});

test('movement initializes before quick attachment and export; net control agrees with calculation',()=>{
  const ensure=template.slice(template.indexOf('function ensureRep(k)'),template.indexOf('function renderRep(k)'));
  const order=[];
  const context=vm.createContext({initMovementDefaults:()=>order.push('defaults'),ensureQuick:()=>order.push('quick'),repDirty:{move:true},buildData:()=>order.push('build'),drawNote(){},drawScale(){},drawRsl(){},drawM(){}});
  vm.runInContext(ensure+';ensureRep("move")',context);
  assert.deepEqual(order,['defaults','quick','build']);
  const exportBody=template.slice(template.indexOf('function exportMovement(){'),template.indexOf('function exportNotActionables(){'));
  assert.match(exportBody,/function exportMovement\(\)\{\s*initMovementDefaults\(\);/);
  assert.match(template,/aria-pressed="true" data-m="net"/);
  assert.match(template,/aria-pressed="false" data-m="red"/);
  const mval=template.match(/let metric='net'[^\n]*[\s\S]*?const mval=[^\n]*;/)[0];
  const metricContext=vm.createContext({num:v=>v==null?0:v});
  assert.equal(vm.runInContext(mval+';mval({lm:100,o:70,n:10,p:.3})',metricContext),-.2);
});

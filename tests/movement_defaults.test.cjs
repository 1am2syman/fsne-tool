const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const template=fs.readFileSync('ui/template.html','utf8');

const CATEGORIES=['Actionable','Non actionable','Incorrect stock','Good stock','Classification conflict','Unclassified'];
function harness(facets,groups=['< 3M','3M - 6M','> 10M'],{canonical=true}={}){
  class Element{
    constructor(){this.children=[];this.dataset={};this.classList={add(){}};this.hidden=false}
    append(...nodes){this.children.push(...nodes)}
    setAttribute(){}
  }
  const document={createElement:()=>new Element(),addEventListener(){}};
  const context=vm.createContext({document,addEventListener(){},console});
  vm.runInContext(fs.readFileSync('ui/report_filters.js','utf8'),context);
  const series={facets,groups,measures:{exposure:{available:true,facets},lnd:{available:true,facets},stock:{available:true,facets:[{mitigation:'Good stock'}]}}};
  if(canonical){series.categories=CATEGORIES;series.measure_version=4}
  const source=()=>series.measures.exposure.facets;
  const moveMitigationOptions=()=>{
    const values=new Set(Array.isArray(series.categories)&&series.categories.length?series.categories:CATEGORIES);
    for(const row of source())if(row.mitigation!=null)values.add(String(row.mitigation));
    return [...values].map(v=>({value:v,label:v===''?'(Blanks)':v}));
  };
  const group=new context.FSNEFilters.Group({container:new Element(),rows:source,dimensions:[...context.FSNEFilters.dimensions,{key:'mitigation',label:'Mitigation category',options:moveMitigationOptions}],onChange(){}});
  Object.assign(context,{SERIES:series,GROUPS:[],gsel:new Set(),moveFilters:group,moveMeasure:'exposure',moveProjection:()=>series.measures.exposure,moveFacets:source,moveSource:source,
    MOVE_CATEGORIES:CATEGORIES,moveUsesCategories:()=>Array.isArray(series.categories)&&series.categories.length>0||series.measure_version>=4});
  const start=template.indexOf('let movementDefaultsInitialized=false;');
  const end=template.indexOf('/* Merge selected RSL',start);
  assert.ok(start>=0&&end>start);
  vm.runInContext(template.slice(start,end),context);
  return {group,context,init:()=>context.initMovementDefaults(),selected:()=>Array.from(vm.runInContext('[...gsel]',context))};
}
const labels=group=>Array.from(group.committed().mitigation).sort();

test('canonical Actionable default is committed with >10M excluded and all six categories stay available in dropdown and quick filter',()=>{
  const rows=['Actionable','Non actionable','Incorrect stock','Classification conflict'].map(mitigation=>({mitigation}));
  const h=harness([]);
  h.context.SERIES.facets=rows;h.context.SERIES.measures.exposure.facets=rows;
  h.init();
  assert.deepEqual(labels(h.group),['Actionable']);
  assert.deepEqual(h.selected(),[0,1]);
  assert.equal(h.group.active,true);
  assert.equal(h.group.undo(),false);
  assert.equal(h.group.controls[3].button.dataset.active,'true');
  assert.deepEqual(Array.from(h.group.rows(),r=>r.mitigation),['Actionable']);
  // All six canonical categories remain available even when Good stock and Unclassified have zero Exposure rows.
  assert.deepEqual(h.group.controls[3].options().map(o=>o.value),CATEGORIES);
  const quick=require('../ui/quick_filter.js');
  const vocabulary=quick.vocabulary(h.group.defs,rows);
  const chips=quick.serialize(vocabulary,h.group.committed());
  assert.equal(chips.length,1);
  assert.equal(chips[0].dim,'mitigation');
  assert.equal(quick.countState(vocabulary,h.group.committed()),1);
  // Zero-row canonical categories still resolve in quick filter and report 0 matches.
  const good=quick.compile(vocabulary,'mit:good');
  assert.equal(good.errors.length,0);
  assert.deepEqual(Array.from(good.state.mitigation),['Good stock']);
  assert.equal(quick.countState(vocabulary,good.state),0);
});

test('clear, undo, redo and revisit preserve the user selection and RSL',()=>{
  const h=harness([{mitigation:'Actionable'},{mitigation:'Non actionable'}]);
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

test('Actionable preset stays restrictive when no Actionable rows exist and RSL handles missing or sole long band',()=>{
  for(const [groups,expected] of [[['>10M'],[]],[['< 3M'],[0]],[[' > 10M ','Unknown'],[1]]]){
    const h=harness([{mitigation:'Non actionable'}],groups);
    h.init();
    assert.deepEqual(labels(h.group),['Actionable']);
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
  const metricSelect=template.match(/<select[^>]*id="mMetric"[\s\S]*?<\/select>/)[0];
  assert.match(metricSelect,/<option value="net" selected>Net change %<\/option>/);
  assert.match(metricSelect,/<option value="red">Net reduction %<\/option>/);
  const mval=template.match(/let metric='net'[^\n]*[\s\S]*?const mval=[^\n]*;/)[0];
  const metricContext=vm.createContext({num:v=>v==null?0:v});
  assert.equal(vm.runInContext(mval+';mval({lm:100,o:70,n:10,p:.3})',metricContext),-.2);
});

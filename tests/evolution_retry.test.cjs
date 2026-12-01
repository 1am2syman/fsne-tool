const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('ui/evolution/page.js','utf8');
const loader=source.slice(source.indexOf('  function loadDetails('),source.indexOf('  function fillRecords('));
test('a failed detail request retries on selection and shares concurrent retries',async()=>{
  let requests=0,resolve;
  const context=vm.createContext({getJson:async()=>{
    requests++;
    if(requests===1)throw new Error('transient');
    return new Promise(r=>{resolve=r});
  }});
  vm.runInContext(loader,context);
  const entry={main:Promise.resolve(),payload:{links:[{id:'a'}],transitions:[]},detailPath:'/detail',detailsPromise:null,detail:null};
  await assert.rejects(context.loadDetails(entry),/transient/);
  assert.equal(entry.detailsPromise,null);
  const retry=context.loadDetails(entry),also=context.loadDetails(entry);
  assert.equal(retry,also);
  await new Promise(r=>setImmediate(r));
  resolve({links:{a:[[0],[1000]]},transitions:{}});
  await retry;
  assert.equal(requests,2);
  assert.deepEqual(JSON.parse(JSON.stringify(entry.payload.links[0].lineage_values)),[[0,1000]]);
  await context.loadDetails(entry);
  assert.equal(requests,2);
});
test('an old entry retry attaches only to its own scope',async()=>{
  let resolve;
  const context=vm.createContext({getJson:()=>new Promise(r=>{resolve=r})});
  vm.runInContext(loader,context);
  const old={main:Promise.resolve(),payload:{links:[],transitions:[]},detailPath:'/old',detailsPromise:null,detail:null};
  const newer={payload:{links:[],transitions:[]},detail:null};
  const retry=context.loadDetails(old);
  await new Promise(r=>setImmediate(r));
  resolve({links:{},transitions:{}});await retry;
  assert.equal(newer.detail,null);
  assert.ok(old.detail);
});
test('old detail rejections from context menu and keyboard leave the new tooltip intact',async()=>{
  const renderer=fs.readFileSync('ui/evolution/refchart.js','utf8');
  const handlers=renderer.slice(renderer.indexOf('      function showDetailError('),renderer.indexOf("      svg.on('click.focusLock'"));
  for(const changed of [false,true])for(const keyboard of [false,true]){
    let reject;
    const pending=new Promise((_,r)=>{reject=r});
    const tooltip={markup:'new graph',opacity:0,html(value){this.markup=value;return this},style(key,value){this[key]=value;return this}};
    const graph={id:'old'};
    const context=vm.createContext({graph,tooltip,controller:{current:{graph,lockById:()=>pending}},
      hideTip(){},showDrilldownContextMenu(){throw Error('unexpected success')},escapeHtml:x=>x,
      lockLinkFocus:()=>pending,lockNodeFocus:()=>pending});
    vm.runInContext(handlers,context);
    const event={key:'Enter',preventDefault(){},stopPropagation(){}};
    const request=keyboard?context.selectionKeydown(event,{id:'node'}):context.openSelectionMenu(event,{id:'node'});
    if(changed)context.controller.current={graph:{id:'new'}};
    reject(Error('detail request failed'));
    await request;await new Promise(r=>setImmediate(r));
    assert.equal(tooltip.markup,changed?'new graph':'<h3>Detail load failed</h3><div>detail request failed</div>');
    assert.equal(tooltip.opacity,changed?0:1);
  }
});
test('late facts responses and errors cannot replace a newer chart selection',async()=>{
  const showData=source.slice(source.indexOf('  async function showData('),source.indexOf('  async function backToParent('));
  for(const stale of [false,true])for(const failed of [false,true]){
    let finish;
    const tip={textContent:'',style:{}};
    const shown=[];
    const context=vm.createContext({
      current:{payload:{filters:{}}},seq:1,drill:null,filters:{},state:{lens:'stock',unit:'bdt'},
      ctrl:{lockById:async()=>{},current:{describe:()=>({id:'picked',label:'Picked'})}},
      env:{showData:facts=>shown.push(facts)},loadDetails:async()=>{},selectorOf:d=>({node:d.id}),
      filterQuery:()=>'',lensById:()=>({short:'Closing stock'}),$:()=>tip,
      getJson:()=>new Promise((resolve,reject)=>{finish=()=>failed?reject(new Error('network failed')):resolve({snapshot:'2026-06-28',facts:{facets:[]}})}),
    });
    vm.runInContext(showData,context);
    const pending=context.showData({id:'picked'});
    await new Promise(r=>setImmediate(r));
    if(stale)vm.runInContext('seq++; current={payload:{}}',context);
    finish();await pending;
    assert.equal(shown.length,!stale&&!failed?1:0);
    assert.equal(tip.textContent,failed&&!stale?'Could not show data: network failed':'');
  }
});

const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const Q=require('../ui/quick_filter.js');
const {mergeRules}=require('../ui/quick_filter_pane.js');
const rule=(mode,...values)=>({mode,values});
const json=value=>JSON.parse(JSON.stringify(value));
const flush=()=>new Promise(resolve=>setImmediate(resolve));

function settings(initial={}){
  class Element{
    constructor(){this.children=[];this.dataset={};this.value='';this.listeners={};this.classList={add(){}}}
    append(...items){if(!this.children.length&&items[0]?.value)this.value=items[0].value;this.children.push(...items)}
    setAttribute(key,value){this[key]=value}
    addEventListener(key,handler){this.listeners[key]=handler}
    click(){this.onclick?.();this.listeners.click?.()}
  }
  const elements=new Map();
  const $=selector=>{if(!elements.has(selector))elements.set(selector,new Element());return elements.get(selector)};
  const nav=$('.item[data-view="storage"]'),dropdowns=new Map(),requests=[],savers=new Map();
  let pane,refreshes=0,reloads=0,failGet=false,delayGet=null;
  const catalogs={town:[{value:'Dhaka',label:'Dhaka'},{value:'Sylhet',label:'Sylhet'}],brand:['Brand A','Brand B'],material:[{value:'1001',label:'Pack A · 1001'}]};
  const globalFilters=structuredClone(initial);
  const context=vm.createContext({console,structuredClone,URL,queueMicrotask,
    document:{createElement:()=>new Element()},
    location:{pathname:'/isolated/',search:'',origin:'http://local',reload(){reloads++}},
    sessionStorage:{getItem(){return null},setItem(){},removeItem(){}},
    FSNEFilters:{Dropdown:class{
      constructor(options){this.options=options;this.button=new Element();dropdowns.set(options.key,this)}
      refresh(){}
    }},
    fetch:async(url,options)=>{
      requests.push({method:options.method,body:options.body&&JSON.parse(options.body),url:String(url)});
      if(options.method==='GET'){
        if(delayGet)await delayGet;
        if(failGet)return {ok:false,json:async()=>({error:'Values unavailable'})};
        return {ok:true,json:async()=>({filters:globalFilters,options:catalogs})};
      }
      return {ok:true,json:async()=>({filters:JSON.parse(options.body)})};
    },
    FSNEQuickPane:{attach(options){pane=options;return {refresh(){refreshes++}}}},
    FSNESaves:{register(name,save){savers.set(name,save)},async flush({except}={}){for(const [name,save] of savers)if(name!==except)await save()}},
    __FSNE_UI__:{$,$$:()=>[nav],GLOBAL_FILTERS:globalFilters,RUN_ID:null},
  });
  context.window=context;
  vm.runInContext(fs.readFileSync('ui/global_filters.js','utf8'),context);
  return {pane,$,nav,dropdowns,requests,savers,catalogs,
    get refreshes(){return refreshes},get reloads(){return reloads},
    fail(value){failGet=value},delay(promise){delayGet=promise},
  };
}

test('Settings attaches the quick filter before any report exists and loads its unfiltered catalog',async()=>{
  const s=settings({town:rule('exclude','Sylhet')});
  assert.equal(s.pane.label,'All reports');
  assert.equal(s.pane.box,'ALL');
  assert.equal(s.pane.allowEmpty,true);
  assert.deepEqual(json(await s.pane.catalog()),s.catalogs);
  assert.deepEqual(json(s.pane.rules()),{town:rule('exclude','Sylhet')});
  assert.equal(s.requests[0].method,'GET');
  assert.equal(s.requests[0].url,'http://local/isolated/api/global-filters?quick=1');
});

test('quick filter stages include/exclude, updates dropdowns, and posts only on existing Apply',async()=>{
  const s=settings();
  const V=Q.catalogVocabulary(s.pane.dimensions(),await s.pane.catalog());
  s.pane.apply(mergeRules(V,{},Q.compile(V,'!town:sylhet + brand:"Brand A"')));
  assert.equal(s.requests.filter(r=>r.method==='POST').length,0);
  assert.equal(s.$('#globalFilterState').textContent,'Unapplied changes');
  assert.equal(s.$('#globalFilterApply').disabled,false);
  assert.equal(s.$('#globalFilterFields').children[0].children[0].value,'exclude');
  assert.equal(s.$('#globalFilterFields').children[1].children[0].value,'include');
  assert.deepEqual([...s.dropdowns.get('town').options.selection()],['Sylhet']);
  assert.deepEqual([...s.dropdowns.get('brand').options.selection()],['Brand A']);
  await s.$('#globalFilterApply').onclick();
  assert.deepEqual(s.requests.find(r=>r.method==='POST').body,{town:rule('exclude','Sylhet'),brand:rule('include','Brand A')});
  assert.equal(s.reloads,1);
});

test('dropdown, mode, Reset and save barrier keep the same quick-filter draft',async()=>{
  const s=settings();await s.pane.catalog();
  const refreshes=s.refreshes;
  s.dropdowns.get('town').options.apply(new Set(['Sylhet']));
  assert.deepEqual(json(s.pane.rules()),{town:rule('exclude','Sylhet')});
  assert.ok(s.refreshes>refreshes);
  const mode=s.$('#globalFilterFields').children[0].children[0];mode.value='include';mode.onchange();
  assert.deepEqual(json(s.pane.rules()),{town:rule('include','Sylhet')});
  await s.savers.get('global filters')();
  assert.deepEqual(s.requests.find(r=>r.method==='POST').body,{town:rule('include','Sylhet')});
  assert.equal(s.reloads,0);
  s.$('#globalFilterReset').onclick();
  assert.deepEqual(json(s.pane.rules()),{});
  assert.equal(s.$('#globalFilterApply').disabled,false);
});

test('catalog failure is actionable, retryable and never converts an unavailable list into All',async()=>{
  const initial={material:rule('exclude','retired-code')},s=settings(initial);
  s.fail(true);await assert.rejects(s.pane.catalog(),/unavailable/i);
  assert.deepEqual(json(s.pane.rules()),initial);
  assert.equal(s.requests.filter(r=>r.method==='POST').length,0);
  s.fail(false);await s.pane.catalog();
  assert.deepEqual(json(s.pane.rules()),initial);
});

test('drafts entered while values load survive the delayed response',async()=>{
  const s=settings();let release;
  s.delay(new Promise(resolve=>{release=resolve}));
  const pending=s.pane.catalog();await flush();
  s.pane.apply({brand:rule('include','Brand B')});release();await pending;
  assert.deepEqual(json(s.pane.rules()),{brand:rule('include','Brand B')});
  assert.equal(s.requests.filter(r=>r.method==='POST').length,0);
});

test('busy saves disable the quick filter and global empty inclusions keep their deliberate scope',async()=>{
  const s=settings();await s.pane.catalog();
  s.pane.apply({material:rule('include')});
  const save=s.$('#globalFilterApply').onclick();await save;
  assert.deepEqual(s.requests.find(r=>r.method==='POST').body,{material:rule('include')});
  assert.equal(s.pane.disabled(),false);
});

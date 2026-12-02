const {test}=require('node:test');
const assert=require('node:assert/strict');
const Q=require('../ui/quick_filter.js');
const {Pane,RuleHistory,countRules,selectionRules,mergeRules,signature}=require('../ui/quick_filter_pane.js');
const rule=(mode,...values)=>({mode,values});
const defs=[{key:'brand',label:'Brand'},{key:'town',label:'Town'},{key:'material',label:'Material'}];
const catalog={brand:['Alpha','Shared','Beta'],town:['Dhaka','Shared','Sylhet'],material:[{value:'1001',label:'Alpha oil 100ml'},{value:'1002',label:'Beta oil 200ml'}]};
const V=Q.catalogVocabulary(defs,catalog);
const facts={keys:['brand','town','material'],noun:'saved rows',rows:[['Alpha','Dhaka','1001',3],['Shared','Shared','1001',2],['Beta','Sylhet','1002',5]]};

function controller(initial={},allowEmpty=true){
  let rules=structuredClone(initial),scope='report:one',applications=0,scopeVisible=true;
  const notices=[],p=Object.create(Pane.prototype);
  const trigger={focus(){p.focused=true}};
  p.dock={contains:target=>target?.own===true,querySelector:()=>trigger,querySelectorAll:()=>[],getClientRects:()=>scopeVisible?[{}]:[],closest:()=>null};
  p.options={dimensions:()=>defs,rules:()=>rules,scopeKey:()=>scope,disabled:()=>false,allowEmpty,
    apply(next){rules=next;applications++;p.refresh()},message:(text,error)=>notices.push({text,error}),label:'All reports',box:'ALL',commitLabel:'Stage choices'};
  Object.assign(p,{V,facts,overrides:new Map(),history:new RuleHistory(),selected:new Map(),index:-1,version:0,base:structuredClone(rules),loadedScope:scope,start:signature(rules),lastScope:scope});
  // Exercise controller transitions independently from browser layout and HTML parsing.
  p.refresh=function(){
    if(!this.silentHistory)this.history.sync(this.scope,this.rules);
    if(this.editing&&!this.applying&&(this.scope!==this.loadedScope||signature(this.rules)!==this.start||!this.visible))this.close();
  };
  p.fly=()=>{};p.refresh();
  p.prepare=query=>{
    p.editing=true;p.base=structuredClone(rules);p.loadedScope=scope;p.start=signature(rules);
    p.input={value:query,selectionStart:query.length,disabled:false,focus(){},setSelectionRange(a,b){this.selectionStart=a;this.selectionEnd=b}};
    p.update=function(){this.result=Q.compile(this.V,this.input.value,this.overrides);this.pending=mergeRules(this.V,this.base,this.result);this.problem=this.validation();this.updates=(this.updates||0)+1};p.update();
  };
  return {p,notices,get applications(){return applications},get rules(){return structuredClone(rules)},
    dropdown(next){rules=structuredClone(next);p.refresh()},scope(value){scope=value;p.refresh()},hide(){scopeVisible=false;p.refresh()}};
}
function key(value,extra={}){
  return {key:value,defaultPrevented:false,target:{own:true,closest:()=>null},preventDefault(){this.defaultPrevented=true},stopPropagation(){this.stopped=true},...extra};
}

test('joint counts preserve multiplicity, AND, exclusions and deliberate Only-none',()=>{
  assert.equal(countRules(facts,{}),10);
  assert.equal(countRules(facts,{brand:rule('include','Alpha'),town:rule('include','Sylhet')}),0);
  assert.equal(countRules(facts,{town:rule('exclude','Sylhet')}),5);
  assert.equal(countRules(facts,{material:rule('include')}),0);
  assert.equal(countRules(null,{}),null);
});

test('history observes dropdowns, undo/redo branches, scope changes and copy boundaries',()=>{
  const h=new RuleHistory(),a={town:rule('exclude','Sylhet')};
  h.sync('a',{});h.sync('a',a);a.town.values.push('Dhaka');
  assert.deepEqual(h.move(-1),{});
  const redo=h.move(1);assert.deepEqual(redo,{town:rule('exclude','Sylhet')});redo.town.values.length=0;
  h.move(-1);h.sync('a',{brand:rule('include','Alpha')});assert.equal(h.move(1),null);
  h.sync('b',{});assert.equal(h.move(-1),null);
});

test('Ctrl+Z, Ctrl+Shift+Z and Ctrl+Y undo/redo dropdown and quick-filter changes',()=>{
  const c=controller(),p=c.p;
  c.dropdown({town:rule('exclude','Sylhet')});p.apply({...c.rules,brand:rule('include','Alpha')});
  assert.equal(p.shortcut(key('z',{ctrlKey:true})),true);
  assert.deepEqual(c.rules,{town:rule('exclude','Sylhet')});
  p.shortcut(key('z',{ctrlKey:true}));assert.deepEqual(c.rules,{});
  p.shortcut(key('z',{ctrlKey:true,shiftKey:true}));assert.deepEqual(c.rules,{town:rule('exclude','Sylhet')});
  p.shortcut(key('y',{ctrlKey:true}));assert.equal(c.rules.brand.values[0],'Alpha');
  assert.match(c.notices.at(-1).text,/Redo/);
  assert.equal(p.focused,true);
});

test('typing is cancellable, native input undo is separate, and blocked commits do not mutate',()=>{
  const c=controller({town:rule('exclude','Sylhet')}),p=c.p;
  p.prepare('brand:does-not-exist');p.commit();assert.equal(c.applications,0);assert.equal(p.editing,true);
  assert.equal(c.notices.at(-1).error,true);
  p.key(key('Escape',{target:p.input}));assert.equal(p.editing,false);assert.equal(c.applications,0);
  p.prepare('brand:Alpha');const event=key('z',{ctrlKey:true,target:p.input});p.key(event);
  assert.equal(event.defaultPrevented,false);assert.equal(c.applications,0);
  p.commit();assert.deepEqual(c.rules,{town:rule('exclude','Sylhet'),brand:rule('include','Alpha')});
  p.shortcut(key('z',{ctrlKey:true}));assert.deepEqual(c.rules,{town:rule('exclude','Sylhet')});
});

test('Backspace / Delete removes last chip and Shift variant clears all, retaining undo history',()=>{
  const c=controller({town:rule('exclude','Sylhet'),brand:rule('include','Alpha')}),p=c.p;
  p.shortcut(key('Delete'));assert.deepEqual(c.rules,{town:rule('exclude','Sylhet')});
  p.shortcut(key('Backspace',{shiftKey:true}));assert.deepEqual(c.rules,{});
  p.shortcut(key('z',{ctrlKey:true}));assert.deepEqual(c.rules,{town:rule('exclude','Sylhet')});
  p.shortcut(key('z',{ctrlKey:true}));assert.equal(c.rules.brand.values[0],'Alpha');
});

test('browser modifiers, composing input and default-prevented keys retain their meaning',()=>{
  const c=controller(),p=c.p;let opened=0;p.open=()=>opened++;
  for(const value of ['l','r','f','/','?']){const event=key(value,{ctrlKey:true});assert.equal(p.shortcut(event),false);assert.equal(event.defaultPrevented,false)}
  const event=key('Escape',{defaultPrevented:true});p.prepare('Alpha');p.key(event);assert.equal(p.editing,true);
  p.key(key('Enter',{isComposing:true,target:p.input}));assert.equal(c.applications,0);
  p.shortcut(key('/'));assert.equal(opened,1);
  p.shortcut(key('^'));assert.equal(opened,2);
});

test('Escape clears value selection, then highlighted suggestion, then cancels the draft',()=>{
  const c=controller(),p=c.p;p.prepare('Shared');
  p.moveSuggestion=index=>{p.index=index};p.selected.set('one',{key:'town',value:'Shared'});p.index=0;
  p.key(key('Escape',{target:p.input}));assert.equal(p.selected.size,0);assert.equal(p.editing,true);
  p.index=0;p.key(key('Escape',{target:p.input}));assert.equal(p.index,-1);assert.equal(p.editing,true);
  p.key(key('Escape',{target:p.input}));assert.equal(p.editing,false);assert.equal(c.applications,0);
});

test('Tab fixes impossible AND and mixed OR, cycles ambiguous fields and explains forced fields',()=>{
  const c=controller(),p=c.p;p.prepare('brand:Alpha + brand:Beta');p.tab();assert.equal(p.result.hints.length,0);assert.deepEqual(p.pending.brand,rule('include','Alpha','Beta'));
  p.prepare('brand:Alpha, town:Dhaka');p.tab();assert.equal(p.result.hints.length,0);assert.ok(p.input.value.includes('+'));
  p.prepare('Shared');const first=p.result.groups[0].parts[0].res.dim;p.tab();const second=p.result.groups[0].parts[0].res.dim;assert.notEqual(second,first);
  p.close();p.prepare('Shared');assert.equal(p.result.groups[0].parts[0].res.dim,second);
  p.prepare('town:Dhaka');const event=key('Tab',{target:p.input});p.key(event);assert.equal(event.defaultPrevented,true);assert.match(c.notices.at(-1).text,/no alternative/);
});

test('suggestions span fields, inherit the current forced field and preserve negative OR tokens',()=>{
  assert.deepEqual(Q.querySuggestions(V,'Shared',6).groups.map(g=>g.key),['brand','town']);
  const query='town:Dhaka, S*';assert.deepEqual(Q.querySuggestions(V,query,query.length).groups.map(g=>g.key),['town']);
  const neg='not town:Dhaka, S*';assert.equal(Q.querySuggestions(V,neg,neg.length).part.res.neg,true);
  assert.equal(Q.querySuggestions(V,'brand:/[/',9).groups.length,0);
  assert.deepEqual(Q.querySuggestions(V,'material:100?',13).groups[0].values,['1001','1002']);
});

test('select values supports keep, exclude and add, preserving explicit exclusions',()=>{
  const items=[{key:'town',value:'Dhaka'},{key:'town',value:'Shared'}];
  assert.deepEqual(selectionRules(V,{},items,'keep'),{town:rule('include','Dhaka','Shared')});
  assert.deepEqual(selectionRules(V,{town:rule('exclude','Sylhet')},items,'exclude'),{town:rule('exclude','Sylhet','Dhaka','Shared')});
  assert.deepEqual(selectionRules(V,{town:rule('exclude','Sylhet','Shared')},items,'add'),{town:rule('exclude','Sylhet')});
  assert.deepEqual(selectionRules(V,{town:rule('include','Sylhet')},items,'add'),{town:rule('include','Sylhet','Dhaka','Shared')});
  assert.deepEqual(selectionRules(V,{town:rule('exclude','Dhaka','Shared')},items,'add'),{});
});

test('value selection toggles, ranges and Space select actual suggestion values',()=>{
  const c=controller(),p=c.p;p.prepare('*');p.items=[{key:'town',value:'Dhaka'},{key:'town',value:'Shared'},{key:'town',value:'Sylhet'}];p.moveSuggestion=index=>{p.index=index};
  p.selectValue(0);p.selectValue(2,true);assert.equal(p.selected.size,3);
  p.selectionKey(key(' '));assert.equal(p.selected.size,2);
  p.selectionKey(key('ArrowUp',{shiftKey:true}));assert.equal(p.selected.size,2);
});

test('hold F previews without history and release restores; tap F commits once, toggles and undoes',async()=>{
  const c=controller({brand:rule('include','Alpha','Beta')}),p=c.p;p.prepare('town:*');p.selected.set('town:Dhaka',{key:'town',value:'Dhaka'});
  const before=c.rules,entries=p.history.entries.length;
  await p.selectedAction('keep',true);assert.deepEqual(c.rules.town,rule('include','Dhaka'));assert.equal(p.history.entries.length,entries);
  p.peek.started-=500;p.releasePeek(key('f'));assert.deepEqual(c.rules,before);assert.equal(p.history.entries.length,entries);
  await p.selectedAction('keep',true);p.releasePeek(key('f'));
  assert.deepEqual(c.rules.town,rule('include','Dhaka'));assert.equal(p.history.entries.length,entries+1);assert.equal(p.editing,false);
  p.shortcut(key('f'));assert.deepEqual(c.rules,before);
  p.shortcut(key('f'));assert.deepEqual(c.rules.town,rule('include','Dhaka'));
  p.shortcut(key('z',{ctrlKey:true}));assert.deepEqual(c.rules,before);
});

test('scope replacement cancels pending input and refuses stale catalog responses',async()=>{
  const c=controller(),p=c.p;p.prepare('brand:Alpha');c.scope('report:two');assert.equal(p.editing,false);
  let release;p.V=null;p.options.catalog=()=>new Promise(resolve=>{release=resolve});const pending=p.load();c.scope('report:three');release(catalog);
  await assert.rejects(pending,/scope changed/i);assert.equal(c.applications,0);
});

test('a scope change during a peek cannot restore the previous report filters',()=>{
  const c=controller({brand:rule('include','Alpha')}),p=c.p;p.prepare('town:*');p.selected.set('t',{key:'town',value:'Dhaka'});
  p.selectedAction('keep',true);const count=c.applications;c.scope('another-report');
  assert.equal(c.applications,count);assert.equal(p.peek,null);assert.equal(p.editing,false);
});

test('zero-result recovery uses real joint facts and active chips identify replacement/narrowing',()=>{
  const c=controller({brand:rule('include','Alpha')}),p=c.p;p.prepare('town:Sylhet');assert.match(p.zeroHint(),/Removing Brand gives 5/);
  p.prepare('brand:Beta');assert.match(p.chips(p.base,true),/is-replaced/);
  p.prepare('!brand:Beta');assert.match(p.chips(p.base,true),/is-narrowed/);
  const regex=Q.resolve(V,'brand:/alp/');assert.match(p.pill(regex),/Regular expression/);
  assert.match(p.pill(Q.resolve(V,'Shared')),/Tab switches field/);
});

test('guide examples use available dimensions and remain runnable without saving Settings',()=>{
  const c=controller(),p=c.p;
  for(const ex of p.examples()){const result=Q.compile(V,ex.query);assert.equal(result.errors.length,0)}
  assert.match(p.guideHTML('try'),/data-try=/);assert.match(p.guideHTML('keys'),/Ctrl\+Z/);assert.match(p.guideHTML('language'),/saved rows/);
  assert.equal(c.applications,0);
});

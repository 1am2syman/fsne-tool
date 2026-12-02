/* Catalog-backed ƒx editor. Adapters own page state and persistence; this controller
 * owns cancellable input, value selection and history within each inherited scope. */
(function(root,Q){
'use strict';
const copy=rules=>Object.fromEntries(Object.entries(rules).map(([key,r])=>[key,{mode:r.mode,values:[...r.values]}]));
const signature=rules=>JSON.stringify(Object.entries(rules).sort().map(([key,r])=>[key,r.mode,[...r.values].sort()]));
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>`&#${c.charCodeAt(0)};`);
const isMac=/Mac|iPhone|iPad/.test(root.navigator?.platform||'');
const modLabel=isMac?'⌘':'Ctrl';
const typeable=/^[\p{L}\p{N}"!^*]$/u;
function mergeRules(V,base,result){
  const rules=copy(base);
  for(const [key,op] of Object.entries(result.ops)){
    if(op.hasPos)rules[key]={mode:'include',values:[...(result.state[key]??V.dims.get(key).allVals)]};
    else if(op.hasNeg){
      const old=rules[key];
      rules[key]=old?.mode==='include'
        ?{mode:'include',values:old.values.filter(value=>!op.neg.has(value))}
        :{mode:'exclude',values:[...new Set([...(old?.values||[]),...op.neg])]};
    }
  }
  return rules;
}
function queryToken(key,value,negative){
  const literal=value===''?'(Blanks)':String(value);
  const term=literal.includes('"')?`/^${literal.replace(/[.*+?^${}()|[\]\\/]/g,'\\$&')}$/`:`"${literal}"`;
  return `${negative?'!':''}${key}:${term}`;
}
function ruleText(key,rule){return rule.values.map(v=>queryToken(key,v,rule.mode==='exclude')).join(', ')}
function ruleChips(defs,rules,V){
  return defs.filter(d=>rules[d.key]).map(def=>{
    const rule=rules[def.key],names=rule.values.map(v=>Q.valueLabel(V,def.key,v));
    return {key:def.key,negative:rule.mode==='exclude',label:`${rule.mode==='exclude'?'Not ':''}${def.label}: ${names[0]||'none'}${names.length>1?` +${names.length-1}`:''}`,title:names.join(', ')};
  });
}
/** External dropdown changes and quick-filter commits enter the same scope-local history. */
class RuleHistory{
  constructor(){this.scope=null;this.entries=[];this.index=-1}
  sync(scope,rules){
    if(scope!==this.scope){this.scope=scope;this.entries=[copy(rules)];this.index=0;return}
    if(signature(this.entries[this.index])===signature(rules))return;
    this.entries.splice(this.index+1);this.entries.push(copy(rules));
    if(this.entries.length>100)this.entries.shift();
    this.index=this.entries.length-1;
  }
  move(direction){
    const next=this.index+direction;
    if(next<0||next>=this.entries.length)return null;
    this.index=next;return copy(this.entries[next]);
  }
}
/** Counts use joint dimension tuples with multiplicity, never independent catalog sizes. */
function countRules(facts,rules){
  if(!facts)return null;
  const tests=Object.entries(rules).map(([key,r])=>({column:facts.keys.indexOf(key),include:r.mode==='include',values:new Set(r.values)}));
  let total=0;
  for(const row of facts.rows){
    if(tests.every(t=>t.column<0||t.values.has(row[t.column])===t.include))total+=row[facts.keys.length];
  }
  return total;
}
function selectionRules(V,base,items,kind){
  const rules=copy(base),selected=new Map();
  for(const item of items){if(!selected.has(item.key))selected.set(item.key,new Set());selected.get(item.key).add(item.value)}
  for(const [key,values] of selected){
    const old=rules[key];
    if(kind==='keep')rules[key]={mode:'include',values:[...values]};
    else if(kind==='exclude')rules[key]=old?.mode==='include'
      ?{mode:'include',values:old.values.filter(v=>!values.has(v))}
      :{mode:'exclude',values:[...new Set([...(old?.values||[]),...values])]};
    else if(old?.mode==='exclude')rules[key]={mode:'exclude',values:old.values.filter(v=>!values.has(v))};
    else rules[key]={mode:'include',values:[...new Set([...(old?.values||V.dims.get(key).allVals),...values])]};
    if(rules[key].mode==='exclude'&&!rules[key].values.length)delete rules[key];
  }
  return rules;
}
const setHTML=(el,markup)=>{const range=document.createRange();range.selectNodeContents(el);el.replaceChildren(range.createContextualFragment(markup))};
const panes=[];
let active=null,contextPane=null,measureCtx=null;
class Pane{
  constructor(options){
    this.options=options;this.dock=options.container;this.version=0;this.V=null;
    this.overrides=new Map();this.history=new RuleHistory();this.selected=new Map();this.index=-1;
    this.dock.classList.add('qf-pane-dock');
    this.dock.addEventListener('click',event=>this.click(event));
    this.dock.addEventListener('keydown',event=>this.key(event));
    this.dock.addEventListener('focusin',()=>{contextPane=this});
    this.dock.addEventListener('focusout',()=>this.blur());
    root.FSNEQuick.registerGuide?.({visible:()=>this.visible&&(!document.querySelector('dialog[open]')||this.dock.closest('dialog[open]')),
      load:()=>this.load(),html:tab=>this.guideHTML(tab),tryStep:i=>this.tryStep(i)});
    panes.push(this);this.refresh();
  }
  get defs(){return this.options.dimensions()}
  get rules(){return this.options.rules()}
  get scope(){return this.options.scopeKey()}
  get visible(){return this.dock.getClientRects().length>0&&!this.dock.closest('[hidden]')}
  get disabled(){return Boolean(this.options.disabled?.())}
  notify(text,error=false){this.options.message(text,error)}
  chips(rules,editing=false){
    const V=this.V||Q.catalogVocabulary(this.defs,{});
    const html=ruleChips(this.defs,rules,V).map(c=>{
      const op=editing&&this.result?.ops[c.key],effect=op?(op.hasPos?'replaced':'narrowed'):'';
      const title=`${c.title}${effect?` — ${effect} by query above`:' — click to edit'}`;
      return `<span class="qf-chip${c.negative?' neg':''}${effect?` is-${effect}`:''}" data-pane-edit="${esc(c.key)}" title="${esc(title)}">${esc(c.label)}<button type="button" data-pane-remove="${esc(c.key)}" aria-label="Remove ${esc(c.label)}">×</button></span>`;
    }).join('');
    return html+(Object.keys(rules).length?`<button type="button" class="qf-chip qf-clear" data-pane-clear title="Clear filters (Shift+Backspace)">${editing?'Clear active':'Clear'}</button>`:'');
  }
  refresh(){
    const scope=this.scope,rules=this.rules;
    if(!this.silentHistory)this.history.sync(scope,rules);
    if(this.last&&!this.applying&&signature(rules)!==signature(this.last.on?this.last.after:this.last.before))this.last=null;
    if(scope!==this.lastScope){this.V=null;this.facts=null;this.overrides.clear();this.last=null;this.lastScope=scope}
    if(this.editing&&!this.applying&&(scope!==this.loadedScope||signature(rules)!==this.start||this.disabled||!this.visible))this.close();
    if(this.editing)return;
    this.dock.classList.remove('is-editing');
    setHTML(this.dock,`<div class="fx"><span class="nb">${esc(this.options.box)}</span><span class="fi">ƒx</span><div class="qf" role="button" tabindex="${this.disabled?'-1':'0'}" aria-disabled="${this.disabled}" aria-label="${esc(this.options.label)} quick filter">${this.chips(rules)||'<span class="qf-ph">quick filter · type a name or /regex/</span>'}</div><span class="qf-pane-key"><kbd>/</kbd><button type="button" class="qf-pane-help" aria-label="Quick filter guide" title="Quick filter guide (?)" data-pane-guide>?</button></span></div>`);
    this.dock.setAttribute('aria-busy',String(this.disabled));
  }
  async load(){
    const scope=this.scope,dimensions=JSON.stringify(this.defs.map(d=>d.key));
    if(this.V&&this.catalogScope===scope&&this.catalogDims===dimensions)return;
    const catalog=await this.options.catalog();
    if(scope!==this.scope||dimensions!==JSON.stringify(this.defs.map(d=>d.key)))throw Error('Filter scope changed');
    this.V=Q.catalogVocabulary(this.defs,catalog);this.facts=catalog.quick||null;
    this.catalogScope=scope;this.catalogDims=dimensions;
  }
  click(event){
    if(this.disabled)return;
    contextPane=this;
    if(event.target.closest('[data-pane-guide]')){root.FSNEQuick.openGuide();return}
    if(event.target.closest('[data-pane-fix]')){this.tab();this.input.focus();return}
    const remove=event.target.closest('[data-pane-remove]'),clear=event.target.closest('[data-pane-clear]'),chip=event.target.closest('[data-pane-edit]');
    if(remove||clear){
      event.stopPropagation();const rules=copy(this.editing?this.base:this.rules);
      if(clear)for(const key of Object.keys(rules))delete rules[key];else delete rules[remove.dataset.paneRemove];
      if(this.editing){this.base=rules;this.update();this.input.focus()}
      else this.apply(rules,clear?'Cleared all filters':`Removed ${remove.dataset.paneRemove}`);
      return;
    }
    if(this.editing){
      if(event.target.closest('[data-pane-cancel]'))this.close(true);
      else if(event.target.closest('[data-pane-commit]'))this.commit();
      else if(chip)this.editChip(chip.dataset.paneEdit);
    }else this.open(chip?.dataset.paneEdit);
  }
  async open(key,append=''){
    if(this.disabled)return;
    if(this.editing){this.input?.focus();return}
    active?.close();this.dock.dispatchEvent(new Event('pointerdown',{bubbles:true}));
    active=contextPane=this;this.editing=true;this.start=signature(this.rules);this.base=copy(this.rules);this.loadedScope=this.scope;
    const version=++this.version;this.selected.clear();this.anchor=null;this.index=-1;
    this.dock.classList.add('is-editing');
    setHTML(this.dock,`<div class="fx qf-pane-editor"><span class="qf-nb">${esc(this.options.box)}</span><span class="qf-fi">ƒx</span><div class="qf-edit"><input class="qf-input" aria-label="${esc(this.options.label)} quick filter query" autocomplete="off" spellcheck="false" placeholder="Loading filter values…" disabled><div class="qf-pills" aria-live="polite"><span class="qf-tip">Loading filter values…</span></div><div class="qf-active" hidden></div></div><div class="qf-readout"><b>${esc(this.options.label)}</b><button type="button" data-pane-commit disabled>${esc(this.options.commitLabel)}</button></div><button class="qf-pane-close" type="button" data-pane-cancel aria-label="Cancel quick filter">×</button></div>`);
    this.input=this.dock.querySelector('.qf-input');this.pills=this.dock.querySelector('.qf-pills');this.activeEl=this.dock.querySelector('.qf-active');this.readout=this.dock.querySelector('.qf-readout b');this.commitButton=this.dock.querySelector('[data-pane-commit]');
    this.dock.querySelector('[data-pane-cancel]').focus({preventScroll:true});
    try{
      await this.load();
      if(!this.editing||version!==this.version)return;
      if(this.scope!==this.loadedScope||signature(this.rules)!==this.start){this.close();return}
      this.input.disabled=false;this.input.placeholder=`${this.defs.map(d=>d.label).join(', ')} · , / or · + / and · ! / not · *wild* · /regex/`;
      this.input.oninput=()=>{this.index=-1;this.anchor=null;this.selected.clear();this.update()};
      this.input.onclick=()=>this.suggest();
      this.input.onkeyup=event=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(event.key))this.suggest()};
      this.input.onscroll=()=>this.position();
      this.input.value=append;
      if(key)this.editChip(key);else this.update();
      this.input.focus({preventScroll:true});
    }catch(error){if(this.editing&&version===this.version)this.pills.textContent=error.message||'Could not load filter values. Close and try again.'}
  }
  editChip(key){
    const rule=this.base[key];if(!rule||!this.V)return;
    if(!rule.values.length){this.input.focus();return}
    const query=ruleText(key,rule);delete this.base[key];
    this.input.value=[this.input.value.trim(),query].filter(Boolean).join(' + ');
    this.update();this.input.focus({preventScroll:true});this.input.setSelectionRange(this.input.value.length-query.length,this.input.value.length);
  }
  validation(){
    const invalid=this.result.groups.flatMap(g=>g.parts).find(p=>['none','error'].includes(p.res.kind));
    const empty=!this.options.allowEmpty&&Object.entries(this.pending).find(([key,r])=>this.result.ops[key]&&(r.mode==='include'?!r.values.length:this.V.dims.get(key).allVals.length>0&&this.V.dims.get(key).allVals.every(v=>r.values.includes(v))));
    return this.result.errors[0]?.label||this.result.hints[0]?.text||invalid?.res.label||(empty?`Nothing is left for ${Q.dimLabel(this.V,empty[0])} — change the query`:'');
  }
  pill(res,mixed){
    const error=['none','error'].includes(res.kind),multi=(res.vals?.size||0)>1;
    const alternatives=res.others&&!res.force?Object.entries(res.others).map(([key,n])=>`${n} ${Q.dimLabel(this.V,key)}`).join(', '):'';
    const dim=res.dim?`<em>${esc(Q.dimLabel(this.V,res.dim))}${multi?' ▾':''}:</em> `:'';
    return `<span class="qf-pill${error||mixed?' err':res.neg?' neg':''}" title="${esc(res.detail||'')}">${res.neg&&!error?'NOT ':''}${dim}${esc(res.label||res.core)}${res.typo?' <em title="Matched despite a typo">~</em>':''}${res.mode==='regex'?' <em title="Regular expression match">re</em>':''}${alternatives?` <em title="Tab switches field">⇥ ${esc(alternatives)}</em>`:''}</span>`;
  }
  zeroHint(){
    if(countRules(this.facts,this.pending)!==0)return '';
    let best=null;
    for(const key of Object.keys(this.pending)){
      const rules=copy(this.pending);delete rules[key];const count=countRules(this.facts,rules);
      if(count&&(!best||count>best.count))best={key,count};
    }
    return `No ${this.facts.noun} match.${best?` Removing ${Q.dimLabel(this.V,best.key)} gives ${best.count.toLocaleString('en-US')}.`:''}`;
  }
  update(){
    if(!this.V||!this.editing)return;
    this.result=Q.compile(this.V,this.input.value,this.overrides);this.pending=mergeRules(this.V,this.base,this.result);
    this.problem=this.validation();this.commitButton.disabled=Boolean(this.problem);
    let html=this.result.groups.filter(g=>g.parts.length).map(g=>g.parts.map(({res})=>this.pill(res,g.mixed)).join('<span class="qf-op">or</span>')).join('<span class="qf-op">AND</span>');
    for(const hint of this.result.hints)html+=`<span class="qf-hint">⚠ ${esc(hint.text)} <kbd>Tab</kbd> <button type="button" data-pane-fix>${hint.type==='onedim'?'use “,” instead':'split with “+”'}</button></span>`;
    if(this.problem&&!this.result.hints.length)html+=`<span class="qf-hint">${esc(this.problem)}</span>`;
    const zero=this.zeroHint();if(zero&&!this.result.errors.length)html+=`<span class="qf-hint">${esc(zero)}</span>`;
    setHTML(this.pills,html||`<span class="qf-tip">Names, wildcards or /regex/ · <kbd>Enter</kbd> ${esc(this.options.commitLabel.toLowerCase())} · <kbd>Esc</kbd> cancel</span>`);
    this.activeEl.hidden=!Object.keys(this.base).length;setHTML(this.activeEl,`<span class="qf-active-lbl">Active</span>${this.chips(this.base,true)}`);
    const count=countRules(this.facts,this.pending),total=countRules(this.facts,{});
    this.readout.textContent=count===null?`${Object.keys(this.pending).length} filters · ${this.options.label}`:`${count.toLocaleString('en-US')} of ${total.toLocaleString('en-US')} ${this.facts.noun}`;
    this.suggest();
  }
  suggest(){
    if(!this.input||!this.editing||this.input.disabled)return;
    const found=Q.querySuggestions(this.V,this.input.value,this.input.selectionStart,this.overrides);
    this.suggestPart=found.part;this.items=[];let html='';
    for(const group of found.groups){
      html+=`<div class="qf-sg-h"><span>${esc(Q.dimLabel(this.V,group.key))}</span><span>${group.values.length} matches${found.mode?` · ${found.mode}`:''}</span></div>`;
      for(const value of group.values.slice(0,group.key==='parent'?6:4)){
        const index=this.items.length,item={part:found.part,key:group.key,value,negative:found.part.res.neg,label:Q.valueLabel(this.V,group.key,value)};
        this.items.push(item);
        const count=countRules(this.facts,{[item.key]:{mode:'include',values:[value]}});
        html+=`<div class="qf-sg-i" role="option" aria-selected="false" data-pane-pick="${index}"><span>${esc(item.label)}</span>${count===null?'':`<small>${count.toLocaleString('en-US')} ${esc(this.facts.noun)}</small>`}</div>`;
      }
    }
    if(!this.items.length){this.hideSuggestions();return}
    if(!this.popup){
      this.popup=document.createElement('div');this.popup.className='qf-sugg qf-pane-sugg';this.popup.tabIndex=0;this.popup.setAttribute('role','listbox');this.popup.setAttribute('aria-label','Quick filter suggestions');this.popup.setAttribute('aria-multiselectable','true');
      this.popup.onmousedown=event=>this.suggestionClick(event);
      this.popup.onkeydown=event=>this.key(event);this.popup.onkeyup=event=>this.releasePeek(event);this.popup.onfocusout=()=>this.blur();
    }
    const layer=this.dock.closest('dialog[open]')||document.body;if(this.popup.parentNode!==layer)layer.append(this.popup);
    setHTML(this.popup,`${html}<div class="qf-sg-f"><span><kbd>↑</kbd><kbd>↓</kbd> pick</span><span><kbd>Enter</kbd><span data-pane-enter> apply</span></span><span><kbd>Tab</kbd> field / fix</span><span><kbd>Esc</kbd> cancel</span></div><div class="qf-sg-f" data-pane-selection>${modLabel}+click selects · <kbd>F</kbd> keep · <kbd>X</kbd> exclude · <kbd>+</kbd> add</div>`);
    this.popup.hidden=false;this.moveSuggestion(Math.min(this.index,this.items.length-1));this.position();
  }
  partAtCaret(){return this.result.groups.flatMap(g=>g.parts).find(p=>this.input.selectionStart>=p.start&&this.input.selectionStart<=p.end)}
  tab(){
    const hint=this.result.hints[0];
    if(hint){
      this.input.value=hint.type==='onedim'?Q.mergeFix(this.input.value,hint.first,hint.second):Q.splitFix(this.V,this.input.value,hint.group,this.overrides);
      this.input.setSelectionRange(this.input.value.length,this.input.value.length);
      this.notify(hint.type==='onedim'?'Changed “+” to “,” — either value now matches':'Split into separate “+” groups');
    }else{
      const resolved=this.partAtCaret()?.res;
      if(!resolved?.others||resolved.force){this.notify('Tab switches the field of a word or pattern; this one has no alternative');return}
      const keys=this.V.order.filter(key=>key===resolved.dim||Object.hasOwn(resolved.others,key));
      if(keys.length<2){this.notify(`“${resolved.word}” only matches ${Q.dimLabel(this.V,resolved.dim)}`);return}
      const next=keys[(keys.indexOf(resolved.dim)+1)%keys.length];this.overrides.set(resolved.key||Q.norm(resolved.word),next);
      this.notify(`“${resolved.word}” now means ${Q.dimLabel(this.V,next)}`);
    }
    this.index=-1;this.update();
  }
  position(){
    if(!this.popup||this.popup.hidden)return;
    const input=this.input.getBoundingClientRect(),bar=this.dock.querySelector('.fx').getBoundingClientRect();
    if(!measureCtx)measureCtx=document.createElement('canvas').getContext('2d');
    measureCtx.font=getComputedStyle(this.input).font;
    const offset=measureCtx.measureText(this.input.value.slice(0,this.suggestPart?.start||0)).width-this.input.scrollLeft;
    this.popup.style.left=`${Math.max(8,Math.min(input.left+offset,innerWidth-448))}px`;this.popup.style.top=`${bar.bottom+4}px`;
    this.popup.style.maxHeight=`${Math.max(100,Math.min(360,innerHeight-bar.bottom-16))}px`;
  }
  hideSuggestions(){if(this.popup)this.popup.hidden=true;this.items=[];this.index=-1}
  moveSuggestion(index){
    this.index=index;
    this.popup?.querySelectorAll('[data-pane-pick]').forEach((el,i)=>{
      el.classList.toggle('on',i===index);el.setAttribute('aria-selected',String(i===index||this.selected.has(this.itemKey(this.items[i]))));
      if(i===index)el.scrollIntoView({block:'nearest'});
    });
    const hint=this.popup?.querySelector('[data-pane-enter]');if(hint)hint.textContent=index>=0?' use pick':' apply';
  }
  pick(index){
    const item=this.items[index];if(!item)return;
    const token=queryToken(item.key,item.value,item.negative),lead=item.part.raw.match(/^\s*/)[0],tail=item.part.raw.match(/\s*$/)[0];
    const text=`${lead}${token}${tail}`;
    this.input.value=this.input.value.slice(0,item.part.start)+text+this.input.value.slice(item.part.end);
    const caret=item.part.start+text.length;this.input.setSelectionRange(caret,caret);this.index=-1;this.selected.clear();this.update();this.input.focus();
  }
  itemKey(item){return item?`${item.key}\0${item.value}`:''}
  suggestionClick(event){
    const option=event.target.closest('[data-pane-pick]');if(!option)return;
    event.preventDefault();const index=+option.dataset.panePick;
    if(event.ctrlKey||event.metaKey||event.altKey||event.shiftKey){this.selectValue(index,event.shiftKey);this.popup.focus({preventScroll:true})}
    else this.pick(index);
  }
  selectValue(index,range=false){
    if(!this.items[index])return;
    if(range&&this.anchor!=null){
      this.selected.clear();for(let i=Math.min(index,this.anchor);i<=Math.max(index,this.anchor);i++)this.selected.set(this.itemKey(this.items[i]),this.items[i]);
    }else{
      const item=this.items[index],key=this.itemKey(item);if(this.selected.has(key))this.selected.delete(key);else this.selected.set(key,item);
    }
    this.anchor=index;this.moveSuggestion(index);
    const hint=this.popup?.querySelector('[data-pane-selection]');
    const count=countRules(this.facts,selectionRules(this.V,this.rules,[...this.selected.values()],'keep'));
    if(hint)hint.textContent=`${this.selected.size} selected${count===null?'':` → ${count.toLocaleString('en-US')} ${this.facts.noun}`} · F keep / hold to peek · X exclude · + add · Esc clear selection`;
  }
  selectedAction(kind,peek=false){
    if(!this.selected.size)return;
    const items=[...this.selected.values()],next=selectionRules(this.V,this.rules,items,kind);
    if(!this.options.allowEmpty&&Object.entries(next).some(([key,r])=>r.mode==='include'?!r.values.length:this.V.dims.get(key).allVals.every(v=>r.values.includes(v)))){this.notify('That would hide every value',true);return}
    if(peek){
      this.peek={before:copy(this.rules),after:next,scope:this.scope,started:performance.now()};
      this.applying=true;this.silentHistory=true;
      try{this.options.apply(next)}catch(error){this.peek=null;this.notify(error.message,true)}
      finally{this.applying=false;this.silentHistory=false}
      return;
    }
    const before=copy(this.rules),sources=this.sources();this.close();
    if(this.apply(next,`${kind==='keep'?'Kept':kind==='add'?'Added':'Excluded'} selected values`,sources)&&kind==='keep')this.last={before,after:copy(this.rules),on:true};
    this.selected.clear();this.focus();
  }
  releasePeek(event){
    if(event.key.toLowerCase()!=='f'||!this.peek)return;
    const peek=this.peek;this.endPeek();
    if(performance.now()-peek.started<350)this.selectedAction('keep');else this.notify('Peek ended — tap F to apply');
  }
  endPeek(){
    if(!this.peek)return;const {before,scope}=this.peek;this.peek=null;
    if(scope!==this.scope)return;
    this.applying=true;this.silentHistory=true;
    try{this.options.apply(before)}catch(error){this.notify(error.message,true)}
    finally{this.applying=false;this.silentHistory=false}
  }
  blur(){
    setTimeout(()=>{if(this.editing&&!this.dock.contains(document.activeElement)&&!this.popup?.contains(document.activeElement)&&!this.peek)this.close()},150);
  }
  key(event){
    if(event.defaultPrevented||event.isComposing||event.ctrlKey||event.metaKey||event.altKey)return;
    if(event.key==='Escape'&&this.editing){
      if(event.shiftKey)return;
      event.preventDefault();event.stopPropagation();
      if(this.selected.size){this.selected.clear();this.moveSuggestion(-1);return}
      if(this.index>=0){this.moveSuggestion(-1);return}
      this.close(true);this.notify('Cancelled');return;
    }
    if(!this.editing){
      if(event.target.closest('button'))return;
      if(event.key==='Enter'||event.key===' '){event.preventDefault();this.open()}
      return;
    }
    if(event.target!==this.input){
      if(event.target===this.popup)this.selectionKey(event);
      return;
    }
    if(this.input.disabled)return;
    if(['ArrowDown','ArrowUp'].includes(event.key)&&this.items.length){event.preventDefault();this.moveSuggestion(Math.max(-1,Math.min(this.items.length-1,this.index+(event.key==='ArrowDown'?1:-1))));return}
    if(event.key==='Tab'){event.preventDefault();this.tab();return}
    if(event.key==='Enter'){event.preventDefault();if(this.index>=0)this.pick(this.index);else this.commit()}
  }
  selectionKey(event){
    const key=event.key.toLowerCase();
    if(event.ctrlKey||event.metaKey||event.altKey)return;
    if(event.key===' '){event.preventDefault();this.selectValue(Math.max(0,this.index));return}
    if(['ArrowDown','ArrowUp'].includes(event.key)){
      event.preventDefault();const next=Math.max(0,Math.min(this.items.length-1,this.index+(event.key==='ArrowDown'?1:-1)));
      if(event.shiftKey)this.selectValue(next,true);else this.moveSuggestion(next);return;
    }
    if(key==='f'&&this.selected.size){event.preventDefault();if(!event.repeat)this.selectedAction('keep',true);return}
    if((key==='x'||event.key==='+')&&this.selected.size){event.preventDefault();this.selectedAction(key==='x'?'exclude':'add');return}
    if(event.key==='Enter'){event.preventDefault();this.pick(this.index);return}
    if(event.key==='Tab'){event.preventDefault();this.input.focus();this.tab()}
  }
  shortcut(event){
    if(this.disabled||event.ctrlKey&&event.metaKey)return false;
    const key=event.key.toLowerCase(),mod=isMac?event.metaKey:event.ctrlKey;
    if(mod&&!event.altKey&&(key==='z'||(!isMac&&key==='y'))){event.preventDefault();this.travel(key==='y'||event.shiftKey?1:-1);return true}
    if(event.ctrlKey||event.metaKey||event.altKey)return false;
    if(event.key==='?'){event.preventDefault();root.FSNEQuick.openGuide();return true}
    if(event.key==='/'){event.preventDefault();this.open();return true}
    const own=this.dock.contains(event.target);
    if(!own)return false;
    if(event.key==='Backspace'||event.key==='Delete'){
      event.preventDefault();const rules=copy(this.rules),keys=Object.keys(rules);
      if(event.shiftKey)for(const field of keys)delete rules[field];else delete rules[keys.at(-1)];
      this.apply(rules,event.shiftKey?'Cleared all filters':'Removed last filter');this.focus();return true;
    }
    if(key==='f'&&this.last){
      event.preventDefault();const last=this.last;this.apply(last.on?last.before:last.after,last.on?'Showing everything — F filters again':'Filtered again — F shows everything');last.on=!last.on;this.last=last;this.focus();return true;
    }
    if(typeable.test(event.key)){event.preventDefault();this.open(null,event.key);return true}
    return false;
  }
  travel(direction){
    this.close();this.history.sync(this.scope,this.rules);const next=this.history.move(direction);
    if(!next){this.notify(direction<0?'Nothing to undo':'Nothing to redo');return}
    this.last=null;
    if(!this.apply(next,direction<0?'Undo':'Redo',[],true))this.history.move(-direction);
    this.focus();
  }
  sources(){return [...this.dock.querySelectorAll('.qf-pill:not(.err)')].slice(0,8).map(el=>({label:el.textContent,rect:el.getBoundingClientRect(),negative:el.classList.contains('neg')}))}
  fly(sources,changed){
    const targets=changed.map(key=>this.options.control?.(key)).filter(el=>el?.getClientRects().length);
    if(!targets.length)return;
    const layer=this.dock.closest('dialog[open]')||document.body;
    for(const [i,source] of sources.entries()){
      const target=targets[i%targets.length].getBoundingClientRect(),el=document.createElement('div');el.className=`qf-fly${source.negative?' neg':''}`;el.textContent=source.label.slice(0,28);layer.append(el);
      const x=source.rect.left+source.rect.width/2,y=source.rect.top+source.rect.height/2;el.style.left=`${x}px`;el.style.top=`${y}px`;
      requestAnimationFrame(()=>requestAnimationFrame(()=>{el.style.transitionDelay=`${i*40}ms`;el.style.transform=`translate(calc(-50% + ${target.left+target.width/2-x}px),calc(-50% + ${target.top+target.height/2-y}px)) scale(.55)`;el.style.opacity='.1'}));setTimeout(()=>el.remove(),1000);
    }
    setTimeout(()=>targets.forEach(el=>{el.classList.remove('qf-pulse');void el.offsetWidth;el.classList.add('qf-pulse')}),560);
  }
  apply(rules,label='Applied',sources=[],historyMove=false){
    const before=copy(this.rules);
    if(signature(before)===signature(rules)){this.notify('No change — the filter already looks like that');return false}
    this.applying=true;
    try{
      this.options.apply(copy(rules));
      if(!historyMove)this.history.sync(this.scope,this.rules);
      this.last=null;this.refresh();this.notify(`${label} — ${modLabel}+Z undoes filter changes`);
      const changed=this.defs.map(d=>d.key).filter(key=>signature({[key]:before[key]||{mode:'exclude',values:[]}})!==signature({[key]:rules[key]||{mode:'exclude',values:[]}}));
      this.fly(sources,changed);return true;
    }catch(error){this.notify(error.message,true);return false}
    finally{this.applying=false}
  }
  commit(){
    if(!this.V||this.input.disabled)return;
    this.update();if(this.problem){this.notify(this.problem,true);return}
    if(this.scope!==this.loadedScope||signature(this.rules)!==this.start){this.close(true);return}
    const rules=this.pending,sources=this.sources();
    if(this.apply(rules,'Applied',sources)||signature(rules)===signature(this.rules))this.close(true);
  }
  focus(){this.dock.querySelector('[role="button"]')?.focus({preventScroll:true})}
  close(focus=false){
    if(!this.editing)return;
    this.endPeek();++this.version;this.editing=false;if(active===this)active=null;
    this.popup?.remove();this.popup=null;this.items=[];this.index=-1;this.selected.clear();this.refresh();if(focus)this.focus();
  }
  examples(){
    if(!this.V)return [];
    const first=this.defs.find(d=>this.V.dims.get(d.key)?.allVals.length),second=this.defs.find(d=>d.key!==first?.key&&this.V.dims.get(d.key)?.allVals.length);
    if(!first)return [];
    const values=this.V.dims.get(first.key).allVals;
    const joint=this.facts?.rows.find(row=>this.defs.every(d=>this.V.dims.get(d.key).allVals.includes(row[this.facts.keys.indexOf(d.key)])));
    const sample=key=>joint?.[this.facts.keys.indexOf(key)]??this.V.dims.get(key).allVals[0];
    return [{title:'Type and apply',query:queryToken(first.key,sample(first.key),false)},
      ...(second?[{title:'Combine fields',query:`${queryToken(first.key,sample(first.key),false)} + ${queryToken(second.key,sample(second.key),false)}`}]:[]),
      {title:'Wildcards and exclusions',query:`${first.key}:*${second?` + ${queryToken(second.key,this.V.dims.get(second.key).allVals[0],true)}`:''}`},
      ...(values.length>1?[{title:'Repair an impossible AND with Tab',query:`${queryToken(first.key,values[0],false)} + ${queryToken(first.key,values[1],false)}`}]:[])];
  }
  guideHTML(tab){
    const intro=`<p>${esc(this.options.label)} · ${this.options.box==='ALL'?'Enter stages choices; the existing Apply button saves the scope.':'Enter updates this chart within its inherited report scope.'}</p>`;
    if(tab==='try')return intro+this.examples().map((ex,i)=>`<section class="qf-step"><h4>${esc(ex.title)}</h4><p><code>${esc(ex.query)}</code> <button type="button" class="btn sm" data-try="${i}">Try ▸</button></p><p class="qf-expect">Try loads this query into the pane; Enter applies, Escape cancels. Existing filters stay in the Active strip.</p></section>`).join('');
    if(tab==='language')return `${intro}<table class="qf-gt"><tr><th>Type</th><th>Means</th></tr>${[
      ['a, b · a or b','OR inside one field'],['a+b · a and b · a in b','AND across fields'],['!a · not a · except a · without a · excluding a','Exclude; hyphens stay literal'],['brands starting with bpc · towns containing raj','Natural-language patterns; ends with / named / matching also work'],['*200ml* · bpcno-?p · ^bpc · _s$','Wildcards and anchors; ~ escapes a wildcard'],['/(100|200)ml/','Safe case-insensitive regex; invalid/unsafe patterns warn inline'],['shmp','Fuzzy matching; ~ marks a typo match'],['"Exact name"','Exact value; quote literal operators'],[this.defs.map(d=>`${d.key}:`).join(' '),'Force a field; inherits across commas in that group']
    ].map(([left,right])=>`<tr><td><code>${esc(left)}</code></td><td>${esc(right)}</td></tr>`).join('')}</table><p>Positive queries replace the same active field; exclusions narrow it. Tab fixes mixed OR or impossible AND. Counts describe ${esc(this.facts?.noun||'catalog values')}, not graph amounts.</p>`;
    return `${intro}<table class="qf-gt"><tr><th>Key / mouse</th><th>Does</th></tr>${[
      ['/ · click ƒx','Open; typing a letter, !, ^ or * with the pane focused also starts input'],['↑ / ↓ · Enter','Choose a suggestion, then apply/stage'],['Tab','Repair a query or cycle its field; otherwise explains'],['Esc','Clear selected values, then suggestion highlight, then cancel input'],[`${modLabel}+Z · ${modLabel}+Shift+Z${isMac?'':' · Ctrl+Y'}`,'Undo / redo filters, including dropdown changes; native text undo stays in inputs'],['Backspace / Delete · Shift+Backspace / Delete','Remove last chip / clear all when pane is focused'],[`${modLabel}+click · Shift+click · Alt+click`,'Select catalog values / a range / only that value’s own field'],['Space · Shift+↑/↓','Toggle highlighted catalog value / select a range (suggestions focused)'],['F tap / hold / again','Keep selected catalog values / peek until release / flip filtered and prior scope'],['X · +','Exclude selected catalog values / add them to the current filter'],['?','Open this contextual guide']
    ].map(([left,right])=>`<tr><td>${esc(left)}</td><td>${esc(right)}</td></tr>`).join('')}</table><p>Selection shortcuts act on catalog suggestions here. Table row-number and cell/block selection remain available in report tables. Browser shortcuts and text-field editing retain their normal behavior.</p>`;
  }
  async tryStep(index){
    try{await this.load();const ex=this.examples()[index];if(!ex)return;root.FSNEQuick.closeGuide();await this.open();if(this.editing){this.input.value=ex.query;this.input.setSelectionRange(ex.query.length,ex.query.length);this.update();this.input.focus()}}
    catch(error){this.notify(error.message,true)}
  }
}
const api={mergeRules,ruleText,ruleChips,signature,RuleHistory,countRules,selectionRules,Pane};
if(typeof module!=='undefined')module.exports=api;
if(typeof document==='undefined')return;
document.addEventListener('pointerdown',event=>{if(active&&!active.dock.contains(event.target)&&!active.popup?.contains(event.target))active.close()});
document.addEventListener('keydown',event=>{
  if(event.defaultPrevented||event.isComposing||event.target.closest?.('input,textarea,select,[contenteditable="true"]'))return;
  if(event.target.closest?.('.qf-guide'))return;
  const dialog=document.querySelector('dialog[open]');
  const available=panes.filter(p=>p.visible&&!p.disabled&&(!dialog||dialog.contains(p.dock)));
  const pane=available.find(p=>p.dock.contains(event.target)||p.popup?.contains(event.target))||(available.includes(contextPane)?contextPane:available[0]);
  if(pane)pane.shortcut(event);
});
document.addEventListener('keyup',event=>active?.releasePeek(event));
addEventListener('blur',()=>active?.endPeek());
addEventListener('resize',()=>active?.position());
document.addEventListener('scroll',event=>{if(active&&!active.popup?.contains(event.target))active.hideSuggestions()},{capture:true,passive:true});
root.FSNEQuickPane={...api,attach:options=>new Pane(options)};
})(typeof window==='undefined'?globalThis:window,typeof module==='undefined'?window.FSNEQuick:require('./quick_filter.js'));

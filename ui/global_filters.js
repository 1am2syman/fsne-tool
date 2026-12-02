/* Persistent global scope. Report data is projected by the server before rendering. */
(() => {
  const {$, $$, GLOBAL_FILTERS, RUN_ID} = window.__FSNE_UI__;
  const definitions=[{key:'town',label:'Towns',hint:'Use the same towns across every saved month.'},
    {key:'brand',label:'Brands',hint:'Focus on a brand portfolio or leave selected brands out.'},
    {key:'material',label:'Materials',hint:'Exact material codes, including individual pack sizes.'}];
  let saved=structuredClone(GLOBAL_FILTERS),draft=structuredClone(saved),options={},loaded=false,loading=null,busy=false;
  const controls=new Map(),modes=new Map();
  let quick=null;
  const signature=rules=>JSON.stringify(Object.entries(rules).sort().map(([k,r])=>[k,r.mode,[...r.values].sort()]));
  const dirty=()=>signature(saved)!==signature(draft);
  const summary=rules=>definitions.filter(d=>rules[d.key]).map(d=>{
    const r=rules[d.key],n=r.values.length;
    return (r.mode==='include'?'Only ':'Exclude ')+(n===1?r.values[0]||'(Blanks)':n+' '+d.label.toLowerCase());
  }).join(' · ');
  function refresh(){
    controls.forEach((control,key)=>{
      control.refresh();control.button.dataset.active=String(!!draft[key]);control.button.disabled=busy;
      modes.get(key).value=draft[key]?.mode||modes.get(key).value;modes.get(key).disabled=busy;
    });
    $('#globalFilterApply').disabled=busy||!dirty();
    $('#globalFilterReset').disabled=busy||(!Object.keys(draft).length&&!Object.keys(saved).length);
    $('#globalFilterState').textContent=dirty()?'Unapplied changes':Object.keys(saved).length?'Scope applied':'All data included';
    $('#globalScopeBanner').hidden=!Object.keys(GLOBAL_FILTERS).length;
    $('#globalScopeSummary').textContent=summary(GLOBAL_FILTERS);
    quick?.refresh();
  }
  function message(text,error=false){const el=$('#globalFilterMessage');el.textContent=text;el.dataset.error=String(error)}
  async function api(method,body){
    const url=new URL(location.pathname.replace(/\/index\.html$/,'').replace(/\/?$/,'/')+'api/global-filters',location.origin);
    if(method==='GET'){
      url.searchParams.set('quick','1');
      if(RUN_ID)url.searchParams.set('run',RUN_ID);
    }
    const response=await fetch(url,{method,headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined});
    const result=await response.json();if(!response.ok)throw Error(result.error||'Could not save global filters');return result;
  }
  async function load(){
    if(loaded)return;if(loading)return loading;
    loading=(async()=>{
      message('Loading towns, brands and materials…');
      try{
        const data=await api('GET');options=data.options;
        // Drafts belong to this page. Never discard a choice made while values were loading.
        if(!dirty()){saved=structuredClone(data.filters);draft=structuredClone(saved)}
        loaded=true;message(Object.keys(draft).length?summary(draft):'Choose values, then apply the same scope everywhere.');
      }catch(error){message(error.message+'. Open Settings again to retry.',true)}
      finally{loading=null;refresh()}
    })();
    return loading;
  }
  for(const def of definitions){
    const field=document.createElement('div');field.className='global-field';
    const mode=document.createElement('select');mode.setAttribute('aria-label',def.label+' filter mode');
    for(const [value,text] of [['exclude','Exclude'],['include','Only']]){
      const option=document.createElement('option');option.value=value;option.textContent=text;mode.append(option);
    }
    const holder=document.createElement('div');holder.title=def.hint;
    field.append(mode,holder);$('#globalFilterFields').append(field);modes.set(def.key,mode);
    controls.set(def.key,new FSNEFilters.Dropdown({container:holder,key:def.key,label:def.label,allowEmpty:true,allIsNull:false,
      options:async()=>{await load();if(!loaded)throw Error('Values unavailable');return options[def.key]||[]},
      selection:()=>new Set(draft[def.key]?.values||[]),
      apply:selected=>{
        if(selected==null){delete draft[def.key];refresh();return}
        const values=[...selected];
        if(values.length||mode.value==='include')draft[def.key]={mode:mode.value,values};else delete draft[def.key];
        message('Changes are ready. Apply global filters to update every view.');refresh();
      }}));
    mode.onchange=()=>{
      const values=draft[def.key]?.values||[];
      if(values.length||mode.value==='include')draft[def.key]={mode:mode.value,values};else delete draft[def.key];
      message('Changes are ready. Apply global filters to update every view.');refresh();
    };
  }
  quick=window.FSNEQuickPane.attach({
    container:$('#globalQuickFilter'),box:'ALL',label:'All reports',commitLabel:'Stage choices',
    dimensions:()=>definitions.map(({key,label})=>({key,label,aliases:key==='material'?['material','materials','code','codes']:[]})),
    scopeKey:()=>String(RUN_ID||'')+'|'+signature(saved),
    rules:()=>draft,disabled:()=>busy,allowEmpty:true,
    catalog:async()=>{await load();if(!loaded)throw Error('Filter values unavailable. Close and try again.');return options},
    apply:rules=>{draft=rules;message('Changes are ready. Apply global filters to update every view.');refresh()},
    message:(text,error=false)=>{message(text,error);window.__FSNE_UI__.toast?.(text)},
    control:key=>controls.get(key)?.button,
  });
  async function save(reload=true){
    if(busy)return;busy=true;refresh();message('Applying global filters…');
    try{
      const data=await api('POST',draft);saved=structuredClone(data.filters);draft=structuredClone(saved);
      if(reload){sessionStorage.setItem('fsneGlobalReturn',location.pathname+location.search);location.reload()}
      else message('Global filters saved. Refresh to load the new scope.');
    }catch(error){message(error.message,true);throw error}
    finally{busy=false;refresh()}
  }
  $('#globalFilterReset').onclick=()=>{draft={};modes.forEach(mode=>mode.value='exclude');refresh();message('Reset is ready. Apply global filters to include all data.')};
  $('#globalScopeEdit').onclick=()=>{$('.item[data-view="storage"]').click();$('#globalFiltersTitle').scrollIntoView({block:'start'})};
  $$('.item[data-view="storage"]').forEach(b=>b.addEventListener('click',load));
  window.FSNESaves?.register('global filters',async()=>{
    if(busy)throw new Error('Global filters are still being saved. Wait for confirmation before continuing.');
    if(dirty())await save(false);
  });
  // Global scope changes must save existing draft settings and action-plan notes before reload.
  $('#globalFilterApply').onclick=async()=>{
    try{await window.FSNESaves?.flush({except:'global filters'});await save()}
    catch(error){message(error.message,true)}
  };
  refresh();
  if(sessionStorage.getItem('fsneGlobalReturn')===location.pathname+location.search){
    sessionStorage.removeItem('fsneGlobalReturn');queueMicrotask(()=>$('.item[data-view="storage"]').click());
  }
})();

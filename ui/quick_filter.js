/* Quick filter: select cells or type a query in a sheet's formula bar to set that report's value filters.
 * Every result is an ordinary FSNEFilters.Group state (one value set per field), so the dropdowns, exports and
 * drill-downs always agree with what the bar shows. Pure parsing is exported for tests; the controller needs a DOM. */
(function(root){
'use strict';
const norm=s=>String(s??'').toLowerCase().trim();
const HAS_PUNCT=/[^\p{L}\p{N}\s]/u;
const compactLower=l=>l.replace(/[^\p{L}\p{N}]/gu,'');
const wordsLower=l=>l.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
const compact=s=>compactLower(norm(s));
const words=s=>wordsLower(norm(s));
const text=raw=>{const lower=norm(raw);return {lower,compact:compactLower(lower),words:wordsLower(lower),hasPunct:HAS_PUNCT.test(lower)}};
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';');
const BLANK='(Blanks)';

/* ---------- fuzzy & pattern matching ---------- */
function oneEdit(a,b){
  if(a===b)return true;const la=a.length,lb=b.length;if(Math.abs(la-lb)>1)return false;
  let i=0;while(i<la&&i<lb&&a.charCodeAt(i)===b.charCodeAt(i))i++;
  if(la===lb){
    let j=i+1;while(j<la&&a.charCodeAt(j)===b.charCodeAt(j))j++;
    if(j===la)return true;
    if(i+1<la&&a.charCodeAt(i)===b.charCodeAt(i+1)&&a.charCodeAt(i+1)===b.charCodeAt(i)){
      let k=i+2;while(k<la&&a.charCodeAt(k)===b.charCodeAt(k))k++;
      return k===la;
    }
    return false;
  }
  const longer=la>lb?a:b,shorter=la>lb?b:a;
  for(let j=i;j<shorter.length;j++)if(longer.charCodeAt(j+1)!==shorter.charCodeAt(j))return false;
  return true;
}
function subsequence(q,t){let j=0,gaps=0,last=-1;for(let i=0;i<t.length&&j<q.length;i++)if(t.charCodeAt(i)===q.charCodeAt(j)){if(last>=0)gaps+=i-last-1;last=i;j++}return j===q.length?Math.max(1,60-gaps):0}
/* Tiers: 1000 exact, 850 prefix, 760 word start, 740/660 all words, 640 contains, 480 one typo, 200+ letters in order. */
function score(q,e){
  if(!q.compact)return 0;
  if(e.lower===q.lower||e.compact===q.compact)return 1000;
  let s=0;
  if(e.lower.startsWith(q.lower)||e.compact.startsWith(q.compact))s=850;
  else if(q.words.length>1&&q.words.every(w=>e.words.some(x=>x.startsWith(w))))s=740;
  else if(e.words.some(w=>w.startsWith(q.compact)))s=760;
  else if(q.words.length>1&&q.words.every(w=>e.lower.includes(w)))s=660;
  else if(q.compact.length>=2&&e.compact.includes(q.compact))s=640;
  else if(q.compact.length>=4&&(oneEdit(q.compact,e.compact)||e.words.some(w=>w.length>=4&&oneEdit(q.compact,w))||(e.compact.length>q.compact.length&&oneEdit(q.compact,e.compact.slice(0,q.compact.length)))))s=480;
  else if(q.compact.length>=3){const k=subsequence(q.compact,e.compact);if(k)s=200+k}
  // Punctuation the user typed (e.g. "actv+") prefers names that contain it literally.
  if(s&&s<1000&&q.hasPunct&&e.lower.includes(q.lower))s+=60;
  return s;
}
/* Allocation-free iterative anchored glob matcher (* = any chars, ? = one char, ~ escapes next char); immune to ReDoS. */
function compileGlob(pattern){
  const p=norm(pattern),types=[],lits=[]; // 0=lit, 1=?, 2=*
  for(let i=0;i<p.length;i++){
    if(p[i]==='~'&&i+1<p.length){types.push(0);lits.push(p.charCodeAt(++i))}
    else if(p[i]==='*'){if(types[types.length-1]!==2){types.push(2);lits.push(0)}}
    else if(p[i]==='?'){types.push(1);lits.push(0)}
    else{types.push(0);lits.push(p.charCodeAt(i))}
  }
  const plen=types.length;
  return target=>{
    const t=norm(target),tlen=t.length;
    let pi=0,ti=0,starPi=-1,starTi=0;
    while(ti<tlen){
      if(pi<plen&&(types[pi]===1||(types[pi]===0&&lits[pi]===t.charCodeAt(ti)))){pi++;ti++}
      else if(pi<plen&&types[pi]===2){starPi=pi++;starTi=ti}
      else if(starPi>=0){pi=starPi+1;ti=++starTi}
      else return false;
    }
    while(pi<plen&&types[pi]===2)pi++;
    return pi===plen;
  };
}
function globMatch(pattern,target){return compileGlob(pattern)(target)}
/* Compile a /pattern/i literal safely: reject overly long or nested-quantifier patterns that risk UI stalls. */
function parseRegex(raw){
  if(!raw||raw[0]!=='/')return null;
  let end=-1,inClass=false,escCh=false;
  for(let i=1;i<raw.length;i++){
    const ch=raw[i];
    if(escCh){escCh=false;continue}
    if(ch==='\\'){escCh=true;continue}
    if(ch==='['&&!inClass){inClass=true;continue}
    if(ch===']'&&inClass){inClass=false;continue}
    if(ch==='/'&&!inClass){end=i;break}
  }
  if(end<0){
    if(inClass&&raw.length>1&&raw.endsWith('/')&&!raw.endsWith('\\/'))end=raw.length-1;
    else return {error:'unclosed',label:'close regex with /',detail:'Type a closing / to finish the regex'};
  }
  const body=raw.slice(1,end),flags=raw.slice(end+1);
  if(!body)return {empty:true};
  if(flags&&!/^i$/i.test(flags))return {error:'flags',label:'only /i flag is supported',detail:'Remove unsupported regex flags: '+flags};
  if(body.length>160)return {error:'complex',label:'regex is too long (max 160 chars)',detail:'Shorten the regular expression'};
  if(/\([^)]*([+*]|\{\d+,?\d*\})[^)]*\)\s*([+*]|\{\d)/.test(body))return {error:'complex',label:'nested regex quantifiers are not allowed',detail:'Simplify repeated groups such as (a+)+'};
  try{return {rx:new RegExp(body,'i'),body,display:'/'+body+'/'}}
  catch(err){return {error:'syntax',label:'invalid regex',detail:err.message}}
}
function tier(list){
  if(!list.length)return [];
  const best=list[0].s,min=best>=640?640:best>=480?480:best;
  const out=list.filter(x=>x.s>=min);
  // Keep exact/prefix/contains/typo matches complete; only cap noisy subsequence-only lists.
  return best<480?out.slice(0,80):out;
}
const WEIGHT={brand:30,town:20,depot:20,fsne:18,doh_band:15,age_band:14,bucket:14,category:10,mitigation:10,parent:0,sku:0};
const ALIASES={
  brand:['b','brand','brands'],
  parent:['p','parent','parents','sku','skus','parent sku','parent skus','material','materials'],
  sku:['sku','skus','mat','material','materials','code'],
  town:['t','town','towns'],
  depot:['d','dep','depot','depots'],
  fsne:['f','fsne','status','elapsed'],
  age_band:['age','elapsed age'],
  doh_band:['doh','cover','doh band'],
  bucket:['bk','bucket','stock type'],
  category:['c','cat','cats','category','categories','stock category','stock categories'],
  mitigation:['m','mit','mitigation','mitigations','mitigation category'],
};
const KNOWN_DIM_WORDS=new Set(Object.values(ALIASES).flat());

/* ---------- vocabulary: values + columnar integer index for instant counts & O(1) exact lookups ---------- */
function vocabulary(defs,rows){
  const dims=new Map(),aliases=new Map(),n=rows.length,kCount=defs.length;
  const states=defs.map(({key,label})=>({
    key,label,values:new Map(),lowerSet:new Set(),exactMap:new Map(),
    col:n?new Uint16Array(n):null,nextId:0,
  }));
  for(let i=0;i<n;i++){
    const r=rows[i];
    for(let di=0;di<kCount;di++){
      const st=states[di],key=st.key;
      const rawV=r[key],v=typeof rawV==='string'?rawV:rawV==null?'':String(rawV);
      let e=st.values.get(v);
      if(!e){
        const id=st.nextId++;
        if(id===65536&&st.col){const up=new Uint32Array(n);up.set(st.col);st.col=up}
        const descVal=key==='parent'?r.pdesc:key==='sku'?r.desc:null;
        const name=v===''?BLANK:descVal&&descVal!==v?String(descVal):v;
        const full=(key==='parent'||key==='sku')&&name!==v?name+' · '+v:name;
        const raws=name===v?[name]:[name,v].filter(Boolean);
        const textInputs=full===name?raws:[...new Set([name,v,full].filter(Boolean))];
        const texts=textInputs.map(text);
        const lowerLabel=norm(full);
        e={id,value:v,name,label:full,weight:0,lowerLabel,raws,texts};
        st.values.set(v,e);
        st.lowerSet.add(lowerLabel);
        let arr=st.exactMap.get(lowerLabel);if(!arr){arr=[];st.exactMap.set(lowerLabel,arr)}
        arr.push(v);
        for(let ti=0;ti<texts.length;ti++){
          const tl=texts[ti].lower;
          st.lowerSet.add(tl);
          if(tl!==lowerLabel){
            let a2=st.exactMap.get(tl);if(!a2){a2=[];st.exactMap.set(tl,a2)}
            if(!a2.includes(v))a2.push(v);
          }
        }
      }
      e.weight++;
      st.col[i]=e.id;
    }
  }
  for(let di=0;di<kCount;di++){
    const st=states[di],extra=typeof defs[di].options==='function'?defs[di].options():[];
    for(const option of extra){
      const v=String(typeof option==='string'?option:option.value??'');
      if(st.values.has(v))continue;
      const id=st.nextId++;
      const label=(typeof option==='string'?option:option.label)||v||BLANK;
      const name=(typeof option==='object'&&option.name)||label;
      const raws=[...new Set([name,v,label].filter(Boolean))],texts=raws.map(text);
      const lowerLabel=norm(label);
      const e={id,value:v,name,label,weight:0,lowerLabel,raws,texts};
      st.values.set(v,e);
      st.lowerSet.add(lowerLabel);
      let arr=st.exactMap.get(lowerLabel);if(!arr){arr=[];st.exactMap.set(lowerLabel,arr)}
      arr.push(v);
      for(let ti=0;ti<texts.length;ti++){
        const tl=texts[ti].lower;
        st.lowerSet.add(tl);
        if(tl!==lowerLabel){
          let a2=st.exactMap.get(tl);if(!a2){a2=[];st.exactMap.set(tl,a2)}
          if(!a2.includes(v))a2.push(v);
        }
      }
    }
    const list=[...st.values.values()].sort((a,b)=>b.weight-a.weight);
    dims.set(st.key,{key:st.key,label:st.label,values:st.values,list,allVals:list.map(e=>e.value),lowerSet:st.lowerSet,exactMap:st.exactMap,col:st.col,card:st.nextId});
    for(const a of [...(ALIASES[st.key]||[]),st.key,norm(st.label)])if(!aliases.has(a))aliases.set(a,st.key);
  }
  return {defs,dims,aliases,order:defs.map(d=>d.key),rowCount:n,_resolveCache:new Map(),_fuzzyCache:new Map()};
}
/* Independent server catalogs have labels and codes, but no joined rows or batch counts. */
function catalogVocabulary(defs,catalog){
  const V=vocabulary(defs,[]);V.rowCount=null;
  for(const def of defs){
    const dim=V.dims.get(def.key);
    for(const option of catalog[def.key]||[]){
      const value=String(typeof option==='string'?option:option.value??'');
      if(dim.values.has(value))continue;
      const label=(typeof option==='string'?option:option.label)||value||BLANK;
      const name=(typeof option==='object'&&option.name)||label;
      const raws=[...new Set([name,value,label].filter(Boolean))],texts=raws.map(text);
      const entry={id:dim.values.size,value,name,label,raws,texts,weight:0,lowerLabel:norm(label)};
      dim.values.set(value,entry);dim.list.push(entry);dim.allVals.push(value);
      for(const lower of new Set([norm(label),...texts.map(t=>t.lower)])){
        dim.lowerSet.add(lower);
        const matches=dim.exactMap.get(lower)||[];matches.push(value);dim.exactMap.set(lower,matches);
      }
    }
    dim.card=dim.values.size;
    // Real dimension names take precedence over legacy report aliases (material → parent).
    for(const alias of [def.key,norm(def.label),...(def.aliases||[])])V.aliases.set(norm(alias),def.key);
  }
  return V;
}
const dimLabel=(V,d)=>V.dims.get(d)?.label||d;
const valueName=(V,d,v)=>V.dims.get(d)?.values.get(v)?.name??(v===''?BLANK:v);
const valueLabel=(V,d,v)=>V.dims.get(d)?.values.get(v)?.label??(v===''?BLANK:v);
const allValues=(V,d)=>V.dims.get(d)?.allVals||[];
/* Fast row count using prebuilt columnar integer arrays; returns null if state references a dim outside V. */
function countState(V,state){
  if(V.rowCount==null)return null;
  if(!state)return V.rowCount;
  const active=[];
  for(const k in state){
    const set=state[k];if(set==null)continue;
    const dim=V.dims.get(k);if(!dim)return null;
    if(!set.size)return 0;
    active.push([dim,set]);
  }
  const ac=active.length;
  if(!ac)return V.rowCount;
  if(ac===1){
    const [dim,set]=active[0];let total=0;
    for(const v of set){const e=dim.values.get(v);if(e)total+=e.weight}
    return total;
  }
  const masks=[],cols=[];
  for(let j=0;j<ac;j++){
    const [dim,set]=active[j],mask=new Uint8Array(dim.card);
    let hits=0;
    for(const v of set){const e=dim.values.get(v);if(e){mask[e.id]=1;hits++}}
    if(!hits)return 0;
    masks.push(mask);cols.push(dim.col);
  }
  const n=V.rowCount;let count=0;
  if(ac===2){
    const m0=masks[0],c0=cols[0],m1=masks[1],c1=cols[1];
    for(let i=0;i<n;i++)if(m0[c0[i]]&&m1[c1[i]])count++;
    return count;
  }
  if(ac===3){
    const m0=masks[0],c0=cols[0],m1=masks[1],c1=cols[1],m2=masks[2],c2=cols[2];
    for(let i=0;i<n;i++)if(m0[c0[i]]&&m1[c1[i]]&&m2[c2[i]])count++;
    return count;
  }
  for(let i=0;i<n;i++){
    let ok=1;
    for(let j=0;j<ac;j++)if(!masks[j][cols[j][i]]){ok=0;break}
    if(ok)count++;
  }
  return count;
}
function cacheSet(map,k,v,max=256){if(map.size>=max)map.clear();map.set(k,v);return v}
function fuzzy(V,raw,dims=V.order){
  const ck=raw+'\0'+(dims===V.order?'*':dims.join(','));
  const cached=V._fuzzyCache?.get(ck);
  if(cached)return cached;
  const q=text(raw),out={};
  for(const d of dims){
    const list=[],entries=V.dims.get(d).list;
    for(let i=0;i<entries.length;i++){
      const e=entries[i],ts=e.texts;let s=0;
      for(let j=0;j<ts.length;j++){const sc=score(q,ts[j]);if(sc>s)s=sc}
      if(s)list.push({v:e.value,s,w:e.weight});
    }
    out[d]=list.sort((a,b)=>b.s-a.s||b.w-a.w);
  }
  return V._fuzzyCache?cacheSet(V._fuzzyCache,ck,out,192):out;
}
function patternMatch(V,testFn,dims=V.order){
  const out={};
  for(const d of dims){
    const list=[],entries=V.dims.get(d).list;
    for(let i=0;i<entries.length;i++){
      const e=entries[i],rs=e.raws;
      for(let j=0;j<rs.length;j++)if(testFn(rs[j])){list.push({v:e.value,s:800,w:e.weight});break}
    }
    out[d]=list;
  }
  return out;
}

/* ---------- query language ----------
 * "a, b" or "a or b" = OR (one field) · "a+b", "a and b", "a in b" = AND ·
 * "!a", " !a", "not a", "except a", "without a", "excluding a" = NOT (hyphens are always literal) ·
 * "town:raj" or "brands starting with bpc" forces a field ·
 * "*200ml*", "^bpc", "200ml$", "/(100|200)ml/" = wildcards, anchors & safe regex ·
 * "\"Exact\"" names one value; quotes also keep literal operators or keywords inside a name. */
const REGEX_LEAD=/^\s*(?:(?:all\s+)?(?:not|except|without|excluding)(?:\s+(?:in|for))?\s+|!\s*)?(?:all\s+)?(?:[a-z][a-z ]{0,20}:\s*(?:(?:not|except|without|excluding)(?:\s+(?:in|for))?\s+|!\s*)?|(?:(?:[a-z][a-z ]{0,20}\s+)?(?:not\s+)?(?:matching|matches)\s+))?$/i;
const NL_VERB_TAIL=/(?:starts?|starting|begins?|beginning|ends?|ending)\s+with$|(?:contains?|containing|matches?|matching|equals?|named|called)$/i;
const NL_BARE_LEAD=/^(?:all|not|except|without|excluding)(?:\s+(?:in|for))?$/i;
const NL_NEG_WORD=/^(not|except|without|excluding)(?:\s+(?:in|for))?\s+/i;
const NL_AND_WORD=/^(and|in)\s+/i;
const NL_OR_WORD=/^or\s+/i;
const NL_DIM_ONLY=s=>{const t=norm(s).replace(/^all\s+/,'');return KNOWN_DIM_WORDS.has(t)};
function scan(q){
  const groups=[];let g={start:0,parts:[]},ps=0,quoted=false,inRegex=false,inClass=false,escCh=false;
  const endPart=i=>g.parts.push({raw:q.slice(ps,i),start:ps,end:i});
  for(let i=0;i<=q.length;i++){
    const ch=q[i];
    if(i===q.length){endPart(i);g.end=i;groups.push(g);break}
    if(inRegex){
      if(escCh){escCh=false;continue}
      if(ch==='\\'){escCh=true;continue}
      if(ch==='['&&!inClass){inClass=true;continue}
      if(ch===']'&&inClass){inClass=false;continue}
      if(ch==='/'&&!inClass)inRegex=false;
      continue;
    }
    if(ch==='"'){quoted=!quoted;continue}
    if(quoted)continue;
    if(ch==='/'&&REGEX_LEAD.test(q.slice(ps,i))){inRegex=true;inClass=false;escCh=false;continue}
    if(ch==='+'){endPart(i);g.end=i;groups.push(g);ps=i+1;g={start:i+1,parts:[]};continue}
    if(ch===','){endPart(i);ps=i+1;continue}
    if(i>ps&&/\s/.test(q[i-1])){
      const before=q.slice(ps,i).trim();
      if(before&&!before.endsWith(':')&&!NL_VERB_TAIL.test(before)&&!NL_BARE_LEAD.test(before)){
        const rest=q.slice(i);
        // Space-prefixed !term (e.g. "jfb !soap") starts a negated group; hyphens stay literal everywhere.
        if(ch==='!'&&i+1<q.length&&!/\s/.test(q[i+1])&&!NL_DIM_ONLY(before)){
          endPart(i);g.end=i;groups.push(g);ps=i;g={start:i,parts:[]};continue;
        }
        const mAnd=NL_AND_WORD.exec(rest);
        if(mAnd){endPart(i);g.end=i;groups.push(g);i+=mAnd[0].length-1;ps=i+1;g={start:ps,parts:[]};continue}
        const mOr=NL_OR_WORD.exec(rest);
        if(mOr){endPart(i);i+=mOr[0].length-1;ps=i+1;continue}
        const mNeg=NL_NEG_WORD.exec(rest);
        if(mNeg&&!NL_DIM_ONLY(before)){
          endPart(i);g.end=i;groups.push(g);ps=i;g={start:i,parts:[]};continue;
        }
      }
    }
  }
  return groups;
}
const NL_VERB_RE=/^(starts?\s+with|starting\s+with|begins?\s+with|beginning\s+with|ends?\s+with|ending\s+with|contains?|containing|matches?|matching|equals?|named|called)\s+(.+)$/i;
const NL_DIM_VERB_RE=/^([a-z][a-z ]{0,20})\s+(?:(not)\s+)?(starts?\s+with|starting\s+with|begins?\s+with|beginning\s+with|ends?\s+with|ending\s+with|contains?|containing|matches?|matching|equals?|named|called)\s+(.+)$/i;
const NL_DIM_NEG_RE=/^([a-z][a-z ]{0,20})\s+(not|except|without|excluding)\s+(.+)$/i;
const stripQuotes=s=>s.length>1&&s[0]==='"'&&s.endsWith('"')?s.slice(1,-1):s;
function buildPatternSpec(s,verb){
  if(verb){
    const v=norm(verb),val=stripQuotes(s.trim());
    if(!val)return {empty:true};
    if(/^(starts|starting|begins|beginning)/.test(v))return {mode:'wildcard',glob:val+'*',display:'^'+val};
    if(/^(ends|ending)/.test(v))return {mode:'wildcard',glob:'*'+val,display:val+'$'};
    if(/^contain/.test(v))return {mode:'wildcard',glob:'*'+val+'*',display:'*'+val+'*'};
    if(/^(equals|named|called)/.test(v))return {mode:'exact',exact:val};
    if(/^match/.test(v)){
      if(val[0]==='/')return {mode:'regex',parsed:parseRegex(val)};
      if(/[*?]|^\^|\$$/.test(val))return buildPatternSpec(val,null);
      return {mode:'wildcard',glob:'*'+val+'*',display:'*'+val+'*'};
    }
  }
  if(s[0]==='/')return {mode:'regex',parsed:parseRegex(s)};
  const hasWild=/[*?]/.test(s),leadHat=s.startsWith('^'),trailDol=s.endsWith('$');
  if(!hasWild&&!leadHat&&!trailDol)return null;
  let core=s;
  if(leadHat)core=core.slice(1);
  if(trailDol)core=core.slice(0,-1);
  if(!core)return {empty:true};
  let glob=core;
  if(!hasWild){
    if(leadHat&&!trailDol)glob=core+'*';
    else if(!leadHat&&trailDol)glob='*'+core;
  }
  return {mode:'wildcard',glob,display:s};
}
function parsePartPrefix(V,raw){
  let s=raw.trim();if(!s)return null;
  const P={raw,neg:false,negScope:false};
  const stripAll=()=>{if(/^all\s+\S/i.test(s))s=s.replace(/^all\s+/i,'').trim()};
  const stripNeg=()=>{
    const mn=NL_NEG_WORD.exec(s);
    if(mn){P.neg=true;P.negScope=true;s=s.slice(mn[0].length).trim();return true}
    if(s[0]==='!'){P.neg=true;s=s.slice(1).trim();return true}
    return false;
  };
  stripAll();stripNeg();stripAll();
  const mColon=/^([a-z][a-z ]{0,20}):\s*(.*)$/i.exec(s);
  if(mColon&&V.aliases.has(norm(mColon[1]))){
    P.force=V.aliases.get(norm(mColon[1]));s=mColon[2].trim();
    stripNeg();stripAll();
  }else{
    const mDimVerb=NL_DIM_VERB_RE.exec(s);
    if(mDimVerb&&V.aliases.has(norm(mDimVerb[1]))){
      P.force=V.aliases.get(norm(mDimVerb[1]));
      if(mDimVerb[2]){P.neg=true;P.negScope=true}
      P.verb=mDimVerb[3];s=mDimVerb[4].trim();
    }else{
      const mDimNeg=NL_DIM_NEG_RE.exec(s);
      if(mDimNeg&&V.aliases.has(norm(mDimNeg[1]))){
        P.force=V.aliases.get(norm(mDimNeg[1]));P.neg=true;P.negScope=true;s=mDimNeg[3].trim();stripAll();
      }
    }
  }
  if(!P.verb){
    const mVerb=NL_VERB_RE.exec(s);
    if(mVerb){P.verb=mVerb[1];s=mVerb[2].trim()}
  }
  P.core=s;
  return P;
}
function pickBestDim(picks,dims,force,override,overrideKey){
  let best=null,bestScore=-1;
  for(const d of dims){
    if(picks[d]?.length){
      const sc=picks[d][0].s+(WEIGHT[d]??10);
      if(sc>bestScore){bestScore=sc;best=d}
    }
  }
  const chosen=override?.get(overrideKey);
  if(!force&&chosen&&picks[chosen]?.length)best=chosen;
  return best;
}
function overrideSig(override){
  if(!override||!override.size)return '';
  let s='';for(const [k,v] of override)s+=k+'='+v+';';return s;
}
function resolve(V,raw,override,groupForce,ovSig){
  const cache=V._resolveCache;
  let ck='';
  if(cache){
    const sig=ovSig!==undefined?ovSig:overrideSig(override);
    ck=(groupForce||'')+'\0'+sig+'\0'+raw;
    const hit=cache.get(ck);
    if(hit!==undefined)return hit;
  }
  const store=val=>cache?cacheSet(cache,ck,val,384):val;
  const P=parsePartPrefix(V,raw);if(!P)return store(null);
  const s=P.core;if(!s)return store({...P,kind:'empty'});
  const effectiveForce=P.force||groupForce||null;
  const dims=effectiveForce?[effectiveForce]:V.order;
  if(!P.verb&&s.length>1&&s[0]==='"'&&s.endsWith('"')){
    const t=norm(s.slice(1,-1));
    for(const d of dims){
      const vals=V.dims.get(d).exactMap.get(t);
      if(vals?.length)return store({...P,kind:'exact',dim:d,vals:new Set(vals),label:vals.length===1?valueName(V,d,vals[0]):s.slice(1,-1)+' ('+vals.length+')'});
    }
    return store({...P,kind:'none',label:'no exact match for '+s});
  }
  const pat=buildPatternSpec(s,P.verb);
  if(pat){
    if(pat.empty)return store({...P,kind:'empty'});
    if(pat.mode==='exact'){
      const t=norm(pat.exact);
      for(const d of dims){
        const vals=V.dims.get(d).exactMap.get(t);
        if(vals?.length)return store({...P,kind:'exact',dim:d,vals:new Set(vals),label:vals.length===1?valueName(V,d,vals[0]):pat.exact+' ('+vals.length+')'});
      }
      return store({...P,kind:'none',label:'no exact match for “'+pat.exact+'”'});
    }
    let testFn,display,mode=pat.mode;
    if(pat.mode==='regex'){
      const pr=pat.parsed;
      if(pr.empty)return store({...P,kind:'empty'});
      if(pr.error)return store({...P,kind:'error',error:pr.error,label:pr.label,detail:pr.detail});
      testFn=rawVal=>pr.rx.test(rawVal);display=pr.display;
    }else{
      testFn=compileGlob(pat.glob);display=pat.display;
    }
    const found=patternMatch(V,testFn,dims),key=norm(display);
    const best=pickBestDim(found,dims,effectiveForce,override,key);
    if(!best)return store({...P,kind:'none',label:'no match for '+display});
    const pick=found[best],vals=new Set(pick.map(x=>x.v));
    const others=Object.fromEntries(dims.filter(d=>d!==best&&found[d].length).map(d=>[d,found[d].length]));
    return store({...P,kind:'pattern',mode,dim:best,vals,word:display,key,others,label:vals.size===1?valueName(V,best,[...vals][0]):display+' → '+vals.size});
  }
  const word=s.replace(/^"/,'');if(!compact(word))return store({...P,kind:'empty'});
  const found=fuzzy(V,word,dims),picks={};
  for(const d of dims)picks[d]=tier(found[d]);
  const key=norm(word);
  const best=pickBestDim(picks,dims,effectiveForce,override,key);
  if(!best)return store({...P,kind:'none',label:'no match for “'+word+'”'});
  const pick=picks[best],vals=new Set(pick.map(x=>x.v));
  const others=Object.fromEntries(dims.filter(d=>d!==best&&picks[d].length&&picks[d][0].s>=480).map(d=>[d,picks[d].length]));
  return store({...P,kind:'fuzzy',dim:best,vals,word,key,typo:pick[0].s===480,others,label:vals.size===1?valueName(V,best,[...vals][0]):word+' → '+vals.size});
}
function compile(V,q,override,scannedGroups){
  const groups=scannedGroups||scan(q),ovSig=overrideSig(override);
  const res={groups:[],hints:[],errors:[],state:{},empty:[],ops:{}},positive=new Map(),negative=new Map();
  groups.forEach((g,gi)=>{
    let groupNeg=false,groupForce=null;
    const parts=[];
    for(const p of g.parts){
      let r=resolve(V,p.raw,override,groupForce,ovSig);
      if(!r||r.kind==='empty')continue;
      if(r.force)groupForce=r.force;
      if(r.negScope)groupNeg=true;
      else if(groupNeg&&!r.neg)r={...r,neg:true};
      parts.push({...p,res:r});
    }
    const G={start:g.start,end:g.end,parts};res.groups.push(G);
    for(const p of parts)if(p.res.kind==='error')res.errors.push(p.res);
    const ok=parts.filter(p=>p.res.kind!=='none'&&p.res.kind!=='error');
    for(const p of ok.filter(p=>p.res.neg)){const set=negative.get(p.res.dim)||new Set();p.res.vals.forEach(v=>set.add(v));negative.set(p.res.dim,set)}
    const pos=ok.filter(p=>!p.res.neg),dims=[...new Set(pos.map(p=>p.res.dim))];
    if(dims.length>1){G.mixed=true;res.hints.push({type:'mixed',group:gi,text:'“,” or “or” means either inside one field — '+dims.map(d=>dimLabel(V,d)).join(' and ')+' are different fields.'});return}
    if(!dims.length)return;
    const d=dims[0],union=new Set(pos.flatMap(p=>[...p.res.vals])),prior=positive.get(d);
    if(!prior){positive.set(d,{set:union,group:gi});return}
    prior.set=new Set([...prior.set].filter(v=>union.has(v)));
    if(!prior.set.size)res.hints.push({type:'onedim',dim:d,first:prior.group,second:gi,text:'A row has one '+dimLabel(V,d).toLowerCase()+', so “+” between two of them never matches.'});
  });
  for(const d of V.order){
    const pos=positive.get(d)?.set,neg=negative.get(d);
    if(!pos&&!neg)continue;
    res.ops[d]={hasPos:!!pos,hasNeg:!!neg,neg:neg||null};
    const all=allValues(V,d),set=new Set(pos||all);neg?.forEach(v=>set.delete(v));
    if(set.size===all.length&&all.every(v=>set.has(v)))continue;
    res.state[d]=set;if(!set.size)res.empty.push(d);
  }
  return res;
}
/* Layer a newly typed query over already-applied filters:
 * - Other fields keep their active filter (AND).
 * - Same field with a positive query replaces the active filter for that field.
 * - Same field with exclusions only subtracts from the active filter for that field. */
function mergeLayeredState(V,baseState,res){
  const merged=cloneState(baseState),empty=[],effects={};
  for(const d of V.order){
    const op=res.ops?.[d];
    if(!op){
      if(merged[d]!=null&&!merged[d].size)empty.push(d);
      continue;
    }
    if(op.hasPos){
      if(baseState?.[d]!=null)effects[d]='replaced';
      if(res.state[d]!=null){merged[d]=new Set(res.state[d]);if(!merged[d].size)empty.push(d)}
      else delete merged[d];
    }else if(op.hasNeg){
      const all=allValues(V,d),set=new Set(baseState?.[d]!=null?baseState[d]:all);
      op.neg.forEach(v=>set.delete(v));
      if(baseState?.[d]!=null)effects[d]='narrowed';
      if(set.size===all.length&&all.every(v=>set.has(v)))delete merged[d];
      else{merged[d]=set;if(!set.size)empty.push(d)}
    }
  }
  return {state:merged,empty,effects};
}
const groupTexts=q=>scan(q).map(g=>q.slice(g.start,g.end).trim());
function mergeFix(q,first,second){const parts=groupTexts(q);parts[first]+=', '+parts[second];parts.splice(second,1);return parts.filter(Boolean).join(' + ')}
function splitFix(V,q,group,override){
  const parts=groupTexts(q),g=scan(q)[group],byDim=new Map();
  for(const p of g.parts){const r=resolve(V,p.raw,override);if(!r||r.kind==='empty')continue;const k=r.dim||'?';byDim.set(k,[...(byDim.get(k)||[]),p.raw.trim()])}
  parts[group]=[...byDim.values()].map(list=>list.join(', ')).join(' + ');
  return parts.filter(Boolean).join(' + ');
}
/* A token names one value exactly; the field prefix is added only when an earlier field has the same text. */
function token(V,d,v){
  const label=valueLabel(V,d,v),t=norm(label);
  const idx=V.order.indexOf(d);
  let earlier=false;
  for(let i=0;i<idx;i++)if(V.dims.get(V.order[i]).lowerSet.has(t)){earlier=true;break}
  const alias=(ALIASES[d]||[d]).find(a=>a.length>1&&!a.includes(' '))||d;
  return (earlier?alias+':':'')+'"'+label+'"';
}
/* One chip per field. A field that keeps most values is written as exclusions, so "!Incorrect stock" stays short. */
function serialize(V,state){
  const chips=[];
  for(const d of V.order){
    const set=state[d];if(set==null)continue;
    // Values without rows here (e.g. a default category no row has) do not change the result, so they do not block the short form.
    const all=allValues(V,d),present=[...set].filter(v=>V.dims.get(d).values.has(v)),rest=all.filter(v=>!set.has(v));
    const names=vals=>vals.slice(0,1).map(v=>valueName(V,d,v)).join('')+(vals.length>1?' +'+(vals.length-1):'');
    if(present.length>1&&rest.length&&rest.length<present.length)chips.push({dim:d,neg:true,text:rest.map(v=>'!'+token(V,d,v)).join(', '),label:'Not '+dimLabel(V,d)+': '+names(rest),title:rest.map(v=>valueLabel(V,d,v)).join(', ')});
    else if(set.size)chips.push({dim:d,neg:false,text:[...set].map(v=>token(V,d,v)).join(', '),label:dimLabel(V,d)+': '+names([...set]),title:[...set].map(v=>valueLabel(V,d,v)).join(', ')});
    else chips.push({dim:d,neg:false,text:'',label:dimLabel(V,d)+': none',title:'No '+dimLabel(V,d).toLowerCase()+' selected'});
  }
  return chips;
}
const serializeText=(V,state)=>serialize(V,state).map(c=>c.text).filter(Boolean).join(' + ');
const cloneState=s=>Object.fromEntries(Object.entries(s||{}).filter(([,v])=>v!=null).map(([k,v])=>[k,new Set(v)]));
/* Selection → state. Items carry {facts:{field:value}, primary:field|null}. */
function unionOf(items){const u={};for(const it of items)for(const [d,v] of Object.entries(it.facts))(u[d]||(u[d]=new Set())).add(v);return u}
function keepState(base,items){const s=cloneState(base);for(const [d,vals] of Object.entries(unionOf(items)))s[d]=new Set(vals);return s}
function addState(base,items){const s=cloneState(base);for(const [d,vals] of Object.entries(unionOf(items)))if(s[d])vals.forEach(v=>s[d].add(v));return s}
function excludeState(V,base,items){
  const s=cloneState(base);
  for(const it of items){
    const d=it.primary;if(d==null)continue;
    const all=allValues(V,d),set=s[d]||new Set(all);set.delete(it.facts[d]);
    s[d]=set.size===all.length&&all.every(v=>set.has(v))?null:set;if(s[d]==null)delete s[d];
  }
  return s;
}

/* The report and catalog panes use the same candidate search and field inheritance. */
function querySuggestions(V,query,caret,override){
  const compiled=compile(V,query,override);
  const group=compiled.groups.find(g=>g.parts.some(p=>caret>=p.start&&caret<=p.end));
  const part=group?.parts.find(p=>caret>=p.start&&caret<=p.end);
  if(!part)return {part:null,groups:[]};
  const P=parsePartPrefix(V,part.raw);
  if(!P?.core)return {part,groups:[]};
  let inherited=null;
  for(const prior of group.parts){if(prior===part)break;if(prior.res.force)inherited=prior.res.force}
  const force=P.force||inherited;
  const dims=force?[force]:V.order,pat=buildPatternSpec(P.core,P.verb);
  let found,mode='';
  if(pat?.empty||pat?.parsed?.error||pat?.parsed?.empty)return {part,groups:[]};
  if(pat?.mode==='regex'){found=patternMatch(V,v=>pat.parsed.rx.test(v),dims);mode='regex'}
  else if(pat?.mode==='wildcard'){found=patternMatch(V,compileGlob(pat.glob),dims);mode='pattern'}
  else found=fuzzy(V,pat?.exact??P.core.replace(/^"|"$/g,''),dims);
  return {part,mode,groups:dims.filter(key=>found[key]?.length).map(key=>({key,values:found[key].map(x=>x.v)}))};
}
const api={querySuggestions,norm,score,globMatch,compileGlob,parseRegex,vocabulary,catalogVocabulary,countState,fuzzy,patternMatch,scan,resolve,compile,mergeLayeredState,mergeFix,splitFix,token,serialize,serializeText,keepState,addState,excludeState,unionOf,valueName,valueLabel,dimLabel};
if(typeof module!=='undefined')module.exports=api;
if(typeof document==='undefined'){root.FSNEQuick=api;return}

/* ======================= controller (browser only) ======================= */
const $=(s,el=document)=>el.querySelector(s),$$=(s,el=document)=>[...el.querySelectorAll(s)];
const isMac=/Mac|iPhone|iPad/.test(navigator.platform||navigator.userAgent);
const MOD=isMac?'⌘':'Ctrl';
const kbd=k=>`<kbd>${k}</kbd>`;
/* The only HTML sink: callers build markup from constants and esc()-escaped data values (names, codes, counts). */
const setHTML=(el,markup)=>{
  if(!markup){el.replaceChildren();return}
  const range=document.createRange();range.selectNodeContents(el);
  el.replaceChildren(range.createContextualFragment(markup));
};
const bindings=[],guideContexts=[];
const guideContext=()=>guideContexts.find(c=>c.visible())||null;
let editing=null,toast=()=>{},fDown=null,sugg=null,sIdx=-1,items=[],suggEls=[],suggEnterHint=null,guide=null,guideTab='try',updateRaf=0,measureCtx=null;
const rIC=typeof root.requestIdleCallback==='function'?fn=>root.requestIdleCallback(fn,{timeout:600}):fn=>setTimeout(fn,60);

function sourceRows(b){
  if(b.vocabKey){
    const key=b.vocabKey();
    if(b.vocabRowsRef&&b.vocabKeyVal===key)return b.vocabRowsRef;
    const rows=(b.vocabSource||b.group.source)();
    b.vocabKeyVal=key;b.vocabRowsRef=rows;b.vocab=null;
    return rows;
  }
  return (b.vocabSource||b.group.source)();
}
function vocab(b){
  if(b.vocabKey){
    const key=b.vocabKey();
    if(b.vocab&&b.vocabKeyVal===key)return b.vocab;
    const rows=(b.vocabSource||b.group.source)();
    b.vocabKeyVal=key;b.vocabRowsRef=rows;
    return b.vocab=vocabulary(b.group.defs,rows);
  }
  const rows=(b.vocabSource||b.group.source)();
  if(b.vocab&&b.vocabRows===rows.length&&b.vocabFirst===rows[0]&&b.vocabLast===rows.at(-1))return b.vocab;
  b.vocabRows=rows.length;b.vocabFirst=rows[0];b.vocabLast=rows.at(-1);
  return b.vocab=vocabulary(b.group.defs,rows);
}
function schedulePrewarm(b){
  if(b.prewarmed||!visible(b))return;
  b.prewarmed=true;
  rIC(()=>{b.prewarmed=false;if(visible(b))vocab(b)});
}
const count=(b,state)=>{
  const V=vocab(b),fast=countState(V,state);
  return fast!=null?fast:root.FSNEFilters.countMatches(sourceRows(b),state);
};
const visible=b=>b.sheet.getClientRects().length>0;
const modal=()=>document.querySelector('dialog[open]');
const sheetRows=b=>b.sheetState()?.rows||[];
const pathOf=(b,row)=>(row?b.path(row):[]).filter(([,v])=>v!=null).map(([d,v])=>[d,String(v)]);
const pathKey=path=>{let k='';for(let i=0;i<path.length;i++)k+=(i?'\x01':'')+path[i][0]+'\0'+path[i][1];return k};

function item(b,r,c,own){
  const row=sheetRows(b)[r];if(!row)return null;
  const path=pathOf(b,row);if(!path.length)return null;
  const colDim=c>=0?b.colDim?.(c):null,V=vocab(b);
  let facts=path;
  if(colDim){const hit=path.find(([d])=>d===colDim);if(hit)facts=[hit]}
  else if(own)facts=path.slice(-1);
  const primary=colDim||own||b.tree?facts.at(-1)[0]:null;
  const pk=pathKey(path);
  return {key:pk+'|'+c+(own?'|own':''),path:pk,c,facts:Object.fromEntries(facts),primary,
    label:facts.map(([d,v])=>valueName(V,d,v)).join(' · ')};
}
function toggle(b,r,c,own){
  const it=item(b,r,c,own);if(!it){toast('This row has no Brand, Parent SKU or Town to filter on');return}
  if(b.sel.has(it.key))b.sel.delete(it.key);else b.sel.set(it.key,it);
}
function range(b,from,to){
  b.sel.clear();
  const r1=Math.min(from.r,to.r),r2=Math.max(from.r,to.r),c1=Math.min(from.c,to.c),c2=Math.max(from.c,to.c);
  for(let r=r1;r<=r2&&b.sel.size<2000;r++)for(let c=c1;c<=c2;c++){const it=item(b,r,c,false);if(it)b.sel.set(it.key,it)}
}
function paint(b){
  if(b.hadPaint){
    $$('.qf-sel',b.T).forEach(x=>x.classList.remove('qf-sel'));$$('tr.qf-dim',b.T).forEach(x=>x.classList.remove('qf-dim'));
    b.hadPaint=false;
  }
  if(!b.sel.size){b.fx.classList.remove('qf-has-sel');return}
  const rows=sheetRows(b),trs=b.T.tBodies[0].rows,index=new Map();
  rows.forEach((row,i)=>index.set(pathKey(pathOf(b,row)),i));
  for(const it of b.sel.values()){const i=index.get(it.path);const td=i!=null&&trs[i]?.cells[it.c+1];if(td)td.classList.add('qf-sel')}
  if(editing!==b&&!b.group.previewing){
    const u=unionOf(b.sel.values());
    rows.forEach((row,i)=>{if(pathOf(b,row).some(([d,v])=>u[d]&&!u[d].has(v)))trs[i]?.classList.add('qf-dim')});
  }
  b.hadPaint=true;
  b.fx.classList.toggle('qf-has-sel',editing!==b);
}
function example(b){
  const V=vocab(b);
  return V.example??=buildExample(V);
}
function buildExample(V){
  const pick=(d,limit)=>{
    const out=[],seen=new Set(),list=V.dims.get(d)?.list||[];
    for(let i=0;i<list.length&&out.length<limit;i++){
      const w=words(list[i].name).find(x=>x.length>=3&&!/^\d+$/.test(x));
      if(w&&!seen.has(w)){seen.add(w);out.push(w)}
    }
    return out;
  };
  const brands=pick('brand',2),place=pick('town',1);
  if(!place.length&&V.dims.has('depot'))place.push(...pick('depot',1));
  return [brands.join(', '),place[0]].filter(Boolean).join(' + ')||(V.dims.has('depot')?'type a brand, depot or F-S-N-E':'type a brand, parent or town');
}
function drawIdle(b){
  if(editing===b)return;
  if(!visible(b)){b.idleDirty=true;return}
  b.idleDirty=false;
  const committed=b.group.committed(),snap=b.group.snapshot(committed),selSize=b.sel.size;
  if(!selSize&&b.idleSnap===snap&&b.idleSel===0&&b.idleHtml!=null){paint(b);schedulePrewarm(b);return}
  b.idleSnap=snap;b.idleSel=selSize;
  const V=vocab(b),chips=serialize(V,committed);
  let h='';
  if(selSize){
    const sel=[...b.sel.values()],u=unionOf(sel),n=count(b,keepState(committed,sel));
    const parts=Object.entries(u).map(([d,s])=>`${esc(dimLabel(V,d))}: ${esc([...s].slice(0,2).map(v=>valueName(V,d,v)).join(', '))}${s.size>2?' +'+(s.size-2):''}`);
    h+=`<span class="qf-hud"><b>Keep</b> ${parts.join(' · ')} → <b>${n.toLocaleString('en-US')}</b> ${esc(b.noun)}</span><span class="qf-keys">${kbd('F')} keep ${kbd('X')} exclude ${kbd('+')} add ${kbd('Esc')}</span>`;
  }
  h+=chips.map((c,i)=>`<span class="qf-chip${c.neg?' neg':''}" data-chip="${i}" title="${esc(c.title)} — click to edit">${esc(c.label)}<button type="button" data-rm="${i}" aria-label="Remove ${esc(c.label)}">×</button></span>`).join('');
  if(chips.length)h+=`<button type="button" class="qf-chip qf-clear" data-clear title="Clear all filters (Shift+Backspace)">Clear</button>`;
  else if(!selSize)h+=`<span class="qf-ph">${kbd('/')} quick filter · e.g. <code>${esc(example(b))}</code></span>`;
  if(b.idleHtml!==h){b.idleHtml=h;setHTML(b.qf,h)}
  paint(b);
  schedulePrewarm(b);
}
function bindingAt(el){const sheet=el?.closest?.('.sheet');return bindings.find(b=>b.sheet===sheet)||null}
function activeBinding(target){
  const own=bindingAt(target),dlg=modal();
  if(own)return !dlg||dlg.contains(own.sheet)?own:null;
  return bindings.find(b=>visible(b)&&(!dlg||dlg.contains(b.sheet)))||null;
}
function focusSheet(b){b.wrap.focus({preventScroll:true})}

/* ---------- committing ---------- */
function commit(b,state,label,{fly,keep}={}){
  const g=b.group,before=g.snapshot(g.committed());
  g.apply(state);
  if(g.snapshot(state)===before){toast('No change — the filter already looks like that');return false}
  if(keep)b.last={before,after:g.snapshot(state),on:true};else b.last=null;
  toast(label);
  const old=g.restore(before),key=s=>JSON.stringify(s?[...s].sort():null);
  const changed=[...new Set([...Object.keys(state),...Object.keys(old)])].filter(d=>key(state[d])!==key(old[d]));
  if(fly)requestAnimationFrame(()=>flyTo(b,fly,changed));
  return true;
}
function act(b,kind){
  const sel=[...b.sel.values()],V=vocab(b),base=b.group.committed(),fly=sel.slice(0,8).map(it=>({label:it.label,rect:cellRect(b,it)})).filter(x=>x.rect);
  const names=sel.slice(0,3).map(it=>it.label).join(', ')+(sel.length>3?' …':'');
  let state,label;
  if(kind==='keep'){state=keepState(base,sel);label='Kept '+names+' — F again shows everything'}
  if(kind==='add'){state=addState(base,sel);label='Added '+names+' to the filter'}
  if(kind==='exclude'){
    const usable=sel.filter(it=>it.primary);
    if(!usable.length){toast('X excludes one value — Ctrl+click a Town, Brand or Material cell');return}
    state=excludeState(V,base,usable);
    const empty=Object.entries(state).find(([,s])=>s&&!s.size);if(empty){toast('That would hide every '+dimLabel(V,empty[0]).toLowerCase());return}
    label='Excluded '+usable.slice(0,3).map(it=>valueName(V,it.primary,it.facts[it.primary])).join(', ');
  }
  b.sel.clear();
  if(!commit(b,state,label,{fly:fly.map(f=>({...f,neg:kind==='exclude'})),keep:kind==='keep'}))drawIdle(b);
}
function cellRect(b,it){
  const rows=sheetRows(b),i=rows.findIndex(row=>pathKey(pathOf(b,row))===it.path);
  return i>=0?b.T.tBodies[0].rows[i]?.cells[it.c+1]?.getBoundingClientRect():null;
}
function removeChip(b,i){
  const V=vocab(b),chips=serialize(V,b.group.committed()),c=chips[i];if(!c)return;
  const s=cloneState(b.group.committed());delete s[c.dim];
  commit(b,s,'Removed '+c.label+' — Ctrl+Z brings it back');
}
function clearAll(b){
  if(!Object.keys(b.group.committed()).some(k=>b.group.committed()[k]!=null)){toast('No filters to clear');return}
  commit(b,{},'Cleared all filters — Ctrl+Z brings them back');
}
function undo(b,redo){
  const ok=redo?b.group.redo():b.group.undo();b.last=null;
  toast(ok?(redo?'Redo':'Undo')+': '+(serialize(vocab(b),b.group.committed()).map(c=>c.label).join(' · ')||'no filters'):redo?'Nothing to redo':'Nothing to undo');
  drawIdle(b);
}

/* ---------- chip flight ---------- */
function flyTo(b,sources,dims){
  const targets=[...new Set(dims)].map(d=>b.group.controls.find(c=>c.key===d)?.button).filter(t=>t&&t.getClientRects().length);
  if(!targets.length||!sources.length)return;
  const layer=modal()||document.body;
  sources.forEach((src,i)=>{
    const t=targets[i%targets.length].getBoundingClientRect(),el=document.createElement('div');
    el.className='qf-fly'+(src.neg?' neg':'');el.textContent=src.label.length>28?src.label.slice(0,27)+'…':src.label;layer.append(el);
    const x=src.rect.left+src.rect.width/2,y=src.rect.top+src.rect.height/2;el.style.left=x+'px';el.style.top=y+'px';
    requestAnimationFrame(()=>requestAnimationFrame(()=>{el.style.transitionDelay=i*40+'ms';el.style.transform=`translate(calc(-50% + ${t.left+t.width/2-x}px),calc(-50% + ${t.top+t.height/2-y}px)) scale(.55)`;el.style.opacity='.1'}));
    setTimeout(()=>el.remove(),1000);
  });
  setTimeout(()=>targets.forEach(t=>{t.classList.remove('qf-pulse');void t.offsetWidth;t.classList.add('qf-pulse')}),560);
}

/* ---------- formula-bar editing (overlay, commit-on-Enter, active filters at bottom) ---------- */
function scheduleUpdate(b){
  if(updateRaf)return;
  updateRaf=requestAnimationFrame(()=>{updateRaf=0;if(editing===b)updateBar(b)});
}
function flushUpdate(b){
  if(updateRaf){cancelAnimationFrame(updateRaf);updateRaf=0;if(editing===b)updateBar(b)}
}
function openBar(b,{append,chip}={}){
  if(editing&&editing!==b)closeBar(editing);
  if(editing===b){b.input?.focus();return}
  const V=vocab(b),committed=b.group.committed(),hadSel=b.sel.size>0;
  let baseState=cloneState(committed),q='',selectAll=false;
  if(chip!=null){
    const chips=serialize(V,committed),c=chips[chip];
    if(c){q=c.text;delete baseState[c.dim];selectAll=true}
  }else if(hadSel){
    const u=unionOf(b.sel.values());
    for(const d of Object.keys(u))delete baseState[d];
    q=Object.entries(u).map(([d,s])=>[...s].map(v=>token(V,d,v)).join(', ')).filter(Boolean).join(' + ');
    if(append!=null)q=q?q+' + '+append:append;
  }else if(append!=null){
    q=append;
  }
  b.sel.clear();
  editing=b;b.baseState=baseState;b.override=b.override||new Map();
  b.lastSuggKey='';b.lastSuggStart=-1;b.lastSuggScroll=-1;b.lastPillsHtml=null;b.lastActiveHtml=null;b.lastReadoutHtml=null;b.idleHtml=null;b.idleSnap=null;b.geom=null;b.geomReady=false;
  const nbText=$('.nb',b.fx)?.textContent||'A1';
  b.fx.classList.add('qf-editing');b.fx.classList.remove('qf-has-sel');
  setHTML(b.qf,`<span class="qf-nb">${esc(nbText)}</span><span class="qf-fi">ƒx</span><div class="qf-edit"><input class="qf-input" spellcheck="false" autocomplete="off" aria-label="Quick filter query" placeholder="Brand, parent or town — “,”/or · “+”/and/in · “!”/not/except · *wild* · /regex/"><div class="qf-pills" aria-live="polite"></div><div class="qf-active" hidden></div></div><div class="qf-readout"></div>`);
  const input=b.input=$('.qf-input',b.qf);
  b.pillsEl=$('.qf-pills',b.qf);b.activeEl=$('.qf-active',b.qf);b.readoutEl=$('.qf-readout',b.qf);
  input.value=q;input.focus({preventScroll:true});
  if(selectAll)input.setSelectionRange(0,q.length);else input.setSelectionRange(q.length,q.length);
  input.oninput=()=>{sIdx=-1;scheduleUpdate(b)};
  input.onkeydown=e=>barKey(b,e);
  input.onclick=()=>{flushUpdate(b);suggest(b)};
  input.onkeyup=e=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){flushUpdate(b);suggest(b)}};
  input.onblur=()=>setTimeout(()=>{if(editing===b&&document.activeElement!==input&&!b.qf.matches(':hover')&&!sugg?.matches(':hover'))closeBar(b)},150);
  b.activeEl.onmousedown=e=>{
    const rm=e.target.closest('[data-base-rm]');
    if(rm){e.preventDefault();delete b.baseState[rm.dataset.baseRm];updateBar(b);input.focus({preventScroll:true});return}
    if(e.target.closest('[data-base-clear]')){e.preventDefault();b.baseState={};updateBar(b);input.focus({preventScroll:true});return}
    const ed=e.target.closest('[data-base-edit]');
    if(ed){
      e.preventDefault();
      const dim=ed.dataset.baseEdit,c=serialize(vocab(b),{[dim]:b.baseState[dim]})[0];
      if(!c)return;
      delete b.baseState[dim];
      const cur=input.value.trim(),next=cur?cur+' + '+c.text:c.text;
      input.value=next;
      input.setSelectionRange(cur?cur.length+3:0,next.length);
      updateBar(b);input.focus({preventScroll:true});
    }
  };
  updateBar(b);
  paint(b);
}
function updateBar(b){
  const input=b.input;if(!input||editing!==b)return;
  // Phase 1 (reads only): capture layout geometry before any DOM mutation to avoid forced sync reflow.
  const scrollLeft=input.scrollLeft;
  if(!b.geom&&b.geomReady)barGeom(b);
  // Phase 2 (compute) + Phase 3 (writes): compile, update pills/active/readout, then update suggestions.
  const V=vocab(b),q=input.value,scanned=scan(q);
  b.res=compile(V,q,b.override,scanned);
  b.merged=mergeLayeredState(V,b.baseState,b.res);
  const layoutChanged=drawPills(b);
  if(q.trim())suggest(b,scanned,scrollLeft);else hideSuggest();
  if(layoutChanged||!b.geomReady){
    b.geomReady=true;
    requestAnimationFrame(()=>{if(editing===b){b.geom=null;if(sugg&&!sugg.hidden)sugg.style.top=(barGeom(b).qfBottom+4)+'px'}});
  }
}
function zeroHint(b,state){
  const V=vocab(b);let best=null;
  for(const d of Object.keys(state)){const s={...state};delete s[d];const n=count(b,s);if(n&&(!best||n>best.n))best={d,n}}
  return best?` Removing ${esc(dimLabel(V,best.d))} gives ${best.n.toLocaleString('en-US')}.`:'';
}
function drawPills(b){
  const V=vocab(b),res=b.res,merged=b.merged,el=b.pillsEl,actEl=b.activeEl,roEl=b.readoutEl;
  if(!el)return;
  const hasTyped=res.groups.some(g=>g.parts.length);
  let h='';
  res.groups.forEach(g=>{
    if(!g.parts.length)return;
    if(h)h+='<span class="qf-op">AND</span>';
    h+=g.parts.map(p=>{
      const r=p.res,isErr=r.kind==='none'||r.kind==='error',cls=isErr?' err':r.neg?' neg':g.mixed?' err':'';
      const multi=(r.kind==='fuzzy'||r.kind==='pattern')&&r.vals.size>1;
      const dim=r.dim?`<em>${esc(dimLabel(V,r.dim))}${multi?' ▾':''}:</em> `:'';
      const typo=r.typo?' <em title="Matched despite a typo">~</em>':'';
      const modeTag=r.kind==='pattern'&&r.mode==='regex'?' <em title="Regular expression match">re</em>':'';
      const others=(r.kind==='fuzzy'||r.kind==='pattern')&&!r.force&&Object.keys(r.others).length?` <em title="Tab switches field">⇥ ${Object.entries(r.others).map(([d,n])=>n+' '+esc(dimLabel(V,d).toLowerCase())).join(', ')}</em>`:'';
      const tip=r.detail?` title="${esc(r.detail)}"`:'';
      return `<span class="qf-pill${cls}"${tip}>${r.neg&&!isErr?'NOT ':''}${dim}${esc(r.label||r.core)}${modeTag}${typo}${others}</span>`;
    }).join('<span class="qf-op">or</span>');
  });
  for(const hint of res.hints)h+=`<span class="qf-hint">⚠ ${esc(hint.text)} ${kbd('Tab')} <button type="button" data-fix>${hint.type==='onedim'?'use “,” instead':'split with “+”'}</button></span>`;
  const n=count(b,merged.state),total=V.rowCount;
  if(!n&&!res.errors.length&&(hasTyped||Object.keys(merged.state).length))h+=`<span class="qf-hint">No ${esc(b.noun)} match.${zeroHint(b,merged.state)}</span>`;
  if(!hasTyped&&!res.hints.length)h+=`<span class="qf-tip">Type names, <code>or</code>/<code>and</code>/<code>in</code>/<code>except</code>, <code>*</code> wildcards, or <code>/regex/</code> · ${kbd('Enter')} apply · ${kbd('Esc')} cancel</span>`;
  let layoutChanged=false;
  if(b.lastPillsHtml!==h){
    b.lastPillsHtml=h;setHTML(el,h);layoutChanged=true;
    const fix=$('[data-fix]',el);if(fix)fix.onmousedown=e=>{e.preventDefault();applyFix(b)};
  }
  const activeChips=serialize(V,b.baseState);
  let ah='';
  if(activeChips.length){
    ah=`<span class="qf-active-lbl">Active</span>`+activeChips.map(c=>{
      const eff=merged.effects[c.dim];
      const effCls=eff==='replaced'?' is-replaced':eff==='narrowed'?' is-narrowed':'';
      const effTip=eff==='replaced'?' — replaced by query above':eff==='narrowed'?' — narrowed by exclusion above':' — click to edit';
      return `<span class="qf-chip${c.neg?' neg':''}${effCls}" data-base-edit="${esc(c.dim)}" title="${esc(c.title+effTip)}">${esc(c.label)}<button type="button" data-base-rm="${esc(c.dim)}" aria-label="Remove ${esc(c.label)}">×</button></span>`;
    }).join('')+`<button type="button" class="qf-chip qf-clear" data-base-clear title="Clear active filters">Clear</button>`;
  }
  if(b.lastActiveHtml!==ah){
    b.lastActiveHtml=ah;
    actEl.hidden=!ah;
    setHTML(actEl,ah);
    layoutChanged=true;
  }
  const rh=`<b>${n.toLocaleString('en-US')}</b> of ${total.toLocaleString('en-US')} ${esc(b.noun)}<small>${kbd('Enter')} to apply</small>`;
  if(b.lastReadoutHtml!==rh){b.lastReadoutHtml=rh;setHTML(roEl,rh)}
  return layoutChanged;
}
function applyFix(b){
  const hint=b.res?.hints[0];if(!hint)return false;
  const input=b.input;
  input.value=hint.type==='onedim'?mergeFix(input.value,hint.first,hint.second):splitFix(vocab(b),input.value,hint.group,b.override);
  input.setSelectionRange(input.value.length,input.value.length);updateBar(b);
  toast(hint.type==='onedim'?'Changed “+” to “,” — either value now matches':'Split into separate “+” groups');
  return true;
}
function partAtCaret(input,scanned){
  const pos=input.selectionStart,groups=scanned||scan(input.value);
  for(const g of groups){
    for(const p of g.parts)if(pos>=p.start&&pos<=p.end)return {p,g};
  }
  return null;
}
function groupForceBefore(V,g,target){
  let force=null;
  for(const p of g.parts){
    if(p===target)break;
    const pr=parsePartPrefix(V,p.raw);
    if(pr?.force)force=pr.force;
  }
  return force;
}
function cycleField(b){
  const input=b.input,hit=partAtCaret(input),V=vocab(b);
  const r=hit&&resolve(V,hit.p.raw,b.override,groupForceBefore(V,hit.g,hit.p));
  if(!r||(r.kind!=='fuzzy'&&r.kind!=='pattern')){toast('Tab switches the field of a typed word or pattern; this one is exact');return}
  const options=[r.dim,...Object.keys(r.others)];if(options.length<2){toast('“'+r.word+'” only matches '+dimLabel(V,r.dim));return}
  const next=options.length>1?options[1]:r.dim;
  // Keep cycling in field order: the current choice moves to the back.
  const order=V.order.filter(d=>options.includes(d)),to=order[(order.indexOf(r.dim)+1)%order.length]||next;
  b.override.set(r.key||norm(r.word),to);updateBar(b);toast('“'+r.word+'” now means '+dimLabel(V,to));
}
function closeBar(b){
  if(updateRaf){cancelAnimationFrame(updateRaf);updateRaf=0}
  editing=null;hideSuggest();b.baseState=null;b.input=null;b.pillsEl=null;b.activeEl=null;b.readoutEl=null;b.geom=null;b.geomReady=false;
  b.fx.classList.remove('qf-editing');
  drawIdle(b);
}
function commitBar(b){
  flushUpdate(b);
  const input=b.input,V=vocab(b);
  const res=b.res||compile(V,input.value,b.override);
  if(res.errors.length){toast(res.errors[0].label+(res.errors[0].detail?' — '+res.errors[0].detail:''));return}
  const merged=b.merged||mergeLayeredState(V,b.baseState,res);
  if(merged.empty.length){toast('Nothing is left for '+merged.empty.map(d=>dimLabel(V,d)).join(', ')+' — change the query');return}
  const fly=$$('.qf-pill:not(.err)',b.qf).slice(0,8).map(el=>({rect:el.getBoundingClientRect(),label:el.textContent.replace(/\s*⇥.*$/,''),neg:el.classList.contains('neg')}));
  closeBar(b);
  if(!commit(b,merged.state,'Applied: '+(serialize(V,merged.state).map(c=>c.label).join(' · ')||'no filters'),{fly}))drawIdle(b);
  focusSheet(b);
}
function barKey(b,e){
  if(e.key==='ArrowDown'){flushUpdate(b);if(items.length){e.preventDefault();moveSuggest(Math.min(items.length-1,sIdx+1));return}}
  if(e.key==='ArrowUp'){flushUpdate(b);if(items.length){e.preventDefault();moveSuggest(Math.max(-1,sIdx-1));return}}
  if(e.key==='Enter'){e.preventDefault();flushUpdate(b);if(sIdx>=0&&sugg&&!sugg.hidden){pick(b,sIdx);return}commitBar(b);return}
  if(e.key==='Escape'){e.preventDefault();e.stopPropagation();if(sIdx>=0){moveSuggest(-1);return}closeBar(b);focusSheet(b);toast('Cancelled');return}
  if(e.key==='Tab'){e.preventDefault();flushUpdate(b);if(applyFix(b))return;cycleField(b)}
}

/* ---------- suggestions (cache-first, zero-rebuild ↑/↓ highlight, cached geometry) ---------- */
function hideSuggest(){if(sugg)sugg.hidden=true;items=[];suggEls=[];suggEnterHint=null;sIdx=-1;if(editing)editing.lastSuggKey=''}
function moveSuggest(nextIdx){
  if(nextIdx===sIdx)return;
  if(sIdx>=0&&suggEls[sIdx])suggEls[sIdx].classList.remove('on');
  sIdx=nextIdx;
  if(sIdx>=0&&suggEls[sIdx]){suggEls[sIdx].classList.add('on');suggEls[sIdx].scrollIntoView({block:'nearest'})}
  if(suggEnterHint)suggEnterHint.textContent=sIdx>=0?' use pick':' apply';
}
function barGeom(b){
  if(!b.geom){
    const ir=b.input.getBoundingClientRect(),qr=b.qf.getBoundingClientRect();
    b.geom={inputLeft:ir.left,qfBottom:qr.bottom};
    if(!b.inputFont)b.inputFont=getComputedStyle(b.input).font;
  }
  return b.geom;
}
function positionSuggest(b,p,forceTop,scrollLeftArg){
  const input=b.input,scrollLeft=scrollLeftArg!=null?scrollLeftArg:input.scrollLeft,g=barGeom(b);
  if(forceTop||p.start!==b.lastSuggStart||scrollLeft!==b.lastSuggScroll){
    b.lastSuggStart=p.start;b.lastSuggScroll=scrollLeft;
    if(!measureCtx)measureCtx=document.createElement('canvas').getContext('2d');
    measureCtx.font=b.inputFont;
    const x=g.inputLeft+(p.start?measureCtx.measureText(input.value.slice(0,p.start)).width:0)-scrollLeft;
    sugg.style.left=Math.max(8,Math.min(x,innerWidth-448))+'px';
    sugg.style.top=(g.qfBottom+4)+'px';
  }
}
function suggest(b,scanned,scrollLeftArg){
  const input=b.input;if(!input||editing!==b){hideSuggest();return}
  const V=vocab(b),hit=partAtCaret(input,scanned);
  if(!hit){hideSuggest();return}
  const {p,g}=hit,P=parsePartPrefix(V,p.raw);
  if(!P||!P.core){hideSuggest();return}
  const force=P.force||groupForceBefore(V,g,p);
  const dims=force?[force]:V.order;
  const pat=buildPatternSpec(P.core,P.verb);
  let skCore='',modeTag='',searchKind='fuzzy',searchArg='';
  if(pat){
    if(pat.empty){hideSuggest();return}
    if(pat.mode==='regex'){
      if(pat.parsed.empty||pat.parsed.error){hideSuggest();return}
      searchKind='regex';searchArg=pat.parsed;modeTag=' · regex';skCore='re:'+pat.parsed.display;
    }else if(pat.mode==='wildcard'){
      searchKind='glob';searchArg=pat.glob;modeTag=' · pattern';skCore='gl:'+pat.glob;
    }else{
      const raw=pat.exact;if(!compact(raw)){hideSuggest();return}
      searchKind='fuzzy';searchArg=raw;skCore='ex:'+raw;
    }
  }else{
    const raw=P.core.replace(/^"|"$/g,'');
    if(!compact(raw)){hideSuggest();return}
    searchKind='fuzzy';searchArg=raw;skCore=raw;
  }
  const sk=skCore+'|'+dims.join(',')+'|'+p.start+'|'+(P.neg?1:0);
  if(sugg&&!sugg.hidden&&b.lastSuggKey===sk){
    positionSuggest(b,p,!b.geom,scrollLeftArg);
    return;
  }
  let found;
  if(searchKind==='regex')found=patternMatch(V,rawVal=>searchArg.rx.test(rawVal),dims);
  else if(searchKind==='glob')found=patternMatch(V,compileGlob(searchArg),dims);
  else found=fuzzy(V,searchArg,dims);
  b.lastSuggKey=sk;items=[];
  let h='';
  for(const d of dims){
    const list=found[d].slice(0,d==='parent'?6:4);if(!list.length)continue;
    h+=`<div class="qf-sg-h"><span>${esc(dimLabel(V,d))}</span><span>${found[d].length} match${found[d].length===1?'':'es'}${modeTag}</span></div>`;
    for(const x of list){items.push({d,v:x.v,p,neg:P.neg});const e=V.dims.get(d).values.get(x.v);
      h+=`<div class="qf-sg-i${items.length-1===sIdx?' on':''}" data-i="${items.length-1}"><span>${esc(e.name)}${d==='parent'&&e.name!==e.value?` <small>${esc(e.value)}</small>`:''}</span><small>${e.weight.toLocaleString('en-US')} ${esc(b.noun)}</small></div>`}
  }
  if(!items.length){hideSuggest();return}
  h+=`<div class="qf-sg-f"><span>${kbd('↑')}${kbd('↓')} pick</span><span>${kbd('Enter')}<span data-sg-enter>${sIdx>=0?' use pick':' apply'}</span></span><span>${kbd('Tab')} switch field</span><span>${kbd('Esc')} cancel</span></div>`;
  if(!sugg){
    sugg=document.createElement('div');sugg.className='qf-sugg';sugg.setAttribute('role','listbox');
    sugg.onmousedown=e=>{const row=e.target.closest('.qf-sg-i');if(row&&editing){e.preventDefault();pick(editing,+row.dataset.i)}};
  }
  const layer=modal()||document.body;if(sugg.parentNode!==layer)layer.append(sugg);
  setHTML(sugg,h);sugg.hidden=false;
  suggEls=$$('.qf-sg-i',sugg);
  suggEnterHint=$('[data-sg-enter]',sugg);
  if(sIdx>=0&&suggEls[sIdx])suggEls[sIdx].scrollIntoView({block:'nearest'});
  positionSuggest(b,p,true,scrollLeftArg);
}
function pick(b,i){
  const it=items[i];if(!it)return;const input=b.input,p=it.p,V=vocab(b);
  const lead=p.raw.match(/^\s*/)[0],tail=p.raw.match(/\s*$/)[0],neg=it.neg?'!':'';
  const t=lead+neg+token(V,it.d,it.v)+tail;
  input.value=input.value.slice(0,p.start)+t+input.value.slice(p.end);
  const pos=p.start+t.length;input.setSelectionRange(pos,pos);sIdx=-1;updateBar(b);
}

/* ---------- mouse ---------- */
function onMouseDown(e){
  if(e.button!==0||!(e.ctrlKey||e.metaKey||e.shiftKey||e.altKey))return;
  if(e.target.closest('tbody td'))e.preventDefault();
}
function onClick(b,e){
  // Expand toggles, DOH buttons and note badges keep their own click.
  if(e.target.closest('button,a,input,select,summary,[role="button"]'))return;
  const td=e.target.closest('td');if(!td||td.parentNode.parentNode!==b.T.tBodies[0]||td.classList.contains('empty'))return;
  const r=td.parentNode.sectionRowIndex,c=td.cellIndex-1,mod=isMac?e.metaKey:e.ctrlKey||e.metaKey;
  if(editing===b)closeBar(b);
  if(td.classList.contains('rn')){e.stopPropagation();if(!mod)b.sel.clear();toggle(b,r,-1,false);b.anchor={r,c:-1};focusSheet(b);drawIdle(b);return}
  if(mod||e.altKey){e.stopPropagation();e.preventDefault();toggle(b,r,c,e.altKey);b.anchor={r,c};focusSheet(b);drawIdle(b);return}
  if(e.shiftKey&&b.anchor){e.stopPropagation();e.preventDefault();range(b,b.anchor,{r,c});focusSheet(b);drawIdle(b);return}
  b.anchor={r,c};
  if(b.sel.size){b.sel.clear();drawIdle(b)}
}

/* ---------- keyboard ---------- */
const typeable=/^[\p{L}\p{N}"!^*]$/u;
function onKey(e){
  if(e.defaultPrevented||e.isComposing)return;
  if(guide&&guide.classList.contains('on')&&e.key==='Escape'&&!e.target.closest?.('.qf-input')){e.preventDefault();closeGuide();return}
  if(e.target.closest?.('input,textarea,select,[contenteditable="true"]'))return;
  const b=activeBinding(e.target),inSheet=b&&b===bindingAt(e.target),ctrl=isMac?e.metaKey:e.ctrlKey,k=e.key;
  if(ctrl&&!e.altKey&&(k==='z'||k==='Z')){if(!b)return;e.preventDefault();undo(b,e.shiftKey);return}
  if(!isMac&&e.ctrlKey&&!e.altKey&&!e.shiftKey&&(k==='y'||k==='Y')){if(!b)return;e.preventDefault();undo(b,true);return}
  if(e.ctrlKey||e.metaKey||e.altKey)return;
  if(k==='?'){if(!b&&!guide?.classList.contains('on'))return;e.preventDefault();toggleGuide();return}
  if(k==='/'){if(!b)return;e.preventDefault();openBar(b);return}
  if(!inSheet)return;
  const st=b.sheetState(),lower=k.toLowerCase();
  // Shift+Esc is Chrome's task manager; the page never acts on it.
  if(k==='Escape'){if(!e.shiftKey&&b.sel.size){b.sel.clear();drawIdle(b)}return}
  if(k===' '){e.preventDefault();if(st?.on){toggle(b,st.r,st.c,false);b.anchor={r:st.r,c:st.c};drawIdle(b)}else toast('Click a cell first, then Space selects it');return}
  if(k==='Backspace'||k==='Delete'){e.preventDefault();if(e.shiftKey)clearAll(b);else{const n=serialize(vocab(b),b.group.committed()).length;if(n)removeChip(b,n-1);else toast('No filters to remove')}return}
  if(k==='+'){e.preventDefault();if(b.sel.size)act(b,'add');else toast('Ctrl+click cells first, then + adds them to the filter');return}
  if(lower==='x'&&b.sel.size){e.preventDefault();act(b,'exclude');return}
  if(lower==='f'){
    if(e.repeat){if(fDown)e.preventDefault();return}
    if(b.sel.size){e.preventDefault();fDown={b,t:performance.now()};b.group.preview(keepState(b.group.committed(),[...b.sel.values()]));return}
    const last=b.last,now=b.group.snapshot(b.group.committed());
    if(last&&now===(last.on?last.after:last.before)){
      e.preventDefault();b.group.apply(b.group.restore(last.on?last.before:last.after));last.on=!last.on;
      toast(last.on?'Filtered again — F shows everything':'Showing everything — F filters again');drawIdle(b);return;
    }
  }
  if(typeable.test(k)){e.preventDefault();openBar(b,{append:k})}
}
function onKeyUp(e){
  if(!fDown||e.key.toLowerCase()!=='f')return;
  const {b,t}=fDown,held=performance.now()-t;fDown=null;
  if(held<350)act(b,'keep');
  else{b.group.endPreview();drawIdle(b);toast('Peek ended — tap F to apply')}
}

/* ---------- guide ---------- */
function steps(b){
  const V=b&&vocab(b),ex=b?example(b):'',bt=b?.group.defs.map(d=>d.key)||[];
  const listOf=d=>V?.dims.get(d)?.list||[];
  const first=(d,i=0)=>listOf(d)[i]??null;
  const b1=first('brand',0),b2=first('brand',1),t1=first('town',0),t2=first('town',1);
  const frag=e=>e?words(e.name).find(w=>w.length>=3)||norm(e.name):'';
  const typo=w=>w&&w.length>=5?w.slice(0,2)+w[3]+w[2]+w.slice(4):w;
  const hasMatch=q=>{if(!V||!q)return false;const r=compile(V,q);return !r.errors.length&&!r.empty.length&&count(b,r.state)>0};

  // Build a live plain-English query guaranteed to match rows in this report.
  const bPref=frag(b1).slice(0,3);
  const bFamily=bPref?listOf('brand').filter(e=>norm(e.name).startsWith(bPref)):[];
  let nlQuery='';
  if(bFamily.length>=2){
    const cand=`brands starting with ${bPref} except "${bFamily[1].name}"`+(bt.includes('town')&&t1?` not in ${frag(t1)}`:'');
    if(hasMatch(cand))nlQuery=cand;
  }
  if(!nlQuery&&b1&&b2){
    const f1=frag(b1),f2=frag(b2);
    const cand=f1&&f2&&f1!==f2?`${f1} or ${f2}`+(bt.includes('town')&&t1?` in ${frag(t1)}`:''):'';
    if(hasMatch(cand))nlQuery=cand;
  }
  if(!nlQuery&&bPref&&hasMatch(`brands starting with ${bPref}`))nlQuery=`brands starting with ${bPref}`;

  // Build a live wildcard/regex query guaranteed to match multiple items in this report.
  let patQuery='',patExpect='Matches every value fitting the pattern (shown with re) and applies exclusions on Enter.';
  const sizes=[...new Set(listOf('parent').flatMap(e=>(e.name.match(/\b\d+(?:ml|g)\b/gi)||[]).map(s=>s.toLowerCase())))];
  if(sizes.length>=2){
    const cand=`sku:/(${sizes[0]}|${sizes[1]})/`+(bt.includes('town')&&t1?` except ${frag(t1)}`:'');
    if(hasMatch(cand)){patQuery=cand;patExpect=`Selects all Parent SKUs matching ${sizes[0]} or ${sizes[1]} (shown with re)`+(bt.includes('town')&&t1?` and excludes ${esc(t1.name)}.`:'.')}
  }
  if(!patQuery){
    const prefixes=[];
    for(const e of listOf('brand')){const p=frag(e).slice(0,3);if(p.length>=3&&!prefixes.includes(p))prefixes.push(p);if(prefixes.length>=2)break}
    if(prefixes.length>=2){
      const cand=`brand:/^(${prefixes[0]}|${prefixes[1]})/`+(bt.includes('town')&&t1?` except ${frag(t1)}`:'');
      if(hasMatch(cand))patQuery=cand;
    }
  }
  if(!patQuery&&bPref&&hasMatch(`brand:${bPref}*`))patQuery=`brand:${bPref}*`;

  return [
    {t:'Type a filter',d:`Press ${kbd('/')} (or click the formula bar) and type. Use <code>,</code>/<code>or</code>, <code>+</code>/<code>and</code>/<code>in</code>, and <code>!</code>/<code>not</code>/<code>except</code>. Pills and row count update instantly as you type; the table updates once on ${kbd('Enter')}, and ${kbd('Esc')} cancels cleanly.`,reel:'type',q:ex,e:'Pills name each match (Brand ▾ = several brands). On Enter, chips fly into the dropdowns above the table.'},
    {t:'Build on active filters',d:`Already-applied filters stay in the <b>ACTIVE</b> strip at the bottom of the pane so your input starts clean. Typing a new field adds to them (AND), an exclusion narrows the same field, and a positive value replaces it. Click <code>×</code> to drop an active chip or click the chip to edit its text.`,reel:'layered',e:'Existing filters stay visible at the bottom without getting in the way of typing.'},
    patQuery&&{t:'Select many items with wildcards or regex',d:'Use <code>*</code> (any chars), <code>?</code> (one char), <code>^</code>/<code>$</code> anchors, or <code>/regex/</code> with plain-English exclusions like <code>except</code>. Click any demo to pause or play.',reel:'regex-nl',q:patQuery,e:patExpect},
    nlQuery&&{t:'Filter in plain English',d:'Write natural connectors and phrases: <code>or</code>, <code>and</code>, <code>in</code>, <code>not</code>/<code>except</code>/<code>without</code>/<code>excluding</code>, mid-query <code>!term</code> (<code>jfb !soap</code>), or <code>brands starting with …</code>, <code>skus ending with …</code>, <code>skus containing …</code>.',reel:'plain-nl',q:nlQuery,e:'Plain-English phrases and exclusions compile to the exact same dropdown chips and instant row count.'},
    bt.includes('town')&&t1&&{t:'Exclude and fix typos',d:'Exclude with <code>!</code> (leading or space-prefixed mid-query, e.g. <code>jfb !soap</code>), <code>not</code>, <code>except</code>, <code>without</code>, or <code>excluding</code>. Hyphens are always literal so names like <code>BPCNO-LP</code> never conflict. A one-letter typo still matches (shown with ~).',reel:'typo',q:[frag(b1),'!'+typo(frag(t1))].filter(Boolean).join(' + '),e:`Keeps ${esc(b1?.name||'')}, excludes ${esc(t1.name)}.`},
    b1&&b2&&{t:'An impossible AND gets a one-key fix',d:'A row has one brand, so “+” or “and” between two brands never matches.',reel:'fix',q:`"${b1.label}" + "${b2.label}"`,fixHint:true,e:`Warning and 0 rows. Press ${kbd('Tab')}: the + becomes a comma and rows come back.`},
    {t:'A word or pattern in two fields',d:`When a word or pattern matches several fields the pill shows ⇥ with the alternatives. Put the caret on it and press ${kbd('Tab')} to switch field, or write <code>town:</code>, <code>brand:</code>, <code>sku:</code>${bt.includes('category')?', <code>cat:</code>':''}${bt.includes('mitigation')?', <code>mit:</code>':''} in front (applies across <code>,</code>/<code>or</code> in that group).`,reel:'field',q:bt.includes('town')&&t2?'town:'+frag(t2).slice(0,3):'',e:'The field prefix limits the word or pattern to that field.'},
    {t:'Select cells, then one key',d:`${kbd(MOD)}+click two or three names. The bar previews “Keep … → N” and other rows dim. Tap ${kbd('F')} to keep them. <b>Hold</b> ${kbd('F')} to peek and release to go back. Tap ${kbd('F')} again to flip between filtered and everything.`,reel:'cells',e:'Chips fly from the cells to the dropdowns.'},
    {t:'Exclude, add, own level',d:`${kbd(MOD)}+click a value and press ${kbd('X')} to exclude it. ${kbd('+')} adds the selection to the current filter. In a tree, ${kbd('Alt')}+click picks only that row’s own level (a town without its brand). ${kbd('Shift')}+click selects a block. Click a row number for the whole row. ${kbd('Space')} adds the clicked cell.`,reel:'exclude',e:'Red “Not …” chips show exclusions.'},
    {t:'Undo, remove, clear',d:`${kbd(MOD)}+${kbd('Z')} undoes any filter change, including dropdown changes; ${kbd(MOD)}+${kbd('Shift')}+${kbd('Z')}${isMac?'':' or '+kbd('Ctrl')+'+'+kbd('Y')} redoes. ${kbd('Backspace')} removes the last chip and ${kbd('Shift')}+${kbd('Backspace')} clears all. Click a chip to edit it as text.`,reel:'undo',e:'Each toast says what changed.'},
  ].filter(Boolean);
}
/* Zoomed-in looping B-roll tutorial demos (Moshi / Screen Studio style, light mode, ~5s loop, click to pause/play). */
const reelCleanups=[];
function stopGuideReels(){while(reelCleanups.length)reelCleanups.pop()()}
const reelType=(str,u)=>str.slice(0,Math.max(1,Math.min(str.length,Math.floor(u*str.length)+1)));
const rPill=(html,neg)=>`<span class="qf-reel-pill${neg?' neg':''}">${html}</span>`;
const rOp=op=>`<span class="qf-reel-op">${op}</span>`;
const rLine=txt=>`<span>${esc(txt)}</span><i class="qf-reel-caret"></i>`;
const rIdle=()=>`<span class="qf-reel-ph">${kbd('/')} quick filter · type or regex</span>`;

const REEL_SCENES={
  type:{
    dur:4950,
    rows:[
      ['Bhairob','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Narshingdi','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Bhairob','BBEL-PO-R','BELI 130TK 144X100ML'],
      ['Sylhet','JFB_SHMP','JFB SHMP 180ML'],
    ],
    frame(u){
      const p1='bpcno, bbel',p2=' + bhairob';
      if(u<.07)return {cam:'scale(1) translate(0,0)',line:rIdle(),cnt:'400',sub:'batches',hud:`${kbd('/')} open quick filter`};
      if(u<.11)return {cam:'scale(1.13) translate(12px,5px)',ed:1,line:rLine(''),cnt:'400',sub:'Enter',hud:`${kbd('/')} opened formula bar`,tap:1};
      if(u<.39){
        const t=reelType(p1,(u-.11)/.25),ok1=t.length>=5,ok2=t.length===p1.length;
        const pills=(ok1?rPill('<em>Brand ▾:</em> bpcno → 2'):'')+(ok2?rOp('or')+rPill('<em>Brand:</em> BBEL-PO-R'):'');
        return {cam:'scale(1.13) translate(12px,5px)',ed:1,line:rLine(t),pills,cnt:ok2?'312':ok1?'272':'400',sub:'Enter',
          hud:`<code>,</code> means OR within Brand`};
      }
      if(u<.62){
        const t=p1+reelType(p2,(u-.39)/.20),ok3=t.length>=p1.length+p2.length-1;
        const pills=rPill('<em>Brand ▾:</em> bpcno → 2')+rOp('or')+rPill('<em>Brand:</em> BBEL-PO-R')+(ok3?rOp('AND')+rPill('<em>Town:</em> Bhairob'):'');
        return {cam:'scale(1.13) translate(-4px,5px)',ed:1,line:rLine(t),pills,cnt:ok3?'18':'312',sub:'Enter',
          hud:`<code>+</code> narrows by Town · count updates live`};
      }
      const enter=u<.72;
      return {cam:'scale(1) translate(0,0)',pills:rPill('Brand: BPCNO-LP +2 ×')+rPill('Town: Bhairob ×'),cnt:'18',sub:'of 400',
        dd:{brand:'Multiple items',town:'Bhairob'},pulse:enter?['brand','town']:[],rows:[0,'out',0,'out'],
        hud:enter?`${kbd('Enter')} applied to table & dropdowns`:`<b>18</b> of 400 batches · dropdowns synced`,tap:enter};
    },
  },
  layered:{
    dur:4950,
    rows:[
      ['Bhairob','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Narshingdi','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Sylhet','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Bhairob','BBEL-PO-R','BELI 130TK 144X100ML'],
    ],
    frame(u){
      const q='bhairob';
      if(u<.12)return {cam:'scale(1) translate(0,0)',pills:rPill('Brand: BPCNO-LP ×'),cnt:'221',sub:'of 400',
        dd:{brand:'BPCNO-LP'},rows:[0,0,0,'out'],hud:`already filtered to <b>BPCNO-LP</b>`};
      if(u<.24)return {cam:'scale(1.12) translate(10px,4px)',ed:1,line:rLine(''),active:`<em>ACTIVE</em>`+rPill('Brand: BPCNO-LP ×'),
        cnt:'221',sub:'Enter',dd:{brand:'BPCNO-LP'},rows:[0,0,0,'out'],hud:`${kbd('/')} opens clean · active filter at bottom`,tap:u<.18};
      if(u<.62){
        const t=reelType(q,(u-.24)/.28),ok=t.length>=4;
        return {cam:'scale(1.12) translate(10px,4px)',ed:1,line:rLine(t),pills:ok?rPill('<em>Town:</em> Bhairob'):'',
          active:`<em>ACTIVE</em>`+rPill('Brand: BPCNO-LP ×'),cnt:ok?'14':'221',sub:'Enter',
          dd:{brand:'BPCNO-LP'},rows:[0,0,0,'out'],hud:`type <code>bhairob</code> directly — no prefix needed`};
      }
      const enter=u<.73;
      return {cam:'scale(1) translate(0,0)',pills:rPill('Brand: BPCNO-LP ×')+rPill('Town: Bhairob ×'),cnt:'14',sub:'of 400',
        dd:{brand:'BPCNO-LP',town:'Bhairob'},pulse:enter?['town']:[],rows:[0,'out','out','out'],
        hud:enter?`${kbd('Enter')} combined with active filter`:`<b>14</b> of 400 batches · both filters active`,tap:enter};
    },
  },
  'regex-nl':{
    dur:5000,
    suggTitle:'2 matches · regex',
    sugg:[{name:'BELI 230TK 96X200ML',meta:'65 batches'},{name:'BELI 130TK 144X100ML',meta:'27 batches'}],
    rows:[
      ['Bhairob','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Narshingdi','BBEL-PO-R','BELI 230TK 96X200ML'],
      ['Sylhet','BBEL-PO-R','BELI 130TK 144X100ML'],
      ['Bhairob','BBEL-PO-R','BELI 130TK 144X100ML'],
    ],
    frame(u){
      const p1='sku:/(100|200)ml/',p2=' except sylhet';
      if(u<.07)return {cam:'scale(1) translate(0,0)',line:rIdle(),cnt:'400',sub:'batches',hud:`${kbd('/')} open quick filter`};
      if(u<.11)return {cam:'scale(1.13) translate(12px,5px)',ed:1,line:rLine(''),cnt:'400',sub:'Enter',hud:`${kbd('/')} opened formula bar`,tap:1};
      if(u<.31){
        const t=reelType(p1,(u-.11)/.19),ok=t.length===p1.length;
        return {cam:'scale(1.13) translate(12px,5px)',ed:1,line:rLine(t),pills:ok?rPill('<em>Parent SKU ▾:</em> /(100|200)ml/ → 2 <em>re</em>'):'',
          sugg:ok,cnt:ok?'92':'400',sub:'Enter',hud:`typing regex <code>/(100|200)ml/</code>`};
      }
      if(u<.42){
        return {cam:'scale(1.13) translate(12px,5px)',ed:1,line:rLine(p1),pills:rPill('<em>Parent SKU ▾:</em> /(100|200)ml/ → 2 <em>re</em>'),
          sugg:1,cnt:'92',sub:'Enter',hud:`matches <b>2</b> Parent SKUs · 92 batches`};
      }
      if(u<.60){
        const t=p1+reelType(p2,(u-.42)/.16),ok2=t.length>=p1.length+p2.length-1;
        return {cam:'scale(1.13) translate(-5px,5px)',ed:1,line:rLine(t),
          pills:rPill('<em>Parent SKU ▾:</em> /(100|200)ml/ → 2 <em>re</em>')+(ok2?rOp('AND')+rPill('NOT <em>Town:</em> Sylhet',1):''),
          cnt:ok2?'90':'92',sub:'Enter',hud:`plain English <code>except sylhet</code>`};
      }
      const enter=u<.70;
      return {cam:'scale(1) translate(0,0)',pills:rPill('Parent SKU: BELI 230TK 96X200ML +1 ×')+rPill('Not Town: Sylhet ×',1),
        cnt:'90',sub:'of 400',dd:{parent:'Multiple items',town:'Multiple items'},pulse:enter?['parent','town']:[],rows:['out',0,'out',0],
        hud:enter?`${kbd('Enter')} applied to dropdowns`:`<b>90</b> of 400 batches · dropdowns synced`,tap:enter};
    },
  },
  'plain-nl':{
    dur:5000,
    rows:[
      ['Bhairob','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Sylhet','BPCNO-SP','PCNO 120TK 144X95ML'],
      ['Narshingdi','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Bhairob','BBEL-PO-R','BELI 130TK 144X100ML'],
    ],
    frame(u){
      const p1='brands starting with bpc',p2=' except bpcno-sp';
      if(u<.07)return {cam:'scale(1) translate(0,0)',line:rIdle(),cnt:'400',sub:'batches',hud:`${kbd('/')} open quick filter`};
      if(u<.11)return {cam:'scale(1.13) translate(12px,5px)',ed:1,line:rLine(''),cnt:'400',sub:'Enter',hud:`${kbd('/')} opened formula bar`,tap:1};
      if(u<.38){
        const t=reelType(p1,(u-.11)/.25),ok=t.length===p1.length;
        return {cam:'scale(1.13) translate(12px,5px)',ed:1,line:rLine(t),pills:ok?rPill('<em>Brand ▾:</em> ^bpc → 2'):'',
          cnt:ok?'272':'400',sub:'Enter',hud:`plain-English prefix match`};
      }
      if(u<.62){
        const t=p1+reelType(p2,(u-.38)/.21),ok2=t.length>=p1.length+p2.length-1;
        return {cam:'scale(1.13) translate(-6px,5px)',ed:1,line:rLine(t),
          pills:rPill('<em>Brand ▾:</em> ^bpc → 2')+(ok2?rOp('AND')+rPill('NOT <em>Brand:</em> BPCNO-SP',1):''),
          cnt:ok2?'221':'272',sub:'Enter',hud:`<code>except</code> removes one brand`};
      }
      const enter=u<.72;
      return {cam:'scale(1) translate(0,0)',pills:rPill('Brand: BPCNO-LP ×'),cnt:'221',sub:'of 400',
        dd:{brand:'BPCNO-LP'},pulse:enter?['brand']:[],rows:[0,'out',0,'out'],
        hud:enter?`${kbd('Enter')} applied to Brand`:`<b>221</b> of 400 batches · BPCNO-LP only`,tap:enter};
    },
  },
  typo:{
    dur:4900,
    rows:[
      ['Bhairob','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Narshingdi','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Sylhet','BPCNO-SP','PCNO 120TK 144X95ML'],
      ['Bhairob','BBEL-PO-R','BELI 130TK 144X100ML'],
    ],
    frame(u){
      const p1='bpcno',p2=' !bhiarob';
      if(u<.07)return {cam:'scale(1) translate(0,0)',line:rIdle(),cnt:'400',sub:'batches',hud:`${kbd('/')} open quick filter`};
      if(u<.11)return {cam:'scale(1.13) translate(12px,5px)',ed:1,line:rLine(''),cnt:'400',sub:'Enter',hud:`${kbd('/')} opened formula bar`,tap:1};
      if(u<.28){
        const t=reelType(p1,(u-.11)/.15),ok=t.length===p1.length;
        return {cam:'scale(1.13) translate(12px,5px)',ed:1,line:rLine(t),pills:ok?rPill('<em>Brand ▾:</em> bpcno → 2'):'',
          cnt:ok?'272':'400',sub:'Enter',hud:`typing brand <code>bpcno</code>`};
      }
      if(u<.58){
        const t=p1+reelType(p2,(u-.28)/.26),ok2=t.length>=p1.length+p2.length-1;
        return {cam:'scale(1.13) translate(8px,5px)',ed:1,line:rLine(t),
          pills:rPill('<em>Brand ▾:</em> bpcno → 2')+(ok2?rOp('AND')+rPill('NOT <em>Town:</em> Bhairob <em>~</em>',1):''),
          cnt:ok2?'262':'272',sub:'Enter',hud:`<code>!bhiarob</code> matches Bhairob despite typo <code>~</code>`};
      }
      const enter=u<.70;
      return {cam:'scale(1) translate(0,0)',pills:rPill('Brand: BPCNO-LP +1 ×')+rPill('Not Town: Bhairob ×',1),
        cnt:'262',sub:'of 400',dd:{brand:'Multiple items',town:'Multiple items'},pulse:enter?['brand','town']:[],rows:['out',0,0,'out'],
        hud:enter?`${kbd('Enter')} applied exclusion`:`<b>262</b> of 400 batches · Bhairob excluded`,tap:enter};
    },
  },
  fix:{
    dur:5000,
    rows:[
      ['Bhairob','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Narshingdi','BBEL-PO-R','BELI 230TK 96X200ML'],
      ['Sylhet','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Bhairob','JFB_SHMP','JFB SHMP 180ML'],
    ],
    frame(u){
      const bad='"BPCNO-LP" + "BBEL-PO-R"',fixed='"BPCNO-LP", "BBEL-PO-R"';
      if(u<.07)return {cam:'scale(1) translate(0,0)',line:rIdle(),cnt:'400',sub:'batches',hud:`${kbd('/')} open quick filter`};
      if(u<.34){
        const t=reelType(bad,(u-.07)/.24),done=t.length===bad.length;
        const pills=done?rPill('<em>Brand:</em> BPCNO-LP')+rOp('AND')+rPill('<em>Brand:</em> BBEL-PO-R')+`<span class="qf-reel-warn">⚠ 1 brand/row ${kbd('Tab')} use “,”</span>`:rPill('<em>Brand:</em> BPCNO-LP');
        return {cam:'scale(1.13) translate(10px,5px)',ed:1,line:rLine(t),pills,cnt:done?'0':'221',sub:'Enter',
          hud:done?`0 rows — impossible AND`:`typing two brands with <code>+</code>`};
      }
      if(u<.47){
        return {cam:'scale(1.13) translate(10px,5px)',ed:1,line:rLine(bad),
          pills:rPill('<em>Brand:</em> BPCNO-LP')+rOp('AND')+rPill('<em>Brand:</em> BBEL-PO-R')+`<span class="qf-reel-warn">⚠ 1 brand/row ${kbd('Tab')} use “,”</span>`,
          cnt:'0',sub:'Enter',hud:`press ${kbd('Tab')} to fix <code>+</code> → <code>,</code>`};
      }
      if(u<.67){
        const tapTab=u<.55;
        return {cam:'scale(1.13) translate(10px,5px)',ed:1,line:rLine(fixed),
          pills:rPill('<em>Brand:</em> BPCNO-LP')+rOp('or')+rPill('<em>Brand:</em> BBEL-PO-R'),
          cnt:'312',sub:'Enter',hud:`${kbd('Tab')} fixed to “,” — 312 matches!`,tap:tapTab};
      }
      const enter=u<.76;
      return {cam:'scale(1) translate(0,0)',pills:rPill('Brand: BPCNO-LP +1 ×'),cnt:'312',sub:'of 400',
        dd:{brand:'Multiple items'},pulse:enter?['brand']:[],rows:[0,0,0,'out'],
        hud:enter?`${kbd('Enter')} applied`:`<b>312</b> of 400 batches · both brands kept`,tap:enter};
    },
  },
  field:{
    dur:4900,
    rows:[
      ['Sylhet','JFB_SHMP','JFB SHMP 180ML'],
      ['Narshingdi','PN_SHMP_S','PN SHMP 340ML'],
      ['Bhairob','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Rajshahi','PN_SHMP_R','PN SHMP 180ML'],
    ],
    frame(u){
      const q='shmp';
      if(u<.07)return {cam:'scale(1) translate(0,0)',line:rIdle(),cnt:'400',sub:'batches',hud:`${kbd('/')} open quick filter`};
      if(u<.25){
        const t=reelType(q,(u-.07)/.15),ok=t.length===q.length;
        return {cam:'scale(1.14) translate(14px,5px)',ed:1,line:rLine(t),
          pills:ok?rPill('<em>Brand ▾:</em> shmp → 3 <em>⇥ 3 parent sku</em>'):'',
          cnt:ok?'34':'400',sub:'Enter',hud:`<code>shmp</code> matches Brand &amp; Parent SKU`};
      }
      if(u<.42){
        return {cam:'scale(1.14) translate(14px,5px)',ed:1,line:rLine(q),
          pills:rPill('<em>Brand ▾:</em> shmp → 3 <em>⇥ 3 parent sku</em>'),
          cnt:'34',sub:'Enter',hud:`<code>⇥</code> shows alternate field`};
      }
      if(u<.66){
        const tapTab=u<.52;
        return {cam:'scale(1.14) translate(14px,5px)',ed:1,line:rLine(q),
          pills:rPill('<em>Parent SKU ▾:</em> shmp → 3 <em>⇥ 3 brand</em>'),
          cnt:'34',sub:'Enter',hud:`${kbd('Tab')} switched to Parent SKU`,tap:tapTab};
      }
      const enter=u<.76;
      return {cam:'scale(1) translate(0,0)',pills:rPill('Parent SKU: JFB SHMP 180ML +2 ×'),cnt:'34',sub:'of 400',
        dd:{parent:'Multiple items'},pulse:enter?['parent']:[],rows:[0,0,'out',0],
        hud:enter?`${kbd('Enter')} applied to Parent SKU`:`<b>34</b> of 400 batches · Parent SKU filtered`,tap:enter};
    },
  },
  cells:{
    dur:5000,
    rows:[
      ['Bhairob','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Narshingdi','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Sylhet','BBEL-PO-R','BELI 130TK 144X100ML'],
      ['Rajshahi','JFB_SHMP','JFB SHMP 180ML'],
    ],
    frame(u){
      if(u<.09)return {cam:'scale(1) translate(0,0)',line:rIdle(),cnt:'400',sub:'batches',hud:`${kbd(MOD)}+click cells to select`};
      if(u<.27){
        const click=u>.16&&u<.22;
        return {cam:'scale(1.10) translate(6px,-10px)',line:u>.18?`<span class="qf-reel-ph"><b>Keep</b> Brand: BPCNO-LP → 221</span>`:rIdle(),
          cnt:u>.18?'221':'400',sub:'batches',rows:u>.18?[0,0,'dim','dim']:[0,0,0,0],cells:u>.18?[[0,1]]:[],
          cur:{x:108,y:87,on:1,tap:click},hud:`${kbd(MOD)}+click <b>BPCNO-LP</b>`,tap:click};
      }
      if(u<.47){
        const click=u>.35&&u<.41;
        return {cam:'scale(1.10) translate(6px,-10px)',
          line:`<span class="qf-reel-ph"><b>Keep</b> Brand: BPCNO-LP${u>.37?' · Town: Narshingdi → 14':' → 221'}</span>`,
          cnt:u>.37?'14':'221',sub:'batches',rows:u>.37?['dim',0,'dim','dim']:[0,0,'dim','dim'],
          cells:u>.37?[[0,1],[1,0]]:[[0,1]],cur:{x:42,y:107,on:1,tap:click},hud:`${kbd(MOD)}+click <b>Narshingdi</b>`,tap:click};
      }
      if(u<.75){
        const tapF=u<.57;
        return {cam:'scale(1) translate(0,0)',pills:rPill('Brand: BPCNO-LP ×')+rPill('Town: Narshingdi ×'),
          cnt:'14',sub:'of 400',dd:{brand:'BPCNO-LP',town:'Narshingdi'},pulse:tapF?['brand','town']:[],rows:['out',0,'out','out'],
          hud:tapF?`${kbd('F')} kept selection`:`<b>14</b> of 400 batches · tap ${kbd('F')} to flip`,tap:tapF};
      }
      const flip=u<.86;
      return {cam:'scale(1) translate(0,0)',line:rIdle(),cnt:'400',sub:'of 400',rows:[0,0,0,0],
        hud:`${kbd('F')} again flips back to all 400`,tap:flip};
    },
  },
  exclude:{
    dur:4900,
    rows:[
      ['Bhairob','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Narshingdi','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Sylhet','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Rajshahi','BPCNO-LP','PCNO 220TK 84X190ML'],
    ],
    frame(u){
      if(u<.12)return {cam:'scale(1) translate(0,0)',pills:rPill('Brand: BPCNO-LP ×'),cnt:'221',sub:'of 400',
        dd:{brand:'BPCNO-LP'},hud:`filtered to <b>BPCNO-LP</b> (221 batches)`};
      if(u<.42){
        const click=u>.22&&u<.29,sel=u>.24;
        return {cam:'scale(1.11) translate(8px,-8px)',
          line:sel?`<span class="qf-reel-ph"><b>Selected</b> Town: Bhairob · ${kbd('X')} exclude</span>`:'',
          pills:sel?'':rPill('Brand: BPCNO-LP ×'),cnt:'221',sub:'of 400',dd:{brand:'BPCNO-LP'},
          rows:sel?[0,'dim','dim','dim']:[0,0,0,0],cells:sel?[[0,0]]:[],cur:{x:42,y:87,on:1,tap:click},
          hud:`${kbd(MOD)}+click <b>Bhairob</b>`,tap:click};
      }
      if(u<.56){
        return {cam:'scale(1) translate(0,0)',pills:rPill('Brand: BPCNO-LP ×')+rPill('Not Town: Bhairob ×',1),
          cnt:'211',sub:'of 400',dd:{brand:'BPCNO-LP',town:'Multiple items'},pulse:['town'],rows:['cut',0,0,0],
          hud:`${kbd('X')} excluded Bhairob`,tap:1};
      }
      return {cam:'scale(1) translate(0,0)',pills:rPill('Brand: BPCNO-LP ×')+rPill('Not Town: Bhairob ×',1),
        cnt:'211',sub:'of 400',dd:{brand:'BPCNO-LP',town:'Multiple items'},rows:['out',0,0,0],
        hud:`<b>211</b> of 400 · red chip marks exclusion`};
    },
  },
  undo:{
    dur:4850,
    rows:[
      ['Narshingdi','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Bhairob','BPCNO-LP','PCNO 220TK 84X190ML'],
      ['Sylhet','BBEL-PO-R','BELI 130TK 144X100ML'],
      ['Rajshahi','JFB_SHMP','JFB SHMP 180ML'],
    ],
    frame(u){
      if(u<.16)return {cam:'scale(1.08) translate(6px,4px)',pills:rPill('Brand: BPCNO-LP ×')+rPill('Not Town: Bhairob ×',1),
        cnt:'211',sub:'of 400',dd:{brand:'BPCNO-LP',town:'Multiple items'},rows:[0,'out','out','out'],hud:`2 active filter chips`};
      if(u<.42){
        const tap=u<.27;
        return {cam:'scale(1.08) translate(6px,4px)',pills:rPill('Brand: BPCNO-LP ×'),cnt:'221',sub:'of 400',
          dd:{brand:'BPCNO-LP'},pulse:tap?['town']:[],rows:[0,0,'out','out'],
          hud:`${kbd('Backspace')} removed last chip`,tap};
      }
      if(u<.68){
        const tap=u<.53;
        return {cam:'scale(1) translate(0,0)',line:rIdle(),cnt:'400',sub:'of 400',rows:[0,0,0,0],
          hud:`${kbd('Shift')}+${kbd('Backspace')} cleared all`,tap};
      }
      const tap=u<.79;
      return {cam:'scale(1) translate(0,0)',pills:rPill('Brand: BPCNO-LP ×'),cnt:'221',sub:'of 400',
        dd:{brand:'BPCNO-LP'},pulse:tap?['brand']:[],rows:[0,0,'out','out'],
        hud:`${kbd(MOD)}+${kbd('Z')} brought filter back`,tap};
    },
  },
};

function mountGuideReel(host,kind){
  const scene=REEL_SCENES[kind]||REEL_SCENES['regex-nl'];
  setHTML(host,`<div class="qf-reel-cam">
      <div class="qf-reel-win">
        <div class="qf-reel-dd">
          <div class="qf-reel-ddb" data-rd="brand"><span>Brand</span><b>All</b></div>
          <div class="qf-reel-ddb" data-rd="parent"><span>Parent SKU</span><b>All</b></div>
          <div class="qf-reel-ddb" data-rd="town"><span>Town</span><b>All</b></div>
        </div>
        <div class="qf-reel-fx" data-rfx>
          <div class="qf-reel-nb">A1</div><div class="qf-reel-fxs">fx</div>
          <div class="qf-reel-main"><div class="qf-reel-line" data-rline></div><div class="qf-reel-pills" data-rpills></div><div class="qf-reel-act" data-ract></div></div>
          <div class="qf-reel-ro" data-rro><span>400</span><small>batches</small></div>
        </div>
        <div class="qf-reel-body">
          <div class="qf-reel-row hd"><span>Town</span><span>Brand</span><span>Material</span></div>
          ${scene.rows.map((r,i)=>`<div class="qf-reel-row" data-rrow="${i}">${r.map((c,ci)=>`<span data-rc="${ci}">${esc(c)}</span>`).join('')}</div>`).join('')}
          ${scene.sugg?`<div class="qf-reel-sugg" data-rsugg>
            <div class="qf-reel-sgh"><span>Parent SKU</span><span>${esc(scene.suggTitle||'')}</span></div>
            ${scene.sugg.map(s=>`<div class="qf-reel-sgi"><span>${esc(s.name)}</span><small>${esc(s.meta)}</small></div>`).join('')}
          </div>`:''}
        </div>
      </div>
      <div class="qf-reel-cur" data-rcur></div>
    </div>
    <div class="qf-reel-hud">
      <span class="qf-reel-cap" data-rcap></span>
      <button type="button" class="qf-reel-ctl" data-rtog aria-label="Pause demo" aria-pressed="false" title="Click anywhere on demo to pause or play">❚❚</button>
    </div>
    <div class="qf-reel-prog"><i data-rprog></i></div>`);

  const cam=$('.qf-reel-cam',host),fx=$('[data-rfx]',host),line=$('[data-rline]',host),pills=$('[data-rpills]',host),act=$('[data-ract]',host);
  const ro=$('[data-rro]',host),suggEl=$('[data-rsugg]',host),cap=$('[data-rcap]',host),tog=$('[data-rtog]',host),prog=$('[data-rprog]',host),cur=$('[data-rcur]',host);
  const dds={brand:$('[data-rd="brand"]',host),parent:$('[data-rd="parent"]',host),town:$('[data-rd="town"]',host)};
  const rowEls=$$('[data-rrow]',host);
  const D=scene.dur;
  let elapsed=0,lastTs=0,raf=0,paused=false,inView=true,lastKey='';
  const reduced=root.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  if(reduced){paused=true;elapsed=Math.round(D*.76)}

  function renderAt(t){
    const u=t/D;
    prog.style.width=(Math.min(1,u)*100).toFixed(2)+'%';
    cam.style.opacity=u>=.94?'.15':'1';
    const f=scene.frame(u);
    const dd=f.dd||{},pulse=f.pulse||[],rows=f.rows||[],cells=f.cells||[],c=f.cur||{};
    const sk=JSON.stringify([f.cam,!!f.ed,f.line||'',f.pills||'',f.active||'',f.cnt,f.sub,f.hud,!!f.tap,!!f.sugg,dd,pulse,rows,cells,c]);
    if(sk===lastKey)return;
    lastKey=sk;
    cam.style.transform=f.cam||'scale(1) translate(0,0)';
    fx.classList.toggle('ed',!!f.ed);
    suggEl?.classList.toggle('on',!!f.sugg);
    cap.classList.toggle('tap',!!f.tap);
    setHTML(cap,f.hud||'');
    setHTML(ro,`<span>${esc(f.cnt||'400')}</span><small>${esc(f.sub||'batches')}</small>`);
    setHTML(line,f.line||'');
    setHTML(pills,f.pills||'');
    setHTML(act,f.active||'');
    for(const k of ['brand','parent','town']){
      const val=dd[k];
      dds[k].classList.toggle('on',!!val);
      dds[k].classList.toggle('pulse',pulse.includes(k));
      $('b',dds[k]).textContent=val||'All';
    }
    const selSet=new Set(cells.map(([r,col])=>r+':'+col));
    rowEls.forEach((el,i)=>{
      const st=rows[i]||0;
      el.classList.toggle('out',st==='out');
      el.classList.toggle('cut',st==='cut');
      el.classList.toggle('dim',st==='dim');
      $$('[data-rc]',el).forEach((sp,ci)=>sp.classList.toggle('sel',selSet.has(i+':'+ci)));
    });
    cur.classList.toggle('on',!!c.on);
    cur.classList.toggle('tap',!!c.tap);
    if(c.x!=null){cur.style.left=c.x+'px';cur.style.top=c.y+'px'}
  }

  function tick(ts){
    raf=0;
    if(paused||!inView)return;
    if(!lastTs)lastTs=ts;
    elapsed=(elapsed+Math.min(64,ts-lastTs))%D;
    lastTs=ts;
    renderAt(elapsed);
    raf=requestAnimationFrame(tick);
  }
  function start(){if(!paused&&inView&&!raf){lastTs=0;raf=requestAnimationFrame(tick)}}
  function stop(){if(raf){cancelAnimationFrame(raf);raf=0}lastTs=0}
  function setPaused(p){
    paused=p;
    host.classList.toggle('paused',paused);
    tog.textContent=paused?'▸':'❚❚';
    tog.setAttribute('aria-label',paused?'Play demo':'Pause demo');
    tog.setAttribute('aria-pressed',String(paused));
    if(paused)stop();else start();
  }
  host.tabIndex=0;
  host.onclick=()=>{setPaused(!paused)};
  host.onkeydown=e=>{if(e.target===host&&(e.key===' '||e.key==='Enter')){e.preventDefault();setPaused(!paused)}};
  setPaused(paused);
  renderAt(elapsed);

  let io=null;
  if(typeof IntersectionObserver!=='undefined'){
    io=new IntersectionObserver(entries=>{inView=entries.some(e=>e.isIntersecting);if(inView)start();else stop()},{threshold:.15});
    io.observe(host);
  }
  start();
  reelCleanups.push(()=>{stop();io?.disconnect()});
}
function guideHTML(){
  const context=guideContext();if(context)return context.html(guideTab);
  const b=bindings.find(visible);
  if(guideTab==='try')return `<p>${b?`Examples use this report’s data. Click any demo to pause or play, or click <b>Try</b> to run it on your table.`:'Open a report with a table to try these.'}</p>`+steps(b).map((s,i)=>`<section class="qf-step"><h4>${i+1}. ${s.t}</h4><p>${s.d}</p>${s.reel?`<div class="qf-reel" data-reel="${esc(s.reel)}" role="region" aria-label="Animated demo of ${esc(s.t)}"></div>`:''}${s.q&&b?`<p><code>${esc(s.q)}</code> <button type="button" class="btn sm" data-try="${i}">Try ▸</button></p>`:''}<p class="qf-expect">Expect: ${s.e}</p></section>`).join('');
  if(guideTab==='language')return `<table class="qf-gt"><tr><th>Type</th><th>Means</th></tr>
    <tr><td><code>a, b</code> · <code>a or b</code></td><td>a <b>or</b> b — values of one field</td></tr>
    <tr><td><code>a+b</code> · <code>a and b</code><br><code>a in b</code></td><td>a <b>and</b> b — spaces are optional around <code>+</code></td></tr>
    <tr><td><code>!a</code> · <code>not a</code><br><code>except a, b</code> · <code>without a</code></td><td><b>not</b> a (space-prefixed <code>!a</code> works mid-query, e.g. <code>jfb !soap</code>; hyphens like <code>BPCNO-LP</code> are always literal; <code>not</code>/<code>except</code>/<code>without</code>/<code>excluding</code> apply across <code>,</code>/<code>or</code> and reset after <code>+</code>/<code>and</code>/<code>in</code>)</td></tr>
    <tr><td><code>brands starting with bpc</code><br><code>skus ending with 200ml</code><br><code>skus containing 100ml</code></td><td>plain-English patterns (also <code>not starting with</code>, <code>towns without …</code>, <code>brands matching /…/</code>)</td></tr>
    <tr><td><code>bpc*</code> · <code>*200ml*</code><br><code>bpcno-?p</code> · <code>^bpc</code> · <code>_s$</code></td><td>wildcards (<code>*</code> any chars, <code>?</code> one char) and start/end anchors (<code>^exact$</code> matches one full value)</td></tr>
    <tr><td><code>/(100|200)ml/</code><br><code>brand:/^(bpc|jfb)/</code></td><td>case-insensitive regular expression (invalid or unsafe regex warns inline and stays open until fixed)</td></tr>
    <tr><td><code>shmp</code></td><td>fuzzy match: prefix, word start, contains, or one-letter typo (shown with <code>~</code>)</td></tr>
    <tr><td><code>"Sylhet"</code></td><td>exactly one value (choosing a suggestion writes this). Quote names with <code>+</code>, <code>,</code> or keywords like <code>"SAF ACTV+"</code></td></tr>
    <tr><td><code>town:raj</code><br><code>sku:100ml, 200ml</code></td><td>only that field: <code>brand:</code> <code>sku:</code> <code>parent:</code> <code>town:</code> <code>cat:</code> <code>mit:</code> (applies across <code>,</code>/<code>or</code> in the same group; negation works after <code>:</code> too, e.g. <code>brand:!bpcno-lp</code>)</td></tr></table>
    <p>Already-applied filters stay at the bottom of the pane so you can type immediately. Each field holds one list of values, as in the dropdowns: typing a new field combines with active filters (AND), typing an exclusion narrows the same field, and typing a positive value replaces that field. Two different fields joined by “,” or “or” are not possible; the bar suggests “+” instead. When nothing matches, the bar says which part to remove.</p>`;
  return `<table class="qf-gt"><tr><th>Key / mouse</th><th>Does</th></tr>
    <tr><td>${kbd('/')} · click the formula bar</td><td>open a clean input (active filters stay at the bottom)</td></tr>
    <tr><td>type a letter, <code>!</code>, <code>^</code> or <code>*</code> in a table</td><td>starts a filter with it</td></tr>
    <tr><td>${kbd(MOD)}+click · ${kbd('Space')}</td><td>select / unselect a cell</td></tr>
    <tr><td>${kbd('Shift')}+click · row number</td><td>select a block · a whole row</td></tr>
    <tr><td>${kbd('Alt')}+click</td><td>only the row’s own level</td></tr>
    <tr><td>${kbd('F')} tap · hold · again</td><td>keep selection · peek · flip filtered ↔ all</td></tr>
    <tr><td>${kbd('X')} · ${kbd('+')}</td><td>exclude · add to filter</td></tr>
    <tr><td>${kbd('Backspace')} · ${kbd('Shift')}+${kbd('Backspace')}</td><td>remove last chip · clear all</td></tr>
    <tr><td>${kbd(MOD)}+${kbd('Z')} · ${kbd(MOD)}+${kbd('Shift')}+${kbd('Z')}${isMac?'':' · '+kbd('Ctrl')+'+'+kbd('Y')}</td><td>undo · redo filter changes</td></tr>
    <tr><td>${kbd('Esc')}</td><td>clear selection · cancel typing</td></tr>
    <tr><td>In the bar: ${kbd('↑')}${kbd('↓')} ${kbd('Enter')} ${kbd('Tab')}</td><td>pick a suggestion · apply · switch field or fix</td></tr>
    <tr><td>${kbd('?')}</td><td>this guide</td></tr></table>
    <p class="qf-note">Plain click still opens each table’s details. Keys work while a table has focus, so they never fire in text boxes. None of them is a Chrome shortcut: ${kbd('Ctrl')}+${kbd('K')}/${kbd('E')}/${kbd('P')}/${kbd('F')}/${kbd('L')}, ${kbd('Ctrl')}+1–9, ${kbd('Shift')}+${kbd('Esc')}, ${kbd('Alt')}+letters and the F-keys stay with the browser.</p>`;
}
function drawGuide(){
  if(!guide)return;
  stopGuideReels();
  $$('[data-gtab]',guide).forEach(t=>t.setAttribute('aria-selected',t.dataset.gtab===guideTab));
  setHTML($('.qf-gbody',guide),guideHTML());
  $$('[data-try]',guide).forEach(btn=>btn.onclick=()=>tryStep(+btn.dataset.try));
  $$('[data-reel]',guide).forEach(el=>mountGuideReel(el,el.dataset.reel));
}
function openGuide(){
  if(!guide){
    guide=document.createElement('aside');guide.className='qf-guide';guide.setAttribute('aria-label','Quick filter guide');
    setHTML(guide,`<header><div><h2>Quick filter</h2><p>Filter any table by typing or selecting.</p></div><button type="button" class="btn sm ghost" data-gclose aria-label="Close guide">✕</button></header>
      <div class="qf-gtabs" role="tablist"><button type="button" role="tab" data-gtab="try">Try it</button><button type="button" role="tab" data-gtab="language">Query language</button><button type="button" role="tab" data-gtab="keys">Keys &amp; mouse</button></div><div class="qf-gbody"></div>`);
    document.body.append(guide);
    $('[data-gclose]',guide).onclick=closeGuide;
    $$('[data-gtab]',guide).forEach(t=>t.onclick=()=>{guideTab=t.dataset.gtab;drawGuide()});
  }
  const context=guideContext();
  (modal()||document.body).append(guide);
  if(context)context.load().then(()=>{if(guide.classList.contains('on'))drawGuide()}).catch(()=>{});
  $('header p',guide).textContent=context?'Filter this view by typing or selecting values.':'Filter any table by typing or selecting.';
  drawGuide();guide.classList.add('on');document.body.classList.add('qf-guide-open');
  root.document.getElementById('qfGuideBtn')?.setAttribute('aria-expanded','true');
}
function closeGuide(){stopGuideReels();guide?.classList.remove('on');document.body.classList.remove('qf-guide-open');root.document.getElementById('qfGuideBtn')?.setAttribute('aria-expanded','false')}
function toggleGuide(){if(guide?.classList.contains('on'))closeGuide();else openGuide()}
function tryStep(i){
  const context=guideContext();if(context){context.tryStep(i);return}
  const b=bindings.find(visible),s=b&&steps(b)[i];if(!s?.q)return;
  if(editing)closeBar(editing);
  b.sel.clear();b.sheet.scrollIntoView({block:'nearest'});openBar(b);
  const input=b.input;input.value='';updateBar(b);let n=0;
  const type=()=>{if(editing!==b)return;input.value=s.q.slice(0,++n);input.setSelectionRange(n,n);input.oninput();if(n<s.q.length)setTimeout(type,40);else toast('Typed for you — press Enter to apply'+(s.fixHint?' (or Tab to fix it)':''))};
  type();
}

/* ---------- attach ---------- */
function attach(selector,opt){
  const T=$(selector),sheet=T.closest('.sheet'),fx=$('.fx',sheet),wrap=T.closest('.tw');
  const qf=document.createElement('div');qf.className='qf';fx.append(qf);
  const b={selector,T,sheet,fx,wrap,qf,noun:'rows',tree:false,...opt,sel:new Map(),anchor:null,last:null,override:new Map()};
  bindings.push(b);
  T.addEventListener('sheet:render',()=>{if(editing===b)paint(b);else drawIdle(b)});
  wrap.addEventListener('mousedown',onMouseDown,true);
  wrap.addEventListener('click',e=>onClick(b,e),true);
  $('.fv',fx).addEventListener('click',()=>openBar(b));
  qf.addEventListener('click',e=>{
    if(editing===b)return;
    const rm=e.target.closest('[data-rm]');if(rm){e.stopPropagation();removeChip(b,+rm.dataset.rm);return}
    if(e.target.closest('[data-clear]')){clearAll(b);return}
    const chip=e.target.closest('[data-chip]');openBar(b,chip?{chip:+chip.dataset.chip}:{});
  });
  drawIdle(b);
  return b;
}
function init({toast:t,guideButton}={}){
  if(t)toast=t;
  guideButton?.addEventListener('click',toggleGuide);
}
function refreshVisible(){for(const b of bindings){if(visible(b)){if(b.idleDirty)drawIdle(b);else schedulePrewarm(b)}}}
document.addEventListener('keydown',onKey);
document.addEventListener('keyup',onKeyUp);
addEventListener('resize',()=>{if(editing){editing.geom=null;if(sugg&&!sugg.hidden)suggest(editing)}});
addEventListener('blur',()=>{if(fDown){const {b}=fDown;fDown=null;b.group.endPreview();drawIdle(b)}});
document.addEventListener('scroll',e=>{if(sugg&&!sugg.hidden&&!sugg.contains(e.target))hideSuggest()},{capture:true,passive:true});
root.FSNEQuick={...api,attach,init,openGuide,closeGuide,refreshVisible,bindings,registerGuide:context=>guideContexts.push(context)};
})(typeof window!=='undefined'?window:globalThis);

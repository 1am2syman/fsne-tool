/* Match physical keys after filtering saved endpoints; gross child flows are not additive. */
(function(root){
'use strict';
const offsets={stock:2,exposure:4,lnd:6};
const orders={bpt:['brand','parent','town'],btp:['brand','town','parent']};
const zero=available=>({lm:available?0:null,o:0,n:0,r:available?0:null,
  parts:available?{decrease:0,scope_out:0,absent:0,increase:0,scope_in:0,new:0}
    :{decrease:null,scope_out:null,absent:null,increase:null,scope_in:null,new:null},missing:{opening:0,closing:0}});
const selected=(d,state,groups)=>
  (groups==null||groups.has(d.rsl))&&Object.entries(state).every(([k,s])=>s==null||s.has(d[k]??''));
const missingCount=(row,offset)=>row[9]?.[offset-2]??(row[offset]==null?1:0);
const remark=(row,offset)=>Array.isArray(row[8])?row[8][(offset-2)/2]:row[8];
const catalogCache=new WeakMap();
function activeDimensions(data,measure){
  let cache=catalogCache.get(data);if(!cache){cache={};catalogCache.set(data,cache)}
  if(cache[measure])return cache[measure];
  const offset=offsets[measure],ids=new Set();
  for(const s of data.snapshots)for(const r of s.rows)
    if((r[offset]||0)>0||(r[offset+1]||0)>0||missingCount(r,offset)||missingCount(r,offset+1))ids.add(r[1]);
  return cache[measure]={ids,catalog:data.dimensions.filter((_,i)=>ids.has(i))};
}
function catalog(data,measure){return activeDimensions(data,measure).catalog}
function missing(data,measure,state={},groups=null,unit='bdt'){
  const offset=offsets[measure]+(unit==='kl'?1:0),months=new Set();let count=0;
  const allowed=data.dimensions.map(d=>selected(d,state,groups));
  for(const snapshot of data.snapshots)for(const row of snapshot.rows){
    const n=missingCount(row,offset);
    if(n&&allowed[row[1]]){
      count+=n;months.add(new Date(snapshot.date+'T00:00:00Z').toLocaleDateString('en-GB',{month:'short',year:'numeric',timeZone:'UTC'}));
    }
  }
  return {count,months:[...months]};
}
function node(path,count,available){
  const values=Object.fromEntries(path),[dimension,name]=path.at(-1)||['total','All stock'];
  return {id:path.length?JSON.stringify(path):'total',name,dimension,path,level:path.length-1,
    parentCode:values.parent,pdesc:values.parent,brand:values.brand,town:values.town,
    m:Array.from({length:count},()=>[{...zero(available),kl:zero(available),rem:null}]),
    kids:[],children:new Map(),remarks:Array(count).fill(null)};
}
function hierarchy(data,dims,active,axes,count,available){
  const rootNode=node([],count,available),nodes=[rootNode];
  for(const i of dims){
    if(!active.has(i))continue;
    const dim=data.dimensions[i];let parent=rootNode,path=[];
    for(const axis of axes){
      path=[...path,[axis,dim[axis]]];let child=parent.children.get(dim[axis]);
      if(!child){child=node(path,count,available);parent.children.set(dim[axis],child);parent.kids.push(child);nodes.push(child)}
      if(path.some(([k])=>k==='parent')){child.pdesc=dim.pdesc;if(axis==='parent')child.name=dim.pdesc}
      parent=child;
    }
  }
  return {rootNode,nodes};
}
function dimensionRoutes(data,dims,rootNode,axes){
  const routes=[];
  for(const i of dims){
    const dim=data.dimensions[i],route=[rootNode];let parent=rootNode;
    for(const axis of axes){const child=parent.children.get(dim[axis]);if(!child)break;route.push(child);parent=child}
    routes[i]=route;
  }
  return routes;
}
function coverage(n,opening,closing,mb,mk,rem){
  if(opening>=0){const c=n.m[opening][0];c.missing.opening+=mb;c.kl.missing.opening+=mk}
  if(closing>=0){
    const c=n.m[closing][0];c.missing.closing+=mb;c.kl.missing.closing+=mk;
    if(rem){if(!n.remarks[closing])n.remarks[closing]=new Set();n.remarks[closing].add(rem)}
  }
}
function indexSnapshots(snapshots,routes,offset,available,count){
  return snapshots.map((snapshot,si)=>{
    const index=new Map(),closing=available?si-1:0,opening=available&&si<count?si:-1;
    for(const r of snapshot.rows){
      const route=routes[r[1]];if(!route)continue;
      const prior=index.get(r[0]);if(prior)prior.push(r);else index.set(r[0],[r]);
      const mb=missingCount(r,offset),mk=missingCount(r,offset+1);
      const rem=(r[offset]||0)>0||(r[offset+1]||0)>0?remark(r,offset):null;
      for(const n of route)coverage(n,opening,closing,mb,mk,rem);
    }
    return index;
  });
}
function add(n,mi,key,ab,ak,bb,bk,flags,context){
  const {available,presence}=context,cell=n.m[mi][0];
  const out=flags&2?'decrease':presence[available?mi+1:0]?.has(key)?'scope_out':'absent';
  const inc=flags&1?'increase':presence[mi]?.has(key)&&available?'scope_in':'new';
  for(let u=0;u<2;u++){
    const v=u===0?cell:cell.kl,a=u===0?ab:ak,b=u===0?bb:bk,carried=Math.min(a,b),reduction=a-carried,increase=b-carried;
    if(available){v.lm+=a;v.r+=reduction;v.parts[out]+=reduction;v.parts[inc]+=increase}
    v.o+=carried;v.n+=increase;
  }
}
function singleKey(a,b,key,mi,routes,offset,context){
  const ar=a[0],br=b[0],ra=ar?routes[ar[1]]:[],rb=br?routes[br[1]]:[];
  for(const n of ra){
    const member=rb.includes(n);
    add(n,mi,key,ar[offset]||0,ar[offset+1]||0,member?br[offset]||0:0,member?br[offset+1]||0:0,member?3:1,context);
  }
  for(const n of rb)if(!ra.includes(n))add(n,mi,key,0,0,br[offset]||0,br[offset+1]||0,2,context);
}
function splitKey(a,b,key,mi,routes,offset,context){
  const amounts=new Map();
  [a,b].forEach((rows,side)=>{for(const r of rows)for(const n of routes[r[1]]){
    let v=amounts.get(n);if(!v){v=[0,0,0,0,0];amounts.set(n,v)}
    v[side*2]+=r[offset]||0;v[side*2+1]+=r[offset+1]||0;v[4]|=1<<side;
  }});
  for(const [n,v] of amounts)add(n,mi,key,v[0],v[1],v[2],v[3],v[4],context);
}
function matchKeys(indexes,routes,offset,context){
  for(let mi=0;mi<context.count;mi++){
    const previous=context.available?indexes[mi]:null,current=indexes[context.available?mi+1:0];if(!current)continue;
    const keys=new Set([...(previous?.keys()||[]),...current.keys()]);
    for(const key of keys){
      const a=previous?.get(key)||[],b=current.get(key)||[];
      if(a.length<=1&&b.length<=1)singleKey(a,b,key,mi,routes,offset,context);
      else splitKey(a,b,key,mi,routes,offset,context);
    }
  }
}
function finish(nodes,count){
  for(const n of nodes){
    for(let mi=0;mi<count;mi++)if(n.remarks[mi]){
      const phrases=new Set();for(const text of n.remarks[mi])for(const p of text.split(', '))phrases.add(p);
      n.m[mi][0].rem=[...phrases].sort((a,b)=>a.toLowerCase()<b.toLowerCase()?-1:a.toLowerCase()>b.toLowerCase()?1:0).join(', ')||null;
    }
    delete n.children;delete n.remarks;
  }
}
function tree(data,measure,state={},groups=null,order='bpt'){
  const axes=orders[order],offset=offsets[measure];
  if(!axes)throw Error('Unknown movement hierarchy: '+order);
  if(offset==null)throw Error('Unknown movement measure');
  const snapshots=data.snapshots,count=Math.max(1,snapshots.length-1),available=snapshots.length>1;
  const dims=data.dimensions.map((d,i)=>selected(d,state,groups)?i:-1).filter(i=>i>=0);
  const {rootNode,nodes}=hierarchy(data,dims,activeDimensions(data,measure).ids,axes,count,available);
  // Zero rows retain membership at existing prefixes; only active/unknown scopes create nodes.
  const routes=dimensionRoutes(data,dims,rootNode,axes);
  // Index each physical key once. Coverage and remarks retain their own endpoint scope.
  const indexes=indexSnapshots(snapshots,routes,offset,available,count);
  const context={count,available,presence:snapshots.map(s=>new Set(s.present))};
  // A one-key match avoids large per-node key maps; split dimensional rows use a local map.
  matchKeys(indexes,routes,offset,context);finish(nodes,count);return rootNode;
}
const api={tree,catalog,missing};
if(typeof module!=='undefined')module.exports=api;
root.FSNEBalances=api;
})(typeof window!=='undefined'?window:globalThis);

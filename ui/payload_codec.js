/* Lazy lossless decoder for _v: 2 compact STATUS and SERIES payloads.
   Legacy payloads without _v: 2 pass through untouched. */
(function(root){
'use strict';

const ZERO3=Object.freeze([0,0,0]);

function decodeStatusSeries(buf,pos,nM,nG){
  const count=buf[pos++],ser=new Array(nM).fill(null);
  for(let k=0;k<count;k++){
    const mi=buf[pos++],gCode=buf[pos++];
    const month=new Array(nG);
    for(let g=0;g<nG;g++){
      const code=(gCode>>>(g*2))&3;
      if(code===0)month[g]=ZERO3;
      else if(code===1)month[g]=[buf[pos++],0,0];
      else if(code===2){const v=buf[pos++];month[g]=[v,v,0]}
      else month[g]=[buf[pos++],buf[pos++],buf[pos++]];
    }
    ser[mi]=month;
  }
  return [ser,pos];
}

function decodeStatusFacets(st){
  const nM=st.labels.length,nG=st.groups.length;
  const d=st.dict,T=d.T,B=d.B,P=d.P,D=d.D,C=d.C,M=d.M;
  const f=st.f,bdt=st.bdt,kl=st.kl,n=f.length/6;
  const facets=new Array(n);
  let bp=0,kp=0;
  for(let i=0;i<n;i++){
    const base=i*6;
    const ti=f[base],bi=f[base+1],pi=f[base+2],di=f[base+3],ci=f[base+4],mi=f[base+5];
    let mb,mk;
    [mb,bp]=decodeStatusSeries(bdt,bp,nM,nG);
    [mk,kp]=decodeStatusSeries(kl,kp,nM,nG);
    const row={
      town:ti<0?null:T[ti],
      brand:bi<0?null:B[bi],
      parent:pi<0?null:P[pi],
      pdesc:di<0?null:D[di],
      category:ci<0?null:C[ci],
      m:mb,
      m_kl:mk,
    };
    if(mi>=0)row.material=M[mi];
    if(st.facet_coverage?.[i]!=null)row.coverage=st.facet_coverage[i];
    facets[i]=row;
  }
  return facets;
}

function decodeSeriesFacets(sr){
  const nM=sr.labels.length,nG=sr.groups.length;
  const d=sr.fdict,B=d.B,P=d.P,D=d.D,T=d.T,G=d.G,M=d.M,R=d.R;
  const fr=sr.frows,fc=sr.fcells,n=fr.length/6;
  const facets=new Array(n);
  let pos=0;
  for(let i=0;i<n;i++){
    const base=i*6;
    const bi=fr[base],pi=fr[base+1],di=fr[base+2],ti=fr[base+3],gi=fr[base+4],mi=fr[base+5];
    const mCnt=fc[pos++],mSer=new Array(nM).fill(null);
    for(let k=0;k<mCnt;k++){
      const mIdx=fc[pos++],gMask=fc[pos++];
      const month=new Array(nG).fill(null);
      for(let g=0;g<nG;g++){
        if(!(gMask&(1<<g)))continue;
        const fl=fc[pos++];
        const lm=(fl&1)?fc[pos++]:null;
        const o=(fl&2)?fc[pos++]:null;
        const nv=(fl&4)?fc[pos++]:null;
        const rc=(fl>>>3)&3;
        const r=rc===0?null:rc===1?lm:rc===2?(lm-o):fc[pos++];
        let ckl=null;
        if(fl&32){
          const klm=(fl&64)?fc[pos++]:null;
          const ko=(fl&128)?fc[pos++]:null;
          const kn=(fl&256)?fc[pos++]:null;
          const klrc=(fl>>>9)&3;
          const kr=klrc===0?null:klrc===1?klm:klrc===2?(klm-ko):fc[pos++];
          ckl={lm:klm,o:ko,n:kn,r:kr};
        }
        const rem=(fl&2048)?R[fc[pos++]]:null;
        const cell={lm,o,n:nv,r,rem};
        if(ckl!==null)cell.kl=ckl;
        month[g]=cell;
      }
      mSer[mIdx]=month;
    }
    const row={
      brand:bi<0?null:B[bi],
      parent:pi<0?null:P[pi],
      pdesc:di<0?null:D[di],
      town:ti<0?null:T[ti],
      m:mSer,
    };
    if(gi>=0)row.mitigation=G[gi];
    if(mi>=0)row.material=M[mi];
    facets[i]=row;
  }
  return facets;
}

function decodeDohPairs(doh){
  const d=doh.pdict,T=d.T,B=d.B,P=d.P,G=d.G;
  const pr=doh.prows,ps=doh.pstock,n=pr.length/4;
  const pairs=new Array(n);
  let sp=0;
  for(let i=0;i<n;i++){
    const base=i*4;
    const ti=pr[base],bi=pr[base+1],pi=pr[base+2],rate=pr[base+3];
    const cnt=ps[sp++],stock={};
    for(let k=0;k<cnt;k++){
      stock[G[ps[sp++]]]=ps[sp++];
    }
    pairs[i]={t:ti<0?null:T[ti],b:bi<0?null:B[bi],p:pi<0?null:P[pi],rate,stock};
  }
  return pairs;
}

function installSeriesFacets(target,labels,groups){
  const descriptor=Object.getOwnPropertyDescriptor(target,'facets');
  if(target._v!==2||!target.frows||descriptor)return;
  Object.defineProperty(target,'facets',{
    configurable:true,
    enumerable:true,
    get(){
      const facets=decodeSeriesFacets({fdict:target.fdict,frows:target.frows,fcells:target.fcells,labels,groups});
      Object.defineProperty(target,'facets',{value:facets,writable:true,configurable:true,enumerable:true});
      delete target.frows;delete target.fcells;delete target.fdict;
      return facets;
    },
  });
}

function install(status,series){
  if(status&&status._v===2&&!Array.isArray(status.facets)){
    Object.defineProperty(status,'facets',{
      configurable:true,
      enumerable:true,
      get(){
        const facets=decodeStatusFacets(status);
        Object.defineProperty(status,'facets',{value:facets,writable:true,configurable:true,enumerable:true});
        delete status.f;delete status.bdt;delete status.kl;delete status.dict;delete status.facet_coverage;
        return facets;
      },
    });
  }
  if(series){
    installSeriesFacets(series,series.labels,series.groups);
    for(const measure of Object.values(series.measures||{})){
      if(measure&&typeof measure==='object')installSeriesFacets(measure,series.labels,series.groups);
    }
  }
  const doh=series&&series.doh;
  if(doh&&doh._pv===2&&!Array.isArray(doh.pairs)&&doh.prows){
    Object.defineProperty(doh,'pairs',{
      configurable:true,
      enumerable:true,
      get(){
        const pairs=decodeDohPairs(doh);
        Object.defineProperty(doh,'pairs',{value:pairs,writable:true,configurable:true,enumerable:true});
        delete doh.prows;delete doh.pstock;delete doh.pdict;
        return pairs;
      },
    });
  }
}

const api={install,decodeStatusFacets,decodeSeriesFacets,decodeDohPairs};
if(typeof module!=='undefined')module.exports=api;
root.FSNECodec=api;
})(typeof window!=='undefined'?window:globalThis);

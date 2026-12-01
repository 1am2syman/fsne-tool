const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const text=fs.readFileSync('ui/evolution/refchart.js','utf8');
const functions=text.slice(text.indexOf('      function pairArrayToMap'),text.indexOf('      function baseLinkWidth'));
function history(months,quantities=Array(months).fill(1000)){
  const nodes=[],links=[],transitions=[],byId=new Map();
  const addNode=(id,kind,column)=>{const n={id,kind,column,sourceLinks:[],targetLinks:[],value:kind==='month'?1000:500};nodes.push(n);byId.set(id,n);return n};
  const addLink=(s,t,value)=>{const edge={source:byId.get(s),target:byId.get(t),lineage_values:[[0,value]],value};links.push(edge);edge.source.sourceLinks.push(edge);edge.target.targetLinks.push(edge)};
  for(let m=1;m<=months;m++){
    addNode(`month:M${m}`,'month',2*m);
    for(const c of ['a','b'])addNode(`category:M${m}:${c}`,'category',2*m+1);
  }
  for(let m=1;m<=months;m++)for(const c of ['a','b']){
    addLink(`month:M${m}`,`category:M${m}:${c}`,quantities[m-1]/2);
    if(m<months){
      const carry=Math.min(quantities[m-1],quantities[m]);
      addLink(`category:M${m}:${c}`,`month:M${m+1}`,carry/2);
      if(quantities[m-1]>carry){
        const id=`outcome:M${m}:reduced`;
        if(!byId.has(id))addNode(id,'exit',2*m+2);
        addLink(`category:M${m}:${c}`,id,(quantities[m-1]-carry)/2);
      }
      for(const d of ['a','b'])transitions.push({source:`category:M${m}:${c}`,junction:`month:M${m+1}`,target:`category:M${m+1}:${d}`,lineage_values:[[0,carry/4]]});
    }
  }
  const up=new Map(),down=new Map();
  for(const tr of transitions){
    const u=`${tr.junction}|${tr.target}`,d=`${tr.junction}|${tr.source}`;
    up.set(u,[...(up.get(u)||[]),tr]);down.set(d,[...(down.get(d)||[]),tr]);
  }
  const ctx=vm.createContext({graph:{links},transitionsByJunctionTarget:up,transitionsByJunctionSource:down,
    linkByKey:new Map(links.map(l=>[`${l.source.id}|${l.target.id}`,l]))});
  vm.runInContext(functions,ctx);
  return {ctx,byId,links};
}
test('30-month branching histories trace every month forward and backward at exact shares',()=>{
  for(const month of [1,15,30]){
    const {ctx,byId}=history(30);
    const focus=ctx.collectSliceFocusFromNode(byId.get(`category:M${month}:a`));
    for(let m=1;m<=30;m++)assert.equal(focus.nodeValues.get(byId.get(`month:M${m}`)),500,`anchor ${month}, hub ${m}`);
    assert.equal(focus.nodeValues.get(byId.get(`category:M${month}:a`)),500);
    assert.equal(focus.nodeValues.get(byId.get(`category:M${month}:b`))||0,0);
  }
});
test('partial category selections conserve carry and exit quantities through reductions',()=>{
  const {ctx,byId,links}=history(3,[1000,1000,500]);
  const focus=ctx.collectSliceFocusFromNode(byId.get('category:M1:a'));
  assert.equal(focus.nodeValues.get(byId.get('month:M2')),500);
  assert.equal(focus.nodeValues.get(byId.get('category:M2:a')),250);
  assert.equal(focus.nodeValues.get(byId.get('month:M3')),250);
  assert.equal(focus.nodeValues.get(byId.get('outcome:M2:reduced')),250);
  for(const target of ['month:M3','outcome:M2:reduced']){
    const edge=links.find(l=>l.source.id==='category:M2:a'&&l.target.id===target);
    const selected=ctx.collectSliceFocusFromLink(edge);
    assert.equal(selected.nodeValues.get(byId.get('month:M1')),250,`conditioned ${target} upstream`);
    assert.equal(selected.nodeValues.get(byId.get('category:M2:a')),250);
  }
});
test('30-month whole hubs retain both branches after merges',()=>{
  const {ctx,byId}=history(30);
  const focus=ctx.collectSliceFocusFromNode(byId.get('month:M15'));
  for(let m=1;m<=30;m++)assert.equal(focus.nodeValues.get(byId.get(`month:M${m}`)),1000);
});

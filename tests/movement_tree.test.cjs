const {test}=require('node:test');
const assert=require('node:assert/strict');
const {movementTree,mergeMovement}=require('../ui/report_filters.js');

const cell=(lm,o,n,r,kl,rem=null)=>({lm,o,n,r,rem,kl});
const a=cell(100,70,5,30,{lm:1,o:.7,n:.05,r:.3},'Push');
const b=cell(20,15,null,5,{lm:2,o:1.5,n:null,r:.5},'push, Rotate');
const c=cell(null,null,40,null,{lm:null,o:null,n:4,r:null});
const d=cell(50,40,0,10,{lm:10,o:8,n:0,r:2});
const z=cell(0,0,0,0,{lm:0,o:0,n:0,r:0});
const fixture=()=>[
  {brand:'A',parent:'P',pdesc:'Same',town:'North',material:'1',mitigation:'Actionable',m:[[a,null],null]},
  {brand:'A',parent:'P',pdesc:'Same',town:'North',material:'2',mitigation:'Good',m:[[b,null],null]},
  {brand:'A',parent:'P',pdesc:'Same',town:'',material:'3',mitigation:'Good',m:[[c,null],[null,z]]},
  {brand:'A',parent:'Q',pdesc:'Same',town:'North',material:'4',mitigation:'Good',m:[[d,null],null]},
  {brand:'B',parent:'P',pdesc:'Same',town:'North',material:'5',mitigation:'Good',m:[null,[null,z]]},
];
const child=(node,dimension,raw)=>node.kids.find(n=>n.dimension===dimension&&n.path.at(-1)[1]===raw);
const at=(node,...parts)=>parts.reduce((n,[k,v])=>child(n,k,v),node);
const checkCell=(actual,lm,o,n,r,kl,rem=null)=>assert.deepEqual(actual,{lm,o,n,r,rem,kl});
function freeze(x){if(x&&typeof x==='object'&&!Object.isFrozen(x)){Object.values(x).forEach(freeze);Object.freeze(x)}return x}

for(const order of ['bpt','btp'])test(`${order} aggregates independently expected values at all levels in both units`,()=>{
  const rows=fixture(),before=structuredClone(rows);freeze(rows);
  const root=movementTree(rows,2,2,order);
  assert.equal(root.id,'total');assert.equal(root.level,-1);assert.deepEqual(root.path,[]);
  checkCell(root.m[0][0],170,125,45,45,{lm:13,o:10.2,n:4.05,r:2.8},'Push, Rotate');
  checkCell(root.m[1][1],0,0,0,0,{lm:0,o:0,n:0,r:0});
  assert.equal(root.m[0][1],null);assert.equal(root.m[1][0],null);
  const brand=at(root,['brand','A']);
  checkCell(brand.m[0][0],170,125,45,45,{lm:13,o:10.2,n:4.05,r:2.8},'Push, Rotate');
  const north=order==='bpt'?at(brand,['parent','P'],['town','North']):at(brand,['town','North'],['parent','P']);
  checkCell(north.m[0][0],120,85,5,35,{lm:3,o:2.2,n:.05,r:.8},'Push, Rotate');
  const blank=order==='bpt'?at(brand,['parent','P'],['town','']):at(brand,['town',''],['parent','P']);
  checkCell(blank.m[0][0],null,null,40,null,{lm:null,o:null,n:4,r:null});
  assert.equal(blank.town,'');assert.equal(blank.parentCode,'P');assert.equal(blank.pdesc,'Same');
  const q=order==='bpt'?at(brand,['parent','Q'],['town','North']):at(brand,['town','North'],['parent','Q']);
  checkCell(q.m[0][0],50,40,0,10,{lm:10,o:8,n:0,r:2});
  const other=at(root,['brand','B']);assert.equal(other.m[0],null);
  checkCell(other.m[1][1],0,0,0,0,{lm:0,o:0,n:0,r:0});
  const intermediate=order==='bpt'?at(brand,['parent','P']):at(brand,['town','North']);
  if(order==='bpt')checkCell(intermediate.m[0][0],120,85,45,35,{lm:3,o:2.2,n:4.05,r:.8},'Push, Rotate');
  else checkCell(intermediate.m[0][0],170,125,5,45,{lm:13,o:10.2,n:.05,r:2.8},'Push, Rotate');
  assert.deepEqual(rows,before);
});

test('typed paths distinguish order, blanks, repeated names and delimiter characters',()=>{
  const rows=fixture();
  rows.push({brand:'A',parent:'P',pdesc:'Same',town:'North\u0001P',m:[[z,null],null]},
    {brand:'A',parent:'North\u0001P',pdesc:'Same',town:'P',m:[[z,null],null]});
  const a=movementTree(rows,2,2,'bpt'),b=movementTree(rows,2,2,'btp');
  const ids=[];const visit=n=>{ids.push(n.id);n.kids.forEach(visit)};visit(a);
  assert.equal(new Set(ids).size,ids.length);
  const p=at(a,['brand','A'],['parent','P']);
  assert.deepEqual(JSON.parse(p.id),[['brand','A'],['parent','P']]);
  assert.notEqual(p.id,at(b,['brand','A'],['town','P']).id);
  assert.notEqual(at(a,['brand','A'],['parent','P'],['town','North']).id,
    at(a,['brand','B'],['parent','P'],['town','North']).id);
  assert.equal(at(a,['brand','A'],['parent','P'],['town','']).path.at(-1)[1],'');
});

test('raw monthly values support caller sorting without changing source or sibling order',()=>{
  const root=movementTree(fixture(),2,2,'btp'),brand=at(root,['brand','A']);
  const original=brand.kids.map(n=>n.name);
  const sorted=brand.kids.slice().sort((x,y)=>(y.m[0]?.[0]?.lm??-Infinity)-(x.m[0]?.[0]?.lm??-Infinity));
  assert.deepEqual(sorted.map(n=>n.name),['North','']);
  assert.deepEqual(brand.kids.map(n=>n.name),original);
  assert.equal(sorted[0].m[0][0].lm,170);
});

test('empty inputs, unknown orders, and legacy merger contract',()=>{
  assert.deepEqual(movementTree([],2,2,'bpt'),{id:'total',name:'All stock',path:[],level:-1,m:[null,null],kids:[]});
  assert.throws(()=>movementTree([],2,2,'invalid'),/Unknown movement hierarchy/);
  assert.throws(()=>movementTree([],2,2,'__proto__'),/Unknown movement hierarchy/);
  const old=mergeMovement(fixture(),2,2);
  checkCell(old.total[0][0],170,125,45,45,{lm:13,o:10.2,n:4.05,r:2.8},'Push, Rotate');
  assert.equal(old.brands[0].p[0].c,'P');
  assert.deepEqual(Object.keys(old).sort(),['brands','total']);
});

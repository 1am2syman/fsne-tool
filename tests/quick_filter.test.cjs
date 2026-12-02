const {test}=require('node:test');
const assert=require('node:assert/strict');
const Q=require('../ui/quick_filter.js');
const {Group,matches}=require('../ui/report_filters.js');
const defs=[{key:'brand',label:'Brand'},{key:'parent',label:'Parent SKU'},{key:'town',label:'Town'}];
const rows=[
  {brand:'BPCNO-LP',parent:'101',pdesc:'BPCNO LP 100ML',town:'Sylhet'},
  {brand:'BPCNO-AC',parent:'102',pdesc:'BPCNO AC 50ML',town:'Bhairob'},
  {brand:'JFB_SHMP',parent:'201',pdesc:'JFB SHMP 180ML',town:'Sylhet'},
  {brand:'PN_SHMP',parent:'202',pdesc:'PN SHMP 340ML',town:'Narshingdi'},
  {brand:'SAFF ACTV',parent:'301',pdesc:'SAF ACTV+ 100G',town:'Rajshahi'},
];
const V=Q.vocabulary(defs,rows);
const st=s=>Object.fromEntries(Object.entries(s).map(([k,v])=>[k,[...v].sort()]));
test('commas are or within a field and spaced plus is and across fields',()=>{
  const r=Q.compile(V,'bpcno, shmp + sylhet');
  assert.deepEqual(st(r.state),{brand:['BPCNO-AC','BPCNO-LP','JFB_SHMP','PN_SHMP'],town:['Sylhet']});
  assert.deepEqual(r.hints,[]);
  assert.deepEqual(rows.filter(x=>matches(x,r.state)).map(x=>x.parent),['101','201']);
});
test('negation, typo tolerance and field prefixes',()=>{
  assert.deepEqual(st(Q.compile(V,'!sylhet').state),{town:['Bhairob','Narshingdi','Rajshahi']});
  const typo=Q.resolve(V,'narsingdi');assert.equal(typo.dim,'town');assert.equal(typo.typo,true);
  assert.equal(Q.resolve(V,'town:raj').dim,'town');
  assert.equal(Q.resolve(V,'sku:shmp').dim,'parent');
  assert.equal(Q.resolve(V,'-sylhet').neg,false);
  assert.equal(Q.resolve(V,'BPCNO-LP').neg,false);
  assert.equal(Q.resolve(V,'minus sylhet').neg,false);
});
test('operators need no spaces; quotes keep a literal plus or comma in a name',()=>{
  for(const q of ['bpcno+sylhet','bpcno +sylhet','bpcno+ sylhet',' bpcno , pn_shmp+sylhet'])
    assert.deepEqual(Object.keys(Q.compile(V,q).state).sort(),['brand','town'],q);
  assert.deepEqual(st(Q.compile(V,'bpcno,shmp+sylhet').state),st(Q.compile(V,'bpcno, shmp + sylhet').state));
  const r=Q.compile(V,'"SAF ACTV+ 100G"+rajshahi');
  assert.equal(r.groups.length,2);assert.deepEqual(st(r.state).parent,['301']);
  assert.equal(Q.scan('"a+b, c"+d').length,2);
  assert.deepEqual(st(Q.compile(V,'"BPCNO-LP"').state),{brand:['BPCNO-LP']});
  assert.equal(Q.resolve(V,'"Nowhere"').kind,'none');
});
test('impossible and mixed groups get hints with text fixes',()=>{
  const r=Q.compile(V,'"BPCNO-LP" + "JFB_SHMP"');
  assert.equal(r.hints[0].type,'onedim');assert.deepEqual(r.empty,['brand']);
  assert.equal(Q.mergeFix('"BPCNO-LP" + "JFB_SHMP"',0,1),'"BPCNO-LP", "JFB_SHMP"');
  const m=Q.compile(V,'"BPCNO-LP", sylhet');
  assert.equal(m.hints[0].type,'mixed');assert.deepEqual(m.state,{});
  assert.equal(Q.splitFix(V,'"BPCNO-LP", sylhet',0),'"BPCNO-LP" + sylhet');
});
test('Tab override changes the field a word means',()=>{
  const override=new Map([['shmp','parent']]);
  assert.equal(Q.resolve(V,'shmp').dim,'brand');assert.equal(Q.resolve(V,'shmp',override).dim,'parent');
});
test('serialized text round-trips and prefers short exclusions',()=>{
  const state={brand:new Set(['BPCNO-LP','PN_SHMP']),town:new Set(['Bhairob','Narshingdi','Rajshahi','Sylhet'].filter(t=>t!=='Rajshahi'))};
  const chips=Q.serialize(V,state);
  assert.equal(chips[1].neg,true);assert.equal(chips[1].text,'!"Rajshahi"');
  assert.deepEqual(st(Q.compile(V,Q.serializeText(V,state)).state),st(state));
  const parent={parent:new Set(['301'])};
  assert.deepEqual(st(Q.compile(V,Q.serializeText(V,parent)).state),{parent:['301']});
});
test('selection keeps, adds and excludes against the committed filter',()=>{
  const items=[{facts:{brand:'BPCNO-LP',town:'Sylhet'},primary:'town'},{facts:{brand:'PN_SHMP'},primary:'brand'}];
  assert.deepEqual(st(Q.keepState({town:new Set(['Bhairob'])},items)),{town:['Sylhet'],brand:['BPCNO-LP','PN_SHMP']});
  assert.deepEqual(st(Q.addState({brand:new Set(['SAFF ACTV'])},items)),{brand:['BPCNO-LP','PN_SHMP','SAFF ACTV']});
  assert.deepEqual(st(Q.excludeState(V,{},[items[1]])),{brand:['BPCNO-AC','BPCNO-LP','JFB_SHMP','SAFF ACTV']});
  assert.deepEqual(st(Q.excludeState(V,{brand:new Set(['PN_SHMP','JFB_SHMP'])},[items[1]])),{brand:['JFB_SHMP']});
});
test('group previews without recording and undoes committed changes per scope',()=>{
  const container={classList:{add(){}},append(){}};
  const group=Object.create(Group.prototype);let draws=0;
  Object.assign(group,{source:()=>rows,onChange:()=>draws++,states:new Map(),state:{},defs,histories:new Map(),previewing:false,controls:[],clear:{hidden:true},container});
  group.use('a');
  group.preview({brand:new Set(['PN_SHMP'])});assert.equal(group.rows().length,1);assert.equal(group.history().undo.length,0);
  group.endPreview();assert.equal(group.rows().length,5);
  group.apply({town:new Set(['Sylhet'])});group.apply({town:new Set(['Sylhet']),brand:new Set(['JFB_SHMP'])});
  assert.equal(group.rows().length,1);
  assert.equal(group.undo(),true);assert.equal(group.rows().length,2);
  assert.equal(group.undo(),true);assert.equal(group.rows().length,5);assert.equal(group.undo(),false);
  assert.equal(group.redo(),true);assert.equal(group.rows().length,2);
  group.use('b');assert.equal(group.undo(),false);group.use('a');assert.deepEqual(group.selection(),{town:['Sylhet']});
  assert.ok(draws>0);
});
test('values without rows do not block the short exclusion chip',()=>{
  const state={town:new Set(['Bhairob','Narshingdi','Rajshahi','Unlisted'])};
  const chip=Q.serialize(V,state)[0];
  assert.equal(chip.neg,true);assert.equal(chip.text,'!"Sylhet"');
  assert.deepEqual(rows.filter(r=>require('../ui/report_filters.js').matches(r,Q.compile(V,chip.text).state)).length,rows.filter(r=>require('../ui/report_filters.js').matches(r,state)).length);
});
test('a group without scopes can undo its first change',()=>{
  const fake=()=>({classList:{add(){},toggle(){},remove(){}},dataset:{},style:{},append(){},setAttribute(){},addEventListener(){}});
  global.document={createElement:fake};
  const container={classList:{add(){}},append(){}};
  try{
    const group=new Group({container,rows:()=>rows,onChange(){}});
    group.controls.forEach(c=>c.refresh=()=>{});
    group.apply({town:new Set(['Sylhet'])});
    assert.equal(group.undo(),true);assert.deepEqual(group.selection(),{});
  }finally{delete global.document}
});

const richDefs=[...defs,{key:'mitigation',label:'Mitigation category'}];
const richRows=[
  {brand:'BPCNO-LP',parent:'101',pdesc:'BPCNO LP 100ML',town:'Ashuliya',mitigation:'Transfer'},
  {brand:'BPCNO-AC',parent:'102',pdesc:'BPCNO AC 50ML',town:'Ashuliya South',mitigation:'Sales push'},
  {brand:'JFB_SHMP',parent:'201',pdesc:'BELI (F BELI 15ML) 120TK 96X100ML',town:'Sylhet',mitigation:'Transfer'},
  {brand:'JFB_SOAP',parent:'202',pdesc:'JFB TPST GEL OR 100TK 48X45G',town:'Sylhet',mitigation:'Not actionable'},
  {brand:'JFB_WASH',parent:'203',pdesc:'BELI 200TK 96X200ML',town:'Narshingdi',mitigation:'Transfer'},
  {brand:'PN_SHMP_S',parent:'204',pdesc:'PN SHMP 340ML',town:'Rajshahi',mitigation:'Sales push'},
  {brand:'RK_CLO_S',parent:'301',pdesc:'SAF ACTV+ 100G',town:'Bhairob',mitigation:''},
];
const VR=Q.vocabulary(richDefs,richRows);

test('wildcards and start/end anchors select multiple items accurately',()=>{
  assert.deepEqual(st(Q.compile(VR,'brand:bpc*').state),{brand:['BPCNO-AC','BPCNO-LP']});
  assert.deepEqual(st(Q.compile(VR,'brand:*_s').state),{brand:['PN_SHMP_S','RK_CLO_S']});
  assert.deepEqual(st(Q.compile(VR,'brand:bpcno-?p').state),{brand:['BPCNO-LP']});
  assert.deepEqual(st(Q.compile(VR,'sku:*(*)*').state),{parent:['201']});
  assert.deepEqual(st(Q.compile(VR,'^bpc').state),{brand:['BPCNO-AC','BPCNO-LP']});
  assert.deepEqual(st(Q.compile(VR,'sku:100ml$').state),{parent:['101','201']});
  assert.deepEqual(st(Q.compile(VR,'town:^ashuliya$').state),{town:['Ashuliya']});
  assert.deepEqual(st(Q.compile(VR,'town:^ashuliya').state),{town:['Ashuliya','Ashuliya South']});
});

test('safe regex selects multiple items and flags invalid or unsafe regexes without crashing',()=>{
  assert.deepEqual(st(Q.compile(VR,'sku:/(100|200)ml/').state),{parent:['101','201','203']});
  assert.deepEqual(st(Q.compile(VR,'sku:/\\(f /').state),{parent:['201']});
  assert.deepEqual(st(Q.compile(VR,'brand:/^(bpc|pn)/i').state),{brand:['BPCNO-AC','BPCNO-LP','PN_SHMP_S']});
  assert.deepEqual(st(Q.compile(VR,'sku:/(\\d+ml)?100g/').state),{parent:['301']});
  // Operators and connectors inside regex literals never split the scanner.
  assert.equal(Q.scan('sku:/a+b, c or d/ + sylhet').length,2);
  assert.equal(Q.scan('/100\\/200/ + sylhet').length,2);
  // Invalid, unclosed, unsupported-flag, and nested-quantifier regexes produce error diagnostics.
  const unclosed=Q.compile(VR,'sku:/(100|200)ml');
  assert.equal(unclosed.errors.length,1);assert.equal(unclosed.errors[0].error,'unclosed');
  const bad=Q.compile(VR,'/[unclosed/');
  assert.equal(bad.errors.length,1);assert.equal(bad.errors[0].error,'syntax');
  const badParen=Q.compile(VR,'/(100|200/');
  assert.equal(badParen.errors.length,1);assert.equal(badParen.errors[0].error,'syntax');
  const redos=Q.compile(VR,'/(a+)+$/');
  assert.equal(redos.errors.length,1);assert.equal(redos.errors[0].error,'complex');
  const badFlag=Q.compile(VR,'/bpc/g');
  assert.equal(badFlag.errors.length,1);assert.equal(badFlag.errors[0].error,'flags');
});

test('natural-language connectors, space-negation, and group negation propagation',()=>{
  assert.deepEqual(
    st(Q.compile(VR,'bpcno or shmp in sylhet').state),
    st(Q.compile(VR,'bpcno, shmp + sylhet').state),
  );
  assert.deepEqual(
    st(Q.compile(VR,'bpcno and ashuliya').state),
    st(Q.compile(VR,'bpcno + ashuliya').state),
  );
  // Space-prefixed !term negates, while hyphens (leading or intra-word) and "minus" stay literal.
  assert.deepEqual(st(Q.compile(VR,'jfb !soap').state),{brand:['JFB_SHMP','JFB_WASH']});
  assert.equal(Q.scan('jfb -soap').length,1);
  assert.equal(Q.resolve(VR,'-sylhet').neg,false);
  assert.equal(Q.resolve(VR,'minus sylhet').neg,false);
  assert.deepEqual(st(Q.compile(VR,'BPCNO-LP').state),{brand:['BPCNO-LP']});
  // except/without/not propagate across "," and "or", then reset after "in"/"and".
  assert.deepEqual(st(Q.compile(VR,'all jfb except soap, wash').state),{brand:['JFB_SHMP']});
  assert.deepEqual(st(Q.compile(VR,'all jfb except soap or wash in sylhet').state),{brand:['JFB_SHMP'],town:['Sylhet']});
  assert.deepEqual(st(Q.compile(VR,'all jfb except for soap').state),{brand:['JFB_SHMP','JFB_WASH']});
  assert.deepEqual(st(Q.compile(VR,'bpcno not in sylhet').state),{brand:['BPCNO-AC','BPCNO-LP'],town:['Ashuliya','Ashuliya South','Bhairob','Narshingdi','Rajshahi']});
  assert.deepEqual(st(Q.compile(VR,'not sylhet and bpcno').state),{brand:['BPCNO-AC','BPCNO-LP'],town:['Ashuliya','Ashuliya South','Bhairob','Narshingdi','Rajshahi']});
  // Negation works after a field prefix too.
  assert.deepEqual(st(Q.compile(VR,'brand:!bpcno-lp').state).brand.includes('BPCNO-LP'),false);
  assert.deepEqual(st(Q.compile(VR,'brand: not bpcno-lp').state).brand.includes('BPCNO-LP'),false);
  // Quoted SKU names containing OR still resolve cleanly.
  assert.deepEqual(st(Q.compile(VR,'"JFB TPST GEL OR 100TK 48X45G"').state),{parent:['202']});
});

test('natural-language pattern phrases and field inheritance across OR lists',()=>{
  assert.deepEqual(st(Q.compile(VR,'brands starting with bpc').state),{brand:['BPCNO-AC','BPCNO-LP']});
  assert.deepEqual(st(Q.compile(VR,'skus ending with 100ml').state),{parent:['101','201']});
  assert.deepEqual(st(Q.compile(VR,'skus containing (f').state),{parent:['201']});
  assert.deepEqual(st(Q.compile(VR,'brands matching /^(bpc|rk)/').state),{brand:['BPCNO-AC','BPCNO-LP','RK_CLO_S']});
  assert.deepEqual(st(Q.compile(VR,'brands not starting with bpc').state),{brand:['JFB_SHMP','JFB_SOAP','JFB_WASH','PN_SHMP_S','RK_CLO_S']});
  assert.deepEqual(st(Q.compile(VR,'skus not containing 100ml').state),{parent:['102','202','203','204','301']});
  assert.deepEqual(st(Q.compile(VR,'towns without sylhet').state),{town:['Ashuliya','Ashuliya South','Bhairob','Narshingdi','Rajshahi']});
  // Forced field carries across "," and "or" within the same group.
  assert.deepEqual(st(Q.compile(VR,'town:b*, r*').state),{town:['Bhairob','Rajshahi']});
  assert.deepEqual(st(Q.compile(VR,'sku:100ml, 200ml').state),{parent:['101','201','203']});
  // Mitigation short alias works.
  assert.deepEqual(st(Q.compile(VR,'mit:transfer').state),{mitigation:['Transfer']});
  assert.deepEqual(st(Q.compile(VR,'m:sales').state),{mitigation:['Sales push']});
});

test('Tab override works on patterns, fixes work on NL queries, and large dimensions are not truncated at 80',()=>{
  const override=new Map([['^b','town']]);
  assert.equal(Q.resolve(VR,'^b').dim,'brand');
  assert.equal(Q.resolve(VR,'^b',override).dim,'town');
  assert.equal(Q.mergeFix('"BPCNO-LP" and "JFB_SHMP"',0,1),'"BPCNO-LP", "JFB_SHMP"');
  assert.equal(Q.splitFix(VR,'"BPCNO-LP" or sylhet',0),'"BPCNO-LP" + sylhet');
  const manyRows=Array.from({length:120},(_,i)=>({brand:'B1',parent:'P1',pdesc:'SKU 1',town:'Town_'+String(i).padStart(3,'0')}));
  const VM=Q.vocabulary(defs,manyRows);
  assert.equal(Q.compile(VM,'town:/^town_/').state.town,undefined); // matches all 120 -> equivalent to All
  assert.equal(Q.resolve(VM,'town:/^town_/').vals.size,120);
  assert.equal(Q.resolve(VM,'town:town_*').vals.size,120);
  assert.equal(Q.resolve(VM,'town:town_').vals.size,120);
});

test('columnar countState matches countMatches across 0, 1, 2, 3, 4 dims and edge cases',()=>{
  const {countMatches}=require('../ui/report_filters.js');
  const states=[
    {},
    {brand:new Set(['BPCNO-LP'])},
    {brand:new Set(['BPCNO-LP','JFB_SHMP']),town:new Set(['Sylhet'])},
    {brand:new Set(['BPCNO-LP','JFB_SHMP','JFB_SOAP']),town:new Set(['Sylhet']),mitigation:new Set(['Transfer'])},
    {brand:new Set(['JFB_SHMP']),parent:new Set(['201']),town:new Set(['Sylhet']),mitigation:new Set(['Transfer'])},
    {brand:new Set()},
    {brand:new Set(['UNLISTED'])},
    {brand:new Set(['BPCNO-LP','UNLISTED']),town:new Set(['Ashuliya'])},
  ];
  for(const s of states){
    assert.equal(Q.countState(VR,s),countMatches(richRows,s));
  }
  assert.equal(Q.countState(VR,{unknown_dim:new Set(['x'])}),null);
});

test('mergeLayeredState preserves other fields, replaces same-field positive, and subtracts same-field exclusions',()=>{
  const base={brand:new Set(['BPCNO-LP','BPCNO-AC']),mitigation:new Set(['Transfer','Sales push'])};
  // Different field: AND with active filters
  const addTown=Q.mergeLayeredState(VR,base,Q.compile(VR,'sylhet'));
  assert.deepEqual(st(addTown.state),{brand:['BPCNO-AC','BPCNO-LP'],mitigation:['Sales push','Transfer'],town:['Sylhet']});
  assert.deepEqual(addTown.effects,{});
  assert.deepEqual(addTown.empty,[]);

  // Same field, exclusion only: subtracts from active brand set
  const subBrand=Q.mergeLayeredState(VR,base,Q.compile(VR,'!bpcno-lp'));
  assert.deepEqual(st(subBrand.state),{brand:['BPCNO-AC'],mitigation:['Sales push','Transfer']});
  assert.equal(subBrand.effects.brand,'narrowed');

  // Same field, positive: replaces active brand set
  const repBrand=Q.mergeLayeredState(VR,base,Q.compile(VR,'jfb'));
  assert.deepEqual(st(repBrand.state),{brand:['JFB_SHMP','JFB_SOAP','JFB_WASH'],mitigation:['Sales push','Transfer']});
  assert.equal(repBrand.effects.brand,'replaced');

  // Exclusion eliminating all remaining active values reports empty dim
  const emptyBrand=Q.mergeLayeredState(VR,{brand:new Set(['BPCNO-LP'])},Q.compile(VR,'!bpcno-lp'));
  assert.deepEqual(emptyBrand.empty,['brand']);

  // Empty query leaves base untouched
  const emptyQ=Q.mergeLayeredState(VR,base,Q.compile(VR,''));
  assert.deepEqual(st(emptyQ.state),st(base));
});

test('allocation-free globMatch handles wildcards, escapes, repeated stars, and resolve cache respects Tab overrides',()=>{
  assert.equal(Q.globMatch('',''),true);
  assert.equal(Q.globMatch('','a'),false);
  assert.equal(Q.globMatch('*',''),true);
  assert.equal(Q.globMatch('a***b?c','axxxxybzc'),true);
  assert.equal(Q.globMatch('a~*b','a*b'),true);
  assert.equal(Q.globMatch('a~*b','axxb'),false);
  assert.equal(Q.globMatch('a~?b','a?b'),true);
  assert.equal(Q.globMatch('a~?b','axb'),false);
  // Repeated compile with mutated override map must reflect updated field override.
  const ov=new Map();
  assert.equal(Q.compile(VR,'shmp',ov).groups[0].parts[0].res.dim,'brand');
  ov.set('shmp','parent');
  assert.equal(Q.compile(VR,'shmp',ov).groups[0].parts[0].res.dim,'parent');
});

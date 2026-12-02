const {test}=require('node:test');
const assert=require('node:assert/strict');
const Q=require('../ui/quick_filter.js');
const {mergeRules,ruleText,ruleChips,signature}=require('../ui/quick_filter_pane.js');
const defs=[{key:'brand',label:'Brand'},{key:'parent',label:'Parent SKU'},{key:'town',label:'Town'},
  {key:'material',label:'Material',aliases:['materials','code']},{key:'rsl',label:'RSL'}];
const catalog={brand:['BPCNO-LP','JFB_SHMP','PN_SHMP'],parent:[{value:'101',label:'Coconut oil · 101'}],
  town:['Sylhet','Bhairob','Narshingdi',''],material:[{value:'1001',label:'Oil 100ml · 1001'},{value:'1002',label:'Oil 200ml · 1002'}],rsl:['>10M','3M–6M','<3M']};
const V=Q.catalogVocabulary(defs,catalog);
const compile=query=>Q.compile(V,query);
const rule=(mode,...values)=>({mode,values});

test('catalog vocabularies match descriptions and exact codes without inventing batch counts',()=>{
  assert.equal(Q.resolve(V,'material:1001').dim,'material');
  assert.deepEqual([...Q.resolve(V,'materials:200ml').vals],['1002']);
  assert.deepEqual([...Q.resolve(V,'code:"1001"').vals],['1001']);
  assert.deepEqual([...Q.resolve(V,'parent:coconut').vals],['101']);
  assert.equal(Q.countState(V,{}),null);
  assert.equal(Q.countState(V,{brand:new Set(['BPCNO-LP'])}),null);
  assert.deepEqual([...Q.resolve(V,'town:"(Blanks)"').vals],['']);
  // The material shortcut on existing row-backed report vocabularies stays as Parent SKU.
  const old=Q.vocabulary(defs.slice(0,3),[{brand:'A',parent:'101',town:'T'}]);
  assert.equal(Q.resolve(old,'material:101').dim,'parent');
});

test('exact dimension aliases win even when catalog definitions are in a different order',()=>{
  const backwards=Q.catalogVocabulary([...defs].reverse(),catalog);
  assert.equal(Q.resolve(backwards,'material:1002').dim,'material');
  assert.equal(Q.resolve(backwards,'materials:1002').dim,'material');
});

test('query merging keeps persistent exclusions explicit, including future values and unavailable selections',()=>{
  const base={town:rule('exclude','Bhairob','No longer present'),material:rule('exclude','retired-code')};
  const merged=mergeRules(V,base,compile('!town:sylhet + brand:bpcno'));
  assert.deepEqual(merged,{town:rule('exclude','Bhairob','No longer present','Sylhet'),material:rule('exclude','retired-code'),brand:rule('include','BPCNO-LP')});
  assert.equal(merged.town.values.includes('Future town'),false);
  assert.deepEqual(base,{town:rule('exclude','Bhairob','No longer present'),material:rule('exclude','retired-code')});
});

test('positive queries replace the same field while exclusions subtract from an existing inclusion',()=>{
  const base={brand:rule('include','BPCNO-LP','JFB_SHMP'),town:rule('include','Sylhet')};
  assert.deepEqual(mergeRules(V,base,compile('!brand:bpcno')),{
    brand:rule('include','JFB_SHMP'),town:rule('include','Sylhet')});
  assert.deepEqual(mergeRules(V,base,compile('brand:pn')),{
    brand:rule('include','PN_SHMP'),town:rule('include','Sylhet')});
  assert.deepEqual(mergeRules(V,base,compile('')),base);
});

test('matching every known value remains an explicit inclusion for global scope',()=>{
  const merged=mergeRules(V,{brand:rule('exclude','JFB_SHMP')},compile('brand:*'));
  assert.deepEqual(merged.brand,rule('include',...catalog.brand));
});

test('wildcards, safe regex, exact materials, RSL and field inheritance share the existing language',()=>{
  const merged=mergeRules(V,{},compile('brand:/shmp/ + material:100? + rsl:"<3M"'));
  assert.deepEqual(merged,{brand:rule('include','JFB_SHMP','PN_SHMP'),material:rule('include','1001','1002'),rsl:rule('include','<3M')});
  const towns=mergeRules(V,{},compile('town:b*, n*'));
  assert.deepEqual(towns.town,rule('include','Bhairob','Narshingdi'));
  assert.equal(compile('brand:/[/').errors.length,1);
  assert.equal(compile('town:does-not-exist').groups[0].parts[0].res.kind,'none');
});

test('chip query text round-trips explicit signs, literal operators, blanks and value codes',()=>{
  const values=['A + B','C, D','','A "quoted", / [town] + (2)'];
  const special=Q.catalogVocabulary([{key:'town',label:'Town'}],{town:values});
  const r=rule('exclude',...values);
  assert.deepEqual(mergeRules(special,{},Q.compile(special,ruleText('town',r))),{town:r});
  const chips=ruleChips(defs,{material:rule('include','1002'),town:rule('exclude','Sylhet')},V);
  assert.match(chips.find(c=>c.key==='material').label,/Oil 200ml/);
  assert.equal(chips.find(c=>c.key==='town').negative,true);
});

test('signature ignores ordering but preserves Only/Exclude and explicit empty includes',()=>{
  assert.equal(signature({brand:rule('include','JFB_SHMP','BPCNO-LP'),town:rule('exclude','Sylhet')}),
    signature({town:rule('exclude','Sylhet'),brand:rule('include','BPCNO-LP','JFB_SHMP')}));
  assert.notEqual(signature({town:rule('include')}),signature({}));
  assert.notEqual(signature({town:rule('include','Sylhet')}),signature({town:rule('exclude','Sylhet')}));
});

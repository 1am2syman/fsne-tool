const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

// Reuse the existing fake DOM and renderer while exercising the page's public API.
const fixture = fs.readFileSync('tests/evolution_page.test.cjs', 'utf8');
const {page, node} = new Function('require', fixture.slice(0, fixture.indexOf("test('opening evolution")) + '\nreturn {page, node};')(require);

test('blank catalog values have searchable labels in every dimension', async () => {
  const source = fs.readFileSync('ui/evolution/page.js', 'utf8');
  const context = vm.createContext({env:{parents:{'':'wrong'}}, materialLabels:{'':'wrong'}});
  vm.runInContext(source.slice(source.indexOf('  function filterLabel('), source.indexOf('  function updateFilterLabels(')), context);
  for (const key of ['town', 'parent', 'mitigation', 'brand', 'material', 'rsl', 'category']) {
    assert.equal(context.filterLabel(key, ''), '(Blanks)');
  }
  const p = page();
  p.intercept(url => url.pathname.endsWith('/filters') ? {ok:true,json:async()=>({
    brand:['Brand A'], parent:['', '101'], town:['', 'Dhaka'], material:[], rsl:[], material_labels:{}
  })} : null);
  await p.open();
  for (const key of ['town', 'parent']) {
    const dropdown = p.dropdowns.get(key);
    await dropdown.open();
    assert.equal(dropdown.allOptions.find(option => option.value === '').label, '(Blanks)');
    dropdown.search.value = 'blanks';
    dropdown.search.oninput();
    assert.deepEqual(Array.from(dropdown.result()), ['']);
  }
});

test('whitespace-distinct brand scope survives graph, catalog, drill and facts requests', async () => {
  const p = page();
  p.intercept(url => url.pathname.endsWith('/facts') ? {ok:true,json:async()=>({snapshot:'2026-07-28',facts:{facets:[]}})} : null);
  await p.evolution.open({root:p.$('#root'),api:path=>`/api/${path}`,unit:'bdt',showData(){},
    scope:{lens:'exposure',filters:{brand:[' Brand ']}}});
  await p.dropdowns.get('brand').open();
  await p.host.openData(node('category:M2:sales_push'));
  await p.host.openSelection(node('category:M2:sales_push'));
  for(const endpoint of ['/exposure','/detail','/filters','/facts','/selection']) {
    const request=p.requests.findLast(url=>url.pathname.endsWith(endpoint));
    assert.ok(request,endpoint);
    assert.deepEqual(request.searchParams.getAll('brand'),[' Brand ']);
  }
});

test('raw mitigation including blank survives requests, drill, facts, Clear and CSV', async () => {
  const p = page();
  let shown;
  p.intercept(url => {
    if (url.pathname.endsWith('/facts')) return {ok:true,json:async()=>({snapshot:'2026-07-28',facts:{facets:[]}})};
    return null;
  });
  const filters = {brand:['Brand A'], category:['Actionable'], mitigation:['', 'Actionable - A']};
  await p.evolution.open({root:p.$('#root'),api:path=>`/api/${path}`,unit:'bdt',showData:value=>{shown=value},
    scope:{lens:'exposure',asOf:'2026-08-30',filters}});
  const hasScope = url => {
    assert.deepEqual(url.searchParams.getAll('mitigation'), ['', 'Actionable - A']);
    assert.deepEqual(url.searchParams.getAll('category'), ['Actionable']);
  };
  hasScope(p.requests.find(url => url.pathname.endsWith('/exposure')));
  hasScope(p.requests.find(url => url.pathname.endsWith('/detail')));
  await p.dropdowns.get('brand').open();
  hasScope(p.requests.findLast(url => url.pathname.endsWith('/filters')));
  await p.host.openData(node('category:M2:sales_push'));
  hasScope(p.requests.findLast(url => url.pathname.endsWith('/facts')));
  assert.deepEqual(Array.from(shown.evolutionFilters.mitigation), ['', 'Actionable - A']);
  await p.host.openSelection(node('category:M2:sales_push'));
  hasScope(p.requests.findLast(url => url.pathname.endsWith('/selection')));
  assert.ok(p.evolution.exportCsv());
  const csv = await p.blob.text();
  assert.match(csv, /mitigation_filter/);
  assert.match(csv, /\(Blanks\); Actionable - A/);
  await p.$('#evBack').onclick();
  p.$('#evFilters').children.find(child => child.id === 'evFilterClear').click();
  assert.deepEqual(Array.from(p.evolution.captureScope().filters.mitigation), ['', 'Actionable - A']);
  assert.match(p.$('#evNote').textContent, /Mitigation status: \(Blanks\), Actionable - A/);
});

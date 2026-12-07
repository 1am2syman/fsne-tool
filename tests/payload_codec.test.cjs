const { test } = require('node:test');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const codec = require('../ui/payload_codec.js');

function pythonPack(payload) {
  const out = execFileSync(
    'uv',
    ['run', 'python', '-c', 'import json,sys; from ui.payload_codec import pack_payload; print(json.dumps(pack_payload(json.loads(sys.stdin.read())), separators=(",",":")))'],
    { input: JSON.stringify(payload), encoding: 'utf8' },
  );
  return JSON.parse(out);
}

test('FSNECodec lazily decodes Python-packed STATUS, SERIES and DOH pairs bit-for-bit including >32 months', () => {
  const nMonths = 36; // > 32 to prove zero 31-bit bitmask overflow
  const labels = Array.from({ length: nMonths }, (_, i) => `M${i + 1}`);
  const groups = ['< 3M', '3M - 6M', '6M - 10M', '> 10M'];

  const stM1 = Array(nMonths).fill(null);
  stM1[0] = [[0, 0, 0], [100.5, 100.5, 0], [200.25, 200.25, 50.125], [1000.75, 0, 0]];
  stM1[35] = [[0, 0, 0], [0, 0, 0], [0, 0, 0], [42.125, 10.5, 2.25]];
  const stKl1 = Array(nMonths).fill(null);
  stKl1[0] = [[0, 0, 0], [0.1, 0.1, 0], [0.2, 0.2, 0.05], [1.0, 0, 0]];
  stKl1[35] = [[0, 0, 0], [0, 0, 0], [0, 0, 0], [0.04, 0.01, 0.002]];

  const stM2 = Array(nMonths).fill(null);
  stM2[33] = [[0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]]; // present month with all-zero triples
  const stKl2 = Array(nMonths).fill(null);
  stKl2[33] = [[0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]];

  const srM = Array(nMonths).fill(null);
  srM[0] = [
    null,
    { lm: 100, o: null, n: 25, r: 100, rem: 'Push', kl: { lm: 1, o: null, n: 0.25, r: 1 } },
    { lm: 200, o: 50, n: 0, r: 150, rem: null, kl: { lm: 2, o: 0.5, n: 0, r: 1.5 } },
    { lm: 100, o: 120, n: 10, r: 0, rem: 'Clamped', kl: { lm: 1, o: 1.2, n: 0.1, r: 0 } }, // r !== lm - o
  ];
  srM[34] = [
    { lm: null, o: null, n: 77.5, r: null, rem: 'New only', kl: { lm: null, o: null, n: 0.775, r: null } },
    null, null, null,
  ];

  const canonical = {
    STATUS: {
      labels,
      groups,
      categories: ['Good stock', 'Actionable'],
      total: {
        name: 'All towns', id: 'total', m: stM1,
        kids: [{ name: 'Dhaka', id: 't0', level: 0, m: stM1, kids: [{ name: 'BrandA', id: 'b0', level: 1, town: 'Dhaka', m: stM1, kids: [] }] }],
      },
      total_kl: {
        name: 'All towns', id: 'total', m: stKl1,
        kids: [{ name: 'Dhaka', id: 't0', level: 0, m: stKl1, kids: [{ name: 'BrandA', id: 'b0', level: 1, town: 'Dhaka', m: stKl1, kids: [] }] }],
      },
      facets: [
        { town: 'Dhaka', brand: 'BrandA', parent: '101', pdesc: 'Alpha', category: 'Good stock', material: '9001', m: stM1, m_kl: stKl1, coverage: [{rows: 2, units: {bdt: {missing_rows: 1}}}, null] },
        { town: '', brand: 'BrandB', parent: '102', pdesc: '', category: 'Actionable', m: stM2, m_kl: stKl2 },
      ],
    },
    SERIES: {
      labels,
      groups,
      facets: [
        { brand: 'BrandA', parent: '101', pdesc: 'Alpha', town: 'Dhaka', mitigation: 'Push', material: '9001', m: srM },
        { brand: 'BrandB', parent: '102', pdesc: '', town: '', m: Array(nMonths).fill(null) },
      ],
      doh: {
        date: '2026-08-31',
        pairs: [
          { t: 'Dhaka', b: 'BrandA', p: '101', rate: 0.125, stock: { '> 10M': 1.5, '3M - 6M': 0 } },
          { t: 'Sylhet', b: 'BrandB', p: '102', rate: null, stock: { '< 3M': 0.25 } },
        ],
      },
    },
  };

  const wire = pythonPack(canonical);
  assert.equal(wire.STATUS._v, 2);
  assert.equal(wire.SERIES._v, 2);
  assert.equal(wire.SERIES.doh._pv, 2);
  assert.equal('facets' in wire.STATUS, false);
  assert.equal('facets' in wire.SERIES, false);
  assert.equal('pairs' in wire.SERIES.doh, false);
  assert.ok(wire.STATUS.total.brand_risk.BrandA);

  codec.install(wire.STATUS, wire.SERIES);
  // Before accessing getters, packed buffers are still present
  assert.ok(Array.isArray(wire.STATUS.f));
  assert.ok(Array.isArray(wire.SERIES.frows));
  assert.ok(Array.isArray(wire.SERIES.doh.prows));

  // Accessing triggers one-shot decode + deletes packed buffers
  assert.deepStrictEqual(wire.STATUS.facets, canonical.STATUS.facets);
  assert.equal('f' in wire.STATUS, false);
  assert.equal('bdt' in wire.STATUS, false);
  // Zero triples share one frozen array
  assert.strictEqual(wire.STATUS.facets[0].m[0][0], wire.STATUS.facets[0].m[35][0]);
  assert.equal(Object.isFrozen(wire.STATUS.facets[0].m[0][0]), true);

  assert.deepStrictEqual(wire.SERIES.facets, canonical.SERIES.facets);
  assert.equal('frows' in wire.SERIES, false);
  assert.equal('fcells' in wire.SERIES, false);

  assert.deepStrictEqual(wire.SERIES.doh.pairs, canonical.SERIES.doh.pairs);
  assert.equal('prows' in wire.SERIES.doh, false);
});

test('measure facets decode independently and preserve availability and reasons', () => {
  const cell={lm:10,o:4,n:2,r:6,rem:'Push',kl:{lm:1,o:.4,n:.2,r:.6}};
  const row={brand:'A',parent:'1',pdesc:'Item',town:'',mitigation:'Good stock',material:'M',m:[[cell],null]};
  const canonical={SERIES:{labels:['Aug','Sep'],groups:['> 10M'],facets:[row],measure_version:2,measures:{
    good_stock:{available:true,facets:[row]},exposure:{available:true,facets:[row]},
    lnd:{available:false,reason:'Missing saved columns',facets:[]},
  }}};
  const wire=pythonPack(canonical),series=wire.SERIES;
  codec.install(null,series);
  codec.install(null,series);
  assert.ok(series.frows && series.measures.good_stock.frows && series.measures.exposure.frows && series.measures.lnd.frows);
  assert.deepStrictEqual(series.measures.good_stock.facets,[row]);
  assert.equal('frows' in series.measures.good_stock,false);
  assert.ok(series.frows && series.measures.exposure.frows && series.measures.lnd.frows);
  assert.deepStrictEqual(series.measures.lnd.facets,[]);
  assert.equal(series.measures.lnd.available,false);
  assert.equal(series.measures.lnd.reason,'Missing saved columns');
  assert.ok(series.measures.exposure.frows);
  assert.deepStrictEqual(series.measures.exposure.facets,[row]);
  assert.deepStrictEqual(series.facets,[row]);
  for(const measure of Object.values(series.measures)){
    assert.equal('labels' in measure,false);assert.equal('groups' in measure,false);
  }
});

test('FSNECodec.install leaves legacy payloads untouched', () => {
  const st = { labels: ['Aug 2026'], groups: ['> 10M'], facets: [{ town: 'Dhaka', m: [[[1, 0, 0]]], m_kl: [[[0.1, 0, 0]]] }] };
  const sr = { labels: ['Aug 2026'], groups: ['> 10M'], facets: [{ town: 'Dhaka', m: [null] }], doh: { pairs: [{ t: 'Dhaka', b: 'B', p: 'P', rate: 1, stock: {} }] } };
  codec.install(st, sr);
  assert.equal(st.facets.length, 1);
  assert.equal(sr.facets.length, 1);
  assert.equal(sr.doh.pairs.length, 1);
});

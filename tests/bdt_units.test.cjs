const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const template = fs.readFileSync('ui/template.html', 'utf8');
const units = template.slice(template.indexOf("let reportUnit='bdt'"), template.indexOf('let tt;'));
const change = template.slice(template.indexOf('function applyBdtScale('), template.indexOf("$$('#reportUnit [data-unit]').forEach"));

function display(saved) {
  const controls = ['reportUnit', 'mvUnit', 'scopeDialogUnit', 'evoDialogUnit'].map(id => ({
    id, buttons: ['bdt', 'kl'].map(unit => ({dataset: {unit}, setAttribute(k, v) { this[k] = v; }})),
    prepend(option) { this.option = option; },
    querySelector(selector) { return selector === '.bdt-option' ? this.option : this.buttons[0]; },
  }));
  const localStorage = {fsneBdtScale: saved};
  let renders = 0;
  const ctx = vm.createContext({
    localStorage,
    $: () => ({dataset: {}, hidden: true}),
    $$: (selector, root) => {
      if (root) return root.buttons;
      if (selector === '.bdt-scale') return controls.map(c => c.option.children[1]);
      return controls;
    },
    document: {createElement: () => ({
      dataset: {}, setAttribute() {},
      append(...children) { this.children = children; },
      set html(_markup) {
        this.buttons = ['cr', 'lac'].map(scale => ({dataset: {bdtScale: scale}, setAttribute(k, v) { this[k] = v; }}));
      },
    })},
    applyReportUnit(unit) { renders++; vm.runInContext(`reportUnit='${unit}';syncUnitControls()`, ctx); },
  });
  vm.runInContext(units + change, ctx);
  controls.forEach(c => { c.scale = c.option.children[1]; });
  return {controls, localStorage, ctx, run: code => vm.runInContext(code, ctx), get renders() { return renders; }};
}

test('Cr and Lac convert base BDT exactly and synchronize every nested toggle', () => {
  const d = display();
  assert.equal(d.run('amount(10000000)'), '1.00');
  assert.equal(d.run('unitLabel()'), 'Cr BDT');
  d.controls[0].scale.buttons[1].onclick();
  assert.equal(d.run('amount(10000000)'), '100.00');
  assert.equal(d.run('amount(-10000000)'), '-100.00');
  assert.equal(d.run('amount(500000, 3)'), '5.000');
  assert.equal(d.run('unitLabel()'), 'Lac BDT');
  assert.equal(d.localStorage.fsneBdtScale, 'lac');
  for (const c of d.controls) {
    assert.equal(c.scale.hidden, false);
    assert.equal(c.option.children[0], c.buttons[0]);
    assert.equal(c.option.dataset.active, 'true');
    assert.equal(c.scale.buttons[1]['aria-pressed'], 'true');
    assert.equal(c.scale.buttons[0]['aria-pressed'], 'false');
    assert.equal(c.buttons[0].title, 'Value in Lac BDT');
  }
  d.controls[1].scale.buttons[0].onclick();
  assert.equal(d.run('amount(10000000)'), '1.00', 'repeated changes format original BDT');
  assert.equal(d.localStorage.fsneBdtScale, 'cr');
  assert.equal(d.renders, 2);
  d.controls[2].scale.buttons[0].onclick();
  d.run("applyBdtScale('invalid')");
  assert.equal(d.renders, 2, 'unchanged or invalid preferences do not redraw');
});

test('KL hides the sub-toggle in all views and retains the saved BDT preference', () => {
  const d = display('lac');
  assert.equal(d.run('amount(10000000)'), '100.00');
  d.run("reportUnit='kl';syncUnitControls()");
  assert.equal(d.run('amount(12.5)'), '12.50');
  assert.equal(d.run('unitLabel()'), 'KL');
  for (const c of d.controls) {
    assert.equal(c.scale.hidden, true);
    assert.equal(c.option.dataset.active, 'false');
    assert.equal(c.buttons[1]['aria-pressed'], 'true');
  }
  d.run("reportUnit='bdt';syncUnitControls()");
  assert.equal(d.run('amount(10000000)'), '100.00');
  assert.equal(d.localStorage.fsneBdtScale, 'lac');
  assert.equal(display('invalid').run('unitLabel()'), 'Cr BDT');
});

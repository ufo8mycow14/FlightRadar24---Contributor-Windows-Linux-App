'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('src/frw/web/details.js', 'utf8');
const start = source.indexOf('  function drawChart(id,series,unit){');
const end = source.indexOf('  function updateFlarm(', start);
assert(start >= 0 && end > start, 'history chart renderer is present');

class Node {
  constructor(tag) { this.tagName = tag; this.attributes = {}; this.children = []; this.handlers = {}; this.textContent = ''; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  getAttribute(key) { return this.attributes[key] || null; }
  addEventListener(name, callback) { this.handlers[name] = callback; }
  focus() { this.handlers.focus?.(); }
  get lastChild() { return this.children.at(-1); }
  get circles() { return this.children.filter(node => node.tagName === 'circle'); }
  get paths() { return this.children.filter(node => node.tagName === 'path'); }
}

const svg = new Node('svg');
svg.setAttribute('aria-label', 'Received altitude samples during the last ten minutes');
const legend = new Node('p');
const now = 1_700_000_000;
const context = {
  Date: class extends Date { static now() { return now * 1000; } },
  history: [
    { time: now - 580, altitude_baro: 12345, field_times: { altitude_baro: now - 580 } },
    { time: now - 570, altitude_baro: 12350.5, field_times: { altitude_baro: now - 570 } },
    { time: now - 20, altitude_baro: 12400, field_times: { altitude_baro: now - 20 } },
  ],
  selected: 'A00010',
  byId: id => id === 'altitude-history' ? svg : legend,
  ownerDocument: () => ({ createElementNS: (_namespace, tag) => new Node(tag) }),
  number: value => String(value),
};
vm.runInNewContext(`${source.slice(start, end)};globalThis.renderChart=drawChart;`, context);
context.renderChart('altitude-history', [['altitude_baro', 'Barometric', '#08776a']], 'ft');

assert.equal(svg.getAttribute('role'), 'group');
assert.equal(svg.circles.length, 3, 'only received samples have inspectable points');
assert.equal(svg.circles.filter(point => point.attributes.tabindex === '0').length, 1);
assert.match(svg.circles[2].attributes['aria-label'], /Barometric: 12400 ft at .*Z$/);
assert.equal((svg.paths[0].attributes.d.match(/M/g) || []).length, 2, 'the long report gap remains open');

svg.circles[2].focus();
svg.circles[2].handlers.keydown({ key: 'ArrowLeft', preventDefault() {} });
assert.equal(legend.textContent, 'Barometric (ft) · Barometric: 12350.5 ft at 2023-11-14T22:03:50.000000Z');
assert.equal(svg.circles[1].attributes['aria-pressed'], 'true');
assert.equal(svg.circles[1].attributes.tabindex, '0');
svg.circles[0].handlers.pointerover();
assert.match(legend.textContent, /Barometric: 12345 ft at .*Z$/);
assert.equal(svg.circles[0].attributes['aria-pressed'], 'true');
context.renderChart('altitude-history', [['altitude_baro', 'Barometric', '#08776a']], 'ft');
assert.equal((svg.getAttribute('aria-label').match(/Focus a plotted sample/g) || []).length, 1);

console.log('Web history chart sample inspection, keyboard navigation, UTC labels, and gap preservation passed.');

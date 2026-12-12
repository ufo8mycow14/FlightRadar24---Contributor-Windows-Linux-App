'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../src/frw/web/app.js'), 'utf8');
const elements = new Map();
function element() {
  return {
    dataset: {}, children: [], attributes: {},
    append(child) { this.children.push(child); },
    replaceChildren() { this.children = []; },
    setAttribute(name, value) { this.attributes[name] = value; },
  };
}
function select(id) {
  if (!elements.has(id)) elements.set(id, element());
  return elements.get(id);
}
const sample = {
  state: 'recent', label: 'Receiving', mode: 'receiver', source: 'USB', age_seconds: 0,
  tracked: 4, positioned: 2, counts: [null, 0, 1, 2, 5, 2, 0, 1, 4, 3, 2, 1], summary: 'Test summary',
};
let online = true;
const context = vm.createContext({
  $: select, document: {createElementNS: element}, page: 'overview', stopped: false, status: null, config: {},
  renderAircraft() { select('aircraft-body').replaceChildren(); },
  planefinderRevision: 0, statusPollError: null, setTimeout() {}, showNotice() {},
  AircraftDetails: {connectionError() {}, refresh: async () => { throw new Error('Details unavailable'); }},
  renderStatus() { select('connection').textContent = sample.label; context.renderPulse(sample); },
  api: async () => { if (!online) throw new Error('Offline'); return {reception: sample}; },
  refreshAcars: async () => {},
});
vm.runInContext(source.slice(source.indexOf('function renderPulse('), source.indexOf('function renderStatus()')), context);
vm.runInContext(source.slice(source.indexOf('async function poll()'), source.indexOf('async function refreshAcars()')), context);

(async () => {
  await context.poll();
  assert.equal(select('connection').textContent, 'Receiving');
  assert.equal(select('pulse-age').textContent, 'Last report 0 s ago');
  assert.match(select('pulse-total').textContent, /^21 reports/);
  assert.match(select('pulse-chart').attributes['aria-label'], /not observed, 0, 1/);
  const bars = select('pulse-chart').children;
  context.renderPulse(sample);
  assert.equal(select('pulse-chart').children, bars);
  let release;
  let acarsReads = 0;
  context.refreshAcars = () => new Promise(resolve => { release = resolve; acarsReads++; });
  await context.poll();
  await context.poll();
  assert.equal(acarsReads, 1);
  assert.equal(select('connection').textContent, 'Receiving');
  select('aircraft-body').append(element());
  online = false;
  await context.poll();
  assert.equal(select('connection').textContent, 'Disconnected');
  assert.equal(select('pulse-copy').disabled, true);
  assert.equal(select('pulse-chart').children.length, 0);
  assert.equal(select('metric-rate').textContent, '—');
  assert.equal(context.status, null);
  assert.equal(select('aircraft-body').children.length, 0);
  assert.equal(select('start').disabled, true);
  assert.equal(select('stop').disabled, true);
  release();
  online = true;
  await context.poll();
  assert.equal(select('pulse-copy').disabled, false);
  context.renderPulse({...sample, mode: 'snapshot', state: 'snapshot', counts: []});
  assert.equal(select('pulse-figure').hidden, true);
  assert.match(select('pulse-age').textContent, /snapshot/);
})().catch(error => { console.error(error); process.exitCode = 1; });

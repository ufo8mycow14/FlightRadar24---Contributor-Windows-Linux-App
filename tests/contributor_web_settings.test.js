'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('src/frw/web/app.js', 'utf8');
const html = fs.readFileSync('src/frw/web/index.html', 'utf8');
const descriptorStart = source.indexOf('const fieldNames={};');
const descriptorEnd = source.indexOf('const nullable=', descriptorStart);
const saveStart = source.indexOf('async function save(groups)');
const saveEnd = source.indexOf('function navigate(', saveStart);
const formStart = source.indexOf("for(const [form,groups]of [['receiver-form'", saveEnd);
const formEnd = source.indexOf("$('key-form')", formStart);
const statusStart = source.indexOf('function renderContributorStream()');
const statusEnd = source.indexOf('function renderStatus()', statusStart);
assert(descriptorStart >= 0 && descriptorEnd > descriptorStart);
assert(saveStart >= 0 && saveEnd > saveStart);
assert(formStart >= 0 && formEnd > formStart);
assert(statusStart >= 0 && statusEnd > statusStart);

for (const text of [
  'OpenSky Network feeders', 'receiver type “other”', '127.0.0.1',
  'FlightAware and OpenSky Network', 'does not identify a feeder',
]) assert.ok(html.includes(text), `Expected feeder guidance: ${text}`);
assert.ok(html.includes('flightaware.com/adsb/piaware/advanced_configuration'));
assert.ok(html.includes('opensky-network.org/feed/debian'));
assert.match(html, /<div [^>]*id="planefinder-card"[^>]*hidden>/);
assert.match(html, /<div id="shared-output-panel" hidden>\s*<form id="shared-output" aria-labelledby="network-title">/);
assert.match(html, /<div id="aircraft-details"[^>]*role="dialog"[^>]*aria-labelledby="detail-callsign"/);
const workspace = fs.readFileSync('src/frw/web/console.js', 'utf8');
for (const provider of ['FlightAware', 'OpenSky Network']) {
  assert.ok(workspace.includes(`['${provider}','shared-output-panel']`));
}

const elements = new Map();
const $ = id => {
  if (!elements.has(id)) elements.set(id, {
    id, disabled: false, hidden: false, checked: false, value: '', textContent: '',
    addEventListener() {},
  });
  return elements.get(id);
};
const calls = [];
const context = {
  $, document: { getElementById: $ },
  config: { feed_enabled: false, contributor_enabled: false, contributor_bind: '127.0.0.1',
    contributor_port: 31005 },
  status: null,
  api: async (...args) => { calls.push(args); return {}; },
  showNotice: () => {},
};
vm.createContext(context);
vm.runInContext(`${source.slice(descriptorStart, descriptorEnd)}
globalThis.testDescriptors = descriptors;
const nullable = new Set(['latitude', 'longitude', 'altitude_ft']);`, context);

for (const group of ['output-fields', 'contributor-fields', 'operation-fields']) {
  for (const [key, , type, choices] of context.testDescriptors[group]) {
    const element = $(`setting-${key}`);
    if (type === 'checkbox') {
      context.config[key] = false;
      element.checked = false;
    } else if (type === 'number') {
      context.config[key] = 0;
      element.value = '0';
    } else {
      const firstChoice = choices[0];
      const value = Array.isArray(firstChoice) ? firstChoice[0] : firstChoice;
      context.config[key] = value;
      element.value = String(value);
    }
  }
}
context.config.contributor_port = 31005;
$('setting-contributor_port').value = '31005';
$('setting-contributor_enabled').checked = true;
$('setting-contributor_bind').value = '0.0.0.0';
vm.runInContext(`${source.slice(source.indexOf('async function action('), source.indexOf('function buildFields()'))}
${source.slice(saveStart, saveEnd)}
${source.slice(formStart, formEnd)}`, context);

const form = $('shared-output');
let prevented = false;
form.onsubmit({
  submitter: { id: 'advanced-save', disabled: false },
  preventDefault() { prevented = true; },
});

const statusContext = {
  $, document: { getElementById: $ },
  config: { contributor_port: 31005 },
  status: { contributor_stream: { state: 'listening', bind: '127.0.0.1', port: 31005, clients: 2 } },
};
vm.runInNewContext(source.slice(statusStart, statusEnd), statusContext);
statusContext.renderContributorStream();
assert.match($('contributor-status').textContent, /127\.0\.0\.1:31005/);
assert.match($('contributor-status').textContent, /2 TCP connections/);
assert.match($('contributor-status').textContent, /Check each provider account for recent uploads/);

statusContext.status = { contributor_stream: {
  state: 'error', bind: '0.0.0.0', port: 31005, clients: 0,
  message: 'Could not open feeder output: port already in use.'
} };
statusContext.renderContributorStream();
assert.equal($('contributor-status').textContent, 'Could not open feeder output: port already in use.');
assert.equal(prevented, true);

async function checkMarineDrafts() {
  const nodes = new Map();
  const makeNode = id => ({
    id, children: [], value: '', checked: false,
    setAttribute(name, value) { this[name] = value; },
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
    insertBefore() {}, closest() { return this; }, focus() {},
    click() { this.onclick(); },
  });
  const byId = id => {
    if (!nodes.has(id)) nodes.set(id, makeNode(id));
    return nodes.get(id);
  };
  const controls = {
    byId, document: {createElement: makeNode, querySelector: byId},
    MutationObserver: class { observe() {} },
  };
  const start = workspace.indexOf('function tabs(');
  const end = workspace.indexOf('let loadAlerts', start);
  assert.ok(start >= 0 && end > start);
  vm.runInNewContext(workspace.slice(start, end), controls);
  const stored = {partners: {AISHub: 'First', VesselFinder: 'Second'}, destinations: {}, counts: {}, revision: 0};
  const writes = [];
  const choose = controls.connections(async (route, changes) => {
    if (route === 'marine') return {profiles: []};
    assert.equal(route, 'marine/settings');
    if (changes) {
      writes.push(changes);
      stored.destinations = changes.destinations;
    }
    return stored;
  }, {}, () => {});
  choose(5);
  await new Promise(resolve => setImmediate(resolve));
  const [hub, other] = byId('partner-tabs').children;
  const host = byId('marine-host'), enabled = byId('marine-enabled');
  host.value = 'first.example.test';
  enabled.checked = true;
  hub.click();
  assert.equal(host.value, 'first.example.test');
  assert.equal(enabled.checked, true);
  other.click();
  assert.equal(host.value, '');
  assert.equal(enabled.checked, false);
  host.value = 'second.example.test';
  other.onkeydown({key: 'End', preventDefault() {}});
  assert.equal(host.value, 'second.example.test');
  hub.click();
  assert.equal(host.value, 'first.example.test');
  host.value = '';
  enabled.checked = false;
  hub.onkeydown({key: 'Home', preventDefault() {}});
  assert.equal(host.value, '');
  assert.equal(enabled.checked, false);
  assert.equal(writes.length, 0);
  other.click();
  byId('marine-form').onsubmit({preventDefault() {}});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(writes.length, 1);
  assert.deepEqual(Object.keys(writes[0].destinations), ['VesselFinder']);
  assert.equal(host.value, 'second.example.test');
}

(async () => {
  await checkMarineDrafts();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], 'settings');
  const settings = calls[0][1].settings;
  assert.equal(settings.contributor_enabled, true);
  assert.equal(settings.contributor_bind, '0.0.0.0');
  assert.equal(settings.contributor_port, 31005);
  assert.equal(settings.feed_enabled, false, 'provider feeder setting stays independent of Flightradar24');
  console.log('Contributor settings save and connection/error status interactions passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });

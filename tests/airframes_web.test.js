'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const AirframesViews = require('../src/frw/web/airframes.js');

const profile = AirframesViews.normalizeProfile({
  id: 'radio-0001', name: 'Receiver 2', protocol: 'ais', source: 'decoder',
  decoder_id: 'xng', device_key: `rtl:${'c'.repeat(64)}`, device_index: 'serial:RTL123', channels: [162000000, 162025000],
  enabled: true, share: true, unknown: 'discarded',
});
assert.equal(profile.device_index, 'serial:RTL123', 'serial selectors survive normalization');
assert.equal(profile.device_key, `rtl:${'c'.repeat(64)}`, 'stable RTL keys stay separate from the optional serial/index');
assert.deepEqual(profile.channels, [162000000, 162025000]);
assert.equal(profile.share, true);
assert.equal(Object.hasOwn(profile, 'unknown'), false, 'unknown profile fields are not retained');
const serialProfile = AirframesViews.normalizeProfile({source: 'serial', serial_port: 'COM12', baud_rate: 9600});
assert.equal(serialProfile.serial_port, 'COM12');
assert.equal(serialProfile.baud_rate, 9600);
assert.equal(AirframesViews.normalizeProfile({source: 'tcp-listen'}).source, 'tcp-listen');

const summary = AirframesViews.messageSummary({
  protocol: 'ais', mmsi: '123456789', name: '<ship>', latitude: -35.1,
  longitude: 138.5, track: 192, payload: '<script>alert(1)</script>', api_key: 'secret',
});
assert.equal(summary.name, '<ship>');
assert.equal(summary.track, 192);
assert.equal(Object.hasOwn(summary, 'payload'), false);
assert.equal(Object.hasOwn(summary, 'api_key'), false);
const acars = AirframesViews.messageSummary({protocol: 'acars', text: 'Decoded message', flight_number: 'AB123', route: 'ADL-MEL', api_key: 'hidden'});
assert.equal(acars.text, 'Decoded message');
assert.equal(acars.flight_number, 'AB123');
assert.equal(acars.route, 'ADL-MEL');
assert.equal(Object.hasOwn(acars, 'api_key'), false);
const browserWindow = {crypto: {}};
vm.runInNewContext(fs.readFileSync('src/frw/web/airframes.js', 'utf8'), {window: browserWindow, console, Date, Math, Set, Number, String, Array, Object, TypeError});
assert.equal(typeof browserWindow.AirframesViews?.mount, 'function', 'UMD factory receives window in browsers without a Node global');
assert.match(AirframesViews.formatTime(0), /\d/);

const airframes = fs.readFileSync('src/frw/web/airframes.js', 'utf8');
const catalog = fs.readFileSync('src/frw/web/airframes-catalog.js', 'utf8');
const details = fs.readFileSync('src/frw/web/details.js', 'utf8');
const app = fs.readFileSync('src/frw/web/app.js', 'utf8');
const html = fs.readFileSync('src/frw/web/index.html', 'utf8');
assert.match(html, /airframes-catalog\.js/);
assert.match(html, /airframes\.js/);
assert.match(html, /airframes\.css/);
assert.match(html, /data-page="airframes"/);
assert.match(airframes, /AirframesCatalogViews\.mount/);
assert.match(catalog, /airframes\/catalog/);
assert.match(catalog, /airframes\/query/);
assert.match(catalog, /Data provided by Airframes\.io and its community of feeders/);
assert.match(airframes, /Public aircraft information can be looked up without a key/);
assert.match(airframes, /Optional Airframes API key/);
assert.doesNotMatch(airframes, /Enter the API key before saving/);
assert.match(catalog, /Public catalogue queries are available without a key/);
assert.match(airframes, /keyInput\.type = 'password'/);
assert.match(airframes, /keyInput\.value = ''/);
assert.match(airframes, /result\.stable_key_supported === true/);
assert.match(airframes, /airframes\/serial-ports/);
assert.match(airframes, /device_key: transport === 'decoder'/);
assert.match(details, /AbortController/);
assert.match(details, /if\(userInitiated\)requestAirframesOnSelection\(row\)/);
assert.match(details, /flight_number','Flight number/);
assert.match(details, /departure_time_kind/);
const airframesRender = details.slice(details.indexOf('  function renderAirframes(row){'), details.indexOf('  function sourceLabel(){'));
assert.doesNotMatch(airframesRender, /lookupAirframes\(|requestAirframesOnSelection\(/, 'status/render updates never start an Airframes lookup');
assert.match(app, /aircraft\/'\+icao\+'\/enrichment/);
assert.match(app, /airframesViews\.lookupEnabled/);
assert.match(app, /selectAircraft\(row\.icao,true,true\)/, 'table selection explicitly authorizes lookup');
assert.match(app, /FrwMap\.init\(icao=>selectAircraft\(icao,false,true\)\)/, 'map selection explicitly authorizes lookup');

class FakeElement {
  constructor(document, tag) {
    this.ownerDocument = document;
    this.tagName = tag;
    this.children = [];
    this.dataset = {};
    this.attributes = {};
    this.listeners = {};
    this.className = '';
    this.classList = {toggle() {}, add() {}, remove() {}};
    this.value = '';
    this.checked = false;
    this.hidden = false;
  }
  append(...nodes) { for (const node of nodes) { node.parentNode = this; this.children.push(node); } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); }
  setAttribute(key, value) { this.attributes[key] = value; }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(node => node !== this); }
  querySelectorAll(selector) {
    const match = node => selector[0] === '.' ? node.className.split(/\s+/).includes(selector.slice(1)) :
      selector.startsWith('[data-') ? Object.hasOwn(node.dataset, selector.slice(1, -1).split('=')[0].replace(/^data-/, '').replace(/-([a-z])/g, (_, c) => c.toUpperCase())) :
      node.tagName.toLowerCase() === selector.toLowerCase();
    const found = [];
    const visit = node => { for (const child of node.children) { if (match(child)) found.push(child); visit(child); } };
    visit(this);
    return found;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  dispatch(type, event = {}) { for (const handler of this.listeners[type] || []) handler(event); }
}
class FakeDocument {
  createElement(tag) { return new FakeElement(this, tag); }
  createTextNode(text) { const node = new FakeElement(this, '#text'); node.textContent = text; return node; }
  getElementById(id) {
    const visit = node => { if (node.id === id) return node; for (const child of node.children) { const found = visit(child); if (found) return found; } return null; };
    return visit(this.root);
  }
  querySelector(selector) { return this.root.querySelector(selector); }
  querySelectorAll(selector) { return this.root.querySelectorAll(selector); }
}
const doc = new FakeDocument();
const root = new FakeElement(doc, 'main'); doc.root = root;
const saved = [];
const apiCalls = [];
let storedProfiles = [];
globalThis.AirframesCatalogViews = require('../src/frw/web/airframes-catalog.js');
const catalogRecord = {id: 'xng', decoder_id: 'xng', label: 'Airframes xng · ACARS', protocol: 'acars',
  source: 'decoder', enabled: true, output: 'json', preset: {label: 'ACARS common', region: 'Global',
    guidance: 'Use a suitable aviation-band antenna.', frequency_hz: 131650000,
    channels_hz: [131550000, 131725000], sample_rate: 2400000}};
const view = AirframesViews.mount(root, {api: async (path, body) => {
  apiCalls.push([path, body]);
  if (path === 'airframes/catalog') return {catalog: {operations: [{key: 'aircraft.public', title: 'Public aircraft lookup', category: 'Aircraft', parameters: []}]}};
  if (path === 'airframes/query') return {state: 'ok', data: {icao: 'ABC123'}};
  if (path === 'airframes/serial-ports') return {serial_ports: [
    {device: 'COM12', description: 'USB Serial Device'},
  ]};
  if (path === 'airframes/devices') return {stable_key_supported: true, devices: [
    {index: 0, serial: 'DUPLICATE', device_key: `rtl:${'a'.repeat(64)}`, label: 'USB receiver 1'},
    {index: 1, serial: 'DUPLICATE', device_key: `rtl:${'b'.repeat(64)}`, label: 'USB receiver 2'},
  ]};
  if (path === 'airframes/status') return {status: {running: true, profiles: [], messages: [
    {protocol: 'ais', mmsi: '123456789', name: 'Test vessel', latitude: -35.1, longitude: 138.5, track: 192},
    {protocol: 'acars', received_at: 10, text: 'Decoded flight text', flight_number: 'AB123', route: 'ADL-MEL', type: 'A320'},
    {protocol: 'sonde', received_at: 20, callsign: 'S1234567', decoder_data: {temp: -40, secret: 'omit'}},
    {protocol: 'ais', received_at: 30, mmsi: '987654321', vessel_name: 'Newest ship', speed_over_ground_knots: 12.5, course_over_ground_deg: 88},
  ]}, sharing: {state: 'connected', sent: 3, errors: 2, dropped: 1, queued: 4, last_error: 'network unavailable'}};
  if (path === 'airframes' && body) { saved.push(body); if (Array.isArray(body.profiles)) storedProfiles = body.profiles; return {profiles: storedProfiles, settings: {share_enabled: body.share_enabled ?? false, lookup_enabled: body.lookup_enabled ?? false, has_api_key: saved.some(change => typeof change.api_key === 'string' && change.api_key.length > 0)}}; }
  if (path === 'airframes') return {profiles: storedProfiles, catalog: [catalogRecord], settings: {share_enabled: false, lookup_enabled: false, has_api_key: false}, status: {profiles: [], messages: []}, sharing: {state: 'stopped'}};
  return {};
}});
const settle = () => new Promise(resolve => setImmediate(resolve));
const nestedText = node => [node.textContent || '', ...(node.children || []).map(nestedText)].join(' ');
(async () => {
  await settle();
  assert.ok(apiCalls.some(([path]) => path === 'airframes/serial-ports'));
  assert.equal(apiCalls.some(([path]) => path === 'airframes/devices'), false,
    'serial-port suggestions do not start an RTL-SDR inventory scan');
  assert.equal(doc.getElementById('airframes-api-key').value, '', 'stored account key is never filled back into the masked input');
  assert.match(doc.getElementById('airframes-key-state').textContent, /Public aircraft lookups.*available/);

  const optionalKeyForm = doc.querySelector('.airframes-key-form');
  optionalKeyForm.dispatch('submit', {preventDefault() {}});
  await settle();
  assert.equal(saved.some(change => Object.hasOwn(change, 'api_key')), false, 'empty optional key does not block keyless use or send a key update');

  const keyInput = doc.getElementById('airframes-api-key');
  keyInput.value = 'typed-read-only-key';
  const keyForm = doc.querySelector('.airframes-key-form');
  keyForm.dispatch('submit', {preventDefault() {}});
  await settle(); await settle();
  assert.ok(saved.some(change => change.api_key === 'typed-read-only-key'));
  assert.equal(keyInput.value, '', 'the entered key is cleared after storage');

  root.querySelectorAll('button').find(button => button.textContent === 'Scan USB serial ports').dispatch('click');
  await settle();
  assert.equal(apiCalls.at(-1)[0], 'airframes/serial-ports');
  root.querySelectorAll('button').find(button => button.textContent === 'Scan RTL-SDR devices').dispatch('click');
  await settle();
  const add = root.querySelectorAll('button').find(button => button.textContent === 'Add source');
  add.dispatch('click');
  const profileCard = root.querySelector('.airframes-profile');
  assert.equal(profileCard._airframesValues.frequency.value, '131650000', 'a new mode uses the installed decoder preset');
  assert.equal(profileCard._airframesValues.channels.value, '131550000, 131725000');
  profileCard._airframesValues.device.value = `rtl:${'a'.repeat(64)}`;
  const saveProfiles = root.querySelectorAll('button').find(button => button.textContent === 'Save radio sources');
  saveProfiles.dispatch('click');
  await settle(); await settle();
  const profileSave = saved.find(change => Array.isArray(change.profiles));
  assert.equal(profileSave.profiles[0].device_key, `rtl:${'a'.repeat(64)}`);
  assert.equal(profileSave.profiles[0].device_index, 0);
  assert.deepEqual(profileSave.profiles[0].channels, [131550000, 131725000]);

  const activeCard = root.querySelector('.airframes-profile');
  activeCard._airframesValues.source.value = 'serial';
  activeCard._airframesValues.source.dispatch('change');
  const serialCard = root.querySelector('.airframes-profile');
  assert.equal(serialCard.querySelector('datalist').children[0].value, 'COM12');
  serialCard._airframesValues.serialPort.value = 'COM12';
  serialCard._airframesValues.baudRate.value = '9600';
  root.querySelectorAll('button').find(button => button.textContent === 'Save radio sources').dispatch('click');
  await settle(); await settle();
  const serialSave = saved.filter(change => Array.isArray(change.profiles)).at(-1);
  assert.equal(serialSave.profiles[0].source, 'serial');
  assert.equal(serialSave.profiles[0].serial_port, 'COM12');
  assert.equal(serialSave.profiles[0].baud_rate, 9600);
  assert.equal(Object.hasOwn(serialSave.profiles[0], 'device_key'), true);
  assert.equal(serialCard._airframesValues.host.disabled, true);
  assert.equal(serialCard._airframesValues.serialPort.disabled, false);

  const currentSerialCard = root.querySelector('.airframes-profile');
  currentSerialCard._airframesValues.source.value = 'tcp-listen';
  currentSerialCard._airframesValues.source.dispatch('change');
  const listenerCard = root.querySelector('.airframes-profile');
  listenerCard._airframesValues.host.value = '127.0.0.1';
  listenerCard._airframesValues.port.value = '49010';
  assert.equal(listenerCard._airframesValues.host.disabled, false);
  assert.equal(listenerCard._airframesValues.port.disabled, false);
  root.querySelectorAll('button').find(button => button.textContent === 'Save radio sources').dispatch('click');
  await settle(); await settle();
  const listenerSave = saved.filter(change => Array.isArray(change.profiles)).at(-1);
  assert.equal(listenerSave.profiles[0].source, 'tcp-listen');
  assert.equal(listenerSave.profiles[0].host, '127.0.0.1');
  assert.equal(listenerSave.profiles[0].port, 49010);

  const share = doc.getElementById('airframes-share'); share.checked = true;
  share.dispatch('change'); await settle();
  assert.ok(saved.some(change => change.share_enabled === true));

  const lookup = doc.getElementById('airframes-lookup'); lookup.checked = true;
  lookup.dispatch('change'); await settle();
  assert.ok(saved.some(change => change.lookup_enabled === true), 'lookup can be explicitly enabled without a saved key');

  view.setActive(true); await settle(); await settle(); await settle();
  const catalogOperation = doc.getElementById('airframes-catalog-operation');
  if (catalogOperation) catalogOperation.value = 'aircraft.public';
  root.querySelector('.airframes-catalog-form')?.dispatch('submit', {preventDefault() {}});
  await settle(); await settle();
  view.setActive(false);
  assert.ok(apiCalls.some(([path]) => path === 'airframes/status'), 'active page refreshes source status');
  const messageTable = root.querySelector('.airframes-message-list');
  assert.ok(messageTable, 'recent decoder and vessel messages are displayed');
  assert.match(nestedText(messageTable), /123456789.*Test vessel|Test vessel.*123456789/);
  const activityText = nestedText(messageTable);
  assert.ok(activityText.indexOf('Newest ship') < activityText.indexOf('Decoded flight text'), 'newest activity appears first');
  assert.match(activityText, /AB123.*ADL-MEL|ADL-MEL.*AB123/);
  assert.match(activityText, /Sonde serial S1234567/);
  assert.match(root.querySelector('.airframes-upload-state').textContent, /3 sent.*2 errors.*1 dropped.*4 queued.*network unavailable/);
  assert.ok(apiCalls.some(([path]) => path === 'airframes/catalog'), 'catalogue loads while no API key is stored');
  assert.ok(apiCalls.some(([path, body]) => path === 'airframes/query' && body.operation === 'aircraft.public'), 'public catalogue query runs without a key');
  console.log('Airframes web form interaction, key handling, presets, stable USB selector, sharing toggle and status refresh passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });

console.log('Airframes profile normalization, message allowlist, catalog wiring, and selected-aircraft contracts passed.');

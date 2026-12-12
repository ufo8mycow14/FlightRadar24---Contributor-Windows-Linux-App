'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ApiData = require('../src/frw/web/api-data.js');

const browserContext = {document: {createElement: () => ({})}};
vm.runInNewContext(fs.readFileSync('src/frw/web/api-data.js', 'utf8'), browserContext);
assert.equal(typeof browserContext.ApiData.mount, 'function');
assert.deepEqual(ApiData.formatDetailField('actual_off', '2026-12-01T04:21:09Z'), {
  label: 'Actual runway departure', value: '2026-12-01 04:21:09 UTC',
});
assert.equal(ApiData.formatDetailField('first_position_time', '2026-12-01T04:21:09Z').value,
  '2026-12-01 04:21:09 UTC');
assert.equal(ApiData.formatDetailField('filed_altitude', 350).value,
  (35000).toLocaleString() + ' ft');
assert.equal(ApiData.formatDetailField('route_distance', 192).value, '192 statute mi');
assert.equal(ApiData.formatDetailField('filed_altitude_ft', 35000).value,
  (35000).toLocaleString() + ' ft');
assert.equal(ApiData.formatDetailField('route_distance_miles', 192).value, '192 statute mi');
assert.equal(ApiData.formatDetailField('arrival_delay', 0).value, '0 s');
assert.equal(ApiData.formatDetailField('diverted', false).value, 'No');
for (const field of ['last_movement', 'last_seen']) {
  assert.equal(ApiData.formatDetailField(field, 1700000000).value, '2023-11-14 22:13:20 UTC');
}

class Element {
  constructor(id = '') { this.id = id; this.value = ''; this.checked = false; this.disabled = false; this.hidden = false; this.children = []; this.handlers = {}; this.textContent = ''; this.classList = {toggle() {}}; }
  addEventListener(name, handler) { this.handlers[name] = handler; }
  setAttribute(name, value) { this[name] = value; }
  append(node) { this.children.push(node); }
  replaceChildren(...nodes) { this.children = nodes; }
}

const ids = [
  'api-data-positions-route', 'api-data-flights-route', 'opensky-gap', 'planefinder-gap', 'flightaware-gap',
  'api-data-notice', 'api-data-save', 'api-data-bounds', 'api-data-automatic', 'api-data-interval', 'api-data-flight-ident',
  'api-data-positions-refresh', 'api-data-flights-refresh', 'api-data-positions-rows', 'api-data-flights-rows',
  'api-data-positions-result-status', 'api-data-flights-result-status', 'api-data-positions-empty', 'api-data-flights-empty',
  'api-data-positions-source', 'api-data-flights-source', 'api-data-positions-source-label', 'api-data-flights-source-label',
  'api-data-opensky-id', 'api-data-opensky-secret', 'api-data-planefinder-key', 'api-data-flightaware-key',
];
for (const provider of ['opensky', 'planefinder', 'flightaware']) ids.push(
  `${provider === 'planefinder' ? 'api-data-planefinder' : provider}-enabled`, `${provider}-positions-enabled`, `${provider}-daily-limit`, `${provider}-monthly-limit`,
  `${provider}-usage`, `${provider === 'planefinder' ? 'api-data-planefinder' : provider}-status`, `${provider}-clear-credentials`,
);
ids.push('planefinder-flights-enabled', 'flightaware-flights-enabled');
const elements = new Map(ids.map(id => [id, new Element(id)]));
global.document = {createElement: tag => new Element(tag)};
const root = {
  querySelector(selector) { return elements.get(selector.slice(1)); },
  querySelectorAll() { return [elements.get('flightaware-positions-enabled'), elements.get('api-data-flight-ident')]; },
};

const sent = [];
const snapshot = {positions: null, flights: null};
let holdRefresh = false;
let finishRefresh = null;
let markRefreshStarted = null;
let refreshStarted = new Promise(resolve => { markRefreshStarted = resolve; });
const provider = () => ({enabled: false, positions: false, flights: false, daily_limit: 30, monthly_limit: 500, has_credentials: false, used_today: 0, used_month: 0, message: 'Quota exhausted. Retry in 300 seconds.', retry_at: 1700000300});
const settings = {bounds: '-34.8,-35.2,138.4,139', automatic: false, interval_seconds: 60, providers: {opensky: provider(), planefinder: provider(), flightaware: provider()}};
async function api(path, body) {
  if (body !== undefined) sent.push({path, body});
  if (path === 'api-data' && body) {
    settings.bounds = body.bounds ?? settings.bounds;
    settings.automatic = body.automatic ?? settings.automatic;
    settings.interval_seconds = body.interval_seconds ?? settings.interval_seconds;
    for (const [id, value] of Object.entries(body.providers || {})) {
      settings.providers[id] = {...settings.providers[id], ...value};
      delete settings.providers[id].credentials;
      if (value.credentials) settings.providers[id].has_credentials = Object.keys(value.credentials).length > 0;
    }
    return structuredClone(settings);
  }
  if (path === 'api-data') return structuredClone(settings);
  if (path === 'api-data/results') return snapshot;
  if (path === 'api-data/inspect') return {source: 'api-data', callsign: 'QF123'};
  if (path === 'api-data/refresh') {
    if (body.kind === 'positions') assert.equal(body.ident, '', 'position refresh must omit a previously typed flight identifier');
    if (holdRefresh) return new Promise(resolve => { markRefreshStarted(); finishRefresh = () => {
      snapshot[body.kind] = {kind: body.kind, provider: 'flightaware', message: 'Late response', received_at: 1700000001, rows: [{icao: '4CA124', callsign: 'LATE'}]};
      resolve(snapshot[body.kind]);
    }; });
    snapshot[body.kind] = {kind: body.kind, provider: 'flightaware', message: 'One result', received_at: 1700000000, rows: [{icao: '4CA123', callsign: '<script>unsafe</script>', latitude: -35, altitude: 32000, timestamp: 1700000000}]};
    return snapshot[body.kind];
  }
  return {providers: {opensky: provider(), planefinder: provider(), flightaware: provider()}};
}

let inspected;
const widget = ApiData.mount(root, {api, onInspect: detail => { inspected = detail; }});
widget.setActive(true);
widget.load().then(async () => {
  assert.equal(elements.get('api-data-bounds').value, '-34.8,-35.2,138.4,139');
  assert.match(elements.get('flightaware-status').textContent, /Retry in 300 seconds/);
  elements.get('opensky-enabled').checked = true;
  elements.get('opensky-positions-enabled').checked = true;
  elements.get('api-data-opensky-id').value = 'client-id';
  elements.get('api-data-opensky-secret').value = 'client-secret';
  await widget.save();
  assert.equal(settings.providers.opensky.enabled, true);
  const saved = sent.find(item => item.path === 'api-data');
  assert.deepEqual(saved.body.providers.opensky.credentials, {client_id: 'client-id', client_secret: 'client-secret'});
  assert.equal(saved.body.providers.planefinder.credentials, undefined);
  assert.equal(elements.get('api-data-opensky-secret').value, '');
  assert.equal(elements.get('api-data-opensky-id').value, '');
  assert.equal(elements.get('api-data-flightaware-key').value, '');
  assert.equal(elements.get('api-data-planefinder-key').value, '');
  assert.ok(ApiData.RESULT_FIELDS.some(([key]) => key === 'departure_time'));
  assert.ok(ApiData.RESULT_FIELDS.some(([key]) => key === 'arrival_time'));

  elements.get('api-data-flight-ident').value = 'QF123';
  elements.get('api-data-flight-ident').handlers.input();
  await widget.refresh('positions');
  assert.equal(sent.find(item => item.path === 'api-data/refresh').body.kind, 'positions');
  assert.equal(sent.find(item => item.path === 'api-data/refresh').body.ident, '');
  assert.equal(sent.filter(item => item.path === 'api-data').length, 1, 'typing a flight lookup must not save settings');
  assert.equal(elements.get('api-data-positions-rows').children[0].children[1].textContent, '<script>unsafe</script>');
  assert.equal(elements.get('api-data-positions-empty').hidden, true);
  assert.match(elements.get('api-data-positions-result-status').textContent, /flightaware.*One result/);
  assert.ok(ApiData.RESULT_FIELDS.some(([key]) => key === 'altitude'));

  const flight = {kind: 'flights', provider: 'flightaware', received_at: 1700000000,
    rows: [{row_id: 'specific-flight', callsign: 'QF123'}]};
  widget.renderRows({...snapshot, flights: flight});
  const inspect = elements.get('api-data-flights-rows').children[0].children[0].children[0];
  assert.equal(inspect.textContent, 'View details');
  assert.match(inspect['aria-label'], /QF123/);
  widget.renderRows({...snapshot, flights: flight});
  assert.equal(elements.get('api-data-flights-rows').children[0].children[0].children[0], inspect);
  await inspect.handlers.click();
  assert.deepEqual(sent.at(-1), {path: 'api-data/inspect', body: {kind: 'flights', provider: 'flightaware',
    received_at: 1700000000, index: 0, row_id: 'specific-flight'}});
  assert.deepEqual(inspected, {source: 'api-data', callsign: 'QF123'});
  const alternate = {...flight, provider: 'planefinder', rows: [{row_id: 'pf-flight', callsign: 'PFA123'}]};
  widget.renderRows({...snapshot, flights: flight, by_provider: {flights: {flightaware: flight, planefinder: alternate}}});
  const picker = elements.get('api-data-flights-source');
  assert.equal(picker.hidden, false);
  picker.value = 'planefinder';
  picker.handlers.change();
  const alternateButton = elements.get('api-data-flights-rows').children[0].children[0].children[0];
  await alternateButton.handlers.click();
  assert.equal(sent.at(-1).body.provider, 'planefinder');
  assert.equal(sent.at(-1).body.row_id, 'pf-flight');

  const existingCallsign = elements.get('api-data-positions-rows').children[0].children[1].textContent;
  holdRefresh = true;
  const pending = widget.refresh('positions');
  await refreshStarted;
  elements.get('flightaware-positions-enabled').handlers.change();
  widget.setActive(false);
  finishRefresh();
  await pending;
  assert.equal(elements.get('api-data-positions-rows').children[0].children[1].textContent, existingCallsign);
  const html = fs.readFileSync('src/frw/web/index.html', 'utf8');
  for (const kind of ['positions', 'flights']) {
    const section = html.match(new RegExp(`<tbody id="api-data-${kind}-rows"></tbody>`))[0];
    const before = html.slice(0, html.indexOf(section));
    const tableStart = before.lastIndexOf('<table>');
    const headers = before.slice(tableStart).match(/<th>/g) || [];
    assert.equal(headers.length, ApiData.RESULT_FIELDS.length, `${kind} table headers must align with rendered row fields`);
  }
  assert.match(ApiData.formatUtc(1700000000), /2023-11-14/);
}).catch(error => { console.error(error); process.exitCode = 1; });

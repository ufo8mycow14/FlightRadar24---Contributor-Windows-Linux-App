'use strict';

const assert = require('node:assert/strict');
const ReceiverViews = require('../src/frw/web/receiver-views.js');

assert.deepEqual(ReceiverViews.relativePosition(
  { latitude: 0, longitude: 0 }, { latitude: 0, longitude: 1 },
), { distance_nm: 60.04046073261873, bearing_deg: 90 });
assert.equal(ReceiverViews.projectPerspective({ distance_nm: 10, bearing_deg: 0 }, 5000,
  { width: 800, height: 440, rangeNm: 100, pitch: 0 }).y < 440 * 0.79, true);
assert.equal(ReceiverViews.projectPerspective({ distance_nm: 200, bearing_deg: 0 }, 5000,
  { rangeNm: 100 }), null);
assert.equal(ReceiverViews.isLiveReceiver({ state: 'receiving', input: 'rtl-sdr' }), true);
assert.equal(ReceiverViews.isLiveReceiver({ state: 'receiving', input: 'sbs-tcp' }), true);
assert.equal(ReceiverViews.isLiveReceiver({ state: 'receiving', input: 'iq-file' }), false);
assert.equal(ReceiverViews.isLiveReceiver({ state: 'stopped', input: 'rtl-sdr' }), false);
assert.equal(ReceiverViews.planeFinderDashboardUrl('localhost'), 'http://localhost:30053/');
assert.equal(ReceiverViews.planeFinderDashboardUrl('127.0.0.1'), 'http://127.0.0.1:30053/');
assert.equal(ReceiverViews.planeFinderDashboardUrl('2001:db8::1'), 'http://[2001:db8::1]:30053/');
assert.throws(() => ReceiverViews.planeFinderDashboardUrl('http://example.com'), /valid hostname|URL scheme/);
assert.throws(() => ReceiverViews.planeFinderDashboardUrl('host:9999'), /valid hostname/);
assert.deepEqual(ReceiverViews.receiverHealthItems({
  gps: { state: 'available', message: '3D fix' },
  power: { state: 'normal', value: '5.1 V' },
}), [
  ['GPS', '3D fix'], ['Receiver power', 'normal · 5.1 V'],
  ['GPS survey', 'Not reported by this receiver input.'],
]);

const minuteSamples = [
  { t: 1000, mode_s: 10, mode_ac: 0, aircraft: 2, input_bytes: 100 },
  { t: 1060, mode_s: 20, mode_ac: 0, aircraft: 0, input_bytes: null },
  { t: 1120, mode_s: null, mode_ac: null, aircraft: 1, input_bytes: null },
  { t: 1180, mode_s: 0, mode_ac: null, aircraft: 0, input_bytes: 0 },
  { t: 1600, mode_s: 7, mode_ac: 1, aircraft: 1, input_bytes: 50 },
];
assert.deepEqual(ReceiverViews.performanceSeries(minuteSamples, 'mode_s').map(segment =>
  segment.map(sample => sample.value)), [[10, 20], [0], [7]]);
assert.deepEqual(ReceiverViews.performanceSeries(minuteSamples, 'mode_ac').map(segment =>
  segment.map(sample => sample.value)), [[0, 0], [1]]);

function makeCanvas() {
  const calls = [];
  const context = new Proxy({
    clearRect() {}, fillRect() {}, beginPath() {}, moveTo() {}, lineTo() {}, stroke() {}, fillText() {},
    setTransform() {},
  }, { get(target, key) { return key in target ? target[key] : (...args) => calls.push([key, ...args]); },
    set(target, key, value) { target[key] = value; return true; } });
  const list = { items: [], replaceChildren(...items) { this.items = items; } };
  const container = {
    child: null,
    querySelector(selector) { return selector === 'ul' ? this.child : null; },
    replaceChildren(child) { this.child = child; },
  };
  const canvas = {
    width: 0, height: 0,
    ownerDocument: { createElement: () => ({ textContent: '', replaceChildren: list.replaceChildren.bind(list) }) },
    parentElement: { querySelector: () => container },
    getBoundingClientRect: () => ({ width: 600, height: 320 }),
    getContext: () => context,
  };
  return { canvas, container, list, calls };
}

const empty = makeCanvas();
assert.equal(ReceiverViews.drawPerformance(empty.canvas, { history_enabled: true, points: [] }), 0);
assert.deepEqual(empty.list.items.map(item => item.textContent), ['No receiver history has been recorded yet.']);

const disabled = makeCanvas();
ReceiverViews.drawPerformance(disabled.canvas, { history_enabled: false, points: [] });
assert.deepEqual(disabled.list.items.map(item => item.textContent), ['Turn on receiver history to build the 24-hour chart.']);

const populated = makeCanvas();
assert.equal(ReceiverViews.drawPerformance(populated.canvas, {
  bucket_seconds: 60,
  points: [
    { t: 1_700_000_000, mode_s: 20, mode_ac: 3, aircraft: 2, input_bytes: 120,
      df_counts: { 17: 10 } },
    { t: 1_700_000_060, mode_s: null, mode_ac: null, aircraft: 0, input_bytes: null },
  ],
}), 2);
assert.ok(populated.list.items.some(item => item.textContent.includes('DF17 10')));
assert.ok(populated.list.items.some(item => item.textContent.includes('not RF bandwidth')));
assert.ok(populated.list.items.some(item => item.textContent.includes('Mode S 20 (1 observed buckets)')));
assert.ok(populated.list.items.some(item => item.textContent.includes('Mode A/C 3 (1 observed buckets)')));
assert.ok(populated.list.items.some(item => item.textContent.includes('Mode S unavailable')));
assert.ok(populated.list.items.some(item => item.textContent.includes('Aircraft 0')));

async function checkReceiverTabs() {
  // Load without Node's global alias, as on the actual loopback web page.
  const vm = require('node:vm');
  const fs = require('node:fs');
  const browser = {window: {}};
  vm.runInNewContext(fs.readFileSync(require.resolve('../src/frw/web/receiver-views.js'), 'utf8'), browser);
  const widgets = new Map();
  const doc = {hidden: false, createElement: () => ({})};
  const root = {
    ownerDocument: doc,
    querySelector(selector) {
      if (!widgets.has(selector)) {
        const widget = selector.startsWith('[data-canvas') ? makeCanvas().canvas : {};
        Object.assign(widget, {addEventListener() {}, replaceChildren() {}});
        widgets.set(selector, widget);
      }
      return widgets.get(selector);
    },
    querySelectorAll() { return []; },
  };
  let calls = 0;
  const view = browser.window.ReceiverViews.mount(root, {
    fetchPerformance: async () => { calls++; return {points: []}; }
  });
  view.setActive(true);
  view.update({state: 'stopped', input: 'usb'}, {latitude: 0, longitude: 0});
  assert.match(root.querySelector('[data-status]').textContent, /Start live reception/);
  view.show('performance');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls, 1, 'recorded live history is available while the receiver is stopped');
  assert.equal(view.state.performance.points.length, 0);
  assert.match(root.querySelector('[data-live-rates]').textContent, /Mode S unavailable/);
  view.update({state: 'receiving', input: 'usb', quality: {
    message_rates: {mode_s: 7, mode_ac: 0, bytes: 240}, df_counts_60s: {DF17: 6}
  }}, {latitude: 0, longitude: 0});
  assert.match(root.querySelector('[data-live-rates]').textContent, /Mode S 7\/s/);
  assert.equal(calls, 1, 'status polling must not repeatedly fetch history');
}

checkReceiverTabs().then(() => console.log('receiver views tests passed')).catch(error => {
  console.error(error);
  process.exitCode = 1;
});

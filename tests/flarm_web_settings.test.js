'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('src/frw/web/app.js', 'utf8');
const html = fs.readFileSync('src/frw/web/index.html', 'utf8');
for (const id of ['flarm-card', 'flarm-device', 'flarm-device-help', 'flarm-scan',
  'flarm-enabled', 'flarm-save', 'flarm-status']) {
  assert.match(html, new RegExp(`id="${id}"`), `missing ${id}`);
}
assert.match(html, /channel centres from 917\.0 to 926\.2 MHz/);
assert.match(html, /stable USB device identity, including radios without a serial number/);

class Option {
  constructor(text, value) { this.text = text; this.value = String(value); this.dataset = {}; }
}
class Element {
  constructor(id) { this.id = id; this.disabled = false; this.checked = false; this.textContent = ''; this.dataset = {}; this.children = []; this._value = ''; }
  get options() { return this.children; }
  get selectedOptions() { return [this.children.find(option => option.value === this._value)].filter(Boolean); }
  get value() { return this._value; }
  set value(value) { this._value = String(value); }
  add(option) { this.children.push(option); }
  replaceChildren(...children) { this.children = children; this._value = children[0]?.value || ''; }
}

const elements = new Map();
const $ = id => { if (!elements.has(id)) elements.set(id, new Element(id)); return elements.get(id); };
const calls = [];
const inventory = { supported: true, scan_allowed: true, devices: [
  { index: '1', device_key: 'rtl:hash-b', serial: '', FriendlyName: 'Second tuner · 0bda:2838' },
  { index: '2', device_key: 'rtl:hash-b', serial: '', FriendlyName: 'Duplicate identity' },
] };
let flarmSettings = { enabled: false, supported: true, scan_allowed: true,
  device_key: '', device_serial: '', device_index: null, frequency_band_mhz: [917, 926.2] };
const context = {
  $, Option, config: { receiver: 'usb', device: '0' }, flarmSettings, flarmDirty: false,
  showNotice: message => { context.notice = message; },
  api: async (path, data) => {
    calls.push([path, data]);
    if (path === 'flarm/devices') return inventory;
    if (path === 'flarm' && data) return { ...flarmSettings, ...data, supported: true, scan_allowed: true };
    throw new Error(`unexpected endpoint ${path}`);
  },
};
const start = source.indexOf('function flarmSerial(');
const end = source.indexOf('async function save(groups)', start);
assert(start >= 0 && end > start, 'FLARM settings functions are present');
vm.runInNewContext(source.slice(start, end), context);

(async () => {
  await context.scanFlarmDevices();
  assert.deepEqual($('flarm-device').options.map(option => option.value), ['', 'rtl:hash-b'],
    'scan keeps one stable identity even when enumeration duplicates it');
  $('flarm-device').value = 'rtl:hash-b';
  $('flarm-enabled').checked = true;
  await context.saveFlarm();
  const save = calls.find(([path]) => path === 'flarm');
  assert.deepEqual(JSON.parse(JSON.stringify(save[1])), {
    enabled: true, device_key: 'rtl:hash-b', device_serial: '', device_index: '1',
  });
  assert.equal(context.notice, 'Secondary FLARM receiver settings saved.');

  context.flarmSettings = { enabled: false, supported: true, scan_allowed: true,
    device_key: '', device_serial: 'LEGACY-SERIAL', device_index: '2' };
  inventory.devices = [{ index: '5', device_key: 'rtl:legacy', serial: 'LEGACY-SERIAL',
    FriendlyName: 'Legacy selection · 0bda:2838' }];
  await context.scanFlarmDevices();
  assert.equal($('flarm-device').value, 'rtl:legacy', 'old serial-only saved identity follows the current device key and index');
  $('flarm-enabled').checked = true;
  await context.saveFlarm();
  const migratedSave = calls.filter(([path]) => path === 'flarm').at(-1);
  assert.deepEqual(JSON.parse(JSON.stringify(migratedSave[1])), {
    enabled: true, device_key: 'rtl:legacy', device_serial: 'LEGACY-SERIAL', device_index: '5',
  }, 'legacy saved serial is migrated to a current stable key');
  inventory.devices = [{ index: '6', serial: 'OLDER-INVENTORY', FriendlyName: 'Older inventory' }];
  context.flarmSettings = { enabled: false, supported: true, scan_allowed: true,
    device_key: '', device_serial: '', device_index: null };
  await context.scanFlarmDevices();
  $('flarm-device').value = 'OLDER-INVENTORY';
  $('flarm-enabled').checked = true;
  await context.saveFlarm();
  const legacySave = calls.filter(([path]) => path === 'flarm').at(-1);
  assert.deepEqual(JSON.parse(JSON.stringify(legacySave[1])), {
    enabled: true, device_key: '', device_serial: 'OLDER-INVENTORY', device_index: '6',
  }, 'serial-only older inventory remains usable without inventing a device key');

  context.flarmSettings = { enabled: false, supported: false, scan_allowed: false,
    support_message: 'FLARM is unavailable on this platform.' };
  context.renderFlarm(context.flarmSettings);
  assert.equal($('flarm-scan').disabled, true);
  assert.equal($('flarm-enabled').disabled, true);
  await assert.rejects(context.scanFlarmDevices(), /unavailable on this platform/);
  console.log('FLARM web settings checks passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });

'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('src/frw/web/app.js', 'utf8');
const html = fs.readFileSync('src/frw/web/index.html', 'utf8');
const handlerStart = source.indexOf("$('planefinder-register-form').onsubmit=");
const handlerEnd = source.indexOf("$('planefinder-share-code')", handlerStart);
const renderStart = source.indexOf('function renderPlaneFinder(');
const renderEnd = source.indexOf('async function loadPlaneFinder()', renderStart);
const copyStart = source.indexOf("$('planefinder-copy-code').onclick=");
const copyEnd = source.indexOf("$('planefinder-support-form')", copyStart);
const saveStart = source.indexOf('async function savePlaneFinder(codeOnly)');
const saveEnd = source.indexOf("$('planefinder-save-code').onclick=", saveStart);
const loadSettingsStart = source.indexOf('async function loadPlaneFinder()');
const loadSettingsEnd = source.indexOf('function flarmSerial(', loadSettingsStart);
const pollStart = source.indexOf('async function poll()');
const pollEnd = source.indexOf('async function refreshAcars()', pollStart);
assert(handlerStart >= 0 && handlerEnd > handlerStart);
assert(renderStart >= 0 && renderEnd > renderStart);
assert(copyStart >= 0 && copyEnd > copyStart);
assert(saveStart >= 0 && saveEnd > saveStart);
assert(loadSettingsStart >= 0 && loadSettingsEnd > loadSettingsStart);
assert(pollStart >= 0 && pollEnd > pollStart);

for (const id of [
  'planefinder-register-email', 'planefinder-created-code',
  'planefinder-copy-code', 'planefinder-support-form', 'planefinder-mlat-status',
]) assert.match(html, new RegExp(`id="${id}"`));
assert.match(html, /sends this email address and saved antenna coordinates over HTTPS/);
assert.match(html, /Sharing stays off until you enable it/);
assert.match(html, /<form id="planefinder-form">[\s\S]*<button id="planefinder-save-code" type="button"/);
assert.match(html, /<button id="planefinder-save" type="submit"/);
const documentIds = [...html.matchAll(/\bid="([^"]+)"/g)].map(match => match[1]);
const repeatedIds = documentIds.filter((id, index) => documentIds.indexOf(id) !== index);
assert.deepEqual(repeatedIds, [], 'every HTML id is unique across the full document');
assert.match(html, /id="planefinder-enabled"/);
assert.match(html, /id="api-data-planefinder-enabled"/);
assert.match(html, /id="planefinder-status"/);
assert.match(html, /id="api-data-planefinder-status"/);

const elements = new Map();
const $ = id => {
  if (!elements.has(id)) elements.set(id, {
    id, disabled: false, hidden: false, checked: false, value: '', textContent: '', href: '',
    checkValidity: () => true,
  });
  return elements.get(id);
};
const calls = [];
let apiImpl;
let clipboardValue = '';
const context = {
  $, document: { getElementById: $ }, navigator: { clipboard: { writeText: async value => { clipboardValue = value; } } },
  planefinderSettings: { has_share_code: false }, planefinderDirty: false,
  planefinderRegistering: false, statusPollError: null,
  receiverLocation: () => '−34.90000, 138.60000',
  loadPlaneFinder: async () => { context.planefinderSettings = { has_share_code: true, enabled: false }; },
  api: (...args) => { calls.push(args); return apiImpl(...args); },
  renderPlaneFinder: () => {},
  showNotice: message => { $('error').textContent = message; },
};
const handler = source.slice(handlerStart, handlerEnd);
vm.runInNewContext(`let planefinderSettings = {has_share_code:false}; let planefinderDirty=false; let planefinderRegistering=false; let planefinderRegistrationUncertain=false; let planefinderRevision=0; let planefinderSaving=false; let statusPollError=null; let status=null;
${source.slice(source.indexOf('async function action('), source.indexOf('function buildFields()'))}
${handler}`, context);
vm.runInNewContext(source.slice(copyStart, copyEnd), context);

const form = $('planefinder-register-form');
$('planefinder-register-email').value = 'receiver@example.com';
let prevented = false;
const submit = () => form.onsubmit({ submitter: $('planefinder-register'), preventDefault() { prevented = true; } });
const tick = () => new Promise(resolve => setTimeout(resolve, 0));

(async () => {
  const pollElements = new Map();
  const poll$ = id => {
    if (!pollElements.has(id)) pollElements.set(id, { hidden: false, textContent: '', disabled: false, value: '' });
    return pollElements.get(id);
  };
  let polledStatus;
  const pollContext = {
    $: poll$, document: {getElementById: poll$}, stopped: false, status: null,
    statusPollError: null, planefinderRevision: 0, page: 'map', config: {},
    api: async path => path === 'status' ? polledStatus : [],
    mergePlaneFinderStatus: value => value,
    renderStatus: () => {}, refreshAcars: async () => {},
    AircraftDetails: {refresh: async () => {}, connectionError: () => {}},
    showNotice: () => {}, setTimeout: () => 0,
  };
  vm.runInNewContext(source.slice(pollStart, pollEnd), pollContext);
  polledStatus = {planefinder: {enabled: true, state: 'checking_station', error_cause: 'checking_station',
    message: 'Plane Finder denied the upload (HTTP 403). Uploads paused. The saved station code will be checked in 300 seconds.'}};
  await pollContext.poll();
  assert.equal(poll$('planefinder-delivery-warning').hidden, false);
  assert.match(poll$('planefinder-delivery-warning').textContent, /HTTP 403/);
  assert.match(poll$('planefinder-delivery-warning').textContent, /saved station code will be checked/);

  polledStatus = {planefinder: {enabled: true, state: 'rejected', error_cause: 'credentials_rejected',
    message: 'Plane Finder denied the upload (HTTP 403). The saved station code could not be confirmed. Save Plane Finder settings to retry.'}};
  await pollContext.poll();
  assert.equal(poll$('planefinder-delivery-warning').hidden, false);
  assert.match(poll$('planefinder-delivery-warning').textContent, /could not be confirmed/);

  polledStatus = {planefinder: {enabled: true, state: 'connected', error_cause: null,
    message: 'Sent 1 receiver observation; received 0 aircraft details.'}};
  await pollContext.poll();
  assert.equal(poll$('planefinder-delivery-warning').hidden, true);
  assert.equal(poll$('planefinder-delivery-warning').textContent, '');

  let finish;
  apiImpl = () => new Promise(resolve => { finish = resolve; });
  submit();
  submit();
  await tick();
  assert.equal(calls.length, 1, 'duplicate activation sends one create request');
  assert.equal(calls[0][0], 'planefinder/register-code');
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0][1])), { email: 'receiver@example.com' });
  assert.equal(prevented, true);
  finish({ state: 'stopped', has_share_code: true });
  await tick(); await tick();
  assert.equal($('planefinder-created-code').hidden, false);
  assert.match($('planefinder-register-status').textContent, /Sharing remains off/);

  calls.length = 0;
  apiImpl = () => Promise.resolve({ share_code: 'temporary-test-code' });
  $('planefinder-copy-code').onclick();
  await tick(); await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(calls[0])), ['planefinder/copy-code', {}]);
  assert.equal(clipboardValue, 'temporary-test-code');
  assert.equal($('planefinder-copy-status').textContent, 'Saved receiver code copied to the clipboard.');

  const staleElements = new Map();
  const stale$ = id => {
    if (!staleElements.has(id)) staleElements.set(id, { checked: false, disabled: false, value: '', textContent: '', hidden: false });
    return staleElements.get(id);
  };
  stale$('planefinder-enabled').checked = true;
  stale$('planefinder-metadata').checked = true;
  stale$('planefinder-share-code').value = '';
  const staleContext = {
    $: stale$, document: { getElementById: stale$ }, config: { latitude: -34.9, longitude: 138.6 },
    status: null, planefinderSettings: { has_share_code: false, enabled: false, receive_metadata: false },
    planefinderDirty: true, planefinderRegistering: false, planefinderRegistrationUncertain: false, planefinderSaving: false,
    receiverLocation: () => '−34.90000, 138.60000',
  };
  vm.runInNewContext(source.slice(renderStart, renderEnd), staleContext);
  staleContext.renderPlaneFinder({ has_share_code: true, state: 'stopped',
    mlat_status: 'unsupported_receiver', mlat_message: 'Sender lacks MLAT timing.' });
  assert.match(stale$('planefinder-code-status').textContent, /No Plane Finder share code/);
  assert.equal(stale$('planefinder-mlat-status').textContent,
    'Plane Finder MLAT (unsupported_receiver): Sender lacks MLAT timing.');
  assert.equal(stale$('planefinder-enabled').checked, true, 'status polling preserves unsaved sharing edits');
  assert.equal(stale$('planefinder-metadata').checked, true, 'status polling preserves unsaved metadata edits');

  const saveElements = new Map();
  const save$ = id => {
    if (!saveElements.has(id)) saveElements.set(id, {
      id, disabled: false, hidden: false, checked: false, value: '', textContent: '',
      href: '', handlers: {}, addEventListener(name, callback) { this.handlers[name] = callback; },
    });
    return saveElements.get(id);
  };
  const saveCalls = [];
  let stored = {has_share_code: false, enabled: false, receive_metadata: false};
  let rejectConfirmation = false;
  const saveContext = {
    $: save$, document: {getElementById: save$}, config: {latitude: -34.9, longitude: 138.6},
    receiverLocation: () => '−34.90000, 138.60000', status: null,
    api: async (path, payload) => {
      saveCalls.push([path, payload]);
      if (path === 'planefinder') {
        if (payload === undefined) return {...stored};
        if (rejectConfirmation) return {has_share_code: false, enabled: false, receive_metadata: false};
        if ('share_code' in payload) stored = {...stored, has_share_code: true};
        if ('enabled' in payload) stored.enabled = payload.enabled;
        if ('receive_metadata' in payload) stored.receive_metadata = payload.receive_metadata;
        return {...stored};
      }
      if (path === 'planefinder/disconnect') return {has_share_code: false, enabled: false};
      return {...stored};
    },
    showNotice: message => { save$('notice').textContent = message; },
  };
  vm.runInNewContext(`
    let planefinderSettings = {has_share_code:false, enabled:false, receive_metadata:false};
    let planefinderDirty = true;
    let planefinderRegistering = false;
    let planefinderRegistrationUncertain = false;
    let planefinderSaving = false;
    let planefinderRevision = 0;
    let status = null;
    async function action(fn) { try { return await fn(); } catch (error) { showNotice(error.message, true); } }
    function receiverLocation() { return '−34.90000, 138.60000'; }
    ${source.slice(renderStart, renderEnd)}
    ${source.slice(saveStart, saveEnd)}
    ${source.slice(loadSettingsStart, loadSettingsEnd)}
    ${source.slice(source.indexOf("$('planefinder-share-code').addEventListener('input'"), source.indexOf("$('planefinder-disconnect').onclick="))}
  `, saveContext);

  save$('planefinder-share-code').value = 'SYNTHETIC-CODE';
  save$('planefinder-enabled').checked = true;
  save$('planefinder-metadata').checked = true;
  save$('planefinder-save-code').onclick();
  await tick(); await tick();
  assert.deepEqual(JSON.parse(JSON.stringify(saveCalls[0])), ['planefinder', {share_code: 'SYNTHETIC-CODE'}],
    'code-only save sends the code without changing sharing options');
  assert.equal(save$('planefinder-share-code').value, '', 'confirmed code save clears the submitted secret');
  assert.equal(save$('planefinder-enabled').checked, true, 'code-only save keeps the unsaved sharing toggle');
  assert.equal(save$('planefinder-metadata').checked, true, 'code-only save keeps the unsaved metadata toggle');
  assert.equal(vm.runInNewContext('planefinderDirty', saveContext), true);

  await vm.runInNewContext('loadPlaneFinder()', saveContext);
  assert.equal(saveCalls.at(-1)[0], 'planefinder', 'settings refresh reads the saved code state');
  assert.equal(save$('planefinder-enabled').checked, true, 'refresh keeps the unsaved sharing toggle');
  assert.equal(save$('planefinder-metadata').checked, true, 'refresh keeps the unsaved metadata toggle');

  save$('planefinder-form').onsubmit({preventDefault() {}});
  await tick(); await tick();
  const normalSave = saveCalls.at(-1);
  assert.deepEqual(JSON.parse(JSON.stringify(normalSave)), ['planefinder', {enabled: true, receive_metadata: true}],
    'normal form save applies the sharing options after the code-only save');
  assert.equal(stored.has_share_code, true);
  assert.equal(stored.enabled, true);
  assert.equal(stored.receive_metadata, true);
  assert.equal(vm.runInNewContext('planefinderDirty', saveContext), false);

  save$('planefinder-share-code').value = 'UNCONFIRMED-DRAFT';
  save$('planefinder-enabled').checked = false;
  vm.runInNewContext('planefinderDirty = true', saveContext);
  rejectConfirmation = true;
  save$('planefinder-form').onsubmit({preventDefault() {}});
  await tick(); await tick();
  assert.equal(save$('planefinder-share-code').value, 'UNCONFIRMED-DRAFT',
    'a server response that does not confirm storage retains the draft for retry');
  assert.equal(vm.runInNewContext('planefinderDirty', saveContext), true,
    'a failed save retains the unsaved settings state');
  console.log('Plane Finder self-service registration, settings state, and main-screen delivery-warning checks passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });

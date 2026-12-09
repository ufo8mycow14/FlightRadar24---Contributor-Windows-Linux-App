'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('src/frw/web/details.js', 'utf8');
const start = source.indexOf('  function renderPlaneFinder(row){');
const end = source.indexOf('  function drawHistory(){', start);
assert(start >= 0 && end > start, 'Plane Finder photo handlers are present');

class Node {
  constructor(tag = 'div') { this.tagName = tag; this.children = []; this.hidden = false; this.disabled = false; this.textContent = ''; this.attributes = {}; this.classList = { toggle() {} }; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(name, callback) { this['on' + name] = callback; }
}
const photoButton = new Node('button');
const photoStatus = new Node('p');
const photoList = new Node();
const pageLink = new Node('a');
const section = new Node('details');
const age = new Node('p');
const registrationRow = new Node();
const context = {
  URL,
  Date,
  ageText: age => `${Math.floor(age)}s ago`,
  document: { createElement: tag => new Node(tag), createTextNode: text => ({ textContent: text }) },
  element: tag => new Node(tag),
  textNode: text => ({ textContent: text }),
  planeFinderSection: section,
  planeFinderRows: new Map([['registration', { row: registrationRow, value: new Node('dd') }]]),
  planeFinderAge: age,
  planeFinderPhotoButton: photoButton,
  planeFinderPhotoStatus: photoStatus,
  planeFinderPhotoList: photoList,
  planeFinderPageLink: pageLink,
  photoRequest: null,
  photoResult: null,
  photoError: '',
  photoAttemptedTarget: null,
  airframesResult: null,
  renderedPhotoRequest: undefined,
  renderedPhotoResult: undefined,
  renderedPhotoError: undefined,
  planeFinderRegistration: null,
  selected: '',
  selectionIdentity: null,
  input: 'beast-tcp',
  snapshot: null,
  flarmTrack: null,
  connectionFailed: false,
  generation: 1,
  lost: false,
  lookupPhotos: null,
  freshPlaneFinderMetadata: metadata => Number.isFinite(metadata.received_at) && Date.now() / 1000 - metadata.received_at < 21600,
  validRegistration: value => typeof value === 'string' && /^[A-Z0-9-]{1,16}$/.test(value.toUpperCase()) ? value.toUpperCase() : '',
  clearPlaneFinderPhoto: function() {
    this.photoRequest = null; this.photoResult = null; this.photoError = ''; this.planeFinderRegistration = null; this.photoAttemptedTarget = null;
    photoList.replaceChildren(); photoStatus.textContent = '';
  },
};
// Functions run in a shared lexical environment, as they do inside AircraftDetails.
vm.runInNewContext(`
  function clearPlaneFinderPhoto(){ photoRequest=null;photoResult=null;photoError='';planeFinderRegistration=null;photoAttemptedTarget=null;planeFinderPhotoButton.disabled=false;planeFinderPhotoList.replaceChildren();planeFinderPhotoStatus.textContent=''; }
  function encounterChanged(identity,row){ if(!identity||!row)return false; const callsign=String(row.callsign||'').toUpperCase(); if(identity.callsign&&callsign&&identity.callsign!==callsign)return true; return Number.isFinite(identity.firstSeen)&&Number.isFinite(row.first_seen)&&identity.firstSeen!==row.first_seen; }
  ${source.slice(start, end)}
  globalThis.handlers={renderPlaneFinder,requestPlaneFinderPhoto,renderPlaneFinderPhotos,getState:()=>({photoRequest,photoResult,photoError,planeFinderRegistration,photoAttemptedTarget})};
`, context);

const tick = () => new Promise(resolve => setImmediate(resolve));
const row = (icao = 'A00010', registration = 'VH-OQA') => ({
  icao,
  planefinder: { registration, flight_number: 'TEST1', received_at: Date.now() / 1000, provider: 'Plane Finder' },
});

(async () => {
  let calls = [];
  let resolveLookup;
  context.lookupPhotos = (icao, registration) => {
    calls.push([icao, registration]);
    return new Promise(resolve => { resolveLookup = resolve; });
  };
  context.selected = 'A00010'; context.selectionIdentity = {icao:'A00010',callsign:'',firstSeen:null,explicit:true};
  context.handlers.renderPlaneFinder(row());
  assert.equal(calls.length, 1, 'selecting an aircraft automatically starts one photo lookup');
  assert.equal(photoButton.hidden, true, 'the extra retry control is hidden while photos load');
  assert.deepEqual(calls, [['A00010', 'VH-OQA']], 'only selected ICAO and displayed registration are sent');
  assert.match(photoStatus.textContent, /Looking/);

  resolveLookup({ state: 'ready', photos: [{
    title: '<img src=x>', image_data_url: 'data:image/png;base64,AAAA',
    photo_url: 'https://commons.wikimedia.org/wiki/File:plane.jpg',
    author: '<script>credit</script>', author_url: 'https://evil.example/credit',
    license_name: 'CC BY-SA', license_url: 'https://creativecommons.org/licenses/by-sa/4.0/',
    attribution: '<script>attribution</script>', source: 'Wikimedia Commons',
  }] });
  await tick();
  assert.equal(photoStatus.textContent, '1 public photo. Photographer credits and licence links are below each image.');
  assert.equal(photoList.children.length, 1);
  const figure = photoList.children[0];
  const image = figure.children[0].children[0];
  assert.equal(image.alt, '<img src=x>', 'untrusted title remains plain text');
  const caption = figure.children[1];
  assert.match(caption.children[0].textContent, /<script>attribution<\/script>/, 'untrusted credit is inserted only as text');
  const sourceLinks = caption.children.flatMap(child => child.children || []).filter(child => child.tagName === 'a');
  assert(sourceLinks.some(link => link.href === 'https://creativecommons.org/licenses/by-sa/4.0/'));
  assert(!sourceLinks.some(link => String(link.href).includes('evil.example')));
  assert.equal(photoButton.hidden, true, 'successful photos need no separate load action');
  context.handlers.renderPlaneFinder(row());
  assert.equal(calls.length, 1, 'status refresh does not repeat a completed lookup');

  context.handlers.renderPlaneFinder({ icao: 'A00010' });
  let resolveLateMetadataLookup;
  let lateMetadataCalls = 0;
  context.lookupPhotos = () => {
    lateMetadataCalls++;
    return new Promise(resolve => { resolveLateMetadataLookup = resolve; });
  };
  context.handlers.renderPlaneFinder(row());
  context.handlers.renderPlaneFinder(row());
  assert.equal(lateMetadataCalls, 1, 'registration arriving after selection starts one lookup');
  resolveLateMetadataLookup({ state: 'empty', photos: [] });
  await tick();

  context.lookupPhotos = async () => ({ state: 'empty', photos: [], message: 'No reuse-cleared photos.' });
  context.selected = 'A00011'; context.selectionIdentity = {icao:'A00011',callsign:'',firstSeen:null,explicit:true};
  context.generation++;
  context.handlers.renderPlaneFinder(row('A00011'));
  await tick();
  assert.match(photoStatus.textContent, /No public photos/);
  assert.equal(photoButton.hidden, false, 'empty results offer an explicit retry');

  context.lookupPhotos = async () => ({ state: 'error', photos: [], message: 'Commons is rate limited.' });
  context.handlers.requestPlaneFinderPhoto();
  await tick();
  assert.equal(photoStatus.textContent, 'Commons is rate limited.', 'service error state is surfaced');

  let oldResolve, newResolve, requestNumber = 0;
  context.lookupPhotos = () => new Promise(resolve => {
    if (++requestNumber === 1) oldResolve = resolve;
    else newResolve = resolve;
  });
  context.selected = 'A00010'; context.selectionIdentity = {icao:'A00010',callsign:'',firstSeen:null,explicit:true};
  context.generation++;
  context.handlers.renderPlaneFinder(row());
  context.selected = 'A00011'; context.selectionIdentity = {icao:'A00011',callsign:'',firstSeen:null,explicit:true};
  context.generation++;
  context.handlers.renderPlaneFinder(row('A00011', 'VH-NEW'));
  assert.equal(requestNumber, 2, 'new aircraft selection starts its own lookup');
  oldResolve({ state: 'ready', photos: [{ title: 'stale', photo_url: 'https://commons.wikimedia.org/x', image_data_url: 'data:image/png;base64,AAAA' }] });
  await tick();
  assert.equal(photoList.children.length, 0, 'late response from previous selection is discarded');
  newResolve({ state: 'empty', photos: [] });
  await tick();

  const raceResolvers = [];
  const raceTargets = [];
  context.lookupPhotos = (icao, registration) => {
    raceTargets.push(registration);
    return new Promise(resolve => raceResolvers.push(resolve));
  };
  context.selected = 'A00010'; context.selectionIdentity = {icao:'A00010',callsign:'',firstSeen:null,explicit:true};
  context.input = 'beast-tcp';
  context.generation++;
  context.handlers.renderPlaneFinder(row('A00010', 'VH-FIRST'));
  context.handlers.renderPlaneFinder(row('A00010', 'VH-SECOND'));
  context.handlers.renderPlaneFinder(row('A00010', 'VH-FIRST'));
  assert.deepEqual(raceTargets, ['VH-FIRST', 'VH-SECOND', 'VH-FIRST'],
    'same ICAO with A to B to A creates distinct requests');
  raceResolvers[0]({ state: 'ready', photos: [{ title: 'old A result',
    photo_url: 'https://commons.wikimedia.org/old-a', image_data_url: 'data:image/png;base64,AAAA' }] });
  await tick();
  assert.match(photoStatus.textContent, /Looking/,
    'an old A request cannot finish the latest A request');
  assert.equal(photoList.children.length, 0);
  raceResolvers[1]({ state: 'ready', photos: [{ title: 'old B result',
    photo_url: 'https://commons.wikimedia.org/old-b', image_data_url: 'data:image/png;base64,AAAA' }] });
  await tick();
  assert.equal(photoList.children.length, 0, 'the B response cannot replace the final A request');
  raceResolvers[2]({ state: 'ready', photos: [{ title: 'current A result',
    photo_url: 'https://commons.wikimedia.org/current-a', image_data_url: 'data:image/png;base64,AAAA' }] });
  await tick();
  context.handlers.renderPlaneFinder(row('A00010', 'VH-FIRST'));
  assert.equal(photoButton.hidden, true, 'cached success stays hidden as status refreshes');
  assert.equal(photoList.children[0].children[1].children[0].textContent,
    'Photo by Photographer · Licence');

  const blockedTargets = [];
  context.lookupPhotos = (icao, registration) => {
    blockedTargets.push(registration);
    return new Promise(() => {});
  };
  context.handlers.renderPlaneFinder({ icao: 'A00010' });
  context.handlers.renderPlaneFinder(row('A00010', 'VH-PENDING'));
  assert.deepEqual(blockedTargets, ['VH-PENDING']);
  context.input = 'iq-file';
  context.handlers.renderPlaneFinder(row('A00010', 'VH-PENDING'));
  assert.equal(context.handlers.getState().photoRequest, null);
  assert.equal(photoList.children.length, 0, 'playback clears an in-flight photo gallery');
  context.handlers.renderPlaneFinder(row('A00010', 'VH-PENDING'));
  assert.deepEqual(blockedTargets, ['VH-PENDING'], 'playback polls cannot start photo requests');
  context.input = 'beast-tcp';
  context.connectionFailed = true;
  context.handlers.renderPlaneFinder(row('A00010', 'VH-PENDING'));
  assert.deepEqual(blockedTargets, ['VH-PENDING'], 'disconnected state cannot start photo requests');
  context.connectionFailed = false;

  context.lookupPhotos = async () => ({ state: 'ready', photos: [] });
  context.input = 'practice';
  context.handlers.renderPlaneFinder(row('A00010', 'VH-PENDING'));
  assert.deepEqual(blockedTargets, ['VH-PENDING'], 'practice input cannot start photo requests');
  context.input = 'iq-file';
  context.input = 'iq-file';
  context.handlers.renderPlaneFinder(row('A00011', 'VH-NEW'));
  await tick();
  assert.equal(blockedTargets.length, 1, 'recorded playback cannot start a lookup');
  context.input = 'beast-tcp';
  context.lookupPhotos = async () => ({ state: 'ready', photos: [] });
  context.handlers.renderPlaneFinder({ icao: 'A00011', source: 'fr24-api', planefinder: row().planefinder });
  assert.equal(section.hidden, true, 'API-only/opted-out metadata hides Plane Finder photo UI');
  assert.equal(photoList.children.length, 0);

  console.log('Web aircraft selection auto-photo, response-state, retry, stale-selection, playback, and attribution checks passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });

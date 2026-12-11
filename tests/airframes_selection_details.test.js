'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Node {
  constructor(tag = 'div') {
    this.tagName = tag; this.children = []; this.parentNode = null; this.dataset = {}; this.attributes = {};
    this.hidden = false; this.disabled = false; this.open = false; this.textContent = ''; this.className = '';
    this.classList = {toggle() {}, add() {}, remove() {}};
  }
  append(...nodes) { for (const node of nodes) { node.parentNode = this; this.children.push(node); } }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(node => node !== this); this.parentNode = null; }
  prepend(...nodes) { for (let index = nodes.length - 1; index >= 0; index--) { const node = nodes[index]; node.parentNode = this; this.children.unshift(node); } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  insertBefore(node, before) { node.parentNode = this; const index = this.children.indexOf(before); this.children.splice(index < 0 ? this.children.length : index, 0, node); }
  addEventListener(name, callback) { this['on' + name] = callback; }
  setAttribute(name, value) { this.attributes[name] = value; }
  getAttribute(name) { return Object.hasOwn(this.attributes, name) ? this.attributes[name] : null; }
  focus() { this.focused = true; }
}
const nodes = new Map();
const document = {
  body: new Node('body'),
  createElement: tag => new Node(tag),
  createElementNS: (_ns, tag) => new Node(tag),
  createTextNode: text => Object.assign(new Node('#text'), {textContent: text}),
  getElementById(id) { if (!nodes.has(id)) { const node = new Node('div'); node.id = id; nodes.set(id, node); } return nodes.get(id); },
  addEventListener() {},
  querySelectorAll() { return []; },
};
class ResizeObserver { observe() {} }
const source = fs.readFileSync('src/frw/web/details.js', 'utf8');
const context = {document, Date, URL, AbortController, ResizeObserver, console, setTimeout, clearTimeout};
vm.runInNewContext(source + '\nglobalThis.testAircraftDetails = AircraftDetails;', context);
const details = context.testAircraftDetails;
let lookupEnabled = true;
let detailReads = 0;
const lookupCalls = [];
const photoCalls = [];
const lookupResults = [];
let currentDetail;
details.init(async () => { detailReads++; return {...currentDetail, history: []}; }, () => {},
  async (icao, registration, provider) => { photoCalls.push([icao, registration, provider]); return {state:'ready',photos:[{title:'Credited photo',image_data_url:'data:image/png;base64,AAAA',photo_url:'https://commons.wikimedia.org/wiki/File:aircraft.jpg',author:'Photographer',license_name:'CC BY-SA 2.0',license_url:'https://creativecommons.org/licenses/by-sa/4.0/',attribution:'Photo by Photographer · CC BY-SA 2.0',source:'Wikimedia Commons'}]}; },
  (icao, options) => { lookupCalls.push([icao, options]); return Promise.resolve(lookupResults.shift()); },
  () => lookupEnabled);
const tick = async () => { await new Promise(resolve => setImmediate(resolve)); await new Promise(resolve => setImmediate(resolve)); };
const findClass = (root, name) => { if ((root.className || '').split(/\s+/).includes(name)) return root; for (const child of root.children || []) { const found = findClass(child, name); if (found) return found; } return null; };
const allText = root => [root.textContent || '', ...(root.children || []).map(allText)].join(' ');
const getStatus = () => { const section = findClass(document.getElementById('detail-fields'), 'airframes-aircraft-details'); return section.children.find(node => node.attributes?.role === 'status'); };
const fixture = (changes = {}) => ({icao:'406A9F',callsign:'BAW276',first_seen:100,source:'receiver',data_source:'ADS-B',latitude:51.5,longitude:-0.1,messages:12,seen:0,last_seen:Date.now()/1000,field_times:{},field_sources:{},radio_source:{protocol:'acars',registration:'G-ZBJH',flight_number:'BAW276',origin:'VOHS',destination:'EGLL'},radio_messages:[{protocol:'acars',message_type:'TEST',flight:'BAW276',frequency:'131.650 MHz'}],...changes});
const responseNoMatch = () => ({icao:'406A9F',callsign:'BAW276',first_seen:100,airframes:{state:'not_found',airframe:null,message:'No aircraft record.'},flight:null,local:{}});
const responseReady = () => ({icao:'406A9F',callsign:'BAW276',first_seen:100,airframes:{state:'ready',airframe:{icao:'406A9F',tail:'G-ZBJH',icao_type:'B788',manufacturer:'Boeing',source:'Airframes.io'}},photo_registration:'G-ZBJH',flight:{state:'ready',source:'Airframes.io',flight_number:'BAW276',airline:'British Airways',airline_reference:'British Airways callsign directory',origin:'VOHS',origin_name:'Rajiv Gandhi International Airport, Hyderabad',destination:'EGLL',destination_name:'London Heathrow',departure_time:'2026-12-07T09:00Z',departure_time_kind:'scheduled',arrival_time:'2026-12-07T16:00Z',arrival_time_kind:'estimated',flight_status:'En route',flight_updated_at:'2026-12-07T12:30Z'},local:{}});

(async () => {
  currentDetail = fixture();
  details.refresh();
  details.update([currentDetail], 'beast-tcp');
  for (let index = 0; index < 20; index++) { details.update([currentDetail], 'beast-tcp'); await details.refresh(); }
  await tick();
  assert.equal(lookupCalls.length, 0, 'idle, polling and local detail refresh never call Airframes');

  details.select('406A9F', currentDetail, 'beast-tcp');
  await tick();
  assert.equal(lookupCalls.length, 0, 'a non user initiated selection never calls Airframes');
  for (let index = 0; index < 20; index++) { details.update([fixture({groundspeed:index,radio_messages:[{protocol:'acars',flight:`BAW${index}`} ]})], 'beast-tcp'); await details.refresh(); }
  await tick();
  assert.equal(lookupCalls.length, 0, 'many local status and detail updates never call Airframes');

  lookupResults.push(responseNoMatch());
  details.select('406A9F', currentDetail, 'beast-tcp', true);
  await tick();
  assert.equal(lookupCalls.length, 1, 'explicit aircraft selection posts one enrichment lookup');
  assert.equal(lookupCalls[0][0], '406A9F');
  assert.match(getStatus().textContent, /No Airframes aircraft reference or flight match/,
    'a null flight plus no aircraft record is reported as a clear no match');
  const section = findClass(document.getElementById('detail-fields'), 'airframes-aircraft-details');
  assert.match(allText(section), /Messages decoded by your local radio sources/);
  assert.match(allText(section), /BAW[0-9]+/, 'local radio messages remain available without an Airframes record');
  assert.equal(photoCalls.length, 0, 'no photo lookup starts from a no-match result');

  lookupResults.push(responseReady());
  details.select('406A9F', currentDetail, 'beast-tcp', true);
  await tick();
  assert.equal(lookupCalls.length, 2, 'clicking the same ICAO again retries after no match');
  assert.equal(photoCalls.length, 1, 'a returned Airframes registration can load its credited photo after explicit selection');
  await tick();
  const rendered = allText(section);
  for (const value of ['G-ZBJH','B788','Boeing','BAW276','British Airways','callsign directory','VOHS · Rajiv Gandhi International Airport, Hyderabad','EGLL · London Heathrow','Departure (scheduled)','Arrival (estimated)','En route','2026-12-07T12:30Z','Airframes.io']) assert.ok(rendered.includes(value), `flight/reference field missing: ${value}`);
  assert.match(rendered, /Messages decoded by your local radio sources/);
  assert.match(rendered, /BAW276 · 131\.650 MHz/);
  const photoList = findClass(document.getElementById('detail-fields'), 'aircraft-photo-list');
  assert.match(allText(photoList), /Photo by Photographer · CC BY-SA 2\.0/, 'credited photo remains inline');

  const changedEncounter = fixture({callsign:'BAW999',first_seen:101,radio_messages:[{protocol:'acars',flight:'BAW999'}],planefinder:{registration:'G-ZNEW',provider:'Plane Finder',received_at:Date.now()/1000}});
  details.update([changedEncounter], 'beast-tcp');
  await tick();
  assert.equal(lookupCalls.length, 2, 'new callsign/encounter never starts a background enrichment');
  assert.equal(photoCalls.length, 1, 'new encounter metadata cannot start another photo request without a click');
  assert.doesNotMatch(allText(section), /VOHS · Rajiv/,'old active route is cleared when the encounter changes');
  assert.match(allText(section), /Flight information was cleared because the local aircraft callsign or encounter changed/);
  assert.match(allText(section), /BAW999/, 'local radio messages continue updating after reference data is cleared');

  lookupResults.push(responseNoMatch());
  details.select('406A9F', changedEncounter, 'beast-tcp', true);
  await tick();
  assert.equal(lookupCalls.length, 3, 'the operator can explicitly request current information after an encounter change');
  assert.equal(photoCalls.length, 2, 'the new encounter photo lookup follows explicit selection only');
  lookupEnabled = false;
  details.select('406A9F', changedEncounter, 'beast-tcp', true);
  await tick();
  assert.equal(lookupCalls.length, 3, 'a saved lookup opt-out prevents the provider request');

  const readsBeforeApiInspection = detailReads;
  const lookupsBeforeApiInspection = lookupCalls.length;
  details.inspectApiResult({
    source:'api-data',
    data_source:'FlightAware',
    api_data:{positions:[{provider:'flightaware',received_at:Date.now()/1000,row:{
      icao:'406A9F',callsign:'BAW276',latitude:51.47,longitude:-0.45,baro_altitude_ft:0,
      groundspeed:0,position_source:'ADS-B',on_ground:false
    }}],flights:[]}
  });
  details.update([fixture({callsign:'OTHER1'})], 'beast-tcp');
  await details.refresh();
  await tick();
  assert.equal(detailReads, readsBeforeApiInspection, 'provider-only API selection never requests local receiver details');
  assert.equal(lookupCalls.length, lookupsBeforeApiInspection, 'provider-only API selection never triggers aircraft enrichment');
  const apiText = allText(document.getElementById('detail-fields'));
  for (const value of ['FlightAware · Regional position','FlightAware API result','position_source','ADS-B','baro_altitude_ft','0','false']) {
    assert.ok(apiText.includes(value), 'provider result field is visible: '+value);
  }
  assert.equal(document.getElementById('detail-callsign').textContent, 'BAW276');

  const receiverApiData={positions:[{provider:'sample-provider',received_at:Date.now()/1000,row:{icao:'406A9F',callsign:'BAW276',provider_metric:321}}],flights:[]};
  currentDetail=fixture({api_data:receiverApiData});
  details.select('406A9F', currentDetail, 'beast-tcp');
  await tick();
  const detailFields=document.getElementById('detail-fields');
  assert.match(allText(detailFields), /provider_metric 321/, 'receiver detail refresh renders its additional API fields');
  details.update([fixture()], 'beast-tcp');
  assert.match(allText(detailFields), /provider_metric 321/, 'repeated lightweight status updates retain API fields for the same encounter');
  details.select('406A9F', fixture(), 'beast-tcp');
  assert.match(allText(detailFields), /provider_metric 321/, 'reselecting the same live encounter retains its API fields');
  details.update([], 'beast-tcp');
  assert.doesNotMatch(allText(detailFields), /provider_metric 321/, 'lost aircraft do not show stale API fields');
  details.update([fixture()], 'beast-tcp');
  assert.match(allText(detailFields), /provider_metric 321/, 'the same encounter can restore retained API fields when it reappears');
  details.update([fixture({api_data:receiverApiData})], 'iq-file');
  assert.doesNotMatch(allText(detailFields), /provider_metric 321/, 'playback selections do not show receiver API fields');
  details.update([fixture()], 'beast-tcp');
  assert.doesNotMatch(allText(detailFields), /provider_metric 321/, 'returning from playback does not resurrect stale API fields');
  details.update([fixture({api_data:receiverApiData})], 'beast-tcp');
  assert.match(allText(detailFields), /provider_metric 321/);
  details.update([fixture({callsign:'BAW999',first_seen:101})], 'beast-tcp');
  assert.doesNotMatch(allText(detailFields), /provider_metric 321/, 'a changed encounter clears API fields from the previous aircraft encounter');

  currentDetail=fixture({api_data:receiverApiData});
  details.select('406A9F', currentDetail, 'beast-tcp');
  await tick();
  currentDetail=fixture({api_data:{positions:[],flights:[]}});
  await details.refresh();
  assert.doesNotMatch(allText(detailFields), /provider_metric 321/, 'an explicitly empty successful detail response clears prior API fields');
  console.log('Airframes lookups are explicit-selection-only, retryable, identity-bound and do not interrupt local radio updates or credited photos.');
})().catch(error => { console.error(error); process.exitCode = 1; });

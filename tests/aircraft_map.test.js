'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor(tag) {
    this.tagName = tag;
    this.namespaceURI = 'svg';
    this.attributes = {};
    this.children = [];
    this.style = {};
    this.className = '';
    this.textContent = '';
    this.hidden = false;
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  append(...children) { this.children.push(...children); }
  remove() { this.removed = true; }
  replaceChildren(...children) { this.children = children; }
  addEventListener() {}
  setTooltipContent(value) { this.tooltip = value; }
  getAttribute(name) { return this.attributes[name] ?? null; }
}

const ids = new Map();
const document = {
  getElementById(id) {
    if (!ids.has(id)) ids.set(id, new Element('div'));
    return ids.get(id);
  },
  createElement: tag => new Element(tag),
  createElementNS: (_namespace, tag) => new Element(tag),
};

const markers = [];
const trails = [];
const rings = new Set();
const storage = new Map();
let views = 0;
const scopePane = new Element('div');
const events = {};
const credits = new Set();
const map = {
  attributionControl: {
    addAttribution(value) { credits.add(value); },
    removeAttribution(value) { credits.delete(value); },
  },
  setView() { views++; return this; },
  on(name, callback) { events[name] = callback; },
  getPane() { return scopePane; },
  getCenter() { return { lng: 0, lat: -35 }; },
  getSize() { return { x: 920, y: 550 }; },
  getZoom() { return 9; },
  containerPointToLayerPoint(point) { return point; },
  panTo() {},
  invalidateSize() {},
  closePopup() {},
  fitBounds() {},
};
function overlay(options = {}) {
  return {
    options,
    addTo() { return this; },
    bindTooltip(value) { this.tooltip = value; return this; },
    handlers: {},
    on(name, handler) { this.handlers[name] = handler; },
    setTooltipContent(value) { this.tooltip = value; },
    setLatLng(point) { this.point = point; },
    setLatLngs(points) { this.points = points; },
    setStyle(style) { this.style = style; },
    setZIndexOffset() {},
    bringToFront() {},
    remove() {},
    getLatLng() { return { lat: 0, lng: 0 }; },
  };
}
const leaflet = {
  DomUtil: { setPosition(item, point) { item.point = point; } },
  map: () => map,
  control: { scale: () => ({ addTo() {} }) },
  tileLayer: () => ({ addTo() { return this; }, on() {} }),
  divIcon: options => ({ options }),
  marker(point, options) {
    const item = overlay(options);
    item.point = point;
    item.setIcon = icon => { item.icon = icon; };
    markers.push(item);
    return item;
  },
  polyline(points, options) {
    const item = overlay(options);
    item.setLatLngs(points);
    trails.push(item);
    return item;
  },
  circleMarker: () => overlay(),
  circle(point, options) {
    const ring = overlay(options);
    rings.add(ring);
    ring.remove = () => rings.delete(ring);
    return ring;
  },
};

const context = {
  document,
  localStorage: {
    getItem: name => storage.get(name),
    setItem: (name, value) => storage.set(name, value),
  },
  L: leaflet,
  ResizeObserver: class { observe() {} },
  requestAnimationFrame(callback) { callback(); },
  Date,
  Map,
  Math,
  Number,
  Object,
  Set,
  String,
  Path2D: class { constructor(path) { this.path = path; } },
};
vm.runInNewContext(fs.readFileSync('src/frw/web/map.js', 'utf8'), context);
const frwMap = vm.runInNewContext('FrwMap', context);
const selections = [];
frwMap.init(identity => selections.push(identity));
assert.equal(ids.get('view-atc').getAttribute('aria-pressed'), 'true');
ids.get('view-map').onclick();
assert.equal(ids.get('airspace-map').getAttribute('data-view'), 'map3d');
assert.equal(storage.get('frw-airspace-view'), 'map3d');
assert.equal(frwMap.drawRadarSymbol({}, { symbol: 'large' }, 0, 0, false), false,
  'the range radar keeps its generic fallback until the aircraft key is loaded');

const baseRow = {
  icao: 'ABC123', callsign: 'RW123', latitude: -34.9, longitude: 138.6,
  track: 45, symbol: 'large', firefighting_role: null,
  flow: 'arrival', emergency: 1, map_emergency: false, conflict: '', trail: [],
};

frwMap.update([baseRow], { latitude: -34.9, longitude: 138.6 }, '', []);
assert.equal(markers.length, 1);
assert.match(markers[0].options.title, /Unknown category/);
assert.equal(markers[0].icon.options.html.children[0].children[0].getAttribute('d'), 'M18 2 21 14 32 22 32 25 21 22 20 29 24 32 24 34 18 32 12 34 12 32 16 29 15 22 4 25 4 22 15 14Z');

const symbols = Object.fromEntries([
  ['unknown', 'Unknown category'], ['light', 'Light aircraft'], ['small', 'Small aircraft · medium 1'],
  ['large', 'Large aircraft · medium 2'], ['vortex', 'High-vortex aircraft'], ['heavy', 'Heavy aircraft'],
  ['performance', 'High-performance aircraft'], ['helicopter', 'Helicopter / rotorcraft'],
  ['glider', 'Glider / sailplane'], ['balloon', 'Lighter-than-air'], ['parachute', 'Parachutist / skydiver'],
  ['ultralight', 'Ultralight / hang-glider / paraglider'], ['uav', 'Uncrewed aircraft'],
  ['space', 'Space / transatmospheric vehicle'], ['vehicle', 'Surface vehicle'], ['obstacle', 'Ground obstacle'],
].map(([id, label]) => [id, { label, size: id === 'helicopter' ? 32 : 28 }]));
const roles = {
  air_observer: { label: 'Air Observers', tag: 'AIR OBSERVER', symbol: 'light', fill: '#f97316', stroke: '#7c2d12', description: 'Aerial observation.' },
  helitak: { label: 'Helitak', tag: 'HELITAK', symbol: 'helicopter', fill: '#ea580c', stroke: '#7c2d12', description: 'Firefighting helicopter.' },
  firebird: { label: 'Firebird', tag: 'FIREBIRD', symbol: 'helicopter', fill: '#ef4444', stroke: '#7f1d1d', description: 'Command aircraft.' },
  firespotter: { label: 'Firespotter', tag: 'FIRESPOTTER', symbol: 'light', fill: '#fb923c', stroke: '#9a3412', description: 'Aerial spotter.' },
  birddog: { label: 'Birddog', tag: 'BIRDDOG', symbol: 'small', fill: '#dc2626', stroke: '#7f1d1d', description: 'Lead aircraft.' },
};
frwMap.setKey({ symbols, roles });
assert.equal(ids.get('aircraft-key-symbols').children.length, 16);
assert.equal(ids.get('aircraft-key-roles').children.length, 5);

const paths = new Set();
for (const symbol of Object.keys(symbols)) {
  frwMap.update([{ ...baseRow, symbol, firefighting_role: null }], { latitude: -34.9, longitude: 138.6 }, '', []);
  const svg = markers[0].icon.options.html.children[0];
  paths.add(svg.children[0].children[0].getAttribute('d'));
}
assert.equal(paths.size, 16, 'the map uses a distinct silhouette for every key entry');

const known = { ...baseRow, symbol: 'large', flow: 'arrival' };
frwMap.update([known], { latitude: -34.9, longitude: 138.6 }, '', []);
let markerSvg = markers[0].icon.options.html.children[0];
assert.match(markerSvg.getAttribute('class'), /aircraft-symbol--arrival/);
assert.equal(markerSvg.children[0].children[0].getAttribute('d').startsWith('M16 1L18 5V12L30 20'), true);
assert.equal(trails[0].style.color, '#22c55e');
const radarCalls = [];
const radarContext = {
  save() {}, restore() {}, translate(...args) { radarCalls.push(['translate', ...args]); },
  rotate(angle) { radarCalls.push(['rotate', angle]); }, scale(...args) { radarCalls.push(['scale', ...args]); },
  fillStyle: '', strokeStyle: '', lineWidth: 0,
  fill(path) { radarCalls.push(['fill', path.path]); }, stroke(path) { radarCalls.push(['stroke', path.path]); },
};
assert.equal(frwMap.drawRadarSymbol(radarContext, known, 4, 8, false), true);
assert.equal(radarCalls.filter(([name]) => name === 'fill').at(-1)[1].startsWith('M16 1L18 5V12L30 20'), true);
assert.equal(radarCalls.some(([name]) => name === 'rotate'), true);

const unknownRole = { ...baseRow, symbol: 'unknown', firefighting_role: 'helitak', flow: 'departure' };
frwMap.update([unknownRole], { latitude: -34.9, longitude: 138.6 }, '', []);
markerSvg = markers[0].icon.options.html.children[0];
assert.match(markerSvg.getAttribute('class'), /aircraft-symbol--role-helitak/);
assert.equal(markerSvg.children[0].children[0].getAttribute('d').startsWith('M12.5 6A3.5'), true);
assert.equal(markerSvg.getAttribute('width'), '32');
assert.match(markers[0].options.title, /Unknown category · Helitak/);
assert.equal(markers[0].icon.options.html.children[2].textContent, 'HELITAK');
assert.equal(trails[0].style.color, '#ea580c');
radarCalls.length = 0;
assert.equal(frwMap.drawRadarSymbol(radarContext, unknownRole, 4, 8, false), true);
assert.equal(radarCalls.filter(([name]) => name === 'fill').at(-1)[1].startsWith('M12.5 6A3.5'), true);

const red = { ...unknownRole, conflict: 'red' };
frwMap.update([red], { latitude: -34.9, longitude: 138.6 }, 'ABC123', []);
markerSvg = markers[0].icon.options.html.children[0];
assert.match(markerSvg.getAttribute('class'), /aircraft-symbol--alert/);
assert.equal(markers[0].options.title.includes('Red conflict warning'), true);
const emergency = { ...unknownRole, map_emergency: true, conflict: '' };
frwMap.update([emergency], { latitude: -34.9, longitude: 138.6 }, '', []);
assert.match(markers[0].icon.options.html.children[0].getAttribute('class'), /aircraft-symbol--alert/);

const station = {latitude: 0, longitude: 0};
const target = {...known, callsign:'SAMPLE', track:0, altitude:0, groundspeed:0};
frwMap.update([target, {icao:'NOFIX'}], station, target.icao);
const initialViews = views;
assert.equal(ids.get('view-map').getAttribute('aria-pressed'), 'true');
ids.get('view-atc').onclick();
assert.equal(ids.get('view-atc').getAttribute('aria-pressed'), 'true');
assert.equal(ids.get('view-map').getAttribute('aria-pressed'), 'false');
assert.equal(ids.get('airspace-map').getAttribute('data-view'), 'atc');
assert.equal(storage.get('frw-airspace-view'), 'atc');
assert.match(ids.get('map-summary').textContent, /1 awaiting coordinates/);
assert.equal(rings.size, 6);
assert.equal([...rings][0].options.radius, 50 * 1852);
assert.match(markers[0].icon.options.className, /atc-return is-selected/);
assert.equal(markers[0].icon.options.html.children[0].children[0].getAttribute('transform'), 'rotate(0)');
assert.equal(markers[0].icon.options.html.children[1].children[0].textContent, '0 ft  0 kt');
frwMap.update([{...target, altitude:15300, groundspeed:222}], station, target.icao);
assert.equal(markers[0].icon.options.html.children[1].children[0].textContent, '15300 ft  222 kt');
frwMap.update([{...target, track:null, altitude:null, groundspeed:null, map_emergency:true}], station, target.icao);
assert.match(markers[0].icon.options.html.className, /atc-alert/);
assert.equal(markers[0].icon.options.html.children[0].children.length, 1);
assert.equal(markers[0].icon.options.html.children[1].children[0].textContent, 'EMERGENCY');
assert.equal(rings.size, 6);

const container = ids.get('airspace-map');
container.getBoundingClientRect = () => ({left: 20, top: 200, width: 300, height: 320});
container.parentElement = {querySelectorAll: () => [
  {getBoundingClientRect: () => ({left: 74, top: 210, right: 218, bottom: 256})},
]};
const trackElement = new Element('div');
const trackClasses = new Map();
trackElement.classList = {toggle: (name, active) => trackClasses.set(name, active)};
trackElement.style.setProperty = (name, value) => {trackElement.style[name] = value;};
trackElement.querySelector = () => ({offsetWidth: 160, offsetHeight: 55});
markers[0].getElement = () => trackElement;
map.latLngToContainerPoint = () => ({x: 60, y: 80});
const warning = {...target, conflict:'yellow', source:'radarcape-http'};
frwMap.update([warning], station, target.icao);
assert.match(markers[0].icon.options.html.className, /atc-caution/);
assert.match(markers[0].icon.options.html.children[1].textContent, /Radarcape/);
assert.match(trackElement.getAttribute('aria-label'), /Conflict warning/);
assert.ok(80 - 18 + parseFloat(trackElement.style['--label-top']) > 56, 'the tag avoids the view switch');
assert.equal(trackClasses.get('atc-outside'), false);
map.latLngToContainerPoint = () => ({x: -3, y: 80});
frwMap.update([warning], station, target.icao);
assert.equal(trackClasses.get('atc-outside'), true, 'an offscreen target cannot project a label onto the map');
context.localStorage.setItem = () => { throw new Error('Storage unavailable'); };
ids.get('view-map').onclick();
assert.equal(rings.size, 0);
assert.equal(ids.get('view-map').getAttribute('aria-pressed'), 'true');
assert.doesNotMatch(markers[0].icon.options.className, /atc-return/);
assert.equal(trails[0].style.dashArray, null);
assert.equal(views, initialViews, 'switching modes leaves the viewport alone');
frwMap.update([{...target,altitude:16000}],station,target.icao);
assert.equal(markers[0].icon.options.html.children.at(-1).style.height,'40px');
frwMap.update([{...target,altitude:16000,on_ground:true}],station,target.icao);
assert.notEqual(markers[0].icon.options.html.children.at(-1).className,'altitude-stem');
for (const key of ['Enter',' ','ArrowLeft']) {
  let handled = false;
  markers[0].handlers.keydown({originalEvent:{key,preventDefault(){handled=true;},stopPropagation(){}}});
  assert.equal(handled, key !== 'ArrowLeft');
}
assert.deepEqual(selections,[baseRow.icao,baseRow.icao]);
context.localStorage.setItem = (name, value) => storage.set(name, value);
frwMap.setViewMode('map3d');
const vessel = {mmsi:'123456789',latitude:1,longitude:2,position_current:true,data_source:'AIS'};
frwMap.setShipping('both',[vessel],identity=>selections.push(identity));
const vesselMarker=markers.find(marker=>marker.options.title.includes(vessel.mmsi));
vesselMarker.handlers.keydown({originalEvent:{key:'Enter',repeat:true}});
assert.equal(selections.length,2);
vesselMarker.handlers.keydown({originalEvent:{key:'Enter',preventDefault(){},stopPropagation(){}}});
assert.equal(selections.at(-1),vessel.mmsi);

const selectSea = () => frwMap.setShipping('sea', [{...vessel, heading_deg:null, course_over_ground_deg:0, speed_over_ground_knots:0}]);
selectSea();
assert.equal(ids.get('airspace-map').getAttribute('data-view'), 'marine');
assert.equal(ids.get('view-marine').getAttribute('aria-pressed'), 'true');
assert.equal(ids.get('view-atc').getAttribute('aria-pressed'), 'false');
assert.equal(ids.get('view-map').getAttribute('aria-pressed'), 'false');
assert.equal(storage.get('frw-airspace-view'), 'map3d');
assert.equal(rings.size, 0);
const scope = scopePane.children.at(-1);
const dial = scope.children[0];
assert.equal(scope.getAttribute('aria-hidden'), 'true');
assert.equal(dial.children.filter(child=>child.tagName==='circle').length, 4);
assert.equal(dial.children.filter(child=>child.getAttribute('class')==='spoke').length, 12);
assert.ok(dial.children.some(child=>child.textContent.endsWith(' NM')));
assert.equal(vesselMarker.icon.options.html.children[1].style.transform,'rotate(0deg)');
assert.match(vesselMarker.icon.options.html.children.at(-1).textContent,/0\.0 kt/);
events.move();
events.moveend();
assert.equal(scope.children[0],dial);
map.getZoom = () => 10;
events.moveend();
assert.notEqual(scope.children[0],dial);
ids.get('view-atc').onclick();
assert.ok(scope.removed);
selectSea();
assert.equal(ids.get('airspace-map').getAttribute('data-view'), 'atc', 'polling should not switch views');
assert.equal(rings.size, 6);
frwMap.setShipping('both',[vessel]);
assert.equal(ids.get('airspace-map').getAttribute('data-view'), 'map3d');
ids.get('view-marine').onclick();
assert.equal(storage.get('frw-airspace-view'), 'marine');
assert.equal(rings.size, 0);
assert.equal(views,initialViews, 'marine view preserves zoom and centre');
assert.equal(credits.size,0);
frwMap.setShipping('both',[{...vessel, data_source:'AISHub'}]);
assert.equal(credits.size,1);
assert.match([...credits][0],/Data: AISHub contributors/);
frwMap.setShipping('both',[{...vessel, data_source:'AISHub',latitude:1.25,longitude:2.75}]);
assert.deepEqual(Array.from(vesselMarker.point),[1.25,2.75]);
frwMap.setShipping('both',[{...vessel, position_current:false}]);
assert.equal(credits.size,0);

const app = fs.readFileSync('src/frw/web/app.js', 'utf8');
assert.match(app, /api\('aircraft-key'\)/, 'the browser requests the authenticated server aircraft key');
assert.match(app, /aircraftKeyLoading/, 'the key request is guarded against repeated polling requests');
assert.match(app, /FrwMap\.getVisual\(row,false\)\.role/, 'aircraft roles appear in the aircraft type cell');
const html = fs.readFileSync('src/frw/web/index.html', 'utf8');
assert.match(html, /id="view-atc"[^>]+>ATC Radar<\/button>/);
assert.match(html, /id="view-atc"[\s\S]+id="view-marine"[^>]+>Marine Radar<\/button>[\s\S]+id="view-map"/);
assert.match(html, /id="view-map"[^>]+>Map 3D<\/button>/);
assert.match(html, /aircraft-map-key/, 'the aircraft and firefighting key opens from the map panel');
assert.match(html, /FLARM tracks are shown separately/, 'FLARM traffic is explained separately');
assert.doesNotMatch(html, /key-swatch[^>]+style=/, 'traffic key colours do not rely on inline styles');
assert.match(app, /FrwMap\.drawRadarSymbol\(ctx,row,x,y,chosen\)/, 'the offline range radar draws the aircraft key silhouette');
assert.match(app, /#f8fafc/, 'radar labels stay readable on the dark background');
context.Path2D = undefined;
assert.equal(frwMap.drawRadarSymbol(radarContext, known, 4, 8, false), false,
  'the range radar requests its generic marker if the path API cannot create a symbol');
console.log('aircraft map key and marker tests passed');

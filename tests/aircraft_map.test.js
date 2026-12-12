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
const map = {
  setView() { return this; },
  on() {},
  getCenter() { return { lng: 0 }; },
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
    on() {},
    setTooltipContent(value) { this.tooltip = value; },
    setLatLng() {},
    setLatLngs(points) { this.points = points; },
    setStyle(style) { this.style = style; },
    setZIndexOffset() {},
    bringToFront() {},
    remove() {},
    getLatLng() { return { lat: 0, lng: 0 }; },
  };
}
const leaflet = {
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
};

const context = {
  document,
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
frwMap.init(() => {});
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

const app = fs.readFileSync('src/frw/web/app.js', 'utf8');
assert.match(app, /api\('aircraft-key'\)/, 'the browser requests the authenticated server aircraft key');
assert.match(app, /aircraftKeyLoading/, 'the key request is guarded against repeated polling requests');
assert.match(app, /FrwMap\.getVisual\(row,false\)\.role/, 'aircraft roles appear in the aircraft type cell');
const html = fs.readFileSync('src/frw/web/index.html', 'utf8');
assert.match(html, /aircraft-map-key/, 'the aircraft and firefighting key opens from the map panel');
assert.match(html, /FLARM tracks are shown separately/, 'FLARM traffic is explained separately');
assert.doesNotMatch(html, /key-swatch[^>]+style=/, 'traffic key colours do not rely on inline styles');
assert.match(app, /FrwMap\.drawRadarSymbol\(ctx,row,x,y,chosen\)/, 'the offline range radar draws the aircraft key silhouette');
assert.match(app, /#f8fafc/, 'radar labels stay readable on the dark background');
context.Path2D = undefined;
assert.equal(frwMap.drawRadarSymbol(radarContext, known, 4, 8, false), false,
  'the range radar requests its generic marker if the path API cannot create a symbol');
console.log('aircraft map key and marker tests passed');

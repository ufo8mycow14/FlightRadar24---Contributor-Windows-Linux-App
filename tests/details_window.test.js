'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('src/frw/web/details-window.js', 'utf8');

class FakeElement {
  constructor(document, id = '', tagName = 'div') {
    this.ownerDocument = document;
    this.id = id;
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.handlers = {};
    this.attributes = {};
    this.classList = {add() {}, remove() {}};
    this.hidden = false;
    this.textContent = '';
    this.isConnected = true;
  }
  append(...nodes) { for (const node of nodes) { this.children.push(node); node.parentNode = this; node.ownerDocument = this.ownerDocument; } }
  insertBefore(node, before) { const index = this.children.indexOf(before); this.children.splice(index < 0 ? this.children.length : index, 0, node); node.parentNode = this; node.ownerDocument = this.ownerDocument; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(name, handler) { this.handlers[name] = handler; }
  focus() { this.focused = true; }
  click() { this.handlers.click?.(); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(item => item !== this); this.isConnected = false; }
  querySelector(selector) { return this.nodes?.get(selector) || null; }
}

class FakeDocument {
  constructor() {
    this.nodes = new Map();
    this.documentElement = new FakeElement(this);
    this.head = new FakeElement(this);
    this.body = new FakeElement(this);
    this.body.classList = {add() {}, remove() {}};
    this.documentElement.lang = 'en-AU';
  }
  createElement(tagName) { return new FakeElement(this, '', tagName); }
  querySelectorAll() { return [{href: 'http://127.0.0.1/style.css'}]; }
}

class FakeMutationObserver {
  constructor(callback) { this.callback = callback; }
  observe() {}
  disconnect() {}
}

function fakeStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    getItem(key) { return values.has(key) ? values.get(key) : null; },
    setItem(key, value) { values.set(key, String(value)); },
    values,
  };
}

function setup(openWindow, {storage = fakeStorage(), screen = {availLeft: 0, availTop: 0, availWidth: 1280, availHeight: 900, isExtended: false}} = {}) {
  const mainDocument = new FakeDocument();
  const root = new FakeElement(mainDocument, 'aircraft-details');
  root.hidden = true;
  const header = new FakeElement(mainDocument);
  const detach = new FakeElement(mainDocument, 'details-detach');
  const dock = new FakeElement(mainDocument, 'details-return');
  dock.hidden = true;
  const close = new FakeElement(mainDocument, 'details-close');
  const callsign = new FakeElement(mainDocument, 'detail-callsign');
  callsign.textContent = 'ABC123';
  const subtitle = new FakeElement(mainDocument, 'detail-subtitle');
  root.nodes = new Map([
    ['.details-header', header],
    ['#details-detach', detach],
    ['#details-return', dock],
    ['#details-close', close],
    ['#detail-callsign', callsign],
    ['#detail-subtitle', subtitle],
  ]);
  mainDocument.body.append(root);
  const mainWindow = {
    open: (...args) => openWindow(...args), MutationObserver: FakeMutationObserver,
    localStorage: storage, screen, location: {href: 'http://127.0.0.1/'},
  };
  mainDocument.defaultView = mainWindow;
  const browser = {window: mainWindow, MutationObserver: FakeMutationObserver, module: {exports: {}}};
  vm.runInNewContext(source, browser);
  browser.module.exports.init(root);
  return {root, detach, dock, close, callsign, subtitle, browser, mainDocument, storage};
}

function popupWindow() {
  const document = new FakeDocument();
  const handlers = {};
  return {
    document, closed: false, handlers, screenX: 160, screenY: 80, outerWidth: 520, outerHeight: 820,
    addEventListener(name, handler) { handlers[name] = handler; },
    focus() {},
    close() { if (this.closed) return; this.closed = true; handlers.pagehide?.(); },
  };
}

{
  const popup = popupWindow();
  let openedName = '';
  const state = setup((_url, name) => { openedName = name; return popup; });
  assert.equal(state.browser.module.exports.detach(), true);
  assert.match(openedName, /^flight-radar-aircraft-details-/);
  assert.equal(state.root.ownerDocument, popup.document);
  assert.equal(state.detach.hidden, true);
  assert.equal(state.dock.hidden, false);
  state.dock.handlers.click();
  assert.equal(state.root.ownerDocument, state.mainDocument);
  assert.equal(state.detach.hidden, false);
  assert.equal(state.dock.hidden, true);
  assert.equal(popup.closed, true);
  assert.equal(JSON.parse(state.storage.getItem('frw-aircraft-details-window-v1')).detached, false);
  assert.equal(state.detach.textContent, 'Detach');
  assert.ok(popup.document.head.children.some(node => node.tagName === 'LINK' && node.href === '/details-popup.css'));
  assert.equal(popup.document.head.children.some(node => node.tagName === 'STYLE'), false);
}

{
  const popup = popupWindow();
  const state = setup(() => popup);
  state.browser.module.exports.detach();
  state.root.nodes.set('dialog[open]', new FakeElement(popup.document));
  const dialogEscape = {key: 'Escape', defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }};
  popup.handlers.keydown(dialogEscape);
  assert.equal(dialogEscape.defaultPrevented, false);
  assert.equal(popup.closed, false);
  state.root.nodes.delete('dialog[open]');
  popup.handlers.keydown({key: 'Escape', defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }});
  assert.equal(popup.closed, true);
}

{
  const state = setup(() => null);
  assert.equal(state.browser.module.exports.detach(), false);
  assert.equal(state.root.ownerDocument, state.mainDocument);
  assert.equal(state.detach.hidden, false);
  assert.match(state.root.querySelector('.details-header').children.at(-1).textContent, /Allow pop-up/);
  assert.equal(JSON.parse(state.storage.getItem('frw-aircraft-details-window-v1')).detached, true);
  state.root.hidden = false;
  state.callsign.textContent = 'NXT456';
  assert.equal(state.browser.module.exports.restoreOnSelection(), false);
  assert.equal(state.detach.textContent, 'Reopen detached window');
}

{
  const popup = popupWindow();
  const state = setup(() => popup);
  state.browser.module.exports.detach();
  popup.close();
  assert.equal(state.root.ownerDocument, state.mainDocument);
  assert.equal(state.detach.hidden, false);
  assert.equal(state.dock.hidden, true);
  assert.equal(JSON.parse(state.storage.getItem('frw-aircraft-details-window-v1')).detached, true);
  assert.match(state.root.querySelector('.details-header').children.at(-1).textContent, /Reopen detached window/);
}

{
  const popup = popupWindow();
  const state = setup(() => popup);
  state.browser.module.exports.detach();
  state.browser.module.exports.dispose();
  assert.equal(state.root.ownerDocument, state.mainDocument);
  assert.equal(popup.closed, true);
}

{
  const storage = fakeStorage({
    'frw-aircraft-details-window-v1': JSON.stringify({
      detached: true,
      geometry: {left: 1400, top: 40, width: 520, height: 820},
    }),
  });
  const state = setup(() => null, {storage, screen: {availLeft: 0, availTop: 0, availWidth: 1280, availHeight: 900, isExtended: false}});
  const api = state.browser.module.exports;
  assert.deepEqual({...api.popupGeometry()}, {left: 380, top: 40, width: 520, height: 820});
  state.root.hidden = true;
  api.offerReopen();
  assert.equal(state.root.querySelector('.details-header').children.length, 0);
  state.root.hidden = false;
  api.offerReopen();
  assert.equal(state.detach.textContent, 'Reopen detached window');
  assert.match(state.root.querySelector('.details-header').children.at(-1).textContent, /Select Reopen detached window/);
}

{
  const storage = fakeStorage({
    'frw-aircraft-details-window-v1': JSON.stringify({
      detached: true,
      geometry: {left: -1680, top: 120, width: 520, height: 820},
    }),
  });
  const popup = popupWindow();
  const popupAgain = popupWindow();
  popup.screenX = -1680;
  popup.screenY = 120;
  let openCount = 0;
  const state = setup(() => openCount++ === 0 ? popup : popupAgain, {
    storage,
    screen: {availLeft: 0, availTop: 0, availWidth: 1280, availHeight: 900, isExtended: true},
  });
  const api = state.browser.module.exports;
  assert.deepEqual({...api.popupGeometry()}, {left: -1680, top: 120, width: 520, height: 820});
  state.root.hidden = false;
  state.subtitle.textContent = 'ICAO24 A12345';
  assert.equal(api.restoreOnSelection(), true);
  assert.equal(openCount, 1);
  popup.close();
  assert.equal(JSON.parse(storage.getItem('frw-aircraft-details-window-v1')).detached, true);
  assert.equal(api.restoreOnSelection(), false, 'unchanged live refreshes do not retry the popup repeatedly');
  state.callsign.textContent = 'NEXT456';
  assert.equal(api.restoreOnSelection(), true);
  assert.equal(openCount, 2);
}

{
  const storage = fakeStorage();
  let features = '';
  const popup = popupWindow();
  const state = setup((_url, _name, value) => { features = value; return popup; }, {storage});
  state.browser.module.exports.detach();
  assert.match(features, /left=380,top=40,width=520,height=820/);
  popup.screenX = 200;
  popup.screenY = 100;
  popup.handlers.move();
  assert.deepEqual(JSON.parse(storage.getItem('frw-aircraft-details-window-v1')).geometry,
    {left: 200, top: 100, width: 520, height: 820});
  state.browser.module.exports.dispose();
  assert.equal(JSON.parse(storage.getItem('frw-aircraft-details-window-v1')).detached, true);
}


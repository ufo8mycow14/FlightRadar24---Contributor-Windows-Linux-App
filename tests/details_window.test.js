'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('src/frw/web/details-window.js', 'utf8');

class FakeElement {
  constructor(document, id = '') {
    this.ownerDocument = document;
    this.id = id;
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
  createElement() { return new FakeElement(this); }
  querySelectorAll() { return [{href: 'http://127.0.0.1/style.css'}]; }
}

class FakeMutationObserver {
  constructor(callback) { this.callback = callback; }
  observe() {}
  disconnect() {}
}

function setup(openWindow) {
  const mainDocument = new FakeDocument();
  const root = new FakeElement(mainDocument, 'aircraft-details');
  const header = new FakeElement(mainDocument);
  const detach = new FakeElement(mainDocument, 'details-detach');
  const dock = new FakeElement(mainDocument, 'details-return');
  dock.hidden = true;
  const close = new FakeElement(mainDocument, 'details-close');
  const callsign = new FakeElement(mainDocument, 'detail-callsign');
  callsign.textContent = 'ABC123';
  root.nodes = new Map([
    ['.details-header', header],
    ['#details-detach', detach],
    ['#details-return', dock],
    ['#details-close', close],
    ['#detail-callsign', callsign],
  ]);
  mainDocument.body.append(root);
  const mainWindow = {open: (...args) => openWindow(...args), MutationObserver: FakeMutationObserver};
  const browser = {window: mainWindow, MutationObserver: FakeMutationObserver, module: {exports: {}}};
  vm.runInNewContext(source, browser);
  browser.module.exports.init(root);
  return {root, detach, dock, close, browser, mainDocument};
}

function popupWindow() {
  const document = new FakeDocument();
  const handlers = {};
  return {
    document, closed: false, handlers,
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
}

{
  const popup = popupWindow();
  const state = setup(() => popup);
  state.browser.module.exports.detach();
  popup.close();
  assert.equal(state.root.ownerDocument, state.mainDocument);
  assert.equal(state.detach.hidden, false);
  assert.equal(state.dock.hidden, true);
}

{
  const popup = popupWindow();
  const state = setup(() => popup);
  state.browser.module.exports.detach();
  state.browser.module.exports.dispose();
  assert.equal(state.root.ownerDocument, state.mainDocument);
  assert.equal(popup.closed, true);
}


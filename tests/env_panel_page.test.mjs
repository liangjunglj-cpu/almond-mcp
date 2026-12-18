// The Environment page (library_ui/environment.js) run in Node with a stand-in DOM: what it remembers
// between page loads and what it sends to Rhino.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const SRC = readFileSync(new URL('../almond_mcp/library_ui/environment.js', import.meta.url), 'utf8');
const TOKEN = 'a'.repeat(32);

function fakeElement() {
  const node = {
    hidden: false, textContent: '', value: '', innerHTML: '', disabled: false, checked: false, tabIndex: 0,
    dataset: {}, style: {}, options: [], children: [],
    classList: { set: new Set(), add(c) { this.set.add(c); }, remove(c) { this.set.delete(c); },
                 contains(c) { return this.set.has(c); }, toggle(c, on) { (on ?? !this.set.has(c)) ? this.set.add(c) : this.set.delete(c); } },
    addEventListener() {}, setAttribute() {}, removeAttribute() {}, focus() {}, append() {}, appendChild() {},
    replaceChildren() {}, querySelector: () => fakeElement(), querySelectorAll: () => [],
  };
  node.tBodies = [{ replaceChildren() {} }];
  // anything else the page calls on an element (closest, insertBefore, ...) answers with another stand-in
  return new Proxy(node, { get: (t, k) => (k in t || typeof k === 'symbol' ? t[k] : () => fakeElement()) });
}

function page(saved = {}) {
  const elements = new Map();
  const storage = new Map(Object.entries(saved));
  const sent = [];
  const onLoad = [];
  const ctx = {
    addEventListener: (type, fn) => { if (type === 'almond-rhino-ready') onLoad.push(fn); },
    URLSearchParams, JSON, Number, Math, Object, Array, Set, Map, String, Promise, Error, encodeURIComponent,
    decodeURIComponent, console, setTimeout, clearTimeout,
    location: { search: `?bridge=${TOKEN}&panel=1`, set href(v) { sent.push(v); }, get href() { return sent.at(-1) || ''; } },
    localStorage: { getItem: k => (storage.has(k) ? storage.get(k) : null), setItem: (k, v) => storage.set(k, String(v)),
                    removeItem: k => storage.delete(k) },
    fetch: () => Promise.reject(new Error('offline')),
    document: {
      getElementById: id => { if (!elements.has(id)) elements.set(id, fakeElement()); return elements.get(id); },
      createElement: () => fakeElement(), querySelector: () => fakeElement(), querySelectorAll: () => [],
    },
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(SRC, ctx);
  const load = () => onLoad.forEach(fn => fn());                    // Rhino says it takes requests (each page load)
  const actions = () => sent.map(h => {
    const m = /\/environment\/([a-z_]+)\?data=(.*)$/.exec(h);
    return m && { action: m[1], data: JSON.parse(decodeURIComponent(m[2])) };
  }).filter(Boolean);
  return { ctx, storage, actions, load, el: id => ctx.document.getElementById(id) };
}

test('every page load asks Rhino for the weather file chosen last time', () => {
  // the page's own storage is empty after a Rhino restart (the panel's address takes a new port): Rhino keeps it
  const first = page();
  assert.deepEqual(first.actions(), []);                          // Rhino ignores requests while the page loads
  first.load();
  first.load();                                                   // asked once per page, however often Rhino says so
  assert.deepEqual(first.actions(), [{ action: 'site', data: { epw_path: '', restore: true } }]);
  first.ctx.almondEnvironmentReceive({ kind: 'epw', epw_path: 'C:/weather/zurich.epw' });
  assert.equal(first.el('env-epw').textContent, 'C:/weather/zurich.epw');
  // a reload in the same session shows the file at once and still has Rhino check it
  const second = page(Object.fromEntries(first.storage));
  second.load();
  assert.deepEqual(second.actions(), [{ action: 'site', data: { epw_path: 'C:/weather/zurich.epw', restore: true } }]);
  assert.equal(second.el('env-epw').textContent, 'C:/weather/zurich.epw');
});

test('nothing chosen before leaves the page ready for the next request', () => {
  const p = page();
  p.load();
  p.ctx.almondEnvironmentReceive({ kind: 'epw_none' });
  assert.match(p.el('env-message').textContent, /Choose a weather file/);
  p.ctx.request('climate', {});                                   // not held back by the restore request
  assert.deepEqual(p.actions().map(a => a.action), ['site', 'climate']);
});

test('a remembered weather file that has gone is asked for again', () => {
  const p = page({ 'almond-env-epw': JSON.stringify('C:/weather/gone.epw') });
  p.ctx.almondEnvironmentReceive({ kind: 'epw_missing', epw_path: 'C:/weather/gone.epw' });
  assert.match(p.el('env-epw').textContent, /gone\.epw was moved or deleted/);
  assert.ok(p.el('env-epw').classList.contains('need'));
  assert.equal(JSON.parse(p.storage.get('almond-env-epw')), '');
  const again = page(Object.fromEntries(p.storage));
  again.load();
  assert.deepEqual(again.actions(), [{ action: 'site', data: { epw_path: '', restore: true } }]);
});

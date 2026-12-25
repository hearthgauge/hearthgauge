// src/theme.js: light unless the visitor asked for dark, whatever the system or a blocked storage says.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const code = readFileSync(new URL('../../web/src/theme.js', import.meta.url), 'utf8');

function open(stored, { blocked = false } = {}) {
  const store = new Map(stored === undefined ? [] : [['theme', stored]]);
  const on = {};
  const key = { attrs: {}, setAttribute(k, v) { this.attrs[k] = v; }, closest: (s) => (s === '#theme-key' ? key : null) };
  const bar = { content: '#c9cfd1' };
  const root = { dataset: {} };
  const listen = (name, fn) => { on[name] = fn; };
  const localStorage = {
    getItem: (k) => { if (blocked) throw new Error('blocked'); return store.has(k) ? store.get(k) : null; },
    setItem: (k, v) => { if (blocked) throw new Error('blocked'); store.set(k, v); },
  };
  vm.runInNewContext(code, {
    localStorage, window: { addEventListener: listen },
    document: { documentElement: root, addEventListener: listen, querySelector: () => bar, getElementById: () => key },
  });
  return { root, bar, key, on, store, click: () => on.click({ target: key }) };
}

test('light by default, and with a value that is not a theme', () => {
  for (const stored of [undefined, '"light"', 'dark', '"system"', '{']) assert.equal(open(stored).root.dataset.theme, 'light', String(stored));
});

test('the key turns dark on, keeps it, and turns it off', () => {
  const p = open();
  p.click();
  assert.deepEqual([p.root.dataset.theme, p.key.attrs['aria-pressed'], p.bar.content, p.store.get('theme')], ['dark', 'true', '#14171a', '"dark"']);
  assert.equal(open(p.store.get('theme')).root.dataset.theme, 'dark');
  p.click();
  assert.deepEqual([p.root.dataset.theme, p.key.attrs['aria-pressed'], p.store.get('theme')], ['light', 'false', '"light"']);
});

test('a blocked storage still lets the visitor switch', () => {
  const p = open(undefined, { blocked: true });
  assert.equal(p.root.dataset.theme, 'light');
  p.click();
  assert.equal(p.root.dataset.theme, 'dark');
});

test('another tab, or a page brought back by the browser, follows the last choice', () => {
  const p = open();
  p.store.set('theme', '"dark"');
  p.on.storage({ key: 'shares' }); assert.equal(p.root.dataset.theme, 'light');
  p.on.storage({ key: 'theme' }); assert.equal(p.root.dataset.theme, 'dark');
  p.store.set('theme', '"light"');
  p.on.pageshow({ persisted: true }); assert.equal(p.root.dataset.theme, 'light');
});

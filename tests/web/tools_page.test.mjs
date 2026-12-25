// The Tools page: the list of tools, their files and words, the address, the erasing and the weight of each.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { GROUPS, TOOLS, address, eraseTool, nextFocus, storageKey, toolOf } from '../../web/src/tools/index.js';

const web = new URL('../../web/', import.meta.url);
const read = (p) => readFileSync(new URL(p, web), 'utf8');
const json = (p) => JSON.parse(read(p));
const gz = (p) => gzipSync(readFileSync(new URL(p, web)), { level: 9 }).length;
const html = read('tools.html');
const shared = json('src/i18n/en.tools.json');

test('every tool is in one group, and the page lists and links each', () => {
  assert.deepEqual(GROUPS.flatMap((g) => g.tools), TOOLS.map((x) => x.key));
  for (const g of GROUPS) assert.ok(shared['tools.group.' + g.key], g.key);
  for (const { key } of TOOLS) {
    assert.ok(shared['tools.name.' + key] && shared['tools.about.' + key], key);
    assert.equal(html.split(`href="/tools?t=${key}"`).length - 1, 2, `${key}: once in the list, once in the bar`);
  }
});

test('every tool has a module with mount, a style sheet and its own words', async () => {
  for (const { key } of TOOLS) {
    assert.equal(typeof (await import(`../../web/src/tools/${key}.js`)).mount, 'function', key);
    assert.ok(existsSync(new URL(`src/tools/${key}.css`, web)), key);
    for (const k of Object.keys(json(`src/i18n/en.tools.${key}.json`))) assert.ok(k.startsWith(`tools.${key}.`), k);
  }
});

test('every word of the page is in the shell dictionary or the shared one', () => {
  const en = { ...json('src/i18n/en.json'), ...shared };
  for (const [, key] of html.matchAll(/data-i18n(?:-aria)?="([^"]+)"/g)) assert.ok(key in en, key);
  for (const [, key] of read('src/tools/app.js').matchAll(/'(tools\.[\w.]*\w)'/g)) assert.ok(key in en, key);
});

test('the address keeps the tool and drops empty values', () => {
  assert.equal(address('favor'), '/tools?t=favor');
  assert.equal(address('favor', { q: 'a b', done: '', t: 'x' }), '/tools?t=favor&q=a+b');
  assert.equal(toolOf('nothing'), null);
});

test('erasing calls the tool, removes its key, and says when it could not', async () => {
  const kept = new Map([[storageKey('items'), '1'], ['theme', '"dark"']]);
  const store = { removeItem: (k) => kept.delete(k) };
  let called = 0;
  assert.equal(await eraseTool('items', async () => ({ erase: async () => { called++; } }), store), true);
  assert.deepEqual([called, [...kept.keys()]], [1, ['theme']]);
  assert.equal(await eraseTool('items', async () => ({ erase: async () => { throw new Error('x'); } }), store), false);
  assert.equal(await eraseTool('items', async () => ({}), { removeItem: () => { throw new Error('blocked'); } }), false);
});

test('no inline style, no markup from text, no eval, no storage or request of its own; each module under 14 KB gzip', () => {
  for (const name of readdirSync(new URL('src/tools/', web)).filter((n) => n.endsWith('.js'))) {
    const code = read('src/tools/' + name).replace(/\/\/.*$/gm, '');
    assert.doesNotMatch(code, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|localStorage|\.style\b|style:\s*['"`]|setAttribute\(\s*['"]style|fetch\(\s*['"`]https?:/, name);
    assert.ok(gz('src/tools/' + name) <= 14 * 1024, name);
  }
  assert.doesNotMatch(html, /\sstyle=|<style|\son\w+=/);
});

test('a tool waiting for its data or its route is not offered anywhere on the page', () => {
  for (const key of ['sagas']) {
    assert.equal(toolOf(key), null, key);
    assert.doesNotMatch(html, new RegExp(`t=${key}|tools\\.(name|about)\\.${key}`), key);
  }
});

test('when a redraw removes the control that had the focus, its neighbor of the same kind takes it', () => {
  const before = ['patron', 'ran:a', 'ran:b', 'ran:c', 'q'];
  assert.equal(nextFocus(before, ['patron', 'ran:a', 'ran:c', 'q'], 'ran:b'), 'ran:c');
  assert.equal(nextFocus(before, ['patron', 'ran:a', 'ran:b', 'q'], 'ran:c'), 'ran:b');
  assert.equal(nextFocus(before, ['patron', 'q'], 'ran:b'), 'q');
  assert.equal(nextFocus(before, [], 'ran:b'), null);
  assert.equal(nextFocus(before, before, 'gone'), null);
});

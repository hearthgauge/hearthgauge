// The views of Crafting and Favor, played through their controls: the page's put() keeps the last tree, the files of
// web/data are read from disk.
import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import * as rules from '../../web/src/craft/plan.js';
import { markAll } from '../../web/src/favor/favor.js';
import { textOf, walk } from '../../web/src/vdom.js';

const web = new URL('../../web/', import.meta.url);
const skip = existsSync(new URL('data/favor.json', web)) ? false : 'web/data is not in this copy';
globalThis.fetch = async (url) => ({ ok: true, json: async () => JSON.parse(readFileSync(url, 'utf8')) });
globalThis.document = { createElement: () => ({ querySelector: () => null }) };

async function open(tool, query = '', kept = null) {
  const words = JSON.parse(readFileSync(new URL(`src/i18n/en.tools.${tool}.json`, web), 'utf8'));
  const missing = new Set(), said = [];
  let tree = [], stored = kept;
  const ctx = {
    params: new URLSearchParams(query), setParams() {}, say: (s) => said.push(s),
    t: (k, v = {}) => { if (!(k in words)) missing.add(k); return (words[k] || k).replace(/\{(\w+)\}/g, (m, n) => (n in v ? v[n] : m)); },
    put: (_, content) => { tree = [content].flat(6).filter(Boolean); },
    store: { load: () => stored, save: (value) => { stored = structuredClone(value); return true; } },
  };
  const { mount } = await import(`../../web/src/tools/${tool}.js`);
  await mount({ replaceChildren() {} }, ctx);
  const all = () => { const out = []; tree.forEach((n) => walk(n, (x) => { out.push(x); })); return out; };
  const find = (k) => all().find((x) => x.attrs['data-k'] === k);
  return {
    missing, said, all, find, stored: () => stored,
    text: () => tree.map(textOf).join(' '),
    click(k) { const node = find(k); assert.ok(node, 'no control ' + k); node.attrs.onclick(); },
  };
}

test('the systems without ingredients are the ones marked so in their files', { skip }, () => {
  const marked = rules.SYSTEMS.filter((k) => JSON.parse(readFileSync(new URL(`data/craft-${k}.json`, web), 'utf8')).noing);
  assert.deepEqual(marked, [...rules.NO_INGREDIENTS]);
});

test('a choice reads as one line, its name once', () => {
  const sys = { fx: ['Magnetism 139', 'Fear: On Hit: blinds.', 'Passive: more damage.'] };
  assert.deepEqual(rules.optionText(sys, { n: 'Air, Dominion, Ethereal: Magnetism 139', e: [0] }), { main: 'Magnetism 139', more: 'Air, Dominion, Ethereal' });
  assert.deepEqual(rules.optionText(sys, { n: 'Fear', e: [1] }), { main: 'Fear', more: 'On Hit: blinds.' });
  assert.deepEqual(rules.optionText(sys, { n: 'Lore III', e: [2] }), { main: 'Lore III', more: 'Passive: more damage.' });
  assert.deepEqual(rules.recipeParts({ n: 'Air, Dominion, Ethereal: Magnetism 139' }), ['Air', 'Dominion', 'Ethereal']);
  assert.equal(rules.recipeParts({ n: 'Fear' }), null);
});

test('a first visit shows a finished example, kept only once it is changed, and easy to clear', { skip }, async () => {
  const view = await open('crafting');
  assert.match(view.text(), /An example/);
  assert.match(view.text(), /3rd Degree Burns/);
  assert.match(view.text(), /Thunder-Forged Dwarven Ingot/);
  assert.equal(view.stored(), null);
  view.click('clear');
  assert.doesNotMatch(view.text(), /An example|3rd Degree Burns/);
  assert.equal(view.stored().items.length, 1);
  view.click('slot:0');
  const option = view.all().find((x) => String(x.attrs['data-k']).startsWith('opt:'));
  option.attrs.onclick();
  assert.equal(Object.keys(view.stored().items[0].picks).length, 1);
  assert.deepEqual([...view.missing], []);
});

test('Legendary Green Steel: element, gem and essence name the recipe', { skip }, async () => {
  const view = await open('crafting', 's=legendary-green-steel');
  view.click('slot:0');
  for (const k of ['part:0:Air', 'part:1:Dominion', 'part:2:Ethereal']) view.click(k);
  assert.match(view.text(), /Magnetism 139/);
  assert.equal(view.find('slot:0').attrs['aria-expanded'], 'false');
  assert.equal(Object.keys(view.stored().items[0].picks).length, 1);
  assert.deepEqual([...view.missing], []);
});

test('a search that finds nothing names the blanks that do take it', { skip }, () => {
  const sys = JSON.parse(readFileSync(new URL('data/craft-essence.json', web), 'utf8'));
  const armor = rules.newItem(sys, 'essence', sys.bases.find((b) => b.n === 'Armor'));
  const prefix = sys.slots.indexOf('Prefix');
  assert.equal(rules.search(sys, rules.choices(sys, armor, prefix), 'charisma', 36).length, 0);
  const found = rules.elsewhere(sys, armor, prefix, 'charisma');
  assert.ok(found.length && found.every((x) => x.base && x.slot));
  assert.deepEqual(rules.elsewhere(sys, armor, prefix, ''), []);
});

test('marking many quests keeps what is already higher', () => {
  const quests = [{ id: 'a', f: 4, d: 'cnhe' }, { id: 'b', f: 4, d: 'cnhe' }, { id: 's', f: 2, d: 's' }];
  assert.deepEqual(markAll({ a: 'e', b: 'n' }, quests), { done: { a: 'e', b: 'e', s: 's' }, n: 2 });
});

test('Favor: one press ticks, all found can be marked and undone, removing a character asks again', { skip }, async () => {
  const view = await open('favor');
  const first = view.all().find((x) => String(x.attrs['data-k']).startsWith('q:') && x.attrs['data-k'].endsWith(':e'));
  first.attrs.onclick();
  const ticks = () => Object.keys(view.stored().chars[0].done).length;
  assert.equal(ticks(), 1);
  assert.equal(view.find('mark-all'), undefined, 'not offered over the whole list');
  view.click('p:' + view.all().find((x) => String(x.attrs['data-k']).startsWith('p:')).attrs['data-k'].slice(2));
  view.click('mark-all');
  const marked = ticks();
  assert.ok(marked > 1);
  view.click('undo');
  assert.equal(ticks(), 1);
  view.click('all-patrons');
  view.click('char-drop');
  assert.equal(ticks(), 1);
  assert.match(textOf(view.find('char-drop')), /Press again to remove My character \(1 quest ticked\)/);
  view.click('char-drop');
  assert.equal(ticks(), 0);
  assert.deepEqual([...view.missing], []);
});

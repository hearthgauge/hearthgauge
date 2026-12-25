// The tree parts of the Character tab: what is buyable and why not, buying and giving back, the trees shown.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { mergeDictionaries, setDictionary } from '../../web/src/i18n.js';
import { textOf, walk, hasClass } from '../../web/src/vdom.js';
import createPart, { dependents, initials, maxed, poolUsed, reaperOrder, reasons, spentIn, symbolOf } from '../../web/src/desk/character/trees.js';
import { flush } from './desk_helpers.mjs';

const i18n = new URL('../../web/src/i18n/', import.meta.url);
setDictionary(mergeDictionaries(['en.json', ...readdirSync(i18n).filter((n) => /^en\.bench(\.[\w-]+)?\.json$/.test(n))].map((n) => JSON.parse(readFileSync(new URL(n, i18n), 'utf8')))));

const row = (id, x, y, extra = {}) => ({ id, n: 'Kensei: ' + id, x, y, tier: y, k: 1, c: [1], ...extra });
const KENSEI = { kind: 'class', n: 'Kensei', rows: [
  row('Core1', 0, 0), row('Core2', 1, 0, { pre: ['Core1'], s: 5 }),
  row('Boost', 0, 1, { s: 1, k: 3, c: [2], t: 'More boosts.' }), row('Focus', 1, 1, { s: 1, sel: [{ n: 'Focus: Axes', c: [1] }, { n: 'Focus: Bows', c: [1] }] }),
  row('Mastery', 1, 2, { s: 3, pre: ['Focus'] }), row('Peak', 0, 5, { s: 3 }),
] };
const OTHER = { kind: 'class', n: 'Stalwart Defender', rows: [{ ...row('Wall', 0, 5), n: 'Wall' }] };
const FILES = { 'ref-trees-index.json': { rows: [{ n: 'Kensei', file: 'k' }, { n: 'Stalwart Defender', file: 's' }] }, k: KENSEI, s: OTHER };
const files = { Kensei: { ...KENSEI, byId: new Map(KENSEI.rows.map((r) => [r.id, r])) }, 'Stalwart Defender': { ...OTHER, byId: new Map(OTHER.rows.map((r) => [r.id, r])) } };
const at = (id, ranks = 1, pick = null, tree = 'Kensei') => ({ tree, id, pick, ranks });

const nodes = (n, pred) => { const out = []; walk(n, (x) => { if (pred(x)) out.push(x); }); return out; };
const node = (v, id) => nodes(v, (x) => x.attrs['data-id'] === id)[0];
const key = (v, k) => nodes(v, (x) => x.attrs['data-k'] === k)[0];
const press = (v, id, k) => node(v, id).attrs.onkeydown({ key: k, preventDefault() {}, stopPropagation() {} });

function setup(entries = [], data = {}) {
  const value = { enhancements: entries, destinies: [], reaper: [] };
  const sent = [], said = [];
  const api = {
    key: 'enhancements', value, removed: [], busy: false, stale: false, error: '',
    data: { value, budgets: { enhancements: { spent: poolUsed(files, entries) || 0, of: 80 } }, problems: [], buy: {},
      trees: { enhancements: [{ tree: 'Kensei', group: 'class', open: true, why: '' }, { tree: 'Stalwart Defender', group: 'class', open: true, why: '' }, { tree: 'Harper Agent', group: 'universal', open: false, why: 'needs its unlock' }] }, ...data },
    set(patch) { api.value = { ...api.value, ...patch }; api.stale = true; }, load: async (n) => FILES[n], refresh() {}, say: (x) => said.push(x),
    edit: async (ask) => { sent.push(ask); return { removed: [{ label: 'Mastery' }] }; },
  };
  const part = createPart();
  const draw = async () => { for (let i = 0; i < 3; i++) { part.view(api); await flush(); } return part.view(api); };
  return { api, part, draw, sent, said };
}

test('reasons, points and what goes with a given back rank come from the game data', () => {
  assert.deepEqual(reasons(files, [], 'Kensei', KENSEI.rows[1]), ['Needs Core1 first.', 'Needs 5 points spent in this tree (0 now).']);
  assert.deepEqual(reasons(files, [at('Wall', 1, null, 'Stalwart Defender'), at('Boost', 2)], 'Kensei', KENSEI.rows[5]), ['Tier 5 is already taken in Stalwart Defender.']);
  const held = [at('Core1'), at('Focus', 1, 'Focus: Axes'), at('Boost'), at('Mastery')];
  assert.equal(spentIn(files, held, 'Kensei'), 5);
  assert.deepEqual(dependents(files, held, 'Kensei', 'Focus'), ['Mastery']);
  assert.deepEqual(dependents(files, held, 'Kensei', 'Mastery'), []);
  assert.equal(poolUsed(files, held), 5);
  assert.equal(symbolOf({ n: 'Ability I' }), 'ab');
  assert.equal(initials("Reed In The Wind"), 'RIW');
});

test('the trees are drawn, a click buys at once, what cannot be bought says why', async () => {
  const { api, part, draw, said } = setup();
  let v = await draw();
  assert.deepEqual(part.ask(api), { trees: ['Kensei', 'Stalwart Defender'] });
  assert.ok(hasClass(node(v, 'Core1'), 'can') && hasClass(node(v, 'Core2'), 'no'));
  assert.match(node(v, 'Core2').attrs['aria-label'], /Not yet: Needs Core1 first/);
  node(v, 'Core2').attrs.onclick();
  assert.equal(api.value.enhancements.length, 0);
  assert.match(said.at(-1), /was not bought/);
  node(v, 'Core1').attrs.onclick();
  assert.deepEqual(api.value.enhancements, [at('Core1')]);
  v = await draw();
  assert.match(textOf(v), /79 points left\. 1 of 80 spent/);
  press(v, 'Core1', '-');
  assert.deepEqual(api.value.enhancements, []);
});

test('the server says no: the element is not offered', async () => {
  const { draw } = setup([], { buy: { Kensei: {} } });
  const v = await draw();
  assert.ok(hasClass(node(v, 'Core1'), 'no'));
});

test('choices are listed in the panel under the tree, and one of them is bought', async () => {
  const { api, draw } = setup([at('Core1')]);
  let v = await draw();
  assert.deepEqual(nodes(v, (x) => hasClass(x, 'ch-tree')).map((x) => x.attrs['aria-label']), ['Kensei']);
  node(v, 'Focus').attrs.onclick();
  v = await draw();
  const panel = nodes(v, (x) => hasClass(x, 'ch-detail'))[0];
  assert.equal(nodes(panel, (x) => hasClass(x, 'ch-pick')).length, 1, 'nothing is laid over the tree');
  key(v, 'ch:tree:Kensei:Focus:Focus: Bows').attrs.onclick();
  assert.deepEqual(api.value.enhancements.at(-1), at('Focus', 1, 'Focus: Bows'));
});

test('giving back what others need asks the server and names them', async () => {
  const { draw, sent, said } = setup([at('Core1'), at('Focus', 1, 'Focus: Axes'), at('Boost'), at('Mastery')]);
  let v = await draw();
  node(v, 'Focus').attrs.oncontextmenu({ preventDefault() {} });
  await flush();
  assert.deepEqual(sent, [{ take: { tree: 'Kensei', id: 'Focus', pick: 'Focus: Axes' } }]);
  assert.match(said.at(-1), /Also given back: Mastery/);
  v = await draw();
  assert.match(textOf(v), /Giving it back also takes: Mastery/);
});

test('a tree is added, reset and removed; a closed one says why', async () => {
  const { api, draw } = setup([at('Core1')]);
  let v = await draw();
  key(v, 'ch:tree:add').attrs.onclick();
  v = await draw();
  assert.match(textOf(v), /Harper Agentneeds its unlock/);
  key(v, 'ch:tree:pick:Stalwart Defender').attrs.onclick();
  v = await draw();
  key(v, 'ch:tree:Kensei:reset').attrs.onclick();
  assert.deepEqual(api.value.enhancements, []);
  v = await draw();
  key(v, 'ch:tree:Kensei:remove').attrs.onclick();
  v = await draw();
  assert.deepEqual(nodes(v, (x) => hasClass(x, 'ch-tree')).map((x) => x.attrs['aria-label']), ['Stalwart Defender']);
});

test('on a touch screen the first tap shows an element and the second buys it', async () => {
  const s = setup();
  let v = await s.draw();
  const tap = () => { const n = node(v, 'Core1'); n.attrs.onpointerdown({ pointerType: 'touch' }); n.attrs.onpointerup(); n.attrs.onclick(); v = s.part.view(s.api); };
  tap();
  assert.equal(s.api.value.enhancements.length, 0);
  assert.match(textOf(v), /Core1/);
  assert.ok(key(v, 'ch:tree:Kensei:Core1:buy'));
  tap();
  assert.equal(s.api.value.enhancements.length, 1);
});

test('one point is said as one point', () => {
  assert.match(reasons(files, [], 'Kensei', files.Kensei.byId.get('Boost')).join(' '), /Needs 1 point spent/);
});

test('max rank takes what an element asks for first and stops at the points left', () => {
  const full = maxed(files, [at('Core1')], 'Kensei', KENSEI.rows[2], undefined, 80);
  assert.equal(full.ranks, 3);
  assert.deepEqual(full.entries.at(-1), at('Boost', 3));
  assert.equal(maxed(files, [at('Core1')], 'Kensei', KENSEI.rows[2], undefined, 5).ranks, 2, 'two ranks at 2 points each');
  const needs = maxed(files, [at('Core1'), at('Boost', 2)], 'Kensei', KENSEI.rows[4], undefined, 80);
  assert.deepEqual(needs.entries.slice(2).map((e) => [e.id, e.pick]), [['Focus', 'Focus: Axes'], ['Mastery', null]]);
  assert.equal(maxed(files, [], 'Kensei', KENSEI.rows[5], undefined, 80).ranks, 0, 'points spent in the tree are not spent blindly');
  assert.deepEqual(reaperOrder(['Dire Thaumaturge', 'Dread Adversary', 'Grim Barricade'], 'melee-thf')[0], 'Dread Adversary');
  assert.deepEqual(reaperOrder(['Dire Thaumaturge', 'Dread Adversary'], 'caster-cold')[0], 'Dire Thaumaturge');
});

test('closing the choices, or taking one, gives the focus back to the element of the tree', async () => {
  const { part, draw } = setup([at('Core1')]);
  await draw();
  let focused = '';
  globalThis.document = {
    querySelector: () => null,
    querySelectorAll: () => ['ch:tree:Kensei:Focus'].map((k) => ({ getAttribute: () => k, focus: () => { focused = k; }, scrollIntoView() {} })),
  };
  try {
    const open = async () => { focused = ''; press(await draw(), 'Focus', '+'); return draw(); };
    let v = await open();
    nodes(v, (x) => hasClass(x, 'ch-pick'))[0].attrs.onkeydown({ key: 'Escape', preventDefault() {}, stopPropagation() {} });
    assert.equal(focused, 'ch:tree:Kensei:Focus');
    v = await open();
    key(v, 'ch:tree:Kensei:Focus:Focus: Axes').attrs.onclick();
    assert.equal(focused, 'ch:tree:Kensei:Focus');
    v = await open();
    focused = '';
    key(v, 'ch:tree:Kensei:Focus:choices').attrs.onclick();
    v = await draw();
    key(v, 'ch:tree:Kensei:Focus:Focus: Bows').attrs.onclick();
    assert.equal(focused, 'ch:tree:Kensei:Focus', 'swapping one too');
  } finally { delete globalThis.document; }
});

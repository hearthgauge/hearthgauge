// The shopping list's rules (web/src/shopping): sources, the route, the order, the text to copy, and what is kept.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { arrangeInOrder, buildPlan, catalogue, closest, move, parseList, sourcesOf, splitMessages, toDiscord, toText } from '../../web/src/shopping/plan.js';
import { add, addThings, clean, newList, read, removeThing } from '../../web/src/shopping/store.js';
import { EXAMPLE } from '../../web/src/tools/shopping.js';

const quest = (n, q, p, extra = {}) => ({ n, l: 30, o: { s: 'quest', q, p, d: `${q}, end chest`, ...extra } });
const cat = catalogue({
  item: [
    quest('Alpha Ring', 'Into the Mists', 'Mists'),
    quest('Beta Belt', 'Into the Mists', 'Mists'),
    quest('Gamma Gem', 'Old Mill', 'Mists', { d: 'Old Mill, end chest, and Into the Mists end chest' }),
    quest('Raid Cloak', 'Big Raid', 'Vecna', { s: 'raid', r: 1 }),
    { n: 'Crafted Hat', o: { s: 'craft', d: 'Forge, Turn in 5 gems' } },
    { n: "Baker's Boots" },
    { n: 'Staff Bow', o: { s: 'raid', q: 'Relentless', p: 'Mists', d: 'Relentless, staff chests' } },
  ],
  augment: [{ n: 'Ruby', o: { d: 'Mists, any chest' } }],
  filigree: [{ n: 'Set: +1 Charisma', t: ['Set'] }],
}, { generations: { 1: { packs: ['Mists', 'Vecna'] }, '1 raid': { thread: 1 } }, names: { 'Set: +1 Charisma': ['1'] } });
const things = (...names) => names.map((name) => ({ name, n: 1 }));
const stops = (plan) => plan.sections.flatMap((s) => s.stops.map((x) => [x.place, x.rows.map((r) => r.name)]));

test('sources: the quest, the others its drop text names, the pack, the vendor', () => {
  const of = (name) => sourcesOf(cat, cat.byKey.get(name)).map((s) => s.type + ':' + s.place);
  assert.deepEqual(of('staff bow'), ['raid:Relentless']);
  assert.deepEqual(of('gamma gem'), ['quest:Old Mill', 'quest:Into the Mists']);
  assert.deepEqual(of('ruby'), ['pack:Mists']);
  assert.deepEqual(of('crafted hat'), ['craft:Forge']);
  assert.deepEqual(of('bakers boots'), ['unknown:']);
  assert.deepEqual(of('set: +1 charisma'), ['pack:Mists', 'pack:Vecna']);
  assert.deepEqual(sourcesOf(cat, undefined).map((s) => s.type), ['unknown']);
});

test('a saga reward is no quest to run, and quests no item carries are still places', () => {
  const made = catalogue({
    item: [quest('Pearl', 'Saltmarsh', 'Sinister', { d: 'Saltmarsh, any chest; or The Haunting (Epic) saga end reward' }),
      quest('Haunt Hat', 'The Haunting', 'Sinister'),
      quest('Thrall', 'ToEE: Air Node', 'Temple', { d: 'ToEE: Air Node, chest, ToEE: Water Node, chest, and Terminal Delirium, bonus chest' })],
  }, null, [{ n: 'Temple of Elemental Evil: Water Node', a: 'Temple' }, { n: 'Delirium', a: 'Free to Play' }]);
  const of = (name) => sourcesOf(made, made.byKey.get(name)).map((s) => s.place);
  assert.deepEqual(of('pearl'), ['Saltmarsh']);
  assert.deepEqual(of('thrall'), ['ToEE: Air Node', 'ToEE: Water Node']);
});

test('a pasted list: one name a line, bullets, counts and our own copy', () => {
  assert.deepEqual(parseList('Alpha Ring\n\n  Ruby x3 \r\nStaff (level 12)'), [{ name: 'Alpha Ring', n: 1 }, { name: 'Ruby', n: 3 }, { name: 'Staff (level 12)', n: 1 }]);
  const plan = buildPlan(cat, { things: [{ name: 'Alpha Ring', n: 2 }] });
  const copied = toText(plan, 'My list', { level: (n) => 'ML ' + n, section: (s) => s.pack, stop: (s) => s.place, hidden: 'Hidden' });
  assert.deepEqual(parseList(copied), [{ name: 'Alpha Ring', n: 2 }]);
});

test('the route takes the quest that gives several, and ticking moves nothing', () => {
  const list = things('Alpha Ring', 'Beta Belt', 'Gamma Gem', 'Crafted Hat', 'Nothing Known');
  const plan = buildPlan(cat, { things: list });
  assert.deepEqual(stops(plan), [['Into the Mists', ['Alpha Ring', 'Beta Belt', 'Gamma Gem']], ['Forge', ['Crafted Hat']], ['', ['Nothing Known']]]);
  assert.deepEqual(plan.sections.map((s) => s.key), ['p:Mists', 's:craft', 's:unknown']);
  const ticked = buildPlan(cat, { things: list, found: new Set(['alpha ring', 'beta belt']) });
  assert.deepEqual(stops(ticked), stops(plan));
  assert.deepEqual([ticked.total, ticked.left], [5, 3]);
});

test('owned things and hidden content are set apart', () => {
  const list = things('Alpha Ring', 'Raid Cloak', 'Gamma Gem');
  const plan = buildPlan(cat, { things: list, owned: new Set(['alpha ring']), hideRaids: true });
  assert.deepEqual(plan.owned.map((r) => r.name), ['Alpha Ring']);
  assert.deepEqual(plan.hidden.map((r) => r.name), ['Raid Cloak']);
  assert.equal(plan.left, 2);
  const none = buildPlan(cat, { things: list, notOwned: new Set(['Mists']) });
  assert.deepEqual(none.hidden.map((r) => r.name), ['Alpha Ring', 'Gamma Gem']);
  assert.deepEqual(none.packs, ['Mists', 'Vecna']);
});

test('the order chosen is kept and new stops fall in place', () => {
  const list = things('Alpha Ring', 'Raid Cloak', 'Crafted Hat');
  const plan = buildPlan(cat, { things: list, order: { sections: ['s:craft', 'p:Vecna'] } });
  assert.deepEqual(plan.sections.map((s) => s.key), ['s:craft', 'p:Mists', 'p:Vecna']);
  assert.deepEqual(arrangeInOrder(['a', 'b', 'c'], ['c', 'x', 'a']), ['b', 'c', 'a']);
  assert.deepEqual(move(['a', 'b', 'c'], 'c', -1), ['a', 'c', 'b']);
  assert.deepEqual(move(['a', 'b', 'c'], 'c', 'a'), ['c', 'a', 'b']);
  assert.deepEqual(move(['a', 'b'], 'a', -1), ['a', 'b']);
  assert.deepEqual(move(['a', 'b'], 'a', 'z'), ['a', 'b']);
});

const words = { level: (n) => 'ML ' + n, section: (s) => s.pack || s.type, stop: (s) => s.place, hidden: 'Hidden' };

test('text to copy: what is left only, Discord split at 2,000 characters', () => {
  const plan = buildPlan(cat, { things: [{ name: 'Alpha Ring', n: 2 }, ...things('Beta Belt')], found: new Set(['beta belt']) });
  assert.equal(toText(plan, 'My list', words), 'My list\n\n== Mists ==\nInto the Mists\n- Alpha Ring x2 (ML 30)');
  assert.deepEqual(toDiscord(plan, 'A *list*', words), ['**A \\*list\\***\n__**Mists**__\n*Into the Mists*\n- Alpha Ring x2 (ML 30)']);
  const parts = splitMessages([['a'.repeat(1500)], ['b'.repeat(400), 'c'.repeat(200)], ['d'.repeat(4500)]]);
  assert.ok(parts.every((p) => p.length <= 2000));
  assert.deepEqual(parts.map((p) => p.length), [1500, 601, 2000, 2000, 500]);
  const long = buildPlan(cat, { things: Array.from({ length: 300 }, (_, i) => ({ name: 'Unknown thing ' + i, n: 1 })) });
  const msgs = toDiscord(long, 'x', words);
  assert.ok(msgs.length > 1 && msgs.every((p) => p.length <= 2000));
  assert.equal(msgs.join('\n').split('- Unknown').length - 1, 300);
});

const memory = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k) }; };

test('add(): the way in for the workbench', () => {
  const store = memory();
  const first = add(['Alpha Ring', { name: 'Ruby', n: 2 }, 'alpha ring', ''], 'My build', { store });
  assert.deepEqual([first.added, first.saved], [2, true]);
  assert.equal(add(['Alpha Ring', 'Ruby'], 'My build', { store }).added, 0);
  assert.deepEqual(read(store).lists[0].things, [{ name: 'Alpha Ring', n: 2, from: 'My build' }, { name: 'Ruby', n: 2, from: 'My build' }]);
  add(['Beta Belt'], '', { list: 'Alt', store });
  const state = read(store);
  assert.deepEqual([state.lists.length, state.current], [2, state.lists[1].id]);
  assert.equal(add(['x'], '', { store: { getItem: () => null, setItem: () => { throw new Error('full'); } } }).saved, false);
});

test('what was stored is read with care, and a thing is removed with its tick', () => {
  for (const bad of [null, 'x', 5, { lists: 'x' }, { lists: [null, {}] }]) assert.equal(clean(bad).lists.length, 1);
  const state = clean({ lists: [{ id: 'a', things: [{ name: 'R', n: -1 }, { n: 1 }], found: [1, 'r'], order: null }], notOwned: 'x' });
  assert.deepEqual([state.lists[0].things, state.lists[0].found, state.notOwned], [[{ name: 'R', n: 1, from: '' }], ['r'], []]);
  const list = newList('n');
  addThings(list, 'Alpha Ring');
  list.found = ['alpha ring'];
  removeThing(list, 'alpha ring');
  assert.deepEqual([list.things, list.found], [[], []]);
});

const data = new URL('../../web/data/', import.meta.url);
test('on the site data: every filigree is placed and every data file stays under 60 KB gzip', { skip: !existsSync(new URL('shopping-filigrees.json', data)) }, () => {
  const json = (f) => JSON.parse(readFileSync(new URL(f, data), 'utf8'));
  const files = readdirSync(data);
  const rows = (prefix) => files.filter((f) => f.startsWith(prefix) && f.endsWith('.json')).flatMap((f) => json(f).rows);
  const real = catalogue({ item: rows('items-'), augment: rows('augments'), filigree: rows('filigrees') }, json('shopping-filigrees.json'));
  for (const [, e] of real.byKey) if (e.kind === 'filigree') assert.notEqual(sourcesOf(real, e)[0].type, 'unknown', e.row.n);
  // a filigree is of one generation: only raid ones are bought with Threads of Fate
  for (const [name, gens] of Object.entries(json('shopping-filigrees.json').names)) assert.equal(gens.length, 1, name);
  assert.deepEqual(json('shopping-filigrees.json').names['Angelic Wings: +2 Turn Undead Uses'], ['3']);
  assert.match(json('shopping-filigrees.json').source, /DDO Wiki.*CC BY-SA 2\.5/);
  assert.ok(gzipSync(readFileSync(new URL('shopping-filigrees.json', data))).length <= 60 * 1024);
});

test('a pasted line keeps its name when a count or a slot comes before it', () => {
  assert.deepEqual(parseList('1x Alpha Ring\n2 x Ruby\nRing: Beta Belt\nMain hand: 3x Staff\nSet: +1 Charisma'),
    [{ name: 'Alpha Ring', n: 1 }, { name: 'Ruby', n: 2 }, { name: 'Beta Belt', n: 1 }, { name: 'Staff', n: 3 }, { name: 'Set: +1 Charisma', n: 1 }]);
});

test('close names are offered for one that is not found', () => {
  assert.equal(closest(cat, 'Alpha Rnig')[0], 'Alpha Ring');
  assert.equal(closest(cat, 'raid cloak of doom and more')[0], 'Raid Cloak');
  assert.deepEqual(closest(cat, 'Zzzz Qqqq'), []);
});

test('a source text that names no known quest is another quest, never an unknown source', () => {
  const made = catalogue({ item: [{ n: 'Boots', o: { s: 'quest', d: 'The Lost Seekers, End reward' } }, { n: 'Robe', o: { s: 'quest', d: 'Legendary version of Epic Robe' } }] });
  const of = (name) => sourcesOf(made, made.byKey.get(name)).map((s) => [s.type, s.place]);
  assert.deepEqual(of('boots'), [['quest', 'The Lost Seekers']]);
  assert.deepEqual(of('robe'), [['quest', '']]);
  assert.deepEqual(buildPlan(made, { things: things('Boots') }).sections.map((s) => s.key), ['s:nopack']);
});

test('the example of the empty page is one quest of the site data', { skip: !existsSync(new URL('../../web/data/meta.json', import.meta.url)) }, () => {
  const dir = new URL('../../web/data/', import.meta.url);
  const item = readdirSync(dir).filter((f) => f.startsWith('items-')).flatMap((f) => JSON.parse(readFileSync(new URL(f, dir), 'utf8')).rows);
  const real = catalogue({ item });
  const plan = buildPlan(real, { things: EXAMPLE.map((name) => ({ name, n: 1 })) });
  assert.deepEqual([plan.sections.length, plan.sections[0].stops.length, plan.sections[0].stops[0].rows.length, plan.sections[0].type], [1, 1, 2, 'pack']);
});

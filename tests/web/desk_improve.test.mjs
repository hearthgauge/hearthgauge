// "Improve": filling the sockets and the round slot by slot (run.js), the panel's views, what is owned and the shopping list.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { h, toHTML, textOf } from '../../web/src/vdom.js';
import { extendDictionary } from '../../web/src/i18n.js';
import { createStore } from '../../web/src/desk/state.js';
import { allowed, bannable, broken, costly, fillRun, fillSteps, leftByReason, MAX_REQUESTS, roundRun, roundSlots, slotChanges, winners } from '../../web/src/desk/improve/run.js';
import { errorText, panelView } from '../../web/src/desk/improve/view.js';
import { isFiltering, owns } from '../../web/src/desk/slot/gear.js';
import { NOTHING_HIDDEN } from '../../web/src/desk/slot/model.js';
import { gearNames, lacking } from '../../web/src/desk/slot/own.js';
import { wantBtn } from '../../web/src/desk/slot/mark.js';
import { docFor, loadWords } from './desk_helpers.mjs';

const read = (p) => JSON.parse(readFileSync(new URL('../../web/src/i18n/' + p, import.meta.url), 'utf8'));
loadWords();
const words = read('en.bench.improve.json');
extendDictionary(words);
extendDictionary(read('en.bench.slot.json'));

const row = (name, dps_pct, more = {}) => ({ name, dps_pct, ehp_pct: 0, rules_ok: true, augments: [], source: { where: 'A quest', pack: '', raid: false }, ...more });
const catalogue = { Goggles: ['G1', 'G2'], Necklace: ['N1'], Weapon1: ['W1'] };
const itemsOf = async (slot) => (catalogue[slot] || []).map((n) => ({ n, l: 30, o: {} }));
const answer = (doc) => ({ ...doc, stats: { hp: { label: 'Hit Points', value: doc.gear.value.slots.Goggles?.item === 'G1' ? 500 : 1000, rows: [] } } });

// A store on a server that answers at once. rank(spec, gear) -> rows.
async function open(rank, more = {}) {
  const sent = [];
  const client = {
    async send(req) {
      sent.push(req);
      if (req.view === 'state') return answer(docFor(req));
      if (req.view === 'rank') return { kind: 'bench-rank', base: { dps: 1, ehp: 1 }, partial: false, cursor: null, rows: rank(req.rank, req.gear) };
      if (req.view === 'sets') return more.sets(req, sent.filter((x) => x.view === 'sets').length);
      if (req.view === 'fill') return more.fill(req, sent.filter((x) => x.view === 'fill').length);
      throw new Error(req.view);
    },
  };
  const store = createStore({ client, slotsDelayMs: 1e9, clock: { setTimeout: () => 0, clearTimeout() {} } });
  await store.open({ kind: 'example', id: 'x' });
  return { store, sent, ranks: () => sent.filter((x) => x.view === 'rank') };
}
const signal = () => new AbortController().signal;

test('the round: every unlocked slot, the largest gain put on, until a whole pass changes nothing; each step is one undo', async () => {
  const { store, ranks } = await open((spec, gear) => (spec.slot === 'Goggles' && gear?.slots.Goggles.item !== 'G2' ? [row('G1', 1), row('G2', 4)] : [row('Little', 0.1)]));
  store.setAims({ locks: ['Weapon1'], bans: ['N1'] });
  const out = await roundRun({ store, itemsOf, filter: {}, have: null, signal: signal() });
  assert.equal(out.status, 'done');
  assert.deepEqual(out.steps.map((s) => [s.slot, s.from, s.to]), [['Goggles', 'Old Goggles', 'G2']]);
  assert.equal(store.work.gear.slots.Goggles.item, 'G2');
  assert.ok(ranks().every((r) => r.rank.slot !== 'Weapon1'), 'a locked slot is not ranked');
  assert.ok(ranks().every((r) => r.rank.slot !== 'Necklace'), 'its only candidate is banned: not asked');
  store.undo();
  assert.equal(store.work.gear, null);
});

test('the round: a figure to keep refuses a step; the next row is tried', async () => {
  const { store } = await open((spec) => (spec.slot === 'Goggles' ? [row('G1', 5), row('G2', 2)] : []));
  store.setAims({ locks: ['Weapon1', 'Necklace'], keep: [{ stat: 'hp', min: 800 }] });
  const events = [];
  const out = await roundRun({ store, itemsOf, filter: {}, have: null, signal: signal(), onEvent: (e) => events.push(e) });
  assert.deepEqual(events.filter((e) => e.type === 'refused').map((e) => e.name)[0], 'G1');
  assert.deepEqual(out.steps.map((s) => s.to), ['G2']);
});

test('the round: thirty rankings at most, a stop, a change by hand and a refusal of the server end it; what was done stays', async () => {
  let n = 0;
  const endless = await open((spec) => (spec.slot === 'Goggles' || spec.slot === 'Necklace' ? [row('X' + ++n, 1)] : []));
  const out = await roundRun({ store: endless.store, itemsOf, filter: {}, have: null, signal: signal() });
  assert.equal(out.status, 'budget');
  assert.equal(endless.ranks().length, MAX_REQUESTS);

  const ctl = new AbortController();
  const stopped = await open(() => [row('S', 1)]);
  const a = await roundRun({ store: stopped.store, itemsOf, filter: {}, have: null, signal: ctl.signal, onEvent: (e) => { if (e.type === 'put') ctl.abort(); } });
  assert.deepEqual([a.status, a.steps.length, !!stopped.store.work.gear], ['stopped', 1, true]);

  const hand = await open(() => [row('S', 1)]);
  const b = await roundRun({ store: hand.store, itemsOf, filter: {}, have: null, signal: signal(), onEvent: (e) => { if (e.type === 'put') hand.store.without('Necklace'); } });
  assert.equal(b.status, 'changed');

  const limit = await open((spec) => { if (spec.slot !== 'Goggles') throw Object.assign(new Error('limit'), { code: 'rate_limited', reason: 'hour', retryAfter: 600 }); return [row('S', 1)]; });
  const c = await roundRun({ store: limit.store, itemsOf, filter: {}, have: null, signal: signal() });
  assert.deepEqual([c.status, c.steps.length, limit.store.work.gear.slots.Goggles.item], ['error', 1, 'S']);
  assert.match(errorText(c.error), /90 rankings and fills an hour.*10 minutes/);
});

test('only what I own, banned names and the filters of the Slot tab narrow what is ranked', async () => {
  const have = { has: (n) => n === 'G2' };
  const keep = allowed({ rare: true }, { own: true, bans: ['B'] }, have);
  assert.ok(keep({ n: 'G2', o: {} }));
  assert.ok(!keep({ n: 'G2', o: { c: 1 } }), 'rare chest left out');
  assert.ok(!keep({ n: 'G1', o: {} }), 'not owned');
  assert.ok(!allowed({}, { bans: ['b'] }, null)({ n: 'B' }), 'banned');
  const { store, ranks } = await open(() => []);
  store.setAims({ own: true, locks: ['Weapon1', 'Necklace'] });
  await roundRun({ store, itemsOf, filter: {}, have, signal: signal() });
  assert.deepEqual(ranks()[0].rank.only, ['G2']);
  assert.deepEqual(winners([row('a', 5, { rules_ok: false }), row('b', 0.2), row('c', 1), row('d', 3)], 'dps', ['d']).map((r) => r.name), ['c']);
  assert.deepEqual(winners([row('a', 9, { ehp_pct: -1 }), row('b', 0, { ehp_pct: 2 })], 'ehp').map((r) => r.name), ['b']);
});

test('the off hand a two-handed weapon holds is not ranked; a figure already under its minimum may not go lower', () => {
  const doc = { gear: { slots: [{ slot: 'Weapon1', item: 'Axe', weapon: { handed: 'two-handed' } }, { slot: 'Weapon2', item: '' }, { slot: 'Goggles', item: '' }] } };
  assert.deepEqual(roundSlots(doc), ['Weapon1', 'Goggles']);
  const at = (v) => ({ stats: { hp: { value: v } } });
  assert.equal(broken([{ stat: 'hp', min: 100 }], at(50), at(60)), null);
  assert.ok(broken([{ stat: 'hp', min: 100 }], at(50), at(40)));
  assert.ok(broken([{ stat: 'gone', min: 1 }], at(1), at(1)));
});

const gear = (augment) => ({ slots: { Goggles: { item: 'Old Goggles', augments: [{ name: augment, level: null, socket: 'Blue' }] } }, weapon_filigrees: [], artifact_filigrees: [] });
const part = (augment, computed, cursor) => ({ kind: 'bench-fill', goal: 'dps', base: { goal: 1 }, after: { goal: 2 }, gear: gear(augment), placed: [{ slot: 'Goggles', index: 0, name: augment, dps_pct: 3, ehp_pct: 0, step: 0 }], left_empty: [{ slot: 'Necklace', index: 0, why: 'Nothing fits.', why_code: 'nothing_fits' }], computed, of: 2, partial: !!cursor, cursor, notes: [] });
const augRows = [{ n: 'Ruby', l: 1 }, { n: 'Raid Ruby', l: 1, o: { r: 1 } }];

test('filling follows the cursor with the same request and puts the whole on as one change', async () => {
  const { store, sent } = await open(() => [], { fill: (req, n) => (n === 1 ? part('One', 1, 'abc') : part('Two', 2, null)) });
  const seen = [];
  const out = await fillRun({ store, rows: augRows, filter: {}, aims: { no_raid: true }, have: null, spec: { what: ['augment'], goal: 'dps', keep: true }, signal: signal(), onStep: (g) => seen.push(g.computed) });
  assert.deepEqual([out.status, out.applied, seen], ['done', true, [1, 2]]);
  const asked = sent.filter((x) => x.view === 'fill');
  assert.deepEqual(asked[0].fill, asked[1].fill);
  assert.deepEqual([asked[0].cursor, asked[1].cursor], [undefined, 'abc']);
  assert.deepEqual(asked[0].fill.only, ['Ruby']);
  assert.equal(store.work.gear.slots.Goggles.augments[0].name, 'Two');
  store.undo();
  assert.equal(store.work.gear, null);
});

test('filling: a limit keeps what was found; a change by hand keeps nothing; no name left asks nothing', async () => {
  const limit = await open(() => [], { fill: (req, n) => { if (n === 2) throw Object.assign(new Error('l'), { code: 'rate_limited', reason: 'hour' }); return part('One', 1, 'c'); } });
  const spec = { what: ['augment'], goal: 'dps', keep: true };
  const a = await fillRun({ store: limit.store, rows: augRows, filter: {}, aims: {}, have: null, spec, signal: signal() });
  assert.deepEqual([a.status, a.applied, limit.store.work.gear.slots.Goggles.augments[0].name], ['error', true, 'One']);
  const hand = await open(() => [], { fill: () => part('One', 1, null) });
  const b = await fillRun({ store: hand.store, rows: augRows, filter: {}, aims: {}, have: null, spec, signal: signal(), onStep: () => {} });
  assert.equal(b.status, 'done');
  const c = await fillRun({ store: hand.store, rows: augRows, filter: {}, aims: { own: true }, have: { has: () => false }, spec, signal: signal() });
  assert.equal(c.status, 'nothing');
  assert.equal(fillSteps([{ step: 0, name: 'a', dps_pct: 1 }, { step: 0, name: 'b', dps_pct: 0 }]).length, 1);
  assert.deepEqual(leftByReason([{ slot: 'A', index: 0, why: 'x' }, { slot: 'B', index: 1, why: 'x' }])[0].places.length, 2);
});

test('the panel: every control has a key of its own and every word is in the dictionary', () => {
  const doc = answer(docFor({ gear: null, conditions: {} }));
  const step = { slot: 'Goggles', from: 'Old', to: 'New', dps_pct: 2, ehp_pct: 0, source: { where: 'A quest', pack: '', raid: true } };
  const S = { what: { augment: true, filigree: true }, fillGoal: 'dps', keepFilled: true, ban: '', target: { stat: 'hp', min: '' }, open: { bans: true }, have: null, running: '', said: 'x', doc, mark: 'm',
    aims: { bans: ['B'], keep: [{ stat: 'hp', min: 1 }], locks: ['Goggles'] }, filter: { ...NOTHING_HIDDEN }, fill: { status: 'done', result: part('One', 2, null), goal: 'dps', base: doc, mark: 'm' },
    round: { status: 'done', steps: [step], log: [{ type: 'put', step }, { type: 'refused', slot: 'Goggles', name: 'G', stat: 'hp' }], before: doc, after: doc, mark: 'm' },
    gear: { slots: { Goggles: { item: 'New' } } } };
  const html = toHTML({ tag: 'div', attrs: {}, children: panelView(S).filter(Boolean) });
  assert.doesNotMatch(html, /desk\.[a-z]+\.[a-z_.]+/);
  const keys = [...html.matchAll(/data-k="([^"]*)"/g)].map((m) => m[1]);
  assert.equal(new Set(keys).size, keys.length, keys.join(' '));
  assert.match(html, /Add the new items to the shopping list/);
  assert.match(html, /raid/);
  assert.equal(html.split('New replaced Old').length, 2, 'a change is listed once');
  // the build changed since (an undo): no figures of the round, only what is still worn of it
  const later = toHTML({ tag: 'div', attrs: {}, children: panelView({ ...S, mark: 'other', gear: { slots: {} } }).filter(Boolean) });
  assert.match(later, /Still worn from it: 0 of 1 changes/);
  assert.doesNotMatch(later, /New replaced Old|Add the new items/);
  const source = ['run.js', 'view.js', 'index.js'].map((f) => readFileSync(new URL('../../web/src/desk/improve/' + f, import.meta.url), 'utf8')).join('\n');
  for (const [, key] of source.matchAll(/'(desk\.im\.[\w.]*\w)'/g)) assert.ok(key in words || key === 'desk.im.open', key);
  for (const k of ['fill.said.done', 'fill.said.stopped', 'fill.said.changed', 'fill.said.nothing', 'round.end.done', 'round.end.stopped', 'round.end.budget', 'round.end.changed', 'round.end.error']) assert.ok('desk.im.' + k in words, k);
});

test('a banned name must be one of the game data; else the closest are offered', () => {
  const names = ['Sailcloth Cloak', 'Sail', 'Ruby of Force'];
  assert.deepEqual(bannable(names, 'sailcloth cloak'), { name: 'Sailcloth Cloak', like: [] });
  assert.deepEqual(bannable(names, 'sail zzz'), { name: '', like: ['Sailcloth Cloak', 'Sail'] });
  assert.deepEqual(bannable(names, 'qqq'), { name: '', like: [] });
});

test('a run holds the slot scans whatever the page says of its own hold', async () => {
  const { store } = await open(() => []);
  store.holdSlots(true, 'run');
  store.setSlot('Goggles', { item: 'Z', augments: [] });
  await new Promise((ok) => setTimeout(ok, 0));
  store.holdSlots(false);                     // the page paints: its own hold, not the run's
  assert.equal(store.slots.why, 'run');
});

test('what is owned: the filter, the marks and what goes to the shopping list', () => {
  const own = { ...NOTHING_HIDDEN, mine: true, has: (n) => n === 'A' };
  assert.ok(isFiltering(own));
  assert.ok(!isFiltering({ ...NOTHING_HIDDEN, mine: true }), 'nothing imported narrows nothing');
  assert.ok(owns(own, { name: 'A', item: true }) && !owns(own, { name: 'B', item: false }));
  assert.equal(wantBtn(own.has, 'A'), null);
  assert.match(textOf(wantBtn(own.has, 'B')), /To the list/);
  const g = { slots: { Goggles: { item: 'G', augments: [{ name: 'Ruby' }, null, { name: 'Own socket choice' }] } }, weapon_filigrees: [{ name: 'F' }], artifact_filigrees: [] };
  assert.deepEqual(gearNames(g, new Map([['Ruby', {}]])), ['G', 'Ruby', 'F']);
  assert.equal(lacking({ slots: [{ item: 'A' }, { item: 'B' }] }, new Set(), own.has), 1);
  assert.equal(lacking({ slots: [{ item: 'A' }] }, new Set(), null), 0);
});

test('the panel still draws where the browser blocks storage (the getters themselves throw)', async () => {
  const names = ['localStorage', 'sessionStorage'];
  const was = names.map((n) => [n, Object.getOwnPropertyDescriptor(globalThis, n)]);
  for (const n of names) Object.defineProperty(globalThis, n, { configurable: true, get() { throw new Error('SecurityError'); } });
  try {
    const { mount } = await import('../../web/src/desk/improve/index.js');
    const { store } = await open(() => []);
    let drawn = null;
    mount({ addEventListener() {}, querySelector: () => null }, { store, doc: store.doc, render: (n, tree) => { drawn = tree; }, say() {}, helpers: {} });
    assert.match(toHTML(h('div', null, drawn)), /data-im="fill"/);
  } finally {
    for (const [n, d] of was) { if (d) Object.defineProperty(globalThis, n, d); else delete globalThis[n]; }
  }
});

// a row of view "sets": items for several slots
const plan = (set, dps_pct, ehp_pct, parts) => ({ set, count: parts.length, have: 0, bonus: ['+5 to something'], dps: 1, dps_pct, ehp_pct, sets_gained: [set + ' (2 pieces)'], sets_lost: [], note: '', note_codes: [],
  parts: parts.map(([slot, name]) => ({ slot, from: 'Old ' + slot, name, min_level: 30, augments: [], dropped: [], source: { where: 'A quest', pack: '', raid: false } })) });
const setItems = async (slot) => ({ Goggles: ['G1', 'G2'], Necklace: ['N1'] }[slot] || []).map((n) => ({ n, l: 30, o: {}, t: ['A Set'] }));
const setsAnswer = (rows, more = {}) => ({ kind: 'bench-sets', goal: 'dps', rows, items: 3, sets: 1, computed: 1, of: 1, partial: false, cursor: null, notes: [], ...more });

test('the round: once no single change helps, a set of several items is put on in one change, then the slots are walked again', async () => {
  const { store, sent, ranks } = await open(() => [], { sets: (req, n) => setsAnswer(n === 1 ? [plan('A Set', 5, -1, [['Goggles', 'G1'], ['Necklace', 'N1']])] : []) });
  store.setAims({ locks: ['Weapon1'], bans: ['G2'] });
  const events = [];
  const out = await roundRun({ store, itemsOf: setItems, filter: {}, have: null, signal: signal(), onEvent: (e) => events.push(e) });
  assert.equal(out.status, 'done');
  assert.deepEqual(out.steps.map((s) => [s.set, s.count, s.parts.map((p) => p.to)]), [['A Set', 2, ['G1', 'N1']]]);
  assert.deepEqual([store.work.gear.slots.Goggles.item, store.work.gear.slots.Necklace.item], ['G1', 'N1']);
  const asked = sent.filter((x) => x.view === 'sets');
  assert.equal(asked.length, 2, 'again once the set is on');
  assert.deepEqual([asked[0].sets.goal, asked[0].sets.locks, asked[0].sets.skip], ['dps', ['Weapon1'], ['G2']]);
  assert.equal(ranks().length, 3, 'the free slots before, and after it those with something left to try');
  assert.deepEqual(slotChanges(out.steps).map((s) => [s.slot, s.from, s.to, s.set]), [['Goggles', 'Old Goggles', 'G1', 'A Set'], ['Necklace', 'Old Necklace', 'N1', 'A Set']]);
  store.undo();
  assert.equal(store.work.gear, null, 'one undo');
});

test('the round: a set that takes more from the other figure than it brings, or goes under a figure to keep, is left off', async () => {
  assert.ok(costly({ dps_pct: 7, ehp_pct: -33 }, 'dps') && !costly({ dps_pct: 7, ehp_pct: -3 }, 'dps') && costly({ dps_pct: -9, ehp_pct: 4 }, 'ehp'));
  const rows = [plan('Glass', 7, -33, [['Goggles', 'G2'], ['Necklace', 'N1']]), plan('Low', 6, 0, [['Goggles', 'G1'], ['Necklace', 'N1']]), plan('Fine', 5, 0, [['Goggles', 'G2'], ['Necklace', 'N1']])];
  const { store } = await open(() => [], { sets: (req, n) => setsAnswer(n === 1 ? rows : []) });
  store.setAims({ keep: [{ stat: 'hp', min: 800 }] });
  const events = [];
  const out = await roundRun({ store, itemsOf: setItems, filter: {}, have: null, signal: signal(), onEvent: (e) => events.push(e) });
  assert.deepEqual(events.filter((e) => e.type === 'costly').map((e) => e.row.set), ['Glass']);
  assert.deepEqual(events.filter((e) => e.type === 'refused').map((e) => [e.name, e.stat]), [['Low', 'hp']]);
  assert.deepEqual(out.steps.map((s) => s.set), ['Fine']);
});

test('the round: the search for sets follows its cursor, and its refusal ends the round as done', async () => {
  const two = await open(() => [], { sets: (req, n) => (n === 1 ? setsAnswer([], { partial: true, cursor: 'more' }) : setsAnswer(n === 2 ? [plan('A Set', 5, 0, [['Goggles', 'G1']])] : [])) });
  const out = await roundRun({ store: two.store, itemsOf: setItems, filter: {}, have: null, signal: signal() });
  assert.equal(two.sent.filter((x) => x.view === 'sets')[1].cursor, 'more');
  assert.equal(out.steps.length, 1);
  const no = await open(() => [], { sets: () => { throw Object.assign(new Error('no'), { code: 'bad_request' }); } });
  const events = [];
  const end = await roundRun({ store: no.store, itemsOf: setItems, filter: {}, have: null, signal: signal(), onEvent: (e) => events.push(e) });
  assert.deepEqual([end.status, events.filter((e) => e.type === 'skip').length], ['done', 1]);
});

test('the round: rankings used up, a set is still put on, and the round says it had more to do', async () => {
  let n = 0;
  const { store, ranks } = await open((spec) => (spec.slot === 'Weapon1' ? [] : [row('X' + ++n, 1)]), { sets: () => setsAnswer([plan('A Set', 5, -1, [['Goggles', 'G1'], ['Necklace', 'N1']])]) });
  const out = await roundRun({ store, itemsOf: setItems, filter: {}, have: null, signal: signal() });
  assert.deepEqual([out.status, ranks().length, out.steps.at(-1).set, out.steps.filter((s) => s.set).length], ['budget', MAX_REQUESTS, 'A Set', 1]);
});

test('the round: a change refused before it started is not its failure', async () => {
  const { store } = await open(() => [], { sets: () => setsAnswer([]) });
  const after = Object.create(store, { error: { value: { code: 'bad_request' } } });
  assert.equal((await roundRun({ store: after, itemsOf: setItems, filter: {}, have: null, signal: signal() })).status, 'done');
});

test('the panel: a set put on is one line with its items, then each slot in the summary', () => {
  const doc = docFor({ gear: null, conditions: {} });
  const step = { slot: '', set: 'A Set', count: 2, dps_pct: 5, ehp_pct: -1, parts: [{ slot: 'Goggles', from: 'Old Goggles', to: 'G1', source: null }, { slot: 'Necklace', from: '', to: 'N1', source: null }] };
  const base = { what: {}, open: {}, target: { stat: 'hp', min: '' }, ban: '', filter: NOTHING_HIDDEN, aims: {}, doc, gear: doc.gear.value, mark: 'm' };
  const during = textOf(h('div', null, panelView({ ...base, running: 'round', round: { status: 'run', slot: '', asked: 3, steps: [step], log: [{ type: 'put', step }, { type: 'costly', row: plan('Glass', 7, -33, [['Goggles', 'G2']]) }] } })));
  assert.match(during, /Looking for sets that several items complete together/);
  assert.match(during, /A Set \(2 pieces\) put on, in one change/);
  assert.match(during, /Glass \(1 pieces\) left off/);
  const after = textOf(h('div', null, panelView({ ...base, running: '', round: { status: 'done', mark: 'm', before: doc, after: null, steps: [step], log: [] } })));
  assert.match(after, /G1 replaced Old Goggles/);
  assert.match(after, /N1 put on/);
  assert.match(after, /Put on for the set A Set, which gives:/);
});

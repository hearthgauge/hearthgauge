// "Complete a set": the names sent, the cursor, what a row puts on, the pane's views; the sets one piece away in a ranking.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { h, textOf, toHTML } from '../../web/src/vdom.js';
import { extendDictionary } from '../../web/src/i18n.js';
import { docFor, loadWords } from './desk_helpers.mjs';

globalThis.document = globalThis.document || { createElement: () => ({}), getElementById: () => null };
const { findSets, setNames, withSet } = await import('../../web/src/desk/slot/setrun.js');
const { plansView } = await import('../../web/src/desk/slot/setplan.js');
const { rankView } = await import('../../web/src/desk/slot/rank.js');
loadWords();
extendDictionary(JSON.parse(readFileSync(new URL('../../web/src/i18n/en.bench.slot.json', import.meta.url), 'utf8')));

const doc = docFor({ gear: null, conditions: {} });
const source = { where: 'A quest', pack: '', raid: false };
const part = (slot, name, from = '') => ({ slot, from, name, min_level: 30, augments: [{ name: 'Ruby', level: null, socket: 'Red' }], dropped: [], source });
const row = (set, dps_pct, ehp_pct = 0, parts = [part('Goggles', 'G1', 'Old Goggles'), part('Necklace', 'N1')]) => ({ set, count: 3, have: 1, bonus: ['+5 to Strength'], parts, dps: 1, dps_pct, ehp_pct, sets_gained: [set + ' (3 pieces)'], sets_lost: ['Other (2 pieces)'], note: '', note_codes: [] });
const answer = (rows, more = {}) => ({ goal: 'dps', rows, items: 40, sets: 7, computed: 5, of: 9, partial: false, cursor: null, notes: [], ...more });
const P = (more = {}) => ({ status: 'done', goal: 'dps', result: null, error: '', nothing: false, seconds: 0, ahead: 0, ...more });
const show = (p, more = {}) => h('div', null, plansView(p, { doc, min: 22, stale: false, ...more }));

test('the names: only items of a set the build can wear, in the slots left free, less what the filters leave out', async () => {
  const rows = { Goggles: [{ n: 'G1', l: 30, t: ['S'] }, { n: 'G2', l: 30 }, { n: 'G3', l: 10, t: ['S'] }], Necklace: [{ n: 'N1', l: 30, t: ['S'] }, { n: 'N2', l: 30, t: ['S'] }, { n: 'N3', l: 30, t: ['S'] }], Weapon1: [{ n: 'W1', l: 30, t: ['S'] }] };
  const got = await setNames(doc, { min: 22, locks: ['Weapon1'], itemsOf: async (slot) => rows[slot] || [], keep: (r) => r.n !== 'N2' });
  assert.deepEqual([got.spec, got.left, got.out], [{ skip: ['N2'] }, 3, 1]);
});

test('the search follows the cursor, keeps the rows of every answer in order, and stops with the build', async () => {
  const asked = [];
  const store = { query: async (view, extra) => { asked.push([view, extra.cursor]); return asked.length === 1 ? answer([row('A', 2)], { partial: true, cursor: 'c' }) : answer([row('B', 5)]); } };
  const seen = [];
  const got = await findSets({ store, spec: { goal: 'dps' }, signal: new AbortController().signal, onStep: (r) => seen.push(r.rows.length) });
  assert.deepEqual([asked, seen, got.requests, got.result.rows.map((r) => r.set)], [[['sets', undefined], ['sets', 'c']], [1, 2], 2, ['B', 'A']]);
  asked.length = 0;
  assert.equal((await findSets({ store, spec: { goal: 'dps' }, signal: new AbortController().signal, go: () => false })).result, null);
  assert.equal(asked.length, 1);
});

test('a row puts all its items on, with their augments, and leaves the rest of the gear', () => {
  const gear = { slots: { Goggles: { item: 'Old', augments: [] }, Cloak: { item: 'C', augments: [] } }, weapon_filigrees: [], artifact_filigrees: [] };
  const next = withSet(gear, row('A', 2));
  assert.deepEqual([next.slots.Goggles.item, next.slots.Necklace.item, next.slots.Cloak.item, next.slots.Goggles.augments[0].name], ['G1', 'N1', 'C', 'Ruby']);
  assert.equal(gear.slots.Goggles.item, 'Old');
});

test('the pane: what each set brings, its items, and a key for all of them; one that brings nothing is not shown', () => {
  const view = show(P({ result: answer([row('A Set', 5, -34), row('Flat', 0.1)]) }));
  const text = textOf(view);
  assert.match(text, /A Set 3 pieces, 1 worn now/);
  assert.match(text, /replaces Old Goggles/);
  assert.match(text, /At 3 pieces: \+5 to Strength/);
  assert.match(text, /-34|−34/);
  assert.match(text, /Put these 2 items on/);
  assert.doesNotMatch(text, /Flat/);
  assert.equal((toHTML(view).match(/data-gs="put"/g) || []).length, 1);
  assert.match(toHTML(view), /aria-label="Put these 2 items on: A Set"/, 'the name a voice says is the one written');
  assert.match(toHTML(view), /data-id="A Set\|3\|Goggles G1\|Necklace N1"/, 'a key is that of its set, whatever its place');
  const stale = show(P({ result: answer([row('A Set', 5)]) }), { stale: true });
  assert.doesNotMatch(toHTML(stale), /data-gs="put"/, 'figures of another gear put nothing on');
  assert.match(textOf(stale), /Computed before your last change/);
});

test('the pane: before, during, nothing found, stopped, refused', () => {
  assert.match(textOf(show(P({ status: 'idle' }))), /Find sets/);
  const run = show(P({ status: 'run', result: answer([], { partial: true, cursor: 'c' }) }));
  assert.match(toHTML(run), /<progress[^>]*max="9"[^>]*value="5"|<progress[^>]*value="5"[^>]*max="9"/);
  assert.match(textOf(run), /Stop/);
  assert.match(textOf(show(P({ result: answer([]) }))), /No set brings 0\.3 % or more/);
  assert.match(textOf(show(P({ result: answer([], { partial: true, cursor: 'c' }) }))), /Nothing found before it stopped/);
  assert.match(textOf(show(P({ nothing: true }))), /leave no item of a set/);
  assert.match(textOf(show(P({ error: 'No.' }))), /No\./);
});

test('a ranking says which bonus one more piece would reach', () => {
  const r = { name: 'N', dps: 1, dps_pct: 4, ehp_pct: 0, min_level: 30, note: '', rules_ok: true, sets_gained: [], sets_lost: [], sets_next: ['A Set (3 pieces)'], source };
  const text = textOf(h('div', null, rankView({ rows: [r], notes: [], priced: 1, screened: 1, computed: 1, of: 1, partial: false }, { stale: false, hidden: 0, left: null, out: 0, caption: 'c', doc })));
  assert.match(text, /One more piece: A Set 3 pieces/);
});

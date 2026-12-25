// Sagas: a tick shared between sagas, new runs, the quests of a session and the published lists.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as chars from '../../web/src/sagas/chars.js';
import { existsSync, readFileSync } from 'node:fs';
import { TIERS, cleanRecord, counts, doneIn, find, levels, newRun, sagasOf, session, tick, togglePlan } from '../../web/src/sagas/sagas.js';

const DATA = {
  sagas: [{ id: 'x', name: 'X', tier: 'heroic', quests: ['a', 'b'] }, { id: 'y', name: 'Y', tier: 'heroic', quests: ['b', 'c'] }],
  quests: [{ id: 'a', name: 'A', level: 3 }, { id: 'b', name: 'B', level: 5 }, { id: 'c', name: 'C', level: 2 }],
};
const [x, y] = DATA.sagas;

test('a shared quest is ticked once and counts for every saga that has it', () => {
  const r = tick(cleanRecord({}), 'x', ['b'], true);
  assert.deepEqual([doneIn(r, x), doneIn(r, y)], [1, 1]);
  assert.deepEqual(tick(r, 'y', ['b'], true), r, 'ticking what already counts changes nothing');
  assert.equal(doneIn(tick(r, 'y', ['b'], false), x), 0);
});

test('a new run empties one saga and leaves the others; a later tick counts again', () => {
  let r = tick(cleanRecord({}), 'x', x.quests, true);
  r = newRun(r, 'x');
  assert.deepEqual([doneIn(r, x), doneIn(r, y)], [0, 1]);
  r = tick(r, 'x', ['b'], true);
  assert.deepEqual([counts(r, 'x', 'b'), counts(r, 'y', 'b'), counts(r, 'x', 'a')], [true, true, false]);
});

test('the session lists the quests left, those advancing most sagas first, then by level', () => {
  let r = togglePlan(togglePlan(cleanRecord({}), 'x', true), 'y', true);
  let s = session(DATA, r);
  assert.deepEqual(s.queue.map((q) => [q.quest.id, q.needs.length]), [['b', 2], ['c', 1], ['a', 1]]);
  assert.deepEqual([[...s.left], s.shared], [[['x', 2], ['y', 2]], 1]);
  s = session(DATA, tick(r, 'x', ['b'], true));
  assert.deepEqual(s.queue.map((q) => q.quest.id), ['c', 'a']);
  assert.deepEqual(session(DATA, togglePlan(togglePlan(r, 'x', false), 'y', false)).queue, []);
});

test('the sagas of a quest and the levels of a saga', () => {
  assert.deepEqual(sagasOf(DATA, 'b').map((s) => s.id), ['x', 'y']);
  assert.deepEqual([levels(DATA, x), levels(DATA, y)], ['3-5', '2-5']);
});

test('a stored record of any shape is read safely, and the numbering goes on after it', () => {
  assert.deepEqual(cleanRecord({ done: 'x', since: null, seq: 'a', plan: 3 }), { done: {}, since: {}, seq: 0, plan: [] });
  const r = cleanRecord({ done: { a: 7, b: -1 }, since: { x: 9 }, seq: 2, plan: ['x', 'x', 1] });
  assert.deepEqual(r, { done: { a: 7 }, since: { x: 9 }, seq: 9, plan: ['x'] });
  assert.equal(chars.normalise(null, cleanRecord, 'One').chars[0].seq, 0);
});

test('the search reads saga names, quest names and who gives the reward, within a tier', () => {
  const data = { ...DATA, sagas: DATA.sagas.map((s, i) => ({ ...s, giver: ['Ann', 'Bob'][i] })) };
  const ids = (tier, word) => find(data, tier, (text) => text.includes(word)).map((s) => s.id);
  assert.deepEqual([ids('', 'B'), ids('', 'C'), ids('heroic', 'Ann'), ids('epic', '')], [['x', 'y'], ['y'], ['x'], []]);
});

const file = new URL('../../web/data/sagas.json', import.meta.url);
test('the published lists: every quest known, levels as the wiki gives them, source and licence said', { skip: existsSync(file) ? false : 'web/data is not in this copy' }, () => {
  const data = JSON.parse(readFileSync(file, 'utf8'));
  assert.match(data.source, /ddowiki\.com.*oldid=\d+.*CC BY-SA 2\.5/);
  const ids = new Set(data.quests.map((q) => q.id));
  assert.equal(ids.size, data.quests.length);
  assert.equal(new Set(data.sagas.map((s) => s.id)).size, data.sagas.length);
  assert.deepEqual(TIERS.map((t) => data.sagas.filter((s) => s.tier === t).length), [14, 7, 10]);
  for (const s of data.sagas) {
    assert.ok(s.giver && s.quests.length >= 8 && s.quests.every((q) => ids.has(q)), s.id);
    if (s.xp) assert.equal(s.xp.length, 4, s.id);
  }
  // the page has the heroic lists of these two the wrong way round
  const of = (id) => data.sagas.find((s) => s.id === id);
  assert.deepEqual([levels(data, of('perils-of-cormyr-heroic')), levels(data, of('honor-of-the-huntsilvers-heroic'))], ['15-19', '16-19']);
});

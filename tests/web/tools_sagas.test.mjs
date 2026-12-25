// Sagas: a tick shared between sagas, new runs, the quests of a session and the sagas the player writes.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as chars from '../../web/src/sagas/chars.js';
import { addQuests, addSaga, cleanOwn, cleanRecord, counts, doneIn, dropQuest, dropSaga, levels, newRun, questList, sagasOf, session, tick, togglePlan } from '../../web/src/sagas/sagas.js';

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

test('a quest of two tiers is two quests, each with its own level and name', () => {
  const list = questList([{ id: 'a', n: 'A', a: 'P', l: [7, 25], epic: 'A again' }, { id: 'b', n: 'B', a: 'P', l: [32] }]);
  assert.deepEqual(list.map((q) => [q.id, q.level, q.name]),
    [['a-heroic', 7, 'A'], ['a-epic', 25, 'A again'], ['b-epic', 32, 'B'], ['b-legendary', 32, 'B']]);
});

test('the player writes a saga: added, filled, trimmed, deleted; a damaged one is left out', () => {
  let own = addSaga([], '  First ', 'epic');
  assert.deepEqual(own, [{ id: 'my-1', name: 'First', tier: 'epic', quests: [] }]);
  assert.equal(addSaga(own, ' ', 'epic'), own);
  assert.equal(addSaga(own, 'X', 'mythic'), own);
  own = addQuests(addSaga(own, 'Second', 'epic'), 'my-2', ['q', 'r', 'q']);
  assert.deepEqual(dropQuest(own, 'my-2', 'q')[1].quests, ['r']);
  assert.deepEqual(dropSaga(own, 'my-1').map((s) => s.id), ['my-2']);
  assert.equal(addSaga(dropSaga(own, 'my-1'), 'Third', 'heroic')[1].id, 'my-3');
  assert.deepEqual(cleanOwn([null, { id: 'my-1', tier: 'no' }, ...own, own[0]]), own);
  assert.deepEqual(cleanOwn('x'), []);
});

test('removing a character keeps the sagas the player wrote', () => {
  const state = { ...chars.add(chars.normalise(null, cleanRecord, 'One'), 'Two', cleanRecord), own: addSaga([], 'S', 'epic') };
  assert.equal(chars.drop(state, cleanRecord, 'One').own.length, 1);
});

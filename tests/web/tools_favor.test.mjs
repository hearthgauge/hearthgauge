// Favor and the list of characters: values per difficulty, totals, the shortest list to a threshold, the data file.
import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import * as chars from '../../web/src/sagas/chars.js';
import { cleanDone, mark, max, nextTier, plan, runAt, totals, value } from '../../web/src/favor/favor.js';

const q = (id, f, extra = {}) => ({ id, n: id, p: 'House A', a: 'Pack', f, l: [5], d: 'cnhe', ...extra });
const QUESTS = [q('a', 3), q('b', 5), q('c', 4, { l: [2] }), q('d', 4, { l: [9], a: 'Other' }), q('r', 6, { raid: 1 }),
  q('solo', 2, { d: 's' }), q('z', 5, { p: 'House B' })];

test('Casual drops the fraction, Hard and Elite multiply, a solo quest gives its base', () => {
  assert.deepEqual([...'cnhe'].map((d) => value(q('x', 5), d)), [2, 5, 10, 15]);
  assert.equal(value(q('x', 5), ''), 0);
  assert.equal(value(q('s', 2, { d: 's' }), 's'), 2);
  assert.equal(max(q('s', 2, { d: 's' })), 2);
  assert.equal(value(q('c', 5, { d: 'c' }), 'e'), 0);
});

test('a quest is run at the highest difficulty it has up to the one asked', () => {
  assert.equal(runAt(q('x', 1), 'h'), 'h');
  assert.equal(runAt(q('x', 1, { d: 'n' }), 'e'), 'n');
  assert.equal(runAt(q('x', 1, { d: 'e' }), 'h'), null);
  assert.equal(runAt(q('x', 1, { d: 's' }), 'c'), 's');
});

test('totals count each quest once, at what it was done on', () => {
  const s = totals(QUESTS, { a: 'e', b: 'n', z: 'h', gone: 'e' });
  assert.deepEqual(s.by.get('House A'), { have: 14, max: 9 + 15 + 12 + 12 + 18 + 2 });
  assert.deepEqual(s.total, { have: 24, max: 68 + 15 });
  assert.equal(nextTier([{ at: 0 }, { at: 24 }, { at: 40 }], 24).at, 40);
  assert.equal(nextTier([{ at: 10 }], 24), null);
});

test('the list takes the largest gains first, so no shorter one reaches the threshold', () => {
  const got = plan(QUESTS, { b: 'h' }, { patron: 'House A', target: 40 });
  assert.equal(got.have, 10);
  assert.deepEqual(got.picks.map((x) => [x.quest.id, x.gain]), [['r', 18], ['c', 12]]);
  assert.deepEqual([got.after, got.need, got.reached], [40, 30, true]);
  // no other single quest reaches it: the gain still needed is above the largest gain
  assert.ok(got.need > got.picks[0].gain);
});

test('the choices narrow the list: level, raids, packs, difficulty; what cannot be reached is said', () => {
  const got = plan(QUESTS, {}, { patron: 'House A', target: 100, difficulty: 'n', level: 5, raids: false, skip: ['Other'] });
  assert.deepEqual(got.picks.map((x) => [x.quest.id, x.run]), [['b', 'n'], ['c', 'n'], ['a', 'n'], ['solo', 's']]);
  assert.equal(got.reached, false);
  assert.equal(got.after, 14);
  assert.equal(plan(QUESTS, {}, { patron: null, target: 15 }).picks.length, 1);
  assert.deepEqual(plan(QUESTS, {}, { patron: 'House A', target: 0 }).picks, []);
});

test('a stored value of any shape becomes a usable list of characters', () => {
  const first = 'My character';
  for (const raw of [null, 3, 'x', [], { chars: 'no' }, { chars: [null, { id: -1 }] }]) {
    assert.deepEqual(chars.normalise(raw, cleanDone, first), { v: 1, chars: [{ id: 1, name: first, done: {} }], cur: 1 });
  }
  const s = chars.normalise({ cur: 9, chars: [{ id: 2, name: ' ', done: { a: 'e', b: 'q', c: 5 } }, { id: 2 }] }, cleanDone, first);
  assert.deepEqual(s, { v: 1, chars: [{ id: 2, name: first, done: { a: 'e' } }], cur: 2 });
});

test('characters are added, renamed, chosen and removed, each with its own ticks', () => {
  let s = chars.normalise(null, cleanDone, 'One');
  s = chars.change(s, (c) => ({ ...c, done: mark(c.done, 'a', 'e') }));
  s = chars.add(s, 'Two', cleanDone);
  assert.deepEqual([s.cur, chars.current(s).done], [2, {}]);
  s = chars.rename(s, '  Deux  ');
  assert.equal(chars.current(s).name, 'Deux');
  assert.deepEqual(chars.current(chars.select(s, 1)).done, { a: 'e' });
  s = chars.drop(s, cleanDone, 'One');
  assert.deepEqual([s.cur, s.chars.length], [1, 1]);
  assert.deepEqual(chars.drop(s, cleanDone, 'One').chars, [{ id: 1, name: 'One', done: {} }]);
  assert.deepEqual(mark({ a: 'e' }, 'a', ''), {});
});

const file = new URL('../../web/data/favor.json', import.meta.url);
test('the published table: one row per quest, a known patron, rising thresholds, its source, under 60 KB gzip', { skip: !existsSync(file) }, () => {
  const d = JSON.parse(readFileSync(file, 'utf8'));
  assert.match(d.source, /DDOBuilderV2.*CC BY-SA 2\.5/);
  assert.ok(gzipSync(readFileSync(file), { level: 9 }).length <= 60 * 1024);
  const patrons = new Set(d.patrons.map((p) => p.n));
  assert.equal(new Set(d.quests.map((x) => x.id)).size, d.quests.length);
  for (const x of d.quests) assert.ok(patrons.has(x.p) && x.f > 0 && /^(s|c?n?h?e?)$/.test(x.d) && x.d && x.l.length, x.n);
  for (const tiers of [d.total, ...d.patrons.map((p) => p.tiers)]) assert.ok(tiers.every((x, i) => !i || x.at > tiers[i - 1].at));
  // no reward above all the favor its quests can give, and no note of the source's authors
  for (const p of d.patrons) {
    const most = d.quests.filter((x) => x.p === p.n).reduce((n, x) => n + max(x), 0);
    assert.ok(p.tiers.every((x) => x.at <= most), p.n);
    assert.ok(p.tiers.every((x) => !/assumed|verification/i.test(x.gives)), p.n);
  }
  // one quest of the game, three level versions in the source
  const da = d.quests.filter((x) => x.n.startsWith('Devil Assault'));
  assert.deepEqual(da.map((x) => [x.n, x.d, max(x)]), [['Devil Assault', 'nhe', 15]]);
});

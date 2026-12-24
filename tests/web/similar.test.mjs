// Lot C: "Builds like this one" (contracts/match-key.md section 5): no score, at most 3, fresh first.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { fixtureKb } from './helpers.mjs';
import { similarBuilds, mainClass, sameRace } from '../../web/src/similar.js';

const rows = () => fixtureKb('index').builds;
const byId = (id) => rows().find((r) => r.id === id);
const row = (id, over = {}) => ({ id, match_key: 'human|barbarian:20', classes: [{ name: 'Barbarian', levels: 20 }], fresh: true, last_touched: '2026-11-01', ...over });

test('the fixture pairs give the expected lists', () => {
  for (const p of fixtureKb('pairs').pairs) {
    assert.deepEqual(similarBuilds(byId(p.kb_id), rows()).map((r) => r.id), p.similar, p.report);
  }
});

test('the row itself is excluded; another race, class or level gap is not similar', () => {
  const ref = row('00000001');
  const list = [ref, row('00000002'), row('00000003', { match_key: 'elf|barbarian:20' }), row('00000004', { classes: [{ name: 'Fighter', levels: 20 }] }),
    row('00000005', { classes: [{ name: 'Barbarian', levels: 17 }] }), row('00000006', { classes: [{ name: 'Barbarian', levels: 18 }] })];
  assert.deepEqual(similarBuilds(ref, list).map((r) => r.id), ['00000002', '00000006']);
});

test('order: fresh first, then the latest touch (unknown date last), then the id; at most 3', () => {
  const ref = row('00000000');
  const list = [row('0000000a', { fresh: false, last_touched: '2026-12-01' }), row('0000000b', { last_touched: null }), row('0000000c', { last_touched: '2026-10-01' }),
    row('0000000d', { last_touched: '2026-11-20' }), row('0000000e', { last_touched: '2026-11-20' })];
  assert.deepEqual(similarBuilds(ref, list).map((r) => r.id), ['0000000d', '0000000e', '0000000c']);
  assert.deepEqual(similarBuilds(ref, list, 5).map((r) => r.id), ['0000000d', '0000000e', '0000000c', '0000000b', '0000000a']);
});

test('no figure of the model is read: the result is the same when scores are added or removed', () => {
  const ref = row('00000000');
  const plain = [row('00000002'), row('00000003')];
  const scored = plain.map((r, i) => ({ ...r, score: 100 - i, group: 3 - i, rank: i }));
  assert.deepEqual(similarBuilds(ref, scored).map((r) => r.id), similarBuilds(ref, plain).map((r) => r.id));
  const src = readFileSync(fileURLToPath(new URL('../../web/src/similar.js', import.meta.url)), 'utf8');
  assert.doesNotMatch(src.replace(/\/\/.*$/gm, ''), /\.(score|rank|group|dps)\b/);
});

test('main class and race helpers', () => {
  assert.deepEqual(mainClass([{ name: 'Rogue', levels: 6 }, { name: 'Fighter', levels: 14 }]), { name: 'fighter', levels: 14 });
  assert.deepEqual(mainClass([{ name: 'Rogue', levels: 10 }, { name: 'Bard', levels: 10 }]), { name: 'bard', levels: 10 });
  assert.equal(mainClass([]), null);
  assert.equal(similarBuilds({ id: 'x', classes: [] }, rows()).length, 0);
  assert.ok(sameRace('dhampir', 'dhampir dark bargainer') && sameRace('dhampir dark bargainer', 'dhampir'));
  assert.ok(!sameRace('dhamp', 'dhampir') && !sameRace('elf', 'half-elf'));
});

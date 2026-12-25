// The row of a file that holds several lives, builds or gear sets.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { setDictionary } from '../../web/src/i18n.js';
import { textOf, walk } from '../../web/src/vdom.js';
import { nextPick, pickView, placeOf } from '../../web/src/desk/pick/view.js';

setDictionary(JSON.parse(readFileSync(new URL('../../web/src/i18n/en.bench.pick.json', import.meta.url), 'utf8')));

const b = (race, level) => ({ name: '', race, classes: [{ name: 'Barbarian', levels: 20 }], level });
const contents = { lives: [{ name: 'Two-Hander', builds: [b('Human', 30), b('Human', 20)] }, { name: '', builds: [b('Dwarf', 30)] }],
  gear_sets: ['Standard', 'Other', 'Other'], pick: { life: 0, build: 1, gear_set: 'Standard' } };
const selects = (nodes) => { const out = {}; for (const n of nodes) walk(n, (x) => { if (x.tag === 'select') out[x.attrs['data-pick']] = x.children.filter(Boolean).map(textOf); }); return out; };

test('lives, builds and gear sets by name or number, with what each build is', () => {
  const s = selects(pickView(contents, undefined));
  assert.deepEqual(s.life, ['1. Two-Hander, Human Barbarian 20, level 30', 'Life 2, Dwarf Barbarian 20, level 30']);
  assert.equal(s.build[1], 'Build 2: Human Barbarian 20, level 20');
  assert.deepEqual(s.set, ['Standard', 'Other', 'Other']);
  assert.deepEqual(pickView(null), []);
});

test('a life or build with no class is marked and cannot be picked; so is the gear set on screen with no item', () => {
  const empty = { name: '', race: 'Human', classes: [], level: 1 };
  const nodes = pickView({ ...contents, lives: [...contents.lives, { name: 'Alt', builds: [empty] }] }, undefined, { bare: true });
  const s = selects(nodes);
  assert.equal(s.life[2], '3. Alt (empty)');
  assert.equal(s.set[0], 'Standard (empty)');
  const off = [];
  for (const n of nodes) walk(n, (x) => { if (x.tag === 'option' && x.attrs.disabled) off.push(textOf(x)); });
  assert.deepEqual(off, ['3. Alt (empty)']);
});

test('a choice: a life forgets the build and set, a shared set name is sent as its number', () => {
  assert.deepEqual(nextPick(contents, undefined, 'life', 1), { life: 1 });
  assert.deepEqual(nextPick(contents, { life: 1 }, 'build', 0), { life: 1, build: 0 });
  assert.deepEqual(nextPick(contents, undefined, 'gear_set', 0), { life: 0, build: 1, gear_set: 'Standard' });
  assert.deepEqual(nextPick(contents, undefined, 'gear_set', 2), { life: 0, build: 1, gear_set: 2 });
  assert.equal(placeOf(contents, { life: 0, build: 1, gear_set: 2 }).set, 2);
});

test('while another build is computed its gear sets are not listed; the notes are said when they apply', () => {
  const s = pickView(contents, { life: 1 }, { changes: true, elsewhere: true });
  assert.equal(selects(s).set, undefined);
  assert.equal(selects(s).build, undefined);
  assert.match(textOf(s[0]), /Dwarf Barbarian 20, level 30/);      // said by the life chosen
  assert.match(textOf(s[0]), /Undo brings them back/);
  assert.match(textOf(s[0]), /Overview and Leveling/);
  assert.doesNotMatch(textOf(pickView(contents, undefined)[0]), /Overview/);
});

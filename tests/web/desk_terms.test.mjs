// The hand calculation: every number of a step is named, and one that differs from its statistic says why.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { extendDictionary } from '../../web/src/i18n.js';
import { termsOf } from '../../web/src/desk/terms.js';

extendDictionary(JSON.parse(readFileSync(new URL('../../web/src/i18n/en.bench.json', import.meta.url))));

const step = (label, value, text, stats = []) => ({ label, value, text, stats });
const stat = (label, value) => ({ label, value });
const names = (doc, i) => Object.fromEntries(termsOf(doc, i).map((x) => [x.n, x.name]));
const doc = { stats: { 'spell_power.Force': stat('Force Spell Power', 973), alacrity: stat('Attack speed bonus', 25) },
  damage: { chain: [
    step('Missiles per cast', 92.5, '18.5 x 5; 5 missiles'),
    step('With Force Spell Power', 1270.03, '92.5 x (1 + (973 + 300) / 100); Spell Power from Empower and Maximize', ['spell_power.Force']),
    step('With Wellspring of Power', 2951.89, '(1 - 0.5) x 1,270.025 + 0.5 x 92.5 x (1 + (1,123 + 300) / 100) x 2.2532; up 50 % of the fight'),
    step('Attacks per minute', 143, '110 x (1 + 30 / 100); the second figure is your attack speed bonus', ['alacrity']),
  ] } };

test('every number of a step has a name, and none is left to the line above', () => {
  for (let i = 0; i < doc.damage.chain.length; i++) {
    for (const x of termsOf(doc, i)) assert.doesNotMatch(x.name, /written in the line above|^desk\./, `${x.n} of step ${i}`);
  }
  assert.equal(names(doc, 1)['973'], 'Force Spell Power');
  assert.match(names(doc, 1)['300'], /Empower and Maximize/);
  assert.equal(names(doc, 1)['92.5'], 'Missiles per cast, from a step above');
  assert.match(names(doc, 3)['110'], /Base attacks per minute/);
});

test('a number that is not its statistic says both and why', () => {
  assert.match(names(doc, 2)['1,123'], /the statistic shows 973.*150.*Wellspring of Power/);
  assert.match(names(doc, 3)['30'], /the statistic shows 25.*5/);
});

test('a second factor after Power is not called Power', () => {
  const d = { stats: { melee_power: stat('Melee Power', 327) }, damage: { chain: [step('Normal hit with Melee Power', 864, '198.38 x (1 + 327 / 100) x (1 + 2 / 100)', ['melee_power'])] } };
  assert.equal(names(d, 0)['327'], 'Melee Power');
  assert.match(names(d, 0)['2'], /separate factor/);
  assert.doesNotMatch(names(d, 0)['2'], /statistic shows/);
});

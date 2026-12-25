// The buffs dialog: what it sends, what it says of each choice, and the line of the folded Conditions bar.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { setDictionary, mergeDictionaries } from '../../web/src/i18n.js';
import { textOf, walk } from '../../web/src/vdom.js';
import { MAX_BONUS, PRESETS, USUAL, batcher, matches, past, presetOf, sentBonus, toggled, typed } from '../../web/src/desk/buffs/model.js';
import { bonusView, buffsView, clickiesView, debuffsView, foeView, guildView } from '../../web/src/desk/buffs/view.js';
import { conditionsSummary } from '../../web/src/desk/head.js';
import { fakeClock } from './desk_helpers.mjs';

const read = (name) => JSON.parse(readFileSync(new URL(`../../web/src/i18n/${name}`, import.meta.url), 'utf8'));
setDictionary(mergeDictionaries([read('en.bench.json'), read('en.bench.buffs.json')]));

const buff = (name, group, extra = {}) => ({ name, label: name.replace('Bard: ', ''), group, gives: ['+1 ' + name], on: false, already: false, ...extra });
const doc = {
  conditions: {
    value: { target: 'dummy', skull: 0, fortification: null, targets: 1, fight_s: 60 }, targets: [{ key: 'dummy', label: 'Dummy', note: '' }],
    buffs: [buff('Haste', 'spell', { on: true, changes: true, lines: [{ text: '+15 attack speed', state: 'beaten', by: 'Speed XV', stat: '' }] }),
      buff('Bard: Inspire Courage', 'bard'), buff('Shield', 'spell', { already: true }), buff('Potion of Health', 'potion', { on: true, changes: false, note: 'Changes nothing here.', lines: [] })],
    debuffs: [{ key: 'vulnerability', label: 'Vulnerable', note: 'Takes 20 % more damage.', evidence: 'M', on: false }],
    guild: { level: 140, from: 'default', gives: ['+2 Guild Strength'] },
    bonus_stats: [{ key: 'str', label: 'Strength' }], bonus_types: ['Enhancement', 'Insightful'],
    notes: ['The target MRR changes nothing here.'], note_codes: ['foe_mrr_unused'],
  },
  stats: { str: { rows: [{ source: 'Your own bonus', type: 'Insightful', amount: 4, state: 'beaten', by: 'Ring of X' }] } },
  clickies: [{ name: 'Rage', from: 'item', source: 'Spirits', slot: '', uses: 5, recharge_per_day: 5, cooldown_s: null, caster_level: 15, spell_points: null, gives: 'x'.repeat(200) },
    { name: 'Dodge', from: 'feat', source: 'Dodge', slot: '', uses: null, recharge_per_day: null, cooldown_s: null, caster_level: null, spell_points: null, gives: null }],
};
const none = { buffs: [], debuffs: [], guild_level: null, foe: {}, bonus: [] };
const text = (nodes) => [nodes].flat(5).filter(Boolean).map(textOf).join(' ');
const find = (nodes, fn) => { const out = []; for (const n of [nodes].flat(5).filter(Boolean)) walk(n, (x) => { if (fn(x)) out.push(x); }); return out; };

test('presets: Solo clears, Group and Raid name their buffs and debuffs', () => {
  assert.equal(presetOf([], []), 'solo');
  assert.equal(presetOf(['Good Hope', 'Haste', 'Greater Heroism'], []), 'group');
  assert.equal(presetOf(PRESETS[2].buffs, ['improved_sunder', 'vulnerability']), 'raid');
  assert.equal(presetOf(['Haste'], []), '');
});

test('the usual buffs are the party buffs of the damage model', () => {
  const py = readFileSync(new URL('../../ddoengine/scenario.py', import.meta.url), 'utf8');
  const block = py.slice(py.indexOf('PARTY_BUFFS = {'), py.indexOf('#: Optional target debuffs'));
  const names = [...block.matchAll(/\["([^"]+)"\]/g)].map((m) => m[1]);
  assert.deepEqual([...USUAL].sort(), names.sort());
});

test('several choices in a row are one change', () => {
  const clock = fakeClock(), sent = [];
  const b = batcher((p) => sent.push(p), 600, clock);
  b.add({ buffs: ['a'] }); b.add({ buffs: ['a', 'b'] }); b.add({ debuffs: ['d'] });
  assert.equal(sent.length, 0);
  b.flush();
  assert.deepEqual(sent, [{ buffs: ['a', 'b'], debuffs: ['d'] }]);
  b.flush();
  assert.equal(sent.length, 1);
});

test('what is typed is checked; a bonus row without an amount is not sent', () => {
  assert.equal(typed('', 0, 200), null);
  assert.equal(typed('999', 0, 200, true), 200);
  assert.deepEqual([past('999', 0, 200), past('-5', 0, 200), past('7', 0, 200), past('', 0, 200)], [{ max: 200 }, { min: 0 }, null, null]);
  assert.equal(sentBonus([{ stat: 'str', type: 'x', amount: '99999' }])[0].amount, 1000);
  assert.deepEqual(sentBonus([{ stat: 'str', type: 'Insightful', amount: '' }, { stat: 'str', type: 'Insightful', amount: '4' }, { stat: 'str', type: 'x', amount: '0' }]),
    [{ stat: 'str', type: 'Insightful', amount: 4 }]);
  assert.deepEqual(toggled(['a'], 'b', true), ['a', 'b']);
  assert.deepEqual(toggled(['a', 'b'], 'a', false), ['b']);
  assert.ok(matches(buff('Haste', 'spell', { gives: ['+15 attack speed'] }), 'attack SPEED'));
});

test('the list: usual first, groups folded, lines and notes of what is on', () => {
  const chosen = { ...none, buffs: ['Haste', 'Potion of Health'] };
  const folded = text(buffsView(doc, chosen, '', new Set()));
  assert.match(folded, /2 buffs on/);
  assert.match(folded, /beaten by Speed XV/);
  assert.match(folded, /Potions \(1, 1 on\)/);
  assert.doesNotMatch(folded, /Changes nothing here/);
  const open = text(buffsView(doc, chosen, '', new Set(['g:spell', 'g:potion'])));
  assert.match(open, /already have it/);
  assert.match(open, /Changes nothing here/);
  assert.equal(open.split('Haste').length, 2, 'a usual buff is listed once');
  const found = find(buffsView(doc, none, 'health', new Set()), (n) => n.attrs['data-buff']);
  assert.deepEqual(found.map((n) => n.attrs['data-buff']), ['Potion of Health']);
  assert.match(text(buffsView(doc, none, 'zzz', new Set())), /No buff matches/);
});

test('debuffs, guild, target, own bonus and clickies', () => {
  assert.match(text(debuffsView(doc, none)), /20 % more damage/);
  assert.match(text(guildView(doc, none, new Set())), /names none/);
  assert.match(text(guildView(doc, { ...none, guild_level: 10 }, new Set(['guild']))), /Set by you/);
  const foe = foeView(doc, { ...none, foe: { vulnerability: 0.15 } });
  assert.equal(find(foe, (n) => n.attrs['data-foe'] === 'vulnerability')[0].attrs.value, 15);
  assert.match(text(foe), /MRR changes nothing/);
  assert.match(text(bonusView(doc, [{ stat: 'str', type: 'Insightful', amount: '4' }])), /beaten by Ring of X/);
  assert.equal(find(bonusView(doc, Array(MAX_BONUS).fill({ stat: 'str', type: 'Insightful', amount: '' })), (n) => n.attrs['data-act'] === 'bonus-add').length, 0);
  const clicks = text(clickiesView(doc, new Set(['clickies'])));
  assert.match(clicks, /Spirits.*5 uses per rest · 5 come back per day · caster level 15/s);
  assert.match(clicks, /Dodge/);
});

test('the folded Conditions line says what is on', () => {
  const line = (conditions) => conditionsSummary(doc, { conditions });
  assert.match(line({ buffs: ['Bard: Inspire Courage', 'Haste'], guild_level: 0 }), /Inspire Courage, Haste · guild level 0$/);
  assert.match(line({ buffs: USUAL, debuffs: ['vulnerability'], foe: { ac: 1 }, bonus: [{}, {}] }), /7 buffs · 1 debuff on the target · your own target values · 2 bonuses of your own$/);
});

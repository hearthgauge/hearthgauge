// The Stats, Rules and Assumptions tabs: their pure views, and the server texts they lean on.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { walk, textOf, toHTML } from '../../web/src/vdom.js';
import { explain, loadMore } from '../../web/src/desk/inspect.js';
import { ledger } from '../../web/src/desk/explain.js';
import { readByDps, statList, statsView, readsView } from '../../web/src/desk/tabs/stats.js';
import { NOT_CHECKED, budgets, rulesView } from '../../web/src/desk/tabs/rules.js';
import { DRIVER_OF, movers, notCounted, togglesView, assumptionsView, statusText, view } from '../../web/src/desk/tabs/assumptions.js';
import { createStore } from '../../web/src/desk/state.js';
import { docFor, fakeClock, flush, loadWords, manualClient } from './desk_helpers.mjs';

loadWords();
await loadMore();
const source = (p) => readFileSync(new URL('../../' + p, import.meta.url), 'utf8');
const attrs = (node, name) => { const out = []; [node].flat(9).filter(Boolean).forEach((x) => walk(x, (n) => { if (n.attrs[name] !== undefined) out.push(n.attrs[name]); })); return out; };
const fresh = () => {
  const d = docFor({ gear: null, conditions: {} });
  d.stats.melee_power.group = 'offence';
  d.stats.hp = { label: 'Hit Points', group: 'defence', value: 500, unit: '', evidence: 'E', steps: [], rows: [] };
  d.assumptions = [
    { key: 'cycle_bonus', label: 'Combo', value: '1.075', evidence: 'D', range: '1 to 1.075', note: 'n1', group: 'attacks' },
    { key: 'imbue_crits', label: 'Imbue can crit', value: 'no', evidence: 'D', range: 'no or yes', note: 'n2', group: 'attacks' },
  ];
  d.damage.drivers = [];
  d.damage.not_counted = [];
  d.gear.value = { ...d.gear.value, weapon_filigrees: [{ name: 'f' }, null], artifact_filigrees: [] };
  return d;
};

test('stats: against the pinned version, only what moved, and the filter reads labels, groups and sources', () => {
  const a = fresh(), b = fresh();
  b.stats.hp.value = 530;
  assert.deepEqual(statList(b, a, { onlyMoved: true }).map((x) => [x.key, x.change.text]), [['hp', '+30']]);
  assert.equal(statList(b, b, { onlyMoved: true }).length, 0);
  assert.deepEqual(statList(b, a, { filter: 'defense' }).map((x) => x.key), ['hp']);
  assert.deepEqual(statList(b, a, { filter: 'item b' }).map((x) => [x.key, x.via]), [['melee_power', 'Item B']]);
  delete b.stats.hp;
  assert.equal(statList(b, a, { onlyMoved: true })[0].now, null);
  assert.match(textOf(statsView(a, a, 'A', { onlyMoved: true })), /change the gear/);
});

test('stats: the ledger is the inspector one, in its order, and the DPS line names what the chain reads', () => {
  const d = fresh();
  assert.deepEqual(readByDps(d), ['melee_power']);
  assert.match(textOf(readsView(d)), /Melee Power/);
  const open = statsView(d, d, 'A', { open: new Set(['melee_power']) });
  const text = textOf(open);
  const at = ['Feat A', 'Item B', 'Buff C', 'Rage'].map((w) => text.indexOf(w, text.indexOf('counted')));
  assert.deepEqual([...at].sort((x, y) => x - y), at, 'counted, beaten, inactive, then the steps');
  assert.ok(toHTML(open).includes(toHTML({ tag: 'x', attrs: {}, children: ledger(d.stats.melee_power) }).slice(3, -4)));
  assert.ok(textOf(explain(d, 'stat:melee_power').node).includes('beaten by Feat A'));
  assert.ok(text.includes('its stance is off'));
});

test('rules: errors lead to their slot, fixed ones are named, a checker that did not run is not a pass', () => {
  const a = fresh(), b = fresh();
  a.rules = { ok: false, errors: [{ text: 'old', slot: '' }], notes: [] };
  b.rules = { ok: false, errors: [{ text: 'boots too high', slot: 'Boots' }], notes: [{ text: 'just a note', slot: 'Armor' }] };
  const v = rulesView(b, a, 'A');
  assert.deepEqual(attrs(v, 'data-open'), ['Boots', 'Armor']);
  assert.match(textOf(v), /1 rule broken.*New since A:.*Fixed since version A.*old.*just a note/s);
  b.rules = { ok: true, errors: [], notes: [{ text: 'a note', slot: '' }], budgets: [{ label: 'Destiny points', used: 82, limit: 72 }] };
  assert.match(textOf(rulesView(b, b, 'A')), /No rule broken; 1 warning to check.*Warnings.*a note.*Destiny points\s*82 of 72/s);
  assert.doesNotMatch(textOf(rulesView(b, b, 'A')), /destiny points and Reaper/);
  b.rules = { ok: true, errors: [], notes: [{ text: NOT_CHECKED, slot: '' }] };
  assert.doesNotMatch(textOf(rulesView(b, b, 'A')), /No rule broken/);
  assert.ok(source('service/bench/state.py').includes(NOT_CHECKED));
  assert.deepEqual(budgets(b).find((x) => x.used === 1 && x.limit === 10).over, false);
});

test('assumptions: the parameters that move the figure come first, the other doubts are kept', () => {
  const d = fresh();
  const total = d.damage.total.value;
  d.damage.drivers = [{ label: 'Imbue extra damage on a critical hit', lo: total, hi: total + 500 }, { label: 'Which imbue is used', lo: total - 200, hi: total }, { label: 'Short fight', lo: total, hi: total }];
  const m = movers(d);
  assert.deepEqual([...m.moving.keys()], ['imbue_crits']);
  assert.deepEqual(m.other.map((x) => x.label), ['Which imbue is used']);
  const text = textOf(view(d, { gear: null, conditions: {} }));
  assert.ok(text.indexOf('Imbue can crit') < text.indexOf('Combo'));
  const texts = source('service/bench/texts.py') + source('service/bench/state.py');
  for (const label of Object.keys(DRIVER_OF)) assert.ok(texts.includes(label), 'the server no longer writes: ' + label);
});

test('assumptions: the controls show the working conditions before the answer, and use the page\'s own events', () => {
  const d = fresh();
  d.conditions.targets = [{ key: 'dummy', label: 'Dummy', note: 'plain' }, { key: 'boss', label: 'Boss', note: 'tough' }];
  d.conditions.toggles = [{ name: 'Rage', group: 'Stances', on: true, auto: true, gain: 0.12 }];
  const v = view(d, { gear: null, conditions: { target: 'boss', toggles: { Rage: false } } });
  assert.match(textOf(v), /tough/);
  assert.deepEqual(attrs(v, 'data-cond'), ['target', 'skull', 'targets', 'fight_s']);
  assert.deepEqual(attrs(v, 'data-asm'), ['fortification', 'helpless']);
  let checked;
  walk(v, (n) => { if (n.attrs['data-toggle'] === 'Rage') checked = n.attrs.checked; });
  assert.equal(checked, false);
});

test('not counted: worn items first, with their slot; one shared reason is said once', () => {
  const d = fresh();
  d.damage.not_counted = [{ name: 'x', where: 'ability', reason: 'r' }, { name: 'y', where: 'Old Goggles', reason: 's' }, { name: 'z', where: 'Old Goggles', reason: 's' }];
  const g = notCounted(d);
  assert.deepEqual(g.map((x) => [x.where, x.slot, x.reason]), [['Old Goggles', 'Goggles', 's'], ['ability', '', 'r']]);
});

test('stats: what players type finds the statistic, and the comparison columns wait for a difference', () => {
  const d = fresh();
  d.stats.ac = { label: 'Armor Class', group: 'defence', value: 10, unit: '', evidence: 'E', steps: [], rows: [] };
  assert.deepEqual(statList(d, d, { filter: 'hp' }).map((x) => x.key), ['hp']);
  assert.ok(statList(d, d, { filter: 'ac' }).some((x) => x.key === 'ac'));
  assert.deepEqual(statList(d, d, { filter: 'mp' }).map((x) => x.key), ['melee_power']);
  const a = fresh(), b = fresh();
  assert.doesNotMatch(textOf(statsView(b, a, 'A')), /Version A|Change/);
  b.stats.hp.value = 530;
  assert.match(textOf(statsView(b, a, 'A')), /Version A.*Change/s);
});

test('assumptions: a condition that moves the figure is in the first list, and "none" is only said when nothing moves', () => {
  const d = fresh();
  const total = d.damage.total.value;
  d.damage.drivers = [{ label: 'Target helpless part of the time', lo: total, hi: total * 1.5 }];
  const v = assumptionsView(d);
  assert.deepEqual(attrs(v, 'data-asm-go'), ['helpless']);
  assert.doesNotMatch(textOf(v), /No listed parameter/);
  d.damage.drivers = [];
  assert.match(textOf(assumptionsView(d)), /No listed parameter/);
});

test('assumptions: what is off and moves nothing is folded, a switched off stance keeps its gain, a failure is said', () => {
  const rows = [{ name: 'Rage', group: 'Stances', on: false, gain: 0.12 }, { name: 'Blocking', group: 'User', on: false, gain: null }];
  const v = togglesView(rows, { toggles: { Rage: false } });
  const text = textOf({ tag: 'x', attrs: {}, children: v.flat(9).filter(Boolean) });
  assert.match(text, /Rage.*off; \+12 % DPS when on.*Other stances and boosts \(1\).*Blocking/s);
  assert.match(statusText({ error: {}, status: 'idle' }), /undone/);
  assert.equal(statusText({ error: null, status: 'idle' }), '');
  assert.equal(notCounted({ gear: { slots: [] }, damage: { not_counted: [{ name: 'x', where: 'feat', reason: 'r' }] } })[0].label, 'Feats');
});

test('each tab stays under 14 KB gzip', () => {
  for (const f of ['tabs/stats.js', 'tabs/rules.js', 'tabs/assumptions.js', 'why.css']) assert.ok(gzipSync(source('web/src/desk/' + f), { level: 9 }).length < 14 * 1024, f);
});

test('switching a stance back to what is on by itself leaves no change, and the last one switched on in a group wins', async () => {
  const client = manualClient(), store = createStore({ client, clock: fakeClock() });
  const done = store.open({ kind: 'example', id: 'sample-1' });
  await flush();
  await client.sent[0].ok();
  await done;
  store.doc.conditions.toggles = [{ name: 'Rage', group: 'Stances', default: true }, { name: 'Sun', group: 'Monk', default: false }, { name: 'Wind', group: 'Monk', default: true }];
  store.setToggle('Rage', false);
  assert.deepEqual(store.work.conditions.toggles, { Rage: false });
  store.setToggle('Rage', true);
  assert.equal(store.work.conditions.toggles, undefined);
  store.setToggle('Sun', true);
  store.setToggle('Wind', true);
  assert.equal(store.work.conditions.toggles, undefined);          // one stance of a group at a time: Wind is what is on by itself
  store.setToggle('Sun', true);
  assert.deepEqual(store.work.conditions.toggles, { Sun: true });
  // a stance that came on because another was switched off can be switched off too, and metamagics add up
  store.doc.conditions.toggles.push({ name: 'Quicken', group: 'Metamagics', default: false }, { name: 'Enlarge', group: 'Metamagics', default: false },
    { name: 'Power Attack', group: 'Stances', default: false }, { name: 'Precision', group: 'Stances', default: false });
  store.setToggle('Wind', false);
  store.setToggle('Sun', false);
  assert.deepEqual(store.work.conditions.toggles, { Sun: false, Wind: false });
  for (const n of ['Quicken', 'Enlarge', 'Power Attack', 'Precision']) store.setToggle(n, true);
  assert.deepEqual(store.work.conditions.toggles, { Sun: false, Wind: false, Quicken: true, Enlarge: true, Precision: true });
});

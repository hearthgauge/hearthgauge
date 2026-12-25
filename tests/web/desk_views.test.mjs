// Address, formatting, inspector links, registry, strips and gauge of the desk: the pure parts.
import test from 'node:test';
import assert from 'node:assert/strict';
import { walk, textOf, toHTML } from '../../web/src/vdom.js';
import { canonGear, sameGear, sourceFromSearch } from '../../web/src/desk/address.js';
import { addressOf, decodeChanges, encodeChanges } from '../../web/src/desk/encode.js';
import * as fmt from '../../web/src/desk/format.js';
import { START, back, explain, loadMore, targetOfFigure, visit } from '../../web/src/desk/inspect.js';
import { clearTabs, getTab, lazyTab, listTabs, registerTab } from '../../web/src/desk/registry.js';
import { lineChanges, stripFigure, stripList, strips, tally } from '../../web/src/desk/strips.js';
import { angle, arc, niceScale, scaleMarks } from '../../web/src/desk/gauge.js';
import { atRest } from '../../web/src/desk/head.js';
import { moved, movedLine, versions } from '../../web/src/desk/since.js';
import { foldLine, foldStrips } from '../../web/src/desk/fold.js';
import { benchBody } from '../../web/src/desk/client.js';
import { chip, damageView } from '../../web/src/desk/tabs/damage.js';
import { BASE, docFor, loadWords } from './desk_helpers.mjs';

loadWords();
await loadMore();
const doc = docFor({ gear: null, conditions: {} });
const attrs = (node, name) => { const out = []; walk(node, (n) => { if (n.attrs[name] !== undefined) out.push(n.attrs[name]); }); return out; };

test('address: only the changes are written, and a link reopens the same version', () => {
  assert.equal(encodeChanges({ gear: null, conditions: {}, engine: null }, BASE), '');
  const gear = canonGear(BASE);
  delete gear.slots.Necklace;
  gear.slots.Goggles = { item: "Brawn's Spirits é", augments: [null, { name: 'Ruby', level: 0, socket: 'Green' }, null] };
  const work = { gear, conditions: { skull: 6, toggles: { Rage: false }, fight_s: 60 }, engine: 'melee-twf' };
  const text = encodeChanges(work, BASE);
  assert.match(text, /^[A-Za-z0-9_-]+$/);
  assert.ok(text.length < 200, String(text.length));
  const read = decodeChanges(text, BASE);
  assert.ok(sameGear(read.gear, gear));
  assert.deepEqual(read.conditions, { skull: 6, toggles: { Rage: false } });
  assert.equal(read.engine, 'melee-twf');
  assert.equal(decodeChanges('not base64 !', BASE), null);
  assert.equal(addressOf({ kind: 'file', id: '' }, work, BASE), '/bench');
  assert.equal(addressOf({ kind: 'example', id: 'sample-1' }, { gear: null, conditions: {}, engine: null }, BASE), '/bench?example=sample-1');
  assert.match(addressOf({ kind: 'library', id: '006ee6c2' }, work, BASE), /^\/bench\?build=006ee6c2&v=/);
  assert.deepEqual(sourceFromSearch('?build=006ee6c2&v=x'), { kind: 'library', id: '006ee6c2' });
  assert.equal(sourceFromSearch('?build=../x'), null);
});

test('request body: one JSON line, then the file for an upload only', () => {
  const dec = new TextDecoder();
  assert.equal(dec.decode(benchBody({ view: 'state', build: { kind: 'file', id: '' } }, new TextEncoder().encode('<x/>'))).split('\n')[1], '<x/>');
  assert.equal(dec.decode(benchBody({ view: 'state', build: { kind: 'example', id: 's' } }, new Uint8Array([1]))), '{"v":1,"view":"state","build":{"kind":"example","id":"s"}}\n');
});

test('formatting: three significant digits for DPS, points for percentages, about the same under 0.3 %', () => {
  assert.equal(fmt.dps(2053.39), '2,050');
  assert.equal(fmt.dps(11643), '11,600');
  assert.equal(fmt.signed(-12), '−12');
  assert.equal(fmt.range(1650, 1650.4), '');
  assert.equal(fmt.change(31, 15, { unit: '%' }).text, '+16 points');
  assert.equal(fmt.change(16, 15, { unit: '%' }).text, '+1 point');
  assert.equal(fmt.change(2349, 2053, { kind: 'dps' }).text, '+300 (+14.4 %)');
  assert.equal(fmt.change(2057, 2053, { kind: 'dps' }).dir, 'same');
  assert.equal(fmt.change(1900, 1927, {}).text, '−27');
  assert.equal(fmt.share(-743, 2053), '−36 %');
  assert.equal(fmt.share(10, 2053), '<1 %');
  assert.equal(fmt.tidy('195.125 x (1 + 162 / 100)'), '195.1 × (1 + 162 / 100)');
  assert.equal(fmt.evidence('D'), 'rough');
});

test('inspector: every link leads somewhere, with a way back', () => {
  const seen = new Set();
  const queue = [START, targetOfFigure(doc, 'melee_power'), 'defence:phys'];
  while (queue.length) {
    const target = queue.pop();
    if (seen.has(target)) continue;
    seen.add(target);
    const view = explain(doc, target);
    if (target !== START) assert.notEqual(view.title, explain(doc, START).title, target + ' fell back to the DPS');
    queue.push(...attrs(view.node, 'data-explain'));
  }
  for (const need of ['group:auto', 'row:main_hand', 'chain:0', 'chain:1', 'stat:melee_power']) assert.ok(seen.has(need), need);
  let history = visit([START], 'row:main_hand');
  history = visit(history, 'chain:0');
  assert.deepEqual(back(history), [START, 'row:main_hand']);
  assert.deepEqual(back([START]), [START]);
  assert.deepEqual(visit(history, START), [START]);
  assert.equal(explain(doc, 'row:gone').title, explain(doc, START).title);
});

test('inspector: a stat is a ledger, the beaten entry struck through with what beats it, the inactive one with why', () => {
  const html = toHTML(explain(doc, 'stat:melee_power').node);
  assert.match(html, /<s>\+3<\/s>/);
  assert.match(html, /beaten by Feat A/);
  assert.match(html, /inactive: its stance is off/);
  assert.match(html, /Rage/);
  assert.ok(html.indexOf('Feat A') < html.indexOf('Item B') && html.indexOf('Item B') < html.indexOf('Buff C'));
});

test('inspector: the DPS, its range and its change stand in the head, so the panel starts at what it is made of', () => {
  const before = docFor({ gear: { slots: { Goggles: BASE.slots.Goggles }, weapon_filigrees: [], artifact_filigrees: [] }, conditions: {} });
  const view = explain(doc, START, { pinned: before, label: 'A' });
  assert.equal(view.title, 'What it is made of');
  assert.doesNotMatch(textOf(view.node), /against A/);
  assert.equal(moved(doc, doc).length, 0);
  assert.deepEqual(moved(before, doc).map((m) => m.label).slice(0, 2), ['DPS', 'Melee power']);
});

test('registry: a tab is one module, kept in the order of the design, replaceable', () => {
  clearTabs();
  const mount = () => {};
  registerTab({ key: 'rules', label: 'x', mount });
  registerTab({ key: 'damage', label: 'x', mount });
  registerTab({ key: 'other', label: 'x', mount });
  registerTab({ key: 'slot', label: 'x', mount });
  assert.deepEqual(listTabs().map((t) => t.key), ['damage', 'slot', 'rules', 'other']);
  registerTab({ key: 'slot', label: 'y', mount });
  assert.equal(getTab('slot').label, 'y');
  assert.equal(listTabs().length, 4);
  assert.throws(() => registerTab({ key: 'Bad Key', label: 'x', mount }));
  assert.throws(() => registerTab({ key: 'nomount', label: 'x' }));
  let loaded = 0;
  lazyTab('leveling', () => { loaded++; return Promise.resolve(); });
  assert.equal(getTab('leveling').label, 'desk.tab.leveling');
  assert.equal(loaded, 0);
  getTab('leveling').mount({}, { refresh() {} });
  assert.equal(loaded, 1);
});

test('strips: the figure on top is always the DPS lost, quiet until it comes and when it cannot', () => {
  const list = stripList(doc);
  assert.deepEqual(list.map((s) => s.slot), ['Weapon1', 'Goggles', 'Necklace', 'Filigrees']);
  const goggles = list[1];
  assert.equal(stripFigure(goggles, { status: 'wait' }, doc).value, '', 'blank while it loads: the legend says what is being done');
  assert.equal(stripFigure(goggles, { status: 'unavailable' }, doc).value, '–');
  const data = { base: { dps: 3000 }, rows: [{ slot: 'Goggles', dps: -120.4, dps_pct: -4, ehp_pct: -9 }, { slot: 'Necklace', dps: -1, dps_pct: -0.05, ehp_pct: 0 }], filigrees: { weapon: { dps_pct: -2 }, artifact: { dps_pct: -1 } } };
  const slots = { status: 'ok', data };
  assert.deepEqual([stripFigure(goggles, slots, doc).value, stripFigure(goggles, slots, doc).unit, stripFigure(goggles, slots, doc).sub], ['−120', 'DPS', '−9 % EHP']);
  assert.equal(stripFigure(list[2], slots, doc).value, '0');
  assert.deepEqual([stripFigure(list[0], slots, doc).value, stripFigure(list[0], slots, doc).hits], ['–', '3,000'], 'a two-handed main hand is a dash, what it deals is said in words');
  assert.equal(stripFigure({ slot: 'Filigrees', item: 'x' }, slots, doc).value, '−90');
  assert.deepEqual(tally([{ state: 'counted' }, { state: 'beaten' }]), { counted: 1, beaten: 1, inactive: 0, not_counted: 0 });
  const nodes = strips(doc, { slots: { status: 'wait' } });
  assert.deepEqual(nodes.flatMap((n) => attrs(n, 'data-without')), ['Weapon1', 'Goggles', 'Necklace']);
  assert.deepEqual(nodes.flatMap((n) => attrs(n, 'style')), []);
});

test('gauge: round numbers that hold both versions, both needles inside the dial', () => {
  for (const [v, p] of [[2053, 2142], [622, 0], [11600, 13800], [95000, 3], [3, 0]]) {
    const s = niceScale(v, p);
    assert.ok(s.max >= Math.max(v, p), `${v} ${s.max}`);
    assert.ok(s.max / s.step <= 5 && s.max / s.step >= 2, JSON.stringify(s));
    assert.ok(angle(v, s.max) <= 58 && angle(0, s.max) === -58);
    assert.equal(scaleMarks(s).filter((n) => n.tag === 'text').length, Math.round(s.max / s.step) + 1);
  }
  assert.match(arc(-58, 58, 96), /^M[\d.]+ [\d.]+A96 96 0 0 1 /);
});

test('a working with thousands keeps every digit when it is rounded for reading', () => {
  assert.equal(fmt.tidy('3,040.6474 x 28 / 60'), '3,040.6 × 28 / 60');
  assert.equal(fmt.tidy('1,004.5678 + 10,005.1234'), '1,004.6 + 10,005.1');
});

test('the spell power figure explains the element it names, never the universal one', () => {
  const stat = (label, value) => ({ label, value, unit: '', evidence: 'D', rows: [], steps: [] });
  const caster = { ...doc, figures: [{ key: 'spell_power', label: 'Electric Spell Power', value: 677 }],
    stats: { universal_spell_power: stat('Universal Spell Power', 411), 'spell_power.Acid': stat('Acid Spell Power', 500), 'spell_power.Electric': stat('Electric Spell Power', 677) } };
  assert.equal(targetOfFigure(caster, 'spell_power'), 'stat:spell_power.Electric');
  assert.equal(explain(caster, targetOfFigure(caster, 'spell_power')).title, 'Electric Spell Power');
});

test('the hand calculation ends on the figure of the page, with the factor of each step it can read', () => {
  const step = (value, text, label = 'x') => ({ label, value, text });
  assert.equal(chip(step(511.228, '195.12 x (1 + 162 / 100)'), step(195.125, '')), '×2.62');
  assert.equal(chip(step(27739.0, '2,951.8948 + 24,787.1534; both'), step(24787.2, '')), '');
  assert.equal(chip(step(27739.0, '2,951.8948 + 24,787.1534'), step(2951.89, '')), '+24,787');
  assert.equal(chip(step(137.5, '110 x (1 + 25 / 100)'), step(494, '')), '', 'a new quantity is not a factor of the last one');
  const d = { ...doc, damage: { ...doc.damage, total: { value: 2053.39 }, chain: [step(1399.98, 'a', 'Main hand damage per second')] } };
  const text = textOf({ tag: 'div', attrs: {}, children: [damageView(d, null, '')] });
  assert.match(text, /Every other source.*\+653/);
  assert.match(text, /Estimated DPS\s*2,050/);
});

test('strips: a line that starts or stops counting is told, with the old count struck', () => {
  const after = docFor({ gear: null, conditions: {} });
  after.gear.slots[0].lines = [{ text: 'a', state: 'counted' }, { text: 'b', state: 'counted' }];
  const before = docFor({ gear: null, conditions: {} });
  before.gear.slots[0].lines = [{ text: 'a', state: 'counted' }, { text: 'b', state: 'beaten' }];
  assert.deepEqual(lineChanges(after, before), [{ slot: 'Goggles', d: 1, on: ['b'], off: [] }]);
  const nodes = strips(after, { slots: { status: 'unavailable' }, pinned: before, previous: before });
  const goggles = nodes.find((n) => n.attrs['data-slot'] === 'Goggles');
  assert.match(goggles.attrs.class, /changed/);
  assert.match(textOf(goggles), /1\/2/);
  assert.doesNotMatch(toHTML(goggles), /st-eff/, 'no row of dashes when the figure cannot be had');
});

test('head: before the first change the versions block shows the version at rest, its keys not acting', () => {
  const fresh = { canUndo: false, canRedo: false, versions: [], changed: false, pinned: doc, doc, label: 'A', pin: 'A', work: { gear: null, conditions: {} }, docOf: () => doc };
  const block = { tag: 'div', attrs: {}, children: atRest(fresh) };
  assert.deepEqual(attrs(block, 'data-act'), []);
  assert.deepEqual(attrs(block, 'disabled'), [true, true]);
  assert.match(textOf(block), /Gear as opened.*Undo.*Keep as B/s);
});

test('folded head: name, DPS, versions and undo in one line; one button per strip that opens its slot', () => {
  const store = { canUndo: true, canRedo: false, versions: [], changed: true, label: '', pin: 'A', work: { gear: {}, conditions: {} } };
  const line = foldLine(doc, doc, store);
  assert.deepEqual(attrs(line, 'data-act'), ['keep', 'undo', 'unfold']);
  assert.deepEqual(attrs(line, 'data-show'), ['A']);
  assert.ok(textOf(line).includes(fmt.dps(doc.damage.total.value)));
  const row = foldStrips(doc, { slots: { status: 'wait' }, pinned: doc });
  assert.deepEqual(attrs(row, 'data-open'), stripList(doc).map((s) => s.slot));
});

test('folded head: the gear changes are said beside the character ones', () => {
  const gear = { slots: { Gloves: { item: 'A', augments: [] } }, weapon_filigrees: [], artifact_filigrees: [] };
  const store = { canUndo: true, canRedo: false, versions: [], changed: true, label: '', pin: 'A', work: { gear: { ...gear, slots: {} }, conditions: {} }, baseGear: gear };
  assert.match(textOf(foldLine(doc, doc, store)), /1 gear change/);
});

test('a strip that gains without its item while the build loses spell points says so under the figure', () => {
  const row = { slot: 'Cloak', dps: 228, dps_pct: 0.4, ehp_pct: 0, lost: [{ label: 'Spell Points', value: -280 }] };
  const figure = stripFigure({ slot: 'Cloak', item: 'X' }, { status: 'ok', data: { rows: [row] } }, doc);
  assert.equal(figure.sub, '−280 spell points');
  assert.match(figure.title, /280 fewer spell points/);
});

test('under the figures, the changed slots are one row each, three rows at most', () => {
  const worn = Object.fromEntries(['Goggles', 'Necklace', 'Helmet', 'Cloak', 'Belt'].map((s) => [s, { item: 'X ' + s, augments: [] }]));
  const before = docFor({ gear: { slots: worn, weapon_filigrees: [], artifact_filigrees: [] }, conditions: {} });
  const after = structuredClone(before);
  for (const s of after.gear.slots) s.lines.push({ text: 'b', state: 'counted' });
  const html = movedLine(after, before, 'A').filter(Boolean).map((n) => toHTML(n)).join('');
  assert.match(html, /class="lines-moved by-row"/);
  assert.equal(html.match(/counted<\/b>/g).length, 2);
  assert.match(html, /<span>and 3 more slots<\/span>/);
});

// The Slot tab: the pure parts (sockets, refit, search, owned filter, filigree sets, scan list) and its views.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { spawnSync } from 'node:child_process';
import { toHTML, walk } from '../../web/src/vdom.js';
import { extendDictionary } from '../../web/src/i18n.js';
import { allowedItems, owns, refit, setFiligree, socketsOf, tryItem } from '../../web/src/desk/slot/gear.js';
import { entriesFor, groupSets, mergeLost, NOTHING_HIDDEN } from '../../web/src/desk/slot/model.js';
import { augmentsWith } from '../../web/src/desk/slot/change.js';
import { narrowed } from '../../web/src/desk/slot/runner.js';
import { gains, search } from '../../web/src/desk/slot/search.js';
import { filigreeSets } from '../../web/src/desk/slot/fil.js';
import { rank } from '../../web/src/desk/slot/run.js';
import { itemView, sourceText, chooserList, levelChoices } from '../../web/src/desk/slot/item.js';
import { leading, noted, rankView, scanView } from '../../web/src/desk/slot/rank.js';
import { resultsView, filtersView } from '../../web/src/desk/slot/find.js';
import { setsView, orderSets, lookOf } from '../../web/src/desk/slot/sets.js';
import { docFor, loadWords } from './desk_helpers.mjs';

const web = new URL('../../web/', import.meta.url);
const read = (p) => readFileSync(new URL(p, web), 'utf8');
loadWords();
const words = JSON.parse(read('src/i18n/en.bench.slot.json'));
extendDictionary(words);

const meta = { stats: { str: 'Strength', 'skill:Bluff': 'Bluff', prr: 'Physical Resistance Rating' }, added_sockets: { Goggles: ['Reaper Goggles', 'Mythic'], Weapon2: ['Reaper Weapon', 'Reaper Shield', 'Mythic'] } };
const augs = new Map([['Ruby', { n: 'Ruby', k: ['Red', 'Orange', 'Purple'] }], ['Topaz', { n: 'Topaz', k: ['Yellow', 'Green'] }], ['Myth', { n: 'Myth', k: ['Mythic'] }]]);
const goggles = { n: 'New Goggles', l: 29, s: ['Goggles'], e: ['Insightful Strength +6', 'Bluff +20'], k: ['Green', { t: 'Almost There', c: ['Own Choice'] }], f: { str: 6, 'skill:Bluff': 20 }, t: ['A Set'], o: { p: 'Pack A', r: 1, d: 'Quest, end chest' } };
const other = { n: 'Plain Goggles', l: 8, s: ['Goggles'], e: ['Physical Sheltering +5'], f: { prr: 5 }, o: { c: 1 } };

test('sockets: the item own ones, then those added to the slot; a shield takes the shield one', () => {
  assert.deepEqual(socketsOf(goggles, 'Goggles', meta).map((s) => s.type), ['Green', 'Almost There', 'Reaper Goggles', 'Mythic']);
  assert.deepEqual(socketsOf({ n: 'x', a: { sh: 3 } }, 'Weapon2', meta).map((s) => s.type), ['Reaper Shield', 'Mythic']);
});

test('refit: the augments that fit are kept on a socket of their own, the others are named', () => {
  const sockets = socketsOf(goggles, 'Goggles', meta);
  const got = refit([{ name: 'Topaz', level: 4, socket: 'Yellow' }, null, { name: 'Ruby', level: null, socket: 'Red' }, { name: 'Myth', level: null, socket: 'Mythic' }, { name: 'Own Choice', level: null, socket: 'Almost There' }], sockets, augs);
  assert.deepEqual(got.augments, [{ name: 'Topaz', level: 4, socket: 'Green' }, { name: 'Own Choice', level: null, socket: 'Almost There' }, null, { name: 'Myth', level: null, socket: 'Mythic' }]);
  assert.deepEqual(got.dropped, ['Ruby']);
});

test('try it: the whole gear with the item; a two-handed weapon takes the off hand off', () => {
  const gear = { slots: { Goggles: { item: 'Old', augments: [{ name: 'Topaz', level: null, socket: 'Green' }] }, Weapon2: { item: 'Shield', augments: [] } }, weapon_filigrees: [], artifact_filigrees: [] };
  const a = tryItem(gear, 'Goggles', goggles, meta, augs);
  assert.equal(a.gear.slots.Goggles.item, 'New Goggles');
  assert.equal(a.gear.slots.Goggles.augments[0].name, 'Topaz');
  assert.equal(gear.slots.Goggles.item, 'Old', 'the gear given is not changed');
  const b = tryItem(gear, 'Weapon1', { n: 'Maul', w: { t: 'Great Club', h: 'two-handed' } }, meta, augs);
  assert.equal(b.offhand, 'Shield');
  assert.equal(b.gear.slots.Weapon2, undefined);
});

test('search: by name, effect, set and stat; level, raid, pack and what the player owns', () => {
  const rows = [goggles, other];
  const f = (o) => search(rows, { q: '', min: 0, max: 30, type: '', stat: '', set: '', raid: '', pack: '', ...o }, meta.stats).map((r) => r.n);
  assert.deepEqual(f({}), ['New Goggles', 'Plain Goggles']);
  assert.deepEqual(f({ q: 'bluff 20' }), ['New Goggles']);
  assert.deepEqual(f({ q: 'a set' }), ['New Goggles']);
  assert.deepEqual(f({ q: 'resistance rating' }), ['Plain Goggles']);
  assert.deepEqual(f({ stat: 'str' }), ['New Goggles']);
  assert.deepEqual(f({ max: 10 }), ['Plain Goggles']);
  assert.deepEqual(f({ raid: 'noraid' }), ['Plain Goggles']);
  assert.deepEqual(f({ pack: 'Pack A' }), ['New Goggles']);
  const own = (o) => search(rows, { q: '', min: 0, max: 30 }, meta.stats, { ...NOTHING_HIDDEN, ...o }).map((r) => r.n);
  assert.deepEqual(own({ raid: true }), ['Plain Goggles']);
  assert.deepEqual(own({ rare: true }), ['New Goggles']);
  assert.deepEqual(own({ packs: ['Pack A'] }), ['Plain Goggles']);
  assert.deepEqual(own({ list: '- plain goggles\n' }), ['Plain Goggles']);
  assert.equal(owns({ ...NOTHING_HIDDEN, list: 'x' }, { name: 'Ruby', item: false }), true, 'a list speaks of items only');
});

test('what an item brings that the other gear does not', () => {
  const doc = docFor({ gear: null, conditions: {} });
  doc.stats = { str: { rows: [{ state: 'counted', kind: 'item', slot: 'Belt', points: 4 }, { state: 'counted', kind: 'item', slot: 'Goggles', points: 14 }] }, 'skill.Bluff': { rows: [] } };
  const got = gains(goggles, doc, 'Goggles', meta.stats);
  assert.deepEqual(got.map((c) => [c.key, c.kind, c.here]), [['skill:Bluff', 'new', 0], ['str', 'less', 14]], 'less than what the slot gives now is not shown as a gain');
  doc.stats.str.rows[1].points = 2;
  assert.equal(gains(goggles, doc, 'Goggles', meta.stats)[1].kind, 'more');
});

test('filigrees: places and sets', () => {
  const gear = { slots: {}, weapon_filigrees: [{ name: 'a', rare: false }, { name: 'b', rare: true }], artifact_filigrees: [] };
  assert.deepEqual(setFiligree(gear, 'weapon', 0, null).weapon_filigrees, [{ name: 'b', rare: true }]);
  assert.equal(setFiligree(gear, 'weapon', 2, { name: 'c', rare: false }).weapon_filigrees.length, 3);
  const fils = new Map([['a', { t: ['S'] }], ['b', { t: ['S'] }]]);
  const [s] = filigreeSets(gear, fils, new Map([['S', { tiers: [{ c: 2, e: ['x'] }, { c: 3, e: ['y'] }] }]]));
  assert.equal(s.pieces, 2);
  assert.equal(s.next.c, 3);
});

test('scan: only gains that break no rule, the largest first', () => {
  const r = (name, dps_pct, rules_ok = true) => ({ name, dps_pct, rules_ok });
  assert.deepEqual(leading([{ slot: 'Belt', rows: [r('a', 1), r('b', 0.1), r('c', 9, false)] }, { slot: 'Cloak', rows: [r('d', 4)] }]).map((x) => x.name + x.slot), ['dCloak', 'aBelt']);
});

test('a rank still running is waited for; another refusal is not', async () => {
  let n = 0;
  const store = { query: async () => { n += 1; if (n === 1) throw Object.assign(new Error(), { code: 'rate_limited', reason: 'inflight' }); return 'ok'; } };
  assert.equal(await rank(store, {}, new AbortController().signal), 'ok');
  await assert.rejects(rank({ query: async () => { throw Object.assign(new Error(), { code: 'rate_limited', reason: 'quota' }); } }, {}, new AbortController().signal));
});

test('source and notes are each said once', () => {
  assert.equal(sourceText({ where: 'Raid filigree.', pack: '', raid: true }), 'Raid filigree');
  assert.equal(sourceText({ where: 'Probably from Mists', pack: 'Mists', raid: false }), 'Probably from Mists');
  const rows = [{ note: 'Tried rare. Damage is about the same as now.' }, { note: 'Tried rare.' }];
  assert.equal(noted(rows).all, 'Tried rare.');
  assert.deepEqual(noted(rows).rows.map((r) => r.note), ['', '']);
});

test('views: states, controls with a key each, data as text, no word the site does not use', () => {
  const doc = docFor({ gear: null, conditions: {} });
  const slot = doc.gear.slots.find((s) => s.slot === 'Goggles');
  Object.assign(slot, { sets: [], source: { where: '<b>chest</b>', pack: '', raid: false }, sockets: [{ type: 'Green', augment: 'Ruby', fits: true }],
    lines: [{ text: 'on', state: 'counted', by: '', stat: 'str' }, { text: 'under', state: 'beaten', by: 'Old Belt', stat: '' }, { text: 'off (needs Rage)', state: 'inactive', by: '', stat: '' }] });
  const S = { socket: null, augQ: '', level: 30, gear: doc.gear.value };
  const row = { name: 'New Goggles', min_level: 29, dps_pct: 0.1, ehp_pct: -2, sets_gained: ['A Set (2 pieces)'], sets_lost: [], rules_ok: false, note: 'Breaks a rule: x', source: { where: 'w', pack: 'p', raid: true } };
  const views = [
    itemView(doc, 'Goggles', S, { augs }),
    rankView({ rows: [row], notes: [], priced: 1, screened: 9, partial: false }, { stale: true, hidden: 2, caption: 'c', doc }),
    scanView({ status: 'done', results: [{ slot: 'Belt', rows: [{ ...row, rules_ok: true, dps_pct: 3 }] }], total: 1, stale: false }, [{ ...row, slot: 'Belt', dps_pct: 3 }], doc),
    resultsView([goggles, other], 30, doc, 'Goggles', meta, 20),
    filtersView({ q: '', min: 0, max: 30, type: '', stat: '', set: '', raid: '', pack: '' }, meta, [goggles, other], 'Goggles', []),
    setsView([{ id: 'a', kind: 'endgame', levels: [36, 36], aim: 'End game', role: 'melee', current: true, slots: [{ slot: 'Belt', item: 'B', ml: 35 }] }], 30, NOTHING_HIDDEN, 'a', () => 0),
  ];
  const html = views.flat(5).filter(Boolean).map(toHTML).join('');
  assert.match(html, /<s>under<\/s>/);
  assert.match(html, /beaten by Old Belt/);
  assert.match(html, /about the same/);
  assert.match(html, /&lt;b&gt;chest/);
  assert.match(html, /above level 30/);
  assert.doesNotMatch(html, /desk\.|\b(best|optimal|perfect|accurate|validated|calibrated|Measured|gate)\b/i);
  for (const v of views.flat(5).filter(Boolean)) walk(v, (n) => { if (['button', 'select', 'input', 'textarea'].includes(n.tag)) assert.ok(n.attrs['data-k'] || n.attrs['data-explain'], `${n.tag} without a key: ${toHTML(n)}`); });
  assert.deepEqual(chooserList([...augs.values()], { type: 'Green' }, '', 30).map((a) => a.n), ['Topaz']);
  assert.deepEqual(orderSets([{ id: 'x', kind: 'endgame', levels: [36, 36], current: true }, { id: 'y', kind: 'leveling', levels: [28, 31], current: true }], 30).map((r) => r.id), ['y', 'x']);
});

test('words and weight: what opening the tab loads stays under 14 KB gzip, each further pane too', () => {
  const desk = (p) => new URL('src/desk/' + p, web);
  const all = ['tabs/slot.js', ...readdirSync(desk('slot/')).map((n) => 'slot/' + n)];
  for (const p of all) for (const [, key] of read('src/desk/' + p).matchAll(/'(desk\.sl\.[\w.]*\w)'/g)) assert.ok(key in words, `${p}: ${key}`);
  for (const k of ['gain.new', 'gain.new.short', 'gain.more', 'gain.more.short']) assert.ok('desk.sl.' + k in words, k);
  const gz = (list) => list.reduce((n, p) => n + gzipSync(read('src/desk/' + p), { level: 9 }).length, 0);
  const first = gz(['tabs/slot.js', 'slot/item.js', 'slot/model.js', 'slot/data.js']);
  assert.ok(first < 14 * 1024, `first load ${first}`);
  for (const pane of [['slot/find.js', 'slot/search.js'], ['slot/runner.js', 'slot/rank.js', 'slot/run.js', 'slot/gear.js'], ['slot/change.js', 'slot/gear.js'], ['slot/sets.js'], ['slot/fil.js'], ['slot/setplan.js', 'slot/setrun.js', 'slot/runner.js', 'slot/rank.js', 'slot/run.js', 'slot/gear.js']]) assert.ok(gz(pane) < 14 * 1024, pane[0]);
  console.log(`slot tab: ${first} B gzip first, ${gz(all)} B with every pane`);
});

test('an augment that adds a socket: it is kept first, and what sat in that socket leaves with it', () => {
  const up = { n: 'Blue Augment Slot', g: ['Blue'] }, sapph = { n: 'Sapphire', k: ['Blue'] };
  const sockets = [{ type: 'Upgradeable', choices: ['Blue Augment Slot'] }];
  const got = refit([{ name: 'Sapphire', socket: 'Blue' }, { name: 'Blue Augment Slot', socket: 'Upgradeable' }], sockets, new Map([['Sapphire', sapph]]), new Map([[up.n, up]]));
  assert.deepEqual(got.augments.map((a) => a && a.name), ['Blue Augment Slot', 'Sapphire']);
  assert.deepEqual(got.dropped, []);
  const d = { item: 'G', sockets: [{ type: 'Upgradeable', augment: up.n }, { type: 'Blue', augment: 'Sapphire' }] };
  const out = augmentsWith(d, got.augments, 0, null, (name) => (name === up.n ? ['Blue'] : []));
  assert.deepEqual(out.augments, [null, null]);
  assert.deepEqual(out.dropped, ['Sapphire']);
  assert.deepEqual(chooserList([sapph], { type: 'Upgradeable' }, '', 30, '', [up]).map((a) => a.n), ['Blue Augment Slot']);
});

test('augment entries follow their socket, and none is lost', () => {
  const sockets = [{ type: 'Green', augment: '' }, { type: 'Blue', augment: 'B' }];
  assert.deepEqual(entriesFor(sockets, [{ name: 'B', socket: 'Blue' }, { name: 'X', socket: '' }]), { list: [null, { name: 'B', socket: 'Blue' }], rest: [{ name: 'X', socket: '' }] });
});

test('every filigree set is counted as the engine counts it', () => {
  const gear = { slots: {}, weapon_filigrees: [{ name: 'a' }], artifact_filigrees: [{ name: 'a' }] };
  const fils = new Map([['a', { t: ['S'] }]]), sets = new Map([['S', { tiers: [{ c: 2, e: ['x'] }] }]]);
  assert.equal(filigreeSets(gear, fils, sets)[0].pieces, 2, 'the same filigree in both lists counts twice');
  assert.equal(filigreeSets(gear, fils, sets, [{ name: 'S', pieces: 4 }])[0].pieces, 4);
});

test('losses are said once per set and the spell powers together', () => {
  assert.deepEqual(groupSets(['Lunar (3 pieces)', 'Lunar (4 pieces)', 'Lunar (5 pieces)', 'Eye (2 pieces)']).map((s) => [s.name, s.pieces, s.run]), [['Lunar', [3, 5], true], ['Eye', [2], false]]);
  assert.deepEqual(mergeLost([{ label: 'Spell Power of several elements', value: -85 }, { label: 'Spell Power of several elements', value: -119 }, { label: 'Strength', value: -2 }]),
    [{ label: 'Strength', lo: 2, hi: 2 }, { label: '', lo: 85, hi: 119 }]);
});

test('the filters of a ranking: names to keep or to leave out, whichever is shorter', () => {
  const rows = ['a', 'b', 'c'].map((n) => ({ n, l: 10, e: [n], o: n === 'a' ? { p: 'P' } : {} }));
  const base = { f: { q: '', min: 0, max: null, stat: '', set: '', raid: '', pack: '' }, level: 30, worn: 'c', labels: {} };
  assert.equal(narrowed(rows, { ...base, own: NOTHING_HIDDEN }), null);
  assert.deepEqual(narrowed(rows, { ...base, own: { ...NOTHING_HIDDEN, packs: ['P'] } }), { spec: { only: ['b'] }, left: 1, out: 1 });
  assert.deepEqual(narrowed(rows, { ...base, own: { ...NOTHING_HIDDEN, list: 'zzz\nc' } }), { spec: { only: [] }, left: 0, out: 2 });
  assert.deepEqual(allowedItems(rows, (r) => r.n !== 'a').spec, { skip: ['a'] });
});

test('figures of another version are struck and cannot be put on', () => {
  const doc = docFor({ gear: null, conditions: {} });
  const row = { name: 'N', dps_pct: 9, ehp_pct: 0, sets_gained: [], sets_lost: [], rules_ok: true, note: 'Augments that do not fit are removed: R.', source: {} };
  const html = (v) => v.flat(6).filter(Boolean).map(toHTML).join('');
  const stale = html(rankView({ rows: [row], notes: [], priced: 1, screened: 1 }, { stale: true, caption: 'c', doc }));
  assert.doesNotMatch(stale, /data-s="put"/);
  assert.match(stale, /class="struck"/);
  const results = [{ slot: 'Belt', rows: [row], stale: true }];
  const scan = html(scanView({ status: 'done', results, total: 1 }, leading(results), doc));
  assert.doesNotMatch(scan, /data-s="put"/);
  assert.match(scan, /data-s="price-slot"/);
  assert.match(scan, /Augments that do not fit are removed/);
  const low = html(scanView({ status: 'done', results: [{ slot: 'Belt', rows: [{ ...row, dps_pct: -21.3 }] }], total: 1 }, [], doc));
  assert.match(low, /Nothing higher found/);
});

test('every module of the tab parses (the tab itself needs a browser to load)', () => {
  const desk = new URL('src/desk/', web);
  for (const p of ['tabs/slot.js', ...readdirSync(new URL('slot/', desk)).map((n) => 'slot/' + n)]) {
    const got = spawnSync(process.execPath, ['--input-type=module', '--check'], { input: read('src/desk/' + p), encoding: 'utf8' });
    assert.equal(got.status, 0, p + ': ' + got.stderr);
  }
});

test('every control the views draw has its action in the tab', () => {
  const desk = new URL('src/desk/', web);
  const tabCode = read('src/desk/tabs/slot.js');
  const act = tabCode.slice(tabCode.indexOf('const ACT = {'), tabCode.indexOf('function keep()'));
  const used = new Set();
  for (const n of readdirSync(new URL('slot/', desk))) {
    const code = read('src/desk/slot/' + n);
    for (const [, a] of code.matchAll(/btn\('([\w-]+)'/g)) used.add(a);
    for (const [, a] of code.matchAll(/type: 'button'[^}]*'data-s': '([\w-]+)'/g)) used.add(a);
  }
  for (const a of used) assert.match(act, new RegExp(`(^|\\s)'?${a}'?\\(`, 'm'), a);
});

test('a stored set says what it would change on this build, and warns when the build has no feat for its weapon', () => {
  const doc = (dps, phys, mag, more = {}) => ({ damage: { total: { value: dps } }, defence: { skull: 6, rows: [{ key: 'phys', ehp: phys }, { key: 'mag', ehp: mag }] }, warnings: [], warning_codes: [], ...more });
  const look = lookOf(doc(27000, 5000, 4000), doc(14500, 4000, 4000, { warnings: ['Other.', 'No weapon feat covers it.'], warning_codes: ['x', 'weapon_feats_do_not_apply'] }));
  assert.deepEqual([look.dps, look.phys, look.warning], [[27000, 14500], [5000, 4000], 'No weapon feat covers it.']);
  const row = { id: 'a', kind: 'endgame', levels: [36, 36], aim: 'End game', role: 'melee', current: true, slots: [] };
  const said = setsView([row], 36, NOTHING_HIDDEN, '', () => 0, { a: { status: 'done', ...look } }).flat(4).filter(Boolean).map(toHTML).join('');
  assert.match(said, /−12,500 \(−46\.3 %\)/);
  assert.match(said, /−1,000 \(−20 %\)/);
  assert.match(said, /No weapon feat covers it/);
});

test('an augment level is chosen by its place in the table, and the label says the value that place holds', () => {
  const ch = { lv: [4, 8, 16, 34], v: [30, 60, 162, 327] };
  // the server counts v[option value]: each option must carry the place of the value it names
  for (const x of levelChoices(ch, 34, null)) assert.deepEqual([ch.lv[x.at], ch.v[x.at]], [x.lv, x.v]);
  assert.deepEqual(levelChoices(ch, 16, null).map((x) => x.at), [0, 1, 2]);
  assert.deepEqual(levelChoices(ch, 16, 3).map((x) => x.at), [0, 1, 2, 3], 'the held choice is listed above the level');
});

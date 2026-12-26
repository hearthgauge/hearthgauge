// The Fight, Survival and Leveling tabs as views of their documents: what they say, what they draw, and the asking
// of a slow view (once per version, the older answer dropped, cancellable).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { mergeDictionaries, setDictionary } from '../../web/src/i18n.js';
import { textOf, visibleText, walk } from '../../web/src/vdom.js';
import { FORBIDDEN } from './forbidden_words.test.mjs';

const web = new URL('../../web/', import.meta.url);
const read = (p) => readFileSync(new URL(p, web), 'utf8');
const OWN = ['heavy', 'fight', 'survival', 'leveling'].map((n) => `src/i18n/en.bench.${n}.json`);
setDictionary(mergeDictionaries(['src/i18n/en.json', 'src/i18n/en.bench.json', ...OWN].map((p) => JSON.parse(read(p)))));
globalThis.document = undefined;

const { loader, seconds, ticks } = await import('../../web/src/desk/charts.js');
const { fightView, capped } = await import('../../web/src/desk/tabs/fight.js');
const { survivalView, marginDrawing, verdictLine } = await import('../../web/src/desk/tabs/survival.js');
const { readReport, levelsView, bands, bandFor, gearView, zoneWhy, pastNote } = await import('../../web/src/desk/tabs/leveling.js');

const all = (node, tag) => { const out = []; walk(node, (n) => { if (n.tag === tag) out.push(n); }); return out; };
const clean = (node) => { const s = textOf(node); assert.doesNotMatch(s, /undefined|NaN|\bnull\b|\[object|\b(hv|ft|sv|lv|desk)\.[a-z_]+/); for (const [name, re] of FORBIDDEN) assert.doesNotMatch(s, re, name); };

const skull = (n) => ({ skull: n, held: n < 3, state: n === 1 ? 'held' : n === 2 ? 'depends' : 'not held', margin: 2 / n, margin_lo: 1 / n, margin_hi: 3 / n,
  ehp_phys: 100, ehp_mag: 90, ehp_phys_at_skull: 120, ehp_mag_at_skull: 110, time_to_live_s: n === 1 ? null : 3, heal_per_s: 1, incoming_per_s: 200,
  monster: { hp: null, hit: 600 + (n > 9 ? 1 : 0), damage: 400, dc: 50, attack: 90, chance_to_hit: 75 } });
const survivalDoc = (held) => ({ skull: 6, skulls: Array.from({ length: 10 }, (_, i) => skull(i + 1)), held,
  guards: [{ label: 'PRR: the floor for Reaper', have: 101, need: 200, ok: false, kind: 'floor' }], guards_note: 'Aims.',
  healing: [{ source: 'Potions', per_s: 1, evidence: 'D' }], healing_note: 'Note.', elements: [{ element: 'Fire', resist: 5, absorb: 100, ehp: null, immune: true }],
  points: { reaper_points: 0, changes: [], note: 'None.' }, notes: ['A note.'] });

test('survival: the skull held in words, the drawing marks each skull by a shape and a word, the tables give the figures', () => {
  const d = survivalDoc({ solo: 2, lo: 1, hi: 3, evidence: 'C', note: 'Rough.' });
  const view = survivalView(d, { width: 360, state: { stats: { prr: { label: 'PRR', value: 101 } }, defence: { rows: [{ key: 'phys', evidence: 'C' }] } } });
  clean(view);
  assert.match(textOf(view), /holds up to R2 solo/);
  assert.match(textOf(view), /Between R1 and R3/);
  const svg = marginDrawing(d.skulls, 360, 'x');
  assert.ok(svg.attrs['aria-label'].length > 40);
  assert.equal(all(svg, 'circle').length, 1);
  for (const word of ['holds', 'depends', 'does not hold']) assert.match(textOf(svg), new RegExp(word));
  assert.equal(all(view, 'tr').filter((tr) => /^R\d+/.test(textOf(tr))).length, 20);
  assert.match(textOf(view), /short by 99/);
  assert.match(textOf(view), /immune/);
  let stat = 0;
  walk(view, (n) => { if (n.attrs['data-stat'] === 'prr') stat++; });
  assert.equal(stat, 1);
});

test('survival: a wide range is said in the words of the Overview, with no single skull', () => {
  assert.equal(verdictLine({ solo: 2, lo: 1, hi: 3, evidence: 'D', mode: 'around', sentence: 'R1 to R3' }), 'R1 to R3 solo.');
});

test('survival: an unrated build has no drawing and says why', () => {
  const d = survivalDoc(null);
  d.skulls.forEach((s) => Object.assign(s, { margin: null, margin_lo: null, margin_hi: null, state: 'not rated', held: null }));
  d.notes = ['The site does not rate tank builds.'];
  const view = survivalView(d, {});
  clean(view);
  assert.equal(verdictLine(null), 'No skull is rated for this build.');
  assert.match(textOf(view), /does not rate tank/);
  assert.equal(marginDrawing(d.skulls, 600, ''), null);
});

const fightDoc = () => ({ fights: 20, dps: { value: 2000, lo: 1900, hi: 2300 }, warnings: [], notes: ['n'],
  burst: [15, 30, 60, 180].map((s) => ({ seconds: s, dps: 1900, p10: 1800, p90: 2000 })), over_time: [{ t: 5, dps: 1800 }, { t: 10, dps: 2100 }],
  time_to_kill: [{ hp: 1000, label: 'Boss', seconds: 90, lo: 80, hi: 100 }, { hp: 9e9, label: 'Giant', seconds: null, lo: null, hi: null }],
  abilities: [{ name: 'Cleave', uses_per_min: 10, cooldown_s: 5, per_use: 900, share: 0.2, evidence: 'E', note: '' }, { name: 'Idle', uses_per_min: 0, cooldown_s: null, per_use: null, share: 0, evidence: 'D', note: 'Not counted.' }],
  procs: [], unpriced: [{ name: 'Fish', reason: 'No amount.', at_most_pct: 3 }], spells: null });

test('fight: drawings with a text twin, the unused abilities folded, the allowance of what has no price said as rough', () => {
  const view = fightView(fightDoc(), { width: 360, state: { damage: { total: { evidence: 'D' }, drivers: [{ label: 'Helpless', lo: 2000, hi: 2300 }] } } });
  clean(view);
  const drawings = all(view, 'svg').filter((s) => s.attrs.role === 'img');
  assert.equal(drawings.length, 2);
  for (const s of drawings) assert.ok(s.attrs['aria-label']);
  assert.match(textOf(view), /adds nothing to this figure \(1\)/);
  assert.match(textOf(view), /At most about 3 %, a rough allowance/);
  assert.match(textOf(view), /no figure/);
  assert.match(textOf(view), /Helpless/);
});

test('fight: a caster shows spell points and control spells, and its own doubts', () => {
  const d = fightDoc();
  d.spells = { windows: [{ key: 'burst', label: 'Short', seconds: 30, dps: 1, sp_used: 2, sp_budget: 3, limited_by_spell_points: true }],
    control: [{ spell: 'Hold', effect: 'Hold', against: 'Will', dc: 40, save: 30, lands: 0.55, casts_per_min: 10, per_min: 5.5, note: '' }], control_note: 'c',
    sensitivity: [{ label: 'Cast time', lo: 1500, hi: 2000, evidence: 'D' }],
    mana: { pool: 2000, regen_per_s: 1, used_per_s: 5, runs_out_s: 100, points: [{ t: 0, sp: 2000 }, { t: 180, sp: 0 }], note: 'm' } };
  const view = fightView(d, {});
  clean(view);
  assert.match(textOf(view), /55 %/);
  assert.match(textOf(view), /run out after about 1 min 40 s/);
  assert.doesNotMatch(textOf(view), /are spent each second/);         // an average over 3 min would not add up with 100 s
  d.spells.mana.runs_out_s = null;
  assert.match(textOf(fightView(d, {})), /5 are spent each second, averaged over the three minutes/);
  assert.match(textOf(view), /Cast time/);
});

const report = () => ({ status: 'computed', G: { value: 50, lo: 40, hi: 60, evidence: 'D' }, notes: ['n'],
  dead_zones: [{ levels: [24, 36], driver: 'K1' }, { levels: [10, 11], driver: null, masked: true }],
  levels: Array.from({ length: 36 }, (_, i) => (i === 9 || i === 10 ? { level: i + 1, S_final: null, driver: null, masked: true, reason: 'hidden: unexplained' }
    : { level: i + 1, S_final: { value: 40, lo: 30, hi: 50 }, driver: i < 20 ? 'K3' : 'K1', masked: false, interpolated: i === 5 })) });

test('leveling: 36 levels drawn with a letter for what holds back, weak stretches in words, the hidden ones told apart', () => {
  const lv = readReport(report());
  const view = levelsView(lv, 360);
  clean(view);
  assert.match(textOf(view), /Levels 24 to 36/);
  assert.doesNotMatch(visibleText(view), /Levels 10 to 11/);
  const letters = (w) => all(all(levelsView(lv, w), 'svg').find((n) => n.attrs.role === 'img'), 'text').filter((n) => /lv-k/.test(n.attrs.class || '')).map(textOf);
  assert.equal(letters(760).length, 34);                               // wide: a letter under each bar
  assert.deepEqual(letters(360), ['A', 'A', 'T']);                     // narrow: one per run, cut by the hidden levels
  assert.equal(all(view, 'tbody')[0].children.length, 36);
  clean(levelsView(readReport({ status: 'not_rated', reason: 'melee and caster only', levels: [] }), 360));
});

test('leveling: the levels are said to be a first life once, and a file below level 20 gains no class level', () => {
  const words = JSON.parse(read('src/i18n/en.bench.leveling.json'));
  assert.match(words['lv.intro'], /first life: 28 build points, no tomes, no past lives/);
  assert.match(pastNote(10), /Levels 11 to 36 are still rated, with no class level and no feat added after level 10\./);
  assert.match(pastNote(30), /no feat chosen after level 30/);
  assert.doesNotMatch(pastNote(30), /class level/);
  assert.equal(pastNote(36), null);
});

test('leveling: the bands of the stored sets, the set of the build level, the set already worn', () => {
  const gear = { slots: { Goggles: { item: 'G', augments: [] } }, weapon_filigrees: [], artifact_filigrees: [] };
  const sets = { label: 'Archery', rows: [{ aim: 'Leveling', levels: [1, 4], gear, flags: [] }, { aim: 'End game', levels: [36, 36], gear, flags: ['Rough.'] }] };
  assert.deepEqual(bands(sets.rows).map((b) => b.from), [1, 36]);
  assert.equal(bandFor(bands(sets.rows), 3).from, 1);
  assert.equal(bandFor(bands(sets.rows), 30).from, 36);
  const ctx = { store: { gear } };
  const view = gearView(sets, { from: 36, to: 36 }, ctx, -1);
  clean(view);
  assert.match(textOf(view), /You are wearing this set/);
  assert.equal(all(view, 'button').find((b) => b.attrs['data-put'] !== undefined).attrs['aria-disabled'], 'true');
  assert.match(textOf(gearView(null, null, ctx, -1)), /model_data\.py/);
});

test('a slow view is asked once per version, the older question dropped, the older answer kept, and it can be stopped', async () => {
  const asked = [];
  const slow = loader({ sleep: async () => {} });
  const ask = (signal) => new Promise((ok, no) => { asked.push({ ok, no, signal }); });
  let painted = 0;
  const again = () => { painted++; };
  const tick = () => new Promise((r) => setImmediate(r));
  assert.equal(slow.sync(null, ask, again).status, 'wait');
  assert.equal(asked.length, 0);
  slow.sync('a', ask, again);
  slow.sync('a', ask, again);
  assert.equal(asked.length, 1);
  asked[0].ok({ v: 'a' });
  await tick();
  assert.equal(slow.state.doc.v, 'a');
  slow.sync('b', ask, again);
  slow.sync('c', ask, again);
  assert.equal(asked[1].signal.aborted, true);
  asked[1].ok({ v: 'b' });
  asked[2].no(Object.assign(new Error('x'), { code: 'rate_limited', reason: 'inflight' }));
  await tick(); await tick();
  assert.equal(slow.state.doc.v, 'a');
  assert.equal(asked.length, 4);                       // busy with the state: asked again
  slow.cancel();
  assert.equal(slow.state.status, 'stopped');
  assert.equal(asked[3].signal.aborted, true);
  slow.retry();
  slow.sync('c', ask, again);
  asked[4].no(Object.assign(new Error('no'), { code: 'internal_error' }));
  await tick();
  assert.equal(slow.state.status, 'error');
  assert.equal(painted, 2);
});

test('figures of the drawings', () => {
  assert.equal(seconds(3.5), '3.5 s');
  assert.equal(seconds(166.3), '2 min 46 s');
  assert.equal(seconds(119.8), '2 min');
  assert.equal(seconds(null), 'no figure');
  assert.deepEqual(ticks(2300, 4), [0, 1000, 2000, 3000]);
});

test('weight: each tab under 14 KB gzip of its own (module, words, the shared drawing code and styles)', () => {
  const gz = (p) => gzipSync(read(p), { level: 9 }).length;
  const shared = ['src/desk/charts.js', 'src/desk/fight.css', 'src/i18n/en.bench.heavy.json'].reduce((s, p) => s + gz(p), 0);
  for (const name of ['fight', 'survival', 'leveling']) {
    const size = shared + gz(`src/desk/tabs/${name}.js`) + gz(`src/i18n/en.bench.${name}.json`);
    assert.ok(size < 14 * 1024, `${name} ${size}`);
    console.log(`${name} tab ${size} B gzip`);
  }
});

test('the words of these tabs keep the tone rules of the site', () => {
  for (const p of OWN) for (const [key, words] of Object.entries(JSON.parse(read(p)))) {
    for (const [name, re] of [...FORBIDDEN, ['claim', /\b(Measured|accurate|validated|calibrated)\b/i]]) assert.doesNotMatch(words, re, `${p} ${key}: ${name}`);
  }
});

test('survival: a guard figure links only to a view that holds the same number; a column that never changes is said once', () => {
  const d = survivalDoc(null);
  d.guards = [{ label: 'Hit Points: the floor for Reaper', have: 1717, need: 2000, ok: false, kind: 'floor' }];
  const state = { stats: { hp: { label: 'Hit Points', value: 1927 } }, defence: { note: 'Priced with Reaper on.', rows: [{ key: 'phys', evidence: 'C', parts: [{ label: 'Hit Points', value: 1717 }] }] } };
  const view = survivalView(d, { state });
  clean(view);
  const have = all(view, 'button').find((b) => textOf(b) === '1,717');
  assert.equal(have.attrs['data-explain'], 'defence:phys');
  assert.equal(have.attrs['data-stat'], undefined);
  assert.match(textOf(view), /Priced with Reaper on\./);
  assert.match(textOf(view), /You have, with Reaper on/);
  assert.match(textOf(view), /The same at every skull: .*Its spell DC 50/);
});

test('leveling: a weak stretch says what holds back level by level', () => {
  const lv = readReport(report());
  assert.equal(zoneWhy(lv, { from: 24, to: 36, driver: 'K1' }), zoneWhy(lv, { from: 24, to: 36, driver: 'K3' }));
  const mixed = zoneWhy(lv, { from: 14, to: 36, driver: 'K1' });
  assert.match(mixed, /^mostly .+; .+ at levels 14 to 20$/);
});

test('fight: a share of gross damage is named so, with the net total, and is no surer than the figure', () => {
  const d = fightDoc();
  const view = fightView(d, { state: { damage: { total: { evidence: 'D' }, drivers: [], groups: [{ key: 'abilities', value: 399.4 }] } } });
  clean(view);
  assert.match(textOf(view), /Share before the normal attacks it replaces/);
  assert.match(textOf(view), /abilities add 399 DPS/);
  assert.equal(capped('E', 'D'), 'D');
  assert.equal(capped('D', 'E'), 'D');
});

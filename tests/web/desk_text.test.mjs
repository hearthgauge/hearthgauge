// The build as text for others, the link that carries an opened file, the refusals of a short link and the comparison
// of two builds.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { setDictionary, mergeDictionaries } from '../../web/src/i18n.js';
import { BASE, docFor } from './desk_helpers.mjs';

const words = (name) => JSON.parse(readFileSync(new URL('../../web/src/i18n/' + name, import.meta.url), 'utf8'));
setDictionary(mergeDictionaries(['en.json', 'en.bench.json', 'en.bench.overview.json', 'en.bench.text.json', 'en.bench.compare.json'].map(words)));
const { cut, esc, fullBlocks, patient, render, summaryBlocks, treeNames } = await import('../../web/src/desk/text/index.js');
const { carry, readShort } = await import('../../web/src/desk/link.js');
const { workFrom } = await import('../../web/src/desk/encode.js');
const { carryRefusal, linkRefusal, shareView } = await import('../../web/src/desk/share.js');
const { compareBuilds, only } = await import('../../web/src/desk/compare/diff.js');
const { conditionsSummary, notDefault } = await import('../../web/src/desk/head.js');
const { cleanFigures } = await import('../../web/src/builds/record.js');

const hostile = 'x**y** [url=a]b[/url] @everyone\nsecond `line` \u202e';
const character = (over = {}) => ({ name: 'N', race: 'Human', alignment: 'True Neutral', level: 22, classes: Array(20).fill('Fighter'), points: 36, scores: {}, raises: { 4: 'Strength' }, tomes: {},
  past_lives: { class: { Fighter: 3 }, race: {}, epic: {}, iconic: {} }, skills: { Balance: [1, 0.5] }, feats: [{ level: 1, slot: 'Standard', name: 'Power Attack' }, { level: 21, slot: 'Epic Feat', name: 'Toughness' }],
  unlocks: [], enhancements: [{ tree: 'Kensei', id: 'K1', pick: null, ranks: 3 }], destinies: [], reaper: [], ...over });
const state = (name, gear = BASE) => {
  const doc = docFor({ gear, conditions: {} });
  doc.build.name = name;
  return Object.assign(doc, { data: { game_update: '82' } });
};

test('what a player typed stays on one line and cannot open a tag, a style or a mention', () => {
  assert.equal(esc('bb', hostile), 'x**y** (url=a)b(/url) @everyone second `line`');
  const md = esc('md', hostile);
  assert.ok(md.includes('x\\*\\*y\\*\\*') && md.includes('\\`line\\`') && md.includes('@\u200beveryone') && !md.includes('\n'));
  assert.ok(!esc('plain', hostile).includes('\u202e'));
  const bb = render([{ k: 'title', name: '[b]' }, { k: 'item', text: 'a' }, { k: 'item', text: 'b' }, { k: 'line', text: 'c' }], 'bb');
  assert.equal(bb, '[b](b)[/b]\n[list]\n[*]a\n[*]b\n[/list]\nc');
});

test('the summary in Markdown reads as before and takes the two other formats', () => {
  const text = '**T** - Human\n\nChanges:\n- Boots: put in X [Diamond]\nhttps://example/bench?build=a_b';
  assert.equal(render(summaryBlocks(text), 'md'), text);
  assert.equal(render(summaryBlocks(text), 'plain'), 'T - Human\n\nChanges:\n- Boots: put in X [Diamond]\nhttps://example/bench?build=a_b');
  assert.match(render(summaryBlocks(text), 'bb'), /\[list\]\n\[\*\]Boots: put in X \(Diamond\)\n\[\/list\]\nhttps:/);
});

test('Discord text is cut at line ends into messages of 2,000 characters', () => {
  const lines = Array.from({ length: 300 }, (_, i) => `- line ${i} ` + 'a'.repeat(20));
  const parts = cut(lines.join('\n'));
  assert.ok(parts.length > 1 && parts.every((p) => p.length <= 2000));
  assert.deepEqual(parts.join('\n').split('\n'), lines);
  const long = cut('b'.repeat(4500));
  assert.deepEqual(long.map((p) => p.length), [2000, 2000, 500]);
  assert.deepEqual(cut(''), []);
});

test('the full build: levels with their feats, trees with ranks, gear, the link', async () => {
  const load = async (file) => (file === 'ref-trees-index.json' ? { rows: [{ n: 'Kensei', file: 'k.json' }] } : { rows: [{ id: 'K1', n: 'Kensei: Focus' }] });
  const value = character();
  const names = await treeNames([value], load);
  const view = { value, scores: [{ ability: 'Strength', base: 16, race: 0, raises: 1, tome: 7, total: 24 }], trees: { enhancements: [{ tree: 'Kensei', spent: 5 }] } };
  const text = render(fullBlocks({ doc: state('T'), view, names, assumed: 'Assumed: x.', link: 'https://x/1' }), 'plain');
  for (const part of [/^T - Human, Fighter 20, /, /Strength 24 \(base 16/, /\n1\. Fighter · Power Attack\n/, /\n4\. Fighter · \+1 Strength\n/, /\n21\. Epic · Toughness\n/,
    /Kensei \(points spent: 5\)\n- Focus, rank 3/, /Goggles: Old Goggles/, /Balance 1\.5/, /Assumed: x\./, /https:\/\/x\/1$/]) assert.match(text, part);
  const without = render(fullBlocks({ doc: state('T'), view: null }), 'plain');
  assert.match(without, /Old Goggles/);
  assert.doesNotMatch(without, /Level by level/);
});

test('the link of a file carries the character and the whole gear, never a name that was not typed', async () => {
  const gear = BASE, c = character({ name: 'Secretname' });
  const { w, path } = await carry({ character: c, gear, conditions: { skull: 3 }, engine: 'melee-thf' }, '', 'n0123456789abcdef');
  assert.equal(path, '/bench?new=n0123456789abcdef#w=' + w);
  const data = await readShort(w);
  assert.equal(data.b.name, 'New character');
  assert.ok(!JSON.stringify(data).includes('Secretname'));
  assert.equal(data.s, 'melee-thf');
  const work = workFrom(data.d, { slots: {}, weapon_filigrees: [], artifact_filigrees: [] });
  assert.deepEqual(Object.keys(work.gear.slots).sort(), ['Goggles', 'Necklace', 'Weapon1']);
  assert.equal(work.conditions.skull, 3);
  assert.equal((await readShort((await carry({ character: c, gear, conditions: {} }, 'Bob')).w)).b.name, 'Bob');
});

test('a sentence for each refusal of a short link, and a busy server is asked again', async () => {
  const cases = [{ code: 'rate_limited', reason: 'hour' }, { code: 'rate_limited', reason: 'day' }, { code: 'busy' }, { code: 'read_only' }, { code: 'unmaintained' }, { code: 'stopped' },
    { code: 'payload_too_large' }, { code: 'input_rejected' }, { code: 'pass_blocked' }, { code: 'network' }, { code: 'gone' }, { code: 'forbidden' }, { code: 'x' }];
  const said = cases.map(linkRefusal);
  assert.equal(new Set(said).size, cases.length);
  assert.ok(said.every((s) => !s.startsWith('desk.')));
  let n = 0;
  assert.equal(await patient(async () => { if (n++ < 2) throw Object.assign(new Error(), { reason: 'inflight' }); return 'ok'; }, async () => {}), 'ok');
  await assert.rejects(patient(async () => { throw new Error('no'); }, async () => {}));
});

test('the dialog: the short link only on a press, long Discord text in numbered messages', () => {
  const walk = (v, out = []) => { if (Array.isArray(v)) v.forEach((x) => walk(x, out)); else if (v && typeof v === 'object') { out.push(v); walk(v.children, out); } return out; };
  const acts = (v) => walk(v).map((n) => (n.attrs || n.props || {})['data-s']).filter(Boolean);
  const base = { kind: 'file', link: '', said: {}, share: null, busy: '', exported: { status: 'wait' }, post: '' };
  assert.ok(acts(shareView({ ...base, shortable: true })).includes('make-short'));
  const made = acts(shareView({ ...base, shortable: true, short: { url: 'https://x/bench?l=abcdefghij' } }));
  assert.ok(made.includes('copy-short') && made.includes('delete-short') && !made.includes('make-short'));
  const long = acts(shareView({ ...base, post: Array(200).fill('a'.repeat(30)).join('\n') }));
  assert.equal(long.filter((a) => a === 'copy-post').length, 4);
});

test('two builds: figures with their difference, and only what differs', () => {
  const a = state('A'), b = state('B', { slots: { Goggles: { item: 'New', augments: [] }, Necklace: BASE.slots.Necklace }, weapon_filigrees: [{ name: 'F', rare: true }], artifact_filigrees: [] });
  const d = compareBuilds({ doc: a, character: character() }, { doc: b, character: character({ race: 'Dwarf', feats: [{ level: 1, slot: 'Standard', name: 'Dodge' }], enhancements: [{ tree: 'Kensei', id: 'K1', pick: null, ranks: 1 }] }) });
  assert.deepEqual(d.gear.map((r) => [r.what, r.b]), [['Main hand', '-'], ['Goggles', 'New']]);
  assert.deepEqual(d.feats, { a: ['Power Attack', 'Toughness'], b: ['Dodge'] });
  assert.deepEqual(d.character.map((r) => r.what), ['Race']);
  assert.deepEqual(d.trees, [{ tree: 'Kensei', a: 3, b: 1, rows: [{ what: 'K1', a: 'rank 3', b: 'rank 1' }] }]);
  assert.deepEqual(d.filigrees, { a: [], b: ['F (rare)'] });
  assert.equal(d.figures.find((f) => f.what === 'Melee Power').dir, 'down');
  assert.equal(d.damage[0].dir, 'down');
  assert.deepEqual(only(['x', 'x', 'y'], ['x']), ['x', 'y']);
  const unread = compareBuilds({ doc: a, character: null }, { doc: b, character: character() });
  assert.equal(unread.feats, null);
  assert.equal(unread.trees, null);
});

test('a build no link can carry: the tree is named, never the internal id, and no name field is left', () => {
  const said = carryRefusal({ code: 'bad_request', message: "Unknown element of Inquisitive 'InquisitiveNoHoldsBarred'. Pick a name from the lists of the page." });
  assert.match(said, /Inquisitive tree/);
  assert.doesNotMatch(said, /NoHoldsBarred/);
  const walk = (v, out = []) => { if (Array.isArray(v)) v.forEach((x) => walk(x, out)); else if (v && typeof v === 'object') { out.push(v); walk(v.children, out); } return out; };
  const named = (over) => walk(shareView({ kind: 'file', link: '', said: {}, share: null, busy: '', exported: { status: 'wait' }, post: '', ...over }))
    .some((n) => (n.attrs || n.props || {})['data-s'] === 'name');
  assert.equal(named({}), true);
  assert.equal(named({ linkWhy: said }), false);
});

test('the stances a shared build came with are its own, not a change of the reader', () => {
  const doc = state('S'), toggles = { Precision: true, Blocking: false };
  const work = { gear: null, engine: null, conditions: { toggles } }, opened = { toggles: { Blocking: false, Precision: true } };
  assert.match(conditionsSummary(doc, work, opened), /2 stances or boosts set by this build/);
  assert.equal(notDefault(work, opened), false);
  assert.match(conditionsSummary(doc, work), /2 stances or boosts changed/);
  assert.equal(notDefault(work), true);
  assert.equal(notDefault({ ...work, conditions: { toggles, skull: 3 } }, opened), true);
});

test('an imported level is a whole number from 1 to 40; a damage source reads as in the Damage tab', () => {
  for (const level of [1e308, 0, 41, 3.5, '20']) assert.equal(cleanFigures({ level }).level, null);
  assert.equal(cleanFigures({ level: 36, race: ['Human'] }).level, 36);
  assert.equal(cleanFigures({ race: ['Human'] }).race, '');
  const a = state('A');
  a.damage.rows = [{ name: 'Weapon', value: 1080.6 }];
  const row = compareBuilds({ doc: a, character: null }, { doc: a, character: null }).damage[0];
  assert.equal(row.a, '1,080');
});

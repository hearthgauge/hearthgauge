// The Overview tab and the "Share or save" dialog: pure views, read without a browser.
import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { setDictionary, mergeDictionaries } from '../../web/src/i18n.js';
import { toHTML, textOf, walk } from '../../web/src/vdom.js';
import { docFor, BASE, fakeClock, flush, manualClient } from './desk_helpers.mjs';
import { createStore } from '../../web/src/desk/state.js';
import { bringsText, gains, gainSection, hitAnswer, libraryLines, styleName, placedIndex, reachAnswer, ruleAnswer, libraryFigures, overview } from '../../web/src/desk/tabs/overview.js';
import { changeLine, listText, postNow, postText, shareView } from '../../web/src/desk/share.js';

const read = (p) => JSON.parse(readFileSync(new URL('../../web/src/' + p, import.meta.url), 'utf8'));
setDictionary(mergeDictionaries([read('i18n/en.json'), read('i18n/en.bench.json'), read('i18n/en.bench.overview.json')]));

const doc = (gear = null, patch = {}) => Object.assign(docFor({ gear, conditions: {} }), { data: { game_update: '82', refreshed_on: 'd' }, rules: { ok: true, errors: [], notes: [] } }, patch);
const work = (gear = null, conditions = {}, engine = null) => ({ gear, conditions, engine });
const styles = { min_count: 5, styles: { 'melee-thf': { label: 'Two-handed melee', builds: [1, 2, 3, 4, 5, 6].map((n) => ({ id: 'b' + n, value: n / 10, lo: n / 10, hi: n / 10 })) } } };
const entry = (over = {}) => ({ status: 'ok', source: { kind: 'file' }, common: {}, retry() {}, vm: { scored: true, engine: { value: 'melee-thf' }, index: { value: 0.3, lo: 0.29, hi: 0.31, evidence: 'D' }, stamps: { engineVersion: '' }, rules: { status: 'ok', checks: [] }, skull: { value: 0, evidence: 'C' } }, ...over });
const buttons = (node) => { const out = []; walk(node, (n) => { if (n.tag === 'button') out.push(n.attrs); }); return out; };

test('a change of gear moves the library figure in proportion to the Estimated DPS, and says so', () => {
  const a = doc(), b = doc({ slots: { Goggles: BASE.slots.Goggles }, weapon_filigrees: [], artifact_filigrees: [] });
  const at = placedIndex(entry(), b, a, work(b.gear.value), { kind: 'file' });
  assert.equal(at.ratio, b.damage.total.value / a.damage.total.value);
  assert.ok(Math.abs(at.index.value - 0.3 * at.ratio) < 1e-9);
  assert.equal(placedIndex(entry(), b, a, work(null, { skull: 3 }), { kind: 'file' }).ratio, 1);      // conditions alone do not move it
  assert.equal(placedIndex({ ...entry(), kit: true, kb: { damage: { value: 1, lo: 1, hi: 1 }, engine_version: 'x' }, vm: null }, b, a, work(b.gear.value), { kind: 'library' }).ratio, 1);
  const text = textOf(hitAnswer(b, a, work(b.gear.value), entry(), styles));
  assert.match(text, /Your gear changed/);
  assert.match(text, /third/);
  assert.doesNotMatch(textOf(hitAnswer(a, a, work(), entry(), styles)), /Your gear changed/);
});

test('every answer keeps its evidence word and leads to its tab', () => {
  const a = doc();
  for (const [node, tab] of [[hitAnswer(a, a, work(), entry(), styles), 'damage'], [ruleAnswer(a, entry(), false), 'rules'],
    [reachAnswer(a, entry(), null, { claims: null, tolerance: 3 }, 'melee'), 'survival']]) {
    assert.ok(buttons(node).some((b) => b['data-tab'] === tab), tab);
    // the rules answer says how it was checked instead of an evidence word
    if (tab === 'rules') assert.match(textOf(node), /Checked against DDO Builder's rules, not in game\./);
    else assert.match(toHTML(node), /class="ev"/);
  }
});

test('rules: the report for the build as opened, the document once the gear changed', () => {
  const broken = doc(null, { rules: { ok: false, errors: [{ text: 'Cleave needs Power Attack', slot: '' }], notes: [] } });
  assert.match(textOf(ruleAnswer(broken, entry(), true)), /1 rule broken|Cleave needs Power Attack/);
  assert.doesNotMatch(textOf(ruleAnswer(broken, entry(), false)), /Cleave/);
});

test('the Reaper reach of a changed version comes from the survival view', () => {
  const c = { claims: null, tolerance: 3 };
  const text = textOf(reachAnswer(doc(), entry(), { status: 'ok', data: { held: { solo: 6, evidence: 'C' } } }, c, 'melee'));
  assert.match(text, /R6/);
  assert.match(text, /With your changes/);
  assert.match(textOf(reachAnswer(doc(), entry(), { status: 'pending' }, c, 'melee')), /Working out/);
});

test('where to gain: the three items that bring least, and the lines that count for nothing', () => {
  const d = doc();
  d.gear.slots[0].lines = [{ text: '+1 lost', state: 'beaten', by: 'Ring' }, { text: '+2 kept', state: 'counted' }, { text: 'flavour', state: 'not_counted' }];
  const row = (slot, dps) => ({ slot, dps, dps_pct: dps / 10, ehp_pct: 0, lost: [], sets_lost: [], note: '' });
  const g = gains(d, { status: 'ok', data: { rows: [row('Goggles', -100), row('Necklace', 0), row('Weapon1', -900), row('Gone', 0)] } });
  assert.deepEqual(g.least.map((r) => r.slot), ['Necklace', 'Goggles', 'Weapon1']);
  assert.equal(g.total, 1);
  assert.match(bringsText(row('x', 0)), /same DPS/);
  const text = textOf(gainSection(d, { status: 'wait' }));
  assert.match(text, /\+1 lost/);
  assert.match(text, /beaten by Ring/);
  assert.doesNotMatch(text, /flavour/);
  assert.equal(gains(d, { status: 'wait' }).least, null);
  const bare = doc({ slots: {}, weapon_filigrees: [], artifact_filigrees: [] });
  assert.match(textOf(gainSection(bare, { status: 'ok', data: { rows: [] } })), /Nothing is worn/);
});

const change = (over) => ({ kind: 'item', slot: 'Boots', new: 'New Boots', old: 'Old Boots', from: '', detail: '', where: 'Drops in X.', pack: 'P', raid: true, ...over });

test('a change is said with where the new item drops', () => {
  assert.match(changeLine(change()), /Boots: put in New Boots instead of Old Boots/);
  assert.match(listText([change()]), /\(Drops in X; pack: P; raid\)/);
  assert.match(changeLine(change({ new: '' })), /take off Old Boots/);
  assert.match(changeLine(change({ from: 'First ring' })), /move New Boots here from First ring/);
});

test('the forum text gives what changed, before and after, the assumptions and the link', () => {
  const a = doc(), b = doc({ slots: { Goggles: BASE.slots.Goggles }, weapon_filigrees: [], artifact_filigrees: [] });
  const text = postText({ doc: b, docA: a, work: work(b.gear.value), report: '**T** - Human\nReaper solo: R1', changes: [change()], link: 'https://example/x' });
  for (const part of [/As opened:/, /Changes:/, /New Boots/, /Estimated DPS: 3,000 -> 1,000/, /Assumed:/, /not a combat log/, /https:\/\/example\/x$/]) assert.match(text, part);
  assert.match(postText({ doc: a, docA: a, work: work() }), /Estimated DPS: 3,000 \(/);
});

test('the dialog says what each way out contains and who reads it; the report page is for a file only, the file for what a file or a complete file can hold', () => {
  const base = { link: '', post: 'text', exported: { status: 'ok', data: { changes: [], build_text: 'b', gear_text: 'g', warnings: [] } }, said: {}, share: null, busy: '', ready: true, gearChanged: true };
  const of = (kind, extra = {}) => shareView({ ...base, kind, ...extra });
  const file = of('file'), example = of('example', { link: 'https://x' });
  assert.equal(textOf(file).split('Who can read it').length - 1, 5);
  // no change: no list of changes; a build that is not a file of the visitor's has no report section
  assert.doesNotMatch(textOf(file), /List of changes/);
  assert.match(textOf(of('file', { character: '1 character change' })), /List of changes/);
  assert.doesNotMatch(textOf(example), /Shared report page/);
  assert.ok(buttons(file).some((b) => b['data-s'] === 'save-file'));
  assert.ok(buttons(file).some((b) => b['data-s'] === 'share'));
  assert.ok(!buttons(example).some((b) => b['data-s'] === 'share'));
  // an example, a library build or a new one is written as a complete file (docs/editor.md), changed or not
  for (const kind of ['example', 'library', 'new']) assert.ok(buttons(of(kind, { gearChanged: false })).some((b) => b['data-s'] === 'save-file'), kind);
  assert.ok(buttons(of('file', { gearChanged: false, character: '1 character change' })).some((b) => b['data-s'] === 'save-file'));
  assert.ok(buttons(example).some((b) => b['data-s'] === 'copy-link'));
  assert.ok(!buttons(file).some((b) => b['data-s'] === 'copy-link'));
  assert.ok(!buttons(of('file', { gearChanged: false })).some((b) => b['data-s'] === 'save-file'));
  const shared = of('file', { share: { url: 'https://x/r/1', token: 'k' } });
  assert.ok(buttons(shared).some((b) => b['data-s'] === 'copy-delete'));
});

const kbEntry = (over = {}) => ({ status: 'ok', source: { kind: 'library' }, common: {}, retry() {}, vm: null, row: { style: 'melee-thf' }, kit: false,
  kb: { engine_version: '', rules_errors: 0, damage: { value: 0.3, lo: 0.29, hi: 0.31, evidence: 'D' }, leveling: { value: 58.1, lo: 36, hi: 61, evidence: 'D' }, reaper: { value: 9, lo: 8, hi: 10, evidence: 'D' } }, ...over });

test('a library build puts its four answers in the text, with their evidence words, and never an empty heading', () => {
  const a = doc(), c = { styles, claims: null, tolerance: 3 };
  const answers = libraryLines(kbEntry(), a, c);
  assert.equal(answers.length, 4);
  for (const line of answers) assert.match(line.replace(/\.$/, ''), /\(.+\)$/);
  const b = doc({ slots: { Goggles: BASE.slots.Goggles }, weapon_filigrees: [], artifact_filigrees: [] });
  assert.match(postText({ doc: b, docA: a, work: work(b.gear.value), answers, changes: [change()] }), /\nAs opened:\nDamage:/);
  assert.doesNotMatch(postText({ doc: b, docA: a, work: work(b.gear.value), changes: [change()] }), /As opened:/);
  // the style placed is the library's, not the one the desk reads now
  assert.equal(placedIndex(kbEntry({ row: { style: 'bow' } }), a, a, work(), { kind: 'library' }).engine, 'bow');
});

test('a figure that two rows carry is listed once in the text', () => {
  const figure = (value) => ({ key: 'force', label: 'Force Spell Power', unit: '', value });
  const a = doc(), b = doc({ slots: { Goggles: BASE.slots.Goggles }, weapon_filigrees: [], artifact_filigrees: [] });
  a.figures = [figure(973), { ...figure(973), key: 'force2' }];
  b.figures = [figure(948), { ...figure(948), key: 'force2' }];
  assert.equal(postText({ doc: b, docA: a, work: work(b.gear.value) }).split('Force Spell Power').length - 1, 1);
});

test('the off hand is not offered to handwraps or a bow', () => {
  for (const [type, offered] of [['Handwraps', false], ['Longbow', false], ['Kama', true], ['Great Crossbow', true]]) {
    const d = doc();
    d.gear.slots = [{ slot: 'Weapon1', item: 'x', lines: [], sockets: [], weapon: { type, handed: 'one-handed' } }, { slot: 'Weapon2', item: '', lines: [], sockets: [], weapon: null }];
    assert.equal(gains(d, { status: 'wait' }).empty.includes('Weapon2'), offered, type);
  }
});

test('under R1 the drawing fills "below R1" and only outlines the margin; a gear change that moves nothing is still said', () => {
  const c = { claims: null, tolerance: 3 };
  const node = reachAnswer(doc(), entry(), null, c, 'melee');
  const cells = [];
  walk(node, (n) => { if (n.tag === 'li') cells.push(n.attrs.class || ''); });
  assert.equal(cells.length, 11);
  assert.equal(cells[0], 'in under');
  assert.ok(!cells.slice(1).includes('in'));
  assert.ok(cells.includes('margin'));
  const around = textOf(reachAnswer(doc(), entry({ vm: { scored: true, skull: { value: 5, evidence: 'D' } } }), null, c, 'warlock'));
  assert.doesNotMatch(around, /fitted to a few player reports/);
  const a = doc();
  assert.match(textOf(hitAnswer(a, a, work(a.gear.value), entry(), styles)), /placing does not move/);
  assert.equal(styleName('Eldritch Blast warlock'), 'Eldritch Blast warlock');
  assert.equal(styleName('Two-handed melee'), 'two-handed melee');
});

test('no forum text while the last change is still being priced', async () => {
  const client = manualClient(), store = createStore({ client, clock: fakeClock() });
  const priced = (request) => Object.assign(docFor(request), { data: { game_update: '82' } });
  const opening = store.open({ kind: 'example', id: 'sample-1' });
  await flush();
  await client.sent[0].ok(priced(client.sent[0].request));
  await opening;
  const now = () => postNow({ store, doc: store.doc, entry: { status: 'ok' }, exported: { status: 'ok', data: { changes: [change()] } }, report: '', answers: [], link: 'https://x/?v=1' });
  assert.match(now(), /Estimated DPS: 3,000/);
  store.without('Necklace');
  await flush();
  assert.equal(now(), '');                                 // the answer is late: nothing is said rather than the old figure
  const asked = client.states().at(-1);
  await asked.ok(priced(asked.request));
  assert.match(now(), /Changes:/);
  assert.match(now(), /Estimated DPS: 3,000 -> 2,000/);
});

// web/data/ is the site's own data: a public copy has none until it is made
const noData = !existsSync(new URL('../../web/data/library-builds.json', import.meta.url));
test('every library build the desk can open gets its four answers, with or without published figures', { skip: noData }, () => {
  const file = (p) => JSON.parse(readFileSync(new URL('../../web/' + p, import.meta.url), 'utf8'));
  const a = doc();
  let without = 0;
  for (const id of Object.keys(file('data/library-builds.json').builds).filter((x) => /^[0-9a-f]{8}$/.test(x))) {
    const e = { status: 'ok', source: { kind: 'library' }, common: {}, retry() {}, ...libraryFigures(file('kb/builds/' + id + '.json')) };
    if (!e.kb) without++;
    for (const survival of [null, { status: 'pending' }, { status: 'ok', opened: true, data: { held: null } }]) {
      const text = textOf(overview({ doc: a, docA: a, work: work(), entry: e, survival, slots: { status: 'wait' }, c: { styles, claims: null, tolerance: 3, today: new Date() } }));
      if (!e.kb) assert.match(text, /Not rated in the library/, id);
      if (e.kit && e.kb) assert.match(textOf(hitAnswer(a, a, work(), e, styles)), e.listed ? /not the gear listed here/ : /./, id);
    }
    libraryLines(e, a, { styles, claims: null, tolerance: 3 });
  }
  assert.ok(without > 0, 'the case without figures is covered');
});

test('a figure that assumes a weapon is not placed among real builds', () => {
  const a = doc(null, { warnings: ['No weapon is worn: a stand-in weapon is assumed.'], warning_codes: ['stand_in_weapon'] });
  const text = textOf(hitAnswer(a, a, work(), entry(), styles));
  assert.match(text, /Not placed among other builds/);
  assert.doesNotMatch(text, /third/);
});

test('a fighting style that does not fit the weapon is said on the overview, not only under Conditions', () => {
  const said = 'A Great Axe (Great Axe) does not fit the fighting style chosen (bow).';
  const a = doc(null, { warnings: [said], warning_codes: ['style_weapon_mismatch'] });
  for (const e of [entry(), entry({ status: 'pending' }), entry({ vm: { ...entry().vm, scored: false } })])
    assert.ok(textOf(hitAnswer(a, a, work(), e, styles)).includes(said), e.status);
});

test('no download while the main hand is empty, and the dialog says why once', () => {
  const state = { kind: 'file', link: '', gearChanged: true, unarmed: true, said: {}, busy: '', post: '', share: null,
    exported: { status: 'ok', data: { changes: [], warnings: [], file_differs: [{ text: 'x', names: [] }], build_text: 'a', gear_text: 'a' } } };
  const view = shareView(state);
  assert.ok(!buttons(view).some((b) => b['data-s'] === 'save-file'));
  assert.equal(textOf(view).match(/main hand is empty/g).length, 1);
});

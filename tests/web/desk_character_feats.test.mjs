// The Feats and Skills parts of the Character tab, read from their views with a hand-made answer of the server.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { mergeDictionaries, setDictionary } from '../../web/src/i18n.js';
import { textOf, walk } from '../../web/src/vdom.js';
import createFeats, { nameRank, nextEmpty, slotRows, withFeat } from '../../web/src/desk/character/feats.js';
import createSkills, { asOpened, changeSkill, levelFor, ranksOf, spentAt } from '../../web/src/desk/character/skills.js';
import { flush } from './desk_helpers.mjs';

const i18n = new URL('../../web/src/i18n/', import.meta.url);
setDictionary(mergeDictionaries(['en.json', ...readdirSync(i18n).filter((n) => /^en\.bench(\.[\w-]+)?\.json$/.test(n))].map((n) => JSON.parse(readFileSync(new URL(n, i18n), 'utf8')))));
const fixture = JSON.parse(readFileSync(new URL('./fixtures/bench-character.json', import.meta.url), 'utf8'));
const clone = (v) => JSON.parse(JSON.stringify(v));
const byK = (n, k) => { let out = null; walk(n, (x) => { if (x.attrs['data-k'] === k) out = x; }); return out; };
const keysOf = (n, prefix) => { const out = []; walk(n, (x) => { const k = x.attrs['data-k']; if (k && k.startsWith(prefix)) out.push(k); }); return out; };
const click = (view, k) => { const node = byK(view, k); assert.ok(node, k); node.attrs.onclick({ currentTarget: null }); };

function fakeApi(part, more = {}) {
  const api = {
    key: part, part, data: fixture, value: clone(fixture.value), base: clone(fixture.value), removed: [], busy: false, stale: false, doc: null,
    asked: [], sets: [],
    set(patch) { this.sets.push(patch); this.value = { ...this.value, ...patch }; },
    ask(channel, ask) { this.asked.push(ask); return Promise.resolve({ ...fixture }); },
    load: async (name) => (name === 'ref-feats.json' ? { files: [{ file: 'one' }] } : { rows: [{ n: 'Toughness', t: 'More hit points.', r: ['a body'] }] }),
    say() {}, refresh() {},
    ...more,
  };
  return api;
}

test('feats: every slot in level order, the broken one says why, a click fills the slot and opens the next empty one', async () => {
  const part = createFeats(), api = fakeApi('feats');
  let view = part.view(api);
  assert.match(textOf(view), /4 of 6 feat slots filled|of \d+ feat slots filled/);
  assert.match(textOf(view), /Breaks a rule: needs Base Attack Bonus 4/);
  const { rows } = slotRows(fixture, api.value.feats);
  const empty = rows.find((r) => !r.name);
  click(view, 'ch:slot:' + empty.id);
  view = part.view(api);
  assert.deepEqual(api.asked, [{ feat: { level: empty.level, slot: empty.slot } }]);
  await flush();
  view = part.view(api);
  assert.equal(api.asked.length, 1, 'the same slot of the same character is asked once');
  assert.match(textOf(view), /Not allowed here \(1\)/);
  assert.match(textOf(view), /needs Base Attack Bonus 8/);
  byK(view, 'ch:opt:' + empty.id + ':Toughness').attrs.onfocus({ currentTarget: null });
  assert.match(textOf(part.view(api)), /More hit points\./);
  click(part.view(api), 'ch:opt:' + empty.id + ':Toughness');
  assert.deepEqual(api.sets.at(-1).feats.at(-1), { level: empty.level, slot: empty.slot, name: 'Toughness' });
  view = part.view(api);
  const next = nextEmpty(slotRows(fixture, api.value.feats).rows, empty.id);
  if (next) assert.equal(byK(view, 'ch:slot:' + next.id).attrs['aria-expanded'], 'true');
});

test('feats: the change of the Estimated DPS is said once priced; granted feats are folded', () => {
  const part = createFeats(), doc = { damage: { total: { value: 1000 } } };
  const api = fakeApi('feats', { doc });
  const { rows } = slotRows(fixture, api.value.feats);
  click(part.view(api), 'ch:slot:' + rows[0].id);
  click(part.view(api), 'ch:feat:clear');
  assert.match(textOf(part.view(api)), /Taken out: Power Attack\. Working out the figures\./);
  api.doc = { damage: { total: { value: 900 } } };
  assert.match(textOf(part.view(api)), /Estimated DPS: −100 \(−10 %\)/);
  assert.doesNotMatch(textOf(part.view(api)), /Heavy Armor Proficiency/);
  click(part.view(api), 'ch:granted:1');
  assert.match(textOf(part.view(api)), /Heavy Armor Proficiency from Fighter/);
});

test('feats: back to the feats as opened is the list as opened; a feat without a slot is listed', () => {
  const value = clone(fixture.value), row = slotRows(fixture, value.feats).rows[0];
  const out = { ...value, feats: withFeat(value, fixture.value, row, '') };
  assert.equal(out.feats.length, value.feats.length - 1);
  assert.equal(withFeat(out, fixture.value, row, row.name), fixture.value.feats);
  assert.deepEqual(slotRows(fixture, [{ level: 30, slot: 'Epic Feat', name: 'Gone' }]).loose.map((f) => f.name), ['Gone']);
});

const row = { name: 'Balance', ability: 'Dexterity', class_at: [false, false, true], max: 6 };
const byLevel = [{ of: 4 }, { of: 1 }, { of: 1 }];

test('skills: a point goes to a class level first, under the cap and the points of the level', () => {
  assert.equal(levelFor({}, row, byLevel, 3), 2);
  assert.equal(levelFor({ Balance: [0, 0, 1] }, row, byLevel, 3), 0);
  const full = changeSkill({}, row, 'max', byLevel, 3);
  assert.deepEqual(full.Balance, [4, 1, 1]);
  assert.equal(ranksOf(full.Balance, row), 3.5);
  assert.equal(spentAt(full, 0), 4);
  assert.deepEqual(changeSkill(full, row, -1, byLevel, 3).Balance, [4, 1, 0]);
  assert.equal(changeSkill({}, row, -1, byLevel, 3), null);
  assert.equal(changeSkill({ Jump: [4, 1, 1] }, row, 1, byLevel, 3), null, 'no point left at any level');
});

test('skills: back to the numbers as opened is the grid as opened', () => {
  const base = { Jump: [1, 1] };
  assert.equal(asOpened({ Jump: [1, 1, 0], Balance: [0, 0, 0] }, base).Jump, base.Jump);
  assert.deepEqual(Object.keys(asOpened({ Jump: [1, 1, 0], Balance: [0, 0] }, base)), ['Jump']);
  assert.deepEqual(asOpened({ Jump: [0, 0] }, base).Jump, [0, 0]);
  assert.equal(asOpened({ Balance: [0] }, null), null);
});

test('skills: one row per skill, points left by level, overspending said plainly', () => {
  const part = createSkills(), api = fakeApi('skills');
  api.value.skills = { Intimidate: [9, 1, 1, 1] };
  api.doc = { stats: { 'skill.Intimidate': { value: 71 } } };
  const view = part.view(api);
  assert.equal(keysOf(view, 'ch:max:').length, fixture.skills.length);
  assert.match(textOf(view), /Level 1 spends 9 skill points, the level gives 8\./);
  assert.match(textOf(view), /71/);
  click(view, 'ch:none:Intimidate');
  assert.deepEqual(Object.values(api.sets.at(-1).skills.Intimidate).reduce((a, b) => a + b), 0);
  click(part.view(api), 'ch:max:Jump');
  assert.ok(ranksOf(api.value.skills.Jump, fixture.skills[2]) > 0);
});

test('skills: a build that does not say its skills says what the figures assume', () => {
  const part = createSkills(), api = fakeApi('skills');
  api.value.skills = null;
  assert.match(textOf(part.view(api)), /assume full ranks/);
  assert.match(textOf(createSkills().view(fakeApi('skills', { data: null, value: null, error: '' }))), /Reading the character/);
});

test('a feat search puts the names first', () => {
  assert.ok(nameRank('Toughness', 'toughness') < nameRank('Epic Toughness', 'toughness'));
  assert.ok(nameRank('Epic Toughness', 'toughness') < nameRank('Magical Training', 'toughness'));
});

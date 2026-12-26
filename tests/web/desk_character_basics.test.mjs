// The parts Basics and Past lives of the Character tab: what they draw, and what each control changes in the character.
import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { mergeDictionaries, setDictionary, t } from '../../web/src/i18n.js';
import { textOf, walk } from '../../web/src/vdom.js';
import createBasics, { paint, setLevel, setTome, totals } from '../../web/src/desk/character/basics.js';
import createLives, { setLives } from '../../web/src/desk/character/lives.js';
import { flush } from './desk_helpers.mjs';

const root = new URL('../../web/', import.meta.url);
const i18n = new URL('src/i18n/', root);
setDictionary(mergeDictionaries(['en.json', ...readdirSync(i18n).filter((n) => /^en\.bench(\.[\w-]+)?\.json$/.test(n))].map((n) => JSON.parse(readFileSync(new URL(n, i18n), 'utf8')))));
const fixture = JSON.parse(readFileSync(new URL('./fixtures/bench-character.json', import.meta.url), 'utf8'));
const clone = (v) => JSON.parse(JSON.stringify(v));

function fakeApi(part, extra = {}) {
  const api = {
    key: part, part, t, data: fixture, value: clone(fixture.value), base: clone(fixture.value), removed: [], busy: false, stale: false, error: '',
    set(patch) { api.value = { ...api.value, ...patch }; },
    change(edit) { const v = clone(api.value); edit(v); api.value = v; },
    load: async (name) => JSON.parse(readFileSync(new URL('data/' + name, root), 'utf8')),
    refresh() {}, say() {}, edit() {}, ...extra,
  };
  return api;
}
const find = (tree, k) => { let out = null; walk(tree, (n) => { if (n.attrs['data-k'] === k) out = n; }); assert.ok(out, k); return out; };
const press = (part, api, k) => find(part.view(api), k).attrs.onclick({ detail: 0 });
const choose = (part, api, k, value) => find(part.view(api), k).attrs.onchange({ target: { value } });

test('painting, totals, level and tome helpers', () => {
  assert.deepEqual(paint(['Fighter', 'Fighter'], 3, 2, 'Monk', 20), ['Fighter', 'Fighter', 'Monk', 'Monk']);
  assert.deepEqual(paint([], 2, 2, 'Monk', 20), ['', '', 'Monk']);
  assert.deepEqual(paint(['Fighter'], 0, 30, 'Monk', 3), ['Monk', 'Monk', 'Monk']);
  assert.deepEqual(totals(['Fighter', 'Monk', 'Fighter', '']), [['Fighter', 2], ['Monk', 1]]);
  const v = { level: 36, classes: Array(20).fill('Fighter') };
  setLevel(v, 12);
  assert.equal(v.classes.length, 12);
  setLevel(v, 30);
  assert.deepEqual([v.level, v.classes.length, v.classes[19]], [30, 20, 'Fighter']);
  const partial = { level: 10, classes: ['Monk'] };
  setLevel(partial, 15);
  assert.deepEqual(partial.classes, ['Monk'], 'levels left empty stay empty');
  const tomes = { tomes: { Strength: 2 } };
  setTome(tomes, { tomes: {} }, 'Strength', 0);
  setTome(tomes, { tomes: { Wisdom: 0 } }, 'Wisdom', 0);
  assert.deepEqual(tomes.tomes, { Wisdom: 0 });
});

test('basics draws the character, and waits while there is none', () => {
  const part = createBasics();
  assert.match(textOf(part.view(fakeApi('basics', { data: null, value: null }))), /Reading the character/);
  const text = textOf(part.view(fakeApi('basics')));
  assert.match(text, /Fighter 18, Monk 2/);
  assert.match(text, /Monk needs a lawful alignment/);
  assert.equal(text.split('epic levels').length - 1, 1, 'the epic and legendary levels are said once');
  assert.match(text, /Points spent32 of 36/);
  assert.doesNotMatch(text, /desk\./, 'every key is in the dictionary');
});

test('every control of basics changes the character', () => {
  const part = createBasics(), api = fakeApi('basics');
  find(part.view(api), 'ch:name').attrs.onchange({ target: { value: 'Zoë' } });
  press(part, api, 'ch:race');
  press(part, api, 'ch:races:Warforged');
  press(part, api, 'ch:al:Chaotic Good');
  assert.deepEqual([api.value.name, api.value.race, api.value.alignment], ['Zoë', 'Warforged', 'Chaotic Good']);
  press(part, api, 'ch:sc:Dexterity+');
  press(part, api, 'ch:pts:28');
  press(part, api, 'ch:rall:Wisdom');
  assert.equal(api.value.scores.Dexterity, 9);
  assert.equal(api.value.points, 28);
  assert.deepEqual(Object.values(api.value.raises), Array(9).fill('Wisdom'));
  choose(part, api, 'ch:raise:4', '');
  assert.ok(!('4' in api.value.raises));
  press(part, api, 'ch:tomes:all');
  assert.equal(api.value.tomes.Charisma, 8);
  press(part, api, 'ch:tomes:none');
  assert.deepEqual([api.value.tomes.Strength, api.value.tomes.racial_ap, 'Wisdom' in api.value.tomes], [0, 0, false]);
  press(part, api, 'ch:preset:veteran');
  assert.deepEqual([api.value.points, api.value.tomes.universal_ap, api.value.past_lives.class.Fighter], [36, 4, 3]);
  press(part, api, 'ch:preset:first');
  assert.deepEqual([api.value.points, api.value.past_lives.class], [28, {}]);
  press(part, api, 'ch:level:20');
  assert.equal(api.value.level, 20);
});

test('the destiny point tome stops at 3, with or without the game data', async () => {
  for (const load of [undefined, fakeApi('basics').load]) {
    const part = createBasics(), api = fakeApi('basics', { load });
    part.view(api);
    await flush();
    press(part, api, 'ch:preset:veteran');
    assert.equal(api.value.tomes.destiny_points, 3);
    assert.equal(find(part.view(api), 'ch:preset:veteran').attrs['aria-pressed'], 'true');
    assert.ok(find(part.view(api), 'ch:tome:destiny_points+').attrs.disabled, 'no fourth point');
    api.value.tomes.destiny_points = 15;      // as a file says it: shown, not cut
    assert.match(textOf(part.view(api)), /15/);
  }
});

test('the heroic levels are painted with the keyboard', () => {
  const part = createBasics(), api = fakeApi('basics');
  choose(part, api, 'ch:brush', 'Barbarian');
  assert.match(textOf(part.view(api)), /Barbarian: needs a non-lawful alignment/);
  press(part, api, 'ch:lv:0');
  assert.equal(api.value.classes[0], 'Barbarian', 'a class that is not allowed can still be painted');
  find(part.view(api), 'ch:lv:0').attrs.onclick({ detail: 1 });
  let moved = null;
  const cells = [0, 1].map((i) => ({ tabIndex: 0, focus: () => { moved = i; } }));
  find(part.view(api), 'ch:lv:0').attrs.onkeydown({ key: 'ArrowRight', shiftKey: true, preventDefault() {}, target: { parentNode: { children: cells } } });
  assert.equal(moved, 1);
  assert.equal(api.value.classes[1], 'Barbarian');
  assert.equal(find(part.view(api), 'ch:lv:1').attrs.tabindex, 0, 'one tab stop for the strip');
  press(part, api, 'ch:fill');
  assert.deepEqual(totals(api.value.classes), [['Barbarian', 20]]);
});

test('a stroke of the pointer shows while it lasts and is one change', () => {
  const part = createBasics(), api = fakeApi('basics');
  let sets = 0;
  const set = api.set;
  api.set = (patch) => { sets++; set(patch); };
  const on = {};
  const cell = (i) => ({ getAttribute: () => String(i), closest() { return this; } });
  let under = cell(4);
  part.mount({ addEventListener: (type, fn) => { on[type] = fn; }, ownerDocument: { elementFromPoint: () => under } }, api);
  choose(part, api, 'ch:brush', 'Monk');
  on.pointerdown({ target: cell(2), button: 0, preventDefault() {} });
  on.pointermove({});
  assert.equal(sets, 0);
  assert.match(textOf(find(part.view(api), 'ch:lv:4')), /Level 5\s*Monk/);
  on.pointerup({});
  assert.equal(sets, 1);
  assert.deepEqual(api.value.classes.slice(1, 6), ['Fighter', 'Monk', 'Monk', 'Monk', 'Fighter']);
  on.pointerdown({ target: cell(0), button: 0, preventDefault() {} });
  on.pointercancel({});
  assert.equal(sets, 1);
});

// the public copy does not ship web/data
const noData = !existsSync(new URL('data/ref-races.json', root)) && 'web/data is not in this copy';

test('a build without starting scores, and what a race gives from the game data', { skip: noData }, async () => {
  const part = createBasics(), api = fakeApi('basics');
  api.value.scores = null;
  api.value.points = null;
  assert.match(textOf(part.view(api)), /does not list its starting scores/);
  press(part, api, 'ch:sc:start');
  assert.equal(api.value.scores.Charisma, 8);
  await flush();
  assert.match(textOf(part.view(api)), /Feat to choose at level 1: Human Bonus Feat/);
});

test('past lives: four groups, counts, all and none', () => {
  const part = createLives(), api = fakeApi('lives');
  const text = textOf(part.view(api));
  for (const name of ['Class past lives', 'Race past lives', 'Epic past lives', 'Iconic past lives', 'attack rolls']) assert.match(text, new RegExp(name));
  assert.doesNotMatch(text, /desk\./);
  assert.equal(find(part.view(api), 'ch:pl:class:Fighter+').attrs.disabled, true);
  press(part, api, 'ch:pl:class:Monk+');
  assert.equal(api.value.past_lives.class.Monk, 1);
  press(part, api, 'ch:pl:class:Monk-');
  assert.deepEqual(api.value.past_lives, fixture.value.past_lives, 'back to as opened leaves no zero behind');
  press(part, api, 'ch:pl:class:*all');
  assert.deepEqual(api.value.past_lives.class, { Fighter: 3, Monk: 3 });
  press(part, api, 'ch:pl:class:*none');
  assert.deepEqual(api.value.past_lives.class, { Fighter: 0 });
  const v = {};
  setLives(v, null, 'epic', [['Doublestrike', 2]]);
  assert.deepEqual(v.past_lives, { epic: { Doublestrike: 2 } });
});

test('one level to paint is said in the singular', () => {
  const api = fakeApi('basics');
  api.value.level = 1;
  assert.equal(textOf(find(createBasics().view(api), 'ch:fill')), 'Paint level 1');
});

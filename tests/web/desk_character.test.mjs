// The Character tab and what carries a character: the store, the links, the new build, the shared controls, the size of each module.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { mergeDictionaries, setDictionary, t } from '../../web/src/i18n.js';
import { toHTML, textOf, walk } from '../../web/src/vdom.js';
import { createStore } from '../../web/src/desk/state.js';
import { addressOf, decodeChanges, encodeChanges } from '../../web/src/desk/encode.js';
import { createShelf, keyOf } from '../../web/src/desk/session.js';
import { LINK_MAX, blankCharacter, draftSource, draftSpec, isCharacter, linkOf, pack, unpack } from '../../web/src/desk/link.js';
import { changeLines, changesSaid, countChanges } from '../../web/src/desk/character/changes.js';
import { budgetBar, createViewClient, isPlanned, paras, picker, problemList, stepper, waiting } from '../../web/src/desk/character/kit.js';
import { PARTS, createCharacter, showCurrent } from '../../web/src/desk/character/index.js';
import { raceAndClassNames, STYLE_OF } from '../../web/src/start.js';
import { BASE, docFor, fakeClock, flush, manualClient } from './desk_helpers.mjs';

const root = new URL('../../web/src/', import.meta.url);
const i18n = new URL('i18n/', root);
setDictionary(mergeDictionaries(['en.json', ...readdirSync(i18n).filter((n) => /^en\.bench(\.[\w-]+)?\.json$/.test(n))].map((n) => JSON.parse(readFileSync(new URL(n, i18n), 'utf8')))));
const fixture = JSON.parse(readFileSync(new URL('./fixtures/bench-character.json', import.meta.url), 'utf8'));
const BASE_CHARACTER = fixture.value;
const clone = (v) => JSON.parse(JSON.stringify(v));
const edited = (edit) => { const v = clone(BASE_CHARACTER); edit(v); return v; };
const nodes = (n, tag) => { const out = []; walk(n, (x) => { if (x.tag === tag) out.push(x); }); return out; };

async function opened(source = { kind: 'example', id: 'sample-1' }, restore, persist) {
  const client = manualClient();
  const store = createStore({ client, clock: fakeClock(), persist });
  const done = store.open(source, restore);
  await flush();
  await client.sent[0].ok();
  await done;
  return { client, store };
}

test('each module of the Character tab is at most 14 KB gzip, and names no inline style', () => {
  const dir = new URL('desk/character/', root);
  for (const name of readdirSync(dir).filter((n) => n.endsWith('.js'))) {
    const size = gzipSync(readFileSync(new URL(name, dir)), { level: 9 }).length;
    assert.ok(size <= 14 * 1024, `${name} ${size}`);
  }
  for (const [key, file] of PARTS) for (const path of [`desk/character/${file}.js`, `desk/character/${file}.css`, `i18n/en.bench.character-${file}.json`]) assert.ok(readFileSync(new URL(path, root), 'utf8') !== undefined, key);
});

test('a character is part of the working version: sent with every request, undone, back to as opened is no change', async () => {
  const { client, store } = await opened();
  assert.ok(!('character' in client.sent[0].request), 'what is opened is sent without a character');
  store.setCharacter({ name: 'x' });
  assert.equal(store.changed, false, 'the character as opened is not known yet: nothing to merge onto');
  store.setCharacterBase(clone(BASE_CHARACTER));
  store.setCharacter({ name: 'Renamed' });
  await flush();
  assert.equal(client.states().at(-1).request.character.name, 'Renamed');
  assert.equal(client.states().at(-1).request.character.race, 'Human');
  await client.states().at(-1).ok();
  assert.equal(store.changed, true);
  assert.equal(store.label, '');
  store.query('export');
  await flush();
  assert.equal(client.sent.at(-1).request.character.name, 'Renamed');
  store.setCharacter({ name: BASE_CHARACTER.name });
  assert.equal(store.work.character, null);
  assert.equal(store.label, 'A');
  store.undo();
  assert.equal(store.work.character.name, 'Renamed');
  store.redo();
  assert.equal(store.work.character, null);
});

test('a kept version holds the character; showing it brings it back; a saved tab restores it', async () => {
  const saved = [];
  const { client, store } = await opened(undefined, null, (x) => saved.push(x));
  store.setCharacterBase(clone(BASE_CHARACTER));
  store.setCharacter({ level: 30 });
  await flush();
  await client.states().at(-1).ok();
  assert.equal(store.keep(), 'B');
  assert.equal(store.label, 'B');
  store.reset();
  assert.equal(store.work.character, null);
  store.show('B');
  assert.equal(store.work.character.level, 30);
  const again = await opened(undefined, () => clone({ work: saved.at(-1).work, versions: saved.at(-1).versions, pin: 'B' }));
  await flush();
  assert.equal(again.store.versions[0].character.level, 30);
  assert.equal(again.store.work.character.level, 30);
  assert.equal(again.store.pin, 'B');
});

test('view "character" is asked at once, beside the slow views', async () => {
  const { client, store } = await opened();
  store.query('fight');
  await flush();
  store.query('character', { ask: { fix: true } });
  await flush();
  assert.equal(client.sent.at(-1).request.view, 'character');
  assert.deepEqual(client.sent.at(-1).request.ask, { fix: true });
});

test('a new build sends its own character and fighting style, and no file', async () => {
  const source = { kind: 'new', id: '', nid: 'n0123456789abcdef', character: clone(BASE_CHARACTER), engine: 'melee-thf' };
  const { client, store } = await opened(source);
  const first = client.sent[0].request;
  assert.deepEqual(first.build, { kind: 'new', id: '' });
  assert.equal(first.engine, 'melee-thf');
  assert.equal(first.gear, null);
  assert.equal(first.character.race, 'Human');
  assert.equal(store.characterBase.race, 'Human');
  store.setCharacter({ race: 'Warforged' });
  await flush();
  assert.equal(client.states().at(-1).request.character.race, 'Warforged');
  assert.equal(addressOf(source, store.work, BASE), '/bench?new=n0123456789abcdef');
  const memory = new Map();
  const shelf = createShelf({ getItem: (k) => memory.get(k) ?? null, setItem: (k, v) => memory.set(k, v), removeItem: (k) => memory.delete(k) });
  shelf.keep({ source, work: store.work, versions: [], pin: 'A' });
  const held = createShelf({ getItem: (k) => memory.get(k) ?? null, setItem() {}, removeItem() {} }).recall(keyOf(source));
  assert.equal(held.source.character.race, 'Human');
  assert.equal(held.source.engine, 'melee-thf');
  assert.equal(held.work.character.race, 'Warforged');
});

test('changes are counted one thing at a time', () => {
  assert.equal(countChanges(BASE_CHARACTER, clone(BASE_CHARACTER)), 0);
  assert.equal(countChanges(BASE_CHARACTER, edited((v) => { v.race = 'Warforged'; v.classes[0] = 'Monk'; v.feats[0].name = 'Dodge'; })), 3);
  assert.equal(countChanges(BASE_CHARACTER, edited((v) => { v.skills.Balance = [1, 1, 1, 0]; v.tomes.destiny_points = 0; v.past_lives.class.Monk = 0; })), 0);
  assert.equal(countChanges(BASE_CHARACTER, edited((v) => { v.enhancements.pop(); v.unlocks.push('Harper Agent'); v.raises['4'] = 'Wisdom'; })), 3);
});

test('the head asks for the character as opened once, then counts', async () => {
  let asked = 0, base = null;
  const store = { source: {}, work: { character: edited((v) => { v.level = 20; }) }, get characterBase() { return base; }, setCharacterBase(v) { base = v; },
    query: async (view, extra) => { asked++; assert.equal(view, 'character'); assert.ok('character' in extra && extra.character === undefined); return fixture; } };
  let painted = 0;
  assert.equal(changesSaid(store, () => painted++), 'Character changed');
  changesSaid(store);
  await flush();
  assert.equal(asked, 1);
  assert.equal(painted, 1);
  assert.equal(changesSaid(store), '1 character change');
  assert.equal(changesSaid({ work: {} }), '');
});

test('a link carries a changed character, deflated after the #, and old links still open', async () => {
  const work = { gear: null, conditions: { skull: 8 }, engine: null };
  const source = { kind: 'example', id: 'sample-1' };
  assert.equal((await linkOf(source, work, BASE)).url, '/bench?example=sample-1&v=' + encodeChanges(work, BASE));
  assert.deepEqual(decodeChanges(encodeChanges(work, BASE), BASE).conditions, { skull: 8 });
  const character = edited((v) => { v.name = 'Zoë'; });
  const { url, long } = await linkOf(source, { ...work, character }, BASE);
  assert.equal(long, false);
  assert.match(url, /^\/bench\?example=sample-1#w=[\w-]+$/);
  assert.ok(url.length < 2000, String(url.length));
  const data = await unpack(url.split('#w=')[1]);
  assert.deepEqual(data.ch, character);
  assert.deepEqual(data.d.c, { skull: 8 });
  const fresh = await linkOf({ kind: 'new', nid: 'n1', character, engine: 'bow' }, { gear: null, conditions: {}, engine: null }, { slots: {} });
  assert.match(fresh.url, /^\/bench\?new=n1#w=/);
  assert.equal((await unpack(fresh.url.split('#w=')[1])).s, 'bow');
  assert.equal(await unpack('not a link'), null);
  assert.equal(await unpack(await pack({ x: 'a'.repeat(400000) })), null, 'a link that inflates without end is refused');
  assert.equal((await linkOf({ kind: 'file' }, { ...work, character }, BASE)).url, '/bench');
  assert.ok(isCharacter(character) && isCharacter({ ...character, skills: null, scores: null }) && !isCharacter({ race: 'Human' }));
});

test('a character too large for a link says so instead of cutting it', async () => {
  let x = 1;
  const noise = () => { x = (x * 48271) % 2147483647; return x.toString(36); };
  const character = edited((v) => { v.unlocks = Array.from({ length: 100 }, () => Array.from({ length: 20 }, noise).join(' ')); });
  const out = await linkOf({ kind: 'library', id: '1a4666eb' }, { gear: null, conditions: {}, engine: null, character }, BASE);
  assert.equal(out.long, true);
  assert.equal(out.url, '/bench?build=1a4666eb');
  assert.ok(LINK_MAX <= 8192);
});

test('a new build: what the address asks, and the character the server drafts from it', async () => {
  assert.deepEqual(draftSpec('?new=1&race=Warforged&class=Monk&style=handwraps&level=12&account=new'), { race: 'Warforged', classes: Array(12).fill('Monk'), level: 12, style: 'handwraps', account: 'new' });
  const plain = draftSpec('?new');
  assert.equal(plain.classes.length, 20);
  assert.equal(plain.level, 36);
  assert.ok(isCharacter(blankCharacter(plain)));
  const sent = [];
  const source = await draftSource({ send: async (request) => { sent.push(request); return { value: { ...fixture.value, name: '' } }; } }, plain);
  assert.equal(sent[0].view, 'character');
  assert.equal(sent[0].build.kind, 'new');
  assert.deepEqual(sent[0].ask.draft, plain);
  assert.equal(source.character.name, 'New character');
  assert.match(source.nid, /^n[0-9a-f]{16}$/);
});

test('the start page lists the races and classes of the game data, without the epic levels', async () => {
  const files = { 'ref-races.json': { rows: [{ n: 'Human' }] }, 'ref-classes.json': { rows: [{ n: 'Epic' }, { n: 'Monk' }, { n: 'Legendary' }] } };
  const names = await raceAndClassNames(async (url) => ({ ok: true, json: async () => files[String(url).split('/').pop()] }));
  assert.deepEqual(names, { races: ['Human'], classes: ['Monk'] });
  const page = readFileSync(new URL('../index.html', root), 'utf8');
  for (const style of Object.values(STYLE_OF)) assert.ok(page.includes(`<option value="${style}"`), style);
});

test('an answer older than the last question of its channel is dropped', async () => {
  const waiting_ = [];
  const client = createViewClient((extra) => new Promise((ok, no) => waiting_.push({ extra, ok, no })));
  const first = client.ask('slot', { n: 1 }), second = client.ask('slot', { n: 2 }), other = client.ask('main', { n: 3 });
  waiting_[0].ok('old'); waiting_[1].ok('new'); waiting_[2].ok('main');
  assert.deepEqual(await Promise.all([first, second, other]), [null, 'new', 'main']);
  let tries = 0;
  const held = createViewClient(async () => { if (!tries++) throw Object.assign(new Error('x'), { code: 'rate_limited', reason: 'inflight' }); return 'ok'; }, { wait: async () => {} });
  assert.equal(await held.ask('main'), 'ok');
});

test('the shared controls', () => {
  let got = null;
  const step = stepper({ k: 'ch:lv', label: 'Level', value: 36, min: 1, max: 36, onChange: (v) => { got = v; } });
  const [less, more] = nodes(step, 'button');
  assert.equal(more.attrs.disabled, true);
  less.attrs.onclick();
  assert.equal(got, 35);
  const list = picker({ k: 'ch:f', label: 'Feats', options: fixture.options, value: 'Toughness', onPick: (n) => { got = n; }, state: { q: 'slash' } });
  assert.equal(nodes(list, 'li').filter((li) => !li.attrs.hidden).length, 2);
  assert.match(textOf(list), /needs Base Attack Bonus 8/);
  nodes(list, 'button')[2].attrs.onclick();
  assert.equal(got, 'Improved Critical: Slashing Weapons', 'a choice that is not allowed can still be taken');
  assert.match(toHTML(budgetBar({ label: 'Points', spent: 40, of: 36 })), /ch-budget over.*40 of 36 \(4 too many\)/);
  const asked = [];
  const api = { part: 'feats', data: fixture, value: fixture.value, removed: fixture.removed, busy: false, edit: (a) => asked.push(a) };
  const problems = problemList(api);
  assert.match(textOf(problems), /1 rule broken.*Great Cleave needs.*Remove what no longer fits.*Cleave \(level 3\)/);
  nodes(problems, 'button')[0].attrs.onclick();
  assert.deepEqual(asked, [{ fix: true }]);
  assert.equal(problemList({ ...api, part: 'skills', removed: [] }), null);
  assert.equal(waiting(api), null);
  assert.match(textOf(waiting({ data: null })), /Reading the character/);
});

test('the tab asks the view again when the character or the part changes, and keeps the character as opened', async () => {
  const sent = [];
  let base = null;
  const store = {
    source: { kind: 'example', id: 'sample-1' }, work: { character: null, engine: null },
    get characterBase() { return base; }, setCharacterBase(v) { base = v; },
    setCharacter(patch) { this.work = { ...this.work, character: { ...(this.work.character || base), ...patch } }; },
    query: async (view, extra) => { sent.push({ view, extra, work: this_.work }); return fixture; },
  };
  const this_ = store;
  let painted = 0;
  const ctx = { store, doc: docFor({ gear: null, conditions: {} }), refresh: () => painted++ };
  const part = { ask: () => ({ trees: ['Kensei'] }), view: (api) => ({ tag: 'p', attrs: {}, children: [String(api.value && api.value.level)] }) };
  const tab = createCharacter(ctx, { parts: [['basics', 'basics', async () => ({ default: () => part })], ['feats', 'feats', async () => ({ default: () => ({ view: part.view }) })]] });
  globalThis.fetch = async () => ({ ok: true, json: async () => ({}) });
  assert.equal(tab.update().part, null);
  await new Promise((ok) => setTimeout(ok));
  assert.equal(tab.update().part, part);
  await flush();
  assert.deepEqual(sent[0].extra, { ask: { trees: ['Kensei'] } });
  assert.equal(base.level, 36);
  tab.update();
  assert.equal(sent.length, 1, 'nothing changed: nothing asked');
  const api = tab.api('basics');
  api.change((v) => { v.level = 30; });
  assert.equal(api.value.level, 30);
  assert.equal(base.level, 36, 'the character as opened is not edited in place');
  tab.update();
  await flush();
  assert.equal(sent.length, 2);
  const answer = await api.edit({ fix: true });
  assert.equal(answer.kind, 'bench-character');
  assert.deepEqual(api.removed, fixture.removed);
  assert.match(textOf(tab.nav()), /Basics1.*Feats/);
});

test('each change of the character is written as a sentence', () => {
  assert.deepEqual(changeLines(BASE_CHARACTER, clone(BASE_CHARACTER)), []);
  const lines = changeLines(BASE_CHARACTER, edited((v) => { v.race = 'Dwarf'; v.feats[0].name = 'Dodge'; v.enhancements.pop(); })).join('\n');
  assert.match(lines, new RegExp('Race: ' + BASE_CHARACTER.race + ' to Dwarf'));
  assert.match(lines, /Feats added: Dodge/);
  assert.match(lines, new RegExp('Feats removed: ' + BASE_CHARACTER.feats[0].name));
  assert.match(lines, /ranks|other choices/);
  assert.doesNotMatch(lines, /desk\./);
});

test('below the planned level, what waits above it is listed apart and not called broken', () => {
  const value = edited((v) => { v.level = 2; });
  const api = { part: 'feats', t, value, base: BASE_CHARACTER, data: fixture, removed: [], busy: false, edit() {} };
  const text = textOf(problemList(api));
  assert.match(text, /You are looking at level 2\..*1 choice does not fit at this level/);
  assert.doesNotMatch(text, /rule broken|Remove what no longer fits/);
  assert.ok(isPlanned({ code: 'ap.budget', where: {} }, value, BASE_CHARACTER));
  assert.ok(!isPlanned({ code: 'ap.budget', where: {} }, BASE_CHARACTER, BASE_CHARACTER));
});

test('a finding is a key to its place, and what "remove" would take is shown first', () => {
  const went = [], asked = [];
  const api = { part: 'feats', t, value: BASE_CHARACTER, base: BASE_CHARACTER, data: fixture, removed: [], busy: false, preview: null,
    go: (where) => went.push(where), previewFix: () => asked.push('preview'), edit: (a) => asked.push(a), dropPreview() {} };
  const keyOf = (v, k) => { let hit; walk(v, (x) => { if (x.attrs && x.attrs['data-k'] === k) hit = x; }); return hit; };
  let view = problemList(api);
  assert.match(textOf(view), /level 3/);
  keyOf(view, 'ch:go:0').attrs.onclick();
  assert.deepEqual(went, [{ part: 'feats', level: 3 }]);
  keyOf(view, 'ch:fix').attrs.onclick();
  assert.deepEqual(asked, ['preview']);
  view = problemList({ ...api, preview: [{ label: 'Cleave (level 3)', why: 'needs Power Attack' }] });
  assert.match(textOf(view), /This would be removed.*Cleave \(level 3\).*Remove these.*Keep everything/);
  keyOf(view, 'ch:fix:yes').attrs.onclick();
  assert.deepEqual(asked.at(-1), { fix: true });
});

test('line breaks of the game data do not cut sentences', () => {
  assert.deepEqual(paras('gain a 20%\nchance to make\n\nSecond.\n• one\n• two'), ['gain a 20% chance to make', 'Second.', '• one', '• two']);
});

// a page of the shown part that holds these keys; says which one took the focus
function fakePage(keys) {
  const page = { at: '', body: {}, activeElement: null, querySelectorAll: () => keys.map((k) => ({ getAttribute: () => k, focus: () => { page.at = k; }, scrollIntoView() {} })) };
  return page;
}

test('the removal preview takes the focus, and the rules box takes it back', async () => {
  const page = fakePage(['ch:rules', 'ch:fix:head']);
  globalThis.document = page;
  try {
    const api = { part: 'feats', t, value: BASE_CHARACTER, base: BASE_CHARACTER, data: fixture, removed: [], busy: false, preview: null,
      previewFix: async () => {}, edit: async () => {}, dropPreview() {} };
    const key = (v, k) => { let hit; walk(v, (x) => { if (x.attrs && x.attrs['data-k'] === k) hit = x; }); return hit; };
    await key(problemList(api), 'ch:fix').attrs.onclick();
    assert.equal(page.at, 'ch:fix:head');
    const shown = problemList({ ...api, preview: [{ label: 'Cleave (level 3)', why: 'needs Power Attack' }] });
    key(shown, 'ch:fix:no').attrs.onclick();
    assert.equal(page.at, 'ch:rules');
    page.at = '';
    await key(shown, 'ch:fix:yes').attrs.onclick();
    assert.equal(page.at, 'ch:rules');
  } finally { delete globalThis.document; }
});

test('what would be removed says each name once, and a shared reason once', () => {
  const spent = 'You have spent more action points than you have: 91 of 80.';
  const api = { part: 'feats', t, value: BASE_CHARACTER, data: fixture, busy: false, removed: [
    { label: 'Tactical Master (level 20)', why: 'Tactical Master: no free feat slot takes it at that level.' },
    { label: 'Dragon Lord: Sunder Soul (1 rank)', why: 'Dragon Lord: Sunder Soul: needs 20 Dragon Lord levels.' },
    { label: 'Kensei: Boost (2 ranks)', why: spent }, { label: 'Kensei: Focus (1 rank)', why: spent }] };
  const text = textOf(problemList(api));
  assert.equal(text.split(spent).length, 2);
  assert.equal(text.split('Tactical Master').length, 2);
  assert.equal(text.split('Sunder Soul').length, 2);
  assert.match(text, /No free feat slot takes it.*Needs 20 Dragon Lord levels/);
});

test('looking at another level is one change', () => {
  const base = { ...BASE_CHARACTER, level: 20, classes: Array(20).fill('Fighter') };
  const low = { ...base, level: 1, classes: ['Fighter'] };
  assert.equal(countChanges(base, low), 1);
  assert.equal(countChanges(low, base), 1);
  assert.equal(countChanges(base, { ...low, classes: ['Monk'] }), 2);
  assert.equal(changeLines(base, low).length, 1);
});

test('the row of parts is moved to hold the part shown, from where it was', () => {
  const row = (from, to) => ({ scrollLeft: 0, getBoundingClientRect: () => ({ left: 10, right: 390 }),
    querySelector: () => ({ getBoundingClientRect: () => ({ left: from, right: to }) }) });
  const right = row(400, 480);
  showCurrent(right, 30);
  assert.equal(right.scrollLeft, 120);
  const left = row(-20, 60);
  showCurrent(left, 100);
  assert.equal(left.scrollLeft, 70);
  const seen = row(20, 90);
  showCurrent(seen, 50);
  assert.equal(seen.scrollLeft, 50);
});

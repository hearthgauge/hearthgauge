// What the working version carries beside gear and character: the build of the file (pick), the newer conditions, the
// aims of the gear round and a second build; how links, the tab and a short link write and read them.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createStore } from '../../web/src/desk/state.js';
import { fullConditions, leanConditions } from '../../web/src/desk/address.js';
import { addressOf, cleanWork, decodeChanges, encodeChanges, readChanges } from '../../web/src/desk/encode.js';
import { linkOf, pack, readShort, unpack } from '../../web/src/desk/link.js';
import { createShelf } from '../../web/src/desk/session.js';
import { ownership } from '../../web/src/owned/has.js';
import { createStore as ownedStore } from '../../web/src/owned/store.js';
import { want } from '../../web/src/shopping/want.js';
import { BASE, docFor, fakeClock, flush, manualClient } from './desk_helpers.mjs';

const file = (name = 'a.DDOBuild') => ({ kind: 'file', id: '', name, bytes: new Uint8Array([60, name.length]) });
const example = { kind: 'example', id: 'sample-1' };
const memory = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) }; };
const character = { name: 'N', race: 'Human', level: 30, classes: [], feats: [], unlocks: [], enhancements: [], destinies: [], reaper: [], raises: {}, tomes: {}, past_lives: {}, scores: null, skills: null };

async function opened({ source = file(), restore, pick, persist } = {}) {
  const client = manualClient();
  const store = createStore({ client, clock: fakeClock(), persist });
  const done = store.open(source, restore, pick);
  await flush();
  await client.sent[0].ok();
  await done;
  return { client, store };
}
async function answer(client) {
  const next = client.sent.find((x) => !x.seen && x.request.view === 'state');
  next.seen = true;
  await next.ok();
}

test('conditions: what is empty asks for nothing, and an old request is unchanged', () => {
  assert.deepEqual(leanConditions({ buffs: [], debuffs: [], guild_level: null, foe: { ac: null }, bonus: [], toggles: {} }), {});
  assert.deepEqual(leanConditions({ guild_level: 0, buffs: ['b', 'a'] }), { buffs: ['a', 'b'], guild_level: 0 });
  assert.deepEqual(Object.keys(fullConditions({})), ['target', 'skull', 'fortification', 'targets', 'fight_s', 'helpless', 'toggles']);
  assert.deepEqual(fullConditions({ foe: { mrr: 40 } }).foe, { mrr: 40 });
});

test('pick: another build of a file is asked with it, drops the changes of the one left, and is undone', async () => {
  const { client, store } = await opened();
  client.sent[0].seen = true;
  assert.equal('pick' in client.sent[0].request.build, false);
  store.without('Necklace');
  await flush(); await answer(client);
  store.setPick({ build: 1 });
  await flush(); await answer(client);
  const asked = client.sent.at(-1).request;
  assert.deepEqual(asked.build.pick, { build: 1 });
  assert.equal(asked.gear, null);
  assert.equal(store.label, 'A');
  assert.deepEqual(store.baseGear, BASE);
  store.query('export');
  await flush();
  assert.deepEqual(client.sent.at(-1).request.build.pick, { build: 1 });
  store.undo();
  assert.equal(store.work.pick, undefined);
  assert.deepEqual(Object.keys(store.work.gear.slots), ['Goggles', 'Weapon1']);
  store.redo();
  store.reset();
  assert.deepEqual(store.work.pick, { build: 1 }, 'reset keeps the build of the file');
});

test('pick: opened with it from the start; a library build has none', async () => {
  const one = await opened({ pick: { gear_set: 'Standard' } });
  assert.deepEqual(one.client.sent[0].request.build.pick, { gear_set: 'Standard' });
  assert.deepEqual(one.store.work.pick, { gear_set: 'Standard' });
  assert.equal(one.store.canUndo, false);
  const two = await opened({ source: { kind: 'library', id: '1a4666eb' }, pick: { build: 1 } });
  assert.equal('pick' in two.client.sent[0].request.build, false);
  two.store.setPick({ build: 1 });
  assert.equal(two.store.work.pick, undefined);
});

test('aims: kept with the version, no step of undo, no request', async () => {
  const { client, store } = await opened();
  store.setAims({ locks: ['Goggles'], own: true });
  store.setAims({ own: false });
  assert.deepEqual(store.aims, { locks: ['Goggles'] });
  await flush();
  assert.equal(client.sent.length, 1);
  assert.equal(store.changed, false);
  assert.equal(store.canUndo, false);
  store.setToggle('Rage', true);
  await flush(); await answer(client);
  store.setAims({ bans: ['X'] });
  store.undo();
  assert.deepEqual(store.aims, { locks: ['Goggles'], bans: ['X'] }, 'undo takes back the switch, not the aims');
});

test('second build: held by the version, priced under the same conditions without the switches', async () => {
  const saved = [];
  const { client, store } = await opened({ persist: (x) => saved.push(x) });
  client.sent[0].seen = true;
  assert.equal(await store.priceOther(), null);
  store.setConditions({ skull: 4, toggles: { Rage: true } });
  await flush(); await answer(client);
  store.setOther(example, { name: 'Sample' });
  assert.equal(store.other.name, 'Sample');
  assert.equal(saved.at(-1).other, example);
  assert.equal(client.sent.length, 2, 'the first build is not asked again');
  const price = store.priceOther();
  await flush();
  const request = client.sent.at(-1).request;
  assert.deepEqual(request.build, { kind: 'example', id: 'sample-1' });
  assert.equal(request.conditions.skull, 4);
  assert.deepEqual(request.conditions.toggles, {});
  await answer(client);
  assert.equal((await price).damage.total.value, 3004);
  await store.priceOther();
  assert.equal(client.sent.length, 3, 'priced once');
  // choosing what to compare with changes nothing in the build: it is no step of undo
  store.undo();
  assert.equal(store.other.source, example);
  assert.deepEqual(store.work.conditions, {});
  store.redo();
  assert.equal(store.work.conditions.skull, 4);
  store.setOther(null);
  assert.equal(store.other, null);
  assert.equal(store.canRedo, false);
});

test('the tab keeps the second build, and a session of before opens as it did', async () => {
  const storage = memory();
  const shelf = createShelf(storage);
  const other = file('b.DDOBuild');
  const work = { gear: null, conditions: { buffs: ['Haste'] }, engine: null, aims: { bans: ['X'] }, other: { id: 'file:2:1:b', gear: null } };
  shelf.keep({ source: file(), work, versions: [], pin: 'A', other });
  const back = createShelf(storage).last();
  assert.equal(back.other.name, 'b.DDOBuild');
  assert.deepEqual([...back.other.bytes], [...other.bytes]);
  assert.deepEqual(back.work, work);
  shelf.keep({ source: example, work: { gear: null, conditions: {}, engine: null }, versions: [], pin: 'A' });
  assert.equal('other' in createShelf(storage).last(), false);
  const old = { gear: null, conditions: { skull: 2 }, engine: null };
  const { client, store } = await opened({ restore: () => ({ work: cleanWork(old), versions: [], pin: 'A' }) });
  await flush();
  assert.deepEqual(store.work.conditions, { skull: 2 });
  assert.equal(client.sent.at(-1).request.conditions.skull, 2);
});

test('what is read back is checked: unknown parts and wrong values are left out', () => {
  assert.equal(cleanWork(null), null);
  const w = cleanWork({ gear: { slots: { Goggles: { item: 7 }, Belt: { item: 'B', augments: [1, { name: 'A' }] } } }, conditions: { skull: 99, buffs: [1, 'Haste'], foe: { ac: -1 }, bonus: [{ stat: 'hp', type: 'T', amount: 1e9 }] },
    pick: { build: -1 }, aims: { keep: [{ stat: 'hp', min: 'x' }], junk: 1 }, other: { id: 5 }, more: 1 });
  assert.deepEqual(Object.keys(w), ['gear', 'character', 'conditions', 'engine']);
  assert.deepEqual(Object.keys(w.gear.slots), ['Belt']);
  assert.deepEqual(w.gear.slots.Belt.augments, [null, { name: 'A', level: null, socket: null }]);
  assert.deepEqual(w.conditions, { buffs: ['Haste'] });
});

test('a link carries the conditions, the pick, the aims and a second build that can be named', async () => {
  const work = { gear: null, conditions: { debuffs: ['vulnerability'], bonus: [{ stat: 'hp', type: 'Insightful', amount: 10 }] }, engine: null, pick: { build: 1 }, aims: { goal: 'ehp' },
    other: { id: 'library:1a4666eb', name: 'L', gear: null, character: null, engine: null, pick: null } };
  const library = { kind: 'library', id: '1a4666eb' };
  const v = encodeChanges(work, BASE, library);
  const back = decodeChanges(v, BASE);
  assert.deepEqual(back.conditions, work.conditions);
  assert.deepEqual(back.pick, { build: 1 });
  assert.deepEqual(back.aims, { goal: 'ehp' });
  assert.equal(back.other.id, 'library:1a4666eb');
  assert.deepEqual(back.otherSource, library);
  assert.equal(readChanges(encodeChanges(work, BASE, file())).o, undefined, 'a file is never in a link');
  assert.match(addressOf(example, work, BASE, library), /^\/bench\?example=sample-1&v=/);
  const { url } = await linkOf(example, { ...work, character }, BASE, library);
  assert.equal((await unpack(url.split('#w=')[1])).d.o.i, '1a4666eb');
});

test('a short link opens only when it holds a new build in the known shape', async () => {
  const good = { d: {}, b: character, s: 'bow' };
  assert.deepEqual(await readShort(await pack(good)), good);
  for (const bad of [{ d: {} }, { d: {}, b: character, x: 1 }, { d: 1, b: character }, { d: {}, b: character, s: 2 }, { d: {}, b: character, ch: {} }]) assert.equal(await readShort(await pack(bad)), null, JSON.stringify(bad));
  assert.equal(await readShort('a'.repeat(30000)), null);
  assert.equal(await readShort(7), null);
});

test('owned and wanted: the list leaves out what the player holds', async () => {
  const items = ownedStore({ read: async () => ({ entries: [{ name: 'Old Goggles', as: 'Old Goggles', character: 'C' }] }) });
  const mine = await ownership(items);
  assert.equal(mine.any, true);
  assert.equal(mine.has('old  goggles'), true);
  assert.deepEqual(mine.names(), ['Old Goggles']);
  const storage = memory();
  const out = await want(['Old Goggles', 'New Belt', ''], 'Workbench', { storage, items });
  assert.deepEqual([out.added, out.owned, out.saved], [1, 1, true]);
  assert.equal((await want('Old Goggles', '', { storage, items, keepOwned: true })).added, 1);
});

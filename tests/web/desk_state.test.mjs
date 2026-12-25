import test from 'node:test';
import assert from 'node:assert/strict';
import { createStore } from '../../web/src/desk/state.js';
import { BASE, docFor, fakeClock, flush, manualClient } from './desk_helpers.mjs';

async function opened({ source = { kind: 'example', id: 'sample-1' }, restore, persist } = {}) {
  const client = manualClient(), clock = fakeClock();
  const store = createStore({ client, clock, persist });
  const done = store.open(source, restore);
  await flush();
  await client.sent[0].ok();
  await done;
  return { client, clock, store };
}
const items = (store) => Object.fromEntries(Object.entries(store.doc.gear.value.slots).map(([k, s]) => [k, s.item]));
// answers every state request still waiting
async function answerAll(client) {
  for (let i = 0; i < client.sent.length; i++) if (!client.sent[i].done && client.sent[i].request.view === 'state') { client.sent[i].done = true; await client.sent[i].ok(); }
}

test('opening asks for the build as opened, with no gear and the default conditions', async () => {
  const { client, store } = await opened();
  assert.deepEqual(client.sent[0].request.build, { kind: 'example', id: 'sample-1' });
  assert.equal(client.sent[0].request.gear, null);
  assert.equal(client.sent[0].request.conditions.fight_s, 60);
  assert.equal(store.label, 'A');
  assert.equal(store.changed, false);
  assert.equal(store.canUndo, false);
});

test('without it, undo, redo and reset move the working version and price nothing twice', async () => {
  const { client, store } = await opened();
  client.sent[0].done = true;
  store.without('Necklace');
  await flush();
  await answerAll(client);
  assert.deepEqual(Object.keys(items(store)), ['Goggles', 'Weapon1']);
  assert.equal(store.changed, true);
  const asked = client.states().length;
  store.undo();
  assert.equal(store.doc.damage.total.value, 3000);            // from the cache, at once
  assert.equal(store.changed, false);
  store.redo();
  assert.equal(store.doc.damage.total.value, 2000);
  store.reset();
  assert.equal(store.doc.damage.total.value, 3000);
  store.undo();
  assert.equal(store.doc.damage.total.value, 2000);
  assert.equal(client.states().length, asked);
});

test('putting the same gear back is no change', async () => {
  const { client, store } = await opened();
  store.setSlot('Goggles', { item: 'New', augments: [] });
  await flush();
  await client.states().at(-1).ok();
  store.setSlot('Goggles', { item: 'Old Goggles', augments: [null, null] });
  assert.equal(store.work.gear, null);
  assert.equal(store.label, 'A');
});

test('superseded answers are dropped: only the latest work is asked next, and shown', async () => {
  const { client, store } = await opened();
  store.without('Necklace');
  await flush();
  const first = client.states().at(-1);
  store.without('Goggles');
  store.without('Weapon1');
  await flush();
  assert.equal(client.states().length, 2, 'one state request at a time');
  await first.ok();
  assert.equal(store.doc.damage.total.value, 3000, 'the answer of an older version is not shown');
  assert.equal(client.states().length, 3);
  assert.deepEqual(Object.keys(client.states()[2].request.gear.slots), []);
  await client.states()[2].ok();
  assert.equal(store.doc.damage.total.value, 0);
});

test('computing is said only after 400 ms, the old figures staying', async () => {
  const { client, clock, store } = await opened();
  store.without('Necklace');
  await flush();
  assert.equal(store.status, 'computing');
  await clock.tick(399);
  assert.equal(store.status, 'computing');
  await clock.tick(2);
  assert.equal(store.status, 'slow');
  assert.equal(store.doc.damage.total.value, 3000);
  await client.states().at(-1).ok();
  assert.equal(store.status, 'idle');
});

test('an error leaves the last good state, with its undo and redo', async () => {
  const { client, store } = await opened();
  store.without('Necklace');
  await flush();
  await client.states().at(-1).ok();
  store.without('Goggles');
  store.without('Weapon1');
  await flush();
  await client.states().at(-1).fail('rate_limited', { reason: 'hour' });
  if (store.status !== 'idle') await client.states().at(-1).fail('rate_limited', { reason: 'hour' });
  assert.equal(store.error.code, 'rate_limited');
  assert.equal(store.doc.damage.total.value, 2000);
  assert.deepEqual(Object.keys(store.work.gear.slots), ['Goggles', 'Weapon1']);
  assert.equal(store.canRedo, false);
  store.undo();
  assert.equal(store.doc.damage.total.value, 3000);
});

test('a first load that fails says so and holds no document', async () => {
  const client = manualClient();
  const store = createStore({ client, clock: fakeClock() });
  const done = store.open({ kind: 'file', id: '', bytes: new Uint8Array([60]) });
  await flush();
  await client.sent[0].fail('input_rejected');
  assert.equal(await done, false);
  assert.equal(store.doc, null);
  assert.equal(store.error.code, 'input_rejected');
});

test('versions: kept as B to E, pinned, and priced again under the conditions of the working version', async () => {
  const { client, store } = await opened();
  client.sent[0].done = true;
  assert.equal(store.keep(), '', 'nothing to keep yet');
  const names = ['Necklace', 'Goggles'];
  for (const slot of names) { store.without(slot); await flush(); await answerAll(client); assert.ok(store.keep()); }
  assert.deepEqual(store.versions.map((v) => v.label), ['B', 'C']);
  assert.equal(store.label, 'C');
  store.setPin('B');
  assert.equal(store.pinned.damage.total.value, 2000);
  store.setConditions({ skull: 3 });
  await flush();
  assert.equal(store.pinned, null, 'the old comparison is not used under new conditions');
  await answerAll(client); await answerAll(client); await answerAll(client); await answerAll(client);
  assert.equal(store.doc.damage.total.value, 1003);
  assert.equal(store.pinned.damage.total.value, 2003);
  assert.equal(store.docOf('A').damage.total.value, 3003);
  store.show('B');
  assert.equal(store.doc.damage.total.value, 2003);
  store.drop('B');
  assert.equal(store.pin, 'A');
  for (let i = 0; i < 6; i++) { store.setSlot('Ring' + i, { item: 'R', augments: [] }); await flush(); await answerAll(client); await answerAll(client); store.keep(); }
  assert.equal(store.versions.length, 4);
});

test('slots are asked once per version after the state; a server without the view leaves them unavailable', async () => {
  const { client, clock, store } = await opened();
  assert.equal(store.slots.status, 'wait');
  await clock.tick(600);
  const ask = client.sent.filter((x) => x.request.view === 'slots');
  assert.equal(ask.length, 1);
  await ask[0].fail('bad_request');
  assert.equal(store.slots.status, 'unavailable');
  store.without('Necklace');
  await flush();
  await client.states().at(-1).ok();
  await clock.tick(600);
  assert.equal(client.sent.filter((x) => x.request.view === 'slots').length, 1, 'not asked again');
});

test('slot figures arrive for the version on screen', async () => {
  const { client, clock, store } = await opened();
  await clock.tick(600);
  await client.sent.at(-1).ok({ kind: 'bench-slots', rows: [] });
  assert.equal(store.slots.status, 'ok');
});

test('a ring the server moved to ring 1 can still be taken off', async () => {
  const { client, store } = await opened();
  store.setSlot('Ring2', { item: 'R', augments: [] });
  await flush();
  const req = client.states().at(-1);
  const moved = docFor(req.request);
  moved.gear.value = { ...moved.gear.value, slots: { ...BASE.slots, Ring1: { item: 'R', augments: [] } } };
  await req.ok(moved);
  store.without('Ring1');
  assert.equal(store.work.gear, null, 'back to the gear as opened');
});

test('a restored link or tab is applied on the build as opened, and persisted', async () => {
  const seen = [];
  const { client, store } = await opened({
    restore: () => ({ work: { gear: { slots: { Goggles: { item: 'Old Goggles', augments: [] } }, weapon_filigrees: [], artifact_filigrees: [] }, conditions: { skull: 2 }, engine: null }, versions: [], pin: 'Z' }),
    persist: (x) => seen.push(x),
  });
  await flush();
  assert.equal(store.pin, 'A');
  assert.equal(store.work.conditions.skull, 2);
  await client.states().at(-1).ok();
  assert.equal(store.doc.damage.total.value, 1002);
  assert.equal(seen.at(-1).source.id, 'sample-1');
});

test('opening another build drops what was in flight', async () => {
  const { client, store } = await opened();
  store.without('Necklace');
  await flush();
  const old = client.states().at(-1);
  store.open({ kind: 'library', id: '006ee6c2' });
  await flush();
  const next = client.states().at(-1);
  await old.ok();
  assert.equal(store.doc.damage.total.value, 3000, 'the build on screen stays until the new one has answered');
  assert.equal(store.source.id, 'sample-1');
  await next.ok();
  assert.equal(store.source.id, '006ee6c2');
  assert.equal(store.doc.damage.total.value, 3000);
  assert.equal(store.work.gear, null);
});

test('a view of another tab goes with the working version, one at a time', async () => {
  const { client, store } = await opened();
  const a = store.query('rank', { rank: { slot: 'Goggles', what: 'item' } });
  const b = store.query('survival');
  await flush();
  assert.deepEqual(client.sent.slice(1).map((x) => x.request.view), ['rank']);
  await client.sent[1].ok({ kind: 'bench-rank' });
  assert.equal((await a).kind, 'bench-rank');
  assert.equal(client.sent[2].request.view, 'survival');
  await client.sent[2].ok({ kind: 'bench-survival' });
  assert.equal((await b).kind, 'bench-survival');
});

test('a refused build leaves the one on screen, its changes and its versions', async () => {
  const { client, store } = await opened();
  store.without('Necklace');
  await flush();
  await client.states().at(-1).ok();
  store.keep();
  const done = store.open({ kind: 'file', id: '', name: 'bad.DDOBuild', bytes: new Uint8Array([60]) });
  await flush();
  await client.states().at(-1).fail('input_rejected');
  assert.equal(await done, false);
  assert.equal(store.error.code, 'input_rejected');
  assert.equal(store.source.id, 'sample-1');
  assert.equal(store.doc.damage.total.value, 2000);
  assert.deepEqual(store.versions.map((v) => v.label), ['B']);
  assert.equal(store.canUndo, true);
});

test('one request of a visitor at a time: a change waits for the view in flight instead of being refused', async () => {
  const client = manualClient(), clock = fakeClock();
  const store = createStore({ client, clock });
  const opened = store.open({ kind: 'example', id: 'sample-1' });
  await flush();
  await client.sent[0].ok();
  await opened;
  await clock.tick(600);                                   // the slot scan goes out
  assert.equal(client.sent.at(-1).request.view, 'slots');
  const n = client.sent.length;
  store.without('Goggles');
  await flush();
  assert.equal(client.sent.length, n);                     // held until the scan is answered
  await client.sent.at(-1).fail('rate_limited', { reason: 'bench' });
  assert.equal(client.sent.at(-1).request.view, 'state');
  await client.sent.at(-1).ok();
  await clock.tick(600);
  await client.sent.at(-1).fail('rate_limited', { reason: 'bench' });
  assert.deepEqual(store.slots, { status: 'unavailable', data: null, why: 'limit' });
  const before = client.sent.length;
  store.retrySlots();
  await clock.tick(600);
  assert.equal(client.sent.length, before + 1);
});

test('while the character is edited no slot scan is asked; leaving the editor asks one', async () => {
  const { client, clock, store } = await opened();
  store.holdSlots(true);
  client.sent[0].done = true;
  store.without('Necklace');
  await flush();
  await answerAll(client);
  clock.tick(5000);
  await flush();
  assert.equal(client.sent.filter((x) => x.request.view === 'slots').length, 0);
  assert.deepEqual(store.slots, { status: 'unavailable', data: null, why: 'held' });
  store.holdSlots(false);
  assert.equal(store.slots.status, 'wait');
  clock.tick(5000);
  await flush();
  assert.equal(client.sent.filter((x) => x.request.view === 'slots').length, 1);
});

test('the character waits for the state in flight, and the next state for the character', async () => {
  const { client, store } = await opened();
  client.sent[0].done = true;
  store.without('Necklace');
  await flush();
  const asked = store.query('character');
  await flush();
  const views = () => client.sent.slice(1).map((x) => x.request.view);
  assert.deepEqual(views(), ['state'], 'one quick request at a time');
  await client.sent[1].ok();
  await flush();
  assert.deepEqual(views(), ['state', 'character']);
  store.without('Goggles');
  await flush();
  assert.deepEqual(views(), ['state', 'character']);
  await client.sent[2].ok({ kind: 'bench-character' });
  await asked;
  await flush();
  assert.deepEqual(views(), ['state', 'character', 'state']);
});

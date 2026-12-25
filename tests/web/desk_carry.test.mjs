// A link that carries a whole build: it is offered only when the copy prices as the build it was made from, and whoever
// opens it sees that build as opened, with nothing changed.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { BASE, docFor, fakeClock, flush, loadWords } from './desk_helpers.mjs';

loadWords();
const { carriedConditions, carry, linkOf, openAddress, samePrice } = await import('../../web/src/desk/link.js');
const { createStore } = await import('../../web/src/desk/state.js');
const { createShelf } = await import('../../web/src/desk/session.js');

const EMPTY = { slots: {}, weapon_filigrees: [], artifact_filigrees: [] };
const character = { name: 'C', race: 'Human', level: 30, classes: [], feats: [], unlocks: [], enhancements: [], destinies: [], reaper: [], raises: {}, tomes: {}, past_lives: {}, scores: null, skills: null };
// a copy that starts with every stance off; each one that is on adds to the DPS
const priced = (on, extra = 0) => ({ damage: { total: { value: 1000 + 100 * on.filter(Boolean).length + extra } }, figures: [{ key: 'hp', value: 500 }],
  conditions: { toggles: ['Power Attack', 'Empower Spell'].map((name, i) => ({ name, on: !!on[i] })) } });
const asker = (extra = 0) => {
  const asked = [];
  return { asked, ask: async (c) => { asked.push(c.toggles); return priced([c.toggles['Power Attack'], c.toggles['Empower Spell']], extra); } };
};

test('the stances on in the source are switched on in the copy, and only those that differ', async () => {
  const source = priced([true, false]);
  const { ask } = asker();
  const conditions = await carriedConditions(source, {}, ask);
  assert.deepEqual(conditions.toggles, { 'Power Attack': true });
  assert.ok(samePrice(source, await ask(conditions)));
});

test('a stance of the source the copy does not offer is not sent, and a copy that stays different gives no link', async () => {
  const source = priced([true, true]);
  source.conditions.toggles.push({ name: 'Only here', on: true });
  const good = asker();
  assert.deepEqual((await carriedConditions(source, { toggles: { 'Only here': true } }, good.ask)).toggles, { 'Power Attack': true, 'Empower Spell': true });
  assert.ok(good.asked.every((x) => !('Only here' in x)));
  assert.equal(await carriedConditions(source, {}, asker(50).ask), null);
});

const fakeLocation = (path) => {
  const url = new URL(path, 'https://x');
  globalThis.location = { search: url.search, hash: url.hash, origin: url.origin };
  globalThis.history = { replaceState() {} };
};

test('a carried build opens as the build shared: its gear is version A, nothing is changed, and the address still holds it', async () => {
  const { path } = await carry({ character, gear: BASE, conditions: { toggles: { 'Power Attack': true } }, engine: 'x' }, 'Shared', 'n0123456789abcdef');
  fakeLocation(path);
  const sent = [];
  const client = { send: async (req) => { sent.push(req); return docFor({ ...req, gear: req.gear || EMPTY }); } };
  const store = createStore({ client, clock: fakeClock() });
  await openAddress({ shelf: createShelf(), start: (source, { link }) => store.open(source, (base) => ({ work: link(base), versions: [], pin: 'A' })), warn: assert.fail });
  await flush();
  assert.deepEqual(sent[0].gear, BASE);
  assert.deepEqual(sent[0].conditions.toggles, { 'Power Attack': true });
  assert.equal(store.changed, false);
  assert.equal(store.canUndo, false);
  assert.equal(store.label, 'A');
  assert.equal(store.pinned, store.doc);
  // the recipient's own address holds the whole gear again, also when everything was taken off
  const again = await linkOf(store.source, store.work, store.baseGear);
  assert.match(again.url, /^\/bench\?new=n0123456789abcdef#w=/);
  store.setGear(EMPTY);
  await flush();
  assert.equal(store.changed, true);
  store.reset();
  await flush();
  assert.equal(store.changed, false);
});

// The start page hands a file to /bench (web/src/start.js, web/src/desk/session.js): the file waits apart, so a file the
// server refuses never takes the place of the build and changes the tab already had.
import test from 'node:test';
import assert from 'node:assert/strict';
import { setup } from './helpers.mjs';
import { handOff, movedTo, newest } from '../../web/src/start.js';
import { readFileSync } from 'node:fs';
import { createShelf, keyOf } from '../../web/src/desk/session.js';

setup();
function memory() {
  const m = new Map();
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => { m.set(k, String(v)); }, removeItem: (k) => { m.delete(k); }, keys: () => [...m.keys()] };
}
const file = (name, text) => ({ kind: 'file', id: '', name, bytes: new TextEncoder().encode(text) });
const work = { gear: null, conditions: { skull: 8 }, engine: null };

test('a handed file leaves the build of the tab as it was until the workbench has read it', () => {
  const store = memory();
  const shelf = createShelf(store);
  const good = file('good.DDOBuild', 'good');
  shelf.keep({ source: good, work, versions: [], pin: 'A' });
  const before = store.getItem('bench');
  assert.equal(handOff(shelf, 'broken.DDOBuild', new TextEncoder().encode('broken')), true);
  assert.equal(store.getItem('bench'), before);
  assert.equal(store.getItem('bench.file'), before);
  const next = createShelf(store);                                          // the workbench, a new page
  assert.equal(next.pending().source.name, 'broken.DDOBuild');
  next.dropPending();                                                       // refused
  assert.equal(next.pending(), null);
  assert.equal(keyOf(next.last().source), keyOf(good));
  assert.deepEqual(next.last().work, work);
});

test('the same file handed again comes with what was already done on it', () => {
  const store = memory();
  const good = file('good.DDOBuild', 'good');
  createShelf(store).keep({ source: good, work, versions: [], pin: 'A' });
  assert.equal(handOff(createShelf(store), good.name, good.bytes), true);
  assert.deepEqual(createShelf(store).pending().work, work);
});

test('a tab that keeps nothing says so', () => {
  const full = { getItem: () => null, setItem: () => { throw new Error('full'); }, removeItem: () => {} };
  assert.equal(handOff(createShelf(full), 'a.DDOBuild', new Uint8Array([1])), false);
  assert.equal(handOff(createShelf(undefined), 'a.DDOBuild', new Uint8Array([1])), false);
});

test('the former result views of / go to the workbench with the same build', () => {
  assert.equal(movedTo('?example=sample-1', ''), '/bench?example=sample-1');
  assert.equal(movedTo('', '#result'), '/bench');
  assert.equal(movedTo('?example=<x>', ''), null);
  assert.equal(movedTo('', ''), null);
});

const demo = JSON.parse(readFileSync(new URL('../../web/src/start_demo.json', import.meta.url), 'utf8'));

test('the stored example: both items bring damage, the needle moves, and the sentence names what differs', () => {
  for (const side of ['a', 'b']) assert.ok(demo[side].slots.rows.find((r) => r.slot === demo.slot).dps < 0, `${side} brings something`);
  const [a, b] = [demo.a.damage.total.value, demo.b.damage.total.value];
  assert.ok(Math.abs(b / a - 1) > 0.1, `${a} to ${b}`);
  for (const [from, to] of Object.values(demo.why)) assert.ok(to > from);
});

test('the newest builds are the ones that open on the workbench, latest first', () => {
  const lib = { canOpen: (r) => r.held };
  const rows = [{ id: 'a', created: '2026-01-01', held: true }, { id: 'b', created: '2026-05-01', held: false }, { id: 'c', created: '2026-03-01', held: true }];
  assert.deepEqual(newest(rows, lib).map((r) => r.id), ['c', 'a']);
  assert.equal(newest(rows, lib, 1).length, 1);
});

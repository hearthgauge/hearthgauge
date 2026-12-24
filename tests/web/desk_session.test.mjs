// What the tab keeps: each build under its own identity.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createShelf, keyOf } from '../../web/src/desk/session.js';

const memory = () => {
  const m = new Map();
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) };
};
const file = (name, ...bytes) => ({ kind: 'file', id: '', name, bytes: new Uint8Array(bytes) });
const work = { gear: { slots: {}, weapon_filigrees: [], artifact_filigrees: [] }, conditions: {}, engine: null };
const entry = (source) => ({ source, work, versions: [{ label: 'B', gear: work.gear }], pin: 'B' });

test('a file is its name and bytes: another file, even of the same name, has nothing kept', () => {
  assert.equal(keyOf(file('a.DDOBuild', 1, 2)), keyOf(file('a.DDOBuild', 1, 2)));
  const shelf = createShelf(memory());
  shelf.keep(entry(file('a.DDOBuild', 1, 2)));
  assert.equal(shelf.recall(keyOf(file('b.DDOBuild', 1, 2))), null);
  assert.equal(shelf.recall(keyOf(file('a.DDOBuild', 1, 3))), null);
  assert.equal(shelf.recall(keyOf(file('a.DDOBuild', 1, 2))).versions.length, 1);
});

test('a reload finds the file and its work, also after an example was opened', () => {
  const store = memory();
  const k = createShelf(store).keep(entry(file('a.DDOBuild', 9, 8, 7)));
  const shelf = createShelf(store);
  assert.deepEqual([...shelf.last().source.bytes], [9, 8, 7]);
  shelf.keep({ source: { kind: 'example', id: 'sample-3' }, work, versions: [], pin: 'A' });
  const after = createShelf(store);
  assert.equal(after.last().source.id, 'sample-3');
  assert.equal(after.recall(k).pin, 'B');
  assert.deepEqual(after.recall(k).work, work);
});

test('a blocked or damaged storage keeps what it can in memory', () => {
  const shelf = createShelf({ getItem() { throw new Error('no'); }, setItem() { throw new Error('no'); }, removeItem() { throw new Error('no'); } });
  const k = shelf.keep(entry(file('a.DDOBuild', 1)));
  assert.equal(shelf.recall(k).pin, 'B');
  assert.equal(shelf.last(), null);
});

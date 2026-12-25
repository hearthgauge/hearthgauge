// My items (/tools?t=items): the Trove parsers, the matching, the store and the table's rules. Exports are invented.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { TroveError, csvRows, parseCsv, parseTrove, placeOf } from '../../web/src/owned/trove.js';
import { buildIndex, matchAll } from '../../web/src/owned/match.js';
import { createStore } from '../../web/src/owned/store.js';
import { SHARED, filterRows, rowsOf, sortRows, summary, unmatched } from '../../web/src/tools/items-view.js';

const file = (name, content, path = '') => ({ name, path, text: async () => (typeof content === 'string' ? content : JSON.stringify(content)) });
const inventory = file('Testa-inventory.json', {
  Name: 'Testa',
  Inventory: [
    { Name: 'Ring of Tests', Container: 'Equipped', EquipsTo: ['First Finger'], Binding: 'BtC', MinimumLevel: 30,
      AugmentSlots: [{ Color: 'Blue', Effect: { Name: 'Topaz of Testing 10' } }, { Color: 'Red', Effect: null }] },
    { Name: 'Made Up Potion', Quantity: 5, Tab: 2 },
    { Name: 'Spent', Quantity: 0 },
  ],
});
const bank = file('Testa-bank.json', { Name: 'Testa', PersonalBank: { Tabs: { 1: { Name: 'Main', Pages: { 1: { Items: [{ Name: 'Crossbow of Tests', MinimumLevel: 12 }] } } } } } });
const account = file('account.json', { SharedBank: { Tabs: { 8: { Name: 'Gear' } }, Items: { a: { Name: 'Ring of Tests', Quantity: 2, TabIId: 8, CharacterName: 'Testa', Binding: 'BtA' } } } });
const catalogue = buildIndex({
  items: [{ n: 'Ring of Tests', s: ['Ring'], l: 30 }, { n: 'Crossbow of Tests (level 12)', s: ['Weapon1'], l: 12, w: { t: 'Light Crossbow' } }],
  augments: [{ n: 'Topaz of Testing', k: ['Blue'], l: 8 }],
  filigrees: [{ n: 'Invented Set: +1 Luck', t: ['Invented Set'] }],
});

test('v5: inventory, banks and account, with slotted augments', async () => {
  const got = await parseTrove([inventory, bank, account, file('preferences.json', {})]);
  assert.deepEqual([got.format, got.ignored, got.entries.length], ['v5', 1, 5]);
  const [ring, augment, potion, crossbow, shared] = got.entries;
  assert.deepEqual([ring.character, ring.place, ring.bound, ring.detail], ['Testa', 'equipped', 'character', 'First Finger']);
  assert.deepEqual([augment.name, augment.inside], ['Topaz of Testing 10', 'Ring of Tests']);
  assert.deepEqual([potion.quantity, potion.detail], [5, 'Tab 2']);
  assert.deepEqual([crossbow.place, crossbow.detail], ['bank', 'Main · Page 1']);
  assert.deepEqual([shared.character, shared.place, shared.detail, shared.bound], ['', 'shared', 'Gear', 'account']);
});

test('csv: quoted fields, extra columns, places', async () => {
  const csv = '﻿SubscriptionHash,Character,Location,Tab,Name,Quantity,Binding\r\nx,Testa,SharedCraftingBank,1,"Ingot, ""shiny""",20,None\r\nx,Testa,Bank,,Ring of Tests,1,BtC\r\n\r\n';
  const got = await parseTrove([file('TroveExport.Inventory.csv', csv), file('TroveExport.csv', 'other')]);
  assert.deepEqual(got.entries.map((e) => [e.name, e.character, e.place, e.quantity, e.bound]), [['Ingot, "shiny"', '', 'crafting', 20, 'none'], ['Ring of Tests', 'Testa', 'bank', 1, 'character']]);
  assert.equal(parseCsv('Character,Location,Name\nA,Inventory,B')[0].quantity, 1);
  assert.deepEqual([placeOf('ReincarnationBank'), placeOf('Equipped'), placeOf('Mail')], ['reincarnation', 'equipped', 'other']);
  assert.equal(csvRows('a,"b'), null);
});

test('bad batches are refused whole, each with a code', async () => {
  const code = async (files) => { try { await parseTrove(files); return 'read'; } catch (e) { assert.ok(e instanceof TroveError); return e.code; } };
  assert.equal(await code([]), 'nothing');
  assert.equal(await code([file('notes.txt', 'x')]), 'nothing');
  assert.equal(await code([inventory, file('account.json', '{')]), 'json_bad');
  assert.equal(await code([file('account.json', {})]), 'json_bad');
  assert.equal(await code([file('a-inventory.json', { Inventory: [{ Name: 'X', Quantity: -1 }] })]), 'json_bad');
  assert.equal(await code([file('a-inventory.json', { Inventory: [] })]), 'empty');
  assert.equal(await code([file('x.csv', 'a,b\n1,2')]), 'csv_columns');
  assert.equal(await code([file('x.csv', 'Name,Character,Location,Quantity\nRing,A,Bank,many')]), 'csv_row');
  assert.equal(await code([file('a.csv', ''), file('b.csv', '')]), 'several_csv');
  assert.equal(await code([inventory, inventory]), 'twice');
  assert.equal(await code([{ ...inventory, path: 'Trove/Thrane/a/x' }, { ...bank, path: 'Trove/Cormyr/a/y' }]), 'servers');
  assert.equal(await code([{ ...inventory, size: 1e9 }]), 'too_large');
  const words = JSON.parse(readFileSync(new URL('../../web/src/i18n/en.tools.items.json', import.meta.url), 'utf8'));
  for (const c of ['nothing', 'json_bad', 'csv_broken', 'csv_columns', 'csv_row', 'several_csv', 'servers', 'twice', 'too_large', 'unreadable', 'empty']) assert.ok(words['tools.items.err.' + c], c);
});

test('names are matched: level variants, augments by value, filigrees, the rest left out', async () => {
  const got = await parseTrove([inventory, bank]);
  const all = matchAll([...got.entries, { ...got.entries[0], name: 'filigree: invented set +1 luck' }], catalogue);
  assert.deepEqual(all.map((e) => [e.kind, e.as]), [['item', 'Ring of Tests'], ['augment', 'Topaz of Testing'], ['', ''], ['item', 'Crossbow of Tests (level 12)'], ['filigree', 'Invented Set: +1 Luck']]);
  assert.deepEqual(unmatched(all), [['Made Up Potion', 5]]);
});

test('augments that differ only in value keep their own rows', () => {
  const owned = (name) => ({ name, quantity: 1, character: 'Testa', place: 'bank', bound: '', inside: '' });
  const rows = rowsOf(matchAll([owned('Topaz of Testing 10'), owned('Topaz of Testing 40'), owned('Topaz of Testing 40')], catalogue));
  assert.deepEqual(rows.map((r) => [r.name, r.kind, r.quantity]), [['Topaz of Testing 10', 'augment', 1], ['Topaz of Testing 40', 'augment', 2]]);
});

test('the store answers has and where, tells its listeners and erases', async () => {
  let kept = null;
  const backend = { read: async () => kept, write: async (v) => { kept = v; }, remove: async () => { kept = null; } };
  const store = createStore(backend);
  await store.ready();
  let told = 0;
  const off = store.onChange(() => told++);
  const entries = matchAll((await parseTrove([inventory, bank, account])).entries, catalogue);
  assert.equal(await store.replace({ importedAt: '2026-01-01T00:00:00Z', format: 'v5', server: '', entries }), true);
  assert.deepEqual([store.has('ring  of tests'), store.has('Topaz of Testing'), store.has('Ring of Nothing')], [true, true, false]);
  assert.deepEqual(store.where('Ring of Tests').map((e) => [e.character, e.place]), [['Testa', 'equipped'], ['', 'shared']]);
  assert.deepEqual(store.characters(), ['Testa']);
  const again = createStore(backend);
  await again.ready();
  assert.equal(again.list().length, entries.length);
  await store.clear();
  assert.deepEqual([kept, store.list(), store.has('Ring of Tests'), told], [null, [], false, 2]);
  off();
  const blocked = createStore({ read: async () => { throw new Error('blocked'); }, write: async () => { throw new Error('blocked'); }, remove: async () => { throw new Error('blocked'); } });
  await blocked.ready();
  assert.equal(await blocked.replace({ entries }), false);
  await assert.rejects(blocked.clear());
});

test('the table: filters, order, summary', async () => {
  const all = matchAll((await parseTrove([inventory, bank, account])).entries, catalogue);
  const rows = rowsOf(all);
  const names = (f) => sortRows(filterRows(rows, f)).map((r) => r.name);
  assert.deepEqual(names({}), ['Crossbow of Tests (level 12)', 'Ring of Tests', 'Ring of Tests', 'Topaz of Testing 10']);
  assert.deepEqual(names({ kind: 'none' }), ['Made Up Potion']);
  assert.equal(names({ kind: 'all' }).length, 5);
  assert.deepEqual(names({ character: SHARED }), ['Ring of Tests']);
  assert.deepEqual(names({ slot: 'Weapon1', max: '20' }), ['Crossbow of Tests (level 12)']);
  assert.deepEqual(names({ bound: 'account', place: 'shared' }), ['Ring of Tests']);
  assert.deepEqual(names({ q: 'topaz', min: '1' }), ['Topaz of Testing 10']);
  assert.equal(sortRows(rows, '-quantity')[0].quantity, 5);
  assert.deepEqual(summary(all).map((s) => [s.character, s.item, s.augment, s.none]), [['Testa', 2, 1, 5], ['', 2, 0, 0]]);
});

test('each module stays under 14 KB gzip and writes no markup from text', () => {
  for (const name of ['owned/trove.js', 'owned/match.js', 'owned/store.js', 'tools/items.js', 'tools/items-view.js']) {
    const source = readFileSync(new URL('../../web/src/' + name, import.meta.url), 'utf8');
    assert.ok(gzipSync(source, { level: 9 }).length <= 14 * 1024, name);
    assert.doesNotMatch(source.replace(/\/\/.*$/gm, ''), /innerHTML|localStorage|\beval\(|fetch\(|style:/, name);
  }
});

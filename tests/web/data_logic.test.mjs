// The Game data page without a browser: the address, the search, the filters, the order, and the places a change can go.
import test from 'node:test';
import assert from 'node:assert/strict';
import { formatAddress, parseAddress, thing } from '../../web/src/data/url.js';
import { filterRows, fold, searchAll, sortRows } from '../../web/src/data/find.js';
import { places } from '../../web/src/data/try.js';
import { tiers, short } from '../../web/src/data/k-trees.js';
import { columns, compareRows, endgameFirst, filesFor } from '../../web/src/data/k-items.js';
import { dropOrder } from '../../web/src/data/table.js';
import { mainHand, nameSets, setTitle } from '../../web/src/data/k-gear.js';
import { whole } from '../../web/src/data/k-world.js';

test('a search is an address and comes back from it', () => {
  const s = { k: 'items', q: 'blood & "rage"', filters: { slot: 'Ring', stat: 'skill:Spot' }, sort: '-l', id: "Baphomet's Reign", e: '', cmp: ['A | B', 'C'], cols: ['con', 'prr'] };
  const back = parseAddress(new URL('https://x.test' + formatAddress(s)).search);
  assert.deepEqual(back, s);
  assert.equal(formatAddress(parseAddress('')), '/data');
  assert.equal(parseAddress('?k=items&cmp=1&cmp=2&cmp=3&cmp=4&cmp=5').cmp.length, 4);
  assert.equal(parseAddress(thing('sets', 'A & B').slice(5)).id, 'A & B');
});

const row = (n, extra = {}) => ({ n, _s: fold(n), ...extra });

test('search: every word, names first, accents and apostrophes forgotten', () => {
  const index = { items: [row('Ring of the Blood Moon'), row('Bloodstone'), row('Blood')].map((r) => ({ n: r.n, s: r._s })), sets: [{ n: "Moon's Blood", s: fold("Moon's Blood") }] };
  const found = searchAll(index, 'blood');
  assert.deepEqual(found[0].rows.map((r) => r.n), ['Blood', 'Bloodstone', 'Ring of the Blood Moon']);
  assert.equal(searchAll(index, 'moons blood')[0].kind, 'sets');
  assert.deepEqual(searchAll(index, '   '), []);
  assert.equal(searchAll(index, 'blood', 1)[0].total, 3);
});

test('filters and order: a row without the figure goes last both ways', () => {
  const rows = [row('b', { l: 3 }), row('a', { l: null }), row('c', { l: 9 })];
  const cols = [{ key: 'l', val: (r) => r.l }];
  assert.deepEqual(sortRows(rows, cols, 'l').map((r) => r.n), ['b', 'c', 'a']);
  assert.deepEqual(sortRows(rows, cols, '-l').map((r) => r.n), ['c', 'b', 'a']);
  const filters = [{ key: 'min', test: (r, v) => (r.l || 0) >= Number(v) }];
  assert.deepEqual(filterRows(rows, filters, { min: '4' }, '').map((r) => r.n), ['c']);
  assert.deepEqual(filterRows(rows, filters, { min: '' }, 'b').map((r) => r.n), ['b']);
});

const meta = { stats: { con: 'Constitution' }, types: { 'Great Axe': 'Great axes' }, slots: { Ring1: ['Ring'], Weapon1: ['Great axes', 'Bows'] }, added_sockets: {},
  groups: { Ring: { files: [{ file: 'r.json' }] }, 'Great axes': { files: [{ file: 'g.json' }] }, Bows: { files: [{ file: 'b.json' }] } } };

test('only the files a filter needs are fetched, and a chosen stat is a column', () => {
  assert.deepEqual(filesFor(meta, { slot: 'Ring' }), ['r.json']);
  assert.deepEqual(filesFor(meta, { slot: 'Weapon1', type: 'Great Axe' }), ['g.json']);
  assert.equal(filesFor(meta, {}).length, 3);
  const keys = columns(meta, { filters: { stat: 'con' }, cols: [] }).map((c) => c.key);
  assert.ok(keys.includes('s:con'));
  assert.deepEqual(compareRows(meta, [{ n: 'x', s: ['Ring'], f: { con: 2 } }, { n: 'y', s: ['Ring'] }]).find((r) => r[0] === 'Constitution')[1], [2, '']);
});

const doc = { build: { name: 'T' }, gear: {
  value: { slots: { Ring1: { item: 'Old', augments: [] }, Trinket: { item: 'Box', augments: [] } }, weapon_filigrees: [{ name: 'F1', rare: true }], artifact_filigrees: [] },
  filigree_limits: { weapon: 1, artifact: 1 },
  slots: [{ slot: 'Trinket', item: 'Box', sockets: [{ type: 'Green', augment: '' }, { type: 'Red', augment: '' }] }] } };
const cat = { meta, augs: new Map(), items: [], choices: [] };

test('try it: where a thing can go on the gear worn now', () => {
  const ring = places('items', { n: 'New', s: ['Ring'] }, doc, cat);
  assert.equal(ring.length, 2);
  assert.equal(ring[1].apply().slots.Ring2.item, 'New');
  const aug = places('augments', { n: 'Gem', k: ['Green'] }, doc, cat);
  assert.equal(aug.length, 1);
  assert.deepEqual(aug[0].apply().slots.Trinket.augments[0], { name: 'Gem', level: null, socket: 'Green' });
  const fil = places('filigrees', { n: 'F2' }, doc, cat);
  assert.equal(fil.length, 2);                                   // replace the one weapon filigree (no room), add an artifact one
  assert.deepEqual(fil[0].apply().weapon_filigrees, [{ name: 'F2', rare: true }]);
  assert.equal(places('gearsets', { gear: { slots: { Belt: { item: 'B', augments: [] } } } }, doc, cat)[0].apply().slots.Belt.item, 'B');
});

test('a tree is read tier by tier, left to right', () => {
  const rows = [{ n: 'T: b', x: 1, y: 1 }, { n: 'T: a', x: 0, y: 1 }, { n: 'T: core', x: 0, y: 0 }];
  assert.deepEqual(tiers(rows).map(([y, r]) => [y, r.map((x) => short(x.n, 'T'))]), [[0, ['core']], [1, ['a', 'b']]]);
});

test('a narrow table loses its least wanted columns, never the name, a chosen stat or the sorted one', () => {
  const cols = [{ key: 'n' }, { key: 'l' }, { key: 's:con', cls: 'stat' }, { key: 'a', cls: 'opt' }, { key: 'b', cls: 'opt2' }, { key: 'c', cls: 'opt2' }];
  assert.deepEqual(dropOrder(cols, '-a').map((c) => c.key), ['c', 'b', 'l']);
});

test('gear sets of one style and level are told apart, and a plain weapon is said', () => {
  const set = (aim, role, extra = {}) => ({ styleName: 'Bow', levels: [36, 36], aim, role, gear: { slots: {} }, ...extra });
  const all = nameSets([set('End game', 'ranged'), set('End game', 'trapsmith'), set('Damage', 'ranged'), set('Damage', 'ranged')]);
  assert.equal(new Set(all.map(setTitle)).size, 4);
  assert.deepEqual(mainHand(set('x', 'tank', { slots: [{ slot: 'Weapon1', item: 'Plain Club +6', placeholder: 1 }] })), { name: 'Plain Club +6', plain: true });
  assert.equal(mainHand(set('x', 'tank')), null);
  assert.equal(whole(9.3), 9);
});

test('items before a column is chosen: highest level first, upgraded copies after all the others', () => {
  const rows = [row('Old (level 36)', { l: 36 }), row('Zed', { l: 35 }), row('Ay', { l: 35 }), row('Low', { l: 3 }), row('None')];
  assert.deepEqual(endgameFirst(rows).map((r) => r.n), ['Ay', 'Zed', 'Low', 'None', 'Old (level 36)']);
});

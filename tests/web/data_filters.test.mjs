// The items filters of /data: several choices, bonuses with their type, the numbers next to the choices, the address.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { extendDictionary } from '../../web/src/i18n.js';
import { formatAddress, parseAddress } from '../../web/src/data/url.js';
import { filterRows, fold } from '../../web/src/data/find.js';
import { countFacets, paintCounts } from '../../web/src/data/facets.js';
import { MAX_BONUSES, addBonus, bonusesOf, columns, filesFor, filters, loadTyped, prune } from '../../web/src/data/k-items.js';

const web = new URL('../../web/', import.meta.url);
const read = (p) => JSON.parse(readFileSync(new URL(p, web)));
for (const f of ['en.json', 'en.data.json']) extendDictionary(read('src/i18n/' + f));

const meta = { stats: { str: 'Strength', con: 'Constitution', prr: 'Physical Sheltering' }, types: { 'Great Axe': 'Great axes', Longbow: 'Bows' },
  slots: { Ring1: ['Ring'], Weapon1: ['Great axes', 'Bows'], Belt: ['Belt'] },
  groups: { Ring: { files: [{ file: 'r.json' }] }, Belt: { files: [{ file: 'be.json' }] }, 'Great axes': { files: [{ file: 'g.json' }] }, Bows: { files: [{ file: 'b.json' }] } } };
const rows = [
  { n: 'Band', s: ['Ring'], l: 10, f: { str: 7 }, t: ['Twin'], o: { p: 'Isle', r: 1 } },
  { n: 'Loop', s: ['Ring'], l: 30, f: { str: 3, con: 5 }, o: { p: 'Vale', c: 1 }, k: ['Blue'] },
  { n: 'Sash', s: ['Belt'], l: 20, f: { con: 9 }, o: {} },
  { n: 'Cleaver', s: ['Weapon1'], l: 5, w: { t: 'Great Axe' }, f: {} },
].map((r) => ({ ...r, _s: fold(r.n) }));
const list = filters(meta, rows);
const found = (values, q = '') => filterRows(rows, list, values, q).map((r) => r.n);

test('several values of a filter are several values in the address', () => {
  const s = parseAddress('?k=items&slot=Ring&slot=Belt&pack=Isle&bonus=str~Insightful~5&bonus=con~~&mode=any&own=1');
  assert.deepEqual(s.filters, { slot: 'Ring|Belt', pack: 'Isle', bonus: 'str~Insightful~5|con~~', mode: 'any', own: '1' });
  assert.deepEqual(parseAddress(formatAddress(s).slice(5)).filters, s.filters);
});

test('several slots, types and packs; rare and raid; each value once', () => {
  assert.deepEqual(found({ slot: 'Ring|Belt' }), ['Band', 'Loop', 'Sash']);
  assert.deepEqual(found({ slot: 'Ring', pack: 'Isle|Vale' }), ['Band', 'Loop']);
  assert.deepEqual(found({ type: 'Great Axe|Longbow' }), ['Cleaver']);
  assert.deepEqual(found({ rare: 'only' }), ['Loop']);
  assert.deepEqual(found({ raid: 'no', slot: 'Ring' }), ['Loop']);
  assert.deepEqual(filesFor(meta, { slot: 'Ring|Belt' }), ['r.json', 'be.json']);
  assert.deepEqual(filesFor(meta, { slot: 'Weapon1', type: 'Longbow' }), ['b.json']);
  assert.deepEqual(prune({ meta }, { slot: 'Ring', type: 'Great Axe' }), { slot: 'Ring' });
  assert.deepEqual(prune({ meta }, { slot: 'Weapon1|Ring', type: 'Great Axe|Nope' }), { slot: 'Weapon1|Ring', type: 'Great Axe|Nope' });
});

test('bonuses: all or any of them, a least value, and an address is not trusted', () => {
  assert.deepEqual(found({ bonus: 'str~~|con~~' }), ['Loop']);
  assert.deepEqual(found({ bonus: 'str~~|con~~', mode: 'any' }), ['Band', 'Loop', 'Sash']);
  assert.deepEqual(found({ bonus: 'con~~6', mode: 'any' }), ['Sash']);
  assert.deepEqual(bonusesOf(meta, 'toString~x~1|<b>|con~~abc'), [{ spec: 'con~~abc', stat: 'con', type: '', least: 0 }]);
  assert.equal(bonusesOf(meta, Array(9).fill('con~~').join('|')).length, MAX_BONUSES);
  const box = { querySelector: (s) => ({ value: { stat: 'str', type: 'Insightful', min: '4' }[/"(\w+)"/.exec(s)[1]] }) };
  assert.deepEqual(addBonus({ meta }, box, { bonus: 'str~~' }), { bonus: 'str~~|str~Insightful~4' });
  assert.equal(addBonus({ meta }, box, { bonus: 'con~a~|con~b~|con~c~|con~d~' }), null);
});

test('the number next to a choice follows the other filters, not its own', () => {
  const c = countFacets(rows, list, { slot: 'Ring', pack: 'Isle' }, '');
  assert.equal(c.slot.get('Ring'), 1);
  assert.equal(c.slot.get('Belt'), undefined);
  assert.deepEqual([...c.pack], [['Isle', 1], ['Vale', 1]]);
  assert.equal(c.raid.get('only'), 1);
  // all of them: a further bonus is counted among what is found; any of them: among what the other filters keep
  assert.equal(countFacets(rows, list, { bonus: 'str~~' }, '').stat.get('con'), 1);
  assert.equal(countFacets(rows, list, { bonus: 'str~~', mode: 'any' }, '').stat.get('con'), 2);
  assert.equal(countFacets(rows, list, {}, 'loop').slot.get('Ring'), 1);
});

test('a bonus with its type is read from bonuses.json and becomes a column', { skip: !existsSync(new URL('data/bonuses.json', web)) }, async () => {
  globalThis.fetch = async (url) => ({ ok: true, json: async () => JSON.parse(readFileSync(url)) });
  const typed = await loadTyped();
  assert.ok(typed.types.includes('Insightful') && typed.types.includes('Quality'));
  const name = 'Legendary Amethyst Loupe';
  const real = { ...meta, stats: { 'skill:Spot': 'Spot' } };
  const spot = filters(real, []).find((f) => f.key === 'bonus');
  const hit = (v) => spot.test({ n: name, f: { 'skill:Spot': 20 } }, spot.prep(v, {}));
  assert.ok(hit('skill:Spot~Competence~20'));
  assert.ok(!hit('skill:Spot~Insightful~'));
  assert.ok(!hit('skill:Spot~Competence~21'));
  const col = columns(real, { filters: { bonus: 'skill:Spot~Competence~' }, cols: [] }).find((x) => x.key === 'b:skill:Spot~Competence');
  assert.equal(col.label, 'Competence Spot');
  assert.equal(col.val({ n: name }), 20);
});

test('a choice that would keep no item is left out, unless it is the one chosen', () => {
  const row = (value) => { const el = { dataset: { facet: 'pack', value }, textContent: '', parentElement: { hidden: false, classList: { toggle() {} } } }; return el; };
  const small = [row('Isle'), row('Vale'), row('Gone')];
  const option = (value) => ({ value, textContent: value, dataset: {} });
  const options = [option(''), option('Blue'), option('Set Bonus 2'), option('Red')];
  const select = { tagName: 'SELECT', value: 'Red', dataset: { filter: 'socket' }, querySelectorAll: () => options };
  const box = { querySelectorAll: (s) => (s.startsWith('small') ? small : s.startsWith('select') ? [select] : []) };
  paintCounts(box, { pack: new Map([['Isle', 2]]), socket: new Map([['Blue', 1]]) }, { pack: 'Vale', socket: 'Red' });
  assert.deepEqual(small.map((s) => s.parentElement.hidden), [false, false, true]);
  assert.deepEqual(options.map((o) => !!o.hidden), [false, false, true, false]);
  assert.deepEqual(options.map((o) => !!o.disabled), [false, false, true, false]);
});

test('the two spellings of the rune arm are one weapon type', () => {
  const two = { ...meta, types: { 'Rune Arm': 'Orbs', RuneArm: 'Orbs' } };
  assert.deepEqual(filters(two, []).find((f) => f.key === 'type').options.map(([v]) => v), ['Rune Arm']);
});

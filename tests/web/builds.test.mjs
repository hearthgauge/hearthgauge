// My builds (/builds and "Keep in My builds"): the records, the storage rules, the export file, the automatic save and
// two tabs on one build.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createLibrary, LibraryError } from '../../web/src/builds/store.js';
import { BUILDS_MAX, cleanMeta, exportParts, figuresOf, readExport } from '../../web/src/builds/record.js';
import { createKeeper, freeName } from '../../web/src/builds/keeper.js';
import { shown, table, empty, report } from '../../web/src/builds/view.js';
import { openKept, panel } from '../../web/src/desk/keep/index.js';
import { createStore } from '../../web/src/desk/state.js';
import { setDictionary } from '../../web/src/i18n.js';
import { textOf, walk } from '../../web/src/vdom.js';
import { fakeClock, flush, manualClient } from './desk_helpers.mjs';

const read = (p) => JSON.parse(readFileSync(new URL(p, import.meta.url), 'utf8'));
setDictionary({ ...read('../../web/src/i18n/en.builds.json'), ...read('../../web/src/i18n/en.bench.keep.json') });

// one database shared by the tabs that are given it
function memory({ full = false } = {}) {
  const db = { builds: new Map(), files: new Map(), links: new Map(), full, watchers: [] };
  const copy = (v) => structuredClone(v);
  return {
    db,
    backend: () => ({
      all: async () => [...db.builds.values()].map(copy),
      files: async (keys) => Object.fromEntries(keys.map((k) => [k, copy(db.files.get(k))])),
      async change(plan) {
        const { put = [], del = [], files = [] } = plan([...db.builds.values()].map(copy));
        if (db.full && put.length) throw Object.assign(new Error('quota'), { name: 'QuotaExceededError' });
        for (const m of put) db.builds.set(m.id, copy(m));
        for (const k of del) db.builds.delete(k);
        for (const [k, b] of files) if (b) db.files.set(k, copy(b)); else db.files.delete(k);
      },
      links: async () => [...db.links.values()].map(copy),
      putLink: async (x) => { db.links.set(x.id, copy(x)); },
      delLink: async (k) => { db.links.delete(k); },
      clear: async () => { db.builds.clear(); db.files.clear(); db.links.clear(); },
    }),
  };
}
let clock = 1000;
const lib = (m = memory()) => createLibrary(m.backend(), { now: () => (clock += 1) });
const work = (extra = {}) => ({ gear: null, character: null, conditions: {}, engine: null, ...extra });
const gear = (item) => ({ slots: { Goggles: { item, augments: [] } }, weapon_filigrees: [], artifact_filigrees: [] });
const file = (name = 'a.DDOBuild') => ({ kind: 'file', id: '', name, bytes: new Uint8Array([60, 63, 1, 2]) });
const record = (name, extra = {}) => ({ name, source: { kind: 'example', id: 'sample-1' }, work: work(), versions: [], pin: 'A', figures: { dps: 100 }, ...extra });
const code = (c) => (e) => e instanceof LibraryError && e.code === c;

test('a build is kept with its file, read back, saved over its revision only, and put back after a delete', async () => {
  const mine = lib();
  const made = await mine.add(record('One', { source: file(), note: 'n\u0000ote', folder: 'Melee' }));
  assert.match(made.id, /^b[0-9a-f]{16}$/);
  let got = await mine.get(made.id);
  assert.deepEqual([...got.source.bytes], [60, 63, 1, 2]);
  assert.equal(got.note, 'n ote');
  const saved = await mine.save(made.id, { work: work({ gear: gear('X') }), versions: [], pin: 'A', figures: { dps: 120 } }, 1);
  assert.equal(saved.rev, 2);
  await assert.rejects(mine.save(made.id, { work: work(), versions: [], pin: 'A' }, 1), code('stale'));
  assert.equal((await mine.update(made.id, { name: 'Renamed' })).rev, 2, 'a new name is not a new revision');
  const gone = await mine.remove(made.id);
  assert.deepEqual(await mine.list(), []);
  await assert.rejects(mine.save(made.id, { work: work() }, 2), code('gone'));
  await mine.restore(gone);
  got = await mine.get(made.id);
  assert.equal(got.name, 'Renamed');
  assert.equal(got.rev, 2);
  assert.equal(got.work.gear.slots.Goggles.item, 'X');
  assert.equal(got.source.bytes.length, 4);
  const twin = await mine.duplicate(made.id, 'Renamed (copy)');
  assert.notEqual(twin.id, made.id);
  assert.equal((await mine.get(twin.id)).source.bytes.length, 4);
});

test('limits and a storage that refuses are said by their code, and change nothing', async () => {
  const m = memory();
  const mine = lib(m);
  for (let i = 0; i < BUILDS_MAX; i++) await mine.add(record('b' + i));
  await assert.rejects(mine.add(record('one too many')), code('many'));
  await mine.update((await mine.list())[0].id, { folder: 'still editable when full' });
  m.db.full = true;
  await assert.rejects(mine.update((await mine.list())[0].id, { name: 'x' }), code('full'));
  const blocked = createLibrary({ all: async () => { throw new Error('no'); }, change: async () => { throw new Error('no'); } });
  await assert.rejects(blocked.list(), code('blocked'));
  await assert.rejects(blocked.add(record('a')), code('blocked'));
});

test('what the database holds is not trusted: a damaged record is left out', async () => {
  const m = memory();
  m.db.builds.set('x', { id: 'x', name: 'bad id' });
  m.db.builds.set('b0000000000000001', { id: 'b0000000000000001', source: { kind: 'library', id: '../etc' }, work: work() });
  m.db.builds.set('b0000000000000002', { id: 'b0000000000000002', source: { kind: 'example', id: 'sample-1' }, work: 7 });
  assert.deepEqual(await lib(m).list(), []);
  const meta = cleanMeta({ source: { kind: 'example', id: 'sample-1' }, work: {}, name: 'N', figures: { dps: 'x', race: 4 }, junk: 1 });
  assert.equal(meta.figures.dps, null);
  assert.equal('junk' in meta, false);
});

test('export, then import elsewhere: the same builds; each refused entry is named', async () => {
  const from = lib();
  await from.add(record('With file', { source: file(), work: work({ other: { id: 'file:4:1:b', gear: null } }), other: file('b.DDOBuild') }));
  await from.add(record('Plain', { folder: 'F' }));
  const records = [];
  for (const m of await from.list()) records.push(await from.get(m.id));
  const text = exportParts(records).join('');
  const to = lib();
  const { entries } = readExport(text);
  assert.deepEqual(await to.importAll(entries), { added: 2, refused: [] });
  const back = await to.get((await to.list()).find((m) => m.name === 'With file').id);
  assert.deepEqual([...back.source.bytes], [60, 63, 1, 2]);
  assert.equal(back.other.name, 'b.DDOBuild');
  assert.equal(back.other.bytes.length, 4);
  assert.deepEqual((await to.importAll(entries)).refused.map((r) => r.why), ['here', 'here']);
  const hostile = await to.importAll([null, { name: 'no source' }, { name: 'S', source: { kind: 'library', id: 'zz' } },
    { name: 'F', source: { kind: 'file', name: 'f', b64: '***' }, work: {} }, { name: 'W', source: { kind: 'example', id: 'sample-1' } }]);
  assert.equal(hostile.added, 0);
  assert.deepEqual(hostile.refused.map((r) => [r.index, r.why]), [[1, 'shape'], [2, 'shape'], [3, 'source'], [4, 'file'], [5, 'work']]);
  assert.match(textOf({ tag: 'div', attrs: {}, children: report(hostile).flat(5).filter(Boolean) }), /5 entries were refused:.*Entry 4, F:/);
  assert.deepEqual(readExport('{'), { refused: 'json' });
  assert.deepEqual(readExport('{"builds":[]}'), { refused: 'format' });
});

test('delete codes of short links are kept, listed and forgotten with the builds', async () => {
  const mine = lib();
  await mine.keepLink({ id: 'abcdefgh23', delete_token: 't', name: 'N' });
  await assert.rejects(mine.keepLink({ id: '../x', delete_token: 't' }), code('bad'));
  assert.deepEqual((await mine.listLinks()).map((l) => [l.id, l.delete_token, l.name]), [['abcdefgh23', 't', 'N']]);
  await mine.forgetLink('abcdefgh23');
  assert.deepEqual(await mine.listLinks(), []);
});

test('the list: search, folder, order; names that do not look alike', async () => {
  const mine = lib();
  await mine.add(record('Alpha', { folder: 'Melee', figures: { dps: 10, race: 'Human', level: 30 } }));
  await mine.add(record('Beta', { note: 'bow build', figures: { dps: 90, level: 34 } }));
  const metas = await mine.list();
  const names = (o) => shown(metas, o).map((m) => m.name);
  assert.deepEqual(names({}), ['Beta', 'Alpha']);
  assert.deepEqual(names({ sort: 'name' }), ['Alpha', 'Beta']);
  assert.deepEqual(names({ sort: 'dps' }), ['Beta', 'Alpha']);
  assert.deepEqual(names({ query: 'bow' }), ['Beta']);
  assert.deepEqual(names({ query: 'human melee' }), ['Alpha']);
  assert.deepEqual(names({ folder: 'Melee' }), ['Alpha']);
  assert.equal(names({ folder: '\u0000' }).join(), 'Beta');
  const links = [];
  walk(table(shown(metas, {}), { selected: new Set(), editing: '', draft: null }), (n) => { if (n.tag === 'a') links.push(n.attrs.href); });
  assert.equal(links.length, 2);
  assert.match(links[0], /^\/bench\?kept=b[0-9a-f]{16}$/);
  assert.match(textOf(empty()), /Open a build on the workbench/);
  assert.equal(freeName('Alpha', metas), 'Alpha (2)');
});

// ---------------------------------------------------------------- the workbench

const example = { kind: 'example', id: 'sample-1' };
const answered = async (client) => {
  for (;;) {
    await flush();
    const next = client.sent.find((x) => !x.seen && x.request.view === 'state');
    if (!next) return;
    next.seen = true;
    await next.ok();
  }
};

// A tab: the desk's store and its keeper, on a shared database.
async function tab(m, { source = { ...example }, restore, memo = { value: null } } = {}) {
  const client = manualClient();
  const desk = createStore({ client, clock: fakeClock() });
  const mine = createLibrary(m.backend(), { now: () => (clock += 1) });
  const done = desk.open(source, restore);
  await flush();
  client.sent[0].seen = true;
  await client.sent[0].ok();
  await done;
  await answered(client);
  const queue = [];
  const keeper = createKeeper({ desk, lib: mine, tab: { get: () => memo.value, set: (v) => { memo.value = v; } }, soon: (f) => queue.push(f) });
  const settle = async () => {
    for (let i = 0; i < 4; i++) { await answered(client); queue.splice(0).forEach((f) => f()); await keeper.settled(); await flush(); }
  };
  await settle();
  return { desk, keeper, mine, client, settle, memo };
}

test('keep, then every change is saved by itself; "saved" is only said of what the record holds', async () => {
  const m = memory();
  const a = await tab(m);
  assert.equal(a.keeper.state.status, 'none');
  await a.keeper.keep();
  await a.settle();
  assert.equal(a.keeper.state.status, 'saved');
  assert.equal(m.db.builds.size, 1);
  a.desk.without('Goggles');
  await a.settle();
  assert.equal(a.keeper.state.status, 'saved');
  const stored = () => [...m.db.builds.values()][0];
  assert.deepEqual(Object.keys(stored().work.gear.slots), ['Necklace', 'Weapon1']);
  assert.equal(stored().figures.dps, a.desk.doc.damage.total.value);
  await a.keeper.update({ auto: false });
  await a.settle();
  a.desk.undo();
  await a.settle();
  assert.equal(a.keeper.state.status, 'dirty');
  assert.notEqual(stored().work.gear, null);
  await a.keeper.saveNow();
  assert.equal(a.keeper.state.status, 'saved');
  assert.equal(stored().work.gear, null);
});

test('two tabs on one build: the second writes nothing over the first, and can keep a copy or replace', async () => {
  const m = memory();
  const a = await tab(m);
  await a.keeper.keep();
  await a.settle();
  const id = a.keeper.id;
  const b = await tab(m, { source: { ...example, keptId: id } });
  assert.equal(b.keeper.state.status, 'saved');
  a.desk.without('Goggles');
  await a.settle();
  b.desk.without('Weapon1');
  await b.settle();
  assert.equal(b.keeper.state.status, 'conflict');
  assert.deepEqual(Object.keys(m.db.builds.get(id).work.gear.slots), ['Necklace', 'Weapon1'], "the first tab's work stands");
  assert.match(textOf({ tag: 'div', attrs: {}, children: panel(b.keeper.state, id).flat(5).filter(Boolean) }), /Another tab saved/);
  await b.keeper.copy();
  await b.settle();
  assert.equal(b.keeper.state.status, 'saved');
  assert.notEqual(b.keeper.id, id);
  assert.equal(m.db.builds.size, 2);
  a.desk.without('Weapon1');
  await a.settle();
  assert.equal(a.keeper.state.status, 'saved');
  // replace, asked for by name
  const held = m.db.builds.get(b.keeper.id).work;
  const c = await tab(m, { source: { ...example, keptId: b.keeper.id }, restore: () => ({ work: held, versions: [], pin: 'A' }) });
  assert.equal(c.keeper.state.status, 'saved');
  b.desk.undo();
  await b.settle();
  c.desk.setConditions({ skull: 3 });
  await c.settle();
  assert.equal(c.keeper.state.status, 'conflict');
  await c.keeper.overwrite();
  assert.equal(c.keeper.state.status, 'saved');
  assert.equal(m.db.builds.get(c.keeper.id).work.conditions.skull, 3);
});

test('a fresh open of the same build never writes over the kept one; a reload finds it again', async () => {
  const m = memory();
  const a = await tab(m);
  await a.keeper.keep();
  await a.settle();
  a.desk.without('Goggles');
  await a.settle();
  const id = a.keeper.id;
  const fresh = await tab(m, { memo: a.memo });
  assert.equal(fresh.keeper.state.status, 'none');
  fresh.desk.without('Weapon1');
  await fresh.settle();
  assert.deepEqual(Object.keys(m.db.builds.get(id).work.gear.slots), ['Necklace', 'Weapon1']);
  const saved = m.db.builds.get(id).work;
  const reload = await tab(m, { memo: a.memo, restore: () => ({ work: saved, versions: [], pin: 'A' }) });
  assert.equal(reload.keeper.state.status, 'saved');
  assert.equal(reload.keeper.id, id);
});

test('deleted meanwhile: said, not brought back; a full storage is not "saved"', async () => {
  const m = memory();
  const a = await tab(m);
  await a.keeper.keep();
  await a.settle();
  m.db.full = true;
  a.desk.without('Goggles');
  await a.settle();
  assert.equal(a.keeper.state.status, 'failed');
  assert.equal(a.keeper.state.error, 'full');
  m.db.full = false;
  await a.mine.remove(a.keeper.id);
  a.desk.undo();
  await a.settle();
  assert.equal(a.keeper.state.status, 'none');
  assert.equal(a.keeper.state.error, 'gone');
  assert.equal(m.db.builds.size, 0);
});

test('open a kept build, and two of them side by side', async () => {
  const mine = lib();
  const one = await mine.add(record('One', { source: file(), work: work({ gear: gear('X') }) }));
  const two = await mine.add(record('Two', { work: work({ gear: gear('Y') }) }));
  const alone = await openKept(one.id, { lib: mine, search: '?kept=' + one.id });
  assert.equal(alone.source.keptId, one.id);
  assert.equal(alone.source.bytes.length, 4);
  assert.equal(alone.tab, '');
  const both = await openKept(one.id, { lib: mine, search: `?kept=${one.id}&with=${two.id}` });
  assert.equal(both.tab, 'compare');
  assert.equal(both.work.other.name, 'Two');
  assert.deepEqual(both.other, { kind: 'example', id: 'sample-1' });
  assert.equal(await openKept('nope', { lib: mine }), null);
});

test('figures come from the state document', () => {
  const doc = { engine_version: 'e1', damage: { total: { value: 5 } }, figures: [{ key: 'ehp_phys', value: 700 }],
    build: { level: 30, race: 'Human', classes: [{ name: 'Barbarian', levels: 20 }], engine: { name: 'two-handed' } } };
  assert.deepEqual(figuresOf(doc), { dps: 5, ehp: 700, level: 30, race: 'Human', classes: 'Barbarian 20', style: 'two-handed', engine: 'e1' });
});

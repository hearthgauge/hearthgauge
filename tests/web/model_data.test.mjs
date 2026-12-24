// How it works (/model): the pure reading of the stored files, and the views drawn from them.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { setDictionary } from '../../web/src/i18n.js';
import { walk, textOf } from '../../web/src/vdom.js';
import { num, valueText, rangeText, findParams, distinctLabels, paramBlocks, findNotCounted, safeLink } from '../../web/src/model/data.js';
import { equation, rowsTable, explain, paramTable, notCountedList } from '../../web/src/model/views.js';

const web = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'web');
const json = (p) => JSON.parse(readFileSync(join(web, p), 'utf8'));
const words = { ...json('src/i18n/en.json'), ...json('src/i18n/en.model.json') };
setDictionary(words);
const examples = json('src/model/examples.json').examples;
const effects = json('src/model/effects.json').effects;
const data = existsSync(join(web, 'data/model-formulas.json'));      // absent from the public repository
const find = (node, fn) => { const out = []; walk(node, (n) => { if (fn(n)) out.push(n); }); return out; };

const DOC = {
  groups: [{ key: 'a', label: 'Area A' }, { key: 'b', label: 'Area B' }],
  rows: [{ k: 'a.one', g: 'a', label: 'Sneak die', means: 'Average of a die.', v: 3.5, ev: 'M' },
    { k: 'b.two', g: 'b', label: 'Cast time', means: 'Seconds for a spell, sneak or not.', v: 1, range: [0.75, 2], unit: 's', ev: 'D', src: [{ title: 'bad', url: 'javascript:alert(1)' }] }],
};

test('values are written as words', () => {
  assert.equal(num(1217.4), '1,217');
  assert.equal(num(-743.2), '−743.2');
  assert.equal(valueText([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]).split(', ')[9], 'R10 10');
  assert.equal(valueText({ x: 1.5, y: 'no' }), 'x: 1.5; y: no');
  assert.equal(rangeText([0.75, 2]), '0.75 to 2');
  assert.equal(rangeText(['no', 'yes']), 'no or yes');
  assert.equal(safeLink('javascript:alert(1)'), null);
});

test('a parameter is found by its name first, then by its meaning', () => {
  assert.deepEqual(findParams(DOC.rows, 'sneak').map((r) => r.k), ['a.one', 'b.two']);
  assert.deepEqual(findParams(DOC.rows, 'CAST spell').map((r) => r.k), ['b.two']);
  assert.deepEqual(findParams(DOC.rows, '  '), []);
});

test('the parameters that move a sample build come first, and the area order keeps the areas', () => {
  const fx = { 'b.two': { pct: 12, by: { caster: -12 } } };
  assert.deepEqual(paramBlocks(DOC, fx).blocks.map((b) => [b.key, b.rows.map((r) => r.k)]), [['moves', ['b.two']], ['a', ['a.one']]]);
  assert.deepEqual(paramBlocks(DOC, fx, { order: 'area' }).blocks.map((b) => b.key), ['a', 'b']);
  assert.equal(paramBlocks(DOC, fx, { group: 'a' }).count, 1);
});

test('an open row shows meaning, source and effect, and follows only https links', () => {
  const node = paramTable(DOC, { 'b.two': { pct: 12, by: { caster: -12 } } }, { open: new Set(['b.two']), order: 'moves' }, { caster: 'sorcerer' });
  assert.match(textOf(node), /sorcerer −12 %/);
  assert.equal(find(node, (n) => n.tag === 'a').length, 0);
  assert.equal(find(node, (n) => n.attrs['aria-expanded'] === 'true').length, 1);
});

test('what is not counted is searched by effect or by item, the most carried first', () => {
  const doc = { reasons: { w: 'Words only.' }, rows: [{ kind: 'enchantment', name: 'Returning', why: 'w', n: 2, ex: ['Alchemical Dart'] }, { kind: 'augment', name: 'Aspect of Air', why: 'w', n: 9 }] };
  assert.deepEqual(findNotCounted(doc).map((r) => r.name), ['Aspect of Air', 'Returning']);
  assert.deepEqual(findNotCounted(doc, { q: 'dart' }).map((r) => r.name), ['Returning']);
  assert.match(textOf(notCountedList(doc, findNotCounted(doc), 1)), /Show 1 more/);
});

test('each sample walk adds up to its Estimated DPS', () => {
  assert.deepEqual(examples.map((e) => e.key), ['two-hander', 'caster', 'monk']);
  for (const ex of examples) {
    const sum = (list) => list.reduce((a, b) => a + b, 0);
    assert.ok(Math.abs(sum(Object.values(ex.terms)) - ex.dps.value) < 1, ex.key);
    assert.ok(Math.abs(sum(ex.rows.map((r) => r.value)) - ex.dps.value) < ex.dps.value * 0.001, ex.key);
    const text = textOf(equation(ex));
    assert.ok(text.includes(num(Number(ex.dps.value.toPrecision(3)), 0)) && !/model\./.test(text), ex.key);
    assert.ok(!/model\./.test(textOf(rowsTable(ex))), ex.key);
  }
});

test('every letter linked to a statistic has its lines, and the explanation says them', () => {
  for (const ex of examples) {
    for (const f of ex.formulas) for (const stat of Object.values(f.stats || {})) assert.ok(ex.stats[stat], `${ex.key} ${stat}`);
    for (const byName of Object.values(ex.other)) for (const stat of Object.values(byName)) assert.ok(ex.stats[stat], `${ex.key} ${stat}`);
  }
  const ex = examples[0];
  const node = explain({ formula: { key: 'weapon_hit', title: 'Swing' }, name: 'power', label: 'Melee Power', from: '', value: 162, example: 'x', stat: ex.stats.melee_power, params: [] });
  assert.match(textOf(node), /Melee Power[\s\S]*162[\s\S]*Epic Power/);
});

test('the stored samples match the formulas and parameters of the model', { skip: !data }, () => {
  const formulas = Object.fromEntries(json('data/model-formulas.json').formulas.map((f) => [f.key, f]));
  const params = json('data/model-params.json');
  const rows = [params, ...(params.parts || []).map((p) => json('data/' + p))].flatMap((d) => d.rows);
  const keys = new Set(rows.map((r) => r.k));
  for (const k of Object.keys(effects)) assert.ok(keys.has(k), k);
  for (const ex of examples) {
    for (const f of ex.formulas) {
      const env = { ...f.values };
      for (const step of formulas[f.key].steps) {
        // our own expressions (tools/model_data.py): + - * / ** min max
        env[step.out] = Function(...Object.keys(env), 'min', 'max', `return (${step.expr});`)(...Object.values(env), Math.min, Math.max);
        assert.ok(Math.abs(env[step.out] - f.out[step.out]) <= 1e-3 * Math.max(1, Math.abs(env[step.out])), `${ex.key} ${f.key} ${step.out}: ${env[step.out]} / ${f.out[step.out]}`);
      }
    }
  }
});

test('two areas that name a setting alike are told apart, and the one that moves a sample is found first', () => {
  const doc = { groups: DOC.groups, rows: [{ k: 'a.cast', g: 'a', label: 'Time to cast', means: 'm', v: 1 }, { k: 'b.cast', g: 'b', label: 'Time to cast', means: 'm', v: 1 }] };
  const out = distinctLabels(doc);
  assert.deepEqual(out.rows.map((r) => r.label), ['Time to cast (Area A)', 'Time to cast (Area B)']);
  assert.equal(findParams(out.rows, 'time to cast', 8, { 'b.cast': { pct: 30 } })[0].k, 'b.cast');
});

test('no two parameters of the model are shown under one name', { skip: !data }, () => {
  const first = json('data/model-params.json');
  const rows = [first, ...(first.parts || []).map((p) => json('data/' + p))].flatMap((d) => d.rows);
  const labels = distinctLabels({ groups: first.groups, rows }).rows.map((r) => r.label);
  assert.deepEqual(labels.filter((l, i) => labels.indexOf(l) !== i), []);
});

test('a number that is not the number of its statistic says why', () => {
  let seen = 0;
  for (const ex of examples) {
    for (const f of ex.formulas) {
      for (const [sym, stat] of Object.entries(f.stats || {})) {
        if (Math.abs(f.values[sym] - ex.stats[stat].value) <= 1e-6) continue;
        seen += 1;
        assert.ok(f.bridge && f.bridge[sym], `${ex.key} ${f.key} ${sym}`);
        const node = explain({ formula: { key: f.key, title: 't' }, name: sym, label: sym, from: '', value: f.values[sym], example: 'x', bridge: f.bridge[sym], stat: ex.stats[stat], params: [] });
        assert.ok(textOf(node).includes(f.bridge[sym]));
      }
    }
  }
  assert.ok(seen > 0);
});

test('an area of the parameter table is closed until it is opened or searched', () => {
  const rows = (state) => find(paramTable(DOC, {}, { open: new Set(), order: 'area', ...state }), (n) => n.tag === 'tr' && n.attrs.id).map((n) => n.attrs.id);
  assert.deepEqual(rows({ areas: new Set() }), []);
  assert.deepEqual(rows({ areas: new Set(['b']) }), ['p-b.two']);
  assert.deepEqual(rows({ areas: new Set(), q: 'sneak' }), ['p-a.one', 'p-b.two']);
});

test('the sample build is named with its weapon and opens on the workbench', () => {
  for (const ex of examples) {
    const node = equation(ex);
    assert.ok(ex.weapon && textOf(node).includes(ex.weapon), ex.key);
    assert.equal(find(node, (n) => n.tag === 'a')[0].attrs.href, `/bench?example=${ex.sample}`);
  }
});

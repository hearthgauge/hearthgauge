// Lot C: the wording of the verdict, the importer and the build page (Release 0 rules): no winner word, no tool jargon
// at the top of the page, the word "legal" only under its qualifier, the word "Measured" nowhere.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { setup, en } from './helpers.mjs';
import { textOf } from '../../web/src/vdom.js';
import { adaptReport } from '../../web/src/adapter.js';
import { renderVerdict } from '../../web/src/verdict.js';
import { provenanceOf } from '../../web/src/provenance.js';
import { resetIds } from '../../web/src/evidence.js';
import { fixture, fixtureKb, ctx, FIXTURES } from './helpers.mjs';

setup();
const FORBIDDEN = /\b(best|optimal|perfect)\b|#1|tier list/i;

test('no text of the dictionary names a winner or a tier list', () => {
  for (const [k, v] of Object.entries(en)) assert.doesNotMatch(v, FORBIDDEN, k);
});

test('tool jargon is out of the page texts: no "Engine", "Model warnings", "What changed in the model", "Model note"', () => {
  const shown = Object.entries(en).filter(([k]) => !k.startsWith('report.') && !k.startsWith('permalink.'));
  for (const [k, v] of shown) assert.doesNotMatch(v, /\bengine\b|Model warnings|What changed in the model|Model note/i, k);
});

test('DPS is the workbench\'s "Estimated DPS" (owner decision of 2026-12-24, docs/bench.md); the relative index of a result and of the library is never called DPS', () => {
  assert.doesNotMatch(en['index.label'], /DPS/i);
  for (const [k, v] of Object.entries(en)) if (/DPS/.test(v) && !/^(desk|start|data)\./.test(k)) assert.match(v, /not DPS|not predict DPS|does not predict DPS/i, k);
});

test('"legal" appears only as "under the rules we check" (or in the Release 0 not-legal sentence)', () => {
  for (const [k, v] of Object.entries(en)) {
    for (const sentence of v.match(/[^.]*\blegal\b[^.]*/gi) || []) {
      assert.match(sentence, /under the rules we check|does not mean the build is legal/i, `${k}: ${sentence}`);
    }
  }
  assert.equal(en['legal.ok'], 'Legal under the rules we check');
  assert.equal(en['legal.ok.note'], 'Checked against DDO Builder rules, not tested in game.');
});

test('"Verified" qualifies a rule check only; the three badge words and the four letters are the whole evidence vocabulary; "Measured" is nowhere', () => {
  for (const [k, v] of Object.entries(en)) if (/verified/i.test(v) && !/^(badge\.verified|evidence\.|detail\.|report\.)/.test(k)) assert.match(v, /rule/i, k);
  assert.deepEqual(['verified', 'estimate', 'guess'].map((s) => en['badge.' + s]), ['Verified rule', 'Estimate', 'Rough guess']);
  assert.ok(!Object.keys(en).some((k) => /^level\.[ESA]$/.test(k)), 'the evidence kinds Simulated / Claimed are not shown any more');
  assert.ok(!Object.values(en).some((v) => /\bMeasured\b|\bSimulated\b|Claimed by the author/.test(v)));
});

test('the rendered verdict of every fixture, with and without an author, names no winner', () => {
  const data = { index: fixtureKb('index'), meta: fixtureKb('meta') };
  for (const name of FIXTURES) {
    for (const kb of [data, null]) {
      const vm = adaptReport(fixture(name));
      vm.provenance = provenanceOf(vm.build, kb);
      resetIds();
      const text = textOf(renderVerdict(vm, ctx()));
      assert.doesNotMatch(text, FORBIDDEN, name);
      assert.doesNotMatch(text, /\bahead\b/i, name);
    }
  }
});

test('the start page asks for the file and offers the library and examples; there is no link field and no group word on it', () => {
  assert.match(en['start.drop'], /\.DDOBuild file/);
  assert.ok(!Object.keys(en).some((k) => k.startsWith('importer.link')));
  assert.equal(en['report.title'], 'This is not what I see in game');
  const home = readFileSync(fileURLToPath(new URL('../../web/index.html', import.meta.url)), 'utf8');
  assert.doesNotMatch(home, /paste a link|link-form|link-row|\bgroup of builds\b/i);
});

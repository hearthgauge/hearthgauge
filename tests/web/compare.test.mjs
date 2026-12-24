import test from 'node:test';
import assert from 'node:assert/strict';
import { setup, fixture } from './helpers.mjs';
import { textOf } from '../../web/src/vdom.js';
import { adaptCompare } from '../../web/src/adapter.js';
import { compareView, renderCompare } from '../../web/src/compare.js';

setup();
const names = { a: 'Alpha', b: 'Beta' };
const view = (name, mut) => { const r = fixture(name); if (mut) mut(r); return compareView(adaptCompare(r), names, 3); };
const o = (direction, intervals_overlap, evidence = 'D') => (r) => { r.overall = { direction, intervals_overlap, evidence }; };
const k = (direction, within_tolerance, evidence = 'C') => (r) => { r.skull_solo_current = { direction, within_tolerance, evidence }; };

test('headline table: (overlap, direction) -> exact string', () => {
  const rows = [
    [true, 'a_higher', 'Same group: the estimated ranges overlap.'],
    [true, 'b_higher', 'Same group: the estimated ranges overlap.'],
    [true, 'equal', 'Same group: the estimated ranges overlap.'],
    [false, 'equal', 'Same group: the estimated ranges overlap.'],
    [false, 'a_higher', 'Build A: Alpha is in a higher group.'],
    [false, 'b_higher', 'Build B: Beta is in a higher group.'],
  ];
  for (const [ov, dir, want] of rows) assert.equal(view('compare_ahead', o(dir, ov)).headline, want, `${ov} ${dir}`);
});

test('overlap never names a winner, never shows a ratio, a percentage or a delta', () => {
  const v = view('compare_overlap');
  assert.equal(v.kind, 'overlap');
  const text = textOf(renderCompare(v)).replace(/\bsame engine\b/g, '');
  assert.doesNotMatch(text, /higher|better|ahead|winner|worse/i);
  assert.doesNotMatch(text, /%|\bx\b|\bpoints?\b|\bratio\b/i);
  assert.doesNotMatch(text.replace(/Source \d/g, '').replace(/\+\/- \d/g, ''), /\d/);   // no figure in the overlap card except the stated tolerance (fixture source names carry a digit)
});

test('skull row: within tolerance, ahead, and the letter D wording', () => {
  assert.equal(view('compare_ahead', k('a_higher', true)).skullLine, 'Reaper reach: the same within the +/- 3 skull tolerance.');
  assert.equal(view('compare_ahead', k('b_higher', false)).skullLine, 'Reaper reach: Build B: Beta is in a higher group (tolerance +/- 3 for melee).');
  assert.equal(view('compare_ahead', k('a_higher', false, 'D')).skullLine, 'Reaper reach: Build A: Alpha is in a higher group (tolerance +/- 3 for melee). Rough guess.');
  assert.equal(view('compare_ahead', (r) => { r.skull_solo_current = null; }).skullLine, null);
});

test('what changed: top 5 by delta_rank, plain direction words, no model units', () => {
  const v = view('compare_ahead');
  assert.equal(v.changes.length, 5);
  assert.deepEqual(v.changes[0], 'Source 0: lower in B');
  assert.deepEqual(v.changes[1], 'Source 1: lower in A');
  assert.deepEqual(v.changes[2], 'Source 2: same in both');
  assert.deepEqual([v.onlyA, v.onlyB], [['Only A thing'], ['Only B thing']]);
  const text = textOf(renderCompare(v));
  assert.match(text, /Only in A[\s\S]*Only A thing[\s\S]*Only in B[\s\S]*Only B thing/);
});

test('comparable false: card with the reason, never numbers', () => {
  const v = view('compare_not');
  assert.equal(v.kind, 'not_comparable');
  const text = textOf(renderCompare(v));
  assert.match(text, /These two builds cannot be compared/);
  assert.match(text, /different engines \(melee, two-handed fighting and spell caster\)/);    // 1.3: reason_key + reason_params fill the catalogue sentence; engine ids shown by their labels
  const unkeyed = view('compare_not', (r) => { delete r.reason_key; r.reason = 'raison en francais'; });
  assert.match(textOf(renderCompare(unkeyed)), /Technical note/);               // no key: collapsed, not inline
});

test('comparison schema major 2 is refused', () => {
  assert.throws(() => adaptCompare({ ...fixture('compare_ahead'), schema_version: '2.0' }), /2.0/);
});

test('apart: one build is in a higher group; no card says ahead, winner, better or best', () => {
  const v = view('compare_ahead', (r) => { o('a_higher', false)(r); k('a_higher', false)(r); });
  assert.equal(v.kind, 'higher');
  const text = textOf(renderCompare(v));
  assert.match(text, /Build A: Alpha is in a higher group\./);
  assert.match(text, /Reaper reach: Build A: Alpha is in a higher group/);
  assert.doesNotMatch(text, /\bahead\b|winner|better|\bbest\b|\bbeats?\b/i);
  assert.doesNotMatch(text, /\bDPS\b/);
});

test('what changed: delta_rank 1 is the largest change and comes first (service numbering)', () => {
  const v = view('compare_ahead');
  assert.deepEqual(v.changes.map((c) => c.split(':')[0]), ['Source 0', 'Source 1', 'Source 2', 'Source 3', 'Source 4']);
});

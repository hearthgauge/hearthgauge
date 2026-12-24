// Where a build stands among the library builds of its style (web/src/placement.js): thirds, never a position number;
// the interval widens the reading; a style with too few builds, another engine stamp or a missing figure gives no placement.
import test from 'node:test';
import assert from 'node:assert/strict';
import { placeBuild, readLevels, THIRDS } from '../../web/src/placement.js';

const ENGINE = 'aaaaaaaaaaaaaaaa';
// Nine builds at 1, 2, 3 ... 9 (each with a small own interval): the lower third is 1-3, the middle 4-6, the upper 7-9.
const nine = Array.from({ length: 9 }, (_, i) => ({ id: 'b' + (i + 1), value: i + 1, lo: i + 0.9, hi: i + 1.1 }));
const styles = (over = {}, style = {}) => ({ engine_version: ENGINE, min_count: 5, styles: { 'melee-thf': { label: 'Two-handed melee', role: 'melee', n: nine.length, placeable: true, builds: nine, ...style } }, ...over });
const at = (value, lo = value, hi = value, s = styles(), engine = ENGINE) => placeBuild(s, 'melee-thf', { value, lo, hi }, engine);

test('a build is read as one third when its whole interval sits inside it', () => {
  assert.deepEqual([at(0.5).status, at(0.5).thirds], ['placed', [0, 0]]);
  assert.deepEqual(at(2.5, 2.4, 2.6).thirds, [0, 0]);
  assert.deepEqual(at(5.5, 5.4, 5.6).thirds, [1, 1]);
  assert.deepEqual(at(8.5, 8.4, 8.6).thirds, [2, 2]);
  assert.deepEqual(at(100).thirds, [2, 2]);                       // above every library build
  assert.deepEqual(THIRDS, ['lower', 'middle', 'upper']);
});

test('an interval that crosses an edge gives two thirds, one that crosses both gives all three', () => {
  assert.deepEqual(at(3.9, 2.5, 4.5).thirds, [0, 1]);
  assert.deepEqual(at(3.5, 3.4, 3.6).thirds, [1, 1]);                              // 3 builds are below: the edge itself belongs to the next third
  assert.deepEqual(at(6.9, 5.5, 7.5).thirds, [1, 2]);
  assert.deepEqual(at(5, 1.5, 8.5).thirds, [0, 2]);
});

test('the value is always inside its own interval, even when the report gives a narrower or an inverted one', () => {
  const p = at(5.5, 6.5, 6.6);                                     // lo and hi both above the value: the interval is widened to hold it
  assert.ok(p.you.lo <= p.you.x && p.you.x <= p.you.hi);
  assert.deepEqual(p.thirds, [1, 2]);
  const q = at(5.5, undefined, undefined);                        // no interval at all: a point
  assert.equal(q.you.lo, q.you.hi);
  assert.deepEqual(q.thirds, [1, 1]);
});

test('the drawing: one tick per library build, all inside the axis, the mark and its range in order', () => {
  const p = at(5.5, 5, 6);
  assert.equal(p.points.length, 9);
  assert.deepEqual(p.points.map((b) => b.id), nine.map((b) => b.id));
  for (const x of [...p.points.map((b) => b.x), p.you.x, p.you.lo, p.you.hi]) assert.ok(x >= 4 - 1e-9 && x <= 96 + 1e-9, String(x));
  for (let i = 1; i < p.points.length; i++) assert.ok(p.points[i].x > p.points[i - 1].x);
  assert.ok(p.you.lo < p.you.x && p.you.x < p.you.hi);
  const out = at(1000, 900, 1100);                                // a build far above the library stretches the axis, it does not leave it
  assert.ok(out.you.hi <= 96 + 1e-9 && out.points[0].x >= 4 - 1e-9);
});

test('the axis is logarithmic: an index is a ratio, one huge build does not flatten the others', () => {
  const wide = styles({}, { builds: [1, 2, 4, 8, 16, 1600].map((v, i) => ({ id: 'w' + i, value: v })) });
  const p = placeBuild(wide, 'melee-thf', { value: 4 }, ENGINE);
  const xs = p.points.map((b) => b.x);
  assert.ok(xs[4] - xs[0] > 0.3 * (xs[5] - xs[0]), xs.join(' '));  // linear would put 16 at 1% of the way
});

test('the library is not mutated and an unsorted list reads the same as a sorted one', () => {
  const shuffled = [...nine].reverse();
  const before = JSON.stringify(shuffled);
  assert.deepEqual(at(5.5, 5.4, 5.6, styles({}, { builds: shuffled })).thirds, [1, 1]);
  assert.equal(JSON.stringify(shuffled), before);
});

test('too few builds: no placement, the count that was seen, the style label', () => {
  const few = styles({}, { builds: nine.slice(0, 4), n: 4 });
  const p = at(2, 2, 2, few);
  assert.deepEqual([p.status, p.n, p.label, p.thirds], ['few', 4, 'Two-handed melee', undefined]);   // two to four are drawn, never judged
  assert.equal(p.points.length, 4);
  assert.deepEqual(at(2, 2, 2, styles({}, { builds: nine.slice(0, 1), n: 1 })), { status: 'few', n: 1, label: 'Two-handed melee' });   // one is no picture
  assert.deepEqual(at(2, 2, 2, styles({}, { builds: [], n: 0 })), { status: 'few', n: 0, label: 'Two-handed melee' });
  assert.equal(at(2, 2, 2, styles({ min_count: 10 })).status, 'few');          // the threshold is the export's, not ours
  assert.equal(at(2, 2, 2, styles({ min_count: 9 })).status, 'placed');
  const unplaceable = at(2, 2, 2, styles({}, { placeable: false }));
  assert.deepEqual([unplaceable.status, unplaceable.n, unplaceable.thirds], ['few', 9, undefined]);
});

test('invalid library figures are not counted: zero, negative, text and missing values', () => {
  const dirty = [...nine.slice(0, 4), { id: 'z0', value: 0 }, { id: 'zn', value: -3 }, { id: 'zs', value: '7' }, { id: 'zu' }, null, { id: 'zN', value: NaN }];
  const d = at(2, 2, 2, styles({}, { builds: dirty }));
  assert.deepEqual([d.status, d.n, d.points.length], ['few', 4, 4]);
  const plenty = styles({}, { builds: [...nine, ...dirty.slice(4)] });
  const p = at(5.5, 5.4, 5.6, plenty);
  assert.equal(p.n, 9);
  assert.equal(p.points.length, 9);
  assert.equal(at(1, 1, 1, styles({}, { builds: 'not a list' })).status, 'few');
});

test('another engine stamp gives no placement: the library figures are of another version of the model', () => {
  const p = at(5.5, 5, 6, styles(), 'bbbbbbbbbbbbbbbb');
  assert.deepEqual([p.status, p.n, p.label], ['none', 9, 'Two-handed melee']);
  assert.equal(at(5.5, 5, 6, styles(), ENGINE).status, 'placed');
  assert.equal(at(5.5, 5, 6, styles(), undefined).status, 'placed');             // a report without a stamp is not refused here (the page always has one)
  assert.equal(at(5.5, 5, 6, styles({ engine_version: undefined }), 'bbbbbbbbbbbbbbbb').status, 'placed');
});

test('zero, negative, missing or non-numeric values give no placement and never throw', () => {
  const none = (idx, s = styles()) => placeBuild(s, 'melee-thf', idx, ENGINE).status;
  for (const idx of [{ value: 0 }, { value: -1 }, { value: NaN }, { value: Infinity }, { value: '5' }, { value: null }, {}, null, undefined]) assert.equal(none(idx), 'none', JSON.stringify(idx));
  assert.equal(placeBuild(styles(), 'no-such-style', { value: 5 }, ENGINE).status, 'none');
  assert.equal(placeBuild(styles(), 'no-such-style', { value: 5 }, ENGINE).label, '');
  assert.equal(placeBuild(null, 'melee-thf', { value: 5 }, ENGINE).status, 'none');
  assert.equal(placeBuild({}, 'melee-thf', { value: 5 }, ENGINE).status, 'none');
  assert.equal(placeBuild(styles(), undefined, { value: 5 }, ENGINE).status, 'none');
  for (const hostile of ['__proto__', 'constructor', 'toString', 'hasOwnProperty']) assert.deepEqual(placeBuild(styles(), hostile, { value: 5 }, ENGINE), { status: 'none', n: 0, label: '' }, hostile);
});

test('identical library values still give a drawable axis', () => {
  const same = styles({}, { builds: Array.from({ length: 6 }, (_, i) => ({ id: 's' + i, value: 2 })) });
  const p = placeBuild(same, 'melee-thf', { value: 2 }, ENGINE);
  assert.equal(p.status, 'placed');
  assert.ok(Number.isFinite(p.you.x) && p.points.every((b) => Number.isFinite(b.x)));
});

// ---- readLevels
const row = (level, value, driver = null, extra = {}) => ({ level, value, lo: value, hi: value, driver, masked: false, ...extra });
const rows = (values, drivers = {}) => values.map((v, i) => row(i + 1, v, drivers[i + 1] || null));

test('readLevels: the weakest and the strongest stretch, and what drives the weak one', () => {
  // levels 1-3 strong, 4-6 weak, 7-9 strong again
  const r = readLevels(rows([90, 92, 91, 40, 42, 41, 88, 90, 89], { 4: 'K2', 5: 'K2', 6: 'K1' }), 36);
  assert.deepEqual(r.weak, { from: 4, to: 6, driver: 'K2' });                      // the commonest driver of the stretch
  assert.deepEqual(r.strong.from <= 3 && r.strong.to >= 3, true);
  assert.ok(r.strong.from === 1 || r.strong.from === 7);
});

test('readLevels: a stretch stops where the line leaves the quarter of the spread nearest to the extreme', () => {
  const r = readLevels(rows([100, 100, 60, 0, 0, 60, 100]), 36);
  assert.deepEqual([r.weak.from, r.weak.to], [4, 5]);
  assert.deepEqual([r.strong.from, r.strong.to], [1, 2]);
});

test('readLevels: ties in the driver go to the first in alphabetical order, no driver gives null', () => {
  const r = readLevels(rows([100, 0, 0, 100], { 2: 'K9', 3: 'K3' }), 36);
  assert.equal(r.weak.driver, 'K3');
  assert.equal(readLevels(rows([100, 0, 0, 100]), 36).weak.driver, null);
});

test('readLevels: an even line says so, and so few known levels say nothing', () => {
  assert.deepEqual(readLevels(rows([70, 72, 75, 71, 74]), 36), { weak: null, strong: null, even: true });
  assert.deepEqual(readLevels(rows([70, 20]), 36), { weak: null, strong: null });
  assert.deepEqual(readLevels([], 36), { weak: null, strong: null });
});

test('readLevels: masked, missing, non-numeric and past-the-file levels are never read', () => {
  const list = [row(1, 90), row(2, 90), row(3, null), row(4, NaN), row(5, 10, 'K1', { masked: true }), row(6, 90), row(7, 20), row(8, 20), row(9, 0), row(10, 95)];
  const r = readLevels(list, 9);                                                  // level 10 is past the file: it cannot be the strongest
  assert.deepEqual([r.weak.from, r.weak.to], [7, 9]);
  assert.ok(r.strong.to <= 6);
  assert.deepEqual(readLevels([row(1, 90), row(2, 10, null, { masked: true }), row(3, 90), row(4, 90)], 36), { weak: null, strong: null, even: true });
});

test('readLevels: a single weak level is a stretch of one', () => {
  const r = readLevels(rows([90, 90, 20, 90, 90]), 36);
  assert.deepEqual(r.weak, { from: 3, to: 3, driver: null });
});

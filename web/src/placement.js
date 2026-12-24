// Where a build stands among the library builds of the same style. Pure: numbers in, words and positions out.
// The figures come from /kb/styles.json (tools/kb_public.py): every library build computed by the function that answers an
// upload. A reading is a third of the list, or two or three thirds when the build's own interval crosses them: never a
// position number, never "best". A style with too few builds, or figures of another engine version, gives no placement.
export const THIRDS = ['lower', 'middle', 'upper'];

// The dictionary key of a placement's words: one third, two, or too close to call.
export const thirdsKey = ([a, b]) => 'hit.third.' + (a === b ? THIRDS[a] : a === 0 && b === 2 ? 'any' : a === 0 ? 'lower_middle' : 'middle_upper');

const num = (x) => (Number.isFinite(x) ? x : null);

// styles: styles.json; style: the report's engine; index: {value, lo, hi} of the report; engineVersion: its stamp.
// Returns {status: 'placed', n, label, thirds: [from, to], points, you} or {status: 'few' | 'none', n, label}.
export function placeBuild(styles, style, index, engineVersion) {
  const s = styles && styles.styles && typeof style === 'string' && Object.hasOwn(styles.styles, style) ? styles.styles[style] : null;   // own keys only: an engine name is data
  const value = index && num(index.value);
  if (!s || value === null || !(value > 0)) return { status: 'none', n: 0, label: s ? s.label : '' };
  if (engineVersion && styles.engine_version && engineVersion !== styles.engine_version) return { status: 'none', n: s.n, label: s.label };
  const builds = (Array.isArray(s.builds) ? s.builds : []).filter((b) => b && num(b.value) !== null && b.value > 0).sort((a, b) => a.value - b.value);
  const few = s.placeable === false || builds.length < (styles.min_count || 5);
  if (few && builds.length < 2) return { status: 'few', n: builds.length, label: s.label };
  const lo = Math.min(num(index.lo) ?? value, value);
  const hi = Math.max(num(index.hi) ?? value, value);
  const share = (x) => builds.filter((b) => b.value < x).length / builds.length;
  const third = (x) => Math.min(2, Math.floor(share(x) * 3 + 1e-9));
  // The axis is logarithmic: an index is a ratio, and one build at 20 must not flatten the others.
  const min = Math.log(Math.min(builds[0].value, lo)), max = Math.log(Math.max(builds[builds.length - 1].value, hi));
  const at = (x) => (max > min ? 4 + 92 * (Math.log(x) - min) / (max - min) : 50);
  // Two to four builds are drawn, not judged: the marks can be read, a third of them cannot.
  return { status: few ? 'few' : 'placed', n: builds.length, label: s.label, ...(few ? {} : { thirds: [third(lo), third(hi)] }),
    points: builds.map((b) => ({ id: b.id, x: at(b.value) })), you: { x: at(value), lo: at(lo), hi: at(hi) } };
}

// The leveling rows of a report as one reading: weakest and strongest stretch among the levels the file covers.
// rows: [{level, value, lo, hi, driver, masked}]; upTo: the build's level (beyond it the file says nothing).
export function readLevels(rows, upTo = 36) {
  const known = rows.filter((r) => num(r.value) !== null && !r.masked && r.level <= upTo);
  if (known.length < 3) return { weak: null, strong: null };
  const best = Math.max(...known.map((r) => r.value)), worst = Math.min(...known.map((r) => r.value));
  const spread = best - worst;
  if (spread < 8) return { weak: null, strong: null, even: true };
  const run = (test, from) => {                              // the longest unbroken stretch around the extreme level that passes the test
    const i = known.indexOf(from);
    let a = i, b = i;
    while (a > 0 && test(known[a - 1])) a--;
    while (b < known.length - 1 && test(known[b + 1])) b++;
    const drivers = {};
    for (const r of known.slice(a, b + 1)) if (r.driver) drivers[r.driver] = (drivers[r.driver] || 0) + 1;
    const driver = Object.keys(drivers).sort((x, y) => drivers[y] - drivers[x] || (x < y ? -1 : 1))[0] || null;
    return { from: known[a].level, to: known[b].level, driver };
  };
  return {
    weak: run((r) => r.value <= worst + spread * 0.25, known.find((r) => r.value === worst)),
    strong: run((r) => r.value >= best - spread * 0.25, known.find((r) => r.value === best)),
  };
}

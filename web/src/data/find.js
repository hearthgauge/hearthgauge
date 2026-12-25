// Searching, filtering and sorting. Pure: rows carry `_s`, their searchable text in lower case, built once.
export const fold = (s) => String(s || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[\u2019']/g, '');
export const words = (q) => fold(q).split(/\s+/).filter(Boolean);

export function matches(haystack, terms) {
  for (const w of terms) if (!haystack.includes(w)) return false;
  return true;
}

// Rank of a name for a search: the name itself, its start, the start of a word, anywhere; -1 when a word is missing.
export function rank(name, terms, whole) {
  if (!matches(name, terms)) return -1;
  if (name === whole) return 0;
  if (name.startsWith(whole)) return 1;
  if (name.includes(' ' + whole)) return 2;
  return 3;
}

// index: {kind: [{n, s (folded name), sub}]} -> [{kind, total, rows}] in the order of the index.
export function searchAll(index, q, per = 6) {
  const terms = words(q);
  if (!terms.length) return [];
  const whole = terms.join(' ');
  const out = [];
  for (const [kind, list] of Object.entries(index)) {
    const hits = [[], [], [], []];
    let total = 0;
    for (const x of list) {
      const r = rank(x.s, terms, whole);
      if (r < 0) continue;
      total++;
      if (hits[r].length < per) hits[r].push(x);
    }
    if (total) out.push({ kind, total, best: hits.findIndex((h) => h.length), rows: hits.flat().slice(0, per) });
  }
  return out.sort((a, b) => a.best - b.best);
}

// Rows of one kind under its filters and the text. filters: [{key, prep?(value, values), test(row, value)}],
// values: {key: value}; prep reads a value once before the rows are tested.
export function filterRows(rows, filters, values, q) {
  const terms = words(q);
  const on = filters.filter((f) => values[f.key] !== undefined && values[f.key] !== '');
  if (!on.length && !terms.length) return rows.slice();
  const ready = on.map((f) => [f, f.prep ? f.prep(values[f.key], values) : values[f.key]]);
  return rows.filter((r) => {
    for (const [f, v] of ready) if (!f.test(r, v)) return false;
    return !terms.length || matches(r._s, terms);
  });
}

// sort: "key" ascending or "-key" descending. A row without the value goes last either way.
export function sortRows(rows, columns, sort) {
  const desc = sort.startsWith('-');
  const col = columns.find((c) => c.key === (desc ? sort.slice(1) : sort));
  if (!col) return rows;
  const val = col.val;
  const keyed = rows.map((r) => [val(r), r]);
  const sign = desc ? -1 : 1;
  keyed.sort((a, b) => {
    const x = a[0], y = b[0];
    const nx = x === null || x === undefined || x === '', ny = y === null || y === undefined || y === '';
    if (nx || ny) return nx === ny ? cmpName(a[1], b[1]) : nx ? 1 : -1;
    if (typeof x === 'number' && typeof y === 'number') return (x - y) * sign || cmpName(a[1], b[1]);
    return collator.compare(String(x), String(y)) * sign || cmpName(a[1], b[1]);
  });
  return keyed.map((k) => k[1]);
}
const collator = new Intl.Collator('en');
const cmpName = (a, b) => collator.compare(String(a.n), String(b.n));

// The distinct values of a field, in order, for a filter's list.
export function distinct(rows, get) {
  const set = new Set();
  for (const r of rows) for (const v of [].concat(get(r) ?? [])) if (v !== '') set.add(v);
  return [...set].sort((a, b) => (typeof a === 'number' ? a - b : String(a).localeCompare(String(b), 'en')));
}

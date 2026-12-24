// Pure reading of the stored files of the How it works page: words for values, search, order. No DOM, so the tests run it.
export const MINUS = '−';
export const EVIDENCE = { E: 'exact', M: 'modeled', C: 'estimate', D: 'rough' };

export function num(v, max = 2) {
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  const digits = Math.abs(n) >= 1000 ? 0 : Math.abs(n) >= 100 ? Math.min(max, 1) : Math.abs(n) >= 1 || n === 0 ? max : 4;
  const s = Math.abs(n).toLocaleString('en-US', { maximumFractionDigits: digits });
  return (n < 0 && /[1-9]/.test(s) ? MINUS : '') + s;
}

export const sig3 = (v) => (v ? Number(Number(v).toPrecision(3)) : 0);

// A parameter's value as words: a number, a list (one per skull), or a small table.
export function valueText(v) {
  if (Array.isArray(v)) {
    if (v.length === 10 && v.every((x) => typeof x === 'number')) return v.map((x, i) => `R${i + 1} ${num(x)}`).join(', ');
    return v.map(valueText).join(', ');
  }
  if (v && typeof v === 'object') return Object.entries(v).map(([k, x]) => `${k}: ${valueText(x)}`).join('; ');
  return typeof v === 'number' ? num(v, 3) : String(v);
}

// The two ends of a range of numbers; two settings written in words are alternatives.
export const rangeText = (r) => (Array.isArray(r) && r.length === 2 ? `${valueText(r[0])} ${r.some((x) => typeof x === 'string') ? 'or' : 'to'} ${valueText(r[1])}` : '');

const fold = (s) => String(s).toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g, '');
export const words = (q) => fold(q).split(/\s+/).filter(Boolean);
export const matches = (text, terms) => { const t = fold(text); return terms.every((w) => t.includes(w)); };

// Two areas may name a setting alike: each then carries its area in its label (name keeps the bare one).
export function distinctLabels(doc) {
  const seen = new Map();
  for (const r of doc.rows) seen.set(r.label, (seen.get(r.label) || 0) + 1);
  const area = Object.fromEntries(doc.groups.map((g) => [g.key, g.label]));
  return { ...doc, rows: doc.rows.map((r) => (seen.get(r.label) > 1 ? { ...r, name: r.label, label: `${r.label} (${area[r.g] || r.g})` } : r)) };
}

// Parameters found by a search: those whose name holds every word come first, then those whose meaning or key does;
// inside each, those that move a sample build most come first.
export function findParams(rows, q, limit = Infinity, effects = {}) {
  const terms = words(q);
  if (!terms.length) return [];
  const inName = [], elsewhere = [];
  for (const r of rows) {
    if (matches(r.name || r.label, terms)) inName.push(r);
    else if (matches(`${r.label} ${r.means} ${r.k.replace(/[._]/g, ' ')} ${r.k}`, terms)) elsewhere.push(r);
  }
  const pct = (r) => (effects[r.k] ? effects[r.k].pct : 0);
  const byEffect = (a, b) => pct(b) - pct(a);
  return [...inName.sort(byEffect), ...elsewhere.sort(byEffect)].slice(0, limit);
}

// The blocks of the parameter table. order 'moves': the parameters that move a sample build first, in one block, then each area;
// order 'area': each area, those that move most first inside it.
export function paramBlocks(doc, effects, { q = '', group = '', order = 'moves' } = {}) {
  const terms = words(q);
  const pct = (r) => (effects[r.k] ? effects[r.k].pct : 0);
  const rows = doc.rows.filter((r) => (!group || r.g === group) && (!terms.length || matches(`${r.label} ${r.means} ${r.k.replace(/[._]/g, ' ')} ${r.k}`, terms)));
  const byEffect = (a, b) => pct(b) - pct(a);
  const out = [];
  let rest = rows;
  if (order === 'moves') {
    const top = rows.filter((r) => pct(r) > 0).sort(byEffect);
    if (top.length) out.push({ key: 'moves', label: '', rows: top });
    rest = rows.filter((r) => !(pct(r) > 0));
  }
  for (const g of doc.groups) {
    const mine = rest.filter((r) => r.g === g.key).sort(byEffect);
    if (mine.length) out.push({ key: g.key, label: g.label, rows: mine });
  }
  return { blocks: out, count: rows.length, total: doc.rows.length };
}

// What the model does not count, searched by effect or by one of the items named beside it.
export function findNotCounted(doc, { q = '', kind = '', why = '' } = {}) {
  const terms = words(q);
  return doc.rows.filter((r) => (!kind || r.kind === kind) && (!why || r.why === why) && (!terms.length || matches(`${r.name} ${(r.ex || []).join(' ')}`, terms)))
    .sort((a, b) => (b.n - a.n) || a.name.localeCompare(b.name));
}

export function findFixes(doc, q = '') {
  const terms = words(q);
  return doc.rows.filter((r) => !terms.length || matches(`${r.subject} ${r.change} ${r.basis}`, terms));
}

export const safeLink = (url) => (/^https:\/\//i.test(String(url)) ? String(url) : null);

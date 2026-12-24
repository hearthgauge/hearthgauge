// The search among catalogue rows, and what an item would bring. Pure.
import { NOTHING_HIDDEN, namesOf } from './model.js';
import { itemThing, owns } from './gear.js';

const low = (s) => String(s || '').toLowerCase();

const hayOf = new WeakMap();
function hay(row, labels) {
  let s = hayOf.get(row);
  if (!s) { s = low([row.n, ...(row.e || []), ...(row.t || []), ...Object.keys(row.f || {}).map((k) => labels[k] || k)].join(' | ')); hayOf.set(row, s); }
  return s;
}

// f: {q, min, max, type, stat, set, raid: ''|'raid'|'noraid', pack}
export function search(rows, f, labels, own = NOTHING_HIDDEN) {
  const words = low(f.q).split(/\s+/).filter(Boolean);
  const names = namesOf(own.list);
  const set = low(f.set);
  const out = rows.filter((r) => {
    const l = r.l || 0, o = r.o || {};
    if (l > f.max || l < f.min) return false;
    if (f.type && ((r.w && r.w.t) || (r.a && r.a.t)) !== f.type) return false;
    if (f.stat && !(r.f && r.f[f.stat])) return false;
    if (set && !(r.t || []).some((t) => low(t).includes(set))) return false;
    if ((f.raid === 'raid' && !o.r) || (f.raid === 'noraid' && o.r) || (f.pack && o.p !== f.pack)) return false;
    if (!owns(own, itemThing(r), names)) return false;
    const h = words.length ? hay(r, labels) : '';
    return words.every((w) => h.includes(w));
  });
  const named = (r) => (words.length && words.every((w) => low(r.n).includes(w)) ? 1 : 0);
  return out.sort((a, b) => (f.stat ? b.f[f.stat] - a.f[f.stat] : named(b) - named(a)) || (b.l || 0) - (a.l || 0) || a.n.localeCompare(b.n));
}

// What an item gives against what is worn: 'new' (nothing worn gives it), 'more' (above the largest single bonus worn
// elsewhere and above what this slot gives now), 'less' (this slot gives as much or more now), '' (not more than worn
// elsewhere, or not a figure of this sheet). have: the largest worn elsewhere; here: what this slot gives now.
export function gains(row, doc, slot, labels) {
  const order = { new: 0, more: 1, less: 2, '': 3 };
  return Object.entries(row.f || {}).map(([key, amount]) => {
    const stat = doc.stats[key.replace(':', '.')];
    let kind = '', have = 0, here = 0;
    if (stat) {
      const worn = stat.rows.filter((r) => r.state === 'counted' && ['item', 'augment', 'filigree', 'set'].includes(r.kind));
      const others = worn.filter((r) => r.slot !== slot);
      have = Math.max(0, ...others.map((r) => r.points));
      here = worn.filter((r) => r.slot === slot).reduce((n, r) => n + r.points, 0);
      if (here && amount <= here) kind = 'less';
      else if (!others.length && !here) kind = 'new';
      else kind = amount > 1 && amount > have ? 'more' : '';
    }
    return { key, label: labels[key] || key, amount, have, here, kind };
  }).sort((a, b) => order[a.kind] - order[b.kind]);
}
// The lines of an item, those that speak of a figure the build lacks first.
export function forward(lines, chips) {
  const want = chips.filter((c) => c.kind === 'new' || c.kind === 'more').map((c) => low(c.label));
  const score = (l) => (want.some((w) => low(l.text).includes(w)) ? 0 : 1);
  return lines.map((text, i) => ({ text, i })).sort((a, b) => score(a) - score(b) || a.i - b.i);
}

// What differs between two builds: figures from the two state documents, character from the two characters of view
// "character", names of tree elements from the tree files. Pure; the first build is `a`, the second `b`.
import { t } from '../../i18n.js';
import { SLOT_ORDER, slotLabel } from '../ui.js';
import * as fmt from '../format.js';
import { activeSets, augmentNames, classSplit, elementName, filigreeName } from '../text/index.js';

const ABILITIES = ['str', 'dex', 'con', 'int', 'wis', 'cha'];
const DASH = '-';

const union = (a, b) => [...new Set([...a, ...b])];
// what one list has and the other not, each occurrence counted
export function only(a, b) {
  const left = [...b];
  return a.filter((x) => { const i = left.indexOf(x); if (i < 0) return true; left.splice(i, 1); return false; });
}
const row = (what, a, b) => ({ what, a: a === undefined || a === null || a === '' ? DASH : String(a), b: b === undefined || b === null || b === '' ? DASH : String(b) });

// The difference is taken between the two values as written, so that the three of a row add up.
const written = (v, digits = 2) => Number((Number(v) || 0).toFixed(digits));

function figureRows(a, b) {
  const of = (doc) => new Map((doc.figures || []).map((f) => [f.key, f]));
  const fa = of(a), fb = of(b);
  const text = (f, doc) => {
    if (!f) return t('desk.cp.unused');
    if (f.key !== 'dps') return fmt.value(f.value, f.unit === '%' ? '%' : '');
    const d = doc.damage.total;
    return fmt.dps(d.value) + (fmt.range(d.lo, d.hi) ? ` (${fmt.range(d.lo, d.hi)})` : '');
  };
  const out = union(fa.keys(), fb.keys()).map((key) => {
    const x = fa.get(key), y = fb.get(key), f = x || y;
    const diff = !x || !y ? null : key === 'dps' ? fmt.change(b.damage.total.value, a.damage.total.value, { kind: 'dps' })
      : fmt.change(written(y.value), written(x.value), { unit: f.unit === '%' ? '%' : '' });
    return { what: f.label, a: text(x, a), b: text(y, b), diff: diff ? diff.text : DASH, dir: diff ? diff.dir : 'same', evidence: (y || x).evidence };
  });
  for (const key of ABILITIES) {
    const x = (a.stats || {})[key], y = (b.stats || {})[key];
    if (!x || !y) continue;
    const diff = fmt.change(written(y.value), written(x.value));
    out.push({ what: x.label, a: fmt.short(x.value), b: fmt.short(y.value), diff: diff.text, dir: diff.dir, evidence: y.evidence });
  }
  return out;
}

// rows by the name the player reads: two rows of one name are added together
function damageRows(a, b) {
  const sum = (doc) => {
    const out = new Map();
    for (const r of doc.damage.rows) out.set(r.name, (out.get(r.name) || 0) + r.value);
    return out;
  };
  const x = sum(a), y = sum(b);
  return union(x.keys(), y.keys()).map((name) => {
    // written as the Damage tab writes a DPS
    const va = fmt.sig3(x.get(name)), vb = fmt.sig3(y.get(name));
    const both = x.has(name) && y.has(name);
    const d = fmt.change(vb, va, { kind: 'dps' });
    // a source one build does not use has no percentage: nothing to take it of
    const diff = d.dir === 'same' ? d.text : fmt.signed(vb - va) + (both && d.pct !== null ? ` (${fmt.signed(d.pct, 1)} %)` : '');
    const cell = (of, v) => (of.has(name) ? fmt.dps(v) : t('desk.cp.unused'));
    return { what: name, a: cell(x, va), b: cell(y, vb), diff, dir: d.dir, size: Math.max(Math.abs(va), Math.abs(vb)) };
  }).sort((p, q) => q.size - p.size);
}

const augmented = (s) => (s ? s.item + (augmentNames(s).length ? ` (${augmentNames(s).join(', ')})` : '') : DASH);
function gearRows(a, b) {
  const x = a.gear.value.slots, y = b.gear.value.slots;
  const order = (s) => { const i = SLOT_ORDER.indexOf(s); return i < 0 ? SLOT_ORDER.length : i; };
  return union(Object.keys(x), Object.keys(y)).sort((p, q) => order(p) - order(q))
    .map((slot) => ({ what: slotLabel(slot), a: augmented(x[slot]), b: augmented(y[slot]) })).filter((r) => r.a !== r.b);
}
function setRows(a, b) {
  const of = (doc) => new Map(activeSets(doc).map((s) => [s.name, `${t('desk.cp.pieces', { n: s.pieces })}: ${s.tiers.join('; ')}`]));
  const x = of(a), y = of(b);
  return union(x.keys(), y.keys()).map((name) => row(name, x.get(name), y.get(name))).filter((r) => r.a !== r.b);
}
function filigrees(a, b) {
  const of = (doc) => [...(doc.gear.value.weapon_filigrees || []), ...(doc.gear.value.artifact_filigrees || [])].map(filigreeName);
  return { a: only(of(a), of(b)), b: only(of(b), of(a)) };
}

function basics(a, b) {
  const split = (c) => classSplit(c);
  const rows = [row(t('desk.cp.race'), a.race, b.race), row(t('desk.cp.alignment'), a.alignment, b.alignment), row(t('desk.cp.classes'), split(a), split(b)),
    row(t('desk.cp.level'), a.level, b.level), row(t('desk.cp.points'), a.points, b.points)];
  for (const group of ['class', 'race', 'epic', 'iconic']) {
    const x = (a.past_lives || {})[group] || {}, y = (b.past_lives || {})[group] || {};
    for (const name of union(Object.keys(x), Object.keys(y))) rows.push(row(t('desk.cp.life.' + group, { name }), x[name] || 0, y[name] || 0));
  }
  const ranks = (c, name) => ((c.skills || {})[name] || []).reduce((n, v) => n + (v || 0), 0);
  for (const name of union(Object.keys(a.skills || {}), Object.keys(b.skills || {}))) rows.push(row(t('desk.cp.skill', { name }), fmt.short(ranks(a, name), 1), fmt.short(ranks(b, name), 1)));
  return rows.filter((r) => r.a !== r.b);
}

const feats = (c) => [...(c.feats || []).map((f) => f.name), ...(c.unlocks || [])];

function trees(a, b, names) {
  const entries = (c) => ['enhancements', 'destinies', 'reaper'].flatMap((list) => (c[list] || []).filter((e) => e.ranks > 0));
  const x = entries(a), y = entries(b);
  return union(x.map((e) => e.tree), y.map((e) => e.tree)).map((tree) => {
    const of = (l) => new Map(l.filter((e) => e.tree === tree).map((e) => [e.id, e]));
    const p = of(x), q = of(y);
    const total = (m) => [...m.values()].reduce((n, e) => n + e.ranks, 0);
    const rows = union(p.keys(), q.keys()).flatMap((id) => {
      const u = p.get(id), v = q.get(id);
      if (u && v && u.ranks === v.ranks && u.pick === v.pick) return [];
      const said = (e) => (e ? t('desk.cp.rank', { n: e.ranks }) + (e.pick ? ` (${e.pick})` : '') : DASH);
      return [{ what: elementName(names, { tree, id }), a: said(u), b: said(v) }];
    });
    return { tree, a: total(p), b: total(q), rows };
  }).filter((x2) => x2.rows.length);
}

/**
 * {figures, damage, gear, sets, filigrees, character, feats, trees}. a, b: {doc, character}; a character that could not
 * be read is null, and character, feats and trees are then null.
 */
export function compareBuilds(a, b, names = {}) {
  const known = a.character && b.character;
  return {
    figures: figureRows(a.doc, b.doc), damage: damageRows(a.doc, b.doc), gear: gearRows(a.doc, b.doc), sets: setRows(a.doc, b.doc), filigrees: filigrees(a.doc, b.doc),
    character: known ? basics(a.character, b.character) : null,
    feats: known ? { a: only(feats(a.character), feats(b.character)), b: only(feats(b.character), feats(a.character)) } : null,
    trees: known ? trees(a.character, b.character, names) : null,
  };
}

// What differs between the character as opened and the one on screen, counted for the head, the fold bar and the share dialog. Pure.
import { t } from '../../i18n.js';
import { canonGear, stable } from '../address.js';

const union = (a, b) => new Set([...Object.keys(a || {}), ...Object.keys(b || {})]);
const byKey = (a, b, same) => [...union(a, b)].filter((k) => !same((a || {})[k], (b || {})[k])).length;
const num = (x, y) => (x || 0) === (y || 0);
const ranks = (x) => { const out = [...(x || [])]; while (out.length && !out[out.length - 1]) out.pop(); return out.join(); };
const feats = (c) => Object.fromEntries((c.feats || []).map((f) => [f.level + '|' + f.slot, f.name]));
const unlocks = (c) => Object.fromEntries((c.unlocks || []).map((n) => [n, true]));
const bought = (c) => Object.fromEntries(['enhancements', 'destinies', 'reaper'].flatMap((list) => (c[list] || []).map((e) => [list + '|' + e.tree + '|' + e.id, [e.pick, e.ranks]])));
const lives = (c) => Object.fromEntries(Object.entries(c.past_lives || {}).flatMap(([group, names]) => Object.entries(names).map(([name, n]) => [group + '|' + name, n])));

// The heroic levels of both, without those that a change of level alone cuts, or fills with the last class: looking at another level
// is one change.
function heroic(base, value) {
  const a = base.classes || [], b = value.classes || [];
  const last = [...a].reverse().find(Boolean);
  const was = [], now = [];
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    if ((i >= value.level && b[i] === undefined) || (i >= base.level && a[i] === undefined && b[i] === last)) continue;
    was.push(a[i]);
    now.push(b[i]);
  }
  return [was, now];
}

/** The number of things changed: one for a field, a class level, a score, a feat slot, a tree entry... */
export function countChanges(base, value) {
  if (!base || !value) return 0;
  let n = ['name', 'race', 'alignment', 'level', 'points'].filter((k) => base[k] !== value[k]).length;
  const [a, b] = heroic(base, value);
  n += a.filter((name, i) => name !== b[i]).length;
  n += byKey(base.scores, value.scores, num) + byKey(base.tomes, value.tomes, num);
  n += byKey(base.raises, value.raises, (x, y) => x === y);
  n += byKey(lives(base), lives(value), num);
  n += byKey(base.skills, value.skills, (x, y) => ranks(x) === ranks(y));
  n += byKey(feats(base), feats(value), (x, y) => x === y) + byKey(unlocks(base), unlocks(value), (x, y) => x === y);
  n += byKey(bought(base), bought(value), (x, y) => stable(x) === stable(y));
  return n;
}

const none = (v) => (v === undefined || v === null || v === '' ? '-' : v);
const classList = (list) => {
  const n = new Map();
  for (const c of list || []) if (c) n.set(c, (n.get(c) || 0) + 1);
  return [...n].map(([name, levels]) => name + ' ' + levels).sort().join(', ');
};

/** One sentence per change, for the share dialog and the forum text. */
export function changeLines(base, value) {
  if (!base || !value) return [];
  const out = [];
  const line = (key, from, to, what) => out.push(t('desk.ch.line.' + key, { from: none(from), to: none(to), what }));
  for (const k of ['name', 'race', 'alignment', 'level', 'points']) if (base[k] !== value[k]) line(k, base[k], value[k]);
  const [before, after] = heroic(base, value);
  const was = classList(before), now = classList(after);
  if (was !== now) line('classes', was, now);
  else if (before.join() !== after.join()) line('order');
  const numbers = (key, a, b) => { for (const k of union(a, b)) if (!num((a || {})[k], (b || {})[k])) line(key, (a || {})[k] || 0, (b || {})[k] || 0, k.split('|').pop().replace(/_/g, ' ')); };
  numbers('score', base.scores, value.scores);
  numbers('tome', base.tomes, value.tomes);
  for (const k of union(base.raises, value.raises)) if ((base.raises || {})[k] !== (value.raises || {})[k]) line('raise', (base.raises || {})[k], (value.raises || {})[k], k);
  numbers('life', lives(base), lives(value));
  const skills = [...union(base.skills, value.skills)].filter((k) => ranks((base.skills || {})[k]) !== ranks((value.skills || {})[k]));
  if (skills.length) line('skills', '', '', skills.sort().join(', '));
  // a feat moved to another slot is neither added nor removed
  const names = (c) => [...(c.feats || []).map((f) => f.name), ...(c.unlocks || [])];
  const missing = (a, b) => { const left = [...b]; return a.filter((n) => { const i = left.indexOf(n); if (i < 0) return true; left.splice(i, 1); return false; }); };
  const added = missing(names(value), names(base)), removed = missing(names(base), names(value));
  if (added.length) line('feats.added', '', '', added.join(', '));
  if (removed.length) line('feats.removed', '', '', removed.join(', '));
  for (const list of ['enhancements', 'destinies', 'reaper']) {
    const of = (c, tree) => (c[list] || []).filter((e) => e.tree === tree);
    for (const tree of new Set([...(base[list] || []), ...(value[list] || [])].map((e) => e.tree))) {
      const a = of(base, tree), b = of(value, tree);
      const sum = (l) => l.reduce((n, e) => n + e.ranks, 0), set = (l) => stable(l.map((e) => stable([e.id, e.pick, e.ranks])).sort());
      if (set(a) !== set(b)) line(sum(a) === sum(b) ? 'tree.same' : 'tree', sum(a), sum(b), tree);
    }
  }
  return out;
}

export const words = (n) => t(n === 1 ? 'desk.ch.change.one' : 'desk.ch.change.n', { n });

/** "2 gear changes": the slots and filigree rows that differ from the gear as opened; '' when none does. */
export function gearSaid(store) {
  if (!store.work.gear || !store.baseGear) return '';
  const a = canonGear(store.baseGear), b = canonGear(store.work.gear);
  const n = [...union(a.slots, b.slots)].filter((k) => stable(a.slots[k] || null) !== stable(b.slots[k] || null)).length
    + ['weapon_filigrees', 'artifact_filigrees'].filter((k) => stable(a[k] || []) !== stable(b[k] || [])).length;
  return n ? t(n === 1 ? 'desk.ch.gear.one' : 'desk.ch.gear.n', { n }) : '';
}

const asked = new WeakMap();      // store -> the build whose base was asked for
/** "3 character changes", or '' when the character is as opened. Asks for the character as opened when it is not known yet. */
export function changesSaid(store, refresh = () => {}) {
  const value = store.work.character;
  if (!value) return '';
  const base = store.characterBase;
  if (base) { const n = countChanges(base, value); return n ? words(n) : ''; }
  // the character as opened is that of one build of the file
  const source = store.source, pick = JSON.stringify(store.work.pick || null);
  const was = asked.get(store);
  if (!was || was.source !== source || was.pick !== pick) {
    const mine = { source, pick };
    asked.set(store, mine);
    const still = () => store.source === source && JSON.stringify(store.work.pick || null) === pick;
    Promise.resolve(store.query('character', { character: undefined })).then((d) => { if (still()) { store.setCharacterBase(d.value); refresh(); } },
      () => { if (asked.get(store) === mine) asked.delete(store); });
  }
  return t('desk.ch.change.some');
}

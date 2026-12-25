// The rules of the crafting planner: which choices fit a slot, what the finished item does, and what all the planned
// items cost together. Pure (no DOM). `sys` is one web/data/craft-<key>.json (tools/crafting_data.py writes them).
// A system marked `noing`, and a base or a choice marked `u`, have ingredients that no source of ours states.
//
// An item of a plan: {sys, base, level, haveBase, picks: {slot index: option id}}.
import { fold, matches, words } from '../data/find.js';

export const SYSTEMS = Object.freeze([
  'essence', 'green-steel', 'legendary-green-steel', 'alchemical', 'thunder-forged', 'slave-lords', 'dinosaur-bone',
  'viktranium', 'nearly-complete', 'nearly-finished', 'incredible-potential', 'cauldron-of-cadence', 'lost-purpose',
]);
export const MAX_LEVEL = 36;
export const MAX_ITEMS = 60;   // of one plan: what is kept and read back

const isEssence = (sys) => !!sys.levels;
const idOf = (o) => String(o.i ?? o.n);
export const optionId = idOf;

const byId = new WeakMap();
function index(sys) {
  let m = byId.get(sys);
  if (!m) {
    m = { bases: new Map(sys.bases.map((b, n) => [idOf(b), n])), opts: new Map(sys.opts.map((o) => [idOf(o), o])) };
    byId.set(sys, m);
  }
  return m;
}

export const baseOf = (sys, item) => sys.bases[index(sys).bases.get(String(item.base))] || null;
export const picked = (sys, item, slot) => index(sys).opts.get(String(item.picks?.[slot])) || null;
export const levelOf = (item) => Math.min(MAX_LEVEL, Math.max(1, Math.trunc(Number(item.level)) || MAX_LEVEL));

export function newItem(sys, key, base) {
  const b = base ?? sys.bases[0];
  return { sys: key, base: idOf(b), level: isEssence(sys) ? MAX_LEVEL : b.l || 1, haveBase: false, picks: {} };
}

function fitsWith(sys, item, base, slot, o) {
  if (!base || !base.s.includes(slot) || !o.s.includes(slot)) return false;
  if (isEssence(sys)) {
    const from = o.on[slot]?.[index(sys).bases.get(String(item.base))];
    // one item does not take the same effect twice
    return from !== undefined && from <= levelOf(item)
      && !Object.entries(item.picks || {}).some(([s, id]) => Number(s) !== slot && id === idOf(o));
  }
  if (o.b !== undefined && !sys.sets[o.b].includes(index(sys).bases.get(String(item.base)))) return false;
  // `r`: slots that must be filled first; `same`: one of those slots has its element
  if ((o.r || []).some((s) => !picked(sys, item, s))) return false;
  return !o.same?.length || o.same.some((s) => picked(sys, item, s)?.el === o.el);
}

// The choices of one slot of one item: only what fits it, with what is in the other slots.
export function choices(sys, item, slot) {
  const base = baseOf(sys, item);
  return sys.opts.filter((o) => fitsWith(sys, item, base, slot, o));
}

// The item without the picks that no longer fit (a changed level, or an earlier slot).
export function clean(sys, item) {
  const base = baseOf(sys, item);
  const out = { ...item, picks: {} };
  for (const slot of base?.s || []) {
    const o = picked(sys, item, slot);
    if (o && fitsWith(sys, out, base, slot, o)) out.picks[slot] = idOf(o);
  }
  return out;
}

// What one choice does, as lines. Essence values are read at the item's level.
export function effectLines(sys, o, level = MAX_LEVEL) {
  if (o.v) {
    return o.v.map(([name, bonus, values]) => {
      const x = values[level - 1];
      const value = x === undefined || x === null ? '' : ` ${String(x).startsWith('-') ? '' : '+'}${x}`;
      return `${name}${value}${bonus && bonus !== 'Generic' ? ` (${bonus})` : ''}`;
    });
  }
  return (o.e || []).map((i) => sys.fx[i]).filter(Boolean);
}

// Every word of the query must be in the choice's name or effects.
export function search(sys, list, query, level) {
  const terms = words(query);
  if (!terms.length) return list;
  return list.filter((o) => matches(fold([o.n, ...effectLines(sys, o, level)].join(' ')), terms));
}

// Legendary Green Steel weapons: the elements of tiers 1 and 2 together with the two of tier 3 give one more effect.
function combo(sys, item) {
  if (!sys.combos) return [];
  const [a, b, c, d] = sys.comboslots.map((s) => picked(sys, item, s)?.f?.[0]);
  if (!a || !b || !c || !d) return [];
  const [low, high] = [[a, b].sort().join('/'), [c, d].sort().join('/')];
  return sys.combos.filter((x) => x.a.join('/') === low && x.b.join('/') === high).flatMap((x) => x.e.map((i) => sys.fx[i]));
}

// The finished item: its level (0 when no source states it) and its effects.
export function finished(sys, item) {
  const base = baseOf(sys, item);
  if (!base) return null;
  const chosen = base.s.map((s) => picked(sys, item, s)).filter(Boolean);
  const level = isEssence(sys) ? levelOf(item) : Math.max(base.l || 0, ...chosen.map((o) => o.l || 0));
  const effects = chosen.flatMap((o) => effectLines(sys, o, level)).concat(combo(sys, item));
  return { name: base.n, level, effects: isEssence(sys) ? effects : [...new Set(effects)] };
}

// The ingredients of one item, not yet broken down: [[ingredient index, quantity]].
export function itemCost(sys, item) {
  const base = baseOf(sys, item);
  if (!base) return [];
  const out = item.haveBase ? [] : [...(base.c || [])];
  for (const slot of base.s) out.push(...(picked(sys, item, slot)?.c || []));
  return out;
}

// True when part of what this item costs is stated by none of our sources, so the totals leave it out.
export function unknownCost(sys, item) {
  const base = baseOf(sys, item);
  if (!base) return false;
  const chosen = base.s.map((s) => picked(sys, item, s)).filter(Boolean);
  if (sys.noing) return chosen.length > 0;
  return (!!base.u && !item.haveBase) || chosen.some((o) => o.u);
}

export const anyUnknown = (systems, items) => items.some((i) => systems[i.sys] && unknownCost(systems[i.sys], i));

const byName = (a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);

// Everything to gather and to make for all the items, summed by name across the systems: [name, quantity, at least].
// The third value is true where the source names the ingredient without a number (counted once per part that takes it).
// What is ticked as owned is left out, and so is what would only serve to make it.
export function totals(systems, items, owned = new Set()) {
  const gather = new Map();
  const make = new Map();
  const least = new Set();
  const add = (map, name, n) => map.set(name, (map.get(name) || 0) + n);
  const walk = (sys, i, n, depth) => {
    const [name, parts] = sys.ing[i];
    if (owned.has(name)) return;
    if (sys.least?.includes(i)) least.add(name);
    if (!parts || depth > 6) return add(gather, name, n);
    add(make, name, n);
    for (const [j, q] of parts) walk(sys, j, q * n, depth + 1);
  };
  for (const item of items) {
    const sys = systems[item.sys];
    if (sys) for (const [i, n] of itemCost(sys, item)) walk(sys, i, n, 0);
  }
  const rows = (map) => [...map].sort(byName).map(([name, n]) => [name, n, least.has(name)]);
  return { gather: rows(gather), make: rows(make) };
}

// Every name the list could show, owned or not, so that a ticked one stays on the page to be unticked.
export function listing(systems, items, owned = new Set()) {
  const all = totals(systems, items);
  const left = totals(systems, items, owned);
  const rows = (kind) => {
    const still = new Map(left[kind]);
    return all[kind].map(([name, n, least]) => ({ name, total: n, need: still.get(name) || 0, least, owned: owned.has(name) }))
      .filter((r) => r.owned || r.need);
  };
  return { gather: rows('gather'), make: rows('make') };
}

// The plan as text to paste in a chat or a note. `words` carries the headings.
export function asText(systems, items, owned, words) {
  const out = [];
  for (const item of items) {
    const sys = systems[item.sys];
    const done = sys && finished(sys, item);
    if (!done) continue;
    out.push(`${done.name} (${[sys.name, done.level ? `${words.level} ${done.level}` : ''].filter(Boolean).join(', ')})`);
    for (const slot of baseOf(sys, item).s) {
      const o = picked(sys, item, slot);
      if (o) out.push(`  ${sys.slots[slot]}: ${o.n}`);
    }
    for (const line of done.effects) out.push(`  + ${line}`);
    out.push('');
  }
  const { gather, make } = totals(systems, items, owned);
  for (const [title, list] of [[words.gather, gather], [words.make, make]]) {
    if (!list.length) continue;
    out.push(title);
    for (const [name, n, least] of list) out.push(`  ${least ? `${words.atleast} ` : ''}${n} x ${name}`);
    out.push('');
  }
  if (anyUnknown(systems, items)) out.push(words.unknown);
  return out.join('\n').trim() + '\n';
}

// A stored plan, read back: unknown systems and malformed entries are dropped.
export function readPlan(stored) {
  const items = Array.isArray(stored?.items) ? stored.items : [];
  return {
    items: items.filter((i) => i && SYSTEMS.includes(i.sys) && typeof i.base === 'string' && i.picks && typeof i.picks === 'object').slice(0, MAX_ITEMS),
    owned: (Array.isArray(stored?.owned) ? stored.owned : []).filter((n) => typeof n === 'string'),
  };
}

// The systems whose files are marked `noing`, known before the files are read: the list of systems puts them last.
export const NO_INGREDIENTS = Object.freeze([
  'essence', 'green-steel', 'dinosaur-bone', 'viktranium', 'nearly-finished', 'incredible-potential', 'lost-purpose',
]);

// The item shown on a first visit: a finished Thunder-Forged weapon, so that the result and its ingredients are seen.
export const EXAMPLE_SYSTEM = 'thunder-forged';
const EXAMPLE = ['1st Degree Burns', '2nd Degree Burns', '3rd Degree Burns'];
export function example(sys) {
  const item = newItem(sys, EXAMPLE_SYSTEM);
  for (const slot of baseOf(sys, item).s) {
    const list = choices(sys, item, slot);
    const o = list.find((x) => EXAMPLE.includes(x.n)) || list[0];
    if (o) item.picks[slot] = idOf(o);
  }
  return item;
}

// A choice as one line: what it does first (`main`), then what else tells it apart (`more`), the name never twice.
export function optionText(sys, o, level) {
  const does = effectLines(sys, o, level).join('; ');
  const name = o.n;
  if (!does || does === name) return { main: name, more: '' };
  if (does.startsWith(name + ':')) return { main: name, more: does.slice(name.length + 1).trim() };
  if (does.startsWith(name)) return { main: does, more: '' };
  if (name.endsWith(': ' + does)) return { main: does, more: name.slice(0, -does.length - 2) };
  return { main: name, more: does };
}

// The three parts of a choice named "Element, Gem, Essence: effect" (Legendary Green Steel), else null.
export function recipeParts(o) {
  const found = /^([A-Za-z]+), ([A-Za-z]+), ([A-Za-z]+): /.exec(o.n);
  return found ? found.slice(1) : null;
}

// Where else in this system a search finds something: [{base, slot}], for a slot where it finds nothing.
export function elsewhere(sys, item, slot, query) {
  if (!words(query).length) return [];
  const out = [];
  for (const base of sys.bases) {
    const other = { ...item, base: idOf(base), picks: {} };
    for (const s of base.s) {
      if (s === slot && idOf(base) === String(item.base)) continue;
      if (search(sys, choices(sys, other, s), query, levelOf(item)).length) out.push({ base: base.n, slot: sys.slots[s] });
    }
  }
  return out;
}

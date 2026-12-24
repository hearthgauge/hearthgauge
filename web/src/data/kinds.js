// The kinds of the page, in the order of the bar. A kind's module is fetched when the kind is first shown.
const gear = () => import('./k-gear.js');
const chars = () => import('./k-chars.js');
const world = () => import('./k-world.js');

export const KINDS = [
  { key: 'items', count: (m) => m.meta.counts.items, mod: () => import('./k-items.js') },
  { key: 'augments', count: (m) => m.meta.counts.augments, mod: gear },
  { key: 'filigrees', count: (m) => m.meta.counts.filigrees, mod: gear },
  { key: 'sets', count: (m) => m.meta.counts.sets, mod: gear },
  { key: 'gearsets', count: (m) => m.gearsets && m.gearsets.styles.reduce((s, x) => s + x.sets.length, 0), mod: gear },
  { key: 'feats', count: (m) => m.ref.counts.feats, mod: chars },
  { key: 'trees', count: (m) => m.ref.counts.trees, mod: () => import('./k-trees.js') },
  { key: 'classes', count: (m) => m.ref.counts.classes, mod: chars },
  { key: 'races', count: (m) => m.ref.counts.races, mod: chars },
  { key: 'spells', count: (m) => m.ref.counts.spells, mod: chars },
  { key: 'monsters', count: (m) => m.ref.counts.monsters, mod: world },
  { key: 'reaper', count: () => null, mod: world },
  { key: 'updates', count: () => null, mod: world },
];
export const kindOf = (key) => KINDS.find((k) => k.key === key) || null;
export const loadKind = async (key) => { const k = kindOf(key); return k ? (await k.mod()).kinds[key] : null; };

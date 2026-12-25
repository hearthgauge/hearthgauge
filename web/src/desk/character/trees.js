// The tree parts of the Character tab (api.key: "enhancements", "destinies" or "reaper"): each tree drawn as in the game, cores at the bottom
// and tiers above. A click is drawn at once from web/data and the last buy list; the answer of the server wins when it comes. See README.md.
import { focusKey, h, paras, picker, problemList, t, waiting } from './kit.js';

const COLS = 6, ROWS = 6, CELL = 100, HOLD_MS = 500;
const RACIAL = ['race', 'racial'];
const ABILITY = /\b(Ability|Strength|Dexterity|Constitution|Intelligence|Wisdom|Charisma)\b/;

const many = (key, n, params) => t(n === 1 ? key + '.one' : key, params);       // '1 point', not '1 points'

export const shortName = (name, tree) => (name.startsWith(tree + ': ') ? name.slice(tree.length + 2) : name);
export const initials = (name) => (name.replace(/['’]/g, '').split(/[^A-Za-z0-9]+/).filter((w) => w && !/^(of|the|and|to|a)$/i.test(w)).slice(0, 3).map((w) => w[0]).join('') || '?').toUpperCase();
/** "ab" (raises an ability), "act" (you use it) or "pas" (always on): what the symbol of an element shows. */
export const symbolOf = (row) => (ABILITY.test(row.n) || (row.sel && row.sel.every((s) => ABILITY.test(s.n))) ? 'ab' : row.ck || (row.sel && row.sel.some((s) => s.ck)) ? 'act' : 'pas');

const selOf = (row, pick) => (pick && (row.sel || []).find((s) => s.n === pick)) || null;
const ranksMax = (row, pick) => { const s = selOf(row, pick); return (s && s.k) || Math.max(row.k || 1, ...(pick ? [] : (row.sel || []).map((x) => x.k || 1))); };
export function rankCost(row, pick, rank) {
  const s = selOf(row, pick), c = (s && s.c) || row.c || [1];
  return c[Math.min(rank, c.length) - 1];
}
const paid = (row, e) => { let n = 0; for (let r = 1; r <= e.ranks; r++) n += rankCost(row, e.pick, r); return n; };
const neededSpent = (row, pick) => (selOf(row, pick) || {}).s || row.s || 0;

/** Points put in one tree. files: {tree name: its ref-tree file}. */
export function spentIn(files, entries, tree) {
  const rows = files[tree] && files[tree].byId;
  return rows ? entries.reduce((n, e) => n + (e.tree === tree && rows.get(e.id) ? paid(rows.get(e.id), e) : 0), 0) : 0;
}

/** Points taken from the pool: racial and universal trees use their own extra points first. null while a tree is not read yet. */
export function poolUsed(files, entries, budget = {}) {
  const by = { class: 0, racial: 0, universal: 0 };
  for (const e of entries) {
    const f = files[e.tree];
    if (!f) return null;
    const row = f.byId.get(e.id);
    if (row) by[f.kind in by ? f.kind : 'class'] += paid(row, e);
  }
  return by.class + Math.max(0, by.racial - (budget.racial || 0)) + Math.max(0, by.universal - (budget.universal || 0));
}

/** Of the points left, how many only a racial tree and only universal trees can take; never more than are left. */
export function bonusLeft(files, entries, budget, left) {
  const own = (kind) => entries.filter((e) => files[e.tree] && files[e.tree].kind === kind);
  const free = (kind) => Math.max(0, (budget[kind] || 0) - own(kind).reduce((n, e) => n + (files[e.tree].byId.get(e.id) ? paid(files[e.tree].byId.get(e.id), e) : 0), 0));
  const racial = Math.min(Math.max(0, left), free('racial'));
  return { racial, universal: Math.min(Math.max(0, left) - racial, free('universal')) };
}

// The other tree of the same kind (heroic or destiny) that holds a Tier 5 element, or ''.
function tier5Tree(files, entries, but = '') {
  const e = entries.find((x) => x.tree !== but && files[x.tree] && files[x.tree].kind !== 'reaper' && (files[x.tree].byId.get(x.id) || {}).tier === 5);
  return e ? e.tree : '';
}

const nameIn = (files, tree, id) => { const r = files[tree] && files[tree].byId.get(id); return r ? shortName(r.n, tree) : id; };

/** Why the next rank of an element cannot be bought, from the game data alone: sentences, [] when nothing stands in the way. */
export function reasons(files, entries, tree, row, pick = null) {
  const s = selOf(row, pick) || {};
  const held = new Set(entries.filter((e) => e.tree === tree && e.ranks > 0).map((e) => e.id));
  const out = [];
  const pre = [...(row.pre || []), ...(s.pre || [])].filter((id) => !held.has(id));
  if (pre.length) out.push(t('desk.ch.trees.why.pre', { names: pre.map((id) => nameIn(files, tree, id)).join(', ') }));
  for (const group of [...(row.any || []), ...(s.any || [])]) {
    if (!group.some((id) => held.has(id))) out.push(t('desk.ch.trees.why.any', { names: group.map((id) => nameIn(files, tree, id)).join(', ') }));
  }
  const need = neededSpent(row, pick), have = spentIn(files, entries, tree);
  if (need > have) out.push(many('desk.ch.trees.why.spent', need, { n: need, have }));
  const group = s.ex || row.ex;
  if (group && !entries.some((e) => e.tree === tree && e.id === row.id)) {
    const other = entries.find((e) => {
      const r = files[e.tree] && files[e.tree].byId.get(e.id);
      return r && ((selOf(r, e.pick) || {}).ex || r.ex) === group;
    });
    if (other) out.push(t('desk.ch.trees.why.ex', { name: nameIn(files, other.tree, other.id), tree: other.tree }));
  }
  const kind = files[tree] && files[tree].kind;
  if (row.tier === 5 && kind !== 'reaper') {
    const scope = entries.filter((e) => files[e.tree] && (files[e.tree].kind === 'destiny') === (kind === 'destiny'));
    const other = tier5Tree(files, scope, tree);
    if (other) out.push(t('desk.ch.trees.why.tier5', { tree: other }));
  }
  return out;
}

/** What else goes when one rank of an element is given back: the entries of the tree that no longer hold, in any order of buying. */
export function dependents(files, entries, tree, id) {
  const rows = files[tree] && files[tree].byId;
  if (!rows) return [];
  const fails = (list, e) => {
    const row = rows.get(e.id);
    if (!row) return false;
    const s = selOf(row, e.pick) || {};
    const held = new Set(list.map((x) => x.id));
    if ([...(row.pre || []), ...(s.pre || [])].some((i) => !held.has(i))) return true;
    if ([...(row.any || []), ...(s.any || [])].some((g) => !g.some((i) => held.has(i)))) return true;
    const need = neededSpent(row, e.pick);
    return need > 0 && list.reduce((n, x) => n + (rows.get(x.id) && neededSpent(rows.get(x.id), x.pick) < need ? paid(rows.get(x.id), x) : 0), 0) < need;
  };
  const mine = entries.filter((e) => e.tree === tree && e.ranks > 0);
  const broken = new Set(mine.filter((e) => fails(mine, e)).map((e) => e.id));         // broken already: not the doing of this click
  let left = mine.map((e) => (e.id === id ? { ...e, ranks: e.ranks - 1 } : e)).filter((e) => e.ranks > 0);
  const out = [];
  for (;;) {
    const gone = left.find((e) => e.id !== id && !broken.has(e.id) && fails(left, e));
    if (!gone) return out;
    out.push(gone.id);
    left = left.filter((e) => e !== gone);
  }
}

/**
 * As many ranks of an element as the points left pay for, with the elements it asks for first (one rank each, the first one of a
 * list of which any will do). Points that must be spent in the tree are not spent blindly. Returns {entries, ranks} (ranks bought).
 */
export function maxed(files, entries, tree, row, pick, left) {
  let out = entries, budget = left, ranks = 0;
  const held = (id) => out.find((e) => e.tree === tree && e.id === id);
  const take = (r, chosen, seen) => {
    const e = held(r.id);
    if (e && e.ranks >= ranksMax(r, e.pick)) return false;
    const want = e ? e.pick : chosen !== undefined ? chosen : r.sel ? (r.sel.find((s) => !reasons(files, out, tree, r, s.n).length) || r.sel[0]).n : null;
    const s = selOf(r, want) || {};
    const first = [...(r.pre || []), ...(s.pre || []), ...[...(r.any || []), ...(s.any || [])].filter((g) => !g.some(held)).map((g) => g[0])];
    for (const id of first) {
      const need = files[tree].byId.get(id);
      if (need && !held(id) && !seen.has(id) && !take(need, undefined, seen.add(id))) return false;
    }
    const cost = rankCost(r, want, (e ? e.ranks : 0) + 1);
    if (cost > budget || reasons(files, out, tree, r, want).length) return false;
    budget -= cost;
    out = e ? out.map((x) => (x === held(r.id) ? { ...x, ranks: x.ranks + 1 } : x)) : [...out, { tree, id: r.id, pick: want, ranks: 1 }];
    return true;
  };
  while (take(row, pick, new Set([row.id]))) if (held(row.id)) ranks++;
  return { entries: ranks ? out : entries, ranks };
}

// The reaper tree of the way the character fights comes first.
export function reaperOrder(trees, style = '') {
  const first = /caster|healer|warlock/.test(style) ? 'Dire Thaumaturge' : style === 'tank' ? 'Grim Barricade' : 'Dread Adversary';
  return [...trees].sort((a, b) => (b === first) - (a === first));
}

export default function createPart() {
  const files = {};                               // tree name -> its file, with byId
  const loading = new Set();
  let index = null, missing = false, failed = false;
  let shown = null;                               // tree names on screen
  let current = '';                               // the one shown on a narrow screen
  let sel = null;                                 // {tree, id} of the element looked at
  let choosing = null;                            // {tree, id} with its choices open
  let adding = false;
  let said = '';                                  // what the last give back took with it
  let toast = null;
  const focus = new Map();                        // tree -> id that Tab reaches
  const search = { q: '' };
  let hold = null, heldAt = -1e9;
  let touched = false;                            // the press under way came from a finger or a pen

  const listOf = (api) => (api.data && api.data.trees && api.data.trees[api.key]) || [];
  const entriesOf = (api) => (api.value && api.value[api.key]) || [];

  // The trees on screen: those chosen here plus every tree with points. The first time, without points, the open ones of the character.
  function sync(api) {
    const list = listOf(api);
    if (!api.value || !list.length) return shown || [];
    const bought = [...new Set(entriesOf(api).map((e) => e.tree))];
    if (!shown) {
      const open = list.filter((x) => x.open);
      const style = api.doc && api.doc.build && api.doc.build.engine && api.doc.build.engine.value;
      shown = bought.length ? [] : api.key === 'reaper' ? reaperOrder(open.map((x) => x.tree), style || '') : api.key === 'destinies' ? open.slice(0, 1).map((x) => x.tree)
        : [...open.filter((x) => RACIAL.includes(x.group)).slice(0, 1), ...open.filter((x) => x.group === 'class').slice(0, 3)].map((x) => x.tree);
    }
    for (const tree of bought) if (!shown.includes(tree)) shown.push(tree);
    if (!shown.includes(current)) current = shown[0] || '';
    return shown;
  }

  function read(api) {
    const fail = (e) => { if (e && e.missing) missing = true; else failed = true; api.refresh(); };
    if (!index) {
      if (!loading.has('') && !failed && !missing) {
        loading.add('');
        api.load('ref-trees-index.json').then((d) => { index = new Map(d.rows.map((r) => [r.n, r.file])); loading.delete(''); api.refresh(); }, (e) => { loading.delete(''); fail(e); });
      }
      return;
    }
    for (const tree of shown || []) {
      if (files[tree] || loading.has(tree) || failed || missing || !index.has(tree)) continue;
      loading.add(tree);
      api.load(index.get(tree)).then((d) => { files[tree] = { ...d, byId: new Map(d.rows.map((r) => [r.id, r])) }; loading.delete(tree); api.refresh(); },
        (e) => { loading.delete(tree); fail(e); });
    }
  }

  // ------------------------------------------------------------ what can be done

  function budget(api) {
    const b = api.data && api.data.budgets && api.data.budgets[api.key];
    if (!b) return null;
    let spent = b.spent;
    if (api.stale) {                               // the last answer plus what was clicked since
      const now = poolUsed(files, entriesOf(api), b), then = poolUsed(files, (api.data.value || {})[api.key] || [], b);
      if (now !== null && then !== null) spent += now - then;
    }
    return { ...b, spent, left: b.of - spent };
  }

  const limitOf = (group) => (RACIAL.includes(group) ? [1, t('desk.ch.trees.limit.racial')] : group === 'destiny' ? [3, t('desk.ch.trees.limit.destiny')]
    : group === 'reaper' ? [3, t('desk.ch.trees.limit.reaper')] : [6, t('desk.ch.trees.limit.class')]);
  const family = (group) => (RACIAL.includes(group) ? 'racial' : group === 'universal' ? 'class' : group);

  // Why a tree cannot take its first point, or ''.
  function full(api, tree) {
    const list = listOf(api), me = list.find((x) => x.tree === tree);
    if (!me) return '';
    const used = new Set(entriesOf(api).map((e) => e.tree));
    if (used.has(tree)) return '';
    const [max, words] = limitOf(me.group);
    return list.filter((x) => used.has(x.tree) && family(x.group) === family(me.group)).length >= max ? words : '';
  }

  // {ranks, max, pick, cost, can, why[]} of one element, for the character on screen.
  function status(api, tree, row, pick) {
    const entries = entriesOf(api);
    const e = entries.find((x) => x.tree === tree && x.id === row.id);
    const chosen = pick !== undefined ? pick : e ? e.pick : null;
    const ranks = e ? e.ranks : 0, max = ranksMax(row, chosen);
    const out = { ranks, max, pick: chosen, cost: rankCost(row, chosen, Math.min(ranks + 1, max)), can: false, why: [] };
    if (ranks >= max) return out;
    const info = listOf(api).find((x) => x.tree === tree);
    if (info && !info.open) out.why.push(info.why || t('desk.ch.trees.why.closed'));
    const limit = full(api, tree);
    if (limit) out.why.push(limit);
    out.why.push(...reasons(files, entries, tree, row, chosen));
    const pool = budget(api);
    if (pool && !out.why.length && out.cost > pool.left) out.why.push(many('desk.ch.trees.why.points', Math.max(0, pool.left), { n: out.cost, left: Math.max(0, pool.left) }));
    if (!out.why.length && refused(api, tree, row, chosen)) out.why.push(...(row.rq || []).concat((selOf(row, chosen) || {}).rq || []).map((x) => t('desk.ch.trees.why.rq', { what: x })));
    if (!out.why.length && refused(api, tree, row, chosen)) out.why.push(t('desk.ch.trees.why.other'));
    out.can = !out.why.length;
    return out;
  }

  // The server's word: it does not list this element although nothing in the game data stood in the way of the character it answered for.
  function refused(api, tree, row, pick) {
    const buy = api.data && api.data.buy && api.data.buy[tree];
    if (!buy) return false;
    const offers = buy[row.id] || [];
    if (offers.some((o) => !pick || o.pick === null || o.pick === pick)) return false;
    if (!api.stale) return true;
    const then = (api.data.value || {})[api.key] || [];
    const e = then.find((x) => x.tree === tree && x.id === row.id);
    return (e ? e.ranks : 0) < ranksMax(row, pick) && !reasons(files, then, tree, row, pick).length;
  }

  // ------------------------------------------------------------ changes

  const write = (api, entries) => api.set({ [api.key]: entries });

  function buy(api, tree, row, pick) {
    const at = status(api, tree, row, pick);
    sel = { tree, id: row.id };
    said = '';
    if (!at.can) { api.say(t('desk.ch.trees.said.not', { name: shortName(row.n, tree), why: at.why.join(' ') || t('desk.ch.trees.full') })); api.refresh(); return; }
    const entries = entriesOf(api).map((e) => (e.tree === tree && e.id === row.id ? { ...e, pick: at.pick, ranks: e.ranks + 1 } : e));
    if (!at.ranks) entries.push({ tree, id: row.id, pick: at.pick, ranks: 1 });
    const listed = !!choosing;
    choosing = null;
    api.say(t('desk.ch.trees.said.bought', { name: shortName(row.n, tree), rank: at.ranks + 1, max: at.max }));
    write(api, entries);
    api.refresh();
    if (listed) backTo(tree, row);
  }

  // The choices leave with the key that was in them: the focus goes back to their element in the tree.
  function backTo(tree, row) {
    focus.set(tree, row.id);
    focusKey(dataKey(tree, row.id));
  }

  // Another choice of an element already bought: the ranks stay.
  function swap(api, tree, row, pick) {
    choosing = null;
    write(api, entriesOf(api).map((e) => (e.tree === tree && e.id === row.id ? { ...e, pick, ranks: Math.min(e.ranks, ranksMax(row, pick)) } : e)));
    api.say(t('desk.ch.trees.said.chose', { name: pick }));
    api.refresh();
    backTo(tree, row);
  }

  // Every rank the points allow, in one change.
  function max(api, tree, row) {
    sel = { tree, id: row.id };
    said = '';
    choosing = null;
    const at = status(api, tree, row);
    const pool = budget(api);
    const info = listOf(api).find((x) => x.tree === tree);
    const e = entriesOf(api).find((x) => x.tree === tree && x.id === row.id);
    // a choice not made yet is made by hand
    if (row.sel && !e) { openChoices(api, tree, row); return; }
    const shut = (info && !info.open) || full(api, tree);
    const done = shut ? { ranks: 0 } : maxed(files, entriesOf(api), tree, row, e ? e.pick : undefined, pool ? pool.left : Infinity);
    if (!done.ranks) { api.say(t('desk.ch.trees.said.not', { name: shortName(row.n, tree), why: at.why.join(' ') || t('desk.ch.trees.full') })); api.refresh(); return; }
    api.say(t('desk.ch.trees.said.bought', { name: shortName(row.n, tree), rank: (e ? e.ranks : 0) + done.ranks, max: at.max }));
    write(api, done.entries);
    api.refresh();
  }

  async function back(api, tree, row) {
    sel = { tree, id: row.id };
    choosing = null;
    said = '';
    const entries = entriesOf(api);
    const e = entries.find((x) => x.tree === tree && x.id === row.id);
    if (!e) { api.refresh(); return; }
    const also = dependents(files, entries, tree, row.id);
    if (!also.length) {
      write(api, entries.map((x) => (x === e ? { ...x, ranks: x.ranks - 1 } : x)).filter((x) => x.ranks > 0));
      api.say(t('desk.ch.trees.said.back', { name: shortName(row.n, tree), rank: e.ranks - 1, max: ranksMax(row, e.pick) }));
      api.refresh();
      return;
    }
    if (api.busy) return;
    const spent = () => (budget(api) || {}).spent || 0;
    const before = spent(), had = tier5Tree(files, entries);
    const answer = await api.edit({ take: { tree, id: row.id, pick: e.pick } });
    if (!answer) return;
    // the first one removed is the rank that was asked for
    const gone = (answer.removed || []).slice(1).map((r) => r.label);
    const n = Math.max(0, before - spent());
    said = t('desk.ch.trees.said.took', { names: (gone.length ? gone : also.map((id) => nameIn(files, tree, id))).join(', ') });
    toast = { after: JSON.stringify(entriesOf(api)), head: [many('desk.ch.trees.given', n, { n }), had && !tier5Tree(files, entriesOf(api)) ? t('desk.ch.trees.tier5lost') : ''].filter(Boolean).join(', '), text: said };
    api.say(toast.head + '. ' + said);
    api.refresh();
  }

  // What a give back took with it, said where the click was made, with the way back.
  function toastView(api) {
    if (!toast || toast.after !== JSON.stringify(entriesOf(api))) return null;
    return h('div', { class: 'ch-toast' }, h('p', null, h('b', null, toast.head), ' ', toast.text),
      h('button', { type: 'button', class: 'key', 'data-act': 'undo', 'data-k': 'ch:toast:undo' }, t('desk.undo')),
      h('button', { type: 'button', class: 'key', 'data-k': 'ch:toast:close', onclick: () => { toast = null; api.refresh(); } }, t('desk.close')));
  }

  function activate(api, tree, row) {
    const e = entriesOf(api).find((x) => x.tree === tree && x.id === row.id);
    focus.set(tree, row.id);
    if (row.sel && (!e || e.ranks >= ranksMax(row, e.pick))) { openChoices(api, tree, row); return; }
    buy(api, tree, row);
  }

  // The choices are listed in the panel under the tree: brought into view, the first one focused.
  function openChoices(api, tree, row) {
    sel = { tree, id: row.id };
    choosing = sel;
    said = '';
    api.refresh();
    const pop = typeof document !== 'undefined' && document.querySelector('.ch-pick');
    if (!pop) return;
    pop.scrollIntoView({ block: 'nearest' });
    pop.querySelector('.ch-choice').focus({ preventScroll: true });
  }

  // On a touch screen there is no hover and the name may not show: the first tap says what it is, the second buys.
  function tap(api, tree, row, all = false) {
    const finger = touched;
    touched = false;
    if (Date.now() - heldAt <= 700) return;
    if (all) { focus.set(tree, row.id); max(api, tree, row); return; }
    if (!finger || (sel && sel.tree === tree && sel.id === row.id)) { activate(api, tree, row); return; }
    sel = { tree, id: row.id };
    focus.set(tree, row.id);
    choosing = null;
    said = '';
    api.say(shortName(row.n, tree));
    api.refresh();
  }

  // ------------------------------------------------------------ pointer and keys

  const letGo = () => { clearTimeout(hold); hold = null; };
  const giveBack = (api, tree, row) => {           // a long press also raises the menu on some phones: once is enough
    if (Date.now() - heldAt < 700) return;
    heldAt = Date.now();
    focus.set(tree, row.id);
    back(api, tree, row);
  };

  // The nearest element of the same tree in the direction of the arrow.
  function step(rows, from, key) {
    const [dx, dy] = key === 'ArrowLeft' ? [-1, 0] : key === 'ArrowRight' ? [1, 0] : key === 'ArrowUp' ? [0, 1] : [0, -1];
    let best = null, score = Infinity;
    for (const r of rows) {
      const along = (r.x - from.x) * dx + (r.y - from.y) * dy, across = Math.abs((r.x - from.x) * dy) + Math.abs((r.y - from.y) * dx);
      if (along <= 0) continue;
      const s = dx ? across * 100 + along : along * 100 + across;
      if (s < score) { score = s; best = r; }
    }
    return best;
  }

  function keys(api, tree, row) {
    return (e) => {
      touched = false;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key.startsWith('Arrow')) {
        e.preventDefault();
        const next = step(files[tree].rows, row, e.key);
        if (!next) return;
        focus.set(tree, next.id);
        sel = { tree, id: next.id };
        choosing = null;
        const root = e.target && e.target.closest && e.target.closest('.ch-grid');
        const node = root && root.querySelector('[data-id="' + next.id.replace(/["\\]/g, '') + '"]');
        if (node) node.focus();
        api.refresh();
      } else if (e.key === '-' || e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); focus.set(tree, row.id); back(api, tree, row); }
      else if (e.key === '+' || e.key === '=') { e.preventDefault(); focus.set(tree, row.id); activate(api, tree, row); }
      else if (e.key === 'Escape' && choosing) { e.preventDefault(); e.stopPropagation(); choosing = null; api.refresh(); }
    };
  }

  // ------------------------------------------------------------ drawing

  const dataKey = (tree, id) => 'ch:tree:' + tree + ':' + id;
  const KINDS = { ab: 'desk.ch.trees.kind.ab', act: 'desk.ch.trees.kind.act', pas: 'desk.ch.trees.kind.pas' };

  function node(api, tree, row, reach) {
    const at = status(api, tree, row);
    const state = at.ranks >= at.max ? 'full' : at.ranks ? (at.can ? 'has can' : 'has') : at.can ? 'can' : 'no';
    const name = shortName(row.n, tree);
    const label = [name, t(KINDS[symbolOf(row)]), row.sel ? at.pick || t('desk.ch.trees.choices', { n: row.sel.length }) : '',
      t('desk.ch.trees.ranks', { rank: at.ranks, max: at.max }), t('desk.ch.trees.cost', { n: at.cost }),
      at.ranks >= at.max ? t('desk.ch.trees.full') : at.can ? t('desk.ch.trees.can') : t('desk.ch.trees.not', { why: at.why.join(' ') })].filter(Boolean).join('. ');
    const open = () => giveBack(api, tree, row);
    const rankKey = (sign, words, off, go) => h('button', { type: 'button', class: 'key ch-rank', 'data-k': dataKey(tree, row.id) + ':list' + sign,
      'aria-label': t(words, { label: name }), disabled: off, onclick: go }, sign);
    // the cell takes no room in the grid; on a narrow screen it is a line of the list, with its two keys
    return h('div', { class: 'ch-cell' }, h('button', {
      type: 'button', class: 'ch-node x' + row.x + ' y' + row.y + ' ' + state + (sel && sel.tree === tree && sel.id === row.id ? ' sel' : ''),
      'data-k': dataKey(tree, row.id), 'data-id': row.id, tabindex: row.id === reach ? '0' : '-1', title: label, 'aria-label': label,
      onclick: (e) => tap(api, tree, row, !!(e && e.shiftKey)),
      oncontextmenu: (e) => { e.preventDefault(); letGo(); open(); },
      onpointerdown: (e) => { letGo(); touched = !!e.pointerType && e.pointerType !== 'mouse'; if (e.pointerType !== 'mouse') hold = setTimeout(() => { hold = null; open(); }, HOLD_MS); },
      onpointerup: letGo, onpointerleave: letGo, onpointercancel: letGo,
      onkeydown: keys(api, tree, row),
    },
      h('span', { class: 'ch-sym ' + symbolOf(row), 'aria-hidden': 'true' }, h('b', null, initials(name))),
      row.sel ? h('i', { class: 'ch-more', 'aria-hidden': 'true' }, '+') : null,
      h('span', { class: 'ch-pips', 'aria-hidden': 'true' }, Array.from({ length: at.max }, (_, i) => h('i', { class: i < at.ranks ? 'on' : '' }))),
      h('span', { class: 'ch-node-n', 'aria-hidden': 'true' }, name),
      at.cost > 1 ? h('small', { class: 'ch-cost', 'aria-hidden': 'true' }, at.cost) : null),
      rankKey('−', 'desk.ch.less', !at.ranks || api.busy, () => back(api, tree, row)),
      rankKey('+', 'desk.ch.more', !at.can, () => activate(api, tree, row)));
  }

  function links(api, tree) {
    const f = files[tree];
    const held = new Set(entriesOf(api).filter((e) => e.tree === tree).map((e) => e.id));
    const x = (r) => (r.x + 0.5) * CELL, y = (r) => (ROWS - 1 - r.y + 0.5) * CELL;
    const lines = [];
    for (const to of f.rows) {
      for (const id of new Set([...(to.pre || []), ...(to.any || []).flat()])) {
        const from = f.byId.get(id);
        if (from) lines.push(h('line', { class: held.has(id) ? (held.has(to.id) ? 'taken' : 'ready') : '', x1: x(from), y1: y(from), x2: x(to), y2: y(to) }));
      }
    }
    return h('svg', { class: 'ch-links', viewBox: '0 0 ' + COLS * CELL + ' ' + ROWS * CELL, preserveAspectRatio: 'none', 'aria-hidden': 'true' }, lines);
  }

  const paragraphs = (text) => paras(text).map((p) => h('p', null, p));
  const effectList = (list) => (list && list.length ? h('ul', { class: 'ch-effects' }, list.map((x) => h('li', null, x))) : null);

  // What one element offers, the choice held and those that can be taken first.
  function choices(api, tree, row) {
    const e = entriesOf(api).find((x) => x.tree === tree && x.id === row.id);
    const close = () => { choosing = null; api.refresh(); backTo(tree, row); };
    const list = row.sel.map((s) => {
      const mine = !!e && e.pick === s.n;
      const at = status(api, tree, row, s.n);
      return { s, at, mine, off: !e && !at.can };
    }).sort((a, b) => b.mine - a.mine || a.off - b.off);
    return h('div', { class: 'ch-pick', role: 'group', 'aria-label': t('desk.ch.trees.choose', { name: shortName(row.n, tree) }),
      onkeydown: (ev) => { if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); close(); } } },
      h('div', { class: 'ch-pick-h' }, h('b', null, t('desk.ch.trees.choose', { name: shortName(row.n, tree) })),
        h('button', { type: 'button', class: 'key', 'data-k': dataKey(tree, row.id) + ':close', onclick: close }, t('desk.ch.trees.close'))),
      h('ul', null, list.map(({ s, at, mine, off }) => h('li', null, h('button', { type: 'button', class: 'ch-choice' + (off ? ' no' : ''), 'data-k': dataKey(tree, row.id) + ':' + s.n, 'aria-pressed': mine ? 'true' : 'false',
        onclick: () => (e && !mine ? swap(api, tree, row, s.n) : buy(api, tree, row, s.n)) },
        h('b', null, shortName(s.n, shortName(row.n, tree))), h('small', null, t('desk.ch.trees.cost', { n: rankCost(row, s.n, 1) })),
        off ? h('span', { class: 'ch-why' }, at.why.join(' ')) : null, paragraphs(s.t), effectList(s.e))))));
  }

  function detail(api, tree, row) {
    const at = status(api, tree, row);
    const name = shortName(row.n, tree);
    const also = at.ranks ? dependents(files, entriesOf(api), tree, row.id) : [];
    const k = dataKey(tree, row.id);
    return h('section', { class: 'ch-detail', 'aria-label': name },
      h('h5', null, name, ' ', h('small', null, [row.tier ? t('desk.ch.trees.tier', { n: row.tier }) : t('desk.ch.trees.core'), t(KINDS[symbolOf(row)]),
        t('desk.ch.trees.ranks', { rank: at.ranks, max: at.max }), t('desk.ch.trees.cost', { n: at.cost }), at.pick || ''].filter(Boolean).join(' · '))),
      h('div', { class: 'ch-acts' },
        row.sel ? h('button', { type: 'button', class: 'key', 'data-k': k + ':choices', onclick: () => openChoices(api, tree, row) }, t('desk.ch.trees.choicesbtn'))
          : h('button', { type: 'button', class: 'key', 'data-k': k + ':buy', disabled: !at.can, onclick: () => buy(api, tree, row) }, t('desk.ch.trees.buy')),
        h('button', { type: 'button', class: 'key', 'data-k': k + ':max', disabled: at.ranks >= at.max || (!!row.sel && !at.ranks), onclick: () => max(api, tree, row) }, t('desk.ch.trees.max')),
        h('button', { type: 'button', class: 'key', 'data-k': k + ':back', disabled: !at.ranks || api.busy, onclick: () => back(api, tree, row) }, t('desk.ch.trees.back'))),
      choosing && choosing.tree === tree && choosing.id === row.id && row.sel ? choices(api, tree, row) : null,
      at.ranks < at.max && at.why.length ? h('ul', { class: 'ch-why' }, at.why.map((w) => h('li', null, w))) : null,
      also.length ? h('p', { class: 'ch-why' }, t('desk.ch.trees.also', { names: also.map((id) => nameIn(files, tree, id)).join(', ') })) : null,
      api.busy && at.ranks ? h('p', { role: 'status' }, t('desk.ch.wait')) : null,
      said ? h('p', { class: 'ch-why' }, said) : null,
      paragraphs(row.t), effectList(row.e));
  }

  function treeView(api, tree) {
    const f = files[tree];
    const info = listOf(api).find((x) => x.tree === tree);
    const on = tree === current ? ' on' : '';
    if (!f) return h('section', { class: 'ch-tree' + on, 'aria-label': tree }, h('h4', null, tree), h('p', { class: 'ch-wait', role: 'status' }, t('desk.ch.trees.reading')));
    const entries = entriesOf(api);
    const spent = spentIn(files, entries, tree);
    const next = Math.min(...f.rows.map((r) => r.s || 0).filter((s) => s > spent));
    const reach = f.byId.has(focus.get(tree)) ? focus.get(tree) : (f.rows.find((r) => r.y === 0 && r.x === 0) || f.rows[0] || {}).id;
    const looked = sel && sel.tree === tree && f.byId.get(sel.id);
    const five = f.kind !== 'reaper' && entries.some((e) => e.tree === tree && (f.byId.get(e.id) || {}).tier === 5);
    const key = (what) => 'ch:tree:' + tree + ':' + what;
    return h('section', { class: 'ch-tree' + on, 'aria-label': tree },
      h('div', { class: 'ch-tree-h' },
        h('h4', null, tree),
        h('p', null, many('desk.ch.trees.here', spent, { n: spent }), ' · ', next === Infinity ? t('desk.ch.trees.allrows') : t('desk.ch.trees.next', { n: next }),
          five ? h('b', { class: 'ch-five' }, t('desk.ch.trees.tier5tree')) : null),
        h('button', { type: 'button', class: 'key', 'data-k': key('reset'), disabled: !spent, onclick: () => { said = ''; write(api, entries.filter((e) => e.tree !== tree)); api.say(t('desk.ch.trees.said.reset', { tree })); api.refresh(); } }, t('desk.ch.trees.reset')),
        h('button', { type: 'button', class: 'key', 'data-k': key('remove'), onclick: () => remove(api, tree) }, t('desk.ch.trees.remove'))),
      info && !info.open ? h('p', { class: 'ch-why' }, info.why || t('desk.ch.trees.why.closed')) : null,
      h('div', { class: 'ch-grid', role: 'group', 'aria-label': t('desk.ch.trees.grid', { tree }) },
        links(api, tree),
        // the headings show in the list of a narrow screen only
        [...f.rows].sort((a, b) => a.y - b.y || a.x - b.x).flatMap((r, i, all) => [i && all[i - 1].y === r.y ? null
          : h('h5', { class: 'ch-tier' }, r.y ? t('desk.ch.trees.tier', { n: r.y }) : t('desk.ch.trees.core')), node(api, tree, r, reach)])),
      looked ? detail(api, tree, looked) : null);
  }

  function remove(api, tree) {
    const entries = entriesOf(api);
    shown = shown.filter((x) => x !== tree);
    if (sel && sel.tree === tree) sel = null;
    choosing = null;
    if (entries.some((e) => e.tree === tree)) write(api, entries.filter((e) => e.tree !== tree));
    api.say(t('desk.ch.trees.said.removed', { tree }));
    api.refresh();
  }

  function addView(api) {
    const list = listOf(api).filter((x) => !shown.includes(x.tree));
    const options = list.map((x) => {
      const [max, words] = limitOf(x.group);
      const room = listOf(api).filter((y) => shown.includes(y.tree) && family(y.group) === family(x.group)).length < max;
      return { name: x.tree, ok: x.open && room, why: !x.open ? x.why || t('desk.ch.trees.why.closed') : words };
    }).sort((a, b) => b.ok - a.ok);
    return h('div', { class: 'ch-add' },
      h('button', { type: 'button', class: 'key', 'data-k': 'ch:tree:add', 'aria-expanded': adding ? 'true' : 'false', onclick: () => { adding = !adding; search.q = ''; api.refresh(); } }, t('desk.ch.trees.add')),
      adding ? picker({ k: 'ch:tree:pick', label: t('desk.ch.trees.add'), options, state: search, onPick: (name) => { shown.push(name); current = name; adding = false; api.refresh(); } }) : null);
  }

  function head(api) {
    const pool = budget(api);
    const only = pool && bonusLeft(files, entriesOf(api), pool, pool.left);
    const tier5 = api.key === 'reaper' ? null : tier5Tree(files, entriesOf(api));
    return h('div', { class: 'ch-pool' },
      pool ? h('p', { class: pool.left < 0 ? 'over' : '' }, h('b', null, pool.left < 0 ? many('desk.ch.trees.over', -pool.left, { n: -pool.left }) : many('desk.ch.trees.left', pool.left, { n: pool.left })), ' ',
        t('desk.ch.trees.spent', { spent: pool.spent, of: pool.of })) : null,
      only && (only.racial || only.universal) ? h('p', null, [only.racial ? t('desk.ch.trees.racial', { n: only.racial }) : '', only.universal ? t('desk.ch.trees.universal', { n: only.universal }) : ''].filter(Boolean).join(', ') + '.') : null,
      tier5 === null ? null : h('p', null, tier5 ? t('desk.ch.trees.tier5in', { tree: tier5 }) : t('desk.ch.trees.tier5none')),
      h('p', { class: 'hint' }, t('desk.ch.trees.help')),
      h('p', { class: 'hint' }, t('desk.ch.trees.legend')));
  }

  return {
    ask(api) {
      const trees = sync(api);
      return trees.length ? { trees: [...trees] } : null;
    },
    view(api) {
      letGo();                                     // a repaint replaces the element under the finger
      const title = h('h3', null, t('desk.ch.part.' + api.key));
      if (!api.data || !api.value) return h('div', null, title, waiting(api), problemList(api));
      sync(api);
      read(api);
      if (missing) return h('div', null, title, h('p', null, t('desk.ch.trees.missing')), problemList(api));
      return h('div', { class: 'ch-trees' }, title,
        head(api),
        failed ? h('p', { role: 'alert' }, t('desk.err.network'), ' ', h('button', { type: 'button', class: 'key', 'data-k': 'ch:tree:again', onclick: () => { failed = false; api.refresh(); } }, t('desk.retry'))) : null,
        problemList(api),
        addView(api),
        shown.length > 1 ? h('div', { class: 'ch-names', role: 'group', 'aria-label': t('desk.ch.trees.names') }, shown.map((tree) => h('button', {
          type: 'button', class: 'key', 'data-k': 'ch:tree:show:' + tree, 'aria-pressed': tree === current ? 'true' : 'false', onclick: () => { current = tree; api.refresh(); },
        }, tree, ' ', h('small', null, spentIn(files, entriesOf(api), tree))))) : null,
        shown.length ? h('div', { class: 'ch-board' }, shown.map((tree) => treeView(api, tree))) : h('p', null, t('desk.ch.trees.none')),
        toastView(api));
    },
  };
}

// Library search: pure, no DOM, no network. The page loads web/kb/index.json (builds), threads.json and documents.json, makes one index per list
// with createIndex() and calls search() on every keystroke.
//
//   const idx = createIndex(rows, { kind: 'threads', styleLabels, thresholds });
//   const { total, rows } = search(idx, { text: 'pally thf', filters: { kind: ['Build guide'], currentBalance: true }, sort: 'newest', limit: 50 });
//
// Text: every word of the query must match the start of a word of the row (prefix match; accents and case do not matter; 'S&B' is one word).
// Words players type are expanded: fvs, pally, sorc, arti, lock, pdk, DL, THF, TWF, SWF, S&B (ALIASES). Row and query are data only: nothing here
// builds markup, evaluates text or reads anything but the fields named below.

/** Words players type, and what they mean. Each value is a list of alternatives; an alternative is a phrase whose words must all be present. */
export const ALIASES = Object.freeze({
  fvs: ['favored soul'], favoredsoul: ['favored soul'], pally: ['paladin'], pal: ['paladin'], sorc: ['sorcerer'], arti: ['artificer'],
  lock: ['warlock'], wiz: ['wizard'], barb: ['barbarian'], dd: ['dragon disciple'], dl: ['dragon lord'], pdk: ['purple dragon knight'],
  aots: ['acolyte of the skin'], at: [], dh: ['dark hunter'], da: ['dark apostate'], pm: ['pale master'], ek: ['eldritch knight'],
  thf: ['thf', 'two handed'], twf: ['twf', 'two weapon'], swf: ['swf', 'single weapon'], snb: ['snb', 'sword board'], '2h': ['two handed'],
  dps: ['damage'], eb: ['eldritch blast'],
});
// 'at' (Arcane Trickster) would match every sentence: it is listed empty on purpose, so that it is a plain word.

/** Class and race names a filter value may be written as; the value is also accepted in full ('Dragon Lord', 'dragonlord'). */
export const FILTER_ALIASES = Object.freeze({
  fvs: 'Favored Soul', pally: 'Paladin', pal: 'Paladin', sorc: 'Sorcerer', arti: 'Artificer', lock: 'Warlock', wiz: 'Wizard', barb: 'Barbarian',
  dd: 'Dragon Disciple', dl: 'Dragon Lord', pdk: 'Purple Dragon Knight', aots: 'Acolyte of the Skin', dh: 'Dark Hunter', da: 'Dark Apostate',
  pm: 'Pale Master', ek: 'Eldritch Knight',
});

/** Style keys (engine names of the export) a filter value may be written as. */
export const STYLE_ALIASES = Object.freeze({
  thf: 'melee-thf', '2h': 'melee-thf', twf: 'melee-twf', swf: 'melee-swf', snb: 'melee-snb', sb: 'melee-snb', eb: 'warlock-eb',
});

/** The thresholds of "good at leveling" and "solo Reaper": taken from styles.json (`thresholds.*.min`), these are the figures of the export at writing time. */
export const DEFAULT_THRESHOLDS = Object.freeze({ leveling: 72.4, reaper: 4 });

const COMBINING = /[\u0300-\u036f]/g;

/** Lower case, accents out, words of letters and digits separated by one space; 's&b' is the word 'snb'. */
export function fold(text) {
  const t = String(text ?? '').normalize('NFD').replace(COMBINING, '').toLowerCase().replace(/\bs\s*&\s*b\b/g, 'snb');
  return (t.match(/[a-z0-9]+/g) || []).join(' ');
}

/** The words of a text (folded). */
export function tokens(text) {
  const f = fold(text);
  return f ? f.split(' ') : [];
}

const compact = (s) => fold(s).replace(/ /g, '');
// Own properties only: a word typed by a player ('constructor', '__proto__') is data, never a lookup into Object.prototype.
const own = (table, key) => (typeof key === 'string' && Object.hasOwn(table, key) ? table[key] : undefined);
const asList = (v) => (v == null || v === false ? [] : Array.isArray(v) ? v : [v]);

// ---------------------------------------------------------------------------------------------------------------- index
function lowerBound(arr, x) {
  let lo = 0;
  let hi = arr.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (arr[mid] < x) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

function view(row, kind) {
  if (kind === 'threads') {
    return { title: row.title, body: [row.summary, row.kind, ...asList(row.classes), ...asList(row.races)], classes: asList(row.classes), races: asList(row.races),
      styles: asList(row.styles), kind: row.kind, date: row.date || '', replies: row.replies ?? null, id: String(row.id) };
  }
  if (kind === 'documents') {
    return { title: row.title, body: [row.summary, ...asList(row.covers)], classes: [], races: [], styles: [], kind: 'Document', date: '', replies: null, id: String(row.id) };
  }
  const classes = asList(row.classes).map((c) => (typeof c === 'string' ? c : c?.name)).filter(Boolean);
  return { title: row.name, body: [row.search, row.author, row.race, row.split, ...classes, row.style, row.style_label, row.summary],
    classes, races: row.race ? [row.race] : [], styles: row.style ? [row.style] : [], kind: row.source_kind || 'build', date: row.last_touched || row.created || '',
    replies: null, id: String(row.id) };
}

/**
 * One index per list. kind: 'builds' (rows of index.json), 'threads' (threads.json) or 'documents' (documents.json).
 * options.styleLabels: {key: plain label} (threads.json carries it; a build row carries its own style_label), so a style is also found by its words.
 * options.thresholds: {leveling, reaper} minimums of the two "good at" filters (styles.json thresholds[*].min).
 */
export function createIndex(rawRows, options = {}) {
  const rows = (Array.isArray(rawRows) ? rawRows : []).filter((r) => r !== null && typeof r === 'object');   // a broken list or row is skipped, never thrown on
  const kind = options.kind || 'builds';
  const labels = options.styleLabels || {};
  const items = [];
  const all = new Map();      // word -> row numbers
  const heads = new Map();    // word of the title -> row numbers
  rows.forEach((row, n) => {
    const v = view(row, kind);
    const extra = v.styles.map((k) => `${k} ${own(labels, k) || ''}`);
    const titleWords = new Set(tokens(v.title));
    const words = new Set([...titleWords, ...tokens([...v.body, ...extra].join(' '))]);
    for (const w of words) {
      if (!all.has(w)) all.set(w, []);
      all.get(w).push(n);
    }
    for (const w of titleWords) {
      if (!heads.has(w)) heads.set(w, []);
      heads.get(w).push(n);
    }
    const f = row.figures || null;
    items.push({
      row, id: v.id, order: n, kind: compact(v.kind), classes: new Set(v.classes.map(compact)), races: new Set(v.races.map(compact)),
      styles: new Set(v.styles.flatMap((k) => [compact(k), compact(own(labels, k) || row.style_label || '')]).filter(Boolean)),
      date: v.date, replies: v.replies, name: fold(v.title),
      damage: f?.damage?.value ?? null, leveling: f?.leveling?.value ?? null, reaper: f?.reaper?.value ?? null,
      fresh: kind === 'threads' ? row.balance === 'after' || row.balance === 'both' : kind === 'documents' ? documentIsCurrent(row.updated) : row.fresh === true,
    });
  });
  const vocab = [...all.keys()].sort();
  return { kind, items, all, heads, vocab, thresholds: { ...DEFAULT_THRESHOLDS, ...(options.thresholds || {}) } };
}

/** A document is current when it says it follows update 81.4 (the current balance pass) or later, or is dated 2026. */
export function documentIsCurrent(updated) {
  const t = String(updated ?? '');
  const m = /update\s*(\d+)(?:\.(\d+))?/i.exec(t);
  if (m && (Number(m[1]) > 81 || (Number(m[1]) === 81 && Number(m[2] || 0) >= 4))) return true;
  return /\b2026\b/.test(t);
}

// ---------------------------------------------------------------------------------------------------------------- query
// A match set is an Int16Array with one cell per row: 0 = no match, otherwise the score. Typed arrays keep a keystroke free of garbage.
function prefixRows(index, word, set, weight) {
  // every row that has a word starting with `word`; exact words weigh more, a word of the title more still
  const { vocab, all, heads } = index;
  for (let i = lowerBound(vocab, word); i < vocab.length && vocab[i].startsWith(word); i += 1) {
    const w = weight + (vocab[i] === word ? 1 : 0);
    const rows = all.get(vocab[i]);
    for (let k = 0; k < rows.length; k += 1) if (set[rows[k]] < w) set[rows[k]] = w;
    const h = heads.get(vocab[i]);
    if (h) for (let k = 0; k < h.length; k += 1) if (set[h[k]] < w + 3) set[h[k]] = w + 3;
  }
}

function andInto(acc, m) {
  for (let n = 0; n < acc.length; n += 1) acc[n] = acc[n] && m[n] ? acc[n] + m[n] : 0;
}

function phraseRows(index, phrase) {
  // rows that have, for each word of the phrase, a word that starts with it
  const size = index.items.length;
  let acc = null;
  for (const w of tokens(phrase)) {
    const m = new Int16Array(size);
    prefixRows(index, w, m, 1);
    if (acc === null) acc = m;
    else andInto(acc, m);
  }
  return acc || new Int16Array(size);
}

function termRows(index, word) {
  const m = new Int16Array(index.items.length);
  prefixRows(index, word, m, 1);
  for (const alt of own(ALIASES, word) || []) {
    const a = phraseRows(index, alt);
    for (let n = 0; n < m.length; n += 1) if (m[n] < a[n]) m[n] = a[n];
  }
  return m;
}

export const MAX_QUERY_WORDS = 12;   // more words than a person types: the rest is ignored (and Int16 scores cannot overflow)

function matchTextScores(index, text) {
  const words = [...new Set(tokens(text))].slice(0, MAX_QUERY_WORDS);
  if (!words.length) return null;
  let acc = null;
  for (const w of words) {
    const m = termRows(index, w);
    if (acc === null) acc = m;
    else andInto(acc, m);
  }
  return acc;
}

const canon = (v, table) => compact(own(table, compact(v)) || v);

function compileFilters(f, th) {
  // the filter values are folded once per search, not once per row
  const kinds = asList(f.kind).map(compact);
  const classes = asList(f.classes).map((c) => canon(c, FILTER_ALIASES));
  const races = asList(f.races).map((r) => canon(r, FILTER_ALIASES));
  const styles = asList(f.styles).map((s) => compact(own(STYLE_ALIASES, compact(s)) || s));
  return (it) => {
    if (kinds.length && !kinds.includes(it.kind)) return false;
    for (const c of classes) if (!it.classes.has(c)) return false;
    if (races.length && !races.some((r) => it.races.has(r))) return false;
    if (styles.length && !styles.some((s) => it.styles.has(s))) return false;
    if (f.goodAtLeveling && !(it.leveling !== null && it.leveling >= th.leveling)) return false;
    if (f.soloReaper && !(it.reaper !== null && it.reaper >= th.reaper)) return false;
    if (f.currentBalance && !it.fresh) return false;
    return true;
  };
}

const SORTS = {
  newest: (a, b) => (b.date > a.date ? 1 : b.date < a.date ? -1 : 0),
  oldest: (a, b) => (a.date > b.date ? 1 : a.date < b.date ? -1 : 0),
  replies: (a, b) => (b.replies ?? -1) - (a.replies ?? -1),
  damage: (a, b) => (b.damage ?? -Infinity) - (a.damage ?? -Infinity),
  leveling: (a, b) => (b.leveling ?? -Infinity) - (a.leveling ?? -Infinity),
  reaper: (a, b) => (b.reaper ?? -Infinity) - (a.reaper ?? -Infinity),
  name: (a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0),
};
export const SORT_KEYS = Object.freeze(['relevance', ...Object.keys(SORTS)]);

/**
 * query: { text, filters, sort, limit }.
 *  filters.kind            'Build guide' or a list (any); for builds, the source kind ('ddobuildhub', 'forum', 'gdoc', 'video')
 *  filters.classes         every class listed (aliases accepted: 'pally', 'FvS', 'DL')
 *  filters.races           any race listed ('pdk' accepted)
 *  filters.styles          any style listed: a key ('melee-thf'), its label or an alias ('THF')
 *  filters.goodAtLeveling  leveling score at or above thresholds.leveling (builds only)
 *  filters.soloReaper      solo Reaper skulls at or above thresholds.reaper (builds only)
 *  filters.currentBalance  written for or after the current balance pass: thread 'after' or 'both', build `fresh`, document that says so
 *  sort                    'relevance' (default with text; without text, 'newest'), 'newest', 'oldest', 'replies', 'damage', 'leveling', 'reaper', 'name'
 * Returns { total, rows } with rows the original rows, at most `limit` of them. The order is total: ties are broken by the row's position in the list.
 */
export function search(index, query = {}) {
  const f = query.filters || {};
  const scores = matchTextScores(index, query.text);
  const pool = [];
  const keep = compileFilters(f, index.thresholds);
  const push = (it, s) => { if (keep(it)) pool.push([it, s]); };
  if (scores === null) for (const it of index.items) push(it, 0);
  else for (let n = 0; n < scores.length; n += 1) if (scores[n] > 0) push(index.items[n], scores[n]);
  const sort = Object.hasOwn(SORTS, query.sort) || query.sort === 'relevance' ? query.sort : (scores ? 'relevance' : 'newest');
  if (sort === 'relevance') pool.sort((a, b) => b[1] - a[1] || a[0].order - b[0].order);
  else pool.sort((a, b) => SORTS[sort](a[0], b[0]) || a[0].order - b[0].order);
  const limit = Number.isInteger(query.limit) && query.limit >= 0 ? query.limit : pool.length;
  return { total: pool.length, rows: pool.slice(0, limit).map(([it]) => it.row) };
}

/** The distinct values of a list for a filter menu: [{value, count}], most frequent first. field: 'kind' | 'classes' | 'races' | 'styles'. */
export function facets(index, field) {
  const counts = new Map();
  for (const it of index.items) {
    const r = it.row;
    const vals = field === 'kind' ? [index.kind === 'threads' ? r.kind : r.source_kind].filter(Boolean)
      : field === 'classes' ? asList(r.classes).map((c) => (typeof c === 'string' ? c : c?.name))
        : field === 'races' ? (index.kind === 'threads' ? asList(r.races) : [r.race]) : (index.kind === 'threads' ? asList(r.styles) : [r.style]);
    for (const v of vals) if (v) counts.set(v, (counts.get(v) || 0) + 1);
  }
  return [...counts].map(([value, count]) => ({ value, count })).sort((a, b) => b.count - a.count || (a.value < b.value ? -1 : 1));
}

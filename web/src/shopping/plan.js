// Adapted from ddo-gear-planner (MIT), see THIRD-PARTY-NOTICES.md. Also from yourddo (MIT): names that repeat in a
// gear set are one row with a count (gearPlanner/farming.ts). The rules of the shopping list, pure (no DOM): where each
// wanted thing comes from, one place chosen for each so that the run has few stops, the order of the run, and the text
// to copy. Data: web/data rows (items, augments, filigrees) and shopping-filigrees.json.
import { fold } from '../data/find.js';

export const DISCORD_LIMIT = 2000;
// Lower comes first; a thing goes to a later rank only when nothing of an earlier one has it.
const RANK = { quest: 0, raid: 0, pack: 0, craft: 1, exchange: 1, reward: 1, event: 2, store: 3, unknown: 4 };
const OTHER = ['craft', 'event', 'reward', 'store', 'unknown'];
const collator = new Intl.Collator('en');

export const nameKey = (name) => fold(String(name).replace(/\s*\(rare\)\s*$/i, '')).replace(/\s+/g, ' ').trim();

const boundary = (name) => new RegExp('(?<![A-Za-z])' + name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![A-Za-z])');

const isRaid = (o) => !!o.r || o.s === 'raid';

// rows: {item: [..], augment: [..], filigree: [..]}; more: the quests of favor.json ({n: name, a: pack}). The index
// names every wanted thing and every place.
export function catalogue(rows, filigrees, more = []) {
  const byKey = new Map();
  const quests = new Map();
  const packs = new Set();
  for (const [kind, list] of Object.entries(rows)) {
    for (const r of list) {
      byKey.set(nameKey(r.n), { kind, row: r });
      const o = r.o || {};
      if (o.p) packs.add(o.p);
      if (o.q && (o.s === 'quest' || o.s === 'raid')) {
        const known = quests.get(o.q);
        quests.set(o.q, { pack: o.p || (known && known.pack) || '', raid: isRaid(o) || !!(known && known.raid) });
      }
    }
  }
  for (const { n, a } of more) {
    // favor.json writes some ToEE nodes in full, the drop texts never do
    const name = String(n).replace(/^Temple of Elemental Evil: /, 'ToEE: ');
    if (!quests.has(name)) quests.set(name, { pack: a === 'Free to Play' ? '' : a || '', raid: false, listed: true });
  }
  // longest first, so that "Legendary X" is read before "X"
  const questNames = [...quests.keys()].sort((a, b) => b.length - a.length).map((q) => [q, boundary(q)]);
  const packNames = [...packs].filter((p) => p !== 'Free to Play').map((p) => [p, boundary(p.replace(/^The /, ''))]);
  return { byKey, quests, packs, questNames, packNames, filigrees: filigrees || { generations: {}, names: {} } };
}

const place = (type, name, pack, raid = false) => ({ key: type + ':' + name, type, place: name, pack: pack || '', raid: raid || type === 'raid' });

// A name followed by "saga" ("The Haunting of Saltmarsh (Epic) saga end reward") is the saga's reward, no quest to run.
const SAGA = /^(?:\s*\([^)]*\))?:?\s+saga\b/i;
// A quest no item carries is read only where a list of the text starts: "Terminal Delirium" is not "Delirium".
const LISTED = /(?:^|[,;:]|\band|\bor)\s*$/;

// The quests (else the packs) the game's drop text names.
function named(cat, text) {
  const out = [];
  let rest = text;
  for (const [q, rx] of cat.questNames) {
    const hit = rx.exec(rest);
    if (!hit) continue;
    const before = rest.slice(0, hit.index), after = rest.slice(hit.index + hit[0].length);
    if (cat.quests.get(q).listed && !LISTED.test(before)) continue;
    rest = before + ' ' + after;
    if (SAGA.test(after)) continue;
    const info = cat.quests.get(q);
    out.push(place(info.raid ? 'raid' : 'quest', q, info.pack));
  }
  if (!out.length) for (const [p, rx] of cat.packNames) if (rx.test(text)) out.push(place('pack', p, p));
  return out;
}

// Every place a catalogued thing comes from; one "unknown" place when the data names none.
export function sourcesOf(cat, entry) {
  const unknown = [place('unknown', '', '')];
  if (!entry) return unknown;
  const { kind, row } = entry;
  if (kind === 'filigree') {
    const out = [];
    for (const g of cat.filigrees.names[row.n] || []) {
      const gen = cat.filigrees.generations[g] || {};
      if (gen.thread) out.push(place('exchange', 'Thread of Fate', '', true));
      for (const p of gen.packs || []) out.push(p === 'Events' ? place('event', 'Seasonal events', '') : place('pack', p, p));
    }
    return out.length ? dedupe(out) : unknown;
  }
  const o = row.o || {};
  const text = o.d || '';
  const head = text.split(/[,;]/)[0].trim();
  if (o.s === 'craft' || o.s === 'exchange' || o.s === 'reward') return [place(o.s, head, o.p, isRaid(o))];
  if (o.s === 'event') return [place('event', head, o.p, isRaid(o))];
  if (o.s === 'store') return [place('store', 'DDO Store', '')];
  const out = [];
  if (o.q) out.push(place(isRaid(o) ? 'raid' : 'quest', o.q, o.p));
  out.push(...named(cat, text));
  if (!out.length && o.p) out.push(place('pack', o.p, o.p, isRaid(o)));
  // a text that names no quest we know is still a place to read, never "source not known"
  if (!out.length && head) out.push(place(isRaid(o) ? 'raid' : 'quest', /\bversion of\b/i.test(head) ? '' : head, ''));
  return out.length ? dedupe(out) : unknown;
}

function dedupe(sources) {
  const seen = new Map();
  for (const s of sources) if (!seen.has(s.place)) seen.set(s.place, s);
  return [...seen.values()];
}

export const isHidden = (s, hideRaids, notOwned) => (hideRaids && s.raid) || (!!s.pack && notOwned.has(s.pack));

// Ported from routeSources: one source per thing. Of the sources of the best rank: a place already on the run, then a
// pack already on the run, then the place that holds the most of what is left to place, then the name.
export function route(things) {
  const routed = new Map();
  const open = new Map();
  for (const [key, sources] of things) {
    const rank = Math.min(...sources.map((s) => RANK[s.type]));
    const pool = sources.filter((s) => RANK[s.type] === rank);
    if (pool.length === 1) routed.set(key, pool[0]);
    else open.set(key, pool);
  }
  const going = new Set([...routed.values()].map((s) => s.key));
  const goingPacks = new Set([...routed.values()].map((s) => s.pack).filter(Boolean));
  while (open.size) {
    const counts = new Map();
    for (const pool of open.values()) {
      for (const s of pool) counts.set(s.key, { s, n: (counts.get(s.key)?.n || 0) + 1 });
    }
    const [pick] = [...counts.values()].sort((a, b) => going.has(b.s.key) - going.has(a.s.key)
      || goingPacks.has(b.s.pack) - goingPacks.has(a.s.pack) || b.n - a.n || collator.compare(a.s.place, b.s.place));
    going.add(pick.s.key);
    if (pick.s.pack) goingPacks.add(pick.s.pack);
    for (const [key, pool] of open) {
      const there = pool.find((s) => s.key === pick.s.key);
      if (there) { routed.set(key, there); open.delete(key); }
    }
  }
  return routed;
}

// The stored order laid over the default one: what is gone is dropped, what is new goes before the item it precedes by
// default.
export function arrangeInOrder(defaultOrder, stored) {
  const present = new Set(defaultOrder);
  const out = [...new Set(stored || [])].filter((x) => present.has(x));
  const placed = new Set(out);
  defaultOrder.forEach((item, i) => {
    if (placed.has(item)) return;
    const after = defaultOrder.slice(i + 1).find((later) => placed.has(later));
    out.splice(after === undefined ? out.length : out.indexOf(after), 0, item);
    placed.add(item);
  });
  return out;
}

// `keys` with `key` moved by `step` places, or before the key `step` names (drag and drop).
export function move(keys, key, step) {
  const out = keys.slice();
  const from = out.indexOf(key);
  if (from < 0 || step === key) return out;
  let to = typeof step === 'number' ? from + step : out.indexOf(step);
  if (to < 0 || to >= out.length) return out;
  out.splice(from, 1);
  out.splice(to, 0, key);
  return out;
}

// {sections: [{key, pack, type, stops: [{key, type, place, raid, rows}]}], hidden, owned, total, left, packs}
// things: [{name, n}]; found, owned: sets of nameKey; order: {sections: [key], stops: [key]}.
export function buildPlan(cat, { things, found = new Set(), owned = new Set(), hideRaids = false, notOwned = new Set(), order = {} }) {
  const rows = new Map();
  for (const thing of things) {
    const key = nameKey(thing.name);
    if (!key) continue;
    const had = rows.get(key);
    if (had) { had.n += thing.n || 1; continue; }
    const entry = cat.byKey.get(key);
    const sources = sourcesOf(cat, entry);
    rows.set(key, {
      key, sources, n: thing.n || 1, name: entry ? entry.row.n : String(thing.name).trim(), kind: entry ? entry.kind : null,
      level: entry && entry.row.l || null, how: (entry && entry.row.o && entry.row.o.d) || '', found: found.has(key),
    });
  }
  const packs = new Set();
  const hidden = [], mine = [], wanted = new Map();
  for (const row of rows.values()) {
    for (const s of row.sources) if (s.pack && s.pack !== 'Free to Play') packs.add(s.pack);
    if (owned.has(row.key)) { mine.push(row); continue; }
    const shown = row.sources.filter((s) => !isHidden(s, hideRaids, notOwned));
    if (shown.length) wanted.set(row.key, shown);
    else hidden.push(row);
  }
  // planned around everything wanted, found or not: ticking never moves anything
  const routed = route(wanted);
  const stops = new Map();
  for (const [key, source] of routed) {
    const row = rows.get(key);
    let stop = stops.get(source.key);
    if (!stop) stops.set(source.key, stop = { key: source.key, type: source.type, place: source.place, pack: source.pack, raid: source.raid, rows: [] });
    stop.raid = stop.raid || source.raid;
    row.also = row.sources.filter((s) => s.key !== source.key && s.place).map((s) => s.place);
    stop.rows.push(row);
  }
  const sections = new Map();
  for (const stop of stops.values()) {
    const rank = RANK[stop.type];
    const other = rank === 0 && stop.pack ? '' : stop.type === 'exchange' ? 'craft' : OTHER.includes(stop.type) ? stop.type : 'nopack';
    const key = other ? 's:' + other : 'p:' + stop.pack;
    let section = sections.get(key);
    if (!section) sections.set(key, section = { key, pack: other ? '' : stop.pack, type: other || 'pack', stops: [] });
    section.stops.push(stop);
  }
  const most = (section) => Math.max(...section.stops.map((s) => s.rows.length));
  const count = (section) => section.stops.reduce((n, s) => n + s.rows.length, 0);
  const tail = (s) => (s.type === 'pack' ? 0 : s.type === 'nopack' ? 1 : 2 + OTHER.indexOf(s.type));
  const byDefault = [...sections.values()].sort((a, b) => tail(a) - tail(b) || most(b) - most(a) || count(b) - count(a) || collator.compare(a.pack, b.pack));
  const sorted = arrangeInOrder(byDefault.map((s) => s.key), order.sections).map((k) => sections.get(k));
  for (const section of sorted) {
    const list = section.stops.sort((a, b) => b.rows.length - a.rows.length || collator.compare(a.place, b.place));
    section.stops = arrangeInOrder(list.map((s) => s.key), order.stops).map((k) => stops.get(k));
    for (const stop of section.stops) stop.rows.sort((a, b) => collator.compare(a.name, b.name));
  }
  return {
    sections: sorted, hidden, owned: mine, packs: [...packs].sort(collator.compare),
    total: rows.size, left: [...rows.values()].filter((r) => !r.found && !owned.has(r.key)).length,
  };
}

// --------------------------------------------------------------------------- a pasted list

// Names from pasted text, one a line: {name, n}. When some lines are bulleted (our own copy, most chat lists), only
// those count, so that headings are not taken for gear.
export function parseList(text) {
  let lines = String(text).split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  const bullet = /^(?:[-*•]|\d+[.)])\s+/;
  if (lines.some((l) => bullet.test(l))) lines = lines.filter((l) => bullet.test(l));
  return lines.map((line) => {
    let name = line.replace(bullet, '').replace(/\\([\\*_~`|>])/g, '$1').replace(/\s*\(ML \d+\)$/i, '');
    // "1x Name", "Ring: Name", "Main hand: 2 x Name": the count and the slot are not part of the name
    let n = 0;
    for (let before; before !== name;) {
      before = name;
      name = name.replace(SLOT, '').replace(/^(\d{1,3})\s?[x\u00d7]\s+/i, (all, count) => { n = Number(count); return ''; });
    }
    const count = /\s+x\s?(\d{1,3})$/i.exec(name);
    if (count) name = name.slice(0, count.index);
    return { name: name.trim(), n: (count ? Number(count[1]) : n) || 1 };
  }).filter((x) => x.name);
}

// The slot names build planners and chat lists put before an item. A filigree's set name is never one of them.
const SLOT = /^(?:main[ -]?hand|off[ -]?hand|weapon(?: [12])?|ring(?: [12])?|helm(?:et)?|head|goggles|eyes?|necklace|neck|cloak|back|armou?r|body|bracers?|wrists?|gloves?|hands?|belt|waist|boots?|feet|trinket|quiver)\s*:\s*/i;

const pairs = (text) => {
  const out = new Set();
  for (let i = 0; i < text.length - 1; i++) out.add(text.slice(i, i + 2));
  return out;
};

// The catalogued names nearest to one that was not found: by the letter pairs they share, and by whole words.
export function closest(cat, name, limit = 3) {
  const key = nameKey(name);
  const mine = pairs(key);
  const terms = key.split(' ').filter((w) => w.length > 2);
  const out = [];
  for (const [other, entry] of cat.byKey) {
    let shared = 0;
    const theirs = pairs(other);
    for (const p of theirs) if (mine.has(p)) shared++;
    const likeness = (2 * shared) / (mine.size + theirs.size || 1);
    const held = (terms.length && terms.every((w) => other.includes(w))) || (other.length > 6 && key.includes(other)) ? 1 : 0;
    if (likeness >= 0.6 || held) out.push([held + likeness, entry.row.n]);
  }
  return out.sort((a, b) => b[0] - a[0] || collator.compare(a[1], b[1])).slice(0, limit).map((x) => x[1]);
}

// --------------------------------------------------------------------------- text to copy

const rowText = (row, words) => `${row.name}${row.n > 1 ? ' x' + row.n : ''}${row.level ? ` (${words.level(row.level)})` : ''}`;

// The blocks of what is left to get, one per stop: {section, title, raid, lines}.
function blocks(plan, words) {
  const out = [];
  for (const section of plan.sections) {
    for (const stop of section.stops) {
      const rows = stop.rows.filter((r) => !r.found);
      if (rows.length) out.push({ section: words.section(section), title: words.stop(stop), lines: rows.map((r) => rowText(r, words)) });
    }
  }
  const rest = plan.hidden.filter((r) => !r.found);
  if (rest.length) out.push({ section: words.hidden, title: '', lines: rest.map((r) => rowText(r, words)) });
  return out;
}

export function toText(plan, title, words) {
  const out = [title];
  let section = null;
  for (const b of blocks(plan, words)) {
    if (b.section !== section) out.push('', `== ${b.section} ==`);
    section = b.section;
    if (b.title) out.push(b.title);
    out.push(...b.lines.map((l) => '- ' + l));
  }
  return out.join('\n');
}

const md = (s) => s.replace(/[\\*_~`|>]/g, '\\$&');

// Joins blocks of lines into messages of `limit` characters at most: a block is kept together when it fits, a single
// line longer than a message is cut.
export function splitMessages(chunks, limit = DISCORD_LIMIT) {
  const out = [];
  let msg = '';
  const add = (text) => {
    if (!msg) msg = text;
    else if (msg.length + 1 + text.length <= limit) msg += '\n' + text;
    else { out.push(msg); msg = text; }
  };
  for (const lines of chunks) {
    const whole = lines.join('\n');
    if (whole.length <= limit) add(whole);
    else for (const line of lines) for (let i = 0; i < line.length; i += limit) add(line.slice(i, i + limit));
  }
  if (msg) out.push(msg);
  return out;
}

export function toDiscord(plan, title, words, limit = DISCORD_LIMIT) {
  let section = null;
  const chunks = [[`**${md(title)}**`]];
  for (const b of blocks(plan, words)) {
    const lines = [];
    if (b.section !== section) lines.push(`__**${md(b.section)}**__`);
    section = b.section;
    if (b.title) lines.push(`*${md(b.title)}*`);
    lines.push(...b.lines.map((l) => '- ' + md(l)));
    chunks.push(lines);
  }
  return splitMessages(chunks, limit);
}

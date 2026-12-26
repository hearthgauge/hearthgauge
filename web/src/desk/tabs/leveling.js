// The Leveling tab: the 36 levels as a drawing that says what holds the build back at each one, the weak stretches,
// and the stored gear set of a level range with a button that puts it on. The levels come from POST /v1/report with
// leveling on (docs/bench.md "Level by level"): they do not depend on the worn gear, so they are asked once per build
// and fighting style.
import { t } from '../../i18n.js';
import { registerTab } from '../registry.js';
import { h, ev, slotLabel, SLOT_ORDER } from '../ui.js';
import * as fmt from '../format.js';
import { createPasses, resolveSiteKey } from '../../pass.js';
import { loadSite } from '../../chrome.js';
import { askReading, leftNote, loadLimits, readingKey } from '../levels.js';
import { keyOf } from '../session.js';
import { sameGear, stable } from '../address.js';
import { craftedNote, flagWords, setTitle } from '../slot/words.js';
import { drawing, fold, hatched, heavyTab, line, linear, loader, part, progress, rect, scroll, text, whisker, widthOf, wireSlow } from '../charts.js';

const LAST = 36;

// ---------------------------------------------------------------- reading the levels

export const letter = (k) => (k ? t('lv.letter.' + k) : '');
const what = (k) => (k ? t('level.what.' + k) : '');
const why = (k) => (k ? t('level.why.' + k) : '');
const zoneName = (a, b) => (a === b ? t('lv.zone_one', { a }) : t('lv.zone', { a, b }));
export const weakZones = (lv) => (lv.deadZones || []).filter((z) => !z.masked && z.levels).map((z) => ({ from: z.levels[0], to: z.levels[1], driver: z.driver }));

// The leveling block of a report as the tab reads it: one row per level, in order.
export function readReport(b) {
  const n = (v) => (Number.isFinite(v) ? v : null);
  return {
    status: (b && b.status) || 'not_rated', reason: (b && b.reason) || '', notes: (b && b.notes) || [], g: (b && b.G) || null,
    deadZones: (b && b.dead_zones) || [],
    rows: ((b && b.levels) || []).map((r) => {
      const s = r.S_final || {};
      return { level: r.level, value: n(s.value), lo: n(s.lo), hi: n(s.hi), driver: r.driver || null, masked: r.masked === true, interpolated: r.interpolated === true, reason: r.reason || '' };
    }).sort((x, y) => x.level - y.level),
  };
}

// [{from, to, driver, alone}] of the neighbouring levels held back by the same thing; a level without its own
// reading (hidden, or estimated) ends a run. alone: a single level whose neighbours are not runs either.
export function runs(rows) {
  const out = [];
  for (const r of rows) {
    const k = r.masked ? null : r.driver;
    const last = out[out.length - 1];
    if (k && last && last.driver === k && last.to === r.level - 1) last.to = r.level;
    else if (k) out.push({ from: r.level, to: r.level, driver: k });
  }
  for (const [i, r] of out.entries()) r.alone = r.to === r.from && [out[i - 1], out[i + 1]].every((n) => !n || n.to === n.from || Math.abs(n.from - r.to) > 2 && Math.abs(r.from - n.to) > 2);
  return out;
}

// "14 to 20 and 22"
const spans = (list) => {
  const words = list.map((r) => (r.from === r.to ? String(r.from) : t('lv.span', { a: r.from, b: r.to })));
  return words.length > 1 ? words.slice(0, -1).join(', ') + ' ' + t('lv.and') + ' ' + words[words.length - 1] : words[0];
};

// What holds back inside a weak stretch, read level by level: the stretch's own driver does not hold at every level.
export function zoneWhy(lv, z) {
  const inside = lv.rows.filter((r) => r.level >= z.from && r.level <= z.to && !r.masked && r.driver);
  const count = (k) => inside.filter((r) => r.driver === k).length;
  const kinds = [...new Set(inside.map((r) => r.driver))].sort((a, b) => count(b) - count(a) || (b === z.driver) - (a === z.driver));
  if (kinds.length < 2) return why(kinds[0] || z.driver);
  const at = runs(inside);
  return [t('lv.mostly', { why: why(kinds[0]) }), ...kinds.slice(1).map((k) => {
    const list = at.filter((r) => r.driver === k);
    return t(list.length === 1 && list[0].from === list[0].to ? 'lv.at_one' : 'lv.at', { why: why(k), levels: spans(list) });
  })].join('; ');
}

export function levelDrawing(lv, width, summary) {
  const left = 30, right = 4, top = 22, bottom = 150;
  const step = (width - left - right) / LAST;
  const x = (level) => left + (level - 1) * step;
  const hi = Math.max(20, ...lv.rows.map((r) => r.hi ?? r.value ?? 0));
  const max = Math.min(100, Math.ceil(hi / 20) * 20);
  const y = linear(0, max, bottom, top);
  const grid = [];
  for (let v = 0; v <= max; v += max > 60 ? 25 : 20) grid.push(line(left, y(v), width - right, y(v), v ? 'ch-grid' : 'ch-axis'), text(left - 5, y(v) + 4, String(v), 'ch-tl', 'end'));
  const shown = width < 420 ? [1, 6, 11, 16, 21, 26, 31, 36] : [1, 4, 8, 12, 16, 20, 24, 28, 32, 36];
  return drawing(width, 196, t('lv.drawing_label', { summary }),
    weakZones(lv).map((z) => [rect(x(z.from), top - 4, (z.to - z.from + 1) * step, bottom - top + 4, 'ch-weak'), line(x(z.from) + 1, 12, x(z.to + 1) - 1, 12, 'ch-weakline')]),
    grid,
    lv.rows.map((r) => {
      const at = x(r.level), w = Math.max(3, step - 2);
      // no figure: a short stub with a question mark, never a full-height bar that reads as a high score
      if (r.masked || r.value === null) return h('g', null, hatched(at + 1, bottom - 8, w, 8, 'lv-masked'), text(at + step / 2, bottom - 12, '?', 'ch-tl', 'middle'));
      return h('g', null, rect(at + 1, y(r.value), w, bottom - y(r.value), r.interpolated ? 'ch-fill2' : 'ch-fill'),
        r.lo === null || r.hi === null ? null : h('g', { class: 'ch-wh' }, line(at + step / 2, y(r.lo), at + step / 2, y(r.hi), '')),
        step >= 10 ? text(at + step / 2, bottom + 14, letter(r.driver), 'ch-lab lv-k', 'middle') : null);
    }),
    // too narrow for a letter under each bar: one letter for each run of levels held back by the same thing
    step >= 10 ? null : runs(lv.rows).map((r) => h('g', { class: 'ch-wh' },
      line(x(r.from) + 1, bottom + 5, x(r.to + 1) - 1, bottom + 5, ''), r.to > r.from || r.alone ? text((x(r.from) + x(r.to + 1)) / 2, bottom + 18, letter(r.driver), 'ch-lab lv-k', 'middle') : null)),
    shown.map((n) => text(x(n) + step / 2, bottom + 34, String(n), 'ch-tl', 'middle')));
}

function levelTable(lv) {
  return scroll(t('lv.drawing'), h('table', { class: 'hv-t wrap' }, h('caption', { class: 'vh' }, t('lv.drawing')),
    h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('lv.col.level')), h('th', { scope: 'col', class: 'n' }, t('lv.col.index')), h('th', { scope: 'col', class: 'n' }, t('lv.col.range')), h('th', { scope: 'col' }, t('lv.col.holds')))),
    h('tbody', null, lv.rows.map((r) => h('tr', null, h('th', { scope: 'row' }, String(r.level)),
      h('td', { class: 'n v' }, r.value === null ? t('lv.hidden') : fmt.num(r.value)),
      h('td', { class: 'n' }, r.value === null || r.lo === null ? '' : fmt.num(r.lo) + ' – ' + fmt.num(r.hi)),
      h('td', null, r.value === null ? r.reason : [letter(r.driver) + ': ' + what(r.driver), r.interpolated ? h('small', null, t('lv.between')) : null]))))));
}

export function levelsView(lv, width) {
  if (lv.status !== 'computed') return h('p', { class: 'lv-nr' }, lv.reason || t('level.none'));
  const zones = weakZones(lv);
  const summary = zones.length ? t('lv.weak') + ': ' + zones.map((z) => zoneName(z.from, z.to) + ' (' + zoneWhy(lv, z) + ')').join('; ') + '.' : t('lv.noweak');
  const used = [...new Set(lv.rows.filter((r) => !r.masked && r.driver).map((r) => r.driver))].sort();
  const g = lv.g;
  const swatch = (node) => h('svg', { class: 'ch', width: 18, height: 12, viewBox: '0 0 18 12', 'aria-hidden': 'true' }, node);
  return h('div', { class: 'lv-levels' },
    g && g.value !== null ? h('p', { class: 'hv-answer' }, t('lv.overall', { v: fmt.num(g.value), lo: fmt.num(g.lo), hi: fmt.num(g.hi) }), ' ', ev(g.evidence)) : null,
    part(t('lv.weak'), zones.length ? h('ul', { class: 'hv-list' }, zones.map((z) => h('li', null, h('b', null, zoneName(z.from, z.to)), ': ' + zoneWhy(lv, z)))) : h('p', null, t('lv.noweak'))),
    part(t('lv.drawing'), levelDrawing(lv, width, summary),
      h('ul', { class: 'hv-legend' }, used.map((k) => h('li', null, h('b', null, letter(k)), what(k)))),
      h('ul', { class: 'hv-legend' },
        h('li', null, swatch(rect(4, 1, 8, 11, 'ch-fill')), t('lv.leg_bar')),
        h('li', null, swatch(h('g', { class: 'ch-wh' }, line(9, 1, 9, 11, ''))), t('lv.leg_range')),
        zones.length ? h('li', null, swatch([rect(0, 3, 18, 9, 'ch-weak'), line(0, 2, 18, 2, 'ch-weakline')]), t('lv.leg_weak')) : null,
        lv.rows.some((r) => r.masked) ? h('li', null, swatch(hatched(4, 4, 8, 8)), t('lv.leg_masked')) : null,
        lv.rows.some((r) => r.interpolated) ? h('li', null, swatch(rect(4, 1, 8, 10, 'ch-fill2')), t('lv.leg_between')) : null),
      fold('lv-table', t('hv.asdrawing'), levelTable(lv))),
    lv.notes.length ? fold('lv-notes', t('hv.notes'), h('ul', { class: 'hv-notes' }, lv.notes.map((n) => h('li', null, n)))) : null);
}

// ---------------------------------------------------------------- stored gear sets

// [{from, to}] of the sets of a style, in order.
export function bands(rows) {
  const seen = new Map();
  for (const r of rows) seen.set(r.levels.join('-'), { from: r.levels[0], to: r.levels[1] });
  return [...seen.values()].sort((a, b) => a.from - b.from || a.to - b.to);
}
export const bandFor = (list, level) => list.find((b) => level >= b.from && level <= b.to) || list[list.length - 1] || null;

function setCard(row, i, ctx, note) {
  const worn = !!ctx.store.gear && sameGear(ctx.store.gear, row.gear);
  const items = SLOT_ORDER.filter((s) => row.gear.slots[s]).map((s) => h('li', null, h('b', null, slotLabel(s)), h('span', null, row.gear.slots[s].item)));
  const n = row.gear.weapon_filigrees.length + row.gear.artifact_filigrees.length;
  return h('article', { class: 'lv-set' },
    h('h4', null, setTitle(row)),
    row.reference ? h('p', { class: 'hint' }, t('lv.ref', { ref: row.reference }), row.current === false ? ' ' + t('lv.old') : null) : null,
    h('ul', { class: 'lv-items', 'aria-label': t('lv.items') }, items, n ? h('li', null, h('b', null, slotLabel('Filigrees')), h('span', null, t('lv.filigrees', { n }))) : null),
    flagWords(row.flags).length ? h('ul', { class: 'hv-notes hint' }, flagWords(row.flags).map((f) => h('li', null, f))) : null,
    h('div', { class: 'lv-act' },
      h('button', { type: 'button', class: 'key', 'data-put': i, 'data-k': 'put:' + i, 'aria-label': t('lv.put_label', { aim: row.aim, a: row.levels[0], b: row.levels[1] }), 'aria-disabled': worn ? 'true' : false }, t('lv.put')),
      h('span', { role: 'status' }, note === i ? t('lv.put_done') : worn ? t('lv.worn') : '')));
}

export function gearView(sets, band, ctx, note) {
  if (sets === null) return part(t('lv.gear'), h('p', null, t('lv.nodata')));
  if (!sets) return part(t('lv.gear'), h('p', null, t('desk.computing')));
  const list = bands(sets.rows);
  const rows = band ? sets.rows.map((r, i) => [r, i]).filter(([r]) => r.levels[0] === band.from && r.levels[1] === band.to) : [];
  return part(t('lv.gear'),
    h('p', { class: 'hint' }, t('lv.gear_intro', { style: /^\S+ [A-Z]/.test(sets.label) ? sets.label : sets.label.charAt(0).toLowerCase() + sets.label.slice(1) })),
    h('div', { class: 'lv-bands', role: 'group', 'aria-label': t('lv.band') }, list.map((b) => h('button', { type: 'button', class: 'key', 'aria-pressed': band && b.from === band.from && b.to === band.to ? 'true' : 'false', 'data-band': b.from + '-' + b.to, 'data-k': 'band:' + b.from + '-' + b.to },
      b.from === b.to ? String(b.from) : t('lv.band_name', { a: b.from, b: b.to })))),
    craftedNote(sets.rows),
    rows.length ? h('div', { class: 'hv-two' }, rows.map(([r, i]) => setCard(r, i, ctx, note))) : h('p', null, t('lv.noset')));
}

// What is assumed past the level of the file; null for a file that has all its levels.
export const pastNote = (level) => (level < LAST ? t(level < 20 ? 'lv.past_heroic' : 'lv.past', { level, next: level + 1 }) : null);

// ---------------------------------------------------------------- asking

let passes = null, site = null;
async function connection(service) {
  if (service && service.passes) return service;
  if (!passes) {
    site = await loadSite();
    passes = createPasses({ apiBase: site.apiBase, siteKey: resolveSiteKey(site, location.hostname), getContainer: () => document.getElementById('pass-box') });
  }
  return { apiBase: site.apiBase, passes };
}

async function askLevels(source, engine, service, signal) {
  // an example as published already holds its 36 levels: nothing is asked for it
  if (source.kind === 'example' && !engine) {
    const res = await fetch(new URL(`../../samples/${encodeURIComponent(source.id)}.json`, import.meta.url), { signal });
    const stored = res.ok ? (await res.json()).leveling : null;
    if (stored && stored.status === 'computed') return readReport(stored);
  }
  let bytes = source.bytes;
  if (!bytes) {
    const res = await fetch(new URL(`../../samples/${encodeURIComponent(source.id)}.DDOBuild`, import.meta.url), { signal });
    if (!res.ok) throw new Error('sample');
    bytes = new Uint8Array(await res.arrayBuffer());
  }
  const c = await connection(service);
  loadLimits(c.apiBase);
  const out = await askReading(readingKey(keyOf(source), engine), bytes, engine, c);
  return readReport(out.report.leveling);
}

// The server reads only a few builds an hour: a tab passed over with the arrow keys asks for none.
const SETTLE_MS = 600;
const settle = () => new Promise((ok) => setTimeout(ok, SETTLE_MS));

const hasFile = (source) => source && (source.kind === 'file' || source.kind === 'example');
const slow = loader();
const read = new Map();             // key -> levels: the server allows a few builds an hour, a build is read once
const sets = new Map();             // style -> document, null when this copy has none, undefined while it loads
let chosen = null, chosenFor = '', note = -1, noteFor = null;

function setsOf(style, ctx) {
  if (!sets.has(style)) {
    sets.set(style, undefined);
    fetch(new URL(`../../../data/gearsets-${encodeURIComponent(style)}.json`, import.meta.url))
      .then((r) => (r.ok ? r.json() : null), () => null).catch(() => null)
      .then((d) => { sets.set(style, d && Array.isArray(d.rows) ? d : null); ctx.refresh(); });
  }
  return sets.get(style);
}

function view(ctx, node) {
  const store = ctx.store, doc = ctx.doc, source = store.source;
  if (!doc || !source) return null;
  const engine = store.work.engine || null;
  let levels;
  if (hasFile(source)) {
    const key = stable({ kind: source.kind, id: source.id || '', name: source.name || '', size: source.bytes ? source.bytes.length : 0, engine });
    const s = slow.sync(key, async (signal) => {
      if (!read.has(key)) {
        await settle();
        if (node.hidden || !node.isConnected) slow.retry();          // left already: ask when the tab is shown again
        if (signal.aborted || node.hidden || !node.isConnected) throw new DOMException('left', 'AbortError');
        read.set(key, await askLevels(source, engine, ctx.service, signal));
      }
      return read.get(key);
    }, () => ctx.refresh());
    const near = leftNote();
    levels = [near ? h('p', { class: 'hint' }, near) : null, progress(s, t('lv.what')), s.doc && s.docKey === key ? levelsView(s.doc, widthOf(node, 760)) : null];
  } else levels = h('p', null, t(source.kind === 'new' ? 'desk.ch.lv.new' : 'lv.nofile'));
  const asOpened = store.work.character && hasFile(source) ? h('p', { class: 'hint' }, t('desk.ch.lv.opened')) : null;
  const style = doc.build.engine.value;
  const set = setsOf(style, ctx);
  const own = style + ':' + doc.build.level + ':' + (source.id || source.name);
  if (own !== chosenFor) { chosenFor = own; chosen = null; note = -1; }
  const band = set ? (chosen || bandFor(bands(set.rows), doc.build.level)) : null;
  // the word "worn" belongs to the change that was just made: another change takes it away
  if (note >= 0 && noteFor !== store.work && set) { if (!set.rows[note] || !sameGear(store.gear, set.rows[note].gear)) note = -1; }
  const level = Number(doc.build.level) || LAST;
  return h('div', { class: 'lv' }, h('p', { class: 'hint' }, t('lv.intro')), level < LAST && hasFile(source) ? h('p', { class: 'hint' }, pastNote(level)) : null, asOpened, levels, gearView(set, band, ctx, note));
}

function wire(node, ctx) {
  wireSlow(slow)(node, ctx);
  node.addEventListener('click', (e) => {
    const b = e.target.closest('button[data-band], button[data-put]');
    if (!b) return;
    const c = ctx();
    if (b.dataset.band) {
      const [from, to] = b.dataset.band.split('-').map(Number);
      chosen = { from, to }; note = -1;
    } else {
      const set = sets.get(c.doc.build.engine.value);
      const row = set && set.rows[Number(b.dataset.put)];
      if (!row || b.getAttribute('aria-disabled')) return;
      note = Number(b.dataset.put);
      c.store.setGear(row.gear);
      noteFor = c.store.work;
    }
    c.refresh();
  });
}

registerTab({ key: 'leveling', label: 'desk.tab.leveling', ...heavyTab('leveling', view, wire) });

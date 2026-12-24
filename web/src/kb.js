// Library (/kb, shell kb.html): the community builds, forum threads and documents we know, searchable in the browser.
//   - three lists, one search box, filters that fit the list; the address holds the whole state, so a search can be bookmarked and shared;
//   - a build row says what it is, where it stands among builds of its style (with the interval), how it levels and how far it solos: no position
//     number, no "best"; sorting by damage is offered only inside one style, because an index means nothing across styles;
//   - a thread or a document is our own short summary and a link: the text stays on its site;
//   - every string of the data is set as a text node by the vdom, never as markup, and only https links are followed.
import { bootChrome } from './chrome.js';
import { t } from './i18n.js';
import { h, toDOM } from './vdom.js';
import { getKbIndex, getKbMeta, getKbStyles, getKbThreads, getKbDocuments } from './api.js';
import { createIndex, search, facets } from './library_search.js';
import { bandText, coarse } from './verdict.js';

export const TABS = ['builds', 'threads', 'documents'];
export const PAGE = 40;
const SORTS = { builds: ['relevance', 'newest', 'leveling', 'reaper', 'damage', 'name'], threads: ['relevance', 'newest', 'replies'], documents: ['relevance', 'name'] };
const safeHttps = (u) => (typeof u === 'string' && /^https:\/\/[^\s]+$/.test(u) ? u : '');
const slug = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');

// ---- state <-> address. Unknown values are dropped, long ones cut: the address is input like any other.
export function readState(qs) {
  const p = new URLSearchParams(qs || '');
  const get = (k) => (p.get(k) || '').slice(0, 120).trim();
  const tab = TABS.includes(get('tab')) ? get('tab') : 'builds';
  const sort = SORTS[tab].includes(get('sort')) ? get('sort') : '';
  return { q: get('q'), tab, style: get('style'), cls: get('class'), race: get('race'), kind: get('kind'), good: ['leveling', 'reaper'].includes(get('good')) ? get('good') : '', now: get('now') === '1', sort };
}
export function writeState(s) {
  const p = new URLSearchParams();
  if (s.tab !== 'builds') p.set('tab', s.tab);
  for (const [k, v] of [['q', s.q], ['style', s.style], ['class', s.cls], ['race', s.race], ['kind', s.kind], ['good', s.tab === 'builds' ? s.good : ''], ['now', s.now ? '1' : ''], ['sort', s.sort]]) if (v) p.set(k, v);
  const out = p.toString();
  return out ? '?' + out : '';
}
export function queryOf(s, kinds = []) {
  const kind = s.tab === 'threads' && s.kind ? kinds.filter((k) => slug(k) === slug(s.kind)) : [];
  return { text: s.q, sort: s.sort === 'damage' && !s.style ? undefined : s.sort || (s.tab === 'builds' && s.good && !s.q ? s.good : undefined),
    filters: { classes: s.cls || null, races: s.race || null, styles: s.tab === 'documents' ? null : s.style || null, kind: s.tab === 'threads' && s.kind ? (kind.length ? kind : [s.kind]) : null,
      goodAtLeveling: s.tab === 'builds' && s.good === 'leveling', soloReaper: s.tab === 'builds' && s.good === 'reaper', currentBalance: s.now } };
}

// The rows on screen. Without a search or a chosen order, builds that carry figures come before those that have none (each part newest first).
export function pageOf(found, s, limit) {
  let rows = found.rows;
  if (s.tab === 'builds' && !s.q && !s.sort && !s.good) rows = [...rows.filter((r) => r.figures && r.figures.damage), ...rows.filter((r) => !(r.figures && r.figures.damage))];
  return { total: found.total, rows: rows.slice(0, limit) };
}

// What Back and Forward bring back: the state from the address, the number of rows that were on screen and where the page was scrolled.
// A history entry that is not ours (null, or a limit that is not a whole number) gives the first page at the top; a huge limit is cut.
export function restoreState(qs, saved) {
  const own = saved && Number.isInteger(saved.limit) && saved.limit > 0 ? saved : null;
  return { s: readState(qs), limit: own ? Math.min(2000, own.limit) : PAGE, y: own && Number.isFinite(saved.y) && saved.y > 0 ? saved.y : 0 };
}

// ---- rows
// The axis of each style, shared by every row of that style: the ends of its own library builds on a logarithmic scale.
export function styleAxes(styles) {
  const out = {};
  for (const [key, s] of Object.entries((styles && styles.styles) || {})) {
    if (!s.placeable) continue;
    const v = s.builds.flatMap((b) => [b.lo ?? b.value, b.value, b.hi ?? b.value]).filter((x) => x > 0).map(Math.log);
    if (v.length && Math.max(...v) > Math.min(...v)) out[key] = { min: Math.min(...v), max: Math.max(...v), n: s.builds.length };
  }
  return out;
}
export function miniNode(row, axes) {
  const d = row.figures && row.figures.damage;
  const a = axes[row.style];
  if (!d || !a || !(d.value > 0)) return h('span', { class: 'mini mini-none' }, d ? t('lib.few') : row.style && row.figures ? t('lib.why.role') : '');
  const at = (x) => Math.min(98, Math.max(2, 2 + 96 * (Math.log(x) - a.min) / (a.max - a.min)));
  const lo = at(d.lo || d.value), hi = at(d.hi || d.value), x = at(d.value);
  const third = ['lower', 'middle', 'upper'][Math.min(2, Math.floor((x - 2) / 32))];
  return h('span', { class: 'mini' }, h('svg', { viewBox: '0 0 100 20', preserveAspectRatio: 'none', role: 'img', 'aria-label': t('lib.mini.' + third) },
    h('rect', { class: 'mini-range', x: lo.toFixed(1), width: Math.max(1, hi - lo).toFixed(1), y: 8, height: 12 }),
    h('line', { class: 'mini-mark', x1: x.toFixed(1), x2: x.toFixed(1), y1: 1, y2: 20 })));
}

// Same words as the result: a skull when the role is calibrated, a step of the scale when it is not.
export function reaperText(r) { return r.value < 1 ? t('lib.below') : bandText(r.evidence === 'C' ? { mode: 'one', lo: r.value, hi: r.value, value: r.value } : { mode: 'around', ...coarse(r.value), value: r.value }); }

const cell = (cls, label, ...kids) => h('span', { class: 'c ' + cls }, h('span', { class: 'c-l' }, label), kids);
export function buildRow(row, axes) {
  const f = row.figures || {};
  return h('li', { class: 'row row-build' + (f.damage ? '' : ' row-bare'), 'data-id': row.id },
    h('div', { class: 'c-name' }, h('a', { href: '/build/' + encodeURIComponent(row.id), class: 'nm' }, row.name),
      h('span', { class: 'sub' }, [row.split, row.race].filter(Boolean).join(', ')),
      row.summary ? h('span', { class: 'sub sum' }, row.summary) : null),
    cell('c-style', t('lib.col.style'), row.style_label || t(row.source_kind === 'ddobuildhub' ? 'lib.why.unread' : 'lib.why.text')),
    cell('c-hit', t('lib.col.hit'), miniNode(row, axes)),
    cell('c-num', t('lib.col.level'), f.leveling ? String(Math.round(f.leveling.value)) : '-'),
    cell('c-num' + (f.reaper && f.reaper.value < 1 ? ' c-soft' : ''), t('lib.col.reaper'), f.reaper ? reaperText(f.reaper) : '-'),
    cell('c-up', t('lib.col.update'), row.written_for_update ? 'U' + row.written_for_update : (row.created || '').slice(0, 7) || '-'),
    cell('c-by', t('lib.col.author'), row.author));
}
export function threadRow(row, labels = {}) {
  const url = safeHttps(row.url);
  const facts = [row.kind, (row.date || '').slice(0, 7), Number.isInteger(row.replies) ? t(row.replies === 1 ? 'lib.reply' : 'lib.replies', { n: row.replies }) : '', row.balance === 'before' ? t('lib.before') : ''];
  return h('li', { class: 'row row-text' },
    h('p', { class: 'nm-line' }, url ? h('a', { href: url, class: 'nm', rel: 'noopener noreferrer nofollow', target: '_blank' }, row.title) : h('span', { class: 'nm' }, row.title)),
    h('p', { class: 'sum' }, row.summary || ''),
    h('p', { class: 'facts' }, [...facts, ...(row.classes || []).slice(0, 4), ...(row.styles || []).slice(0, 2).map((s) => labels[s] || '')].filter(Boolean).map((x) => h('span', null, x))));
}
export function documentRow(row) {
  const url = safeHttps(row.url);
  return h('li', { class: 'row row-text' },
    h('p', { class: 'nm-line' }, url ? h('a', { href: url, class: 'nm', rel: 'noopener noreferrer nofollow', target: '_blank' }, row.title) : h('span', { class: 'nm' }, row.title)),
    h('p', { class: 'sum' }, row.summary || ''),
    h('p', { class: 'facts' }, [row.updated, ...(row.covers || [])].filter(Boolean).map((x) => h('span', null, x))));
}

export function resultsView(found, s, { axes = {}, labels = {}, onMore = null, onClear = null } = {}) {
  if (!found.total) return h('div', { class: 'none' }, h('p', { class: 'answer answer-s', role: 'status' }, t('lib.none')), h('p', { class: 'say' }, t('lib.none.help')),
    h('p', null, h('button', { type: 'button', class: 'btn', onclick: onClear }, t('lib.clear'))));
  const word = found.total === 1 ? 'lib.count.one.' : 'lib.count.many.';
  const row = s.tab === 'builds' ? (r) => buildRow(r, axes) : s.tab === 'threads' ? (r) => threadRow(r, labels) : documentRow;
  return h('div', null,
    h('p', { class: 'count', role: 'status' }, t(word + s.tab, { n: found.total.toLocaleString('en-US') })),
    s.tab === 'builds' ? h('div', { class: 'row row-build row-hd', 'aria-hidden': 'true' }, ['build', 'style', 'hit', 'level', 'reaper', 'update', 'author'].map((k) => h('span', null, t('lib.col.' + k)))) : null,
    h('ul', { class: 'list' }, found.rows.map(row)),
    found.rows.length < found.total ? h('p', { class: 'center' }, h('button', { type: 'button', class: 'btn', onclick: onMore }, t('lib.more', { n: Math.min(PAGE, found.total - found.rows.length) }))) : null);
}

// ---- filters: a select per facet, two switches. `opts`: {classes, races, styles, kinds} as [{value, label}]
export function filtersView(s, opts, onChange) {
  const pick = (name, key, list) => (list && list.length ? h('label', { class: 'pick' + (s[key] ? ' on' : '') }, h('span', null, t('lib.filter.' + name)),
    h('select', { name, onchange: (e) => onChange({ [key]: e.target.value }) }, h('option', { value: '' }, t('lib.filter.any')),
      list.map((o) => h('option', { value: o.value, selected: slug(o.value) === slug(s[key]) }, o.label)))) : null);
  const sw = (on, label, patch) => h('button', { type: 'button', class: 'chip' + (on ? ' on' : ''), 'aria-pressed': on ? 'true' : 'false', onclick: () => onChange(patch) }, label);
  const sorts = SORTS[s.tab].filter((k) => k !== 'damage' || s.style).filter((k) => k !== 'relevance' || s.q);
  const on = [s.style, s.cls, s.race, s.kind, s.tab === 'builds' && s.good, s.now].filter(Boolean).length;
  // On a phone the filters fold behind one button (kb.css); `open` keeps them as they were when a filter redraws them.
  return h('details', { class: 'filters', open: !!opts.open, ontoggle: (e) => { opts.open = e.target.open; } }, h('summary', { class: 'chip' }, t('lib.filters'), on ? h('span', { class: 'n' }, String(on)) : null), h('div', { class: 'filters-in' },
    pick('style', 'style', opts.styles), pick('class', 'cls', opts.classes), pick('race', 'race', opts.races), pick('kind', 'kind', opts.kinds),
    s.tab === 'builds' ? [sw(s.good === 'leveling', t('home.find.leveling'), { good: s.good === 'leveling' ? '' : 'leveling' }), sw(s.good === 'reaper', t('home.find.reaper'), { good: s.good === 'reaper' ? '' : 'reaper' })] : null,
    s.tab !== 'documents' ? sw(s.now, t('lib.filter.now'), { now: !s.now }) : null,
    h('label', { class: 'pick pick-sort' }, h('span', null, t('lib.sort')), h('select', { name: 'sort', onchange: (e) => onChange({ sort: e.target.value }) },
      sorts.map((k) => h('option', { value: k, selected: s.sort ? s.sort === k : k === (s.q ? 'relevance' : s.tab === 'documents' ? 'name' : s.tab === 'builds' && s.good ? s.good : 'newest') }, t('lib.sort.' + k)))))));
}
export function tabsView(s, counts, onChange) {
  return h('nav', { class: 'tabs', 'aria-label': t('lib.tabs') }, TABS.map((k) => h('a', { href: '/kb' + writeState({ ...s, tab: k, sort: '', kind: '' }), 'aria-current': s.tab === k ? 'page' : null,
    onclick: (e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); onChange({ tab: k, sort: '', kind: '' }); } }, t('lib.tab.' + k), counts[k] ? h('span', null, ' ' + counts[k].toLocaleString('en-US')) : null)));
}

// ---- page
async function main() {
  const $ = (id) => document.getElementById(id);
  const boot = await bootChrome();
  const base = { base: (boot.site && boot.site.kbBase) || undefined };
  let s = readState(location.search);
  const before = restoreState(location.search, history.state);
  if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
  let limit = before.limit;
  const lists = {};                                                    // tab -> {index, opts}
  let styles = null, axes = {};
  const counts = {};
  const mount = (id, node) => $(id).replaceChildren(toDOM(node));
  const fail = () => { $('status').textContent = ''; $('error-message').textContent = t('kb.error'); $('error').hidden = false; };
  const many = (list, min, label = (x) => x.value) => list.filter((x) => x.count >= min).map((x) => ({ value: x.value, label: label(x) })).sort((a, b) => a.label.localeCompare(b.label));

  async function load(tab) {
    if (lists[tab]) return lists[tab];
    if (tab === 'builds') {
      const [doc, st] = await Promise.all([getKbIndex(base), getKbStyles(base).catch(() => null)]);
      styles = st; axes = styleAxes(st);
      const th = (st && st.thresholds) || {};
      const index = createIndex(doc.builds, { kind: 'builds', thresholds: { ...(th.leveling ? { leveling: th.leveling.min } : {}), ...(th.reaper ? { reaper: th.reaper.min } : {}) } });
      const label = {}; for (const r of doc.builds) if (r.style) label[r.style] = r.style_label;
      lists.builds = { index, labels: label, opts: { styles: many(facets(index, 'styles'), 1, (x) => label[x.value] || x.value), classes: many(facets(index, 'classes'), 1), races: many(facets(index, 'races'), 1) } };
    } else {
      const doc = await (tab === 'threads' ? getKbThreads(base) : getKbDocuments(base));
      const labels = doc.style_labels || {};
      const index = createIndex(tab === 'threads' ? doc.threads : doc.documents, { kind: tab, styleLabels: labels });
      lists[tab] = { index, labels, opts: tab === 'threads' ? { styles: many(facets(index, 'styles'), 8, (x) => labels[x.value] || x.value), classes: many(facets(index, 'classes'), 3), kinds: many(facets(index, 'kind'), 1) } : {} };
    }
    counts[tab] = lists[tab].index.items.length;
    return lists[tab];
  }
  async function draw(what = 'all') {
    let L;
    if (!lists[s.tab]) $('status').textContent = t('kb.loading');
    try { L = await load(s.tab); } catch (e) { return fail(); }
    $('status').textContent = '';
    const found = pageOf(search(L.index, queryOf(s, (L.opts.kinds || []).map((k) => k.value))), s, limit);
    if (what !== 'list') {
      const onTab = $('lib-tabs').contains(document.activeElement);
      mount('lib-tabs', tabsView(s, counts, set));
      if (onTab) { const cur = $('lib-tabs').querySelector('[aria-current]'); if (cur) cur.focus(); }
      const focus = document.activeElement && document.activeElement.name;
      const label = document.activeElement && document.activeElement.classList.contains('chip') ? document.activeElement.textContent : null;
      mount('lib-filters', filtersView(s, L.opts, set));
      const again = focus ? $('lib-filters').querySelector(`[name="${CSS.escape(focus)}"]`) : label ? [...$('lib-filters').querySelectorAll('.chip')].find((c) => c.textContent === label) : null;
      if (again) again.focus();
    }
    mount('lib-list', resultsView(found, s, { axes, labels: L.labels, onClear: () => { input.value = ''; set({ q: '', style: '', cls: '', race: '', kind: '', good: '', now: false }).then(() => input.focus()); }, onMore: () => { const from = limit; limit += PAGE; draw('list').then(() => { const row = $('lib-list').querySelectorAll('.list > li')[from]; const a = row && row.querySelector('a'); if (a) a.focus(); }); } }));
  }
  const keep = () => history.replaceState({ limit, y: Math.round(scrollY) }, '', '/kb' + writeState(s));
  // A new tab is a new step for Back; a filter or a letter typed changes the step it is on.
  function set(patch, what) {
    const step = patch.tab && patch.tab !== s.tab;
    if (step) { keep(); }
    s = { ...s, ...patch };
    limit = PAGE;
    if (step) history.pushState({ limit, y: 0 }, '', '/kb' + writeState(s)); else keep();
    return draw(what);
  }
  addEventListener('popstate', (e) => { const back = restoreState(location.search, e.state); s = back.s; limit = back.limit; $('lib-q').value = s.q; draw().then(() => scrollTo(0, back.y)); });
  addEventListener('pagehide', keep);                                                   // Back from a build finds the same rows at the same place
  let scrolled = 0;
  addEventListener('scroll', () => { clearTimeout(scrolled); scrolled = setTimeout(keep, 200); }, { passive: true });
  const input = $('lib-q');
  input.value = s.q;
  input.placeholder = t('home.find.label');
  let timer = 0;
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => set({ q: input.value.slice(0, 120).trim() }), 60); });
  $('lib-form').addEventListener('submit', (e) => { e.preventDefault(); clearTimeout(timer); set({ q: input.value.slice(0, 120).trim() }); });
  await draw();
  if (before.y) scrollTo(0, before.y);
  const c = await getKbMeta(base).then((m) => (m && m.counts) || {}).catch(() => ({}));       // the other tabs say how much they hold before they load
  for (const tab of TABS) if (!counts[tab] && Number.isInteger(c[tab])) counts[tab] = c[tab];
  mount('lib-tabs', tabsView(s, counts, set));
}

if (typeof document !== 'undefined' && document.getElementById('lib-list')) main();

// /build/<id>: one build of the library (shell build.html): who wrote it, our summary, its figures, its gear when we hold its file, "Open on the
// workbench" as the main action and the way to the original, which stays the reference. The page copies no third-party page: our summary, a link, an author's short quote at most, and figures.
// Every third-party string is set as text, never as markup.
import { bootChrome } from './chrome.js';
import { loadCatalogue } from './catalogue.js';
import { t } from './i18n.js';
import { getKbBuild, getKbIndex, getKbStyles, getKbMeta, ApiError } from './api.js';
import { h, toDOM } from './vdom.js';
import { fig, wireTooltips, resetIds } from './evidence.js';
import { safeHttps } from './provenance.js';
import { hitSection } from './answers.js';
import { reachSection } from './verdict.js';
import { similarBuilds } from './similar.js';
import { dayText } from './dates.js';
import { canOpen, benchHref, whyNot, loadFacts, dataDate, styleText } from './library_row.js';

const ID = /^\/build\/([0-9a-f]{8})\/?$/;

// The 8 hex characters of the build in a path such as /build/0a1b2c3d, or null.
export function buildIdFromPath(pathname) {
  const m = ID.exec(String(pathname || ''));
  return m ? m[1] : null;
}

const classesText = (row) => row.classes.map((c) => `${c.name} ${c.levels}`).join(' / ');
const dateOf = (row) => dayText(row.last_touched || row.created || '');

function sheetBlock(sheet) {
  if (!sheet) return null;
  const lines = [];
  if (sheet.skulls != null) lines.push(h('li', { 'data-plain': true }, t('build.sheet.skulls', { skulls: sheet.skulls })));
  if (sheet.index != null) lines.push(h('li', { 'data-plain': true }, t('build.sheet.index', { index: sheet.index })));
  return h('section', { class: 'detail-sheet', 'aria-labelledby': 'sheet-title' },
    h('h2', { class: 'q', id: 'sheet-title' }, t('build.sheet.title')), lines.length ? h('ul', null, lines) : null);
}

// A claim is the author's own words, a short quote at most; it is attributed and never presented as ours.
function claimBlock(claim, row) {
  if (!claim || !claim.quote) return null;
  return h('section', { class: 'detail-claim', 'aria-labelledby': 'claim-title' },
    h('h2', { class: 'q', id: 'claim-title' }, t('build.claim.title')),
    h('blockquote', { 'data-plain': true }, claim.quote),
    h('p', { class: 'note', 'data-plain': true }, t('build.claim.by', { author: row.author })));
}

function similarBlock(items) {
  return h('section', { class: 'similar', 'aria-labelledby': 'similar-title' },
    h('h2', { class: 'q', id: 'similar-title' }, t('similar.title')),
    h('ul', { class: 'similar-list' }, items.map((r) => h('li', { 'data-plain': true }, h('a', { href: '/build/' + r.id }, t('similar.item', { name: r.name, author: r.author, date: dateOf(r) }))))));
}

// The items the file wears, as labels: names only, the workbench says what each brings.
function gearBlock(known) {
  if (!known || !known.items || !known.items.length) return null;
  return h('section', { class: 'about gear', 'aria-labelledby': 'gear-title' },
    h('h2', { class: 'q', id: 'gear-title' }, t('build.gear.title')),
    h('ul', { class: 'gear-list' }, known.items.map((name) => h('li', { 'data-plain': true }, name))));
}

const card = (id, title, kids) => h('section', { class: 'ans', 'aria-labelledby': id }, h('h2', { class: 'q', id }, title), kids);
const points = (list) => h('ul', { class: 'points' }, list.map((x) => h('li', null, x)));

// The figures of a library build in the shape the answers of a result read: the same two columns, so the same order on a phone
// (hit, level, rules, Reaper). An answer the file has no figure for is left out, never made up.
// verdict: [broken rules, warnings] as the workbench counts them (data/library-rules.json), when the build opens there.
function answersOf(row, f, styles, ctx, verdict) {
  if (!f || !f.scored || !f.damage) return null;
  const vm = { scored: true, engine: { value: row.style }, role: { value: (styles && styles.styles && styles.styles[row.style] && styles.styles[row.style].role) || '' }, index: f.damage, skull: f.reaper || null, build: { level: 36 }, stamps: { engineVersion: f.engine_version } };
  const left = [hitSection(vm, { styles, level: 2 })], right = [];
  if (f.leveling) left.push(card('level-title', t('level.q'), [h('p', { class: 'answer' }, fig(h('span', null, String(Math.round(f.leveling.value)), h('small', null, ' ' + t('level.of'))), f.leveling.evidence)),
    h('p', { class: 'say', 'data-plain': true }, t('build.level.note'))]));
  const n = verdict ? verdict[0] : f.rules_errors;
  if (Number.isInteger(n)) right.push(card('rules-title', t('rule.q'), [h('p', { class: 'answer answer-s' + (n ? ' answer-bad' : '') }, n ? t(n === 1 ? 'rule.one' : 'rule.many', { n }) : verdict && verdict[1] ? t(verdict[1] === 1 ? 'build.rules.warn.one' : 'build.rules.warn.n', { n: verdict[1] }) : t('rule.ok')),
    h('p', { class: 'say' }, t(n ? 'build.rules.broken' : 'rule.ok.note'), verdict && !n && verdict[1] ? ' ' + t('build.rules.warnings') : '')]));
  if (f.reaper) right.push(reachSection(vm, { ...ctx, level: 2 }));
  return { left, right };
}

// view: {doc: build file {build, detail}, rows: index rows, styles, facts: {level, items} or nothing}. Returns a vdom tree.
export function renderBuild(view, ctx = { tolerance: 3, claims: null }) {
  const { doc, rows, styles } = view;
  const row = doc.build;
  const d = doc.detail || {};
  const url = safeHttps(row.source_url);
  const about = d.summary || row.summary;
  const answers = answersOf(row, d.figures || row.figures, styles, ctx, view.rules);
  const like = similarBuilds(row, rows, 3);
  const known = view.facts || null;
  const open = canOpen(row);
  const original = url ? h('a', { class: open ? 'btn' : 'btn btn-primary', href: url, rel: 'noopener noreferrer nofollow', target: '_blank' }, t('build.open', { site: new URL(url).hostname.replace(/^www\./, '') })) : null;
  return h('article', { class: 'verdict build' }, h('div', { class: 'sheet' }, h('div', { class: 'sheet-in' },
    h('header', { class: 'sheet-hd' }, h('div', { class: 'hd-main' },
      h('h1', { class: 'build-name', id: 'build-name', tabindex: '-1', 'data-plain': true }, row.name),
      h('p', { class: 'meta', 'data-plain': true }, [row.race, classesText(row), styleText(row), known && known.level ? t('build.level', { n: known.level }) : ''].filter(Boolean).join(', '), '. ', t('provenance.by', { author: row.author }), '. ',
        row.written_for_update ? t('verdict.written', { update: row.written_for_update }) : dateOf(row) ? t('build.dated', { date: dateOf(row) }) : ''),
      open ? null : h('p', { class: 'note' }, t('build.nobench', { why: whyNot(row) }))),
    h('div', { class: 'hd-actions' }, open ? h('a', { class: 'btn btn-primary', href: benchHref(row) }, t('lib.open')) : null, original)),
    about || d.for_whom ? h('section', { class: 'about about-text' },
      h('div', null, about ? h('p', { class: 'lead-s' }, about) : null, d.for_whom ? h('p', { class: 'say' }, h('strong', null, t('build.for')), ' ', d.for_whom) : null),
      (d.strengths || []).length || (d.weaknesses || []).length ? h('div', null,
        (d.strengths || []).length ? [h('h2', { class: 'cap' }, t('build.strong')), points(d.strengths)] : null,
        (d.weaknesses || []).length ? [h('h2', { class: 'cap' }, t('build.weak')), points(d.weaknesses)] : null) : null) : null,
    // figures rated with a reference kit say so, whatever gear the page lists
    answers && d.gear_source === 'kit' ? h('p', { class: 'note kit-note' }, t(d.gear_lines > 0 || (known && known.items && known.items.length) ? 'build.kit.listed' : 'build.kit')) : null,
    answers ? h('div', { class: 'answers' }, h('div', { class: 'col' }, answers.left), h('div', { class: 'col' }, answers.right)) : null,
    gearBlock(known),
    d.sheet || d.claim ? h('div', { class: 'about' }, sheetBlock(d.sheet), claimBlock(d.claim, row)) : null,
    like.length ? h('div', { class: 'about' }, similarBlock(like)) : null)));
}

// Reads the static files. The index and the styles are optional context: the page still shows the build without them.
export async function loadBuildView(id, opts) {
  const doc = await getKbBuild(id, opts);
  const [index, styles] = await Promise.all([getKbIndex(opts).catch(() => null), getKbStyles(opts).catch(() => null)]);
  return { doc, rows: index && Array.isArray(index.builds) ? index.builds : [], styles };
}

// The workbench's rules verdict of the builds it opens. Absent: the published count of broken rules is shown.
export async function loadRules(url = new URL('../data/library-rules.json', import.meta.url), fetchImpl = globalThis.fetch) {
  try {
    const res = await fetchImpl(url);
    return res.ok ? (await res.json()).builds || {} : {};
  } catch (e) { return {}; }
}

function fail(message) {
  document.getElementById('status').textContent = '';
  document.getElementById('error-message').textContent = message;
  document.getElementById('error').hidden = false;
}

async function main() {
  const boot = await bootChrome();
  if (!boot.ok && boot.why === 'dictionary') { document.getElementById('status').textContent = 'The page could not load its text. Reload to try again.'; return; }
  await loadCatalogue().catch(() => {});
  const id = buildIdFromPath(location.pathname);
  if (!id) return fail(t('build.notfound'));
  document.getElementById('status').textContent = t('build.loading');
  let view;
  try {
    const [loaded, facts, rules] = await Promise.all([loadBuildView(id, { base: (boot.site && boot.site.kbBase) || undefined }), loadFacts(), loadRules()]);
    view = { ...loaded, facts: facts[id], rules: rules[id] };
  } catch (e) {
    return fail(e instanceof ApiError && e.code === 'not_found' ? t('build.notfound') : t('build.error'));
  }
  resetIds();
  const body = document.getElementById('build-body');
  const placeholder = document.getElementById('build-title');
  if (placeholder) placeholder.remove();                       // the build's own name is the page's heading from here
  body.replaceChildren(toDOM(renderBuild(view, { tolerance: (boot.site.fallbacks && boot.site.fallbacks.skullTolerance) || 3, claims: null })));
  wireTooltips(body);
  document.getElementById('status').textContent = '';
  document.title = `${view.doc.build.name.slice(0, 60)} | ${(boot.site && boot.site.name) || 'Hearthgauge'}`;
  const title = document.getElementById('build-name');
  if (title) title.focus({ preventScroll: true });
  getKbMeta({ base: (boot.site && boot.site.kbBase) || undefined }).then((m) => dataDate(document.getElementById('data-date'), m)).catch(() => {});
}

if (typeof document !== 'undefined' && document.getElementById('build-body')) main();

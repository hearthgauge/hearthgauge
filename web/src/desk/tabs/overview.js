// The Overview tab: four answers (how hard it hits, how it levels alone, whether it follows the rules, how far it solos in
// Reaper), each in one line with a small drawing and a way to the tab that explains, then where there is something to gain.
// What the workbench document does not hold comes from POST /v1/report (a file), the stored report (an example) or the
// library's published figures (a library build). The views are pure; `data` is what was fetched.
import { extendDictionary, t } from '../../i18n.js';
import { registerTab } from '../registry.js';
import { h, aheadText } from '../ui.js';
import * as fmt from '../format.js';
import { stripList } from '../strips.js';
import { keyOf } from '../session.js';
import { stable } from '../address.js';
import { placeBuild } from '../../placement.js';
import { levelBars, levelSentence, levelTable, thirdsText, readable, lower1 } from '../../answers.js';
import { REAPER_MAX, REAPER_MIN, assessedAs, bandView, forumReaper, reachText, reachTwin, staleBanner, stampLines } from '../../verdict.js';
import { fmtIndex, fmtSkull, evidenceWord, legendText, LETTERS } from '../../evidence.js';
import { groupFindings, ruleState, leastCertain, withNotes } from '../../rules.js';
import { msgNode } from '../../messages.js';
import { loadCatalogue } from '../../catalogue.js';
import { adaptMeta, adaptReport } from '../../adapter.js';
import { loadClaims } from '../../claims.js';
import { getKbBuild, getKbStyles, getMeta, postReport } from '../../api.js';
import { withPass } from '../../pass.js';
import { waitForJob } from '../../transport.js';
import { loadKb, provenanceOf } from '../../provenance.js';
import { loadSamples } from '../../samples.js';
import { reportHref } from '../../report_link.js';
import { levelRefusal } from '../../errors.js';
import { askReading, leftNote, loadLimits, readingKey, readingOf } from '../levels.js';

export function loadStyle(name) {
  if (typeof document === 'undefined' || document.getElementById('css-' + name)) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.id = 'css-' + name;
  link.href = new URL('../' + name + '.css', import.meta.url).href;
  document.head.append(link);
}

let words = null;                   // this tab's and the dialog's own words
export function loadWords() {
  return words || (words = fetch(new URL('../../i18n/en.bench.overview.json', import.meta.url))
    .then((r) => { if (!r.ok) throw new Error('words'); return r.json(); }).then(extendDictionary).catch((e) => { words = null; throw e; }));
}

// ---------------------------------------------------------------- what is fetched

const LEVELED = new Set(['melee', 'caster']);
const askable = (vm) => !!(vm && vm.leveling && vm.leveling.status === 'not_requested' && vm.role && LEVELED.has(vm.role.value));
let common = null;                  // {styles, claims, tolerance, calibratedOnUpdate}, once per page
const reports = new Map();          // build + fighting style -> entry

export function loadCommon(service) {
  if (common) return common;
  const site = (service && service.site) || {};
  const soft = (p) => p.catch(() => null);
  common = Promise.all([
    soft(getKbStyles({ base: site.kbBase || undefined })), soft(loadClaims()), soft(loadCatalogue()),
    soft(service && service.apiBase ? getMeta({ apiBase: service.apiBase }) : Promise.resolve(null)),
  ]).then(([styles, claims, , raw]) => {
    const meta = adaptMeta(raw, site.fallbacks || {});
    return { styles, claims, tolerance: meta.skullTolerance, calibratedOnUpdate: meta.calibratedOnUpdate };
  });
  return common;
}

// The file of an example, sent like an upload when another fighting style is asked for.
async function sampleBytes(id) {
  const entry = (await loadSamples()).find((s) => s.id === id);
  if (!entry || !entry.source) throw new Error('sample_unavailable');
  const res = await fetch(new URL('../../samples/' + entry.source, import.meta.url));
  if (!res.ok) throw new Error('sample_unavailable');
  return { entry, bytes: new Uint8Array(await res.arrayBuffer()) };
}

async function askReport(service, bytes, options) {
  for (let tries = 0; ; tries++) {
    try {
      const first = await withPass(service.passes, (pass) => postReport(bytes, { apiBase: service.apiBase, pass, options }));
      return await waitForJob(first, { apiBase: service.apiBase });
    } catch (e) {                                   // the server still holds this visitor's earlier request
      if (tries >= 4 || !e || (e.reason !== 'inflight' && e.code !== 'busy')) throw e;
      await new Promise((ok) => setTimeout(ok, 1500));
    }
  }
}

async function withAuthor(vm, service) {
  vm.provenance = provenanceOf(vm.build, await loadKb({ base: (service.site && service.site.kbBase) || undefined }));
  return vm;
}

// What the overview keeps of a library build file. kit: the library rated it with a reference kit; listed: its own gear
// has lines all the same.
export const libraryFigures = (kb) => ({ kb: (kb.detail && kb.detail.figures) || null, row: kb.build || null,
  kit: !!(kb.detail && kb.detail.gear_source === 'kit'), listed: !!(kb.detail && kb.detail.gear_lines > 0) });

// entry: {status: 'pending' | 'ok' | 'failed', vm, id, kb, row, common, why}. `changed` is called each time it moves.
export function reportFor(ctx, changed = () => ctx.refresh()) {
  const source = ctx.store.source;
  if (!source || !ctx.doc) return { status: 'pending' };
  const service = ctx.service || {};
  const engine = ctx.store.work.engine || '';
  const key = keyOf(source) + '|' + engine;
  let entry = reports.get(key);
  if (entry) {                              // the Leveling tab may have read the levels since
    if (entry.level && readingOf(readingKey(keyOf(source), engine))) entry.pickUp();
    return entry;
  }
  entry = { status: 'pending', common: null, source };
  reports.set(key, entry);
  const done = () => { if (reports.get(key) === entry) changed(); };
  const fetchIt = async () => {
    entry.common = await loadCommon(service);
    done();
    if (source.kind === 'new') { entry.status = 'ok'; return; }      // no file and no library entry: the desk's own figures
    if (source.kind === 'library') {
      const kb = await getKbBuild(source.id, { base: (service.site && service.site.kbBase) || undefined });
      Object.assign(entry, libraryFigures(kb), { status: 'ok' });
      return;
    }
    if (source.kind === 'example' && !engine) {
      const list = await loadSamples();
      const sample = list.find((s) => s.id === source.id);
      if (!sample) throw new Error('sample_unavailable');
      const res = await fetch(new URL('../../samples/' + sample.report, import.meta.url));
      entry.vm = adaptReport(await res.json());
      entry.status = 'ok';
      return;
    }
    const bytes = source.kind === 'file' ? source.bytes : (await sampleBytes(source.id)).bytes;
    const options = engine ? { engine } : {};
    const out = await askReport(service, bytes, options);
    entry.vm = await withAuthor(adaptReport(out.report), service);
    entry.id = source.kind === 'file' ? out.id : null;
    entry.status = 'ok';
    // the levels are read when asked for: a reading the Leveling tab already has is shown without asking
    if (askable(entry.vm) && readingOf(readingKey(keyOf(source), engine))) rate(bytes);
    else if (askable(entry.vm)) { entry.level = () => { rate(bytes); done(); }; entry.pickUp = () => rate(bytes); }
  };
  const rate = (bytes) => {
    const vm = entry.vm;
    entry.level = null;
    vm.leveling.status = 'pending';
    entry.ready = askReading(readingKey(keyOf(source), engine), bytes, engine, service).then((more) => {
      vm.leveling = adaptReport(more.report).leveling || { status: 'failed' };
      if (entry.id) entry.id = more.id || entry.id;          // a share made now holds the leveling too
    }, (e) => { vm.leveling = { status: 'failed', ...levelRefusal(e) }; }).then(done);
  };
  entry.ready = fetchIt().catch((e) => { entry.status = 'failed'; entry.why = (e && e.message) || ''; }).then(done);
  entry.retry = () => { reports.delete(key); changed(); };
  loadLimits(service.apiBase).then(done);
  return entry;
}

// ---------------------------------------------------------------- pure views

const word = (letter, shown = null) => (letter ? h('span', { class: 'ev', title: t('desk.ev.title', { word: shown || evidenceWord(letter) }) }, shown || evidenceWord(letter)) : null);
const go = (tab, label) => h('button', { type: 'button', class: 'key', 'data-tab': tab, 'data-k': 'ov:' + tab }, label);
function answer(id, q, line, more, actions) {
  return h('section', { class: 'ov-a ov-' + id, 'aria-labelledby': 'ov-' + id },
    h('h3', { id: 'ov-' + id }, q), line, more, h('p', { class: 'ov-go' }, actions));
}
const line = (kids, cls = '') => h('p', { class: ('ov-line ' + cls).trim() }, kids);
const sub = (kids, cls = '') => h('p', { class: ('ov-sub ' + cls).trim() }, kids);
const waiting = (entry) => entry.status === 'pending';
const failed = (entry) => [line(t('desk.ov.failed'), 'ov-small'), sub(h('button', { type: 'button', class: 'key', 'data-k': 'ov:retry', onclick: entry.retry }, t('desk.retry')))];

// A library entry that publishes no figure: the answers say so, and Reaper comes from the desk's own survival view.
export const unrated = (entry) => entry.status === 'ok' && !!entry.source && (entry.source.kind === 'new' || (entry.source.kind === 'library' && !entry.kb));
const isNew = (entry) => !!entry.source && entry.source.kind === 'new';
// The words for a build the library rated with a reference kit, by whether the entry lists gear of its own.
const kitText = (entry, doc, key) => t(entry.listed || (doc && doc.gear.slots.some((s) => s.item)) ? key + '.listed' : key);
// No weapon worn: the figure assumes one (or counts none), so it is not placed among real builds.
const unarmed = (doc) => (doc.warning_codes || []).findIndex((c) => c === 'stand_in_weapon' || c === 'no_weapon_zero');

// The fighting style the library priced this build as (a key of the data, not a DOM style).
const libraryStyle = (entry) => entry.row && entry.row['style'];

// The index the library builds are placed by, for the version on screen. The report (or the library) gives it for the build
// as opened; a change of gear moves it in proportion to the Estimated DPS. {index, opened, ratio, style, engineVersion}
export function placedIndex(entry, doc, docA, work, source) {
  const own = entry.kb ? entry.kb.damage : entry.vm && entry.vm.index;
  if (!own || !(own.value > 0)) return null;
  // a library figure belongs to the style the library priced, whatever style the desk reads now
  const style = entry.vm ? entry.vm.engine && entry.vm.engine.value : libraryStyle(entry) || doc.build.engine.value;
  const engineVersion = entry.kb ? entry.kb.engine_version : entry.vm.stamps.engineVersion;
  const ratio = !entry.kit && (work.gear || work.character) && docA && docA.damage.total.value > 0 ? doc.damage.total.value / docA.damage.total.value : 1;
  const index = { value: own.value * ratio, lo: own.lo * ratio, hi: own.hi * ratio, evidence: own.evidence };
  return { index, opened: own, ratio, engine: style, engineVersion, source: source.kind };
}

// A label that starts with a game name ("Eldritch Blast warlock") keeps its capitals.
export const styleName = (label) => (/^\S+ [A-Z]/.test(label || '') ? label : lower1(label));

// The range as slanted strokes: the picture is stretched, so an SVG pattern would come out as wide bands.
function hatch(lo, hi) {
  const out = [], lean = Math.min(1.4, hi - lo);
  for (let x = lo; x <= hi - lean + 1e-9; x += 0.9) out.push(h('line', { class: 'ov-hatch', x1: x.toFixed(2), y1: 30, x2: (x + lean).toFixed(2), y2: 8 }));
  return out;
}

// Every library build is a tick, this build the tall mark, its range hatched; the version as opened a dashed mark.
export function placeDrawing(p, was, label) {
  const tick = (x, cls, y1, y2 = 30) => h('line', { class: cls, x1: x.toFixed(2), x2: x.toFixed(2), y1, y2 });
  return h('figure', { class: 'ov-place' },
    h('svg', { viewBox: '0 0 100 30', preserveAspectRatio: 'none', role: 'img', 'aria-label': label },
      h('rect', { class: 'ov-range', x: p.you.lo.toFixed(2), y: 8, width: Math.max(0.8, p.you.hi - p.you.lo).toFixed(2), height: 22 }),
      hatch(p.you.lo, p.you.hi),
      h('line', { class: 'ov-base', x1: 0, x2: 100, y1: 29.5, y2: 29.5 }),
      p.points.map((b) => tick(b.x, 'ov-tick', 17)),
      was === null ? null : tick(was, 'ov-was', 6),
      tick(p.you.x, 'ov-you', 2)),
    h('p', { class: 'ov-axis', 'aria-hidden': 'true' }, h('span', null, t('hit.less')), h('span', null, t('hit.more'))),
    h('p', { class: 'ov-key', 'aria-hidden': 'true' }, h('span', { class: 'k-you' }, t('hit.you')), was === null ? null : h('span', { class: 'k-was' }, t('desk.ov.asopened'))));
}

export function hitAnswer(doc, docA, work, entry, styles) {
  const q = t('hit.q');
  const misfit = (doc.warning_codes || []).indexOf('style_weapon_mismatch');          // the figure cannot be had: said beside it
  const dps = () => [misfit < 0 ? null : sub(doc.warnings[misfit], 'ov-flag'), sub([t('desk.ov.dps', { value: fmt.dps(doc.damage.total.value) }), ' ', word(doc.damage.total.evidence),
    docA && docA !== doc ? ' ' + t('desk.ov.since', { change: fmt.change(doc.damage.total.value, docA.damage.total.value, { kind: 'dps' }).text }) : ''])];
  const acts = [go('damage', t('desk.ov.see.damage'))];
  if (waiting(entry)) return answer('hit', q, line(t('desk.ov.wait'), 'ov-small wait'), dps(), acts);
  if (entry.status === 'failed') return answer('hit', q, failed(entry), dps(), acts);
  const vm = entry.vm;
  if (unarmed(doc) >= 0 && !entry.kit) return answer('hit', q, line(t('desk.ov.unarmed'), 'ov-small'), [sub(doc.warnings[unarmed(doc)], 'ov-flag'), dps()], acts);
  if (unrated(entry)) return answer('hit', q, line(t(isNew(entry) ? 'desk.ch.ov.new' : 'desk.ov.unrated'), 'ov-small'), [sub(t(isNew(entry) ? 'desk.ch.ov.new.hit' : 'desk.ov.unrated.hit')), dps()], acts);
  if (vm && !vm.scored) return answer('hit', q, line(t('notscored.title'), 'ov-small'), [sub(vm.notScored ? msgNode(vm.notScored) : t('notscored.generic')), dps()], acts);
  const at = placedIndex(entry, doc, docA, work, entry.source);
  if (!at) return answer('hit', q, line(t('hit.none'), 'ov-small'), dps(), acts);
  const p = placeBuild(styles, at.engine, at.index, at.engineVersion);
  const style = styleName(p.label);
  const changed = at.ratio !== 1;
  let was = null;
  if (changed) {
    const before = placeBuild(styles, at.engine, at.opened, at.engineVersion);
    // on the axis of the drawing shown: the as-opened mark is placed by the same builds
    if (before.points && p.points && p.points.length > 1) {
      const a = p.points[0], b = p.points[p.points.length - 1];
      const pick = (id) => (before.points.find((x) => x.id === id) || {}).x;
      const k = (b.x - a.x) / (pick(b.id) - pick(a.id));
      if (Number.isFinite(k)) was = a.x + (before.you.x - pick(a.id)) * k;
    }
  }
  const see = style ? h('a', { class: 'link', href: '/kb?style=' + encodeURIComponent(at.engine) }, t('hit.see', { style })) : null;
  const level = Number(doc.build.level) < 34 ? ' ' + t('hit.level', { level: doc.build.level }) : '';
  const note = [];
  const edited = work.gear !== null || !!work.character;
  if (edited && Math.abs(at.ratio - 1) >= 0.0005) note.push(sub(t(work.character ? 'desk.ch.ov.hit.changed' : 'desk.ov.hit.changed', { change: fmt.signed((at.ratio - 1) * 100, 1) }), 'ov-flag'));
  else if (edited && !entry.kit) note.push(sub(t(work.character ? 'desk.ch.ov.hit.still' : 'desk.ov.hit.still'), 'ov-flag'));
  else if (!edited && Object.keys(work.conditions).length) note.push(sub(t('desk.ov.hit.default')));
  if (entry.kit) note.push(sub(kitText(entry, doc, 'desk.ov.kit'), 'ov-flag'));
  if (misfit >= 0) note.push(sub(doc.warnings[misfit], 'ov-flag'));
  if (entry.kit && unarmed(doc) >= 0) note.push(sub(doc.warnings[unarmed(doc)], 'ov-flag'));
  if (work.engine && at.source === 'library') note.push(sub(t('desk.ov.engine'), 'ov-flag'));
  if (p.status === 'placed') {
    const where = thirdsText(p.thirds);
    return answer('hit', q, line([where, ' ', word(at.index.evidence)]),
      [sub([t('hit.of', { n: p.n, style }), level]), placeDrawing(p, was, t('hit.aria', { where: where.toLowerCase(), n: p.n, style })), note], [acts, see]);
  }
  const few = p.status === 'few';
  return answer('hit', q, line(few && p.points ? [t('hit.few.title', { n: p.n }), ' ', word(at.index.evidence)] : t('hit.not_placed'), 'ov-small'),
    [sub(few ? t(p.n === 1 ? 'hit.few.one' : p.n ? 'hit.few' : 'hit.few.none', { n: p.n, style }) : t('hit.ref')), p.points ? placeDrawing(p, was, t('hit.few.aria', { n: p.n, style })) : null, note],
    [acts, few && p.n ? see : null]);
}

// The levels after the file's are rated all the same: the desk says that, where the shared words say "not in the file".
const pastWords = (node, level) => {
  if (typeof node === 'string') return node === t('level.key.past', { level }) ? t('desk.ov.level.past', { level }) : node;
  if (Array.isArray(node)) return node.map((n) => pastWords(n, level));
  return node && node.children ? { ...node, children: pastWords(node.children, level) } : node;
};

export function levelAnswer(doc, entry, characterChanged = false) {
  const q = t('level.q');
  const acts = [go('leveling', t('desk.ov.see.leveling'))];
  if (waiting(entry)) return answer('level', q, line(t('desk.ov.wait'), 'ov-small wait'), null, acts);
  if (entry.status === 'failed') return answer('level', q, failed(entry), null, acts);
  if (unrated(entry)) return answer('level', q, line(t(isNew(entry) ? 'desk.ch.ov.new' : 'desk.ov.unrated'), 'ov-small'), sub(t(isNew(entry) ? 'desk.ch.ov.new.level' : 'desk.ov.unrated.level')), acts);
  const asOpened = characterChanged ? sub(t('desk.ch.ov.level'), 'ov-flag') : null;
  if (entry.kb) {
    const s = entry.kb.leveling;
    return answer('level', q, s ? line([h('b', null, String(Math.round(s.value))), ' ' + t('level.of'), ' ', word(s.evidence)]) : line(t('level.none'), 'ov-small'),
      [s ? sub([t('level.on'), ' ', t('desk.ov.level.range', { lo: Math.round(s.lo), hi: Math.round(s.hi) })]) : null, sub(t('desk.ov.level.library')), s ? sub(t('desk.ov.level.vs')) : null, asOpened], acts);
  }
  const L = entry.vm.leveling;
  if (L && L.status === 'pending') return answer('level', q, line(t('level.wait'), 'ov-small wait'), h('div', { class: 'levels levels-wait', 'aria-hidden': 'true' }), acts);
  if (L && L.status === 'failed') return answer('level', q, line(t('level.failed'), 'ov-small'),
    [sub(L.why || t('level.failed.why')), L.retry !== false ? sub(h('button', { type: 'button', class: 'key', 'data-k': 'ov:retry', onclick: entry.retry }, t('level.retry'))) : null], acts);
  if (askable(entry.vm) && entry.level) {
    const near = leftNote();
    return answer('level', q, line(t('desk.ov.level.ask'), 'ov-small'),
      [sub(h('button', { type: 'button', class: 'key', 'data-k': 'ov:level', onclick: entry.level }, t('desk.ov.level.get'))), near ? sub(near) : null], acts);
  }
  if (!L || L.status !== 'computed' || !L.score) {
    return answer('level', q, line(t('level.none'), 'ov-small'), L && L.reason ? sub(L.reason.key === 'leveling.reason.role' ? t('level.none.role') : msgNode(L.reason)) : null, acts);
  }
  const upTo = Number(doc.build.level) || 36;
  const said = levelSentence(L.rows, upTo);
  return answer('level', q, line([h('b', null, String(Math.round(L.score.value))), ' ' + t('level.of'), ' ', word(L.score.evidence)]),
    [sub([t('level.on'), ' ', said]), pastWords(levelBars(L.rows, upTo, t('level.aria', { score: Math.round(L.score.value), said })), upTo),
      upTo < 36 && L.rows.some((r) => r.level > upTo && Number.isFinite(r.value)) ? sub(t('desk.ov.level.left', { level: upTo, next: upTo + 1 })) : null,
      asOpened, sub(t('desk.ov.level.gear')), sub(t('desk.ov.level.vs')),
      h('details', { class: 'ov-more' }, h('summary', { 'data-k': 'ov:levels' }, t('level.table')), levelTable(L.rows, 36))], acts);
}

// One square per broken rule (red) and point to check (amber); one green square when there is none.
export function ruleMarks(errors, warns) {
  const all = [...Array(errors).fill('e'), ...Array(warns).fill('w')].slice(0, 24);
  if (!all.length) all.push('ok');
  return h('svg', { class: 'ov-marks', viewBox: `0 0 ${all.length * 14} 12`, width: all.length * 14, height: 12, 'aria-hidden': 'true' },
    all.map((k, i) => h('rect', { class: 'ov-m-' + k, x: i * 14 + 1, y: 1, width: 10, height: 10 })));
}
const aboutList = (c) => (c.about.length ? h('small', null, c.about.slice(0, 6).map(readable).join(', ') + (c.about.length > 6 ? ' ' + t('rule.more', { n: c.about.length - 6 }) : '')) : null);
const findings = (list) => h('ul', { class: 'ov-findings' }, list.map((c) => h('li', { class: 'ov-f-' + c.severity }, msgNode(c.msg), aboutList(c))));

// gearChanged: the report describes the build as opened, so the rules of the version on screen are the document's.
export function ruleAnswer(doc, entry, gearChanged, characterChanged = false) {
  const q = t('rule.q');
  const acts = [go('rules', t('desk.ov.see.rules'))];
  const report = !gearChanged && entry.vm && entry.vm.rules;
  if (report && ruleState(report) !== 'unknown') {
    const all = groupFindings(report.checks);
    const errors = all.filter((c) => c.severity === 'error'), rest = all.filter((c) => c.severity !== 'error');
    const warns = rest.filter((c) => c.severity === 'warn').length;
    const broken = errors.reduce((n, c) => n + c.count, 0);
    return answer('rules', q, errors.length
      ? line([t(broken === 1 ? 'rule.one' : 'rule.many', { n: broken }), ' ', word(leastCertain(errors.map((c) => c.evidence)))], 'ov-bad')
      : line(withNotes(warns)),
    [ruleMarks(errors.length, warns), errors.length ? findings(errors) : sub(t(warns ? 'rule.warn.note' : 'desk.ov.rules.how')),
      rest.length ? h('details', { class: 'ov-more' }, h('summary', { 'data-k': 'ov:rules' }, t(errors.length ? 'rule.also' : warns ? 'rule.read' : 'rule.assumed')), findings(rest)) : null], acts);
  }
  const r = doc.rules;
  if (!r) return answer('rules', q, line(t('rule.unknown'), 'ov-small'), null, acts);
  const errors = r.errors || [], notes = r.notes || [];
  const checked = !notes.some((x) => x.code === 'rules_not_checked');
  const text = (x) => (typeof x === 'string' ? x : x.text);
  return answer('rules', q, errors.length
    ? line([t(errors.length === 1 ? 'rule.one' : 'rule.many', { n: errors.length }), ' ', word('E')], 'ov-bad')
    : line(!checked ? t('rule.unknown') : notes.length ? t(notes.length === 1 ? 'desk.ru.warnonly.one' : 'desk.ru.warnonly.n', { n: notes.length }) : t('rule.ok')),
  [ruleMarks(errors.length, checked ? notes.length : 0), errors.length ? h('ul', { class: 'ov-findings' }, errors.map((x) => h('li', { class: 'ov-f-error' }, text(x)))) : sub(t('desk.ov.rules.how')),
    notes.length ? h('details', { class: 'ov-more' }, h('summary', { 'data-k': 'ov:rules' }, t(errors.length ? 'rule.also' : 'rule.read')), h('ul', { class: 'ov-findings' }, notes.map((x) => h('li', null, text(x))))) : null,
    gearChanged ? sub(t(characterChanged ? 'desk.ch.ov.rules.changed' : 'desk.ov.rules.changed'), 'ov-flag') : null], acts);
}

// Ten skulls: filled for an estimate, hatched for a rough guess; a range is a run of them. Under R1 the filled cell is
// "below R1" and the far end of the margin is only outlined, so the picture never says more than the headline.
export function skullDrawing(b) {
  const below = b.value < REAPER_MIN;
  const cells = below ? [h('li', { class: 'in under' }, h('span', null, t('scale.below')))] : [];
  let margin = false;
  for (let i = REAPER_MIN; i <= REAPER_MAX; i++) {
    const within = i >= b.lo && i <= b.hi;
    margin = margin || (below && within);
    cells.push(h('li', { class: within ? (below ? 'margin' : 'in') : null }, h('span', null, 'R' + i)));
  }
  return h('div', { class: ['ov-skulls', b.state === 'guess' ? 'rough' : '', below ? 'under' : ''].filter(Boolean).join(' '), role: 'img', 'aria-label': t('scale.aria', { band: reachTwin(b), badge: evidenceWord(b.state === 'guess' ? 'D' : 'C') }) },
    h('ol', { 'aria-hidden': 'true' }, cells),
    margin ? h('p', { class: 'ov-key', 'aria-hidden': 'true' }, h('span', { class: 'k-margin' }, t('desk.ov.reach.margin'))) : null);
}

// survival: {status, data} of the changed version, null when the build is as opened.
export function reachAnswer(doc, entry, survival, c, role) {
  const q = t('reaper.q');
  const acts = [go('survival', t('desk.ov.see.survival'))];
  let skull = null, note = null;
  if (survival && survival.status === 'ok') {
    const held = survival.data.held;
    skull = held && held.solo !== null ? { value: held.solo, evidence: held.evidence } : null;
    note = sub(t(!survival.opened ? 'desk.ov.reach.changed' : isNew(entry) ? 'desk.ch.ov.new.reach' : 'desk.ov.unrated.reach'), 'ov-flag');
  } else if (survival && survival.status === 'pending') return answer('reach', q, line(t('desk.ov.reach.wait'), 'ov-small wait'), null, acts);
  else {
    if (survival) note = sub(t('desk.ov.reach.opened'), 'ov-flag');
    if (waiting(entry)) return answer('reach', q, line(t('desk.ov.wait'), 'ov-small wait'), null, acts);
    if (entry.status === 'failed') return answer('reach', q, failed(entry), null, acts);
    skull = entry.kb ? entry.kb.reaper : entry.vm && entry.vm.skull;
  }
  const vm = { scored: !entry.vm || entry.vm.scored, skull };
  const b = bandView(vm, c);
  if (b.mode === 'none') return answer('reach', q, line(t('reaper.none'), 'ov-small'), note, acts);
  const rough = b.state === 'guess';
  const letter = rough ? 'D' : skull.evidence;
  const said = b.mode === 'around' ? t('reaper.say.around', { role: lower1(role) || t('reaper.these') })
    : b.below ? t('reaper.say.below', { hi: fmtSkull(b.hi), tol: b.tolerance }) : t('reaper.say.band', { value: fmtSkull(b.value), tol: b.tolerance });
  return answer('reach', q, line([reachText(b), ' ', word(letter)]), [sub(said), skullDrawing(b), rough && b.mode !== 'around' ? sub(t('reaper.legend')) : null, note], acts);
}

// The answers of a library build as lines of text, for the build as opened, from the figures the library publishes.
export function libraryLines(entry, doc, c) {
  const k = entry.kb;
  if (!k) return [];
  const out = [];
  const add = (text, letter) => out.push(`${text} (${evidenceWord(letter)})`);
  if (k.damage) {
    const p = placeBuild(c.styles, libraryStyle(entry) || (doc && doc.build.engine.value), k.damage, k.engine_version);
    if (p.status === 'placed') add(t('forum.hit', { where: thirdsText(p.thirds).toLowerCase(), n: p.n, style: styleName(p.label) }), k.damage.evidence);
  }
  if (k.leveling) add(t('forum.level', { score: Math.round(k.leveling.value) }), k.leveling.evidence);
  if (Number.isFinite(k.rules_errors)) out.push(k.rules_errors ? t(k.rules_errors === 1 ? 'rule.one' : 'rule.many', { n: k.rules_errors }) : t('desk.share.rules.ok'));
  if (k.reaper) {
    const b = bandView({ scored: true, skull: k.reaper }, c);
    if (b.mode !== 'none' && b.mode !== 'wide') add(forumReaper(b), b.state === 'guess' ? 'D' : k.reaper.evidence);
  }
  if (entry.kit) out.push(kitText(entry, doc, 'desk.share.kit'));
  return out;
}

// ---------------------------------------------------------------- where to gain

// What taking an item off costs at worst, in percent of the DPS or of the effective hit points (0 or below).
const worst = (r) => Math.min(0, r.dps_pct || 0, r.ehp_pct || 0);

// The three worn slots whose item costs the least when taken off, in damage and in survival, and every line that counts for nothing.
export function gains(doc, slots) {
  const strips = stripList(doc);
  const by = new Map(strips.map((s) => [s.slot, s]));
  const lines = strips.map((s) => ({ slot: s.slot, dead: s.lines.filter((l) => l.state === 'beaten' || l.state === 'inactive') })).filter((x) => x.dead.length)
    .sort((a, b) => b.dead.length - a.dead.length);
  let least = null;
  if (slots.status === 'ok') {
    least = (slots.data.rows || []).filter((r) => by.get(r.slot) && by.get(r.slot).item)
      .map((r) => ({ ...r, item: by.get(r.slot).item, lines: by.get(r.slot).lines.length, counted: by.get(r.slot).lines.filter((l) => l.state === 'counted').length }))
      .sort((a, b) => worst(b) - worst(a) || b.dps - a.dps || b.ehp_pct - a.ehp_pct || a.counted - b.counted).slice(0, 3);
  }
  // a two-handed weapon and a bow take both hands; anything held beside handwraps ends the monk's stance
  const noOffHand = doc.gear.slots.some((s) => s.slot === 'Weapon1' && s.weapon && (s.weapon.handed === 'two-handed' || /^(Handwraps|Longbow|Shortbow)$/.test(s.weapon.type)));
  const empty = doc.gear.slots.filter((s) => !s.item && s.slot !== 'Quiver' && !(noOffHand && s.slot === 'Weapon2')).map((s) => s.slot);
  return { least, lines, empty, total: lines.reduce((n, x) => n + x.dead.length, 0) };
}

const slotName = (s) => { const k = 'desk.slot.' + s; const v = t(k); return v === k ? s : v; };
const openSlot = (slot, k) => h('button', { type: 'button', class: 'link ov-slot', 'data-open': slot, 'data-k': k + ':' + slot }, slotName(slot));

export function bringsText(r) {
  const parts = [Math.abs(r.dps_pct) < fmt.SAME_PCT ? t('desk.ov.least.none') : t('desk.ov.least.dps', { n: fmt.signed(Math.round(r.dps)), p: fmt.signed(r.dps_pct, 1) })];
  if (Math.abs(r.ehp_pct) >= fmt.SAME_PCT) parts.push(t('desk.ov.least.ehp', { n: fmt.signed(r.ehp_pct, 1) }));
  return parts.join(', ');
}

export function gainSection(doc, slots) {
  const g = gains(doc, slots);
  const head = h('h3', { id: 'ov-gain' }, t('desk.ov.gain'));
  if (!doc.gear.slots.some((s) => s.item)) return h('section', { class: 'ov-gain', 'aria-labelledby': 'ov-gain' }, head, h('p', { class: 'ov-sub' }, t('desk.ov.bare'), ' ', openSlot('Weapon1', 'ov:empty')));
  const least = g.least === null ? h('p', { class: 'ov-sub' + (slots.status === 'wait' ? ' wait' : '') }, slots.status === 'wait' ? aheadText(slots.ahead, t('desk.ov.least.wait')) : t('desk.loses.off'))
    : !g.least.length ? h('p', { class: 'ov-sub' }, t('desk.ov.least.empty'))
    : h('ul', { class: 'ov-least' }, g.least.map((r) => h('li', null,
      h('p', null, openSlot(r.slot, 'ov:least'), ' ', h('span', { class: 'ov-item' }, r.item)),
      h('p', { class: 'ov-sub' }, bringsText(r), '. ', r.lines ? t('desk.ov.least.lines', { n: r.counted, all: r.lines }) : t('desk.ov.least.nolines'), r.lost.length ? t('desk.ov.least.lost', { list: r.lost.slice(0, 3).map((x) => x.label).join(', ') }) : ''))));
  const dead = !g.total ? h('p', { class: 'ov-sub' }, t('desk.ov.dead.none')) : [
    h('p', { class: 'ov-sub' }, t(g.total === 1 ? 'desk.ov.dead.one' : 'desk.ov.dead.n', { n: g.total, slots: g.lines.length })),
    h('ul', { class: 'ov-dead' }, g.lines.slice(0, 4).map((x) => h('li', null, h('p', null, openSlot(x.slot, 'ov:dead'), ' ', h('span', { class: 'ov-item' }, t('desk.ov.dead.count', { n: x.dead.length }))), deadLines(x.dead.slice(0, 2))))),
    g.lines.length > 4 || g.lines.some((x) => x.dead.length > 2) ? h('details', { class: 'ov-more' }, h('summary', { 'data-k': 'ov:dead' }, t('desk.ov.dead.all', { n: g.total })),
      h('ul', { class: 'ov-dead' }, g.lines.map((x) => h('li', null, h('p', null, openSlot(x.slot, 'ov:all')), deadLines(x.dead))))) : null];
  return h('section', { class: 'ov-gain', 'aria-labelledby': 'ov-gain' },
    head,
    g.empty.length ? h('p', { class: 'ov-sub ov-flag' }, t('desk.ov.empty'), ' ', g.empty.map((s, i) => [i ? ', ' : '', openSlot(s, 'ov:empty')])) : null,
    h('div', { class: 'ov-cols' },
      h('div', null, h('h4', null, t('desk.ov.least')), g.least && g.least.length ? h('p', { class: 'ov-sub' }, t('desk.ov.least.how')) : null, least),
      h('div', null, h('h4', null, t('desk.ov.dead')), dead)));
}
function deadLines(list) {
  return h('ul', null, list.map((l) => h('li', null, h('i', { class: 'mark m-' + l.state, 'aria-hidden': 'true' }), h('span', null, l.text),
    h('small', null, l.state === 'beaten' ? t('desk.beaten.by', { by: l.by }) : t('desk.state.inactive')))));
}

// ---------------------------------------------------------------- what the answers rest on

export function behind(doc, entry, c) {
  const vm = entry.vm;
  const kids = [];
  if (vm) {
    const prov = vm.provenance;
    if (vm.engine && vm.role) kids.push(h('p', null, t(vm.engine.status === 'chosen' ? 'verdict.read_as.you' : 'verdict.read_as', { what: assessedAs(vm) }), ' ', t('desk.ov.readas')));
    if (prov && prov.status === 'found') {
      const r = prov.row;
      kids.push(h('p', null, t('verdict.written', { update: r.written_for_update || '?' }), ' ', r.source_url ? h('a', { class: 'link', href: r.source_url, rel: 'noopener noreferrer' }, r.author || r.name) : r.author || ''));
    } else if (entry.source.kind === 'example') kids.push(h('p', null, t('verdict.sample')));
    if (vm.index) kids.push(h('p', null, t('index.label'), ' ', h('b', null, fmtIndex(vm.index.value)), ' ', word(vm.index.evidence), '. ', t('index.note', { what: assessedAs(vm) })));
    if (vm.ehp) {
      const sk = vm.ehp.unit_params && Number.isFinite(vm.ehp.unit_params.skull) ? vm.ehp.unit_params.skull : 6;
      kids.push(h('p', null, sk ? t('surv.what', { skull: sk }) : t('surv.what0'), ' ', h('b', null, fmt.num(vm.ehp.value)), ' ', word(vm.ehp.evidence), ' ', t('desk.ov.ehp.mix')));
    }
    if (vm.confidence) kids.push(h('p', null, t('confidence.label'), ': ', t('confidence.' + vm.confidence.level), '. ', vm.confidence.reasons.map((m) => [msgNode(m), ' '])));
  } else if (entry.row) {
    kids.push(h('p', null, entry.row.source_url ? h('a', { class: 'link', href: entry.row.source_url, rel: 'noopener noreferrer' }, t('desk.ov.author', { author: entry.row.author || entry.row.name })) : ''),
      entry.row.written_for_update ? h('p', null, t('verdict.written', { update: entry.row.written_for_update })) : null,
      h('p', null, t('desk.ov.library')));
  }
  kids.push(h('h4', null, t('detail.legend')), h('p', null, t('detail.legend.how')),
    h('ul', { class: 'ov-legend' }, LETTERS.map((l) => h('li', null, h('b', null, evidenceWord(l)), ' = ', legendText(l)))));
  const data = vm ? stampLines(vm, c) : [t('desk.ov.data', { update: doc.data.game_update, date: doc.data.refreshed_on, engine: String(doc.engine_version).slice(0, 8) })];
  kids.push(h('h4', null, t('detail.data')), data.map((x) => h('p', null, x)));
  kids.push(h('p', null, h('a', { class: 'link', href: vm ? reportHref(vm) : '/improve#report' }, t('report.title')), ' · ', h('a', { class: 'link', href: '/model' }, t('nav.model'))));
  return h('details', { class: 'ov-behind' }, h('summary', { 'data-k': 'ov:behind' }, t('desk.ov.behind')), h('div', null, kids));
}

export function overview(state) {
  const { doc, docA, work, entry, survival, slots, c } = state;
  const stale = entry.vm ? staleBanner(entry.vm, c.today) : null;
  const gearChanged = work.gear !== null || !!work.character;
  const role = entry.vm && entry.vm.role ? assessedAs({ engine: { value: entry.vm.role.value }, role: entry.vm.role }) : '';
  return h('div', { class: 'ov' },
    stale ? h('p', { class: 'ov-stale' }, stale) : null,
    h('div', { class: 'ov-answers' },
      hitAnswer(doc, docA, work, entry, c.styles),
      levelAnswer(doc, entry, !!work.character),
      ruleAnswer(doc, entry, gearChanged, !!work.character),
      reachAnswer(doc, entry, survival, c, (entry.vm && entry.vm.role && entry.vm.role.value) || role)),
    gainSection(doc, slots),
    behind(doc, entry, c));
}

// ---------------------------------------------------------------- the tab

let reach = { key: '', status: 'idle', data: null }, timer = 0;

// The Reaper reach of a changed version: the view "survival", asked once the figures of the change are in.
function survivalOf(ctx, entry) {
  const { store, doc } = ctx;
  const w = store.work;
  // a carried build opens with stances of its own (source.opened): they are not the reader's change
  const opened = w.gear === null && !w.character && !w.engine && stable(w.conditions.toggles || {}) === stable(store.source.opened?.toggles || {});
  if (opened && !unrated(entry)) return null;
  const key = keyOf(store.source) + stable({ g: w.gear, c: w.character || null, t: w.conditions.toggles || null, e: w.engine });
  if (reach.key === key) return reach;
  if (store.status !== 'idle' || !doc) return { key, status: 'pending' };
  reach = { key, status: 'pending', data: null, opened };
  const mine = reach;
  clearTimeout(timer);
  timer = setTimeout(() => {
    if (reach !== mine) return;
    store.query('survival').then((data) => { mine.status = 'ok'; mine.data = data; }, () => { mine.status = 'failed'; }).then(() => { if (reach === mine) ctx.refresh(); });
  }, 700);
  return mine;
}

registerTab({
  key: 'overview', label: 'desk.tab.overview',
  mount(node, ctx) {
    this.node = node;
    loadStyle('overview');
    loadWords().then(() => { this.ready = true; ctx.refresh(); }, () => { node.textContent = ctx.t('desk.err.network'); });
  },
  update(ctx) {
    const { doc, store } = ctx;
    if (!doc || !this.ready) return;
    const entry = reportFor(ctx);
    if (!entry.common) {                    // the catalogue and the library figures come with the first answer
      ctx.render(this.node, h('div', { class: 'ov' }, h('p', { class: 'ov-sub wait' }, t('desk.ov.wait'))));
      return;
    }
    const open = new Set([...this.node.querySelectorAll('details[open] > summary')].map((x) => x.getAttribute('data-k')));
    ctx.render(this.node, overview({ doc, docA: store.docOf('A'), work: store.work, entry, survival: survivalOf(ctx, entry), slots: store.slots, c: { ...entry.common, today: new Date() } }));
    for (const s of this.node.querySelectorAll('details > summary')) if (open.has(s.getAttribute('data-k'))) s.parentNode.open = true;
  },
});

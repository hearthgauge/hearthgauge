// One-screen verdict (FRONTEND-4) and stamps (FRONTEND-9). Pure functions over the view model
// from adapter.js; they return nodes (vdom.js) and never touch the DOM or the network.
import { h } from './vdom.js';
import { t } from './i18n.js';
import { fig, badge, badgeWord, fmtIndex, fmtSkull, legendText, evidenceWord, LETTERS } from './evidence.js';
import { msgNode } from './messages.js';
import { freshnessAt } from './adapter.js';
import { bandBadgeState, bandMaxWidth, survivabilityState } from './claims.js';
import { lookup } from './catalogue.js';
import { authorNodes } from './provenance.js';
import { hitSection, ruleSection, levelSection, lower1 } from './answers.js';

export const REAPER_MIN = 1;
export const REAPER_MAX = 10;
export const STALE_DAYS = 30;

// Band logic (D6). mode: 'band' (C, narrow enough to headline), 'wide' (C but wider than the
// registry limit: the band moves under the index), 'around' (any other letter), 'none'.
// A role whose skulls were never compared with player reports: low, middle or high part of the scale, because one skull would claim more than that.
export const coarse = (v) => (v < REAPER_MIN ? { lo: 0, hi: 0 } : v < 3.5 ? { lo: 1, hi: 3 } : v < 6.5 ? { lo: 4, hi: 6 } : { lo: 7, hi: 10 });

export function bandView(vm, { tolerance, claims }) {
  const s = vm.skull;
  if (!vm.scored || !s || !Number.isFinite(s.value)) return { mode: 'none' };
  const value = s.value;
  if (s.evidence !== 'C') return { mode: 'around', ...coarse(value), value, state: 'guess', experimental: true };
  const clamp = (n) => Math.min(REAPER_MAX, Math.max(REAPER_MIN, n));
  const lo = clamp(Math.round(value - tolerance));
  const hi = Math.max(lo, clamp(Math.round(value + tolerance)));
  const state = bandBadgeState(claims);
  const wide = hi - lo + 1 > bandMaxWidth(claims);      // R2 to R8 counts 7 skulls
  // A value under R1 keeps its tolerance band but prints "Below R1" (bandText), never "R1 to R3".
  return { mode: wide ? 'wide' : 'band', lo, hi, value, state, tolerance, experimental: false, below: value < REAPER_MIN };
}

export function bandText(b) {
  if (b.mode === 'one') return fmtSkull(b.value);
  if ((b.mode === 'around' || b.below) && b.value < REAPER_MIN) return t('band.below', { min: fmtSkull(REAPER_MIN) });
  if (b.mode === 'around') return b.hi === REAPER_MAX ? t('band.from', { lo: fmtSkull(b.lo) }) : t('band.range', { lo: fmtSkull(b.lo), hi: fmtSkull(b.hi) });
  return t('band.range', { lo: fmtSkull(b.lo), hi: fmtSkull(b.hi) });
}

// Whole days between an ISO date (YYYY-MM-DD) and today; null when the date is unreadable.
export function staleDays(refreshedOn, today = new Date()) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(refreshedOn || '');
  if (!m) return null;
  const then = Date.UTC(+m[1], +m[2] - 1, +m[3]);
  const now = Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate());
  return Math.floor((now - then) / 86400000);
}

// Freshness banner (schema 1.3 `freshness`, derived by adapter.adaptFreshness): 'behind' says a newer game update
// exists than the one the data comes from; 'old' is the 30-day rule. Text from the catalogue (freshness.*).
export function freshnessBanner(vm, today = new Date()) {
  const f = freshnessAt(vm.freshness, today);
  if (!f || f.state === 'fresh' || !f.state) return null;
  const given = f.message && f.message.key ? lookup(f.message.key, f.message.params) : null;
  if (given) return given;                             // the server computed the state and named its sentence (report 1.3.1)
  if (f.state === 'behind' && f.latest) {
    return lookup('freshness.behind', { update: f.dataUpdate, latest: f.latest.number, date: f.latest.date, n: f.days });
  }
  if (f.state === 'old') return lookup('freshness.old', { n: f.days, update: f.dataUpdate });
  return null;
}

export function staleBanner(vm, today) {
  const fb = freshnessBanner(vm, today);
  if (fb) return fb;
  if (vm.freshness) return null;                       // 1.3: the stamp decided (fresh), no second opinion
  const d = staleDays(vm.stamps.refreshedOn, today);
  return d !== null && d > STALE_DAYS ? t('stamp.stale', { n: d }) : null;
}

export function stampLines(vm, { calibratedOnUpdate }) {
  const s = vm.stamps;
  return [
    t('stamp.data', { sha: s.builderSha.slice(0, 7), update: s.gameUpdate, date: s.refreshedOn }),
    t('stamp.fit', { update: calibratedOnUpdate, engine: s.engineVersion.slice(0, 8) }),
  ];
}

const classesText = (b) => b.classes.map((c) => `${c.name} ${c.levels}`).join(' / ');
const label = (prefix, v) => lookup(prefix + '.' + v) || v;
// Display name of an engine or a role: the report's own name_key first (1.3.1), else the catalogue key built from the value.
const nameOf = (prefix, o) => (o && o.name && o.name.key && lookup(o.name.key, o.name.params)) || label(prefix, o && o.value);
const plain = (...kids) => h('span', { 'data-plain': true }, kids);
// Who, what, read as what. The author line appears only when the browser found the build in the library.
function headerBlock(vm, ctx) {
  const facts = [vm.build.race, classesText(vm.build), t('verdict.level', { level: vm.build.level })].filter(Boolean).join(', ');
  const main = [
    h('h2', { id: 'verdict-title', tabindex: '-1', class: 'build-name', 'data-plain': true }, (vm.build.name || t('verdict.unnamed')).slice(0, 60)),
    h('p', { class: 'meta', 'data-plain': true }, facts,
      vm.engine && vm.role ? ['. ', h('span', { class: 'read-as' }, t(vm.engine.status === 'chosen' ? 'verdict.read_as.you' : 'verdict.read_as', { what: assessedAs(vm) }), ctx.engineNode ? [' ', ctx.engineNode] : null)] : null),
  ];
  const prov = vm.provenance;
  if (prov && prov.status === 'found') {
    main.push(h('p', { class: 'meta author-line' }, authorNodes(prov.row),
      prov.row.written_for_update ? h('span', { 'data-plain': true }, ' ', t('verdict.written', { update: prov.row.written_for_update })) : null));
  } else if (ctx.sample) main.push(h('p', { class: 'meta', 'data-plain': true }, t('verdict.sample')));
  const acts = [];
  if (ctx.onCompare) acts.push(h('button', { type: 'button', class: 'btn btn-primary', id: 'btn-compare', onclick: ctx.onCompare }, t('action.compare')));
  if (ctx.onAgain) acts.push(h('button', { type: 'button', class: 'btn' + (ctx.onCompare ? ' btn-quiet' : ' btn-primary'), id: 'btn-again', onclick: ctx.onAgain }, t(ctx.onCompare ? 'result.back' : 'verdict.own')));
  else if (ctx.againHref) acts.push(h('a', { class: 'btn btn-primary', href: ctx.againHref }, t('verdict.own')));
  return h('header', { class: 'sheet-hd' }, h('div', { class: 'hd-main' }, main), acts.length ? h('div', { class: 'hd-actions' }, acts) : null);
}

// The Reaper scale (signature). Drawn only from the band view; its text twin is the headline.
// Ten cells; the range is hatched (rough guess) or filled (estimate) under a bracket; a position without
// a known margin is a dotted cell; an estimate under R1 points off the scale. Never a single bare skull.
export function scaleNode(b) {
  if (!b || b.mode === 'none') return null;
  const kind = b.mode === 'around' ? (b.value < REAPER_MIN ? 'below' : 'around') : b.mode;
  const cells = [];
  for (let i = REAPER_MIN; i <= REAPER_MAX; i++) {
    const inside = kind !== 'below' && i >= b.lo && i <= b.hi;
    cells.push(h('li', { class: inside ? 'in' : null }, h('span', null, 'R' + i)));
  }
  const top = kind !== 'below' ? h('span', { class: `bracket s${b.lo} e${b.hi}`, 'aria-hidden': 'true' })
    : kind === 'below' ? h('span', { class: 'below-mark', 'aria-hidden': 'true' }, t('scale.below')) : null;
  return h('figure', { class: `scale scale-${kind} scale-${b.state}`, 'data-plain': true },
    h('div', { class: 'scale-track', role: 'img', 'aria-label': t('scale.aria', { band: reachTwin(b), badge: badgeWord(b.state) }) },
      top,
      h('ol', { class: 'cells', 'aria-hidden': 'true' }, cells),
      h('div', { class: 'ticks', 'aria-hidden': 'true' })),);
}

// "melee, two-handed fighting" rather than "melee, melee, two-handed fighting": the engine name alone when it names the role.
export function assessedAs(vm) {
  if (!vm.engine || !vm.role) return '';
  const role = nameOf('role', vm.role);
  const engine = nameOf('engine', vm.engine);
  return String(engine).toLowerCase().includes(String(role).toLowerCase()) ? engine : `${role}, ${engine}`;
}

// One statement: the most likely skull, or the range when the margin spans it; the line under it says how far the margin goes.
// A value under R1 with a margin reads "Most likely below R1": the line under it gives the other end ("R3 at the very most"), so the two agree.
export function reachText(b) {
  if (b.mode === 'none') return t('reaper.none');
  return b.below && b.mode !== 'around' ? t('band.below.likely', { min: fmtSkull(REAPER_MIN) }) : bandText(b);
}
// What the scale says for a screen reader: the headline and, under R1, the far end of the margin.
export const reachTwin = (b) => (b.below && b.mode !== 'around' ? t('band.below.twin', { min: fmtSkull(REAPER_MIN), hi: fmtSkull(b.hi) }) : reachText(b));
export function reachSection(vm, ctx) {
  const b = bandView(vm, ctx);
  const letter = vm.skull ? vm.skull.evidence : 'D';
  const kids = [h('h' + (ctx.level || 3), { class: 'q', id: 'reach-title' }, t('reaper.q'))];
  if (b.mode === 'none') kids.push(h('p', { class: 'answer answer-s' }, t('reaper.none')));
  else {
    // A range whose badge is capped (the registry state) reads "rough", as the method page says, not the estimate its letter C would print.
    const rough = b.state === 'guess' && letter !== 'D';
    kids.push(h('p', { class: 'answer' }, fig(reachText(b), letter, { state: b.state, word: rough ? evidenceWord('D') : null, legend: rough ? t('reaper.legend') : null })));
    kids.push(h('p', { class: 'say', 'data-plain': true }, b.mode === 'around' ? t('reaper.say.around', { role: lower1(nameOf('role', vm.role)) || t('reaper.these') })
      : b.below ? t('reaper.say.below', { hi: fmtSkull(b.hi), tol: b.tolerance }) : t('reaper.say.band', { value: fmtSkull(b.value), tol: b.tolerance })));
    kids.push(scaleNode(b));
  }
  return h('section', { class: 'ans', 'aria-labelledby': 'reach-title' }, kids);
}

// The EHP skull comes from the report (unit_params), not from a fixed label.
function survWhat(vm) {
  const up = vm.ehp && vm.ehp.unit_params;
  const sk = up && Number.isFinite(up.skull) ? up.skull : 6;
  return sk === 0 ? t('surv.what0') : t('surv.what', { skull: sk });
}

function survivability(vm, ctx) {
  if (!vm.ehp) return null;
  return [h('h4', null, t('surv.title')),
    h('p', { class: 'index' }, h('span', { 'data-plain': true }, survWhat(vm)), ' ',
      fig(Math.round(vm.ehp.value).toLocaleString('en-US'), vm.ehp.evidence, { state: survivabilityState(ctx.claims, vm.ehp.evidence) }))];
}

function detailPanel(vm, ctx, stamps) {
  return h('details', { class: 'detail' },
    h('summary', null, t('detail.title')),
    h('div', { class: 'detail-body' },
      vm.index ? [h('h4', null, t('detail.model')),
        h('p', { class: 'index' }, t('index.label'), ' ', fig(fmtIndex(vm.index.value), vm.index.evidence)),
        h('p', { class: 'note', 'data-plain': true }, t('index.note', { what: assessedAs(vm) || nameOf('role', vm.role) }))] : null,
      survivability(vm, ctx),
      vm.confidence ? [h('h4', null, t('confidence.label')), h('p', { class: 'note', 'data-plain': true }, t('confidence.' + vm.confidence.level), '. ', vm.confidence.reasons.length ? msgNode(vm.confidence.reasons[0]) : null)] : null,
      h('h4', null, t('detail.legend')),
      h('p', { class: 'note', 'data-plain': true }, t('detail.legend.how')),
      h('ul', { class: 'legend' }, LETTERS.map((l) => h('li', null, h('strong', null, evidenceWord(l)), ' = ', legendText(l)))),
      vm.confidence && vm.confidence.reasons.length > 1 ? [h('h4', null, t('detail.confidence')), h('ul', null, vm.confidence.reasons.slice(1).map((m) => h('li', { 'data-plain': true }, msgNode(m))))] : null,
      h('h4', null, t('detail.data')), stamps.map((l) => h('p', { class: 'note stamp', 'data-plain': true }, l))));
}

// ctx: {tolerance, calibratedOnUpdate, claims, today, styles, onCompare, onAgain, againHref, engineNode, shareNode, reportNode}
// The page asks four questions and answers each in words. Nothing is said twice: what a figure rests on is behind its letter, and what is out
// of date is in "All the figures" with the data stamp. The one general note of the site is its footer line.
export function renderVerdict(vm, ctx) {
  const stale = staleBanner(vm, ctx.today);
  const lines = [...(stale ? [stale] : []), ...stampLines(vm, ctx)];
  const sheet = [headerBlock(vm, ctx)];
  const extra = [ctx.shareNode || null, ctx.reportNode || null].filter(Boolean);
  const next = extra.length ? h('section', { class: 'ans do', 'aria-labelledby': 'do-title' }, h('h3', { class: 'q', id: 'do-title' }, t('next.q')), h('div', { class: 'actions' }, extra)) : null;
  if (!vm.scored) {
    sheet.push(h('div', { class: 'answers' },
      h('section', { class: 'ans', 'aria-labelledby': 'notrated-title' }, h('h3', { class: 'q', id: 'notrated-title' }, t('notscored.q')),
        // data-plain: the reason may quote model counts ("0 of 884"), which are not model outputs
        h('p', { class: 'answer answer-s' }, t('notscored.title')), h('p', { class: 'say', 'data-plain': true }, vm.notScored ? msgNode(vm.notScored) : t('notscored.generic'))),
      ruleSection(vm, ctx), next));
  } else {
    sheet.push(h('div', { class: 'answers' }, h('div', { class: 'col' }, hitSection(vm, ctx), levelSection(vm, ctx)), h('div', { class: 'col' }, ruleSection(vm, ctx), reachSection(vm, ctx), next)));
  }
  sheet.push(detailPanel(vm, ctx, lines));
  return h('article', { class: 'verdict', 'aria-live': 'off' }, h('div', { class: 'sheet' }, h('div', { class: 'sheet-in' }, sheet)));
}

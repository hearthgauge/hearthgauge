// The four answers of a result: how hard it hits, whether it follows the rules, how it levels, how far it solos in Reaper.
// Each section is one question, one answer in words, one drawing, one line that explains it. Pure views (vdom), no fetch.
import { h } from './vdom.js';
import { t } from './i18n.js';
import { fig } from './evidence.js';
import { msgNode } from './messages.js';
import { groupFindings, ruleState, leastCertain, withNotes } from './rules.js';
import { placeBuild, readLevels, thirdsKey } from './placement.js';

// "Save-DC caster" inside a sentence: only the first letter changes.
export const lower1 = (x) => (x ? x.charAt(0).toLowerCase() + x.slice(1) : x);
// ctx.level: the heading level of the questions (3 under the h2 of a result, 2 on a build page).
const q = (id, text, ctx) => h('h' + ((ctx && ctx.level) || 3), { class: 'q', id }, text);
const answer = (kids, cls = '') => h('p', { class: ('answer ' + cls).trim() }, kids);
const plain = (cls, ...kids) => h('p', { class: cls, 'data-plain': true }, kids);

// ---- how hard does it hit?
export function thirdsText([a, b]) {
  return t(thirdsKey([a, b]));
}

// Every library build is a tick, this build is the tall mark, its interval is hatched. The words above say the same thing.
export function stripNode(p, label) {
  const line = (x, cls, y) => h('line', { class: cls, x1: x.toFixed(2), x2: x.toFixed(2), y1: y, y2: 60 });
  return h('figure', { class: 'strip', 'data-plain': true },
    h('p', { class: `strip-you at-${Math.round(p.you.x / 5) * 5}`, 'aria-hidden': 'true' }, t('hit.you')),
    h('svg', { viewBox: '0 0 100 60', preserveAspectRatio: 'none', role: 'img', 'aria-label': label },
      h('defs', null, h('pattern', { id: 'hatch', width: '1.1', height: '7', patternUnits: 'userSpaceOnUse' }, h('path', { d: 'M0 7 1.1 0', class: 'hatch-line' }))),
      h('rect', { class: 'strip-range', fill: 'url(#hatch)', x: p.you.lo.toFixed(2), width: Math.max(0.6, p.you.hi - p.you.lo).toFixed(2), y: 22, height: 38 }),
      p.points.map((b) => line(b.x, 'strip-build', 36)), line(p.you.x, 'strip-mark', 6)),
    h('div', { class: 'axis', 'aria-hidden': 'true' }, h('span', null, t('hit.less')), h('span', null, t('hit.more'))));
}

export function hitSection(vm, ctx) {
  const style = vm.engine && vm.engine.value;
  const p = placeBuild(ctx.styles, style, vm.index, vm.stamps.engineVersion);
  const kids = [q('hit-title', t('hit.q'), ctx)];
  if (!vm.index) kids.push(answer(t('hit.none'), 'answer-s'));
  else if (p.status === 'placed') {
    const words = thirdsText(p.thirds);
    kids.push(answer(fig(words, vm.index.evidence)));
    kids.push(plain('say', t('hit.of', { n: p.n, style: lower1(p.label) }), Number(vm.build.level) < 34 ? ' ' + t('hit.level', { level: vm.build.level }) : ''));
    kids.push(stripNode(p, t('hit.aria', { where: words.toLowerCase(), n: p.n, style: lower1(p.label) })));
    kids.push(h('p', { class: 'next' }, h('a', { href: '/kb?style=' + encodeURIComponent(style) }, t('hit.see', { style: lower1(p.label) }))));
  } else {                                         // no multiple of a reference here: a bare "19 times" says more than the model knows
    kids.push(answer(p.status === 'few' && p.points ? fig(t('hit.few.title', { n: p.n }), vm.index.evidence) : t('hit.not_placed'), 'answer-s'));
    kids.push(plain('say', p.status === 'few' ? t(p.n === 1 ? 'hit.few.one' : p.n ? 'hit.few' : 'hit.few.none', { n: p.n, style: lower1(p.label) }) : t('hit.ref')));
    if (p.points) kids.push(stripNode(p, t('hit.few.aria', { n: p.n, style: lower1(p.label) })));
    if (p.status === 'few' && p.n) kids.push(h('p', { class: 'next' }, h('a', { href: '/kb?style=' + encodeURIComponent(style) }, t('hit.see', { style: lower1(p.label) }))));
  }
  return h('section', { class: 'ans', 'aria-labelledby': 'hit-title' }, kids);
}

// ---- does it follow the rules?
const ABOUT = 6;
// Some names reach the page as the game data's own ids: "InquisitiveNoHoldsBarred" reads as words.
export const readable = (x) => (/\s/.test(x) ? x : x.replace(/_/g, ' ').replace(/([a-z0-9])([A-Z])/g, '$1 $2'));
function findings(list) {
  return h('ul', { class: 'findings' }, list.map((c) => h('li', { class: 'finding finding-' + c.severity }, h('span', { class: 'finding-text' }, msgNode(c.msg)),
    c.about.length ? h('span', { class: 'about-list', 'data-plain': true }, c.about.slice(0, ABOUT).map(readable).join(', ') + (c.about.length > ABOUT ? ' ' + t('rule.more', { n: c.about.length - ABOUT }) : '')) : null)));
}
export function ruleSection(vm, ctx) {
  const r = vm.rules;
  const kids = [q('rules-title', t('rule.q'), ctx)];
  if (ruleState(r) === 'unknown') kids.push(answer(t('rule.unknown'), 'answer-s'));
  else {
    const all = groupFindings(r.checks);
    const errors = all.filter((c) => c.severity === 'error');
    const notes = all.filter((c) => c.severity !== 'error');
    const warns = notes.filter((c) => c.severity === 'warn').length;
    const broken = errors.reduce((n, c) => n + c.count, 0);               // ten enhancements over their ranks are ten broken rules on one line
    if (errors.length) {
      kids.push(answer(fig(t(broken === 1 ? 'rule.one' : 'rule.many', { n: broken }), leastCertain(errors.map((c) => c.evidence))), 'answer-s answer-bad'), findings(errors));
    } else kids.push(answer(fig(withNotes(warns), 'E'), 'answer-s'), plain('say', t(warns ? 'rule.warn.note' : 'rule.ok.note')));
    if (notes.length) kids.push(h('details', { class: 'more' }, h('summary', { 'data-plain': true }, t(errors.length ? 'rule.also' : warns ? 'rule.read' : 'rule.assumed')), findings(notes)));
  }
  return h('section', { class: 'ans', 'aria-labelledby': 'rules-title' }, kids);
}

// ---- how does it level?
const stretch = (s) => (s.from === s.to ? t('level.at', { a: s.from }) : t('level.from_to', { a: s.from, b: s.to }));
export function levelSentence(rows, upTo) {
  const r = readLevels(rows, upTo);
  if (r.even) return t('level.even');
  if (!r.weak) return '';
  const why = r.weak.driver ? t('level.why.' + r.weak.driver) : '';
  return t(why && !why.startsWith('level.why.') ? 'level.read' : 'level.read_plain', { strong: stretch(r.strong), weak: stretch(r.weak), why });
}

export function levelBars(rows, upTo, label) {
  const w = 100 / 36;
  const bar = (r) => {
    const x = ((r.level - 1) * w + 0.22).toFixed(2), width = (w - 0.44).toFixed(2);
    if (r.masked || !Number.isFinite(r.value)) return h('rect', { class: 'bar-gap', x, width, y: 0, height: 100 });
    const v = Math.max(1, Math.min(100, r.value));
    return h('rect', { class: 'bar' + (r.value < 50 ? ' bar-low' : '') + (r.level > upTo ? ' bar-past' : ''), x, width, y: (100 - v).toFixed(1), height: v.toFixed(1) });
  };
  return h('figure', { class: 'levels', 'data-plain': true },
    h('svg', { viewBox: '0 0 100 100', preserveAspectRatio: 'none', role: 'img', 'aria-label': label },
      rows.map(bar)),
    h('div', { class: 'axis axis-levels', 'aria-hidden': 'true' }, [1, 10, 20, 30, 36].map((n) => h('span', null, String(n)))),
    h('p', { class: 'key', 'aria-hidden': 'true' }, rows.some((r) => r.value < 50 && r.level <= upTo) ? h('span', { class: 'k k-low' }, t('level.key.low')) : null,
      upTo < 36 ? h('span', { class: 'k k-past' }, t('level.key.past', { level: upTo })) : null, rows.some((r) => r.masked) ? h('span', { class: 'k k-gap' }, t('level.key.gap')) : null));
}
// The frame of the chart while the levels are being worked out: same height, so nothing moves when they arrive.
function levelsFrame() {
  return h('div', { class: 'levels levels-wait', 'aria-hidden': 'true' });
}

export function levelSection(vm, ctx = {}) {
  const L = vm.leveling;
  const kids = [q('level-title', t('level.q'), ctx)];
  if (L && L.status === 'pending') kids.push(h('p', { class: 'say wait', role: 'status', 'data-plain': true }, t('level.wait')), levelsFrame());
  else if (L && L.status === 'failed') {
    kids.push(answer(t('level.failed'), 'answer-s'), h('p', { class: 'say' }, L.why || t('level.failed.why')));
    if (ctx.onRetryLevels && L.retry !== false) kids.push(h('p', { class: 'retry' }, h('button', { type: 'button', class: 'btn', onclick: ctx.onRetryLevels }, t('level.retry'))));
  } else if (!L || L.status !== 'computed' || !L.score) {            // no block at all (an older report) or not asked for: said, never an endless wait
    kids.push(answer(t('level.none'), 'answer-s'));
    if (L && L.reason) kids.push(plain('say', L.reason.key === 'leveling.reason.role' ? t('level.none.role') : L.reason.key === 'leveling.reason.not_requested' ? t('level.none.not_run') : msgNode(L.reason)));
  } else {
    const upTo = Number(vm.build.level) || 36;
    const said = levelSentence(L.rows, upTo);
    kids.push(answer([fig(h('span', null, String(Math.round(L.score.value)), h('small', null, ' ' + t('level.of'))), L.score.evidence)]));
    kids.push(plain('say', t('level.on'), ' ', said));
    kids.push(plain('say', t(upTo < 20 ? 'level.first_low' : 'level.first', { level: upTo })));
    kids.push(levelBars(L.rows, upTo, t('level.aria', { score: Math.round(L.score.value), said })));
    kids.push(h('details', { class: 'more' }, h('summary', null, t('level.table')), levelTable(L.rows, upTo)));
  }
  return h('section', { class: 'ans', id: 'level-answer', 'aria-labelledby': 'level-title' }, kids);
}

// upTo: the build's level; the levels after it are marked as the chart marks them.
export function levelTable(rows, upTo = 36) {
  return h('div', { class: 'scroll', tabindex: '0', role: 'region', 'aria-label': t('level.table'), 'data-plain': true }, h('table', null,
    h('thead', null, h('tr', null, ['level.col.level', 'level.col.score', 'level.col.range', 'level.col.why'].map((k) => h('th', { scope: 'col' }, t(k))))),
    h('tbody', null, rows.map((r) => h('tr', null, h('th', { scope: 'row' }, String(r.level)),
      r.level > upTo ? h('td', { colspan: '3' }, t('level.key.past', { level: upTo }))
        : r.masked || !Number.isFinite(r.value) ? h('td', { colspan: '3' }, t('level.hidden'))
        : [h('td', null, String(Math.round(r.value))), h('td', null, `${Math.round(r.lo)} to ${Math.round(r.hi)}`), h('td', null, r.driver ? t('level.what.' + r.driver) : t('level.estimated'))])))));
}

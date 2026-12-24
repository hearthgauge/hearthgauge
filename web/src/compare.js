// Compare view (FRONTEND-7). Wording follows D7 and D4: overlapping intervals are the same group and never name a winner; apart, one build is in a higher group (never ahead, never a rank),
// and nothing here shows a ratio, a percentage or a delta. compareView() is pure and returns
// the strings; renderCompare() turns them into nodes.
import { h } from './vdom.js';
import { t } from './i18n.js';
import { badge } from './evidence.js';
import { msgNode } from './messages.js';

const WHO = { a_higher: 'a', b_higher: 'b' };
const LOWER = { a_higher: 'compare.lower.b', b_higher: 'compare.lower.a', equal: 'compare.same' };

// cmp: adaptCompare() result. names: {a, b} build names. tolerance: skulls (from meta).
export function compareView(cmp, names, tolerance) {
  const nameOf = (side) => t('compare.build.' + side, { name: (names && names[side]) || t('verdict.unnamed') });
  // The same build before and after one change carries one name twice: say which is which.
  const same = names && names.a && names.a === names.b;
  const labels = same ? [t('compare.build.a.before', { name: names.a }), t('compare.build.b.after', { name: names.b })] : [nameOf('a'), nameOf('b')];
  if (!cmp.comparable || !cmp.overall) return { kind: 'not_comparable', headline: t('compare.not.title'), reason: cmp.reason, labels };
  const o = cmp.overall;
  const side = WHO[o.direction];
  const tie = o.intervals_overlap || !side;
  const out = {
    kind: tie ? 'overlap' : 'higher',
    headline: tie ? t('compare.tie') : t('compare.higher_group', { name: nameOf(side) }),
    sub: tie ? t('compare.tie.sub') : t('compare.ahead.sub'),
    evidence: o.evidence,
    skullLine: null,
    labels,
  };
  const k = cmp.skull;
  if (k) {
    const ks = WHO[k.direction];
    const guess = k.evidence === 'D' ? ' ' + t('compare.skull.guess') : '';
    out.skullLine = (k.within_tolerance || !ks)
      ? (k.evidence === 'D' ? t('compare.skull.none') : t('compare.skull.same', { tol: tolerance })) + guess
      : t('compare.skull.ahead', { name: nameOf(ks), tol: tolerance }) + guess;
  }
  out.changes = [...cmp.sources].sort((x, y) => x.delta_rank - y.delta_rank).slice(0, 5)
    .map((s) => t('compare.change', { name: s.name, change: t(LOWER[s.direction] || 'compare.same') }));
  out.onlyA = cmp.onlyA;
  out.onlyB = cmp.onlyB;
  return out;
}

// The comparison is a second sheet under the verdict: which builds, the headline (never a winner when the
// ranges overlap), the skull line, what changed, and the plain note.
function sheet(kids, labelled) {
  return h('section', { class: 'sheet compare', 'aria-labelledby': labelled ? 'compare-title' : null },
    h('div', { class: 'sheet-in' }, h('div', { class: 'sec' }, kids)));
}
const builds = (view) => (view.labels ? h('p', { class: 'meta', 'data-plain': true }, view.labels.join(' / ')) : null);

export function renderCompare(view) {
  if (view.kind === 'not_comparable') {
    return sheet([h('p', { class: 'cap' }, t('compare.section')), builds(view),
      h('h3', { class: 'cmp-title', id: 'compare-title', tabindex: '-1' }, view.headline), h('p', { class: 'reason' }, view.reason ? msgNode(view.reason) : null)], true);
  }
  const kids = [
    h('p', { class: 'cap' }, t('compare.section')),
    builds(view),
    h('h3', { class: 'cmp-title', id: 'compare-title', tabindex: '-1' }, view.headline, ' ', badge(view.evidence)),
    h('p', { class: 'sub' }, view.sub),
  ];
  if (view.skullLine) kids.push(h('p', null, view.skullLine));
  if (view.changes.length) kids.push(h('h4', null, t('compare.changed')), h('ul', null, view.changes.map((c) => h('li', null, c))));
  const only = (title, items) => (items.length ? [h('h4', null, title), h('ul', null, items.map((c) => h('li', null, c)))] : null);
  kids.push(only(t('compare.only.a'), view.onlyA), only(t('compare.only.b'), view.onlyB));
  kids.push(h('p', { class: 'note' }, t('compare.note')));
  return sheet(kids, true);
}

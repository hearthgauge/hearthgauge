// "Try each" and "Scan every slot": the tables of what each change gives. Pure views.
import { t } from '../../i18n.js';
import { h, ev, link, slotLabel, table, aheadText } from '../ui.js';
import * as fmt from '../format.js';
import { btn, minLevel, setName, some, sourceText } from './item.js';
import { haveMark, wantBtn } from './mark.js';
import { groupSets } from './model.js';

// base: the DPS now; with it the change is written in points too, as the head of the page writes it
const figure = (p, base) => (Math.abs(p) < fmt.SAME_PCT ? h('span', { class: 'same' }, t('desk.same'))
  : h('b', { class: p > 0 ? 'up' : 'down' }, base ? fmt.change(base * (1 + p / 100), base, { kind: 'dps' }).text : fmt.signed(p, 1) + ' %'));
// a figure computed for another version of the gear is struck: it does not hold now
export const pct = (p, stale, base) => (stale ? h('s', { class: 'struck' }, h('span', { class: 'vh' }, t('desk.sl.was') + ' '), figure(p, 0)) : figure(p, base));
// The minor artifact carries the artifact filigrees: another item in its slot loses them, which the rows do not say.
export const carrier = (doc, slot) => {
  const s = doc.gear.slots.find((x) => x.slot === slot);
  const n = ((doc.gear.value || {}).artifact_filigrees || []).filter(Boolean).length;
  return s && s.minor_artifact && n ? t('desk.sl.carrier', { item: s.item, n }) : '';
};
const where = (s) => sourceText(s);
// the columns already say "about the same"; a note every row carries is said once, above the table
export function noted(rows) {
  const notes = rows.map((r) => String(r.note || '').replace('Damage is about the same as now.', '').trim());
  const all = rows.length > 1 && notes[0] && notes.every((n) => n === notes[0]) ? notes[0] : '';
  return { all, rows: rows.map((r, i) => ({ ...r, note: all ? '' : notes[i] })) };
}
export const setsOf = (r, key) => [['gained', 'up', r.sets_gained], ['lost', 'down', r.sets_lost], ['oneaway', 'next', r.sets_next]].map(([word, cls, list]) => {
  const names = groupSets(list).map(setName);
  return names.length ? h('div', { class: 'sets-ch ' + cls }, t('desk.sl.' + word, { name: '' }), some(names, 4, word + key)) : null;
});

// The figures' evidence words and the way to how they are made.
export function legend(doc) {
  const d = doc.defence.rows[0] || {};
  return h('p', { class: 'hint legend-ev' },
    link('dps', t('desk.dps')), ' ', ev(doc.damage.total.evidence), ' ',
    link('defence:phys', t('desk.ehp.phys', { skull: doc.defence.skull })), ' ', ev(d.evidence));
}

export const waited = (at) => (at.ahead ? aheadText(at.ahead) + ' ' : '') + t('desk.sl.elapsed', { n: at.seconds });

export function progress(status) {
  return h('div', { class: 'sl-wait' },
    h('progress', { 'aria-label': status.label }),
    h('p', { role: 'status' }, status.label),
    h('p', { class: 'hint elapsed' }, waited(status)),
    btn('stop', 'stop', t('desk.sl.stop')));
}

export function rankTable(rows, caption, { stale = false, base = 0, has = null } = {}) {
  return h('div', { class: 'scroll' }, table({
    cls: 'ranked', caption,
    columns: [{ label: t('desk.sl.col.name') }, { label: t('desk.sl.col.dps'), num: true }, { label: t('desk.sl.col.ehp'), num: true }, { label: t('desk.sl.col.sets') }, { label: t('desk.sl.col.where') }, { label: t('desk.sl.col.put'), sr: true }],
    rows: rows.map((r, i) => ({
      cls: r.rules_ok ? '' : 'broken',
      cells: [
        [h('b', null, r.name), haveMark(has, r.name), h('small', null, minLevel(r.min_level, r.name)), r.note ? h('small', { class: r.rules_ok ? '' : 'down' }, r.note) : null],
        pct(r.dps_pct, stale, base), pct(r.ehp_pct, stale), setsOf(r, r.name), h('small', null, where(r.source)),
        [stale ? null : btn('put', 'put:' + i + r.name, t('desk.sl.put'), { 'data-name': r.name, 'data-slot': r.slot || '', 'data-nav': '1', 'aria-label': t('desk.sl.put.name', { name: r.name }) }), wantBtn(has, r.name)]],
    })),
  }));
}

// Ties on damage are ordered by survival, then by sets gained. Rows that change neither figure nor any set go apart.
export function byWhatChanges(rows) {
  const dps = (r) => (Math.abs(r.dps_pct) < fmt.SAME_PCT ? 0 : r.dps_pct);
  const net = (r) => (r.sets_gained || []).length - (r.sets_lost || []).length;
  const sorted = [...rows].sort((a, b) => dps(b) - dps(a) || (dps(a) ? 0 : (b.ehp_pct || 0) - (a.ehp_pct || 0) || net(b) - net(a)));
  const flat = (r) => r.rules_ok && !dps(r) && Math.abs(r.ehp_pct || 0) < fmt.SAME_PCT && !(r.sets_gained || []).length && !(r.sets_lost || []).length;
  const ties = sorted.filter(flat);
  return ties.length < 3 ? { rows: sorted, ties: [] } : { rows: sorted.filter((r) => !flat(r)), ties };
}

// hidden: rows priced and then set aside by what is owned; left, out: items the filters kept and left out before pricing
export function rankView(result, { stale, hidden, left, out, caption, doc, busy = false, moreError = '', has = null }) {
  const said = noted(result.rows);
  const split = byWhatChanges(said.rows);
  const unpriced = Math.max(0, result.screened - result.priced);
  const partly = left !== 0 && !!result.cursor && !stale;
  const none = hidden ? t('desk.sl.rank.aside', { n: unpriced }) : left === 0 ? t('desk.sl.rank.filtered', { n: out }) : t('desk.sl.rank.none');
  return [
    legend(doc),
    stale ? h('p', { class: 'stale' }, t('desk.sl.stale'), ' ', btn('try-run', 'again', t('desk.sl.again'), {})) : null,
    (result.notes || []).map((n) => h('p', { class: 'hint' }, n)),
    out ? h('p', { class: 'hint' }, t('desk.sl.filtered', { left, out })) : null,
    said.all ? h('p', { class: 'hint' }, said.all) : null,
    partly ? h('p', { class: 'row-b sl-part' }, h('span', { role: 'status' }, t(busy ? 'desk.sl.more.wait' : 'desk.sl.part.how', { n: result.computed, s: result.of })), ' ', busy ? null : btn('try-more', 'more', t('desk.sl.more.rest'), {})) : null,
    moreError ? h('p', { class: 'down', role: 'alert' }, moreError) : null,
    split.rows.length ? rankTable(split.rows, caption, { stale, base: doc.damage.total.value, has }) : split.ties.length ? null : h('p', { class: 'hint' }, none),
    split.ties.length ? h('details', { class: 'ties' }, h('summary', { 'data-k': 's-ties' }, t(split.rows.length ? 'desk.sl.ties' : 'desk.sl.ties.all', { n: split.ties.length })), rankTable(split.ties, caption, { stale, base: doc.damage.total.value, has })) : null,
    hidden ? h('p', { class: 'hint' }, t('desk.sl.hidden', { n: hidden })) : null,
    partly || left === 0 ? null : h('p', { class: 'hint' }, t(result.partial ? 'desk.sl.partial' : 'desk.sl.priced', { n: result.priced, s: result.screened })),
  ];
}

export function scanView(scan, lead, doc) {
  const running = scan.status === 'run';
  return [
    h('p', null, running ? null : btn('scan', 'scan', scan.results.length ? t('desk.sl.scan.again') : t('desk.sl.scan'), {})),
    h('p', { class: 'hint' }, t('desk.sl.scan.note', { n: scan.total })),
    running ? progress({ label: t('desk.sl.scan.at', { n: scan.done + 1, total: scan.total, slot: slotLabel(scan.current) }) + (scan.done ? ' ' + t('desk.sl.scan.left', { n: Math.ceil((scan.seconds / scan.done) * (scan.total - scan.done)) }) : ''), seconds: scan.seconds, ahead: scan.ahead }) : null,
    scan.error ? h('p', { class: 'down' }, scan.error) : null,
    scan.results.length ? legend(doc) : null,
    scan.results.some((r) => r.stale) ? h('p', { class: 'stale' }, t('desk.sl.stale.scan')) : null,
    scan.results.length ? h('h3', null, t('desk.sl.scan.lead')) : null,
    scan.results.length && !lead.length ? h('p', { class: 'hint' }, t(running ? 'desk.sl.scan.none.yet' : 'desk.sl.scan.none')) : null,
    lead.length ? h('ol', { class: 'lead' }, lead.map((x, i) => h('li', null,
      h('span', { class: 'lead-s' }, slotLabel(x.slot)), h('b', { class: 'lead-n' }, x.name, ' ', haveMark(scan.has, x.name)), h('span', { class: 'lead-v' }, t('desk.sl.col.dps') + ' ', pct(x.dps_pct, x.stale, doc.damage.total.value), ' · ' + t('desk.sl.col.ehp') + ' ', pct(x.ehp_pct, x.stale)),
      h('div', { class: 'lead-x' }, x.note ? h('p', { class: 'lead-note' }, x.note) : null, carrier(doc, x.slot) ? h('p', { class: 'lead-note' }, carrier(doc, x.slot)) : null, setsOf(x, x.slot + x.name), h('small', null, where(x.source))),
      x.stale ? (running ? null : btn('price-slot', 'lead:' + i, t('desk.sl.again'), { 'data-slot': x.slot, 'data-nav': '1', 'aria-label': t('desk.sl.again') + ': ' + slotLabel(x.slot) }))
        : btn('put', 'lead:' + i, t('desk.sl.put'), { 'data-name': x.name, 'data-slot': x.slot, 'data-nav': '1', 'aria-label': t('desk.sl.put.name', { name: x.name }) })))) : null,
    scan.results.length ? h('h3', null, t('desk.sl.scan.slots')) : null,
    scan.results.length ? table({ cls: 'scanned', caption: t('desk.sl.scan.slots'),
      columns: [{ label: t('desk.sl.col.slot') }, { label: t('desk.sl.col.top') }, { label: t('desk.sl.col.dps'), num: true }],
      rows: scan.results.map((r) => ({ cells: [
        h('button', { type: 'button', class: 'link', 'data-s': 'scan-open', 'data-slot': r.slot, 'data-k': 'so:' + r.slot }, slotLabel(r.slot)),
        ...topCells(r, doc.damage.total.value)] })) }) : null,
  ];
}


// The highest of a slot's table; one that brings nothing is said as such, so that it does not read as advice.
function topCells(r, base) {
  const [name, figures] = first(r, base);
  return [r.part ? [name, h('small', null, t('desk.sl.part', { n: r.part[0], s: r.part[1] }))] : name, figures];
}
function first(r, base) {
  const top = r.rows[0];
  if (!top) return [r.out ? t('desk.sl.rank.filtered', { n: r.out }) : t('desk.sl.rank.none'), ''];
  if (top.dps_pct >= fmt.SAME_PCT) return [top.name, pct(top.dps_pct, r.stale, base)];
  return [[t('desk.sl.nothing.higher'), h('small', null, top.name + (Math.abs(top.dps_pct) < fmt.SAME_PCT ? '' : ' ' + fmt.signed(top.dps_pct, 1) + ' %'))], ''];
}

// The changes of a scan that bring damage and break no rule, the largest first.
export const leading = (results, same = 0.3, max = 10) => results.flatMap((r) => (r.rows || []).map((x) => ({ ...x, slot: r.slot, stale: !!r.stale })))
  .filter((x) => x.dps_pct >= same && x.rules_ok).sort((a, b) => b.dps_pct - a.dps_pct).slice(0, max);

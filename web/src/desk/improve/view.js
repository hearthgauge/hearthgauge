// What the panel shows. Pure views: a state in, vdom out.
import { t } from '../../i18n.js';
import { h, slotLabel, SLOT_ORDER } from '../ui.js';
import * as fmt from '../format.js';
import { sourceText } from '../slot/item.js';
import { fillSteps, leftByReason, roundSlots, slotChanges, MAX_REQUESTS } from './run.js';

// The server's words when they say something; a sentence of our own for its limits.
export function errorText(e) {
  if (!e) return t('desk.im.err');
  if (e.code === 'too_long') return t('desk.im.err.long');
  if ((e.code === 'rate_limited' && e.reason !== 'inflight') || e.reason === 'daily_cap') {
    const wait = e.retryAfter > 0 ? t('desk.im.err.wait', { n: Math.ceil(e.retryAfter / 60) }) : t('desk.im.err.later');
    return (e.reason === 'daily_cap' ? e.message : t('desk.im.err.limit')) + ' ' + wait;
  }
  if (e.code === 'network') return t('desk.err.network');
  if ((e.code === 'bad_request' || e.code === 'unsupported_engine' || e.code === 'busy') && e.message) return [e.message, e.fix].filter(Boolean).join(' ');
  return t('desk.im.err');
}

const statLabel = (doc, key) => (key === 'dps' ? t('desk.im.goal.dps') : key === 'ehp' ? t('desk.im.goal.ehp') : (doc.stats[key] || {}).label || key);
const statOptions = (doc, chosen) => Object.entries(doc.stats).map(([k, s]) => [k, s.label]).sort((a, b) => a[1].localeCompare(b[1]))
  .map(([v, label]) => h('option', { value: v, selected: v === chosen }, label));
const check = (ch, key, checked, label, attrs = {}) => h('label', { class: 'tog' }, h('input', { type: 'checkbox', 'data-ch': ch, 'data-k': 'im:' + key, checked, ...attrs }), h('span', null, label));
const radio = (name, ch, value, checked, label, disabled) => h('label', { class: 'tog' }, h('input', { type: 'radio', name, value, 'data-ch': ch, 'data-k': 'im:' + name + value, checked, disabled }), h('span', null, label));
const figure = (v, key) => (key === 'dps' || key === 'ehp' ? fmt.dps(v) : fmt.short(v, 1));
const inOrder = (slots) => [...slots].sort((a, b) => SLOT_ORDER.indexOf(a) - SLOT_ORDER.indexOf(b));
const btn = (act, key, text, attrs = {}) => h('button', { type: 'button', class: 'key', 'data-im': act, 'data-k': 'im:' + key, ...attrs }, text);
const pct = (p) => (Math.abs(p) < fmt.SAME_PCT ? h('span', { class: 'same' }, t('desk.same')) : h('b', { class: p > 0 ? 'up' : 'down' }, fmt.signed(p, 1) + ' %'));
const gains = (x) => [t('desk.im.goal.dps') + ' ', pct(x.dps_pct), ' · ' + t('desk.im.goal.ehp') + ' ', pct(x.ehp_pct)];

export function placeName(slot, index) {
  const kind = { weapon_filigrees: 'desk.im.place.weapon_fil', artifact_filigrees: 'desk.im.place.artifact_fil' }[slot];
  return kind ? t(kind, { n: index + 1 }) : t('desk.im.place.socket', { slot: slotLabel(slot), n: index + 1 });
}

function choices(S, off) {
  const owned = !!(S.have && S.have.any);
  const items = owned && S.have.names ? S.have.names().length : 0;
  const bans = S.aims.bans || [];
  const f = S.filter;
  return h('fieldset', { class: 'im-choices' }, h('legend', null, t('desk.im.choices')),
    check('own', 'own', !!S.aims.own, t('desk.im.own'), { disabled: off || (!owned && !S.aims.own) }),
    check('noraid', 'noraid', !!(S.aims.no_raid || f.raid), t('desk.im.noraid'), { disabled: off || f.raid }),
    h('p', { class: 'hint' }, owned ? h('a', { href: '/tools?t=items' }, t(items === 1 ? 'desk.im.own.count.one' : 'desk.im.own.count', { n: items }))
      : [t('desk.im.own.none') + ' ', h('a', { href: '/tools?t=items' }, t('desk.im.own.import'))]),
    h('p', { class: 'hint' }, t('desk.im.budget')),
    f.raid || f.rare || f.packs.length || f.list.trim() ? h('p', { class: 'hint' }, t('desk.im.filter')) : null,
    h('details', { 'data-fold': 'bans', open: !!S.open.bans }, h('summary', { 'data-k': 'im:bans' }, t('desk.im.bans', { n: bans.length })),
      h('p', { class: 'im-add' }, h('label', { class: 'fl' }, h('span', null, t('desk.im.ban.name')), h('input', { type: 'text', 'data-in': 'ban', 'data-k': 'im:banq', value: S.ban, autocomplete: 'off', disabled: off })),
        btn('ban', 'ban', t('desk.im.ban.add'), { disabled: off })),
      S.unknown ? h('div', { role: 'status' }, h('p', { class: 'im-warn' }, t('desk.im.ban.unknown', { name: S.unknown.name })),
        S.unknown.like.length ? h('p', { class: 'im-row' }, S.unknown.like.map((n) => btn('ban-like', 'like:' + n, t('desk.im.ban.this', { name: n }), { 'data-name': n, disabled: off }))) : null) : null,
      bans.length ? h('ul', { class: 'im-list' }, bans.map((n) => h('li', null, h('span', null, n), btn('unban', 'unban:' + n, t('desk.im.ban.off'), { 'data-name': n, disabled: off, 'aria-label': t('desk.im.ban.off.name', { name: n }) })))) : null));
}

export function fillResult(f, doc, mark) {
  const r = f.result;
  const stale = f.status !== 'run' && f.mark !== mark;
  if (f.status === 'nothing') return h('p', null, t('desk.im.fill.none_left'));
  const out = [];
  if (f.status === 'error' && !stale) out.push(h('p', { class: 'down', role: 'alert' }, errorText(f.error)));
  if (f.status === 'changed') out.push(h('p', { class: 'down' }, t('desk.im.fill.said.changed')));
  if (f.status === 'stopped') out.push(h('p', null, t('desk.im.fill.said.stopped')));
  if (!r) return out;
  if (f.status !== 'run' && f.status !== 'changed') out.push(h('p', null, r.placed.length ? t(stale ? 'desk.im.fill.was' : 'desk.im.fill.put', { n: r.placed.length }) : t('desk.im.fill.nothing')));
  if (r.placed.length) {
    out.push(h('p', { class: 'im-total' }, statLabel(f.base || doc, r.goal || f.goal) + ': ' + figure(r.base.goal, r.goal || f.goal) + ' → ', h('b', null, figure(r.after.goal, r.goal || f.goal))));
    out.push(h('ol', { class: 'im-steps' }, fillSteps(r.placed).map((s) => h('li', null,
      s.rows.map((x) => h('span', { class: 'im-put' }, h('b', null, x.name), ' ' + placeName(x.slot, x.index))),
      h('small', null, gains(s))))));
  }
  if (r.left_empty.length) {
    out.push(h('h4', null, t('desk.im.fill.left')));
    out.push(h('ul', { class: 'im-left' }, leftByReason(r.left_empty).map((g) => h('li', null, h('span', null, g.places.map((p) => placeName(p.slot, p.index)).join(', ')), h('small', null, g.why)))));
  }
  if (f.status !== 'run') out.push((r.notes || []).map((n) => h('p', { class: 'hint' }, n)));
  return out;
}

function fillView(S) {
  const run = S.running === 'fill', off = !!S.running, f = S.fill;
  return h('section', { class: 'im-part', 'aria-labelledby': 'im-fill-h' },
    h('h3', { id: 'im-fill-h' }, t('desk.im.fill.title')),
    h('p', { class: 'hint' }, t('desk.im.fill.note')),
    h('p', { class: 'im-row' },
      h('label', { class: 'fl' }, h('span', null, t('desk.im.goal')), h('select', { 'data-ch': 'fillgoal', 'data-k': 'im:fillgoal', disabled: off },
        h('option', { value: 'dps', selected: S.fillGoal === 'dps' }, t('desk.im.goal.dps')), h('option', { value: 'ehp', selected: S.fillGoal === 'ehp' }, t('desk.im.goal.ehp')), statOptions(S.doc, S.fillGoal))),
      check('what', 'augment', S.what.augment, t('desk.im.fill.augment'), { 'data-w': 'augment', disabled: off }),
      check('what', 'filigree', S.what.filigree, t('desk.im.fill.filigree'), { 'data-w': 'filigree', disabled: off })),
    h('fieldset', { class: 'im-row' }, h('legend', { class: 'vh' }, t('desk.im.fill.filled')),
      radio('keep', 'keepfilled', 'keep', S.keepFilled, t('desk.im.fill.keep'), off),
      radio('keep', 'keepfilled', 'replace', !S.keepFilled, t('desk.im.fill.replace'), off)),
    h('p', { class: 'im-row' }, run ? btn('stop', 'stop', t('desk.im.stop')) : btn('fill', 'fill', t('desk.im.fill.go'), { disabled: off })),
    run ? h('div', { class: 'im-wait' }, h('progress', { 'aria-label': t('desk.im.fill.wait'), ...(f.result && f.result.of ? { max: f.result.of, value: f.result.computed } : {}) }),
      h('p', { role: 'status' }, f.result ? t('desk.im.fill.at', { n: f.result.computed, of: f.result.of }) : t('desk.im.fill.wait'))) : null,
    f ? fillResult(f, S.doc, S.mark) : null);
}

const changed = (s) => (s.from ? t('desk.im.round.step', { to: s.to, from: s.from }) : t('desk.im.round.step.empty', { to: s.to }));
const neverBtn = (s, off) => btn('ban-step', 'bs:' + s.slot + s.to, t('desk.im.ban.never'), { 'data-name': s.to, disabled: off, 'aria-label': t('desk.im.ban.never.name', { name: s.to }) });

function stepLine(e, doc, off) {
  const place = e.slot ? slotLabel(e.slot) : t('desk.im.round.sets');
  if (e.type === 'costly') return h('li', { class: 'im-no' }, t('desk.im.round.costly', { name: e.row.set, n: e.row.count }), ' ', h('small', null, gains(e.row)));
  if (e.type === 'refused') return h('li', { class: 'im-no' }, t('desk.im.round.refused', { slot: place, name: e.name, stat: statLabel(doc, e.stat) }));
  if (e.type === 'skip') return h('li', { class: 'im-no' }, place + ': ' + errorText(e.error));
  const s = e.step;
  if (s.set) return h('li', null, h('span', { class: 'im-put' }, h('b', null, s.set), ' ' + t('desk.im.round.set', { n: s.count })), h('small', null, gains(s)),
    s.parts.map((p) => h('span', { class: 'im-put' }, h('b', null, slotLabel(p.slot)), ' ' + changed(p), ' ', neverBtn(p, off))));
  return h('li', null, h('span', { class: 'im-put' }, h('b', null, slotLabel(s.slot)), ' ' + changed(s)), h('small', null, gains(s)), neverBtn(s, off));
}

const figureLine = (label, a, b) => (a && b ? h('li', null, label + ': ' + fmt.dps(a) + ' → ', h('b', null, fmt.dps(b)), ' · ' + fmt.change(b, a, { kind: 'dps' }).text) : null);
const ehpOf = (d, key) => (d.defence.rows.find((r) => r.key === key) || {}).ehp;

// What a finished round left: the totals, then each changed slot once. stale: the build changed since; the figures of the
// round then describe nothing on screen, and only the changes still worn are listed. gear: the working gear.
export function summaryView(r, off, { stale = false, gear = null, doc = null } = {}) {
  const worn = new Set(gear ? Object.values(gear.slots).map((x) => x.item) : []);
  // one row per slot: what it wore before the run and what the run left there
  const last = new Map();
  for (const s of slotChanges(r.steps)) last.set(s.slot, { ...s, n: (last.get(s.slot)?.n || 0) + 1, from: last.has(s.slot) ? last.get(s.slot).from : s.from });
  const all = inOrder([...last.keys()]).map((slot) => last.get(slot));
  const list = stale ? all.filter((s) => worn.has(s.to)) : all;
  const out = [];
  if (stale) out.push(h('p', { role: 'status' }, all.length ? t('desk.im.round.since', { n: list.length, of: all.length }) : t('desk.im.round.since.none')));
  else if (r.status === 'error') out.push(h('p', { role: 'alert', class: 'down' }, errorText(r.error), r.steps.length ? ' ' + t('desk.im.round.kept', { n: r.steps.length }) : null));
  else out.push(h('p', null, t('desk.im.round.end.' + r.status, { n: r.steps.length })));
  if (!stale && r.steps.length && r.after) out.push(h('ul', { class: 'im-figs' }, figureLine(t('desk.im.goal.dps'), r.before.damage.total.value, r.after.damage.total.value),
    ['phys', 'mag'].map((k) => figureLine(t('desk.ehp.' + k, { skull: r.after.defence.skull }), ehpOf(r.before, k), ehpOf(r.after, k)))));
  if (list.length) {
    out.push(h('h4', null, t('desk.im.round.changes')));
    out.push(h('ul', { class: 'im-changes' }, list.map((s) => h('li', null,
      h('span', { class: 'im-put' }, h('b', null, slotLabel(s.slot)), ' ' + changed(s)),
      stale ? null : h('small', null, s.set ? t('desk.im.round.withset', { name: s.set }) + ' ' : s.n > 1 ? t('desk.im.round.lastgain') + ' ' : null, gains(s)),
      s.source ? h('small', null, sourceText(s.source)) : null,
      neverBtn(s, off)))));
  }
  const notPut = (r.log || []).filter((e) => e.type !== 'put');
  if (!stale && notPut.length) out.push(h('ul', { class: 'im-left' }, notPut.map((e) => stepLine(e, doc, off))));
  if (list.length) out.push(h('p', { class: 'im-row' }, btn('want', 'want', t('desk.im.list.add'), { disabled: off }), h('a', { href: '/tools?t=shopping' }, t('desk.im.list.open'))));
  return out;
}

function roundView(S) {
  const run = S.running === 'round', off = !!S.running, r = S.round, aims = S.aims, doc = S.doc;
  const goal = aims.goal === 'ehp' ? 'ehp' : 'dps';
  const locks = aims.locks || [], keep = aims.keep || [];
  const all = roundSlots(doc);
  return h('section', { class: 'im-part', 'aria-labelledby': 'im-round-h' },
    h('h3', { id: 'im-round-h' }, t('desk.im.round.title')),
    h('p', { class: 'hint' }, t('desk.im.round.note', { n: MAX_REQUESTS })),
    h('fieldset', { class: 'im-row' }, h('legend', null, t('desk.im.goal')),
      radio('goal', 'goal', 'dps', goal === 'dps', t('desk.im.goal.dps'), off), radio('goal', 'goal', 'ehp', goal === 'ehp', t('desk.im.goal.ehp'), off)),
    goal === 'ehp' ? h('p', { class: 'hint' }, t('desk.im.round.ehp')) : null,
    h('details', { 'data-fold': 'locks', open: !!S.open.locks }, h('summary', { 'data-k': 'im:locks' }, t('desk.im.locks', { n: locks.length })),
      h('div', { class: 'im-locks' }, inOrder(all).map((s) => check('lock', 'lock:' + s, locks.includes(s), slotLabel(s), { 'data-slot': s, disabled: off })))),
    h('details', { 'data-fold': 'keep', open: !!S.open.keep }, h('summary', { 'data-k': 'im:keeps' }, t('desk.im.keep', { n: keep.length })),
      h('p', { class: 'im-add' },
        h('label', { class: 'fl' }, h('span', null, t('desk.im.keep.stat')), h('select', { 'data-ch': 'target', 'data-k': 'im:tstat', disabled: off }, statOptions(doc, S.target.stat))),
        h('label', { class: 'fl num' }, h('span', null, t('desk.im.keep.min')), h('input', { type: 'number', 'data-in': 'min', 'data-k': 'im:tmin', value: S.target.min, inputmode: 'numeric', disabled: off })),
        btn('target', 'target', t('desk.im.keep.add'), { disabled: off })),
      doc.stats[S.target.stat] ? h('p', { class: 'hint' }, t('desk.im.keep.now', { stat: doc.stats[S.target.stat].label, value: fmt.short(doc.stats[S.target.stat].value) })) : null,
      keep.length ? h('ul', { class: 'im-list' }, keep.map((k) => h('li', null, h('span', null, t('desk.im.keep.row', { stat: statLabel(doc, k.stat), min: fmt.short(k.min) }),
        doc.stats[k.stat] && doc.stats[k.stat].value < k.min ? h('small', { class: 'im-warn' }, t('desk.im.keep.above', { value: fmt.short(doc.stats[k.stat].value) })) : null),
        btn('untarget', 'untarget:' + k.stat, t('desk.im.ban.off'), { 'data-stat': k.stat, disabled: off, 'aria-label': t('desk.im.ban.off.name', { name: statLabel(doc, k.stat) }) })))) : null),
    h('p', { class: 'im-row' }, run ? btn('stop', 'stop', t('desk.im.stop')) : btn('round', 'round', t('desk.im.round.go'), { disabled: off })),
    run ? h('div', { class: 'im-wait' }, h('progress', { 'aria-label': t('desk.im.round.title') }),
      h('p', { role: 'status' }, r.asked && !r.slot ? t('desk.im.round.at.sets', { changes: r.steps.length }) : r.slot ? t('desk.im.round.at', { slot: slotLabel(r.slot), n: r.asked, changes: r.steps.length }) : t('desk.im.fill.wait'))) : null,
    run && r.log.length ? h('ol', { class: 'im-steps' }, r.log.map((e) => stepLine(e, doc, off))) : null,
    r && !run ? h('div', { class: 'im-summary' }, summaryView(r, off, { stale: r.mark !== S.mark, gear: S.gear, doc })) : null);
}

export function panelView(S) {
  return [
    choices(S, !!S.running),
    S.said ? h('p', { class: 'im-said', role: 'status' }, S.said) : null,
    h('div', { class: 'im-parts' }, fillView(S), roundView(S)),
  ];
}

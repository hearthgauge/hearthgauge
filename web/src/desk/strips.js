// One strip per slot: what the build loses without the item (from the view "slots"), sockets as lamps, one
// segment per line of the item, the name on a white label, and "without it". Pure view.
import { t } from '../i18n.js';
import { h, lamps, segments, slotLabel, SLOT_ORDER } from './ui.js';
import * as fmt from './format.js';

export const tally = (lines) => {
  const n = { counted: 0, beaten: 0, inactive: 0, not_counted: 0 };
  for (const l of lines) n[l.state] = (n[l.state] || 0) + 1;
  return n;
};

// The strips of a document, in the order of the game's inventory, the filigrees last.
export function stripList(doc) {
  const by = new Map(doc.gear.slots.map((s) => [s.slot, s]));
  const names = [...SLOT_ORDER.filter((n) => by.has(n)), ...doc.gear.slots.map((s) => s.slot).filter((n) => !SLOT_ORDER.includes(n))];
  const list = names.filter((n) => n !== 'Quiver' || by.get(n).item).map((n) => by.get(n));
  // a bow or crossbow takes a quiver: its place stays in sight when empty, so that it can be filled again
  if (!by.get('Quiver')?.item && /bow/i.test(by.get('Weapon1')?.weapon?.type || '')) {
    list.splice(list.findIndex((s) => s.slot === 'Weapon2') + 1 || list.length, 0, { slot: 'Quiver', item: '', lines: [], sockets: [], weapon: null });
  }
  const filled = doc.gear.filigrees.length;
  list.push({ slot: 'Filigrees', item: filled ? t('desk.filigrees.n', { n: filled }) : '', lines: doc.gear.filigrees.flatMap((f) => f.lines), sockets: [], weapon: null, count: filled });
  return list;
}

// The figure on top of a strip: always the DPS the build loses without the item. {cls, value, unit, sub, title}
export function stripFigure(strip, slots, doc) {
  if (!strip.item) return { cls: 'none', value: '', unit: '', sub: '' };
  if (slots.status === 'wait') return { cls: 'load', value: '', unit: '', sub: '', title: t('desk.loses.wait') };
  if (slots.status !== 'ok') return { cls: 'wait', value: '–', unit: t('desk.dps.short'), sub: '', title: t('desk.loses.no') };
  const data = slots.data;
  let row;
  if (strip.slot === 'Filigrees') {
    const f = data.filigrees || {};
    const parts = Object.values(f).filter((x) => x && typeof x.dps_pct === 'number');
    if (parts.length) {
      const pct = parts.reduce((s, x) => s + x.dps_pct, 0);
      row = { dps: (data.base.dps * pct) / 100, dps_pct: pct, ehp_pct: parts.reduce((s, x) => s + (x.ehp_pct || 0), 0) };
    }
  } else row = (data.rows || []).find((r) => r.slot === strip.slot);
  if (!row) {
    // a two-handed main hand is not emptied: a dash, and what its hits deal in words
    const auto = strip.slot === 'Weapon1' && doc.damage.groups.find((g) => g.key === 'auto');
    if (auto) return { cls: 'deals', value: '–', unit: '', sub: t('desk.loses.deals'), hits: fmt.num(auto.value), title: t('desk.loses.deals.title', { n: fmt.num(auto.value) }) };
    return { cls: 'wait', value: '–', unit: t('desk.dps.short'), sub: '', title: t('desk.loses.none') };
  }
  const same = Math.abs(row.dps_pct || 0) < fmt.SAME_PCT;
  const ehp = row.ehp_pct || 0;
  // more DPS without the item although it gives spell points: the spell rotation is what moves
  const pool = !same && row.dps > 0 && (row.lost || []).find((l) => l.label === 'Spell Points');
  return {
    cls: same ? 'none' : row.dps < 0 ? 'loss' : 'gain',
    value: same ? '0' : fmt.signed(Math.abs(row.dps) >= 1000 ? fmt.sig3(row.dps) : Math.round(row.dps)),
    unit: t('desk.dps.short'),
    sub: pool ? t('desk.loses.sp', { n: fmt.signed(pool.value) }) : Math.abs(ehp) >= fmt.SAME_PCT && Math.abs(ehp) > Math.abs(row.dps_pct || 0) ? t('desk.loses.ehp', { n: fmt.signed(ehp, 1) }) : '',
    title: pool ? t('desk.loses.sp.title', { n: fmt.num(Math.abs(pool.value)) }) : t('desk.loses.title'),
  };
}

// What changed in the lines of each slot that kept its item: [{slot, d: counted lines gained, on: [text], off: [text]}].
export function lineChanges(doc, pinned) {
  if (!pinned || pinned === doc) return [];
  const before = new Map(stripList(pinned).map((s) => [s.slot, s]));
  return stripList(doc).map((s) => {
    const old = before.get(s.slot);
    if (!old || old.item !== s.item || !s.item) return null;
    const counted = (x) => x.lines.filter((l) => l.state === 'counted').map((l) => l.text);
    const now = counted(s), was = counted(old);
    const on = now.filter((x) => !was.includes(x)), off = was.filter((x) => !now.includes(x));
    return on.length || off.length ? { slot: s.slot, d: now.length - was.length, on, off } : null;
  }).filter(Boolean);
}

export function strip(data, { slots, doc, selected = '', pinned = null, previous = null, moved = false, index = 0 } = {}) {
  const fili = data.slot === 'Filigrees';
  const lines = data.lines || [];
  const n = tally(lines);
  const label = slotLabel(data.slot);
  const two = data.slot === 'Weapon2' && !data.item && doc.gear.slots.some((s) => s.slot === 'Weapon1' && s.weapon && s.weapon.handed === 'two-handed');
  const name = data.item ? (fili ? slotLabel('Filigrees') : data.item) : two ? t('desk.offhand.two') : t('desk.empty');
  const was = pinned && !fili && pinned.gear.slots.find((s) => s.slot === data.slot);
  const changed = !!pinned && (fili ? JSON.stringify(pinned.gear.value.weapon_filigrees) + JSON.stringify(pinned.gear.value.artifact_filigrees) !== JSON.stringify(doc.gear.value.weapon_filigrees) + JSON.stringify(doc.gear.value.artifact_filigrees)
    : !!was && (was.item !== data.item || was.sockets.map((s) => s.augment).join('|') !== data.sockets.map((s) => s.augment).join('|')));
  const x = stripFigure(data, slots, doc);
  const count = (lines) => tally(lines).counted + '/' + lines.length;
  const prior = data.item && previous && stripList(previous).find((s) => s.slot === data.slot);
  const struck = prior && prior.item && count(prior.lines) !== count(lines) ? count(prior.lines) : '';
  return h('li', { class: ['strip', changed || moved ? 'changed' : '', selected === data.slot ? 'sel' : '', data.item ? '' : 'empty', fili ? 'fili' : ''].filter(Boolean).join(' '), 'data-slot': data.slot, 'data-i': index },
    h('button', { type: 'button', class: 'st-open', 'data-open': data.slot, 'data-k': 'o:' + data.slot, title: data.item || null },
      h('span', { class: 'st-slot' }, label, data.item && data.min_level > Number(doc.build && doc.build.level) ? h('b', { class: 'st-over' }, ' ' + t('desk.over.short', { need: data.min_level })) : null),
      fili ? h('span', { class: 'lamps lamp-n' }, data.item ? String(data.count) + '/' + (doc.gear.filigree_limits.weapon + doc.gear.filigree_limits.artifact) : '') : lamps(data.sockets),
      slots.status === 'unavailable' ? null : h('span', { class: 'st-eff ' + x.cls, title: x.title || null }, h('b', null, x.value, x.unit && x.value ? h('small', null, ' ' + x.unit) : null), h('em', null, x.sub)),
      h('span', { class: 'st-meter' }, data.item ? segments(lines) : null),
      h('span', { class: 'st-count' + (data.item && !n.counted ? ' zero' : '') }, data.item ? [struck ? h('s', { class: 'was' }, struck) : null, count(lines), h('span', { class: 'vh' }, ' ' + t('desk.lines.counted'))] : ''),
      data.item ? segments(lines, { flat: true }) : null,
      h('span', { class: 'tape' }, h('span', { class: 'tape-n' }, name))),
    data.item ? h('button', { type: 'button', class: 'without', 'data-without': data.slot, 'data-k': 'w:' + data.slot, 'aria-label': t('desk.without.slot', { slot: label }), title: t('desk.without') }, h('span', { 'aria-hidden': 'true' }, '✕'), h('span', { class: 'w-t', 'aria-hidden': 'true' }, t('desk.without.short'))) : null);
}

export function strips(doc, opts) {
  const lines = lineChanges(doc, opts.pinned).map((c) => c.slot);
  return stripList(doc).map((s, i) => strip(s, { ...opts, doc, moved: lines.includes(s.slot), index: i }));
}

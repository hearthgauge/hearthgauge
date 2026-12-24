// Every change of gear the tab makes. k: the tab's state and what it knows of the page (tabs/slot.js, tools()).
import { setTitle } from './words.js';
import { t } from '../../i18n.js';
import { canonGear } from '../address.js';
import { slotLabel } from '../ui.js';
import { setFiligree, tryItem } from './gear.js';
import { offered } from './item.js';
import { lookOf } from './sets.js';
import { FIL_KEY, entriesFor } from './model.js';

export function putBack(k) {
  const { S, store } = k;
  const base = store.baseGear;
  k.said(t('desk.sl.putback.done'));
  if (k.isFil()) store.setGear({ ...S.gear, weapon_filigrees: base.weapon_filigrees, artifact_filigrees: base.artifact_filigrees });
  else store.setSlot(S.slot, base.slots[S.slot] || null);
}

export function tryCatalogue(k, name) {
  const { S } = k;
  const row = S.cat.rows.find((r) => r.n === name);
  if (!row || !S.cat.augs) return;
  const off = S.gear.slots.Weapon2;
  const offRow = off && S.cat.rows.find((r) => r.n === off.item);
  const got = tryItem(S.gear, S.slot, row, S.cat.meta, S.cat.augs, offRow, S.cat.choices);
  k.said(t('desk.sl.put.done', { name, slot: slotLabel(S.slot) }), [got.dropped.length ? t('desk.sl.dropped', { names: got.dropped.join(', ') }) : '', got.offhand ? t('desk.sl.offhand', { name: got.offhand }) : ''].filter(Boolean).join(' '));
  k.stopScan();
  k.store.setGear(got.gear);
}

export function putRanked(k, name, slot) {
  const { S } = k;
  const fil = k.isFil() && !slot;
  const from = slot ? S.scan.results.find((r) => r.slot === slot) : S.run;
  if (!from || from.key !== k.workKey()) return;            // computed for another version of the gear
  const row = (slot ? from.rows : from.result.rows).find((r) => r.name === name);
  const spec = slot ? { slot, what: 'item' } : S.run.spec;
  if (spec.what === 'item') {
    k.said(t('desk.sl.put.done', { name, slot: slotLabel(spec.slot) }), row.note || '');
    k.stopScan();
    k.store.setSlot(spec.slot, { item: name, augments: row.augments || [] });
  } else if (spec.what === 'augment') putAugment(k, spec.index, name);
  else if (fil) putFiligree(k, spec.slot, spec.index, name);
}

// The augments of the slot, one place per socket, with one changed. The augments of a socket that the replaced one
// added, and the new one does not, leave with it. {item, augments, dropped}
export function augmentsWith(d, have, index, value, adds = () => []) {
  const { list, rest } = entriesFor(d.sockets, have);
  const old = list[index];
  list[index] = value;
  const dropped = [];
  const gone = old ? adds(old.name) : [];
  const kept = value ? adds(value.name) : [];
  for (const type of gone.filter((x) => !kept.includes(x))) {
    const at = list.findIndex((a, i) => a && i !== index && d.sockets[i].type === type);
    if (at >= 0) { dropped.push(list[at].name); list[at] = null; }
  }
  return { item: d.item, augments: [...list, ...rest], dropped };
}
const changed = (k, index, value) => {
  const { S } = k, d = k.worn(S.slot);
  const adds = (name) => (offered(S.cat, d.item, index).find((r) => r.n === name) || (S.cat.augs && S.cat.augs.get(name)) || {}).g || [];
  return augmentsWith(d, (S.gear.slots[S.slot] || {}).augments, index, value, adds);
};

export function putAugment(k, index, name) {
  const type = k.worn(k.S.slot).sockets[index].type;
  const { dropped, ...row } = changed(k, index, name ? { name, level: null, socket: type } : null);
  k.said(name ? t('desk.sl.aug.done', { name, type }) : t('desk.sl.aug.gone', { type }), dropped.length ? t('desk.sl.dropped', { names: dropped.join(', ') }) : '');
  k.store.setSlot(k.S.slot, row);
}

export function putLevel(k, index, level) {
  const d = k.worn(k.S.slot);
  const old = entriesFor(d.sockets, k.S.gear.slots[k.S.slot].augments).list[index];
  if (!old) return;
  const { dropped, ...row } = changed(k, index, { ...old, level });
  k.store.setSlot(k.S.slot, row);
}

export function putFiligree(k, kind, index, name) {
  const old = k.S.gear[FIL_KEY[kind]][index];
  k.said(t('desk.sl.fil.done', { name }));
  k.store.setGear(setFiligree(k.S.gear, kind, index, { name, rare: !!(old && old.rare) }));
}
export function removeFiligree(k, kind, index) {
  k.said(t('desk.sl.fil.gone'));
  k.store.setGear(setFiligree(k.S.gear, kind, index, null));
}
export function rareFiligree(k, kind, index, rare) {
  k.store.setGear(setFiligree(k.S.gear, kind, index, { ...k.S.gear[FIL_KEY[kind]][index], rare }));
}

export function putSet(k, id) {
  const row = k.S.stored.rows.find((r) => r.id === id);
  k.said(t('desk.sl.sets.done', { title: setTitle(row) }));
  k.stopScan();
  k.store.setGear(JSON.parse(JSON.stringify(row.gear)));
}

// What a stored set would give on the build as it is on the desk, which does not change.
export function lookSet(k, id) {
  const row = k.S.stored.rows.find((r) => r.id === id), key = k.workKey(), now = k.doc();
  const at = (k.S.looks = k.S.looks && k.S.looks.key === key ? k.S.looks : { key, of: {} }).of;
  at[id] = { status: 'wait' };
  k.paint();
  return k.store.query('state', { gear: canonGear(row.gear) }).then((then) => { at[id] = { status: 'done', ...lookOf(now, then) }; }, (e) => { at[id] = { status: 'error', error: e.message }; }).then(k.paint);
}

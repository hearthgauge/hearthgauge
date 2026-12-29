// What the Slot tab does with the imported list and the shopping list, fetched when the tab opens.
// k: the tab's state and what it knows of the page (tabs/slot.js, tools()).
import { t } from '../../i18n.js';
import { h } from '../ui.js';
import { ownership } from '../../owned/has.js';
import { onChange } from '../../owned/store.js';
import { want } from '../../shopping/want.js';
import { btn } from './item.js';
import { haveMark } from './mark.js';

// Keeps S.have (the names held, or null when nothing was imported), S.mark and the filter up to date.
export function watch(S, paint) {
  const read = () => ownership().then((o) => {
    S.have = o.any ? o.has : null;
    S.mark = (name) => haveMark(S.have, name);
    // false for what "Only what I own" leaves out
    S.held = (name) => !S.own.mine || !S.have || S.have(name);
    // count: the size of the imported list; never kept with the filters
    S.count = o.any ? o.names().length : 0;
    S.own = { ...S.own, has: S.have };
    paint();
  });
  read();
  onChange(read);
}

// How many items of a stored set are in neither the pasted list nor the imported one; 0 when there is none.
export const lacking = (r, names, has) => (names.size || has ? r.slots.filter((s) => !names.has(s.item.toLowerCase()) && !(has && has(s.item))).length : 0);

// The keys under the name of the slot. item: what it wears, or ''.
export const keys = (fil, item) => [!fil && item ? btn('want-slot', 'want-slot', t('desk.sl.want.slot'), {}) : null, btn('want-gear', 'want-gear', t('desk.sl.want.gear'), {})];

// An item and the augments in it; an augment the data does not list comes with its item.
export const namesIn = (entry, augs) => (entry && entry.item ? [entry.item, ...(entry.augments || []).filter((a) => a && augs && augs.has(a.name)).map((a) => a.name)] : []);
export const gearNames = (gear, augs) => [...Object.values(gear.slots).flatMap((x) => namesIn(x, augs)), ...gear.weapon_filigrees.map((f) => f.name), ...gear.artifact_filigrees.map((f) => f.name)];

export const listView = (text) => [h('p', null, text), h('p', { class: 'row-b' }, h('a', { href: '/tools?t=shopping' }, t('desk.sl.want.open')), btn('msg-close', 'mc', t('desk.close'), {}))];

async function toList(k, names) {
  let text;
  try {
    const out = await want(names, t('desk.sl.want.from'));
    text = !out.saved ? t('desk.sl.want.notkept') : [t(out.added === 1 ? 'desk.sl.want.done.one' : 'desk.sl.want.done', { n: out.added, list: out.list.name || t('desk.sl.want.unnamed') }),
      out.owned ? t('desk.sl.want.owned', { n: out.owned }) : ''].filter(Boolean).join(' ');
  } catch (e) { text = t('desk.sl.want.notkept'); }
  k.S.msg = { text, view: listView(text) };
  k.paint();
  k.parts.msg.focus();
}

export function act(k, what, d) {
  const { S } = k;
  if (what === 'want') return toList(k, d.name);
  if (what === 'want-names') return toList(k, d.names);
  if (what === 'want-slot') return toList(k, namesIn(S.gear.slots[S.slot], S.cat.augs));
  if (what === 'want-gear') return toList(k, gearNames(S.gear, S.cat.augs));
  if (what === 'set-want') return toList(k, S.stored.rows.find((r) => r.id === d.id).slots.map((s) => s.item));
  return null;
}

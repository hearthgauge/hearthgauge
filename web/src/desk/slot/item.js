// The item worn in the slot: every line with its state, the sockets and their augments, the sets, where it drops.
// Pure views: buttons say what to do in data-s.
import { t } from '../../i18n.js';
import { h, ev, lamp, mark, slotLabel, stateWord, table } from '../ui.js';
import * as fmt from '../format.js';
import { entriesFor, fits } from './model.js';

// Data texts are written with HTML entities here and there; they are set as text, so they are read back first.
const ENTITY = { amp: '&', apos: "'", quot: '"', '#39': "'", lt: '<', gt: '>' };
export const plain = (s) => String(s || '').replace(/&(amp|apos|quot|#39|lt|gt);/g, (m, e) => ENTITY[e]).replace(/&(amp|apos|quot|#39|lt|gt);/g, (m, e) => ENTITY[e]);
// The first few of a list, the rest behind "and N more".
export function some(list, n, key) {
  const joined = (part) => part.flatMap((x, i) => (i ? [', ', x] : [x]));
  if (list.length <= n + 1) return joined(list);
  return [joined(list.slice(0, n)), ' ', h('details', { class: 'and-more' }, h('summary', { 'data-k': 's-more:' + key }, t('desk.sl.andmore', { n: list.length - n })), h('span', null, joined(list.slice(n))))];
}
export const setName = (s) => (s.pieces.length ? t(s.run ? 'desk.sl.set.run' : 'desk.sl.set.some', { name: s.name, a: s.pieces[0], b: s.pieces[s.pieces.length - 1], n: s.pieces.join(', ') }) : s.name);

export const btn = (action, key, text, attrs = {}) => h('button', { type: 'button', class: 'key', 'data-s': action, 'data-k': 's-' + key, ...attrs }, text);
// the warning most set augments open with says nothing about what they give
const bare = (s) => s.toLowerCase().replace(/[^a-z0-9]/g, '');
// a line that only repeats the name of the augment says nothing more
export const gives = (a) => (a.e || []).filter((x) => !/^This augment will suppress/.test(x) && bare(x) !== bare(a.n || '')).concat((a.t || []).map((s) => t('desk.sl.set.of', { name: s }))).join('; ');
const ORDER = { counted: 0, beaten: 1, inactive: 2, not_counted: 3 };

export const lineRow = (l) => h('li', { class: 'ln ln-' + l.state },
  mark(l.state), h('span', { class: 'vh' }, stateWord(l.state) + ': '),
  h('span', { class: 'ln-t' }, l.state === 'beaten' ? h('s', null, plain(l.text)) : plain(l.text),
    l.state === 'beaten' && l.by ? h('small', null, t('desk.beaten.by', { by: l.by })) : null,
    l.state === 'inactive' && l.by ? h('small', null, t('desk.inactive.why', { why: l.by })) : null),
  l.state === 'counted' && l.stat ? h('button', { type: 'button', class: 'ln-go', 'data-stat': l.stat, 'data-k': 'st:' + l.stat + ':' + l.text, title: t('desk.sl.line.stat') }, h('span', { 'aria-hidden': 'true' }, '›'), h('span', { class: 'vh' }, t('desk.sl.line.stat'))) : null);

// where, pack and raid, each said once: the text of some sources already names them
export function sourceText(s) {
  const where = plain(s.where).replace(/\.$/, '');
  const said = where.toLowerCase();
  return [where, s.pack && !said.includes(s.pack.toLowerCase()) ? s.pack : '', s.raid && !/\braid\b/.test(said) ? t('desk.sl.raid') : ''].filter(Boolean).join(' · ') || t('desk.sl.drop.unknown');
}

export function setView(set) {
  return h('div', { class: 'set' },
    h('h4', null, set.name, ' ', h('span', { class: 'set-n' }, t('desk.sl.set.worn', { n: set.pieces }))),
    h('ul', { class: 'tiers' }, set.tiers.map((x) => h('li', { class: x.active ? 'on' : 'off' },
      h('b', null, t('desk.sl.set.tier', { n: x.count })), h('span', null, x.text), h('em', null, x.active ? t('desk.sl.set.active') : t('desk.sl.set.missing', { n: x.count - set.pieces }))))));
}

// The augments that fit a socket (what the item itself offers there first), searched by name, effect or set.
export function chooserList(rows, socket, q, level, exclude = '', own = []) {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const mine = new Set(own.map((a) => a.n));
  return [...own, ...rows.filter((a) => !mine.has(a.n) && fits(a, socket))].filter((a) => (a.l || 0) <= level && a.n !== exclude
    && words.every((w) => [a.n, ...(a.e || []), ...(a.t || [])].join(' | ').toLowerCase().includes(w)))
    .sort((a, b) => mine.has(b.n) - mine.has(a.n) || (b.l || 0) - (a.l || 0) || a.n.localeCompare(b.n));
}

// An item's minimum level; a crafted piece has none of its own, and 'Level 0' would read as one.
export const minLevel = (n, name = '') => (n ? t('desk.sl.ml', { n }) : t(/Crafted/.test(name) ? 'desk.sl.ml.crafted' : 'desk.sl.ml.any'));

export function chooserResults(list, shown, q = '', mark = () => null) {
  if (!list.length && !q) return [h('p', { class: 'hint', role: 'status' }, t('desk.sl.aug.none'))];
  return [
    h('p', { class: 'hint', role: 'status' }, t('desk.sl.found', { n: list.length })),
    h('ul', { class: 'picks' }, list.slice(0, shown).map((a) => h('li', null, h('button', { type: 'button', class: 'pick', 'data-s': 'aug-put', 'data-name': a.n, 'data-k': 'aug:' + a.n, 'data-nav': '1' },
      h('b', null, a.n), mark(a.n), h('span', null, gives(a)), h('small', null, minLevel(a.l, a.n))))),
    ),
    list.length > shown ? btn('more', 'more', t('desk.sl.more', { n: list.length - shown })) : null,
  ];
}

// An augment's level is stored as its place in its table, not as the level number.
export const levelChoices = (ch, level, held) => ch.lv.map((lv, at) => ({ at, lv, v: ch.v[at] })).filter((x) => x.lv <= level || x.at === held);

function socketView(s, i, entry, row, S) {
  const open = S.socket === i;
  const levels = row && row.ch && new Set(row.ch.v).size > 1 ? levelChoices(row.ch, S.level, entry ? entry.level : null) : null;
  return h('li', { class: 'sock' + (open ? ' open' : '') },
    h('div', { class: 'sock-h' },
      lamp({ type: s.type, augment: s.augment }),
      h('div', { class: 'sock-t' }, h('b', null, s.augment || t('desk.socket.empty')), h('small', null, s.type + (s.fits ? '' : ' · ' + t('desk.sl.aug.nofit'))),
        row ? h('small', null, gives(row)) : null),
      h('div', { class: 'sock-a' },
        levels && levels.length ? h('label', { class: 'lvl' }, h('span', null, t('desk.sl.aug.level')), h('select', { 'data-s': 'aug-level', 'data-i': i, 'data-k': 'lvl:' + i },
          h('option', { value: '', selected: !entry || entry.level === null }, t('desk.sl.aug.level.own')),
          levels.map((x) => h('option', { value: x.at, selected: !!entry && entry.level === x.at }, t('desk.sl.aug.level.n', { n: x.lv, v: x.v }))))) : null,
        btn('aug-open', 'ao:' + i, s.augment ? t('desk.sl.change') : t('desk.sl.choose'), { 'data-i': i, 'aria-expanded': open ? 'true' : 'false', 'aria-label': s.augment ? t('desk.sl.aug.change', { type: s.type }) : t('desk.sl.choose') + ': ' + s.type }),
        btn('aug-try', 'at:' + i, t('desk.sl.tryeach'), { 'data-i': i, 'aria-label': t('desk.sl.aug.try', { type: s.type }) }),
        s.augment ? btn('aug-remove', 'ar:' + i, t('desk.sl.remove'), { 'data-i': i, 'aria-label': t('desk.sl.aug.remove', { name: s.augment }) }) : null)),
    open ? h('div', { class: 'chooser', id: 'sl-chooser' },
      h('label', { class: 'fl' }, h('span', null, t('desk.sl.aug.search')), h('input', { type: 'search', 'data-s': 'aug-q', 'data-k': 'augq', value: S.augQ, autocomplete: 'off' })),
      h('div', { class: 'chooser-r' })) : null);
}

// What the item itself offers in its socket number i, when its catalogue row is known.
export const offered = (cat, item, i) => (cat && cat.own && cat.own.item === item && cat.own.sockets[i]) || [];

export function itemView(doc, slot, S, cat) {
  const data = doc.gear.slots.find((x) => x.slot === slot);
  if (!data || !data.item) return h('p', { class: 'hint' }, t('desk.sl.empty'));
  // a line beaten by this very item, saying what a counted line already says, is said once
  const counted = new Set(data.lines.filter((l) => l.state === 'counted').map((l) => l.text));
  const lines = data.lines.filter((l, i) => !(l.state === 'beaten' && l.by === data.item && counted.has(l.text))
    && data.lines.findIndex((m) => m.text === l.text && m.state === l.state && m.by === l.by) === i).sort((a, b) => ORDER[a.state] - ORDER[b.state]);
  const count = (s) => lines.filter((l) => l.state === s).length;
  const entry = entriesFor(data.sockets, (S.gear.slots[slot] || {}).augments).list;
  const names = new Set(data.sets);
  const sets = doc.gear.sets.filter((s) => names.has(s.name));
  return h('div', { class: 'item' },
    h('section', { class: 'item-lines', 'aria-label': t('desk.sl.lines') },
      h('h3', null, t('desk.sl.lines'), ' ', h('span', { class: 'hint' }, ['counted', 'beaten', 'inactive', 'not_counted'].filter(count).map((s) => count(s) + ' ' + stateWord(s)).join(', '))),
      h('ul', { class: 'lns' }, lines.map(lineRow)),
      h('p', { class: 'drop-from' }, h('b', null, t('desk.sl.drops') + ' '), sourceText(data.source))),
    h('section', { class: 'item-side' },
      data.sockets.length ? h('h3', null, t('desk.sl.sockets')) : null,
      data.sockets.length ? h('ul', { class: 'socks' }, data.sockets.map((s, i) => socketView(s, i, entry[i], offered(cat, data.item, i).find((a) => a.n === s.augment) || (cat && cat.augs && cat.augs.get(s.augment)), S))) : null,
      sets.length ? h('h3', null, t('desk.sl.sets')) : null,
      sets.map(setView)));
}

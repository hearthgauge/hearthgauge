// Small view helpers shared by the desk and its tabs. They build the plain node objects of vdom.js, so a view can
// be read by a test without a browser. No markup from data: text is always a text node.
import { h } from '../vdom.js';
import { t } from '../i18n.js';
import * as fmt from './format.js';

export { h };

export const SLOT_ORDER = ['Weapon1', 'Weapon2', 'Quiver', 'Armor', 'Helmet', 'Goggles', 'Necklace', 'Trinket', 'Cloak', 'Belt', 'Gloves', 'Boots', 'Bracers', 'Ring1', 'Ring2', 'Filigrees'];
export const slotLabel = (slot) => { const k = 'desk.slot.' + slot; const s = t(k); return s === k ? slot : s; };
export const stateWord = (state) => t('desk.state.' + state);

// The place in the server's line, or the other words when nobody is before.
export const aheadText = (ahead, other = '') => (ahead ? t(ahead === 1 ? 'desk.queue.one' : 'desk.queue.n', { n: ahead }) : other);

// The evidence word of a figure, dotted: how far to trust it.
export const ev = (letter) => (letter ? h('span', { class: 'ev ev-' + letter, title: t('desk.ev.title', { word: fmt.evidence(letter) }) }, fmt.evidence(letter)) : null);

// A figure or a term that drives the inspector: any element with data-explain.
export const link = (target, children, cls = 'link') => h('button', { type: 'button', class: cls, 'data-explain': target, 'data-k': 'x:' + target }, children);

export const mark = (state) => h('i', { class: 'mark m-' + state, 'aria-hidden': 'true' });

// A real table. columns: [{label, num, cls, sr}] ; rows: [{cells, cls, attrs}] ; caption for screen readers.
export function table({ columns, rows, caption, cls = '', foot = null }) {
  const cell = (c, i, tag) => h(tag, { class: [columns[i] && columns[i].num ? 'n' : '', (columns[i] && columns[i].cls) || ''].join(' ').trim() || false, scope: tag === 'th' ? 'row' : false }, c);
  return h('table', { class: cls || false },
    caption ? h('caption', { class: 'vh' }, caption) : null,
    h('thead', null, h('tr', null, columns.map((c) => h('th', { scope: 'col', class: [c.num ? 'n' : '', c.cls || ''].join(' ').trim() || false }, c.sr ? h('span', { class: 'vh' }, c.label) : c.label)))),
    h('tbody', null, rows.map((r) => h('tr', { class: r.cls || false, ...(r.attrs || {}) }, r.cells.map((c, i) => cell(c, i, i === (r.head ?? 0) ? 'th' : 'td'))))),
    foot ? h('tfoot', null, h('tr', null, foot.map((c, i) => cell(c, i, 'td')))) : null);
}

// A segment builder: one segment per line of an item, coloured by its state. `flat` lays them down (phone).
const ROWS = 15;
export function segments(lines, { flat = false, max = ROWS } = {}) {
  const order = { counted: 0, beaten: 1, inactive: 2, not_counted: 3, pending: 4 };
  const list = [...lines].sort((a, b) => order[a.state] - order[b.state]);
  const n = Math.max(list.length, flat ? 1 : max);
  const parts = [];
  if (flat) {
    const w = Math.min(6.5, 120 / n);
    list.forEach((l, i) => {
      const low = l.state === 'not_counted';
      parts.push(h('rect', { class: 'sg sg-' + l.state, x: (i * w).toFixed(2), y: low ? 3 : 0, width: (w - 1.5).toFixed(2), height: low ? 2 : 8 }));
    });
    return h('svg', { class: 'hbar', viewBox: '0 0 120 8', preserveAspectRatio: 'xMaxYMid meet', 'aria-hidden': 'true' }, parts);
  }
  const pitch = 75 / n;
  for (let i = 0; i < n; i++) {
    const l = list[i], state = l ? l.state : 'none', low = state === 'not_counted';
    parts.push(h('rect', { class: 'sg sg-' + state, x: low ? 8 : 0, y: (75 - (i + 1) * pitch + (low ? pitch / 4 : 0)).toFixed(2), width: low ? 10 : 26, height: (low ? pitch / 3 : pitch - Math.min(1, pitch / 4)).toFixed(2) }));
  }
  return h('svg', { class: 'ladder', viewBox: '0 0 26 75', 'aria-hidden': 'true' }, parts);
}

// Socket lamps carry the game's socket colours and always a letter.
const SOCK = { Blue: ['blue', 'B'], Green: ['green', 'G'], Yellow: ['yellow', 'Y'], Red: ['red', 'R'], Purple: ['purple', 'P'], Orange: ['orange', 'O'], Colorless: ['clear', 'C'], Sun: ['sun', 'S'], Moon: ['moon', 'M'], Lunar: ['moon', 'L'], Solar: ['sun', 'S'] };
export const isColourSocket = (type) => !!SOCK[type];
export function lamp(socket) {
  const [cls, letter] = SOCK[socket.type] || ['special', ''];
  return h('i', { class: 'lamp ' + cls + (socket.augment ? ' lit' : ''), 'aria-hidden': 'true', title: t('desk.socket', { type: socket.type, augment: socket.augment || t('desk.socket.empty') }) }, letter);
}
export const lamps = (sockets) => h('span', { class: 'lamps' }, sockets.filter((s) => isColourSocket(s.type)).map(lamp),
  h('span', { class: 'vh' }, sockets.filter((s) => isColourSocket(s.type)).map((s) => s.type + ' ' + (s.augment || t('desk.socket.empty'))).join(', ')));

export const helpers = { ...fmt, table, segments, lamp, lamps, ev, link, mark, slotLabel, stateWord };

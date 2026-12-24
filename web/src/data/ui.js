// Small pieces the views share. Pure: they build nodes of vdom.js.
import { h } from '../vdom.js';
import { t } from '../i18n.js';
import { formatAddress, thing } from './url.js';

export { h, t };
export const num = (v) => (v === null || v === undefined || v === '' ? '' : Number(v).toLocaleString('en-US'));
export const dash = (v) => (v === null || v === undefined || v === '' ? '–' : v);
export const list = (a) => (a || []).join(', ');

// A link inside the page: the app follows data-nav without a reload.
export const to = (href, label, attrs = {}) => h('a', { href, 'data-nav': '', class: 'link', ...attrs }, label);
export const toThing = (kind, name, label) => to(thing(kind, name), label === undefined ? name : label, { 'data-k': kind + ':' + name });
export const toFilter = (kind, filters, label) => to(formatAddress({ k: kind, filters }), label);

export const section = (title, ...kids) => sectionAt(null, title, ...kids);
export const sectionAt = (level, title, ...kids) => (kids.flat().filter(Boolean).length ? h('section', { class: 'sec' }, h('h3', { 'aria-level': level }, title), ...kids) : null);

// A line of an item, a feat or a set: whether the damage figure counts it.
export const line = (text, counted) => h('li', { class: counted ? 'ln' : 'ln off' }, h('i', { class: 'mark ' + (counted ? 'm-counted' : 'm-not_counted'), 'aria-hidden': 'true' }),
  h('span', { class: 'vh' }, t(counted ? 'data.counted' : 'data.notcounted') + ': '), h('span', null, text));
// an empty line of the data draws no row
const blank = (e) => !String(e ?? '').trim();
export const lines = (all, uncounted) => (all && all.length ? h('ul', { class: 'lines' }, all.map((e, i) => (blank(e) ? null : line(e, !(uncounted || []).includes(i))))) : null);
export const linesCounted = (all, counted) => (all && all.length ? h('ul', { class: 'lines' }, all.map((e, i) => (blank(e) ? null : line(e, (counted || []).includes(i))))) : null);
export const legend = () => h('p', { class: 'legend' }, h('span', null, h('i', { class: 'mark m-counted' }), t('data.counted')), h('span', null, h('i', { class: 'mark m-not_counted' }), t('data.notcounted')));

export const facts = (pairs) => {
  const kept = pairs.filter((p) => p && p[1] !== undefined && p[1] !== null && p[1] !== '' && !(Array.isArray(p[1]) && !p[1].length));
  return kept.length ? h('dl', { class: 'facts' }, kept.map(([k, v]) => h('div', null, h('dt', null, k), h('dd', null, v)))) : null;
};
export const joined = (nodes) => nodes.flatMap((n, i) => (i ? [', ', n] : [n]));

// Sockets as lamps: the game's colour and always a letter.
const COLOURS = ['blue', 'green', 'yellow', 'red', 'purple', 'orange', 'colorless', 'sun', 'moon'];
export const socketName = (k) => (typeof k === 'string' ? k : k.t);
export function lamp(type) {
  const name = socketName(type);
  const c = COLOURS.find((x) => name.toLowerCase() === x);
  return h('i', { class: 'lamp' + (c ? ' lit ' + (c === 'colorless' ? 'clear' : c) : ''), title: name }, c === 'colorless' ? 'C' : name[0].toUpperCase());
}
export const lamps = (sockets) => h('span', { class: 'lamps', role: 'img', 'aria-label': (sockets || []).map(socketName).join(', ') || t('data.nosocket') }, (sockets || []).map(lamp));

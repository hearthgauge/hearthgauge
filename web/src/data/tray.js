// The compare tray (up to four items) and the comparison itself. Fetched when a first item is put in.
import { h, t, to } from './ui.js';
import { toDOM } from '../vdom.js';
import { compareRows, allItems, detail } from './k-items.js';
import { thing } from './url.js';

export const trayView = (names) => h('div', { class: 'tray-in' },
  h('b', null, t('data.compare.n', { n: names.length })),
  h('ul', null, names.map((n) => h('li', null, h('span', null, n), h('button', { type: 'button', class: 'x', 'data-uncompare': n, 'aria-label': t('data.compare.remove', { name: n }), 'data-k': 'x:' + n }, '×')))),
  h('button', { type: 'button', class: 'key main', 'data-act': 'compare-open', disabled: names.length < 2, 'data-k': 'cmp-open' }, t(names.length < 2 ? 'data.compare.more' : 'data.compare.open')),
  h('button', { type: 'button', class: 'key', 'data-act': 'compare-clear', 'data-k': 'cmp-clear' }, t('data.compare.clear')));

export async function openCompare(ctx, names, dialog) {
  const all = await allItems(ctx.meta);
  const items = names.map((n) => all.find((r) => r.n === n)).filter(Boolean);
  const rows = compareRows(ctx.meta, items);
  const numbers = (v) => v.map(Number).filter((x) => !Number.isNaN(x));
  const node = h('div', { class: 'cmp' },
    h('div', { class: 'cmp-h' }, h('h2', { id: 'cmp-title' }, t('data.compare.title')), h('button', { type: 'button', class: 'key', 'data-act': 'compare-close' }, t('data.close'))),
    h('div', { class: 'wide', tabindex: '0', role: 'region', 'aria-label': t('data.compare.title') }, h('table', { class: 'matrix cmp-t n' + items.length },
      h('thead', null, h('tr', null, h('td', null), items.map((r) => h('th', { scope: 'col' }, to(thing('items', r.n, { cmp: names }), r.n))))),
      h('tbody', null, rows.map(([label, values, stat]) => {
        const top = stat && numbers(values.filter((v) => v !== '')).length ? Math.max(...numbers(values.filter((v) => v !== ''))) : null;
        const same = new Set(values.map(String)).size === 1;
        return h('tr', { class: same ? 'same' : null }, h('th', { scope: 'row' }, label), values.map((v) => h('td', { class: stat && !same && v !== '' && top > 0 && Number(v) === top ? 'high' : null }, v === '' ? '–' : v)));
      }),
      h('tr', null, h('th', { scope: 'row' }, t('data.lines')), items.map((r) => h('td', null, h('ul', { class: 'lines' }, (r.e || []).map((e, i) => h('li', { class: (r.u || []).includes(i) ? 'ln off' : 'ln' },
        h('i', { class: 'mark ' + ((r.u || []).includes(i) ? 'm-not_counted' : 'm-counted'), 'aria-hidden': 'true' }), h('span', { class: 'vh' }, t((r.u || []).includes(i) ? 'data.notcounted' : 'data.counted') + ': '), h('span', null, e)))))))))),
    h('p', { class: 'hint' }, t('data.compare.hint')));
  dialog.replaceChildren(toDOM(node));
  if (!dialog.open) dialog.showModal();
}
export { detail };

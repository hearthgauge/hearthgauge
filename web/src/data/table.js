// A table that draws only the rows on screen. Rows have one height (read from the first one drawn); the space of the
// others is held by two empty rows, their height given as an attribute (no inline style).
import { h } from '../vdom.js';
import { toDOM } from '../vdom.js';
import { t } from '../i18n.js';

const OVER = 8;

// Which columns go first when the box is too narrow: the least wanted, from the right. The name, a chosen stat and the
// column the table is sorted by stay.
export function dropOrder(columns, sort) {
  const key = sort.replace(/^-/, '');
  const rank = (c) => (c.cls === 'opt2' ? 0 : c.cls === 'opt' ? 1 : 2);
  return columns.filter((c, i) => i && c.cls !== 'stat' && c.key !== key).reverse().sort((a, b) => rank(a) - rank(b));
}
const empty = (v) => v === '' || v === null || v === undefined || (Array.isArray(v) && !v.some(Boolean));

export function createTable(box, { onOpen, onSort }) {
  let all = [], columns = [], fitted = 0, rows = [], sort = '', current = '', height = 33, frame = 0, drawn = '', headed = '';
  const table = document.createElement('table');
  const cols = document.createElement('colgroup'), head = document.createElement('thead'), body = document.createElement('tbody');
  const caption = document.createElement('caption');
  caption.className = 'vh';
  table.append(caption, cols, head, body);
  box.replaceChildren(table);

  const space = (px) => toDOM(h('tr', { class: 'pad', 'aria-hidden': 'true' }, h('td', { colspan: String(columns.length) }, h('svg', { width: '1', height: String(px), focusable: 'false' }))));

  function row(r, i) {
    const on = r.n === current || r.id === current;
    return toDOM(h('tr', { 'aria-rowindex': String(i + 2), class: on ? 'cur' : null, 'data-row': String(i) }, columns.map((c, j) => {
      let content = c.cell ? c.cell(r) : c.val(r);
      if (j && empty(content)) content = '–';
      const inner = j === 0 ? h('a', { href: c.href(r), class: 'name', tabindex: on || (!current && i === 0) ? '0' : '-1', 'data-k': 'row:' + i, 'data-open-row': '' }, content, c.sub ? h('small', null, c.sub(r)) : null) : content;
      return h(j === 0 ? 'th' : 'td', { class: [c.num ? 'n' : '', c.cls || ''].join(' ').trim() || null, scope: j === 0 ? 'row' : null }, inner);
    })));
  }

  // On a phone the box does not scroll by itself: the table is part of the page, and the window is what is on screen.
  const flows = () => getComputedStyle(box).overflowY === 'visible';
  const top = () => (flows() ? Math.max(0, -box.getBoundingClientRect().top) : box.scrollTop);
  const bottom = () => (flows() ? Math.max(0, innerHeight - box.getBoundingClientRect().top) : box.scrollTop + box.clientHeight);
  const move = (to) => { if (flows()) scrollBy(0, to - -box.getBoundingClientRect().top); else box.scrollTop = to; };

  function draw(force) {
    frame = 0;
    const from = Math.max(0, Math.floor(top() / height) - OVER);
    const until = Math.min(rows.length, Math.ceil(bottom() / height) + OVER);
    const key = from + ':' + until;
    if (!force && key === drawn) return;
    drawn = key;
    const focused = body.contains(document.activeElement) ? document.activeElement.getAttribute('data-k') : null;
    const out = [];
    if (from) out.push(space(from * height));
    for (let i = from; i < until; i++) out.push(row(rows[i], i));
    if (until < rows.length) out.push(space((rows.length - until) * height));
    body.replaceChildren(...out);
    const first = body.querySelector('tr[data-row]');
    if (first && first.offsetHeight && Math.abs(first.offsetHeight - height) > 0.5) { height = first.offsetHeight; drawn = ''; draw(true); return; }
    // the one row reachable by Tab must be among those drawn
    if (!body.querySelector('a[tabindex="0"]')) { const a = body.querySelector(`tr[data-row="${Math.min(until - 1, Math.max(from, Math.ceil(top() / height)))}"] a.name`); if (a) a.tabIndex = 0; }
    if (focused) body.querySelector(`[data-k="${focused}"]`)?.focus({ preventScroll: true });
  }
  const later = () => {
    if (!frame) frame = requestAnimationFrame(() => {
      if (all.length && box.clientWidth && box.clientWidth !== fitted) { fit(); draw(true); frame = 0; } else draw(false);
    });
  };

  function header() {
    cols.replaceChildren(...columns.map((c) => toDOM(h('col', { class: 'w-' + (c.w || 'auto') }))));
    head.replaceChildren(toDOM(h('tr', { 'aria-rowindex': '1' }, columns.map((c) => {
      const dir = sort === c.key ? 'ascending' : sort === '-' + c.key ? 'descending' : null;
      return h('th', { scope: 'col', class: [c.num ? 'n' : '', c.cls || ''].join(' ').trim() || null, 'aria-sort': dir },
        h('button', { type: 'button', 'data-sort': c.key, title: t('data.sortby', { what: c.label }) }, c.label, h('i', { class: 'dir', 'aria-hidden': 'true' }, dir === 'ascending' ? '▲' : dir === 'descending' ? '▼' : '')));
    }))));
  }
  // As many columns as the box holds, measured: the table never scrolls sideways.
  function fit() {
    const focused = head.contains(document.activeElement) ? document.activeElement.dataset.sort : null;
    const order = dropOrder(all, sort);
    body.replaceChildren();
    columns = all;
    fitted = box.clientWidth;
    header();
    while (fitted && order.length && table.offsetWidth > fitted) {
      const out = order.shift();
      columns = columns.filter((c) => c !== out);
      header();
    }
    if (focused) head.querySelector(`[data-sort="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  }
  box.addEventListener('scroll', later, { passive: true });
  addEventListener('scroll', () => { if (flows()) later(); }, { passive: true });
  new ResizeObserver(later).observe(box);

  function reveal(i) {
    const at = i * height, head_ = head.offsetHeight;
    if (at < top()) move(at);
    else if (at + height + head_ > bottom()) move(top() + at + height + head_ - bottom());
  }
  box.addEventListener('keydown', (e) => {
    const a = e.target.closest('a.name');
    if (!a) return;
    const i = Number(a.closest('tr').dataset.row);
    const page = Math.max(1, Math.floor(box.clientHeight / height) - 2);
    const next = { ArrowDown: i + 1, ArrowUp: i - 1, PageDown: i + page, PageUp: i - page, Home: 0, End: rows.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    const j = Math.max(0, Math.min(rows.length - 1, next));
    reveal(j);
    draw(true);
    const link = body.querySelector(`[data-k="row:${j}"]`);
    if (link) { body.querySelectorAll('a.name').forEach((x) => (x.tabIndex = -1)); link.tabIndex = 0; link.focus({ preventScroll: true }); }
  });
  box.addEventListener('click', (e) => {
    const sorter = e.target.closest('[data-sort]');
    if (sorter) return onSort(sorter.dataset.sort);
    const tr = e.target.closest('tr[data-row]');
    if (!tr || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (e.target.closest('a:not(.name),button,input')) return;
    e.preventDefault();
    onOpen(rows[Number(tr.dataset.row)]);
  });

  return {
    set(next) {
      const same = next.rows === rows;
      ({ columns: all, rows, sort, current } = next);
      caption.textContent = next.caption;
      table.setAttribute('aria-rowcount', String(rows.length + 1));
      const shape = all.map((c) => c.key + c.w + c.label).join('|') + sort;
      if (shape !== headed || box.clientWidth !== fitted) {
        headed = shape;
        fit();
      }
      if (!same && (!flows() || box.getBoundingClientRect().top < 0)) move(0);
      drawn = '';
      draw(true);
    },
    reveal(name) { const i = rows.findIndex((r) => r.n === name); if (i >= 0) { if (i * height < top() || i * height > bottom() - height * 2) move(Math.max(0, i * height - height * 2)); draw(true); } },
    focus(name) {
      const i = name ? rows.findIndex((r) => r.n === name || r.id === name) : -1;
      if (i >= 0) { reveal(i); draw(true); }
      const a = (i >= 0 && body.querySelector(`[data-k="row:${i}"]`)) || body.querySelector('a[tabindex="0"]');
      if (i >= 0 && a) { body.querySelectorAll('a.name').forEach((x) => (x.tabIndex = -1)); a.tabIndex = 0; }
      a?.focus({ preventScroll: true });
    },
  };
}

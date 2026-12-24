// "Your shared results" on the start page: the links and delete codes this browser got when the user shared
// (browser storage key `shares`, listed on the privacy page). Absent or blocked storage means an empty list.
import { h, toDOM } from './vdom.js';
import { t } from './i18n.js';
import { load, forgetShare } from './storage.js';
import { deleteResult, ApiError } from './api.js';
import { errorView } from './errors.js';
import { dayText } from './dates.js';

const SHARE_ID = /^[a-z2-7]{12}$/;

export function myShares(store) {
  const list = load('shares', [], store);
  return (Array.isArray(list) ? list : []).filter((s) => s && SHARE_ID.test(String(s.share_id)) && typeof s.delete_token === 'string');
}

export function renderMyShares(root, { apiBase = '', store, fetchImpl } = {}) {
  if (!root) return;
  const draw = (note) => {
    const list = myShares(store);
    root.hidden = list.length === 0;
    root.replaceChildren(toDOM(h('div', null,
      h('h2', { id: 'my-shares-title' }, t('mine.title')),
      h('ul', { class: 'my-shares-list' }, list.map((s) => h('li', null,
        h('a', { href: '/r/' + s.share_id }, t('mine.open', { id: s.share_id })), ' ', s.created ? h('span', { class: 'note' }, dayText(s.created)) : null, ' ',
        // the visible words start the accessible name (WCAG 2.5.3); the id says which result
        h('button', { type: 'button', class: 'btn', 'data-id': s.share_id }, t('delete.button'), h('span', { class: 'visually-hidden' }, ' ' + s.share_id))))),
      h('p', { class: 'note', role: 'status', id: 'my-shares-status' }, note || ''))));
    root.setAttribute('aria-labelledby', 'my-shares-title');
    for (const b of root.querySelectorAll('button[data-id]')) b.addEventListener('click', () => remove(b.dataset.id, b));
  };
  const remove = async (id, button) => {
    const entry = myShares(store).find((s) => s.share_id === id);
    if (!entry) return draw('');
    button.disabled = true;
    try {
      await deleteResult(id, entry.delete_token, { apiBase, fetchImpl });
      forgetShare(id, store);
      draw(t('delete.done'));
    } catch (e) {
      // Already gone on the server: drop the stale entry. A wrong code or any other failure keeps it and says why.
      if (e instanceof ApiError && (e.code === 'not_found' || e.code === 'gone')) { forgetShare(id, store); return draw(t('mine.removed')); }
      draw(errorView(e instanceof ApiError ? e : { code: 'network' }).text);
    }
  };
  draw('');
}

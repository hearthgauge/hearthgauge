// Back and Forward, and a file handed by the start page. Loaded when first used.
import { t } from '../i18n.js';
import { sourceFromSearch } from './address.js';

export function popstate(e, { ui, shelf, dialog, start, startNamed, fromAddress, isNew }) {
  if (e.state === null && location.hash.startsWith('#w=')) return location.reload();     // another link pasted on this page
  if (e.state === null && location.hash) return;                 // the skip link, not a change of build
  ui.notice = '';
  if (isNew()) return fromAddress();
  const named = sourceFromSearch(location.search);
  if (named) return startNamed(named);
  const k = e.state && e.state.k;
  const held = k ? shelf.recall(k) : shelf.last();
  if (held) start(held.source, { resume: held });
  else if (k) dialog.show(t('desk.err.gone'));
}

// A file handed by the start page. Refused by the server, it is forgotten and the build the tab had comes back;
// not read for another reason (network), it waits and a reload asks again.
export async function startHanded(handed, { store, ui, shelf, dialog, start, errorText, REFUSED }) {
  const before = shelf.last();
  await start(handed.source, { resume: handed });
  if (!store.error || store.doc || !REFUSED.includes(store.error.code)) return;
  const why = errorText(store.error);
  shelf.dropPending();
  ui.failed = null;
  if (before) await start(before.source, { resume: before });
  dialog.show(why);
}

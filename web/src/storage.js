// The only module that touches localStorage. Every access is wrapped: storage can be
// absent, full or blocked (private window), and the page must work without it.
// Keys (listed on the privacy page): theme, labs, shares, answers. The tab's own result is in sessionStorage (key `result`, below): gone with the tab.
export function load(key, fallback = null, store = globalThis.localStorage) {
  try {
    const raw = store.getItem(key);
    return raw === null || raw === undefined ? fallback : JSON.parse(raw);
  } catch (e) { return fallback; }
}

export function save(key, value, store = globalThis.localStorage) {
  try { store.setItem(key, JSON.stringify(value)); return true; } catch (e) { return false; }
}

// "My shared results": [{share_id, delete_token, created}], newest first, capped.
export function rememberShare(entry, store = globalThis.localStorage) {
  const list = load('shares', [], store);
  const next = [entry, ...(Array.isArray(list) ? list : []).filter((s) => s && s.share_id !== entry.share_id)].slice(0, 50);
  return save('shares', next, store);
}

export function forgetShare(shareId, store = globalThis.localStorage) {
  const list = load('shares', [], store);
  return save('shares', (Array.isArray(list) ? list : []).filter((s) => s && s.share_id !== shareId), store);
}

// The result on screen, for this tab only (sessionStorage, key `result`): {v: 1, at, id, report}. It lets a reload, Back then Forward, or the same
// address typed again in the tab show the result again without asking for the file a second time. Nothing of it is in the address. The service keeps a
// result handle for 24 hours, so an older entry is dropped (it could not be shared or compared any more).
export const TAB_KEY = 'result';
export const TAB_MAX_AGE = 24 * 3600 * 1000;
const tabStore = () => { try { return globalThis.sessionStorage; } catch (e) { return undefined; } };
export function saveTabResult(entry, store = tabStore()) {
  if (!store || !entry || !entry.report) return false;
  return save(TAB_KEY, { v: 1, at: Number.isFinite(entry.at) ? entry.at : Date.now(), id: entry.id || null, report: entry.report }, store);
}
export function dropTabResult(store = tabStore()) { try { store && store.removeItem(TAB_KEY); } catch (e) { /* blocked storage: nothing was kept */ } }
// {status: 'none' | 'ok' | 'gone', entry}. A malformed or too old entry is dropped and reads 'gone'.
export function loadTabResult(now = Date.now(), store = tabStore()) {
  if (!store) return { status: 'none', entry: null };
  const e = load(TAB_KEY, null, store);
  if (e === null) return { status: 'none', entry: null };
  if (!e || e.v !== 1 || !e.report || typeof e.report !== 'object' || !Number.isFinite(e.at) || now - e.at > TAB_MAX_AGE || now < e.at - 60000) {
    dropTabResult(store);
    return { status: 'gone', entry: null };
  }
  return { status: 'ok', entry: e };
}

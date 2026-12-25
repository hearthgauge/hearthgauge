// The only module that touches localStorage, with theme.js (a plain script, before the modules load). Every access is wrapped: storage can be
// absent, full or blocked (private window), and the page must work without it.
// Keys (listed on the privacy page): theme, labs, shares, answers, tools.<key> (one per tool of /tools). What the workbench keeps of a build is in sessionStorage (desk/session.js): gone with the tab.
// The browser's own store is looked up inside the try: where storage is blocked, reading globalThis.localStorage itself throws.
const of = (store) => (store === undefined ? globalThis.localStorage : store);

export function load(key, fallback = null, store) {
  try {
    const raw = of(store).getItem(key);
    return raw === null || raw === undefined ? fallback : JSON.parse(raw);
  } catch (e) { return fallback; }
}

export function save(key, value, store) {
  try { of(store).setItem(key, JSON.stringify(value)); return true; } catch (e) { return false; }
}

export function remove(key, store) {
  try { of(store).removeItem(key); return true; } catch (e) { return false; }
}

// "My shared results": [{share_id, delete_token, created}], newest first, capped.
export function rememberShare(entry, store) {
  const list = load('shares', [], store);
  const next = [entry, ...(Array.isArray(list) ? list : []).filter((s) => s && s.share_id !== entry.share_id)].slice(0, 50);
  return save('shares', next, store);
}

export function forgetShare(shareId, store) {
  const list = load('shares', [], store);
  return save('shares', (Array.isArray(list) ? list : []).filter((s) => s && s.share_id !== shareId), store);
}

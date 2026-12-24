// The only module that touches localStorage. Every access is wrapped: storage can be
// absent, full or blocked (private window), and the page must work without it.
// Keys (listed on the privacy page): theme, labs, shares, answers. What the workbench keeps of a build is in sessionStorage (desk/session.js): gone with the tab.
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

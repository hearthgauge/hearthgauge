// The anonymous visit count (POST /v1/hit, gateway/hit.py): one empty request when a visitor arrives, no identifier and nothing stored
// in the browser. The server keeps a number per day, and counts a visitor once a day whatever is sent. Going from page to page in a tab
// does not send it again (the tab's own list of this site's pages, where the browser has one; the site sends no referrer), nor does a
// browser that asks not to be tracked, nor an automated one. A failure is ignored: the page never waits for it.
export function countable({ nav = globalThis.navigator || {}, history = globalThis.navigation } = {}) {
  if (nav.webdriver || nav.globalPrivacyControl === true || String(nav.doNotTrack) === '1') return false;
  const here = history && history.currentEntry;
  return !(here && here.index > 0);
}

export function countVisit({ apiBase = '', stagingToken = '' } = {}, { fetchImpl = globalThis.fetch, ...env } = {}) {
  if (!apiBase || !countable(env)) return false;
  const headers = { 'Content-Type': 'application/json' };
  if (stagingToken) headers['X-Staging-Token'] = stagingToken;
  try {
    Promise.resolve(fetchImpl(apiBase + '/v1/hit', { method: 'POST', headers, body: '', keepalive: true, referrerPolicy: 'no-referrer', credentials: 'omit' })).catch(() => {});
  } catch (e) { return false; }
  return true;
}

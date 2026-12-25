// The state of the game worlds, from GET /v1/servers of our own API (docs/tools-api.md). Pure (no DOM).
// Anything not said for sure is null: no answer, a bad field, a reading too old.

export const MAX_AGE = 15 * 60 * 1000;

// The answer as the page shows it: [{name, region, online, checked}] (checked: a Date or null), or null if it is not one.
export function readWorlds(data, now = Date.now()) {
  if (!Array.isArray(data?.worlds)) return null;
  return data.worlds.slice(0, 100).filter((w) => w && typeof w.name === 'string' && w.name.trim()).map((w) => {
    const time = typeof w.checked_at === 'string' ? Date.parse(w.checked_at) : NaN;
    const fresh = Number.isFinite(time) && now - time <= MAX_AGE;
    return {
      name: w.name.trim().slice(0, 60),
      region: typeof w.region === 'string' ? w.region.slice(0, 12) : '',
      online: fresh && typeof w.online === 'boolean' ? w.online : null,
      checked: Number.isFinite(time) ? new Date(time) : null,
    };
  });
}

// null when there is no API or it does not answer. Nothing of the player's is sent.
export async function fetchWorlds({ apiBase = '', stagingToken = '' } = {}, fetchImpl = globalThis.fetch, now = Date.now()) {
  if (!apiBase) return null;
  try {
    const res = await fetchImpl(apiBase + '/v1/servers', {
      headers: stagingToken ? { 'X-Staging-Token': stagingToken } : {},
      credentials: 'omit', referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(10000),
    });
    return res.ok ? readWorlds(await res.json(), now) : null;
  } catch (e) { return null; }
}

// After a failed check the names stay, the states do not.
export const forget = (worlds) => worlds.map((w) => ({ ...w, online: null }));

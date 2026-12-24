// The level-by-level reading: the server allows only a few an hour, so it is asked when the Leveling tab is shown or
// the Overview's block is pressed, once per build and fighting style, and the page says when the limit is near. Loaded
// with those two tabs, which share what was read.
import { t } from '../i18n.js';
import { getMeta, postReport } from '../api.js';
import { withPass } from '../pass.js';
import { waitForJob } from '../transport.js';
import { load, save } from '../storage.js';

const KEY = 'bench.levels';                      // when this tab asked, to say what is left
const HOUR = 3600e3, DAY = 24 * HOUR, NEAR = 2;
const asked = new Map();                          // key -> promise of the job's answer
let limits = null;                                // {hour, day} of /v1/meta

const store = () => { try { return globalThis.sessionStorage; } catch (e) { return undefined; } };
const times = (now) => { const l = store() ? load(KEY, [], store()) : []; return (Array.isArray(l) ? l : []).filter((x) => now - x < DAY); };

export function loadLimits(apiBase, fetchImpl) {
  if (limits || !apiBase) return Promise.resolve(limits);
  return getMeta({ apiBase, fetchImpl }).then((m) => {
    const l = m && m.limits;
    if (l && l.leveling_per_hour > 0) limits = { hour: l.leveling_per_hour, day: l.leveling_per_day || l.leveling_per_hour };
    return limits;
  }, () => null);
}

// What to say before asking, or '' while there is room. The count is this tab's own, so it can only be too generous.
export function leftNote(lim = limits, now = Date.now()) {
  if (!lim) return '';
  const all = times(now);
  const left = Math.max(0, Math.min(lim.hour - all.filter((x) => now - x < HOUR).length, lim.day - all.length));
  return left > NEAR ? '' : t(left === 0 ? 'desk.levels.none' : left === 1 ? 'desk.levels.one' : 'desk.levels.left', { n: left, hour: lim.hour, day: lim.day });
}

export const readingKey = (buildKey, engine) => buildKey + '|' + (engine || '');
export const readingOf = (key) => asked.get(key) || null;

// The report with leveling of a file, as the finished job: {report, id}. A failure is forgotten, to be asked again.
export function askReading(key, bytes, engine, service) {
  if (asked.has(key)) return asked.get(key);
  const options = { leveling: 'on', ...(engine ? { engine } : {}) };
  const out = (async () => {
    for (let tries = 0; ; tries++) {
      try {
        const first = await withPass(service.passes, (pass) => postReport(bytes, { apiBase: service.apiBase, pass, options }));
        if (store()) save(KEY, [...times(Date.now()), Date.now()], store());
        return await waitForJob(first, { apiBase: service.apiBase });
      } catch (e) {                                   // the server still holds this visitor's earlier request
        if (tries >= 4 || !e || (e.reason !== 'inflight' && e.code !== 'busy')) throw e;
        await new Promise((ok) => setTimeout(ok, 1500));
      }
    }
  })();
  asked.set(key, out);
  out.catch(() => asked.delete(key));
  return out;
}

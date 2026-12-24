// "Builds like this one" (contracts/match-key.md section 5). Not a score: candidates share the race, the main class and
// about the same levels in it; the order is freshness, then date, then id. No rank, no figure from the model is read.
import { racePart } from './provenance.js';

// The class with the most levels (ties: the name that sorts first).
export function mainClass(classes) {
  let best = null;
  for (const c of Array.isArray(classes) ? classes : []) {
    const name = String(c && c.name || '').toLowerCase();
    const levels = Number(c && c.levels);
    if (!name || !Number.isFinite(levels)) continue;
    if (!best || levels > best.levels || (levels === best.levels && name < best.name)) best = { name, levels };
  }
  return best;
}

// Same normalised race, or one race is the other plus an iconic suffix ("dhampir" and "dhampir dark bargainer").
export function sameRace(a, b) {
  if (!a || !b) return a === b;
  return a === b || a.startsWith(b + ' ') || b.startsWith(a + ' ');
}

const touched = (r) => r.last_touched || '';
// Fresh rows first, then the most recently touched (an unknown date last), then the id.
function order(a, b) {
  if (a.fresh !== b.fresh) return a.fresh ? -1 : 1;
  const ta = touched(a), tb = touched(b);
  if (ta !== tb) return !ta ? 1 : !tb ? -1 : ta < tb ? 1 : -1;
  return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
}

// row: a KB row (index.json). rows: all rows. Returns at most `max` rows, the reference row itself excluded.
export function similarBuilds(row, rows, max = 3) {
  const ref = mainClass(row.classes);
  if (!ref) return [];
  const race = racePart(row.match_key || '');
  return (Array.isArray(rows) ? rows : [])
    .filter((r) => {
      if (r.id === row.id) return false;
      const m = mainClass(r.classes);
      return m && m.name === ref.name && Math.abs(m.levels - ref.levels) <= 2 && sameRace(racePart(r.match_key || ''), race);
    })
    .sort(order)
    .slice(0, max);
}

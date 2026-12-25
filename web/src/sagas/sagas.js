// Adapted from yourddo (MIT), see THIRD-PARTY-NOTICES.md.
// Saga progress (from src/domains/sagaTracker/logic.ts). Pure. A character's record is {done, since, seq, plan}: `done`
// is quest -> number of the tick, `since` is saga -> number of its last new run. A quest shared by several sagas is
// ticked once and counts for each, until that saga starts a new run. Numbers, not clock times: a changed clock cannot
// bring an old run back.
import { isRecord } from './chars.js';

export const TIERS = ['heroic', 'epic', 'legendary'];

export function cleanRecord(c) {
  const numbers = (v) => Object.fromEntries(Object.entries(isRecord(v) ? v : {}).filter(([, n]) => Number.isSafeInteger(n) && n > 0));
  const done = numbers(c.done), since = numbers(c.since);
  const seq = Math.max(0, Number.isSafeInteger(c.seq) ? c.seq : 0, ...Object.values(done), ...Object.values(since));
  return { done, since, seq, plan: Array.isArray(c.plan) ? [...new Set(c.plan.filter((x) => typeof x === 'string'))] : [] };
}

export const counts = (rec, sagaId, questId) => (rec.done[questId] || 0) > (rec.since[sagaId] || 0);
export const doneIn = (rec, saga) => saga.quests.filter((q) => counts(rec, saga.id, q)).length;

// Ticks (on) or unticks quests as seen from one saga. A quest that already counts for it is left as it is.
export function tick(rec, sagaId, questIds, on) {
  const done = { ...rec.done };
  let { seq } = rec;
  for (const q of questIds) {
    if (!on) delete done[q];
    else if (!counts(rec, sagaId, q)) done[q] = ++seq;
  }
  return { ...rec, done, seq };
}

// The saga was turned in: what was ticked before no longer counts for it (it still does for the others).
export const newRun = (rec, sagaId) => ({ ...rec, seq: rec.seq + 1, since: { ...rec.since, [sagaId]: rec.seq + 1 } });

export function togglePlan(rec, sagaId, on) {
  const plan = rec.plan.filter((x) => x !== sagaId);
  return { ...rec, plan: on ? [...plan, sagaId] : plan };
}

// The quests still needed by the chosen sagas: those advancing the most sagas first, then by level and name.
export function session(data, rec) {
  const chosen = data.sagas.filter((s) => rec.plan.includes(s.id));
  const left = new Map(chosen.map((s) => [s.id, 0]));
  const queue = data.quests.flatMap((quest) => {
    const needs = chosen.filter((s) => s.quests.includes(quest.id) && !counts(rec, s.id, quest.id));
    for (const s of needs) left.set(s.id, left.get(s.id) + 1);
    return needs.length ? [{ quest, needs }] : [];
  });
  queue.sort((a, b) => b.needs.length - a.needs.length || a.quest.level - b.quest.level || a.quest.name.localeCompare(b.quest.name, 'en'));
  return { queue, left, shared: queue.filter((x) => x.needs.length > 1).length };
}

export const sagasOf = (data, questId) => data.sagas.filter((s) => s.quests.includes(questId));
export const levels = (data, saga) => {
  const all = data.quests.filter((q) => saga.quests.includes(q.id)).map((q) => q.level);
  const lo = Math.min(...all), hi = Math.max(...all);
  return !all.length ? '' : lo === hi ? String(lo) : `${lo}-${hi}`;
};

// The saga table's rows for a tier ('' for all) and the words of a search in saga and quest names.
export function find(data, tier, has) {
  const name = new Map(data.quests.map((q) => [q.id, q.name]));
  return data.sagas.filter((s) => (!tier || s.tier === tier) && has([s.name, s.giver, ...s.quests.map((q) => name.get(q))].join(' ')));
}

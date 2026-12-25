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

// No saga list with a licence that lets us publish it was found, so the player writes each saga once (kept beside the
// characters, the same for all of them) from the quests of data/favor.json. A quest of two tiers is two quests here.
const AT = { heroic: (l) => l < 20, epic: (l) => l >= 20, legendary: (l) => l >= 30 };
export function questList(favorQuests) {
  return favorQuests.flatMap((q) => TIERS.flatMap((tier) => {
    const level = [...q.l].reverse().find(AT[tier]);
    return level ? [{ id: `${q.id}-${tier}`, tier, level, pack: q.a, name: tier === 'heroic' ? q.n : q.epic || q.n }] : [];
  }));
}

export const MAX_SAGAS = 100;
export function cleanOwn(raw) {
  const seen = new Set();
  return (Array.isArray(raw) ? raw : [])
    .filter((s) => isRecord(s) && typeof s.id === 'string' && TIERS.includes(s.tier) && !seen.has(s.id) && seen.add(s.id))
    .slice(0, MAX_SAGAS)
    .map((s) => ({ id: s.id, name: String(s.name ?? '').slice(0, 60) || s.id, tier: s.tier,
      quests: [...new Set((Array.isArray(s.quests) ? s.quests : []).filter((q) => typeof q === 'string'))] }));
}

export function addSaga(own, name, tier) {
  const to = String(name ?? '').trim().slice(0, 60);
  if (!to || !TIERS.includes(tier) || own.length >= MAX_SAGAS) return own;
  const n = 1 + Math.max(0, ...own.map((s) => Number(s.id.slice(3)) || 0));
  return [...own, { id: 'my-' + n, name: to, tier, quests: [] }];
}
export const dropSaga = (own, id) => own.filter((s) => s.id !== id);
export const addQuests = (own, id, quests) => own.map((s) => (s.id === id ? { ...s, quests: [...new Set([...s.quests, ...quests])] } : s));
export const dropQuest = (own, id, quest) => own.map((s) => (s.id === id ? { ...s, quests: s.quests.filter((q) => q !== quest) } : s));

export const sagasOf = (data, questId) => data.sagas.filter((s) => s.quests.includes(questId));
export const levels = (data, saga) => {
  const all = data.quests.filter((q) => saga.quests.includes(q.id)).map((q) => q.level);
  const lo = Math.min(...all), hi = Math.max(...all);
  return !all.length ? '' : lo === hi ? String(lo) : `${lo}-${hi}`;
};

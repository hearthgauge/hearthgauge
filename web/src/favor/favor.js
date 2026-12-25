// Favor: what a quest gives at each difficulty, the totals of a character, and the shortest list of quests to a
// threshold. Pure. Data: data/favor.json (tools/favor_data.py, which says where each figure comes from).
import { isRecord } from '../sagas/chars.js';

// Lowest first. `s` is a quest only playable Solo; Reaper counts as Elite.
export const ORDER = 'scnhe';
const TIMES = { s: 1, c: 0.5, n: 1, h: 2, e: 3 };

export const value = (quest, letter) => (letter && quest.d.includes(letter) ? Math.floor(quest.f * TIMES[letter]) : 0);
export const max = (quest) => value(quest, quest.d[quest.d.length - 1]);

// The difficulty to run when the player plays at `wanted`: the quest's highest one up to it (a solo quest is run solo).
export function runAt(quest, wanted) {
  const top = ORDER.indexOf(wanted);
  return [...quest.d].reverse().find((x) => x === 's' || ORDER.indexOf(x) <= top) || null;
}

export function cleanDone(c) {
  const done = isRecord(c.done) ? c.done : {};
  return { done: Object.fromEntries(Object.entries(done).filter(([, x]) => typeof x === 'string' && x.length === 1 && ORDER.includes(x))) };
}

export function mark(done, id, letter) {
  const next = { ...done };
  if (letter) next[id] = letter; else delete next[id];
  return next;
}

// {total: {have, max}, by: Map(patron -> {have, max})}
export function totals(quests, done) {
  const total = { have: 0, max: 0 }, by = new Map();
  for (const q of quests) {
    const p = by.get(q.p) || { have: 0, max: 0 };
    const have = value(q, done[q.id]);
    p.have += have; total.have += have;
    p.max += max(q); total.max += max(q);
    by.set(q.p, p);
  }
  return { total, by };
}

export const nextTier = (tiers, have) => tiers.find((x) => x.at > have) || null;

// The quests that bring a patron (null: all patrons, for total favor) to `target`. Each quest's gain does not depend on
// the others, so taking the largest gains first gives a list no other choice can make shorter. Ties: lower level first.
export function plan(quests, done, { patron = null, target, difficulty = 'e', level = 0, raids = true, skip = [] }) {
  const out = new Set(skip);
  const mine = patron ? quests.filter((q) => q.p === patron) : quests;
  const have = mine.reduce((sum, q) => sum + value(q, done[q.id]), 0);
  const open = [];
  for (const q of mine) {
    if ((level && q.l[0] > level) || (!raids && q.raid) || out.has(q.a)) continue;
    const run = runAt(q, difficulty);
    const gain = value(q, run) - value(q, done[q.id]);
    if (gain > 0) open.push({ quest: q, run, gain });
  }
  open.sort((a, b) => b.gain - a.gain || a.quest.l[0] - b.quest.l[0] || a.quest.n.localeCompare(b.quest.n, 'en'));
  const picks = [];
  let after = have;
  for (const x of open) {
    if (after >= target) break;
    picks.push(x);
    after += x.gain;
  }
  return { have, after, need: Math.max(0, target - have), picks, reached: after >= target };
}

// Every quest of the list marked at the highest difficulty it has up to `wanted`, where that gives more than what is
// ticked. Returns the new ticks and how many changed.
export function markAll(done, quests, wanted = 'e') {
  const next = { ...done };
  let n = 0;
  for (const q of quests) {
    const run = runAt(q, wanted);
    if (run && value(q, run) > value(q, done[q.id])) { next[q.id] = run; n++; }
  }
  return { done: next, n };
}

// The "skills" part of the Character tab: one row per skill with its ranks, whether the classes taken have it, and the skill points left
// at each level. A character holds the points bought at each heroic level (a point is one rank of a class skill, half a rank of another);
// a change puts the point at the earliest level that has one to spare. The points of a level and the highest rank come from the server.
import { h, budgetBar, copy, problemList, stepper, t, waiting } from './kit.js';
import * as fmt from '../format.js';

const rank = (row, i) => (row.class_at[i] === false ? 0.5 : 1);
export const ranksOf = (points, row) => (points || []).reduce((sum, p, i) => sum + p * rank(row, i), 0);
export const spentAt = (skills, i) => Object.values(skills || {}).reduce((sum, list) => sum + (Number(list[i]) || 0), 0);

// The rank a character level allows: level + 3 once a class has had the skill, half of it before.
const capAt = (row, i) => (row.class_at.slice(0, i + 1).some((c) => c) ? i + 4 : (i + 4) / 2);

// The level (0-based) that takes one more point of the skill, or -1: class levels first, then the others, never above a cap.
export function levelFor(skills, row, byLevel, heroic) {
  const points = skills[row.name] || [];
  const fits = (i) => {
    if (spentAt(skills, i) + 1 > ((byLevel[i] && byLevel[i].of) || 0)) return false;
    let sum = 0;
    for (let j = 0; j < heroic; j++) {
      sum += ((Number(points[j]) || 0) + (j === i ? 1 : 0)) * rank(row, j);
      if (j >= i && sum > capAt(row, j)) return false;
    }
    return sum <= row.max;
  };
  const levels = Array.from({ length: heroic }, (_, i) => i);
  return [...levels.filter((i) => row.class_at[i]), ...levels.filter((i) => !row.class_at[i])].find(fits) ?? -1;
}

const padded = (list, n) => Array.from({ length: Math.max(n, (list || []).length) }, (_, i) => Number((list || [])[i]) || 0);
const trimmed = (list) => { const out = [...(list || [])]; while (out.length && !out[out.length - 1]) out.pop(); return out.join(); };

/** One point more (how 1), one less (-1), as many as fit ('max') or none ('clear'). Returns the new grid, or null when nothing moves. */
export function changeSkill(skills, row, how, byLevel, heroic) {
  const out = copy(skills || {});
  const points = out[row.name] = padded(out[row.name], heroic);
  let moved = false;
  if (how === 1 || how === 'max') {
    for (let i; (i = levelFor(out, row, byLevel, heroic)) >= 0;) { points[i] += 1; moved = true; if (how === 1) break; }
  } else if (how === 'clear') {
    moved = points.some((p) => p > 0);
    points.fill(0);
  } else {
    for (let i = points.length - 1; i >= 0 && !moved; i--) if (points[i] > 0) { points[i] -= Math.min(1, points[i]); moved = true; }
  }
  return moved ? out : null;
}

// Back to the numbers as opened is the list as opened, so that nothing counts as changed.
export function asOpened(skills, base) {
  const out = {};
  for (const [name, list] of Object.entries(skills)) {
    const was = base && base[name];
    if (was && trimmed(was) === trimmed(list)) out[name] = was;
    else if (was || trimmed(list).replace(/[0,]/g, '')) out[name] = list;
  }
  for (const [name, was] of Object.entries(base || {})) if (!out[name]) out[name] = trimmed(was) ? padded([], was.length) : was;
  return !base && !Object.keys(out).length ? null : out;
}

const classWords = (row, heroic) => {
  const at = row.class_at.slice(0, heroic), n = at.filter((c) => c).length;
  if (n === at.length) return t('desk.ch.skills.class');
  return n ? t('desk.ch.skills.some', { n, of: at.length }) : t('desk.ch.skills.cross');
};

export default function createPart() {
  return {
    view(api) {
      const head = [h('h3', null, t('desk.ch.part.skills')), waiting(api), problemList(api)];
      const data = api.data, value = api.value;
      if (!data || !value) return h('div', null, head);
      const heroic = Math.min(value.classes.length, 20);
      const skills = value.skills || {};
      const byLevel = (data.budgets.skills && data.budgets.skills.by_level) || [];
      const levels = Array.from({ length: heroic }, (_, i) => ({ level: i + 1, spent: spentAt(skills, i), of: (byLevel[i] && byLevel[i].of) || 0 }));
      const spent = levels.reduce((s, l) => s + l.spent, 0), of = levels.reduce((s, l) => s + l.of, 0);
      const over = levels.filter((l) => l.spent > l.of);
      const stats = (api.doc && api.doc.stats) || {};
      const totalOf = (row) => (row.total !== undefined ? row.total : stats['skill.' + row.name] ? stats['skill.' + row.name].value : null);
      const anyTome = data.skills.some((r) => r.tome);
      // the sheet totals skills with ranks only: at 0 ranks the part of the ability is known, and said as that part
      const fromAbility = (row) => {
        const score = (data.scores || []).find((s) => s.ability === row.ability);
        if (!score || typeof score.total !== 'number') return h('span', { class: 'hint', title: t('desk.ch.skills.unknown') }, '–');
        const n = Math.floor((score.total - 10) / 2);
        return h('small', { title: t('desk.ch.skills.unknown') }, t('desk.ch.skills.ability', { n: n >= 0 ? '+' + n : n, ability: row.ability }));
      };
      const put = (row, how) => {
        const next = changeSkill(api.value.skills, row, how, byLevel, heroic);
        if (!next) return;
        api.set({ skills: asOpened(next, api.base && api.base.skills) });
        api.say(t('desk.ch.skills.said', { name: row.name, n: fmt.short(ranksOf(next[row.name], row), 1) }));
      };
      const line = (row) => {
        const ranks = ranksOf(skills[row.name], row), room = levelFor(skills, row, byLevel, heroic) >= 0, total = totalOf(row);
        return h('tr', { class: ranks > row.max ? 'over' : false },
          h('th', { scope: 'row' }, h('span', { class: 'ch-skill-n' }, row.name), h('small', null, row.ability + ', ' + classWords(row, heroic))),
          h('td', { class: 'ch-skill-r' }, stepper({ k: 'ch:skill:' + row.name, label: row.name, value: ranks, min: 0, max: room ? Infinity : ranks,
            format: (v) => fmt.short(v, 1), onChange: (next) => put(row, next > ranks ? 1 : -1) }),
          h('small', null, t('desk.ch.skills.max', { n: fmt.short(row.max, 1) }), ranks > row.max ? ' ' + t('desk.ch.skills.above') : '')),
          anyTome ? h('td', { class: 'n' }, row.tome ? '+' + row.tome : '') : null,
          h('td', { class: 'n ch-skill-t', 'data-label': t('desk.ch.skills.total') }, total === null ? fromAbility(row) : fmt.short(total, 0)),
          h('td', { class: 'ch-skill-a' },
            room ? h('button', { type: 'button', class: 'key', 'data-k': 'ch:max:' + row.name, 'aria-label': t('desk.ch.skills.fill.one', { name: row.name }), onclick: () => put(row, 'max') }, t('desk.ch.skills.fill')) : null,
            ranks ? h('button', { type: 'button', class: 'key', 'data-k': 'ch:none:' + row.name, 'aria-label': t('desk.ch.skills.clear.one', { name: row.name }), onclick: () => put(row, 'clear') }, t('desk.ch.skills.clear')) : null));
      };
      const th = (key, cls = false) => h('th', { scope: 'col', class: cls }, t(key));
      return h('div', null, head,
        value.skills ? null : h('p', { class: 'ch-note' }, t('desk.ch.skills.assumed')),
        budgetBar({ label: t('desk.ch.skills.points'), spent, of }),
        over.length ? h('ul', { class: 'ch-over', role: 'status' }, over.map((l) => h('li', null, t('desk.ch.skills.over', { level: l.level, spent: l.spent, of: l.of })))) : null,
        h('h4', null, t('desk.ch.skills.left')),
        h('ol', { class: 'ch-levels' }, levels.map((l) => h('li', { class: l.spent > l.of ? 'over' : l.spent < l.of ? 'free' : false, title: t('desk.ch.skills.at', { level: l.level, n: l.of - l.spent, of: l.of }) },
          h('small', { 'aria-hidden': 'true' }, l.level), h('b', { 'aria-hidden': 'true' }, l.of - l.spent), h('span', { class: 'vh' }, t('desk.ch.skills.at', { level: l.level, n: l.of - l.spent, of: l.of }))))),
        h('table', { class: 'ch-skill-table' }, h('caption', { class: 'vh' }, t('desk.ch.part.skills')),
          h('thead', null, h('tr', null, th('desk.ch.skills.skill'), th('desk.ch.skills.ranks'), anyTome ? th('desk.ch.skills.tome', 'n') : null, th('desk.ch.skills.total', 'n'),
            h('th', { scope: 'col' }, h('span', { class: 'vh' }, t('desk.ch.skills.actions'))))),
          h('tbody', null, data.skills.map(line))));
    },
  };
}

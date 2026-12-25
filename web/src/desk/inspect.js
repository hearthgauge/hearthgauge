// "How it is made": the right column explains the figure last touched. A target is a short text,
// 'dps', 'figure:<key>', 'row:<id>', 'group:<key>', 'chain:<i>', 'stat:<key>' or 'defence:<key>'. Every term of an
// explanation is itself a link; the history keeps the way back. Pure.
import { t } from '../i18n.js';
import { h, ev, link } from './ui.js';
import * as fmt from './format.js';

export const START = 'dps';
export const parseTarget = (s) => {
  const i = String(s).indexOf(':');
  return i < 0 ? { kind: String(s), id: '' } : { kind: s.slice(0, i), id: s.slice(i + 1) };
};

// history: a list of targets, the last one on screen. 'dps' always starts it.
export function visit(history, target) {
  if (history[history.length - 1] === target) return history;
  if (target === START) return [START];
  return [...history, target].slice(-12);
}
export const back = (history) => (history.length > 1 ? history.slice(0, -1) : history);

// The stat that a key figure stands for.
export const figureStat = (doc, key) => {
  if (key === 'spell_power') {             // the figure is one element's ("Electric Spell Power"), never the universal one
    const f = doc.figures.find((x) => x.key === key);
    return (f && Object.keys(doc.stats).find((k) => k.startsWith('spell_power.') && f.label.includes(k.slice(12)))) || null;
  }
  return doc.stats[key] ? key : null;
};
export const targetOfFigure = (doc, key) => {
  if (key === 'dps') return 'dps';
  if (key === 'ehp_phys') return 'defence:phys';
  if (key === 'ehp_mag') return 'defence:mag';
  const s = figureStat(doc, key);
  return s ? 'stat:' + s : 'figure:' + key;
};

export const big = (text, letter) => h('p', { class: 'i-v' }, h('b', null, text), ' ', ev(letter));
export const para = (text) => (text ? h('p', { class: 'i-note' }, text) : null);
export const h4 = (text) => h('h3', null, text);
export const line = (label, val, target) => h('li', { class: 'term' }, target ? link(target, [h('span', null, label), h('b', null, val)], 'termb') : h('span', { class: 'termb' }, h('span', null, label), h('b', null, val)));

export function change(doc, pinned, pick, opts) {
  const old = pinned && pick(pinned), now = pick(doc);
  if (old === null || old === undefined || now === null || now === undefined) return null;
  const c = fmt.change(now, old, opts);
  return c.dir === 'same' ? null : h('p', { class: 'i-d ' + c.dir }, t('desk.since', { change: c.text, label: pinned.label }));
}

const explainers = {
  // the figure, its range and its change stand in the head and in the folded bar: not said again here
  dps(doc) {
    return {
      title: t('desk.i.made'),
      body: [
        h('ul', { class: 'terms' }, doc.damage.groups.map((g) => line(g.label, fmt.dps(g.value), 'group:' + g.key))),
        doc.damage.chain.length ? h('p', null, link('chain:' + (doc.damage.chain.length - 1), t('desk.i.hand'))) : null,
        doc.damage.drivers.length ? h4(t('desk.i.range')) : null,
        doc.damage.drivers.length ? h('ul', { class: 'terms' }, doc.damage.drivers.map((d) => line(d.label, t('desk.range', { lo: fmt.dps(d.lo), hi: fmt.dps(d.hi) })))) : null],
    };
  },
};

// {title, node}: the panel for a target. An explanation that no longer exists (the row left) falls back to the DPS.
let termsOf = null;     // terms.js: the names of the numbers of the hand calculation, loaded when a step is first shown
/** The other explanations (explain.js), for the reader who asks one. */
export const loadMore = () => import('./explain.js').then((m) => { Object.assign(explainers, m.explainers); });

export function explain(doc, target, { pinned = null, label = '', canBack = false, again = null } = {}) {
  if (again && !explainers.stat && target !== START) loadMore().then(again);
  if (!termsOf && again && target.startsWith('chain:')) import('./terms.js').then((m) => { termsOf = m.termsOf; again(); });
  if (!doc) return { title: '', node: h('p', { class: 'i-note' }, t('desk.i.empty')) };
  const p = pinned && pinned !== doc ? { ...pinned, label } : null;
  const { kind, id } = parseTarget(target);
  const view = (explainers[kind] && explainers[kind](doc, id, p, termsOf)) || explainers.dps(doc, '', p);
  return {
    title: view.title,
    node: h('div', { class: 'i-body' },
      h('div', { class: 'i-h' }, canBack ? h('button', { type: 'button', class: 'key', 'data-act': 'back', 'data-k': 'back' }, t('desk.back')) : null, h('h2', { tabindex: '-1' }, view.title)),
      view.body),
  };
}

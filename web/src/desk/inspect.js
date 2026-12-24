// "How it is made": the right column explains the figure last touched. A target is a short text,
// 'dps', 'figure:<key>', 'row:<id>', 'group:<key>', 'chain:<i>', 'stat:<key>' or 'defence:<key>'. Every term of an
// explanation is itself a link; the history keeps the way back. Pure.
import { t } from '../i18n.js';
import { h, ev, link, mark, slotLabel, stateWord, table } from './ui.js';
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

export const GROUP_KINDS = { auto: ['weapon', 'doublestrike'], sneak: ['sneak'], imbue: ['imbue'], procs: ['proc'], abilities: ['ability', 'buff', 'displaced'], spells: ['spell'], area: ['area'] };
// Which group a row belongs to (the document gives rows and groups, not the tie between them).
export function groupOfRow(row) {
  return Object.keys(GROUP_KINDS).find((g) => GROUP_KINDS[g].includes(row.kind)) || 'area';
}
export const rowName = (row) => (row.kind === 'displaced' ? t('desk.row.displaced') : row.name
  .replace(' (Melee and Ranged Power)', '').replace(/^Tree proc: /, '').replace(/^(Frenzied Berserker|Ravager|Legendary Dreadnought|Human|Imbue): /, '')
  .replace(': the boost it gives', ', ' + t('desk.row.boost')));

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

const term = (doc, key) => {
  const s = doc.stats[key];
  return h('li', { class: 'term' }, link('stat:' + key, [h('span', null, s.label), h('b', null, fmt.value(s.value, s.unit))], 'termb'));
};
const big = (text, letter) => h('p', { class: 'i-v' }, h('b', null, text), ' ', ev(letter));
const para = (text) => (text ? h('p', { class: 'i-note' }, text) : null);
const h4 = (text) => h('h3', null, text);
const line = (label, val, target) => h('li', { class: 'term' }, target ? link(target, [h('span', null, label), h('b', null, val)], 'termb') : h('span', { class: 'termb' }, h('span', null, label), h('b', null, val)));

function change(doc, pinned, pick, opts) {
  const old = pinned && pick(pinned), now = pick(doc);
  if (old === null || old === undefined || now === null || now === undefined) return null;
  const c = fmt.change(now, old, opts);
  return c.dir === 'same' ? null : h('p', { class: 'i-d ' + c.dir }, t('desk.since', { change: c.text, label: pinned.label }));
}

// The ledger of one statistic, the same in the inspector and in the Stats tab: what is counted, what is beaten (struck,
// with what beats it), what is inactive (with what is missing), then the steps the fight or a rule adds.
// A penalty of negative levels names no source in the sheet: the worn items whose own line says it are named.
const fromWorn = (r, worn) => {
  const names = r.source === 'Negative levels' ? worn.filter((s) => s.item && (s.lines || []).some((l) => /negative level/i.test(l.text))).map((s) => s.item) : [];
  return names.length ? r.source + ' (' + names.join(', ') + ')' : r.source;
};

export function ledger(s, worn = []) {
  const by = (state) => s.rows.filter((r) => r.state === state);
  const row = (r) => ({
    cls: r.state,
    head: 2,
    cells: [
      [mark(r.state), h('span', { class: 'vh' }, stateWord(r.state))],
      r.state === 'counted' ? fmt.signed(r.points, 2) : h('s', null, fmt.signed(r.amount, 2)),
      [fromWorn(r, worn) + (r.stacks > 1 ? ' ×' + r.stacks : ''),
        h('small', null, [r.type.toLowerCase() === r.kind ? '' : r.type, r.state === 'counted' ? (r.slot ? slotLabel(r.slot) : r.kind)
          : r.state === 'beaten' ? t('desk.beaten.by', { by: r.by }) : t('desk.inactive.why', { why: r.why })].filter(Boolean).join(', '))],
    ],
  });
  const steps = (s.steps || []).map((x) => ({ cls: 'counted', head: 2, cells: [mark('counted'), fmt.signed(x.value, 2), [x.label, h('small', null, t('desk.i.step'))]] }));
  const rows = [...by('counted').map(row), ...by('beaten').map(row), ...by('inactive').map(row), ...steps];
  return [para(t('desk.i.ledger', { counted: by('counted').length, beaten: by('beaten').length, inactive: by('inactive').length })),
    rows.length ? table({ cls: 'ledger', caption: s.label, columns: [{ label: t('desk.col.state'), sr: true }, { label: t('desk.col.points'), num: true }, { label: t('desk.col.source') }], rows }) : para(t('desk.i.nosource'))];
}

const explainers = {
  dps(doc, _id, pinned) {
    const total = doc.damage.total;
    return {
      title: t('desk.dps'),
      body: [big(fmt.dps(total.value), total.evidence), para(fmt.range(total.lo, total.hi)),
        change(doc, pinned, (d) => d.damage.total.value, { kind: 'dps' }),
        h4(t('desk.i.made')),
        h('ul', { class: 'terms' }, doc.damage.groups.map((g) => line(g.label, fmt.dps(g.value), 'group:' + g.key))),
        doc.damage.chain.length ? h('p', null, link('chain:' + (doc.damage.chain.length - 1), t('desk.i.hand'))) : null,
        doc.damage.drivers.length ? h4(t('desk.i.range')) : null,
        doc.damage.drivers.length ? h('ul', { class: 'terms' }, doc.damage.drivers.map((d) => line(d.label, t('desk.range', { lo: fmt.dps(d.lo), hi: fmt.dps(d.hi) })))) : null,
        para(t('desk.i.log'))],
    };
  },
  group(doc, id, pinned) {
    const g = doc.damage.groups.find((x) => x.key === id);
    if (!g) return null;
    const rows = doc.damage.rows.filter((r) => groupOfRow(r) === id);
    return {
      title: g.label,
      body: [big(fmt.dps(g.value), ''), para(t('desk.i.share', { share: fmt.share(g.value, doc.damage.total.value) })),
        change(doc, pinned, (d) => (d.damage.groups.find((x) => x.key === id) || {}).value, {}),
        h('ul', { class: 'terms' }, rows.map((r) => line(rowName(r), fmt.dps(r.value), 'row:' + r.id)))],
    };
  },
  row(doc, id, pinned) {
    const r = doc.damage.rows.find((x) => x.id === id);
    if (!r) return null;
    const from = r.note && r.note.startsWith('From ') ? r.note.slice(5) : '';
    const slot = from && doc.gear.slots.find((s) => s.item === from);
    const facts = [
      r.per_min !== null ? line(t('desk.col.permin'), fmt.short(r.per_min, 1)) : null,
      r.per_use !== null ? line(t('desk.col.peruse'), fmt.num(r.per_use)) : null,
      r.crit_chance !== null ? line(t('desk.i.crit_chance'), fmt.short(r.crit_chance * 100, 1) + ' %') : null,
      r.crit_mult !== null ? line(t('desk.i.crit_mult'), 'x' + fmt.short(r.crit_mult)) : null,
      r.cooldown_s !== null ? line(t('desk.i.cooldown'), t('desk.seconds', { n: fmt.short(r.cooldown_s, 1) })) : null,
    ].filter(Boolean);
    return {
      title: rowName(r),
      body: [big(fmt.dps(r.value), r.evidence), para(t('desk.i.share', { share: fmt.share(r.value, doc.damage.total.value) })),
        change(doc, pinned, (d) => (d.damage.rows.find((x) => x.name === r.name) || {}).value, {}),
        para(r.note && !from ? r.note : ''),
        r.kind === 'displaced' ? para(t('desk.i.displaced')) : null,
        slot ? h('p', null, t('desk.i.from') + ' ', h('button', { type: 'button', class: 'link', 'data-open': slot.slot, 'data-k': 'o:' + slot.slot }, from)) : null,
        r.factors.length ? h4(t('desk.i.factors')) : null,
        r.factors.length ? h('ul', { class: 'terms' }, r.factors.map((f) => line(f.label, (f.text || fmt.short(f.value, 3)) + (f.evidence ? ', ' + fmt.evidence(f.evidence) : '')))) : null,
        facts.length ? h('ul', { class: 'terms' }, facts) : null,
        r.kind === 'weapon' && doc.damage.chain.length ? h('p', null, link('chain:0', t('desk.i.hand'))) : null,
        h('p', null, link('group:' + groupOfRow(r), t('desk.i.group')))],
    };
  },
  chain(doc, id) {
    const i = Number(id), c = doc.damage.chain[i];
    if (!c) return null;
    const keys = (c.stats || []).filter((k) => doc.stats[k]);
    const prev = doc.damage.chain[i - 1], next = doc.damage.chain[i + 1];
    return {
      title: c.label,
      body: [big(fmt.short(c.value, c.value < 1000 ? 1 : 0), c.evidence), h('p', { class: 'i-f' }, c.text),
        termsOf ? [h4(t('desk.tm.title')), h('dl', { class: 'sg-n' }, termsOf(doc, i).map((x) => h('div', null, h('dt', null, x.n), h('dd', null, x.name))))] : null,
        keys.length ? h4(t('desk.i.terms')) : null,
        keys.length ? h('ul', { class: 'terms' }, keys.map((k) => term(doc, k))) : null,
        h('p', { class: 'i-steps' }, prev ? link('chain:' + (i - 1), t('desk.i.before', { label: prev.label })) : null, next ? link('chain:' + (i + 1), t('desk.i.after', { label: next.label })) : null)],
    };
  },
  stat(doc, id, pinned) {
    const s = doc.stats[id];
    if (!s) return null;
    return {
      title: s.label,
      body: [big(fmt.value(s.value, s.unit), s.evidence),
        change(doc, pinned, (d) => d.stats[id] && d.stats[id].value, { unit: s.unit }),
        ledger(s, doc.gear.slots),
        h('p', null, h('button', { type: 'button', class: 'link', 'data-stat': id, 'data-k': 's:' + id }, t('desk.i.instats')))],
    };
  },
  defence(doc, id, pinned) {
    const r = doc.defence.rows.find((x) => x.key === id);
    if (!r) return null;
    const keys = { 'Hit Points': 'hp', 'Armor Class': 'ac', PRR: 'prr', MRR: 'mrr', 'Dodge %': 'dodge', 'Concealment %': 'concealment', 'Fortification %': 'fortification' };
    const parts = r.parts.length ? r.parts : (doc.defence.rows.find((x) => x.parts.length) || { parts: [] }).parts;
    return {
      title: t('desk.ehp.' + r.key, { skull: doc.defence.skull }),
      body: [big(fmt.num(r.ehp), r.evidence),
        change(doc, pinned, (d) => (d.defence.rows.find((x) => x.key === id) || {}).ehp, {}),
        para(doc.defence.note),
        parts.length ? h4(t('desk.i.terms')) : null,
        parts.length ? h('ul', { class: 'terms' }, parts.map((p) => {
          const pct = p.label.endsWith('%');
          return line(p.label.replace(' %', ''), fmt.short(p.value) + (pct ? ' %' : ''), keys[p.label] && doc.stats[keys[p.label]] ? 'stat:' + keys[p.label] : null);
        })) : null],
    };
  },
  figure(doc, id, pinned) {
    const f = doc.figures.find((x) => x.key === id);
    if (!f) return null;
    return { title: f.label, body: [big(fmt.value(f.value, f.unit), f.evidence), change(doc, pinned, (d) => (d.figures.find((x) => x.key === id) || {}).value, { unit: f.unit }), para(t('desk.i.nodetail'))] };
  },
};

// {title, node}: the panel for a target. An explanation that no longer exists (the row left) falls back to the DPS.
let termsOf = null;     // terms.js: the names of the numbers of the hand calculation, loaded when a step is first shown

export function explain(doc, target, { pinned = null, label = '', canBack = false, again = null } = {}) {
  if (!termsOf && again && target.startsWith('chain:')) import('./terms.js').then((m) => { termsOf = m.termsOf; again(); });
  if (!doc) return { title: '', node: h('p', { class: 'i-note' }, t('desk.i.empty')) };
  const p = pinned && pinned !== doc ? { ...pinned, label } : null;
  const { kind, id } = parseTarget(target);
  const view = (explainers[kind] && explainers[kind](doc, id, p)) || explainers.dps(doc, '', p);
  return {
    title: view.title,
    node: h('div', { class: 'i-body' },
      h('div', { class: 'i-h' }, canBack ? h('button', { type: 'button', class: 'key', 'data-act': 'back', 'data-k': 'back' }, t('desk.back')) : null, h('h2', { tabindex: '-1' }, view.title)),
      view.body),
  };
}

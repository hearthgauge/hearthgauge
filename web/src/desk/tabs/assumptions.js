// The Assumptions tab: the conditions of the fight as controls that change the working version at once, the
// parameters of the model (those that move this build's figure first), then what is not counted on this build.
// The controls use the data attributes the page already listens to (data-cond, data-toggle).
import { t } from '../../i18n.js';
import { registerTab } from '../registry.js';
import { h, ev, slotLabel } from '../ui.js';
import { fullConditions, DEFAULT_CONDITIONS } from '../address.js';
import * as fmt from '../format.js';

// Which parameter a line of damage.drivers is about. The words are those of service/bench/texts.py DRIVERS.
export const DRIVER_OF = {
  'Attack rate of ranged weapons': ['bow_81_4_factor', 'thrower_81_4_factor', 'repeater_apm'],
  'How Doublestrike above 100 counts': ['ds_model'],
  'Whether special attacks get Doubleshot': ['ranged_special_doubleshot'],
  'Imbue extra damage on a critical hit': ['imbue_crits'],
  'Shots of Dual Shooter': ['dual_shooter_shots'],
  'Whether spell crits pay Fortification': ['crit_applies_to_fort'],
  'How spell critical damage stacks': ['spell_crit_form'],
  'How spell critical damage stacks (wiki reading)': ['spell_crit_form'],
  'How spell critical damage stacks (second reading)': ['spell_crit_form'],
  'Longer spell cast time': ['cast_s'],
  'Shorter spell cast time': ['cast_s'],
  'Less time spent casting': ['cast_uptime'],
  'Short fight': ['fight_s'],
  'Long fight': ['fight_s'],
  'Spell point regeneration': ['sp_regen_sustained_per_s'],
  'Target Fortification': ['fortification'],
  'Target helpless part of the time': ['helpless'],
};

// {moving: Map key -> {lo, hi}, other: [{label, lo, hi}]}: the drivers that move this figure, joined by parameter.
export function movers(doc) {
  const total = doc.damage.total.value;
  const keys = new Set([...doc.assumptions.map((a) => a.key), 'fortification', 'helpless']);
  const moving = new Map(), other = [];
  for (const d of doc.damage.drivers) {
    if (![d.lo, d.hi].some((v) => Math.abs(v - total) > total * 0.001)) continue;
    const key = (DRIVER_OF[d.label] || []).find((k) => keys.has(k));
    if (!key) { other.push(d); continue; }
    const at = moving.get(key);
    moving.set(key, { lo: at ? Math.min(at.lo, d.lo) : d.lo, hi: at ? Math.max(at.hi, d.hi) : d.hi });
  }
  return { moving, other };
}

const moves = (m) => h('p', { class: 'as-moves' }, t('desk.as.moves', { lo: fmt.dps(m.lo), hi: fmt.dps(m.hi) }));

const FORT = [0, 25, 50, 75, 100, 125, 150, 175, 200, 250, 300];
const HELPLESS = [0, 0.1, 0.25, 0.5, 0.75, 1];
const SKULLS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10];
const TARGETS = [1, 2, 3, 5, 8, 12];
const FIGHTS = [20, 60, 180, 600];
const withCurrent = (list, v) => (v === null || list.includes(v) ? list : [...list, v].sort((a, b) => a - b));

function field(name, label, current, options, { own = false, note = '', m = null, changed = false } = {}) {
  return h('div', { class: 'as-f' + (changed ? ' changed' : '') },
    h('label', null, h('span', null, label, changed ? h('em', null, t('desk.as.changed')) : null),
      h('select', { ...(own ? { 'data-asm': name } : { 'data-cond': name }), 'data-k': 'as:c:' + name },
        options.map(([v, text]) => h('option', { value: v, selected: String(v) === String(current ?? '') }, text)))),
    note ? h('p', { class: 'as-note' }, note) : null,
    m ? moves(m) : null);
}

// The stances and boosts that are on, changed or move the figure come first; the others are folded.
export function togglesView(rows, c) {
  if (!rows.length) return null;
  const groupName = (g) => { const k = 'desk.cond.group.' + g; const s = t(k); return s === k ? g : s; };
  const isOn = (x) => c.toggles[x.name] ?? x.on;
  const first = rows.filter((x) => isOn(x) || x.gain || x.name in c.toggles);
  const rest = rows.filter((x) => !first.includes(x));
  const fields = (list) => {
    const groups = {};
    for (const x of list) (groups[x.group] = groups[x.group] || []).push(x);
    return h('div', { class: 'as-toggles' }, Object.entries(groups).map(([name, mine]) => h('fieldset', null, h('legend', null, groupName(name)),
      mine.map((x) => h('label', { class: 'tog' }, h('input', { type: 'checkbox', 'data-toggle': x.name, 'data-k': 'as:t:' + x.name, checked: isOn(x) }),
        h('span', null, x.label || x.name), x.gain ? h('em', null, t(isOn(x) ? 'desk.cond.gain' : 'desk.cond.gain.off', { n: fmt.signed(x.gain * 100, 1) })) : null)))));
  };
  return [h('h4', null, t('desk.as.toggles')),
    first.length ? fields(first) : h('p', { class: 'hint' }, t('desk.as.toggles.none')),
    rest.length ? h('details', { class: 'as-rest' }, h('summary', { 'data-k': 'as:rest' }, t('desk.as.toggles.rest', { n: rest.length })), fields(rest)) : null];
}

export function conditionsView(doc, work) {
  const c = fullConditions(work.conditions);
  const changed = (k) => k in work.conditions;
  const target = doc.conditions.targets.find((x) => x.key === c.target);
  const { moving } = movers(doc);
  return h('section', { class: 'as-cond', 'aria-label': t('desk.as.cond') },
    h('h3', null, t('desk.as.cond')),
    h('p', { class: 'hint' }, t('desk.as.cond.hint')),
    h('div', { class: 'as-fields' },
      field('target', t('desk.cond.target'), c.target, doc.conditions.targets.map((x) => [x.key, x.label]), { note: target ? target.note : '', changed: changed('target') }),
      field('skull', t('desk.cond.skull'), c.skull, SKULLS.map((n) => [n, n ? t('desk.skull.n', { n }) : t('desk.skull.none')]), { changed: changed('skull') }),
      field('targets', t('desk.cond.targets'), c.targets, withCurrent(TARGETS, c.targets).map((n) => [n, n]), { changed: changed('targets') }),
      field('fortification', t('desk.as.fort'), c.fortification, [['', t('desk.as.fort.own')], ...withCurrent(FORT, c.fortification).map((n) => [n, n])],
        { own: true, m: moving.get('fortification'), changed: changed('fortification') }),
      field('fight_s', t('desk.cond.fight'), c.fight_s, withCurrent(FIGHTS, c.fight_s).map((n) => [n, t('desk.seconds', { n })]), { changed: changed('fight_s') }),
      field('helpless', t('desk.as.helpless'), c.helpless,
        [['', t('desk.as.helpless.own')], ...withCurrent(HELPLESS, c.helpless).map((n) => [n, fmt.num(n * 100) + ' %'])],
        { own: true, note: t('desk.as.helpless.note'), m: moving.get('helpless'), changed: changed('helpless') })),
    togglesView(doc.conditions.toggles, c),
    h('button', { type: 'button', class: 'key', 'data-asm-reset': '', 'data-k': 'as:reset', disabled: !Object.keys(work.conditions).length }, t('desk.as.reset')));
}

export const LEVELS = ['E', 'M', 'C', 'D'];
export function wordsView() {
  return h('dl', { class: 'as-words' }, LEVELS.map((l) => h('div', null, h('dt', null, ev(l)), h('dd', null, t('desk.as.word.' + l)))));
}

// two parameters that are shares of one, and a range that reads as a riddle
const SHARES = ['hit_chance', 'sneak_frac', 'p_confirm', 'cast_uptime'];
const shown = (a, v) => (SHARES.includes(a.key) && /^[01](\.\d+)?$/.test(v) ? fmt.short(v * 100, 1) + ' %' : v);
const item = (a, m) => h('li', { class: 'as-a' },
  h('p', { class: 'as-h' }, h('b', null, a.label), h('span', { class: 'as-v' }, shown(a, a.value)), ' ', ev(a.evidence)),
  a.range ? h('p', { class: 'as-range' }, a.range === 'no or yes' ? t('desk.as.either') : t('desk.as.range', { range: a.range })) : null,
  h('p', { class: 'as-note' }, a.note),
  m ? moves(m) : null);

const GROUPS = ['fight', 'attacks', 'abilities', 'area', 'spells'];
// The two conditions whose range moves the figure are listed with the parameters, with a way to their control.
const controlItem = (x, m) => h('li', { class: 'as-a' },
  h('p', { class: 'as-h' }, h('b', null, x.label), h('span', { class: 'as-v' }, x.value), ' ', ev(x.evidence)),
  h('p', { class: 'as-note' }, x.note),
  moves(m),
  h('button', { type: 'button', class: 'link', 'data-asm-go': x.key, 'data-k': 'as:go:' + x.key }, t('desk.as.go')));

export function assumptionsView(doc, work = { conditions: {} }) {
  const { moving, other } = movers(doc);
  const c = fullConditions(work.conditions);
  const own = [
    { key: 'helpless', label: t('desk.as.helpless'), value: c.helpless === null ? t('desk.as.helpless.own') : fmt.num(c.helpless * 100) + ' %', note: t('desk.as.helpless.note') },
    { key: 'fortification', label: t('desk.as.fort'), value: c.fortification === null ? t('desk.as.fort.own') : String(c.fortification), note: t('desk.as.fort.note') },
  ].map((x) => ({ ...x, evidence: doc.damage.total.evidence, control: true }));
  const groupName = (g) => { const k = 'desk.as.group.' + g; const s = t(k); return s === k ? g : s; };
  const width = (m) => m.hi - m.lo;
  const first = [...doc.assumptions, ...own.filter((x) => !doc.assumptions.some((a) => a.key === x.key))]
    .filter((a) => moving.has(a.key)).sort((a, b) => width(moving.get(b.key)) - width(moving.get(a.key)));
  const rest = doc.assumptions.filter((a) => !moving.has(a.key));
  const groups = [...GROUPS, ...new Set(rest.map((a) => a.group).filter((g) => !GROUPS.includes(g)))];
  return h('section', { class: 'as-model' },
    h('h3', null, t('desk.as.model')),
    h('h4', null, t('desk.as.first')),
    first.length ? h('ul', { class: 'as-list' }, first.map((a) => (a.control ? controlItem : item)(a, moving.get(a.key))))
      : other.length ? null : h('p', { class: 'hint' }, t('desk.as.first.none')),
    other.length ? [h('p', { class: 'as-sub' }, t('desk.as.other')), h('ul', { class: 'as-other' }, other.map((d) => h('li', null, h('span', null, d.label), h('b', null, t('desk.range', { lo: fmt.dps(d.lo), hi: fmt.dps(d.hi) })))))] : null,
    groups.map((g) => {
      const mine = rest.filter((a) => a.group === g);
      return mine.length ? [h('h4', null, groupName(g)), h('ul', { class: 'as-list' }, mine.map((a) => item(a, null)))] : null;
    }));
}

const PLACES = ['ability', 'enhancement', 'feat', 'spells', 'conditions'];
// What the damage figure leaves out, by where it comes from: worn items first, then the rest.
export function notCounted(doc) {
  const slots = new Map(doc.gear.slots.filter((s) => s.item).map((s) => [s.item, s.slot]));
  const by = new Map();
  for (const n of doc.damage.not_counted) {
    if (!by.has(n.where)) by.set(n.where, []);
    by.get(n.where).push(n);
  }
  const place = ([where]) => (slots.has(where) ? 0 : PLACES.indexOf(where) + 1 || PLACES.length + 1);
  return [...by].sort((a, b) => place(a) - place(b)).map(([where, list]) => ({
    where, slot: slots.get(where) || '',
    // an item or an enhancement comes as its name; a lowercase word the page does not know is a kind of source
    label: PLACES.includes(where) ? t('desk.as.place.' + where) : /^[a-z]+$/.test(where) ? where[0].toUpperCase() + where.slice(1) + 's' : where || t('desk.as.place.other'),
    list, reason: list.every((n) => n.reason === list[0].reason) ? list[0].reason : '',
  }));
}

export function notCountedView(doc) {
  const groups = notCounted(doc);
  const lines = doc.gear.slots.map((s) => ({ s, list: s.lines.filter((l) => l.state === 'not_counted') })).filter((x) => x.list.length);
  const total = lines.reduce((n, x) => n + x.list.length, 0);
  return h('section', { class: 'as-nc' },
    h('h3', null, t('desk.as.nc', { n: doc.damage.not_counted.length })),
    h('p', { class: 'hint' }, t('desk.as.nc.hint')),
    groups.length ? h('div', { class: 'as-places' }, groups.map((g) => h('div', { class: 'as-place' },
      h('h4', null, g.label, g.slot ? [' ', h('button', { type: 'button', class: 'link', 'data-open': g.slot, 'data-k': 'as:o:' + g.slot }, slotLabel(g.slot))] : null),
      g.reason ? h('p', { class: 'as-note' }, g.reason) : null,
      h('ul', null, g.list.map((n) => h('li', null, n.name, g.reason ? null : h('small', null, n.reason))))))) : h('p', { class: 'hint' }, t('desk.as.nc.none')),
    total ? h('details', { class: 'as-lines' }, h('summary', { 'data-k': 'as:lines' }, t('desk.as.lines', { n: total })),
      h('p', { class: 'hint' }, t('desk.as.lines.hint')),
      h('div', { class: 'as-places' }, lines.map((x) => h('div', { class: 'as-place' },
        h('h4', null, x.s.item, ' ', h('button', { type: 'button', class: 'link', 'data-open': x.s.slot, 'data-k': 'as:l:' + x.s.slot }, slotLabel(x.s.slot))),
        h('ul', null, x.list.map((l) => h('li', null, l.text))))))) : null);
}

export function view(doc, work) {
  return h('div', { class: 'as' }, wordsView(), conditionsView(doc, work), assumptionsView(doc, work), notCountedView(doc));
}

function styles() {
  if (typeof document === 'undefined' || document.querySelector('link[data-why]')) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = new URL('../why.css', import.meta.url).href; link.dataset.why = '';
  document.head.append(link);
}

export const statusText = (store) => (store.error ? t('desk.as.failed') : store.status === 'idle' ? '' : t('desk.computing'));

registerTab({
  key: 'assumptions', label: 'desk.tab.assumptions',
  mount(node, ctx) {
    styles();
    this.node = node; this.ctx = ctx;
    // the status stays in view while the reader is far down the controls; it is built once, so it is announced
    this.status = document.createElement('p');
    this.status.className = 'as-status';
    this.status.setAttribute('role', 'status');
    this.body = document.createElement('div');
    node.append(this.status, this.body);
    node.addEventListener('change', (e) => {
      const name = e.target.dataset.asm;
      if (name) this.ctx.store.setConditions({ [name]: e.target.value === '' ? null : Number(e.target.value) });
    });
    node.addEventListener('click', (e) => {
      const go = e.target.closest('[data-asm-go]');
      if (go) {
        const box = this.body.querySelector(`[data-k="as:c:${go.dataset.asmGo}"]`);
        if (box) { box.scrollIntoView({ block: 'center' }); box.focus({ preventScroll: true }); }
      }
      if (e.target.closest('[data-asm-reset]')) {
        this.body.querySelector('[data-k="as:c:target"]')?.focus({ preventScroll: true });    // the button goes disabled
        this.ctx.store.setConditions({ ...DEFAULT_CONDITIONS, toggles: {} });
      }
    });
    this.update(ctx);
  },
  update(ctx) {
    this.ctx = ctx;
    if (!ctx.doc) return;
    const open = [...this.body.querySelectorAll('details[open]')].map((d) => d.className);
    ctx.render(this.body, view(ctx.doc, ctx.store.work));
    for (const name of open) { const d = this.body.querySelector('details.' + name); if (d) d.open = true; }
    const text = statusText(ctx.store);
    if (this.status.textContent !== text) this.status.textContent = text;
    this.status.classList.toggle('failed', !!ctx.store.error);
  },
});

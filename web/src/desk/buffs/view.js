// The content of the buffs dialog, as plain nodes. chosen: {buffs, debuffs, guild_level, foe, bonus} with what is not
// sent yet; doc: the last state document, which says what each choice does.
import { t } from '../../i18n.js';
import { h, ev, mark, slotLabel, stateWord } from '../ui.js';
import { BONUS_LIMIT, GROUPS, MAX_BONUS, MAX_BUFFS, PRESETS, USUAL, matches, presetOf } from './model.js';

const notesFor = (doc, codes) => {
  const c = doc.conditions;
  return (c.note_codes || []).flatMap((code, i) => (codes.includes(code) && c.notes[i] ? [h('p', { class: 'bf-note' }, c.notes[i])] : []));
};
const fold = (key, open, summary, ...body) => h('details', { class: 'bf-fold', 'data-fold': key, open: open.has(key) },
  h('summary', { 'data-k': 'bf:f:' + key }, summary), body);

export function presetsView(chosen) {
  const at = presetOf(chosen.buffs, chosen.debuffs);
  return [
    h('div', { class: 'bf-presets', role: 'group', 'aria-label': t('desk.bf.presets') }, PRESETS.map((p) =>
      h('button', { type: 'button', class: 'key', 'data-preset': p.key, 'data-k': 'bf:p:' + p.key, 'aria-pressed': at === p.key ? 'true' : 'false' }, t('desk.bf.preset.' + p.key)))),
    h('p', { class: 'hint' }, t('desk.bf.presets.hint')),
  ];
}

// Said under a field whose number was brought back inside its limits. said: {key, max} or {key, min}.
const atLimit = (said, key) => (said && said.key === key ? h('small', { class: 'bf-limit', role: 'status' },
  said.max !== undefined ? t('desk.bf.atmost', { n: said.max }) : t('desk.bf.atleast', { n: said.min })) : null);

// What a buff does once on: each line with what became of it. labels: name of a buff -> what the list calls it.
function lines(list, labels) {
  return h('ul', { class: 'bf-lines' }, list.map((l) => h('li', { class: 'l-' + l.state }, mark(l.state), h('span', null, l.text, ' ',
    h('em', null, l.state === 'beaten' && l.by ? t('desk.bf.beaten', { by: labels.get(l.by) || l.by }) : stateWord(l.state))))));
}

function buffRow(b, on, full, labels) {
  const priced = on && b.on;                       // the document may still be the one before the choice
  return h('li', { class: 'bf-buff' + (on ? ' on' : '') },
    h('label', { class: 'tog' }, h('input', { type: 'checkbox', 'data-buff': b.name, 'data-k': 'bf:b:' + b.name, checked: on, disabled: !on && full }),
      h('span', null, b.label || b.name)),
    priced && b.lines && b.lines.length ? lines(b.lines, labels) : b.gives.length ? h('p', { class: 'bf-gives' }, b.gives.join('; ')) : null,
    b.already ? h('p', { class: 'bf-note' }, t('desk.bf.already')) : null,
    priced && b.changes === false && !b.already ? h('p', { class: 'bf-note' }, b.note || t('desk.bf.nothing')) : null);
}

export function buffsView(doc, chosen, query, open) {
  const all = doc.conditions.buffs || [];
  const on = new Set(chosen.buffs), full = on.size >= MAX_BUFFS;
  const labels = new Map(all.map((b) => [b.name, b.label || b.name]));
  const rows = (list) => h('ul', { class: 'bf-list' }, list.map((b) => buffRow(b, on.has(b.name), full, labels)));
  const usual = USUAL.map((n) => all.find((b) => b.name === n)).filter(Boolean);
  const rest = all.filter((b) => !USUAL.includes(b.name));
  const count = t(on.size === 1 ? 'desk.bf.on.one' : 'desk.bf.on', { n: on.size });
  const head = [h('p', { class: 'bf-count', role: 'status' }, count), full ? h('p', { class: 'bf-note' }, t('desk.bf.full', { n: MAX_BUFFS })) : null];
  if (query.trim()) {
    const found = [...usual, ...GROUPS.flatMap((g) => rest.filter((b) => b.group === g))].filter((b) => matches(b, query));
    return [head, found.length ? rows(found) : h('p', { class: 'hint' }, t('desk.bf.none'))];
  }
  return [head,
    h('h4', null, t('desk.bf.usual')), rows(usual),
    GROUPS.map((g) => {
      const list = rest.filter((b) => b.group === g);
      if (!list.length) return null;
      const n = list.filter((b) => on.has(b.name)).length;
      const title = t('desk.bf.group.' + g) + ' (' + list.length + (n ? ', ' + t('desk.bf.group.on', { n }) : '') + ')';
      return fold('g:' + g, open, title, open.has('g:' + g) ? rows(list) : null);
    }),
  ];
}

export function debuffsView(doc, chosen) {
  const list = doc.conditions.debuffs || [];
  return [
    h('ul', { class: 'bf-list' }, list.map((d) => h('li', { class: 'bf-buff' },
      h('label', { class: 'tog' }, h('input', { type: 'checkbox', 'data-debuff': d.key, 'data-k': 'bf:d:' + d.key, checked: chosen.debuffs.includes(d.key) }), h('span', null, d.label)),
      h('p', { class: 'bf-gives' }, d.note, ' ', ev(d.evidence))))),
    notesFor(doc, ['debuff_no_effect']),
  ];
}

export function guildView(doc, chosen, open, said = null) {
  const guild = doc.conditions.guild;
  if (!guild) return null;
  const mine = chosen.guild_level !== null && chosen.guild_level !== undefined;
  const priced = !mine || chosen.guild_level === guild.level;
  return [
    h('div', { class: 'bf-row' },
      h('label', { class: 'cond-f' }, h('span', null, t('desk.bf.guild.level')),
        h('input', { type: 'number', min: 0, max: 200, step: 1, inputmode: 'numeric', 'data-guild': '1', 'data-k': 'bf:guild', value: mine ? chosen.guild_level : guild.level }), atLimit(said, 'bf:guild')),
      mine ? h('button', { type: 'button', class: 'key', 'data-act': 'guild-off', 'data-k': 'bf:guild-off' }, t('desk.bf.guild.back')) : null),
    h('p', { class: 'hint' }, t('desk.bf.guild.' + (mine ? 'you' : guild.from))),
    priced && guild.gives.length ? fold('guild', open, t('desk.bf.guild.gives', { n: guild.gives.length }), h('ul', { class: 'bf-gives' }, guild.gives.map((x) => h('li', null, x.replace(/^([+\-−]?[\d.,]+ ?%?) Guild /, '$1 '))))) : null,
  ];
}

// vulnerability travels as a share (0.2) and is typed as a percentage
export const FOE = [
  { key: 'ac', lo: 0, hi: 500, scale: 1 }, { key: 'prr', lo: -100, hi: 1000, scale: 1 },
  { key: 'mrr', lo: -100, hi: 1000, scale: 1 }, { key: 'vulnerability', lo: 0, hi: 20, scale: 100 },
];
export function foeView(doc, chosen, said = null) {
  return [
    h('p', { class: 'hint' }, t('desk.bf.foe.hint')),
    h('div', { class: 'bf-row' }, FOE.map((f) => {
      const v = chosen.foe[f.key];
      return h('label', { class: 'cond-f' }, h('span', null, t('desk.bf.foe.' + f.key)),
        h('input', { type: 'number', min: f.lo, max: f.hi, inputmode: 'decimal', 'data-foe': f.key, 'data-k': 'bf:foe:' + f.key, value: v === undefined || v === null ? '' : +(v * f.scale).toFixed(2) }), atLimit(said, 'bf:foe:' + f.key));
    })),
    notesFor(doc, FOE.map((f) => `foe_${f.key}_unused`)),
  ];
}

// The row of a stat that this bonus became, once priced.
function became(doc, row) {
  const stat = doc.stats && doc.stats[row.stat];
  const found = stat && (stat.rows || []).find((x) => x.source === 'Your own bonus' && x.type === row.type && x.amount === Number(row.amount));
  if (!found) return null;
  return h('p', { class: 'bf-lines l-' + found.state }, mark(found.state), h('em', null, found.state === 'beaten' && found.by ? t('desk.bf.beaten', { by: found.by }) : stateWord(found.state)));
}

export function bonusView(doc, drafts, said = null) {
  const c = doc.conditions;
  const pick = (i, name, label, value, options) => h('label', { class: 'cond-f' }, h('span', null, label),
    h('select', { 'data-bonus': name, 'data-i': i, 'data-k': `bf:x:${name}:${i}` }, options.map(([v, text]) => h('option', { value: v, selected: v === value }, text))));
  return [
    h('p', { class: 'hint' }, t('desk.bf.bonus.hint')),
    h('ul', { class: 'bf-list' }, drafts.map((r, i) => h('li', { class: 'bf-bonus' },
      pick(i, 'stat', t('desk.bf.bonus.stat'), r.stat, (c.bonus_stats || []).map((s) => [s.key, s.label])),
      pick(i, 'type', t('desk.bf.bonus.type'), r.type, (c.bonus_types || []).map((x) => [x, x])),
      h('label', { class: 'cond-f' }, h('span', null, t('desk.bf.bonus.amount')),
        h('input', { type: 'number', min: -BONUS_LIMIT, max: BONUS_LIMIT, inputmode: 'decimal', class: 'bf-amount', 'data-bonus': 'amount', 'data-i': i, 'data-k': 'bf:x:amount:' + i, value: r.amount }),
        atLimit(said, 'bf:x:amount:' + i)),
      h('button', { type: 'button', class: 'key', 'data-act': 'bonus-drop', 'data-i': i, 'data-k': 'bf:x:drop:' + i, 'aria-label': t('desk.bf.bonus.drop.n', { n: i + 1 }) }, t('desk.bf.bonus.drop')),
      became(doc, r)))),
    drafts.length < MAX_BONUS ? h('button', { type: 'button', class: 'key', 'data-act': 'bonus-add', 'data-k': 'bf:bonus-add' }, t('desk.bf.bonus.add')) : null,
    notesFor(doc, ['bonus_no_stat']),
  ];
}

// The tree is not said again when the name already opens with it ("Ravager: Hate" of "Ravager (Barbarian)").
function clickyFrom(c) {
  if (c.from === 'item' || c.from === 'augment') return [c.slot ? slotLabel(c.slot) : '', c.source].filter(Boolean).join(': ');
  if (c.from === 'feat') return t('desk.bf.click.feat');
  return c.name.startsWith(String(c.source).replace(/ \(.*\)$/, '') + ': ') ? '' : c.source;
}
function clickyHow(c) {
  const out = [];
  if (c.uses !== null && c.uses !== undefined) out.push(t(c.uses === 1 ? 'desk.bf.click.use' : 'desk.bf.click.uses', { n: c.uses }));
  if (c.recharge_per_day) out.push(t('desk.bf.click.recharge', { n: c.recharge_per_day }));
  if (c.cooldown_s) out.push(t('desk.bf.click.cooldown', { n: c.cooldown_s }));
  if (c.caster_level) out.push(t('desk.bf.click.cl', { n: c.caster_level }));
  if (c.spell_points) out.push(t('desk.bf.click.sp', { n: c.spell_points }));
  return out.join(' · ');
}
export function clickiesView(doc, open) {
  const list = doc.clickies || [];
  if (!list.length) return null;
  return fold('clickies', open, t('desk.bf.click.title', { n: list.length }),
    open.has('clickies') ? h('ul', { class: 'bf-list' }, list.map((c, i) => h('li', { class: 'bf-buff' },
      h('p', null, h('b', null, c.name), ' ', h('span', { class: 'bf-from' }, clickyFrom(c))),
      clickyHow(c) ? h('p', { class: 'bf-gives' }, clickyHow(c)) : c.gives ? null : h('p', { class: 'bf-gives' }, t('desk.bf.click.unlisted')),
      !c.gives ? null : c.gives.length <= 160 ? h('p', { class: 'bf-gives' }, c.gives) : fold('c:' + i, open, t('desk.bf.click.does'), h('p', { class: 'bf-gives' }, c.gives))))) : null);
}

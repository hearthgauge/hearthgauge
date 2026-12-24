// The Fight tab: the damage of the state played out over time, burst against a long fight, time to kill, abilities,
// on-hit effects, spells and what has no price (view "fight", docs/companion.md).
import { t } from '../../i18n.js';
import { registerTab } from '../registry.js';
import { h, ev, link } from '../ui.js';
import * as fmt from '../format.js';
import { ask, bar, drawing, fold, heavyTab, line, linear, loader, part, progress, rect, scroll, seconds, text, ticks, whisker, widthOf, wireSlow } from '../charts.js';

const col = (k, num) => h('th', { scope: 'col', class: num ? 'n' : false }, t(k));
const td = (v, cls = 'n') => h('td', { class: cls }, v);
// head: [[key, numeric]]; rows: arrays of cells, the first one the row's name.
function table(title, head, rows, { wrap = false } = {}) {
  return scroll(title, h('table', { class: 'hv-t' + (wrap ? ' wrap' : '') }, h('caption', { class: 'vh' }, title),
    h('thead', null, h('tr', null, head.map(([k, n]) => (k === '' ? h('th', { scope: 'col', class: 'barc' }, h('span', { class: 'vh' }, t('desk.col.bar'))) : col(k, n))))),
    h('tbody', null, rows.map((r) => h('tr', null, h('th', { scope: 'row' }, r[0]), r.slice(1))))));
}
const legend = (...items) => h('ul', { class: 'hv-legend' }, items.map(([icon, words]) => h('li', null, icon, words)));
const swatch = (cls) => h('svg', { width: 22, height: 10, viewBox: '0 0 22 10', 'aria-hidden': 'true', class: 'ch' },
  cls === 'ch-band' ? rect(0, 0, 22, 10, 'ch-band') : cls === 'ch-wh' ? whisker(2, 20, 5) : cls === 'dot' ? h('circle', { cx: 11, cy: 5, r: 4.5, class: 'mk mk-ok' }) : line(0, 5, 22, 5, cls));

// The frame of a drawing with a scale of damage (or spell points) up the side and seconds along the foot.
function frame(width, height, top, xMax, xStep) {
  const left = 52, right = 12, bottom = height - 26;
  const marks = ticks(top, 4), max = marks[marks.length - 1];
  const x = linear(0, xMax, left, width - right), y = linear(0, max, bottom, 10);
  const grid = marks.map((v) => [line(left, y(v), width - right, y(v), v ? 'ch-grid' : 'ch-axis'), text(left - 6, y(v) + 4, v >= 10000 ? fmt.short(v / 1000, 1) + 'k' : fmt.num(v), 'ch-tl', 'end')]);
  for (let s = 0; s <= xMax; s += xStep) grid.push(text(x(s), height - 8, s + ' s', 'ch-tl', s === xMax ? 'end' : 'middle'));
  return { x, y, grid, left, right: width - right, bottom };
}

export function timeDrawing(d, width) {
  const values = d.over_time.map((p) => p.dps);
  const f = frame(width, 210, Math.max(d.dps.hi, ...values), 180, width < 420 ? 60 : 30);
  const step = d.over_time.length > 1 ? d.over_time[1].t - d.over_time[0].t : 5;
  const path = d.over_time.map((p, i) => `${i ? 'L' : 'M'}${f.x(p.t - step).toFixed(1)} ${f.y(p.dps).toFixed(1)}L${f.x(p.t).toFixed(1)} ${f.y(p.dps).toFixed(1)}`).join('');
  return drawing(width, 210, t('ft.time_label', { min: fmt.dps(Math.min(...values)), max: fmt.dps(Math.max(...values)), dps: fmt.dps(d.dps.value), lo: fmt.dps(d.dps.lo), hi: fmt.dps(d.dps.hi) }),
    rect(f.left, f.y(d.dps.hi), f.right - f.left, f.y(d.dps.lo) - f.y(d.dps.hi), 'ch-band'),
    line(f.left, f.y(d.dps.hi), f.right, f.y(d.dps.hi), 'ch-band-edge'), line(f.left, f.y(d.dps.lo), f.right, f.y(d.dps.lo), 'ch-band-edge'),
    f.grid,
    line(f.x(60), 10, f.x(60), f.bottom, 'ch-grid'),
    h('path', { d: path, class: 'ch-line' }),
    line(f.left, f.y(d.dps.value), f.right, f.y(d.dps.value), 'ch-limit'));
}

export function burstDrawing(d, width) {
  const left = 52, right = 14, rowH = 30;
  const marks = ticks(Math.max(d.dps.value, ...d.burst.map((b) => b.p90)), width < 420 ? 4 : 5);
  const x = linear(0, marks[marks.length - 1], left, width - right);
  const height = d.burst.length * rowH + 30;
  return drawing(width, height, t('ft.burst_label'),
    marks.map((v) => [line(x(v), 4, x(v), height - 24, v ? 'ch-grid' : 'ch-axis'), text(x(v), height - 8, v >= 10000 ? fmt.short(v / 1000, 1) + 'k' : fmt.num(v), 'ch-tl', v === marks[0] ? 'start' : v === marks[marks.length - 1] ? 'end' : 'middle')]),
    line(x(d.dps.value), 2, x(d.dps.value), height - 24, 'ch-limit'),
    d.burst.map((b, i) => {
      const y = 8 + i * rowH + rowH / 2 - 4;
      return h('g', null, text(left - 8, y + 4, b.seconds + ' s', 'ch-lab', 'end'), whisker(x(b.p10), x(b.p90), y), h('circle', { cx: x(b.dps).toFixed(1), cy: y, r: 4.5, class: 'mk mk-ok' }));
    }));
}

function manaDrawing(m, width) {
  const f = frame(width, 160, m.pool, 180, width < 420 ? 60 : 30);
  const path = m.points.map((p, i) => `${i ? 'L' : 'M'}${f.x(p.t).toFixed(1)} ${f.y(p.sp).toFixed(1)}`).join('');
  return drawing(width, 160, t('ft.mana_label', { a: fmt.num(m.points[0] ? m.points[0].sp : m.pool), b: fmt.num(m.points.length ? m.points[m.points.length - 1].sp : 0) }),
    f.grid, h('path', { d: path, class: 'ch-line' }),
    m.runs_out_s === null ? null : [line(f.x(m.runs_out_s), 10, f.x(m.runs_out_s), f.bottom, 'ch-limit')]);
}

const named = (name, note) => [name, note ? h('small', null, note) : null];

// A row cannot be surer than the figure it is a share of.
const EVIDENCE = 'EMCD';
export const capped = (letter, total) => EVIDENCE[Math.max(EVIDENCE.indexOf(letter), EVIDENCE.indexOf(total))] || total;

function abilities(d, state) {
  const evidence = state ? state.damage.total.evidence : 'D';
  const net = !d.spells && state ? (state.damage.groups || []).find((g) => g.key === 'abilities') : null;
  const used = d.abilities.filter((a) => a.share > 0);
  const unused = d.abilities.filter((a) => !(a.share > 0));
  const big = Math.max(0.0001, ...used.map((a) => a.share));
  const head = [['ft.col.ability'], [d.spells ? 'ft.col.share' : 'ft.col.share_gross', 1], [''], ['ft.col.uses', 1], ['ft.col.peruse', 1], ['ft.col.cooldown', 1], ['ft.col.how']];
  return part(t('ft.abilities'),
    used.length ? table(t('ft.abilities'), head, used.map((a) => [named(a.name, a.note || (d.spells && used.filter((x) => x.name === a.name).length > 1 ? t('ft.nometa') : '')), td(fmt.share(a.share, 1), 'n v'), td(bar(a.share / big), 'barc'), td(a.uses_per_min ? fmt.short(a.uses_per_min, 1) : ''),
      td(a.per_use === null ? '' : fmt.num(a.per_use)), td(a.cooldown_s ? seconds(a.cooldown_s) : ''), td(ev(capped(a.evidence, evidence)), '')]))
      : h('p', null, t('ft.noabil')),
    used.length && net ? h('p', { class: 'hint' }, t('ft.gross'), ' ', link('group:abilities', t('ft.net', { v: fmt.dps(net.value) }))) : null,
    unused.length ? fold('ft-unused', t('ft.unused', { n: unused.length }), h('ul', { class: 'hv-list' }, unused.map((a) => h('li', null, h('b', null, a.name), h('small', null, a.note))))) : null);
}

function procs(d, evidence) {
  const title = t(d.spells ? 'ft.procs_spell' : 'ft.procs');
  return part(title, d.procs.length ? table(title, [['ft.col.effect'], ['ft.col.from'], ['ft.col.permin', 1], ['ft.col.perhit', 1], ['ft.col.share', 1], ['ft.col.how']],
    d.procs.map((p) => [p.name, td(p.source, ''), td(p.per_min === null ? '' : fmt.short(p.per_min, 1)), td(p.per_hit === null ? '' : fmt.short(p.per_hit, 1)), td(fmt.share(p.share, 1), 'n v'), td(ev(capped(p.evidence, evidence)), '')]))
    : h('p', null, t('ft.noprocs')));
}

function spellParts(sp, width) {
  const m = sp.mana;
  const windows = sp.windows.length ? part(t('ft.windows'), table(t('ft.windows'), [['ft.col.fight'], ['ft.col.spent', 1], ['ft.col.budget', 1], ['ft.col.limit']],
    sp.windows.map((w) => [named(seconds(w.seconds), w.label), td(fmt.num(w.sp_used)), td(fmt.num(w.sp_budget)), td(t(w.limited_by_spell_points ? 'ft.yes' : 'ft.no'), '')]))) : null;
  const mana = m ? part(t('ft.mana'), h('p', null, t('ft.pool', { pool: fmt.num(m.pool), regen: fmt.short(m.regen_per_s, 1) }), ' ',
    // the average over three minutes counts the time after the pool is empty: said only when it never empties
    m.runs_out_s === null ? [t('ft.used', { used: fmt.short(m.used_per_s, 1) }), ' ', t('ft.lasts')] : t('ft.runs_out', { s: seconds(m.runs_out_s) })), manaDrawing(m, width),
    fold('ft-mana', t('hv.asdrawing'), table(t('ft.mana'), [['ft.col.t'], ['ft.col.left', 1]], m.points.map((p) => [seconds(p.t), td(fmt.num(p.sp))]))), h('p', { class: 'hint' }, m.note)) : null;
  const control = part(t('ft.control'), sp.control.length ? table(t('ft.control'), [['ft.col.spell'], ['ft.col.lands', 1], ['ft.col.effect'], ['ft.col.dc', 1], ['ft.col.save', 1], ['ft.col.casts', 1], ['ft.col.takes', 1]],
    sp.control.map((c) => [named(c.spell, c.note), td(c.lands === null ? t('hv.nofigure') : fmt.num(c.lands * 100) + ' %', 'n v'), td([c.effect, c.against ? h('small', null, c.against) : null], ''), td(c.dc === null ? '' : fmt.num(c.dc)), td(c.save === null ? '' : fmt.num(c.save)),
      td(c.casts_per_min === null ? '' : fmt.short(c.casts_per_min, 1)), td(c.per_min === null ? '' : fmt.short(c.per_min, 1))]))
    : h('p', null, t('ft.nocontrol')), h('p', { class: 'hint' }, sp.control_note));
  return [windows, mana, control];
}

// The doubts the figure hangs on: the spell model's own list for a caster, else those of the damage of the state.
function moves(d, state) {
  const total = d.dps.value;
  const list = (d.spells && d.spells.sensitivity.length ? d.spells.sensitivity : (state && state.damage.drivers) || [])
    .filter((x) => [x.lo, x.hi].some((v) => Math.abs(v - total) > total * 0.001));
  return part(t('ft.moves'), list.length ? table(t('ft.moves'), [['ft.col.doubt'], ['ft.col.low', 1], ['ft.col.high', 1], ['ft.col.how']],
    list.map((x) => [named(x.label, x.note), td(fmt.dps(x.lo)), td(fmt.dps(x.hi)), td(ev(x.evidence || 'D'), '')]), { wrap: true })
    : h('p', null, t('ft.nomoves')));
}

// Why the played minute is not the figure at the top of the page, in one sentence.
function minute(d) {
  const m = d.burst.find((b) => b.seconds === 60);
  return m ? h('p', { class: 'hint' }, t(d.spells ? 'ft.minute_spell' : 'ft.minute', { v: fmt.dps(m.dps), dps: fmt.dps(d.dps.value) })) : null;
}

export function fightView(d, { width = 640, state = null } = {}) {
  const evidence = state ? state.damage.total.evidence : 'D';
  return h('div', { class: 'ft' },
    h('p', { class: 'hv-answer' }, link('dps', t('ft.answer', { v: fmt.dps(d.dps.value) })), ' ', ev(evidence)),
    h('p', { class: 'hv-sub' }, t('ft.range', { lo: fmt.dps(d.dps.lo), hi: fmt.dps(d.dps.hi) }) + '. ' + t('ft.played', { n: d.fights })),
    d.warnings.map((w) => h('p', { class: 'hv-warn' }, typeof w === 'string' ? w : w.text)),
    h('div', { class: 'hv-two' },
      part(t('ft.time'), timeDrawing(d, width), legend([swatch('ch-line'), t('ft.leg_line')], [swatch('ch-limit'), t('ft.leg_dps')], [swatch('ch-band'), t('ft.leg_band')]),
        fold('ft-time', t('hv.asdrawing'), table(t('ft.time'), [['ft.col.t'], ['ft.col.dps', 1]], d.over_time.map((p) => [seconds(p.t), td(fmt.dps(p.dps))])))),
      part(t('ft.burst'), minute(d), burstDrawing(d, width), legend([swatch('dot'), t('ft.leg_dot')], [swatch('ch-wh'), t('ft.leg_spread')], [swatch('ch-limit'), t('ft.leg_dps')]),
        table(t('ft.burst'), [['ft.col.window'], ['ft.col.mean', 1], ['ft.col.p10', 1], ['ft.col.p90', 1]], d.burst.map((b) => [seconds(b.seconds), td(fmt.dps(b.dps), 'n v'), td(fmt.dps(b.p10)), td(fmt.dps(b.p90))])))),
    part(t('ft.kill'), table(t('ft.kill'), [['ft.col.target'], ['ft.col.time', 1], ['ft.col.between', 1], ['ft.col.hp', 1], ['']],
      d.time_to_kill.map((k) => {
        const max = Math.max(1, ...d.time_to_kill.map((x) => x.seconds || 0));
        return [k.label, td(seconds(k.seconds), 'n v'), td(k.seconds === null ? '' : seconds(k.lo) + ' – ' + seconds(k.hi)), td(fmt.num(k.hp)), td(k.seconds === null ? null : bar(k.seconds / max), 'barc')];
      }))),
    abilities(d, state),
    d.spells ? spellParts(d.spells, width) : null,
    h('div', { class: 'hv-two' }, procs(d, evidence), moves(d, state)),
    part(t('ft.unpriced'), d.unpriced.length ? h('ul', { class: 'hv-list hv-cols' }, d.unpriced.map((u) => h('li', null, h('b', null, u.name),
      h('small', null, u.reason + (u.at_most_pct ? ' ' + t('ft.atmost', { p: fmt.short(u.at_most_pct, 1) }) + '.' : ''))))) : h('p', null, t('ft.nounpriced'))),
    fold('ft-notes', t('hv.notes'), h('ul', { class: 'hv-notes' }, d.notes.map((n) => h('li', null, n)))));
}

const slow = loader();

function view(ctx, node) {
  if (!ctx.doc) return null;
  const s = ask(slow, ctx, 'fight');
  // two drawings stand side by side from 820 px of panel
  const full = node.clientWidth || 660;
  const width = widthOf(node, 720);
  return [progress(s, t('ft.what')), s.doc ? h('div', { class: s.status === 'idle' ? '' : 'hv-old' }, fightView(s.doc, { width: full >= 852 ? Math.round((full - 60) / 2) : width, state: ctx.doc })) : null];
}

registerTab({ key: 'fight', label: 'desk.tab.fight', ...heavyTab('fight', view, wireSlow(slow)) });

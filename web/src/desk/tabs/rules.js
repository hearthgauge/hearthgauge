// The Rules tab: what breaks, with the slot concerned, the budgets the document holds, and what was only noted.
import { t } from '../../i18n.js';
import { registerTab } from '../registry.js';
import { h, slotLabel, isColourSocket } from '../ui.js';

// The sentence the server writes when its checker could not run (service/bench/state.py, rules_view).
export const NOT_CHECKED = 'The rules were not checked for this build.';

// [{label, used, limit, over}] read from the gear of the document.
export function budgets(doc) {
  const out = [];
  const limits = doc.gear.filigree_limits || {};
  const worn = doc.gear.value || {};
  for (const kind of ['weapon', 'artifact']) {
    const used = (worn[kind + '_filigrees'] || []).filter(Boolean).length;
    if (limits[kind] || used) out.push({ label: t('desk.ru.fil.' + kind), used, limit: limits[kind], over: used > limits[kind] });
  }
  const sockets = doc.gear.slots.flatMap((s) => s.sockets.filter((x) => isColourSocket(x.type)));
  if (sockets.length) out.push({ label: t('desk.ru.sockets'), used: sockets.filter((x) => x.augment).length, limit: sockets.length, over: false });
  return out;
}

const openSlot = (slot, k) => (slot ? h('button', { type: 'button', class: 'key', 'data-open': slot, 'data-k': 'ru:' + k }, t('desk.ru.open', { slot: slotLabel(slot) })) : null);

export function rulesView(doc, pinned, pinLabel) {
  const r = doc.rules;
  const unchecked = r.notes.some((n) => n.text === NOT_CHECKED);
  const notes = r.notes.filter((n) => n.text !== NOT_CHECKED);
  const other = pinned && pinned !== doc ? pinned.rules : null;
  const before = new Set((other ? other.errors : []).map((e) => e.text));
  const now = new Set(r.errors.map((e) => e.text));
  const fixed = other ? other.errors.filter((e) => !now.has(e.text)) : [];
  const head = r.errors.length ? t(r.errors.length === 1 ? 'desk.ru.problems.one' : 'desk.ru.problems.n', { n: r.errors.length }) : unchecked ? t('desk.ru.unchecked')
    : notes.length ? t(notes.length === 1 ? 'desk.ru.warnonly.one' : 'desk.ru.warnonly.n', { n: notes.length }) : t('desk.ru.none');
  const points = (r.budgets || []).map((x) => ({ ...x, over: x.used > x.limit }));
  const b = [...points, ...budgets(doc)];
  return h('div', { class: 'ru' },
    h('section', { class: 'ru-main' },
      h('h3', { class: 'ru-head ' + (r.errors.length ? 'broken' : unchecked || notes.length ? 'unknown' : 'clear') }, head),
      r.errors.length ? h('ul', { class: 'ru-errors' }, r.errors.map((e, i) => h('li', null,
        h('p', null, other && !before.has(e.text) ? h('em', { class: 'down' }, t('desk.ru.since', { label: pinLabel }) + ' ') : null, e.text),
        openSlot(e.slot, 'e' + i)))) : null,
      fixed.length ? [h('h4', null, t('desk.ru.fixed', { label: pinLabel })), h('ul', { class: 'ru-fixed' }, fixed.map((e) => h('li', null, h('s', null, e.text))))] : null,
      notes.length ? [h('h4', null, t('desk.ru.warnings')), h('p', { class: 'hint' }, t('desk.ru.warnings.hint')),
        h('ul', { class: 'ru-errors ru-notes' }, notes.map((n, i) => h('li', null, h('p', null, n.text), openSlot(n.slot, 'n' + i))))] : null,
      h('p', { class: 'hint' }, t('desk.ru.scope'))),
    h('section', { class: 'ru-side' },
      b.length ? [h('h3', null, t('desk.ru.budgets')), h('dl', { class: 'ru-budgets' }, b.map((x) => h('div', { class: x.over ? 'over' : false },
        h('dt', null, x.label), h('dd', null, x.limit === undefined ? String(x.used) : t('desk.ru.of', { used: x.used, limit: x.limit }))))),
      h('p', { class: 'hint' }, t(points.length ? 'desk.ru.points.other' : 'desk.ru.points'))] : null));
}

function styles() {
  if (typeof document === 'undefined' || document.querySelector('link[data-why]')) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = new URL('../why.css', import.meta.url).href; link.dataset.why = '';
  document.head.append(link);
}

registerTab({
  key: 'rules', label: 'desk.tab.rules',
  mount(node, ctx) { styles(); this.node = node; this.update(ctx); },
  update(ctx) { if (ctx.doc) ctx.render(this.node, rulesView(ctx.doc, ctx.pinned, ctx.pinLabel)); },
});

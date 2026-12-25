// Buffs, debuffs, guild level, the target's own values, your own bonuses and what can be used, opened from the
// Conditions panel (place.js). See ../README.md "Places". Choices in a row are sent as one change.
import { t } from '../../i18n.js';
import { h } from '../ui.js';
import { toHTML } from '../../vdom.js';
import { BONUS_LIMIT, MAX_BONUS, PRESETS, batcher, past, sentBonus, toggled, typed } from './model.js';
import { FOE, bonusView, buffsView, clickiesView, debuffsView, foeView, guildView, presetsView } from './view.js';

const REGIONS = ['wait', 'presets', 'buffs', 'debuffs', 'guild', 'foe', 'bonus', 'clickies'];
const TITLED = { buffs: 'desk.bf.buffs', debuffs: 'desk.bf.debuffs', guild: 'desk.bf.guild' };
const FOLDED = { foe: 'desk.bf.foe', bonus: 'desk.bf.bonus' };

let ctx, root, batch;
const open = new Set();
const nodes = {}, drawn = {};
let query = '', drafts = [], draftsFor = null;
let limited = null;                       // {key, max | min}: the field whose number was just brought inside its limits

// What is chosen: what the version holds, with what is not sent yet on top.
function chosen() {
  const c = { ...ctx.store.work.conditions, ...batch.pending };
  return { buffs: c.buffs || [], debuffs: c.debuffs || [], guild_level: c.guild_level ?? null, foe: c.foe || {}, bonus: c.bonus || [] };
}

function set(patch) { batch.add(patch); draw(); }

// A region is redrawn only when it says something else, so that a field being typed in is left alone.
function region(name, content) {
  const list = [content].flat(3).filter(Boolean);
  const text = list.map(toHTML).join('');
  if (drawn[name] === text) return;
  drawn[name] = text;
  ctx.render(nodes[name], list);
}

function draw() {
  const doc = ctx.doc;
  if (!doc) return;
  const c = chosen();
  // the rows of "your own bonus" keep what is half typed; a change from elsewhere (undo) replaces them
  const key = JSON.stringify(c.bonus);
  if (key !== draftsFor) {
    if (JSON.stringify(sentBonus(drafts)) !== key) drafts = c.bonus.map((b) => ({ stat: b.stat, type: b.type, amount: String(b.amount) }));
    draftsFor = key;
  }
  const err = ctx.store.error;
  region('wait', ctx.store.status === 'slow' ? h('p', { class: 'computing' }, t('desk.computing'))
    : err ? h('p', { class: 'bf-err' }, [err.message, err.fix].filter(Boolean).join(' ')) : null);
  region('presets', presetsView(c));
  region('buffs', buffsView(doc, c, query, open));
  region('debuffs', debuffsView(doc, c));
  region('guild', guildView(doc, c, open, limited));
  region('foe', foeView(doc, c, limited));
  region('bonus', bonusView(doc, drafts, limited));
  region('clickies', clickiesView(doc, open));
}

function skeleton(node) {
  const el = (tag, props) => Object.assign(document.createElement(tag), props);
  for (const name of REGIONS) nodes[name] = el('div', { className: 'bf-r bf-r-' + name });
  nodes.wait.setAttribute('role', 'status');
  const search = el('input', { type: 'search', className: 'bf-search', autocomplete: 'off' });
  search.setAttribute('data-k', 'bf:search');
  search.addEventListener('input', () => { query = search.value; draw(); });
  const label = el('label', { className: 'cond-f' });
  label.append(el('span', { textContent: t('desk.bf.search') }), search);
  const parts = [nodes.wait, nodes.presets];
  for (const name of REGIONS.slice(2)) {
    if (TITLED[name]) {
      const box = el('section', {});
      box.append(el('h3', { textContent: t(TITLED[name]) }), ...(name === 'buffs' ? [label] : []), nodes[name]);
      parts.push(box);
    } else if (FOLDED[name]) {
      const box = el('details', { className: 'bf-fold bf-part' });
      box.append(el('summary', { textContent: t(FOLDED[name]) }), nodes[name]);
      parts.push(box);
    } else parts.push(nodes[name]);
  }
  node.replaceChildren(...parts);
}

// A number outside its limits is written back as the limit, and that is said: the field and what is sent agree.
function inside(el, lo, hi) {
  const over = past(el.value, lo, hi);
  limited = over && { key: el.dataset.k, ...over };
  if (!over) return;
  el.value = String(over.max ?? over.min);
  ctx.say(t(over.max !== undefined ? 'desk.bf.atmost' : 'desk.bf.atleast', { n: el.value }));
}

function onChange(e) {
  const el = e.target, d = el.dataset, c = chosen();
  if (d.buff) set({ buffs: toggled(c.buffs, d.buff, el.checked) });
  else if (d.debuff) set({ debuffs: toggled(c.debuffs, d.debuff, el.checked) });
  else if (d.guild) { inside(el, 0, 200); set({ guild_level: typed(el.value, 0, 200, true) }); }
  else if (d.foe) {
    const f = FOE.find((x) => x.key === d.foe);
    inside(el, f.lo, f.hi);
    const v = typed(el.value, f.lo, f.hi);
    const foe = { ...c.foe };
    if (v === null) delete foe[f.key]; else foe[f.key] = v / f.scale;
    set({ foe });
  } else if (d.bonus) {
    const row = drafts[Number(d.i)];
    if (!row) return;
    if (d.bonus === 'amount') inside(el, -BONUS_LIMIT, BONUS_LIMIT);
    row[d.bonus] = el.value;
    set({ bonus: sentBonus(drafts) });
  }
  // a field that loses the focus because the dialog closed is sent at once
  if (!root.closest('dialog')?.open) batch.flush();
}

function onClick(e) {
  const b = e.target.closest('button');
  if (!b) return;
  const d = b.dataset;
  if (d.preset) {
    const p = PRESETS.find((x) => x.key === d.preset);
    const names = new Set((ctx.doc.conditions.buffs || []).map((x) => x.name));
    set({ buffs: p.buffs.filter((n) => names.has(n)), debuffs: [...p.debuffs] });
    ctx.say(t('desk.bf.preset.said', { name: t('desk.bf.preset.' + p.key) }));
  } else if (d.act === 'guild-off') set({ guild_level: null });
  else if (d.act === 'bonus-add' && drafts.length < MAX_BONUS) {
    const c = ctx.doc.conditions;
    drafts.push({ stat: c.bonus_stats?.[0]?.key || '', type: c.bonus_types?.includes('Enhancement') ? 'Enhancement' : c.bonus_types?.[0] || '', amount: '' });
    draw();
    nodes.bonus.querySelector(`[data-k="bf:x:stat:${drafts.length - 1}"]`)?.focus();
  } else if (d.act === 'bonus-drop') {
    drafts.splice(Number(d.i), 1);
    set({ bonus: sentBonus(drafts) });
    nodes.bonus.querySelector('[data-k="bf:bonus-add"]')?.focus();
  }
}

export function mount(node, context) {
  ctx = context;
  root = node;
  batch = batcher((patch) => ctx.store.setConditions(patch));
  skeleton(node);
  node.addEventListener('change', (e) => {
    if (e.target.type === 'search') return;
    onChange(e);
    e.stopPropagation();                     // the page's own listener knows nothing of these fields
  });
  node.addEventListener('click', onClick);
  // "toggle" does not bubble: caught on the way down
  node.addEventListener('toggle', (e) => {
    const key = e.target.dataset && e.target.dataset.fold;
    if (!key || open.has(key) === e.target.open) return;
    if (e.target.open) open.add(key); else open.delete(key);
    draw();
  }, true);
  node.closest('dialog')?.addEventListener('close', () => batch.flush());
  draw();
}

export function update(node, context) { ctx = context; draw(); }

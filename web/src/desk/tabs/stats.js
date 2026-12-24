// The Stats tab: every statistic of the document in its groups, against the compared version, each opening as a
// ledger. The filter and the switch are built once, so that typing is never interrupted by a repaint.
import { toDOM } from '../../vdom.js';
import { t } from '../../i18n.js';
import { registerTab } from '../registry.js';
import { h, ev } from '../ui.js';
import { ledger } from '../inspect.js';
import * as fmt from '../format.js';

export const GROUPS = ['abilities', 'offence', 'weapon', 'spell', 'defence', 'saves', 'skills'];
const groupName = (g) => { const k = 'desk.st.group.' + g; const s = t(k); return s === k ? g : s; };

// The statistics the hand calculation of the Estimated DPS names, in its order.
export const readByDps = (doc) => [...new Set(doc.damage.chain.flatMap((c) => c.stats || []))].filter((k) => doc.stats[k]);

// [{key, s, old, change, moved, via}] for every statistic of either version, in the order of the document.
export function statList(doc, pinned, { filter = '', onlyMoved = false } = {}) {
  const other = pinned && pinned !== doc ? pinned : null;
  const keys = [...Object.keys(doc.stats), ...(other ? Object.keys(other.stats).filter((k) => !doc.stats[k]) : [])];
  const q = filter.trim().toLowerCase();
  const out = [];
  for (const key of keys) {
    const now = doc.stats[key] || null;
    const old = other ? other.stats[key] || null : now;
    const s = now || old;
    const c = now && old ? fmt.change(now.value, old.value, { unit: s.unit }) : null;
    const moved = !!other && (!now || !old || c.dir !== 'same');
    if (onlyMoved && !moved) continue;
    const via = found(key, s, q);
    if (via === null) continue;
    out.push({ key, s, now, old: pinned ? old : null, change: c, moved, via });
  }
  return out;
}

// What players type for a statistic, by key.
export const ALIASES = {
  hp: ['hp'], ac: ['ac'], mp: ['melee_power'], rp: ['ranged_power'], sp: ['sp', 'universal_spell_power'], prr: ['prr'], mrr: ['mrr'],
  str: ['str'], dex: ['dex'], con: ['con'], int: ['int'], wis: ['wis'], cha: ['cha'], w: ['weapon_dice'], fort: ['save_fort', 'fort_bypass', 'fortification'],
  ds: ['doublestrike', 'doubleshot'], dc: ['spell_dc.'],
};
const wordStart = (text, q) => (' ' + text.toLowerCase().replace(/[^a-z0-9]+/g, ' ')).includes(' ' + q);
// null: not found; '': found by its own name; else the source that feeds it.
function found(key, s, q) {
  if (!q) return '';
  if ((ALIASES[q] || []).some((a) => key === a || (a.endsWith('.') && key.startsWith(a)))) return '';
  if (wordStart(s.label, q) || wordStart(groupName(s.group), q)) return '';
  if (q.length < 4) return null;          // short entries are abbreviations: no search inside words or sources
  if (s.label.toLowerCase().includes(q)) return '';
  const hit = s.rows.find((r) => wordStart(r.source, q));
  return hit ? hit.source : null;
}

const toggleKey = (key) => 'st:' + key;

function row(x, open, reads, label, compare, worn) {
  const { key, s, now, old, change: c } = x;
  const isOpen = open.has(key);
  const diff = !x.moved ? h('span', { class: 'vh' }, t('desk.st.nochange')) : !now ? t('desk.gone') : !old ? t('desk.new') : c.text;
  const main = h('tr', { class: 'st-row' + (x.moved ? ' moved' : '') },
    h('th', { scope: 'row' },
      h('button', { type: 'button', class: 'st-t', 'aria-expanded': isOpen ? 'true' : 'false', 'data-stats': key, 'data-k': toggleKey(key) },
        h('span', { class: 'st-l' }, s.label, reads.has(key) ? [' ', h('span', { class: 'st-dps' }, t('desk.st.dps'))] : null)),
      h('span', { class: 'st-sub' + (x.via ? ' fed' : '') }, h('span', { class: 'st-sub-ev' }, ev(s.evidence)), x.via ? h('span', null, ' ' + t('desk.st.via', { source: x.via })) : null)),
    h('td', { class: 'n st-now' }, now ? fmt.value(now.value, s.unit) : '—'),
    compare ? h('td', { class: 'n st-old' }, old ? fmt.value(old.value, s.unit) : '…') : null,
    compare ? h('td', { class: 'n st-diff ' + (c ? c.dir : '') }, diff) : null,
    h('td', { class: 'st-ev' }, h('span', null, ev(s.evidence))));
  if (!isOpen) return [main];
  return [main, h('tr', { class: 'st-open-row' }, h('td', { colspan: compare ? 5 : 3 },
    h('div', { class: 'st-ledger' }, now ? [ledger(now, worn), h('p', null, h('button', { type: 'button', class: 'link', 'data-explain': 'stat:' + key, 'data-k': 'st:x:' + key }, t('desk.st.how')))]
      : [h('p', { class: 'i-note' }, t('desk.st.was', { label })), ledger(old, worn)])))];
}

export function statsView(doc, pinned, pinLabel, { filter = '', onlyMoved = false, open = new Set() } = {}) {
  const list = statList(doc, pinned, { filter, onlyMoved });
  const reads = new Set(readByDps(doc));
  const label = pinLabel || 'A';
  // the two comparison columns say nothing until something differs from the compared version
  const compare = !!pinned && pinned !== doc && statList(doc, pinned, { onlyMoved: true }).length > 0;
  const groups = [...GROUPS, ...new Set(list.map((x) => x.s.group).filter((g) => !GROUPS.includes(g)))];
  let body;
  if (list.length) {
    body = h('div', { class: 'st-groups' }, groups.map((g) => {
      const mine = list.filter((x) => x.s.group === g);
      if (!mine.length) return null;
      return h('section', { class: 'st-g' }, h('table', { class: 'st-table' },
        h('caption', null, groupName(g)),
        h('thead', null, h('tr', null,
          h('th', { scope: 'col' }, t('desk.st.col.stat')), h('th', { scope: 'col', class: 'n' }, t('desk.st.col.now')),
          compare ? [h('th', { scope: 'col', class: 'n st-old' }, t('desk.st.col.old', { label })), h('th', { scope: 'col', class: 'n st-chg' }, t('desk.col.change'))] : null,
          h('th', { scope: 'col', class: 'st-ev' }, h('span', null, t('desk.st.col.ev'))))),
        h('tbody', null, mine.map((x) => row(x, open, reads, label, compare, doc.gear && doc.gear.slots)))));
    }));
  } else {
    const same = onlyMoved && !filter.trim();
    body = h('p', { class: 'hint st-none' }, same ? (pinned && pinned !== doc ? t('desk.st.none.moved', { label }) : t('desk.st.none.same', { label })) : t('desk.st.none.filter'));
  }
  return body;
}

export function readsView(doc) {
  const keys = readByDps(doc);
  if (!keys.length) return h('p', { class: 'hint' }, t('desk.st.reads.none'));
  return h('p', { class: 'st-reads' }, t('desk.st.reads') + ' ',
    keys.map((k, i) => [h('span', null, h('button', { type: 'button', class: 'link', 'data-jump': k, 'data-k': 'st:j:' + k }, doc.stats[k].label), i < keys.length - 1 ? ',' : '.'), ' ']));
}

export function styles() {
  if (typeof document === 'undefined' || document.querySelector('link[data-why]')) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = new URL('../why.css', import.meta.url).href; link.dataset.why = '';
  document.head.append(link);
}

let asked = '';       // "Show it in Stats": the statistic to open and bring into view

registerTab({
  key: 'stats', label: 'desk.tab.stats',
  mount(node, ctx) {
    styles();
    this.node = node; this.ctx = ctx; this.filter = ''; this.onlyMoved = false; this.open = new Set();
    const tools = toDOM(h('div', { class: 'st-tools' },
      h('label', { class: 'st-filter' }, h('span', null, t('desk.st.filter')), h('input', { type: 'search', autocomplete: 'off', spellcheck: 'false', 'data-k': 'st:filter' })),
      h('label', { class: 'tog' }, h('input', { type: 'checkbox', 'data-k': 'st:moved' }), h('span', null, t('desk.st.onlymoved'))),
      h('p', { class: 'hint st-n', role: 'status' })));
    this.count = tools.querySelector('.st-n');
    this.reads = document.createElement('div');
    this.list = document.createElement('div');
    node.append(tools, this.reads, this.list);
    const [search, box] = tools.querySelectorAll('input');
    search.addEventListener('input', () => { this.filter = search.value; this.paint(); });
    box.addEventListener('change', () => { this.onlyMoved = box.checked; this.paint(); });
    this.search = search; this.box = box;
    node.addEventListener('click', (e) => {
      const b = e.target.closest('button');
      if (!b) return;
      if (b.dataset.stats) {
        if (!this.open.delete(b.dataset.stats)) { this.open.add(b.dataset.stats); this.ctx.point?.('stat:' + b.dataset.stats); }
        this.paint();
      } else if (b.dataset.jump) this.show(b.dataset.jump);
    });
    // the page handles these keys itself; it is heard first, to know which statistic was asked for, even twice
    document.addEventListener('click', (e) => { const b = e.target.closest('[data-stat]'); if (b) asked = b.dataset.stat; }, true);
    asked = ctx.stat;
    this.update(ctx);
  },
  show(key) {
    this.open.add(key);
    if (this.filter || this.onlyMoved) { this.filter = ''; this.onlyMoved = false; this.search.value = ''; this.box.checked = false; }
    this.paint();
    const b = this.list.querySelector(`[data-k="${CSS.escape(toggleKey(key))}"]`);
    if (b) { b.scrollIntoView({ block: 'start' }); b.focus({ preventScroll: true }); }
  },
  update(ctx) {
    this.ctx = ctx;
    this.paint();
    if (asked && ctx.doc && ctx.doc.stats[asked]) {
      const key = asked;
      asked = '';
      // the page paints this tab while its panel is still hidden: scrolling and focus wait for the next frame
      requestAnimationFrame(() => this.show(key));
    }
  },
  paint() {
    const { doc, pinned, pinLabel } = this.ctx;
    if (!doc) return;
    this.ctx.render(this.reads, readsView(doc));
    this.ctx.render(this.list, statsView(doc, pinned, pinLabel, this));
    const shown = statList(doc, pinned, this).length;
    const text = t('desk.st.count', { n: shown, all: Object.keys(doc.stats).length });
    if (this.count.textContent !== text) this.count.textContent = text;
  },
});

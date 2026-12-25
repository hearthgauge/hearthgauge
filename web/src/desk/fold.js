// The folded head: one line (name, DPS, what moved, versions, undo) and the gear as one row, held on top while the
// visitor works in a tab. It folds by itself once the full head has been scrolled away (it is then laid over the
// page, so nothing moves under the pointer), or for good with "Fold the desk", which the tab remembers.
// Loaded with the first build.
import { t } from '../i18n.js';
import { h, segments, slotLabel } from './ui.js';
import { moved } from './since.js';
import { notDefault } from './head.js';
import { stripFigure, stripList } from './strips.js';
import { changesSaid, gearSaid } from './character/changes.js';
import { keyOf } from './session.js';
import * as fmt from './format.js';

const KEPT = 'hg-desk-folded';
const ON_CHARACTER = 'hg-desk-tab';        // the build whose Character tab was on screen, so that a reload comes back to it
const PHONE = '(max-width: 760px)';

export function foldLine(doc, pinned, store, phone = false) {
  const other = pinned && pinned !== doc ? pinned : null;
  const total = doc.damage.total.value;
  const c = other ? fmt.change(total, other.damage.total.value, { kind: 'dps' }) : null;
  const list = other ? moved(other, doc).filter((m) => m.label !== t('desk.dps.short')).slice(0, 3) : [];
  const [delta, share] = c ? c.text.split(' (') : [''];
  const kept = store.versions;
  const labels = ['A', ...kept.map((v) => v.label)];
  const can = (store.work.gear !== null || !!store.work.character) && !store.label && kept.length < 4;
  const pristine = !store.canUndo && !store.canRedo && !kept.length && !store.changed;
  const differs = notDefault(store.work, store.source && store.source.opened);
  const name = doc.build.name || t('desk.unnamed');
  const said = [changesSaid(store), gearSaid(store)].filter(Boolean).join(', ');
  return h('div', { class: 'f-line' },
    h('p', { class: 'f-name', title: name }, h('span', null, name)),
    h('button', { type: 'button', class: 'f-dps', 'data-explain': 'dps', 'data-k': 'f:dps' },
      h('span', { class: 'f-l' }, t('desk.dps')), h('span', { class: 'f-s', 'aria-hidden': 'true' }, t('desk.dps.short')), h('b', null, fmt.dps(total))),
    h('p', { class: 'f-d ' + (c ? c.dir : '') }, c ? [delta, share ? h('span', { class: 'f-pct' }, ' (' + share) : null, h('span', { class: 'f-vs' }, ' ' + t('desk.fold.against', { label: store.pin }))] : ''),
    h('ul', { class: 'f-moved' }, list.map((m) => h('li', null, h('span', null, m.label), h('b', { class: m.dir }, m.text.split(' (')[0])))),
    differs ? h('p', { class: 'f-cond' }, t('desk.fold.conditions')) : null,
    said ? h('p', { class: 'f-cond' }, said) : null,
    pristine ? null : h('div', { class: 'f-keys', role: 'group', 'aria-label': t('desk.versions') },
      labels.map((l) => h('button', { type: 'button', class: 'key f-v', 'data-show': l, 'data-k': 'f:v:' + l, 'aria-pressed': store.label === l ? 'true' : 'false', 'aria-label': t('desk.fold.show', { label: l }) }, l)),
      can ? h('button', { type: 'button', class: 'key f-keep', 'data-act': 'keep', 'data-k': 'f:keep' }, t('desk.keep', { label: ['B', 'C', 'D', 'E'].find((l) => !labels.includes(l)) })) : null,
      h('button', { type: 'button', class: 'key f-undo', 'data-act': 'undo', 'data-k': 'f:undo', disabled: !store.canUndo, title: t('desk.undo.title') }, t('desk.undo'))),
    h('button', { type: 'button', class: 'key f-open', 'data-act': 'unfold', 'data-k': 'f:unfold', 'aria-label': t('desk.unfold') }, h('span', { class: 'f-long', 'aria-hidden': 'true' }, t('desk.unfold')), h('span', { class: 'f-short', 'aria-hidden': 'true' }, phone ? '▾' : t('desk.unfold.short'))));
}

export function foldStrips(doc, { slots, selected = '', pinned = null }) {
  const lines = new Map(pinned && pinned !== doc ? stripList(pinned).map((s) => [s.slot, JSON.stringify([s.item, s.lines.map((l) => l.state), s.sockets.map((x) => x.augment)])]) : []);
  return h('ul', { class: 'f-strips', 'aria-label': t('desk.gear') }, stripList(doc).map((s) => {
    const x = stripFigure(s, slots, doc);
    const label = slotLabel(s.slot);
    const item = s.item || t('desk.empty');
    const changed = lines.has(s.slot) && lines.get(s.slot) !== JSON.stringify([s.item, s.lines.map((l) => l.state), s.sockets.map((y) => y.augment)]);
    return h('li', null, h('button', { type: 'button', class: ['st-open ms', selected === s.slot ? 'sel' : '', changed ? 'changed' : ''].filter(Boolean).join(' '), 'data-open': s.slot, 'data-k': 'f:o:' + s.slot,
      title: label + ': ' + item + (x.title ? '. ' + x.title : '') },
      h('span', { class: 'ms-n' }, label),
      h('span', { class: 'vh' }, ', ' + item + ', '),
      h('span', { class: 'st-eff ' + x.cls }, h('b', null, x.cls === 'load' ? '' : x.value || '–', x.unit ? h('small', null, ' ' + x.unit) : null)),
      s.item ? segments(s.lines, { flat: true }) : null));
  }));
}

export function createFold({ store, ui, render, paint, win = globalThis.window }) {
  const doc_ = win.document;
  const bar = doc_.getElementById('fold');
  const key = doc_.getElementById('fold-key');
  const work = doc_.getElementById('work');
  const master = doc_.querySelector('.master');
  const top = doc_.querySelector('.top');
  const phone = win.matchMedia(PHONE);
  const storage = (() => { try { return win.sessionStorage; } catch (e) { return null; } })();
  let folded = !!storage && storage.getItem(KEPT) === '1';
  let frame = 0, seen = '', stale = false;

  try {
    if (storage.getItem(ON_CHARACTER) === keyOf(store.source)) {
      ui.tab = 'character';
      if (phone.matches) ui.section = 'character';
      win.queueMicrotask(paint);                 // once the caller holds this fold
    }
  } catch (e) { /* nothing is kept */ }

  const height = () => bar.offsetHeight;
  // the Character tab needs the height: the desk is folded while it is shown, without being folded for good
  const forced = () => ui.tab === 'character' && !phone.matches;
  const shut = () => (folded && !phone.matches) || forced();
  const held = () => doc_.body.classList.contains('away') || shut();

  // the bar is drawn when it can be seen, not at every change of a page it is not on
  function draw() {
    stale = !held();
    if (stale || !store.doc) return;
    const inside = bar.contains(doc_.activeElement);
    render(bar, [foldLine(store.doc, store.pinned, store, phone.matches), foldStrips(store.doc, { slots: store.slots, pinned: store.pinned, selected: ui.tab === 'slot' ? ui.selected : '' })]);
    // the key that was pressed no longer shows (the last undo): the focus stays in the bar
    if (inside && !bar.contains(doc_.activeElement)) bar.querySelector('[data-k="f:dps"]').focus({ preventScroll: true });
  }

  function check() {
    frame = 0;
    const had = bar.contains(doc_.activeElement) ? doc_.activeElement.getAttribute('data-k') : '';
    const away = !!store.doc && !shut()
      // the slot view hides the figures: there the bar comes only once the header has been scrolled past
      && (phone.matches ? (master.getClientRects().length ? master.getBoundingClientRect().bottom <= height() : top.getBoundingClientRect().bottom <= 0) : work.getBoundingClientRect().top <= height() + 1);
    doc_.body.classList.toggle('away', away);
    // folded for good, with the header in sight: its key unfolds, so the bar's own is not doubled
    doc_.body.classList.toggle('atop', shut() && bar.getBoundingClientRect().top > 0);
    doc_.documentElement.classList.toggle('stuck', held());
    if (stale && held()) draw();
    // the bar leaves with the focus in it: the same control of the full head takes it
    if (had && !held()) (doc_.querySelector(`[data-k="${had.slice(2)}"]:not(:disabled)`) || (phone.matches ? doc_.getElementById('main') : key)).focus({ preventScroll: true });
  }
  const soon = () => { if (!frame) frame = win.requestAnimationFrame(check); };

  function setFolded(value) {
    folded = value;
    try { storage.setItem(KEPT, value ? '1' : '0'); } catch (e) { /* the tab keeps nothing: folded until it is left */ }
    doc_.body.classList.toggle('folded', folded || forced());
    key.textContent = t(folded ? 'desk.unfold' : 'desk.fold');
    check();
  }

  key.addEventListener('click', () => setFolded(!folded));
  bar.addEventListener('click', (e) => {
    if (!e.target.closest('[data-act="unfold"]')) return;
    if (folded) setFolded(false);
    win.scrollTo({ top: 0, behavior: 'instant' });
    check();
    (phone.matches ? doc_.getElementById('main') : key).focus({ preventScroll: true });
  });
  win.addEventListener('scroll', soon, { passive: true });
  win.addEventListener('resize', soon);
  key.classList.remove('off');
  setFolded(folded);

  const find = (k) => [...doc_.querySelectorAll(`[data-k="${CSS.escape(k)}"]`)].find((n) => n.getClientRects().length && win.getComputedStyle(n).visibility !== 'hidden');
  const hold = (n) => n && n.focus({ preventScroll: true });
  // the controls that leave with what they acted on, and what takes their place
  const HEIRS = { 's-without': ['s-putback', 'slotsel'] };

  return {
    lost(node, k) {
      if (doc_.activeElement !== doc_.body) return;
      const list = k.startsWith('w:') ? ['o:' + k.slice(2)] : HEIRS[k] || [];
      const heir = list.map(find).find(Boolean) || node.closest('[tabindex="-1"]');
      hold(heir);
    },
    // a bottom-bar key starts its section at the top of the window
    toSection(name) {
      const el = doc_.querySelector({ gear: '.desk', more: '.figs', how: '#inspector' }[name] || '#work');
      win.scrollTo({ top: name === 'gear' ? 0 : Math.max(0, el.getBoundingClientRect().top + win.scrollY - 48), behavior: 'instant' });
    },
    // from the keyboard, the explanation takes the focus and Escape or Back gives it back
    toInspector({ inside, keys, key }) {
      const box = doc_.getElementById('inspector');
      const title = box.querySelector('h2');
      doc_.getElementById('live').textContent = title ? title.textContent : '';
      if (keys && !inside && key) { ui.origin = key; ui.originAt = ui.history.length; }
      box.scrollTop = 0;
      if (phone.matches) box.scrollIntoView({ block: 'start' });
      else if (box.getBoundingClientRect().top > win.innerHeight - 160) box.scrollIntoView({ block: 'nearest' });
      if (keys || inside || phone.matches) hold(title);
      // at the foot of the page the sticky column is pushed above the screen: come back to its title
      if (!phone.matches) { const top = box.getBoundingClientRect().top - (held() ? height() : 0); if (top < 0) win.scrollBy(0, top); }
    },
    toOrigin() {
      if (!ui.origin || ui.history.length > ui.originAt) return false;
      const k = ui.origin;
      ui.origin = null;
      if (ui.history.length > 1) ui.history = ui.history.slice(0, -1);
      if (phone.matches && ui.section === 'how') ui.section = ui.from;
      paint();
      const n = find(k);
      if (n) n.focus();
      return !!n;
    },
    // from the slot view back to the strip it came from
    closeSlot() {
      if (phone.matches) { ui.section = 'gear'; paint(); }
      const n = find('o:' + ui.selected) || find('f:o:' + ui.selected);
      if (!n) return;
      n.focus({ preventScroll: true });
      n.scrollIntoView({ block: 'center' });
    },
    // how much of the top of the window the bar covers
    height: () => (held() ? height() : 0),
    paint() {
      if (!store.doc) return;
      try { storage.setItem(ON_CHARACTER, ui.tab === 'character' ? keyOf(store.source) : ''); } catch (e) { /* nothing is kept */ }
      const was = doc_.documentElement.classList.contains('in-character');
      const at = work.getBoundingClientRect().top;
      doc_.documentElement.classList.toggle('in-character', forced());
      doc_.body.classList.toggle('folded', folded || forced());
      // unfolding puts the full head back above: the tabs stay where they were
      if (was && !forced() && win.scrollY > 0) win.scrollBy(0, work.getBoundingClientRect().top - at);
      draw();
      // another tab or slot asked for while deep in the last one: start at its top
      const now = ui.tab + ' ' + ui.selected;
      if (seen && now !== seen && held() && !phone.matches) {
        const over = work.getBoundingClientRect().top - height();
        if (over < 0) win.scrollBy(0, over);
      }
      seen = now;
      soon();
    },
  };
}

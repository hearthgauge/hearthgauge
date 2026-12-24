// Evidence core (FRONTEND-3). Product invariant: no number without its evidence letter.
// Badge words come from the letter (D5); the letters live in a tooltip and in the detail panel.
import { h, hasClass, textOf } from './vdom.js';
import { t } from './i18n.js';
import { lookup } from './catalogue.js';

export const LETTERS = ['E', 'M', 'C', 'D'];
// state: verified | estimate | guess. Each badge draws its own icon shape in CSS (filled check, half disc,
// hollow circle on a dashed frame), so colour is never the only cue.
const STATE_OF = { E: 'verified', M: 'estimate', C: 'estimate', D: 'guess' };

export function badgeState(letter) { return STATE_OF[letter] || 'guess'; }
export function badgeWord(state) { return t('badge.' + state); }
// The word that stands for a letter on the site: exact, modelled, estimate, rough. An unknown letter is the roughest.
export const evidenceWord = (letter) => t('evidence.word.' + (LETTERS.includes(letter) ? letter : 'D'));
// An unknown letter reads as the roughest one, in its tooltip as in its button.
export function legendText(letter) { return lookup('evidence.legend.' + (LETTERS.includes(letter) ? letter : 'D')) || t('error.fallback'); }

// Badge node. `state` overrides the letter's own state (band_badge of the claims registry, C-SURV).
export function badge(letter, state = badgeState(letter)) {
  return h('span', { class: 'badge badge-' + state },
    h('span', { 'aria-hidden': 'true', class: 'badge-icon' }), ' ', badgeWord(state));
}

export function roundHalfAway(x) { return x < 0 ? -Math.round(-x) : Math.round(x); }
export function fmtIndex(v) { return Number(v).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 }); }
export function fmtSkull(v) { return 'R' + roundHalfAway(Number(v)); }

let uid = 0;
export function resetIds() { uid = 0; }

// A labelled number: value text, badge word, and a letter button that opens the legend.
// opts.state overrides the badge state; opts.label names the number for screen readers. opts.word and opts.legend replace the word of the letter
// and its tooltip text (the Reaper range is a rough guess whatever its letter says: the word beside it must not say estimate).
export function fig(text, letter, opts = {}) {
  const id = 'ev-' + (++uid);
  const word = opts.word || evidenceWord(letter), legend = opts.legend || legendText(letter);
  return h('span', { class: 'fig' },
    h('span', { class: 'fig-value' }, text), ' ', h('span', { class: 'marks' }, badge(letter, opts.state),
    h('button', { type: 'button', class: 'ev ev-' + (LETTERS.includes(letter) ? letter : 'D'), 'data-ev': id, 'aria-expanded': 'false', 'aria-describedby': id,
      'aria-label': t('evidence.button', { word }) }, word)),
    h('span', { id, class: 'tip', role: 'tooltip', hidden: true }, t('evidence.tip', { word, legend })));
}

// Number-shaped text outside labelled containers. A subtree is exempt when it is a `.fig`
// (value plus badge), a `.finding` (rule row with its badge) or carries data-plain (names,
// dates, versions, counts that are not model outputs). Returns the offending snippets.
export function unlabelled(root) {
  const bad = [];
  const scan = (n, exempt) => {
    if (typeof n === 'string') { if (!exempt && /\d/.test(n)) bad.push(n.trim().slice(0, 60)); return; }
    const ex = exempt || hasClass(n, 'fig') || hasClass(n, 'finding') || n.attrs['data-plain'] === true || n.tag === 'button';
    n.children.forEach((c) => scan(c, ex));
  };
  scan(root, false);
  return bad;
}

// Tooltip state machine, pure so it is unit-tested without a browser: which id is open.
export function tooltipReduce(open, ev) {
  switch (ev.type) {
    case 'toggle': return open === ev.id ? null : ev.id;
    case 'open': case 'click': return ev.id;
    case 'escape': case 'outside': case 'close': return null;
    default: return open;
  }
}

// Wires every .ev button under `root`: click/tap, hover and focus open, Escape and an
// outside click close. Returns a function that removes the document-level listeners.
export function wireTooltips(root, doc = document) {
  let open = null;
  const apply = () => {
    for (const b of root.querySelectorAll('.ev')) {
      const on = b.dataset.ev === open;
      b.setAttribute('aria-expanded', on ? 'true' : 'false');
      const tip = doc.getElementById(b.dataset.ev);
      if (tip) tip.hidden = !on;
    }
  };
  const send = (ev) => { open = tooltipReduce(open, ev); apply(); };
  for (const b of root.querySelectorAll('.ev')) {
    const id = b.dataset.ev;
    // Click is open-only: hover/focus already opened it, and a tap fires all three in a row.
    // Closing is Escape, blur, mouseleave or an outside click.
    b.addEventListener('click', (e) => { e.stopPropagation(); send({ type: 'click', id }); });
    b.addEventListener('mouseenter', () => send({ type: 'open', id }));
    // The bubble stays while the pointer is on the word or on the bubble itself (WCAG 1.4.13): leaving either gives a moment to reach the other.
    const tip = doc.getElementById(id);
    let timer = 0;
    const stay = () => clearTimeout(timer);
    const leave = () => { stay(); timer = setTimeout(() => { if (open === id) send({ type: 'close' }); }, 180); };
    b.addEventListener('mouseenter', stay);
    b.addEventListener('mouseleave', leave);
    if (tip) { tip.addEventListener('mouseenter', stay); tip.addEventListener('mouseleave', leave); }
    b.addEventListener('focus', () => send({ type: 'open', id }));
    b.addEventListener('blur', () => send({ type: 'close' }));
  }
  const onKey = (e) => { if (e.key === 'Escape') send({ type: 'escape' }); };
  const onDoc = () => send({ type: 'outside' });
  doc.addEventListener('keydown', onKey);
  doc.addEventListener('click', onDoc);
  return () => { doc.removeEventListener('keydown', onKey); doc.removeEventListener('click', onDoc); };
}

export { textOf };

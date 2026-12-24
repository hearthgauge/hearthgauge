// The instrument: a needle for the Estimated DPS, a green wedge for its range, a thin needle for the pinned
// version. Both needles leave the centre of the hub. The svg is built once and then only moved.
import { toDOM } from '../vdom.js';
import { t } from '../i18n.js';
import { h } from './ui.js';
import * as fmt from './format.js';

export const PIVOT = { x: 130, y: 124 };
const R = 96, SPAN = 58;

// The top of a scale with round numbers that holds every value: {max, step} with 4 or 5 major steps.
export function niceScale(...values) {
  const top = Math.max(1, ...values.filter((v) => Number.isFinite(v))) * 1.06;
  const mag = 10 ** Math.floor(Math.log10(top / 4));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => top / s <= 5);
  return { step, max: step * Math.ceil(top / step) };
}
export const angle = (v, max) => -SPAN + 2 * SPAN * Math.min(1, Math.max(0, v / max));
const point = (a, r) => [(PIVOT.x + r * Math.sin((a * Math.PI) / 180)).toFixed(2), (PIVOT.y - r * Math.cos((a * Math.PI) / 180)).toFixed(2)];
export function arc(a0, a1, r) {
  const [x0, y0] = point(a0, r), [x1, y1] = point(a1, r);
  return `M${x0} ${y0}A${r} ${r} 0 0 1 ${x1} ${y1}`;
}
const tick = (v) => (v >= 1000 ? fmt.short(v / 1000, 1) + 'k' : fmt.short(v, 1));

export function scaleMarks({ max, step }) {
  const out = [];
  const majors = Math.round(max / step);
  for (let i = 0; i <= majors * 5; i++) {
    const a = -SPAN + (i * 2 * SPAN) / (majors * 5), major = i % 5 === 0;
    const [x0, y0] = point(a, R), [x1, y1] = point(a, R + (major ? 8 : 4));
    out.push(h('line', { class: major ? 'tk major' : 'tk', x1: x0, y1: y0, x2: x1, y2: y1 }));
    if (major) {
      const [tx, ty] = point(a, R + 17);
      out.push(h('text', { class: 'tl', x: tx, y: ty, 'text-anchor': 'middle' }, tick((step * i) / 5)));
    }
  }
  return out;
}

export function gaugeShell() {
  const { x, y } = PIVOT;
  const needle = (cls, tip, extra) => h('g', { class: cls }, h('line', { x1: x, y1: y, x2: x, y2: y - tip }), extra || null);
  return h('svg', { class: 'gauge', viewBox: '0 0 260 140', role: 'img' },
    h('rect', { class: 'face', x: 1, y: 1, width: 258, height: 138, rx: 3 }),
    h('path', { class: 'band' }),
    h('path', { class: 'track', d: arc(-SPAN, SPAN, R) }),
    h('g', { class: 'marks' }),
    h('circle', { class: 'hub', cx: x, cy: y, r: 11 }),
    needle('ghost off', R - 3, h('text', { class: 'gl', x: x + 3, y: y - R + 24 }, 'A')),
    needle('needle', R + 3),
    h('circle', { class: 'pin', cx: x, cy: y, r: 3 }));
}

const EASE = (p) => 1 - (1 - p) ** 3;
export function createGauge(node, { win = globalThis.window, duration = 400 } = {}) {
  const svg = toDOM(gaugeShell(), node.ownerDocument);
  node.replaceChildren(svg);
  const q = (s) => svg.querySelector(s);
  const still = win && win.matchMedia ? win.matchMedia('(prefers-reduced-motion: reduce)') : null;
  let at = -SPAN, run = 0;
  const set = (a) => q('.needle').setAttribute('transform', `rotate(${a.toFixed(3)} ${PIVOT.x} ${PIVOT.y})`);
  set(at);

  function swing(to) {
    if (run) win.cancelAnimationFrame(run);
    if ((still && still.matches) || !win.requestAnimationFrame) { at = to; return set(to); }
    const from = at;
    let start = null;
    const step = (now) => {
      if (start === null) start = now;
      const p = Math.min(1, (now - start) / duration);
      at = from + (to - from) * EASE(p);
      set(at);
      run = p < 1 ? win.requestAnimationFrame(step) : 0;
    };
    run = win.requestAnimationFrame(step);
  }

  // {value, lo, hi}, pinned {value, label} or null
  return function paint(total, pinned) {
    const scale = niceScale(total.hi, total.value, pinned ? pinned.value : 0);
    q('.marks').replaceChildren(...scaleMarks(scale).map((n) => toDOM(n, node.ownerDocument, true)));
    q('.band').setAttribute('d', arc(angle(total.lo, scale.max), angle(Math.max(total.hi, total.lo), scale.max), R - 7));
    q('.ghost').classList.toggle('off', !pinned);
    if (pinned) {
      q('.ghost').setAttribute('transform', `rotate(${angle(pinned.value, scale.max).toFixed(3)} ${PIVOT.x} ${PIVOT.y})`);
      q('.gl').textContent = pinned.label;
    }
    svg.setAttribute('aria-label', t('desk.gauge', { value: fmt.dps(total.value), lo: fmt.dps(total.lo), hi: fmt.dps(total.hi) }) + (pinned ? ' ' + t('desk.gauge.pinned', { label: pinned.label, value: fmt.dps(pinned.value) }) : ''));
    swing(angle(total.value, scale.max));
  };
}

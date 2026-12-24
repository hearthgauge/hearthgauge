// Figures as the desk writes them. Every number on the page goes through here, so a unit, a rounding and a
// difference read the same everywhere. Pure: no DOM.
import { t } from '../i18n.js';

export const MINUS = '−';

export function num(v, digits = 0) {
  const n = Number(v) || 0;
  const s = Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return (n < 0 && /[1-9]/.test(s) ? MINUS : '') + s;
}

// Three significant digits (docs/bench.md "Words"): the Estimated DPS and its range.
export const sig3 = (v) => (v ? Number(Number(v).toPrecision(3)) : 0);
export const dps = (v) => num(sig3(v));

// A figure that may carry decimals: up to `max` of them, only when they say something.
export function short(v, max = 2) {
  const n = Number(v) || 0;
  for (let d = 0; d < max; d++) if (Math.abs(n - Number(n.toFixed(d))) < 1e-9) return num(n, d);
  return num(n, max);
}

export const withUnit = (text, unit) => (unit === '%' ? text + ' %' : text);
// A working as written, with its long decimals rounded for reading (the inspector keeps them).
export const tidy = (text) => String(text).replace(/ x /g, ' × ').replace(/\d[\d,]*\.\d{3,}/g, (m) => { const n = Number(m.replace(/,/g, '')); return num(n, n < 10 ? 3 : 1); });

export const value = (v, unit, max = 2) => withUnit(short(v, max), unit);

export const signed = (v, max = 0) => {
  const s = short(Math.abs(v), max);
  return (!/[1-9]/.test(s) ? '±' : v > 0 ? '+' : MINUS) + s;
};

// The range of the DPS in words; a range of nothing is said as such.
export const range = (lo, hi) => (sig3(lo) === sig3(hi) ? '' : t('desk.range', { lo: dps(lo), hi: dps(hi) }));

export const evidence = (letter) => (letter ? t('evidence.word.' + letter) : '');

// A share of a total: "59 %", "<1 %", "−36 %".
export function share(part, total) {
  if (!total) return '';
  const p = (part / total) * 100;
  if (p !== 0 && Math.abs(p) < 1) return (p < 0 ? MINUS : '') + '<1 %';
  return num(Math.round(p)) + ' %';
}

export const SAME_PCT = 0.3;     // docs/bench.md: differences under 0.3 % are "about the same"

// The change of a figure between two states. kind 'dps': points and percent; unit '%': percentage points
// ("+16 points", never "+16 %"); otherwise points of the figure. {dir: 'up'|'down'|'same', text, pct}
export function change(now, before, { unit = '', kind = '' } = {}) {
  const d = (Number(now) || 0) - (Number(before) || 0);
  const pct = before ? (d / Math.abs(before)) * 100 : null;
  const tiny = kind === 'dps' ? pct !== null && Math.abs(pct) < SAME_PCT : Math.abs(d) < 0.05;
  if (tiny) return { dir: 'same', text: t('desk.same'), pct };
  const dir = d > 0 ? 'up' : 'down';
  if (kind === 'dps') {
    const p = pct === null ? '' : ' (' + signed(pct, 1) + ' %)';
    // the difference of the two figures as written, so that they add up
    const abs = sig3(now) - sig3(before) || Math.round(d);
    return { dir, text: signed(abs) + p, pct };
  }
  const n = signed(d, Math.abs(d) < 10 ? 1 : 0);
  if (unit === '%') return { dir, text: t(Math.abs(d) === 1 ? 'desk.point' : 'desk.points', { n }), pct };
  return { dir, text: n, pct };
}

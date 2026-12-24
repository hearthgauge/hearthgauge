// The words of a Reaper range, apart from the drawing: the library table says them without loading a result.
import { t } from './i18n.js';
import { fmtSkull } from './evidence.js';

export const REAPER_MIN = 1;
export const REAPER_MAX = 10;

// A role whose skulls were never compared with player reports: low, middle or high part of the scale, because one skull would claim more than that.
export const coarse = (v) => (v < REAPER_MIN ? { lo: 0, hi: 0 } : v < 3.5 ? { lo: 1, hi: 3 } : v < 6.5 ? { lo: 4, hi: 6 } : { lo: 7, hi: 10 });

export function bandText(b) {
  if (b.mode === 'one') return fmtSkull(b.value);
  if ((b.mode === 'around' || b.below) && b.value < REAPER_MIN) return t('band.below', { min: fmtSkull(REAPER_MIN) });
  if (b.mode === 'around') return b.hi === REAPER_MAX ? t('band.from', { lo: fmtSkull(b.lo) }) : t('band.range', { lo: fmtSkull(b.lo), hi: fmtSkull(b.hi) });
  return t('band.range', { lo: fmtSkull(b.lo), hi: fmtSkull(b.hi) });
}

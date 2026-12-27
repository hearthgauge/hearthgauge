// What the library table and the start page say of one build: where its damage stands among builds of its style,
// whether it can open on the workbench (only a build whose file we hold) and, when not, why.
import { h } from './vdom.js';
import { t } from './i18n.js';
import { placeBuild, thirdsKey } from './placement.js';
import { dayText } from './dates.js';

// Which game data the figures of the library were worked out from (kb/meta.json): said on /kb and on a build page.
export function dataDate(el, meta) {
  if (el && meta && meta.data_update && meta.data_refreshed_on) el.textContent = t('lib.data', { update: meta.data_update, on: dayText(meta.data_refreshed_on) });
}

// How the build fights, in words. A caster that also lives by its weapon says so; it is still compared with the casters.
export const styleText = (row) => (row.mixed ? t('lib.mixed') : row.style_label || '');

// Where the build's damage stands: the same function, words and positions as its build page (placement.js).
export function miniNode(row, styles) {
  const d = row.figures && row.figures.damage;
  const none = (text) => h('span', { class: 'mini mini-none' }, text);
  if (!d) return none(row.style && row.figures ? t('lib.why.role') : '');
  const p = placeBuild(styles, row.style, d, row.figures.engine_version);
  if (p.status !== 'placed') return none(p.status === 'few' ? t('lib.few') : t('lib.unplaced'));
  const { lo, hi, x } = p.you;
  return h('span', { class: 'mini' }, h('svg', { viewBox: '0 0 100 20', preserveAspectRatio: 'none', 'aria-hidden': 'true', focusable: 'false' },
    h('line', { class: 'mini-axis', x1: 0, x2: 100, y1: 10, y2: 10 }),
    h('rect', { class: 'mini-range', x: lo.toFixed(1), width: Math.max(1, hi - lo).toFixed(1), y: 5, height: 10 }),
    h('line', { class: 'mini-mark', x1: x.toFixed(1), x2: x.toFixed(1), y1: 1, y2: 19 })),
    h('span', { class: 'mini-word' }, t(thirdsKey(p.thirds))));
}

// The workbench reads a build file: the library holds one for every build that comes from ddobuildhub, for no other.
export const canOpen = (row) => row.source_kind === 'ddobuildhub';
export const benchHref = (row) => '/bench?build=' + encodeURIComponent(row.id);
const WHY = { forum: 'lib.nofile.forum', gdoc: 'lib.nofile.gdoc', video: 'lib.nofile.video' };
export const whyNot = (row) => t(WHY[row.source_kind] || 'lib.nofile.other');

// Level and item names of the builds we hold a file for (web/data/library-builds.json). Absent: nothing is said.
export async function loadFacts(url = new URL('../data/library-builds.json', import.meta.url), fetchImpl = globalThis.fetch) {
  try {
    const res = await fetchImpl(url);
    return res.ok ? (await res.json()).builds || {} : {};
  } catch (e) { return {}; }
}

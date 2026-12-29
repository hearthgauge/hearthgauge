// The stored gear sets of the build's fighting style (web/data/gearsets-*.json).
import { t } from '../../i18n.js';
import { h, slotLabel } from '../ui.js';
import * as fmt from '../format.js';
import { btn, minLevel } from './item.js';
import { haveMark } from './mark.js';
import { load, rowsOf } from './data.js';
import { namesOf } from './model.js';
import { craftedNote, flagWords, setTitle } from './words.js';

// Those of the build's level first (a band that holds it, else the endgame ones), then the others.
export function orderSets(rows, level) {
  const near = (r) => (level >= r.levels[0] && level <= r.levels[1] ? 0 : r.kind === 'endgame' && level >= 29 ? 1 : 2);
  return [...rows].sort((a, b) => near(a) - near(b) || Number(b.current) - Number(a.current) || a.levels[0] - b.levels[0] || a.id.localeCompare(b.id));
}

// What a set gives on this build, once asked for: the figures now, with the set, and what the server warns of.
export function lookOf(now, then) {
  const row = (d, k) => (d.defence.rows.find((r) => r.key === k) || {}).ehp;
  const i = (then.warning_codes || []).indexOf('weapon_feats_do_not_apply');
  return { dps: [now.damage.total.value, then.damage.total.value], phys: [row(now, 'phys'), row(then, 'phys')], mag: [row(now, 'mag'), row(then, 'mag')], skull: now.defence.skull, warning: i < 0 ? '' : then.warnings[i] };
}
function lookView(look, id) {
  if (!look) return null;
  if (look.status !== 'done') return h('p', { class: look.status === 'error' ? 'down' : 'hint', role: 'status' }, look.status === 'error' ? look.error : t('desk.sl.sets.wait'));
  const part = (label, [a, b], kind) => (a && b !== undefined && b !== null ? h('span', null, label + ' ', h('b', { class: Math.abs(b / a - 1) * 100 < fmt.SAME_PCT ? 'same' : b > a ? 'up' : 'down' }, fmt.change(b, a, { kind }).text)) : null);
  return h('div', { class: 'res-m st-look', role: 'status', tabindex: '-1', 'data-k': 's-look:' + id },
    part(t('desk.dps'), look.dps, 'dps'), part(t('desk.ehp.phys', { skull: look.skull }), look.phys, 'dps'), part(t('desk.ehp.mag', { skull: look.skull }), look.mag, 'dps'),
    look.warning ? h('span', { class: 'down' }, look.warning) : null);
}

export function setsView(rows, level, own, open, missing, looks = {}, has = null) {
  return [
    h('p', { class: 'hint' }, t('desk.sl.sets.note', { level })),
    craftedNote(rows),
    h('ul', { class: 'stored' }, orderSets(rows, level).map((r) => {
      const over = (r.slots || []).filter((s) => (s.ml || 0) > level).length;
      const lacking = missing(r);
      return h('li', { class: 'st-set' },
        h('h4', null, setTitle(r)),
        (r.sets || []).length ? h('p', { class: 'res-m' }, r.sets.map((s) => h('span', { class: 'res-set', title: (s.bonuses || []).join('; ') }, t('desk.sl.sets.set', { name: s.name, n: s.pieces })))) : null,
        h('p', { class: 'hint' }, [r.reference ? t('desk.sl.sets.ref', { who: r.reference }) : '', over ? t('desk.sl.sets.over', { n: over, level }) : '', lacking ? t('desk.sl.sets.lacking', { n: lacking }) : '', r.current ? '' : t('desk.sl.sets.old')].filter(Boolean).join(' ')),
        flagWords(r.flags).map((f) => h('p', { class: 'hint' }, f)),
        lookView(looks[r.id], r.id),
        h('p', { class: 'row-b' }, looks[r.id] && looks[r.id].status !== 'error' ? null : btn('set-look', 'sl:' + r.id, t('desk.sl.sets.look'), { 'data-id': r.id, 'aria-label': t('desk.sl.sets.look.name', { title: setTitle(r) }) }), btn('set-put', 'sp:' + r.id, t('desk.sl.sets.put'), { 'data-id': r.id, 'data-nav': '1' }),
          btn('set-want', 'sw:' + r.id, t('desk.sl.want.set'), { 'data-id': r.id }),
          btn('set-open', 'so:' + r.id, t(open === r.id ? 'desk.sl.sets.hide' : 'desk.sl.sets.show'), { 'data-id': r.id, 'aria-expanded': open === r.id ? 'true' : 'false' })),
        open === r.id ? h('ul', { class: 'st-items' }, r.slots.map((s) => h('li', null, h('b', null, slotLabel(s.slot)), h('div', null, h('span', null, s.item, ' ', haveMark(has, s.item)),
          h('small', null, [minLevel(s.ml, s.item), (s.aug || []).join(', '), s.source ? [s.source.d, [].concat(s.source.p || []).join(', ')].filter(Boolean).join(' · ') : '', s.swap ? t('desk.sl.sets.swap', { level: s.swap.level, item: s.swap.item }) : ''].filter(Boolean).join(' · ')))))) : null,
        open === r.id && r.filigrees ? h('p', { class: 'hint' }, t('desk.sl.sets.fil') + ' ' + [...r.filigrees, ...(r.artifact_filigrees || [])].map((f) => f.n).join(', ')) : null);
    })),
  ];
}

// The pane: the sets of the style the build fights in, fetched when it changes. own: slot/own.js, once it is there; null while the rows are awaited.
export function stored(k, own) {
  const { S } = k, fighting = k.doc().build.engine.value;
  if (!S.stored || S.stored.fighting !== fighting) {
    const at = S.stored = { fighting, rows: null, failed: false };
    load('gearsets-index.json').then((i) => {
      const found = i.styles.find((x) => x.key === fighting);
      return found ? rowsOf(found.file) : [];
    }).then((rows) => { at.rows = rows; k.paint(); }, () => { at.failed = true; k.paint(); });
  }
  const { rows, failed } = S.stored;
  if (failed) return h('p', { class: 'hint' }, t('desk.sl.nodata'));
  if (!rows) return null;
  if (!rows.length) return h('p', { class: 'hint' }, t('desk.sl.sets.none'));
  const names = namesOf(S.own.list);
  return setsView(rows, S.level, S.own, S.open, (r) => own?.lacking(r, names, S.have), S.looks && S.looks.key === k.workKey() ? S.looks.of : {}, S.have);
}

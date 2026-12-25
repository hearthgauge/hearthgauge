// The filigrees: place by place, the sets they build, and the list to pick from. Pure views.
import { t } from '../../i18n.js';
import { h, mark, stateWord } from '../ui.js';
import { FIL_KEY } from './model.js';
import { btn } from './item.js';
import { haveMark } from './mark.js';

// The filigree sets of what is worn: pieces (one per different filigree) and the next tier.
// The pieces are those the engine counted (doc.gear.sets); before it has, one per different filigree of each list.
export function filigreeSets(gear, filByName, setByName, counted = []) {
  const worn = new Map();
  for (const list of [gear.weapon_filigrees, gear.artifact_filigrees]) {
    for (const name of new Set(list.map((f) => f.name))) {
      for (const s of (filByName.get(name) || {}).t || []) worn.set(s, (worn.get(s) || 0) + 1);
    }
  }
  return [...worn].map(([name, mine]) => {
    const live = counted.find((x) => x.name === name);
    const pieces = live ? live.pieces : mine;
    const tiers = (setByName.get(name) || {}).tiers || [];
    return { name, pieces, tiers, next: tiers.find((t) => t.c > pieces) || null };
  }).sort((a, b) => b.pieces - a.pieces || a.name.localeCompare(b.name));
}

// The filigrees: the places of the sentient weapon and of the minor artifact, and the sets they build.
export function filigreeView(doc, S, cat) {
  const limits = doc.gear.filigree_limits;
  const gear = S.gear;
  const place = (kind, i) => {
    const f = gear[FIL_KEY[kind]][i];
    const shown = doc.gear.filigrees.filter((x) => x.kind === kind)[i];
    const open = S.place && S.place.kind === kind && S.place.index === i;
    const row = f && cat && cat.fils && cat.fils.get(f.name);
    const n = t(kind === 'weapon' ? 'desk.sl.fil.weapon.n' : 'desk.sl.fil.artifact.n', { n: i + 1 });
    return h('li', { class: 'sock fil' + (open ? ' open' : '') },
      h('div', { class: 'sock-h' },
        h('span', { class: 'fil-i', 'aria-hidden': 'true' }, i + 1),
        h('div', { class: 'sock-t' }, h('b', null, f ? f.name : t('desk.socket.empty')),
          shown && f && shown.name === f.name ? shown.lines.map((l) => h('small', { class: 'ln-' + l.state }, mark(l.state), h('span', { class: 'vh' }, stateWord(l.state) + ': '), ' ' + l.text + (l.state === 'beaten' && l.by ? ' (' + t('desk.beaten.by', { by: l.by }) + ')' : ''))) : null),
        h('div', { class: 'sock-a' },
          f && (!row || (row.r || []).length) ? h('label', { class: 'tog' }, h('input', { type: 'checkbox', 'data-s': 'fil-rare', 'data-kind': kind, 'data-i': i, 'data-k': 'rare:' + kind + i, checked: f.rare, 'aria-label': t('desk.sl.fil.rare.of', { place: n }) }), h('span', null, t('desk.sl.fil.rare'))) : null,
          btn('fil-open', 'fo:' + kind + i, f ? t('desk.sl.change') : t('desk.sl.choose'), { 'data-kind': kind, 'data-i': i, 'aria-expanded': open ? 'true' : 'false', 'aria-label': (f ? t('desk.sl.change') : t('desk.sl.choose')) + ': ' + n }))),
      open ? h('div', { class: 'chooser', id: 'sl-chooser' },
        h('p', { class: 'row-b' },
          btn('fil-try', 'ft:' + kind + i, t('desk.sl.tryeach'), { 'data-kind': kind, 'data-i': i, 'aria-label': t('desk.sl.tryeach') + ': ' + n }),
          f ? btn('fil-remove', 'fr:' + kind + i, t('desk.sl.remove'), { 'data-kind': kind, 'data-i': i, 'aria-label': t('desk.sl.remove') + ': ' + f.name }) : null),
        h('label', { class: 'fl' }, h('span', null, t('desk.sl.fil.search')), h('input', { type: 'search', 'data-s': 'fil-q', 'data-k': 'filq', value: S.augQ, autocomplete: 'off' })),
        h('div', { class: 'chooser-r' })) : null);
  };
  const block = (kind, title) => {
    const worn = gear[FIL_KEY[kind]].length;
    const shown = Math.min(Math.max(worn + 1, 0), Math.max(limits[kind], worn));
    return h('section', null, h('h3', null, title, ' ', h('span', { class: 'hint' }, t('desk.sl.fil.count', { n: worn, max: limits[kind] }))),
      h('ul', { class: 'socks' }, Array.from({ length: shown }, (_, i) => place(kind, i))));
  };
  const sets = cat && cat.fils && cat.sets ? filigreeSets(gear, cat.fils, cat.sets, doc.gear.sets) : [];
  return h('div', { class: 'item' },
    h('div', null, block('weapon', t('desk.sl.fil.weapon')), block('artifact', t('desk.sl.fil.artifact'))),
    h('section', { class: 'item-side' }, h('h3', null, t('desk.sl.fil.sets')),
      sets.length ? sets.map((s) => {
        return h('div', { class: 'set' }, h('h4', null, s.name, ' ', h('span', { class: 'set-n' }, t('desk.sl.set.worn', { n: s.pieces }))),
          h('ul', { class: 'tiers' }, s.tiers.map((x) => {
            const on = x.c <= s.pieces;
            return h('li', { class: on ? 'on' : s.next === x ? 'next' : 'off' }, h('b', null, t('desk.sl.set.tier', { n: x.c })), h('span', null, x.e.join('; ')),
              h('em', null, on ? t('desk.sl.set.active') : s.next === x ? t('desk.sl.set.next', { n: x.c - s.pieces }) : t('desk.sl.set.missing', { n: x.c - s.pieces })));
          })));
      }) : h('p', { class: 'hint' }, t('desk.sl.fil.nosets'))));
}

export function filList(rows, q, taken) {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  return rows.filter((f) => !taken.has(f.n) && words.every((w) => [f.n, ...(f.t || []), ...(f.e || []), ...(f.r || [])].join(' | ').toLowerCase().includes(w)))
    .sort((a, b) => ((a.t || [])[0] || '').localeCompare((b.t || [])[0] || '') || a.n.localeCompare(b.n));
}
export function filResults(list, shown, has = null) {
  return [
    h('p', { class: 'hint', role: 'status' }, t('desk.sl.found', { n: list.length })),
    h('ul', { class: 'picks' }, list.slice(0, shown).map((f) => h('li', null, h('button', { type: 'button', class: 'pick', 'data-s': 'fil-put', 'data-name': f.n, 'data-k': 'fil:' + f.n, 'data-nav': '1' },
      h('b', null, f.n), haveMark(has, f.n), h('span', null, (f.e || []).join('; ')), h('small', null, [(f.t || []).join(', '), (f.r || []).length ? t('desk.sl.fil.rare.gives', { what: f.r.join('; ') }) : ''].filter(Boolean).join(' · ')))))),
    list.length > shown ? btn('more', 'more', t('desk.sl.more', { n: list.length - shown })) : null,
  ];
}

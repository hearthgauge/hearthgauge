// The row that chooses the life, build and gear set of an opened file, as plain nodes. contents: build.contents of the
// state document; wanted: work.pick, what was chosen (the document may still be the one before).
import { t } from '../../i18n.js';
import { h } from '../ui.js';

export function buildText(b) {
  return t('desk.pk.what', { race: b.race, classes: b.classes.map((c) => c.name + ' ' + c.levels).join(' / '), level: b.level });
}
const named = (name, kind, i) => name || t('desk.pk.' + kind, { n: i + 1 });
// no class in any level: nothing to price
export const emptyBuild = (b) => !(b.classes || []).length;
const marked = (text) => t('desk.pk.empty', { what: text });

// A life: its number, its name and what its first build with classes is.
function lifeText(life, i) {
  const who = life.name ? t('desk.pk.numbered', { n: i + 1, name: life.name }) : t('desk.pk.life', { n: i + 1 });
  const b = life.builds.find((x) => !emptyBuild(x));
  return b ? t('desk.pk.of', { who, what: buildText(b) }) : marked(who);
}

// The three places as they stand: the chosen one, else the one the document was priced for.
export function placeOf(contents, wanted) {
  const at = contents.pick, w = wanted || {};
  const life = w.life ?? at.life;
  const moved = life !== at.life;
  const build = w.build ?? (moved ? null : at.build);
  const sets = contents.gear_sets || [];
  const set = typeof w.gear_set === 'number' ? w.gear_set : sets.indexOf(w.gear_set ?? at.gear_set);
  return { life, build, set, stale: moved || build !== at.build };      // stale: the gear sets listed are of another build
}

// The pick after one of the three is changed. A life has its own builds, a build its own gear sets.
export function nextPick(contents, wanted, what, i) {
  const at = placeOf(contents, wanted);
  if (what === 'life') return { life: i };
  if (what === 'build') return { life: at.life, build: i };
  const sets = contents.gear_sets, name = sets[i];
  // two sets may share a name: the number then says which
  return { life: at.life, ...(at.build === null ? {} : { build: at.build }), gear_set: name && sets.indexOf(name) === sets.lastIndexOf(name) ? name : i };
}

// bare: the gear set on screen holds no item.
export function pickView(contents, wanted, { changes = false, elsewhere = false, bare = false } = {}) {
  if (!contents) return [];
  const at = placeOf(contents, wanted);
  const lives = contents.lives, builds = (lives[at.life] || lives[0]).builds, sets = contents.gear_sets || [];
  const select = (name, current, options, off = []) => h('label', { class: 'cond-f' }, h('span', null, t('desk.pk.label.' + name)),
    h('select', { 'data-pick': name, 'data-k': 'pk:' + name }, current === null || current < 0 ? h('option', { value: '', selected: true, disabled: true }, t('desk.computing')) : null,
      options.map((text, i) => h('option', { value: i, selected: i === current, disabled: off[i] && i !== current }, text))));
  return [h('section', { class: 'pk', 'aria-label': t('desk.pk.title') },
    h('h2', null, t('desk.pk.title')),
    lives.length > 1 ? select('life', at.life, lives.map(lifeText), lives.map((l) => l.builds.every(emptyBuild))) : null,
    builds.length > 1 ? select('build', at.build, builds.map((b, i) => (emptyBuild(b) ? marked(named(b.name, 'build', i)) : named(b.name, 'build', i) + ': ' + buildText(b))), builds.map(emptyBuild))
      : lives.length > 1 ? null : h('p', { class: 'pk-what' }, buildText(builds[0])),
    sets.length > 1 && !at.stale ? select('set', at.set, sets.map((s, i) => (bare && i === at.set ? marked(named(s, 'set', i)) : named(s, 'set', i)))) : null,
    changes ? h('p', { class: 'pk-note' }, t('desk.pk.drops')) : null,
    elsewhere ? h('p', { class: 'pk-note' }, t('desk.pk.report')) : null)];
}

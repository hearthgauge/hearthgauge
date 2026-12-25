// What the page /builds shows: which builds, in which order, and their rows. Pure views (vdom).
import { t } from '../i18n.js';
import { h } from '../vdom.js';
import { dayText } from '../dates.js';
import { dps, num } from '../desk/format.js';

export const SORTS = ['changed', 'name', 'dps', 'ehp', 'level'];
const NO_FOLDER = '\u0000';          // the filter value of "no folder": no folder can be named so (record.js)
export const ALL = '';
export const folderValue = (name) => name || NO_FOLDER;

export const folders = (metas) => [...new Set(metas.map((m) => m.folder).filter(Boolean))].sort((a, b) => a.localeCompare(b));

/** The builds that match, in the order asked. Every word of the search must be found somewhere in the row. */
export function shown(metas, { query = '', folder = ALL, sort = 'changed' } = {}) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const text = (m) => [m.name, m.folder, m.note, m.figures.race, m.figures.classes, m.figures.style].join(' ').toLowerCase();
  const list = metas.filter((m) => (folder === ALL || folderValue(m.folder) === folder) && words.every((w) => text(m).includes(w)));
  const by = {
    changed: (a, b) => b.changed - a.changed,
    name: (a, b) => a.name.localeCompare(b.name),
    dps: (a, b) => (b.figures.dps ?? -1) - (a.figures.dps ?? -1),
    ehp: (a, b) => (b.figures.ehp ?? -1) - (a.figures.ehp ?? -1),
    level: (a, b) => (b.figures.level ?? 0) - (a.figures.level ?? 0),
  }[sort] || ((a, b) => b.changed - a.changed);
  return list.sort((a, b) => by(a, b) || a.name.localeCompare(b.name));
}

export const day = (ms) => {
  const d = new Date(ms), two = (n) => String(n).padStart(2, '0');
  return dayText(`${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`);
};
/** The date; with the time today and yesterday, so that copies and the day's saves can be told apart. */
export function when(ms, now = Date.now()) {
  const d = new Date(ms), two = (n) => String(n).padStart(2, '0');
  const since = new Date(now);
  since.setHours(0, 0, 0, 0);
  since.setDate(since.getDate() - 1);
  return day(ms) + (ms >= since.getTime() ? `, ${two(d.getHours())}:${two(d.getMinutes())}` : '');
}
export const sizeText = (bytes) => (bytes < 1048576 ? Math.max(1, Math.round(bytes / 1024)) + ' KB' : (bytes / 1048576).toFixed(1) + ' MB');

const key = (act, id, label, aria, extra = {}) => h('button', { type: 'button', class: 'key', 'data-b': act, 'data-id': id, 'data-k': act + ':' + id, 'aria-label': aria, ...extra }, label);
const cell = (label, content, cls = '') => h('td', { class: cls, 'data-label': label }, content);

function editor(m, draft) {
  const field = (name, label, max) => h('label', { class: 'bl-f' }, label,
    h('input', { type: 'text', value: draft[name], maxlength: String(max), autocomplete: 'off', list: name === 'folder' ? 'bl-folders' : null, 'data-draft': name, 'data-k': name === 'name' ? 'edit-name:' + m.id : name + ':' + m.id }));
  return h('div', { class: 'bl-edit' }, field('name', t('builds.name'), 80), field('folder', t('builds.folder'), 40), field('note', t('builds.note'), 500),
    h('div', { class: 'bl-acts' }, key('save', m.id, t('builds.save')), key('cancel', m.id, t('builds.cancel'))));
}

export function row(m, { picked, editing, draft }) {
  const f = m.figures;
  const build = [f.race, f.classes, f.level ? t('builds.level', { n: f.level }) : ''].filter(Boolean).join(', ');
  return h('tr', { class: picked ? 'on' : '' },
    h('td', { class: 'bl-pick' }, h('label', null, h('input', { type: 'checkbox', checked: picked, 'data-pick': m.id, 'data-k': 'pick:' + m.id }), h('span', { class: 'vh' }, t('builds.select', { name: m.name })))),
    h('th', { scope: 'row' }, editing ? editor(m, draft) : [
      h('a', { class: 'link', href: '/bench?kept=' + m.id, 'data-k': 'open:' + m.id }, m.name),
      m.folder ? h('small', null, t('builds.in', { folder: m.folder })) : null,
      m.note ? h('small', { class: 'bl-note' }, m.note) : null]),
    cell(t('builds.col.build'), build),
    cell(t('builds.col.style'), f.style),
    cell(t('builds.col.dps'), f.dps === null ? '' : dps(f.dps), 'n'),
    cell(t('builds.col.ehp'), f.ehp === null ? '' : num(f.ehp), 'n'),
    cell(t('builds.col.changed'), when(m.changed), 'n'),
    h('td', { class: 'bl-acts' }, editing ? null : [
      key('edit', m.id, t('builds.edit'), t('builds.edit.aria', { name: m.name })),
      key('duplicate', m.id, t('builds.duplicate'), t('builds.duplicate.aria', { name: m.name })),
      key('delete', m.id, t('builds.delete'), t('builds.delete.aria', { name: m.name }))]));
}

export function table(list, { selected, editing, draft }) {
  const head = (k, cls = '') => h('th', { scope: 'col', class: cls }, t('builds.col.' + k));
  return h('div', { class: 'bl-scroll' }, h('table', { class: 'bl' },
    h('caption', { class: 'vh' }, t('builds.caption')),
    h('thead', null, h('tr', null, h('th', { scope: 'col' }, h('span', { class: 'vh' }, t('builds.col.pick'))), head('name'), head('build'), head('style'), head('dps', 'n'), head('ehp', 'n'), head('changed', 'n'),
      h('th', { scope: 'col' }, h('span', { class: 'vh' }, t('builds.col.acts'))))),
    h('tbody', null, list.map((m) => row(m, { picked: selected.has(m.id), editing: editing === m.id, draft })))));
}

// What can be done with the checked builds.
export function selection(count) {
  if (!count) return h('p', { class: 'hint' }, t('builds.pick.hint'));
  return h('div', { class: 'bl-sel' }, h('p', null, t(count === 1 ? 'builds.picked.one' : 'builds.picked.n', { n: count })),
    h('button', { type: 'button', class: 'key', 'data-b': 'compare', 'data-k': 'compare', disabled: count !== 2 }, t('builds.compare')),
    h('label', { class: 'bl-move' }, t('builds.move'), h('input', { type: 'text', maxlength: '40', autocomplete: 'off', list: 'bl-folders', 'data-k': 'move-to', id: 'bl-move-to' })),
    h('button', { type: 'button', class: 'key', 'data-b': 'move', 'data-k': 'move' }, t('builds.move.do')),
    h('button', { type: 'button', class: 'key', 'data-b': 'delete-picked', 'data-k': 'delete-picked' }, t('builds.delete')),
    h('button', { type: 'button', class: 'key', 'data-b': 'unpick', 'data-k': 'unpick' }, t('builds.unpick')));
}

export function report({ added, refused, file }) {
  if (file) return h('p', null, t('builds.import.file.' + file));
  return [h('p', null, t(added === 1 ? 'builds.import.added.one' : 'builds.import.added.n', { n: added })),
    refused.length ? [h('p', null, t(refused.length === 1 ? 'builds.import.refused.one' : 'builds.import.refused.n', { n: refused.length })),
      h('ul', { class: 'bl-refused' }, refused.map((r) => h('li', null, t('builds.import.entry', { n: r.index, name: r.name || t('builds.import.unnamed') }) + ' ' + t('builds.why.' + r.why))))] : null];
}

export const empty = () => h('div', { class: 'bl-empty' },
  h('p', null, t('builds.empty')),
  h('a', { class: 'key', href: '/bench', 'data-k': 'to-bench' }, t('builds.empty.do')),
  h('p', null, h('button', { type: 'button', class: 'link', 'data-b': 'import', 'data-k': 'import-empty' }, t('builds.empty.import'))));

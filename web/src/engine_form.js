// "Change": read the same file as another kind of build. A closed <details> next to "Read as ...": a list of the styles the service knows, one
// button. The first choice hands the decision back to the file. Pure view: onPick(engineId or '') does the work.
import { h } from './vdom.js';
import { t } from './i18n.js';
import { lookup } from './catalogue.js';

export function engineForm({ engines, current, onPick }) {
  const known = (engines || []).map((id) => ({ id, name: lookup('engine.' + id) })).filter((e) => e.name).sort((a, b) => a.name.localeCompare(b.name));
  if (known.length < 2) return null;
  return h('details', { class: 'more engine' }, h('summary', null, t('engine.change')),
    h('form', { class: 'engine-form', onsubmit: (e) => { e.preventDefault(); onPick(new FormData(e.target).get('engine') || ''); } },
      h('label', { for: 'engine-pick' }, t('engine.label')),
      h('select', { id: 'engine-pick', name: 'engine' }, h('option', { value: '' }, t('engine.auto')), known.map((e) => h('option', { value: e.id, selected: e.id === current }, e.name))),
      h('button', { type: 'submit', class: 'btn' }, t('engine.apply'))));
}

// The filters of a kind that take several values or show a count next to each choice. Counting is pure; the views are
// nodes of vdom.js and are refreshed in place, so that an open list keeps its place and the focus.
import { h, t } from './ui.js';
import { matches, words } from './find.js';

export const split = (v) => (v ? String(v).split('|').filter(Boolean) : []);

// For each filter that says what a row has (`get`): how many rows each choice would keep under the *other* filters and
// the text. One pass over the rows. A filter with `narrows` counts under itself too (its choices are added, not swapped).
export function countFacets(rows, filters, values, q) {
  const terms = words(q);
  const on = filters.filter((f) => values[f.key] !== undefined && values[f.key] !== '')
    .map((f) => ({ f, v: f.prep ? f.prep(values[f.key], values) : values[f.key] }));
  const facets = filters.filter((f) => f.get);
  const counts = Object.fromEntries(facets.map((f) => [f.facet || f.key, new Map()]));
  const tally = (f, r) => {
    const got = f.get(r);
    const map = counts[f.facet || f.key];
    if (Array.isArray(got)) {
      for (let i = 0; i < got.length; i++) if (got.indexOf(got[i]) === i) map.set(got[i], (map.get(got[i]) || 0) + 1);
    } else if (got !== undefined && got !== '') map.set(got, (map.get(got) || 0) + 1);
  };
  for (const r of rows) {
    if (terms.length && !matches(r._s, terms)) continue;
    let failed = null, fails = 0;
    for (const { f, v } of on) if (!f.test(r, v)) { failed = f; if (++fails > 1) break; }
    if (fails > 1) continue;
    for (const f of facets) if (!fails || (failed === f && !(f.narrows && f.narrows(values)))) tally(f, r);
  }
  return counts;
}

const n = (x) => x.toLocaleString('en-US');

// Several choices of one filter: a disclosure holding one box per choice.
export function multi(f, value) {
  const chosen = split(value);
  return h('details', { class: 'f f-multi' + (chosen.length ? ' on' : ''), 'data-multi-box': f.key },
    h('summary', { 'data-k': 'sum-' + f.key }, h('span', null, f.label), h('b', { 'data-chosen': '' }, chosen.length ? String(chosen.length) : t('data.any'))),
    h('fieldset', null, h('legend', { class: 'vh' }, f.label), f.options.map(([v, label]) => h('label', { class: 'opt-row', 'data-option': v },
      h('input', { type: 'checkbox', 'data-multi': f.key, value: v, checked: chosen.includes(v) ? true : null, 'data-k': 'm-' + f.key + v }),
      h('span', null, label), h('small', { 'data-facet': f.key, 'data-value': v })))));
}

// Puts the numbers (and what is chosen) on what is drawn. A choice that would keep no row is left out unless it is the one
// chosen. hidden(key, value): a choice that no longer applies.
export function paintCounts(box, counts, values, hidden) {
  for (const el of box.querySelectorAll('small[data-facet]')) {
    const c = (counts[el.dataset.facet] && counts[el.dataset.facet].get(el.dataset.value)) || 0;
    const row = el.parentElement;
    const text = n(c);
    if (el.textContent !== text) el.textContent = text;
    row.classList.toggle('none-left', !c);
    row.hidden = (!c && !split(values[el.dataset.facet]).includes(el.dataset.value)) || !!(hidden && hidden(el.dataset.facet, el.dataset.value));
  }
  for (const el of box.querySelectorAll('input[data-multi]')) el.checked = split(values[el.dataset.multi]).includes(el.value);
  for (const d of box.querySelectorAll('details[data-multi-box]')) {
    const chosen = split(values[d.dataset.multiBox]);
    d.classList.toggle('on', !!chosen.length);
    d.querySelector('[data-chosen]').textContent = chosen.length ? String(chosen.length) : t('data.any');
  }
  // a list of choices: the number after each name
  for (const el of box.querySelectorAll('select[data-filter],select[data-pick],datalist')) {
    const map = counts[el.dataset.facet || el.dataset.filter || el.dataset.pick];
    if (!map) continue;
    const chosen = el.tagName === 'DATALIST' ? values[el.dataset.facet] : el.value;
    for (const o of el.querySelectorAll('option')) {
      if (!o.value) continue;
      if (o.dataset.label === undefined) o.dataset.label = o.textContent;
      o.hidden = o.disabled = !map.get(o.value) && o.value !== chosen;
      const c = n(map.get(o.value) || 0);
      if (el.tagName === 'DATALIST') o.label = t('data.n.rows', { n: c });
      else {
        const text = `${o.dataset.label || o.value} (${c})`;
        if (o.textContent !== text) o.textContent = text;
      }
    }
  }
}

// Which game worlds are open, as far as our API knows.
import { h } from '../vdom.js';
import { fetchWorlds, forget } from './servers-data.js';

export function mount(node, ctx) {
  const t = (k, v) => ctx.t('tools.servers.' + k, v);
  let worlds = [], answered = false, busy = false;
  const state = (online) => (online === null ? 'unknown' : online ? 'online' : 'offline');
  const when = (date) => (date ? date.toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' }) : t('never'));
  const summary = () => (busy ? t('checking') : !answered ? t('noanswer')
    : worlds.length ? [true, false, null].map((v) => [state(v), worlds.filter((w) => w.online === v).length]).filter(([, n]) => n).map(([k, n]) => t('n.' + k, { n })).join(', ')
      : t('empty'));

  function draw() {
    ctx.put(node, [
      h('p', { class: 'summary' }, summary()),
      worlds.length ? h('table', { class: 'worlds' },
        h('thead', {}, h('tr', {}, ['world', 'region', 'status', 'checked'].map((k) => h('th', { scope: 'col' }, t(k))))),
        h('tbody', {}, worlds.map((w) => h('tr', {},
          h('th', { scope: 'row' }, w.name), h('td', {}, w.region),
          h('td', { class: 'is-' + state(w.online) }, h('span', { class: 'sign', 'aria-hidden': 'true' }), t(state(w.online))),
          h('td', {}, when(w.checked)))))) : null,
      h('div', {}, h('button', { type: 'button', class: 'key', 'data-k': 'check', 'aria-disabled': busy ? 'true' : null, onclick: check }, t('again'))),
    ]);
  }

  async function check(e) {
    if (busy) return;
    busy = true;
    draw();
    const found = await fetchWorlds(ctx.site);
    busy = false;
    answered = found !== null;
    worlds = found ?? forget(worlds);
    draw();
    if (e) ctx.say(summary());                              // only when the player asked
  }

  return check();
}

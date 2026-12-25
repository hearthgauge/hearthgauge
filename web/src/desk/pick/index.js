// Which life, build and gear set of the file: a row above the figures, only when build.contents says the file holds
// several. A choice applies at once and Undo takes it back. See ../README.md "Places".
import { t } from '../../i18n.js';
import { toHTML } from '../../vdom.js';
import { loadStyle, loadWords } from '../place.js';
import { buildText, nextPick, pickView, placeOf } from './view.js';

let ready = false, drawn = '';
let asOpened = null;      // {source, pick}: what the file had active, seen before anything was chosen

export function mount(node, ctx) {
  loadStyle(new URL('pick.css', import.meta.url));
  node.addEventListener('change', (e) => {
    const what = e.target.dataset.pick, contents = ctx.doc?.build.contents;
    if (!what || !contents) return;
    e.stopPropagation();
    const i = Number(e.target.value);
    ctx.store.setPick(nextPick(contents, ctx.store.work.pick, what === 'set' ? 'gear_set' : what, i));
    const life = contents.lives[placeOf(contents, ctx.store.work.pick).life];
    ctx.say(t('desk.pk.said', { what: what === 'build' ? buildText(life.builds[i]) : e.target.options[e.target.selectedIndex].textContent }));
  });
  loadWords('pick').then(() => { ready = true; update(node, ctx); }, () => {});
}

export function update(node, ctx) {
  if (!ready) return;
  const contents = ctx.doc && ctx.doc.build.contents;
  const work = ctx.store.work, source = ctx.store.source;
  if (contents && !work.pick && ctx.store.status === 'idle') asOpened = { source, pick: contents.pick };
  const known = asOpened && asOpened.source === source ? asOpened.pick : null;
  // /v1/report takes no pick: its parts describe what the file has active
  const elsewhere = !!work.pick && (!known || !contents || known.life !== contents.pick.life || known.build !== contents.pick.build || known.gear_set !== contents.pick.gear_set);
  const bare = !work.gear && ctx.store.status === 'idle' && !!ctx.doc && !ctx.doc.gear.slots.some((s) => s.item);
  const content = pickView(contents, work.pick, { changes: !!(work.gear || work.character), elsewhere, bare });
  const text = content.map(toHTML).join('');
  if (text === drawn) return;
  drawn = text;
  ctx.render(node, content);
}

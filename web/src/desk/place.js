// The places of the workbench that are not a tab: each is a module of its own folder, loaded with its words and its style
// sheet when first opened. A dialog takes the page until it is closed; a panel stays beside it, so that the build is
// watched while it works. See README.md for what a place receives.
import { extendDictionary, t } from '../i18n.js';
import { dps } from './format.js';

// name -> where it opens: a dialog, or the node of bench.html that holds its panel
const PLACES = {
  buffs: { title: 'desk.bf.title', load: () => import('./buffs/index.js') },
  improve: { title: 'desk.im.title', node: 'place-improve', load: () => import('./improve/index.js') },
};

const styled = new Set();
export function loadStyle(url) {
  if (styled.has(url.href)) return;
  styled.add(url.href);
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = url.href;
  document.head.append(link);
}
const worded = new Map();
export function loadWords(name) {
  if (!worded.has(name)) {
    worded.set(name, fetch(new URL(`../i18n/en.bench.${name}.json`, import.meta.url)).then((r) => { if (!r.ok) throw new Error('words'); return r.json(); })
      .then(extendDictionary).catch((e) => { worded.delete(name); throw e; }));
  }
  return worded.get(name);
}

const made = new Map();         // name -> {box, show()}

async function build(name, ctx) {
  const place = PLACES[name];
  loadStyle(new URL('place.css', import.meta.url));
  loadStyle(new URL(`${name}/${name}.css`, import.meta.url));
  const [mod] = await Promise.all([place.load(), loadWords(name)]);
  const panel = place.node && document.getElementById(place.node);
  const box = panel || document.body.appendChild(document.createElement('dialog'));
  box.className = 'place place-' + name;
  const head = document.createElement('div');
  head.className = 'place-h';
  const title = document.createElement('h2');
  title.id = 'place-title-' + name;
  title.tabIndex = -1;
  title.textContent = t(place.title);
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'key';
  close.textContent = t('desk.close');
  // a dialog covers the readout: it says the DPS itself, and what it was when the dialog opened
  const now = document.createElement('p');
  now.className = 'place-n';
  let was = null;
  const figure = () => {
    if (panel || !ctx.doc) return;
    const v = ctx.doc.damage.total.value;
    if (was === null) was = v;
    now.replaceChildren(t('desk.dps') + ' ', Object.assign(document.createElement('b'), { textContent: dps(v) }),
      dps(was) === dps(v) ? '' : ' ' + t('desk.place.was', { v: dps(was) }));
  };
  head.append(title, ...(panel ? [] : [now]), close);
  const body = document.createElement('div');
  body.className = 'place-b';
  box.replaceChildren(head, body);
  box.setAttribute('aria-labelledby', title.id);

  let opener = '';
  const shown = () => (panel ? !box.hidden : box.open);
  // drawn anew at every change of the build, only while it is on screen
  ctx.store.subscribe(() => { if (!shown()) return; figure(); mod.update?.(body, ctx); });
  const back = () => { const n = [...document.querySelectorAll(`[data-k="${CSS.escape(opener)}"]`)].find((x) => x.getClientRects().length); n?.focus(); };
  const shut = () => { if (panel) { box.hidden = true; back(); } else box.close(); };
  close.addEventListener('click', shut);
  if (panel) box.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); shut(); } });
  else box.addEventListener('close', back);
  let mounted = false;
  return () => {
    opener = document.activeElement?.getAttribute('data-k') || '';
    // on a phone the slot view hides the gear section the panel is in
    if (panel) { box.hidden = false; if (!box.getClientRects().length) ctx.closeSlot(); box.scrollIntoView({ block: 'nearest' }); } else if (!box.open) { was = null; figure(); box.showModal(); }
    if (!mounted) { mounted = true; mod.mount(body, ctx); } else mod.update?.(body, ctx);
    if (panel) title.focus({ preventScroll: true });
  };
}

// What stands by itself once a build is on screen: the key of My builds, and the row of a file that holds several builds.
export function start(ctx) {
  import('./keep/index.js').then((m) => m.mount(document.getElementById('keep-build'), ctx));
  let asked = false;
  const pick = () => {
    if (asked || !ctx.doc?.build.contents) return;
    asked = true;
    const node = document.getElementById('place-pick');
    import('./pick/index.js').then((m) => { m.mount(node, ctx); ctx.store.subscribe(() => m.update(node, ctx)); });
  };
  ctx.store.subscribe(pick);
  pick();
}

export async function openPlace(name, ctx) {
  if (!PLACES[name] || !ctx.doc) return;
  if (!made.has(name)) made.set(name, build(name, ctx).catch((e) => { made.delete(name); throw e; }));
  try { (await made.get(name))(); } catch (e) { ctx.say(t('desk.err.network')); }
}

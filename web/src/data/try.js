// "Try it on my build": the last build of this tab (kept by the workbench), with the chosen thing put on, then the
// workbench. The server is asked once for the gear as it is worn now; the change is the workbench's own (undo takes it off).
import { h, t, to } from './ui.js';
import { toDOM } from '../vdom.js';
import { createShelf } from '../desk/session.js';
import { library } from '../builds/store.js';
import { createClient } from '../desk/client.js';
import { canonGear, fullConditions, EMPTY_WORK } from '../desk/address.js';
import { tryItem, setFiligree } from '../desk/slot/gear.js';
import { augmentsWith } from '../desk/slot/change.js';
import { fits, ownChoices, FIL_KEY } from '../desk/slot/model.js';
import { setStagingToken } from '../api.js';
import { createPasses, resolveSiteKey } from '../pass.js';
import { allItems, slotName } from './k-items.js';
import { augmentLevel, augmentRows } from './k-gear.js';
import { load } from './load.js';

const EXAMPLE = { kind: 'example', id: 'sample-1' };
const shelf = () => createShelf((() => { try { return globalThis.sessionStorage; } catch (e) { return undefined; } })());

// Where the thing can go on the gear answered by the server. Pure. -> [{label, apply() -> gear}]
export function places(kind, row, doc, cat) {
  const gear = canonGear(doc.gear.value);
  const worn = doc.gear.slots;
  if (kind === 'gearsets') return [{ label: t('data.try.whole'), apply: () => canonGear(row.gear) }];
  if (kind === 'items') {
    const slots = [...new Set((row.s || []).flatMap((s) => (s === 'Ring' ? ['Ring1', 'Ring2'] : [s])))];
    const offRow = gear.slots.Weapon2 && cat.items.find((r) => r.n === gear.slots.Weapon2.item);
    return slots.map((slot) => ({ label: gear.slots[slot] ? t('data.try.over', { slot: slotName(slot), name: gear.slots[slot].item }) : t('data.try.empty', { slot: slotName(slot) }),
      apply: () => tryItem(gear, slot, row, cat.meta, cat.augs, offRow, cat.choices).gear }));
  }
  if (kind === 'augments') {
    const out = [];
    for (const d of worn) {
      (d.sockets || []).forEach((sock, i) => {
        const item = d.item && cat.items.find((r) => r.n === d.item);
        const mine = item ? ownChoices(item, cat.choices)[i] || [] : [];
        if (!sock.type || !(fits(row, { type: sock.type, choices: mine.map((r) => r.n) }))) return;
        out.push({ label: t('data.try.socket', { slot: slotName(d.slot), type: sock.type, name: sock.augment || t('data.try.nothing') }),
          apply: () => {
            const { dropped, ...next } = augmentsWith(d, (gear.slots[d.slot] || {}).augments, i, { name: row.n, level: null, socket: sock.type });
            return { ...gear, slots: { ...gear.slots, [d.slot]: next } };
          } });
      });
    }
    return out;
  }
  if (kind === 'filigrees') {
    return ['weapon', 'artifact'].flatMap((where) => {
      const has = gear[FIL_KEY[where]];
      const room = (doc.gear.filigree_limits || {})[where] ?? has.length;
      const label = t('data.fil.' + where);
      const out = has.map((f, i) => ({ label: t('data.try.filover', { where: label, n: i + 1, name: f.name }), apply: () => setFiligree(gear, where, i, { name: row.n, rare: f.rare }) }));
      if (has.length < room) out.unshift({ label: t('data.try.filadd', { where: label }), apply: () => setFiligree(gear, where, has.length, { name: row.n, rare: false }) });
      return out;
    });
  }
  return [];
}

let client = null, passes = null;
function service(site) {
  if (!client) {
    setStagingToken(site.stagingToken);
    passes = createPasses({ apiBase: site.apiBase, siteKey: resolveSiteKey(site, location.hostname), getContainer: () => document.getElementById('try-pass') });
    client = createClient({ apiBase: site.apiBase, passes });
  }
  return client;
}

export async function openTry(ctx, kind, row, dialog) {
  let held = shelf().last();
  const say = (...kids) => {
    const view = h('div', { class: 'try' }, h('div', { class: 'cmp-h' }, h('h2', { id: 'try-title' }, t(kind === 'gearsets' ? 'data.tryset' : 'data.try')), h('button', { type: 'button', class: 'key', 'data-act': 'try-close' }, t('data.close'))),
      h('p', { class: 'try-what' }, row.styleName ? row.styleName + ' · ' + row.aim : row.n), h('div', { id: 'try-pass' }), ...kids);
    dialog.replaceChildren(toDOM(view));
    dialog.onclick = (e) => { if (e.target.closest('[data-act="try-close"]')) dialog.close(); };
  };
  if (!dialog.open) dialog.showModal();

  async function go(source, work) {
    say(h('p', { role: 'status' }, t('data.try.reading')));
    try {
      const api = service(ctx.site);
      const [doc, items, augs, choices] = await Promise.all([
        api.send({ view: 'state', build: { kind: source.kind, id: source.id || '' }, gear: work.gear || null, conditions: fullConditions(work.conditions), ...(work.engine ? { engine: work.engine } : {}) }, source.bytes || null),
        kind === 'items' || kind === 'augments' ? allItems(ctx.meta) : [],
        kind === 'items' || kind === 'augments' ? augmentRows() : [],
        kind === 'items' || kind === 'augments' ? load('choices.json').then((d) => d.rows) : [],
      ]);
      const list = places(kind, row, doc, { meta: ctx.meta, items, augs: new Map(augs.map((a) => [a.n, a])), choices });
      const name = doc.build.name || t('data.try.unnamed');
      if (!list.length) return say(h('p', null, t('data.try.noplace', { name })));
      const need = kind === 'augments' ? augmentLevel(row) : kind === 'items' ? row.l || 0 : 0;
      const over = need > Number(doc.build.level) ? h('p', { class: 'try-over' }, t('data.try.over.level', { need, level: doc.build.level })) : null;
      say(h('p', null, t('data.try.on', { name })), over, h('ul', { class: 'try-list' }, list.map((p, i) => h('li', null, h('button', { type: 'button', class: 'key', 'data-place': String(i) }, p.label)))));
      dialog.querySelector('[data-place]')?.focus();
      dialog.onclick = (e) => {
        if (e.target.closest('[data-act="try-close"]')) return dialog.close();
        const b = e.target.closest('[data-place]');
        if (!b) return;
        const gear = canonGear(list[Number(b.dataset.place)].apply());
        const previous = held && source === held.source ? held : { versions: [], pin: 'A' };
        shelf().keep({ source, work: { ...EMPTY_WORK, ...work, gear }, versions: previous.versions, pin: previous.pin });
        location.assign('/bench');
      };
    } catch (e) {
      say(h('p', { role: 'alert' }, (e && e.message && e.code !== 'network' ? e.message + ' ' : '') + t('data.try.failed')), h('p', null, to('/bench', t('data.try.bench'))));
    }
  }
  if (held) return go(held.source, held.work || EMPTY_WORK);
  // none in this tab: those kept in this browser, the latest first (a browser without storage keeps none)
  const kept = (await library.list().catch(() => [])).slice(0, 6);
  say(h('p', null, t('data.try.nobuild')),
    kept.length ? h('ul', { class: 'try-list' }, kept.map((m) => h('li', null, h('button', { type: 'button', class: 'key', 'data-kept': m.id }, t('data.try.on.kept', { name: m.name }))))) : null,
    h('p', { class: 'try-actions' }, h('button', { type: 'button', class: 'key main', 'data-example': '' }, t('data.try.example')), h('a', { class: 'key', href: '/bench' }, t('data.try.open'))));
  dialog.onclick = async (e) => {
    if (e.target.closest('[data-act="try-close"]')) return dialog.close();
    if (e.target.closest('[data-example]')) return go(EXAMPLE, EMPTY_WORK);
    const b = e.target.closest('[data-kept]');
    const record = b && await library.get(b.dataset.kept).catch(() => null);
    if (!record) return;
    held = { source: { ...record.source, keptId: record.id }, versions: record.versions, pin: record.pin };
    go(held.source, record.work);
  };
}

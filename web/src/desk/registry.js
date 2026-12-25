// A tab is one module: it calls registerTab({key, label, mount(node, ctx), update(ctx)}). See README.md.
const tabs = new Map();
export const ORDER = ['overview', 'character', 'damage', 'fight', 'slot', 'stats', 'survival', 'leveling', 'rules', 'assumptions', 'compare'];

// label: a dictionary key, or plain text. Registering a key again replaces the tab and keeps its place.
export function registerTab(tab) {
  if (!tab || typeof tab.key !== 'string' || !/^[a-z][a-z0-9-]*$/.test(tab.key)) throw new Error('registerTab: a tab needs a lower-case key');
  if (typeof tab.label !== 'string' || typeof tab.mount !== 'function') throw new Error(`registerTab: tab ${tab.key} needs a label and mount(node, ctx)`);
  tabs.set(tab.key, tab);
  return tab;
}

// A tab whose module is loaded when it is first shown, so that it weighs nothing before that. The module calls
// registerTab with the same key, and the page mounts it in place of this one.
export function lazyTab(key, load) {
  return registerTab({
    key, label: 'desk.tab.' + key,
    mount(node, ctx) { load().then(() => ctx.refresh(), () => { node.textContent = ctx.t('desk.err.network'); }); },
  });
}

const place = (key) => { const i = ORDER.indexOf(key); return i < 0 ? ORDER.length : i; };
export const listTabs = () => [...tabs.values()].sort((a, b) => place(a.key) - place(b.key));
export const getTab = (key) => tabs.get(key) || null;
export function clearTabs() { tabs.clear(); }

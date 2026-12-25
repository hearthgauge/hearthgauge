// Does the player own an item? For any part of the site: it waits for the list kept by /tools?t=items (store.js).
//
//   const mine = await ownership();
//   mine.any                 // false: nothing was imported, so "not owned" says nothing about the player
//   mine.has(name)           // true when some character or shared bank holds it
//   mine.names()             // the names of web/data held, once each: e.g. the "only" of view "rank"
//   await owns(name)         // one question
import { owned } from './store.js';

export async function ownership(store = owned) {
  await store.ready();
  const list = store.list();
  return {
    any: list.length > 0,
    has: (name) => store.has(name),
    where: (name) => store.where(name),
    names: () => [...new Set(store.list().map((e) => e.as || e.name))],
  };
}
export const owns = async (name, store = owned) => (await ownership(store)).has(name);

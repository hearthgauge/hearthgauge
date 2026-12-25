// "Add to the shopping list", for any part of the site: on top of store.js, with what the player owns left out.
//
//   const out = await want(['Item A', 'Item B'], 'Workbench');
//   // {added, owned, saved, list: {id, name}}: added = names new to the list, owned = names left out because held
//
// names: one name, a list of names or of {name, n}. options: keepOwned (add them all the same), list (its name),
// storage and items (tests).
import { ownership } from '../owned/has.js';
import { add } from './store.js';

export async function want(names, from = '', { keepOwned = false, list, storage, items } = {}) {
  const mine = await ownership(items);
  const all = (Array.isArray(names) ? names : [names]).filter((x) => typeof (x?.name ?? x) === 'string' && (x?.name ?? x).trim());
  const left = keepOwned ? all : all.filter((x) => !mine.has(x.name ?? x));
  const out = add(left, from, { list, store: storage });
  return { ...out, owned: all.length - left.length };
}

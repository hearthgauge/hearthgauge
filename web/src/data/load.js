// web/data, fetched when first needed, once. A file that is not there says so with `missing`.
import { fold } from './find.js';

const BASE = new URL('../../data/', import.meta.url);
const files = new Map();

export function load(name) {
  let p = files.get(name);
  if (!p) {
    p = fetch(new URL(name, BASE)).then((r) => {
      if (!r.ok) throw Object.assign(new Error('data ' + r.status), { missing: r.status === 404 });
      return r.json();
    });
    p.catch(() => files.delete(name));
    files.set(name, p);
  }
  return p;
}

// Rows with their searchable text. `text` gives what besides the name is searched.
const done = new WeakSet();
export async function rows(name, text) {
  const d = await load(name);
  const list = d.rows;
  if (!done.has(list)) {
    for (const r of list) r._s = fold([r.n, ...(text ? text(r) : [])].join(' '));
    done.add(list);
  }
  return list;
}
// A reference kind written in one file or several (ref-feats.json lists its parts).
export async function refRows(name, text) {
  const head = await load(`ref-${name}.json`);
  if (!head.files) return rows(`ref-${name}.json`, text);
  return (await Promise.all(head.files.map((f) => rows(f.file, text)))).flat();
}

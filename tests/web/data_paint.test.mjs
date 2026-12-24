// Every kind of the Game data page is painted from the files it reads: its view, or its table and each row's detail.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { extendDictionary } from '../../web/src/i18n.js';
import { toHTML } from '../../web/src/vdom.js';

const web = new URL('../../web/', import.meta.url);
const json = (p) => JSON.parse(readFileSync(new URL(p, web)));
globalThis.fetch = async (url) => ({ ok: existsSync(url), status: existsSync(url) ? 200 : 404, json: async () => JSON.parse(readFileSync(url)) });
for (const f of ['en.json', 'en.data.json']) extendDictionary(json('src/i18n/' + f));

const html = (v) => (Array.isArray(v) ? v.flat(8).filter(Boolean).map(html).join('') : v === null || v === undefined || v === false ? '' : typeof v === 'object' ? toHTML(v) : String(v));
const bad = /\bundefined\b|\bNaN\b|\[object |Minimum level 0\b|>data\.[a-z]/;
const state = { k: '', filters: {}, q: '', sort: '', cols: [], cmp: [], id: '', e: '' };

test('every kind of the data page paints, with no hole in its words', { skip: !existsSync(new URL('data/meta.json', web)) }, async () => {
  const { KINDS, loadKind } = await import('../../web/src/data/kinds.js');
  const ctx = { meta: json('data/meta.json'), ref: json('data/ref-index.json'), gearsets: json('data/gearsets-index.json'), compared: () => false };
  for (const { key } of KINDS) {
    const kind = await loadKind(key);
    const check = (what, v) => { const s = html(v); assert.doesNotMatch(s, bad, `${key}: ${what}: ${s.slice(Math.max(0, s.search(bad) - 80), s.search(bad) + 80)}`); };
    if (kind.view) { check('view', await kind.view(ctx)); continue; }
    const at = { ...state, k: key, filters: { ...(kind.defaults || {}) } };
    const rows = await kind.rows(ctx, at);
    assert.ok(rows.length, key);
    kind.filters(ctx, rows, at);
    const columns = kind.columns(ctx, at);
    // a tree takes the place of the table: each tree with each of its enhancements
    const step = key === 'items' || key === 'monsters' ? 7 : 1;
    for (let i = 0; i < rows.length; i += step) {
      const r = rows[i];
      check('row ' + (r.n || r.id), columns.map((c) => (c.cell ? c.cell(r) : c.val(r))).concat(columns[0].sub ? columns[0].sub(r) : ''));
      if (kind.page) {
        const tree = json('data/' + r.file);
        for (const e of tree.rows) { const p = await kind.page(r, ctx, { ...at, e: e.n }); check(e.n, [p.title, p.sub, p.main, p.detail.body]); }
      } else { const d = await kind.detail(r, ctx); check('detail ' + (r.n || r.id), [d.title, d.sub, d.body]); }
    }
  }
});

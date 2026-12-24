// The Game data page itself: its words, its weight and the rules every module of it keeps.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const web = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'web');
const read = (p) => readFileSync(p, 'utf8');
const gz = (p) => gzipSync(readFileSync(p), { level: 9 }).length;
const own = readdirSync(join(web, 'src/data')).map((n) => join(web, 'src/data', n));

// what the page loads before anything is asked for: static imports only
function modules(entry, seen = new Set()) {
  if (seen.has(entry)) return seen;
  seen.add(entry);
  for (const m of read(entry).matchAll(/^import\s+(?:[^'"]*?from\s+)?['"](\.[^'"]+)['"]/gm)) modules(resolve(dirname(entry), m[1]), seen);
  return seen;
}

test('every word the page asks for is in the dictionaries', () => {
  const en = Object.assign({}, ...['en.json', 'en.data.json'].map((n) => JSON.parse(read(join(web, 'src/i18n', n)))));
  for (const p of own) for (const [, key] of read(p).matchAll(/'((?:data|nav)\.[\w.]*\w)'/g)) if (key !== 'data.json') assert.ok(key in en, `${p}: ${key}`);
  for (const [, key] of read(join(web, 'data.html')).matchAll(/data-i18n(?:-aria)?="([^"]+)"/g)) assert.ok(key in en, key);
});

test('every kind has its name, its line and its link without JavaScript', async () => {
  const { KINDS } = await import('../../web/src/data/kinds.js');
  const en = JSON.parse(read(join(web, 'src/i18n/en.data.json')));
  const html = read(join(web, 'data.html'));
  for (const { key } of KINDS) {
    assert.ok(en['data.kind.' + key] && en['data.about.' + key], key);
    assert.ok(html.includes(`href="/data?k=${key}"`), key);
  }
});

test('words never shown', () => {
  const words = Object.values(JSON.parse(read(join(web, 'src/i18n/en.data.json')))).join('\n') + read(join(web, 'data.html')).replace(/<!--.*?-->/gs, '');
  assert.doesNotMatch(words, /\b(best|optimal|perfect|accurate|validated|calibrated|measured|gate|tier list)\b|model units|#1\b/i);
});

test('no inline style, no markup from data, no eval, no localStorage', () => {
  for (const p of own) {
    const code = read(p).replace(/\/\/.*$/gm, '');
    assert.doesNotMatch(code, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|localStorage|\.style\b|style:\s*['"`]|setAttribute\(\s*['"]style/, p);
  }
  assert.doesNotMatch(read(join(web, 'data.html')), /\sstyle=|<style|\son\w+=/);
});

test('weight: the page script under 30 KB gzip, everything else fetched when needed', () => {
  const first = [...modules(join(web, 'src/data/app.js'))];
  const size = first.reduce((s, p) => s + gz(p), 0);
  console.log(`data script ${size} B gzip in ${first.length} modules`);
  assert.ok(size < 30 * 1024, `script ${size}`);
  assert.ok(!first.some((p) => /k-|try\.js|tray\.js/.test(p)), 'a kind or a dialog is loaded before it is asked for');
});

test('the data the page asks for is there when the copy has it', { skip: !existsSync(join(web, 'data/meta.json')) }, async () => {
  const { KINDS } = await import('../../web/src/data/kinds.js');
  const json = (n) => JSON.parse(read(join(web, 'data', n)));
  const m = { meta: json('meta.json'), ref: json('ref-index.json'), gearsets: json('gearsets-index.json') };
  for (const k of KINDS) assert.notEqual(k.count(m), undefined, k.key);
  for (const f of ['augments.json', 'filigrees.json', 'sets.json', 'choices.json', 'ref-trees-index.json', 'ref-reaper.json', 'ref-updates.json', 'ref-monsters.json']) assert.ok(existsSync(join(web, 'data', f)), f);
});

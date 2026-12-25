// The workbench page itself: its words, its weight and the rules every module of it keeps.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const web = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'web');
const read = (p) => readFileSync(p, 'utf8');
const gz = (p) => gzipSync(readFileSync(p), { level: 9 }).length;
const walk = (d) => readdirSync(d).flatMap((n) => (statSync(join(d, n)).isDirectory() ? walk(join(d, n)) : [join(d, n)]));
const desk = walk(join(web, 'src/desk')).filter((p) => p.endsWith('.js'));

// every module the page loads, following its imports
function modules(entry, seen = new Set()) {
  if (seen.has(entry)) return seen;
  seen.add(entry);
  for (const m of read(entry).matchAll(/^import\s+(?:[^'"]*?from\s+)?['"](\.[^'"]+)['"]/gm)) modules(resolve(dirname(entry), m[1]), seen);
  return seen;
}

test('every key the desk asks for is in its words', () => {
  // a tab may keep its words in a file of its own (en.bench.<name>.json), loaded with it
  const files = readdirSync(join(web, 'src/i18n')).filter((n) => /^en\.bench(\.[\w-]+)?\.json$/.test(n));
  const en = Object.assign({}, ...['en.json', ...files].map((n) => JSON.parse(read(join(web, 'src/i18n', n)))));
  for (const p of desk) for (const [, key] of read(p).matchAll(/'(desk\.[\w.]*\w)'/g)) assert.ok(key in en, `${p}: ${key}`);
  for (const [, key] of read(join(web, 'bench.html')).matchAll(/data-i18n(?:-aria)?="([^"]+)"/g)) assert.ok(key in en, key);
});

test('no word of the desk repeats a key of the page: the merge would refuse the whole file', () => {
  const files = ['en.json', 'en.build.json', 'en.kb.json', ...readdirSync(join(web, 'src/i18n')).filter((n) => /^en\.bench(\.[\w-]+)?\.json$/.test(n))];
  const seen = new Set();
  for (const f of files) for (const key of Object.keys(JSON.parse(read(join(web, 'src/i18n', f))))) {
    assert.ok(!seen.has(key), `${f}: ${key}`);
    seen.add(key);
  }
});

test('no inline style, no markup from data, no eval, no localStorage', () => {
  for (const p of desk) {
    const code = read(p).replace(/\/\/.*$/gm, '');
    assert.doesNotMatch(code, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|localStorage|\.style\b|style:\s*['"`]|setAttribute\(\s*['"]style/, p);
  }
});

test('weight: the script of the page under 45 KB gzip, its first load under 200 KB without the font', () => {
  const js = [...modules(join(web, 'src/desk/app.js'))];
  const script = js.reduce((s, p) => s + gz(p), 0);
  assert.ok(script < 45 * 1024, `script ${script}`);
  const rest = ['bench.html', 'src/desk.css', 'src/shell.css', 'src/i18n/en.json', 'src/i18n/en.build.json', 'src/i18n/en.kb.json', 'src/i18n/en.bench.json', 'config/site.json', 'config/policy.json', 'src/samples/index.json'];
  const all = script + rest.reduce((s, f) => s + gz(join(web, f)), 0);
  assert.ok(all < 200 * 1024, `first load ${all}`);
  console.log(`desk script ${script} B gzip, first load ${all} B gzip`);
});

test('the slot view at the top of a phone page is not covered by the folded bar', () => {
  // the figures are hidden there, so their box says nothing: only a header scrolled past brings the bar
  assert.match(read(join(web, 'src/desk/fold.js')), /master\.getClientRects\(\)\.length \? master\.getBoundingClientRect\(\)\.bottom <= height\(\) : top\.getBoundingClientRect\(\)\.bottom <= 0/);
});

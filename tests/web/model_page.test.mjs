// web/model.html (/model): it replaces Method, Calibration and Sources. Their content, anchors and addresses stay; the page reads without
// JavaScript; its scripts stay small and write no markup from data.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync, readdirSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const WORDS = /\b(best|optimal|perfect|accurate|validated|calibrated|model units|gate|tier list)\b|#1\b/i;
const web = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'web');
const read = (p) => readFileSync(join(web, p), 'utf8');
const html = read('model.html');
const text = html.replace(/<head>[\s\S]*?<\/head>/, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;/g, "'").replace(/\s+/g, ' ');

test('the former pages are gone and their addresses lead here', () => {
  for (const name of ['method', 'calibration', 'sources']) assert.ok(!existsSync(join(web, name + '.html')), name);
  const rules = read('_redirects').split('\n').filter((l) => l && !l.startsWith('#')).map((l) => l.split(/\s+/));
  assert.deepEqual(rules.filter((r) => ['/method', '/calibration', '/sources'].includes(r[0])), [['/method', '/model', '301'], ['/calibration', '/model#checks', '301'], ['/sources', '/model#sources', '301']]);
});

test('the anchors of the former pages still exist, once each', () => {
  const ids = [...html.matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]);
  assert.equal(new Set(ids).size, ids.length, ids.filter((x, i) => ids.indexOf(x) !== i).join());
  for (const id of ['verdict', 'what-it-does', 'how-to-export', 'faq', 'data', 'wrong-number',
    'the-short-version', 'what-was-compared', 'the-limit', 'what-this-means-on-the-site', 'what-we-keep-and-what-we-do-not', 'source-by-source',
    'dates-and-updates', 'evidence-letters', 'if-you-are-an-author']) assert.ok(ids.includes(id), id);
  for (const m of html.matchAll(/href="#([^"]+)"/g)) assert.ok(ids.includes(m[1]), 'no target for #' + m[1]);
});

test('without JavaScript it says how the figure is made, how far it was compared, and where facts come from', () => {
  for (const want of [/from about 1\.7 to 18 times lower/, /Average damage of one weapon swing/, /Damage of one spell cast/, /Effective hit points/, /Score of one level/,
    /8 of 455 values matched/, /We do not copy pages/, /ddobuildhub/, /self-reported/, /Something looks wrong\?/, /github\.com\/hearthgauge\/hearthgauge/]) assert.match(text, want);
});

test('no forbidden word, no "Measured", no claim of calibration', () => {
  for (const t of [text, read('src/i18n/en.model.json')]) {
    assert.doesNotMatch(t, WORDS);
    assert.doesNotMatch(t, /\bMeasured\b/);
  }
});

test('the markup keeps the content security policy and the tables scroll in their own region', () => {
  assert.doesNotMatch(html, /<style|\sstyle=|\son[a-z]+=|<script(?![^>]*\bsrc=)/);
  assert.equal(html.split('<table').length - 1, [...html.matchAll(/<div class="scroll" tabindex="0" role="region" aria-label="[^"]+"><table/g)].length);
});

test('the scripts write no markup from data and stay under 30 KB gzip with what they load', () => {
  const files = readdirSync(join(web, 'src/model')).filter((f) => f.endsWith('.js')).map((f) => 'src/model/' + f);
  for (const f of files) assert.doesNotMatch(read(f), /innerHTML|insertAdjacentHTML|\beval\(|new Function|setAttribute\(\s*['"]style/, f);
  const all = new Set();
  const visit = (f) => {
    if (all.has(f)) return;
    all.add(f);
    for (const m of read(f).matchAll(/(?:from|import)\s*\(?\s*'(\.[^']+)'/g)) visit(join(dirname(f), m[1]));
  };
  visit('src/model/page.js');
  const size = [...all].reduce((n, f) => n + gzipSync(read(f)).length, 0);
  assert.ok(size < 30 * 1024, `${size} bytes`);
});

// One header for every page: shell.css places it, and no page style sheet moves the logo or the places of a page that
// has the shared header (data-shell). The workbench has its own header and may only address that one.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';

const web = new URL('../../web/', import.meta.url);
const read = (p) => readFileSync(new URL(p, web), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');

test('the header sets its own type and spacing, whatever the body of a page says', () => {
  const shell = read('src/shell.css');
  assert.match(shell, /\.top\{font-size:14px;line-height:1\.35;/);
  assert.match(shell, /\.top \.brand\{margin:0\}/);
  assert.match(shell, /html\{scrollbar-gutter:stable\}/);
  assert.match(shell, /\.top\[data-shell\] \.places\{display:flex\}/);
});

test('no page style sheet writes its own version of the shared header', () => {
  for (const name of readdirSync(new URL('src/', web)).filter((n) => n.endsWith('.css') && n !== 'shell.css' && n !== 'desk.css'))
    assert.doesNotMatch(read('src/' + name), /(^|[},])[^{}]*\.(top|brand|places)\b[^{}]*\{/m, name);
});

test('every page but the workbench carries the shared header, the same', () => {
  const pages = readdirSync(web).filter((n) => n.endsWith('.html') && n !== 'bench.html');
  const strip = (h) => h.replace(' aria-current="page"', '');
  const headers = new Set(pages.map((n) => strip((readFileSync(new URL(n, web), 'utf8').match(/<header[\s\S]*?<\/header>/) || [n])[0])));
  assert.equal(headers.size, 1);
});

test('on a phone every place is in sight: the places wrap, nothing scrolls or fades', () => {
  const shell = read('src/shell.css');
  assert.match(shell, /\.places\{margin-left:auto;flex-wrap:wrap\}/);
  assert.doesNotMatch(shell, /nowrap;justify-content|mask-image|\.places[^{}]*\{[^{}]*overflow/);
});

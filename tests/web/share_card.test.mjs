import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { setup, fixture, ctx } from './helpers.mjs';
import { adaptReport } from '../../web/src/adapter.js';
import { renderSharePanel, forumText } from '../../web/src/share.js';
import { toHTML } from '../../web/src/vdom.js';

setup();
const vm = adaptReport(fixture('melee_c'));
const base = { ...ctx(), vm, origin: 'https://example.invalid', notice: 'Notice from policy.' };
const src = readFileSync(fileURLToPath(new URL('../../web/src/share.js', import.meta.url)), 'utf8');

test('share card offers copy link and forum text, nothing else', () => {
  const html = toHTML(renderSharePanel({ ...base, canShare: true, resultId: 'h1' }));
  assert.match(html, /data-act="copy-link"/);
  assert.match(html, /data-act="copy-forum"/);
  assert.equal((html.match(/data-act=/g) || []).length, 2);
  assert.match(html, /Notice from policy\./);
  assert.doesNotMatch(html, /canvas|download|<img|offline/i);
  assert.doesNotMatch(src.replace(/\/\/.*$/gm, ''), /canvas|toBlob|toDataURL|CompressionStream|offline/i);   // no PNG card, no fragment link in v1
});

test('on a permalink the card copies the link already known, no share call', () => {
  const link = 'https://example.invalid/r/abcdefghijkl';
  const html = toHTML(renderSharePanel({ ...base, canShare: false, shareLink: link }));
  assert.match(html, /data-act="copy-existing"/);
  assert.doesNotMatch(html, /data-act="copy-link"/);
  assert.ok(html.includes(link), 'forum text ends with the link');
  assert.equal(forumText(vm, link, base).split('\n').at(-1), link);
});

test('a result that cannot be shared (a sample) offers the forum text only', () => {
  const html = toHTML(renderSharePanel({ ...base, canShare: false }));
  assert.match(html, /data-act="copy-forum"/);
  assert.doesNotMatch(html, /copy-link|copy-existing/);
});

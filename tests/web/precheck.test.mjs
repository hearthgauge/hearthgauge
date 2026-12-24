// The importer takes a file only: the extension, size and encoding checks, and the one error text a 422 link_not_supported can still show
// (a file whose content is a link). The "paste a link" field of the first release is gone: its functions and texts went with it.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { setup, en } from './helpers.mjs';
import * as precheckModule from '../../web/src/precheck.js';
import { precheck, precheckSize, MAX_BYTES } from '../../web/src/precheck.js';
import { errorView, ERROR_CODES } from '../../web/src/errors.js';

setup();
const TEXT = 'Hearthgauge reads the .DDOBuild file, not a link. In DDO Builder choose File, then Save, and drop the saved file here.';

test('a link-like file name is refused by the extension check; a DDOBuild name passes', () => {
  assert.deepEqual(precheck('https://example.invalid/x', new Uint8Array([60])), { key: 'check.extension' });
  assert.equal(precheck('build.DDOBuild', new Uint8Array([60, 63])), null);
});

test('empty, oversize and binary files are refused with a dictionary key that exists', () => {
  assert.deepEqual(precheck('a.ddobuild', new Uint8Array(0)), { key: 'check.empty' });
  assert.deepEqual(precheck('a.ddobuild', new Uint8Array([0xff, 0xfe, 60])), { key: 'check.binary' });
  assert.deepEqual(precheck('a.ddobuild', new Uint8Array([60, 0, 61])), { key: 'check.binary' });
  assert.deepEqual(precheckSize('a.ddobuild', MAX_BYTES + 1), { key: 'check.size' });
  assert.deepEqual(precheckSize('a.txt', 10), { key: 'check.extension' });
  assert.deepEqual(precheckSize('a.ddobuild', 0), { key: 'check.empty' });
  assert.equal(precheckSize('a.ddobuild', MAX_BYTES), null);
  for (const k of ['check.extension', 'check.empty', 'check.size', 'check.binary']) assert.ok(en[k] && en[k + '.fix'], k);
});

// The home page no longer has a link field: nothing of it may stay behind as dead code.
test('the link field is gone from the importer module and its text', () => {
  for (const name of ['isLink', 'precheckLink', 'submitLink']) assert.equal(precheckModule[name], undefined, name);
  assert.ok(!Object.keys(en).some((k) => k.startsWith('importer.link')));
});

// The gateway still answers 422 link_not_supported when the body of an uploaded file is a link, so the text must exist:
// a missing key would show the raw key to the visitor.
test('the server code link_not_supported has its text and is a plain error, not a banner', () => {
  assert.ok(ERROR_CODES.includes('link_not_supported'));
  assert.equal(en['err.link_not_supported'], TEXT);
  assert.doesNotMatch(TEXT, /https?:|www\./);
  const v = errorView({ code: 'link_not_supported', message: 'x', fix: 'y' });
  assert.equal(v.text, TEXT);
  assert.equal(v.kind, 'error');
});

test('every text key that errors.js can return exists in the dictionary', () => {
  const src = readFileSync(fileURLToPath(new URL('../../web/src/errors.js', import.meta.url)), 'utf8');
  for (const [, key] of src.matchAll(/'(err\.[a-z_.]+)'/g)) assert.ok(typeof en[key] === 'string', key);
});

test('the importer module cannot reach the network: precheck.js names no fetch, XMLHttpRequest or api module', () => {
  const src = readFileSync(fileURLToPath(new URL('../../web/src/precheck.js', import.meta.url)), 'utf8').replace(/\/\/.*$/gm, '');
  assert.doesNotMatch(src, /fetch|XMLHttpRequest|sendBeacon|import /);
});

import test from 'node:test';
import assert from 'node:assert/strict';
import { setDictionary } from '../../web/src/i18n.js';
import { setCatalogue, resolve } from '../../web/src/catalogue.js';
import { precheckSize } from '../../web/src/precheck.js';

setDictionary({ 'error.fallback': 'Model note' });
setCatalogue({ 'a.b': 'Known text' });


test('known key resolves', () => {
  assert.deepEqual(resolve({ x_key: 'a.b', x: 'raw' }, 'x'), { text: 'Known text', known: true });
});
test('unknown key falls back, raw kept', () => {
  const r = resolve({ x_key: 'nope', x: 'raw' }, 'x');
  assert.equal(r.known, false); assert.equal(r.text, 'Model note'); assert.equal(r.raw, 'raw');
});
test('absent key and absent object are safe', () => {
  assert.equal(resolve({ x: 'raw' }, 'x').key, null);
  assert.equal(resolve(null, 'x').raw, '');
});
test('precheckSize rejects before reading', () => {
  assert.equal(precheckSize('a.DDOBuild', 0).key, 'check.empty');
  assert.equal(precheckSize('a.DDOBuild', 5 * 1024 * 1024).key, 'check.size');
  assert.equal(precheckSize('a.txt', 10).key, 'check.extension');
  assert.equal(precheckSize('a.ddobuild', 10), null);
});

// Lot S: the UI dictionary is en.json + en.build.json + en.kb.json merged; a key in two files is an error.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { mergeDictionaries, loadDictionary, setDictionary, t, DICTIONARY_FILES } from '../../web/src/i18n.js';
import { en } from './helpers.mjs';

const dir = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'web', 'src', 'i18n');

test('the merge keeps the keys of all three files', () => {
  const m = mergeDictionaries([{ a: '1' }, { b: '2' }, { c: '3' }]);
  assert.deepEqual(m, { a: '1', b: '2', c: '3' });
});

test('a key present in two files fails the merge, naming the key', () => {
  assert.throws(() => mergeDictionaries([{ a: '1' }, { a: '2' }]), /dictionary_duplicate_key: a/);
  assert.throws(() => mergeDictionaries([{ a: '1' }, {}, { a: '1' }]), /dictionary_duplicate_key: a/);
});

test('missing or empty parts are fine', () => {
  assert.deepEqual(mergeDictionaries([{ a: '1' }, undefined, null]), { a: '1' });
});

test('the real files merge without a duplicate, and the test helper reads the same merge', () => {
  const parts = DICTIONARY_FILES.map((f) => JSON.parse(readFileSync(join(dir, f), 'utf8') || '{}'));
  const merged = mergeDictionaries(parts);
  assert.deepEqual(Object.keys(merged).sort(), Object.keys(en).sort());
  assert.equal(merged['nav.library'], 'Library');
  assert.equal(merged['similar.title'], 'Builds like this one');
  assert.equal(merged['lib.tab.builds'], 'Builds');
  assert.ok(!Object.values(merged).some((v) => /\bMeasured\b/i.test(v)), 'the word Measured does not exist in Release 0');
});

function fakeFetch(files) {
  return async (url) => {
    const name = String(url).split('/').pop();
    if (!(name in files)) return { ok: false, status: 404, text: async () => '', json: async () => ({}) };
    const body = files[name];
    return { ok: true, status: 200, text: async () => body, json: async () => JSON.parse(body) };
  };
}

test('loadDictionary merges the three files; the second and third may be absent or empty', async () => {
  const base = 'https://example.invalid/src/i18n/en.json';
  const all = await loadDictionary(new URL(base), fakeFetch({ 'en.json': '{"a":"1"}', 'en.build.json': '{"b":"2"}', 'en.kb.json': '{"c":"{n} rows"}' }));
  assert.deepEqual(all, { a: '1', b: '2', c: '{n} rows' });
  assert.equal(t('c', { n: 3 }), '3 rows');
  const only = await loadDictionary(new URL(base), fakeFetch({ 'en.json': '{"a":"1"}', 'en.kb.json': '   ' }));
  assert.deepEqual(only, { a: '1' });
  setDictionary(en);
});

test('loadDictionary rejects a duplicate key between files and a missing en.json', async () => {
  const base = 'https://example.invalid/src/i18n/en.json';
  await assert.rejects(loadDictionary(new URL(base), fakeFetch({ 'en.json': '{"a":"1"}', 'en.kb.json': '{"a":"2"}' })), /dictionary_duplicate_key: a/);
  await assert.rejects(loadDictionary(new URL(base), fakeFetch({})), /dictionary_unavailable/);
  setDictionary(en);
});

// The result on screen is kept for the tab only (web/src/storage.js, sessionStorage key `result`): what is stored, when it is dropped.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { saveTabResult, loadTabResult, dropTabResult, TAB_KEY, TAB_MAX_AGE } from '../../web/src/storage.js';

const memory = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => { m.set(k, String(v)); }, removeItem: (k) => { m.delete(k); }, keys: () => [...m.keys()] }; };
const report = { schema: '1.3', build: { name: 'x' } };

test('the key is `result`, the entry holds the handle, the report and its time, and nothing else', () => {
  const s = memory();
  assert.equal(TAB_KEY, 'result');
  assert.equal(saveTabResult({ at: 1000, id: 'abc', report, bytes: 'never', name: 'never' }, s), true);
  assert.deepEqual(s.keys(), ['result']);
  assert.deepEqual(JSON.parse(s.getItem('result')), { v: 1, at: 1000, id: 'abc', report });
  const got = loadTabResult(2000, s);
  assert.equal(got.status, 'ok');
  assert.deepEqual(got.entry.report, report);
  assert.equal(got.entry.id, 'abc');
});

test('nothing held reads none; an entry older than the 24 hours the service keeps a handle is dropped and reads gone', () => {
  const s = memory();
  assert.deepEqual(loadTabResult(5, s), { status: 'none', entry: null });
  saveTabResult({ at: 1000, id: 'a', report }, s);
  assert.equal(loadTabResult(1000 + TAB_MAX_AGE, s).status, 'ok');
  assert.equal(loadTabResult(1001 + TAB_MAX_AGE, s).status, 'gone');
  assert.equal(s.getItem('result'), null);                                      // dropped, so the sentence is said once
  assert.equal(loadTabResult(1001 + TAB_MAX_AGE, s).status, 'none');
});

test('a malformed entry is dropped, never shown', () => {
  for (const raw of ['not json{', '{"v":2,"at":1,"report":{}}', '{"v":1,"at":1,"report":"x"}', '{"v":1,"report":{}}', 'null', '[]']) {
    const s = memory();
    s.setItem('result', raw);
    const got = loadTabResult(10, s);
    assert.notEqual(got.status, 'ok', raw);
    assert.equal(got.entry, null, raw);
  }
});

test('"Analyse another build" drops it; a blocked or absent store never throws', () => {
  const s = memory();
  saveTabResult({ at: 1, id: 'a', report }, s);
  dropTabResult(s);
  assert.equal(loadTabResult(2, s).status, 'none');
  const blocked = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('full'); }, removeItem() { throw new Error('blocked'); } };
  assert.equal(saveTabResult({ at: 1, id: 'a', report }, blocked), false);
  assert.equal(loadTabResult(2, blocked).status, 'none');
  assert.doesNotThrow(() => dropTabResult(blocked));
  assert.equal(saveTabResult({ at: 1, id: 'a', report }, undefined), false);
  assert.equal(saveTabResult({ at: 1 }, memory()), false);                       // no report, nothing to keep
});

test('the address stays clean: app.js writes /#result and never the report or its handle', () => {
  const app = readFileSync(new URL('../../web/src/app.js', import.meta.url), 'utf8');
  assert.match(app, /resultAddress\(sample\)/);
  assert.doesNotMatch(app, /replaceState\([^)]*(report|resultId|\.id)/);
  assert.doesNotMatch(app, /pushState\([^)]*(report|resultId|\.id)/);
});

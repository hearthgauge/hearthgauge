import test from 'node:test';
import assert from 'node:assert/strict';
import { countable, countVisit } from '../../web/src/visit.js';

const here = { nav: {}, history: { currentEntry: { index: 0 } } };

test('an arrival is counted once: a move between our own pages is not', () => {
  assert.equal(countable(here), true);
  assert.equal(countable({ ...here, history: { currentEntry: { index: 2 } } }), false);
  assert.equal(countable({ ...here, history: undefined }), true);                 // no such list in this browser: the server counts a visitor once a day
  assert.equal(countable({ ...here, history: { currentEntry: null } }), true);
});

test('a browser that asks not to be tracked, or an automated one, is not counted', () => {
  for (const nav of [{ doNotTrack: '1' }, { globalPrivacyControl: true }, { webdriver: true }]) assert.equal(countable({ ...here, nav }), false);
});

test('the request is empty: no identifier, no cookie, no referrer', () => {
  const calls = [];
  const fetchImpl = (url, opt) => { calls.push([url, opt]); return Promise.reject(new Error('offline')); };
  assert.equal(countVisit({ apiBase: 'https://api.example' }, { ...here, fetchImpl }), true);
  assert.equal(calls.length, 1);
  const [url, opt] = calls[0];
  assert.equal(url, 'https://api.example/v1/hit');
  assert.deepEqual([opt.method, opt.body, opt.credentials, opt.referrerPolicy], ['POST', '', 'omit', 'no-referrer']);
  assert.deepEqual(Object.keys(opt.headers), ['Content-Type']);
});

test('without an API address nothing is sent, and a throwing fetch does not break the page', () => {
  assert.equal(countVisit({ apiBase: '' }, { ...here, fetchImpl: () => assert.fail('sent') }), false);
  assert.equal(countVisit({ apiBase: 'https://api.example' }, { ...here, fetchImpl: () => { throw new Error('blocked'); } }), false);
});

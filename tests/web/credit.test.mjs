import test from 'node:test';
import assert from 'node:assert/strict';
import { setup, site } from './helpers.mjs';
import { creditNodes } from '../../web/src/credit.js';
import { toHTML, textOf } from '../../web/src/vdom.js';
import { loadSamples } from '../../web/src/samples.js';

setup();

test('credit block: DDO Builder by its author with a link, takedown contact, refresh stamp', () => {
  const n = creditNodes(site, '2026-11-18');
  const credit = n.credit.map(toHTML).join('');
  assert.match(credit, /<a href="https:\/\/ddobuilder\.com\/" rel="noopener noreferrer">DDO Builder<\/a> by Maetrim/);
  assert.match(credit, /Library builds come from ddobuildhub/);
  const td = n.takedown.map(toHTML).join('');
  assert.match(td, /Kmilo06 on Discord/);
  assert.doesNotMatch(td, /<a |mailto:/);              // Discord: plain text, no fake link
  assert.equal(n.stamp, 'Data last refreshed on 18 November 2026.');
  assert.equal(creditNodes(site, '').stamp, '');
});

test('takedown contact: email keeps a mailto link, nothing set shows the placeholder', () => {
  const mail = creditNodes({ ...site, contact: { kind: 'email', handle: 'help@example.invalid' } }).takedown.map(toHTML).join('');
  assert.match(mail, /<a href="mailto:help@example\.invalid">help@example\.invalid<\/a>/);
  const flat = creditNodes({ ...site, contact: undefined, contactEmail: 'help@example.invalid' }).takedown.map(toHTML).join('');
  assert.match(flat, /mailto:help@example\.invalid/);
  const none = creditNodes({ ...site, contact: undefined, contactEmail: '' }).takedown.map(toHTML).join('');
  assert.match(none, /\{\{TAKEDOWN_CONTACT\}\}/);
});

test('sample list keeps only synthetic entries with a report file', async () => {
  const fetchImpl = async () => ({ ok: true, json: async () => [
    { id: 'a', label: 'A', report: 'a.json', synthetic: true }, { id: 'b', label: 'B', report: 'b.json' }, { id: 'c', synthetic: true }] });
  assert.deepEqual((await loadSamples('x', fetchImpl)).map((s) => s.id), ['a']);
  assert.deepEqual(await loadSamples('x', async () => ({ ok: false })), []);
});

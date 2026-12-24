// "Not right?" (web/src/engine_form.js): the file read as another kind of build. A closed <details>, a list of the styles the service knows, one button.
import test from 'node:test';
import assert from 'node:assert/strict';
import { setup } from './helpers.mjs';
import { textOf, toHTML, walk } from '../../web/src/vdom.js';
import { engineForm } from '../../web/src/engine_form.js';

setup();
const options = (tree) => { const out = []; walk(tree, (n) => { if (n.tag === 'option') out.push(n); }); return out; };

test('engineForm: a closed "Not right?" with the styles by name, the file\'s own choice first, the current one selected', () => {
  const tree = engineForm({ engines: ['warlock-eb', 'melee-thf', 'melee-twf'], current: 'melee-twf', onPick: () => {} });
  assert.equal(tree.tag, 'details');
  assert.ok(!('open' in tree.attrs));                                         // closed until asked
  assert.equal(textOf(tree.children[0]), 'Not right?');
  const opts = options(tree);
  assert.equal(opts[0].attrs.value, '');
  assert.equal(textOf(opts[0]), 'What the file suggests');
  assert.equal(opts.length, 4);
  const names = opts.slice(1).map((o) => textOf(o));
  assert.deepEqual(names, [...names].sort((a, b) => a.localeCompare(b)));     // by name, not by id
  assert.deepEqual(opts.filter((o) => o.attrs.selected).map((o) => o.attrs.value), ['melee-twf']);
  assert.match(toHTML(tree), /<label for="engine-pick">Read this build as<\/label>/);
  assert.match(toHTML(tree), /<button type="submit" class="btn">Read it again<\/button>/);
});

test('engineForm: a style the page has no name for is not offered, and fewer than two choices is no form at all', () => {
  const tree = engineForm({ engines: ['melee-thf', 'melee-twf', 'not-a-style-xyz'], current: '', onPick: () => {} });
  assert.deepEqual(options(tree).slice(1).map((o) => o.attrs.value).sort(), ['melee-thf', 'melee-twf']);
  assert.equal(engineForm({ engines: ['melee-thf'], current: '', onPick: () => {} }), null);
  assert.equal(engineForm({ engines: ['melee-thf', 'not-a-style-xyz'], current: '', onPick: () => {} }), null);
  assert.equal(engineForm({ engines: [], current: '', onPick: () => {} }), null);
  assert.equal(engineForm({ engines: undefined, current: '', onPick: () => {} }), null);
  assert.ok(options(engineForm({ engines: ['melee-thf', 'melee-twf'], current: 'x', onPick: () => {} })).every((o) => !o.attrs.selected));   // an unknown current style selects nothing but the file's choice stays first
});

test('engineForm: sending the form hands the chosen style to onPick, and the first choice hands the decision back to the file', () => {
  const picked = [];
  const tree = engineForm({ engines: ['melee-thf', 'melee-twf'], current: '', onPick: (id) => picked.push(id) });
  let form; walk(tree, (n) => { if (n.tag === 'form') form = n; });
  const globalForm = globalThis.FormData;
  try {
    let prevented = 0;
    for (const value of ['melee-twf', '', null]) {
      globalThis.FormData = class { get(k) { assert.equal(k, 'engine'); return value; } };
      form.attrs.onsubmit({ preventDefault: () => { prevented++; }, target: {} });
    }
    assert.deepEqual(picked, ['melee-twf', '', '']);                          // nothing chosen is the file's own reading, never null
    assert.equal(prevented, 3);                                               // the page does not reload
  } finally { globalThis.FormData = globalForm; }
});

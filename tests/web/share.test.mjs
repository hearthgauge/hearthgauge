import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { setup, fixture, ctx } from './helpers.mjs';
import { adaptReport } from '../../web/src/adapter.js';
import { forumText, shareUrl, deleteUrl, copyText, renderSharePanel } from '../../web/src/share.js';
import { load, save, remove, rememberShare, forgetShare } from '../../web/src/storage.js';
import { toHTML, textOf } from '../../web/src/vdom.js';
import { ruleSection } from '../../web/src/answers.js';

setup();
const URL_ = 'https://example.invalid/r/ABCDEFGHIJKL';
const gdir = fileURLToPath(new URL('./golden/', import.meta.url));

const ENGINE = '061b683446d3e7a9';                                         // the stamp of the fixtures
const nine = () => Array.from({ length: 9 }, (_, i) => ({ id: 'b' + i, value: (i + 1) / 10, lo: (i + 0.9) / 10, hi: (i + 1.1) / 10 }));
const styles = (style = {}) => ({ engine_version: ENGINE, min_count: 5, styles: { 'melee-thf': { label: 'Two-handed melee', role: 'melee', n: 9, placeable: true, builds: nine(), ...style } } });
const placed = (r) => { for (const s of Object.values(r.scenarios)) s.dps_rel = { ...s.dps_rel, value: 0.55, lo: 0.5, hi: 0.6 }; };
const levels = (n = 36) => ({ status: 'computed', G: { value: 71.6, lo: 60, hi: 80, evidence: 'D' },
  levels: Array.from({ length: n }, (_, i) => ({ level: i + 1, S_final: { value: 70, lo: 65, hi: 75, evidence: 'D' }, driver: 'K1', masked: false, reason: null })) });
const vmWith = (name, mut) => { const r = fixture(name); if (mut) mut(r); return adaptReport(r); };

for (const name of ['melee_c', 'caster_d', 'synth_handwraps', 'synth_fullgear', 'tank_unscored', 'v13_rules']) {
  test(`forum text: ${name} says its figures in words, with their margin or the lack of one, never a bare number or a letter`, () => {
    const text = forumText(adaptReport(fixture(name)), URL_, ctx());
    for (const line of text.split('\n')) {
      if (/^Reaper solo/.test(line)) assert.match(line, /\((margin \d+ skulls|rough guess|rough, could be up to R\d+)\)$/, line);
      assert.doesNotMatch(line, /\[(Verified rule|Estimate|Rough guess)\]|Relative index|times our reference|\b[EMCD]:/, line);
    }
    const path = gdir + 'forum_' + name + '.txt';
    if (process.env.UPDATE_GOLDEN || !existsSync(path)) writeFileSync(path, text + '\n');
    assert.equal(text + '\n', readFileSync(path, 'utf8'));
  });
}

test('forum text shape for a melee build, with no library figures and no leveling: name, reading, Reaper, rules, data, link', () => {
  const lines = forumText(adaptReport(fixture('melee_c')), URL_, ctx()).split('\n');
  assert.equal(lines[0], '**Synthetic Melee** - Human, Barbarian 20, Level 30');
  assert.equal(lines[1], 'Read as melee, two-handed fighting');
  assert.equal(lines[2], 'Reaper solo: below R1 (rough, could be up to R3)');
  assert.equal(lines[3], 'Legal under the rules we check. Checked against DDO Builder rules, not tested in game.');
  assert.match(lines[4], /^Data: game update /);
  assert.equal(lines.at(-1), URL_);
  assert.equal(lines.length, 6);                                            // no placement without the styles file, no leveling line without a computed one
});

test('forum text: the placement and the leveling are said when there are, in the same words as the page', () => {
  const vm = vmWith('melee_c', (r) => { placed(r); r.leveling = levels(); });
  const lines = forumText(vm, URL_, ctx({ styles: styles() })).split('\n');
  assert.ok(lines.includes('Damage: middle third of 9 two-handed melee builds'));
  assert.ok(lines.includes('Leveling: 72 out of 100'));
  assert.ok(lines.indexOf('Damage: middle third of 9 two-handed melee builds') < lines.indexOf('Leveling: 72 out of 100'));
  assert.ok(lines.indexOf('Leveling: 72 out of 100') < lines.findIndex((l) => /^Legal under/.test(l)));
  const wide = forumText(vmWith('melee_c', (r) => { placed(r); for (const s of Object.values(r.scenarios)) s.dps_rel = { ...s.dps_rel, value: 0.5, lo: 0.05, hi: 0.85 }; }), URL_, ctx({ styles: styles() }));
  assert.match(wide, /Damage: too close to call of 9/);                      // the page says "Too close to call" too: same reading
});

test('forum text: no placement for few builds, another engine stamp, an unknown style or no styles file; no leveling that is pending or failed', () => {
  const vm = vmWith('melee_c', (r) => { placed(r); r.leveling = levels(); });
  for (const c of [{ styles: styles({ builds: nine().slice(0, 3), n: 3 }) }, { styles: { ...styles(), engine_version: 'ffffffffffffffff' } }, { styles: null }, {}]) {
    const text = forumText(vm, URL_, ctx(c));
    assert.doesNotMatch(text, /Damage:|times our reference|third/, JSON.stringify(Object.keys(c)));
    assert.match(text, /Leveling: 72 out of 100/);
  }
  for (const leveling of [{ status: 'pending' }, { status: 'failed' }, { status: 'computed', score: null, rows: [] }, null]) {
    const v = vmWith('melee_c'); v.leveling = leveling;
    assert.doesNotMatch(forumText(v, URL_, ctx()), /Leveling:/, JSON.stringify(leveling));
  }
});

test('forum text: the reading is the engine the file was read as; with no engine there is no reading line', () => {
  const vm = vmWith('melee_c'); vm.engine = null;
  assert.doesNotMatch(forumText(vm, URL_, ctx()), /Read as/);
  assert.match(forumText(vmWith('melee_c'), URL_, ctx()), /\nRead as melee, two-handed fighting\n/);
});

test('forum text: an answer that is only rough is said as such, a wide band is not a headline, and a build that is not rated has nothing else', () => {
  assert.match(forumText(adaptReport(fixture('caster_d')), URL_, ctx()), /Reaper solo: .* \(rough guess\)/);
  const wide = vmWith('melee_c'); wide.skull.value = 5;
  assert.doesNotMatch(forumText(wide, URL_, ctx()), /Reaper solo/);
  const unrated = forumText(adaptReport(fixture('tank_unscored')), URL_, ctx()).split('\n');
  assert.equal(unrated[1], 'Not rated by this version of the model.');
  assert.ok(!unrated.some((l) => /^(Reaper|Damage|Leveling|Legal|Read as)/.test(l)));
});

test('forum text and the rules answer say the same count of notes, and the same words', () => {
  const vm = vmWith('v13_rules', (r) => { r.rules.checks = r.rules.checks.filter((c) => c.severity !== 'error'); });
  const page = textOf(ruleSection(vm));
  const forum = forumText(vm, URL_, ctx());
  const said = page.match(/(\d+) points? to check/);
  assert.ok(said, page);
  assert.ok(forum.includes(said[0]), forum);                                 // "1 point to check" in both, never "No rule broken" above a remark
  assert.doesNotMatch(page + forum, /No rule broken/);
  const clean = forumText(vmWith('melee_c'), URL_, ctx());
  assert.doesNotMatch(clean, /points? to check/);
});

test('forum text: a name cannot add markup, an unnamed build says so, and the level is left out when unknown', () => {
  const vm = vmWith('melee_c', (r) => { r.build.name = '*bold* [x](y)\n`code`'; });
  assert.match(forumText(vm, '', ctx()).split('\n')[0], /^\*\*bold xy code\*\* - /);
  const noName = vmWith('melee_c'); noName.build.name = ''; noName.build.level = 0;
  assert.equal(forumText(noName, '', ctx()).split('\n')[0], '**Unnamed build** - Human, Barbarian 20');
  assert.doesNotMatch(forumText(vmWith('melee_c'), '', ctx()).split('\n').at(-1), /^https/);   // no link line without a link
});

test('share url and delete url: token in the fragment, never in a query', () => {
  assert.equal(shareUrl('https://example.invalid/', '/r/ABC'), 'https://example.invalid/r/ABC');
  assert.equal(shareUrl('https://example.invalid', 'r/ABC'), 'https://example.invalid/r/ABC');
  const d = deleteUrl('https://example.invalid/r/ABC', 'tok');
  assert.equal(d, 'https://example.invalid/r/ABC#delete=tok');
  assert.doesNotMatch(d, /\?/);
});

test('copyText: clipboard API, textarea fallback, and total failure', async () => {
  let got = null;
  assert.equal(await copyText('a', { nav: { clipboard: { writeText: async (s) => { got = s; } } } }), true);
  assert.equal(got, 'a');
  const mkDoc = (ok) => ({ createElement: () => ({ style: {}, setAttribute() {}, select() {}, remove() {} }), body: { append() {} }, execCommand: () => ok });
  assert.equal(await copyText('b', { nav: { clipboard: { writeText: async () => { throw new Error('denied'); } } }, doc: mkDoc(true) }), true);
  assert.equal(await copyText('c', { nav: {}, doc: mkDoc(false) }), false);
  assert.equal(await copyText('d', { nav: {}, doc: {} }), false);
});

test('share panel: forum text always offered, copy-link only for a server result', () => {
  const vm = adaptReport(fixture('melee_c'));
  const base = { ...ctx(), vm, notice: 'Notice from policy.' };
  const sample = toHTML(renderSharePanel({ ...base, canShare: false }));
  assert.match(sample, /data-act="copy-forum"/);
  assert.doesNotMatch(sample, /copy-link/);
  assert.match(sample, /Notice from policy\./);
  assert.match(toHTML(renderSharePanel({ ...base, canShare: true })), /copy-link/);
});

test('storage: every access survives a throwing or absent store', () => {
  const bad = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); } };
  assert.equal(load('shares', 'fallback', bad), 'fallback');
  assert.equal(save('shares', [1], bad), false);
  assert.equal(rememberShare({ share_id: 'x', delete_token: 't', created: '2026-11-21' }, bad), false);
  assert.equal(load('k', 'f', undefined), 'f');
});

test('storage: a browser that blocks storage throws on reading globalThis.localStorage itself; nothing throws out of the module', () => {
  const was = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() { throw new Error('SecurityError'); } });
  try {
    assert.equal(load('bench.own', 7, undefined), 7);
    assert.equal(load('k'), null);
    assert.equal(save('k', 1), false);
    assert.equal(remove('k'), false);
    assert.equal(rememberShare({ share_id: 'a' }), false);
    assert.equal(forgetShare('a'), false);
  } finally {
    if (was) Object.defineProperty(globalThis, 'localStorage', was);
    else delete globalThis.localStorage;
  }
});

test('storage: shares are kept newest first, deduplicated and capped', () => {
  const m = new Map();
  const store = { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, v) };
  for (let i = 0; i < 60; i++) rememberShare({ share_id: 'id' + i, delete_token: 't', created: 'd' }, store);
  rememberShare({ share_id: 'id59', delete_token: 't2', created: 'd' }, store);
  const list = load('shares', [], store);
  assert.equal(list.length, 50);
  assert.equal(list[0].share_id, 'id59');
  assert.equal(list.filter((s) => s.share_id === 'id59').length, 1);
});

test('engine loop 110: a build name cannot inject a line or a Markdown link into the forum text', () => {
  const vm = adaptReport(fixture('melee_c'));
  vm.build.name = 'x**\n[click](https://evil.example)';
  const lines = forumText(vm, URL_, ctx()).split('\n');
  assert.ok(lines[0].startsWith('**x click'), lines[0]);
  assert.ok(!/[\[\]()]/.test(lines[0].split(' - ')[0]));
  assert.ok(!lines.some((l) => l.startsWith('[click]')));
});

test('engine loop 143: the forum text withholds a wide Reaper range like the verdict page', () => {
  const vm = adaptReport(fixture('melee_c'));
  vm.skull.value = 5;                                  // R2 to R8 = 7 skulls: wide
  const text = forumText(vm, URL_, ctx());
  assert.doesNotMatch(text, /R2 to R8/);
  assert.doesNotMatch(text, /\bR\d+\b/);
});

test('the share panel of an example promises no link and no delete code, and still offers the forum text', () => {
  const vm = vmWith('melee_c');
  const notice = 'Anyone with the link can read the shared report. You get a delete code.';
  const ex = toHTML(renderSharePanel({ ...ctx(), vm, sample: true, canShare: false, shareLink: '', notice }));
  assert.match(ex, /This is an example, so there is no link to share\./);
  assert.doesNotMatch(ex, /delete code|Anyone with the link|data-act="copy-link"/);
  assert.match(ex, /data-act="copy-forum"/);
  const real = toHTML(renderSharePanel({ ...ctx(), vm, canShare: true, shareLink: '', notice }));
  assert.match(real, /Anyone with the link/);
  assert.match(real, /data-act="copy-link"/);
  assert.doesNotMatch(real, /no link to share/);
});

test('the status and the delete-link notice sit right under the buttons, before the text box, so a phone sees them without scrolling', () => {
  const html = toHTML(renderSharePanel({ ...ctx(), vm: vmWith('melee_c'), canShare: true, shareLink: '', notice: 'n' }));
  const at = (s) => html.indexOf(s);
  assert.ok(at('class="share-actions"') < at('id="share-status"'));
  assert.ok(at('id="share-status"') < at('id="share-delete"'));
  assert.ok(at('id="share-delete"') < at('id="forum-text"'));
});

test('the shared page puts the delete question above the report, and moves focus to it', () => {
  const r = readFileSync(new URL('../../web/r.html', import.meta.url), 'utf8');
  assert.ok(r.indexOf('id="delete-zone"') < r.indexOf('id="result-body"'));
  const src = readFileSync(new URL('../../web/src/permalink.js', import.meta.url), 'utf8');
  assert.match(src, /id: 'delete-card', tabindex: '-1'/);
  assert.match(src, /card\.focus\(\)/);
});

test('the start page\'s examples are real links to the workbench, and each names a sample that exists', () => {
  const idx = readFileSync(new URL('../../web/index.html', import.meta.url), 'utf8');
  const ids = [...idx.matchAll(/<a class="key" href="\/bench\?example=([\w-]+)"/g)].map((m) => m[1]);
  const samples = JSON.parse(readFileSync(new URL('../../web/src/samples/index.json', import.meta.url), 'utf8')).map((s) => s.id);
  assert.ok(ids.length >= 3);
  for (const id of ids) assert.ok(samples.includes(id), id);
});

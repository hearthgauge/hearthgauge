// The library page (web/src/kb.js): the address holds the state, a build row says where the build stands in its style, damage is sorted only
// inside one style, a thread or a document is our summary and a link, and every string of the data is text, never markup.
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';
import { setup, en } from './helpers.mjs';
import { textOf, toHTML, walk } from '../../web/src/vdom.js';
import { TABS, PAGE, restoreState, readState, writeState, queryOf, pageOf, miniNode, buildRow, reaperText, threadRow, documentRow, resultsView, filtersView, tabsView } from '../../web/src/kb.js';
import { createIndex, search, facets } from '../../web/src/library_search.js';
import { placeBuild, thirdsKey } from '../../web/src/placement.js';

setup();
const blank = { q: '', tab: 'builds', style: '', cls: '', race: '', kind: '', good: '', now: false, sort: '' };
const state = (over = {}) => ({ ...blank, ...over });
const fig = (value, lo = value * 0.9, hi = value * 1.1, evidence = 'D') => ({ value, lo, hi, evidence });
const row = (id, name, over = {}) => ({ id, name, author: 'Author ' + id, source_url: 'https://example.invalid/' + id, source_kind: 'ddobuildhub', race: 'Human', split: '20 Barbarian',
  classes: [{ name: 'Barbarian', levels: 20 }], written_for_update: '81.4', created: '2026-10-20', last_touched: '2026-10-20', fresh: true, style: 'melee-thf', style_label: 'Two-handed melee',
  summary: null, figures: { scored: true, engine_version: 'e', rules_errors: 0, damage: fig(1), reaper: { value: 5, lo: 3, hi: 7, evidence: 'C' }, leveling: { value: 71.6, lo: 60, hi: 80, evidence: 'D' } }, ...over });
const STYLE_BUILDS = [0.4, 0.8, 1, 1.6, 2.5, 4].map((v, i) => ({ id: 'a' + i, value: v, lo: v * 0.9, hi: v * 1.1 }));
const styles = () => ({ engine_version: 'e', min_count: 5, styles: { 'melee-thf': { label: 'Two-handed melee', role: 'melee', n: 6, placeable: true, builds: STYLE_BUILDS },
  'bow': { label: 'Archery', role: 'ranged', n: 1, placeable: false, builds: [{ id: 'x', value: 5 }] }, tank: { label: 'Tank', role: 'tank', n: 5, placeable: false, builds: [] } } });
const rows = () => [
  row('00000001', 'Old Bare', { figures: { scored: false }, created: '2025-01-05', last_touched: '2025-01-05', written_for_update: null }),
  row('00000002', 'Low Hitter', { figures: { scored: true, damage: fig(0.4), reaper: null, leveling: null } }),
  row('00000003', 'High Hitter', { figures: { scored: true, damage: fig(4), reaper: { value: 0, lo: 0, hi: 1, evidence: 'C' }, leveling: { value: 90, lo: 80, hi: 95, evidence: 'D' } } }),
  row('00000004', 'No Figures', { figures: undefined, created: '2026-12-01', last_touched: '2026-12-01' }),
  row('00000005', 'Mid Hitter', { figures: { scored: true, damage: fig(1.6) } }),
  row('00000006', 'Archer', { style: 'bow', style_label: 'Archery', figures: { scored: true, damage: fig(5) } }),
];

// ---- the address
test('tabs: builds, forum threads, documents', () => {
  assert.deepEqual(TABS, ['builds', 'threads', 'documents']);
  assert.equal(PAGE, 40);
});

test('state round trip: only what differs from the default is written, in a stable order', () => {
  assert.equal(writeState(blank), '');
  const s = state({ q: 'pally tank', style: 'melee-thf', cls: 'Paladin', good: 'leveling', now: true, sort: 'damage' });
  const out = writeState(s);
  assert.deepEqual(readState(out), s);
  assert.equal(writeState(readState(out)), out);
  assert.equal(writeState(state({ tab: 'threads', kind: 'Build guide' })), '?tab=threads&kind=Build+guide');
  assert.equal(readState('?q=a%20b').q, 'a b');
  assert.deepEqual(readState(undefined), blank);                             // no address: the default state
  assert.deepEqual(readState(''), blank);
});

test('the address is input: unknown tabs, sorts and switches are dropped, long values are cut, markup stays a string', () => {
  assert.equal(readState('?tab=__proto__').tab, 'builds');
  assert.equal(readState('?tab=documents&sort=replies').sort, '');          // replies sorts threads only
  assert.equal(readState('?tab=threads&sort=replies').sort, 'replies');
  assert.equal(readState('?sort=constructor').sort, '');
  assert.equal(readState('?good=everything').good, '');
  assert.equal(readState('?now=yes').now, false);
  assert.equal(readState('?now=1').now, true);
  const hostile = readState('?q=' + encodeURIComponent('<img src=x onerror=alert(1)>' + 'x'.repeat(500)) + '&style=' + encodeURIComponent('"><script>alert(1)</script>') + '&class=%00&race=' + 'r'.repeat(300));
  assert.equal(hostile.q.length, 120);
  assert.equal(hostile.race.length, 120);
  assert.equal(typeof hostile.style, 'string');
  // and it goes back into an address without breaking out of it
  const back = writeState(hostile);
  assert.ok(back.startsWith('?') && !/[<>"\s]/.test(back), back);
  assert.deepEqual(readState(back), hostile);
});

test('a hostile style value filters on nothing, matches nothing and shows nothing it was given', () => {
  const idx = createIndex(rows(), { kind: 'builds' });
  const found = search(idx, queryOf(state({ style: '<script>alert(1)</script>' })));
  assert.equal(found.total, 0);
  const view = toHTML(resultsView(found, state({ style: '<script>alert(1)</script>' })));
  assert.doesNotMatch(view, /<script/);
  assert.match(textOf(resultsView(found, state())), /Nothing found/);
});

// ---- the query
test('damage sorts only inside one style: without a style the sort is dropped, with one it orders by the index', () => {
  const idx = createIndex(rows(), { kind: 'builds' });
  assert.equal(queryOf(state({ sort: 'damage' })).sort, undefined);
  assert.equal(queryOf(state({ sort: 'damage', style: 'melee-thf' })).sort, 'damage');
  const ids = (s) => search(idx, queryOf(s)).rows.map((r) => r.id);
  const inside = ids(state({ sort: 'damage', style: 'melee-thf' }));
  assert.deepEqual(inside.slice(0, 3), ['00000003', '00000005', '00000002']);   // 4, 1.6, 0.4; rows without a figure come last
  assert.deepEqual(inside.slice(-2).sort(), ['00000001', '00000004']);
  assert.ok(!inside.includes('00000006'));                                  // the archer is another style
  const everywhere = ids(state({ sort: 'damage' }));
  assert.notEqual(everywhere[0], '00000006');                               // not sorted by a number that means nothing across styles
});

test('the filters fit the tab: no style filter on documents, kind only on threads, leveling and Reaper only on builds', () => {
  const f = (s) => queryOf(s, ['Build guide']).filters;
  assert.equal(f(state({ tab: 'documents', style: 'melee-thf' })).styles, null);
  assert.deepEqual(f(state({ tab: 'threads', kind: 'build-guide' })).kind, ['Build guide']);           // the address may spell a kind loosely
  assert.deepEqual(f(state({ tab: 'threads', kind: 'Unknown kind' })).kind, ['Unknown kind']);
  assert.equal(f(state({ tab: 'builds', kind: 'Build guide' })).kind, null);
  assert.equal(f(state({ tab: 'builds', good: 'leveling' })).goodAtLeveling, true);
  assert.equal(f(state({ tab: 'threads', good: 'leveling' })).goodAtLeveling, false);
  assert.equal(f(state({ tab: 'builds', good: 'reaper' })).soloReaper, true);
  assert.equal(f(state({ now: true })).currentBalance, true);
});

test('pageOf: without a search or an order, builds with figures come before the ones without, each part in its own order', () => {
  const idx = createIndex(rows(), { kind: 'builds' });
  const found = search(idx, queryOf(state()));
  const plain = found.rows.map((r) => r.id);
  const shown = pageOf(found, state(), 40).rows.map((r) => r.id);
  assert.equal(shown.length, 6);
  const withFigures = shown.slice(0, 4), without = shown.slice(4);
  assert.ok(withFigures.every((id) => ['00000002', '00000003', '00000005', '00000006'].includes(id)), withFigures.join());
  assert.deepEqual(without, ['00000004', '00000001']);                      // newest first inside the part that has no figure
  assert.deepEqual(without.map((id) => plain.indexOf(id)).sort((a, b) => a - b), without.map((id) => plain.indexOf(id)));
  // a search or a chosen order is kept as it comes
  const searched = search(idx, queryOf(state({ q: 'hitter' })));
  assert.deepEqual(pageOf(searched, state({ q: 'hitter' }), 40).rows.map((r) => r.id), searched.rows.map((r) => r.id));
  const sorted = search(idx, queryOf(state({ sort: 'name' })));
  assert.deepEqual(pageOf(sorted, state({ sort: 'name' }), 40).rows.map((r) => r.id), sorted.rows.map((r) => r.id));
  // threads are not reordered
  const th = { total: 2, rows: [{ id: 1 }, { id: 2 }] };
  assert.deepEqual(pageOf(th, state({ tab: 'threads' }), 40).rows, th.rows);
});

test('pageOf: the total stays the whole count and the page is cut at the limit', () => {
  const many = Array.from({ length: 95 }, (_, i) => row(String(10000000 + i), 'Build ' + i));
  const found = search(createIndex(many, { kind: 'builds' }), queryOf(state()));
  const page = pageOf(found, state(), PAGE);
  assert.equal(page.total, 95);
  assert.equal(page.rows.length, 40);
  assert.equal(pageOf(found, state(), 80).rows.length, 80);
  assert.equal(pageOf(found, state(), 500).rows.length, 95);
});

test('a filter the tab does not offer is dropped from the address', () => {
  assert.equal(readState('?tab=threads&race=Warforged&good=reaper').race, '');
  assert.equal(readState('?tab=threads&race=Warforged&good=reaper').good, '');
  assert.equal(readState('?tab=documents&style=caster&now=1').style, '');
  assert.equal(readState('?tab=documents&style=caster&now=1').now, false);
});

// ---- the rows
test('miniNode: the third is written next to the mark, the same reading as the build page; too few builds says so', () => {
  const st = styles();
  const at = (value) => row('m', 'M', { figures: { engine_version: 'e', damage: fig(value) } });
  for (const value of [0.4, 1.2, 4, 1.6]) {
    const p = placeBuild(st, 'melee-thf', fig(value), 'e');
    assert.equal(textOf(miniNode(at(value), st)), en[thirdsKey(p.thirds)]);
  }
  assert.equal(textOf(miniNode(at(0.4), st)), 'Lower third');
  assert.equal(textOf(miniNode(at(4), st)), 'Upper third');
  assert.match(toHTML(miniNode(at(1.2), st)), /aria-hidden="true"[\s\S]*mini-range[\s\S]*mini-mark[\s\S]*mini-word/);
  const x = (value) => +toHTML(miniNode(at(value), st)).match(/mini-mark" x1="([\d.]+)"/)[1];
  assert.ok(x(0.4) < x(1.2) && x(1.2) < x(4));
  assert.equal(textOf(miniNode(row('a', 'A', { style: 'bow', figures: { damage: fig(5) } }), st)), 'too few to compare');
  assert.equal(textOf(miniNode(row('n', 'N', { figures: undefined }), st)), '');             // no figures: the style cell says why, this one stays empty
  assert.equal(textOf(miniNode(row('z', 'Z', { figures: { damage: fig(0) } }), st)), 'not compared');
  assert.equal(textOf(miniNode(at(1), null)), 'not compared');
  // No figure at all says why, in words, instead of an empty cell: a build of a style that is not read, a text without a file, a role the model does not score.
  assert.equal(textOf(miniNode(row('r', 'R', { style: 'bow', figures: {} }), st)), 'not scored for this role');
  assert.equal(textOf(miniNode(row('s', 'S', { style: 'bow', figures: { scored: false } }), st)), 'not scored for this role');
  assert.equal(textOf(miniNode(row('t', 'T', { style: null, figures: undefined }), st)), '');
});

test('a build row: name as a link to its page, what it is, where it stands, how it levels, how far it solos, when, by whom', () => {
  const axes = styles();
  const [, , high] = rows();
  const node = buildRow(high, axes);
  const html = toHTML(node);
  assert.match(html, /<a href="\/build\/00000003" class="nm">High Hitter<\/a>/);
  const t = textOf(node);
  assert.match(t, /Classes20 Barbarian/);
  assert.match(t, /Human/);
  assert.match(t, /StyleTwo-handed melee/);
  assert.match(t, /LevelingU?\s*90|Leveling90/);
  assert.match(t, /Reaper solobelow R1/);                                 // a skull value under 1 reads "below R1", never R0
  assert.match(t, /WrittenU81\.4/);
  assert.match(t, /AuthorAuthor 00000003/);
  assert.match(html, /<a class="key" href="\/bench\?build=00000003" aria-label="Open on the workbench: High Hitter">Open on the workbench<\/a>/);
  assert.match(textOf(buildRow(row('g', 'G', { source_kind: 'gdoc' }), axes)), /a document, no build file$/);
  assert.doesNotMatch(textOf(buildRow(high, axes, { '00000003': { level: 36 } })), /level 36/i);           // nearly every build: not worth a column
  assert.match(textOf(buildRow(high, axes, { '00000003': { level: 34 } })), /level 34/);
  assert.doesNotMatch(t, /#\d|rank|\bbest\b|\bscore\b/i);
  assert.match(textOf(buildRow(rows()[1], axes)), /Reaper solo-/);          // no Reaper figure: a dash, not a number
  assert.match(textOf(buildRow(rows()[4], axes)), /Reaper solo-/);
});

test('a build row with no figures is marked and says so with dashes; an unknown update shows the month it was written, never an invented update', () => {
  const axes = styles();
  const bare = buildRow(rows()[0], axes);
  assert.match(toHTML(bare), /class="row row-build row-bare"/);
  assert.match(textOf(bare), /WrittenJan 2025/);
  assert.doesNotMatch(textOf(bare), /U\d/);
  assert.match(textOf(buildRow(row('q', 'Q', { written_for_update: null, created: '' }), axes)), /Written-/);
  assert.match(textOf(buildRow(row('q', 'Q', { style: undefined, style_label: undefined }), axes)), /Stylenot read yet/);
});

test('a stale row says its update: the update it was written for, in its own column, even when the filter hides nothing', () => {
  const stale = row('s', 'Stale', { written_for_update: '79', fresh: false });
  assert.match(textOf(buildRow(stale, {})), /WrittenU79/);
});

test('a row with an hostile name, author or summary is text; the id is encoded in the link', () => {
  const evil = row('1"><b>', '<img src=x onerror=alert(1)>', { author: '<b>Mallory</b>', split: '<i>x</i>', race: '"><script>', summary: '<script>alert(1)</script>' });
  const html = toHTML(buildRow(evil, {}));
  assert.doesNotMatch(html, /<img|<b>|<script|<i>/);
  assert.match(html, /&lt;img/);
  assert.match(html, /href="\/build\/1%22%3E%3Cb%3E"/);
  assert.match(html, /<span class="sub sum">&lt;script&gt;/);
});

test('thread and document rows: our summary and a link; only https is a link, with no referrer and no follow', () => {
  const thread = { id: 1, title: 'Pally tank', url: 'https://forums.ddo.com/index.php?threads/1/', date: '2026-11-01', kind: 'Build guide', replies: 40, balance: 'before', classes: ['Paladin'], styles: ['tank'], summary: 'A Paladin who holds the line.' };
  const t = toHTML(threadRow(thread, { tank: 'Tank' }));
  assert.match(t, /<a href="https:\/\/forums\.ddo\.com\/index\.php\?threads\/1\/" class="nm" rel="noopener noreferrer nofollow" target="_blank">Pally tank<\/a>/);
  assert.match(textOf(threadRow(thread, { tank: 'Tank' })), /Build guideNov 202640 repliesbefore Update 81\.4PaladinTank/);
  assert.match(textOf(threadRow({ ...thread, replies: 1, balance: 'after' }, {})), /1 reply/);
  assert.doesNotMatch(textOf(threadRow({ ...thread, balance: 'after' }, {})), /before Update/);
  for (const url of ['javascript:alert(1)', 'JAVASCRIPT:alert(1)', 'data:text/html,x', 'http://insecure.example/x', '//x.example/y', 'https://a b', 'https://', '', null, undefined, 42, { href: 'https://x' }]) {
    const bad = toHTML(threadRow({ ...thread, url }, {}));
    assert.doesNotMatch(bad, /<a |href=/, String(url));
    assert.match(bad, /<span class="nm">Pally tank<\/span>/, String(url));
    const doc = toHTML(documentRow({ title: 'Guide', url, summary: 's', updated: 'Update 81', covers: ['Casters'] }));
    assert.doesNotMatch(doc, /<a |href=/, String(url));
    assert.match(doc, /<span class="nm">Guide<\/span>/);
  }
  const doc = documentRow({ title: 'Caster guide', url: 'https://docs.example/d', summary: 'Spell lists.', updated: 'Update 81.4', covers: ['Casters', 'Gear'] });
  assert.match(toHTML(doc), /<a href="https:\/\/docs\.example\/d" class="nm" rel="noopener noreferrer nofollow" target="_blank">Caster guide<\/a>/);
  assert.match(textOf(doc), /Spell lists\.Update 81\.4CastersGear/);
  const evil = toHTML(threadRow({ ...thread, title: '<img src=x onerror=1>', summary: '<script>x</script>', classes: ['<b>'], kind: '<u>' }, {}));
  assert.doesNotMatch(evil, /<img|<script|<b>|<u>/);
});

test('a row with missing fields still draws', () => {
  for (const r of [{}, { title: 'Only a title' }, { id: 5, title: null, summary: undefined, replies: 'many', classes: 'Paladin', styles: null }]) {
    assert.doesNotThrow(() => toHTML(threadRow(r, {})));
    assert.doesNotThrow(() => toHTML(documentRow(r)));
  }
  assert.doesNotThrow(() => toHTML(buildRow({ id: 'x', name: 'n' }, {})));
});

// ---- the page
test('counts and the empty state: singular, plural, nothing found with help', () => {
  const idx = createIndex(rows(), { kind: 'builds' });
  const all = search(idx, queryOf(state()));
  assert.match(textOf(resultsView(all, state(), { axes: {} })), /^6 builds/);
  assert.match(textOf(resultsView({ total: 1, rows: [rows()[0]] }, state())), /^1 build(?!s)/);
  const none = textOf(resultsView({ total: 0, rows: [] }, state()));
  assert.match(none, /Nothing foundFewer words or fewer filters may help.Clear the search/);
  assert.match(textOf(resultsView({ total: 1, rows: [{ id: 1, title: 't', url: 'https://x.example/', summary: '' }] }, state({ tab: 'threads' }))), /^1 thread/);
  assert.match(textOf(resultsView({ total: 3, rows: [] }, state({ tab: 'documents' }))), /^3 documents/);
  assert.match(textOf(resultsView({ total: 1234, rows: [rows()[0]] }, state())), /^1,234 builds/);
});

test('a longer list offers the next page, with the number it adds, and nothing when everything is shown', () => {
  const rs = rows();
  const more = resultsView({ total: 100, rows: rs }, state(), { onMore: () => {} });
  assert.match(textOf(more), /Show 40 more/);
  assert.match(textOf(resultsView({ total: 45, rows: rs }, state())), /Show 39 more/);
  assert.doesNotMatch(textOf(resultsView({ total: rs.length, rows: rs }, state())), /Show \d+ more/);
  let clicked = 0;
  const buttons = [];
  walk(resultsView({ total: 100, rows: rs }, state(), { onMore: () => { clicked++; } }), (n) => { if (n.tag === 'button') buttons.push(n); });
  assert.equal(buttons.length, 1);
  buttons[0].attrs.onclick();
  assert.equal(clicked, 1);
});

test('the builds are a real table with one head per column, on the build tab only', () => {
  const tree = (s) => resultsView({ total: 1, rows: s.tab === 'builds' ? [rows()[0]] : [{ id: 1, title: 't', summary: '' }] }, s);
  const heads = []; walk(tree(state()), (n) => { if (n.tag === 'th' && n.attrs.scope === 'col') heads.push(textOf(n)); });
  assert.deepEqual(heads, ['Build', 'Author', 'Style', 'Classes', 'Damage in its style', 'Leveling', 'Reaper solo', 'Written', 'Workbench']);
  assert.doesNotMatch(toHTML(tree(state({ tab: 'threads' }))), /<table/);
  assert.match(toHTML(buildRow(rows()[2], {})), /class="c-l">Damage in its style</);
});

test('filters: damage is offered only inside a style, closest match only with a search, the others only where they apply', () => {
  const opts = { styles: [{ value: 'melee-thf', label: 'Two-handed melee' }], classes: [{ value: 'Barbarian', label: 'Barbarian' }], races: [{ value: 'Human', label: 'Human' }], kinds: [] };
  const sorts = (s) => { const out = []; walk(filtersView(s, opts, () => {}), (n) => { if (n.tag === 'select' && n.attrs.name === 'sort') walk(n, (o) => { if (o.tag === 'option') out.push(o.attrs.value); }); }); return out; };
  assert.deepEqual(sorts(state()), ['newest', 'leveling', 'reaper', 'name']);
  assert.deepEqual(sorts(state({ style: 'melee-thf' })), ['newest', 'leveling', 'reaper', 'damage', 'name']);
  assert.deepEqual(sorts(state({ q: 'pally' })), ['relevance', 'newest', 'leveling', 'reaper', 'name']);
  assert.deepEqual(sorts(state({ tab: 'threads' })), ['newest', 'replies']);
  assert.deepEqual(sorts(state({ tab: 'documents' })), ['name']);
  const names = (s) => { const out = []; walk(filtersView(s, opts, () => {}), (n) => { if (n.tag === 'select') out.push(n.attrs.name); }); return out; };
  assert.deepEqual(names(state()), ['style', 'class', 'race', 'sort']);
  const text = (s) => textOf(filtersView(s, opts, () => {}));
  assert.match(text(state()), /Levels wellSolo ReaperSince Update 81\.4/);
  assert.doesNotMatch(text(state({ tab: 'threads' })), /Levels well|Solo Reaper/);
  assert.doesNotMatch(text(state({ tab: 'documents' })), /Since Update 81\.4/);
});

test('filters report what changed, mark the chosen ones and press the switches', () => {
  const opts = { styles: [{ value: 'melee-thf', label: 'Two-handed melee' }, { value: 'tank', label: 'Tank' }], classes: [], races: [], kinds: [] };
  const seen = [];
  const tree = filtersView(state({ style: 'melee-thf', good: 'leveling', now: true }), opts, (p) => seen.push(p));
  const select = []; const chips = [];
  walk(tree, (n) => { if (n.tag === 'select' && n.attrs.name === 'style') select.push(n); if (n.tag === 'button') chips.push(n); });
  select[0].attrs.onchange({ target: { value: 'tank' } });
  assert.deepEqual(seen[0], { style: 'tank' });
  const html = toHTML(tree);
  assert.match(html, /<option value="melee-thf" selected>Two-handed melee<\/option>/);
  assert.match(html, /aria-pressed="true"[^>]*>Levels well/);
  assert.match(html, /aria-pressed="false"[^>]*>Solo Reaper/);
  chips[0].attrs.onclick(); chips[1].attrs.onclick(); chips[2].attrs.onclick();
  assert.deepEqual(seen.slice(1), [{ good: '' }, { good: 'reaper' }, { now: false }]);
  assert.equal(select.length, 1);
  const spelled = toHTML(filtersView(state({ style: 'THF' }), { ...opts, styles: [{ value: 'melee-thf', label: 'x' }] }, () => {}));
  assert.match(spelled, /<option value="melee-thf">x<\/option>/);                                  // an alias in the address is a filter, but it is not one of the listed values
});

test('tabs: three links; another list keeps the words searched for and no filter, the current one marked', () => {
  const links = [];
  const seen = [];
  const tree = tabsView(state({ q: 'pally', style: 'tank', sort: 'name', kind: 'Gear' }), { builds: 1500, threads: 30 }, (p) => seen.push(p));
  walk(tree, (n) => { if (n.tag === 'a') links.push(n); });
  assert.deepEqual(links.map((a) => a.attrs.href), ['/kb?q=pally&style=tank&kind=Gear&sort=name', '/kb?tab=threads&q=pally', '/kb?tab=documents&q=pally']);
  assert.deepEqual(links.map((a) => a.attrs['aria-current']), ['page', null, null]);
  assert.match(textOf(tree), /Builds 1,500Forum threads 30Documents/);
  let prevented = 0;
  links[1].attrs.onclick({ preventDefault: () => { prevented++; } });
  assert.equal(prevented, 1);
  assert.deepEqual(seen[0], { q: 'pally', tab: 'threads', style: '', cls: '', race: '', kind: '', good: '', now: false, sort: '' });
  links[2].attrs.onclick({ metaKey: true, preventDefault: () => { prevented++; } });                 // a new-tab click is left to the browser
  assert.equal(prevented, 1);
  assert.equal(seen.length, 1);
});

test('the facets offered come from the rows: a style by its label, only styles that are in the list', () => {
  const idx = createIndex(rows(), { kind: 'builds' });
  assert.deepEqual(facets(idx, 'styles').map((f) => [f.value, f.count]), [['melee-thf', 5], ['bow', 1]]);
});

test('no row, heading or filter of the library shows a position, a rank or a winner', () => {
  const dict = Object.entries(en).filter(([k]) => k.startsWith('lib.') || k.startsWith('kb.'));
  assert.ok(dict.length > 30);
  for (const [k, v] of dict) assert.doesNotMatch(v, /\b(rank|ranked|ranking|best|top|winner|#\d)\b/i, k);
  const full = toHTML(resultsView({ total: 6, rows: rows() }, state(), { styles: styles() }));
  assert.doesNotMatch(full, /\brank|#\d|\bbest\b|tier list/i);
});

test('the dictionary keeps what the page needs and nothing of the old Browse', () => {
  for (const k of ['kb.title', 'kb.error', 'kb.loading', 'lib.none', 'lib.more', 'lib.tabs', 'lib.sort', 'lib.filter.any', 'lib.few', 'lib.below']) assert.ok(typeof en[k] === 'string' && en[k], k);
  for (const k of ['kb.col.group', 'kb.group.none', 'kb.category.dps', 'kb.filter.category', 'kb.stale', 'kb.count']) assert.equal(en[k], undefined, k);
});

// ---- what the page does with the address and the history
test('pageOf: builds with figures come first when nothing was searched or sorted, each part keeps its order; other lists and ordered lists are left alone', () => {
  const all = rows();                                                       // 00000001 and 00000004 carry no damage figure
  const ids = (r) => r.rows.map((x) => x.id).join(' ');
  assert.equal(ids(pageOf({ total: 6, rows: all }, state(), 100)), '00000002 00000003 00000005 00000006 00000001 00000004');
  assert.equal(ids(pageOf({ total: 6, rows: all }, state({ q: 'x' }), 100)), ids({ rows: all }));
  assert.equal(ids(pageOf({ total: 6, rows: all }, state({ sort: 'newest' }), 100)), ids({ rows: all }));
  assert.equal(ids(pageOf({ total: 6, rows: all }, state({ tab: 'threads' }), 100)), ids({ rows: all }));
  const cut = pageOf({ total: 6, rows: all }, state(), 2);
  assert.equal(cut.rows.length, 2);
  assert.equal(cut.total, 6);                                               // the count is the whole list, the rows are the part on screen
  assert.deepEqual(all.map((r) => r.id), ['00000001', '00000002', '00000003', '00000004', '00000005', '00000006']);   // the input is not reordered in place
});

test('tabsView: one link per list with its count, the current one marked, a plain click changes the tab without leaving the page', () => {
  const seen = [];
  const tree = tabsView(state({ q: 'pally', style: 'tank', sort: 'newest' }), { builds: 1234, threads: 0, documents: 7 }, (p) => seen.push(p));
  const links = []; walk(tree, (n) => { if (n.tag === 'a') links.push(n); });
  assert.deepEqual(links.map((a) => a.attrs.href), ['/kb?q=pally&style=tank&sort=newest', '/kb?tab=threads&q=pally', '/kb?tab=documents&q=pally']);   // the words searched for stay, no filter does
  assert.deepEqual(links.map((a) => a.attrs['aria-current']), ['page', null, null]);
  assert.equal(textOf(tree), 'Builds 1,234Forum threadsDocuments 7');
  let prevented = 0;
  links[1].attrs.onclick({ preventDefault: () => { prevented++; } });
  assert.deepEqual(seen, [{ q: 'pally', tab: 'threads', style: '', cls: '', race: '', kind: '', good: '', now: false, sort: '' }]);
  assert.equal(prevented, 1);
  for (const mod of ['metaKey', 'ctrlKey', 'shiftKey']) links[2].attrs.onclick({ [mod]: true, preventDefault: () => { prevented++; } });
  assert.equal(seen.length, 1);                                             // open in a new tab: the browser does it, we do nothing
  assert.equal(prevented, 1);
  assert.equal(textOf(tabsView(state(), {}, () => {})), 'BuildsForum threadsDocuments');
});

test('restoreState: Back brings the address state, the rows that were shown and the scroll; an entry that is not ours brings the first page', () => {
  assert.deepEqual(restoreState('?q=pally&tab=threads', { limit: 120, y: 840 }), { s: readState('?q=pally&tab=threads'), limit: 120, y: 840 });
  const bare = { s: readState(''), limit: PAGE, y: 0 };
  for (const saved of [null, undefined, {}, { limit: '80' }, { limit: 1.5 }, { limit: 0 }, { limit: -4, y: 9 }, 'x']) assert.deepEqual(restoreState('', saved), bare, JSON.stringify(saved));
  assert.equal(restoreState('', { limit: 99999, y: 10 }).limit, 2000);        // a forged history entry cannot ask for a million rows
  assert.equal(restoreState('', { limit: 80, y: -5 }).y, 0);
  assert.equal(restoreState('', { limit: 80, y: NaN }).y, 0);
  assert.equal(restoreState('?tab=nope&sort=damage', null).s.tab, 'builds');   // the address is input like any other
});

test('the empty state has a button that clears the search and the filters', () => {
  let cleared = 0;
  const tree = resultsView({ total: 0, rows: [] }, state({ q: 'zzz', style: 'tank' }), { onClear: () => { cleared++; } });
  const buttons = []; walk(tree, (n) => { if (n.tag === 'button') buttons.push(n); });
  assert.equal(buttons.length, 1);
  assert.equal(textOf(buttons[0]), 'Clear the search');
  assert.equal(buttons[0].attrs.type, 'button');
  buttons[0].attrs.onclick();
  assert.equal(cleared, 1);
  assert.match(toHTML(tree), /role="status"[^>]*>Nothing found/);
  const some = []; walk(resultsView({ total: 1, rows: [rows()[0]] }, state()), (n) => { if (n.tag === 'button') some.push(n); });
  assert.equal(some.length, 0);                                             // a list that has rows has no clear button
});

test('the filters fold in one <details> that keeps its open state when a filter redraws it, and counts the filters that are on', () => {
  const opts = { styles: [{ value: 'tank', label: 'Tank' }], classes: [], races: [], kinds: [] };
  const tree = filtersView(state({ style: 'tank', good: 'reaper', now: true }), opts, () => {});
  assert.equal(tree.tag, 'details');
  assert.equal(tree.attrs.class, 'filters');
  assert.match(textOf(tree.children[0]), /^Filters3$/);                       // style, Solo Reaper and the balance switch
  assert.doesNotMatch(textOf(filtersView(state(), opts, () => {}).children[0]), /\d/);
  assert.ok(!toHTML(filtersView(state(), opts, () => {})).includes(' open'));
  opts.open = true;
  assert.match(toHTML(filtersView(state(), opts, () => {})), /^<details class="filters" open/);
  const o2 = { ...opts, open: false };
  filtersView(state(), o2, () => {}).attrs.ontoggle({ target: { open: true } });
  assert.equal(o2.open, true);                                              // remembered for the next redraw
  assert.equal(textOf(filtersView(state({ tab: 'threads', good: 'reaper' }), opts, () => {}).children[0]), 'Filters');   // "good" does not apply to threads
});

// ---- the Reaper column says what the Reaper answer says
test('reaperText: a calibrated role is one skull, any other is a step of the scale, below R1 is below R1, whatever the letter', () => {
  const at = (value, evidence) => reaperText({ value, lo: value, hi: value, evidence });
  assert.equal(at(5, 'C'), 'R5');
  assert.equal(at(0.4, 'C'), 'below R1');
  assert.equal(at(0, 'D'), 'below R1');
  assert.equal(at(1, 'D'), 'R1 to R3');
  assert.equal(at(3.4, 'D'), 'R1 to R3');
  assert.equal(at(3.5, 'D'), 'R4 to R6');
  assert.equal(at(6.4, 'M'), 'R4 to R6');
  assert.equal(at(6.5, 'D'), 'R7 or more');
  assert.equal(at(10, 'D'), 'R7 or more');
  assert.doesNotMatch(at(7, 'D'), /^R7$/);                                 // never one skull for a role that was not compared with player reports
  const axes = styles();
  assert.match(textOf(buildRow(row('d', 'D', { figures: { scored: true, damage: fig(1), reaper: { value: 5, lo: 5, hi: 5, evidence: 'D' } } }), axes)), /Reaper soloR4 to R6/);
  assert.match(textOf(buildRow(row('c', 'C', { figures: { scored: true, damage: fig(1), reaper: { value: 5, lo: 3, hi: 7, evidence: 'C' } } }), axes)), /Reaper soloR5/);
});

// ---- the order follows the chip
test('"good at" chips order the list by that figure, unless a search or a chosen order says otherwise', () => {
  assert.equal(queryOf(state({ good: 'leveling' })).sort, 'leveling');
  assert.equal(queryOf(state({ good: 'reaper' })).sort, 'reaper');
  assert.equal(queryOf(state({ good: 'reaper', sort: 'name' })).sort, 'name');         // the visitor's own order wins
  assert.equal(queryOf(state({ good: 'reaper', q: 'pally' })).sort, undefined);        // a search keeps its relevance
  assert.equal(queryOf(state({ tab: 'threads', good: 'reaper' })).sort, undefined);
  assert.equal(queryOf(state()).sort, undefined);
  const idx = createIndex(rows(), { kind: 'builds' });
  const found = search(idx, queryOf(state({ good: 'leveling' })));
  const shown = pageOf(found, state({ good: 'leveling' }), 40).rows;
  assert.deepEqual(shown.map((r) => r.id), found.rows.map((r) => r.id));               // not regrouped by "has a damage figure"
  const values = shown.map((r) => (r.figures && r.figures.leveling ? r.figures.leveling.value : -Infinity));
  assert.deepEqual(values, [...values].sort((a, b) => b - a));
});

test('the sort box shows the order that is in force: the chip when there is one, else newest, relevance or name', () => {
  const opts = { styles: [], classes: [], races: [], kinds: [] };
  const selected = (s) => { const out = []; walk(filtersView(s, opts, () => {}), (n) => { if (n.tag === 'select' && n.attrs.name === 'sort') walk(n, (o) => { if (o.tag === 'option' && o.attrs.selected) out.push(o.attrs.value); }); }); return out; };
  assert.deepEqual(selected(state()), ['newest']);
  assert.deepEqual(selected(state({ good: 'leveling' })), ['leveling']);
  assert.deepEqual(selected(state({ good: 'reaper', q: 'x' })), ['relevance']);
  assert.deepEqual(selected(state({ good: 'reaper', sort: 'name' })), ['name']);
});

// ---- the outbound mark
test('a thread or a document row opens another site in a new tab, safely; the arrow is drawn by the stylesheet, not written in the text', () => {
  const node = threadRow({ id: 't1', title: 'A thread', url: 'https://example.invalid/t/1', replies: 3, kind: 'Build guide', date: '2026-11-01', summary: 'x' });
  const doc = toHTML(documentRow({ id: 'd1', title: 'A guide', url: 'https://example.invalid/d/1', updated: '2026-11-01', summary: 'x' }));
  assert.match(doc, /class="nm" rel="noopener noreferrer nofollow" target="_blank">A guide</);
  const html = toHTML(node);
  assert.match(html, /<a href="https:\/\/example\.invalid\/t\/1" class="nm" rel="noopener noreferrer nofollow" target="_blank">A thread<\/a>/);
  assert.doesNotMatch(textOf(node), /\u2197|↗/);
  const css = readFileSync(fileURLToPath(new URL('../../web/src/kb.css', import.meta.url)), 'utf8');
  assert.match(css, /\.row-text a\.nm::after\{content:"\\2197"/);                       // the mark is on the rows that leave the site, not on the build rows
  assert.doesNotMatch(css, /\.row-build a\.nm::after/);
});

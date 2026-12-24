// The page of one library build (/build/<id>, web/src/build_page.js): what it is, the same answers as an uploaded build, who it suits, the way to the
// original (which stays the reference), similar builds. Our summary, a link, a short quote at most, and figures; every third-party string is text.
import { dayText } from '../../web/src/dates.js';
import { existsSync, readFileSync } from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';
import { setup, fixtureKb } from './helpers.mjs';
import { textOf, toHTML, walk } from '../../web/src/vdom.js';
import { buildIdFromPath, renderBuild, loadBuildView } from '../../web/src/build_page.js';
import { resetIds, unlabelled } from '../../web/src/evidence.js';
import { ApiError } from '../../web/src/api.js';

setup();
const ENGINE = 'e1e1e1e1e1e1e1e1';
const rows = () => fixtureKb('index').builds;
const IDS = ['11111111', '22222222', '33333333', '44444444', '55555555', '66666666'];
const figures = (over = {}) => ({ scored: true, engine_version: ENGINE, rules_errors: 0, damage: { value: 2, lo: 1.8, hi: 2.2, evidence: 'D' },
  reaper: { value: 5, lo: 3, hi: 7, evidence: 'C' }, leveling: { value: 71.6, lo: 60, hi: 80, evidence: 'D' }, ...over });
const styles = (over = {}) => ({ engine_version: ENGINE, min_count: 5, styles: { 'melee-twf': { label: 'Two-weapon melee', role: 'melee', n: 8, placeable: true,
  builds: [0.5, 0.8, 1, 1.5, 2, 3, 4, 6].map((v, i) => ({ id: 'a' + i, value: v, lo: v * 0.9, hi: v * 1.1 })) } }, ...over });
// A library file as the export writes it today: the fixture build plus its style and figures.
const view = (id, mut, over = {}) => {
  const doc = fixtureKb('builds/' + id);
  Object.assign(doc.build, { style: 'melee-twf', style_label: 'Two-weapon melee', figures: figures(), summary: null });
  if (mut) mut(doc);
  return { doc, rows: rows(), styles: styles(), ...over };
};
const render = (id, mut, over) => { resetIds(); const tree = renderBuild(view(id, mut, over)); return { tree, text: textOf(tree), html: toHTML(tree) }; };

test('the id comes from /build/<8 hex>, nothing else', () => {
  assert.equal(buildIdFromPath('/build/0a1b2c3d'), '0a1b2c3d');
  assert.equal(buildIdFromPath('/build/0a1b2c3d/'), '0a1b2c3d');
  for (const bad of ['/build/', '/build/0a1b2c3', '/build/0A1B2C3D', '/build/0a1b2c3d/x', '/kb/0a1b2c3d', '/build/../0a1b2c3d', '/build/0a1b2c3d?x=1', '', null, undefined]) assert.equal(buildIdFromPath(bad), null, String(bad));
});

test('every fixture build shows its name, author, what it is, the date or update, and the link to the original', () => {
  for (const id of IDS) {
    const row = fixtureKb('builds/' + id).build;
    const { text, html } = render(id);
    assert.ok(text.includes(row.name), id);
    assert.ok(text.includes('By ' + row.author), id);
    assert.ok(text.includes('Two-weapon melee'), id);
    assert.ok(html.includes(`href="${row.source_url}"`), id);
    assert.match(html, new RegExp(`rel="noopener noreferrer nofollow" target="_blank">Open on ${new URL(row.source_url).hostname.replace(/^www\./, '').replace(/\./g, '\\.')}<`));   // the button says where it leads
    assert.ok(text.includes(row.written_for_update ? 'Written for update ' + row.written_for_update : 'Dated ' + dayText(row.last_touched || row.created)), id);
    assert.doesNotMatch(text, /Copied on|Simulated|Claimed by the author|group/i, id);   // no copy date, no evidence kind words, no groups
  }
});

test('the heading is the build name; the answers follow in the same words as a result', () => {
  const { text, html } = render('11111111');
  assert.match(html, /<h1 class="build-name" id="build-name" tabindex="-1" data-plain>Synthetic Melee<\/h1>/);
  const at = (s) => { const i = text.indexOf(s); assert.ok(i >= 0, s); return i; };
  // The same order as a result: hit and level in the first column, rules and Reaper in the second; one column in this order on a phone.
  assert.ok(at('How hard does it hit?') < at('How does it level solo?') && at('How does it level solo?') < at('Does it follow the rules?') && at('Does it follow the rules?') < at('How far does it solo in Reaper?'));
  assert.match(text, /Upper third|Middle third|Lower third|Too close to call|third/);
  assert.match(text, /Among the 8 two-weapon melee builds of the library/);
  assert.match(html, /<h2 class="q" id="reach-title">/);                    // the questions are h2 here: the page has no result heading above them
});

test('the columns hold the same answers wherever one is missing: no leveling or no Reaper figure moves nothing else', () => {
  const cols = (mut) => { const { tree } = render('11111111', mut); const out = []; walk(tree, (n) => { if (n.tag === 'div' && n.attrs.class === 'col') out.push(textOf(n)); }); return out; };
  const [a, b] = cols();
  assert.match(a, /^How hard does it hit\?[^]*How does it level solo\?/);
  assert.match(b, /^Does it follow the rules\?[^]*How far does it solo in Reaper\?/);
  const [a2, b2] = cols((d) => { d.build.figures.leveling = null; });
  assert.doesNotMatch(a2, /How does it level/);
  assert.match(b2, /^Does it follow the rules\?[^]*How far does it solo in Reaper\?/);
  const [a3, b3] = cols((d) => { d.build.figures.reaper = null; });
  assert.match(a3, /How hard does it hit\?[^]*How does it level solo\?/);
  assert.doesNotMatch(b3, /How far does it solo/);
  assert.match(b3, /^Does it follow the rules\?/);
});

test('the placement drawing is there, one tick per library build, and every figure carries its evidence letter', () => {
  const { tree, html } = render('11111111');
  assert.equal((html.match(/class="strip-build"/g) || []).length, 8);
  assert.match(html, /class="ev ev-D"[^>]*>rough</);                         // the words stand for the letters; the letters stay in the API
  assert.match(html, /class="ev ev-C"[^>]*>rough</);                          // the Reaper range: letter C, word rough (its badge is capped)
  assert.doesNotMatch(html, /class="ev ev-E"/);                              // the rules answer says how it was checked, as the desk does
  assert.deepEqual(unlabelled(tree), []);
});

test('the leveling of a library build is a labelled average with its own note, not a bar chart of levels', () => {
  const { text, html } = render('11111111');
  assert.match(text, /72\s+out of 100/);
  assert.match(text, /Average of levels 1 to 36, played alone on Reaper 1\./);
  assert.doesNotMatch(html, /class="levels"/);
  assert.doesNotMatch(render('11111111', (d) => { d.build.figures.leveling = null; }).text, /How does it level/);
});

test('the rules answer counts what is broken and says the rules may have changed since', () => {
  assert.match(render('11111111').text, /No rule broken/);
  const broken = render('11111111', (d) => { d.build.figures.rules_errors = 2; }).text;
  assert.match(broken, /2 rules broken/);
  assert.match(broken, /Against the rules of DDO Builder today; an update may have changed them since\./);
  assert.match(render('11111111', (d) => { d.build.figures.rules_errors = 1; }).text, /1 rule broken/);
  assert.doesNotMatch(render('11111111', (d) => { d.build.figures.rules_errors = null; }).text, /Does it follow the rules/);       // not checked: no sentence at all
  assert.doesNotMatch(render('11111111', (d) => { d.build.figures.rules_errors = '0'; }).text, /Does it follow the rules/);
});

test('a build the model does not rate, or with no figures, shows no answer at all (never a made-up one)', () => {
  for (const f of [{ scored: false }, null, undefined, { scored: true }, { scored: true, damage: null }]) {
    const { text, html } = render('11111111', (d) => { d.build.figures = f; });
    assert.doesNotMatch(text, /How hard does it hit|How far does it solo|How does it level|Does it follow the rules/, JSON.stringify(f));
    assert.doesNotMatch(html, /class="fig"/);
    assert.match(text, /Synthetic Melee/);
  }
});

test('figures of another engine version are not placed: the page says so, with no multiple of a reference and no third', () => {
  const { text, html } = render('11111111', null, { styles: styles({ engine_version: 'ffffffffffffffff' }) });
  assert.match(text, /Not placed yetNo comparison is available for this version of the figures\./);
  assert.doesNotMatch(text, /times our reference/);
  assert.doesNotMatch(html, /strip-mark|strip-build/);
  const noStyles = render('11111111', null, { styles: null });
  assert.match(noStyles.text, /Not placed yet/);
  assert.doesNotMatch(noStyles.html, /strip-build/);
});

test('a style with few library builds says how few, with a link to them', () => {
  const few = styles(); few.styles['melee-twf'].builds = few.styles['melee-twf'].builds.slice(0, 2);
  const { text, html } = render('11111111', null, { styles: few });
  assert.match(text, /Only 2 to compare with/);
  assert.match(text, /The library holds 2 two-weapon melee builds: read the marks, not a verdict\./);
  assert.doesNotMatch(text, /third|Not placed yet/);                       // drawn, not judged
  assert.equal((html.match(/class="strip-build"/g) || []).length, 2);
  assert.match(html, /href="\/kb\?style=melee-twf"/);
  const one = styles(); one.styles['melee-twf'].builds = one.styles['melee-twf'].builds.slice(0, 1);
  const alone = render('11111111', null, { styles: one });
  assert.match(alone.text, /Not placed yet/);
  assert.match(alone.text, /Only 1 two-weapon melee build in the library, too few to compare this one with\./);
  assert.doesNotMatch(alone.html, /strip-build/);
});

test('the Reaper answer of a library build has its margin or says it is unknown, and follows the registry cap on the badge', () => {
  const { text } = render('11111111');
  assert.match(text, /R2 to R8/);
  assert.match(text, /Most likely R5, with a margin of 3 skulls\./);
  assert.match(text, /Rough guess/);                                       // claims are not loaded here: the safe badge
  assert.doesNotMatch(text, /R\d to R\d\s+Estimate/);
  const unknown = render('11111111', (d) => { d.build.figures.reaper = { value: 7, lo: 7, hi: 7, evidence: 'D' }; }, { styles: styles() });
  assert.match(unknown.text, /R7 or more/);                                // a role without a calibration gets a step of the scale, never one skull
  assert.doesNotMatch(unknown.text, /Around R7|Most likely R7/);
  assert.match(unknown.text, /were never compared with player reports/);
  const mid = render('11111111', (d) => { d.build.figures.reaper = { value: 2, lo: 2, hi: 2, evidence: 'D' }; }, { styles: styles() });
  assert.match(mid.text, /R1 to R3/);
  assert.doesNotMatch(render('11111111', (d) => { d.build.figures.reaper = null; }).text, /How far does it solo/);
});

test('the summary and who it suits come from the file, the strengths and weaknesses are lists, the quote is attributed', () => {
  const full = (d) => { d.detail.summary = 'A two-weapon melee with a clear plan.'; d.detail.for_whom = 'Players who like to stay close.'; d.detail.strengths = ['Hits often']; d.detail.weaknesses = ['Fragile', 'Needs gear'];
    d.detail.claim = { quote: 'clears reaper 5 solo with this setup' }; d.detail.sheet = { skulls: 6, index: 1.4 }; };
  const { text, html } = render('11111111', full);
  assert.match(text, /A two-weapon melee with a clear plan\./);
  assert.match(text, /For: Players who like to stay close\./);
  assert.match(text, /What it does wellHits often/);
  assert.match(text, /What to knowFragileNeeds gear/);
  assert.match(text, /What the author saysclears reaper 5 solo with this setupQuoted from TestAuthorOne\./);
  assert.match(html, /<blockquote/);
  assert.match(text, /Character sheet read in gameReaper skulls on the sheet: 6Sheet index: 1\.4/);
  assert.doesNotMatch(render('11111111').text, /What the author says|Character sheet read in game|For:/);                      // nothing is invented when the file has none
  assert.match(render('11111111', (d) => { d.build.summary = 'Summary of the row.'; }).text, /Summary of the row\./);
});

test('a stale or unknown update is not invented: the page says the date it has', () => {
  const unknown = render('66666666', (d) => { d.build.written_for_update = null; d.build.update_unknown = true; });
  assert.doesNotMatch(unknown.text, /Written for update/);
  assert.match(unknown.text, /Dated \d{1,2} [A-Z][a-z]+ 20\d\d\./);
  const nothing = render('66666666', (d) => { d.build.written_for_update = null; d.build.last_touched = null; d.build.created = null; });
  assert.doesNotMatch(nothing.text, /Written for update|Dated/);
  assert.match(render('66666666').text, /Written for update/);
});

test('similar builds: up to three links to /build/<id>, with author and date, no figure; with none, no block and no empty line', () => {
  const { html, text } = render('11111111');
  assert.match(html, /href="\/build\/22222222"/);
  assert.match(text, /Builds like this oneSynthetic Melee Variant, by TestAuthorTwo, 12 November 2026/);
  assert.equal((html.match(/href="\/build\/[0-9a-f]{8}"/g) || []).length, 3);
  for (const none of [render('33333333'), render('11111111', null, { rows: [] })]) {
    assert.doesNotMatch(none.text, /Builds like this one|No similar build/);
    assert.doesNotMatch(none.html, /similar-list|id="similar-title"/);
  }
});

test('third-party text is escaped, a link that is not https is not a link, an id never leaves the page as markup', () => {
  const evil = (doc) => {
    Object.assign(doc.build, { name: '<img src=x onerror=alert(1)>', author: '<script>alert(1)</script>', source_url: 'https://example.invalid/?a=1&b=2', race: '<b>r</b>', style_label: '<u>s</u>', summary: '<i>sum</i>' });
    Object.assign(doc.detail, { claim: { quote: '<b>hi</b>' }, for_whom: '<em>x</em>', strengths: ['<a href=x>s</a>'], weaknesses: ['<s>w</s>'], summary: '<marquee>m</marquee>' });
  };
  const { html } = render('55555555', evil);
  assert.doesNotMatch(html, /<img|<script|<b>|<u>|<i>|<em>|<a href=x|<s>|<marquee/);
  assert.match(html, /&lt;img/);
  assert.match(html, /href="https:\/\/example\.invalid\/\?a=1&amp;b=2"/);
  for (const url of ['javascript:alert(1)', 'http://insecure.example/x', 'data:text/html,x', '', null]) {
    const none = render('55555555', (doc) => { doc.build.source_url = url; }).html;
    assert.doesNotMatch(none, /javascript:|http:\/\/insecure|data:text|Open on/, String(url));
  }
});

test('the page has no node that submits or posts: reading only', () => {
  const { tree } = render('11111111');
  walk(tree, (n) => { assert.ok(!['form', 'input', 'textarea', 'script', 'iframe'].includes(n.tag), n.tag); });
});

test('no word of the page names a winner, a rank or a tier list', () => {
  for (const id of IDS) {
    const { text, html } = render(id);
    assert.doesNotMatch(text, /\b(best|optimal|perfect)\b|#\d|tier list|\bnumber \d|\b\d+(st|nd|rd|th)\b|ranking/i, id);
    assert.doesNotMatch(html, /rank-|data-rank|"rank"/);
  }
});

test('loadBuildView reads the build, the index and the styles; the build is required, the others are not', async () => {
  const urls = [];
  const fake = (missing = []) => async (url) => {
    urls.push(String(url));
    const f = String(url).replace(/^\/kb\//, '').replace('.json', '');
    if (missing.includes(f)) return { ok: false, status: 404, json: async () => ({}) };
    return { ok: true, status: 200, json: async () => (f === 'styles' ? styles() : fixtureKb(f)) };
  };
  const full = await loadBuildView('11111111', { fetchImpl: fake() });
  assert.equal(full.doc.build.id, '11111111');
  assert.equal(full.rows.length, 6);
  assert.equal(full.styles.engine_version, ENGINE);
  const bare = await loadBuildView('11111111', { fetchImpl: fake(['index', 'styles']) });
  assert.deepEqual([bare.rows, bare.styles], [[], null]);
  assert.ok(renderBuild(bare, { tolerance: 3, claims: null }));            // the page still shows the build without them
  await assert.rejects(loadBuildView('deadbeef', { fetchImpl: fake(['builds/deadbeef']) }), (e) => e instanceof ApiError && e.code === 'not_found');
  await assert.rejects(loadBuildView('../etc', { fetchImpl: fake() }), (e) => e.code === 'not_found');
  assert.ok(urls.every((u) => u.startsWith('/kb/')));
  assert.ok(!urls.some((u) => u.includes('meta')));                         // the page does not read meta.json
});

test('a page that failed to read the index shows no similar builds and no error', () => {
  const v = view('11111111');
  v.rows = [];
  assert.doesNotThrow(() => toHTML(renderBuild(v)));
});

test('the main action opens the build on the workbench, the original comes next; a build without a file says why', () => {
  const { html } = render('11111111', (d) => { d.build.source_kind = 'ddobuildhub'; });
  assert.match(html, /<a class="btn btn-primary" href="\/bench\?build=11111111">Open on the workbench<\/a><a class="btn" href="https:/);
  const doc = render('11111111', (d) => { d.build.source_kind = 'gdoc'; });
  assert.doesNotMatch(doc.html, /\/bench/);
  assert.match(doc.text, /It cannot open on the workbench: a document, no build file\./);
  assert.match(doc.html, /<a class="btn btn-primary" href="https:/);
  const none = render('11111111', (d) => { d.build.source_url = null; }, { rows: rows().map((r) => ({ ...r, source_url: null })) });
  assert.doesNotMatch(none.html, /href="https:/);
});

test('the gear of the file is listed by name when we hold it, as text', () => {
  const { html, text } = render('11111111', null, { facts: { level: 36, items: ['Helm <b>', 'Ring'] } });
  assert.match(text, /level 36/);
  assert.match(html, /Gear in the file<\/h2><ul class="gear-list"><li data-plain>Helm &lt;b&gt;<\/li><li data-plain>Ring<\/li>/);
  assert.doesNotMatch(render('11111111').text, /Gear in the file/);
});

test('a build rated with a reference kit says so, and the rules verdict is the one of the workbench', () => {
  const kit = (patch) => (d) => { d.detail = { ...d.detail, gear_source: 'kit', ...patch }; };
  assert.match(render('11111111', kit({ gear_lines: 14 })).text, /reference kit, not the gear listed here/);
  assert.match(render('11111111', kit({ gear_lines: null })).text, /reference kit: this entry lists no gear/);
});

// web/data/ is the site's own data: a public copy has none until it is made
const noData = !existsSync(new URL('../../web/data/library-builds.json', import.meta.url));
test('the warnings of a build that opens on the workbench are counted in the verdict', { skip: noData }, () => {
  const file = (p) => JSON.parse(readFileSync(new URL('../../web/' + p, import.meta.url), 'utf8'));
  const rules = file('data/library-rules.json').builds;
  for (const id of Object.keys(file('data/library-builds.json').builds).filter((x) => /^[0-9a-f]{8}$/.test(x))) assert.ok(id in rules, `${id}: run web/scripts/make_library_rules.py`);
});

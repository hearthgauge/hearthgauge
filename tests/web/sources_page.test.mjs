// The texts written by lot D: sources, the comparison with posted parses, and the removal-by-author procedure. They are rendered from
// policy/legal/*.md by web/scripts/build_pages.py: the first two as parts of /model (How it works), which also holds the former Method page.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import './helpers.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');
const file = (name) => readFileSync(join(root, 'web', name + '.html'), 'utf8');
// A former page is now a part of model.html: from its anchor to the start of what follows it.
const PARTS = { sources: ['<section id="sources"', '<section id="report-a-number"'], calibration: ['<h3 id="library-and-posts"', '<h3 id="using"'], method: ['<main', '</main>'] };
const page = (name) => {
  if (!PARTS[name]) return file(name);
  const html = file('model'), [from, to] = PARTS[name].map((mark) => html.indexOf(mark));
  assert.ok(from >= 0 && to > from, name);
  return html.slice(from, to);
};
const body = (name) => page(name).replace(/<script[\s\S]*?<\/script>/g, '').replace(/<[^>]+>/g, ' ').replace(/&#x27;/g, "'").replace(/\s+/g, ' ');

test('Sources names every source of the plan and DDO Compendium, and says no page is copied', () => {
  const text = body('sources');
  for (const s of ['ddobuildhub', 'DDO Builder', 'DDO forums', 'DDO wiki', 'DDO Compendium', 'DDO Audit', 'Standing Stone Games']) assert.ok(text.includes(s), s);
  assert.match(text, /We do not copy pages/);
  assert.match(text, /who wrote it and the link to the original/);
  assert.match(text, /game update it was written for/);
  assert.doesNotMatch(text, /Browse list|date we copied its facts and/);   // the copy date is not shown on any page: the page says it keeps it in the data only
  assert.match(text, /do not show it on the pages/);
  assert.match(text, /CC BY-SA 2\.5/);
  assert.ok(!/This page is being written/.test(text));
});

test('Sources lists the four evidence letters with the wording of the legend on a result', () => {
  const text = body('sources');
  const words = JSON.parse(readFileSync(join(root, 'web/src/i18n/en.json'), 'utf8'));
  for (const l of ['E', 'M', 'C', 'D']) assert.ok(text.includes(`(${l}): ${words['legend.word.' + l].slice(3)}`), l);
  assert.ok(!/Simulated|Claimed by the author/.test(text), 'the old evidence words are not shown any more');
});

test('Sources, the comparison with parses and Takedown carry the removal contact', () => {
  for (const p of ['sources', 'calibration', 'takedown', 'credits']) {
    assert.ok(page(p).includes('Kmilo06'), p);
    assert.ok(!page(p).includes('{{'), p + ' has an unfilled placeholder');
  }
});

test('Calibration says what was compared, the gap and the limit, and dates the replayed figures', () => {
  const text = body('calibration');
  // one set of ratios on the page: the comparison table above this part
  assert.doesNotMatch(text, /\d+(\.\d+)? times/);
  assert.match(text, /on the model of 6 December 2026/);
  assert.match(text, /self-reported/);
  assert.match(text, /not set to match in-game parses/);
  assert.match(text, /lower, middle or upper third of the library builds of its own style/);
  assert.match(text, /never with a position number/);
  assert.doesNotMatch(text, /lists show groups, not ranks|Sharing a group/);
  assert.match(text, /nothing has been compared since/);
  assert.match(text, /82\.2/);
  assert.ok(!/to be replayed/.test(text));
});

test('Calibration writes no absolute damage figure and no claim of rank agreement', () => {
  const text = body('calibration');
  assert.ok(!/\d[\d,. ]*\s*DPS\b/i.test(text));
  assert.match(text, /no claim about how well the model orders builds/);
});

test('Takedown has a removal-by-author procedure: all builds at once, warn the first group, right of reply', () => {
  const text = body('takedown');
  assert.match(text, /Removal by author/);
  assert.match(text, /all of them to go at once/);
  assert.match(text, /author name as it shows on your posts/);
  assert.match(text, /author-removals\.json/);
  assert.match(text, /upper third of its style and you want it removed, message us: we do it within 24 hours/);
  assert.doesNotMatch(text, /Browse list|first group of a category|we tell the authors/);
  assert.match(text, /right of reply/);
  assert.match(text, /within 24 hours/);
});

test('Credits name authors as their posts do and no longer promise to name only those who agreed (D-R0-1)', () => {
  const text = body('credits');
  assert.ok(!/only where they agreed/.test(text));
  assert.match(text, /named as their own post names them, with a link to the original/);
  assert.match(text, /No author has endorsed this site/);
  assert.match(text, /Removal by author/);
});

test('the footer navigation reaches every new page from every new page', () => {
  for (const p of ['model', 'improve', 'kb', 'takedown']) {
    const html = file(p);
    for (const href of ['/kb', '/model', '/improve', '/takedown']) assert.ok(html.includes('href="' + href + '"'), p + ' ' + href);
  }
});

// The method page describes what the site shows. Batch 2 shows the placement among library builds and the leveling estimate,
// and has no Experimental tag: the page must not say the opposite.
test('Method describes the four answers, the placement in thirds and the leveling estimate, and none of what was removed', () => {
  const text = body('method');
  assert.match(text, /how hard the build hits, whether it follows the rules, how it levels and how far it solos in Reaper/);
  assert.match(text, /lower, middle or upper third/);
  assert.match(text, /never a position number/);
  assert.doesNotMatch(text, /Experimental/);
  assert.doesNotMatch(text, /not part of this version|is not shown on this site\. None of them/);
  assert.doesNotMatch(text, /Not shown on this site: Top Gear, leveling/);
  assert.match(text, /The Reaper figure is rough: it was checked against very few players/);
  assert.match(text, /matched 8 of 455 values/);
  assert.doesNotMatch(text, /What the page may claim|Current numbers|Leveling tests|Badge: verified rule/);
  assert.match(text, /one player alone on Reaper 1, never on Elite or below/);              // the owner's reading of the solo leveling figure
  assert.match(text, /a step of the scale \(R1 to R3, R4 to R6, R7 or more\), not one skull/);
  assert.match(text, /two to four library builds is drawn without a verdict/);
});

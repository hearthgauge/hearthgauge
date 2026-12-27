// Release 0 tone guard (plan R0.4, O11, D-R0-2): no superlative, no ranking vocabulary and no "Measured" anywhere the
// reader can see text. Scans the three dictionaries, the dev catalogue, every web/*.html, the KB export web/kb/**
// (when present) and policy/legal/*.md. Lots C and E write their texts under the same list: they only need to run this file.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, existsSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');
const web = join(root, 'web');

// Case-insensitive. `#1` is refused only when it is not the start of a longer token (colours such as #10131a).
export const FORBIDDEN = [
  ['best', /\bbest\b/i], ['optimal', /\boptimal(?:e|ly)?\b/i], ['perfect', /\bperfect(?:ly)?\b/i],
  ['meilleur', /\bmeilleur(?:e|s|es)?\b/i], ['parfait', /\bparfait(?:e|s|es|ement)?\b/i],
  ['#1', /#1(?![0-9A-Za-z])/], ['n°1', /\bn\s?°\s?1\b/i], ['top build', /\btop[- ]builds?\b/i],
  ['tier list', /\btier[- ]?lists?\b/i], ['gate', /\bgates?\b/i], ['model units', /\bmodel units\b/i],
];
// D-R0-2: the capitalised word "Measured" does not exist in Release 0 (a lower-case "measured or sourced" is the evidence legend of the engine).
const MEASURED = /\bMeasured\b/;

// Known texts of files that lot D does not own, each with the request that asks their owner to reword them
// (the maintainers' request list, not in this tree). The scan fails on anything else, and the list shrinks as the owners answer.
export const KNOWN = [
  // (The two "model units" texts of the old build page went with the model figure of that page: batch 2 shows the same figures as a result.)
  { file: 'web/src/i18n/catalogue.en.json', key: 'legend.m', word: 'Measured', owner: 'G' },
  { file: 'web/src/i18n/catalogue.en.json', key: 'notice.units', word: 'model units', owner: 'G' },
];

const rel = (p) => relative(root, p).split('\\').join('/');
function walk(dir, ok) {
  if (!existsSync(dir)) return [];
  const out = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) out.push(...walk(p, ok));
    else if (ok(p)) out.push(p);
  }
  return out;
}

export function scanFiles() {
  const files = [];
  for (const f of ['en.json', 'en.build.json', 'en.kb.json', 'catalogue.en.json']) files.push(join(web, 'src/i18n', f));
  for (const f of readdirSync(join(web, 'src/i18n'))) if (/^en\.(bench|tools)(\.[\w-]+)?\.json$/.test(f)) files.push(join(web, 'src/i18n', f));
  for (const f of ['src/i18n/en.improve.json', 'config/questions.json', 'config/changes.json']) files.push(join(web, f));
  for (const f of readdirSync(web)) if (f.endsWith('.html')) files.push(join(web, f));
  files.push(...walk(join(web, 'kb'), (p) => p.endsWith('.json')));
  files.push(...walk(join(root, 'policy/legal'), (p) => p.endsWith('.md')), join(root, 'policy/updates.md'));
  return files.filter((f) => existsSync(f));
}

// One entry per line of text, with its key when the file is a flat JSON dictionary (so a hit can name the key).
function texts(file) {
  const raw = readFileSync(file, 'utf8');
  if (!file.endsWith('.json') || !raw.trim()) return raw.split('\n').map((text) => ({ text }));
  const j = JSON.parse(raw);
  const flat = j.messages && !Array.isArray(j.messages) ? j.messages : j;
  if (flat && typeof flat === 'object' && Object.values(flat).every((v) => typeof v === 'string')) {
    return Object.entries(flat).map(([key, text]) => ({ key, text }));
  }
  // KB export files: scanned line by line. A `quote` is the build author's own words, shown quoted and labelled as theirs
  // (D-R0-1), and `unit_label` is the contract's fixed label; neither is our wording.
  const lib = /\/kb\/(threads|documents)\.json$/.test(file.split('\\').join('/')) ? JSON.parse(raw) : null;
  if (lib) {
    // Library lists: a title is the thread author's or the document's own words (like a build name); the summary is ours. One entry per row, title left out.
    return (lib.threads || lib.documents).map((r) => ({ text: JSON.stringify({ ...r, title: undefined }).replace(GAME_NAMES, ' ') }));
  }
  return raw.split('\n').filter((l) => !/^\s*"(quote|unit_label)":/.test(l)).map((text) => ({ text: file.includes('/kb/') ? text.replace(GAME_NAMES, ' ') : text }));
}

// Game names that contain a forbidden word (the feats 'Perfect Two Weapon Fighting', 'Perfect TWF', 'Perfect Pinnacle', the Shield Mastery rank 'Perfect', the
// city 'Baldur's Gate') and a denial ('not optimal', 'no single optimal set': a summary saying a build is NOT the optimal one is not a ranking).
// Removed from KB texts before the scan; nothing else is.
const GAME_NAMES = new RegExp([
  String.raw`\bPerfect (?:Two[- ]Weapon Fighting|Two[- ]Handed Fighting|Single[- ]Weapon Fighting|Dodge|Ranged Fighting|Shot|Pinnacle|TWF|THF|SWF|2HF)\b`,
  String.raw`\bup to Perfect\b`, String.raw`\bBaldur's Gate\b`,
  String.raw`\b(?:not|nor|neither|no single|far from|cannot be) optimal\b`,
].join('|'), 'gi');

const stripTags = (s) => s.replace(/<style[\s\S]*?<\/style>/g, '').replace(/<meta [^>]*>/g, '').replace(/<[^>]+>/g, ' ');
const known = (file, entry, word) => KNOWN.some((k) => k.file === file && k.word === word && (k.key ? k.key === entry.key : entry.text.includes(k.text)));

export function findings() {
  const out = [];
  for (const f of scanFiles()) {
    const name = rel(f);
    for (const entry of texts(f)) {
      const text = name.endsWith('.html') ? stripTags(entry.text) : entry.text;
      for (const [word, rx] of FORBIDDEN) if (rx.test(text) && !known(name, entry, word)) out.push(`${name}${entry.key ? ' [' + entry.key + ']' : ''}: "${word}" in: ${text.trim().slice(0, 100)}`);
      if (MEASURED.test(text) && !known(name, entry, 'Measured')) out.push(`${name}${entry.key ? ' [' + entry.key + ']' : ''}: "Measured" in: ${text.trim().slice(0, 100)}`);
    }
  }
  return out;
}

test('the scan covers the dictionaries, the pages and the legal texts', () => {
  const names = scanFiles().map(rel);
  for (const need of ['web/src/i18n/en.json', 'web/src/i18n/en.kb.json', 'web/src/i18n/catalogue.en.json', 'web/kb.html', 'web/model.html',
    'policy/legal/calibration.md', 'web/improve.html', 'policy/legal/sources.md', 'policy/legal/about.md', 'policy/legal/privacy.md']) {
    assert.ok(names.includes(need), need);
  }
});

test('no forbidden word and no "Measured" in any text the reader can see', () => {
  assert.deepEqual(findings(), []);
});

test('the patterns catch what they must and leave colours and plain words alone', () => {
  const hit = (s) => FORBIDDEN.filter(([, rx]) => rx.test(s)).map(([w]) => w);
  assert.deepEqual(hit('The best build'), ['best']);
  assert.deepEqual(hit('Le meilleur choix'), ['meilleur']);
  assert.deepEqual(hit('Un build parfait'), ['parfait']);
  assert.deepEqual(hit('Ranked #1 overall'), ['#1']);
  assert.deepEqual(hit('Classé n°1'), ['n°1']);
  assert.deepEqual(hit('A Tier List of builds'), ['tier list']);
  assert.deepEqual(hit('the top build'), ['top build']);
  assert.deepEqual(hit('Through the gate'), ['gate']);
  assert.deepEqual(hit('In arbitrary model units'), ['model units']);
  assert.deepEqual(hit('theme-color #10131a, a bestowed gift, aggregate, perfectly'), ['perfect']);
  assert.ok(MEASURED.test('Measured in game') && !MEASURED.test('measured or sourced'));
});

test('every known exception still exists (the list cannot go stale)', () => {
  for (const k of KNOWN) {
    const f = join(root, k.file);
    assert.ok(existsSync(f), k.file);
    const entries = texts(f);
    const word = k.word === 'Measured' ? MEASURED : FORBIDDEN.find(([w]) => w === k.word)[1];
    const present = entries.some((e) => (k.key ? e.key === k.key : e.text.includes(k.text)) && word.test(k.file.endsWith('.html') ? stripTags(e.text) : e.text));
    assert.ok(present, `${k.file} ${k.key || k.text} no longer says "${k.word}": remove the exception`);
  }
});

test('the library dictionary has no rank word, no position and no "score"; the answers dictionary says where a build stands in thirds, never in a number', () => {
  const kb = JSON.parse(readFileSync(join(web, 'src/i18n/en.kb.json'), 'utf8'));
  const text = Object.values(kb).join('\n');
  assert.ok(!/\b(rank|ranked|ranking|position)\b/i.test(text), 'a rank word in en.kb.json');
  assert.ok(!/\bscore\b/i.test(text));
  const en = JSON.parse(readFileSync(join(web, 'src/i18n/en.json'), 'utf8'));
  for (const [k, v] of Object.entries(en)) if (k.startsWith('hit.') || k.startsWith('level.')) assert.ok(!/\b(rank|ranked|ranking|position|#\d)\b/i.test(v), k);
});

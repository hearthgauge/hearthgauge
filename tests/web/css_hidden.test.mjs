// A class that hides must name what it hides: a bare ".off{visibility:hidden}" once hid every line "not counted" of the data page and the set tiers not reached.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';

const src = new URL('../../web/src/', import.meta.url);
test('no style sheet hides by a bare state class', () => {
  for (const f of readdirSync(src, { recursive: true }).filter((x) => x.endsWith('.css'))) {
    const css = readFileSync(new URL(f, src), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
    for (const [, sel, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (!/visibility:\s*hidden|display:\s*none/.test(body)) continue;
      for (const one of sel.split(',')) assert.doesNotMatch(one.trim(), /^\.(off|on|next|active|open|now)$/, `${f}: ${one.trim()}`);
    }
  }
});

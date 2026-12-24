// Every number of a step of the hand calculation, by name, and why one is not the figure its statistic shows. The
// words for the letters are those of How it works (web/data/model-formulas.json). The server writes the working as a
// sentence; this reads it. 1, 100, 20 and 60 as units of the arithmetic are said once. Pure; loaded when first shown.
import { t } from '../i18n.js';
import * as fmt from './format.js';
import { fortification } from './head.js';

const NUMBER = /(?<![\w.,])\d+d\d+(?:\+\d+(?:\.\d+)?)?|(?<![\w.])\d(?:[\d,]*\d)?(?:\.\d+)?/g;
const num = (s) => Number(s.replace(/,/g, ''));
// a number shown with d decimals stands for anything that rounds to it
const near = (shown, value) => { const d = (shown.split('.')[1] || '').length; return Math.abs(num(shown) - value) <= Math.max(0.51 * 10 ** -d, 0.006 + Math.abs(value) * 1e-5); };
const pct = (v) => fmt.short(v, 2);

// [{n, name, step}] in the order of the working, each number once; `step` marks the result of a step above.
export function termsOf(doc, i) {
  const chain = doc.damage.chain, step = chain[i];
  const [work, ...rest] = String(step.text).split(';');
  const note = rest.join(';');
  const stats = (step.stats || []).map((k) => ({ key: k, ...doc.stats[k] })).filter((s) => s.label);
  const stat = (key) => stats.find((s) => s.key === key || s.key.startsWith(key + '.'));
  const out = [], seen = new Set();
  const add = (n, name) => { if (name && !seen.has(n)) { seen.add(n); out.push({ n, name }); } };
  // "0.5 is the share ...", "1.075 is the attack combo", "5 missiles", "42 casts in 60 s"
  const said = new Map([...note.matchAll(/([\d,.]+) is the ([^,;]+)/g)].map((m) => [m[1], m[2]]));
  const casts = /([\d,.]+) (casts|triggers) in ([\d,.]+) s/.exec(note);
  const missiles = /(\d+) (missiles|projectiles|rays)/.exec(note);
  const faces = [...note.matchAll(/([\d,.]+) (faces of 20 hit without a threat|threat faces on 19 and 20|other threat faces) ?(?:at x(\d+(?:\.\d+)?))?/g)];
  const percent = /([\d,.]+) % of threats/.exec(note);
  const metamagic = chain.map((c) => /Spell Power from ([^;]+)/.exec(c.text)).find(Boolean);
  const up = /^With (.+)$/.exec(step.label);

  // a statistic used as it is, or said why not
  const sheet = (n, s, extra) => {
    const v = num(n);
    if (near(n, s.value)) return add(n, s.label);
    add(n, t(v > s.value ? 'desk.tm.more' : 'desk.tm.less', { label: s.label, sheet: fmt.num(s.value, 2), diff: pct(Math.abs(v - s.value)), why: extra || t('desk.tm.fight') }));
  };

  let m;
  if ((m = /^(.*?)\d+d\d+/.exec(work))) {
    const dice = /(\d+d\d+(?:\+\d+(?:\.\d+)?)?), average ([\d,.]+)\) x ([\d,.]+) \+ ([\d,.]+)/.exec(work);
    if (dice) {
      add(dice[1], t('desk.tm.dice'));
      add(dice[2], t('desk.tm.average'));
      add(dice[3], stat('weapon_dice') ? stat('weapon_dice').label : t('desk.tm.w'));
      const bonus = stat('damage_bonus');
      add(dice[4], bonus && !near(dice[4], bonus.value) ? t('desk.tm.bonus_less', { sheet: fmt.num(bonus.value), diff: pct(bonus.value - num(dice[4])) }) : t('desk.tm.bonus'));
    }
  }
  if (step.label === 'Attacks per minute' && (m = /^([\d,.]+) x \(1 \+ ([\d,.]+) \/ 100\)/.exec(work))) {
    add(m[1], t('desk.tm.base_rate'));
    if (stat('alacrity')) sheet(m[2], stat('alacrity'));
  }
  if (/\(1 \+ (?:1 x )?\([\d,.]+ \+/.test(work)) {
    for (const x of work.matchAll(/\(1 \+ (?:1 x )?\(([\d,.]+) \+ ([\d,.]+)\) \/ 100\)/g)) {
      const s = stat('spell_power') || doc.stats['spell_power.Force'];
      if (s) sheet(x[1], s, up ? t('desk.tm.while', { effect: up[1] }) : '');
      add(x[2], t('desk.tm.metamagic', { list: metamagic ? metamagic[1].trim() : '' }));
    }
    // the second half of a blend: the power while the effect is up
    for (const x of work.matchAll(/\(1 \+ \(([\d,.]+) \+ [\d,.]+\) \/ 100\) x ([\d,.]+)/g)) add(x[2], t('desk.tm.crit_up', { effect: up ? up[1] : '' }));
  }
  if ((m = /\(1 - ([\d,.]+)\) x/.exec(work)) && up) add(m[1], t('desk.tm.uptime', { effect: up[1], p: pct(num(m[1]) * 100) }));
  if (percent && (m = /x \(([\d,.]+) x \(/.exec(work))) {
    // the one number is confirmation times what gets through Fortification: named as such when the two give it back
    const fort = fortification(doc), bypass = (doc.stats.fort_bypass || {}).value || 0;
    const confirm = Number(((doc.assumptions || []).find((a) => a.key === 'p_confirm') || {}).value ?? 1);
    const through = 1 - Math.min(100, Math.max(0, fort - bypass)) / 100;
    if (fort !== null && Math.abs(confirm * through - num(percent[1]) / 100) < 0.006) {
      add(m[1], t('desk.tm.gets', { confirm: pct(confirm * 100), fort, bypass: pct(bypass), through: pct(through * 100) }));
      if (out.length) out[out.length - 1].cond = true;
    } else add(m[1], t('desk.tm.confirm'));
    const miss = [...work.matchAll(/\+ ([\d,.]+) x [\d,.]+\)/g)][0];
    if (miss) add(miss[1], t('desk.tm.unconfirm'));
  }
  for (const f of faces) {
    add(f[1], t(/without/.test(f[2]) ? 'desk.tm.plain' : 'desk.tm.threat'));
    if (f[3]) add(f[3], t(/19 and 20/.test(f[2]) ? 'desk.tm.mult_top' : 'desk.tm.mult'));
  }
  const seeker = /with Seeker \+([\d,.]+)/.exec(note);
  if (seeker) add(seeker[1], t('desk.tm.seeker'));
  if (casts) { add(casts[1], t(casts[2] === 'casts' ? 'desk.tm.casts' : 'desk.tm.triggers')); add(casts[3], t('desk.tm.seconds')); }
  if (missiles) add(missiles[1], t('desk.tm.missiles'));

  // what is left of the working, number by number
  const tokens = [...work.matchAll(NUMBER)];
  for (const [at, token] of tokens.entries()) {
    const n = token[0];
    if (seen.has(n) || /^(1|100)$/.test(n) || (n === '20' && /\/ 20/.test(work)) || (n === '60' && /\/ 60$/.test(work.trim()))) continue;
    if (said.has(n)) { add(n, said.get(n)); continue; }
    const before = chain.slice(0, i).reverse().find((c) => near(n, c.value));
    if (before) { add(n, t('desk.tm.step', { label: before.label })); out[out.length - 1].step = true; continue; }
    const s = stats.find((x) => near(n, x.value));
    if (s) { add(n, s.label); continue; }
    const times = /x\s*$/.test(work.slice(0, token.index));
    const next = tokens[at + 1];
    if (/base damage|per cast$/i.test(step.label) && /^[\d,.]+( x \d+)?$/.test(work.trim())) add(n, t('desk.tm.base'));
    else if (times && /critical/i.test(step.label)) {
      const chance = stat('spell_crit'), extra = stat('spell_crit_damage');
      add(n, chance && extra ? t('desk.tm.crit_factor', { chance: fmt.num(chance.value), bonus: fmt.num(extra.value) }) : t('desk.tm.crit_any'));
    } else if (times && /saving throw/i.test(step.label)) add(n, t('desk.tm.save'));
    else if (times && /vulnerable/i.test(step.label)) add(n, t('desk.tm.vuln'));
    else if (times && next === undefined && /dice on each/i.test(step.label)) add(n, t('desk.tm.d6'));
    else if (/Doublestrike|Doubleshot/.test(step.label) && /\(1 \+ $/.test(work.slice(0, token.index))) {
      const d = stat('doublestrike') || stat('doubleshot');
      if (d) sheet(n, d, d.value > 200 ? t('desk.tm.over200') : '');
    } else if (/Power/.test(step.label) && /\/ 100\) x \(1 \+ $/.test(work.slice(0, token.index))) add(n, t('desk.tm.pct'));
    else if (/Power/.test(step.label) && /\(1 \+ $/.test(work.slice(0, token.index))) {
      const p = stat('melee_power') || stat('ranged_power');
      if (p) sheet(n, p);
    } else if (/everything added/.test(step.label)) add(n, t('desk.tm.part'));
    else add(n, t('desk.tm.text'));
  }
  return out;
}

// Rule check (FRONTEND-8), the logic under the "Does it follow the rules?" answer (answers.js): state of the view-model `rules`
// (adapter.js), the one-line forum text, and the grouping of the "your file does not give X" notes. An absent block is
// 'unknown' and never synthesises findings from warnings. Wording: "no problem found in the rules we check",
// never "your build is legal": the word "legal" is used only as "Legal under the rules we check" (status ok).
import { t } from './i18n.js';

// 'unknown' (no block, or not checked), 'ok' (nothing to report), 'warn' (warnings only), 'issues' (at least one error).
export function ruleState(rules) {
  if (!rules || rules.status === 'not_checked') return 'unknown';
  const sev = (s) => rules.checks.filter((c) => c.severity === s).length;
  if (sev('error') > 0) return 'issues';
  return sev('warn') > 0 ? 'warn' : 'ok';          // info notes alone are not problems
}

// The word "legal" appears only when the rules block says ok, and always as "under the rules we check" (D-R0-8).
export function ruleHeadline(rules) {
  const state = ruleState(rules);
  if (state === 'unknown') return t('legal.unknown');
  if (state === 'ok') return t('legal.ok');
  if (state === 'issues') return t('legal.issues');
  return withNotes(groupFindings(rules.checks.filter((c) => c.severity === 'warn')).length);
}
// "3 points to check": with a remark on the table the page does not say that all is well; the same words on the page and in the forum text, so one never says less than the other.
export function withNotes(n) { return n === 0 ? t('rule.ok') : t(n === 1 ? 'rule.ok.one' : 'rule.ok.many', { n }); }

// Findings of the same kind become one: ten enhancements with too many ranks are one remark about ten things. `about`: what each is about; `count`: how many findings it stands for (the headline counts those, not the lines).
export function groupFindings(checks) {
  const out = [], by = new Map();
  for (const c of groupChecks(checks)) {
    const key = c.msg && c.msg.key && c.msg.key !== 'rules.assumed' ? c.severity + ' ' + c.msg.key : null;
    const about = key && c.msg.params && typeof c.msg.params.subject === 'string' && !c.msg.params.input ? c.msg.params.subject : null;
    const seen = key && by.get(key);
    if (seen) { seen.count++; if (about && !seen.about.includes(about)) seen.about.push(about); seen.evidence = leastCertain([seen.evidence, c.evidence]); continue; }
    const g = { ...c, about: about ? [about] : [], count: 1 };
    if (key) by.set(key, g);
    out.push(g);
  }
  return out;
}

// Headline plus the sentence that keeps the claim honest, as one line (forum text).
export function legalLine(rules) {
  return ruleState(rules) === 'ok' ? `${ruleHeadline(rules)}. ${t('legal.ok.note')}` : ruleHeadline(rules);
}

// The "your file does not give X, so the check assumed a value" notes say the same thing once per input: one
// finding lists them all (same severity, the lowest-trust evidence letter of the group).
const ASSUMED = 'rule.meta.undeclared';
const ORDER = { E: 0, M: 1, C: 2, D: 3 };
// The letter to print for a group of figures: the least certain one (D over C over M over E); an unknown letter counts as D.
export function leastCertain(letters) {
  return letters.reduce((worst, l) => ((ORDER[l] ?? 3) > (ORDER[worst] ?? 3) ? l : worst), letters[0] || 'E');
}
export function groupChecks(checks) {
  const same = checks.filter((c) => c.msg && c.msg.key === ASSUMED && c.severity === 'info');
  if (same.length < 2) return checks;
  const names = same.map((c) => (c.msg.params && c.msg.params.input) || '').filter(Boolean);
  const letter = leastCertain(same.map((c) => c.evidence));
  const merged = { ...same[0], evidence: letter, msg: { key: 'rules.assumed', raw: same.map((c) => c.msg.raw).join(' '), params: { names } } };
  const out = [];
  for (const c of checks) { if (c === same[0]) out.push(merged); else if (!same.includes(c)) out.push(c); }
  return out;
}

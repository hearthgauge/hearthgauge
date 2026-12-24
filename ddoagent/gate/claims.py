"""Claims of the prose about the engine's figures: superlatives and "above median" (``_claim_errors``), "pick 2 is higher than pick 3"
(``_comparison_errors``, G17) and leveling statements checked against the sidecar (``_leveling_errors``, G18).  Depends on ``base``,
``metrics``, ``numbers``, ``runs``, ``prose``.
"""
from __future__ import annotations

import dataclasses
import re

from .base import _excerpt, _msg, _sentences
from .metrics import _FAMILY_RE
from .numbers import _blank
from .runs import _Env, _Loaded
from .prose import _ORD, _ORD_RE, _OTHER_PICK_RE, PROSE_FIELDS, _split_sentences


_SUP_DPS = re.compile(r"\b(?:highest|maximum|max|top|best|strongest|greatest|maximal)\b(?:\W+\w+){0,2}?\W+(?:damage|dps)\b|\b(?:meilleurs?|plus\s+(?:haut|[ée]lev[ée]|fort)s?|maximum|maximal(?:e|es|s)?)\b(?:\W+\w+){0,2}?\W+(?:d[ée]g[âa]ts|dps)\b|hits? hardest|frappe le plus fort|le plus de d[ée]g[âa]ts|\bmost (?:damaging|destructive|deadly)\b|\bhardest[- ]hit(?:ter|ting)s?\b|\b(?:dps|damage)[- ](?:leader|king|champion)\b|\bleader (?:en|du|de) (?:dps|d[ée]g[âa]ts)\b|\broi du dps\b|le plus (?:destructeur|d[ée]vastateur|meurtrier)|\bplus gros(?:ses)? (?:dps|d[ée]g[âa]ts)", re.I)     # [D] vocabulary of the unscoped / scoped superlative checks, engine loop 144, 2026-12-16


_SUP_EHP = re.compile(r"\b(?:sturdiest|most (?:durable|survivable|robust)|highest (?:ehp|survivability|hit points)|maximum (?:survivability|ehp|bulk))\b|le plus (?:solide|r[ée]sistant|robuste|costaud|endurant|tanky)|survie maximale|plus haute survie|\b(?:tankiest|toughest|beefiest|burliest|most (?:tanky|resilient|enduring))\b|\b(?:ehp|survivability|bulk) (?:leader|king|champion)\b|\bleader (?:en|de la) survie", re.I)     # [D] vocabulary, engine loop 144, 2026-12-16


_ABOVE_MED = re.compile(r"above[- ](?:the[- ])?(?:median|average)|au[- ]dessus de la (?:m[ée]diane|moyenne)|better than (?:the )?median|plus [ée]lev[ée]e? que la m[ée]diane"
                         r"|\b(?:higher|greater|more|better|stronger) than (?:the )?(?:published )?(?:median|average)|\b(?:exceeds?|beats?|surpass(?:es)?|outperforms?|tops?|over) (?:the )?(?:published )?(?:median|average)"
                         r"|(?:sup[ée]rieure?s?|meilleure?s?|plus (?:haute?|forte?|grande?)) (?:que|à) la (?:m[ée]diane|moyenne)|(?:d[ée]passe(?:nt)?|surpasse(?:nt)?|bat(?:tent)?) la (?:m[ée]diane|moyenne)", re.I)     # [D] vocabulary, engine loop 144, 2026-12-16


_SCOPE = re.compile(r"\b(?:of|among|amongst|within|from|in) (?:these|those|this|the|all|the other|your)\b|\bthan the other|\bof (?:the )?(?:four|three|five|set|list|picks|run)\b|\bparmi\b|\b(?:du|de la|des|dans le|dans la) (?:lot|run|s[ée]rie|quatre|trois|cinq|propositions)\b|\bof (?:the )?(?:lot|series)\b|\bde (?:ces|cette|la s[ée]lection|l'ensemble)\b|\bau sein\b|\bdans (?:cette|ce|la)\b|\bcompar|\brelative|\bagainst\b|\bversus\b|\bvs\b|\bcontre\b|\bpar rapport\b|\bother (?:picks|proposals|builds)|\bautres (?:propositions|builds|choix)", re.I)


_AUDIENCE = re.compile(r"\b(?:players?|joueurs?|joueuse)\b.*\b(?:wants?|veut|veulent|looking|cherche|who|qui)\b", re.I)     # "players who want the highest damage" describes the audience, not the build


_PAIRWISE = re.compile(r"\bcompar|\brelative|\bagainst\b|\bversus\b|\bvs\b|\bcontre\b|\bpar rapport\b|\bthan\b|\bother (?:picks|proposals|builds)|\bautres (?:propositions|builds|choix)", re.I)


_GOAL = re.compile(r"\b(?:your|goal|wish|asked|request|objective|but not)\b|\bvotre\b|\bobjectif\b", re.I)     # [D] "the opposite of your highest-damage goal" restates the request, not a claim about the pick, 2026-12-16


_PICK_REF = re.compile(r"\b(?:build|pick|option|proposal|proposition|choix)\s*#?(\d+)\b|\bP(\d+)\b", re.I)


_NEGATED = re.compile(r"\b(?:not|never|no|neither|nor|without|rather than|instead of|unlike)\b|n't\b|\bpas\b|\bni\b|\bsauf\b", re.I)     # [D] a negated or contrasting sentence does not assert the superlative of this pick, 2026-12-16


_CANNOT = re.compile(r"\bcannot\b|\bcan not\b|\bne (?:peut|peuvent|saurait)\b", re.I)


def _metric_keys(fam: str, sent: str) -> tuple:
    if fam == "ehp":
        return ("ehp_ratio",)
    return ("dps_ratio_lo",) if re.search(r"cautious|lower[- ]bound|dps_ratio_lo|prudent", sent, re.I) else ("dps_ratio_lo", "dps_ratio")


def _scoped_superlative_errors(sent: str, where: str, idx: int, pvalues: list) -> list:
    """"the highest damage of these picks" must name a proposal that is first among the answer's proposals by one of the metrics the sentence can mean (engine loop 134)."""
    errs = []
    if not (0 <= idx < len(pvalues)) or pvalues[idx] is None or _AUDIENCE.search(sent) or _PAIRWISE.search(sent) or _GOAL.search(sent) or _NEGATED.search(sent):
        return errs
    if any(int(a or b) != idx + 1 for a, b in _PICK_REF.findall(sent)):
        return errs     # the sentence is about another pick
    for pat, fam, code, what in ((_SUP_DPS, "dps", "claim.dps", "the highest damage"), (_SUP_EHP, "ehp", "claim.ehp", "the sturdiest")):
        if not pat.search(sent):
            continue
        keys = _metric_keys(fam, sent)
        tops = [(k, [v[k] for v in pvalues if v and isinstance(v.get(k), (int, float))]) for k in keys]
        mine = {k: pvalues[idx].get(k) for k in keys}
        if any(isinstance(mine[k], (int, float)) and vals and mine[k] >= max(vals) - TIE_EPS for k, vals in tops) or not any(isinstance(m, (int, float)) for m in mine.values()):
            continue
        best = max(max(vals) for _, vals in tops if vals)
        errs.append(_msg(code, f"{where} calls P{idx + 1} {what} of the picks (\"{_excerpt(sent)}\"), but another proposal is ahead of it by every metric the sentence can mean (best {best:.2f}). Fix: name the proposal that is first by that metric, or drop the superlative.", where))
    return errs


def _ratios_of(v: dict) -> tuple:
    """(best DPS ratio, EHP ratio) of one pick's engine values, None when absent."""
    dps_figures = [x for x in (v.get("dps_ratio_lo"), v.get("dps_ratio")) if isinstance(x, (int, float))]
    dps = max(dps_figures) if dps_figures else None
    ehp = v.get("ehp_ratio") if isinstance(v.get("ehp_ratio"), (int, float)) else None
    return dps, ehp


def _unscoped_claim_errors(sent: str, where: str, i: int, dps, ehp, scoped: bool) -> list:
    """Superlative / above-median checks of one sentence about pick i (0-based) against its own ratios; shared by the proposal fields and the summary (engine loop 144)."""
    errs = []
    if dps is not None and dps < 1.0 and _SUP_DPS.search(sent) and not scoped:
        errs.append(_msg("claim.dps", f"{where} calls this build the top or maximum damage (\"{_excerpt(sent)}\"), but its DPS ratio is {dps:.2f} (below 1.00, the published median). Fix: rewrite that sentence as 'the highest damage of these picks, {{{{P{i + 1}.dps_ratio_lo}}}} against the median 1.00 of published builds' (or drop the superlative); never use highest, maximum, top, best, strongest next to damage or DPS unless the ratio is above 1.00 and the sentence says 'of these picks'.", where))
    if ehp is not None and ehp < 1.0 and _SUP_EHP.search(sent) and not scoped:
        errs.append(_msg("claim.ehp", f"{where} calls this build the sturdiest or most survivable (\"{_excerpt(sent)}\"), but its EHP ratio is {ehp:.2f} (below 1.00, the published reference). Fix: rewrite it as 'the sturdiest of these picks, {{{{P{i + 1}.ehp_ratio}}}} against the 1.00 reference' (or drop the claim); sturdiest, most survivable, most durable are allowed only with 'of these picks'.", where))
    if _ABOVE_MED.search(sent) and not _NEGATED.search(sent):     # "does not exceed the median" is the honest statement for a pick below it
        for fam, val in (("dps", dps), ("ehp", ehp)):
            if val is not None and val < 1.0 and _FAMILY_RE[fam].search(sent):
                errs.append(_msg("claim.median", f"{where} says above median for a {fam.upper()} figure that is {val:.2f} (below the median, 1.00) (\"{_excerpt(sent)}\"). Fix: state the real position with the placeholder {{{{P{i + 1}.{'dps_ratio_lo' if fam == 'dps' else 'ehp_ratio'}}}}} and say 'below the published median'.", where))
    return errs


def _claim_errors(props: list, pvalues: list, answer: "dict | None" = None) -> list:
    """A superlative or an "above median" claim must agree with the engine's own ratios (expert 3 and 4: "highest damage" at 0.28, "above-median survivability" at 0.81)."""
    errs = []
    for i, (p, v) in enumerate(zip(props, pvalues)):
        if v is None:
            continue
        dps, ehp = _ratios_of(v)
        for k in ("title", "explanation", "best_for", "tradeoffs"):
            for sent in _sentences(p.get(k) if isinstance(p, dict) else ""):
                where = f"proposals[{i}].{k}"
                scoped = bool(_SCOPE.search(sent)) or bool(_AUDIENCE.search(sent))
                if scoped:
                    errs += _scoped_superlative_errors(sent, where, i, pvalues)
                errs += _unscoped_claim_errors(sent, where, i, dps, ehp, scoped)
    if isinstance(answer, dict) and isinstance(answer.get("summary"), str):
        for sent in _sentences(answer["summary"]):
            refs = {int(a or b) for a, b in _PICK_REF.findall(sent)}
            if len(refs) != 1:
                continue
            idx = refs.pop() - 1
            scoped = bool(_SCOPE.search(sent)) or bool(_AUDIENCE.search(sent))
            if scoped:
                errs += _scoped_superlative_errors(sent, "summary", idx, pvalues)
            if 0 <= idx < len(pvalues) and pvalues[idx] is not None and not (_NEGATED.search(sent) or _GOAL.search(sent) or _CANNOT.search(sent)):     # a refusal of the claim ("I cannot call any of them above-median") is not the claim
                dps, ehp = _ratios_of(pvalues[idx])
                errs += _unscoped_claim_errors(sent, "summary", idx, dps, ehp, scoped)
    return errs


# --- comparisons between picks
_DPS_FAM = re.compile(r"\bdps\b|damage|d[ée]g[âa]ts|hits? (?:harder|hard)|offen[cs]e|offensif|kills?\b|burst", re.I)


_EHP_FAM = re.compile(r"\behp\b|surviv|sturd|tank|durab|robust|solid|toughn?|tough\b|r[ée]sist|\bsurvie\b|bulk|hit points|points de vie", re.I)


_HIGH_RE = re.compile(r"\b(?:higher|greater|stronger|better|beats?|exceeds?|outperforms?|outdamages?|outclasses|sturdier|tougher|deadlier|more (?:damage|dps|durable|survivable|robust|solid|ehp))\b"
                      r"|plus (?:[ée]lev[ée]e?s?|fort(?:e|es|s)?|haut(?:e|es|s)?|puissant(?:e|es|s)?|solide|solides|r[ée]sistant(?:e|es|s)?|robuste|robustes)|sup[ée]rieur|meilleur|devance|d[ée]passe|surpasse|plus de (?:d[ée]g[âa]ts|survie)", re.I)


_LOW_RE = re.compile(r"\b(?:lower|weaker|worse|trails?|lags?|behind|below|less (?:damage|dps|durable|survivable|robust|solid|ehp)|fragile(?:r)?)\b"
                     r"|moins (?:[ée]lev[ée]e?s?|fort(?:e|es|s)?|solide|solides|r[ée]sistant(?:e|es|s)?|robuste|robustes|de (?:d[ée]g[âa]ts|survie)|bon|bonne)|plus (?:faible|faibles|bas|basse|fragile|fragiles)|inf[ée]rieur|en dessous|derri[èe]re", re.I)


TIE_EPS = 0.01     # [D] two ratios closer than this are a tie: a 'higher'/'lower' claim between them is a warning, not an error


def _metric_pair(fam: str, v: dict) -> tuple:
    if fam == "dps":
        return tuple(v.get(k) if isinstance(v.get(k), (int, float)) else None for k in ("dps_ratio_lo", "dps_ratio"))
    return (v.get("ehp_ratio") if isinstance(v.get("ehp_ratio"), (int, float)) else None,)


def _direction_holds(a: dict, b: dict, fam: str, high: bool):
    """True/False when the claim 'a is higher (lower) than b' agrees with the engine on the metric family; None when a value is missing."""
    pa, pb = _metric_pair(fam, a), _metric_pair(fam, b)
    verdicts = []
    for x, y in zip(pa, pb):
        if x is None or y is None:
            continue
        verdicts.append((x - y > TIE_EPS) if high else (y - x > TIE_EPS))
    if not verdicts:
        return None
    return any(verdicts)       # contradicted only when every available figure contradicts the claim


def _comparison_errors(props: list, pvalues: list, answer: dict, warnings: list) -> list:
    errs = []
    n = len(props)
    jobs = [("summary", answer.get("summary"), None)]
    for i, p in enumerate(props):
        for k in PROSE_FIELDS:
            if isinstance(p, dict) and isinstance(p.get(k), str):
                jobs.append((f"proposals[{i}].{k}", p[k], i))
    for where, text, own in jobs:
        for sent in _split_sentences(text):
            _comparison_of_sentence(sent, where, own, n, pvalues, errs, warnings)
    return errs


def _comparison_of_sentence(sent: str, where: str, own, n: int, pvalues: list, errs: list, warnings: list) -> None:
    """Checks one sentence of the form "pick a is higher (lower) than pick b" on a DPS or EHP keyword against the engine figures."""
    fam = "dps" if _DPS_FAM.search(sent) and not _EHP_FAM.search(sent) else ("ehp" if _EHP_FAM.search(sent) and not _DPS_FAM.search(sent) else None)
    if fam is None:
        return
    hi, lo = _HIGH_RE.search(sent), _LOW_RE.search(sent)
    if bool(hi) == bool(lo):
        return
    m = hi or lo
    if _NEG_RE.search(sent[max(0, m.start() - 24):m.start()]):
        return
    picks = _compared_picks(sent, m, own)
    if picks is None:
        return
    a, b = picks
    if not (1 <= a <= n and 1 <= b <= n) or pvalues[a - 1] is None or pvalues[b - 1] is None:
        return
    holds = _direction_holds(pvalues[a - 1], pvalues[b - 1], fam, high=bool(hi))
    if holds is False:
        _report_comparison(sent, where, a, b, fam, bool(hi), pvalues, errs, warnings)


def _compared_picks(sent: str, m, own):
    """``(a, b)``: the two picks a comparator ``m`` of the sentence relates (the sentence's own pick against the one it names), or None."""
    refs = []
    for mm in _OTHER_PICK_RE.finditer(sent):
        k = next((g for g in mm.groups() if g), None)
        if k and k.isdigit():
            refs.append((mm.start(), int(k)))
    for mm in _ORD_RE.finditer(sent):
        k = _ORD.get(mm.group(1).lower())
        if k:
            refs.append((mm.start(), k))
    refs.sort()
    named_first = len(refs) == 1 and refs[0][0] < m.start() and not sent.startswith("{{", refs[0][0]) and re.fullmatch(r"(?:\W|\b(?:the|and|but|so|also|then)\b)*", sent[:refs[0][0]], re.I) is not None   # a placeholder is a figure, not a subject; "Compared with pick 2, ..." names the object
    order = []
    for _, k in refs:
        if k not in order:
            order.append(k)
    if len(order) >= 2:
        a, b = order[0], order[1]
        # a comparator word must sit between the two references for the pair form
        lo_pos, hi_pos = refs[0][0], refs[-1][0]
        if m.start() < lo_pos or m.start() > hi_pos:
            return None
    elif len(order) == 1 and own is not None and order[0] != own + 1:
        a, b = own + 1, order[0]
        if named_first:             # "Pick 2 has higher damage than this build": the named pick is the subject
            a, b = b, a
    else:
        return None
    return a, b


def _report_comparison(sent: str, where: str, a: int, b: int, fam: str, high: bool, pvalues: list, errs: list, warnings: list) -> None:
    """A contradicted comparison is an error; between two ratios closer than ``TIE_EPS`` it is a ``claim.compare_tie`` warning."""
    metric = "dps_ratio_lo" if fam == "dps" else "ehp_ratio"
    va, vb = pvalues[a - 1].get(metric), pvalues[b - 1].get(metric)
    word = "higher" if high else "lower"
    shown = f"{va:.2f} vs {vb:.2f}" if isinstance(va, (int, float)) and isinstance(vb, (int, float)) else "see the values"
    truth = ("equal at two decimals" if isinstance(va, (int, float)) and isinstance(vb, (int, float)) and abs(va - vb) <= TIE_EPS
             else ("pick %d is higher" % (a if (va or 0) > (vb or 0) else b)))
    msg = _msg("claim.compare", f"{where} says pick {a} is {word} than pick {b} on {fam.upper()} (\"{_excerpt(sent)}\"), but the engine figures ({metric}) are {shown} ({truth}). Fix: reverse the comparison, or write both figures with placeholders: {{{{P{a}.{metric}}}}} against {{{{P{b}.{metric}}}}}.", where)
    tie = isinstance(va, (int, float)) and isinstance(vb, (int, float)) and abs(va - vb) <= TIE_EPS
    (warnings if tie else errs).append(dataclasses.replace(msg, code="claim.compare_tie") if tie else msg)


#
# Applies to proposals whose run folder holds a leveling sidecar (``proposals/<id>.leveling.json``, written when the Intent carries a
# ``leveling`` preset). The sidecar is the only source of truth; the rules (what is deliberately not checked is listed last):
#   leveling.dead_zone      a sentence about a "dead zone" / "zone morte" must quote levels inside a dead zone of the sidecar; it may not
#                           invent one when the sidecar has none, and it may not deny one that exists ("no dead zone").
#   leveling.online         "comes online at N" / "devient operationnel au niveau N" must equal the sidecar's online_level.
#   leveling.level_of       a sentence naming exactly one feat or enhancement of the plan with a level must give a level at which the plan
#                           buys it; a sentence naming a class of the plan with a switch verb must give a level where the class changes.
#   leveling.absolute_claim "comfortable / easy / safe" on a named difficulty (Elite, Hard, Reaper, ...), or "comfortable at level N",
#                           without a negation or a relative marker in the sentence, is an absolute promise: refused (LQ-15).
#   leveling.disclosure     the answer must say in its own words (a) that there is no monster / quest / timing reference and (b) that the plan
#                           is report-only / relative / not a promise.  The Markdown also prints both disclosures verbatim.
# Warnings: leveling.plan_missing (intent asks for leveling but a proposal has no sidecar), leveling.request_unserved (the request talks
# about leveling but the intent has none).
# Not checked: Comfort decimals are not offered and typed ones fail the number gate; quest names and XP routes are not in the plan.
LEVEL_REF = re.compile(r"\b(?:levels?|lvl|lv|niveaux?|nv)\.?\s*(\d{1,2})(?:\s*(?:-|–|to|through|a|à|et|and)\s*(\d{1,2}))?\b|\bL(\d{1,2})\b", re.I)


_DEAD_RE = re.compile(r"\b(?:dead\s+(?:zone|zones|stretch|stretches|levels?|spots?)|zones?\s+mortes?|niveaux\s+morts?|plages?\s+mortes?)\b", re.I)


_ONLINE_RE = re.compile(r"\b(?:(?:comes?|came|becomes?|gets?|goes|is|are|turns?|online)\s+(?:fully\s+)?online|online\s+(?:at|from|by)|(?:devient|deviennent|passe|est|sont|sera|serait)\s+(?:pleinement\s+|vraiment\s+)?(?:op[eé]rationnels?|jouables?|en\s+ligne|viables?)|en\s+ligne)\b", re.I)


# NOTE: the single _NEG_RE of this package. Until the split, a first, narrower _NEG_RE (not|no|never|...) was defined above _comparison_errors and
# silently shadowed by this one before any call, so the comparison check has always used this definition.
_NEG_RE = re.compile(r"\b(?:not|no|never|none|nothing|without|cannot|can't|isn't|aren't|doesn't|don't|won't|ne|n'|pas|aucun\w*|jamais|sans|ni|pas\s+de|zero)\b|n['’]t\b|relative\w*|relatif\w*|compar\w*|versus|against|par\s+rapport|rapport[ée]", re.I)


_DIFF_RE = re.compile(r"\b(?:elite|hard|normal|reaper|casual|r\d{1,2}|heroic|difficult\w*|difficult[eé]s?)\b", re.I)


_COMFORT_RE = re.compile(r"\b(?:comfortabl\w*|confortabl\w*|easy|easily|easier|facile\w*|safe|safely|sans\s+souci|effortless\w*|trivial\w*|breeze|guarantee\w*|garanti\w*|soloable|solotable|tranquille\w*|crush\w*|steamroll\w*|cakewalk|smooth\w*|dominat\w*|no\s+problems?|without\s+(?:any\s+)?(?:trouble|problems?|issues?|difficult\w*)|sans\s+(?:aucun\s+)?probl[eè]mes?)\b", re.I)


# a negator right before the comfort word ("not easy", "never comfortable", "pas facile"): the only thing that excuses a claim made next to a difficulty
_NEG_BEFORE_COMFORT = re.compile(r"(?:\b(?:not|never|no|without|pas|jamais|ni|sans)|n['’]t)\s+(?:\w+\s+){0,2}" + _COMFORT_RE.pattern, re.I)


_HARD_DIFF_RE = re.compile(r"\b(?:elite|hard|reaper|r\d{1,2})\b", re.I)


def _absolute_comfort(clean: str, refs: list) -> bool:
    """G18 absolute claim. Next to Elite / Hard / Reaper a relative or hedge marker does not excuse it ("relative to other builds it is comfortable
    on Elite", "easy on Elite, not a promise though": review findings R6-14/15); only a negator right before the comfort word does."""
    if not _COMFORT_RE.search(clean):
        return False
    if _HARD_DIFF_RE.search(clean):
        return not _NEG_BEFORE_COMFORT.search(clean)
    return not _NEG_RE.search(clean) and bool(_DIFF_RE.search(clean) or refs)


_PRESET_TOKEN = re.compile(r"\b(?:comfortable|late|tr|hardcore|epic)-[a-z0-9-]+\b", re.I)


_NO_MONSTER = re.compile(r"(?=.*\b(?:monsters?|monstres?|quests?|qu[eê]tes?|timing|chronom\w*|difficult\w*|difficult[eé]s?)\b)(?=.*(?:\bno\b|\bnot\b|\bnever\b|\bwithout\b|n['’]t\b|\baucun\w*|\bpas\b|\bsans\b|\bni\b))", re.I | re.S)


_TRUST = re.compile(r"report[- ]only|only a report|a report on|rapport\s+seulement|simple\s+rapport|indicatif|not a (?:promise|guarantee)|no (?:promise|guarantee)|pas une (?:promesse|garantie)|aucune? (?:promesse|garantie)|ne (?:promet|garantit)\w*|relative(?:ly)?\b|relatif\w*|relativement", re.I)


_SWITCH_RE = re.compile(r"\b(?:switch\w*|swap\w*|take[sn]?|taking|start\w*|begin\w*|add\w*|enter\w*|multiclass\w*|dip\w*|chang\w*|pass(?:e|es|ing)?|bascul\w*|pren\w+|commenc\w*|ajout\w*|quitt\w*)\b", re.I)


_LEVELING_REQ = re.compile(r"level(?:l)?ing|level(?:l)?ed? up|level(?:l)?er|solo level|pour monter|monter (?:un|le|ce|mon|son|cette|une)\b|monter de niveau|monter en niveau|first life|premi[eè]re vie|\bTR\b|true reincarn|reincarn|r[eé]incarn|\bxp\b|1 ?(?:-|à|a|to) ?20\b", re.I)


def _ref_levels(sent: str) -> list:
    out = []
    for m in LEVEL_REF.finditer(sent):
        a, b, c = m.group(1), m.group(2), m.group(3)
        if c:
            out.append(int(c))
            continue
        lo = int(a)
        out.append(lo)
        if b:
            hi = int(b)
            out += list(range(lo + 1, hi + 1)) if lo < hi <= 36 else [hi]
    return out


def _lv_facts(ld: "_Loaded") -> dict | None:
    try:
        from ddoagent import leveling_tool as lt
    except Exception:       # noqa: BLE001 - a sibling module that is missing or half written must not break the gate
        return None
    sc = lt.load_sidecar(ld.run_dir, ld.proposal_id)
    if sc is None:
        return None
    f = lt.sidecar_facts(sc)
    f["_sc"] = sc
    return f


def _mentions_name(sent_norm: str, table: dict) -> list:
    """Normalised names of ``table`` found as whole words in the normalised sentence, longest first, without names contained in a longer hit."""
    hits = [n for n in table if n and re.search(r"(?<![a-z0-9+])" + re.escape(n) + r"(?![a-z0-9+])", sent_norm)]
    hits.sort(key=len, reverse=True)
    out = []
    for h in hits:
        if not any(h in o for o in out):
            out.append(h)
    return out


def _leveling_sentence_errors(sent: str, where: str, F: dict, errs: list) -> None:
    from ddoagent import leveling_tool as lt
    clean = _blank(_PRESET_TOKEN.sub(" ", sent))
    refs = _ref_levels(clean)
    neg = bool(_NEG_RE.search(clean))
    ex = _excerpt(sent)
    _dead_zone_errors(clean, refs, ex, where, F, errs)
    _online_level_errors(clean, neg, ex, where, F, errs)
    sn = lt.norm(clean)
    if refs:
        names = _named_level_errors(sn, refs, ex, where, F, errs)
        _class_switch_errors(clean, refs, names, ex, where, F, errs)
    if _absolute_comfort(clean, refs):
        errs.append(_msg("leveling.absolute_claim", f"{where} promises comfort in absolute terms (\"{ex}\"). The leveling plan is relative and has no monster reference. Fix: rewrite it as a comparison ('compared with other leveling builds, level N is at or above the band's target') and never pair comfortable, easy or safe with Elite, Hard, Reaper or a level.", where))


def _dead_zone_errors(clean: str, refs: list, ex: str, where: str, F: dict, errs: list) -> None:
    """A dead-zone sentence must agree with the plan's dead zones (none invented, none denied, quoted levels inside one)."""
    zones = F["dead_zones"]
    if _DEAD_RE.search(clean):
        denied = bool(re.search(r"\b(?:no|not|never|none|zero|without|aucune?|jamais|pas\s+de|sans)\b|n['’]t\b", clean, re.I))
        if zones and denied and not refs:
            errs.append(_msg("leveling.dead_zone", f"{where} says there is no dead zone (\"{ex}\") but the leveling plan has {', '.join(f'{a}-{b}' if a != b else str(a) for a, b in zones)}. Fix: name the dead zone with its levels as get_leveling_plan lists it.", where))
        elif not denied:
            if not zones:
                errs.append(_msg("leveling.dead_zone", f"{where} claims a dead zone (\"{ex}\") but the leveling plan lists none. Fix: say the plan shows no dead zone, and describe only the states below_target levels it lists (or drop the sentence).", where))
            else:
                bad = [L for L in refs if L not in F["dead_levels"]]
                if bad:
                    errs.append(_msg("leveling.dead_zone", f"{where} puts a dead zone at level(s) {sorted(set(bad))} (\"{ex}\") but the plan's dead zones are {', '.join(f'{a}-{b}' if a != b else str(a) for a, b in zones)}. Fix: use exactly those levels.", where))


def _online_level_errors(clean: str, neg: bool, ex: str, where: str, F: dict, errs: list) -> None:
    """A claim that the build comes online at level N must equal the plan's online_level."""
    m = _ONLINE_RE.search(clean)
    if m and not neg:
        tail = clean[m.start():]
        nums = _ref_levels(tail) or [int(x) for x in re.findall(r"(?<![\d.,])(\d{1,2})(?![\d.,%])", tail)[:1]]
        on = F.get("online_level")
        if nums and on is not None and nums[0] != on:
            errs.append(_msg("leveling.online", f"{where} says the build comes online at level {nums[0]} (\"{ex}\") but the plan's online_level is {on}. Fix: write level {on}, or drop the claim.", where))
        elif nums and on is None:
            errs.append(_msg("leveling.online", f"{where} gives an online level (\"{ex}\") but the plan has none (the build never reaches the band's target). Fix: say the plan finds no online level.", where))


def _named_level_errors(sn: str, refs: list, ex: str, where: str, F: dict, errs: list) -> list:
    """Feats and enhancements named with a level must be bought at that level; returns the names found (the class check needs them)."""
    feats = _mentions_name(sn, F["feat_levels"])
    aps = _mentions_name(sn, F["ap_levels"])
    names = feats + [a for a in aps if not any(a in f or f in a for f in feats)]
    if len(names) == 1:
        allowed = F["feat_levels"].get(names[0]) or F["ap_levels"].get(names[0]) or set()
        bad = [L for L in refs if L not in allowed]
        if allowed and bad and len(set(refs)) <= 2:
            errs.append(_msg("leveling.level_of", f"{where} places {names[0]!r} at level {sorted(set(bad))[0]} (\"{ex}\") but the plan buys it at level(s) {sorted(allowed)}. Fix: use one of those levels.", where))
    elif 2 <= len(names) <= 3 and len(set(refs)) <= 3:
        # several names, few levels: the pairing is ambiguous, but a name none of whose plan levels is quoted is wrong (review finding R6-16)
        for nm in names:
            allowed = F["feat_levels"].get(nm) or F["ap_levels"].get(nm) or set()
            if allowed and not (allowed & set(refs)):
                errs.append(_msg("leveling.level_of", f"{where} gives level(s) {sorted(set(refs))} (\"{ex}\") but the plan buys {nm!r} at level(s) {sorted(allowed)}. Fix: use those levels, one name per sentence if they differ.", where))
                break
    return names


def _class_switch_errors(clean: str, refs: list, names: list, ex: str, where: str, F: dict, errs: list) -> None:
    """A switch to a class of the plan must be quoted at a level where the class changes."""
    cls = [c for c in F["classes"] if re.search(r"\b" + re.escape(c) + r"\b", clean) and c in F["classes"]]
    if len(F["classes"]) > 1 and len(cls) == 1 and _SWITCH_RE.search(clean) and not names and len(set(refs)) == 1:
        ok = F["class_change_levels"] | {L - 1 for L in F["class_change_levels"]}
        if refs[0] not in ok:
            errs.append(_msg("leveling.level_of", f"{where} switches to {cls[0]} at level {refs[0]} (\"{ex}\") but the plan's class changes happen at level(s) {sorted(F['class_change_levels'])}. Fix: use those levels.", where))


def _leveling_errors(props: list, loaded: list, answer: dict, env: "_Env", warnings: list) -> tuple:
    """``(errors, facts_by_proposal_index)``."""
    errs: list = []
    facts: dict = {}
    for i, ld in enumerate(loaded):
        if ld is None:
            continue
        f = _lv_facts(ld)
        if f is not None:
            facts[i] = f
    _leveling_request_warnings(loaded, facts, answer, env, warnings)
    if not facts:
        return errs, facts
    for i, f in facts.items():
        p = props[i] if i < len(props) and isinstance(props[i], dict) else {}
        for k in PROSE_FIELDS:
            for sent in _sentences(p.get(k) or ""):
                _leveling_sentence_errors(sent, f"proposals[{i}].{k}", f, errs)
    for sent in _sentences(answer.get("summary") or ""):
        if len(facts) == 1:
            _leveling_sentence_errors(sent, "summary", next(iter(facts.values())), errs)
        else:
            clean = _blank(_PRESET_TOKEN.sub(" ", sent))
            if _absolute_comfort(clean, _ref_levels(clean)):
                errs.append(_msg("leveling.absolute_claim", f"summary promises comfort in absolute terms (\"{_excerpt(sent)}\"). Fix: make it a comparison; never pair comfortable, easy or safe with a difficulty or a level.", "summary"))
    _leveling_disclosure_errors(props, facts, answer, errs)
    return errs, facts


def _leveling_request_warnings(loaded: list, facts: dict, answer: dict, env: "_Env", warnings: list) -> None:
    """Warnings: the intent asks for leveling but a proposal has no plan, or the request talks about leveling but the intent has none."""
    intent = answer.get("intent") if isinstance(answer.get("intent"), dict) else {}
    if intent.get("leveling"):
        for i, ld in enumerate(loaded):
            if ld is not None and i not in facts:
                warnings.append(_msg("leveling.plan_missing", f"proposals[{i}] has no leveling plan although the intent asks for leveling. Fix: describe the build without leveling claims, or run_generator again with the leveling preset.", f"proposals[{i}]"))
    elif env.request and _LEVELING_REQ.search(env.request) and answer.get("status") in ("answered", "short"):
        warnings.append(_msg("leveling.request_unserved", "the request seems to ask how to level a build but the intent has no `leveling` preset. Fix: if it does, call run_generator with leveling set (comfortable-from-1, tr-train, late-bloomer, hardcore or report) and read get_leveling_plan; if it does not, ignore this warning.", "intent"))


def _leveling_disclosure_errors(props: list, facts: dict, answer: dict, errs: list) -> None:
    """The answer must say, in its own words, that the plan has no monster reference and is report-only / relative."""
    corpus = [answer.get("summary") or ""] + [p.get(k) or "" for i in facts for p in [props[i]] for k in PROSE_FIELDS]
    sents = [s for t in corpus for s in _sentences(t)]
    if not any(_NO_MONSTER.search(s) for s in sents):
        errs.append(_msg("leveling.disclosure", "the answer does not say that the leveling plan has no monster, quest or timing reference. Fix: add a sentence such as 'There is no monster or timing reference: the plan compares the build with other builds, it does not say how any quest or Elite difficulty will feel.' (in the request's language).", "summary"))
    if not any(_TRUST.search(s) for s in sents):
        errs.append(_msg("leveling.disclosure", "the answer does not say that the leveling plan is report-only and relative. Fix: add a sentence such as 'This leveling plan is a report on the finished build, relative to other builds, not a promise of comfort.' (in the request's language).", "summary"))

"""Free-prose name check (G16): every game name written in the prose must belong to the build it explains (or the request, or an allowed
source); invented names are refused.  ``extract_mentions`` / ``name_index`` read the engine catalogue.  Depends on ``base``, ``runs``.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .base import _msg
from .runs import _Env


#
# Extraction rule (no NLP): the prose is cut into tokens (letters/digits, a leading + or %), each token is normalised like
# ddoengine.gear.norm (accents off, lower case, apostrophes dropped). The longest run of tokens (8 at most) that equals the
# normalised name of a catalogue entry (feat, class, race, tree, enhancement, spell, item, set, stance) is a MENTION.
# Tolerance (what is deliberately not checked): a lower-case run ("sneak attack damage") is never a mention; a single-token run is
# a mention only for a class, race or tree/destiny written with a capital inside a sentence (length >= 5); runs inside a quoted
# request are allowed. A mention must occur in the structural text of the build it explains (header without past lives, gear, feats,
# enhancements, destinies, seed and requirement lines) or in the player's request. In a sentence that compares with another pick
# (placeholder of another proposal, "#2", "pick 2", "than", "unlike", ...) the other proposals' builds count too. In a sentence that
# proposes a swap ("could swap X for Y", "instead of", "remplacer", ...) a catalogue name outside the build is allowed but the
# sentence (or the next one) must say it is not engine-evaluated. A capitalised phrase introduced by a marker word ("the feat X",
# "X tree", "l'amelioration X") that is neither in the catalogue nor in the build is an invented name.
PROSE_FIELDS = ("title", "explanation", "best_for", "tradeoffs")


_MAX_NGRAM = 8


_TOK_RE = re.compile(r"[+%]?[^\W_][\w'’]*")


_NAME_SOURCES: list = []           # extra name sources: fn(env) -> iterable of strings treated as known and allowed (Wave Q3: leveling plan quests)


def register_name_source(fn) -> None:
    """Hook for later waves: ``fn(env)`` returns names (str) the prose may mention in every answer (e.g. quest names of a leveling plan)."""
    if fn not in _NAME_SOURCES:
        _NAME_SOURCES.append(fn)


def _tnorm(tok: str) -> str:
    s = unicodedata.normalize("NFKD", tok.replace("’", "'").replace("‘", "'"))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower().replace("'", "")
    return re.sub(r"[^a-z0-9+%]+", "", s)


def _tokens(text: str) -> list:
    """[(normalised, original, start, end)] without empty tokens."""
    out = []
    for m in _TOK_RE.finditer(text or ""):
        n = _tnorm(m.group(0))
        if n:
            out.append((n, m.group(0), m.start(), m.end()))
    return out


_KIND_LABEL = {"feat": "feat", "class": "class", "race": "race", "tree": "tree or destiny", "enh": "enhancement", "spell": "spell", "item": "item",
               "set": "item set", "stance": "stance"}


_NAME_INDEX: dict = {}


def name_index():
    """{tuple of normalised tokens: set of kinds} from the engine catalogue (memoised); None when the catalogue cannot be loaded."""
    if "idx" in _NAME_INDEX:
        return _NAME_INDEX["idx"]
    idx = None
    try:
        from ddoengine import cache
        d = cache.load()
        idx = {}

        def add(name, kind):
            if not isinstance(name, str):
                return
            toks = tuple(t[0] for t in _tokens(name))
            if not toks or len(toks) > _MAX_NGRAM or sum(len(t) for t in toks) < 4:
                return
            idx.setdefault(toks, set()).add(kind)

        for n in d.feats:
            if n != "No Selection":
                add(n, "feat")
        for n in d.classes:
            if n not in ("Epic", "Legendary", "Unknown"):
                add(n, "class")
        for n in d.races:
            add(n, "race")
        for tn, tree in d.trees.items():
            add(tn, "tree")
            for it in (tree.get("items") or []) if isinstance(tree, dict) else []:
                nm = it.get("name") if isinstance(it, dict) else None
                if isinstance(nm, str):
                    add(nm.split(": ", 1)[1] if ": " in nm else nm, "enh")
        for n in d.spells:
            if n != "No spell trained":
                add(n, "spell")
        for n in d.items:
            add(n, "item")
        for n in d.sets:
            add(n, "set")
        for n in d.stances:
            add(n, "stance")
        for n in getattr(d, "filigrees", {}) or {}:
            add(n, "item")
    except Exception:       # noqa: BLE001 - the name check is skipped (never blocks) when the catalogue is missing
        idx = None
    _NAME_INDEX["idx"] = idx
    return idx


def _class_bases() -> dict:
    try:
        from ddoengine import cache
        return {_tnorm(n): _tnorm(c["base_class"]) for n, c in cache.load().classes.items() if isinstance(c, dict) and c.get("base_class")}
    except Exception:       # noqa: BLE001 - the catalogue is optional: no class bases then
        return {}


@dataclass
class _Mention:
    norm: tuple
    text: str
    kinds: set
    start: int
    end: int
    capital: bool


def extract_mentions(text: str, idx: dict | None = None) -> list:
    """Catalogue names mentioned in ``text`` (rule above). Pure; ``idx`` defaults to the engine catalogue."""
    idx = name_index() if idx is None else idx
    if not idx or not text:
        return []
    toks = _tokens(text)
    out, i = [], 0
    while i < len(toks):
        hit = None
        for n in range(min(_MAX_NGRAM, len(toks) - i), 0, -1):
            key = tuple(t[0] for t in toks[i:i + n])
            kinds = idx.get(key)
            if not kinds:
                continue
            first = toks[i][1]
            capital = first[:1].isupper()
            if n >= 2:
                if not capital:
                    continue
            else:
                before = text[:toks[i][2]].rstrip()
                sentence_start = not before or before[-1] in ".!?;:\n" or before.endswith("(")
                if not (capital and not sentence_start and len(key[0]) >= 5 and kinds & {"class", "race", "tree"}):
                    continue
            hit = _Mention(key, " ".join(t[1] for t in toks[i:i + n]), set(kinds), toks[i][2], toks[i + n - 1][3], capital)
            i += n
            break
        if hit is None:
            i += 1
        else:
            out.append(hit)
    return out


def _ngrams(toks: list, maxn: int = _MAX_NGRAM) -> set:
    names = [t[0] for t in toks]
    out = set()
    for i in range(len(names)):
        for n in range(1, min(maxn, len(names) - i) + 1):
            out.add(tuple(names[i:i + n]))
    return out


@dataclass
class _BuildNames:
    grams: set            # n-grams of the structural text
    past: set             # n-grams of the past lives line
    trees: list           # tree and destiny names of the build, in order
    classes: list         # class names of the build (as written)
    race: str


def _build_names(text: str) -> _BuildNames:
    keep, past, trees, classes, race = [], [], [], [], ""
    section = "header"
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip().lower()
            continue
        if section == "header":
            if line.startswith("Past lives:"):
                past += _tokens(line[len("Past lives:"):])
                continue
            if line.startswith("Classes:"):
                classes = re.findall(r"[A-Za-z][A-Za-z' \-]+?(?=,|$)", re.sub(r"\b\d+\b", "", line[8:]))
                classes = [c.strip() for c in classes if c.strip()]
            if line.startswith("Race:"):
                race = line[5:].strip()
            keep += _tokens(line)
        elif section in ("gear", "feats", "enhancements", "destinies"):
            keep += _tokens(line)
            m = re.match(r"^\[(.+)\]\s*$", line)
            if m and section in ("enhancements", "destinies"):
                trees.append(m.group(1))
        elif section == "notes" and re.match(r"^- (?:Seed|Requires)", line):
            keep += _tokens(line)
    toks = keep
    bases = _class_bases()
    extra = [(b, b, 0, 0) for t in toks for b in [bases.get(t[0])] if b]
    return _BuildNames(_ngrams(toks + extra), _ngrams(past), trees, classes, race)


_GAME_TERMS = tuple(tuple(t[0] for t in _tokens(x)) for x in (            # [D] vocabulary the system prompt tells the agent to use for disclosures
    "Total Favor", "Dark Gift", "Chill of Ravenloft", "Magic of Myth Drannor", "Terror of Demogorgon", "Vecna Unleashed", "True Reincarnation",
    "Shrine to the Mists", "Lesser Reincarnation", "Heroic Reincarnation", "Epic Reincarnation", "Iconic Reincarnation", "Reaper", "Reaper Experience",
    "Epic Destiny", "Epic Destinies", "Destiny Points", "Action Points", "Past Life", "Past Lives", "Store", "DDO Store", "Turbine Points", "Draconic Incarnation x"))


_SENT_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+")


_SWAP_RE = re.compile(r"\bswap(?:s|ped|ping)?\b|\binstead of\b|\bin place of\b|\brather than\b|\breplac(?:e|es|ing)\b|\balternativ(?:e|ely)\b|\bsubstitut(?:e|ing)\b|\bconsider(?:ing)?\b"
                      r"|\b(?:could|can|might|may|would)\s+(?:also\s+)?(?:take|use|pick|try|choose|run|add|play|go)\b|\bmay prefer\b|\bif you prefer\b"
                      r"|[ée]chang|remplac|plut[ôo]t|[àa] la place|envisag|alternative|vous pouvez (?:prendre|utiliser|choisir|essayer)|pourriez|pourrait|si vous pr[ée]f[ée]rez", re.I)


_NOT_EVAL_RE = re.compile(r"not (?:been )?(?:engine[- ])?(?:evaluated|simulated|scored|tested|modell?ed|checked)|un(?:evaluated|tested|scored)|not engine[- ]evaluated|engine (?:has not|did not|hasn't|does not) (?:evaluate|score|simulate|test)"
                          r"|non (?:[ée]valu|simul|test|mod[ée]lis|not)|pas (?:[ée]t[ée] )?(?:[ée]valu|simul|test|mod[ée]lis)|n'(?:est|a) pas (?:[ée]t[ée] )?(?:[ée]valu|simul|test|mod[ée]lis)|hors (?:du )?moteur|sans [ée]valuation", re.I)


_OTHER_PICK_RE = re.compile(r"\{\{\s*P(\d)\.|#\s*(\d)\b|\b(?:pick|proposal|option|build|choice|choix|proposition|n[°o]|no\.?)\s*#?\s*(\d)\b", re.I)


_ORD_RE = re.compile(r"\b(first|second|third|fourth|fifth|premi[èe]re?|deuxi[èe]me|seconde|troisi[èe]me|quatri[èe]me|cinqui[èe]me)\s+(?:pick|build|proposal|option|one|proposition|choix)\b", re.I)


_ORD = {"first": 1, "premier": 1, "premiere": 1, "première": 1, "second": 2, "seconde": 2, "deuxieme": 2, "deuxième": 2, "third": 3, "troisieme": 3, "troisième": 3,
        "fourth": 4, "quatrieme": 4, "quatrième": 4, "fifth": 5, "cinquieme": 5, "cinquième": 5}


_COMPARE_WORD = re.compile(r"\b(?:unlike|whereas|compared|versus|vs\.?|while|than|against|contrairement|alors que|par rapport|plut[ôo]t que|tandis que|contre)\b", re.I)


_MARKER = (r"(?i:feats?|enhancements?|destin(?:y|ies)|trees?|spells?|sets?|stances?|items?|dons?|talents?|am[ée]liorations?|destin[ée]es?|arbres?|sorts?|objets?|postures?)")


_CAP = r"[A-Z][\w'’+\-]*"


_CAPRUN = rf"{_CAP}(?:\s+(?:(?:of|the|and|de|du|des|d'|to|in|on|for)\s+)?{_CAP}){{0,5}}"


_INVENT_AFTER = re.compile(rf"\b{_MARKER}\s*(?::|(?i:called|named|dit|nomm[ée]e?))?\s+(?:(?i:the|le|la|l'|les)\s+)?({_CAPRUN})")


_INVENT_BEFORE = re.compile(rf"({_CAPRUN})\s+{_MARKER}\b")


_LEAD_ART = re.compile(r"^(?:The|A|An|Le|La|Les|Un|Une|L')\s+")


_PAST_RE = re.compile(r"past[- ]?lives?|vies? pass[ée]es?|r[ée]incarn|reincarn|\blives\b|\bpaid\b|payant|\bbought\b|\bbuy\b|\bpurchas|acheter|achet[ée]|\biconic|iconique|\bunlock|d[ée]bloqu|\bown(?:ed|s)?\b|poss[ée]d|\brequires?\b|\bneeds?\b|requis|n[ée]cessite", re.I)


_LEAD_STOP = {"no", "not", "all", "any", "its", "their", "this", "that", "these", "those", "with", "without", "two", "one", "some", "every", "each", "your", "our",
              "sans", "avec", "aucun", "aucune", "pas", "tout", "tous", "toutes", "ses", "leurs", "cette", "ces", "votre"}


def _split_sentences(text: str) -> list:
    return [s for s in _SENT_SPLIT.split(text or "") if s and s.strip()]


def _is_cased(run: str) -> bool:
    # keep only runs whose first word is capitalised exactly as written (the regexes are case-insensitive for the marker only)
    return bool(run) and run[0].isupper()


def _invented_candidates(sent: str) -> list:
    out = []
    for rx in (_INVENT_AFTER, _INVENT_BEFORE):
        for m in rx.finditer(sent):
            run = _LEAD_ART.sub("", m.group(1).strip())
            words = run.split()
            while len(words) > 1 and words[0].lower() in _LEAD_STOP:
                words = words[1:]
            run = " ".join(words)
            if _is_cased(run) and run.lower() not in _LEAD_STOP and run not in out:
                out.append(run)
    return out


def _other_refs(sent: str, own: int | None) -> set:
    refs = set()
    for m in _OTHER_PICK_RE.finditer(sent):
        k = next((g for g in m.groups() if g), None)
        if k and k.isdigit():
            refs.add(int(k))
    for m in _ORD_RE.finditer(sent):
        k = _ORD.get(m.group(1).lower())
        if k:
            refs.add(k)
    if own is not None:
        refs.discard(own)
    return refs


def _allowed_union(per: list) -> _BuildNames:
    return _BuildNames(set().union(*[b.grams for b in per]) if per else set(), set().union(*[b.past for b in per]) if per else set(), [], [], "")


def _examples(b: _BuildNames, kinds: set) -> str:
    if kinds & {"tree"}:
        names = b.trees
    elif kinds & {"class"}:
        names = b.classes
    elif kinds & {"race"}:
        names = [b.race] if b.race else []
    else:
        names = b.trees
    names = [n for n in names if n][:7]
    label = "trees and destinies" if kinds & {"tree", "enh"} or not kinds & {"class", "race"} else ("classes" if kinds & {"class"} else "race")
    return (f" This build's {label}: " + ", ".join(names) + ".") if names else ""


def kinds_only_content(m: "_Mention") -> bool:
    """True when the mention can only be build content (feat, spell, item...), never the name of a race or class that identifies a pick."""
    return not (m.kinds & {"race", "class"})


@dataclass
class _Allowed:
    """What the prose of an answer may name besides the build it explains."""
    union: _BuildNames        # n-grams of every proposal of the answer
    request_grams: set        # n-grams of the player's request
    extra_grams: set          # registered name sources and the run's own texts
    ident: set                # race and class names (they identify the picks)


@dataclass
class _NameScope:
    """One sentence of the prose: where it is, whose build explains it and which wording it carries."""
    where: str
    own: int | None
    mine: _BuildNames
    pastctx: bool
    swap: bool
    flagged: bool
    comparing: bool


def _prose_name_errors(props: list, loaded: list, env: "_Env", answer: dict, warnings: list) -> list:
    idx = name_index()
    if idx is None:
        return []
    errors = []
    builds = [(_build_names(ld.build_bytes.decode("utf-8", "replace")) if ld is not None else None) for ld in loaded]
    good = [b for b in builds if b is not None]
    if len(good) != len(builds):
        return []        # a proposal could not be loaded: that is already an error, and names cannot be judged without its build
    allowed = _allowed_names(good, loaded, env)
    jobs = _name_jobs(props, answer, builds, allowed.union)
    seen = set()
    for where, text, own, mine in jobs:
        if not isinstance(text, str) or not text.strip():
            continue
        if mine is None:
            continue            # a proposal that did not load is reported by run.unknown
        sents = _split_sentences(text)
        for si, sent in enumerate(sents):
            _sentence_name_errors(sent, si, sents, where, own, mine, allowed, idx, seen, errors)
    if len(errors) > 8:
        more = len(errors) - 8
        errors = errors[:8] + [_msg("prose.more", f"{more} more name problem(s) of the same kinds were not listed. Fix: apply the same rule to every named feat, tree, item, spell, class and race.", "answer")]
    return errors


def _allowed_names(good: list, loaded: list, env: "_Env") -> _Allowed:
    """The name sets every sentence of the answer is checked against (request, name sources, run texts, race and class names)."""
    req_toks = _tokens(env.request or "")
    request_grams = _ngrams(req_toks)
    extra = []
    for fn in list(_NAME_SOURCES):
        try:
            extra += list(fn(env) or ())
        except Exception:       # noqa: BLE001 - a registered name source is foreign code and must never break the gate
            continue
    extra_grams = _ngrams([t for s in extra for t in _tokens(str(s))])
    union = _allowed_union(good)
    ident = set()
    for b in good:                  # race and class names identify the picks ("the Dwarf pick"): they may be named in any pick's prose
        ident |= _ngrams([t for x in b.classes + [b.race] if x for t in _tokens(x)])
    run_texts = []
    for ld in loaded:
        if ld is not None:
            run_texts += [str(x) for x in (ld.run.get("why_short") or [])] + [str(ld.run.get("short_reason") or ""), str(ld.pjson.get("role_note") or "")]
            run_texts += [str(x) for x in ((ld.pjson.get("verdict") or {}).get("reasons") or [])]
    extra_grams |= _ngrams([t for x in run_texts for t in _tokens(x)])
    return _Allowed(union, request_grams, extra_grams, ident)


def _name_jobs(props: list, answer: dict, builds: list, union: _BuildNames) -> list:
    """``[(where, text, own pick index | None, allowed names of the build)]`` for the summary and each prose field of each proposal."""
    jobs = [("summary", answer.get("summary"), None, union)]
    for i, p in enumerate(props):
        for k in PROSE_FIELDS:
            if isinstance(p, dict) and isinstance(p.get(k), str):
                jobs.append((f"proposals[{i}].{k}", p[k], i, builds[i]))
    return jobs


def _sentence_name_errors(sent: str, si: int, sents: list, where: str, own: int | None, mine: _BuildNames, allowed: _Allowed, idx: dict, seen: set, errors: list) -> None:
    """Mentions of catalogue names and invented names of one sentence (``si`` is its index in ``sents``, the next one may carry the disclosure)."""
    pastctx = bool(_PAST_RE.search(sent))
    swap = bool(_SWAP_RE.search(sent))
    flagged = bool(_NOT_EVAL_RE.search(sent) or (si + 1 < len(sents) and _NOT_EVAL_RE.search(sents[si + 1])))
    comparing = own is not None and (bool(_other_refs(sent, own)) or bool(_COMPARE_WORD.search(sent)))
    scope = _NameScope(where, own, mine, pastctx, swap, flagged, comparing)
    for m in extract_mentions(sent, idx):
        _mention_error(m, scope, allowed, seen, errors)
    # inventions: marker + capitalised phrase absent from the catalogue and the builds
    _invention_errors(sent, where, idx, allowed, seen, errors)


def _mention_error(m: "_Mention", scope: _NameScope, allowed: _Allowed, seen: set, errors: list) -> None:
    """Appends the error for one catalogue name that the build, the request and the allowed sources do not cover (a swap needs a disclosure)."""
    where, own, mine, pastctx = scope.where, scope.own, scope.mine, scope.pastctx
    swap, flagged, comparing = scope.swap, scope.flagged, scope.comparing
    request_grams, extra_grams, ident, union = allowed.request_grams, allowed.extra_grams, allowed.ident, allowed.union
    key = m.norm
    ok_sets = [mine.grams, request_grams, extra_grams]
    if pastctx:
        ok_sets.append(mine.past)
    if any(key in s for s in ok_sets):
        return
    if (key in ident and not (kinds_only_content(m))) or any(key[j:j + len(g)] == g for g in _GAME_TERMS for j in range(len(key) - len(g) + 1)):
        return
    if own is None:
        sig = (where, key)
        if sig in seen or (swap and flagged):
            return
        seen.add(sig)
        errors.append(_msg("prose.swap_unflagged" if swap else "prose.name_not_in_build", f"{where} mentions {m.text!r}, which is in none of the proposals of this answer. Fix: remove it, or label a suggestion 'not evaluated by the engine'.", where))
        return
    if comparing and key in union.grams:
        return
    if swap:
        if flagged:
            return
        sig = (where, key, "swap")
        if sig in seen:
            return
        seen.add(sig)
        errors.append(_msg("prose.swap_unflagged", f"{where} suggests {m.text!r} ({'/'.join(sorted(_KIND_LABEL.get(k, k) for k in m.kinds))}), which this build does not use, without saying the engine did not evaluate it. Fix: add 'not evaluated by the engine' (or 'non evalue par le moteur') to that sentence, or drop the suggestion.", where))
        return
    sig = (where, key)
    if sig in seen:
        return
    seen.add(sig)
    where_build = "any of the picks" if key not in union.grams else "this pick (it belongs to another pick: compare explicitly with 'than pick N' / '{{P<k>...}}' or drop it)"
    errors.append(_msg("prose.name_not_in_build", f"{where} mentions {m.text!r} ({'/'.join(sorted(_KIND_LABEL.get(k, k) for k in m.kinds))}), which is not in {where_build}. Fix: name only what the build lists (get_build_detail); to suggest something else write 'you could swap X for Y (not evaluated by the engine)'.{_examples(mine, m.kinds)}", where))


def _invention_errors(sent: str, where: str, idx: dict, allowed: _Allowed, seen: set, errors: list) -> None:
    """A capitalised phrase introduced by a marker word ("the feat X") that is neither in the catalogue nor in the builds."""
    union, request_grams, extra_grams = allowed.union, allowed.request_grams, allowed.extra_grams
    for run in _invented_candidates(sent):
        toks = tuple(t[0] for t in _tokens(run))
        if len(toks) < 2:
            continue        # a single capitalised word is too often a sentence word; not checked (tolerance)
        if toks in idx or toks in union.grams or toks in request_grams or toks in extra_grams:
            continue
        if any(toks[j:j + n] in idx for n in range(2, len(toks) + 1) for j in range(len(toks) - n + 1)):
            continue    # contains a known name: the run is probably a known name followed by a capitalised word
        sig = (where, toks, "inv")
        if sig in seen:
            continue
        seen.add(sig)
        errors.append(_msg("prose.unknown_name", f"{where} names {run!r} as a feat, tree, spell or item, but no such name exists in the engine catalogue. Fix: remove it, or use an exact name from get_build_detail.", where))

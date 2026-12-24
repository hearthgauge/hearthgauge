"""Number traceability (design 5.3): ``extract_numbers`` finds every numeral of a prose, ``_classify`` / ``_check_text`` decide whether each one is
an engine value, a build-structure integer or a KB number, ``build_structure`` / ``structure_ints`` read the build through the engine parser,
and ``_render_text`` resolves ``{{P<k>.<metric>}}`` placeholders.  Depends on ``base``, ``metrics``.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal

from .base import _excerpt, INTENT_NUMBERS, _msg, TOL_YEARS
from .metrics import DERIVED_METRICS, _display, FAMILY_KEYWORDS, _FAMILY_RE, METRICS


@dataclass
class NumberHit:
    text: str
    value: Decimal
    decimals: int
    percent: bool
    span: tuple
    window: str
    line_start: bool = False
    offset: int = 0         # position of the numeral inside ``window``


_BLANK_PATTERNS = (
    re.compile(r"\{\{[^}]*\}\}"), re.compile(r"https?://\S+"),
    re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"),
    re.compile(r"\b[a-z0-9]+(?:-[a-z0-9]+)*-s[0-9]{1,6}-[0-9a-f]{8}\b"),
    re.compile(r"\b[0-9]{2}-(?:peak|sturdy|lowgear|balanced|wildcard)\b"),
    re.compile(r"\b(?=[0-9a-f]*[a-f])[0-9a-f]{8}\b"),
    re.compile(r"\bU(?:pdate)?\s?\d{2}(?:\.\d)?\b", re.I),
)


_FR_GROUP = "[ \u00a0\u202f]"      # space, NBSP, narrow NBSP: French thousands separators


_NUM_RE = re.compile(r"(?:(?<![\w.])|(?<=\b[xX×])(?=\d)|(?<=[A-Za-z])(?=\d+[.,]\d|\d+\s?%))(?P<sign>(?<![-−–])(?<![-−–]\s)[-+−])?(?P<num>[1-9]\d{0,2}(?:" + _FR_GROUP + r"\d{3})+(?!\d)(?:[.,]\d+)?|[1-9]\d{0,2}(?:,\d{3})+(?!\d)(?:\.\d+)?|\d+(?:[.,]\d+)?|\.\d+)(?P<mag>[kKmMbB]\b|[eE][+-]?\d+\b)?(?P<pct>\s?%)?")


_RANGE_JOIN = re.compile(r"^\s*(?:[-\u2013\u2014]|to|and|et|\u00e0)\s*$", re.I)    # between two numerals of a range


_PCT_WORD = re.compile(r"^\s*(?:per\s?cent(?:age)?s?|pour\s?cent(?:age)?s?)\b", re.I)


_BOUNDARY = re.compile(r"[.!?;](?=\s)|\n")


_KB_ID_RE = re.compile(r"\b[0-9a-f]{8}\b")


def _blank(text: str, kb_ids=()) -> str:
    """Blank code-like tokens; an 8-hex token that is a KB id of the session (``kb_ids``, lower case) is blanked even when it is all digits."""
    for pat in _BLANK_PATTERNS:
        text = pat.sub(lambda m: " " * len(m.group()), text)
    if kb_ids:
        text = _KB_ID_RE.sub(lambda m: " " * 8 if m.group() in kb_ids else m.group(), text)
    return text


def extract_numbers(text: str, kb_ids=()) -> list:
    """Every numeral of ``text`` after removing code, URLs, ids, placeholders and update labels: ``[NumberHit]`` (value, decimals, percent, window)."""
    clean = _blank(text or "", kb_ids)
    bounds = [m.start() for m in _BOUNDARY.finditer(clean)]
    hits = []
    extra = []          # per hit: (magnitude exponent or None, digits of the integer part), for the range suffix pass
    for m in _NUM_RE.finditer(clean):
        raw = m.group("num")
        if re.fullmatch(r"[1-9]\d{0,2}(?:" + _FR_GROUP + r"\d{3})+(?:[.,]\d+)?", raw):
            digits = re.sub(_FR_GROUP, "", raw).replace(",", ".")        # "12 345,7" is 12345.7
        elif re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?", raw):
            digits = raw.replace(",", "")
        else:
            digits = raw.replace(",", ".")
        decimals = len(digits.split(".")[1]) if "." in digits else 0
        value = Decimal(digits)
        mag = m.group("mag")
        kexp = None
        if mag:                     # "0.8k" is 800, "1.31M" 1310000, "1.31e3" 1310: the figure is compared in absolute units
            k = int(mag[1:]) if mag[0] in "eE" else {"k": 3, "m": 6, "b": 9}[mag.lower()]
            value = value.scaleb(k)
            kexp = k
            decimals -= k       # may go negative: "2.5k" is stated at the hundreds
        if m.group("sign") in ("-", "−"):
            value = -value
        end = m.end()
        percent = bool(m.group("pct")) or bool(_PCT_WORD.match(clean[end:end + 14]))
        s0, s1 = m.start(), end
        lo = max([b + 1 for b in bounds if b < s0] or [0])
        hi = min([b for b in bounds if b >= s1] or [len(clean)])
        w0 = max(s0 - 40, lo)
        window = clean[w0:min(s1 + 40, hi)].lower()
        line0 = clean.rfind("\n", 0, s0) + 1
        line_start = clean[line0:s0].strip() == "" and bool(re.match(r"[.)]", clean[s1:s1 + 1]))
        hits.append(NumberHit(m.group(0).strip(), value, decimals, percent, (s0, s1), window, line_start, s0 - w0))
        extra.append((kexp, len(digits.split(".")[0].lstrip("-")), bool(m.group("pct"))))
    for i in range(len(hits) - 1):      # "10-12 %", "4-5k", "between 50 and 72 %": a suffix written once on a range belongs to both ends
        a, b = hits[i], hits[i + 1]
        (ka, da, _), (kb, db, pb) = extra[i], extra[i + 1]
        if not _RANGE_JOIN.match(clean[a.span[1]:b.span[0]]) or da > db:
            continue
        if kb is not None and ka is None and not a.percent:
            a.value = a.value.scaleb(kb)
            a.decimals -= kb
        elif pb and not a.percent and ka is None and a.decimals <= b.decimals:     # "0.59 and 12%" is two figures, not a range
            a.percent = True
    return hits


PRECISION_GUARD = Decimal("0.10")       # [D] a stated rounding may not hide more than 10% of the engine value ("0.5" for 0.5873, "2" for 1.51)


def _rounds_to(s: Decimal, d: int, v: Decimal) -> bool:
    """``s`` (stated with ``d`` decimals) equals ``v`` rounded half-even or truncated at ``d`` decimals, and is within ``PRECISION_GUARD`` of ``v``."""
    q = Decimal(1).scaleb(-d)
    try:
        if not (s == v.quantize(q, ROUND_HALF_EVEN) or s == v.quantize(q, ROUND_DOWN)):
            return False
    except ArithmeticError:         # more digits than the decimal context holds (about 28): not a rounding of v
        return False
    if v == 0:
        return s == 0
    return abs(s - v) <= abs(v) * PRECISION_GUARD


@dataclass(frozen=True)
class _Cand:
    name: str
    value: Decimal
    unit: str        # ratio | percent | plain
    family: str
    absval: bool = False
    pair: tuple = ()     # derived candidates only: the 1-based proposals (i, j) the quotient is made of

    def matches(self, h: NumberHit) -> bool:
        v = self.value
        if self.unit == "ratio" and h.percent:
            v = v * 100
        elif self.unit == "plain" and h.percent:
            return False
        s = h.value
        if self.absval:
            s, v = abs(s), abs(v)
        return _rounds_to(s, h.decimals, v)


def _cands_of(values: dict, tag: str = "") -> list:
    out = []
    for name, v in values.items():
        if v is not None:
            spec = METRICS[name]
            out.append(_Cand(name, Decimal(repr(float(v))), spec.unit, spec.family))
            if name == "d_share":       # get_proposal also shows the share as a fraction (gain_over_seed.d_share_of_gain, 0.2226)
                out.append(_Cand("d_share (fraction)", Decimal(repr(float(v))) / 100, "ratio", spec.family))
    return out


def _derived_cands(all_values: list) -> list:
    out = []
    for i, vi in enumerate(all_values):
        for j, vj in enumerate(all_values):
            if i == j or vi is None or vj is None:      # a proposal that failed to load keeps its place so P<k> names stay right
                continue
            for name in DERIVED_METRICS:
                a, b = vi.get(name), vj.get(name)
                if a is None or b is None or b == 0:
                    continue
                a, b = Decimal(repr(float(a))), Decimal(repr(float(b)))
                fam = METRICS[name].family
                out.append(_Cand(f"{name} P{i + 1}/P{j + 1}", a / b, "ratio", fam, pair=(i + 1, j + 1)))
                out.append(_Cand(f"{name} P{i + 1} vs P{j + 1} (percent)", 100 * (a - b) / b, "percent", fam, absval=True, pair=(i + 1, j + 1)))
    return out


_HEADER_PREFIX = ("Classes", "Level", "Point buy", "Base stats", "Ability increases", "Tomes", "Racial AP", "Universal AP", "Destiny Points Bonus", "Past lives")


def _structural_ints(build_text: str, pjson: dict) -> set:
    nums = set()
    for line in (build_text or "").splitlines():
        if line.startswith(_HEADER_PREFIX):
            nums.update(Decimal(x) for x in re.findall(r"\d+", line))
    req = (pjson or {}).get("requires")

    def walk(o):
        if isinstance(o, bool):
            return
        if isinstance(o, (int, float)):
            nums.add(Decimal(repr(o)))
        elif isinstance(o, str):
            nums.update(Decimal(x) for x in re.findall(r"\d+(?:\.\d+)?", o))
        elif isinstance(o, dict):
            for k, v in o.items():
                walk(k)
                walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v)
    walk(req)
    try:  # noqa: SIM105 - kept as try/except to carry the reason below
        nums |= structure_ints(build_text)
    except Exception:       # noqa: BLE001, S110 - structure integers are best effort; silent on purpose (the gate output must not change)
        pass
    return nums


_STRUCT_MEMO: dict = {}


def _runs_of(classes_by_level: list) -> list:
    """[(first level, last level, class)] from the per-level class list."""
    out = []
    for i, c in enumerate(classes_by_level, 1):
        if out and out[-1][2] == c:
            out[-1][1] = i
        else:
            out.append([i, i, c])
    return [tuple(x) for x in out]


def build_structure(text: str) -> dict:
    """Structured view of a build.txt through the engine's own parser (``ddoengine.buildmodel``) and gear resolver: class split by level, feats by
    level and slot, enhancement and destiny trees with ranks and AP, past lives, gear by slot. Memoised by content; ``{"error": ...}`` when the
    engine cannot read it. Shared by the ``get_build_detail`` tool (what the agent may describe) and the number check (what it may quote)."""
    key = hashlib.sha1((text or "").encode("utf-8", "replace")).hexdigest()
    if key in _STRUCT_MEMO:
        return _STRUCT_MEMO[key]
    out: dict
    try:
        from ddoengine import buildmodel
        b = buildmodel.load_buildtxt(text)
        trees = {"enh": {}, "dest": {}}
        for kind, rows in (("enh", b.enhancements), ("dest", b.destinies)):
            for r in rows:
                if r.get("unresolved"):
                    continue
                t = trees[kind].setdefault(r["tree"], {"ranks": 0, "ap": 0, "items": []})
                t["ranks"] += int(r.get("ranks") or 0)
                t["ap"] += int(r.get("ap") or 0)
                t["items"].append({"item": r.get("item"), "selection": r.get("selection"), "ranks": r.get("ranks"), "tier": r.get("tier"), "ap": r.get("ap")})
        gear = []
        try:
            from ddoengine import gear as _gear
            for d in _gear.resolve(_gear.parse(b.gear_text or ""), b.level).details:
                gear.append({"slot": d.get("slot"), "item": d.get("item"), "augments": [a[0] for a in (d.get("augments") or []) if a]})
        except Exception:       # noqa: BLE001 - gear slots are best effort
            gear = []
        hdr = (b.raw or {}).get("headers") or {}
        out = {"name": b.name, "race": b.race, "alignment": b.alignment, "level": b.level, "classes": dict(b.class_levels),
               "class_runs": _runs_of(b.classes_by_level), "base_stats": b.base_stats, "tomes": b.tomes, "point_buy": b.point_buy,
               "ability_level_ups": {int(k): v for k, v in (b.ability_level_ups or {}).items()},
               "feats": [{"level": f.get("level"), "name": f.get("name"), "slot": f.get("slot")} for f in b.feats],
               "enh": trees["enh"], "dest": trees["dest"], "past_lives": b.past_lives, "gear": gear, "stances": list(b.stances or []),
               "level_order": hdr.get("level_order"), "warnings": list(b.warnings or [])[:6]}
    except Exception as exc:       # noqa: BLE001 - never breaks the gate
        out = {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}
    if len(_STRUCT_MEMO) > 64:
        _STRUCT_MEMO.clear()
    _STRUCT_MEMO[key] = out
    return out


def structure_ints(text: str) -> set:
    """Integers the prose may quote about the build's own structure: feat levels, class levels, ranks and AP per tree (heroic, racial, destiny), AP totals."""
    st = build_structure(text)
    nums = set()
    if st.get("error"):
        return nums
    for f in st["feats"]:
        if isinstance(f.get("level"), int):
            nums.add(Decimal(f["level"]))
    for a, b, _ in st["class_runs"]:
        nums.update((Decimal(a), Decimal(b)))
    nums.update(Decimal(v) for v in st["classes"].values())
    for kind in ("enh", "dest"):
        tot = 0
        for t in st[kind].values():
            nums.update((Decimal(t["ranks"]), Decimal(t["ap"])))
            tot += t["ap"]
        nums.add(Decimal(tot))
    for lvl in st["ability_level_ups"]:
        nums.add(Decimal(lvl))
    return nums


_LABEL_BEFORE = re.compile(r"(?:\bbuilds?|\boptions?|\bproposals?|\bpicks?|\bchoix|\btier[\s-]*|\bniveau|\blevel|\brank|\brang|\bnumber|\bnum[ée]ro|\bversion|\btop|#|n[°o]|\bP)\s*$", re.I)


_LABEL_AFTER = re.compile(r"^\s*(?:builds?|options?|proposals?|propositions?|choix|tier|st\b|nd\b|rd\b|th\b|er\b|e\b|[èe]me\b)", re.I)


@dataclass
class _NumCtx:
    cands: list                       # every candidate of the text's scope (own metrics + derived + intent numbers handled separately)
    structural: set
    kb_numbers: set
    kb_ids: frozenset = frozenset()   # 8-hex KB ids the session saw: blanked from the prose even when all digits


_NUM_WORD_RE = re.compile(r"\b(?:hundreds?|thousands?|millions?|billions?|(?<!per )(?<!per)(?<!pour )(?<!pour)cents?|mille|milliers?|millions?|milliards?|(?:(?:six|seven|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|six|sept|huit|neuf|dix|onze|douze|treize|quatorze|quinze|seize|dix-sept|dix-huit|dix-neuf)(?=[- ]?(?:percent|per\s?cent|pour\s?cent|pourcent|times|fois|points?|dps|ehp)\b))|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|vingt|trente|quarante|cinquante|soixante)[- ]?\w*)\b", re.I)


def _word_number_errors(text: str, where: str) -> list:
    """A figure written in words ("ninety thousand DPS") next to a DPS / EHP / gear keyword cannot be checked against the engine, so it is refused."""
    errs = []
    clean = _blank(text or "")
    start = 0
    for m in list(_BOUNDARY.finditer(clean)) + [None]:
        end = m.start() if m else len(clean)
        sent = clean[start:end]
        start = (m.end() if m else end)
        if _NUM_WORD_RE.search(sent) and any(_FAMILY_RE[f].search(sent) for f in ("dps", "ehp", "gear")):
            w = _NUM_WORD_RE.search(sent).group(0)
            errs.append(_msg("number.words", f"`{w}` in {where} is a figure written in words next to a damage, survival or gear keyword. Fix: use a {{{{P<k>.<metric>}}}} placeholder or remove the figure; numbers cannot be written in words.", where))
    return errs


def _check_text(text: str, where: str, nc: _NumCtx, errors: list) -> None:
    clean = _blank(text or "", nc.kb_ids)
    errors += _word_number_errors(text, where)
    for h in extract_numbers(text, nc.kb_ids):
        err = _classify(h, clean, nc)
        if err:
            code, why, fix = err
            shown = h.text
            s0, s1 = h.span
            around = _excerpt(text[max(0, s0 - 55):s1 + 35], 120)
            pk = re.match(r"proposals\[(\d+)\]", where)
            fix = fix.replace("{{P<k>.", "{{P%d." % (int(pk.group(1)) + 1) if pk else "{{P<k>.")
            errors.append(_msg(code, f"`{shown}` in {where} ({'...' if s0 > 55 else ''}\"{around}\") {why}. Fix: {fix}. Rule: type no figure at all, only {{{{P<k>.metric}}}} placeholders (a figure you type must equal the engine value as rounded in values.display, and 1.00 is only the median, not a result).", where))


_MEDIAN_WORD = re.compile(r"median|m[\u00e9e]diane|reference|r[\u00e9e]f[\u00e9e]rence", re.I)


def _classify(h: NumberHit, clean: str, nc: _NumCtx):
    is_int = h.decimals <= 0 and not h.percent
    if _always_exempt(h, clean, is_int):
        return None
    if h.value == 1 and h.decimals == 2 and not h.percent and _MEDIAN_WORD.search(h.window) and not any(c.matches(h) for c in nc.cands):
        return None     # the published-build median, which the gate's own Fix text tells the agent to write
    fams = [f for f, rx in _FAMILY_RE.items() if rx.search(h.window)]
    strong = [f for f in fams if f != "count"]
    if len(strong) > 1:
        strong = _nearest_family(h, strong)
    pool = [c for c in nc.cands]
    if strong:
        return _classify_near_keyword(h, clean, nc, strong, pool, is_int)
    return _classify_bare(h, nc, pool, is_int)


_SPLIT = re.compile(r"\d|\b(?:and|et|vs|versus|but|while|whereas|mais|alors)\b|[,;/]", re.I)


def _nearest_family(h: NumberHit, strong: list) -> list:
    """Several family keywords in the window: the numeral belongs to the nearest one, a keyword just before it winning a tie ("EHP 1.31 and DPS 0.77"
    attributes 1.31 to EHP and 0.77 to DPS). Ambiguous (equal distance both sides, or no position): the whole list."""
    end = h.offset + len(h.text)
    best = {}
    for f in strong:
        for m in _FAMILY_RE[f].finditer(h.window):
            if m.end() <= h.offset:
                d = (h.offset - m.end(), 0)
            elif m.start() >= end:
                d = (m.start() - end, 1)
            else:
                continue
            if f not in best or d < best[f]:
                best[f] = d
    if not best:
        return strong
    low = min(best.values())
    win = [f for f, d in best.items() if d == low]
    if len(win) != 1:
        return strong
    # a compound noun phrase ("gear kit DPS is 1.51") keeps the earlier keywords that no numeral or conjunction separates from the numeral
    for f in strong:
        if f not in win and any(m.end() <= h.offset and not _SPLIT.search(h.window[m.end():h.offset]) for m in _FAMILY_RE[f].finditer(h.window)):
            win.append(f)
    return win


def _always_exempt(h: NumberHit, clean: str, is_int: bool) -> bool:
    """Ordinal list markers, years, labelled small counts."""
    s0, s1 = h.span
    v = h.value
    if h.line_start:
        return True
    if is_int and v in TOL_YEARS_DEC and not any(rx.search(h.window) for f, rx in _FAMILY_RE.items() if f in ("dps", "ehp", "gear")):
        return True     # a year, unless a DPS / EHP / gear keyword sits next to it ("2025 DPS" is a figure, not a year)
    if is_int and 1 <= v <= 5 and (_LABEL_BEFORE.search(clean[max(0, s0 - 14):s0]) or _LABEL_AFTER.match(clean[s1:s1 + 14])):
        return True
    return False


def _count_allowed(h: NumberHit, clean: str, strong: list, is_int: bool) -> bool:
    """A count (n_delivered, n_requested) is quotable only as an integer with a count keyword (proposal, build, option) in its window, and not glued
    to the DPS / EHP / gear keyword it would then be read as a figure of ("EHP 4", "the DPS ratio is 4" are refused, "4 builds with a high EHP" is not)."""
    if not is_int or not _FAMILY_RE["count"].search(h.window):
        return False
    s0, s1 = h.span
    before, after = clean[max(0, s0 - 24):s0], clean[s1:s1 + 24]
    for f in strong:
        kw = FAMILY_KEYWORDS[f]
        if re.search(r"(?:" + kw + r")\w*\W{0,3}$", before, re.I) or re.match(r"\W{0,3}(?:" + kw + ")", after, re.I):
            return False
    return True


def _classify_near_keyword(h: NumberHit, clean: str, nc: _NumCtx, strong: list, pool: list, is_int: bool):
    """A figure next to a DPS / EHP / gear keyword must equal a value of that family (or of the counts)."""
    s0, s1 = h.span
    v = h.value
    count_ok = _count_allowed(h, clean, strong, is_int)
    for c in pool:
        if c.family in strong or (c.family == "count" and count_ok):
            if c.matches(h):
                return None
    if is_int and (v in nc.structural or v in INTENT_NUMBERS or v in nc.kb_numbers):
        adj = clean[max(0, s0 - 14):s1 + 14]
        if not any(_FAMILY_RE[f].search(adj) for f in strong):
            return None
    return _mismatch(h, strong, nc)


def _classify_bare(h: NumberHit, nc: _NumCtx, pool: list, is_int: bool):
    """No family keyword: a bare figure must trace to ONE metric of the proposal(s) themselves. Cross-proposal derived ratios are out (they need a
    comparison keyword) and so is a coincidence of several families: engine ratios cluster around 1, so "0.99" matched some value of the run
    (ehp 0.9878, gear 0.9946, a P1/P4 quotient 0.986, ...) whatever the author meant by it (defect D-0.99)."""
    v = h.value
    hit = [c for c in pool if c.matches(h)]
    own = [c for c in hit if "/" not in c.name and " vs " not in c.name]
    if own and len({c.family for c in own}) == 1:
        return None
    if hit and not (v in INTENT_NUMBERS and is_int) and not (is_int and (v in nc.structural or 1 <= v <= 5)) and v not in nc.kb_numbers:
        return ("number.untraceable", "matches only a coincidence of engine values of different kinds (or a quotient between builds), so its source is unknown",
                "name what it measures (a DPS, EHP or gear keyword next to it) or use a {{P<k>.<metric>}} placeholder")
    if v in INTENT_NUMBERS and is_int:
        return None
    if is_int and v in nc.structural:
        return None
    if v in nc.kb_numbers:
        return None
    if is_int and 1 <= v <= 5:
        return None
    return ("number.untraceable", "is not an engine value, a build-header number or a KB number",
            "remove it, or use a {{P<k>.<metric>}} placeholder for an engine value (metrics: " + ", ".join(METRICS) + ")")


TOL_YEARS_DEC = {Decimal(y) for y in TOL_YEARS}


def _mismatch(h: NumberHit, fams: list, nc: _NumCtx):
    own = [c for c in nc.cands if c.family in fams and "/" not in c.name and "vs" not in c.name]
    seen = []
    for c in own:
        if c.name not in [x[0] for x in seen]:
            val = c.value * (100 if c.unit == "ratio" and h.percent else 1)
            seen.append((c.name, val))
    shown = ", ".join(f"{n} {_fmt_dec(v, h.decimals)}" for n, v in seen[:4]) or "no value of that family"
    label = "/".join(sorted(fams)).upper()
    placeholder = "{{P<k>." + (seen[0][0] if seen else "dps_ratio_lo") + "}}"
    return ("number.mismatch", f"next to a {label} keyword matches no {label} value of the engine output ({shown}) within the stated rounding",
            f"use the placeholder {placeholder} or the exact engine value rounded, not changed")


def _fmt_dec(v: Decimal, d: int) -> str:
    try:
        return str(v.quantize(Decimal(1).scaleb(-max(d, 0)), ROUND_HALF_EVEN))
    except ArithmeticError:       # quantize raises decimal.InvalidOperation (an ArithmeticError) when the digits do not fit the context
        return str(v)


_PH_RE = re.compile(r"\{\{\s*P(\d+)\.([a-z_]+)\s*\}\}")


_PH_ANY = re.compile(r"\{\{[^}]*\}\}")


def _render_text(text: str, where: str, pvalues: list, errors: list) -> str:
    """Replace the placeholders of ``text`` with the engine value; an unresolvable one is an error and stays visible."""
    def sub(m):
        raw = m.group(0)
        mm = _PH_RE.fullmatch(raw)
        if not mm:
            errors.append(_msg("placeholder.unknown", f"placeholder {raw} in {where} is not of the form {{{{P<k>.<metric>}}}}. Fix: use {{{{P1.dps_ratio_lo}}}} style placeholders only (metrics: "
                               + ", ".join(METRICS) + ").", where))
            return raw
        k, metric = int(mm.group(1)), mm.group(2)
        if not 1 <= k <= len(pvalues):
            errors.append(_msg("placeholder.unknown", f"placeholder {raw} in {where} points to proposal P{k} but the answer has {len(pvalues)}. Fix: use P1..P{len(pvalues)}.", where))
            return raw
        if metric not in METRICS:
            errors.append(_msg("placeholder.unknown", f"placeholder {raw} in {where} names the unknown metric {metric!r}. Fix: use one of " + ", ".join(METRICS) + ".", where))
            return raw
        vals = pvalues[k - 1]
        if vals is None:
            return raw          # that proposal failed to load: its own error is already reported
        v = vals.get(metric)
        if v is None:
            errors.append(_msg("placeholder.unknown", f"placeholder {raw} in {where} has no value: {metric} is null for P{k}. Fix: drop the placeholder or choose a metric the engine reported for that proposal.", where))
            return raw
        if metric == "d_share" and v < 0:
            errors.append(_msg("placeholder.negative_share", f"placeholder {raw} in {where} resolves to a negative share of the gain ({_display(metric, v)}) for P{k}: the build is below its seed, so \"share of the gain\" has no meaning. Fix: drop the d_share placeholder for P{k}, or say that it does not beat its seed without a figure.", where))
            return raw
        return _display(metric, v)
    return _PH_ANY.sub(sub, text)

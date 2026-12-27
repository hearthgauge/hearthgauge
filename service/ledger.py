"""Mechanics-coverage ledger of a build (as-played plan W2, critic item A1: it lives in ``service/``, not in ``ddoengine/``).

The ledger answers one question: of everything the build owns that can move its damage figure, what is in the figure and what is not?

* ``priced``: the engine put it in the figure. Its ``share`` is the engine's own term breakdown (row DPS / total DPS), so the priced shares
  add up to 1 by construction (displaced auto-attack time is a negative row). Evidence is the engine's letter for that row.
* ``neutral``: the engine computed zero from the build (not applicable, or priced inside another row), not a gap.
* ``unpriced``: owned, possibly damage-relevant, not in the figure. Its ``share`` is the damage it could add as a fraction of the figure, an
  INTERVAL ``[lo, hi]``: ``lo`` is 0 (not priced), ``hi`` an upper reading. No counterfactual run exists for these yet, so every ``hi`` is a
  D-level default (:data:`UNPRICED_HIGH`) and the entry is ``unsourced``: the number is a placeholder to be replaced by a sourced one
  (owner decision Q2 and Q6: never "not comparable", never an invented point value).

Confidence (:func:`confidence_from`) is computed on the UPPER bounds: the sum of the ``hi`` of every unpriced entry. An ``unsourced`` entry lowers
the level one step whatever its share. A reference-kit gear, a stale build or a role whose identity the DPS cannot capture (control, DC, healing)
caps the level at ``low``. The flag replaces any gate on the comparison.
"""
from __future__ import annotations

import re

#: Upper-bound share (fraction of the figure) an unpriced entry may add, by kind. There is no source for any of them: each is a placeholder
#: interval, flagged ``unsourced``, to be replaced when the mechanic is priced. [D] no source, placeholder, 2026-12-06
UNPRICED_HIGH = {
    "proc_no_amount": 0.03,        # [D] proc with a trigger rate and no damage amount in the data, 2026-12-06
    "active_damage": 0.05,         # [D] owned active the actives model cannot shape into a hit or a buff, 2026-12-06
    "active_utility": 0.02,        # [D] owned active typed utility / action boost, 2026-12-06
    "unmodelled_term": 0.10,       # [D] a whole engine term the model lists as unmodelled, 2026-12-06
    "spell_model_failed": 1.0,     # [D] the spell rotation could not be priced: the whole spell part is open, 2026-12-06
    "stance_off": 0.05,            # [D] a stance the build declares and the scenario does not turn on, 2026-12-06
}
#: Thresholds on the SUM of the upper bounds of the unpriced shares: <= HIGH_MAX "high", <= MEDIUM_MAX "medium", else "low".
#: [D] 25% is the starting value of the plan (standard-and-plan.md 2c, to be calibrated on the KB), 10% is half of it, 2026-12-06
HIGH_MAX, MEDIUM_MAX = 0.10, 0.25
LEVELS = ("low", "medium", "high")
#: Engines whose identity the DPS figure cannot capture (control / DC, healing). ``dc-value-unpriced`` is deferred to W6: the axes are only listed.
ROLE_AXES = (
    ("control", "Crowd control and instakill power (Hold, Weird, Power Word Kill, Finger of Death...)", ("dc-caster",)),
    ("dc", "Spell DC: the chance that a save-or-suffer spell lands against the scenario target", ("dc-caster",)),
    ("healing", "Healing and support output (cures, heals, party buffs)", ("healer",)),
)
CATEGORY_OF_ROW = (("Spell:", "spell"), ("Eldritch Blast", "spell"), ("Proc", "proc"), ("Imbue", "imbue"), ("Sneak", "sneak"),
                   ("Doublestrike", "weapon"), ("Weapon", "weapon"), ("Active", "active"), ("Displaced", "displacement"), ("Ki", "ki"))

#: The French build warnings of ``buildmodel`` -> public English. A warning that matches nothing keeps its category tag and a neutral text.
_WARN_RULES = (
    (re.compile(r"^\[trees\] (.+?) : s[ée]lection '(.+?)' introuvable pour '(.+?)'$"),
     lambda m: f"[trees] {m[1]}: selection '{m[2]}' not found in '{m[3]}' (removed or renamed in the data)"),
    (re.compile(r"^\[rank\] (.+?) : (\d+) rang\(s\) d[ée]clar[ée]\(s\) pour (\d+) au maximum \(min conserv[ée] ; rangs d'avant U81\.4 \?\)$"),
     lambda m: f"[rank] {m[1]}: {m[2]} rank(s) declared for a maximum of {m[3]} (minimum kept; ranks may predate U81.4)"),
    (re.compile(r"^\[enhancements\] enhancement not in cache: (.+)$"),
     lambda m: f"[enhancements] enhancement {m[1]} not found in the data (removed or renamed in the data)"),
    (re.compile(r"^\[enhancements\] (.+?): selection (.+) not in cache$"),
     lambda m: f"[enhancements] {m[1]}: selection {m[2]} not found in the data (removed or renamed in the data)"),
    (re.compile(r"^\[trees\] (.+?) tree not in cache: (.+)$"),
     lambda m: f"[trees] {m[1]} tree {m[2]} not found in the data (removed or renamed in the data)"),
    (re.compile(r"^\[rank\] (.+?): (\d+) ranks in file, maximum (\d+) in the cache \(clamped; NOT a clickable ability"),
     lambda m: f"[rank] {m[1]}: {m[2]} ranks declared for a maximum of {m[3]} (clamped; ranks may predate U81.4)"),
    (re.compile(r"^\[tomes\] tomes non d[ée]clar[ée]s"), lambda m: "[tomes] tomes not declared (none assumed)"),
    (re.compile(r"^\[past_lives\] vies pass[ée]es non d[ée]clar[ée]es"), lambda m: "[past_lives] past lives not declared (none assumed)"),
    (re.compile(r"^\[classes\] ordre des niveaux non d[ée]clar[ée]"), lambda m: "[classes] level order not declared (consecutive blocks in split order) [D]"),
    (re.compile(r"^\[feats\] aucun don exploitable"), lambda m: "[feats] no usable feat"),
    (re.compile(r"^\[trees\] aucune am[ée]lioration"), lambda m: "[trees] no enhancement"),
    (re.compile(r"^\[trees\] aucune destin[ée]e"), lambda m: "[trees] no destiny"),
    (re.compile(r"^\[stats\] plusieurs point buy"), lambda m: "[stats] several point buys declared (one kept)"),
    (re.compile(r"^\[feats\] suggestion de l'auteur"), lambda m: "[feats] an author suggestion was not counted as a feat held"),
)
#: Build-warning patterns that make a build stale: a selection absent from the data, or ranks that predate U81.4.
_STALE_RULES = (
    (re.compile(r"^\[trees\].*(?:introuvable|not found in)"), "selection not found in the data (removed or renamed ability)"),
    (re.compile(r"^\[rank\].*(?:avant U81\.4|predate U81\.4)"), "ranks declared above the data maximum (build predates U81.4)"),
    # .DDOBuild importer wordings (the expected clickable-ability rank clamp is not stale)
    (re.compile(r"^\[enhancements\].*(?:enhancement|selection .*) not in cache"), "selection not found in the data (removed or renamed ability)"),
    (re.compile(r"^\[trees\].*tree not in cache"), "selection not found in the data (removed or renamed ability)"),
    (re.compile(r"^\[rank\].*NOT a clickable ability"), "ranks declared above the data maximum (build predates U81.4)"),
)
_DEAD_TEXT = re.compile(r"\b(?:dead build|do not attempt|killed (?:with|by) u\d+)", re.I)
_CATEGORY = re.compile(r"^\[([a-z_]+)\]")


def public_warning(text: str) -> str:
    """One ``Build.warnings`` line in public English (no French, no path); unknown sentences keep their category tag only."""
    text = str(text).strip()
    for rx, make in _WARN_RULES:
        m = rx.match(text)
        if m:
            return make(m)
    cat = _CATEGORY.match(text)
    return f"[{cat[1]}] build warning (see the build file)" if cat else "build warning (see the build file)"


def stale_info(build) -> tuple[bool, list[str], list[str]]:
    """``(stale, reasons, warnings)`` of a build: public English ``Build.warnings`` and why the build is stale (dropped selection, pre-81.4 ranks,
    or an author text that declares the build dead)."""
    raw = [str(w) for w in (getattr(build, "warnings", None) or [])]
    reasons: list[str] = []
    for w in raw:
        for rx, why in _STALE_RULES:
            if rx.search(w) and why not in reasons:
                reasons.append(why)
    blob = " ".join(str(v) for k, v in (getattr(build, "raw", None) or {}).items() if k in ("other_notes", "description") and isinstance(v, str))
    if _DEAD_TEXT.search(blob):
        reasons.append("the author's text declares the build dead or removed by an update")
    warnings = []
    for w in raw:
        p = public_warning(w)
        if p not in warnings:
            warnings.append(p)
    return bool(reasons), reasons, warnings


# --------------------------------------------------------------------------- entries
def _share(value, lo, hi, evidence, basis):
    return {"value": round(float(value), 6), "lo": round(float(lo), 6), "hi": round(float(hi), 6), "evidence": evidence, "basis": basis}


def readable(name: str) -> str:
    """A damage row's name as a player reads it: an item effect is named as in the game, then "on spell casts" when a cast fires it."""
    name = re.sub(r"\bAlchemical([A-Z][a-z]+)Attunement\b", r"Alchemical \1 Attunement", str(name))
    head, mark, effect = name.partition("On-spellcast proc: ")
    return f"{head}{effect}, on spell casts" if mark else name


def _category(name: str) -> str:
    for prefix, cat in CATEGORY_OF_ROW:
        if name.startswith(prefix):
            return cat
    return "other"


def _entry(name, category, status, share, evidence, reason, origin, unsourced=False) -> dict:
    return {"name": readable(name), "category": category, "status": status, "share": share, "evidence": evidence, "unsourced": bool(unsourced),
            "reason": reason, "origin": origin}


def _unpriced(name, category, kind, reason, origin) -> dict:
    hi = UNPRICED_HIGH[kind]
    return _entry(name, category, "unpriced", _share(0.0, 0.0, hi, "D", "d_default_interval"), "D", reason, origin, unsourced=True)


def spell_engine(engine: str) -> bool:
    """True when ``engine`` prices its damage through the spell rotation (``damage.ENGINES`` kind ``caster``)."""
    from ddoengine import damage
    return (damage.ENGINES.get(engine) or {}).get("kind") == "caster"


def _priced_entries(sim: dict, engine: str) -> list[dict]:
    spells = spell_engine(engine)
    out = []
    for s in sim.get("sources") or []:
        name = str(s["name"])
        dps, share = float(s["dps"]), float(s.get("share") or 0.0)
        note = str(s.get("note") or "")
        origin = f"simparse source row '{name}'"
        if dps == 0.0:
            if "NOT MODELLED" in note and not (spells and name.startswith("Actives")):
                continue                    # a row the model does not price: told by the unmodelled list below, not a verified zero
            why = ("the actives of a spell engine are priced inside the spell rows (spells/); the non-spell actives are listed as unpriced"
                   if spells and name.startswith("Actives") else "the engine computed zero for this build")
            out.append(_entry(name, _category(name), "neutral", _share(0.0, 0.0, 0.0, s["level"], "engine_term"), s["level"], why, origin))
            continue
        out.append(_entry(name, "displacement" if dps < 0 else _category(name), "priced", _share(share, share, share, s["level"], "engine_term"),
                          s["level"], None, origin))
    return out


def _unpriced_entries(sim: dict, engine: str) -> list[dict]:
    a = sim.get("assumptions") or {}
    out = []
    for p in a.get("procs_unquantified") or []:
        out.append(_unpriced(f"Proc: {p.get('name')}", "proc", "proc_no_amount",
                             f"{p.get('reason', 'no damage amount in the data')}; triggers {p.get('triggers_per_s', '?')}/s ({p.get('trigger', '?')})",
                             str(p.get("source") or "procs_unquantified")))
    for x in a.get("actives_unpriced") or []:
        kind = "active_utility" if str(x.get("kind")) in ("utility", "action_boost") else "active_damage"
        out.append(_unpriced(f"Active: {x.get('id')}", "active", kind, str(x.get("reason") or "not priced"), "actives_unpriced"))
    for term in a.get("unmodelled") or []:
        if term == "actives" and spell_engine(engine):
            out.append(_unpriced("Non-spell actives", "active", "unmodelled_term",
                                 "caster_actives is off: only the spell rotation is priced (spells/); other owned actives are not in the figure",
                                 "assumptions.unmodelled"))
        else:
            out.append(_unpriced(f"Unmodelled term: {term}", "other", "unmodelled_term", "listed by the model as not modelled", "assumptions.unmodelled"))
    if sim.get("spell_model_failed"):
        out.append(_unpriced("Spell rotation", "spell", "spell_model_failed", "the spell rotation could not be priced (spell_model_failed)",
                             "sim.spell_model_failed"))
    return out


def _stance_entries(sim: dict, build, sheet_stances) -> tuple[list[dict], list[dict]]:
    """``(priced, unpriced)`` entries of the stances the build declares: on in the sheet (their effect is inside the sheet terms, no separate
    share) or not on (a stance the figure does not use)."""
    on = {str(x).lower() for x in (sheet_stances if sheet_stances is not None
                                   else ((sim.get("assumptions") or {}).get("scenario") or {}).get("stances") or [])}
    priced, unpriced = [], []
    for st in getattr(build, "stances", None) or []:
        if str(st).lower() in on:
            priced.append(_entry(f"Stance: {st}", "stance", "priced", None, None,
                                 "on in the sheet: its effect is inside the sheet terms, with no separate share", "build.stances"))
        else:
            unpriced.append(_unpriced(f"Stance: {st}", "stance", "stance_off", "declared by the build, not turned on in the scenario",
                                      "build.stances"))
    return priced, unpriced


def role_axes(engine: str) -> list[dict]:
    """The role axes the DPS figure does not capture (control, DC, healing), listed per engine; priced in W6 (dc-value-unpriced, evidence D)."""
    return [{"axis": axis, "applies": engine in engines, "status": "unpriced", "evidence": "D", "share": None, "reason": why}
            for axis, why, engines in ROLE_AXES]


# --------------------------------------------------------------------------- confidence
def confidence_from(unpriced: list[dict], *, gear_source: str, stale: bool, axes_apply: bool, input_level: str = "good") -> dict:
    """Ledger confidence ``{level, upper_unpriced_share, unsourced_count, reasons}`` computed on the UPPER bounds of the unpriced shares.

    Base level from the sum of the ``hi`` bounds (:data:`HIGH_MAX`, :data:`MEDIUM_MAX`); an ``unsourced`` entry lowers it one step whatever its
    share; a kit gear, poor or unrated input, a stale build or a role axis the DPS cannot capture caps it at ``low``."""
    hi = sum(e["share"]["hi"] for e in unpriced if e.get("share"))
    n_uns = sum(1 for e in unpriced if e.get("unsourced"))
    idx = 2 if hi <= HIGH_MAX else (1 if hi <= MEDIUM_MAX else 0)
    reasons = []
    if hi > HIGH_MAX:
        reasons.append(f"unpriced mechanics may add up to {hi:.0%} of the figure (upper bound, D)")
    if n_uns:
        idx = max(0, idx - 1)
        reasons.append(f"{n_uns} unpriced mechanic(s) have no source: their share is a D-level default interval")
    if gear_source == "kit":
        idx = 0
        reasons.append("priced on the hypothetical reference kit, not on the build's own gear (D)")
    if input_level in ("poor", "unrated") and gear_source != "kit":
        idx = 0
        reasons.append(f"input quality {input_level}: the build's gear or structure was not parsed well enough to price it as played")
    if stale:
        idx = 0
        reasons.append("stale build: a selection or rank does not match the current data")
    if axes_apply:
        idx = 0
        reasons.append("the build's role (control, DC or healing) is not captured by the damage figure")
    return {"level": LEVELS[idx], "upper_unpriced_share": round(hi, 6), "unsourced_count": n_uns, "reasons": reasons}


def build_ledger(build, sim: dict, engine: str, sheet_stances=None) -> dict:
    """The ledger of ``build`` priced as ``sim`` (``simparse.simulate`` output) under ``engine``: entries, totals, role axes and confidence.
    ``sheet_stances``: the stances on in the sheet (``sheet['context']['stances']``); default the scenario's."""
    priced = _priced_entries(sim, engine)
    unpriced = _unpriced_entries(sim, engine)
    st_on, st_off = _stance_entries(sim, build, sheet_stances)
    priced += st_on
    unpriced += st_off
    stale, stale_reasons, _ = stale_info(build)
    axes = role_axes(engine)
    gear = (sim.get("inputs") or {}).get("gear_source") or "own"
    conf = confidence_from(unpriced, gear_source=gear, stale=stale, axes_apply=any(x["applies"] for x in axes),
                           input_level=str((sim.get("inputs") or {}).get("level") or "good"))
    priced_total = sum(e["share"]["value"] for e in priced if e["status"] == "priced" and e["share"])
    d_part = sum(e["share"]["value"] for e in priced if e["status"] == "priced" and e["share"] and e["evidence"] == "D")
    excluded = 1.0 if sim.get("spell_model_failed") else max(0.0, d_part)
    flags = []
    if spell_engine(engine):
        txt = str((getattr(build, "raw", None) or {}).get("spells_text") or "")
        if re.search(r"\{[^}\n]+\}", txt):
            flags.append("the build declares a spell list ({...}) that the figure does not use: the unrestricted spell pool is priced (play_source default)")
    return {
        "entries": priced + unpriced,
        "totals": {"figure": float(sim.get("dps") or 0.0), "priced_share": round(priced_total, 6),
                   "unpriced_share_low": 0.0, "unpriced_share_high": conf["upper_unpriced_share"],
                   "unsourced_count": conf["unsourced_count"],
                   "excluded_share": {"value": round(excluded, 6), "basis": "rows at evidence D (D-parameter part of the figure)"
                                      + ("; the spell rotation failed, the spell part is sheet-only" if sim.get("spell_model_failed") else "")}},
        "role_axes_unpriced": axes,
        "flags": flags,
        "confidence": conf,
        "notes": ["Shares of priced entries are the engine's own term shares and add up to 1; shares of unpriced entries are D-level upper bounds "
                  "on the damage they could add, as a fraction of the figure.",
                  "The confidence flag, computed on the upper bounds, replaces any gate on the comparison (owner decision Q2)."],
    }

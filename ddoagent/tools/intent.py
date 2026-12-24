"""Lazy engine access (memoised, so that the MCP server starts fast) and ``AgentIntent``: the only Intent fields the agent may set, with
``parse_agent_intent`` that validates an intent dict.

Depends on ``constants`` and ``core``. ``_MEMO`` is the one memo dict of the package; ``_versions_key`` lives here and is rebound by the tests
on ``ddoagent.tools``, so callers go through ``core.pkg()._versions_key()``.
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass

from .constants import (ALLOWED_CONTENT, ALLOWED_LEVELING, ALLOWED_PAST_LIVES, ALLOWED_ROLES, ALLOWED_TOMES, ENGINE_RE, NON_HEROIC)
from .core import _fix


def default_budget(engine: str) -> int:
    """Tier-1 evaluation budget of the round-4 warm cache: 500 for ``caster``, 800 for every other engine."""
    return 500 if engine == "caster" else 800


# --------------------------------------------------------------------------------------------------------------------------
# Lazy engine access
# --------------------------------------------------------------------------------------------------------------------------

_MEMO: dict = {}


def _memo(key, fn):
    if key not in _MEMO:
        _MEMO[key] = fn()
    return _MEMO[key]


def _damage():
    from ddoengine import damage
    return damage


def _objectives():
    from ddoengine import objectives
    return objectives


def _legal():
    from ddoengine import legal
    return legal


def _generate():
    from ddoengine import generate
    return generate


def engines() -> tuple:
    """``damage.ENGINES`` keys in a stable order."""
    return tuple(sorted(_damage().ENGINES))


def known_races() -> tuple:
    def load():
        from ddoengine import cache
        return tuple(sorted(cache.load().races))
    return _memo("races", load)


def known_classes() -> tuple:
    """The 25 heroic classes of the cache (``Epic``, ``Legendary`` and ``Unknown`` excluded)."""
    def load():
        from ddoengine import cache
        return tuple(sorted(c for c in cache.load().classes if c not in NON_HEROIC))
    return _memo("classes", load)


def _versions_key() -> str:
    return _memo("versions_key", lambda: _objectives().versions_key())


# --------------------------------------------------------------------------------------------------------------------------
# 2.2 AgentIntent
# --------------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class AgentIntent:
    """The only Intent fields the agent may set. Everything else (budget, workers, rng seed, scenario, level, seeds, paths) is the server's."""
    engine: str
    role: str | None = None
    races: tuple | None = None
    must_classes: tuple = ()
    ban_classes: tuple = ()
    content: str = "vip"
    past_lives: str = "keep-seed"
    tomes: str = "endgame"
    n_proposals: int = 4
    leveling: str | None = None                  # round 6: preset name (ALLOWED_LEVELING); report-only, trust rung T0
    # app M4 lot B (completes the form, maintainer design section 4); each field below is omitted from to_dict at its default
    first_life: bool = False                     # True = a first life: 28 points, no past lives (``Intent.reincarnated=False``)
    past_lives_spec: tuple = ()                  # ((kind, name, count), ...) with past_lives="custom": the lives the player really has
    point_buy: int | None = None                 # 28..36; None = 36 (28 for a first life)
    skull: int = 6                               # Reaper skull the build is judged at, 0..10
    min_skull: float | None = None               # floor the build must hold, 0..10; None = no floor
    alignment: str | None = None                 # one of legal.PLAYABLE_ALIGNMENTS
    packs: tuple = ()                            # paid content owned beyond the tier (adventure packs, paid universal trees, "Machrotechnic")

    def to_intent(self):
        """``objectives.Intent`` identical to the one the generator CLI builds for ``--rng 1 --budget-evals <default_budget> --access <content>``."""
        obj, gen = _objectives(), _generate()
        return obj.Intent(engine=self.engine, role=self.role or gen.role_of_engine(self.engine), races=tuple(self.races) if self.races else None,
                          must_classes=tuple(self.must_classes), ban_classes=tuple(self.ban_classes), content=self.content,
                          past_lives="none" if self.first_life else self.past_lives, tomes=self.tomes, n_proposals=self.n_proposals,
                          budget=default_budget(self.engine), rng_seed=1, workers=None, **({"leveling": self.leveling} if self.leveling else {}),
                          **self._extra_intent_fields())

    def _extra_intent_fields(self) -> dict:
        """The app M4 lot B fields as ``Intent`` keyword arguments (only those that differ from the Intent default)."""
        out: dict = {}
        if self.first_life:
            out["reincarnated"] = False
        if self.past_lives_spec:
            out["past_lives_spec"] = tuple(self.past_lives_spec)
        if self.point_buy is not None:
            out["point_buy"] = self.point_buy
        if self.skull != 6:
            out["skull"] = self.skull
        if self.min_skull is not None:
            out["min_skull"] = self.min_skull
        if self.alignment:
            out["alignment"] = self.alignment
        if self.packs:
            out["packs"] = tuple(self.packs)
        return out

    def to_dict(self) -> dict:
        return {"engine": self.engine, "role": self.role if self.role is not None else _role_of_engine(self.engine),
                "races": list(self.races) if self.races else None, "must_classes": list(self.must_classes),
                "ban_classes": list(self.ban_classes), "content": self.content, "past_lives": self.past_lives, "tomes": self.tomes,
                "n_proposals": self.n_proposals, **({"leveling": self.leveling} if self.leveling else {}), **self._extra_dict()}

    def _extra_dict(self) -> dict:
        out: dict = {}
        if self.first_life:
            out["first_life"] = True
        if self.past_lives_spec:
            out["past_lives_spec"] = {k: {n: c for kk, n, c in self.past_lives_spec if kk == k} for k in ("class", "race", "epic", "iconic")
                                      if any(kk == k for kk, _n, _c in self.past_lives_spec)}
        if self.point_buy is not None:
            out["point_buy"] = self.point_buy
        if self.skull != 6:
            out["skull"] = self.skull
        if self.min_skull is not None:
            out["min_skull"] = self.min_skull
        if self.alignment:
            out["alignment"] = self.alignment
        if self.packs:
            out["packs"] = list(self.packs)
        return out


def _role_of_engine(engine: str) -> str:
    return engine if engine in ("tank", "healer") else "dps"


_INTENT_KEYS = ("engine", "role", "races", "must_classes", "ban_classes", "content", "past_lives", "tomes", "n_proposals", "leveling",
                "first_life", "past_lives_spec", "point_buy", "skull", "min_skull", "alignment", "packs")


def _names(value, field_name: str, universe: tuple, what: str, max_items: int) -> tuple:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or not all(isinstance(x, str) for x in value):
        raise _fix("bad_intent", f"{field_name} must be a list of {what} names.", f"send {field_name} as a JSON array of strings.")
    out: list = []
    for name in value:
        if name not in universe:
            near = difflib.get_close_matches(name, universe, n=3, cutoff=0.6)
            hint = f" Did you mean {', '.join(repr(n) for n in near)}?" if near else ""
            raise _fix("bad_intent", f"unknown {what} {name!r} in {field_name}.{hint}",
                       f"use an exact {what} name from describe_intent_schema ({len(universe)} known); if the player's {what} is not in the list, "
                       f"refuse with code unknown_{what}.")
        if name not in out:
            out.append(name)
    if len(out) > max_items:
        raise _fix("bad_intent", f"{field_name} has {len(out)} entries, at most {max_items} are allowed.", f"keep at most {max_items}.")
    return tuple(out)


def _check_header(d) -> tuple:
    """(engine, role) of an intent dict; raises on a non-dict, a ``level`` key, an unknown key, an unknown engine or role."""
    if not isinstance(d, dict):
        raise _fix("bad_intent", "the intent must be an object.", "send the intent object returned by run_generator.")
    if "level" in d:
        raise _fix("unsupported_level", "the agent cannot set the level; only level 36 exists.",
                   "remove 'level'; if the player asked for another level, refuse with code unsupported_level.")
    for k in d:
        if k not in _INTENT_KEYS:
            raise _fix("bad_intent", f"unknown intent field {k!r}.", f"use only {', '.join(_INTENT_KEYS)}; budget, workers, seed, scenario and paths are fixed by the server.")
    engine = d.get("engine")
    if not isinstance(engine, str) or not ENGINE_RE.fullmatch(engine) or engine not in _damage().ENGINES:
        raise _fix("bad_intent", f"unknown engine {engine!r}.", "use an engine name listed by describe_intent_schema.")
    role = d.get("role")
    if role is not None and role not in ALLOWED_ROLES:
        raise _fix("bad_intent", f"unknown role {role!r}.", "use dps, tank or healer, or omit the role.")
    return engine, role


def _check_lives(d: dict) -> tuple:
    """(first_life, past_lives_spec) of an intent dict; raises on a first life with past lives and on content / past_lives / tomes outside the whitelists."""
    first_life, spec = d.get("first_life", False), d.get("past_lives_spec")
    if not isinstance(first_life, bool):
        raise _fix("bad_intent", f"first_life {first_life!r} must be true or false.", "send first_life as a JSON boolean.")
    if first_life and (spec or d.get("past_lives", "none") != "none"):
        raise _fix("bad_intent", "a first life has no past lives (first_life with past_lives or past_lives_spec).", "drop past_lives / past_lives_spec, or set first_life to false.")
    lives_allowed = ALLOWED_PAST_LIVES + (("custom",) if spec else ())
    if spec and d.get("past_lives", "custom") != "custom":
        raise _fix("bad_intent", f"past_lives_spec goes with past_lives 'custom', not {d.get('past_lives')!r}.", "omit past_lives or set it to 'custom'.")
    for key, allowed in (("content", ALLOWED_CONTENT), ("past_lives", lives_allowed), ("tomes", ALLOWED_TOMES)):
        if key in d and d[key] not in allowed:
            raise _fix("bad_intent", f"{key} {d[key]!r} is not allowed.", f"use one of {', '.join(allowed)}.")
    return first_life, spec


def _check_numbers(d: dict, first_life: bool) -> tuple:
    """(n_proposals, leveling, point_buy, skull, min_skull) of an intent dict, range-checked; raises ``bad_intent`` outside the ranges."""
    n = d.get("n_proposals", 4)
    if not isinstance(n, int) or isinstance(n, bool) or not 3 <= n <= 5:
        raise _fix("bad_intent", f"n_proposals {n!r} is out of range.", "use an integer from 3 to 5.")
    lv = d.get("leveling")
    if lv is not None and lv not in ALLOWED_LEVELING:
        raise _fix("bad_intent", f"leveling {lv!r} is not an allowed preset.", f"use one of {', '.join(ALLOWED_LEVELING)}, or omit leveling.")
    pb = d.get("point_buy")
    if pb is not None and (not isinstance(pb, int) or isinstance(pb, bool) or not 28 <= pb <= 36):
        raise _fix("bad_intent", f"point_buy {pb!r} is out of range.", "use an integer from 28 to 36, or omit it.")
    if first_life and pb not in (None, 28):
        raise _fix("bad_intent", f"a first life has 28 points, not {pb}.", "omit point_buy or send 28.")
    sk = d.get("skull", 6)
    if not isinstance(sk, int) or isinstance(sk, bool) or not 0 <= sk <= 10:
        raise _fix("bad_intent", f"skull {sk!r} is out of range.", "use an integer from 0 to 10 (6 = Reaper 6).")
    msk = d.get("min_skull")
    if msk is not None and (isinstance(msk, bool) or not isinstance(msk, (int, float)) or not 0 <= msk <= 10):
        raise _fix("bad_intent", f"min_skull {msk!r} is out of range.", "use a number from 0 to 10, or omit it.")
    return n, lv, pb, sk, msk


def _check_alignment_packs(d: dict) -> tuple:
    """(alignment, packs) of an intent dict: the alignment must be playable, the packs known (at most 12)."""
    al = d.get("alignment")
    if al is not None and al not in _legal().PLAYABLE_ALIGNMENTS:
        raise _fix("bad_intent", f"alignment {al!r} is not playable.", "use one of " + ", ".join(_legal().PLAYABLE_ALIGNMENTS) + ".")
    packs = ()
    if d.get("packs"):
        universe = tuple(sorted(_objectives().known_packs()))
        packs = _names(d["packs"], "packs", universe, "pack", 12)
    return al, packs


def _check_lives_spec(spec) -> tuple:
    """The ``past_lives_spec`` dict as ``((kind, name, count), ...)``; ``()`` when absent. Raises ``bad_intent`` on an unknown life."""
    lives = ()
    if spec:
        try:
            lives = _objectives()._lives_spec(spec)
        except ValueError as exc:
            raise _fix("bad_intent", str(exc).split("Fix:")[0].strip(), "send past_lives_spec as {kind: {name: count}} with kind in class, race, epic, iconic and count 1..3.") from None
        known = _objectives().past_life_names()
        for kind, name, _c in lives:
            if name not in known[kind]:
                raise _fix("bad_intent", f"unknown {kind} past life {name!r}.{_objectives()._close(name, set(known[kind]))}",
                           f"use a name of the {kind} past lives of the cache.")
    return lives


def _check_class_names(d: dict) -> tuple:
    """(races, must_classes, ban_classes) of an intent dict as validated name tuples; a class cannot be both required and banned."""
    races = _names(d.get("races"), "races", known_races(), "race", 3)
    must = _names(d.get("must_classes"), "must_classes", known_classes(), "class", 3)
    ban = _names(d.get("ban_classes"), "ban_classes", known_classes(), "class", 5)
    both = sorted(set(must) & set(ban))
    if both:
        raise _fix("bad_intent", f"class {both[0]!r} is both required and banned.", "remove it from one of the two lists.")
    return races, must, ban


def parse_agent_intent(d: dict) -> AgentIntent:
    """Validate an Intent dict (``run_generator`` arguments or ``submit_answer.answer.intent``). Raises ``ToolError(code="bad_intent")``
    (``unsupported_level`` when a level key is present) with a message that ends with ``Fix: ...``."""
    engine, role = _check_header(d)
    first_life, spec = _check_lives(d)
    n, lv, pb, sk, msk = _check_numbers(d, first_life)
    al, packs = _check_alignment_packs(d)
    lives = _check_lives_spec(spec)
    races, must, ban = _check_class_names(d)
    return AgentIntent(engine=engine, role=role, races=races or None, must_classes=must, ban_classes=ban, content=d.get("content", "vip"),
                       past_lives="custom" if lives else ("none" if first_life else d.get("past_lives", "keep-seed")),
                       tomes=d.get("tomes", "none" if first_life else "endgame"), n_proposals=n, leveling=lv,
                       first_life=first_life, past_lives_spec=lives, point_buy=28 if first_life else pb, skull=sk,
                       min_skull=None if msk is None else float(msk),          # the CLI flag is a float: one spelling, one Intent.key()
                       alignment=al, packs=packs)

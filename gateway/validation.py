"""Request validation helpers of the gateway (03-api.md 5.4). Pure functions, stdlib only, no engine import.

Everything here is cheap and content-free: no XML parsing, no decompression. The importer in the worker sandbox stays the authority.
"""
from __future__ import annotations

import base64
import json
import math
import re
import unicodedata
import zlib
from typing import Optional

ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,40}$")
OPTION_KEYS = ("scenario", "engine", "role", "leveling")
OPTION_DEFAULTS = {"scenario": "P_reaper", "engine": None, "role": None, "leveling": None}
LEVELING_VALUES = ["on"]      # the only value: "on" asks for the leveling block, anything else (or no option) leaves it out
OPTIONS_MAX_BYTES = 512
CONTENT_TYPES = ("application/octet-stream", "text/xml", "application/xml")


class ApiError(Exception):
    """An error with a catalogue ``code`` (``gateway/errors.py``). ``message``/``fix`` override the table text; both are content-free."""

    def __init__(self, code: str, message: Optional[str] = None, fix: Optional[str] = None, *, reason: Optional[str] = None,
                 retry_after: Optional[int] = None, kind: Optional[str] = None, close: bool = False):
        super().__init__(code)
        self.code, self.message, self.fix, self.reason = code, message, fix, reason
        self.retry_after, self.kind, self.close = retry_after, kind, close


def check_content_type(value: Optional[str]) -> None:
    ct = (value or "").split(";", 1)[0].strip().lower()
    if ct not in CONTENT_TYPES:
        raise ApiError("bad_request", "This content type is not accepted.", "Send the file as application/octet-stream.", kind="content_type")


LINK_PREFIXES = (b"http://", b"https://", b"www.")
LINK_LOOKAHEAD = 64          # only the first bytes are inspected: an XML build starts with "<" and is never caught


def check_not_link(raw: bytes) -> None:
    """A body that is a link (``http://``, ``https://``, ``www.``) answers ``link_not_supported`` (contracts/errors.md).

    One UTF-8 BOM and leading ASCII whitespace are skipped. The link is never fetched, never logged and never echoed.
    """
    head = raw[:LINK_LOOKAHEAD + 8]
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    head = head.lstrip(b" \t\r\n")[:LINK_LOOKAHEAD].lower()
    if head.startswith(LINK_PREFIXES):
        raise ApiError("link_not_supported", reason="link")


def check_is_xml(raw: bytes) -> None:
    """The site takes DDO Builder files only: a body whose first character (after one BOM and white space) is not ``<`` is refused here.

    The importer would also read a ``build.txt`` (the text a generator writes); the public site does not need that path, so it stays closed.
    """
    head = raw[:64]
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    if not head.lstrip(b" \t\r\n\x0b\x0c")[:1] == b"<":
        raise ApiError("input_rejected", "This file is not a DDO Builder file.", "In DDO Builder choose File, then Save, and use that .DDOBuild file here.")


def check_upload(raw: bytes) -> None:
    """Link check first, then cheap checks with the importer's own wording: empty, size cap, NUL, UTF-16 BOM, not UTF-8, DTD/entity declarations (4 MB), then XML only."""
    from service.errors import ServiceError
    from service.importer import check_bytes
    check_not_link(raw)
    try:
        check_bytes(raw)
    except ServiceError as exc:
        pub = exc.public()
        raise ApiError(pub["code"], pub["message"], pub["fix"]) from None
    check_is_xml(raw)


def parse_json_object(raw: bytes, allowed: tuple, required: tuple = ()) -> dict:
    """UTF-8 JSON body that must be an object with only ``allowed`` keys (unknown keys: ``bad_request``)."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):      # RecursionError: 60,000 nested brackets fit in 64 KB
        raise ApiError("bad_request", "The request body is not valid JSON.", "Send a UTF-8 JSON object.") from None
    if not isinstance(data, dict):
        raise ApiError("bad_request", "The request body must be a JSON object.", "Send a UTF-8 JSON object.")
    unknown = [k for k in data if k not in allowed]
    if unknown:
        raise ApiError("bad_request", "The request body has an unknown field.", "Remove fields that the API reference does not list.")
    for k in required:
        if k not in data:
            raise ApiError("bad_request", f"The field {k!r} is required.", "Add the missing field.")
    return data


def check_id(value, what: str = "id") -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise ApiError("bad_request", f"The {what} is not valid.", "Use the id exactly as the API returned it.")
    return value


def parse_options(raw: Optional[str], enums: dict) -> dict:
    """``X-Options`` -> canonical options: only ``scenario``, ``engine``, ``role``, ``leveling``; defaults removed; values checked against ``enums``
    (``{"scenario": [...], "engine": [...], "role": [...]}``, an empty list means "not checked here")."""
    if raw is None or raw.strip() == "":
        return {}
    if len(raw.encode("utf-8", "replace")) > OPTIONS_MAX_BYTES:
        raise ApiError("bad_request", "The options header is too long.", "Remove the option.")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise ApiError("bad_request", "The options header is not valid JSON.", "Send a JSON object or remove the header.") from None
    if not isinstance(data, dict):
        raise ApiError("bad_request", "The options header must be a JSON object.", "Send a JSON object or remove the header.")
    out = {}
    for k, v in data.items():
        if k not in OPTION_KEYS:
            raise ApiError("bad_request", "Option not available in this version.", "Remove the option.")
        if v is not None and not isinstance(v, str):
            raise ApiError("bad_request", f"The option {k!r} must be a string.", "Use one of the values listed by /v1/meta.")
        if v is not None and enums.get(k) and v not in enums[k]:
            raise ApiError("bad_request", f"The option {k!r} has an unknown value.", "Use one of the values listed by /v1/meta.")
        if v is not None and v != OPTION_DEFAULTS[k]:      # an explicit null means "no choice": same key as no option
            out[k] = v
    return dict(sorted(out.items()))


def canonical_options(options: dict) -> str:
    return json.dumps(dict(sorted(options.items())), separators=(",", ":"))


def analysis_id(body: bytes, options: dict) -> str:
    """Identity of one analysis for the follow-up rule of the limits: the upload bytes and the options WITHOUT ``leveling``.

    The first request of a visitor and its leveling follow-up give the same id, so the follow-up is not charged a second time.
    """
    import hashlib
    rest = {k: v for k, v in options.items() if k != "leveling"}
    h = hashlib.sha256(b"analysis\0")
    h.update(hashlib.sha256(body).digest())
    h.update(canonical_options(rest).encode())
    return h.hexdigest()[:32]


# ------------------------------------------------------------------------------------------- POST /v1/bench (docs/bench.md)
BENCH_VIEWS = ("state", "rank", "slots", "fill", "sets", "fight", "survival", "export", "ddobuild", "character")     # "ddobuild" answers with a file, not a document
BENCH_KINDS = ("file", "library", "example", "new")
BENCH_WHAT = ("item", "augment", "filigree")
BENCH_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
#: the longest item name of the game data is 119 characters (2026-12-24)
BENCH_NAME_MAX = 200
BENCH_SHORT_MAX = 64
BENCH_SLOTS_MAX = 24
BENCH_AUGMENTS_MAX = 24
BENCH_FILIGREES_MAX = 24
BENCH_TOGGLES_MAX = 60          # the cap of service.bench.conditions
BENCH_BUFFS_MAX = 60            # conditions.buffs; the caps of service.bench.buffs
BENCH_DEBUFFS_MAX = 8
BENCH_BONUS_MAX = 20
BENCH_TYPES_MAX = 64
BENCH_NAMES_MAX = 6000           # rank.only and rank.skip; the 64 KB of the request line is the tighter limit
BENCH_LEVEL_MAX = 60
BENCH_RANK_LIMIT_MAX = 50
BENCH_CURSOR_MAX = 40_000           # the cap of service.bench.cursor
#: the limits of ``character`` (docs/editor.md)
BENCH_CHARACTER_KEYS = ("name", "race", "alignment", "level", "classes", "points", "scores", "raises", "tomes", "past_lives", "skills", "feats",
                        "unlocks", "enhancements", "destinies", "reaper", "stances", "skill_tomes")
BENCH_STANCES_MAX = 80
BENCH_ABILITIES = ("Strength", "Dexterity", "Constitution", "Intelligence", "Wisdom", "Charisma")
BENCH_TOMES = BENCH_ABILITIES + ("racial_ap", "universal_ap", "destiny_points", "racial_ap_total")
BENCH_PAST_GROUPS = ("class", "race", "epic", "iconic")
BENCH_TREE_LISTS = ("enhancements", "destinies", "reaper")
BENCH_LEVELS_MAX = 40
BENCH_FEATS_MAX = 60
BENCH_UNLOCKS_MAX = 100
BENCH_ENTRIES_MAX = 400             # over the three tree lists together
BENCH_SKILLS_MAX = 40
BENCH_SKILL_LEVELS_MAX = 20


def _refuse(what: str) -> "ApiError":
    """400 for one field of a bench request. ``what`` is a field path written here, never text taken from the request."""
    return ApiError("bad_request", f"The request line is not valid: {what}.", "Send the request as the API reference describes it.")


def _obj(value, what: str, keys: tuple, required: tuple = ()) -> dict:
    if not isinstance(value, dict):
        raise _refuse(f"{what} must be an object")
    if any(k not in keys for k in value):
        raise _refuse(f"{what} has an unknown key")
    for k in required:
        if k not in value:
            raise _refuse(f"{what}.{k} is missing")
    return value


def _list(value, what: str, limit: int) -> list:
    if not isinstance(value, list) or len(value) > limit:
        raise _refuse(f"{what} must be a list of at most {limit} entries")
    return value


def _text(value, what: str, limit: int = BENCH_NAME_MAX, empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit or (not value and not empty):
        raise _refuse(f"{what} must be a text of at most {limit} characters")
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in value):
        raise _refuse(f"{what} has a control character")
    return value


def _number(value, what: str, lo: float, hi: float, whole: bool = False):
    if isinstance(value, bool) or not isinstance(value, int if whole else (int, float)) or not lo <= value <= hi or (isinstance(value, float) and not math.isfinite(value)):
        raise _refuse(f"{what} must be a {'whole number' if whole else 'number'} from {lo} to {hi}")
    return value


def _bool(value, what: str) -> bool:
    if not isinstance(value, bool):
        raise _refuse(f"{what} must be true or false")
    return value


def _bench_gear(gear) -> None:
    _obj(gear, "gear", ("slots", "weapon_filigrees", "artifact_filigrees"), ("slots",))
    slots = gear["slots"]
    if not isinstance(slots, dict) or len(slots) > BENCH_SLOTS_MAX:
        raise _refuse(f"gear.slots must be an object of at most {BENCH_SLOTS_MAX} slots")
    for name, slot in slots.items():
        _text(name, "a slot name", BENCH_SHORT_MAX)
        if slot is None:                  # an emptied slot
            continue
        _obj(slot, "a gear slot", ("item", "augments"), ("item",))
        _text(slot["item"], "item", empty=True)
        for aug in _list(slot.get("augments", []), "augments", BENCH_AUGMENTS_MAX):
            if aug is None:
                continue
            _obj(aug, "an augment", ("name", "level", "socket"), ("name",))
            _text(aug["name"], "augment name", empty=True)
            if aug.get("level") is not None:
                _number(aug["level"], "augment level", 0, BENCH_LEVEL_MAX, whole=True)
            if aug.get("socket") is not None:
                _text(aug["socket"], "augment socket", BENCH_SHORT_MAX, empty=True)
    for key in ("weapon_filigrees", "artifact_filigrees"):
        for fil in _list(gear.get(key, []), key, BENCH_FILIGREES_MAX):
            if fil is None:
                continue
            _obj(fil, "a filigree", ("name", "rare"), ("name",))
            _text(fil["name"], "filigree name", empty=True)
            _bool(fil.get("rare", False), "filigree rare")


def _bench_conditions(cond) -> None:
    _obj(cond, "conditions", ("target", "skull", "fortification", "targets", "fight_s", "helpless", "toggles", "buffs", "debuffs",
                              "guild_level", "foe", "bonus"))
    for key, most in (("buffs", BENCH_BUFFS_MAX), ("debuffs", BENCH_DEBUFFS_MAX)):
        if cond.get(key) is not None:
            for name in _list(cond[key], f"conditions.{key}", most):
                _text(name, f"a name of conditions.{key}")
    if cond.get("guild_level") is not None:
        _number(cond["guild_level"], "conditions.guild_level", 0, 200, whole=True)
    if cond.get("foe") is not None:
        foe = _obj(cond["foe"], "conditions.foe", ("ac", "prr", "mrr", "vulnerability"))
        for key, lo, hi in (("ac", 0, 500), ("prr", -100, 1000), ("mrr", -100, 1000), ("vulnerability", 0, 0.2)):
            if foe.get(key) is not None:
                _number(foe[key], f"conditions.foe.{key}", lo, hi)
    if cond.get("bonus") is not None:
        for row in _list(cond["bonus"], "conditions.bonus", BENCH_BONUS_MAX):
            _obj(row, "conditions.bonus", ("stat", "type", "amount"), ("stat", "type", "amount"))
            _text(row["stat"], "conditions.bonus.stat", BENCH_SHORT_MAX)
            _text(row["type"], "conditions.bonus.type", BENCH_SHORT_MAX)
            _number(row["amount"], "conditions.bonus.amount", -10000, 10000)
    if cond.get("target") is not None:
        _text(cond["target"], "conditions.target", BENCH_SHORT_MAX)
    for key, lo, hi, whole in (("skull", 0, 40, True), ("fortification", 0, 1000, False), ("targets", 1, 100, True), ("fight_s", 1, 3600, False)):
        if cond.get(key) is not None:
            _number(cond[key], f"conditions.{key}", lo, hi, whole)
    if cond.get("helpless") is not None and not isinstance(cond["helpless"], bool):
        _number(cond["helpless"], "conditions.helpless", 0, 100)
    toggles = cond.get("toggles")
    if toggles is not None:
        if not isinstance(toggles, dict) or len(toggles) > BENCH_TOGGLES_MAX:
            raise _refuse(f"conditions.toggles must be an object of at most {BENCH_TOGGLES_MAX} entries")
        for name, on in toggles.items():
            _text(name, "a toggle name")
            _bool(on, "a toggle")


def _bench_rank(rank) -> None:
    _obj(rank, "rank", ("slot", "what", "index", "types", "min_level", "no_raid", "limit", "only", "skip", "bare"), ("slot", "what"))
    for key in ("only", "skip"):                # the names the page's filters keep or leave out
        if rank.get(key) is not None:
            for name in _list(rank[key], f"rank.{key}", BENCH_NAMES_MAX):
                _text(name, "a name")
    _text(rank["slot"], "rank.slot", BENCH_SHORT_MAX)
    if rank["what"] not in BENCH_WHAT:
        raise _refuse("rank.what must be item, augment or filigree")
    if rank.get("index") is not None:
        _number(rank["index"], "rank.index", 0, BENCH_FILIGREES_MAX, whole=True)
    if rank.get("types") is not None:
        for t in _list(rank["types"], "rank.types", BENCH_TYPES_MAX):
            _text(t, "a type", BENCH_SHORT_MAX)
    if rank.get("min_level") is not None:
        _number(rank["min_level"], "rank.min_level", 0, BENCH_LEVEL_MAX, whole=True)
    if rank.get("no_raid") is not None:
        _bool(rank["no_raid"], "rank.no_raid")
    if rank.get("bare") is not None:
        _bool(rank["bare"], "rank.bare")
    if rank.get("limit") is not None:
        _number(rank["limit"], "rank.limit", 1, BENCH_RANK_LIMIT_MAX, whole=True)


def _bench_pick(pick) -> None:
    """``build.pick``: which life, build and gear set of an uploaded or example file."""
    _obj(pick, "build.pick", ("life", "build", "gear_set"))
    for key in ("life", "build"):
        if pick.get(key) is not None:
            _number(pick[key], f"build.pick.{key}", 0, 1000, whole=True)
    if isinstance(pick.get("gear_set"), str):
        _text(pick["gear_set"], "build.pick.gear_set")
    elif pick.get("gear_set") is not None:
        _number(pick["gear_set"], "build.pick.gear_set", 0, 1000, whole=True)


def _bench_fill(fill) -> None:
    _obj(fill, "fill", ("what", "goal", "keep", "only", "skip", "min_level"))
    if fill.get("what") is not None:
        for what in _list(fill["what"], "fill.what", 2):
            if what not in ("augment", "filigree"):
                raise _refuse("fill.what must list augment or filigree")
    if fill.get("goal") is not None:
        _text(fill["goal"], "fill.goal", BENCH_SHORT_MAX)
    if fill.get("keep") is not None:
        _bool(fill["keep"], "fill.keep")
    for key in ("only", "skip"):
        if fill.get(key) is not None:
            for name in _list(fill[key], f"fill.{key}", BENCH_NAMES_MAX):
                _text(name, "a name")
    if fill.get("min_level") is not None:
        _number(fill["min_level"], "fill.min_level", 0, BENCH_LEVELS_MAX, whole=True)


def _bench_sets(sets) -> None:
    _obj(sets, "sets", ("goal", "only", "skip", "no_raid", "min_level", "locks"))
    if sets.get("goal") is not None and sets["goal"] not in ("dps", "ehp"):
        raise _refuse("sets.goal must be dps or ehp")
    for key in ("only", "skip"):
        if sets.get(key) is not None:
            for name in _list(sets[key], f"sets.{key}", BENCH_NAMES_MAX):
                _text(name, "a name")
    if sets.get("no_raid") is not None:
        _bool(sets["no_raid"], "sets.no_raid")
    if sets.get("min_level") is not None:
        _number(sets["min_level"], "sets.min_level", 0, BENCH_LEVELS_MAX, whole=True)
    if sets.get("locks") is not None:
        for slot in _list(sets["locks"], "sets.locks", BENCH_SLOTS_MAX):
            _text(slot, "a slot", BENCH_SHORT_MAX)


def _mapping(value, what: str, limit: int) -> dict:
    if not isinstance(value, dict) or len(value) > limit:
        raise _refuse(f"{what} must be an object of at most {limit} entries")
    return value


def _opt_text(value, what: str, limit: int = BENCH_NAME_MAX, empty: bool = True) -> None:
    if value is not None:
        _text(value, what, limit, empty)


def _bench_character(c) -> None:
    """Shapes, types and counts of ``character``; the names are matched against the game data by the worker."""
    _obj(c, "character", BENCH_CHARACTER_KEYS, ("race", "level", "classes"))
    _text(c.get("name", ""), "character.name", empty=True)
    _text(c["race"], "character.race", empty=True)
    _opt_text(c.get("alignment"), "character.alignment")
    _number(c["level"], "character.level", 1, BENCH_LEVELS_MAX, whole=True)
    for name in _list(c["classes"], "character.classes", BENCH_LEVELS_MAX):
        _text(name, "a class", empty=True)
    if c.get("points") is not None:
        _number(c["points"], "character.points", 0, 100, whole=True)
    if c.get("scores") is not None:
        for value in _obj(c["scores"], "character.scores", BENCH_ABILITIES).values():
            _number(value, "a score", 0, 100, whole=True)
    for level, ability in _mapping(c.get("raises", {}), "character.raises", BENCH_LEVELS_MAX).items():
        _text(level, "a raise level", 2)
        _text(ability, "a raised ability", BENCH_SHORT_MAX)
    for value in _obj(c.get("tomes", {}), "character.tomes", BENCH_TOMES).values():
        _number(value, "a tome", 0, 40, whole=True)
    for lives in _obj(c.get("past_lives", {}), "character.past_lives", BENCH_PAST_GROUPS).values():
        for name, count in _mapping(lives, "a group of past lives", BENCH_ENTRIES_MAX).items():
            _text(name, "a past life")
            _number(count, "a past life count", 0, 3, whole=True)
    if c.get("skills") is not None:
        for name, ranks in _mapping(c["skills"], "character.skills", BENCH_SKILLS_MAX).items():
            _text(name, "a skill")
            for p in _list(ranks, "skill ranks", BENCH_SKILL_LEVELS_MAX):
                _number(p, "a skill rank", 0, 100)
    for feat in _list(c.get("feats", []), "character.feats", BENCH_FEATS_MAX):
        _obj(feat, "a feat", ("level", "slot", "name"), ("name",))
        _text(feat["name"], "a feat name")
        _opt_text(feat.get("slot"), "a slot kind")
        if feat.get("level") is not None:
            _number(feat["level"], "a feat level", 0, BENCH_LEVELS_MAX, whole=True)
    for name in _list(c.get("unlocks", []), "character.unlocks", BENCH_UNLOCKS_MAX):
        _text(name, "an unlock")
    for name in _list(c.get("stances", []), "character.stances", BENCH_STANCES_MAX):
        _text(name, "a stance")
    for name, bonus in _mapping(c.get("skill_tomes", {}), "character.skill_tomes", BENCH_SKILLS_MAX).items():
        _text(name, "a skill")
        _number(bonus, "a skill tome", 0, BENCH_SKILL_LEVELS_MAX, whole=True)
    total = 0
    for key in BENCH_TREE_LISTS:
        rows = _list(c.get(key, []), f"character.{key}", BENCH_ENTRIES_MAX)
        total += len(rows)
        for row in rows:
            _obj(row, "a tree entry", ("tree", "id", "pick", "ranks", "declared"), ("tree", "id", "ranks"))
            _text(row["tree"], "a tree")
            _text(row["id"], "an element id")
            _opt_text(row.get("pick"), "a pick")
            _number(row["ranks"], "ranks", 0, BENCH_SKILL_LEVELS_MAX, whole=True)
            if row.get("declared") is not None:
                _number(row["declared"], "declared ranks", 1, BENCH_SKILL_LEVELS_MAX, whole=True)
    if total > BENCH_ENTRIES_MAX:
        raise _refuse(f"the three tree lists hold at most {BENCH_ENTRIES_MAX} entries together")


def _bench_ask(ask) -> None:
    """The optional question of view "character" (docs/editor.md)."""
    _obj(ask, "ask", ("feat", "fix", "take", "draft", "trees"))
    if ask.get("feat") is not None:
        feat = _obj(ask["feat"], "ask.feat", ("level", "slot"), ("level", "slot"))
        if feat["level"] is not None:
            _number(feat["level"], "ask.feat.level", 0, BENCH_LEVELS_MAX, whole=True)
        _opt_text(feat["slot"], "ask.feat.slot")
    if ask.get("fix") is not None:
        _bool(ask["fix"], "ask.fix")
    if ask.get("take") is not None:
        take = _obj(ask["take"], "ask.take", ("tree", "id", "pick"), ("tree", "id"))
        _text(take["tree"], "ask.take.tree")
        _text(take["id"], "ask.take.id")
        _opt_text(take.get("pick"), "ask.take.pick")
    if ask.get("draft") is not None:
        draft = _obj(ask["draft"], "ask.draft", ("race", "classes", "level", "style", "account"))
        _opt_text(draft.get("race"), "ask.draft.race")
        if draft.get("classes") is not None:
            for name in _list(draft["classes"], "ask.draft.classes", BENCH_LEVELS_MAX):
                _text(name, "a class", empty=True)
        if draft.get("level") is not None:
            _number(draft["level"], "ask.draft.level", 1, BENCH_LEVELS_MAX, whole=True)
        _opt_text(draft.get("style"), "ask.draft.style", BENCH_SHORT_MAX)
        _opt_text(draft.get("account"), "ask.draft.account", BENCH_SHORT_MAX)
    if ask.get("trees") is not None:
        for name in _list(ask["trees"], "ask.trees", BENCH_TYPES_MAX):
            _text(name, "a tree")


def _no_twice(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise _refuse("a key is given twice")
    return out


def parse_bench(body: bytes, line_max: int, file_max: int):
    """``<one JSON line>\\n<file bytes>`` -> ``(request dict, file bytes)``; every key, type, length and count of the line is checked.

    The names are matched against the game data by the worker; the file part is checked by :func:`check_upload` by the caller."""
    cut = body.find(b"\n")
    if cut < 0:
        raise ApiError("bad_request", "The request has no request line.", "Send one line of JSON, a line break, then the file (nothing for a library or example build).")
    if cut > line_max:
        raise ApiError("payload_too_large", "The request line is larger than 64 KB.", "Send a smaller request.")
    if len(body) - cut - 1 > file_max:
        raise ApiError("payload_too_large")
    try:
        data = json.loads(body[:cut].decode("utf-8"), object_pairs_hook=_no_twice)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise _refuse("it is not UTF-8 JSON") from None
    _obj(data, "the request", ("v", "view", "build", "gear", "conditions", "rank", "engine", "cursor", "character", "ask", "fill", "sets"), ("v", "view", "build"))
    if data.get("cursor") is not None:                       # where a rank or a scan that stopped goes on from
        _text(data["cursor"], "cursor", BENCH_CURSOR_MAX)
    if data.get("engine") is not None:                       # the fighting style picked from build.engine.choices
        _text(data["engine"], "engine", BENCH_SHORT_MAX)
    if type(data["v"]) is not int or data["v"] != 1:
        raise _refuse("v must be 1")
    if data["view"] not in BENCH_VIEWS:
        raise _refuse("view must be one of " + ", ".join(BENCH_VIEWS))
    build = _obj(data["build"], "build", ("kind", "id", "pick"), ("kind",))
    if build["kind"] not in BENCH_KINDS:
        raise _refuse("build.kind must be file, library, example or new")
    if build.get("id") is not None:
        if not isinstance(build["id"], str) or (build["id"] and not BENCH_ID_RE.fullmatch(build["id"])):
            raise _refuse("build.id is not an id")
    if build.get("pick") is not None:
        if build["kind"] not in ("file", "example"):
            raise _refuse("build.pick goes with a file or an example only")
        _bench_pick(build["pick"])
    raw = body[cut + 1:]
    if build["kind"] == "file":
        if not raw:
            raise _refuse("a file build needs the file after the request line")
    elif build["kind"] == "new":
        if raw or build.get("id"):
            raise _refuse("a new build takes no file and no id")
        if data.get("character") is None:
            raise _refuse("a new build needs its character")
    else:
        if raw:
            raise _refuse("a library or example build takes no file")
        if not build.get("id"):
            raise _refuse("build.id is missing")
    if data.get("character") is not None:
        _bench_character(data["character"])
    if data.get("ask") is not None:
        if data["view"] != "character":
            raise _refuse("ask goes with view character only")
        _bench_ask(data["ask"])
    if data.get("gear") is not None:
        _bench_gear(data["gear"])
    if data.get("conditions") is not None:
        _bench_conditions(data["conditions"])
    if data.get("rank") is not None:
        _bench_rank(data["rank"])
    elif data["view"] == "rank":
        raise _refuse("rank is missing")
    if data.get("fill") is not None:
        _bench_fill(data["fill"])
    elif data["view"] == "fill":
        raise _refuse("fill is missing")
    if data.get("sets") is not None:
        _bench_sets(data["sets"])
    elif data["view"] == "sets":
        raise _refuse("sets is missing")
    return data, raw


# ------------------------------------------------------------------------------------------- short links (docs/api.md "Short links")
LINK_PACKED_MAX = 24576                    # characters of the packed build (web/src/desk/link.js: base64url of the raw deflate of its JSON)
LINK_INFLATED_MAX = 262144                 # bytes it may unpack to
LINK_KEYS = {"d": dict, "ch": dict, "b": dict, "s": (str, type(None))}      # what the desk writes; "d", the changes, is always there
_PACKED_RE = re.compile(r"[A-Za-z0-9_-]+")


def _not_a_link(message: str = "This is not a build link of the workbench.", fix: str = "Make the link again from Share or save.") -> ApiError:
    return ApiError("bad_request", message, fix)


def parse_link(body: bytes) -> str:
    """The body of ``POST /v1/links``, ``{"v": 1, "w": "..."}`` -> ``w``, checked for size and alphabet only."""
    data = parse_json_object(body, ("v", "w"), ("v", "w"))
    packed = data["w"]
    if type(data["v"]) is not int or data["v"] != 1 or not isinstance(packed, str) or not packed:
        raise _not_a_link()
    if len(packed) > LINK_PACKED_MAX:
        raise _not_a_link("This build is too large for a short link.", "Copy the long link instead.")
    if not _PACKED_RE.fullmatch(packed):
        raise _not_a_link()
    return packed


def check_packed(packed: str) -> None:
    """Unpack a link with a bounded decompressor and check that it is one JSON object of the desk's keys; nothing of it is kept."""
    def refuse_constant(_name):
        raise ValueError

    try:
        stream = zlib.decompressobj(-15)
        raw = stream.decompress(base64.urlsafe_b64decode(packed + "=" * (-len(packed) % 4)), LINK_INFLATED_MAX + 1)
        if len(raw) > LINK_INFLATED_MAX or not stream.eof or stream.unused_data:
            raise _not_a_link()
        data = json.loads(raw.decode("utf-8"), parse_constant=refuse_constant)
    except (zlib.error, ValueError, RecursionError):      # ValueError: bad base64 length, bad UTF-8, bad JSON
        raise _not_a_link() from None
    if not isinstance(data, dict) or "d" not in data or not all(k in LINK_KEYS and isinstance(v, LINK_KEYS[k]) for k, v in data.items()):
        raise _not_a_link()

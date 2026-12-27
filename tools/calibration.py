"""Shared code of the player-answers tools: the private register, the public question file, constant readers, transforms.

The register ``data/calibration/questions.json`` is private (engine constant, current value, effect). ``public_questions`` keeps
only the fields of the public contract (``web/config/questions.json``); a test checks that no private field can leak.
Standard library only; it never imports ``ddoengine`` (``read_constant`` imports a module by name only when a test asks for it).
"""
from __future__ import annotations

import importlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CAL = ROOT / "data" / "calibration"
REGISTER = CAL / "questions.json"
SETTLED = CAL / "settled.json"
DECISIONS = CAL / "decisions.json"
SOURCES = CAL / "sources.json"
PATCHES = CAL / "patches.json"
PUBLIC_QUESTIONS = ROOT / "web" / "config" / "questions.json"
PUBLIC_CHANGES = ROOT / "web" / "config" / "changes.json"

STATES = ("open", "settled", "paused")
HOW = ("timed", "log", "tooltip", "sheet", "memory")
#: Fields the public file may carry for one question (the question contract of docs/api.md). Anything else is private.
PUBLIC_FIELDS = ("id", "version", "title", "ask", "steps", "answer", "context", "for", "topic", "minutes", "check")
NICK_RE = re.compile(r"^[A-Za-z0-9 _.\-]{2,24}$")


def load_json(path: Path, default=None):
    """Read a JSON file; ``default`` when it does not exist."""
    if not Path(path).is_file():
        return default
    return json.loads(Path(path).read_text(encoding="utf-8"))


def dump_json(obj, path: Path) -> None:
    """Write JSON with a stable layout (sorted by nothing, two-space indent, final newline)."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(path) + ".tmp")                              # atomic: a crash never leaves a half-written settled.json
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_register(path: Path | None = None) -> dict:
    """The private register; an error that ends with a Fix line when it is missing."""
    path = path or REGISTER
    reg = load_json(path)
    if reg is None:
        raise SystemExit(f"{path} is missing. Fix: restore data/calibration/questions.json from git.")
    return reg


def public_question(q: dict) -> dict:
    """One question as the public contract shows it, in the contract's key order."""
    return {k: (q.get(k) or [] if k == "context" else q[k]) for k in PUBLIC_FIELDS if k == "context" or k in q}


def effect_rank(q: dict) -> float:
    """Sort key of the order to ask: the measured or inferred effect of the question, largest first."""
    return float((q.get("effect") or {}).get("rank") or 0.0)


def public_questions(reg: dict) -> dict:
    """The public ``questions.json``: the open questions only (a settled or paused one is no longer asked; a control question looks like any other), those the game shows on screen first, then those to time or count; in each group the largest effect
    first, register order on ties."""
    order = {q["id"]: i for i, q in enumerate(reg["questions"])}
    items = [q for q in reg["questions"] if q.get("state", "open") == "open"]
    items.sort(key=lambda q: (q.get("check") == "count", -effect_rank(q), order[q["id"]]))
    return {"schema": 1, "updated": reg["updated"], "questions": [public_question(q) for q in items]}


def public_changes(decisions: list, updated: str) -> dict:
    """The public ``changes.json``: approved changes (before, after, answers, source or players only, nicknames, date) and a count of refusals.

    Only public fields are copied from a decision; its reason, the excluded answers, the engine constant and the digest stay private."""
    changes = []
    for d in decisions:
        if d.get("verdict") != "yes":
            continue
        changes.append({"id": d["question"], "title": d.get("title", d["question"]), "before": d.get("before_public"), "after": d.get("after_public"),
                        "answers": d.get("n_answers"), "source": d.get("source_public") or "players only", "level": d.get("level"),
                        "nicknames": [n for n in d.get("credits", []) if credit_ok(n)], "date": str(d.get("when") or "")[:10]})
    return {"schema": 1, "updated": updated, "changes": changes, "refused": sum(1 for d in decisions if d.get("verdict") == "no")}


# --- constant readers -------------------------------------------------------------------------------------------------

def _step(obj, key):
    if key == "()":
        return obj()
    if isinstance(key, dict):                                   # {"name": "X"}: the item of a list whose field equals the value
        (f, v), = key.items()
        for it in obj:
            if it.get(f) == v:
                return it
        raise KeyError(key)
    if isinstance(obj, (dict, list, tuple)):
        return obj[key]
    return getattr(obj, key)


def read_constant(spec: dict, root: Path = ROOT):
    """Current value of an engine constant from its ``read`` spec: {"module","path"} or {"json","path"}. A test calls it; the tools do not."""
    if "module" in spec:
        obj = importlib.import_module(spec["module"])
    else:
        obj = json.loads((root / spec["json"]).read_text(encoding="utf-8"))
    for key in spec["path"]:
        obj = _step(obj, key)
    return True if spec.get("exists_only") else obj


# --- transforms from the answer to the engine constant ---------------------------------------------------------------

def to_engine(transform: dict | None, value):
    """Engine value for an answer value, or ``(None, note)`` when the register says a person or a run must convert it."""
    t = transform or {"op": "identity"}
    op = t["op"]
    if op == "identity":
        return value, None
    if op == "scale":
        return round(float(value) * t["by"], 6), None
    if op == "one_minus_ratio":
        return round(1.0 - float(value) / t["of"], 6), None
    if op == "map":
        if value in t["map"]:
            return t["map"][value], None
        return None, t.get("note", "this answer has no direct engine value")
    return None, t.get("note", "convert by hand")


def version_key(text: str) -> tuple:
    """'U82.1', '82.0.1', 'Update 81.4' -> (82, 1); a missing or unreadable version sorts first."""
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(n) for n in nums) if nums else (0,)


def clean_nick(nick) -> str | None:
    """A nickname that matches the contract's character set and has a letter or a digit, else None (never written to a file or a table otherwise)."""
    return nick if isinstance(nick, str) and NICK_RE.fullmatch(nick) and any(c.isalnum() for c in nick) else None


#: Words that make a nickname look like the site, the owner or a staff member. A name with one of them is never published as a credit.
IMPERSONATION_WORDS = ("admin", "official", "moderator", "anthropic", "hearthgauge", "turbine", "standing stone")      # anywhere in the name
IMPERSONATION_WHOLE = frozenset({"support", "owner", "staff", "claude", "ddo"})      # only as a word of its own: "Maddox", "Towner" and "Staffan" are real names


def credit_ok(nick) -> bool:
    """Whether a nickname may be published as a credit: clean, no dot (a dot makes a domain or a title: ``free-gold.example.com``), no impersonation word."""
    n = clean_nick(nick)
    if n is None or "." in n:
        return False
    low = re.sub(r"[ _.\-]+", " ", n.lower())
    return not any(w in low for w in IMPERSONATION_WORDS) and not (IMPERSONATION_WHOLE & set(low.split()))


# --- validation -------------------------------------------------------------------------------------------------------

ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
#: The gateway drops a whole question whose context id is not of this form (gateway/answers.py QUESTION_ID_RE), so the route would never accept it.
CONTEXT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def validate_public_question(q: dict) -> list[str]:
    """Problems of one public question against the question contract of docs/api.md (empty list = valid)."""
    bad = []
    extra = set(q) - set(PUBLIC_FIELDS)
    if extra:
        bad.append(f"{q.get('id')}: private or unknown fields {sorted(extra)}")
    if not isinstance(q.get("id"), str) or not ID_RE.fullmatch(q["id"]) or len(q["id"]) > 40:
        bad.append(f"{q.get('id')}: id must be lower-case words joined by hyphens, at most 40 characters")
    for c in q.get("context") or []:
        if not isinstance(c, dict) or not isinstance(c.get("id"), str) or not CONTEXT_ID_RE.fullmatch(c["id"]):
            bad.append(f"{q.get('id')}: a context id must be lower-case letters, digits and hyphens (the gateway would drop the question)")
    for k in ("title", "ask"):
        if not isinstance(q.get(k), str) or not q[k].strip():
            bad.append(f"{q.get('id')}: {k} is empty")
    if not isinstance(q.get("version"), int) or q["version"] < 1:
        bad.append(f"{q.get('id')}: version must be a positive integer")
    steps = q.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 4 or not all(isinstance(s, str) and s.strip() for s in steps):
        bad.append(f"{q.get('id')}: steps must be 1 to 4 short texts")
    a = q.get("answer") or {}
    if a.get("type") == "number":
        if not (isinstance(a.get("unit"), str) and all(isinstance(a.get(k), (int, float)) for k in ("min", "max", "step")) and a["min"] < a["max"] and a["step"] > 0):
            bad.append(f"{q.get('id')}: a number answer needs unit, min < max and step > 0")
    elif a.get("type") == "choice":
        ids = [o.get("id") for o in a.get("options", [])]
        if len(ids) < 3 or len(set(ids)) != len(ids) or "unsure" not in ids or ids[-1] != "unsure":
            bad.append(f"{q.get('id')}: a choice needs at least two options, then 'unsure' ('Not sure') last, no duplicate id")
        elif [o["label"] for o in a["options"] if o["id"] == "unsure"] != ["Not sure"]:
            bad.append(f"{q.get('id')}: the 'unsure' option must read 'Not sure'")
    else:
        bad.append(f"{q.get('id')}: answer type must be number or choice")
    c = q.get("context")
    if not isinstance(c, list) or len(c) > 2 or any(set(x) != {"id", "label", "min", "max"} or not x["min"] < x["max"] for x in c):
        bad.append(f"{q.get('id')}: context is 0 to 2 items of id, label, min, max")
    if q.get("check") not in ("look", "count"):
        bad.append(f"{q.get('id')}: check must be look (the game shows it) or count (to time or count)")
    if not isinstance(q.get("for"), list) or not q["for"] or not isinstance(q.get("topic"), str) or not isinstance(q.get("minutes"), int) or not 1 <= q["minutes"] <= 10:
        bad.append(f"{q.get('id')}: for, topic and minutes (1 to 10) are required")
    return bad


def validate_register(reg: dict) -> list[str]:
    """Problems of the private register: unique ids, states, constants named with a reader, controls, the public side valid."""
    bad, seen = [], set()
    for q in reg.get("questions", []):
        if q["id"] in seen:
            bad.append(f"{q['id']}: duplicate id")
        seen.add(q["id"])
        if q.get("state", "open") not in STATES:
            bad.append(f"{q['id']}: state must be one of {STATES}")
        bad += validate_public_question(public_question(q))
        if q.get("control"):
            if q["answer"]["type"] != "choice" or q["control"].get("value") not in [o["id"] for o in q["answer"]["options"]]:
                bad.append(f"{q['id']}: the control value must be one of its options")
        else:
            c = q.get("constant") or {}
            if not c.get("file") or not c.get("name") or not isinstance(c.get("read"), dict):
                bad.append(f"{q['id']}: constant needs file, name and a read spec")
            if "current_value" not in q or not q.get("effect", {}).get("method"):
                bad.append(f"{q['id']}: current_value and effect.method are required")
            if q["effect"]["method"] not in ("measured", "inferred", "not measured"):
                bad.append(f"{q['id']}: effect.method must be measured, inferred or not measured")
    if sum(1 for q in reg.get("questions", []) if q.get("control")) != 5:
        bad.append("the register must hold exactly 5 control questions")
    return bad


def settled_mismatches(reg: dict, settled: dict, reader=read_constant) -> list[str]:
    """Settled values that the engine constant does not hold yet (or any more): one line each. A settled value is applied by a normal commit."""
    bad = []
    for qid, st in (settled or {}).items():
        q = next((x for x in reg["questions"] if x["id"] == qid), None)
        if q is None or not isinstance((q.get("constant") or {}).get("read"), dict) or q["constant"]["read"].get("exists_only"):
            bad.append(f"{qid}: settled but the register has no readable constant")
            continue
        now = reader(q["constant"]["read"])
        if now != st["value"]:
            bad.append(f"{qid}: settled {st['value']!r}, engine constant {q['constant']['name']} is {now!r}")
    return bad

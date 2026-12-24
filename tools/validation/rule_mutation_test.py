#!/usr/bin/env python3
"""Mutation test of the rule check (VALIDATION-9 tooling; prepared, not frozen, not run).

The rule check flags illegal builds ("feat without its prerequisite"). A wrong accusation costs trust fast, so it gets its own
pre-registered test: take real legal builds, inject ONE known illegality at a time, and record whether the checker reports it; run the
checker on the unmodified builds to count what it flags without any injection.

    python3 tools/validation/rule_mutation_test.py plan                                  list the classes and thresholds (no engine)
    python3 tools/validation/rule_mutation_test.py run --builds <dir-or-files> [--out results.json]
                                                                                       run on .DDOBuild files; aggregates only
    python3 tools/validation/rule_mutation_test.py check-results [results.json]          pre-registered verdicts from a results file

Detection of a mutation: a violation with the expected code AND the mutated subject that the unmodified build did not have (slot overflow: the
count of the expected code rises, because slot matching can blame another feat). Only counts
and rates are written: no build name, no build content. A flagged unmodified build is a false-alarm UPPER BOUND (a published build can
really be illegal; telling the two apart needs a human review, which the pre-registration does not assume).

Pre-registered thresholds (proposed; the owner approves them before the first run): detection >= 0.95 for each covered class; flagged
unmodified builds <= 2%. Above 5% the screen switches its wording to "possible issue (informational)". The run writes results.json once
and refuses to overwrite it.

The checker is pluggable (`Checker`): the default wraps ddoengine.legal.check, and the API `rules` block can be tested through the same
interface. The default refuses to run when the data cache is stale (loading it would rebuild it silently).
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Callable, NamedTuple

ROOT = Path(__file__).resolve().parents[2]
RULE_DIR = ROOT / "validation" / "rule_check"
THRESHOLDS = {"detection_min": 0.95, "flagged_unmodified_max": 0.02, "informational_wording_above": 0.05}
# Violation codes that the covered classes can produce: an unmodified build flagged on one of these is counted.
COVERED_CODES = ("feat.prereq", "alignment.invalid", "feat.class_threshold", "feat.dupes", "feat.slot_missing")


class Mutation(NamedTuple):
    cls: str
    subject: str | None   # violation subject the checker must name; None = any subject (slot matching can blame another feat)
    code: str             # violation code the checker must report
    build: object


class Env:
    """Data queries the mutations need. The default reads the DDO Builder cache through ddoengine.legal; tests pass a stub."""

    def feats(self) -> dict:                      # name -> {"groups", "requirements": {"all": [...], "one_of": [...]}, "max_times"}
        raise NotImplementedError

    def disallowed_alignments(self, build) -> list:
        raise NotImplementedError

    def granted_feats(self, build) -> set:
        """Feats the build owns without choosing them (class and race automatic grants). Stubs that grant nothing keep the default."""
        return set()


class LegalEnv(Env):
    def __init__(self):
        sys.path.insert(0, str(ROOT))
        from ddoengine import cache, legal
        self._legal = legal
        self._data = cache.load()

    def feats(self) -> dict:
        return self._data.feats

    def disallowed_alignments(self, build) -> list:
        allowed = set(self._legal.allowed_alignments(list(build.class_levels), self._data))
        return [a for a in self._legal.PLAYABLE_ALIGNMENTS if a not in allowed]

    def granted_feats(self, build) -> set:
        """Class auto-granted feats up to each class level, plus the race's. Past-life grants are not counted (they depend on the
        past-life index of the checker), so a prerequisite met only by a past life can still be drawn."""
        out = set()
        for c, n in (build.class_levels or {}).items():
            for af in (self._data.classes.get(c) or {}).get("auto_feats", []) or []:
                if af.get("level", 1) <= n:
                    out.add(af["feat"])
        race = (getattr(self._data, "races", {}) or {}).get(getattr(build, "race", "") or "") or {}
        out |= {af["feat"] for af in race.get("auto_feats", []) or []}
        return out


def _pick(cands: list, key: str, k: int):
    """Deterministic choice: candidates sorted, index from a hash of the build key so that the set varies across builds."""
    if not cands:
        return None
    h = int(hashlib.sha256(f"{key}:{k}".encode()).hexdigest(), 16)
    return sorted(cands)[h % len(cands)]


def _owned(build, env: "Env | None" = None) -> set:
    """Feats the build has: the listed ones and, with `env`, those its classes and race grant automatically."""
    own = {f["name"] for f in build.feats}
    return own | env.granted_feats(build) if env is not None else own


def _add_feat(build, name: str, level: int, slot: str = "Standard"):
    m = copy.deepcopy(build)
    m.feats.append({"level": level, "name": name, "slot": slot, "class": None, "special": False})
    return m


def _replace_standard(build, name: str, level_max: int = 1):
    """Put `name` in the place of the lowest standard feat taken at `level_max` or below, so the slot is not the illegality.
    Falls back to adding it when the build has no such feat."""
    m = copy.deepcopy(build)
    cand = [f for f in m.feats if f.get("slot") == "Standard" and 0 < f.get("level", 0) <= level_max]
    if not cand:
        return _add_feat(build, name, level_max)
    cand.sort(key=lambda f: (f["level"], f["name"]))
    cand[0]["name"] = name
    return m


def _standard_levels(build) -> list:
    return sorted({f["level"] for f in build.feats if f.get("slot") == "Standard" and f.get("level", 0) > 0})


def _req_types(f: dict) -> list:
    return [r["type"] for r in (f.get("requirements") or {}).get("all", [])]


def _simple(f: dict, types: list) -> bool:
    req = f.get("requirements") or {}
    return "Standard" in (f.get("groups") or []) and _req_types(f) == types and not req.get("one_of") and not req.get("none_of")


def mut_feat_prerequisite(build, env: Env, key: str):
    """A feat whose only requirement is another feat the build does not have, in the place of a level 1 standard feat."""
    owned = _owned(build, env)
    c = [n for n, f in env.feats().items() if _simple(f, ["Feat"]) and n not in owned
         and (f["requirements"]["all"][0].get("item") or [None])[0] not in owned and f.get("max_times") in (1, None)
         and "Proficiency" not in ((f["requirements"]["all"][0].get("item") or [""])[0] or "")]   # classes grant proficiencies: not a clean illegality
    name = _pick(c, key, 1)
    return None if name is None else Mutation("feat_prerequisite", name, "feat.prereq", _replace_standard(build, name))


def mut_bab_requirement(build, env: Env, key: str):
    """A feat whose only requirement is a base attack bonus of 8 or more, in the place of a level 1 standard feat."""
    owned = _owned(build, env)
    c = [n for n, f in env.feats().items() if _simple(f, ["BAB"]) and n not in owned and (f["requirements"]["all"][0].get("value") or 0) >= 8]
    name = _pick(c, key, 2)
    return None if name is None else Mutation("bab_requirement", name, "feat.prereq", _replace_standard(build, name))


def mut_alignment_restriction(build, env: Env, key: str):
    """An alignment the classes do not allow."""
    bad = env.disallowed_alignments(build)
    name = _pick(bad, key, 3)
    if name is None:
        return None
    m = copy.deepcopy(build)
    m.alignment = name
    return Mutation("alignment_restriction", name, "alignment.invalid", m)


def mut_class_level_requirement(build, env: Env, key: str):
    """A feat whose benefit needs a class level share the build lacks (Knowledge of Battle needs half the heroic levels in Favored Soul)."""
    name = "Knowledge of Battle"
    if name not in env.feats() or name in _owned(build, env) or build.class_levels.get("Favored Soul", 0) >= 10:
        return None
    return Mutation("class_level_requirement", name, "feat.class_threshold", _add_feat(build, name, 1))


def mut_duplicate_feat(build, env: Env, key: str):
    """A second copy of a feat that can be taken once."""
    feats = env.feats()
    c = [f["name"] for f in build.feats if f.get("slot") == "Standard" and f.get("level", 0) > 0 and (feats.get(f["name"]) or {}).get("max_times") == 1]
    name = _pick(c, key, 4)
    if name is None:
        return None
    lvl = max(f["level"] for f in build.feats if f["name"] == name)
    return Mutation("duplicate_feat", name, "feat.dupes", _add_feat(build, name, lvl))


def mut_slot_overflow(build, env: Env, key: str):
    """One more standard feat than the slots of a level allow."""
    levels = _standard_levels(build)
    if not levels:
        return None
    owned = _owned(build, env)
    c = [n for n, f in env.feats().items() if "Standard" in (f.get("groups") or []) and not _req_types(f)
         and not (f.get("requirements") or {}).get("one_of") and f.get("max_times") == 1 and n not in owned]
    name = _pick(c, key, 5)
    return None if name is None else Mutation("slot_overflow", None, "feat.slot_missing", _add_feat(build, name, levels[0]))


MUTATIONS: dict = {
    "feat_prerequisite": mut_feat_prerequisite,
    "bab_requirement": mut_bab_requirement,
    "alignment_restriction": mut_alignment_restriction,
    "class_level_requirement": mut_class_level_requirement,
    "duplicate_feat": mut_duplicate_feat,
    "slot_overflow": mut_slot_overflow,
}

Checker = Callable[[object], list]   # build -> list of violations {"code", "subject", "severity"}


def default_checker() -> Checker:
    sys.path.insert(0, str(ROOT))
    from ddoengine import cache, legal
    if not cache.cache_is_fresh():
        raise SystemExit("error: the data cache is stale or missing; loading it would rebuild it silently. Fix: stop and rebuild it deliberately.")
    data = cache.load()
    return lambda build: legal.check(build, data)["violations"]


def _sig(violations: list) -> dict:
    out: dict = {}
    for v in violations:
        k = (v["code"], str(v["subject"]))
        out[k] = out.get(k, 0) + 1
    return out


def _more(after: dict, before: dict, mu: Mutation) -> bool:
    """The checker reports something it did not report before: the expected code on the mutated subject (or on any subject)."""
    if mu.subject is None:
        return sum(n for (c, _), n in after.items() if c == mu.code) > sum(n for (c, _), n in before.items() if c == mu.code)
    return after.get((mu.code, mu.subject), 0) > before.get((mu.code, mu.subject), 0)


def run(builds: list, checker: Checker, env: Env, classes=None) -> dict:
    """Aggregates over `builds` (a list of Build objects). Deterministic."""
    classes = list(classes or MUTATIONS)
    stats = {c: {"applicable": 0, "detected": 0} for c in classes}
    flagged = 0
    for i, b in enumerate(builds):
        base = checker(b)
        bs = _sig(base)
        if any(v["code"] in COVERED_CODES and v.get("severity", "error") == "error" for v in base):
            flagged += 1
        key = f"build{i}"
        for c in classes:
            mu = MUTATIONS[c](b, env, key)
            if mu is None:
                continue
            stats[c]["applicable"] += 1
            after = _sig(checker(mu.build))
            if _more(after, bs, mu):
                stats[c]["detected"] += 1
    for c, s in stats.items():
        s["rate"] = (s["detected"] / s["applicable"]) if s["applicable"] else None
    return {"schema": 1, "n_builds": len(builds), "classes": stats, "unmodified_flagged": flagged,
            "unmodified_flagged_rate": (flagged / len(builds)) if builds else None,
            "note": "counts only; a flagged unmodified build is an upper bound of false alarms (a published build can be really illegal)"}


def verdicts(res: dict, thresholds: dict = THRESHOLDS) -> dict:
    """Pre-registered verdicts: per covered class, and the wording state of the screen."""
    per = {}
    for c, s in res["classes"].items():
        if s["applicable"] == 0:
            per[c] = "not_assessable"
        else:
            per[c] = "covered" if s["rate"] >= thresholds["detection_min"] else "not_covered"
    rate = res["unmodified_flagged_rate"]
    if rate is None:
        wording = "not_assessable"
    elif rate > thresholds["informational_wording_above"]:
        wording = "informational"
    elif rate > thresholds["flagged_unmodified_max"]:
        wording = "finding_wording_with_caveat"
    else:
        wording = "finding_wording"
    return {"classes": per, "wording": wording, "thresholds": thresholds}


def load_builds(paths: list) -> list:
    sys.path.insert(0, str(ROOT))
    from ddoengine import ddobuild_import
    files = []
    for p in paths:
        p = Path(p)
        files += sorted(p.glob("*.DDOBuild")) if p.is_dir() else [p]
    return [ddobuild_import.load(str(f)) for f in files]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan")
    r = sub.add_parser("run")
    r.add_argument("--builds", nargs="+", required=True)
    r.add_argument("--out", default=str(RULE_DIR / "results.json"))
    c = sub.add_parser("check-results")
    c.add_argument("path", nargs="?", default=str(RULE_DIR / "results.json"))
    a = ap.parse_args(argv)
    if a.cmd == "plan":
        print(json.dumps({"classes": {k: (v.__doc__ or "").strip() for k, v in MUTATIONS.items()}, "thresholds": THRESHOLDS,
                          "covered_codes": COVERED_CODES}, indent=1))
        return 0
    if a.cmd == "check-results":
        print(json.dumps(verdicts(json.loads(Path(a.path).read_text(encoding="utf-8"))), indent=1))
        return 0
    out = Path(a.out)
    if out.exists():
        print(f"error: {out.name} exists: the mutation test runs once. Fix: a re-run needs a new pre-registration with a written reason.", file=sys.stderr)
        return 2
    res = run(load_builds(a.builds), default_checker(), LegalEnv())
    res["verdicts"] = verdicts(res)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(out, 0o444)
    print(json.dumps({"n_builds": res["n_builds"], "verdicts": res["verdicts"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

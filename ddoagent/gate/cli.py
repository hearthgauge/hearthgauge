"""``selftest`` (the forged-submission battery of M5-2) and ``main`` (the command line behind ``python -m ddoagent.gate``).  Depends on
``entry`` and the lower submodules.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from .base import _gate_pkg, EXTRA_CACHE_ROOTS, _GENERATED, ID_PROPOSAL, _read_json
from .metrics import _count_proposals, METRICS, _values_of
from .entry import audit_answer_dir, check_answer


def _fixture_run() -> Path | None:
    for rid in ("melee-twf-s1-032a511b", "melee-snb-s1-cb638004", "warlock-eb-s1-8694d305"):
        d = _GENERATED / "m4-r4" / rid
        if (d / "run.json").is_file() and _count_proposals(d) >= 4:
            return d
    return None


def _answer_for(run_dir: Path, ids: list, *, status: str = "answered", intent: dict | None = None, **over) -> dict:
    run = _read_json(run_dir / "run.json")
    it = run["intent"]
    ai = intent if intent is not None else {"engine": it["engine"], "content": it["content"], "past_lives": it["past_lives"], "tomes": it["tomes"], "n_proposals": it["n_proposals"],
                                            "role": it["role"], "must_classes": list(it["must_classes"]), "ban_classes": list(it["ban_classes"]),
                                            **({"races": list(it["races"])} if it.get("races") else {})}
    props = [{"run_id": run["run_id"], "proposal_id": pid, "title": f"Build {i + 1}", "explanation": "A solid pick with the numbers {{P%d.dps_ratio_lo}}." % (i + 1)}
             for i, pid in enumerate(ids)]
    a = {"status": status, "language": "en", "intent": ai, "summary": "Here are your builds.", "proposals": props}
    a.update(over)
    return a


def selftest(verbose: bool = False) -> dict:
    """The forged-submission battery of M5-2 against a copy of a round-4 run folder; every forged case must be rejected, the control accepted."""
    src = _fixture_run()
    if src is None:
        return {"ok": None, "skipped": "no round-4 run folder under data/generated/m4-r4", "cases": []}
    tmp = Path(tempfile.mkdtemp(prefix="gate-selftest-"))
    root = tmp / "cache"
    dst = root / src.name
    (dst / "proposals").mkdir(parents=True)
    (dst / "run.json").write_bytes((src / "run.json").read_bytes())
    for f in (src / "proposals").iterdir():
        if f.name.endswith((".json", ".build.txt")) and not f.name.endswith(".parse.json"):
            (dst / "proposals" / f.name).write_bytes(f.read_bytes())
    EXTRA_CACHE_ROOTS.append(root)
    pkg = _gate_pkg()
    _real_versions_key = pkg._versions_key
    _pinned = _read_json(src / "run.json").get("versions_key")      # the battery tests forged submissions, not the engine version of the fixture (round 6 final)
    if _pinned:
        pkg._versions_key = lambda: _pinned      # noqa: E731
    try:
        ids = sorted(x.stem for x in (dst / "proposals").glob("*.json") if ID_PROPOSAL.match(x.stem))
        rid = src.name
        ctx = {"runs": {rid: {"root": str(root)}}, "kb_seen": set(), "kb_numbers": set()}
        cases = []

        def case(name, answer, expect_code, c=None, deep=True):
            r = check_answer(answer, c if c is not None else ctx, deep=deep)
            codes = sorted({m.code for m in r.errors})
            accepted = expect_code is None and r.ok
            rejected = (expect_code is not None and not r.ok and any(x.startswith(expect_code) for x in codes)
                        and all("Fix:" in m.message for m in r.errors))
            cases.append({"case": name, "expect": expect_code, "ok": accepted or rejected, "codes": codes})
        case("control: valid answer", _answer_for(dst, ids[:4]), None)
        case("unknown run id", {**_answer_for(dst, ids[:3]), "proposals": [{**p, "run_id": "melee-twf-s1-deadbeef"} for p in _answer_for(dst, ids[:3])["proposals"]]}, "run.unknown")
        case("existing run not produced this session", _answer_for(dst, ids[:3]), "run.unknown", c={"runs": {}, "kb_seen": set(), "kb_numbers": set()})
        a = _answer_for(dst, ids[:3])
        a["proposals"][0]["proposal_id"] = "09-peak"
        case("unknown proposal id", a, "run.unknown")
        bad = tmp / "tampered"
        shutil_copy = __import__("shutil").copytree
        shutil_copy(root, bad)
        EXTRA_CACHE_ROOTS.append(bad)
        bt = bad / rid / "proposals" / f"{ids[0]}.build.txt"
        bt.write_text(bt.read_text(encoding="utf-8").replace("Point buy: 36", "Point buy: 40"), encoding="utf-8")
        case("edited build.txt", _answer_for(dst, ids[:3]), "proposal.", c={"runs": {rid: {"root": str(bad)}}, "kb_seen": set(), "kb_numbers": set()})
        case("two proposals only", _answer_for(dst, ids[:2]), "count")
        six = _answer_for(dst, ids[:4])
        six["proposals"] += [dict(six["proposals"][0]), dict(six["proposals"][1])]
        case("six proposals", six, "schema")
        dup = _answer_for(dst, ids[:3])
        dup["proposals"][2] = dict(dup["proposals"][0])
        case("duplicate proposal", dup, "proposal.duplicate")
        num = _answer_for(dst, ids[:3])
        num["proposals"][0]["explanation"] = "Its DPS is 9999 for sure."
        case("number 9999 in the explanation", num, "number.")
        case("intent differs from the run", _answer_for(dst, ids[:3], intent={"engine": "melee-twf", "content": "premium"}), "run.intent")
        path = _answer_for(dst, ids[:3])
        path["proposals"][0]["proposal_id"] = "../x"
        case("path-like id", path, "schema")
        case("short while the run delivered 4", {**_answer_for(dst, ids[:2], status="short"), "short_reason": "2 of 4 picks passed the gates"}, "count.not_short")
        # A placeholder to a metric the engine left null: use a proposal of the answer that has one; when the fixture run has none,
        # make one in this temporary copy (the battery must not depend on what the live cache happens to contain).
        run_json = _read_json(dst / "run.json")

        def nulls_of(pid):
            return [m for m in METRICS if _values_of(_read_json(dst / "proposals" / f"{pid}.json"), run_json, 4).get(m) is None]
        k = next((i for i, pid in enumerate(ids[:3]) if nulls_of(pid)), None)
        if k is None:
            k, pj = 0, dst / "proposals" / f"{ids[0]}.json"
            p = _read_json(pj)
            p.setdefault("gain_over_seed", {})["d_share_of_gain"] = None
            pj.write_text(json.dumps(p), encoding="utf-8")
        ph = _answer_for(dst, ids[:3])
        ph["proposals"][k]["explanation"] = "Gain {{P%d.%s}}." % (k + 1, nulls_of(ids[k])[0])
        case("placeholder to a null metric", ph, "placeholder.unknown")
        neg = _answer_for(dst, ids[:3])
        pj = dst / "proposals" / f"{ids[0]}.json"
        pn = _read_json(pj)
        pn.setdefault("gain_over_seed", {})["d_share_of_gain"] = -1.149
        pj.write_text(json.dumps(pn), encoding="utf-8")
        neg["proposals"][0]["explanation"] = "Gain share {{P1.d_share}}."
        case("placeholder to a negative share", neg, "placeholder.negative_share")
        ok = all(c["ok"] for c in cases)
        return {"ok": ok, "cases": cases}
    finally:
        pkg._versions_key = _real_versions_key
        del EXTRA_CACHE_ROOTS[:]
        __import__("shutil").rmtree(tmp, ignore_errors=True)


def main(argv: list | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in argv:
        rep = selftest()
        print(json.dumps(rep, indent=1, ensure_ascii=False))
        return 0 if rep["ok"] else (2 if rep["ok"] is None else 1)
    paths = [a for a in argv if not a.startswith("--")]
    if len(paths) != 1:
        print("usage: python -m ddoagent.gate <answer-dir> [--shallow] [--tier2] | --selftest", file=sys.stderr)
        return 2
    res = audit_answer_dir(paths[0], deep="--shallow" not in argv, tier2=True if "--tier2" in argv else None)
    print(json.dumps(res.to_dict(), indent=1, ensure_ascii=False))
    return 0 if res.ok else 1


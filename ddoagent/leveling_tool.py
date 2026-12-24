"""Read-only ``get_leveling_plan`` tool (round 6, Wave Q3b). Loaded by ``ddoagent.tools._load_extensions``.

Reads the leveling sidecar ``proposals/<proposal_id>.leveling.json`` that ``ddoengine.generate`` writes when the Intent carries a
``leveling`` preset (maintainer design, section 5.5): per-level rows, the AP purchase order, the online level, dead zones,
milestones, flags and the trust rung. Everything is report-only (trust rung T0) and relative: there is no monster or timing
reference. The tool returns levels, names and words; it deliberately returns no Comfort figure to quote (the gate's leveling rules
check levels, dead zones and "comes online at N" claims against this same file, see ``sidecar_facts``).

Stdlib only; ``ddoengine.cache`` is imported lazily, only to turn element ids into display names.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

SIDECAR_SUFFIX = ".leveling.json"
MAX_PLAN_CHARS = 9500                     # [D] round 6, stays under tools.MAX_TOOL_RESULT_CHARS (12000)

LEVELING_FLAG_GLOSSARY = {
    "no_monster_reference": "there is no monster or timing reference: the plan says how the build compares with other builds level by level, never how a quest or an Elite difficulty will feel",
    "trust_rung_T0": "trust rung T0: report only; the generator did not search or prune by leveling, the plan describes a finished build",
    "ap_order_derived": "the order of enhancement purchases is derived by a rule (nested, no respec), not searched",
    "leveling_gear_D": "the gear policy of the leveling snapshots is a default assumption (none or cannith crafting), not a verified loadout",
    "caster_clear_D": "the caster's clearing speed at low levels uses default (level D) assumptions",
    "difficulty_not_scaled": "the difficulty setting does not scale the comparison",
    "dimension_dropped_no_signal": "one comparison dimension carried no signal and was dropped",
    "worlds_not_swept": "alternative assumption worlds were not swept",
    "engine_unsupported": "this engine has no pool of leveling builds to compare with: the comparison is the build against itself, so only its shape (weak and strong stretches) is meaningful",
}

_TREE_NAMES: dict | None = None


def norm(x) -> str:
    s = unicodedata.normalize("NFKD", str(x or "")).encode("ascii", "ignore").decode().lower().replace("'", "")
    return re.sub(r"[^a-z0-9+]+", " ", s).strip()


def _element_names() -> dict:
    """(tree, internal element id) -> display name, from the engine cache (empty when unavailable)."""
    global _TREE_NAMES
    if _TREE_NAMES is None:
        out: dict = {}
        try:
            from ddoengine import cache
            for tname, t in cache.load().trees.items():
                for it in t.get("items") or []:
                    if it.get("internal") and it.get("name"):
                        out[(t.get("name") or tname, it["internal"])] = it["name"]
        except Exception:       # noqa: BLE001 - names are a convenience
            out = {}
        _TREE_NAMES = out
    return _TREE_NAMES


def sidecar_path(folder, proposal_id: str) -> Path:
    return Path(folder) / "proposals" / f"{proposal_id}{SIDECAR_SUFFIX}"


def load_sidecar(folder, proposal_id: str) -> dict | None:
    try:
        d = json.loads(sidecar_path(folder, proposal_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _bands(ev: dict) -> list:
    """Every band dict of the evaluation (a preset such as late-bloomer has several), in order."""
    return [b for b in ev.get("bands") or [] if isinstance(b, dict)]


def _first_band(ev: dict) -> dict:
    bands = _bands(ev)
    return bands[0] if bands else {}


def _band_zones(bands: list) -> list:
    """Dead zones of all bands as dicts, in band order."""
    return [z for b in bands for z in b.get("dead_zones") or [] if isinstance(z, dict) and "lo" in z and "hi" in z]


def _band_pass(bands: list):
    """True when every band passes, False when any fails, None when none failed but some are unjudged."""
    flags = [b.get("pass") for b in bands]
    if not flags:
        return None
    if any(f is False for f in flags):
        return False
    return True if all(f is True for f in flags) else None


def _min_of(bands: list, key: str):
    vals = [b[key] for b in bands if b.get(key) is not None]
    return min(vals) if vals else None


def _target_value_for(bands: list, L: int):
    """Target value of the band that contains level L (the first band when none does)."""
    for b in bands:
        try:
            if int(b["lo"]) <= L <= int(b["hi"]):
                tv = (b.get("target") or {}).get("value")
                return tv if isinstance(tv, (int, float)) else None
        except (KeyError, TypeError, ValueError):
            continue
    tv = (bands[0].get("target") or {}).get("value") if bands else None
    return tv if isinstance(tv, (int, float)) else None


def _plan_levels(plan: list, names: dict) -> tuple:
    """``(feat_levels, ap_levels, class_change_levels)`` of the plan rows, keyed by normalised name."""
    feat_levels: dict = {}
    ap_levels: dict = {}
    change: set = set()
    prev = None
    for r in plan:
        L = int(r["level"])
        for f in r.get("feats") or []:
            feat_levels.setdefault(norm(f.get("name")), set()).add(L)
        for a in r.get("ap") or []:
            nm = names.get((a.get("tree"), a.get("element")))
            for x in (a.get("selection"), nm, (nm or "").split(": ", 1)[-1] if nm else None):
                if x:
                    ap_levels.setdefault(norm(x), set()).add(L)
        if prev is not None and r.get("class") != prev:
            change.add(L)
        prev = r.get("class")
    return feat_levels, ap_levels, change


def sidecar_facts(sc: dict, names: dict | None = None) -> dict:
    """The claims the gate checks, from one sidecar: ``online_level``, ``dead_zones`` [(lo, hi)], ``dead_levels``, ``feat_levels``
    {norm(feat): levels}, ``ap_levels`` {norm(selection / element / tree): levels}, ``class_change_levels``, ``classes``, ``levels``."""
    ev = sc.get("evaluation") or {}
    bands = _bands(ev)
    zones = sorted({(int(z["lo"]), int(z["hi"])) for z in _band_zones(bands)})
    plan = [r for r in sc.get("plan") or [] if isinstance(r, dict) and "level" in r]
    names = _element_names() if names is None else names
    feat_levels, ap_levels, change = _plan_levels(plan, names)
    online = _min_of(bands, "online_level") if bands else ev.get("online_level")
    return {"online_level": online, "first_ok_level": _min_of(bands, "first_ok_level"), "dead_zones": zones,
            "dead_levels": {L for a, b in zones for L in range(a, b + 1)}, "feat_levels": feat_levels, "ap_levels": ap_levels,
            "class_change_levels": change, "classes": {str(r.get("class")) for r in plan}, "levels": {int(r["level"]) for r in plan},
            "pass": _band_pass(bands), "trust_rung": ev.get("trust_rung") or "T0", "profile": (ev.get("spec") or {}).get("profile")}


def _group_ap(ap: list, names: dict, label) -> list:
    """One string per (tree, element, selection): 'Archmage: Spell Craft x3 (3 AP)'."""
    order: list = []
    agg: dict = {}
    for a in ap:
        key = (a.get("tree"), a.get("element"), a.get("selection"))
        if key not in agg:
            agg[key] = [0, 0]
            order.append(key)
        agg[key][0] += 1
        agg[key][1] += int(a.get("cost") or 0)
    out = []
    for key in order:
        tree, el, sel = key
        nm = names.get((tree, el)) or el or "?"
        nm = nm.split(": ", 1)[1] if ": " in nm else nm
        txt = f"{label(tree, 40)}: {label(nm, 50)}"
        if sel:
            txt += f" [{label(sel, 40).split(': ', 1)[-1]}]"
        n, cost = agg[key]
        txt += (f" x{n}" if n > 1 else "") + f" ({cost} AP)"
        out.append(txt)
    return out


def _level_state(L: int, dead: set, ev_row: dict, tv) -> str:
    lo = (ev_row.get("comfort") or {}).get("lo")
    if L in dead:
        return "dead"
    if isinstance(lo, (int, float)):
        return "below_target" if (tv is not None and lo < tv) else "ok"
    return "not_evaluated"


def _plan_row(r: dict, prev_class, state: str, ev_row: dict, names: dict, label) -> dict:
    row = {"level": int(r["level"]), "class": label(r.get("class"), 30), "state": state, "weakest": ev_row.get("weakest")}
    if prev_class is not None and r.get("class") != prev_class:
        row["class_change"] = True
    if r.get("feats"):
        row["feats"] = [f"{label(f.get('name'), 60)} ({label(f.get('slot'), 30)})" for f in r["feats"]]
    if r.get("ap"):
        row["ap"] = _group_ap(r["ap"], names, label)
    if r.get("ability_raise"):
        row["ability_raise"] = label(r["ability_raise"], 20)
    if r.get("feats_not_available_in_first_life"):
        row["feats_not_in_first_life"] = [label(f.get("name"), 60) for f in r["feats_not_available_in_first_life"]]
    return row


def plan_rows(sc: dict, label=None) -> tuple:
    """``(rows, class_runs)`` of one sidecar: per level the class, the state (dead / below_target / ok / not_evaluated), the weakest dimension,
    the feats and the enhancement purchases by name. Shared by the tool and by the gate's Markdown rendering."""
    label = label or (lambda x, n=80: re.sub(r"[^\w .,:'()+\-]", "", str(x))[:n])
    ev = sc.get("evaluation") or {}
    bands = _bands(ev)
    dead = {L for z in _band_zones(bands) for L in range(int(z["lo"]), int(z["hi"]) + 1)}
    names = _element_names()
    lvrows = {int(r["level"]): r for r in ev.get("levels") or [] if isinstance(r, dict) and "level" in r}
    rows, prev_class = [], None
    for r in sc.get("plan") or []:
        L = int(r["level"])
        ev_row = lvrows.get(L) or {}
        rows.append(_plan_row(r, prev_class, _level_state(L, dead, ev_row, _target_value_for(bands, L)), ev_row, names, label))
        prev_class = r.get("class")
    runs: list = []
    for r in sc.get("plan") or []:
        if runs and runs[-1]["class"] == label(r.get("class"), 30):
            runs[-1]["hi"] = int(r["level"])
        else:
            runs.append({"class": label(r.get("class"), 30), "lo": int(r["level"]), "hi": int(r["level"])})
    return rows, runs


def _handler_factory(t):
    def handler(ctx, args):
        rid, pid = args["run_id"], args["proposal_id"]
        folder = t._in_session(ctx, rid, pid)
        sc = load_sidecar(folder, pid)
        if sc is None:
            raise t._fix("no_leveling_plan", f"proposal {pid} of run {rid} has no leveling plan (its run was made without a leveling preset).",
                         "call run_generator again with the intent's `leveling` field set to a preset (for example comfortable-from-1) and read the plan of that run; "
                         "if the player did not ask about leveling, do not call this tool.")
        ev = sc.get("evaluation") or {}
        spec = ev.get("spec") or {}
        bands = _bands(ev)
        band = bands[0] if bands else {}
        tgt = band.get("target") or {}
        zones = _band_zones(bands)
        label = t._label
        rows, runs = plan_rows(sc, label)
        miles = {k: {"level": m["level"], "ev": label(m.get("ev"), 4), "basis": label(m.get("basis"), 60), "source": label(m.get("source"), 60)} for k, m in (ev.get("milestones") or {}).items()
                 if isinstance(m, dict) and m.get("level") is not None}
        flags = list(ev.get("flags") or [])
        ref = ev.get("reference") or {}
        caveats = []
        if ref.get("kind") == "self" or "engine_unsupported" in flags:
            caveats.append("This engine has no reference pool of published builds: the plan has no relative scale. Do not say the build is online, has no dead zone or is comfortable; say there is no scale to judge it by.")
        if "dimension_dropped_no_signal" in flags or any((r.get("dropped") for r in ev.get("levels") or [] if isinstance(r, dict))):
            caveats.append("At least one dimension (for example survivability) carried no signal at some levels and was dropped: 'no dead zone' and 'online at level N' rest on the remaining dimensions only. Say so in the same sentence.")
        if spec.get("content") == "f2p":
            caveats.append("The free-to-play content filter is not applied to the finished build (races, classes, trees and tomes may be paid): do not call the plan free-to-play playable.")
        if any(r.get("feats_not_in_first_life") for r in rows):
            caveats.append("Some feats of the finished build are past-life feats that a first life cannot buy (listed as feats_not_in_first_life): do not present them as purchases.")
        if (spec.get("life") or "") == "first":
            caveats.append("Spell milestones use an optimistic ability score (tomes and gear counted from level 1): a caster milestone may arrive later than listed at the real first-life ability score.")
        gear = ev.get("gear") or {}
        data = {
            "run_id": rid, "proposal_id": pid, "trust_rung": ev.get("trust_rung") or "T0", "report_only": True,
            "disclosure_you_must_state": {
                "no_monster_reference": "No monster or timing reference exists: the plan is relative (this build against other builds, level by level), not a promise that any quest or Elite difficulty will be comfortable.",
                "report_only": "The leveling plan is a report on a finished build (trust rung T0, report only): the generator did not search or prune by leveling, and the purchase order is derived by a rule."},
            "spec": {"profile": spec.get("profile"), "life": spec.get("life"), "content": spec.get("content"), "difficulty": spec.get("difficulty"),
                     "priority": spec.get("priority"), "gear_policy": ev.get("gear_policy")},
            "reference": {"kind": ref.get("kind"), "n": ref.get("n"), "status": ref.get("status")},
            "band": {"levels": f"{band.get('lo')}-{bands[-1].get('hi') if bands else None}", "target": {"name": tgt.get("name"), "ev": label(tgt.get("ev"), 4)}, "pass": _band_pass(bands),
                     "reason": "; ".join(str(b["reason"]) for b in bands if b.get("pass") is False and b.get("reason")) or band.get("reason"),
                     "online_level": _min_of(bands, "online_level"), "first_ok_level": _min_of(bands, "first_ok_level"),
                     "dead_zones": [{"levels": f"{z['lo']}-{z['hi']}" if z["lo"] != z["hi"] else str(z["lo"]), "weakest": z.get("weakest_dimension"),
                                     "hireling_coverable": z.get("hireling_coverable"), "ends_with": [label(x, 40) for x in z.get("ends_with") or []]} for z in zones],
                     "longest_dead_run": max((b["longest_dead_run"] for b in bands if isinstance(b.get("longest_dead_run"), (int, float))), default=band.get("longest_dead_run")),
                     "tough_floor_breach_levels": sorted({x["level"] for b in bands for x in b.get("floor_breaches") or [] if isinstance(x, dict) and "level" in x})},
            "class_order": runs, "levels": rows, "milestones": miles,
            "gear": {"policy": gear.get("policy"), "evidence": gear.get("evidence"), "notes": [label(x, 120) for x in (gear.get("notes") or [])[:2]]},
            "content_gaps": (ev.get("annotations") or {}).get("content_gaps"),
            "caveats_you_must_state": caveats, "flags": flags, "flag_glossary": {f: LEVELING_FLAG_GLOSSARY.get(f, "flagged by the generator") for f in flags},
            "plan_evidence": label(sc.get("plan_evidence"), 120),
            "how_to_use": ("Explain, in the request's language and in plain words: the class order, the levels at which the key feats and enhancements arrive (use the levels and names listed "
                           "here), the weak stretches (states dead or below_target) and what covers them, and the gear policy. Type level numbers and names as listed; do not type Comfort or any "
                           "decimal figure; never say the build is comfortable or easy on a named difficulty. State both disclosures above in your own words and every entry of caveats_you_must_state that applies."),
        }
        if len(bands) > 1:
            data["bands"] = [{"levels": f"{b.get('lo')}-{b.get('hi')}", "target": {"name": (b.get("target") or {}).get("name"), "ev": label((b.get("target") or {}).get("ev"), 4)},
                              "pass": b.get("pass"), "reason": b.get("reason"), "online_level": b.get("online_level"), "first_ok_level": b.get("first_ok_level")} for b in bands]
        notes = ["Level numbers, class order, dead zones, online_level and the feats and enhancements listed per level may be typed as written; the gate checks them against this plan.",
                 "state: dead = far below the band's target; below_target = under the target but not dead; ok = at or above it. The target itself is relative to other builds."]
        env = t._ok("get_leveling_plan", data, notes=notes)
        return t._fit(env, [("flag_glossary", t._drop_key("flag_glossary")), ("how_to_use", t._drop_key("how_to_use")),
                            ("content_gaps", t._drop_key("content_gaps")), ("gear", t._drop_key("gear"))], MAX_PLAN_CHARS)
    return handler


def tool_specs(t) -> list:
    return [t._spec("get_leveling_plan",
                    "Read the solo-leveling plan of one proposal (only for a run made with the intent's `leveling` preset): class order, per-level feats and enhancement purchases, "
                    "the level at which the build comes online, dead zones, milestones, flags, trust rung T0 and the two mandatory disclosures (no monster reference, report only). "
                    "Read-only. Quote levels and names, never Comfort decimals.",
                    {"run_id": t._RUN_SCHEMA, "proposal_id": t._PROP_SCHEMA}, _handler_factory(t), required=("run_id", "proposal_id"))]

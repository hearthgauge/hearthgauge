"""Top Gear on candidates (module topgear_report; exported as ``service.topgear``): ``topgear(build, owned_items, locked_slots, budget)`` (app milestone M5, option A).

A thin, versioned JSON layer over :func:`ddoengine.topgear.top_gear`: bytes in, hostile-input rules of the service, ``ServiceError``
out, ranks only. What it never does (maintainer decision D2): no percentage, no absolute DPS, no model-unit objective value
(the engine's ``measures`` block is dropped here), no Spearman. Every list is a rank, a direction or a label. Evidence is ``D`` and
``validated`` is ``false`` until the maintainers' gear-validation note is filled with the player captures.

Tank and healer engines or roles are *not rated* with the reason, as in ``report`` (decision D3): no search is run.

Asynchronous in the CLI sense: ``progress`` receives event dicts while the search runs, and ``budget`` is a profile
(``quick``, ``standard``, ``thorough``) or an evaluation count. There is no server and no job queue.
"""
from __future__ import annotations

import time
from typing import Callable

from . import SCHEMA_VERSION, SERVICE_VERSION
from .errors import ServiceError
from .importer import load_build

KIND = "topgear"
NOT_RATED_ROLES = ("tank", "healer", "heal")
NOT_RATED_REASON = {
    "tank": "Pas de classement d'objets pour un tank : le moteur ne discrimine pas les tanks (0 tank viable sur 884 générés), "
            "l'objectif de jeu d'objets d'un tank est dominé par les PV effectifs et la menace, non validés.",
    "healer": "Pas de classement d'objets pour un soigneur : la sortie de soin du moteur vaut 0 sur les deux soigneurs du corpus, "
              "aucun objectif de soin n'est calibré.",
}
MESSAGE = ("Classement d'objets que vous possédez, par le modèle du moteur : un rang et un sens, jamais un pourcentage ni un DPS. "
           "Hypothèse non validée contre le jeu (preuve D) : voir la note de validation du matériel des mainteneurs.")
LEGEND = {"rank": "1 = meilleur objet du lot pour cet emplacement, dans le jeu proposé ; deux objets de même effet partagent un rang",
          "direction": "up / down / same : sens du changement entre le jeu porté et le jeu proposé, par terme du modèle",
          "sets": "les jeux du fichier et le jeu proposé, du meilleur au moins bon ; un rang égal veut dire sans différence pour le modèle"}


def _as_build(x):
    if isinstance(x, (bytes, bytearray, memoryview)):
        return load_build(x)
    if hasattr(x, "class_levels") and hasattr(x, "race"):
        return x
    raise ServiceError("bad_request", f"build must be a Build or the bytes of a .DDOBuild file, got {type(x).__name__}",
                       "read the file in binary mode and pass its bytes")


def _owned_arg(x):
    """``None`` | text | bytes of a text file | list of names or ``(name, augments)`` -> what the engine takes."""
    if x is None or isinstance(x, str):
        return x
    if isinstance(x, (bytes, bytearray, memoryview)):
        try:
            return bytes(x).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ServiceError("input_rejected", "the owned-items file is not valid UTF-8", "save the items list as UTF-8 text") from None
    try:
        out = []
        for e in x:
            out.append((e, ()) if isinstance(e, str) else (str(e[0]), tuple(e[1])))
        return out
    except (TypeError, IndexError):
        raise ServiceError("bad_request", "owned_items must be text, bytes, or a list of names or (name, augments)",
                           "pass the content of the items file, or a list of item names") from None


def _split_fix(exc: Exception) -> tuple[str, str]:
    text = str(exc)
    msg, sep, fix = text.partition("Fix:")
    return msg.strip().rstrip("."), (fix.strip() if sep else "check the inputs")


def _engine_block(ctx, chosen: str | None) -> dict:
    return {"value": ctx.engine, "status": "chosen" if chosen else "proposed",
            "label": "moteur choisi par l'utilisateur" if chosen else "moteur proposé, à confirmer"}


def _label(rank: int, of: int) -> str:
    return f"objet {rank} sur {of}"


def topgear(build, owned_items=None, locked_slots=(), budget="standard", *, level: int | None = None, gear_set=None,
            engine: str | None = None, role: str | None = None, allow_type_change: bool = False, augments: str = "fixed",
            progress: Callable | None = None) -> dict:
    """Top Gear report of a build among the items its owner has (``service/topgear.schema.json``).

    ``build``: a ``Build`` or the bytes of a ``.DDOBuild``. ``owned_items``: ``None`` (every item of every gear set stored in the
    file), the text of an items list (DDO Builder export format, or one name per line) or a list of names. ``locked_slots``: slots
    kept as worn (``Ring`` locks both). ``budget``: ``quick`` | ``standard`` | ``thorough`` or an evaluation count. Raises
    :class:`ServiceError` (``bad_request``, ``input_rejected``, ``unsupported_engine``, ``data_error``).
    """
    from ddoengine import effects, gearsets as gs, score, topgear as tg
    from .report import data_version
    b = _as_build(build)
    owned = _owned_arg(owned_items)
    try:
        tg.resolve_budget(budget)
        tg.normalize_locked(locked_slots)
        ctx = tg.make_context(b, engine, role, gs._data(None))
    except gs.UnsupportedEngine as exc:
        msg, fix = _split_fix(exc)
        raise ServiceError("unsupported_engine", msg, fix) from None
    except ValueError as exc:
        msg, fix = _split_fix(exc)
        raise ServiceError("bad_request", msg, fix) from None
    rep = {
        "schema_version": SCHEMA_VERSION, "service_version": SERVICE_VERSION, "kind": KIND, "absolute_reliable": False,
        "validated": False, "evidence": "D", "message": MESSAGE, "engine_version": score.engine_version(), "data_version": data_version(),
        "build": {"name": b.name or "", "race": b.race or "", "level": int(b.level or 0)},
        "engine": _engine_block(ctx, engine), "role": {"value": ctx.role},
        "scored": True, "not_scored": None, "legend": dict(LEGEND),
    }
    if ctx.role in NOT_RATED_ROLES or ctx.engine in NOT_RATED_ROLES:
        key = "healer" if "healer" in (ctx.role, ctx.engine) or ctx.role == "heal" else "tank"
        rep.update(scored=False, not_scored={"reason": NOT_RATED_REASON[key]})
        return rep
    t0 = time.perf_counter()
    try:
        res = tg.top_gear(b, owned, locked_slots, level=level, gear_set=gear_set, budget=budget, role=role, allow_type_change=allow_type_change,
                          augments=augments, progress=progress, ctx=ctx)
    except effects.UnknownBonusType as exc:
        msg, fix = _split_fix(exc)
        raise ServiceError("data_error", msg, fix) from None
    except tg.OwnedParseError as exc:
        msg, fix = _split_fix(exc)
        raise ServiceError("bad_request", msg, fix) from None
    except gs.UnsupportedEngine as exc:
        msg, fix = _split_fix(exc)
        raise ServiceError("unsupported_engine", msg, fix) from None
    except ValueError as exc:
        msg, fix = _split_fix(exc)
        raise ServiceError("bad_request", msg, fix) from None
    prop, start = res["proposal"], res["start"]
    slots = []
    for sr in res["slot_ranks"]:
        slot = sr["slot"]
        rows = []
        for r in sr["rows"]:
            rows.append({"item": r["item"], "augments": r["augments"], "rank": r["rank"], "of": sr["of"], "label": _label(r["rank"], sr["of"]),
                         "worn": start.get(slot) == {"item": r["item"], "augments": r["augments"]},
                         "proposed": prop.get(slot) == {"item": r["item"], "augments": r["augments"]}, "flags": r["flags"]})
        slots.append({"slot": slot, "of": sr["of"], "rows": rows, "not_combinable": sr["not_combinable"]})
    sets = [{"name": r["name"], "kind": r["kind"], "rank": r["rank"], "of": len(res["set_ranks"])} for r in res["set_ranks"]]
    order = []
    for i, r in enumerate(res["set_ranks"]):
        if i:
            order.append("=" if r["rank"] == res["set_ranks"][i - 1]["rank"] else ">")
        order.append(r["name"])
    rep.update({
        "engine": {**_engine_block(ctx, res["engine"] if engine else None)},
        "role": {"value": res["role"]},
        "level": res["level"], "start_set": res["start_set"], "locked": res["locked"],
        "budget": {"requested": budget if isinstance(budget, str) else None, "evals_budget": res["budget"], "evals_used": res["evals"],
                   "exhausted": any(n.startswith("budget_exhausted") for n in res["notes"])},
        "augments": res["augments"],
        "start": start, "proposal": prop, "changes": res["changes"], "proposal_differs": bool(res["changes"]),
        "improves": res["better_than_start"],
        "terms": {k: {"direction": v, "evidence": "D"} for k, v in res["terms"].items()},
        "slots": slots, "sets": sets, "sets_order": " ".join(order),
        "candidates": res["candidates"], "rejected": res["rejected"], "unresolved": res["unresolved"],
        "flags": res["flags"], "policy": res["policy"], "notes": res["notes"],
        "timing": {**res["timing"], "service_total_s": round(time.perf_counter() - t0, 3)},
    })
    return rep


def summary(rep: dict) -> str:
    """Plain-text rendering of a :func:`topgear` report (ranks and directions only)."""
    b = rep["build"]
    label = "engine chosen by you" if rep["engine"]["status"] == "chosen" else "engine proposed, to confirm"     # the JSON label stays French
    out = [f'{b["name"]} ({b["race"]}, level {b["level"]})  engine {rep["engine"]["value"]} [{label}]']
    if not rep["scored"]:
        out.append(rep["not_scored"]["reason"])
        return "\n".join(out)
    out.append(f'scored at level {rep["level"]}, starting from the gear set "{rep["start_set"]}"; locked: {", ".join(rep["locked"]) or "none"}')
    if rep["changes"]:
        out.append("Proposed changes (best set found by a bounded search" + (", budget exhausted" if rep["budget"]["exhausted"] else "")
                   + "; model ranking, hypothesis not validated, not an optimum):")
        for c in rep["changes"]:
            out.append(f'  {c["slot"]}: {c["from"] or "-"}  ->  {c["to"] or "-"}')
        t = rep["terms"]
        out.append(f'  terms: dps_model {t["dps_model"]["direction"]}, ehp {t["ehp"]["direction"]} (direction only)')
    else:
        out.append("No change proposed: the search found nothing that improves the model's score among your candidates "
                   "(a bounded search, not a proof of an optimum" + ("; the evaluation budget was exhausted" if rep["budget"]["exhausted"] else "") + ").")
    out.append("Per slot (rank among your candidates, swapped into the proposed set):")
    for s in rep["slots"]:
        augs = [", ".join(r["augments"]) for r in s["rows"]]
        cut = [(r["item"], a[:60]) for r, a in zip(s["rows"], augs)]
        for k, r in enumerate(s["rows"]):
            tag = " [worn]" if r["worn"] else ""
            tag += " [proposed]" if r["proposed"] else ""
            a = augs[k]
            if len(a) > 60 and cut.count(cut[k]) == 1:              # cut at 60 characters, with a mark, unless two lines would then read the same
                a = a[:57].rstrip(", ") + "..."
            tied = sum(1 for o in s["rows"] if o["rank"] == r["rank"]) > 1
            num = f'item {k + 1} of {len(s["rows"])}' + (" (tie)" if tied else "")        # the position in the list; the JSON rank keeps ties
            out.append(f'  {s["slot"]:9} {num:19} {r["item"]}' + (f" ({a})" if a else "") + tag)
    out.append("Sets: " + rep["sets_order"])
    if rep["rejected"]:
        out.append("Not usable: " + "; ".join(f'{r["item"]} ({r["reason"]})' for r in rep["rejected"]))
    if rep["unresolved"]:
        out.append("Not recognised: " + "; ".join(f'{r["item"]} ({r["reason"]})' for r in rep["unresolved"]))
    for n in rep["notes"]:
        out.append("note: " + n)
    out.append("no percentage, no absolute DPS; evidence D, not validated against the game.")
    return "\n".join(out)

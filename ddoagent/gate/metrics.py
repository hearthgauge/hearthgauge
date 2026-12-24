"""The metric table of design 5.3: ``MetricSpec`` / ``METRICS`` (what each engine figure is called, its rounding and where it is read in a
proposal JSON), ``engine_values`` (the numbers of one proposal, always read from the run folder) and ``_display``.  Depends on ``base``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

from .base import ID_PROPOSAL, _read_json


def _dig(obj, *path):
    for key in path:
        if isinstance(obj, (list, tuple)):
            if not isinstance(key, int) or not -len(obj) <= key < len(obj):
                return None
            obj = obj[key]
        elif isinstance(obj, dict):
            obj = obj.get(key)
        else:
            return None
        if obj is None:
            return None
    return obj


def _num(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _pct(x):
    """Fraction to percent without binary noise: Decimal arithmetic on the repr, back to float."""
    x = _num(x)
    return None if x is None else float(Decimal(repr(x)) * 100)


@dataclass(frozen=True)
class MetricSpec:
    name: str
    family: str          # dps | ehp | gear | robust | gain | count
    decimals: int
    unit: str            # ratio (a fraction: "59%" is 100 x value), percent (value already in percent), plain
    meaning_en: str
    meaning_fr: str
    getter: object = None   # (proposal_json, run_json, n_delivered) -> value | None

    def meaning(self, lang: str) -> str:
        return self.meaning_fr if lang == "fr" else self.meaning_en


METRICS: dict = {m.name: m for m in (
    MetricSpec("dps_ratio_lo", "dps", 2, "ratio",
               "tier-2 DPS, lower bound, in units of the engine's KB median (1.00 = a typical published build of that engine)",
               "DPS de niveau 2, borne basse, en unites de la mediane KB du moteur (1,00 = un build publie typique de ce moteur)",
               lambda p, r, n: _num(_dig(p, "vector_tier2_lo", 0))),
    MetricSpec("dps_ratio", "dps", 2, "ratio", "tier-2 DPS, mid estimate, same units",
               "DPS de niveau 2, estimation centrale, memes unites",
               lambda p, r, n: _num(_dig(p, "vector_tier2", 0))),
    MetricSpec("dps_sheet", "dps", 2, "ratio", "sheet-only DPS ratio (what the search sees)",
               "ratio de DPS d'apres la fiche seule (ce que voit la recherche)",
               lambda p, r, n: _num(_dig(p, "vector_tier1", 0))),
    MetricSpec("ehp_ratio", "ehp", 2, "ratio", "effective hit points against the skull target, relative to the engine's KB reference",
               "points de vie effectifs face au crane vise, relatifs a la reference KB du moteur",
               lambda p, r, n: _num(_dig(p, "vector_tier2", 1))),
    MetricSpec("ehp_value", "ehp", 0, "plain", "effective hit points, model units",
               "points de vie effectifs, unites du modele",
               lambda p, r, n: _num(_dig(p, "eval_tier2", "ehp", "value"))),
    MetricSpec("skull", "ehp", 0, "plain", "skull target of the survival check", "crane vise par le controle de survie",
               lambda p, r, n: _num(_dig(p, "eval_tier2", "ehp", "skull"))),
    MetricSpec("gear_kit_ratio", "gear", 2, "ratio", "DPS with the engine's reference gear kit, same units",
               "DPS avec le kit d'equipement de reference du moteur, memes unites",
               lambda p, r, n: _num(_dig(p, "vector_tier2", 2))),
    MetricSpec("gear_independence", "gear", 2, "ratio",
               "1.00 = the build keeps its damage when its gear is replaced by the reference kit",
               "1,00 = le build garde ses degats quand son equipement est remplace par le kit de reference",
               lambda p, r, n: _num(_dig(p, "eval_tier2", "gear", "independence"))),
    MetricSpec("rwp", "robust", 2, "ratio",
               "share of assumption worlds in which the build still outranks the engine's published median",
               "part des mondes d'hypotheses ou le build reste devant la mediane publiee du moteur",
               lambda p, r, n: _num(_dig(p, "audit", "rwp"))),
    MetricSpec("d_share", "gain", 0, "percent", "percent of the gain over the seed that rests on level-D (default) assumptions",
               "pourcentage du gain sur la graine qui repose sur des hypotheses de niveau D (par defaut)",
               lambda p, r, n: _pct(_dig(p, "gain_over_seed", "d_share_of_gain"))),
    MetricSpec("n_delivered", "count", 0, "plain", "number of proposals the generator delivered", "nombre de propositions livrees par le generateur",
               lambda p, r, n: float(n) if n is not None else None),
    MetricSpec("n_requested", "count", 0, "plain", "number of proposals requested", "nombre de propositions demandees",
               lambda p, r, n: _num(_dig(r, "intent", "n_proposals"))),
)}


# which metrics appear in the Markdown table (count metrics are run-level, they are only quotable)
TABLE_METRICS = tuple(k for k, m in METRICS.items() if m.family != "count")


DERIVED_METRICS = ("dps_ratio_lo", "dps_ratio", "ehp_ratio", "gear_kit_ratio", "gear_independence")


FAMILY_KEYWORDS = {
    "dps": r"\bdps\b|damage|d[ée]g[âa]t|hit hard|\btape",
    "ehp": r"\behp\b|\bhp\b|hit point|\bpv\b|survi|skull|cr[âa]ne|\btank|sturdy|solide",
    "gear": r"\bgear|\bkit\b|[ée]quipement|\bitem",
    "robust": r"\brwp\b|robust|\baudit|assumption|hypoth",
    "gain": r"\bgain|\bshare\b|\bpart\b|level-d|niveau d\b",
    "count": r"\bproposal|\bproposition|\bbuild|\boption|\bchoix",
}


_FAMILY_RE = {k: re.compile(v, re.I) for k, v in FAMILY_KEYWORDS.items()}


def _count_proposals(run_dir: Path) -> int:
    pdir = run_dir / "proposals"
    if not pdir.is_dir():
        return 0
    return len([p for p in pdir.glob("*.json") if ID_PROPOSAL.match(p.stem)])


def engine_values(run_dir, proposal_id: str) -> dict:
    """The metric table of 5.3 for one proposal, from the run folder (never from the agent): ``{metric: float | None}``."""
    run_dir = Path(run_dir)
    p = _read_json(run_dir / "proposals" / f"{proposal_id}.json")
    r = _read_json(run_dir / "run.json")
    return _values_of(p, r, _count_proposals(run_dir))


def _values_of(p: dict, r: dict, n_delivered) -> dict:
    out = {}
    for name, spec in METRICS.items():
        try:
            out[name] = spec.getter(p, r, n_delivered)
        except (TypeError, ValueError, KeyError, IndexError):
            out[name] = None
    return out


def _display(metric: str, value) -> str:
    d = METRICS[metric].decimals
    q = Decimal(1).scaleb(-d)
    return str(Decimal(repr(float(value))).quantize(q, ROUND_HALF_EVEN))

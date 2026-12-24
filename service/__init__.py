"""Service facade of the DDO build engine (app milestone M1, option A: private tool, no server, no LLM).

Public API (stdlib only, outside ``ddoengine/``; the engine is not modified):

* :func:`report` -- ``report(build_or_bytes, *, scenario, engine, role) -> dict`` with a versioned JSON schema
  (``service/report.schema.json``, :data:`SCHEMA_VERSION`). Every number is an object
  ``{value, [lo, hi], evidence, absolute_reliable=false, unit}``; no percentile, no percentage, no absolute DPS.
* :func:`compare` -- ``compare(a, b, ...) -> dict``: direction and rank of the delta per source, never a ratio
  (``service/compare.schema.json``).
* :func:`load_build` -- ``.DDOBuild`` bytes -> ``Build`` with a reduced size cap and DTD/entity rejection.
* :func:`validate` -- stdlib JSON-schema subset validator used by the contract tests.

* :func:`questionnaire` -- ``questionnaire(answers)``: walk the decision tree (``data/app/questionnaire.json``) to an ``AgentIntent`` and rank
  the published builds adapted to the account (M4a; no engine, no LLM, no score). See ``service/questions.py``.

CLI: ``python3 -m service report <file.DDOBuild> [--json | --html out.html]``, ``python3 -m service compare <a> <b>``,
``python3 -m service questionnaire [--answers file.json]``,
``python3 -m service sheet <file.DDOBuild> [--json]`` (character sheet), ``python3 -m service levels <file.DDOBuild> [--json]`` (score by level; ``service/charsheet.py``),
``python3 -m service upgrades <file.DDOBuild> [--top 3] [--role R] [--json]`` (the few gear changes that help most, from the gear the build wears; ``service/upgrades.py``).
Product message: a comparator with labelled confidence, never an absolute DPS (src#maint-app-decisions D2).
"""
from __future__ import annotations

SCHEMA_VERSION = "1.4"      # 1.4: as-played headline (P_played in scenarios, dps_played, ledger, confidence on upper bounds with headline_level / upper_unsourced_share / interval_flag), see the ledger notes of the maintainers; 1.3: English messages with *_key fields (API-14), rules block (API-15), freshness stamp (API-16); 1.2: leveling_reaper bands carry reach_lo / reach_hi (interval over the damage anchor); 1.1: leveling_reaper block
SERVICE_VERSION = "1"

from .errors import ServiceError                      # noqa: E402,F401
from .schema import validate, load_schema             # noqa: E402,F401
from .importer import load_build                      # noqa: E402,F401
from .report import report, compare, ROLES            # noqa: E402,F401


# ``questionnaire`` and ``topgear`` (and their modules) load on first use, PEP 562: ``import service`` must work in a tree
# without ``ddoagent/`` or the questionnaire data (the public export), and ``from service import topgear`` keeps working.
_LAZY = {"questionnaire": ("questions", "questionnaire"), "topgear": ("topgear_report", "topgear"),
         "questions": ("questions", None), "topgear_report": ("topgear_report", None)}


def __getattr__(name: str):
    spec = _LAZY.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib
    mod = importlib.import_module(f"{__name__}.{spec[0]}")
    value = mod if spec[1] is None else getattr(mod, spec[1])
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_LAZY))

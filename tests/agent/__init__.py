"""Agent tests. Round 6: the round-4 run folders that many tests read (``data/generated/m4-r4*``) carry the ``versions_key`` of the engine that made
them. The engine code has changed since (leveling modules enter ``versions_key``), so a fresh key rejects them as "produced by another engine
version". The tests are about the agent, not about the engine version, so, unless ``DDO_TEST_NO_PIN=1``, the two agent-side lookups
(``tools._versions_key`` and ``gate._versions_key``) are pinned to the key the reference run folder carries. Only those two functions change; the
engine's own ``objectives.versions_key`` is untouched, and a test that patches either function itself still wins."""
import json
import os
from pathlib import Path

_REF = Path(__file__).resolve().parent.parent.parent / "data" / "generated" / "m4-r4" / "melee-twf-s1-032a511b" / "run.json"


def _pin() -> None:
    if os.environ.get("DDO_TEST_NO_PIN"):
        return
    try:
        key = json.loads(_REF.read_text(encoding="utf-8")).get("versions_key")
    except (OSError, ValueError):
        return
    if not key:
        return
    from ddoagent import gate, tools
    if tools._versions_key() == key:
        return
    tools._versions_key = lambda: key
    gate._versions_key = lambda: key


_pin()

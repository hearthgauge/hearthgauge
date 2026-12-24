"""How much one file may make the engine work: the effects its gear sets carry (embedded items are read from the file itself)."""
from __future__ import annotations

from ..errors import ServiceError

#: [M] the heaviest item of the game data holds 47 effects and 10 sockets, the heaviest gear set of the real files 91 effects,
#: 2026-12-24; a crafted file with 300 per item cost 16 s of worker time
MAX_ITEM_EFFECTS = 100
MAX_ITEM_SOCKETS = 30
MAX_SET_EFFECTS = 600


def check_gear_weight(raw: bytes) -> None:
    """Refuse (``input_rejected``) a file whose items or gear sets carry far more effects than the game has."""
    from ddoengine import cache
    try:
        root = cache.parse_xml_bytes(raw)
    except Exception:  # noqa: BLE001 - the importer reports a malformed file with its own words
        return
    for gear_set in root.iter("EquippedGear"):
        total = 0
        for slot in gear_set:
            effects = sum(1 for e in slot.iter() if e.tag in ("Buff", "Effect"))
            total += effects
            if effects > MAX_ITEM_EFFECTS or len(slot.findall("ItemAugment")) > MAX_ITEM_SOCKETS or total > MAX_SET_EFFECTS:
                raise ServiceError("input_rejected", "This file gives its items far more effects than any item in the game has.",
                                   "Save the character again from DDO Builder and use that file.")

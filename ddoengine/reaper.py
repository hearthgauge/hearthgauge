"""Reaper tables, U81.4 (current) and pre-U81.4 (old era), per skull 1 to 10.

Current tables: ddowiki Reaper_difficulty, Wayback copy of 05/11/2026 (page edited 07/10/2026, U81.4), file
src#wiki-Reaper_difficulty. The page TABLE is authoritative; the formula text on that page (5/(4s-8) for R7-R10)
is a leftover of the old era and contradicts the new table (25/20/15/10 %), see ``OLD_PHYSICAL_PCT`` below.

Old era (pre-U81.4): the same wiki page in its Wayback copies of 2024-01-01 and 2026-03-01 (identical tables, before
the 07/10/2026 edit) lists one physical column (R7-R10: 25.0, 20.8, 17.9, 15.6 %) and a "Spells" column (23.0, 18.8,
14.9, 10.6 %), and no raid column. The same numbers are in johngalt316/ddo-builds ``src/engine/dps/difficulty.ts``
(MIT). Evidence level E for both (the page's own table), M for their use as a conversion factor.

Each table is a dict {skull: value} AND a callable (``DMG_QUEST(7) == DMG_QUEST[7]``), which keeps the contract
signature (``CONC_BYPASS(s)``). Skull 0 (Reaper off) is 1.0 for multipliers and 0 for bypasses in the functions
``dmg_dealt``, ``dmg_taken``, etc.
"""
from __future__ import annotations

SKULLS = tuple(range(1, 11))


class Table(dict):
    """Dict {skull: value} that can also be called: ``table(s)`` equals ``table[s]``."""

    def __call__(self, s):
        return self[check_skull(s, allow_zero=False)]


def check_skull(s, allow_zero: bool = True) -> int:
    """Validate an integer skull (0 = Reaper off if allow_zero, else 1..10) and return it as int."""
    if isinstance(s, bool):
        raise ValueError(f"invalid skull: {s!r} (a bool is not a skull)")
    try:
        v = int(s)
    except (TypeError, ValueError, OverflowError):      # int(inf) raises OverflowError
        raise ValueError(f"invalid skull: {s!r}") from None
    if v != s or v > 10 or v < (0 if allow_zero else 1):
        raise ValueError(f"skull outside {0 if allow_zero else 1}..10: {s!r}")
    return v


# Table published by the wiki (copy of 05/11/2026), in percent, used by tests and sources.
# columns: damage dealt quests %, raids %, damage taken, in-combat self heal %, healing given %, CC %, death timer s
WIKI_TABLE = {
    1: (76.9, 77, 1.2, 40, 100, 44, 6),
    2: (66.7, 68, 1.5, 36, 96, 40, 12),
    3: (55.6, 60, 2.0, 32, 92, 36, 18),
    4: (45.5, 55, 2.7, 28, 88, 32, 24),
    5: (37.0, 50, 3.6, 24, 84, 28, 30),
    6: (30.3, 45, 4.7, 20, 80, 24, 36),
    7: (25.0, 41, 6.0, 16, 76, 20, 42),
    8: (20.0, 36, 7.5, 12, 72, 16, 48),
    9: (15.0, 30, 9.2, 8, 68, 12, 54),
    10: (10.0, 23, 11.1, 4, 64, 8, 60),
}

# Old era (pre-U81.4) damage dealt, percent, from the 2026-03-01 Wayback copy of the same page. R1-R6 are the same for
# physical and spells and equal the current quest column. No raid column existed.
OLD_PHYSICAL_PCT = {1: 76.9, 2: 66.7, 3: 55.6, 4: 45.5, 5: 37.0, 6: 30.3, 7: 25.0, 8: 20.8, 9: 17.9, 10: 15.6}
OLD_SPELL_PCT = {1: 76.9, 2: 66.7, 3: 55.6, 4: 45.5, 5: 37.0, 6: 30.3, 7: 23.0, 8: 18.8, 9: 14.9, 10: 10.6}


def _quest_dmg(s: int) -> float:
    """Damage dealt in quests: 20/(s^2+s+24) for R1-R6, (12-s)/20 for R7-R10 (equals the table)."""
    return 20 / (s * s + s + 24) if s <= 6 else (12 - s) / 20


# [M] wiki Reaper_difficulty, copy 05/11/2026: R1-R6 formula checked against the table to 0.05 pt;
# R7-R10 = 25/20/15/10 % read from the table (closed form (12-s)/20, src#maint-synthese 2.2 no. 2).
DMG_QUEST = Table({s: _quest_dmg(s) for s in SKULLS})
# [M] wiki Reaper_difficulty, "raid" column of the table (no published formula), copy 05/11/2026.
DMG_RAID = Table({s: WIKI_TABLE[s][1] / 100 for s in SKULLS})
# [M] wiki: damage taken = (s^2 + 11) / 10 (all damage: monsters, traps, environment).
TAKEN = Table({s: (s * s + 11) / 10 for s in SKULLS})
# [M] wiki: in-combat self healing = (11 - s) / 25.
SELF_HEAL_COMBAT = Table({s: (11 - s) / 25 for s in SKULLS})
# [M] wiki: healing given to others and out-of-combat self healing = (26 - s) / 25.
HEAL_OTHER = Table({s: (26 - s) / 25 for s in SKULLS})
# [M] wiki: CC duration multiplier = (12 - s) / 25, never reduced below CC_FLOOR_S.
CC = Table({s: (12 - s) / 25 for s in SKULLS})
CC_FLOOR_S = 6.0
# [M] wiki: death timer = 6 s per skull.
DEATH_TIMER = Table({s: 6 * s for s in SKULLS})
# [M] wiki (primary source dead): Concealment bypass = 5 + 5 s points, cap 30;
# Incorporeality bypass = 5 s points, cap 35. Values are percentage POINTS.
CONC_BYPASS = Table({s: min(30, 5 + 5 * s) for s in SKULLS})
INC_BYPASS = Table({s: min(35, 5 * s) for s in SKULLS})

# [E] old-era damage dealt (pre-U81.4), see the module docstring.
KINDS = ("physical", "spell")
OLD_PHYSICAL = Table({s: OLD_PHYSICAL_PCT[s] / 100 for s in SKULLS})
OLD_SPELL = Table({s: OLD_SPELL_PCT[s] / 100 for s in SKULLS})


def dmg_dealt(s, content: str = "quests") -> float:
    """Multiplier on damage dealt by the player at skull s (0 = Reaper off = 1.0)."""
    s = check_skull(s)
    if content not in ("quests", "raids"):
        raise ValueError(f"unknown content: {content!r} (quests|raids)")
    if s == 0:
        return 1.0
    return (DMG_RAID if content == "raids" else DMG_QUEST)[s]


def dmg_taken(s) -> float:
    """Multiplier on damage taken by the player at skull s (0 = 1.0)."""
    s = check_skull(s)
    return 1.0 if s == 0 else TAKEN[s]


def self_heal_combat(s) -> float:
    """In-combat self-healing multiplier at skull s (0 = 1.0)."""
    s = check_skull(s)
    return 1.0 if s == 0 else SELF_HEAL_COMBAT[s]


def heal_other(s) -> float:
    """Healing-given / out-of-combat self-healing multiplier at skull s (0 = 1.0)."""
    s = check_skull(s)
    return 1.0 if s == 0 else HEAL_OTHER[s]


def cc_duration(base_s: float, s) -> float:
    """Duration of a CC suffered: base x (12-s)/25, never below 6 s; a base already < 6 s is not lengthened."""
    s = check_skull(s)
    if s == 0:
        return float(base_s)
    return max(base_s * CC[s], min(float(base_s), CC_FLOOR_S))


def conc_bypass(s) -> float:
    """Percentage points of Concealment ignored by monsters at skull s (0 if Reaper is off)."""
    s = check_skull(s)
    return 0.0 if s == 0 else float(CONC_BYPASS[s])


def inc_bypass(s) -> float:
    """Percentage points of Incorporeality ignored by monsters at skull s (0 if Reaper is off)."""
    s = check_skull(s)
    return 0.0 if s == 0 else float(INC_BYPASS[s])


def death_timer(s) -> float:
    """Death timer in seconds at skull s: 6 s per skull (0 = Reaper off, no extra timer)."""
    s = check_skull(s)
    return 0.0 if s == 0 else float(DEATH_TIMER[s])


def tables() -> dict:
    """Every Reaper table by name, as plain dicts {skull: value}: the single source other modules compare against
    (WP-Ia ``test_reaper_single_source``: a copy of one of these tables elsewhere in ddoengine must equal this)."""
    return {"dmg_quest": dict(DMG_QUEST), "dmg_raid": dict(DMG_RAID), "taken": dict(TAKEN), "self_heal_combat": dict(SELF_HEAL_COMBAT),
            "heal_other": dict(HEAL_OTHER), "cc": dict(CC), "death_timer": dict(DEATH_TIMER), "conc_bypass": dict(CONC_BYPASS),
            "inc_bypass": dict(INC_BYPASS), "old_physical": dict(OLD_PHYSICAL), "old_spell": dict(OLD_SPELL)}


def pressure(s, content: str = "quests") -> float:
    """Relative pressure: damage taken per kill, proportional to TAKEN(s)/DMG(s) (monster HP unchanged)."""
    return dmg_taken(s) / dmg_dealt(s, content)


# --------------------------------------------------------------------------- old era (pre-U81.4) and conversion
def old_dmg_dealt(s, kind: str = "physical") -> float:
    """Damage-dealt multiplier of the PRE-U81.4 era at skull s (0 = 1.0). ``kind``: "physical" (melee, ranged) or "spell".

    [E] Wayback copies of ddowiki Reaper_difficulty (2024-01-01, 2026-03-01); jg difficulty.ts has the same numbers.
    The old era had no raid column: raids used the quest value.
    """
    s = check_skull(s)
    if kind not in KINDS:
        raise ValueError(f"unknown kind: {kind!r} ({'|'.join(KINDS)})")
    if s == 0:
        return 1.0
    return (OLD_SPELL if kind == "spell" else OLD_PHYSICAL)[s]


def era_ratio(s, kind: str = "physical", content: str = "quests") -> float:
    """Current (U81.4) over old-era damage multiplier at skull s.

    Multiply a DPS posted before 07/10/2026 at skull s by this ratio to estimate what the same character deals today at
    the same skull. Physical, quests: 1.00 up to R7, then 0.96 (R8), 0.84 (R9), 0.64 (R10). Spells: 1.09 (R7), 1.06,
    1.01, 0.94 (R10). Raids: above 1 (the raid column is new in U81.4). Level M: it assumes the rest of the player side is
    unchanged, which U81.4 did not respect (weapons, doublestrike, DR; src#maint-synthese 2.2). Open: the current table
    shows no spell column, so spells are assumed to follow the single current column.
    """
    return dmg_dealt(s, content) / old_dmg_dealt(s, kind)


def to_current_dps(dps: float, s, kind: str = "physical", content: str = "quests") -> float:
    """Convert a pre-U81.4 DPS posted at skull s to the current Reaper rules (``dps * era_ratio``)."""
    return float(dps) * era_ratio(s, kind, content)


def to_unscaled_dps(dps: float, s, era: str = "current", kind: str = "physical", content: str = "quests") -> float:
    """Divide out the Reaper damage multiplier of ``era`` ("current" or "pre-81.4") to get the skull-0 equivalent."""
    if era not in ("current", "pre-81.4"):
        raise ValueError(f"unknown era: {era!r} (current|pre-81.4)")
    mult = dmg_dealt(s, content) if era == "current" else old_dmg_dealt(s, kind)
    return float(dps) / mult

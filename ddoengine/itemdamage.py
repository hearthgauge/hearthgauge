"""Damage of the item and augment effects whose game text gives no figure ("very strong damage over time"), one table for weapon hits and for spells.

``procs`` prices a row on weapon hits, ``spells.eldritch`` on harmful casts, so the two sides never disagree on an amount. A leaf module: it imports nothing
from the engine. Sources read 2026-12-27 (engine loop 151); "wiki" = a search extract of ddowiki.com, which refuses automated reading, so level D unless
players or an official note agree. Scaling, all rows: no Spell Power, no Melee or Ranged Power (the game text states none; players' tests of the acid and of Vile
Grip), and no metamagic (Update 80 notes, ddo.com, 2026-06-17: effects that do not benefit from Spell Power no longer benefit from metamagics). On a spell the
effect takes the critical chance and critical damage of its element (players, threads 27119 post 424889 and 23409 post 324361) [D]. Whether the
effects carried by a weapon take Melee Power is open (thread 16500 post 242554 says so, thread 22521 post 340777 says flat): question ``magma-melee-power``.
"""
from __future__ import annotations

_SMALL_DOT = "the curse is renewed before it ends, so it ticks all the time"

#: effect -> element, dice (n, s, flat) of one trigger, trigger (kind, p, icd_s), level of the amount, note, and: ``open`` = how often it ticks is not measured
#: (the low end of the interval counts none), ``one`` = two sources share one set of stacks, ``spells`` = cast spells trigger it, ``melee`` = melee only.
EFFECTS = {
    "acid": dict(element="Acid", dice=(50, 10, 0.0), trigger=("on_hit", None, 1.0), level="M", open=True, one=True, spells=True,
                 note="10d10 acid per stack, 5 stacks kept up by the attacks, one tick a second: the second is a player's word (a 2016 recording shows a tick on each hit), "
                      "so the low end counts none [D]"),
    "fire burst": dict(element="Fire", dice=(10, 440, 0.0), trigger=("chance", 0.01, None), level="D", spells=True,
                       note="1 % chance of 10d440, no scaling: wiki extract and one player [D]"),
    "electric burst": dict(element="Electric", dice=(10, 440, 0.0), trigger=("chance", 0.01, None), level="D", spells=True,
                           note="1 % chance of 10d440, no scaling: one player, like the fire one [D]"),
    # 10d20 per stack, 5 stacks, 5 s: wiki; 525 at full stacks: threads 27579 post 388447, 278 post 53562. One trigger a second: Update 53 notes, 2022-02-24, each
    # trigger deals the stacks in full (thread 399 post 22653; 500 per cast in thread 12138 post 140407)
    "magma": dict(element="Fire", dice=(50, 20, 0.0), trigger=("on_hit", None, 1.0), level="M", open=True, one=True, spells=True,
                  note="10d20 fire per stack, 5 stacks kept up by the attacks, dealt once a second at most (Update 53 notes); how often it ticks is a reading of those notes, "
                       "so the low end counts none [D]"),
    # wiki Rippling Energy: about 100 per 2 s, 5 stacks; about 500 every 2 s with full stacks seen in game (thread 27119 post 390079, 2026-04-24).
    # The other elements deal the same amount as Dripping with Magma, one player (thread 28163 post 396821)
    **{key: dict(element=el, dice=(50, 20, 0.0), trigger=("on_hit", None, 2.0), level=lv, open=True, one=True, spells=True,
                 note="10d20 per stack, 5 stacks kept up by the attacks, one tick every two seconds: " + why + "; the low end counts none [D]")
       for key, el, lv, why in (("energy", "Force", "M", "a player saw about 500 each time in game"),
                                ("acid burn", "Acid", "D", "one player says it equals Dripping with Magma, timed like Rippling Energy"),
                                ("echo", "Sonic", "D", "one player says it equals Dripping with Magma, timed like Rippling Energy"),
                                ("frostbite", "Cold", "D", "one player says it equals Dripping with Magma, timed like Rippling Energy"),
                                ("lightning lash", "Electric", "D", "one player says it equals Dripping with Magma, timed like Rippling Energy"),
                                ("venom", "Poison", "D", "one player says it equals Dripping with Magma, timed like Rippling Energy"))},
    "vile grip": dict(element="Evil", dice=(10, 44, 0.0), trigger=("chance", 0.01, None), level="D", spells=True, note="1 % chance of 10d44: wiki extract [D]"),
    "legendary vile grip": dict(element="Evil", dice=(10, 440, 0.0), trigger=("chance", 0.01, None), level="D", spells=True,
                                note="1 % chance of 10d440: wiki extract; a player saw about 3,000 on a spell [D]"),
    "steam": dict(element="Untyped", dice=(0, 0, 86.0), trigger=("chance", 0.15, None), level="M", spells=True, note="15 % chance of 70 to 120, 86 on average: game data text [M]"),
    "tempered": dict(element="Acid", dice=(0, 0, 200.0), trigger=("chance", 0.15, None), level="M", spells=True,
                     note="10 to 20 % chance each of 80 to 120 acid and 80 to 120 electric: game data text; priced as one acid hit [M]"),
    "air strike": dict(element="Electric", dice=(0, 0, 2000.0), trigger=("chance", 0.01, None), level="M", spells=True, note="about 1 % chance of about 2,000: game data text [M]"),
    "incineration": dict(element="Fire", dice=(0, 0, 2000.0), trigger=("chance", 0.01, None), level="M", spells=True, note="about 1 % chance of about 2,000: game data text [M]"),
    "radiance": dict(element="Light", dice=(0, 0, 100.0), trigger=("chance", 0.15, None), level="M", spells=True,
                     note="10 to 20 % chance of about 100: game data text; Brazen Brilliance equals it, wiki extract [D]"),
    # ten stacks that fade one by one, 4 s each: 10 + 9 + ... + 1 = 55 ticks of 25 (Legendary Water text) or 1d60 (wiki, "at least"); 30 s between two (wiki, "at least")
    "legendary water": dict(element="Cold", dice=(0, 0, 1375.0), trigger=("chance", 0.075, 30.0), level="D", open=True, one=True, spells=True,
                            note="ten stacks of 20 to 30, one lost every 4 s, at most every 30 s: game data text and wiki extract [D]"),
    "water": dict(element="Cold", dice=(55, 60, 0.0), trigger=("chance", 0.05, 30.0), level="D", open=True, one=True, spells=True,
                  note="ten stacks of 1d60, one lost every 4 s, at most every 30 s: wiki extract, which says at least on both [D]"),
    "shadows": dict(element="Untyped", dice=(6, 6, 6.0), trigger=("on_hit", None, 2.0), level="M", one=True, spells=True,
                    note="6d6+6 every 2 s, game data text; " + _SMALL_DOT + " [D]"),
    "cursespewing 1": dict(element="Untyped", dice=(1, 6, 0.0), trigger=("on_hit", None, 2.0), level="E", one=True, note="1d6 every 2 s after a vorpal hit; " + _SMALL_DOT + " [D]"),
    "cursespewing 2": dict(element="Untyped", dice=(2, 6, 0.0), trigger=("on_hit", None, 2.0), level="E", one=True, note="2d6 every 2 s after a vorpal hit; " + _SMALL_DOT + " [D]"),
    "cursespewing 6": dict(element="Untyped", dice=(6, 6, 6.0), trigger=("on_hit", None, 2.0), level="E", one=True, note="6d6+6 every 2 s after a vorpal hit; " + _SMALL_DOT + " [D]"),
    "glass": dict(element="Bleeding", dice=(75, 10, 0.0), trigger=("on_hit", None, 2.0), level="E", one=True,
                  note="5d10 per stack every 2 s, 15 stacks: game data text; the stacks are taken as full, on a target that can bleed [D]"),
    "shockwave": dict(element="Bludgeon", dice=(20, 3, 60.0), trigger=("on_vorpal", None, None), level="D", note="20d3+60 on a vorpal hit: wiki extract [D]"),
    "great shockwave": dict(element="Bludgeon", dice=(100, 10, 600.0), trigger=("on_vorpal", None, None), level="D", note="100d10+600 on a vorpal hit: wiki extract [D]"),
    "sonic shockwave": dict(element="Sonic", dice=(100, 10, 600.0), trigger=("on_vorpal", None, None), level="D",
                            note="100d10+600 on a vorpal hit, the figure of Legendary Whelming Shockwave; its own text says Sonic [D]"),
    "cloudburst": dict(element="Electric", dice=(0, 0, 175.0), trigger=("on_vorpal", None, None), level="D",
                       note="100 electric and 75 sonic on a vorpal hit: wiki test; priced as one electric hit [D]"),
    "magma surge": dict(element="Fire", dice=(12, 20, 160.0), trigger=("chance", 0.02, None), level="D", note="2 % chance of 3d20+40, four ticks: wiki extract [D]"),
    "sovereign strike": dict(element="Electric", dice=(10, 100, 400.0), trigger=("on_vorpal", None, None), level="D", note="10d100+400 on a vorpal hit, no save counted: wiki extract [D]"),
    "thunderclap": dict(element="Electric", dice=(0, 0, 3200.0), trigger=("on_vorpal", None, None), level="D", melee=True,
                        note="about 1,600 electric and 1,600 sonic on a vorpal hit, no save counted: one player; priced as one electric hit [D]"),
    "winds": dict(element="Slash", dice=(24, 10, 240.0), trigger=("chance", 0.02, None), level="D", note="2 % chance of 8d10+80, three ticks: wiki extract [D]"),
    "legendary winds": dict(element="Slash", dice=(24, 100, 1200.0), trigger=("chance", 0.02, None), level="D", note="2 % chance of 8d100+400, three ticks: wiki extract [D]"),
    "sunburst": dict(element="Light", dice=(0, 0, 255.0), trigger=("chance", 0.02, None), level="C", note="2 % chance of 255 on average, 136,385 samples: wiki test [C]"),
    # the game text describes a damage and no source gives its amount: listed as not counted
    "cacophony": dict(element="Sonic", dice=None, trigger=("chance", 0.02, None), level="D", note="no source gives its damage"),
    "frozen aether": dict(element="Cold", dice=None, trigger=("chance", 0.05, None), level="D", note="no source gives its damage"),
}

#: Buff or augment name -> effect. The Dinosaur Bone, Viktranium (Dolorous, Woeful) and Legendary Green Steel gems carry the item effects of the same words.
NAMES = {
    **dict.fromkeys(("AlchemicalEarthAttunement", "Dolorous Acid (Legendary)", "Meltfang", "Legendary Earth", "Earth III: Earth Attunement"), "acid"),
    **dict.fromkeys(("AlchemicalFireAttunement", "Dolorous Flames (Legendary)", "Flamefang", "Fire III: Fire Attunement"), "fire burst"),
    **dict.fromkeys(("AlchemicalAirAttunement", "Dolorous Sparks (Legendary)", "Sparkfang", "Air III: Air Attunement"), "electric burst"),
    **dict.fromkeys(("AlchemicalWaterAttunement", "Dolorous Chill (Legendary)", "Icefang", "Cold III: Water Attunement"), "water"),
    "Legendary Water": "legendary water",
    **dict.fromkeys(("Dripping with Magma", "Woeful Magma (Legendary)"), "magma"),
    **dict.fromkeys(("Lingering Acidic Burn", "Woeful Acidburn (Legendary)"), "acid burn"),
    **dict.fromkeys(("Rupturing Echo", "Woeful Echoes (Legendary)"), "echo"),
    **dict.fromkeys(("Rippling Energy", "Woeful Energy (Legendary)"), "energy"),
    **dict.fromkeys(("Bitter Frostbite", "Woeful Frostbite (Legendary)"), "frostbite"),
    **dict.fromkeys(("Lightning Lash", "Woeful Lightning (Legendary)"), "lightning lash"),
    **dict.fromkeys(("Grip of Venom", "Woeful Venom (Legendary)"), "venom"),
    "Vile Grip of the Hidden": "vile grip", "Legendary Vile Grip of the Hidden Hand": "legendary vile grip",
    **dict.fromkeys(("Legendary Steam", "Dolorous Dimlight (Legendary)"), "steam"),
    **dict.fromkeys(("Dolorous Shadows (Legendary)", "Shadowfang"), "shadows"),
    "Legendary Tempered": "tempered", "Legendary Air Strike": "air strike", "Legendary Incineration": "incineration",
    **dict.fromkeys(("Legendary Radiance", "Brazen Brilliance"), "radiance"),
    "Cursespewing": "cursespewing 1", "ImprovedCursespewing": "cursespewing 2", "Legendary Cursespewing": "cursespewing 6",
    "Glass Shards": "glass", **dict.fromkeys(("Shockwave", "Whelming Shockwave"), "shockwave"),
    "Legendary Whelming Shockwave": "great shockwave", "Overwhelming Shockwave": "sonic shockwave",
    "Cloudburst": "cloudburst", "MagmaSurge": "magma surge", "Sovereign Lightning Strike": "sovereign strike", "Stormreaver's Thunderclap": "thunderclap",
    "SlicingWinds": "winds", "Legendary Slicing Winds": "legendary winds", "GreaterSunburst": "sunburst", "Cacophony": "cacophony", "Frozen Aether": "frozen aether",
}


def average(effect: dict) -> float:
    """Average damage of one trigger, 0 when no source gives it."""
    n, s, flat = effect["dice"] or (0, 0, 0.0)
    return n * (s + 1) / 2.0 + flat


def on_spell(name: str, item: str | None = None, slot: str | None = None) -> str | None:
    """The effect a harmful spell triggers through ``name`` worn as ``item`` in ``slot``, or None. Dripping with Magma on a weapon needs a weapon hit (wiki, thread
    23816 post 331087), except on the Reflection of the Warblade (Update 71 notes, 2024-12-11)."""
    key = NAMES.get(name)
    if key is None or not EFFECTS[key].get("spells"):
        return None
    if name == "Dripping with Magma" and slot in ("Weapon1", "Weapon2") and "Reflection of the Warblade" not in (item or ""):
        return None
    return key

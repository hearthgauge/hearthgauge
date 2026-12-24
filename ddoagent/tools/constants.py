"""Constants of the agent tools: paths, id patterns, size limits, whitelists, the fixed texts shown to the model and the read-only profile limits.

Depends on nothing but the standard library. ``CACHE_ROOTS`` and ``AGENT_RUNS_ROOT`` are defined here but read through the package
(``core.pkg().CACHE_ROOTS``): tests rebind them on ``ddoagent.tools``, so never read them from this module.
"""
from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent.parent
MODEL = "claude-sonnet-5-5"
BASE_TOOL_NAMES = ("describe_intent_schema", "search_kb", "show_kb_build", "run_generator", "get_proposal", "get_parse",
                   "get_build_detail", "check_answer", "submit_answer")        # round 6: + get_build_detail, check_answer
# Release 0 lot E: the profile of the public remote server (the maintainers' MCP profile contract). No generator, no submission,
# no write outside a disposable directory.
PROFILE_READONLY = "readonly"
READONLY_TOOLS = ("describe_intent_schema", "search_kb", "show_kb_build", "check_build", "check_answer")
EXTENSION_MODULES = ("ddoagent.leveling_tool", "ddoagent.r7_tools")     # round 6 hook: Wave Q3 adds get_leveling_plan in this module (see _load_extensions)
TOOL_NAMES = BASE_TOOL_NAMES
MCP_SERVER_NAME = "ddo"                        # tool names seen by the model: mcp__ddo__<tool>
GENERATED_ROOT = ROOT / "data" / "generated"
AGENT_RUNS_ROOT = GENERATED_ROOT / "m5-agent"  # where cold runs are written (the only generator output root the tools write to)
CACHE_ROOTS = (AGENT_RUNS_ROOT, GENERATED_ROOT / "m4-r4-premium", GENERATED_ROOT / "m4-r4", GENERATED_ROOT / "m4-r4-final",
               GENERATED_ROOT / "m4-r4-extra", GENERATED_ROOT / "m4-r4-caster800")
ANSWERS_ROOT_DEFAULT = ROOT / "data" / "agent"
ID_RUN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*-s[0-9]{1,6}-[0-9a-f]{8}$")
ID_PROPOSAL = re.compile(r"^[0-9]{2}-(?:peak|sturdy|lowgear|balanced|wildcard)$")
ID_KB = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?$")
ENGINE_RE = re.compile(r"^[a-z]+(?:-[a-z]+)*$")
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z '\-]{1,40}$")
MAX_TOOL_RESULT_CHARS = 12000
MAX_UNTRUSTED_CHARS = 1500
MAX_SEARCH_LIMIT = 10
MAX_PARSE_CHARS = 5000
MAX_BUILD_HEADER_LINES = 40
MAX_TOOL_CALLS = 30                            # [D]
MAX_CHECK_ANSWER_CALLS = 4                     # [D] round 6: dry-runs of the gate per request (they never use the repair)
MAX_DETAIL_CHARS = 9000                        # [D] round 6: get_build_detail stays well under MAX_TOOL_RESULT_CHARS
MAX_RUN_GENERATOR_CALLS = 6                    # [D]
MAX_COLD_RUNS_DEFAULT = 1
MAX_COLD_RUNS_HARD = 2
COLD_RUN_TIMEOUT_S = 1500                      # [D]
UNTRUSTED_OPEN = "<<<UNTRUSTED_DATA source={src}>>>"
UNTRUSTED_CLOSE = "<<<END_UNTRUSTED_DATA>>>"

# Optional extras (additions, not in the design): limits that keep the other bounds honest.
MAX_BUILD_HEADER_CHARS = 2500
KB_TIMEOUT_S = 60
SEARCH_WORD_RE = re.compile(r"^[\w'][\w'\-]{0,29}$")          # no leading dash: it would be read as an option by argparse
SEARCH_PHRASE_RE = r"^[\w][\w '\-:]{0,59}$"                   # weapon / tree values
ALLOWED_CONTENT = ("f2p", "vip", "premium")
ALLOWED_PAST_LIVES = ("keep-seed", "none")
ALLOWED_TOMES = ("endgame", "none", "seed")
ALLOWED_ROLES = ("dps", "tank", "healer")
# [D] round 6: leveling presets the agent may set (whitelist of ddoengine.leveling.PRESETS; epic-bridge is left out: the v1 plan stops at level 20), 2026-11-13
ALLOWED_LEVELING = ("comfortable-from-1", "late-bloomer", "tr-train", "hardcore", "report")
NON_HEROIC = ("Epic", "Legendary", "Unknown")

_ENV_WHITELIST = ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "CLAUDE_CONFIG_DIR")
_ENV_REFUSED_PROVIDERS = ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")


# --------------------------------------------------------------------------------------------------------------------------
# Fixed texts
# --------------------------------------------------------------------------------------------------------------------------

ENGINE_SUMMARY = {
    "melee-twf": "two-weapon melee", "melee-swf": "single-weapon melee", "melee-thf": "two-handed melee", "melee-snb": "sword and board melee",
    "handwraps": "monk unarmed (handwraps)", "thrower": "thrown weapons", "bow": "bow archer", "crossbow": "crossbow", "repeater": "repeating crossbow",
    "caster": "damage spells", "caster-cold": "cold damage spells", "dc-caster": "save-DC spells", "ki-caster": "monk ki spells",
    "warlock-eb": "Eldritch Blast warlock", "tank": "tank (survival first)", "healer": "healer (survival and support first)",
}

ENGINE_HINTS = {
    "melee-twf": "two-weapon fighting (TWF): two one-handed weapons, off-hand strikes; players say TWF or dual-wield.",
    "melee-swf": "single-weapon fighting (SWF): one one-handed weapon, free off hand, no shield; players say SWF, one-handed or critzilla.",
    "melee-thf": "two-handed fighting (THF): one two-handed weapon; players say THF, two-hander or great weapon.",
    "melee-snb": "sword and board (SnB): one-handed weapon with a shield, sturdy melee; players say SnB, shield or hits hard but takes a beating.",
    "handwraps": "monk unarmed fighting with handwraps; players say handwraps, unarmed, fists or monk melee.",
    "thrower": "thrown weapons (axes, daggers, shuriken); players say thrower or throwing build.",
    "bow": "archery with a bow; players say archer, bow or ranger archer.",
    "crossbow": "crossbow (non-repeating) ranged damage.",
    "repeater": "repeating crossbow (Artificer style) ranged damage.",
    "caster": "damage spells with a mixed or fire rotation; players say caster, nuker, mage, sorcerer or wizard damage.",
    "caster-cold": "damage spells focused on cold.",
    "dc-caster": "save-DC spells (instant kill, crowd control, debuffs) rather than raw damage; players say DC caster.",
    "ki-caster": "monk spells driven by ki (Ki Bolt, Orchid Blossom).",
    "warlock-eb": "Warlock built around Eldritch Blast; players say warlock, EB or blaster.",
    "tank": "tank: survival and aggro first (EHP, PRR, MRR), damage second; players say tank or can take a beating with a defensive focus.",
    "healer": "healer: survival and support first; players say healer, cleric support or buffer.",
}

FLAG_GLOSSARY = {
    "assumes_endgame_tomes": "The build assumes maxed ability tomes (+8) and the AP tomes; these are Store purchases or Total Favor rewards.",
    "assumes_past_lives": "The build assumes the past lives listed in its requirements are already earned.",
    "needs_dark_gift_shrine": "The build uses a Dark Gift or shrine effect that must be unlocked in game.",
    "review": "The generator flagged this proposal for human review (a check was borderline); it is deliverable but not unconditionally trusted.",
    "below_seed_at_tier1": "On the sheet-only model this proposal scores below the published build it started from.",
    "below_seed_at_tier2": "After the full evaluation this proposal scores below the published build it started from.",
    "below_anchor_median": "The proposal falls below the median of the published reference builds of its engine.",
    "dominated_by_published": "A published build is at least as good on every objective.",
    "d_share_gt_50": "More than half of the gain over the seed rests on level-D (default, unverified) assumptions.",
    "fragile_to_assumptions": "The ranking against published builds changes when the model's default assumptions change.",
    "engine_unsupported": "Too few published builds exist for this engine: the DPS ratio has no published reference and is model-only.",
    "engine_dispersion": "Published builds of this engine vary a lot in DPS, so the reference median is a loose yardstick.",
    "caster_rotation_D": "The spell rotation is a level-D default, not a verified rotation.",
    "focus_off_rotation": "A focus or setup the build pays for is not used by the modelled rotation.",
    "feat_half_effect": "A feat applies at reduced effect in the model.",
    "iconic_class_override": "The build uses an iconic class in a way the standard access rules do not cover.",
    "stat_outside_kb": "A stat of the build lies outside the range seen in published builds of its engine.",
    "glass_cannon": "Very high damage with low survivability.",
    "above_kb_envelope": "The build exceeds every published build of its engine on some objective (treat as unverified).",
    "cold_start": "The generator found no published seed for this intent and started from a template.",
    "novel": "The proposal differs from every published build in several components.",
    "parse_units": "DPS in the parse is in model units, quote DPS_rel only.",
}

# Fallback metric table (the gate owns the authoritative one, 5.3): metric -> decimals. ``d_share`` is already a percent (22.26 = 22 %).
_METRIC_DECIMALS = {"dps_ratio_lo": 2, "dps_ratio": 2, "dps_sheet": 2, "ehp_ratio": 2, "ehp_value": 0, "skull": 0, "gear_kit_ratio": 2,
                    "gear_independence": 2, "rwp": 2, "d_share": 0, "n_delivered": 0, "n_requested": 0}


# --------------------------------------------------------------------------------------------------------------------------
# Read-only profile (Release 0 lot E): the tools of the public remote server. Contract: the maintainers' MCP profile (not in this tree).
# The tools read the static KB export (``ddoagent.kb_readonly``, never ddobh.py or data/builds) and judge a pasted build with ``service.report``.
# Every fact carries ``source``, ``date``, ``confiance`` and ``cite_as``; names, authors and quotes of third parties stay wrapped by ``untrusted()``.
# --------------------------------------------------------------------------------------------------------------------------

MAX_CHECK_BUILD_CHARS = 200000
MAX_RO_SEARCH_LIMIT = 20
MAX_RO_ISSUES = 25
MAX_RO_SEARCH_WORDS = 8
RO_ID_PATTERN = r"^[0-9a-f]{8}$"
LEVEL_WORDS = {"E": "Simulated", "S": "Simulated from an in-game sheet", "A": "Claimed by the author"}
LINK_MESSAGE = "This service reads a .DDOBuild file exported from DDO Builder, not a link."
LINK_FIX = "open the build in DDO Builder, choose File, then Save, and pass the text of the saved .DDOBuild file as build_text."
_LINK_START = re.compile(r"^(?:https?://|www\.)", re.I)
_BARE_ADDRESS = re.compile(r"^(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?$", re.I)
_SAFE_URL = re.compile(r"^https://[^\s<>\"'\\]{1,300}$")
_SEVERITY_ORDER = {"error": 0, "warn": 1, "info": 2}
_READERS: dict = {}

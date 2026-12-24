"""The delivery gate of the build agent (M5, ``ddoagent/AGENT-DESIGN.md`` section 5).

A pure function of an answer JSON and the generator's run folders: the agent can only *reference* proposals the generator wrote
(``run_id``, ``proposal_id``); the gate reloads every referenced build from the run folder and re-checks it with the engine
(``legal.check`` strict, ``ddodata.py check``, re-evaluation), then checks the shape of the answer (3 to 5 proposals, one intent),
that every numeral of the prose is traceable to the engine output, that every placeholder resolves, that citations were returned by a
tool, that no secret leaks, and renders the Markdown deterministically.  Same input, same verdict.

Public API (design 5.1): ``check_answer``, ``audit_answer_dir``, ``render_markdown``, ``extract_numbers``, ``engine_values``,
``METRICS``, ``FLAG_LABELS``, ``GATE_VERSION``; additive: ``write_answer`` (writes the answer folder files), ``selftest``,
``STRINGS``, ``DISCLOSURE_FLAGS``, ``EXTRA_CACHE_ROOTS`` (tests only).

CLI: ``python -m ddoagent.gate <answer-dir> [--shallow] [--tier2]`` and ``python -m ddoagent.gate --selftest``.

Package map (a submodule only imports the ones listed before it; read top to bottom):

  base      ROOT, id patterns, GateMessage / GateResult, ANSWER_SCHEMA + ``_validate``, ``_read_json``, ``_gate_pkg``, text helpers
  metrics   MetricSpec / METRICS, ``engine_values`` (the numbers of a proposal), ``_display``
  labels    FLAG_LABELS (EN, FR), DISCLOSURE_FLAGS, LIMITATION_LABELS, ROLE_LABELS, STRINGS (pure data)
  numbers   ``extract_numbers``, ``_classify`` / ``_check_text`` (traceable figures), ``build_structure``, ``_render_text`` (placeholders)
  runs      cache roots, ``locate_run``, ``_Loaded``, intent mapping, ``_verify`` (deep re-check), ``_Env`` / ``_env_of``
  checks    leak, markup, URL and language checks, ``_request_consistency``
  prose     free-prose game names (G16): ``name_index``, ``extract_mentions``, ``_prose_name_errors``
  claims    superlatives (``_claim_errors``), pick comparisons (G17), leveling statements (G18)
  core      ``_check_core`` -> ``_check_proposals`` / ``_check_refused``, ``_load_proposals``, ``_check_count``
  render    ``_base_record`` / ``_build_record``, ``render_markdown``, KB origin
  entry     ``check_answer``, ``write_answer``, ``audit_answer_dir``
  cli       ``selftest``, ``main`` (``python -m ddoagent.gate``, see ``__main__.py``)

Patch points: tests assign ``gate._versions_key`` and patch ``gate.cache_roots``; the submodules call both through ``_gate_pkg()`` so the
assignment on this package is what they see.  Mutable state lives in exactly one submodule: ``EXTRA_CACHE_ROOTS`` (base, mutated in place),
``_VERIFY_CACHE`` and nothing else in ``runs``, ``_STRUCT_MEMO`` (numbers), ``_NAME_INDEX`` / ``_NAME_SOURCES`` (prose),
``_PROMPT_SHINGLES`` (checks).
"""
# ruff: noqa: F401  (every name below is a re-export: old import paths, private names included, keep working)
from __future__ import annotations

from .base import (
    ANSWER_SCHEMA, EXPLANATION_MAX_CHARS, EXTRA_CACHE_ROOTS, GATE_VERSION, GateMessage, GateResult, ID_KB, ID_PROPOSAL, ID_RUN, INTENT_NUMBERS, ROOT,
    TOL_YEARS, _FALLBACK_CACHE_ROOTS, _GENERATED, _PROPOSAL_SCHEMA, _excerpt, _gate_pkg, _msg, _read_json, _sentences, _validate, _words,
)
from .metrics import (
    DERIVED_METRICS, FAMILY_KEYWORDS, METRICS, MetricSpec, TABLE_METRICS, engine_values, _FAMILY_RE, _count_proposals, _dig, _display, _num, _pct,
    _values_of,
)
from .labels import (
    ALWAYS_LIMITS, DISCLOSURE_FLAGS, FLAG_LABELS, FLAG_LABELS_FR, LIMITATION_LABELS, ROLE_LABELS, STRINGS,
)
from .numbers import (
    NumberHit, PRECISION_GUARD, TOL_YEARS_DEC, build_structure, extract_numbers, structure_ints, _BLANK_PATTERNS, _BOUNDARY, _Cand, _HEADER_PREFIX,
    _LABEL_AFTER, _LABEL_BEFORE, _NUM_RE, _NUM_WORD_RE, _NumCtx, _PCT_WORD, _PH_ANY, _PH_RE, _STRUCT_MEMO, _blank, _cands_of, _check_text, _classify,
    _derived_cands, _fmt_dec, _mismatch, _render_text, _rounds_to, _runs_of, _structural_ints, _word_number_errors,
)
from .runs import (
    cache_roots, locate_run, _AGENT_INTENT_KEYS, _Env, _Loaded, _VERIFY_CACHE, _ddodata_errors, _dec_set, _env_of, _intent_diff, _intent_of_declared,
    _norm_kb, _read_tools_log, _rel, _rel_diff, _resolve_root_hint, _sha256, _shallow_verify, _tools, _verify, _verify_messages, _versions_key,
)
from .checks import (
    _EN_WORDS, _FR_WORDS, _HTML_RE, _LEAK_PATTERNS, _NEWBIE_RE, _PROMPT_SHINGLES, _SHINGLE, _TIER_WORDS, _URL_OK, _URL_RE, _language_of, _leak_errors,
    _prompt_shingles, _prose_errors, _request_consistency, _strings_of, _system_prompt_prefix,
)
from .prose import (
    PROSE_FIELDS, extract_mentions, kinds_only_content, name_index, register_name_source, _BuildNames, _CAP, _CAPRUN, _COMPARE_WORD, _GAME_TERMS,
    _INVENT_AFTER, _INVENT_BEFORE, _KIND_LABEL, _LEAD_ART, _LEAD_STOP, _MARKER, _MAX_NGRAM, _Mention, _NAME_INDEX, _NAME_SOURCES, _NOT_EVAL_RE, _ORD,
    _ORD_RE, _OTHER_PICK_RE, _PAST_RE, _SENT_SPLIT, _SWAP_RE, _TOK_RE, _allowed_union, _build_names, _class_bases, _examples, _invented_candidates,
    _is_cased, _ngrams, _other_refs, _prose_name_errors, _split_sentences, _tnorm, _tokens,
)
from .claims import (
    LEVEL_REF, TIE_EPS, _ABOVE_MED, _AUDIENCE, _COMFORT_RE, _DEAD_RE, _DIFF_RE, _DPS_FAM, _EHP_FAM, _HARD_DIFF_RE, _HIGH_RE, _LEVELING_REQ, _LOW_RE,
    _NEG_BEFORE_COMFORT, _NEG_RE, _NO_MONSTER, _ONLINE_RE, _PRESET_TOKEN, _SCOPE, _SUP_DPS, _SUP_EHP, _SWITCH_RE, _TRUST, _absolute_comfort,
    _claim_errors, _comparison_errors, _direction_holds, _leveling_errors, _leveling_sentence_errors, _lv_facts, _mentions_name, _metric_pair,
    _ref_levels,
)
from .core import (
    _check_core, _check_count, _check_proposals, _check_refused, _load_proposals,
)
from .render import (
    render_markdown, _EMOJI_RE, _base_record, _build_record, _flag_label, _kb_origin, _no_emoji,
)
from .entry import (
    audit_answer_dir, check_answer, write_answer,
)
from .cli import (
    main, selftest, _answer_for, _fixture_run,
)

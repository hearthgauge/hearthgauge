"""Read-only tools of the build agent (M5, owner: tools). Contract: ``ddoagent/AGENT-DESIGN.md`` sections 2, 3 and 4.5.

Nine base tools (``TOOL_NAMES``, extensions such as ``get_leveling_plan`` slot in before ``submit_answer``): describe_intent_schema, search_kb,
show_kb_build, run_generator, get_proposal, get_parse, get_build_detail, check_answer, submit_answer. No tool accepts a path, a URL, a shell string
or a file name: only ids validated by the patterns in ``constants``, enums and short whitelisted names. Every string that comes from outside the
engine code is wrapped by ``untrusted()``. Numbers come from the engine files. Stdlib only; ``ddoengine`` and ``ddobh.py`` are loaded lazily.

Package map (import order, each submodule depends only on the ones above it)::

    constants.py     ROOT, id patterns, limits, whitelists, fixed texts (ENGINE_HINTS, FLAG_GLOSSARY), read-only profile limits
    core.py          ToolError and envelopes (_ok/_err/_fix), untrusted(), validate_schema, ToolContext, ToolSpec, preflight_env, pkg()
    intent.py        lazy engine access (_memo), AgentIntent, parse_agent_intent, default_budget, _versions_key
    runs.py          find_run / run_root_of, _in_session, engine_values, format_value, _summary, _fit (result size cap)
    kb_tools.py      describe_intent_schema, search_kb, show_kb_build (+ the ddobh bridge _run_kb, _kb_origin)
    run_tools.py     run_generator (cache or cold run), get_proposal, get_parse, get_build_detail
    answer_tools.py  check_answer (dry run), submit_answer (gate, one repair, answer folder)
    schemas.py       input schemas (_INTENT_PROPS, _ANSWER_SCHEMA) and _spec()
    readonly.py      read-only profile handlers (KB export reader, check_build, cache.build guard)
    registry.py      _load_extensions, TOOLS, READONLY_SPECS, tool_definitions, call_tool

Entry points: ``call_tool``, ``tool_definitions``, ``parse_agent_intent``, ``find_run``, ``preflight_env``, ``untrusted``, ``ToolContext``.

Patchable names: tests and callers rebind ``CACHE_ROOTS``, ``AGENT_RUNS_ROOT``, ``EXTENSION_MODULES``, ``_versions_key`` and ``_gate_module`` on this
package (``tools.CACHE_ROOTS = ...``, ``mock.patch.object(tools, "_gate_module", ...)``). The submodules therefore read those five names through
``core.pkg()`` at call time, never through a ``from`` import. Single-instance state: ``intent._MEMO``, ``readonly._READERS``, ``registry.TOOLS``.
"""
# ruff: noqa: F401
from .constants import (ALLOWED_CONTENT, ALLOWED_LEVELING, ALLOWED_PAST_LIVES, ALLOWED_ROLES, ALLOWED_TOMES, AGENT_RUNS_ROOT, ANSWERS_ROOT_DEFAULT,
                        BASE_TOOL_NAMES, CACHE_ROOTS, COLD_RUN_TIMEOUT_S, ENGINE_HINTS, ENGINE_RE, ENGINE_SUMMARY, EXTENSION_MODULES,
                        FLAG_GLOSSARY, GENERATED_ROOT, ID_KB, ID_PROPOSAL, ID_RUN, KB_TIMEOUT_S, LEVEL_WORDS, LINK_FIX, LINK_MESSAGE,
                        MAX_BUILD_HEADER_CHARS, MAX_BUILD_HEADER_LINES, MAX_CHECK_ANSWER_CALLS, MAX_CHECK_BUILD_CHARS, MAX_COLD_RUNS_DEFAULT,
                        MAX_COLD_RUNS_HARD, MAX_DETAIL_CHARS, MAX_PARSE_CHARS, MAX_RO_ISSUES, MAX_RO_SEARCH_LIMIT, MAX_RO_SEARCH_WORDS,
                        MAX_RUN_GENERATOR_CALLS, MAX_SEARCH_LIMIT, MAX_TOOL_CALLS, MAX_TOOL_RESULT_CHARS, MAX_UNTRUSTED_CHARS, MCP_SERVER_NAME,
                        MODEL, NAME_RE, NON_HEROIC, PROFILE_READONLY, READONLY_TOOLS, RO_ID_PATTERN, ROOT, SEARCH_PHRASE_RE, SEARCH_WORD_RE,
                        UNTRUSTED_CLOSE, UNTRUSTED_OPEN, _BARE_ADDRESS, _ENV_REFUSED_PROVIDERS, _ENV_WHITELIST, _LINK_START, _METRIC_DECIMALS,
                        _SAFE_URL, _SEVERITY_ORDER)
from .core import (ToolContext, ToolError, ToolSpec, _clean_chars, _compact, _err, _fix, _inside, _msg_dict, _ok, _plain, _read_json, _SRC_RE,
                   _type_ok, _utc_now, _write_atomic, child_env, pkg, preflight_env, untrusted, validate_schema)
from .intent import (AgentIntent, _INTENT_KEYS, _MEMO, _damage, _generate, _legal, _memo, _names, _objectives, _role_of_engine, _versions_key,
                     default_budget, engines, known_classes, known_races, parse_agent_intent)
from .runs import (_build_text, _dig, _drop_key, _fallback_engine_values, _fit, _gate_module, _header_fields, _in_session, _intent_cmp,
                   _load_proposal, _num, _real_gate, _reusable, _shorten_why, _summary, _values_block, engine_values, find_run, format_value,
                   proposal_ids, run_root_of)
from .kb_tools import (_NUM_RE, _kb_origin, _kb_pool, _kb_row, _numerals, _parse_kb_json, _role_label, _run_kb, _t_describe_intent_schema,
                       _t_search_kb, _t_show_kb_build)
from .run_tools import (_MM_RE, _NAME_OK, _drop_aug, _generator_argv, _items_known, _label, _reasons, _rotation_rows, _run_data,
                        _t_get_build_detail, _t_get_parse, _t_get_proposal, _t_run_generator, _tree_rows, _trim_picks, _trim_pl,
                        default_generator)
from .answer_tools import (_append_gate_log, _check_on_invalid, _check_result, _copy_builds, _log_dry_run, _request_info, _safe_versions_key,
                           _submit_failure, _submit_on_invalid, _t_check_answer, _t_submit_answer)
from .schemas import (EXPLANATION_MAX_CHARS, _ANSWER_SCHEMA, _INTENT_PROPS, _KB_SCHEMA, _NAME_SCHEMA, _PROP_SCHEMA, _RUN_SCHEMA, _spec)
from .readonly import (_READERS, _cite_as, _guard_cache_rebuild, _inline, _kb_call, _kb_reader, _no_runs, _number, _refuse_link,
                       _ro_check_answer_invalid, _ro_detail, _ro_fact, _ro_meta_fields, _ro_summary, _safe_url, _t_check_build,
                       _t_ro_check_answer, _t_ro_describe, _t_ro_search, _t_ro_show)
from .registry import (READONLY_SPECS, TOOL_NAMES, TOOLS, _EXT, _load_extensions, _log_call, _specs_of, call_tool, tool_definitions)

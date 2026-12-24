#!/usr/bin/env python3
"""Schema check of the GitHub issue forms, labels and chooser config (DATAOPS-8). Stdlib only (no PyYAML needed).

    python3 tools/dataops/check_templates.py [DIR]       DIR holds ISSUE_TEMPLATE/ and labels.yml (default tools/dataops/github)

The forms use a small YAML subset (mappings, lists, quoted or plain scalars, block scalars, inline lists); `parse_yaml` reads exactly
that subset and refuses anything else, so a form that passes here is also plain YAML for GitHub. Checks: every form has name, description
and a body; body items have a known type, unique ids made of letters, digits, '-' and '_', a label (except markdown), options where the type
needs them; every label a form names exists in labels.yml; the chooser keeps blank issues off; the wrong-number form has exactly the field
ids the front end builds its prefilled link from. `prefill_query` builds that link's query string and refuses an unknown field id.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
DEFAULT_DIR = HERE / "github"
TYPES = {"markdown", "input", "textarea", "dropdown", "checkboxes"}
ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
WRONG_NUMBER_FIELDS = ["result_link", "tool_numbers", "ingame_value", "where_seen", "game_update", "build_file", "screenshot", "consent"]
WRONG_NUMBER_REQUIRED = {"result_link", "tool_numbers", "ingame_value", "where_seen", "game_update", "consent"}
FORMS = ("wrong-number.yml", "bug.yml", "data-update.yml", "game-update.yml", "feature.yml")


class YamlError(ValueError):
    pass


# --------------------------------------------------------------------------- the YAML subset
def _scalar(tok: str):
    tok = tok.strip()
    if tok == "":
        return None
    if tok[0] in "\"'":
        q = tok[0]
        if len(tok) < 2 or tok[-1] != q:
            raise YamlError(f"unterminated quote: {tok!r}")
        return tok[1:-1].replace("\\\"", "\"") if q == '"' else tok[1:-1].replace("''", "'")
    if tok[0] == "[":
        if tok[-1] != "]":
            raise YamlError(f"unterminated inline list: {tok!r}")
        inner = tok[1:-1].strip()
        return [] if not inner else [_scalar(x) for x in inner.split(",")]
    if tok in ("true", "false"):
        return tok == "true"
    if tok in ("null", "~"):
        return None
    if re.fullmatch(r"-?\d+", tok):
        return int(tok)
    if tok[0] in "{&*!|>%@`":
        raise YamlError(f"unsupported YAML construct: {tok!r}")
    return tok


def _strip(line: str) -> str:
    return line.rstrip("\n")


def parse_yaml(text: str):
    lines = [(i + 1, _strip(l)) for i, l in enumerate(text.splitlines())]
    lines = [(n, l) for n, l in lines if l.strip() and not l.lstrip().startswith("#")]
    value, pos = _block(lines, 0, 0)
    if pos != len(lines):
        raise YamlError(f"line {lines[pos][0]}: unexpected content")
    return value


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _block(lines, pos, indent):
    if pos >= len(lines):
        return None, pos
    n, line = lines[pos]
    if _indent(line) < indent:
        return None, pos
    if line.lstrip().startswith("- ") or line.strip() == "-":
        return _seq(lines, pos, _indent(line))
    return _map(lines, pos, _indent(line))


def _split_key(body: str, n: int):
    m = re.match(r"^([A-Za-z0-9_\-\.]+):(?:\s+(.*))?$", body)
    if not m:
        raise YamlError(f"line {n}: not a 'key: value' line: {body!r}")
    return m.group(1), (m.group(2) or "")


def _value(lines, pos, indent, rest: str, n: int):
    """Value after a key at `indent` whose inline part is `rest`; returns (value, next position)."""
    if rest.strip() in ("|", ">", "|-", ">-"):
        buf, pos = [], pos + 1
        block_indent = None
        while pos < len(lines) and _indent(lines[pos][1]) > indent:
            if block_indent is None:
                block_indent = _indent(lines[pos][1])
            buf.append(lines[pos][1][block_indent:])
            pos += 1
        folded = rest.strip().startswith(">")
        return (" ".join(buf) if folded else "\n".join(buf)) + ("" if rest.strip().endswith("-") else "\n"), pos
    if rest.strip() == "":
        if pos + 1 < len(lines) and (_indent(lines[pos + 1][1]) > indent or
                                     (_indent(lines[pos + 1][1]) == indent and lines[pos + 1][1].lstrip().startswith("- "))):
            return _block(lines, pos + 1, indent + (0 if _indent(lines[pos + 1][1]) == indent else 1))
        return None, pos + 1
    return _scalar(rest), pos + 1


def _map(lines, pos, indent):
    out = {}
    while pos < len(lines):
        n, line = lines[pos]
        ind = _indent(line)
        if ind < indent:
            break
        if ind > indent:
            raise YamlError(f"line {n}: unexpected indentation")
        if line.lstrip().startswith("- "):
            break
        k, rest = _split_key(line.strip(), n)
        if k in out:
            raise YamlError(f"line {n}: duplicate key {k!r}")
        out[k], pos = _value(lines, pos, indent, rest, n)
    return out, pos


def _seq(lines, pos, indent):
    out = []
    while pos < len(lines):
        n, line = lines[pos]
        ind = _indent(line)
        if ind < indent or not line.lstrip().startswith("-"):
            break
        if ind > indent:
            raise YamlError(f"line {n}: unexpected indentation")
        body = line.strip()[1:].strip() if line.strip() != "-" else ""
        if body == "":
            val, pos = _block(lines, pos + 1, indent + 1)
        elif re.match(r"^[A-Za-z0-9_\-\.]+:(\s|$)", body):
            # a mapping that starts on the dash line: re-indent the first key to the column after "- "
            col = ind + (len(line.lstrip()) - len(line.lstrip()[1:].lstrip()))
            sub = [(n, " " * col + body)]
            j = pos + 1
            while j < len(lines) and _indent(lines[j][1]) >= col and not (_indent(lines[j][1]) == indent and lines[j][1].lstrip().startswith("-")):
                sub.append(lines[j])
                j += 1
            val, p2 = _map(sub, 0, col)
            if p2 != len(sub):
                raise YamlError(f"line {sub[p2][0]}: unexpected content")
            pos = j
        else:
            val, pos = _scalar(body), pos + 1
        out.append(val)
    return out, pos


# --------------------------------------------------------------------------- checks
def _check_body_item(where: str, item, ids: list, p: list) -> None:
    """Check one body element of a form; appends problems to p and its id to ids."""
    t = item.get("type") if isinstance(item, dict) else None
    if t not in TYPES:
        p.append(f"{where}: unknown type {t!r}")
        return
    attrs = item.get("attributes") or {}
    if t == "markdown":
        if not attrs.get("value"):
            p.append(f"{where}: markdown needs attributes.value")
        return
    if not attrs.get("label"):
        p.append(f"{where}: needs attributes.label")
    iid = item.get("id")
    if not iid or not ID_RE.match(str(iid)):
        p.append(f"{where}: needs an id of letters, digits, '-' and '_'")
    elif iid in ids:
        p.append(f"{where}: duplicate id {iid!r}")
    ids.append(iid)
    if t == "dropdown" and not (attrs.get("options") or []):
        p.append(f"{where}: dropdown needs options")
    if t == "checkboxes":
        opts = attrs.get("options") or []
        if not opts or any(not isinstance(o, dict) or not o.get("label") for o in opts):
            p.append(f"{where}: checkboxes need options with a label")


def _check_wrong_number(name: str, doc: dict, p: list) -> None:
    """Extra checks of the wrong-number form: field ids, required fields, title prefix, label."""
    found = [i["id"] for i in doc.get("body", []) if isinstance(i, dict) and i.get("type") != "markdown"]
    if found != WRONG_NUMBER_FIELDS:
        p.append(f"{name}: field ids are {found}, the front end expects {WRONG_NUMBER_FIELDS}")
    req = set()
    for it in doc.get("body", []):
        if not isinstance(it, dict) or it.get("type") == "markdown":
            continue
        if (it.get("validations") or {}).get("required") is True or any(o.get("required") for o in (it.get("attributes") or {}).get("options", []) if isinstance(o, dict)):
            req.add(it["id"])
    if req != WRONG_NUMBER_REQUIRED:
        p.append(f"{name}: required fields are {sorted(req)}, expected {sorted(WRONG_NUMBER_REQUIRED)}")
    if doc.get("title") != "[wrong number] ":
        p.append(f"{name}: title prefix must be '[wrong number] '")
    if "wrong-number" not in (doc.get("labels") or []):
        p.append(f"{name}: must carry the label wrong-number")


def check_form(name: str, doc, labels: set) -> list:
    p = []
    if not isinstance(doc, dict):
        return [f"{name}: not a mapping"]
    for k in ("name", "description", "body"):
        if k not in doc:
            p.append(f"{name}: missing {k}")
    for lab in doc.get("labels") or []:
        if lab not in labels:
            p.append(f"{name}: label {lab!r} is not in labels.yml")
    ids = []
    for i, item in enumerate(doc.get("body") or []):
        _check_body_item(f"{name} body[{i}]", item, ids, p)
    if name == "wrong-number.yml":
        _check_wrong_number(name, doc, p)
    return p


def check_dir(d: Path = DEFAULT_DIR) -> list:
    p = []
    try:
        labels_doc = parse_yaml((d / "labels.yml").read_text(encoding="utf-8"))
    except (OSError, YamlError) as e:
        return [f"labels.yml: {e}"]
    labels = {x["name"] for x in labels_doc}
    for need in ("wrong-number", "bug", "data-refresh", "claims-event", "needs-human", "game-update-check", "good-first-issue", "wontfix-model-limit", "stale-data"):
        if need not in labels:
            p.append(f"labels.yml: missing label {need}")
    for x in labels_doc:
        if not re.fullmatch(r"[0-9a-fA-F]{6}", str(x.get("color", ""))):
            p.append(f"labels.yml: {x.get('name')}: color must be 6 hex digits")
    try:
        cfg = parse_yaml((d / "ISSUE_TEMPLATE" / "config.yml").read_text(encoding="utf-8"))
        if cfg.get("blank_issues_enabled") is not False:
            p.append("config.yml: blank_issues_enabled must be false")
        for c in cfg.get("contact_links") or []:
            if not (c.get("name") and c.get("url") and c.get("about")):
                p.append("config.yml: a contact link needs name, url and about")
    except (OSError, YamlError) as e:
        p.append(f"config.yml: {e}")
    for f in FORMS:
        try:
            p += check_form(f, parse_yaml((d / "ISSUE_TEMPLATE" / f).read_text(encoding="utf-8")), labels)
        except (OSError, YamlError) as e:
            p.append(f"{f}: {e}")
    extra = {x.name for x in (d / "ISSUE_TEMPLATE").glob("*.yml")} - set(FORMS) - {"config.yml"}
    for x in sorted(extra):
        p.append(f"{x}: not one of the five forms")
    return p


def prefill_query(fields: dict, template: str = "wrong-number.yml") -> str:
    """Query string of the prefilled issue link: template, title and one parameter per field id. Unknown ids are refused."""
    bad = sorted(set(fields) - set(WRONG_NUMBER_FIELDS))
    if bad:
        raise ValueError(f"unknown field ids {bad}. Fix: use the ids of the wrong-number form: {WRONG_NUMBER_FIELDS}")
    parts = [f"template={quote(template)}"]
    parts += [f"{k}={quote(str(v), safe='')}" for k, v in fields.items()]
    return "&".join(parts)


def main(argv=None) -> int:
    d = Path((argv or sys.argv[1:] or [str(DEFAULT_DIR)])[0])
    problems = check_dir(d)
    for x in problems:
        print(f"PROBLEM {x}")
    print(f"{len(problems)} problem(s)" if problems else "templates ok")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

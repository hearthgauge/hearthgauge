#!/usr/bin/env python3
"""Scanner for what may ever go to the public repository (stdlib only, Python 3.11+).

One file, used by the exporter (private side) and by the public CI (shipped as tools/public_scan.py).

    public_scan.py tree <dir> [--paths FILE] [--patterns FILE] [--extra-patterns FILE] [--allow-email RE ...]
                       [--allow-in "<path>:<literal>" ...] [--max-file-bytes N] [--size-exception GLOB ...] [--git-files]
    public_scan.py diff <base> <head> [same options; git repository in the current directory]
    public_scan.py selftest
    public_scan.py patterns            # prints the built-in generic patterns (the content of patterns.txt)
    public_scan.py rules [--repo DIR] [--rules-dir DIR] [--ref REF] [--variant default|serverside|both]
    public_scan.py allowed [--repo DIR] [--rules-dir DIR] [--ref REF] [--variant default|serverside]

``tree --git-files`` scans only what git would export from <dir> (tracked files plus untracked files that are not ignored), as the
exporter reads the git object database and never a git-ignored file (``__pycache__``, caches). Without it, every file on disk is scanned.

Exit codes: 0 clean, 1 violations, 2 usage or configuration error.
Every reported match is redacted to its first 4 characters so a CI log never republishes a leak.

Glob semantics (one implementation, no pathlib.full_match): POSIX paths relative to the root, case-sensitive (the deny lists are matched case-insensitively);
'*' = any characters except '/'; '**' = any characters including '/' ('**/' also matches zero directories);
'?' = one character except '/'; a trailing '/' = the whole subtree; no negation.
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_MAX_BYTES = 2 * 1024 * 1024
TEXT_EXT = {".json", ".py", ".md", ".txt", ".toml", ".yml", ".yaml", ".html", ".css", ".js", ".mjs", ".svg",
            ".sh", ".cfg", ".service", ".ddobuild", ".sha", ".csv", ".ini", ".xml"}
BINARY_OK_EXT = {".png", ".ico", ".woff2"}  # woff2: the five web fonts of web/src/fonts, all SIL OFL 1.1 (licence texts OFL-*.txt beside them)
# Built-in exception to the deny rule "**/*.DDOBuild": allowed only under these directories, and for the health-check and warm-up builds
# (infra/health/fixture.DDOBuild and warmup/, byte copies of synthetic fixtures that the release artifact carries for the self-check and the warm-up).
DENY_EXCEPT = {"**/*.DDOBuild": ["tests/engine/fixtures/synthetic/**", "web/src/samples/**", "infra/health/fixture.DDOBuild", "infra/health/warmup/*.DDOBuild"]}
# Files that hold the rules themselves must not be scanned with the content patterns (they would flag themselves).
RULE_FILES_DEFAULT = (".github/forbidden-patterns.txt", ".github/forbidden-paths.txt", ".github/scan-allow-in.txt")
# Tables derived from the DDO Builder XML: never allowed by the serverside variant.
DERIVED_TABLES = ("data/spells/spells.json", "data/spells/slas.json", "data/actives/parsed_actives.json",
                  "data/leveling/cc-sources.json", "data/sustain/sources.json", "data/spells/dice_conflicts.json")

# Source text is split on purpose: this file is itself scanned, and must not match its own patterns.
_RAW_PATTERNS = [
    ("email", r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "email address (allow set applies)"),
    ("local-path", r"(?i)\bC:[\\/]+Us" "ers", "Windows user path"),
    ("local-path", r"/ho" r"me/[a-z][a-z0-9_-]*/", "Linux home path"),
    ("local-path", "/c/" "Users", "Git Bash user path"),
    ("local-path", "One" "Drive", "cloud-synced folder name"),
    ("local-path", "App" "Data", "Windows profile folder"),
    ("local-path", "/Us" r"ers/[A-Za-z]", "macOS home path"),
    ("dangling-provenance", r"(?:^|[^A-Za-z0-9_])(?:res" "earch|know" "ledge)/", "reference to a folder the public repo does not have"),
    ("dangling-provenance", r"data/(?:for" "um|gdocs|wi" "ki|annotations|builds|validation)/", "reference to a withheld data folder"),
    ("dangling-provenance", r"(?<![A-Za-z0-9_./-])jo" "bs/", "reference to the private job output folder"),
    ("dangling-provenance", r"(?<![A-Za-z0-9_./-])do" r"cs/(?!api\.md|api-errors\.json|bench\.md|companion\.md|editor\.md|tools-api\.md|builds-and-buffs\.md|maintainers/|runbook-legal\.md|account-profile\.example\.json|engine-loop/)", "reference to a private docs file (the allow-listed docs files are exempt)"),
    ("dangling-provenance", "claude/as" "-played", "reference to a private branch"),
    ("dangling-provenance", "NO" r"TES-[A-Za-z]", "reference to a private notes file"),
    ("secret", "sk-" "ant-", "API key prefix"),
    ("secret", "gh" r"p_[A-Za-z0-9]{20,}", "GitHub token"),
    ("secret", "github" "_pat_", "GitHub fine-grained token"),
    ("secret", "gh" "o_", "GitHub OAuth token prefix"),
    ("secret", "AK" r"IA[0-9A-Z]{16}", "cloud access key id"),
    ("secret", "xo" r"x[bp]-", "chat token prefix"),
    ("secret", "BEG" r"IN [A-Z ]*PRIV" "ATE KEY", "private key block"),
    ("secret", "ey" r"J[A-Za-z0-9_-]{30,}\.", "JSON web token"),
    ("secret", r"(?i)^(?=.*(?:sec" "ret|tok" "en|ke" "y|hm" r"ac)).*?(?<![A-Fa-f0-9])(?P<hit>[A-Fa-f0-9]{64})(?![A-Fa-f0-9])",
     "64 hex digits on a line that talks about a secret"),
    ("infra-private", "tail" "net", "private network name"),
    ("infra-private", r"\.ts\.n" "et", "private network host name"),
    ("infra-private", r"(?<![0-9.])100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+", "private network address"),
]

DEFAULT_ALLOW_EMAIL = [
    r"[^@]+@users\.noreply\.github\.com",
    r"noreply@github\.com",
    r"[^@]+@example\.(?:com|org|net|invalid)",
    r"[^@]+@\d+x\.(?:png|jpe?g|webp|gif|svg|avif)",
]

DEFAULT_FORBIDDEN_PATHS = [
    "data" "/forum/**", "data" "/gdocs/**", "data" "/wiki/**", "data" "/annotations/**", "data" "/builds/**", "data" "/validation/**",
    "data/cache/**", "data/ddobuilder/**", "data/agent/**", "data/generated/**", "res" "earch/**", "know" "ledge/**", "builds/**",
    ".claude/settings*.json", ".claude/worktrees/**", ".claude/projects/**", ".claude/*.local.*", "**/__pycache__/**", "**/*.pyc",
    "**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/*.pfx", "**/*.p12", "**/secrets.env", "**/*.sqlite", "**/*.db", "**/*.DDOBuild.bak",
    "**/*.DDOBuild",
]


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------- globs

def glob_to_regex(pattern: str, ignore_case: bool = False) -> re.Pattern:
    p = pattern
    if not p or p.startswith(("/", "!")) or "\\" in p or ".." in p.split("/"):
        raise ConfigError(f"bad glob {pattern!r} (empty, absolute, negated, backslash or '..')")
    if p.endswith("/"):
        p += "**"
    out, i = [], 0
    while i < len(p):
        if p.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif p.startswith("**", i):
            out.append(".*")
            i += 2
        elif p[i] == "*":
            out.append("[^/]*")
            i += 1
        elif p[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(p[i]))
            i += 1
    return re.compile("".join(out), re.IGNORECASE if ignore_case else 0)


class GlobSet:
    """A set of globs. ``ignore_case`` is for the denylist: a private file saved as x.ddobuild or .ENV is denied like x.DDOBuild and .env."""
    def __init__(self, patterns, ignore_case: bool = False):
        self.patterns = list(patterns)
        self._rx = [(p, glob_to_regex(p, ignore_case)) for p in self.patterns]

    def match(self, path: str) -> bool:
        return any(rx.fullmatch(path) for _, rx in self._rx)

    def which(self, path: str):
        return [p for p, rx in self._rx if rx.fullmatch(path)]


def parse_glob_file(text: str):
    """Return [(glob, optional)] from a rule file (several globs per line allowed)."""
    rows = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        body, _, comment = line.partition(" #")
        optional = comment.strip().lower().startswith("optional")
        for tok in body.split():
            glob_to_regex(tok)  # validates
            rows.append((tok, optional))
    return rows


def is_denied(path: str, deny: GlobSet) -> bool:
    for pat in deny.which(path):
        exc = DENY_EXCEPT.get(pat)
        if exc and GlobSet(exc).match(path):
            continue
        return True
    return False


# ---------------------------------------------------------------- patterns

def default_patterns_text() -> str:
    return "".join(f"{i}\t{r}\t{d}\n" for i, r, d in _RAW_PATTERNS)


def parse_patterns(text: str, source: str = "patterns"):
    rows = []
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        parts = raw.split("\t")
        if len(parts) < 2:
            raise ConfigError(f"{source}:{n}: expected <id><TAB><regex>[<TAB><description>]")
        try:
            rx = re.compile(parts[1])
        except re.error as e:
            raise ConfigError(f"{source}:{n}: bad regex ({e})") from None
        rows.append((parts[0], rx, parts[2] if len(parts) > 2 else parts[0]))
    return rows


def redact(text: str) -> str:
    return text[:4] + ("..." if len(text) > 4 else "")


class Scanner:
    def __init__(self, patterns, forbidden=None, allow_email=None, allow_in=None, max_bytes=DEFAULT_MAX_BYTES,
                 size_exceptions=(), rule_files=()):
        self.patterns = patterns
        self.forbidden = GlobSet(forbidden if forbidden is not None else DEFAULT_FORBIDDEN_PATHS, ignore_case=True)
        self.allow_email = [re.compile(r, re.I) for r in DEFAULT_ALLOW_EMAIL + list(allow_email or [])]
        self.allow_in = [(p, lit.lower()) for p, lit in (allow_in or [])]
        self.max_bytes = max_bytes
        self.size_exc = GlobSet(size_exceptions) if size_exceptions else GlobSet([])
        self.rule_files = set(RULE_FILES_DEFAULT) | set(rule_files)

    def check_path(self, rel: str):
        if is_denied(rel, self.forbidden):
            return [(rel, 0, "forbidden-path", "path is on the forbidden list", "")]
        return []

    def check_content(self, rel: str, data: bytes, size: int | None = None):
        out = []
        size = len(data) if size is None else size
        if size > self.max_bytes and not self.size_exc.match(rel):
            out.append((rel, 0, "oversize", f"{size} bytes exceeds the cap of {self.max_bytes}", ""))
        ext = os.path.splitext(rel)[1].lower()
        if ext in BINARY_OK_EXT:
            return out
        if b"\0" in data:
            out.append((rel, 0, "binary", "binary file (extension not allow-listed)", ""))
            return out
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            if ext in TEXT_EXT:
                text = data.decode("utf-8", errors="replace")
            else:
                out.append((rel, 0, "binary", "binary file (extension not allow-listed)", ""))
                return out
        if rel in self.rule_files:
            return out
        for n, line in enumerate(text.splitlines(), 1):
            for pid, rx, desc in self.patterns:
                for m in rx.finditer(line):
                    hit = m.group("hit") if "hit" in rx.groupindex else m.group(0)
                    if pid == "email" and any(a.fullmatch(hit) for a in self.allow_email):
                        continue
                    if any(rel == p and hit.lower() == lit for p, lit in self.allow_in):
                        continue
                    out.append((rel, n, pid, desc, redact(hit)))
        return out


def fmt(v) -> str:
    rel, n, pid, desc, hit = v
    loc = f"{rel}:{n}" if n else rel
    return f"{loc}: {pid}: {desc}" + (f" [match: {hit}]" if hit else "")


def git_visible_files(root: Path) -> list:
    """Paths (relative to ``root``, POSIX) that git tracks or would add and that exist on disk: ``git ls-files --cached --others --exclude-standard``."""
    r = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root, capture_output=True)
    if r.returncode != 0:
        raise ConfigError(f"--git-files: {root} is not inside a git work tree ({r.stderr.decode(errors='replace').strip()}). "
                          "Fix: run without --git-files.")
    names = {p for p in r.stdout.decode("utf-8", "surrogateescape").split("\0") if p}
    return sorted(p for p in names if os.path.lexists(Path(root) / p))       # a tracked file deleted from the work tree is no file to scan, not "unreadable"


def scan_tree(root: Path, sc: Scanner, only=None):
    """Scan every file under ``root``; with ``only`` (relative POSIX paths), just those (see ``git_visible_files``)."""
    viol = []
    root = Path(root)
    walk = os.walk(root) if only is None else _walk_listed(root, only)
    for dirpath, dirnames, filenames in walk:
        keep = []
        for d in sorted(dirnames):
            if d == ".git":
                continue
            dfull = Path(dirpath) / d
            if dfull.is_symlink():
                viol.append((dfull.relative_to(root).as_posix(), 0, "symlink", "symbolic links are not exported", ""))
                continue
            keep.append(d)
        dirnames[:] = keep
        for name in sorted(filenames):
            full = Path(dirpath) / name
            rel = full.relative_to(root).as_posix()
            if full.is_symlink():
                viol.append((rel, 0, "symlink", "symbolic links are not exported", ""))
                continue
            viol += sc.check_path(rel)
            try:
                size = full.stat().st_size
                data = full.read_bytes() if size <= sc.max_bytes * 2 else full.read_bytes()[: sc.max_bytes]
            except OSError as e:
                viol.append((rel, 0, "unreadable", str(e), ""))
                continue
            viol += sc.check_content(rel, data, size)
    return viol


def _walk_listed(root: Path, only):
    """``os.walk``-shaped view of a file list: one ``(dir, [], names)`` per directory, so ``scan_tree`` handles listed files like walked ones."""
    by_dir: dict = {}
    for rel in only:
        d, _, name = rel.rpartition("/")
        by_dir.setdefault(d, []).append(name)
    for d in sorted(by_dir):
        yield str(root / d) if d else str(root), [], sorted(by_dir[d])


def git(args, cwd=None, binary=False):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True)
    if r.returncode != 0:
        raise ConfigError(f"git {' '.join(args)} failed: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout if binary else r.stdout.decode("utf-8", errors="replace")


def scan_diff(base: str, head: str, sc: Scanner, cwd=None):
    viol = []
    names = git(["diff", "--name-only", "-z", "--diff-filter=ACMR", base, head], cwd=cwd).split("\0")
    for rel in sorted(n for n in names if n):
        viol += sc.check_path(rel)
        data = git(["show", f"{head}:{rel}"], cwd=cwd, binary=True)
        viol += sc.check_content(rel, data)
    return viol


# ---------------------------------------------------------------- rule-file consistency

def probe(glob: str) -> str:
    return glob.replace("**", "x").replace("*", "x").replace("?", "x").rstrip("/") + ("/x" if glob.endswith("/") else "")


def load_rules(rules_dir: Path, variant: str):
    name = "allowlist.txt" if variant == "default" else "allowlist.serverside.txt"
    try:
        allow = parse_glob_file((rules_dir / name).read_text(encoding="utf-8"))
        deny = [g for g, _ in parse_glob_file((rules_dir / "denylist.txt").read_text(encoding="utf-8"))]
    except OSError as e:
        raise ConfigError(str(e)) from None
    return allow, deny


def allowed_files(tracked, allow, deny):
    a, d = GlobSet([g for g, _ in allow]), GlobSet(deny, ignore_case=True)
    return [p for p in tracked if a.match(p) and not is_denied(p, d)]


def parse_planned(text: str):
    rows = []
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        parts = raw.split("\t")
        if len(parts) < 2 or parts[0] not in ("public", "private", "dev" "box"):
            raise ConfigError(f"planned-paths:{n}: expected <public|private|host><TAB><path>")
        rows.append((parts[0], parts[1]))
    return rows


def _check_allow_globs(tracked, allow, d_set, errors) -> None:
    """Every allow glob must match a tracked file (unless optional) and not be fully shadowed by the deny-list."""
    for glob, optional in allow:
        rx = glob_to_regex(glob)
        matched = [p for p in tracked if rx.fullmatch(p)]
        if not matched:
            if not optional:
                errors.append(f"allow {glob!r} matches no tracked file (fix it or mark it '# optional')")
        elif all(is_denied(p, d_set) for p in matched):
            errors.append(f"allow {glob!r} is fully shadowed by the deny-list (stale rule)")


def _check_planned(planned, a_set, d_set, errors) -> None:
    """Planned public paths need an allow rule and no deny; planned private paths need a deny rule."""
    for cls, path in planned:
        if cls == "dev" "box":
            continue
        pr = probe(path)
        if cls == "public":
            if not a_set.match(pr):
                errors.append(f"planned public path {path!r} has no allow rule")
            elif is_denied(pr, d_set):
                errors.append(f"planned public path {path!r} is denied")
        elif cls == "private" and not d_set.match(pr):
            errors.append(f"planned private path {path!r} has no deny rule")


def _check_top_levels(tracked, a_globs, deny, errors) -> None:
    """Every top-level directory of the tracked files must be named by an allow or deny rule."""
    first = set()
    for g in a_globs + list(deny):
        seg = g.split("/")[0]
        if "/" in g and not any(c in seg for c in "*?"):
            first.add(seg)
    tops = sorted({p.split("/")[0] for p in tracked if "/" in p})
    for t in tops:
        if t not in first:
            errors.append(f"top-level directory {t!r} has no allow or deny rule (new top-level directories are an error)")


def _check_serverside(allowed, a_globs, default_allow, errors) -> None:
    for t in DERIVED_TABLES:
        if t in allowed:
            errors.append(f"serverside variant allows the derived table {t}")
    if default_allow is not None:
        extra = sorted(set(a_globs) - set(default_allow))
        if extra:
            errors.append(f"serverside allow lines absent from the default allow-list: {extra}")


def check_rules(tracked, allow, deny, planned, variant="default", default_allow=None):
    """Return (errors, stats). Pure function: no file access."""
    errors = []
    a_globs = [g for g, _ in allow]
    d_set = GlobSet(deny, ignore_case=True)
    _check_allow_globs(tracked, allow, d_set, errors)
    a_set = GlobSet(a_globs)
    _check_planned(planned, a_set, d_set, errors)
    _check_top_levels(tracked, a_globs, deny, errors)
    allowed = [p for p in tracked if a_set.match(p) and not is_denied(p, d_set)]
    if variant == "serverside":
        _check_serverside(allowed, a_globs, default_allow, errors)
    denied = sum(1 for p in tracked if is_denied(p, d_set))
    stats = {"tracked": len(tracked), "allowed": len(allowed), "denied": denied,
             "unmatched": len(tracked) - len(allowed) - denied}
    return errors, stats


def tracked_files(repo: Path, ref: str | None):
    if ref:
        out = git(["ls-tree", "-r", "--name-only", "-z", ref], cwd=repo)
    else:
        out = git(["ls-files", "-z"], cwd=repo)
    return [p for p in out.split("\0") if p]


# ---------------------------------------------------------------- CLI

def _opts(argv, flags_multi=(), flags_one=(), flags_bool=()):
    pos, opts, i = [], {}, 0
    while i < len(argv):
        a = argv[i]
        if a in flags_bool:
            opts[a] = True
            i += 1
            continue
        if a.startswith("--"):
            if a in flags_multi or a in flags_one:
                if i + 1 >= len(argv):
                    raise ConfigError(f"{a} needs a value")
                if a in flags_multi:
                    opts.setdefault(a, []).append(argv[i + 1])
                else:
                    opts[a] = argv[i + 1]
                i += 2
                continue
            raise ConfigError(f"unknown option {a}")
        pos.append(a)
        i += 1
    return pos, opts


def _build_scanner(opts, root: Path | None):
    patterns_text = None
    rule_files = []
    if "--patterns" in opts:
        pf = Path(opts["--patterns"])
        if not pf.is_absolute() and root is not None and (root / pf).exists():
            pf = root / pf
        try:
            patterns_text = pf.read_text(encoding="utf-8")
        except OSError as e:
            raise ConfigError(str(e)) from None
        rule_files.append(opts["--patterns"])
    patterns = parse_patterns(patterns_text if patterns_text is not None else default_patterns_text(), "patterns")
    if patterns_text is not None:
        missing = sorted({i for i, _, _ in _RAW_PATTERNS} - {i for i, _, _ in patterns})
        if not patterns or missing:
            raise ConfigError(f"--patterns file is empty or lacks built-in pattern ids {missing or 'all'}: "
                              "refusing to scan with a gutted rule set")
    if "--extra-patterns" in opts:
        try:
            patterns += parse_patterns(Path(opts["--extra-patterns"]).read_text(encoding="utf-8"), "extra-patterns")
        except OSError as e:
            raise ConfigError(str(e)) from None
    forbidden = None
    if "--paths" in opts:
        pf = Path(opts["--paths"])
        if not pf.is_absolute() and root is not None and (root / pf).exists():
            pf = root / pf
        try:
            forbidden = [g for g, _ in parse_glob_file(pf.read_text(encoding="utf-8"))]
        except OSError as e:
            raise ConfigError(str(e)) from None
        if not forbidden:
            raise ConfigError("--paths file has no rule: refusing to scan with an empty forbidden-path list")
        rule_files.append(opts["--paths"])
    allow_in = []
    values = list(opts.get("--allow-in", []))
    if "--allow-in-file" in opts:        # one '<path>:<literal>' per line; the file names the literals, so it is a rule file (never scanned)
        af = Path(opts["--allow-in-file"])
        if not af.is_absolute() and root is not None and (root / af).exists():
            af = root / af
        try:
            values += [ln for ln in af.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
        except OSError as e:
            raise ConfigError(str(e)) from None
        rule_files.append(opts["--allow-in-file"])
    for v in values:
        p, sep, lit = v.partition(":")
        if not sep or not lit:
            raise ConfigError(f"--allow-in expects '<path>:<literal>', got {v!r}")
        allow_in.append((p, lit))
    try:
        max_bytes = int(opts.get("--max-file-bytes", DEFAULT_MAX_BYTES))
    except ValueError:
        raise ConfigError("--max-file-bytes expects an integer") from None
    return Scanner(patterns, forbidden, opts.get("--allow-email"), allow_in, max_bytes,
                   opts.get("--size-exception", []), rule_files)


MULTI = ("--allow-email", "--allow-in", "--size-exception")
ONE = ("--paths", "--patterns", "--extra-patterns", "--max-file-bytes", "--allow-in-file")


def _report(viol) -> int:
    for v in viol:
        print(fmt(v))
    print(f"{len(viol)} violation(s)" if viol else "clean")
    return 1 if viol else 0


def cmd_tree(argv):
    pos, opts = _opts(argv, MULTI, ONE, ("--git-files",))
    if len(pos) != 1 or not Path(pos[0]).is_dir():
        raise ConfigError("usage: tree <dir> [options]")
    root = Path(pos[0])
    only = git_visible_files(root) if "--git-files" in opts else None
    return _report(scan_tree(root, _build_scanner(opts, root), only))


def cmd_diff(argv):
    pos, opts = _opts(argv, MULTI, ONE + ("--repo",))
    if len(pos) != 2:
        raise ConfigError("usage: diff <base> <head> [options]")
    repo = Path(opts.get("--repo", "."))
    return _report(scan_diff(pos[0], pos[1], _build_scanner(opts, repo), cwd=repo))


def cmd_rules(argv):
    pos, opts = _opts(argv, (), ("--repo", "--rules-dir", "--ref", "--variant"))
    repo = Path(opts.get("--repo", "."))
    rdir = Path(opts.get("--rules-dir", Path(__file__).resolve().parent))
    variant = opts.get("--variant", "both")
    if variant not in ("default", "serverside", "both"):
        raise ConfigError("--variant must be default, serverside or both")
    tracked = tracked_files(repo, opts.get("--ref"))
    planned = parse_planned((rdir / "planned-paths.txt").read_text(encoding="utf-8"))
    parse_patterns((rdir / "patterns.txt").read_text(encoding="utf-8"), "patterns.txt")
    parse_patterns((rdir / "private-patterns.txt").read_text(encoding="utf-8"), "private-patterns.txt")
    default_allow, _ = load_rules(rdir, "default")
    errors = []
    for v in (["default", "serverside"] if variant == "both" else [variant]):
        allow, deny = load_rules(rdir, v)
        errs, st = check_rules(tracked, allow, deny, planned, v, [g for g, _ in default_allow])
        print(f"variant {v}: tracked={st['tracked']} allowed={st['allowed']} denied={st['denied']} unmatched={st['unmatched']}")
        errors += [f"[{v}] {e}" for e in errs]
    for e in errors:
        print("error:", e)
    print(f"{len(errors)} rule error(s)" if errors else "rules consistent")
    return 1 if errors else 0


def cmd_allowed(argv):
    pos, opts = _opts(argv, (), ("--repo", "--rules-dir", "--ref", "--variant"))
    repo = Path(opts.get("--repo", "."))
    rdir = Path(opts.get("--rules-dir", Path(__file__).resolve().parent))
    allow, deny = load_rules(rdir, opts.get("--variant", "default"))
    for p in allowed_files(tracked_files(repo, opts.get("--ref")), allow, deny):
        print(p)
    return 0


# ---------------------------------------------------------------- selftest

def _run(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        try:
            code = main(argv)
        except SystemExit as e:  # pragma: no cover
            code = int(e.code or 0)
    return code, buf.getvalue()


def _fakes() -> dict:
    """Fake leaks built by concatenation so this file never contains them whole."""
    return {
        "token": "gh" + "p_" + "A1b2C3d4E5" * 3,
        "key": "sk-" + "ant-" + "api03-abcdefghij",
        "path": "C:" + "/Us" + "ers/someone/x",
        "home": "/ho" + "me/someone/x",
        "mail": "someone" + "@" + "gm" "ail.com",
        "hex": "token = '" + "ab" * 32 + "'",
        "prov": "see res" + "earch/notes.md",
        "ip": "host 100." + "100.1.2",
        "jwt": "ey" + "J" + "A" * 40 + ".payload",
        "pem": "-----BEG" + "IN RSA PRIV" + "ATE KEY-----",
    }


def _tree_with(td: str, name, files, args=()):
    d = Path(td) / name
    d.mkdir()
    for rel, content in files.items():
        f = d / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(content if isinstance(content, bytes) else content.encode())
    return _run(["tree", str(d), *args])


def _selftest_leaks(td: str, expect, fk: dict) -> None:
    """One leak per case: each must be flagged under its pattern id and never printed whole."""
    fake_token, fake_key, fake_path, fake_home, fake_mail = fk["token"], fk["key"], fk["path"], fk["home"], fk["mail"]
    fake_hex, fake_prov, fake_ip, fake_jwt, fake_pem = fk["hex"], fk["prov"], fk["ip"], fk["jwt"], fk["pem"]
    cases = [
        ("a.py", f"x = '{fake_token}'\n", "secret"),
        ("b.py", f"x = '{fake_key}'\n", "secret"),
        ("c.json", f'{{"p": "{fake_path}"}}\n', "local-path"),
        ("d.py", f"p = '{fake_home}'\n", "local-path"),
        ("e.md", f"mail {fake_mail}\n", "email"),
        ("f.py", fake_hex + "\n", "secret"),
        ("g.md", fake_prov + "\n", "dangling-provenance"),
        ("h.txt", fake_ip + " 1.2.3.4\n", "infra-private"),
        ("i.txt", fake_jwt + "\n", "secret"),
        ("j.txt", fake_pem + "\n", "secret"),
        ("k.md", "Backup in One" + "Drive/folder\n", "local-path"),
    ]
    for rel, content, pid in cases:
        d = Path(td) / ("case-" + rel.replace(".", "_"))
        d.mkdir()
        (d / rel).write_text(content, encoding="utf-8")
        code, out = _run(["tree", str(d)])
        expect(f"{pid} in {rel}", code == 1 and f": {pid}:" in out)
        for leak in (fake_token, fake_key, fake_hex, fake_mail, fake_jwt):
            expect(f"redaction in {rel}", leak not in out)
        expect(f"redaction short in {rel}", "..." in out)



def _selftest_trees(td: str, expect) -> None:
    """Path, size, binary, allow-list, extra-pattern, symlink and usage cases on scratch trees."""
    tree_with = lambda name, files, args=(): _tree_with(td, name, files, args)  # noqa: E731
    code, out = tree_with("clean", {"README.txt": "hello\n", "m.py": "x = 1\nmail = 'a@users.noreply.github.com'\n",
                                    "img.png": b"\x89PNG\0\0"})
    expect("clean tree exits 0", code == 0)
    code, out = tree_with("forbidden", {"data" "/forum/x.json": "{}\n"})
    expect("forbidden path", code == 1 and "forbidden-path" in out)
    code, out = tree_with("envfile", {"sub/.env": "A=1\n"})
    expect("forbidden env", code == 1 and "forbidden-path" in out)
    code, out = tree_with("oversize", {"big.json": "0" * 100}, ["--max-file-bytes", "50"])
    expect("oversize", code == 1 and "oversize" in out)
    code, out = tree_with("oversize-exc", {"fx/big.json": "0" * 100}, ["--max-file-bytes", "50", "--size-exception", "fx/*"])
    expect("oversize exception", code == 0)
    code, out = tree_with("bin", {"x.bin": b"\0\1\2"})
    expect("binary", code == 1 and ": binary:" in out)
    code, out = tree_with("ddob-bad", {"builds/x.DDOBuild": "<a/>\n"})
    expect(".DDOBuild outside fixtures", code == 1 and "forbidden-path" in out)
    code, out = tree_with("ddob-ok", {"tests/engine/fixtures/synthetic/x.DDOBuild": "<a/>\n", "web/src/samples/y.DDOBuild": "<a/>\n"})
    expect(".DDOBuild in fixtures and samples", code == 0)
    code, out = tree_with("ddob-health", {"infra/health/fixture.DDOBuild": "<a/>\n"})
    expect(".DDOBuild health fixture", code == 0)
    code, out = tree_with("ddob-health-other", {"infra/health/other.DDOBuild": "<a/>\n"})
    expect(".DDOBuild beside the health fixture", code == 1 and "forbidden-path" in out)
    code, out = tree_with("allow-email", {"a.md": "me" "@corp.example.org\n"}, ["--allow-email", r".+@corp\.example\.org"])
    expect("--allow-email", code == 0)
    code, out = tree_with("allow-in", {"NOTICE": "Copyright someone" + "@" + "gm" "ail.com\n"},
                          ["--allow-in", "NOTICE:someone" + "@" + "gm" "ail.com"])
    expect("--allow-in", code == 0)
    # extra (private) patterns
    ex = Path(td) / "extra.txt"
    ex.write_text("owner\t(?i)zzqname\tprivate name\n", encoding="utf-8")
    code, out = tree_with("extra", {"a.md": "by ZzQName\n"}, ["--extra-patterns", str(ex)])
    expect("extra pattern", code == 1 and ": owner:" in out and "ZzQN" in out and "ZzQName" not in out)
    # rule files are not scanned with their own patterns
    code, out = tree_with("rulefile", {".github/forbidden-patterns.txt": default_patterns_text()},
                          ["--patterns", ".github/forbidden-patterns.txt"])
    expect("patterns file exempt from content scan", code == 0)
    if sys.platform != "win32":
        d = Path(td) / "sym"
        d.mkdir()
        (d / "l").symlink_to("/etc/hostname")
        code, out = _run(["tree", str(d)])
        expect("symlink", code == 1 and "symlink" in out)
        dd = Path(td) / "symdir"
        (dd / "real").mkdir(parents=True)
        (dd / "linkdir").symlink_to("/etc")
        code, out = _run(["tree", str(dd)])
        expect("directory symlink", code == 1 and "linkdir: symlink" in out)
    emp = Path(td) / "empty.txt"
    emp.write_text("# nothing\n", encoding="utf-8")
    for flag in ("--patterns", "--paths"):
        code, _ = tree_with("empty" + flag.strip("-"), {"x.md": "hi\n"}, [flag, str(emp)])
        expect(f"empty {flag} exits 2", code == 2)
    code, _ = _run(["tree", str(Path(td) / "does-not-exist")])
    expect("usage error exits 2", code == 2)
    code, _ = _run(["bogus"])
    expect("unknown command exits 2", code == 2)


    # the built-in patterns do not flag this very file
    sc = Scanner(parse_patterns(default_patterns_text()))
    expect("scanner source is clean", not sc.check_content("public_scan.py", Path(__file__).read_bytes()))



def _selftest_diff(td: str, expect, fake_token: str) -> None:
    # diff mode on a scratch repository
    try:
        repo = Path(td) / "repo"
        repo.mkdir()
        g = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
        git(["init", "-q", "-b", "main"], cwd=repo)
        (repo / "ok.py").write_text("x = 1\n")
        git(["add", "."], cwd=repo)
        git([*g, "commit", "-q", "-m", "a"], cwd=repo)
        (repo / "ok.py").write_text("x = 2\n")
        (repo / "bad.py").write_text(f"t = '{fake_token}'\n")
        (repo / "untouched.py").write_text("y = 1\n")
        git(["add", "."], cwd=repo)
        git([*g, "commit", "-q", "-m", "b"], cwd=repo)
        code, out = _run(["diff", "HEAD~1", "HEAD", "--repo", str(repo)])
        expect("diff flags touched secret", code == 1 and "bad.py" in out and fake_token not in out)
        code, out = _run(["diff", "HEAD", "HEAD", "--repo", str(repo)])
        expect("diff of nothing is clean", code == 0)
    except (ConfigError, OSError, FileNotFoundError):
        print("selftest: git not available, diff case skipped", file=sys.stderr)



def _selftest_globs(expect) -> None:
    g = lambda p, s: bool(glob_to_regex(p).fullmatch(s))  # noqa: E731
    expect("glob * not across /", g("a/*.py", "a/b.py") and not g("a/*.py", "a/b/c.py"))
    expect("glob ** across /", g("a/**", "a/b/c.py") and not g("a/**", "a"))
    expect("glob **/ zero dirs", g("**/*.pyc", "x.pyc") and g("**/*.pyc", "a/b/x.pyc"))
    expect("glob ? one char", g("a?c", "abc") and not g("a?c", "a/c"))
    expect("glob trailing slash is subtree", g("a/", "a/b/c"))
    expect("glob root anchored", not g("data" "/validation/**", "validation/x.json") and not g("data" "/validation/**", "x/data" "/validation/y"))
    expect("glob case-sensitive", not g("a/B", "a/b"))
    for bad in ("!x", "/x", "", "a\\b", "../x"):
        try:
            glob_to_regex(bad)
            expect(f"bad glob {bad!r} rejected", False)
        except ConfigError:
            pass



def _selftest_rules(expect) -> None:
    tracked = ["a/x.py", "a/y.json", "b/z.py", "data" "/validation/q.json", "validation/p.json", "c/secret.py"]
    allow = [("a/*.py", False), ("b/**", False), ("validation/**", False), ("data" "/validation/**", False)]
    deny = ["data" "/validation/**", "c/**"]
    errs, _ = check_rules(tracked, allow, deny, [("public", "validation/**"), ("private", "data" "/validation/**")])
    expect("shadowed allow is an error", any("shadowed" in e and "data/validation" in e for e in errs))
    expect("validation/ and data" "/validation/ are independent", not any("'validation/**'" in e for e in errs))
    errs, _ = check_rules(tracked, [("a/zzz.py", False), ("b/**", False)], deny, [])
    expect("zero-match allow is an error", any("matches no tracked file" in e for e in errs))
    errs, _ = check_rules(tracked, [("a/zzz.py", True), ("a/*.py", False), ("b/**", False), ("validation/**", False)], deny, [])
    expect("optional zero-match allowed", not any("zzz" in e for e in errs))
    errs, _ = check_rules(tracked + ["newdir/f.py"], allow, deny, [])
    expect("new top-level dir is an error", any("'newdir'" in e for e in errs))
    errs, _ = check_rules(tracked, allow, deny, [("public", "gateway/**")])
    expect("planned public path without rule is an error", any("gateway" in e for e in errs))
    errs, _ = check_rules(tracked, allow, deny, [("private", "ops/**")])
    expect("planned private path without rule is an error", any("ops" in e for e in errs))
    errs, _ = check_rules(["data/spells/spells.json"], [("data/spells/*.json", False)], [], [], "serverside")
    expect("serverside variant must not allow derived tables", any("derived table" in e for e in errs))



def selftest() -> int:
    fails = []

    def expect(name, cond):
        if not cond:
            fails.append(name)

    fk = _fakes()
    with tempfile.TemporaryDirectory() as td:
        _selftest_leaks(td, expect, fk)
        _selftest_trees(td, expect)
        _selftest_diff(td, expect, fk["token"])
    _selftest_globs(expect)
    _selftest_rules(expect)

    if fails:
        for f in fails:
            print("selftest FAILED:", f, file=sys.stderr)
        return 1
    print("selftest ok")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "selftest":
            return selftest()
        if cmd == "patterns":
            sys.stdout.write(default_patterns_text())
            return 0
        if cmd == "tree":
            return cmd_tree(rest)
        if cmd == "diff":
            return cmd_diff(rest)
        if cmd == "rules":
            return cmd_rules(rest)
        if cmd == "allowed":
            return cmd_allowed(rest)
        raise ConfigError(f"unknown command {cmd!r}")
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

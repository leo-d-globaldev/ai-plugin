#!/usr/bin/env python3
"""Knowledge base of the project (GDV AI-KIT, CONVENTIONS section 2, The knowledge base). Read-only; writes nothing.

  kb.py index [--json]                  the short index every skill loads: one line per module (2 KB at most)
  kb.py check [--brief] [--json]        approval, size, ownership, cycle and staleness checks; exit 1 on an error
                                        (--brief skips the whole-tree scans: unowned and doubly owned paths)
  kb.py modules-of PATH... [--diff BASE]   the module that owns each path (repo:path, or a path of this repo)
  kb.py impact MODULE...                modules that depend on them (transitive) and consumers of their contracts
  kb.py contract-of PATH...             contracts whose defined-in files match the paths

Options for all: --dir DIR (session folder, default .), --kb DIR (the kb folder, default: <hub>/kb),
--repo NAME=PATH (where a repo of the registry is cloned; default: from the hub's ## Repos, or this repo),
--intents DIR (the intent home, default: from the hub). The KB lives on the hub: kb/modules.yml (registry),
kb/modules/NAME.md (cards), kb/contracts/NAME.md (front matter: kind, provider, consumers, defined-in),
kb/decisions/NNNN-slug.md. The YAML is read by a small subset parser (block maps and lists, flow lists and
maps, quoted strings, comments): a line it cannot read is an error of `check`, never guessed.
No third-party packages. Exit codes: 0 ok (warnings allowed), 1 an error found, 2 usage."""
import argparse, functools, importlib.util, json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ledger as L  # noqa: E402

CARD_MAX_LINES = 150
INDEX_MAX_BYTES = 2048
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
DONE = ("merged", "testing", "done")


# ---------------------------------------------------------------- YAML subset

class YamlError(Exception):
    def __init__(self, line, msg):
        super().__init__(f"line {line}: {msg}")
        self.line, self.msg = line, msg


def _strip_comment(s):
    q = None
    for i, c in enumerate(s):
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == "#" and (i == 0 or s[i - 1] in " \t"):
            return s[:i]
    return s


def _scalar(s, ln):
    s = s.strip()
    if s == "" or s in ("~", "null"):
        return ""
    if s[0] in "\"'":
        if len(s) < 2 or s[-1] != s[0]:
            raise YamlError(ln, f"unclosed quote in {s!r}")
        return s[1:-1].replace("''", "'") if s[0] == "'" else s[1:-1]
    if s in ("true", "false"):
        return s == "true"
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    return s


def _split_flow(s, ln):
    parts, depth, q, cur = [], 0, None, ""
    for c in s:
        if q:
            cur += c
            if c == q:
                q = None
        elif c in "\"'":
            q = c
            cur += c
        elif c in "[{":
            depth += 1
            cur += c
        elif c in "]}":
            depth -= 1
            cur += c
        elif c == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += c
    if q or depth:
        raise YamlError(ln, "unbalanced quote or bracket")
    if cur.strip():
        parts.append(cur)
    return parts


def _inline(s, ln):
    s = s.strip()
    if s.startswith("["):
        if not s.endswith("]"):
            raise YamlError(ln, "unclosed [")
        return [_inline(p, ln) for p in _split_flow(s[1:-1], ln)]
    if s.startswith("{"):
        if not s.endswith("}"):
            raise YamlError(ln, "unclosed {")
        out = {}
        for p in _split_flow(s[1:-1], ln):
            m = re.match(r"\s*(\"[^\"]*\"|'[^']*'|[A-Za-z0-9_.][\w.-]*)\s*:\s*(.*)$", p, re.S)
            if not m:
                raise YamlError(ln, f"cannot read {p.strip()!r} in a flow map")
            out[m.group(1).strip("\"'")] = _inline(m.group(2), ln)
        return out
    return _scalar(s, ln)


KEY_RE = re.compile(r"^(\"[^\"]*\"|'[^']*'|[A-Za-z0-9_.][\w.-]*)\s*:(?:\s+(.*)|)$")


def parse_yaml(text):
    """Parse the subset; raises YamlError."""
    lines = []
    for n, raw in enumerate(text.split("\n"), 1):
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise YamlError(n, "tab in indentation")
        body = _strip_comment(raw).rstrip()
        if body.strip():
            lines.append((len(body) - len(body.lstrip()), body.strip(), n))
    if not lines:
        return {}
    val, i = _block(lines, 0, lines[0][0])
    if i < len(lines):
        raise YamlError(lines[i][2], f"unexpected indentation: {lines[i][1]!r}")
    return val


def _block(lines, i, indent):
    if lines[i][1].startswith("- ") or lines[i][1] == "-":
        return _list(lines, i, indent)
    return _map(lines, i, indent)


def _map(lines, i, indent):
    out = {}
    while i < len(lines) and lines[i][0] == indent and not lines[i][1].startswith("- "):
        ind, text, ln = lines[i]
        m = KEY_RE.match(text)
        if not m:
            raise YamlError(ln, f"cannot read {text!r} (expected key: value)")
        key, rest = m.group(1).strip("\"'"), m.group(2)
        if key in out:
            raise YamlError(ln, f"duplicate key {key!r}")
        i += 1
        if rest is not None and rest.strip():
            out[key] = _inline(rest, ln)
        elif i < len(lines) and (lines[i][0] > indent or (lines[i][0] == indent and lines[i][1].startswith("- "))):
            out[key], i = _block(lines, i, lines[i][0])
        else:
            out[key] = ""
    return out, i


def _list(lines, i, indent):
    out = []
    while i < len(lines) and lines[i][0] == indent and (lines[i][1].startswith("- ") or lines[i][1] == "-"):
        ind, text, ln = lines[i]
        rest = text[1:].strip()
        if not rest:
            i += 1
            if i < len(lines) and lines[i][0] > indent:
                v, i = _block(lines, i, lines[i][0])
                out.append(v)
            else:
                out.append("")
        elif KEY_RE.match(rest) and not rest.startswith(("[", "{")):
            col = indent + (len(text) - len(text[1:].lstrip()))
            lines[i] = (col, rest, ln)
            v, i = _map(lines, i, col)
            out.append(v)
        else:
            out.append(_inline(rest, ln))
            i += 1
    return out, i


def front_matter(path):
    try:
        text = open(path, encoding="utf-8").read().replace("\r\n", "\n")
    except OSError:
        return None, "missing"
    m = re.match(r"^---\n(.*?)\n---", text, re.S)
    if not m:
        return {}, "no front matter (a contract starts with --- and kind, provider, consumers, defined-in)"
    try:
        return parse_yaml(m.group(1)), ""
    except YamlError as e:
        return {}, str(e)


# ---------------------------------------------------------------- registry

def _list_of(v):
    return v if isinstance(v, list) else ([v] if v not in ("", None) else [])


def read_registry(kbdir):
    """(registry dict, errors list). The registry is normalised; modules is [] when the file is missing."""
    path = os.path.join(kbdir, "modules.yml")
    reg = {"present": False, "version": 1, "approved": "", "status": "complete", "ignore": [], "scanned": [], "modules": []}
    if not os.path.isfile(path):
        return reg, []
    reg["present"] = True
    try:
        data = parse_yaml(open(path, encoding="utf-8").read())
    except YamlError as e:
        return reg, [f"modules.yml {e}"]
    if not isinstance(data, dict):
        return reg, ["modules.yml: not a map"]
    reg["version"] = data.get("version", 1)
    reg["approved"] = str(data.get("approved") or "")
    reg["status"] = str(data.get("status") or "complete")
    reg["ignore"] = [str(x) for x in _list_of(data.get("ignore"))]
    reg["scanned"] = [x for x in _list_of(data.get("scanned")) if isinstance(x, dict)]
    errs = []
    for idx, m in enumerate(_list_of(data.get("modules")), 1):
        if not isinstance(m, dict) or not m.get("name"):
            errs.append(f"modules.yml: module entry {idx} is not a map with a name")
            continue
        nm = str(m.get("name"))
        owns, bad = [], False
        for o in _list_of(m.get("owns")):
            if isinstance(o, dict) and o.get("paths") not in (None, ""):
                owns.append({"repo": str(o.get("repo") or "."), "paths": [str(p) for p in _list_of(o.get("paths"))]})
            else:
                bad = True
        deps = _list_of(m.get("depends_on"))
        uses = _list_of(m.get("uses"))
        if bad:
            errs.append(f"modules.yml: {nm}: owns must be a list of maps with repo and paths")
        if any(not (isinstance(d, dict) and d.get("module")) for d in deps):
            errs.append(f"modules.yml: {nm}: depends_on must be a list of maps with module (and interaction, style)")
        if any(not (isinstance(u, dict) and u.get("contract")) for u in uses):
            errs.append(f"modules.yml: {nm}: uses must be a list of maps with contract (and from)")
        reg["modules"].append({
            "name": nm, "summary": str(m.get("summary") or ""), "owner": str(m.get("owner") or ""), "owns": owns,
            "provides": [str(x) for x in _list_of(m.get("provides"))],
            "uses": [u for u in uses if isinstance(u, dict)],
            "depends_on": [d for d in deps if isinstance(d, dict)],
            "entities": [str(x) for x in _list_of(m.get("entities"))],
            "external": [str(x) for x in _list_of(m.get("external"))],
            "verified": m.get("verified") if isinstance(m.get("verified"), dict) else {}})
    return reg, errs


@functools.lru_cache(maxsize=None)
def glob_re(pat):
    pat = pat.strip()
    if pat.endswith("/"):
        pat += "**"
    out, i = "", 0
    while i < len(pat):
        c = pat[i]
        if pat.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pat.startswith("**", i):
            out += ".*"
            i += 2
        elif c == "*":
            out += "[^/]*"
            i += 1
        elif c == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(c)
            i += 1
    return re.compile("^" + out + "$")


def _matches(pats, path):
    return any(glob_re(p).match(path) or (not re.search(r"[*?]", p) and path.startswith(p.rstrip("/") + "/")) for p in pats)


def owners(reg, repo, path):
    return [m["name"] for m in reg["modules"] for o in m["owns"] if o["repo"] == repo and _matches(o["paths"], path)]


def ignored(reg, path):
    return _matches(reg["ignore"], path)


# ---------------------------------------------------------------- environment

def _kit_config():
    spec = importlib.util.spec_from_file_location("kit_config", os.path.join(HERE, "kit-config.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Env:
    def __init__(self, dir_=".", kb=None, repos=(), intents=None):
        self.root = L.main_root(os.path.abspath(dir_))
        self.info = {}
        try:
            self.info = _kit_config().hub_info(self.root)
        except Exception:  # noqa: BLE001  never break a run
            self.info = {}
        self.kind = self.info.get("kind", "none")
        h = L.hub(self.root)
        self.kb = kb or (h["kb"] if self.kind in ("branch", "repo") and self.info.get("present") else "")
        self.intents = intents or (h["intent_home"] if self.kind in ("branch", "repo") and self.info.get("present") else "")
        self.cur = self.info.get("repo_name") or "."
        self.over = dict(r.split("=", 1) for r in repos)

    def default_repo(self, reg):
        """The registry name of the repo this session runs in."""
        repos = sorted({o["repo"] for m in reg["modules"] for o in m["owns"]})
        if self.cur in repos:
            return self.cur
        return repos[0] if len(repos) == 1 else self.cur

    def repo_path(self, name):
        if name in self.over:
            return self.over[name]
        if self.kind == "repo":
            for r in self.info.get("repos", []):
                if r["name"] == name:
                    p = os.path.normpath(os.path.join(self.root, r["path"]))
                    return p if os.path.isdir(p) else ""
            return self.root if name in (self.cur, ".") else ""
        return self.root


def git(path, *args, timeout=20):
    try:
        r = subprocess.run(["git", "-C", path, *args], capture_output=True, encoding="utf-8", errors="surrogateescape", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


# ---------------------------------------------------------------- checks

def stale_scan(env, reg):
    """({module: {repo: commits}}, [not checked notes])."""
    stale, notes, cache = {}, [], {}
    for m in reg["modules"]:
        for o in m["owns"]:
            repo = o["repo"]
            path = env.repo_path(repo)
            if not path or not os.path.isdir(path):
                notes.append(f"{m['name']}: repo {repo} not reachable here (not checked)")
                continue
            sha = str(m["verified"].get(repo) or "")
            if not sha:
                notes.append(f"{m['name']}: no verified commit for {repo}")
                continue
            if not re.fullmatch(r"[0-9a-fA-F]{4,64}", sha):   # a value from the hub is data: never a git option
                notes.append(f"{m['name']}: verified value for {repo} is not a commit id (not checked)")
                continue
            key = (path, sha)
            if key not in cache:
                out = git(path, "log", "--name-only", "--format=%x1e%H", f"{sha}..HEAD")
                cache[key] = None if out is None else [[f for f in rec.split("\n")[1:] if f] for rec in out.split("\x1e") if rec.strip()]
            commits = cache[key]
            if commits is None:
                notes.append(f"{m['name']}: verified commit {sha[:8]} not found in {repo} (not checked)")
                continue
            n = sum(1 for files in commits if any(_matches(o["paths"], f) for f in files))
            if n:
                stale.setdefault(m["name"], {})[repo] = n
    return stale, notes


# An empty value, a bare "none", a rule, or a placeholder of templates/intent/spec.md left as it is. Anything else is
# reported: a delta reported once too often costs a look, a hidden one leaves the KB wrong.
NOTHING = re.compile(r"(?:\(?none\)?\.?|n/a|-+|<module: what changes>|<name: what changes>|<title>|<none, or the change>)?", re.I)


def _applied_value(v):
    """The value after `applied:` without markdown marks, quotes and a comment."""
    return _strip_comment(re.sub(r"[*_`]", "", v)).strip().strip("\"'").strip()


def delta_is_empty(body):
    """True when a KB delta names no change: every line, without its label, is empty, `none` or a placeholder."""
    for line in body.split("\n"):
        v = re.sub(r"[*_`]", "", line).strip()
        v = re.sub(r"^[-+]\s+", "", v)
        ap = re.match(r"applied\s*:(.*)", v, re.I)
        if ap and not _applied_value(ap.group(1)):
            continue   # with a value the line counts as content; open_delta then reads the value
        v = re.sub(r"^(?:cards|contracts|decisions|map)\s*:", "", v, flags=re.I).strip()
        if not NOTHING.fullmatch(v):
            return False
    return True


def open_delta(spec):
    """True when the text of a spec.md has a `## KB delta` that names a change and is not applied yet."""
    m = re.search(r"^##\s+KB delta\s*$(.*?)(?=^## |\Z)", spec, re.S | re.M)
    if not m:
        return False
    body = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)   # the template's note is not content
    if delta_is_empty(body):
        return False
    vals = re.findall(r"^\s*(?:[-+*][ \t]+)?[*_`]*applied[*_`]*[ \t]*:(.*)$", body, re.M | re.I)
    # one empty value is enough to be open: a content line may start with "Applied:" too
    return not vals or any(not _applied_value(v) for v in vals)


def delta_scan(env):
    """Intent IDs that are merged (or later) and carry a KB delta not yet applied."""
    out = []
    if not env.intents or not os.path.isdir(env.intents):
        return out
    for iid in sorted(os.listdir(env.intents)):
        im = os.path.join(env.intents, iid, "intent.md")
        sp = os.path.join(env.intents, iid, "spec.md")
        if not (os.path.isfile(im) and os.path.isfile(sp)):
            continue
        st = re.search(r"^status:\s*(\S+)", open(im, encoding="utf-8").read(), re.M)
        if not st or st.group(1).strip("\"'") not in DONE:
            continue
        if open_delta(open(sp, encoding="utf-8").read()):
            out.append(iid)
    return out


def unowned_scan(env, reg):
    """Paths no module owns and no ignore matches, as directories where a whole directory is unowned."""
    found, repos = [], sorted({o["repo"] for m in reg["modules"] for o in m["owns"]})
    for repo in repos:
        path = env.repo_path(repo)
        out = git(path, "ls-files") if path and os.path.isdir(path) else None
        if out is None:
            continue
        files = [f for f in out.split("\n") if f]
        bad = {f for f in files if not owners(reg, repo, f) and not ignored(reg, f)}
        total, badn = {}, {}
        for f in files:
            parts = f.split("/")
            for k in range(1, len(parts)):
                d = "/".join(parts[:k]) + "/"
                total[d] = total.get(d, 0) + 1
                if f in bad:
                    badn[d] = badn.get(d, 0) + 1
        shown = set()
        for f in sorted(bad):
            parts = f.split("/")
            best = f
            for k in range(1, len(parts)):
                d = "/".join(parts[:k]) + "/"
                if total[d] == badn.get(d, 0):
                    best = d
                    break
            shown.add(best)
        found += [f"{repo}:{p}" for p in sorted(shown)]
    return found


def double_owned(env, reg):
    out = []
    for repo in sorted({o["repo"] for m in reg["modules"] for o in m["owns"]}):
        path = env.repo_path(repo)
        lsf = git(path, "ls-files") if path and os.path.isdir(path) else None
        for f in (lsf or "").split("\n"):
            ow = owners(reg, repo, f) if f else []
            if len(ow) > 1:
                out.append(f"{repo}:{f} owned by {', '.join(ow)}")
                if len(out) >= 5:
                    return out
    return out


def find_cycle(reg):
    graph = {m["name"]: [d.get("module") for d in m["depends_on"] if d.get("module")] for m in reg["modules"]}
    state, stack = {}, []

    def visit(n):
        state[n] = 1
        stack.append(n)
        for d in graph.get(n, []):
            if d not in graph:
                continue
            if state.get(d) == 1:
                return stack[stack.index(d):] + [d]
            if d not in state:
                c = visit(d)
                if c:
                    return c
        stack.pop()
        state[n] = 2
        return None

    for n in graph:
        if n not in state:
            c = visit(n)
            if c:
                return c
    return None


def contracts(kbdir):
    out = {}
    d = os.path.join(kbdir, "contracts")
    if os.path.isdir(d):
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".md"):
                fm, err = front_matter(os.path.join(d, fn))
                out[fn[:-3]] = {"fm": fm or {}, "err": err}
    return out


def index_text(env, reg, stale=None, deltas=None):
    head = f"KB: {len(reg['modules'])} modules, " + (f"approved {reg['approved']}" if reg["approved"] else "NOT approved") + f", {reg['status']}"
    if stale:
        head += f", {len(stale)} stale ({', '.join(sorted(stale))})"
    if deltas:
        head += f", {len(deltas)} delta{'s' if len(deltas) > 1 else ''} to apply ({', '.join(deltas)})"
    lines = [head]
    for m in reg["modules"]:
        s = f"{m['name']}: {m['summary']}"
        if m["depends_on"]:
            s += "; depends on " + ", ".join(f"{d.get('module')} ({d.get('style') or 'sync'})" for d in m["depends_on"])
        if m["provides"]:
            s += "; provides " + ", ".join(m["provides"])
        lines.append(s)
    return "\n".join(lines)


def run_check(env, brief=False):
    reg, errors = read_registry(env.kb) if env.kb else ({"present": False, "modules": [], "approved": "", "status": "complete", "ignore": [], "scanned": []}, [])
    res = {"present": reg["present"], "modules": len(reg["modules"]), "approved": reg["approved"], "status": reg["status"],
           "errors": list(errors), "warnings": [], "stale": {}, "unowned": [], "deltas": [], "notes": []}
    if not reg["present"]:
        return reg, res
    e, w = res["errors"], res["warnings"]
    if errors:
        return reg, res
    if str(reg["version"]) != "1":
        e.append(f"modules.yml: version must be 1 (got {reg['version']!r})")
    if reg["modules"] and not reg["approved"]:
        e.append("map not approved: a lead's yes sets approved in modules.yml (/ship-kb discover)")
    if not reg["modules"]:
        w.append("registry has no modules yet (/ship-kb discover)")
    if reg["status"] == "partial":
        w.append("map is partial: a repo was not scanned (see scanned)")
    names = set()
    cdefs = contracts(env.kb)
    provided = {}
    entity_owner = {}
    for m in reg["modules"]:
        n = m["name"]
        if not NAME_RE.match(n):
            e.append(f"module name {n!r} is not kebab-case")
        if n in names:
            e.append(f"module {n} is defined twice")
        names.add(n)
        if not m["owns"]:
            w.append(f"module {n} owns no path (add owns, or it never matches a change)")
        for c in m["provides"]:
            provided.setdefault(c, []).append(n)
        for en in m["entities"]:
            if en in entity_owner:
                e.append(f"entity {en} has two owners: {entity_owner[en]} and {n}")
            entity_owner[en] = n
        if reg["approved"]:
            card = os.path.join(env.kb, "modules", n + ".md")
            if not os.path.isfile(card):
                e.append(f"card missing: modules/{n}.md")
            else:
                nl = len(open(card, encoding="utf-8").read().split("\n"))
                if nl > CARD_MAX_LINES:
                    w.append(f"card modules/{n}.md is oversized: {nl} lines (limit {CARD_MAX_LINES})")
    for m in reg["modules"]:
        for d in m["depends_on"]:
            if d.get("module") not in names:
                e.append(f"{m['name']} depends on unknown module {d.get('module')}")
            if d.get("style") not in (None, "", "sync", "async"):
                w.append(f"{m['name']}: depends_on style {d.get('style')!r} is not sync or async")
        for c in m["provides"] + [u.get("contract") for u in m["uses"] if u.get("contract")]:
            if reg["approved"] and c not in cdefs:
                e.append(f"contract missing: contracts/{c}.md")
    for c, info in cdefs.items():
        if info["err"]:
            e.append(f"contracts/{c}.md front matter: {info['err']}")
    cyc = find_cycle(reg)
    if cyc:
        e.append("dependency cycle: " + " -> ".join(cyc))
    if not brief:
        e += double_owned(env, reg)
    isz = len(index_text(env, reg).encode())
    if isz > INDEX_MAX_BYTES:
        w.append(f"index is oversized: {isz} bytes (limit {INDEX_MAX_BYTES})")
    res["stale"], res["notes"] = stale_scan(env, reg)
    for repo in sorted({o["repo"] for m in reg["modules"] for o in m["owns"]}):
        rp = env.repo_path(repo)
        if rp and os.path.isdir(rp) and git(rp, "rev-parse", "--git-dir") is None:
            res["notes"].append(f"repo {repo} at {rp} is not a git repo: ownership and staleness not checked")
    if res["stale"]:
        w.append("stale: " + "; ".join(f"{k} ({', '.join(f'{r} +{n}' for r, n in v.items())})" for k, v in sorted(res["stale"].items())))
    res["unowned"] = unowned_scan(env, reg) if not brief else []
    if res["unowned"]:
        w.append("unowned path: " + ", ".join(res["unowned"][:8]) + (f" (+{len(res['unowned']) - 8} more)" if len(res["unowned"]) > 8 else ""))
    res["deltas"] = delta_scan(env)
    if res["deltas"]:
        w.append("KB delta to apply: " + ", ".join(res["deltas"]) + " (/ship-kb refresh)")
    return reg, res


def brief(res):
    if not res["present"]:
        return "KB: no KB (kb/modules.yml missing)"
    parts = [f"{res['modules']} modules"]
    if res["modules"] and not res["approved"]:
        parts.append("map not approved")
    if res["status"] == "partial":
        parts.append("partial")
    if res["stale"]:
        parts.append(f"{len(res['stale'])} stale ({', '.join(sorted(res['stale']))})")
    if res["deltas"]:
        parts.append(f"{len(res['deltas'])} delta{'s' if len(res['deltas']) > 1 else ''} to apply ({', '.join(res['deltas'])})")
    if res["unowned"]:
        parts.append(f"{len(res['unowned'])} unowned path{'s' if len(res['unowned']) > 1 else ''}")
    if res["errors"]:
        parts.append(f"{len(res['errors'])} error{'s' if len(res['errors']) > 1 else ''}")
    return "KB: " + ", ".join(parts)


# ---------------------------------------------------------------- commands

def norm_path(env, p):
    p = p.replace("\\", "/")
    if os.path.isabs(p):
        rel = os.path.relpath(p, env.root)
        p = rel if not rel.startswith("..") else p
    return os.path.normpath(p).replace(os.sep, "/") if not p.startswith("/") else p


def split_path(env, arg):
    m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]+):(?![\\/])(.*)$", arg)
    if m and not arg.startswith(("/", ".")):
        return m.group(1), norm_path(env, m.group(2))
    return None, norm_path(env, arg)


def diff_files(env, base):
    if base.startswith("-"):
        print(f"kb.py: {base!r} is not a ref", file=sys.stderr)
        sys.exit(2)
    mb = (git(env.root, "merge-base", base, "HEAD") or "").strip()   # the change since it left BASE, not BASE's own movement
    out = git(env.root, "diff", "--name-only", mb or base)
    if out is None:
        print(f"kb.py: cannot diff against {base!r} in {env.root} (unknown ref, or not a git repo)", file=sys.stderr)
        sys.exit(2)
    out += git(env.root, "ls-files", "-o", "--exclude-standard") or ""
    return sorted({f for f in out.split("\n") if f})


def cmd_modules_of(env, reg, paths, as_json):
    res = []
    for a in paths:
        repo, p = split_path(env, a)
        if repo is None:
            repo = env.default_repo(reg)
        ow = owners(reg, repo, p)
        res.append({"path": f"{repo}:{p}", "modules": ow, "state": "owned" if ow else ("ignored" if ignored(reg, p) else "unowned")})
    if as_json:
        print(json.dumps(res, indent=1))
    else:
        for r in res:
            print(f"{r['path']} -> " + (", ".join(r["modules"]) if r["modules"] else f"({r['state']})"))


def cmd_impact(reg, mods, as_json):
    by = {m["name"]: m for m in reg["modules"]}
    unknown = [m for m in mods if m not in by]
    if unknown:
        print("unknown module: " + ", ".join(unknown), file=sys.stderr)
        return 1
    dependents, seen, todo = [], set(mods), list(mods)
    while todo:
        cur = todo.pop(0)
        for m in reg["modules"]:
            for d in m["depends_on"]:
                if d.get("module") == cur and m["name"] not in seen:
                    seen.add(m["name"])
                    dependents.append({"module": m["name"], "via": cur, "style": d.get("style") or "sync", "interaction": d.get("interaction") or ""})
                    todo.append(m["name"])
    consumers = []
    for mod in mods:
        for c in by[mod]["provides"]:
            for m in reg["modules"]:
                if m["name"] not in mods and any(u.get("contract") == c for u in m["uses"]):
                    consumers.append({"module": m["name"], "contract": c, "provider": mod})
    if as_json:
        print(json.dumps({"modules": mods, "dependents": dependents, "consumers": consumers}, indent=1))
    else:
        for d in dependents:
            print(f"dependent: {d['module']} depends on {d['via']} ({d['style']}{', ' + d['interaction'] if d['interaction'] else ''})")
        for c in consumers:
            print(f"consumer: {c['module']} uses {c['contract']} of {c['provider']}")
        if not dependents and not consumers:
            print("no dependents, no consumers")
    return 0


def cmd_contract_of(env, reg, paths, as_json):
    cdefs = contracts(env.kb)
    res = []
    for a in paths:
        repo, p = split_path(env, a)
        hits = []
        for c, info in cdefs.items():
            for d in _list_of(info["fm"].get("defined-in")):
                dr, _, dp = str(d).partition(":") if ":" in str(d) else (None, "", str(d))
                if (repo is None or dr in (None, repo)) and _matches([dp], p):
                    fm = info["fm"]
                    hits.append({"contract": c, "provider": str(fm.get("provider") or ""),
                                 "consumers": [str(x) for x in _list_of(fm.get("consumers"))]})
                    break
        res.append({"path": a, "contracts": hits})
    if as_json:
        print(json.dumps(res, indent=1))
    else:
        for r in res:
            print(f"{r['path']} -> " + (", ".join(f"{h['contract']} (provider {h['provider'] or '?'}; consumers {', '.join(h['consumers']) or '?'})" for h in r["contracts"]) or "(no contract)"))


def main():
    for stream in (sys.stdout, sys.stderr):   # a name the terminal encoding cannot show must not stop the work
        stream.reconfigure(errors="backslashreplace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["index", "check", "modules-of", "impact", "contract-of"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--dir", default=".")
    ap.add_argument("--kb")
    ap.add_argument("--repo", action="append", default=[])
    ap.add_argument("--intents")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--brief", action="store_true")
    ap.add_argument("--diff")
    a = ap.parse_args()
    if any("=" not in r for r in a.repo):
        ap.error("--repo takes NAME=PATH")
    env = Env(a.dir, a.kb, a.repo, a.intents)
    if a.cmd == "check":
        reg, res = run_check(env, a.brief)
        if a.json:
            print(json.dumps(res, indent=1))
        elif a.brief:
            print(brief(res))
        else:
            print(brief(res))
            for x in res["errors"]:
                print("error: " + x)
            for x in res["warnings"]:
                print("warning: " + x)
            for x in res["notes"]:
                print("note: " + x)
        return 1 if res["errors"] else 0
    reg, errors = read_registry(env.kb) if env.kb else (read_registry("/nonexistent")[0], [])
    if errors:
        print("error: " + "; ".join(errors), file=sys.stderr)
        return 1
    if not reg["present"]:
        print("KB: no KB (kb/modules.yml missing)")
        return 0
    if a.cmd == "index":
        stale, _ = stale_scan(env, reg)
        txt = index_text(env, reg, stale, delta_scan(env))
        print(json.dumps({"index": txt, "bytes": len(txt.encode())}) if a.json else txt)
        return 0
    if a.cmd == "modules-of":
        paths = diff_files(env, a.diff) if a.diff else a.args
        cmd_modules_of(env, reg, paths, a.json)
        return 0
    if a.cmd == "impact":
        return cmd_impact(reg, a.args, a.json)
    cmd_contract_of(env, reg, diff_files(env, a.diff) if a.diff else a.args, a.json)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        sys.exit(0)

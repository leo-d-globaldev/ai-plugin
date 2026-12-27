#!/usr/bin/env python3
"""Effective model, hub and QC settings of the GDV AI-KIT (CONVENTIONS section 1). Read-only; never fails a run.

  kit-config.py models [--rating easy|medium|hard] [--host claude|codex] [--dir DIR] [--json]
  kit-config.py hub [--dir DIR] [--json]     where the project hub is (CONVENTIONS section 2, The hub)
  kit-config.py qc [--dir DIR] [--json]      is test automation on, where the QC repo is, which tracker projects to search

qc prints automate (on|off), reason when off (class-c, off, no-qc-repo, is-hub, not-cloned), repo, cloned, project.
Keys qc-repo, qc-automate, tracker-project: team policy, read from the team file only.

Keys: model-easy, model-medium, model-hard (the session that builds), model-verify, model-review. Value MODEL/EFFORT;
either part may be left out (sonnet, /high); empty or "default" = inherit (the session's own). Per key: the personal
file (## AI-KIT me of CLAUDE.local.md, then AGENTS.local.md), then the team file (## AI-KIT of CLAUDE.md, then
AGENTS.md), then unset. A value with a bad shape is reported as a problem and skipped (the next level is used).
Exit code is always 0. --rating adds the line for that rating under the name "build"."""
import argparse, json, os, re, subprocess, sys

KEYS = ("model-easy", "model-medium", "model-hard", "model-verify", "model-review")
EFFORTS = {"claude": ("low", "medium", "high", "xhigh", "max"),
           # codex: names of ReasoningEffort in openai/codex (read from the source, not run); the model decides which it accepts
           "codex": ("none", "minimal", "low", "medium", "high", "xhigh", "max")}
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")


def section(path, head):
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return None
    m = re.search(r"^## " + re.escape(head) + r"[ \t]*$(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1) if m else None


def raw(body, key):
    m = re.search(r"^-[ \t]*" + re.escape(key) + r":[ \t]*([^\n#]*)", body or "", re.M)
    return m.group(1).strip() if m else None


def parse(value, host):
    """-> (model, effort, problem). Empty or default: (None, None, None)."""
    if value is None or value == "" or value.lower() == "default":
        return None, None, None
    model, _, effort = value.partition("/")
    model, effort = model.strip(), effort.strip()
    if model.lower() in ("", "default", "inherit"):
        model = ""
    if model and not MODEL_RE.match(model):
        return None, None, "model '%s' has an odd shape (letters, digits, . _ : - only)" % model
    if effort and effort not in EFFORTS[host]:
        return None, None, "effort '%s' is not one of %s" % (effort, "|".join(EFFORTS[host]))
    return model or None, effort or None, None


def levels(root):
    local, team = [], []
    for name in ("CLAUDE.local.md", "AGENTS.local.md"):
        b = section(os.path.join(root, name), "AI-KIT me")
        if b is not None:
            local.append((name, b))
    for name in ("CLAUDE.md", "AGENTS.md"):
        b = section(os.path.join(root, name), "AI-KIT")
        if b is not None:
            team.append((name, b))
    return local + team


def resolve(root, host):
    out, problems = {}, []
    lv = levels(root)
    for key in KEYS:
        out[key] = {"model": None, "effort": None, "source": "unset"}
        for src, body in lv:
            v = raw(body, key)
            if v is None:
                continue
            model, effort, bad = parse(v, host)
            if bad:
                problems.append("%s in %s: %s" % (key, src, bad))
                continue
            out[key] = {"model": model, "effort": effort, "source": src}
            break
    return out, problems


def fmt(e):
    if e["source"] == "unset" or not (e["model"] or e["effort"]):
        return "inherit" if e["source"] != "unset" else "unset"
    return "%s/%s" % (e["model"] or "", e["effort"] or "") if e["effort"] else e["model"]


def repos_of(hub_root):
    """The `## Repos` list of the hub CLAUDE.md: `- NAME: GIT_URL (path: ../NAME)`."""
    body = section(os.path.join(hub_root, "CLAUDE.md"), "Repos") or ""
    out = []
    for m in re.finditer(r"^-[ \t]*([A-Za-z0-9][A-Za-z0-9._-]*):[ \t]*(\S+)(?:[ \t]*\(path:[ \t]*([^)]+)\))?", body, re.M):
        name, url, path = m.group(1), m.group(2), (m.group(3) or "../" + m.group(1)).strip()
        out.append({"name": name, "url": url, "path": path})
    return out


def url_key(url):
    """host/group/name of a git URL, for comparing an origin with a `## Repos` entry."""
    u = re.sub(r"\.git$", "", url.strip().rstrip("/"))
    u = re.sub(r"^[a-z+]+://", "", u)
    u = re.sub(r"^[^@/]+@", "", u).replace(":", "/", 1) if "@" in u or re.match(r"^[^/]+:[^/]", u) else u
    u = re.sub(r"^[^@/]+@", "", u)
    return u.lower()


def hub_info(d):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import ledger as L  # noqa: E402
    root = L.main_root(os.path.abspath(d))
    h = L.hub(root)
    info = {"kind": h["kind"], "code_root": root, "root": h["work"], "intent_home": h["intent_home"], "kb": h["kb"],
            "worklog": h["worklog"], "present": False, "remote": False, "writable": False, "repo_name": ".", "repos": []}
    if h["kind"] in ("none", "legacy"):
        info["root"] = info["kb"] = info["worklog"] = ""
        return info
    info["present"] = L.has_worktree(root)
    info["remote"] = bool(info["present"] and L.has_remote(root))
    info["writable"] = bool(info["present"] and os.access(h["work"], os.W_OK))
    if h["kind"] == "repo":
        repos = repos_of(h["work"])
        origin = subprocess.run(["git", "-C", root, "remote", "get-url", "origin"], capture_output=True, encoding="utf-8", errors="surrogateescape").stdout.strip()
        name = os.path.basename(root)
        if origin:
            for r in repos:
                if url_key(r["url"]) == url_key(origin):
                    name = r["name"]
                    break
        info["repo_name"] = name
        for r in repos:
            r["cloned"] = os.path.isdir(os.path.normpath(os.path.join(root, r["path"]))) or os.path.normpath(root) == os.path.normpath(os.path.join(root, r["path"]))
        info["repos"] = repos
    return info


def qc_info(d):
    """Automation is on when the project has a cloned QC repo and nobody turned it off. Test code never goes to the hub."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import ledger as L  # noqa: E402
    root = L.main_root(os.path.abspath(d))
    body = section(os.path.join(root, "CLAUDE.md"), "AI-KIT")
    if body is None:
        body = section(os.path.join(root, "AGENTS.md"), "AI-KIT") or ""
    info = {"automate": "off", "reason": "", "repo": "", "cloned": False, "problems": [],
            "project": [x for x in re.split(r"[,\s]+", raw(body, "tracker-project") or "") if x]}
    value = re.split(r"\s+\(", raw(body, "qc-repo") or "", maxsplit=1)[0].strip().strip("`\"'")
    if value:
        if re.match(r"^([a-z+]+://|[^/\s]+@[^/\s]+:)", value):   # a git URL alone: the usual place next to this repo
            value = "../" + re.sub(r"\.git$", "", value.rstrip("/")).replace(":", "/").rsplit("/", 1)[-1]
        info["repo"] = os.path.normpath(os.path.join(root, os.path.expanduser(value)))
        info["cloned"] = os.path.exists(os.path.join(info["repo"], ".git"))
    auto = (raw(body, "qc-automate") or "").strip("`\"'").lower() or "on"
    if auto not in ("on", "off"):
        info["problems"].append("qc-automate '%s' is not on|off (read as on)" % auto)
    h = L.hub(root)
    hubs = {os.path.realpath(os.path.join(root, L.DIR))}
    if h["kind"] == "repo":
        hubs.add(os.path.realpath(h["gitroot"]))
    if (raw(body, "data-class") or "").upper() == "C":
        info["reason"] = "class-c"
    elif auto == "off":
        info["reason"] = "off"
    elif not value:
        info["reason"] = "no-qc-repo"
    elif os.path.realpath(info["repo"]) in hubs:
        info["reason"] = "is-hub"
    elif not info["cloned"]:
        info["reason"] = "not-cloned"
    else:
        info["automate"] = "on"
    return info


def main():
    for stream in (sys.stdout, sys.stderr):   # a name the terminal encoding cannot show must not stop the work
        stream.reconfigure(errors="backslashreplace")
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["models", "hub", "qc"])
    ap.add_argument("--rating", choices=["easy", "medium", "hard"])
    ap.add_argument("--host", choices=["claude", "codex"], default=None, help="default: codex when worklog_codex.py is next to this file (the Codex package), else claude")
    ap.add_argument("--dir", default=".")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.cmd == "qc":
        try:
            info = qc_info(a.dir)
        except Exception as e:  # noqa: BLE001  never break a run
            info = {"automate": "off", "reason": "unreadable", "repo": "", "cloned": False, "project": [], "problems": ["could not read config: %s" % e]}
        if a.json:
            print(json.dumps(info, indent=1))
        else:
            print("automate: %s%s" % (info["automate"], " (%s)" % info["reason"] if info["reason"] else ""))
            print("repo: %s%s" % (info["repo"] or "none", " (not cloned)" if info["repo"] and not info["cloned"] else ""))
            print("project: %s" % (", ".join(info["project"]) or "none"))
            for p in info["problems"]:
                print("problem: " + p)
        return 0
    if a.cmd == "hub":
        try:
            info = hub_info(a.dir)
        except Exception as e:  # noqa: BLE001  never break a run
            info = {"kind": "none", "problem": "could not read config: %s" % e}
        if a.json:
            print(json.dumps(info, indent=1))
        else:
            for k, v in info.items():
                if k != "repos":
                    print("%s: %s" % (k, v))
            for r in info.get("repos", []):
                print("repo: %s %s %s%s" % (r["name"], r["url"], r["path"], "" if r.get("cloned") else " (not cloned)"))
        return 0
    if not a.host:
        a.host = "codex" if os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "worklog_codex.py")) else "claude"
    try:
        res, problems = resolve(os.path.abspath(a.dir), a.host)
    except Exception as e:  # noqa: BLE001  never break a run
        res, problems = {k: {"model": None, "effort": None, "source": "unset"} for k in KEYS}, ["could not read config: %s" % e]
    if a.rating:
        res["build"] = res["model-" + a.rating]
    if a.json:
        print(json.dumps({"values": res, "problems": problems}, indent=1))
        return 0
    for k, e in res.items():
        src = "" if e["source"] == "unset" else " (from %s)" % e["source"]
        print("%s: %s%s" % (k, fmt(e), src))
    for p in problems:
        print("problem: " + p)
    return 0


if __name__ == "__main__":
    sys.exit(main())

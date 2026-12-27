#!/usr/bin/env python3
"""Intent graph (GDV AI-KIT): how the intents of a project relate, as graph.json and one self-contained graph.html.

  intent-graph.py                  print a summary and the problems (writes nothing)
  intent-graph.py --write          write <intent-home>/graph.json and <intent-home>/graph.html
  intent-graph.py --check          exit 1 when graph.json is missing or its intents, links or problems differ from
                                   the intent folders (git-derived parts: times, modules, metrics are left out)
  intent-graph.py --home PATH      the intent home (default: from the AI-KIT section of CLAUDE.md)
  intent-graph.py --depth N        path components that make a module (default 1: the top-level folder)

Derived, never edited by hand: the nodes are the front matter of <intent-home>/*/intent.md (id, title, status,
owner, repos, parent, depends-on, relates), links.md (branch, review), the work log (runs, tokens), and git
(merge time, lead time, the files that commits naming the ID changed). Edges: parent, depends-on, relates.
Modules: the top-level folders those commits changed; two modules are linked when one intent changed both.
An ID named in parent, depends-on or relates that has no intent folder is reported (problems, a dashed node on the
page), never dropped. Output is deterministic (no timestamp): two runs on the same files give the same bytes.
Class C stops. A class B project: the file holds intent titles, do not publish it outside the team.
No third-party packages.
"""
import argparse, glob, json, os, re, statistics, subprocess, sys
from datetime import timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ledger as L   # noqa: E402
import kb as KB       # noqa: E402
import metrics as M  # noqa: E402

STATUSES = ["draft", "approved", "specified", "planned", "building", "review", "merged", "testing", "done"]
EDGE_KEYS = (("parent", "parent"), ("depends-on", "depends-on"), ("relates", "relates"))
HOTSPOT_MIN = 3     # intents that changed one module before it is a hotspot
STUCK_DAYS = 7      # days with no activity before an open intent is stuck (counted to as_of, not the clock)
COMMON_SHARE = 60   # % of intents: a module changed by at least this share (and COMMON_MIN) is common
COMMON_MIN = 3
COMMON_FILES = 2    # ... and only this many files per intent on average (README, version, changelog bookkeeping)


def git(repo, *args):
    return M.git(repo, *args)


def front(path):
    """Front matter of an intent.md as a dict; lists become lists of strings."""
    try:
        text = open(path, encoding="utf-8").read(20000)
    except OSError:
        return {}
    m = re.match(r"---\s*\r?\n(.*?)\r?\n---", text, re.S)
    out, last = {}, None
    for line in (m.group(1).splitlines() if m else []):
        item = re.match(r"^\s+-\s+(.*)$", line)
        if item and last and (out.get(last) == "" or isinstance(out.get(last), list)):
            if out[last] == "":
                out[last] = []
            v = item.group(1).strip().strip("\"'")
            if v:
                out[last].append(v)
            continue
        k = re.match(r"^([A-Za-z-]+):\s*(.*)$", line)
        if not k:
            continue
        last = k.group(1)
        v = k.group(2).strip()
        if v[:1] in ('"', "'"):
            q = v[0]
            end = v.find(q, 1)
            v = v[1:end] if end > 0 else v[1:]
        else:
            v = re.split(r"\s+#", v, 1)[0].strip()
        if v.startswith("[") and v.endswith("]"):
            out[k.group(1)] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip().strip("\"'")]
        else:
            out[k.group(1)] = v
    return out


def as_list(v):
    if isinstance(v, list):
        return v
    return [x.strip() for x in re.split(r"[,\s]+", v or "") if x.strip()]


def title_of(path, fm):
    if fm.get("title"):
        return fm["title"]
    try:
        for line in open(path, encoding="utf-8"):
            if line.startswith("# "):
                return line[2:].strip()
    except OSError:
        pass
    return ""


def links_info(path):
    branch, review = "", ""
    try:
        for line in open(path, encoding="utf-8"):
            m = re.search(r"branch:\s*([^\s·]+)", line)
            if m:
                branch = m.group(1)
            m = re.search(r"review:\s*(.+)$", line)
            if m:
                review = m.group(1).strip()
    except OSError:
        pass
    return branch, review


def module_of(path, depth):
    parts = path.split("/")
    return "/".join(parts[:depth]) if len(parts) > depth else "(root)"


def intent_files(root, iid, skip):
    """Files changed by commits whose message names iid as a whole word (all branches, not the ledger)."""
    out = git(root, "-c", "core.quotepath=off", "log", "--exclude=refs/heads/ai/ledger",
              "--exclude=refs/remotes/*/ai/ledger", "--all", "--fixed-strings", "--grep", iid,
              "--format=%x1e%B%x1f", "--name-only")
    word = re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(iid) + r"(?![A-Za-z0-9_-])")
    files = set()
    for rec in out.split("\x1e"):
        msg, _, names = rec.partition("\x1f")
        if word.search(msg):
            # a commit of intent and .ai files only (docs(ID): intent, work log) says nothing about the code
            files |= {f for f in names.splitlines() if f.strip() and not any(f == s or f.startswith(s + "/") for s in skip)}
    return files


def plan_files(root, d):
    """Paths in backticks in plan.md that exist in the repo: the planned modules of an intent with no commit yet."""
    try:
        text = open(os.path.join(d, "plan.md"), encoding="utf-8").read()
    except OSError:
        return set()
    out = set()
    for p in re.findall(r"`([^`\s]+)`", text):
        p = p.strip("/")
        if "/" in p and not p.startswith(("http", "$", "-", "..")) and os.path.exists(os.path.join(root, p)):
            out.add(p)
    return out


def kb_context(root):
    """The approved KB registry of the project (modules.yml on the hub), or None: modules then come from the folders."""
    try:
        env = KB.Env(root)
        if not env.kb:
            return None
        reg, err = KB.read_registry(env.kb)
        if err or not reg["present"] or not reg["modules"] or not reg["approved"]:
            return None
        return {"env": env, "reg": reg, "repo": env.default_repo(reg)}
    except Exception:  # noqa: BLE001  the graph never fails because of the KB
        return None


def kb_modules(ctx, root, iid, files, declared):
    """({module: files}, from): the files of the intent's commits assigned to the KB modules that own them (a path no
    module owns counts under (unowned), an ignored path under nothing), plus the modules the intent declares."""
    reg, env = ctx["reg"], ctx["env"]
    by_repo = {ctx["repo"]: set(files)}
    for name in sorted({o["repo"] for m in reg["modules"] for o in m["owns"]} - {ctx["repo"]}):
        path = env.repo_path(name)
        if path and os.path.isdir(path) and os.path.realpath(path) != os.path.realpath(root):
            by_repo[name] = intent_files(path, iid, [])
    mods = {}
    for repo, fs in by_repo.items():
        for f in fs:
            ow = KB.owners(reg, repo, f)
            if ow:
                for m in ow:
                    mods[m] = mods.get(m, 0) + 1
            elif not KB.ignored(reg, f):
                mods["(unowned)"] = mods.get("(unowned)", 0) + 1
    names = {m["name"] for m in reg["modules"]}
    mfrom = "git" if mods else ""
    for d in declared:
        if d in names and d not in mods:
            mods[d] = 1
            mfrom = mfrom or "declared"
    return dict(sorted(mods.items())), mfrom


def to_modules(files, depth):
    mods = {}
    for f in files:
        k = module_of(f, depth)
        mods[k] = mods.get(k, 0) + 1
    return dict(sorted(mods.items()))


def history(d):
    """[(status, time)] from the git log of intent.md, oldest first."""
    out = git(d, "log", "--reverse", "--format=\x1eT%cI", "-p", "--", "intent.md")
    hist, t = [], ""
    for line in out.split("\n"):  # not splitlines(): it splits on \x1e too
        if line.startswith("\x1eT"):
            t = line[2:].strip()
        else:
            m = re.match(r"^\+status:\s*([A-Za-z-]+)", line)
            if m and t and (not hist or hist[-1][0] != m.group(1)):
                hist.append((m.group(1), utc(t)))
    return hist


Z = "%Y-%m-%dT%H:%M:%SZ"


def utc(t):
    """ISO time (string or datetime) as 'YYYY-MM-DDTHH:MM:SSZ' in UTC; '' when empty."""
    if not t:
        return ""
    d = M.ts(t) if isinstance(t, str) else t
    return d.astimezone(timezone.utc).strftime(Z)


def find_cycle(nodes, edges):
    """One dependency cycle as a list of IDs (over parent and depends-on), or None."""
    adj = {}
    for e in edges:
        if e["type"] in ("parent", "depends-on"):
            adj.setdefault(e["from"], []).append(e["to"])
    state, stack = {}, []

    def visit(n):
        state[n] = 1
        stack.append(n)
        for m in sorted(adj.get(n, [])):
            if state.get(m) == 1:
                return stack[stack.index(m):] + [m]
            if state.get(m) is None:
                c = visit(m)
                if c:
                    return c
        stack.pop()
        state[n] = 2
        return None
    for n in sorted(nodes):
        if state.get(n) is None:
            c = visit(n)
            if c:
                return c
    return None


def build(root, home, depth, lref):
    repo_rel = os.path.relpath(home, root)
    skip = [repo_rel, ".ai", ".ai-ledger"] if not repo_rel.startswith("..") else [".ai", ".ai-ledger"]
    kbc = kb_context(root)
    ids = {}
    for f in sorted(glob.glob(os.path.join(glob.escape(home), "*", "intent.md"))):
        ids[os.path.basename(os.path.dirname(f))] = f
    created = {}
    if lref:
        created.update(M.intent_created(L.hub(root)["gitroot"], lref, "intent"))
    else:
        created.update(M.intent_created(home))
    merged_at = {}
    for t, i in sorted(M.merges(root, None)):
        merged_at.setdefault(i, t)
    records = M.worklog([root])
    if lref:
        have = {(r["id"], r["ended"], r["skill"], r.get("session")) for r in records}
        records += [r for r in M.ledger_worklog(L.hub(root)["gitroot"], lref) if (r["id"], r["ended"], r["skill"], r.get("session")) not in have]
    records.sort(key=lambda r: (r["ended"], r["id"], r["skill"]))
    rw_idx, _, _ = M.rework_runs(records)

    nodes, edges, problems, ghosts = {}, [], [], set()
    for iid, f in ids.items():
        fm = front(f)
        d = os.path.dirname(f)
        if fm.get("id") and fm["id"] != iid:
            problems.append(f"{iid}: front matter id is {fm['id']}, the folder is {iid}")
        status = fm.get("status") or "draft"
        if status not in STATUSES:
            problems.append(f"{iid}: status {status} is not one of {', '.join(STATUSES)}")
        branch, review = links_info(os.path.join(d, "links.md"))
        runs = [(n, r) for n, r in enumerate(records) if r["id"] == iid]
        first = next((r.get("outcome") for _, r in runs if r["skill"] == "ship-review"), None)
        files = intent_files(root, iid, skip)
        mfrom = "git" if files else ""
        if not files:
            files = {p for p in plan_files(root, d) if not any(p == s or p.startswith(s + "/") for s in skip)}
            mfrom = "plan" if files else ""
        t_merge = merged_at.get(iid)
        lead = None
        if t_merge and iid in created and t_merge > created[iid]:
            lead = round((t_merge - created[iid]).total_seconds() / 3600, 1)
        hist = history(d)
        if not hist or hist[-1][0] != status:
            hist.append((status, ""))  # current status, not committed yet
        t_created = min([t for t in [utc(created.get(iid))] + [h[1] for h in hist[:1]] +
                         [utc(r["started"]) for _, r in runs if r.get("started")] if t], default="")
        acts = [t for _, t in hist if t] + [utc(r["ended"]) for _, r in runs if r.get("ended")] + [utc(t_merge)]
        kmods, kfrom = kb_modules(kbc, root, iid, files, as_list(fm.get("modules"))) if kbc else ({}, "")
        nodes[iid] = {
            "id": iid, "title": title_of(f, fm), "status": status,
            "owner": fm.get("owner", ""), "repos": as_list(fm.get("repos")), "source": fm.get("source", ""),
            "ticket": fm.get("ticket", ""), "approved": fm.get("approved", ""),
            "path": os.path.relpath(f, root), "branch": branch, "review": review,
            "files": [n for n in ("spec", "plan", "tests", "links") if os.path.isfile(os.path.join(d, n + ".md"))],
            "modules": kmods if kbc else to_modules(files, depth), "modules_from": (kfrom or mfrom) if kbc else mfrom,
            "created": t_created, "last_activity": max([a for a in acts if a], default=t_created),
            "history": [{"status": s, "at": t} for s, t in hist],
            "stages": stages(runs),
            "merged_at": utc(t_merge),
            "metrics": {
                "runs": len(runs), "rework_runs": sum(1 for n, _ in runs if n in rw_idx),
                "tokens": sum(M.run_tokens(r) for _, r in runs),
                "active_h": round(sum(float(r.get("active_s") or 0) for _, r in runs) / 3600, 2),
                "first_review": {"done": "no-important", "gate": "important"}.get(first, "") if first else "",
                "lead_h": lead,
            },
        }
        for key, typ in EDGE_KEYS:
            for to in sorted(set(as_list(fm.get(key)))):
                edges.append({"from": iid, "to": to, "type": typ})
    for e in edges:
        if e["to"] not in nodes:
            ghosts.add(e["to"])
            problems.append(f"{e['from']}: {e['type']} names {e['to']}, which has no intent folder")
    for g in sorted(ghosts):
        nodes[g] = {"id": g, "title": "(unknown intent)", "status": "unknown", "owner": "", "repos": [], "source": "",
                    "ticket": "", "approved": "", "path": "", "branch": "", "review": "", "files": [], "modules": {},
                    "modules_from": "", "created": "", "last_activity": "", "history": [], "stages": {},
                    "merged_at": "", "metrics": {"runs": 0, "rework_runs": 0, "tokens": 0, "active_h": 0,
                                                 "first_review": "", "lead_h": None}, "ghost": True}
    cyc = find_cycle(nodes, edges)
    if cyc:
        problems.append("cycle: " + " -> ".join(cyc))
    edges.sort(key=lambda e: (e["from"], e["to"], e["type"]))

    # modules: nodes = modules; common = touched by most intents with a file or two each (README, version), not a link
    real = [n for n in nodes.values() if not n.get("ghost")]
    with_mods = [n for n in real if n["modules"]]
    mnodes, medges = {}, {}
    for n in sorted(with_mods, key=lambda n: n["id"]):
        ms = sorted(n["modules"])
        for m in ms:
            c = mnodes.setdefault(m, {"id": m, "intents": [], "files": 0})
            c["intents"].append(n["id"])
            c["files"] += n["modules"][m]
        for a in range(len(ms)):
            for b in range(a + 1, len(ms)):
                medges.setdefault((ms[a], ms[b]), []).append(n["id"])
    if kbc:
        stale, _ = KB.stale_scan(kbc["env"], kbc["reg"])
        for m in kbc["reg"]["modules"]:
            c = mnodes.setdefault(m["name"], {"id": m["name"], "intents": [], "files": 0})
            c.update({"summary": m["summary"], "owner": m["owner"], "kb": True,
                      "stale": sum(stale.get(m["name"], {}).values())})
        kb_deps = sorted(({"from": m["name"], "to": d.get("module"), "style": d.get("style") or "sync"}
                          for m in kbc["reg"]["modules"] for d in m["depends_on"] if d.get("module")),
                         key=lambda e: (e["from"], e["to"]))
    else:
        kb_deps = []
    common_n = max(COMMON_MIN, -(-COMMON_SHARE * len(with_mods) // 100))
    for m in mnodes.values():
        m["common"] = len(with_mods) >= COMMON_MIN and len(m["intents"]) >= common_n \
            and m["files"] <= COMMON_FILES * len(m["intents"])
    module_edges = [{"from": a, "to": b, "weight": len(v), "intents": v} for (a, b), v in sorted(medges.items())]

    # shared: two intents that changed the same (not common) module
    declared = {frozenset((e["from"], e["to"])) for e in edges}
    shared = []
    ws = sorted(with_mods, key=lambda n: n["id"])
    for i in range(len(ws)):
        for j in range(i + 1, len(ws)):
            a, b = ws[i], ws[j]
            both = sorted(m for m in set(a["modules"]) & set(b["modules"]) if not mnodes[m]["common"])
            if both:
                shared.append({"from": a["id"], "to": b["id"], "modules": both,
                               "weight": sum(min(a["modules"][m], b["modules"][m]) for m in both),
                               "declared": frozenset((a["id"], b["id"])) in declared})

    # metrics (same definitions as scripts/metrics.py, over all time)
    by_status = {s: sum(1 for n in real if n["status"] == s) for s in STATUSES}
    by_status["unknown"] = sum(1 for n in real if n["status"] not in STATUSES)
    lead = [n["metrics"]["lead_h"] for n in real if n["metrics"]["lead_h"] is not None]
    firsts = {}
    for r in records:
        if r["skill"] == "ship-review":
            firsts.setdefault(r["id"], r.get("outcome"))
    _, rework, built = M.rework_runs(records)
    builds = built | rework
    wl_ids = {r["id"] for r in records}
    merged_ids = {i for i in merged_at if i in nodes} & wl_ids
    mtok = sum(M.run_tokens(r) for r in records if r["id"] in merged_ids)
    stage_tokens = {}
    for n in real:
        for k, v in n["stages"].items():
            stage_tokens[k] = stage_tokens.get(k, 0) + v["tokens"]
    metrics = {
        "intents": len(real), "by_status": by_status,
        "open": sum(1 for n in real if n["status"] not in ("merged", "testing", "done")),
        "merged_in_git": len([i for i in merged_at if i in nodes]),
        "lead_median_h": round(statistics.median(lead), 1) if lead else None,
        "lead_p85_h": round(M.pct(lead, 0.85), 1) if lead else None,
        "first_pass_review": round(sum(1 for v in firsts.values() if v == "done") / len(firsts), 2) if firsts else None,
        "rework_rate": round(len(rework) / len(builds), 2) if builds else None,
        "tokens_total": sum(n["metrics"]["tokens"] for n in real),
        "tokens_per_merged": round(mtok / len(merged_ids)) if merged_ids and mtok else None,
        "tokens_by_stage": dict(sorted(stage_tokens.items())),
        "active_h_total": round(sum(n["metrics"]["active_h"] for n in real), 2),
        "runs_total": sum(n["metrics"]["runs"] for n in real),
    }
    as_of = max([n["last_activity"] for n in real if n["last_activity"]], default="")
    return {
        "version": 2, "intent_home": repo_rel, "module_depth": depth, "as_of": as_of,
        "nodes": [nodes[k] for k in sorted(nodes)], "edges": edges, "shared": shared,
        "modules": {"nodes": [mnodes[k] for k in sorted(mnodes)], "edges": module_edges, "deps": kb_deps}, "kb": bool(kbc),
        "metrics": metrics, "insights": insights(real, mnodes, shared, metrics, as_of),
        "problems": sorted(set(problems)),
    }


def stages(runs):
    """skill -> runs, tokens, active hours, outcomes of the work-log records of one intent."""
    out = {}
    for _, r in runs:
        k = r["skill"].replace("ship-", "")
        s = out.setdefault(k, {"runs": 0, "tokens": 0, "active_h": 0.0, "gates": 0})
        s["runs"] += 1
        s["tokens"] += M.run_tokens(r)
        s["active_h"] = round(s["active_h"] + float(r.get("active_s") or 0) / 3600, 2)
        s["gates"] += 1 if r.get("outcome") in ("gate", "failed", "blocked") else 0
    return dict(sorted(out.items()))


def days(a, b):
    return (M.ts(b) - M.ts(a)).total_seconds() / 86400 if a and b else 0


def insights(real, mnodes, shared, metrics, as_of):
    """What a lead reads to see what to improve. Each line: kind, level (act, watch, info), the IDs it is about,
    text (the finding, with its numbers) and suggest (the action it leads to; cmd = a command to run, when one fits)."""
    out = []

    def add(kind, level, ids, text, suggest, cmd="", **kw):
        out.append(dict(kind=kind, level=level, ids=ids, text=text, suggest=suggest, cmd=cmd, **kw))

    open_s = ("approved", "specified", "planned", "building", "review")
    for m in sorted(mnodes.values(), key=lambda m: (-len(m["intents"]), m["id"])):
        if len(m["intents"]) >= HOTSPOT_MIN and not m["common"]:
            openi = [i for i in m["intents"] if next(n for n in real if n["id"] == i)["status"] in open_s]
            add("hotspot", "watch", m["intents"],
                f"Module {m['id']} was changed by {len(m['intents'])} intents ({m['files']} files); "
                f"{len(openi)} of them are still open.",
                f"Add a project check for {m['id']} to REVIEW.md, test the open intents on it together "
                "(one regression run), and name one person who knows the module. Many small intents on one "
                "module: consider a spec that designs it once.",
                f"/ship-test --plan {openi[0]}" if openi else "", module=m["id"])
    for n in sorted(real, key=lambda n: n["last_activity"]):
        idle = days(n["last_activity"], as_of)
        if n["status"] in open_s and idle >= STUCK_DAYS:
            if n["status"] == "review":
                s, c = (f"Finish the review: run the review on branch {n['branch'] or 'of the intent'}, then push and "
                        "open the MR; or, if the work is no longer wanted, ask the PO to drop it."), f"/ship-review {n['id']}"
            elif n["status"] == "building":
                s, c = "Continue the build or hand it to someone else (change owner:); a branch idle this long drifts from main.", f"/ship-build {n['id']}"
            else:
                s, c = (f"Approved but not started: plan it, or ask the PO whether it is still wanted "
                        f"({'owner ' + n['owner'] if n['owner'] else 'no owner set'})."), f"/ship-build {n['id']}"
            add("stuck", "act", [n["id"]], f"{n['id']} has been in {n['status']} with no activity for {idle:.0f} days.", s, c)
    for n in sorted(real, key=lambda n: (-n["metrics"]["rework_runs"], n["id"])):
        m = n["metrics"]
        if m["rework_runs"] or m["first_review"] == "important":
            why = []
            if m["rework_runs"]:
                why.append(f"{m['rework_runs']} rework runs of {m['runs']}")
            if m["first_review"] == "important":
                why.append("the first review found an important issue")
            heavy = m["rework_runs"] >= 3
            add("rework", "act" if heavy else "watch", [n["id"]],
                f"{n['id']}: " + ", ".join(why) + f" ({tok(m['tokens'])} tokens).",
                ("Read its reviews (reviews/ in the intent folder) and the rework runs: turn each recurring finding into an acceptance "
                 "line in the intent or a REVIEW.md project check. " if heavy else
                 "Check whether the review finding was a gap in the plan or the acceptance, and add it so the next "
                 "intent does not repeat it. ")
                + ("Split the intent if it covers several changes; rate it hard so the plan names its risks."
                   if heavy else ""))
    for s in shared:
        if not s["declared"]:
            add("hidden-link", "info", [s["from"], s["to"]],
                f"{s['from']} and {s['to']} both changed {', '.join(s['modules'])} but neither names the other.",
                f"If one needs the other, add depends-on; if they only touch the same area, add relates: "
                f"[{s['to']}] to the front matter of {s['from']}. Either way, test them together.",
                f"relates: [{s['to']}]")
    for n in real:
        if not n["modules"] and n["status"] not in ("draft", "approved"):
            add("no-data", "info", [n["id"]],
                f"{n['id']} is {n['status']} but no commit names its ID and plan.md names no path: its modules are unknown.",
                "Put the intent ID in commit messages (the kit's format: feat(ID): TITLE), or list the files in plan.md.")
        if not n["metrics"]["runs"] and n["status"] not in ("draft",):
            add("no-data", "info", [n["id"]], f"{n['id']} has no work-log record: its time and tokens are not counted.",
                "Run its next step through a ship-* skill (they start and stop the work log), or set worklog: remind.")
    fp = metrics["first_pass_review"]
    if fp is not None and fp < 0.5:
        add("process", "act", [], f"Only {round(fp * 100)}% of intents passed their first review.",
            "Collect the Important findings of the reviews/ folders of the intents; a kind that comes back twice becomes a REVIEW.md "
            "project check, and the build runs the verifier on it before review. Track this number weekly.")
    rr = metrics["rework_rate"]
    if rr is not None and rr >= 0.3:
        add("process", "act", [], f"Rework rate {round(rr * 100)}%: that share of build runs redo work already reviewed or tested.",
            "Spend more on the plan than on the fix: plans of medium and hard intents name risks and proof, "
            "and a stronger model for planning (model-hard in CLAUDE.md) usually costs less than rework.")
    if metrics["merged_in_git"] == 0 and metrics["intents"]:
        add("process", "info", [], "No merge on the main branch names an intent ID, so lead time cannot be measured.",
            "Put the ID in the MR/PR title (it becomes the merge commit subject) or in the squash commit.")
    return out

def tok(n):
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{round(n / 1e3)}k" if n >= 1e3 else str(n)


def stable(g):
    """The part of the graph that comes from the intent folders alone (front matter, files present, links.md)."""
    keys = ("id", "title", "status", "owner", "repos", "source", "ticket", "approved", "path", "branch", "review", "files")
    return {"nodes": [{k: n.get(k) for k in keys} for n in g.get("nodes", [])], "edges": g.get("edges"),
            "problems": g.get("problems"), "version": g.get("version")}


def render(graph):
    data = json.dumps(graph, sort_keys=True, indent=1, ensure_ascii=False)
    page = HTML.replace("/*DATA*/null", data.replace("</", "<\\/").replace("<!--", "<\\u0021--"))
    return data + "\n", page


def resolve(args):
    top = M.git(os.getcwd(), "rev-parse", "--show-toplevel").strip() or os.getcwd()
    root = L.main_root(top) if L.enabled(L.main_root(top)) else top
    kit = L.kit(root) or {}
    lref = None
    if (kit.get("data-class") or "").strip().upper() == "C":
        return root, None, None, True
    if L.enabled(root):
        lref = L.ref(root)
    home = args.home or L.hub(root)["intent_home"]
    return root, os.path.normpath(home), lref, False


def main():
    for stream in (sys.stdout, sys.stderr):   # a name the terminal encoding cannot show must not stop the work
        stream.reconfigure(errors="backslashreplace")
    ap = argparse.ArgumentParser(description="Intent graph")
    ap.add_argument("--home")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--depth", type=int, default=1)
    a = ap.parse_args()
    root, home, lref, class_c = resolve(a)
    if class_c:
        print("intent-graph: data class C, nothing done")
        return 0
    if not os.path.isdir(home):
        print(f"intent-graph: intent home {home} not found", file=sys.stderr)
        return 2
    graph = build(root, home, max(1, a.depth), lref)
    js, page = render(graph)
    jp, hp = os.path.join(home, "graph.json"), os.path.join(home, "graph.html")
    for p in graph["problems"]:
        print(f"intent-graph: problem: {p}", file=sys.stderr)
    if a.check:
        # Only what the intent files say: committing the graph moves git (times, modules, as_of), and that part is
        # refreshed by the next --write; a check on it would fail after every intent commit.
        try:
            same = stable(json.load(open(jp, encoding="utf-8"))) == stable(graph) and os.path.isfile(hp)
        except (OSError, ValueError):
            same = False
        print("intent-graph: up to date" if same else "intent-graph: stale or missing: run intent-graph.py --write")
        return 0 if same else 1
    if a.write:
        for p, text in ((jp, js), (hp, page)):
            try:
                if not os.path.isfile(p) or open(p, encoding="utf-8").read() != text:
                    with open(p, "w", encoding="utf-8") as fh:
                        fh.write(text)
            except OSError as e:
                print(f"intent-graph: cannot write {p}: {e}", file=sys.stderr)
                return 2
        print(f"intent-graph: wrote {os.path.relpath(jp, root)} and {os.path.relpath(hp, root)}")
    m = graph["metrics"]
    print(f"intent-graph: {m['intents']} intents, {len(graph['edges'])} edges, {len(graph['modules']['nodes'])} modules, "
          f"{len(graph['problems'])} problems")
    return 0


HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Intent map</title>
<style>
:root{--hh:88px;--bg:#f4f7fc;--panel:#ffffff;--ink:#1f2740;--mute:#5d6a85;--faint:#e9eef8;--line:#d9e1f0;--accent:#3b82f6;--accent-soft:#e1edff;--on:#16203a;
--shadow:0 1px 2px rgba(43,45,66,.05),0 8px 24px rgba(43,45,66,.06);--pop:0 24px 60px rgba(43,45,66,.22);
--act:#e8737a;--watch:#e9a84c;--info:#6f9ef2;
--draft:#d3d9e8;--approved:#ffe27a;--specified:#ffc86b;--planned:#b8b5ff;--building:#7cc4ff;--review:#5aa0ff;--merged:#5fe0a0;--testing:#62e0d4;--done:#34c98a;--unknown:#ff8f8f;
--m0:#4fd1c5;--m1:#5aa9ff;--m2:#5fdc9a;--m3:#ffd25a;--m4:#a29bfe;--m5:#b6e35a;--m6:#8be0ff;--m7:#9aa9c9}
@media (prefers-color-scheme:dark){:root{--bg:#17181f;--panel:#20222c;--ink:#ecebf3;--mute:#a3a5b8;--faint:#2a2c38;--line:#343747;--accent:#7fb2ff;--accent-soft:#1f3254;
--shadow:0 1px 2px rgba(0,0,0,.4),0 8px 24px rgba(0,0,0,.3);--pop:0 24px 60px rgba(0,0,0,.6);--act:#f08a90;--watch:#f0bb68;--info:#8fb3f5}}
*{box-sizing:border-box}[hidden]{display:none!important}
body,.k,.row,.chap,.dlg,svg text,.todo,details.grp,.fact,.ins{-webkit-user-select:text;user-select:text}svg text{cursor:text}.n,.tl-row{cursor:pointer}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 Inter,system-ui,-apple-system,"Segoe UI",sans-serif;-webkit-font-smoothing:antialiased}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}.muted{color:var(--mute)}.small{font-size:12.5px}
h3{font-size:11px;margin:18px 0 8px;text-transform:uppercase;letter-spacing:.08em;color:var(--mute);font-weight:650}
.top{position:sticky;top:0;z-index:20;display:flex;align-items:center;gap:8px 14px;flex-wrap:wrap;padding:10px 28px 10px;background:color-mix(in srgb,var(--bg) 85%,transparent);backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
.top h1{margin:0;font-size:17px;font-weight:700;letter-spacing:-.02em;display:flex;align-items:center;gap:10px}
.logo{display:inline-grid;place-items:center;width:28px;height:28px;border-radius:9px;background:linear-gradient(135deg,var(--m0),var(--m1));color:var(--on);font-size:13px}
.chips{display:flex;flex-wrap:wrap;gap:6px}.hchip{background:var(--faint);border-radius:99px;padding:1px 10px;font-size:11.5px;color:var(--mute)}
.nav{margin-left:auto;display:flex;gap:4px}.nav a{font-size:12.5px;padding:4px 10px;border-radius:99px;color:var(--mute);cursor:pointer;text-decoration:none}.nav a.on{background:var(--accent-soft);color:var(--accent);font-weight:600}
.hk{flex-basis:100%;display:flex;gap:18px;flex-wrap:wrap}.hk button{font:inherit;display:inline-flex;align-items:baseline;gap:5px;padding:0;border:0;border-bottom:2px solid transparent;background:none;color:var(--ink);cursor:pointer}
.hk button b{font-size:14px;font-weight:750;font-variant-numeric:tabular-nums;color:var(--c)}.hk button span{font-size:12px;color:var(--mute)}.hk button:hover{border-bottom-color:var(--c)}.hk button.z b{color:var(--mute)}
.flash{animation:flash 1.4s}@keyframes flash{0%,60%{box-shadow:0 0 0 3px var(--accent)}}
html{scroll-padding-top:var(--hh);scroll-behavior:smooth}
.story{display:grid;grid-template-columns:minmax(340px,5fr) 7fr;gap:36px;max-width:1500px;margin:0 auto;padding:0 28px}
.chap{min-height:calc(100vh - var(--hh) - 190px);padding:48px 0 40px;opacity:.55;transition:opacity .3s}.chap:last-child{min-height:calc(100vh - var(--hh))}.chap.on{opacity:1}
.chap .num{display:inline-block;font-size:12px;font-weight:700;letter-spacing:.08em;color:var(--accent);background:var(--accent-soft);border-radius:99px;padding:2px 12px}
.chap h2{font-size:30px;line-height:1.15;letter-spacing:-.025em;margin:12px 0 10px;font-weight:750}
.lead{font-size:16px;color:var(--mute);margin:0 0 20px}.lead b{color:var(--ink)}
.bigs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-bottom:16px}
.k{background:var(--panel);border-radius:16px;padding:14px 16px;box-shadow:var(--shadow);cursor:help;border-top:5px solid var(--c,var(--m0))}
.k b{display:block;font-size:28px;font-weight:750;letter-spacing:-.03em;line-height:1.15;font-variant-numeric:tabular-nums}.k span{font-size:12px;color:var(--mute)}.k.warn b{color:var(--act)}
.wide{background:var(--panel);border-radius:16px;padding:14px 16px;box-shadow:var(--shadow);margin-bottom:12px}.wide>span{font-size:12px;color:var(--mute);font-weight:600}
.bar{display:flex;height:14px;border-radius:99px;overflow:hidden;background:var(--faint);gap:2px;margin:8px 0 8px}.bar i{display:block;height:100%;cursor:help;min-width:4px}
.keys{display:flex;flex-wrap:wrap;gap:2px 12px;font-size:11.5px;color:var(--mute)}.keys i{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:5px}
.rows{background:var(--panel);border-radius:16px;box-shadow:var(--shadow);padding:6px 4px}.row{display:flex;gap:10px;align-items:center;padding:7px 12px;font-size:13px;border-radius:10px}.row:hover{background:var(--faint)}.row .muted{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
details.grp{background:var(--panel);border-radius:16px;box-shadow:var(--shadow);padding:10px 14px;margin-bottom:10px}details.grp summary{cursor:pointer;font-weight:650;font-size:14px;display:flex;align-items:center;gap:8px;list-style:none}details.grp summary::-webkit-details-marker{display:none}
details.grp summary::after{content:"+";margin-left:auto;color:var(--mute);font-weight:400}details.grp[open] summary::after{content:"−"}
.todo{display:grid;grid-template-columns:22px 1fr;gap:8px;background:var(--panel);border-radius:14px;box-shadow:var(--shadow);padding:12px 14px;margin-bottom:10px;font-size:13.5px;border-left:5px solid var(--lv)}
.todo.act{--lv:var(--act)}.todo.watch{--lv:var(--watch)}.todo.info{--lv:var(--info)}.todo input{margin-top:4px;accent-color:var(--accent)}.todo.done{opacity:.45;text-decoration:line-through}
.todo code{font-size:11.5px;background:var(--accent-soft);padding:1px 7px;border-radius:6px;cursor:copy}
.stage{position:sticky;top:calc(var(--hh) + 8px);height:calc(100vh - var(--hh) - 28px);margin:20px 0;background:var(--panel);border-radius:24px;box-shadow:var(--shadow);padding:18px 22px;display:flex;flex-direction:column;min-width:0}
.shead{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.shead b{font-size:15px}
.tabs{display:inline-flex;background:var(--faint);border-radius:99px;padding:3px;margin-left:auto}
.tabs button{font:inherit;font-size:12.5px;font-weight:600;padding:4px 14px;border:0;border-radius:99px;background:transparent;color:var(--mute);cursor:pointer}.tabs button.on{background:var(--panel);color:var(--accent);box-shadow:0 1px 3px rgba(43,45,66,.15)}
.sw{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--mute);cursor:pointer;user-select:none}
.sw input{appearance:none;width:30px;height:17px;border-radius:99px;background:var(--line);position:relative;cursor:pointer;margin:0}.sw input::after{content:"";position:absolute;top:2px;left:2px;width:13px;height:13px;border-radius:50%;background:#fff;transition:left .15s}.sw input:checked{background:var(--accent)}.sw input:checked::after{left:15px}
.sub{color:var(--mute);font-size:12.5px;margin:6px 0 6px}
.legend{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:11.5px;color:var(--mute);margin-bottom:8px}.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px}
.view{flex:1;min-height:0;overflow:auto}svg{display:block;width:100%;height:auto}#map{height:100%;min-height:320px}
#problems{padding:10px 14px;margin:12px 0 0;border-radius:12px;background:color-mix(in srgb,var(--unknown) 30%,var(--panel));display:none}
.n{cursor:pointer}.n text{fill:var(--ink)}.n:focus{outline:none}.n:focus-visible rect.box{stroke:var(--accent);stroke-width:2}
.n rect.box{fill:var(--panel);stroke:var(--line);transition:stroke .12s}.n:hover rect.box{stroke:var(--accent)}.n.sel rect.box{stroke:var(--accent);stroke-width:2.2}
.n.intent rect.box{filter:drop-shadow(0 2px 5px rgba(21,23,43,.1))}
.lk{fill:none;opacity:.34;transition:opacity .12s}.lk.common{stroke-dasharray:3 4;opacity:.16}
.dec{fill:none;stroke:var(--ink);stroke-width:1.8}.dec.depends-on{stroke-dasharray:6 4}.dec.relates{stroke-dasharray:2 4}
svg.focus .n,svg.focus .lk,svg.focus .dec{opacity:.12}svg.focus .on{opacity:1}svg.focus .lk.on{opacity:.85}
.tl-row{cursor:pointer}.tl-row:hover rect.bg{fill:var(--accent-soft)}.tl-row.sel rect.bg{fill:var(--accent-soft)}
.idle{stroke:var(--mute);stroke-dasharray:2 3}
.ins{padding:10px 12px;margin-top:8px;border-radius:10px;background:color-mix(in srgb,var(--lv) 8%,var(--panel));border:1px solid color-mix(in srgb,var(--lv) 25%,var(--line));border-left:4px solid var(--lv)}
.ins.act{--lv:var(--act)}.ins.watch{--lv:var(--watch)}.ins.info{--lv:var(--info)}
.tag{display:inline-block;font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:var(--lv);margin-bottom:2px}
.bd{display:inline-block;padding:0 9px;border-radius:99px;font-size:11px;font-weight:650;margin:0 6px 4px 0;color:#fff}
.bd.act{background:var(--act)}.bd.watch{background:var(--watch)}.bd.info{background:var(--info)}
a.lnk{color:var(--accent);cursor:pointer;font-weight:600;text-decoration:none;border-bottom:1px dashed currentColor}a.lnk:hover{border-bottom-style:solid}
.sug{margin-top:6px;padding:6px 9px;border-radius:8px;background:var(--accent-soft);color:var(--ink)}
.sug code{font-size:11px;background:var(--panel);padding:1px 6px;border-radius:5px;cursor:copy;border:1px solid var(--line)}
.pill{display:inline-block;padding:1px 10px;border-radius:99px;color:#fff;font-size:11.5px;font-weight:650;letter-spacing:.02em}
.chip{display:inline-flex;align-items:center;gap:6px;padding:2px 10px;border-radius:99px;font-size:12px;border:1px solid color-mix(in srgb,var(--c,var(--accent)) 45%,var(--line));background:color-mix(in srgb,var(--c,var(--accent)) 10%,var(--panel));margin:0 6px 6px 0}
.chip i{width:7px;height:7px;border-radius:50%;background:var(--c,var(--accent))}.chip.go{cursor:pointer}.chip.go:hover{border-color:var(--c,var(--accent))}.chip small{color:var(--mute)}
table{border-collapse:collapse;width:100%;font-size:12px;font-variant-numeric:tabular-nums}td,th{padding:4px 6px;text-align:right;border-bottom:1px solid var(--faint)}td:first-child,th:first-child{text-align:left}th{color:var(--mute);font-weight:600}
#mx{overflow:auto}#mx table{width:100%;table-layout:fixed;border-collapse:separate;border-spacing:3px}#mx th,#mx td{border:0;padding:0;text-align:center}
#mx th.c{padding:4px 2px 6px;font-weight:650;cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:12px;vertical-align:bottom}#mx th.c.cm{color:var(--mute);font-weight:400}
#mx th.r{overflow:hidden;text-overflow:ellipsis;text-align:left;padding:2px 10px 2px 0;white-space:nowrap;cursor:pointer;font-weight:500;font-size:12px}#mx th.r i{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:8px}
#mx td.v{height:34px;border-radius:7px;cursor:pointer;font-variant-numeric:tabular-nums;background:var(--faint);font-size:12px;font-weight:600}#mx td.t{width:48px;color:var(--mute);padding:0 6px;font-size:11px}
#mx .hl{outline:2px solid var(--accent);outline-offset:1px}#mx tr.dim th.r{opacity:.4}
#tip{position:fixed;z-index:50;pointer-events:none;max-width:320px;background:#15172b;color:#f2f3fb;border-radius:10px;padding:8px 11px;font-size:12px;line-height:1.45;box-shadow:0 10px 30px rgba(0,0,0,.35);border:1px solid rgba(255,255,255,.12)}
#tip b{display:block;font-size:12.5px}#tip .d{opacity:.7}#tip .pill{font-size:10.5px;padding:0 8px}
#ov{position:fixed;inset:0;z-index:40;background:rgba(15,16,32,.5);backdrop-filter:blur(3px);display:flex;align-items:center;justify-content:center;padding:20px;animation:fade .15s}
.dlg{position:relative;width:min(640px,100%);max-height:calc(100vh - 40px);overflow:auto;background:var(--panel);border-radius:18px;box-shadow:var(--pop);padding:24px 26px 22px;animation:rise .18s}
@keyframes fade{from{opacity:0}}@keyframes rise{from{opacity:0;transform:translateY(10px) scale(.98)}}
#close{position:absolute;right:14px;top:12px;width:30px;height:30px;border-radius:50%;border:0;background:var(--faint);color:var(--ink);font-size:18px;line-height:1;cursor:pointer}#close:hover{background:var(--accent-soft)}
.dlg h2{font-size:20px;letter-spacing:-.02em;margin:8px 34px 2px 0}
.ph{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.ph code{font-size:11.5px;color:var(--mute)}
.facts{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:8px;margin-top:14px}
.fact{background:var(--faint);border-radius:10px;padding:7px 10px;min-width:0}.fact span{display:block;font-size:10.5px;text-transform:uppercase;letter-spacing:.06em;color:var(--mute)}.fact b{display:block;font-weight:600;font-size:13px;overflow-wrap:anywhere}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}.stat{text-align:center;border:1px solid var(--line);border-radius:10px;padding:6px}.stat b{display:block;font-size:18px}.stat span{font-size:11px;color:var(--mute)}
.steps{position:relative;margin:0;padding:0 0 0 18px;list-style:none;border-left:2px solid var(--line)}.steps li{position:relative;padding:2px 0 8px 10px;font-size:12px}
.steps li::before{content:"";position:absolute;left:-26px;top:5px;width:10px;height:10px;border-radius:50%;background:var(--c);border:2px solid var(--panel)}
.pill,.bd{color:var(--on)}.lk{opacity:.7}.lk.common{opacity:.3}svg.focus .lk.on{opacity:1}
.n rect.box{stroke:var(--line)}.ins{background:var(--panel)}
@media (max-width:640px){#mx{padding:0 44px 0 0}#mx th.c{height:90px;overflow:visible;padding:0}#mx th.c span{display:inline-block;transform:rotate(-55deg);transform-origin:left bottom;margin-left:10px}#mx th:first-child{width:44%!important}#mx th.r{font-size:11px;padding-right:4px}#mx th.c:last-child,#mx td.t{width:34px!important}}
@media (max-width:980px){.top{padding:8px 16px;gap:6px 10px}.chips{flex-wrap:nowrap}.hchip{white-space:nowrap}.hk{gap:14px}.story{padding:0 16px}.story{display:block}.stage{position:relative;top:0;height:70vh}.chap{min-height:auto;padding:40px 0;opacity:1}.nav{display:none}}
</style></head><body>
<header class="top"><h1><span class="logo">◆</span>Intent map</h1><div class="chips" id="sub"></div><nav class="nav" id="nav"></nav><div class="hk" id="hk"></div></header>
<div class="story"><div id="chaps"></div>
<div><div class="stage"><div class="shead"><b id="stitle">System map</b><label class="sw" id="cmwrap"><input type="checkbox" id="common"> common modules</label>
<span class="tabs"><button id="v-map" class="on">Map</button><button id="v-mx">Matrix</button><button id="v-tl">Timeline</button></span></div>
<p class="sub" id="mapsub"></p><div class="legend" id="legend"></div>
<div class="view"><svg id="map" role="img" aria-label="Intents and modules"></svg><div id="mx" hidden></div><svg id="tl" role="img" aria-label="Timeline" hidden></svg></div><div id="problems"></div></div></div></div>
<div id="tip" role="tooltip" hidden></div>
<div id="ov" hidden><div class="dlg" role="dialog" aria-modal="true" aria-label="Details"><button id="close" aria-label="Close">×</button><div id="panel"></div></div></div>
<script>
const G=/*DATA*/null;
const NS="http://www.w3.org/2000/svg",$=id=>document.getElementById(id);
const ST=["draft","approved","specified","planned","building","review","merged","testing","done"];
const OPEN=["approved","specified","planned","building","review"];
function el(t,a,k){const e=document.createElement(t);for(const x in a||{})e.setAttribute(x,a[x]);(k||[]).forEach(c=>e.append(c));return e}
function sv(t,a,k){const e=document.createElementNS(NS,t);for(const x in a||{})e.setAttribute(x,a[x]);(k||[]).forEach(c=>e.append(c));return e}
const col=s=>"var(--"+(ST.includes(s)?s:"unknown")+")";
const tok=n=>n>=1e6?(n/1e6).toFixed(1)+"M":n>=1e3?Math.round(n/1e3)+"k":String(n);
const pct=v=>v==null?"n/a":Math.round(v*100)+"%";
const hrs=v=>v==null?"n/a":v>=48?(v/24).toFixed(1)+"d":v+"h";
const day=s=>s?s.slice(0,10):"";
const T=s=>s?Date.parse(s):NaN;
function trunc(s,n){return s.length>n?s.slice(0,n-1)+"…":s}
const NODES=G.nodes,BY=Object.fromEntries(NODES.map(n=>[n.id,n])),M=G.metrics;
const MODS=G.modules.nodes.map(m=>m.id).sort(),MBY=Object.fromEntries(G.modules.nodes.map(m=>[m.id,m]));
const mcol=id=>MBY[id]&&MBY[id].common?"var(--draft)":"var(--m"+(MODS.indexOf(id)%8)+")";
let sel=null,showCommon=false,view="map";

// tooltip: fn returns the lines (strings or nodes); the box follows the pointer and also opens on keyboard focus
const TIP=$("tip");
function pos(x,y){TIP.style.left="0px";TIP.style.top="0px";const w=TIP.offsetWidth,h=TIP.offsetHeight;
 TIP.style.left=Math.max(8,Math.min(x,innerWidth-w-8))+"px";TIP.style.top=Math.max(8,y+h>innerHeight-8?y-h-30:y)+"px"}
function tip(node,fn){const show=e=>{const c=fn();if(!c||!c.length)return;TIP.replaceChildren(...c.map((x,i)=>x instanceof Node?x:el("div",{class:i?"d":""},i?[x]:[el("b",{},[x])])));TIP.hidden=false;return e};
 node.addEventListener("mouseenter",e=>{show(e);pos(e.clientX+14,e.clientY+16)});
 node.addEventListener("mousemove",e=>{if(!TIP.hidden)pos(e.clientX+14,e.clientY+16)});
 node.addEventListener("mouseleave",()=>{TIP.hidden=true});
 node.addEventListener("focus",()=>{show();const r=node.getBoundingClientRect();pos(r.left+8,r.bottom+6)});
 node.addEventListener("blur",()=>{TIP.hidden=true});return node}
const ago=n=>n.last_activity?"last activity "+day(n.last_activity):"no activity yet";

// header, numbers
[["updated "+(G.as_of?day(G.as_of).split("-").reverse().map((x,i)=>i==2?x.slice(2):x).join("."):"n/a"),"Data up to "+(day(G.as_of)||"n/a")],["home","Intent home: "+G.intent_home]].forEach(([t,d])=>{const c=el("span",{class:"hchip"},[t]);tip(c,()=>[d]);$("sub").append(c)});
const KP=[["Intents",M.intents,0,"var(--m0)","Intent folders in this intent home."],["Open",M.open,0,"var(--m1)","Intents from approved to review: work still in flight."],
 ["Merged (git)",M.merged_in_git,0,"var(--merged)","Intents whose ID appears in a merge commit message."],
 ["Lead time median",hrs(M.lead_median_h),0,"var(--m1)","Median time from an intent being created to its merge."],["Lead time p85",hrs(M.lead_p85_h),0,"var(--m1)","85% of merged intents were faster than this."],
 ["First-pass review",pct(M.first_pass_review),M.first_pass_review!=null&&M.first_pass_review<.5,"var(--m2)","Share of reviews with no Important finding the first time. Low means reviews often send work back."],
 ["Rework rate",pct(M.rework_rate),M.rework_rate!=null&&M.rework_rate>=.3,"var(--m3)","Share of build runs that came after a review with Important findings."],
 ["AI tokens",tok(M.tokens_total),0,"var(--m5)","Tokens used by all recorded skill runs."],["Tokens / merged",M.tokens_per_merged==null?"n/a":tok(M.tokens_per_merged),0,"var(--m5)","AI tokens spent per merged intent."],
 ["Modules",G.modules.nodes.length,0,"var(--m2)",G.kb?"Semantic modules of the KB (kb/modules.yml), assigned from the files that commits naming an intent ID changed.":"Top-level folders changed by commits that name an intent ID."],["Skill runs",M.runs_total,0,"var(--m4)","Skill runs recorded in the work log."],["Active time",M.active_h_total+"h",0,"var(--m4)","Time the work log counts as active work."]];
const KD=Object.fromEntries(KP.map(k=>[k[0],k]));
function big(name){const [l,v,w,c,d]=KD[name];const k=el("div",{class:"k"+(w?" warn":""),tabindex:"0"},[el("b",{},[String(v)]),el("span",{},[l])]);k.style.setProperty("--c",c);tip(k,()=>[l,d]);return k}
function stack(title,parts,total){const b=el("div",{class:"bar"}),k=el("div",{class:"keys"});
 parts.filter(p=>p[1]).forEach(([n,v,c])=>{const i=el("i");i.style.width=(100*v/total)+"%";i.style.background=c;tip(i,()=>[n,Math.round(100*v/total)+"% of the total"]);b.append(i);const s=el("i");s.style.background=c;k.append(el("span",{},[s,n]))});
 return el("div",{class:"wide"},[el("span",{},[title]),b,k])}
const bs=Object.entries(M.by_status).filter(([,v])=>v);
const SC=["--m0","--m1","--m2","--m3","--m4","--m5","--m6","--m7"];
const tbs=Object.entries(M.tokens_by_stage||{}).filter(([,v])=>v).sort((a,b)=>b[1]-a[1]);
if(G.problems.length){const p=$("problems");p.style.display="block";p.append(el("b",{},["Problems: "]),...G.problems.map(x=>el("div",{},[x])))}
function legend(){const l=$("legend");l.replaceChildren();
 if(view==="mx"){l.append(el("span",{},["Cell = files an intent changed in a module. Darker = more. Click a row or column to open its details."]));return}
 ST.forEach(s=>{const i=el("i");i.style.background=col(s);l.append(el("span",{},[i,s]))});
 if(view==="map"){const i=el("i");i.style.background="var(--draft)";l.append(el("span",{},[i,"common module"]))}}

// system map
function neighbours(id){return G.shared.filter(s=>s.from===id||s.to===id).map(s=>({id:s.from===id?s.to:s.from,modules:s.modules,declared:s.declared}))}
function visMods(){return G.modules.nodes.filter(m=>showCommon||!m.common).slice().sort((a,b)=>b.intents.length-a.intents.length||a.id.localeCompare(b.id))}
function intentTip(n){const l=[n.id,el("div",{},[pill(n.status)]),n.title||""];l.push((n.owner?"owner "+n.owner+" · ":"")+Object.keys(n.modules).length+" modules · "+ago(n));l.push("click for details");return l}
function drawMap(){const svg=$("map");svg.replaceChildren();
 const mods=visMods();
 const ins=NODES.slice().sort((a,b)=>(a.created||"z").localeCompare(b.created||"z")||a.id.localeCompare(b.id));
 const W=980,RH=54,IW=360,MW=210,MX=W-MW-10,IX=44,H=Math.max(ins.length,mods.length)*RH+20;
 svg.setAttribute("viewBox","0 0 "+W+" "+H);
 const iy={},my={};ins.forEach((n,i)=>iy[n.id]=10+i*RH+RH/2);
 const off=(ins.length-mods.length)*RH/2;mods.forEach((m,i)=>my[m.id]=10+Math.max(0,off)+i*RH+RH/2);
 const fmax=Math.max(1,...NODES.flatMap(n=>Object.values(n.modules)));
 const gl=sv("g"),gd=sv("g"),gn=sv("g");svg.append(gl,gd,gn);
 const hi=new Set();if(sel){hi.add("i:"+sel.id);
  if(sel.kind==="i"){Object.keys(BY[sel.id].modules).forEach(m=>hi.add("m:"+m));neighbours(sel.id).forEach(x=>hi.add("i:"+x.id));G.edges.forEach(e=>{if(e.from===sel.id||e.to===sel.id){hi.add("i:"+e.from);hi.add("i:"+e.to)}})}
  else{hi.clear();hi.add("m:"+sel.id);(MBY[sel.id]||{intents:[]}).intents.forEach(i=>hi.add("i:"+i))}}
 svg.classList.toggle("focus",!!sel);
 ins.forEach(n=>Object.entries(n.modules).forEach(([m,f])=>{if(my[m]==null)return;const x1=IX+IW,y1=iy[n.id],x2=MX,y2=my[m],cx=(x1+x2)/2;
  const on=sel&&(sel.kind==="i"?sel.id===n.id:sel.id===m);
  const p=sv("path",{d:`M${x1},${y1} C${cx},${y1} ${cx},${y2} ${x2},${y2}`,class:"lk"+((MBY[m]||{}).common?" common":"")+(on?" on":""),"stroke-width":String(1.5+6*Math.sqrt(f/fmax))});
  p.style.stroke=mcol(m);tip(p,()=>[n.id+" → "+m,f+" files changed"+(n.modules_from==="plan"?" (planned, not committed yet)":"")]);gl.append(p)}));
 G.edges.forEach(e=>{if(iy[e.from]==null||iy[e.to]==null)return;const y1=iy[e.from],y2=iy[e.to],bend=IX-14-Math.min(30,Math.abs(y2-y1)/4);
  gd.append(tip(sv("path",{d:`M${IX},${y1} C${bend},${y1} ${bend},${y2} ${IX},${y2}`,class:"dec "+e.type+(sel&&(hi.has("i:"+e.from)&&hi.has("i:"+e.to))?" on":""),"marker-end":"url(#ar)"}),()=>[e.from+" "+e.type+" "+e.to,"declared in the intent front matter"]))});
 svg.append(sv("defs",{},[sv("marker",{id:"ar",viewBox:"0 0 10 10",refX:"9",refY:"5",markerWidth:"6",markerHeight:"6",orient:"auto-start-reverse"},[sv("path",{d:"M0 0L10 5L0 10z",fill:"currentColor"})])]));
 ins.forEach(n=>{const y=iy[n.id],sw=n.status.length*6.4+16,g=sv("g",{class:"n intent"+(hi.has("i:"+n.id)?" on":"")+(sel&&sel.kind==="i"&&sel.id===n.id?" sel":""),transform:`translate(${IX},${y-22})`,tabindex:"0",role:"button","aria-label":n.id},[
  sv("rect",{class:"box",width:IW,height:44,rx:11}),sv("rect",{x:0,y:0,width:6,height:44,rx:3,fill:col(n.status)}),
  sv("text",{x:18,y:19,"font-size":"12","font-weight":"650"},[trunc(n.id,34)]),
  sv("text",{x:18,y:35,"font-size":"11",fill:"var(--mute)"},[trunc(n.title||"",50)]),
  sv("rect",{x:IW-sw-10,y:7,width:sw,height:18,rx:9,fill:col(n.status)}),
  sv("text",{x:IW-10-sw/2,y:20,"font-size":"10.5","font-weight":"650","text-anchor":"middle",fill:"var(--on)"},[n.status])]);
  if(n.ghost)g.firstChild.setAttribute("stroke-dasharray","4 3");
  tip(g,()=>intentTip(n));pickable(g,()=>pick("i",n.id));gn.append(g)});
 mods.forEach(m=>{const y=my[m.id],c=mcol(m.id),g=sv("g",{class:"n"+(hi.has("m:"+m.id)?" on":"")+(sel&&sel.kind==="m"&&sel.id===m.id?" sel":""),transform:`translate(${MX},${y-17})`,tabindex:"0",role:"button","aria-label":"module "+m.id},[
  sv("rect",{class:"box",width:MW,height:34,rx:17}),sv("circle",{cx:17,cy:17,r:5,fill:c}),
  sv("text",{x:30,y:21,"font-size":"12","font-weight":"650"},[trunc(m.id,16)]),
  sv("text",{x:MW-14,y:21,"font-size":"11","text-anchor":"end",fill:"var(--mute)"},[m.intents.length+" · "+m.files+"f"])]);
  g.firstChild.style.stroke="color-mix(in srgb, "+c+" 55%, var(--line))";g.firstChild.style.fill="color-mix(in srgb, "+c+" 9%, var(--panel))";
  tip(g,()=>["Module "+m.id,m.intents.length+" intents · "+m.files+" files"+(m.common?" · common: changed by most intents, so it is not a link":""),"click for details"]);pickable(g,()=>pick("m",m.id));gn.append(g)});
 if(!mods.length)gn.append(sv("text",{x:MX,y:30,"font-size":"12",fill:"var(--mute)"},["No module yet: no commit names an intent ID."]))}
function drawMx(){const box=$("mx");box.replaceChildren();
 const mods=visMods();
 const ins=NODES.filter(n=>!n.ghost).slice().sort((a,b)=>(a.created||"z").localeCompare(b.created||"z")||a.id.localeCompare(b.id));
 if(!mods.length){box.append(el("p",{class:"muted small"},["No module yet: no commit names an intent ID."]));return}
 const fmax=Math.max(1,...ins.flatMap(n=>mods.map(m=>n.modules[m.id]||0)));
 const t=el("table"),hr=el("tr",{},[el("th",{style:"width:36%"})]);
 mods.forEach(m=>{const th=el("th",{class:"c"+(m.common?" cm":"")+(sel&&sel.kind==="m"&&sel.id===m.id?" hl":""),tabindex:"0"},[el("span",{},[m.id])]);th.style.color=mcol(m.id);tip(th,()=>["Module "+m.id,m.intents.length+" intents · "+m.files+" files"+(m.common?" · common":"")]);pickable(th,()=>pick("m",m.id));hr.append(th)});
 hr.append(el("th",{class:"c cm",style:"width:48px"},[el("span",{},["files"])]));t.append(hr);
 const nb=sel&&sel.kind==="i"?new Set([sel.id,...neighbours(sel.id).map(x=>x.id)]):null;
 ins.forEach(n=>{const tr=el("tr",{class:nb&&!nb.has(n.id)?"dim":""}),i=el("i");i.style.background=col(n.status);
  const th=el("th",{class:"r"+(sel&&sel.kind==="i"&&sel.id===n.id?" hl":""),tabindex:"0"},[i,trunc(n.id,34)]);tip(th,()=>intentTip(n));pickable(th,()=>pick("i",n.id));tr.append(th);
  let tot=0;mods.forEach(m=>{const v=n.modules[m.id]||0;tot+=v;const td=el("td",{class:"v"},[v?String(v):""]);
   tip(td,()=>[n.id+" × "+m.id,v+" files"+(n.modules_from==="plan"&&v?" (planned)":"")]);
   if(v){const a=.35+.65*Math.sqrt(v/fmax);td.style.background="color-mix(in srgb, "+mcol(m.id)+" "+Math.round(a*100)+"%, var(--panel))";td.style.color="var(--on)"}
   if(sel&&((sel.kind==="m"&&sel.id===m.id)||(sel.kind==="i"&&sel.id===n.id))&&v)td.classList.add("hl");
   pickable(td,()=>pick("i",n.id));tr.append(td)});
  tr.append(el("td",{class:"t"},[String(tot)]));t.append(tr)});
 const fr=el("tr",{},[el("th",{class:"r muted"},["intents"])]);mods.forEach(m=>fr.append(el("td",{class:"t"},[String(m.intents.length)])));fr.append(el("td"));t.append(fr);
 box.append(t)}
const SUBS={map:"Intents on the left, the modules their commits changed on the right. Hover for a summary, click for details.",mx:"Files each intent changed in each module. Rows by creation date, columns by number of intents.",tl:"Each bar runs from creation to the last activity, coloured by status; a dotted tail is idle time up to the last event in the data."};
function setView(v){view=v;$("map").toggleAttribute("hidden",v!=="map");$("mx").toggleAttribute("hidden",v!=="mx");$("tl").toggleAttribute("hidden",v!=="tl");$("cmwrap").toggleAttribute("hidden",v==="tl");
 [["map","v-map"],["mx","v-mx"],["tl","v-tl"]].forEach(([k,id])=>$(id).className=v===k?"on":"");$("mapsub").textContent=SUBS[v];$("stitle").textContent=TITLES[v];redraw()}
function redraw(){TIP.hidden=true;legend();view==="map"?drawMap():view==="mx"?drawMx():drawTl()}
const selecting=()=>String(getSelection()).trim().length>0;
function pickable(g,f){g.addEventListener("click",()=>{if(!selecting())f()});g.addEventListener("keydown",e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();f()}})}

// timeline
function drawTl(){const svg=$("tl");svg.replaceChildren();
 const ins=NODES.filter(n=>!n.ghost&&n.created).sort((a,b)=>a.created.localeCompare(b.created));
 if(!ins.length){svg.setAttribute("viewBox","0 0 900 30");svg.append(sv("text",{x:0,y:20,fill:"var(--mute)"},["No dates yet."]));return}
 const t0=Math.min(...ins.map(n=>T(n.created))),t1=Math.max(T(G.as_of)||0,...ins.map(n=>T(n.last_activity)||0))+36e5;
 const W=980,L=280,R=10,RH=34,H=ins.length*RH+30,x=t=>L+(W-L-R)*(t-t0)/Math.max(1,t1-t0);
 svg.setAttribute("viewBox","0 0 "+W+" "+H);
 const span=t1-t0,step=span>60*864e5?7*864e5:span>10*864e5?2*864e5:864e5;
 for(let t=Math.ceil(t0/864e5)*864e5;t<=t1;t+=step){svg.append(sv("line",{x1:x(t),x2:x(t),y1:0,y2:H-20,stroke:"var(--faint)"}),sv("text",{x:x(t),y:H-6,"font-size":"10","text-anchor":"middle",fill:"var(--mute)"},[new Date(t).toISOString().slice(5,10)]))}
 ins.forEach((n,i)=>{const y=6+i*RH,g=sv("g",{class:"tl-row"+(sel&&sel.kind==="i"&&sel.id===n.id?" sel":""),tabindex:"0",role:"button","aria-label":"timeline "+n.id},[sv("rect",{class:"bg",x:0,y:y-3,width:W,height:RH-2,rx:8,fill:i%2?"transparent":"var(--faint)","fill-opacity":i%2?"1":".45"}),
  sv("circle",{cx:12,cy:y+13,r:4.5,fill:col(n.status)}),sv("text",{x:24,y:y+17,"font-size":"11.5",fill:"var(--ink)"},[trunc(n.id,36)])]);
  const end=T(n.last_activity)||T(n.created);let segs=[],prev={s:"draft",t:T(n.created)};
  n.history.forEach(h=>{const t=h.at?T(h.at):end;if(t>prev.t)segs.push([prev.s,prev.t,t]);prev={s:h.status,t:Math.max(prev.t,t)}});
  if(end>prev.t)segs.push([prev.s,prev.t,end]);if(!segs.length)segs.push([n.status,T(n.created),end]);
  segs.forEach(([s,a,b])=>{const r=sv("rect",{x:x(a),y:y+3,width:Math.max(4,x(b)-x(a)),height:18,rx:6,fill:col(s)});
   tip(r,()=>[n.id,el("div",{},[pill(s)]),new Date(a).toISOString().slice(0,16).replace("T"," ")+" → "+new Date(b).toISOString().slice(0,16).replace("T"," ")]);g.append(r)});
  if(OPEN.includes(n.status)&&T(G.as_of)>end)g.append(sv("line",{class:"idle",x1:x(end),x2:x(T(G.as_of)),y1:y+12,y2:y+12}));
  if(n.merged_at)g.append(sv("text",{x:x(T(n.merged_at)),y:y+17,"font-size":"11","text-anchor":"middle",fill:"var(--on)"},["✓"]));
  pickable(g,()=>pick("i",n.id));svg.append(g)})}

// details popup
function sec(title,...k){return el("div",{},[el("h3",{},[title]),...k])}
function fact(k,v){return el("div",{class:"fact"},[el("span",{},[k]),el("b",{},v instanceof Node?[v]:[String(v)])])}
function link(id){const a=el("a",{class:"lnk",tabindex:"0"},[id]);a.onclick=()=>{if(!selecting())pick("i",id)};a.onkeydown=e=>{if(e.key==="Enter")pick("i",id)};return a}
function pill(s){const p=el("span",{class:"pill"},[s]);p.style.background=col(s);return p}
function chip(text,c,sub,go){const k=el("span",{class:"chip"+(go?" go":"")},[el("i"),text]);k.style.setProperty("--c",c);if(sub)k.append(el("small",{},[sub]));if(go){k.tabIndex=0;pickable(k,go)}return k}
function stat(v,l){return el("div",{class:"stat"},[el("b",{},[String(v)]),el("span",{},[l])])}
function showIntent(n){const p=$("panel");
 p.replaceChildren(el("div",{class:"ph"},[pill(n.status),el("code",{},[n.id]),n.ticket?el("code",{},["· "+n.ticket]):""]),el("h2",{},[n.title||n.id]));
 if(n.ghost)p.append(el("p",{class:"muted small"},["Named by another intent; it has no intent folder."]));
 p.append(el("div",{class:"facts"},[fact("Owner",n.owner||"-"),fact("Source",n.source||"-"),fact("Repos",n.repos.join(", ")||"-"),fact("Created",day(n.created)||"-"),fact("Last activity",day(n.last_activity)||"-"),
  fact("Merged",day(n.merged_at)||"-"),fact("Lead time",hrs(n.metrics.lead_h)),fact("Approved",n.approved||"-"),fact("Branch",n.branch||"-"),fact("Review",n.review||"-")]));
 if(n.path||n.files.length)p.append(sec("Files",...(n.files.length?n.files.map(f=>chip(f,"var(--m0)")):[]),el("div",{class:"small muted"},[n.path||""])));
 const mo=Object.entries(n.modules);
 p.append(sec("Modules"+(n.modules_from==="plan"?" (from plan.md, not committed yet)":""),...(mo.length?mo.map(([k,v])=>chip(k,mcol(k),v+" files")):[el("span",{class:"small muted"},["none known"])])));
 const nb=neighbours(n.id),de=G.edges.filter(e=>e.from===n.id||e.to===n.id);
 if(de.length||nb.length){const r=sec("Related intents");
  de.forEach(e=>{const o=e.from===n.id?e.to:e.from;r.append(el("div",{class:"small",style:"margin-bottom:4px"},[(e.from===n.id?e.type+" → ":"← "+e.type+" "),link(o)]))});
  nb.forEach(x=>r.append(el("div",{class:"small",style:"margin-bottom:4px"},[link(x.id),el("span",{class:"muted"},[" shares "+x.modules.join(", ")+(x.declared?"":" · not declared")])])));p.append(r)}
 const m=n.metrics,stg=Object.entries(n.stages||{});
 const w=sec("Work",el("div",{class:"stats"},[stat(m.runs+(m.rework_runs?" ("+m.rework_runs+" rework)":""),"runs"),stat(tok(m.tokens),"tokens"),stat(m.active_h+"h","active")]));
 if(stg.length){const t=el("table",{style:"margin-top:8px"},[el("tr",{},["skill","runs","tokens","active","stops"].map(h=>el("th",{},[h])))]);
  stg.forEach(([k,v])=>t.append(el("tr",{},[k,String(v.runs),tok(v.tokens),v.active_h+"h",String(v.gates)].map(c=>el("td",{},[c])))));w.append(t)}
 if(m.first_review)w.append(el("div",{class:"small muted",style:"margin-top:6px"},["First review: "+m.first_review]));p.append(w);
 if(n.history.length){const ol=el("ol",{class:"steps"},n.history.map(h=>{const li=el("li",{},[pill(h.status)," ",el("span",{class:"muted"},[h.at?h.at.slice(0,16).replace("T"," "):"not committed yet"])]);li.style.setProperty("--c",col(h.status));return li}));p.append(sec("Status history",ol))}
 const own=G.insights.filter(i=>i.ids.includes(n.id));if(own.length){const r=sec("Insights");own.forEach(i=>r.append(insight(i,true)));p.append(r)}}
function showModule(id){const m=MBY[id],p=$("panel"),c=mcol(id);
 p.replaceChildren(el("div",{class:"ph"},[chip("module",c),el("code",{},[m.common?"common":""])]),el("h2",{},[id]),
  el("p",{class:"muted small"},[m.files+" files changed by "+m.intents.length+" intents"+(m.common?" · common: changed by most intents, so it is not counted as a link":"")]));
 p.append(sec("Intents",...m.intents.map(i=>{const b=BY[i]||{};const k=chip(i,col(b.status||"unknown"),b.status||"",()=>pick("i",i));return k})));
 if(m.summary)p.append(el("p",{class:"small"},[m.summary+(m.owner?" · owner "+m.owner:"")+(m.stale?" · stale: "+m.stale+" commits since the card was verified":"")]));
 const dp=(G.modules.deps||[]).filter(e=>e.from===id||e.to===id);
 if(dp.length)p.append(sec("Depends on / used by",...dp.map(e=>{const o=e.from===id?e.to:e.from;return chip(o,mcol(o),(e.from===id?"depends on ":"used by ")+e.style,()=>pick("m",o))})));
 const co=G.modules.edges.filter(e=>e.from===id||e.to===id).sort((a,b)=>b.weight-a.weight);
 if(co.length)p.append(sec("Changed together with",...co.map(e=>{const o=e.from===id?e.to:e.from;return chip(o,mcol(o),e.weight+" shared",()=>pick("m",o))})))}
function openPop(){$("ov").hidden=false;$("close").focus()}
function closePop(){$("ov").hidden=true;if(sel){sel=null;redraw()}}
function pick(kind,id){if(sel&&sel.kind===kind&&sel.id===id){closePop();return}
 sel={kind,id};kind==="i"?showIntent(BY[id]):showModule(id);$("panel").parentNode.scrollTop=0;openPop();redraw()}

// insights
function insight(i,short){const box=el("div",{class:"ins "+i.level},[el("div",{class:"tag"},[i.kind+" · "+i.level])]);
 const tx=el("div",{class:"small"});let rest=i.text;
 if(!short)i.ids.forEach(id=>{const k=rest.indexOf(id);if(k>=0){tx.append(rest.slice(0,k),link(id));rest=rest.slice(k+id.length)}});tx.append(rest);box.append(tx);
 if(i.suggest){const sg=el("div",{class:"sug small"},["→ "+i.suggest]);if(i.cmd){const c=el("code",{},[i.cmd]);tip(c,()=>["Click to copy"]);c.onclick=()=>{try{navigator.clipboard.writeText(i.cmd);c.textContent="copied"}catch(e){}setTimeout(()=>c.textContent=i.cmd,1200)};sg.append(" ",c)}box.append(sg)}
 return box}
const order={act:0,watch:1,info:2},IN=G.insights.slice().sort((a,b)=>order[a.level]-order[b.level]);
function irow(n){const r=el("div",{class:"row",tabindex:"0"},[pill(n.status),el("b",{},[n.id]),el("span",{class:"muted"},[n.title||""])]);r.style.cursor="pointer";tip(r,()=>intentTip(n));pickable(r,()=>pick("i",n.id));return r}
const real=NODES.filter(n=>!n.ghost),open=real.filter(n=>OPEN.includes(n.status));
const first=real.map(n=>n.created).filter(Boolean).sort()[0];
const mods=G.modules.nodes.filter(m=>!m.common).slice().sort((a,b)=>b.intents.length-a.intents.length||b.files-a.files);
const acts=IN.filter(i=>i.level==="act").length,watch=IN.filter(i=>i.level==="watch").length;
function lead(...k){return el("p",{class:"lead"},k.map(x=>typeof x==="string"?x:el("b",{},[String(x.b)])))}
const CH=[
 {key:"glance",nav:"Overview",view:"map",title:"The system at a glance",body:()=>[lead({b:M.intents}," intents across ",{b:G.modules.nodes.length}," modules. ",{b:open.length}," are still in flight, ",{b:M.merged_in_git}," merged."),
  el("div",{class:"bigs"},[big("Intents"),big("Open"),big("Merged (git)"),big("Modules")]),stack("Intents by status",bs.map(([s,v])=>[s+" "+v,v,col(s)]),M.intents||1)]},
 {key:"built",nav:"Built",view:"tl",title:"What we built",body:()=>[lead("Since ",{b:day(first)||"n/a"},", ",{b:M.runs_total}," skill runs and ",{b:M.active_h_total+"h"}," of active work."),
  el("div",{class:"bigs"},[big("Lead time median"),big("Lead time p85"),big("Skill runs"),big("Active time")]),
  el("div",{class:"rows"},real.slice().sort((a,b)=>(b.last_activity||"").localeCompare(a.last_activity||"")).map(irow))]},
 {key:"lands",nav:"Modules",view:"mx",title:"Where the work lands",body:()=>[lead({b:mods.length}," modules carry the work",mods[0]?"; the busiest is ":".",...(mods[0]?[{b:mods[0].id}," with "+mods[0].intents.length+" intents."]:[])),
  el("div",{class:"bigs"},[big("AI tokens"),big("Tokens / merged")]),stack("AI tokens by skill",tbs.map(([s,v],i)=>[s+" "+tok(v),v,"var("+SC[i%SC.length]+")"]),tbs.reduce((a,[,v])=>a+v,0)||1),
  el("div",{class:"wide"},[el("span",{},["Modules"]),el("div",{style:"margin-top:8px"},mods.map(m=>chip(m.id,mcol(m.id),m.intents.length+" · "+m.files+"f",()=>pick("m",m.id))))])]},
 {key:"hurts",nav:"Hurts",view:"map",title:"Where it hurts",body:()=>{const kinds=[...new Set(IN.map(i=>i.kind))];
  return [lead({b:acts}," things need action and ",{b:watch}," are worth watching."),el("div",{class:"bigs"},[big("First-pass review"),big("Rework rate")]),
  ...kinds.map(k=>{const its=IN.filter(i=>i.kind===k),lv=its[0].level;const d=el("details",{class:"grp",id:"grp-"+k},[el("summary",{},[el("span",{class:"bd "+lv},[its.length+""]),k])]);if(lv==="act")d.open=true;its.forEach(i=>d.append(insight(i)));return d}),
  ...(IN.length?[]:[el("p",{class:"muted"},["Nothing to flag."])])]}},
 {key:"next",nav:"Next",view:"map",title:"What to do next",body:()=>{const todo=IN.filter(i=>i.suggest);
  return [lead("Each suggestion comes from one rule on the data. Tick them off as you go."),...todo.map(i=>{const cb=el("input",{type:"checkbox"}),box=el("div",{class:"todo "+i.level},[cb]);
   const tx=el("div",{},["→ "+i.suggest]);if(i.cmd){const c=el("code",{},[i.cmd]);tip(c,()=>["Click to copy"]);c.onclick=()=>{try{navigator.clipboard.writeText(i.cmd);c.textContent="copied"}catch(e){}setTimeout(()=>c.textContent=i.cmd,1200)};tx.append(" ",c)}
   tx.append(el("div",{class:"small muted"},[i.ids.join(", ")]));box.append(tx);cb.onchange=()=>box.classList.toggle("done",cb.checked);return box}),...(todo.length?[]:[el("p",{class:"muted"},["No suggestion right now."])])]}}];
const TITLES={map:"System map",mx:"Intent × module",tl:"Timeline"};
CH.forEach((c,i)=>{const sec=el("section",{class:"chap",id:"ch-"+c.key},[el("span",{class:"num"},["0"+(i+1)+" · "+c.nav]),el("h2",{},[c.title]),...c.body()]);$("chaps").append(sec);
 const a=el("a",{},[c.nav]);a.onclick=()=>sec.scrollIntoView({behavior:"smooth"});$("nav").append(a);c.sec=sec;c.a=a});
const cnt=k=>IN.filter(i=>i.kind===k).length;
function jump(target,k){const sec=$(target);if(!sec)return;const g=k&&$("grp-"+k);if(g){g.open=true;g.scrollIntoView({block:"center"});g.classList.remove("flash");void g.offsetWidth;g.classList.add("flash")}else sec.scrollIntoView()}
[["Stuck",cnt("stuck"),"var(--act)","ch-hurts","stuck","Intents idle in a working status."],["Rework",cnt("rework"),"var(--m4)","ch-hurts","rework","Intents whose build was redone after review or test."],
 ["Hotspots",cnt("hotspot"),"var(--m3)","ch-hurts","hotspot","Modules changed by several intents at once."],["To do next",IN.filter(i=>i.suggest).length,"var(--accent)","ch-next","","Suggested actions, one per finding."]].forEach(([l,v,c,t,k,d])=>{
 const b=el("button",{type:"button",class:v?"":"z"},[el("b",{},[String(v)]),el("span",{},[l])]);b.style.setProperty("--c",c);b.onclick=()=>jump(t,k);tip(b,()=>[l,d,"click to jump there"]);$("hk").append(b)});
let cur=null;function activate(c){if(cur===c)return;cur=c;CH.forEach(x=>{x.sec.classList.toggle("on",x===c);x.a.classList.toggle("on",x===c)});setView(c.view)}
const io=new IntersectionObserver(es=>es.forEach(e=>{if(e.isIntersecting)activate(CH.find(c=>c.sec===e.target))}),{rootMargin:"-45% 0px -50% 0px"});
CH.forEach(c=>io.observe(c.sec));
$("common").onchange=e=>{showCommon=e.target.checked;redraw()};
$("v-map").onclick=()=>setView("map");$("v-mx").onclick=()=>setView("mx");$("v-tl").onclick=()=>setView("tl");
$("close").onclick=closePop;let ovd=false;$("ov").addEventListener("mousedown",e=>{ovd=e.target===$("ov")});$("ov").addEventListener("click",e=>{if(e.target===$("ov")&&ovd)closePop()});
document.addEventListener("keydown",e=>{if(e.key==="Escape"&&!$("ov").hidden)closePop()});
activate(CH[0]);
</script></body></html>
"""

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print(f"intent-graph: {e}", file=sys.stderr)
        sys.exit(2)

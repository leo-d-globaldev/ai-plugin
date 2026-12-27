#!/usr/bin/env python3
"""Workflow metrics from git and the committed work log (GDV AI-KIT; replaces the 0.x retro skill).

  metrics.py [--since 2026-10-01] [--until 2026-11-01] [--repo PATH ...] [--intent-home PATH] [--branch main] [--md]

Per period, from data that is already in the repos (no tracker, no spreadsheet):
  - changes: commits on the main branch (--branch, default main or master) that name an ID: merge
    commits, and squash/rebase commits whose subject carries the ID
  - lead time: from the first commit that added <intent-home>/<ID>/intent.md to the merge of a branch
    named after ID (median and p85, hours)
  - first-pass review rate: share of changes whose first /ship-review verdict was "no-important"
    (from the ship-review work-log records: outcome done = no-important, gate = important)
  - rework rate: share of changes with a ship-build run that ended "done" more than once, or a ship-build
    run after a ship-review that found Important issues (outcome gate); a stop at the plan gate is not rework.
    /ship-build ends its run before it calls /ship-review, and a fix after an Important review starts a new run.
    Lower bound: a fix made by hand after an Important review, with no new ship-build run, is not seen.
  - AI tokens per merged change: all tokens of the runs of the changes merged in the period (runs
    before --since count too), divided by the number of those changes that have a work log (changes
    without one, such as merges from before the work log existed, are not in the divisor)
  - rework tokens: the part of those tokens spent in rework runs (the ship-build runs counted as
    rework above), per merged change and as a share. Lower bound: the review runs that follow a
    rework are not counted in it.
  - AI cost: tokens and active hours per skill and per role, from .ai/worklog/; tokens per model and
    effort level (by_model in records from 1.1.8; older records count under their models, effort "-")
  - ledger (a repo with "- ledger: on", or --ledger REF): records and intent creation times are read from the
    ai/ledger ref (git objects, not the working tree), so the result is the same on any checked-out branch and
    keeps the runs of branches that were never merged; adds "AI tokens on changes not merged" (records whose
    ID has no merge on the main branch, at any time)
Numbers are per change and per team, never per person. Measure a baseline before the pilot.
No third-party packages.
"""
import argparse, glob, json, os, re, statistics, subprocess, sys
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger as L  # noqa: E402


def git(repo, *args):
    try:
        r = subprocess.run(["git", "-C", repo, *args], capture_output=True, encoding="utf-8", errors="surrogateescape", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 else ""


def ts(s):
    return datetime.fromisoformat(s.strip().replace("Z", "+00:00"))


def in_period(t, a):
    return (not a.since or t >= a.since) and (not a.until or t < a.until)


def keep(r, where, rs):
    try:
        ts(r["ended"])
    except (ValueError, KeyError, TypeError, AttributeError):
        print(f"metrics: skipped unreadable record {where}", file=sys.stderr)
        return
    if isinstance(r, dict) and r.get("id") and r.get("skill"):
        rs.append(r)


def ledger_worklog(repo, ref):
    """Records under .ai/worklog/ of the ledger ref, read from git objects (one cat-file batch)."""
    rs = []
    paths = [p for p in git(repo, "ls-tree", "-r", "--name-only", ref, "--", ".ai/worklog").splitlines()
             if p.endswith(".json")]
    if not paths:
        return rs
    try:
        b = subprocess.run(["git", "-C", repo, "cat-file", "--batch"], input="".join(f"{ref}:{p}\n" for p in paths).encode(),
                           capture_output=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError):
        return rs
    i = 0
    for p in paths:
        nl = b.index(b"\n", i)
        head = b[i:nl].split()
        i = nl + 1
        if len(head) < 3 or head[1] != b"blob":
            continue
        n = int(head[2])
        body, i = b[i:i + n], i + n + 1
        try:
            r = json.loads(body.decode("utf-8"))
        except ValueError:
            print(f"metrics: skipped unreadable record {ref}:{p}", file=sys.stderr)
            continue
        keep(r, f"{ref}:{p}", rs)
    return rs


def worklog(repos):
    rs = []
    for repo in repos:
        for f in glob.glob(os.path.join(glob.escape(repo), ".ai", "worklog", "*", "*.json")):
            try:
                r = json.load(open(f, encoding="utf-8"))
            except (OSError, ValueError):
                print(f"metrics: skipped unreadable record {f}", file=sys.stderr)
                continue
            keep(r, f, rs)
    # one record per run, also when two paths (a repo and the intent home) hold the same work log
    return list({(r["id"], r["ended"], r["skill"], r.get("session")): r for r in rs}.values())


def intent_created(home, ref=None, path="."):
    """ID -> time of the first commit that added <home>/<ID>/intent.md (on ref when given: the ledger)."""
    out, repo = {}, home
    log = git(repo, "log", *([ref] if ref else []), "--diff-filter=A", "--format=@%cI", "--name-only", "--", path)
    t = None
    for line in log.splitlines():
        if line.startswith("@"):
            t = ts(line[1:])
        else:
            m = re.search(r"([^/]+)/intent\.md$", line)
            if m and t:
                out[m.group(1)] = min(t, out.get(m.group(1), t))
    return out


def main_branch(repo, name):
    if name:
        return name
    for b in ("main", "master", "origin/main", "origin/master"):
        if git(repo, "rev-parse", "--verify", "--quiet", b):
            return b
    return "HEAD"


def merges(repo, branch):
    """(time, ID) for each first-parent commit of the main branch that names an ID: merge commits, and the
    single commits of squash or rebase merges."""
    res, seen = [], set()
    for line in git(repo, "log", "--first-parent", main_branch(repo, branch), "--format=%cI\t%s").splitlines():
        t, _, subj = line.partition("\t")
        m = re.search(r"([A-Z][A-Z0-9]+-\d+|\d{8}-[a-z0-9-]+)", subj)
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            res.append((ts(t), m.group(1)))
    return res


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else None


def run_tokens(r):
    tok = r.get("tokens") if isinstance(r.get("tokens"), dict) else {}
    return sum(v for v in tok.values() if isinstance(v, (int, float)))


def rework_runs(records):
    """(indexes of the rework runs, IDs with rework, IDs built done) over the records in time order.
    A ship-build run is a rework run when an earlier ship-build run of the same ID ended done, or a
    ship-review of it found Important issues (outcome gate). A stop at the plan gate is not a run of
    work; /ship-build ends its run before it calls /ship-review, and a fix after an Important review
    starts a new run."""
    built, failed, runs, ids = set(), set(), set(), set()
    for n, r in sorted(enumerate(records), key=lambda x: (x[1]["ended"], x[0])):
        i, out = r["id"], r.get("outcome")
        if r["skill"] == "ship-review" and out == "gate":
            failed.add(i)
        if r["skill"] == "ship-build" and out != "gate":
            if i in built or i in failed:
                runs.add(n); ids.add(i)
            if out == "done":
                built.add(i)
    return runs, ids, built


def main():
    for stream in (sys.stdout, sys.stderr):   # a name the terminal encoding cannot show must not stop the work
        stream.reconfigure(errors="backslashreplace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--since"); ap.add_argument("--until")
    ap.add_argument("--repo", action="append", default=[])
    ap.add_argument("--intent-home", default="intent")
    ap.add_argument("--branch", help="main branch to read merges from (default: main, else master)")
    ap.add_argument("--ledger", help="ledger ref to read records and intents from (default: ai/ledger, or origin's "
                                     "when ahead, in a repo with ledger: on)")
    ap.add_argument("--md", action="store_true")
    a = ap.parse_args()
    a.since = ts(a.since + "T00:00:00+00:00") if a.since else None
    a.until = ts(a.until + "T00:00:00+00:00") if a.until else None
    repos = a.repo or ["."]
    ledgers = {}   # repo -> ledger ref
    for r in repos:
        root = L.main_root(r)
        lref = a.ledger or (L.ref(root) if L.enabled(root) else None)
        if lref:
            ledgers[r] = lref
    plain = [r for r in repos if r not in ledgers]
    created = {}
    if plain and os.path.isdir(a.intent_home):
        created.update(intent_created(a.intent_home))
    allwl = worklog(plain + ([a.intent_home] if plain and os.path.isdir(a.intent_home) else []))
    for r, lref in ledgers.items():
        hubrepo = L.hub(L.main_root(r))["gitroot"]   # the hub repo: the code repo itself for a hub branch
        for i, t in intent_created(hubrepo, lref, "intent").items():
            created[i] = min(t, created.get(i, t))
        allwl += ledger_worklog(hubrepo, lref)
    every_merge = [(t, i, r) for r in repos for t, i in merges(r, a.branch)]
    merged = [m for m in every_merge if in_period(m[0], a)]
    lead = [(t - created[i]).total_seconds() / 3600 for t, i, _ in merged if i in created and t > created[i]]
    wl = [r for r in allwl if in_period(ts(r["ended"]), a)]
    first_review = {}
    for r in sorted(wl, key=lambda r: r["ended"]):
        if r["skill"] == "ship-review":
            first_review.setdefault(r["id"], r.get("outcome"))
    _, rework, built = rework_runs(wl)
    builds = built | rework
    # cost of the merged changes: all their runs, also those before --since;
    # only changes that have a work log are in the divisor
    merged_ids = {i for _, i, _ in merged} & {r["id"] for r in allwl}
    rw_runs, _, _ = rework_runs(allwl)
    mtok = sum(run_tokens(r) for r in allwl if r["id"] in merged_ids)
    rtok = sum(run_tokens(r) for n, r in enumerate(allwl)
               if n in rw_runs and r["id"] in merged_ids)
    cost = defaultdict(lambda: [0, 0.0, 0])
    for r in wl:
        tok = r.get("tokens") if isinstance(r.get("tokens"), dict) else {}
        for k in (("skill", r["skill"]), ("role", r.get("role") or "-")):
            c = cost[k]; c[0] += 1; c[1] += float(r.get("active_s") or 0) / 3600
            c[2] += sum(v for v in tok.values() if isinstance(v, (int, float)))
        bm = [b for b in r.get("by_model") or [] if isinstance(b, dict)]
        if not bm and len(r.get("models") or []) == 1:   # before 1.1.8: one model, effort unknown
            bm = [{"model": r["models"][0], "effort": "-", "tokens": sum(v for v in tok.values() if isinstance(v, (int, float)))}]
        for b in bm:   # time is not split per model: tokens only
            c = cost[("model", f"{b.get('model', '-')} / {b.get('effort', '-')}")]
            c[0] += 1; c[1] = None
            c[2] += b.get("tokens") if isinstance(b.get("tokens"), (int, float)) else 0
    rows = [
        ("changes merged", len(merged)),
        ("lead time median h", round(statistics.median(lead), 1) if lead else "not measured"),
        ("lead time p85 h", round(pct(lead, 0.85), 1) if lead else "not measured"),
        ("first-pass review rate", f"{sum(1 for v in first_review.values() if v == 'done') / len(first_review):.0%}"
         if first_review else "not measured"),
        ("rework rate", f"{len(rework) / len(builds):.0%}" if builds else "not measured"),
        ("merged changes with work log", len(merged_ids)),
        ("AI tokens per merged change",
         round(mtok / len(merged_ids)) if merged_ids and mtok else "not measured"),
        ("rework tokens per merged change",
         round(rtok / len(merged_ids)) if merged_ids and mtok else "not measured"),
        ("rework tokens share", f"{rtok / mtok:.0%}" if mtok else "not measured"),
    ]
    if ledgers:   # only the ledger keeps the runs of branches never merged
        ever = {i for _, i, _ in every_merge}
        rows.append(("AI tokens on changes not merged", sum(run_tokens(r) for r in wl if r["id"] not in ever)))
    if a.md:
        print("| Measure | Value |\n|---|---|")
        for k, v in rows:
            print(f"| {k} | {v} |")
        print("\n| By | Name | Runs | Active h | Tokens |\n|---|---|---|---|---|")
        for (kind, name), (n, h, t) in sorted(cost.items()):
            print(f"| {kind} | {name} | {n} | {'-' if h is None else f'{h:.1f}'} | {t} |")
    else:
        for k, v in rows:
            print(f"{k}\t{v}")
        for (kind, name), (n, h, t) in sorted(cost.items()):
            print(f"{kind}:{name}\truns={n}\tactive_h={'-' if h is None else f'{h:.1f}'}\ttokens={t}")


if __name__ == "__main__":
    main()

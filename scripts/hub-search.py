#!/usr/bin/env python3
"""Search the intents of the project hub (CONVENTIONS section 2). Read-only, offline.

  hub-search.py [WORDS...] [--status S[,S2]] [--module M] [--epic KEY] [--no-tests] [--dir DIR] [--json]

WORDS: all must appear (case and accents ignored) in the ID, title, status, modules, epic, parent or the test cases
(`## Cases` of tests.md). --epic KEY: intents whose `epic:` or `parent:` is KEY. --no-tests: intents without tests.md.
A folder with only tests.md (the journeys of a tracker EPIC) is found too; it has no status.
It reads the local copy of the hub: run `ledger.py sync` first for the latest. Exit 0 (also when nothing is found),
1 when the intent home is not there. Data class C: prints nothing to stdout and stops."""
import argparse, glob, importlib.util, json, os, re, sys, unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def norm(s):
    s = unicodedata.normalize("NFD", s or "")
    return "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "D").casefold()


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def intents(home, G):
    for d in sorted(glob.glob(os.path.join(glob.escape(home), "*", ""))):
        d = d.rstrip(os.sep)
        ipath, tpath = os.path.join(d, "intent.md"), os.path.join(d, "tests.md")
        has_intent, has_tests = os.path.isfile(ipath), os.path.isfile(tpath)
        if not (has_intent or has_tests):
            continue
        fm, title, tests, default = {}, "", read(tpath), "draft"
        if has_intent:
            try:
                fm = G.front(ipath)
                title = G.title_of(ipath, fm)
            except UnicodeDecodeError:
                default = "unreadable"
                print("not UTF-8, only its folder name is searched: " + ipath, file=sys.stderr)
        if not title:
            m = re.search(r"^# (?:Tests: *)?(.+)$", tests, re.M)
            title = m.group(1).strip() if m else ""
        cases = re.search(r"^## Cases[ \t]*$(.*?)(?=^## |\Z)", tests, re.S | re.M)
        yield {"id": os.path.basename(d), "title": title, "status": (fm.get("status") or default) if has_intent else "",
               "epic": fm.get("epic") or "", "parent": fm.get("parent") or "", "modules": G.as_list(fm.get("modules")),
               "owner": fm.get("owner") or "", "tests": has_tests}, cases.group(1) if cases else ""


def main():
    for s in (sys.stdout, sys.stderr):   # titles are often Vietnamese; a Windows console may not be UTF-8
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("words", nargs="*")
    ap.add_argument("--status")
    ap.add_argument("--module")
    ap.add_argument("--epic")
    ap.add_argument("--no-tests", action="store_true")
    ap.add_argument("--dir", default=".")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    K, G = load("kit-config"), load("intent-graph")
    info = K.hub_info(a.dir)
    root = info["code_root"]
    body = K.section(os.path.join(root, "CLAUDE.md"), "AI-KIT")
    if body is None:
        body = K.section(os.path.join(root, "AGENTS.md"), "AI-KIT")
    if (K.raw(body, "data-class") or "").upper() == "C":
        print("data class C: AI is not allowed on this project; nothing was read.", file=sys.stderr)
        return 0
    home = info["intent_home"]
    if not os.path.isdir(home):
        print("intent home not found: %s (hub not cloned? see /ship-doctor)" % home, file=sys.stderr)
        return 1
    words = norm(" ".join(a.words)).split()
    statuses = [norm(s.strip()) for s in (a.status or "").split(",") if s.strip()]
    out = []
    for it, cases in intents(home, G):
        hay = norm(" ".join([it["id"], it["title"], it["status"], it["epic"], it["parent"], " ".join(it["modules"]), cases]))
        if not all(w in hay for w in words):
            continue
        if statuses and norm(it["status"]) not in statuses:
            continue
        if a.module and norm(a.module) not in [norm(m) for m in it["modules"]]:
            continue
        if a.epic and norm(a.epic) not in (norm(it["epic"]), norm(it["parent"])):
            continue
        if a.no_tests and it["tests"]:
            continue
        out.append(it)
    if a.json:
        print(json.dumps({"home": home, "results": out}, indent=1, ensure_ascii=False))
        return 0
    for it in out:
        extra = "".join(" · %s %s" % (k, v) for k, v in (("epic", it["epic"]), ("parent", it["parent"]), ("modules", ", ".join(it["modules"]))) if v)
        print("%s [%s] %s%s · %s" % (it["id"], it["status"] or "no intent", it["title"], extra, "has tests.md" if it["tests"] else "no tests.md"))
    print("%d found in %s" % (len(out), home))
    return 0


if __name__ == "__main__":
    sys.exit(main())

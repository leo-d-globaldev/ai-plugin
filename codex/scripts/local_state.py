#!/usr/bin/env python3
"""Where the kit keeps the state of one machine: .ai-local/ at the root of a repo (sessions, open work logs, the bug-fix
lock, the hub lock, records waiting for the hub, scratch files). It is never committed: the folder holds a .gitignore
that ignores everything in it. What the team reads (review results, verifier rounds) goes with the intent instead
(scripts/record.py).

Up to 1.12.0 the folder was .gdv/. For one release it is still read, never written: a file is looked up in .ai-local/
first, and of two files with the same name the one in .ai-local/ counts.

  local_state.py ensure [DIR]   make the folder in DIR (default: the current folder) and print its path

hooks/gates.py, scripts/pre-push.sh and the Codex gate hold their own copy of the names: each is used without this file.
"""
import json
import os
import sys

NEW, OLD = ".ai-local", ".gdv"


def ensure(root):
    d = os.path.join(root, NEW)
    os.makedirs(d, exist_ok=True)
    ignore = os.path.join(d, ".gitignore")
    if not os.path.exists(ignore):
        with open(ignore, "w", encoding="utf-8") as fh:
            fh.write("*\n")
    return d


def path(root, *parts):
    """The path to write: always in .ai-local/, with its folder made."""
    p = os.path.join(ensure(root), *parts)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def find(root, *parts):
    """The path to read: the one that exists, .ai-local/ first; none -> the .ai-local/ path."""
    new, old = os.path.join(root, NEW, *parts), os.path.join(root, OLD, *parts)
    return old if os.path.exists(old) and not os.path.exists(new) else new


def dirs(root, *parts):
    """The folder in both places, .ai-local/ first; either may not exist."""
    return [os.path.join(root, d, *parts) for d in (NEW, OLD)]


def files(root, *parts, suffix=".json"):
    """The files of a folder from both places, by name; a name in both -> the .ai-local/ one."""
    found = {}
    for d in dirs(root, *parts):
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            if n.endswith(suffix):
                found.setdefault(n, os.path.join(d, n))
    return [found[n] for n in sorted(found)]


def _json(p):
    try:
        with open(p, encoding="utf-8") as fh:
            st = json.load(fh)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def log_state(root, name):
    """The state of work log NAME (KEY.json). In both folders: the .ai-local/ one, but an open start in .gdv/ that is
    newer than it counts, because a session of an older kit made it after the log was closed here."""
    new, old = (os.path.join(d, name) for d in dirs(root, "work"))
    a, b = _json(new), _json(old)
    if not a or not b:
        return a or b
    a["runs"] = max(a.get("runs", 0), b.get("runs", 0))
    if not a.get("open") and b.get("open") and b["open"].get("t0", 0) > os.path.getmtime(new):
        a["open"] = b["open"]
    return a


def log_states(root):
    """The state of every work log of both folders, by name."""
    return [st for st in (log_state(root, os.path.basename(f)) for f in files(root, "work")) if st.get("key")]


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or sys.argv[1] != "ensure":
        sys.exit(__doc__)
    sys.stdout.reconfigure(errors="backslashreplace")   # a folder name the terminal encoding cannot show
    print(ensure(sys.argv[2] if len(sys.argv) == 3 else os.getcwd()))

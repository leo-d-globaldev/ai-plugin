#!/usr/bin/env python3
"""PostToolUse hook: keeps the intent graph current (GDV AI-KIT).

When an Edit, Write or MultiEdit changes <intent-home>/<ID>/intent.md (a new intent, or a status change such as
merged or done), runs scripts/intent-graph.py --write so graph.json and graph.html follow at once, and tells
Claude to commit them with the intent. Active only when CLAUDE.md has a "## AI-KIT" section; data class C does
nothing. Never blocks: any error or a timeout (10 s) ends quietly.
"""
import json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "intent-graph.py")


def section(path, name):
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return None
    m = re.search(rf"^## {re.escape(name)}\s*$(.*?)(?=^## |\Z)", text, re.S | re.M)
    return dict(re.findall(r"^-[ \t]*([a-z-]+):[ \t]*(\S[^#\n]*?)[ \t]*(?:#.*)?$", m.group(1), re.M)) if m else None


def top(cwd, *args):
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, encoding="utf-8", errors="surrogateescape", timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:  # noqa: BLE001
        return ""


def main():
    try:
        data = json.load(sys.stdin.buffer)   # bytes: the host writes UTF-8 whatever the system encoding is
    except ValueError:
        return
    ti = data.get("tool_input") or {}
    fp = ti.get("file_path") or ti.get("notebook_path") or ""
    if not fp or not fp.endswith("/intent.md"):
        return
    cwd = data.get("cwd") or os.getcwd()
    root = top(cwd, "rev-parse", "--show-toplevel") or cwd
    kit = section(os.path.join(root, "CLAUDE.md"), "AI-KIT")
    if kit is None or kit.get("data-class", "").strip().upper() == "C":
        return
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
    import ledger as L
    ledger = L.enabled(root)
    if ledger:   # a worktree session: the ledger lives under the main worktree
        common = top(cwd, "rev-parse", "--git-common-dir")
        common = os.path.normpath(os.path.join(cwd, common)) if common else ""
        if os.path.basename(common) == ".git":
            root = os.path.dirname(common)
    home = os.path.realpath(L.hub(root)["intent_home"])
    real = os.path.realpath(fp)
    rel = os.path.relpath(real, home)
    if rel.startswith("..") or len(rel.split(os.sep)) != 2:
        return
    try:
        r = subprocess.run([sys.executable, SCRIPT, "--write"], cwd=root, capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        msg = "intent graph not refreshed (took over 10 s): run intent-graph.py --write before the intent commit."
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))
        return
    if r.returncode == 0:
        msg = (f"intent graph refreshed after {os.path.basename(os.path.dirname(real))}/intent.md: "
               f"{os.path.relpath(os.path.join(home, 'graph.json'), root)} and graph.html; commit them with the intent.")
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print(f"graph hook: {e}", file=sys.stderr)

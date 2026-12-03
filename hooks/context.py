#!/usr/bin/env python3
"""SessionStart hook: tells Claude, in a few lines, how this repo uses the GDV AI-KIT, so the right
skill loads from plain words ("làm tiếp", "fix bug này") without the person naming it.

Active only when CLAUDE.md has a "## AI-KIT" section. Prints: the config, the person's role from
CLAUDE.local.md, and the open intents (ID, status, title) of the intent home. Never blocks.
With "- ledger: on" it first fast-forwards the ledger worktree from origin (scripts/ledger.py sync, 15 s at most),
so the list shows intents others pushed; offline, it reads the local copy and says so.
"""
import glob, json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(HERE, "..", "scripts", "ledger.py")
ORDER = ["draft", "approved", "specified", "planned", "building", "review", "merged", "testing"]


def repo_root(cwd):
    """The git top level of cwd (a session may run in a subfolder), else cwd."""
    try:
        r = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else cwd
    except Exception:  # noqa: BLE001
        return cwd


def main_root(cwd):
    try:
        r = subprocess.run(["git", "-C", cwd, "rev-parse", "--git-common-dir"], capture_output=True, text=True, timeout=5)
        common = os.path.normpath(os.path.join(cwd, r.stdout.strip())) if r.returncode == 0 and r.stdout.strip() else ""
    except Exception:  # noqa: BLE001
        common = ""
    return os.path.dirname(common) if os.path.basename(common) == ".git" else cwd


def section(path, name):
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return None
    m = re.search(rf"^## {re.escape(name)}\s*$(.*?)(?=^## |\Z)", text, re.S | re.M)
    return dict(re.findall(r"^-[ \t]*([a-z-]+):[ \t]*(\S[^#\n]*?)[ \t]*(?:#.*)?$", m.group(1), re.M)) if m else None


def front(path):
    try:
        text = open(path, encoding="utf-8").read(4000)
    except OSError:
        return {}
    m = re.match(r"---\s*\n(.*?)\n---", text, re.S)
    return dict(re.findall(r"^([a-z]+):\s*\"?(.*?)\"?\s*$", m.group(1), re.M)) if m else {}


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        data = {}
    cwd = repo_root(data.get("cwd") or os.getcwd())
    kit = section(os.path.join(cwd, "CLAUDE.md"), "AI-KIT")
    if kit is None:
        return
    me = section(os.path.join(cwd, "CLAUDE.local.md"), "AI-KIT me") or {}
    home = os.path.normpath(os.path.join(cwd, kit.get("intent-home", "./intent")))
    mode = me.get("mode", "").strip()
    if mode not in ("manual", "semi-auto"):
        mode = kit.get("mode", "manual")
    lines = [f"GDV AI-KIT repo. mode={mode} data-class={kit.get('data-class', 'B?')} "
             f"adapter={kit.get('adapter', 'none')} intent-home={kit.get('intent-home', './intent')} "
             f"role={me.get('role', 'not set (run /ship-init)')}."]
    if (kit.get("ledger") or "").strip().lower() == "on" and kit.get("data-class", "").strip().upper() != "C":
        lroot = main_root(cwd)   # a worktree session: the ledger lives under the main worktree
        try:
            r = subprocess.run([sys.executable, LEDGER, "sync"], cwd=lroot, capture_output=True, text=True, timeout=15)
            if r.stdout.strip():
                lines.append(r.stdout.strip().splitlines()[-1])
        except subprocess.SubprocessError:
            lines.append("ledger: not synced (timeout); reading the local copy")
        home = os.path.normpath(os.path.join(lroot, kit.get("intent-home", "./.ai-ledger/intent")))
        if not os.path.isdir(os.path.join(lroot, ".ai-ledger")):
            lines.append("ledger: on, but the worktree .ai-ledger/ is missing: run scripts/ledger.py init (or /ship-doctor).")
    if kit.get("data-class", "").strip().upper() == "C":
        lines.append("Data class C: the customer forbids AI on this project. Do not read or change the code.")
    else:
        lines.append("Pick the skill from the person's words: idea → ship-intent, spec/design → ship-spec, "
                     "ticket/implement/fix → ship-build, review/push/PR → ship-review, test/QC/bug → ship-test; "
                     "unsure → /ship-anything. Gates (push without review, main branch, production, protected paths) are hooks.")
        if not os.path.isdir(home):
            lines.append(f"Intent home {home} not found (a docs repo not cloned?).")
        else:
            open_ = []
            for f in sorted(glob.glob(os.path.join(glob.escape(home), "*", "intent.md"))):
                fm = front(f)
                st = fm.get("status", "draft")
                if st in ORDER:
                    par = fm.get("parent", "").split("#")[0].strip().strip('"')
                    open_.append(f"{fm.get('id') or os.path.basename(os.path.dirname(f))} [{st}]"
                                 f"{' (part of ' + par + ')' if par else ''} {fm.get('title', '')[:60]}")
            if open_:
                lines.append("Open intents: " + "; ".join(open_[:15]) + (f" (+{len(open_) - 15} more)" if len(open_) > 15 else ""))
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "\n".join(lines)}}))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print(f"context hook: {e}", file=sys.stderr)

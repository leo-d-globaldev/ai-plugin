#!/usr/bin/env python3
"""SessionStart hook: tells Claude, in a few lines, how this repo uses the GDV AI-KIT, so the right
skill loads from plain words ("làm tiếp", "fix bug này") without the person naming it.

Active only when CLAUDE.md has a "## AI-KIT" section. Prints: the config, the person's role from
CLAUDE.local.md, and the open intents (ID, status, title) of the intent home, and one KB line (scripts/kb.py check
--brief: modules, approval, stale cards, deltas to apply) when the hub has a KB, and one line when merged branches or
worktrees are left (scripts/branch-cleanup.py brief). Never blocks.
With a hub (`- hub: branch|repo`, or the old `- ledger: on`) it first fast-forwards the hub from origin (scripts/ledger.py sync, 15 s at most),
so the list shows intents others pushed; offline, it reads the local copy and says so.
"""
import glob, json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(HERE, "..", "scripts", "ledger.py")
KBPY = os.path.join(HERE, "..", "scripts", "kb.py")
CLEANUP = os.path.join(HERE, "..", "scripts", "branch-cleanup.py")
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import ledger as L  # noqa: E402
import local_state as LS  # noqa: E402
ORDER = ["draft", "approved", "specified", "planned", "building", "review", "merged", "testing"]


def repo_root(cwd):
    """The git top level of cwd (a session may run in a subfolder), else cwd."""
    try:
        r = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, encoding="utf-8", errors="surrogateescape", timeout=5)
        return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else cwd
    except Exception:  # noqa: BLE001
        return cwd


def main_root(cwd):
    try:
        r = subprocess.run(["git", "-C", cwd, "rev-parse", "--git-common-dir"], capture_output=True, encoding="utf-8", errors="surrogateescape", timeout=5)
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
        data = json.load(sys.stdin.buffer)   # bytes: the host writes UTF-8 whatever the system encoding is
    except ValueError:
        data = {}
    cwd = repo_root(data.get("cwd") or os.getcwd())
    kit = section(os.path.join(cwd, "CLAUDE.md"), "AI-KIT")
    if kit is None:
        return
    if kit.get("data-class", "").strip().upper() != "C":
        try:
            LS.ensure(cwd)   # with its own .gitignore, before a skill writes a scratch file or a lock there
        except OSError:
            pass
    me = section(os.path.join(cwd, "CLAUDE.local.md"), "AI-KIT me") or {}
    home = os.path.normpath(os.path.join(cwd, (kit.get("intent-home") or "./intent").split()[0]))
    mode = me.get("mode", "").strip()
    if mode not in ("manual", "semi-auto"):
        mode = kit.get("mode", "manual")
    lines = [f"GDV AI-KIT repo. mode={mode} data-class={kit.get('data-class', 'B?')} "
             f"adapter={kit.get('adapter', 'none')} intent-home={kit.get('intent-home', './intent')} "
             f"role={me.get('role', 'not set (run /ship-init)')}."]
    # a QC repo whose project keeps its hub elsewhere (/ship-test --setup): no hub, no intents, and not a legacy layout
    qc_only = (kit.get("qc-repo", "").split() or [""])[0].strip("`\"'") in (".", "./") and not any(kit.get(k) for k in ("hub", "ledger", "intent-home"))
    if qc_only and kit.get("data-class", "").strip().upper() != "C":
        lines = [f"GDV AI-KIT QC repo (test code only). mode={mode} data-class={kit.get('data-class', 'B?')}. Its intents live in "
                 "the project it tests: run the /ship-* commands from that project's folder (named in this CLAUDE.md), and "
                 "do not set up a hub here."]
    elif kit.get("data-class", "").strip().upper() != "C":
        lroot = main_root(cwd)   # a worktree session: the hub's worktree lives under the main worktree
        try:
            h = L.hub(lroot)
        except Exception:  # noqa: BLE001
            h = {"kind": "none"}
        if h["kind"] in ("branch", "repo"):
            try:
                r = subprocess.run([sys.executable, LEDGER, "sync"], cwd=lroot, capture_output=True, text=True, timeout=15)
                if r.stdout.strip():
                    lines.append(r.stdout.strip().splitlines()[-1])
            except subprocess.SubprocessError:
                lines.append("hub: not synced (timeout); reading the local copy")
            home = h["intent_home"]
            if h["kind"] == "branch" and not os.path.isdir(os.path.join(lroot, ".ai-ledger")):
                lines.append("hub: branch, but the worktree .ai-ledger/ is missing: run scripts/ledger.py init (or /ship-doctor).")
            if h["kind"] == "repo":
                if not os.path.isdir(h["gitroot"]):
                    lines.append(f"hub: repo, but {h['gitroot']} is not here: clone it, or run scripts/ledger.py init --create-hub (or /ship-init).")
                elif not L.has_remote(lroot):
                    lines.append("hub: the hub repo has no remote 'origin' yet: others cannot see the intents (add it and push).")
                if any(fs for p in LS.dirs(lroot, "worklog-pending") for _, _, fs in os.walk(p)):
                    lines.append("hub: work log records wait in .ai-local/worklog-pending/ until the hub is reachable.")
        if h["kind"] in ("branch", "repo"):
            try:   # one line: modules, approval, stale cards, deltas to apply; silent when the project has no KB yet
                r = subprocess.run([sys.executable, KBPY, "check", "--brief", "--dir", lroot], capture_output=True, text=True, timeout=8)
                if r.stdout.strip() and "no KB" not in r.stdout:
                    lines.append(r.stdout.strip().splitlines()[0] + " (/ship-kb)")
            except (subprocess.SubprocessError, OSError):
                pass
        if h["kind"] == "legacy":
            lines.append("Legacy layout (no `hub:` in AI-KIT): run /ship-init once to set the hub and move intents and the work log.")
    if kit.get("data-class", "").strip().upper() != "C":
        try:   # one line when finished branches or worktrees are left; it fetches at most once a day and limits itself to 8 s
            r = subprocess.run([sys.executable, CLEANUP, "brief"], cwd=cwd, capture_output=True, encoding="utf-8", errors="replace", timeout=10)
            if r.returncode == 0 and r.stdout.strip():
                lines.append(r.stdout.strip().splitlines()[0])
        except (subprocess.SubprocessError, OSError):
            pass
    if kit.get("data-class", "").strip().upper() == "C":
        lines.append("Data class C: the customer forbids AI on this project. Do not read or change the code.")
    elif not qc_only:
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

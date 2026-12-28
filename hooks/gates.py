#!/usr/bin/env python3
"""Approval gates of the GDV AI-KIT (playbook play "Hooks as approval gates").

PreToolUse hook. Active only in a repo whose CLAUDE.md has a "## AI-KIT" section (the plugin may be
installed for repos that do not use the kit), except the bug-fix lock, which is active whenever
.ai-local/bugfix-lock.json exists.

The folder .ai-local/ was .gdv/ up to 1.12.0; a lock or a review in the old folder still counts, for one release.

Gates:
  review        git push (each pushed branch commit) / gh pr create / glab mr create (HEAD) with no
                review file <sha>.md: in reviews/ of an intent folder, or .ai-local/reviews/; a push whose changes are only under the intent home and .ai/ is exempt
                (written by /ship-review): block (default) or ask, per "review-gate: block|ask|off";
                a recorded review whose verdict is "important" -> ask.
  main-branch   push to main/master/develop, or a push from that branch -> ask
  force-push    git push --force / -f / --force-with-lease / +refspec -> ask
  delete-branch git branch -D, git push --delete, git push origin :branch -> ask; scripts/branch-cleanup.py apply
                -> ask, naming every item; not on its own or with items the command does not spell out -> deny
  hub           the main branch of a hub repo (`hub: repo`, intent home inside it): same rules as ai/ledger
  ledger        the ai/ledger branch (intents and work log, scripts/ledger.py): a push that only sends it needs no
                review and is not a main-branch push; a force push, +refspec, --delete or :ai/ledger aimed at it, or
                git branch -d/-D ai/ledger -> deny (it is the one copy of the intents and records)
  production    deploy commands aimed at production (defaults below, plus bash_gates) -> ask
  protected     Edit/Write of a protected path (default: migrations, infra, CI files) -> ask
  kb-delta      Edit/Write that sets an intent.md to `status: done` while the `## KB delta` of its spec.md is not
                applied and the hub has a KB (kb/modules.yml) -> ask
  bugfix-lock   Edit/Write of a test file while .ai-local/bugfix-lock.json exists -> ask
  tracker       MCP delete/archive tools, and status changes to Done/Closed/Resolved -> ask

"ask" shows a permission prompt to the person; with no person (claude -p, CI) Claude Code treats it
as a denial. "block" denies with the reason. Project additions: .claude/gdv-gates.json and the file in
GDV_GATES_EXTRA, format {"protected_paths": [glob], "bash_gates": [{"gate", "regex", "reason"}],
"tool_gates": [{"gate", "tool_regex", "reason"}]}; "protected_paths": [] turns the default list off.

No third-party packages. An internal error prints a note to stderr and lets the call through.
"""
import fnmatch, json, os, re, subprocess, sys

DEFAULT_PROTECTED = ["**/migrations/**", "**/migration/**", "infra/**", "terraform/**", "**/*.tf",
                     ".github/workflows/**", ".gitlab-ci.yml", "**/Jenkinsfile", "helm/**", "k8s/**"]
DEFAULT_BASH = [
    {"gate": "production", "regex": r"\b(kubectl|helm|oc)\b[^|;&]*\b(prod|production|prd)\b",
     "reason": "A cluster command aimed at production."},
    {"gate": "production", "regex": r"\bterraform\s+(apply|destroy)\b",
     "reason": "terraform apply/destroy changes real infrastructure."},
    {"gate": "production", "regex": r"\b(deploy|release|rollout)\b[^|;&]*\b(prod|production|prd)\b",
     "reason": "A deploy or release to production."},
    {"gate": "production", "regex": r"\bvercel\b[^|;&]*--prod\b|\bnetlify\s+deploy\b[^|;&]*--prod\b",
     "reason": "A production deploy."},
]
TEST_RE = r"(^|/)(tests?|__tests__|spec|specs|e2e)/|(^|/)test_[^/]*$|_test\.[A-Za-z0-9]+$|\.(test|spec)\.[A-Za-z0-9]+$"
MAIN = r"(main|master|develop|trunk)"
LEDGER = "ai/ledger"
LOCAL = (".ai-local", ".gdv")   # the folder of scripts/local_state.py and its old name; this file is also used alone
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


def main_root(cwd):
    """The main worktree of the repo: a session or command inside a linked worktree (.ai-ledger/, a worktree
    session) still finds the CLAUDE.md of the repo."""
    common = git(cwd, "rev-parse", "--git-common-dir")
    if common:
        common = os.path.normpath(os.path.join(cwd, common))
        if os.path.basename(common) == ".git":
            return os.path.dirname(common)
    return ""


def ai_kit(cwd):
    """The AI-KIT section of <cwd>/CLAUDE.md as a dict, or None when the repo does not use the kit."""
    root = git(cwd, "rev-parse", "--show-toplevel") or cwd
    for base in (cwd, root, main_root(cwd)):
        if not base:
            continue
        try:
            text = open(os.path.join(base, "CLAUDE.md"), encoding="utf-8").read()
        except OSError:
            continue
        m = re.search(r"^## AI-KIT\s*$(.*?)(?=^## |\Z)", text, re.S | re.M)
        if m:
            return dict(re.findall(r"^-\s*([a-z-]+):\s*(\S[^#\n]*?)\s*(?:#.*)?$", m.group(1), re.M))
    return None


def git_text(cwd, *args):
    """The output of a git command, or None when it failed. Read as UTF-8 whatever the system encoding is (Windows: cp1252)."""
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, encoding="utf-8", errors="replace", timeout=5)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:  # noqa: BLE001
        return None


def git(cwd, *args):
    return git_text(cwd, *args) or ""


def extra_config(root):
    cfg = {"protected_paths": None, "bash_gates": [], "tool_gates": []}
    for f in (os.path.join(root, ".claude", "gdv-gates.json"), os.environ.get("GDV_GATES_EXTRA") or ""):
        if not f or not os.path.isfile(f):
            continue
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print(f"gates: cannot read {f}: {e}", file=sys.stderr)
            continue
        if "protected_paths" in d:
            cfg["protected_paths"] = (cfg["protected_paths"] or []) + list(d["protected_paths"])
        cfg["bash_gates"] += d.get("bash_gates", [])
        cfg["tool_gates"] += d.get("tool_gates", [])
    return cfg


def out(decision, gate, reason):
    tail = " Ask the person to approve it or do it themselves; do not look for another way around." \
        if decision == "ask" else ""
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny" if decision == "block" else "ask",
        "permissionDecisionReason": f"[gate: {gate}] {reason}{tail}"}}))
    return True


def rel(path, cwd, root):
    """Path relative to the repo root, with / separators (the session may run in a subfolder)."""
    return os.path.relpath(os.path.realpath(os.path.join(cwd, path)), os.path.realpath(root)).replace(os.sep, "/")


def lock_check(tin, cwd, root):
    path = tin.get("file_path") or tin.get("notebook_path")
    return bool(path) and any(one_lock(os.path.join(root, d, "bugfix-lock.json"), path, cwd, root) for d in LOCAL)


def one_lock(lock_file, path, cwd, root):
    if not os.path.isfile(lock_file):
        return False
    try:
        lock = json.load(open(lock_file, encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"gates: cannot read {lock_file}: {e}", file=sys.stderr)
        return False
    r = rel(path, cwd, root)
    if r in [d + "/bugfix-lock.json" for d in LOCAL]:
        return False
    if r in (lock.get("test_files") or []) or re.search(lock.get("test_regex") or TEST_RE, r):
        return out("ask", "bugfix-lock",
                   f"Fixing bug {lock.get('item', '?')}: test files are locked, the fix must not change the tests. "
                   f"{r} is a test file. If the test itself is wrong, stop and tell the person.")
    return False


def protected_check(tin, cwd, root, cfg):
    path = tin.get("file_path") or tin.get("notebook_path")
    if not path:
        return False
    r = rel(path, cwd, root)
    globs = DEFAULT_PROTECTED if cfg["protected_paths"] is None else cfg["protected_paths"]
    for g in globs:
        if fnmatch.fnmatch(r, g) or (g.startswith("**/") and fnmatch.fnmatch(r, g[3:])):
            return out("ask", "protected", f"{r} is a protected path ({g}): migrations, infrastructure and CI "
                                           "changes need a person's approval.")
    return False


def edited_text(tin, before):
    """The text of a file after an Edit, MultiEdit or Write."""
    if "content" in tin:
        return str(tin["content"])
    for e in tin.get("edits") or [tin]:
        old, new = str(e.get("old_string") or ""), str(e.get("new_string") or "")
        if old:
            before = before.replace(old, new, -1 if e.get("replace_all") else 1)
    return before


def intent_status(text):
    """The `status:` of the front matter, or "" (a status line in the body is text)."""
    fm = re.match(r"\ufeff?---[ \t]*\r?\n(.*?)^---", text, re.S | re.M)
    m = re.search(r"^status:[ \t]*[\"']?([\w-]+)", fm.group(1), re.M) if fm else None
    return m.group(1).lower() if m else ""


def kb_delta_check(tin, cwd):
    """An intent goes to done only when the knowledge base says what the change made true."""
    path = os.path.join(cwd, tin.get("file_path") or "")
    if os.path.basename(path) != "intent.md":
        return False
    folder = os.path.dirname(os.path.abspath(path))
    spec = os.path.join(folder, "spec.md")
    kb = os.path.join(os.path.dirname(os.path.dirname(folder)), "kb", "modules.yml")   # next to the intent home
    if not (os.path.isfile(spec) and os.path.isfile(kb)):
        return False
    before = open(path, encoding="utf-8").read() if os.path.isfile(path) else ""
    if intent_status(before) == "done" or intent_status(edited_text(tin, before)) != "done":
        return False
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
    iid = os.path.basename(folder)
    text = open(spec, encoding="utf-8", errors="replace").read()
    try:
        import kb as KB   # only here: every other call stays free of it
    except Exception as e:  # noqa: BLE001  hooks/ copied without scripts/: a gate that cannot check asks
        if not re.search(r"^##\s+KB delta\s*$", text, re.M):
            return False
        return out("ask", "kb-delta", f"{iid} has a `## KB delta` and this copy of the hooks cannot read whether it is applied "
                                      f"(scripts/kb.py: {e}). Check in its spec.md that the delta is applied or `none`.")
    if not KB.open_delta(text):
        return False
    return out("ask", "kb-delta", f"{iid} has a KB delta that is not applied: the knowledge base would keep describing the "
                                  f"system before this change. Run /ship-kb refresh {iid} first, or write `none` in the "
                                  "`## KB delta` of its spec.md when the KB does not change.")


VALUE_OPTS = ("-o", "--push-option", "--repo", "--receive-pack", "--exec")


PUSH_RE = r"\bgit\b[^|;&]*?\bpush\b([^|;&]*)"


def push_segments(cmd):
    """(arguments, command text up to the end of that push) for every `git push` in cmd, in order."""
    return [(clean_args(m.group(1)), cmd[:m.end()]) for m in re.finditer(PUSH_RE, cmd)]


def clean_args(text):
    """The arguments of one push, without option values (-o ci.skip) and quotes."""
    out_, skip = [], False
    for a in (t.strip("'\"") for t in text.split()):
        if skip:
            skip = False
            continue
        if a in VALUE_OPTS:
            skip = True
            continue
        out_.append(a)
    return out_


def push_targets(args, cur):
    """(destination branch, forced by +, deletes) for each refspec of a push; no refspec -> the current branch."""
    pos = [a for a in args if not a.startswith("-")]
    if len(pos) < 2:
        return [] if "--tags" in args else [(cur, False, False)]
    res = []
    for spec in pos[1:]:
        forced = spec.startswith("+")
        src, colon, dst = spec.lstrip("+").partition(":")
        dst = dst if colon else src
        if dst in ("HEAD", "@"):
            dst = cur
        res.append((re.sub(r"^refs/heads/", "", dst), forced, colon and not src))
    return res


def short_opt(args, ch):
    """True when a short option cluster (-f, -fu, -uf) holds ch."""
    return any(re.fullmatch(r"-[A-Za-z]+", a) and ch in a[1:] for a in args)


def push_cwd(prefix, cwd):
    """The folder the last push of prefix runs in: `cd DIR && git push`, `git -C DIR push` (the ledger worktree)."""
    d = cwd
    cds = list(re.finditer(r"(?:^|[;&|]\s*)(?:cd|pushd)\s+(\S+)\s*(?:&&|;)", prefix))
    if cds:
        d = os.path.join(d, cds[-1].group(1).strip("'\""))
    gs = list(re.finditer(r"\bgit\b([^|;&]*?)\bpush\b", prefix))
    o = re.search(r"(?:^|\s)-C\s+(\S+)", gs[-1].group(1)) if gs else None
    if o:
        d = os.path.join(d, o.group(1).strip("'\""))
    return d if os.path.isdir(d) else cwd


def ledger_checks(args, cwd):
    """"deny" (decision printed) for any rewrite or deletion of the ledger, "only" for a push of the ledger alone
    (no review, not the main branch), else None."""
    cur = git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    has_ledger = bool(git(cwd, "rev-parse", "--verify", "--quiet", f"refs/heads/{LEDGER}"))
    forced = any(re.fullmatch(r"--force(-with-lease)?(=.*)?|--force-if-includes", a) for a in args) or short_opt(args, "f")
    every = "--all" in args or "--branches" in args
    if has_ledger and ("--mirror" in args or (every and (forced or "--prune" in args))):
        out("block", "ledger", f"This push can force-update or delete {LEDGER} on the remote; push branches by name.")
        return "deny"
    targets = push_targets(args, cur)
    led = [t for t in targets if t[0] == LEDGER]
    if not led:
        return None
    force = forced or any(t[1] for t in led)
    delete = "--delete" in args or short_opt(args, "d") or any(t[2] for t in led)
    if force or delete:
        out("block", "ledger", f"{LEDGER} holds the only copy of the intents and work log records: it is never "
                               "force-pushed or deleted. Use scripts/ledger.py push (fetch, rebase, push); a conflict is "
                               "resolved by hand.")
        return "deny"
    return "only" if len(led) == len(targets) else None


def hub_checks(args, cwd):
    """The hub repo (its own CLAUDE.md says `hub: repo` and its intent home is inside it) holds documents only and is
    written on its main branch, as ai/ledger is: "deny" for a rewrite or deletion of that branch, "only" for a push
    of that branch alone (no review, not a main-branch ask), else None. A code repo that merely points at a hub
    (its intent home resolves outside the repo) is not a hub repo."""
    hk = ai_kit(cwd) or {}
    if (hk.get("hub") or "").strip().lower() != "repo":
        return None
    top = git(cwd, "rev-parse", "--show-toplevel")
    home = (hk.get("intent-home") or "").split(" ")[0].strip()
    if not top or not home:
        return None   # the hub's own CLAUDE.md names its intent home (create-hub writes it); unset is not a hub repo
    top = os.path.realpath(top)
    home = os.path.realpath(os.path.join(top, home))
    if home != top and not home.startswith(top + os.sep):
        return None   # the intent home is outside this repo: a code repo that points at a hub
    cur = git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    if not re.fullmatch(MAIN, cur or "-"):
        return None
    forced = any(re.fullmatch(r"--force(-with-lease)?(=.*)?|--force-if-includes", a) for a in args) or short_opt(args, "f")
    if "--mirror" in args or (("--all" in args or "--branches" in args) and (forced or "--prune" in args)):
        out("block", "hub", "This push can force-update or delete the main branch of the hub repo; push the branch by name.")
        return "deny"
    targets = push_targets(args, cur)
    mains = [t for t in targets if re.fullmatch(MAIN, t[0])]
    if not mains:
        return None
    delete = "--delete" in args or short_opt(args, "d") or any(t[2] for t in mains)
    if forced or delete or any(t[1] for t in mains):
        out("block", "hub", "The hub repo holds the only copy of the intents and work log records: its main branch is "
                            "never force-pushed or deleted. Use scripts/ledger.py push (fetch, rebase, push).")
        return "deny"
    return "only" if len(mains) == len(targets) else None


def push_checks(cmd, cwd, kit):
    """Every `git push` of the command is checked on its own (a ledger push first must not hide a second push),
    then a PR/MR creation."""
    segs = push_segments(cmd)
    is_pr = re.search(r"\b(gh\s+pr\s+create|glab\s+mr\s+create)\b", cmd)
    for args, prefix in segs:
        if one_push(args, push_cwd(prefix, cwd), kit):
            return True
    return bool(is_pr) and one_push(None, cwd, kit)


def one_push(args, cwd, kit):
    led = ledger_checks(args, cwd) if args is not None else None
    if led is None and args is not None:
        led = hub_checks(args, cwd)
    if led == "deny":
        return True
    if led == "only":
        return False   # no review or main-branch check; the other gates of the command still run (bash_checks)
    if args is not None:
        pos = [a for a in args if not a.startswith("-")]
        if any(re.fullmatch(r"--force(-with-lease)?(=.*)?|-f", a) for a in args) or any(a.startswith("+") for a in pos[1:]):
            return out("ask", "force-push", "A force push rewrites shared history.")
        if "--delete" in args or "-d" in args or any(a.startswith(":") for a in pos[1:]):
            return out("ask", "delete-branch", "This push deletes a remote branch.")
        if any(re.fullmatch(rf"\+?(\S+:)?(refs/heads/)?{MAIN}", a) for a in pos[1:]):
            return out("ask", "main-branch", "Pushing to the main branch skips the PR/MR and its review.")
        if re.fullmatch(MAIN, git(cwd, "rev-parse", "--abbrev-ref", "HEAD") or "-"):
            return out("ask", "main-branch", "The current branch is the main branch: work on a change branch.")
    mode = (kit.get("review-gate") or "block").strip().lower()
    if mode == "off":
        return False
    root = git(cwd, "rev-parse", "--show-toplevel") or cwd
    for name, sha in pushed_commits(args, cwd) if args is not None else [("HEAD", git(cwd, "rev-parse", "HEAD"))]:
        if not sha or docs_only(cwd, sha, kit) or is_ledger(cwd, name):
            continue
        reviews = review_for(cwd, root, sha, kit)
        if not reviews:
            return out("ask" if mode == "ask" else "block", "review",
                       f"{name} ({sha[:8]}) has no AI review here. Run /ship-review on it first (it records "
                       f"reviews/{sha[:8]}...md with the intent), then push again. Reviewed on another machine: run "
                       "scripts/ledger.py sync first. Code committed after a review needs a new review; intent and .ai/ "
                       "files committed after it do not.")
        if any(is_important(t) for t in reviews):
            return out("ask", "review", f"The review of {name} ({sha[:8]}) has Important findings. The Dev lead "
                                        "decides whether this push goes ahead.")
    return False


def doc_prefixes(kit):
    home = (kit.get("intent-home") or "./intent").split()[0]
    prefixes = [".ai/"]
    if not home.startswith(".."):
        prefixes.append(os.path.normpath(home).replace(os.sep, "/").rstrip("/") + "/")
    return prefixes


def only_docs(cwd, base, sha, kit):
    """True when base..sha changes at least one file and every changed file is under the intent home or .ai/."""
    files = [f for f in git(cwd, "diff", "--name-only", base, sha).splitlines() if f]
    pre = doc_prefixes(kit)
    return bool(files) and all(any(f.startswith(p) for p in pre) for f in files)


def is_important(text):
    verdict = re.search(r"^Verdict:\s*(\S+)", text, re.M | re.I)
    return bool(verdict) and verdict.group(1).lower().startswith("important")


def intent_home(kit):
    on_branch = (kit.get("hub") or "").strip().lower() == "branch" or (kit.get("ledger") or "").strip().lower() == "on"
    return (kit.get("intent-home") or ("./.ai-ledger/intent" if on_branch else "./intent")).split()[0]


def review_dirs(cwd, root, kit):
    """The folders that hold review files: reviews/ of each intent folder (the intent home is relative to this
    checkout, or to the main one when this is a linked worktree: .ai-ledger/ and a hub repo are next to that one),
    then the local folder and its old name."""
    dirs = []
    for h in dict.fromkeys(os.path.realpath(os.path.join(b, intent_home(kit))) for b in (root, main_root(cwd)) if b):
        try:
            dirs += [os.path.join(h, i, "reviews") for i in sorted(os.listdir(h))]
        except OSError:
            continue
    return dirs + [os.path.join(root, d, "reviews") for d in LOCAL]


def committed_reviews(cwd, sha, kit):
    """{reviewed commit: [path]} of the review files in the tree of SHA: with no hub they are committed on the branch
    they are about, which need not be the one checked out."""
    home = os.path.normpath(intent_home(kit)).replace(os.sep, "/")
    found = {}
    if not home.startswith(("..", "/")):
        for f in git(cwd, "-c", "core.quotePath=off", "ls-tree", "-r", "--full-tree", "--name-only", sha, "--", home).splitlines():
            m = re.search(r"/reviews/([0-9a-f]{40,64})\.md$", f)
            if m:
                found.setdefault(m.group(1), []).append(f)
    return found


def review_for(cwd, root, sha, kit):
    """The texts of the reviews of sha, or of its nearest reviewed ancestor when only documents (intent home, .ai/:
    status, links.md, work-log records) were committed since that review. Empty when there is none. A commit reviewed
    in more than one place (an old and a new folder) gives them all: one that says important is enough to ask."""
    dirs, tree = [d for d in review_dirs(cwd, root, kit) if os.path.isdir(d)], committed_reviews(cwd, sha, kit)

    unread = "Verdict: important (the file cannot be read)"   # its verdict is not known: ask

    def texts(c):
        res = [git_text(cwd, "show", f"{sha}:{f}") for f in tree.get(c, [])]
        res = [unread if t is None else t for t in res]
        for f in (os.path.join(d, c + ".md") for d in dirs):
            if os.path.isfile(f):
                try:
                    res.append(open(f, encoding="utf-8", errors="replace").read())
                except OSError:
                    res.append(unread)
        return res
    if texts(sha):
        return texts(sha)
    for anc in git(cwd, "rev-list", "--first-parent", "--max-count=50", sha).splitlines()[1:]:
        if texts(anc):
            return texts(anc) if only_docs(cwd, anc, sha, kit) else []
    return []


def docs_only(cwd, sha, kit):
    """True when every change sha brings over the main branch is under the intent home or .ai/ (documents:
    BA and QC commits need no AI code review)."""
    base = ""
    for ref in ("origin/HEAD", "origin/main", "origin/master", "main", "master"):
        if git(cwd, "rev-parse", "--verify", "--quiet", ref):
            base = git(cwd, "merge-base", ref, sha)
            break
    if not base or base == sha:
        return False
    return only_docs(cwd, base, sha, kit)


def is_tag(cwd, name):
    try:
        return subprocess.run(["git", "-C", cwd, "show-ref", "--verify", "--quiet", f"refs/tags/{name}"],
                              capture_output=True, timeout=5).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def is_ledger(cwd, name):
    return re.sub(r"^refs/heads/", "", name) == LEDGER or (name in ("HEAD", "@") and
                                                           git(cwd, "rev-parse", "--abbrev-ref", "HEAD") == LEDGER)


def pushed_commits(args, cwd):
    """(name, commit sha) for each branch a git push sends. No refspec -> HEAD (also with --follow-tags).
    --tags alone pushes only tags. Tags are not reviewed."""
    pos = [a for a in args if not a.startswith("-")]
    specs = pos[1:]
    if not specs:
        return [] if "--tags" in args else [("HEAD", git(cwd, "rev-parse", "HEAD"))]
    res = []
    for spec in specs:
        src = spec.lstrip("+").split(":", 1)[0]
        if not src or src.startswith("refs/tags/") or is_tag(cwd, src):
            continue
        res.append((src, git(cwd, "rev-parse", "--verify", "--quiet", f"{src}^{{commit}}")))
    return res


LEDGER_LOCAL = (
    # delete, rename over, copy over, or reset the local ledger branch; or move its ref by hand
    r"\bgit\b[^|;&]*\bbranch\b(?=[^|;&]*\s(-[A-Za-z]*[DdMmCf][A-Za-z]*|--delete|--move|--copy|--force)\b)[^|;&]*",
    r"\bgit\b[^|;&]*\b(checkout|switch)\b(?=[^|;&]*\s(-[A-Za-z]*[BC][A-Za-z]*|--force-create)\b)[^|;&]*",
    r"\bgit\b[^|;&]*\bupdate-ref\b[^|;&]*",
)


def ledger_local(cmd):
    for rx in LEDGER_LOCAL:
        for m in re.finditer(rx, cmd):
            words = [w.strip("'\"") for w in m.group(0).split()]
            if any(re.sub(r"^refs/heads/", "", w) == LEDGER for w in words):
                return True
    return False


_ARG = r"""(?:'[^'\n]*'|"[^"$`\\\n]*"|[^\s'"$`\\;|&<>(){}*?\[\]#~]+)"""
CLEANUP_ALONE = re.compile(   # [cd DIR &&] [approval token] [python3] .../branch-cleanup.py apply ID... [2>&1]
    rf"""\s*(?:cd\s+{_ARG}\s*&&\s*)?(?:GDV_APPROVED=[\w-]+\s+)?(?:[\w./-]*python[\d.]*\s+)?"""
    r"""(?:"(?:[^"$`\n]|\$\{CLAUDE_PLUGIN_ROOT\})*branch-cleanup\.py"|'[^'\n]*branch-cleanup\.py'|[\w./@+-]*branch-cleanup\.py)"""
    rf"""\s+apply((?:[ \t]+{_ARG})*?)[ \t]*(?:2>&1)?\s*""")
# commands that only read the script, name it in a message, or commit it; anything else that holds both words is suspect
READER = re.compile(r"(?:git\s+(?:commit|log|show|diff|grep|add|status|blame)|grep|rg|cat|sed|head|tail|wc|echo|ls|cd|[\w./-]*python[\d.]*\s+-m\s+py_compile)(?:\s|$)")
# text the shell passes on as it is: $(cat <<'EOF' ... EOF) as an argument, git commit -F - <<'EOF' ... EOF, and -m '...'
INERT = re.compile(r"\$\(cat <<'(\w+)'\n.*?\n\1\n\s*\)|(?<=\s)(?:-F|--file)[ =]?-[ \t]+<<'(\w+)'\n.*?\n\2(?=\n|$)|(?<=\s)-a?m\s*'[^']*'", re.S)


def only_reads(cmd):
    """True when every part of CMD is a READER and nothing in it runs another command inside (`..`, $(..), <(..))."""
    if re.search(r"[`$]|[<>]\(", cmd):
        return False
    parts = [p.strip() for p in re.split(r"[;|&\n]", cmd.replace("2>&1", ""))]   # split, not one pattern: that can take forever
    return all(READER.match(p) for p in parts if p)


# the word after the script's name (a redirection may stand between), and a word the shell passes on exactly as it is written
CLEANUP_WORD = re.compile(r"""branch-cleanup\.py["']*[ \t]+(?:\d?>>?[ \t]*[^\s<>]+[ \t]+)*([^\s<>]+)""")
PLAIN = re.compile(r"""(['"]?)(?:[\w./@+:=,-]|[^\x00-\x7f])*\1""")
# words that may stand before a program that is run: the shell's own, NAME=VALUE, options and their numbers, and programs that start another
BEFORE_RUN = re.compile(r"if|then|else|elif|do|while|until|!|\{\}?|\w+=.*|-.+|\d+[smh]?|\$.*|"
                        r"(?:.*/)?(?:python[\d.]*|(?:ba|z|da|k)?sh|sudo|env|time|timeout|nice|nohup|exec|eval|command|xargs)", re.S)


def cleanup_hidden(text):
    """True when branch-cleanup.py is run with a first word that the shell still changes ($A, app\\ly, ap''ply) or that xargs adds:
    it may be `apply`. A script name that the shell puts together, or a runner not listed above, is not seen: a reminder, not a wall."""
    for part in re.split(r"[;|&\n()]", text.replace("\\\n", " ").replace("2>&1", "")):
        before, found, _ = part.partition("branch-cleanup.py")
        if not found:
            continue
        for q in "\"'":   # cut the word that holds the script: from its open quote, else from the last space
            if before.count(q) % 2:
                before = before[:before.rindex(q)]
                break
        else:
            before = before[:max(before.rfind(c) for c in " \t`") + 1]
        words = [w.strip("\"'`") for w in before.split()]
        if not all(BEFORE_RUN.fullmatch(w) for w in words if w):
            continue
        m = CLEANUP_WORD.search(part)
        if "xargs" in words or (m and not PLAIN.fullmatch(m[1])):
            return True
    return False


def cleanup_check(cmd):
    """branch-cleanup.py apply deletes from inside Python, where the other rules cannot see it. The prompt is the person's
    last look, so it names every item; a command it could not name in full is blocked, not asked."""
    rest = re.sub(r"\bgit\s+apply\b", "git", INERT.sub("TEXT", cmd))
    named = rest.partition("branch-cleanup.py")[2]
    if only_reads(rest) or not (re.search(r"\bapply\b", named) or cleanup_hidden(rest)):
        return False
    m = CLEANUP_ALONE.fullmatch(cmd)
    ids = [re.fullmatch(r"(worktree|branch|origin):(.+)@([0-9a-f]{40,64})", a[1:-1] if a[0] in "'\"" else a)
           for a in re.findall(_ARG, m.group(1))] if m else []
    if not ids or not all(ids):
        return out("block", "delete-branch", "Run branch-cleanup.py apply on its own, with the full ids of the ticked items written out "
                                             "(KIND:NAME@COMMIT, each in single quotes): the prompt has to name everything it deletes. "
                                             "Only mentioning it in a text? Put the text in a file (git commit -F, gh pr create --body-file).")
    return out("ask", "delete-branch", "This deletes " + ", ".join(
        f"{i[1]} {re.sub(r'[^ -~]', lambda c: c[0] if c[0].isprintable() else '?', i[2])} ({i[3][:7]})" for i in ids) + ". Compare with what was ticked.")


def bash_checks(cmd, cwd, kit, cfg):
    if ledger_local(cmd):
        return out("block", "ledger", f"{LEDGER} holds the only copy of the intents and work log records: it is not "
                                      "deleted, renamed over, reset or moved by hand. Use scripts/ledger.py.")
    if cleanup_check(cmd):
        return True
    if push_checks(cmd, cwd, kit):
        return True
    if re.search(r"\bgit\s+branch\s+(-D|--delete\s+--force|-d)\b", cmd):
        return out("ask", "delete-branch", "Deleting a branch can lose unreviewed work.")
    for g in DEFAULT_BASH + cfg["bash_gates"]:
        if re.search(g["regex"], cmd, re.I):
            return out("ask", g.get("gate", "custom"), g.get("reason", "A gated command."))
    return False


DONE = r"^\s*(done|closed?|resolved|complete[d]?)\s*$"


def tool_checks(tool, tin, cfg):
    bare = tool.split("__")[-1]
    for g in cfg["tool_gates"]:
        if re.search(g["tool_regex"], tool, re.I):
            return out("ask", g.get("gate", "custom"), g.get("reason", "A gated tool."))
    if re.search(r"(^|_)(delete|archive|remove|destroy)|^delete|Delete|Archive", bare):
        return out("ask", "tracker-delete", f"{bare} deletes or archives data. A person does it.")
    if re.search(r"transition|update_item|updateJiraIssue|editJiraIssue", bare, re.I):
        for k in ("to_status_name", "status", "status_name", "transition", "transitionName"):
            v = tin.get(k)
            if isinstance(v, dict):
                v = v.get("name") or v.get("id")
            if v is not None and re.search(DONE, str(v), re.I):
                return out("ask", "tracker-done", "Closing a ticket (Done) is a person's acceptance.")
        if re.search(r"transitionJiraIssue", bare) or "to_status_id" in tin or "status_id" in tin:
            return out("ask", "tracker-done", "A status change passed by id cannot be checked; a person confirms it.")
    return False


def pre(data):
    tool, tin = data.get("tool_name", ""), data.get("tool_input") or {}
    cwd = data.get("cwd") or os.getcwd()
    root = git(cwd, "rev-parse", "--show-toplevel") or cwd
    if tool in EDIT_TOOLS and lock_check(tin, cwd, root):
        return
    kit = ai_kit(cwd)
    if kit is None:
        return
    cfg = extra_config(root)
    if tool in EDIT_TOOLS:
        protected_check(tin, cwd, root, cfg) or kb_delta_check(tin, cwd)
    elif tool == "Bash":
        bash_checks(str(tin.get("command", "")), cwd, kit, cfg)
    elif tool.startswith("mcp__"):
        tool_checks(tool, tin, cfg)


def main():
    try:
        data = json.load(sys.stdin.buffer)   # bytes: the host writes UTF-8 whatever the system encoding is
    except Exception:  # noqa: BLE001
        return 0
    try:
        pre(data)
    except Exception as e:  # noqa: BLE001
        print(f"gates: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

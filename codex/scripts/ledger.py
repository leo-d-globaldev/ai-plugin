#!/usr/bin/env python3
"""The ledger: one orphan branch, ai/ledger, that holds every intent and work log record of a repo (GDV AI-KIT).

  ledger.py init [--create-hub PATH [--key K=V ...] [--repo NAME=URL ...]]
                                    create the branch (or join the one on origin), add the worktree .ai-ledger/;
                                    kind repo: check the hub repo; --create-hub makes a new hub repo locally
  ledger.py commit -m MSG PATH...   commit PATH (relative to the ledger root, or absolute) on the ledger
  ledger.py push [--if-ahead] [--tries N]
                                    fetch, rebase on origin/ai/ledger, push; never --force. A rebase conflict
                                    is aborted and listed (exit 2): a person resolves it
  ledger.py sync                    fast-forward the worktree from origin (offline: one line, exit 0)
  ledger.py status                  branch, worktree, ahead/behind, lock (read by /ship-doctor)
  ledger.py migrate [--from REF ...] [--to-hub PATH]
                                    copy intent/ and .ai/worklog/ of the main branch and every other branch
                                    (default) onto the ledger: same path and content once, different content
                                    -> the newest commit's version, listed. A path the ledger already has is
                                    never overwritten (safe to run again). Deletes nothing

The hub (CONVENTIONS section 2): one place per project for intent/, kb/ and .ai/worklog/. Kind branch: the orphan
branch ai/ledger of the code repo, worktree .ai-ledger/ (as before). Kind repo (`- hub: repo`): a separate docs
repo whose main branch is written directly, with the same fetch, rebase and push (never --force). `- ledger: on`
without `hub:` means kind branch; any other config keeps working as kind branch for the commands below.

Why: work log records and intents written on feature branches are lost to metrics when the branch is not
merged, and the numbers depend on the branch you stand on. With "- ledger: on" in the AI-KIT section, the
intent home is ./.ai-ledger/intent and records go to .ai-ledger/.ai/worklog/; metrics.py reads the ledger ref.
Layout on the branch: intent/<ID>/..., .ai/worklog/YYYY-MM/*.json. The branch is never merged into main and
never force-pushed (hooks/gates.py and scripts/pre-push.sh deny it). Writers on one machine share the
worktree; a file lock (.ai-local/ledger.lock) serialises commit, push and sync.
Run from anywhere in the repo, or in a linked worktree of it: the ledger lives under the main worktree.
No third-party packages.
"""
import argparse, os, re, shutil, subprocess, sys, tempfile, time, unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import local_state as LS  # noqa: E402

BRANCH = "ai/ledger"
DIR = ".ai-ledger"
REMOTE = "origin"
ZERO_KEEP = (".keep",)
MAINS = ("main", "master", "develop", "trunk")


def git(cwd, *args, timeout=60, inp=None, env=None):
    # git speaks UTF-8 for names and messages, whatever Python's default is (cp1252 on Windows)
    text = {"encoding": "utf-8", "errors": "surrogateescape"} if inp is None or isinstance(inp, str) else {}
    try:
        return subprocess.run(["git", "-C", cwd, *args], capture_output=True, timeout=timeout, input=inp, env=env, **text)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(args, 124, "", str(e))


def out(cwd, *args, timeout=60):
    r = git(cwd, *args, timeout=timeout)
    return r.stdout.strip() if r.returncode == 0 else ""


def main_root(path):
    """The main worktree of the repo that holds path (the ledger lives there), else the toplevel, else path."""
    top = out(path, "rev-parse", "--show-toplevel") or path
    common = out(path, "rev-parse", "--git-common-dir")
    if common:
        common = os.path.normpath(os.path.join(path, common))
        if os.path.basename(common) == ".git" and os.path.isdir(common):
            return os.path.dirname(common)
    return top


def kit(root):
    try:
        text = open(os.path.join(root, "CLAUDE.md"), encoding="utf-8").read()
    except OSError:
        return None
    m = re.search(r"^## AI-KIT\s*$(.*?)(?=^## |\Z)", text, re.S | re.M)
    return dict(re.findall(r"^-[ \t]*([a-z-]+):[ \t]*(\S[^#\n]*?)[ \t]*(?:#.*)?$", m.group(1), re.M)) if m else None


def hub(root):
    """The hub of the project that code repo ROOT (a main worktree) belongs to. Keys: kind (branch | repo | legacy |
    none), code_root, gitroot (the repo that holds the hub), work (the folder the hub files are written in), branch,
    intent_home, kb, worklog. Kind legacy (an AI-KIT section without hub: and without ledger: on) and none (no section)
    run the ledger commands as kind branch, as before."""
    k = kit(root)
    kind = "none" if k is None else "legacy"
    v = ((k or {}).get("hub") or "").strip().lower()
    if v in ("branch", "repo"):
        kind = v
    elif k is not None and ((k.get("ledger") or "off").strip().lower() == "on"):
        kind = "branch"
    default_home = "./.ai-ledger/intent" if kind == "branch" else "./intent"
    home = os.path.normpath(os.path.join(root, ((k or {}).get("intent-home") or default_home).split()[0]))
    if kind == "repo":
        hroot = os.path.dirname(home)
        branch = out(hroot, "rev-parse", "--abbrev-ref", "HEAD") if os.path.isdir(hroot) else ""
        return {"kind": kind, "code_root": root, "gitroot": hroot, "work": hroot, "branch": branch,
                "intent_home": home, "kb": os.path.join(hroot, "kb"), "worklog": os.path.join(hroot, ".ai", "worklog")}
    wt = os.path.join(root, DIR)
    return {"kind": kind, "code_root": root, "gitroot": root, "work": wt, "branch": BRANCH, "intent_home": home,
            "kb": os.path.join(wt, "kb"), "worklog": os.path.join(wt, ".ai", "worklog")}


def enabled(root):
    return hub(root)["kind"] in ("branch", "repo")


def worktree(root):
    return hub(root)["work"]


def has_worktree(root):
    h = hub(root)
    wt = h["work"]
    if not os.path.isdir(wt) or os.path.realpath(out(wt, "rev-parse", "--show-toplevel") or "") != os.path.realpath(wt):
        return False
    if h["kind"] == "repo":
        return h["branch"] in MAINS or bool(h["branch"]) and h["branch"] == _default_branch(wt)
    return out(wt, "rev-parse", "--abbrev-ref", "HEAD") == BRANCH


def _default_branch(gitroot):
    return re.sub(r"^origin/", "", out(gitroot, "rev-parse", "--abbrev-ref", "origin/HEAD") or "")


def has_remote(root):
    return REMOTE in out(hub(root)["gitroot"], "remote").split()


def exists(root, ref):
    return git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}").returncode == 0


def ref(root):
    """The hub ref to read: the local branch, or origin's when it is ahead of it; None when neither exists."""
    h = hub(root)
    g, br = h["gitroot"], h["branch"]
    loc, rem = f"refs/heads/{br}", f"refs/remotes/{REMOTE}/{br}"
    have_l, have_r = exists(g, loc), exists(g, rem)
    if have_l and have_r:
        return rem if git(g, "merge-base", "--is-ancestor", loc, rem).returncode == 0 else loc
    return loc if have_l else (rem if have_r else None)


def ahead_behind(root):
    """(commits on the local hub branch not on origin, commits on origin not local); no remote ref -> (all, 0)."""
    h = hub(root)
    g, br = h["gitroot"], h["branch"]
    loc, rem = f"refs/heads/{br}", f"refs/remotes/{REMOTE}/{br}"
    if not br or not exists(g, loc):
        return 0, 0
    if not exists(g, rem):
        n = out(g, "rev-list", "--count", loc)
        return int(n or 0), 0
    a, _, b = out(g, "rev-list", "--left-right", "--count", f"{loc}...{rem}").partition("\t")
    return int(a or 0), int(b or 0)


class Lock:
    """Exclusive lock on <hub repo>/.ai-local/ledger.lock (the code repo for kind branch); waits up to `wait` seconds.
    Where a kit up to 1.12.0 has run (a .gdv/ folder in the hub repo or in the code repo), .gdv/ledger.lock is taken
    first, so a session still running that version is excluded."""

    def __init__(self, root, wait=60, gitroot=None):
        g = gitroot or hub(root)["gitroot"]
        self.paths = [LS.path(g, "ledger.lock")]
        if any(os.path.isdir(os.path.join(r, LS.OLD)) for r in (g, root)):
            made = not os.path.isdir(os.path.join(g, LS.OLD))
            os.makedirs(os.path.join(g, LS.OLD), exist_ok=True)
            if made:
                with open(os.path.join(g, LS.OLD, ".gitignore"), "w", encoding="utf-8") as fh:
                    fh.write("*\n")
            self.paths.insert(0, os.path.join(g, LS.OLD, "ledger.lock"))
        self.wait, self.held = wait, []

    def __enter__(self):
        end = time.time() + self.wait
        for path in self.paths:
            fh = open(path, "a+")
            while True:
                try:
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.held.append(fh)
                    break
                except OSError:
                    if time.time() > end:
                        fh.close()
                        self.__exit__()
                        raise SystemExit(f"ledger: busy ({path} held for over {self.wait}s by another session)")
                    time.sleep(0.1)
        return self

    def __exit__(self, *exc):
        while self.held:
            fh = self.held.pop()
            try:
                if os.name == "nt":
                    import msvcrt
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh, fcntl.LOCK_UN)
            finally:
                fh.close()


def exclude(root):
    """Hide .ai-ledger/ from git status on every branch, without a commit (the repo's info/exclude)."""
    common = os.path.normpath(os.path.join(root, out(root, "rev-parse", "--git-common-dir") or ".git"))
    f = os.path.join(common, "info", "exclude")
    os.makedirs(os.path.dirname(f), exist_ok=True)
    try:
        lines = open(f, encoding="utf-8").read().splitlines()
    except OSError:
        lines = []
    if f"/{DIR}/" not in lines:
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(("\n" if lines and lines[-1] else "") + f"/{DIR}/\n")


def _orphan(root):
    """Create refs/heads/ai/ledger as a root commit holding intent/.keep, kb/.keep and .ai/worklog/.keep."""
    blob = git(root, "hash-object", "-w", "--stdin", inp="").stdout.strip()
    keep = git(root, "mktree", inp=f"100644 blob {blob}\t.keep\n").stdout.strip()
    ai = git(root, "mktree", inp=f"040000 tree {keep}\tworklog\n").stdout.strip()
    top = git(root, "mktree", inp=f"040000 tree {ai}\t.ai\n040000 tree {keep}\tintent\n040000 tree {keep}\tkb\n").stdout.strip()
    c = git(root, "commit-tree", top, "-m", "docs(ledger): start the ledger")
    if c.returncode != 0:
        raise SystemExit("ledger: cannot create the branch: " + (c.stderr.strip() or "commit-tree failed"))
    git(root, "update-ref", f"refs/heads/{BRANCH}", c.stdout.strip(), "")


def init(root, create=None, keys=(), repos=()):
    h = hub(root)
    if create:
        return create_hub(root, create, keys, repos)
    if h["kind"] == "repo":
        g = h["gitroot"]
        if not os.path.isdir(g):
            raise SystemExit(f"ledger: the hub {g} is not here: clone it (git clone URL {g}) or create it "
                             f"(ledger.py init --create-hub {g})")
        if not has_worktree(root):
            raise SystemExit(f"ledger: the hub {g} must be a git repo checked out on its main branch "
                             f"(now: {h['branch'] or 'not a git repo'}); switch it to main and run init again")
        print(f"ledger: hub repo {g} on {h['branch']} ready" + ("" if has_remote(root) else
              " (no remote 'origin' yet: add it and push, others cannot see the hub)"))
        return 0
    if has_worktree(root):
        exclude(root)
        print(f"ledger: worktree {DIR}/ on {BRANCH} ready")
        return 0
    wt = worktree(root)
    if os.path.exists(wt) and os.listdir(wt):
        raise SystemExit(f"ledger: {DIR}/ exists and is not the ledger worktree; move it away and run init again")
    remote = has_remote(root)
    if remote:
        git(root, "fetch", "-q", REMOTE, f"+refs/heads/{BRANCH}:refs/remotes/{REMOTE}/{BRANCH}", timeout=30)
    loc, rem = f"refs/heads/{BRANCH}", f"refs/remotes/{REMOTE}/{BRANCH}"
    created = joined = False
    if not exists(root, loc):
        if remote and exists(root, rem):
            git(root, "branch", "-q", BRANCH, f"{REMOTE}/{BRANCH}")
            joined = True
        else:
            _orphan(root)
            created = True
    git(root, "worktree", "prune")
    r = git(root, "worktree", "add", "-q", wt, BRANCH)
    if r.returncode != 0:
        raise SystemExit("ledger: git worktree add failed: " + r.stderr.strip())
    exclude(root)
    if remote and exists(root, rem):
        git(root, "branch", "-q", f"--set-upstream-to={REMOTE}/{BRANCH}", BRANCH)
    if created and remote:
        p = git(root, "push", "-q", "-u", REMOTE, f"{BRANCH}:{BRANCH}", timeout=60)
        if p.returncode != 0:
            print(f"ledger: created {BRANCH}, push failed (run ledger.py push later): {p.stderr.strip()[:200]}")
            return 0
    print("ledger: joined existing ledger" if joined else
          (f"ledger: created {BRANCH} and the worktree {DIR}/" if created else f"ledger: worktree {DIR}/ added"))
    return 0


def create_hub(root, path, keys, repos):
    """A new hub repo, local only: git init, CLAUDE.md from templates/hub, the empty folders, one commit. Never adds a
    remote and never pushes: the commands for the person are printed."""
    path = os.path.abspath(os.path.join(root, path))
    if os.path.exists(path) and os.listdir(path):
        raise SystemExit(f"ledger: {path} exists and is not empty; nothing was created")
    tpl = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "templates", "hub")
    try:
        text = open(os.path.join(tpl, "CLAUDE.md"), encoding="utf-8").read()
    except OSError:
        raise SystemExit(f"ledger: template {tpl}/CLAUDE.md is missing; nothing was created")
    kv = {"hub": "repo", "intent-home": "./intent"}
    for item in keys:
        k, _, v = item.partition("=")
        if re.fullmatch(r"[a-z-]+", k.strip()) and k.strip() not in ("hub", "intent-home", "ledger"):
            kv[k.strip()] = v.strip()
    rl = []
    for item in repos:
        n, _, u = item.partition("=")
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", n.strip()):
            rl.append(f"- {n.strip()}: {u.strip() or 'URL'} (path: ../{n.strip()})")
    text = text.replace("{{KEYS}}", "\n".join(f"- {k}: {v}" for k, v in kv.items()))
    text = text.replace("{{REPOS}}", "\n".join(rl) or "<!-- name: git URL (path: ../name) -->")
    os.makedirs(path, exist_ok=True)
    r = git(path, "init", "-q", "-b", "main")
    if r.returncode != 0:
        raise SystemExit("ledger: git init failed: " + (r.stderr or "").strip())
    files = {"CLAUDE.md": text, ".gitignore": ".ai-local/\n.DS_Store\n",
             "intent/README.md": "# Intents\n\nOne folder per change: intent.md, spec.md, tests.md, links.md.\n",
             "kb/README.md": "# Knowledge base\n\nModule map and cards of the system (see /ship-kb).\n",
             ".ai/worklog/.keep": ""}
    for rel, body in files.items():
        f = os.path.join(path, rel)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        open(f, "w", encoding="utf-8").write(body)
    git(path, "add", "-A")
    c = git(path, "commit", "-q", "-m", "chore: create project hub")
    if c.returncode != 0:
        raise SystemExit("ledger: first commit failed: " + (c.stderr or c.stdout).strip()[:200])
    print(f"ledger: created hub {path} (local only, main branch, 1 commit)")
    print("ledger: it has no remote yet. Create an empty repository on your git host, then run:")
    print(f"  git -C {path} remote add origin URL")
    print(f"  git -C {path} push -u origin main")
    return 0


def need_worktree(root):
    if not has_worktree(root):
        h = hub(root)
        if h["kind"] == "repo":
            raise SystemExit(f"ledger: the hub {h['gitroot']} is missing or not on its main branch (now: "
                             f"{h['branch'] or 'not a git repo'}): run ledger.py init")
        raise SystemExit(f"ledger: worktree missing: run ledger.py init")
    return worktree(root)


def busy(wt):
    """Why the hub cannot take a commit of single files now ("" = it can): an unresolved conflict, or a merge or
    cherry-pick somebody started and has not finished. Nothing is staged then: `merge --abort` would delete it."""
    if unmerged(wt):
        return f"{', '.join(unmerged(wt))} has an unresolved conflict"
    for ref_, what in (("MERGE_HEAD", "merge"), ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert")):
        if git(wt, "rev-parse", "-q", "--verify", ref_).returncode == 0:
            return f"{wt} is in the middle of a {what}: finish it (git -C {wt} commit) or abort it first"
    return ""


def _commit_only(wt, msg, rel, force=False):
    """Stage and commit exactly REL (files or folders, relative to WT, taken literally). What the person already staged
    elsewhere in the hub stays staged and out of this commit. False = nothing to commit; SystemExit on a git error."""
    if out(wt, "config", "--bool", "core.precomposeunicode") == "true":   # macOS: git composes names in arguments, not on stdin
        rel = [unicodedata.normalize("NFC", p) for p in rel]
    a = git(wt, "--literal-pathspecs", "add", "-A", *(["-f"] if force else []), "--pathspec-from-file=-", "--pathspec-file-nul", inp="\0".join(rel))
    if a.returncode != 0:
        raise SystemExit("ledger: git add failed: " + a.stderr.strip())
    d = git(wt, "diff", "--cached", "--name-only", "--no-renames", "--relative", "-z")
    if d.returncode != 0:
        raise SystemExit("ledger: git diff failed: " + d.stderr.strip())
    keep = [os.path.normpath(p).replace(os.sep, "/") for p in rel]
    files = [f for f in d.stdout.split("\0") if f and any(k == "." or f == k or f.startswith(k + "/") for k in keep)]
    if not files:
        return False
    c = git(wt, "--literal-pathspecs", "commit", "-q", "-m", msg, "--only", "--pathspec-from-file=-", "--pathspec-file-nul", inp="\0".join(files))
    if c.returncode != 0:
        raise SystemExit("ledger: git commit failed: " + (c.stderr or c.stdout).strip())
    return True


def commit(root, msg, paths):
    wt = need_worktree(root)
    rel = [os.path.relpath(os.path.realpath(p), os.path.realpath(wt)) if os.path.isabs(p) else p for p in paths]
    if any(p.startswith("..") for p in rel):
        raise SystemExit("ledger: a path is outside the ledger worktree: " + ", ".join(p for p in rel if p.startswith("..")))

    def run():
        if busy(wt):
            raise SystemExit(f"ledger: {busy(wt)}; nothing committed")
        if not _commit_only(wt, msg, rel):
            print("ledger: nothing to commit")
            return 0
        print(f"ledger: committed {out(wt, 'rev-parse', '--short', 'HEAD')} {msg.splitlines()[0]}")
        return 0
    with Lock(root):
        return run()


def unmerged(wt):
    return out(wt, "diff", "--name-only", "--diff-filter=U").split()


def push(root, tries=3, if_ahead=False, lock_wait=60, net=30):
    """Never touches an uncommitted file in the worktree (a document a skill or a person is still writing): when
    origin moved, the rebase runs in a temporary worktree and the real one moves with `reset --keep`, which refuses
    (and changes nothing) when origin changed a file that has an uncommitted edit; then nothing is pushed (exit 2)."""
    wt = need_worktree(root)
    if not has_remote(root):
        print(f"ledger: no remote '{REMOTE}': commits stay local")
        return 0
    if if_ahead and ahead_behind(root)[0] == 0:
        return 0
    with Lock(root, wait=lock_wait):
        if unmerged(wt):
            print(f"ledger: {', '.join(unmerged(wt))} in {os.path.basename(wt)}/ still has an unresolved conflict; resolve it first")
            return 2
        return _push(root, wt, tries, net)


def _dirty(wt):
    """Paths with an uncommitted change or new file (both sides of a rename)."""
    items = (git(wt, "status", "--porcelain", "-z", "--untracked-files=all").stdout or "").split("\0")
    paths, i = [], 0
    while i < len(items):
        e = items[i]
        if len(e) > 3:
            paths.append(e[3:])
            if e[0] in "RC":   # -z puts a rename's source in the next item
                i += 1
                paths.append(items[i])
        i += 1
    return paths


def _rebase(root, wt, onto):
    """Rebase the local ledger onto ONTO. Returns (rc, new sha or message). A clean worktree rebases in place; a
    dirty one rebases in a temporary detached worktree, so no file of the real one is touched."""
    if not _dirty(wt):
        r = git(wt, "rebase", "-q", onto)
        if r.returncode == 0:
            return 0, None
        files = unmerged(wt)
        in_rebase = any(os.path.exists(os.path.join(wt, out(wt, "rev-parse", "--git-path", d)))
                        for d in ("rebase-merge", "rebase-apply"))
        if not in_rebase:
            return 1, f"rebase did not start: {(r.stderr or r.stdout).strip()[:240]}"
        git(wt, "rebase", "--abort")
        return 2, files
    tmp = tempfile.mkdtemp(prefix="ledger-rebase-")
    try:
        a = git(root, "worktree", "add", "-q", "--detach", tmp, out(wt, "rev-parse", "HEAD"))
        if a.returncode != 0:
            return 1, f"could not make a temporary worktree: {(a.stderr or '').strip()[:200]}"
        r = git(tmp, "rebase", "-q", onto)
        if r.returncode != 0:
            files = unmerged(tmp)
            git(tmp, "rebase", "--abort")
            return (2, files) if files else (1, f"rebase did not start: {(r.stderr or r.stdout).strip()[:240]}")
        return 0, out(tmp, "rev-parse", "HEAD")
    finally:
        git(root, "worktree", "remove", "--force", tmp)
        shutil.rmtree(tmp, ignore_errors=True)
        git(root, "worktree", "prune")


def _push(root, wt, tries, net):
    h = hub(root)
    g, BRANCH = h["gitroot"], h["branch"]   # the hub repo and its branch (kind branch: the code repo, ai/ledger)
    rem = f"refs/remotes/{REMOTE}/{BRANCH}"
    for n in range(1, tries + 1):
        # fetch and push from the main worktree: a remote URL given as a relative path resolves from there
        f = git(g, "fetch", "-q", REMOTE, f"+refs/heads/{BRANCH}:{rem}", timeout=net)
        if f.returncode != 0 and "couldn't find remote ref" not in (f.stderr or ""):
            print(f"ledger: fetch failed (offline?): {(f.stderr or '').strip()[:160]}; commits stay local")
            return 1
        if f.returncode == 0 and exists(g, rem) and ahead_behind(root)[1]:
            rc, res = _rebase(g, wt, rem)
            if rc == 1:
                print(f"ledger: {res}; nothing was pushed, commits stay local")
                return 1
            if rc == 2:
                print(f"ledger: the local ledger and {REMOTE} changed the same file(s): {', '.join(res) or '?'}. "
                      f"Nothing was pushed and nothing is lost; resolve by hand in {wt} "
                      f"(git -C {wt} rebase {REMOTE}/{BRANCH}), then run ledger.py push.")
                return 2
            if res:  # rebased in a temporary worktree: move the real one, keeping every uncommitted edit
                k = git(wt, "reset", "-q", "--keep", res)
                if k.returncode != 0:
                    changed = set(out(wt, "diff", "--name-only", "HEAD", res).split())
                    both = sorted(changed & set(_dirty(wt))) or ["?"]
                    print(f"ledger: {REMOTE} changed {', '.join(both)}, which has an uncommitted edit in {wt}. "
                          f"Nothing was pushed and no file was touched; commit the edit (ledger.py commit), "
                          f"then run ledger.py push.")
                    return 2
        p = git(g, "push", "-q", REMOTE, f"{BRANCH}:{BRANCH}", timeout=2 * net)
        if p.returncode == 0:
            git(g, "branch", "-q", f"--set-upstream-to={REMOTE}/{BRANCH}", BRANCH)
            print(f"ledger: pushed {BRANCH}")
            return 0
        if n == tries:
            print(f"ledger: push failed after {tries} tries: {(p.stderr or '').strip()[:200]}")
            return 1
        time.sleep(0.5 * n)
    return 1


def sync(root):
    if not has_worktree(root) or not has_remote(root):
        return 0
    h = hub(root)
    g, BRANCH = h["gitroot"], h["branch"]
    with Lock(root, wait=10):
        f = git(g, "fetch", "-q", REMOTE, f"+refs/heads/{BRANCH}:refs/remotes/{REMOTE}/{BRANCH}", timeout=10)
        if f.returncode != 0:
            print("ledger: not synced (offline or no access); reading the local copy")
            return 0
        if not exists(g, f"refs/remotes/{REMOTE}/{BRANCH}"):
            return 0
        m = git(worktree(root), "merge", "-q", "--ff-only", f"{REMOTE}/{BRANCH}")
        if m.returncode != 0:
            ahead, behind = ahead_behind(root)
            print(f"ledger: not fast-forwarded ({ahead} local, {behind} on {REMOTE}); run ledger.py push")
    return 0


def status(root):
    h = hub(root)
    g, BRANCH = h["gitroot"], h["branch"]
    legacy = " (legacy layout: run /ship-init to set `hub:`)" if h["kind"] in ("legacy", "none") else ""
    lines = [f"hub: {h['kind']} in CLAUDE.md{legacy}"]
    if h["kind"] == "repo":
        if not os.path.isdir(g):
            lines.append(f"hub repo missing at {g}: clone it or run ledger.py init --create-hub")
        elif not has_worktree(root):
            lines.append(f"hub repo {g} is not on its main branch (now: {BRANCH or 'not a git repo'})")
    else:
        if not exists(g, f"refs/heads/{BRANCH}") and not exists(g, f"refs/remotes/{REMOTE}/{BRANCH}"):
            lines.append(f"ledger branch missing: run ledger.py init")
        if not has_worktree(root):
            lines.append("ledger worktree missing: run ledger.py init")
    ahead, behind = ahead_behind(root)
    nm = "hub" if h["kind"] == "repo" else "ledger"
    if os.path.isdir(g) and not has_remote(root):
        lines.append(f"no remote '{REMOTE}': {nm} commits stay local (nothing to push)")
    elif ahead:
        lines.append(f"{ahead} {nm} commits not pushed: run ledger.py push")
    elif behind:
        lines.append(f"{nm} {behind} commits behind {REMOTE}: run ledger.py sync")
    if has_worktree(root):
        wt = worktree(root)
        if unmerged(wt):
            lines.append(f"unresolved conflict in {wt}: {', '.join(unmerged(wt))}: resolve it by hand")
        loose = out(wt, "status", "--porcelain").splitlines()
        if loose:
            lines.append(f"{len(loose)} files in {wt} not committed: commit them with ledger.py commit "
                         f"(a skill may still be writing them)")
    waiting = sum(len(fs) for p in LS.dirs(root, "worklog-pending") for _, _, fs in os.walk(p))
    if waiting:
        lines.append(f"{waiting} work log records wait in .ai-local/worklog-pending/ (the hub was not reachable)")
    print("\n".join(lines))
    return 0


def _tree(repo, ref_, *paths):
    """File paths in a commit, as they are (-z: git quotes a name with Vietnamese letters or a quote otherwise)."""
    r = subprocess.run(["git", "-C", repo, "ls-tree", "-r", "-z", "--name-only", ref_, "--", *paths], capture_output=True, timeout=60)
    names = []
    for raw in r.stdout.split(b"\0") if r.returncode == 0 else []:
        try:
            names.append(raw.decode("utf-8"))
        except UnicodeDecodeError:
            print(f"ledger: skipped, the name is not UTF-8: {raw!r} in {ref_}", file=sys.stderr)
    return [n for n in names if n]


def migrate(root, refs, to_hub=None):
    """Copy intent/ and .ai/worklog/ of every branch of the code repo ROOT onto the hub (the configured one, or the
    repo at TO_HUB when the configuration is not switched yet). Copy only: nothing is deleted anywhere."""
    h = hub(root)
    if to_hub:
        wt = g = os.path.abspath(os.path.join(root, to_hub))
        if not os.path.isdir(os.path.join(g, ".git")) and not out(g, "rev-parse", "--show-toplevel"):
            raise SystemExit(f"ledger: {g} is not a git repo; create the hub first (ledger.py init --create-hub)")
        led = out(g, "symbolic-ref", "-q", "HEAD")
        if not led:
            raise SystemExit(f"ledger: {g} is not on a branch (a rebase or a detached HEAD); finish it first (nothing was copied)")
    else:
        wt, g = need_worktree(root), h["gitroot"]
        led = ref(root)
    home = ((kit(root) or {}).get("intent-home") or "./intent").split()[0]
    home = os.path.normpath(home).replace(os.sep, "/")
    src_home = "intent" if home.startswith("..") or home.startswith(DIR) else home
    if not refs:
        refs = [r for r in out(root, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes").split()
                if not r.endswith("/HEAD") and not r.endswith("/" + BRANCH)]
    on_ledger = set(_tree(g, led)) if led and exists(g, led) else set()
    found, kept = {}, set()   # hub path -> {blob: newest commit time}; paths the hub already has
    for r in refs:
        for p in _tree(root, r, src_home, ".ai/worklog"):
            if os.path.basename(p) in ZERO_KEEP:
                continue
            dst = "intent/" + p[len(src_home) + 1:] if p.startswith(src_home + "/") else p
            if dst in on_ledger or os.path.exists(os.path.join(wt, dst)):
                # the hub's copy wins: it may have changed since a first migration; name it when a branch differs
                if led and dst in on_ledger and out(root, "rev-parse", f"{r}:{p}") != out(g, "rev-parse", f"{led}:{dst}"):
                    kept.add(dst)
                continue
            blob = out(root, "rev-parse", f"{r}:{p}")
            t = int(out(root, "log", "-1", "--format=%ct", r, "--", p) or 0)
            d = found.setdefault(dst, {})
            d[blob] = max(t, d.get(blob, 0))
    conflicts, written, rc = [], [], 0
    if found:
        with Lock(root, gitroot=g):
            if busy(wt):
                raise SystemExit(f"ledger: {busy(wt)} (nothing was copied)")
            for dst, blobs in sorted(found.items()):
                blob = max(blobs, key=lambda b: blobs[b])
                data = subprocess.run(["git", "-C", root, "cat-file", "blob", blob], capture_output=True, timeout=60)
                if data.returncode != 0:
                    print(f"ledger: not copied, git cannot read it: {dst}")
                    rc = 1
                    continue
                target = os.path.join(wt, dst)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                try:   # "x": a file that appeared in the hub since the list was made is somebody's work and wins
                    with open(target, "xb") as fh:   # bytes as stored: line endings and binary files unchanged
                        fh.write(data.stdout)
                except FileExistsError:
                    kept.add(dst)
                    continue
                written.append(dst)
                if len(blobs) > 1:
                    conflicts.append(dst)
            try:   # only the files copied above: the person may have other work staged or unfinished in the hub
                if written:
                    if not _commit_only(wt, "docs(ledger): migrate intents and work log", written, force=True):
                        raise SystemExit("ledger: git found nothing to commit")
                    print(f"ledger: committed in {wt}")
            except SystemExit as e:
                print(f"{e}\nledger: the files are copied but not committed; commit them with ledger.py commit")
                rc = 1
    n_int = sum(1 for d in written if d.startswith("intent/"))
    print(f"ledger: migrated {n_int} intent files and {len(written) - n_int} work log records from {len(refs)} refs")
    for c in conflicts:
        print(f"  differs between branches, newest kept: {c}")
    if kept:
        print("ledger: the hub already has its own copy of these; it was kept:")
        for k in sorted(kept):
            print(f"  {k}")
    print("ledger: nothing was deleted from the branches; remove the old folders there when the team agrees")
    return rc


def main(argv):
    ap = argparse.ArgumentParser(prog="ledger.py", description="The ai/ledger branch of the GDV AI-KIT.")
    sp = ap.add_subparsers(dest="cmd", required=True)
    i = sp.add_parser("init"); i.add_argument("--create-hub", metavar="PATH"); i.add_argument("--key", action="append", default=[])
    i.add_argument("--repo", action="append", default=[])
    sp.add_parser("sync"); sp.add_parser("status")
    c = sp.add_parser("commit"); c.add_argument("-m", required=True); c.add_argument("paths", nargs="+")
    p = sp.add_parser("push"); p.add_argument("--if-ahead", action="store_true"); p.add_argument("--tries", type=int, default=3)
    m = sp.add_parser("migrate"); m.add_argument("--from", dest="refs", action="append", default=[]); m.add_argument("--to-hub", metavar="PATH")
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):   # a file name the console cannot show must not stop the work
        stream.reconfigure(errors="backslashreplace")
    root = main_root(os.getcwd())
    if a.cmd == "init":
        return init(root, a.create_hub, a.key, a.repo)
    if a.cmd == "commit":
        return commit(root, a.m, a.paths)
    if a.cmd == "push":
        return push(root, a.tries, a.if_ahead)
    if a.cmd == "sync":
        return sync(root)
    if a.cmd == "status":
        return status(root)
    return migrate(root, a.refs, a.to_hub)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

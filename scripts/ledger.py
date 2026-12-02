#!/usr/bin/env python3
"""The ledger: one orphan branch, ai/ledger, that holds every intent and work log record of a repo (GDV AI-KIT).

  ledger.py init                    create the branch (or join the one on origin), add the worktree .ai-ledger/
  ledger.py commit -m MSG PATH...   commit PATH (relative to the ledger root, or absolute) on the ledger
  ledger.py push [--if-ahead] [--tries N]
                                    fetch, rebase on origin/ai/ledger, push; never --force. A rebase conflict
                                    is aborted and listed (exit 2): a person resolves it
  ledger.py sync                    fast-forward the worktree from origin (offline: one line, exit 0)
  ledger.py status                  branch, worktree, ahead/behind, lock (read by /ship-doctor)
  ledger.py migrate [--from REF ...]
                                    copy intent/ and .ai/worklog/ of the main branch and every other branch
                                    (default) onto the ledger: same path and content once, different content
                                    -> the newest commit's version, listed. A path the ledger already has is
                                    never overwritten (safe to run again). Deletes nothing

Why: work log records and intents written on feature branches are lost to metrics when the branch is not
merged, and the numbers depend on the branch you stand on. With "- ledger: on" in the AI-KIT section, the
intent home is ./.ai-ledger/intent and records go to .ai-ledger/.ai/worklog/; metrics.py reads the ledger ref.
Layout on the branch: intent/<ID>/..., .ai/worklog/YYYY-MM/*.json. The branch is never merged into main and
never force-pushed (hooks/gates.py and scripts/pre-push.sh deny it). Writers on one machine share the
worktree; a file lock (.gdv/ledger.lock) serialises commit, push and sync.
Run from anywhere in the repo, or in a linked worktree of it: the ledger lives under the main worktree.
No third-party packages.
"""
import argparse, os, re, shutil, subprocess, sys, tempfile, time

BRANCH = "ai/ledger"
DIR = ".ai-ledger"
REMOTE = "origin"
ZERO_KEEP = (".keep",)


def git(cwd, *args, timeout=60, inp=None, env=None):
    try:
        return subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=inp is None or isinstance(inp, str),
                              timeout=timeout, input=inp, env=env)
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


def enabled(root):
    return ((kit(root) or {}).get("ledger") or "off").strip().lower() == "on"


def worktree(root):
    return os.path.join(root, DIR)


def has_worktree(root):
    wt = worktree(root)
    return os.path.isdir(wt) and out(wt, "rev-parse", "--abbrev-ref", "HEAD") == BRANCH \
        and os.path.realpath(out(wt, "rev-parse", "--show-toplevel")) == os.path.realpath(wt)


def has_remote(root):
    return REMOTE in out(root, "remote").split()


def exists(root, ref):
    return git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}").returncode == 0


def ref(root):
    """The ledger ref to read: the local branch, or origin's when it is ahead of it; None when neither exists."""
    loc, rem = f"refs/heads/{BRANCH}", f"refs/remotes/{REMOTE}/{BRANCH}"
    have_l, have_r = exists(root, loc), exists(root, rem)
    if have_l and have_r:
        return rem if git(root, "merge-base", "--is-ancestor", loc, rem).returncode == 0 else loc
    return loc if have_l else (rem if have_r else None)


def ahead_behind(root):
    """(commits on the local ledger not on origin, commits on origin not local); no remote ref -> (all, 0)."""
    loc, rem = f"refs/heads/{BRANCH}", f"refs/remotes/{REMOTE}/{BRANCH}"
    if not exists(root, loc):
        return 0, 0
    if not exists(root, rem):
        n = out(root, "rev-list", "--count", loc)
        return int(n or 0), 0
    a, _, b = out(root, "rev-list", "--left-right", "--count", f"{loc}...{rem}").partition("\t")
    return int(a or 0), int(b or 0)


class Lock:
    """Exclusive lock on <root>/.gdv/ledger.lock; waits up to `wait` seconds."""

    def __init__(self, root, wait=60):
        self.path, self.wait, self.fh = os.path.join(root, ".gdv", "ledger.lock"), wait, None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.fh = open(self.path, "a+")
        end = time.time() + self.wait
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.time() > end:
                    self.fh.close()
                    raise SystemExit(f"ledger: busy ({self.path} held for over {self.wait}s by another session)")
                time.sleep(0.1)

    def __exit__(self, *exc):
        try:
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh, fcntl.LOCK_UN)
        finally:
            self.fh.close()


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
    """Create refs/heads/ai/ledger as a root commit holding intent/.keep and .ai/worklog/.keep."""
    blob = git(root, "hash-object", "-w", "--stdin", inp="").stdout.strip()
    keep = git(root, "mktree", inp=f"100644 blob {blob}\t.keep\n").stdout.strip()
    ai = git(root, "mktree", inp=f"040000 tree {keep}\tworklog\n").stdout.strip()
    top = git(root, "mktree", inp=f"040000 tree {ai}\t.ai\n040000 tree {keep}\tintent\n").stdout.strip()
    c = git(root, "commit-tree", top, "-m", "docs(ledger): start the ledger")
    if c.returncode != 0:
        raise SystemExit("ledger: cannot create the branch: " + (c.stderr.strip() or "commit-tree failed"))
    git(root, "update-ref", f"refs/heads/{BRANCH}", c.stdout.strip(), "")


def init(root):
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


def need_worktree(root):
    if not has_worktree(root):
        raise SystemExit(f"ledger: worktree missing: run ledger.py init")
    return worktree(root)


def commit(root, msg, paths, lock=True):
    wt = need_worktree(root)
    rel = [os.path.relpath(os.path.realpath(p), os.path.realpath(wt)) if os.path.isabs(p) else p for p in paths]
    if any(p.startswith("..") for p in rel):
        raise SystemExit("ledger: a path is outside the ledger worktree: " + ", ".join(p for p in rel if p.startswith("..")))

    def run():
        if unmerged(wt):
            raise SystemExit(f"ledger: {', '.join(unmerged(wt))} has an unresolved conflict; nothing committed")
        a = git(wt, "add", "-A", "--", *rel)
        if a.returncode != 0:
            raise SystemExit("ledger: git add failed: " + a.stderr.strip())
        if git(wt, "diff", "--cached", "--quiet").returncode == 0:
            print("ledger: nothing to commit")
            return 0
        c = git(wt, "commit", "-q", "-m", msg)
        if c.returncode != 0:
            raise SystemExit("ledger: git commit failed: " + (c.stderr or c.stdout).strip())
        print(f"ledger: committed {out(wt, 'rev-parse', '--short', 'HEAD')} {msg.splitlines()[0]}")
        return 0
    if not lock:
        return run()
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
            print(f"ledger: {', '.join(unmerged(wt))} in {DIR}/ still has an unresolved conflict; resolve it first")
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
    rem = f"refs/remotes/{REMOTE}/{BRANCH}"
    for n in range(1, tries + 1):
        # fetch and push from the main worktree: a remote URL given as a relative path resolves from there
        f = git(root, "fetch", "-q", REMOTE, f"+refs/heads/{BRANCH}:{rem}", timeout=net)
        if f.returncode != 0 and "couldn't find remote ref" not in (f.stderr or ""):
            print(f"ledger: fetch failed (offline?): {(f.stderr or '').strip()[:160]}; commits stay local")
            return 1
        if f.returncode == 0 and exists(root, rem) and ahead_behind(root)[1]:
            rc, res = _rebase(root, wt, rem)
            if rc == 1:
                print(f"ledger: {res}; nothing was pushed, commits stay local")
                return 1
            if rc == 2:
                print(f"ledger: the local ledger and {REMOTE} changed the same file(s): {', '.join(res) or '?'}. "
                      f"Nothing was pushed and nothing is lost; resolve by hand in {DIR}/ "
                      f"(git -C {DIR} rebase {REMOTE}/{BRANCH}), then run ledger.py push.")
                return 2
            if res:  # rebased in a temporary worktree: move the real one, keeping every uncommitted edit
                k = git(wt, "reset", "-q", "--keep", res)
                if k.returncode != 0:
                    changed = set(out(wt, "diff", "--name-only", "HEAD", res).split())
                    both = sorted(changed & set(_dirty(wt))) or ["?"]
                    print(f"ledger: {REMOTE} changed {', '.join(both)}, which has an uncommitted edit in {DIR}/. "
                          f"Nothing was pushed and no file was touched; commit the edit (ledger.py commit), "
                          f"then run ledger.py push.")
                    return 2
        p = git(root, "push", "-q", REMOTE, f"{BRANCH}:{BRANCH}", timeout=2 * net)
        if p.returncode == 0:
            git(root, "branch", "-q", f"--set-upstream-to={REMOTE}/{BRANCH}", BRANCH)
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
    with Lock(root, wait=10):
        f = git(root, "fetch", "-q", REMOTE, f"+refs/heads/{BRANCH}:refs/remotes/{REMOTE}/{BRANCH}", timeout=10)
        if f.returncode != 0:
            print("ledger: not synced (offline or no access); reading the local copy")
            return 0
        if not exists(root, f"refs/remotes/{REMOTE}/{BRANCH}"):
            return 0
        m = git(worktree(root), "merge", "-q", "--ff-only", f"{REMOTE}/{BRANCH}")
        if m.returncode != 0:
            ahead, behind = ahead_behind(root)
            print(f"ledger: not fast-forwarded ({ahead} local, {behind} on {REMOTE}); run ledger.py push")
    return 0


def status(root):
    lines = [f"ledger: {'on' if enabled(root) else 'off'} in CLAUDE.md"]
    if not exists(root, f"refs/heads/{BRANCH}") and not exists(root, f"refs/remotes/{REMOTE}/{BRANCH}"):
        lines.append(f"ledger branch missing: run ledger.py init")
    if not has_worktree(root):
        lines.append("ledger worktree missing: run ledger.py init")
    ahead, behind = ahead_behind(root)
    if not has_remote(root):
        lines.append(f"no remote '{REMOTE}': ledger commits stay local (nothing to push)")
    elif ahead:
        lines.append(f"{ahead} ledger commits not pushed: run ledger.py push")
    elif behind:
        lines.append(f"ledger {behind} commits behind {REMOTE}: run ledger.py sync")
    if has_worktree(root):
        wt = worktree(root)
        if unmerged(wt):
            lines.append(f"unresolved conflict in {DIR}/: {', '.join(unmerged(wt))}: resolve it by hand")
        loose = out(wt, "status", "--porcelain").splitlines()
        if loose:
            lines.append(f"{len(loose)} files in {DIR}/ not committed: commit them with ledger.py commit "
                         f"(a skill may still be writing them)")
    print("\n".join(lines))
    return 0


def migrate(root, refs):
    wt = need_worktree(root)
    home = ((kit(root) or {}).get("intent-home") or "./intent").strip()
    home = os.path.normpath(home).replace(os.sep, "/")
    src_home = "intent" if home.startswith("..") or home.startswith(DIR) else home
    if not refs:
        refs = [r for r in out(root, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes").split()
                if not r.endswith("/HEAD") and not r.endswith("/" + BRANCH)]
    led = ref(root)
    on_ledger = set(out(root, "ls-tree", "-r", "--name-only", led).splitlines()) if led else set()
    found, kept = {}, set()   # ledger path -> {blob: newest commit time}; paths the ledger already has
    for r in refs:
        for p in out(root, "ls-tree", "-r", "--name-only", r, "--", src_home, ".ai/worklog").splitlines():
            if os.path.basename(p) in ZERO_KEEP:
                continue
            dst = "intent/" + p[len(src_home) + 1:] if p.startswith(src_home + "/") else p
            if dst in on_ledger or os.path.exists(os.path.join(wt, dst)):
                # the ledger's copy wins: it may have changed since a first migration; name it when a branch differs
                if led and dst in on_ledger and out(root, "rev-parse", f"{r}:{p}") != out(root, "rev-parse", f"{led}:{dst}"):
                    kept.add(dst)
                continue
            blob = out(root, "rev-parse", f"{r}:{p}")
            t = int(out(root, "log", "-1", "--format=%ct", r, "--", p) or 0)
            d = found.setdefault(dst, {})
            d[blob] = max(t, d.get(blob, 0))
    conflicts, written = [], 0
    with Lock(root):
        for dst, blobs in sorted(found.items()):
            blob = max(blobs, key=lambda b: blobs[b])
            if len(blobs) > 1:
                conflicts.append(dst)
            data = subprocess.run(["git", "-C", root, "cat-file", "blob", blob], capture_output=True, timeout=60)
            target = os.path.join(wt, dst)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as fh:   # bytes as stored: line endings and binary files unchanged
                fh.write(data.stdout)
            written += 1
        rc = commit(root, "docs(ledger): migrate intents and work log", ["intent", ".ai"], lock=False) if written else 0
    n_int = sum(1 for d in found if d.startswith("intent/"))
    print(f"ledger: migrated {n_int} intent files and {len(found) - n_int} work log records from {len(refs)} refs")
    for c in conflicts:
        print(f"  differs between branches, newest kept: {c}")
    if kept:
        print("ledger: these differ on a branch but the ledger already has them; the ledger copy was kept:")
        for k in sorted(kept):
            print(f"  {k}")
    print("ledger: nothing was deleted from the branches; remove the old folders there when the team agrees")
    return rc


def main(argv):
    ap = argparse.ArgumentParser(prog="ledger.py", description="The ai/ledger branch of the GDV AI-KIT.")
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("init"); sp.add_parser("sync"); sp.add_parser("status")
    c = sp.add_parser("commit"); c.add_argument("-m", required=True); c.add_argument("paths", nargs="+")
    p = sp.add_parser("push"); p.add_argument("--if-ahead", action="store_true"); p.add_argument("--tries", type=int, default=3)
    m = sp.add_parser("migrate"); m.add_argument("--from", dest="refs", action="append", default=[])
    a = ap.parse_args(argv)
    root = main_root(os.getcwd())
    if a.cmd == "init":
        return init(root)
    if a.cmd == "commit":
        return commit(root, a.m, a.paths)
    if a.cmd == "push":
        return push(root, a.tries, a.if_ahead)
    if a.cmd == "sync":
        return sync(root)
    if a.cmd == "status":
        return status(root)
    return migrate(root, a.refs)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

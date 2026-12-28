#!/usr/bin/env python3
"""Find branches and worktrees whose work is already on the main branch, and delete the ones a person chose.

  branch-cleanup.py list [--json] [--no-fetch]   what can go, what is unsure and why; deletes nothing
  branch-cleanup.py apply KIND:NAME@SHA...       delete exactly these items (KIND: worktree, branch, origin; the ids that
                                                 `list` prints). Only after the person ticked them (the skill
                                                 ship-anything, references/cleanup.md); hooks/gates.py asks as well.
  branch-cleanup.py brief                        one line for the start of a session, or nothing

An item is `clean` (offered) only when its content is on the main branch: its last commit is there, or every commit has
the same change there (rebase, cherry-pick), or its whole diff is one commit there (squash). For the last two, the diffs
must have the same text and merging the item into that commit must change nothing (needs git 2.38; an older git offers
only what a merge commit or a fast-forward brought in). `unsure` is shown and never
deleted. Everything else is kept: open work, protected names, and a worktree somebody may be using. A git command that
fails or runs out of time always counts against deleting.

apply fetches, checks every item again, skips one that changed since the list, never forces a worktree and has no "all". Each
deletion is a line in .ai-local/cleanup.log of the main worktree (time, kind, name, commit): `git branch NAME COMMIT`
brings a branch back while git still has the commit.
Exit: 0 all done, 1 something was skipped, 2 wrong arguments (nothing deleted).
"""
import fnmatch, hashlib, json, os, re, subprocess, sys, time
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger as L  # noqa: E402
import local_state as LS  # noqa: E402

DAY = 86400
FETCH_LIMIT, COUNT_LIMIT = 5, 3   # seconds a session start may wait
TREE_LIMIT = 300   # removing one worktree: node_modules can hold very many files
PUSH_LIMIT = 480   # deleting on origin runs the pre-push hook of the project, which may run its tests
KEEP = ["main", "master", "develop", "trunk", L.BRANCH, "release/*", "hotfix/*", "staging", "production"]
# ignored folders that a build makes again; any other ignored file would be lost with its worktree
REBUILT = {".ai-local", "node_modules", "__pycache__", ".venv", "dist", "build"}
HALFWAY = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG")
OWN_COMMIT = re.compile(r"^(commit|cherry-pick|am|revert)\b")   # not rebase: it moves a branch without commits too
DIFF = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--full-index", "-U3",
        "--submodule=short", "--ignore-submodules=none")   # whatever .gitmodules and the config say


class Repo:
    """What the checks need to know, read once. DEADLINE (time.monotonic) bounds every git call."""

    def __init__(self, cwd, deadline=None):
        self.deadline = deadline
        self.cwd = cwd
        self.root = L.main_root(cwd)
        self.here = os.path.realpath(self.out("rev-parse", "--show-toplevel", cwd=cwd) or cwd)
        self.base = next((r for r in ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/master",
                                      "refs/heads/main", "refs/heads/master") if self.out("rev-parse", "-q", "--verify", r + "^{commit}")), "")
        full = self.out("symbolic-ref", "-q", self.base) if self.base.endswith("/HEAD") else self.base
        self.main = re.sub(r"^refs/(remotes/origin|heads)/", "", full or "")
        kit = L.kit(self.root) or {}
        self.keep = KEEP + [self.main] + [p for p in re.split(r"[,\s`\"']+", kit.get("keep-branches", "")) if p]
        self.first_parent = self.no_attributes = self.drivers = None
        self.changes = {}   # commit -> hash of its diff

    def late(self):
        return self.deadline is not None and time.monotonic() >= self.deadline

    def run(self, *a, cwd=None, inp=None, limit=60, more=None):
        if self.late():   # start nothing more: many branches would each cost a few git commands
            return subprocess.CompletedProcess(a, 124, "", "out of time")
        left = limit if self.deadline is None else max(0.01, self.deadline - time.monotonic())
        env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1",
                   GIT_GRAFT_FILE="/dev/null", **(more or {}))   # the real history, not `git replace` or grafts of this clone
        env.pop("GIT_DIFF_OPTS", None)
        return L.git(cwd or self.root, "-c", "core.quotePath=false", "-c", "advice.graftFileDeprecated=false", *a, timeout=left, env=env, inp=inp)

    def out(self, *a, cwd=None, inp=None):
        r = self.run(*a, cwd=cwd, inp=inp)
        return r.stdout.strip() if r.returncode == 0 else ""

    def lines(self, *a, cwd=None):
        """The lines of the output, split at the line feed only: a name may hold another line separator."""
        r = self.run(*a, cwd=cwd)
        return [x for x in r.stdout.split("\n") if x] if r.returncode == 0 else []

    def protected(self, name):
        return any(fnmatch.fnmatchcase(name.lower(), p.lower()) for p in self.keep)

    def is_in_main(self, sha):
        return self.run("merge-base", "--is-ancestor", sha, self.base).returncode == 0

    # --- is the content on the main branch?

    def merged(self, sha):
        """Why the content of SHA is on the main branch, or ""."""
        if self.is_in_main(sha):
            return "merged"
        fork = self.out("merge-base", self.base, sha)
        mine, theirs = self.commits(f"{self.base}..{sha}"), self.commits(f"{fork}..{self.base}") if fork else None
        if not mine or not theirs:
            return ""
        there = self.hashes(theirs)
        own = self.hashes(mine)
        if there is None or own is None:
            return ""
        # a merge commit can hold a change of its own, which a list of single commits does not show
        merges = self.run("rev-list", "--merges", "--count", f"{self.base}..{sha}")
        need = Counter(own.values())
        if (merges.returncode == 0 and merges.stdout.strip() == "0" and "" not in need and not need - Counter(there.values())
                and self.adds_nothing(sha, next(c for c in theirs if there[c] in need))):   # the newest of them
            return "every commit is on the main branch (rebase or cherry-pick)"
        r = self.run("diff", *DIFF, fork, sha, inp=b"")   # not diff-tree: git log, used for the others, follows more settings
        whole = fingerprint(r.stdout.split(b"\n")) if r.returncode == 0 else ""
        same = [c for c in theirs if whole and there[c] == whole]
        return "its whole change is one commit on the main branch (squash)" if any(self.adds_nothing(sha, c) for c in same[:5]) else ""

    def adds_nothing(self, sha, commit):
        """True when merging SHA into COMMIT leaves COMMIT as it is. Two diffs can have the same text and still change
        different places (one of two equal blocks); this sees the difference. A merge driver could
        keep one side and make every merge look empty, wherever its rule stands, so each one is made to fail: a merge that
        needs it is a conflict. The tracked rules are not read at all, so they do not hide a real squash (newer git only)."""
        if self.drivers is None:
            r = self.run("config", "-z", "--name-only", "--get-regexp", r"^merge\..*\.driver$")
            self.drivers = sorted(set(r.stdout.split("\0")) - {""}) if r.returncode in (0, 1) else ["="]   # 1: there are none
        if any("=" in x for x in self.drivers):   # -c cannot name it
            return False
        if self.no_attributes is None:
            self.no_attributes = self.out("hash-object", "-t", "tree", "--stdin", inp="")
        r = self.run(*[x for n in self.drivers for x in ("-c", n + "=false")], "merge-tree", "--write-tree", commit, sha, more={"GIT_ATTR_SOURCE": self.no_attributes})
        return r.returncode == 0 and r.stdout.split("\n")[0] == self.out("rev-parse", commit + "^{tree}")

    def commits(self, span):
        r = self.run("rev-list", "--no-merges", span)
        return r.stdout.split() if r.returncode == 0 else None

    def hashes(self, commits):
        """{commit: hash of its diff}. Exact text: `git cherry` would call two changes equal that differ in white space."""
        new = [c for c in commits if c not in self.changes]
        if new:
            r = self.run("log", "--no-walk=unsorted", "--stdin", "-p", *DIFF, "--format=commit %H", inp="\n".join(new).encode() + b"\n")
            if r.returncode:
                return None
            cur, lines = None, []
            for ln in r.stdout.split(b"\n") + [b"commit "]:
                if ln.startswith(b"commit "):   # a line of a diff starts with a space, + or -, or is a diff header
                    if self.late():
                        return None
                    if cur:
                        self.changes[cur] = fingerprint(lines)
                    cur, lines = ln[7:].decode("ascii", "replace"), []
                else:
                    lines.append(ln)
        if any(c not in self.changes for c in commits):
            return None
        return {c: self.changes[c] for c in commits}

    def no_own_commit(self, ref, sha):
        """True when nothing shows that work was done on REF. A branch made a minute ago looks merged. So does one merged by
        fast-forward, but its reflog names its commits; and one taken from origin was worked on elsewhere, which counts
        unless it is a commit of the main line itself."""
        log = self.lines("reflog", "show", "--format=%gs", ref) if ref.startswith("refs/heads/") else []
        if any(OWN_COMMIT.match(x) for x in log):
            return False
        if log and log[-1].startswith("branch: Created from") and "origin/" not in log[-1]:
            return True
        if self.first_parent is None:
            r = self.run("rev-list", "--first-parent", self.base)
            self.first_parent = set(r.stdout.split()) if r.returncode == 0 else set()
        return not self.first_parent or sha in self.first_parent

    # --- worktrees

    def worktrees(self):
        r = self.run("worktree", "list", "--porcelain", "-z")
        if r.returncode:   # git before 2.36 has no -z
            r = self.run("worktree", "list", "--porcelain")
            r.stdout = r.stdout.replace("\n", "\0")
        res = []
        for block in r.stdout.split("\0\0"):
            f = dict((x.split(" ", 1) + [""])[:2] for x in block.split("\0") if x)
            if f.get("worktree"):
                res.append({"path": f["worktree"], "sha": f.get("HEAD", ""), "branch": re.sub(r"^refs/heads/", "", f.get("branch", "")),
                            "locked": "locked" in f, "bare": "bare" in f})
        return res

    def in_use(self, w):
        """True when somebody may be working in this worktree, or its state cannot be read."""
        p = w["path"]
        if w["locked"] or w["bare"] or os.path.realpath(p) in (self.here, os.path.realpath(self.root)):
            return True
        if any(st.get("open") for st in LS.log_states(p)):
            return True
        gitdir = self.out("rev-parse", "--absolute-git-dir", cwd=p)
        if not gitdir or any(os.path.exists(os.path.join(gitdir, x)) for x in HALFWAY):   # a rebase or merge not finished
            return True
        seen = [os.path.join(p, ".git")] + [os.path.join(gitdir, x) for x in ("HEAD", "logs/HEAD", "COMMIT_EDITMSG")]   # made, switched or committed in
        for f in seen + LS.files(p, "sessions") + [os.path.join(d, "session.json") for d in LS.dirs(p)]:
            try:
                if time.time() - os.path.getmtime(f) < DAY:
                    return True
            except OSError:
                pass
        return False

    def files(self, w):
        """(uncommitted, [ignored files that would be lost]); uncommitted is True when git cannot tell."""
        r = self.run("status", "--porcelain", "-z", "--ignored", "--untracked-files=normal", "--ignore-submodules=none", cwd=w["path"])
        marked = self.run("ls-files", "-v", "-z", cwd=w["path"])
        index = self.run("ls-files", "-s", "-z", cwd=w["path"])
        if r.returncode or marked.returncode or index.returncode:
            return True, []
        rows = [x for x in r.stdout.split("\0") if x]
        lost = [x[3:] for x in rows if x.startswith("!! ") and not (x.endswith("/") and os.path.basename(x[3:-1]) in REBUILT)]
        lost += [os.path.relpath(d, w["path"]) for d in LS.dirs(w["path"], "worklog-pending") if any(f for _, _, f in os.walk(d))]
        # git status is silent about a file marked skip-worktree (S) or assume-unchanged (small letter), edited or not
        lost += [x[2:] for x in marked.stdout.split("\0") if x and (x[0] == "S" or x[0].islower()) and os.path.lexists(os.path.join(w["path"], x[2:]))]
        # nor about files in the folder of a submodule that was never set up; one that was set up git refuses to remove
        for sub in (x.split("\t", 1)[1] for x in index.stdout.split("\0") if x.startswith("160000 ")):
            try:
                lost += [f"{sub}/{x}" for x in sorted(os.listdir(os.path.join(w["path"], sub)))[:3]]
            except (FileNotFoundError, NotADirectoryError):
                pass
            except OSError:
                return True, []
        filtered = self.filtered(w["path"], index.stdout)
        if filtered is None:
            return True, []
        lost += filtered
        # another worktree inside a build folder of this one
        top = os.path.realpath(w["path"]) + os.sep
        lost += [os.path.realpath(t)[len(top):] for t in self.paths if os.path.realpath(t).startswith(top) and os.path.isdir(t)]
        return any(not x.startswith("!! ") for x in rows), lost

    def filtered(self, top, index):
        """Tracked files that hold more than git would check out again: a clean filter (`filter=` in the attributes) took it
        out, so git status calls them unchanged. None when git cannot tell. Git LFS is left out: its filter drops nothing."""
        blobs = {}   # path -> blob, regular files only
        for x in index.split("\0"):
            meta, _, path = x.partition("\t")
            if meta.startswith("100") and os.path.isfile(os.path.join(top, path)):
                blobs[path] = meta.split(" ")[1]
        r = self.run("check-attr", "-z", "--stdin", "filter", cwd=top, inp="".join(p + "\0" for p in blobs))
        if r.returncode:
            return None
        f = r.stdout.split("\0")
        named = [p for p, v in zip(f[0::3], f[2::3]) if v not in ("unspecified", "unset", "set", "lfs")]
        res = []
        for n in range(0, len(named), 200):
            part = named[n:n + 200]
            r = self.run("hash-object", "--no-filters", "--", *part, cwd=top)
            raw = r.stdout.split()
            if r.returncode or len(raw) != len(part):
                return None
            for p, sha in zip(part, raw):
                if sha == blobs[p]:
                    continue
                r = self.run("cat-file", "--filters", "--path=" + p, blobs[p], cwd=top, inp=b"")
                try:
                    with open(os.path.join(top, p), "rb") as fh:
                        same = r.returncode == 0 and fh.read() == r.stdout
                except OSError:
                    return None
                if not same:
                    res.append(p)
                    if len(res) > 8:   # enough to say so
                        return res
        return res

    def rebasing(self, w):
        """The branch an unfinished rebase in this worktree will come back to: git calls the worktree detached meanwhile."""
        gitdir = self.out("rev-parse", "--absolute-git-dir", cwd=w["path"]) if os.path.isdir(w["path"]) else ""
        for x in ("rebase-merge", "rebase-apply"):
            try:
                with open(os.path.join(gitdir, x, "head-name"), encoding="utf-8", errors="replace") as fh:
                    return re.sub(r"^refs/heads/", "", fh.read().strip())
            except OSError:
                pass
        return ""

    def only_here(self, w):
        """Why removing this worktree could lose a commit that only its history still knows (made on no branch, then left),
        or "". What the history of its branch leads to stays with the branch, also the steps of an earlier rebase."""
        gitdir = self.out("rev-parse", "--absolute-git-dir", cwd=w["path"])
        r = self.run("reflog", "show", "--format=%H", "HEAD", cwd=w["path"])
        try:   # git says nothing about a history it may not read: it shows that of the branch
            open(os.path.join(gitdir, "logs", "HEAD"), "rb").close()
        except FileNotFoundError:
            pass
        except OSError:
            gitdir = ""
        if r.returncode or not gitdir:
            return "its history cannot be read"
        branch = set(self.lines("reflog", "show", "--format=%H", "refs/heads/" + w["branch"])) if w["branch"] else set()
        mine = set(r.stdout.split()) | set(self.lines("rev-parse", "-q", "--verify", "ORIG_HEAD^{commit}", cwd=w["path"]))
        mine -= branch
        if not mine:
            return ""
        r = self.run("rev-list", "--count", "--ignore-missing", *sorted(mine), "--not", "--branches", "--tags", "--remotes", *sorted(branch))
        return "" if r.returncode == 0 and r.stdout.strip() == "0" else "its history holds a commit that is on no branch"

    # --- all items

    def tree_state(self, w, res):
        """keep, unsure or clean; adds the worktree to RES unless it is kept."""
        if not os.path.isdir(w["path"]):
            return "unsure"
        if self.in_use(w) or self.is_hub(w) or (w["branch"] and self.protected(w["branch"])):
            return "keep"
        i = self.item("worktree", w["path"], f"refs/heads/{w['branch']}" if w["branch"] else "HEAD", w["sha"])
        if not i:
            return "keep"
        dirty, lost = self.files(w)
        if dirty:
            return "keep"
        if lost:
            i.update(result="unsure", reason="holds ignored or hidden files that would be lost: " + ", ".join(lost[:8])
                     + (f" and {len(lost) - 8} more" if len(lost) > 8 else ""))
        elif i["result"] == "clean":
            why = self.only_here(w)
            if why:
                i.update(result="unsure", reason=why)
        i.update(branch=w["branch"], date=self.out("log", "-1", "--date=short", "--format=%cd", w["sha"]))
        res.append(i)
        return i["result"]

    def items(self, origin=True):
        if not self.base:
            return []
        res, trees, all_trees = [], {}, self.worktrees()
        self.paths = [w["path"] for w in all_trees]
        fmt = "%(refname)%00%(objectname)%00%(upstream:track)%00%(committerdate:short)%00%(authorname)%00%(authoremail:trim)"
        refs = [x.split("\0") for x in self.lines("for-each-ref", "--format=" + fmt, "refs/heads", *(["refs/remotes/origin"] if origin else []))]
        in_main = set(self.lines("for-each-ref", "--merged", self.base, "--format=%(refname)", "refs/heads"))
        owners = {}   # branch -> the worktrees that have it
        for w in all_trees:
            owners.setdefault(w["branch"] or self.rebasing(w), []).append(w)
        going_on = set()

        def tree(w):
            """The state of a worktree, looked at once: keep, unsure or clean."""
            if w["path"] not in trees:
                trees[w["path"]] = self.tree_state(w, res)
            return trees[w["path"]]

        def branch(ref, sha, track, date, *_):
            name = ref[len("refs/heads/"):]
            state, path = min(((tree(w), w["path"]) for w in owners.get(name, [])), key=lambda x: ("keep", "unsure", "clean").index(x[0]), default=("", ""))
            i = None if self.protected(name) or state == "keep" else self.item("branch", name, ref, sha, gone="gone" in track)
            if i and state == "unsure":
                i.update(result="unsure", reason=f"open in the worktree {path}, which is unsure or missing")
            if i:
                i.update(date=date, **({"worktree": path} if path else {}))
                res.append(i)
            if not i or i["result"] != "clean":
                going_on.add(name)

        # a session start has little time: first the branches whose last commit is on the main branch, those without a
        # worktree before those with one; then the worktrees; last what needs the slow rebase and squash checks
        heads = sorted((r for r in refs if r[0].startswith("refs/heads/")), key=lambda r: r[0][len("refs/heads/"):] in owners)
        for r in heads:
            if r[0] in in_main:
                branch(*r)
        for w in sorted(all_trees, key=lambda w: not self.is_in_main(w["sha"])):
            tree(w)
        for r in heads:
            if r[0] not in in_main:
                branch(*r)
        me = self.out("config", "user.email")
        for ref, sha, _, date, author, mail in refs:
            name = ref[len("refs/remotes/origin/"):]
            if ref.startswith("refs/heads/") or name == "HEAD" or self.protected(name) or name in going_on:
                continue
            i = self.item("origin", name, ref, sha)
            if i:
                if not me or mail != me:
                    i.update(result="unsure", reason=f"last commit by {author}: theirs to delete")
                i["date"] = date
                res.append(i)
        order = {"worktree": 0, "branch": 1, "origin": 2}
        return sorted(res, key=lambda i: (order[i["kind"]], i["name"]))

    def is_hub(self, w):
        return os.path.realpath(w["path"]) == os.path.realpath(os.path.join(self.root, L.DIR))

    def item(self, kind, name, ref, sha, gone=False):
        why = self.merged(sha) if sha else ""
        if not why and not gone:
            return None
        res = "clean" if why else "unsure"
        if not why:
            why = "gone from origin, but its content was not found on the main branch"
        elif why == "merged" and self.no_own_commit(ref, sha):
            res, why = "unsure", "no commit of its own: it may be new"
        return {"kind": kind, "name": name, "sha": sha, "result": res, "reason": why, "id": f"{kind}:{name}@{sha}"}


def fingerprint(lines):
    """A hash of a diff without its line numbers and, for text, without its blob ids. "" for no change."""
    h, held, n = hashlib.sha256(), b"", 0
    for ln in lines:
        if ln.startswith(b"index "):
            held = ln
            continue
        if ln.startswith(b"@@ "):
            ln = b"@@"
        elif ln.startswith(b"Binary files "):
            ln = held   # two binary files are the same only by their ids
        if ln:
            n += 1
            h.update(ln + b"\n")
    return h.hexdigest() if n else ""


def fetch(root, limit, prune):
    """Bring the origin/* references up to date; no question to the person, LIMIT seconds. True when it worked."""
    if not L.out(root, "remote", "get-url", "origin"):
        return False
    ssh = os.environ.get("GIT_SSH_COMMAND") or L.out(root, "config", "core.sshCommand") or "ssh"
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="true", SSH_ASKPASS="true",
               SSH_ASKPASS_REQUIRE="never", GIT_SSH_COMMAND=ssh + " -o BatchMode=yes -o ConnectTimeout=5")
    cmd = ["git", "-C", root, "-c", "gc.auto=0", "-c", "maintenance.auto=false", "fetch", "-q", "--no-tags", *(["--prune"] if prune else []), "origin"]
    try:
        p = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    try:
        return p.wait(limit) == 0
    except subprocess.TimeoutExpired:
        p.terminate()   # git removes its lock files on this signal
        try:
            p.wait(1)
        except subprocess.TimeoutExpired:
            p.kill()
        return False


def do_list(cwd, args):
    if set(args) - {"--json", "--no-fetch"}:
        return usage()
    root = L.main_root(cwd)
    fresh = "--no-fetch" not in args and fetch(root, 60, prune=True)
    repo = Repo(cwd)
    items = repo.items()
    if "--json" in args:
        print(json.dumps({"main": repo.main, "fetched": fresh, "items": items}, indent=1, ensure_ascii=False))
        return 0
    if not repo.base:
        print("cleanup: no main branch found (origin/HEAD, main, master)")
        return 0
    if not fresh:
        print("cleanup: read from the last fetch; a merge or a branch that came later is not seen")
    heads = {"worktree": "Worktrees", "branch": "Branches on this machine", "origin": "Branches on origin (shared with the team)"}
    clean = [i for i in items if i["result"] == "clean"]
    for k, title in heads.items():
        rows = [i for i in clean if i["kind"] == k]
        if rows:
            print(title)
        for i in rows:
            print(f"  {i['id']}  {i['reason']}" + (f", last commit {i['date']}" if i.get("date") else "")
                  + (f"; needs its worktree {i['worktree']} removed too" if i.get("worktree") else ""))
    unsure = [i for i in items if i["result"] == "unsure"]
    if unsure:
        print("Not offered")
    for i in unsure:
        print(f"  {i['kind']} {i['name']} ({i['sha'][:7]})  {i['reason']}")
    if not items:
        print(f"cleanup: nothing to remove; every other branch and worktree has work that is not on {repo.main}, or is in use or protected")
    return 0


def do_apply(cwd, args):
    want = []
    for a in args:
        m = re.fullmatch(r"(worktree|branch|origin):(.+)@([0-9a-f]{40}|[0-9a-f]{64})", a, re.S)
        if not m:
            print(f"cleanup: not an id from `list`: {a} (KIND:NAME@COMMIT, the full commit). Nothing was deleted.", file=sys.stderr)
            return 2
        if m.groups() not in want:
            want.append(m.groups())
    if not want:
        return usage()
    root = L.main_root(cwd)
    if L.out(root, "remote", "get-url", "origin") and not fetch(root, 60, prune=True):   # main may have moved back since the list
        print("cleanup: could not fetch; checked against the last fetch")
    repo = Repo(cwd)
    now = {(i["kind"], i["name"]): i for i in repo.items()}
    skipped, go = 0, {"worktree": [], "branch": [], "origin": []}
    for kind, name, sha in want:
        i = now.get((kind, name))
        why = ("not merged, protected, in use or already gone" if not i else i["reason"] if i["result"] != "clean"
               else f"it changed since the list (now {i['sha'][:7]})" if i["sha"] != sha else "")
        if why:
            skipped += 1
            print(f"skipped {kind} {name}: {why}")
        else:
            go[kind].append(i)
    log = open(LS.path(repo.root, "cleanup.log"), "a", encoding="utf-8", errors="surrogateescape")   # no log, no deletion

    def done(i):
        log.write("\t".join((datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), i["kind"], i["name"], i["sha"])) + "\n")
        log.flush()
        print(f"deleted {i['kind']} {i['name']} ({i['sha'][:7]})")

    def failed(i, why):
        said = [x for x in (why or "").strip().splitlines() if x.strip() and not x.startswith("hint:")]   # advice is not the reason
        print(f"skipped {i['kind']} {i['name']}: {said[0] if said else 'git refused'}")
        return 1

    for i in go["worktree"]:
        r = repo.run("worktree", "remove", i["name"], limit=TREE_LIMIT)
        why = "the removal did not finish in time; some of its files may be gone, its commits are not" if r.returncode == 124 else r.stderr
        skipped += failed(i, why) if r.returncode else done(i) or 0
    for i in go["branch"]:
        if i.get("worktree") and os.path.isdir(i["worktree"]):
            skipped += failed(i, f"its worktree {i['worktree']} is still there; tick the worktree too")
            continue
        if repo.out("rev-parse", "-q", "--verify", "refs/heads/" + i["name"]) != i["sha"]:
            skipped += failed(i, "it changed a moment ago")
            continue
        r = repo.run("branch", "-D", "--", i["name"])   # -d refuses a squash merge; the check is repo.merged()
        skipped += failed(i, r.stderr) if r.returncode else done(i) or 0
    if go["origin"]:   # one push, so a pre-push hook runs once; the lease refuses a branch somebody pushed to
        r = repo.run("push", "--porcelain", "--no-follow-tags", *[f"--force-with-lease=refs/heads/{i['name']}:{i['sha']}" for i in go["origin"]],
                     "origin", *[f":refs/heads/{i['name']}" for i in go["origin"]], limit=PUSH_LIMIT)
        rows = {x.split("\t")[1]: x for x in r.stdout.splitlines() if x.count("\t") >= 2}
        there = repo.run("ls-remote", "--heads", "origin") if r.returncode else None   # a push that broke off may have deleted
        left = {x.split("\t")[-1] for x in there.stdout.split("\n")} if there and there.returncode == 0 else None
        why = "the push did not finish in time" if r.returncode == 124 else r.stderr
        for i in go["origin"]:
            ref = f"refs/heads/{i['name']}"
            row = rows.get(":" + ref, "")
            gone = row.startswith("-") or (left is not None and ref not in left)
            skipped += done(i) or 0 if gone else failed(i, row.split("\t")[-1] if row else why)
    log.close()
    if skipped:
        print(f"cleanup: {skipped} of {len(want)} skipped")
    return 1 if skipped else 0


def do_brief(cwd):
    root = L.main_root(cwd)
    if not L.out(root, "rev-parse", "-q", "--verify", "HEAD"):
        return 0
    end = time.monotonic() + FETCH_LIMIT - 1 + COUNT_LIMIT   # a fetch that is slow to stop takes from the counting
    f = LS.path(root, "cleanup-fetch")
    try:
        recent = time.time() - os.path.getmtime(f) < DAY
    except OSError:
        recent = False
    if not recent:
        with open(f, "w", encoding="utf-8") as fh:   # before the try: being offline costs one wait a day
            fh.write("")
        fetch(root, FETCH_LIMIT - 1, prune=False)
    items = Repo(cwd, deadline=min(end, time.monotonic() + COUNT_LIMIT)).items(origin=False)
    n = [sum(1 for i in items if i["result"] == "clean" and i["kind"] == k) for k in ("branch", "worktree")]
    parts = [f"{c} {w if c == 1 else p}" for c, w, p in ((n[0], "branch", "branches"), (n[1], "worktree", "worktrees")) if c]
    if parts:
        print(f"Cleanup: {' and '.join(parts)} {'is' if sum(n) == 1 else 'are'} merged. Say \"dọn dẹp\" to choose what to remove.")
    return 0


def usage():
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2


def main(argv):
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="backslashreplace")   # names git gives, whatever the terminal speaks
    cwd = os.getcwd()
    if not argv or argv[0] not in ("list", "apply", "brief"):
        return usage()
    if not L.out(cwd, "rev-parse", "--git-dir"):
        print("cleanup: not a git repo", file=sys.stderr)
        return 2
    return do_list(cwd, argv[1:]) if argv[0] == "list" else do_apply(cwd, argv[1:]) if argv[0] == "apply" else do_brief(cwd)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

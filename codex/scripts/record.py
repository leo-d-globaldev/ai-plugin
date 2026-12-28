#!/usr/bin/env python3
"""Keep the result of a review or of a verifier run with its intent, where the team can read it.

  record.py review ID SHA FILE [--base BASE] [--project DIR]
      FILE (a result of /ship-review with a plain "Verdict: no-important|important" line) becomes
      <intent-home>/<ID>/reviews/<sha>.md; the push gate looks for that file. ID "-" (work with no intent), a hub that
      is not here, or an intent folder that does not exist -> .ai-local/reviews/<sha>.md of this repo.
      --project DIR: the reviewed commit is in this repo, the intent is in the project at DIR (a QC repo). Written
      with the intent and in .ai-local/reviews/ of this repo, whose push gate looks there.
  record.py verify ID FILE [--project DIR]
      FILE (a verifier report with a "VERDICT: PASS|FAIL|BLOCKED" line) is added to <intent-home>/<ID>/verify.md as
      the next round; earlier rounds stay. No intent folder -> .ai-local/verify-ID.md.

People without access to the code may read the hub. So a text with a code block, or that looks like it holds a key, a
token or a password, is refused (exit 1, nothing written, the line is named, the value is not printed): correct the
result file and run it again. The output under "Commands run" of a verifier report is left out, its commands stay. The
paths of this repo, of the home folder and of temp folders are written as ".", "~" and "TMP".
Writes files only; committing them is the caller's step. For one release a review is also written to .gdv/reviews/ when
this clone has a .gdv/ folder or a pre-push hook copied before 1.13.0: an older hook or Codex package reads only that.
"""
import argparse, os, re, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger as L  # noqa: E402
import local_state as LS  # noqa: E402

SECRETS = (
    r"-----BEGIN [A-Z ]*PRIVATE KEY", r"\b(AKIA|ASIA)[0-9A-Z]{16}\b", r"\bgh[pousr]_[A-Za-z0-9]{20,}", r"\bgithub_pat_\w{20,}",
    r"\bglpat-[\w-]{16,}", r"\bsk-[\w-]{20,}", r"\b[srp]k_(live|test)_\w{16,}", r"\bAIza[\w-]{30,}", r"\bnpm_[A-Za-z0-9]{30,}",
    r"\bxox[abeprs]-[\w-]{10,}", r"\beyJ[\w-]{8,}\.eyJ[\w-]{8,}", r"://[^/\s:@]+:[^/\s@]+@",
    r"(?i:\bauthorization[\"'`]?\s*[:=]\s*[\"'`]?basic)\s+(?=\S*(?:\d|=|[a-z][A-Z]))[A-Za-z0-9+/]{8,}", r"(?i)\bbearer\s+(?=\S*\d)[\w.~+/=-]{20,}")
WORD = r"(?i)(?:passw(?:or)?d|secret|token|(?:api|access|private)[_-]?key)[\w-]*[\"'`]?\s*"
NAMED = (re.compile(WORD + r"[:=]\s*[\"'`]?([^\s\"'`]{12,})"),   # token: VALUE, token=VALUE
         re.compile(WORD + r"[=!]==?\s*[\"'`]([^\s\"'`]{12,})"),   # token == "VALUE"
         re.compile(WORD + r"\bis\s+[\"'`]?([A-Za-z0-9+/=]{12,})(?![\w-])([^\s\"'`]*)"))   # the token is VALUE, and what follows it up to a space
PLACE = re.compile(r"[\w@.\[\]/-]+\.[A-Za-z]\w{0,9}([:#][L\d:-]+)?(::[\w.\[\]-]+)*[.,;)]*$")   # path/file.ext:12, path/file.py::test_name
TERM = re.compile(r"(?i)o?auth2|base(?:32|64)|sha(?:1|224|256|384|512)|[hrep]s(?:256|384|512)|md5|pbkdf2|argon2|ed25519|utf8|v\d{1,2}(?![\d]|(?-i:[a-z]))")   # words with a digit in names
PREFIX = re.compile(r"^(?:\s*>)*(\s*)((?:[-*+]|\d+[.)])\s+)?")   # quote marks, indent, list bullet
FENCE = re.compile(r"(?:(?:>|[-*+]|\d+[.)])\s*)*(`{3,}|~{3,}|(?i:<pre\b))")
SECTION = re.compile(r"(?i)[#*_]*(?:(?<=[#*_])\s+)?((?:acceptance )?criteria|problems?|files changed|weakened tests|not checked)\b")


def is_name(value):
    """A value that reads as a name in code (refreshTokenV2, PBKDF2WithHmacSHA256, src/module7/handlers), not as a key."""
    if re.fullmatch(r"[a-z]{2,}\d?(?:/[a-z]{2,}\d?)+", value):
        return True
    rest = TERM.sub(" ", value)
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", rest)
    return not re.search(r"[\d+=]", rest) and sum(map(len, words)) >= 3 * len(words)   # a random key has short runs


def has_secret(line):
    """A known key format, or a value (letters and digits, 12 or more) after a word such as password; a file and line
    after that word is a place, which is how a finding should name it."""
    if any(re.search(p, line) for p in SECRETS):
        return True
    def value(v):
        return re.search(r"\d", v) and re.search(r"[A-Za-z]", v) and not PLACE.match(v)
    return any(value(v) for p in NAMED[:2] for v in p.findall(line)) or \
        any(value(v) and not PLACE.match(v + rest) and not is_name(v) for v, rest in NAMED[2].findall(line))


# where a full path can start: not inside another path (src/app, [id]/tmp), but after file:// or an option (-I/app)
START = r"(?:(?<=file://)|(?<=\s-\w)|(?<![\w.~\])}*$%@/-]))"


def no_machine_path(text, roots):
    """TEXT with the repo's own folder as ".", the home folder as "~" and temp folders as "TMP": they name a person and
    a machine. A path typed for a shell (with backslashes) counts too."""
    for full, short in [(r, ".") for r in roots] + [(os.path.expanduser("~"), "~")]:
        for p in sorted({full, os.path.realpath(full)}, key=len, reverse=True):
            if len(p) > 1:
                text = re.sub(START + "".join(r"\\?" + re.escape(c) for c in p) + r"(?![\w-])", lambda m: short, text)
    return re.sub(START + r"(/private)?/(tmp|var/folders)/[^\s`'\"()]*", "TMP", text)


def git(cwd, *a):
    r = subprocess.run(["git", "-C", cwd, *a], capture_output=True, encoding="utf-8", errors="surrogateescape", timeout=20)   # git names folders in UTF-8, also on Windows
    return r.stdout.strip() if r.returncode == 0 else ""


def intent_dir(root, iid):
    """The folder of the intent when it can be written here, else None."""
    if iid == "-":
        return None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}", iid) or ".." in iid:
        sys.exit(f"record: '{iid}' is not a ticket key or intent ID")
    top = L.main_root(root)
    h = L.hub(top)
    if h["kind"] in ("branch", "repo"):
        homes = [h["intent_home"]] if L.has_worktree(top) else []
    else:   # legacy layout: the intents are on the branch of this checkout, or in a docs repo next to the main one
        homes = [os.path.join(root, os.path.relpath(h["intent_home"], top)), h["intent_home"]]
    return next((d for d in (os.path.join(x, iid) for x in homes) if os.path.isdir(d)), None)


def refuse(why):
    sys.exit(f"record: {why}; nothing written")


def no_secret(text):
    for n, line in enumerate(text.splitlines(), 1):
        if has_secret(line):
            refuse(f"line {n} looks like it holds a key, a token or a password. Say where it is (file:line), not what it is")


def no_code(lines):
    """LINES is [(number, text)]. A code block is refused, not cut: a cut can take a finding or the verdict with it."""
    before = ""
    for n, line in lines:
        m = PREFIX.match(line)
        if FENCE.match(line[m.end():]):
            refuse(f"line {n} opens or closes a code block. Name file:line and describe it instead")
        if line.strip() and not before.strip(" >") and not m.group(2) and len(m.group(1).expandtabs(4)) >= 4:
            refuse(f"line {n} is indented like code. Name file:line and describe it instead")
        before = line


def no_output(text):
    """The lines of a verifier report without the output of its commands: from the title "Commands run" to the next
    title only the lines of the commands stay ("- `command` -> exit N", "- `command`: not run"). Anywhere else a code block is refused.
    A dropped line that is not indented is not written as output: the person is told, it may be a title or a command."""
    keep, inside, fence, seen, odd = [], False, "", False, []
    for n, line in enumerate(text.splitlines(), 1):
        if not inside and re.match(r"(?i)[#*_]*\s*commands run\b", line):
            inside = seen = True
            keep.append((n, "Commands run:"))
            continue
        if inside:
            body = line[PREFIX.match(line).end():]
            m = FENCE.match(body)
            if fence:
                if m and m.group(1).startswith(fence) and not body.strip().strip(fence[0]):
                    fence = ""
                continue
            if m:
                fence = m.group(1)
                continue
            if not SECTION.match(line):
                if re.match(r"\s*- .*->\s*exit\b|- `", line):
                    keep.append((n, line))
                elif re.match(r"\S", line):
                    odd.append(n)
                continue
            inside = False
            keep.append((n, ""))
        keep.append((n, line))
    if fence:
        refuse("a code block under Commands run is never closed")
    if odd:
        print(f"record: line {odd[0]}" + (f" and {len(odd) - 1} more" if odd[1:] else "") + " under Commands run left out: not indented like output, and not "
              'a command ("- `command` -> exit N") or a title of the report form. If it is not output, add it to the saved round by hand', file=sys.stderr)
    if not seen and not re.search(r"(?im)^verdict:\s*blocked", text):
        refuse('the report has no "Commands run:" part, so command output cannot be told from the rest')
    return keep


def verdict(text, words):
    """The word of the one verdict line of the text that will be saved."""
    found = re.findall(r"^Verdict:[ \t]*(\S.*)$", text, re.M | re.I)
    m = re.match(rf"({words})\b(?!\s*\|)", found[0], re.I) if len(found) == 1 else None
    if not m:
        refuse(f'the result needs one plain line "Verdict: {words}", at the start of a line')
    return m.group(1)


def old_reader(root):
    """True when something in this clone may still read .gdv/reviews/ only."""
    if os.path.isdir(os.path.join(root, LS.OLD)):
        return True
    try:
        hook = open(os.path.join(root, git(root, "rev-parse", "--git-path", "hooks/pre-push")), encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        return False
    return "GDV AI-KIT review gate" in hook and LS.NEW not in hook


def write(path, text):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", errors="backslashreplace") as fh:
            fh.write(text)
    except OSError as e:
        sys.exit(f"record: cannot write {path} ({e.strerror})")
    print(f"record: {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("review"); r.add_argument("id"); r.add_argument("sha"); r.add_argument("file"); r.add_argument("--base", default="")
    v = sp.add_parser("verify"); v.add_argument("id"); v.add_argument("file")
    for p in (r, v):
        p.add_argument("--project", default="")
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")   # a folder name the terminal encoding cannot show
    root = git(os.getcwd(), "rev-parse", "--show-toplevel") or sys.exit("record: not in a git repo")
    project = root
    if a.project:
        project = git(a.project, "rev-parse", "--show-toplevel") or sys.exit(f"record: {a.project} is not a git repo")
    try:
        with open(a.file, encoding="utf-8-sig") as fh:
            raw = fh.read()
    except (OSError, UnicodeDecodeError) as e:
        refuse(f"cannot read {a.file} ({type(e).__name__}); it must be a UTF-8 text file")
    raw = no_machine_path(raw, [root, L.main_root(root), project])
    folder = intent_dir(project, a.id)
    if not folder and a.id != "-":
        print(f"record: no folder of {a.id} in an intent home reachable from here: kept on this machine", file=sys.stderr)
    today = time.strftime("%Y-%m-%d")
    if a.cmd == "review":
        sha = git(root, "rev-parse", "--verify", "--quiet", a.sha + "^{commit}") or sys.exit(f"record: {a.sha} is not a commit of this repo")
        no_code(list(enumerate(raw.splitlines(), 1)))
        verdict(raw, "no-important|important")
        no_secret(raw)
        head = f"Review of {sha} on {git(root, 'rev-parse', '--abbrev-ref', 'HEAD')}, {today}" + (f", base {a.base}" if a.base else "")
        text = f"{head}\n\n{raw.strip()}\n"
        if folder:
            write(os.path.join(folder, "reviews", sha + ".md"), text)
        if not folder or os.path.realpath(project) != os.path.realpath(root):
            write(LS.path(root, "reviews", sha + ".md"), text)
        if old_reader(root):
            new = not os.path.isdir(os.path.join(root, LS.OLD))
            write(os.path.join(root, LS.OLD, "reviews", sha + ".md"), text)
            if new:
                with open(os.path.join(root, LS.OLD, ".gitignore"), "w", encoding="utf-8") as fh:
                    fh.write("*\n")
        return
    lines = no_output(raw)
    no_code(lines)
    kept = "\n".join(t for _, t in lines).strip() + "\n"
    word = verdict(kept, "PASS|FAIL|BLOCKED")
    no_secret(kept)
    body = re.sub(r"^#", "###", kept, flags=re.M)   # only a round is a level 2 heading
    path = os.path.join(folder, "verify.md") if folder else LS.path(root, f"verify-{a.id}.md")
    old = open(path, encoding="utf-8").read() if os.path.isfile(path) else f"# Verifier rounds: {a.id}\n"
    n = len(re.findall(r"^## Round \d+ ", old, re.M)) + 1
    write(path, f"{old.rstrip()}\n\n## Round {n} · {today} · {word.upper()}\n\n{body}")


if __name__ == "__main__":
    main()

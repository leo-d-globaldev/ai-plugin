#!/bin/sh
# GDV AI-KIT review gate for pushes made outside Claude (optional; /ship-init copies it to .git/hooks/pre-push after a yes).
# Checks each branch commit the push sends for an AI review <sha>.md (written by /ship-review) in reviews/ of an intent folder,
# in .ai-local/reviews/ or in its old name .gdv/reviews/, the same way as hooks/gates.py: a push of documents only (intent home, .ai/) needs none, and documents committed after a
# reviewed commit keep that review. Tags are not checked.
# review-gate (in the "## AI-KIT" section of CLAUDE.md): block -> stop the push; ask -> warn only; off -> nothing.
# The ai/ledger branch (scripts/ledger.py) needs no review, but a deletion or a non-fast-forward update of it is
# always refused, whatever review-gate says: it holds the only copy of the intents and work log records.
# Skip once, on purpose: git push --no-verify (the Dev lead's call; the PR review still applies).
root=$(git rev-parse --show-toplevel) || exit 0
if [ ! -f "$root/CLAUDE.md" ]; then  # a linked worktree (.ai-ledger/): use the main worktree's CLAUDE.md
  common=$(git rev-parse --git-common-dir) || exit 0
  case "$common" in /*) ;; *) common="$PWD/$common" ;; esac
  root=$(dirname "$common")
fi
[ -f "$root/CLAUDE.md" ] || exit 0
grep -q '^## AI-KIT[[:space:]]*$' "$root/CLAUDE.md" || exit 0
kit() {  # value of "- KEY: value" in the AI-KIT section, lower-case key match
  awk -v key="$1" '/^## /{k=($0 ~ /^## AI-KIT[[:space:]]*$/); next}
    k { line=$0; l=tolower(line); if (l ~ "^- *" key ":") { sub(/^- *[^:]*: */, "", line); sub(/[[:space:]]*#.*$/, "", line); sub(/[[:space:]]+$/, "", line); print line; exit } }' "$root/CLAUDE.md"
}
mode=$(kit review-gate | tr 'A-Z' 'a-z'); [ -n "$mode" ] || mode=block
home=$(kit intent-home | awk '{print $1}' | sed -e 's|^\./||' -e 's|/$||'); case "$home" in ""|../*) home=intent ;; esac
# where the intent folders are, to read reviews: relative to this checkout, or to the main one from a linked worktree
rhome=$(kit intent-home | awk '{print $1}')
if [ -z "$rhome" ]; then
  rhome=intent
  { [ "$(kit hub | tr 'A-Z' 'a-z')" = branch ] || [ "$(kit ledger | tr 'A-Z' 'a-z')" = on ]; } && rhome=.ai-ledger/intent
fi
common=$(git rev-parse --git-common-dir)
case "$common" in /*) ;; *) common="$PWD/$common" ;; esac
main=$(dirname "$common")
case "$rhome" in /*) rroot=$rhome; rmain=$rhome ;; *) rroot="$root/$rhome"; rmain="$main/$rhome" ;; esac

only_docs() {  # $1 base, $2 sha: at least one file changed and all under $home/ or .ai/
  files=$(git diff --name-only "$1" "$2")
  [ -n "$files" ] || return 1
  printf '%s\n' "$files" | while IFS= read -r f; do
    case "$f" in .ai/*|"$home"/*) ;; *) echo x ;; esac
  done | grep -q x && return 1
  return 0
}
main_base() {
  for ref in origin/HEAD origin/main origin/master main master; do
    git rev-parse --verify --quiet "$ref" >/dev/null && { git merge-base "$ref" "$1"; return; }
  done
}
verdict_of() {  # prints the verdict on commit $1: none, ok or important (one important file is enough)
  v=none
  for f in "$rroot"/*/reviews/"$1".md "$rmain"/*/reviews/"$1".md "$root/.ai-local/reviews/$1.md" "$root/.gdv/reviews/$1.md"; do
    [ -f "$f" ] || continue
    if [ ! -r "$f" ] || grep -Eiq '^Verdict:[[:space:]]*important' "$f"; then v=important; elif [ "$v" = none ]; then v=ok; fi
  done
  # with no hub the review is committed on the pushed branch ($tip), which need not be the one checked out
  t=$(printf '%s\n' "$committed" | grep "/reviews/$1\.md$") && while IFS= read -r f; do
    if ! git cat-file -e "$tip:$f" 2>/dev/null || git show "$tip:$f" | grep -Eiq '^Verdict:[[:space:]]*important'; then v=important; elif [ "$v" = none ]; then v=ok; fi
  done <<EOT
$t
EOT
  echo "$v"
}
review_for() {  # prints the verdict on $1, or on its nearest reviewed ancestor with only documents since
  v=$(verdict_of "$1")
  [ "$v" != none ] && { echo "$v"; return; }
  for anc in $(git rev-list --first-parent --max-count=50 "$1" | tail -n +2); do
    v=$(verdict_of "$anc")
    if [ "$v" != none ]; then
      if only_docs "$anc" "$1"; then echo "$v"; else echo none; fi
      return
    fi
  done
  echo none
}

status=0
zero=0000000000000000000000000000000000000000
while read -r local_ref local_sha remote_ref remote_sha; do
  if [ "$remote_ref" = refs/heads/ai/ledger ]; then
    if [ "$local_sha" = "$zero" ]; then
      echo "AI-KIT: ai/ledger holds the intents and work log records; it is not deleted." >&2; exit 1
    fi
    if [ "$remote_sha" != "$zero" ] && ! { git cat-file -e "$remote_sha^{commit}" 2>/dev/null &&
        git merge-base --is-ancestor "$remote_sha" "$local_sha"; }; then
      echo "AI-KIT: this ai/ledger push is not a fast-forward; run scripts/ledger.py push (fetch, rebase, push)." >&2; exit 1
    fi
    continue
  fi
  [ "$mode" = off ] && continue
  case "$local_sha" in "$zero") continue ;; esac
  case "$local_ref" in refs/tags/*) continue ;; esac
  # ai/ledger is an orphan branch of documents only: it has no merge-base with main, so only_docs can never exempt it.
  # Pushed under another remote name it is still the ledger (the remote_ref check above guards its own name), except onto
  # the main branch: that goes on to the review check.
  case "$local_ref" in refs/heads/ai/ledger)
    case "$remote_ref" in refs/heads/main|refs/heads/master) ;; *) continue ;; esac ;;
  esac
  sha=$(git rev-parse --verify --quiet "$local_sha^{commit}") || continue
  base=$(main_base "$sha")
  if [ -n "$base" ] && [ "$base" != "$sha" ] && only_docs "$base" "$sha"; then continue; fi
  tip=$sha
  committed=
  case "$rhome" in /*|../*) ;; *) committed=$(git -c core.quotePath=off ls-tree -r --full-tree --name-only "$sha" -- "$(printf '%s' "$rhome" | sed -e 's|^\./||' -e 's|/$||')" 2>/dev/null) ;; esac
  review=$(review_for "$sha")
  if [ "$review" = none ]; then
    echo "AI-KIT: $local_ref ($sha) has no AI review here. Run /ship-review in Claude Code (reviewed on another machine: scripts/ledger.py sync), then push again." >&2
    status=1
  elif [ "$review" = important ]; then
    echo "AI-KIT: the review of $sha has Important findings; the Dev lead decides. Push anyway with --no-verify." >&2
    status=1
  fi
done
[ "$mode" = ask ] && [ $status -ne 0 ] && { echo "AI-KIT: review-gate is ask: push allowed, see the warning above." >&2; exit 0; }
exit $status

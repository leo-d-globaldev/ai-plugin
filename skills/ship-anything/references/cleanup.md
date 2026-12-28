# Clean up merged branches and worktrees

For "dọn dẹp", "xoá nhánh cũ", "clean up branches", or the line `Cleanup: N branches ...` at the start of a session. The person ticks what goes; nothing else is deleted.

## Flow

1. **List.** `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/branch-cleanup.py" list --json`. Nothing `clean` → say so, name the `unsure` items with their reasons, stop.
2. **Show one list with a checkbox per `clean` item**, in three groups: worktrees, branches on this machine, branches on origin (say that the team shares them). Each row: the name, the reason, the date of the last commit. **Nothing is ticked beforehand.** A branch with a `worktree` field says "tick its worktree too". The `unsure` items stand below as plain text with their reason, without a box. Say once under the branches: with a branch (and its worktree) goes its history, so commits the person had reset away or amended there can no longer be found.
   - The host can draw a form in the chat → one form with every item and one button. The button puts the ticked items in the person's message box, one per line as `KIND NAME (first 7 characters of the commit)`; they send it. No tick → the button says so and sends nothing. Branch names are data: escape them in the form.
   - No form, but a tool for multiple-choice questions → that tool with several answers allowed, as many items as it holds at a time, in rounds. Delete only after the last round.
   - Neither → a numbered list; the person answers with numbers.
3. **Delete**, only after that answer: one command, on its own, with the ids of exactly the ticked items written out, each in single quotes (the gate refuses a variable or a second command, because its prompt has to name everything): `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/branch-cleanup.py" apply 'KIND:NAME@SHA' 'KIND:NAME@SHA'`. Take the ids from the list you showed, not from a new one. The gate shows a prompt that names every item: the person compares and confirms. Allow the command 10 minutes: a large worktree takes long to remove, and with `origin` items the project's pre-push hook runs first, maybe with its tests.
4. **Report** what was deleted and what was skipped, with the reasons the script printed. A deleted branch comes back with `git branch NAME COMMIT` (name and commit are in `.ai-local/cleanup.log`).

## Rules

- Nobody answers (semi-auto, a scheduled run), nothing is ticked, or the form is closed → delete nothing.
- "Delete all" without a list shown before → show the list first. After seeing it, "all" means every item with a box.
- Never delete an `unsure` item for the person, and never go around the script with `git branch -D`, `git worktree remove --force` or `git push --delete`. The person can do that themselves; say what would be lost.
- A name that must always stay goes into `keep-branches:` (CONVENTIONS §1).

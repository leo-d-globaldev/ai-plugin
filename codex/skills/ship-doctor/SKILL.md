---
name: ship-doctor
description: Use when the GDV AI-KIT seems not to work on Codex - a skill did not load, a push was not blocked or was blocked unexpectedly, hooks do nothing, the tracker does not answer, after installing or updating the plugin, or before a new person starts. Read-only health check with one fix per problem. Never edits a file or installs anything.
---

# ship-doctor (Codex)

Read-only. Each check is **ok**, **problem** (with the one fix) or **not checked** (with why). Read `../../CONVENTIONS.md` first. Paths `../../X` are relative to this folder; commands run in the repo.

## Checks

| # | Check | Problem when |
|---|---|---|
| 1 | Package version (`../../VERSION`; the installed plugin's `.claude-plugin/plugin.json` carries the same number) | `../../VERSION` missing |
| 2 | `## AI-KIT` section in `CLAUDE.md` | missing; a value outside the allowed ones (CONVENTIONS §1) |
| 3 | Codex reads it: `project_doc_fallback_filenames` includes `CLAUDE.md` in `~/.codex/config.toml` (or the project `.codex/config.toml`), or `AGENTS.md` points to the section | neither: Codex does not see the config. Fix: `$gdv-ai-kit:ship-init` |
| 4 | Data class | missing (treated as B); C while Codex works on this code: stop using Codex here |
| 5 | Role in `AGENTS.local.md` (`## AI-KIT me`) | missing or a value outside po, ba, dev, lead, qc, pm, all; the file not in `.gitignore` |
| 6 | Hub and intent home | (a QC repo with `qc-repo: .` and no `hub:`, `ledger:` or `intent-home:` → ok: its hub is in the project it tests) `python3 ../../scripts/kit-config.py hub` prints `kind: legacy` or `kind: none` (no `hub:` in AI-KIT: fix `$gdv-ai-kit:ship-init`, which sets the hub and offers `ledger.py migrate`), `present: False` (fix: `ledger.py init`, or clone the hub repo to the path in `intent-home`) or `remote: False` (nobody else sees the intents: add `origin` and push); `python3 ../../scripts/ledger.py status` prints a missing branch or worktree (`ledger.py init`), commits not pushed (`ledger.py push`), `behind` (`ledger.py sync`), an unresolved conflict, or work log records that wait in `.ai-local/worklog-pending/`; with `hub: repo`, a team key in the hub's `CLAUDE.md` that differs from this repo's section (in a QC repo, `qc-repo: .`, neither `qc-repo` nor `qc-signal` counts), or the hub folder missing from `writable_roots` in the Codex config (Codex then asks at every hub write) |
| 7 | Tracker | `adapter` set but its MCP tools are missing from this session; a `get-item` on a key the person gives fails |
| 8 | Hooks trusted | `python3` missing; the gate does not answer a dry run: `echo '{"tool_name":"Bash","tool_input":{"command":"git push --force"},"cwd":"'$PWD'"}' \| python3 ../../hooks/gates_codex.py` must print a JSON with `deny` (resolve the path from this folder); and ask the person whether `/hooks` shows the plugin's hooks as trusted (not checkable from here: say so) |
| 9 | Prefix rules | `~/.codex/rules/gdv.rules` missing (information) |
| 10 | Git hook | `.git/hooks/pre-push` missing or not executable (information) |
| 11 | Git ignore | `.ai-local/` shows in `git status` (fix: `python3 ../../scripts/local_state.py ensure`); `.ai/` ignored (the work log must be committed); with `hub: branch`, `.ai-ledger/` shows in `git status` (fix: `ledger.py init`) |
| 12 | Skill list | the Codex skill list (`/skills`) omits a gdv-ai-kit skill (the 2% description budget): fix is `skills.max_context_tokens` in `config.toml` |
| 13 | Leftovers | work logs still open (`python3 ../../scripts/worklog_codex.py pending`); `.ai-local/bugfix-lock.json` or `.gdv/bugfix-lock.json` whose bug intent is `merged` or later; a `.gdv/` folder (the old name of `.ai-local/`, still read for one release after 1.13.0: the person may delete it once no log is open and nothing waits in it); merged branches and worktrees: `python3 ../../scripts/branch-cleanup.py list --no-fetch` (information; it deletes nothing. Fix: say "dọn dẹp") |
| 14 | Model and effort | `python3 ../../scripts/kit-config.py models` prints a `problem:` line (a `model-*` value in `CLAUDE.md`, `AGENTS.local.md` or `CLAUDE.local.md` with a bad shape or an effort Codex does not know). Whether `codex exec` accepts the model on this account is not checked |
| 15 | Intent graph | `python3 ../../scripts/intent-graph.py --check` exits 1 (missing or stale: `intent-graph.py --write`, then commit `graph.json graph.html` on the hub) or prints a problem (unknown ID, cycle) |
| 16 | Knowledge base | `python3 ../../scripts/kb.py check` prints errors (exit 1: fix by `$gdv-ai-kit:ship-kb check`), stale cards or a merged intent whose `## KB delta` is not applied (`$gdv-ai-kit:ship-kb refresh`); `KB: no KB` for a project with code is information (`$gdv-ai-kit:ship-kb discover`) |
| 17 | Test automation | `python3 ../../scripts/kit-config.py qc`: a `problem:` line; `not-cloned` (clone it); `is-hub` (needs a separate repo). `no-qc-repo` and `off` are information. `automate: on` → the QC repo is not in `writable_roots` (unless it is this repo), its `.env` exists and is not ignored (`git -C REPO check-ignore .env`; never read it), or its `CLAUDE.md` has no `Test by tag` command (fix: `$gdv-ai-kit:ship-test --setup`) |

## Answer

1. First line: the project folder and the package version.
2. The table: `#`, check, result, detail or fix in one line.
3. One line per key set, from the script: `Models: easy gpt-x/medium (CLAUDE.md) · verify ...`; none set → `Models: not set (Codex uses its own default)`.
4. A last line: the first thing to fix, or "all ok".

---
name: ship-init
description: Sets up a project repo for the GDV AI-KIT on Codex, once per repo and once per person - writes the AI-KIT section of CLAUDE.md, the role in AGENTS.local.md, REVIEW.md, the project hub (the ai/ledger branch or a docs repo), the data class, the Codex config and the git pre-push hook. Run only when the person types it; it writes project config.
---

# ship-init (Codex)

First command in a repo, run by the person only. Read `../../CONVENTIONS.md` first. It writes nothing until the person has seen the full list of changes and said yes. Paths `../../X` are relative to this folder; commands run in the repo.

## Questions (one at a time, each with the default you suggest)

Skip a question the repo already answers (an existing `## AI-KIT` section with `hub:`).

1. **Your role(s):** po, ba, dev, lead, qc, pm (comma list) or all. Saved in `AGENTS.local.md` only (`## AI-KIT me`, `- role: qc`).
2. **Data class** under the customer contract: A, B or C (`../../docs/platform.md`). Unsure → B and tell the person to confirm with the delivery lead. C → write only `data-class: C`, tell the person Codex must not be used here, stop. On Codex, class A and B are allowed only with model training turned off for the account; class C never (see "Tools per data class" in the Codex README).
3. **The hub** (CONVENTIONS §2, The hub): every project has one place for `intent/`, `kb/` and `.ai/worklog/`; there is no option without it. First see where you run: `python3 "../../scripts/kit-config.py" hub`, and the folder's own `CLAUDE.md`. In a **hub folder** (its `CLAUDE.md` has `hub: repo` and an intent home inside it) → only the hub's own `CLAUDE.md` (team keys and `## Repos`) is set up. In a **code repo**, ask one question: "Does the project use a separate repo for docs and ledger?"
   - **No** (default for one repo or a monorepo) → `hub: branch`, `intent-home: ./.ai-ledger/intent`: the orphan branch `ai/ledger` of this repo.
   - **Yes, cloned** → ask its path (default `../PROJECT-docs`), check it with `kit-config.py hub --dir PATH`. **Yes, on the git host but not cloned** → print `git clone URL PATH` and wait until the person says it is cloned.
   - **Yes, and it does not exist yet** → create it locally, after the yes to the list: `python3 "../../scripts/ledger.py" init --create-hub PATH --key data-class=X --key mode=Y ... --repo NAME=GIT_URL`. Never create the remote repository and never push it: show the person the commands the script prints.
   Then `hub: repo`, `intent-home: ../PROJECT-docs/intent (git URL)`. The hub's `CLAUDE.md` already holds the team keys (`data-class`, `adapter`, `tracker-comments`, `qc-signal`, `mode`, `worklog`, `review-gate`, `qc-repo`, `qc-automate`, `tracker-project`, `model-*`) → copy them into this repo's section, say so in one line and skip questions 4, 5 and the team part of 7.
   A **legacy layout** (`ledger: off`, `intent-home: ./intent`, or `ledger: on` without `hub:`) → say what changes and offer the migration below.
4. **Tracker:** jira, windshift or none; `tracker-comments` (default off); the project key(s) to search (`tracker-project`). A tracker needs its MCP server in `~/.codex/config.toml` (see `config.toml.template`).
5. **QC signal, mode, work log, review gate:** as in CONVENTIONS §1. Work log `strict` is not enforced on Codex (edits arrive as `apply_patch`): it runs as `remind`. Only when the role has `qc` or `all`: is there a separate repo for test code (`qc-repo`: path and git URL)? Yes → write it, and its absolute path in `writable_roots`. No → leave it empty and say test automation is skipped until `$gdv-ai-kit:ship-test --setup`.
6. **Main branch** name, if not main, master, develop or trunk.
7. **Model and effort** (CONVENTIONS §1, section Model and effort; optional): for a change rated easy, medium or hard (the session that builds), for the verifier run and for the review run. Value `MODEL/EFFORT` (either part may be left out; empty or `default` = what Codex would use). `codex exec` gets them as `-m MODEL` and `-c 'model_reasoning_effort="EFFORT"'`; the model ids and the efforts a model accepts depend on the account, so ask the person for ids they use (`codex` shows them in `/model`); do not invent ids. Then: for the whole team (`CLAUDE.md`, default) or only for you (`AGENTS.local.md`). Running `$gdv-ai-kit:ship-init` again changes them.

## Changes it proposes (a list, then one yes)

- **CLAUDE.md**: the `## AI-KIT` section, with the `model-*` lines of question 7 when they are for the team (Codex reads it because `project_doc_fallback_filenames` lists CLAUDE.md; step below). Missing file → write it from `../../templates/CLAUDE.md`, under one page.
- **AGENTS.md** at the repo root, when missing, from `../../AGENTS.md.template` (a pointer to the AI-KIT section and the skills).
- **AGENTS.local.md** with `## AI-KIT me`, the role, and the `model-*` lines only when the person chose personal values in question 7; add `AGENTS.local.md` and `.ai-local/` to `.gitignore`.
- **REVIEW.md** from `../../templates/REVIEW.md`, when missing.
- **Hub.** `hub: branch`: `python3 "../../scripts/ledger.py" init` (creates `ai/ledger`, or joins the one on `origin`, and adds the worktree `.ai-ledger/`; once per clone). It writes inside `.git`, which the Codex sandbox may hold read-only: Codex then asks the person to approve the command, as it does for later hub commits. `hub: repo`: the hub folder exists and is on its main branch (`ledger.py init` checks), and Codex may write to it: add its absolute path to `writable_roots` under `[sandbox_workspace_write]` (see `../../config.toml.template`). Tell the Dev lead to protect the hub branch from force pushes and deletion on the git host. No `intent/` folder is created in the code repo.
- **Migration** (legacy layout only, after a yes of its own): `hub: branch` → `ledger.py migrate`; `hub: repo` → `ledger.py migrate --to-hub PATH`. Both copy and delete nothing: the old folders stay on their branches until the team removes them. In `CLAUDE.md`, `hub:` replaces `ledger:`.
- **Knowledge base** (once the hub exists): `python3 "../../scripts/kb.py" check --brief`. `kb/modules.yml` present → show the line it prints; a map with modules and no approval → a lead approves it (`$gdv-ai-kit:ship-kb discover`). Missing in a **new project** → write an empty registry (`version: 1`, `approved: ""`, `status: complete`, `modules: []`) to the hub's `kb/modules.yml`, then `ledger.py commit -m "docs(kb): empty registry" kb/modules.yml` and `ledger.py push`. Missing in a **project with code** → offer `$gdv-ai-kit:ship-kb discover`, now or later; init never scans the code itself.
- **Codex config** (`~/.codex/config.toml`, personal): merge `../../config.toml.template` (the `project_doc_fallback_filenames` line). Show the diff, never overwrite other keys.
- **Rules**: copy `../../rules/gdv.rules` to `~/.codex/rules/gdv.rules` (prompts for `git push`, `terraform apply`, `kubectl apply`, `helm upgrade`). Ask separately.
- **Git pre-push hook** (second layer for the review gate): copy `../../pre-push.sh` to `.git/hooks/pre-push`, `chmod +x`. Ask separately.

## After writing

1. Tell the person to open `/hooks` in Codex and **trust** the plugin's hooks. Until they do, the gates and the work log do nothing; `$gdv-ai-kit:ship-doctor` checks this.
2. Run `$gdv-ai-kit:ship-doctor` and show its table.
3. Say what was not done and why. Never push, never edit a file the person did not see in the list.

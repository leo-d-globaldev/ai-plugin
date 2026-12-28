# Test automation for QC

Read this before `--setup`, and before `--run` writes test code. How to write one good test: `../../skills/ship-build/references/testing.md`.

## Where test code goes

Only in the QC repo (`repo` of `kit-config.py qc`), on the branch `qc/ID` (below). Never in the hub, never a new e2e test in the product repo.

```
tests/FEATURE/BEHAVIOUR.spec.ts      tags: @PROJ-123 @PROJ-100 @regression
tests/journeys/JOURNEY.spec.ts       tags: @PROJ-100
```

- **File by feature, not by ticket.** FEATURE = the KB module when the project has a KB, else the folder already used for that screen, else a short name of the screen that you choose and tell QC. The extension and the root folder are the framework's.
- **Look first.** Search the feature folder for a test of the same screen or step. It covers the case → add the tag and the missing check to it; do not write a copy.
- **Tags.** Every test carries its ticket key; the EPIC key when the intent has `epic:` or `parent:`; `@regression` when the case's type says `regression`. The smoke test has `@smoke` and no ticket. A journey also carries the keys of the stories it crosses. The feature tests are the regression set of an EPIC, so few journeys are needed.
- **Whole keys.** Running `@PROJ-12` must not run `@PROJ-123`: use the pattern of the "Test by tag" command below, not the bare tag.

## Branches

Tests of a ticket live on `qc/ID` until it is merged into the QC repo's main branch, so where the repo stands decides which tests exist. At the start of every `--run` (use `git -C REPO`; the kit's own scripts run from the project folder, or `worklog_codex.py stop` does not find its log):

1. `git -C REPO status --short`: uncommitted work → say what it is and ask; never stash or drop it. `git fetch` when there is a remote. MAIN below = `origin/<main branch>` when there is a remote (the local one may be old), else the local main branch.
2. `qc/ID` exists, here or on the remote, and is not merged → switch to it, then bring it up to date, or its green means little:
   - first its own remote branch, when `origin/qc/ID` exists (`git merge --ff-only origin/qc/ID`): another QC may have pushed tests. The two have diverged → say so and ask;
   - then, only when `--run` may write tests (`automate: on` and no `--no-automate`), merge MAIN into it (a conflict → `git merge --abort`, say so, stop as `blocked`). Automation off → make no commit: run it as it stands and, when it is behind main (`git rev-list --count qc/ID..MAIN`), say in the answer that the tests merged since are not in this run.

   Merged = in `git branch -a --merged MAIN`, or, after a squash merge, its test files are on the main branch. Else the tests are on the main branch (or there are none): stand on the up-to-date main branch, and cut `qc/ID` from it only when there is something to write.
3. `git -C REPO branch -a --no-merged MAIN --list '*qc/*'`: another open `qc/` branch has tests of the same screen → use the same folder, another file, and name that branch to QC; do not build on it.
4. **An EPIC** needs the tests of all its stories: run it on `qc/KEY` when it exists (with the main branch merged in, step 2; automation off → two runs: the stories on the main branch, the journeys on `qc/KEY`), else on the main branch. A story whose `qc/` branch is not merged → its tests are not in this run: say which, and that it has to be merged first.

After the commit, switch back to the main branch.

## Writing one test

1. Open the page on the QC environment and take the names, labels and messages from what is there, not from memory.
2. Find elements by role, label or test id; no CSS path, no fixed sleep (wait for a visible result).
3. The expected result comes from the case, not from what the page shows today. They differ → see "A test is red".
4. Each test makes its own data and does not need another test to run first. Synthetic data only; never production.
5. Prove it can fail: change the expected value, see it fail there, put it back. Several new tests may be proven in one run.

## A test is red

New or old, do the same steps by hand in the browser tool before you record anything:

| By hand | Then |
|---|---|
| the product is wrong too | record `fail`, note what you saw; suggest `--bug` |
| the product is right | the test is wrong: fix the test on `qc/ID` and run it again; never a `fail` of the product. Automation off → do not touch it: record the result seen by hand and say the test needs a fix |
| cannot tell (environment down, no login) | record `not run` with the reason |

Never weaken an expected result to make a test pass.

## Login and secrets

The test account is read from environment variables (`QC_USER`, `QC_PASSWORD`, or the names the repo already uses). QC puts the values in `.env` (ignored by git) or in the CI secret store. The framework has to load `.env`: Playwright does not do it by itself (Setup, step 4). The kit names the variables and checks they are set; it never asks for, reads out or writes a value. A login that needs a captcha or a one-time code → those cases are `manual: REASON`.

## Setup (`--setup`)

1. `python3 "../../scripts/kit-config.py" qc`. `automate: on` → use that repo. Otherwise by the reason:
   - `off` → say it is turned off for the project and where (`qc-automate`), stop.
   - `no-qc-repo` → ask one question: "Which repo holds the test code?" A path or git URL; this repo itself, when it holds only test code (`qc-repo: .`); or none yet → propose `../PROJECT-qc`, created locally in step 4 (`git init -b main`).
   - `not-cloned` → print `git clone URL PATH`, wait.
   - `unreadable` → `$gdv-ai-kit:ship-doctor`, stop (`blocked`).
   - `is-hub` → the hub cannot hold test code (no review there): ask for another repo.
2. **Framework.** Look in the QC repo (`package.json`, `playwright.config.*`, `cypress.config.*`, `wdio.conf.*`, `pytest.ini`, `pubspec.yaml`, `pom.xml`...). Found → keep it, and check that it can do what the cases need: a web page needs a real browser, an app a device. It cannot (HTTP or unit tests only) → say so and propose one that can beside it, in the same list; the person refuses → those cases stay `manual`, and the answer says so. None → web: propose Playwright; mobile: ask which one (say what fits: Maestro, Appium, the platform's own).
   Check that the runtime here is new enough for it (Playwright: the `engines` line of its npm page against `node -v`). Too old → use a newer version already installed (`nvm ls`) and write it in `.nvmrc`; none → tell the person what to install, stop (`blocked`).
3. **One list, one yes.** Nothing to add → no list and no question: go to step 5. Show the repo, the framework, every file to add or change, the packages and browsers to download with their source, and the `qc-url` used (none → ask). No yes → write nothing, install nothing, stop (`gate`).
4. **Write**, adding only what is missing:
   - the framework, with its own installer or package manager, with a lock file; no sample tests kept;
   - `.env` loaded in the config, before anything reads a variable (Playwright on Node 20.12 or newer: `try { process.loadEnvFile('.env') } catch {}` at the top of `playwright.config.ts`);
   - base URL from the variable `QC_URL` (or the name the repo already uses), with the team's `qc-url` as the default when it is unset or empty; a personal `qc-url` stays out of committed files;
   - `.env.example` with names and no values; `.env`, `.ai-local/`, reports and traces in `.gitignore`;
   - `CLAUDE.md` of the QC repo: `## Commands` with `Node` (or the runtime's version command), `Test`, `Test by tag` and `Report`, and an `## AI-KIT` section copied from this project's team keys with `qc-repo: .`. Its hub: this project has `hub: repo` → the same hub, with `intent-home` right from there; this project has `hub: branch` → the hub lives inside this repo and cannot be written from another one: leave out `hub:` and `intent-home:` and write the line `Run the $gdv-ai-kit:ship-* commands from PATH-OF-THIS-PROJECT` under the section. A QC repo that is the only repo (`qc-repo: .` from the start) keeps its own `hub: branch`. A repo of its own cannot see product merges: with an adapter, put `qc-signal: ticket-status:NAME` in the list of step 3; without one keep the project's value;
   - in this project's `CLAUDE.md`: `qc-repo: PATH (URL)` (no remote yet → the path alone), and the absolute path in `writable_roots` under `[sandbox_workspace_write]` of `~/.codex/config.toml` (personal; show the diff). With `hub: repo` the `qc-repo` line also goes to the hub's `CLAUDE.md` (a team key: `ledger.py commit`), so the other repos get it.
5. **Smoke test:** `tests/smoke.spec.*` opens the start page of the QC URL and checks one thing a user sees. Run it. It passes → step 6. It does not → say why (URL, network, login, browser) and stop as `failed`; the setup is not done.
6. **Hand over:** the command that ran and its result, what was added, what the person still does (create the remote and push: print `git remote add origin URL` and `git push -u origin main`, never run them; fill `.env`), and one next step: `$gdv-ai-kit:ship-test ID --run`, or `--plan` when there are no cases. Then ask for the commits: `chore: start test automation` on the main branch of a new QC repo (an existing one: on a branch `qc/setup`), and the config change of this project on a branch, by its own rules. Say plainly: until both are merged, a session on the main branch still says `no-qc-repo` and skips automation.

Playwright, `## Commands` of the QC repo (a key goes in place of KEY):

```
- Node: `nvm use` (version in `.nvmrc`)
- Test: `npx playwright test` (healthy: all passed)
- Test by tag: `npx playwright test --grep "@KEY(\s|$)"`
- Report: `npx playwright show-report`
```

Tags are part of the test's options: `test('shows the status', { tag: ['@PROJ-123', '@PROJ-100'] }, async ({ page }) => { ... })`. pytest: a marker cannot hold `-`, so write the key with `_`: `@pytest.mark.PROJ_123`, registered under `markers` in `pytest.ini`; `Test by tag` is `python -m pytest -m KEY_WITH_UNDERSCORES`, which matches the whole name. Another framework: its own tag command. Always check it with two keys where one starts with the other.

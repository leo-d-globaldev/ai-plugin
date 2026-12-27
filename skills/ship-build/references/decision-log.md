# Decision log

A short trail of what was decided while nobody was asked, so a person can check it afterwards. Adapted from pstack `show-me-your-work` (MIT, see `THIRD_PARTY.md`).

## When

- `semi-auto`: keep the log for every `/ship-build` run.
- `manual`: only when the person asks for it.

## Where

`<intent-home>/<ID>/decisions.tsv`, one per intent; a later run adds to it. It is committed with the work, in the commit that is reviewed. With a hub, commit it there (`ledger.py commit` and `push`) before the review.

## Add a row

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/decision-log.py" <intent-home>/<ID>/decisions.tsv 'PHASE' 'DECISION' 'WHY' 'EVIDENCE' 'RESULT'
```

The script writes the header and the time. Keep the single quotes: inside double quotes the shell runs backticks and `$(...)`, and the row records something else. Reword a cell that needs an apostrophe.

| Column | What goes in |
|---|---|
| `phase` | `plan`, `build`, `test`, `verify`, or the workstream |
| `decision` | what was chosen or done, one line |
| `why` | the reason in plain words |
| `evidence` | a pointer: `file:line`, commit, command and its result, screenshot path. Never a paragraph, and never only a path under `.ai-local/`: git ignores it, so another person cannot open it (a verifier round is in `verify.md`) |
| `result` | `tests green`, `reverted`, `open`, `not checked`, ... |

Log decision points and checkpoints, not every action: a choice between two ways, something left out, a departure from the plan, an attempt abandoned, a claim nothing proves yet (`evidence`: `none`, `result`: `unproven`). Skip the trivial.

## Rules

- Append only. A wrong or outdated row gets a new row that says it replaces it; never edit or delete one.
- No secrets, tokens, personal data or customer data in any cell, in every data class.
- A row says only what happened. Before the hand-over, check that each row matches the change and each pointer resolves, and add the choices you missed.
- The verifier never gets this log: it is the author's reasoning.

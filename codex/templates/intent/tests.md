---
id: <ID>
qc: <name>
---

<!-- No approved field: QC owns this file; the runs below are the record. -->

# Tests: <title>

<!-- Written by $gdv-ai-kit:ship-test --plan from the Acceptance of spec.md (or intent.md / the ticket). QC owns it. Type is `e2e` (automated), `e2e, regression` (runs on every release) or `manual: REASON` (why a machine cannot check it). An e2e case says `to write` until $gdv-ai-kit:ship-test --run writes its test, then names it as QC-REPO:PATH; keep the steps in the cell when nobody will automate it. -->

## Cases

| # | Acceptance | Type | Steps / test file | Data | Expected |
|---|---|---|---|---|---|
| T1 | A1 | e2e | to write: 1. <...> 2. <...> | <...> | <...> |
| T2 | A2 | manual: <reason> | 1. <...> 2. <...> | <...> | <...> |

## Runs

<!-- One block per run, newest first. $gdv-ai-kit:ship-test --run adds it. Note: automated or by hand, and what was seen. -->
### Run <YYYY-MM-DD HH:MM> on <commit sha | environment> · tests: <QC-repo branch, or by hand>

| Case | Result | Note |
|---|---|---|
| T1 | pass / fail / not run | <...> |

Bugs raised: <ID, ID>

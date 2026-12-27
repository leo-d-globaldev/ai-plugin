# Debugging

Read this when you fix a bug, or when the same check has failed twice.

## 1. A command that goes red

Before any theory, have **one command** that you have run and seen fail on the reported symptom: a failing test, a `curl` against the dev server, a CLI run on a fixture, a headless browser script, a replayed payload, a `git bisect run` script, an old-versus-new diff.

It must drive the real code path, assert the exact symptom (not "it did not crash"), give the same answer every run and take seconds. Flaky bug → raise the failure rate first (loop it, fix the time and the seed, add load). Reading code to build a theory before this command exists is the mistake to avoid.

No way to build it → stop, say what you tried, and ask for access to where it happens, a captured artifact (HAR, log, dump) or the right to add temporary logging. Data class B: synthetic data only, so ask for a captured artifact only with customer data removed, and build fixtures from made-up values. Write `<REDACTED>` for any secret in what you show.

## 2. Shrink it

Remove inputs, callers, config and steps one at a time and run again, until every part left is needed for the failure. The small case becomes the regression test.

## 3. Rank hypotheses

Write 3 to 5 before testing any. Each predicts something: "if X is the cause, changing Y makes it go away". No prediction → drop it. Show the list to the developer, who may know which one; nobody there → go on.

## 4. Probe

One variable at a time, each probe tied to a prediction. A debugger first, then logs at the boundary that separates two hypotheses; never "log everything". Give temporary logs one tag (`[DEBUG-4f2a]`) so one `grep` removes them all. Slowness → measure a baseline first, then bisect.

## 5. Fix

Regression test first, at a place that reaches the real bug pattern (`testing.md` in this folder). No such place → say so: that is a finding about the design. See it fail, fix at the source and not where the symptom shows, see it pass, then run the command of step 1 on the original, unshrunk case.

**Two fixes failed on the same assumption** → stop fixing. Write the assumption as one sentence and test it directly: find something that would look different if it were false. Three failed fixes → raise the design with the developer.

## 6. Clean up

Temporary logs and throwaway scripts removed; the cause that proved right named in the commit message.

---
Adapted from `diagnosing-bugs` in mattpocock/skills (MIT) and ideas from pstack; see `THIRD_PARTY.md` at the plugin root.

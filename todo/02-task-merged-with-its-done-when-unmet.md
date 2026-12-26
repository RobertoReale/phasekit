# 02 - A task was merged as done although its "Done when" was not met

Seen with phasekit 2.3.0, 2026-12-24, in `phasekit auto` with `review: true` (reviewer model
sonnet). Status: **to verify** (partly a plan-writing problem; see below).

## What happened

The task was "independent review until it passes". Its plan entry said, in **Change**: run up to
three review rounds, fixing between them, "stop at the first PASS, or after 3 rounds, reporting
what is left"; and in **Done when**: "the last review of each course is PASS with no blocker or
major open".

The agent ran the three rounds; every round ended FAIL (four majors still open), and it committed
with a message saying so ("Neither course passed: four majors stay open after the last round").
phasekit's verify passed, the independent review returned `VERDICT: PASS`, the gates were green,
and the task was merged and ticked. The next targets ran on top of it. Nobody was told that the
task's own completion condition was false; the owner found out by reading the logs.

## Why

- The plan contradicted itself (Change allowed stopping without a PASS; Done when required one).
  The agent followed Change.
- The reviewer prompt asks for "a requirement of the task that is not met, or only appears to
  be", but nothing makes it check the **Done when** clauses one by one, and the commit message
  admitting the failure did not lead it to FAIL.
- Nothing in phasekit compares an agent's own "not done" statement with the tick it made.

## Reproduce

A plan whose task has a Done when the agent can visibly not meet (for example "file X contains
PASS") and a Change that allows giving up after N tries; a canned agent that writes "FAIL" in X,
ticks the ledger and commits with "X still FAIL"; the review step with a reviewer that passes
anything it is not explicitly told to check. Today the task merges.

## Possible fix

- Reviewer prompt: list the task's **Done when** and require a line per clause, met / not met
  with evidence; any "not met" is FAIL.
- `phasekit lint`: warn when a task's Change has a give-up clause ("after N rounds", "stop and
  report") and its Done when has no matching "or" branch, so the plan says what happens on
  failure (merge with a recorded failure, or stop and ask the owner).
- Optionally, when the commit message or the agent's final report says the condition was not
  reached ("did not pass", "still open", "not met"), stop with a question to the owner instead
  of merging.

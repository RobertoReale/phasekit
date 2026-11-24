# PROMPTS.md — one phase, one block

`phasekit run <phase>` finds the `## Phase <phase>` heading below and sends the fenced
block under it verbatim. Nothing else in this file reaches the agent, so the block has to
stand on its own.

**Every block opens with a verification of the one before it.** That is deliberate: an
unattended run can end early, leave a task half-committed, or tick a box it did not earn.
The check is cheap — a grep or two and the plan lint — and it is the only thing standing
between "phase 2 built on phase 1" and "phase 2 built on what phase 1 was supposed to have
done". It does not run the gates: phasekit ran every one of them before it merged the
phase before, and the agent runs them once more, in full, just before its own commit.

When a check fails the instruction is always the same: **stop and report, do not repair
silently and do not continue.** A failed check means the ledger and reality disagree, and
that is a fact worth seeing rather than a mess worth hiding.

---

## Phase 0 — <name>

Nothing precedes this one, so the check is a baseline reading rather than a verification.

```
Read AGENT-RULES.md and PLAN.md.

CHECK FIRST: run the gates from PLAN.md section 1.1 and report the exact result of
each — how many tests pass and fail, the error count, whether the build succeeds.
This is the starting baseline; record it in your final report so later phases have
something to compare against. If something is broken in a way PLAN.md does not
describe, tell me before touching anything.

THEN: execute PHASE 0 in order. Follow the rules of engagement in section 1.2. For
each task: make the change, running only the tests it touches while you work; run the
full gates exactly once, just before its commit (red: fix it, rerun only the failing
part until it passes, then the full gates once more); update any documentation the
change invalidates, commit separately with a Conventional Commit message, and tick the
task in the ledger (section 8).

If a task turns out to be wrong or impossible, stop and report instead of
improvising. Do not start Phase 1.
```

---

## Phase 1 — <name>

```
Read AGENT-RULES.md and PLAN.md.

CHECK FIRST — verify Phase 0 actually landed, do not trust the ledger:
  1. <a concrete, greppable consequence of task 0.1>
  2. <a concrete, greppable consequence of task 0.2>
  3. Every Phase 0 box in the ledger is ticked AND has a commit behind it in git log.
Report each as pass or fail. If any fails, STOP and tell me — do not fix it silently
and do not continue into Phase 1. Do NOT run the full gates for this check: Phase 0
was merged only after phasekit ran every one of them. Run only the plan lint, if the
gates include one (it takes seconds).

THEN: execute PHASE 1 in order. Same rules as always: one commit per task, gates
green before it, docs updated in the same commit, ledger ticked. Stop at the end of
the phase.

TIME MATTERS: the full gates are the slowest thing you run, and phasekit runs all of
them again before it merges. So while you work, run only the tests your change
touches. Run the full gates exactly ONCE per task, just before its commit. Green:
commit, and do not run them again to make sure. Red: fix it, rerun only the failing
part until it passes, then the full gates once more.

Keep your working memory in .phasekit/notes/phase-1.md (git-ignored) and current:
after a compaction or a resume, phasekit shows you that file. Trust it, do not re-read
what you already studied, and write code early.
```

---

## resume

Use when you do not remember where a run stopped. `phasekit continue <phase>` resumes the
pinned conversation instead; this one starts fresh and works out the truth from the repo.

```
Read AGENT-RULES.md and PLAN.md. Look at the progress ledger, run the gates, and check
whether the last ticked task is actually reflected in the code — a ticked box with no
matching commit means a session ended early, and uncommitted edits in `git status` mean
one ended mid-task. Then tell me which task is genuinely next and what it involves.
Change nothing.
```

---

## task — any single task

Used automatically by `phasekit run <task>` whenever the target has a dot in it —
`phasekit run 4.2` sends this block with `{{TASK}}` replaced by `4.2`. One generic block
instead of one per task, which would be twenty near-identical copies waiting to drift.

`{{SECTION}}` is replaced with that target's own section of the plan. Use it, and do not
ask the agent to read the plan: a real plan reaches a hundred kilobytes, and what a
session reads it does not read once — it carries it in the context of every request it
makes afterwards.

The check names a target's predecessor by `autoSequence`, not by ledger order. A target can
be added to the sequence while it runs (a fix for something a person found by hand, say), and
it belongs where it runs, not where its ledger row was appended. Checked by ledger order, the
first target after the insertion would find an unticked row above it and stop.

```
Read AGENT-RULES.md.

The task itself is quoted at the end of this prompt. Do not read all of PLAN.md:
grep it for the one line you need (the ledger row, a neighbouring task) instead.

CHECK FIRST: the working tree is clean, and the target immediately before {{TASK}}
in the autoSequence of phasekit.json (or, if it is not there, in the ledger) is both
ticked and backed by a commit in git log. Report each; if any fails, STOP and tell me.
Do NOT run the full gates for this check: the previous target was merged only after
phasekit ran every one of them. Run only the plan lint, if the gates include one (it
takes seconds). If you later find something red that your change cannot explain, fix
it in this task's commit and say so in the report.

THEN: execute task {{TASK}} and nothing else. Respect every constraint listed under
it — those are the invariants the task is most likely to break.

NEVER end your turn waiting on something. This runs unattended: there is no next
turn. No notification will reach you, no monitor will fire, nothing will wake you
up — ending the turn ends the process, and takes every background task you started
down with it. So run the gates and the test suites in the FOREGROUND and let the
call block, however long it takes; a suite that returns in fifteen minutes is one
tool call, and it is the cheapest part of the task. If you do start something in
the background, poll it to completion inside the same turn — polling means calling
again until it answers, not waiting to be told. A task whose last words are "I'll
report the result when the run completes" is a task that ends with its work
uncommitted on a branch with no commits on it.

TIME MATTERS: the full gates are the slowest thing you run, and phasekit runs all of
them again before it merges. So while you work, run only the tests your change
touches. Run the full gates exactly ONCE, just before the commit. Green: commit, and
do not run them again to make sure. Red: fix it, rerun only the failing part until it
passes, then the full gates once more.

One commit. Gates green before it. Documentation updated in the same commit. Tick
the ledger. Then stop.

Keep the context small as you work: read the part of a file you need rather than
the whole file, pipe long command output through `tail`, and never read a lock file.

CONTEXT: your conversation is compacted when it grows large, and a compaction keeps
large files only as a path. So keep your working memory on disk, in
.phasekit/notes/phase-{{TASK}}.md (git-ignored): the goal, the files and functions you
must change (path:line and signature), what is done, what is next. Create it after
your first reads and keep it current every few reads. After a compaction or a resume,
phasekit shows you that file: trust it and do not re-read what you already studied.
Read big sources through a subagent that returns only the facts you need, and write
code early, one piece at a time, each with its own tests.

--- the task, quoted from PLAN.md ---

{{SECTION}}
```

---

## audit

```
Read AGENT-RULES.md and PLAN.md, then check the documentation against the code. Report
what is stale, what is untrue, and any invariant with no test covering it. Cross-check
the ledger against the git log: every ticked task should have a commit behind it.
Change nothing.
```

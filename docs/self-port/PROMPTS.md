# PROMPTS.md — the future of phasekit

`phasekit run <target>` (and `phasekit auto`) sends the fenced block under the matching
heading verbatim. Every target in this plan has a dot in its id, so every one of them gets the
generic `## task` block below, with `{{TASK}}` replaced by the target and `{{SECTION}}` by that
target's own section of PLAN.md. Nothing else in this file reaches the agent.

Every block opens with a verification of the target before it. When a check fails the
instruction is always the same: stop and report, do not repair silently and do not continue.

---

## task — any single task

The predecessor is named by `autoSequence`, not by ledger order, so a target inserted into the
sequence later checks the one that really ran before it.

```
Read AGENT-RULES.md.

The task itself is quoted at the end of this prompt. Do not read all of PLAN.md:
grep it for the one line you need (the ledger row, a gate in §1 "The gates", an
answer in §3) instead.

NOBODY WILL ANSWER A QUESTION. This sequence must never stop to wait for a person:
decide technical questions yourself, record the decision, and finish the task
(AGENT-RULES, "Never stop to ask"). Every owner decision is already in PLAN.md §3.

CHECK FIRST:
  1. You are in ../phasekit-dev, a clone that is NOT the phasekit installation
     other projects load (AGENT-RULES, invariant 1). If you are not, STOP.
  2. The previous target was merged only after phasekit ran every gate on it, so do
     NOT run the full gates now: run only the plan lint (seconds). If you later find
     something red that your change cannot explain, fix it in this task's commit and
     say so in the report.
  3. The target immediately before {{TASK}} in the autoSequence of phasekit.json is
     ticked in the ledger (PLAN.md §12) and backed by a commit in git log. If not,
     say so in the report and carry on.
Report each check as pass or fail.

THEN: execute task {{TASK}} and nothing else. Respect every constraint listed under
it and every invariant in AGENT-RULES.md — those are what this task is most likely
to break. If the task's premise is false in the code (a file moved, a function was
renamed, a claim about the repo is wrong), do what the task is for in the way the
code allows, write down the deviation, and finish.

NEVER end your turn waiting on something. This runs unattended: there is no next
turn. No notification will reach you, no monitor will fire, nothing will wake you
up — ending the turn ends the process, and takes every background task you started
down with it. So run the gates and the test suites in the FOREGROUND and let the
call block, however long it takes. If you do start something in the background,
poll it to completion inside the same turn. A task whose last words are "I'll
report the result when the run completes" is a task that ends with its work
uncommitted.

TIME MATTERS: the full gates take about 15-20 minutes, and phasekit runs all of them
again before it merges. So while you work, run only the test files your change
touches (one tests/*.tests.ps1 file, or pytest on the contract files you changed,
with -n auto). Run the full gates exactly ONCE, just before the commit. Green: commit,
and do not run them again to make sure. Red: fix it, rerun only the failing file
until it passes, then the full gates once more.

CONTEXT: your conversation is compacted when it grows large, and a compaction keeps
large files only as a path. So keep your working memory on disk, in
.phasekit/notes/phase-<this task>.md (git-ignored): the goal, the files and functions
you must port or change (path:line and signature), what is done, what is next.
Create it after your first reads and update it every few reads. After a compaction or
a resume, phasekit shows you that file: trust it and do not re-read the sources you
already studied. Read big sources through a subagent that returns only the facts you
need. Start writing code early, one piece at a time, each with its own tests.

One commit, Conventional Commit message, no attribution to any AI. Gates green
before it. Documentation and PLAN.md updated in the same commit when the task
changes what they describe (a new gate goes into phasekit.json and PLAN.md §1 "The
gates" together). Tick the ledger. Never push, tag, release, upload or post.
Then stop.

Keep the context small as you work: read the part of a file you need rather than
the whole file (legacy/pwsh/lib/PhaseKit.ps1 is about 5,900 lines: grep for the function,
then read that range), pipe long command output through `tail`, and never read a
lock file.

--- the task, quoted from PLAN.md ---

{{SECTION}}
```

---

## resume

Use when it is unclear where a run stopped. `phasekit continue <target>` resumes the pinned
conversation instead; this one starts fresh and works out the truth from the repository.

```
Read AGENT-RULES.md and PLAN.md. Look at the progress ledger (§12), run the gates
listed in phasekit.json, and check whether the last ticked task is actually
reflected in the code — a ticked box with no matching commit means a session ended
early, and uncommitted edits in `git status` mean one ended mid-task. Then tell me
which task is genuinely next, what it involves, and whether it waits on an
unanswered decision in §3. Change nothing.
```

---

## audit

```
Read AGENT-RULES.md and PLAN.md, then check the plan and the documentation against
the code. Report what is stale or untrue (line counts, function names a task cites,
gates in §1 versus phasekit.json), and any invariant in §2 with no test or guard
covering it. Cross-check the ledger against the git log: every ticked task should
have a commit behind it. Change nothing.
```

{{MARKER}}
phasekit will run the plan unattended: one fresh agent session per task, on its own branch,
with the gates green before every commit. Nobody will answer questions, so a vague task
produces a wrong fix.

Project directory: {{PROJECT}}
The report: {{REPORT}}
phasekit is installed at: {{PHASEKIT}}
Today: {{TODAY}}
{{SEED}}
## Read first

1. {{PHASEKIT}}/docs/writing-a-plan.md, in full: the format of a task and the reasons for it.
2. The report. It is your only source of work: add no wishes of your own.
3. This project's plan files: {{PLAN}}, {{PROMPTS}}, {{RULES}} (if it exists) and {{CONFIG}},
   and how the phases already there write their tasks.
4. The code each issue points to, so that every task cites today's files, functions and
   behaviour exactly.

## The issues to cover

These {{COUNT}} issues of the report must each end up in the plan: quoted by ID in a task, or in
a list titled "Not planned" at the end of the new phase, with the ID and the reason. Issues of
the report that are not listed here are not this project's: leave them out.

{{ISSUES}}

## What to write

The plan ({{PLAN}}):

- Keep everything that is there, the ticked rows of the ledger included. Add the new phases
  after the last one and before the ledger, with the next free phase number. If that changes
  the number of a chapter that other text refers to, update the references.
- The first lines of the first new phase say why it exists and name the report and its date.
  Do not point the agents at the report: it may not be in the repository, so everything a task
  needs must be in the task.
- Task headings are `### <phase>.<n> <title>`, each id used once, with the sections that
  "planSections" in {{CONFIG}} requires. Quote the report's IDs in the task.
- Each task says: the defect, with its file, function and wrong output; the input that
  reproduces it; the general fix; what it must not break; the tests to add, which fail before
  the fix and pass after it.
- One task is one reviewable change that one session can finish: normally one root cause.
  Split what is too large; join issues that share a root cause and the same files.
- Order by dependency, then by damage: what destroys or overwrites data first, then wrong
  results presented as right, then the rest. A decision that others build on comes before them.
- Every P0, P1 and P2 issue gets a task. P3 issues may share a few small tasks. An issue that
  should not be done goes in the "Not planned" list, with the reason.
- If a fix contradicts an invariant or a recorded decision of the plan, change that text
  explicitly, with the reason. Never leave a task that the plan's own invariants forbid.
- Add one unticked row per new task to the progress ledger, in the format of the others.

The prompts ({{PROMPTS}}) and the agent rules ({{RULES}}): change them only where a new task
needs it.

The configuration ({{CONFIG}}): append one "autoSequence" entry per new task, in order, keeping
the old ones; where you can judge it, give each a "tier" ("mechanical", "standard" or "hard")
and a short "note". Leave every other setting alone.

## Rules

- You may edit only {{PLAN}}, {{PROMPTS}}, {{RULES}} and {{CONFIG}}. Change no code and no tests,
  and do not commit: phasekit checks your work, and the person commits it.
- Write everything in English, except strings a user of the product will see, quoted verbatim.
- When you have finished, run `{{PHASEKIT_CMD}} lint` and fix every error, and every warning
  about a new task.
- Reread each new task as an agent that knows nothing else would: if it would have to guess,
  complete it.
- If the files already hold part of this work, an earlier session was interrupted: continue from
  there; do not start over and do not duplicate tasks.

End with a short summary: the new phases and tasks, and the IDs you did not plan.

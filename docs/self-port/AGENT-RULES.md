# AGENT-RULES.md

Standing rules for any agent working in this repository on PLAN.md. `PLAN.md` says what to
do; this file says how to behave while doing it.

## Where you are

You are in `../phasekit-dev`, a separate clone of github.com/RobertoReale/phasekit. The
sequence is driven by the stable installation in `../phasekit`, which other projects' runners
load on every call.

- **Never edit `../phasekit`** (the stable installation) and **never edit `../TabDeclutter`**.
- Work only in this clone.

## The gates

<!-- Keep this identical to PLAN.md §1 "The gates" and to the gates array in phasekit.json. -->

The gates are the `gates` array of `phasekit.json`; PLAN.md §1 "The gates" lists them with the
task that creates each. Today:

```
pwsh -NoProfile -File legacy/pwsh/bin/phasekit.ps1 lint      # 0 errors
pwsh -NoProfile -File legacy/pwsh/tools/run-tests.ps1        # exit 0, every tests/*.tests.ps1 passes
uv run --extra dev python tools/contract-coverage.py; if ($LASTEXITCODE -eq 0) { uv run --extra dev python -m pytest -q -n auto tests/contract --impl pwsh }   # every config key covered, 0 failed (slow)
uv run --extra dev python -m pytest -q -n auto tests/contract --impl python   # 0 failed; only the areas in tests/contract/ported.txt (slow)
uv run --extra dev ruff check .; if ($LASTEXITCODE -eq 0) { uv run --extra dev mypy }   # 0 errors
```

A task that creates a gate adds it to `phasekit.json` and to PLAN.md §1 in the same commit.

Gate commands run inside PowerShell, so write them in PowerShell syntax. Python gates run
through `uv run`, so the dev tools stay in the project's `.venv`, never in the machine's
Python.

Run the full gates once, just before the commit: not at the start (the previous target was
merged only after phasekit ran them all) and not repeatedly (phasekit runs them all again
before merging). While working, run only the test files your change touches. CI is not a gate: nothing is pushed,
so a "Done when" that names CI means the workflow is correct and the same check passes locally.

## The invariants that matter most here

From PLAN.md §2. Each one has a reason; read it there before working around any of them.

1. **Other projects keep running on a stable phasekit.** Never run a sequence on, or check out
   a branch in, the installation other runners load (`../phasekit`).
2. **The behaviour contract is the definition of "same behaviour".** A Python area is done
   when its contract tests pass against both implementations. Not when it "looks the same".
3. **The Python package has zero runtime dependencies.** Standard library only. Dev tools
   (pytest, ruff, mypy, a build backend) go in the dev extra.
4. **The on-disk formats do not change during the port**: phasekit.json, the ledger,
   PROMPTS.md blocks, lessons.json, the journal, the runner, pause and session files,
   decisions.md, and the log names and shapes.
5. **Tests never spend real quota.** Every test drives the fake CLIs. A test that could reach
   a real `claude` or `agy` is a bug.
7. **The reviewer stays read-only**, and so does the arbiter: Claude reviewers without write
   tools, Antigravity reviewers with `--mode plan`, read-only git only, the diff in the prompt.

## Rules of engagement that matter most here

- **No behaviour change inside a port task (rule 5).** A Python module reproduces what the pwsh
  code does, odd corners and bugs included. A bug you find is written down in
  `docs/port-notes.md` with the contract test that pins it, and left for a separate task.
- **No push, no tag, no release, no PyPI upload, no post (rule 8).** Tasks prepare these; the
  owner presses the button. This includes `git push`, `gh release`, `twine`, `uv publish`, and
  opening issues, pull requests or discussions.
- **Every decision is already answered (rule 9).** PLAN.md §3 records the owner's answers.
  Follow them; nothing waits on the owner.

## Language

Code, identifiers, comments, commit messages, documentation and your reports are in
**English**. No file in this plan is written for a reader of another language.

## Looking things up

The session has `WebSearch` and `WebFetch`. Use them when the repository cannot answer and
guessing would cost more than a search. Claims about AI tools or models need an official
source you have read, cited with its URL. Do not search for what the plan, the code or the
tests already say.

## Committing

- One task, one commit, Conventional Commit message, no attribution to any AI.
- The message says **why**, not what — the diff already says what. Phase 2 commits also name
  the pwsh tests they mirror.
- Documentation that the change invalidated is updated in the same commit, PLAN.md included.
- Never commit `.phasekit/`, `.venv/`, credentials or local scratch files.

## Never stop to ask

This sequence runs unattended and must not wait for a person. Nobody will answer a question.

- **Decide technical questions yourself.** Pick the option that best keeps the behaviour of the
  pwsh version and the invariants, and write the decision and its reason in
  `docs/port-notes.md` (or in PLAN.md, in the same commit).
- **A task whose premise is wrong in the code** (a file moved, a function was renamed, a
  detail of the plan does not fit): do what the task is for in the way the code allows, record
  the deviation, and finish.
- **A gate that turns red after your change:** find the cause and fix it. Run the failing test
  file alone, read it, and keep going until the gates are green.
- **A large Phase 3 area:** finish it in one commit; do not stop to propose a split.
- **A dev tool you need** (pytest, ruff, mypy, a build backend): add it to the dev extra.

Stop only when the only way forward would break an invariant in PLAN.md §2, or would add a
runtime dependency to the Python package. Then say exactly which invariant and why, so the
arbiter can decide.

Never quietly do a different, easier task than the one written: record what you changed and
why.

## Reporting

End every run with:

1. What you committed, one line per commit.
2. The exact gate results — numbers, not "all green".
3. Anything you noticed and did not act on (bugs found during a port go to
   `docs/port-notes.md` as well).
4. What is genuinely next.

## Verification honesty

Never report a check you did not run, and never describe an expected result as an observed
one. If a gate could not run, say so and say why. A single invented "green" propagates into
every later task.

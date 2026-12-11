# PLAN.md — the future of phasekit

Written 2026-11-15, while TabDeclutter (47 tasks) was being built by phasekit 38 tasks in.
Audited against the code and made runnable on 2026-11-17 (see "Audit corrections" at the end
of §1). Owner: Roberto (RobertoReale). Repository: github.com/RobertoReale/phasekit,
Apache 2.0.

This is a roadmap written in phasekit's own plan format, so that phasekit can execute most of it
on itself. `PROMPTS.md`, `AGENT-RULES.md` and `phasekit.json` next to this file are the files
phasekit runs.

## 0. Why this plan exists

phasekit works. It built a browser extension, unattended, over two weeks of usage limits, with
one reviewed commit per task, a dashboard, a forecast, and lessons carried from one agent to the
next. It is tested on Windows, Linux and macOS in CI.

This plan rebuilds it in Python, with the same behaviour, so it runs anywhere Python runs
without PowerShell. The product already exists: the work is a faithful port, checked by a
behaviour contract, not new features.

**Scope (2026-11-18).** phasekit is used for personal and educational purposes, not
commercially, and nothing is launched. Everything that only served a public launch (a terms
note in the docs, a safety page, a README rewrite, a demo, case studies, a smoke script, a
self-port example, the launch kit, the backlog) was removed from this plan. `docs/terms.md`,
written by 1.1 before the change, stays as it is.

The order of the phases:

- **Phase 0** made the ground safe to build on (done).
- **Phase 1** collected the providers' terms (done).
- **Phases 2 to 4** are the Python port, done by phasekit on itself, with a behaviour contract
  as the definition of done.

**The sequence must never stop to wait for a person.** Every decision is answered in §3. An
agent that meets a technical question decides it itself, records the decision, and carries on
(rules 6 and 9).

## 1. How this plan is executed

The subsections of this chapter are deliberately unnumbered: phasekit reads every
`### <n>.<m>` heading as a task, and `### 1.1` here would shadow task 1.1.

### Where it runs: never in the copy other projects use

`../phasekit` is the installation TabDeclutter's runner (and any other project) loads on every
call. phasekit checks out a task branch in the project it runs on. If that project were
`../phasekit` itself, every other runner on the machine would load half-written code from that
branch.

So this plan runs in a **separate clone**, `../phasekit-dev`. Its sequence is driven by the
stable installation:

    pwsh -NoProfile -File ../phasekit/bin/phasekit.ps1 auto   # run from ../phasekit-dev

`../phasekit` only moves forward when the owner pulls a finished, merged main into it.

### The gates

Every commit must leave all of these green. They are run from the root of `../phasekit-dev`.
phasekit runs each gate command inside PowerShell (`Invoke-Expression`), so the commands are
written in PowerShell syntax and work the same on the three operating systems.

Gates that do not exist yet are created by the task named in brackets. Until then, a gate is
listed in `phasekit.json` only once its task has landed: the task that creates a gate also adds
it to `phasekit.json`, and to this table's "From" column, in the same commit.

| Gate | Command | Green means | From |
|---|---|---|---|
| plan lint | `pwsh -NoProfile -File legacy/pwsh/bin/phasekit.ps1 lint` | 0 errors | now |
| pwsh suite | `pwsh -NoProfile -File legacy/pwsh/tools/gate-select.ps1 -Gate pwsh-suite` (runs `legacy/pwsh/tools/run-tests.ps1`), with `"paths"`: `bin/`, `lib/`, `tools/`, `tests/` but `tests/contract/`, `phasekit.json` (1.17) | exit 0, every `tests/*.tests.ps1` passes | now |
| contract (pwsh) | `pwsh -NoProfile -File legacy/pwsh/tools/gate-select.ps1 -Gate contract-pwsh` (runs `tools/contract-coverage.py`, then the contract with `--impl pwsh`) | every config key covered, 0 failed | now |
| contract (python) | `uv run --extra dev python -m pytest -q -n auto tests/contract --impl python` (runs only the areas listed in `tests/contract/ported.txt`) | 0 failed | now |
| python static | `uv run --extra dev ruff check .; if ($LASTEXITCODE -eq 0) { uv run --extra dev mypy }` | 0 errors | now |

The two pwsh gates go through `legacy/pwsh/tools/gate-select.ps1` (added 2026-11-21). On a task branch it
compares the tree with the point where the branch left main. It skips the pwsh suite when
nothing the pwsh implementation or its tests use has changed. It runs the contract with
`--impl pwsh` only on the contract test files that changed, unless the implementation, the
fakes or the shared contract files changed, which runs the whole contract. Measured on tasks
3.2–3.10: about 12 of the 14 minutes of every gate run were spent re-testing pwsh code that
port tasks never touch. On main, or with `PHASEKIT_FULL_GATES=1`, every gate runs in full, and
4.7 and CI always run everything.

Since 1.17 phasekit itself skips a gate whose `"paths"` the branch did not touch, and the pwsh
suite's rule moved there: phasekit prints `SKIP  pwsh suite (nothing changed under its paths)`
and never starts the script. `legacy/pwsh/tools/gate-select.ps1 -Gate pwsh-suite` keeps no list of its own:
it applies the same `paths`, read from `phasekit.json`, only for a phasekit older than 1.17,
which ignores them. That is the stable installation in `../phasekit` that drives this sequence;
once it understands `paths`, the gate can run `legacy/pwsh/tools/run-tests.ps1` directly. The contract
(pwsh) gate's choice stayed in the script: running only the changed contract test files is
finer than a skip, and its skip alone in `paths` would keep its file list in two places.
`phasekit gates -All` runs every gate, but both scripts still choose for themselves; with
`PHASEKIT_FULL_GATES=1` they run in full too.

Python gates run through `uv run`, so the dev tools (pytest, ruff, mypy) live in the project's
own `.venv` (git-ignored), never in the machine's Python. `uv` is a dev tool, not a dependency
of the package (invariant 3). The implementation under test is chosen with the `--impl` pytest
option (2.2), not with an environment variable, because a variable set by one gate inside
phasekit's own process would leak into the next.

The two contract suites are marked `"slow": true` in `phasekit.json`. With `"verify": "fast"`
they would run at milestone checkpoints only (the end of each phase). With `"verify": "full"`
they run before every merge. **This plan uses `"verify": "full"`.** The port is exactly the
kind of work where a fast mode lets a regression travel three tasks before anyone sees it.

**CI is not a gate.** Nothing is pushed (rule 8), so GitHub Actions never sees these commits
until the owner pushes. Where a task's "Done when" names CI, it means: the workflow file is
written so that CI will run the check, and the same check passes locally. Linux and macOS are
verified when the owner pushes (decision D7).

### Rules of engagement

1. **One task, one commit.** Conventional Commit message, no attribution to any AI in the
   message.
2. **Gates green before every commit.**
3. **Documentation changes go in the same commit as the change that made them necessary.**
4. **No new runtime dependency, ever, in the Python package** (invariant 3). Dev-only tools
   (pytest, ruff, mypy, a build backend) are allowed and listed in `pyproject.toml` under a dev
   extra.
5. **No behaviour change inside a port task.** A Python module reproduces what the pwsh code
   does, including its odd corners. A behaviour found to be a bug is not fixed silently. It is
   written down in `docs/port-notes.md`, and a separate task fixes it in both implementations.
6. **Do not stop to ask; decide and carry on.** If a task's premise is wrong in the code (a
   file moved, a function was renamed, a detail of the plan does not fit), do what the task is
   for in the way the code allows, record the deviation and why in `docs/port-notes.md` (or in
   this plan, in the same commit), and finish the task. Technical choices are yours to make.
   Stop only when going on would break an invariant in §2, and say exactly why.
7. **Tick the ledger only after the commit exists.**
8. **No push, no tag, no release, no PyPI upload, no post** unless the owner asks for that
   specific action. The tasks prepare these. The owner presses the button.
9. **Every decision is already answered.** §3 records the owner's answers; follow them. No task
   waits on the owner.

### Session protocol

The standard phasekit protocol applies: one target per session. It starts by verifying that the
previous target actually landed, ends with a report of what was committed, and ends with a
LESSONS block when something was learned.

### Audit corrections (2026-11-17)

The plan was checked against commit `5de7034` of the repository before the first run:

- `legacy/pwsh/lib/PhaseKit.ps1` has 5,877 lines and 150 functions, `legacy/pwsh/bin/phasekit.ps1` 2,694, `tools/`
  348: about 8,900 lines, not 7,500. The README has 1,049 lines, not about 980.
- The run, merge, review, arbiter, auto, status, logs, dashboard, spend, forecast, pause,
  resume, lint, draft, lessons and account commands live in `legacy/pwsh/bin/phasekit.ps1`
  (`Invoke-*`, `Show-*`, `Watch-Logs`), not in the library. The port tasks name them.
- `switchAccounts` is a built-in setting (`Select-FreeAccount`), not an owner's script.
- The arbiter (`arbiter`, `arbiterModel`, `arbiterEffort`, `decisions.md`) and the commands
  `finish`, `check`, `merge` and `gates` were missing from the contract and the port. They are
  now in 2.3, 2.4, 3.12 and 3.13.
- `tests/README.md` does not exist yet; 2.1 creates it.
- ruff is not installed on the owner's machine; the Python gates use `uv run`.

## 2. Invariants

1. **Other projects keep running on a stable phasekit while this plan runs.** Why: §1 "Where
   it runs". A task branch checked out in the installation that live runners load would break
   them mid-task.
2. **The behaviour contract is the definition of "same behaviour".** A Python area is done when
   the contract tests of that area pass against both implementations, on three operating
   systems. Why: about 8,900 lines cannot be compared by eye. A suite that passes against the
   original is the only shared definition of a faithful port.
3. **The Python package has zero runtime dependencies (standard library only).** Why: install
   with one command (`uvx phasekit`, `pipx install phasekit`), nothing to audit, no supply-chain
   surface. This matches the pwsh version today, which needs nothing but pwsh.
4. **The on-disk formats do not change during the port.** This covers phasekit.json, the
   ledger, PROMPTS.md blocks, lessons.json, the journal, the runner, pause and session files,
   decisions.md, and the log names and shapes. Why: a project mid-sequence must be able to
   switch from one implementation to the other without losing state, and old logs must still
   feed the forecast.
5. **Tests never spend real quota.** Every test drives the fake CLIs. Nothing in this plan runs
   the real `claude` or `agy` CLIs from a test. Why: CI has no account, and a gate that costs
   money gets skipped.
6. **No paid credits by default.** Antigravity runs keep `useG1Credits: false` unless the
   project sets `agyCredits`. Why: a run left alone overnight must never turn into a bill.
7. **The reviewer stays read-only.** Claude reviewers run without write tools. Antigravity
   reviewers run with `--mode plan`, only read-only git commands are allowed, and the diff is in
   the prompt. The arbiter is read-only the same way. Why: it was measured that agy writes files
   without approvals (2026-11-15). A reviewer that can edit the work is not independent.
8. **Everything phasekit writes or ships is in English.** Text for a person who reads another
   language is the exception, and is named as such. Why: the agents read and write English, and
   one language for code, docs and commits keeps every session from translating.
9. **The pwsh version keeps working until the owner retires it.** Why: existing users and the
   owner's own projects depend on it. After the switch it becomes maintenance-only, not deleted.

Every invariant that can have a test has one. Invariant 1 has a guard instead: `phasekit auto`
refuses to run when the project directory is the phasekit installation it was loaded from
[0.3].

## 3. Decision gates: the owner's answers

These are the owner's product and policy choices, all answered. No task waits on one.

- D1 (2026-11-18): Keep `phasekit account`, `switchAccounts`, `limitFallback` and
  `agyCredits` exactly as they are, with no change to code or docs. phasekit is used for
  personal and educational purposes, not commercially; the owner takes responsibility for his
  providers' terms. The task that would have applied D1 was dropped.
- D2 (2026-11-17): Yes. Port to Python after Phase 1, Python ≥ 3.10, standard library only.
- D3 (2026-11-17): The PyPI name is `phasekit`. Trusted publishing from GitHub Actions,
  triggered only by a `v*` tag the owner pushes himself.
- D4 (2026-11-17): The pwsh version is frozen at 1.x after 2.0: fixes for real bugs only,
  for six months, then archived in a `legacy/pwsh` folder. It keeps working meanwhile.
- D5 (2026-11-18): Superseded by the scope change in §0: no self-port example.
- D6 (2026-11-17): No launch. The launch kit was removed from the plan.
- D7 (2026-11-17): No agent pushes. At the end of each phase the owner is reminded, and main
  is pushed (by him, or by Claude in an interactive session at his explicit request) so CI
  checks Linux and macOS. The sequence does not wait for CI.
  Amended 2026-11-18: the owner's priority is to find the final, corrected version on GitHub,
  with every weakness of 1.7–1.17 fixed and verified. So the sequence ends with the acceptance
  check 4.7. Only if it passes, Claude, in an interactive session (not an unattended agent),
  moves this plan's files to `docs/self-port/` (D5 as first answered), pushes main to
  github.com/RobertoReale/phasekit, waits for CI to be green on the three operating systems,
  fixes and pushes again if it is not, and updates `../phasekit` with `git pull`. No tag and no
  PyPI upload without a separate request.

## 4. Phase 0 — Safe ground

**Why this phase exists:** to make the repository safe to run phasekit on before any work
starts. That means one way to run all tests, a version number, and a guard against running on
the live installation.

### 0.1 One test runner for CI and the gates

**Problem.** The test loop exists only inline in `.github/workflows/tests.yml` (the step "Run
every test file"). A gate cannot call it, and a local run differs from CI.

**Change.** Add `legacy/pwsh/tools/run-tests.ps1`. It runs every `tests/*.tests.ps1`, sorted by name, in
its own `pwsh -NoProfile` process, prints `ok`/`FAIL` per file, prints a final summary, and exits
1 if any file failed. Under GitHub Actions (`$env:GITHUB_ACTIONS`) it keeps the `::group::` and
`::error::` annotations the inline loop prints today. Make CI call it instead of the inline loop.
Add it to `phasekit.json` as the "pwsh suite" gate, and mark it "now" in §1 "The gates".

**Blast radius.** CI workflow, a new file, phasekit.json, PLAN.md §1.

**Done when.** `pwsh -NoProfile -File legacy/pwsh/tools/run-tests.ps1` exits 0 locally and lists all 20
test files. Breaking one assertion in a scratch copy makes the script exit 1 and name the file
(checked, then reverted). The workflow calls the script on the three operating systems.

### 0.2 A version number, a changelog, `phasekit version`

**Problem.** phasekit has no version. A bug report cannot say which phasekit it ran on, and a
launch needs a "1.0".

**Change.**
- Add `$script:PhaseKitVersion = '1.0.0'` to `legacy/pwsh/lib/PhaseKit.ps1`.
- Add a `phasekit version` command that prints it, the pwsh version and the OS, and list it in
  `Show-Help`.
- Print the version on the first line of every log.
- Add `CHANGELOG.md` (Keep a Changelog format). Build its 1.0.0 entry from the git history:
  group the existing features, with no invented dates.
- Do **not** tag (rule 8).

**Blast radius.** The library header, the CLI, the log header, a new file. Tests that match the
first log line, and the readers of logs (`Read-LogUsage`, `Get-AgentLastWords`, the forecast),
must keep passing on old logs that have no version line (invariant 4).

**Done when.** `phasekit version` prints `phasekit 1.0.0 (pwsh <x>, <os>)`. A test checks the
version line in a fresh log, and another that an old log without it is still read. The suite
is green.

### 0.3 Refuse to run a sequence on the installation itself

**Problem.** Invariant 1 is only a convention.

**Change.** In `run`, `reply`, `continue`, `finish`, `merge` and `auto`: if the project's git
top-level is the directory phasekit was loaded from, stop with an English message that names
the separate-clone way (§1 "Where it runs"). `-DryRun` and the read-only commands (status,
check, dashboard, lint, steps, models, forecast, spend, logs, version) still work there.

**Blast radius.** The CLI entry checks only.

**Done when.** A test runs `auto` from a temporary copy of the phasekit checkout, using the copy's
own `legacy/pwsh/bin/phasekit.ps1`: it is refused. The same test from a separate clone proceeds. The suite
is green.

## 5. Phase 1 — The providers' terms, and fixes before the contract

**Why this phase exists:** 1.1 collected what the providers' terms say about the account and
quota features; the rest of the original phase served a public launch and was removed (§0,
Scope). 1.7 to 1.12 (added 2026-11-18) fix the weaknesses the first day of this very sequence
measured: a slow gate, Antigravity reviewers that end without a verdict, problems found hours
late, and a plan error the lint did not see. 1.13 (added 2026-11-19, run right after 2.4)
fixes a stall guard that killed the runner's own console. 1.14 (added 2026-11-21, run right
after 3.11) fixes a fallback CLI whose expired login left the runner silent for 16 hours; it
fixes both implementations, since the port of that area was already under way. 1.15 (added
2026-11-22, run right after 1.14, both implementations) catches an agent that loops on
compaction, re-reading instead of writing. 1.16 (added 2026-11-22, run right after 1.15)
resumes the conversation after a passing error mid-run instead of stopping the sequence. 1.17 (added 2026-11-23, run right after 3.16, both
implementations) makes tasks faster: gates run once per task, and a gate skips what a change
cannot affect. The others
run right after 2.1 and **before** the
behaviour contract (2.2 onward), so the contract pins the fixed behaviour and the Python port
copies the fixed version, not the broken one. Rule 5 (no behaviour change) applies to port
tasks; these are not port tasks.

### 1.1 What the providers' terms actually say

**Problem.** The README presents switching Claude accounts (`phasekit account`, and the
automatic `switchAccounts`), and continuing on another quota (`limitFallback`), as a way to keep
working instead of waiting out a usage limit. Whether that fits Anthropic's consumer terms and
usage policy, and Google's terms for Antigravity, has never been checked. On a public post it
will be the first objection.

**Change.** Write `docs/terms.md`:
- **Sources:** official pages only, each with its URL and the date read. For Anthropic: the
  consumer terms, the usage policy, and the Claude Code docs on authentication and usage limits.
  For Google: the Antigravity terms and the Google AI Pro plan terms.
- **Quotes:** the exact clauses about multiple accounts, sharing accounts, circumventing usage
  limits, and automated or unattended use.
- **Analysis:** a table with one row per phasekit feature (`phasekit account`, `switchAccounts`,
  `limitFallback`, `agyCredits`) and one column per provider, saying what the quoted text says
  about it. A row the text does not settle is marked "not addressed" or "ambiguous".
  **No legal conclusion beyond the quotes.**
- **Unread pages:** if a page cannot be fetched, say so. Do not paraphrase from memory.
- **Then stop.** Commit the page, tick the ledger, and end the report with the table and the
  question D1. Change no code.

**Blast radius.** One new doc.

**Done when.** `docs/terms.md` exists with URLs, dates, verbatim quotes and the table. The
final report asks D1.

### 1.7 Run the test files in parallel

**Problem.** The "pwsh suite" gate runs the 20+ test files one after the other. Measured on
the owner's machine: 1,239 s for a full run on 2026-11-17, and 18 minutes inside each merge of
this sequence (`auto-progress.log`: 21:39:56 to 21:58:09 for 0.1). It runs before every merge,
so about 30 merges spend about 9 hours waiting on it. Every test file already works in its own
temporary directory named with a GUID (`[IO.Path]::GetTempPath()` plus `[guid]::NewGuid()` in
every `tests/*.tests.ps1`), so the files do not share state on disk.

**Change.**
- `legacy/pwsh/tools/run-tests.ps1` runs the files concurrently with `ForEach-Object -Parallel`
  (PowerShell 7.0+, https://learn.microsoft.com/powershell/module/microsoft.powershell.core/foreach-object;
  its default `-ThrottleLimit` is 5). Each file still runs in its own `pwsh -NoProfile -File`
  process; its output is captured and printed as one block when the file finishes, so the
  output of different files never interleaves.
- A `-Jobs <n>` parameter sets the concurrency. The default is
  `[Environment]::ProcessorCount`, capped at 8. GitHub-hosted runners have 4 CPUs (3 on macOS
  arm64), per https://docs.github.com/en/actions/reference/runners/github-hosted-runners, so CI
  gets 3 or 4 by the same rule.
- Start the slowest files first: keep the last measured duration of each file in
  `.phasekit/test-times.json` (git-ignored, written by the script) and sort by it,
  longest first; with no record, sort by file size.
- Print each file's duration, and the total wall time, in the summary.
- `-Serial` keeps today's behaviour. CI keeps its `::group::`/`::error::` annotations, one group
  per file, printed when the file finishes.
- If one file still dominates the wall time (likely `resilience.tests.ps1`, 741 lines), split it
  into several files by scenario group. That moves tests, it does not change them.

**Blast radius.** `legacy/pwsh/tools/run-tests.ps1`, possibly `legacy/pwsh/tests/resilience.tests.ps1` split into
files, `.gitignore`, `tests/README.md` if it exists.

**Done when.** Three consecutive parallel runs are green. The report gives the serial and the
parallel wall time measured on this machine, and the parallel one is at most a third of the
serial one. A deliberately broken assertion in a scratch copy is still named, with exit 1, and
reverted. The number of assertions that pass is the same serially and in parallel.

### 1.8 Read-only Antigravity runs that a refused command cannot break

**Problem.** Measured on agy 1.5.11 on 2026-11-18, with the settings `ConvertTo-AgentCommand`
gives a read-only run (`--mode plan`, `permissions.allow` =
`command(regex:git (diff|log|show|status|blame)( .*)?)`):
- agy matches the rule against the **whole command line**. `git status; git log --stat -1` is
  refused, because `;` follows `status` with no space.
- `git log --oneline -1; Get-Date -Format yyyy` is **allowed and runs**: anything after
  `git log ` passes, so the read-only rule is not read-only. (Invariant 7 still holds in
  practice only because phasekit checks the tree after a review.)
- PowerShell searches (`Select-String ...`) are refused.
- A refused command ends the agy run at once with `"response":""` and a `denied_actions`
  entry, so no verdict. Four of the ten agy review and arbiter runs of this sequence ended that
  way (`review-0.1-20261117-213924.log`, `review-0.2-20261117-222721.log`,
  `review-1.1-20261118-094807.log`, `arbiter-1.2-20261118-101139.log`).

The rule syntax and the headless soft-denial are documented at
https://antigravity.google/docs/permissions?tab=cli and https://antigravity.google/docs/cli/headless/;
headless handling of `command()` rules was buggy in older builds
(https://github.com/google-antigravity/antigravity-cli/issues/548).

**Change.**
1. Replace the allow rule with one that is anchored and admits only chains of read-only git
   commands:
   `command(regex:^SEG( *(;|&&) *SEG)*$)` where SEG is
   ``git (diff|log|show|status|blame|ls-files|rev-parse|merge-base|cat-file)( [^;&|<>$()`{}\r\n]*)?``.
   Measured on agy 1.5.11: it allows `git log --oneline -1`, `git status; git log --stat -1`,
   `git status && git log --oneline -1` and `git log -1 --format="%h %s"`, and refuses
   `git log --oneline -1; Get-Date -Format yyyy` and `git log --oneline -1 | Select-Object -First 1`.
2. Tell every agy read-only run (reviewer and arbiter) the rule in its prompt: only those git
   commands, alone or chained with `;` or `&&`, no pipes; read and search files with the
   file-viewing and search tools, never with `Select-String`, `Get-Content`, `grep` or `cat`.
   Measured: with that instruction a run used `read_file` and one git command, and nothing was
   refused.
3. When an agy read-only run ends with a `denied_actions` entry and no verdict (or no
   decision, for the arbiter), resume the same conversation once (`--conversation <id>`) with:
   the command was refused, the rule, and "finish and give your verdict". Measured on agy
   1.5.11: a run refused on `Select-String` and resumed this way answered from `read_file`.
   Count the resumption in the log and the journal.
4. The fake agy learns to simulate a refusal (a new env var, for example `PK_AGY_DENY=1`: the
   first call prints a `denied_actions` result with an empty response).

**Blast radius.** `ConvertTo-AgentCommand`, the agy note in the review and arbiter prompts,
`Invoke-OneReview` and `Invoke-Arbiter` in `legacy/pwsh/bin/phasekit.ps1`, the fake agy, tests.

**Done when.** A test checks the new rule with .NET regex against the six measured commands
(same allow/refuse outcome as measured). A test with the fake agy shows a refused review is
resumed once and its verdict counts; a second refusal gives INCONCLUSIVE as today. The suite is
green.

### 1.9 Check everything a sequence needs before it starts: `phasekit doctor`

**Problem.** A model or an account that cannot work is found only when it is first used. In
this sequence the agy arbiter's failure surfaced at 1.2, thirteen hours after the start.

**Change.** Add `phasekit doctor`, and run the same checks at the start of `auto` (a new config
key `preflight`, default true). Every check is free of quota:
- every model the config names (`model`, `tiers`, `reviewModel`, `arbiterModel`, `fixRounds`,
  `limitFallback`, autoSequence entries) parses, and its CLI is found;
- Claude: `claude auth status` exits 0 for every account the run may use (each account's
  `CLAUDE_CONFIG_DIR` when `switchAccounts` is on). The command "Exits with code 0 if logged in,
  1 if not" (https://code.claude.com/docs/en/cli-reference);
- Antigravity: every `agy:<slug>` appears in the output of `agy models`;
- every gate's `cwd` exists, the plan lints, and the git tree is clean.

Errors make `auto` refuse to start, before anything runs unattended, with one line per problem
and how to fix it. Warnings (for example an account that is logged out while another one works)
are printed and the sequence starts. `doctor -Live` adds one tiny read-only agy run with the
reviewer's settings that must be allowed one git command. It spends a little quota, so it is
never part of `auto` and never part of a test.

**Blast radius.** A new command, the start of `Invoke-Auto`, a config key, the fakes (`auth
status` in the fake claude, `models` in the fake agy), tests, `Show-Help`.

**Done when.** Tests show `doctor` reporting a missing agy model and a logged-out account, and
`auto` refusing to start on an error and starting on a warning. `pwsh -NoProfile -File
legacy/pwsh/bin/phasekit.ps1 doctor` passes in this repository. The suite is green.

### 1.10 Lint: duplicate task headings and references that do not exist

**Problem.** `Get-PlanOutline` keeps the first `### <id>` heading and ignores later ones
silently. This plan had `### 1.1 Where it runs` (a chapter) before `### 1.1 What the
providers' terms say` (the task), so task 1.1 would have received the chapter's text; the audit
of 2026-11-17 found it by hand. Likewise nothing checks that the functions and files a task cites
exist.

**Change.** In `Test-PlanLint`:
- an **error** when the same target id appears in more than one `### <id>` heading;
- a **warning** for each backticked name that follows the label `Reference:` in a task section,
  up to the end of that paragraph (the label the port tasks use; configurable with a new key
  `planReferenceLabel`), that `git grep -F -w` cannot find in `codeDir`, and for each backticked
  relative path there that does not exist.

**Blast radius.** `Test-PlanLint`, `Get-PhaseKitConfig`, tests, `docs/writing-a-plan.md`.

**Done when.** Tests cover the duplicate heading error and both warnings. The lint of this
repository's own PLAN.md reports 0 errors, and every warning it reports is either fixed in
PLAN.md in the same commit or is a reference the plan says a later task creates. The suite is
green.

### 1.11 Long prompts, and one failed reviewer does not erase the others

**Problem.** Measured on 2026-11-18 on task 2.1: the Opus reviewer answered `VERDICT: PASS`
(`review-2.1-20261118-105155.log`; re-parsing that log with `ConvertFrom-ReviewVerdict` gives
PASS), yet the journal says `2.1 : review INCONCLUSIVE`, and the agy reviewer left no log at
all. The diff of 2.1 is 39,967 characters. For an agy reviewer `Invoke-OneReview` puts the whole
diff into the prompt, and every prompt is passed on the command line (`-p <prompt>`); on Windows
a command line may not exceed 32,767 characters
(https://learn.microsoft.com/windows/win32/api/processthreadsapi/nf-processthreadsapi-createprocessw),
so the process could not start. The exception left `Invoke-OneReview`, `Invoke-Review` did not
catch it, and the `catch` around `Invoke-Review` in `Invoke-Auto` turned the whole review into
INCONCLUSIVE, Opus's PASS included. Any long prompt (a task section, lessons, handoff, a fix
round's findings) can hit the same limit for any backend.

**Change.**
1. No prompt goes on the command line beyond a safe length. When the prompt is longer than
   about 8,000 characters, phasekit writes it to a file under `logDir`
   (`prompt-<target>-<stamp>.md`, removed when the run ends) and passes a short prompt that
   says to read that file first and follow it exactly. Same for every backend and every kind
   of run (target, fix round, reviewer, arbiter, handover). Measure the real limit on this
   machine for `claude` and `agy` and write it in a comment.
2. The diff in an agy reviewer's prompt is capped (for example 20,000 characters, the rest
   summarised by `git diff --stat`), with a line telling the reviewer how to read the rest with
   the read-only git commands of 1.8.
3. `Invoke-Review` catches a failure of one reviewer and records it as INCONCLUSIVE for that
   reviewer only (with the error as its finding), so the other reviewers' verdicts still count.
4. Tests: a prompt longer than the limit reaches the fake claude and the fake agy intact
   (through the file); a reviewer whose launch throws leaves the other reviewer's PASS or FAIL
   in force.

**Blast radius.** `Invoke-Agent` (or wherever the command line is built), `Invoke-OneReview`,
`Invoke-Review`, `Get-ReviewPrompt`, the fakes (they read the prompt file the same way), tests.

**Done when.** The tests above pass, and a 60,000-character prompt runs through the fake CLIs
on this machine. The suite is green.

### 1.12 Read both allowance windows from every reading

**Problem.** `Get-AccountReadings` and `Read-LogReadings` assume that Claude reports a share of
the allowance "only once a window is nearly used up (a warning, from about 90%)", and they take
the first `"utilization"` of a `rate_limit_event`. Measured in this sequence's logs on
2026-11-18: Claude Code now sends, with every request, a `rate_limit_info.unifiedWindows`
object holding both windows, for example
`"unifiedWindows":{"five_hour":{"utilization":0.5,"resetsAt":1795040400,"status":"allowed"},"seven_day":{"utilization":0.07,...}}`,
at shares as low as 6%. These are the numbers `/usage` shows (same reset times: 23:20 for the
session, Wednesday 25/11 12:00 for the week). So the dashboard shows only the five-hour share
and says "week not measured yet" while the weekly share is in every log, and the forecast's
allowance model ignores most of the exact readings it could calibrate on. The status line
receives the same two windows as `rate_limits.five_hour` and `rate_limits.seven_day`
(https://code.claude.com/docs/en/statusline), which confirms what they mean.

**Change.**
- `Read-LogReadings` reads every window in `unifiedWindows` (`five_hour`, `seven_day`, and any
  other the object names), each with its `utilization` and `resetsAt`, still attributed to the
  account of the last `[phasekit] account` line. Logs without `unifiedWindows` keep today's
  reading, so old logs still feed the forecast (invariant 4).
- The dashboard's `accounts` lines show, per account, both windows with their share and reset
  time, and the time of the reading; the `allowance` line uses the measured weekly share instead
  of "week not measured yet" when a reading exists.
- The allowance model and the forecast use every exact reading, not only warnings. Update the
  comments that say a share is reported only near the limit.
- Tests built from a recorded `rate_limit_event` line with `unifiedWindows`, and one from an old
  log without it.

**Blast radius.** `Read-LogReadings`, `Get-AccountReadings`, `Format-AccountLines`,
`Get-DashboardFrame`, `Get-AllowanceModel` and the forecast that uses it, tests.

**Done when.** On this repository's own logs, `phasekit dashboard` shows both windows for the
account in use, with the same shares and reset times as the latest `unifiedWindows` reading in
the newest log. The forecast tests and the suite are green.

### 1.13 The stall guard stops the agent, not the runner's own console

**Problem.** Measured in this sequence on 2026-11-19: during 2.4 a test command run by the
agent hung, the agent's log stayed silent for 45 minutes, and `Start-StallGuard` did its job,
but too broadly. It stops every process whose parent is the runner (`$_.Parent.Id -eq
$runnerPid`). A runner started with `-Detach` is the first process of its own hidden console,
so on Windows that console's `conhost.exe` is also a child of the runner, and the guard
killed it. From then on, every native command the runner started failed with "The Win32
internal error 'No process is on the other end of the pipe.' 0xE9 occurred while getting the
console mode". The catch around `Invoke-RunWithFallback` turned that into "2.4 could not
start", with advice about a dirty tree that had nothing to do with it. The sequence stopped
when a plain resume would have carried on.

**Change.**
- The stall guard stops only the agent it was started for: the process tree of the CLI that
  `Invoke-Agent` launched (its PID passed to the guard), never the runner itself, its console
  host (`conhost.exe`, `OpenConsole.exe`) or the guard's own job.
- Any other place that stops "every child of the runner" gets the same exclusion
  (`Stop-ProcessTree` callers in `phasekit.ps1` and `PhaseKit.ps1`).
- An exception thrown after the agent has started (not a precondition) is no longer reported
  as "could not start" with dirty-tree advice: the stop note names the exception, and if the
  runner can no longer start native commands it says so and the watchdog restarts it, since
  a fresh runner has a fresh console.
- Tests: a fake agent that falls silent, with a short `StallMinutes`, run under `auto -Detach`.
  The guard stops the fake agent, the runner's console host survives, and the next native
  command the runner starts (`git status`) succeeds. One test that the stop note of a
  mid-run exception is not the "could not start" one.

**Blast radius.** `Start-StallGuard`, `Invoke-Agent` (passing the agent's PID),
`Stop-ProcessTree` and its callers, the catch in `Invoke-Auto`, tests.

**Done when.** The new tests are green, and the suite is green. In the port, the same is held
by the resilience contract (2.6).

**As done (2026-11-19).** PowerShell's call operator does not hand back the PID of the native
command it starts, so the guard is given the moment of the launch instead (`-Since`), and
`Select-AgentProcess` takes the runner's direct children started at or after it, console
hosts excepted. The other `Stop-ProcessTree` callers needed no exclusion: `pause` stops the
runner's whole tree on purpose, from another process, and the orphan cleanup only takes
shells and tools whose parent is gone. `Stop-ProcessTree` falls back to a walk that needs no
native command when `taskkill` cannot start, and that walk skips a child older than its
parent (a reused parent id). The test's fake agent finds the runner through the runner mark
in its temporary repository, acts only once that process's command line names the
repository, and runs every git command as `git -C` on it: an earlier draft that walked up
from itself and inherited the suite's working directory committed into this repository.

### 1.14 A fallback CLI whose login is gone never stalls the run

**Problem.** Measured in this sequence on 2026-11-19 (log `phase-2.6-20261119-162600.log`).
At 16:25 Claude account b was spent, so `limitFallback` handed 2.6 to `agy`. agy answered
first with "Individual quota reached ... Resets in 4h34m50s" (`RESOURCE_EXHAUSTED`, 429), and
phasekit waited its fixed 20 minutes rather than the reset agy had named. The next attempt
found agy's Google login expired. agy printed an OAuth URL, "Waiting for authentication
(timeout 60s)... Or, paste the authorization code here", then "authentication failed or timed
out", and exited. After that the runner printed nothing more and started nothing: it was alive
with no children for 16 hours, until a person killed it. Nobody was told. `$script:AuthPattern`
only knows Claude's wording, so agy's lost login was not recognised as `auth`. `doctor` checks
agy with `agy models`, which does not show whether the Google login is still valid.

**Change.**
- Find, with a fake `agy` that prints the lines above and exits, where the runner stops
  without a word after agy's failed login, and fix that. No path through the limit and
  fallback logic may wait without an end time and a line in the journal and the log.
- agy's lost or expired login (`Authentication required`, `authentication failed or timed
  out`, an OAuth URL in its output) counts as `auth` for that CLI. That fallback model is
  skipped for the rest of the run, with one journal line and a notification that says
  how to log in again. The run goes on with the next fallback, or waits for the earliest
  Claude reset as it would with no fallback.
- agy is started with standard input closed, so it can never wait for a code that no one
  can type.
- agy's "Resets in 4h34m50s" (and the same in minutes or seconds) sets the wait, the
  way Claude's reset time does. The fixed `waitMinutes` is used only when no time is given.
- A wait on a spent Claude account also ends when another account becomes usable. Measured on
  2026-11-21: for some hours both account directories held the same login, so both were
  recorded as spent until 21:12. At 20:06 account b's directory was logged into its own
  subscription again. Its record, made under the old login, no longer applied, but the
  runner kept waiting on main, because the wait looks only at the account it is waiting on.
  It resumed only when a person ran `phasekit account b`. Each minute of the wait now checks
  every account. If one has no record that applies (its time has passed, or its directory
  holds another login), the wait switches to it with `switchAccounts` on, and writes a line
  in the journal saying so.
- `doctor` warns when two account directories hold the same login, since they share one
  allowance and switching between them gains nothing.
- `doctor` checks that each agy model in use can still log in. It uses a command that
  costs nothing, measured on the installed agy, and gives the fix (`agy` in a terminal,
  then log in) as an error when agy is the only fallback.
- Port: the same behaviour in the Python version for the parts already ported (`limits.py`,
  `agent.py`, the doctor). The parts not yet ported copy the fixed pwsh code.
- Tests: pwsh tests with the fake agy, covering a lost login, a quota with a reset time, and
  the runner going on afterwards. Add a contract test in the limits area, so `--impl python`
  holds the same.

**Blast radius.** The limit and fallback handling in `PhaseKit.ps1` and `phasekit.ps1`
(`$script:AuthPattern`, the agy limit pattern, the wait), how agy is started, `doctor`, the
same places in `src/phasekit/`, tests, `docs/port-notes.md`.

**Done when.** With the fake agy, a lost login skips that fallback and the run goes on within
a minute. A wait on one spent account ends within a minute of another account's directory
getting a new login. A quota with a reset time waits until that time. The runner never stays silent. The
new tests and the contract test are green under both implementations, and the gates are green.

**As done (2026-11-22).** The premise is partly false: the 16 hours were the machine asleep
during a fixed 20-minute wait (Windows `Kernel-Power` 187, a user-mode `SetSuspendState`, seven
minutes in), and agy's login failed on waking because the network was not up yet (`no such
host`, then the OAuth prompt). The runner then went on with its network retry. What was real,
and is fixed: no wait wrote a journal line, and a lost agy login read as a plain stop, so the
run never reached the next fallback. A lost agy login now skips every agy model for the rest of
the run; with no fallback left the target goes back to its Claude model and conversation and
waits there. Decided: the duration form ("Resets in 4h34m50s") has no 12-hour cap. The doctor
reads agy's login from `agy --log-file <f> models`, measured on agy 1.5.12. The Python sequence
runner is not ported yet, so the hand-back to Claude exists in pwsh only; `limits.py`,
`agent.py` and the doctor have the rest. The slow scenarios are split across two test files,
`models-agy-login` and `models-account-wait`, so that neither sets the suite's wall time.
Details in `docs/port-notes.md` (1.14).

### 1.15 An agent that loops on compaction is noticed and set back to work

**Problem.** Measured in this sequence on 2026-11-21/22 (log `phase-3.11-20261121-212602.log`).
Task 3.11 ran for 13 hours with 515 tool calls (Bash and Read only, not one Edit or Write)
and 30 `compact_boundary` events. Its last messages kept saying "now I'm writing usage.py",
and it never did. The cause is what compaction keeps. phasekit passed `--autocompact
150000`, and the task needs several thousand lines of pwsh read closely. After a compaction
Claude Code re-reads at most five recent files, and a file over 5,000 tokens comes back only
as a path (https://code.claude.com/docs/en/context-window#what-survives-compaction). So the
agent re-read the same sources, reached 150k again, and was compacted again. Nothing in
phasekit noticed: the stall guard watches only silence, and this agent was never silent. The
2026-11-22 stopgap in this repository raised the ceiling to 400k and added a git-ignored
SessionStart hook that prints a notes file after each compaction. Both belong in the product.

**Facts this task relies on** (read 2026-11-22):
- Opus 4.7 and later, Sonnet 5 and later, Haiku 5.5 and the Fable models run with a native 1M
  window and, left alone, compact at about 967K. Opus 4.6 and Sonnet 4.6 without `[1m]` compact
  at 200K. Any window that is set is capped at the model's window
  (https://code.claude.com/docs/en/model-config#default-auto-compact-thresholds,
  https://code.claude.com/docs/en/model-config#set-the-auto-compact-window).
- Claude Code sends the whole conversation with every request, so a long context draws on
  the plan with every turn, at the cached rate. Compacting is itself a large request
  (https://code.claude.com/docs/en/costs#why-usage-climbs-in-a-long-session).
- A `SessionStart` hook with the `compact` matcher runs after every compaction, and what it
  prints is added to the context
  (https://code.claude.com/docs/en/hooks-guide#re-inject-context-after-compaction). `--settings`
  takes inline JSON for one session (https://code.claude.com/docs/en/cli-reference).

**Change.**
- **The ceiling.** The default `autoCompact` becomes 400000. That is high enough for a
  port-sized reading set, below half of a 1M window so a request stays cheap, and capped to
  200K by the CLI itself on 200K models. Doc comment with the sources above.
- **Notes that survive compaction.** Each run gets, through `--settings`, a `SessionStart`
  hook (matchers `compact` and `resume`) that runs a new hidden command, `phasekit
  context-notice <target>`. It prints a short rule (do not re-read what you studied; your memory
  is the notes file; write code now, in small pieces; read big sources through a subagent), then
  `git status --short`, `git diff --stat` against the base, and the target's notes file
  `.phasekit/notes/phase-<target>.md`, cut at 30,000 characters. The prompt template
  (`templates/`) tells the agent to keep that file current. A project's own hooks stay as they
  are, since `--settings` merges lists.
- **The loop guard.** phasekit reads `compact_boundary` events from the stream it already
  parses. At each one it notes the working tree's fingerprint (the porcelain status and HEAD).
  After two compactions in a row with no change to the tree, it stops the agent and resumes the
  same conversation. The resume gets a 1.5× ceiling (at most 900k) and a prompt saying the agent
  is looping and must write the first piece now. A third such pair starts a fresh conversation
  with the notes file as the hand-over, counted against `maxContextRestarts`. Each step writes a
  line in the journal and the log. The last step also sends a notification.
- **A progress watchdog.** An agent that has worked for `noProgressMinutes` (default 120, not
  counting usage-limit waits) with no change to the tree and no new commit gets the same nudge
  once. If another such stretch follows, it gets a fresh conversation. 0 turns the watchdog off.
- **Visible.** `phasekit status` and the dashboard show compactions per target, and "looping"
  while the guard is acting.
- **Port:** both implementations. The agent invocation and the streams are already in Python
  (3.9). The rest is in pwsh, and the port copies it.
- **Tests:** the fake claude learns to emit `compact_boundary` events. The tests cover two
  compactions with no change (the guard resumes with a higher ceiling and the nudge), a third
  pair (a fresh conversation), compactions with changes between them (nothing happens), the
  hook's output (rule, status, notes, the cut), and the watchdog with a short
  `noProgressMinutes`. Add a contract test in the runs area, so `--impl python` holds the same.

**Blast radius.** `Get-PhaseKitConfig` (defaults, `noProgressMinutes`), the claude argument
builder, `Invoke-Agent` and the stream reader, the resume path, a new hidden
`context-notice` command, `templates/`, status and dashboard, the same places in
`src/phasekit/`, tests, `docs/port-notes.md`. Once this lands, remove the repository's stopgap:
`.claude/settings.local.json` and `.phasekit/hooks/`.

**Done when.** With the fake claude, two compactions with no change lead to a resume with a
higher ceiling and the nudge within a minute, and a third pair leads to a fresh conversation
that receives the notes. A real `claude -p --resume` in a test repository shows the
context notice. The new tests and the contract test are green under both implementations, and
the gates are green.

**As done (2026-11-22).** Built in pwsh and copied into Python (`src/phasekit/loopguard.py`, the
guard in `agent.py` and `limits.py`, the hidden `context-notice`, `status` and the dashboard).
Two parts of the premise did not hold. Claude Code keeps only 10,000 characters of a hook's
output and replaces anything longer with a path and a 2,000-character preview
(https://code.claude.com/docs/en/hooks), so the notice the hook prints stays under 9,500
characters, the notes giving way first; the 30,000 cut applies to the fresh conversation's
hand-over prompt. And the guard's `git status` took `index.lock` while the agent committed, which
made the agent's commit fail, so the guard reads git with `--no-optional-locks`. The porcelain
status alone does not change while the agent keeps editing a dirty file or writing inside a new
directory, so the fingerprint also holds every listed file's size and last write time (with
`-uall`, every untracked file listed). Decided: each
loop-guard resume raises the ceiling it found (400k, 600k, then 900k at most); progress resets
the counts; the watchdog's fresh conversation counts against `maxContextRestarts` too; read-only
runs get neither the guard nor the hook; none of it counts against `maxRetries`, and a guard stop
is handled even after stalls and waits have used `maxRetries` up. With no fresh
conversation left the run stops, and `auto` then gives it the one resume it gives any
undiagnosed stop. The four end-to-end contract tests are marked `runs` and `sequence`, so they
wait for 3.13 and 3.14 under Python; the Python guard was checked by hand against the Python
fake. A real `claude -p --resume` (haiku, in a scratch repository) ran the `SessionStart:resume`
hook and quoted the notice and the notes' marker back. The repository's stopgap
(`.claude/settings.local.json`, `.phasekit/hooks/`) is removed. Details in `docs/port-notes.md`
(1.15).

### 1.16 A passing error mid-run resumes the conversation instead of stopping the sequence

**Problem.** Measured in this sequence three times: at 2.6 on 2026-11-20 at 09:49, at 3.11 on
2026-11-21 at 20:24, and at 1.15 on 2026-11-22 at 20:49. Each time the runner died with
"Stream was not readable" (a .NET I/O exception) while it was reading the agent's output, and
the agent kept running as an orphan. The conversation and the branch were intact each time, and
`phasekit continue` carried on without trouble. Only the external supervisor kept the sequence
going. Without it, the sequence would have waited for a person, overnight, over an error that a
plain resume cures. 1.13 already reports such an error honestly ("stopped mid-run on an error").
But it still stops, and the log keeps only the message, not where the error was thrown, so the
cause was never found.

**Change.**
- **Find the cause.** When the run of a target throws, write the whole exception to the log and
  the journal: `$_.Exception.ToString()` and `$_.ScriptStackTrace` (Python: the traceback).
  Then look for the cause in the agent pipeline: `& $exe @runArgs 2>&1 | ForEach-Object
  $render` in `Invoke-Agent`, its stdin handling, the stall guard, and the log readers that
  open the file the agent is appending to. Try to reproduce it with the fake claude, with
  long output and a detached runner. If the cause is found, fix it and add a test that fails
  without the fix. If it cannot be reproduced, write down what was ruled out in
  `docs/port-notes.md`.
- **Resume, do not stop.** A mid-run error that is not a precondition (`AgentLaunched`
  true, native commands still work) no longer ends the sequence. The runner stops the agent's
  process tree, so no orphan is left. It writes the error in the journal and resumes the pinned
  conversation, after 30 seconds, then 2 minutes. If the same target throws a third time, that
  is the honest stop with today's note. If a fix round or a limit wait was under way, it
  carries on from there. Precondition failures and "cannot start native commands" keep their
  1.13 behaviour.
- **Port:** both implementations. The agent invocation and the stream reader are already in
  Python (3.9). The runner loop is ported in 3.14, which copies this.
- **Tests:** the fake claude learns to make the runner's read throw mid-stream. The tests cover
  one error (the same session is resumed and the target finishes), three errors (the honest
  stop, with the stack trace in the log), no orphan process after an error, and a precondition
  failure (still "could not start", with no retry). Add a contract test in the runs area.

**Blast radius.** The runner loop in `legacy/pwsh/bin/phasekit.ps1` (`Invoke-Auto`, around the catch
that calls `Stop-Auto`), `Get-RunFailureStop` and `Invoke-Agent` in `legacy/pwsh/lib/PhaseKit.ps1`, the
same places in `src/phasekit/`, tests, `docs/troubleshooting.md`, `docs/port-notes.md`.

**Done when.** With the fake claude, an error mid-stream leads to a resume of the same session
within a minute, and the target merges. Three errors lead to a stop whose log holds the stack
trace. No agent process outlives the error. The new tests and the contract test are green
under both implementations, and the gates are green.

**As done (2026-11-23).** The cause was found and fixed. It is PowerShell issue 27947: when
`Add-Content` meets a holder of the file, it retries for writing alone, then throws "Stream was
not readable", an `ArgumentException`. `Add-LogLine` retried only an `IOException`, so the
error left the pipeline and the agent was orphaned: pwsh does not stop a native command whose
reader throws. A holder that shares only writing reproduces it every time, through the fake
claude and `phasekit run`. Who held the log was not found: nothing in phasekit holds it that
way. What was ruled out is in `docs/port-notes.md`. `Add-LogLine` now writes through a
`FileStream` of its own, with the same bytes. `Invoke-Agent` stops the agent's tree on any
error, and writes the whole error to the log (the exception, its .NET stack, and where in
phasekit it was thrown). `Invoke-Auto` writes it to the journal and resumes the pinned
conversation, after 30 s, then 2 min. This applies to every step: the run, a fix round, an
answer, a fallback hand-over, the network-error retry loop. A third error on the same target
is the stop with 1.13's note and the whole error. A refusal to start and a runner without
native commands keep their 1.13 stop.

Deviation: once the cause was fixed, no fake could make the read throw from outside. So the
runner reads `PHASEKIT_TEST_STREAM_FAULT`, for tests only, like `PHASEKIT_NOW`, and fails on
the line that matches it. The Python fake prints that line (`PK_STREAM_FAULT`) and also
reproduces the real holder (`PK_LOG_HOLD`).

Python is not affected by the cause. It gets the hook and the traceback in the log
(`agent.py`), and already stopped the tree. The resume itself waits for the runner loop of 3.14,
and the five contract tests in `tests/contract/test_midrun.py` wait for 3.13 and 3.14 under
Python. Details in `docs/port-notes.md` (1.16).

### 1.17 Faster tasks: gates run once, and a gate skips what a change cannot affect

**Problem.** Measured in this sequence on 2026-11-20: about two thirds of an agent's time was
full gate runs, 15–20 minutes each. The agent ran them at the start, once or twice before the
commit, and then phasekit ran them all again before the merge. This repository fixed it for
itself only, with its own files, and a project set up with `phasekit init` gets neither fix:
- `PROMPTS.md` (a9a45f5): the previous target's gates passed when it was merged, so the agent
  runs only the plan lint at the start, only the tests its change touches while it works, and
  the full gates exactly once, before the commit. The shipped `templates/PROMPTS.md` still
  says "CHECK FIRST: the gates are green", so the agent runs every gate at the start.
- `legacy/pwsh/tools/gate-select.ps1` (57a9433): on a task branch, a gate whose files did not change is
  skipped. Measured: merges whose change touched no pwsh file ran the gates in about 8 minutes
  (3.14, 15:15 to 15:23 on 2026-11-23) instead of about 19 (1.15, 09:09 to 09:28 the same day).

**Change.**
- **The prompt.** `templates/PROMPTS.md` (the task block and the phase block) tells the
  agent the same as this repository's `PROMPTS.md`: no full gates at the start, because
  phasekit ran them all before merging the previous target; only the plan lint, if there is
  one, and the tests the change touches while working; the full gates exactly once, just
  before the commit; on red, rerun only the failing part, then the full gates once more.
- **Gates by path.** A gate in `phasekit.json` may have `"paths"`: a list of globs relative to
  the repository root. On a task branch, before a merge, phasekit skips a gate when no file
  that changed against the branch's base (committed, staged, unstaged or untracked) matches
  any of its globs. The gate's line says so: `SKIP  <name> (nothing changed under its paths)`.
  A gate with no `paths` always runs. Everything runs on the main branch, at a milestone
  checkpoint, with a new `-All` switch on `phasekit gates`, and when `PHASEKIT_FULL_GATES=1`. If git cannot
  name the changed files, everything runs. Since the skip is decided from the change, a skipped
  gate still counts as passed for the green-gates record.
- **This repository.** Express what `legacy/pwsh/tools/gate-select.ps1` does with `paths` where it can:
  the pwsh suite skips when nothing under `bin/`, `lib/`, `tools/`, `tests/` (outside
  `tests/contract/`) or `phasekit.json` changed. The contract gate's choice of single test files
  stays in `legacy/pwsh/tools/gate-select.ps1`, because that is finer than a skip. Write down which parts
  moved and which stayed.
- **Docs.** README (the `gates` section of the config reference), `phasekit init`'s default
  `phasekit.json` (one gate with an example `paths`), `docs/troubleshooting.md` ("a gate
  never runs": check its `paths`).
- **Port:** both implementations. The gates are in Python since 3.5 (`src/phasekit/gates.py`),
  so this task changes both.
- **Tests:** a gate with `paths` and no matching change is skipped and reported; with a matching
  change, in each of the four git states, it runs; it runs on main, with `-All` and with
  `PHASEKIT_FULL_GATES=1`; a gate with no `paths` always runs; a git error makes everything
  run. A contract test in the gates area, so `--impl python` holds the same. A test that the
  shipped template no longer tells the agent to run the gates at the start.

**Blast radius.** `Invoke-Gates` and the config defaults in `legacy/pwsh/lib/PhaseKit.ps1`, the `gates`
command in `legacy/pwsh/bin/phasekit.ps1`, `src/phasekit/gates.py` and `config.py`, `templates/PROMPTS.md`,
`templates/phasekit.json`, this repository's `phasekit.json`, tests, README,
`docs/troubleshooting.md`, `docs/port-notes.md`.

**Done when.** In a scratch project with the fakes, a change outside a gate's `paths` merges
with that gate skipped, and a change inside them runs it, under both implementations. The
shipped template asks for the full gates once. The new tests and the contract test are green,
and the gates are green.

## 6. Phase 2 — The behaviour contract (language-neutral)

**Why this phase exists:** to make the port checkable. Today's tests dot-source the pwsh library
and call its functions, so they cannot test another language. This phase writes a black-box
suite: it drives the `phasekit` command, with the fake CLIs, and checks only what a user or a
project can observe (exit codes, stdout, files, git state). It must pass against the pwsh
implementation before any Python is written. Every task in this phase lists, in its commit
message, the pwsh tests it mirrors.

### 2.1 Fake CLIs in Python

**Problem.** The fakes (`legacy/pwsh/tests/fake-claude/claude.ps1`, `legacy/pwsh/tests/fake-agy/agy.ps1`) are pwsh
scripts. A contract that must also run where pwsh is not the implementation needs fakes that
do not depend on it.

**Change.** Port them to `tests/fakes/claude.py` and `tests/fakes/agy.py`. Keep the same
environment variables (`PK_FAKE_DIR`, `PK_REVIEWS`, `PK_FIX_AT`, `PK_TAMPER`, `PK_ASK`,
`PK_ASK_ON_FIX`, `PK_ARBITER`, `PK_CLAUDE_LIMIT`, `PK_CLAUDE_LIMIT_ACCOUNTS`,
`PK_CLAUDE_LIMIT_KINDS`, `PK_CLAUDE_AUTH_ACCOUNTS`, `PK_AGY_LIMIT`, `PK_AGY_REVIEWS`), the same kinds (run, resume, review, arbiter, fresh), the same recorded files
(`calls.txt`, `prompts.txt`, `accounts.txt`) and the same stdout. Add launch shims (`claude`,
`claude.cmd`, `agy`, `agy.cmd`) so PATH resolution works on all three operating systems. Run the
pwsh suite once with the Python fakes on PATH to prove they are drop-in. Create
`tests/README.md` and document the switch there.

**Blast radius.** New files under `tests/fakes/`, `tests/README.md`; the pwsh fakes stay.

**Done when.** The pwsh suite passes with either set of fakes (both runs reported with their
counts).

### 2.2 The contract harness

**Problem.** There is no place for a language-neutral test, and no way to say which
implementation it drives.

**Change.**
- A minimal `pyproject.toml` (no package yet) with a dev extra: pytest. `.venv/` goes in
  `.gitignore`.
- `tests/contract/conftest.py`:
  - a temporary git repository fixture with an initial commit and a minimal plan;
  - an `--impl pwsh|python` pytest option (default from `PHASEKIT_IMPL`, else `pwsh`) that
    selects the command: `pwsh -NoProfile -File legacy/pwsh/bin/phasekit.ps1` or `python -m phasekit`;
  - the fake CLIs from 2.1 on PATH for every call, and a guard that fails any test which would
    reach a real `claude` or `agy` (invariant 5);
  - helpers to read the state files of invariant 4.
- Areas: every contract test carries `@pytest.mark.area(...)` with every port area it needs
  (config, plan, git, gates, lessons, prompt, models, streams, limits, forecast, review, runs,
  sequence, resilience, draft — the areas of Phase 3). With `--impl python`, a test runs only
  when all its areas are listed in `tests/contract/ported.txt`; the others are deselected, and
  an empty selection counts as green.
- `tests/contract/ported.txt`, one area per line. `config` is in it since 3.2, `plan` since 3.3.
- Every contract test works in its own temporary repository, so the suite runs in parallel
  with pytest-xdist (a dev tool, https://pytest-xdist.readthedocs.io; `-n auto`), for the same
  reason as 1.7. The contract gates use it.
- Contract tests call commands with the pwsh flag spelling (`-DryRun`, `-Json`), which the
  Python CLI will accept as well (3.1), so one test drives both.
- Add the "contract (pwsh)" gate (slow) to phasekit.json and §1 "The gates", and a CI job on
  the three operating systems.

**Blast radius.** New files, `.gitignore`, phasekit.json, PLAN.md §1, CI.

**Done when.** One smoke contract test (`init` then `lint` on a fresh repository) passes
locally against pwsh through the gate command, and the CI job is in the workflow.

### 2.3 Contract: plan and inspection commands

**Problem.** The commands that read a plan and report on it have no black-box tests.

**Change.** Contract tests for `init`, `lint` (every warning and error class in
`Test-PlanLint`, the ones of 1.10 included), `steps`, `status`, `check`, `models`, `version`,
`doctor` (1.9), `help`, `-DryRun` prompt
output (the exact prompt for a target, notes included), and config defaults and validation
errors. Add `tools/contract-coverage.py`, which fails when a config key of `Get-PhaseKitConfig`
appears in no contract test, and run it inside the contract (pwsh) gate.

**Blast radius.** New tests under `tests/contract/`, one tool.

**Done when.** Every config key in `Get-PhaseKitConfig` appears in at least one contract test
and the coverage check passes. The contract gate is green.

### 2.4 Contract: runs and sequences

**Problem.** `run`, `reply`, `continue`, `finish`, `merge`, `gates` and `auto` are covered
only by tests that call the library from inside pwsh.

**Change.** Contract tests for:
- gates (pass, fail, `retries`, `slow`);
- merge and `check`;
- the ledger tick;
- stop notes (`auto-stopped.txt`);
- the journal;
- `verify full|fast` and checkpoints;
- `review` verdicts PASS, FAIL, TAMPERED and INCONCLUSIVE, with one and with several
  reviewers, and an agy reviewer refused a command and resumed once (1.8);
- `auto` refusing to start on a `doctor` error (1.9);
- `fixRounds`;
- the arbiter: ANSWER, ESCALATE, once per target, and `decisions.md`;
- `requireCleanTree`;
- `finish` on a branch left by a lost conversation.

**Blast radius.** New tests under `tests/contract/`.

**Done when.** Each bullet has at least one test, the commit message names the pwsh tests
mirrored (`verify`, `review`, `arbiter`, `classify` and the run paths of `resilience`), and the
contract gate is green.

### 2.5 Contract: limits, accounts, models

**Problem.** Usage limits, accounts and the model layer are the riskiest behaviour to port and
have no black-box tests.

**Change.** Contract tests for:
- usage-limit detection and waits, with the wait shortened by env var;
- `account` listing and switching, and `switchAccounts`;
- `limitFallback` and its handover prompt;
- the agy backend command translation, checked through the fake's recorded argv, including
  `--mode plan` for reviewers and `useG1Credits` (invariants 6 and 7);
- `tiers` and `autoTier`;
- `forecast -Json` shape;
- `spend`.

**Blast radius.** New tests under `tests/contract/`.

**Done when.** Each bullet has at least one test, the commit message names the pwsh tests
mirrored (`accounts`, `antigravity`, `models`, `forecast`, `usage`, `pace`), and the contract
gate is green.

### 2.6 Contract: resilience

**Problem.** `legacy/pwsh/tests/resilience.tests.ps1` (741 lines) holds the scenarios that keep a
sequence alive unattended, all of them in-process.

**Change.** Contract tests for:
- `pause` and `resume`;
- the watchdog;
- dead sessions;
- transient failures;
- orphaned work and its prompt;
- stale git locks;
- `-Detach` with a follower that ends with the sequence;
- the stall guard (`stallMinutes`), as fixed by 1.13: it stops the silent agent, and the
  runner keeps a working console and carries on.

`legacy/pwsh/tests/resilience.tests.ps1`, `pause.tests.ps1` and `stall.tests.ps1` are the inventory: every
scenario there gets a contract counterpart.

**Blast radius.** New tests under `tests/contract/`.

**Done when.** A table in `tests/README.md` maps every scenario of the inventory to its
contract test, with none missing. The contract gate is green.

### 2.7 Contract: rendering

**Problem.** The output of `logs`, `logs -Full` and `dashboard` is what a user reads, and
nothing pins it.

**Change.** Golden-file tests fed by recorded stream logs (claude stream-json and agy events).
A test for a later run date must not break because of the date: freeze the clock with an env
var both implementations honour. pwsh has none today, so this task adds it
(`PHASEKIT_NOW`, an ISO 8601 instant), behaviour-neutral when unset, with a pwsh test.

**Blast radius.** New tests and golden files; the clock reads in the library and the CLI.

**Done when.** The golden tests pass, a pwsh test shows the variable is ignored when unset, and
the suite and contract gates are green.

### 2.8 Contract: lessons and draft

**Problem.** The lessons store and `draft` have only in-process tests.

**Change.** Contract tests for:
- `lessons` list, add and drop;
- LESSONS blocks parsed from a log (ADD, CONFIRM, WRONG, EDIT);
- the store's limits (`lessonsMax`, `lessonsMaxChars`);
- concurrent writers under the lock;
- `draft`, up to the point where it launches the interactive session, checked with `-DryRun`.

**Blast radius.** New tests under `tests/contract/`.

**Done when (and Phase 2 is done when).** The contract suite and the coverage check are green
locally against pwsh, and the CI job runs them on the three operating systems.

## 7. Phase 3 — The Python implementation

D2 is answered (yes, §3).

**Why this phase exists:** to produce `python -m phasekit` with the same behaviour, one area at
a time. An area is done when it is added to `tests/contract/ported.txt` and its contract tests
pass against Python (invariant 2; the three operating systems through CI, D7). Each task
names its pwsh source functions, which are the reference.

**Rules specific to this phase.**
- One area per task. If an area is large, finish it anyway in one commit: do not stop to
  propose a split. Context restarts let a long session carry on.
- The pwsh behaviour is the reference, bugs included (rule 5). Every divergence a task finds
  goes into `docs/port-notes.md` with the contract test that pins it.
- Shared helpers (subprocess wrapper, JSON I/O with the same encoding and newline style as
  pwsh, a clock that honours `PHASEKIT_NOW`) live in `src/phasekit/_core/`. They are created by
  the first task that needs them, not up front.
- Each task's **Done when** includes, besides its own condition: its area is in `ported.txt`;
  the contract (pwsh), contract (python) and python static gates are green; the pwsh suite is
  green.

Tiers, for `autoSequence`: **M** = mechanical, **S** = standard, **H** = hard.

### 3.1 Package skeleton

Tier: S.

**Problem.** There is no Python package for the contract to drive.

**Change.** `pyproject.toml` with a src layout, the `phasekit` console entry point, Python ≥
3.10, no runtime dependencies, and a dev extra (pytest, ruff, mypy). `src/phasekit/__main__.py`
and an argparse CLI with every command of `Show-Help` present, each answering "not ported yet"
on stderr with exit 2. The CLI accepts the pwsh flag spelling (`-DryRun`, `-Follow`,
case-insensitive) as well as `--dry-run` style. ruff and mypy (strict) configuration. The
"contract (python)" and "python static" gates in phasekit.json and §1, and CI on the three
operating systems for Python 3.10 and 3.13.

**Blast radius.** New package files, phasekit.json, PLAN.md §1, CI.

**Done when.** `uv run python -m phasekit lint` exits 2 with "not ported yet". The contract
(python) gate is green with an empty `ported.txt` (nothing selected counts as green). ruff and
mypy --strict are clean.

### 3.2 Config

Tier: M.

**Problem.** Nothing in Python reads `phasekit.json`.

**Change.** Port config discovery, loading, defaults and validation, with the same error
messages, and the `version` command. Reference: `Find-PhaseKitConfig`, `Get-PhaseKitConfig`,
`$script:PhaseKitVersion` (0.2).

**Blast radius.** `src/phasekit/config.py`, the CLI, `ported.txt` (`config`).

**Done when.** Every contract test marked `config` passes with `--impl python`.

**As done (2026-11-21).** One change outside the blast radius: a pwsh fix in `Stop-ProcessTree`
for the stall guard on a runner that has lost its console. Without it, the merge gates failed,
as they already did at `486086b`. The cause, the change and why it is in this commit are in
`docs/port-notes.md`, 3.2.

### 3.3 Plan

Tier: S.

**Problem.** The plan, ledger and prompt readers exist only in pwsh.

**Change.** Port prompts, sections, ledger, outline, fingerprints, `lint`, `steps` and `plan`.
Reference: `Read-PhasePrompt`, `Get-PlanSectionText`, `Get-TextFingerprint`,
`Get-GatesFingerprint`, `Get-GateFingerprint`, `Get-LedgerLabels`, `Get-PlanOutline`,
`Test-PlanLint`, and in the CLI `Invoke-Lint`, `Write-LintFindings`, `Invoke-Steps`,
`Show-Steps`, `Get-StepMark`, `Split-Wrapped`.

**Blast radius.** `src/phasekit/plan.py`, the CLI, `ported.txt` (`plan`).

**Done when.** Every contract test marked `plan` (with its other areas ported) passes with
`--impl python`.

**As done (2026-11-21).** `lint` is ported whole. Two parts are not wired yet:
- `steps` and `plan` still say "not ported yet". Their renderers are ported, but the frame they
  draw comes from `Get-DashboardFrame` (3.11), and their tests are also marked `sequence`.
- `doctor` gives its verdict only when the sequence or the lint finds an error. 3.10 completes it.

`auto_sequence` and the agy lookup, which the lint needs, lived in `plan.py` until 3.8 moved
them to `models.py`. Details are in `docs/port-notes.md`, 3.3.

### 3.4 Git layer

Tier: S.

**Problem.** Branches, snapshots and merges exist only in pwsh.

**Change.** Port the main-branch detection, repository snapshots, the notes repository,
merge readiness, push retry, stale locks, `status` and `check`. Reference: `Get-MainBranch`,
`New-RepoSnapshot`, `Get-NotesRepo`, `Test-PhaseReady`, `Invoke-GitPushWithRetry`,
`Remove-StaleGitLock`, `Test-TargetDone`, and in the CLI `Invoke-Status`,
`Assert-CleanTreeAndBranch`, `Restore-PhaseBranch`.

**Blast radius.** `src/phasekit/git.py`, the CLI, `ported.txt` (`git`).

**Done when.** Every contract test marked `git` passes with `--impl python`.

### 3.5 Gates

Tier: S.

**Problem.** Gate running, failure extraction and verify modes exist only in pwsh.

**Change.** Port running gates (including `retries` and running a PowerShell-syntax command
the way `Invoke-Expression` does: decide and document in `docs/port-notes.md` how Python runs
it — through `pwsh -Command` when pwsh is present, else the platform shell), failure lines,
slow gates, milestones and checkpoints, the green-gates record and `gates`. Reference:
`Invoke-Gates`, `Select-FailureLines`, `Get-LastGateFailures`, `Format-GateFailures`,
`Test-SlowGate`, `Get-Milestone`, `Get-CheckpointInfo`, `Get-GatePlan`, `Get-GreenGatesFile`,
`Save-GreenGates`, `Get-GreenGatesNote`.

**Blast radius.** `src/phasekit/gates.py`, the CLI, `docs/port-notes.md`, `ported.txt`
(`gates`).

**Done when.** Every contract test marked `gates` passes with `--impl python`, and the
port-notes entry on how gate commands are run exists.

### 3.6 Lessons store

Tier: S.

**Problem.** The lessons store, its lock and its parser exist only in pwsh.

**Change.** Port the store, the lock, the LESSONS ops, the prompt note and `lessons`.
Reference: `Get-LessonsFile`, `New-LessonStore`, `Read-LessonStore`, `Save-LessonStore`,
`Invoke-WithLessonLock`, `Remove-LessonsBlock`, `ConvertFrom-LessonOps`, `Get-LessonKey`,
`Update-LessonStore`, `Update-LessonsFromLog`, `Format-Lesson`, `Get-LessonsNote`, and in the
CLI `Invoke-Lessons`. A pwsh and a Python writer must respect each other's lock.

**Blast radius.** `src/phasekit/lessons.py`, the CLI, `ported.txt` (`lessons`).

**Done when.** Every contract test marked `lessons` passes with `--impl python`, including one
with a pwsh and a Python writer at the same time.

### 3.7 Prompt building

Tier: S.

**Problem.** The prompt a target receives is assembled only in pwsh.

**Change.** Port the phase prompt and every note it carries (handoff, fast mode, green gates,
lessons, backend), the orphan, unfinished-work and handover prompts, and `-DryRun`. Reference:
`Build-PhasePrompt`, `Get-HandoffNote`, `Get-FastModeNote`, `Get-BackendNote`,
`Get-OrphanedWorkPrompt`, `Get-UnfinishedWorkAnswer`, `Get-SessionFile`, `Get-PinnedSession`,
`Get-ResumeArgs`.

**Blast radius.** `src/phasekit/prompt.py`, the CLI, `ported.txt` (`prompt`).

**Done when.** Every contract test marked `prompt` passes with `--impl python`: the `-DryRun`
prompt is byte-identical to pwsh's.

### 3.8 Models

Tier: S.

**Problem.** Backend choice, model specs and tiers exist only in pwsh.

**Change.** Port backends, the agy executable search and command translation (`--mode plan`
for read-only runs, `useG1Credits`), model specs, tiers, autoTier and `models`. Reference:
`Get-AgentBackend`, `Get-AgyExecutable`, `ConvertTo-AgentCommand`, `ConvertFrom-ModelSpec`,
`Get-TaskTier`, `Get-EntryTier`, `Get-TierSpec`, `Resolve-TargetModel`, `Format-ModelLabel`,
`Get-AutoSequence`, `ConvertTo-OptionalBool`.

**Blast radius.** `src/phasekit/models.py`, the CLI, `ported.txt` (`models`).

**Done when.** Every contract test marked `models` passes with `--impl python`, including the
recorded agy argv for a reviewer (invariant 7) and a run without credits (invariant 6).

**As done (2026-11-21).** The `test_models.py` tests that record the agy argv drive `phasekit
auto`, so they also need `streams`, `runs` and `sequence` (and `review`). They are marked with
those areas and wait for 3.14. The two invariants are pinned under `--impl python` by four new
`doctor -Live` tests against the fake agy instead. `-Live` is wired in this task and goes
through the same translation. `models` and `doctor -Live` are ported. Details are in
`docs/port-notes.md`, 3.8.

### 3.9 Agent invocation and streams

Tier: H.

**Problem.** Launching the agent, reading its streams and rendering them exist only in pwsh.

**Change.** Port the process launch, stream-json and agy events, log files, last words, the
stall guard, stream rendering and `logs [-Follow] [-Full]`. Reference: `Invoke-Agent`,
`Start-StallGuard`, `Stop-StallGuard`, `Reset-StreamClock`, `Format-StreamBlock`,
`Write-StreamToolUse`, `Write-StreamToolResult`, `Write-StreamLine`, `Write-TargetSoFar`,
`Write-AgyStreamEvent`, `Get-AgyConversationId`, `Get-AgentLastWords`, `Add-LogLine`, and in the
CLI `New-LogPath`, `Write-LogHeader`, `Get-NewestLog`, `Watch-Logs`, `Invoke-Logs`.
`Stop-ProcessTree` has started `taskkill` without the call operator since 3.2: no window,
redirected output, a bounded wait, then the walk. A runner that has lost its console hangs on
`&` from the guard's thread. The port does the same (`docs/port-notes.md`, 3.2).

**Blast radius.** `src/phasekit/agent.py`, `src/phasekit/streams.py`, the CLI, `ported.txt`
(`streams`).

**Done when.** Every contract test marked `streams` passes with `--impl python`, including the
golden files of 2.7.

**As done (2026-11-21).** `streams` and `agent` are ported and `logs [-Follow] [-Full]` is
wired. The nine `streams` tests pass under `--impl python`, golden files included. No contract
test runs `-Follow`; it was checked by hand against pwsh, with the same output. The "so far"
line under every DONE needs five usage functions of 3.11. Only those five were ported early, into
`src/phasekit/usage.py`, outside the blast radius. `Copy-SessionToAccount` waits for 3.10. No
command calls `invoke_agent` until the runs and the sequence wire it (3.13, 3.14). It was
smoke-tested against the fake claude, including the stall guard and the `taskkill`-then-walk tree
stop. Details are in `docs/port-notes.md`, 3.9.

### 3.10 Limits and accounts

Tier: H.

**Problem.** Usage-limit handling, accounts and notices exist only in pwsh.

**Change.** Port the limit signal, stop reasons, reset waits, waiting until a deadline, accounts
and the session copy, `switchAccounts`, notices (Windows toast, osascript, notify-send),
keep-awake and `account`. Reference: `Get-LimitSignal`, `Get-LastAttemptTail`,
`Get-StopReason`, `Get-ResetWaitMinutes`, `Wait-UntilDeadline`, `Get-AccountStateFile`,
`Get-AccountsHome`, `Get-ClaudeAccounts`, `Get-ChosenAccountName`, `Get-ActiveAccount`,
`Set-ActiveAccount`, `Copy-SessionToAccount`, `Get-AccountLimitsFile`, `Get-AccountLogin`,
`Read-AccountLimitRecords`, `Read-AccountLimits`, `Set-AccountLimited`, `Select-FreeAccount`,
`ConvertTo-AppleScriptLiteral`, `Send-PhaseKitNotice`, `Set-MachineAwake`,
`Invoke-AgentWithLimitRetry`, and in the CLI `Invoke-Account` and the `doctor` command of 1.9.
Whatever D1 decided about these features applies to the Python version too.

**Blast radius.** `src/phasekit/limits.py`, `src/phasekit/accounts.py`, the CLI, `ported.txt`
(`limits`).

**Done when.** Every contract test marked `limits` passes with `--impl python`.

**As done (2026-11-21).** `limits` and the rest of `accounts` are ported, the retry loop included,
and `account` is wired. Six tests now run under `--impl python` and pass: the five account tests
of `test_limits.py` and the doctor's `switchAccounts` test. The premise did not fully hold.
- Eight `test_limits.py` tests drive `auto`, which arrives with the runs and the sequence (3.13,
  3.14). Like the `auto` tests of 3.8, they are re-marked to wait for those areas.
- `test_the_models_summary_reads_every_switch` also needs `review` (3.12).

The retry loop has no command until 3.13. It was compared with pwsh by reading, and smoke-tested
by hand against the fake claude: an account switch, a resume and a recorded limit. The session
copy is wired into `invoke_agent`, the place 3.9 marked. That puts `src/phasekit/agent.py`
outside the blast radius. `set_machine_awake` moved from `cli.py` to `limits.py`. A 3.4 bug is
fixed: the account order now follows pwsh's culture sort. Details are in `docs/port-notes.md`,
3.10.

### 3.11 Usage and forecast

Tier: H.

**Problem.** Spend, the allowance model, the forecast and the dashboard exist only in pwsh.

**Change.** Port log usage, the spend index, the allowance model, the forecast walk, pace,
`spend`, `forecast` and `dashboard`. Reference: `Read-LogUsage`, `Get-UsageHistory`,
`New-SpendIndex`, `Get-SpendBefore`, `Get-FirstRequestAfter`, `Get-SpendBetween`,
`Get-LogSpend`, `Get-CostIncrement`, `Get-TargetSpend`, `Get-TargetLogStats`,
`Get-AccountReadings`, `Read-LogReadings`, `Format-AccountLines`, `Format-TokenCount`,
`Format-SpendLine`, `Get-RunPace`, `Get-ModelCostRatio`, `ConvertFrom-UnixSeconds`,
`ConvertTo-UnixSeconds`, `Get-AllowanceModel`, `Invoke-ForecastWalk`, `Get-CompletionForecast`,
`ConvertTo-ForecastSummary`, `Format-ForecastLines`, `Format-Duration`, `Get-Percentile`,
`Get-DashboardFrame`, and in the CLI `Show-Spend`, `Show-Dashboard`, `Invoke-Dashboard`,
`Invoke-Forecast`, `Invoke-Spend`, `Get-ProgressBar`, `Limit-Text`.

**Blast radius.** `src/phasekit/usage.py`, `src/phasekit/forecast.py`, the CLI, `ported.txt`
(`forecast`).

**Done when.** Every contract test marked `forecast` passes with `--impl python`, and
`forecast -Json` from both implementations is identical on the same logs.

**As done (2026-11-22).** `forecast` is ported, and `spend`, `forecast [-Json]` and
`dashboard [-Watch]` are wired. The seven tests of `test_forecast.py` pass under `--impl python`.
The three dashboard golden files are also marked `runs`, so they wait for 3.13. Run by hand with
`runs` added to `ported.txt`, they passed. On this repository's own logs and plan, with the clock
frozen, `forecast -Json` was byte-identical between the two implementations. The premise did not
fully hold:
- The dashboard's runner line needs `Get-RunnerFile` and `Get-RunnerState` of 3.14. Only those
  two were ported, into `src/phasekit/auto.py`, outside the blast radius.
- pwsh's `Sort-Object` is not stable above 16 items, and the forecast depends on how it orders
  ties. The port sorts with the same .NET algorithm.

`usage-cache.json` keeps its shape, and each implementation reads the other's. Details are in
`docs/port-notes.md`, 3.11.

### 3.12 Review, fix rounds and the arbiter

Tier: S.

**Problem.** The reviewer, the fix rounds and the arbiter exist only in pwsh.

**Change.** Port the review prompt, verdict parsing, the rejection message, several
reviewers, fix rounds, the arbiter (prompt, decision parsing, `decisions.md`) and `review`.
Reference: `Test-ReviewWanted`, `Get-FixRounds`, `Get-ReviewPrompt`, `ConvertFrom-ReviewVerdict`,
`Get-RejectionMessage`, `Get-ArbiterPrompt`, `ConvertFrom-ArbiterDecision`,
`Add-ArbiterDecision`, and in the CLI `Invoke-Review`, `Invoke-OneReview`, `Invoke-Arbiter`.
Reviewers and the arbiter stay read-only (invariant 7), with the agy rule, prompt note and
single resumption of 1.8.

**Blast radius.** `src/phasekit/review.py`, the CLI, `ported.txt` (`review`).

**Done when.** Every contract test marked `review` passes with `--impl python`, including
TAMPERED.

**As done (2026-11-23).** `review` is ported and wired. The 18 `test_review.py` tests that run
the reviewer on demand pass under `--impl python`, TAMPERED included. Every function the task
names is in `src/phasekit/review.py`, with `Resume-RefusedReadOnlyRun` for the single resumption
of 1.8. Compared with pwsh on the same inputs, the prompts, the parsers, the rejection message,
the fix rounds and `decisions.md` showed no difference once CRLF was folded to LF. The arbiter
was checked by hand against the fakes. The premise did not fully hold:
- Nine `test_auto_*` tests in `test_review.py` drive `auto`, and `test_arbiter.py` is marked
  `sequence`. As in 3.8 and 3.10, the nine are re-marked to also wait for `runs` and `sequence`.
- The fix-round loop and the arbiter step live inside `Invoke-Auto`. 3.14 wires them to these
  functions.

Details are in `docs/port-notes.md`, 3.12.

### 3.13 Single runs

Tier: S.

**Problem.** `run`, `reply`, `continue`, `finish` and `merge` exist only in pwsh.

**Change.** Port the run paths and merge. Reference, in the CLI: `Initialize-Run`,
`Get-CommonArgs`, `Invoke-Run`, `Show-RunResult`, `Invoke-Merge`, and the guard of 0.3.

**Blast radius.** `src/phasekit/run.py`, the CLI, `ported.txt` (`runs`).

**Done when.** Every contract test marked `runs` passes with `--impl python`.

**As done (2026-11-23).** `run`, `reply`, `continue`, `finish` and `merge` are ported and wired,
and so is the guard of 0.3, which also covers `auto`. With `runs` in `ported.txt`, 35 more
contract tests run under `--impl python`, and all pass. Every function the task names is in
`src/phasekit/run.py`, except `Get-CommonArgs`, which was ported with the prompt in 3.7. Compared
with pwsh through the same fakes, the output of every run path and of `merge` differed only in
known ways: the em dash, pwsh's error-record frame and the hook command. The guard was compared
by hand in a scratch clone, with the same refusal from both. The premise did not fully hold:
- Three `test_merge.py` tests drive `auto`. As in 3.8, 3.10 and 3.12, they are re-marked to also
  wait for `sequence`.
- `-Detach` stays unported: it belongs to 3.15.

Details are in `docs/port-notes.md`, 3.13.

### 3.14 The sequence

Tier: H.

**Problem.** `auto` exists only in pwsh.

**Change.** Port `auto`: runner marks, the journal, stop notes, dead sessions, transient
failures, orphaned work, the limitFallback loop, the review loop and the arbiter hand-off.
Reference: `Invoke-Auto` (in `legacy/pwsh/bin/phasekit.ps1`), `Get-RunnerFile`, `Set-RunnerMark`,
`Clear-RunnerMark`, `Get-RunnerState`, `Open-AutoJournal`, `Close-AutoJournal`,
`Get-AutoJournalFile`, `Write-AutoProgress`, `Test-DeadSession`, `Test-TransientFailure`,
`Get-OrphanedWork`, `Test-UnfinishedWorkStop`.

**Blast radius.** `src/phasekit/auto.py`, the CLI, `ported.txt` (`sequence`).

**Done when.** Every contract test marked `sequence` passes with `--impl python`.

**As done (2026-11-23).** `auto` is ported and wired. With `sequence` in `ported.txt`, 78 more
contract tests run under `--impl python` (308 in all), and all pass. Every function the task names
is in `src/phasekit/auto.py`, and so are `Test-NativeCommand`, `Get-RunFailureStop` and
`Get-RunErrorWait`, which `Invoke-Auto` calls. Compared with pwsh through the same fakes, for a
target that lands, a failing gate and a fix round, the output, the journal and the notes differed
only in the hook command. The premise did not fully hold:
- 49 tests marked `sequence` are also marked `resilience`, so they wait for 3.15. Run by hand with
  `resilience` listed, all 15 of `test_auto.py` passed. Of the other 34, 22 passed and 12 stopped
  on `pause`, `resume` or `-Detach`, which 3.15 ports.
- `steps` and `plan` are wired here too. Their tests are marked `sequence`, and they draw with the
  renderers of 3.3 from the dashboard frame of 3.11.

Details are in `docs/port-notes.md`, 3.14.

### 3.15 Pause, resume, watchdog, detach, resume-at-logon

Tier: H.

**Problem.** Keeping a sequence alive across terminals, crashes and reboots exists only in pwsh.

**Change.** Port pause and resume, the watchdog, process-tree stop, `-Detach`, and
resume-at-logon on Windows Task Scheduler, launchd on macOS and systemd user units on Linux.
Reference: `Get-PauseFile`, `Get-PauseState`, `Set-PauseState`, `Get-WatchdogFile`,
`Invoke-WatchdogCheck`, `Get-ProcessCommandLine`, `Split-CommandLineArgs`, `Stop-ProcessTree`,
`legacy/pwsh/tools/watchdog.ps1`, `legacy/pwsh/tools/resume-at-logon.ps1`, and in the CLI `Start-Detached`,
`Invoke-Pause`, `Invoke-Resume`.

**Blast radius.** `src/phasekit/resilience.py`, the CLI, `ported.txt` (`resilience`).

**Done when.** Every contract test marked `resilience` passes with `--impl python`. Scheduler
registration is tested through a dry-run that prints what would be registered, never by
registering a real task.

**As done (2026-11-23).** Pause, resume, `-Detach`, the watchdog and resume-at-logon are
ported, in `src/phasekit/resilience.py`, and `pause`, `resume` and `-Detach` are wired. With
`resilience` in `ported.txt`, 56 more contract tests run under `--impl python` (364 in all), and
all pass except one: the git-lock removal skips, as it does under pwsh. The 56 are the 49 that
3.14 left waiting and 7 new ones. Every function the task names is ported. `Stop-ProcessTree`
was already in `agent.py`, from the stall guard. The premise did not fully hold:
- The scripts are not `phasekit` commands, and an installed package has no `tools/`. They run
  as `python -m phasekit.resilience watchdog|resume-at-logon`, with the scripts' parameters plus
  `-DryRun` and `-Platform`. The contract's watchdog tests now run the watchdog of the
  implementation under test.
- Registration is tested through `-DryRun` only, never by registering a real task. pwsh's
  scripts have no dry run, so the 7 new tests in `test_resilience.py` run under `--impl python`
  only. resume-at-logon registers through Task Scheduler (`schtasks /XML`), a launchd agent and a
  systemd user unit. The watchdog registers on Windows only and prints the cron line elsewhere,
  as its script does.
- The watchdog's restart bug of 2.6 is reproduced, not fixed (rule 5).
- On Windows, a detached runner is started through the base interpreter, with
  `__PYVENV_LAUNCHER__` set. A virtual environment's `python.exe` would otherwise make it two
  processes, and the printed pid would not be the runner's.

Details are in `docs/port-notes.md`, 3.15.

### 3.16 draft, init

Tier: M.

**Problem.** `draft` and `init` and the templates they ship exist only in pwsh.

**Change.** Port `draft` and `init`, and ship `templates/` as package data. Reference, in the
CLI: `Invoke-Init`, `Invoke-Draft`, and `templates/`.

**Blast radius.** `src/phasekit/scaffold.py`, package data, the CLI, `ported.txt` (`draft`).

**Done when (and Phase 3 is done when).** `ported.txt` lists every area. The full contract
suite is green with `--impl python` locally and is in CI for Python 3.10 and 3.13 on the three
operating systems. mypy --strict and ruff are clean.

## 8. Phase 4 — Switch-over

### 4.1 State hand-over between implementations

**Problem.** Invariant 4 promises that a project can switch implementation mid-sequence. Nothing
tests it.

**Change.** Add contract tests that start a sequence with one implementation, stop it in each
interesting state, and continue it with the other. The states are: mid-target, waiting out a
limit, paused, and stopped with a question. Repeat in both directions.

**Blast radius.** New contract tests.

**Done when.** Every combination is green (invariant 4).

Deviation: one combination was red, and its fix reaches past the tests. `phasekit resume`
started its own executable with the paused runner's arguments, so a pause written under one
implementation could not be resumed under the other: Python ran `python -NoProfile -File
...\phasekit.ps1 auto`, pwsh ran `pwsh -m phasekit auto`, and nothing started. Both resumes
now recognise a runner of the other implementation and start their own with its phasekit
arguments (`Get-ResumeArguments`, `resume_arguments`); a runner of their own is relaunched as
before. The tests are in `tests/contract/test_handover.py`; the decisions are in
`docs/port-notes.md` (4.1).

### 4.3 Packaging and release automation

Follows D3 (§3).

**Problem.** The package cannot be installed with one command, and nothing builds it.

**Change.**
- Build metadata, with the name D3 chose.
- Install docs for `uvx phasekit`, `pipx install phasekit` and `pip install --user phasekit`.
- A GitHub Actions workflow that builds and uploads with trusted publishing **only on a tag**
  matching `v*`.
- A CI job that installs the built wheel in a clean venv and runs `phasekit version` and
  `phasekit lint` on a fresh `phasekit init`.
- Do not tag (rule 8).

**Blast radius.** pyproject.toml, docs, two workflows.

**Done when.** Locally, the wheel builds, installs in a clean venv and runs `phasekit version`,
and `phasekit init` then `phasekit lint`. The publish workflow is ready but has never run.

Deviation: the blast radius grows by one script and one guide. The clean-venv check is
`tools/wheel-smoke.py`, so that the CI job (`package` in `tests.yml`), the publish workflow and
a local run do the same thing; `phasekit lint` on a fresh `init` must give the verdict
`tests/contract/test_smoke.py` pins (exit 1, the template's placeholder gate). The owner's
release steps are in `docs/releasing.md`. The wheel also carries `docs/method.md` and
`docs/writing-a-plan.md`, which `phasekit draft` sends its agent to, and the sdist lists what
it holds. Decisions in `docs/port-notes.md` (4.3).

### 4.4 pwsh becomes the legacy version

Follows D4 (§3).

**Problem.** Two implementations of equal standing confuse users and double the maintenance.

**Change.** Do what D4 says. By default, `legacy/pwsh/bin/phasekit.ps1` keeps working and prints a one-line
note pointing to the Python install. The README installs Python first. The pwsh section moves to
`docs/legacy-pwsh.md`. Bump to 2.0.0 in both implementations and the changelog.

**Blast radius.** README, docs, both version constants, the changelog.

**Done when.** The README top shows only the Python install. Both implementations report their
version. The suite and the contract are green.

Deviation: the blast radius grows by the tests, the test runner and two release files. The
note goes to stderr, and `PHASEKIT_NO_LEGACY_NOTE` hides it: `legacy/pwsh/tools/run-tests.ps1` and the
contract harness set it, because the note is pwsh's alone, and `legacy/pwsh/tests/version.tests.ps1` plus
one contract test (`test_inspect.py`) check it, the three version constants and the
changelog entry. `uv.lock`, `docs/releasing.md`, `.github/workflows/publish.yml` and
`tests/README.md` follow the new version and the switch. D4's "frozen at 1.x" is read as the
feature set: the version number stays shared, as the task says. `templates/DRAFT.md` still
names `legacy/pwsh/bin/phasekit.ps1`, which a PyPI install lacks (4.3); changing it changes both
implementations' draft prompt, so it is left open. Decisions in `docs/port-notes.md` (4.4).

### 4.6 Smaller and simpler: remove dead code from the Python version

**Problem.** The pwsh version grew to about 8,900 lines, and the port copies it faithfully,
odd corners included (rule 5). Code that nothing reaches still has to be read and maintained.

**Change.** Now that the port is done and the contract pins every behaviour:
- measure which Python code the full contract suite reaches with coverage.py (a dev tool,
  https://coverage.readthedocs.io), and list unused code with vulture (a dev tool,
  https://github.com/jendrikseipp/vulture; `--min-confidence 100` reports only code that is
  certainly unused, lower values need checking by hand);
- remove code that is both unreached by the contract and reported unused, and record each
  removal in `docs/port-notes.md`. Features stay: removing a command or a config key is not
  this task;
- turn on ruff's McCabe complexity rule C901 (`lint.mccabe.max-complexity`,
  https://docs.astral.sh/ruff/rules/complex-structure/) at a threshold the code meets after the
  cleanup, and split the functions above it.

**Blast radius.** `src/phasekit/`, `pyproject.toml`, `docs/port-notes.md`.

**Done when.** The contract suite is green with `--impl python` with the same number of tests as
before. ruff (C901 included) and mypy --strict are clean. The report gives line counts and
coverage before and after.

### 4.7 Acceptance: the final version works, and every weakness is fixed

**Problem.** The owner's priority is that the final version works and that every weakness
measured on 2026-11-17/19 is fixed in it, not only in the pwsh version where 1.7–1.17 fixed
them. Each task checked its own part; nothing has checked the whole at the end.

**Change.** Verify the final state of the repository end to end, as an independent check: do
not trust the ledger, earlier reports or the commit messages. Run everything yourself and
write `docs/acceptance-2.0.md` with, for every row, the exact command, its observed result and
its date:
1. **Every gate**, from a clean clone of this repository's main in a temporary directory: the
   pwsh suite, the contract suite with `--impl pwsh` and `--impl python` (with
   `tests/contract/ported.txt` listing every area), ruff (C901 included) and mypy --strict.
2. **The package as a user gets it**: build the wheel, install it in a fresh venv, and run
   `phasekit version`, `phasekit init`, `phasekit lint`, `phasekit doctor` and a `-DryRun` of
   one target there.
3. **A whole sequence with the Python implementation**: in a throwaway repository with the fake
   CLIs, a three-task plan run by `python -m phasekit auto`, with one review rejection and its
   fix round, one usage-limit wait shortened by env var, and one agy refusal resumed. Show
   three merged branches, the ticked ledger and the journal.
4. **Every weakness, one row each, in both implementations**, each proven by a named test that
   fails if the fix is removed (check it: revert the fix in a scratch copy, see the test fail,
   restore):
   - the duplicate `### <id>` heading is a lint error (1.10), and missing references warn;
   - the agy read-only rule allows the measured read-only git chains and refuses
     `git log --oneline -1; Get-Date -Format yyyy` and pipes (1.8);
   - an agy reviewer refused a command is resumed once and its verdict counts (1.8);
   - `doctor` reports a missing agy model and a logged-out account, and `auto` refuses to start
     on an error (1.9);
   - the test suites run in parallel: the serial and the parallel wall times of the pwsh suite,
     and of the contract suite, measured now (1.7);
   - a prompt longer than the Windows command-line limit reaches both fake CLIs intact, and a
     reviewer that fails to start does not erase another reviewer's verdict (1.11);
   - the dashboard shows both allowance windows per account from the latest exact reading
     (1.12);
   - a silent agent is stopped by the stall guard and the runner, started with `-Detach`,
     carries on with a working console instead of stopping with "could not start" (1.13);
   - a fallback CLI whose login is gone is skipped with a notice and the run goes on, an agy
     quota with a reset time waits until that time, the runner never stays silent, and a
     wait on a spent account ends when another account becomes usable (1.14);
   - an agent compacted twice with no change to the files is resumed with a higher ceiling and
     a nudge, then given a fresh conversation, and after every compaction it is shown its
     notes (1.15);
   - a passing error mid-run resumes the same conversation, leaves no orphan agent, and only
     a third error stops, with the stack trace in the log (1.16);
   - a change outside a gate's `paths` merges with that gate skipped, and the shipped prompt
     asks for the full gates once per task (1.17);
   - the Python code is the cleaned-up one of 4.6: line count and coverage.
5. **Invariants**: one row per invariant of §2 with the test or guard that holds it.

If a check fails, fix the cause in this task (rule 6), re-run the whole list, and say in the
report what was wrong. The task is done only when every row is green.

**Blast radius.** `docs/acceptance-2.0.md`, and whatever a failing check forces to be fixed.

**Done when.** `docs/acceptance-2.0.md` exists, every row is green with its command and output,
and the gates are green. The final report says, in one line, "ready to publish" and lists what
D7's publishing step will push.

**As done (2026-11-24).** Every row of `docs/acceptance-2.0.md` is green. No product code
changed; what the check forced was in the tests.
- Rows 1.8 (the measured commands), 1.11, 1.12 and two parts of 1.14 had pwsh-suite tests only:
  seven contract tests now pin them under both implementations.
- No contract test walked more than one target, and the fake claude could not: the Python
  fake now gives every target but A.1 its own file and ledger box on its branch, and
  `test_a_sequence_of_three_targets_merges_each_in_turn` runs three.
- Three tests were tightened after a reverted fix or an idle machine got past them: the two
  `-Detach` follow tests (the run now outlasts the 3-second start check), the 1.13 stall test
  (the resume must come before the hang would have ended) and a 1.16 orphan test (pwsh waited
  out the unstopped agent; `outlasted.txt` must stay empty).
Deviation: no env var shortens a usage-limit wait (both implementations wait for the announced
reset or `waitMinutes`), so the sequence of row 3 ends its wait with `phasekit account b`, as
the contract does. The contract's serial time is measured for `--impl python` only.
Review, fix round 1: the first serial runs of 1.7 shared the machine and the contract's had a
failure (the `-Detach` test fixed above) that was not run again, and the revert of 1.11 had
not run one of the added tests. Both are redone: the serial runs one file at a time on a quiet
machine, resumable (the agent's sessions ended twice under a whole-suite serial run), and the
1.11 revert with both tests.
Runner's gates, fix round 1: they failed on a laptop on battery, crossing into energy saver
(30% on this machine), on the lessons lock's 10 s, the `-Detach` follower's 60 s and a pause
test; each passed alone, more timing bounds failed the same way under load on energy saver,
and the code involved is not this task's. Two more runs of the gates each had one such failure
(`stall.tests.ps1` with the machine loaded by other programs; the mixed lessons writers after a
sleep, on battery), and each test passed alone. Fix round 2: the runner's gates failed once more
on energy saver (the talking-agent stall test, at about 10% battery); it passed alone and under
CPU and disk load on mains. Recorded in row 1 and under "Noticed, not acted on" in
`docs/acceptance-2.0.md`; no bound was loosened.

## 11. What this will cost, roughly

These are guesses, from TabDeclutter's pace (47 tasks in a little over two weeks with waits, on
two Claude accounts):

- **Phases 0–1:** 4 tasks done, and 11 fixes (1.7–1.17), about a day and a half.
- **Phase 2:** 8 tasks, 3–5 days. The test writing is careful but mechanical.
- **Phase 3:** 16 tasks, 1–2 weeks. Five of them are at hard tier and use the most quota.
- **Phase 4:** 4 tasks, 1–2 days.

The real cost is quota, not money. TabDeclutter finished on 2026-11-17, so this plan no longer
shares the quota with it.

## 12. Progress ledger

Ticked only when the commit exists.

- [x] 0.1 One test runner for CI and the gates
- [x] 0.2 A version number, a changelog, phasekit version
- [x] 0.3 Refuse to run a sequence on the installation itself
- [x] 1.1 What the providers' terms actually say
- [x] 2.1 Fake CLIs in Python
- [x] 2.2 The contract harness
- [x] 2.3 Contract: plan and inspection commands
- [x] 2.4 Contract: runs and sequences
- [x] 2.5 Contract: limits, accounts, models
- [x] 2.6 Contract: resilience
- [x] 2.7 Contract: rendering
- [x] 2.8 Contract: lessons and draft
- [x] 3.1 Package skeleton
- [x] 3.2 Config
- [x] 3.3 Plan
- [x] 3.4 Git layer
- [x] 3.5 Gates
- [x] 3.6 Lessons store
- [x] 3.7 Prompt building
- [x] 3.8 Models
- [x] 3.9 Agent invocation and streams
- [x] 3.10 Limits and accounts
- [x] 3.11 Usage and forecast
- [x] 3.12 Review, fix rounds and the arbiter
- [x] 3.13 Single runs
- [x] 3.14 The sequence
- [x] 3.15 Pause, resume, watchdog, detach, resume-at-logon
- [x] 3.16 draft, init
- [x] 4.1 State hand-over between implementations
- [x] 4.3 Packaging and release automation
- [x] 4.4 pwsh becomes the legacy version
- [x] 1.7 Run the test files in parallel
- [x] 1.8 Read-only Antigravity runs that a refused command cannot break
- [x] 1.9 Check everything a sequence needs before it starts: phasekit doctor
- [x] 1.10 Lint: duplicate task headings and references that do not exist
- [x] 1.11 Long prompts, and one failed reviewer does not erase the others
- [x] 1.12 Read both allowance windows from every reading
- [x] 1.13 The stall guard stops the agent, not the runner's own console
- [x] 1.14 A fallback CLI whose login is gone never stalls the run
- [x] 1.15 An agent that loops on compaction is noticed and set back to work
- [x] 1.16 A passing error mid-run resumes the conversation instead of stopping the sequence
- [x] 1.17 Faster tasks: gates run once, and a gate skips what a change cannot affect
- [x] 4.6 Smaller and simpler: remove dead code from the Python version
- [x] 4.7 Acceptance: the final version works, and every weakness is fixed

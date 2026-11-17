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
next. It is tested on Windows, Linux and macOS in CI. What it does not have yet is users.

Three things stand between it and users, in this order:

1. **Trust.** It runs agents with every permission turned on, and it advertises switching
   accounts when a usage limit hits. The first question a stranger asks is whether it is safe and
   whether it is allowed. Both need an honest, written answer before anyone is invited to look.
2. **First impression.** It is PowerShell, and the README is long. A developer on macOS or Linux
   decides in thirty seconds, and "install PowerShell first" loses most of them. pwsh works,
   and CI proves it, but that does not change the first impression.
3. **The story.** "A tool that runs agents in a loop" is a crowded category: Ralph loops, the
   official `ralph-loop` plugin, Claude Code's own longer autonomy. "My laptop built a browser
   extension by itself, and then phasekit rewrote itself in Python by itself" is not crowded.

The strategy follows from that. **Do not compete on "it loops".** Claude Code keeps getting
better at working long on its own, so that part of phasekit's value shrinks every release.
Compete on what a loop does not give you:

- a plan of tasks with one branch and one commit each, so every change can be reviewed;
- gates that decide "done", not the agent;
- an independent reviewer and fix rounds on a stronger model;
- surviving usage limits, with a forecast of when the work ends;
- lessons that are scored, verified and carried forward;
- several model families on one plan.

The order of the phases:

- **Phase 0** makes the ground safe to build on.
- **Phase 1** fixes trust and first impression on the current version. This alone is enough to
  launch.
- **Phases 2 to 4** are the Python port, done by phasekit on itself, with a behaviour contract
  as the definition of done.
- **Phase 5** is the launch. It is deferred (D6): no launch for now.
- **Phase 6** is a backlog to validate with real users, not to build blind.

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
| plan lint | `pwsh -NoProfile -File bin/phasekit.ps1 lint` | 0 errors | now |
| pwsh suite | `pwsh -NoProfile -File tools/run-tests.ps1` | exit 0, every `tests/*.tests.ps1` passes | [0.1] |
| contract (pwsh) | `uv run --extra dev python -m pytest -q tests/contract --impl pwsh` | 0 failed | [2.2] |
| contract (python) | `uv run --extra dev python -m pytest -q tests/contract --impl python` (runs only the areas listed in `tests/contract/ported.txt`) | 0 failed | [3.1] |
| python static | `uv run --extra dev ruff check .; if ($LASTEXITCODE -eq 0) { uv run --extra dev mypy }` | 0 errors | [3.1] |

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
6. **If a task turns out to be wrong or impossible, stop and report.** Do not improvise a
   different task.
7. **Tick the ledger only after the commit exists.**
8. **No push, no tag, no release, no PyPI upload, no post** unless the owner asks for that
   specific action. The tasks prepare these. The owner presses the button.
9. **A decision gate is the owner's.** A task whose section says "Waits on: Dn" reads §3
   first. If Dn has no recorded answer there, the task changes nothing and stops with the
   question, its recommendation and the reason. No agent and no arbiter answers a decision
   gate.

### Session protocol

The standard phasekit protocol applies: one target per session. It starts by verifying that the
previous target actually landed, ends with a report of what was committed, and ends with a
LESSONS block when something was learned.

### Audit corrections (2026-11-17)

The plan was checked against commit `5de7034` of the repository before the first run:

- `lib/PhaseKit.ps1` has 5,877 lines and 150 functions, `bin/phasekit.ps1` 2,694, `tools/`
  348: about 8,900 lines, not 7,500. The README has 1,049 lines, not about 980.
- The run, merge, review, arbiter, auto, status, logs, dashboard, spend, forecast, pause,
  resume, lint, draft, lessons and account commands live in `bin/phasekit.ps1`
  (`Invoke-*`, `Show-*`, `Watch-Logs`), not in the library. The port tasks name them.
- `switchAccounts` is a built-in setting (`Select-FreeAccount`), not an owner's script.
- The arbiter (`arbiter`, `arbiterModel`, `arbiterEffort`, `decisions.md`) and the commands
  `finish`, `check`, `merge` and `gates` were missing from the contract and the port. They are
  now in 2.3, 2.4, 3.12 and 3.13.
- `tests/README.md` does not exist yet; 2.1 creates it.
- ruff is not installed on the owner's machine and the Docker daemon is not running; the
  Python gates use `uv run`, and the sandbox image is built in CI only (1.3).
- TabDeclutter finished (47/47, `status=finished`) on 2026-11-17 and is public, so 1.6 no
  longer waits.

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
5. **Tests never spend real quota.** Every test drives the fake CLIs. Checks against the real
   `claude` and `agy` CLIs live in an opt-in smoke script that is never a gate. Why: CI has no
   account, and a gate that costs money gets skipped.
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

These are product and policy choices. No task guesses them. A task that depends on one waits
for it, and its section says so (rule 9). The recommendation comes first.

| Id | Question | Recommendation | Blocks |
|---|---|---|---|
| D1 | After reading the terms collected in 1.1: keep account switching (`account`, `switchAccounts`) and `limitFallback` as they are, keep them with a clear note, or remove or narrow them? | Decide only on the quoted clauses. If the terms are clear against it or ambiguous, stop *advertising* "switch account to skip the wait": keep `account` for people who legitimately have more than one account (work and personal), with a note that the user is responsible for their provider's terms. | 1.2 |
| D2 | Port to Python at all? | Yes, after Phase 1 and after TabDeclutter finishes (shared quota). Python ≥ 3.10, standard library only. | Phase 3 onward |
| D3 | The package name on PyPI, and who publishes it. | `phasekit` if free (it was on 2026-11-17), else `phasekit-cli`. Trusted publishing from GitHub Actions, triggered only by a tag the owner pushes. | 4.3 |
| D4 | What happens to the pwsh version after 2.0? | Frozen at 1.x: fixes for real bugs only, for six months, then archived in a `legacy/pwsh` folder. | 4.4 |
| D5 | Publish this plan's own files (PLAN.md, phasekit.json, the logs summary) in the public repo? | Yes, under `examples/self-port/`, after the port. It is the best proof the tool works, and it shows the method. | 4.5 |
| D6 | When and where to launch. | Reddit first (r/ClaudeAI, r/ClaudeCode: read each subreddit's self-promotion rules), then a Show HN a week later, Tuesday to Thursday around 15:00–16:00 Italian time. The owner posts and answers himself. | the launch kit (§9) |
| D7 | Linux and macOS are only tested by CI, which runs on push. May the finished work be pushed so CI checks it? | The owner pushes main himself at the end of each phase (or asks Claude to), and the next phase waits for a green CI only if he says so. | — (informs 0.1, 2.2, 3.1, 4.3) |

**Answers.** A decision is answered when its line below says something other than "not
answered yet". Each answer is written in English with its date.

- D1: not answered yet (asked after 1.1, on the quoted terms)
- D2 (2026-11-17): Yes. Port to Python after Phase 1, Python ≥ 3.10, standard library only.
- D3 (2026-11-17): The PyPI name is `phasekit`. Trusted publishing from GitHub Actions,
  triggered only by a `v*` tag the owner pushes himself.
- D4 (2026-11-17): The pwsh version is frozen at 1.x after 2.0: fixes for real bugs only,
  for six months, then archived in a `legacy/pwsh` folder. It keeps working meanwhile.
- D5 (2026-11-17): Yes. Publish this plan's executed files and a summary under
  `examples/self-port/` after the port.
- D6 (2026-11-17): No launch for now. The launch kit (§9) is deferred and is not a task of
  this sequence; it comes back only if the owner asks.
- D7 (2026-11-17): No agent pushes. At the end of each phase the owner is reminded, and main
  is pushed (by him, or by Claude in an interactive session at his explicit request) so CI
  checks Linux and macOS. The sequence does not wait for CI.

## 4. Phase 0 — Safe ground

**Why this phase exists:** to make the repository safe to run phasekit on before any work
starts. That means one way to run all tests, a version number, and a guard against running on
the live installation.

### 0.1 One test runner for CI and the gates

**Problem.** The test loop exists only inline in `.github/workflows/tests.yml` (the step "Run
every test file"). A gate cannot call it, and a local run differs from CI.

**Change.** Add `tools/run-tests.ps1`. It runs every `tests/*.tests.ps1`, sorted by name, in
its own `pwsh -NoProfile` process, prints `ok`/`FAIL` per file, prints a final summary, and exits
1 if any file failed. Under GitHub Actions (`$env:GITHUB_ACTIONS`) it keeps the `::group::` and
`::error::` annotations the inline loop prints today. Make CI call it instead of the inline loop.
Add it to `phasekit.json` as the "pwsh suite" gate, and mark it "now" in §1 "The gates".

**Blast radius.** CI workflow, a new file, phasekit.json, PLAN.md §1.

**Done when.** `pwsh -NoProfile -File tools/run-tests.ps1` exits 0 locally and lists all 20
test files. Breaking one assertion in a scratch copy makes the script exit 1 and name the file
(checked, then reverted). The workflow calls the script on the three operating systems.

### 0.2 A version number, a changelog, `phasekit version`

**Problem.** phasekit has no version. A bug report cannot say which phasekit it ran on, and a
launch needs a "1.0".

**Change.**
- Add `$script:PhaseKitVersion = '1.0.0'` to `lib/PhaseKit.ps1`.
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
own `bin/phasekit.ps1`: it is refused. The same test from a separate clone proceeds. The suite
is green.

## 5. Phase 1 — Ready to be seen (still pwsh)

**Why this phase exists:** to answer, before launch, the two questions every stranger asks: is
it safe, and is it allowed. And to make the first thirty seconds on the README work. After this
phase the project can be launched as it is, even if the port never happens.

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

### 1.2 Apply the owner's answer to D1

**Waits on:** D1 (rule 9). If §3 has no answer for D1, change nothing and stop with the table
from `docs/terms.md` and the question D1.

**Problem.** The docs and help describe account switching and `limitFallback` without saying
what the providers' terms allow, and D1 may narrow them.

**Change.** Do exactly what D1 says to the README, `docs/troubleshooting.md`, the command help
and, if D1 says so, the code. Link `docs/terms.md` from the README section on accounts and
quotas. Wherever these features are described, state that the user is responsible for their
provider's terms.

**Blast radius.** The docs. Code only if D1 narrows a feature, in which case the tests of that
feature change in the same commit.

**Done when.** No sentence in the repository contradicts D1 (check with
`grep -ri "account" README.md docs`). The suite is green.

### 1.3 A safety page, and a safety section in the README

**Problem.** Agents run with `--dangerously-skip-permissions`, on both `claude` and `agy`. The
README does not say plainly what an agent can do to the machine, and what a user should do about
it.

**Change.** Write `docs/safety.md`:
- what permissions each backend gets and why unattended runs need them, and what `strictMcp`
  removes;
- what an agent can therefore do: read and write anything the user can, run any command, use
  the network;
- the recommended isolation, from simplest to strongest:
  - a dedicated clone with no secrets in it;
  - no credentials in the environment the runner starts from;
  - a separate OS user;
  - a container or devcontainer. Include a minimal `Dockerfile` and `devcontainer.json`
    example in `examples/sandbox/` that starts and runs `phasekit version`;
- what the gates and the reviewer catch, and what they do not catch: they check the result,
  not side effects outside the repository;
- the default that no paid credits are used (invariant 6).

Add a short "Safety" section to the README (at most 12 lines) linking to it. Add a CI job, on
ubuntu only and separate from the test job, that builds the image and runs `phasekit version`
in it.

**Blast radius.** Docs, an examples folder, one CI job. No behaviour change.

**Done when.** The page exists. The README links it from the top section. The CI job is in the
workflow. If a Docker daemon is reachable locally the image is built and run once; if not, the
report says so (the daemon is not a gate).

### 1.4 The first thirty seconds of the README

**Problem.** The README is 1,049 lines. A visitor has to scroll a long way to learn what
phasekit is, whether it fits them, and how to install it.

**Change.** Restructure. **Move content, do not delete it.** The top of the README, at most 70
lines, has:
- the one-sentence pitch;
- the dashboard image;
- "Who it is for / who it is not for";
- install, three lines per OS (pwsh install included);
- a 5-line quickstart;
- a "Compared with a Ralph loop" table: plan vs prompt, a branch and commit per task, gates
  decide done, review and fix rounds, limits and forecast, lessons, several models;
- honest limitations: PowerShell today, needs a Claude Code or Antigravity subscription, agents
  run with full permissions, one target at a time;
- links to Safety and Terms.

Move the long sections into `docs/` pages (unattended sequences, forecast, configuration,
models, review and arbiter, lessons), each linked from a short README summary. Keep Sources and
Related projects in the README. Update the "Related projects" entry for Ralph: point to the
official `ralph-loop` plugin and describe it fairly, with its official URL.

Add `tools/check-links.ps1`, which verifies every relative link and anchor in README.md and
docs/*.md, exits 1 naming each broken one, and runs in CI and as a gate in `phasekit.json`
("links").

**Blast radius.** README, docs, a new tool, CI, phasekit.json.

**Done when.** The README is at most 350 lines and its top section at most 70. The link checker
passes locally and is in CI and the gates. Every moved section is reachable in one click from
the README.

### 1.5 Try it without an account: `phasekit demo`

**Problem.** Seeing phasekit work today needs a subscription, a plan and hours. Most visitors
will not get that far.

**Change.** Add `phasekit demo`. It:
1. creates a throwaway git repository in a temporary folder, with a three-task plan (a tiny
   CLI that adds and lists notes), real gates (a test script), and the fake claude from
   `tests/fake-claude` on PATH, set to make the edits each task asks for;
2. runs `auto` there with the dashboard and `logs -Follow` output interleaved;
3. shows a branch per task, the merges, one review rejection followed by a fix round, and a
   simulated usage-limit wait shortened to 10 seconds;
4. finishes in under two minutes and prints where the repository is so the user can inspect
   `git log`.

The fake claude may need a "scripted edits" mode, which this task adds (env var
`PK_CLAUDE_SCRIPT`, a JSON file of edits per prompt). It must not change the fake's current
behaviour for the existing tests.

**Blast radius.** A new command, the fake CLI, a new templates folder for the demo plan.

**Done when.** A test runs `phasekit demo` with a 0-second wait and checks for 3 merged
branches and one fix round; it is part of the suite, so it runs on the three operating systems
in CI. It spends nothing.

### 1.6 The TabDeclutter case study

**Problem.** The claim "phasekit built a browser extension unattended" has no published
evidence. TabDeclutter finished (47/47, `status=finished`, 2026-11-17) and is public at
https://github.com/RobertoReale/TabDeclutter.

**Change.** Write `docs/case-study-tabdeclutter.md` from that project's own records, read-only
from `../TabDeclutter`: the ledger, `git log`, `.phasekit/logs`, `phasekit spend`,
`phasekit forecast`, `auto-progress.log`, `lessons.json`, `decisions.md`, the review logs.
Cover:
- tasks, wall time, active agent time vs waiting time;
- weighted spend per task, and the most expensive targets and why;
- every stop, its cause, and how it was answered (by the owner or the arbiter);
- fix rounds used, and what the reviewers caught (with links to commits);
- lessons recorded and how often they were confirmed.

**Every number comes from a command or a file named next to it.** Include what went wrong, not
only what went right. Link the public repository. Never write into `../TabDeclutter`.

**Blast radius.** One doc, plus a link from the README top.

**Done when.** Every figure has its source next to it. The page states the phasekit version
used. `git -C ../TabDeclutter status --porcelain` is unchanged by the task.

## 6. Phase 2 — The behaviour contract (language-neutral)

**Why this phase exists:** to make the port checkable. Today's tests dot-source the pwsh library
and call its functions, so they cannot test another language. This phase writes a black-box
suite: it drives the `phasekit` command, with the fake CLIs, and checks only what a user or a
project can observe (exit codes, stdout, files, git state). It must pass against the pwsh
implementation before any Python is written. Every task in this phase lists, in its commit
message, the pwsh tests it mirrors.

### 2.1 Fake CLIs in Python

**Problem.** The fakes (`tests/fake-claude/claude.ps1`, `tests/fake-agy/agy.ps1`) are pwsh
scripts. A contract that must also run where pwsh is not the implementation needs fakes that
do not depend on it.

**Change.** Port them to `tests/fakes/claude.py` and `tests/fakes/agy.py`. Keep the same
environment variables (`PK_FAKE_DIR`, `PK_REVIEWS`, `PK_FIX_AT`, `PK_TAMPER`, `PK_ASK`,
`PK_ASK_ON_FIX`, `PK_ARBITER`, `PK_CLAUDE_LIMIT`, `PK_CLAUDE_LIMIT_ACCOUNTS`,
`PK_CLAUDE_LIMIT_KINDS`, `PK_CLAUDE_AUTH_ACCOUNTS`, `PK_AGY_LIMIT`, `PK_AGY_REVIEWS`, and any
added by 1.5), the same kinds (run, resume, review, arbiter, fresh), the same recorded files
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
    selects the command: `pwsh -NoProfile -File bin/phasekit.ps1` or `python -m phasekit`;
  - the fake CLIs from 2.1 on PATH for every call, and a guard that fails any test which would
    reach a real `claude` or `agy` (invariant 5);
  - helpers to read the state files of invariant 4.
- Areas: every contract test carries `@pytest.mark.area(...)` with every port area it needs
  (config, plan, git, gates, lessons, prompt, models, streams, limits, forecast, review, runs,
  sequence, resilience, draft — the areas of Phase 3). With `--impl python`, a test runs only
  when all its areas are listed in `tests/contract/ported.txt`; the others are deselected, and
  an empty selection counts as green.
- `tests/contract/ported.txt`, one area per line. It is empty for now.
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
`Test-PlanLint`), `steps`, `status`, `check`, `models`, `version`, `help`, `-DryRun` prompt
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
  reviewers;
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

**Problem.** `tests/resilience.tests.ps1` (741 lines) holds the scenarios that keep a
sequence alive unattended, all of them in-process.

**Change.** Contract tests for:
- `pause` and `resume`;
- the watchdog;
- dead sessions;
- transient failures;
- orphaned work and its prompt;
- stale git locks;
- `-Detach` with a follower that ends with the sequence;
- the stall guard (`stallMinutes`).

`tests/resilience.tests.ps1`, `pause.tests.ps1` and `stall.tests.ps1` are the inventory: every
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

**Waits on:** D2 (rule 9). Every task in this phase checks §3 first.

**Why this phase exists:** to produce `python -m phasekit` with the same behaviour, one area at
a time. An area is done when it is added to `tests/contract/ported.txt` and its contract tests
pass against Python (invariant 2; the three operating systems through CI, D7). Each task
names its pwsh source functions, which are the reference.

**Rules specific to this phase.**
- One area per task. If an area is too big for one session, the agent stops and proposes the
  split rather than committing half an area.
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

**Waits on:** D2. Tier: S.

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

**Waits on:** D2. Tier: M.

**Problem.** Nothing in Python reads `phasekit.json`.

**Change.** Port config discovery, loading, defaults and validation, with the same error
messages, and the `version` command. Reference: `Find-PhaseKitConfig`, `Get-PhaseKitConfig`,
`$script:PhaseKitVersion` (0.2).

**Blast radius.** `src/phasekit/config.py`, the CLI, `ported.txt` (`config`).

**Done when.** Every contract test marked `config` passes with `--impl python`.

### 3.3 Plan

**Waits on:** D2. Tier: S.

**Problem.** The plan, ledger and prompt readers exist only in pwsh.

**Change.** Port prompts, sections, ledger, outline, fingerprints, `lint`, `steps` and `plan`.
Reference: `Read-PhasePrompt`, `Get-PlanSectionText`, `Get-TextFingerprint`,
`Get-GatesFingerprint`, `Get-GateFingerprint`, `Get-LedgerLabels`, `Get-PlanOutline`,
`Test-PlanLint`, and in the CLI `Invoke-Lint`, `Write-LintFindings`, `Invoke-Steps`,
`Show-Steps`, `Get-StepMark`, `Split-Wrapped`.

**Blast radius.** `src/phasekit/plan.py`, the CLI, `ported.txt` (`plan`).

**Done when.** Every contract test marked `plan` (with its other areas ported) passes with
`--impl python`.

### 3.4 Git layer

**Waits on:** D2. Tier: S.

**Problem.** Branches, snapshots and merges exist only in pwsh.

**Change.** Port the main-branch detection, repository snapshots, the notes repository,
merge readiness, push retry, stale locks, `status` and `check`. Reference: `Get-MainBranch`,
`New-RepoSnapshot`, `Get-NotesRepo`, `Test-PhaseReady`, `Invoke-GitPushWithRetry`,
`Remove-StaleGitLock`, `Test-TargetDone`, and in the CLI `Invoke-Status`,
`Assert-CleanTreeAndBranch`, `Restore-PhaseBranch`.

**Blast radius.** `src/phasekit/git.py`, the CLI, `ported.txt` (`git`).

**Done when.** Every contract test marked `git` passes with `--impl python`.

### 3.5 Gates

**Waits on:** D2. Tier: S.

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

**Waits on:** D2. Tier: S.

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

**Waits on:** D2. Tier: S.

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

**Waits on:** D2. Tier: S.

**Problem.** Backend choice, model specs and tiers exist only in pwsh.

**Change.** Port backends, the agy executable search and command translation (`--mode plan`
for read-only runs, `useG1Credits`), model specs, tiers, autoTier and `models`. Reference:
`Get-AgentBackend`, `Get-AgyExecutable`, `ConvertTo-AgentCommand`, `ConvertFrom-ModelSpec`,
`Get-TaskTier`, `Get-EntryTier`, `Get-TierSpec`, `Resolve-TargetModel`, `Format-ModelLabel`,
`Get-AutoSequence`, `ConvertTo-OptionalBool`.

**Blast radius.** `src/phasekit/models.py`, the CLI, `ported.txt` (`models`).

**Done when.** Every contract test marked `models` passes with `--impl python`, including the
recorded agy argv for a reviewer (invariant 7) and a run without credits (invariant 6).

### 3.9 Agent invocation and streams

**Waits on:** D2. Tier: H.

**Problem.** Launching the agent, reading its streams and rendering them exist only in pwsh.

**Change.** Port the process launch, stream-json and agy events, log files, last words, the
stall guard, stream rendering and `logs [-Follow] [-Full]`. Reference: `Invoke-Agent`,
`Start-StallGuard`, `Stop-StallGuard`, `Reset-StreamClock`, `Format-StreamBlock`,
`Write-StreamToolUse`, `Write-StreamToolResult`, `Write-StreamLine`, `Write-TargetSoFar`,
`Write-AgyStreamEvent`, `Get-AgyConversationId`, `Get-AgentLastWords`, `Add-LogLine`, and in the
CLI `New-LogPath`, `Write-LogHeader`, `Get-NewestLog`, `Watch-Logs`, `Invoke-Logs`.

**Blast radius.** `src/phasekit/agent.py`, `src/phasekit/streams.py`, the CLI, `ported.txt`
(`streams`).

**Done when.** Every contract test marked `streams` passes with `--impl python`, including the
golden files of 2.7.

### 3.10 Limits and accounts

**Waits on:** D2. Tier: H.

**Problem.** Usage-limit handling, accounts and notices exist only in pwsh.

**Change.** Port the limit signal, stop reasons, reset waits, waiting until a deadline, accounts
and the session copy, `switchAccounts`, notices (Windows toast, osascript, notify-send),
keep-awake and `account`. Reference: `Get-LimitSignal`, `Get-LastAttemptTail`,
`Get-StopReason`, `Get-ResetWaitMinutes`, `Wait-UntilDeadline`, `Get-AccountStateFile`,
`Get-AccountsHome`, `Get-ClaudeAccounts`, `Get-ChosenAccountName`, `Get-ActiveAccount`,
`Set-ActiveAccount`, `Copy-SessionToAccount`, `Get-AccountLimitsFile`, `Get-AccountLogin`,
`Read-AccountLimitRecords`, `Read-AccountLimits`, `Set-AccountLimited`, `Select-FreeAccount`,
`ConvertTo-AppleScriptLiteral`, `Send-PhaseKitNotice`, `Set-MachineAwake`,
`Invoke-AgentWithLimitRetry`, and in the CLI `Invoke-Account`. Whatever D1 decided about these
features applies to the Python version too.

**Blast radius.** `src/phasekit/limits.py`, `src/phasekit/accounts.py`, the CLI, `ported.txt`
(`limits`).

**Done when.** Every contract test marked `limits` passes with `--impl python`.

### 3.11 Usage and forecast

**Waits on:** D2. Tier: H.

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

### 3.12 Review, fix rounds and the arbiter

**Waits on:** D2. Tier: S.

**Problem.** The reviewer, the fix rounds and the arbiter exist only in pwsh.

**Change.** Port the review prompt, verdict parsing, the rejection message, several
reviewers, fix rounds, the arbiter (prompt, decision parsing, `decisions.md`) and `review`.
Reference: `Test-ReviewWanted`, `Get-FixRounds`, `Get-ReviewPrompt`, `ConvertFrom-ReviewVerdict`,
`Get-RejectionMessage`, `Get-ArbiterPrompt`, `ConvertFrom-ArbiterDecision`,
`Add-ArbiterDecision`, and in the CLI `Invoke-Review`, `Invoke-OneReview`, `Invoke-Arbiter`.
Reviewers and the arbiter stay read-only (invariant 7).

**Blast radius.** `src/phasekit/review.py`, the CLI, `ported.txt` (`review`).

**Done when.** Every contract test marked `review` passes with `--impl python`, including
TAMPERED.

### 3.13 Single runs

**Waits on:** D2. Tier: S.

**Problem.** `run`, `reply`, `continue`, `finish` and `merge` exist only in pwsh.

**Change.** Port the run paths and merge. Reference, in the CLI: `Initialize-Run`,
`Get-CommonArgs`, `Invoke-Run`, `Show-RunResult`, `Invoke-Merge`, and the guard of 0.3.

**Blast radius.** `src/phasekit/run.py`, the CLI, `ported.txt` (`runs`).

**Done when.** Every contract test marked `runs` passes with `--impl python`.

### 3.14 The sequence

**Waits on:** D2. Tier: H.

**Problem.** `auto` exists only in pwsh.

**Change.** Port `auto`: runner marks, the journal, stop notes, dead sessions, transient
failures, orphaned work, the limitFallback loop, the review loop and the arbiter hand-off.
Reference: `Invoke-Auto` (in `bin/phasekit.ps1`), `Get-RunnerFile`, `Set-RunnerMark`,
`Clear-RunnerMark`, `Get-RunnerState`, `Open-AutoJournal`, `Close-AutoJournal`,
`Get-AutoJournalFile`, `Write-AutoProgress`, `Test-DeadSession`, `Test-TransientFailure`,
`Get-OrphanedWork`, `Test-UnfinishedWorkStop`.

**Blast radius.** `src/phasekit/auto.py`, the CLI, `ported.txt` (`sequence`).

**Done when.** Every contract test marked `sequence` passes with `--impl python`.

### 3.15 Pause, resume, watchdog, detach, resume-at-logon

**Waits on:** D2. Tier: H.

**Problem.** Keeping a sequence alive across terminals, crashes and reboots exists only in pwsh.

**Change.** Port pause and resume, the watchdog, process-tree stop, `-Detach`, and
resume-at-logon on Windows Task Scheduler, launchd on macOS and systemd user units on Linux.
Reference: `Get-PauseFile`, `Get-PauseState`, `Set-PauseState`, `Get-WatchdogFile`,
`Invoke-WatchdogCheck`, `Get-ProcessCommandLine`, `Split-CommandLineArgs`, `Stop-ProcessTree`,
`tools/watchdog.ps1`, `tools/resume-at-logon.ps1`, and in the CLI `Start-Detached`,
`Invoke-Pause`, `Invoke-Resume`.

**Blast radius.** `src/phasekit/resilience.py`, the CLI, `ported.txt` (`resilience`).

**Done when.** Every contract test marked `resilience` passes with `--impl python`. Scheduler
registration is tested through a dry-run that prints what would be registered, never by
registering a real task.

### 3.16 draft, init, demo

**Waits on:** D2. Tier: M.

**Problem.** `draft`, `init` and `demo` and the templates they ship exist only in pwsh.

**Change.** Port `draft`, `init` and `demo`, and ship `templates/` as package data. Reference,
in the CLI: `Invoke-Init`, `Invoke-Draft`, the demo of 1.5, and `templates/`.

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

### 4.2 Opt-in smoke against the real CLIs

**Problem.** Every test drives fakes (invariant 5), so a change in the real `claude` or `agy`
output would go unnoticed.

**Change.** Add `tools/smoke.py`. It is never a gate and never runs in CI. It runs one tiny task
in a throwaway repository on `claude` (sonnet, low effort) and, if `agy` is present, on
`agy:gemini-3.8-flash-low`, including one review. It prints the spend. It asks for confirmation
before starting, and documents the expected cost in its help.

**Blast radius.** One new tool, `tests/README.md`.

**Done when.** The script exists and is documented in `tests/README.md`. `--help` runs without
spending anything. The final report asks the owner to run it once (it costs real quota, so the
agent does not run it).

### 4.3 Packaging and release automation

**Waits on:** D3 (rule 9).

**Problem.** The package cannot be installed with one command, and nothing builds it.

**Change.**
- Build metadata, with the name D3 chose.
- Install docs for `uvx phasekit`, `pipx install phasekit` and `pip install --user phasekit`.
- A GitHub Actions workflow that builds and uploads with trusted publishing **only on a tag**
  matching `v*`.
- A CI job that installs the built wheel in a clean venv and runs `phasekit version` and
  `phasekit demo`.
- Do not tag (rule 8).

**Blast radius.** pyproject.toml, docs, two workflows.

**Done when.** Locally, the wheel builds, installs in a clean venv and runs `phasekit version`
and `phasekit demo`. The publish workflow is ready but has never run.

### 4.4 pwsh becomes the legacy version

**Waits on:** D4 (rule 9).

**Problem.** Two implementations of equal standing confuse users and double the maintenance.

**Change.** Do what D4 says. By default, `bin/phasekit.ps1` keeps working and prints a one-line
note pointing to the Python install. The README installs Python first. The pwsh section moves to
`docs/legacy-pwsh.md`. Bump to 2.0.0 in both implementations and the changelog.

**Blast radius.** README, docs, both version constants, the changelog.

**Done when.** The README top shows only the Python install. Both implementations report their
version. The suite and the contract are green.

### 4.5 The self-port as an example

**Waits on:** D5 (rule 9).

**Problem.** The best evidence that phasekit works, this plan's own run, lives only on the
owner's machine.

**Change.** Copy this plan's executed files into `examples/self-port/`: PLAN.md, PROMPTS.md,
phasekit.json, the ledger, and a summary of spend, time, stops, fix rounds and reviewer catches,
built from the logs with sources as in 1.6. Write `docs/case-study-self-port.md` in the same
style as 1.6.

**Blast radius.** An examples folder and one doc.

**Done when.** Every figure has its source.

## 9. Phase 5 — Launch (deferred)

**Deferred by D6 (2026-11-17): no launch for now.** Nothing in this chapter is a task of the
current sequence, so its headings carry no task numbers and the ledger has no rows for it. If
the owner asks for a launch later, the launch kit below becomes task 5.1 again, with a ledger
row and an `autoSequence` entry, and D6 is asked again.

### The launch kit

**Problem.** A launch post written in a hurry overclaims, and the objections it meets are
predictable.

**Change.** Write `docs/launch/` (or the owner's Desktop, if D6 says it should stay out of the
repository):
- a Reddit post for r/ClaudeAI and r/ClaudeCode: the story first, the TabDeclutter and
  self-port numbers, the demo, the limitations, and a link;
- a Show HN title and first comment. Title shape: "Show HN: phasekit – run a long project as
  unattended Claude Code sessions, one reviewed commit per task". The first comment covers why
  it exists, what is different from a Ralph loop, what it cost, what went wrong, and that it was
  built largely with Claude;
- an FAQ with honest answers to the expected objections: why not a Ralph loop or Claude Code's
  own autonomy, permissions and safety, the terms (link 1.1 and D1), why it was PowerShell, what
  it costs, whether it works with other models, and how it compares with Spec Kit and other
  spec-driven tools.

Every claim links to the case studies or the docs. Nothing is posted (rule 8).

**Blast radius.** New docs only.

**Done when.** The kit exists, and every claim in it has a source.

### Launch

The owner posts, at the time D6 sets, and answers comments himself for the first hours. No
agent posts anything, anywhere.

### After launch: listen before building

Write a short `docs/feedback.md` (or a pinned GitHub Discussion) collecting the requests heard.
Rank Phase 6 by them. This is planned after the launch, not part of this sequence.

## 10. Phase 6 — Backlog (validate with users before planning)

These are not tasks yet. Each needs evidence of demand (issues, comments, the owner's own
projects) before it becomes a planned phase. They are ordered by a guess of value over effort.

1. **Parallel targets.** Independent tasks run at the same time in separate git worktrees, with
   a `dependsOn` graph in `autoSequence` and a merge queue. This is the biggest speed gain, and
   the riskiest: merge conflicts, and twice the quota burn.
2. **More backends** behind the existing backend layer: OpenAI's Codex CLI, Gemini CLI,
   opencode. Each needs a stream parser, a limit signal and a fake CLI for tests.
3. **Budgets.** A per-task and per-sequence ceiling in weighted spend: stop or step down a tier
   when it is crossed.
4. **`phasekit report`.** A self-contained HTML summary of a finished sequence (what 1.6 and 4.5
   do by hand), generated from the logs.
5. **Global lessons.** Lessons about tools (not about a project) shared across projects, opt-in,
   with the same scoring.
6. **Plan import.** Turn a Spec Kit spec, a GitHub milestone's issues or a plain markdown list
   into a phasekit plan, through `draft`.
7. **A Claude Code plugin** that exposes `/phasekit status`, `/phasekit draft` and so on inside
   an interactive session, calling the CLI.
8. **CI mode.** Run one target per GitHub Actions job with an API key. Note: this means API
   billing instead of a subscription, and that must be said loudly.

## 11. What this will cost, roughly

These are guesses, from TabDeclutter's pace (47 tasks in a little over two weeks with waits, on
two Claude accounts):

- **Phases 0–1:** 9 tasks, a few days. Most are documentation, at standard tier.
- **Phase 2:** 8 tasks, 3–5 days. The test writing is careful but mechanical.
- **Phase 3:** 16 tasks, 1–2 weeks. Five of them are at hard tier and use the most quota.
- **Phase 4:** 5 tasks, 2–3 days.

The real cost is quota, not money. TabDeclutter finished on 2026-11-17, so this plan no longer
shares the quota with it.

## 12. Progress ledger

Ticked only when the commit exists.

- [ ] 0.1 One test runner for CI and the gates
- [ ] 0.2 A version number, a changelog, phasekit version
- [ ] 0.3 Refuse to run a sequence on the installation itself
- [ ] 1.1 What the providers' terms actually say
- [ ] 1.2 Apply the owner's answer to D1
- [ ] 1.3 A safety page, and a safety section in the README
- [ ] 1.4 The first thirty seconds of the README
- [ ] 1.5 Try it without an account: phasekit demo
- [ ] 1.6 The TabDeclutter case study
- [ ] 2.1 Fake CLIs in Python
- [ ] 2.2 The contract harness
- [ ] 2.3 Contract: plan and inspection commands
- [ ] 2.4 Contract: runs and sequences
- [ ] 2.5 Contract: limits, accounts, models
- [ ] 2.6 Contract: resilience
- [ ] 2.7 Contract: rendering
- [ ] 2.8 Contract: lessons and draft
- [ ] 3.1 Package skeleton
- [ ] 3.2 Config
- [ ] 3.3 Plan
- [ ] 3.4 Git layer
- [ ] 3.5 Gates
- [ ] 3.6 Lessons store
- [ ] 3.7 Prompt building
- [ ] 3.8 Models
- [ ] 3.9 Agent invocation and streams
- [ ] 3.10 Limits and accounts
- [ ] 3.11 Usage and forecast
- [ ] 3.12 Review, fix rounds and the arbiter
- [ ] 3.13 Single runs
- [ ] 3.14 The sequence
- [ ] 3.15 Pause, resume, watchdog, detach, resume-at-logon
- [ ] 3.16 draft, init, demo
- [ ] 4.1 State hand-over between implementations
- [ ] 4.2 Opt-in smoke against the real CLIs
- [ ] 4.3 Packaging and release automation
- [ ] 4.4 pwsh becomes the legacy version
- [ ] 4.5 The self-port as an example

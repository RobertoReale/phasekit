# Port notes

What the Python port does differently from the pwsh implementation, or differently from what
PLAN.md asked, and why (PLAN.md §5, rules 5 and 6). There is one entry per decision, and the
newest comes last.

## 2.1 Fake CLIs in Python

- **Five test files changed, outside the stated blast radius.** The tests hard-code the paths
  to `legacy/pwsh/tests/fake-claude` and `legacy/pwsh/tests/fake-agy`. To put the Python fakes on `PATH` without
  copying them over the pwsh ones, `legacy/pwsh/tests/use-fakes.ps1` reads `PK_FAKES` and sets
  `$fakeClaude` and `$fakeAgy`. `antigravity`, `arbiter`, `lint`, `models` and `review`
  dot-source it.
  - Without `PK_FAKES` they behave exactly as before.
  - In `antigravity.tests.ps1`, the "no agy installed" case stages a folder holding only the
    Python claude, because `tests/fakes` also holds agy.
- **The shims include `claude.ps1` and `agy.ps1` as well as `claude`/`claude.cmd` and
  `agy`/`agy.cmd`.**
  - A `.cmd` cannot pass phasekit's arguments on. cmd.exe cuts `%*` at the first newline, and
    every prompt has one. pwsh also passes arguments to a `.cmd` without escaping their
    embedded quotes.
  - pwsh resolves a `.ps1` before a `.cmd` in the same folder, so pwsh callers (phasekit
    itself) use the `.ps1` and get the arguments exactly.
  - The `.cmd` shims are still there for Windows callers that go through `PATHEXT`, such as
    Python's `subprocess`. They pass nothing on. The fake reads its arguments back from the
    parent cmd.exe's command line (`tests/README.md`, "The launch shims").
- **Shared code lives in `tests/fakes/_fake.py`**: argument recovery and file writes that match
  `Add-Content`/`Set-Content`.
- **The usage-limit message goes to stdout, as in the pwsh fake, not to stderr as in the real
  CLI.** This is kept for drop-in equivalence. The runner merges both streams (`2>&1`), so
  it sees the same thing either way.

## 1.7 Run the test files in parallel

- **The file that dominated was not `resilience.tests.ps1`.** PLAN.md expected it to be the
  one worth splitting, but it took 21.5 s in the first parallel run. The run was 468.5 s
  against 1,230 s serially, which is 38%, not the third that was asked for. Three files set the
  wall time: `models`, `review` and `arbiter`. Each `phasekit auto` they drive against the
  fakes takes about 20 s, and each file drove six to ten of them. Those three were split
  instead, by scenario group, into nine files.
  - The tests moved verbatim. The `Test-Case` lines across the new files are the same lines,
    and the same count (59, 48, 25), as before.
  - The serial and parallel runs count the same 692 passing assertions.
  - After the split, on the owner's 20-processor machine with 8 jobs, three consecutive
    parallel runs took 221.3 s, 186.9 s and 181.3 s. `-Serial` on the same tree took
    1,130.8 s.
  - The helpers each group shares moved to `tests/<group>.setup.ps1`, dot-sourced. They are
    not named `*.tests.ps1`, so the runner does not take them for test files.
- **A file with no recorded duration starts first**, ahead of the recorded ones, largest
  first. A new file is the one whose cost is unknown, so starting it early keeps it from being
  the long tail. The plan said only "with no record, sort by file size".
- **Durations are recorded in `-Serial` runs too**, so a serial run also feeds the next
  parallel run's ordering.
- **`.gitignore` was not changed.** It already ignores `.phasekit/`, which holds
  `test-times.json`.

## 1.8 Read-only Antigravity runs that a refused command cannot break

- **The rule is defined once.** `$script:AgyReadOnlyRegex` in `legacy/pwsh/lib/PhaseKit.ps1` is what
  `--settings` carries and what the test checks with .NET regex. It is the plan's regex,
  unchanged. The test checks the six measured commands and seven more that the rule exists to
  refuse: a write, a redirection, `$(...)`, a backtick, `; git push`, a leading other command,
  and a newline.
- **The prompt note depends on the backend, not on the diff.** Every agy reviewer and agy
  arbiter is told the rule (`Get-AgyReadOnlyNote`), whether or not its prompt carries the diff.
  A Claude reviewer or arbiter is not told, because its tool lists already say what it may do.
  The note also names the file tools as the way to read, since the measured refusal was a
  `Select-String` pipe.
- **A refusal is read from the log, not from the exit code.** A refused agy run exits 0 with
  `status: SUCCESS`, so `Get-AgyDenial` reads the last `result` event in the log tail: a
  non-empty `denied_actions` there is a refusal. The command comes from the `ERROR` tool step
  before it. Only the last run in the log counts, because the logs are appended across runs.
- **The resume happens only when there is no answer.** A review whose verdict is not
  INCONCLUSIVE is not resumed, even if a command was refused along the way. The same goes for
  an arbiter with a decision. The resume goes through `Invoke-AgentWithLimitRetry`, with the
  same log, session and read-only arguments, so it is still plan mode with the same rule.
  - It is logged with the `[phasekit]` marker and journalled as `<target> : the review was
    refused a command - resumed once` (or `the arbiter ...`).
- **A second refusal** leaves the review INCONCLUSIVE, with the findings `the reviewer was
  refused a command, resumed once, and still gave no verdict`. An arbiter with no decision
  hands the question to a person, as before. There is no third try.
- **The fake agy gained an `arbiter` kind.** It is a `--mode plan` call whose prompt says "You
  are the ARBITER" or asks for a `DECISION: ANSWER`, so a resumed arbiter is still an arbiter.
  It answers as `PK_ARBITER` says, with the fake claude's texts, but has no `TAMPER`.
  `PK_AGY_DENY=<n>` refuses the first `n` calls of each kind (review, arbiter), and a refused
  call uses up no verdict, so `PK_REVIEWS` reads the same with or without refusals.
- **The end-to-end refusal review stops on a FAIL rather than running a fix round.** A FAIL
  with no fix round stops the target, while scenario 2's INCONCLUSIVE lets the gates merge it.
  That shows the resumed verdict counted, in three calls instead of five. Each call costs
  about 16 s against the fakes, and the file is already one of the longer ones (about 166 s
  alone).

## 1.9 Check everything a sequence needs before it starts: `phasekit doctor`

- **One function, two callers.** `Get-DoctorFindings` in `legacy/pwsh/lib/PhaseKit.ps1` returns findings
  (`level`, `where`, `message`, `fix`). `phasekit doctor` prints them all; `Invoke-Auto` calls
  it with `-SkipLint` (it lints already under `lintBeforeAuto`) and keeps errors and warnings.
  An `info` level exists only for the `-Live` success line.
- **Only the models the run may use.** `reviewModel` entries count only when review is on,
  globally or for any entry, and `arbiterModel` only when the arbiter is on; `fixRounds`
  entries other than `same`, `limitFallback`, `tiers` and every `autoSequence` model always
  count. A model that does not parse is an error, and so is a missing CLI.
- **Which accounts.** With `switchAccounts` on, every account `Get-ClaudeAccounts` finds is
  checked: one logged out among others is a warning (the switch skips it), all of them an
  error. Otherwise only the account in use is checked, with its `CLAUDE_CONFIG_DIR` only when
  one was chosen, and logged out is an error. `claude auth status` is free and its exit code is
  the answer.
- **agy models.** The first token of each line of `agy models`, lowercased, is an id; the
  `Fetching available models...` line is harmless. A nonzero exit is an error.
- **Levels.** A missing gate `cwd` is a warning, as in lint. A dirty tree is a warning, not an
  error: `auto` resumes uncommitted work on a target branch, and a fresh target already refuses
  a dirty tree through `requireCleanTree`. Not a git repository is an error.
- **When `auto` checks.** Only when something in the sequence is left to run and it is not a
  `-DryRun`: a finished sequence starts no agent, and the installation test's stubs (which fail
  everything) keep passing. An error goes through `Stop-Auto` as target `(pre-flight)`, so the
  stop note, the journal and the notification carry the problems and their fixes.
- **New fake variables, not reused ones.** `PK_CLAUDE_LOGGED_OUT` drives `claude auth status`
  only. `PK_CLAUDE_AUTH_ACCOUNTS` still models a token that fails mid-run while `auth status`
  says logged in, so the login tests are unchanged. `PK_AGY_MODELS` replaces the fake's list,
  whose default holds every fake model the tests name. Neither subcommand is recorded as a
  call.
- **`-Live`** picks the agy `reviewModel` first (else the first agy model named), runs it
  with the reviewer's `--mode plan` and allow rule, asks for `git log --oneline -1`, and reads
  a refusal with `Get-AgyDenial`. It is never part of `auto` and no test runs it.

## 1.10 Lint: duplicate task headings and references that do not exist

- **Every duplicate `### <id>` is an error**, chapter or task: whichever of them is a task, the
  reader keeps the first and the second is invisible. The finding points at the second heading
  and lists every line that carries the id.
- **The label.** `planReferenceLabel` (default `Reference`) is written with or without its
  colon; `""` turns the check off. It matches case-insensitively, only in prose (code spans are
  blanked before the match, so a plan that writes about "the label `Reference:`" cites
  nothing), and may carry a qualifier before the colon, even across a line break, because the
  port tasks write "Reference, in the CLI:". Only the paragraphs of sections that have a ledger
  row are read, from the label to the paragraph's end.
- **Path or name.** A backticked token with `/` or `\` (and no `scheme://`, not absolute) is a
  path, checked under `codeDir`; one with `*` or `?` exists when it matches something. Anything
  else is a name for `git grep -F -w -I`, case-sensitive, over the tracked files of `codeDir`,
  with the plan and the prompts file excluded: they quote every reference, so searching them
  would find all of them.
- **Cost.** One `git grep -o -h` with every name (in chunks of 50) reports most of them; each
  name it did not report is asked again alone, so two names that overlap on a line cannot hide
  each other. On this repository's plan (about 200 names) the check takes under 2 s.
- **Outside a git repository** the names are not checked, and one warning says so instead of
  one per name. The paths are still checked.

## 1.11 Long prompts, and one failed reviewer does not erase the others

- **The limit.** Measured on this machine (2026-11-18, Windows 11): the native `claude.exe`
  2.1.325 started with a longest single argument of 32,717 characters, `agy.exe` 1.5.11 with
  32,709 - a whole command line of 32,766 both times, one short of CreateProcessW's 32,767.
  phasekit passes at most 8,000 characters of prompt (`$script:MaxCommandLinePrompt`): the
  flags come on top (an agy read-only run's settings JSON alone is over 400), quotes and
  backslashes are escaped and so can count twice, and 8,000 also keeps most runs under
  cmd.exe's 8,191 for an npm-installed `claude.cmd`. The measurement is in the comment.
- **Where.** `ConvertTo-PromptFileArgs` runs in `Invoke-AgentWithLimitRetry`, which every
  kind of run goes through (target, fix round, reviewer, arbiter, hand-over); the old body is
  now `Invoke-AgentRetries`. The file is `<logDir>/prompt-<target>-<stamp>.md` (a `-2`, `-3`
  suffix when two runs start in the same second) and lives as long as the whole retry run,
  waits and resumes included, because a conversation resumed after a usage limit may not have
  read it yet; a `finally` removes it. Resumes send the usual short continue prompt.
- **The short prompt** says to read the file first, all of it, and follow it as if it were the
  message; its last line is `Prompt file: <absolute path>`, which is what the fakes look for.
  They record `<length> <path>` in `promptfiles.txt`, so a test can tell that a prompt came
  through a file and that the command line stayed short.
- **The agy reviewer's diff** is cut at 20,000 characters (was 80,000), at a line end, and
  followed by its length, `git diff Base..Branch --stat`, and the read-only commands that read
  the rest (`git diff Base..Branch -- <path>`, `git show Branch:<path>`). The prompt-file path
  would carry a 40,000-character diff too; the cap is there because a reviewer reads a shorter
  prompt better, as the task asks.
- **The catch** is in two places. `Invoke-OneReview` catches its own run's failure after the
  tamper check has run, returns INCONCLUSIVE with `the reviewer failed: <error>` as the
  finding (prefixed with the model when several reviewers' findings are joined), and writes
  that to the reviewer's log; `Invoke-Review` also catches around each
  reviewer, for anything that throws before the run (a prompt that cannot be built, a log
  that cannot be opened). Either way the other reviewers' PASS or FAIL stands.
- **Not verified, because it would spend quota:** that the real agy, in `--mode plan`, reads a
  prompt file under a gitignored `logDir`; and a later `phasekit reply` to a conversation whose
  prompt file is gone cannot read it again (the conversation already holds its text, so this
  only matters if it never read it).

## 1.12 Both allowance windows, from every reading

- **What Claude Code sends.** Every `rate_limit_event` in this repository's logs since
  2026-11-18 carries `rate_limit_info.unifiedWindows`: `five_hour` and `seven_day`, each with
  `utilization`, `resetsAt` and `status`, at any share (6% was seen). The top-level fields
  name one window (`rateLimitType`) and carry a `utilization` only in a warning. In the
  repo's logs: 136 "allowed" lines, 13 "allowed_warning", 2 "rejected". `Get-RateLimitReadings`
  reads every window `unifiedWindows` names, plus the top-level window when it is not among
  them; a "rejected" status is 100%. A log from before `unifiedWindows` reads as it did
  (invariant 4: nothing on disk changed).
- **A line that is not JSON** (cut short while it was written) falls back to the old
  patterns, the first `rateLimitType`, `status`, `resetsAt` and `utilization`, so a truncated
  newest line still gives what it gave before.
- **When a reading was made** is the latest `"timestamp"` above it in the log, or the log's
  last write when there is none; `Format-AccountLines` shows it as `read HH:mm` (with the day
  when it is not today). Within one window the highest share wins, and on a tie the later one.
- **The size floor is 5%, not 50%.** It was a half while shares came only in warnings. Claude
  rounds a share to two decimals, so under 5% the rounding error alone is over a tenth of the
  size; such a reading is not used to size a window. It still says how full the window is:
  with no size from this week, the week shows the bare share (`week 3% used`), not "week not
  measured yet". With a size, `used` is the latest share plus what was spent strictly after it
  (the size already counted spend up to and at the reading, so a request at that second is no
  longer counted twice).
- **The usage cache key is `v3`**, so entries cached with only the warnings are read again;
  the first dashboard after the change re-reads every log.
- **Noticed, not changed:** the allowance model counts the spend of every account inside each
  window, while the accounts have different weekly resets (main 1794999600, b 1795604400 in
  these logs). With a reading on every request this shows more than it did; per-account
  windows are a task of their own. Spend from other repositories on the same account (e.g.
  TabDeclutter) is not in these logs, which is why a measured size is smaller than the quota.

## 1.14 A fallback CLI whose login is gone never stalls the run

- **The premise, measured, is partly false.** The 16 hours of 2026-11-19/20 were the machine
  asleep, not the runner waiting on agy. The phase log shows the second fixed 20-minute wait
  beginning at 16:51, no 15-minute "still waiting" note, then agy's failure. The Windows System
  log has `Kernel-Power` 187 at 16:58:40 (a user-mode process called `SetSuspendState`), sleep
  at 16:58:46, wake at 09:14:44 the next morning. agy's own log (`cli-20261120_091544.log`)
  starts at 09:15:44: DNS `no such host`, the token refresh fails, "Print mode: triggering
  interactive OAuth", and at 09:16:50 the login times out. After that the runner did go on:
  the next phase log is 2 min 17 s later, the network-error retry. What was real: none of the
  waits wrote a journal line, and a lost agy login read as a plain stop (a scratch copy of
  the old runner with the new fake: `run; resume; agy-fresh; agy-resume`, then "verify failed
  - the branch has no commits on it", STOPPED, with "authentication failed or timed out" as the
  agent's last words).
- **Measured on agy 1.5.12**, for free: there is no `auth` or `login` subcommand;
  `agy --log-file <f> models` works (the flag before the subcommand; `models --log-file` exits
  1 with "flags provided but not defined"), and `<f>` has `OAuth: authenticated successfully
  as <email>` when the login holds. In pwsh, `@() | & native` gives the child an EOF on
  standard input, through a `.cmd` shim too.
- **A lost agy login is `auth`** (`$script:AgyAuthPattern` / `AGY_AUTH_PATTERN`:
  `Authentication required`, `authentication failed or timed out`, the OAuth URL, `not logged
  into Antigravity`), added to the auth pattern. `$script:LoginGone` / `LOGIN_GONE` holds it for
  the rest of the process; `Set-AgentLoginGone` writes the one journal line and the notice.
  An agy run that prints such a line and exits 0 is read as exit 1.
- **Decided: the duration form has no 12-hour cap.** "Resets in 4h34m50s" (d/h/m/s, units
  attached) waits `ceil(seconds/60) + 2` minutes; the clock form keeps its cap. When both are in
  the text, the later one wins.
- **Decided: no fallback left after a lost login goes home.** `Invoke-RunWithFallback` skips
  every model whose CLI's login is gone (a journal line each); with none left it goes back to
  the target's own model and conversation (`continue`, or `finish` with no conversation of
  that CLI), whose limit then waits as with no fallback. With the home model's CLI gone too, it
  stops with `LastStopReason = 'auth'`, and `Invoke-Auto` says how to log in. Not in Python yet:
  the sequence runner is not ported (3.13/3.14 copy this).
- **The wait.** `Wait-UntilDeadline -SwitchAccounts` / `wait_until_deadline(switch_accounts=)`:
  each poll also runs `Select-FreeAccount -Exclude $Account`, and one whose record no longer
  applies is switched to, with a log note and a journal line. Every wait, a limit's or a
  dropped link's, now writes its note to the journal too. An agy quota's wait names no Claude
  account and offers no "phasekit account next".
- **The doctor**: the same-login warning (accounts grouped by `Get-AccountLogin`) and the agy
  login check (`agy --log-file <tmp> models`, falling back to plain `agy models` when the flag
  is unknown, and then the login is not judged). Same wording and levels in `doctor.py`.
- **Tests.** pwsh: `models-agy-login.tests.ps1` (next fallback, the reset time, standard input
  closed: the Python fake through `agy.cmd` records `eof`), `models-account-wait.tests.ps1`
  (back to Claude, the wait ended by b's or main's new login, under a minute), shared
  `agy-login.setup.ps1`; cases in `doctor`, `accounts` and `antigravity`. Contract:
  `test_doctor_says_when_agy_is_not_logged_in` and
  `test_doctor_warns_about_two_accounts_with_one_login` (models/limits/config: both impls),
  `test_a_lost_agy_login_skips_agy_and_the_run_goes_on` and a journal check on the wait
  (streams/runs/sequence: pwsh until those areas are ported). Hand checks: `stop_reason` and
  `reset_wait_minutes` against pwsh on 14 texts, all the same; `wait_until_deadline` with
  `switch_accounts` switched to main within 15 s, log and journal lines as pwsh's.
- **Noticed, not changed:** `ES_SYSTEM_REQUIRED` does not refuse an explicit
  `SetSuspendState`, so nothing in the runner can keep a machine up that is told to sleep.
  agy's quota text "Individual quota reached ..." on its own (without `RESOURCE_EXHAUSTED` or a
  result event) is not matched by the Claude limit pattern, so `Get-StopReason` on that line
  alone says `stop`. In a real log it comes inside agy's result event and reads as `limit`.

## 2.2 The contract harness

- **`pyproject.toml` has no `[build-system]`**, so `uv run --extra dev` installs only pytest and
  pytest-xdist into `.venv` and never tries to build a package that does not exist yet. 3.1
  adds the backend and the entry point. `version` mirrors `$script:PhaseKitVersion` (1.0.0);
  `license` is Apache-2.0, as LICENSE. `uv.lock` is committed so the gate and CI resolve the
  same pytest; `testpaths = ["tests/contract"]` makes a bare `pytest` load the contract's
  conftest, which is where `--impl` is defined.
- **`-n auto` is in the gate command** (and in the 3.1 row of §1), not only in CI: the task says
  the contract gates use xdist. One worker per core costs about a second of start-up, which a
  one-test suite pays and a full contract earns back.
- **Two repository fixtures, not one.** The task asks for "an initial commit and a minimal
  plan", but the smoke test needs a repository without a plan (`init` writes one). `empty_repo`
  is the initial commit alone; `repo` adds the minimal plan of `legacy/pwsh/tests/models.setup.ps1`
  (New-Project), so contract tests and pwsh tests start from the same project.
- **The guard checks resolution instead of stripping PATH.** A real `claude` can share a folder
  with pwsh, git or python (Homebrew's `bin`, `~/.local/bin`), so removing folders would break
  the tools the call needs. Before every call the harness looks `claude` and `agy` up on the
  child's PATH twice, as pwsh does (a `.ps1` first, then PATHEXT or an executable file) and as
  `shutil.which` does, and fails the test unless both land in `tests/fakes`. `agy`'s fallbacks
  outside PATH (`Get-AgyExecutable`) are never reached because PATH always finds the fake first.
- **`--impl` is validated in `pytest_configure`** too, because argparse checks `choices` only
  on the command line, not on a default taken from `PHASEKIT_IMPL`.
- **An empty python selection exits 0.** pytest exits 5 when every test is deselected;
  `pytest_sessionfinish` turns that into 0 for `--impl python` only, so an empty `--impl pwsh`
  run (a broken collection) still fails.
- **Noticed, not changed:** lint on the untouched starter reports `task 1.1 has no 'Done when'
  section` for the template's `### 1.1 The gates` heading, which is a §1 subsection, not a task.
  The smoke test pins the current count (3 errors, 1 warning); a fix belongs to a lint task.

## 2.3 Contract: plan and inspection commands

- **The coverage check runs first in the contract (pwsh) gate**, joined with `if
  ($LASTEXITCODE -eq 0)` as the python static gate is, so a missing key fails the gate in a
  second, before the slow pytest run. The gate's text changed in phasekit.json, PLAN.md §1,
  AGENT-RULES.md, tests/README.md and the CI job together; the blast radius named only new tests
  and the tool, but "run it inside the contract (pwsh) gate" cannot be done without them.
- **Three keys are left out of the coverage check:** `configPath`, `configDir` and
  `reviewModels` are filled in by Get-PhaseKitConfig (where the file was found, the list form of
  `reviewModel`), never read from a phasekit.json. The other 42 are named in a test.
- **A key counts as covered when a contract test names it as a quoted string.** Keys whose
  effect shows only mid-run (`usageLimit`, `notify`, `requireCleanTree`, `preflight`,
  `agyCredits`, `lintBeforeAuto`, `workingDir`) are pinned by test_config.py as accepted; their
  behaviour is 2.4's.
- **Not testable under the harness:** lint's and doctor's "agy is not installed" error. The PATH
  guard requires `agy` to resolve to the fake, so a run without it cannot be set up. The pwsh
  suite keeps that case.
- **Behaviour pinned as it is, not changed** (each is a candidate for a later task, not a bug
  fixed here):
  - `"autoCompact": false` is read as "not set", so the default `--autocompact` (400000 since 1.15, 150000 before) stays;
    only `"off"` and `"none"` turn it off.
  - The CONTEXT note ("this conversation is compacted automatically") is printed with
    `"autoCompact": "off"` as well: the note follows the backend (claude: CONTEXT; agy: WORKING
    DISCIPLINE), not the setting.
  - A model or tier written without an effort (`"tiers": {"mechanical": "haiku"}`) runs with no
    `--effort`; it does not take `"effort"`.
  - A plan section is copied into the prompt as it is: `$5` and a `{{TASK}}` inside the section
    are not expanded.
  - The generic-block prompt ends without a trailing newline; the full prompt with
    `{{SECTION}}` ends with one.
  - `steps <target>` prints a blank body line as two spaces.
  - Em dashes in the output read back as `-` when Windows captures pwsh's stdout; the tests
    compare only ASCII text.

## 2.4 Contract: runs and sequences

- **Six files, one per surface:**
  - test_gates.py: `phasekit gates`.
  - test_verify.py: `verify` full|fast and its checkpoints.
  - test_merge.py: `run`, `check`, `merge`, the ledger tick, `requireCleanTree`, and `finish`
    on a lost conversation.
  - test_review.py: the four verdicts, one and several reviewers, and an agy reviewer refused
    once.
  - test_arbiter.py: the arbiter.
  - test_auto.py: the journal, the finish and stop notes, the doctor pre-flight, `fixRounds`,
    and the run paths of resilience and classify.

  No product file changed.
- **Where the agent is not the subject, the tests build the branch by hand.** The merge, verify
  and review tests:
  1. check out `plan/phase-A.1`;
  2. write work.txt, tick the box, commit;
  3. call `check`, `merge` or `review`.

  This is quicker than an `auto` run and does not depend on what the fake's run does. The
  `auto` paths go through the fakes.
- **`slow` is pinned through a slow gate that fails.** A merge that runs it is refused. A merge
  that defers it merges and prints `DEFER`. `phasekit gates` runs it in every mode.
- **Classify is pinned through what a run does, not through the function:**
  - A question stops at once, with one call.
  - An expired login stops at once with "the Claude login of account … has expired".

  Two paths are left to the pwsh suite:
  - A crash with no diagnosis (one resume): the fake claude has no switch for a bare non-zero
    exit.
  - A dropped connection: its retries wait two minutes.

  Limits, accounts and models are 2.5's.
- **A target that ended without committing is set up with a one-shot pre-commit hook**
  (`rm -f .git/hooks/pre-commit; exit 1`). The fake's commit fails silently, because its git
  calls are unchecked, and leaves the work on disk. The resume that carries the reply then
  commits it. A hook that does not remove itself refuses that commit too, and the sequence
  stops after one answer.
- **A fix round whose conversation is gone is set up by a gate** that deletes
  `phase-A.1.session` and fails.
- **"Once per target" for the arbiter is pinned on the stop after a run.** The test sees one
  arbiter call, one decisions.md entry, and a stop for a person.

  legacy/pwsh/bin/phasekit.ps1 also refuses a second arbiter when a fix round asks after the run's question
  was answered (`$arbitrated`). The fakes cannot reach that case: `PK_ASK_ON_FIX` asks only on
  the first resume, and the arbiter's reply to the run's question uses that resume up. The
  fix-round arbiter call itself is pinned (`test_a_question_in_a_fix_round_is_answered_too`).
- **The journal format is pinned.** Each line is the time, two spaces, then the entry. A gate's
  entry is indented two more spaces under "merging - the gates run first" (`    PASS  good`,
  `    FAIL  good (exit 1)`). A second sequence truncates the journal.
- **The contract gate is slower.** Review, arbiter and auto tests run a whole sequence through
  pwsh and the fakes, and each file takes two to three minutes even in parallel. The gate went
  from 99 tests in about 57 s to 213 tests in 270 s.
- **A harness call that times out now kills its whole process tree and fails at once.**
  - The old harness used `subprocess.run(capture_output=True, timeout=600)`. On a timeout,
    CPython kills only pwsh. On Windows it then waits on the pipes with no bound, and a
    grandchild (git, a fake CLI) that inherited them keeps that wait open for ever.
  - conftest.py now starts the call with Popen and `communicate(timeout)`. On a timeout it
    kills the tree: `taskkill /T /F /PID` on Windows, or the process group on Linux and macOS
    (`start_new_session` and `os.killpg`). It then waits a bounded 15 s for the output and
    fails with the command line and the end of the output. stdin stays DEVNULL.
  - The default stays 600 s. `PK_CONTRACT_TIMEOUT` (seconds) shortens it for a local hunt.
    It is not passed on to phasekit.
- **The "hang" of test_auto.py was the machine sleeping, not a test.** The run that seemed to
  hang 55 minutes started at 09:06Z. The laptop went to sleep on battery at 09:10Z (Kernel-Power
  42) and woke at 10:02Z (Power-Troubleshooter 1). Afterwards test_auto.py passed both ways
  with a 180 to 300 s per-call bound:
  - serially (`-n 0`): 15 tests in 412 s, the longest 53 s;
  - in parallel (`-n auto`): 15 tests in 85 s, the longest 79 s.

  No wait in the tests reaches the runner's long sleeps:
  - The two-minute network retry needs a non-zero exit that is not a login or a limit, and the
    fake claude has none.
  - Notify is off in every fixture plan.
- **Noticed, not acted on:** Test-TransientFailure (legacy/pwsh/lib/PhaseKit.ps1, which `auto` uses for
  its network retry) matches `502|503|504` without word boundaries. `$TransientPattern` in the
  same file uses `\b(502|503|504|529)\b`. A failed run whose log tail holds those digits
  anywhere (a line number, an id) is taken for a dropped connection, and waits two minutes
  before each of up to five retries. It is behaviour, so it is left for a product task.
- **Bugs resolved / pinned:**
  - **Resolved in 1.6: A task-level target's own ledger box now blocks `check` and `merge`.**
    - Previously Test-PhaseReady (`{escaped}\.`) read only sub-boxes (`A.1.x`). Both
      `phase_ready` and `Test-PhaseReady` now match `{escaped}(?:\.|\s|$)`.
    - Verified by `test_merge.py::test_a_task_level_target_is_blocked_by_its_own_unticked_box`.
  - **Resolved in 1.6: `merge` without `-Force` now refuses when stdin is closed.**
    - Previously `Read-Host` returned `$null`/nothing and `-notmatch` evaluated to empty (false).
      Both `invoke_merge` and `Invoke-Merge` now treat `None`/`$null`/empty input as No (`"Left alone."`, exit 1).
    - Verified by `test_merge.py::test_merge_without_force_on_a_closed_stdin_refuses`.
  - **An on-demand review where no reviewer gives a verdict prints empty reasons.**
    - Effect: the INCONCLUSIVE findings read `opus: ; sonnet:`, because each reviewer's
      findings are empty.
    - Pinned by `test_review.py::test_no_verdict_from_any_reviewer_is_inconclusive`.

## 2.5 Contract: limits, accounts, models

- **Three files, one per surface:**
  - test_limits.py: `phasekit account` listing and switching, a usage-limit wait,
    `switchAccounts`, an expired login, and `limitFallback` with its handover prompt.
  - test_models.py: `tiers`, `autoTier` and the entry's own `model`, `tier` and `effort`, the
    model settings refused before a run, and the agy backend (invariants 6 and 7).
  - test_forecast.py: `phasekit spend` and `phasekit forecast`, with the `-Json` shape.

  No product file and no fake changed.
- **Deviation: no environment variable shortens a usage-limit wait.** The task assumed one. The
  pwsh runner waits until the announced reset (plus a 2-minute margin, refused beyond twelve
  hours) or `usageLimit.waitMinutes`, a whole number of minutes. It looks every 60 s for a change
  of account, which ends the wait. The wait test therefore ends it the way a person would:
  `phasekit account b`, then the same conversation resumes on b within one look (the test allows
  240 s). The note, the hint `phasekit account next`, and the spent account written to
  account-limits.json are pinned.

  Acceptance item 3 of the port (a usage-limit wait shortened by env var) still asks for the
  variable. The Python port may add it as a test seam. That is new behaviour, so the contract
  does not pin it.
- **The agy translation is checked through what the fake agy records, not through its whole
  argv.** The fakes write:
  - calls.txt: `agy-<kind> <model> <mode>`, with the model's `agy:` prefix stripped and
    `--mode plan` for a reviewer;
  - settings.txt: the `--settings` JSON, with `useG1Credits` and the reviewer's single
    read-only `permissions.allow` rule.

  The flags agy is not given (`--permission-mode`, `--effort`, `--allowedTools` and the rest)
  and `--dangerously-skip-permissions` for a run stay pinned in-process by
  antigravity.tests.ps1. Recording the full argv would mean changing the fakes, which is
  outside this task's blast radius (tests/contract). The "agy is not installed" case is not
  mirrored either: the harness guard requires `agy` to resolve to the fake.
- **`phasekit models` is the place where the choice of model is checked.** It runs nothing and
  prints each target's label and why (`hard (auto: ...)`, `hard (tier set on the entry)`,
  `set on the entry`, `default`). One `auto` run on the tier's agy model checks that the
  sequence uses the same choice.
- **Forecast and spend read hand-written logs** in the stream-json shape. A target counts as
  finished when its ledger boxes are ticked and its branch is gone or merged, so the forecast
  test needs only a plan with A.1 ticked, and a priced, timestamped A.1 log. `workMinutes` comes
  out as a JSON number (20.0), not an integer.
- **The contract gate went from 213 tests in about 270 s to 250 tests in 544 s.** The wait test
  (about 110 s, most of it the runner's 60 s look) and the fix-round fallback (about 100 s) are
  the longest.
- **Noticed, not acted on:**
  - `spend` prints the weighted figures in the current culture (`0,0M` on the development machine)
    and the API price in the invariant culture (`$1.70`). The test accepts either separator for
    the weighted figure.
  - `auto -DryRun` previously ended with `"Sequence complete. Every target ran, verified and merged."` (fixed in 0.5 to avoid mutating markers/journal/notifications and emit `"Dry run complete. Nothing ran or changed"`).
  - The dry-run command line of an agy target shows `claude ... --model agy:...`, not the agy
    command it would run.

## 2.6 Contract: resilience

- **One file, test_resilience.py,** mirrors resilience.tests.ps1, pause.tests.ps1 and
  stall.tests.ps1: pause and resume, the watchdog, the stall guard, crashes, dead sessions,
  dropped connections, orphaned work, stale git locks, `-Detach` with its follower, and the logs
  of a dead run. tests/README.md maps every section of the three files to its contract tests.
- **Deviation: the shared fakes changed, outside the blast radius (tests/contract).** No other
  way makes a run end badly. The fakes are test code, so no product file changed:
  - tests/fakes/claude.py: `PK_CRASH`, `PK_DEAD_SESSION`, `PK_TRANSIENT`, `PK_STALL` (`hang`,
    `idle`, `talk`, `killhost`), `PK_STALL_SECONDS` and `PK_ORPHAN`, recording times.txt,
    pids.txt and hosts.txt;
  - legacy/pwsh/tests/fake-claude/claude.ps1: the first three, so the two fakes agree;
  - tests/contract/conftest.py: the new variables pass through to a call only when the test
    gives them.

  `PK_STALL` and `PK_ORPHAN` are in the Python fake only. The pwsh fake runs inside the runner's
  own process, so it can neither go silent apart from it nor leave a process behind.
- **`killhost` acts on the temporary repository's own runner only.** It refuses unless the
  working directory is under the temp folder and holds a phasekit.json, the pid comes from that
  repository's mark, and the process with that pid has the repository on its command line. The
  test passes `-Config` so that it does (a detached runner's command line repeats only the
  arguments it was given). The same care as stall.tests.ps1 (2026-11-19): a runner found any
  other way can be the one running the tests.
- **Deviation: the watchdog is pwsh-only until 3.15.** legacy/pwsh/tools/watchdog.ps1 is a separate script
  and not a `phasekit` command, so the tests run it by path. Their areas (sequence, resilience)
  keep them deselected under `--impl python` until the port has a watchdog.
- **Deviation: the stale-lock test retries, then skips.** Remove-StaleGitLock removes the lock
  only when no `git` runs on the whole machine (`Get-Process git`), not just in the repository.
  The test pauses, writes the lock and waits for a moment with no git, for up to 300 s. It skips
  if git never stopped running. On the development machine, an editor's hung `git status` and
  `git for-each-ref` processes have run since 2026-11-14, and the test skipped. The "lock left
  alone while a git runs" half always runs.
- **Deviation (Python only, 2026-12-09): a lock older than a minute is stale.** The Python
  `remove_stale_git_lock` also removes an `index.lock` whose last write is more than 60 s old,
  whatever git runs on the machine: git holds the lock for milliseconds to seconds, so one that
  old after the runner was stopped is not live, and one editor polling git no longer keeps every
  stale lock in place. A younger lock is still removed only while no git runs. The Python half
  of the test backdates the lock five minutes and needs no git-free moment; pwsh keeps its rule
  and its retry-then-skip test. The "left alone" test writes a fresh lock.
- **Cases that only a direct call can reach map to the behaviour they serve.** Their unit checks
  stay in the pwsh files. Get-RunFailureStop with an exception message mid-run, the guard's
  process list, and the 45-minute `stallMinutes` default (it shows only after 45 silent minutes)
  have no black-box trigger.
- **Timing margins are wide because `-n auto` loads the machine:**
  - `talk`: 30 s of output against a 15 s guard;
  - `idle`: a 1-minute guard, cut to 12 s by the idle line, must fire before 40 s;
  - `resume` of a paused live runner: resume waits 40 s for the new runner to announce itself,
    then exits 1 with "no runner has announced itself yet" while the runner starts anyway. The
    test accepts either ending and checks that the sequence finishes.
- **An em dash in the runner's output comes through either way.** In one gate run, the crash and
  network-error lines read back with "-", and in the next with "—", depending on the code page
  of the console the runner got. Those two tests fold "—" into "-" before comparing (`undashed`).
- **The harness unsets `PHASEKIT_DETACHED`.** A detached runner sets it, and everything the
  runner starts inherits it, the gates included. `phasekit auto -Detach` then stays in the
  foreground, as it should inside a detached runner. Run by the 2.6 sequence itself, the gate
  failed the five `-Detach` tests ("Detached: pid" never printed). stall.tests.ps1 already
  cleared the variable for its own detached runs.
- **Watchdog relaunch and quiet-notice bugs (fixed in 0.2):**
  - Previously, `legacy/pwsh/tools/watchdog.ps1` called `& $phasekit @argv` with an array (binding positional parameters only) and failed with `"A positional parameter cannot be found that accepts argument '-Config'"`. Fixed via hashtable splatting (`@params`) in `legacy/pwsh/tools/watchdog.ps1` and direct `cli.main(argv)` invocation in `src/phasekit/resilience.py`, with saved `auto-targets.txt` forwarded as `-Targets` in both.
  - Previously, the watchdog's `"gave up"` notice ignored `"notify": false`. Both `legacy/pwsh/tools/watchdog.ps1` (`$cfg.notify`) and `src/phasekit/resilience.py` (`limits.notify_owner`) now honor `"notify": false` (and `notifyUrl` in Python).
- **Noticed, not acted on:**
  - Remove-StaleGitLock's machine-wide check means that one hung `git` anywhere (an editor's,
    say) keeps every stale lock in place.
  - `resume` reports failure (exit 1) when the relaunched runner is slow to announce itself,
    though the runner then carries on.
- **Gates:** lint 40 tasks, 0 warnings; the pwsh suite 30 of 30 in 435.6 s; contract-coverage 42 of 42 keys; the contract gate went from 250 tests in about 626 s to 281 (280 passed, the git-lock test skipped) in 778 s. The resilience tests are the longest: each waits for a real guard, pause or resume. Run again inside the detached sequence, after the `PHASEKIT_DETACHED` fix: the pwsh suite 30 of 30 in 204.6 s, the contract gate 280 passed and 1 skipped in 641 s.

## 2.7 Contract: rendering

- **`PHASEKIT_NOW` freezes the clock that rendering reads, and nothing else.** Get-PhaseKitNow
  (legacy/pwsh/lib/PhaseKit.ps1) answers "what time is it" for what `logs`, `logs -Full`, `dashboard`,
  `steps` and the forecast print: a log's age, the time of an agy event or of a claude line
  with no stamp of its own, "today" for an account reading, the dashboard's clock and the
  forecast's start. Timers, deadlines, the watchdog, the stall guard and the stamps in log
  names keep the real clock: frozen, they would never fire or would all collide. The Python
  port must honour the variable at the same reads.
- **What the value means:** an ISO 8601 instant. With an offset or `Z`, that instant; without
  one, UTC (so a value means the same instant on every machine). It is shown in local time.
  Unset, empty, blank or unparseable: the real clock, silently, so a stray value can never stop
  a run. legacy/pwsh/tests/clock.tests.ps1 pins each case, and that unset changes nothing.
- **The harness unsets it** (conftest.py, with `PHASEKIT_DETACHED`): a frozen clock is a test's
  own choice, never one left in the caller's shell.
- **Golden files, one test file.** test_rendering.py mirrors legacy/pwsh/tests/stream.tests.ps1: eight
  `logs` screens (four recorded streams, compact and full) and three dashboards (mid-sequence
  on another machine's runner, stopped over a killed runner, finished). `PK_UPDATE_GOLDEN=1`
  rewrites them.
- **Time-zone independence:** the clock is frozen at a local wall-clock time, and the fixtures'
  UTC stamps (`timestamp`, a rate limit's `resetsAt`) are rewritten to the same wall-clock time
  in the zone the test runs in. A golden file therefore reads the same in any zone.
- **Encoding.** pwsh writes a redirected stdout in the console's OEM code page (850 here), not
  UTF-8, and writes the em dash, which that code page lacks, as "-". The test decodes pwsh's
  bytes with the code page pwsh reports and folds dashes to "-" on both sides; the Python
  port's output is read as UTF-8 and must match once folded. The dashboard's bar characters
  (U+2588, U+2591) survive in every OEM code page.
- **Noticed, not acted on:**
  - Piped or redirected, pwsh's `dashboard` is not UTF-8: a reader that assumes UTF-8 (a log
    viewer, Python's default on Windows) sees the bar as mojibake. Changing the CLI's output
    encoding is a behaviour change outside a port task.
- **Gates:** lint 40 tasks, 0 warnings; the pwsh suite 31 of 31 in 283.0 s (clock.tests.ps1
  new); contract-coverage 42 of 42 keys; the contract gate went from 281 tests to 293 (292
  passed, the git-lock test skipped) in 639.7 s.

## 2.8 Contract: lessons and draft

- **One file, test_lessons.py,** mirrors legacy/pwsh/tests/lessons.tests.ps1 section by section (the map is
  in tests/README.md, "Lessons and draft"). It covers `lessons`, `lessons add` (with `-Text`
  and `-File`) and `lessons drop`; the LESSONS block of a run's final message with every
  operation and every rejection reason; `lessonsMax` and `lessonsMaxChars`; writers at once
  under the lock; and `draft -DryRun`.
- **Deviation: the Python fake gained `PK_FINAL`, outside the blast radius (new tests under
  tests/contract).** The fake's `run` call always ended with "LESSONS / NONE", so no run could
  carry a block to apply. With `PK_FINAL` set, its text is the final message. Without it,
  nothing changes. It is added to the harness's FAKE_VARS and documented in tests/README.md.
  The pwsh fake does not have it, because the contract never uses that fake.
- **Deviation: test_rendering.py (2.7) and conftest.py changed, to fix a flaky decode.** The
  first full contract run failed two dashboard golden tests with the bar read as U+FFFD; both
  passed alone. Invoke-Agent and Invoke-Gates switch `[Console]::OutputEncoding` to UTF-8 while
  they run, and processes started from a shell with no console share one console, so a pwsh
  started by one xdist worker can inherit UTF-8 or the OEM code page depending on what another
  worker is doing. The 2.7 probe ("ask a pwsh for its code page", cached) races the same way.
  `conftest.decode_stdout` now reads bytes that are valid UTF-8 as UTF-8 and anything else in
  the OEM code page (GetOEMCP), which no process can switch; test_rendering.py and
  test_lessons.py both use it. The golden files are unchanged.
- **Seeded stores, not fresh ones, wherever an order matters.** `added` comes from the real
  clock, to the minute, and two lessons added in the same minute with equal scores rank in no
  fixed order. So the cap, the list and the budget tests write lessons.json themselves, with
  distinct scores or dates far in the past.
- **The lock is held from Python the way .NET holds it:** an open handle (with its first byte
  locked) on Windows, and an exclusive `flock` elsewhere, which is how .NET implements
  `FileShare.None` there. A Python port must take a lock that conflicts with both, so that a
  pwsh and a Python phasekit writing the same store still serialise.
- **Draft is checked against the template the prompt names.** The expected prompt is built
  from `<installed at>/templates/DRAFT.md` with `{{PROJECT}}`, `{{PHASEKIT}}`, `{{TODAY}}` and
  `{{SEED}}` filled, so it does not depend on where the Python port keeps its templates. The
  tests also check that `claude` is never called and that the folder stays empty.
- **Behaviour pinned as it is, not changed** (no behaviour change in a port task):
  - `draft`'s `{{TODAY}}` reads the real clock and ignores `PHASEKIT_NOW`, which 2.7 limited to
    rendering. The test accepts the date from before or after the call.
  - Adding by hand exactly the text already added prints nothing and exits 0: the operation's
    fingerprint is already in `applied`, so it is skipped without a word. A lesson that is the
    same but worded differently prints "L1 already known".
  - The prompt's lesson list stops at the first lesson that does not fit `lessonsMaxChars`. A
    shorter, lower-ranked lesson after it is not tried. A budget smaller than the best lesson
    gives "(none yet)" even when other lessons are kept.
  - A target's CONFIRM of a lesson it already confirmed, with a different note, is skipped
    without a word. With the same note it is skipped by its fingerprint, also without a word.
  - A LESSONS block of `NONE` still writes the store: the block is found (legacy/pwsh/lib/PhaseKit.ps1,
    ConvertFrom-LessonOps sets `found` on the LESSONS line), and the collector saves the store
    whether or not there were operations, so a first run writes an empty lessons.json
    (`nextId` 1, nothing listed, retired or applied). Fix round 1: the test was first named
    "leaves no store" and checked nothing about the store; it now pins the empty store.
- **Noticed, not acted on:**
  - `draft -DryRun` prints the template with its own line endings. On a Windows checkout
    (autocrlf) that means CRLF, which the test folds.
  - In the console's OEM code page, pwsh writes DRAFT.md's two em dashes as "-", the same as in
    2.7.
  - phasekit's switch of the console to UTF-8 (Invoke-Agent, Invoke-Gates) is visible to every
    process sharing that console while it lasts, and is never restored if the process is
    killed mid-run. A product issue, not fixed here; the Python port need not copy it.
- **Gates:** plan lint "40 task(s), 0 warning(s)"; pwsh suite 31 of 31 test files, 211.3 s;
  contract coverage all 42 config keys; contract (pwsh) 322 passed, 1 skipped in 482.72 s
  (the skip is the git-lock test, as before). The first contract run, before the decode fix,
  had 2 failed, 320 passed, 1 skipped.
- **Gates after fix round 1:** plan lint "40 task(s), 0 warning(s)"; pwsh suite 31 of 31 test
  files, 290.9 s; contract coverage all 42 config keys; contract (pwsh) 322 passed, 1 skipped
  in 688.84 s. The first suite run of the round had 30 of 31 (stall.tests.ps1, "a runner that
  lost its console mid-run": 2 cases, in 465.2 s instead of the usual ~211 s), and failed the
  same way alone (305 s). A second run alone passed (243 s), and the full rerun passed. The
  round changed only test_lessons.py and docs, nothing stall.tests.ps1 runs.

## 3.1 Package skeleton

- **The CLI is one argparse parser, not one subparser per command.** pwsh binds
  `<command> [<phase>] [<item>]` and the named parameters in any order (`phasekit -DryRun run
  0` works), which subparsers cannot do. `parse_intermixed_args` takes them in any order, and
  `HANDLERS` in `src/phasekit/cli.py` maps every command of `Show-Help`, plus the switch's
  aliases `dash` and `plan`, to its handler. Each port task replaces its entries.
- **`help`, no command and an unknown command also answer "not ported yet" with exit 2.** In
  pwsh they print the help with exit 0. The help text belongs to the `config` area (the
  contract test `test_help_lists_the_commands_and_the_options` is marked `config`), so it is
  ported with 3.2. The message names the command that would run: `phasekit bogus` says
  `phasekit help: not ported yet`, because pwsh would show the help.
- **The pwsh flag spelling is the exact parameter name, case-insensitive** (`-DryRun`,
  `-dryrun`, `-Text <value>`), rewritten to `--dry-run`, `--text=<value>` before argparse. A
  value is joined to its flag, so `-Text -x` takes `-x` as the value, as pwsh does. Not
  accepted, because no contract test uses them: PowerShell's unique prefixes (`-Dry`), its
  `-Name:value` form, and argparse's own abbreviations (`allow_abbrev=False`). There is no
  `-h`/`--help` either; pwsh has none.
- **A command line pwsh cannot bind fails differently.** An unknown parameter, a missing value
  or a non-number for `-MaxRetries` is argparse's usage error on stderr with exit 2; pwsh
  reports a parameter-binding error with exit 1. Left for the task that ports error handling,
  if a contract test pins it.
- **`-Targets` is one string.** It is `[string[]]` in pwsh, but through `pwsh -File` it arrives
  as one string (`4.2,4.3`) that `Get-AutoSequence` splits on commas; the port of that function
  will do the same.
- **Build backend: hatchling**, in `[build-system]` only, so it is a build-time tool and not a
  runtime dependency (invariant 3). `uv run --extra dev` installs the package in editable mode
  in `.venv`, which is how the contract's `python -m phasekit` finds it. `uv.lock` changed with
  it (ruff, mypy, the package itself).
- **ruff's rules are pinned** (`E`, `F`, `W`, `I`, `UP`, `B`, `SIM`, `RUF`, `PIE`): ruff 0.17
  enables more rules by default than earlier versions, and a gate should not turn red because
  ruff was updated. The contract, the fakes and the tools were never linted; rather than
  rewrite test code outside this task's blast radius, `per-file-ignores` turns off for
  `tests/**` and `tools/**` exactly the 13 rules they broke (short names such as `l`,
  %-formatting, import order, long lines). Every other selected rule applies to them.
- **mypy --strict checks `src` only** (`files = ["src"]`, `strict = true`), so the gate's bare
  `mypy` runs it. The contract and the fakes are untyped pytest code.
- **CI:** a `python` job on the three operating systems for Python 3.10 and 3.13 (`UV_PYTHON`
  from the matrix) runs the python static gate and the contract (python) gate. Checked locally
  on Windows with Python 3.10.19 and 3.13.11, each in its own throwaway environment: ruff and
  mypy clean, `python -m phasekit lint` exits 2, the contract (python) selects nothing and
  exits 0.
- **Gates:** plan lint "40 task(s), 0 warning(s)"; pwsh suite 31 of 31 test files, 212.9 s;
  contract coverage all 42 config keys; contract (pwsh) 322 passed, 1 skipped in 469.28 s;
  contract (python) no tests selected, exit 0; python static: ruff "All checks passed!", mypy
  "no issues found in 3 source files".

## 3.2 Config

- **`src/phasekit/config.py`** ports `Find-PhaseKitConfig` and `Get-PhaseKitConfig`: the same
  defaults, the same truthiness tests (`false`, `0` and `""` mean "not set" for the keys read
  with `if ($raw.$k)`; `[bool]` of a string is true), numbers parsed from their text, relative
  paths joined to the config's folder and collapsed, and the same error messages. The result
  is a `Config` dataclass with the keys in snake_case (`log_dir`, `review_models`).
- **Version:** `1.0.0`, the value of `$script:PhaseKitVersion` (the plan's "0.2" is stale). The
  line is `phasekit 1.0.0 (python 3.13.1, <platform>)`: the middle word names the implementation,
  where pwsh says `pwsh 7.x`. `test_version_is_one_line_on_stdout` now accepts either.
- **`help`** is ported with the config area, as 3.1 promised: `helptext.py` holds the text of
  `Show-Help` word for word, written to stdout as UTF-8 (it has an em dash). An unknown or
  missing command prints it and exits 0, as in pwsh.
- **`lint` and `doctor` are only partly there.** Both report a config that cannot be used
  exactly as `Invoke-Lint` / `Invoke-Doctor` do (`ERROR    phasekit.json   <message>`, exit 1).
  With a usable config they still say "not ported yet" and exit 2: the plan lint is 3.3, the
  doctor findings come with their areas. This is what lets the `config`-only contract tests
  (`test_every_validation_error`, `test_no_config_here_or_above`, `test_doctor_on_a_broken_config`)
  run against Python.
- **Contract marks corrected** (the plan's blast radius did not list tests, but "every test
  marked `config` passes" is only meaningful if the mark is true):
  - `test_values_that_are_accepted` and `test_a_config_with_every_key_is_accepted` need a
    successful `lint` (and a dry run): `plan` (and `prompt`) added.
  - `test_status_names_the_code_dir` needs `status`: marked `plan, git, config` like its siblings.
  - `test_version_is_one_line_on_stdout` accepts `(pwsh ` or `(python `.
- **Malformed JSON** in phasekit.json: pwsh surfaces `ConvertFrom-Json`'s own error; Python
  reports `phasekit.json: cannot read <path>: <reason>` instead. No contract test pins it.
- **Not carried over:** a `tiers` value that is not an object, and a `reviewModel` of
  unusual JSON types (objects), are not read the way PowerShell would enumerate their
  properties; they are not in any contract test.
- **A usageLimit value PowerShell cannot cast to `[int]`** (`"maxRetries": "lots"`) throws inside
  `Get-PhaseKitConfig`, and `lint`/`doctor` print it as the `ERROR` line. `_to_int` raises
  `ConfigError` with PowerShell's cast message (`Cannot convert value "lots" to type
  "System.Int32". Error: "The input string 'lots' was not in a correct format."`), so the
  Python commands do the same. Pinned by `test_usage_limit_that_is_not_a_number`.
- **One-element arrays in truthiness tests and `[bool]` casts.** PowerShell gives a one-element
  array the truthiness of its element (`@("")`, `@(0)`, `@($false)` are false; two or more
  elements are true; `@()` is false). `ps_truthy` does the same, so `"reviewModel": [""]` keeps the
  default reviewer and `"notify": [false]` is false, as in pwsh. Pinned by
  `test_a_one_element_array_takes_its_elements_truthiness` (reviewModel) under pwsh;
  `notify` is not observable through a ported command yet.
- **Deviation from the blast radius: a pwsh fix in `Stop-ProcessTree` (`legacy/pwsh/lib/PhaseKit.ps1`).**
  This is the one change in this commit that is not part of the config port, and it changes pwsh
  behaviour. Why it is here: the merge gates of 3.2 failed in `legacy/pwsh/tests/stall.tests.ps1` ("a runner
  that lost its console mid-run") and in the contract test
  `test_a_runner_that_lost_its_console_stops_and_keeps_its_mark`. Both also fail at `486086b`,
  before any 3.2 change, so 3.2 did not cause them. The fix round asked for the cause to be fixed
  "anyway if it is within reach", and rule 2 needs green gates before the commit.
  - **The cause, measured on 2026-11-21 (pwsh 7.6.10, Windows 10.0.26300).** Once the runner's
    console host is gone, `& taskkill.exe` behaves differently depending on the thread:
    - On the main thread it throws (0xE9). This is the case the fallback walk of 1.13 handles.
    - From a `Start-ThreadJob` thread, which is where the stall guard runs, it hangs:
      `taskkill.exe` starts and never ends. The agent is never stopped, and the runner waits on
      it until the test's 240 s timeout.
  - **What changed.** `Stop-ProcessTree` now starts `taskkill.exe` with
    `[Diagnostics.Process]::Start`:
    - The path is `[Environment]::SystemDirectory`. It was resolved through `PATH` before.
    - It runs with no window, with stdout and stderr redirected and drained, and with a bounded
      30 s wait.
    - The exit codes 0 and 128 still count as done.
    - When taskkill cannot start, or does not end in time, the existing walk does the job, as it
      already did when `&` threw.
    - A runner that still has its console stops the same tree as before.
  - **Rule 5.** No Python code reproduces `Stop-ProcessTree` yet, so this creates no divergence
    between the implementations.
  - **Rule 1.** The fix round asked for the fix to be folded into this task's commit, so it was.
  - **For 3.9.** 3.9 ports the stall guard and the process launch. Its `Stop-ProcessTree` must
    start taskkill the same way: no console needed, and a bounded wait before the walk.

## 3.3 Plan

- **`src/phasekit/plan.py`** ports `Read-PhasePrompt`, `Get-PlanSectionText`, the fingerprints
  (`Get-TextFingerprint`, `Get-GatesFingerprint`, `Get-GateFingerprint`), `Get-LedgerLabels`,
  `Get-PlanOutline` and `Test-PlanLint`, plus the renderers of the CLI's `Show-Steps`
  (`step_mark`, `split_wrapped`, `limit_text`, `show_steps`).
- **Case.** PowerShell hashtables are case-insensitive: `CaseInsensitiveDict` keeps the first
  spelling of a key and finds it under any case. Every `-match` is a `re.I` search. `-like "$t.*"`
  becomes a case-insensitive prefix test (a `*` or `?` inside the target is taken literally).
  - Some collections are case-insensitive and some are not, and the port keeps each as pwsh has
    it. In `Get-PlanReferenceFindings` the `$missing` table is a hashtable, so it is
    case-insensitive. `Select-Object -Unique` and the Ordinal `HashSet` of `$found` are
    case-sensitive.
  - Example: a plan cites `Get-Thing` and `get-thing`, and the code has only `Get-Thing`. git
    grep is case-sensitive, so it misses `get-thing`, and both citations are warned about.
    Python matched this only after the review of 3.3, which found `missing` as a plain `dict`.
  - Pinned by `test_a_missing_name_marks_every_spelling_the_plan_cites_it_under`, which passes
    on both implementations and fails on the plain `dict`.
- **Fingerprints** are the first 8 bytes of the SHA-256 of `ConvertTo-Json -Compress`, and
  Python matches it: no gates hash `""`, one gate is hashed as the bare object (PowerShell
  unrolls a one-element array), two or more as the array. Checked against pwsh on five configs
  (none, `[]`, one gate with a float, a bool, a null and an `é`, two gates, a deeply nested gate).
  - **Not carried over:** ConvertTo-Json's depth truncation (6 for the fingerprints, 2 for the
    gate in the "no name or no run command" error), its float formats (`1E+20` where Python writes
    `1e+20`), and nested arrays. A gate deeper than 5 levels or a huge float fingerprints
    differently; no real config has one and no contract test pins it.
- **Order.** `Test-PlanLint` walks the outline's targets as a hashtable, in no stated order, for
  "task X has no ledger row"; Python reports them in the plan's order.
- **`lint`** is ported whole (exit 0 / 1 and the summary line). Its output matches pwsh byte for
  byte on this repo's PLAN.md apart from the line endings: pwsh writes CRLF, Python LF, as `help`
  and `version` since 3.2.
- **`doctor` is still partial.** With a usable config it now runs the two checks of
  `Get-DoctorFindings` that this area owns, the sequence and the plan lint. When either finds an
  error it prints the findings, their fixes and the verdict, and exits 1 as pwsh does
  (`test_doctor_copies_the_lint_errors`). The counts can be lower than pwsh's, which also checks
  the models, the logins, agy, the gates' `cwd` and git. With no error it still says "not ported
  yet" and exits 2: 3.10 completes it.
- **`steps` / `plan` stay "not ported yet".** The renderers are ported, but the frame they draw
  comes from `Get-DashboardFrame` (3.11), and the steps tests are marked `plan, sequence`, so none
  of them runs against Python yet. The handler is wired when both areas are in.
- **Borrowed from 3.8.** The lint checks the sequence and the agy models, so `auto_sequence`
  (Get-AutoSequence without `-Targets`), `agent_backend` and `agy_executable` live in `plan.py`
  for now; 3.8 moved them to `models.py`. `agy_executable` asks `shutil.which("agy")`,
  which finds `agy.exe` / `agy.cmd` on PATH but not a `.ps1`-only agy that `Get-Command` would.
- **Smaller edges, not pinned by any test:** `Substring` counts UTF-16 units where Python counts
  code points (truncation of text outside the BMP); .NET's `\b` and `\w` differ from Python's on
  a few Unicode categories.

## 3.4 Git layer

- **`src/phasekit/git.py`** ports `Get-MainBranch`, `New-RepoSnapshot`, `Get-NotesRepo`,
  `Test-PhaseReady`, `Invoke-GitPushWithRetry`, `Remove-StaleGitLock` and `Test-TargetDone`, plus
  the CLI's `Assert-CleanTreeAndBranch` and `Restore-PhaseBranch`. Branch and ref comparisons are
  case-insensitive, as `-eq` and the hashtables are in pwsh; the snapshot's maps are
  `CaseInsensitiveDict`s. The problem messages of `Test-PhaseReady` keep pwsh's wording and em
  dashes.
- **Ported but not wired yet:** `assert_clean_tree_and_branch`, `restore_phase_branch`,
  `push_with_retry`, `remove_stale_git_lock`, `repo_snapshot` and `target_done` serve `run`,
  `continue`, `merge` and `auto`. Their handlers come with 3.5 to 3.9, and they are wired then.
  `push_with_retry` takes the sleep as a parameter, so a test can call it without waiting.
- **The `.base` file** is written with `os.linesep` and no BOM, which is what `Set-Content` writes.
- **Borrowed from 3.10:** `src/phasekit/accounts.py` holds the read-only account readers
  (`Get-ClaudeAccounts`, `Get-ChosenAccountName`, `Get-ActiveAccount`) and `Test-ClaudeLogin`,
  because `status` and `doctor` read them. Choosing an account, switching and the session copy
  stay with 3.10 (done there).
- **`check`** is ported whole. A config that cannot be loaded, a missing phase and a `GitError`
  go to stderr with exit 1, as pwsh's uncaught `throw` does.
- **`status`** is ported whole, with three decisions:
  - **Last log.** pwsh prints the log's time with `[datetime]`'s default format, which follows the
    culture. Python prints it in the invariant culture's format, `MM/dd/yyyy HH:mm:ss`.
  - **Since.** The `since` of `auto-paused.json` is read as ISO 8601. A time with an offset becomes
    local time; seven fractional digits are cut to six, for Python 3.10. A marker that cannot be
    read still shows `PAUSED`.
  - **Process count.** "how many claude processes" asks `tasklist` on Windows and `ps -A` elsewhere,
    where pwsh asks `Get-Process`.
- **`doctor` is complete** apart from `-Live`: the named models, the Claude CLI and logins (every
  account when `switchAccounts` is on), agy and its model list, the gates' `cwd`, the plan lint and
  git. `-Live` with an agy model to try needs the Antigravity run of 3.8, so it still says "not
  ported yet" and exits 2. With no agy model it prints the `OK -Live` line, as pwsh does. (3.8
  wired `-Live`.)
- **Line endings:** stdout is LF in Python and CRLF in pwsh, as for every command since 3.2.
- **Not selected yet:** `test_merge.py` (areas `runs`, `git`, `plan`) and the prompt test marked
  `prompt`, `lessons`, `gates`, `git` carry `git` but run against Python only once their other
  areas are ported.

## 3.5 Gates

- **`src/phasekit/gates.py`** ports `Invoke-Gates` (with `retries`), `Select-FailureLines`,
  `Get-LastGateFailures`, `Format-GateFailures`, `Test-SlowGate`, `Get-Milestone`,
  `Get-CheckpointInfo`, `Get-GatePlan`, `Get-GreenGatesFile`, `Save-GreenGates` and
  `Get-GreenGatesNote`. The `gates` command is ported whole.
- **How a gate command runs.** A gate's `run` is PowerShell syntax, which pwsh hands to
  `Invoke-Expression`. Python runs it through `pwsh -Command` semantics when `pwsh` is on `PATH`,
  and through the platform shell otherwise:
  - **With pwsh** the command goes to `pwsh -NoProfile -NonInteractive -OutputFormat Text
    -EncodedCommand <wrapper>`, in the gate's `cwd`. The wrapper is the body of the pwsh loop:
    `$global:LASTEXITCODE = 0`, `Invoke-Expression $run 2>&1`, `$?`, the same exit-code rule and
    the same `catch`, under `$ErrorActionPreference = 'Stop'` as `legacy/pwsh/bin/phasekit.ps1` sets it, so a
    cmdlet's non-terminating error fails the gate with exit 1 in both.
  - The command and the result file travel in the environment variables `PHASEKIT_GATE_RUN` and
    `PHASEKIT_GATE_RESULT`, which the wrapper removes before the command runs. The wrapper writes
    the exit code, then every captured item as `[string]`, NUL-separated, to the result file as
    UTF-8; it sets the console's output encoding to UTF-8 so a native command's non-ASCII output
    survives.
  - What the command writes to the host (`Write-Host`, a native command's console) passes
    through to the terminal, as in pwsh. `-OutputFormat Text` is needed: with its streams
    redirected, pwsh otherwise sends the host and error streams as CLIXML.
  - **Without pwsh** the command runs with `shell=True` (`cmd.exe` on Windows, `/bin/sh`
    elsewhere), output and errors merged and captured. PowerShell-only syntax then fails, as it
    would in that shell; a plain command line (`pytest -q`, `npm test`) runs the same.
  - **A missing or empty `run`** fails with exit 1 on both paths, as in pwsh: `Invoke-Expression`
    cannot bind it and throws (`Cannot bind argument to parameter 'Command' because it is null.`
    or `... is an empty string.`), and the catch of `Invoke-Gates` turns that into exit 1. A shell
    would run an empty command and exit 0, so the shell path checks for it first and gives the
    same message. A `run` of only spaces passes in pwsh, and in both shells.
  - Each attempt costs one pwsh start, about half a second, where pwsh runs the gates inside its
    own process. A gate's command also no longer sees the functions and variables of
    `legacy/pwsh/lib/PhaseKit.ps1`; a gate that relied on them would be a gate that relied on internals.
- **Exit codes** are read as 32-bit signed, as `$LASTEXITCODE` is: `cmd /c exit -1` is `exit -1`.
- **`cwd`** is joined the way `Join-Path` joins: the child is appended even when it is rooted, and
  `/` becomes `\` on Windows. A gate with `"cwd": "C:/Windows"` therefore reports `directory not
  found: <configDir>\C:\Windows` in both. This looks like a bug of the original (an absolute
  `cwd` cannot be used); it is kept, as the no-behaviour-change rule asks.
- **The existence check** is `Test-Path`, which expands wildcards: a `cwd` with `*` or `?` passes
  when any path matches, and Python checks it with `glob`.
- **Output lines** keep pwsh's formats: `PASS`, `FAIL`, `FLAKY` and the name padded to 22, the
  `(passed on attempt x of n)` note, and the failure lines with the `  ...` gap marker and the
  `  ... (more above)` cap. Line endings are LF in Python, as for every command since 3.2.
- **The green-gates record** (`gates-green.json`) is written as pretty JSON without a BOM, keys
  `tree`, `gates`, `each`, `at`. Every line ends with the system line ending, the last one
  included, as `ConvertTo-Json` and `Set-Content` write it: CRLF throughout on Windows. Checked
  byte for byte against `Save-GreenGates`; only `at` differs. `at` is the round-trip time with
  seven fractional digits and the offset, as `(Get-Date).ToString('o')`. Reading it back, the time
  is parsed with `parse_datetime`, which moved from `cli.py` to `config.py` so the two modules
  share it.
- **Ported but not wired yet:** `save_green_gates`, `green_gates_note`, `gate_plan`,
  `checkpoint_info`, `milestone`, `is_slow_gate` and `format_gate_failures` serve `merge`, the
  prompt and `auto`, and are wired with them. `write_auto_progress` writes only while
  `AUTO_JOURNAL` is set, as `Write-AutoProgress` does; `auto` sets it, so a hand-run `gates` writes
  no journal.
- **Not selected yet:** the prompt tests that carry `gates`, `test_verify.py` (`gates`,
  `sequence`) and `test_merge.py` still wait for their other areas. With `gates` in `ported.txt`,
  `test_gates.py` and the `gates` tests of `test_lint.py` and `test_doctor.py` run against Python.

## 3.6 Lessons store

- **`src/phasekit/lessons.py`** ports `Get-LessonsFile`, `New-LessonStore`, `Read-LessonStore`,
  `Save-LessonStore`, `Invoke-WithLessonLock`, `Remove-LessonsBlock`, `ConvertFrom-LessonOps`,
  `Get-LessonKey`, `Update-LessonStore`, `Update-LessonsFromLog`, `Format-Lesson`,
  `Get-LessonsNote` and `Invoke-Lessons`. The `lessons` command (list, `add -Text|-File`,
  `drop <id> [-Text why]`) is ported whole.
- **One lock for both implementations.** pwsh opens `lessons.json.lock` with `FileShare.None`.
  Python opens the same file and takes a non-blocking lock on its first byte: `msvcrt.locking`
  on Windows, `fcntl.flock(LOCK_EX | LOCK_NB)` elsewhere, which is what .NET uses for
  `FileShare.None` on Unix. On Windows, a Python open that fails because pwsh holds the file
  counts as "locked", and pwsh's exclusive open fails while Python has the file open. Both retry
  every 200 ms and give up after 10 s with `the lessons file is locked by another process
  (<lock>)`. Two contract tests cover this: pwsh and Python writers at once lose no lesson and
  leave no gap in the ids, and a writer waits while a pwsh process holds the lock.
- **The store on disk** is byte-identical to pwsh's. I checked this with the same adds, a
  duplicate, a refusal and a drop in both, with Greek, U+2028, U+0085, `<&'>` and an emoji in a
  lesson; only the minute stamps differed.
  - The file is pretty JSON with 2-space indentation, without a BOM. Every line ends with the
    system line ending, the last one included.
  - Non-ASCII is written as is, except U+0085, U+2028 and U+2029, which Newtonsoft escapes as
    `\u` escapes; Python escapes the same three.
  - The file is written to `<file>.<pid>.tmp` and moved into place, with the same 5 tries.
- **.NET string semantics, kept:**
  - Lengths (the caps of 200 characters for `when`, 400 for the lesson, 300 for the evidence)
    count UTF-16 code units, so an emoji counts as 2.
  - `Trim()` strips .NET whitespace (`\t`–`\r`, U+0085, and the Zs/Zl/Zp categories), not
    Python's set: `\x1c`–`\x1f` stay.
  - `ToLowerInvariant` uses the simple mapping: `İ` becomes `i`, and there is no final sigma.
  - In `Get-LessonKey`, a character outside the BMP is a non-letter, as `\p{L}` sees one UTF-16
    surrogate at a time.
  - `-eq`, `-ne` and `-contains` compare case-insensitively.
  - `[int]` rounds half to even.
- **Ranking.** `Sort-Object score, added -Descending` makes no promise between equal keys; Python
  sorts stably, so equals keep the store's order. `added` compares as text: pwsh compares
  culture-sensitively and Python ordinally, which can differ only for an `added` that is not a
  `yyyy-MM-dd HH:mm` stamp (a hand edit).
- **Reading a hand-edited store.** `ConvertFrom-Json` accepts comments and single quotes;
  `json.loads` does not, so such a file is "could not be read (...); it was left untouched" in
  Python only. The frame of that message is pwsh's, but the parser's reason inside it is
  Python's own. A hand-edited entry that is not an object (a number, a string) has no fields:
  Python reads its `id`, `score` and the rest as missing, as pwsh does, instead of failing.
- **Ported but not wired yet:** `update_lessons_from_log` serves runs and takes the agent's last
  words as a callable, because `Get-AgentLastWords` belongs to the streams area; `lessons_note`
  is part of the prompt (3.7). Both are wired with their callers.
- **Now selected:** with `lessons` in `ported.txt`, `test_lessons.py` (except the tests that also
  need runs, prompt or draft) and `test_config.py`'s log-folder test run against Python.
- **Noticed, not changed:** `save_green_gates` (3.5) writes U+0085, U+2028 and U+2029 unescaped,
  where `Save-GreenGates` escapes them. `gates-green.json` holds only gate names and a tree hash,
  so it does not show in practice; it is left for a fix with its own test.

## 3.7 Prompt building

- **`src/phasekit/prompt.py`** ports `Build-PhasePrompt` and every note it carries
  (`Get-HandoffNote`, `Get-FastModeNote`, the green-gates and lessons notes of 3.5 and 3.6,
  `Get-BackendNote`), `Get-OrphanedWorkPrompt` with its handover preamble,
  `Get-UnfinishedWorkAnswer`, the continue prompt, `Get-SessionFile`, `Get-PinnedSession`,
  `Get-ResumeArgs` and the flags every agent call shares. `Get-AgentLastWords` belongs to the
  streams area (3.9) but is ported here, because the handoff note quotes the previous run's last
  words; 3.9 wires it into the stream readers.
- **Only `-DryRun` is ported.** `run`, `reply`, `continue` and `finish` with `-DryRun` print the
  prompt and the command, byte for byte as pwsh does. Without `-DryRun`, or with `-Detach`, they
  still answer "not ported yet": starting an agent is 3.9 and 3.13.
- **`Set-MachineAwake` is ported** (`set_machine_awake`, moved to `limits.py` in 3.10), because pwsh calls it around every
  `run`, `reply`, `continue` and `finish`, a dry run included, before anything else is checked.
  On Windows it sets the thread execution state through `ctypes` and is silent unless the call
  itself fails; on macOS and Linux it holds the request in `caffeinate -s -w <pid>` or
  `systemd-inhibit ... sleep infinity`, killed when the command ends. Where that program is
  missing, or the platform has no way to ask, the first call prints pwsh's "  Cannot keep the
  machine awake (...). A long wait may be cut short by sleep." before the prompt; a holder that
  will not start prints "  <exe> would not start - ..." each time, as pwsh does. Nested calls are
  counted. The holder's streams go to the null device: pwsh's `Start-Process` lets it inherit
  them, but it prints nothing, and a child holding stdout open could stall a caller reading to
  the end. The contract tests run on Windows only, where no message shows, so the other branches
  were checked by faking the platform in a scratch script: every message, the warn-once rule,
  the nesting and the release matched the pwsh source.
- **`Initialize-Run` is reproduced** before the prompt: the `-Model`, `-Effort`, `-MaxRetries`
  and `-WaitMinutes` overrides, the log folder created, and the working directory entered, so a
  relative `reply -File` resolves where pwsh resolves it. A missing working directory fails with
  pwsh's "Cannot find path '...' because it does not exist."
- **Here-strings end in LF.** pwsh's here-strings carry the checkout's CRLF; Python's text uses
  LF. The contract tests decode `\r\n` to `\n`, so the prompts compare equal; the dry run's
  bytes are identical once that is applied.
- **`-replace` is emulated** for the one place pwsh uses it: `{{TASK}}` in the generic block,
  matched case-insensitively and replaced by the target name read as a .NET substitution
  (`net_replace`). Like .NET's `ScanReplacement`, the replacement is parsed before any match.
  `$` followed by digits reads every digit, so `$0`, `$00` and `${000}` are group 0, the match,
  while `$1`, `$01` or `${01}` name a group that does not exist and stay as written. `$$`, `$&`,
  `` $` ``, `$'`, `$_` and `$+` are substituted, and anything else after a `$` stays literal. A
  group number past Int32.MaxValue fails, even with no match, with .NET's "Invalid pattern
  '<target>' at offset N. ...", where N is just past the digit that overflowed. The first port
  matched only a single `0`, which a reviewer caught. The rewrite was compared with pwsh on
  1,528 replacement strings (a fixed list plus random strings over `$ 0 1 9 { } & ` ' + _`),
  identical in every case, and `test_prompt.py` now covers `$00`, `${000}`, `$01`, `$$` and the
  overflow. `{{SECTION}}` is not a `-replace`: pwsh finds it case-insensitively but replaces it
  with `String.Replace`, so only that exact spelling is replaced, and `$` in the plan is
  literal. Python does the same.
- **`ConvertFrom-Json` on log lines.** A line with a duplicate key, a key repeated with another
  case, or an empty key fails to parse in pwsh and is skipped; Python rejects the same lines.
  Property names are matched case-insensitively. Not reproduced: pwsh turning ISO date strings
  into `[datetime]` and the `[string]` of a non-scalar result; neither occurs in a claude or agy
  record that the note quotes.
- **Picking the latest log.** `Sort-Object LastWriteTime -Descending` keeps no promise between
  equal times; Python sorts the names ascending, then stably by time descending. `Test-Path`
  wildcard semantics in a phase name are not reproduced (phase names are already made safe).
- **Lone surrogates** in a log or plan become U+FFFD on output, as pwsh's encoder does.
- **Output encoding.** As in "Encoding" above: a redirected pwsh writes the OEM code page,
  Python writes UTF-8, so the dry run is byte-identical only for ASCII prompts.
- **Resolved in 1.5: `-c` no longer sticks to `-p`.** Previously, with no pinned session,
  `Get-ResumeArgs` returned `@('-c')`, which pwsh unrolled to `[string]` `-c` and caused
  `"-c" + @('-p', $prompt) + $common` to build one concatenated argument (`-c-p <prompt>--permission-mode ...`),
  reproduced by `resumed_command` in Python. `Get-ResumeArgs` now returns `,@('-c')` so pwsh
  preserves the 1-element array, and `resumed_command` always returns `[*resume, "-p", prompt, *common]`.
- **Test setup.** `test_prompt.py`'s `second_target` merges `A.1` through pwsh under either
  `--impl`, because `merge` is ported in 3.13; the test then exercises Python on the merged
  state.
- **Parity check.** Beyond the contract tests, a scratch comparison ran pwsh and Python on the
  same sandboxes: `run`, `finish` and `continue` dry runs; `continue` with no session, a pinned
  session, an empty session file and `-Session`; `reply` with `-Text`, with nothing, with a
  missing and with a relative `-File`; no phase; an unlisted task; an agy model; an unknown
  target; several handoff logs, agy ones and a duplicate-key line among them; the single-character
  `$` tokens; lowercase `{{task}}`; and a missing `PROMPTS.md`. All matched, and the scratch file
  was removed. That list missed multi-digit group numbers such as `$00` (see "`-replace` is
  emulated" above). Every comparison ran on Windows, so it never reached `Set-MachineAwake`'s
  messages.
- **Now selected:** with `prompt` in `ported.txt`, the `prompt` tests of `test_prompt.py`,
  `test_config.py`, `test_lessons.py` and `test_lint.py` run against Python, except those that
  also need `runs` or `models`. With those areas listed by hand, the `runs` tests of
  `test_prompt.py` pass too; `test_config.py`'s defaults test waits for the `models` command
  (3.8).

## 3.8 Models

- **`src/phasekit/models.py`** ports `Get-AutoSequence` (with `-Targets`: a comma-separated
  string or a list, each name looked up case-insensitively among the configured entries, a later
  entry replacing an earlier one as in the pwsh hashtable), `Get-EntryTier`,
  `ConvertTo-OptionalBool`, `Get-AgentBackend`, `Get-AgyExecutable`, `ConvertTo-AgentCommand`,
  `$AgyReadOnlyRegex` and `Get-AgyReadOnlyNote`, `Get-AgyDenial`, `Format-ModelLabel`,
  `ConvertFrom-ModelSpec`, `$TierSignals`, `Get-TaskTier`, `Get-TierSpec` and
  `Resolve-TargetModel`. The sequence and the backend lookup borrowed by 3.3 moved here from
  `plan.py`; `plan`, `gates`, `prompt` and the CLI import them from `models`. `task_tier` imports
  `plan_section_text` inside the function, because `plan` imports `models`.
- **`models` is wired.** It prints the table of targets, then the review, fix-round, fallback
  and arbiter lines, byte for byte. pwsh greys the targets already done (`Test-TargetDone`). The
  port prints no colour, so it does not ask; a repository on which `Test-TargetDone` would throw
  therefore does not fail `models` in Python. No test pins that case.
- **`doctor -Live` is wired**, which is how the agy translation is exercised under
  `--impl python` now. It picks the agy `reviewModel` first (else the first agy model named),
  translates the reviewer's claude flags with `convert_to_agent_command` (`--mode plan`, the one
  git allow rule, `useG1Credits` from `agyCredits`) and reads the answer, the denial or the exit
  code as pwsh does. Four new contract tests in `test_doctor.py` (marked `models`, `config`) run
  it against the fake agy on both implementations: the recorded `agy-review <model> plan` and the
  `--settings` JSON (invariants 6 and 7), `agyCredits`, a refused command (`PK_AGY_DENY`), and no
  agy model at all. pwsh never had a test of `-Live`. One difference, not pinned by any test: a
  `codeDir` that does not exist makes pwsh's `Push-Location` throw, uncaught; Python reports it as
  the run failing (exit 1, the OS error as the last line).
- **Deviation: the five `auto` tests of `test_models.py` are re-marked.** They drive `phasekit
  auto`, which needs the agent runs, the stream readers and the sequence, so with only `models`
  they could never pass against Python. They now also carry `streams`, `runs`, `sequence` (and
  `review` for the agy reviewer and the agy fix round), and run against Python once 3.14 lands.
  The task's Done-when (the reviewer's recorded argv, a run without credits) is met through
  `doctor -Live` above, which goes through the same `ConvertTo-AgentCommand` translation and the
  same fake agy.
- **The `.cmd` command line.** On Windows `shutil.which("agy")` finds `tests/fakes/agy.cmd` (a
  real install may be an `.exe` or a `.cmd` shim). `subprocess` hands a `.cmd` to cmd.exe through
  `list2cmdline`, which escapes a `"` as `\"`, and the read-only `--settings` JSON carries `|`,
  `<`, `>`, `&` and quotes. Probed before relying on it: the JSON reached the fake agy byte for
  byte, equal to what pwsh sends. `command_line()` is the single place to change should a real
  `.cmd` agy need other quoting.
- **JSON spacing.** `--settings` is `json.dumps(..., separators=(",", ":"), ensure_ascii=False)`,
  identical to pwsh's `ConvertTo-Json -Compress` for these values (checked against pwsh output,
  the allow rule included).
- **PowerShell semantics kept:** `-eq`, `-in` and `-contains` compare strings
  case-insensitively, so the flag translation lower-cases flag names (the original spelling is
  passed on); `[array]::IndexOf` is case-sensitive, so a flag's value is found case-sensitively,
  as in pwsh. `Get-AgyDenial` counts a `denied_actions` of `null` as one item (`@($null).Count` is
  1) and `[]` as none; a non-object `result` has no `denied_actions`.
- **Now selected:** with `models` in `ported.txt`, every test marked only with ported areas runs
  against Python: the tier, entry-override and refusal tests of `test_models.py`, the `models`
  output tests of `test_config.py`, the model tests of `test_doctor.py` (the `limits` one waits
  for 3.10) and the `-Live` tests.

## 3.9 Agent invocation and streams

- **`src/phasekit/streams.py`** ports `Reset-StreamClock`, `Format-StreamBlock`,
  `Write-StreamToolUse`, `Write-StreamToolResult`, `Write-StreamLine`, `Write-TargetSoFar`,
  `Write-AgyStreamEvent`, `Get-AgyConversationId` and `Add-LogLine` from `legacy/pwsh/lib/PhaseKit.ps1`, and
  `New-LogPath`, `Get-AutoJournalFile`, `Write-LogHeader`, `Get-NewestLog`, `Watch-Logs` and
  `Invoke-Logs` from `legacy/pwsh/bin/phasekit.ps1`. `logs [-Follow] [-Full]` is wired. The nine `streams`
  tests of `test_rendering.py` pass under `--impl python`. Eight are the golden files of 2.7
  (`test_logs_renders_a_recorded_stream`: the claude, claude-failed, agy and agy-quota logs, each
  plain and `-Full`). The ninth is `test_logs_reads_the_same_whatever_the_day`, the age line.
- **`-Follow` has no contract test.** No test in `tests/contract` runs `logs -Follow`, so
  `Watch-Logs` and the journal it follows are not pinned. It was checked by hand once, from
  scratch repos, against pwsh. The run covered the journal's last six lines, a journal line
  written while following, a roll-over to a newer log, and `auto-finished.txt` ending it. Both
  printed the same 50 lines and exited 0. A contract test for it is still to be written.
- **`src/phasekit/agent.py`** ports `Invoke-Agent`, `Start-StallGuard`, `Select-AgentProcess`,
  `Stop-StallGuard` and `Stop-ProcessTree`. No command calls `invoke_agent` yet: `run`, `reply`,
  `continue` and `finish` still answer "not ported yet" without `-DryRun`, and the runs and the
  sequence (3.13, 3.14) wire it. No contract test reaches it until then. It was smoke-tested by
  hand against the fake claude: the version line opens the log, the stream is rendered, and
  `CLAUDE_CONFIG_DIR` is put back. A stall guard of 0.02 min stopped a silent child. The tree
  stop took a child and its grandchild down through taskkill. With taskkill disabled, the walk
  alone did the same in 0.55 s, and the child's exit code read -1. Drive the fakes
  from a scratch repository, never from this one. A plain run of the fake claude writes
  `work.txt`, runs `git add -A` and commits `feat: A.1` in its working directory. Here it swept
  the uncommitted port into a stray commit, which was undone before the real one.
- **`Stop-ProcessTree` as 3.2 left it.** On Windows `taskkill.exe /PID <id> /T /F` is started
  directly from the system directory: `CREATE_NO_WINDOW`, stdin from DEVNULL, both outputs
  captured (drained as they come), and a 30 s bound, after which it is killed. Exit 0 or 128 ends
  it. Otherwise the walk runs, which needs no native command. It reads the processes from a
  toolhelp snapshot and the start times from `GetProcessTimes` (both through `ctypes`), skips a
  child older than its parent, and stops with `TerminateProcess` (exit code -1, as .NET's
  `Kill`). On Linux and macOS there is no taskkill: the walk reads `ps -A -o
  pid=,ppid=,lstart=,comm=` (with `LC_ALL=C`) and stops with SIGKILL, as `Stop-Process -Force`
  does.
- **Deviation: `src/phasekit/usage.py`, outside the blast radius.** `Write-TargetSoFar` prints the
  "so far" line under every DONE in `logs`, which the golden files pin. That line is made of
  `Get-LogSpend`, `Get-CostIncrement`, `Get-TargetSpend`, `Format-TokenCount` and
  `Format-SpendLine`, which belong to the usage area (3.11). Only those five are ported, into
  `usage.py`, which 3.11 extends. `net_double` is pwsh's `[string]` of a double (15 significant
  digits); `json_double` is `ConvertTo-Json`'s (the shortest round trip). They differ, and each
  is used where pwsh uses its own.
- **`Get-AgentLastWords` was ported in 3.7** (`prompt.agent_last_words`). Every caller is a
  command or a stop of a later task (`run`, `reply`, `continue`, the stops, the sequence), so
  nothing more is wired here.
- **`Copy-SessionToAccount` is left to 3.10.** `accounts.py` says the session copy belongs to the
  accounts. `invoke_agent` prints the account line and sets `CLAUDE_CONFIG_DIR` for a chosen
  account, but does not yet copy a resumed conversation across, and so never says "conversation
  <id> not found in any account". The place is marked in the code. Unreachable until 3.13.
  Done in 3.10: see there.
- **PowerShell semantics kept (rule 5):**
  - `$ErrorActionPreference = 'Stop'`: a `.Trim()` on a null or non-string value in an event ends
    the command. The port raises `StreamError` with pwsh's message, and `logs` reports it as pwsh
    does.
  - `$null | % { }` runs once and `foreach ($x in $null)` never does: a tool result whose `text`
    is null renders one empty part; an empty list renders none.
  - `switch` and `-eq` compare case-insensitively.
  - `Watch-Logs` reads `$parts[0..($parts.Count - 2)]`. With one part, `0..-1` is `0, -1`, so the
    same part prints twice. Kept.
  - `ConvertTo-Json -Depth 4 -Compress` for a tool's input under `-Full`: past the depth a
    container becomes its `[string]` form (`@{k=v}`, `System.Object[]`) with pwsh's warning line;
    an empty list prints nothing and a one-element list prints its element.
  - `logs`' age is `[math]::Round` (half to even) of the minutes, and `N0` groups with ",".
  - `PHASEKIT_NOW` freezes the clock (`streams.now`) as `Get-PhaseKitNow` does; a stamp without a
    zone is UTC.
  - `$LASTEXITCODE` is an Int32: a Windows exit code past 0x7FFFFFFF reads negative, as in pwsh.
- **Not ported, by choice (no test pins them):**
  - A timestamp that is a number (ticks), or a date string only `[datetime]` would parse rather
    than ISO 8601, renders with no stamp.
  - `ConvertFrom-Json` turns ISO-looking strings into `DateTime` values; the port keeps strings
    as strings. The renderer only reads them back as instants, so nothing shown differs.
  - A non-object agy `parameters` value: a string counts as its length, as pwsh's
    `.PSObject.Properties` sees it; a list's .NET properties are not replicated.
  - A `switch` on a list-valued event name runs once per element in pwsh; the port reads it as
    one value.
  - pwsh's depth warning is yellow; the port prints it plain, like every other line.
- **The agent's pipe.** pwsh switches the console to UTF-8 so the native command's output decodes
  right. The port reads the pipe as UTF-8 directly (`errors="replace"`), and merges standard
  error into standard output at the OS level (`2>&1`). Lines split on `\r\n`, `\r` and `\n`, as
  .NET's `ReadLine`. stdin is inherited, as `&` does.
- **When the rendering throws mid-stream** (or on Ctrl+C), the port stops the agent's tree before
  the error leaves `invoke_agent`, rather than leave it writing to a closed pipe. pwsh stops the
  native command with its pipeline.
- **The stall guard is a daemon thread** with an `Event` for `$state.stop`, and the tail is read
  from the end of the log (`Get-Content -Tail 2`), not the whole file. `Select-AgentProcess` takes
  the runner's children started at or after the launch, as pwsh must: its call operator gives no
  PID. On Linux and macOS `ps`'s `lstart` has whole seconds, so a start is taken as the end of its
  second, and `ps` itself is never picked.
- **Log files.** `Add-LogLine` retries what .NET reports as an `IOException` (a sharing violation,
  Windows error 32 or 33, or a missing folder) 50 times, 0.2 s apart, then counts the line as
  lost, as pwsh does. An access denial ends the command. `Get-NewestLog` orders by creation time
  where the system keeps one (`st_birthtime` on macOS and Windows); on Linux it takes the earlier
  of the change and modification times, as .NET does.
- **Write-Host** writes UTF-8 whatever the code page. A lone surrogate that claude's JSON can
  carry (`\ud83d` cut from its pair) is replaced with U+FFFD before writing, where pwsh's console
  writes a replacement character.
- **Now selected:** with `streams` in `ported.txt`, the nine rendering tests run against Python.
  The five `auto` tests of `test_models.py` still wait for `runs` and `sequence` (3.13, 3.14).

## 3.10 Limits and accounts

- **`src/phasekit/limits.py`** (new) ports `Get-LimitSignal`, `Get-LastAttemptTail`,
  `Get-StopReason`, `Get-ResetWaitMinutes`, `Wait-UntilDeadline`, `ConvertTo-AppleScriptLiteral`,
  `Send-PhaseKitNotice`, `Set-MachineAwake`, `Invoke-AgentRetries` and
  `Invoke-AgentWithLimitRetry`. It also ports `Get-PromptFilePrompt` and
  `ConvertTo-PromptFileArgs`, because the retry loop calls them on every run.
  - **`src/phasekit/accounts.py`** gains `Set-ActiveAccount`, `Copy-SessionToAccount`,
    `Get-AccountLimitsFile`, `Get-AccountLogin`, `Read-AccountLimitRecords`, `Read-AccountLimits`,
    `Set-AccountLimited` and `Select-FreeAccount`.
  - **`account`** (`Invoke-Account`) is wired in `cli.py`: the list, `account <name>` and
    `account next`.
  - D1 holds: `account`, `switchAccounts`, `limitFallback` and `agyCredits` are unchanged.
- **Selected under `--impl python`, all passing.** With `limits` in `ported.txt` these run:
  - `test_limits.py::test_the_accounts_are_the_claude_directories_with_a_login_or_a_conversation`
  - `test_limits.py::test_an_account_is_chosen_by_name_and_remembered`
  - `test_limits.py::test_next_cycles_through_the_accounts`
  - `test_limits.py::test_an_unknown_account_is_refused_and_the_choice_left_alone`
  - `test_limits.py::test_a_spent_account_is_shown_and_choosing_it_by_hand_clears_the_record`
  - `test_doctor.py::test_doctor_checks_every_account_with_switch_accounts`. 1.9's doctor has
    been complete since 3.4. This test only waited for the `limits` area.
  - They mirror `legacy/pwsh/tests/accounts.tests.ps1` and the account cases of `legacy/pwsh/tests/models.tests.ps1`.
  - 156 of the 343 contract tests are now collected under python.
  - `test_config.py::test_the_models_summary_reads_every_switch` is also marked `limits`, but
    it waits for `review` (3.12).
- **Deviation: eight `test_limits.py` tests re-marked.** These eight drive `auto`:
  - `test_a_usage_limit_is_waited_out_until_another_account_is_chosen`
  - `test_switch_accounts_carries_the_same_conversation_on_to_another_account`
  - `test_with_every_account_spent_the_target_goes_to_the_fallback`
  - `test_without_switch_accounts_a_limit_goes_straight_to_the_fallback`
  - `test_an_expired_login_on_the_next_account_is_passed_over`
  - `test_an_expired_login_with_nowhere_to_go_stops_and_says_how_to_log_in`
  - `test_limit_fallback_hands_the_target_over_with_a_prompt_that_says_why`
  - `test_a_limit_in_a_fix_round_hands_over_what_the_reviewer_said`

  Their only area was `limits`, so once `limits` was in `ported.txt` they would have run against
  a python `auto` that is not there yet. They are now marked `streams`, `runs` and `sequence`,
  and the fix-round one also `review`, as 3.8 did for the `auto` tests of `test_models.py`. They
  still run, and pass, under pwsh. They become python tests with 3.13 and 3.14.
- **The retry loop is not reachable from the CLI yet.** Only `run`, `reply`, `continue`, `finish`
  and the sequence call it (3.13, 3.14). It was compared with pwsh's `Invoke-AgentRetries`,
  branch by branch, by reading. It was also smoke-tested once by hand, from a scratch repository
  (L16), against the fake claude:
  - setup: `switchAccounts` on, accounts `.claude` and `.claude-b`, and
    `PK_CLAUDE_LIMIT_ACCOUNTS=.claude`;
  - calls: `run` on `.claude`, then `resume` on `.claude-b`;
  - account file: `b`;
  - `.claude` was recorded as limited until the reset the message names;
  - exit 0.
- **Deviation: `src/phasekit/agent.py`, outside the blast radius.** This is the place 3.9 marked.
  For a chosen account, `invoke_agent` now copies a `--resume`d conversation into that account
  with `copy_session_to_account`. When the conversation is in no account, it says "conversation
  <id> not found in any account - the resume will fail", as `Invoke-Agent` does.
- **`set_machine_awake` moved** from `cli.py` (3.7) to `limits.py`, which the plan names for
  keep-awake. `cli.py` imports it from there, and its behaviour is unchanged.
- **Fixed from 3.4: the order of the accounts.** `claude_accounts` sorted the names ordinally.
  pwsh's `Sort-Object { $_.name -ne 'main' }, name` follows the culture: `_` before `-` before
  `.` before digits before letters, case-insensitive. So `.claude-_x` came after `.claude-1` in
  the port and before it in pwsh. `accounts._culture_key` approximates that order for names made
  of ASCII. It is also the order of `account next` and of the free-account search.
- **Notices, as close as the stdlib allows:**
  - **The Windows sounds.** pwsh plays `SystemSounds.Exclamation` or `Asterisk`. The port calls
    `winsound.MessageBeep` with `MB_ICONEXCLAMATION` or `MB_ICONASTERISK`, the same system
    sounds. There are three, 0.8 s apart, as in pwsh.
  - **The Windows balloon.** pwsh draws the tray balloon with `System.Windows.Forms` in-process.
    Python cannot load those assemblies. A child `powershell` (or `pwsh`) runs the same lines
    instead, with the title, text and icon passed in environment variables
    (`PHASEKIT_NOTICE_TITLE`, `PHASEKIT_NOTICE_TEXT`, `PHASEKIT_NOTICE_ICON`), so no text is
    parsed as source. It waits the same 12 s.
  - **macOS and Linux** match pwsh: `afplay`, then `osascript` with `apple_script_literal`, or
    `notify-send --urgency=... --expire-time=30000 --`, with the bell as the last resort.
  - Every part is best-effort, as pwsh's bare `catch` makes it.
- **PowerShell semantics kept (rule 5):**
  - **Duplicate keys.** pwsh 7.6's `ConvertFrom-Json` takes the very same key twice, the last one
    winning. It refuses two keys that differ only in case, and an empty key.
    `accounts.from_json_object` does the same at every depth. Two places use it: `limit_signal`
    (one JSON line of the stream) and `read_account_limit_records` (`account-limits.json`). A
    refused line is not a signal. A refused file reads as no records.
  - **`[string]` of a value.** A non-string `result`, `error` or text in a stream line goes
    through `streams._s`, so an object reads `@{k=v}` and is matched as pwsh matches it.
  - **Case.** `-match` and `-eq` are case-insensitive. `[array]::IndexOf` (the `-p` and
    `--resume` lookups) is case-sensitive.
  - **Zoneless times.** A time in `account-limits.json` with no zone is read as UTC and shown in
    local time, as `ConvertFrom-Json` makes it.
  - **Writes.** `account-limits.json` is written by `ConvertTo-Json`'s rules. Its bytes matched
    pwsh's in the hand check. The countdown lines are appended like `Add-Content`: UTF-8 with no
    BOM, each ending in `os.linesep`.
- **Passed explicitly instead of script state:**
  - `allow_credits` (`agyCredits`) and the stall guard are read from the `Config` given to the
    loop. pwsh keeps them in `$script:` variables. `stall_minutes` is always
    `float(cfg.stall_minutes)`. pwsh checks for null first, but the config always holds a number.
  - The loop's own flags live in `limits.LIMITS`: `AllowLimitFallback`, `LimitFallbackPending`,
    `LimitFallbackList` and `LastStopReason`.
- **Not ported, by choice (no test pins them):**
  - In `account`'s list, a spent account's "back ~`ddd HH:mm`" uses the culture's day name in
    pwsh. `%a %H:%M` in the port is English.
  - `Read-AccountLimits` reads an ISO time. A date only `[datetime]` would parse is skipped.
    So is a record whose value is a list.
  - `Copy-SessionToAccount`'s `Test-Path` would expand wildcards in a session id. The port tests
    the literal path. Session ids are UUIDs.
  - `Copy-SessionToAccount` lists an account's project folders with `Get-ChildItem` and no
    `-Force`, which skips hidden ones. `os.scandir` in the port lists them too. Claude never makes
    a project folder hidden. The account list itself uses `-Force` in pwsh, and matches.
- **Hand checks (not contract tests), each pwsh against python, from scratch folders:**
  - **The pure functions.** 43 log tails, each compared for the signal with and without
    `-RuntimeOnly` and for the stop reason. 14 reset messages, 6 line lists for the last attempt
    and 4 AppleScript strings. The tails include empty and odd JSON (`{}`, `[]`, lists, numbers,
    `null`, nested objects, keys that differ in case, an empty key and a repeated key).
    0 differences.
  - **The accounts.** Each side got the same claude home: `.claude`, `.claude-b`, `.claude-c`
    with two sessions (one with a side folder, one with a side file), `.claude-_x`, `.claude-1`,
    `.claude-Zed`, `.claude-bad name` and a folder that is not an account. The steps were:
    - `Set-AccountLimited` for eight names, case variants and an unknown one included;
    - `Select-FreeAccount` for nine excludes, then again after a login change;
    - old-shape and mixed records read back;
    - `Copy-SessionToAccount` in seven cases.

    0 differences in 68 output lines and 44 files and folders, after the sort fix above. The
    `account-limits.json` bytes were identical.
  - **The record reader.** Six `account-limits.json` files: exact duplicates at the top and
    nested, case-different keys at the top and nested, an empty key, and a bare time repeated as
    an object. 0 differences.

## 3.11 Usage and forecast

- **`src/phasekit/usage.py`** gains `Get-TargetLogStats`, `Get-RateLimitReadings`,
  `Read-LogReadings`, `Get-AccountReadings`, `Get-RunPace`, `Get-Percentile`,
  `Get-ModelCostRatio`, `ConvertFrom-UnixSeconds`, `ConvertTo-UnixSeconds`, `Read-LogUsage`,
  `Get-UsageHistory`, `New-SpendIndex`, `Get-SpendBefore`, `Get-FirstRequestAfter`,
  `Get-SpendBetween` and `Format-Duration`. `Get-RateLimitReadings` is not in the task's list, but
  both log readers call it. `Get-LogSpend`, `Get-CostIncrement`, `Get-TargetSpend`,
  `Format-TokenCount` and `Format-SpendLine` were already there (3.9).
- **`src/phasekit/forecast.py`** (new) ports `Get-AllowanceModel`, `Invoke-ForecastWalk`,
  `Get-CompletionForecast`, `ConvertTo-ForecastSummary`, `Format-ForecastLines`,
  `Format-AccountLines` and `Get-DashboardFrame`.
- **`spend`, `forecast [-Json]` and `dashboard [-Watch]`** are wired in `cli.py` (`Show-Spend`,
  `Invoke-Spend`, `Invoke-Forecast`, `Show-Dashboard`, `Invoke-Dashboard`, `Get-ProgressBar`,
  `Limit-Text`). The renderers (`Show-Spend`, `Show-Dashboard`, `Get-ProgressBar`) have since
  moved, unchanged, to `dashboard.py`; the handlers stay in `cli.py`.
- **Deviation: `src/phasekit/auto.py` (new), outside the blast radius.** The dashboard's "runner"
  line is made of `Get-RunnerFile` and `Get-RunnerState`, which belong to the sequence (3.14). Only
  those two are ported, into the module 3.14 names, as 3.9 did with the usage functions. The
  process and its start time come from `agent._processes` and `agent._start_of`.
- **What the contract tests cover:**
  - `test_forecast.py`, all seven now under `--impl python`:
    - `test_spend_reads_a_targets_cost_back_out_of_its_log`;
    - `test_spend_counts_every_attempt_of_a_target`;
    - `test_spend_with_no_log_measures_nothing`;
    - `test_forecast_json_without_a_finished_target_is_unavailable`;
    - `test_forecast_json_from_a_finished_target`;
    - `test_forecast_says_so_when_there_is_nothing_to_measure`;
    - `test_forecast_says_so_when_nothing_is_left`.
  - The three dashboard golden files of `test_rendering.py` (`test_dashboard_mid_sequence`,
    `test_dashboard_stopped_and_killed`, `test_dashboard_finished`) are also marked `runs`. They
    stay deselected under python until 3.13. They were run by hand (see below).
  - No contract test checks `-Watch`, an account line with another window's reading, the
    forecast with `limitFallback` or `switchAccounts`, or a usage cache written by the other
    implementation. The hand checks below cover all but `-Watch`.
- **PowerShell semantics kept (rule 5):**
  - **Sort-Object is not stable.** It is .NET's introspective sort, which keeps equal keys in
    input order only up to 16 items. The forecast sorts allowance events that share a time, so the
    order of the ties changes which reading counts. `usage.net_sort` is the same sort (median of
    three, Hoare partition, insertion sort at 16 items, heap sort past the depth limit). It put
    equal keys in pwsh's order in six data sets of 17 to 5,000 items, ascending and descending.
    Text sorts with `accounts._culture_key`.
  - **Times as ticks.** Times that pwsh subtracts (log timestamps, file times, the stamps in log
    names) are kept as .NET ticks. A difference in minutes is then the same double as
    `TimeSpan.TotalMinutes`. A unix time is whole milliseconds, as `ToUnixTimeMilliseconds` gives;
    `ConvertFrom-UnixSeconds` rounds to even, as `[int64]` does.
  - **Number formats.** A standard format (`F`, `N`, `P`) rounds the double's exact value, ties to
    even; Python's own format does the same. A custom format (`'0.00'`, `'0'`) first rounds to 15
    significant digits, then half away from zero: 2.675 is `2.68`. `[Math]::Round` is
    `round_even`.
  - **Case.** Every pwsh hashtable here is case-insensitive (`CaseInsensitiveDict`), and so are
    `-eq`, `-match` and `-in`. `Select-Object -Unique` is case-sensitive.
  - **`Group-Object resetsAt`** keeps the groups in the order they first appear, then sorts them
    by the number their name parses back to.
  - **`@($null)` is one null.** A cache entry without `requests` adds one request at time 0, and
    one without `limits` adds a null event, as in pwsh.
  - **JSON.** A `rate_limit_event` line, the usage cache and the runner mark are read with
    `accounts.from_json_object`: the same key twice is taken, keys that differ in case are refused.
    A line that is not JSON is read with the patterns. A field `[double]` cannot convert throws,
    and the dashboard's `try` drops the forecast, as pwsh's does.
- **`usage-cache.json`** has the same shape and the same entry key
  (`v3|<name>|<length>|<LastWriteTimeUtc.Ticks>`). The port writes it with `ConvertTo-Json
  -Compress`'s escapes and doubles, ending in the platform's line break. pwsh writes the entries in
  a plain hashtable's order, the port in file-name order, so the bytes differ only in the order of
  the entries. Each implementation takes the other's file as a cache hit.
- **`forecast -Json`** is written in `ConvertTo-Json`'s indented layout, with the platform's line
  breaks inside and after it, as `[Console]::Out.WriteLine` writes them.
- **Decisions:**
  - **The culture.** pwsh writes some numbers and times in the current culture. The port writes
    them as en-US, whose numbers are the invariant culture's:
    - `spend`'s weighted figures (`{0:N1}M`) are `0.2M`. pwsh writes `0,2M` on an it-IT machine.
      The contract test accepts both.
    - The forecast's `{0:p0}` is `31%`, as en-US and it-IT write it. The invariant culture would
      write `31 %`, and pwsh on Linux without a `LANG` runs in it: since the first CI run on Linux
      (2.0.0, before its release) pwsh writes `31%` in every culture too.
    - The `dd/MM HH:mm` of the dashboard and the ISO times of `-Json` use `/` and `:`, as en-US
      and it-IT do.
  - **The order of the account lines.** `Get-AccountReadings` returns a plain hashtable, so pwsh
    lists an account that has readings but no directory in .NET's hash order, which changes with
    every process. The port lists them in the order the logs first name them. Known accounts come
    first in both.
  - **Lengths.** `Limit-Text` and the header's width count UTF-16 code units in pwsh and code
    points in the port. They differ only outside the Basic Multilingual Plane.
  - **`-Watch`** clears the screen with an ANSI sequence when stdout is a console, and writes an
    empty line when it is not. pwsh uses `Clear-Host` and falls back to `Write-Host ''`. Ctrl+C
    ends the watch with exit 0.
  - **Errors.** What `Get-DashboardFrame` throws (an autoSequence it refuses, a git failure) goes
    to stderr, and the command exits 1. A live runner mark with no `started` stops `dashboard`
    after the lines already drawn, with pwsh's "You cannot call a method on a null-valued
    expression.", exit 1.
- **A bug kept (rule 5), pinned by no contract test.** `Show-Spend` lists a target's logs with
  `-Filter "phase-<name>-*.log"`, so `A.1` also counts the requests and cost of a target named
  `A.1-x`. Its attempts column comes from `Get-TargetLogStats`, which does not. The port does the
  same.
- **Hand checks (not contract tests), each pwsh against python:**
  - **Read-LogUsage on real logs.** This repository's 59 phase logs (99 MB), copied with their
    times into two scratch folders. Each implementation wrote `usage-cache.json`. All 59 entries
    were equal value for value, the doubles included, and both files were 1,461,544 bytes. Then
    the two files were swapped, and each implementation read the other's as a cache hit (3,617
    requests, 1,968 allowance events, the same USD per weight unit).
  - **The forecast internals.** The same history and the same rows (all but four targets done,
    one running, every third on sonnet), at three fixed times with `-Elsewhere none`, and at one
    with `account` and `fallback`. Compared: each window's size, use, reading, reset and reading
    count; the three finish times in ticks, their waits and work minutes; the summary; and the
    forecast lines. 0 differences.
  - **The dashboard golden files**, run with `runs` added to `ported.txt` for that run only:
    3 passed.
  - **This repository, with the clock frozen by `PHASEKIT_NOW`** (42 targets, 13 left):
    - `forecast -Json` was byte-identical.
    - `forecast` printed the same text.
    - `spend` differed only in the culture of the weighted figures.
    - `dashboard` differed only in the context of the running target, whose log (this task's
      own) grew between the two runs.
- **Noticed, not acted on:**
  - `steps` and `plan` could now be wired, since the frame they draw exists (3.3's note). The
    task does not name them, and their contract tests are marked `sequence`, so they still say
    "not ported yet".
  - `log_spend` still reads its JSON with `prompt._no_duplicates`, which refuses an exact
    duplicate key that pwsh takes (3.10's report).

## 1.15 The loop guard and the context notice (both implementations)

A fix task, not a port: the behaviour is new in pwsh and copied into Python in the same commit.
In Python: `src/phasekit/loopguard.py` (the pwsh section "Compaction: the context notice and the
loop guard" of `legacy/pwsh/lib/PhaseKit.ps1`, function for function), the guard in `agent._guard_line` and
`invoke_agent` (Invoke-Agent's render block), its branch in `limits.invoke_agent_retries`,
`prompt.common_args(config, target)` (Get-CommonArgs -Target), the compaction line in
`streams.write_stream_line`, the hidden `context-notice` command, and the compaction note in
`status` and on the dashboard's running row.

- **Decisions** (the task leaves them open):
  - A "pair" is two compactions in a row with the same fingerprint of codeDir (below). After
    the guard acts, the next pair is two new compactions; any
    change to the tree sets the pair and stretch counts back to 0, since the agent is writing.
  - Pairs 1 and 2 resume the same conversation with the nudge; pair 3 starts the fresh one.
    Each resume raises the ceiling from the one in force: 400k -> 600k -> 900k (1.5 times, at
    most 900k, never lowered; no change when `autoCompact` is "auto"). The fresh conversation
    goes back to the configured ceiling. The raised ceiling is carried by every resume of that
    conversation (a usage-limit wait included) until a fresh conversation.
  - The watchdog's nudge does not raise the ceiling (it is not about compaction). Its fresh
    conversation is counted against `maxContextRestarts` too, like the loop guard's.
  - None of the guard's actions count against `maxRetries`: each conversation gets at most three
    pairs or two stretches, and fresh conversations are bounded by `maxContextRestarts`. With
    none left, the run stops, writes why in the log and the journal, and sends a notice.
    Nor are they bounded by it: the retry loop also runs while the guard has an action pending,
    whatever `$attempt` says. Until the second review's finding it ran only
    while `$attempt -lt maxRetries`, and stall resumes and usage-limit or connection waits raise
    `$attempt`; with them used up, a guard stop was a bare exit 1, with no nudge, no fresh
    conversation and no line anywhere. Tested in `legacy/pwsh/tests/loopguard.tests.ps1` ("retries spent",
    a stubbed `Invoke-Agent` with `maxRetries` 1: a stall, then the watchdog, a third pair, or a
    third pair with no restart left), five of whose six checks fail on the old loop. The Python
    loop (`limits.invoke_agent_retries`) was checked by hand on the same cases, old and new.
    `phasekit auto` then treats that stop as it treats a full context window with no restart
    left: a non-zero exit with no diagnosis, so one resume of the same conversation, then a stop.
  - The guard is off for read-only runs (`--allowedTools`: the reviewer, the arbiter): they never
    change the tree, so it would only ever see a loop. Only `Invoke-Run` gives the hook.
  - The watchdog looks at the tree as lines arrive, at most every tenth of `noProgressMinutes`
    (between 1 and 30 s). A silent agent is the stall guard's.
  - "Looping" in `status` and on the dashboard is read from the log: the guard writes
    `{"type":"phasekit","subtype":"loop_guard","state":"looping"|"working"|"ended"}` lines (a
    phasekit event, which every log reader already skips, like `log_lines_lost`). The newest log
    of a target decides.
  - The hook's command is the implementation's own: `pwsh -NoProfile [-ExecutionPolicy Bypass]
    -File <legacy/pwsh/bin/phasekit.ps1>` or `<python> -m phasekit`, then `context-notice "<target>"
    compact|resume -Config "<phasekit.json>"`, quoted for a POSIX shell (Claude Code runs a hook's
    command in `sh` on macOS and Linux and in Git Bash on Windows; Python quotes it with
    `shlex.join`), paths with forward slashes, since Git Bash strips backslashes. A Windows host
    with only PowerShell (no Git Bash) is not supported, in either implementation. The source
    comes as an argument, one hook entry per matcher, because reading the hook's stdin could hang
    a run by hand or a test whose stdin never closes.
- **Deviations from the task's text:**
  - **The cut.** The task says the notes are cut at 30,000 characters. Claude Code caps a hook's
    plain output at 10,000 characters and replaces anything longer with a file path and a
    2,000-character preview (https://code.claude.com/docs/en/hooks, read 2026-11-22). So the
    notice the hook prints stays under 9,500 characters in all, the notes giving way first; the
    30,000 cut applies to the fresh conversation's hand-over prompt, which has no such cap.
  - **The fingerprint is more than the porcelain status** (the task says "the porcelain status
    and HEAD"). The status names a file's state, not its content: ` M lib.ps1`, `?? notes.txt`
    and `?? src/` stay the same while the agent keeps writing them, so a working agent read as a
    looping one, and the watchdog made the same mistake (the reviewer's finding, fix round 1).
    The fingerprint is now HEAD, `git status --porcelain -z -uall` (every untracked file named,
    no name quoted), and each listed file's size and last write time (.NET ticks in pwsh,
    `st_mtime_ns` in Python: it is compared only within one run, never across). A rename's
    source name is skipped, as it is not a file. Tested in pieces in
    `legacy/pwsh/tests/loopguard.tests.ps1` (an untracked file grown, a file added to an untracked
    directory, a dirty tracked file edited again, a staged rename), and end to end with
    `PK_COMPACT_WRITE` `same`, `dir` and `tracked` and with `PK_BUSY_WRITE` (pwsh and contract).
    The Python fingerprint was checked by hand on the same four cases, and the three content
    cases were checked to read as "no change" with the old `HEAD|status` fingerprint.
  - **The watchdog measures on the runner's clock.** When the runner falls behind the agent's
    output, the lines it is still reading carry a tree the agent has long finished with, and
    the delay counts as idle time. Under the full parallel contract suite the runner was a
    minute behind, and `PK_BUSY_WRITE` at a 12 s watchdog was nudged after its work was done.
    At the default 120 minutes no runner falls that far behind, so the guard is left as it is.
    The Python fake instead goes on editing until the runner has logged every line it printed.
  - **Index lock.** The fingerprint and the notice read git with `--no-optional-locks`. With a
    plain `git status`, the runner took `index.lock` while the agent's own `git commit` ran, and
    the commit failed (the fake claude's first end-to-end run left the work staged).
- **Tests.**
  - `legacy/pwsh/tests/loopguard.tests.ps1` (pwsh, the pwsh fakes): the ceiling (400k, 600k, 900k, 950k
    kept, no number), `Test-CompactionLine`, the config defaults and the refusal of a bad
    `noProgressMinutes`, agy losing the hook's `--settings`, the notice (rule, tree, diff stat,
    notes, the 30,000 cut, the 9,500 bound, a missing notes file), `phasekit context-notice`, the
    hook's JSON and its command run, `Get-CompactionSummary` and `Format-CompactionNote` on
    written logs; then `auto` with `PK_COMPACT=2` (resume, 600k, the nudge, the hook on every
    call, journal and log lines, `status`), `2,2,2` (400k/600k/900k/400k, the notes in the fresh
    prompt), `2,2,2` with `maxContextRestarts` 0 (the stop), `3` with `PK_COMPACT_WRITE`
    (nothing), and the watchdog with `noProgressMinutes` 0.05 (`PK_BUSY=6,6`) and 0.
  - `tests/contract/test_loopguard.py`: in ported areas, so held by `--impl python` now:
    `test_the_context_notice_has_the_rule_the_tree_the_changes_and_the_notes`,
    `test_the_hooks_notice_stays_under_its_cap_and_a_missing_notes_file_is_asked_for`,
    `test_a_run_gets_a_hook_that_prints_the_notice_after_a_compaction_and_a_resume` (it runs the
    hook's command from the shell), `test_no_progress_minutes_must_be_a_number`,
    `test_status_shows_each_targets_compactions_and_looping`,
    `test_a_compaction_has_a_line_of_its_own_in_the_log`. Marked `runs` and `sequence`, so they
    wait for 3.13/3.14 under Python: `test_two_compactions_with_no_change_resume_with_a_nudge_and_a_higher_ceiling`
    (the Python fake hangs 90 s, and the test checks that the guard stopped it before then),
    `test_a_third_pair_starts_a_fresh_conversation_handed_the_notes`,
    `test_compactions_with_work_between_them_change_nothing`,
    `test_the_progress_watchdog_nudges_once_then_starts_a_fresh_conversation`.
  - `test_config.py` and `test_prompt.py` compare dry-run command lines without the trailing
    hook argument (`conftest.without_hook`), since it names each implementation's executable.
  - **Hand check, not a test:** the Python guard in `limits.invoke_agent_with_limit_retry`, driven
    against the Python fake in a scratch repository with `PK_COMPACT=2,2,2` and with
    `noProgressMinutes` 0.05 and `PK_BUSY=90,90`: the same calls, ceilings, prompts, journal and
    log lines as pwsh. Python has no `run` yet (3.13), so no contract test can reach it.
- **The fakes** learn `PK_COMPACT`, `PK_COMPACT_WRITE`, `PK_BUSY` and `PK_LOOP_SECONDS`, and write
  every call's `--autocompact` and `--settings` to `flags.txt` (tests/README.md). The Python fake
  also writes `outlasted.txt` when a hang or a busy stretch runs to its end. The tests check that
  file, not the clock: a first cut that asserted "under 85 s" failed under the full parallel
  suite (130 s), even though the guard had stopped the agent. With `PK_COMPACT_WRITE`, the
  Python fake writes each draft only once the runner has logged the line after that compaction
  (the runner handles its lines in order, so the guard has looked at the tree by then); a fixed
  1.5 s sleep let a loaded runner see two compactions on the same tree. The watchdog test uses
  `noProgressMinutes` 0.2: at 0.05 a loaded machine's real work outlasted the 3 s.

## 1.16 An error mid-run is resumed (both implementations)

A fix task, not a port. The cause is fixed in pwsh. The resume is new in pwsh, and Python gets
the parts that live in the areas it already has.

- **The cause, found.** It is PowerShell issue 27947
  (https://github.com/powershell/powershell/issues/27947, read 2026-11-23). `Add-Content` and
  `Set-Content` first open the file for reading and writing, to detect its encoding. When that
  open meets a holder, they retry for writing alone, but still build a `StreamReader` on the
  write-only stream. That throws `ArgumentException: Stream was not readable.`
  (`GetContentWriterArgumentError`). Measured on pwsh 7.6.10:
  - A holder that shares only writing, whatever its own access, makes every `Add-Content` throw it.
  - A reader that shares only reading (`[IO.File]::ReadAllText` in a loop) racing an
    `Add-Content` loop caused 26 such throws in 8 s, beside 4,128 `IOException`s.

  `Add-LogLine` retried an `IOException` only. The `ArgumentException` went out of the render
  block and the pipeline `& $exe @runArgs 2>&1 | ForEach-Object $render`, and `Invoke-Agent`
  threw. pwsh does not stop a native command when the pipeline reading it throws (measured: the
  child and its own child were both still alive). So the agent went on as an orphan.

  This matches all three stops. The message was the plain "Stream was not readable" that a
  cmdlet's error gives; a `throw` in the render block reads "Program 'claude.exe' failed to
  run: ...". The stops came mid-stream, and the agent was left running. Reproduced with a fake
  claude that holds its log this way: on the lib before this task, `phasekit run` exits 1 with
  "Stream was not readable", and `Invoke-Agent` throws it (a scratch check, and the contract test
  below).
- **Who held the log: not found.** The stable installation (5de7034) reads the live log only
  through readers that share writing: the stall guard's `Get-Content -Tail`, the follower and
  `Read-LogUsage`. Measured, `Get-Content -Tail`, `Get-Content -Raw` and `Select-String` cause no
  such race. So the holder was outside phasekit. Likely candidates are the search indexer or an
  antivirus scanning a file under Documents, or the external supervisor reading the log. The fix
  does not depend on which one it was.
- **Ruled out as the cause:**
  - The stall guard: it runs in a thread job, whose errors never reach the runner.
  - phasekit's own readers of the log (above).
  - The stdin handling: claude inherits the runner's stdin, and agy's is closed with `@() |`. A
    failing stdin shows when the agent starts, as "Program ... failed to run", not mid-stream.
  - The native command's own output reader: no part of the message points there, and the
    reproduction through `Add-Content` gives the very message.
- **The fix:** `Add-LogLine` opens a `FileStream` itself (Append, Write, sharing
  ReadWrite|Delete) and writes the same bytes `Add-Content` did: UTF-8 without a BOM, and
  `[Environment]::NewLine`. A relative path is read from PowerShell's location, as before.
  `Write-AutoProgress`, the session file and the stall note still use the cmdlets. A throw
  there is now resumed like any other error mid-run (below), and the journal's was already
  caught.
- **Python is not affected.** `open(..., "a")` asks for writing only, which such a holder
  shares. Hand check: 200 lines printed while the Python fake held the log all reached it
  through `streams.add_log_line`. Left as it was. Python's `open` does not share deletion, and
  pwsh's append now does. A holder asking for delete access would make Python wait and retry.
  Noticed, not changed.
- **The resume (pwsh, `legacy/pwsh/bin/phasekit.ps1` `Invoke-Auto`).** `Invoke-RunResuming` wraps every
  `Invoke-Run` of a step. That covers the run, the hand-overs and limit waits of
  `Invoke-RunWithFallback`, a fix round, the arbiter's answer, the unfinished-work answer, and
  the network-error retry loop. Decisions (the task leaves them open):
  - The errors are counted per target, over all its steps, for the life of the runner. A
    restarted runner counts from 0.
  - The waits are 30 s and 120 s (`$script:RunErrorWaits`, `Get-RunErrorWait`). The third error
    is the stop, and the journal counts "(1 of 3)".
  - The resume is a `continue` of the session pinned in the target's session file, not of
    `$script:SessionId`, which is not reset between targets. With no pin, there is nothing to
    resume, and the error is the stop.
  - `$script:AgentLaunched` is reset before every attempt. A fix round that cannot start is
    then a refusal as in 1.13, and not an error mid-run to resume.
  - Steps with a catch of their own (a fix round, the answers, the arbiter's step) used to
    swallow an error and go on to verification. On the error the runner gave up on
    (`$script:RunGaveUp`, a third or one with no pin), they now stop with Get-RunFailureStop's
    note ("the honest stop with today's note"). Any other error goes through them as before.
  - The network-error retry loop's resume had no catch: an error there ended the process with
    no stop note, the runner mark left behind. It now goes through the same resume and stop.
  - When the agent had been launched, the stop note also carries a `--- the error, in full ---`
    block. "could not start" keeps 1.13's note exactly.
  - The journal gets one line that says what happened and what happens next, then the whole
    error, one indented journal line each. The log gets `[phasekit] The run stopped on an error:
    <message>`, then `[phasekit]   <line>` per line: the exception with its .NET stack, then
    `where in phasekit:` and the script's stack (`Format-RunError`). `Invoke-Agent` writes the
    log, since it holds the log's path. `Invoke-Auto` writes it only for an error thrown outside
    the pipeline.
  - The agent's process tree is stopped in `Invoke-Agent`'s catch (`Select-AgentProcess` since
    the launch, as the loop guard does), before the error goes on up. A plain `phasekit run`
    gets that too.
- **Deviation: a test hook.** The task asks the fake claude to "make the runner's read throw
  mid-stream". Once the cause is fixed, nothing a fake does from outside the runner makes the
  read throw. So the runner reads `PHASEKIT_TEST_STREAM_FAULT`, for tests only, as it reads
  `PHASEKIT_NOW`: the line of the agent's output that is exactly that text makes the read fail.
  In pwsh, that is `Write-Error -Exception ([ArgumentException] 'Stream was not readable.')
  -ErrorAction Stop`, the same exception, message and stack as the real one. In Python, it is
  `ValueError("Stream was not readable.")`. The fake prints the line (`PK_STREAM_FAULT`). The
  real cause has a fake of its own (`PK_LOG_HOLD`).
- **Python (`src/phasekit/agent.py`), now:** the hook in `_stream`, and `invoke_agent`'s
  `except`. That writes the traceback to the log (`format_run_error` and `write_run_error_log`;
  the traceback says both what pwsh's two parts say) and sets `AGENT.error_logged`. The tree
  was already stopped by `_stream` (3.9). Its comment said pwsh did the same, which was wrong
  until this task. One difference is left as 3.9 had it: Python stops the tree on any
  `BaseException`, Ctrl+C included, while pwsh's catch does not run on Ctrl+C.
- **For 3.14 to copy:** `Get-RunErrorWait`, `Invoke-RunResuming`, `Write-RunErrorJournal`,
  `Stop-OnRunError`, and the `$script:RunGaveUp` checks at the fix round, the unfinished-work
  answer and both arbiter steps. Python has no runner loop yet, so nothing in it can resume.
- **Tests.**
  - `legacy/pwsh/tests/logshare.tests.ps1`, section "a holder that shares writing but not reading (1.16)".
    Holders with access Read and with ReadWrite, both sharing Write: no throw, and the line
    lands. The four checks fail on the old `Add-LogLine` with "Stream was not readable."
    Section "the bytes are the ones Add-Content wrote": the same bytes for three lines
    (accented, empty, plain), and a relative path.
  - `legacy/pwsh/tests/midrun.tests.ps1`, with a stub claude that is a process of its own, and detached
    sequences:
    - "when to resume": `Get-RunErrorWait`'s six cases.
    - "the whole error": `Format-RunError`.
    - "an error reading the agent's output": `Invoke-Agent` throws the `ArgumentException`, the
      stub is not left running, and the log has the header, the exception and `at Invoke-Agent`.
    - "a holder of the log that shares only writing (the cause)": no throw, exit 0, all 200
      lines logged. With the old `Add-LogLine` this throws (hand check).
    - "one error in a detached sequence": run s1, then resume s1 at least 29 s later; the
      journal line and the whole error; no agent left; merged; no stop note.
    - "a refusal to start (1.13)", in the foreground: "could not start", no call, no resume,
      the error in the journal, the 1.13 note.
    - "a holder of the log in a detached sequence": one call, no error, merged, all lines logged.
    - "three errors in a detached sequence": three calls on s1; the "(1 of 3)", "(2 of 3)" and
      "(3 of 3)" lines; the stop note with the whole error; the stack in the last log; three
      agents, none left; none outlasted; mark cleared; nothing merged.
  - `tests/contract/test_midrun.py`. All five need the runs area, so under `--impl python` they
    wait for 3.13 (single runs) and 3.14 (sequences):
    - `test_an_error_mid_stream_stops_the_agent_and_the_log_says_where_it_was_thrown`
    - `test_a_holder_of_the_log_that_shares_only_writing_does_not_stop_the_run` (Windows; fails
      on the old lib)
    - `test_an_error_mid_stream_is_resumed_in_the_same_conversation_and_the_target_merges`
      (the two logs' init events name the same session)
    - `test_a_third_error_mid_stream_is_the_stop_with_the_whole_error`
    - `test_a_refusal_to_start_is_still_could_not_start_with_no_retry`
  - **Hand checks, not tests:** Python's `invoke_agent` against the Python fake with
    `PK_STREAM_FAULT=1` raises `ValueError`, stops the fake and writes the traceback under the
    header. With `PK_LOG_HOLD=1` it logs all 200 lines and exits 0.

## 3.12 Review, fix rounds and the arbiter

- **`src/phasekit/review.py`** (new) ports, from `legacy/pwsh/lib/PhaseKit.ps1`:
  - `Test-ReviewWanted` (`review_wanted`) and `Get-FixRounds` (`fix_rounds`);
  - `Get-ReviewPrompt` (`review_prompt`, with `$script:ReviewDiffMaxChars`);
  - `ConvertFrom-ReviewVerdict` (`review_verdict`) and `Get-RejectionMessage`
    (`rejection_message`);
  - `Get-ArbiterPrompt` (`arbiter_prompt`), `ConvertFrom-ArbiterDecision` (`arbiter_decision`)
    and `Add-ArbiterDecision` (`add_arbiter_decision`).

  From `legacy/pwsh/bin/phasekit.ps1` it ports `Invoke-Review` (`review`), `Invoke-OneReview`
  (`one_review`), `Invoke-Arbiter` (`arbiter`) and `Resume-RefusedReadOnlyRun`
  (`resume_refused_read_only_run`). The task does not name the last one, but it is the single
  resumption of 1.8 that the task asks for.
- **`review` is wired** in `cli.py` (`run_review`): "Which target?", `Initialize-Run`, the machine
  kept awake, the findings printed, exit 0 only on PASS.
- **Read-only (invariant 7) is kept as pwsh keeps it:**
  - A Claude reviewer or arbiter gets the same `--allowedTools` and `--disallowedTools` lists.
  - An `agy:` one runs with `--mode plan`, through `models.convert_to_agent_command`, and its
    prompt carries `Get-AgyReadOnlyNote`. An `agy:` reviewer also gets the diff in its prompt,
    cut at a line end after 20,000 UTF-16 units.
  - `HEAD` and `git status --porcelain` are compared before and after. A change makes the
    review TAMPERED and voids the arbiter's decision.
  - A refused `agy` run is resumed once. A second refusal gives no verdict.
- **Not wired yet, deliberately:** the fix-round loop and the arbiter step (`Invoke-ArbiterStep`,
  the `decisions.md` write) live inside `Invoke-Auto`. They are wired with the sequence (3.14),
  which calls `review.review`, `fix_rounds`, `rejection_message`, `arbiter` and
  `add_arbiter_decision`.
- **Deviation: the nine `auto` tests of `test_review.py` are re-marked.** The file is marked
  `review` only, but its `test_auto_*` tests drive `auto`, which is the sequence (3.14) running
  targets (3.13). They now also carry `area("runs", "sequence")`, as the `auto` tests of 3.8 and
  3.10 do, and still run and pass under pwsh. `test_arbiter.py` was already marked
  `review, sequence`.
- **Line endings, as in 3.7:** pwsh's here-strings carry the checkout's CRLF, and Python's prompts
  use LF.
- **The git output that goes into a prompt** (the diff and its `--stat`) and the tamper check's
  `rev-parse` and `status` are read with a local `_native_lines`. It splits on `\r\n`, `\r` and
  `\n`, as pwsh reads a native command's lines.
- **What the contract tests cover:**
  - `test_review.py`, the 18 tests that now run under `--impl python`, all passing:
    - one reviewer: `test_review_needs_a_target`, `test_a_passing_review`,
      `test_a_failing_review_prints_its_findings`, `test_a_review_with_no_verdict_is_inconclusive`,
      `test_a_reviewer_that_changes_the_repository_is_tampered` (TAMPERED),
      `test_the_reviewer_model_and_effort_come_from_the_config`,
      `test_the_reviewer_is_asked_for_a_verdict_line`, `test_a_review_changes_nothing`;
    - several reviewers: `test_several_reviewers_are_asked_in_turn`,
      `test_one_rejection_among_several_fails_and_names_its_reviewer`,
      `test_every_rejection_is_reported`, `test_a_pass_and_no_verdict_passes`,
      `test_no_verdict_from_any_reviewer_is_inconclusive`,
      `test_a_tampering_reviewer_ends_the_review`;
    - Antigravity: `test_an_agy_reviewer_runs_read_only`,
      `test_an_agy_reviewer_refused_a_command_is_resumed_once`,
      `test_an_agy_reviewer_refused_twice_is_not_resumed_again`,
      `test_a_claude_and_an_agy_reviewer_together`.
  - The nine `test_auto_*` tests of `test_review.py` and the whole of `test_arbiter.py` wait for
    3.13 and 3.14.
  - With `review` in `ported.txt`, `test_config.py` also runs
    `test_a_single_review_model_and_the_review_defaults`,
    `test_the_models_summary_reads_every_switch` and the four cases of
    `test_a_one_element_array_takes_its_elements_truthiness` under `--impl python`. All pass.
- **Hand checks, not tests:**
  - **The pure functions, against pwsh.** Each was run on the same inputs in both implementations
    and compared after CRLF was folded to LF. 0 differences. The inputs:
    - `ConvertFrom-ReviewVerdict` and `ConvertFrom-ArbiterDecision` on 14 texts: empty; bold,
      quoted and lowercase verdict lines; `PASSED`; a quoted earlier line; findings before the
      line; 400 findings with non-BMP characters, past the 6,000 cap; a short ANSWER; ESCALATE.
    - `Get-RejectionMessage`, both kinds, with and without a round.
    - `Get-FixRounds` on `same`, `""`, `opus`, ` opus/xhigh ` and `agy:gemini-x/high`.
    - `Get-ReviewPrompt`, on this repository's own config and plan:
      - a Claude reviewer with a previous review;
      - an agy reviewer with a 30,690-unit diff full of surrogate pairs and a `--stat`;
      - a target that is not in the plan.
    - `Get-ArbiterPrompt` with a 3,100-character question, and an agy arbiter with none.
    - `Add-ArbiterDecision`, twice, into an empty folder. The bytes of `decisions.md` matched once
      the time was masked.

    The first run found the rejection message one blank line too long, and that was fixed.
  - **`review` end to end.** These cases were run under both implementations, and their output
    and the prompts the fakes recorded were compared:
    - a FAIL;
    - an agy reviewer refused once;
    - a Claude and an agy reviewer that both give no verdict.

    Only commit hashes, session ids and clock times differed.
  - **`arbiter` against the fakes, from Python only** (it has no command until 3.14):
    - ANSWER, ESCALATE and NONE gave the right decision and text.
    - TAMPER gave NONE, "the repository changed while the arbiter ran".
    - An agy arbiter refused once ran as `agy-arbiter gemini-fake plan` twice, the second time
      with the refusal note, and then answered.
- **Noticed, not acted on:**
  - `git.git()` splits its output with `str.splitlines()`. That also splits on `\f`, `\v`,
    `\x1c`-`\x1e`, `\x85`, `\u2028` and `\u2029`, where pwsh splits only on line ends. No
    contract test reaches the difference. `review.py` does not use `git.git()` for the diff for
    this reason.
  - A reviewer that fails ("the reviewer failed: <message>") reports Python's exception text,
    which is not .NET's. No contract test reads that message.

## 3.13 Single runs

- **`src/phasekit/run.py`** (new) ports, from `legacy/pwsh/bin/phasekit.ps1`:
  - `Initialize-Run` (`initialize_run`, moved here from `cli.py`, which now delegates to it);
  - `Get-GitTopLevel` (`git_top_level`) and `Assert-NotInstallation` (`refuse_installation`),
    the guard of 0.3, with `guarded` for the condition the dispatch checks it on;
  - `Invoke-Run` (`invoke_run`) and `Show-RunResult` (`show_run_result`);
  - `Invoke-Merge` (`invoke_merge`), with `-Quiet` and `-AllowNoCommits` as parameters for the
    sequence (3.14).

  `Get-CommonArgs` was already ported with the prompt (`prompt.common_args`, 3.7), as were
  `Assert-CleanTreeAndBranch` and `Restore-PhaseBranch` with git (3.4) and `New-LogPath` with
  the streams (3.9). `run.py` calls them where pwsh does.
- **Wired in `cli.py`:**
  - `run`, `reply`, `continue` and `finish` (`run_agent`) now run the whole of `Invoke-Run`, not
    only `-DryRun`.
  - `merge` (`run_merge`) is new.
  - An error from either is pwsh's uncaught throw: the message on stderr and exit 1. pwsh's
    error-record frame around the message is not copied, as for every throw since 3.2.
  - The guard runs in `main`, before any handler, as pwsh's dispatch runs it before detaching:
    always for `merge`, and for `run`, `reply`, `continue`, `finish` and `auto` unless `-DryRun`.
- **State:** `$script:SessionId` is `streams.STATE.session_id`, which `run_agent` sets from
  `-Session`, as line 99 of `legacy/pwsh/bin/phasekit.ps1` does. `$script:ExtraPrompt`, why a `finish` takes
  over, is `invoke_run`'s `extra_prompt`, which the sequence passes.
- **Not ported here:** `-Detach` (`Start-Detached`) belongs to 3.15. `run -Detach` still says
  "not ported yet".
- **The guard's installation** is the folder that holds `src/phasekit`
  (`Path(__file__).parents[2]`), pwsh's `$root`. A wheel in `site-packages` is never a
  repository top-level, so it is never refused, like a vendored pwsh copy. Decision: the refusal
  text is pwsh's word for word, its `pwsh -NoProfile -File "<root>/bin/phasekit.ps1" <command>`
  line included. A port changes no behaviour, and the checkout still ships `legacy/pwsh/bin/phasekit.ps1`.
- **`Read-Host` in `merge`** behaves as pwsh's:
  - on a console, the prompt is shown;
  - from a redirected stdin, no prompt is shown and the line read is echoed;
  - on a closed stdin, nothing is returned and the merge is refused (`"Left alone."`, exit 1; fixed in 1.6);
  - the answer is matched against `^(y|yes)$` case-insensitively.

  On Windows, a console is told apart with `GetConsoleMode`: `isatty()` is also true for `NUL`,
  which is the stdin of the contract tests, and would have shown the prompt there.
- **Deviation: three `test_merge.py` tests are re-marked.** The file is marked
  `runs, git, plan`, but `test_auto_skips_a_target_ticked_on_main_with_no_branch`,
  `test_auto_runs_a_target_ticked_over_an_empty_branch` and
  `test_auto_stops_on_a_dirty_tree_with_a_note` drive `auto`. Like the `auto` tests of 3.8, 3.10
  and 3.12, they now also carry `area("sequence")`, and they still run and pass under pwsh.
- **What the contract tests cover.** With `runs` in `ported.txt`, 35 more tests run under
  `--impl python` (230 in all), and all pass:
  - `test_merge.py`, 25:
    - `check`: `test_check_before_the_branch_exists`, `test_check_a_finished_branch`,
      `test_check_runs_no_gate`, `test_check_from_another_branch`,
      `test_check_with_uncommitted_changes`, `test_check_an_empty_branch`,
      `test_check_reports_every_problem`;
    - the ledger tick: `test_a_phase_with_an_unticked_task_is_blocked`,
      `test_a_phase_with_every_task_ticked_is_ready`,
      `test_a_target_with_an_unticked_sub_task_is_blocked`,
      `test_a_task_level_target_is_blocked_by_its_own_unticked_box`;
    - `merge`: `test_merge_a_finished_branch_on_green_gates`,
      `test_merge_records_the_gates_green_on_the_branch_tree`,
      `test_merge_refuses_on_a_failing_gate`, `test_merge_refuses_on_a_blocked_branch_and_says_why`,
      `test_merge_without_force_on_a_closed_stdin_refuses`;
    - `run`: `test_run_starts_the_branch_and_the_agent_commits_on_it`,
      `test_run_then_check_then_merge`, `test_run_restarts_a_stale_empty_branch_from_main`,
      `test_run_refuses_a_dirty_tree_by_default`, `test_require_clean_tree_false_runs_on_a_dirty_tree`;
    - `finish` and `reply`: `test_finish_picks_up_work_left_by_a_lost_conversation`,
      `test_finish_works_on_the_branch_already_checked_out`, `test_finished_work_then_merges`,
      `test_reply_needs_something_to_say`.
  - `test_lessons.py`, 4: `test_a_run_applies_the_lessons_block_of_its_final_message`,
    `test_only_the_last_lessons_block_counts`, `test_a_lessons_block_of_none_writes_an_empty_store`,
    `test_with_lessons_off_a_run_collects_nothing`.
  - `test_midrun.py`, 2: `test_an_error_mid_stream_stops_the_agent_and_the_log_says_where_it_was_thrown`
    and `test_a_holder_of_the_log_that_shares_only_writing_does_not_stop_the_run`.
  - `test_prompt.py`, 1: `test_a_dry_run_runs_nothing`.
  - `test_rendering.py`, 3: the dashboard golden files `test_dashboard_mid_sequence`,
    `test_dashboard_finished` and `test_dashboard_stopped_and_killed`.

  No contract test reaches the guard: `legacy/pwsh/tests/installation.tests.ps1` pins it for pwsh only.
- **Hand checks, not tests:**
  - **The run paths and `merge`, against pwsh.** A throwaway test file drove both
    implementations through the same fakes, and the outputs were compared. The commands were
    `run`, `check` on a dirty tree, `merge -Force` blocked, `merge` on a closed stdin, `merge`
    with no target, `reply` with nothing to say, `continue`, `finish` after a lost
    conversation, `merge -Force` on a failing gate, `run` on a dirty tree, and `merge` answered
    `n` and `YES` through a pipe. Once hashes, times, session ids and log stamps were masked, the
    only differences were:
    - the em dash, which pwsh's redirected stdout writes as `-`;
    - pwsh's error-record frame around a throw;
    - the SessionStart hook command, which names each implementation's own executable (3.7).

    The first comparison found the `Read-Host` prompt printed on a redirected stdin, and then
    the answer not echoed. Both are fixed.
  - **The guard, against pwsh**, in a scratch clone of this repository with the new sources
    copied in: `merge` printed the same refusal in both implementations and exited 1. Under
    Python, `run -DryRun` was let through and `auto` was refused.

## 3.14 The sequence

- **`src/phasekit/auto.py`** now holds the whole sequence. From `legacy/pwsh/bin/phasekit.ps1` it ports
  `Invoke-Auto` (`invoke_auto`, which runs `_Sequence.walk`) and its nested functions:
  - `Stop-Auto` (`stop`) and `Get-ArbiterDetail` (`_arbiter_detail`);
  - `Invoke-ArbiterStep` (`arbiter_step`);
  - `Write-RunErrorJournal`, `Invoke-RunResuming` and `Stop-OnRunError` (`_journal_error`,
    `run_resuming`, `stop_on_run_error`);
  - `Invoke-RunWithFallback` (`run_with_fallback`).

  From `legacy/pwsh/lib/PhaseKit.ps1` it ports:
  - the runner mark: `Set-RunnerMark` and `Clear-RunnerMark` (`Get-RunnerFile` and
    `Get-RunnerState` came ahead with the dashboard, 3.11);
  - the journal: `Open-AutoJournal`, `Close-AutoJournal` and `Get-AutoJournalFile`
    (`Write-AutoProgress` is `gates.write_auto_progress`, which these switch on and off);
  - how a run ended: `Test-DeadSession`, `Test-TransientFailure` and `Test-UnfinishedWorkStop`;
  - `Get-OrphanedWork` (`orphaned_work`).

  Three functions the task does not name are ported too, because `Invoke-Auto` calls them:
  `Test-NativeCommand`, `Get-RunFailureStop` and `Get-RunErrorWait`, with `$script:RunErrorWaits`
  (30 s, 2 min).
- **PowerShell's dynamic scope.** `Invoke-Run` reads `$Model`, `$Effort`, `$Text`, `$File`,
  `$Phase` and `$script:ExtraPrompt` from whoever called it. Here they are fields of
  `_Sequence`, and each run is handed them as `run.RunOptions` and `extra_prompt`. A nested
  pwsh function that assigns one of them assigns its own copy, which is gone when it returns, so:
  - `run_with_fallback` puts the caller's model and effort back, and returns the model the step
    ended on, as pwsh returns it;
  - `arbiter_step` puts `text` and `file` back.

  `$script:` state the run paths already shared keeps its place: `agent.AGENT` (launched,
  backend, the error already logged), `limits.LIMITS` (the fallback flags and the stop reason)
  and `streams.STATE.session_id`. The config path is pinned to the resolved one, as pwsh pins
  `$Config`, and a re-read of `autoSequence` mid-run reads that file.
- **Wired in `cli.py`:**
  - `auto` (`run_auto`) holds the machine awake for the whole sequence, as pwsh's dispatch does.
    (Since 2.0 the Python version holds it only with `"keepAwake": true`; its waits, a usage
    limit and an owner's answer, always hold it: CHANGELOG, 2.0.0.)
    An error is pwsh's uncaught throw: the message on stderr, exit 1. `-Detach` is 3.15's and
    still says "not ported yet".
  - `doctor_findings` (since moved, unchanged, to `doctor.py`) takes `skip_lint`, for
    `Get-DoctorFindings -SkipLint`: the pre-flight does not lint the plan twice.
  - `steps` and `plan` now draw. They use the renderers ported with the plan in 3.3
    (`plan.show_steps`), and `steps_frame` reads into those the dashboard frame of 3.11. 3.3
    left the two commands unwired for want of that frame.
- **Files written as pwsh writes them:**
  - The stop note and the finish note are here-strings in `legacy/pwsh/bin/phasekit.ps1`. A here-string
    keeps the line ends of its source file, CRLF in this checkout (checked with a probe script),
    so they are written with `os.linesep`. The body of a stop note keeps the LF of pwsh's
    `` "`n" ``. Decision: `os.linesep` stands for the source's line ends, because git checks the
    `.ps1` files out with the platform's line ends.
  - The runner mark is `ConvertTo-Json | Set-Content` (`lessons.to_json`). `pidStart` and
    `started` are `DateTime.ToString('o')` of a local time: seven digits of fraction, then the
    offset.
  - The journal is truncated when it opens, with the log folder made first, as pwsh does.
- **`Get-OrphanedWork`'s process table** is `Win32_Process` without CIM: the toolhelp snapshot
  and start times of `agent.py` (1.15), and each command line from `NtQueryInformationProcess`
  (`ProcessCommandLineInformation`). A process this user cannot open has no command line, as CIM
  gives none. Elsewhere the table is empty, as pwsh's `$IsWindows` check leaves it. Its only
  caller is `Invoke-Pause`, 3.15's.
- **Deviation from the premise: 49 `sequence` tests wait for 3.15.** They are also marked
  `resilience`: `test_auto.py` (15), `test_resilience.py` (31) and three of `test_midrun.py`.
  They were run by hand under `--impl python` with `resilience` added to `ported.txt` for the
  run and removed after it:
  - `test_auto.py`: 15 of 15 passed.
  - `test_resilience.py` and the three `test_midrun.py` tests: 22 of 34 passed. The 12 that fail
    stop on a command 3.15 ports: `pause`, `resume` or `-Detach` say "not ported yet". In
    `test_an_unreadable_marker_still_holds_the_sequence` the `auto` half passes and the closing
    `pause` fails. Two of the 22, `test_a_network_error_the_run_gave_up_on_is_resumed_by_the_sequence`
    and `test_a_third_error_mid_stream_is_the_stop_with_the_whole_error`, wait 2 min and 2.5 min
    by design.
- **What the contract tests cover.** With `sequence` in `ported.txt`, 78 more tests run under
  `--impl python` (308 in all), and all pass:
  - `test_arbiter.py`, 14: the whole file.
  - `test_review.py`, 9: the `test_auto_*` tests of the review loop, from a passing review to a
    tampered one, two reviewers and a refused agy reviewer.
  - `test_limits.py`, 9: switchAccounts and limitFallback in a sequence, a fix round's hand-over,
    expired and lost logins.
  - `test_loopguard.py`, 8: the loop guard and the progress watchdog under `auto`.
  - `test_models.py`, 5: the auto tier, agy targets and reviewers, agy credits, a fix round on agy.
  - `test_merge.py`, 3: the `auto` tests re-marked in 3.13.
  - `test_verify.py`, 19: the verify modes, checkpoints and the green-gates note.
  - `test_inspect.py`, 6: `models` (3) and `steps` (3).
  - `test_lint.py`, 5: the `autoSequence` findings.

  Of these, `test_lint.py`, `test_verify.py` and the three `models` tests of `test_inspect.py`
  already passed before any of this task's code.
- **Hand checks, not tests:**
  - **`auto` against pwsh.** A throwaway test file drove both implementations through the same
    fakes, for a target that lands, one stopped by a failing gate, and one rejected by the gates
    and fixed in a `fixRounds: ["same"]` round. Once times, hashes, ids and paths were masked,
    the output, the journal, the stop note and the finish note were identical. The only
    difference was the SessionStart hook command, which names each implementation's own
    executable (3.7).
  - **`orphaned_work`**, on a made-up process table: a shell whose parent is gone and whose child
    names the project is found, and so is one whose parent pid was reused by a younger process.
    An editor naming the project, a shell started before `since`, a shell with a live parent and
    an orphan naming another folder are left alone. On this machine's real table (366
    processes) it ran without error.
- **Found by reading, not acted on (rule 5):** nothing in `Invoke-Auto` resets
  `$script:SessionId` between targets. After one target has run, it holds that target's
  conversation. A later target that starts in `continue` mode (an earlier runner left work and a
  pinned session) therefore resumes the previous target's conversation, because `Invoke-Run`
  reads the pin only when `$script:SessionId` is empty. Python keeps the same behaviour
  (`streams.STATE.session_id`). Not reproduced, and no contract test reaches it.

## 3.15 Pause, resume, watchdog, detach, resume-at-logon

- **Where it is.** `src/phasekit/resilience.py` holds every function the task names:
  `pause_file`, `pause_state` and `set_pause_state`; `process_command_line`,
  `split_command_line_args` and `remove_stale_git_lock`; `watchdog_file` and `watchdog_check`;
  `start_detached` and `forward_args` (the dispatch's `-Detach`); and `invoke_pause` and
  `invoke_resume`. Some of it was already ported and is reused:
  - `Stop-ProcessTree` is `agent.stop_process_tree`, from the stall guard;
  - `Get-OrphanedWork` is `auto.orphaned_work` (3.14), and Win32_Process.CommandLine is
    `auto._command_line`;
  - `PauseState` and `pause_state` moved here from `cli.py`, where 3.11 had put them for the
    dashboard. `cli` keeps the two names as aliases.
- **Wired in `cli.py`:**
  - `pause` and `resume` are wired.
  - `-Detach` is handled in `main`, after the installation guard, for any command, as pwsh's
    dispatch handles it. The child gets the command word as typed and the same parameters
    pwsh forwards, each only when it is set (`-DryRun`, `-Force`, `-Full` and the others are
    left behind, as in pwsh). Then the terminal follows the run (`logs -Follow`), unless
    `-NoFollow` is given. Inside a detached runner (`PHASEKIT_DETACHED`), `-Detach` is ignored.
    The "not ported yet" branches of `run_agent` and `run_auto` are gone.
- **The scripts are this module's command line.** An installed package has no `tools/`
  folder, so the scripts run as `python -m phasekit.resilience watchdog <parameters>` and
  `python -m phasekit.resilience resume-at-logon <parameters>`. They take the scripts'
  parameters, spelled as pwsh spells them or as `--kebab-case`. Two more are added:
  - `-DryRun` prints what `-Install` or `-Uninstall` would register or remove, and changes
    nothing.
  - `-Platform windows|macos|linux` picks the scheduler. It defaults to the running system, and
    another system is accepted with `-DryRun` only.

  `test_resilience.py`'s `watchdog()` helper now runs the watchdog of the implementation under
  test. Until now it ran legacy/pwsh/tools/watchdog.ps1 under both implementations, which closes the 2.6
  deviation "the watchdog is pwsh-only until 3.15".
- **Starting this Python again (decision).** On Windows, a virtual environment's `python.exe`
  is a launcher that starts the base interpreter as a child process. Started through it, a
  detached runner is two processes:
  - the pid that `Detached: pid N` prints (the launcher's) is not the pid of the runner's mark;
  - the hidden console, and its conhost, belong to the launcher.

  `test_pause_stops_a_live_runner_and_its_orphans_and_resume_carries_on` and
  `test_a_runner_that_lost_its_console_stops_and_keeps_its_mark` need both to be the runner's.
  So `interpreter()` starts `sys._base_executable` with `__PYVENV_LAUNCHER__` naming the
  environment's `python.exe`, as the launcher itself does. The result is one process, in the
  environment. A probe confirmed it: `sys.prefix` is `.venv`, and `phasekit` imports. Any
  `pythonw.exe` is swapped for the `python.exe` beside it, because a runner needs a console.
- **Started as `Start-Process` starts it.** On Windows the child gets a console of its own,
  hidden: `CREATE_NEW_CONSOLE` with `SW_HIDE`, and no handle inherited. Its arguments are one
  string, each argument with a space in it in quotes and nothing else escaped, as
  `Start-Detached` builds it. `resume` hands over the paused runner's arguments the same way,
  with the executable taken off by `Split-CommandLineArgs`. Off Windows, .NET splits that string
  by the Windows C runtime's rules (`parse_arguments`, after .NET's `ParseArgumentsIntoList`),
  and the child shares the terminal, as pwsh's Start-Process child does.
- **The scheduler (the task's change).** `resume-at-logon -Install` registers:
  - on Windows, a Task Scheduler task, through `schtasks /Create /XML` (UTF-16), with
    Register-ScheduledTask's settings: the current user, only while logged on, no elevation and
    no stored password, a logon trigger with the delay, on batteries too, started late when the
    moment was missed, one instance at a time, no time limit;
  - on macOS, a launchd agent in `~/Library/LaunchAgents`, with `RunAtLoad`. It is written and
    not loaded: launchd loads it at the next logon, and loading it now would run it now.
    `AbandonProcessGroup` keeps the detached runner alive after the command that started it
    ends;
  - on Linux, a systemd user unit wanted by `default.target`, enabled but not started.
    `KillMode=process` keeps the detached runner alive after the command that started it ends.

  launchd and systemd have no logon delay, so their units pass `-DelayMinutes` and the command
  waits that long itself. The Windows task passes none, because its trigger waits. `-Run` waits
  only for a `-DelayMinutes` it is given: the 2-minute default is `-Install`'s. Fix round 1: the
  Windows task used to wait twice, the trigger's delay and then that default again, because
  `-Run` took the default too. `test_the_logon_task_on_windows_is_printed_not_registered` checks
  that the arguments hold no `-DelayMinutes`, and
  `test_the_logon_run_does_nothing_once_the_sequence_has_finished` gives `-Run` 90 s, less than
  the 2 minutes it would wait. Each one runs `resume-at-logon -Run -Done <auto-finished.txt> -Config
  <config> [-Push]`, which is the script's inline command: nothing once the sequence has
  finished, else `phasekit auto -Detach -NoFollow`. The macOS and Linux agents carry the PATH of
  the session that installed them, because launchd starts an agent with a minimal PATH. Where
  the pwsh script refuses off Windows and prints how to set this up by hand, the port registers
  it: PLAN.md 3.15 asks for the three schedulers.

  The watchdog is ported as the script is. It registers on Windows only, with the script's
  trigger, every `-EveryMinutes` for ten years from a minute after the install, and a 10-minute
  limit. Elsewhere it prints the cron line and exits 1. The tasks run `pythonw.exe`, so no
  console window opens every quarter of an hour, and the module sends its output to the null
  device when there is no console.
- **`Get-ScheduledTask` in `resume`** is `schtasks /Query /TN phasekit-resume /XML`: the first
  `Exec` action's arguments, checked for the config path, as pwsh checks them. Starting the task
  is `schtasks /Run`. `-Status` reads `schtasks /Query /V /FO CSV /NH` by column position,
  because the headers are in the system's language.
- **Resolved in 0.2 (previously reproduced from 2.6):**
  - Removed `_relaunch_as_pwsh_binds_it` in `src/phasekit/resilience.py` and switched
    `legacy/pwsh/tools/watchdog.ps1` to hashtable splatting (`@params`), forwarding `auto-targets.txt`
    as `-Targets` in both implementations.
  - Replaced the unconditional `limits.send_notice` on `"given-up"` with
    `limits.notify_owner(cfg, ...)` in Python and guarded `Send-PhaseKitNotice` with
    `$cfg.notify` in `legacy/pwsh/tools/watchdog.ps1`.
- **Differences that only a byte comparison sees:**
  - `auto-watchdog.json` is rewritten from Python datetimes, which keep microseconds, so the
    seventh digit of each kept restart's fraction becomes 0. pwsh keeps the 100 ns tick it read.
- **Noticed, not acted on:**
  - `resume` relaunches the paused runner's arguments with its own executable, in both
    implementations. A runner paused under one implementation and resumed under the other is
    therefore started wrongly: pwsh would run `-m phasekit auto`, and Python would run
    `-NoProfile ... -File legacy/pwsh/bin/phasekit.ps1 auto`. Phase 4.1 tests the hand-over between
    implementations.
  - `-Detach` drops `-DryRun` and `-Force` on the way to the child, in both implementations. So
    `auto -Detach -Force` runs without `-Force`.
- **What the contract tests cover.** With `resilience` in `ported.txt`, 56 more tests run under
  `--impl python` (364 in all):
  - the 49 tests that 3.14 left waiting: `test_auto.py` (15), `test_midrun.py` (3: the
    mid-stream errors resumed and stopped, and the refusal to start) and the 31 of
    `test_resilience.py`;
  - 7 new tests in `test_resilience.py`, which run under `--impl python` only, because pwsh's
    scripts have no dry run and register for real:
    `test_the_logon_task_on_windows_is_printed_not_registered` (it parses the printed XML),
    `test_the_logon_agent_on_macos_is_printed_not_written`,
    `test_the_logon_unit_on_linux_is_printed_not_written`,
    `test_the_watchdog_task_is_printed_not_registered`,
    `test_the_watchdog_off_windows_points_at_cron_as_the_script_does`,
    `test_another_platform_is_for_a_dry_run_only` and
    `test_the_logon_run_does_nothing_once_the_sequence_has_finished`. Each test uses a task name
    of its own, and on Windows it checks afterwards that no such task exists.

  `test_resume_removes_a_git_lock_left_by_the_stopped_run` skips here, as it does under pwsh
  (2.6): a `git` process runs on this machine throughout.
- **Not tested, and why.** A real registration, by design. The launchd and systemd units are
  checked only as printed text, on Windows. `-Status` and `-Uninstall` against a real task were
  not run, and neither was the `schtasks /Run` path of `resume`: a test would need a registered
  `phasekit-resume` task that names its own config.

## 3.16 draft, init

- **Ported.** `src/phasekit/scaffold.py` (`run_init`, `draft_prompt`, `run_draft`, `install_root`),
  wired into `cli.py` as `init` and `draft`. `draft` is in `ported.txt`: every area is now listed.
- **Templates as package data.** `pyproject.toml` force-includes `templates/` into the wheel as
  `phasekit/templates` (checked by building a wheel: the five files and `scaffold.py` are in it).
  `install_root()` is the checkout when `templates/` sits beside `src/`, else the package folder;
  `{{PHASEKIT}}` is that folder, so `<root>/templates/DRAFT.md` exists in both cases.
- **Same as pwsh.** `init` copies bytes, skips existing files without `-Force`, appends the
  `.phasekit/` entry once (compared case-insensitively, as `-contains` does) with the platform
  newline, as `Add-Content` does. `draft -DryRun` prints `--- prompt ---` and the filled template;
  without it, `claude <prompt>` runs interactively, and a missing `claude` is the same error
  on stderr with exit 1. The port prints no colour.
- **Tests.** Existing contract: `test_init.py`, `test_smoke.py` and the two `draft -DryRun` tests
  of `test_lessons.py`: 38 pass under `--impl python`. The interactive session itself, and the
  missing-`claude` error, were not tested (hand-checked only by reading the code).
- **Phase 3.** CI already runs the Python contract on 3.10 and 3.13 on three systems
  (`.github/workflows/tests.yml`, job `python`).

- **Fix round 1 (stall limit).** `test_a_silent_agent_is_stopped_and_its_conversation_resumed` and
  `test_a_detached_runner_survives_the_guard_and_carries_on` used `stallMinutes` 0.05 (3 s). Under
  the full suite's load the resumed fake needed more than 3 s to start, the guard counted it as a
  second stall and resumed twice (`['run', 'resume', 'resume']`), under pwsh. Not caused by 3.16
  (pwsh code untouched; the test passed twice alone). Both now use 0.25 (15 s), as the sibling
  stall tests do; they still need the guard to stop a hung agent and resume it once.
- **Fix round 2 (a native start that hangs).** `test_a_runner_that_lost_its_console_stops_and_keeps_its_mark`
  timed out ("waited 300 s for the detached runner to end") under both implementations. Not caused
  by 3.16: it failed the same way on `main` (7105b7e) in a separate worktree. The runner had logged
  its "can no longer start native commands" line and was stuck in `Test-NativeCommand`: its child
  `git --version`, started without a console host, waited forever (thread state `LpcReply`)
  instead of failing at once (0xE9, or exit -1073741502) as it did before on this machine. So the
  runner never left its stop. `Test-NativeCommand` (legacy/pwsh/lib/PhaseKit.ps1) and `test_native_command`
  (src/phasekit/auto.py) now bound that start: a git that has not ended in 30 s is stopped and
  counts as a start that failed. pwsh starts it through `Process.Start` with the runner's own
  console, as `& git` does; Python passes `timeout=30` to `subprocess.run`. With a working
  console nothing changes. The test passes again under both implementations (pwsh: 92 s alone,
  the second check timing out after 31 s, then `STOPPED at A.1`); `stall.tests.ps1` (whose
  "this process can start one" case calls it) passes.
- **Review round 1 (a `.gitignore` that is not UTF-8).** `init` decoded an existing `.gitignore`
  strictly, so a cp1252 file raised `UnicodeDecodeError` after the starter files were written and
  before the report. It now reads as `Get-Content` does: invalid bytes are replaced, a UTF-16 or
  UTF-32 byte-order mark names the encoding, and the `.phasekit/` entry is appended in the file's
  own encoding (as `Add-Content` does). Pinned by `test_init_reads_a_gitignore_that_is_not_utf8`
  (cp1252 file, both implementations); the UTF-16 path is a hand check only.

## 1.17 The gates once, and gates by path (both implementations)

A product change, not a port: written in pwsh and Python together, pinned by contract tests.

- **pwsh.** `legacy/pwsh/lib/PhaseKit.ps1`: `Get-GatePaths`, `ConvertTo-GatePathRegex`,
  `Test-GatePathsChanged`, `Get-GateChanges`, and `Invoke-Gates -ByPath`. `legacy/pwsh/bin/phasekit.ps1`:
  the `-All` switch, `gates` passes `-ByPath` unless `-All`, and `Invoke-Merge` passes it
  except at a checkpoint of fast verify mode. The help text names `-All`.
- **Python.** `src/phasekit/gates.py`: `gate_paths`, `gate_path_regex`, `gate_paths_changed`,
  `gate_changes`, `run_gates(..., by_path=)`. `cli.py`: the `All` option and `gates`.
  `run.py`: the merge's `by_path`. `helptext.py`: the same two help lines.
- **The changed files.** `git merge-base <main> HEAD`, then `git diff --name-only --no-renames
  -z <base>` (committed, staged and unstaged; a rename by both names, so a file moved out of a
  gate's paths still runs it) and `git ls-files --others --exclude-standard --full-name -z`
  (untracked), both relative to the repository root. The branch is read first, so outside a
  repository nothing prints a git error. pwsh reads them with the console set to UTF-8.
- **Decisions.**
  - *The glob syntax*, the same in both, by a small converter rather than a library: `**`
    crosses folders (`**/` matches no folder too), `*` and `?` stay inside one, a trailing
    slash is the folder and everything under it, everything else is literal (no `[...]`
    classes). A backslash is a slash, a leading `./` or `/` is dropped, letter case is ignored
    (as `-match` does; on Windows a path's case is not the file's identity).
  - *`!` excludes, the last matching glob decides*, as in GitHub Actions' `paths` filters. It
    is what "tests/ outside tests/contract/" needs without listing every other folder of
    tests/. With only `!` globs, every other file counts; with no usable glob, the gate runs,
    as one without `paths` does.
  - *"At a milestone checkpoint" means a checkpoint of fast verify mode.* In full mode
    `Get-GatePlan` calls every target a checkpoint (nothing is deferred), which would make
    `paths` do nothing on a merge. In fast mode every gate runs at the checkpoint: the slow
    gates catch up on every target since the last one, and this branch's change is only the
    last of them.
  - *`-All` is a switch of `gates` only*, as the task says. A merge is forced to run every gate
    with `PHASEKIT_FULL_GATES=1`.
  - *A detached HEAD runs every gate*: it is not a task branch. So does any `git` failure, a
    main branch git cannot work out included.
  - *A skipped gate counts as passed in `gates-green.json`*: the merge still passes its whole
    `plan.run` to `Save-GreenGates`; nothing else changed there.
  - *Python reads the key `paths` exactly*; pwsh's property lookup ignores its case. The same
    holds for `slow` and `retries` since 3.5.
- **This repository's gates.** The pwsh suite gate has `"paths"`: `bin/`, `lib/`, `tools/`,
  `tests/`, `!tests/contract/`, `phasekit.json`, the rule `legacy/pwsh/tools/gate-select.ps1` had. Moved: the
  rule; phasekit applies it and skips the gate itself. Stayed, as a deviation: the gate's command
  still goes through `legacy/pwsh/tools/gate-select.ps1 -Gate pwsh-suite`. That mode no longer has a list of
  its own. It reads the gate's `paths` from `phasekit.json` and applies them with lib's
  functions, for a phasekit before 1.17, which ignores `paths`: the stable installation in
  `../phasekit` (5de7034, 2026-11-17) that runs this sequence's merges. With `run-tests.ps1` as
  the command, its merges would run the pwsh suite every time until it is updated. Once it is,
  the command can become `legacy/pwsh/tools/run-tests.ps1` and the mode can go. Stayed entirely: the contract
  (pwsh) gate's choice of single test files (finer than a skip; its skip alone in `paths` would
  keep its list in two places). `Get-ChangedFiles` in the script gained `--no-renames`.
  Consequence: in this repository `phasekit gates -All` starts both scripts, which still choose
  for themselves; `PHASEKIT_FULL_GATES=1` runs them in full.
- **The template.** `templates/PROMPTS.md`: the task block's and the Phase 1 block's CHECK FIRST
  no longer ask for the gates (the plan lint only, if the gates include one), both blocks say
  "the full gates exactly ONCE, just before the commit; red: rerun only the failing part, then
  the full gates once more", Phase 0 (a baseline, nothing merged before it) says the same for
  each task's commit, and the introduction no longer calls the check "mostly running the gates".
  `templates/phasekit.json`: the one gate has `"paths": ["**", "!docs/", "!*.md"]`, an example
  that only skips it when nothing but documentation changed. A second gate with a narrow
  example was not added: it would be one more placeholder (lint's error count on a fresh
  `init`, `test_smoke.py`) and a narrow default is a gate that quietly stops checking.
- **Tests.**
  - `legacy/pwsh/tests/gate-paths.tests.ps1` (61 cases): the globs (27: folder with a slash, depth, a
    folder whose name starts the same, a plain name at the root only, `*`, `**/`, `**` at the
    end, `?`, literal characters, case, backslash, `./` and `/`, `!`, last match wins, only
    `!` globs, globs naming nothing, many files, no files); `Get-GatePaths` (4); on a task
    branch with `Invoke-Gates -ByPath` (12: main runs all, nothing changed skips with the SKIP
    line and no failure, a change outside skips, committed, staged, unstaged, untracked, moved
    out, deleted run it); every gate runs (6: without `-ByPath`, `PHASEKIT_FULL_GATES=1`, any
    other value does not count, a base git cannot find, a detached HEAD, outside a repository);
    the command (5: `phasekit gates` skips and prints the line and "All gates green.", `-All`
    runs it); `legacy/pwsh/tools/gate-select.ps1 -Gate pwsh-suite -DryRun` on a scratch repository (7:
    nothing, a doc, a contract test skip; lib/, a pwsh test, phasekit.json run; the variable).
  - `tests/contract/test_gates.py`, both implementations (23 new of 35):
    `test_a_gate_with_paths_the_branch_did_not_touch_is_skipped_and_one_without_runs`,
    `test_a_change_under_its_paths_runs_it` (committed, staged, unstaged, untracked, deleted,
    moved out), `test_every_gate_runs_on_the_main_branch`,
    `test_every_gate_runs_on_a_detached_head`, `test_all_runs_every_gate`,
    `test_phasekit_full_gates_runs_every_gate`,
    `test_when_git_cannot_name_the_changes_every_gate_runs` (a main branch that does not exist),
    `test_the_globs` (9 cases), `test_a_merge_skips_a_gate_the_agent_did_not_reach_and_runs_one_it_did`
    (the fake claude's `run`, then `merge`: "docs" skipped, "work" run, merged, the record
    counts both), `test_a_checkpoint_of_fast_verify_mode_runs_every_gate`.
  - `tests/contract/test_init.py`: `test_init_prompts_ask_for_the_full_gates_once_and_not_at_the_start`
    (the task and Phase 1 blocks of what `init` writes) and `test_init_config_shows_a_gate_with_paths`.
    `test_inspect.py`'s help test checks the two new help lines.
  - Not tested: outside a git repository under Python (pwsh only), and a file name that is not
    ASCII (read, not run).

## 4.1 State hand-over between implementations

New contract tests, and one fix they needed in both implementations.

- **The tests.** `tests/contract/test_handover.py` starts a sequence with the implementation
  `--impl` names, stops it, and carries it on with the other, in the same repository, fakes
  and `PHASEKIT_HOME`. So the contract (pwsh) gate runs pwsh to Python, and the contract
  (python) gate runs Python to pwsh. The second implementation is always one of the two, so a
  test there runs only when Python has every area it names (`ported.txt`), whichever `--impl`.
  Which implementation made an agent call is read from the fake's `flags.txt`: the
  SessionStart hook (1.15) names the executable of the implementation that started it. A call
  stopped before the fake writes that line (a hang, a limit) leaves nothing there, so the
  tests expect only the second implementation's calls.
  - `test_a_target_cut_off_mid_run_is_resumed_in_the_same_conversation_by_the_other`: the first
    runner is killed (its whole tree) while the agent hangs after writing `draft.txt` and
    pinning its conversation (`PK_STALL=hang`, `PK_BUSY_WRITE=1`, `stallMinutes` 0). Checked:
    the killed runner's mark, the branch, the uncommitted draft; then the second's `auto` says
    "already started (uncommitted work on disk) - resuming that session", resumes the pinned
    session id, and merges with the draft in it.
  - `test_a_limit_wait_cut_off_is_carried_on_by_the_other_on_another_account`: the first runner
    is killed while it waits out a limit on account main (`PK_CLAUDE_LIMIT_ACCOUNTS=.claude`,
    `waitMinutes` 45). Checked: main written down as spent in `account-limits.json`; the
    second's `phasekit account` shows main as spent, `account b` chooses b, and its `auto`
    runs on `.claude-b` and merges.
  - `test_a_pause_by_one_holds_the_other_and_its_resume_carries_on_in_the_other`: the first's
    detached runner is paused by the first. The second's `auto` says the sequence is paused
    at A.1 and runs nothing, its `pause` says "Already paused at A.1", and its `resume` lifts
    the pause and starts its own runner, which resumes the pinned conversation and merges.
  - `test_a_question_asked_under_one_is_answered_and_merged_under_the_other`: the first stops
    on a question (`PK_ASK=1`). The second's `reply A.1 -Text` resumes the pinned conversation
    with the answer, and its `auto` merges.
- **The fix: a resume across implementations.** The pause marker records the paused runner's
  command line, and both resumes started their own executable with that line's arguments. A
  line written by the other implementation does not run that way: Python started `python
  -NoProfile -ExecutionPolicy Bypass -File ...\phasekit.ps1 auto`, pwsh started `pwsh -m
  phasekit auto`, both exited at once, and resume said "no runner has announced itself yet".
  Found by the pause test, pwsh to Python. The marker's format does not change (invariant 4):
  the reader does.
  - `Get-ResumeArguments` (`legacy/pwsh/lib/PhaseKit.ps1`) and `resume_arguments`
    (`src/phasekit/resilience.py`) return the arguments to hand this implementation and whether
    the runner was the other's. A pwsh runner's command line names `phasekit.ps1`; a Python
    runner's runs `-m phasekit`. A line of the other implementation keeps only what follows
    that, and puts this implementation's own start in front, as its `-Detach` does:
    `-NoProfile [-ExecutionPolicy Bypass] -File "<legacy/pwsh/bin/phasekit.ps1>"` for pwsh, `-m phasekit`
    for Python. Anything else, a line of its own included, is handed on as before.
  - Resume then says "The paused runner was the Python implementation's: this one carries on,
    with its arguments." (or "the pwsh implementation's"), and the rest of its output is
    unchanged.
  - Decision: the implementation that typed `resume` carries on, not the one that paused.
    Whoever switches implementation mid-sequence resumes with the new one, and the old one may
    no longer be installed.
  - Not recognised: a Python runner started through an installed `phasekit` script rather
    than `-m phasekit` (every detached runner uses `-m phasekit`; a foreground one paused from
    another terminal may not). Its line is handed on as it is, as before.
  - `legacy/pwsh/tests/pause.tests.ps1`, "relaunching a runner of either implementation" (7 cases): a pwsh
    line as it is, a Python line after this script (with and without arguments), a pwsh line
    that also names the module stays pwsh's, nothing recorded. The Python function is covered
    by the pause test above, in both directions.

## 4.3 Packaging and release automation

Packaging only: no module of `src/phasekit` changed, so no contract test changed either.

- **The build.** `pyproject.toml` already had the name D3 chose, the `phasekit` script and
  hatchling; it gains the PyPI metadata (keywords, classifiers, project URLs). Two decisions:
  - **The sdist lists what it holds** (`[tool.hatch.build.targets.sdist] only-include`): the
    package, `templates/`, the two guides below, README, CHANGELOG, LICENSE, NOTICE and
    pyproject. Without the list hatchling takes every file `.gitignore` does not exclude, and
    a local `uv build` put untracked files into the sdist (the local `Prompt/` folder, which
    only `.git/info/exclude` hides), besides PLAN.md, the pwsh version and the tests.
  - **The wheel carries `docs/method.md` and `docs/writing-a-plan.md`** as
    `phasekit/docs/...`, beside `phasekit/templates`. `templates/DRAFT.md` sends `phasekit
    draft`'s agent to `{{PHASEKIT}}/docs/writing-a-plan.md` and `.../method.md`, and an
    installed wheel's `{{PHASEKIT}}` is the package folder (`scaffold.install_root`), where
    they were missing.
- **The check of the installed wheel** is `tools/wheel-smoke.py`, standard library only, so
  CI, the publish workflow and a local run do the same thing: a new venv, the wheel installed
  from its file, then in an empty temporary folder `phasekit version` (exit 0, the wheel's
  version), `phasekit init` (the four starter files) and `phasekit lint`, which must give the
  verdict `tests/contract/test_smoke.py` pins for an untouched starter (exit 1, the template's
  placeholder gate, "3 error(s), 1 warning(s)"). It also checks that the package is imported
  from the venv and holds `templates/DRAFT.md` and the two guides. It is not a gate: the
  gates are the same as before, and this check runs in CI (the `package` job of `tests.yml`,
  three platforms, Python 3.10 and 3.13). Checked by hand on Windows: `uv build --out-dir
  dist`, then `uv run --no-project --python 3.10 python tools/wheel-smoke.py dist`, and the
  same with 3.13 and 3.14.
- **The publish workflow** (`.github/workflows/publish.yml`) runs only on a pushed `v*` tag.
  It builds, refuses a tag that does not name the version built (the tag check was run by
  hand with `v1.0.0` and `v1.0.1`), runs the same check, and uploads from a second job, the
  only one with `id-token: write`, in the `pypi` environment. It uploads with `uv publish
  --trusted-publishing always` rather than a third-party publishing action, so the only
  actions it uses are the ones `tests.yml` already uses plus GitHub's artifact actions. It has
  never run. The owner's steps are in `docs/releasing.md`.
- **Resolved in 1.3.** `templates/DRAFT.md` previously told the draft agent to run `pwsh
  -NoProfile -File "{{PHASEKIT}}/bin/phasekit.ps1" lint` (and `steps`, `gates`), which a wheel
  install lacked. It now uses `{{PHASEKIT_CMD}}`, expanded to `phasekit` in Python and
  `pwsh -NoProfile -File "{{PHASEKIT}}/bin/phasekit.ps1"` in `legacy/pwsh/bin/phasekit.ps1`.
  The README's relative links and images do not resolve on PyPI's project page.

## 4.4 pwsh becomes the legacy version

D4 applied. No module of `src/phasekit` changed behaviour; the pwsh version gains one line on
stderr.

- **Both implementations are 2.0.0** (`$script:PhaseKitVersion`, `config.VERSION`,
  `pyproject.toml`, `uv.lock`), and `CHANGELOG.md` has a 2.0.0 entry. D4 says the pwsh version
  "is frozen at 1.x after 2.0", while the task says to bump both to 2.0.0. Read together: the
  version number stays shared (a log, a bug report and the hand-over all quote one), and what is
  frozen is the pwsh feature set, which takes fixes for real bugs only. 1.0.0 was never tagged,
  so the 2.0.0 entry says it is the first release and includes the 1.0.0 list, and adds what
  came after it (the Python implementation, PyPI, `doctor`, the lint checks, the fixes of
  1.8-1.16).
- **The legacy note.** `legacy/pwsh/bin/phasekit.ps1` prints `$script:LegacyNote` (legacy/pwsh/lib/PhaseKit.ps1) as one
  line on **stderr**, on every call, right after loading the library. stderr, so that nothing
  reading stdout changes: `version` is still one line, `forecast -Json` still parses, a gate
  still reads what it read. `PHASEKIT_NO_LEGACY_NOTE` (any non-empty value) hides it, and so
  does `PHASEKIT_DETACHED`, which `Start-Detached` and `Invoke-Resume` already set around their
  `Start-Process` only: a relaunched child (a detached run, a resumed sequence) does not repeat
  the note, and neither does a gate inside a detached sequence. The script never writes to
  `$env:`. The first version set `PHASEKIT_NO_LEGACY_NOTE` itself after printing; the profile
  function runs the script with `&`, in the caller's own shell, so that write outlived the call
  and the note showed once per terminal (review round 1). A foreground (not detached) run's
  gates that call `legacy/pwsh/bin/phasekit.ps1` now print the note on their stderr; it is one line, and a
  gate is judged by its exit code.
- **The tests hide it.** `legacy/pwsh/tools/run-tests.ps1` and the contract's `PhaseKit.environment()` set
  `PHASEKIT_NO_LEGACY_NOTE=1`: the note is pwsh's alone, not shared behaviour, and no other
  test is about it. Covered by:
  - `legacy/pwsh/tests/version.tests.ps1`, "the version": the library says 2.0.0, and so do
    `pyproject.toml` and `src/phasekit/config.py`; `CHANGELOG.md` has a `## [2.0.0]` entry.
  - `legacy/pwsh/tests/version.tests.ps1`, "the legacy note" (the variable cleared): `version` exits 0 with
    stdout still the version line alone and stderr exactly the note, which names `pipx install
    phasekit` and `docs/legacy-pwsh.md`, and that file exists; `lint` prints it too;
    three `& legacy/pwsh/bin/phasekit.ps1 version` in one pwsh process print it three times and leave
    neither variable set in that process; `PHASEKIT_DETACHED=1` leaves stderr empty;
    `PHASEKIT_NO_LEGACY_NOTE=1` leaves stderr empty and the version line the same. The three
    middle checks fail against the first version (1 note, `[1]` left behind, 1 note).
  - `tests/contract/test_inspect.py::test_version_is_the_packages_and_the_note_stays_off_stdout`,
    both implementations, the note on: stdout is `phasekit <pyproject's version> (` and one
    line; pwsh's stderr is one line with the note, Python's is empty.
  Not in a test: that `Start-Detached` and `Invoke-Resume` set `PHASEKIT_DETACHED` for the
  child (read in legacy/pwsh/bin/phasekit.ps1; the test sets the variable itself).
- **Docs.** The README's Requirements and Install now name Python only (PyPI first, then an
  editable install of a clone, with the installation guard that applies to it); the pwsh
  install, profile function, separate-clone example and the two `tools/*.ps1` schedulers moved
  to `docs/legacy-pwsh.md`, with the support policy and how to move over. The README's reboot
  and watchdog examples are the `python -m phasekit.resilience` ones. `docs/releasing.md` and
  `publish.yml` give their examples as 2.0.0.
- **Updated in 1.3** (`templates/DRAFT.md` now uses `{{PHASEKIT_CMD}}`, expanded to `phasekit`
  by `src/phasekit/scaffold.py` and to `pwsh -NoProfile -File "{{PHASEKIT}}/bin/phasekit.ps1"` by
  `legacy/pwsh/bin/phasekit.ps1`, with `expected_draft` in `tests/contract/test_lessons.py` branched on
  `phasekit.impl`). Still open from 4.4:
  the Python refusal on the installation (`run.refuse_installation`) still suggests
  `pwsh -NoProfile -File ".../bin/phasekit.ps1"`, word for word as pwsh does; and
  `python -m phasekit.resilience` has to be run with the Python phasekit is installed in,
  which for `pipx` and `uvx` is not the `python` on PATH.

## 4.6 Dead code and complexity (Python only)

No behaviour changes: two module-level names went away, and seven functions were split into
helpers whose bodies are the old code in the old order. The contract with `--impl python` is
the check: 402 passed and 1 skipped (403 tests) before and after.

- **How it was measured.** coverage.py and vulture joined the dev extra (`uv.lock` follows).
  The contract runs `python -m phasekit` in a subprocess, so coverage needs its subprocess
  patch and an absolute data file; the run used a scratch rc file (not committed):

  ```
  [run]
  source = phasekit
  parallel = true
  patch = subprocess
  sigterm = true
  data_file = <absolute path>/.coverage
  ```

  then `uv run --extra dev coverage run --rcfile=<rc> -m pytest -q -n auto tests/contract
  --impl python`, `coverage combine` and `coverage report`. The data files start with a dot,
  so a plain `ls` of the data folder shows none. Unused code: `uv run --extra dev vulture
  src/phasekit --min-confidence <n>`.
- **What they found.**

  |                     | before          | after           |
  |---------------------|-----------------|-----------------|
  | `src/phasekit` lines (`wc -l`) | 13,787 | 14,050 |
  | statements (coverage)          | 8,637  | 8,777  |
  | statements the contract reaches | 7,124 (82.48%) | 7,261 (82.73%) |

  The "after" coverage was measured before `COMMANDS` went (below: one statement, always
  run). The lines grew: the splits add a `def`, a docstring and a few returns each, and the
  removals are small. Least reached: `resilience.py` 61% (the Task Scheduler and registry
  paths) and `limits.py` 69% (waits, notices, keeping the machine awake).

  vulture reports nothing at `--min-confidence 100`, and nine names at 60%, every one reached by
  the contract, so the rule "unreached and reported unused" removes nothing by itself:
  - `agent.py` `dwSize` and `resilience.py` `dwFlags`, `wShowWindow`: ctypes structure fields,
    which Windows reads. Kept.
  - `agent.StallGuard.stopped` and `usage.TargetSpend.review_usd`, `review_requests`: written,
    never read in Python. The pwsh originals are the same (`$state.stopped`,
    `reviewUsd`/`reviewRequests`), and `legacy/pwsh/tests/usage.tests.ps1` checks `reviewUsd`. Kept, as
    ported; reached by the contract.

  vulture does not see code whose only caller is itself dead, so the 42 functions the contract
  never enters were checked by hand (`coverage json`, per function). All but one are kept: the
  non-Windows halves of `agent.py` and `auto.py` (process tables, kill), real features the
  contract cannot drive (`git.push_with_retry`, the notices, `python -m phasekit.resilience`
  and its scheduler paths), `usage`'s introsort for more than 16 items, `review`'s UTF-16
  cuts of a long diff, and `plan.CaseInsensitiveDict.__delitem__`, which `MutableMapping` needs.
- **Removed.**
  - `cli.not_ported`, the "phasekit <command>: not ported yet" handler of PLAN.md 3.1. Since
    3.16 every command has its own handler, so no command reached it (never entered by the
    contract). `HANDLERS` is now one dict literal; its 27 keys (the 25 commands of Show-Help,
    `help`, `context-notice`) were compared before and after.
  - `cli.COMMANDS`, the list of Show-Help's commands, which only built `not_ported`'s map.
    Removing `not_ported` left it with no reader (vulture then reported it); nothing in
    `src`, `tests` or `tools` names it.
- **C901 at 20.** `[tool.ruff.lint.mccabe] max-complexity = 20`, and `C901` in `select`.
  Before: 45 functions above 10, 18 above 15, 7 above 20. 20 is the threshold the package met
  once the seven were split; lowering it to 15 means splitting 14 more (16-20 today:
  `watch_logs` and `plan_reference_findings` at 20, then `write_agy_stream_event`, `log_spend`,
  `limit_signal` at 19, ..., and three of the parts below), left for later. `tests/**` and `tools/**` are exempt, as they are
  from the other style rules: the fake CLI's `main` (`tests/fakes/claude.py`) is 56. The seven:
  - `auto._Sequence.walk` (81): `_start_walk` (pause, markers, journal, `_another_runner`,
    `_list_sequence`, `_lint_stops`, `_preflight_stops`), `_reread_sequence`, `_walk_target`
    (`_start_mode`, the run, `_login_gone`, `_retry_failed_run`), `_settle_target`
    (`_answer_unfinished`, the arbiter, `_review_and_merge` with `_review_rejection`,
    `_merge_rejection`, `_fix_round`, `_after_fix_round`; `_push`), `_sequence_complete`. A
    step that returns an int ends the walk with it; None moves on. `walk` is 5 now, and its
    largest part, `_review_and_merge`, 11.
  - `config.config_from_dict` (45): `_read_settings`, `_read_numbers`, `_read_models`,
    `_read_switches`, called in the order the keys were read, so the first bad key is still the
    error.
  - `streams.write_stream_line` (31): `_write_system_event`, `_write_assistant_content`,
    `_write_result_event`.
  - `dashboard.show_dashboard` (29): `_dashboard_on_line`, `_dashboard_now`, `_dashboard_runner`,
    `_dashboard_pace`. They append to the same `out`, so a failure half-way still leaves what
    was drawn before it.
  - `limits.invoke_agent_retries` (28): the loop stays; its state (retries, restarts, switches,
    `live`) moved into `_Retries`, with `after_loop_guard`/`_nudge`, `after_stall`,
    `after_stop`, `_switch_account`, `_stops_here` and `_wait_and_resume`.
  - `usage.read_log_usage` (24): `_request_weight` and `_price_segments`, which builds the
    usage-cache.json entry with its keys in the same order.
  - `forecast.dashboard_frame` (23): `_frame_row`.

  After the splits the largest of these is `config._read_models` (18); `write_stream_line` and
  `read_log_usage` are 17, `dashboard_frame` 15, `show_dashboard` 11.

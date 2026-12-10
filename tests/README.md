# Tests

Each `tests/*.tests.ps1` is a standalone pwsh script that prints `ok`/`FAIL` lines and exits 1
when something failed. `tools/run-tests.ps1` runs every one in its own pwsh and ends with
each file's duration, `N of M test files passed.` and the wall time.

```powershell
pwsh -NoProfile -File tools/run-tests.ps1           # the whole suite, in parallel (about 3-4 minutes)
pwsh -NoProfile -File tools/run-tests.ps1 -Jobs 4   # at most 4 files at once
pwsh -NoProfile -File tools/run-tests.ps1 -Serial   # one at a time, live output (about 19 minutes)
pwsh -NoProfile -File tests/review.tests.ps1        # one file
```

### How the runner schedules the files

- **Parallel by default.** `-Jobs` files run at once, each in its own `pwsh -NoProfile`
  process. The default is the number of processors, capped at 8. A file's output is captured
  and printed as one block when the file finishes, so two files never interleave.
- **Slowest first.** Each run writes the duration of every file to `.phasekit/test-times.json`
  (git-ignored), and the next run starts the longest ones first. A file with no record, such
  as a new one, starts before all of them, largest first.
- **`-Serial`** is the old behaviour: one file at a time, by name, output streamed as it comes.
- **In CI** each file is one `::group::`, printed when it finishes, and a failing file also
  gets an `::error::` line.
- **No legacy note.** The runner sets `PHASEKIT_NO_LEGACY_NOTE=1`, so the line
  `bin/phasekit.ps1` prints on stderr since 2.0.0 is in no file's output; every file that
  starts the CLI sets it too, next to `$phasekit`, so a file run on its own
  (`pwsh -NoProfile -File tests/<name>.tests.ps1`) sees the same output.
  `version.tests.ps1` clears it to check the note itself.

The slowest files were split by scenario group so that no single file sets the wall time.
`models`, `review` and `arbiter` each keep their unit cases and some end-to-end scenarios; the
other scenarios moved, unchanged, to `models-fallback`, `models-accounts`, `models-login`,
`review-verdict`, `review-trust` and `arbiter-edge`. What each group shares (the temporary
root, `Test-Case`, `New-Project`, `Invoke-Sequence`) lives in `models.setup.ps1`,
`review.setup.ps1` and `arbiter.setup.ps1`. These are dot-sourced and are not test files
themselves: the runner only picks up `*.tests.ps1`. `antigravity-readonly` (a read-only agy run
refused a command) uses `arbiter.setup.ps1` too, with the fake agy put on `PATH` before the fake
claude. `models-agy-login` (a lost agy login, agy's reset time, agy's closed standard input) and
`models-account-wait` (the way back to Claude, and a wait ended by another account's login)
share `agy-login.setup.ps1`: a runner started in a process of its own, and a login changed
while the run waits (PLAN.md 1.14).

No test spends real quota. Everything that would call `claude` or `agy` calls a fake CLI
found first on `PATH`.

## The fake CLIs

There are two sets of fakes. They behave the same way, and the suite passes with either.

| Set | Folder | Language |
|---|---|---|
| pwsh (the default) | `tests/fake-claude/claude.ps1`, `tests/fake-agy/agy.ps1` | PowerShell |
| Python | `tests/fakes/claude.py`, `tests/fakes/agy.py` (shared code in `_fake.py`) | Python 3, standard library only |

The Python set exists for the Python port (PLAN.md, Phase 2 onwards): its tests will drive
the same fakes without needing pwsh.

### Picking a set: `PK_FAKES`

`tests/use-fakes.ps1` reads `PK_FAKES` and sets `$fakeClaude` and `$fakeAgy`, the folders the
tests put on `PATH`. The tests that run the fakes dot-source it: `antigravity` and `lint`
directly, and the `arbiter*`, `models*` and `review*` files through their `*.setup.ps1`.

| `PK_FAKES` | Fakes on `PATH` |
|---|---|
| unset, or `pwsh` | `tests/fake-claude` and `tests/fake-agy` |
| `python` | `tests/fakes` (both CLIs in one folder) |

To run the suite with the Python fakes:

```powershell
$env:PK_FAKES = 'python'; pwsh -NoProfile -File tools/run-tests.ps1
```

```sh
PK_FAKES=python pwsh -NoProfile -File tools/run-tests.ps1
```

`PK_PYTHON` picks the interpreter the shims start. The default is `python` on Windows and
`python3` elsewhere.

`stall.tests.ps1`, `midrun.tests.ps1` and `version.tests.ps1` build their own throwaway `claude`
stubs. They do not use either set, so `PK_FAKES` does not change them.

### What the fakes do

Each call does, in the current directory, what that kind of call would do with a real CLI,
and writes the stream-json the runner reads.

**claude**

| Kind | Recognised by | What it does |
|---|---|---|
| `run` | no `--resume` | writes `work.txt`, ticks `A.1` in `PLAN.md`, commits. The Python fake, on the `plan/phase-<target>` branch of any other target, writes `work-<target>.txt` and ticks that target instead, so a sequence of several targets has something to commit for each (`tests/contract/test_auto.py`, PLAN.md 4.7) |
| `resume` | `--resume <id>` | a fix round: on the call `PK_FIX_AT` names, writes `good.txt` and commits |
| `review` | `--allowedTools` | answers the next verdict from `PK_REVIEWS` |
| `arbiter` | `--allowedTools`, and the prompt says "You are the ARBITER" | answers as `PK_ARBITER` says |

**agy**

| Kind | Recognised by | What it does |
|---|---|---|
| `run` | none of the below | writes `work.txt`, ticks `A.1`, commits |
| `resume` | `--conversation <id>` | writes `work.txt` and `good.txt`, ticks `A.1`, commits |
| `review` | `--mode plan` | answers the next verdict from `PK_AGY_REVIEWS`, else `PK_REVIEWS` |
| `arbiter` | `--mode plan`, and the prompt says "You are the ARBITER" or asks for a `DECISION: ANSWER` | answers as `PK_ARBITER` says (`ANSWER`, `ESCALATE`, `NONE`) |
| `fresh` | the prompt says "Why you are taking over" | like `resume`, on a new conversation |

Two more answer `phasekit doctor` and are not calls: nothing is recorded for them.
`claude auth status` exits 0, or 1 for an account `PK_CLAUDE_LOGGED_OUT` names, and
`agy models` prints agy 1.5.11's list shape (a `Fetching available models...` line, then
`<id><tab><label>`) for the models `PK_AGY_MODELS` names. `agy --log-file <f> models` (the
flag before the subcommand, as agy 1.5.12 takes it) also writes to `<f>` the line agy's own log
has when its Google login holds (`OAuth: authenticated successfully as ...`), or with
`PK_AGY_AUTH=1` one that says it is not logged in. `doctor.tests.ps1` drives both; it never
runs `doctor -Live`.

### Environment variables

| Variable | Fake | Effect |
|---|---|---|
| `PK_FAKE_DIR` | both | the folder where the recorded files go (required) |
| `PK_REVIEWS` | both | the reviewers' verdicts in order, comma-separated: `PASS`, `FAIL`, `NONE` (claude: an answer with no verdict). Past the end: `PASS` |
| `PK_FIX_AT` | claude | the resume call that fixes the work (1 = the first; default 1) |
| `PK_TAMPER` | claude | `1`: the reviewer writes `tampered.txt` |
| `PK_ASK` | claude | `1`: the first run stops to ask a question, with nothing done |
| `PK_ASK_ON_FIX` | claude | `1`: the first fix round undoes its commit and asks; the next one commits |
| `PK_ARBITER` | claude | `ANSWER` (default), `ESCALATE`, `NONE` (no decision), `TAMPER` (writes a file) |
| `PK_CLAUDE_LIMIT` | claude | `1`: every run and resume meets the usage limit |
| `PK_CLAUDE_LIMIT_ACCOUNTS` | claude | those accounts (the last segment of `CLAUDE_CONFIG_DIR`) meet the limit |
| `PK_CLAUDE_LIMIT_KINDS` | claude | those kinds of call meet the limit (`resume`, say) |
| `PK_CLAUDE_LIMIT_MODELS` | claude | calls with those `--model` values meet the limit (`sonnet`, say: the fallback `haiku` does not) |
| `PK_CLAUDE_LIMIT_LOGINS` | claude | calls under an account whose `.claude.json` holds one of those `accountUuid`s meet the limit: a login, not a directory, is what is spent |
| `PK_CLAUDE_AUTH_ACCOUNTS` | claude | those accounts' login has expired (not for reviews) |
| `PK_CLAUDE_LOGGED_OUT` | claude | `claude auth status` reports those accounts (the last segment of `CLAUDE_CONFIG_DIR`, `.claude` when unset) logged out and exits 1 |
| `PK_AGY_MODELS` | agy | the ids `agy models` lists, comma-separated (default: the fake models the tests use) |
| `PK_CRASH` | claude | `1`: the first run dies, exit 1, with nothing done and nothing said; `dirty`: after writing `work.txt`, uncommitted |
| `PK_SESSION_ID` | claude | `<id>`: a new conversation gets this session id instead of a random one |
| `PK_DEAD_SESSION` | claude | `1`: every resume prints `No conversation found with session ID: <id>` and exits 1 |
| `PK_TRANSIENT` | claude | `<text>`: the first run ends on an `error_during_execution` result with that text, exit 1 |
| `PK_STALL` | claude (Python fake only) | the first run goes quiet: `hang` (no output), `idle` (Antigravity's idle line, then none), each for `PK_STALL_SECONDS` (default 300); `talk`: a status line a second, for `PK_STALL_SECONDS` (default 6); `killhost` (Windows): stops the console hosts of the runner named in the temporary repository's mark, once that runner's command line names the repository, then hangs like `hang`. Then it does its work |
| `PK_STALL_SECONDS` | claude (Python fake only) | how long `PK_STALL` lasts, in seconds |
| `PK_COMPACT` | claude | `2,2,0`: the n-th `run` or `resume` call (1 = first) is compacted that many times (a `compact_boundary` event each) with no change to the tree, then ends with nothing done; the Python fake first hangs for `PK_LOOP_SECONDS` (default 90), so only the loop guard ends it sooner |
| `PK_COMPACT_WRITE` | claude | with `PK_COMPACT`, the call writes after each compaction instead, and goes on to do its work. `1`: a new file each time (`draft-<n>-<c>.txt`); `same`: one untracked file growing (`draft.txt`); `dir`: new files in one new untracked directory (`drafts/`); `tracked`: one tracked file growing (`.gitignore`). The last three leave the porcelain status as it was after the first write: only the content changes |
| `PK_LOOP_SECONDS` | claude (Python fake only) | how long a `PK_COMPACT` call hangs after its compactions, in seconds |
| `PK_BUSY` | claude | `6,6`: the n-th `run` or `resume` call writes a line every half second for that many seconds, changes nothing, and ends with nothing done |
| `PK_BUSY_WRITE` | claude | `1`: with `PK_BUSY`, each half second also adds a line to `draft.txt`, and the call then goes on to do its work. The Python fake also writes it before its first line, and goes on editing past `PK_BUSY` until the runner has logged every line it printed, so a runner far behind never reads them with a tree that stands still |
| `PK_ORPHAN` | claude (Python fake only) | `1`: the first run leaves a sleeper running whose parent has exited, naming the project on its command line (Windows) |
| `PK_FINAL` | claude (Python fake only) | `<text>`: a `run` call ends with this final message (newlines kept) instead of `Done.` and an empty `LESSONS` block; the contract's lessons tests put the block they need in it |
| `PK_STREAM_FAULT` | claude (Python fake only) | `1,1`: the n-th `run` or `resume` call (1 = first) prints 20 lines, then `{"type":"system","subtype":"stream_fault"}`, the line a runner with `PHASEKIT_TEST_STREAM_FAULT` set to it fails to read; then it stays silent for `PK_LOOP_SECONDS` (default 90) and ends, exit 1, with nothing done, so only an agent nobody stopped writes `outlasted.txt` |
| `PK_LOG_HOLD` | claude (Python fake only) | `1`: the n-th `run` or `resume` call holds the runner's newest `phase-*.log`, open for reading and sharing only writing, while it prints 200 lines and until the runner has logged them all (Windows), then does its work: the holder that made `Add-Content` throw "Stream was not readable" |
| `PK_PROBE` | claude (Python fake only) | `.claude=0.25/0.5,.claude-b=1/1`: what a `phasekit account -Live` call (`--no-session-persistence`) under that account reads, five-hour and weekly share; `1` is spent (rejected, and the limit message). An account not named gets no reading |
| `PK_AGY_LIMIT` | agy | `1`: every call fails with a quota error |
| `PK_AGY_RESET` | agy | with `PK_AGY_LIMIT`: the quota error says `Resets in <value>` (`4h34m50s`, say) |
| `PK_AGY_AUTH` | agy | `1`: every call answers as agy 1.5.12 did with its login gone (`Authentication required`, an OAuth URL, a wait for a code, `authentication failed or timed out`), exit 1; and `agy --log-file <f> models` logs no login |
| `PK_AGY_AUTH_SECONDS` | agy (Python fake only) | with `PK_AGY_AUTH`: how long it waits for a code on standard input (default 3) |
| `PK_AGY_REVIEWS` | agy | the agy reviewer's own verdicts |
| `PK_AGY_DENY` | agy | `n`: the first `n` `review` calls, and the first `n` `arbiter` calls, are refused a command the way agy 1.5.11 refuses one (a failed `run_command` step, a stderr line, a `SUCCESS` result with an empty response and `denied_actions`). A refused call uses up no verdict |

### Recorded files

All are in `$PK_FAKE_DIR`, one entry appended per call.

| File | Fake | One entry |
|---|---|---|
| `calls.txt` | claude | `<kind> <model> <effort>` |
| `calls.txt` | agy | `agy-<kind> <model> <mode>` |
| `prompts.txt` | both | `=== <kind>` (or `=== agy-<kind>`), then the prompt |
| `accounts.txt` | claude | the account: the last segment of `CLAUDE_CONFIG_DIR`, else `.claude` |
| `flags.txt` | claude | `<kind> autocompact=<value> settings=<the --settings JSON, or ->`: the ceiling and the context hook each call got |
| `settings.txt` | agy | the `--settings` JSON |
| `promptfiles.txt` | both | `<length> <path>`: a prompt that came through a file, the length of the short prompt on the command line and the file it named |
| `times.txt` | claude (Python fake only) | `<kind> <epoch seconds>`: when the call started, with `PK_STALL` set |
| `outlasted.txt` | claude (Python fake only) | `<kind> <n>`: a `PK_COMPACT` hang, a `PK_BUSY` stretch or a `PK_STREAM_FAULT` silence that ran to its end, so nothing stopped it; a test of the loop guard, or of an error mid-run, expects none, whatever the machine's load |
| `pids.txt` | claude (Python fake only) | `agent <pid>` and `orphan <pid>`, with `PK_ORPHAN=1`; `fault <pid>`, for a call that printed the `PK_STREAM_FAULT` line |
| `held.txt` | claude (Python fake only) | `<kind> <n> held`, or `none` when no log was there to hold, with `PK_LOG_HOLD` |
| `hosts.txt` | claude (Python fake only) | with `PK_STALL=killhost`: `runner <pid>` and `killed <pid>`, or `refused ...` when the repository or the runner fails the checks |
| `probes.txt` | claude (Python fake only) | `<account> <model>`: a `phasekit account -Live` call |
| `stdin.txt` | agy (Python fake only) | with `PK_AGY_AUTH=1`: what the wait for a code found on standard input: `eof` (closed), `line` (one was typed) or `open` (nothing, until the wait ran out) |

`PK_STALL`, `PK_ORPHAN` and `PK_STREAM_FAULT` exist in the Python fake only: the pwsh fake is a
script the runner runs inside its own process, which can neither go silent apart from it nor
leave a process behind. `PK_LOG_HOLD` is there for the contract, its only user. The same goes for `PK_AGY_AUTH_SECONDS` and `stdin.txt`: only a process of its own has
a standard input of its own. `PK_FINAL` is there only because the contract is its only user. Every contract run
uses the Python fake (`tests/fakes`), under either implementation.

A prompt longer than phasekit puts on a command line (8,000 characters) comes as a short one
whose last line is `Prompt file: <path>`. Both fakes read that file, as the real agent is told
to, and treat its text as the prompt: `prompts.txt` and the choice of kind see the whole of it.

## The launch shims

`tests/fakes` holds a shim for each way a caller looks a command up:

| Shim | Used by | How it passes the arguments |
|---|---|---|
| `claude`, `agy` (sh) | Linux and macOS | `exec python3 claude.py "$@"`: exact |
| `claude.ps1`, `agy.ps1` | pwsh on any OS (pwsh prefers a `.ps1` to a `.cmd` in the same folder) | `& python claude.py @args`: exact |
| `claude.cmd`, `agy.cmd` | Windows callers that go through `PATHEXT`: Python's `shutil.which`, `subprocess`, cmd.exe | see below |

The `.ps1` launchers are there because a `.cmd` cannot pass phasekit's arguments on. Every
prompt has more than one line, and cmd.exe cuts `%*` at the first newline. pwsh also passes
arguments to a `.cmd` without escaping their embedded quotes. So the `.cmd` shims pass
nothing: they set `PK_FAKE_VIA_CMD=1`, and the fake reads its arguments back from the command
line of the cmd.exe that ran the shim, split the way the C runtime splits it.

This round-trips what Python's `subprocess` sends: multi-line prompts, quotes, `%`, `^`, `&`,
`|`, `<`, `>`, a trailing backslash, an empty argument. What cmd.exe acts on before the shim
runs still happens. On the first line of the command, an unquoted `&`, `|`, `<` or `>` is a
cmd.exe operator. Callers that quote their arguments, as `subprocess` does, do not run into
this. A pwsh caller never reaches the `.cmd`.

## The behaviour contract

`tests/contract` is the language-neutral contract (PLAN.md Phase 2): pytest tests that drive
the `phasekit` command as a black box and check only what a user can observe (exit codes,
output, files, git state). The same tests run against either implementation. The dev tools
live in the project's `.venv` through `uv`, never in the machine's Python:

```powershell
uv run --extra dev python tools/contract-coverage.py                          # every config key in a test (2.3)
uv run --extra dev python -m pytest -q -n auto tests/contract --impl pwsh     # with the line above, the "contract (pwsh)" gate
uv run --extra dev python -m pytest -q -n auto tests/contract --impl python   # the "contract (python)" gate: the ported areas only
uv run --extra dev python -m pytest -q tests/contract/test_smoke.py           # one file, serial
```

`--impl` defaults to `PHASEKIT_IMPL`, else `pwsh`. `pwsh` runs `pwsh -NoProfile -File
bin/phasekit.ps1`, `python` runs `python -m phasekit`. Tests use the pwsh flag spelling
(`-DryRun`, `-Json`).
Every call gets `PHASEKIT_NO_LEGACY_NOTE=1`: pwsh's legacy note is not shared behaviour.
`test_version_is_the_packages_and_the_note_stays_off_stdout` turns it on, and checks it stays
on stderr.

**Areas.** Every contract test carries `@pytest.mark.area(...)` naming every port area it needs:
config, plan, git, gates, lessons, prompt, models, streams, limits, forecast, review, runs,
sequence, resilience, draft. A test without one, or with an unknown name, stops the run. With
`--impl python` a test runs only when all its areas are listed in `tests/contract/ported.txt`
(one per line, `#` comments allowed); the others are deselected, and a run that selects nothing
is green.

**What `conftest.py` gives a test:**

| Fixture or helper | What it is |
|---|---|
| `empty_repo` | a git repository on `main` in the test's own temporary folder: one commit, a README, a local identity, no plan |
| `repo` | `empty_repo` plus the minimal plan of `tests/models.setup.ps1`: task A.1, its ledger box, PROMPTS.md, phasekit.json with the `good` gate; `add_plan(repo, settings, section, good)` builds a variant |
| `phasekit` | runs the implementation under test: `phasekit("lint")` returns `code`, `stdout`, `stderr`, `output`; `phasekit.fake_file("calls.txt")` reads what the fakes recorded |
| `state` | reads the files of invariant 4: `config()`, `ledger()`, `prompt_block()`, `lessons()`, `journal()`, `runner()`, `pause()`, `watchdog()`, `gates_green()`, `session()`, `decisions()`, `stopped()`, `finished()`, `logs()`, `account()`, `account_limits()` |

Every call gets its own environment: `tests/fakes` first on PATH, `PK_FAKE_DIR`, `PHASEKIT_HOME`
and `PHASEKIT_CLAUDE_HOME` in the test's folder, `CLAUDE_CONFIG_DIR`, `PHASEKIT_DETACHED`, `PHASEKIT_NOW` and `PHASEKIT_TEST_STREAM_FAULT` unset, and none of the
fakes' `PK_*` variables except those the test passes (`phasekit("auto", env={"PK_REVIEWS":
"approve"})`). Before each call a guard looks `claude` and `agy` up on that PATH, the way pwsh
and Python's `shutil.which` would, and fails the test unless both land in `tests/fakes`
(invariant 5: a test never reaches a real CLI).

### Resilience: the pwsh scenarios and their contract tests (2.6)

Every section of `resilience.tests.ps1`, `pause.tests.ps1` and `stall.tests.ps1`, and the
contract tests that pin the same behaviour from outside. Tests without a file name are in
`test_resilience.py`. A case that calls a runner function directly, with no command or file a
user could reach, maps to the behaviour it serves. Its unit check stays in the pwsh file.

| pwsh file | Scenario | Contract test |
|---|---|---|
| resilience | reading a plan back | `test_lint::test_plan_sections_names_the_plans_own_labels`, `test_inspect::test_steps_lists_the_sequence_with_its_ledger_boxes` |
| resilience | what a target is run with | `test_models::test_the_entry_model_beats_its_tier`, `test_the_entry_effort_applies_on_top_of_its_tier`, `test_without_auto_tier_the_default_model_runs` |
| resilience | the size of a conversation | `test_inspect::test_steps_with_a_target_prints_its_section`, `test_steps_with_a_target_outside_the_sequence`, `test_forecast::test_spend_reads_a_targets_cost_back_out_of_its_log`, `test_spend_counts_every_attempt_of_a_target` |
| resilience | what a stop note can say | `test_auto::test_a_failing_gate_stops_the_sequence_with_a_note`, `test_merge::test_auto_stops_on_a_dirty_tree_with_a_note`, `test_detach_follows_a_stop_to_its_note_and_exits_1` |
| resilience | knowing whether a runner is there | `test_resume_leaves_a_live_runner_alone`, `test_the_watchdog_leaves_a_live_runner_alone`, `test_the_watchdog_does_not_restart_another_machines_runner`, `test_detach_follows_the_run_and_ends_with_the_sequence` |
| resilience | watching a runner that died | `test_the_watchdog_has_nothing_to_watch_when_no_sequence_runs`, `test_a_deliberate_stop_is_not_a_death_to_the_watchdog`, `test_the_watchdog_restarts_a_killed_runner`, `test_the_watchdog_gives_up_on_a_run_that_keeps_dying` |
| resilience | a task that ended without committing | `test_auto::test_a_target_that_ended_without_committing_is_answered_once`, `test_a_target_that_ends_without_committing_twice_stops`, `test_a_question_stops_the_sequence_without_a_retry`, `test_merge::test_check_from_another_branch` |
| resilience | what a failing gate leaves in the stop note | `test_auto::test_a_failing_gate_stops_the_sequence_with_a_note`, `test_detach_follows_a_stop_to_its_note_and_exits_1` |
| resilience | resuming a conversation the machine no longer has | `test_a_dead_session_drops_the_pin_and_a_fresh_session_finishes_the_work`, `test_a_crash_with_no_diagnosis_gets_one_resume`, `test_a_dropped_connection_is_waited_out_and_resumed`, `test_a_network_error_the_run_gave_up_on_is_resumed_by_the_sequence`, `test_logs_shows_a_dead_session_as_failed_with_its_error` |
| resilience | the progress journal | `test_auto::test_the_journal_records_each_step_in_order`, `test_each_sequence_starts_its_journal_afresh`, `test_gates::test_gates_run_by_hand_write_no_journal` |
| resilience | reading back a log that is hours old | `test_logs_dates_a_finished_run_by_the_log_and_says_done`, `test_logs_shows_a_dead_session_as_failed_with_its_error` |
| resilience | deciding that a target is done | `test_merge::test_auto_skips_a_target_ticked_on_main_with_no_branch`, `test_auto_runs_a_target_ticked_over_an_empty_branch`, `test_finished_work_then_merges`, `test_a_phase_with_an_unticked_task_is_blocked`, `test_a_phase_with_every_task_ticked_is_ready` |
| resilience | the prompt for work nobody remembers writing | `test_a_dead_session_drops_the_pin_and_a_fresh_session_finishes_the_work` (the prompt the fresh session gets) |
| pause | the marker | `test_pause_with_nothing_running_holds_the_sequence`, `test_an_unreadable_marker_still_holds_the_sequence`, `test_pause_over_a_killed_runner_keeps_the_target_it_died_on` |
| pause | relaunching the same runner | `test_pause_stops_a_live_runner_and_its_orphans_and_resume_carries_on`, `test_resume_without_a_recorded_command_lifts_the_pause_and_says_how_to_start` |
| pause | relaunching a runner of either implementation | `test_handover::test_a_pause_by_one_holds_the_other_and_its_resume_carries_on_in_the_other` |
| pause | a stale git lock | `test_resume_removes_a_git_lock_left_by_the_stopped_run`, `test_resume_leaves_a_git_lock_alone_while_a_git_runs` |
| pause | stopping a runner stops what it started | `test_pause_stops_a_live_runner_and_its_orphans_and_resume_carries_on` |
| pause | what the runner left in the background | `test_pause_stops_a_live_runner_and_its_orphans_and_resume_carries_on` (`PK_ORPHAN`) |
| stall | an agent that stops writing | `test_a_silent_agent_is_stopped_and_its_conversation_resumed` |
| stall | an agent that keeps talking | `test_an_agent_that_keeps_talking_is_left_alone` |
| stall | Antigravity idling on background tasks | `test_an_idle_agent_waiting_on_background_tasks_is_caught_in_a_fifth_of_the_time` |
| stall | the guard off | `test_stall_minutes_0_waits_for_the_agent_as_before` |
| stall | a stall, then a resume in the same conversation | `test_a_silent_agent_is_stopped_and_its_conversation_resumed` |
| stall | what the guard stops: the agent, nothing else of the runner | `test_a_detached_runner_survives_the_guard_and_carries_on` |
| stall | an exception after the agent started | `test_a_runner_that_lost_its_console_stops_and_keeps_its_mark` (no native commands), `test_merge::test_auto_stops_on_a_dirty_tree_with_a_note` (before the agent) |
| stall | a silent agent in a detached sequence | `test_a_detached_runner_survives_the_guard_and_carries_on` |
| stall | a runner that lost its console mid-run | `test_a_runner_that_lost_its_console_stops_and_keeps_its_mark` (`PK_STALL=killhost`) |
| stall | this repository, after both sequences | every contract test runs in its own temporary repository, and the fakes refuse any other (`killhost` checks the repository and the runner before acting) |
| stall | settings | `test_config::test_every_validation_error` and `test_values_that_are_accepted` (their `stallMinutes` rows), `test_stall_minutes_0_waits_for_the_agent_as_before`. The 45-minute default shows only after 45 silent minutes, so it stays in `stall.tests.ps1` |

### Hand-over between the implementations (4.1)

`test_handover.py` starts a sequence with the implementation `--impl` names, stops it, and
carries it on with the other one, in the same repository, fakes and `PHASEKIT_HOME`: mid-target
(the runner killed while its agent works), waiting out a usage limit (killed during the wait),
paused, and stopped with a question. The contract (pwsh) gate runs each of them pwsh to Python,
the contract (python) gate Python to pwsh. Which implementation made an agent call is read from
the fake's `flags.txt`, whose SessionStart hook names the executable that started it.

### Rendering: golden files and a frozen clock (2.7)

`test_rendering.py` pins what a user reads, character for character: `phasekit logs` and
`logs -Full` over four recorded streams, and `phasekit dashboard` mid-sequence, stopped over a
killed runner, and finished. It mirrors `stream.tests.ps1`, whose cases check pieces of a line;
these check the whole screen.

- **Inputs** are recorded logs, trimmed and anonymised, in `tests/contract/rendering/`:
  `claude.log` and `claude-failed.log` (stream-json), `agy.log` and `agy-quota.log` (agy
  events and the plain lines around them). **Expected screens** are in
  `tests/contract/rendering/golden/`, UTF-8. After a deliberate change of rendering, rewrite
  them and read the diff, which is the change a user will see:

  ```powershell
  $env:PK_UPDATE_GOLDEN = '1'; uv run --extra dev python -m pytest -q tests/contract/test_rendering.py; Remove-Item Env:PK_UPDATE_GOLDEN
  ```

- **`PHASEKIT_NOW`** (an ISO 8601 instant) freezes the clock that rendering reads: the age of
  a log, an agy event's time, "today" for an account reading, the forecast. With an offset or
  `Z` it is that instant; without one it is UTC. Unset, empty or unparseable, it is the real
  clock. The harness unsets it for every call; a test sets it when it wants it.
  `clock.tests.ps1` is its pwsh test.
- **No dependence on the day or the time zone.** The clock is frozen at 2026-06-10 10:30 local
  time, a fixture's UTC stamps are rewritten to the same wall-clock time in this machine's
  zone, and log times are set from local times.
- **No dependence on the code page.** pwsh writes a redirected stdout in the console's code
  page (850, 437...), or in UTF-8 while another phasekit sharing the console runs an agent or
  a gate. `conftest.decode_stdout` reads bytes that are valid UTF-8 as UTF-8 and anything else
  in the OEM code page. The em dash, missing from those code pages, comes out as `-`, so
  dashes are folded to `-` on both sides.

### Lessons and draft (2.8)

`test_lessons.py` drives the lessons store through the command line and checks what it prints
and what it leaves in `.phasekit/logs/lessons.json`. It mirrors `lessons.tests.ps1`, which
checks the same rules in process. It also checks `phasekit draft -DryRun`, which no pwsh test
runs.

| `lessons.tests.ps1` section | Contract tests |
|---|---|
| reading the LESSONS block | `test_a_run_applies_the_lessons_block_of_its_final_message` (every rejection reason), `test_only_the_last_lessons_block_counts` (headings, list markers, fences, `NONE`), `test_lessons_add_refuses_a_malformed_lesson`, `test_the_limits_are_inclusive` |
| the scoring rules | `test_a_run_applies_the_lessons_block_of_its_final_message` (ADD, the same lesson from another target, CONFIRM once per target and never one's own, WRONG down to retirement, EDIT), `test_lessons_add_starts_a_lesson_from_the_owner_at_score_2` (an operation applied once, a lesson worded alike) |
| the store on disk | `test_lessons_add_starts_a_lesson_from_the_owner_at_score_2`, `test_lessons_drop_retires_a_lesson_with_the_reason`, `test_a_store_that_cannot_be_read_is_reported_and_left_untouched` |
| collecting from a log | `test_a_run_applies_the_lessons_block_of_its_final_message`, `test_a_lessons_block_of_none_writes_an_empty_store`, `test_with_lessons_off_a_run_collects_nothing` |
| what the next agent is told | `test_the_prompt_lists_the_lessons_best_first`, `test_the_prompt_says_none_yet_with_no_lessons` |
| the settings | `test_over_the_cap_the_lowest_score_and_then_the_oldest_is_retired` (`lessonsMax`), `test_lessons_max_chars_is_the_budget_of_the_list` (`lessonsMaxChars`), `test_lessons_lists_nothing_yet_and_says_lessons_are_off` (`lessons`) |
| two writers at once | `test_writers_at_once_lose_no_lesson`, `test_a_writer_waits_for_the_lock`, `test_a_lock_held_too_long_fails_the_writer_and_keeps_the_store` |

- **A LESSONS block from a run.** The Python fake's `run` call ends its final message with
  `PK_FINAL` when it is set, so a test writes the block it needs and runs `phasekit run A.1`.
- **The lock.** A test holds `lessons.json.lock` the way another phasekit would: on Windows,
  an open handle (a writer that opens the file without sharing then fails) with its first byte
  locked; elsewhere, an exclusive `flock`, which is how .NET implements `FileShare.None`.
- **Draft.** The expected prompt is built from the `templates/DRAFT.md` of the installation the
  prompt names, with its four placeholders filled. The date is that of the day the command ran,
  read from the real clock (`PHASEKIT_NOW` does not change it). The output is decoded the same
  way as in the rendering tests. The tests also check that no `claude` was started and that
  nothing was written to the folder.

### An error mid-run (1.16)

"Stream was not readable" stopped three sequences while the runner read the agent's output.
The cause was `Add-Content` meeting a holder of the log (docs/port-notes.md, 1.16). Two things
make a run fail in the same place on purpose:

- **`PHASEKIT_TEST_STREAM_FAULT`**, read by the runner, for tests only: the line of the agent's
  output that is exactly this text makes the read fail with "Stream was not readable" (an
  `ArgumentException` in pwsh, a `ValueError` in Python). The fakes print such a line
  (`PK_STREAM_FAULT` in the Python fake, the `fault` mode of `midrun.tests.ps1`'s own stub).
  The contract leaves it unset unless a test passes it. The Python runner reads it in
  `src/phasekit/testhooks.py`.
- **A holder of the log** that shares only writing (`PK_LOG_HOLD`, and the `hold` mode of the
  stub): the real cause. Before 1.16 it made the runner stop; now it must not.

**`PHASEKIT_TEST_SUSPEND`**, read by the Python runner's gates, for tests only: every attempt
of a gate reports that many seconds of suspension, as if the machine had slept through it
(`test_gates.py`). The contract leaves it unset unless a test passes it. It is read in
`src/phasekit/testhooks.py`.

**`PHASEKIT_TEST_WAIT_SECONDS`**, read by the Python runner, for tests only: a wait for a
dropped connection, a usage limit, a network error the run gave up on, or the resume after an
error mid-run (30 s, then 2 min) lasts at most that many seconds. What the wait says (its
minutes, its resume time, "resuming the same conversation in 30 s") does not change. The
network tests of `test_resilience.py` and every test of `test_midrun.py` pass it, since they
check what a wait says and what follows, not its length; pwsh has no such switch and waits
the minutes out. The contract leaves it unset unless a test passes it. It is read in
`src/phasekit/testhooks.py`.

**`PHASEKIT_TEST_POLL_SECONDS`**, read by the Python runner, for tests only: while it waits,
the runner looks again at most every that many seconds, never under 0.1 s: the next look of
a usage-limit wait (every 60 s, for a switch of account, a new login or a usable Claude
account) and of a wait for the owner's answer (every 30 s at most). A poll already shorter is
left as it is. The wait's own length does not change, and neither do the polls of the stall
guard and the loop guard, which are part of what their tests measure. The account-wait tests
of `test_limits.py` and `test_owner_wait.py`'s answer given while it waits pass it; pwsh has
no such switch and looks every 60 s. The contract leaves it unset unless a test passes it.
It is read in `src/phasekit/testhooks.py`.

`src/phasekit/testhooks.py` is the one place the Python runner reads a test-only variable;
`tests/unit/test_testhooks.py` fails if another module names one.

| `midrun.tests.ps1` section | Contract test (`test_midrun.py`) |
|---|---|
| when to resume | `test_an_error_mid_stream_is_resumed_in_the_same_conversation_and_the_target_merges`, `test_a_third_error_mid_stream_is_the_stop_with_the_whole_error` |
| the whole error | `test_an_error_mid_stream_stops_the_agent_and_the_log_says_where_it_was_thrown` |
| an error reading the agent's output | `test_an_error_mid_stream_stops_the_agent_and_the_log_says_where_it_was_thrown` |
| a holder of the log that shares only writing (the cause) | `test_a_holder_of_the_log_that_shares_only_writing_does_not_stop_the_run` |
| one error in a detached sequence | `test_an_error_mid_stream_is_resumed_in_the_same_conversation_and_the_target_merges` |
| a refusal to start (1.13) | `test_a_refusal_to_start_is_still_could_not_start_with_no_retry` |
| a holder of the log in a detached sequence | `test_a_holder_of_the_log_that_shares_only_writing_does_not_stop_the_run` (a single run) |
| three errors in a detached sequence | `test_a_third_error_mid_stream_is_the_stop_with_the_whole_error` |

The contract's single runs are in the runs area, and its sequences in the sequence area too, so
under `--impl python` they wait for PLAN.md 3.13 and 3.14. The resumes wait their real 30 s and
2 min: the three-error tests take about three minutes.

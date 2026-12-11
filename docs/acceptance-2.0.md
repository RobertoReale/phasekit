# Acceptance of phasekit 2.0 (PLAN.md 4.7)

An independent end-to-end check of the final state of this repository, done on 2026-11-24 on
the owner's machine (Windows 11 Pro 10.0.26300, 20 logical processors, PowerShell 7.6.10,
Python 3.13.11 in the project's `.venv` and 3.14.0 for the installed wheel, uv 0.9.21). Nothing
here relies on the ledger, earlier reports or commit messages: every row was run for this
document, and gives the command, what it printed, and when.

`main` was at `8998d55` (tree `2db2415d`) when the check started. Scratch work lived in
`%TEMP%\pk47`, outside the repository. No real `claude` or `agy` was called by anything here:
every agent was the fake of `tests/fakes` (invariant 5), and the scripts checked that `claude`
and `agy` resolved to it before they ran.

**Verdict: every row is green.** Some checks were missing, one test could fail on an idle
machine and two let a reverted fix through; the tests that close those gaps are in the same
commit as this document (see "What this check had to add"). No product code changed.

A first version of this document was rejected by an independent review on two counts, both
right: the serial contract run of 1.7 had a failure and had not been run again once its cause
was fixed, and both serial runs had shared the machine with other work; and the revert of 1.11
had not run one of the tests this check added. Both are redone below ("Re-run after the
review"); the earlier serial runs are kept there as what they were.

The runner's gates then failed on the reviewed commit, on a laptop on battery, and two more
runs of the gates on 2026-11-25 each had one failure, one on a machine loaded by other programs
and one after a sleep, on battery. Every failure named a timing bound that a slowed machine
overruns, and every named test passed alone; the one test among them that this check had
changed, a `-Detach` follow test, failed on a wait its change cannot reach (row 1 and "Noticed,
not acted on"). The runner's next run failed once more, on energy saver, and the
test that failed passed alone and under load on mains. The verdict holds for a machine that is
not throttled: the three earlier runs of every gate were green, and so was the run after the
second failure.

## What this check had to add

- **Contract tests for weaknesses only the pwsh suite pinned.** Rows 1.8 (the six measured
  commands), 1.11, 1.12 and two parts of 1.14 had in-process pwsh tests and no contract test,
  so nothing showed that the Python version holds them. Seven test functions were added; each
  passes against both implementations, and fails with its fix reverted (row 4):
  - `test_review.py`: `test_the_agy_reviewers_rule_allows_the_measured_read_only_chains_and_nothing_else`,
    `test_a_reviewer_that_fails_to_start_does_not_erase_another_reviewers_verdict`,
    `test_a_lone_reviewer_that_fails_to_start_is_inconclusive_with_the_error` (the last two on Windows
    only: they need its 32,767-character command line);
  - `test_prompt.py`: `test_a_prompt_longer_than_the_command_line_reaches_the_agent_whole`, for
    `sonnet` and `agy:gemini-fake`;
  - `test_rendering.py`: `test_dashboard_shows_both_windows_from_the_latest_reading`;
  - `test_limits.py`: `test_an_agy_quota_with_a_reset_time_waits_until_that_time`,
    `test_a_wait_on_a_spent_account_ends_when_another_account_gets_a_login_of_its_own`.
- **A sequence of several targets.** No contract test walked more than one target, and the fake
  claude could not: every `run` wrote the same `work.txt` and ticked `A.1`, so a second target had
  nothing to commit. The Python fake now gives each other target, on its `plan/phase-<target>`
  branch, a `work-<target>.txt` and its own ledger box (`tests/fakes/_fake.py`
  `tick_target`/`branch_target`, `tests/README.md`); A.1 behaves as before.
  `test_auto.py::test_a_sequence_of_three_targets_merges_each_in_turn` walks three targets under
  both implementations.
- **The two `-Detach` follow tests assumed a slow machine.** The serial contract run (row 4, 1.7)
  failed `test_resilience.py::test_detach_follows_the_run_and_ends_with_the_sequence` with `The
  detached process exited immediately (code 0).` `-Detach` (pwsh `Start-Detached`, Python
  `resilience.start_detached`, the same in both) looks at the runner 3 s after it starts and
  calls one that has already exited a failed start; on an idle machine the fake one-target
  sequence ended inside those 3 s. A real target runs an agent for minutes, so the test, not
  the product, was changed (see "Noticed, not acted on" for the code-0 case). That test and `test_detach_follows_a_stop_to_its_note_and_exits_1` now keep the
  fake's first run talking for 6 s (`PK_STALL=talk`, a status line a second, so no stall), and
  pass under both implementations.
- **The 1.13 stall test did not check that the agent was stopped.**
  `test_resilience.py::test_a_silent_agent_is_stopped_and_its_conversation_resumed` asserted a
  run, a resume and a merge; an agent never stopped gives the same once its 300 s of silence
  end, only later. It now also asserts that the resume started less than 120 s after the run
  (the guard's limit is 15 s), and fails with the stop reverted (row 4, 1.13-stall).
- **One 1.16 test let the reverted fix through under pwsh.** With the agent no longer stopped on
  a mid-run error (row 4, 1.16-orphan), `test_midrun.py::test_an_error_mid_stream_stops_the_agent_and_the_log_says_where_it_was_thrown`
  still passed under pwsh, in 93 s instead of 18: pwsh waited out the fake's 90 s of silent work
  and only then returned, so the agent was dead by the time the test looked. The test now also
  asserts that the fake never wrote `outlasted.txt` (what an agent nobody stopped writes when its
  90 s end), and fails with the fix reverted in both implementations.

## 1. Every gate, from a clean clone of main

`git clone --branch main <this repository> %TEMP%\pk47\clone`, then each command in that clone,
in this order, from 10:00:33 to 10:34:18. HEAD `8998d55`, tree `2db2415d`, working tree clean.

| Gate | Command | Observed | Time |
|---|---|---|---|
| dev tools | `uv sync --extra dev` | exit 0 | 14.3 s |
| plan lint | `pwsh -NoProfile -File legacy/pwsh/bin/phasekit.ps1 lint` | exit 0, `The plan checks out: 44 task(s), 0 warning(s).` | 9.1 s |
| pwsh suite | `pwsh -NoProfile -File legacy/pwsh/tools/run-tests.ps1` | exit 0, `36 of 36 test files passed.` `Wall time: 544.8 s (8 at a time).` | 546.3 s |
| contract coverage | `uv run --extra dev python tools/contract-coverage.py` | exit 0, `all 43 config keys of Get-PhaseKitConfig appear in a contract test.` | 2.2 s |
| contract (pwsh) | `uv run --extra dev python -m pytest -q -n auto tests/contract --impl pwsh` | exit 0, `395 passed, 8 skipped in 820.62s` | 826.9 s |
| contract (python) | `uv run --extra dev python -m pytest -q -n auto tests/contract --impl python` | exit 0, `402 passed, 1 skipped in 609.50s` | 612.6 s |
| ruff, C901 included | `uv run --extra dev ruff check .` | exit 0, `All checks passed!` (`select` has `C901`, `max-complexity = 20`) | 1.3 s |
| mypy --strict | `uv run --extra dev mypy` | exit 0, `Success: no issues found in 23 source files` (`strict = true`, `files = ["src"]`) | 12.6 s |

- `tests/contract/ported.txt` lists all 15 areas of `conftest.AREAS` (config, plan, git, gates,
  lessons, prompt, models, streams, limits, forecast, review, runs, sequence, resilience, draft):
  `AREAS - read_ported()` is empty, so `--impl python` deselects nothing.
- The 8 skips under pwsh are the 7 tests of the Python port's `-DryRun` of a scheduled-task
  registration (`python_only` in `test_resilience.py`: pwsh's scripts have no dry run and
  register for real) and `test_resume_removes_a_git_lock_left_by_the_stopped_run`, which is also
  the one skip under Python. That test can only show a stale lock removed at a moment when no
  `git.exe` runs anywhere on the machine, and skips when there is none in 300 s. On this machine
  there was none: six `git status -z -uall` and `git for-each-ref` processes of an editor had
  hung since 2026-11-23 14:13 to 21:00 (still alive at 12:56, seen with `Get-CimInstance
  Win32_Process`). The skip is the test's documented case for such a machine, not a failure;
  CI's runners have no editor. The coverage run of row 4 (4.6), with `-rs`, names it:
  `SKIPPED [1] tests\contract\test_resilience.py:275: a git process ran on this machine
  throughout, so no lock can be called stale`.
- With the tests this check added, the gates were run once more on the commit's tree, every
  gate of `phasekit.json` with its own command and `PHASEKIT_FULL_GATES=1` (so `gate-select`
  skips nothing), 17:03:01 to 17:31:59:

  | Gate | Observed | Time |
  |---|---|---|
  | plan lint | exit 0, `The plan checks out: 44 task(s), 0 warning(s).` | 4.3 s |
  | pwsh suite | exit 0, `36 of 36 test files passed.` `Wall time: 459.2 s (8 at a time).` | 460.5 s |
  | contract (pwsh) | exit 0, `all 43 config keys of Get-PhaseKitConfig appear in a contract test.`, `404 passed, 8 skipped in 707.05s` | 709.1 s |
  | contract (python) | exit 0, `411 passed, 1 skipped in 559.97s` | 561.6 s |
  | python static | exit 0, `All checks passed!`, `Success: no issues found in 23 source files` | 2.0 s |

  The 9 tests more than row 1 are the ones this check added (eight functions, one of them run
  for two models); the skips are the same as in row 1.
- After the review, the gates were run once more in the same way on the tree of the amended
  commit (`084be9d` plus this document and `PLAN.md`), 2026-11-24 22:40:43 to 2026-11-25
  00:26:00, all exit 0: plan lint `The plan checks out: 44 task(s), 0 warning(s).` (7.5 s); pwsh
  suite `36 of 36 test files passed.` `Wall time: 499.0 s (8 at a time).`; contract (pwsh) `all
  43 config keys ...`, `404 passed, 8 skipped in 1020.50s`; contract (python) `411 passed, 1
  skipped in 557.19s`; python static `All checks passed!`, `Success: no issues found in 23
  source files`. The static gate's 4226.4 s of wall time is the machine asleep, 23:15:36 to
  00:25:42 (System log: `Kernel-Power` 187, a user-mode `SetSuspendState`, then 42).
- The runner's gates then failed on this commit on a laptop on battery (see "Noticed, not acted
  on"), and the gates were run twice more on the same code and tests, with this document and
  `PLAN.md` changed, on 2026-11-25. Neither run was green in every gate:

  | Gate | 08:34:08 to 09:31:57 | 09:34:28 to 11:11:33 |
  |---|---|---|
  | plan lint | exit 0, `The plan checks out: 44 task(s), 0 warning(s).` | exit 0, the same |
  | pwsh suite | exit 1, `35 of 36 test files passed.` `Wall time: 1198.5 s (8 at a time).` | exit 0, `36 of 36 test files passed.` `Wall time: 605.9 s (8 at a time).` |
  | contract (pwsh) | exit 0, `all 43 config keys ...`, `404 passed, 8 skipped in 1523.88s` | exit 0, `all 43 config keys ...`, `404 passed, 8 skipped in 1203.31s` |
  | contract (python) | exit 0, `411 passed, 1 skipped in 720.33s` | exit 1, `1 failed, 410 passed, 1 skipped in 1207.26s` |
  | python static | exit 0, `All checks passed!`, `Success: no issues found in 23 source files` | exit 0, the same |

  The first run was on mains, but the charger dropped out and back five times from 08:40 to
  08:53 (`Kernel-Power` 105), and other programs loaded the machine: at 08:55 the disk was busy
  1556% with a queue of 15, Defender took 165% of a core, and Spotify, Chrome and the search
  indexer were busy. pwsh files took up to 35 times as long as in the run before, and
  `stall.tests.ps1` failed four timing checks (`is left alone`, a talking agent taken for stuck;
  `is caught in a fifth of the time`, under 12 s; and two checks of the resume after a stall); alone at 09:32:20 it
  passed, exit 0 in 118.8 s. In the second run the machine slept from 10:04:43 to 10:49:18
  (`Kernel-Power` 187, then 42 `Application API`; woken by the lid), the moment contract
  (python) started, and woke on battery; `test_a_pwsh_and_a_python_writer_at_once_lose_no_lesson`
  failed on the lessons lock (`legacy/pwsh/lib/PhaseKit.ps1:705`). Alone at 11:14 and 11:16, still on
  battery with the machine loaded, both writer tests passed under each implementation
  (`2 passed, 30 deselected` each). Neither test is one this check changed, and neither file
  is changed on this branch.
- After the runner's second failure (fix round 2, "Noticed, not acted on"), the gates were run
  once more in the same way, with this document and `PLAN.md` changed again, 2026-11-25
  12:29:20 to 13:01:32, on mains with the battery at 34% to 61% (above the 30% of energy
  saver; the charger dropped out for a few seconds at 12:30:21 and 13:00:30), all exit 0: plan
  lint `The plan checks out: 44 task(s), 0 warning(s).` (3.0 s); pwsh suite `36 of 36 test files
  passed.` `Wall time: 446.8 s (8 at a time).`; contract (pwsh) `all 43 config keys ...`,
  `404 passed, 8 skipped in 871.22s`; contract (python) `411 passed, 1 skipped in 599.69s`;
  python static `All checks passed!`, `Success: no issues found in 23 source files`.

## 2. The package as a user gets it

| Step | Command | Observed | When |
|---|---|---|---|
| build | `uv build --wheel --out-dir dist` (in the clean clone) | `Successfully built ...\phasekit-2.0.0-py3-none-any.whl`, 241,517 bytes, 36 files | 11:14 |
| metadata | read `METADATA` from the wheel | `Name: phasekit`, `Version: 2.0.0`, `Requires-Python: >=3.10`; every `Requires-Dist` is `extra == 'dev'` | 11:14 |
| fresh venv | `python -m venv wheel-venv` (Python 3.14.0), `wheel-venv\Scripts\python -m pip install dist\phasekit-2.0.0-py3-none-any.whl` | `pip list`: `phasekit 2.0.0`, `pip 25.2`, nothing else | 11:15 |
| version | `phasekit version` | exit 0, `phasekit 2.0.0 (python 3.14.0, Windows-11-10.0.26300-SP0)` | 11:16:47 |
| init | `phasekit init` (an empty git repository) | exit 0, `write phasekit.json`, `PLAN.md`, `PROMPTS.md`, `AGENT-RULES.md`, `append .gitignore (.phasekit/)`, and the five next steps | 11:16:49 |
| lint, untouched starter | `phasekit lint` | exit 1, `3 error(s), 1 warning(s)`: the template's two tasks without "Done when", its placeholder gate, no `autoSequence`. This is the verdict the starter is meant to give (`tools/wheel-smoke.py`, `test_smoke.py`) | 11:16:51 |
| lint, a real plan | the starter filled in with one task `1.1`, a gate `git ls-files --error-unmatch README.md`, `"autoSequence": ["1.1"]`, committed; `phasekit lint` | exit 0, `The plan checks out: 1 task(s), 0 warning(s).` | 12:13:42 |
| doctor | `phasekit doctor` | exit 0, `Ready: 0 warning(s).` | 12:13:43 |
| dry run | `phasekit run 1.1 -DryRun` | exit 0: `Using the generic '## task' block for 1.1.`, the whole prompt (task 1.1 quoted from PLAN.md, the paths, LESSONS, CHECK FIRST, the full gates once), and the command `claude -p ... --model sonnet --effort medium --output-format stream-json --verbose --autocompact 400000 --settings {"hooks":...}`. The fakes recorded no call: nothing ran | 12:13:45 |

Every command ran as `wheel-venv\Scripts\phasekit.exe` from the project folder, with
`PHASEKIT_HOME` and `PHASEKIT_CLAUDE_HOME` in the scratch folder and the fakes first on `PATH`
(`claude` and `agy` resolved to `tests\fakes\claude.CMD` and `agy.CMD`). The dry run's context
hook names the installed package, not a checkout:
`"C:/.../wheel-venv/Scripts/python.exe" -m phasekit context-notice "1.1" compact -Config ".../phasekit.json"`.

## 3. A whole sequence with the Python implementation

A throwaway repository with three tasks, `A.1` to `A.3`, run by the wheel's
`python -m phasekit auto`, 12:24:21 to 12:25:32, exit 0.

- **phasekit.json:** `model` sonnet/medium, `review: true`, `reviewModel: "agy:gemini-fake"`,
  `fixRounds: ["same"]`, one gate `good` (green while `good.txt` exists), `autoSequence: ["A.1",
  "A.2", "A.3"]`, `notify`, `lessons` and `handoff` off. Two accounts, `main` (`.claude`) and
  `b` (`.claude-b`), under `PHASEKIT_CLAUDE_HOME`.
- **The fakes:** `PK_CLAUDE_LIMIT_ACCOUNTS=.claude` (main's allowance is spent),
  `PK_AGY_DENY=1` (the first review is refused a command), `PK_REVIEWS=PASS,FAIL` (then PASS),
  `PK_FIX_AT=2` (the second resume, A.2's fix round, mends the work).
- **The wait.** A.1 met the limit on main, and the runner waited until the announced reset:
  `Usage limit reached. Waiting 518 min (until the announced reset), resuming at ~21:02`.
  Two seconds later the script ran `python -m phasekit account b` (exit 0, `Runs now use
  account b`), and the wait ended at the runner's next look, 60 s later:
  `account switched to b - the wait on main ends`. The sequence then finished in 9 s more.
  *Deviation:* the plan says "a usage-limit wait shortened by env var". There is no such
  variable, in either implementation: the wait is until the announced reset or
  `usageLimit.waitMinutes`, and it ends early when an account becomes usable
  (`test_limits.py`'s docstring, `docs/port-notes.md` 2.5). It was ended the way a person ends
  it, and the way the contract does.

The journal (`.phasekit/logs/auto-progress.log`), whole:

```
12:24:22  sequence started
12:24:22  walking 3 target(s): A.1, A.2, A.3
12:24:22  A.1 starting
12:24:22  A.1 : running the agent on sonnet/medium (default)
12:24:23  A.1 : Usage limit reached. Waiting 518 min (until the announced reset), resuming at ~21:02 (attempt 1 of 6). Or carry on now under another account:  phasekit account next
12:25:23    account switched to b - the wait on main ends
12:25:24  A.1 : the agent ended with exit 0
12:25:24  A.1 : verify passed
12:25:24  A.1 : independent review
12:25:24  A.1 : the review was refused a command - resumed once
12:25:25  A.1 : review PASS
12:25:25  A.1 : merging - the gates run first
12:25:25  gates: 1 to run
12:25:25    PASS  good
12:25:25  A.1 : merged
12:25:26  A.2 starting
12:25:26  A.2 : running the agent on sonnet/medium (default)
12:25:27  A.2 : the agent ended with exit 0
12:25:27  A.2 : verify passed
12:25:27  A.2 : independent review
12:25:27  A.2 : review FAIL
12:25:27  A.2 : rejected by the review - fix round 1 of 1 (same model)
12:25:29  A.2 : independent review
12:25:29  A.2 : review PASS
12:25:29  A.2 : merging - the gates run first
12:25:29  gates: 1 to run
12:25:30    PASS  good
12:25:30  A.2 : merged
12:25:30  A.3 starting
12:25:30  A.3 : running the agent on sonnet/medium (default)
12:25:31  A.3 : the agent ended with exit 0
12:25:31  A.3 : verify passed
12:25:31  A.3 : independent review
12:25:32  A.3 : review PASS
12:25:32  A.3 : merging - the gates run first
12:25:32  gates: 1 to run
12:25:32    PASS  good
12:25:32  A.3 : merged
12:25:32  sequence complete - every target ran, verified and merged
```

`git log main --graph --format="%h %s"` and `git branch --merged main`:

```
*   4deac3f Merge branch 'plan/phase-A.3'
|\
| * 88c4287 feat: A.3
|/
*   fad08e8 Merge branch 'plan/phase-A.2'
|\
| * 3c04c2b fix: A.1
| * 80d85a8 feat: A.2
|/
*   fe3adf4 Merge branch 'plan/phase-A.1'
|\
| * 5dda46c feat: A.1
|/
* 317c0d3 plan: three targets

* main
  plan/phase-A.1
  plan/phase-A.2
  plan/phase-A.3
```

(`fix: A.1` is the fake's fixed message for a fix round; it is A.2's.) The ledger on main:

```
- [x] A.1 add a setting
- [x] A.2 read it back
- [x] A.3 show it
```

The fakes' calls, in order: `run sonnet medium` (main, the limit), `resume sonnet medium` (b, the
same conversation), `agy-review gemini-fake plan` twice (refused, then resumed), `run`, `agy-review`
(FAIL), `resume` (the fix round), `agy-review` (PASS), `run`, `agy-review`. Accounts:
`.claude`, then `.claude-b` four times. `auto-finished.txt`: `Every target ran, verified and
merged.`; no `auto-stopped.txt`.

Run again at 17:40:20 to 17:41:39 (same script, same installed wheel) with the fakes of this
commit's tree, a fresh clone of `084be9d` (`%TEMP%\pk47\clone47`), after the review of this
document asked for the whole list to be re-run: exit 0 in 79 s; `calls.txt` and the journal
are identical to the run above but for the announced wait (`Waiting 202 min`, the fake's reset
being a fixed 21:02); `plan/phase-A.1`, `A.2` and `A.3` merged; every ledger box ticked.

The same sequence without the limit wait is now a contract test that runs against both
implementations: `test_auto.py::test_a_sequence_of_three_targets_merges_each_in_turn`.

## 4. Every weakness, one row each, in both implementations

Each fix was reverted in a scratch clone of main (one clone per implementation, with the tests
of this check copied in): one or two replacements in the file named, then the tests named, run
alone (`uv run --extra dev python -m pytest -q -p no:xdist -p no:cacheprovider <test> --impl
<pwsh|python>`, or `pwsh -NoProfile -File <file>` for a pwsh-suite file), then
`git checkout -- <file>` and `git status` clean for it. Each test passes on the unchanged tree
(row 1, and the final gates). A row is green when every named test **failed** with the fix
reverted, on the assertion that checks the fix (not an import or syntax error, which the logs
were searched for): the last two columns give the exit code and where the test failed. Runs
from 11:20 to 13:37 on 2026-11-24. Where a test was changed by this check (see "What this
check had to add"), the row gives the run with the changed test. The review of this document
found that 1.11-catch had not run `test_a_lone_reviewer_that_fails_to_start_is_inconclusive_with_the_error`,
one of the tests this check added; the revert was run again with both tests, 17:37:19 to
17:39:18, and the row gives that run.

The 1.14 tests that wait (`journal`, `switch`) end in the contract's bounded runner when the
wait goes on, which prints `timed out after`; the failing assertion is the test's own
(`the runner never ended: the wait went on after main got a login of its own` for `switch`).
With the stall guard's stop reverted (1.13-stall), `legacy/pwsh/tests/stall.tests.ps1` hung in its case "a
silent agent in a detached sequence", whose agent nobody stops any more, and was ended at 13:37
by the 30-minute limit set on that background run; its three FAIL lines came before, and the clone was
restored by hand (`git checkout -- legacy/pwsh/lib/PhaseKit.ps1`, no process of it left).

| Row | Fix reverted | Test | python, reverted | pwsh, reverted |
|---|---|---|---|---|
| **1.8-rule** (agy read-only rule) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:2275` `` [^;&\|<>$()`{}\r\n]*)?' `` -> `.*)?'`<br>python `src/phasekit/models.py:123` `` [^;&\|<>$()`{}\r\n]*)?") `` -> `.*)?")` | `test_review.py::test_the_agy_reviewers_rule_allows_the_measured_read_only_chains_and_nothing_else` | exit 1, AssertionError at `test_review.py:227` | exit 1, AssertionError at `test_review.py:227` |
|  |  | `antigravity-readonly.tests.ps1` (pwsh suite) | - | exit 1, 5 FAIL, first `refused : git log --oneline -1; Get-Date -Format yyyy -> True (expected False)` |
| **1.8-resume** (refused agy reviewer resumed once) | pwsh `legacy/pwsh/bin/phasekit.ps1:769` `(-not $denial.denied)` -> `($true)`<br>python `src/phasekit/review.py:478` `not denial.denied:` -> `True:` | `test_review.py::test_an_agy_reviewer_refused_a_command_is_resumed_once` | exit 1, AssertionError at `test_review.py:234` | exit 1, AssertionError at `test_review.py:234` |
|  |  | `test_review.py::test_auto_agy_reviewer_refused_once_is_resumed_and_its_verdict_counts` | exit 1, AssertionError at `test_review.py:382` | exit 1, AssertionError at `test_review.py:382` |
| **1.9-model** (doctor: missing agy model) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:7355` `(-not $known.ContainsKey($slug.ToLowerInvariant()))` -> `($false)`<br>python `src/phasekit/cli.py:364` `slug.lower() not in known:` -> `False:` | `test_doctor.py::test_doctor_checks_agy_models_against_agy_models` | exit 1, AssertionError at `test_doctor.py:116` | exit 1, AssertionError at `test_doctor.py:116` |
|  |  | `doctor.tests.ps1` (pwsh suite) | - | exit 1, 6 FAIL, first `a missing agy model: exit 1 -> 0 (expected 1)` |
| **1.9-login** (doctor: logged-out account) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:7287` `(-not (Test-ClaudeLogin -ConfigDir $dir))` -> `($false)`<br>python `src/phasekit/cli.py:287` `not accounts_module.claude_logged_in(a.dir if a.chosen el...` -> `False:` | `test_doctor.py::test_doctor_reports_a_logged_out_account` | exit 1, AssertionError at `test_doctor.py:75` | exit 1, AssertionError at `test_doctor.py:75` |
|  |  | `doctor.tests.ps1` (pwsh suite) | - | exit 1, 1 FAIL, first `the one account logged out: exit 1 -> 0\|False (expected 1\|True)` |
| **1.9-preflight** (auto refuses on a doctor error) | pwsh `legacy/pwsh/bin/phasekit.ps1:1108` `($cfg.preflight -and -not $DryRun -and $toRun)` -> `($false)`<br>python `src/phasekit/auto.py:961` `not ps_truthy(cfg.preflight) or self.opts.dry_run or not ...` -> `True:` | `test_auto.py::test_a_doctor_error_keeps_the_sequence_from_starting` | exit 1, AssertionError at `test_auto.py:149` | exit 1, AssertionError at `test_auto.py:149` |
|  |  | `doctor.tests.ps1` (pwsh suite) | - | exit 1, 4 FAIL, first `an error: auto refuses to start -> 0\|True (expected 1\|False)` |
| **1.10-dup** (duplicate heading) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:7080` `($at.Count -lt 2)` -> `($true)`<br>python `src/phasekit/plan.py:428` `len(at) >= 2:` -> `False:` | `test_lint.py::test_the_same_heading_twice_names_both_lines` | exit 1, AssertionError at `test_lint.py:116` | exit 1, AssertionError at `test_lint.py:116` |
|  |  | `lint.tests.ps1` (pwsh suite) | - | exit 1, 2 FAIL, first `a duplicate ### heading is an error -> 0 (expected 1)` |
| **1.10-refs** (missing references warn) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:7027` `(-not $missing.ContainsKey($r.name))` -> `($true)`<br>python `src/phasekit/plan.py:404` `name not in missing:` -> `True:` | `test_lint.py::test_references_the_code_lacks_are_warnings_on_their_line` | exit 1, AssertionError at `test_lint.py:305` | exit 1, AssertionError at `test_lint.py:305` |
|  |  | `lint.tests.ps1` (pwsh suite) | - | exit 1, 6 FAIL, first `a name the code lacks warns -> False (expected True)` |
| **1.11-long** (long prompt through a file) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:2639` `8000` -> `10000000`<br>python `src/phasekit/limits.py:436` `8000` -> `10000000` | `test_prompt.py::test_a_prompt_longer_than_the_command_line_reaches_the_agent_whole` | exit 1, AssertionError at `test_prompt.py:287` | exit 1, AssertionError at `test_prompt.py:287` |
| **1.11-catch** (failed reviewer does not erase another's verdict) | pwsh `legacy/pwsh/bin/phasekit.ps1:868` `$failure = $_.Exception.Message` -> `throw`; `legacy/pwsh/bin/phasekit.ps1:716` `throw` inserted<br>python `src/phasekit/review.py:569` `failure = str(exc)` -> `raise`; `src/phasekit/review.py:603` `raise` inserted | `test_review.py::test_a_reviewer_that_fails_to_start_does_not_erase_another_reviewers_verdict` | exit 1, AssertionError at `test_review.py:275` | exit 1, AssertionError at `test_review.py:275` |
|  |  | `test_review.py::test_a_lone_reviewer_that_fails_to_start_is_inconclusive_with_the_error` | exit 1, AssertionError at `test_review.py:296` | exit 1, AssertionError at `test_review.py:296` |
| **1.12-windows** (both allowance windows) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:5907` `($unified -is [pscustomobject])` -> `($false)`<br>python `src/phasekit/usage.py:742` `isinstance(unified, dict):` -> `False:` | `test_rendering.py::test_dashboard_shows_both_windows_from_the_latest_reading` | exit 1, AssertionError at `test_rendering.py:306` | exit 1, AssertionError at `test_rendering.py:306` |
|  |  | `usage.tests.ps1` (pwsh suite) | - | exit 1, 5 FAIL, first `a recorded line names both windows -> five_hour= (expected five_hour=0.88 sev...` |
|  |  | `forecast.tests.ps1` (pwsh suite) | - | exit 1, 4 FAIL, first `a unified event gives one reading per window -> 1 (expected 2)` |
| **1.13-detach** (guard spares the runner's console) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:2932` `($hosts -contains $name)` -> `($false)`; `legacy/pwsh/lib/PhaseKit.ps1:2933` `($null -eq $p.StartTime -or [datetime] $p.StartTime -lt $...` -> `($false)`<br>python `src/phasekit/agent.py:256` `name in _CONSOLE_HOSTS:` -> `False:`; `src/phasekit/agent.py:258` `p.start is None or p.start < since:` -> `False:` | `test_resilience.py::test_a_detached_runner_survives_the_guard_and_carries_on` | exit 1, AssertionError at `test_resilience.py:587` | exit 1, AssertionError at `test_resilience.py:587` |
|  |  | `stall.tests.ps1` (pwsh suite) | - | exit 1, 8 FAIL, first `only the child started at or after the launch -> 101,102,103,104 (expected 104)` |
| **1.13-stall** (silent agent stopped by the stall guard) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:2897` `foreach ($id in $agent) { Stop-ProcessTree -Id $id }` removed<br>python `src/phasekit/agent.py:357` `for pid in agent: / stop_process_tree(pid)` removed | `test_resilience.py::test_a_silent_agent_is_stopped_and_its_conversation_resumed` | exit 1, AssertionError at `test_resilience.py:545` | exit 1, AssertionError at `test_resilience.py:545` |
|  |  | `stall.tests.ps1` (pwsh suite) | - | stopped at 30 min, 3 FAIL before, first `is stopped, not waited for -> False (expected True)` |
| **1.14-login** (lost agy login skipped) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:1677` `'Authentication required\|authentication failed or timed o...` -> `'x-never-matches-x'`<br>python `src/phasekit/limits.py:42` `(r"Authentication required\|authentication failed or timed...` -> `(r"x-never-matches-x")` | `test_limits.py::test_a_lost_agy_login_skips_agy_and_the_run_goes_on` | exit 1, AssertionError at `test_limits.py:262` | exit 1, AssertionError at `test_limits.py:262` |
| **1.14-reset** (agy reset time sets the wait) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:1927` `[regex]::Matches($LogTail, '(?i)resets\s+in\s+((?:\d+[dhm...` -> `@()`<br>python `src/phasekit/limits.py:176` `durations = list(re.finditer(r"(?i)resets\s+in\s+((?:\d+[...` -> `durations: list[re.Match[str]] = []` | `test_limits.py::test_an_agy_quota_with_a_reset_time_waits_until_that_time` | exit 1, AssertionError at `test_limits.py:301` | exit 1, AssertionError at `test_limits.py:301` |
| **1.14-journal** (a wait is never silent) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:3429` the `Write-AutoProgress` line removed<br>python `src/phasekit/limits.py:823` `self._note_and_journal(note)` -> `_note(self.log_path, note)` | `test_limits.py::test_a_usage_limit_is_waited_out_until_another_account_is_chosen` | exit 1, AssertionError at `test_limits.py:168` | exit 1, AssertionError at `test_limits.py:168` |
| **1.14-switch** (wait ends when another account is usable) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:1646` `($SwitchAccounts)` -> `($false)`<br>python `src/phasekit/limits.py:250` `switch_accounts:` -> `False:` | `test_limits.py::test_a_wait_on_a_spent_account_ends_when_another_account_gets_a_login_of_its_own` | exit 1, AssertionError at `test_limits.py:332` | exit 1, AssertionError at `test_limits.py:332` |
| **1.15-loop** (two compactions with no change) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:3660` `($null -ne $Guard.lastCompactPrint -and $print -eq $Guard...` -> `($false)`<br>python `src/phasekit/loopguard.py:241` `guard.last_compact_print is not None and fingerprint == g...` -> `False:` | `test_loopguard.py::test_two_compactions_with_no_change_resume_with_a_nudge_and_a_higher_ceiling` | exit 1, AssertionError at `test_loopguard.py:153` | exit 1, AssertionError at `test_loopguard.py:153` |
| **1.15-fresh** (third pair: fresh conversation) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:3183` `$loop.pairs -ge 3` -> `$false`<br>python `src/phasekit/limits.py:610` `loop.pairs >= 3` -> `False` | `test_loopguard.py::test_a_third_pair_starts_a_fresh_conversation_handed_the_notes` | exit 1, AssertionError at `test_loopguard.py:179` | exit 1, AssertionError at `test_loopguard.py:179` |
| **1.15-hook** (notes shown after every compaction) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:3593` `@('compact', 'resume'))` -> `@('resume'))`<br>python `src/phasekit/loopguard.py:162` `("compact", "resume"):` -> `("resume",):` | `test_loopguard.py::test_a_run_gets_a_hook_that_prints_the_notice_after_a_compaction_and_a_resume` | exit 1, AssertionError at `test_loopguard.py:100` | exit 1, AssertionError at `test_loopguard.py:100` |
| **1.16-resume** (mid-run error resumes the conversation) | pwsh `legacy/pwsh/bin/phasekit.ps1:1206` `$launched -and $native` -> `$false`<br>python `src/phasekit/auto.py:605` `launched and native` -> `False` | `test_midrun.py::test_an_error_mid_stream_is_resumed_in_the_same_conversation_and_the_target_merges` | exit 1, AssertionError at `test_midrun.py:138` | exit 1, AssertionError at `test_midrun.py:138` |
| **1.16-orphan** (no orphan agent) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:2821` the `Select-AgentProcess` / `Stop-ProcessTree` line removed<br>python `src/phasekit/agent.py:441` the `if proc.poll() is None: stop_process_tree(proc.pid)` block removed | `test_midrun.py::test_an_error_mid_stream_stops_the_agent_and_the_log_says_where_it_was_thrown` | exit 1, AssertionError at `test_midrun.py:102` | exit 1, AssertionError at `test_midrun.py:104` |
|  |  | `test_midrun.py::test_a_third_error_mid_stream_is_the_stop_with_the_whole_error` | exit 1, AssertionError at `test_midrun.py:183` | exit 1, AssertionError at `test_midrun.py:186` |
| **1.16-third** (only a third error stops) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:3011` `@(30, 120)` -> `@(30)`<br>python `src/phasekit/auto.py:299` `(30, 120)` -> `(30,)` | `test_midrun.py::test_a_third_error_mid_stream_is_the_stop_with_the_whole_error` | exit 1, AssertionError at `test_midrun.py:166` | exit 1, AssertionError at `test_midrun.py:166` |
| **1.16-trace** (stack trace in the log) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:3046` `Write-RunErrorLog` emptied: `function Write-RunErrorLog { }`<br>python `src/phasekit/agent.py:63` `write_run_error_log` returns at once | `test_midrun.py::test_an_error_mid_stream_stops_the_agent_and_the_log_says_where_it_was_thrown` | exit 1, AssertionError at `test_midrun.py:86` | exit 1, AssertionError at `test_midrun.py:86` |
| **1.17-paths** (gate skipped outside its paths) | pwsh `legacy/pwsh/lib/PhaseKit.ps1:4247` `($null -ne $changes -and -not (Test-GatePathsChanged -Pat...` -> `($false)`<br>python `src/phasekit/gates.py:439` `changes is not None and not gate_paths_changed(paths, cha...` -> `False:` | `test_gates.py::test_a_merge_skips_a_gate_the_agent_did_not_reach_and_runs_one_it_did` | exit 1, AssertionError at `test_gates.py:276` | exit 1, AssertionError at `test_gates.py:276` |
|  |  | `gate-paths.tests.ps1` (pwsh suite) | - | exit 1, 6 FAIL, first `a branch that changed nothing skips the gate -> docs,always (expected always)` |
| **1.17-prompt** (shipped prompt: full gates once) | pwsh `templates/PROMPTS.md:66` `exactly ONCE` removed<br>python `templates/PROMPTS.md:66` `exactly ONCE` removed | `test_init.py::test_init_prompts_ask_for_the_full_gates_once_and_not_at_the_start` | exit 1, AssertionError at `test_init.py:110` | exit 1, AssertionError at `test_init.py:110` |

### 1.7: the test suites run in parallel

On this commit's tests and fakes, each run with nothing else running on the machine. Parallel:
the final gates of row 1 (17:03, on the tree committed as `084be9d`), as the gates run the
suites. Serial: re-run after the review, in a fresh clone of `084be9d` (`%TEMP%\pk47\clone47`).
The commit was then amended with documentation only (`git diff 084be9d HEAD -- tests src bin
lib tools templates` is empty).

| Suite | How | Observed | When |
|---|---|---|---|
| pwsh suite, parallel | final gates: `pwsh -NoProfile -File legacy/pwsh/tools/gate-select.ps1 -Gate pwsh-suite` (runs `legacy/pwsh/tools/run-tests.ps1`) | `36 of 36 test files passed.` `Wall time: 459.2 s (8 at a time).` | 17:03:06 to 17:10:46 |
| pwsh suite, serial | each file alone: `pwsh -NoProfile -File tests/<file>` | 36 of 36 files exit 0; sum 3237.3 s; longest `loopguard.tests.ps1` 433.4 s | 19:33:54 to 20:27:52 |
| contract `--impl python`, parallel | final gates: `uv run --extra dev python -m pytest -q -n auto tests/contract --impl python` | `411 passed, 1 skipped in 559.97s` | 17:22:35 to 17:31:57 |
| contract `--impl python`, serial | each test file alone, `-n 0` | 22 of 22 files exit 0: 411 passed, 1 skipped, 0 failed; sum 3056.3 s | 20:27:52 to 22:38:56 |

Parallel is 7.0 times faster for the pwsh suite (3237.3 / 459.2) and 5.5 times for the contract (3056.3 / 559.97).

- The serial runs go one file at a time, sorted by name, each started when the one before
  ended (`%TEMP%\pk47\scripts\serial-resumable.ps1`): for the pwsh suite the command
  `legacy/pwsh/tools/run-tests.ps1 -Serial` runs for each file (`pwsh -NoProfile -File tests/<file>`, with
  `PHASEKIT_NO_LEGACY_NOTE=1`), for the contract
  `uv run --extra dev python -m pytest -q -n 0 -p no:cacheprovider tests/contract/<file> --impl python`.
  Each file's time is recorded when it ends, so the run can go on after an interruption: two
  whole-suite serial runs of the pwsh suite (started 17:43 and 18:17) were stopped with the
  agent's session at 17:53 and 19:00, before they finished, and are not used. The serial time
  is the sum of the files' times; for the contract it also counts 22 starts of `uv` and pytest
  that one run of the whole suite pays once: 42.3 s, as the files' own pytest times sum to
  3014.0 s.
- The machine slept from 20:50:29 to 21:17:02 (System log: `Kernel-Power` 187, a user-mode
  process called `SetSuspendState`, then 42; awake at 21:17:02), inside the contract's
  `test_limits.py` (20:45:44 to 21:17:38). On waking, the contract runner's 600 s bound fired
  on the test then running, `test_a_limit_in_a_fix_round_hands_over_what_the_reviewer_said`,
  whose sequence had just ended (`Sequence complete. Every target ran, verified and merged.`):
  `1 failed, 15 passed in 1915.87s`. That file was run again alone, awake, at 22:17:33:
  `16 passed in 240.94s`, and the table counts that run only (no record it keeps spans the
  sleep). Nothing in phasekit calls `SetSuspendState`; the same request put this machine to
  sleep during 1.14 (PLAN.md, 1.14). The background run itself was stopped at 21:33 by its own
  2-hour limit, which the sleep counted in, and resumed at 22:17 with the four files left.
- The machine is a laptop. By the System log (`Kernel-Power` 105, `AcOnline`) it ran on battery
  from 14:34:03 to 19:03:53 and from 19:45:55 to 21:20:19, on mains otherwise (with blips of a
  few seconds): the parallel runs (17:03 to 17:31) on battery; the serial pwsh suite on mains
  for its first 12 minutes, then on battery; the serial contract on battery to 21:20 and on
  mains from 22:17 (the re-run of `test_limits.py` and the last four files). The serial contract
  took longer than the first, loaded run of 12:13 (1846.30 s for 403 tests, against 3014.0 s of
  pytest time for 412): the nine tests this check added account for part of that, and nothing
  measured here for the rest. The ratios are therefore approximate; their direction is not in
  doubt.
- The first serial runs, 12:13 to 13:00 on `8998d55`, are replaced by these. They shared the
  machine with each other and with the revert runs of row 4 (pwsh suite `Wall time: 2820.8 s
  (serially)`; contract `1 failed, 401 passed, 1 skipped in 1846.30s`), and the contract's
  failure was `test_detach_follows_the_run_and_ends_with_the_sequence` (`The detached process
  exited immediately (code 0).`), the test fixed in "What this check had to add".
- The contract with `--impl pwsh` was timed in parallel only (`404 passed, 8 skipped in
  707.05s` in the final gates).

### 4.6: the Python code is the cleaned-up one

On the working tree of this commit (`src/phasekit` identical to main's: `git diff --stat main --
src/` is empty), 13:00 to 13:10. Coverage as 4.6 measured it (`docs/port-notes.md`, 4.6): a
scratch rc file with `source = phasekit`, `parallel = true`, `patch = subprocess`,
`sigterm = true` and an absolute `data_file`, coverage.py 7.17.5.

| Check | Command | Observed | 4.6 reported |
|---|---|---|---|
| lines | `cat src/phasekit/*.py \| wc -l` | 14050 in 23 modules | 14,050 |
| complexity | `uv run --extra dev ruff check .` (C901 in `select`, `max-complexity = 20`) | `All checks passed!` (row 1 and the final gates) | C901 at 20 |
| unused code | `uv run --extra dev vulture src/phasekit --min-confidence 100` | nothing, exit 0 | nothing |
| contract under coverage | `uv run --extra dev coverage run --rcfile=<rc> -m pytest -q -n auto -p no:cacheprovider tests/contract --impl python -rs` | exit 0, `411 passed, 1 skipped in 478.37s` | |
| coverage | `coverage combine --rcfile=<rc>`, `coverage report --rcfile=<rc> --precision=2` | `Combined 382 files, skipped 493`; `TOTAL 8776 1466 83.30%`: 7,310 of 8,776 statements reached | 7,261 of 8,777 (82.73%) |

The one statement fewer is `COMMANDS`, which 4.6 removed after its measurement. The 49 more
statements reached come mostly from the contract tests this check added (`limits.py` went from
69% to 74%). Least reached, as in 4.6: `resilience.py` 61% (the Task Scheduler and registry
paths) and `limits.py` 74%. "Skipped 493" is `combine` reading duplicate data files once
(`coverage/data.py`: "Skipping duplicate data"), as every Python process, the fakes included,
writes one.

## 5. Invariants (PLAN.md §2)

| # | Invariant | Held by | Observed |
|---|---|---|---|
| 1 | Other projects keep running on a stable phasekit | The guard: `phasekit auto`, the runs and `merge` refuse to run on the installation they were loaded from (pwsh `Assert-NotInstallation`, Python `run.refuse_installation`). pwsh: `legacy/pwsh/tests/installation.tests.ps1`. Python: no contract test reaches it (`docs/port-notes.md` 3.13), so it was checked by hand | `installation.tests.ps1` green in row 1. By hand, at 12:27, in a fresh clone of main with its own `.venv`: `python -m phasekit auto` and `python -m phasekit merge 4.7` both exit 1, `phasekit auto refused: ...\pk47\guard is the phasekit installation this command was loaded from.`; HEAD unchanged, still on `main`, no `.phasekit` folder, no fake call |
| 2 | The behaviour contract is the definition of "same behaviour" | `tests/contract` against both implementations, every area ported | Row 1: 395 passed / 8 skipped (pwsh), 402 passed / 1 skipped (python). The three operating systems are CI's (`.github/workflows/tests.yml`, matrix ubuntu, windows, macos), checked when main is pushed (D7): the first push was red on Linux and macOS, and what that found and changed is in "After the push" at the end |
| 3 | Zero runtime dependencies | `pyproject.toml` `dependencies = []` | Row 2: the wheel's every `Requires-Dist` is `extra == 'dev'`, and the fresh venv holds `phasekit` and `pip` only. By hand: every module `src/phasekit/*.py` imports is in `sys.stdlib_module_names` or is `phasekit` (an `ast` walk of the 23 modules: none outside) |
| 4 | The on-disk formats do not change | `tests/contract/test_handover.py`: 4 tests (a target cut off mid-run, a limit wait, a pause, a question), each started by one implementation and finished by the other, in both directions (`--impl pwsh` and `--impl python`) | Green in both contract runs of row 1 |
| 5 | Tests never spend real quota | `tests/contract/conftest.py` `guard_fakes`: before every call, fails the test unless `claude` and `agy` resolve (PATH lookup and `shutil.which`) to `tests/fakes`; the pwsh suite puts its fakes first on PATH (`legacy/pwsh/tests/use-fakes.ps1`) | Every contract call of row 1 passed the guard. The scripts of rows 2 and 3 checked the same before they ran |
| 6 | No paid credits by default | `test_models.py::test_a_target_on_agy_runs_with_write_access_and_no_paid_credits`, `test_agy_credits_are_used_only_when_the_config_says_so`; `test_doctor.py::test_doctor_live_runs_the_agy_reviewer_read_only_and_without_credits`, `test_doctor_live_uses_agy_credits_only_when_the_config_says_so` | Green under both implementations in row 1 |
| 7 | The reviewer stays read-only, and so does the arbiter | `test_models.py::test_an_agy_reviewer_runs_in_plan_mode_with_the_read_only_rule`; `test_review.py::test_a_review_changes_nothing`, `test_a_reviewer_that_changes_the_repository_is_tampered`, `test_a_tampering_reviewer_ends_the_review`, `test_an_agy_reviewer_runs_read_only`, `test_auto_stops_on_a_tampered_review`, and the rule's commands (row 4, 1.8); `test_arbiter.py::test_a_tampering_arbiter_is_not_listened_to` | Green under both implementations in row 1 and in the final gates |
| 8 | Everything phasekit writes or ships is in English | No test: the rule is AGENT-RULES' and the reviewer's. `legacy/pwsh/tests/lint.tests.ps1` checks that `draft` writes in English | By hand: a scan of the 39 shipped files (`src/phasekit/*.py`, `templates/`, `legacy/pwsh/bin/phasekit.ps1`, `legacy/pwsh/lib/PhaseKit.ps1`, `README.md`, `CHANGELOG.md`, `docs/*.md`) for accented letters finds one line, `docs/port-notes.md:792`, where an e with an acute accent (U+00E9) is test data. The texts read in rows 2 and 3 are English |
| 9 | The pwsh version keeps working until the owner retires it | The pwsh suite and the contract with `--impl pwsh` | Row 1: 36 of 36 files, 395 passed / 8 skipped |

## Noticed, not acted on

- **The suites need a machine that is not throttled.** The runner's gates on this branch before
  its merge (2026-11-25 00:43:51 to 01:45:43) ran on battery (since 00:25:41, System log
  `Kernel-Power` 105 `AcOnline=false`; `powercfg /batteryreport`: 88% at 00:35:03, 28% at
  01:36:22, 20% at 01:46, so under the 30% at which this machine turns energy saver on,
  `powercfg /qh SCHEME_CURRENT SUB_ENERGYSAVER`: `ESBATTTHRESHOLD` on battery `0x1e`, from about
  01:30; Modern Standby from 01:36:20), took 14, 33 and 15 minutes for the pwsh suite and the
  two contract runs (8, 12 to 17 and 9 on mains), and failed: the pwsh suite in
  `pause.tests.ps1`; contract (pwsh) in
  `test_lessons.py::test_writers_at_once_lose_no_lesson` (`the lessons file is locked by another
  process`: the lock's 10 s deadline, `legacy/pwsh/lib/PhaseKit.ps1:701`), in
  `test_resilience.py::test_detach_follows_a_stop_to_its_note_and_exits_1` (`No log appeared in
  60s — the run never started.`) and with a `JSONDecodeError` in a test the runner's report cut
  off; contract (python) in `test_lessons.py::test_a_pwsh_and_a_python_writer_at_once_lose_no_lesson`
  (the same lock). Each of the named ones passed alone at 01:47 to 01:53, still on battery (the
  `JSONDecodeError` did not come back in any run after). Under the
  gates' kind of load on battery saver (01:54 to 02:20, when the machine slept with its battery
  empty until 08:27) more failed, in the same ways: the lessons lock (two tests under each
  implementation), the `-Detach` follower's 60 s (the two `-Detach` follow tests), `waited 120 s
  for the orphan to start` (`test_pause_stops_a_live_runner_and_its_orphans_and_resume_carries_on`),
  `waited 300 s for the detached runner to end` (`test_a_runner_that_lost_its_console_stops_and_keeps_its_mark`),
  the idle-agent test's 40 s bound (51 s), and `models-agy-login.tests.ps1`. This check changed
  none of the code or tests involved except the two `-Detach` follow tests, and their failure is
  not that change: the follower waits for the first `*.log` in the log folder
  (`Get-NewestLog`, `legacy/pwsh/bin/phasekit.ps1:1927`), which the journal's `sequence started` creates
  before any agent runs, so the 6 s the fake now talks come after it. Making every such bound
  survive a machine slowed several times over would mean longer timeouts in both
  implementations and looser test bounds; not done here. Two runs of the gates afterwards (row 1)
  each had one such failure, again in a test this check did not touch and on a machine slowed
  by other programs or by a sleep and its battery, and each of those tests passed alone. The
  lessons lock adds a second reason a pwsh writer waits: on Windows pwsh opens the lock file
  with no sharing while Python opens it shared and locks a byte, so a Python writer that is
  only polling keeps a pwsh writer out, and a pwsh writer can wait for every Python writer to
  finish first. With two writers, the runner and a person, that is harmless; with six at once on
  a slow machine it outlasts the 10 s.
  The runner's next run of the gates (on `f691767`, the commit before this document's last
  change) failed the same way: contract (pwsh) in
  `test_resilience.py::test_an_agent_that_keeps_talking_is_left_alone`, at 11:51:58, where the
  stall guard (`Start-StallGuard`, `legacy/pwsh/lib/PhaseKit.ps1:2845`, which watches the log's last write)
  saw no line for 15 s from a fake that prints one a second, stopped it and resumed
  (`["run", "resume"]` against `["run"]`). The laptop was on battery from 10:50:28 (71%) to
  11:56:58 (6%, back on mains; battery report), so on energy saver from about 11:30. Neither the
  test nor the guard is changed on this branch. Alone, at 12:14 to 12:17 on mains, it passed
  three times out of three (41, 72 and 69 s); under 40 processes burning a CPU each it passed in
  141 s, and under 30 of them with 8 processes writing 32 MB blocks with `fsync` (the disk 696%
  busy, a queue of 6, 421 MB/s) it passed in 270 s and 44 s. Load on mains does not reproduce
  it; only the energy saver of a nearly empty battery did.
- **A single task can merge with its ledger box unticked.** Verify checks the boxes of a
  *phase* (`- [ ] <target>.` followed by a number), so for a task id such as `A.2` it looks at
  `A.2.<n>` rows and none exist. Seen while the fake could not yet tick `A.2`: both
  implementations merged A.2 with its box empty, and the sequence went on. Same behaviour in
  both (pwsh `Test-PhaseReady`, Python `git.phase_ready`), so not a port bug; a separate task can
  decide whether a task's own box should be required.
- This machine was put to sleep four times during this check by a user-mode process calling
  `SetSuspendState` (System log `Kernel-Power` 187 at 11:16:55, 14:33:59, 20:50:24 and 23:15:32
  on 2026-11-24), as during 1.14. Nothing in phasekit makes that call; a wall-clock bound that
  spans such a sleep fires on waking (row 4, 1.7). The agent's session also ended twice, at
  17:53 and 19:00, with no sleep and no reboot or logoff logged; the cause is not known.
- `-Detach` reports any runner that has exited 3 s after its start as `The detached process
  exited immediately (code <n>). Run the same command without -Detach to see why.`, with exit 1,
  even when the code is 0 (a sequence with nothing left to run can end that fast). Same in both
  implementations; whether code 0 should count as a start is for a separate task.
- A `git rev-parse --show-toplevel` started at 10:14 in the scratch repository of
  `test_handover.py::test_a_target_cut_off_mid_run_is_resumed_in_the_same_conversation_by_the_other`
  (row 1, contract pwsh) was still alive at
  12:56. The test cuts the runner off on purpose; the git it had started was left behind. It
  touches nothing outside its temp folder, but it is one more process that makes "no git runs"
  rarer on the machine.
- `test_an_agy_quota_with_a_reset_time_waits_until_that_time`: after agy's quota error, both
  implementations resume agy once (`agy-resume`) before they wait. The test pins the hand-over
  and the wait, not that extra call.

## What publishing (D7) will push

Nothing was pushed, tagged or uploaded by this check. D7 (PLAN.md §1, amended 2026-11-18) leaves
publishing to an interactive session. Measured at 12:58 (`git rev-list`, `git diff --shortstat`
against `origin/main` as last fetched; `git fetch --dry-run` reported nothing new):

- `origin` is `https://github.com/RobertoReale/phasekit`; `origin/main` is `5de7034`
  (2026-11-17, `Merge branch 'fix/fallback-in-rounds'`), which is also where `../phasekit`
  stands, clean.
- `main` is 107 commits ahead (64 not merges), plus this task's commit and its merge:
  133 files changed, 35,155 insertions, 566 deletions before this task. That is phases 1 to 4:
  the weakness fixes 1.7 to 1.17, the Python implementation `src/phasekit` (zero runtime
  dependencies), the behaviour contract `tests/contract` (new, like `src/phasekit`), version
  2.0.0 with pwsh as legacy (`docs/legacy-pwsh.md`), the CI workflow
  `.github/workflows/tests.yml` (changed; matrix ubuntu, windows, macos), the new
  `.github/workflows/publish.yml`, and this document.
- Before the push, D7 moves this plan's files to `docs/self-port/`: `PLAN.md`, `PROMPTS.md`,
  `AGENT-RULES.md`. The repository's own `phasekit.json` names `PLAN.md` and `PROMPTS.md` as
  its `plan` and `prompts`, so it has to follow them (or `phasekit lint` on this repository
  stops finding its plan).
- Then: push `main`, wait for CI green on the three operating systems (the first time Linux and
  macOS run the contract against both implementations: invariant 2), fix and push again if not,
  and `git pull` in `../phasekit`. No tag and no PyPI upload without a separate request:
  `publish.yml` runs only on a pushed `v*` tag (`on: push: tags: - "v*"`), so pushing `main`
  uploads nothing.

## After the push: the first CI run on Linux and macOS

`main` was pushed at `ae29836` on 2026-11-26 (the plan's files moved to `docs/self-port/`, its
`phasekit.json` pointing back at the root). CI run
[45759836194](https://github.com/RobertoReale/phasekit/actions/runs/45759836194): every job on
Windows and every `package` job green; on Linux and macOS 8 jobs red, the first time either system
ran the contract (invariant 2). What they found, and what changed. Each fix was checked on Linux
before the next push (Ubuntu 24.04 under WSL, pwsh 7.5.4, Python 3.13.11: the whole contract
against both implementations, the pwsh suite), and the gates on Windows:

- **Product, both implementations: a detached runner held its caller's streams.** Off Windows,
  `-Detach` and `resume` started the runner with the launcher's stdin, stdout and stderr: it
  wrote into the terminal it had left, and a caller reading that output waited for the whole
  sequence (`test_handover.py` pause, 600 s). It now gets `/dev/null` and is out of the
  terminal's reach: Python `start_new_session`, pwsh `Start-Unattached` (`/bin/sh`, `exec`, same
  pid). The pwsh keep-awake holder starts the same way, so `systemd-inhibit`'s "Failed to
  inhibit" no longer lands in phasekit's stderr.
- **Product, both implementations: the guards missed the agent on Linux.** Both find the agent
  among the runner's children by their start, against the moment of the launch. `ps`'s `lstart`
  (Python) counts from a boot time kept in whole seconds, and .NET's `StartTime` (pwsh) is cut to
  the clock tick and counts from a boot time worked out once: an agent started a few
  milliseconds after the launch read as started before it, so the stall guard and the loop
  guard stopped nothing (`test_resilience.py` idle agent, `test_loopguard.py` watchdog), and a
  wall clock stepped in between made a child from 300 ms before the launch look like the agent
  (`stall.tests.ps1`). On Linux both now read the start from `/proc/<pid>/stat` and compare it
  on the boot clock as it stood at the launch.
- **Product, both implementations: on macOS a pause recorded no command.** The runner's command
  line was read from `/proc`, which macOS does not have, so `pause` wrote an empty `command` and
  `resume` had nothing to start again (`test_handover.py` pause, found by the second run,
  [45783123464](https://github.com/RobertoReale/phasekit/actions/runs/45783123464), where every
  Linux and Windows job was green). On macOS both now read it with `ps -ww -o args=`.
- **Product, pwsh: the forecast's percentage followed the culture.** pwsh on Linux without a
  `LANG` runs in the invariant culture and wrote `3 %`; it now writes `3%` in every culture, as
  the Python port does (`docs/port-notes.md`, 3.11).
- **Tests.** A `pre-commit` hook written without the executable bit, which git skips off Windows
  (`test_auto.py`); a golden file holding a Windows path (`dashboard-stopped.txt`, now `/` on
  every system); a test that built an agy command before putting the fake agy on PATH, and so
  needed a real one (`antigravity-readonly.tests.ps1`, red on Windows too, where the runner has
  no agy); the stall test's fake reading the runner's command line through `Win32_Process`; and
  pwsh's error view, which wraps a message at 80 columns without a terminal: the harness joins
  the pieces again before the tests read pwsh's stderr (`conftest.unwrap_pwsh_errors`). No
  assertion was loosened and no test skipped.

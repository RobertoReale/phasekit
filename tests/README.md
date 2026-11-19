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

The slowest files were split by scenario group so that no single file sets the wall time.
`models`, `review` and `arbiter` each keep their unit cases and some end-to-end scenarios; the
other scenarios moved, unchanged, to `models-fallback`, `models-accounts`, `models-login`,
`review-verdict`, `review-trust` and `arbiter-edge`. What each group shares (the temporary
root, `Test-Case`, `New-Project`, `Invoke-Sequence`) lives in `models.setup.ps1`,
`review.setup.ps1` and `arbiter.setup.ps1`. These are dot-sourced and are not test files
themselves: the runner only picks up `*.tests.ps1`. `antigravity-readonly` (a read-only agy run
refused a command) uses `arbiter.setup.ps1` too, with the fake agy put on `PATH` before the fake
claude.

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

`stall.tests.ps1` and `version.tests.ps1` build their own throwaway `claude` stubs. They do not
use either set, so `PK_FAKES` does not change them.

### What the fakes do

Each call does, in the current directory, what that kind of call would do with a real CLI,
and writes the stream-json the runner reads.

**claude**

| Kind | Recognised by | What it does |
|---|---|---|
| `run` | no `--resume` | writes `work.txt`, ticks `A.1` in `PLAN.md`, commits |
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
`<id><tab><label>`) for the models `PK_AGY_MODELS` names. `doctor.tests.ps1` drives both; it
never runs `doctor -Live`.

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
| `PK_CLAUDE_AUTH_ACCOUNTS` | claude | those accounts' login has expired (not for reviews) |
| `PK_CLAUDE_LOGGED_OUT` | claude | `claude auth status` reports those accounts (the last segment of `CLAUDE_CONFIG_DIR`, `.claude` when unset) logged out and exits 1 |
| `PK_AGY_MODELS` | agy | the ids `agy models` lists, comma-separated (default: the fake models the tests use) |
| `PK_AGY_LIMIT` | agy | `1`: every call fails with a quota error |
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
| `settings.txt` | agy | the `--settings` JSON |
| `promptfiles.txt` | both | `<length> <path>`: a prompt that came through a file, the length of the short prompt on the command line and the file it named |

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
uv run --extra dev python -m pytest -q -n auto tests/contract --impl python   # the ported areas only (3.1)
uv run --extra dev python -m pytest -q tests/contract/test_smoke.py           # one file, serial
```

`--impl` defaults to `PHASEKIT_IMPL`, else `pwsh`. `pwsh` runs `pwsh -NoProfile -File
bin/phasekit.ps1`, `python` runs `python -m phasekit`. Tests use the pwsh flag spelling
(`-DryRun`, `-Json`).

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
and `PHASEKIT_CLAUDE_HOME` in the test's folder, `CLAUDE_CONFIG_DIR` unset, and none of the
fakes' `PK_*` variables except those the test passes (`phasekit("auto", env={"PK_REVIEWS":
"approve"})`). Before each call a guard looks `claude` and `agy` up on that PATH, the way pwsh
and Python's `shutil.which` would, and fails the test unless both land in `tests/fakes`
(invariant 5: a test never reaches a real CLI).

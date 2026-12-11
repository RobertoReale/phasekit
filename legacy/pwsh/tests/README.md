# The tests of the archived PowerShell version

Archived with the PowerShell version ([docs/legacy-pwsh.md](../../../docs/legacy-pwsh.md)):
no gate or CI job runs these any more. In the `v2.0.0` tag they sit at the root of the
repository (`tools/run-tests.ps1`, `tests/*.tests.ps1`) and run as described here. This text
was moved from tests/README.md when the version was archived.

Each `tests/*.tests.ps1` is a standalone pwsh script that prints `ok`/`FAIL` lines and exits 1
when something failed. `tools/run-tests.ps1` runs every one in its own pwsh and ends with
each file's duration, `N of M test files passed.` and the wall time.

```powershell
pwsh -NoProfile -File tools/run-tests.ps1           # the whole suite, in parallel (about 3-4 minutes)
pwsh -NoProfile -File tools/run-tests.ps1 -Jobs 4   # at most 4 files at once
pwsh -NoProfile -File tools/run-tests.ps1 -Serial   # one at a time, live output (about 19 minutes)
pwsh -NoProfile -File tests/review.tests.ps1        # one file
```

## How the runner schedules the files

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

`tests/use-fakes.ps1` reads `PK_FAKES` and sets `$fakeClaude` and `$fakeAgy`, the folders the
tests put on `PATH`. The tests that run the fakes dot-source it: `antigravity` and `lint`
directly, and the `arbiter*`, `models*` and `review*` files through their `*.setup.ps1`.

| `PK_FAKES` | Fakes on `PATH` |
|---|---|
| unset, or `pwsh` | `tests/fake-claude` and `tests/fake-agy` |
| `python` | `tests/fakes` (both CLIs in one folder) |

```sh
PK_FAKES=python pwsh -NoProfile -File tools/run-tests.ps1
```

With the Python fakes, pwsh runs them through `tests/fakes/claude.ps1` and `agy.ps1`
(`& python claude.py @args`, exact): pwsh prefers a `.ps1` to a `.cmd` in the same folder, and
a `.cmd` cannot pass phasekit's multi-line arguments on. `PK_PYTHON` picks the interpreter.

`stall.tests.ps1`, `midrun.tests.ps1` and `version.tests.ps1` build their own throwaway `claude`
stubs. They do not use either set, so `PK_FAKES` does not change them.

The behaviour contract (`tests/contract`) ran against this version with `--impl pwsh` until
it was archived; the Python fakes, their variables and their recorded files are described in
the main [tests/README.md](../../../tests/README.md).

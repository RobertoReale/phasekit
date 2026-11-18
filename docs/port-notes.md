# Port notes

What the Python port does differently from the pwsh implementation, or differently from what
PLAN.md asked, and why (PLAN.md §5, rules 5 and 6). There is one entry per decision, and the
newest comes last.

## 2.1 Fake CLIs in Python

- **Five test files changed, outside the stated blast radius.** The tests hard-code the paths
  to `tests/fake-claude` and `tests/fake-agy`. To put the Python fakes on `PATH` without
  copying them over the pwsh ones, `tests/use-fakes.ps1` reads `PK_FAKES` and sets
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

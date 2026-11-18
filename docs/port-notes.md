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

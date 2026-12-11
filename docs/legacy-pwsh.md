# The PowerShell version (archived)

phasekit began as a PowerShell 7 script, `bin/phasekit.ps1` with `lib/PhaseKit.ps1`. Since 2.0.0
the Python implementation is the one to install (see [Install](../README.md#install) in the
README). The PowerShell version was legacy for six months, with fixes for real bugs only, and
is now **archived**: its code, its tools and its tests are in
[`legacy/pwsh`](../legacy/pwsh), with the layout they had at the root of the repository.

## What archived means

- **It is no longer maintained or tested.** No fixes, and no gate or CI job runs it: the
  behaviour contract (`tests/contract`) drives the Python version only.
- **It is kept for reference.** `legacy/pwsh` shows what the Python port was ported from; the
  docstrings of `src/phasekit` name the functions there they mirror.
- **To keep running it, use the last release that shipped it**, `v2.0.0`, not
  `legacy/pwsh`: `init` and `draft` read `templates/` beside `bin/`, which `legacy/pwsh` does
  not have. It reports `phasekit 2.0.0 (pwsh <x>, <os>)` and prints its legacy note on stderr
  (`PHASEKIT_NO_LEGACY_NOTE=1` hides it).

## Moving to the Python version

Install it (`pipx install phasekit`, `uvx phasekit` or `pip install --user phasekit`) and run
the same commands in the same project. Nothing in the project changes, and a sequence under way
carries on: a target paused, interrupted or waiting for an answer under the PowerShell version
is resumed by the Python one ([troubleshooting](troubleshooting.md#pausing-a-sequence)).

If you used the PowerShell scheduled tasks (`tools/resume-at-logon.ps1`,
`tools/watchdog.ps1`), register them again from Python and unregister the PowerShell ones, so
only one implementation restarts the runner:

```sh
python -m phasekit.resilience resume-at-logon -Install -Push -Config path/to/phasekit.json
python -m phasekit.resilience watchdog -Install -Push -Config path/to/phasekit.json
```

Run them with the Python phasekit is installed in. A profile function that called
`bin/phasekit.ps1` shadows the Python install in every interactive pwsh; `phasekit doctor`
names it, and removing it from `$PROFILE` is enough.

## Running the archived version from v2.0.0

It needs PowerShell 7+ (Windows, macOS or Linux), `claude` on `PATH` and git.

```powershell
git clone --branch v2.0.0 https://github.com/<you>/phasekit.git phasekit-pwsh
```

Then call `phasekit-pwsh/bin/phasekit.ps1` by path, or from a function in your PowerShell
profile:

```powershell
function phasekit { & "C:\path\to\phasekit-pwsh\bin\phasekit.ps1" @args }   # Windows
function phasekit { & "$HOME/phasekit-pwsh/bin/phasekit.ps1" @args }         # macOS, Linux
```

That checkout is the installation every project's runs load, so it never runs a sequence on
itself: `run`, `reply`, `continue`, `finish`, `merge` and `auto` refuse there. Its scheduled
tasks are `tools/resume-at-logon.ps1` and `tools/watchdog.ps1` in the same checkout; they
register Windows Task Scheduler tasks, and elsewhere print the launchd, systemd or cron
equivalent to set up by hand.

## Its tests

`legacy/pwsh/tools/run-tests.ps1` ran every `legacy/pwsh/tests/*.tests.ps1`, and the behaviour
contract ran against `bin/phasekit.ps1` with `--impl pwsh`. Both were gates until the archive;
in `v2.0.0` they still run as they did.

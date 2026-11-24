# The PowerShell version (legacy)

phasekit began as a PowerShell 7 script, `bin/phasekit.ps1` with `lib/PhaseKit.ps1`. Since 2.0.0
the Python implementation is the one to install (see [Install](../README.md#install) in the
README), and the PowerShell version is the legacy one.

## What legacy means

- **It keeps working.** It has the same commands and parameters as the Python version and reads
  and writes the same files: `phasekit.json`, the plan and its ledger, `PROMPTS.md`, the
  lessons, the journal, the logs, and the runner, pause and session files. A behaviour contract
  (`tests/contract`) runs against both on every push.
- **Fixes for real bugs only, for six months from 2.0.0.** No new features. After that it is
  archived in a `legacy/pwsh` folder.
- **It reports the same version.** `phasekit version` prints
  `phasekit 2.0.0 (pwsh <x>, <os>)`, and every agent log it writes opens with the same line.
- **Every call says so.** It prints one line on stderr, before anything else:

  ```
  phasekit: this is the legacy PowerShell version, fixed for real bugs only. Install the Python one: pipx install phasekit (docs/legacy-pwsh.md; PHASEKIT_NO_LEGACY_NOTE=1 hides this note)
  ```

  It goes to stderr so that nothing reading stdout (`phasekit version`, `phasekit forecast
  -Json`, a gate) sees it. Set the environment variable `PHASEKIT_NO_LEGACY_NOTE` to any value
  to hide it. A run phasekit relaunches itself (`-Detach`, `resume`) does not repeat it: it
  starts with `PHASEKIT_DETACHED` set. Nothing else is left behind, so a profile function that
  calls the script with `&` shows the note on every call in that terminal.

## Moving to the Python version

Install it (`pipx install phasekit`, `uvx phasekit` or `pip install --user phasekit`) and run
the same commands in the same project. Nothing in the project changes, and a sequence under way
carries on: a target paused, interrupted or waiting for an answer under one implementation is
resumed by the other ([troubleshooting](troubleshooting.md#pausing-a-sequence)).

If you used the scheduled tasks below, register them again from Python and unregister the
PowerShell ones, so only one implementation restarts the runner:

```sh
python -m phasekit.resilience resume-at-logon -Install -Push -Config path/to/phasekit.json
python -m phasekit.resilience watchdog -Install -Push -Config path/to/phasekit.json
```

Run them with the Python phasekit is installed in.

## Requirements

- PowerShell 7+ (Windows, macOS or Linux)
- `claude` on `PATH` ([Claude Code](https://claude.com/claude-code))
- git

## Install

```powershell
git clone https://github.com/<you>/phasekit.git
```

Then either call it by path, or add a function to your PowerShell profile
(`$PROFILE`) so `phasekit` works anywhere:

```powershell
function phasekit { & "C:\path\to\phasekit\bin\phasekit.ps1" @args }   # Windows
function phasekit { & "$HOME/phasekit/bin/phasekit.ps1" @args }         # macOS, Linux
```

That checkout is the installation every project's runs load, so phasekit never runs a sequence
on it: `run`, `reply`, `continue`, `finish`, `merge` and `auto` refuse there, because the branch
a sequence checks out would be the code every other runner loads next. `-DryRun` and the
read-only commands still work. To use phasekit on phasekit itself, run it in a separate clone
and drive that clone from the installation:

```powershell
git clone C:\path\to\phasekit ..\phasekit-dev
cd ..\phasekit-dev
phasekit auto
```

## Surviving a reboot and a killed runner

`tools/resume-at-logon.ps1` and `tools/watchdog.ps1` are the PowerShell forms of the two
scheduled tasks the README describes in
[Unattended sequences](../README.md#unattended-sequences):

```powershell
tools/resume-at-logon.ps1 -Install -Push -Config path\to\phasekit.json
tools/watchdog.ps1 -Install -Push -Config path\to\phasekit.json
```

They register **Windows** Task Scheduler tasks. Elsewhere they refuse and print the launchd,
systemd or cron equivalent to set up by hand; the Python `resume-at-logon` registers a launchd
agent on macOS and a systemd user unit on Linux itself.

## Its tests

`tools/run-tests.ps1` runs every `tests/*.tests.ps1`, and `--impl pwsh` runs the behaviour
contract against `bin/phasekit.ps1`; [tests/README.md](../tests/README.md) has the details.
Both stay among the project's gates for as long as the PowerShell version is maintained.

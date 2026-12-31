# Changelog

Every notable change to phasekit is recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the version numbers follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). `phasekit version` prints the
version you are running, and every agent log opens with the same line.

## [Unreleased]

### Fixed

- **A wait says whose limit it is, and which account ends it.** While the last model of
  `limitFallback` waited out its own quota, the console, the log and the dashboard gave only that
  quota's reset ("resuming at ~03/01/2027 05:37"), 64 hours away and without a name, though the run
  goes back to Claude as soon as an account is usable, here in under four. The message now names
  whose allowance is spent, an account's or Antigravity's, and the Claude account back first; the
  line repeated every 15 minutes says both too, and counts down to the moment the run carries on.
- **`dashboard`, `forecast` and `status` show the accounts of the run going on.** For a run started
  with `PHASEKIT_HOME` or `PHASEKIT_CLAUDE_HOME` of its own, they showed those of the window they
  were typed in. `phasekit account` still lists and chooses that window's, and now says so when the
  run going on in the project uses others, with the variables to set to reach them.
- **The forecast no longer counts on a `limitFallback` that is spent too.** With one set, it waited
  for no reset, even while the fallback's own quota was gone for days, and gave a date too early. A
  run now writes down until when an Antigravity model is spent; with every model of the list spent,
  the forecast waits for Claude's resets until the first is back, and the allowance line says so.

## [2.4.0] - 2026-12-26

### Added

- **`phasekit lint` warns about a way out the "Done when" does not know about**: a task still to
  do whose Change lets the agent give up ("after 3 rounds", "stop and report") while its Done
  when has no branch for it. English plans only.

### Fixed

- **A timing of 502 ms is no longer read as an HTTP 502.** A 502, 503 or 504 that is a JSON
  value counts as a gateway status only under a key that names a status, and never before "ms":
  `"resume_live_check_ms":502` in Claude Code's output made any failed run look like the
  network, retried five times.
- **An account whose subscription is refused is left at once.** "Claude Code can't use your
  Claude subscription, usually because a payment is past due" matched no rule. It is now a
  problem of the account: with `switchAccounts` the run carries on under another one and does
  not go back to it, `limitFallback` takes over otherwise, and with neither the sequence stops
  and says to fix the billing. A switch that reads an account and finds it refused skips it, and
  `phasekit account -Live` shows it as `refused (billing)`.
- **A task whose "Done when" is not met is no longer passed by the reviewer in silence.** The
  reviewer was never asked about it, and a task that had stopped after its last failed round was
  merged. It now answers for each condition, met, not met or not checked, with the evidence; one
  "not met" is a rejection, whatever verdict follows it.

## [2.3.0] - 2026-12-19

### Changed

- **Every agent is told what it may use, and when not to.** Each prompt opened with "Do not
  go beyond what they ask for", which a model that follows instructions to the letter can
  read as a limit on its tools too. It now goes on: that bounds the work, not the means; a
  web search, an MCP server, a subagent or a tool installed into the project (never
  system-wide) when the task needs one, and direct work when the plan, the code or a search
  of the repository answers. The wording is plain on purpose: pressed to use a tool, recent
  models over-use it, subagents most of all. The project's rules still come first.
- **The AGENT-RULES.md template** has the same, under "Looking things up, and other tools",
  with a place to name the servers and tools a project relies on.
- **`phasekit draft`** asks what a task needs from outside the repository (an MCP server, a
  service, a tool to install), names it in the plan, and checks that a headless session
  reaches it.

## [2.2.1] - 2026-12-19

### Fixed

- **A wait with every account spent says when it really ends.** With `switchAccounts`, the
  wait ends when another account comes back, often hours before the one the run waits on, but
  the journal, the dashboard and `phasekit status` gave only that one's reset: "resuming at
  ~18:52" for a run that carried on at 15:30 under another account, which read as three hours
  lost. They now name the account back first and when (`resumes ~15:30 under ...`).

## [2.2.0] - 2026-12-19

### Added

- **`phasekit resume -NoStart`** lifts the pause and starts nothing: the stale `index.lock`
  and the marker go, the stopped target is handed on, and it prints the command to start
  with. A script that runs `phasekit auto` itself, in the foreground, could not use `resume`,
  which started a detached runner at once, in parallel with whatever the script ran next.
- **`"pauseGroup"`**: the other projects that pause and resume with this one. `phasekit
  pause` holds the idle ones first and stops the running one last, so a script that runs the
  projects one after the other does not start the next one the moment the first stops; it
  took one `pause` per project, the last one first. `resume` brings the group back as it was:
  what was at work carries on, what was not running is only lifted.
- **`phasekit draft -File <report>`** writes the plan from a report's issue index
  (`ISSUE | <ID> | <P0..P3> | <where>`, as blindjury's judge writes it, or blindjury's
  `issues.json`), unattended, and checks it: every issue quoted in a task or in a "Not
  planned" list, `phasekit lint` clean, no other file changed, nothing committed, no ticked
  row lost. A failed check goes back to the same conversation, three rounds at most.
  `-Issues` covers only some IDs, or every issue of a place.

### Fixed

- **`switchAccounts` reads the other accounts again before it chooses one.** A run reads
  only the account it uses, so a switch chose by readings that could be hours old: an account
  shown at 17% was at 100%, and the run met its limit again before moving on. Now the
  candidates whose reading is older than 15 minutes are read first, all at once, with the
  same tiny Haiku call as `phasekit account -Live` (one per login, a minute at most). A
  reading that fails leaves the choice to the readings there were.
- **A resumed or restarted runner keeps the accounts it was started with.** The runner's
  mark and the pause record `PHASEKIT_HOME`, `PHASEKIT_CLAUDE_HOME` and `CLAUDE_CONFIG_DIR`;
  `resume` and the watchdog start the runner with them. A sequence limited to some accounts
  came back, from an ordinary window, on every account, including ones that must not be used.

## [2.1.1] - 2026-12-18

### Changed

- **`switchAccounts` moves to the account with the most room**, judged by the fuller of its
  two windows as last read, not to the next one in the list: that one could be at 94%, and
  the run met its limit again within minutes. An account never read counts as empty, and of
  equals the next in the list is taken, as before.

### Fixed

- **An account's reading is marked old after 15 minutes, not three hours**, and says what
  that means: `old: may be higher now`. A run reads only the account it uses, so the
  dashboard went on showing 22% for an account that a session outside phasekit had taken to
  93%, with nothing to say the number was out of date but its time.
- **The dashboard's `allowance` line says whose allowance it is**: `estimated, account in
  use`. It said `all accounts together`, but how full a window is comes from the last reading
  in the project's logs, which is the account in use.

## [2.1.0] - 2026-12-12

### Added

- **A gate has a time limit**: `"timeoutMinutes"` on a gate, 120 by default, 0 for none. A
  gate past it is stopped with every process it started and fails once, without its retries:
  a hung browser suite or a watcher that never exits no longer holds a sequence forever.
- **`phasekit lint` warns of keys `phasekit.json` holds but phasekit does not read as
  written**: a misspelt or wrongly cased key, at the top, in `usageLimit` or on a gate (with
  the key it was probably meant to be), and an on/off key written in quotes, where `"false"`
  counts as true.
- **`phasekit doctor` warns of running as root** on Linux and macOS: Claude Code refuses
  the permission mode every session runs in (`bypassPermissions`) as root outside a sandbox
  it recognises, so the first target would stop at once.
- **The README says what the agent is allowed to do**: every session runs without
  permission prompts, and what that asks of the machine it runs on.
- **`"permissionMode"`**: `"bypassPermissions"` (the default, as before) or `"auto"`, where
  Claude Code's classifier reviews each action of a session that writes code and refuses the
  risky ones.

### Changed

- **An unknown command exits 2**, with the help and a line naming the command it was probably
  meant to be (`phasekit atuo` - did you mean `phasekit auto`?). It showed the help and exited
  0, as the PowerShell version did, so a typo in a script or a scheduled task looked like a
  success, and `-Detach` started a detached help. An unknown parameter already exited 2.

### Fixed

- **No project hook runs in the reviewer's or the arbiter's session.** `claude -p` runs the
  hooks of the project's `.claude/settings.json` unasked, and the agent under review, which
  runs with no permission checks, can write that file on its branch: its hooks would have
  run inside the review of its own work. Both read-only sessions now start with
  `disableAllHooks`.
- **Background work is no longer cut off at ten minutes.** `claude -p` stops background
  subagents ten minutes after its last turn, drops what they did and still reports success.
  With the stall guard on, phasekit lifts that cap and the guard alone stops what has gone
  silent; a `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS` you set is kept.
- **A spent weekly Claude allowance is waited out until its reset.** The reset was read only
  from the limit message's words, and the weekly one (`resets Mon 12:00am`) names a day they
  were not read for: the run retried every `waitMinutes`, spent its six retries in two hours
  and stopped days before the reset. The reset now comes first from the `rate_limit_event`
  Claude Code writes when it refuses (unix seconds, no time zone to misread), then from the
  words; an account switched away from is written down as spent until that reset too.
- A new target's branch starts from the main branch. It started from whatever was checked
  out, so a target that followed a stopped, unmerged one carried that one's unfinished work.
- `-DryRun` with `-Detach` runs in the terminal and changes nothing. It started a detached
  run that was not a dry one.
- A ledger row ticked with no title after its target (`- [x] 1.1`) counts as done.
- A merge git refuses during `phasekit auto` (a conflict with work merged since the branch
  left) stops the sequence with main put back as it was and the conflict in the stop, instead
  of leaving a half-done merge and starting a fix round on code that had passed every check.
  A `phasekit merge` by hand still leaves the conflict to resolve.
- An unattended `-Push` never waits for a person: git runs with no terminal prompt and no
  credential manager window, so a missing login fails at once and is not retried, and a push
  still running after 30 minutes awake is stopped. The stop says which of these it was,
  instead of "retrying did not help" for a push that was never retried.
- The Claude reviewer is refused `git ... --output=<file>`, which its `git diff`, `git log`
  and `git show` permissions allowed and which writes a file, anywhere on disk. The
  Antigravity reviewer already was.
- The pinned session file is written whole, so a stop mid-write cannot leave it empty, and
  an empty one is read as no session instead of stopping the run with a PowerShell error.
- Orphaned work belongs to the project only when a command line names its folder on a path
  boundary: `C:\work\app` no longer claims the processes of `C:\work\app-old`.
- A damaged runner mark (`auto-running.json` with a pid that is not a number) is read as no
  runner instead of crashing every command that reads it (`auto`, the dashboard, the
  forecast, pause, resume, the watchdog), and a live runner whose mark
  has no start time is still refused instead of stopping with a PowerShell error.

## [2.0.0] - 2026-12-11

phasekit is now a Python package, and the PowerShell version it began as is archived. 1.0.0 was
never tagged, so 2.0.0 is the first release: it includes everything listed under 1.0.0.

### Changed

- **phasekit is installed as a Python package** (`pipx install phasekit`, `uvx phasekit`,
  `pip install --user phasekit`). It has the same commands and parameters as the PowerShell
  version and reads and writes the same files, so a project, its plan and a sequence already
  under way carry on after the switch.
- The README installs the Python version; moving from the PowerShell one is in
  [docs/legacy-pwsh.md](docs/legacy-pwsh.md).
- `tools/contract-coverage.py` checks the config keys of the Python version; it had all of
  the PowerShell version's.
- `tests/unit/test_version_unit.py` checks that `pyproject.toml` and the package name the same
  version and that this changelog has an entry for it, as `tests/version.tests.ps1` did.
- **The README fits on a page.** What phasekit is, how to install and start it, the commands,
  one configuration example and the design in brief; the rest moved, unchanged, to
  [docs/guide.md](docs/guide.md), [docs/configuration.md](docs/configuration.md) and
  [docs/sources.md](docs/sources.md).
- **Every date reads day/month/year by default** (Python version). With no `dateFormat` in
  `phasekit.json` the dashboard, forecast, account, stats, status and the runner's wait lines
  print `dd/MM/yyyy HH:mm` instead of a bare `dd/MM` or an hour alone; `status`'s "Last log" no
  longer prints month/day/year. `dateFormat` and `-DateFormat` (`dmy`, `mdy`, `iso` or a custom
  pattern) still override it.
- The dashboard names what each number counts (Python version). **pace** splits a typical
  target into the agent's time and the gates, review and merge after it, from the same
  targets the forecast uses; **left** gives the time at the typical pace (overhead and
  allowance waits included, so it adds up to the forecast's date) and the pace so far, with
  sleep, stops and waits named; the forecast's range shows times when it falls in one day.
- With nothing running, the forecast says "would end ... if started now - nothing is
  running" instead of a date that assumes a run (dashboard and `phasekit forecast`).
- A branch committed and left unmerged by a stop shows as "committed, not merged" instead
  of "merging", and no longer makes the dashboard report an unmarked runner.
- After a run given `-Targets`, FINISHED says how many targets of the sequence it left out.
- The dashboard's **model** line no longer lists a target whose tier names a model without
  an effort as an exception: it runs on the configured effort, and is shown with it.
- Runs (`run`, `auto`, `review`) no longer hold the machine awake unless `"keepAwake": true`;
  waits (a usage limit, an owner's answer under `escalationTimeoutHours`) always do (Python
  version).

### Added

- `phasekit stats [-Json]` (Python version): the whole run in figures, per target and in
  total. Tokens by kind (new input, cache read and write, output) for the agent, the review
  and the arbiter; the API price; the time from each target's first run to its merge, split
  into agent (and its active minutes), review, arbiter and the rest; the time between
  targets; commits, files and lines from the merge commits; first-round review passes, more
  review rounds, restarts, arbiter calls and lessons. When every review over five or more
  targets passed on the first round, it says the reviewer may be too lenient. A completed
  sequence prints the report, saves `stats.json` and `stats.txt` in the log folder, and puts
  the one-line summary in the journal and the completion notice.
- `"pauseAfter"` on an `autoSequence` entry (Python version): once that target has merged
  and targets are left, the sequence pauses for a person to check the product as a whole,
  says what to check (journal, notice, `status`, `dashboard`), and `phasekit resume` carries
  on. `true` or the words of the check; anything else is a lint error. The legacy pwsh
  version ignores the key.
- The LESSONS block takes the id after the colon (`CONFIRM: L2 (why)`, `WRONG: L3 - evidence`)
  and several ids on one CONFIRM line (`CONFIRM: L4, L10, L11`), as agents write them in real
  runs, where each such line used to be refused and the confirmation lost (Python version). A
  line with no id is still refused.
- `phasekit doctor` warns when a PowerShell profile defines a `phasekit` function or alias,
  which shadows the install in every interactive pwsh (Python version;
  `PHASEKIT_PWSH_PROFILES` names the profiles to read).
- The Python implementation (`src/phasekit`, Python 3.10 or later, standard library only),
  ported area by area and held to the same behaviour as the PowerShell version by a
  language-neutral contract (`tests/contract`) that runs against both.
- A sequence paused or interrupted by one implementation is carried on by the other.
- On PyPI as `phasekit`, published from GitHub Actions only when a `v*` tag is pushed
  ([docs/releasing.md](docs/releasing.md)); every push checks that the wheel installs and runs.
- On Python, `resume-at-logon` also registers a launchd agent on macOS and a systemd user unit
  on Linux.
- `phasekit doctor` checks the CLIs, the logins and the models before a sequence starts;
  `-Live` adds one tiny read-only Antigravity run.
- `phasekit lint` rejects duplicate task headings and warns on missing references.
- `"resumeAtLogon": true` has `phasekit auto` register the logon task itself, so a reboot
  carries the sequence on without anyone setting it up (Python version).
- `phasekit draft` asks how the sequence runs on this machine: switching accounts, the quota,
  reboots and sleep, notifications, pushing and publishing, and the inputs every decision
  gate will wait for, so none of them is discovered mid-run.
- The README describes driving phasekit from a conversation with a coding assistant in the
  editor.
- `resume-at-logon -Run -DryRun` prints the command the logon task would start.
- `"escalationTimeoutHours"`: a question the arbiter leaves to the owner waits that many hours,
  with the runner alive, for `phasekit reply` (handed to the waiting runner); with no answer the
  arbiter's recommendation is applied and recorded in `decisions.md` as a default. A DECISION
  GATE task is never decided by default (Python version).
- `"notifyUrl"`: every notice is also POSTed to a push service such as ntfy.sh, to reach a phone
  (Python version).
- `phasekit draft` hunts for the questions a run would stop on before writing the plan:
  contradictions in the spec, unverified assumptions about the tools (checked now, or turned
  into an early probe task), and product choices hidden in technical tasks.
- `"keepAwake": true`: no idle sleep while `phasekit auto` runs (Python version).
- A gate that failed while the machine was asleep is run again, up to three times, without
  spending its `retries` or a fix round, and says so on a `SLEPT` line (Python version).
- `phasekit draft` asks about `keepAwake`, and proposes `"retries": 1` for a browser suite.
- The README describes running several projects at once: what they share (the allowance, the
  chosen account, the machine) and what they do not.
- What each Claude account has used, as bars: the dashboard's `accounts` lines and
  `phasekit account` show each window's share with its reset and when it was read, mark a
  reading over three hours old, and name an account with none. Readings are shared between
  projects in `~/.phasekit/account-readings.json`, since the allowance belongs to the account.
  `phasekit account -Live` reads every account now, with one tiny Haiku call each (Python
  version).
- Accounts are shown by the email of the login they hold (from Claude Code's `.claude.json`):
  the dashboard names them by it, `phasekit account` lists it beside the name, and
  `phasekit account <email>` switches to it (Python version).
- `phasekit account add [<name>]` adds an account: it creates `.claude-<name>` (the next free
  letter when no name is given), opens Claude Code on it to log in, then says which email the
  directory holds and warns when that login is already another account's (Python version).
- The dashboard says what a live run is waiting for (Python version): **now** reads
  "waiting for you" with the `phasekit reply` command and the deadline while the run waits
  for the owner (`escalationTimeoutHours`), and "waiting for a reset" with the account and
  when it resumes while it waits out a usage limit (or a dropped connection), where such a
  run used to look like a target gone quiet. The run marks the wait in
  `auto-limit-wait.json`; a marker left by a killed run is ignored. `phasekit status` names
  the wait too.
- Under FINISHED, the dashboard sums up the sequence (Python version): the tokens and API
  price of every target, the agent time, the three slowest targets, and the targets that
  took more than one attempt, more than one review, or a question to the arbiter. In the
  phase bars, a target that landed after more than one attempt is drawn `▓`.
- `"dateFormat"` in `phasekit.json` and `-DateFormat` on the CLI (`dashboard`, `forecast`,
  `account`, and `status`): presets `"dmy"`, `"mdy"`, `"iso"`, or a custom `dd`/`MM`/`yyyy`
  pattern, with a lint warning when lowercase `mm` is used without `HH` or `MM` (Python
  version).
- `"shell"` gate execution option in `phasekit.json` and per-gate `gates[]` entries
  (`"auto"`, `"native"`, `"pwsh"`, `"sh"`, or `"cmd"`) (Python version).

### Removed

- **The PowerShell version is archived.** `bin/phasekit.ps1`, `lib/PhaseKit.ps1`, its tools
  (`run-tests`, `watchdog`, `resume-at-logon`, `gate-select`), its tests and its fakes moved,
  unchanged, to `legacy/pwsh`, where they are kept for reference and no longer run. Moving to
  the Python version, and running the PowerShell one from the last commit that shipped it, are
  in [docs/legacy-pwsh.md](docs/legacy-pwsh.md).
- The behaviour contract drives the Python version only: `--impl pwsh` and
  `tests/contract/ported.txt` are gone (`--impl python` is still accepted), and the CI jobs
  that ran the pwsh suite and the contract against pwsh are removed. The contract's hand-over
  tests now hand a sequence from one Python process to another.

### Fixed

- `phasekit logs -Follow` printed a log again from the top after every write on Linux, where
  a file keeps no creation time: the log it was following looked newer than itself and was
  taken for the next one (Python version).
- `phasekit resume` threw away the conversation of a target paused at work when nothing it did
  showed on the branch (no commit, no change to a tracked file: an acceptance run writing only
  under an ignored folder), and the target started over. The target the pause stopped now
  carries on in its conversation (Python version).
- An account directory logged in again to another subscription kept its old reading under its
  name; a full weekly window of the former subscription then held every directory of the new
  one spent until that window reset, and a run waited days past the 5-hour reset it was waiting
  for. Of one login's readings, the latest now decides (Python version).
- A run that had handed over to the `limitFallback` model and then met the fallback's own
  limit waited for the fallback's reset (days, for a weekly limit) even when a Claude account
  became usable again hours earlier. The wait now polls the Claude accounts and, as soon as one
  is usable, switches to it and resumes the target on the home model. An account whose weekly
  window is read as spent (`~/.phasekit/account-readings.json`) also counts as limited until
  its reset, so it is not switched to (Python version).
- Two account directories logged in to the same subscription were treated as two
  allowances: `switchAccounts` moved from a spent account to its twin, met the same limit and
  waited anyway, and the dashboard listed the same login twice. A limit now sets aside every
  directory holding the login, a switch passes over them, choosing one by hand clears them
  all, the dashboard shows them on one line, and `phasekit account` marks the twin
  (Python version).
- Right after a stop, the target the run stopped at no longer shows as "running" (its log was
  written minutes before), nor the runner as "unmarked - something is running": with no runner
  left it is quiet, or committed and not merged (Python version).
- The dashboard's clock no longer runs on after a run ended: a finished or stopped run shows
  `ran <start> to <end> (<duration>)` instead of a `since` whose elapsed time kept growing
  (Python version).
- A usage window that reset since it was read no longer vanishes from the `accounts` lines:
  it shows as reset, with `0%` when a later reading proves it unused (Python version).
- The dashboard's run and accounts are in order: the run's own clock first, then the
  accounts, apart from it. Its width follows the terminal's (80 columns when its output is
  redirected), and `-Watch` redraws in place instead of clearing the screen, which flashed at
  every refresh (Python version).
- A paused sequence no longer shows on the dashboard as an unmarked runner with its target
  "committed, merging": the runner line says PAUSED, where and since when, and that
  `phasekit resume` carries on (Python version).

- A crash with no diagnosis was taken for a network error whenever the last lines of its log
  held 502, 503 or 504 anywhere, as the session id `fed2c591-4503-...` does, and was retried
  up to five times instead of resumed once. A gateway status now counts only as a number on
  its own (both versions).
- `"resumeAtLogon"` registers one logon task per project (`phasekit-resume-<folder>-<id>`):
  every project used to register the same `phasekit-resume`, so a second project's run
  replaced the first's and only one came back after a reboot. The old task is removed when it
  belonged to the same sequence, and `phasekit resume` finds either (Python version).

- Both allowance windows are read from every `rate_limit_event`.
- A long review prompt goes through a file, and one reviewer's failure no longer erases
  another's verdict.
- A read-only Antigravity run whose command was refused is resumed once.
- A stall stops only the agent, never the runner's console.
- A fallback CLI whose login is gone never stalls the run.
- The loop guard sees a file the agent keeps editing, and its stop is handled after
  `maxRetries` is used up.
- An error mid-run is resumed in the same conversation, and appending to the log no longer
  throws one.
- On Linux and macOS, a runner started with `-Detach` or `resume` no longer writes into the
  terminal it left or holds its caller's output open; on Linux the stall guard and the loop
  guard find the agent they were started for, where they could miss it by a few milliseconds.
- On macOS, `pause` records the command the runner was started with, so `resume` can start it
  again.
- The PowerShell version writes the forecast's percentages as `31%` in every culture.
- The logon task resumes a sequence started with `-Targets` with the same list, where it
  walked the whole `autoSequence` (Python version).

## [1.0.0] - Never released

The first numbered version. It gathers everything built since the first commit, as the git
history records it (2026-08-25 to 2026-11-17). It was never tagged: all of it shipped in 2.0.0.

### Added

#### Running a plan

- A plan-driven runner for unattended agent sessions: one phase per headless run, on its own
  `plan/phase-<n>` branch, one commit per task, the gates green before each commit.
- `phasekit init` scaffolds `PLAN.md`, `PROMPTS.md`, `AGENT-RULES.md` and `phasekit.json`.
- Run a single task, not only a whole phase.
- `phasekit reply` answers a question in the same conversation, from `-Text` or `-File`.
- `phasekit continue` picks up an interrupted phase; `phasekit finish` commits work whose
  conversation is gone.
- `phasekit check` and `phasekit merge` verify a finished phase and merge it into the main
  branch, honouring `mainBranch`.
- The prompt tells the agent where the plan and the prompts actually are, skips a gate run
  already measured on the same tree, and hands on the previous target's last report.
- `strictMcp` starts sessions with no MCP server.
- `phasekit version` prints the phasekit, pwsh and OS versions, and every agent log opens
  with the same line.

#### Unattended sequences

- `phasekit auto` walks `autoSequence` unattended: run, verify, merge, next, with an optional
  `-Push` that retries a network failure and refuses a rejected push.
- Targets appended to `autoSequence` while `auto` runs are picked up.
- An interrupted target resumes instead of restarting; work on the branch, not the session,
  decides how it resumes.
- A sequence comes back after a reboot, and a runner that was killed is restarted.
- Targets with no commits, notes-only phases and a deleted plan are handled.
- `run`, `reply`, `continue`, `finish`, `merge` and `auto` refuse to run on the phasekit
  checkout they were loaded from, and say how to work in a separate clone instead. `-DryRun`
  and the read-only commands still work there.
- `phasekit pause` and `phasekit resume` stop a sequence, everything the agent left running
  included, and carry on in the same conversation.
- A gate can declare that one refusal is not an answer; the one stop that always has the same
  answer is answered.
- A fast `verify` mode runs the slow gates once per milestone.
- A gate's `"paths"` skips it on a task branch whose change touches none of them, before a
  merge and with `phasekit gates`; `phasekit gates -All` and `PHASEKIT_FULL_GATES=1` run them
  all. The `PROMPTS.md` that `phasekit init` writes no longer runs the gates at the start of a
  target, and asks for the full gates once, just before the commit.

#### Usage limits, accounts and resilience

- A usage limit is waited out until its announced reset, and the wait survives the machine
  suspending.
- A dropped connection, a machine with no network, a spent allowance and an expired login are
  told apart; only the latest attempt decides.
- A full context window is recovered in a fresh conversation, within `maxContextRestarts`.
- A context ceiling caps how large a session grows.
- `phasekit account` switches the Claude account runs use when an allowance runs out, before
  `limitFallback` hands the target to another model; fix rounds fall back too.
- An agent that has gone silent is stopped and resumed (`stallMinutes`).
- An agent that loops on compaction is noticed and set back to work: a hook prints its notes
  file after every compaction and resume, two compactions with no change to the tree resume
  it with a nudge and a higher ceiling, and a third such pair starts a fresh conversation. A
  progress watchdog (`noProgressMinutes`) does the same for an agent that works without
  changing anything. `status` and the dashboard show compactions per target. The default
  context ceiling is now 400k.
- The agent's output is decoded as UTF-8, and a reader of its log no longer stops the run.

#### Models and agents

- Effort chosen per target, and tiers that pick the model per task (`autoTier`).
- Any model on Google Antigravity, written `agy:<model>`, as a second quota.
- `phasekit models` shows which model and effort each target runs on, and why.

#### Review, arbiter and lessons

- An independent, read-only reviewer (`review`, `reviewModel`) and fix rounds (`fixRounds`),
  also on demand with `phasekit review <target>`.
- An arbiter that answers a stopped target's technical questions (`arbiter`).
- Lessons: what one agent learns, the next ones are told; `phasekit lessons` lists them, and
  `add` and `drop` edit them by hand.

#### Planning

- `phasekit draft` writes the plan with you in an interactive session.
- `phasekit lint` checks the plan mechanically: ledger, task sections, sequence, gates, and
  `phasekit auto` refuses a plan with errors.
- `phasekit steps` shows what each phase and target is, in the plan's own words.

#### Seeing what happens

- The run is streamed as one readable line per event, and `phasekit logs` follows it across
  phase boundaries; `-Full` adds whole commands, edits, tool output and thinking markers.
- A detached run (`-Detach`) survives the terminal closing and can be read while it runs.
- `phasekit status` and `phasekit dashboard` show how far a sequence has got and how long is
  left.
- `phasekit spend` shows what each target cost: requests, peak context, tokens, and Claude's
  own allowance readings per account.
- `phasekit forecast` says when the sequence ends, usage limits, resets and the time between
  targets included.
- A stop note names the failed gate, quotes its output and quotes what the agent said last.

#### Platforms and project

- Runs on Windows, macOS and Linux.
- One test runner, `tools/run-tests.ps1`, shared by CI and the gates.
- Licensed under Apache 2.0; versions published before 15 November 2026 remain available
  under MIT.

[Unreleased]: https://github.com/RobertoReale/phasekit/compare/v2.4.0...HEAD
[2.4.0]: https://github.com/RobertoReale/phasekit/compare/v2.3.0...v2.4.0
[2.3.0]: https://github.com/RobertoReale/phasekit/compare/v2.2.1...v2.3.0
[2.2.1]: https://github.com/RobertoReale/phasekit/compare/v2.2.0...v2.2.1
[2.2.0]: https://github.com/RobertoReale/phasekit/compare/v2.1.1...v2.2.0
[2.1.1]: https://github.com/RobertoReale/phasekit/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/RobertoReale/phasekit/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/RobertoReale/phasekit/tree/v2.0.0
[1.0.0]: https://github.com/RobertoReale/phasekit/commits/main

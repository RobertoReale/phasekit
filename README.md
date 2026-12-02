# phasekit

[![tests](https://github.com/RobertoReale/phasekit/actions/workflows/tests.yml/badge.svg)](https://github.com/RobertoReale/phasekit/actions/workflows/tests.yml)

Run a long refactor as a series of unattended agent sessions that you can actually review.

One plan, split into phases. One phase per headless run, on its own git branch, one commit
per task, gates green before every commit. The runner survives usage limits, pins the
conversation so your answers reach the right session, prints what the agent is doing
while it does it, forecasts when the sequence ends, hands every new agent the lessons
the earlier ones verified, and runs each task on the model that suits it, Claude's through
Claude Code or Gemini's and others through Google Antigravity.

It exists because "let the agent go and see what happens" produces a diff nobody can read
and a repository nobody can revert. The unit of trust here is the commit, not the session.

![phasekit dashboard: progress bar, the target running, its model and the tokens it has used so far, pace, the forecast end, the estimated allowance and what Claude reports for each account](docs/images/dashboard.png)

*`phasekit dashboard -Watch` during a real run: 37 of 46 targets done, the forecast end and
the usage allowance it is planned against. `phasekit logs -Follow` shows, line by line, what
the agent is doing.*

**Contents.** [Requirements](#requirements) · [Install](#install) · [Quickstart](#quickstart) ·
[Writing the plan](#writing-the-plan-draft-and-lint) ·
[Commands](#commands) · [Unattended sequences](#unattended-sequences) ·
[How far along](#how-far-along-and-how-much-longer) · [Configuration](#configuration) ·
[How much to verify](#how-much-to-verify-verify) ·
[Lessons](#lessons-what-one-agent-learns-the-next-one-knows) ·
[Review and fix rounds](#a-second-opinion-and-a-second-chance-review-and-fixrounds) ·
[Antigravity models](#models-from-google-antigravity-agymodel) ·
[Many models, one plan](#many-models-one-plan-tiers-the-right-model-per-task-and-a-second-quota) ·
[What a target costs](#what-a-target-costs-and-why-it-is-not-the-clock) ·
[What makes it work](#what-makes-it-work) · [Sources](#sources-why-it-is-built-this-way) ·
[Related projects](#related-projects)

## What it is not

It is not a framework, an orchestrator, or a way to avoid thinking about your codebase.
The plan is the product; `phasekit` is the thing that presses play and refuses to let a
bad run look like a good one.

## Requirements

- Python 3.10 or later (Windows, macOS or Linux); phasekit itself has no dependencies
- `claude` on `PATH` ([Claude Code](https://claude.com/claude-code))
- git

### Platform support

Running phases, verifying, merging, waiting out usage limits, detaching and following
logs work the same everywhere. Two things are the operating system's to provide, and
phasekit uses whatever is there:

| | Windows | macOS | Linux |
|---|---|---|---|
| Keep the machine awake during a long wait | `SetThreadExecutionState` | `caffeinate -s` | `systemd-inhibit` |
| Notify when a sequence ends or stops | sound + tray balloon | `afplay` + `osascript` | terminal bell + `notify-send` |

Neither is required. If the mechanism is missing, phasekit says so once and carries on —
a machine with no notification daemon must not take a run down, and a run that cannot
prevent sleep is still a run. The terminal bell is the fallback everywhere, which is
also the one that survives ssh.

The whole test suite runs on all three, on every push ([the badge above](https://github.com/RobertoReale/phasekit/actions/workflows/tests.yml)).
It drives `phasekit auto` end to end against a fake `claude` (`tests/fake-claude`), so
reviews, fix rounds, lessons and the plan check are exercised on each platform without an
account. A language-neutral behaviour contract (`tests/contract`, pytest through `uv`) runs on
all three as well, and so does a check of the package: the wheel built from the commit,
installed in a clean venv, runs `phasekit version`, `phasekit init` and `phasekit lint`
(`tools/wheel-smoke.py`). [tests/README.md](tests/README.md) describes the fakes, in pwsh and in
Python, and the contract.

`python -m phasekit.resilience resume-at-logon` registers a task that resumes a sequence after
a reboot: a Task Scheduler task on Windows, a launchd agent on macOS, a systemd user unit on
Linux. `python -m phasekit.resilience watchdog` registers a **Windows** Task Scheduler task;
elsewhere it refuses and prints the cron line to set up by hand. Both take a `-DryRun` that
prints what would be registered.

## Install

phasekit is on PyPI as `phasekit`. It needs Python 3.10 or later and nothing else. Any one of
these gives you a `phasekit` command:

```sh
uvx phasekit version              # run it without installing (https://docs.astral.sh/uv/)
pipx install phasekit             # its own environment, `phasekit` on your PATH
pip install --user phasekit       # into your user site; its scripts folder must be on PATH
```

`uvx` keeps the environment it built in uv's cache: `uvx phasekit@latest <command>` picks up a
newer release, and `uv tool install phasekit` installs it for good. Upgrade the others with
`pipx upgrade phasekit` or `pip install --user --upgrade phasekit`.
Commands and parameters are written as in the rest of this README (`phasekit auto -Detach`,
`phasekit logs -Follow`). How a release reaches PyPI is in [docs/releasing.md](docs/releasing.md).

### From a clone

To run a commit that is not released yet, install a clone instead:
`pipx install --editable path/to/phasekit`. That checkout is then the installation every
project's runs load, so phasekit never runs a sequence on it: `run`, `reply`, `continue`,
`finish`, `merge` and `auto` refuse there, because the branch a sequence checks out would be
the code every other runner loads next. `-DryRun` and the read-only commands still work. To use
phasekit on phasekit itself, run it in a separate clone and drive that clone from the
installation:

```sh
git clone path/to/phasekit ../phasekit-dev
cd ../phasekit-dev
phasekit auto
```

The PowerShell version (`bin/phasekit.ps1`) is legacy since 2.0.0: it keeps working, gets fixes
for real bugs only, and is installed and run as [docs/legacy-pwsh.md](docs/legacy-pwsh.md)
describes.

## Quickstart

```powershell
cd my-project
phasekit draft         # an interview that writes the plan, the prompts, the rules and phasekit.json
phasekit lint          # the plan checked mechanically
phasekit gates         # the gates actually run
phasekit auto -Detach  # go; follow it with  phasekit dashboard -Watch
```

Or by hand: `phasekit init` writes the four files from the templates. Then edit
`phasekit.json` (the **gates**: the exact commands that must be green before every commit),
write `PLAN.md` in English (see [docs/method.md](docs/method.md) and
[docs/writing-a-plan.md](docs/writing-a-plan.md)) and the blocks in `PROMPTS.md`, and run
`phasekit lint`, `phasekit gates` and `phasekit run 0`.

## Writing the plan: draft and lint

The plan decides how good everything after it is, and it is the hardest part to write.

**`phasekit draft`** opens an interactive Claude session in the project that does it with
you. It reads phasekit's own guides and templates, audits the code if there is any (read
only, with evidence for every finding), then interviews you: a few questions at a time, each
with options and its recommendation, about the goal, the scope, the gates, the invariants,
the order of the phases, the decisions only you can make, and how unattended the run should
be (review, fix rounds, verify mode, models per task). Then it writes `PLAN.md`,
`PROMPTS.md`, `AGENT-RULES.md` and `phasekit.json` in phasekit's format, runs
`phasekit lint` until it is clean, and shows you the outline. It changes nothing that
exists without your yes, and it does not start the run. `-Text "…"` gives it a first
description of what you want.

It talks in whatever language you write in, and writes the files in **English**: the
agents that execute the plan read English instructions and write English code and commits,
and a plan in another language makes every session translate
([why](docs/writing-a-plan.md#write-it-in-english)). Strings a user of your product will
see stay in their language, quoted verbatim.

**`phasekit lint`** checks the plan with no model involved, for the mistakes that otherwise
surface hours into an unattended night: a ledger row with no task section, a task with no
ledger row or no "Done when", two sections under the same `### <id>` heading (only the
first is ever read), a target listed twice or unknown to the plan, an unticked task the
sequence never reaches, the template's placeholder gate. It warns about every name or path
a task cites after `Reference:` that the code does not have
([how](docs/writing-a-plan.md#cite-what-the-task-builds-on)). It reads only the markers
phasekit itself reads (`### <id>` headings, `- [ ] <id>` ledger rows, the prompt blocks,
`phasekit.json`), so a plan written in another language checks out too: name its own label
for "Done when" in `"planSections"`. A numbered chapter of the plan ("### 1.1 The gates")
is not mistaken for a task.

`phasekit auto` runs the same check before it starts and refuses a plan with errors, with a
stop note that lists them (`"lintBeforeAuto": false` turns that off). Warnings never stop
anything.

### Before a sequence starts: `phasekit doctor`

A sequence that will run all night should not find out at two in the morning that an
account is logged out or that an Antigravity model was renamed. `phasekit doctor` checks,
without spending any quota, everything a sequence needs:

- every model the configuration names (`model`, `tiers`, `reviewModel` and `arbiterModel`
  when those are on, `fixRounds`, `limitFallback`, the `autoSequence` entries) is a model
  name, and its CLI is installed;
- `claude auth status` succeeds for the account runs use, or for every account when
  `"switchAccounts"` is on (one logged out of several is a warning; all of them, an error);
- no two account directories hold the same Claude login (a warning: they share one
  allowance, so switching between them gains nothing);
- every `agy:<model>` is in the list `agy models` prints for this account, and agy's Google
  login still holds (read from agy's own log of that same free call; a warning, or an error
  when agy is all `limitFallback` has; the fix is `agy` in a terminal, then log in);
- every gate's `cwd` exists, the plan lints, and the git tree is clean (a dirty tree is a
  warning: `auto` resumes uncommitted work, and refuses a dirty tree where it has to);
- no PowerShell profile defines a `phasekit` function or alias (a warning, `doctor` only:
  in an interactive pwsh that name then runs whatever the profile points at, typically an
  old checkout's `bin/phasekit.ps1`, not this install; the gates run `pwsh -NoProfile` and
  are not affected). `PHASEKIT_PWSH_PROFILES` (paths separated by `;` on Windows, `:`
  elsewhere) names the profiles to read instead of the usual places.

Each problem is one line, with how to fix it. The exit code is 1 when there is an error.
`phasekit doctor -Live` adds one tiny read-only Antigravity run with the reviewer's settings,
which must be allowed one `git` command: it is the only check that spends anything, a
little, and nothing else runs it.

`phasekit auto` runs the same checks (all but the plan, which it lints already) before the
first target, whenever there is something left to run. An error stops it before any agent
starts, with a stop note that lists each problem and its fix; warnings are printed and the
sequence starts. `"preflight": false` turns the check off.

## Commands

| Command | What it does |
|---|---|
| `phasekit draft [-Text "…"]` | An interactive session that interviews you and writes the plan in phasekit's format ([details](#writing-the-plan-draft-and-lint)) |
| `phasekit lint` | Check the plan mechanically: ledger, task sections, sequence, gates |
| `phasekit doctor [-Live]` | Check what a sequence needs before it starts: CLIs, logins, models, gates, plan, clean tree ([details](#before-a-sequence-starts-phasekit-doctor)) |
| `phasekit init [-Force]` | Scaffold the four files into the current directory |
| `phasekit run <phase>` | Create `plan/phase-<n>`, send the phase block, stream the run |
| `phasekit reply <phase> -Text "…"` | Answer a question **in the same conversation** |
| `phasekit reply <phase> -File answer.txt` | The same, from a file — easier to edit, survives shell quoting |
| `phasekit continue <phase>` | Pick up an interrupted phase where it stopped |
| `phasekit status [<phase>]` | Branch, dirty files, commits on the phase, ledger vs git log |
| `phasekit dashboard [-Watch]` | How far along, what is running, roughly how much is left |
| `phasekit steps [<phase>\|<target>]` | What every phase and target is, in the plan's own words |
| `phasekit spend` | What each target cost: requests, peak context, one weighted number |
| `phasekit stats [-Json]` | Tokens by kind, API price, time (agent, review, gates and waits), code changed and review rounds, per target and in total; also saved when a sequence ends ([details](#the-whole-run-in-figures-phasekit-stats)) |
| `phasekit forecast [-Json]` | When the sequence ends, with the five-hour and weekly limits and their resets |
| `phasekit gates [-All]` | Run the gates yourself, no agent, no cost; on a task branch a gate whose `paths` the branch did not touch is skipped, unless `-All` ([details](#gates-by-path-paths)) |
| `phasekit auto [-Push]` | Walk `autoSequence` unattended: run, verify, merge, next |
| `phasekit logs [-Follow] [-Full]` | Follow the run, rolling over to each new phase's log (and the reviewer's). One line per action by default; `-Full` shows whole commands with their purpose, the edits (lines removed and added), the head of every tool's output, errors in red, and when the model is thinking. What it thinks is not shown: headless runs record only that it did |
| `phasekit pause` | Stop the sequence now, process tree and all, and keep it stopped across reboots and the logon task ([details](docs/troubleshooting.md#pausing-a-sequence)) |
| `phasekit resume` | End a pause: the target it stopped on carries on in the same conversation |
| `phasekit account [<name>\|next] [-Live]` | List the Claude accounts on this machine and what each has used, or switch the one runs use — a run waiting out a limit resumes at once; `-Live` reads every account now ([details](docs/troubleshooting.md#switching-account-instead-of-waiting)) |
| `phasekit lessons` | What the agents learned so far, best first ([details](#lessons-what-one-agent-learns-the-next-one-knows)) |
| `phasekit lessons add -Text "…"` | Record one by hand: `when <condition> \| <lesson> \| evidence: <what shows it>` |
| `phasekit lessons drop <id>` | Retire one by hand; `-Text` says why |
| `phasekit review <target>` | An independent, read-only review of a target's branch as it stands ([details](#a-second-opinion-and-a-second-chance-review-and-fixrounds)) |
| `phasekit models` | Which model and effort each target runs on, and why ([details](#many-models-one-plan-tiers-the-right-model-per-task-and-a-second-quota)) |
| `phasekit version` | Which phasekit, Python and OS this is: `phasekit 2.0.0 (python <x>, <os>)`; the legacy PowerShell version says `(pwsh <x>, <os>)`. Every agent log opens with the same line, so a bug report can quote either |

Useful flags: `-Detach` (survives closing the terminal), `-DryRun` (print the prompt and
the exact `claude` command, run nothing), `-Watch` (redraw the dashboard), `-NoBranch`,
`-Model`, `-Effort`, `-MaxRetries`, `-WaitMinutes`.

`-Detach` then hands the terminal straight back to following the run, so one command both
starts it and shows it. `Ctrl+C` there stops the *following*; the run is a separate process
and carries on. `-NoFollow` leaves you at the prompt instead, and `phasekit logs -Follow`
reattaches whenever you want. The follower rolls over on its own as each phase opens its
own log, and ends when the sequence does.

## Unattended sequences

`phasekit auto` walks a list of targets on its own: run, verify, merge, next. The list
lives in `phasekit.json`, and each entry may name its own model — the cheap one where the
gates fully cover the change, the expensive one where a mistake would be silent:

```json
"autoSequence": [
  { "target": "4.2", "model": "sonnet", "note": "mechanical move, fully covered by tests" },
  { "target": "4.3", "model": "opus",   "note": "riskiest task in the plan" },
  { "target": "7.2", "effort": "medium" }
]
```

**`model` and `effort` are not the same lever, and the difference decides which one you
can actually use.** A different model writes differently. On an isolated mechanical task
nobody minds; across half a codebase it reads as two authors, and on a product one person
will review end to end that is a real cost. The same model at lower effort thinks less
about the same problem and still writes in one voice.

So: the cheap model where the output is not code somebody will later copy the style of —
a CI workflow, generated types, baseline screenshots — and lower effort where the code is
product code but the task contains no decisions. Both default to the values at the top of
`phasekit.json`, and `-Model` / `-Effort` on the command line set the default for one run
without touching what an entry asks for by name.

`phasekit dashboard` prints what the sequence is spending and names every target that
differs from it, because an unexplained difference in the finished code usually traces
back to one of these two lines.

It **stops at the first target that needs a person** and writes the reason to
`auto-stopped.txt`. Skipping ahead would build every later target on top of something
nobody looked at — and unlike a human, an unattended loop would never notice. A target
that is already ticked *and* merged is skipped, so rerunning after a stop picks up where
it left off.

Leave irreversible steps out of the sequence and run them by hand.

### Stopping for a person on purpose: `"pauseAfter"`

The reviewer judges one target against its own spec. Nobody in the loop judges the product
as a whole: whether what was built so far works on real data, reads well, or is still the
right thing to build. A sequence that should not spend the rest of the plan before a person
has looked says where, on the entry:

```json
"autoSequence": [
  "5.0",
  { "target": "5.1", "pauseAfter": "run the skill on a copy of a real course and read the plan it writes" },
  "5.2"
]
```

Once that target has merged and targets are left, the sequence pauses (exactly as
`phasekit pause` does: nothing restarts it, not the logon task nor the watchdog), says what to
check in the journal, the notice and `phasekit status`/`dashboard`, and exits 0. After the
check, `phasekit resume` carries on with the same command line; a target already done is
skipped and never pauses again. `"pauseAfter": true` pauses with a generic reminder; on the
last target of the sequence it does nothing, because the sequence is complete. Python
version only (the legacy pwsh version ignores the key).

One stop is not a question, and that one it answers itself. A task that ends its turn
while a suite is still running in the background takes the suite down with it and leaves
the branch dirty with no commits on it — every time, the fix is the same sentence, typed
by hand at whatever hour somebody notices. So the runner types it: one reply into the
same conversation, telling it to run the gates in the foreground and commit, and then it
carries on. Once per target. If the same target comes back a second time the answer was
not what it needed, and that stop is the honest one.

That is the whole of what it will answer for itself. Work on disk is what makes it
recoverable, so a clean tree with no commits still stops — the reason a target produced
nothing is exactly what nobody has established yet — and so does a missing branch, the
wrong branch, or a ledger that disagrees with the repository.

It tells you when it ends, either way — sound and a desktop notice on both the completion
and the stop. The stop is the one that pays for it: a sequence waiting for an answer costs
nothing to fix and everything to not notice. Set `"notify": false` to turn it off.

A desktop notice reaches nobody who is away from the desk, so every notice can go to your
phone as well:

```json
"notifyUrl": "https://ntfy.sh/<a-topic-nobody-can-guess>"
```

Each notice is POSTed there as plain text, with ntfy's `Title` and `Priority` headers: install
the ntfy app, subscribe to the same topic, and the stop arrives as a push notification. Any
other webhook receives the text. A notice says which target stopped and why, and leaves the
machine to reach that service: pick a topic name nobody can guess, or a server of your own. A
service that cannot be reached is one line in the output; the run goes on.

Everything above survives inside the running process. Sleep and hibernation need nothing
either: the process is frozen with the machine and carries on when it wakes, and a
connection that dropped meanwhile is resumed like any other (it makes no progress while
the machine sleeps, though). Nothing inside a process survives that process dying, so a
reboot is the one interruption the runner cannot handle on its own. Say so once, in
`phasekit.json`, and every `phasekit auto` takes care of it:

```json
"resumeAtLogon": true
```

With it, `phasekit auto` registers the logon task itself each time it starts, for that
sequence, and prints one line saying so; a registration that fails is a warning, and the
sequence runs all the same. Each project gets its own task, `phasekit-resume-<folder>-<id>`,
so two projects with `resumeAtLogon` both come back after a reboot; a `phasekit-resume`
task an older version registered for the same sequence is removed when its replacement is in. `phasekit draft` asks about it. The same task by hand, for a
sequence already running:

```sh
python -m phasekit.resilience resume-at-logon -Install -Push -Config path/to/phasekit.json
```

Run it, and the watchdog below, with the Python phasekit is installed in. That registers a logon task which resumes the sequence, and does nothing once it has
finished. Resuming is safe to repeat: merged targets are skipped, and a target with a
pinned session is continued rather than restarted. A sequence started with `-Targets` is
resumed with the same list (`phasekit auto` keeps it in `auto-targets.txt`), so a reboot in
the middle of three targets does not turn into a walk of the whole `autoSequence`.
`resume-at-logon -Run ... -DryRun` prints the command the task would start.

Sleep costs more than the hours it lasts. A gate that measures real time (a browser suite
counting seconds on a page) fails when the machine is suspended in the middle of it, and
that failure spends a fix round on code that was fine. Two things deal with it:

```json
"keepAwake": true
```

keeps the machine from going to sleep on its own while `phasekit auto` runs, and lets it go
when the process ends: Windows' `SetThreadExecutionState`, `caffeinate` on macOS,
`systemd-inhibit` on Linux. Only idle sleep is held off; closing the lid or choosing Sleep
still works, so leave a laptop on its charger. And whether or not it is set, a gate that
failed while the machine was asleep (a jump of the wall clock of half a minute or more) is
run again, up to three times, without touching its `retries` and without a fix round; the
output says so on a `SLEPT` line.

A reboot is not the only way a process dies, though, and a logon task only helps if
somebody logs on. Nobody does that over a weekend, so a run left alone wants the other
half as well:

```sh
python -m phasekit.resilience watchdog -Install -Push -Config path/to/phasekit.json
```

That asks every quarter of an hour whether the runner is still there, and restarts it
only if it was killed. It can tell the difference because a sequence that finished and a
sequence that stopped to ask a question both clear the runner mark on their way out — so
a mark whose process is gone means one thing, and a stop that is waiting for a person is
left waiting rather than relaunched into the same question. A runner that dies three
times in three hours does not get a fourth: that is a fault a restart will not fix, and
saying so costs less than a session an hour spent proving it.

### How a run ends, and what happens next

Five endings, and each needs a different move. Getting them confused is expensive in both
directions: waiting out something that will never come back, or restarting something that
was one turn from finishing.

| Ending | What phasekit does | Why not the obvious thing |
|---|---|---|
| **The allowance ran out** | Reads the announced reset time, sleeps until it, resumes the *same* conversation | A fixed twenty-minute wait spends every retry before a three-hour reset arrives |
| **The connection dropped** | Backs off a minute or so and resumes the same conversation | Waiting out a usage-limit interval idles half an hour over a fault that is usually gone in seconds |
| **The context window filled** | Picks the same target up in a **fresh** conversation, given the continue prompt | A resume replays the transcript that overflowed, so it fails again on the first turn. Nothing is lost: the progress is in the branch, the commits and the ledger, never in the transcript |
| **The pinned conversation is gone** | Drops the pin and judges the branch on what is committed to it. If work was left uncommitted, a **fresh** session is handed it | The id cannot come back, so every retry spends a second arriving at the same sentence. And the work is on the branch either way — losing the transcript is not losing the diff |
| **Anything else** | Stops, shows what failed, says how to answer | An agent that stops to ask a question looks exactly like a crash from the outside, and retrying it just re-asks |

The classifier reads only text the runtime wrote — the CLI's own output and the API's
error — never a tool result and, for the context verdict, never the agent's prose either.
An agent that *mentions* being low on context is describing its situation, not ending, and
throwing away a working session over that sentence is worse than the problem.

A target may be picked up in a fresh conversation twice before phasekit stops and asks for
a person. A third would be a loop spending the whole allowance re-reading the same plan,
and resizing the target is a decision, not a retry. Set it with
`"usageLimit": { "maxContextRestarts": 2 }`.

### Watching a run that is not talking

```powershell
phasekit logs -Follow
```

follows the sequence across phases, rolling onto each new log as it is created. Between
two phases it has nothing to roll onto: the gates, the merge and the push all happen
without the agent, so none of them reach a phase log. On a full gate list that is twenty
minutes in which the newest log is the one that stopped growing before the gates began —
and the last thing on screen is whatever the agent said half an hour ago, which is
indistinguishable from a run that has died.

So the sequence keeps a journal of its own, `logs/auto-progress.log`, and the follower
shows it in exactly those gaps:

```
  | 23:22:23  G.10 : resuming the agent
  | 23:22:28  G.10 : pinned session gone - judging the branch instead
  | 23:22:29  G.10 : merging - the gates run first
  | 23:22:29  gates: 8 to run
  | 23:24:56    PASS  backend tests
  | 23:26:29    PASS  frontend tests
  | 23:42:35    PASS  browser suite
  | 23:43:11  G.10 : merged
  | 23:43:15  F.13 starting
```

It is truncated at the start of each sequence, because the question it answers is where
the run is now, and scrolling past last week's merges to find that out is where this
started. Attaching mid-run prints the last few lines first, then follows.

**An agent that is really stuck** is a different thing: its CLI is alive, so nothing else
notices, and the run waits for it forever. One Antigravity run once sat for six and a half
hours on "root agent idle; waiting for 2 background task(s) to finish". So while an agent
runs, phasekit watches its log: once nothing has been written for `"stallMinutes"` (45 by
default, long enough for a full gates run inside one tool call; 0 turns it off), it stops the
agent's processes and resumes the same conversation in a fresh process, counted as one of
the run's retries. Antigravity's idle line is given a fifth of that time. Only the agent is
stopped: never the runner, and never the runner's console host, without which a detached
runner cannot start another command. If a runner does lose its console anyway, its stop note
says so and the watchdog restarts it rather than reporting a target that "could not start".

**An error while the agent works** does not stop the sequence either. Such an error is rare,
like "Stream was not readable" from a log held open at the wrong moment, and the conversation
and the branch survive it. phasekit stops the agent's processes and writes the whole error,
with where it was thrown, to the log and to the journal. Then it resumes the same
conversation: after 30 seconds the first time, after 2 minutes the second. A third error on
the same target stops the sequence, and its stop note holds the error.

**An agent that loops** is never silent, so the stall guard cannot see it. One target ran
for 13 hours, made 515 tool calls, was compacted 30 times and wrote nothing: after each
compaction it read the same large sources again, because a file over 5,000 tokens comes back
only as a path, filled the window again, and was compacted again. Three things now work
against that:

- **Notes that survive compaction.** Every run that writes code gets, through `--settings`,
  a `SessionStart` hook that runs after each compaction and each resume. It prints a short
  rule (do not re-read what you studied; write code now, in small pieces), the tree, what the
  branch changed, and the target's notes file `.phasekit/notes/phase-<target>.md`, which the
  prompt template asks the agent to keep. Claude Code keeps 10,000 characters of a hook's
  output, so the notes are cut to fit. The project's own hooks stay as they are.
- **The loop guard.** At each compaction phasekit notes HEAD, `git status`, and the size and
  time of every changed or untracked file, so a file the agent keeps editing counts. Two compactions
  in a row with no change stop the agent and resume the same conversation with a nudge to
  write the first piece now and a ceiling 1.5 times higher (at most 900k). The second such pair
  does it again; the third starts a fresh conversation handed the notes file, counted against
  `maxContextRestarts`. Each step is a line in the journal and the log, and the fresh
  conversation sends a notice.
- **A progress watchdog.** An agent that works for `"noProgressMinutes"` (120 by default,
  usage-limit waits not counted; 0 turns it off) with no change to the tree and no new commit
  gets the same nudge once, and a fresh conversation if another such stretch follows.

`phasekit status` shows each target's compactions on its ledger line, and the dashboard
shows them for the running target, with "looping" while the guard is acting on it.

A log is also dated by its own clock rather than by the reader's. Not every event in the
stream carries a timestamp — the one that says the phase ended carries none at all — and
filling that in from `Get-Date` printed a run that died at ten as one still working at
one. And a run that failed no longer renders as the same green `DONE` as one that worked:
`FAILED`, the subtype, and the error the runtime gave.

### Finishing work whose conversation is gone

A target that ends without committing is the one stop with a mechanical answer, so
`auto` gives it rather than waking somebody to type the same sentence. There are two
ways to give it, and which is available decides:

| | |
|---|---|
| The conversation is still there | A reply into it. Far the cheaper: it already knows what it was doing |
| The conversation is gone | A fresh session, handed the work on the branch and the task it was for |

Never `-c`. Continuing "whatever was last spoken to in this directory" can land on a
person's own session and hand it an instruction to commit somebody else's work.

The fresh session is told to read the diff **as a reviewer, not as its author**, and that
it may discard what is wrong-headed rather than incomplete. That half matters: the one
thing known about the earlier attempt is that it did not finish, and an agent told simply
to "commit what is there" will commit a half-written refactor as readily as a done one.

By hand, the same thing:

```powershell
phasekit finish G.6
```

Once per target either way. A target arriving here a second time was not asking what the
answer assumed, and that stop is the honest one.

### What a stop note has to contain

The terminal that printed the failure belongs to a detached process nobody was watching,
so the stop note is the whole record. Sending the reader back to reproduce a fifteen-minute
suite to find out which assertion broke is not a stop note.

That means the tail of the output is the wrong thing to keep. vitest and pytest print each
failure where it happens and the counts at the very end, so the last lines of a red run are
the names of tests that *passed*, followed by `1 failed | 457 passed` — a number the reader
already had, for a failure nobody can name. phasekit looks through the whole output for the
lines that carry a failure, keeps a little of what follows each one, and keeps the counts as
well, marking where it cut. Anything whose vocabulary it does not recognise falls back to
the tail, which is where it was going anyway.

The same goes for a target that ended without landing. The verification can only report what
the repository shows, such as `the branch has no commits on it`. The reason is nearly always a
question the agent stopped to ask, and it used to sit in a JSONL log. So the note also quotes
**what the agent said last**: its final message, or its last prose if it was cut off
mid-turn. Tool output is never quoted, because a file the agent happened to read is not
something it said. Long messages keep their end, which is where the question is.

### Is anyone actually running it

A sequence that *stops* says so. A sequence that is *killed* says nothing at all, because
the process that would have said it is the one that died — no marker, no notification,
nothing. That is the one failure an unattended run cannot report on its own, and it once
cost three hours: the run was waiting out a usage limit, the terminal that launched it
went away, and the wait simply never ended.

So the runner records which process it is and which target it is on, and every screen that
reports on the sequence can ask that process whether it is still there:

```
  runner    process 36108, since 03/09 18:12
  runner    no process — the runner was killed on H.5, it did not stop
```

Two facts are recorded rather than one — the pid and the moment that pid started — because
pids get handed out again, and a stale mark whose number now belongs to a browser would
report a dead sequence as healthy. That is the exact lie the mark exists to prevent.

The mark is also how two runners see each other: starting `phasekit auto` while another
one is alive on the same repository is refused, since both would merge, both would push,
and the second would verify branches the first is still writing.

### Several projects at once

One sequence per repository, any number of repositories. Everything a run keeps (the log
directory, the runner mark, the journal, the branches, the pinned conversations) lives in
its own project, so two projects in two folders run side by side, each with its own
`phasekit auto -Detach` and its own `phasekit dashboard -Watch`. What they share is the
machine and the accounts:

- **The allowance.** Both draw on the same Claude accounts, so a five-hour window empties
  twice as fast and `limitFallback` takes over sooner. Each forecast reads only its own
  project's logs: the shares Claude reports include the other project's use, but how fast
  the other project will go on spending is invisible to it, so read both dates as rough.
- **The account.** The one chosen with `phasekit account` is chosen for the whole machine.
  When `switchAccounts` moves one sequence to a free account, the other's next agent runs
  there too, which is usually what you want: the windows are per account, not per project.
- **The machine.** Two browser suites at once compete for memory and CPU, and a test that
  measures real time fails more often. Give such a gate `"retries": 1`, or start the second
  sequence when the first is past its heavy gates.
- **Reboots.** With `resumeAtLogon`, each project registers its own logon task.

Writing the next project's plan with `phasekit draft` while a sequence runs costs one
interactive session and nothing else.

## How far along, and how much longer

```powershell
phasekit dashboard          # one screen, then back to the prompt
phasekit dashboard -Watch   # the same, redrawn every 20 seconds
```

```
  phasekit  real-estate-search                                 02/09 13:53

  ██████████████░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░   15 / 53   28%

  now       G.8   coordinates on the first run                running 9m
            on opus / effort high   context 55k
  so far    70 requests, 45k new in, 3.9M cache read, 255k cache write, 38k out, ~$4.70 at API prices
  next      G.9  H.1  H.2

  pace      typical target 33m: 25m agent, 8m gates, review and merge   (from the last 12 targets)

  left      38 targets
            ~20h 54m at the typical pace, and 3 waits for an allowance to reset
            ~9d 6h at the pace so far: 5h 52m per target, sleep, stops and waits included
  forecast  ends ~Fri 05/09 10:05 at the typical pace   (between Thu 04/09 09:10 and Tue 09/09 18:40)
  allowance 5h 73% used, resets 01:40   week 78% used, resets Wed 03/09 12:00   (estimated, all accounts together)
  since     29/08 21:59   (3d 15h elapsed)

  accounts * ada@example.com  5h   ████░░░░░░  41%  resets 15:10
                              week ██████░░░░  62%  resets Wed 12:00   read 13:52
             bob@example.com  5h   ██████████ 100%  resets 19:42
                              week █████████░  91%  resets Fri 03:00   read Mon 14:42, old

  0 ████ 4/4   A █▓████ 6/6   G ██▓██░░░░░ 5/10   H ░░░░ 0/4   B ░░░░░ 0/5
  C ░░░░ 0/4   D ░░░░░░░░░ 0/9   E ░░░░░░ 0/6   F ░░░░░ 0/5
            ▓ landed after more than one attempt
```

**Pace** is what one target typically takes: the agent's own time, read from its log, and
the gates, the review and the merge that follow it, which no agent log records. Both are
medians of the last twelve targets, the same numbers the forecast walks.

**Left** gives two estimates, because there are two clocks and on a subscription they can
disagree by an order of magnitude. **At the typical pace** is that typical target times
what is left, plus the waits for an allowance reset the forecast expects: what the sequence
costs when it is allowed to run, and the one the forecast's date is built on. **At the pace
so far** is the wall clock since the first target started, divided by the targets finished
within it: allowance resets, dropped connections, stops that waited for a person and a
sleeping laptop all count.

The gap between the two *is* the reading. Close together, the sequence is running freely
and the estimate is the work. A factor of ten apart, something other than the work stands
between you and the end: the allowance, the machine asleep at night, or stops nobody
answered. Writing a faster plan would change nothing; `keepAwake`, `limitFallback` or an
arbiter might.

**Forecast** says "ends" while something is walking the sequence. With nothing running
(the run stopped, or finished the `-Targets` it was given) it says "would end ... if
started now - nothing is running": a date for a start that has not happened, and no
longer a promise. A branch the run committed and then stopped on, before merging it, is
"committed, not merged" in **now**, and **STOPPED** below says why. After a run given
`-Targets`, **FINISHED** says how many targets of the sequence were not in it.

**Now** also says what a live run is waiting for, since a run that waits writes almost
nothing and would otherwise look like a target gone quiet: "waiting for you", with the
deadline and the `phasekit reply` command, while it waits for your answer
(`escalationTimeoutHours`); "waiting for a reset", with the account and when it resumes,
while it waits out a usage limit. Once the run has ended, finished or stopped, **since**
becomes **ran**: from the first target's start to the end, and how long that was.

Under **FINISHED**, a finished sequence is summed up: what every target used, the agent's
time, the three slowest targets, and the targets that took more than one attempt, more than
one review or a question to the arbiter, which is where the plan was hard. In the phase
bars those targets are drawn `▓`. Directories logged in to one subscription are one line in
**accounts** (`ada@example.com (main, b)`), since they share one allowance.

The typical target is a median rather than a mean on purpose: one target that sat out a
weekend waiting for a limit to reset moves a mean by a factor of nine, and an estimate
built on that quotes months.

**What is being used, exactly and not.** The tokens are exact: every request reports them,
and **so far** adds up the target in hand, every attempt and review included, by kind (new
input, cache read, cache write, output). The same line follows every turn of the agent in
`phasekit logs -Follow`, and `phasekit spend` has it per target. The dollar figure is what
the same tokens would cost on the API. A subscription is not billed by them; it is there
because it is the one number that prices every kind of token and every model alike.

What is left of a subscription is not exact, and cannot be: no published figure turns
tokens into a share of a five-hour or weekly allowance. What Claude states is exact: Claude
Code reports both windows' shares with every request, the same numbers `/usage` shows (logs
from older versions carry a share only near the limit, as a warning, or at it, as a
refusal). **accounts** shows the latest of those statements as they are, per account: each
window's share, when it resets, and when it was read. **allowance** is phasekit's estimate
from those statements and the tokens spent since, for every account together.

### When it ends, usage limits included

**Forecast** answers the question the two estimates leave open: on which day does it end?
It walks the work that is left through the subscription's two windows, the five-hour one
and the weekly one, the way the run will meet them:

- **What a target costs.** Every session's log ends with a `result` record carrying its
  `total_cost_usd`, the API-price equivalent. Each model is priced at its own rate there.
  The cost is spread over the session's requests in proportion to their input tokens, so
  it can be placed in time. The forecast uses the last twelve finished targets, because
  the model, the effort and the size of the work drift over a sequence. A target
  configured for another model is scaled by the price ratio: Sonnet 0.6, Haiku 0.2.
- **How much a window holds.** Every `rate_limit_event` names each window's share and reset
  (an older log names one window, with a share only in a warning, or a rejection: 100%).
  The spend inside the window up to that moment, divided by the share, is the window's
  size. A share under 5% is not scaled up: Claude rounds it to two decimals. The weekly size is taken from
  the most recent week, because allowances change. The five-hour size is the median of the
  last ten windows. Your own use of the account outside the sequence is not in the logs, so
  the size comes out small, and the date errs late rather than early.
- **The walk.** Work runs while both windows have room. A full window stops the clock until
  its reset. The weekly reset keeps its fixed weekly time. The walk is done three times: with
  the quickest quarter of recent targets, the typical one and the slowest quarter. That gives
  the date and the range around it.
- **Between targets.** The gates, the review and the merge run outside every agent's log.
  Their time is the median gap between one target's last request and the next one's first.
  Gaps of two hours or more were waits, and they are left out.
- **When the work can go elsewhere.** The windows are measured from every account's logs
  together, as one pool. With `limitFallback` set, a spent Claude allowance hands the
  target to the fallback instead of stopping it, so the walk waits for no reset, and the
  allowance line says so. With `switchAccounts` and another account free now, the walk
  starts on an empty allowance.

It assumes the machine stays on and no stop waits for a person: the pace so far, above, is
the reading that includes those.

```powershell
phasekit forecast           # the date, the range and how full each window is
phasekit forecast -Json     # the same as JSON, local ISO times, for another tool to read
```

The logs are parsed once and cached in `usage-cache.json` in the log directory, keyed by
each file's name, size and write time, so only the log being written is read again.

The dashboard remembers nothing else: every number is read fresh from the repository, the
plan and the log directory. That is what makes it honest about a run it
never saw start, one that died without saying so, and a target somebody finished by hand
between sequences, none of which a progress file kept by the runner would have known
about. It is also why a stop marker left behind by a run that was since answered by hand
is reported as probably stale rather than as an alarm: work happening after the marker was
written is the evidence that somebody dealt with it.

## What the steps actually are

The dashboard answers *how far* and *how long*. `phasekit steps` answers the other
question somebody has while watching it — what **is** G.2, and why does it come after
phase D:

```
  PHASE B  the foundations                                          0/5
    [>] B.1   generated API types + drift gate
           Generate TypeScript from the FastAPI OpenAPI document
           (openapi-typescript). The generated file is committed so the
           frontend builds without a running backend.
           note: Where the OpenAPI document is vague, fix the router's
                 response_model - never paper over it with a hand-written type.
```

It is read out of the plan itself — the phase headings, the target headings, and the
sentence each section opens with — so it cannot drift from the work the way a second
description would. `phasekit steps G` narrows to one phase; `phasekit steps G.2` prints
that target's section in full, which is the whole point: nobody should have to open a
two-thousand-line file to find out what the target on screen is about.

Summaries are printed for what is still ahead and not for what has landed. A finished
target's rationale is in the git history; on this screen it would push the part that still
matters off the bottom.

## Configuration

`phasekit.json`, found by walking up from the current directory:

```json
{
  "workingDir": ".",
  "codeDir": ".",
  "plan": "PLAN.md",
  "prompts": "PROMPTS.md",
  "logDir": ".phasekit/logs",
  "model": "opus",
  "effort": "high",
  "branchPrefix": "plan/phase-",
  "requireCleanTree": true,
  "autoCompact": 400000,
  "usageLimit": { "maxRetries": 6, "waitMinutes": 20, "maxContextRestarts": 2 },
  "gates": [
    { "name": "tests", "cwd": "backend",  "run": "pytest -q" },
    { "name": "types", "cwd": "backend",  "run": "pyright" },
    { "name": "build", "cwd": "frontend", "run": "npm run build" },
    { "name": "browser", "cwd": "frontend", "run": "npm run e2e", "retries": 1 }
  ]
}
```

`retries` on a gate is opt-in and absent everywhere it is not written down. A failing test
is not worth running twice, and a gate that quietly does turns a regression into a coin
toss. It is there for the one kind of gate whose failures are not all the code's own — a
browser suite drives real servers on real ports, and a run that collided with the previous
one's teardown reports the product as broken. Unattended, that answer stops the sequence
until somebody comes back. Every retry is printed, and a gate that only passed on the
second attempt says so: it is a defect report, not a green tick.

### Gates by path: `"paths"`

A gate can say which files it tests, so a change that touches none of them does not pay for
it:

```json
"gates": [
  { "name": "tests",   "cwd": "backend",  "run": "pytest -q",   "paths": ["backend/"] },
  { "name": "browser", "cwd": "frontend", "run": "npm run e2e", "paths": ["frontend/", "!frontend/docs/"] },
  { "name": "lint",    "cwd": ".",        "run": "npm run lint" }
]
```

On a task branch, before a merge and with `phasekit gates`, a gate with `paths` is skipped
when no file the branch changed since it left the main branch (committed, staged, unstaged
or untracked) falls under any of its globs. Its line says so:
`SKIP  browser (nothing changed under its paths)`. A skipped gate counts as passed: the
change could not reach it, so the next target is still told the gates are green.

The globs are relative to the root of the code repository and ignore letter case. `*` and
`?` stay inside one folder, `**` crosses folders (`**/*.md` is every Markdown file), and a
trailing slash means the folder and everything under it. A glob that starts with `!` takes
files back out, and the last glob that matches a file decides. A list with only `!` globs
means everything else.

Every gate runs, `paths` or not:

- on the main branch, and on a detached HEAD;
- at a checkpoint of fast verify mode (below), where the gates catch up on every target
  since the last one, not only this one;
- with `phasekit gates -All`, and when `PHASEKIT_FULL_GATES=1` is set;
- whenever git cannot name the changed files.

A gate without `paths` always runs. Put everything a gate depends on under its paths, its
config files included: a narrow glob is a gate that quietly stops checking. When one never
runs, see [docs/troubleshooting.md](docs/troubleshooting.md#a-gate-never-runs).

### How much to verify: `"verify"`

`"verify": "full"` is the default: every gate runs before every merge. `"verify": "fast"`
lets the slowest gates wait for the end of a milestone. You mark them on the gate:

```json
"verify": "fast",
"gates": [
  { "name": "tests",   "cwd": "backend",  "run": "pytest -q" },
  { "name": "browser", "cwd": "frontend", "run": "npm run e2e", "retries": 1, "slow": true }
]
```

In fast mode a target merges on the gates not marked `slow`, and its prompt tells the agent
to leave the slow ones out as well, so neither the agent nor the merge spends their minutes.
Every gate, slow ones included, runs at a **checkpoint**:

- the last target of a milestone, where the milestone is the target's id without its last
  part (`M4.3` is in `M4`; `2.1.4` is in `2.1`), so a checkpoint falls wherever the next
  target's milestone differs;
- the last target of the sequence;
- any `autoSequence` entry with `"checkpoint": true`;
- any target the sequence does not list, and any target with no dot in its id.

The agent of a checkpoint is told that the slow gates have not run since the last one, and
that a failure there is still its to fix. The merge prints the gates it deferred and to which
target, and so does the journal.

What it costs. A regression only a slow gate catches is found at the checkpoint, not at the
target that caused it. By then later targets may sit on top of it, and the agent fixing it
did not write it. A slow gate failing at a checkpoint stops the sequence like any other red
gate. Choose fast when the slow gates take many minutes, the targets in a milestone are
small, and an occasional repair at the milestone's end is cheaper than paying those minutes
on every target. Keep full when the slow gates are the ones that catch what matters most,
or when a milestone is long.

Fast mode changes nothing outside the gates: the commit, the merge preconditions and
`phasekit gates`, which still runs the slow gates too, are as they were.

`"strictMcp": true` starts every session with `--strict-mcp-config` and nothing beside it,
so the agent gets no MCP server: neither the project's nor the claude.ai connectors of the
account it runs under. Off by default. Turn it on when the agents only write code: a mail
account or a document store has no business in a run nobody is watching, and every tool
the session is handed is carried by every request it makes.

Two things a new target is told before it starts, both on by default:

- `"skipVerifiedGates"`: when the gates last passed on exactly the tree the target starts
  from, with the same gate list and a clean working tree, the prompt says so. The agent then
  skips the gate run its CHECK FIRST step would make. That run used to cost minutes and
  tokens to re-measure what the merge had just measured. Any change, committed or not,
  brings the run back, and the gates before the commit and before the merge are unchanged.
  The measurement is recorded in `gates-green.json` in the log directory. The `PROMPTS.md`
  that `phasekit init` writes asks for no gate run at the start at all: the plan lint only,
  the tests a change touches while the agent works, and the full gates once, just before
  the commit.
- `"handoff"`: the prompt carries the previous target's final report: its commit, its gate
  results, what it decided and what it noticed. It is capped at 3000 characters. The session
  starts by knowing what just landed instead of exploring the code to find out.

  Why not continue the previous conversation instead? Because a request costs what its
  context costs. A fresh session starts at a few tens of thousands of tokens. A continued
  one starts where the previous target ended, often above a hundred thousand, and every
  request of the new target would carry that.

Set either to `false` to turn it off.

### Lessons: what one agent learns, the next one knows

Every target is a fresh conversation, so whatever an agent learned the hard way died with
it: a flaky test and its exact signature, a tool that behaves unexpectedly, a command that
outlasts the shell. On one measured project the same flaky browser test was rediscovered,
investigated and dismissed in four separate targets.

With `"lessons"` on (the default), every prompt carries a short list of lessons earlier
agents verified, and every agent ends its final message with a block that updates it:

```
LESSONS
ADD: when <condition> | <what happens, and what to do about it> | evidence: <test, command, log line>
CONFIRM L3: <how it saved work in this target>
WRONG L5: <the evidence that it is wrong or out of date>
EDIT L2: when <condition> | <the corrected lesson> | evidence: <...>
```

or the single line `NONE`. phasekit, not the agent, applies it, one operation at a time:

- **Scored.** A lesson starts at 2. Another target that confirms it adds 1, once per target;
  the target that added it cannot vouch for it. `WRONG` takes 2, so one contradiction with
  evidence retires a new lesson, and one several targets confirmed survives a single doubt.
  At 0 a lesson is retired. The same lesson added again by another target counts as a
  confirmation, not a copy.
- **Bounded.** At most `"lessonsMax"` lessons (30) are kept, the weakest retired first, and
  the prompt carries at most `"lessonsMaxChars"` (6000) characters of them, best first:
  every line is read by every request of every target.
- **Evidence and condition required.** An `ADD` without its three parts, or longer than
  200 / 400 / 300 characters, is refused and the refusal is printed. The condition stays:
  a lesson without its "when" becomes a wrong rule.
- **Kept outside the branches.** The store is `lessons.json` in the log directory. It is
  collected after every agent run whatever the outcome, so a target that failed, stopped
  or was thrown away still leaves what it found. Retired lessons are kept with the reason.
- **A hint, never a verdict.** The prompt says that a lesson never replaces running a
  gate or reproducing a failure. The gates decide; phasekit runs them itself before every
  merge in any case.
- **Never in the way.** A store that cannot be read is reported and left untouched, never
  overwritten. Collecting a lesson can fail; it cannot fail a run. Writers take a lock, and
  a file is replaced whole, so a reader never sees half of one. Stop notes and the handoff
  leave the block out, so it never pushes the agent's question out of view.

Why this shape: a model asked to rewrite a growing list summarises it into something
shorter and vaguer, so the list is only ever edited item by item
([Agentic Context Engineering](https://arxiv.org/abs/2510.04618)). Scores that later
agents raise and lower let the list clean itself
([ExpeL](https://arxiv.org/abs/2308.10144)). And agents do write confident, wrong
conclusions and then act on them
([memory confabulation](https://arxiv.org/abs/2605.29463)), which is why evidence is
required, one `WRONG` retires a new lesson, and the gates stay the judge.

`phasekit lessons` lists them. An answer you give to a stop is often a lesson too; record
it with `phasekit lessons add`. `"lessons": false` turns the whole thing off.

### A second opinion, and a second chance: `"review"` and `"fixRounds"`

Two choices, both off by default, because each costs sessions.

**`"review": true`** puts an independent reviewer between a finished target and its merge.
It is a separate session that did not do the work and cannot change anything: it gets file
reads and the git commands that only read (`diff`, `log`, `show`, `status`, `blame`), and
no editing tool, by construction rather than by request. Its only job is to show the work
is wrong: a requirement not met, behaviour that contradicts the plan, tests that do not
test what they claim or were weakened, a regression, a report that claims more than the
commit holds. It must point at a file and line, and it is told that an invented finding
costs a round. It ends with `VERDICT: PASS` or `VERDICT: FAIL`.

```json
"review": true,
"reviewModel": "opus",
"reviewEffort": "high",
"autoSequence": [ "4.1", { "target": "4.2", "review": false } ]
```

An entry's own `"review"` wins over the global one, either way. The gates still run after
a PASS; the review adds to them and never replaces them. A review that ends with no verdict
is said in the journal and the gates decide alone. A reviewer that changed the repository
(it cannot, but it is checked) stops the sequence: its verdict is then worth nothing.
`phasekit review <target>` runs it by hand on a branch as it stands.

**`"fixRounds"`** decides what happens when a target is rejected, by the gates before its
merge or by the reviewer. Empty, the default, means what it always meant: the sequence stops
and waits for a person. Each entry is one more round in the target's **own conversation**,
told exactly what was rejected and why:

```json
"fixRounds": ["same", "opus/xhigh"]
```

`"same"` keeps the target's model and effort; `"opus/xhigh"` (or just `"opus"`) moves up
for that round. So a target written by Sonnet that fails its gates gets one more try on
Sonnet, then one on Opus at extra-high effort, and only then wakes anybody. After a review
rejection the next review sees the findings and the builder's answer, and accepts an answer
backed by evidence; the builder is told it may refute a finding rather than "fix" code that
was right. Every round is told never to weaken a test or a gate. When the rounds run out,
the stop note says how many there were.

Rounds do not apply to a target that ended without finishing (a question, uncommitted
work): those are the stops the arbiter is for.

### Questions answered while you sleep: `"arbiter"`

Most stops are a question, and most questions have a technical answer: which of two readings
of the plan the plan supports, how to measure something, what to do when two requirements
collide over an internal number. On a real 47-task build every question after the first week
was one of those, and the time lost was the hours each one waited for somebody to read it.

**`"arbiter": true`** puts those questions to an independent model before anybody is woken.
It is read-only like the reviewer (file reads, the git commands that only read, nothing that
edits, and a repository that changed while it ran voids its decision). It reads the question,
the task, the plan and the code, and ends with one of two answers:

- `DECISION: ANSWER`, only when the answer is technical, changes nothing a user of the product
  would see, do or be asked, lowers no bar (no test, gate, security or data-safety rule
  weakened to get the task through) and the plan gives it enough to be sure. The answer goes
  to the agent in its own conversation and the target carries on, through the reviewer and
  the gates as usual. A plan amendment is allowed under the same conditions, and the agent is
  told to make it in the plan and the decision log, in the same commit.
- `DECISION: ESCALATE` for everything else, and whenever it is unsure. The sequence stops as
  it always did, and the stop note carries the arbiter's summary: the question, the options,
  its recommendation.

```json
"arbiter": true,
"arbiterModel": "opus",
"arbiterEffort": "high"
```

Once per target: a question that comes back after the answer reaches a person. Every answer
is written to `logs/decisions.md`, the question and the answer side by side, for the owner to
read. One you disagree with is undone with a fix task; a kind of question you want to keep
answering yourself means turning the arbiter off. It also answers a fix round that stops to
ask, which is where requirements tend to collide. Off by default.

#### Waiting for you, then a default: `"escalationTimeoutHours"`

An escalation ends the sequence, and a question asked at ten in the evening then costs the
whole night. With a timeout, the runner waits instead, alive, with the machine kept awake:

```json
"escalationTimeoutHours": 6
```

It writes the question, the arbiter's view and the deadline to `auto-waiting.txt`, and sends a
notice (to your phone too, with `"notifyUrl"`). Answer with the usual command,
`phasekit reply <target> -Text "..."`: the answer is handed to the waiting runner, which sends it
in the same conversation and carries on. If nobody answers by the deadline, the arbiter's
recommendation is applied: the agent is told to take the option it recommends and to say in
its report and commit that it was a default, and `decisions.md` records it as "Applied by
default", for you to review and undo with a fix task if you disagree. A task whose title says
**DECISION GATE** is never decided by default: it waits the same hours for your answer, then
stops as before. 0, the default, stops at once.

### Models from Google Antigravity: `"agy:<model>"`

Any model can also be one of Google Antigravity's, run through its CLI (`agy`) under the
Antigravity account's own plan quota, separate from Claude's. Write it as `agy:` and the
model's identifier, as `agy models` lists them:

```json
"model": "opus",
"reviewModel": "agy:gemini-4-hydrogen-high",
"fixRounds": ["same", "agy:claude-opus-5-5-high"],
"autoSequence": [ "1.1", { "target": "1.2", "model": "agy:gemini-3.8-flash-medium" } ]
```

That reads: tasks on Claude Opus through Claude Code; the reviewer is Gemini, a different
family from the builder, which is what an adversarial review wants; a rejected task gets
one more round on its own model, then one on Opus through Antigravity's quota; task 1.2,
mechanical, runs on Gemini Flash. The identifiers carry their effort (`-low`, `-medium`,
`-high`, `-xhigh`), so `effort` does not apply to them. Antigravity offers Gemini
(Argon, Hydrogen, Flash, Orchestrator), Claude and GPT-OSS models, depending on the plan;
its quotas are two pools, Gemini models and "Claude and GPT models", each with a weekly
and a five-hour limit.

Setup, once: install the CLI (`irm https://antigravity.google/cli/install.ps1 | iex` on
Windows; [other systems](https://antigravity.google/docs/getting-started?tab=cli)), run
`agy` once to sign in, and `agy models` to see your identifiers. `phasekit lint` refuses a
plan that names an `agy:` model when the CLI is not installed.

What phasekit does, measured against agy 1.5.9:

- **The same loop.** A target on Antigravity is run, resumed (`--conversation`), verified,
  reviewed and merged like any other; its log reads the same in `phasekit logs`, its last
  words reach stop notes and the handoff, its LESSONS block is collected.
- **No paid credits by surprise.** Every session is started with `useG1Credits` off, so a
  spent plan quota waits for its refresh instead of drawing on purchased AI credits.
  `"agyCredits": true` allows them.
- **A read-only reviewer that really is.** A headless agy run with no approvals still
  writes files (measured), so the Antigravity reviewer (and arbiter) runs in plan mode,
  which changes nothing in the project, with the diff handed to it in the prompt and only
  the git commands that read allowed (`diff`, `log`, `show`, `status`, `blame`, `ls-files`,
  `rev-parse`, `merge-base`, `cat-file`, alone or chained with `;` or `&&`; no pipe, no
  redirection, nothing else). phasekit still checks the tree afterwards.
- **A refused command is not the end of a review.** agy 1.5.11 refuses any other command,
  and a refusal ends the run with an empty answer. Both the reviewer and the arbiter are
  told the rule up front, and one that is refused anyway is resumed once, in the same
  conversation, told what was refused and to finish; the log and the journal say so. A
  second refusal leaves the review INCONCLUSIVE (the gates decide alone) and the question
  with a person.
- **Changing CLI between rounds.** A conversation cannot move between Claude Code and
  Antigravity, so a fix round on the other CLI starts a fresh session over the branch,
  told what was rejected.
- **A spent quota is a wait.** When agy reports one (`RESOURCE_EXHAUSTED`, "quota"), the
  run waits and resumes the same conversation. agy announces no reset time, so the wait is
  `waitMinutes`, repeated up to `maxRetries`; for a weekly limit raise those, or let the
  sequence stop.

`phasekit spend` counts Antigravity's usage too (each response's own token count). The
forecast's allowance model and `phasekit account` are Claude's only.

### Many models, one plan: tiers, the right model per task, and a second quota

With Claude and Antigravity both available there are a dozen models to choose from. You
can choose for each task yourself (`"model"` on its entry), or let phasekit choose from
the plan, using a model per **tier** that you set once:

```json
"autoTier": true,
"tiers": {
  "mechanical": "agy:gemini-3.8-flash-medium",
  "standard":   "opus/medium",
  "hard":       "opus/xhigh"
},
"review": true,
"reviewModel": ["agy:gemini-4-hydrogen-high"],
"fixRounds": ["same", "opus/xhigh"],
"limitFallback": ["agy:claude-opus-5-5-high", "agy:gemini-4-argon-high"]
```

- **Tiers.** A task is *mechanical*, *standard* or *hard*. An entry can name its tier
  (`{ "target": "4.2", "tier": "hard" }`); with `"autoTier": true` phasekit reads it from the
  task's plan section: two or more signs of a hard problem (a race, an invariant, a
  migration, security, performance, data loss...) or more than 900 words make it hard;
  signs of mechanical work (docs, README, screenshots, renames, version bumps) with no hard
  sign and under 500 words make it mechanical; the rest is standard. Deliberately plain,
  so it can explain itself: **`phasekit models`** prints every target's model and effort
  and why. An entry's own `"model"` always wins, and its `"effort"` applies on top. Without
  `"tiers"`, mechanical is sonnet/medium, standard the configured model, hard the
  configured model at xhigh. Routing up front and escalating on failure (`fixRounds`) is
  the combination the routing literature finds best.
- **Several reviewers.** `"reviewModel"` takes a list. Each reviews on its own; one
  rejection sends the work back, with every rejecting reviewer's findings, named. A
  reviewer of another family than the builder is the cheapest gain: judges tend to favour
  output like their own, and different families share fewer blind spots, though not none.
- **A second quota instead of a wait.** `"limitFallback"`: when the target's model runs out
  of allowance in the middle of the task, `phasekit auto` hands it, in a fresh session over
  the branch, to the next model in the list instead of waiting for the reset. Antigravity
  carries Claude models too, under its own quota, so `"agy:claude-opus-5-5-high"` continues
  with the same family. When the list runs out, the last one waits, as before. With
  `"switchAccounts": true` and more than one Claude account on the machine, the other
  accounts come first: the same conversation carries on under one that is not spent, and
  the fallback is used only once every account is
  ([details](docs/troubleshooting.md#switching-account-instead-of-waiting)). A fallback
  whose CLI has lost its login (agy asking for a new Google login) is skipped for the rest
  of the run, with one line in the journal and a notice that says how to log in; the next
  one carries on, or, with none left, the target goes back to Claude and waits for its
  reset. A wait ends early, within a minute, when an account becomes usable again
  ([details](docs/troubleshooting.md#a-fallback-whose-login-is-gone)).

What phasekit tells each family, from their own vendors' guidance and the measured
differences between them:

- **Project instructions reach both.** Claude Code loads `CLAUDE.md`; Antigravity loads
  `AGENTS.md` and `GEMINI.md`, not `CLAUDE.md`. The prompt names the files the CLI running it
  will not load, so a project written for one is not invisible to the other.
- **Gemini** gets a short working discipline: stay in scope, look up an API's real signature
  before calling it, fix the cause, claim a check only after running it. Those are the
  failure modes reported for Gemini agents (scope creep, guessed signatures, surface
  fixes), and Google's guidance is concise, direct instructions. Its thinking level is
  part of the model id: medium is Google's default for agentic coding, high for the hardest
  tasks, and higher levels also make it call more tools.
- **Claude** is told that its context is compacted automatically, so it does not cut work
  short to save it, which is Anthropic's guidance for harnesses that compact.

Where each tends to fit, as the published comparisons stand in November 2026: Claude Opus
leads on terminal-based agentic coding and on full coding-agent benchmarks; Gemini models
are close on code, cheaper, with very long context. So: Claude for the hard tasks, Gemini
Flash for mechanical ones, a Gemini reviewer for Claude's work, and the other quota as the
fallback. Measure on your own plan: `phasekit spend` shows what each target cost and the
stop notes show what failed.

`workingDir` is where the agent is launched; `codeDir` is the git repository that receives
the branch and the commits. They differ when the plan lives in a separate notes repo — set
`workingDir` to their common parent so the agent can see both.

Every relative path is resolved against the config file, never against the shell's current
directory, so the same command means the same thing wherever you type it.

## What a target costs, and why it is not the clock

Wall clock is what the dashboard answers. On a subscription it is the wrong question:
two targets that each took an afternoon can differ tenfold in what they spent.

The reason is that **a request costs what its context carries**, and a session's context
only grows. Measured over one real cycle, a typical target ran 60–120 requests and peaked
around 250k tokens of context. One target ran 374 requests and climbed to 542k, spending
its last 174 requests above 460k — and cost eight times the typical one. Nothing in that
tail was harder than the work at the start. It was the same work, carrying every earlier
turn again.

```
$ phasekit spend

  target   attempts  requests   peak ctx    weighted
  H.5             1        95       293k        2.5M
  B.1             1       162       313k        4.1M
  B.2             1       374       543k       16.4M
```

`weighted` is one number in units of a full-price input token — a cached read counts a
tenth, writing the cache a quarter more, output five. Only the ratios are real; the
number exists to put two targets next to each other honestly.

Two things keep that curve flat, and both are on by default:

- **`autoCompact`** (default `400000`) is passed to every session, resumes included, and
  caps the conversation instead of leaving the ceiling to the CLI. The context then
  sawtooths under the ceiling rather than climbing past half a million. 400k leaves room
  for a port-sized reading set, which 150k did not, stays below half of a 1M window, and on
  a 200K model the CLI caps it to the window by itself. Claude Code 2.1.334 moved its own
  setting to the same place (near 400K on most 1M models, `-p` runs included, rolled out
  gradually); phasekit still passes the value, so the ceiling does not depend on the CLI's
  version or on that rollout.
- **`{{SECTION}}` in a prompt block** is replaced with that target's own section of the
  plan. A prompt that says "read PLAN.md" costs about 16k tokens on a real plan — and
  unlike a one-off cost it is then re-read by every request the session goes on to make.
  Quote the section; leave the file for the rare task that needs its neighbours.

A target that peaks far above the ceiling either ran before it existed or is a task that
was planned too large. The second is a planning finding, not a runner bug: 374 requests
is not one unit of work.

### The whole run in figures: `phasekit stats`

`spend` puts targets next to each other; `stats` adds everything up. It is read back from
the phase, review and arbiter logs and from the merge commits, so it is right about a run
this process never saw, one that died, and one carried on by hand:

```
$ phasekit stats

  progress  8 of 32 targets done, 1 started, 23 queued
  time      elapsed 2h 18m (02/12 16:30 - 02/12 18:48)
            on targets 2h 18m: agent 2h 3m (2h 2m active), review 13m, arbiter --, gates, merge and waits 2m
            between targets <1m (stops, pauses, answers, a machine off)
            a done target takes 10m typically (median), 25m at most (0.3)
  tokens    75.9M in 535 requests: 1M new input, 72.5M cache read (96%), 1.6M cache write, 750k output
            agent 69.8M, review 6.1M, arbiter 0
            ~$33.65 at API prices (agent $33.65; review not priced (Antigravity)); ~$4.21 per done target
  code      8 merge(s): 8 commit(s), 61 file change(s), +11,013 -33 lines
  quality   8 of 8 reviewed targets passed on the first round (100%), 0 more review round(s)
            0 restart(s), 0 arbiter call(s), 10 lesson(s) kept
  NOTE      every review passed on the first round. A reviewer that never objects may be too ...

  target   state       time   agent  review tries reviews   tokens     API $  lines
  0.1      done          3m      2m      1m     1       1     921k     $0.81  +113 -2
  ...
```

- **tokens** counts every token the model processed, by kind. Cache reads are most of it and
  the cheapest: the API price and `spend`'s weighted number are the figures to compare cost.
- **time** splits each target from its first run to its merge into the agent (with the
  minutes it was actually active), the review, the arbiter and the rest: gates, merge and
  waits for a usage limit. *Between targets* is what the sequence spent not working on any.
- **quality** is how the reviews went. When every review over five or more targets passed on
  the first round it says so: a reviewer that never objects may be too lenient, and a
  `"pauseAfter"` is the place for a person to look.

`-Json` prints the same figures for another tool, and `-Targets` narrows them. When a
sequence completes, the report is printed, `stats.json` and `stats.txt` are saved in the log
folder, and the one-line summary goes into the journal and the completion notice. Python
version only.

## What makes it work

**One commit per task.** A phase you dislike is one `git branch -D` away. A task you
dislike is one `git revert` away. Without this the only available verdict on an hour of
agent work is "keep all of it" or "throw all of it away".

**Every phase verifies the previous one.** Not by reading the ledger — by running the
gates and grepping for the consequences. A ticked box with no commit behind it is the
single most expensive failure in this workflow, because every later phase compounds it.
`phasekit status` prints the ledger next to the git log for exactly this reason.

**Waiting is not failing.** When the subscription allowance runs out, `claude -p` exits
with an error — it does not wait and resume by itself. `phasekit` reads the reset time out
of the message and sleeps until it, then resumes the *same* conversation, so the agent
carries on from the task it was on rather than restarting the phase. A run in that wait
has no `claude` process and a log that stopped growing; it is alive, and it is the single
most common thing to mistake for a crash.

**A transcript is not where the progress is.** The branch, the commits and the ledger are,
which is why a conversation that outgrows its context window can simply be abandoned and
the same target picked up in a fresh one. Every other design here follows from that: one
commit per task, a ledger checked against the git log, and gates that re-establish the
truth from the repository rather than from anybody's memory of it.

**What one agent learns, the next one knows.** A trap one target paid for is written down
with its evidence and handed to every later target, scored by the ones it helped and
retired by the one it misled. A lesson is a hint; the gates are the verdict.

**Stopping is a success.** An agent that stops to say "this task's premise is false" has
done the most valuable thing it can do. The runner shows the log tail when a run ends
non-zero, because a stop-to-ask and a crash look identical from the outside, and answering
costs one turn while restarting the phase costs the whole baseline.

## Driving phasekit from a conversation

phasekit is a command-line tool, but you do not have to be the one typing the commands. A
way of working that suits people who are not full-time developers, and saves time for
those who are:

1. **Open the project in your editor** (VS Code, for example) with a coding assistant in a
   side panel, such as Claude Code, an interactive session, separate from the headless ones
   phasekit runs.
2. **Talk to the assistant in your own words, in your own language**, and let it operate
   phasekit for you: "is everything going well?", "how much quota is left?", "add this
   feature to the plan", "the run stopped, why?". It runs `phasekit dashboard`,
   `forecast`, `status`, `lint` and `logs`, reads the stop note and the logs, and answers
   in plain language.
3. **Let it prepare changes, and decide them yourself.** A plan amendment is drafted on a
   side branch or in a git worktree, never in the working tree a run is using, checked with
   `phasekit lint`, and merged only between runs. A lesson that proved wrong is retired
   with `phasekit lessons drop`. Switching accounts, re-targeting a run to the quota that
   is left, scheduling what must happen after a sequence ends: you say what you want, it
   does the typing and checks the result.
4. **Leave the long part to phasekit.** The sequence runs headless, overnight if need be;
   the conversation is where you come back to see what happened and decide what is next.

Two rules keep the two from stepping on each other: the assistant never touches the working
tree while a run is going (an untracked file changes `git status`, and a review that sees
the repository change stops the sequence), and it never commits, pushes or publishes
without being asked. Everything the run needs from you (accounts, quota, reboots, the
inputs of decision gates, what gets published at the end) is best settled at the start,
which is what `phasekit draft` asks about.

## Sources: why it is built this way

Most of phasekit came from running it and fixing what broke. These are the published
sources that reached the same conclusions, or that shaped a later change, so that "why is
it done like this?" has an answer you can check.

- **A fresh session per unit of work, oriented by notes and git, verified at the start.**
  Anthropic, [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)
  (2025): each session reads a progress file and the git log, checks the app still works,
  does one feature, tests it and ends with a commit. Here: one target per conversation,
  the handoff, CHECK FIRST, one commit per task.
- **Compaction, structured notes kept outside the context window.** Anthropic,
  [Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)
  (2025). Here: `autoCompact`, the handoff, the lessons store.
- **Instructions are context, not enforcement.** Claude Code documentation,
  [How Claude remembers your project](https://code.claude.com/docs/en/memory): to guarantee
  something happens, do not rely on a line in a prompt. Here: the gates are run by
  phasekit itself before every merge, whatever the agent reported.
- **Edit a growing list item by item, never rewrite it whole.** Zhang et al.,
  [Agentic Context Engineering](https://arxiv.org/abs/2510.04618) (2025), on "context
  collapse". Here: the LESSONS operations.
- **Let later experience raise and lower what was learned.** Zhao et al.,
  [ExpeL: LLM Agents Are Experiential Learners](https://arxiv.org/abs/2308.10144) (AAAI
  2024), with its ADD / EDIT / UPVOTE / DOWNVOTE insight list. Here: lesson scores.
- **Agents write confident, wrong conclusions and then act on them.**
  [Honest Lying: memory confabulation in reflexive agents](https://arxiv.org/abs/2605.29463)
  (2026), and the survey [Memory for Autonomous LLM Agents](https://arxiv.org/abs/2603.07670)
  (2026), which proposes requiring evidence for every reflection. Here: evidence is
  mandatory, a target cannot confirm its own lesson, one contradiction retires a new one,
  and a lesson never overrides a gate.
- **Fresh context every iteration beats one long conversation.** Geoffrey Huntley's
  [Ralph loop](https://ghuntley.com/ralph/), the simplest form of the idea:
  `while :; do cat PROMPT.md | claude; done`. phasekit is the same loop with a plan,
  branches, gates, limit handling and a verdict on every iteration.
- **Route by difficulty, escalate on failure.** Moslem & Kelleher,
  [Dynamic model routing and cascading for efficient LLM inference](https://arxiv.org/abs/2603.04445)
  (2026): cascade routing beats routing or cascading alone, and quality estimation is the
  key factor. Here: tiers (routing) plus fixRounds (escalation), and a classifier that says
  why it chose. Agent-level results: [AgentRouter](https://arxiv.org/abs/2609.22951) (2026).
- **A reviewer of another family.** Judges favour outputs like their own
  ([Wataoka et al.](https://arxiv.org/abs/2410.21819), [arXiv 2604.22891](https://arxiv.org/abs/2604.22891));
  a verifier from a different family catches inconsistencies the same model misses
  ([arXiv 2604.21282](https://arxiv.org/abs/2604.21282)); but different providers still fail
  together more than chance ([arXiv 2609.03422](https://arxiv.org/abs/2609.03422)), and most
  shared failures trace back to the specification ([N-version programming with coding agents](https://arxiv.org/abs/2606.20158)).
  Here: reviewModel takes several, of any family, and the plan stays the first defence.
- **What each CLI loads, and how to prompt each family.** Antigravity's
  [rules](https://antigravity.google/docs/rules/) and [CLI best practices](https://antigravity.google/docs/cli/best-practices/)
  (AGENTS.md / GEMINI.md, verification, plan then execute); Google's
  [Gemini 3 developer guide](https://ai.google.dev/gemini-api/docs/gemini-3) and
  [what's new in Gemini 3.5](https://ai.google.dev/gemini-api/docs/whats-new-gemini-3.5)
  (concise prompts, thinking levels, more tool calls at higher levels); Anthropic's
  [prompting best practices](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices)
  (state in git and structured files, verification tools, say when context is compacted).
  Measured behaviour of Gemini and Claude agents: [DataCamp](https://www.datacamp.com/blog/gemini-cli-vs-claude-code)
  and [index.dev](https://www.index.dev/blog/gemini-pro-vs-claude-for-coding) comparisons;
  benchmarks of [Gemini 4 Argon vs Claude Opus 5.5](https://www.datacamp.com/blog/gemini-4-argon-vs-claude-opus-5-5)
  and [Gemini 4 Carbon vs Claude Opus 5.5](https://www.lindy.ai/blog/gemini-4-carbon-vs-claude-opus-5-5),
  whose small gaps come from different harnesses and deserve caution.

## Related projects

Others solve the same problem differently, and two of phasekit's options come from them.

- [claude-autopilot](https://github.com/Timothy1102/claude-autopilot): plan once, then one
  verified commit per task overnight in a worktree. Its optional reviewer session per task
  and its escalation of a failing task to a stronger model are where `"review"` and
  `"fixRounds"` come from, and its planning session, which asks each question with a
  recommended answer, is the model for `phasekit draft`.
- [harnessd](https://github.com/samhagman/harnessd): builder and evaluator negotiate a
  contract per work packet before any code, and a read-only adversarial evaluator tries to
  disprove the builder's claims, which is the stance phasekit's reviewer takes.
- [continuous-claude](https://github.com/AnandChowdhary/continuous-claude): a loop that
  opens a pull request per iteration, waits for CI and merges.
- [GitHub Spec Kit](https://github.com/github/spec-kit): turns a specification into a plan
  and a task list for any coding agent. A good way to write the plan phasekit then runs.

## Documentation

- [docs/method.md](docs/method.md) — why the plan is shaped this way
- [docs/writing-a-plan.md](docs/writing-a-plan.md) — how to write tasks an agent can execute
- [docs/troubleshooting.md](docs/troubleshooting.md) — the failure modes, and what they look like
- [docs/legacy-pwsh.md](docs/legacy-pwsh.md) — the PowerShell version, legacy since 2.0.0
- [docs/self-port/](docs/self-port/README.md) — the plan phasekit ran unattended to rewrite itself in Python
- [CHANGELOG.md](CHANGELOG.md) — what each version added

## Licence

[Apache License 2.0](LICENSE).

# The phasekit guide

Everything the [README](../README.md) leaves out: writing and checking the plan, running a
sequence unattended, following it, and what it costs. Configuration keys are in
[configuration.md](configuration.md).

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
([why](writing-a-plan.md#write-it-in-english)). Strings a user of your product will
see stay in their language, quoted verbatim.

### A plan from an audit: `phasekit draft -File`

When the work is a verified report (an audit, a review, blindjury's `FINAL.md`) that ends with
an index of its issues, one line each,

```text
ISSUE | SE-01 | P0 | strategia-esame
```

`phasekit draft -File FINAL.md` writes the plan from it unattended: one headless session
(`opus` at `xhigh`; `-Model` and `-Effort` change them) extends `PLAN.md`, the ledger,
`autoSequence` and, where a task needs it, `PROMPTS.md` and `AGENT-RULES.md`. Then phasekit
checks what it wrote:

- every issue to cover is quoted by ID in a task, or in a list titled "Not planned";
- `phasekit lint` finds no error;
- no file but those four changed, nothing was committed, and no ticked ledger row was lost.

When a check fails, the same conversation is told what is wrong and fixes it, three rounds at
most. Nothing is committed: phasekit prints the `git add` to run once you have read the plan.
`-Issues "SE-01,SE-02"` covers only those IDs, and a place of the index's last column
(`-Issues strategia-esame`) takes every issue there, so one report can be planned into several
projects. blindjury's `issues.json` works as `-File` too, and a report with no index works
with `-Issues`. `-Text "…"` adds instructions of your own, `-DryRun` prints the prompt. The
tree must be clean apart from those four files, so that what the session changed can be told
apart.

**`phasekit lint`** checks the plan with no model involved, for the mistakes that otherwise
surface hours into an unattended night: a ledger row with no task section, a task with no
ledger row or no "Done when", two sections under the same `### <id>` heading (only the
first is ever read), a target listed twice or unknown to the plan, an unticked task the
sequence never reaches, the template's placeholder gate. It warns about every name or path
a task cites after `Reference:` that the code does not have
([how](writing-a-plan.md#cite-what-the-task-builds-on)), and about a task still to do whose
**Change** lets the agent give up ("after 3 rounds", "stop and report") while its **Done when**
does not say what happens then (English plans only). Otherwise it reads only the markers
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
- phasekit is not running as root on Linux or macOS while sessions run in
  `bypassPermissions` (a warning: Claude Code refuses that mode as root, outside a sandbox it
  recognises);
- no two account directories hold the same Claude login (a warning: they share one
  allowance, so switching between them gains nothing);
- every `agy:<model>` is in the list `agy models` prints for this account, and agy's Google
  login still holds (read from agy's own log of that same free call; a warning, or an error
  when agy is all `limitFallback` has; the fix is `agy` in a terminal, then log in);
- every gate's `cwd` exists, the plan lints, and the git tree is clean (a dirty tree is a
  warning: `auto` resumes uncommitted work, and refuses a dirty tree where it has to);
- no PowerShell profile defines a `phasekit` function or alias (a warning, `doctor` only:
  in an interactive pwsh that name then runs whatever the profile points at, typically an
  old checkout's PowerShell `phasekit.ps1`, not this install; the gates run `pwsh -NoProfile` and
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

`-Push` runs `git push` on main after every merge (and in the notes repository, when the ledger lives in one
with an upstream). Nobody is there to type a password, so git runs with its terminal prompt and
the credential manager's window turned off: set up the login once by hand (an SSH key with an
agent, or a credential helper that has already stored the token) and run one `git push` before
leaving. A push the remote refuses, or one with no login, stops the sequence at once; a network
failure is tried again three times; a push still running after 30 minutes is stopped.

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
last target of the sequence it does nothing, because the sequence is complete. The archived
PowerShell version ignores the key.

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

keeps the machine from going to sleep on its own while `phasekit auto` (or `run`, `review`)
runs, and lets it go when the process ends: Windows' `SetThreadExecutionState`, `caffeinate`
on macOS, `systemd-inhibit` on Linux. Without it a run holds nothing, but a wait always holds
the machine awake, set or not: a usage-limit wait, and the wait for your answer under
`escalationTimeoutHours`. Only idle sleep is held off; closing the lid or choosing Sleep
still works, so leave a laptop on its charger. And whether or not it is set, a gate that
failed while the machine was asleep for half a minute or more is run again, up to three
times, without touching its `retries` and without a fix round; the output says so on a
`SLEPT` line. Sleep is read from the system's own clocks (one that stops while the machine
sleeps, one that does not), so a clock set by hand does not count; the stall guard and the
loop guard leave the same sleep out of the time they measure.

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
  allowance 5h 73% used, resets 01:40   week 78% used, resets Wed 03/09 12:00   (estimated, account in use)
  since     29/08 21:59   (3d 15h elapsed)

  accounts * ada@example.com  5h   ████░░░░░░  41%  resets 15:10
                              week ██████░░░░  62%  resets Wed 12:00   read 13:52
             bob@example.com  5h   ██████████ 100%  resets 19:42
                              week █████████░  91%  resets Fri 03:00   read Mon 14:42, old: may be higher now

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
window's share, when it resets, and when it was read. A run reads only the account it uses, so
what you spend on another one yourself does not show until that one is read again: past 15
minutes a reading is marked `old: may be higher now`, and `phasekit account -Live` reads them
all. **allowance** is phasekit's estimate for the account in use: the last of those statements
in this project's logs and the tokens spent since.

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
- **When the work can go elsewhere.** The size of a window is measured from every account's
  logs together; how full it is, from the account in use. With `limitFallback` set, a spent Claude allowance hands the
  target to the fallback instead of stopping it, so the walk waits for no reset, and the
  allowance line says so. Once a run has found every model of the list spent, the walk waits
  for Claude's resets until the first of them is back, and the line says until when; with
  every Claude account spent too, it starts when the first of all these is back. With
  `switchAccounts` and another account free now, the walk starts on an empty allowance.

It assumes the machine stays on and no stop waits for a person: the pace so far, above, is
the reading that includes those.

```powershell
phasekit forecast           # the date, the range and how full each window is
phasekit forecast -Json     # the same as JSON, local ISO times, for another tool to read
```

The logs are parsed once and cached in `usage-cache.json` in the log directory, keyed by
each file's name, size and write time, so only the log being written is read again.

A run writes the Antigravity models it finds spent, and until when, in `auto-quota-spent.json`
in the log directory. Only the forecast reads it: a run always tries the model again.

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

## Platforms


Running phases, verifying, merging, waiting out usage limits, detaching and following
logs work the same everywhere. Two things are the operating system's to provide, and
phasekit uses whatever is there:

| | Windows | macOS | Linux |
|---|---|---|---|
| Keep the machine awake during a wait (always) and a run (with `keepAwake`) | `SetThreadExecutionState` | `caffeinate -s` | `systemd-inhibit` |
| Notify when a sequence ends or stops | sound + tray balloon | `afplay` + `osascript` | terminal bell + `notify-send` |

Neither is required. If the mechanism is missing, phasekit says so once and carries on —
a machine with no notification daemon must not take a run down, and a run that cannot
prevent sleep is still a run. The terminal bell is the fallback everywhere, which is
also the one that survives ssh.

The whole test suite runs on all three, on every push ([CI](https://github.com/RobertoReale/phasekit/actions/workflows/tests.yml)).
The behaviour contract (`tests/contract`, pytest through `uv`) drives `phasekit` end to end
against a fake `claude` and a fake `agy` (`tests/fakes`), so reviews, fix rounds, lessons and
the plan check are exercised on each platform without an account. A check of the package runs
on all three as well: the wheel built from the commit, installed in a clean venv, runs
`phasekit version`, `phasekit init` and `phasekit lint` (`tools/wheel-smoke.py`).
[tests/README.md](../tests/README.md) describes the fakes and the contract.

`python -m phasekit.resilience resume-at-logon` registers a task that resumes a sequence after
a reboot: a Task Scheduler task on Windows, a launchd agent on macOS, a systemd user unit on
Linux. `python -m phasekit.resilience watchdog` registers a **Windows** Task Scheduler task;
elsewhere it refuses and prints the cron line to set up by hand. Both take a `-DryRun` that
prints what would be registered.

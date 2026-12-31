# Troubleshooting

Every entry here is a failure that has actually happened. Most of them are quiet — they
produce no error message at all, which is what makes them expensive.

## The run stopped and I can't tell whether it failed or asked me something

They look identical from outside: non-zero exit, no more output. `phasekit` prints the
last 40 lines of the log for exactly this reason.

Read the tail. An agent that stopped to ask ends with a paragraph addressed to you; a
crash ends with a stack trace or a truncated tool call.

- It asked a question → `phasekit reply <phase> -File answer.txt`. This resumes the same
  conversation, so the baseline it already ran is not repeated.
- It crashed or was killed → `phasekit continue <phase>`.

Write long answers into a file rather than `-Text`. Shell quoting mangles multi-line text,
and you will want to edit the answer twice before sending it.

## My answer went somewhere else entirely — the agent never saw it

The classic silent failure. `claude -c` means *the most recent conversation in this
directory*. If you have an interactive Claude Code session open in the same folder, that
one is more recent than the headless run, and `-c` resumes **it**. Your answer lands in a
different conversation, no error is printed anywhere, and the headless run stays stopped.

`phasekit` avoids this by capturing the session id from the stream and writing it to
`.phasekit/logs/phase-<n>.session`, then always resuming with `--resume <id>`.

To confirm which conversation a run is in, look at the `init` line at the top of the log:

```
18:35:29  session 2088965d-085f-4646-830f-72c50f5b9638  cwd C:\...\my-project
```

If you ever see `No pinned session id — falling back to -c`, stop and pass `-Session <id>`
explicitly instead.

## `No conversation found with session ID`

The log says exactly that and nothing else, and the run it describes lasted under a second.
The id in the message is the one pinned in `.phasekit/logs/phase-<n>.session`, and it looks
perfectly valid, because it is — just not reachable from here.

`auto` handles this one itself. It recognises the sentence, drops the pin rather than
retrying an id that cannot come back, and judges the target on what is committed to its
branch — which, for a session lost after its work landed, is everything. You will see it in
the journal:

```
  | 23:22:28  G.10 : pinned session gone - judging the branch instead
```

There are two reasons it happens, and the difference matters only if it keeps happening.

**A different config directory.** Claude Code keeps its conversations inside the directory
`CLAUDE_CONFIG_DIR` selects. Point that variable somewhere else — the usual reason is a
second account, work and personal on one machine — and you get a different credential store
*and* a different set of transcripts. The pinned id belongs to the directory that created
it. So the rule is: switch accounts between targets, never during one. A target that is
running, or stopped waiting for an answer, is holding a conversation only one config
directory can reach.

**The transcript is there and still will not open.** The `.jsonl` sits in the config
directory under the right project, and every resume of it fails the same way regardless.
Nothing recovers that conversation; do not spend the evening trying, as the pinned id is
the only thing lost.

Either way the remedy is the same and phasekit has already applied it: the session's
context is gone, the work is not. The branch, the commits and the ledger are where progress
lives, which is the whole reason they are. What a fresh conversation costs is the reading
it has to redo, not the work.

If the target had *uncommitted* work on disk when the session was lost, that is the one
case still needing a person: there is no conversation left to tell to commit it, so `auto`
stops with the tree dirty and says so. Read the diff, finish it, tick the ledger.

## The run died and there was no error

First rule out the boring explanation: **a run waiting out a usage limit looks exactly
like a dead one.** No `claude` process, a log that stopped growing, work sitting
uncommitted mid-task. See [Usage limits](#usage-limits) below. The runner's own window is
the tell — it says what it is waiting for and until when.

If it really did die, it is almost always one of three things:

**You pressed Ctrl+C.** The `claude` process is a child of the shell that launched it.

**You closed the terminal.** Same reason.

**You killed the parent.** Killing the launcher kills the run it started, even if the run
itself was healthy.

Use `-Detach` for anything long:

```powershell
phasekit run 3 -Detach
phasekit logs -Follow
```

The run then lives in its own process, and closing the window it was launched from does
nothing to it. To check whether it is alive: `phasekit status` reports running `claude`
processes.

**Ask the dashboard, which does not guess.** Everything else on it is inferred from files
that outlive the process that wrote them, so a sequence killed an hour ago and one merely
between targets draw identically. The `runner` line is the exception — the runner records
which process it is, so the answer is a fact rather than an inference:

```
  runner    process 36108, since 03/09 18:12
  runner    no process — the runner was killed on H.5, it did not stop
```

The second line is the one worth waiting for. A killed run writes no `auto-stopped.txt`
and sounds no notice, because the process that would have done both is the one that died —
this line is the only place it is ever said.

## `Stream was not readable`, or another error in the middle of a run

Until 1.16 this was a stop: `A.1 stopped mid-run on an error: Stream was not readable.` It
happened three times in one week, and each time the conversation and the branch were intact
and `phasekit continue` carried on. The cause was in PowerShell: `Add-Content`, which wrote each
line of the agent's output to the log, throws exactly that when another process holds the log
at the wrong moment (PowerShell issue 27947). The log is now written without `Add-Content`, so
a reader of the log no longer stops anything.

Any other error the runner meets while the agent is working is handled the same way now:

- **The agent is stopped.** PowerShell leaves the CLI running when the pipeline reading it
  fails; the runner stops its whole process tree, so nothing goes on writing to the branch.
- **The whole error is written down**: in the log of that attempt, as `[phasekit]` notes
  under `The run stopped on an error: ...`, and in the journal, under the line that says what
  the runner does next. It is the exception with its stack, then `where in phasekit:` and the
  script's own stack.
- **The same conversation is resumed**, after 30 seconds, and after 2 minutes the second time.
  If a fix round, a hand-over to a fallback model or a usage-limit wait was under way, it
  carries on from there.
- **A third error on the same target is the stop**, with the note above and the whole error in
  `auto-stopped.txt` under `--- the error, in full ---`. Read it, remove the cause, then
  `phasekit resume`: nothing of the target is lost.

Two failures keep their own stop, and are not resumed: a run that could not start (`A.1 could
not start: ...`, usually a tree left dirty by the target before; see
[`run` refuses because the tree is dirty](#run-refuses-because-the-tree-is-dirty)), and a runner
that can no longer start native commands, which the watchdog cures with a fresh runner.

## The context window filled up

The log ends with something like `prompt is too long: 214431 tokens > 200000 maximum`, or
`input length and max_tokens exceed context limit`, or a failed compaction.

This is handled, and it is handled differently from the other two recoverable endings:
phasekit starts a **fresh** conversation on the same target rather than resuming the one
that overflowed. Resuming would replay the transcript that was too long in the first
place, fail again on the first turn, and burn a retry doing it. The new conversation gets
the continue prompt, which re-establishes what landed from the gates, `git status` and the
git log — safe precisely because the progress is in the branch, the commits and the
ledger, and never in the transcript.

You will see it in the log:

```
[phasekit] Context window full. Picking the same target up in a fresh conversation
(restart 1 of 2) - the branch, the commits and the ledger carry what was done.
```

If it happens twice on the same target, phasekit stops and asks for you. A third restart
would be a loop spending the whole allowance re-reading the same plan, and that is the
plan's problem, not the runner's: the target is too big, or it is asking the agent to read
more than it needs. Split it. `"usageLimit": { "maxContextRestarts": 2 }` sets the count if
you disagree.

One thing it deliberately does **not** do: treat the agent's own words as the signal. An
agent that writes "my context is getting long" is describing its situation, not ending,
and restarting a session that was still working is worse than the problem. Only the
runtime's own error counts.

## The agent is compacted again and again and writes nothing

`phasekit status` shows a target with many compactions, the dashboard says `looping`, or the
journal has lines like:

```
A.1 : Loop guard: A.1 was compacted twice in a row with no change to the files (pair 1 of 3).
Resuming the same conversation with a nudge to write code now, its context ceiling raised to 600000.
```

That is the loop guard at work. A compaction keeps little: at most five recent files, and a
file over 5,000 tokens only as a path. An agent that needs several large sources reads them
again, fills the window again and is compacted again, without ever being silent, so the stall
guard never sees it. At each compaction phasekit notes HEAD, `git status`, and the size and
time of every changed or untracked file; two in a row with
no change stop the agent and resume it with a nudge and a 1.5 times higher ceiling (at most
900k). The third such pair starts a fresh conversation handed the target's notes file,
counted against `maxContextRestarts`; with none left, the run stops and says so.
`"noProgressMinutes"` (120 by default; 0 turns it off) does the same for an agent that works
that long, waits not counted, without changing the tree.

What helps the agent most is its notes file, `.phasekit/notes/phase-<target>.md`. A hook
prints it after every compaction and resume (cut to fit Claude Code's 10,000 characters of
hook output), together with the tree and the branch's changes. `templates/PROMPTS.md` asks the
agent to keep it; a prompt block of your own should too. If a target loops anyway, it is asking
the agent to hold too much at once: split it, or point it at less to read.

## The allowance goes far faster than the work explains

Nothing has failed. The sequence is merging targets and the gates are green — and the
day's allowance is gone by lunchtime, on work that does not look like it should have cost
that.

Ask the logs rather than guessing:

```
$ phasekit spend

  target   attempts  requests   peak ctx    weighted
  H.5             1        95       293k        2.5M
  B.1             1       162       313k        4.1M
  B.2             1       374       543k       16.4M
```

The column that explains it is **peak ctx**, not requests. A request costs what its
context carries, and a session's context only grows: the target above spent its last 174
requests above 460k tokens, so the same work cost three times at the end of the session
what it cost at the start. Wall clock cannot see this at all, which is why a target can
take an ordinary afternoon and cost eight times an ordinary target.

Two settings hold it down, and both are on by default:

- **`"autoCompact": 400000`** in `phasekit.json` is passed to every session, resumes
  included. Set it lower on a small allowance; `"auto"` hands the ceiling back to the CLI,
  which is what produced the 542k above. (Since Claude Code 2.1.334 the CLI's own setting is
  near 400K on most 1M models too, while that change rolls out; an explicit value keeps every
  machine and every CLI version on the same ceiling.)
- **`{{SECTION}}` in the task prompt block.** If your prompt still says "read PLAN.md",
  every request that session makes is re-reading the whole plan. Quote the section
  instead — see `templates/PROMPTS.md`.

If a target still peaks far above the ceiling, the finding is not in the runner. A task
that takes several hundred requests is a task that was planned too large: see
[writing-a-plan.md](writing-a-plan.md).

## A task ended with its work uncommitted and nothing had failed

The stop note says "N uncommitted change(s) - a task ended without committing; the branch
has no commits on it", the gates were all green, and the log's last message reads like the
task was nearly done: *"the suite is running, I'll report the result when it completes"*.

Nothing failed. The session ended its turn to wait, and a `-p` session has no next turn:
ending the turn ends the process. Whatever it started in the background outlives it for a
few minutes as an orphan writing into a closed pipe, and then that too is gone. The work is
on disk and safe; the commit that would have kept it never happened.

The fix is in the prompt, not the runner. The task block in `templates/PROMPTS.md` carries
the rule — run suites in the foreground and let the call block; poll anything backgrounded
to completion inside the same turn. Check yours has it, in those words: a prompt that only
says "wait for the tests to pass" leaves the agent free to wait the wrong way.

To recover, answer in the same conversation rather than committing by hand — the session
still has everything it knows:

```
phasekit reply <target> -File answer.txt
```

Kill the orphaned run first if one is still alive, or it will fight the new one for the
test port.

## The run stopped and left work uncommitted

An interruption mid-task leaves edits on disk with no commit. `git status` is dirty and the
ledger is behind reality.

```powershell
phasekit status <phase>     # see the commits and the dirty files
phasekit continue <phase>
```

`continue` explicitly tells the agent to establish the truth from `git log` and
`git status` before doing anything, because its own memory of what it finished is not
evidence. Do **not** start the phase over: `run` refuses on a dirty tree precisely so that
this mistake needs a deliberate `-NoBranch` or a stash.

## `run` refuses because the tree is dirty

That is the point — starting a phase on top of uncommitted work makes the resulting diff
unreviewable. Commit it, stash it, or if the mess is leftover from an interrupted run of
this same phase, use `continue` instead.

`"requireCleanTree": false` in `phasekit.json` disables the check if you really mean it.

## A gate can never be green

Run `phasekit gates` before your first `run`. If a gate has never passed, the first thing
the agent does is stop and tell you, which is correct but slow.

The usual cause is a tool resolving a different interpreter or config than you assume — a
type checker picking up the system Python instead of the project's virtualenv, a linter
reading a config from a parent directory. Pin it explicitly in the project's own config
file, so the documented command works on any machine, and so CI runs the same thing you do.

Second most common: the gate assumes an optional dependency is installed. Decide which
side of the line it is on and write it down — either the dependency is required, or the
gate must be green without it.

## A gate never runs

Its line says `SKIP  <name> (nothing changed under its paths)`. The gate has `"paths"` in
`phasekit.json`, and on a task branch phasekit skips it when no file the branch changed
(committed, staged, unstaged or untracked) falls under them. Check them:

- The globs are relative to the root of the code repository, not to the gate's `cwd`:
  `frontend/src/`, not `src/`.
- `*` stays inside one folder: `*.ts` is the `.ts` files at the root only. Use `**/*.ts`, or
  name the folder with a trailing slash (`frontend/`) for everything under it.
- A glob that starts with `!` takes files back out, and the last glob that matches a file
  decides: `["src/", "!src/"]` matches nothing.
- Whatever the gate tests has to be under its paths, its config files included: a gate whose
  paths are `src/` does not run when only `package.json` changed.

To see it run anyway: `phasekit gates -All` on the branch, or `PHASEKIT_FULL_GATES=1` for a
merge. Every gate runs on the main branch, at a checkpoint of fast verify mode, and whenever
git cannot name the changed files. A gate without `paths` always runs.

## The agent says a task's premise is false

It is usually right. Plans are written from a snapshot; by the time a phase executes, the
file may have moved, the bug may be fixed, the "currently uncommitted" file may be tracked
and clean.

Fix `PLAN.md` rather than waving the task through — a false claim left in the plan will be
read again by every later phase. Then answer with the corrected instruction via
`phasekit reply`.

## The ledger says a task is done but there is no commit

The failure the check-first pattern exists to catch. It means a run ended between the tick
and the commit, or the agent ticked optimistically.

`phasekit status` prints the ledger next to the git log. Untick the box, then
`phasekit continue <phase>`.

## The wait never ended — the machine slept through it

The runner is alive, there is no `claude` process, the log stopped at the limit message,
and the announced reset came and went. Nothing resumes.

`Start-Sleep -Seconds 10000` measures a timer, and a suspended machine neither advances
it nor reliably fires it on resume. A three-hour wait for a usage limit is precisely the
workload Windows decides is idle, so the machine suspends *into* the wait and the run
never wakes up on the other side.

Two changes, both in the runner:

- The wait is now against a wall-clock deadline, in short sleeps. Whatever happens to the
  machine in between, the first tick past the deadline ends it.
- The whole sequence holds `ES_SYSTEM_REQUIRED`, so the machine stays up while an
  unattended run is in flight. The display is left alone — the screen still turns off.

A wait now also writes to the run log, not only the hidden console, so `phasekit logs
-Follow` shows a countdown instead of a log that just stops. That was the ambiguity
underneath this whole failure mode: a run waiting out a limit and a dead run look
identical from the outside. Every wait also writes one line to the journal
(`logs/auto-progress.log`), with how long and until when: on 2026-11-19 a twenty-minute wait
that the machine then slept through for sixteen hours had a line only in the run log, and
the journal read as a runner that had stopped without a word.

`ES_SYSTEM_REQUIRED` keeps Windows from deciding the machine is idle; it does not refuse a
program that asks for sleep outright. That night the Windows System log shows `Kernel-Power`
event 187 (a user-mode process called `SetSuspendState`) seven minutes into the wait, then
sleep until morning. If that happens, the wait ends at the first tick after the machine
wakes, as above. Whatever runs on waking may then find the network not up yet: agy's token
refresh failed with `no such host` and it asked for a new login, which is
[a fallback whose login is gone](#a-fallback-whose-login-is-gone).

If you find one hung in the old way, it is safe to kill: `Stop-Process -Id <pid>`, then
rerun `phasekit auto`. The target it was on has a pinned session and a branch, so the
sequence resumes that conversation rather than restarting the phase.

## Usage limits

`claude -p` does not wait and resume by itself when the allowance runs out; it exits with
an error. `phasekit` detects that specific failure and resumes the same conversation, up
to `maxRetries` times. Anything that is *not* a usage limit stops immediately — a broken
test is not worth retrying blindly.

**How long it waits.** The limit message usually says when the allowance comes back:

```
You've hit your session limit ⎿ resets 10:50pm (Europe/Rome)
```

`phasekit` sleeps until the allowance is back. This matters more than it looks: a fixed
twenty-minute wait against a reset three hours away burns every one of six retries without
ever reaching it, and the run gives up two hours early having spent six pointless
round-trips. The time comes first from the `rate_limit_event` Claude Code writes into the
log when it refuses (the reset in unix seconds, with no clock face or time zone to
misread), then from the message's words. The event is what makes a **weekly** limit a
wait too: its message (`resets Mon 12:00am`) names a day the words are not read for, and
the run waits the days until that reset. When neither gives a time, it falls back to
`waitMinutes`, and says which of the two it used:

```
Usage limit reached. Waiting 172 min (until the announced reset), resuming at ~22:52 (attempt 1 of 6).
```

Antigravity says it as a duration instead: `Individual quota reached. ... Resets in
4h34m50s.` (or minutes, or seconds alone). That is read too, and the wait is until then
plus two minutes; `waitMinutes` applies only when no time is given at all.

A run inside this wait has **no `claude` process** and a log that stopped growing. That is
the healthy state, and it is indistinguishable at a glance from a dead run — check the
runner's own window, or `phasekit status`, before concluding anything died.

If the limit pattern ever fails to match a new wording, the run stops with the log tail
visible, which is the safe direction to fail in.

## Pausing a sequence

For the laptop that has to go into a bag mid-target:

```powershell
phasekit pause     # stops now; safe to close the lid or shut down
phasekit resume    # later: carries on the same target, in the same conversation
```

`pause` stops the runner and everything under it — the `claude` it started, the gates
that one was running, a test server those gates had up — and writes
`logs/auto-paused.json`. It also stops what the agent had sent to the *background*: such a
command is started by a shell that exits at once, so its tree no longer hangs from the
runner, and on Windows it would otherwise outlive the pause with its test servers still on
their ports — the next gate then fails in seconds on "port already used". Those trees are
recognised by a parent that is gone, a start after the target began, a shell or
command-line tool at the root, and the project's directory on some command line inside;
an editor open on the project is none of that. Every automatic start honours that file: the logon task, the
watchdog, a plain `phasekit auto` (which says the sequence is paused and does nothing;
`-Force` overrides it). Nothing is lost. The branch, the files on disk and the transcript
all stay, and a resume picks the target up exactly as it does after a power cut: its
conversation, resumed over the work on its branch, re-reads `git status` before
trusting its own memory of what it had finished.

`resume` removes a `.git/index.lock` a stopped git command may have left, deletes the
marker and starts the sequence detached — through the `phasekit-resume` logon task when
one is registered for this config, so the runner survives the terminal that typed the
command; otherwise with the command line the paused runner had. A runner the other
implementation started (pwsh's `-File ...\phasekit.ps1`, Python's `-m phasekit`) carries on in
the implementation that typed `resume`, with the same phasekit arguments, and resume says so:
a project can switch implementation while paused.

The resumed runner gets the accounts the paused one had: the runner records
`PHASEKIT_HOME`, `PHASEKIT_CLAUDE_HOME` and `CLAUDE_CONFIG_DIR` in its mark, and the pause
copies them into `auto-paused.json`. A sequence started with those variables pointing at a
folder that holds only some of the accounts comes back on the same ones, whatever window
`resume` is typed in, and resume says so; when they differ from that window's, it starts the
runner itself rather than through the logon task, which would start it with its own. The
watchdog restarts a killed runner with that runner's accounts too.

### When a program runs phasekit: `resume -NoStart` and `"pauseGroup"`

A script that runs `phasekit auto` in the foreground, in one project after the other, cannot
use a plain `resume`: it starts a detached runner at once, in parallel with whatever the script
runs next. `phasekit resume -NoStart` only lifts the pause (the lock, the marker, the target
handed on) and prints the command to start it with; the script's own `phasekit auto` then
carries the stopped target on in its conversation, as a resumed runner would.

Pausing such a script one project at a time has to be done in reverse order: as soon as the
running project stops, the script moves on to the next one, which must already be paused.
`"pauseGroup"` in `phasekit.json` lists the other projects (their folder, or their
`phasekit.json`, relative to this one) that pause and resume with it:

```json
"pauseGroup": ["../efficient_study"]
```

`phasekit pause` in any of them then holds the projects that are not running first and stops
the running one last. `phasekit resume` resumes the group as it was: a project that was at
work carries on, detached; one that was not running has its pause lifted and is not started,
for the script to start when its turn comes. `-NoStart` lifts every one and starts none. The
groups of the projects named are followed too, so the list can be written in one project only.

Closing the lid *without* pausing usually survives too — a dropped connection is resumed,
and a usage-limit wait is measured against the wall clock — but a gate that was halfway
through a browser suite fails on its own timeouts, and the agent then spends a turn
finding out why. A pause costs nothing and leaves nothing to find out.

### Switching account instead of waiting

A session limit comes back in hours; a weekly one can be days away. If the machine has a
second Claude account — each lives in its own config directory, `~/.claude` and
`~/.claude-b`, selected by `CLAUDE_CONFIG_DIR` — switch the run to it:

```powershell
phasekit account          # the accounts found, and which one runs use
phasekit account b        # switch to ~/.claude-b
phasekit account next     # or to whichever comes next
```

The runner reads the choice before every `claude` it starts, so it applies to the next
target, the next resume, and a run waiting out a limit right now — that wait ends within a
minute of the switch and the conversation resumes under the new account. Nothing is lost:
a conversation's transcript is a local file, and it is copied into the new account before
`--resume` runs. A conversation already working keeps its account until it stops.

**How much each account has used.** `phasekit account` lists, under the accounts, each one's
five-hour and weekly share as a bar, with when it resets and when it was read; the
dashboard's `accounts` lines show the same. The shares come from the `rate_limit_event`
Claude sends with every request, as runs record it in their logs. A reading made by any
project's run is kept in `~/.phasekit/account-readings.json`, so every project's dashboard
shows it: the allowance belongs to the account, not to the project. A run reads only
the account it uses, so a reading more than 15 minutes old is marked `old: may be higher now`:
what you have spent on that account since, in a session of your own, is not in it. A window whose reset has passed since it was read shows `--  reset
01:40, not read since` (its share now is not known), or `0%  reset 01:40` when the account was
read again after the reset with nothing used in that window. An account no run has used
lately has no reading at all; to read every account now:

```powershell
phasekit account -Live    # one tiny Haiku call per account (a tenth of a cent or so each)
```

It runs outside any project, keeps no session, and writes what it read to the same file.
Accounts are shown by the email of the login they hold, as Claude Code keeps it in the
directory's `.claude.json`; `phasekit account ada@example.com` switches to that one, as its
name does. (Python version.)

**Adding an account.** `phasekit account add` creates the next free directory (`.claude-b`,
`.claude-c`, ...; or `phasekit account add work` for `.claude-work`) and opens Claude Code on
it: log in with the account to add (a new directory asks for it during Claude's setup;
otherwise type `/login`), then leave with `/exit`. phasekit then says which email it holds, and
warns when that login is already another account's, since two directories with one login share
one allowance. Runs keep the account they use; with `"switchAccounts": true` they move to the new
one when another is spent, or `phasekit account <name>` picks it now. As many accounts as you
like can be added this way. (Python version.)

**A run with accounts of its own.** A run started with `PHASEKIT_HOME` or `PHASEKIT_CLAUDE_HOME`
set keeps its accounts, choice and records there. `phasekit dashboard`, `forecast` and `status` show
that run's accounts from any window; `phasekit account` lists and chooses those of the window it is
typed in, and says so when the project's run going on uses others, with the variables to set first.

The choice is stored in `~/.phasekit/account` and concerns phasekit only: interactive
sessions keep whatever `CLAUDE_CONFIG_DIR` says. An account must have been logged in once
— start `claude` with `CLAUDE_CONFIG_DIR` pointing at it and run `/login`.

**Switching on its own: `"switchAccounts": true`.** In `phasekit.json`, this makes the
runner do the switch itself the moment an account's allowance runs out: it carries on at
once under another account that is not known to be spent, in the same conversation, on the
same model. Of several, it takes the one with the most room, judged by the fuller of its two
windows (an account never read counts as empty); of equals, the next in the order `phasekit
account` lists them. A run reads only the account it uses, so before choosing it reads again
the candidates whose reading is more than 15 minutes old, or that have none: one tiny Haiku
call each, all at once, a minute at most, as `phasekit account -Live` does. A reading that
fails leaves the choice to the readings there were. Every limit met is written to `~/.phasekit/account-limits.json` with the time
the allowance is expected back (the reset the CLI announced, or `waitMinutes`), and
`phasekit account` shows it, so a switch never goes back to an account that ran out ten
minutes earlier. Only when every account is spent does the run move on to `limitFallback`,
or, without one, wait for the reset. Off by default. Whether more than one account fits
your provider's terms is yours to check.

**A login that expired** ("Failed to authenticate: OAuth session expired") is not a usage
limit: no reset brings it back. phasekit tells the two apart, reading only what the latest
attempt wrote. The account is set aside for six hours, the run moves to another account or to
`limitFallback` as above, and with neither it stops at once with the command to log in again:
`CLAUDE_CONFIG_DIR` pointing at the account, `claude`, then `/login`. Choosing the account by
hand afterwards (`phasekit account <name>`) lifts the six hours.

**A subscription that cannot be used** ("Claude Code can't use your Claude subscription, usually
because a payment is past due"): the account is logged in, and no reset or retry brings it back.
Its record sets it aside for six hours as an expired login's does, and the run that met it never
switches to it again on its own. The run moves to another account or to `limitFallback`; with
neither it stops at once and says to fix the billing (https://claude.ai/settings/billing). An
account refused when a switch reads it is skipped before anything runs on it, with a line in the
journal, and `phasekit account -Live` shows it as `refused (billing)`. Once it is paid,
`phasekit account <name>` puts it back in use.

**A wait that another account ends.** While the run waits for a spent account's reset, it
looks again every minute. Choosing another account by hand ends the wait; so does a new
login in the waited-on account's directory (its record was about the old login). With
`"switchAccounts": true` it also looks at every other account, and one whose record no longer
applies (a new login, or a reset that has passed) is switched to at once, with a line in the
journal: `account main is usable again - switched to it, the wait on b ends`. When every
account is spent, the wait says whose allowance it waits for and which account comes back first
and when (`The allowance spent is account b's. Every other account is spent too; account d is back
first: the run carries on under it at ~15:30`), and the dashboard's `now`, `phasekit status` and
the line repeated every 15 minutes give that time, not the reset of the account the run waits on.
The wait of a `limitFallback` model on its own quota says the same: `The quota spent is
Antigravity (agy)'s`, then the Claude account whose return ends it. Two account
directories logged into the same subscription share one allowance, so switching between
them gains nothing; `phasekit doctor` warns about that. The Python version acts on it too:
a limit met under one directory sets aside every directory holding the same login, a switch
never moves to one of them, `phasekit account` marks the second `(same login as main: one
allowance)`, the dashboard shows them on one `accounts` line (`ada@example.com (main, b)`),
and choosing one by hand clears the record of all of them.

### A fallback whose login is gone

agy started without a valid Google login prints `Authentication required`, an OAuth URL
(`accounts.google.com/o/oauth2/...`), waits for an authorization code, and ends with
`authentication failed or timed out`. No wait brings that back, and it is the same for every
`agy:` model. phasekit reads it as a lost login of that CLI:

- every agy model is skipped for the rest of the run, said once in the journal and in a
  notice: `the Antigravity (agy) login is gone - agy models are skipped for the rest of this
  run. To log in again: run  agy  in a terminal, then log in`;
- the next model in `limitFallback` carries on at once, told why it takes over;
- with none left, the target goes back to its Claude model, in its own conversation, and
  waits for the reset as it would with no fallback, the wait ending early when an account
  becomes usable as above;
- with no Claude model to go back to either, the sequence stops, and the stop note says how
  to log in.

agy is started with its standard input closed, so it cannot sit waiting for a code that no
one will type. `phasekit doctor` asks agy for its model list, which is free, with
`--log-file`, and reads whether agy's own log says `authenticated successfully`: a lost login
is a warning, or an error when agy is all `limitFallback` has. To log in again, run `agy` in a
terminal and follow its login, then `phasekit resume`.

## `auto` stopped on a target it had just merged

`auto-stopped.txt` says the merge preconditions failed, but `git log` on the main
branch shows the merge commit sitting there, and the tree is clean. Both statements
are true: the merge happened, and the runner then read it as a failure.

The cause is PowerShell's, not git's. A function returns **everything** written to
the output stream, not just what `return` names. A bare `git merge` or `git log`
inside a function that ends in `return 0` makes the caller receive
`@('Merge made by the ort strategy.', '12 files changed…', 0)`. Comparing that array
with `-ne 0` yields the non-matching elements — a non-empty array, which is truthy —
so `if ($merged -ne 0)` fires on success.

Fixed in the runner by piping every native command inside a value-returning function
to `Out-Host`, and by reading exit codes as `@(Invoke-Thing)[-1]`. If you extend
`phasekit` yourself, that is the rule: **a function that returns an exit code may not
let anything else reach the output stream.** `Write-Host` is safe; a bare `git`,
`npm` or `python` call is not.

How to tell this is what happened: the stop reason mentions the merge or the gates,
but `phasekit status` shows a clean tree, the ledger ticked, and the phase branch
already an ancestor of main. Rerunning `phasekit auto` is safe — targets that are
ticked *and* merged are skipped, so it picks up at the next real one.

## `auto` stopped: `git could not merge ... - every check had passed`

The target is done and verified, but git refused the merge, almost always because main
changed the same lines since the branch left it (a commit by hand, or a target merged in the
meantime). The stop shows git's output with the conflicting files. The merge was aborted and
main is as it was ("main was put back as it was"), so nothing is half-merged; no fix round
runs, because the branch is not what is wrong.

Do the merge by hand, as the stop's next step says: check out main, `git merge --no-ff` the
branch, resolve the conflict, run the gates (`phasekit gates`), commit the merge, then rerun
`phasekit auto`; the target is ticked and merged, so the sequence carries on after it. If the
stop says main "could not be put back", a merge is in progress: resolve or
`git merge --abort` it first.

## `push was refused`, `push did not finish in time` or `push failed 4 times` with `-Push`

The push runs with git's terminal prompt and the credential manager's window turned off, since
nobody is there to answer them. A missing or expired login, or a remote that refuses the push
(a protected branch, a non-fast-forward), stops the sequence at once ("was refused"); what git
said is in the runner's output just above the stop. Run `git push` once by hand in the
repository: if it asks for anything, store the login (an SSH key loaded in an agent, or a
credential helper that keeps the token) until it does not, then rerun `phasekit auto -Push`.
A push still running after 30 minutes awake is stopped ("did not finish in time"); that is
usually an SSH key that wants a passphrase with no agent to give it. A failure that looks like
the network (a host that does not resolve, a dropped connection) is tried 4 times before the
sequence stops ("failed 4 times").

## `Get-Content: The 'Raw' and 'Tail' parameters cannot be specified in the same command`

An old bug in hand-rolled runners: reading the log tail crashes the error handler, so the
real failure is never printed. Join the lines instead:

```powershell
$tail = (Get-Content $log -Tail 40) -join "`n"
```

Worth knowing because the crash appears *inside* the code that was supposed to explain
what went wrong, which makes it look like the runner itself is broken.

## `the branch has no commits on it`, but the phase clearly did the work

The agent reports a finished task, the gates are green, the tree is clean — and
verification stops the sequence saying the phase branch is empty. It is empty. The
commit went to the *other* repository.

This only happens in the split layout, where the plan lives in its own notes repo
beside the code repo. Most phases change code, so measuring a phase by the commits on
its code branch works nearly always — until a task is purely a documentation task and
lands entirely in the notes repo. Then the measurement is looking in a place the work
was never going to be, and reports a success in the words of a failure.

`phasekit` now marks both repositories when a phase starts: the `.base` file holds the
code repo's HEAD on line one and the notes repo's on line two. A branch with no
commits is only a problem when the notes repo has nothing new either. `merge` prints
the notes commits in that case, so an empty branch reads as an answer rather than as
something missing.

The notes repo is found from the **plan's** directory, not from `workingDir` —
`workingDir` is the common parent of the two checkouts and is usually not a repository
at all, whereas the plan is by definition inside the notes repo.

A run started before this existed has a one-line `.base` file, and is read the old way:
an unmeasurable claim is not evidence. If you hit the stop on such a run, check the
notes repo's log by hand before treating it as a failure.

## `auto` wants to redo the whole plan, or skips everything

Both symptoms come from the same place: the plan file is gone. Deleting a finished
plan is the last task of this workflow, so this is a state the tool has to survive.

`Test-TargetDone` normally needs two things to agree — every ledger box ticked, and
the branch merged. With no ledger there is nothing to agree with, so the repository
alone decides, and one rule flips: a **missing branch** means "merged and tidied away"
when a ledger confirms it, and "never started" when nothing does. With no plan, no
branch now means not done. Redoing finished work costs a session; skipping unfinished
work builds everything after it on sand.

If you hit this on an older checkout, the symptom was `auto` starting again from the
first target of the sequence.

## A target that legitimately produces no commit

Some targets do their work outside both repositories — retiring a repository on the
host, publishing a release, flipping a setting. Verification would call that an empty
branch and stop the sequence. Mark the entry instead:

```json
{ "target": "7.4", "allowNoCommits": true, "note": "archives the notes repo on GitHub" }
```

It is deliberately per-target and opt-in. Making it the default would remove the check
that catches the far more common case: a phase that reported success and produced
nothing.

Naming targets with `-Targets` reuses their configured entries, so this flag, the
per-target model, and the note all still apply when you rerun a single one by hand.

# To do

## Lift a pause without starting a runner

`phasekit resume` does two things at once (`resilience.invoke_resume`):

1. it lifts the pause: it writes the paused target to `.phasekit/logs/auto-resumed.txt`, so that
   target's conversation is resumed, removes a stale `.git/index.lock` and deletes
   `.phasekit/logs/auto-paused.json`;
2. it starts a new runner at once, detached (`start_hidden`, or the logon task).

Two problems follow when phasekit is driven by another program, for example a script that runs
`phasekit auto` in several repositories one after the other:

- **Runs in parallel.** Paused in two repositories, `phasekit resume` typed in each starts both
  sequences at the same time, on the same accounts, instead of one after the other. The calling
  program cannot use `resume` at all: it only wants the pause gone, and to run `phasekit auto`
  itself, in the foreground, when its turn comes.
- **The wrong accounts.** The detached runner inherits the environment of the window `resume` is
  typed in (`env = dict(os.environ, **extra)`). A sequence started with `PHASEKIT_HOME` and
  `PHASEKIT_CLAUDE_HOME` pointing at a folder that holds only some of the accounts is resumed, from
  an ordinary window, with the default folder: every account, including ones that must not be used.

Idea:

- `phasekit resume -NoStart`: step 1 only, then print "the pause is lifted; start it with
  `phasekit auto`". `auto` already reads `auto-resumed.txt` (`take_resumed_target`), so the stopped
  target keeps its conversation.
- Record `PHASEKIT_HOME`, `PHASEKIT_CLAUDE_HOME` and `CLAUDE_CONFIG_DIR` in `auto-paused.json` when
  the sequence is paused, and start the resumed runner with those values. Or refuse when they
  differ from the current window's, and say which value to set.

Today's workaround, outside phasekit: write `auto-resumed.txt` with the paused target, delete
`auto-paused.json` and a stale `index.lock`, then run `phasekit auto`. It depends on the names of
phasekit's internal files.

## Ideas from driving phasekit with a script

Both come from a script that took a verified audit report (written by blindjury) to finished fixes
in two repositories with phasekit. Ideas, not defects.

- **One sequence over several repositories.** The script ran `phasekit auto` in one repository,
  then in the next. Pausing it took two `phasekit pause` calls, the last repository first;
  otherwise the script moved on to the next repository and started it. A list of repositories in
  one `phasekit.json`, or a `pause` that also holds every repository of the same group, would make
  that one step.
- **A plan from an audit report, checked for coverage.** The script asked an agent to turn the
  audit's issues into phasekit tasks, then checked that every issue ID of the report appears in a
  task or in a "Not planned" list, that `phasekit lint` passes and that no other file changed, and
  asked again with the list of problems when a check failed. `phasekit draft` could take a report
  and a list of IDs to cover, and run the same checks.

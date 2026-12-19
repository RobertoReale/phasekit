"""The text of `phasekit help`: Show-Help in legacy/pwsh/bin/phasekit.ps1, word for word."""

from __future__ import annotations

HELP_TEXT = """\
phasekit — plan-driven, unattended agent runs

  phasekit init [-Force]           scaffold PLAN.md, PROMPTS.md, phasekit.json here
  phasekit draft [-Text "..."]     an interactive session that interviews you and writes the plan
  phasekit draft -File <report>    the plan from a report's issue index, unattended, checked that
                 [-Issues IDs]     no issue is lost; -Issues: only these IDs or places (Python version)
  phasekit lint                    check the plan mechanically: ledger, sections, sequence, gates
  phasekit doctor [-Live]          check what a sequence needs before it starts: CLIs, logins, models
  phasekit models                  which model and effort each target runs on, and why
  phasekit run <phase>             execute one phase on its own branch
  phasekit reply <phase> -Text .   answer a question, in the same conversation
  phasekit reply <phase> -File .   the same, reading the answer from a file
  phasekit continue <phase>        pick up a phase that was interrupted
  phasekit finish <phase>          commit work left on a branch by a lost conversation
  phasekit check <phase>           are the merge preconditions met? changes nothing
  phasekit merge <phase>           verify, show the commits, then merge into main
  phasekit status [<phase>]        branch, commits, dirty files, pinned session
  phasekit dashboard [-Watch]      how far along, what is running, how much is left
  phasekit steps [G|G.2]           what every phase and target is, in the plan's words
  phasekit spend                   what each target cost: requests, peak context, weight
  phasekit stats [-Json]           tokens, API price, time, code and review rounds, per target
                                   and in total (Python version; also saved when a sequence ends)
  phasekit forecast [-Json]        when the sequence ends, usage limits and resets included
  phasekit gates [-All]            run the project's gates locally, no agent
  phasekit auto [-Push]            walk autoSequence unattended: run, verify, merge, next
  phasekit logs [-Follow] [-Full]  follow the run; -Full adds whole commands, edits and outputs
  phasekit account [<name>|next]   list the Claude accounts here and what each has used, or switch
                                   the one runs use; -Live reads every account now (Python version)
  phasekit account add [<name>]    a new account: Claude Code opens on .claude-<name> to log in
  phasekit review <target>         an independent, read-only review of a target's branch
  phasekit lessons                 what the agents learned so far, best first
  phasekit lessons add -Text .     add one by hand: "when <cond> | <lesson> | evidence: <...>"
  phasekit lessons drop <id>       retire one by hand (-Text gives the reason)
  phasekit pause                   stop the sequence now; nothing restarts it until resume
  phasekit resume                  carry on where the pause stopped, same conversation
  phasekit resume -NoStart         lift the pause only; phasekit auto starts it (Python version)
  phasekit version                 which phasekit, python and OS this is; quote it in a bug report

Options
  -Detach          run in a process that survives this terminal closing, then follow it
  -Watch           dashboard: redraw every 20s instead of printing once
  -DateFormat      dashboard, forecast, account: date format ("dmy", "mdy", "iso", or custom)
  -Json            forecast, stats: print the figures as JSON, for another tool to read
  -Live            doctor: also one tiny read-only agy run (spends a little quota)
                   account: one tiny Haiku call per account, for its usage now
  -All             gates: every gate, even one whose "paths" the branch did not touch
  -NoFollow        with -Detach, return to the prompt instead of following
  -DryRun          print the prompt and the claude command, run nothing
  -NoBranch        stay on the current branch
  -Model -Effort   override phasekit.json for this run
  -MaxRetries -WaitMinutes   how long to wait out a usage limit

Read docs/method.md before writing your first PLAN.md. The plan is the product;
phasekit is only the thing that presses play.
"""

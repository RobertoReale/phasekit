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

![phasekit dashboard: progress bar, the target running, its model and the tokens it has used so far, pace, the forecast end, the estimated allowance and what Claude reports for each account](https://raw.githubusercontent.com/RobertoReale/phasekit/main/docs/images/dashboard.png)

*`phasekit dashboard -Watch` during a real run: 37 of 46 targets done, the forecast end and
the usage allowance it is planned against.*

## What it is not

It is not a framework, an orchestrator, or a way to avoid thinking about your codebase.
The plan is the product; `phasekit` is the thing that presses play and refuses to let a
bad run look like a good one.

## What the agent is allowed to do

Nobody is there to approve a command, so every session runs without permission prompts:
Claude Code with `--permission-mode bypassPermissions`, Antigravity with
`--dangerously-skip-permissions`. The agent can run any command and change any file your
user can, inside the repository or outside it. Only the reviewer and the arbiter are held to
reading, and no hook from the project runs in their sessions. `"permissionMode": "auto"` runs
the Claude Code sessions under Claude Code's own classifier instead, which refuses the actions
it judges risky
([configuration](https://github.com/RobertoReale/phasekit/blob/main/docs/configuration.md)).
Anthropic advises using that mode only in an isolated environment (a container, a VM or a
[dev container](https://code.claude.com/docs/en/devcontainer)), because a prompt injection in
something the agent reads, such as a dependency's docs, a web page or an issue, runs
unreviewed. So run sequences under a user, on a machine, that holds nothing you could not
lose, keep credentials the work does not need out of reach, and keep the remote's main
branch protected. On Linux and macOS, run phasekit as a user that is not root: Claude Code
refuses this mode as root, and `phasekit doctor` warns of it. The commits can be reviewed
afterwards, but what a command did outside the repository cannot.

Every session also has the tools of an ordinary one: web search, the MCP servers configured
on the machine (unless `"strictMcp": true`), subagents. Each prompt tells the agent it may use
them when the task needs them, and install a missing tool into the project, never
system-wide, and to work directly when the plan, the code or a search of the repository
answers.

## Install

phasekit needs Python 3.10 or later, [Claude Code](https://claude.com/claude-code) (`claude`
on `PATH`) and git, on Windows, macOS or Linux. It is on PyPI:

```sh
pipx install phasekit             # its own environment, `phasekit` on your PATH
uvx phasekit version              # or run it without installing (https://docs.astral.sh/uv/)
pip install --user phasekit       # or into your user site
```

To run an unreleased commit, `pipx install --editable path/to/phasekit`. phasekit refuses to
run a sequence on its own installation; to work on phasekit with phasekit, clone it again and
run there. The PowerShell version phasekit began as is archived in `legacy/pwsh`
([docs/legacy-pwsh.md](https://github.com/RobertoReale/phasekit/blob/main/docs/legacy-pwsh.md)).

## Quickstart

```sh
cd my-project
phasekit draft         # an interview that writes the plan, the prompts, the rules and phasekit.json
phasekit lint          # the plan checked mechanically
phasekit doctor        # logins, models, gates and a clean tree, before anything runs
phasekit auto -Detach  # go; follow it with  phasekit dashboard -Watch
```

Or by hand: `phasekit init` writes the files from the templates; set the **gates** in
`phasekit.json` (the exact commands that must be green before every commit), write `PLAN.md`
([docs/writing-a-plan.md](https://github.com/RobertoReale/phasekit/blob/main/docs/writing-a-plan.md)), then `phasekit lint`, `phasekit gates`,
`phasekit run 0` and, once you have read its commits, `phasekit merge 0`.

## From an audit to the fixes

[blindjury](https://github.com/RobertoReale/blindjury) has two agents audit a project without
seeing each other's work, and a third check their reports. Its verdict ends with an index of the
verified issues, which phasekit turns into a plan. In a project that has its `phasekit.json`
(`phasekit init`, the gates set) and a clean tree:

```sh
blindjury run -r claude:opus -r codex -j claude:opus -p audit.md -w . -a full -o ../audit
phasekit draft -File ../audit/issues.json   # one task or a "Not planned" line for every issue
# read PLAN.md, then commit the files it names
phasekit auto -Detach
```

Keep the audit's folder outside the repository, as here: `draft` wants a clean tree. The two
tools share only that file, so any report that ends with the same index works. Read the plan
before `auto`: a judge can be wrong, and this is the cheapest place to notice
([guide](https://github.com/RobertoReale/phasekit/blob/main/docs/guide.md#a-plan-from-an-audit-phasekit-draft--file)).

## How a sequence runs

`phasekit auto` walks the targets listed in `phasekit.json`: run the agent on its branch,
verify, review, merge, next. Along the way:

- **It stops at the first target that needs a person**, with the reason in a stop note,
  rather than building the rest of the plan on something nobody looked at.
  `"pauseAfter"` stops on purpose where the product should be checked by hand.
- **Usage limits are waited out, not failed.** The run sleeps until the announced reset and
  resumes the same conversation; with several Claude accounts it switches to a free one, and
  `limitFallback` can hand the target to another model meanwhile.
- **A second opinion before every merge.** `"review"` runs an independent read-only reviewer
  (of another model family, if you like), which answers for every condition of the task's
  "Done when": one not met is a rejection. `"fixRounds"` gives a rejected target another try, on
  a stronger model if you say so. Both are off by default.
- **What one agent learns, the next one knows.** Lessons are written with their evidence,
  scored by the targets they helped and retired by the one they misled.
- **Each task on the model that suits it.** Tiers route mechanical tasks to cheaper models
  and keep the expensive one where a mistake would be silent; `phasekit models` says why.
- **You can see where it is.** `dashboard`, `forecast` (usage limits and resets included),
  `logs -Follow`, `stats` and `spend` read the same logs the run writes.

The [guide](https://github.com/RobertoReale/phasekit/blob/main/docs/guide.md) covers each of these in full.

## Commands

| Command | What it does |
|---|---|
| `phasekit draft [-Text "…"]` | An interactive session that interviews you and writes the plan |
| `phasekit draft -File <report>` | The plan from a report's issue index, unattended, checked that no issue is lost ([guide](https://github.com/RobertoReale/phasekit/blob/main/docs/guide.md#a-plan-from-an-audit-phasekit-draft--file)) |
| `phasekit init [-Force]` | Scaffold the plan, prompts, rules and `phasekit.json` from the templates |
| `phasekit lint` | Check the plan mechanically: ledger, task sections, sequence, gates |
| `phasekit doctor [-Live]` | Check what a sequence needs before it starts: CLIs, logins, models, gates, plan, clean tree |
| `phasekit gates [-All]` | Run the gates yourself, no agent, no cost |
| `phasekit run <phase>` | Create `plan/phase-<n>`, send the phase block, stream the run |
| `phasekit reply <phase> -Text "…" \| -File <f>` | Answer a question in the same conversation |
| `phasekit continue <phase>` | Pick up an interrupted phase where it stopped |
| `phasekit finish <phase>` | Commit the work a lost conversation left on its branch |
| `phasekit check <phase>` / `merge <phase>` | Are the merge preconditions met (changes nothing); verify, show the commits, merge into main |
| `phasekit auto [-Detach] [-Push]` | Walk the sequence unattended: run, verify, merge, next |
| `phasekit pause` / `resume` | Stop the sequence now, across reboots; carry on in the same conversation. `resume -NoStart` only lifts the pause, for a script that runs `auto` itself; `"pauseGroup"` pauses several projects as one ([troubleshooting](https://github.com/RobertoReale/phasekit/blob/main/docs/troubleshooting.md#when-a-program-runs-phasekit-resume--nostart-and-pausegroup)) |
| `phasekit status [<phase>]` | Branch, dirty files, commits, the ledger against the git log |
| `phasekit dashboard [-Watch]` | How far along, what is running, how much is left |
| `phasekit forecast [-Json]` | When the sequence ends, with the five-hour and weekly limits |
| `phasekit logs [-Follow] [-Full]` | Follow the run, one line per action, or every command and edit with `-Full` |
| `phasekit steps [<phase>\|<target>]` | What every phase and target is, in the plan's own words |
| `phasekit stats [-Json]` / `spend` | Tokens, API price, time and review rounds per target; what each target cost |
| `phasekit account [<name>\|next] [-Live]` | The Claude accounts here and what each has used, or switch the one runs use |
| `phasekit account add [<name>]` | A new account directory, with Claude Code opened on it to log in |
| `phasekit models` | Which model and effort each target runs on, and why |
| `phasekit review <target>` | An independent, read-only review of a target's branch |
| `phasekit lessons [add \| drop <id>]` | What the agents learned, best first; add or retire one by hand |
| `phasekit version` | Which phasekit, Python and OS this is; every agent log opens with the same line |

Useful flags: `-DryRun` (print the prompt and the `claude` command, run nothing), `-NoFollow`
(with `-Detach`, return to the prompt), `-DateFormat` (`dmy`, `mdy`, `iso`), `-Model`,
`-Effort`, `-NoBranch`. `phasekit help` lists them all.

## Configuration

`phasekit.json`, found by walking up from the current directory:

```json
{
  "plan": "PLAN.md",
  "prompts": "PROMPTS.md",
  "model": "opus",
  "effort": "high",
  "gates": [
    { "name": "tests", "cwd": "backend",  "run": "pytest -q" },
    { "name": "build", "cwd": "frontend", "run": "npm run build" }
  ],
  "autoSequence": [
    "1.1",
    { "target": "1.2", "model": "sonnet", "note": "mechanical move, fully covered by tests" },
    { "target": "2.1", "pauseAfter": "try it on real data before phase 3" }
  ],
  "review": true,
  "switchAccounts": true
}
```

Every key (including `"shell"` for gates and `"dateFormat"`), with the reasons behind its default, is in
[docs/configuration.md](https://github.com/RobertoReale/phasekit/blob/main/docs/configuration.md).

## What makes it work

**One commit per task.** A phase you dislike is one `git branch -D` away. A task you
dislike is one `git revert` away. Without this the only available verdict on an hour of
agent work is "keep all of it" or "throw all of it away".

**Every phase verifies the previous one.** Not by reading the ledger — by running the
gates and grepping for the consequences. A ticked box with no commit behind it is the
single most expensive failure in this workflow, because every later phase compounds it.

**Waiting is not failing.** When the allowance runs out, `claude -p` exits with an error.
phasekit reads the reset time out of the message, sleeps until it, then resumes the *same*
conversation. A run in that wait has no `claude` process and a log that stopped growing; it
is alive, and it is the most common thing to mistake for a crash.

**A transcript is not where the progress is.** The branch, the commits and the ledger are,
which is why a conversation that outgrows its context window can be abandoned and the same
target picked up in a fresh one.

**Stopping is a success.** An agent that stops to say "this task's premise is false" has
done the most valuable thing it can do. Answering costs one turn; restarting the phase costs
the whole baseline.

The published work that reached the same conclusions is in [docs/sources.md](https://github.com/RobertoReale/phasekit/blob/main/docs/sources.md).

## Documentation

- [docs/guide.md](https://github.com/RobertoReale/phasekit/blob/main/docs/guide.md) — writing the plan, unattended sequences, following a run, costs
- [docs/configuration.md](https://github.com/RobertoReale/phasekit/blob/main/docs/configuration.md) — every key of `phasekit.json`
- [docs/method.md](https://github.com/RobertoReale/phasekit/blob/main/docs/method.md) — why the plan is shaped this way
- [docs/writing-a-plan.md](https://github.com/RobertoReale/phasekit/blob/main/docs/writing-a-plan.md) — how to write tasks an agent can execute
- [docs/troubleshooting.md](https://github.com/RobertoReale/phasekit/blob/main/docs/troubleshooting.md) — the failure modes, and what they look like
- [docs/legacy-pwsh.md](https://github.com/RobertoReale/phasekit/blob/main/docs/legacy-pwsh.md) — the PowerShell version, archived in `legacy/pwsh`
- [docs/self-port/](https://github.com/RobertoReale/phasekit/blob/main/docs/self-port/README.md) — the plan phasekit ran unattended to rewrite itself in Python
- [tests/README.md](https://github.com/RobertoReale/phasekit/blob/main/tests/README.md) — the fake `claude`, the behaviour contract, the platforms CI covers
- [CHANGELOG.md](https://github.com/RobertoReale/phasekit/blob/main/CHANGELOG.md) — what each version added

## Related projects

- [claude-autopilot](https://github.com/Timothy1102/claude-autopilot): plan once, then one
  verified commit per task overnight; where `"review"`, `"fixRounds"` and `phasekit draft`'s
  recommended answers come from.
- [harnessd](https://github.com/samhagman/harnessd): a read-only adversarial evaluator, the
  stance phasekit's reviewer takes.
- [continuous-claude](https://github.com/AnandChowdhary/continuous-claude): a loop that
  opens a pull request per iteration, waits for CI and merges.
- [GitHub Spec Kit](https://github.com/github/spec-kit): turns a specification into a plan and
  a task list; a good way to write the plan phasekit then runs.

## Licence

[Apache License 2.0](https://github.com/RobertoReale/phasekit/blob/main/LICENSE).

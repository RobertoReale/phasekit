# Configuration

Every key of `phasekit.json`, with the reasons behind the defaults. The
[guide](guide.md) shows them at work.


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

Keys are case-sensitive. A key phasekit does not read (`"reveiw"`, `"Notify"`, a gate's
`"timeoutMinute"`) changes nothing, and an on/off key written in quotes is read the way
PowerShell reads it: `"false"` is a non-empty text, so it counts as true. Neither stops a run, so
`phasekit lint` (and the lint before every `phasekit auto`) warns of each, with the key it was
probably meant to be.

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
runs, see [docs/troubleshooting.md](troubleshooting.md#a-gate-never-runs).

### Gate shell: `"shell"`

Optional top-level default in `phasekit.json`, overridable per gate in `gates[]` (Python
version): `"auto"` (default, keeps existing `pwsh`-first detection), `"native"` (`pwsh`
or `cmd` on Windows, `/bin/sh` on POSIX), `"pwsh"`, `"sh"`, or `"cmd"`. Useful on Linux
and macOS runners that have `pwsh` on `PATH` when a gate runs POSIX syntax such as
`FOO=bar pytest`.

### A gate's time limit: `"timeoutMinutes"`

A gate that never ends - a deadlocked test, a server waiting on a port, a test runner left in
watch mode - would hold an unattended sequence until somebody noticed. So every gate has a time
limit, 120 minutes unless it sets its own:

```json
{ "name": "e2e", "cwd": "frontend", "run": "npm run e2e", "timeoutMinutes": 240 }
```

Past it, phasekit stops the gate together with everything the gate started, and the gate fails
with exit 124 and a last line that names the limit. A gate stopped at its limit is not run
again, whatever its `retries`: another attempt would only wait as long again. The limit counts
only the time the machine is awake. `0` turns it off for that gate.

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

It also answers for each condition of the task's **Done when** (or your plan's own label, from
`"planSections"`): `DONE WHEN: MET`, `NOT MET` or `NOT CHECKED`, the last for what only a command
it cannot run would show. One `NOT MET` is a rejection, and phasekit holds to that even when the
reviewer goes on to write `VERDICT: PASS`. Without `"review"` nobody but the agent itself checks
the Done when; the gates only check what they run.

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
  run waits and resumes the same conversation. The wait lasts until the reset agy announces
  ("Resets in 4h34m50s"); with none announced it is `waitMinutes`, repeated up to
  `maxRetries`: for a weekly limit raise those, or let the sequence stop.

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
  ([details](troubleshooting.md#switching-account-instead-of-waiting)). A fallback
  whose CLI has lost its login (agy asking for a new Google login) is skipped for the rest
  of the run, with one line in the journal and a notice that says how to log in; the next
  one carries on, or, with none left, the target goes back to Claude and waits for its
  reset. A wait ends early, within a minute, when an account becomes usable again
  ([details](troubleshooting.md#a-fallback-whose-login-is-gone)).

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

### Date format: `"dateFormat"`

Optional in `phasekit.json` (and `-DateFormat` on `dashboard`, `forecast`, `account`, and
`status`, Python version): `"dmy"` (default `dd/MM/yyyy`), `"mdy"`, `"iso"`, or a custom
pattern such as `"yyyy-MM-dd HH:mm"`. `phasekit lint` warns if lowercase `mm` appears without
`HH` or `MM`, since `mm` means minutes rather than month.

### The other keys

Explained where they are used; their defaults, in one place:

| Key | Default | What it does |
|---|---|---|
| `"mainBranch"` | detected | The branch targets start from and merge into. Unset, it is `origin`'s default branch, else `main`, else `master`. |
| `"planSections"` | `["Done when"]` | The labels every task section must have; lint checks them ([guide](guide.md#writing-the-plan-draft-and-lint)). |
| `"planReferenceLabel"` | `"Reference"` | The label lint reads a task's citations after; `""` turns the check off ([writing a plan](writing-a-plan.md#cite-what-the-task-builds-on)). |
| `"lintBeforeAuto"` | `true` | `phasekit auto` lints first and does not start on an error ([guide](guide.md#writing-the-plan-draft-and-lint)). |
| `"preflight"` | `true` | `phasekit auto` runs `phasekit doctor` first and does not start on an error ([guide](guide.md#before-a-sequence-starts-phasekit-doctor)). |
| `"permissionMode"` | `"bypassPermissions"` | The Claude Code permission mode a session that writes code runs in. `"bypassPermissions"` checks nothing. `"auto"` has Claude Code's classifier review each action and refuse the risky ones: safer, but a refused step can leave a target stopped for a person, and the mode needs a plan and a model that offer it. The reviewer and the arbiter stay read-only either way; Antigravity sessions are not affected ([README](../README.md#what-the-agent-is-allowed-to-do)). |
| `"stallMinutes"` | `45` | Minutes with a silent log before a run is stopped and resumed; 0 is off. While the guard is on, Claude Code's ten-minute cap on background work after a session's last turn is lifted, so the guard alone stops what has gone silent; a `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS` you set is kept ([guide](guide.md#watching-a-run-that-is-not-talking)). |
| `"noProgressMinutes"` | `120` | Agent minutes with no change to the tree before the watchdog acts; 0 is off ([guide](guide.md#watching-a-run-that-is-not-talking)). |
| `"resumeAtLogon"` | `false` | `phasekit auto` registers a logon task that resumes the sequence after a reboot ([guide](guide.md#stopping-for-a-person-on-purpose-pauseafter)). |
| `"keepAwake"` | `false` | The machine does not sleep on its own while a sequence runs ([guide](guide.md#stopping-for-a-person-on-purpose-pauseafter)). |
| `"pauseGroup"` | `[]` | The other projects (their folder or their `phasekit.json`, relative to this one) that `phasekit pause` and `resume` hold and lift with this one: the idle ones are paused first, the running one last, so a script that runs the projects one after the other does not start the next ([troubleshooting](troubleshooting.md#when-a-program-runs-phasekit-resume--nostart-and-pausegroup)). |

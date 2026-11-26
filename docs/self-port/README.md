# The self-port: phasekit rewriting itself in Python

This folder holds the plan phasekit followed to rewrite itself in Python, for version 2.0.0.
The PowerShell version of phasekit (now the legacy version, see
[../legacy-pwsh.md](../legacy-pwsh.md)) ran it unattended, task by task, on this repository:
each task on its own branch, gated, reviewed and merged by phasekit itself.

| File | What it is |
| --- | --- |
| [PLAN.md](PLAN.md) | The plan: why, the decisions, the invariants, every task and the ledger (§12) |
| [PROMPTS.md](PROMPTS.md) | What each session was told, verbatim |
| [AGENT-RULES.md](AGENT-RULES.md) | How the agents had to behave while doing it |
| [phasekit.json](phasekit.json) | The configuration of the run: the gates, the models, the sequence |

The plan also carries the fixes 1.7 to 1.17 to weaknesses found while phasekit was in use, a
cleanup (4.6) and an end-to-end acceptance check (4.7). The acceptance report is
[../acceptance-2.0.md](../acceptance-2.0.md); how far the Python version follows the
PowerShell one, and where it departs from it, is in [../port-notes.md](../port-notes.md).

Citations such as "PLAN.md 1.14" in the code, the tests and the other documents refer to
tasks of the plan in this folder.

The configuration still works from here: its paths point back at the repository root, so
`phasekit gates -Config docs/self-port/phasekit.json` and
`phasekit lint -Config docs/self-port/phasekit.json`, run from the root, check the repository
with the same gates the sequence used.

"""
The phasekit command line: the Python counterpart of the param block and the command switch
of bin/phasekit.ps1.

It takes the same words in the same places: `phasekit <command> [<phase>] [<item>]` and the
named parameters, in any order. Each parameter has two spellings:

- the pwsh one, `-DryRun`, `-Follow`, `-Text <value>`, case-insensitive as in PowerShell, so
  one contract test drives both implementations (PLAN.md 2.2);
- the usual Python one, `--dry-run`, `--follow`, `--text <value>` or `--text=<value>`.

Every command of `Show-Help` is here. A command not ported yet says so on stderr and exits 2;
each port task of PLAN.md Phase 3 replaces its entries in HANDLERS.
"""

from __future__ import annotations

import argparse
import platform
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from phasekit import config as config_module
from phasekit import plan as plan_module
from phasekit.helptext import HELP_TEXT

# The commands of Show-Help in bin/phasekit.ps1, in its order.
COMMANDS: tuple[str, ...] = (
    "init", "draft", "lint", "doctor", "models", "run", "reply", "continue", "finish", "check",
    "merge", "status", "dashboard", "steps", "spend", "forecast", "gates", "auto", "logs",
    "account", "review", "lessons", "pause", "resume", "version",
)

# The other names the pwsh command switch accepts. `help` is also what a missing or unknown
# command runs, as in pwsh (its `default` branch).
ALIASES: dict[str, str] = {"dash": "dashboard", "plan": "steps"}
HELP = "help"


@dataclass(frozen=True)
class Option:
    """One named parameter of bin/phasekit.ps1."""

    name: str  # the pwsh spelling, without the dash: DryRun
    kind: Literal["switch", "string", "int"]

    @property
    def flag(self) -> str:
        """The Python spelling: DryRun -> --dry-run."""
        return "--" + re.sub(r"(?<!^)(?=[A-Z])", "-", self.name).lower()

    @property
    def dest(self) -> str:
        return self.flag[2:].replace("-", "_")


# The named parameters of bin/phasekit.ps1, in its order. -Targets is [string[]] there, but a
# command line through `pwsh -File` hands it one string, "4.2,4.3", which Get-AutoSequence
# splits on commas; here it is that one string too.
OPTIONS: tuple[Option, ...] = (
    Option("Text", "string"),
    Option("File", "string"),
    Option("Config", "string"),
    Option("Model", "string"),
    Option("Effort", "string"),
    Option("MaxRetries", "int"),
    Option("WaitMinutes", "int"),
    Option("Session", "string"),
    Option("NoBranch", "switch"),
    Option("Detach", "switch"),
    Option("DryRun", "switch"),
    Option("Follow", "switch"),
    Option("Full", "switch"),
    Option("Watch", "switch"),
    Option("Json", "switch"),
    Option("NoFollow", "switch"),
    Option("Targets", "string"),
    Option("Push", "switch"),
    Option("Force", "switch"),
    Option("Live", "switch"),
)

_BY_PWSH_NAME: dict[str, Option] = {o.name.lower(): o for o in OPTIONS}

Handler = Callable[[argparse.Namespace], int]


def normalize_argv(argv: Sequence[str]) -> list[str]:
    """
    Rewrites the pwsh spelling of every named parameter into the Python one, case-insensitively:
    `-DryRun` -> `--dry-run`, `-text hello` -> `--text=hello`. A value is joined to its flag so
    that one starting with a dash (`-Text -x`) is still taken as the value, as pwsh takes it.
    Everything else, `--` and what follows it included, is left for argparse.
    """
    out: list[str] = []
    i = 0
    while i < len(argv):
        token = argv[i]
        i += 1
        if token == "--":
            out.extend(argv[i - 1:])
            break
        option = _BY_PWSH_NAME.get(token[1:].lower()) if token.startswith("-") and not token.startswith("--") else None
        if option is None:
            out.append(token)
        elif option.kind == "switch":
            out.append(option.flag)
        elif i < len(argv):
            out.append(f"{option.flag}={argv[i]}")
            i += 1
        else:
            out.append(option.flag)  # no value: argparse reports it
    return out


def build_parser() -> argparse.ArgumentParser:
    # No -h/--help and no abbreviations: pwsh has neither, and `phasekit help` is the help.
    parser = argparse.ArgumentParser(prog="phasekit", add_help=False, allow_abbrev=False)
    parser.add_argument("command", nargs="?", default=HELP)
    parser.add_argument("phase", nargs="?")
    parser.add_argument("item", nargs="?")
    for option in OPTIONS:
        if option.kind == "switch":
            parser.add_argument(option.flag, dest=option.dest, action="store_true")
        else:
            parser.add_argument(option.flag, dest=option.dest, type=int if option.kind == "int" else str)
    return parser


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """The command line as bin/phasekit.ps1 binds it: positionals and parameters in any order."""
    return build_parser().parse_intermixed_args(normalize_argv(argv))


def resolve_command(word: str) -> str:
    """The command a word runs: case-insensitive, aliases followed, anything unknown is help."""
    name = word.lower()
    name = ALIASES.get(name, name)
    return name if name in HANDLERS else HELP


def not_ported(args: argparse.Namespace) -> int:
    print(f"phasekit {args.command}: not ported yet", file=sys.stderr)
    return 2


def write_stdout(text: str) -> None:
    """Text on stdout as UTF-8, whatever the console's code page: the help has an em dash."""
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()


def version_line() -> str:
    """Get-PhaseKitVersionLine: "phasekit 1.0.0 (python 3.13.1, Windows-11-10.0.26100-SP0)"."""
    return f"phasekit {config_module.VERSION} (python {platform.python_version()}, {platform.platform()})"


def run_help(args: argparse.Namespace) -> int:
    write_stdout(HELP_TEXT)
    return 0


def run_version(args: argparse.Namespace) -> int:
    write_stdout(version_line() + "\n")
    return 0


def load_or_report(args: argparse.Namespace) -> config_module.Config | None:
    """The config, or None once a config that cannot be used is reported as Invoke-Lint does."""
    try:
        return config_module.load_config(args.config)
    except config_module.ConfigError as exc:
        write_stdout(f"\n  ERROR    phasekit.json            {exc}\n\n")
        return None


def run_lint(args: argparse.Namespace) -> int:
    """Invoke-Lint: the plan checked mechanically, no model, nothing changed. Exit 1 on an error."""
    cfg = load_or_report(args)
    if cfg is None:
        return 1
    findings = plan_module.lint_plan(cfg)
    errors = sum(1 for f in findings if f.level == "error")
    warnings = sum(1 for f in findings if f.level == "warning")
    out = [""] + [plan_module.format_finding(f.level.upper(), f.where, f.message) for f in findings]
    if findings:
        out.append("")
    if errors:
        out += [f"  {errors} error(s), {warnings} warning(s). Fix the errors before running the plan.", ""]
        write_stdout("\n".join(out) + "\n")
        return 1
    tasks = plan_module.count_ledger_tasks(cfg.plan)
    out += [f"  The plan checks out: {tasks} task(s), {warnings} warning(s).", ""]
    write_stdout("\n".join(out) + "\n")
    return 0


@dataclass
class DoctorFinding:
    level: str
    where: str
    message: str
    fix: str


def run_doctor(args: argparse.Namespace) -> int:
    """
    Invoke-Doctor, as far as PLAN.md 3.3 takes it: the sequence and the plan lint of
    Get-DoctorFindings. An error among them refuses as pwsh refuses; with none, the checks
    still to port (models, logins, agy, gates, git: PLAN.md 3.10) leave no verdict to give.
    """
    cfg = load_or_report(args)
    if cfg is None:
        return 1
    findings: list[DoctorFinding] = []
    try:
        plan_module.auto_sequence(cfg)
    except plan_module.SequenceError as exc:
        findings.append(DoctorFinding("error", "autoSequence", str(exc),
                                      "phasekit lint   says what is wrong with the sequence"))
    lint = plan_module.lint_plan(cfg)
    findings += [DoctorFinding("error", f.where, f.message, "phasekit lint   shows every finding; fix the plan")
                 for f in lint if f.level == "error"]
    lint_warnings = sum(1 for f in lint if f.level == "warning")
    if lint_warnings:
        findings.append(DoctorFinding("warning", "the plan", f"{lint_warnings} lint warning(s)",
                                      "phasekit lint   shows them"))
    errors = sum(1 for f in findings if f.level == "error")
    if not errors:
        return not_ported(args)
    warnings = sum(1 for f in findings if f.level == "warning")
    out = [""]
    for f in findings:
        out.append(plan_module.format_finding(f.level.upper(), f.where, f.message))
        out.append(plan_module.format_finding("", "", f"fix: {f.fix}"))
    out += ["", f"  {errors} error(s), {warnings} warning(s). phasekit auto would refuse to start.", ""]
    write_stdout("\n".join(out) + "\n")
    return 1


HANDLERS: dict[str, Handler] = {name: not_ported for name in (*COMMANDS, HELP)}
HANDLERS.update({HELP: run_help, "version": run_version, "lint": run_lint, "doctor": run_doctor})


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    args.command = resolve_command(args.command)
    return HANDLERS[args.command](args)

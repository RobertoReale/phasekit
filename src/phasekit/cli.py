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
import fnmatch
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from phasekit import accounts as accounts_module
from phasekit import config as config_module
from phasekit import gates as gates_module
from phasekit import git as git_module
from phasekit import lessons as lessons_module
from phasekit import models as models_module
from phasekit import plan as plan_module
from phasekit import prompt as prompt_module
from phasekit import streams as streams_module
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


@dataclass
class NamedModel:
    key: str
    spec: str


MODEL_SPEC = re.compile(r"^(agy:)?[\w.-]+(/[\w-]+)?$", re.IGNORECASE)


def _unique_specs(models: list[NamedModel]) -> str:
    """`Select-Object -Unique` (case-sensitive) of the specs, joined with ", "."""
    return ", ".join(dict.fromkeys(m.spec for m in models))


def _login_fix(directory: str) -> str:
    return f"$env:CLAUDE_CONFIG_DIR = '{directory}'; claude auth login"


def _named_models(cfg: config_module.Config, seq: list[models_module.SequenceEntry]) -> list[NamedModel]:
    """The models a run may use, and the setting that names each: Get-DoctorFindings' $named."""
    named: list[NamedModel] = []

    def note(key: str, spec: object) -> None:
        if config_module.ps_truthy(spec) and not git_module.same(config_module.ps_str(spec), "same"):
            named.append(NamedModel(key, config_module.ps_str(spec)))

    review_on = config_module.ps_truthy(cfg.review) or any(s.review is True for s in seq)
    note("model", cfg.model)
    for k, v in (cfg.tiers or {}).items():
        note(f"tiers.{k}", v)
    if review_on:
        for m in cfg.review_models:
            note("reviewModel", m)
    if config_module.ps_truthy(cfg.arbiter):
        note("arbiterModel", cfg.arbiter_model)
    for m in cfg.fix_rounds:
        note("fixRounds", m)
    for m in cfg.limit_fallback:
        note("limitFallback", m)
    for s in seq:
        note(f"autoSequence {s.target}", s.model)
    return named


def _claude_findings(cfg: config_module.Config, claude_models: list[NamedModel]) -> list[DoctorFinding]:
    """The Claude CLI, then a login for every account the run may switch to."""
    if not claude_models:
        return []
    if not shutil.which("claude"):
        return [DoctorFinding("error", "claude",
                              f"{_unique_specs(claude_models)} need the Claude Code CLI (claude), which is not on PATH",
                              "install it: https://code.claude.com/docs/en/setup")]
    out: list[DoctorFinding] = []
    accounts = accounts_module.claude_accounts() if config_module.ps_truthy(cfg.switch_accounts) else []
    if accounts:
        bad = [a for a in accounts if not accounts_module.claude_logged_in(a.dir)]
        for a in bad:
            level = "error" if len(bad) == len(accounts) else "warning"
            then = "and no other account is" if level == "error" else "so the sequence will not switch to it"
            out.append(DoctorFinding(level, f"account {a.name}", f"is not logged in ({a.dir}), {then}",
                                     _login_fix(a.dir)))
    else:
        a = accounts_module.active_account()
        if not accounts_module.claude_logged_in(a.dir if a.chosen else ""):
            out.append(DoctorFinding("error", f"account {a.name}",
                                     f"is not logged in, and {_unique_specs(claude_models)} run under it",
                                     _login_fix(a.dir) if a.chosen else "claude auth login"))
    return out


def _agy_findings(agy_models: list[NamedModel], agy_exe: str | None) -> list[DoctorFinding]:
    """The Antigravity CLI, then every slug against the models `agy models` lists."""
    if not agy_models:
        return []
    if not agy_exe:
        return [DoctorFinding("error", "agy",
                              f"{_unique_specs(agy_models)} need the Antigravity CLI (agy), which is not installed",
                              "install it: https://antigravity.google/docs/getting-started?tab=cli")]
    try:
        done = subprocess.run([agy_exe, "models"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, check=False)
        lines, code = done.stdout.decode("utf-8", errors="replace").splitlines(), done.returncode
    except OSError as exc:
        lines, code = [str(exc)], 1
    if code != 0:
        last = ([line for line in lines if line.strip()] or [""])[-1]
        return [DoctorFinding("error", "agy", f"agy models failed (exit {code}): {last}",
                              "run  agy models  in a terminal: agy may need a login")]
    known = {re.split(r"\s+", line.strip())[0].lower() for line in lines if line.strip()}
    out: list[DoctorFinding] = []
    for m in agy_models:
        slug = re.sub(r"/.*$", "", re.sub(r"^agy:", "", m.spec, flags=re.IGNORECASE))
        if slug.lower() not in known:
            out.append(DoctorFinding("error", m.key, f"'{m.spec}': agy has no model '{slug}'",
                                     "agy models   lists the ids this account has; name one of those"))
    return out


def doctor_findings(cfg: config_module.Config) -> tuple[list[DoctorFinding], list[NamedModel], str | None]:
    """
    Get-DoctorFindings without -Live: everything a sequence needs, checked for free. Also
    returns the agy models and the agy executable, which -Live would run.
    """
    findings: list[DoctorFinding] = []
    seq: list[models_module.SequenceEntry] = []
    try:
        seq = models_module.auto_sequence(cfg)
    except models_module.SequenceError as exc:
        findings.append(DoctorFinding("error", "autoSequence", str(exc),
                                      "phasekit lint   says what is wrong with the sequence"))

    claude_models: list[NamedModel] = []
    agy_models: list[NamedModel] = []
    for m in _named_models(cfg, seq):
        if not MODEL_SPEC.search(m.spec):
            findings.append(DoctorFinding(
                "error", m.key, f"'{m.spec}' is not a model name",
                'write a model ("sonnet"), a model and effort ("opus/xhigh") or "agy:<id>" (agy models lists the ids)'))
            continue
        (agy_models if models_module.agent_backend(m.spec) == "agy" else claude_models).append(m)

    findings += _claude_findings(cfg, claude_models)
    agy_exe = models_module.agy_executable() if agy_models else None
    findings += _agy_findings(agy_models, agy_exe)

    for g in cfg.gates:
        given = g if isinstance(g, dict) else {}
        cwd = given.get("cwd")
        if not config_module.ps_truthy(g) or not config_module.ps_truthy(cwd):
            continue
        if not os.path.exists(os.path.join(cfg.config_dir, config_module.ps_str(cwd))):
            findings.append(DoctorFinding("warning", f"gate '{config_module.ps_str(given.get('name'))}'",
                                          f"runs in {config_module.ps_str(cwd)}, which does not exist",
                                          "create it, or correct the gate's cwd in phasekit.json"))

    lint = plan_module.lint_plan(cfg)
    findings += [DoctorFinding("error", f.where, f.message, "phasekit lint   shows every finding; fix the plan")
                 for f in lint if f.level == "error"]
    lint_warnings = sum(1 for f in lint if f.level == "warning")
    if lint_warnings:
        findings.append(DoctorFinding("warning", "the plan", f"{lint_warnings} lint warning(s)",
                                      "phasekit lint   shows them"))

    status = git_module.dirty_lines(cfg, quiet=True)
    if status.code != 0:
        findings.append(DoctorFinding("error", "git", f"{cfg.code_dir} is not a git repository",
                                      "git init, or point codeDir in phasekit.json at the repository"))
    elif status.lines:
        findings.append(DoctorFinding(
            "warning", "git", f"the tree has {len(status.lines)} uncommitted change(s)",
            "commit or stash them, unless they are the unfinished work of the target auto will resume"))
    return findings, agy_models, agy_exe


def _live_finding(cfg: config_module.Config, agy_models: list[NamedModel], agy_exe: str | None) -> DoctorFinding:
    """
    `doctor -Live`: one read-only Antigravity run, as the reviewer runs - plan mode, and one git
    command, which the allow rule must let through. What no free check can see.
    """
    pick = next((m for m in agy_models if m.key == "reviewModel"), agy_models[0] if agy_models else None)
    if pick is None or not agy_exe:
        return DoctorFinding("info", "-Live", "no agy: model in use, so there is no Antigravity run to try", "")
    prompt = (models_module.agy_read_only_note() + "\n\nThis is a check that you can run one git command. "
              "Run exactly  git log --oneline -1  and reply with its output and nothing else.")
    claude_args = ["-p", prompt, "--model", pick.spec, "--effort", cfg.review_effort, "--output-format",
                   "stream-json", "--verbose", "--allowedTools", "Read", "Grep", "Glob", "Bash(git diff:*)",
                   "Bash(git log:*)", "Bash(git show:*)", "Bash(git status:*)", "Bash(git blame:*)",
                   "--disallowedTools", "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch"]
    try:
        cmd = models_module.convert_to_agent_command(claude_args, config_module.ps_truthy(cfg.agy_credits))
        done = subprocess.run(models_module.command_line(cmd.exe, cmd.args), cwd=cfg.code_dir,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, check=False)
        lines, code = done.stdout.decode("utf-8", errors="replace").splitlines(), done.returncode
    except (OSError, RuntimeError) as exc:
        lines, code = [str(exc)], 1
    tail = "\n".join(lines)
    response = ""
    for d in models_module._json_lines(tail):
        if models_module._eq(d["event"], "result") and config_module.ps_truthy(d.get("result")):
            result = d["result"]
            response = config_module.ps_str(result.get("response") if isinstance(result, dict) else None)
    denial = models_module.agy_denial(tail)
    last = ([line for line in lines if line.strip()] or [""])[-1]
    where = f"-Live {pick.spec}"
    if denial.denied:
        return DoctorFinding("error", where, f"the read-only run was refused a command: {denial.command}",
                             "agy --version: a new agy may read the allow rule differently "
                             "(AgyReadOnlyRegex in lib/PhaseKit.ps1)")
    if code != 0:
        return DoctorFinding("error", where, f"the read-only run failed (exit {code}): {last}",
                             "run agy yourself with that model: it may need a login or quota")
    if not response.strip():
        return DoctorFinding("error", where, "the read-only run ended with no answer",
                             "run agy yourself with that model and see what it says")
    first = re.split(r"\r?\n", response.strip())[0]
    return DoctorFinding("info", where, f"a read-only run answered: {first}", "")


def run_doctor(args: argparse.Namespace) -> int:
    """
    Invoke-Doctor: what a sequence needs, checked before it starts and without spending quota.
    Exit 1 on an error, 0 otherwise. -Live spends one short read-only Antigravity run.
    """
    cfg = load_or_report(args)
    if cfg is None:
        return 1
    findings, agy_models, agy_exe = doctor_findings(cfg)
    if args.live:
        findings.append(_live_finding(cfg, agy_models, agy_exe))
    errors = sum(1 for f in findings if f.level == "error")
    warnings = sum(1 for f in findings if f.level == "warning")
    out = [""]
    for f in findings:
        out.append(plan_module.format_finding("OK" if f.level == "info" else f.level.upper(), f.where, f.message))
        if f.fix:
            out.append(plan_module.format_finding("", "", f"fix: {f.fix}"))
    if findings:
        out.append("")
    if errors:
        out += [f"  {errors} error(s), {warnings} warning(s). phasekit auto would refuse to start.", ""]
        write_stdout("\n".join(out) + "\n")
        return 1
    out += [f"  Ready: {warnings} warning(s).", ""]
    write_stdout("\n".join(out) + "\n")
    return 0


def load_or_throw(args: argparse.Namespace) -> config_module.Config | None:
    """
    The config, or None once a config that cannot be used is reported as pwsh's uncaught
    throw reports it: the message on stderr (the caller exits 1).
    """
    try:
        return config_module.load_config(args.config)
    except config_module.ConfigError as exc:
        throw(str(exc))
        return None


def throw(message: str) -> None:
    """A pwsh `throw` nobody catches: the message on stderr. The command then exits 1."""
    sys.stdout.flush()
    print(message, file=sys.stderr, flush=True)


def run_check(args: argparse.Namespace) -> int:
    """`check`: the merge preconditions of a phase (Test-PhaseReady), reported. Changes nothing."""
    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    if not args.phase:
        throw("Which phase? e.g.  phasekit check 0")
        return 1
    try:
        r = git_module.phase_ready(cfg, args.phase)
    except git_module.GitError as exc:
        throw(str(exc))
        return 1
    out = [""]
    if r.ok:
        out.append(f"  Phase {args.phase} is ready to merge (gates not run — use 'phasekit merge').")
    else:
        out += [f"  BLOCKED  {p}" for p in r.problems]
    out.append("")
    write_stdout("\n".join(out) + "\n")
    return 0 if r.ok else 1


@dataclass
class PauseState:
    since: datetime | None
    target: str
    command: str


def pause_state(cfg: config_module.Config) -> PauseState | None:
    """Get-PauseState: None when the sequence is not paused. A marker that cannot be read still is."""
    path = os.path.join(cfg.log_dir, "auto-paused.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8-sig") as f:
            p = json.load(f)
    except (OSError, ValueError):
        p = None
    if not isinstance(p, dict) or not p:
        return PauseState(None, "", "")
    return PauseState(config_module.parse_datetime(p.get("since")), config_module.ps_str(p.get("target")),
                      config_module.ps_str(p.get("command")))


def run_status(args: argparse.Namespace) -> int:
    """Invoke-Status: the repository, the account, the tree, the ledger and the last log. Exit 0."""
    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    out = ["", f"  {cfg.config_path}", f"  Code repo : {cfg.code_dir}",
           f"  Branch    : {git_module.current_branch(cfg)}"]

    account = accounts_module.active_account()
    how = "chosen with phasekit account" if account.chosen else "from CLAUDE_CONFIG_DIR"
    out.append(f"  Account   : {account.name}  ({how})")

    paused = pause_state(cfg)
    if paused:
        where = f" at {paused.target}" if paused.target else ""
        when = f", since {paused.since.strftime('%d/%m %H:%M')}" if paused.since else ""
        out.append(f"  Sequence  : PAUSED{where}{when} - phasekit resume carries on")

    dirty = git_module.dirty_lines(cfg).lines
    if dirty:
        out.append("  Tree      : dirty")
        out += [f"              {d}" for d in dirty]
    else:
        out.append("  Tree      : clean")

    if args.phase:
        base = git_module.first_line(git_module.base_file(cfg, args.phase))
        if base is not None:
            out += ["", f"  Commits on this phase (since {base[:7]}):"]
            out += git_module.git(cfg.code_dir, "--no-pager", "log", "--oneline", f"{base}..HEAD").lines
        pin = git_module.first_line(os.path.join(cfg.log_dir, f"phase-{git_module.safe_name(args.phase)}.session"))
        if pin:
            out += ["", f"  Pinned session: {pin}"]

    if os.path.exists(cfg.plan):
        ledger = [line for line in plan_module.read_lines(cfg.plan) if re.search(r"^\s*- \[( |x)\]", line, re.I)]
        if ledger:
            ticked = [bool(re.search(r"^\s*- \[x\]", line, re.I)) for line in ledger]
            out += ["", f"  Ledger    : {sum(ticked)} of {len(ledger)} tasks ticked"]
            out += ["              [{}] {}".format("x" if t else " ",
                                                   re.sub(r"^\s*- \[( |x)\]\s*", "", line, flags=re.I))
                    for line, t in zip(ledger, ticked, strict=True)]

    last = newest_log(cfg.log_dir)
    if last:
        name, mtime = last
        out += ["", f"  Last log  : {name}  ({mtime.strftime('%m/%d/%Y %H:%M:%S')})"]

    running = git_module.process_count("claude")
    if running:
        out.append(f"  claude    : {running} process(es) on this machine, interactive sessions included")
    else:
        out.append("  claude    : none running (a run waiting out a usage limit also looks like this)")
    out += ["  How far along, and how much longer:  phasekit dashboard", ""]
    write_stdout("\n".join(out) + "\n")
    return 0


def run_gates(args: argparse.Namespace) -> int:
    """`gates`: every gate, without an agent, then the verdict. Exit 0 when all of them passed."""
    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    write_stdout("\n")
    failed = gates_module.run_gates(cfg)
    write_stdout("\n")
    if failed == 0:
        write_stdout("All gates green.\n")
        return 0
    write_stdout(f"{failed} gate(s) failing.\n")
    return 1


def run_lessons(args: argparse.Namespace) -> int:
    """`lessons` (list), `lessons add -Text|-File`, `lessons drop <id> [-Text why]` (Invoke-Lessons)."""
    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    try:
        return lessons_module.run_lessons(cfg, args.phase, args.item, args.text, args.file)
    except (lessons_module.LessonsError, OSError) as exc:
        throw(str(exc))
        return 1


def run_logs(args: argparse.Namespace) -> int:
    """`logs [-Follow] [-Full]`: the newest log as a person reads it, or followed live (Invoke-Logs)."""
    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    try:
        return streams_module.invoke_logs(cfg, follow=bool(args.follow), full=bool(args.full))
    except (streams_module.StreamError, OSError) as exc:
        throw(str(exc))
        return 1


def run_models(args: argparse.Namespace) -> int:
    """
    `models`: which model and effort each target of the sequence runs on, and why, then the
    review, fix-round, fallback and arbiter settings. pwsh greys the targets already done
    (Test-TargetDone); the port prints no colour, so it does not ask.
    """
    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    try:
        sequence = models_module.auto_sequence(cfg)
    except models_module.SequenceError as exc:
        throw(str(exc))
        return 1
    label = models_module.format_model_label
    out = [""]
    for entry in sequence:
        p = models_module.resolve_target_model(cfg, entry)
        out.append(f"  {entry.target:<8} {label(p.model, p.effort):<34} {p.source}")
    out.append("")
    reviewers = ", ".join(label(m, cfg.review_effort) for m in cfg.review_models)
    out.append("  review: {}   fixRounds: {}   switchAccounts: {}   limitFallback: {}".format(
        reviewers if cfg.review else "off",
        ", ".join(cfg.fix_rounds) if cfg.fix_rounds else "none",
        "on" if cfg.switch_accounts else "off",
        ", ".join(cfg.limit_fallback) if cfg.limit_fallback else "none (wait for the reset)"))
    out.append("  arbiter: {}".format(
        label(cfg.arbiter_model, cfg.arbiter_effort) if cfg.arbiter else "off (questions wait for a person)"))
    out.append("")
    write_stdout("\n".join(out) + "\n")
    return 0


def initialize_run(args: argparse.Namespace) -> config_module.Config:
    """
    Initialize-Run: the config with this run's overrides, the log folder made, and the working
    folder entered (a relative -File or path resolves against it, as after pwsh's Set-Location).
    """
    try:
        cfg = config_module.load_config(args.config)
    except config_module.ConfigError as exc:
        raise prompt_module.PromptError(str(exc)) from exc
    if args.model:
        cfg.model = args.model
    if args.effort:
        cfg.effort = args.effort
    if args.max_retries:
        cfg.max_retries = args.max_retries
    if args.wait_minutes:
        cfg.wait_minutes = args.wait_minutes
    os.makedirs(cfg.log_dir, exist_ok=True)
    if not os.path.isdir(cfg.working_dir):
        raise prompt_module.PromptError(f"Cannot find path '{cfg.working_dir}' because it does not exist.")
    os.chdir(cfg.working_dir)
    return cfg


@dataclass
class _Awake:
    depth: int = 0
    process: subprocess.Popen[bytes] | None = None
    warned: bool = False


_AWAKE = _Awake()
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def set_machine_awake(off: bool = False) -> None:
    """
    Set-MachineAwake: asks the system, not the display, to stay up while a run is in flight,
    counting nested callers. Windows takes a thread execution state; macOS and Linux hold the
    request in an idle child (`caffeinate`, `systemd-inhibit`). A machine with no way to ask
    is said once, and the run goes on.
    """
    if off:
        _AWAKE.depth = max(0, _AWAKE.depth - 1)
        if _AWAKE.depth > 0:
            return
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
            except Exception:  # pwsh's bare catch
                pass
        elif _AWAKE.process is not None:
            try:
                _AWAKE.process.kill()
                _AWAKE.process.wait()
            except OSError:
                pass
            _AWAKE.process = None
        return

    _AWAKE.depth += 1
    if _AWAKE.depth > 1:
        return

    if sys.platform == "win32":
        try:
            import ctypes
            # [void], as pwsh: a refused request returns 0 and is not reported, only a failure to call.
            ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
        except Exception:  # pwsh's bare catch
            gates_module.write_host("  Could not ask Windows to stay awake - a long wait may be cut short by sleep.")
        return

    if sys.platform == "darwin":
        holder: tuple[str, list[str]] | None = ("caffeinate", ["-s", "-w", str(os.getpid())])
    elif sys.platform.startswith("linux"):
        holder = ("systemd-inhibit", ["--what=idle:sleep", "--who=phasekit", "--why=unattended run",
                                      "--mode=block", "sleep", "infinity"])
    else:
        holder = None

    if holder is None or shutil.which(holder[0]) is None:
        if not _AWAKE.warned:
            what = f"{holder[0]} is not installed" if holder else "this platform offers no way to ask"
            gates_module.write_host(f"  Cannot keep the machine awake ({what}). A long wait may be cut short by sleep.")
            _AWAKE.warned = True
        return

    try:
        # The holder prints nothing; its streams are detached so it cannot hold our stdout open.
        _AWAKE.process = subprocess.Popen([holder[0], *holder[1]], stdin=subprocess.DEVNULL,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        gates_module.write_host(f"  {holder[0]} would not start - a long wait may be cut short by sleep.")


def run_agent(args: argparse.Namespace) -> int:
    """
    `run`, `reply`, `continue` and `finish` (Invoke-Run): the prompt and the claude command
    line. Only -DryRun is ported, which prints both and starts nothing; the run itself is
    PLAN.md 3.13's. As in pwsh, the machine is asked to stay awake around it, even for a dry run.
    """
    if not args.dry_run or args.detach:
        return not_ported(args)
    set_machine_awake()
    try:
        return _invoke_run(args)
    finally:
        set_machine_awake(off=True)


def _invoke_run(args: argparse.Namespace) -> int:
    """Invoke-Run, -DryRun only."""
    mode = args.command
    try:
        if not args.phase:
            raise prompt_module.PromptError(f"Which phase? e.g.  phasekit {mode} 0")
        cfg = initialize_run(args)
        common = prompt_module.common_args(cfg)
        session = args.session
        if mode == "run":
            prompt = prompt_module.build_phase_prompt(cfg, args.phase)
            first = ["-p", prompt, *common]
        elif mode == "reply":
            text = args.text
            if args.file:
                if not os.path.exists(args.file):
                    raise prompt_module.PromptError(
                        f"Answer file not found: {args.file}. Write the answer into that file first, "
                        'or pass the answer inline with -Text "...".')
                text = lessons_module._read_text(pathlib.Path(args.file))
            if not text:
                raise prompt_module.PromptError('Nothing to say. Pass -Text "..." or -File path.')
            session = session or prompt_module.pinned_session(cfg, args.phase)
            prompt = text
            first = prompt_module.resumed_command(prompt_module.resume_args(session), prompt, common)
        elif mode == "continue":
            session = session or prompt_module.pinned_session(cfg, args.phase)
            prompt = prompt_module.CONTINUE_PROMPT
            first = prompt_module.resumed_command(prompt_module.resume_args(session), prompt, common)
        else:
            prompt = prompt_module.orphaned_work_prompt(cfg, args.phase)
            first = ["-p", prompt, *common]
    except (prompt_module.PromptError, git_module.GitError, OSError) as exc:
        throw(str(exc))
        return 1
    write_stdout(prompt_module.clean(f"\n--- prompt ---\n{prompt}\n--- command ---\nclaude {' '.join(first)}\n"))
    return 0


def newest_log(log_dir: str) -> tuple[str, datetime] | None:
    """The `*.log` in the log folder written last, and when: its name and its local time."""
    try:
        entries = [e for e in os.scandir(log_dir) if fnmatch.fnmatch(e.name.lower(), "*.log")]
    except OSError:
        return None
    if not entries:
        return None
    newest = max(sorted(entries, key=lambda e: e.name), key=lambda e: e.stat().st_mtime)
    return newest.name, datetime.fromtimestamp(newest.stat().st_mtime)


HANDLERS: dict[str, Handler] = {name: not_ported for name in (*COMMANDS, HELP)}
HANDLERS.update({HELP: run_help, "version": run_version, "lint": run_lint, "doctor": run_doctor,
                 "status": run_status, "check": run_check, "gates": run_gates, "lessons": run_lessons,
                 "models": run_models, "run": run_agent, "reply": run_agent, "continue": run_agent,
                 "finish": run_agent, "logs": run_logs})


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    args.command = resolve_command(args.command)
    return HANDLERS[args.command](args)

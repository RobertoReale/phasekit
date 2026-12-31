"""
The phasekit command line: the Python counterpart of the param block and the command switch
of legacy/pwsh/bin/phasekit.ps1.

It takes the same words in the same places: `phasekit <command> [<phase>] [<item>]` and the
named parameters, in any order. Each parameter has two spellings:

- the pwsh one, `-DryRun`, `-Follow`, `-Text <value>`, case-insensitive as in PowerShell, so
  one contract test drives both implementations (PLAN.md 2.2);
- the usual Python one, `--dry-run`, `--follow`, `--text <value>` or `--text=<value>`.

Every command of `Show-Help` is here, each with its handler in HANDLERS.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import platform
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from phasekit import config as config_module

if TYPE_CHECKING:
    from phasekit import accounts as accounts_module
    from phasekit import forecast as forecast_module
    from phasekit import plan as plan_module
    from phasekit import run as run_module
    from phasekit import usage as usage_module

# Every handler imports the other modules it needs itself, when it runs, so a quick command
# (`--version`) does not pay for loading them all (test_cli_version_skips_heavy_submodule_imports).

# The other names the pwsh command switch accepts. `help` is also what a missing or unknown
# command runs, as in pwsh (its `default` branch).
ALIASES: dict[str, str] = {"dash": "dashboard", "plan": "steps"}
HELP = "help"


@dataclass(frozen=True)
class Option:
    """One named parameter of legacy/pwsh/bin/phasekit.ps1."""

    name: str  # the pwsh spelling, without the dash: DryRun
    kind: Literal["switch", "string", "int"]

    @property
    def flag(self) -> str:
        """The Python spelling: DryRun -> --dry-run."""
        return "--" + re.sub(r"(?<!^)(?=[A-Z])", "-", self.name).lower()

    @property
    def dest(self) -> str:
        return self.flag[2:].replace("-", "_")


# The named parameters of legacy/pwsh/bin/phasekit.ps1, in its order. -Targets is [string[]] there, but a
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
    Option("All", "switch"),
    Option("DateFormat", "string"),
    # The Python version's own.
    Option("NoStart", "switch"),
    Option("Issues", "string"),
)

_BY_PWSH_NAME: dict[str, Option] = {o.name.lower(): o for o in OPTIONS}
_BY_GNU_FLAG: dict[str, Option] = {o.flag: o for o in OPTIONS}

Handler = Callable[[argparse.Namespace], int]


def normalize_argv(argv: Sequence[str]) -> list[str]:
    """
    Rewrites the pwsh spelling of every named parameter into the Python one, case-insensitively:
    `-DryRun` -> `--dry-run`, `-text hello` -> `--text=hello`, and `--text -x` -> `--text=-x`.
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
        if token.startswith("--"):
            option = _BY_GNU_FLAG.get(token.lower()) if "=" not in token else None
        elif token.startswith("-"):
            option = _BY_PWSH_NAME.get(token[1:].lower())
        else:
            option = None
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
    """The command line as legacy/pwsh/bin/phasekit.ps1 binds it: positionals and parameters in any order."""
    return build_parser().parse_intermixed_args(normalize_argv(argv))


def resolve_command(word: str) -> str:
    """The command a word runs: case-insensitive, aliases followed, anything unknown is help."""
    name = word.lower()
    name = ALIASES.get(name, name)
    return name if name in HANDLERS else HELP


def write_stdout(text: str) -> None:
    """Text on stdout as UTF-8, whatever the console's code page: the help has an em dash."""
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()


def version_line() -> str:
    """Get-PhaseKitVersionLine: "phasekit 2.0.0 (python 3.13.1, Windows-11-10.0.26100-SP0)"."""
    return f"phasekit {config_module.VERSION} (python {platform.python_version()}, {platform.platform()})"


def run_help(args: argparse.Namespace) -> int:
    from phasekit.helptext import HELP_TEXT

    write_stdout(HELP_TEXT)
    return 0


def unknown_command(word: str) -> int:
    """
    A word that is no command: the help, and exit 2 as for an unknown parameter. pwsh showed the
    help with exit 0, so `phasekit atuo -Detach` in a script or a scheduled task looked like a
    sequence started.
    """
    import difflib

    close = difflib.get_close_matches(word.lower(), [*HANDLERS, *ALIASES], n=1, cutoff=0.6)
    hint = f" - did you mean  phasekit {close[0]} ?" if close else ""
    run_help(argparse.Namespace())
    sys.stdout.flush()
    print(f"phasekit: \"{word}\" is not a command{hint}", file=sys.stderr, flush=True)
    return 2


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
    from phasekit import plan as plan_module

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


def run_doctor(args: argparse.Namespace) -> int:
    """
    Invoke-Doctor: what a sequence needs, checked before it starts and without spending quota.
    Exit 1 on an error, 0 otherwise. -Live spends one short read-only Antigravity run.
    """
    from phasekit import plan as plan_module
    from phasekit.doctor import _live_finding, _profile_findings, doctor_findings

    cfg = load_or_report(args)
    if cfg is None:
        return 1
    findings, agy_models, agy_exe = doctor_findings(cfg)
    findings += _profile_findings()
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
    from phasekit import git as git_module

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


def run_pause(args: argparse.Namespace) -> int:
    """`pause` (Invoke-Pause): stop the sequence now; nothing restarts it until `resume`."""
    from phasekit import resilience as resilience_module

    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    if cfg.pause_group:
        return resilience_module.invoke_group_pause(cfg)
    return resilience_module.invoke_pause(cfg)


def run_resume(args: argparse.Namespace) -> int:
    """
    `resume` (Invoke-Resume): lift the pause and start the sequence again, detached. -NoStart
    only lifts the pause, for a program that runs `phasekit auto` itself.
    """
    from phasekit import resilience as resilience_module

    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    if cfg.pause_group:
        return resilience_module.invoke_group_resume(cfg, start=not args.no_start)
    return resilience_module.invoke_resume(cfg, start=not args.no_start)


def run_detached(args: argparse.Namespace, word: str) -> int:
    """
    legacy/pwsh/bin/phasekit.ps1's `-Detach` dispatch: the same command, minus -Detach, in an independent
    process; then this terminal follows the run (Invoke-Logs -Follow) unless -NoFollow.
    """
    from phasekit import gates as gates_module
    from phasekit import resilience as resilience_module

    if resilience_module.start_detached(resilience_module.forward_args(word, args)) == 1:
        return 1
    # Ctrl+C here stops the watching, never the run, which is worth saying out loud because the
    # two look identical.
    if args.no_follow:
        return 0
    gates_module.write_host("")
    gates_module.write_host("  Following the run. Ctrl+C stops the following, not the run.")
    gates_module.write_host("  Come back to it any time with:  phasekit logs -Follow")
    args.follow = True
    return run_logs(args)


def run_status(args: argparse.Namespace) -> int:
    """Invoke-Status: the repository, the account, the tree, the ledger and the last log. Exit 0."""
    from phasekit.sequence_state import runner_accounts

    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    with runner_accounts(cfg):
        return _status(args, cfg)


def _status(args: argparse.Namespace, cfg: config_module.Config) -> int:
    """run_status, once it sees the accounts the run going on uses."""
    from datetime import datetime

    from phasekit import accounts as accounts_module
    from phasekit import forecast as forecast_module
    from phasekit import git as git_module
    from phasekit import loopguard as loopguard_module
    from phasekit import plan as plan_module
    from phasekit import resilience as resilience_module
    from phasekit import streams as streams_module

    date_fmt = getattr(args, "date_format", None) or cfg.date_format
    try:
        fmts = forecast_module.date_formats(date_fmt)
    except config_module.ConfigError as exc:
        throw(str(exc))
        return 1
    out = ["", f"  {cfg.config_path}", f"  Code repo : {cfg.code_dir}",
           f"  Branch    : {git_module.current_branch(cfg)}"]

    account = accounts_module.active_account()
    how = "chosen with phasekit account" if account.chosen else "from CLAUDE_CONFIG_DIR"
    out.append(f"  Account   : {account.name}  ({how})")

    paused = resilience_module.pause_state(cfg)
    if paused:
        where = f" at {paused.target}" if paused.target else ""
        when = f", since {forecast_module.invariant(paused.since, fmts.stamp)}" if paused.since else ""
        out.append(f"  Sequence  : PAUSED{where}{when} - phasekit resume carries on")
        if paused.reason:
            out.append(f"              for the owner's check {paused.reason}")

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
            # Each target's compactions, and whether the loop guard is acting on it (PLAN.md 1.15).
            compacted = loopguard_module.compaction_summary(cfg.log_dir)
            for line, t in zip(ledger, ticked, strict=True):
                text = re.sub(r"^\s*- \[( |x)\]\s*", "", line, flags=re.I)
                row = loopguard_module.lookup(compacted, re.split(r"\s+", text, maxsplit=1)[0])
                out.append("              [{}] {}{}".format("x" if t else " ", text,
                                                            loopguard_module.format_compaction_note(row)))

    last = streams_module.newest_log(cfg.log_dir, by_mtime=True)
    if last:
        with contextlib.suppress(OSError):
            mtime = datetime.fromtimestamp(os.stat(last).st_mtime)
            out += ["", f"  Last log  : {os.path.basename(last)}  ({forecast_module.invariant(mtime, fmts.stamp)})"]

    running = git_module.process_count("claude")
    try:
        wait = forecast_module.waiting_state(cfg)
    except Exception:
        wait = None
    if running:
        out.append(f"  claude    : {running} process(es) on this machine, interactive sessions included")
    else:
        out.append("  claude    : none running")
    if wait is not None and wait.kind == "owner":
        out.append(f'  waiting   : for your answer at {wait.target}:  phasekit reply {wait.target} -Text "..."')
    elif wait is not None:
        why = "a usage limit" if wait.kind == "limit" else "a dropped connection"
        until = forecast_module.invariant(wait.resumes(), fmts.stamp)
        under = f" under account {wait.switch_to}" if wait.resumes() != wait.until else ""
        out.append(f"  waiting   : the run at {wait.target} waits out {why}, resuming ~{until}{under}")
    out += ["  How far along, and how much longer:  phasekit dashboard", ""]
    write_stdout("\n".join(out) + "\n")
    return 0


def run_context_notice(args: argparse.Namespace) -> int:
    """
    Hidden `context-notice <target> [compact|resume]`: what a run's SessionStart hook prints after
    a compaction or a resume, which Claude Code adds to the agent's context (PLAN.md 1.15), kept
    under the hook's 10,000-character cap. Never fails the hook: exit 0 whatever happens.
    """
    from phasekit import loopguard as loopguard_module

    try:
        if not args.phase:
            raise ValueError("Which target? e.g.  phasekit context-notice 1.15")
        cfg = config_module.load_config(args.config)
        source = args.item if args.item else "compact"
        text = loopguard_module.context_notice(cfg, args.phase, source, max_chars=loopguard_module.HOOK_OUTPUT_MAX)
        write_stdout(text + os.linesep)
    except Exception as exc:  # pwsh's catch of everything
        write_stdout(f"phasekit context-notice: {exc}\n")
    return 0


def run_gates(args: argparse.Namespace) -> int:
    """
    `gates`: every gate, without an agent, then the verdict. Exit 0 when all of them passed. On a
    task branch a gate with "paths" the branch did not touch is skipped, unless -All.
    """
    from phasekit import gates as gates_module

    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    write_stdout("\n")
    failed = gates_module.run_gates(cfg, by_path=not args.all)
    write_stdout("\n")
    if failed == 0:
        write_stdout("All gates green.\n")
        return 0
    write_stdout(f"{failed} gate(s) failing.\n")
    return 1


def run_lessons(args: argparse.Namespace) -> int:
    """`lessons` (list), `lessons add -Text|-File`, `lessons drop <id> [-Text why]` (Invoke-Lessons)."""
    from phasekit import lessons as lessons_module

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
    from phasekit import streams as streams_module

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
    from phasekit import models as models_module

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


def run_options(args: argparse.Namespace) -> run_module.RunOptions:
    """The parameters the run paths read, from the command line."""
    from phasekit import run as run_module

    return run_module.RunOptions(config=args.config, model=args.model, effort=args.effort,
                                 max_retries=args.max_retries, wait_minutes=args.wait_minutes,
                                 text=args.text, file=args.file, no_branch=args.no_branch,
                                 dry_run=args.dry_run, force=args.force)


def initialize_run(args: argparse.Namespace) -> config_module.Config:
    """Initialize-Run (run_module.initialize_run) with this command line's overrides."""
    from phasekit import run as run_module

    return run_module.initialize_run(run_options(args))


def run_account(args: argparse.Namespace) -> int:
    """
    `account` (Invoke-Account): lists the accounts; `account <name>` or `account next` switches
    the one runs use. Needs no phasekit.json: accounts belong to the machine, not to a project.
    """
    from datetime import datetime

    from phasekit import accounts as accounts_module
    from phasekit import forecast as forecast_module
    from phasekit import gates as gates_module
    from phasekit import plan as plan_module
    from phasekit import streams as streams_module
    from phasekit import usage as usage_module

    write_host = gates_module.write_host
    if args.phase and args.phase.lower() == "add":
        return _add_account(args.item)
    if args.phase:
        try:
            picked = accounts_module.set_active_account(args.phase)
        except accounts_module.AccountError as exc:
            throw(str(exc))
            return 1
        # Choosing an account by hand vouches for it: a login renewed, or a limit known to be
        # over. Its record, and those of the accounts holding its login, no longer keep
        # automatic switches away from it.
        if picked.name in accounts_module.read_account_limits():
            accounts_module.clear_account_limits(picked.name)
        write_host("")
        write_host(f"  Runs now use account {picked.name}  ({picked.dir})")
        if sys.platform == "win32" and not os.path.exists(os.path.join(picked.dir, ".credentials.json")):
            write_host(f"  No login found there. Log in once:  {config_module.claude_env_command(picked.dir)}   "
                       "then /login")
        write_host("  A run waiting out a usage limit resumes within a minute; a conversation already")
        write_host("  working keeps its account until it stops. Interactive sessions are not affected.")
        _note_other_accounts(args)
        write_host("")
        return 0

    date_fmt = getattr(args, "date_format", None) or ""
    cfg_path = getattr(args, "config", None) or config_module.find_config()
    if not date_fmt and cfg_path:
        with contextlib.suppress(config_module.ConfigError):
            date_fmt = config_module.load_config(cfg_path).date_format
    try:
        fmts = forecast_module.date_formats(date_fmt)
    except config_module.ConfigError as exc:
        throw(str(exc))
        return 1
    active = accounts_module.active_account()
    accounts = accounts_module.claude_accounts()
    limits = accounts_module.read_account_limits()
    write_host("")
    if not accounts:
        write_host(f"  No Claude account found in {accounts_module.accounts_home()} (.claude, .claude-<name>).")
    if args.live and accounts:
        _probe_accounts(accounts)
    now = datetime.now()
    # The email of each login beside its name: the name is what `phasekit account` takes, the
    # email is how a person knows the account (either one switches to it).
    emails = {a.name: accounts_module.account_email(a.dir) for a in accounts}
    email_width = max([0] + [len(e) for e in emails.values()])
    # Two directories logged in to one subscription share its allowance: switching between
    # them gains nothing, so the second says whose login it holds.
    twin_of = {other.name: group[0].name for group in accounts_module.login_groups(accounts) for other in group[1:]}
    for a in accounts:
        is_active = accounts_module._trim_dir(a.dir) == accounts_module._trim_dir(active.dir)
        mark = "*" if is_active else " "
        if not is_active:
            how = ""
        elif active.chosen:
            how = "   <- runs use this (chosen with phasekit account)"
        else:
            how = "   <- runs use this (CLAUDE_CONFIG_DIR)"
        spent = ""
        if a.name in limits and limits[a.name] > now:
            back = forecast_module.invariant(limits[a.name], fmts.reset)
            spent = f"   (allowance spent, back ~{back})"
        email = f"{emails[a.name]:<{email_width}}  " if email_width else ""
        twin = f"   (same login as {twin_of[a.name]}: one allowance)" if a.name in twin_of else ""
        write_host(f"  {mark} {a.name.ljust(8)} {email}{a.dir}{how}{spent}{twin}")
    if accounts:
        # What each one has used, from every project's logs and the last -Live. A spent one
        # is named on its line above already.
        at = streams_module.now()
        try:
            readings = accounts_module.read_shared_readings(usage_module.to_unix(at), accounts)
        except Exception:
            readings = plan_module.CaseInsensitiveDict()
        lines = forecast_module.format_account_lines(readings, accounts=accounts, active=active.name,
                                                     limits=plan_module.CaseInsensitiveDict(), now=at,
                                                     date_format=date_fmt)
        write_host("")
        for line in lines:
            write_host(line.text.replace("  accounts ", "  usage    ", 1))
    write_host("")
    write_host("  Switch:  phasekit account <name or email>    or    phasekit account next")
    write_host("  Add:     phasekit account add [<name>]   (Claude Code opens on it to log in)")
    _note_other_accounts(args)
    write_host("")
    return 0


def _note_other_accounts(args: argparse.Namespace) -> None:
    """
    `account`, typed in a project whose run going on was started with other account variables:
    what it lists and chooses is not that run's, and nothing else would say so.
    """
    from phasekit import gates as gates_module
    from phasekit import resilience as resilience_module
    from phasekit.sequence_state import runner_accounts

    with contextlib.suppress(config_module.ConfigError, OSError):
        path = getattr(args, "config", None) or config_module.find_config()
        if not path:
            return
        with runner_accounts(config_module.load_config(path)) as env:
            if env is None:
                return
        gates_module.write_host("")
        gates_module.write_host("  NOTE: the run going on in this project uses other accounts than the ones above.")
        gates_module.write_host("  phasekit dashboard shows its own; to list or choose them here, set these first:")
        gates_module.write_host(f"    {resilience_module._assignments(env)}")


def _add_account(name: str | None) -> int:
    """
    `account add [<name>]`: a new account directory (`.claude-<name>`, the next free letter when
    no name is given), Claude Code opened on it for the person to log in, then what it holds.
    Runs never switch to it here: `switchAccounts` finds it, or `phasekit account <name>` picks it.
    """
    from phasekit import accounts as accounts_module
    from phasekit import gates as gates_module

    write_host = gates_module.write_host
    try:
        name = name or accounts_module.next_account_name()
        directory = accounts_module.new_account_dir(name)
        write_host("")
        write_host(f"  New account {name}: {directory}")
        write_host("  Claude Code opens on it now. Log in with the account you want to add (a new")
        write_host("  directory asks for it during Claude's setup; otherwise type /login), then leave")
        write_host("  Claude with /exit.")
        write_host("")
        added = accounts_module.login_new_account(name, directory)
    except accounts_module.AccountError as exc:
        throw(str(exc))
        return 1
    write_host("")
    if added is None:
        write_host(f"  No login was made in {directory}: nothing was added.")
        write_host(f"  Try again with:  phasekit account add {name}")
        write_host("")
        return 1
    who = added.email or "a login with no email"
    write_host(f"  Account {added.name} added: {who}  ({added.dir})")
    if added.twins:
        write_host(f"  It holds the same login as {', '.join(added.twins)}: one allowance, nothing gained by")
        write_host("  switching between them. To add another subscription, log in again with")
        write_host(f"  {config_module.claude_env_command(added.dir)}  then /login with another account.")
    else:
        write_host("  With \"switchAccounts\": true a run moves to it when another account is spent;")
        write_host(f"  to use it now:  phasekit account {added.name}")
    write_host("  See every account and what each has used:  phasekit account -Live")
    write_host("")
    return 0


def _probe_accounts(accounts: list[accounts_module.Account]) -> None:
    """`account -Live`: one tiny Haiku call per account, its readings shared with every project."""
    from phasekit import accounts as accounts_module
    from phasekit import gates as gates_module
    from phasekit import plan as plan_module
    from phasekit import streams as streams_module
    from phasekit import usage as usage_module

    write_host = gates_module.write_host
    found: usage_module.Readings = plan_module.CaseInsensitiveDict()
    for a in accounts:
        email = accounts_module.account_email(a.dir)
        write_host(f"  reading {a.name}{f' ({email})' if email else ''} ...")
        r = accounts_module.probe_account(a)
        if r.problem:
            write_host(f"    {r.problem}")
        if r.readings:
            found[a.name] = r.readings
    if found:
        accounts_module.share_readings(found, usage_module.to_unix(streams_module.now()), accounts=accounts)
    write_host("")


def _should_keep_awake(args: argparse.Namespace) -> bool:
    """Whether this CLI run should acquire an idle wake lock."""
    if getattr(args, "dry_run", False):
        return False
    try:
        cfg = config_module.load_config(getattr(args, "config", None))
    except Exception:
        return False
    return config_module.ps_truthy(cfg.keep_awake)


def run_agent(args: argparse.Namespace) -> int:
    """
    `run`, `reply`, `continue` and `finish` (Invoke-Run). Asks the machine to stay awake only
    when `keepAwake` is enabled and not in `-DryRun`. -Detach is the dispatch's (main), as in pwsh.

    Any error is pwsh's uncaught throw: its message on stderr, exit 1.
    """
    from phasekit import run as run_module
    from phasekit import streams as streams_module
    from phasekit.limits import set_machine_awake

    # `$script:SessionId = $Session`: the conversation -Session names, else the pinned one.
    streams_module.STATE.session_id = args.session or None
    if args.command == "reply" and args.phase and _hand_to_waiting_sequence(args):
        return 0
    keep = _should_keep_awake(args)
    if keep:
        set_machine_awake()
    try:
        return run_module.invoke_run(args.command, args.phase, run_options(args))
    except Exception as exc:
        throw(str(exc))
        return 1
    finally:
        if keep:
            set_machine_awake(off=True)


def _hand_to_waiting_sequence(args: argparse.Namespace) -> bool:
    """`reply` to a target a running sequence waits on ("escalationTimeoutHours"): handed to it."""
    from phasekit.sequence_state import hand_answer_to_waiting_runner

    try:
        cfg = config_module.load_config(args.config)
        answer = args.text or ""
        if not answer and args.file:
            with open(args.file, encoding="utf-8-sig") as f:
                answer = f.read()
    except Exception:
        return False  # the ordinary reply reports whatever is wrong
    return hand_answer_to_waiting_runner(cfg, args.phase, answer)


def run_merge(args: argparse.Namespace) -> int:
    """`merge` (Invoke-Merge): the merge preconditions and the gates, then the merge itself."""
    from phasekit import run as run_module

    try:
        return run_module.invoke_merge(args.phase, run_options(args))
    except Exception as exc:
        throw(str(exc))
        return 1


def run_auto(args: argparse.Namespace) -> int:
    """
    `auto` (Invoke-Auto): the sequence, unattended. The machine is asked to stay awake when
    `keepAwake` is enabled and not in `-DryRun`. -Detach is the dispatch's (main), as in pwsh.

    Any error is pwsh's uncaught throw: its message on stderr, exit 1.
    """
    from phasekit import auto as auto_module
    from phasekit import gates as gates_module
    from phasekit import streams as streams_module
    from phasekit.limits import set_machine_awake

    # `$script:SessionId = $Session`, as for the single runs.
    streams_module.STATE.session_id = args.session or None
    o = run_options(args)
    opts = auto_module.AutoOptions(config=o.config, model=o.model, effort=o.effort, max_retries=o.max_retries,
                                   wait_minutes=o.wait_minutes, text=o.text, file=o.file, no_branch=o.no_branch,
                                   dry_run=o.dry_run, force=o.force, phase=args.phase, targets=args.targets,
                                   push=args.push)
    keep = _should_keep_awake(args)
    if keep:
        set_machine_awake(quiet=True)
    try:
        return auto_module.invoke_auto(opts)
    except Exception as exc:
        throw(str(exc))
        return 1
    finally:
        gates_module.close_auto_journal()
        if keep:
            set_machine_awake(off=True)


# ---------------------------------------------------------------------------
# spend, forecast, dashboard
# ---------------------------------------------------------------------------

# How often `dashboard -Watch` draws the screen again ($script:DashboardRefresh), in seconds.
DASHBOARD_REFRESH = 20


def run_spend(args: argparse.Namespace) -> int:
    """Invoke-Spend: `phasekit spend`. Reads every log in full, so it is not part of the dashboard."""
    from phasekit.dashboard import show_spend

    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    write_stdout("\n".join(show_spend(cfg, args.targets)) + "\n")
    return 0


def run_stats(args: argparse.Namespace) -> int:
    """
    `phasekit stats`: tokens, API price, time and code of the sequence (or -Targets), and how the
    reviews went; -Json for another tool. Reads every log in full, like spend.
    """
    from phasekit import git as git_module
    from phasekit import models as models_module
    from phasekit import stats as stats_module

    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    try:
        s = stats_module.collect(cfg, args.targets)
    except (models_module.SequenceError, git_module.GitError, OSError, ValueError) as exc:
        throw(str(exc))
        return 1
    if args.json:
        import json

        write_stdout(json.dumps(stats_module.stats_json(s), indent=2, ensure_ascii=False) + "\n")
    else:
        write_stdout("\n".join(stats_module.format_stats(s)) + "\n")
    return 0


def _frame_or_throw(cfg: config_module.Config, targets: str | None) -> forecast_module.Frame | None:
    """Get-DashboardFrame; what it throws is pwsh's uncaught throw (the caller exits 1)."""
    from phasekit import forecast as forecast_module
    from phasekit import git as git_module
    from phasekit import models as models_module
    from phasekit.sequence_state import runner_accounts

    try:
        with runner_accounts(cfg):
            return forecast_module.dashboard_frame(cfg, targets)
    except (models_module.SequenceError, git_module.GitError, OSError, ValueError) as exc:
        throw(str(exc))
        return None


def run_forecast(args: argparse.Namespace) -> int:
    """Invoke-Forecast: when the sequence ends, usage limits included; -Json for another tool."""
    from phasekit import forecast as forecast_module
    from phasekit import usage as usage_module

    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    date_fmt = getattr(args, "date_format", None) or cfg.date_format
    try:
        forecast_module.date_formats(date_fmt)
    except config_module.ConfigError as exc:
        throw(str(exc))
        return 1
    frame = _frame_or_throw(cfg, args.targets)
    if frame is None:
        return 1
    if args.json:
        summary = forecast_module.forecast_summary(frame.forecast)
        summary["remaining"] = frame.remaining
        summary["total"] = frame.total
        # [Console]::Out.WriteLine of ConvertTo-Json: the platform's line breaks, inside and after.
        write_stdout(forecast_module.json_pretty(summary).replace("\n", os.linesep) + os.linesep)
        return 0

    out = [""]
    if frame.remaining == 0:
        out += ["  Nothing left: every target in the sequence has landed.", ""]
    else:
        lines = forecast_module.format_forecast_lines(frame.forecast, walking=frame.walking, date_format=date_fmt)
        if not lines:
            out += ["  No estimate yet: no finished target has a priced log to measure.", ""]
        else:
            f = frame.forecast
            assert f is not None and f.typical is not None
            out.append(f"  left      {frame.remaining} of {frame.total} targets")
            out += [line.text for line in lines]
            fmt = usage_module.format_duration
            between = f.overhead_minutes * frame.remaining
            out += [f"            from the last {f.samples} targets: {fmt(f.typical.work_minutes + between)} at the "
                    f"typical pace ({fmt(f.typical.work_minutes)} agent, {fmt(between)} gates, review and merge), "
                    f"{f.typical.waits} waits for a reset",
                    "            assumes the machine stays on and no stop waits for a person",
                    ""]
    write_stdout("\n".join(out) + "\n")
    return 0


def run_dashboard(args: argparse.Namespace) -> int:
    """
    Invoke-Dashboard: how far the sequence has got, what it is doing now, roughly how much is
    left; with -Watch, drawn again every DASHBOARD_REFRESH seconds, the config re-read each time.
    """
    import time

    from phasekit import forecast as forecast_module
    from phasekit.dashboard import _NullMethodCall, screen_width, show_dashboard
    from phasekit.sequence_state import runner_accounts

    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    # Pin the resolved path: a watch that re-read by name could find a different config.
    config_path = cfg.config_path
    date_fmt = getattr(args, "date_format", None) or cfg.date_format
    try:
        forecast_module.date_formats(date_fmt)
    except config_module.ConfigError as exc:
        throw(str(exc))
        return 1
    drawn = False
    while True:
        if args.watch:
            # A half-written config is normal mid-save: keep the last good one.
            with contextlib.suppress(config_module.ConfigError):
                cfg = config_module.load_config(config_path)
            date_fmt = getattr(args, "date_format", None) or cfg.date_format
        frame = _frame_or_throw(cfg, args.targets)
        if frame is None:
            return 1
        # Redrawn in place on a real console: back to the top, each line written over the old
        # one and the rest of it cleared, then whatever is left below. Clearing the whole
        # screen first made it flash at every refresh. Redirected, the watch scrolls instead.
        in_place = args.watch and sys.stdout.isatty()
        if args.watch:
            # The screen is cleared once, for the first drawing; after that only overwritten.
            write_stdout(("\x1b[H" if drawn else "\x1b[2J\x1b[H") if in_place else "\n")
            drawn = True
        out: list[str] = []
        try:
            with runner_accounts(cfg):  # the emails it shows are those accounts' too
                show_dashboard(frame, out, screen_width(), date_format=date_fmt)
        except _NullMethodCall as exc:
            write_stdout("".join(f"{line}\n" for line in out))
            throw(str(exc))
            return 1
        if args.watch:
            out.append(f"  refreshing every {DASHBOARD_REFRESH}s — Ctrl+C to stop watching, which stops "
                       "nothing else.")
        if in_place:
            write_stdout("".join(f"{line}\x1b[K\n" for line in out) + "\x1b[J")
        else:
            write_stdout("\n".join(out) + "\n")
        if not args.watch:
            break
        try:
            time.sleep(DASHBOARD_REFRESH)
        except KeyboardInterrupt:
            return 0
    return 0


def run_review(args: argparse.Namespace) -> int:
    """
    `review`: the reviewer on demand, on a branch as it stands. Changes nothing; prints the
    verdict and the findings, and exits 0 only on PASS.
    """
    from phasekit import gates as gates_module
    from phasekit import prompt as prompt_module
    from phasekit import review as review_module
    from phasekit import run as run_module
    from phasekit.limits import set_machine_awake

    try:
        if not args.phase:
            raise prompt_module.PromptError("Which target? e.g.  phasekit review 4.2")
        cfg = initialize_run(args)
    except (prompt_module.PromptError, run_module.RunError, OSError) as exc:
        throw(str(exc))
        return 1
    keep = config_module.ps_truthy(cfg.keep_awake) and not getattr(args, "dry_run", False)
    if keep:
        set_machine_awake()
    try:
        r = review_module.review(cfg, args.phase)
    except Exception as exc:
        throw(str(exc))
        return 1
    finally:
        if keep:
            set_machine_awake(off=True)
    gates_module.write_host("")
    if r.findings:
        gates_module.write_host(r.findings)
        gates_module.write_host("")
    return 0 if r.verdict == "PASS" else 1


def steps_frame(frame: forecast_module.Frame) -> plan_module.StepsFrame:
    """What Show-Steps reads of a dashboard frame, for the renderers ported with the plan (3.3)."""
    from phasekit import plan as plan_module

    rows = [plan_module.StepRow(target=r.target, state=r.state, label=r.label, about=r.about,
                                note=config_module.ps_str(r.note) if config_module.ps_truthy(r.note) else "")
            for r in frame.rows]
    phases = [plan_module.PhaseProgress(phase=p.phase, title=p.title, done=p.done, total=p.total)
              for p in frame.phases]
    return plan_module.StepsFrame(name=frame.name, rows=rows, phases=phases, outline=frame.outline)


def run_steps(args: argparse.Namespace) -> int:
    """
    Invoke-Steps: the whole sequence written out; with a phase or a target, narrowed to that. It
    reads the same frame the dashboard does, so the two never disagree about what is running.
    """
    from phasekit import plan as plan_module

    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    frame = _frame_or_throw(cfg, args.targets)
    if frame is None:
        return 1
    write_stdout(plan_module.show_steps(steps_frame(frame), args.phase))
    return 0


def run_init(args: argparse.Namespace) -> int:
    """Invoke-Init: the starter files into the current folder."""
    from phasekit import scaffold as scaffold_module

    write_stdout(scaffold_module.run_init(Path.cwd(), force=args.force))
    return 0


def run_draft(args: argparse.Namespace) -> int:
    """
    Invoke-Draft: an interactive session that writes the plan; -DryRun shows its prompt. With
    -File <report>, an unattended session turns the report's issues (-Issues: which ones) into
    tasks, and phasekit checks that none is lost (report_draft.py).
    """
    from phasekit import scaffold as scaffold_module

    if args.file:
        from phasekit import report_draft

        try:
            return report_draft.run_report_draft(
                args.file, args.issues, args.text, config=args.config, model=args.model, effort=args.effort,
                dry_run=args.dry_run, root=scaffold_module.install_root())
        except report_draft.DraftError as exc:
            throw(str(exc))
            return 1
    if args.issues:
        throw("-Issues names the issues of a report: give the report with -File")
        return 1
    try:
        text, code = scaffold_module.run_draft(args.text, args.dry_run)
    except scaffold_module.ScaffoldError as exc:
        throw(str(exc))
        return 1
    write_stdout(text)
    return code


# `help` and every command of Show-Help in legacy/pwsh/bin/phasekit.ps1, each with its handler.
HANDLERS: dict[str, Handler] = {
    HELP: run_help, "version": run_version, "lint": run_lint, "doctor": run_doctor,
    "status": run_status, "check": run_check, "gates": run_gates, "lessons": run_lessons,
    "models": run_models, "run": run_agent, "reply": run_agent, "continue": run_agent,
    "finish": run_agent, "logs": run_logs, "account": run_account, "spend": run_spend, "stats": run_stats,
    "forecast": run_forecast, "dashboard": run_dashboard, "review": run_review,
    "merge": run_merge, "auto": run_auto, "steps": run_steps, "pause": run_pause,
    "resume": run_resume, "init": run_init, "draft": run_draft,
}
# Hidden, as in pwsh: not in the help, only what a run's SessionStart hook calls.
HANDLERS["context-notice"] = run_context_notice


_GUARDED_RUN_COMMANDS = ("run", "reply", "continue", "finish", "auto")

_STATEFUL_MODULES = (
    "phasekit.streams",
    "phasekit.agent",
    "phasekit.limits",
    "phasekit.loopguard",
    "phasekit.gates",
    "phasekit.runtime",
)


def _reset_loaded_runtime() -> None:
    if any(name in sys.modules for name in _STATEFUL_MODULES):
        from phasekit import runtime as runtime_module

        runtime_module.reset_runtime_state()


def main(argv: Sequence[str] | None = None) -> int:
    _reset_loaded_runtime()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    normalized = normalize_argv(raw_argv)
    head = normalized[: normalized.index("--")] if "--" in normalized else normalized
    if any(tok in ("-h", "--help") for tok in head):
        return run_help(argparse.Namespace())
    if "--version" in head:
        return run_version(argparse.Namespace())
    args = build_parser().parse_intermixed_args(normalized)
    word = args.command  # as typed: a detached child is handed the same word
    args.command = resolve_command(args.command)
    if args.command == HELP and word.lower() != HELP:
        return unknown_command(word)
    # Invariant 1: never a sequence on the installation itself (PLAN.md 0.3). Checked before
    # anything else, as pwsh checks it before detaching. A dry run changes nothing and is let
    # through; merge has no dry run, so it is always checked.
    if args.command == "merge" or (args.command in _GUARDED_RUN_COMMANDS and not args.dry_run):
        from phasekit import run as run_module

        if run_module.guarded(args.command, args.dry_run) and run_module.refuse_installation(args.command, args.config):
            return 1
    # Detaching forwards the same command minus -Detach, so the child does the real work. Any
    # command detaches, as in pwsh; inside a detached runner -Detach is ignored. A dry run is not
    # detached: the child is not handed -DryRun, so pwsh's detached dry run was a real run.
    if args.detach and not os.environ.get("PHASEKIT_DETACHED"):
        if not getattr(args, "dry_run", False):
            return run_detached(args, word)
        print("  -DryRun runs here, in this terminal, and changes nothing: -Detach is ignored.", flush=True)
    return HANDLERS[args.command](args)

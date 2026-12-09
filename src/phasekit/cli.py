"""
The phasekit command line: the Python counterpart of the param block and the command switch
of bin/phasekit.ps1.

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
import importlib
import os
import platform
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from phasekit import config as config_module

if TYPE_CHECKING:
    from phasekit import accounts as accounts_module
    from phasekit import forecast as forecast_module
    from phasekit import models as models_module
    from phasekit import plan as plan_module
    from phasekit import run as run_module
    from phasekit import usage as usage_module
    from phasekit.plan import limit_text as limit_text

_LAZY_SUBMODULES: dict[str, str] = {
    "accounts_module": "phasekit.accounts",
    "agent_module": "phasekit.agent",
    "auto_module": "phasekit.auto",
    "forecast_module": "phasekit.forecast",
    "gates_module": "phasekit.gates",
    "git_module": "phasekit.git",
    "lessons_module": "phasekit.lessons",
    "limits_module": "phasekit.limits",
    "loopguard_module": "phasekit.loopguard",
    "models_module": "phasekit.models",
    "plan_module": "phasekit.plan",
    "prompt_module": "phasekit.prompt",
    "resilience_module": "phasekit.resilience",
    "review_module": "phasekit.review",
    "run_module": "phasekit.run",
    "scaffold_module": "phasekit.scaffold",
    "streams_module": "phasekit.streams",
    "usage_module": "phasekit.usage",
}

if not TYPE_CHECKING:
    def __getattr__(name: str) -> Any:
        if name in _LAZY_SUBMODULES:
            mod = importlib.import_module(_LAZY_SUBMODULES[name])
            globals()[name] = mod
            return mod
        if name in ("PauseState", "pause_state"):
            mod = importlib.import_module("phasekit.resilience")
            val = getattr(mod, name)
            globals()[name] = val
            return val
        if name == "set_machine_awake":
            mod = importlib.import_module("phasekit.limits")
            val = mod.set_machine_awake
            globals()[name] = val
            return val
        if name == "HELP_TEXT":
            mod = importlib.import_module("phasekit.helptext")
            val = mod.HELP_TEXT
            globals()[name] = val
            return val
        if name == "limit_text":
            mod = importlib.import_module("phasekit.plan")
            val = mod.limit_text
            globals()[name] = val
            return val
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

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
    Option("All", "switch"),
    Option("DateFormat", "string"),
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
    """The command line as bin/phasekit.ps1 binds it: positionals and parameters in any order."""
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
    return config_module.claude_env_command(directory, "claude auth login")


def _named_models(cfg: config_module.Config, seq: list[models_module.SequenceEntry]) -> list[NamedModel]:
    """The models a run may use, and the setting that names each: Get-DoctorFindings' $named."""
    from phasekit import git as git_module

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
    import shutil

    from phasekit import accounts as accounts_module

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


def _same_login_findings() -> list[DoctorFinding]:
    """
    Two account directories that hold the same login share one allowance: switching from one
    to the other gains nothing. Measured 2026-11-21: for hours main and b held the same login,
    and both were recorded spent until the one reset.
    """
    from phasekit import accounts as accounts_module

    seen: dict[str, list[accounts_module.Account]] = {}
    for a in accounts_module.claude_accounts():
        login = accounts_module.account_login(a.dir)
        if login:
            seen.setdefault(login, []).append(a)
    return [DoctorFinding("warning", "accounts " + " and ".join(a.name for a in group),
                          "hold the same Claude login, so they share one allowance and switching between them "
                          "gains nothing",
                          f"log one of them into its own subscription:  {_login_fix(group[-1].dir)}")
            for group in seen.values() if len(group) > 1]


def pwsh_profiles() -> list[str]:
    """
    The PowerShell profiles of this user: PHASEKIT_PWSH_PROFILES (paths separated by os.pathsep;
    empty means none) when set, else where pwsh 7 and Windows PowerShell keep them, a Documents
    folder moved into OneDrive included.
    """
    given = os.environ.get("PHASEKIT_PWSH_PROFILES")
    if given is not None:
        return [p for p in given.split(os.pathsep) if p.strip()]
    home = Path.home()
    names = ("Microsoft.PowerShell_profile.ps1", "profile.ps1", "Microsoft.VSCode_profile.ps1")
    if sys.platform == "win32":
        documents = [home / "Documents", home / "OneDrive" / "Documents"]
        folders = [d / sub for d in documents for sub in ("PowerShell", "WindowsPowerShell")]
    else:
        folders = [Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "powershell"]
    return [str(f / n) for f in folders for n in names]


# A `phasekit` the profile defines: `function phasekit`, or `Set-Alias`/`New-Alias` whose name
# (the first word after it, or the one after -Name) is phasekit.
_PROFILE_PHASEKIT = re.compile(
    # A PowerShell name may hold a dash: `phasekit-dev` is another command, not this one.
    r"^[ \t]*(?:function[ \t]+(?:global:)?phasekit(?![\w-])"
    r"|(?:Set|New)-Alias[ \t]+(?:-Name[ \t]+)?['\"]?phasekit['\"]?(?=[ \t]|$))",
    re.IGNORECASE | re.MULTILINE)


def _profile_findings() -> list[DoctorFinding]:
    """
    A PowerShell profile that defines `phasekit` shadows this install in every interactive pwsh:
    typing `phasekit` there runs whatever the profile points at, usually an old checkout's
    bin/phasekit.ps1, not this version. The gates are not affected: they run pwsh -NoProfile.
    """
    out: list[DoctorFinding] = []
    for path in pwsh_profiles():
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        m = _PROFILE_PHASEKIT.search(text)
        if m is None:
            continue
        line = text.count("\n", 0, m.start()) + 1
        out.append(DoctorFinding(
            "warning", "pwsh profile",
            f"{path}:{line} defines `phasekit`, so in an interactive pwsh `phasekit` runs that and not "
            "this install (the gates run pwsh -NoProfile and are not affected)",
            "delete that function or alias from the profile, or type  phasekit.exe  in pwsh"))
    return out


def _agy_models_run(agy_exe: str, args: list[str]) -> tuple[list[str], int]:
    import subprocess

    try:
        done = subprocess.run([agy_exe, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, timeout=60, check=False)
        return done.stdout.decode("utf-8", errors="replace").splitlines(), done.returncode
    except subprocess.TimeoutExpired:
        return ["agy models timed out after 60s"], 1
    except OSError as exc:
        return [str(exc)], 1


def _agy_findings(cfg: config_module.Config, agy_models: list[NamedModel],
                  agy_exe: str | None) -> list[DoctorFinding]:
    """The Antigravity CLI, whether its login holds, then every slug against `agy models`."""
    import tempfile
    import uuid

    from phasekit import models as models_module

    if not agy_models:
        return []
    if not agy_exe:
        return [DoctorFinding("error", "agy",
                              f"{_unique_specs(agy_models)} need the Antigravity CLI (agy), which is not installed",
                              "install it: https://antigravity.google/docs/getting-started?tab=cli")]
    # The list, and whether agy's Google login still holds: `agy models` prints the list either
    # way; its own log says whether it logged in ("OAuth: authenticated successfully as ..."),
    # measured on agy 1.5.12, which takes --log-file before the subcommand. Free, as the list
    # is. An agy that does not know the flag is asked for the list alone.
    agy_log = os.path.join(tempfile.gettempdir(), f"phasekit-agy-{uuid.uuid4().hex}.log")
    lines, code = _agy_models_run(agy_exe, ["--log-file", agy_log, "models"])
    login_known = True
    if code != 0 and "log-file" in "\n".join(lines).lower():
        login_known = False
        lines, code = _agy_models_run(agy_exe, ["models"])
    logged_in = False
    if os.path.exists(agy_log):
        with contextlib.suppress(OSError), open(agy_log, encoding="utf-8", errors="replace") as f:
            logged_in = "authenticated successfully" in f.read().lower()
        with contextlib.suppress(OSError):
            os.remove(agy_log)
    out: list[DoctorFinding] = []
    if code == 0 and login_known and not logged_in:
        # An error when agy is all limitFallback has: a spent Claude allowance would then have
        # nowhere to go, and the run would wait for its reset.
        fallbacks = [config_module.ps_str(f) for f in cfg.limit_fallback if config_module.ps_truthy(f)]
        only = bool(fallbacks) and all(models_module.agent_backend(f) == "agy" for f in fallbacks)
        out.append(DoctorFinding("error" if only else "warning", "agy",
                                 f"is not logged in (its Google login is gone or expired), so "
                                 f"{_unique_specs(agy_models)} would fail"
                                 + (", and agy is the only limitFallback" if only else ""),
                                 "run  agy  in a terminal, then log in"))
    if code != 0:
        last = ([line for line in lines if line.strip()] or [""])[-1]
        return [DoctorFinding("error", "agy", f"agy models failed (exit {code}): {last}",
                              "run  agy models  in a terminal: agy may need a login")]
    known = {re.split(r"\s+", line.strip())[0].lower() for line in lines if line.strip()}
    for m in agy_models:
        slug = re.sub(r"/.*$", "", re.sub(r"^agy:", "", m.spec, flags=re.IGNORECASE))
        if slug.lower() not in known:
            out.append(DoctorFinding("error", m.key, f"'{m.spec}': agy has no model '{slug}'",
                                     "agy models   lists the ids this account has; name one of those"))
    return out


def doctor_findings(cfg: config_module.Config,
                    skip_lint: bool = False) -> tuple[list[DoctorFinding], list[NamedModel], str | None]:
    """
    Get-DoctorFindings without -Live: everything a sequence needs, checked for free. Also
    returns the agy models and the agy executable, which -Live would run. `skip_lint` leaves the
    plan out, for auto, which has linted it already (lintBeforeAuto).
    """
    from phasekit import git as git_module
    from phasekit import models as models_module
    from phasekit import plan as plan_module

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
    if claude_models:
        findings += _same_login_findings()
    agy_exe = models_module.agy_executable() if agy_models else None
    findings += _agy_findings(cfg, agy_models, agy_exe)

    for g in cfg.gates:
        given = g if isinstance(g, dict) else {}
        cwd = given.get("cwd")
        if not config_module.ps_truthy(g) or not config_module.ps_truthy(cwd):
            continue
        if not os.path.exists(os.path.join(cfg.config_dir, config_module.ps_str(cwd))):
            findings.append(DoctorFinding("warning", f"gate '{config_module.ps_str(given.get('name'))}'",
                                          f"runs in {config_module.ps_str(cwd)}, which does not exist",
                                          "create it, or correct the gate's cwd in phasekit.json"))

    if not skip_lint:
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
    import subprocess

    from phasekit import models as models_module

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
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              timeout=120, check=False)
        lines, code = done.stdout.decode("utf-8", errors="replace").splitlines(), done.returncode
    except subprocess.TimeoutExpired:
        lines, code = ["agy live check timed out after 120s"], 1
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
                             "(AGY_READ_ONLY_REGEX in src/phasekit/models.py)")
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
    from phasekit import plan as plan_module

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
    return resilience_module.invoke_pause(cfg)


def run_resume(args: argparse.Namespace) -> int:
    """`resume` (Invoke-Resume): lift the pause and start the sequence again, detached."""
    from phasekit import resilience as resilience_module

    cfg = load_or_throw(args)
    if cfg is None:
        return 1
    return resilience_module.invoke_resume(cfg)


def run_detached(args: argparse.Namespace, word: str) -> int:
    """
    bin/phasekit.ps1's `-Detach` dispatch: the same command, minus -Detach, in an independent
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
    from datetime import datetime

    from phasekit import accounts as accounts_module
    from phasekit import forecast as forecast_module
    from phasekit import git as git_module
    from phasekit import loopguard as loopguard_module
    from phasekit import plan as plan_module
    from phasekit import resilience as resilience_module
    from phasekit import streams as streams_module

    cfg = load_or_throw(args)
    if cfg is None:
        return 1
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
        until = forecast_module.invariant(wait.until, fmts.stamp)
        out.append(f"  waiting   : the run at {wait.target} waits out {why}, resuming ~{until}")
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
    write_host("")
    return 0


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
    from phasekit import auto as auto_module

    try:
        cfg = config_module.load_config(args.config)
        answer = args.text or ""
        if not answer and args.file:
            with open(args.file, encoding="utf-8-sig") as f:
                answer = f.read()
    except Exception:
        return False  # the ordinary reply reports whatever is wrong
    return auto_module.hand_answer_to_waiting_runner(cfg, args.phase, answer)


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


def progress_bar(done: int, total: int, width: int) -> str:
    """Get-ProgressBar: `width` cells, the done share of them full."""
    from phasekit import usage as usage_module

    if total <= 0:
        return ""
    filled = min(int(usage_module.round_even(width * done / total)), width)
    return "█" * filled + "░" * (width - filled)


def _sequence_or_logs(cfg: config_module.Config, targets: str | None,
                      stats: plan_module.CaseInsensitiveDict[usage_module.LogStats]) -> list[str]:
    """Show-Spend's targets: the sequence, else whatever the log folder holds, by first attempt."""
    from phasekit import models as models_module
    from phasekit import usage as usage_module

    try:
        sequence = [e.target for e in models_module.auto_sequence(cfg, targets)]
    except Exception:  # pwsh: try { ... } catch { }
        sequence = []
    if not sequence:
        sequence = usage_module.net_sort(list(stats), key=lambda k: stats[k].first)
    return sequence


def show_spend(cfg: config_module.Config, targets: str | None) -> list[str]:
    """Show-Spend: what each target has cost, every attempt of it, read back out of the logs."""
    import fnmatch

    from phasekit import git as git_module
    from phasekit import usage as usage_module

    stats = usage_module.target_log_stats(cfg.log_dir)
    by_target: dict[str, list[os.DirEntry[str]]] = {}
    extra: list[os.DirEntry[str]] = []
    if stats:
        try:
            with os.scandir(cfg.log_dir) as it:
                for e in it:
                    low = e.name.lower()
                    if not low.startswith("phase-") or not low.endswith(".log") or not e.is_file():
                        continue
                    m = usage_module._PHASE_LOG.match(e.name)
                    if m:
                        by_target.setdefault(m.group("target").casefold(), []).append(e)
                    else:
                        extra.append(e)
        except OSError:
            pass
    out = ["", f"  phasekit  {os.path.basename(cfg.code_dir.rstrip(chr(92) + '/'))} - what the sequence has spent", "",
           "  target   attempts  requests   peak ctx    weighted   API price"]
    total = 0
    total_usd = 0.0
    rows = 0
    for target in _sequence_or_logs(cfg, targets, stats):
        name = git_module.safe_name(target)
        if name not in stats:
            continue
        # Every attempt, not just the last: a target restarted three times was paid for three times.
        requests = peak = weighted = 0
        usd = 0.0
        files = list(by_target.get(name.casefold(), ()))
        if extra:
            pattern = f"phase-{name}-*.log".lower()
            files.extend(e for e in extra if fnmatch.fnmatchcase(e.name.lower(), pattern))
        for f in files:
            one = usage_module.log_spend(f.path)
            requests += one.requests
            weighted += one.weighted
            usd += one.usd
            peak = max(peak, one.peak)
        if requests == 0:
            continue
        total += weighted
        total_usd += usd
        rows += 1
        cells = (target, str(stats[name].attempts), str(requests),
                 usage_module.net_double(usage_module.round_even(peak / 1000)) + "k",
                 usage_module.net_fixed(weighted / 1e6, 1, group=True) + "M",
                 "$" + usage_module.net_custom_fixed(usd, 2) if usd > 0 else "-")
        out.append("  {:<8} {:>8} {:>9} {:>10} {:>11} {:>11}".format(*cells))
    average = total / rows / 1e6 if rows else 0.0
    in_total = usage_module.net_fixed(total / 1e6, 1, group=True)
    each = usage_module.net_fixed(average, 1, group=True)
    out += ["", f"  {rows} targets measured, {in_total}M in total, {each}M each on average"]
    if total_usd > 0:
        out += [f"  ~${usage_module.net_custom_fixed(total_usd, 0)} at API prices in total. On a subscription "
                "nothing is billed by the token: this",
                "  is what the same work would cost on the API, the one figure that prices every model alike."]
    out += ["",
            "  weighted: one unit is a full-price input token. A cached read counts a tenth,",
            "  writing the cache a quarter more, output five. Only the ratios are real -",
            "  the number is for putting two targets next to each other.",
            "",
            f"  context compacts at {config_module.ps_str(cfg.auto_compact)}; a target that peaks far above it",
            "  was run before that ceiling existed.",
            ""]
    return out


def run_spend(args: argparse.Namespace) -> int:
    """Invoke-Spend: `phasekit spend`. Reads every log in full, so it is not part of the dashboard."""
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

    try:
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


class _NullMethodCall(Exception):
    """pwsh's "You cannot call a method on a null-valued expression.", mid-screen."""


def _wall(ticks: int | None, fmt: str = "dd/MM/yyyy HH:mm") -> str:
    """`.ToString(fmt)` of a time kept as ticks."""
    from phasekit import forecast as forecast_module
    from phasekit import usage as usage_module

    if ticks is None:
        raise _NullMethodCall("You cannot call a method on a null-valued expression.")
    return forecast_module.invariant(usage_module.from_ticks(ticks), fmt)


def screen_width() -> int:
    """
    The width the dashboard fills: the terminal's, within reason, when it draws on one; 80
    when its output goes elsewhere (a file, a pipe, a test), so that output never changes.
    """
    import shutil

    if not sys.stdout.isatty():
        return 80
    return min(max(shutil.get_terminal_size((80, 24)).columns, 60), 160)


def show_dashboard(frame: forecast_module.Frame, out: list[str], width: int = 80,
                   date_format: str = "") -> None:
    """
    Show-Dashboard: one screen, on purpose - how far, what now, how much longer. The lines go
    into `out`, so a failure half-way still leaves what was drawn before it. `width` is the
    screen's (screen_width): the header's clock sits at its edge, the phases wrap inside it.
    """
    from phasekit import forecast as forecast_module
    from phasekit import gates as gates_module
    from phasekit import models as models_module
    from phasekit import plan as plan_module
    from phasekit import usage as usage_module

    fmts = forecast_module.date_formats(date_format)
    pct = int(usage_module.round_even(100 * frame.done_count / frame.total)) if frame.total > 0 else 0
    stamp = forecast_module.invariant(frame.now, fmts.stamp)
    out += ["", f"  phasekit  {frame.name}" + f"{stamp:>{max(1, width - 18 - len(frame.name))}}", "",
            "  " + progress_bar(frame.done_count, frame.total, 50) + f"   {frame.done_count} / {frame.total}   {pct}%",
            ""]

    _dashboard_now(frame, out, fmts)
    if frame.spend and frame.spend.requests > 0:
        out.append("  so far    " + usage_module.format_spend_line(frame.spend))
    _dashboard_runner(frame, out, fmts)

    queued = [r.target for r in frame.rows if r.state == "queued"][:3]
    if queued:
        out.append("  next      " + "  ".join(queued))

    # A target that overrides the model or the effort is named.
    off = [r for r in frame.rows if r.custom and r.state != "done"]
    model = f"  model     {models_module.format_model_label(frame.model, frame.effort, ' / effort ')}"
    if off:
        named = [f"{r.target} {models_module.format_model_label(r.model, r.effort)}" for r in off[:4]]
        more = f", +{len(off) - 4}" if len(off) > 4 else ""
        model += "   except " + ", ".join(named) + more
    out.append(model)

    _dashboard_pace(frame, out)

    out += [line.text for line in forecast_module.format_forecast_lines(frame.forecast, walking=frame.walking,
                                                                         date_format=date_format)]

    # The run's own clock, then the accounts it runs on: the run first, the machine after.
    if frame.started is not None:
        took = usage_module.format_duration(frame.elapsed)
        if frame.ended is not None:
            out.append(f"  ran       {_wall(frame.started, fmts.stamp)} to {_wall(frame.ended, fmts.stamp)}   ({took})")
        else:
            out.append(f"  since     {_wall(frame.started, fmts.stamp)}   ({took} elapsed)")
    accounts = forecast_module.format_account_lines(frame.readings, active=frame.account, now=frame.now,
                                                    date_format=date_format)
    if accounts:
        out.append("")
        out += [line.text for line in accounts]

    _dashboard_phases(frame, out, width)

    out += ["", "            what each phase and target is:  phasekit steps"]
    if frame.finished:
        if frame.remaining > 0 and not frame.walking:
            # A run given -Targets finished them; the rest of the sequence was never its job.
            left = "the target left was" if frame.remaining == 1 else f"the {frame.remaining} targets left were"
            out += ["", f"  FINISHED  the last run walked every target it was given; {left} not in it."]
        else:
            out += ["", "  FINISHED  the sequence walked every target it was given."]
            _dashboard_summary(frame, out, width)

    if frame.stop:
        out.append("")
        why = [t for t in frame.stop.text if re.match(r"^Why:", t, re.IGNORECASE)][:1]
        text = why[0] if why else "see auto-stopped.txt"
        if frame.stop.stale:
            stamp = _wall(frame.stop.when, fmts.stamp)
            out += [f"  note      a stop marker from {stamp} is still lying around, but work has ",
                    "            happened since — the next sequence clears it."]
        else:
            out += [f"  STOPPED   {_wall(frame.stop.when, fmts.stamp)}  {plan_module.limit_text(text, 60)}",
                    f"            full reason: {gates_module.join_path(frame.log_dir, 'auto-stopped.txt')}"]
    out.append("")


def _dashboard_on_line(r: forecast_module.Row) -> str:
    """The line under a target that is on now: its model and effort, and its context so far."""
    from phasekit import models as models_module
    from phasekit import usage as usage_module

    kilo = usage_module.net_double(usage_module.round_even(r.context / 1000))
    spent = f"   context {kilo}k" if r.context > 0 else ""
    return f"            on {models_module.format_model_label(r.model, r.effort, ' / effort ')}{spent}"


# A target that landed after more than one attempt, in the phases' bars.
RETRIED_CELL = "▓"


def _dashboard_phases(frame: forecast_module.Frame, out: list[str], width: int) -> None:
    """
    Per phase, so a long sequence reads as a shape rather than a number: one cell per target,
    full when it landed, darker when it took more than one attempt, wrapped inside `width`.
    """
    by_phase: dict[str, list[forecast_module.Row]] = {}
    for r in frame.rows:
        by_phase.setdefault(r.target.split(".")[0].casefold(), []).append(r)
    out.append("")
    line = "  "
    retried = False
    for ph in frame.phases:
        rows = by_phase.get(ph.phase.casefold(), [])
        done = [r for r in rows if r.state == "done"]
        if len(rows) == ph.total:
            # Landed first, in sequence order, then what is still to come, as the bar fills.
            cells = "".join(RETRIED_CELL if r.attempts > 1 else "█" for r in done) + "░" * (ph.total - len(done))
            retried = retried or any(r.attempts > 1 for r in done)
        else:
            cells = progress_bar(ph.done, ph.total, ph.total)
        cell = f"{ph.phase} {cells} {ph.done}/{ph.total}   "
        if len(line) + len(cell) > width - 2:
            out.append(line.rstrip())
            line = "  "
        line += cell
    if line.strip():
        out.append(line.rstrip())
    if retried:
        out.append(f"            {RETRIED_CELL} landed after more than one attempt")


def _named_list(items: list[str], shown: int = 5) -> str:
    """The first `shown` items, then how many more."""
    more = f"   +{len(items) - shown} more" if len(items) > shown else ""
    return "   ".join(items[:shown]) + more


def _dashboard_summary(frame: forecast_module.Frame, out: list[str], width: int = 80) -> None:
    """
    Under FINISHED: what the whole sequence used, the targets that took longest, and those that
    needed more than one go - more attempts, more reviews, a question to the arbiter - which is
    where the plan was hard, and where to look first.
    """
    from phasekit import usage as usage_module

    fmt = usage_module.format_duration
    if frame.total_spend is not None and frame.total_spend.requests > 0:
        # Wrapped between its parts, never inside one ("3.3M out" stays whole).
        used = [""]
        for part in usage_module.format_spend_line(frame.total_spend).split(", "):
            joined = f"{used[-1]}, {part}" if used[-1] else part
            if used[-1] and 12 + len(joined) + 1 > width:
                used[-1] += ","
                used.append(part)
            else:
                used[-1] = joined
        out += [("  used      " if i == 0 else " " * 12) + part for i, part in enumerate(used)]
    work = [r for r in frame.rows if r.minutes is not None]
    if work:
        agent = sum(float(r.minutes or 0) for r in work)
        out.append(f"  work      {fmt(agent)} of agent time over {len(work)} target{'s' if len(work) != 1 else ''}")
        slow = sorted(work, key=lambda r: -float(r.minutes or 0))[:3]
        out.append("  slowest   " + "   ".join(f"{r.target} {fmt(r.minutes)}" for r in slow))
    retried = sorted((r for r in frame.rows if r.attempts > 1), key=lambda r: (-r.attempts, r.target))
    if retried:
        out.append("  retried   " + _named_list([f"{r.target} x{r.attempts}" for r in retried]))
    reviewed = sorted((r for r in frame.rows if r.reviews > 1), key=lambda r: (-r.reviews, r.target))
    if reviewed:
        out.append("  reviewed  " + _named_list([f"{r.target} x{r.reviews}" for r in reviewed]))
    asked = [r for r in frame.rows if r.asked > 0]
    if asked:
        out.append("  arbiter   asked at " + _named_list([r.target for r in asked]))


def _dashboard_waiting(frame: forecast_module.Frame, out: list[str],
                       fmts: forecast_module.DateFormats | None = None) -> bool:
    """
    Show-Dashboard's "now" while a live run waits: for the owner's answer, for a usage limit to
    reset, or for a dropped connection. Such a run writes little for a long while and would
    otherwise read as a target gone quiet. False when nothing waits.
    """
    from phasekit import accounts as accounts_module
    from phasekit import forecast as forecast_module
    from phasekit import gates as gates_module
    from phasekit import plan as plan_module
    from phasekit import usage as usage_module

    if fmts is None:
        fmts = forecast_module.DEFAULT_DATE_FORMATS
    w = frame.waiting
    if w is None:
        return False
    row = next((r for r in frame.rows if r.target.casefold() == w.target.casefold()), None)
    label = plan_module.limit_text(row.label, 43) if row else ""
    left = max(0.0, (w.until - frame.now.replace(tzinfo=None)).total_seconds() / 60)
    until = forecast_module.invariant(
        w.until, fmts.wait_other_day if w.until.date() != frame.now.date() else fmts.wait_same_day
    )
    if w.kind == "owner":
        out += [f"  now       {w.target:<6}{label:<44}waiting for you",
                f'            answer by {until}:  phasekit reply {w.target} -Text "..."',
                f"            the question: {gates_module.join_path(frame.log_dir, 'auto-waiting.txt')}"]
    elif w.kind == "limit":
        on = ""
        if w.account:
            try:
                labels = accounts_module.account_labels(accounts_module.claude_accounts())
            except Exception:
                labels = plan_module.CaseInsensitiveDict()
            on = f" on {labels.get(w.account) or w.account}"
        out += [f"  now       {w.target:<6}{label:<44}waiting for a reset",
                f"            usage limit{on}: resumes ~{until} (in {usage_module.format_duration(left)})"]
    else:
        out += [f"  now       {w.target:<6}{label:<44}waiting to retry",
                f"            the connection dropped: resumes ~{until} (in {usage_module.format_duration(left)})"]
    return True


def _dashboard_now(frame: forecast_module.Frame, out: list[str],
                   fmts: forecast_module.DateFormats | None = None) -> None:
    """Show-Dashboard's "now": what is waiting, merging, running or quiet, or nothing."""
    from phasekit import forecast as forecast_module
    from phasekit import loopguard as loopguard_module
    from phasekit import plan as plan_module
    from phasekit import usage as usage_module

    if fmts is None:
        fmts = forecast_module.DEFAULT_DATE_FORMATS
    if _dashboard_waiting(frame, out, fmts):
        return
    now_ticks = usage_module.ticks_of(frame.now)
    running = [r for r in frame.rows if r.state == "running"]
    merging = [r for r in frame.rows if r.state == "merging"]
    stalled = [r for r in frame.rows if r.state == "stalled"]
    parked = [r for r in frame.rows if r.state == "parked"]
    if merging and not running:
        # Committed, gates running, no log growing: not a stall.
        for r in merging:
            out.append(f"  now       {r.target:<6}{plan_module.limit_text(r.label, 43):<44}committed, merging")
            out.append(_dashboard_on_line(r))
    elif running:
        for r in running:
            assert r.latest is not None
            since = usage_module.format_duration(usage_module.total_minutes(now_ticks - r.latest))
            # Its compactions so far, and whether the loop guard is acting on it (PLAN.md 1.15).
            rows = loopguard_module.compaction_summary(frame.log_dir, str(r.target))
            row = loopguard_module.lookup(rows, str(r.target))
            state = f"looping, running {since}" if row is not None and row.looping else f"running {since}"
            out.append(f"  now       {r.target:<6}{plan_module.limit_text(r.label, 43):<44}{state}")
            out.append(_dashboard_on_line(r) + loopguard_module.format_compaction_note(row))
    elif stalled:
        for r in stalled:
            assert r.last is not None
            quiet = usage_module.format_duration(usage_module.total_minutes(now_ticks - r.last))
            out.append(f"  now       {r.target:<6}{plan_module.limit_text(r.label, 43):<44}quiet for {quiet}")
            out.append(_dashboard_on_line(r))
    elif parked:
        # The sequence stopped with this branch committed and not merged: STOPPED below says why.
        for r in parked:
            out.append(f"  now       {r.target:<6}{plan_module.limit_text(r.label, 43):<44}committed, not merged")
            out.append(_dashboard_on_line(r))
    elif frame.remaining > 0:
        out.append("  now       nothing running")


def _dashboard_runner(frame: forecast_module.Frame, out: list[str],
                      fmts: forecast_module.DateFormats | None = None) -> None:
    """
    Show-Dashboard's "runner". Everything above it outlives the process that wrote it: this
    line tells a killed run apart.
    """
    from phasekit import forecast as forecast_module

    if fmts is None:
        fmts = forecast_module.DEFAULT_DATE_FORMATS
    rn = frame.runner
    if rn and not rn.alive:
        if rn.here:
            out += [f"  runner    no process — the runner was killed on {rn.target}, it did not stop",
                    "            nothing else records this: restart with  phasekit auto -Push -Detach"]
        else:
            out.append(f"  runner    marked as running on {rn.machine}, which is not this machine")
    elif rn and rn.alive:
        if rn.started is None:
            raise _NullMethodCall("You cannot call a method on a null-valued expression.")
        out.append(f"  runner    process {rn.pid}, since {forecast_module.invariant(rn.started, fmts.stamp)}")
    elif frame.paused is not None:
        where = f" at {frame.paused.target}" if frame.paused.target else ""
        when = f" since {forecast_module.invariant(frame.paused.since, fmts.stamp)}" if frame.paused.since else ""
        out.append(f"  runner    PAUSED{where}{when} — phasekit resume carries on")
        reason = getattr(frame.paused, "reason", "")
        if reason:
            out.append(f"            for the owner's check {reason}")
    elif frame.live:
        out.append("  runner    unmarked — something is running that did not leave a mark")
    elif frame.remaining > 0 and not frame.finished:
        out.append("  runner    none — no sequence is walking these targets")


def _dashboard_pace(frame: forecast_module.Frame, out: list[str]) -> None:
    """Show-Dashboard's "pace" and "left", once a target's time has been measured."""
    from phasekit import usage as usage_module

    p = frame.pace
    if p.samples > 0:
        typical = usage_module.format_duration(p.typical_minutes)
        quick = usage_module.format_duration(p.quick_minutes)
        # The agent's time is in its logs; the gates, the review and the merge after it are the
        # forecast's overhead, so "left" adds up to the same time the forecast walks.
        fmt = usage_module.format_duration
        f = frame.forecast
        if f is not None and f.typical is not None and f.typical_target is not None:
            # The forecast's own numbers, so that "left" and the date it gives agree.
            agent, between = f.typical_target, f.overhead_minutes
            basis = f"from the last {f.samples} targets" if f.samples > 1 else "from 1 target"
            out += ["", f"  pace      typical target {fmt(agent + between)}: {fmt(agent)} agent, "
                        f"{fmt(between)} gates, review and merge   ({basis})", ""]
            work: float | None = f.typical.work_minutes + between * frame.remaining
            waits = f.typical.waits
        else:
            out += ["", f"  pace      typical target {typical}   quickest quarter {quick}   ({p.samples} measured)", ""]
            work, waits = p.working_left, 0
        if frame.remaining == 0:
            out.append("  left      nothing — every target in the sequence has landed")
        else:
            # Two clocks, each named for what it counts: the work, and the wall clock so far.
            word = "target" if frame.remaining == 1 else "targets"
            reset = ""
            if waits:
                reset = f", and {waits} wait{'s' if waits > 1 else ''} for an allowance to reset"
            out += [f"  left      {frame.remaining} {word}",
                    f"            ~{fmt(work)} at the typical pace{reset}"]
            if p.observed_left is not None and p.observed_minutes is not None:
                out.append(f"            ~{usage_module.format_duration(p.observed_left)} at the pace so far: "
                           f"{usage_module.format_duration(p.observed_minutes)} per target, "
                           "sleep, stops and waits included")


def run_dashboard(args: argparse.Namespace) -> int:
    """
    Invoke-Dashboard: how far the sequence has got, what it is doing now, roughly how much is
    left; with -Watch, drawn again every DASHBOARD_REFRESH seconds, the config re-read each time.
    """
    import time

    from phasekit import forecast as forecast_module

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
    """Invoke-Draft: an interactive session that writes the plan; -DryRun shows its prompt."""
    from phasekit import scaffold as scaffold_module

    try:
        text, code = scaffold_module.run_draft(args.text, args.dry_run)
    except scaffold_module.ScaffoldError as exc:
        throw(str(exc))
        return 1
    write_stdout(text)
    return code


# `help` and every command of Show-Help in bin/phasekit.ps1, each with its handler.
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
    # Invariant 1: never a sequence on the installation itself (PLAN.md 0.3). Checked before
    # anything else, as pwsh checks it before detaching. A dry run changes nothing and is let
    # through; merge has no dry run, so it is always checked.
    if args.command == "merge" or (args.command in _GUARDED_RUN_COMMANDS and not args.dry_run):
        from phasekit import run as run_module

        if run_module.guarded(args.command, args.dry_run) and run_module.refuse_installation(args.command, args.config):
            return 1
    # Detaching forwards the same command minus -Detach, so the child does the real work. Any
    # command detaches, as in pwsh; inside a detached runner -Detach is ignored.
    if args.detach and not os.environ.get("PHASEKIT_DETACHED"):
        return run_detached(args, word)
    return HANDLERS[args.command](args)

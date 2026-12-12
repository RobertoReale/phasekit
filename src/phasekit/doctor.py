"""
The doctor: Get-DoctorFindings, what a sequence needs, checked before it starts and without
spending quota. `run_doctor` in cli.py prints the findings; auto's pre-flight asks for them too.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from phasekit import config as config_module

if TYPE_CHECKING:
    from phasekit import models as models_module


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
    # Every session runs in bypassPermissions, which Claude Code refuses to start as root on
    # Linux and macOS outside a sandbox it recognises: the first target would stop at once.
    geteuid = getattr(os, "geteuid", None)
    if geteuid is not None and geteuid() == 0 and cfg.permission_mode == "bypassPermissions":
        out.append(DoctorFinding(
            "warning", "claude",
            "phasekit runs as root, and Claude Code refuses the permission mode every session runs in "
            "(bypassPermissions) as root, unless it recognises a sandbox",
            "run phasekit as a user that is not root (Claude Code's dev container does: "
            "https://code.claude.com/docs/en/devcontainer)"))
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
    typing `phasekit` there runs whatever the profile points at, usually the phasekit.ps1 of an
    old checkout, not this version. The gates are not affected: they run pwsh -NoProfile.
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

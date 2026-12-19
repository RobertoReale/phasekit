"""
phasekit.json: discovery, loading, defaults and validation.

The port of Find-PhaseKitConfig and Get-PhaseKitConfig (legacy/pwsh/lib/PhaseKit.ps1). It reproduces what
they do with the values a JSON file can hold, PowerShell's reading of them included: a key
whose value is false, 0 or "" is "not set" for the keys read with a truthiness test, and a
number is parsed from its text. The error messages are the same, word for word.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import shlex
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

# The same value as `version` in pyproject.toml (tests/unit/test_version_unit.py).
VERSION = "2.2.1"

CONFIG_NAME = "phasekit.json"

NO_CONFIG_MESSAGE = "No phasekit.json found here or in any parent directory. Run: phasekit init"

# A model: "opus", "opus/xhigh", "agy:gemini-4-hydrogen-high".
_SPEC = re.compile(r"^(agy:)?[\w.-]+(/[\w-]+)?$")
_FLOAT = re.compile(r"^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*$")
_INT = re.compile(r"^\s*[+-]?\d+\s*$")

# The on/off keys. Read as PowerShell's [bool], so the text "false" is true: lint says so.
BOOLEAN_KEYS = (
    "requireCleanTree", "notify", "strictMcp", "skipVerifiedGates", "handoff", "lessons", "review",
    "lintBeforeAuto", "preflight", "agyCredits", "autoTier", "switchAccounts", "resumeAtLogon",
    "keepAwake", "arbiter",
)
# Every key phasekit.json is read for (tests/unit/test_config_keys_unit.py keeps this in step
# with the readers below). Any other key is a typo, and a typo is a default quietly kept.
CONFIG_KEYS = frozenset({
    *BOOLEAN_KEYS,
    "workingDir", "codeDir", "plan", "prompts", "logDir", "model", "effort", "branchPrefix", "mainBranch",
    "verify", "dateFormat", "shell", "permissionMode", "stallMinutes", "noProgressMinutes", "escalationTimeoutHours",
    "notifyUrl", "lessonsMax", "lessonsMaxChars", "reviewModel", "reviewEffort", "arbiterModel",
    "arbiterEffort", "tiers", "limitFallback", "fixRounds", "planSections", "planReferenceLabel",
    "usageLimit", "autoCompact", "gates", "autoSequence", "pauseGroup",
    # An editor's schema reference is not a setting, and not a typo.
    "$schema",
})
# The Claude Code permission modes a session may write code in: none asks a person, who is
# not there. bypassPermissions checks nothing; auto has a classifier review each action and
# refuse the risky ones, which the agent is told and works around, or stops on.
PERMISSION_MODES = ("bypassPermissions", "auto")
USAGE_LIMIT_KEYS = frozenset({"maxRetries", "waitMinutes", "maxContextRestarts"})
GATE_KEYS = frozenset({"name", "run", "cwd", "shell", "retries", "timeoutMinutes", "paths", "slow"})

# Named presets for "dateFormat" in phasekit.json and -DateFormat on the CLI.
DATE_FORMAT_PRESETS: dict[str, str] = {
    "dmy": "dd/MM/yyyy",
    "mdy": "MM/dd/yyyy",
    "iso": "yyyy-MM-dd",
}


def resolve_date_format(value: Any) -> str:
    """Resolve a preset ("dmy", "mdy", "iso") or validate a custom date format string."""
    text = ps_str(value).strip()
    if not text:
        return ""
    preset = DATE_FORMAT_PRESETS.get(text.lower())
    if preset is not None:
        return preset
    if not any(tok in text for tok in ("yyyy", "dd", "MM")):
        raise _fail(
            f"\"dateFormat\" is '{text}'. Use \"dmy\", \"mdy\", \"iso\", or a format with "
            'dd, MM, yyyy (for example "dd/MM/yyyy HH:mm").'
        )
    return text


GATE_SHELLS = ("auto", "native", "pwsh", "sh", "cmd")


def validate_gate_shell(value: Any, where: str = '"shell"') -> str:
    """Validate and normalize a gate shell mode."""
    text = ps_str(value).strip().lower()
    if text not in GATE_SHELLS:
        allowed = ", ".join(f'"{s}"' for s in GATE_SHELLS)
        raise _fail(f"{where} is '{ps_str(value)}'. It must be one of {allowed}.")
    return text


class ConfigError(Exception):
    """A phasekit.json that cannot be used. str() is the message pwsh throws."""


def _fail(message: str) -> ConfigError:
    return ConfigError(f"phasekit.json: {message}")


@dataclass
class Config:
    """What Get-PhaseKitConfig returns. Field names are its keys in snake_case."""

    config_path: str
    config_dir: str
    working_dir: str
    code_dir: str
    plan: str = "PLAN.md"
    prompts: str = "PROMPTS.md"
    log_dir: str = ".phasekit/logs"
    model: Any = "opus"
    effort: Any = "high"
    branch_prefix: Any = "plan/phase-"
    # Empty on purpose: the main branch is detected from the repository.
    main_branch: Any = ""
    # Empty keeps the default dashboard formats; "dmy", "mdy", "iso", or a custom pattern.
    date_format: str = ""
    # Default shell for gates ("auto", "native", "pwsh", "sh", "cmd").
    shell: str = "auto"
    # The Claude Code permission mode a session that writes code runs in (PERMISSION_MODES).
    permission_mode: str = "bypassPermissions"
    require_clean_tree: bool = True
    max_retries: int = 6
    wait_minutes: int = 20
    max_context_restarts: int = 2
    stall_minutes: float = 45
    # Agent minutes with no change to the tree before the progress watchdog acts; 0 is off.
    no_progress_minutes: float = 120
    # Where the conversation is compacted: see the autoCompact note in Get-PhaseKitConfig.
    auto_compact: Any = 400000
    strict_mcp: bool = False
    skip_verified_gates: bool = True
    handoff: bool = True
    notify: bool = True
    verify: str = "full"
    lessons: bool = True
    lessons_max: int = 30
    lessons_max_chars: int = 6000
    review: bool = False
    review_model: str | None = "opus"
    review_effort: str = "high"
    fix_rounds: list[str] = field(default_factory=list)
    plan_sections: list[str] = field(default_factory=lambda: ["Done when"])
    plan_reference_label: str = "Reference"
    lint_before_auto: bool = True
    preflight: bool = True
    agy_credits: bool = False
    tiers: dict[str, str] | None = None
    auto_tier: bool = False
    limit_fallback: list[str] = field(default_factory=list)
    switch_accounts: bool = False
    # `phasekit auto` registers the logon task itself, so a reboot carries the sequence on.
    resume_at_logon: bool = False
    # The machine does not go to sleep on its own while a sequence runs.
    keep_awake: bool = False
    # Hours a question the arbiter left to the owner waits for an answer before its
    # recommendation is applied; 0 stops for a person at once, as before.
    escalation_timeout_hours: float = 0
    # A push service (ntfy.sh or any webhook) that gets every notice too, to reach a phone.
    notify_url: str = ""
    arbiter: bool = False
    arbiter_model: str = "opus"
    arbiter_effort: str = "high"
    review_models: list[str] = field(default_factory=lambda: ["opus"])
    gates: list[Any] = field(default_factory=list)
    auto_sequence: list[Any] = field(default_factory=list)
    # The phasekit.json of the other projects that `phasekit pause` and `resume` hold and lift
    # together with this one ("pauseGroup"), absolute.
    pause_group: list[str] = field(default_factory=list)
    # What the file holds that phasekit does not read as written (a misspelt key, "false" in
    # quotes): not errors, since the run would work, but `phasekit lint` warns of each.
    key_warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# PowerShell's reading of a JSON value
# ---------------------------------------------------------------------------

def ps_str(value: Any) -> str:
    """[string] $value, as far as a JSON value goes: null is "", a whole number has no ".0"."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float) and math.isfinite(value) and value == int(value):
        return str(int(value))
    if isinstance(value, list):
        return " ".join(ps_str(v) for v in value)
    return str(value)


def ps_truthy(value: Any) -> bool:
    """`if ($value)`: false, 0, "", null and an empty array are false; an object is true.

    A one-element array takes the truthiness of its element (`[""]`, `[0]`, `[false]` are
    false); an array of two or more is true.
    """
    if isinstance(value, dict):
        return True
    if isinstance(value, list):
        return ps_truthy(value[0]) if len(value) == 1 else len(value) > 1
    return bool(value)


def ps_bool(value: Any) -> bool:
    """[bool] $value."""
    return ps_truthy(value)


def parse_datetime(value: object) -> datetime | None:
    """
    `[datetime]` of a date ConvertFrom-Json read: an ISO 8601 date with an offset becomes local
    time, one without stays as written. Anything else is None.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = re.sub(r"[Zz]$", "+00:00", value.strip())
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)  # 'o' writes seven digits; Python 3.10 reads six
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    return when.astimezone() if when.tzinfo else when


def _as_list(value: Any) -> list[Any]:
    """@($value): a list stays one, anything else becomes the one element."""
    if value is None:
        return []
    return list(value) if isinstance(value, list) else [value]


def _trimmed(value: Any) -> list[str]:
    """@($value | % { ([string] $_).Trim() } | ? { $_ })."""
    return [s for s in (ps_str(v).strip() for v in _as_list(value)) if s]


def _parse_int(text: str) -> int | None:
    """[int]::TryParse: an optional sign and digits, in the 32-bit range."""
    if not _INT.match(text):
        return None
    n = int(text)
    return n if -(2**31) <= n < 2**31 else None


def _to_int(value: Any) -> int:
    """
    [int] $value, for a number or a string of one (a fraction rounds to even). What PowerShell
    cannot convert throws there, and here raises ConfigError with the same message.
    """
    if isinstance(value, bool):
        return int(value)
    text = ps_str(value)
    if isinstance(value, (list, dict)):
        raise ConfigError(
            'Cannot convert the "System.Object[]" value of type "System.Object[]" to type "System.Int32".'
        )
    number: float | None = None
    if isinstance(value, (int, float)):
        number = float(value)
    elif _FLOAT.match(text):
        number = float(text)
    if number is None:
        raise ConfigError(
            f'Cannot convert value "{text}" to type "System.Int32". '
            f"Error: \"The input string '{text}' was not in a correct format.\""
        )
    if not -(2**31) - 0.5 <= number < 2**31 - 0.5:
        raise ConfigError(
            f'Cannot convert value "{text}" to type "System.Int32". '
            'Error: "Value was either too large or too small for an Int32."'
        )
    return round(number)


def _is_rooted(path: str) -> bool:
    """[System.IO.Path]::IsPathRooted."""
    if path.startswith(("/", "\\")):
        return True
    return os.name == "nt" and len(path) >= 2 and path[1] == ":"


# ---------------------------------------------------------------------------
# Discovery and loading
# ---------------------------------------------------------------------------

def find_config(start: str | os.PathLike[str] | None = None) -> str | None:
    """Walks up from a directory (the current one) looking for phasekit.json."""
    directory = os.path.abspath(os.getcwd() if start is None else os.fspath(start))
    while directory:
        candidate = os.path.join(directory, CONFIG_NAME)
        if os.path.exists(candidate):
            return candidate
        parent = os.path.dirname(directory)
        if parent == directory:
            break
        directory = parent
    return None


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    """Reads phasekit.json (the one found from here, when no path is given), validated."""
    given = os.fspath(path) if path else find_config()
    if not given:
        raise ConfigError(NO_CONFIG_MESSAGE)
    try:
        raw = json.loads(Path(given).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise _fail(f"cannot read {given}: {exc}") from exc
    if not isinstance(raw, dict):
        raise _fail("it must hold a JSON object.")
    return config_from_dict(raw, given)


def config_from_dict(raw: dict[str, Any], path: str) -> Config:
    config_dir = os.path.dirname(os.path.abspath(path))
    cfg = Config(config_path=path, config_dir=config_dir, working_dir=config_dir, code_dir=config_dir)
    # In the order pwsh reads the keys: with two bad keys, the first one is the error.
    _read_settings(cfg, raw)
    _read_numbers(cfg, raw)
    _read_models(cfg, raw)
    _read_switches(cfg, raw)

    # Relative paths are relative to the config file, never to the current directory, with the
    # "." and ".." segments collapsed.
    for attr in ("working_dir", "code_dir", "log_dir", "plan", "prompts"):
        value = ps_str(getattr(cfg, attr))
        if not _is_rooted(value):
            value = os.path.join(config_dir, value)
        setattr(cfg, attr, os.path.abspath(value))
    cfg.pause_group = [_group_member(config_dir, entry) for entry in cfg.pause_group]
    cfg.key_warnings = key_warnings(raw)
    return cfg


def _group_member(config_dir: str, entry: str) -> str:
    """A "pauseGroup" entry as the absolute path of a phasekit.json: a folder names the one in it."""
    path = os.path.abspath(entry if _is_rooted(entry) else os.path.join(config_dir, entry))
    return os.path.join(path, CONFIG_NAME) if not path.lower().endswith(".json") else path


def _unknown_key(key: str, known: frozenset[str], where: str) -> str:
    """The warning for a key phasekit does not read, with the known key it was probably meant to be."""
    import difflib

    folded = {k.casefold(): k for k in known if not k.startswith("$")}
    close = difflib.get_close_matches(key.casefold(), list(folded), n=1, cutoff=0.75)
    hint = f" - did you mean \"{folded[close[0]]}\"?" if close else ""
    return f"{where}\"{key}\" is not a setting phasekit reads, so it changes nothing{hint}"


def key_warnings(raw: dict[str, Any]) -> list[str]:
    """Keys phasekit.json holds that are not read as written: unknown keys, and on/off keys in quotes."""
    out = [_unknown_key(k, CONFIG_KEYS, "") for k in raw if k not in CONFIG_KEYS]
    for key in BOOLEAN_KEYS:
        value = raw.get(key)
        if isinstance(value, str):
            means = "true" if ps_bool(value) else "false"
            out.append(f"\"{key}\" is the text \"{value}\", which counts as {means}: "
                       "write true or false, without quotes")
    usage = raw.get("usageLimit")
    if isinstance(usage, dict):
        out += [_unknown_key(k, USAGE_LIMIT_KEYS, "usageLimit ") for k in usage if k not in USAGE_LIMIT_KEYS]
    for g in _as_list(raw.get("gates")):
        if isinstance(g, dict):
            gate_name = ps_str(g.get("name")) or "<unnamed>"
            out += [_unknown_key(k, GATE_KEYS, f"gate '{gate_name}' ") for k in g if k not in GATE_KEYS]
    return out


def _read_settings(cfg: Config, raw: dict[str, Any]) -> None:
    """The paths, the names and the first switches."""
    for key in ("workingDir", "codeDir", "plan", "prompts", "logDir", "model", "effort", "branchPrefix", "mainBranch"):
        if key in raw and ps_truthy(raw[key]):
            setattr(cfg, _snake(key), raw[key])
    if "requireCleanTree" in raw:
        cfg.require_clean_tree = ps_bool(raw["requireCleanTree"])
    if "notify" in raw:
        cfg.notify = ps_bool(raw["notify"])
    if "strictMcp" in raw:
        cfg.strict_mcp = ps_bool(raw["strictMcp"])
    if "verify" in raw and ps_truthy(raw["verify"]):
        mode = ps_str(raw["verify"]).strip().lower()
        # A typo must not quietly mean either mode.
        if mode not in ("full", "fast"):
            raise _fail(f"\"verify\" is '{ps_str(raw['verify'])}'. It must be \"full\" or \"fast\".")
        cfg.verify = mode
    if "dateFormat" in raw and ps_truthy(raw["dateFormat"]):
        cfg.date_format = resolve_date_format(raw["dateFormat"])
    if "shell" in raw and ps_truthy(raw["shell"]):
        cfg.shell = validate_gate_shell(raw["shell"])
    if "permissionMode" in raw and ps_truthy(raw["permissionMode"]):
        given = ps_str(raw["permissionMode"]).strip()
        chosen = next((m for m in PERMISSION_MODES if m.lower() == given.lower()), None)
        # A typo must not quietly mean either mode.
        if chosen is None:
            raise _fail(f"\"permissionMode\" is '{given}'. It must be \"bypassPermissions\" or \"auto\".")
        cfg.permission_mode = chosen
    if "pauseGroup" in raw and raw["pauseGroup"] is not None:
        entries = _as_list(raw["pauseGroup"])
        if not all(isinstance(e, str) and e.strip() for e in entries):
            raise _fail("\"pauseGroup\" must be a list of paths: the folders (or the phasekit.json) of the "
                        "other projects that pause and resume with this one.")
        cfg.pause_group = [e.strip() for e in entries]


def _read_numbers(cfg: Config, raw: dict[str, Any]) -> None:
    """The guards' minutes and the lessons' limits."""
    if "stallMinutes" in raw and raw["stallMinutes"] is not None:
        text = ps_str(raw["stallMinutes"])
        minutes = float(text) if _FLOAT.match(text) else -1.0
        if not math.isfinite(minutes) or minutes < 0:
            raise _fail(f"\"stallMinutes\" is '{text}'. It must be a number of minutes, 0 to turn the guard off.")
        cfg.stall_minutes = minutes
    if "noProgressMinutes" in raw and raw["noProgressMinutes"] is not None:
        text = ps_str(raw["noProgressMinutes"])
        minutes = float(text) if _FLOAT.match(text) else -1.0
        if not math.isfinite(minutes) or minutes < 0:
            raise _fail(f"\"noProgressMinutes\" is '{text}'. It must be a number of minutes, "
                        "0 to turn the watchdog off.")
        cfg.no_progress_minutes = minutes
    if "escalationTimeoutHours" in raw and raw["escalationTimeoutHours"] is not None:
        text = ps_str(raw["escalationTimeoutHours"])
        hours = float(text) if _FLOAT.match(text) else -1.0
        if not math.isfinite(hours) or hours < 0:
            raise _fail(f"\"escalationTimeoutHours\" is '{text}'. It must be a number of hours, "
                        "0 to stop for a person at once.")
        cfg.escalation_timeout_hours = hours
    if "notifyUrl" in raw and ps_truthy(raw["notifyUrl"]):
        url = ps_str(raw["notifyUrl"]).strip()
        if not re.match(r"^https?://[^\s/]+", url, re.IGNORECASE):
            raise _fail(f"\"notifyUrl\" is '{url}'. It must be an http:// or https:// address, "
                        "such as https://ntfy.sh/<your-topic>.")
        cfg.notify_url = url
    for key in ("lessonsMax", "lessonsMaxChars"):
        if key in raw and raw[key] is not None:
            text = ps_str(raw[key])
            n = _parse_int(text)
            if n is None or n < 1:
                raise _fail(f"\"{key}\" is '{text}'. It must be a whole number above 0.")
            setattr(cfg, _snake(key), n)


def _read_models(cfg: Config, raw: dict[str, Any]) -> None:
    """Every key that names a model: a typo is an error now, not hours later."""
    if "reviewModel" in raw and ps_truthy(raw["reviewModel"]):
        # One reviewer or several.
        models = _trimmed(raw["reviewModel"])
        for m in models:
            if not _SPEC.search(m):
                raise _fail(f"\"reviewModel\" has '{m}', which is not a model name.")
        cfg.review_models = models
        cfg.review_model = models[0] if models else None
    else:
        cfg.review_models = [cfg.review_model] if cfg.review_model else []
    if "reviewEffort" in raw and ps_truthy(raw["reviewEffort"]):
        cfg.review_effort = ps_str(raw["reviewEffort"])
    if "arbiterModel" in raw and ps_truthy(raw["arbiterModel"]):
        m = ps_str(raw["arbiterModel"]).strip()
        if not _SPEC.search(m):
            raise _fail(f"\"arbiterModel\" is '{m}', which is not a model name.")
        cfg.arbiter_model = m
    if "arbiterEffort" in raw and ps_truthy(raw["arbiterEffort"]):
        cfg.arbiter_effort = ps_str(raw["arbiterEffort"])
    if "tiers" in raw and ps_truthy(raw["tiers"]):
        tiers: dict[str, str] = {}
        given = raw["tiers"]
        for name, value in (given.items() if isinstance(given, dict) else ()):
            if name not in ("mechanical", "standard", "hard"):
                raise _fail(f"\"tiers\" has '{name}'. The tiers are mechanical, standard and hard.")
            if not _SPEC.search(ps_str(value)):
                raise _fail(
                    f"tier '{name}' is '{ps_str(value)}'. Write a model (\"sonnet\"), a model and effort "
                    "(\"opus/xhigh\") or \"agy:<id>\"."
                )
            tiers[name] = ps_str(value)
        cfg.tiers = tiers
    if "limitFallback" in raw and raw["limitFallback"] is not None:
        fallback = _trimmed(raw["limitFallback"])
        for m in fallback:
            if not _SPEC.search(m):
                raise _fail(f"\"limitFallback\" has '{m}', which is not a model name.")
        cfg.limit_fallback = fallback
    if "fixRounds" in raw and raw["fixRounds"] is not None:
        rounds = [ps_str(v).strip() for v in _as_list(raw["fixRounds"])]
        for r in rounds:
            # A typo must not become a model name that fails hours later, when the round is needed.
            if r != "same" and not _SPEC.search(r):
                raise _fail(
                    f"\"fixRounds\" has '{r}'. Each entry is \"same\", a model (\"opus\"), a model and "
                    "effort (\"opus/xhigh\") or an Antigravity model (\"agy:gemini-4-hydrogen-high\")."
                )
        cfg.fix_rounds = rounds


def _read_switches(cfg: Config, raw: dict[str, Any]) -> None:
    """The plan's checks, the on/off keys, usageLimit, autoCompact, the gates and the sequence."""
    if "planSections" in raw and raw["planSections"] is not None:
        cfg.plan_sections = _trimmed(raw["planSections"])
    if "planReferenceLabel" in raw:
        # With or without its colon; "" or null turns the check off.
        cfg.plan_reference_label = ps_str(raw["planReferenceLabel"]).strip().rstrip(":").strip()
    for key in ("skipVerifiedGates", "handoff", "lessons", "review", "lintBeforeAuto", "preflight",
                "agyCredits", "autoTier", "switchAccounts", "resumeAtLogon", "keepAwake", "arbiter"):
        if key in raw:
            setattr(cfg, _snake(key), ps_bool(raw[key]))
    usage = raw.get("usageLimit")
    if ps_truthy(usage) and isinstance(usage, dict):
        for key, attr in (("maxRetries", "max_retries"), ("waitMinutes", "wait_minutes"),
                          ("maxContextRestarts", "max_context_restarts")):
            val = usage.get(key)
            if val is not None:
                n = _to_int(val)
                # A wait of 0 minutes would spend every retry in seconds when the message
                # names no reset time.
                least = 1 if key == "waitMinutes" else 0
                if n < least:
                    raise _fail(f'"usageLimit.{key}" is \'{ps_str(val)}\'. It must be {least} or above.')
                setattr(cfg, attr, n)
    if "autoCompact" in raw and ps_truthy(raw["autoCompact"]):
        cfg.auto_compact = raw["autoCompact"]
    if ps_truthy(raw.get("gates")):
        cfg.gates = _as_list(raw["gates"])
        for g in cfg.gates:
            if not isinstance(g, dict):
                continue
            gate_name = ps_str(g.get("name")) or "<unnamed>"
            if "shell" in g and ps_truthy(g["shell"]):
                validate_gate_shell(g["shell"], where=f'gate \'{gate_name}\' "shell"')
            _check_gate_number(g, "retries", gate_name, "It must be 0 or above.")
            _check_gate_number(g, "timeoutMinutes", gate_name,
                               "It must be a number of minutes, 0 for no limit.")
    if ps_truthy(raw.get("autoSequence")):
        cfg.auto_sequence = _as_list(raw["autoSequence"])


def _check_gate_number(gate: dict[str, Any], key: str, gate_name: str, rule: str) -> None:
    """A gate's number (`retries`, `timeoutMinutes`): absent, or finite and 0 or above."""
    value = gate.get(key)
    if value is None:
        return
    text = ps_str(value)
    number = (
        float(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool)
        else (float(text) if _FLOAT.match(text) else float("nan"))
    )
    if not math.isfinite(number) or number < 0:
        raise _fail(f"gate '{gate_name}' \"{key}\" is '{text}'. {rule}")


def _snake(key: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", key).lower()


LOCK_TIMEOUT = 10.0
LOCK_RETRY = 0.05


def atomic_write_bytes(path: str | Path, data: bytes) -> None:
    """
    Write `data` to a temporary file in `path`'s directory, flush it, and replace `path`.
    Retries Windows sharing/permission errors with backoff and removes the temp file on failure.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = handle.name
            handle.write(data)
            handle.flush()
        src = tmp_path
        attempt = 1
        while True:
            try:
                os.replace(src, target)
                tmp_path = None
                return
            except PermissionError:
                if attempt >= 6:
                    raise
                time.sleep(0.05 * attempt)
                attempt += 1
    finally:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                os.remove(tmp_path)


def read_replaced_bytes(path: str | Path) -> bytes:
    """
    The bytes of a file that another process may be replacing (atomic_write_bytes). On Windows
    a file being replaced refuses to open (access denied) for a moment: read again then, a few
    times, before the error stands.
    """
    attempt = 1
    while True:
        try:
            return Path(path).read_bytes()
        except PermissionError:
            if sys.platform != "win32" or attempt >= 6:
                raise
            time.sleep(0.05 * attempt)
            attempt += 1


def _try_lock(path: Path) -> int | None:
    """
    The lock file open and locked, as a descriptor, or None while another process holds it.
    A lock file that cannot be opened for any other reason (a read-only folder, a folder that
    is a file) raises at once: waiting would not change it.
    """
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o666)
    except PermissionError:
        if sys.platform == "win32":
            return None  # pwsh has it open with FileShare.None: a sharing violation
        raise
    try:
        if sys.platform == "win32":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _unlock(fd: int) -> None:
    try:
        with contextlib.suppress(OSError):
            if sys.platform == "win32":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


@contextmanager
def file_lock(
    path: str | Path,
    *,
    timeout: float = LOCK_TIMEOUT,
    retry: float = LOCK_RETRY,
    error_factory: Callable[[Path], BaseException] | None = None,
) -> Iterator[None]:
    """Acquire an exclusive msvcrt/fcntl lock on `path` without unlinking the open handle."""
    lock_path = Path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    while True:
        fd = _try_lock(lock_path)
        if fd is not None:
            break
        if time.monotonic() > deadline:
            if error_factory is not None:
                raise error_factory(lock_path)
            raise OSError(f"the lock file is held by another process ({lock_path})")
        time.sleep(retry)
    try:
        yield
    finally:
        _unlock(fd)


def claude_env_command(directory: str, command: str = "claude", platform: str | None = None) -> str:
    """Format an OS-appropriate command snippet setting CLAUDE_CONFIG_DIR before running `command`."""
    target = sys.platform if platform is None else platform
    if target == "win32":
        escaped = directory.replace("'", "''")
        return f"$env:CLAUDE_CONFIG_DIR = '{escaped}'; {command}"
    return f"CLAUDE_CONFIG_DIR={shlex.quote(directory)} {command}"


def stop_pid_hint(pid: int, platform: str | None = None) -> str:
    """Format an OS-appropriate command hint to terminate a background process PID."""
    target = sys.platform if platform is None else platform
    if target == "win32":
        return f"Stop-Process -Id {pid}"
    return f"kill {pid}"

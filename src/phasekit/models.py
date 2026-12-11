"""
Which model runs what: the sequence's entries, the backends (Claude Code or Antigravity), the
agy command line, model specs, tiers and autoTier.

The port of Get-AutoSequence, Get-EntryTier, ConvertTo-OptionalBool, Get-AgentBackend,
Get-AgyExecutable, ConvertTo-AgentCommand, Get-AgyReadOnlyNote, Get-AgyDenial,
Format-ModelLabel, Get-TaskTier, ConvertFrom-ModelSpec, Get-TierSpec and Resolve-TargetModel
(legacy/pwsh/lib/PhaseKit.ps1). PowerShell's reading is kept where it shows: `-match` is case-insensitive,
and so is a hashtable's key (`-Targets a.1` finds the entry of `A.1`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from typing import Any

from phasekit.config import Config, ps_str, ps_truthy

_I = re.IGNORECASE

# ---------------------------------------------------------------------------
# The sequence
# ---------------------------------------------------------------------------

NOTHING_TO_RUN = 'Nothing to run. Add "autoSequence" to phasekit.json, or pass -Targets 4.2,4.3'

TIER_NAMES: tuple[str, ...] = ("mechanical", "standard", "hard")


class SequenceError(Exception):
    """An autoSequence that Get-AutoSequence refuses, with its message."""


@dataclass
class SequenceEntry:
    """One entry of Get-AutoSequence."""

    target: str
    model: Any = None
    effort: Any = None
    note: Any = None
    allow_no_commits: bool = False
    checkpoint: bool = False
    review: bool | None = None
    tier: str | None = None
    # "pauseAfter": true, or what to check. Python only: the legacy pwsh version ignores it.
    pause_after: bool | str | None = None


PAUSE_AFTER_DEFAULT = "check the product as it stands before the sequence goes on"


def pause_after_text(entry: SequenceEntry) -> str | None:
    """
    What the owner is asked to check once this target has merged ("pauseAfter"): the entry's
    own words, a default for `true`, None when the sequence is not to stop there.
    """
    given = entry.pause_after
    if isinstance(given, str):
        return given.strip() or None
    return PAUSE_AFTER_DEFAULT if given is True else None


def entry_tier(entry: dict[str, Any]) -> str | None:
    """Get-EntryTier: the entry's tier, lower-cased, or None; an unknown one is refused."""
    if not ps_truthy(entry.get("tier")):
        return None
    tier = ps_str(entry["tier"]).strip().lower()
    if tier not in TIER_NAMES:
        raise SequenceError(f"autoSequence entry {ps_str(entry.get('target'))} has tier '{ps_str(entry['tier'])}'. "
                            "The tiers are mechanical, standard and hard.")
    return tier


def optional_bool(entry: dict[str, Any], name: str) -> bool | None:
    """ConvertTo-OptionalBool: absent or null is None, anything else its truthiness."""
    return None if entry.get(name) is None else ps_truthy(entry[name])


def _entry(given: dict[str, Any]) -> SequenceEntry:
    return SequenceEntry(
        target=ps_str(given["target"]), model=given.get("model"), effort=given.get("effort"),
        note=given.get("note"), allow_no_commits=ps_truthy(given.get("allowNoCommits")),
        checkpoint=ps_truthy(given.get("checkpoint")), review=optional_bool(given, "review"),
        tier=entry_tier(given), pause_after=entry_pause_after(given),
    )


def entry_pause_after(entry: dict[str, Any]) -> bool | str | None:
    """"pauseAfter": true, false, or a non-empty string; anything else is refused before it runs."""
    value = entry.get("pauseAfter")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise SequenceError(f"autoSequence entry {ps_str(entry.get('target'))} has pauseAfter {value!r}. "
                        'It is true, or what the owner checks there ("pauseAfter": "run the app on real data").')


def auto_sequence(config: Config, targets: str | list[str] | None = None) -> list[SequenceEntry]:
    """
    Get-AutoSequence: the targets `phasekit auto` walks. With `targets` ("4.2,4.3", or a list
    of such strings), those, each with what the config says about it (its model, note,
    allowNoCommits...); otherwise the configured sequence, each entry checked.
    """
    given_targets = [targets] if isinstance(targets, str) else list(targets or [])
    if any(ps_truthy(t) for t in given_targets):
        names = [part.strip() for t in given_targets for part in t.split(",") if part.strip()]
        # A pwsh hashtable: case-insensitive keys, a later entry replaces an earlier one.
        configured: dict[str, SequenceEntry] = {}
        for e in config.auto_sequence:
            if isinstance(e, str):
                configured[e.lower()] = SequenceEntry(target=e)
            elif isinstance(e, dict) and ps_truthy(e.get("target")):
                configured[ps_str(e["target"]).lower()] = _entry(e)
        return [configured.get(n.lower()) or SequenceEntry(target=n) for n in names]

    if not ps_truthy(config.auto_sequence):
        raise SequenceError(NOTHING_TO_RUN)
    out: list[SequenceEntry] = []
    for i, e in enumerate(config.auto_sequence):
        if isinstance(e, str):
            out.append(SequenceEntry(target=e))
            continue
        given = e if isinstance(e, dict) else {}
        if not ps_truthy(given.get("target")):
            raise SequenceError(f'autoSequence entry {i} has no "target". It has: {", ".join(given)}. '
                                'Each entry is either a bare string ("4.2") or an object with a '
                                '"target" key ({ "target": "4.2", "note": "..." }).')
        out.append(_entry(given))
    return out


# ---------------------------------------------------------------------------
# Backends and the agy command line
# ---------------------------------------------------------------------------

AGY_INSTALL = ("The Antigravity CLI (agy) is not installed or not on PATH: "
               "see https://antigravity.google/docs/getting-started?tab=cli")

# The commands an Antigravity read-only run (the reviewer, the arbiter) may run: the git
# commands that only read, alone or chained with ; or &&, and nothing else. Anchored at both
# ends, with no character in the arguments that could start another command, a pipe, a
# redirection or a substitution, and with a finite-automaton (RE2-safe, no lookahead) token
# grammar rejecting `--output` / `--output=...` (while allowing `--output-indicator-*` and
# quoted flag values like `--format="%h %s"`). Byte for byte $script:AgyReadOnlyRegex of
# legacy/pwsh/lib/PhaseKit.ps1.
_AGY_BAD = r";&|<>$()`{}\r\n"
_AGY_DQ = '"'
_AGY_SQ = "'"
_AGY_TAIL = (
    rf"([^ \t{_AGY_BAD}{_AGY_DQ}{_AGY_SQ}]"
    rf"|{_AGY_DQ}[^{_AGY_BAD}{_AGY_DQ}]*{_AGY_DQ}"
    rf"|{_AGY_SQ}[^{_AGY_BAD}{_AGY_SQ}]*{_AGY_SQ})*"
)
_AGY_AFTER_OUTPUT = rf"[^= \t{_AGY_BAD}{_AGY_DQ}{_AGY_SQ}\\]"


def _agy_not(ch: str) -> str:
    return rf"[^{ch} \t{_AGY_BAD}{_AGY_DQ}{_AGY_SQ}\\]"


_AGY_DD_BODY = (
    "(" + _agy_not("o")
    + "|o(" + _agy_not("u")
    + "|u(" + _agy_not("t")
    + "|t(" + _agy_not("p")
    + "|p(" + _agy_not("u")
    + "|u(" + _agy_not("t")
    + "|t" + _AGY_AFTER_OUTPUT + "))))))"
)
_AGY_DQ_TOK = (
    rf"{_AGY_DQ}([^-{_AGY_BAD}{_AGY_DQ}][^{_AGY_BAD}{_AGY_DQ}]*"
    rf"|-[^-{_AGY_BAD}{_AGY_DQ}\\][^{_AGY_BAD}{_AGY_DQ}]*)?{_AGY_DQ}"
)
_AGY_SQ_TOK = (
    rf"{_AGY_SQ}([^-{_AGY_BAD}{_AGY_SQ}][^{_AGY_BAD}{_AGY_SQ}]*"
    rf"|-[^-{_AGY_BAD}{_AGY_SQ}\\][^{_AGY_BAD}{_AGY_SQ}]*)?{_AGY_SQ}"
)
_AGY_TOKEN = (
    rf"(([^- \t{_AGY_BAD}{_AGY_DQ}{_AGY_SQ}\\]|-[^- \t{_AGY_BAD}{_AGY_DQ}{_AGY_SQ}\\]|--{_AGY_DD_BODY}){_AGY_TAIL}"
    rf"|-|--(o|ou|out|outp|outpu)?|{_AGY_DQ_TOK}|{_AGY_SQ_TOK})"
)
AGY_READ_ONLY_SEGMENT = (
    rf"git (diff|log|show|status|blame|ls-files|rev-parse|merge-base|cat-file)( +{_AGY_TOKEN})*"
)
AGY_READ_ONLY_REGEX = "^" + AGY_READ_ONLY_SEGMENT + "( *(;|&&) *" + AGY_READ_ONLY_SEGMENT + ")* *$"


def agy_read_only_note() -> str:
    """Get-AgyReadOnlyNote: the rule above in words, for the prompt of every read-only run."""
    return ("The only commands you may run are git diff, log, show, status, blame, ls-files, rev-parse, "
            "merge-base and cat-file, alone or chained with ; or && - no pipe, no redirection, no $(...), "
            "no other command. Read and search files with your file-viewing and search tools, never with "
            "Select-String, Get-Content, grep or cat. Any other command is refused, and a refused command "
            "ends your run before you can answer.")


@dataclass
class AgyDenial:
    denied: bool = False
    command: str = ""


def _json_lines(text: str) -> list[dict[str, Any]]:
    """The lines of `text` that are JSON objects with an "event", parsed."""
    out: list[dict[str, Any]] = []
    for line in text.split("\n"):
        trimmed = line.strip()
        if not trimmed.startswith("{"):
            continue
        try:
            d = json.loads(trimmed)
        except ValueError:
            continue
        if isinstance(d, dict) and "event" in d:
            out.append(d)
    return out


def agy_denial(log_tail: str) -> AgyDenial:
    """
    Get-AgyDenial: whether an Antigravity run ended refused (its last result carries a
    denied_actions entry), and the command line of the last tool step that failed.
    """
    out = AgyDenial()
    command = ""
    for d in _json_lines(log_tail):
        step = d.get("step_update")
        result = d.get("result")
        if _eq(d["event"], "step_update") and isinstance(step, dict) \
                and _eq(ps_str(step.get("state")), "ERROR") and ps_truthy(step.get("tool_info")):
            p = step["tool_info"].get("parameters") if isinstance(step["tool_info"], dict) else None
            if ps_truthy(p) and isinstance(p, dict) and "CommandLine" in p:
                command = ps_str(p["CommandLine"])
        elif _eq(d["event"], "result") and ps_truthy(result):
            # `$r.PSObject.Properties['denied_actions'] -and @($r.denied_actions).Count`: a
            # null is one item there, an empty list none.
            actions = result.get("denied_actions", []) if isinstance(result, dict) else []
            out.denied = isinstance(result, dict) and "denied_actions" in result \
                and (not isinstance(actions, list) or len(actions) > 0)
            out.command = command if out.denied else ""
            command = ""
    return out


def _eq(a: Any, b: str) -> bool:
    """pwsh `-eq` between strings: case-insensitive."""
    return isinstance(a, str) and a.lower() == b.lower()


def agent_backend(model: str) -> str:
    """Get-AgentBackend."""
    return "agy" if re.search(r"^agy:", model, _I) else "claude"


def agy_executable() -> str | None:
    """Get-AgyExecutable: PATH first, then the installer's default places."""
    found = shutil.which("agy")
    if found:
        return found
    candidates: list[str] = []
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(os.path.join(os.environ["LOCALAPPDATA"], "agy", "bin", "agy.exe"))
    home = os.path.expanduser("~")
    if home and home != "~":
        candidates += [os.path.join(home, ".local", "bin", "agy"), os.path.join(home, ".agy", "bin", "agy")]
    return next((p for p in candidates if os.path.exists(p)), None)


@dataclass
class AgentCommand:
    exe: str
    args: list[str]
    backend: str


# Lower-cased: pwsh's -in compares case-insensitively.
_WITH_VALUE = ("--permission-mode", "--effort", "--output-format", "--autocompact", "--settings")
_ALONE = ("--verbose", "--strict-mcp-config")
_LISTS = ("--allowedtools", "--disallowedtools")


def _drop_agy(value: str) -> str:
    return re.sub(r"^agy:", "", value, flags=_I)


def convert_to_agent_command(claude_args: list[str], allow_credits: bool = False) -> AgentCommand:
    """
    ConvertTo-AgentCommand: which CLI runs these claude-style arguments, and the arguments it
    gets. Antigravity runs an "agy:<slug>" model or resumes an "agy:<id>" conversation; its
    arguments are translated, a read-only run (recognised by its --allowedTools) runs in plan
    mode with only the read-only git commands allowed, and --settings carries useG1Credits,
    so a spent plan quota never quietly turns into paid credits (invariants 6 and 7).
    """
    a = [str(x) for x in claude_args]

    def after(flag: str) -> str:
        # [array]::IndexOf: the first exact (case-sensitive) match.
        i = a.index(flag) if flag in a else -1
        return a[i + 1] if 0 <= i < len(a) - 1 else ""

    model = after("--model")
    resume_id = after("--resume")
    backend = "agy" if re.search(r"^agy:", resume_id, _I) else agent_backend(model)
    if backend == "claude":
        return AgentCommand("claude", a, "claude")

    exe = agy_executable()
    if not exe:
        raise RuntimeError(AGY_INSTALL)

    # -contains, -eq and -in compare case-insensitively.
    read_only = "--allowedtools" in (x.lower() for x in a)
    out: list[str] = []
    k = 0
    while k < len(a):
        x = a[k].lower()
        has_next = k + 1 < len(a)
        if x == "-p" and has_next:
            out += ["-p", a[k + 1]]
            k += 2
        elif x == "--resume" and has_next:
            out += ["--conversation", _drop_agy(a[k + 1])]
            k += 2
        elif x == "-c":
            out.append("--continue")
            k += 1
        elif x == "--model" and has_next:
            # A Claude alias ("opus") means nothing to agy: a resumed Antigravity
            # conversation then keeps its own model.
            if re.search(r"^agy:", a[k + 1], _I):
                out += ["--model", _drop_agy(a[k + 1])]
            k += 2
        elif x in _WITH_VALUE:
            k += 2
        elif x in _ALONE:
            k += 1
        elif x in _LISTS:
            k += 1
            while k < len(a) and not a[k].startswith("-"):
                k += 1
        else:
            out.append(a[k])
            k += 1
    out += ["--output-format", "stream-json"]
    out += ["--mode", "plan"] if read_only else ["--dangerously-skip-permissions"]
    settings: dict[str, Any] = {"useG1Credits": bool(allow_credits)}
    if read_only:
        settings["permissions"] = {"allow": [f"command(regex:{AGY_READ_ONLY_REGEX})"]}
    # ConvertTo-Json -Compress: no spaces, and none of <, >, & or ' escaped.
    out += ["--settings", json.dumps(settings, separators=(",", ":"), ensure_ascii=False)]
    return AgentCommand(exe, out, "agy")


def command_line(exe: str, args: list[str]) -> list[str]:
    """
    The argv that runs `exe` with `args`. A plain list: on Windows an `agy.cmd` gets it
    through list2cmdline and cmd.exe, and the read-only `--settings` JSON (its `|`, `<`, `>`
    and `\\"`) reaches the fake agy byte for byte (docs/port-notes.md, 3.8). One place to
    change should a real `.cmd` agy need other quoting.
    """
    return [exe, *args]


# ---------------------------------------------------------------------------
# Model specs, tiers and the model each target runs on
# ---------------------------------------------------------------------------

def format_model_label(model: Any, effort: Any, separator: str = "/") -> str:
    """Format-ModelLabel: "opus/high", or just the id of an agy model (its effort is in its name)."""
    m, e = ps_str(model), ps_str(effort)
    if not e or agent_backend(m) == "agy":
        return m
    return f"{m}{separator}{e}"


@dataclass
class ModelSpec:
    model: str
    effort: str | None


def model_spec(spec: Any) -> ModelSpec:
    """ConvertFrom-ModelSpec: "opus/xhigh" -> opus, xhigh; "sonnet" -> no effort; "agy:<id>" as is."""
    s = ps_str(spec).strip()
    if agent_backend(s) == "agy":
        return ModelSpec(s, None)
    m, _, e = s.partition("/")
    return ModelSpec(m, e or None)


# The classifier is deliberately plain - keywords and length - so that `phasekit models` can
# say why each target got what it got. $script:TierSignals of legacy/pwsh/lib/PhaseKit.ps1.
TIER_SIGNALS: dict[str, str] = {
    "hard": (r"algorithm|concurren\w*|race condition|\brace\b|deadlock|security|crypto\w*|authenticat\w*|"
             r"migrat\w*|performance|perf budget|precision|parser|scheduler|state machine|reconcil\w*|"
             r"invariant|data loss|architecture|consisten\w*|transaction"),
    "mechanical": (r"\bdocs?\b|documentation|readme|changelog|screenshot\w*|store listing|rename|typo|"
                   r"translation|copy edit|bump|version number|licen[cs]e|\bicon\b|formatting|"
                   r"release notes|comment\w*"),
}


@dataclass
class TaskTier:
    tier: str
    why: str


def _signals(text: str, kind: str) -> list[str]:
    """The distinct matches of one kind of signal, lower-cased, in the order they appear."""
    return list(dict.fromkeys(m.group(0).lower() for m in re.finditer(TIER_SIGNALS[kind], text, _I)))


def task_tier(config: Config, target: str) -> TaskTier:
    """
    Get-TaskTier: mechanical, standard or hard, from the target's own plan section, with the
    reason. Hard: two or more signs of a hard problem or over 900 words. Mechanical: signs of
    mechanical work, none of a hard one, and under 500 words. Everything else: standard.
    """
    from phasekit.plan import plan_section_text  # plan imports this module

    text = ""
    try:
        text = plan_section_text(config, target)
    except Exception:  # pwsh's `try { } catch { }`: no section is no section
        text = ""
    if not text:
        return TaskTier("standard", "no plan section to read")
    words = len([w for w in re.split(r"\s+", text) if w])
    hard = _signals(text, "hard")
    mech = _signals(text, "mechanical")
    if len(hard) >= 2 or words > 900:
        why: list[str] = []
        if hard:
            why.append("mentions " + ", ".join(hard[:4]))
        if words > 900:
            why.append(f"{words} words")
        return TaskTier("hard", "; ".join(why))
    if mech and not hard and words < 500:
        return TaskTier("mechanical", "mentions " + ", ".join(mech[:4]) + f"; {words} words")
    return TaskTier("standard", f"{words} words, no strong sign either way")


def tier_spec(config: Config, tier: str) -> ModelSpec:
    """
    Get-TierSpec: the model and effort a tier runs on - the person's "tiers" when set,
    otherwise mechanical = sonnet/medium, standard = the configured model and effort, hard =
    the configured model at xhigh.
    """
    for name, value in (config.tiers or {}).items():
        if name.lower() == tier.lower() and ps_truthy(value):
            return model_spec(value)
    if tier == "mechanical":
        return ModelSpec("sonnet", "medium")
    if tier == "hard":
        return ModelSpec(config.model, None if agent_backend(ps_str(config.model)) == "agy" else "xhigh")
    return ModelSpec(config.model, config.effort)


@dataclass
class TargetModel:
    model: Any
    effort: Any
    tier: str | None
    source: str


def resolve_target_model(config: Config, item: SequenceEntry | None, cli_model: str = "",
                         cli_effort: str = "") -> TargetModel:
    """
    Resolve-TargetModel: the model and effort a target runs on, and why - the entry's own
    "model" first; then its "tier", or the tier "autoTier" reads from the plan; then the
    defaults (the command line's -Model and -Effort, else phasekit.json's). An entry's
    "effort" still applies on top of a model it names.
    """
    item_effort = ps_str(item.effort) if item is not None and ps_truthy(item.effort) else None
    if item is not None and ps_truthy(item.model):
        return TargetModel(ps_str(item.model), item_effort or cli_effort, None, "set on the entry")
    tier = item.tier if item is not None and item.tier else None
    why = "tier set on the entry"
    if not tier and ps_truthy(config.auto_tier) and item is not None:
        auto = task_tier(config, item.target)
        tier, why = auto.tier, f"auto: {auto.why}"
    if tier:
        spec = tier_spec(config, tier)
        return TargetModel(spec.model, item_effort or spec.effort, tier, f"{tier} ({why})")
    model = cli_model or config.model
    effort = item_effort or cli_effort or config.effort
    source = "default model, effort set on the entry" if item_effort else "default"
    return TargetModel(model, effort, None, source)

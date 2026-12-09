"""
`phasekit stats`: what a sequence has used and produced, read back from the logs and git.

Everything here is derived, nothing is recorded for it: the phase, review and arbiter logs give
the tokens, the API price and the time each run took (from the stamp in its name to its last
write, and the minutes of real activity inside it); the merge commits on the main branch give
when each target landed and how much code it changed; the log names give the attempts, review
rounds and arbiter calls; lessons.json the lessons. So the figures are honest about a run this
process never saw, one that died, and one carried on by the other implementation.

Python only: the legacy pwsh version has no `stats` (it gets fixes for real bugs only).
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from phasekit import git as git_module
from phasekit import lessons as lessons_module
from phasekit import models as models_module
from phasekit.config import Config, ps_str
from phasekit.forecast import invariant
from phasekit.plan import CaseInsensitiveDict
from phasekit.usage import (
    LogSpend,
    file_ticks,
    format_duration,
    format_token_count,
    from_ticks,
    log_spend,
    net_custom_fixed,
    percentile,
    read_log_usage,
    ticks_of,
    total_minutes,
)

STATS_JSON = "stats.json"
STATS_TEXT = "stats.txt"

# How many reviewed targets must all pass on the first round before that is worth a remark.
LENIENT_AFTER = 5

_RUN_LOG = re.compile(
    r"^(?P<kind>phase|review|arbiter)-(?P<target>.+)-(?P<stamp>\d{8}-\d{6})(?:-\d+)?\.log$",
    re.IGNORECASE,
)
_SHORTSTAT = re.compile(r"(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?")


# ---------------------------------------------------------------------------
# What is counted
# ---------------------------------------------------------------------------

@dataclass
class Tokens:
    """Tokens of one kind of run, every attempt added up."""

    requests: int = 0
    fresh: int = 0
    read: int = 0
    write: int = 0
    output: int = 0
    usd: float = 0.0

    @property
    def total(self) -> int:
        """Every token the model processed: new input, cache reads and writes, and output."""
        return self.fresh + self.read + self.write + self.output

    def add(self, other: Tokens | LogSpend) -> None:
        self.requests += other.requests
        self.fresh += other.fresh
        self.read += other.read
        self.write += other.write
        self.output += other.output
        self.usd += other.usd

    def as_json(self) -> dict[str, Any]:
        return {"requests": self.requests, "input": self.fresh, "cacheRead": self.read, "cacheWrite": self.write,
                "output": self.output, "total": self.total, "usd": round(self.usd, 4)}


@dataclass
class Run:
    """One log: a run of the agent, the reviewer or the arbiter."""

    kind: str  # phase | review | arbiter
    start: int  # local wall-clock ticks, from the name
    end: int  # local wall-clock ticks, the last write
    active: float  # minutes of real activity (gaps under a quarter of an hour)
    tokens: LogSpend

    @property
    def minutes(self) -> float:
        return total_minutes(self.end - self.start)


@dataclass
class Merge:
    """The merge commit that landed a target on the main branch."""

    at: int  # local wall-clock ticks
    commits: int
    files: int
    insertions: int
    deletions: int


@dataclass
class TargetStats:
    target: str
    done: bool
    runs: list[Run] = field(default_factory=list)
    merge: Merge | None = None

    def _of(self, kind: str) -> list[Run]:
        return [r for r in self.runs if r.kind == kind]

    @property
    def attempts(self) -> int:
        return len(self._of("phase"))

    @property
    def reviews(self) -> int:
        return len(self._of("review"))

    @property
    def arbiter_calls(self) -> int:
        return len(self._of("arbiter"))

    def minutes(self, kind: str) -> float:
        return sum(r.minutes for r in self._of(kind))

    def active(self, kind: str) -> float:
        return sum(r.active for r in self._of(kind))

    def tokens(self, kind: str | None = None) -> Tokens:
        t = Tokens()
        for r in self.runs:
            if kind is None or r.kind == kind:
                t.add(r.tokens)
        return t

    @property
    def first(self) -> int | None:
        return min((r.start for r in self.runs), default=None)

    @property
    def last(self) -> int | None:
        """When work on it last showed: its merge, else its last log write."""
        ends = [r.end for r in self.runs]
        if self.merge is not None:
            ends.append(self.merge.at)
        return max(ends, default=None)

    @property
    def wall(self) -> float | None:
        """Minutes from its first run to its merge (or its last log): run, review, gates and merge."""
        first, last = self.first, self.last
        if first is None or last is None or last < first:
            return None
        return total_minutes(last - first)

    @property
    def first_pass(self) -> bool | None:
        """Landed after a single review: None when it was never reviewed or has not landed."""
        if not self.done or self.reviews == 0:
            return None
        return self.reviews == 1


@dataclass
class SequenceStats:
    project: str
    targets: list[TargetStats]
    lessons: int
    now: datetime

    @property
    def done(self) -> list[TargetStats]:
        return [t for t in self.targets if t.done]

    @property
    def started(self) -> list[TargetStats]:
        return [t for t in self.targets if not t.done and t.runs]

    @property
    def first(self) -> int | None:
        return min((t.first for t in self.targets if t.first is not None), default=None)

    @property
    def last(self) -> int | None:
        return max((t.last for t in self.targets if t.last is not None), default=None)

    @property
    def elapsed(self) -> float | None:
        if self.first is None or self.last is None:
            return None
        return total_minutes(self.last - self.first)

    @property
    def on_targets(self) -> float:
        return sum(t.wall or 0.0 for t in self.targets)

    def minutes(self, kind: str) -> float:
        return sum(t.minutes(kind) for t in self.targets)

    def active(self, kind: str) -> float:
        return sum(t.active(kind) for t in self.targets)

    def tokens(self, kind: str | None = None) -> Tokens:
        total = Tokens()
        for t in self.targets:
            total.add(t.tokens(kind))
        return total

    @property
    def reviewed(self) -> list[TargetStats]:
        return [t for t in self.targets if t.first_pass is not None]

    @property
    def first_pass(self) -> int:
        return sum(1 for t in self.reviewed if t.first_pass)

    @property
    def fix_rounds(self) -> int:
        return sum(max(0, t.reviews - 1) for t in self.targets)

    @property
    def restarts(self) -> int:
        return sum(max(0, t.attempts - 1) for t in self.targets)

    @property
    def arbiter_calls(self) -> int:
        return sum(t.arbiter_calls for t in self.targets)

    @property
    def lenient(self) -> bool:
        """Every review, over enough of them, passed on the first round."""
        return len(self.reviewed) >= LENIENT_AFTER and self.first_pass == len(self.reviewed)


# ---------------------------------------------------------------------------
# Reading it
# ---------------------------------------------------------------------------

_SPEND_CACHE: dict[str, tuple[int, int, LogSpend, float]] = {}


def _stamp_ticks(stamp: str) -> int | None:
    try:
        return ticks_of(datetime.strptime(stamp, "%Y%m%d-%H%M%S"))
    except ValueError:
        return None


def _measure(path: str, st: os.stat_result) -> tuple[LogSpend, float]:
    """The tokens of a log and its minutes of activity; a log that did not change is read once."""
    key = os.path.normcase(os.path.abspath(path))
    cached = _SPEND_CACHE.get(key)
    if cached is not None and cached[0] == st.st_size and cached[1] == st.st_mtime_ns:
        return cached[2], cached[3]
    spend = log_spend(path)
    try:
        active = float(read_log_usage(path).get("active") or 0.0)
    except (OSError, ValueError):
        active = 0.0
    _SPEND_CACHE[key] = (st.st_size, st.st_mtime_ns, spend, active)
    return spend, active


def read_runs(log_dir: str) -> CaseInsensitiveDict[list[Run]]:
    """Every run log in the folder, by the target's name as its logs carry it."""
    out: CaseInsensitiveDict[list[Run]] = CaseInsensitiveDict()
    try:
        entries = [e for e in os.scandir(log_dir) if e.is_file()]
    except OSError:
        return out
    for e in sorted(entries, key=lambda x: x.name):
        m = _RUN_LOG.match(e.name)
        if not m:
            continue
        start = _stamp_ticks(m.group("stamp"))
        if start is None:
            continue
        st = e.stat()
        wall, _ = file_ticks(st)
        spend, active = _measure(e.path, st)
        run = Run(kind=m.group("kind").lower(), start=start, end=max(start, wall), active=active, tokens=spend)
        name = m.group("target")
        if name not in out:
            out[name] = []
        out[name].append(run)
    return out


def _shortstat(repo: str, base: str, head: str) -> tuple[int, int, int]:
    text = " ".join(git_module.git(repo, "diff", "--shortstat", base, head, quiet=True).lines)
    m = _SHORTSTAT.search(text)
    if not m:
        return 0, 0, 0
    return int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0)


def read_merges(config: Config, branches: Iterable[str], main: str) -> CaseInsensitiveDict[Merge]:
    """
    The merge commit on the main branch's first-parent line that landed each phase branch: the
    one whose second parent is the branch's tip, else the one git titled after the branch.
    """
    repo = config.code_dir
    wanted = list(branches)
    out: CaseInsensitiveDict[Merge] = CaseInsensitiveDict()
    if not wanted:
        return out
    log = git_module.git(repo, "log", main, "--first-parent", "--merges", "--format=%H%x09%P%x09%ct%x09%s",
                         quiet=True)
    merges: list[tuple[str, list[str], int, str]] = []
    for line in log.lines:
        parts = line.split("\t", 3)
        if len(parts) < 4:
            continue
        try:
            at = ticks_of(datetime.fromtimestamp(int(parts[2])))
        except (ValueError, OverflowError, OSError):
            continue
        merges.append((parts[0], parts[1].split(), at, parts[3]))
    tips: dict[str, str] = {}
    for branch in wanted:
        parsed = git_module.git(repo, "rev-parse", "--verify", "--quiet", branch, quiet=True).lines
        if parsed:
            tips[branch] = parsed[0].strip()
    for branch in wanted:
        tip = tips.get(branch)
        found = next((m for m in merges if len(m[1]) > 1 and tip is not None and m[1][1] == tip), None)
        if found is None:
            title = re.compile(rf"\bMerge branch '{re.escape(branch)}'", re.IGNORECASE)
            found = next((m for m in merges if len(m[1]) > 1 and title.search(m[3])), None)
        if found is None:
            continue
        commit, parents, at, _ = found
        count = git_module.git(repo, "rev-list", "--count", f"{parents[0]}..{parents[1]}", quiet=True).lines
        files, insertions, deletions = _shortstat(repo, parents[0], commit)
        out[branch] = Merge(at=at, commits=int(count[0]) if count and count[0].strip().isdigit() else 0,
                            files=files, insertions=insertions, deletions=deletions)
    return out


def _lesson_count(config: Config) -> int:
    try:
        read = lessons_module.read_lesson_store(config)
    except Exception:
        return 0
    if not read.ok or read.store is None:
        return 0
    return len(read.store.get("lessons") or [])


def _sequence_targets(config: Config, targets: str | None,
                      runs: CaseInsensitiveDict[list[Run]]) -> list[models_module.SequenceEntry]:
    """The sequence (or the -Targets given); without one, whatever the logs hold, by first run."""
    try:
        sequence = models_module.auto_sequence(config, targets)
    except Exception:
        sequence = []
    if sequence:
        return sequence
    names = sorted(runs, key=lambda n: min(r.start for r in runs[n]))
    return [models_module.SequenceEntry(target=n) for n in names]


def collect(config: Config, targets: str | None = None, now: datetime | None = None) -> SequenceStats:
    """The statistics of the sequence (or of -Targets), as the logs and the repository show them."""
    runs = read_runs(config.log_dir)
    sequence = _sequence_targets(config, targets, runs)
    snapshot = git_module.repo_snapshot(config)
    prefix = ps_str(config.branch_prefix)
    branches = [f"{prefix}{e.target}" for e in sequence if f"{prefix}{e.target}" in snapshot.branches]
    merges = read_merges(config, branches, snapshot.main) if snapshot.main_tip else CaseInsensitiveDict()
    out = []
    for e in sequence:
        done = git_module.target_done(config, e.target, snapshot, allow_no_commits=e.allow_no_commits)
        out.append(TargetStats(target=e.target, done=done,
                               runs=list(runs.get(git_module.safe_name(e.target)) or []),
                               merge=merges.get(f"{prefix}{e.target}")))
    return SequenceStats(project=os.path.basename(config.code_dir.rstrip("\\/")), targets=out,
                         lessons=_lesson_count(config), now=now or datetime.now())


# ---------------------------------------------------------------------------
# Saying it
# ---------------------------------------------------------------------------

def _usd(value: float) -> str:
    return "$" + net_custom_fixed(value, 2)


def _when(ticks: int | None) -> str:
    return "--" if ticks is None else invariant(from_ticks(ticks), "dd/MM/yyyy HH:mm")


def _share(part: int, whole: int) -> str:
    return f"{round(100 * part / whole)}%" if whole else "--"


def summary_line(s: SequenceStats) -> str:
    """One line for the journal and the notice: done, time, tokens, price, code."""
    tokens = s.tokens()
    code = [t.merge for t in s.targets if t.merge is not None]
    parts = [f"{len(s.done)} of {len(s.targets)} targets done",
             f"{format_duration(s.on_targets)} on targets",
             f"{format_token_count(tokens.total)} tokens in {tokens.requests} requests"]
    if tokens.usd > 0:
        parts.append(f"~{_usd(tokens.usd)} at API prices")
    if code:
        parts.append(f"+{sum(m.insertions for m in code):,} -{sum(m.deletions for m in code):,} lines")
    return ", ".join(parts)


def _time_lines(s: SequenceStats) -> list[str]:
    agent, review, arbiter = s.minutes("phase"), s.minutes("review"), s.minutes("arbiter")
    other = max(0.0, s.on_targets - agent - review - arbiter)
    out = [f"  time      elapsed {format_duration(s.elapsed)} ({_when(s.first)} - {_when(s.last)})",
           f"            on targets {format_duration(s.on_targets)}: agent {format_duration(agent)} "
           f"({format_duration(s.active('phase'))} active), review {format_duration(review)}, "
           f"arbiter {format_duration(arbiter) if arbiter else '--'}, gates, merge and waits {format_duration(other)}"]
    if s.elapsed is not None:
        between = max(0.0, s.elapsed - s.on_targets)
        out.append(f"            between targets {format_duration(between)} (stops, pauses, answers, a machine off)")
    walls = [t.wall for t in s.done if t.wall is not None]
    if walls:
        longest = max((t for t in s.done if t.wall is not None), key=lambda t: t.wall or 0.0)
        out.append(f"            a done target takes {format_duration(percentile(walls, 0.5))} typically (median), "
                   f"{format_duration(longest.wall)} at most ({longest.target})")
    return out


def _token_lines(s: SequenceStats) -> list[str]:
    t = s.tokens()
    agent, review, arbiter = s.tokens("phase"), s.tokens("review"), s.tokens("arbiter")
    out = [f"  tokens    {format_token_count(t.total)} in {t.requests} requests: "
           f"{format_token_count(t.fresh)} new input, {format_token_count(t.read)} cache read "
           f"({_share(t.read, t.total)}), {format_token_count(t.write)} cache write, "
           f"{format_token_count(t.output)} output",
           f"            agent {format_token_count(agent.total)}, review {format_token_count(review.total)}, "
           f"arbiter {format_token_count(arbiter.total)}"]
    if t.usd > 0:
        per = f"; ~{_usd(t.usd / len(s.done))} per done target" if s.done else ""
        priced = [f"{name} {_usd(k.usd)}" for name, k in (("agent", agent), ("review", review), ("arbiter", arbiter))
                  if k.usd > 0]
        # Antigravity's logs carry no price: its tokens are counted above, its cost is not known.
        unpriced = [name for name, k in (("agent", agent), ("review", review), ("arbiter", arbiter))
                    if k.usd <= 0 and k.total > 0]
        tail = f"; {' and '.join(unpriced)} not priced (Antigravity)" if unpriced else ""
        out.append(f"            ~{_usd(t.usd)} at API prices ({', '.join(priced)}{tail}){per}")
        out.append("            on a subscription nothing is billed by the token: this is what the API would charge")
    hours = s.active("phase") / 60
    if hours > 0:
        out.append(f"            {format_token_count(agent.total / hours)} agent tokens per active hour")
    return out


def _quality_lines(s: SequenceStats) -> list[str]:
    reviewed = len(s.reviewed)
    review = "no review yet"
    if reviewed:
        review = (f"{s.first_pass} of {reviewed} reviewed targets passed on the first round "
                  f"({_share(s.first_pass, reviewed)}), {s.fix_rounds} more review round(s)")
    out = [f"  quality   {review}",
           f"            {s.restarts} restart(s), {s.arbiter_calls} arbiter call(s), {s.lessons} lesson(s) kept"]
    if s.lenient:
        out += ["  NOTE      every review passed on the first round. A reviewer that never objects may be too",
                "            lenient: read one target's diff yourself, or add \"pauseAfter\" to an autoSequence",
                "            entry so the sequence stops there for a person to check the product as a whole."]
    return out


def _table(s: SequenceStats) -> list[str]:
    head = "  {:<8} {:<8} {:>7} {:>7} {:>7} {:>5} {:>7} {:>8} {:>9}  {}".format(
        "target", "state", "time", "agent", "review", "tries", "reviews", "tokens", "API $", "lines")
    out = [head]
    for t in s.targets:
        state = "done" if t.done else "started" if t.runs or t.merge is not None else "queued"
        tokens = t.tokens()
        lines = f"+{t.merge.insertions:,} -{t.merge.deletions:,}" if t.merge is not None else ""
        out.append("  {:<8} {:<8} {:>7} {:>7} {:>7} {:>5} {:>7} {:>8} {:>9}  {}".format(
            t.target, state, format_duration(t.wall), format_duration(t.minutes("phase") if t.runs else None),
            format_duration(t.minutes("review")) if t.reviews else "--", t.attempts, t.reviews,
            format_token_count(tokens.total) if tokens.total else "--",
            _usd(tokens.usd) if tokens.usd > 0 else "--", lines))
    return out


def format_stats(s: SequenceStats) -> list[str]:
    """The whole report, as `phasekit stats` prints it."""
    code = [t.merge for t in s.targets if t.merge is not None]
    out = ["", f"  phasekit  {s.project} - statistics", "",
           f"  progress  {len(s.done)} of {len(s.targets)} targets done, {len(s.started)} started, "
           f"{len(s.targets) - len(s.done) - len(s.started)} queued"]
    if s.first is None:
        out += ["", "  Nothing has run yet: no phase, review or arbiter log to read.", ""]
        return out
    out += _time_lines(s)
    out += _token_lines(s)
    if code:
        out.append(f"  code      {len(code)} merge(s): {sum(m.commits for m in code)} commit(s), "
                   f"{sum(m.files for m in code)} file change(s), "
                   f"+{sum(m.insertions for m in code):,} -{sum(m.deletions for m in code):,} lines")
    out += _quality_lines(s)
    out += ["", *_table(s), ""]
    return out


def stats_json(s: SequenceStats) -> dict[str, Any]:
    """The same figures for another tool: minutes, token counts and US dollars."""
    def minutes(value: float | None) -> float | None:
        return None if value is None else round(value, 2)

    def iso(ticks: int | None) -> str | None:
        return None if ticks is None else from_ticks(ticks).isoformat(timespec="seconds")

    return {
        "project": s.project,
        "at": s.now.isoformat(timespec="seconds"),
        "targets": len(s.targets), "done": len(s.done), "started": len(s.started),
        "first": iso(s.first), "last": iso(s.last),
        "minutes": {"elapsed": minutes(s.elapsed), "onTargets": minutes(s.on_targets),
                    "agent": minutes(s.minutes("phase")), "agentActive": minutes(s.active("phase")),
                    "review": minutes(s.minutes("review")), "arbiter": minutes(s.minutes("arbiter"))},
        "tokens": {"all": s.tokens().as_json(), "agent": s.tokens("phase").as_json(),
                   "review": s.tokens("review").as_json(), "arbiter": s.tokens("arbiter").as_json()},
        "code": {"merges": sum(1 for t in s.targets if t.merge is not None),
                 "commits": sum(t.merge.commits for t in s.targets if t.merge is not None),
                 "files": sum(t.merge.files for t in s.targets if t.merge is not None),
                 "insertions": sum(t.merge.insertions for t in s.targets if t.merge is not None),
                 "deletions": sum(t.merge.deletions for t in s.targets if t.merge is not None)},
        "quality": {"reviewed": len(s.reviewed), "firstPass": s.first_pass, "fixRounds": s.fix_rounds,
                    "restarts": s.restarts, "arbiterCalls": s.arbiter_calls, "lessons": s.lessons,
                    "lenient": s.lenient},
        "perTarget": [{
            "target": t.target, "done": t.done, "attempts": t.attempts, "reviews": t.reviews,
            "arbiterCalls": t.arbiter_calls, "first": iso(t.first), "last": iso(t.last),
            "minutes": {"wall": minutes(t.wall), "agent": minutes(t.minutes("phase")),
                        "agentActive": minutes(t.active("phase")), "review": minutes(t.minutes("review")),
                        "arbiter": minutes(t.minutes("arbiter"))},
            "tokens": t.tokens().as_json(),
            "code": None if t.merge is None else {"commits": t.merge.commits, "files": t.merge.files,
                                                  "insertions": t.merge.insertions, "deletions": t.merge.deletions},
        } for t in s.targets],
    }


def save_stats(config: Config, s: SequenceStats) -> tuple[str, str]:
    """stats.json and stats.txt in the log folder: what a finished sequence leaves behind."""
    import json

    os.makedirs(config.log_dir, exist_ok=True)
    json_path = os.path.join(config.log_dir, STATS_JSON)
    text_path = os.path.join(config.log_dir, STATS_TEXT)
    with open(json_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(stats_json(s), f, indent=2, ensure_ascii=False)
        f.write("\n")
    with open(text_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(format_stats(s)) + "\n")
    return json_path, text_path

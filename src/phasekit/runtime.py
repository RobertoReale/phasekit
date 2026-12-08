"""
Grouped runtime state container for phasekit's mutable module singletons.

Each stateful subsystem keeps its module-level binding (`streams.STATE`, `agent.AGENT`,
`limits.LIMITS`, `limits.LOGIN_GONE`, `loopguard.GUARD`, `gates.LAST_GATE_FAILURES`,
`gates.AUTO_JOURNAL`) for backward compatibility, while `RuntimeState` and `RUNTIME` expose
a single object and `reset_runtime_state()` to isolate consecutive in-process runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from phasekit import agent as agent_module
from phasekit import gates as gates_module
from phasekit import limits as limits_module
from phasekit import loopguard as loopguard_module
from phasekit import streams as streams_module


@dataclass
class RuntimeState:
    """Grouped view and reset controller over phasekit's mutable runtime singletons."""

    streams: streams_module.StreamState = field(default_factory=lambda: streams_module.STATE)
    agent: agent_module.AgentState = field(default_factory=lambda: agent_module.AGENT)
    limits: limits_module.LimitState = field(default_factory=lambda: limits_module.LIMITS)
    login_gone: dict[str, datetime] = field(default_factory=lambda: limits_module.LOGIN_GONE)
    last_gate_failures: list[gates_module.GateFailure] = field(
        default_factory=lambda: gates_module.LAST_GATE_FAILURES
    )

    @property
    def auto_journal(self) -> str | None:
        return gates_module.AUTO_JOURNAL

    @auto_journal.setter
    def auto_journal(self, value: str | None) -> None:
        gates_module.AUTO_JOURNAL = value

    @property
    def loop_guard(self) -> loopguard_module.LoopGuard | None:
        return loopguard_module.GUARD

    @loop_guard.setter
    def loop_guard(self, value: loopguard_module.LoopGuard | None) -> None:
        loopguard_module.GUARD = value

    def reset(self) -> None:
        """Reset all grouped singletons and legacy module bindings in-place."""
        self.streams.reset()
        self.agent.reset()
        self.limits.reset()
        self.login_gone.clear()
        self.last_gate_failures.clear()

        if streams_module.STATE is not self.streams:
            streams_module.STATE.reset()
        if agent_module.AGENT is not self.agent:
            agent_module.AGENT.reset()
        if limits_module.LIMITS is not self.limits:
            limits_module.LIMITS.reset()
        if limits_module.LOGIN_GONE is not self.login_gone:
            limits_module.LOGIN_GONE.clear()
        if gates_module.LAST_GATE_FAILURES is not self.last_gate_failures:
            gates_module.LAST_GATE_FAILURES.clear()

        gates_module.reset_gate_state()
        loopguard_module.close_loop_guard()


RUNTIME = RuntimeState()


def reset_runtime_state() -> None:
    """Reset the active runtime state so consecutive in-process runs start isolated."""
    RUNTIME.reset()

"""
One reset for phasekit's mutable module state, so consecutive in-process runs start isolated.

Each stateful subsystem keeps its own module-level binding (`streams.STATE`, `agent.AGENT`,
`limits.LIMITS`, `limits.LOGIN_GONE`, `accounts.REFUSED`, `gates.LAST_GATE_FAILURES`, `gates.AUTO_JOURNAL`,
`loopguard.GUARD`); `reset_runtime_state()` resets them all in place.
"""

from __future__ import annotations

from phasekit import accounts as accounts_module
from phasekit import agent as agent_module
from phasekit import gates as gates_module
from phasekit import limits as limits_module
from phasekit import loopguard as loopguard_module
from phasekit import streams as streams_module


def reset_runtime_state() -> None:
    """Reset every runtime singleton in place (the journal and the loop guard are closed)."""
    streams_module.STATE.reset()
    agent_module.AGENT.reset()
    limits_module.LIMITS.reset()
    limits_module.LOGIN_GONE.clear()
    accounts_module.REFUSED.clear()
    gates_module.reset_gate_state()
    loopguard_module.close_loop_guard()

"""The list of known phasekit.json keys, kept in step with the keys the config readers read."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from phasekit import config as config_module

ROOT = Path(__file__).resolve().parents[2]


def _coverage_tool():
    spec = importlib.util.spec_from_file_location("contract_coverage", ROOT / "tools" / "contract-coverage.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_known_keys_are_exactly_the_keys_read() -> None:
    read = _coverage_tool().python_config_keys((ROOT / "src" / "phasekit" / "config.py").read_text(encoding="utf-8"))
    known = (config_module.CONFIG_KEYS - {"$schema"}) | config_module.USAGE_LIMIT_KEYS
    assert known == read


def test_a_known_key_brings_no_warning() -> None:
    raw = {k: True for k in config_module.BOOLEAN_KEYS}
    raw.update({"plan": "PLAN.md", "usageLimit": {"maxRetries": 2}, "$schema": "x",
                "gates": [{k: 1 for k in config_module.GATE_KEYS}]})
    assert config_module.key_warnings(raw) == []

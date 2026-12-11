"""
Fails when a config key of src/phasekit/config.py appears in no contract test (PLAN.md 2.3).

The keys are extracted via AST from `_read_settings`, `_read_numbers`, `_read_models`, and
`_read_switches` in src/phasekit/config.py. (Until the PowerShell version was archived in
legacy/pwsh, the keys of its Get-PhaseKitConfig were checked too; all of them are Python's.)

A key is covered when a contract test (tests/contract/test_*.py) names it as a quoted string,
"key" or 'key', which is how a test writes it into a phasekit.json or reads it back.

Three keys are derived, not read, and are left out: configPath and configDir (where the file was
found) and reviewModels (the list form of reviewModel). Nobody writes them in a phasekit.json.

    uv run --extra dev python tools/contract-coverage.py

Exit 0 with counts when every key is covered, 1 with the missing keys otherwise.
Standard library only.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_CONFIG = ROOT / "src" / "phasekit" / "config.py"
TESTS = ROOT / "tests" / "contract"

DERIVED = {"configPath", "configDir", "reviewModels"}
_PY_READERS = ("_read_settings", "_read_numbers", "_read_models", "_read_switches")


def python_config_keys(text: str) -> set[str]:
    """Extract config keys read from `raw` and `usage` inside src/phasekit/config.py."""
    tree = ast.parse(text, filename=str(PY_CONFIG))
    keys: set[str] = set()
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name not in _PY_READERS:
            continue
        for sub in ast.walk(node):
            if (
                isinstance(sub, ast.Compare)
                and any(isinstance(op, ast.In) for op in sub.ops)
                and sub.comparators
                and isinstance(sub.comparators[0], ast.Name)
                and sub.comparators[0].id == "raw"
                and isinstance(sub.left, ast.Constant)
                and isinstance(sub.left.value, str)
            ):
                keys.add(sub.left.value)
            elif (
                isinstance(sub, ast.Subscript)
                and isinstance(sub.value, ast.Name)
                and sub.value.id == "raw"
                and isinstance(sub.slice, ast.Constant)
                and isinstance(sub.slice.value, str)
            ):
                keys.add(sub.slice.value)
            elif (
                isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Attribute)
                and isinstance(sub.func.value, ast.Name)
                and sub.func.value.id in ("raw", "usage")
                and sub.func.attr == "get"
                and sub.args
                and isinstance(sub.args[0], ast.Constant)
                and isinstance(sub.args[0].value, str)
            ):
                keys.add(sub.args[0].value)
            elif isinstance(sub, ast.For) and isinstance(sub.iter, ast.Tuple):
                for elt in sub.iter.elts:
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                        keys.add(elt.value)
                    elif (
                        isinstance(elt, ast.Tuple)
                        and elt.elts
                        and isinstance(elt.elts[0], ast.Constant)
                        and isinstance(elt.elts[0].value, str)
                    ):
                        keys.add(elt.elts[0].value)
    if not keys:
        raise SystemExit(f"contract-coverage: no config keys extracted from {PY_CONFIG}")
    return keys - DERIVED


def covered(keys: set[str], tests: list[Path]) -> set[str]:
    text = "\n".join(p.read_text(encoding="utf-8") for p in tests)
    return {k for k in keys if f'"{k}"' in text or f"'{k}'" in text}


def main() -> int:
    keys = python_config_keys(PY_CONFIG.read_text(encoding="utf-8"))
    tests = sorted(TESTS.glob("test_*.py"))
    missing = sorted(keys - covered(keys, tests))
    if missing:
        print(f"contract-coverage: {len(missing)} of {len(keys)} config key(s) appear in no contract test "
              f"(tests/contract/test_*.py):")
        for k in missing:
            print(f"  {k}")
        return 1
    print(f"contract-coverage: all {len(keys)} config keys appear in a contract test.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

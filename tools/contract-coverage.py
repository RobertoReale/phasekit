"""
Fails when a config key of Get-PhaseKitConfig (lib/PhaseKit.ps1) or src/phasekit/config.py
appears in no contract test (PLAN.md 2.3).

PowerShell keys are read from the body of Get-PhaseKitConfig in lib/PhaseKit.ps1: the defaults
of its `[ordered]@{ ... }` table, every `$raw.<key>` it reads, every `$raw.usageLimit.<key>`,
and the names of its `foreach ($k in @('...'))` loops. Python keys are extracted via AST from
`_read_settings`, `_read_numbers`, `_read_models`, and `_read_switches` in src/phasekit/config.py.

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
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "lib" / "PhaseKit.ps1"
PY_CONFIG = ROOT / "src" / "phasekit" / "config.py"
TESTS = ROOT / "tests" / "contract"

DERIVED = {"configPath", "configDir", "reviewModels"}
_PY_READERS = ("_read_settings", "_read_numbers", "_read_models", "_read_switches")


def function_body(text: str, name: str) -> str:
    """The text of `function <name> { ... }`, braces matched (strings and comments are simple here)."""
    m = re.search(r"^function\s+" + re.escape(name) + r"\s*\{", text, re.MULTILINE)
    if not m:
        raise SystemExit(f"contract-coverage: no function {name} in {LIB}")
    depth, i = 0, m.end() - 1
    while i < len(text):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[m.end():i]
        i += 1
    raise SystemExit(f"contract-coverage: unbalanced braces in {name}")


def config_keys(body: str) -> set[str]:
    # Comments name keys too, in prose; read only code.
    code = "\n".join(line.split("#", 1)[0] if not line.lstrip().startswith("#") else ""
                     for line in body.splitlines())
    keys: set[str] = set()
    table = re.search(r"\[ordered\]@\{(.*?)^\s*\}", code, re.DOTALL | re.MULTILINE)
    if not table:
        raise SystemExit("contract-coverage: no [ordered]@{ } defaults table in Get-PhaseKitConfig")
    keys.update(re.findall(r"^\s*([A-Za-z]\w*)\s*=", table.group(1), re.MULTILINE))
    keys.update(re.findall(r"\$raw\.([A-Za-z]\w*)", code))
    keys.update(re.findall(r"\$raw\.usageLimit\.([A-Za-z]\w*)", code))
    for names in re.findall(r"foreach\s*\(\$\w+\s+in\s+@\(([^)]*)\)\)", code):
        keys.update(re.findall(r"'([A-Za-z]\w*)'", names))
    keys.discard("PSObject")
    return keys - DERIVED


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
    ps_keys = config_keys(function_body(LIB.read_text(encoding="utf-8"), "Get-PhaseKitConfig"))
    py_keys = python_config_keys(PY_CONFIG.read_text(encoding="utf-8"))
    all_keys = ps_keys | py_keys
    tests = sorted(TESTS.glob("test_*.py"))
    missing = sorted(all_keys - covered(all_keys, tests))
    if missing:
        print(f"contract-coverage: {len(missing)} of {len(all_keys)} config key(s) "
              f"(PowerShell {len(ps_keys)}, Python {len(py_keys)}) appear in no contract test "
              f"(tests/contract/test_*.py):")
        for k in missing:
            print(f"  {k}")
        return 1
    print(f"contract-coverage: all {len(all_keys)} config keys "
          f"({len(ps_keys)} PowerShell, {len(py_keys)} Python) appear in a contract test.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

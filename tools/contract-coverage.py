"""
Fails when a config key of Get-PhaseKitConfig appears in no contract test (PLAN.md 2.3).

The keys are read from the body of Get-PhaseKitConfig in lib/PhaseKit.ps1: the defaults of its
`[ordered]@{ ... }` table, every `$raw.<key>` it reads, every `$raw.usageLimit.<key>`, and the
names of its `foreach ($k in @('...'))` loops. A key is covered when a contract test
(tests/contract/test_*.py) names it as a quoted string, "key" or 'key', which is how a test
writes it into a phasekit.json or reads it back.

Three keys are derived, not read, and are left out: configPath and configDir (where the file was
found) and reviewModels (the list form of reviewModel). Nobody writes them in a phasekit.json.

    uv run --extra dev python tools/contract-coverage.py

Exit 0 with a count when every key is covered, 1 with the missing keys otherwise.
Standard library only.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "lib" / "PhaseKit.ps1"
TESTS = ROOT / "tests" / "contract"

DERIVED = {"configPath", "configDir", "reviewModels"}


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


def covered(keys: set[str], tests: list[Path]) -> set[str]:
    text = "\n".join(p.read_text(encoding="utf-8") for p in tests)
    return {k for k in keys if f'"{k}"' in text or f"'{k}'" in text}


def main() -> int:
    keys = config_keys(function_body(LIB.read_text(encoding="utf-8"), "Get-PhaseKitConfig"))
    tests = sorted(TESTS.glob("test_*.py"))
    missing = sorted(keys - covered(keys, tests))
    if missing:
        print(f"contract-coverage: {len(missing)} of {len(keys)} config key(s) of Get-PhaseKitConfig "
              f"appear in no contract test (tests/contract/test_*.py):")
        for k in missing:
            print(f"  {k}")
        return 1
    print(f"contract-coverage: all {len(keys)} config keys of Get-PhaseKitConfig appear in a contract test.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

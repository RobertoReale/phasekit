"""
Install a built phasekit wheel in a clean virtual environment and check that it runs (PLAN.md 4.3).

    uv build --out-dir dist
    python tools/wheel-smoke.py dist

The same check runs in CI (the `package` job of .github/workflows/tests.yml) and before every
upload (.github/workflows/publish.yml). It uses the standard library only and never the
checkout: the venv is new, the wheel is installed from its file, and every command runs in a
fresh temporary folder, so what passes here is what `pipx install phasekit` would get.

The checks:
- `phasekit version` exits 0 and names the version in the wheel's file name;
- `phasekit init` in an empty folder writes the four starter files;
- `phasekit lint` on that untouched starter gives the verdict tests/contract/test_smoke.py pins:
  exit 1, the template's placeholder gate, "3 error(s), 1 warning(s)";
- the guides templates/DRAFT.md sends `phasekit draft`'s agent to are inside the package.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

STARTER = ("phasekit.json", "PLAN.md", "PROMPTS.md", "AGENT-RULES.md")
GUIDES = ("templates/DRAFT.md", "docs/method.md", "docs/writing-a-plan.md")


def fail(message: str) -> None:
    print(f"wheel-smoke: FAIL: {message}", file=sys.stderr)
    sys.exit(1)


def run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    env.pop("VIRTUAL_ENV", None)
    done = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(f"$ {' '.join(Path(c).name if i == 0 else c for i, c in enumerate(cmd))}  (exit {done.returncode})")
    for line in (done.stdout + done.stderr).splitlines():
        print(f"  {line}")
    return done


def find_wheel(where: Path) -> Path:
    if where.is_file():
        return where
    wheels = sorted(where.glob("phasekit-*.whl"))
    if len(wheels) != 1:
        fail(f"expected one phasekit wheel in {where}, found {len(wheels)}")
    return wheels[0]


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python tools/wheel-smoke.py <dist folder or wheel file>", file=sys.stderr)
        return 2
    # phasekit's output has an em dash; a cp1252 console must not stop the check on it.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    wheel = find_wheel(Path(argv[0]).resolve())
    version = wheel.name.split("-")[1]
    print(f"wheel-smoke: {wheel.name}")

    with tempfile.TemporaryDirectory(prefix="phasekit-wheel-") as scratch:
        root = Path(scratch)
        env_dir = root / "venv"
        venv.EnvBuilder(with_pip=True, clear=True).create(env_dir)
        scripts = env_dir / ("Scripts" if os.name == "nt" else "bin")
        python = scripts / ("python.exe" if os.name == "nt" else "python")
        phasekit = scripts / ("phasekit.exe" if os.name == "nt" else "phasekit")

        install = run([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", str(wheel)], root)
        if install.returncode != 0:
            fail("pip could not install the wheel")
        if not phasekit.is_file():
            fail(f"the wheel installed no `phasekit` command in {scripts}")

        shown = run([str(phasekit), "version"], root)
        if shown.returncode != 0 or not shown.stdout.startswith(f"phasekit {version} "):
            fail(f"`phasekit version` should exit 0 and start with 'phasekit {version} '")

        project = root / "project"
        project.mkdir()
        init = run([str(phasekit), "init"], project)
        if init.returncode != 0:
            fail("`phasekit init` should exit 0")
        missing = [name for name in STARTER if not (project / name).is_file()]
        if missing:
            fail(f"`phasekit init` did not write {', '.join(missing)}")

        lint = run([str(phasekit), "lint"], project)
        said = lint.stdout + lint.stderr
        if lint.returncode != 1 or "gate 'tests' is still the template's placeholder" not in said \
                or "3 error(s), 1 warning(s)" not in said:
            fail("`phasekit lint` on a fresh init should exit 1 and report the template's placeholder gate")

        where = run([str(python), "-c", "from phasekit import scaffold; print(scaffold.install_root())"], root)
        if where.returncode != 0:
            fail("could not locate the installed package")
        installed = Path(where.stdout.strip())
        if env_dir.resolve() not in installed.resolve().parents:
            fail(f"phasekit was imported from {installed}, not from the clean venv")
        absent = [guide for guide in GUIDES if not (installed / guide).is_file()]
        if absent:
            fail(f"the package lacks {', '.join(absent)}")

    print(f"wheel-smoke: phasekit {version} installs and runs")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

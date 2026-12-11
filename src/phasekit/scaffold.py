"""
`phasekit init` and `phasekit draft` (Invoke-Init and Invoke-Draft in legacy/pwsh/bin/phasekit.ps1), and the
templates they ship.

`templates/` is package data: in a checkout it sits beside src/, in an installed wheel it is
the package's own `templates` folder (pyproject.toml force-includes it). `install_root` is the
folder that has a `templates` folder either way, which is what `{{PHASEKIT}}` names.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

STARTER_FILES = ("phasekit.json", "PLAN.md", "PROMPTS.md", "AGENT-RULES.md")
GITIGNORE_ENTRY = ".phasekit/"


class ScaffoldError(Exception):
    """A pwsh `throw`: the message goes to stderr and the command exits 1."""


def install_root() -> Path:
    """The folder whose `templates/` holds the starter files: the checkout, else the package."""
    package = Path(__file__).resolve().parent
    checkout = package.parent.parent
    return checkout if (checkout / "templates").is_dir() else package


def _text_encoding(raw: bytes) -> str:
    """The encoding a byte-order mark names (UTF-16 and UTF-32, as Get-Content detects them), else UTF-8."""
    for bom, name in ((b"\xff\xfe\x00\x00", "utf-32-le"), (b"\x00\x00\xfe\xff", "utf-32-be"),
                      (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if raw.startswith(bom):
            return name
    return "utf-8"


def run_init(dest: Path, *, force: bool, root: Path | None = None) -> str:
    """Invoke-Init: copy the four starter files into `dest` and ignore .phasekit/. Returns the report."""
    templates = (root or install_root()) / "templates"
    out: list[str] = []
    for name in STARTER_FILES:
        target = dest / name
        if target.exists() and not force:
            out.append(f"  skip    {name} (already exists; -Force to overwrite)")
            continue
        shutil.copyfile(templates / name, target)
        out.append(f"  write   {name}")

    gitignore = dest / ".gitignore"
    has = False
    encoding = "utf-8"
    if gitignore.exists():
        raw = gitignore.read_bytes()
        encoding = _text_encoding(raw)
        # Get-Content reads what it can: bytes that are not valid text are replaced, never fatal.
        lines = re.split(r"\r\n|\n|\r", raw.decode(encoding, errors="replace").lstrip("﻿"))
        has = GITIGNORE_ENTRY.lower() in (line.lower() for line in lines)
    if not has:
        # Add-Content: the text, then the platform's newline, in the file's own encoding.
        text = f"\n# phasekit run logs and session pins\n{GITIGNORE_ENTRY}" + os.linesep
        with gitignore.open("ab") as handle:
            handle.write(text.encode(encoding))
        out.append(f"  append  .gitignore  ({GITIGNORE_ENTRY})")

    out += [
        "",
        "Next:",
        "  1. Edit phasekit.json — codeDir, and the gates that must be green before every commit.",
        "  2. Write PLAN.md. This is the work; everything else is scaffolding.",
        "  3. Paste AGENT-RULES.md into your CLAUDE.md (or keep it as a file the plan points at).",
        "  4. phasekit gates   — confirm the gates run and say something true.",
        "  5. phasekit run 0",
    ]
    return "\n".join(out) + "\n"


def draft_prompt(project: str, text: str | None, root: Path | None = None) -> str:
    """The prompt of `draft`: DRAFT.md with its placeholders filled."""
    base = root or install_root()
    prompt = (base / "templates" / "DRAFT.md").read_bytes().decode("utf-8-sig")
    seed = f"\nWhat the person wants, in their own words, to start from:\n{text.strip()}\n" if text else ""
    return (prompt.replace("{{PROJECT}}", project).replace("{{PHASEKIT_CMD}}", "phasekit")
            .replace("{{PHASEKIT}}", str(base))
            .replace("{{TODAY}}", datetime.now().strftime("%Y-%m-%d")).replace("{{SEED}}", seed))


def run_draft(text: str | None, dry_run: bool) -> tuple[str, int]:
    """
    Invoke-Draft: the prompt for -DryRun, else an interactive Claude session started with it.
    Returns what to print and the exit code; raises ScaffoldError when claude is missing.
    """
    from phasekit import limits

    prompt = draft_prompt(os.getcwd(), text)
    if dry_run:
        return "\n--- prompt ---\n" + prompt + "\n", 0
    exe = shutil.which("claude")
    if not exe:
        raise ScaffoldError("claude is not on PATH. Install Claude Code first: https://claude.com/claude-code")
    print("\n  Starting an interactive session that will interview you and write the plan.\n"
          "  Answer in any language; the files are written in English. /exit when you are done.\n", flush=True)
    # Interactive on purpose: a plan is a conversation, and the person's answers are the
    # part no model can supply.
    if len(prompt) > limits.MAX_COMMAND_LINE_PROMPT:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".md",
                                         prefix="phasekit-draft-", delete=False) as tf:
            tf.write(prompt)
            tmp_path = tf.name
        try:
            return "", subprocess.call([exe, f"Read {tmp_path} and follow every instruction in it verbatim."])
        finally:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)
    return "", subprocess.call([exe, prompt])

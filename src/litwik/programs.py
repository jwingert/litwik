"""Where the outside programs litwik calls are found: Poppler (pdftotext, pdfinfo, pdfimages, pdftoppm), antiword.
Standard library only, and nothing happens at import, so any module and `litwik doctor` can use it before a wiki
is chosen.

A program is looked for on PATH first. On Windows, where PATH often lacks them, two install folders follow: the one
WinGet unpacks Poppler into (newest version first), and Git for Windows' own bin folder. On Linux and macOS the
distribution's packages put them on PATH (poppler-utils, antiword).
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

POPPLER_GLOB = "Microsoft/WinGet/Packages/oschwartz10612.Poppler_*/poppler-*/Library/bin"  # `winget install oschwartz10612.Poppler`
GIT_BIN = Path(r"C:\Program Files\Git\mingw64\bin")  # Git for Windows: its pdftotext is Xpdf's, not Poppler's
# Newer Git for Windows keeps the same programs under ucrt64 (seen on GitHub's Windows runner, 2026-11-26).
GIT_BINS = (GIT_BIN, Path(r"C:\Program Files\Git\ucrt64\bin"))


def poppler_dirs() -> list[Path]:
    """WinGet's Poppler folders on this computer, newest version first (none off Windows)."""
    local = os.environ.get("LOCALAPPDATA", "")
    if os.name != "nt" or not local:
        return []
    return sorted(Path(local).glob(POPPLER_GLOB), reverse=True)


def pandoc() -> str | None:
    """Pandoc (citations and reference lists in an export): on PATH, else where its Windows installer or zip puts it."""
    found = shutil.which("pandoc")
    if found or os.name != "nt":
        return found
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    for exe in (local / "Programs" / "pandoc" / "pandoc.exe", local / "Pandoc" / "pandoc.exe", Path(r"C:\Program Files\Pandoc\pandoc.exe")):
        if exe.is_file():
            return str(exe)
    return None


def tool(name: str) -> str | None:
    """The program `name` (pdftotext, pdfimages, antiword ...): on PATH, else in its known install folder on Windows."""
    found = shutil.which(name)
    if found:
        return found
    if os.name != "nt":
        return None
    for folder in [*poppler_dirs(), *GIT_BINS]:
        exe = folder / f"{name}.exe"
        if exe.exists():
            return str(exe)
    return None


# ---------------------------------------------------------------------------------------------- versions
_VERSIONS: dict[tuple[str, float], str] = {}


def version_of(program: str | None) -> str:
    """The version a program gives for itself, as "2.1.207"; "" when it cannot be asked. Asked once for a file as it
    stands (its path and its date), since the answer takes a moment."""
    import re
    import subprocess

    if not program:
        return ""
    try:
        key = (str(program), Path(program).stat().st_mtime)
    except OSError:
        return ""
    if key not in _VERSIONS:
        try:
            done = subprocess.run([str(program), "--version"], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            found = re.search(r"\d+(?:\.\d+)+", done.stdout or "")
        except (OSError, subprocess.SubprocessError):
            found = None
        _VERSIONS[key] = found.group(0) if found else ""
    return _VERSIONS[key]


def sdk_claude_version() -> str:
    """The version of the agent program the Claude Agent SDK brings with it: the one litwik is built and tested with."""
    try:
        from claude_agent_sdk._cli_version import __cli_version__

        return str(__cli_version__)
    except Exception:  # noqa: BLE001 - an SDK without the record: nothing to compare with
        return ""


def older(version: str, than: str) -> bool:
    """Whether a version is older than another, by its numbers; False when either is not known."""
    def numbers(text: str) -> tuple[int, ...]:
        return tuple(int(part) for part in text.split(".") if part.isdigit())

    return bool(version and than) and numbers(version) < numbers(than)


def claude_behind(installed: str | None) -> str:
    """What to tell the user when the Claude Code they installed is older than the one litwik is built for; '' when it
    is not, or when either version is not known. An older program is refused newer models by Anthropic's service."""
    have, built = version_of(installed), sdk_claude_version()
    if not older(have, built):
        return ""
    return (f"It is version {have}, older than the {built} litwik is built for, so newer models may be refused. "
            "Update it with `claude update`.")

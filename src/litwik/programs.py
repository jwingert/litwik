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

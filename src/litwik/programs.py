"""Where the outside programs litwik calls are found: Poppler (pdftotext, pdfinfo, pdfimages, pdftoppm), antiword,
and Xpdf 4's pdftotext. Standard library only, and nothing happens at import, so any module and `litwik doctor` can use
it before a wiki is chosen.

A program is looked for on PATH first. On Windows, where PATH often lacks them, two install folders follow: the one
WinGet unpacks Poppler into (newest version first), and Git for Windows' own bin folder. On Linux and macOS the
distribution's packages put them on PATH (poppler-utils, antiword).

Xpdf 4 (xpdf()) is the exception: `litwik get-xpdf` puts it in litwik's own folder (xpdf_home()), which is never on
PATH, because its programs have Poppler's names and would hide them.

Pandoc (pandoc()) is looked for on PATH and in its Windows install folders first, then in litwik's own Pandoc folder
(pandoc_home()), which `litwik get-pandoc` fills (and an export, by itself, when no Pandoc is found).

Tesseract (tesseract(), which reads scanned PDFs) is looked for on PATH first, then in litwik's own Tesseract folder
(tesseract_home()), which `litwik get-tesseract` fills.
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


def pandoc_windows_paths() -> list[Path]:
    """Where Pandoc's Windows installer or zip puts it, in the order pandoc() looks."""
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    return [local / "Programs" / "pandoc" / "pandoc.exe", local / "Pandoc" / "pandoc.exe", Path(r"C:\Program Files\Pandoc\pandoc.exe")]


def pandoc_home() -> Path:
    """The folder `litwik get-pandoc` installs Pandoc into: <litwik home>/programs/pandoc (LITWIK_HOME, else ~/.litwik,
    as xpdf_home()), the program in bin/ and SOURCE.txt beside it."""
    return Path(os.environ.get("LITWIK_HOME") or Path.home() / ".litwik") / "programs" / "pandoc"


def pandoc_installed() -> Path:
    """Where `litwik get-pandoc` puts Pandoc (whether or not it is there)."""
    return pandoc_home() / "bin" / ("pandoc.exe" if os.name == "nt" else "pandoc")


def pandoc() -> str | None:
    """Pandoc (citations and reference lists in an export): on PATH, else where its Windows installer or zip puts it
    (pandoc_windows_paths()), else litwik's own Pandoc folder (pandoc_installed(), filled by `litwik get-pandoc`)."""
    found = shutil.which("pandoc")
    if found:
        return found
    if os.name == "nt":
        for exe in pandoc_windows_paths():
            if exe.is_file():
                return str(exe)
    own = pandoc_installed()
    return str(own) if own.is_file() else None


def tesseract_home() -> Path:
    """The folder `litwik get-tesseract` installs Tesseract into: <litwik home>/programs/tesseract (LITWIK_HOME, else
    ~/.litwik, as xpdf_home()), a conda environment holding Tesseract 5.5.5."""
    return Path(os.environ.get("LITWIK_HOME") or Path.home() / ".litwik") / "programs" / "tesseract"


def tesseract() -> str | None:
    """Tesseract (scanned PDFs): on PATH, else litwik's own (tesseract_home()/bin/tesseract; Windows
    Library/bin/tesseract.exe), filled by `litwik get-tesseract`; None when neither is there."""
    found = shutil.which("tesseract")
    if found:
        return found
    own = tesseract_home() / ("Library/bin/tesseract.exe" if os.name == "nt" else "bin/tesseract")
    return str(own) if own.is_file() else None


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


# ---------------------------------------------------------------------------------------------- Xpdf
# Supplements are read with Xpdf 4's pdftotext; Poppler's program has the same name and lays text out otherwise
# (parse.pdftotext says why that matters). Git for Windows brings Xpdf's; on Linux and macOS PATH's pdftotext is
# Poppler's, and must stay so: pdftext.poppler() and tool() take the first on PATH (Poppler's -bbox-layout for papers,
# its pdfimages and pdfinfo), so an Xpdf installed system-wide (/usr/local/bin) would hide them. `litwik get-xpdf`
# installs Xpdf 4.06 into xpdf_home() instead, a folder only xpdf() looks in.
# xpdf()'s answer once it found one: asking a program its version takes a moment. Only a found Xpdf is kept: a probe that
# failed once (a slow start under load, a scanner holding the file) must not turn Xpdf off for the rest of a long run.
_XPDF: dict[str, tuple[str, str] | None] = {}
_SAID: set[str] = set()  # the LITWIK_XPDF notes xpdf() printed this process, each once


def xpdf_version(exe: Path | str) -> str | None:
    """Xpdf's version ("4.06") when `exe` is Xpdf's pdftotext, "" when it is another program, None when it could not
    be asked (no such program, or no answer in time). Both banners name Glyph & Cog; Poppler's also names Poppler,
    Xpdf's names xpdfreader.com."""
    import re
    import subprocess

    try:
        said = subprocess.run([str(exe), "-v"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                              stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    banner = (said.stderr + said.stdout).lower()
    version = re.search(r"pdftotext version (\d+\.\d+(?:\.\d+)?)", banner)
    return version.group(1) if version and "poppler" not in banner and ("xpdfreader" in banner or "glyph & cog" in banner) else ""


def xpdf_home() -> Path:
    """The folder `litwik get-xpdf` installs Xpdf 4 into: <litwik home>/programs/xpdf (LITWIK_HOME, else ~/.litwik, as
    config.home()), its programs in bin/ and Xpdf's license files beside them."""
    return Path(os.environ.get("LITWIK_HOME") or Path.home() / ".litwik") / "programs" / "xpdf"


def xpdf_installed() -> Path:
    """Where `litwik get-xpdf` puts Xpdf's pdftotext (whether or not it is there)."""
    return xpdf_home() / "bin" / ("pdftotext.exe" if os.name == "nt" else "pdftotext")


def xpdf() -> tuple[str, str] | None:
    """(program, version) of the Xpdf 4 pdftotext that supplements are read with, or None. Looked for in this order:
    LITWIK_XPDF (the program, or the folder holding it), litwik's own folder (xpdf_installed(), filled by `litwik
    get-xpdf`), Git for Windows' copy, then a pdftotext on PATH that is Xpdf's. Only Xpdf 4 counts: it made every
    supplement passage there is. The program LITWIK_XPDF names, litwik's own copy, or Git for Windows' copy, is taken
    when it is there but does not answer `-v` (as before 2026-12-01, when Git's copy was used whenever it existed): a
    failed probe is no sign of Poppler."""
    if _XPDF.get("found"):
        return _XPDF["found"]
    import sys

    named = os.environ.get("LITWIK_XPDF", "").strip().strip('"')
    places = []
    if named:
        given = Path(named).expanduser()
        places.append(given / ("pdftotext.exe" if os.name == "nt" else "pdftotext") if given.is_dir() else given)
    places.append(xpdf_installed())
    trusted = len(places) + len(GIT_BINS)  # the places taken when they exist, even if their probe fails
    places += [folder / "pdftotext.exe" for folder in GIT_BINS]
    on_path = shutil.which("pdftotext")
    if on_path:
        places.append(Path(on_path))
    found = None
    for n, exe in enumerate(places):
        version = xpdf_version(exe) if exe.is_file() else ""
        if version and version.startswith("4."):
            found = (str(exe), version)
            break
        if version is None and n < trusted:
            found = (str(exe), "4 (it did not say its version)")
            break
        if named and n == 0 and named not in _SAID:
            _SAID.add(named)
            said = "not the pdftotext of Xpdf 4" if exe.is_file() else "no such program"
            print(f"  LITWIK_XPDF={named}: {said}; looking elsewhere", file=sys.stderr, flush=True)
    if found:
        _XPDF["found"] = found
    return found

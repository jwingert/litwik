"""Install Pandoc 3.14 into litwik's own folder, where programs.pandoc() finds it after PATH.

Usage:
  litwik get-pandoc            download Pandoc 3.14 for this computer and install it (once)
  litwik get-pandoc --force    install it again

litwik also does this by itself the first time an export finds no Pandoc (ensure(): an export, `litwik doctor`), and
says so in one line. LITWIK_NO_DOWNLOADS=1, or HF_HUB_OFFLINE=1 as for the models, turns that off (get_xpdf.downloads_off);
the command above still works. Without Pandoc an export keeps plain author-year citations.

Pandoc sets citations and the reference list of an export in the document's citation style (documents._citations).
A Pandoc on PATH, or in its Windows install folders, is used first; this installs into <litwik home>/programs/pandoc
(programs.pandoc_home()), which only programs.pandoc() looks in.

Pandoc is GPL-2.0-or-later, from github.com/jgm/pandoc releases. The archives are pinned by SHA-256 from GitHub's
release digests: Pandoc signs no releases. The Linux x86-64 archive was hashed locally 2026-12-07 and matched.

What it does:
  - downloads this computer's archive (MIRRORS: the places tried, in order; each copy is checked the same way), with
    TLS verified against this computer's certificate authorities (get_xpdf.download);
  - checks it against the SHA-256 written below. A file that differs is deleted and nothing is installed;
  - reads only the one member that is the program, refusing it when it is missing or is not a regular file (a link is
    never followed), into a temporary folder beside the home folder; asks it its version, and only then moves the
    folder into place by a rename. Nothing is left behind when a step fails.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from datetime import date
from pathlib import Path

from . import get_xpdf, programs

VERSION = "3.14"
# Where the archives are downloaded from, tried in order; each copy must match ARCHIVES' SHA-256, wherever it comes from.
MIRRORS: tuple[str, ...] = ("https://github.com/jgm/pandoc/releases/download/3.14/",)
# archive -> (SHA-256, size in bytes), from GitHub's release digests (2026-12-07).
ARCHIVES = {
    "pandoc-3.14-linux-amd64.tar.gz": ("c5f4720cdefb3f7bdc5d07202ef579feef0d1370773c873804dd8fdaa8c4f1b8", 36635549),
    "pandoc-3.14-linux-arm64.tar.gz": ("c692f3d78a415741bbbac4cdbbbe26fa7edca1f43d2301b982fbf4009cc8cf7f", 39208196),
    "pandoc-3.14-windows-x86_64.zip": ("0144b96e8c7b023fd382ec5ef5bdc475e873f1019d6fa72502492df2c9a94a3b", 43614099),
    "pandoc-3.14-x86_64-macOS.zip": ("891708579061e7b1c1a6ce0df30ebb3cb2b6d0ca045ed3c8554ab830c1e0c270", 27490795),
    "pandoc-3.14-arm64-macOS.zip": ("58d6593884fec9d4424b641b92503c316d9c36decb2891ff8d73ae74dd3b6304", 43712865),
}
LICENSE = "GPL-2.0-or-later"


class Refused(Exception):
    """A download or archive that is not installed, and why."""


def target(system: str | None = None, machine: str | None = None) -> tuple[str, str]:
    """(archive, the member that is the program) for this computer. Refused when there is no archive for it."""
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    arch = "x64" if machine in ("x86_64", "amd64") else "arm64" if machine in ("aarch64", "arm64") else ""
    found = {
        ("Linux", "x64"): ("pandoc-3.14-linux-amd64.tar.gz", "pandoc-3.14/bin/pandoc"),
        ("Linux", "arm64"): ("pandoc-3.14-linux-arm64.tar.gz", "pandoc-3.14/bin/pandoc"),
        ("Windows", "x64"): ("pandoc-3.14-windows-x86_64.zip", "pandoc-3.14/pandoc.exe"),
        ("Darwin", "x64"): ("pandoc-3.14-x86_64-macOS.zip", "pandoc-3.14-x86_64/bin/pandoc"),
        ("Darwin", "arm64"): ("pandoc-3.14-arm64-macOS.zip", "pandoc-3.14-arm64/bin/pandoc"),
    }.get((system, arch))
    if found is None:
        raise Refused(f"no Pandoc {VERSION} archive for {system} {machine}; install Pandoc yourself: pandoc.org/installing.html")
    return found


def extract(archive: Path, member: str, dest: Path) -> None:
    """The one `member` of `archive` (a .zip, else a .tar.gz) written to `dest`. Refused when it is missing or is not a
    regular file; no other member is written, and a link is never followed."""
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            try:
                info = z.getinfo(member)
            except KeyError:
                raise Refused(f"{archive.name} has no {member}") from None
            if info.is_dir() or (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise Refused(f"{archive.name}: {member} is not a regular file")
            data = z.read(info)
    else:
        with tarfile.open(archive, "r:gz") as t:
            try:
                info = t.getmember(member)
            except KeyError:
                raise Refused(f"{archive.name} has no {member}") from None
            if not info.isreg():
                raise Refused(f"{archive.name}: {member} is not a regular file")
            data = t.extractfile(info).read()
    dest.write_bytes(data)
    if os.name != "nt":
        dest.chmod(0o755)


def version(exe: Path | str) -> str | None:
    """The first line `exe --version` prints ("pandoc 3.14"), None when it cannot be asked."""
    try:
        said = subprocess.run([str(exe), "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=30, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    lines = (said.stdout or "").splitlines()
    return lines[0].strip() if lines else ""


def installed() -> bool:
    """Whether litwik's own folder holds Pandoc 3.14."""
    exe = programs.pandoc_installed()
    return exe.is_file() and version(exe) == f"pandoc {VERSION}"


def fetch_pinned(archive: str, dest: Path, fetch=None) -> str:
    """`archive` into `dest` from the first of MIRRORS that serves the file pinned in ARCHIVES; the URL it came from.
    Refused, with every place's reason, when none does; a copy that does not match is deleted."""
    expected, size = ARCHIVES[archive]
    fetch = fetch or get_xpdf.download
    why = []
    for base in MIRRORS:
        url = base + archive
        print(f"  downloading {url} ({size / 1e6:.1f} MB)", file=sys.stderr, flush=True)
        try:
            fetch(url, dest, size)
        except Exception as exc:  # noqa: BLE001 - any failure of one place (network, TLS, HTTP, size): try the next
            why.append(f"could not download {url}: {exc}")
            dest.unlink(missing_ok=True)
            continue
        found = get_xpdf.sha256(dest)
        if found == expected:
            return url
        dest.unlink()
        why.append(f"{url} is not the file pinned for Pandoc {VERSION}: its SHA-256 is {found}, not {expected} (deleted)")
    raise Refused("; ".join(why) + ". Nothing was installed.")


def install(force: bool = False, fetch=None, system: str | None = None, machine: str | None = None) -> str:
    """Install Pandoc into programs.pandoc_home(); what was done, as a line. Refused (and nothing changed) when a step
    fails. `fetch(url, dest, size)` downloads (tests pass their own)."""
    home = programs.pandoc_home()
    if installed() and not force:
        return f"Pandoc {VERSION} is installed already: {programs.pandoc_installed()} (--force installs it again)"
    archive, member = target(system, machine)
    expected = ARCHIVES[archive][0]
    home.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".pandoc-", dir=home.parent))  # beside the folder: the last move is a rename
    try:
        got, url = work / archive, fetch_pinned(archive, work / archive, fetch)
        staged = work / "pandoc"
        (staged / "bin").mkdir(parents=True)
        exe = staged / "bin" / programs.pandoc_installed().name
        extract(got, member, exe)
        said = version(exe)
        if said != f"pandoc {VERSION}":
            raise Refused(f"the unpacked program did not say it is Pandoc {VERSION} (it said {said!r}); nothing was installed")
        (staged / "SOURCE.txt").write_text(f"{url}\nsha256 {expected}\ninstalled {date.today().isoformat()} "
                                           f"by `litwik get-pandoc`\nlicense {LICENSE}\n", encoding="utf-8")
        old = work / "old"
        if home.exists():
            home.rename(old)
        try:
            staged.rename(home)
        except OSError:
            if old.exists():
                old.rename(home)
            raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return f"Pandoc {VERSION} downloaded from {url} (SHA-256 checked) and installed: {programs.pandoc_installed()}"


_LOCK = threading.Lock()
_TRIED: list[bool] = []  # ensure() downloads at most once a process: a failure is said once, not for every export


def ensure() -> str | None:
    """programs.pandoc(), after installing Pandoc when there is none and litwik may download (get_xpdf.downloads_off()).
    One line says what was downloaded, or why it was not; None when there is still no Pandoc (the export then keeps
    plain citations). A failed install never stops the caller."""
    with _LOCK:
        found = programs.pandoc()
        if found or get_xpdf.downloads_off() or _TRIED:
            return found
        _TRIED.append(True)
        print(f"  Pandoc not found; downloading Pandoc {VERSION} for citation styles (litwik get-pandoc)", file=sys.stderr, flush=True)
        try:
            said = install()
        except Exception as exc:  # noqa: BLE001 - Refused, or a folder that cannot be written: the export goes on without
            print(f"  Pandoc {VERSION} was not downloaded: {exc}", file=sys.stderr, flush=True)
        else:
            print(f"  {said}", file=sys.stderr, flush=True)
        return programs.pandoc()


def main() -> int:
    parser = argparse.ArgumentParser(description=f"Install Pandoc {VERSION}, which sets citation styles in an export, into "
                                                 f"{programs.pandoc_home()} (checked against a pinned SHA-256).")
    parser.add_argument("--force", action="store_true", help="install it again even when it is there")
    args = parser.parse_args()
    try:
        print(install(force=args.force))
    except Exception as exc:  # noqa: BLE001 - Refused, or a folder that cannot be written
        print(f"get-pandoc: {exc}", file=sys.stderr)
        return 1
    found = programs.pandoc()
    if found and found != str(programs.pandoc_installed()):
        print(f"  note: a Pandoc on PATH comes first, so exports use {found}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

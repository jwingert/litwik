"""Install Xpdf 4.06's pdftotext into litwik's own folder, where litwik finds it without LITWIK_XPDF.

Usage:
  litwik get-xpdf            download Xpdf 4.06's command-line tools for this computer and install them (once)
  litwik get-xpdf --force    install them again

litwik also does this by itself the first time it needs Xpdf and finds none (ensure(): `litwik doctor`, and a build
that reads a PDF supplement), as it downloads the search models, and says so in one line. LITWIK_NO_DOWNLOADS=1, or
HF_HUB_OFFLINE=1 as for the models, turns that off; the command above still works.

PDF supplements are read with Xpdf 4's pdftotext: it made every supplement passage indexed so far, and Poppler's
program of the same name lays the text out otherwise (parse.supplement_reader says why that matters). Git for Windows
brings Xpdf's; Linux and macOS have Poppler's on PATH, and must keep it first there: papers, pdfimages and pdfinfo
are Poppler's (pdftext.poppler, programs.tool). An Xpdf installed system-wide (sudo, /usr/local/bin) would hide them.
So this installs Xpdf into <litwik home>/programs/xpdf (programs.xpdf_home()), which only programs.xpdf() looks in.

What it does:
  - downloads xpdf-tools-<platform>-4.06 from dl.xpdfreader.com, Xpdf's own server (MIRRORS: the places tried, in
    order; a mirror needs no other change, since the file is checked the same way), with TLS verified against this
    computer's certificate authorities;
  - checks the archive against the SHA-256 written below, taken from copies whose GPG signature (Xpdf's key
    A56006CA75CF8B13FA2F120DF4825F5397271342) was checked when they were pinned. A file that differs is deleted;
  - refuses an archive with a member named by an absolute path, a drive, or "..", or a member that is a link;
  - unpacks this computer's programs and Xpdf's license files (GPL: COPYING, COPYING3) into a temporary folder, asks
    its pdftotext its version, and only then moves the folder into place. Nothing is left behind when a step fails.

The repository carries this recipe, not the programs: they are GPL, built per platform, and 13 to 16 MB each.
Xpdf has no build for Linux or Windows on ARM; there this says so and installs nothing.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import ssl
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

from . import programs

VERSION = "4.06"
# Where the archives are downloaded from, tried in order; each copy must match ARCHIVES' SHA-256, wherever it comes from.
MIRRORS: tuple[str, ...] = ("https://dl.xpdfreader.com/",)
# archive -> (SHA-256, size in bytes). Pinned 2026-12-02 from copies whose .sig verified with Xpdf's key (above).
ARCHIVES = {
    "xpdf-tools-linux-4.06.tar.gz": ("940c137cbd1856e45813da1a25c12e8dd3dc8997b8ea735feb858684603031e3", 16124814),
    "xpdf-tools-win-4.06.zip": ("2b6ca45da794e7854a6468fd6c8063fde62701f001ce03fa4f603eab7e15a0b6", 12826385),
    "xpdf-tools-mac-4.06.tar.gz": ("c0a2992348c0407356cec39f2f4b2e73705fb77edc852a4e9196e222712451a8", 15452690),
}
LICENSE_FILES = ("COPYING", "COPYING3", "README", "ANNOUNCE", "CHANGES")  # kept beside the programs
TIMEOUT_S = 60


class Refused(Exception):
    """A download or archive that is not installed, and why."""


def target(system: str | None = None, machine: str | None = None) -> tuple[str, str]:
    """(archive, its folder of programs) for this computer. Refused when Xpdf has no build for it."""
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    x64, x86 = machine in ("x86_64", "amd64", "x64"), re.fullmatch(r"i[3-6]86|x86", machine) is not None
    arm = machine in ("arm64", "aarch64")
    if system == "Linux" and (x64 or x86):
        return f"xpdf-tools-linux-{VERSION}.tar.gz", "bin64" if x64 else "bin32"
    if system == "Windows" and (x64 or x86):
        return f"xpdf-tools-win-{VERSION}.zip", "bin64" if x64 else "bin32"
    if system == "Darwin" and (x64 or arm):
        return f"xpdf-tools-mac-{VERSION}.tar.gz", "bin64" if x64 else "binARM"
    raise Refused(f"Xpdf {VERSION} has no command-line tools built for {system} on {machine} (xpdfreader.com builds them "
                  "for Linux and Windows on x86 and for macOS). Nothing was installed. New papers' PDF supplements are "
                  "read with Poppler's pdftotext here; to read them as the other builders do, build Xpdf 4 from source "
                  "(xpdfreader.com) and set LITWIK_XPDF to its pdftotext.")


def download(url: str, dest: Path, size: int) -> None:
    """The file at `url` into `dest`, over TLS verified against this computer's authorities; no more than `size` bytes
    plus a margin are taken."""
    request = urllib.request.Request(url, headers={"User-Agent": "litwik-get-xpdf"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S, context=ssl.create_default_context()) as answer, dest.open("wb") as out:
        got = 0
        while chunk := answer.read(1 << 20):
            got += len(chunk)
            if got > size + (1 << 20):
                raise Refused(f"{url} is larger than the {size:,} bytes pinned for it")
            out.write(chunk)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def unsafe(name: str) -> bool:
    """Whether an archive member's name would land outside the folder it is unpacked into."""
    name = name.replace("\\", "/")
    return name.startswith("/") or re.match(r"[A-Za-z]:", name) is not None or ".." in name.split("/")


def members(archive: Path) -> dict[str, bytes | None]:
    """name -> contents of every file in the archive (None for a folder). Refused when any member is unsafe or a link."""
    out: dict[str, bytes | None] = {}
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                if unsafe(info.filename):
                    raise Refused(f"{archive.name} has a member outside its folder: {info.filename!r}")
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise Refused(f"{archive.name} has a link: {info.filename!r}")
                out[info.filename.rstrip("/")] = None if info.is_dir() else z.read(info)
        return out
    with tarfile.open(archive, "r:gz") as t:
        for info in t.getmembers():
            if unsafe(info.name):
                raise Refused(f"{archive.name} has a member outside its folder: {info.name!r}")
            if not (info.isfile() or info.isdir()):
                raise Refused(f"{archive.name} has a member that is not a file or a folder: {info.name!r}")
            out[info.name.rstrip("/")] = t.extractfile(info).read() if info.isfile() else None
    return out


def unpack(archive: Path, folder: str, into: Path) -> None:
    """This computer's programs (<top>/<folder>/*) into `into`/bin, and the license files into `into`."""
    files = members(archive)
    top = archive.name.removesuffix(".tar.gz").removesuffix(".zip")
    (into / "bin").mkdir(parents=True)
    taken = 0
    for name, data in files.items():
        if data is None:
            continue
        parts = name.split("/")
        if parts[:2] == [top, folder] and len(parts) == 3:
            exe = into / "bin" / parts[2]
            exe.write_bytes(data)
            if os.name != "nt":
                exe.chmod(0o755)
            taken += 1
        elif len(parts) == 2 and parts[0] == top and parts[1] in LICENSE_FILES:
            (into / parts[1]).write_bytes(data)
    if not taken:
        raise Refused(f"{archive.name} has no programs in {top}/{folder}")


def installed() -> str:
    """The version of the pdftotext in litwik's folder, '' when there is none or it does not answer."""
    exe = programs.xpdf_installed()
    return (programs.xpdf_version(exe) or "") if exe.is_file() else ""


def install(force: bool = False, fetch=None, system: str | None = None, machine: str | None = None) -> str:
    """Install Xpdf into programs.xpdf_home(); what was done, as a line. Refused (and nothing changed) when a step
    fails. `fetch(url, dest, size)` downloads (tests pass their own)."""
    home = programs.xpdf_home()
    have = installed()
    if have == VERSION and not force:
        return f"Xpdf {VERSION} is installed already: {programs.xpdf_installed()} (--force installs it again)"
    archive, folder = target(system, machine)
    expected = ARCHIVES[archive][0]
    home.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".xpdf-", dir=home.parent))  # beside the folder: the last move is a rename
    try:
        got, url = work / archive, fetch_pinned(archive, work / archive, fetch)
        staged = work / "xpdf"
        unpack(got, folder, staged)
        exe = staged / "bin" / ("pdftotext.exe" if os.name == "nt" else "pdftotext")
        said = programs.xpdf_version(exe) if exe.is_file() else None
        if said != VERSION:
            raise Refused(f"the unpacked pdftotext did not say it is Xpdf {VERSION} (it said {said!r}); nothing was installed")
        (staged / "SOURCE.txt").write_text(f"{url}\nsha256 {expected}\ninstalled {date.today().isoformat()} "
                                           "by `litwik get-xpdf`\n", encoding="utf-8")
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
    programs._XPDF.clear()
    return f"Xpdf {VERSION} downloaded from {url} (SHA-256 checked) and installed: {programs.xpdf_installed()}"


def fetch_pinned(archive: str, dest: Path, fetch=None) -> str:
    """`archive` into `dest` from the first of MIRRORS that serves the file pinned in ARCHIVES; the URL it came from.
    Refused, with every place's reason, when none does; a copy that does not match is deleted."""
    expected, size = ARCHIVES[archive]
    fetch = fetch or download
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
        found = sha256(dest)
        if found == expected:
            return url
        dest.unlink()
        why.append(f"{url} is not the file pinned for Xpdf {VERSION}: its SHA-256 is {found}, not {expected} (deleted)")
    raise Refused("; ".join(why) + ". Nothing was installed.")


_TRIED: list[bool] = []  # ensure() downloads at most once a process: a failure is said once, not for every paper


def downloads_off() -> str:
    """Why litwik must not download by itself here ('' when it may): LITWIK_NO_DOWNLOADS, or HF_HUB_OFFLINE as for the
    models. Only an HF_HUB_OFFLINE the person set counts: the service sets it itself once every model is cached
    (install.go_offline, which marks it with LITWIK_HF_OFFLINE_SELF), and that is no reason to go without Xpdf."""
    if os.environ.get("LITWIK_NO_DOWNLOADS", "").strip() not in ("", "0"):
        return "LITWIK_NO_DOWNLOADS is set"
    if os.environ.get("HF_HUB_OFFLINE", "").strip() not in ("", "0") and os.environ.get("LITWIK_HF_OFFLINE_SELF") != "1":
        return "HF_HUB_OFFLINE is set"
    return ""


def ensure() -> tuple[str, str] | None:
    """programs.xpdf(), after installing Xpdf when there is none and litwik may download (downloads_off()). One line
    says what was downloaded, or why it was not; None when there is still no Xpdf (the caller says what that means)."""
    found = programs.xpdf()
    if found or downloads_off() or _TRIED:
        return found
    _TRIED.append(True)
    try:
        said = install()
    except Exception as exc:  # noqa: BLE001 - Refused, or a folder that cannot be written: litwik goes on without Xpdf
        print(f"  Xpdf 4 was not downloaded: {exc}", file=sys.stderr, flush=True)
        return None
    print(f"  litwik needs Xpdf 4 to read PDF supplements: {said} (LITWIK_NO_DOWNLOADS=1 turns this off)",
          file=sys.stderr, flush=True)
    return programs.xpdf()


def main() -> int:
    parser = argparse.ArgumentParser(description=f"Install Xpdf {VERSION}'s pdftotext, which reads PDF supplements, into "
                                                 f"{programs.xpdf_home()} (checked against a pinned SHA-256).")
    parser.add_argument("--force", action="store_true", help="install it again even when it is there")
    args = parser.parse_args()
    try:
        print(install(force=args.force))
    except Exception as exc:  # noqa: BLE001 - Refused, or a folder that cannot be written
        print(f"get-xpdf: {exc}", file=sys.stderr)
        return 1
    found = programs.xpdf()
    if found and found[0] != str(programs.xpdf_installed()):
        print(f"  note: LITWIK_XPDF is set, so litwik reads supplements with {found[0]} first", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

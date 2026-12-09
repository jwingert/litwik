"""Install Tesseract 5.5.5, which reads scanned PDFs, into litwik's own folder, where programs.tesseract() finds it.

Usage:
  litwik get-tesseract            install Tesseract 5.5.5 for this computer (once)
  litwik get-tesseract --force    install it again

Tesseract has no single installer for every platform, so this takes conda-forge's build, which has one for each of
Linux, macOS and Windows, with micromamba 2.10.0, conda-forge's one-file installer:
  - picks this computer's conda platform (linux-64, linux-aarch64, osx-64, osx-arm64 or win-64), and says so before
    downloading anything when there is none;
  - downloads micromamba-2.10.0-0.tar.bz2 from conda.anaconda.org, with TLS verified against this computer's
    certificate authorities, and checks it against the SHA-256 pinned below (MICROMAMBA_SHA256, from each platform's
    repodata.json). A file that differs is deleted;
  - takes only the micromamba program out of it, refusing an archive with a member named by an absolute path, a drive
    or "..", or a member that is a link;
  - has micromamba install the packages the lock file for this platform names (tesseract_lock/<platform>.txt: one URL
    per package, each with its SHA-256; micromamba refuses a package that differs) straight into
    <litwik home>/programs/tesseract (programs.tesseract_home()): a conda environment records its folder, and Tesseract
    finds its languages through it, so it is never moved after it is made;
  - asks that Tesseract its version (5.5.5) and its languages (eng). A previous install is set aside into the
    temporary folder first and deleted only then; when a step fails, or the install is stopped, the new folder is
    removed and the previous one put back. Nothing else is left behind.

A Tesseract on PATH is used first (programs.tesseract()); this one is for computers without it.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from . import programs

MICROMAMBA = "2.10.0"
TESSERACT = "5.5.5"
# conda subdir -> SHA-256 of https://conda.anaconda.org/conda-forge/<subdir>/micromamba-2.10.0-0.tar.bz2, read from
# conda-forge's package index for that subdir on 2026-12-08.
MICROMAMBA_SHA256 = {
    "linux-64": "9a97976244929bbae28fb1fae504e74a3e7e6d1932870e3a03321f01b7fbd07b",
    "linux-aarch64": "890bc4906e6ab17f1b393f0da21547f75e000078e573a156316ec925b92a4a4c",
    "osx-64": "17b20c4271d65c030a5c86788f5ca86eb575187209f626edabdb8c6a875c6838",
    "osx-arm64": "acef4eaab19ec2174ad5a449e5aad981ca326270db819502ff096a92fc31caa6",
    "win-64": "6283f25f8142606d86e81a43c7103b5d4f1d5c2027e3f9d7326eff23b33930d8",
}
CHANNEL = "https://conda.anaconda.org/conda-forge/"
LOCKS = Path(__file__).resolve().parent / "tesseract_lock"
# (platform.system(), platform.machine()) -> conda subdir
SUBDIRS = {
    ("Linux", "x86_64"): "linux-64",
    ("Linux", "aarch64"): "linux-aarch64",
    ("Darwin", "x86_64"): "osx-64",
    ("Darwin", "arm64"): "osx-arm64",
    ("Windows", "AMD64"): "win-64",
}
TIMEOUT_S = 60


class Refused(Exception):
    """A download, archive or install that is not kept, and why."""


def subdir(system: str | None = None, machine: str | None = None) -> str:
    """This computer's conda subdir; Refused, naming the platform, when conda-forge has no Tesseract for it here."""
    system = system or platform.system()
    machine = machine or platform.machine()
    found = SUBDIRS.get((system, machine))
    if not found:
        raise Refused(f"litwik installs Tesseract {TESSERACT} on Linux (x86_64, aarch64), macOS (x86_64, arm64) and "
                      f"Windows (AMD64), not on {system} {machine}. Nothing was installed; a Tesseract on PATH is used.")
    return found


def download(url: str, dest: Path) -> None:
    """The file at `url` into `dest`, over TLS verified against this computer's authorities."""
    request = urllib.request.Request(url, headers={"User-Agent": "litwik-get-tesseract"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S, context=ssl.create_default_context()) as answer, dest.open("wb") as out:
        while chunk := answer.read(1 << 20):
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


def extract_micromamba(archive: Path, sub: str, into: Path) -> Path:
    """Only the micromamba program (bin/micromamba; Windows: Library/bin/micromamba.exe) out of `archive`, into `into`.
    Refused when any member is named outside its folder or is a link, or when the program is not there."""
    wanted = "Library/bin/micromamba.exe" if sub == "win-64" else "bin/micromamba"
    data = None
    with tarfile.open(archive, "r:bz2") as t:
        for info in t.getmembers():
            if unsafe(info.name):
                raise Refused(f"{archive.name} has a member outside its folder: {info.name!r}")
            if info.issym() or info.islnk():
                raise Refused(f"{archive.name} has a link: {info.name!r}")
            if info.name.lstrip("./") == wanted and info.isfile():
                data = t.extractfile(info).read()
    if data is None:
        raise Refused(f"{archive.name} has no {wanted}")
    into.mkdir(parents=True, exist_ok=True)
    exe = into / Path(wanted).name
    exe.write_bytes(data)
    if os.name != "nt":
        exe.chmod(0o755)
    return exe


def tesseract_exe(prefix: Path, sub: str) -> Path:
    """Where a conda environment at `prefix` keeps Tesseract."""
    return prefix / "Library" / "bin" / "tesseract.exe" if sub == "win-64" else prefix / "bin" / "tesseract"


def said(command: list[str]) -> str:
    """What a program printed (both streams); Refused when it cannot be run or does not answer."""
    try:
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                              stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        raise Refused(f"{command[0]} could not be run: {exc}") from exc
    return (done.stdout or "") + "\n" + (done.stderr or "")


def checked(prefix: Path, sub: str) -> None:
    """Refused unless the Tesseract in `prefix` says `tesseract 5.5.5` for --version and lists eng for --list-langs."""
    exe = tesseract_exe(prefix, sub)
    if not exe.is_file():
        raise Refused(f"there is no {exe}")
    version = said([str(exe), "--version"])
    if not re.search(rf"^tesseract {re.escape(TESSERACT)}\b", version, re.M):
        raise Refused(f"{exe} did not say it is tesseract {TESSERACT} (it said {version.strip()[:120]!r})")
    langs = said([str(exe), "--list-langs"])
    if "eng" not in [line.strip() for line in langs.splitlines()]:
        raise Refused(f"{exe} does not list eng among its languages (it said {langs.strip()[:200]!r})")


def install(force: bool = False, fetch=None, system: str | None = None, machine: str | None = None) -> str:
    """Install Tesseract 5.5.5 into programs.tesseract_home(); that folder, as a string. Refused (and the previous
    install, if any, kept) when a step fails. `fetch(url, dest)` downloads (tests pass their own)."""
    sub = subdir(system, machine)
    home = programs.tesseract_home()
    if not force:
        try:
            checked(home, sub)
            return str(home)
        except Refused:
            pass
    fetch = fetch or download
    home.parent.mkdir(parents=True, exist_ok=True)
    keep = [False]  # True when a previous install could not be put back and is still in `work`
    work = Path(tempfile.mkdtemp(prefix=".tesseract-", dir=home.parent))  # beside the folder: the last move is a rename
    try:
        url = f"{CHANNEL}{sub}/micromamba-{MICROMAMBA}-0.tar.bz2"
        archive = work / f"micromamba-{MICROMAMBA}-0.tar.bz2"
        print(f"  downloading {url}", file=sys.stderr, flush=True)
        fetch(url, archive)
        found, expected = sha256(archive), MICROMAMBA_SHA256[sub]
        if found != expected:
            archive.unlink()
            raise Refused(f"{url} is not the micromamba {MICROMAMBA} pinned for {sub}: its SHA-256 is {found}, not "
                          f"{expected} (deleted). Nothing was installed.")
        micromamba = extract_micromamba(archive, sub, work / "micromamba")
        # Created at its final folder: a conda env records its own prefix (Tesseract finds tessdata through it), so an
        # env moved after creation looks for its data in the folder it left. The previous install is set aside first.
        old = work / "old"
        if home.exists():
            home.rename(old)
        try:
            print(f"  installing Tesseract {TESSERACT} from conda-forge with micromamba {MICROMAMBA}", file=sys.stderr, flush=True)
            try:
                done = subprocess.run([str(micromamba), "create", "--yes", "--prefix", str(home), "--file", str(LOCKS / f"{sub}.txt")],
                                      capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                                      env={**os.environ, "MAMBA_ROOT_PREFIX": str(work / "root")},
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError) as exc:
                raise Refused(f"micromamba could not be run: {exc}") from exc
            if done.returncode != 0:
                raise Refused(f"micromamba could not install Tesseract (exit {done.returncode}): "
                              f"{((done.stderr or '') + (done.stdout or '')).strip()[-600:]}")
            checked(home, sub)
        except BaseException as exc:  # any stop (Ctrl-C too) puts the previous install back before `work` is deleted
            shutil.rmtree(home, ignore_errors=True)
            if old.exists():
                try:
                    old.rename(home)
                except OSError as moved:  # keep `work` so the previous install is not deleted with it
                    keep[0] = True
                    raise Refused(f"{exc}. The previous install could not be put back ({moved}); it is in {old}") from exc
            if not isinstance(exc, Refused):
                raise
            raise Refused(f"{exc}. " + ("The previous install was put back." if home.exists() else "Nothing was installed.")) from exc
    finally:
        if not keep[0]:
            shutil.rmtree(work, ignore_errors=True)  # the download, micromamba, its cache, and a previous install set aside
    return str(home)


def main() -> int:
    parser = argparse.ArgumentParser(prog="litwik get-tesseract",
                                     description=f"Install Tesseract {TESSERACT}, which reads scanned PDFs, into "
                                                 f"{programs.tesseract_home()} (every package checked against a pinned SHA-256).")
    parser.add_argument("--force", action="store_true", help="install it again even when it is there")
    args = parser.parse_args()
    try:
        folder = install(force=args.force)
    except Refused as exc:
        print(f"get-tesseract: {exc}", file=sys.stderr)
        return 1
    print(folder)
    return 0


if __name__ == "__main__":
    sys.exit(main())

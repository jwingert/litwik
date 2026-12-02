"""Tests for `litwik get-xpdf` (get_xpdf.py) and where programs.xpdf() looks for Xpdf 4.

Run:  python tests/test_get_xpdf.py
No network: the download is a stand-in that copies an archive made here, and Xpdf's pdftotext is a stand-in that prints
Xpdf's banner. Everything is written under a temp LITWIK_HOME. Exit code 0 when every check passes.
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_get_xpdf_test_"))
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
os.environ["LITWIK_HOME"] = str(T / "home")
sys.path.insert(0, str(SRC))
from litwik import cli, get_xpdf, programs  # noqa: E402

RESULTS: list[tuple[bool, str]] = []
WINDOWS = os.name == "nt"
# No Xpdf of this machine may answer for the ones made here: Git for Windows' copy (always there on Windows) and a
# pdftotext on PATH are hidden, so only LITWIK_XPDF and litwik's own folder can be found.
programs.GIT_BINS = (T / "no-git",)
_which = shutil.which
shutil.which = lambda name, *a, **kw: None if name == "pdftotext" else _which(name, *a, **kw)
EXE = "pdftotext.exe" if WINDOWS else "pdftotext"


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def banner(version: str, poppler: bool = False) -> str:
    return (f"pdftotext version {version}\nCopyright 2005-2024 The Poppler Developers\nCopyright 1996-2011 Glyph & Cog, LLC\n"
            if poppler else f"pdftotext version {version} [www.xpdfreader.com]\nCopyright 1996-2024 Glyph & Cog, LLC\n")


def fake_program(text: str) -> bytes:
    """A pdftotext that prints `text` for -v: a shell script here; on Windows a file the patched probe reads."""
    return f"FAKE\n{text}".encode() if WINDOWS else ("#!/bin/sh\ncat >&2 <<'EOF'\n" + text + "EOF\n").encode()


if WINDOWS:  # a .exe cannot be faked: the probe reads the stand-in's text instead of running it
    real_probe = programs.xpdf_version

    def fake_probe(exe):
        data = Path(exe).read_bytes() if Path(exe).is_file() else b""
        if not data.startswith(b"FAKE\n"):
            return real_probe(exe)
        text = data.decode().lower()
        import re

        m = re.search(r"pdftotext version (\d+\.\d+)", text)
        return m.group(1) if m and "poppler" not in text else ""

    programs.xpdf_version = fake_probe


def place(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(fake_program(text))
    path.chmod(0o755)
    return path


def reset() -> None:
    programs._XPDF.clear()


SYSTEM, MACHINE = ("Windows", "AMD64") if WINDOWS else ("Linux", "x86_64")
ARCHIVE, FOLDER = get_xpdf.target(SYSTEM, MACHINE)
TOP = ARCHIVE.removesuffix(".tar.gz").removesuffix(".zip")


def spot(name: str) -> Path:
    """Where an archive named like Xpdf's is made: a folder of its own."""
    folder = T / "dl" / name
    folder.mkdir(parents=True)
    return folder / ARCHIVE


def make_archive(path: Path, files: dict[str, bytes], links: tuple[str, ...] = ()) -> Path:
    """An archive like Xpdf's, with these members (name -> contents)."""
    if path.name.endswith(".zip"):
        with zipfile.ZipFile(path, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
    else:
        with tarfile.open(path, "w:gz") as t:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o755
                t.addfile(info, io.BytesIO(data))
            for name in links:
                info = tarfile.TarInfo(name)
                info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
                t.addfile(info)
    return path


def good_files(text: str = banner("4.06")) -> dict[str, bytes]:
    return {f"{TOP}/{FOLDER}/{EXE}": fake_program(text), f"{TOP}/{FOLDER}/{'pdfinfo.exe' if WINDOWS else 'pdfinfo'}": b"x",
            f"{TOP}/bin32/{EXE}": b"other build", f"{TOP}/COPYING": b"GPL 2", f"{TOP}/COPYING3": b"GPL 3",
            f"{TOP}/doc/pdftotext.1": b"man"}


FETCHED: list[str] = []


def serve(archive: Path):
    """A download stand-in that copies `archive`, pinned to its own SHA-256 unless told otherwise."""
    def fetch(url, dest, size):
        FETCHED.append(url)
        shutil.copyfile(archive, dest)
    return fetch


def pin(archive: Path | None, sha: str | None = None) -> None:
    data = archive.read_bytes() if archive else b""
    get_xpdf.ARCHIVES[ARCHIVE] = (sha or hashlib.sha256(data).hexdigest(), len(data))


def leftovers() -> list[str]:
    folder = programs.xpdf_home().parent
    return sorted(p.name for p in folder.glob(".xpdf-*")) if folder.is_dir() else []


def install(**kw) -> str:
    return get_xpdf.install(system=SYSTEM, machine=MACHINE, **kw)


print(f"temp folder: {T}")
print("== 1. The pinned recipe")
for name, (sha, size) in get_xpdf.ARCHIVES.items():
    check(len(sha) == 64 and all(c in "0123456789abcdef" for c in sha) and size > 1_000_000, f"{name} is pinned by SHA-256 and size")
check(all(m.startswith("https://") for m in get_xpdf.MIRRORS), "Xpdf is downloaded over https")
check("get_xpdf" in cli.TOOLS, "`litwik get-xpdf` is a tool")
check(get_xpdf.target("Linux", "x86_64") == ("xpdf-tools-linux-4.06.tar.gz", "bin64"), "Linux x86_64: the Linux tools, bin64")
check(get_xpdf.target("Linux", "i686") == ("xpdf-tools-linux-4.06.tar.gz", "bin32"), "Linux i686: bin32")
check(get_xpdf.target("Windows", "AMD64") == ("xpdf-tools-win-4.06.zip", "bin64"), "Windows x64: the Windows tools, bin64")
check(get_xpdf.target("Darwin", "arm64") == ("xpdf-tools-mac-4.06.tar.gz", "binARM"), "macOS on Apple silicon: binARM")
check(get_xpdf.target("Darwin", "x86_64") == ("xpdf-tools-mac-4.06.tar.gz", "bin64"), "macOS on Intel: bin64")
for system, machine in (("Linux", "aarch64"), ("Windows", "ARM64"), ("FreeBSD", "amd64")):
    try:
        get_xpdf.target(system, machine)
        check(False, f"{system} {machine} has no build and is refused")
    except get_xpdf.Refused as exc:
        check("no command-line tools built" in str(exc) and "Nothing was installed" in str(exc), f"{system} {machine}: said plainly ({exc})"[:160])
FETCHED.clear()
try:
    get_xpdf.install(system="Linux", machine="aarch64")
    check(False, "an unbuilt platform installs nothing")
except get_xpdf.Refused:
    check(not FETCHED and not programs.xpdf_home().exists(), "an unbuilt platform downloads and installs nothing")

print("== 2. Where programs.xpdf() looks")
installed = programs.xpdf_installed()
check(installed == T / "home" / "programs" / "xpdf" / "bin" / EXE, f"litwik's own Xpdf is under LITWIK_HOME: {installed}")
reset()
place(installed, banner("4.06"))
check(programs.xpdf() == (str(installed), "4.06"), "with no LITWIK_XPDF, litwik's own Xpdf is found")
named = place(T / "named" / EXE, banner("4.05"))
os.environ["LITWIK_XPDF"] = str(named)
reset()
check(programs.xpdf() == (str(named), "4.05"), "LITWIK_XPDF comes before litwik's own Xpdf")
os.environ["LITWIK_XPDF"] = str(T / "named")
reset()
check(programs.xpdf() == (str(named), "4.05"), "LITWIK_XPDF may name the folder")
os.environ["LITWIK_XPDF"] = str(T / "missing" / EXE)
reset()
check(programs.xpdf() == (str(installed), "4.06"), "a LITWIK_XPDF that is not there falls back to litwik's own Xpdf")
del os.environ["LITWIK_XPDF"]
place(installed, banner("24.02.0", poppler=True))
reset()
found = programs.xpdf()
check(found is None, "a Poppler pdftotext in litwik's folder is not taken for Xpdf")
place(installed, banner("3.04"))
reset()
found = programs.xpdf()
check(found is None, "an Xpdf 3 in litwik's folder is not taken")
if not WINDOWS:
    installed.write_text("#!/bin/sh\nexit 1\n")  # answers nothing: the probe fails, as for a program that would not start
    held = programs.xpdf_version
    programs.xpdf_version = lambda exe: None if Path(exe) == installed else held(exe)
    reset()
    check(programs.xpdf() == (str(installed), "4 (it did not say its version)"),
          "litwik's own copy is taken when it is there but its probe fails (as Git for Windows' is)")
    programs.xpdf_version = held
git = place(T / "git" / "pdftotext.exe", banner("4.04"))  # Git for Windows' copy (its name is the same off Windows here)
programs.GIT_BINS = (git.parent,)
place(installed, banner("4.06"))
reset()
check(programs.xpdf() == (str(installed), "4.06"), "litwik's own Xpdf comes before Git for Windows' copy")
shutil.rmtree(programs.xpdf_home(), ignore_errors=True)
reset()
check(programs.xpdf() == (str(git), "4.04"), "with nothing in litwik's folder, Git for Windows' copy is found")
programs.GIT_BINS = (T / "no-git",)
reset()
check(programs.xpdf() is None, "with neither (and nothing on PATH), there is no Xpdf")

print("== 3. Installing")
archive = make_archive(spot("good"), good_files())
pin(archive)
FETCHED.clear()
said = install(fetch=serve(archive))
home = programs.xpdf_home()
check("installed" in said and installed.is_file(), f"installed: {said}")
check(programs.xpdf_version(installed) == "4.06", "its pdftotext answers as Xpdf 4.06")
check((home / "COPYING").is_file() and (home / "COPYING3").is_file(), "Xpdf's license files are kept beside it")
check((home / "SOURCE.txt").is_file() and get_xpdf.ARCHIVES[ARCHIVE][0] in (home / "SOURCE.txt").read_text(),
      "SOURCE.txt names the archive and its SHA-256")
check(not (home / "doc").exists() and sorted(p.name for p in (home / "bin").iterdir()) == sorted([EXE, "pdfinfo.exe" if WINDOWS else "pdfinfo"]),
      "only this computer's programs are unpacked (not bin32's, not the manuals)")
if not WINDOWS:
    check(os.access(installed, os.X_OK), "the programs can be run")
check(not leftovers(), "no temporary folder is left behind")
reset()
check(programs.xpdf() == (str(installed), "4.06"), "programs.xpdf() finds what was installed, with no LITWIK_XPDF")
FETCHED.clear()
said = install(fetch=serve(archive))
check(not FETCHED and "already" in said, f"a second run downloads nothing and changes nothing: {said}")
said = install(fetch=serve(archive), force=True)
check(len(FETCHED) == 1 and installed.is_file() and not leftovers(), "--force downloads and installs it again")

print("== 4. What is refused leaves nothing behind")


def refused(why: str, fresh: bool = True, **kw) -> str:
    if fresh and home.exists():
        shutil.rmtree(home, ignore_errors=True)
    try:
        install(**kw)
        check(False, f"{why}: refused")
        return ""
    except get_xpdf.Refused as exc:
        return str(exc)


pin(archive, "0" * 64)
msg = refused("a hash mismatch", fetch=serve(archive))
check("SHA-256" in msg and not home.exists() and not leftovers(), f"a hash mismatch installs nothing and leaves nothing: {msg[:90]}")
pin(archive)
install(fetch=serve(archive))
pin(archive, "0" * 64)
before = sorted((p.relative_to(home), p.read_bytes()) for p in home.rglob("*") if p.is_file())
refused("a hash mismatch on --force", fresh=False, fetch=serve(archive), force=True)
check(sorted((p.relative_to(home), p.read_bytes()) for p in home.rglob("*") if p.is_file()) == before and not leftovers(),
      "a failed --force leaves the installed copy as it was")

outside = T / "evil"
for label, files, links in (("a ../ member", {**good_files(), f"{TOP}/../evil": b"x"}, ()),
                            ("an absolute member", {**good_files(), "/tmp/litwik-evil": b"x"}, ()),
                            ("a drive member", {**good_files(), "C:/evil": b"x"}, ()),
                            ("a backslash ../ member", {**good_files(), f"{TOP}\\..\\..\\evil": b"x"}, ())) + (
                           () if ARCHIVE.endswith(".zip") else (("a link member", good_files(), (f"{TOP}/{FOLDER}/link",)),)):
    bad = make_archive(spot(f"bad-{len(RESULTS)}"), files, links)
    pin(bad)
    msg = refused(label, fetch=serve(bad))
    check(msg and not home.exists() and not leftovers() and not outside.exists() and not Path("/tmp/litwik-evil").exists(),
          f"{label} is refused, and nothing is written: {msg[:80]}")
check(get_xpdf.unsafe("../x") and get_xpdf.unsafe("a/../../x") and get_xpdf.unsafe("/x") and get_xpdf.unsafe("c:\\x")
      and get_xpdf.unsafe("a\\..\\x") and not get_xpdf.unsafe("a/b..c/x"), "unsafe(): absolute, drive and .. names")

poppler = make_archive(spot("poppler"), good_files(banner("24.02.0", poppler=True)))
pin(poppler)
msg = refused("a program that is not Xpdf 4.06", fetch=serve(poppler))
check("did not say" in msg and not home.exists() and not leftovers(), f"an unpacked program that is not Xpdf 4.06 is not installed: {msg[:80]}")


def offline(url, dest, size):
    raise OSError("no network in this test")


pin(archive)
msg = refused("no network", fetch=offline)
check("could not download" in msg and not home.exists() and not leftovers(), "a failed download installs nothing")

print("== 5. Mirrors: each copy is checked the same way")
held_mirrors = get_xpdf.MIRRORS
get_xpdf.MIRRORS = ("https://first.example/", "https://second.example/")
wrong = make_archive(spot("wrong"), {**good_files(), f"{TOP}/extra": b"not the pinned file"})


def two_places(first: Path | None):
    """The first place serves `first` (None: it is down), the second the pinned archive."""
    def fetch(url, dest, size):
        FETCHED.append(url)
        if not url.startswith("https://first."):
            shutil.copyfile(archive, dest)
        elif first:
            shutil.copyfile(first, dest)
        else:
            raise OSError("down")
    return fetch


pin(archive)
for label, first in (("a first place that serves another file", wrong), ("a first place that is down", None)):
    if home.exists():
        shutil.rmtree(home, ignore_errors=True)
    FETCHED.clear()
    said = install(fetch=two_places(first))
    check(FETCHED == ["https://first.example/" + ARCHIVE, "https://second.example/" + ARCHIVE] and "second.example" in said
          and "second.example" in (home / "SOURCE.txt").read_text() and not leftovers(), f"{label}: the next place is tried, and named")
shutil.rmtree(home, ignore_errors=True)
msg = refused("every place serves another file", fetch=lambda url, dest, size: shutil.copyfile(wrong, dest))
check(msg.count("not the file pinned") == 2 and not home.exists() and not leftovers(), "when no place serves the pinned file, nothing is installed")
get_xpdf.MIRRORS = held_mirrors
check(get_xpdf.MIRRORS[0] == "https://dl.xpdfreader.com/", "xpdfreader.com is tried first")

print("== 6. litwik downloads Xpdf by itself when it needs it (ensure)")
held_download, held_target = get_xpdf.download, get_xpdf.target
get_xpdf.download = serve(archive)
get_xpdf.target = lambda system=None, machine=None: (ARCHIVE, FOLDER)
pin(archive)
err = io.StringIO()


def ensure_quiet():
    held, sys.stderr = sys.stderr, err
    try:
        return get_xpdf.ensure()
    finally:
        sys.stderr = held


for var in ("LITWIK_NO_DOWNLOADS", "HF_HUB_OFFLINE"):
    if home.exists():
        shutil.rmtree(home, ignore_errors=True)
    os.environ[var] = "1"
    FETCHED.clear()
    get_xpdf._TRIED.clear()
    reset()
    got = ensure_quiet()
    check(not FETCHED and not home.exists() and got is None, f"{var}=1: nothing is downloaded")
    del os.environ[var]
os.environ["HF_HUB_OFFLINE"] = "0"
check(get_xpdf.downloads_off() == "", "HF_HUB_OFFLINE=0 does not turn downloads off")
del os.environ["HF_HUB_OFFLINE"]
from litwik import install as models  # noqa: E402

models.go_offline()  # what the service does once every model is cached
check(get_xpdf.downloads_off() == "", "the HF_HUB_OFFLINE litwik sets itself for the models does not turn Xpdf's download off")
del os.environ["HF_HUB_OFFLINE"], os.environ["LITWIK_HF_OFFLINE_SELF"]
os.environ["HF_HUB_OFFLINE"] = "1"
models.go_offline()
check(get_xpdf.downloads_off() and "LITWIK_HF_OFFLINE_SELF" not in os.environ, "an HF_HUB_OFFLINE the person set still does")
del os.environ["HF_HUB_OFFLINE"]
get_xpdf._TRIED.clear()
reset()
err.truncate(0)
got = ensure_quiet()
check(got == (str(installed), "4.06") and len(FETCHED) == 1, f"with no Xpdf, it is downloaded and found: {got}")
check("downloaded from" in err.getvalue() and "LITWIK_NO_DOWNLOADS" in err.getvalue(), f"one line says so: {err.getvalue().strip()[:120]}")
FETCHED.clear()
reset()
check(ensure_quiet() == (str(installed), "4.06") and not FETCHED, "once there, nothing more is downloaded")
shutil.rmtree(home, ignore_errors=True)
pin(archive, "0" * 64)
get_xpdf._TRIED.clear()
reset()
err.truncate(0)
FETCHED.clear()
got = ensure_quiet()
check(got is None and not home.exists() and not leftovers() and "not downloaded" in err.getvalue(),
      "a failed download: no Xpdf, nothing left behind, and the reason said")
FETCHED.clear()
ensure_quiet()
check(not FETCHED, "a failed download is tried once a process, not once a paper")

wiki = T / "wiki"  # parse reads the active wiki at import: a tiny one
for sub in ("raw/papers", "raw/assets", "wiki/sources", "config", "kb"):
    (wiki / sub).mkdir(parents=True)
(wiki / "wiki.toml").write_text(f'name = "tiny"\ntitle = "Tiny wiki"\n[kb]\ndir = "{(wiki / "kb").as_posix()}"\n', encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(wiki)
from litwik import parse  # noqa: E402

get_xpdf._TRIED.clear()
pin(archive)
reset()
FETCHED.clear()
held_err, sys.stderr = sys.stderr, err
try:
    reader = parse.supplement_reader(strict=True)
finally:
    sys.stderr = held_err
check(reader == ("xpdf", str(installed)) and len(FETCHED) == 1,
      f"a build that must read a supplement with Xpdf downloads it first, and does not refuse the paper: {reader}")
shutil.rmtree(home, ignore_errors=True)
os.environ["LITWIK_NO_DOWNLOADS"] = "1"
get_xpdf._TRIED.clear()
reset()
try:
    parse.supplement_reader(strict=True)
    unread = ""
except parse.SupplementUnread as exc:
    unread = str(exc)
check("litwik get-xpdf" in unread and not home.exists(), "with downloads off, the paper is kept as it was, and the command is named")
del os.environ["LITWIK_NO_DOWNLOADS"]
get_xpdf.download, get_xpdf.target = held_download, held_target

shutil.rmtree(T, ignore_errors=True)
failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

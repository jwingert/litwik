"""Tests for `litwik get-pandoc` (get_pandoc.py) and where programs.pandoc() looks for Pandoc.

Run:  python tests/test_get_pandoc.py
No network: the download is a stand-in that copies an archive made here, and Pandoc is a stand-in that prints
"pandoc 3.14" for --version. Everything is written under a temp LITWIK_HOME; PATH is an empty temp folder and the
Windows install folders are not looked in, so no Pandoc of this computer is found. Exit code 0 when every check passes.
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
T = Path(tempfile.mkdtemp(prefix="litwik_get_pandoc_test_"))
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
os.environ["LITWIK_HOME"] = str(T / "home")
EMPTY_PATH = T / "path"
EMPTY_PATH.mkdir()
os.environ["PATH"] = str(EMPTY_PATH)
sys.path.insert(0, str(SRC))
from litwik import get_pandoc, get_xpdf, programs  # noqa: E402

programs.pandoc_windows_paths = lambda: []

RESULTS: list[tuple[bool, str]] = []
WINDOWS = os.name == "nt"
EXE = programs.pandoc_installed().name
SYSTEM, MACHINE = ("Windows", "AMD64") if WINDOWS else ("Linux", "x86_64")
ARCHIVE, MEMBER = get_pandoc.target(SYSTEM, MACHINE)


def no_download(url, dest, size):
    raise OSError("tests never download")


get_xpdf.download = no_download  # the default fetch: a test that forgot its own fetch fails instead of downloading


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def fake_program(text: str = "pandoc 3.14") -> bytes:
    """A pandoc that prints `text` for --version: a shell script here; on Windows a file the patched probe reads."""
    return f"FAKE\n{text}\n".encode() if WINDOWS else f"#!/bin/sh\necho '{text}'\necho 'Features: +lua'\n".encode()


if WINDOWS:  # a .exe cannot be faked: the probe reads the stand-in's text instead of running it
    real_probe = get_pandoc.version

    def fake_probe(exe):
        data = Path(exe).read_bytes() if Path(exe).is_file() else b""
        if not data.startswith(b"FAKE\n"):
            return real_probe(exe)
        return data.decode().splitlines()[1]

    get_pandoc.version = fake_probe


def place(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(fake_program())
    path.chmod(0o755)
    return path


def make_archive(path: Path, files: dict[str, bytes], links: dict[str, str] | None = None) -> Path:
    """An archive like Pandoc's, with these members (name -> contents) and symlinks (name -> target)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    links = links or {}
    if path.name.endswith(".zip"):
        with zipfile.ZipFile(path, "w") as z:
            for name, data in files.items():
                info = zipfile.ZipInfo(name)
                info.external_attr = (0o100755 << 16)
                z.writestr(info, data)
            for name, to in links.items():
                info = zipfile.ZipInfo(name)
                info.external_attr = (0o120777 << 16)
                z.writestr(info, to)
    else:
        with tarfile.open(path, "w:gz") as t:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o755
                t.addfile(info, io.BytesIO(data))
            for name, to in links.items():
                info = tarfile.TarInfo(name)
                info.type, info.linkname = tarfile.SYMTYPE, to
                t.addfile(info)
    return path


def pin(archive: Path, sha: str | None = None) -> None:
    data = archive.read_bytes()
    get_pandoc.ARCHIVES[ARCHIVE] = (sha or hashlib.sha256(data).hexdigest(), len(data))


FETCHED: list[str] = []


def serve(archive: Path):
    def fetch(url, dest, size):
        FETCHED.append(url)
        shutil.copyfile(archive, dest)
    return fetch


def clean() -> None:
    shutil.rmtree(programs.pandoc_home(), ignore_errors=True)
    for p in EMPTY_PATH.iterdir():
        p.unlink()
    get_pandoc._TRIED.clear()


def test_targets() -> None:
    expected = {
        ("Linux", "x86_64"): ("pandoc-3.14-linux-amd64.tar.gz", "pandoc-3.14/bin/pandoc"),
        ("Linux", "aarch64"): ("pandoc-3.14-linux-arm64.tar.gz", "pandoc-3.14/bin/pandoc"),
        ("Windows", "AMD64"): ("pandoc-3.14-windows-x86_64.zip", "pandoc-3.14/pandoc.exe"),
        ("Darwin", "x86_64"): ("pandoc-3.14-x86_64-macOS.zip", "pandoc-3.14-x86_64/bin/pandoc"),
        ("Darwin", "arm64"): ("pandoc-3.14-arm64-macOS.zip", "pandoc-3.14-arm64/bin/pandoc"),
    }
    for (system, machine), want in expected.items():
        check(get_pandoc.target(system, machine) == want, f"test_targets: {system} {machine} -> {want}")
        check(want[0] in get_pandoc.ARCHIVES, f"test_targets: {want[0]} is pinned")
    try:
        get_pandoc.target("FreeBSD", "amd64")
        check(False, "test_targets: FreeBSD amd64 is refused")
    except get_pandoc.Refused as exc:
        check("FreeBSD amd64" in str(exc) and "pandoc.org/installing.html" in str(exc), f"test_targets: FreeBSD amd64 refused: {exc}")


def test_install_extracts_only_program() -> None:
    clean()
    top = MEMBER.split("/")[0]
    beside = MEMBER.rsplit("/", 1)[0]
    archive = make_archive(T / "dl" / "good" / ARCHIVE,
                           {MEMBER: fake_program(), f"{top}/share/man/man1/pandoc.1.gz": b"man"},
                           {f"{beside}/pandoc-lua": "pandoc"})
    pin(archive)
    said = get_pandoc.install(fetch=serve(archive), system=SYSTEM, machine=MACHINE)
    home = programs.pandoc_home()
    listed = sorted(p.name for p in (home / "bin").iterdir()) if (home / "bin").is_dir() else []
    check(listed == [programs.pandoc_installed().name], f"test_install_extracts_only_program: bin lists only the program: {listed} ({said})")
    source = (home / "SOURCE.txt").read_text(encoding="utf-8") if (home / "SOURCE.txt").is_file() else ""
    check(get_pandoc.ARCHIVES[ARCHIVE][0] in source and "GPL-2.0-or-later" in source,
          "test_install_extracts_only_program: SOURCE.txt holds the pinned hash")
    check(not list(home.parent.glob(".pandoc-*")), "test_install_extracts_only_program: no temp folder left")
    again = get_pandoc.install(fetch=no_download, system=SYSTEM, machine=MACHINE)
    check("already" in again, f"test_install_extracts_only_program: a second run downloads nothing: {again}")


def test_bad_hash_installs_nothing() -> None:
    clean()
    archive = make_archive(T / "dl" / "bad" / ARCHIVE, {MEMBER: fake_program()})
    pin(archive, "0" * 64)
    try:
        get_pandoc.install(fetch=serve(archive), system=SYSTEM, machine=MACHINE)
        check(False, "test_bad_hash_installs_nothing: refused")
    except get_pandoc.Refused as exc:
        check(not programs.pandoc_home().exists(), f"test_bad_hash_installs_nothing: nothing installed: {str(exc)[:90]}")
    check(not list(programs.pandoc_home().parent.glob(".pandoc-*")), "test_bad_hash_installs_nothing: no temp folder left")


def test_member_link_refused() -> None:
    archive = make_archive(T / "dl" / "link" / "pandoc-3.14-linux-amd64.tar.gz", {}, {"pandoc-3.14/bin/pandoc": "/bin/sh"})
    dest = T / "link-dest" / "pandoc"
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        get_pandoc.extract(archive, "pandoc-3.14/bin/pandoc", dest)
        check(False, "test_member_link_refused: refused")
    except get_pandoc.Refused as exc:
        check(not dest.exists(), f"test_member_link_refused: refused, nothing written: {exc}")
    zipped = make_archive(T / "dl" / "link" / "pandoc-3.14-x86_64-macOS.zip", {}, {"pandoc-3.14-x86_64/bin/pandoc": "/bin/sh"})
    try:
        get_pandoc.extract(zipped, "pandoc-3.14-x86_64/bin/pandoc", dest)
        check(False, "test_member_link_refused: a zip link is refused")
    except get_pandoc.Refused:
        check(not dest.exists(), "test_member_link_refused: a zip link is refused, nothing written")


class Spy:
    def __init__(self, error: bool = False):
        self.calls, self.error = 0, error

    def __call__(self, *a, **kw):
        self.calls += 1
        if self.error:
            raise RuntimeError("the spy was called")
        return "spy"


def quiet(fn):
    held, sys.stderr = sys.stderr, io.StringIO()
    try:
        return fn()
    finally:
        sys.stderr = held


def test_path_pandoc_first() -> None:
    clean()
    place(programs.pandoc_installed())
    on_path = place(EMPTY_PATH / ("pandoc.exe" if WINDOWS else "pandoc"))
    found = programs.pandoc()
    check(found is not None and Path(found) == on_path, f"test_path_pandoc_first: PATH's Pandoc comes first: {found}")
    held, spy = get_pandoc.install, Spy(error=True)
    get_pandoc.install = spy
    try:
        got = quiet(get_pandoc.ensure)
    finally:
        get_pandoc.install = held
    check(got is not None and Path(got) == on_path and spy.calls == 0, f"test_path_pandoc_first: ensure() returns it, install called {spy.calls} times")


def test_installed_copy_found() -> None:
    clean()
    place(programs.pandoc_installed())
    check(programs.pandoc() == str(programs.pandoc_installed()), "test_installed_copy_found: litwik's own Pandoc is found")


def test_downloads_off_no_fetch() -> None:
    clean()
    hf_offline = os.environ.pop("HF_HUB_OFFLINE", None)  # run_portable.py sets it: only LITWIK_NO_DOWNLOADS may turn downloads off here
    try:
        allowed = get_xpdf.downloads_off()
        os.environ["LITWIK_NO_DOWNLOADS"] = "1"
        held, spy = get_pandoc.install, Spy()
        get_pandoc.install = spy
        try:
            got = quiet(get_pandoc.ensure)
        finally:
            get_pandoc.install = held
            del os.environ["LITWIK_NO_DOWNLOADS"]
    finally:
        if hf_offline is not None:
            os.environ["HF_HUB_OFFLINE"] = hf_offline
    check(allowed == "", f"test_downloads_off_no_fetch: downloads are on before LITWIK_NO_DOWNLOADS is set ({allowed!r})")
    check(got is None and spy.calls == 0, f"test_downloads_off_no_fetch: ensure() returns {got}, install called {spy.calls} times")


def test_preview_after_install() -> None:
    """A citation preview set without Pandoc is set again once Pandoc is installed (an export downloads it)."""
    wiki = T / "wiki"  # documents.py reads the active wiki at import: a bare one here
    wiki.mkdir(exist_ok=True)
    (wiki / "wiki.toml").write_text(f'name = "pandoc"\n[kb]\ndir = "{(wiki / "kb").as_posix()}"\n', encoding="utf-8")
    os.environ["LITWIK_WIKI"] = str(wiki)
    from litwik import documents

    clean()
    folder = T / "doc"
    folder.mkdir(exist_ok=True)
    docs = documents.Documents.__new__(documents.Documents)  # only what citation_preview reads; no wiki
    docs._previews = {}
    docs.folder = lambda doc: folder
    docs._meta = lambda f: {"style": "apa"}
    docs._refs = lambda f: []
    docs._corpus = lambda: set()
    calls: list[str | None] = []

    def citations(f, meta, groups):
        calls.append(documents.pandoc())
        return [], [], [] if calls[-1] else ["Pandoc was not found"]

    docs._citations = citations
    before = docs.citation_preview("d", [])
    place(programs.pandoc_installed())
    after = docs.citation_preview("d", [])
    check(len(calls) == 2 and before["notes"] and not after["notes"] and after["processor"],
          f"test_preview_after_install: set again with Pandoc: {len(calls)} sets, notes {after['notes']}, processor {after['processor']}")


print(f"temp folder: {T}")
for test in (test_targets, test_install_extracts_only_program, test_bad_hash_installs_nothing, test_member_link_refused,
             test_path_pandoc_first, test_installed_copy_found, test_downloads_off_no_fetch, test_preview_after_install):
    print(f"== {test.__name__}")
    try:
        test()
    except Exception as exc:  # noqa: BLE001 - a crash is a failed check, and the next test still runs
        check(False, f"{test.__name__} raised {type(exc).__name__}: {exc}")

shutil.rmtree(T, ignore_errors=True)
failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

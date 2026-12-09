"""Tests for `litwik get-tesseract` (get_tesseract.py) and where programs.tesseract() looks for Tesseract.

Run:  python tests/test_get_tesseract.py
The download is a stand-in in every check but one: test_package_hash_refused runs the real micromamba (on hyena) on a
lock file with one package's hash changed, and needs that micromamba on PATH or named by LITWIK_TEST_MICROMAMBA (this
test downloads nothing). Everything is written under a temp LITWIK_HOME. Exit code 0 when every check passes.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_get_tesseract_test_"))
for name in [k for k in os.environ if k.startswith("LITWIK_") and k != "LITWIK_TEST_MICROMAMBA"]:
    del os.environ[name]
os.environ["LITWIK_HOME"] = str(T / "home")
sys.path.insert(0, str(SRC))
from litwik import cli, get_tesseract, programs  # noqa: E402

RESULTS: list[tuple[bool, str]] = []
WINDOWS = os.name == "nt"
SUBDIRS = ("linux-64", "linux-aarch64", "osx-64", "osx-arm64", "win-64")


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def leftovers() -> list[str]:
    parent = programs.tesseract_home().parent
    return [p.name for p in parent.iterdir() if p.name.startswith(".tesseract-")] if parent.exists() else []


def test_bad_hash_refused() -> None:
    calls: list[str] = []

    def fetch(url: str, dest: Path) -> None:
        calls.append(url)
        dest.write_bytes(b"not the pinned micromamba")

    try:
        get_tesseract.install(fetch=fetch, system="Linux", machine="x86_64")
        said = ""
    except get_tesseract.Refused as exc:
        said = str(exc)
    check("SHA-256" in said, f"test_bad_hash_refused: a micromamba archive that differs is refused: {said[:120]}")
    check(not programs.tesseract_home().exists(), "test_bad_hash_refused: tesseract_home() does not exist")
    check(calls == ["https://conda.anaconda.org/conda-forge/linux-64/micromamba-2.10.0-0.tar.bz2"],
          f"test_bad_hash_refused: the pinned archive was asked for once: {calls}")
    check(not leftovers(), "test_bad_hash_refused: nothing is left behind")


def test_unknown_platform() -> None:
    calls: list[str] = []
    try:
        get_tesseract.install(fetch=lambda url, dest: calls.append(url), system="Linux", machine="riscv64")
        said = ""
    except get_tesseract.Refused as exc:
        said = str(exc)
    check("riscv64" in said, f"test_unknown_platform: refused, naming the platform: {said[:120]}")
    check(len(calls) == 0, f"test_unknown_platform: fetch was called {len(calls)} times")


def test_main_exit_code() -> None:
    held, held_argv = get_tesseract.install, sys.argv

    def refuse(*args, **kwargs):
        raise get_tesseract.Refused("no build for this computer")

    get_tesseract.install, sys.argv = refuse, ["litwik get-tesseract"]
    try:
        code = get_tesseract.main()
    finally:
        get_tesseract.install, sys.argv = held, held_argv
    check(code == 1, f"test_main_exit_code: main() returns {code} when install is refused")


def test_lock_files_pinned() -> None:
    for sub in SUBDIRS:
        lock = Path(get_tesseract.__file__).parent / "tesseract_lock" / f"{sub}.txt"
        lines = [line.strip() for line in lock.read_text(encoding="utf-8").splitlines() if line.strip()]
        rest = [line for line in lines if not line.startswith("#")]
        urls = [line for line in rest if line.startswith("http")]
        check(lines[0] == "# tesseract 5.5.5, conda-forge, 2026-12-08", f"test_lock_files_pinned: {sub}: first line {lines[0]!r}")
        check(rest and rest[0] == "@EXPLICIT", f"test_lock_files_pinned: {sub}: first non-comment line is @EXPLICIT")
        check(urls and len(urls) == len(rest) - 1 and all(re.search(r"#sha256=[0-9a-f]{64}$", u) for u in urls),
              f"test_lock_files_pinned: {sub}: every one of {len(urls)} URL lines ends in #sha256= and 64 hex digits")
        check(sum("/tesseract-5.5.5-" in u for u in urls) == 1, f"test_lock_files_pinned: {sub}: one URL names tesseract-5.5.5")


def test_package_hash_refused() -> None:
    micromamba = os.environ.get("LITWIK_TEST_MICROMAMBA") or shutil.which("micromamba")
    if not micromamba:
        check(False, "test_package_hash_refused: needs the real micromamba 2.10.0 (on PATH, or LITWIK_TEST_MICROMAMBA)")
        return
    lock = Path(get_tesseract.__file__).parent / "tesseract_lock" / "linux-64.txt"
    lines = lock.read_text(encoding="utf-8").splitlines()
    n = next(i for i, line in enumerate(lines) if "/tesseract-5.5.5-" in line)
    digit = lines[n][-1]
    lines[n] = lines[n][:-1] + ("0" if digit != "0" else "1")
    work = T / "package_hash"
    work.mkdir()
    changed = work / "linux-64.txt"
    changed.write_text("\n".join(lines) + "\n", encoding="utf-8")
    prefix = work / "env"
    env = {**os.environ, "MAMBA_ROOT_PREFIX": str(work / "root")}
    done = subprocess.run([micromamba, "create", "--yes", "--prefix", str(prefix), "--file", str(changed)],
                          capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    check(done.returncode != 0, f"test_package_hash_refused: micromamba create exits {done.returncode}: "
                                f"{(done.stderr or done.stdout).strip()[-200:]}")
    check(not (prefix / "bin" / "tesseract").exists(), "test_package_hash_refused: the prefix holds no bin/tesseract")


def test_path_first() -> None:
    name = "tesseract.exe" if WINDOWS else "tesseract"
    on_path = T / "path_bin" / name
    home_exe = programs.tesseract_home() / ("Library/bin" if WINDOWS else "bin") / name
    for exe in (on_path, home_exe):
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("#!/bin/sh\necho tesseract 5.5.5\n", encoding="utf-8")
        exe.chmod(0o755)
    held = os.environ.get("PATH", "")
    try:
        os.environ["PATH"] = str(on_path.parent)
        first = programs.tesseract()
        os.environ["PATH"] = ""
        second = programs.tesseract()
    finally:
        os.environ["PATH"] = held
        shutil.rmtree(programs.tesseract_home(), ignore_errors=True)
    check(first is not None and Path(first).resolve() == on_path.resolve(), f"test_path_first: PATH's tesseract first: {first}")
    check(second == str(home_exe), f"test_path_first: with PATH emptied, litwik's own: {second}")


check("get_tesseract" in cli.TOOLS, "`litwik get-tesseract` is a tool")
test_bad_hash_refused()
test_unknown_platform()
test_main_exit_code()
test_lock_files_pinned()
test_package_hash_refused()
test_path_first()

shutil.rmtree(T, ignore_errors=True)
failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

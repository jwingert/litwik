"""Tests that the Linux installer picks the same PyTorch build for the NVIDIA cards as install.build_for.

Run:  python tests/test_pick_build.py
A fake `nvidia-smi` (a shell script printing a table's rows) is the only program on PATH; the installer is built from
fake launchers with packaging/make_installers.py and run as `setup.run --print-build`. On Windows the bash parts are
skipped. Exit code 0 when every check passes.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def build_setup(t: Path) -> Path:
    launchers = t / "launchers"
    launchers.mkdir()
    for build in ("cpu", "cu126", "cu128"):
        fake = launchers / f"litwik-9.9.9-x86_64-unknown-linux-gnu-{build}"
        fake.write_text(f"#!/bin/sh\n# fake {build}\nexit 0\n", encoding="utf-8")
        fake.chmod(0o755)
    done = subprocess.run([sys.executable, str(ROOT / "packaging" / "make_installers.py"), "linux", "--launchers", str(launchers),
                           "--out", str(t / "out")], capture_output=True, text=True)
    return Path(done.stdout.strip())


ROWS = [
    (None, "cpu"),
    ("NVIDIA GeForce GTX 980 Ti, 5.2", "cu126"),
    ("NVIDIA GeForce RTX 3090, 8.6", "cu128"),
    ("NVIDIA GeForce GTX 980 Ti, 5.2\nNVIDIA GeForce RTX 3090, 8.6", "cu126"),
    ("Tesla K80, 3.7", "cpu"),
    ("Tesla K80, 3.7\nNVIDIA GeForce RTX 3090, 8.6", "cu128"),
    ("garbage", "cpu"),
]


def test_pick_table() -> None:
    from litwik import install

    t = Path(tempfile.mkdtemp(prefix="litwik_pick_test_"))
    setup = build_setup(t)
    check(setup.is_file(), "the installer is built from the fake launchers")
    bash = shutil.which("bash")
    real_path = os.environ.get("PATH", "")
    for i, (text, expected) in enumerate(ROWS):
        tools = t / f"path{i}"
        tools.mkdir()
        if text is not None:
            smi = tools / "nvidia-smi"
            smi.write_text("#!/bin/sh\n" + "".join(f"printf '%s\\n' {shlex.quote(row)}\n" for row in text.split("\n")), encoding="utf-8")
            smi.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if k != "PATH"} | {"PATH": str(tools), "HOME": str(t)}
        done = subprocess.run([bash, str(setup), "--print-build"], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
        lines = done.stdout.splitlines()
        os.environ["PATH"] = str(tools)
        try:
            cards = install.nvidia_cards()
        finally:
            os.environ["PATH"] = real_path
        name = "(no command)" if text is None else text.replace("\n", " + ")
        check(done.returncode == 0 and lines[:1] == [expected], f"{name}: setup.run --print-build picks {expected} (got {lines[:1]}, exit {done.returncode})")
        check(install.build_for(cards) == expected, f"{name}: install.build_for picks {expected} too")
        check(lines[1:] == [f"{n} ({a}.{b})" for n, (a, b) in cards], f"{name}: the cards are printed after the build")


if os.name == "nt":
    print("skipped on Windows: the Linux installer is a bash script")
    sys.exit(0)

test_pick_table()

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

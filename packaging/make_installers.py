"""Build litwik's installers from the PyApp launchers (packaging/pyapp.py).

Usage:  python packaging/make_installers.py linux --launchers DIR --out DIR
        python packaging/make_installers.py windows --launchers DIR --out DIR

linux: DIR holds one litwik-<version>-x86_64-unknown-linux-gnu-<build> launcher for each build (cpu, cu126, cu128),
all of one version. The output is litwik-<version>-linux-x86_64-setup.run: packaging/linux/install.sh with @VERSION@
filled in, a line __LITWIK_PAYLOAD__, then a gzip tar of the three launchers, named cpu, cu126 and cu128. It is
written to a temp file in the out folder and renamed, so a failed build leaves no half-written installer. The output
path is printed. Exit code: 0 built; 2 when a build is missing or the launchers are of more than one version.

windows: DIR holds one litwik-<version>-x86_64-pc-windows-msvc-<build>.exe launcher for each build, all of one version.
makensis (NSIS 3) compiles packaging/windows/litwik.nsi with VERSION, LAUNCHERS (DIR) and OUT (a temp file in the out
folder) defined; the temp file is then renamed to litwik-<version>-windows-x86_64-setup.exe and its path printed. Exit
code: 0 built; 1 when makensis fails (its output goes to stderr); 2 when a build is missing, the launchers are of more
than one version, or makensis is not on PATH.
"""

from __future__ import annotations

import argparse
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILDS = ("cpu", "cu126", "cu128")
LINUX = re.compile(r"^litwik-(?P<version>[A-Za-z0-9._+]+(?:-[A-Za-z0-9._+]+)*?)-x86_64-unknown-linux-gnu-(?P<build>cpu|cu126|cu128)$")
WINDOWS = re.compile(r"^litwik-(?P<version>[A-Za-z0-9._+]+(?:-[A-Za-z0-9._+]+)*?)-x86_64-pc-windows-msvc-(?P<build>cpu|cu126|cu128)\.exe$")
PAYLOAD_LINE = b"__LITWIK_PAYLOAD__\n"


def find_launchers(folder: Path, names: re.Pattern[str] = LINUX) -> tuple[str, dict[str, Path]] | str:
    """(version, {build: launcher}) for the launchers whose names match `names`, or what is wrong, said in one line."""
    found: dict[str, list[tuple[str, Path]]] = {b: [] for b in BUILDS}
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        match = names.match(path.name)
        if match and path.is_file():
            found[match["build"]].append((match["version"], path))
    missing = [b for b in BUILDS if not found[b]]
    versions = sorted({v for entries in found.values() for v, _ in entries})
    problems = []
    if missing:
        problems.append(f"no launcher for {', '.join(missing)} in {folder}")
    if len(versions) > 1:
        problems.append(f"launchers of more than one version: {', '.join(versions)}")
    if problems:
        return "; ".join(problems)
    return versions[0], {b: found[b][0][1] for b in BUILDS}


def payload(launchers: dict[str, Path]) -> bytes:
    """A gzip tar of the launchers, each under its build's name, executable."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for build, path in launchers.items():
            data = path.read_bytes()
            info = tarfile.TarInfo(build)
            info.size = len(data)
            info.mode = 0o755
            info.mtime = int(path.stat().st_mtime)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def write_replacing(target: Path, data: bytes, mode: int) -> None:
    """Write `target` through a temp file in its folder, renamed over it (os.replace)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def linux(launchers: Path, out: Path) -> int:
    found = find_launchers(launchers)
    if isinstance(found, str):
        print(found, file=sys.stderr)
        return 2
    version, paths = found
    script = (HERE / "linux" / "install.sh").read_text(encoding="utf-8").replace("@VERSION@", version)
    data = script.encode("utf-8") + (b"" if script.endswith("\n") else b"\n") + PAYLOAD_LINE + payload(paths)
    target = out / f"litwik-{version}-linux-x86_64-setup.run"
    write_replacing(target, data, 0o755)
    print(target)
    return 0


def windows(launchers: Path, out: Path) -> int:
    found = find_launchers(launchers, WINDOWS)
    if isinstance(found, str):
        print(found, file=sys.stderr)
        return 2
    makensis = shutil.which("makensis")
    if not makensis:
        print("makensis (NSIS 3) not found", file=sys.stderr)
        return 2
    version, _ = found
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"litwik-{version}-windows-x86_64-setup.exe"
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=out)
    os.close(fd)
    # makensis takes /D on Windows; elsewhere its switches start with - (a / there is the start of a path).
    switch = "/" if os.name == "nt" else "-"
    try:
        done = subprocess.run([makensis, f"{switch}DVERSION={version}", f"{switch}DLAUNCHERS={launchers}", f"{switch}DOUT={tmp}",
                               str(HERE / "windows" / "litwik.nsi")], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if done.returncode != 0 or os.path.getsize(tmp) == 0:
            print(done.stdout + done.stderr, file=sys.stderr)
            print(f"makensis failed (exit {done.returncode}): no installer written", file=sys.stderr)
            Path(tmp).unlink(missing_ok=True)
            return 1
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    print(target)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="system", required=True)
    one = sub.add_parser("linux", help="the Linux setup.run")
    one.add_argument("--launchers", required=True, help="the folder with the three Linux launchers")
    one.add_argument("--out", required=True, help="the folder the installer is written to")
    win = sub.add_parser("windows", help="the Windows setup.exe (needs makensis, NSIS 3)")
    win.add_argument("--launchers", required=True, help="the folder with the three Windows launchers")
    win.add_argument("--out", required=True, help="the folder the installer is written to")
    args = parser.parse_args(argv)
    if args.system == "linux":
        return linux(Path(args.launchers).resolve(), Path(args.out).resolve())
    if args.system == "windows":
        return windows(Path(args.launchers).resolve(), Path(args.out).resolve())
    return 2


if __name__ == "__main__":
    sys.exit(main())

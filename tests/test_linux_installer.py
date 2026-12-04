"""Tests for the Linux installer: packaging/make_installers.py and the setup.run it writes (packaging/linux/install.sh).

Run:  python tests/test_linux_installer.py
The launchers are fakes: shell scripts that append `$0 $PYAPP_INSTALL_DIR_LITWIK $*` to a log (LITWIK_FAKE_LOG) and,
for `get-models`, print zenity progress lines (or exit 1 when LITWIK_FAKE_FAIL=1). HOME is a temp folder, the desktop
step is off (LITWIK_SETUP_NO_DESKTOP=1), and no DISPLAY is set. On Windows the bash parts are skipped. Exit code 0
when every check passes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAKE = ROOT / "packaging" / "make_installers.py"
BASE = Path(tempfile.mkdtemp(prefix="litwik_linux_installer_test_"))
BUILDS = ("cpu", "cu126", "cu128")
MARKER = "# litwik installer"

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


FAKE = """#!/bin/sh
# fake launcher {build}
printf '%s\\n' "$0 $PYAPP_INSTALL_DIR_LITWIK $*" >> "$LITWIK_FAKE_LOG"
if [ "$1" = get-models ]; then
    [ "${{LITWIK_FAKE_FAIL:-0}}" = 1 ] && exit 1
    printf '50\\n# fake\\n100\\n'
fi
exit 0
"""


def make_launchers(folder: Path, builds=BUILDS, version: str = "9.9.9") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for build in builds:
        fake = folder / f"litwik-{version}-x86_64-unknown-linux-gnu-{build}"
        fake.write_text(FAKE.format(build=build), encoding="utf-8")
        fake.chmod(0o755)
    return folder


def make(launchers: Path, out: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(MAKE), "linux", "--launchers", str(launchers), "--out", str(out)],
                          capture_output=True, text=True)


def new_t(name: str) -> Path:
    t = BASE / name
    (t / "home").mkdir(parents=True)
    return t


def env_for(t: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_DATA_HOME")}
    return env | {"HOME": str(t / "home"), "LITWIK_FAKE_LOG": str(t / "log"), "LITWIK_SETUP_NO_DESKTOP": "1"} | extra


def setup(t: Path, *args: str, stdin=subprocess.DEVNULL, cwd: Path | None = None, **extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([BASH, str(SETUP), *args], capture_output=True, text=True, env=env_for(t, **extra), stdin=stdin,
                          cwd=cwd or t)


def folders(t: Path) -> list[str]:
    return ["--prefix", str(t / "p"), "--models", str(t / "m"), "--bin", str(t / "bin")]


def log(t: Path) -> str:
    return (t / "log").read_text(encoding="utf-8") if (t / "log").exists() else ""


def tree(path: Path) -> list[str]:
    return sorted(str(p.relative_to(path)) for p in path.rglob("*")) if path.exists() else []


def test_build_refuses_missing() -> None:
    t = BASE / "missing"
    launchers = make_launchers(t / "launchers", builds=("cpu", "cu128"))
    done = make(launchers, t / "out")
    check(done.returncode == 2 and "cu126" in done.stderr, f"a missing cu126 launcher: exit 2, named ({done.returncode}: {done.stderr.strip()})")
    check(not list((t / "out").glob("*-setup.run")) if (t / "out").exists() else True, "and no setup.run is written")
    make_launchers(launchers, builds=("cu126",), version="9.9.8")
    done = make(launchers, t / "out")
    check(done.returncode == 2 and "9.9.8" in done.stderr and "9.9.9" in done.stderr, "launchers of two versions: exit 2, both named")


def test_install_yes() -> None:
    t = new_t("yes")
    done = setup(t, "--yes", "--build", "cu126")
    data = t / "home" / ".local" / "share" / "litwik"
    prefix, models, command = data / "program", data / "models", t / "home" / ".local" / "bin" / "litwik"
    check(done.returncode == 0, f"--yes --build cu126 installs (exit {done.returncode}: {done.stderr.strip()})")
    check((prefix / "litwik").is_file() and "# fake launcher cu126" in (prefix / "litwik").read_text(encoding="utf-8")
          and os.access(prefix / "litwik", os.X_OK), "<prefix>/litwik is the cu126 launcher, executable")
    check(command.is_file() and MARKER in command.read_text(encoding="utf-8").splitlines(), "<bin>/litwik has the marker line")
    check(f"get-models --dir {models}" in log(t) and str(prefix / "python") in log(t),
          "get-models ran with the models folder, and with the launcher's Python in <prefix>/python")
    check("fake" in done.stdout.splitlines() and "50" not in done.stdout.splitlines(), "its '# ' lines are printed without the '# '; percents are not")
    setup_txt = (prefix / "litwik-setup.txt").read_text(encoding="utf-8")
    check(setup_txt.splitlines() == ["build=cu126", "version=9.9.9", "done=1"], f"litwik-setup.txt ends done=1 ({setup_txt!r})")
    check(f"litwik installed: {prefix}; models in {models}" in done.stdout, "the install is said")


def test_bad_options_refused() -> None:
    t = new_t("bad")
    for args in (["--bogus"], ["--build", "cu999"], ["--prefix", "relative"], ["--build"]):
        if args != ["--prefix", "relative"]:
            args = args + ["--prefix", str(t / "p")] if args != ["--build"] else ["--prefix", str(t / "p"), "--build"]
        done = setup(t, "--yes", *args)
        check(done.returncode == 2 and done.stderr.startswith("setup: "), f"{' '.join(args)}: exit 2 ({done.returncode}: {done.stderr.strip()})")
    check(not (t / "p").exists() and not (t / "relative").exists() and not log(t), "no prefix folder is made")


def test_overlap_refused() -> None:
    t = new_t("overlap")
    for args in (["--prefix", str(t / "p"), "--bin", str(t / "p")], ["--prefix", str(t / "p"), "--models", str(t / "p" / "models")]):
        done = setup(t, "--yes", *args)
        check(done.returncode == 2 and "overlap" in done.stderr, f"{args[2]} inside the prefix: exit 2 ({done.stderr.strip()})")
    check(tree(t) == ["home"], f"nothing is written ({tree(t)})")


def test_concurrent_refused() -> None:
    import fcntl

    t = new_t("concurrent")
    lock = t / ".litwik-setup.lock"
    with open(lock, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        done = setup(t, "--yes", *folders(t))
    check(done.returncode == 2 and "another litwik setup is running" in done.stderr, f"a held lock: exit 2 ({done.stderr.strip()})")
    check(tree(t) == [".litwik-setup.lock", "home"], f"nothing is written ({tree(t)})")


def test_quoted_paths() -> None:
    t = new_t("quoted")
    prefix = t / "it's here"
    done = setup(t, "--yes", "--prefix", str(prefix))
    check(done.returncode == 0, f"a prefix with a space and a quote installs (exit {done.returncode}: {done.stderr.strip()})")
    command = t / "home" / ".local" / "bin" / "litwik"
    ran = subprocess.run([str(command), "doctor"], capture_output=True, text=True, env=env_for(t))
    check(ran.returncode == 0 and f"{prefix / 'litwik'} {prefix / 'python'} doctor" in log(t), "<bin>/litwik doctor reaches the launcher")


def test_foreign_command_kept() -> None:
    t = new_t("foreign_command")
    bin_dir = t / "home" / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "litwik").symlink_to("/bin/true")
    done = setup(t, "--yes", "--prefix", str(t / "p"))
    check(done.returncode == 2 and "--bin" in done.stderr and os.readlink(bin_dir / "litwik") == "/bin/true",
          f"a `litwik` command that is not the installer's: exit 2, link unchanged ({done.stderr.strip()})")
    check(not (t / "p").exists(), "nothing is installed")
    done = setup(t, "--yes", "--prefix", str(t / "p"), "--bin", str(t / "bin2"))
    check(done.returncode == 0 and (t / "bin2" / "litwik").is_file(), "with --bin another folder, it installs")
    done = setup(t, "--uninstall", "--prefix", str(t / "p"), "--bin", str(t / "bin2"))
    check(done.returncode == 0 and not (t / "bin2" / "litwik").exists() and os.readlink(bin_dir / "litwik") == "/bin/true",
          "uninstalling that leaves the first link pointing to /bin/true")


def test_unfinished_reinstalls() -> None:
    t = new_t("unfinished")
    prefix = t / "p"
    (prefix / "python").mkdir(parents=True)
    (prefix / "python" / "x").write_text("x", encoding="utf-8")
    (prefix / "litwik-setup.txt").write_text("build=cpu\nversion=9.9.9\ndone=0\n", encoding="utf-8")
    done = setup(t, "--yes", "--build", "cpu", *folders(t))
    check(done.returncode == 0 and not (prefix / "python" / "x").exists(), "an install left at done=0: its Python is deleted")
    check((prefix / "litwik-setup.txt").read_text(encoding="utf-8").splitlines()[-1] == "done=1", "and the new install ends done=1")
    (prefix / "python").mkdir(exist_ok=True)
    (prefix / "python" / "y").write_text("y", encoding="utf-8")
    done = setup(t, "--yes", "--build", "cpu", *folders(t))
    check(done.returncode == 0 and (prefix / "python" / "y").exists(), "a finished install of the same build and version keeps its Python")


def test_marker_is_not_sourced() -> None:
    t = new_t("not_sourced")
    prefix = t / "p"
    prefix.mkdir()
    (prefix / "litwik-setup.txt").write_text(f"done=1\ntouch {t / 'ran'}\n", encoding="utf-8")
    done = setup(t, "--yes", *folders(t))
    check(done.returncode == 0 and not (t / "ran").exists(), "litwik-setup.txt is read, never run as a script")


def test_foreign_prefix_kept() -> None:
    t = new_t("foreign_prefix")
    (t / "p").mkdir()
    (t / "p" / "notes.txt").write_text("mine", encoding="utf-8")
    done = setup(t, "--yes", *folders(t))
    check(done.returncode == 2 and (t / "p" / "notes.txt").read_text(encoding="utf-8") == "mine" and tree(t / "p") == ["notes.txt"],
          f"a prefix with files and no litwik-setup.txt: exit 2, kept ({done.stderr.strip()})")


def test_get_models_fails() -> None:
    t = new_t("get_models_fails")
    done = setup(t, "--yes", *folders(t), LITWIK_FAKE_FAIL="1")
    check(done.returncode == 1 and "install not finished: run the installer again" in done.stderr, f"get-models fails: exit 1 ({done.stderr.strip()})")
    check((t / "p" / "litwik-setup.txt").read_text(encoding="utf-8").splitlines()[-1] == "done=0", "litwik-setup.txt stays done=0")


def test_no_terminal_refused() -> None:
    t = new_t("no_terminal")
    done = setup(t, *folders(t))
    check(done.returncode == 2 and "no terminal and no desktop: run with --yes (and --prefix, --models, --build)" in done.stderr,
          f"no --yes, no terminal, no desktop: exit 2 ({done.stderr.strip()})")
    check(tree(t) == ["home"], "nothing is written")


def test_uninstall_keeps_models() -> None:
    t = new_t("uninstall")
    done = setup(t, "--yes", *folders(t))
    check(done.returncode == 0 and (t / "p" / "litwik").is_file(), "installed")
    (t / "m").mkdir(exist_ok=True)
    (t / "m" / "model.bin").write_text("weights", encoding="utf-8")
    done = setup(t, "--uninstall", *folders(t))
    check(done.returncode == 0 and not (t / "p").exists() and not (t / "bin" / "litwik").exists(),
          f"--uninstall removes the program and the command (exit {done.returncode}: {done.stderr.strip()})")
    check((t / "m" / "model.bin").is_file() and "stay" in done.stdout, "the models folder stays, and that is said")
    check(f"desktop --remove --no-command" in log(t), "the launcher was asked to take its menu entry away")


if os.name == "nt":
    print("skipped on Windows: the Linux installer is a bash script")
    sys.exit(0)

BASH = shutil.which("bash")
print(f"temp folder: {BASE}")
built = make(make_launchers(BASE / "launchers"), BASE / "out")
SETUP = Path(built.stdout.strip())
check(built.returncode == 0 and SETUP.name == "litwik-9.9.9-linux-x86_64-setup.run" and os.access(SETUP, os.X_OK),
      f"make_installers.py linux writes litwik-<version>-linux-x86_64-setup.run, executable ({built.stdout.strip()} {built.stderr.strip()})")
check(not [p for p in (BASE / "out").iterdir() if p != SETUP], "and nothing else in the out folder")

for test in (test_build_refuses_missing, test_install_yes, test_bad_options_refused, test_overlap_refused, test_concurrent_refused,
             test_quoted_paths, test_foreign_command_kept, test_unfinished_reinstalls, test_marker_is_not_sourced,
             test_foreign_prefix_kept, test_get_models_fails, test_no_terminal_refused, test_uninstall_keeps_models):
    print(test.__name__)
    test()

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

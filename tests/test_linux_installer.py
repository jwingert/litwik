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
    [ -e /proc/$$/fd/9 ] && printf '%s\\n' "get-models holds fd 9" >> "$LITWIK_FAKE_LOG"
    [ "${{LITWIK_FAKE_FAIL:-0}}" = 1 ] && exit 1
    if [ "${{LITWIK_FAKE_SLOW:-0}}" = 1 ]; then
        printf '10\\n'
        # a child of its own, as PyApp's uv is: it must stop with get-models on a cancel
        (sleep 3; printf '%s\\n' "child finished" >> "$LITWIK_FAKE_LOG") </dev/null >/dev/null 2>&1 &
        sleep 3 </dev/null >/dev/null 2>&1
        printf '%s\\n' "get-models finished" >> "$LITWIK_FAKE_LOG"
    fi
    printf '50\\n# fake\\n100\\n'
fi
if [ "$1" = desktop ] && [ "${{LITWIK_FAKE_DESKTOP_FAIL:-0}}" = 1 ]; then
    exit 1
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


def test_build_refuses_missing_windows() -> None:
    t = BASE / "missing_windows"
    launchers = t / "launchers"
    launchers.mkdir(parents=True)
    for build in ("cpu", "cu126"):
        (launchers / f"litwik-9.9.9-x86_64-pc-windows-msvc-{build}.exe").write_bytes(b"MZ fake launcher\n")
    done = subprocess.run([sys.executable, str(MAKE), "windows", "--launchers", str(launchers), "--out", str(t / "out")],
                          capture_output=True, text=True)
    check(done.returncode == 2 and "cu128" in done.stderr,
          f"make_installers.py windows, a missing cu128 launcher: exit 2, named ({done.returncode}: {done.stderr.strip()})")
    check(not list((t / "out").glob("*")) if (t / "out").exists() else True, "and nothing is written to the out folder")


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
    check(setup_txt.splitlines() == ["build=cu126", "version=9.9.9", "done=1", f"models={models}"],
          f"litwik-setup.txt ends done=1 and names the models folder ({setup_txt!r})")
    check("get-models holds fd 9" in log(t), "get-models keeps the setup lock open while it runs")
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
    check((prefix / "litwik-setup.txt").read_text(encoding="utf-8").splitlines()[2] == "done=1", "and the new install ends done=1")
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
    check((t / "p" / "litwik-setup.txt").read_text(encoding="utf-8").splitlines()[2] == "done=0", "litwik-setup.txt stays done=0")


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


def test_temp_names_are_new() -> None:
    t = new_t("temp_names")
    (t / "bin").mkdir()
    (t / "victim").write_text("keep", encoding="utf-8")
    (t / "bin" / "litwik.tmp").symlink_to(t / "victim")
    done = setup(t, "--yes", *folders(t))
    check(done.returncode == 0 and (t / "victim").read_text(encoding="utf-8") == "keep"
          and os.readlink(t / "bin" / "litwik.tmp") == str(t / "victim"),
          f"a <bin>/litwik.tmp link already there: its target and the link are kept ({done.stderr.strip()})")
    check(sorted(p.name for p in (t / "bin").iterdir()) == ["litwik", "litwik.tmp"], "and no temp file is left in <bin>")


def test_bad_folder_refused() -> None:
    t = new_t("bad_folder")
    (t / "file").write_text("mine", encoding="utf-8")
    for flag, path in (("--models", t / "file"), ("--models", t / "file" / "sub"), ("--bin", t / "file" / "bin")):
        args = folders(t)
        args[args.index(flag) + 1] = str(path)
        done = setup(t, "--yes", *args)
        check(done.returncode == 2 and "is not a folder" in done.stderr, f"{flag} {path}: exit 2 ({done.returncode}: {done.stderr.strip()})")
    check(tree(t) == ["file", "home"], f"nothing is written ({tree(t)})")
    done = setup(t, "--yes", *folders(t))
    (t / "p" / "python").mkdir()
    (t / "p" / "python" / "x").write_text("x", encoding="utf-8")
    args = folders(t)
    args[args.index("--models") + 1] = str(t / "file" / "sub")
    done = setup(t, "--yes", "--build", "cu128", *args)
    check(done.returncode == 2 and (t / "p" / "python" / "x").exists()
          and (t / "p" / "litwik-setup.txt").read_text(encoding="utf-8").splitlines()[2] == "done=1",
          "an install there is kept: its Python stays, done=1 stays")


def test_uninstall_cut_off_keeps_marker() -> None:
    t = new_t("uninstall_cut_off")
    done = setup(t, "--yes", *folders(t))
    locked = t / "p" / "python" / "locked"
    locked.mkdir(parents=True)
    (locked / "f").write_text("f", encoding="utf-8")
    locked.chmod(0o500)
    try:
        done = setup(t, "--uninstall", *folders(t))
        marker = t / "p" / "litwik-setup.txt"
        check(done.returncode == 1 and "uninstall not finished" in done.stderr, f"a file that cannot be deleted: exit 1 ({done.returncode}: {done.stderr.strip()})")
        check(marker.is_file() and marker.read_text(encoding="utf-8").splitlines()[2] == "done=0",
              "litwik-setup.txt stays, done=0")
    finally:
        locked.chmod(0o700)
    done = setup(t, "--uninstall", *folders(t))
    check(done.returncode == 0 and not (t / "p").exists(), f"uninstall again: the prefix is removed ({done.stderr.strip()})")


def test_uninstall_desktop_fails() -> None:
    t = new_t("uninstall_desktop_fails")
    done = setup(t, "--yes", *folders(t))
    done = setup(t, "--uninstall", *folders(t), LITWIK_FAKE_DESKTOP_FAIL="1")
    check(done.returncode == 1 and "desktop --remove failed" in done.stderr, f"desktop --remove fails: exit 1 ({done.stderr.strip()})")
    check((t / "bin" / "litwik").is_file() and (t / "p" / "litwik").is_file(), "the command and the program stay")
    done = setup(t, "--uninstall", *folders(t))
    check(done.returncode == 0 and not (t / "p").exists() and not (t / "bin" / "litwik").exists(), "uninstall again finishes")


def test_zenity_cancel_kills_get_models() -> None:
    import time

    t = new_t("zenity_cancel")
    fake_bin = t / "fake_bin"
    fake_bin.mkdir()
    zenity = fake_bin / "zenity"
    zenity.write_text("#!/bin/sh\nread -r line\nexit 1\n", encoding="utf-8")  # --progress: cancel at the first line
    zenity.chmod(0o755)
    path = f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"
    started = time.monotonic()
    done = setup(t, *folders(t), "--build", "cpu", DISPLAY=":99", PATH=path, LITWIK_FAKE_SLOW="1")
    took = time.monotonic() - started
    check(done.returncode == 1 and "install not finished" in done.stderr and took < 2.5,
          f"a cancel in zenity: exit 1 at once ({done.returncode} after {took:.1f} s: {done.stderr.strip()})")
    time.sleep(4)
    check("get-models --dir" in log(t) and "get-models finished" not in log(t), "get-models was killed")
    check("child finished" not in log(t), "and so was the child it started (its process group)")
    check((t / "p" / "litwik-setup.txt").read_text(encoding="utf-8").splitlines()[2] == "done=0", "done=0 stays")


def test_litwik_home_prefix_refused() -> None:
    t = new_t("litwik_home")
    home = t / "home"
    for prefix, extra in ((home / ".litwik", {}), (home, {}), (home / ".litwik" / "program", {}),
                          (t / "lh" / "p", {"LITWIK_HOME": str(t / "lh")}), (t / "lh2", {"LITWIK_HOME": str(t / "lh2" / "x")})):
        args = folders(t)
        args[args.index("--prefix") + 1] = str(prefix)
        done = setup(t, "--yes", *args, **extra)
        check(done.returncode == 2 and "~/.litwik" in done.stderr,
              f"--prefix {prefix} holds or is inside the settings folder: exit 2 ({done.returncode}: {done.stderr.strip()})")
    check(tree(t) == ["home"], f"nothing is written ({tree(t)})")
    (home / ".litwik").mkdir()
    (home / ".litwik" / "settings.toml").write_text("mine", encoding="utf-8")
    (home / ".litwik" / "litwik-setup.txt").write_text("build=cpu\nversion=9.9.9\ndone=1\n", encoding="utf-8")
    args = folders(t)
    args[args.index("--prefix") + 1] = str(home / ".litwik")
    done = setup(t, "--uninstall", *args)
    check(done.returncode == 2 and (home / ".litwik" / "settings.toml").read_text(encoding="utf-8") == "mine",
          f"--uninstall --prefix ~/.litwik: exit 2, the settings stay ({done.returncode}: {done.stderr.strip()})")


def test_uninstall_checks() -> None:
    t = new_t("uninstall_checks")
    done = setup(t, "--yes", *folders(t))
    (t / "other").mkdir()
    (t / "other" / "notes.txt").write_text("mine", encoding="utf-8")
    args = folders(t)
    args[args.index("--prefix") + 1] = str(t / "other")
    done = setup(t, "--uninstall", *args)
    check(done.returncode == 2 and "not litwik's" in done.stderr, f"--uninstall --prefix <a folder not litwik's>: exit 2 ({done.returncode}: {done.stderr.strip()})")
    check((t / "bin" / "litwik").is_file() and (t / "p" / "litwik").is_file() and tree(t / "other") == ["notes.txt"]
          and "desktop --remove" not in log(t), "the command, the program and that folder stay; the menu entry is not removed")
    (t / "bin3").mkdir()
    (t / "bin3" / "litwik").symlink_to("/bin/true")
    args = folders(t)
    args[args.index("--bin") + 1] = str(t / "bin3")
    done = setup(t, "--uninstall", *args)
    check(done.returncode == 2 and "--bin" in done.stderr and (t / "p" / "litwik").is_file(),
          f"--uninstall --bin <a folder with another litwik>: exit 2, the program stays ({done.returncode}: {done.stderr.strip()})")


def test_space_paths_refused() -> None:
    t = new_t("space_paths")
    for flag, value in (("--models", str(t / "p") + " "), ("--prefix", " " + str(t / "p")), ("--bin", str(t / "bin") + "\t"),
                        ("--models", str(t / "p") + " /."), ("--models", str(t / "p") + "\u00a0"),
                        ("--prefix", "\u3000" + str(t / "p")), ("--models", str(t / "p") + "\u2028")):
        args = folders(t)
        args[args.index(flag) + 1] = value
        done = setup(t, "--yes", *args)
        check(done.returncode == 2 and "starts or ends with a space" in done.stderr,
              f"{flag} {value!r}: exit 2, as get-models would strip it ({done.returncode}: {done.stderr.strip()})")
    for flag, value in (("--models", str(t) + "/$SLOT"), ("--prefix", str(t) + "/${SLOT}x")):
        args = folders(t)
        args[args.index(flag) + 1] = value
        done = setup(t, "--yes", *args, SLOT="p")
        check(done.returncode == 2 and "holds a $" in done.stderr,
              f"{flag} {value!r}: exit 2, the settings reader would expand it ({done.returncode}: {done.stderr.strip()})")
    for flag, value in (("--prefix", str(t / "a\tb")), ("--models", str(t / "a\nb")), ("--models", str(t / "m") + "\n/.")):
        args = folders(t)
        args[args.index(flag) + 1] = value
        done = setup(t, "--yes", *args)
        check(done.returncode == 2 and "control character" in done.stderr,
              f"{flag} {value!r}: exit 2, the /bin/sh command could not hold it ({done.returncode}: {done.stderr.strip()})")
    check(tree(t) == ["home"], f"nothing is written ({tree(t)})")


def test_empty_value_refused() -> None:
    t = new_t("empty_value")
    done = setup(t, "--yes", *folders(t))
    for flag in ("--prefix", "--models", "--bin"):
        args = folders(t)
        args[args.index(flag) + 1] = ""
        done = setup(t, "--uninstall", *args)
        check(done.returncode == 2 and f"{flag} needs a value" in done.stderr,
              f"--uninstall {flag} '': exit 2, not the default folder ({done.returncode}: {done.stderr.strip()})")
    check((t / "p" / "litwik").is_file() and (t / "bin" / "litwik").is_file(), "the install stays")


def test_unlistable_prefix_refused() -> None:
    t = new_t("unlistable")
    prefix = t / "p"
    (prefix / "python").mkdir(parents=True)
    (prefix / "python" / "theirs").write_text("keep", encoding="utf-8")
    prefix.chmod(0o300)  # write and search, no read: ls fails
    try:
        done = setup(t, "--yes", *folders(t))
    finally:
        prefix.chmod(0o700)
    check(done.returncode == 2 and "not litwik's" in done.stderr and (prefix / "python" / "theirs").is_file()
          and not (prefix / "litwik-setup.txt").exists(),
          f"a prefix that cannot be listed: exit 2, its files and no marker ({done.returncode}: {done.stderr.strip()})")


def test_newline_name_prefix_refused() -> None:
    t = new_t("newline_name")
    (t / "p").mkdir()
    (t / "p" / "\n\n").write_text("theirs", encoding="utf-8")
    done = setup(t, "--yes", *folders(t))
    check(done.returncode == 2 and "not litwik's" in done.stderr and not (t / "p" / "litwik-setup.txt").exists(),
          f"a prefix holding only a file named by newlines: exit 2, no marker ({done.returncode}: {done.stderr.strip()})")


def test_command_quoting_for_sh() -> None:
    t = new_t("sh_quoting")
    args = folders(t)
    args[args.index("--prefix") + 1] = str(t / "pé 'q'")
    done = setup(t, "--yes", *args, LC_ALL="C")
    check(done.returncode == 0, f"a prefix with é and quotes installs under LC_ALL=C ({done.returncode}: {done.stderr.strip()})")
    sh = shutil.which("dash") or "/bin/sh"
    ran = subprocess.run([sh, str(t / "bin" / "litwik"), "hello"], capture_output=True, text=True, env=env_for(t))
    prefix = t / "pé 'q'"
    check(ran.returncode == 0 and f"{prefix}/litwik {prefix}/python hello" in log(t),
          f"{sh} runs the command: the launcher and its Python are the prefix's ({ran.returncode}: {ran.stderr.strip()} {log(t)[-200:]!r})")


def test_models_remembered() -> None:
    t = new_t("models_remembered")
    done = setup(t, "--yes", *folders(t), "--build", "cpu")
    check(done.returncode == 0, f"first install with --models T/m ({done.returncode}: {done.stderr.strip()})")
    (t / "log").unlink()
    done = setup(t, "--yes", "--prefix", str(t / "p"), "--bin", str(t / "bin"), "--build", "cpu")
    lines = (t / "p" / "litwik-setup.txt").read_text(encoding="utf-8").splitlines()
    check(done.returncode == 0 and f"get-models --dir {t / 'm'}" in log(t) and lines[-1] == f"models={t / 'm'}",
          f"an upgrade without --models keeps T/m ({done.returncode}: {log(t)!r} {lines})")
    done = setup(t, "--yes", *folders(t)[:2], "--models", str(t / "m2"), "--bin", str(t / "bin"), "--build", "cpu")
    lines = (t / "p" / "litwik-setup.txt").read_text(encoding="utf-8").splitlines()
    check(done.returncode == 0 and lines[-1] == f"models={t / 'm2'}", f"a new --models replaces it ({lines})")
    done = setup(t, "--uninstall", "--prefix", str(t / "p"), "--bin", str(t / "bin"))
    check(done.returncode == 0 and not (t / "p").exists(), f"--uninstall still works ({done.returncode}: {done.stderr.strip()})")


def test_litwik_home_literal_refused() -> None:
    t = new_t("litwik_home_literal")
    for prefix in (t / "home" / "lh" / "p", t / "~" / "lh" / "p"):
        args = folders(t)
        args[args.index("--prefix") + 1] = str(prefix)
        done = setup(t, "--yes", *args, LITWIK_HOME="~/lh")
        check(done.returncode == 2 and "~/.litwik" in done.stderr,
              f"LITWIK_HOME='~/lh' (not expanded), --prefix {prefix}: exit 2 ({done.returncode}: {done.stderr.strip()})")
    check(tree(t) == ["home"], f"nothing is written ({tree(t)})")


def test_marker_written_first() -> None:
    t = new_t("marker_first")
    fake_bin = t / "fake_bin"
    fake_bin.mkdir()
    (fake_bin / "mktemp").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")  # every temp file fails
    (fake_bin / "mktemp").chmod(0o755)
    path = f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"
    done = setup(t, "--yes", *folders(t), PATH=path)
    marker = t / "p" / "litwik-setup.txt"
    check(done.returncode != 0 and marker.is_file() and marker.read_text(encoding="utf-8").splitlines()[2] == "done=0",
          f"a fresh install cut off after its first write: litwik-setup.txt is there, done=0 ({done.returncode}: {tree(t / 'p')})")
    done = setup(t, "--yes", *folders(t))
    check(done.returncode == 0 and marker.read_text(encoding="utf-8").splitlines()[2] == "done=1",
          f"and the next run takes the folder as litwik's and finishes ({done.returncode}: {done.stderr.strip()})")
    marker.write_text("", encoding="utf-8")
    done = setup(t, "--yes", *folders(t))
    check(done.returncode == 0 and marker.read_text(encoding="utf-8").splitlines()[2] == "done=1",
          f"an empty litwik-setup.txt (a write cut off part way) installs again ({done.returncode}: {done.stderr.strip()})")


def test_bad_payload_refused() -> None:
    t = new_t("bad_payload")
    data = SETUP.read_bytes()
    at = data.index(b"\n__LITWIK_PAYLOAD__\n") + len(b"\n__LITWIK_PAYLOAD__\n")
    cut = t / "cut-setup.run"
    cut.write_bytes(data[:at + 40])  # the payload cut off: tar cannot extract the launcher
    done = subprocess.run([BASH, str(cut), "--yes", *folders(t), "--build", "cpu"], capture_output=True, text=True,
                          env=env_for(t), stdin=subprocess.DEVNULL, cwd=t)
    check(done.returncode == 1 and "did not extract" in done.stderr,
          f"a cut-off payload: exit 1, said ({done.returncode}: {done.stderr.strip()})")
    check(not list((t / "p").glob(".litwik.*")) and not (t / "p" / "litwik").exists(),
          f"and no temp file or launcher is left ({tree(t / 'p')})")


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

for test in (test_build_refuses_missing, test_build_refuses_missing_windows, test_install_yes, test_bad_options_refused, test_overlap_refused, test_concurrent_refused,
             test_quoted_paths, test_foreign_command_kept, test_unfinished_reinstalls, test_marker_is_not_sourced,
             test_foreign_prefix_kept, test_get_models_fails, test_no_terminal_refused, test_uninstall_keeps_models,
             test_temp_names_are_new, test_bad_folder_refused, test_uninstall_cut_off_keeps_marker, test_uninstall_desktop_fails,
             test_zenity_cancel_kills_get_models, test_litwik_home_prefix_refused, test_uninstall_checks,
             test_space_paths_refused, test_marker_written_first,
             test_empty_value_refused, test_unlistable_prefix_refused,
             test_newline_name_prefix_refused, test_command_quoting_for_sh,
             test_models_remembered, test_litwik_home_literal_refused, test_bad_payload_refused):
    print(test.__name__)
    test()

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

"""litwik in the desktop's menu (Linux): one click starts the service when it is not running and opens the app.

Usage:
  litwik desktop [--port N] [--no-desktop-icon] [--no-command]
                                                  put the launcher in the menu (and a copy on the Desktop), and
                                                  the `litwik` command in ~/.local/bin
  litwik desktop --remove [--no-command]          take them away again (with --no-command: not the command's link)
  litwik desktop --launch [--port N]              what the launcher runs

The launcher runs this same Python (sys.executable), so run `litwik desktop` with the litwik the launcher should
use: on a computer whose GPU needs another PyTorch build, the environment that has it. It is written as
<XDG_DATA_HOME or ~/.local/share>/applications/litwik.desktop, with the app's icon beside it in litwik/, and copied
to the Desktop folder (XDG_DESKTOP_DIR, `xdg-user-dir DESKTOP`, else ~/Desktop) when there is one. A file of that
name that litwik did not write is left alone. The `litwik` command of the same environment is linked as
~/.local/bin/litwik, so a terminal finds it (and examples/linux/litwik.service runs it): only a link that is not
there yet, or a link to another environment's bin/litwik, is written; a program there (litwik's download) stays.

--launch: when the service answers on the port it opens the app (servicetoken.open_in_browser: on Linux through a
page only this account can read, so the token is never on a command line). Otherwise it starts `litwik service` in
the background, with its output in <litwik home>/service.log, waits for it to answer, and opens the app then. A
second click while the service starts waits for that same start (a lock in litwik's folder). What goes wrong is
said in a desktop notification (notify-send) and in the log, since a launcher has no terminal. The service keeps
running after the browser is closed; it lets the search models go after 10 minutes without a search.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import config, install, servicetoken

FILE_NAME = "litwik.desktop"
MARK = "X-Litwik-Launcher=1"   # in every launcher litwik writes: only those are replaced or removed
LOG_NAME = "service.log"
START_WAIT = 300.0             # seconds a starting service is given to answer (a first start may download models)
DEFAULT_PORT = servicetoken.DEFAULT_PORT
NOTIFY = True                  # desktop notifications (the tests turn them off)


def data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def menu_file() -> Path:
    return data_home() / "applications" / FILE_NAME


def icon_file() -> Path:
    return data_home() / "litwik" / "litwik.svg"


def desktop_folder() -> Path | None:
    """The Desktop folder, when there is one."""
    named = os.environ.get("XDG_DESKTOP_DIR", "")
    if not named and shutil.which("xdg-user-dir"):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            named = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=5,
                                   stdin=subprocess.DEVNULL).stdout.strip()
    folder = Path(named).expanduser() if named else Path.home() / "Desktop"
    # (xdg-user-dir answers the home folder itself when no Desktop folder is set: no launcher goes there)
    return folder if folder.is_dir() and folder.resolve() != Path.home().resolve() else None


def exec_quote(arg: str) -> str:
    """One argument of a desktop entry's Exec line (Desktop Entry Specification: quoting, then % doubled)."""
    if arg and not any(c in arg for c in ' \t\n"\'\\><~|&;$*?#()`='):
        quoted = arg
    else:
        quoted = '"' + "".join("\\" + c if c in '"`$\\' else c for c in arg) + '"'
    return quoted.replace("%", "%%")


def entry(python: str, port: int, icon: Path) -> str:
    command = [python, "-m", "litwik", "desktop", "--launch"] + (["--port", str(port)] if port != DEFAULT_PORT else [])
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.0",
        "Name=litwik",
        "GenericName=Literature wiki",
        "Comment=Open the litwik app (starts the local service when it is not running)",
        "Exec=" + " ".join(exec_quote(a) for a in command),
        f"Icon={icon}",
        "Terminal=false",
        "StartupNotify=false",
        "Categories=Office;Education;Science;",
        MARK,
        "",
    ])


def ours(path: Path) -> bool:
    try:
        return MARK in path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return False


def write(path: Path, text: str, mode: int) -> None:
    """Write `path` whole (a temp file renamed over it), with `mode`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.chmod(mode)
    tmp.replace(path)


def install_launcher(port: int = DEFAULT_PORT, on_desktop: bool = True, python: str | None = None) -> list[Path]:
    """Write the menu entry (and the Desktop copy) and the icon; the paths written. Raises FileExistsError for a file
    of the same name that litwik did not write."""
    targets = [menu_file()]
    folder = desktop_folder() if on_desktop else None
    if folder:
        targets.append(folder / FILE_NAME)
    foreign = [t for t in targets if t.exists() and not ours(t)]
    if foreign:
        raise FileExistsError(", ".join(map(str, foreign)))
    icon = icon_file()
    source = next((d / "favicon.svg" for d in (install.app_dir(), Path(__file__).resolve().parent / "web") if d and (d / "favicon.svg").is_file()), None)
    if source:
        icon.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, icon)
    text = entry(python or sys.executable, port, icon)
    for target in targets:
        # a Desktop launcher must be executable before KDE and GNOME run it; the menu's need not be
        write(target, text, 0o755 if target != targets[0] else 0o644)
    for refresh in (["update-desktop-database", str(menu_file().parent)], ["kbuildsycoca6"], ["kbuildsycoca5"]):
        if shutil.which(refresh[0]):
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(refresh, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
            if refresh[0].startswith("kbuildsycoca"):
                break
    return targets


def remove_launcher() -> list[Path]:
    """Delete the launchers litwik wrote (and its icon); the paths deleted."""
    gone = []
    folder = desktop_folder()
    for target in [menu_file()] + ([folder / FILE_NAME] if folder else []):
        if target.exists() and ours(target):
            target.unlink()
            gone.append(target)
    if icon_file().exists():
        icon_file().unlink()
        gone.append(icon_file())
        with contextlib.suppress(OSError):
            icon_file().parent.rmdir()
    return gone


def command_link() -> Path:
    return Path.home() / ".local" / "bin" / "litwik"


def command_target(python: str | None = None) -> Path:
    """This environment's `litwik` command, beside its Python."""
    return Path(python or sys.executable).parent / "litwik"


def link_command(python: str | None = None) -> str:
    """Link ~/.local/bin/litwik to this environment's command; what was done, said in one line."""
    link, target = command_link(), command_target(python)
    if not target.is_file():
        return f"no `litwik` command beside {python or sys.executable}: ~/.local/bin/litwik not made"
    if link.is_symlink():
        if os.readlink(link) == str(target):
            return f"{link} already runs {target}"
        if Path(os.readlink(link)).parts[-2:] != ("bin", "litwik"):
            return f"{link} is a link to {os.readlink(link)}, which litwik did not make: left alone"
        link.unlink()
    elif link.exists():
        return f"{link} is a program already (litwik's download?): left alone"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    on_path = str(link.parent) in os.environ.get("PATH", "").split(os.pathsep)
    return f"linked {link} -> {target}" + ("" if on_path else f" ({link.parent} is not on PATH: add it there to type `litwik`)")


def unlink_command() -> bool:
    link = command_link()
    if link.is_symlink() and Path(os.readlink(link)).parts[-2:] == ("bin", "litwik"):
        link.unlink()
        return True
    return False


def log_file() -> Path:
    return config.home() / LOG_NAME


def tell(message: str) -> None:
    """Say something from the launcher: a desktop notification, the log, and stderr."""
    print(f"litwik: {message}", file=sys.stderr)
    with contextlib.suppress(OSError):
        with open(log_file(), "a", encoding="utf-8") as log:
            log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} launcher: {message}\n")
    if NOTIFY and shutil.which("notify-send"):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["notify-send", "--app-name=litwik", "litwik", message], timeout=10,
                           stdin=subprocess.DEVNULL, capture_output=True)


def start_service(port: int) -> subprocess.Popen:
    """`litwik service` in the background, in a session of its own (it outlives the launcher), output to the log."""
    fd = os.open(log_file(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as log:
        log.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} launcher: starting the service on port {port}\n")
        log.flush()
        return subprocess.Popen([sys.executable, "-m", "litwik", "service", "--port", str(port)], stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, cwd=Path.home(), start_new_session=True,
                                close_fds=True)


@contextlib.contextmanager
def start_lock():
    """One launcher at a time starts the service; a second click waits for that start."""
    import fcntl

    fd = os.open(config.home() / "launch.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def launch(port: int = DEFAULT_PORT, start=start_service, opener=None, wait: float = START_WAIT, step: float = 0.5) -> int:
    """Open the app, starting the service first when it does not answer. 0 when the app was opened."""
    token = servicetoken.ensure()  # (made here when the service has never run: the service then uses the same one)
    with start_lock():
        state = servicetoken.probe(port, token)
        if state == "down":
            process = start(port)
            deadline = time.monotonic() + wait
            while state == "down" and time.monotonic() < deadline:
                if process.poll() is not None:
                    tell(f"the service stopped as it started (exit {process.returncode}): see {log_file()}")
                    return 1
                time.sleep(step)
                state = servicetoken.probe(port, token)
            if state == "down":
                tell(f"the service did not answer within {wait:.0f} s: see {log_file()}")
                return 1
    if state != "ok":
        tell(servicetoken.describe(state, port))
        return 1
    if not servicetoken.open_in_browser(servicetoken.entry_url(port, token), opener):
        tell("no private folder the browser can read was found: run `litwik open --print` and paste the address")
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="litwik desktop", description=(
        "Put litwik in the desktop's menu (Linux): a launcher that starts the service when it is not running and opens "
        "the app. It runs this same Python, so run this with the litwik the launcher should use."))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"the service's port (default {DEFAULT_PORT})")
    parser.add_argument("--no-desktop-icon", action="store_true", help="the menu entry only, no copy on the Desktop")
    parser.add_argument("--no-command", action="store_true", help="do not link the `litwik` command in ~/.local/bin (with --remove: leave its link)")
    parser.add_argument("--remove", action="store_true", help="take the launcher (and the command's link) away")
    parser.add_argument("--launch", action="store_true", help="what the launcher runs: start the service if needed, open the app")
    args = parser.parse_args()
    if args.launch:
        if os.name != "posix":
            print("litwik desktop --launch is for Linux and macOS: on Windows use `litwik service --open`", file=sys.stderr)
            return 2
        return launch(args.port)
    if not sys.platform.startswith("linux"):
        print("litwik desktop writes a Linux desktop entry: on Windows and macOS start litwik with `litwik service --open`",
              file=sys.stderr)
        return 2
    if args.remove:
        # (--no-command: the `litwik` command stays, as the installer's own command does when it runs this)
        gone = remove_launcher() + ([command_link()] if not args.no_command and unlink_command() else [])
        print("\n".join(f"removed {p}" for p in gone) or "no launcher of litwik's to remove")
        return 0
    try:
        written = install_launcher(args.port, not args.no_desktop_icon)
    except FileExistsError as e:
        print(f"not replaced, since litwik did not write it: {e}", file=sys.stderr)
        return 1
    for p in written:
        print(f"wrote {p}")
    if not args.no_command:
        print(link_command())
    print(f"The launcher runs {sys.executable}: run `litwik desktop` again from another environment to change that.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

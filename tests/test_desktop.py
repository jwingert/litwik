"""Tests for the browser's private way in (servicetoken.handoff) and the desktop launcher (desktop.py).

Run:  python tests/test_desktop.py
No browser and no service: the opener is a stand-in that records what it was given, and the launcher's service is a
stand-in process. Everything is written under a temp folder (LITWIK_HOME, XDG_DATA_HOME, XDG_DESKTOP_DIR). The
handoff and launcher checks run on Linux and macOS; the desktop entry's on Linux. Exit code 0 when every check passes.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_desktop_test_"))
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["XDG_DATA_HOME"] = str(T / "data")
os.environ["XDG_DESKTOP_DIR"] = str(T / "Desktop")
sys.path.insert(0, str(SRC))
from litwik import desktop, servicetoken  # noqa: E402

desktop.NOTIFY = False  # no notifications on the desktop of whoever runs the tests

RESULTS: list[tuple[bool, str]] = []
POSIX = os.name == "posix"
LINUX = sys.platform.startswith("linux")


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


class Opener:
    def __init__(self, answer: bool = True):
        self.given: list[str] = []
        self.answer = answer

    def __call__(self, url: str) -> bool:
        self.given.append(url)
        return self.answer


TOKEN = "t0k-" + "x" * 40
URL = servicetoken.entry_url(8765, TOKEN)

if POSIX:
    print("handoff")
    folder = T / "pages"
    folder.mkdir(mode=0o700)
    check(servicetoken.private_folder(folder), "a 0700 folder of this account is private")
    loose = T / "loose"
    loose.mkdir()
    loose.chmod(0o777)
    check(not servicetoken.private_folder(loose), "a folder others can write to is not")
    link = T / "link"
    link.symlink_to(folder)
    check(not servicetoken.private_folder(link), "a link to a folder is not")
    check(not servicetoken.private_folder(T / "missing"), "a folder that is not there is not")

    servicetoken.HANDOFF_SECONDS = 2
    opener = Opener()
    page = servicetoken.handoff(URL, opener, folder)
    check(page is not None and page.parent == folder and page.name.startswith(servicetoken.HANDOFF_PREFIX), "the page is written in the folder given")
    check(opener.given == [page.as_uri()] and TOKEN not in opener.given[0], "the browser is given the page's file address, not the token")
    check(stat.S_IMODE(page.stat().st_mode) == 0o600, "the page is readable by this account only")
    text = page.read_text(encoding="utf-8")
    check(f'content="0;url={URL}"' in text and "location.replace(" in text and 'name="referrer" content="no-referrer"' in text,
          "the page sends the browser on to the address at once, with no referrer")
    tricky = "http://127.0.0.1:8765/?token=a%22b%3Cc"
    page2 = servicetoken.handoff(tricky + '"<script>', Opener(), folder)
    check('"<script>"' not in page2.read_text(encoding="utf-8").split("<script>", 1)[0],
          "an address with quotes and brackets cannot break out of the page's attribute")
    deadline = time.time() + 15
    while (page.exists() or page2.exists()) and time.time() < deadline:
        time.sleep(0.25)
    check(not page.exists() and not page2.exists(), "the pages are deleted after HANDOFF_SECONDS, by a process of their own")

    servicetoken.HANDOFF_SECONDS = 60
    failed = servicetoken.handoff(URL, Opener(answer=False), folder)
    check(failed is None and not list(folder.glob("litwik-open-*")), "when the browser cannot be opened, no page is left")
    old = folder / "litwik-open-old.html"
    old.write_text("x", encoding="utf-8")
    os.utime(old, (time.time() - 3600, time.time() - 3600))
    fresh = servicetoken.handoff(URL, Opener(), folder)
    check(not old.exists() and fresh.exists(), "a page whose deleting process did not run is swept by the next handoff")
    fresh.unlink()

    print("default browser")
    apps = T / "snapd-apps"
    apps.mkdir()
    (apps / "chromium_chromium.desktop").write_text("[Desktop Entry]\n", encoding="utf-8")
    check(servicetoken.snap_browser("chromium_chromium.desktop", apps) == "chromium", "a snap browser is known by its menu entry")
    check(servicetoken.snap_browser("firefox.desktop", apps) == "", "a browser that is not a snap is not taken for one")
    check(servicetoken.snap_browser("firefox_firefox.desktop", apps) == "", "nor one whose entry is not among the snaps'")
    check(servicetoken.snap_browser("../x_y.desktop", apps) == "", "an entry name with a path in it is refused")
    if LINUX:
        snap_home = T / "fakehome"
        (snap_home / "snap" / "chromium" / "common").mkdir(parents=True)
        (snap_home / "snap" / "chromium" / "common").chmod(0o755)
        real_home, real_snap = Path.home, servicetoken.snap_browser
        Path.home = classmethod(lambda cls: snap_home)
        servicetoken.snap_browser = lambda *a, **k: "chromium"
        try:
            check(servicetoken.handoff_folder() == snap_home / "snap" / "chromium" / "common",
                  "with a snap browser, the page goes in the snap's own common folder (it cannot read hidden folders)")
            servicetoken.snap_browser = lambda *a, **k: ""
            runtime = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = str(folder)
            check(servicetoken.handoff_folder() == folder, "otherwise in XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = str(loose)
            home = Path(os.environ["LITWIK_HOME"])
            home.mkdir(mode=0o700, exist_ok=True)
            check(servicetoken.handoff_folder() == home, "and in litwik's own folder when that one is not private")
            if runtime is None:
                del os.environ["XDG_RUNTIME_DIR"]
            else:
                os.environ["XDG_RUNTIME_DIR"] = runtime
        finally:
            Path.home, servicetoken.snap_browser = real_home, real_snap
    real_folder = servicetoken.handoff_folder
    servicetoken.handoff_folder = lambda: None
    check(servicetoken.open_in_browser(URL, Opener()) is False, "with no private folder, nothing is opened (litwik open then prints it)")
    servicetoken.handoff_folder = real_folder

if LINUX:
    print("desktop entry")
    check(desktop.exec_quote("/usr/bin/python3") == "/usr/bin/python3", "a plain path is written as it is")
    check(desktop.exec_quote('/a b/$x"y`z\\w%') == '"/a b/\\$x\\"y\\`z\\\\w%%"', "a path with spaces and $ \" ` \\ % is quoted as the spec says")
    (T / "Desktop").mkdir()
    written = desktop.install_launcher(8765, True, "/opt/env one/bin/python")
    menu, copy = desktop.menu_file(), T / "Desktop" / "litwik.desktop"
    check(written == [menu, copy] and menu.is_file() and copy.is_file(), "the menu entry and the Desktop copy are written")
    text = menu.read_text(encoding="utf-8")
    check('Exec="/opt/env one/bin/python" -m litwik desktop --launch' in text and "--port" not in text and desktop.MARK in text,
          "the entry runs the Python it was made with, on the default port")
    check(f"Icon={desktop.icon_file()}" in text and desktop.icon_file().is_file() and "<svg" in desktop.icon_file().read_text(encoding="utf-8"),
          "the app's icon is copied beside it")
    check(stat.S_IMODE(copy.stat().st_mode) == 0o755 and stat.S_IMODE(menu.stat().st_mode) == 0o644,
          "the Desktop copy is executable (KDE and GNOME run no other)")
    desktop.install_launcher(8800, False, "/usr/bin/python3")
    check("--port 8800" in menu.read_text(encoding="utf-8"), "litwik's own entry is replaced, with another port")
    copy.write_text("[Desktop Entry]\nName=someone else's\n", encoding="utf-8")
    try:
        desktop.install_launcher(8765, True, "/usr/bin/python3")
        refused = False
    except FileExistsError:
        refused = True
    check(refused and "someone else's" in copy.read_text(encoding="utf-8"), "a file of that name litwik did not write is left alone")
    gone = desktop.remove_launcher()
    check(menu in gone and not menu.exists() and copy.exists() and not desktop.icon_file().exists(),
          "--remove deletes litwik's own launcher and icon, and not the other file")

def test_remove_keeps_command(env: Path, link: Path) -> None:
    """`litwik desktop --remove --no-command` (what the installer's uninstall runs) leaves the command's link."""
    desktop.link_command(str(env / "python"))
    real_argv = sys.argv
    sys.argv = ["litwik desktop", "--remove", "--no-command"]
    try:
        code = desktop.main()
    finally:
        sys.argv = real_argv
    check(code == 0 and link.is_symlink(), "--remove --no-command leaves the `litwik` command's link")
    sys.argv = ["litwik desktop", "--remove"]
    try:
        desktop.main()
    finally:
        sys.argv = real_argv
    check(not link.is_symlink(), "and --remove alone takes it away")


if LINUX:
    print("command")
    fake_home = T / "cmdhome"
    env_a, env_b = T / "envA" / "bin", T / "envB" / "bin"
    for b in (env_a, env_b):
        b.mkdir(parents=True)
        (b / "litwik").write_text("#!/bin/sh\n", encoding="utf-8")
    real_home = Path.home
    Path.home = classmethod(lambda cls: fake_home)
    try:
        said = desktop.link_command(str(env_a / "python"))
        link = fake_home / ".local" / "bin" / "litwik"
        check(link.is_symlink() and os.readlink(link) == str(env_a / "litwik") and said.startswith("linked"),
              "~/.local/bin/litwik is linked to the environment's own command")
        desktop.link_command(str(env_b / "python"))
        check(os.readlink(link) == str(env_b / "litwik"), "run from another environment, the link follows it")
        link.unlink()
        link.write_text("a download\n", encoding="utf-8")
        said = desktop.link_command(str(env_a / "python"))
        check(not link.is_symlink() and "left alone" in said and not desktop.unlink_command() and link.exists(),
              "a program already there (litwik's download) is left alone, and --remove leaves it")
        link.unlink()
        link.symlink_to("/usr/bin/env")
        check("left alone" in desktop.link_command(str(env_a / "python")) and os.readlink(link) == "/usr/bin/env",
              "a link litwik did not make is left alone")
        link.unlink()
        desktop.link_command(str(env_a / "python"))
        check(desktop.unlink_command() and not link.exists(), "--remove takes litwik's link away")
        test_remove_keeps_command(env_a, link)
    finally:
        Path.home = real_home

if POSIX:
    print("launch")
    Path(os.environ["LITWIK_HOME"]).mkdir(mode=0o700, exist_ok=True)
    states: list[str] = []
    real_probe = servicetoken.probe
    servicetoken.probe = lambda port, token: states.pop(0) if len(states) > 1 else states[0]
    real_folder = servicetoken.handoff_folder
    pages = T / "launch-pages"
    pages.mkdir(mode=0o700)
    servicetoken.handoff_folder = lambda: pages
    started: list[int] = []
    children: list[subprocess.Popen] = []

    def fake_start(port):
        started.append(port)
        children.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]))
        return children[-1]

    try:
        states[:] = ["ok"]
        opener = Opener()
        check(desktop.launch(8765, fake_start, opener) == 0 and not started and len(opener.given) == 1,
              "with the service up, the app is opened and no service is started")
        states[:] = ["down", "down", "down", "ok"]
        opener = Opener()
        code = desktop.launch(8765, fake_start, opener, wait=10, step=0.01)
        check(code == 0 and started == [8765] and len(opener.given) == 1, "with the service down, it is started, waited for, and the app opened")
        states[:] = ["down"]
        quick = []

        def dying_start(port):
            quick.append(port)
            return subprocess.Popen([sys.executable, "-c", "raise SystemExit(3)"])

        opener = Opener()
        code = desktop.launch(8765, dying_start, opener, wait=10, step=0.05)
        log = desktop.log_file().read_text(encoding="utf-8") if desktop.log_file().exists() else ""
        check(code == 1 and not opener.given and "stopped as it started (exit 3)" in log, "a service that stops at its start is said in the log, and nothing opened")
        states[:] = ["other"]
        opener = Opener()
        check(desktop.launch(8765, fake_start, opener) == 1 and not opener.given, "a port another program holds: nothing is opened, the token goes nowhere")
    finally:
        servicetoken.probe, servicetoken.handoff_folder = real_probe, real_folder
        for child in children:
            child.kill()
        for p in pages.glob("*"):
            p.unlink()

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

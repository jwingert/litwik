"""The local service's token: what lets a request in, on a computer that other people log in to.

The service listens on 127.0.0.1, which every account on the computer can reach. Its other checks (LocalOnly in
service.py) stop web pages, but anyone logged in to the same machine can send those headers with curl and would use
the service as its owner: read the full texts, run the chat on the owner's Claude account, start paid builds, change
settings and keys. So every request must also show a secret that only the owner's account can read: a random token
made on the service's first start and kept in litwik's own folder (config.home()/service_token, mode 0o600; the folder
is made 0o700). LITWIK_HOME moves it, so each account and each install has its own.

- litwik's own clients (`litwik server`, `litwik open`, the app's chat) send it as `Authorization: Bearer <token>`,
  but `litwik server` and `litwik open` only to a program that has first shown that it holds the token (`request`):
  any account may listen on 127.0.0.1:8765 while the owner's service is down, and would otherwise be handed the token
  by the owner's own sessions. The service answers PROOF_PATH without the token, with an HMAC of the client's random
  nonce and its own port made with the token, and the token then goes over that same connection only. (The chat runs
  inside the service and talks to the service's own port.)
- The browser gets it once, from the address `litwik open` gives (http://127.0.0.1:<port>/?token=...): the service
  answers that address with a cookie and sends the browser on to the same address without the token, which so leaves
  the address bar and the history. Cookies are not kept apart by port, nor by computer behind an SSH tunnel, so the
  cookie's name carries the service's port and a short fingerprint of the token (`cookie_name`): the app of the
  service on this computer and that of another computer's, reached through a tunnel on 127.0.0.1 as well, each keep
  their own. The service looks for the name it gave, whatever port the browser used.
- On Linux and macOS the address is never handed to the browser on its command line, which every account on the
  computer can read. `litwik open` writes it instead into a page only the owner can read (`handoff`), in a folder
  the default browser can open, and opens that file: the command line shows the file's name, not the token. The page
  sends the browser on to the address at once and is deleted after HANDOFF_SECONDS. Where no such folder is found,
  `litwik open` prints the address to paste, as `--print` always does.
- To change the token, delete the file: the service makes a new one at the next request, and the browser and clients
  are let in again after `litwik open` (litwik server reads the file at each call). A token file that is a link, that
  belongs to another account, or that others could read is not trusted: the service makes a new one in its place.

Tested in tests/test_security.py.

Usage:  litwik open [--print] [--port N]
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import html
import http.client
import json
import os
import secrets
import stat as stat_mod
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

from . import config, keyfiles

FILE_NAME = "service_token"  # keyfiles.secret knows the name, so the chat and the agents' tools never read it
ENTRY_PARAM = "token"        # the query parameter of the browser's way in: /?token=...
COOKIE_PREFIX = "litwik_"    # + the service's port and the token's fingerprint: litwik_8765_1a2b3c4d
PROOF_PATH = "/api/proof"    # answered without the token: the service shows it holds it (`proof`), before a client sends it
PROOF_TIMEOUT = 3.0          # seconds: a service on this computer answers at once
COOKIE_AGE = 400 * 24 * 3600  # seconds: as long as browsers keep a cookie, so `litwik open` is needed once per browser
DEFAULT_PORT = 8765          # service.DEFAULT_PORT (service.py imports the web server's modules; this stays light)
_CACHE: dict = {}            # the token as last read, by its file's (path, mtime, size)
_TOLD: set[str] = set()      # folders whose permissions were narrowed, said once per process
HANDOFF_PREFIX = "litwik-open-"  # the browser's way-in pages (`handoff`): litwik-open-<random>.html
HANDOFF_SECONDS = 60         # how long such a page is kept: the browser reads it within a second or two
SNAP_APPS = Path("/var/lib/snapd/desktop/applications")  # where the menu entries of snap programs are


def path() -> Path:
    return config.home() / FILE_NAME


def cookie_name(port: int, token: str) -> str:
    """The browser's cookie for the service on `port` with this token. The port alone would not keep apart this
    computer's service and another computer's reached through an SSH tunnel (both on 127.0.0.1, both on 8765 at their
    end), so the name also carries the first 8 hex digits of the token's SHA-256: too little to tell anything of the
    token, enough that the two cookies never overwrite each other. After the token changes, the old cookie is ignored."""
    return f"{COOKIE_PREFIX}{port}_{hashlib.sha256(token.encode('utf-8')).hexdigest()[:8]}"


def private_home() -> None:
    """On Linux and macOS, make litwik's own folder its owner's alone (0o700) when it is not: it holds the keys and the
    token, and other accounts on the computer could otherwise list it, read what is in it, or put a token of their own
    choosing in it. Said once on stderr. A folder that belongs to another account, or that cannot be narrowed, stops
    the service: a token kept there could not be trusted. On Windows a user's own folders are private to them already,
    and the modes mean little."""
    if os.name != "posix":
        return
    home = config.home()
    try:
        info = home.stat()
    except OSError:
        return
    if info.st_uid != os.getuid():
        raise SystemExit(f"litwik: {home} belongs to another account; litwik keeps its keys and the service's token there, "
                         "so it must be yours (set LITWIK_HOME to a folder of your own)")
    if info.st_mode & 0o077:
        try:
            home.chmod(0o700)
        except OSError as exc:
            raise SystemExit(f"litwik: {home} can be read by other accounts and could not be made yours alone ({exc})") from exc
        if str(home) not in _TOLD:
            _TOLD.add(str(home))
            print(f"litwik: {home} could be read by other accounts on this computer; it is now yours alone (700)",
                  file=sys.stderr, flush=True)


def _trusted(info: os.stat_result) -> bool:
    """Whether a token file may be believed: a plain file (not a link: the file is opened without following one), this
    account's, that no other account could read or write. Anyone who could have put it there or read it may know it."""
    if os.name != "posix":
        return stat_mod.S_ISREG(info.st_mode)
    return stat_mod.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077


def read() -> str:
    """The token in the file, or "" when there is none yet (the service makes it at its first start) or the file is not
    to be trusted (`_trusted`)."""
    try:
        fd = os.open(path(), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    except OSError:
        return ""
    try:
        if not _trusted(os.fstat(fd)):
            return ""
        data = os.read(fd, 4096)
    except OSError:
        return ""
    finally:
        os.close(fd)
    try:
        return data.decode("utf-8").strip()
    except UnicodeDecodeError:
        return ""


def ensure() -> str:
    """The token, made now when there is none (or none to trust): 32 random bytes, written readable by the owner only."""
    home = config.home()
    if not home.is_dir():
        home.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            home.chmod(0o700)
    private_home()
    token = read()
    if len(token) >= 32:
        return token
    if os.path.lexists(path()):
        print(f"litwik: {path()} was not one to trust (a link, another account's, too short, or readable by others); "
              "a new token takes its place: open the app again with `litwik open`", file=sys.stderr, flush=True)
    keyfiles.write_private(path(), secrets.token_urlsafe(32) + "\n")  # (replaces a link itself, not what it points to)
    _CACHE.clear()
    return read()  # (what is in the file: two processes that made one at once end up with the same)


def current() -> str:
    """The token the service checks requests against: read again when its file changed, made again when it is gone."""
    stamp = _stamp()
    if stamp is None or _CACHE.get("stamp") != stamp:
        token = ensure()
        _CACHE.update(stamp=_stamp(), token=token)
    return _CACHE["token"]


def _stamp() -> tuple | None:
    file = path()
    try:
        stat = file.stat()
    except OSError:
        return None
    return str(file), stat.st_mtime_ns, stat.st_size


def matches(given: str, token: str) -> bool:
    """Whether a presented value is the token, compared in constant time."""
    return bool(given) and bool(token) and hmac.compare_digest(given.encode("utf-8", "replace"), token.encode("utf-8"))


def presented(headers: dict[str, str], port: int, token: str) -> list[str]:
    """The values a request shows as the token: an Authorization: Bearer header, and the cookie this service gave
    (`cookie_name`: by the port it listens on and the token's fingerprint)."""
    found = []
    scheme, _, value = headers.get("authorization", "").strip().partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        found.append(value.strip())
    name = cookie_name(port, token)
    for piece in headers.get("cookie", "").split(";"):
        key, eq, value = piece.strip().partition("=")
        if eq and key.strip() == name:
            found.append(value.strip().strip('"'))
    return found


def header() -> dict[str, str]:
    """The header litwik's own clients send to the service: {} when there is no token yet."""
    token = read()
    return {"Authorization": f"Bearer {token}"} if token else {}


def set_cookie(port: int, token: str) -> str:
    """The cookie the browser keeps: not readable by the page's scripts, never sent with a request another site starts,
    for every path of the service."""
    return f"{cookie_name(port, token)}={token}; Path=/; Max-Age={COOKIE_AGE}; HttpOnly; SameSite=Strict"


def proof(token: str, port: int, nonce: str) -> str:
    """What the service answers at PROOF_PATH: an HMAC of the client's nonce and the port the service listens on, made
    with the token. Only a holder of the token can make it, and the port in it stops a program on another port from
    passing on the real service's answer as its own."""
    return hmac.new(token.encode("utf-8"), f"litwik-proof|{port}|{nonce}".encode("utf-8"), hashlib.sha256).hexdigest()


class NotOwner(OSError):
    """What answers on the port could not show that it holds the token: not the owner's service (another account's
    program, or a litwik service with another LITWIK_HOME). The token was not sent to it."""


def request(port: int, method: str, target: str, *, body: bytes | None = None, headers: dict | None = None,
            timeout: float = 30.0, host: str = "127.0.0.1", token: str | None = None) -> tuple[int, bytes]:
    """One request to the service on this computer with the token, as (status, body), sent only once the program on
    the port has shown it holds the token (`proof`), and over the same connection: a program that took the port while
    the service was down, or the moment it went down, never sees the token. NotOwner when it could not show it; other
    OSErrors when nothing answers."""
    token = read() if token is None else token
    if not token:
        raise NotOwner(f"no service token in {path()}")
    conn = http.client.HTTPConnection(host, port, timeout=min(timeout, PROOF_TIMEOUT))
    try:
        nonce = secrets.token_urlsafe(18)
        conn.request("GET", f"{PROOF_PATH}?nonce={nonce}", headers={"Accept": "application/json"})
        got = conn.getresponse()
        data = got.read()
        try:
            shown = json.loads(data).get("proof") if got.status == 200 else None
        except (ValueError, AttributeError):
            shown = None
        if not isinstance(shown, str) or not hmac.compare_digest(shown.encode("ascii", "replace"), proof(token, port, nonce).encode("ascii")):
            raise NotOwner(f"what answers on 127.0.0.1:{port} cannot show this account's service token")
        if conn.sock is None:  # it closed the connection: a new one could reach another program
            raise NotOwner(f"the service on port {port} closed the connection after its proof")
        conn.sock.settimeout(timeout)
        conn.request(method, target, body=body, headers={**(headers or {}), "Authorization": f"Bearer {token}"})
        got = conn.getresponse()
        return got.status, got.read()
    finally:
        conn.close()


def entry_url(port: int, token: str) -> str:
    return f"http://127.0.0.1:{port}/?{ENTRY_PARAM}={urllib.parse.quote(token, safe='')}"


def without_token(raw_path: str, query: str) -> str:
    """Where the browser goes after its way in: the same address with the token taken out. Always a path on this service
    (a path that starts with // would name another site)."""
    rest = [(k, v) for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True) if k != ENTRY_PARAM]
    where = "/" + raw_path.lstrip("/")
    return where + ("?" + urllib.parse.urlencode(rest) if rest else "")


def probe(port: int, token: str) -> str:
    """Whether the owner's service answers on `port`: "ok"; "other" (something answers that cannot show this token: it
    has another, or is not litwik; the token was not sent); "refused"; "down"; or what else it said."""
    try:
        status, _ = request(port, "GET", "/api/health", timeout=PROOF_TIMEOUT, token=token)
    except NotOwner:
        return "other"
    except (OSError, http.client.HTTPException):
        return "down"
    return "ok" if status == 200 else "refused" if status == 401 else f"HTTP {status}"


def main(argv: list[str] | None = None) -> int:
    """`litwik open`: open the app of the running service in the browser, which keeps the token as a cookie from then on."""
    parser = argparse.ArgumentParser(prog="litwik open", description=(
        "Open the app of the litwik service running on this computer in your browser. The address carries the service's "
        "token once; the browser keeps it as a cookie, so this is needed once per browser (and again after the token "
        "file is deleted)."))
    parser.add_argument("--print", action="store_true", dest="show",
                        help="print the address instead of opening it: for a browser on another computer, through an SSH "
                             "tunnel (change the port in it to your end of the tunnel)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"the service's port (default {DEFAULT_PORT})")
    args = parser.parse_args(argv)
    token = read()
    if not token:
        print(f"no service token yet in {path()}: start the service first (`litwik service`), which makes it",
              file=sys.stderr)
        return 1
    url = entry_url(args.port, token)
    state = probe(args.port, token)  # (the token goes only to a service that has shown it holds it)
    if state == "other" or (state != "ok" and not args.show):
        print(describe(state, args.port), file=sys.stderr)
        return 1
    if not args.show and open_in_browser(url):
        print(f"opened http://127.0.0.1:{args.port}/ in your browser")
        return 0
    # --print, or Linux and macOS with no folder for the page: the address to paste
    print(url)
    print(("" if args.show else "No private folder the browser can read was found, so the address was not handed to the "
           "browser (other accounts on the computer could read it on the browser's command line): paste it into your "
           "browser. ")
          + f"Use 127.0.0.1 as it is, not localhost: the browser keeps the cookie for that name. Through an SSH tunnel "
          f"(ssh -L <local port>:127.0.0.1:{args.port} ...), change {args.port} in it to the tunnel's local port. Keep "
          "it to yourself: it lets anyone who has it use this service as you.", file=sys.stderr)
    if state != "ok":
        print(f"(note: {describe(state, args.port)})", file=sys.stderr)
    return 0


def open_in_browser(url: str, opener=None) -> bool:
    """Open the address that carries the token in the default browser without putting it on a command line: on Windows
    as it is (another account cannot read this account's command lines there), on Linux and macOS through a private
    page (`handoff`). False when it was not opened (no folder for the page, or no browser)."""
    import webbrowser

    opener = opener or webbrowser.open
    if os.name != "posix":
        return bool(opener(url))
    return handoff(url, opener) is not None


def handoff(url: str, opener, folder: Path | None = None) -> Path | None:
    """Write `url` into a page only this account can read, in a folder the default browser can open, and open the page:
    the browser's command line shows the page's file name, not the token. The page sends the browser on at once and
    is deleted HANDOFF_SECONDS later (by a small process of its own, and by the next handoff if that one did not run).
    Returns the page, or None when there is no folder for it or the opener failed (then the page is deleted now)."""
    folder = folder or handoff_folder()
    if folder is None:
        return None
    sweep(folder)
    page = folder / f"{HANDOFF_PREFIX}{secrets.token_hex(12)}.html"
    target = html.escape(url, quote=True)
    body = ('<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer"><title>litwik</title>'
            f'<meta http-equiv="refresh" content="0;url={target}">'
            f"<script>location.replace({json.dumps(url)})</script>"
            f'<p>Opening litwik&hellip; <a href="{target}">continue</a></p>\n')
    fd = os.open(page, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.write(fd, body.encode("utf-8"))
    finally:
        os.close(fd)
    try:
        opened = bool(opener(page.as_uri()))
    except Exception:  # noqa: BLE001 - a browser that cannot be started is a failed opening, said by the caller
        opened = False
    if not opened:
        page.unlink(missing_ok=True)
        return None
    delete_later(page, HANDOFF_SECONDS)
    return page


def delete_later(page: Path, seconds: float) -> None:
    """Delete `page` after `seconds`, in a process of its own: `litwik open` itself returns at once."""
    code = "import os, sys, time\ntime.sleep(float(sys.argv[2]))\ntry:\n    os.unlink(sys.argv[1])\nexcept OSError:\n    pass\n"
    subprocess.Popen([sys.executable, "-I", "-c", code, str(page), str(seconds)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)


def sweep(folder: Path) -> None:
    """Delete this account's way-in pages in `folder` older than HANDOFF_SECONDS (a deleting process that did not run)."""
    now = time.time()
    for old in folder.glob(f"{HANDOFF_PREFIX}*.html"):
        try:
            st = old.lstat()
            if st.st_uid == os.getuid() and now - st.st_mtime > HANDOFF_SECONDS:
                old.unlink()
        except OSError:
            pass


def handoff_folder() -> Path | None:
    """A folder for the way-in page: one this account owns that no other account can write to, and that the default
    browser can read. A snap browser (Ubuntu's Chromium and Firefox) can read its own ~/snap/<name>/common but no
    hidden folder of the home folder, nor /run/user; macOS gives each account a private temp folder; elsewhere the
    session's XDG_RUNTIME_DIR (0700), then litwik's own folder."""
    if os.name != "posix":
        return None
    if sys.platform == "darwin":
        tried = [Path(tempfile.gettempdir())]
    else:
        snap = snap_browser()
        tried = [Path.home() / "snap" / snap / "common"] if snap else []
        if os.environ.get("XDG_RUNTIME_DIR"):
            tried.append(Path(os.environ["XDG_RUNTIME_DIR"]))
        tried.append(config.home())
    return next((folder for folder in tried if private_folder(folder)), None)


def snap_browser(entry: str | None = None, apps: Path | None = None) -> str:
    """The snap's name when the default browser is a snap program ("chromium" for chromium_chromium.desktop), else ""."""
    if entry is None:
        try:
            entry = subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True, text=True,
                                   timeout=5, stdin=subprocess.DEVNULL).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""
    if not entry.endswith(".desktop") or "_" not in entry or "/" in entry:
        return ""
    return entry.split("_", 1)[0] if ((apps or SNAP_APPS) / entry).is_file() else ""


def private_folder(folder: Path) -> bool:
    """A real folder (not a link) of this account that no other account can write to."""
    try:
        st = folder.lstat()
    except OSError:
        return False
    return stat_mod.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o022


def describe(state: str, port: int) -> str:
    if state == "down":
        return f"no litwik service answers on port {port}: start it with `litwik service`" + (
            " (or give its port: litwik open --port N)" if port == DEFAULT_PORT else "")
    if state == "other":
        return (f"what answers on port {port} cannot show your service token, so it was not given it: another account's "
                f"program, or a litwik service started with another LITWIK_HOME (yours is in {path()}). Start yours "
                "with `litwik service`, on another port if this one is taken (then: litwik open --port N)")
    if state == "refused":
        return f"the service on port {port} refused the token in {path()}: its token changed just now; try again"
    return f"the service on port {port} answered {state}"


if __name__ == "__main__":
    sys.exit(main())

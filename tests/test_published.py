"""Tests for the published server's members: tokens stored only as their sha256, and the MembersOnly gate (lab
networks only, read-only framing, a known member's token, a limit on each member's requests at once).

Run:  litwik's Python:  python tests/test_published.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME, with the members file)
and one small wiki. The gate is driven by calling the ASGI app directly with a hand-built scope; no model is loaded and
nothing goes over the network. Exit code 0 when every check passes.
"""
from __future__ import annotations

import asyncio
import atexit
import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_published_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ["HF_HUB_OFFLINE"] = "1"
for var in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)

root = T / "wikis" / "a"
root.mkdir(parents=True)
(root / "wiki.toml").write_text(f'name = "a"\ntitle = "A"\n\n[kb]\ndir = "{(T / "kb" / "a").as_posix()}"\n', encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(root / "wiki.toml")

from litwik import members  # noqa: E402

RESULTS: list[tuple[bool, str]] = []
LAB = ["10.230.10.192/27"]
INSIDE = "10.230.10.200"


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def members_file(name: str) -> Path:
    folder = T / "files" / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "members.toml"


class Inner:
    """The app behind the gate: counts its calls and answers 200 (after `event` is set, when one is given)."""

    def __init__(self, event: asyncio.Event | None = None):
        self.calls = 0
        self.event = event
        self.members: list[str] = []

    async def __call__(self, scope, receive, send):
        self.calls += 1
        self.members.append(scope["state"]["member"])
        if self.event is not None:
            await self.event.wait()
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": b"{}"})


def scope(token: str | None, client: str = INSIDE, method: str = "GET", headers: list[tuple[bytes, bytes]] | None = None) -> dict:
    sent = list(headers or [])
    if token is not None:
        sent.append((b"authorization", b"Bearer " + token.encode("ascii")))
    return {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
            "path": "/api/wikis", "raw_path": b"/api/wikis", "query_string": b"", "root_path": "", "headers": sent,
            "client": (client, 40000), "server": ("10.230.10.193", 8765), "state": {}}


async def call(app, request: dict) -> int:
    """The status the app answers `request` with."""
    statuses: list[int] = []

    async def receive():
        return {"type": "http.request", "body": b"{}" if request["method"] == "POST" else b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            statuses.append(message["status"])

    await app(request, receive, send)
    return statuses[0] if statuses else -1


def test_member_token_stored_hashed() -> None:
    print("test_member_token_stored_hashed")
    t = members.add("ana")
    path = members.default_file()
    check(path == Path(os.environ["LITWIK_HOME"]) / "members.toml", "the members file is members.toml in litwik's own folder")
    text = path.read_text(encoding="utf-8")
    check(t not in text, "members.toml does not contain the token")
    check(hashlib.sha256(t.encode()).hexdigest() in text, "members.toml contains the token's sha256")
    check("[members.ana]" in text and "added = " in text, "the member is a [members.ana] table with the day added")
    check(members.who(t, path) == "ana", "who() finds ana by her token")
    if os.name == "posix":
        check((path.stat().st_mode & 0o777) == 0o600, "members.toml has mode 0600")
    check(not path.with_name("members.toml.lock").exists(), "the lock is dropped after the write")
    try:
        members.add("ana")
        check(False, "adding ana again is refused")
    except ValueError as exc:
        check(str(exc) == "member ana exists; remove it first", "adding ana again is refused with its message")
    for bad in ("Ana", "a", "9lives", "ana_b", "a" * 32, "bob\n"):
        try:
            members.add(bad, members_file("badnames"))
            check(False, f"the name {bad!r} is refused")
        except ValueError:
            check(True, f"the name {bad!r} is refused")
    lock = members_file("locked").with_name("members.toml.lock")
    lock.write_text("", encoding="utf-8")
    try:
        members.add("bob", lock.with_name("members.toml"))
        check(False, "a held lock refuses the write")
    except ValueError as exc:
        check(str(exc) == "members file is being changed; try again", "a held lock refuses the write with its message")
    check(not lock.with_name("members.toml").exists(), "a held lock leaves no members file written")
    check(not members_file("badnames").exists(), "a refused name leaves no members file written")


def test_revoked_token_refused() -> None:
    print("test_revoked_token_refused")
    path = members_file("revoked")
    t = members.add("ana", path)
    inner = Inner()
    app = members.MembersOnly(inner, LAB, path)
    check(asyncio.run(call(app, scope(t))) == 200, "ana's token from inside the lab network gets 200")
    check(inner.members == ["ana"], "the inner app sees the member's name in scope['state']")
    members.remove("ana", path)
    check(asyncio.run(call(app, scope(t))) == 401, "after remove('ana') the same request gets 401")
    check(inner.calls == 1, "the inner app is not called for the revoked token")
    try:
        members.remove("ana", path)
        check(False, "removing an unknown member is refused")
    except ValueError:
        check(True, "removing an unknown member is refused")


def test_outside_subnet_refused() -> None:
    print("test_outside_subnet_refused")
    path = members_file("outside")
    t = members.add("ana", path)
    inner = Inner()
    app = members.MembersOnly(inner, LAB, path)
    check(asyncio.run(call(app, scope(t, client="10.0.0.9"))) == 403, "a known token from 10.0.0.9 gets 403")
    request = scope(t)
    request["client"] = None
    check(asyncio.run(call(app, request)) == 403, "a request without a client address gets 403")
    check(asyncio.run(call(app, scope(t, client="not-an-address"))) == 403, "an unparsable client address gets 403")
    check(inner.calls == 0, "the inner app was called 0 times")


def test_bad_framing_refused() -> None:
    print("test_bad_framing_refused")
    path = members_file("framing")
    t = members.add("ana", path)
    inner = Inner()
    app = members.MembersOnly(inner, LAB, path)
    json_type = (b"content-type", b"application/json")
    check(asyncio.run(call(app, scope(t, method="POST", headers=[(b"content-length", b"-5"), json_type]))) == 400,
          "a POST with content-length: -5 gets 400")
    check(asyncio.run(call(app, scope(t, method="POST", headers=[(b"transfer-encoding", b"chunked"), json_type]))) == 411,
          "a POST with transfer-encoding: chunked gets 411")
    check(asyncio.run(call(app, scope(t, method="POST", headers=[json_type]))) == 411, "a POST without content-length gets 411")
    check(asyncio.run(call(app, scope(t, method="POST", headers=[(b"content-length", b"2"), (b"content-length", b"2"),
                                                                 json_type]))) == 400, "two content-lengths get 400")
    check(asyncio.run(call(app, scope(t, method="POST", headers=[(b"content-length", b"1000001"), json_type]))) == 413,
          "a body over 1_000_000 bytes gets 413")
    check(asyncio.run(call(app, scope(t, method="POST", headers=[(b"content-length", b"1" + b"0" * 5000), json_type]))) == 413,
          "a 5001-digit content-length gets 413")
    check(asyncio.run(call(app, scope(t, method="POST", headers=[(b"content-length", b"0" * 5000 + b"1000001"),
                                                                 json_type]))) == 413,
          "a zero-padded content-length over 1_000_000 gets 413")
    check(asyncio.run(call(app, scope(t, method="POST", headers=[(b"content-length", b"2"),
                                                                 (b"content-type", b"text/plain")]))) == 403,
          "a POST that is not application/json gets 403")
    check(asyncio.run(call(app, scope(t, method="PUT"))) == 405, "a PUT gets 405")
    check(inner.calls == 0, "the inner app was called 0 times")
    check(asyncio.run(call(app, scope(t, method="POST", headers=[(b"content-length", b"2"),
                                                                 (b"content-type", b"Application/JSON; charset=utf-8")]))) == 200,
          "a framed application/json POST with a known token gets 200")
    check(asyncio.run(call(app, scope(t, method="POST", headers=[(b"content-length", b"0" * 5000 + b"2"), json_type]))) == 200,
          "a zero-padded content-length of 2 gets 200")

    closed: list[dict] = []

    async def ws():
        async def receive():
            return {"type": "websocket.connect"}

        async def send(message):
            closed.append(message)

        await app({"type": "websocket", "client": (INSIDE, 1), "headers": [], "path": "/"}, receive, send)

    asyncio.run(ws())
    check(closed == [{"type": "websocket.close", "code": 1008}], "a websocket is closed with code 1008")


def test_broken_members_file_refuses_all() -> None:
    print("test_broken_members_file_refuses_all")
    path = members_file("broken")
    t = members.add("ana", path)
    path.write_text("not toml [", encoding="utf-8")
    inner = Inner()
    app = members.MembersOnly(inner, LAB, path)
    check(asyncio.run(call(app, scope(t))) == 401, "a request with ana's token gets 401")
    check(asyncio.run(call(app, scope("anything"))) == 401, "a request with any token gets 401")
    path.write_text('[members.ana]\nhash = "abc"\nadded = "2026-12-03"\n', encoding="utf-8")
    check(asyncio.run(call(app, scope(t))) == 401, "an entry without a 64-hex hash refuses everyone")
    good = hashlib.sha256(t.encode()).hexdigest()
    path.write_text(f'[members.ana]\nhash = "{good}"\n\n[members.bob]\nhash = "{"0" * 64}\\n"\n', encoding="utf-8")
    check(asyncio.run(call(app, scope(t))) == 401, "a hash of 64 hex digits and a newline refuses everyone")
    if os.name == "posix" and os.geteuid() != 0:
        sealed = members_file("sealed")
        members.add("ana", sealed)
        sealed.parent.chmod(0o000)
        try:
            check(asyncio.run(call(members.MembersOnly(inner, LAB, sealed), scope(t))) == 401,
                  "a members file in a folder this account cannot enter refuses everyone")
        finally:
            sealed.parent.chmod(0o700)
    missing = members.MembersOnly(inner, LAB, members_file("missing"))
    check(asyncio.run(call(missing, scope(t))) == 401, "a missing members file refuses everyone")
    check(inner.calls == 0, "the inner app was called 0 times")


def test_concurrency_limit() -> None:
    print("test_concurrency_limit")
    path = members_file("limit")
    t = members.add("ana", path)

    async def run() -> tuple[int, int, int, int]:
        event = asyncio.Event()
        inner = Inner(event)
        app = members.MembersOnly(inner, LAB, path, limit=2)
        first = asyncio.create_task(call(app, scope(t)))
        second = asyncio.create_task(call(app, scope(t)))
        while inner.calls < 2:
            await asyncio.sleep(0.01)
        third = await call(app, scope(t))
        event.set()
        one, two = await first, await second
        after = await call(app, scope(t))
        return third, one, two, after

    third, one, two, after = asyncio.run(run())
    check(third == 429, "the third request at once gets 429")
    check(one == 200 and two == 200, "after the event is set, the first two return 200")
    check(after == 200, "the in-flight count drops: a later request gets 200")


if __name__ == "__main__":
    test_member_token_stored_hashed()
    test_revoked_token_refused()
    test_outside_subnet_refused()
    test_bad_framing_refused()
    test_broken_members_file_refuses_all()
    test_concurrency_limit()
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)

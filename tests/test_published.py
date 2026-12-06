"""Tests for the published server: its members' tokens stored only as their sha256, the MembersOnly gate (lab
networks only, read-only framing, a known member's token, a limit on each member's requests at once), and published
mode (`litwik serve`): read routes only, no paths in its answers, every read tool, bounded tool arguments, and the
usage log of every member tool call (usage.py; `litwik service` logs nothing) and its dashboard route (no query text).

Run:  litwik's Python:  python tests/test_published.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME, with the members file)
and small wikis. The gate is driven by calling the ASGI app directly with a hand-built scope. A published service runs
in a thread of this process (uvicorn.Server on a free port of 127.0.0.1) on a release made with release.publish; the
search is a stand-in and no model is loaded. Exit code 0 when every check passes.
"""
from __future__ import annotations

import asyncio
import atexit
import contextlib
import hashlib
import io
import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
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
for var in ("LITWIK_KB_DIR", "LITWIK_DB", "HF_HOME"):
    os.environ.pop(var, None)

root = T / "wikis" / "a"
root.mkdir(parents=True)
(root / "wiki.toml").write_text(f'name = "a"\ntitle = "A"\n\n[kb]\ndir = "{(T / "kb" / "a").as_posix()}"\n', encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(root / "wiki.toml")

import uvicorn  # noqa: E402

from litwik import build, common, config, facets, members, release, search, service, servicetoken  # noqa: E402
from litwik.kb import Kb  # noqa: E402

# No model is loaded: the warm-up's loaders do nothing, and Kb.search is a stand-in that records the k it is given.
search.embedder = lambda name: None
search.reranker = lambda name: None
SEARCHED: list = []


def _search(self, query, **options):
    SEARCHED.append(options.get("k"))
    return []


Kb.search = _search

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
    check(members.MembersOnly(Inner(asyncio.Event()), LAB, path).limit == 8,
          "the default is 8 in flight: a held MCP stream leaves room for the Library's parallel reads")


# ------------------------------------------------------------------ published mode (`litwik serve`)
def released() -> tuple["config.Wiki", str]:
    """A builder wiki `pub` (one paper smith-2020, one passage, one wiki page), released into T/rel; returns the
    published wiki and the release id."""
    source = T / "wikis" / "pub"
    (source / "wiki" / "sources").mkdir(parents=True)
    (source / "wiki.toml").write_text(f'name = "pub"\ntitle = "Pub"\n\n[kb]\ndir = "{(T / "kb" / "pub").as_posix()}"\n',
                                      encoding="utf-8")
    db = T / "kb" / "pub" / "pub.sqlite"
    db.parent.mkdir(parents=True)
    conn = common.connect(db)
    conn.executescript(build.SCHEMA)
    conn.executescript(facets.DDL)
    conn.commit()
    conn.close()
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO papers (citekey, title) VALUES ('smith-2020', 'A paper')")
    conn.execute("INSERT INTO passages (pid, citekey, kind, text) VALUES ('smith-2020#p1', 'smith-2020', 'body', 'a passage')")
    conn.commit()
    conn.close()
    (source / "wiki" / "sources" / "smith-2020.md").write_text("---\ntitle: Smith 2020\n---\n# Smith 2020\n", encoding="utf-8")
    to = T / "rel"
    release.publish(config.load(source / "wiki.toml"), to)
    rid = release.current(to)
    return config.load(to / "releases" / str(rid) / "wiki.toml"), str(rid)


PUBLISHED: list = []  # (wiki, release id, member token), made once


def published() -> tuple["config.Wiki", str, str]:
    if not PUBLISHED:
        wiki, rid = released()
        PUBLISHED.append((wiki, rid, members.add("ana", members_file("served"))))
    return PUBLISHED[0]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve(local: bool = False, usage_file: Path | None = None):
    """The published wiki served on a free port in a thread (local: as `litwik service` serves it); returns
    (port, server, thread) once it answers. `usage_file`: where the published server logs its tool calls (a test's
    own, so that earlier tests' rows are not counted); by default one under T that no test reads."""
    wiki, rid, token = published()
    port = free_port()
    if usage_file is None and not local:
        usage_file = T / "usage" / f"other-{port}" / "usage.sqlite"
    app = (service.create_app({"pub": wiki}, port) if local else
           service.create_app({"pub": wiki}, port, published=rid, networks=["127.0.0.0/8"], members_file=members_file("served"),
                              usage_file=usage_file))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=5))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 60
    while time.time() < deadline and request(port, "GET", "/api/health", local=local)[0] != 200:
        time.sleep(0.2)
    return port, server, thread


def stopped(server, thread) -> None:
    server.should_exit = True
    thread.join(20)


def request(port: int, method: str, path: str, body: dict | None = None, local: bool = False) -> tuple[int, str]:
    """(status, body text) of one request: with the member's token, or (local) the service token."""
    headers = {"Content-Type": "application/json"}
    if local:
        headers |= {"X-Litwik": "1", **servicetoken.header()}
    else:
        headers["Authorization"] = f"Bearer {published()[2]}"
    data = json.dumps(body if body is not None else {}).encode("utf-8") if method == "POST" else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except OSError as exc:
        return -1, str(exc)


def test_published_routes_read_only() -> None:
    print("test_published_routes_read_only")
    port, server, thread = serve()
    try:
        for method, path in (("POST", "/api/wikis/pub/documents"), ("GET", "/api/wikis/pub/builder"),
                             ("POST", "/api/service/stop"), ("POST", "/api/wikis/pub/agent/sessions")):
            status, text = request(port, method, path)
            check(status == 404, f"{method} {path} gets 404 ({status}, {text[:120]})")
        status, text = request(port, "GET", "/api/wikis/pub/pages")
        check(status == 200 and "smith-2020" in text, f"GET /api/wikis/pub/pages gets 200 ({status}, {text[:120]})")
    finally:
        stopped(server, thread)


def test_health_has_no_paths() -> None:
    print("test_health_has_no_paths")
    rid = published()[1]
    port, server, thread = serve()
    try:
        status, health = request(port, "GET", "/api/health")
        check(status == 200, f"/api/health gets 200 ({status})")
        check(str(T) not in health, f"/api/health holds no path of the temp folder ({health[:300]})")
        status, listed = request(port, "GET", "/api/wikis")
        check(status == 200, f"/api/wikis gets 200 ({status})")
        check(str(T) not in listed, f"/api/wikis holds no path of the temp folder ({listed[:300]})")
        got = json.loads(health)
        check(got.get("release") == rid and "folders" not in got, f"health names the release {rid} and no folders ({got})")
        wikis = json.loads(listed)
        check(wikis and wikis[0].get("published") is True and "folder" not in wikis[0] and "documents_dir" not in wikis[0],
              f"the wiki is described as published, without folder or documents_dir ({wikis})")
    finally:
        stopped(server, thread)


def test_tool_call_all_read_tools() -> None:
    print("test_tool_call_all_read_tools")
    port, server, thread = serve()
    try:
        status, text = request(port, "POST", "/api/wikis/pub/tools/get_paper", {"citekey": "smith-2020"})
        check(status == 200 and "A paper" in text, f"published: tools/get_paper gets 200 ({status}, {text[:160]})")
        status, text = request(port, "POST", "/api/wikis/pub/tools/secret_tool", {})
        check(status == 404, f"published: tools/secret_tool gets 404 ({status})")
    finally:
        stopped(server, thread)
    port, server, thread = serve(local=True)
    try:
        status, text = request(port, "POST", "/api/wikis/pub/tools/get_paper", {"citekey": "smith-2020"}, local=True)
        check(status == 404, f"local: tools/get_paper gets 404 ({status}, {text[:160]})")
        status, text = request(port, "POST", "/api/wikis/pub/tools/secret_tool", {}, local=True)
        check(status == 404, f"local: tools/secret_tool gets 404 ({status})")
    finally:
        stopped(server, thread)


def test_k_clamped() -> None:
    print("test_k_clamped")
    port, server, thread = serve()
    try:
        SEARCHED.clear()
        status, text = request(port, "POST", "/api/wikis/pub/tools/search_literature", {"query": "x", "k": 10000})
        check(status == 200 and SEARCHED == [50], f"k 10000 is searched as 50 ({status}, {SEARCHED})")
        SEARCHED.clear()
        status, text = request(port, "POST", "/api/wikis/pub/tools/search_literature", {"query": "x", "k": "many"})
        check(status == 400 and "bad arguments for search_literature" in text and not SEARCHED,
              f'k "many" gets 400 and searches nothing ({status}, {text[:160]})')
    finally:
        stopped(server, thread)


def test_serve_needs_allow() -> None:
    print("test_serve_needs_allow")
    code = None
    try:
        service.serve_main(["--release", str(T / "rel")])
    except SystemExit as exc:
        code = exc.code
    check(code == 2, f"serve without --allow exits 2 ({code})")


def test_serve_idle() -> None:
    """litwik serve lets the models go when idle, like litwik service: the default wait, or --idle MINUTES."""
    print("test_serve_idle")
    ran: list = []
    real_run = uvicorn.Server.run
    uvicorn.Server.run = lambda self, *a, **k: ran.append(self)
    try:
        default = search.IDLE_MINUTES
        code = service.serve_main(["--release", str(T / "rel"), "--allow", LAB[0], "--port", "0"])
        check(code == 0 and ran and search.IDLE_MINUTES == default == 3,
              f"serve keeps the default idle wait of 3 minutes ({code}, {search.IDLE_MINUTES})")
        code = service.serve_main(["--release", str(T / "rel"), "--allow", LAB[0], "--port", "0", "--idle", "1.5"])
        check(code == 0 and search.IDLE_MINUTES == 1.5, f"serve --idle 1.5 sets the wait ({search.IDLE_MINUTES})")
    finally:
        uvicorn.Server.run = real_run
        search.IDLE_MINUTES = default


# ------------------------------------------------------------------ the usage log (usage.py)
def usage_rows(path: Path) -> list[dict]:
    """Every row of the usage file's calls table (none when the file is missing)."""
    if not path.exists():
        return []
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM calls ORDER BY id")]
    finally:
        conn.close()


def unwritable() -> Path:
    """A usage file inside a missing, unwritable folder: under /proc on POSIX; on Windows (where /proc is an ordinary
    rooted path) a folder whose name is taken by a regular file in the test folder."""
    if os.name != "nt":
        return Path("/proc/litwik-no/usage.sqlite")
    blocker = T / "usage" / "not_a_folder"
    blocker.parent.mkdir(parents=True, exist_ok=True)
    blocker.write_text("")
    return blocker / "usage.sqlite"


def test_tool_call_logged() -> None:
    print("test_tool_call_logged")
    path = T / "usage" / "tool_call" / "usage.sqlite"
    port, server, thread = serve(usage_file=path)
    try:
        status, text = request(port, "POST", "/api/wikis/pub/tools/get_paper", {"citekey": "smith-2020"})
        check(status == 200 and "A paper" in text, f"tools/get_paper gets 200 ({status}, {text[:120]})")
    finally:
        stopped(server, thread)
    rows = usage_rows(path)
    check(len(rows) == 1, f"one calls row ({len(rows)})")
    row = rows[0] if rows else {}
    check(row.get("member") == "ana" and row.get("via") == "api" and row.get("tool") == "get_paper" and row.get("status") == 200,
          f"the row is ana, api, get_paper, 200 ({ {k: row.get(k) for k in ('member', 'via', 'tool', 'status')} })")
    check(row.get("wiki") == "pub" and row.get("release") == published()[1], f"the row names the wiki and the release ({row.get('wiki')}, {row.get('release')})")
    check(json.loads(row.get("arguments") or "null") == {"citekey": "smith-2020"}, f"the row holds the arguments sent ({row.get('arguments')})")


async def mcp_call(port: int, tool: str, arguments: dict):
    """One tool call to the published server's /mcp/pub/, with ana's token."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    headers = {"Authorization": f"Bearer {published()[2]}"}
    async with create_mcp_http_client(headers=headers) as client, \
            streamable_http_client(f"http://127.0.0.1:{port}/mcp/pub/", http_client=client) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            return await session.call_tool(tool, arguments)


def test_mcp_call_logged_with_member() -> None:
    print("test_mcp_call_logged_with_member")
    path = T / "usage" / "mcp_call" / "usage.sqlite"
    port, server, thread = serve(usage_file=path)
    try:
        got = asyncio.run(mcp_call(port, "get_paper", {"citekey": "smith-2020"}))
        check(not got.is_error and "A paper" in got.content[0].text, f"MCP get_paper answers ({got.content[:1]})")
    finally:
        stopped(server, thread)
    rows = usage_rows(path)
    check(len(rows) == 1, f"one calls row ({len(rows)})")
    row = rows[0] if rows else {}
    check(row.get("member") == "ana" and row.get("via") == "mcp" and row.get("tool") == "get_paper" and row.get("status") == 200,
          f"the row is ana, mcp, get_paper, 200 ({ {k: row.get(k) for k in ('member', 'via', 'tool', 'status')} })")
    check(json.loads(row.get("arguments") or "null") == {"citekey": "smith-2020"}, f"the row holds the arguments ({row.get('arguments')})")
    from litwik import server as server_mod
    logged = asyncio.run(server_mod.make_server(published()[0], log=lambda **kw: None).list_tools())
    plain = asyncio.run(server_mod.make_server(published()[0]).list_tools())
    check([(t.name, t.description, t.input_schema, t.output_schema) for t in logged] ==
          [(t.name, t.description, t.input_schema, t.output_schema) for t in plain],
          "a logged server publishes the same tools, descriptions and schemas (no ctx in them)")


def test_log_failure_keeps_answer() -> None:
    print("test_log_failure_keeps_answer")
    err = io.StringIO()
    port, server, thread = serve(usage_file=unwritable())
    try:
        with contextlib.redirect_stderr(err):
            status, text = request(port, "POST", "/api/wikis/pub/tools/get_paper", {"citekey": "smith-2020"})
    finally:
        stopped(server, thread)
    check(status == 200 and "A paper" in text, f"tools/get_paper still gets 200 with the paper ({status}, {text[:120]})")
    check("litwik usage: not logged:" in err.getvalue(), f"stderr holds 'litwik usage: not logged:' ({err.getvalue()[:200]!r})")


def test_local_service_logs_nothing() -> None:
    print("test_local_service_logs_nothing")
    home = T / "usage" / "local_home"
    home.mkdir(parents=True)
    was = os.environ["LITWIK_HOME"]
    os.environ["LITWIK_HOME"] = str(home)
    try:
        port, server, thread = serve(local=True)
        try:
            status, text = request(port, "GET", "/api/wikis/pub/pages", local=True)
            check(status == 200, f"local: GET /api/wikis/pub/pages gets 200 ({status}, {text[:120]})")
        finally:
            stopped(server, thread)
        check(not (home / "usage.sqlite").exists(), f"no usage.sqlite in {home}")
    finally:
        os.environ["LITWIK_HOME"] = was


def test_dashboard_has_no_query_text() -> None:
    print("test_dashboard_has_no_query_text")
    path = T / "usage" / "dashboard_text" / "usage.sqlite"
    port, server, thread = serve(usage_file=path)
    try:
        status, text = request(port, "POST", "/api/wikis/pub/tools/search_works", {"query": "zebra-finch-unique-words"})
        check(status in (200, 400, 500, 503), f"tools/search_works answers ({status}, {text[:120]})")
        status, text = request(port, "GET", "/api/wikis/pub/usage")
        missing, _ = request(port, "GET", "/api/wikis/nope/usage")
    finally:
        stopped(server, thread)
    check(status == 200, f"GET /api/wikis/pub/usage gets 200 ({status}, {text[:160]})")
    got = json.loads(text) if status == 200 else {}
    check(got.get("requests") == 1, f"requests is 1 ({got.get('requests')})")
    check(got.get("leaderboard") == [{"member": "ana", "requests": 1}], f"the leaderboard is ana with 1 ({got.get('leaderboard')})")
    check(got.get("members") == 1 and got.get("tools") == [{"tool": "search_works", "calls": 1}],
          f"1 member and search_works 1 call ({got.get('members')}, {got.get('tools')})")
    days = got.get("days") or []
    check(len(days) == 14 and days[-1] == {"day": time.strftime("%Y-%m-%d"), "requests": 1},
          f"14 days, oldest first, today last with 1 request ({days[-1:] if days else days})")
    check("zebra-finch-unique-words" not in text, "the body holds no query text")
    check(missing == 404, f"an unknown wiki's usage gets 404 ({missing})")


def test_dashboard_drops_ingested() -> None:
    print("test_dashboard_drops_ingested")
    from litwik import usage as usage_mod
    from litwik import works as works_mod
    path = T / "usage" / "dashboard_ingested" / "usage.sqlite"
    log = usage_mod.Usage(path)
    for member in ("ana", "bo"):
        log.record(member=member, wiki="pub", release="r", via="api", tool="search_works", arguments={"query": "q"},
                   status=200, ms=1, result=[{"id": "W1", "title": "One", "stage": "scope"},
                                             {"id": "W2", "title": "Two", "stage": "fulltext"}])
    log.record(member="cy", wiki="other", release="r", via="api", tool="get_work", arguments={"id": "W3"},
               status=200, ms=1, result={"id": "W3", "title": "Three", "stage": "scope"})
    stages = {"W1": "scope", "W2": "wiki"}
    real_get = works_mod.Works.get
    works_mod.Works.get = lambda self, key: {"id": key, "stage": stages[key]} if key in stages else None
    port, server, thread = serve(usage_file=path)
    try:
        status, text = request(port, "GET", "/api/wikis/pub/usage")
    finally:
        stopped(server, thread)
        works_mod.Works.get = real_get
    got = json.loads(text) if status == 200 else {}
    check(status == 200, f"GET /api/wikis/pub/usage gets 200 ({status}, {text[:160]})")
    check([w.get("id") for w in got.get("works", [])] == ["W1"], f"works ids are ['W1'] ({got.get('works')})")
    check(got.get("works", [{}])[0] == {"id": "W1", "title": "One", "stage": "scope", "hits": 2, "members": 2},
          f"W1 has its title, stage, hits and members ({got.get('works')})")
    check(got.get("requests") == 2 and got.get("leaderboard") == [{"member": "ana", "requests": 1}, {"member": "bo", "requests": 1}],
          f"only the pub wiki's calls are counted, members by requests then name ({got.get('requests')}, {got.get('leaderboard')})")
    empty = usage_mod.Usage(T / "usage" / "none" / "usage.sqlite").dashboard("pub", lambda key: False, days=3)
    check(len(empty["days"]) == 3 and all(d["requests"] == 0 for d in empty["days"])
          and {k: empty[k] for k in ("requests", "members", "tools", "works", "leaderboard")}
          == {"requests": 0, "members": 0, "tools": [], "works": [], "leaderboard": []},
          f"no usage file: zero-filled days, zero counts and empty lists ({empty})")


def test_usage_route_published_only() -> None:
    print("test_usage_route_published_only")
    port, server, thread = serve(local=True)
    try:
        status, text = request(port, "GET", "/api/wikis/pub/usage", local=True)
    finally:
        stopped(server, thread)
    check(status == 404, f"local: GET /api/wikis/pub/usage gets 404 ({status}, {text[:120]})")


if __name__ == "__main__":
    test_member_token_stored_hashed()
    test_revoked_token_refused()
    test_outside_subnet_refused()
    test_bad_framing_refused()
    test_broken_members_file_refuses_all()
    test_concurrency_limit()
    test_published_routes_read_only()
    test_health_has_no_paths()
    test_tool_call_all_read_tools()
    test_k_clamped()
    test_serve_needs_allow()
    test_serve_idle()
    test_tool_call_logged()
    test_mcp_call_logged_with_member()
    test_log_failure_keeps_answer()
    test_local_service_logs_nothing()
    test_dashboard_has_no_query_text()
    test_dashboard_drops_ingested()
    test_usage_route_published_only()
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)

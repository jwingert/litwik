"""Tests for `litwik connect` and the member's relay: a lab server's wiki saved as a remote (its token in a private file
only), the member's litwik relaying reads, ranges, search and MCP to the server and refusing writes, a revoked member
token kept apart from the local token, an offline server still listed, and the MCP entry that names no token.

Run:  litwik's Python:  python tests/test_remote.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), the member's litwik folder (LITWIK_HOME), a builder wiki
released with release.publish, and the member's own small wiki. Two services run in threads of this process
(uvicorn.Server on free ports of 127.0.0.1): the published server (create_app with published=, its members file
passed in) and the member's local service. No model is loaded. Exit code 0 when every check passes.
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_remote_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "member")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ["HF_HUB_OFFLINE"] = "1"
for var in ("LITWIK_KB_DIR", "LITWIK_DB", "HF_HOME"):
    os.environ.pop(var, None)


def make_wiki(name: str, title: str) -> Path:
    """A builder wiki `name` with an empty database (build.SCHEMA plus facets.DDL); returns its folder."""
    root = T / "wikis" / name
    (root / "wiki" / "sources").mkdir(parents=True)
    (root / "wiki.toml").write_text(f'name = "{name}"\ntitle = "{title}"\n\n[kb]\ndir = "{(T / "kb" / name).as_posix()}"\n',
                                    encoding="utf-8")
    return root


local_root = make_wiki("loc", "Loc")
other_root = make_wiki("a", "A")  # (a second local wiki of the member's service, for the switch test)
os.environ["LITWIK_WIKI"] = str(local_root / "wiki.toml")
(T / "member").mkdir()
WIKIS_TOML = T / "member" / "wikis.toml"
WIKIS_TOML.write_text(f'[wikis]\nloc = "{(local_root / "wiki.toml").as_posix()}"\n', encoding="utf-8")

import uvicorn  # noqa: E402

from litwik import build, common, config, facets, members, release, remote, search, service, servicetoken, writerkb  # noqa: E402
from litwik.kb import Kb  # noqa: E402

search.embedder = lambda name: None
search.reranker = lambda name: None
Kb.search = lambda self, query, **options: []
writerkb.coverage = lambda statement, passages, *a, **k: [0.9 for _ in passages]  # no model

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def with_database(root: Path, name: str) -> None:
    db = T / "kb" / name / f"{name}.sqlite"
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = common.connect(db)
    conn.executescript(build.SCHEMA)
    conn.executescript(facets.DDL)
    conn.commit()
    conn.close()


with_database(local_root, "loc")
with_database(other_root, "a")

# the server's wiki: one paper smith-2020 with a PDF, one page a.md, released into T/rel
source = make_wiki("ac", "AC wiki")
with_database(source, "ac")
conn = sqlite3.connect(T / "kb" / "ac" / "ac.sqlite")
conn.execute("INSERT INTO papers (citekey, title, cite) VALUES ('smith-2020', 'A paper', 'Smith et al. 2020')")
conn.execute("INSERT INTO passages (pid, citekey, kind, text) VALUES ('smith-2020#p1', 'smith-2020', 'body', 'a passage')")
conn.execute("INSERT INTO passages (pid, citekey, kind, label, text, image) VALUES ('smith-2020#fig1', 'smith-2020', 'figure', "
             "'Figure 1', 'Figure 1. A figure.', 'smith-fig1.png')")
conn.commit()
conn.close()


def one_pixel_png() -> bytes:
    """A 1x1 PNG, made here (no image library)."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))


PNG = one_pixel_png()
(source / "raw" / "assets").mkdir(parents=True)
(source / "raw" / "assets" / "smith-fig1.png").write_bytes(PNG)
(source / "wiki" / "sources" / "smith-2020.md").write_text("---\ntitle: Smith 2020\n---\n# Smith 2020\n", encoding="utf-8")
(source / "wiki" / "a.md").write_text("---\ntitle: A\n---\n# A\n\nPAGE-A-31\n", encoding="utf-8")
(source / "raw" / "papers").mkdir(parents=True)
(source / "raw" / "papers" / "smith-2020.pdf").write_bytes(b"%PDF-1.4\n" + b"0123456789" * 20)
release.publish(config.load(source / "wiki.toml"), T / "rel")
RID = str(release.current(T / "rel"))
PUBLISHED = config.load(T / "rel" / "releases" / RID / "wiki.toml")
MEMBERS = T / "server" / "members.toml"
TOKEN = members.add("ana", MEMBERS)
LOG: list[str] = []  # the paths the published server was asked for


class Logged:
    """The published server's request log: every path that reaches it."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            LOG.append(scope["path"])
        await self.app(scope, receive, send)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def started(app, port: int):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=5))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 60
    while time.time() < deadline and not server.started:
        time.sleep(0.1)
    return server, thread


SERVER_PORT = free_port()
USAGE = T / "server" / "usage.sqlite"
SERVER = started(Logged(service.create_app({"ac": PUBLISHED}, SERVER_PORT, published=RID, networks=["127.0.0.0/8"],
                                           members_file=MEMBERS, usage_file=USAGE)), SERVER_PORT)
URL = f"http://127.0.0.1:{SERVER_PORT}"
MEMBER_PORT = free_port()
MEMBER = started(service.create_app({"loc": config.load(local_root / "wiki.toml"), "a": config.load(other_root / "wiki.toml")},
                                    MEMBER_PORT), MEMBER_PORT)


def member(method: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, bytes, dict]:
    """(status, body, headers) of one request to the member's service, with its local token."""
    sent = {"X-Litwik": "1", "Content-Type": "application/json", **servicetoken.header(), **(headers or {})}
    data = json.dumps(body if body is not None else {}).encode("utf-8") if method == "POST" else None
    req = urllib.request.Request(f"http://127.0.0.1:{MEMBER_PORT}{path}", data=data, method=method, headers=sent)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def test_connect_saves_token_privately() -> None:
    print("test_connect_saves_token_privately")
    got = remote.connect(URL, "lab-ac", TOKEN)
    check(got == {"alias": "lab-ac", "url": URL, "wiki": "ac", "title": "AC wiki"}, f"connect returns the record ({got})")
    path = remote.token_file("lab-ac")
    check(path == config.home() / "keys" / "remote-lab-ac.txt", f"the token file is keys/remote-lab-ac.txt ({path})")
    check(path.read_text(encoding="utf-8") == TOKEN, "the token file holds the token")
    if os.name == "posix":
        check((path.stat().st_mode & 0o777) == 0o600, "the token file has mode 0600")
    text = WIKIS_TOML.read_text(encoding="utf-8")
    check(URL in text and TOKEN not in text, "wikis.toml holds the url and not the token")
    check(config.remotes() == {"lab-ac": {"url": URL, "wiki": "ac"}}, f"remotes() reads it back ({config.remotes()})")
    check("lab-ac" not in config.registry() and "loc" in config.registry(), "registry() still lists the local wikis only")
    check(not WIKIS_TOML.with_name("wikis.toml.lock").exists(), "the lock is dropped after the write")


def test_relay_reads_remote_page() -> None:
    print("test_relay_reads_remote_page")
    status, body, _ = member("GET", "/api/wikis/lab-ac/pages")
    slugs = [p.get("slug") for p in json.loads(body)] if status == 200 else []
    check(status == 200 and "a" in slugs, f"GET /api/wikis/lab-ac/pages gets 200 with page a ({status}, {body[:160]!r})")
    status, body, _ = member("GET", "/api/wikis/lab-ac/pages/a")
    check(status == 200 and b"PAGE-A-31" in body, f"GET /api/wikis/lab-ac/pages/a holds PAGE-A-31 ({status}, {body[:160]!r})")
    status, body, _ = member("POST", "/api/wikis/lab-ac/tools/get_paper", {"citekey": "smith-2020"})
    check(status == 200 and b"A paper" in body, f"POST tools/get_paper is relayed ({status}, {body[:160]!r})")
    status, body, _ = member("GET", "/api/wikis/lab-ac/pages?x=1")
    check(status == 200, f"a query string is kept ({status})")


def test_relay_refuses_writes() -> None:
    print("test_relay_refuses_writes")
    before = len(LOG)
    status, body, _ = member("PUT", "/api/wikis/lab-ac/pages/a")
    check(status == 403 and json.loads(body).get("error") == "a lab server wiki is read-only",
          f"PUT /api/wikis/lab-ac/pages/a gets 403 ({status}, {body[:160]!r})")
    status, body, _ = member("DELETE", "/api/wikis/lab-ac/pages/a")
    check(status == 403, f"DELETE /api/wikis/lab-ac/pages/a gets 403 ({status})")
    check(LOG[before:].count("/api/wikis/ac/documents") == 0 and len(LOG) == before,
          f"the server's log counts 0 requests for them ({LOG[before:]})")


def test_lab_documents_stay_local() -> None:
    """The writer's routes on a lab alias are served by the member's app: nothing of them reaches the server."""
    print("test_lab_documents_stay_local")
    before = len(LOG)
    folder = config.documents_root() / "lab-notes"
    try:
        status, body, _ = member("POST", "/api/wikis/lab-ac/documents", {"title": "Lab notes"})
        made = json.loads(body) if status == 200 else {}
        check(status == 200 and made.get("id") == "lab-notes",
              f"POST /api/wikis/lab-ac/documents makes lab-notes ({status}, {body[:160]!r})")
        status, body, _ = member("GET", "/api/wikis/lab-ac/documents/lab-notes")
        check(status == 200, f"GET /api/wikis/lab-ac/documents/lab-notes gets 200 ({status}, {body[:160]!r})")
        status, body, _ = member("POST", "/api/wikis/lab-ac/documents/lab-notes/cite", {"citekey": "smith-2020"})
        got = json.loads(body) if status == 200 else {}
        check(status == 200 and got.get("key") == "smith-2020", f"cite smith-2020 gives the key smith-2020 ({status}, {body[:160]!r})")
        sent = [p for p in LOG[before:] if "/documents" in p]
        check(sent == [], f"the server's log gains 0 paths containing /documents ({sent})")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_copier_uses_lab_exporter() -> None:
    """A switched-on document of a lab alias has its copy built by the alias's LabDocuments, not the first served wiki's."""
    print("test_copier_uses_lab_exporter")
    from litwik import docxcopy, documents

    docs_loc = documents.Documents(LOC_WIKI)
    spy = lab_documents()
    calls = {"spy": 0, "loc": 0}

    def spy_export(doc, *args, **kwargs):
        calls["spy"] += 1
        return {"warnings": []}

    def loc_export(doc, *args, **kwargs):
        calls["loc"] += 1
        return {"warnings": []}

    spy.export, docs_loc.export = spy_export, loc_export
    asked: list[str] = []

    def spy_lookup(name):
        asked.append(name)
        return spy if name == "lab-ac" else None

    doc = docs_loc.create("Lab copy")["id"]
    folder = config.documents_root() / doc
    try:
        meta = json.loads((folder / "document.json").read_text(encoding="utf-8"))
        (folder / "document.json").write_text(json.dumps(meta | {"wiki": "lab-ac", "docx_copy": True}), encoding="utf-8")
        docxcopy.Copier({"loc": docs_loc}, lookup=spy_lookup).look(time.time() + 3600)
        check(calls == {"spy": 1, "loc": 0}, f"the spy's export runs 1 time and loc's 0 times ({calls}, asked {asked})")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        docxcopy.ERRORS.pop(str(folder), None)
        docxcopy.WARNINGS.pop(str(folder), None)


def test_relay_passes_range() -> None:
    print("test_relay_passes_range")
    status, body, headers = member("GET", "/api/wikis/lab-ac/papers/smith-2020/pdf", headers={"Range": "bytes=0-9"})
    check(status == 206 and len(body) == 10, f"a range of 10 bytes gets 206 and 10 bytes ({status}, {len(body)})")
    check(body == b"%PDF-1.4\n0", f"the bytes are the PDF's first ten ({body!r})")
    check({k.lower(): v for k, v in headers.items()}.get("content-range", "").startswith("bytes 0-9/"),
          f"the content-range comes back ({headers})")


def test_mcp_entry_has_no_token() -> None:
    print("test_mcp_entry_has_no_token")
    entry = remote.mcp_entry("lab-ac")
    text = json.dumps(entry)
    check(TOKEN not in text and "LITWIK_LAB_AC_TOKEN" in text, f"the entry names LITWIK_LAB_AC_TOKEN, not the token ({text})")
    check(entry["mcpServers"]["lab-ac"]["url"] == f"{URL}/mcp/ac/", f"the entry's url is the server's MCP ({text})")


MCP_LAB_AC = {"mcpServers": {"lab-ac": {"type": "http", "url": f"{URL}/mcp/ac/",
                                        "headers": {"Authorization": "Bearer ${LITWIK_LAB_AC_TOKEN}"}}}}


def test_get_remotes_lists() -> None:
    print("test_get_remotes_lists")
    status, body, _ = member("GET", "/api/remotes")
    got = json.loads(body) if status == 200 else {}
    listed = got.get("remotes", [])
    check(status == 200 and [r.get("alias") for r in listed] == ["lab-ac"], f"GET /api/remotes lists lab-ac ({status}, {body[:200]!r})")
    entry = listed[0] if listed else {}
    check(entry.get("url") == URL and entry.get("wiki") == "ac", f"its url and wiki are the saved ones ({entry})")
    check(entry.get("mcp") == MCP_LAB_AC, f"its mcp is the .mcp.json entry naming LITWIK_LAB_AC_TOKEN ({entry.get('mcp')})")
    check(entry.get("export") == remote.export_line("lab-ac"), f"its export is export_line('lab-ac') ({entry.get('export')})")
    check(TOKEN.encode() not in body, "the token is not in the answer")


def test_remote_route_shapes() -> None:
    print("test_remote_route_shapes")
    for method, path, code in (("GET", "/api/remotes/lab-ac", 405), ("DELETE", "/api/remotes", 405),
                               ("GET", "/api/remotes/lab-ac/x", 404), ("DELETE", "/api/remotes/Bad..x", 404)):
        status, body, _ = member(method, path)
        want = "method not allowed" if code == 405 else "no such route"
        check(status == code and json.loads(body) == {"error": want}, f"{method} {path} gets {code} ({status}, {body[:160]!r})")
    check("lab-ac" in config.remotes(), "lab-ac is still connected")


def test_delete_remote() -> None:
    print("test_delete_remote")
    status, body, _ = member("DELETE", "/api/remotes/lab-ac")
    check(status == 200 and json.loads(body) == {"disconnected": "lab-ac"}, f"DELETE /api/remotes/lab-ac gets 200 ({status}, {body[:160]!r})")
    check(config.remotes() == {} and not remote.token_file("lab-ac").exists(), f"config.remotes() is empty ({config.remotes()})")
    status, body, _ = member("DELETE", "/api/remotes/lab-ac")
    check(status == 404 and json.loads(body) == {"error": "no lab server wiki lab-ac"}, f"again it gets 404 ({status}, {body[:160]!r})")


def test_post_remote_hides_token() -> None:
    print("test_post_remote_hides_token")
    import contextlib
    import io
    import logging

    captured = io.StringIO()
    handler = logging.StreamHandler(captured)
    handler.setLevel(logging.DEBUG)
    loggers = [logging.getLogger(name) for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "httpcore")]
    levels = [lg.level for lg in loggers]
    for lg in loggers:
        lg.addHandler(handler)
        lg.setLevel(logging.DEBUG)
    try:
        with contextlib.redirect_stderr(captured), contextlib.redirect_stdout(captured):
            before = len(LOG)
            status, body, _ = member("POST", "/api/remotes", {"url": URL, "alias": "lab-ac", "token": TOKEN})
    finally:
        for lg, level in zip(loggers, levels):
            lg.removeHandler(handler)
            lg.setLevel(level)
    got = json.loads(body) if status == 200 else {}
    check(status == 200 and got.get("title") == "AC wiki" and got.get("alias") == "lab-ac" and got.get("wiki") == "ac",
          f"POST /api/remotes connects lab-ac ({status}, {body[:200]!r})")
    check(got.get("mcp") == MCP_LAB_AC and got.get("export") == remote.export_line("lab-ac"), f"its mcp and export come back ({got})")
    check(TOKEN.encode() not in body, "the token is not in the answer")
    log = captured.getvalue() + "\n".join(LOG[before:])
    check(TOKEN not in log, f"the token is not in the captured log ({len(log)} characters)")
    check(remote.token_file("lab-ac").read_text(encoding="utf-8") == TOKEN, "the token is in its file")

    real = remote.connect

    def refusing(url, alias, token, wiki=None):
        raise ValueError(f"refused {token}")

    remote.connect = refusing
    try:
        status, body, _ = member("POST", "/api/remotes", {"url": URL, "alias": "lab-zz", "token": TOKEN})
    finally:
        remote.connect = real
    check(status == 400 and json.loads(body) == {"error": "refused [token]"}, f"a refusal naming the token says [token] ({status}, {body[:160]!r})")


def test_post_remote_bad() -> None:
    print("test_post_remote_bad")
    try:
        remote.connect(URL, "lab-wrong", "wrong-token")
        expected = None
    except ValueError as exc:
        expected = str(exc)
    status, body, _ = member("POST", "/api/remotes", {"url": URL, "alias": "lab-wrong", "token": "wrong-token"})
    check(status == 400 and expected and json.loads(body) == {"error": expected}, f"a wrong token gets 400 with connect's message ({status}, {body[:160]!r})")
    for sent, want in (({"url": URL, "alias": "lab-x"}, "url, alias and token are needed"),
                       ({"url": URL, "alias": "lab-x", "token": "   "}, "url, alias and token are needed"),
                       ([1], "send a JSON object"),
                       ({"url": URL, "alias": "lab-x", "token": "t", "wiki": 3}, "wiki is a name"),
                       ({"url": URL, "alias": "lab-x", "token": "a b"}, "the token has characters a token cannot have")):
        status, body, _ = member("POST", "/api/remotes", sent)
        check(status == 400 and json.loads(body) == {"error": want}, f"{json.dumps(sent)} gets 400 {want} ({status}, {body[:160]!r})")
    req = urllib.request.Request(f"http://127.0.0.1:{MEMBER_PORT}/api/remotes", data=b"{not json", method="POST",
                                 headers={"X-Litwik": "1", "Content-Type": "application/json", **servicetoken.header()})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            status, body = r.status, r.read()
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read()
    check(status == 400 and json.loads(body) == {"error": "send a JSON object"}, f"a body that is not JSON gets 400 ({status}, {body[:160]!r})")
    check(set(config.remotes()) == {"lab-ac"}, f"only lab-ac is connected ({sorted(config.remotes())})")


def test_export_line_quotes() -> None:
    print("test_export_line_quotes")
    plain = remote.export_line("lab-ac")
    check(plain == f'export LITWIK_LAB_AC_TOKEN="$(cat {remote.token_file("lab-ac")})"',
          f"a path with no space is written as it is ({plain})")
    old = os.environ["LITWIK_HOME"]
    os.environ["LITWIK_HOME"] = str(T / "my home" / "litwik")
    try:
        line = remote.export_line("lab-ac")
        path = remote.token_file("lab-ac")
    finally:
        os.environ["LITWIK_HOME"] = old
    check(f"'{path}'" in line and line == f"export LITWIK_LAB_AC_TOKEN=\"$(cat '{path}')\"",
          f"a path under 'my home' is quoted with ' ({line})")
    os.environ["LITWIK_HOME"] = str(T / "user" / ".litwik")
    try:
        line = remote.export_line("lab-ac")
    finally:
        os.environ["LITWIK_HOME"] = old
    check(line == 'export LITWIK_LAB_AC_TOKEN="$(cat ~/.litwik/keys/remote-lab-ac.txt)"', f"a path under the home folder starts with ~ ({line})")


def test_remotes_first_run() -> None:
    print("test_remotes_first_run")
    status, body = first_run("GET", "/api/remotes")
    got = json.loads(body) if status == 200 else {}
    check(status == 200 and [r.get("alias") for r in got.get("remotes", [])] == ["lab-ac"],
          f"first-run GET /api/remotes answers 200 ({status}, {body[:200]!r})")


FIRST: list = []  # the first-run service of a member home with only a remote: (server, thread, port)


def first_run(method: str, path: str, body: dict | None = None) -> tuple[int, bytes]:
    """(status, body) of one request to the first-run service, with the fresh home's local token."""
    sent = {"X-Litwik": "1", "Content-Type": "application/json", **servicetoken.header()}
    data = json.dumps(body if body is not None else {}).encode("utf-8") if method == "POST" else None
    req = urllib.request.Request(f"http://127.0.0.1:{FIRST[2]}{path}", data=data, method=method, headers=sent)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def start_first_run() -> None:
    """A member home with only a remote (LITWIK_HOME switched to it), and the service main() starts there."""
    os.environ["LITWIK_HOME"] = str(T / "fresh")
    remote.connect(URL, "lab-ac", TOKEN)
    port = free_port()
    app = service.LocalOnly(remote.Relay(service.FirstRun(port, False)), port)  # as service.main builds it with no wiki
    FIRST.extend([*started(app, port), port])


def stop_first_run() -> None:
    if FIRST:
        FIRST[0].should_exit = True
        FIRST[1].join(20)
    os.environ["LITWIK_HOME"] = str(T / "member")


def test_first_run_lists_remote() -> None:
    print("test_first_run_lists_remote")
    check("wikis" not in tomllib.loads((T / "fresh" / "wikis.toml").read_text(encoding="utf-8")), "the fresh home has no local wiki")
    status, body = first_run("GET", "/api/wikis")
    listed = json.loads(body) if status == 200 else []
    entry = next((w for w in listed if w.get("name") == "lab-ac"), {})
    check(status == 200 and entry.get("remote") is True and len(listed) == 1,
          f"first-run /api/wikis lists lab-ac with remote True ({status}, {body[:200]!r})")


def test_first_run_relays() -> None:
    print("test_first_run_relays")
    status, body = first_run("GET", "/api/wikis/lab-ac/pages/a")
    check(status == 200 and b"PAGE-A-31" in body, f"first-run GET /api/wikis/lab-ac/pages/a holds PAGE-A-31 ({status}, {body[:160]!r})")


def test_first_run_agents() -> None:
    """A member with no wiki of this computer: Agents and the connections answer, and a chat opens on lab-ac."""
    print("test_first_run_agents")
    status, body = first_run("GET", "/api/agents")
    check(status == 200 and isinstance(json.loads(body), (list, dict)), f"first-run GET /api/agents answers ({status}, {body[:160]!r})")
    status, body = first_run("GET", "/api/connections?wiki=lab-ac")
    rows = json.loads(body).get("connections", []) if status == 200 else []
    ids = [r.get("id") for r in rows]
    check(status == 200 and "claude" in ids, f"first-run GET /api/connections lists the connections, Claude among them ({status}, {ids})")
    check(not any(str(i).startswith("openalex") for i in ids), f"and no service key of a wiki ({ids})")
    status, body = first_run("POST", "/api/wikis/lab-ac/agent/sessions", {"agent": "claude", "mode": "full"})
    got = json.loads(body) if body else {}
    check(status == 200 and got.get("id") and got.get("mode") == "edit",
          f"first-run opens a chat on lab-ac, asked for full: it may edit documents ({status}, {body[:200]!r})")
    FIRST_CHAT[:] = [got.get("id", "")]
    status, body = first_run("POST", f"/api/agent/sessions/{FIRST_CHAT[0]}/turn", {"text": "hi", "effort": "extreme"})
    check(status == 400 and b"effort" in body, f"a turn with an effort Claude Code does not take is refused ({status}, {body[:160]!r})")
    status, body = first_run("POST", "/api/wikis/nowhere/agent/sessions", {"agent": "claude"})
    check(status == 404, f"a chat on a wiki that is neither here nor connected is refused ({status}, {body[:160]!r})")
    status, body = first_run("GET", "/api/wikis/any/builder")
    check(status == 404 and b"no wiki yet" in body, f"the other routes still say there is no wiki yet ({status})")


FIRST_CHAT: list[str] = []


def test_first_run_lab_writer() -> None:
    """A member with no wiki of this computer writes on a lab alias; a name that is neither here nor connected is 404."""
    print("test_first_run_lab_writer")
    folder = config.documents_root() / "first-notes"
    try:
        status, body = first_run("POST", "/api/wikis/lab-ac/documents", {"title": "First notes"})
        check(status == 200 and json.loads(body).get("id") == "first-notes",
              f"first-run POST /api/wikis/lab-ac/documents makes first-notes ({status}, {body[:160]!r})")
        status, body = first_run("GET", "/api/wikis/nope/documents")
        check(status == 404 and json.loads(body).get("error") == "no wiki 'nope'",
              f"first-run /api/wikis/nope/documents gets 404 ({status}, {body[:160]!r})")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_take_over_after_relay() -> None:
    print("test_take_over_after_relay")
    status, body = first_run("POST", "/api/builder/wikis", {"name": "mine", "title": "Mine", "folder": str(T / "made" / "mine"),
                                                            "topic": "a wiki about auditory cortex recordings"})
    check(status == 200 and json.loads(body).get("name") == "mine", f"the first-run route makes the wiki mine ({status}, {body[:200]!r})")
    status, body = first_run("GET", "/api/wikis")
    names = [w.get("name") for w in json.loads(body)] if status == 200 else []
    check("mine" in names and "lab-ac" in names, f"/api/wikis lists mine and lab-ac after the take-over ({status}, {names})")
    entry = next((w for w in json.loads(body) if w.get("name") == "lab-ac"), {}) if status == 200 else {}
    check(entry.get("remote") is True, f"lab-ac is still marked remote ({entry})")
    status, body = first_run("GET", "/api/wikis/lab-ac/pages/a")
    check(status == 200 and b"PAGE-A-31" in body, f"lab-ac is still relayed after the take-over ({status})")
    if FIRST_CHAT and FIRST_CHAT[0]:
        status, body = first_run("DELETE", f"/api/agent/sessions/{FIRST_CHAT[0]}")
        check(status == 404, f"the chat held by the first-run service ended at the take-over ({status}, {body[:120]!r})")


def test_revoked_token_is_not_401() -> None:
    print("test_revoked_token_is_not_401")
    members.remove("ana", MEMBERS)
    status, body, _ = member("GET", "/api/wikis/lab-ac/pages")
    got = json.loads(body) if body else {}
    check(status == 403 and got.get("remote_auth") is True, f"a revoked member token gets 403 with remote_auth ({status}, {got})")


def test_alias_collision_refused() -> None:
    print("test_alias_collision_refused")
    before = WIKIS_TOML.read_bytes()
    for alias in ("loc", "lab-ac"):
        try:
            remote.connect(URL, alias, "x")
            check(False, f"the alias {alias} is refused")
        except ValueError as exc:
            check(True, f"the alias {alias} is refused ({exc})")
    check(WIKIS_TOML.read_bytes() == before, "wikis.toml is unchanged")


def test_local_name_taken_by_remote_refused() -> None:
    print("test_local_name_taken_by_remote_refused")
    from litwik import builder
    check("lab-ac" in config.remotes(), "lab-ac is connected")
    try:
        builder.create("lab-ac", "Lab AC", str(T / "made" / "lab-ac"), "a wiki about auditory cortex recordings")
        check(False, "builder.create with the name lab-ac is refused")
    except builder.BuilderError as exc:
        check(str(exc) == "a lab server wiki is already connected as 'lab-ac'" and exc.status == 409,
              f"builder.create with the name lab-ac is refused with 409 ({exc}, {exc.status})")
    other = make_wiki("regx", "Regx")
    try:
        builder.register(str(other), "lab-ac")
        check(False, "builder.register with the name lab-ac is refused")
    except builder.BuilderError as exc:
        check(str(exc) == "a lab server wiki is already connected as 'lab-ac'" and exc.status == 409,
              f"builder.register with the name lab-ac is refused with 409 ({exc}, {exc.status})")
    wikis = tomllib.loads(WIKIS_TOML.read_text(encoding="utf-8")).get("wikis", {})
    check("lab-ac" not in wikis, f"wikis.toml [wikis] has no lab-ac ({sorted(wikis)})")
    check(not (T / "made" / "lab-ac").exists(), "no wiki folder is made for lab-ac")


def test_bad_url_refused() -> None:
    print("test_bad_url_refused")
    for url in ("http://user@hyena:8766/x", "http://user@hyena:8766", "ftp://hyena", "http://hyena:8766/", "http://hyena:99999",
                "http://hyena?x=1", "http://"):
        try:
            remote.connect(url, "lab-b", "t")
            check(False, f"{url} is refused")
        except ValueError:
            check(True, f"{url} is refused")
    check(not remote.token_file("lab-b").exists(), "no token file exists for lab-b")
    try:
        remote.connect(URL, "Lab_B", "t")
        check(False, "the alias Lab_B is refused")
    except ValueError:
        check(True, "the alias Lab_B is refused")


def test_offline_server_listed() -> None:
    print("test_offline_server_listed")
    server, thread = SERVER
    server.should_exit = True
    thread.join(20)
    status, body, _ = member("GET", "/api/wikis")
    listed = json.loads(body) if status == 200 else []
    entry = next((w for w in listed if w.get("name") == "lab-ac"), {})
    check(status == 200 and any(w.get("name") == "loc" for w in listed), f"/api/wikis still lists the local wiki ({status})")
    check(entry.get("offline") is True and entry.get("works", {}).get("included") == 0 and entry.get("remote") is True,
          f"the lab-ac entry is offline with 0 works ({entry})")
    status, body, _ = member("GET", "/api/wikis/lab-ac/pages")
    check(status == 502, f"a read of an offline server gets 502 ({status}, {body[:160]!r})")


def test_disconnect() -> None:
    print("test_disconnect")
    remote.disconnect("lab-ac")
    check(config.remotes() == {} and not remote.token_file("lab-ac").exists(), "disconnect drops the table and the token file")
    check("[remotes" not in WIKIS_TOML.read_text(encoding="utf-8"), "no remotes table is left in wikis.toml")
    try:
        remote.disconnect("lab-ac")
        check(False, "an unknown alias is refused")
    except ValueError:
        check(True, "an unknown alias is refused")


def test_listed_while_online() -> None:
    print("test_listed_while_online")
    status, body, _ = member("GET", "/api/wikis")
    listed = json.loads(body) if status == 200 else []
    entry = next((w for w in listed if w.get("name") == "lab-ac"), {})
    check(entry.get("offline") is False and entry.get("read_only") is True and entry.get("server") == "127.0.0.1"
          and entry.get("title") == "AC wiki", f"/api/wikis lists lab-ac from the server ({entry})")


def test_mirror_has_pages_only() -> None:
    print("test_mirror_has_pages_only")
    root = make_wiki("mi", "Mirror wiki")
    with_database(root, "mi")
    conn = sqlite3.connect(T / "kb" / "mi" / "mi.sqlite")
    conn.execute("INSERT INTO papers (citekey, title) VALUES ('x', 'Paper x')")
    conn.commit()
    conn.close()
    (root / "wiki" / "a.md").write_text("# A\n\nMIRROR-A\n", encoding="utf-8")
    (root / "index.md").write_text("# Index\n", encoding="utf-8")
    (root / "raw" / "papers").mkdir(parents=True)
    (root / "raw" / "papers" / "x.pdf").write_bytes(b"%PDF-1.4\n" + b"x" * 50)
    (root / "wiki" / "sources").rmdir()
    release.publish(config.load(root / "wiki.toml"), T / "rel-mi")
    rid = str(release.current(T / "rel-mi"))
    folder = T / "rel-mi" / "releases" / rid
    check((folder / "wiki" / "a.md").is_file() and (folder / "index.md").is_file()
          and (folder / "raw" / "papers" / "x.pdf").is_file() and (folder / "kb").is_dir(),
          "the release holds wiki/a.md, index.md, raw/papers/x.pdf and kb/")
    port = free_port()
    server, thread = started(service.create_app({"mi": config.load(folder / "wiki.toml")}, port, published=rid,
                                                networks=["127.0.0.0/8"], members_file=MEMBERS), port)
    try:
        remote.connect(f"http://127.0.0.1:{port}", "lab-mi", TOKEN)
        placing: list[bool] = []
        real_place = remote._place

        def watched(archive, into, final):  # whether the release folder is held while it is placed
            placing.append(str(final) in remote._HELD)
            return real_place(archive, into, final)

        remote._place = watched
        try:
            got = remote.mirror("lab-mi")
        finally:
            remote._place = real_place
        check(placing == [True], f"the release folder is held before it is placed ({placing})")
        files = {p.relative_to(got.pages).as_posix() for p in got.pages.rglob("*") if p.is_file()}
        check(files == {"index.md", "wiki/a.md"}, f"the mirror holds exactly index.md and wiki/a.md ({sorted(files)})")
        check(got.pages == config.home() / "remotes" / "lab-mi" / rid and got.release == rid and got.alias == "lab-mi"
              and got.wiki == "mi" and got.title == "Mirror wiki", f"the context names the release folder ({got})")
        again = remote.mirror("lab-mi")
        check(again.pages == got.pages, "a second mirror of the same release uses the same folder")
        check(remote._HELD.get(str(got.pages)) == 2, f"each mirror returns its folder held ({remote._HELD})")
        remote.let_go(got.pages)
        remote.let_go(again.pages)
        check(str(got.pages) not in remote._HELD, "let go twice, the folder is held no more")
        with remote.httpx.Client(follow_redirects=False) as client:
            answer = client.get(f"http://127.0.0.1:{port}/api/wikis/mi/mirror", headers={"Authorization": f"Bearer {TOKEN}"})
        check(answer.status_code == 200 and "content-length" not in answer.headers
              and answer.headers.get("transfer-encoding") == "chunked" and answer.headers.get("x-litwik-release") == rid,
              f"the mirror route streams the archive ({answer.status_code}, {dict(answer.headers)})")
        check_cleanup_spares_held(got)
    finally:
        remote.disconnect("lab-mi")
        server.should_exit = True
        thread.join(20)


def check_cleanup_spares_held(current: remote.RemoteContext) -> None:
    """(called by test_mirror_has_pages_only while its server runs)"""
    print("  (cleanup spares held releases)")
    folder = current.pages.parent
    unheld, held = folder / "20200101-000000-aaaa", folder / "20200101-000000-bbbb"
    for old in (unheld, held):
        (old / "wiki").mkdir(parents=True)
        for n in range(3):
            (old / "wiki" / f"p{n}.md").write_text("# old\n", encoding="utf-8")
    remote._HELD[str(held)] = 1  # a chat of this service is in it
    real = remote.shutil.rmtree
    calls: list = []

    def half(path, *args, **kwargs):  # deletes one page, then fails, as a locked file would
        calls.append(path)
        next(Path(path).rglob("*.md")).unlink()
        raise OSError("locked")

    remote.shutil.rmtree = half
    try:
        got = remote.mirror("lab-mi")
    finally:
        remote.shutil.rmtree = real
    check(not unheld.exists(), "an unheld older release whose deletion failed is no release folder any more")
    check(calls and all(Path(c).name.startswith(".gone-") for c in calls), f"deletion runs only on retired folders ({calls})")
    check(held.is_dir() and len(list(held.rglob("*.md"))) == 3, "a held older release is left whole")
    check(remote._HELD.get(str(got.pages)) == 1, "the mirror returned is held")
    remote.let_go(got.pages)
    remote.let_go(held)
    got = remote.mirror("lab-mi")
    remote.let_go(got.pages)
    left = sorted(p.name for p in folder.iterdir())
    check(left == [current.release], f"a later mirror deletes the released hold and what was retired before ({left})")


def bad_archive() -> bytes:
    import io
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in (("wiki/ok.md", b"# ok\n"), ("../evil.md", b"evil\n")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_mirror_refuses_bad_archive() -> None:
    print("test_mirror_refuses_bad_archive")
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse, Response
    from starlette.routing import Route

    body = bad_archive()
    app = Starlette(routes=[
        Route("/api/wikis", lambda request: JSONResponse([{"name": "bad", "title": "Bad"}])),
        Route("/api/wikis/bad/mirror", lambda request: Response(body, media_type="application/gzip",
                                                                headers={"x-litwik-release": "20261202-120000-abcd"}))])
    port = free_port()
    server, thread = started(app, port)
    try:
        remote.connect(f"http://127.0.0.1:{port}", "lab-bad", "t")
        try:
            remote.mirror("lab-bad")
            check(False, "a tar with ../evil.md is refused")
        except ValueError as exc:
            check("../evil.md" in str(exc), f"a tar with ../evil.md is refused ({exc})")
        check(not [p for p in T.rglob("evil.md")], "no file named evil.md exists under T")
        folder = config.home() / "remotes" / "lab-bad"
        check(not folder.exists() or not any(folder.iterdir()), "no folder of the archive is left")
        check(str(folder / "20261202-120000-abcd") not in remote._HELD, f"a refused archive leaves no hold ({remote._HELD})")
    finally:
        remote.disconnect("lab-bad")
        server.should_exit = True
        thread.join(20)
    if os.name == "posix":  # (a colon is a plain file-name character there; release copies such a page as it is)
        import io
        import tarfile

        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo("wiki/topic: overview.md")
            info.size = 4
            tar.addfile(info, io.BytesIO(b"# t\n"))
        into = Path(tempfile.mkdtemp(dir=T))
        remote._extract(buf.getvalue(), into)
        check((into / "wiki" / "topic: overview.md").is_file(), "a page named with a colon is extracted")
    import io
    import tarfile

    buf = io.BytesIO()  # two members landing on one file, as wiki/A.md and wiki/a.md do where case is ignored
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for text in (b"# A\n", b"# a\n"):
            info = tarfile.TarInfo("wiki/a.md")
            info.size = len(text)
            tar.addfile(info, io.BytesIO(text))
    into = Path(tempfile.mkdtemp(dir=T))
    try:
        remote._extract(buf.getvalue(), into)
        check(False, "two pages landing on one file are refused")
    except ValueError:
        check(True, "two pages landing on one file are refused")


def test_remote_chat_modes() -> None:
    print("test_remote_chat_modes")
    import asyncio

    from litwik import agents

    async def run() -> None:
        chats = agents.Sessions({"loc": config.load(local_root / "wiki.toml")}, f"http://127.0.0.1:{MEMBER_PORT}")
        session = chats.open("lab-ac", "claude", mode="full")
        try:
            check(session.mode == "edit", f"a chat on lab-ac opened with mode full is edit ({session.mode})")
            check(session.wiki is None and session.remote.alias == "lab-ac", "the session carries the remote and no wiki")
            try:
                session.mode = "full"
                check(False, "setting mode full later raises ValueError")
            except ValueError as exc:
                check(str(exc) == "a chat on a lab server wiki may read, or edit documents only",
                      f"setting mode full later raises ValueError ({exc})")
            check(session.mode == "edit", "the mode stays edit")
            check(remote._HELD.get(str(session.remote.pages)) == 1, f"the open chat holds its mirror once ({remote._HELD})")
        finally:
            await chats.close_all()
        check(str(session.remote.pages) not in remote._HELD, "the closed chat holds its mirror no more")
        reading = chats.open("lab-ac", "claude", mode="read")
        try:
            check(reading.mode == "read", f"a chat on lab-ac opened with mode read is read ({reading.mode})")
            reading.mode = "edit"
            check(reading.mode == "edit", f"setting mode edit later makes it edit ({reading.mode})")
        finally:
            await chats.close_all()
        try:
            chats.open("lab-ac", "no-such-agent")
            check(False, "a chat with an unknown agent is refused")
        except KeyError:
            check(str(session.remote.pages) not in remote._HELD, "a chat that failed to open holds no mirror")

    asyncio.run(run())


def test_remote_chat_mcp_config() -> None:
    print("test_remote_chat_mcp_config")
    import asyncio

    import claude_agent_sdk

    from litwik import agents, keyfiles

    written: list[str] = []
    given: list = []
    real_write, real_client = keyfiles.write_private, claude_agent_sdk.ClaudeSDKClient

    def capture(path, text, *args, **kwargs):
        written.append(text)
        return real_write(path, text, *args, **kwargs)

    class Stub:
        def __init__(self, options):
            self.queue: asyncio.Queue = asyncio.Queue()
            given.append(options)

        async def connect(self):
            return None

        async def receive_messages(self):  # stays open until disconnect
            while (message := await self.queue.get()) is not None:
                yield message

        async def disconnect(self):
            self.queue.put_nowait(None)

    async def run() -> None:
        chats = agents.Sessions({"loc": config.load(local_root / "wiki.toml")}, f"http://127.0.0.1:{MEMBER_PORT}")
        session = chats.open("lab-ac", "claude")
        try:
            await session._runtime._connect()
        finally:
            await chats.close_all()

    keyfiles.write_private, claude_agent_sdk.ClaudeSDKClient = capture, Stub
    try:
        asyncio.run(run())
    finally:
        keyfiles.write_private, claude_agent_sdk.ClaudeSDKClient = real_write, real_client
    configs = [json.loads(text) for text in written if "mcpServers" in text]
    urls = [entry.get("url", "") for c in configs for entry in c["mcpServers"].values()]
    check(any(u.endswith("/mcp/lab-ac/") for u in urls) and not any(str(SERVER_PORT) in u for u in urls),
          f"the mcp-config names the url ending /mcp/lab-ac/ and not the server's port ({urls})")
    options = given[0] if given else None
    check(options is not None and Path(options.cwd).parent.parent == config.home() / "remotes",
          f"Claude Code works in the mirrored pages ({options.cwd if options else None})")
    check(options is not None and set(options.mcp_servers) == {agents.DOCS_SERVER},
          f"its only in-process server is {agents.DOCS_SERVER} ({sorted(options.mcp_servers) if options else None})")
    check(options is not None and options.allowed_tools == agents.remote_allowed_tools("lab-ac"),
          f"its allowed tools are remote_allowed_tools('lab-ac') ({options.allowed_tools if options else None})")


def test_remote_chat_refuses_switch() -> None:
    print("test_remote_chat_refuses_switch")
    status, body, _ = member("POST", "/api/wikis/lab-ac/agent/sessions", {"agent": "claude", "mode": "full"})
    opened = json.loads(body) if status == 200 else {}
    check(status == 200 and opened.get("mode") == "edit" and opened.get("wiki") == "lab-ac",
          f"a Claude chat opened with mode full on lab-ac may edit ({status}, {body[:200]!r})")
    if status != 200:
        return
    status, body, _ = member("POST", f"/api/agent/sessions/{opened['id']}/wiki", {"wiki": "a"})
    check(status == 409 and json.loads(body).get("error") == "a chat on a lab server wiki stays on it",
          f"switching it to the local wiki a gets 409 ({status}, {body[:200]!r})")
    member("DELETE", f"/api/agent/sessions/{opened['id']}")


def remote_context() -> "remote.RemoteContext":
    """lab-ac as a chat sees it, without a mirror (its pages folder is an empty temp folder)."""
    pages = Path(tempfile.mkdtemp(dir=T))
    return remote.RemoteContext(alias="lab-ac", url=URL, wiki="ac", title="AC wiki", release=RID, pages=pages)


def tool_names(tools) -> list[str]:
    import asyncio

    return [s["function"]["name"] for s in asyncio.run(tools.schemas("read"))]


def test_remote_call_unwraps_result() -> None:
    print("test_remote_call_unwraps_result")
    got = remote.call(remote_context(), "get_paper", {"citekey": "smith-2020"})
    check(isinstance(got, dict) and got.get("citekey") == "smith-2020" and "result" not in got,
          f"call(get_paper) returns the paper itself ({str(got)[:160]})")
    got = remote.call(remote_context(), "no_such_tool", {})
    check(isinstance(got, dict) and isinstance(got.get("error"), str) and "no_such_tool" in got["error"],
          f"a tool the server refuses gives its error ({got})")
    import dataclasses
    import types

    real = remote.httpx
    sent: list = []

    def served(answer) -> None:
        """remote.call's httpx, with `answer(request)` as the server (every request it is given is kept in `sent`)."""
        def handler(request):
            sent.append(request)
            return answer(request)

        remote.httpx = types.SimpleNamespace(HTTPError=real.HTTPError, Timeout=real.Timeout, Client=lambda **kw: real.Client(transport=real.MockTransport(handler), **kw))

    try:
        served(lambda request: real.Response(403, json={"error": {"message": "token revoked"}}))
        got = remote.call(remote_context(), "get_paper", {"citekey": "smith-2020"})
        check(got == {"error": {"message": "token revoked"}}, f"an error that is not text is given as the body has it ({got})")

        def no_answer(request):
            raise real.ConnectError("refused", request=request)

        served(no_answer)
        got = remote.call(remote_context(), "get_paper", {"citekey": "smith-2020"})
        check(got == {"error": f"the lab server {URL} did not answer"}, f"a server that does not answer is said ({got})")

        served(lambda request: real.Response(200, json={"result": "x"}))
        sent.clear()
        moved = dataclasses.replace(remote_context(), url=f"http://127.0.0.1:{free_port()}")
        got = remote.call(moved, "get_paper", {"citekey": "smith-2020"})
        check(not sent and isinstance(got, dict) and "no longer connected" in str(got.get("error")),
              f"a chat whose alias names another server now sends nothing, no token ({len(sent)} sent, {got})")
        gone = dataclasses.replace(remote_context(), alias="lab-gone")
        got = remote.call(gone, "get_paper", {"citekey": "smith-2020"})
        check(not sent and isinstance(got, dict) and "no longer connected" in str(got.get("error")),
              f"a chat whose alias was disconnected sends nothing ({len(sent)} sent, {got})")
    finally:
        remote.httpx = real


def test_writer_check_log_has_no_text() -> None:
    print("test_writer_check_log_has_no_text")
    got = remote.call(remote_context(), "writer_check", {"sentences": [
        {"sentence": "SECRET-DRAFT-WORDS here now", "previous": "", "cited": [{"citekey": "smith-2020", "pid": "p1"}], "suggest": False}]})
    citations = got.get("results", [{}])[0].get("citations", [{}]) if isinstance(got, dict) else [{}]
    check(citations[0].get("relevance") == 0.9, f"writer_check scores the cited passage on the server ({got})")
    con = sqlite3.connect(USAGE)
    try:
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute("SELECT * FROM calls WHERE tool = 'writer_check'")]
        hits = [tuple(r) for r in con.execute("SELECT * FROM hits")]
    finally:
        con.close()
    check(len(rows) == 1 and json.loads(rows[0]["arguments"]) == {"sentences": 1},
          f"its usage row holds only how many sentences were checked ({rows})")
    check(not any("SECRET-DRAFT-WORDS" in str(v) for r in rows for v in r.values()) and "SECRET-DRAFT-WORDS" not in str(hits),
          "no column of the usage file holds the sentence")


def test_remote_tools_same_schemas() -> None:
    print("test_remote_tools_same_schemas")
    import asyncio

    from litwik import agents

    remote_tools = agents.RemoteWikiTools(remote_context())
    local_tools = agents.WikiTools(config.load(local_root / "wiki.toml"))
    theirs, ours = tool_names(remote_tools), tool_names(local_tools)
    check(set(theirs) <= set(ours), f"RemoteWikiTools' tools are among WikiTools' ({sorted(set(theirs) - set(ours))})")
    for name in ("search_wiki", "search_papers", "get_paper", "get_figure_legend", "list_wiki_pages", "read_wiki_page",
                 "list_documents", "read_document", "document_outline", "library_overview"):
        check(name in theirs, f"RemoteWikiTools offers {name}")

    def schema(tools, name: str) -> dict:
        return next(s for s in asyncio.run(tools.schemas("read")) if s["function"]["name"] == name)

    check(schema(remote_tools, "search_papers") == schema(local_tools, "search_papers"), "search_papers' schema is the same in both")
    check(schema(remote_tools, "get_paper") == schema(local_tools, "get_paper"), "get_paper's schema is the same in both")


def test_remote_tools_no_writes() -> None:
    print("test_remote_tools_no_writes")
    import asyncio

    from litwik import agents
    from litwik.buildtools import BuildTools

    tools = agents.RemoteWikiTools(remote_context())
    build = BuildTools(config.load(local_root / "wiki.toml"))
    banned = {"switch_wiki", "list_linked_files", "read_linked_file", "search_linked_files", "view_linked_image",
              *build.reads, *build.writes, *build.frees}
    offered = set(tool_names(tools)) | {s["function"]["name"] for s in asyncio.run(tools.schemas("edit"))} | set(tools.calls) \
        | set(tools.writable("edit"))
    check(not offered & banned, f"RemoteWikiTools offers no switch_wiki, linked files or setup tools ({sorted(offered & banned)})")
    check(tools.writable("read") == {}, f"a read-only chat has no writes ({tools.writable('read')})")
    check(set(tools.writable("edit")) == {"edit_document"}, f"a chat that may edit has edit_document only ({sorted(tools.writable('edit'))})")
    ok, text = tools.call("edit_document", {"document": "x", "operations": []}, "read")
    check(not ok and text == "this chat is read-only; switch it to edit to change documents",
          f"a call of edit_document in a read-only chat is refused ({ok}, {text})")

    # read_document and list_documents write nothing to the member's documents: a draft kept as draft.md is not
    # converted to draft.html
    docs = config.documents_root()
    md, bare = docs / "old-notes", docs / "no-ids"
    for folder in (md, bare):
        folder.mkdir(parents=True)
        (folder / "document.json").write_text(json.dumps({"title": folder.name}), encoding="utf-8")
    (md / "draft.md").write_text("# Old notes\n\nMD-WORDS-7\n", encoding="utf-8")
    (bare / "draft.html").write_text("<p>NO-IDS-5</p>\n", encoding="utf-8")
    before = {p: p.read_bytes() for p in docs.rglob("*") if p.is_file()}
    try:
        listed = json.loads(tools.call("list_documents", {})[1])
        check(sorted(d["id"] for d in listed) == ["no-ids", "old-notes"], f"list_documents lists both ({listed})")
        ok, text = tools.call("read_document", {"document": "old-notes"})
        check(ok and "MD-WORDS-7" in text, f"read_document reads a draft.md ({ok}, {text[:120]})")
        ok, text = tools.call("read_document", {"document": "no-ids"})
        check(ok and "NO-IDS-5" in text, f"read_document reads a draft without block ids ({ok}, {text[:120]})")
        after = {p: p.read_bytes() for p in docs.rglob("*") if p.is_file()}
        check(after == before, f"the documents tools wrote nothing ({sorted(str(p) for p in set(after) ^ set(before))})")
    finally:
        shutil.rmtree(md, ignore_errors=True)
        shutil.rmtree(bare, ignore_errors=True)


def test_remote_chat_edits_document() -> None:
    print("test_remote_chat_edits_document")
    from litwik import agents

    context = remote_context()
    doc = lab_documents().create("Lab chat edit")["id"]
    try:
        before = len(LOG)
        got = agents.RemoteWikiTools(context).edit_document(doc, [{"op": "insert", "after": "end", "markdown": "EDIT-WORDS-9 added here"}])
        sent = len(LOG) - before
        draft = (config.documents_root() / doc / "draft.html").read_text(encoding="utf-8")
        check("EDIT-WORDS-9" in draft, f"draft.html holds the inserted words ({got})")
        check(sent == 0, f"the edit asked the server nothing ({sent} requests)")
    finally:
        shutil.rmtree(config.documents_root() / doc, ignore_errors=True)


def test_remote_allowed_tools() -> None:
    print("test_remote_allowed_tools")
    from litwik import agents

    got = agents.remote_allowed_tools("lab-ac")
    check(got[-4:] == ["ToolSearch", "Skill", "mcp__lab-ac", "mcp__litwik-docs__document_outline"],
          f"remote_allowed_tools ends with ToolSearch, Skill, the server's tools and document_outline ({got})")
    note = agents.REMOTE_NOTE
    check("no documents" not in note and "Nothing here can be changed" not in note,
          f"REMOTE_NOTE does not tell the chat it has no documents or can change nothing ({note})")
    check("document_outline" in note and "edit_document" in note,
          f"REMOTE_NOTE names document_outline and edit_document ({note})")


def test_ollama_chat_on_remote() -> None:
    print("test_ollama_chat_on_remote")
    from litwik import agents

    opened: list = []
    real_open = agents.Sessions.open

    def watched(self, *args, **kwargs):
        session = real_open(self, *args, **kwargs)
        opened.append(session)
        return session

    agents.Sessions.open = watched
    try:
        status, body, _ = member("POST", "/api/wikis/lab-ac/agent/sessions", {"agent": "ollama", "model": "m", "mode": "edit"})
    finally:
        agents.Sessions.open = real_open
    info = json.loads(body) if status == 200 else {}
    check(status == 200 and info.get("mode") == "edit", f"an ollama chat opened with mode edit on lab-ac may edit ({status}, {body[:200]!r})")
    if status != 200 or not opened:
        return
    try:
        tools = opened[0]._runtime.tools
        check(isinstance(tools, agents.RemoteWikiTools), f"its runtime's tools are a RemoteWikiTools ({type(tools).__name__})")
        check('"AC wiki"' in opened[0]._runtime.messages[0]["content"], "its instructions name the server wiki's title")
        route = "/api/wikis/ac/tools/search_literature"
        before = LOG.count(route)
        ok, text = tools.call("search_papers", {"query": "a passage"})
        check(ok and LOG.count(route) - before == 1, f"its search_papers call reaches the server's tools route once ({ok}, {text[:120]})")
        ok, text = tools.call("read_wiki_page", {"page": "a"})
        check(ok and "PAGE-A-31" in text, f"read_wiki_page reads the mirrored page ({ok}, {text[:120]})")
        ok, text = tools.call("list_documents", {})
        check(ok and text == "[]", f"list_documents reads the member's documents folder ({ok}, {text[:120]})")
        ok, text = tools.call("get_figure_legend", {"figure_id": "smith-2020#fig9"})
        check(ok and "No figure smith-2020#fig9" in text, f"get_figure_legend gives the server's text ({ok}, {text[:120]})")
    finally:
        member("DELETE", f"/api/agent/sessions/{info['id']}")


LOC_WIKI = config.load(local_root / "wiki.toml")
SENTENCE = "Sounds drive the neurons of auditory cortex strongly"


def lab_documents(alias: str = "lab-ac"):
    from litwik import labdocs

    return labdocs.LabDocuments(remote.context_of(alias), {"loc": LOC_WIKI})


def drafted(docs, title: str, body: str) -> str:
    """A new document of `docs` whose draft is one paragraph `body` (HTML); returns its id."""
    made = docs.create(title)
    docs.save(made["id"], f'<p data-id="b1">{body}</p>\n', made["stamp"])
    return made["id"]


def refs_of(doc: str) -> list:
    return json.loads((config.documents_root() / doc / "refs.json").read_text(encoding="utf-8"))


def test_lab_cite_tags_alias() -> None:
    print("test_lab_cite_tags_alias")
    docs = lab_documents()
    doc = docs.create("Lab cite")["id"]
    try:
        got = docs.cite(doc, citekey="smith-2020")
        entry = next((r for r in refs_of(doc) if r.get("id") == got.get("key")), {})
        check(entry.get("wiki") == "lab-ac" and entry.get("citekey") == "smith-2020" and entry.get("title") == "A paper",
              f"refs.json holds smith-2020 tagged with lab-ac ({entry})")
    finally:
        shutil.rmtree(config.documents_root() / doc, ignore_errors=True)


def test_lab_check_scores_on_server() -> None:
    print("test_lab_check_scores_on_server")
    docs = lab_documents()
    doc = drafted(docs, "Lab check", f'{SENTENCE} <span data-cite="smith-2020#p1"></span>.')
    try:
        docs.cite(doc, citekey="smith-2020")
        route = "/api/wikis/ac/tools/writer_check"
        before = LOG.count(route)
        got = docs.check(doc)
        cited = got["sentences"][0]["citations"][0] if got.get("sentences") and got["sentences"][0]["citations"] else {}
        check(cited.get("relevance") == 0.9 and cited.get("wiki") == "lab-ac", f"the citation is scored on the server ({cited})")
        check(LOG.count(route) - before == 1, f"the server's log gains 1 writer_check ({LOG.count(route) - before})")
    finally:
        shutil.rmtree(config.documents_root() / doc, ignore_errors=True)


def test_check_mixed_sources() -> None:
    print("test_check_mixed_sources")
    from litwik import documents

    db = sqlite3.connect(LOC_WIKI.db_path)
    db.execute("INSERT OR IGNORE INTO papers (citekey, title) VALUES ('smith-2020', 'A local paper')")
    db.execute("INSERT OR IGNORE INTO passages (pid, citekey, kind, text) VALUES ('smith-2020#p1', 'smith-2020', 'body', 'local passage')")
    db.commit()
    db.close()
    real = documents.coverage
    documents.coverage = lambda statement, passages, *a, **k: [0.3 if p["text"] == "local passage" else 0.9 for p in passages]
    docs = lab_documents()
    doc = docs.create("Mixed")["id"]
    try:
        lab_key = docs.cite(doc, citekey="smith-2020")["key"]
        loc_key = documents.Documents(LOC_WIKI).cite(doc, citekey="smith-2020")["key"]
        stamp = docs.get(doc)["stamp"]
        docs.save(doc, f'<p data-id="b1">{SENTENCE} <span data-cite="{lab_key}#p1;{loc_key}#p1"></span>.</p>\n', stamp)
        got = docs.check(doc)
        cited = got["sentences"][0]["citations"] if got.get("sentences") else []
        check([c.get("relevance") for c in cited] == [0.9, 0.3] and [c.get("wiki") for c in cited] == ["lab-ac", "loc"],
              f"the lab citation scores 0.9 on its server, the loc one 0.3 here ({lab_key}, {loc_key}, {cited})")
    finally:
        documents.coverage = real
        shutil.rmtree(config.documents_root() / doc, ignore_errors=True)


def test_lab_figure_copied() -> None:
    print("test_lab_figure_copied")
    docs = lab_documents()
    doc = docs.create("Lab figure")["id"]
    try:
        with remote.httpx.Client() as client:
            cite = client.get(f"{URL}/api/wikis/ac/figure", params={"id": "smith-2020#fig1"},
                              headers={"Authorization": f"Bearer {TOKEN}"}).json().get("cite")
        got = docs.add_figure(doc, figure_id="smith-2020#fig1")
        check({k: got.get(k) for k in ("file", "caption")} == {"file": "figures/smith-2020-fig1.png",
                                                                "caption": f"Figure 1 of {cite}, reproduced."},
              f"the figure is copied with its caption ({got})")
        path = config.documents_root() / doc / "figures" / "smith-2020-fig1.png"
        check(path.is_file() and path.read_bytes() == PNG, "the file's bytes are the server's PNG")
    finally:
        shutil.rmtree(config.documents_root() / doc, ignore_errors=True)


def test_lab_check_no_local_db() -> None:
    print("test_lab_check_no_local_db")
    docs = lab_documents()
    doc = drafted(docs, "Lab no db", f'{SENTENCE} <span data-cite="smith-2020#p1"></span>. The cortex answers every sound it hears.')
    try:
        got = docs.check(doc)
        check(len(got.get("sentences", [])) == 2, f"both sentences are checked ({got.get('summary')})")
        cache = config.home() / "remotes" / "lab-ac" / "writer-cache"
        check(not (cache / "none.sqlite").exists(), "writer-cache/none.sqlite does not exist")
    finally:
        shutil.rmtree(config.documents_root() / doc, ignore_errors=True)


def test_lab_offline_writes_nothing() -> None:
    print("test_lab_offline_writes_nothing")
    from litwik import documents, keyfiles, tomlfile

    with remote._locked():
        remote._write(tomlfile.set_values(remote._read(), [("remotes.lab-off", "url", f"http://127.0.0.1:{free_port()}"),
                                                           ("remotes.lab-off", "wiki", "ac")]))
    keyfiles.write_private(remote.token_file("lab-off"), "dummy-token")
    docs = lab_documents("lab-off")
    doc = drafted(docs, "Lab offline", f'{SENTENCE} <span data-cite="smith-2020#p1"></span>.')
    folder = config.documents_root() / doc
    try:
        before = {name: (folder / name).read_bytes() for name in ("refs.json", "draft.html")}
        for what, run in (("cite", lambda: docs.cite(doc, citekey="smith-2020")), ("check", lambda: docs.check(doc)),
                          ("support", lambda: docs.support(doc, "sounds drive auditory cortex neurons"))):
            try:
                run()
                check(False, f"{what} on lab-off raises DocumentError")
            except documents.DocumentError as exc:
                check(exc.status == 502 and "did not answer" in str(exc), f"{what} on lab-off raises DocumentError 502 ({exc.status}, {exc})")
        after = {name: (folder / name).read_bytes() for name in ("refs.json", "draft.html")}
        check(after == before, "refs.json and draft.html are unchanged")
        try:
            got = docs.get(doc)
            check(got.get("id") == doc, "get works offline")
        except Exception as exc:  # noqa: BLE001
            check(False, f"get works offline ({type(exc).__name__}: {exc})")
        try:
            exported = docs.export(doc)
            check(Path(exported["file"]).is_file(), f"export works offline ({exported.get('warnings')})")
        except Exception as exc:  # noqa: BLE001
            check(False, f"export works offline ({type(exc).__name__}: {exc})")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        remote.disconnect("lab-off")


def test_lab_export_cited_keys_known_asks_no_server() -> None:
    print("test_lab_export_cited_keys_known_asks_no_server")
    from litwik import keyfiles, labdocs, tomlfile

    with remote._locked():
        remote._write(tomlfile.set_values(remote._read(), [("remotes.lab-known", "url", f"http://127.0.0.1:{free_port()}"),
                                                           ("remotes.lab-known", "wiki", "ac")]))
    keyfiles.write_private(remote.token_file("lab-known"), "dummy-token")
    docs = lab_documents("lab-known")
    doc = drafted(docs, "Lab known", f'{SENTENCE} <span data-cite="smith-2020#p1"></span>.')
    folder = config.documents_root() / doc
    asked: list[str] = []
    real = labdocs.remote.call

    def counting(context, name, arguments):
        asked.append(name)
        return real(context, name, arguments)

    labdocs.remote.call = counting
    try:
        (folder / "refs.json").write_text(json.dumps([{"id": "smith-2020", "type": "article-journal", "title": "Sounds",
                                                       "author": [{"family": "Smith", "given": "A"}],
                                                       "issued": {"date-parts": [[2020]]}}]) + "\n", encoding="utf-8")
        exported = docs.export(doc)
        check(Path(exported["file"]).is_file(), f"export with every cited key in refs.json works ({exported.get('warnings')})")
        check("writer_corpus" not in asked, f"export with every cited key in refs.json asks the server nothing ({asked})")
        (folder / "refs.json").write_text("[]\n", encoding="utf-8")
        docs.export(doc)
        check("writer_corpus" in asked, f"export with a key not in refs.json asks the server for its corpus ({asked})")
    finally:
        labdocs.remote.call = real
        shutil.rmtree(folder, ignore_errors=True)
        remote.disconnect("lab-known")


NO_WIKI_SCRIPT = r'''
import json, sys, traceback
sys.path.insert(0, sys.argv[1])
out = {}
try:
    import litwik.labdocs, litwik.documents, litwik.writerkb  # noqa: F401
    out["imports"] = "ok"
    from starlette.testclient import TestClient
    from litwik import service
    client = TestClient(service.FirstRun(0, False))
    r = client.post("/api/wikis/lab-ac/documents", json={"title": "Lab notes"})
    out["create"] = [r.status_code, r.json()]
    r = client.post("/api/wikis/lab-ac/documents/lab-notes/cite", json={"citekey": "smith-2020"})
    out["cite"] = [r.status_code, r.json()]
except BaseException as exc:  # ConfigError is a SystemExit
    out.setdefault("imports", f"{type(exc).__name__}: {exc}")
    out["error"] = traceback.format_exc()[-1500:]
    print(json.dumps(out))
    sys.exit(1)
print(json.dumps(out))
'''
NO_WIKI: dict = {}  # the no-wiki subprocess's result, run once: {"code", "out", "err", "got"}


def no_wiki_run() -> dict:
    """Run NO_WIKI_SCRIPT with LITWIK_WIKI unset, HOME and LITWIK_HOME a temp folder holding only [remotes.lab-ac] and
    its token, and the working folder outside any wiki."""
    import subprocess

    if NO_WIKI:
        return NO_WIKI
    folder = T / "nowiki"
    cwd = T / "nowiki-cwd"
    cwd.mkdir(parents=True)
    saved = os.environ["LITWIK_HOME"]
    os.environ["LITWIK_HOME"] = str(folder)
    try:
        remote.connect(URL, "lab-ac", TOKEN)
    finally:
        os.environ["LITWIK_HOME"] = saved
    env = {k: v for k, v in os.environ.items() if k not in ("LITWIK_WIKI", "LITWIK_DOCUMENTS")}
    env.update(HOME=str(folder), USERPROFILE=str(folder), LITWIK_HOME=str(folder))
    run = subprocess.run([sys.executable, "-c", NO_WIKI_SCRIPT, str(SRC)], cwd=cwd, env=env, capture_output=True,
                         text=True, timeout=600)
    try:
        got = json.loads(run.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        got = {}
    NO_WIKI.update(code=run.returncode, out=run.stdout, err=run.stderr, got=got)
    return NO_WIKI


def test_no_wiki_imports() -> None:
    print("test_no_wiki_imports")
    got = no_wiki_run()
    check(got["got"].get("imports") == "ok", f"import litwik.labdocs, documents and writerkb with no wiki raise nothing "
                                             f"({got['got'].get('imports')}, {got['got'].get('error', '')}{got['err'][-600:]})")
    check(got["code"] == 0, f"the no-wiki subprocess exits 0 ({got['code']})")


def test_first_run_lab_writer_no_wiki() -> None:
    print("test_first_run_lab_writer_no_wiki")
    got = no_wiki_run()["got"]
    status, body = got.get("create", [None, {}])
    check(status == 200 and body.get("id") == "lab-notes", f"no-wiki POST /api/wikis/lab-ac/documents makes lab-notes ({status}, {body})")
    status, body = got.get("cite", [None, {}])
    check(status == 200 and body.get("key") == "smith-2020", f"no-wiki cite smith-2020 gives key smith-2020 ({status}, {body})")


def test_common_reexports() -> None:
    print("test_common_reexports")
    try:
        from litwik import dbio
    except ImportError as exc:
        check(False, f"litwik.dbio imports ({exc})")
        return
    check(common.connect is dbio.connect and common.figure_path is dbio.figure_path,
          "common.connect and common.figure_path are dbio's")


if __name__ == "__main__":
    try:
        test_connect_saves_token_privately()
        test_get_remotes_lists()
        test_remote_route_shapes()
        test_export_line_quotes()
        test_delete_remote()
        test_post_remote_hides_token()
        test_post_remote_bad()
        test_listed_while_online()
        test_relay_reads_remote_page()
        test_relay_refuses_writes()
        test_relay_passes_range()
        test_mcp_entry_has_no_token()
        test_mirror_has_pages_only()
        test_mirror_refuses_bad_archive()
        test_remote_chat_modes()
        test_remote_chat_mcp_config()
        test_remote_chat_refuses_switch()
        test_remote_call_unwraps_result()
        test_writer_check_log_has_no_text()
        test_remote_tools_same_schemas()
        test_remote_tools_no_writes()
        test_remote_chat_edits_document()
        test_remote_allowed_tools()
        test_ollama_chat_on_remote()
        test_lab_cite_tags_alias()
        test_lab_check_scores_on_server()
        test_check_mixed_sources()
        test_lab_figure_copied()
        test_lab_check_no_local_db()
        test_lab_offline_writes_nothing()
        test_lab_export_cited_keys_known_asks_no_server()
        test_lab_documents_stay_local()
        test_copier_uses_lab_exporter()
        test_common_reexports()
        test_no_wiki_imports()
        test_first_run_lab_writer_no_wiki()
        try:
            start_first_run()
            test_first_run_lists_remote()
            test_first_run_relays()
            test_remotes_first_run()
            test_first_run_agents()
            test_first_run_lab_writer()
            test_take_over_after_relay()
        finally:
            stop_first_run()
        test_revoked_token_is_not_401()
        test_alias_collision_refused()
        test_local_name_taken_by_remote_refused()
        test_bad_url_refused()
        test_offline_server_listed()
        test_disconnect()
    finally:
        for server, thread in (MEMBER, SERVER):
            server.should_exit = True
            thread.join(20)
    failed = [m for ok, m in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)

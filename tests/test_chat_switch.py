"""Tests for a chat that changes wiki while it stays open (agents.Session.switch, POST /api/agent/sessions/{id}/wiki).

Run:  litwik's Python:  python tests/test_chat_switch.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), two small wikis `a`
and `b` (titled A and B) with their knowledge bases, and the documents folder. The chat is an openai-compatible
stand-in that is never sent a message: nothing goes over the network and no model is loaded (documents.coverage is a
stand-in). Exit code 0 when every check passes.
"""
from __future__ import annotations

import asyncio
import atexit
import dataclasses
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_chat_switch_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
for var in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)


def make_wiki(name: str, title: str) -> Path:
    root = T / "wikis" / name
    root.mkdir(parents=True)
    kb = T / "kb" / name
    (root / "wiki.toml").write_text(f'name = "{name}"\ntitle = "{title}"\n\n[kb]\ndir = "{kb.as_posix()}"\n', encoding="utf-8")
    return root / "wiki.toml"


WIKI_A = make_wiki("a", "A")
WIKI_B = make_wiki("b", "B")
os.environ["LITWIK_WIKI"] = str(WIKI_A)  # common.py reads the active wiki when it is imported

from litwik import agents, build, common, config, documents  # noqa: E402

documents.coverage = lambda statement, passages, *args, **kwargs: [0.9 for _ in passages]  # no model

for path in (WIKI_A, WIKI_B):
    wiki = config.load(path)
    wiki.kb_dir.mkdir(parents=True, exist_ok=True)
    conn = common.connect(wiki.db_path)
    conn.executescript(build.SCHEMA)
    conn.execute("INSERT INTO papers (citekey, title, authors, year, species, areas, state_variables) VALUES (?, ?, ?, 2020, '', '', '')",
                 (f"{wiki.name}-paper", f"A paper of {wiki.title}", "Someone"))  # one paper each: a-paper, b-paper
    conn.commit()
    conn.close()

# an openai-compatible endpoint nobody listens on: a session is opened with it, never sent a message
SPEC = {"kind": "openai-compatible", "label": "stand-in", "base_url": "http://127.0.0.1:9/v1"}

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def served() -> dict[str, config.Wiki]:
    return {"a": config.load(WIKI_A), "b": config.load(WIKI_B)}


def open_session(wikis: dict[str, config.Wiki] | None = None) -> agents.Session:
    """A chat on wiki a (call from a running event loop: a Session starts a task of its own)."""
    wikis = wikis or served()
    return agents.Session("a", wikis["a"], "stand-in", SPEC, "m", "read", "http://127.0.0.1:9", wikis)


def queued(session: agents.Session) -> list:
    out = []
    while not session._events.empty():
        out.append(session._events.get_nowait())
    return out


def test_switch_rebinds_tools() -> None:
    print("test_switch_rebinds_tools")

    async def go():
        session = open_session()
        check(session._runtime.tools.wiki.name == "a", "the chat starts with wiki a's tools")
        got = session.switch("b")
        check(got == {"wiki": "b", "title": "B", "pending": False}, f"switch answers the new wiki ({got})")
        check(session._runtime.tools.wiki.name == "b", f"the tools are wiki b's ({session._runtime.tools.wiki.name})")
        check(session.wiki_name == "b", "the chat is on wiki b")
        system = session._runtime.messages[0]["content"]
        check('"B"' in system and '"A"' not in system, "the system message names B, not A")
        await session.close()

    asyncio.run(go())


def test_switch_emits_event() -> None:
    print("test_switch_emits_event")

    async def go():
        session = open_session()
        session.switch("b")
        await asyncio.sleep(0)  # _put hands the event over through the loop
        events = queued(session)
        check(events == [{"type": "wiki", "wiki": "b", "title": "B"}], f"one wiki event is queued ({events})")
        same = session.switch("b")
        await asyncio.sleep(0)
        check(same == {"wiki": "b", "title": "B", "pending": False} and queued(session) == [],
              f"the wiki the chat is on: answered at once, no event ({same})")
        await session.close()

    asyncio.run(go())


def test_switch_unknown() -> None:
    print("test_switch_unknown")

    async def go():
        session = open_session()
        for value in ("zz", None, 3):
            try:
                session.switch(value)
                check(False, f"{value!r} is refused")
            except KeyError as exc:
                want = f"no wiki '{value}' (known: a, b)"
                check(exc.args[0] == want, f"{value!r}: {exc.args[0]!r}")
        check(session.wiki_name == "a", "the chat stays on wiki a")
        await session.close()

    asyncio.run(go())


def test_busy_switch_waits() -> None:
    print("test_busy_switch_waits")

    async def go():
        session = open_session()
        release = asyncio.Event()

        async def run(text, emit, knowledge="auto"):  # a turn that answers when the test lets it
            emit({"type": "text", "delta": "answer"})
            await release.wait()

        session._runtime.run = run
        session._turning = True
        got = session.switch("b")
        check(got == {"wiki": "b", "title": "B", "pending": True}, f"a switch during a turn waits ({got})")
        check(session.wiki_name == "a" and session.pending_wiki == "b", "the chat is still on wiki a, with b pending")
        session._turning = False  # a turn now runs: the change waits for its end
        events: list[dict] = []

        async def read():
            async for event in session.turn("hello"):
                events.append(event)

        reader = asyncio.create_task(read())
        for _ in range(50):
            await asyncio.sleep(0)
        check(session.busy and session.wiki_name == "a", "during the turn the chat is still on wiki a")
        later = session.switch("b")
        check(later["pending"], "a second choice during the turn also waits")
        release.set()
        await asyncio.wait_for(reader, 10)
        check(session.wiki_name == "b", f"after the turn ends the chat is on wiki b ({session.wiki_name})")
        check(session.pending_wiki is None, "nothing is left pending")
        check(session._runtime.tools.wiki.name == "b", "the tools are wiki b's")
        check({"type": "wiki", "wiki": "b", "title": "B"} in events, "the turn's reader gets the wiki event")
        await session.close()

    asyncio.run(go())


def test_switch_keeps_documents_dir() -> None:
    print("test_switch_keeps_documents_dir")
    d1, d2 = T / "d1", T / "d2"

    async def go():
        wikis = served()
        wikis["a"] = dataclasses.replace(wikis["a"], documents_dir=d1)
        session = open_session(wikis)
        check(session.documents_dir == d1, "the chat keeps the documents folder it was opened with")
        wikis["b"] = dataclasses.replace(wikis["b"], documents_dir=d2)  # the service reloads wiki b with another folder
        session.switch("b")
        check(session.wiki.documents_dir == d1, f"after the switch the documents folder is still d1 ({session.wiki.documents_dir})")
        check(session.wiki.root == wikis["b"].root, "the rest of the wiki is b's")
        check(session._runtime.tools.wiki.documents_dir == d1, "the tools write documents in d1")
        await session.close()

    asyncio.run(go())


SERVICE: list[str] = []


def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """A request to a service made by create_app with wikis a and b, started on first use."""
    import socket
    import threading
    import time
    import urllib.error
    import urllib.request

    from litwik import servicetoken, service

    if not SERVICE:
        import uvicorn

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        app = service.create_app(served(), port)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        SERVICE.append(f"http://127.0.0.1:{port}")
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(urllib.request.Request(SERVICE[0] + "/api/health", headers=servicetoken.header()), timeout=5):
                    break
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.2)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(SERVICE[0] + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        return status, json.loads(raw or b"{}")
    except ValueError:  # an answer that is not JSON (no such route): its text, for the message
        return status, {"error": raw.decode("utf-8", "replace")}


def test_switch_route() -> None:
    print("test_switch_route")
    status, opened = call("POST", "/api/wikis/a/agent/sessions", {"agent": "ollama", "model": "m"})
    check(status == 200 and opened.get("wiki") == "a", f"a chat opens on wiki a ({status}, {opened})")
    chat = opened.get("id", "none")
    status, got = call("POST", f"/api/agent/sessions/{chat}/wiki", {"wiki": "b"})
    check(status == 200, f"the switch answers 200 ({status}, {got})")
    check(got == {"wiki": "b", "title": "B", "pending": False}, f"body {got}")
    status, got = call("POST", f"/api/agent/sessions/{chat}/wiki", {"wiki": "zz"})
    check(status == 404 and got.get("error") == "no wiki 'zz' (known: a, b)", f"an unknown wiki: 404 with its message ({status}, {got})")
    status, got = call("POST", "/api/agent/sessions/nosuchchat/wiki", {"wiki": "b"})
    check(status == 404, f"an unknown chat: 404 ({status}, {got})")
    call("DELETE", f"/api/agent/sessions/{chat}")


def test_chat_server_same_tools() -> None:
    print("test_chat_server_same_tools")
    from litwik import server

    chat = asyncio.run(server.make_chat_server(lambda chat_id: None).list_tools())
    plain = asyncio.run(server.make_server(served()["a"]).list_tools())
    check([t.name for t in chat] == [t.name for t in plain], f"the same tool names ({[t.name for t in chat]})")
    check([t.input_schema for t in chat] == [t.input_schema for t in plain], "the same input schemas (no ctx in them)")
    check([t.description for t in chat] == [t.description for t in plain], "the same descriptions")


async def chat_call(tool: str, arguments: dict, chat: str | None):
    """One tool call to the service's /mcp/_chat/ server, with the chat's id in X-Litwik-Chat when one is given."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    from litwik import servicetoken

    headers = {**servicetoken.header(), **({"X-Litwik-Chat": chat} if chat is not None else {})}
    async with create_mcp_http_client(headers=headers) as client, \
            streamable_http_client(f"{SERVICE[0]}/mcp/_chat/", http_client=client) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            return await session.call_tool(tool, arguments)


def test_chat_server_follows_switch() -> None:
    print("test_chat_server_follows_switch")
    status, opened = call("POST", "/api/wikis/a/agent/sessions", {"agent": "ollama", "model": "m"})
    chat = opened.get("id", "none")
    first = asyncio.run(chat_call("list_papers", {}, chat))
    before = [p["citekey"] for p in (first.structured_content or {}).get("result", [])]
    check(not first.is_error and before == ["a-paper"], f"on wiki a: {before} ({first.content[:1]})")
    status, got = call("POST", f"/api/agent/sessions/{chat}/wiki", {"wiki": "b"})
    check(status == 200 and got.get("wiki") == "b", f"the chat changes to b ({status}, {got})")
    second = asyncio.run(chat_call("list_papers", {}, chat))
    after = [p["citekey"] for p in (second.structured_content or {}).get("result", [])]
    check(not second.is_error and after == ["b-paper"], f"after the switch, the same server answers from wiki b: {after}")
    call("DELETE", f"/api/agent/sessions/{chat}")


def test_chat_server_no_header() -> None:
    print("test_chat_server_no_header")
    call("GET", "/api/health")  # (the service, started if no test before has)
    got = asyncio.run(chat_call("list_papers", {}, None))
    told = json.loads(got.content[0].text) if got.content else None
    check(told == {"error": "no such chat"}, f"without the header: {told}")
    got = asyncio.run(chat_call("corpus_stats", {}, "nosuchchat"))
    told = json.loads(got.content[0].text) if got.content else None
    check(told == {"error": "no such chat"}, f"with an unknown chat: {told}")


def test_claude_cwd_stays() -> None:
    print("test_claude_cwd_stays")
    import claude_agent_sdk

    seen: list = []

    class StandIn:  # the SDK client, as far as _connect uses it: nothing is started
        def __init__(self, options=None, transport=None):
            self.queue: asyncio.Queue = asyncio.Queue()
            seen.append(options)

        async def connect(self, prompt=None) -> None:
            pass

        async def receive_messages(self):  # stays open until disconnect
            while (message := await self.queue.get()) is not None:
                yield message

        async def disconnect(self) -> None:
            self.queue.put_nowait(None)

    async def go():
        wikis = served()
        session = agents.Session("a", wikis["a"], "claude", agents.BUILT_IN["claude"], "", "read", "http://127.0.0.1:9", wikis)
        session.switch("b")
        real = claude_agent_sdk.ClaudeSDKClient
        claude_agent_sdk.ClaudeSDKClient = StandIn
        try:
            await session._runtime._connect()
        finally:
            claude_agent_sdk.ClaudeSDKClient = real
        options = seen[-1]
        check(options.cwd == str(wikis["a"].root), f"Claude Code stays in the folder it started in ({options.cwd})")
        roots = session._runtime._readable_roots(linked=False)
        a_root, b_root = agents._resolved(wikis["a"].root), agents._resolved(wikis["b"].root)
        check(b_root in roots and a_root not in roots, f"it reads wiki b's folder, not a's ({roots})")
        check(session._runtime.wiki_note == "(Now on the wiki B.) ", f"the next message names the new wiki ({session._runtime.wiki_note!r})")
        await session.close()

    asyncio.run(go())


def test_tool_switches() -> None:
    print("test_tool_switches")

    async def go():
        session = open_session()
        tools = session._runtime.tools
        got = tools.switch_wiki("b")
        check(got.get("note") == "Now searching B." and got.get("wiki") == "b" and got.get("title") == "B", f"the tool answers the new wiki ({got})")
        check(session.wiki_name == "b", f"the chat is on wiki b ({session.wiki_name})")
        check(session._runtime.tools.switcher == session.switch, "the new wiki's tools can change wiki too")
        schema = [s["function"] for s in await session._runtime.tools.schemas("read") if s["function"]["name"] == "switch_wiki"]
        check(schema and "on this computer: a, b." in schema[0]["description"], f"the description names the wikis ({schema[:1]})")
        await session.close()

    asyncio.run(go())


def test_tool_switch_while_busy() -> None:
    print("test_tool_switch_while_busy")

    async def go():
        session = open_session()
        session._turning = True
        got = session._runtime.tools.switch_wiki("b")
        check(session.wiki_name == "b" and session.pending_wiki is None, f"an agent's switch is taken at once ({session.wiki_name}, {got})")
        await session.close()

    asyncio.run(go())


def test_tool_unknown() -> None:
    print("test_tool_unknown")

    async def go():
        session = open_session()
        got = session._runtime.tools.switch_wiki("zz")
        check(got == {"error": "no wiki 'zz' (known: a, b)"}, f"an unknown wiki: {got}")
        check(session.wiki_name == "a", "the chat stays on wiki a")
        alone = agents.WikiTools(served()["a"]).switch_wiki("b")
        check(alone == {"error": "this chat cannot change wiki"}, f"tools with no chat: {alone}")
        await session.close()

    asyncio.run(go())


def test_tool_offered_read_mode() -> None:
    print("test_tool_offered_read_mode")

    async def go():
        session = open_session()
        check(session.mode == "read", "the chat is read-only")
        tools = session._runtime.tools
        check("switch_wiki" in tools.offered("auto"), "switch_wiki is offered in a read-only chat")
        check(all("switch_wiki" in tools.offered(k) for k in ("wiki", "papers")), "and whichever knowledge system the message is put to")
        await session.close()

    asyncio.run(go())


if __name__ == "__main__":
    test_switch_rebinds_tools()
    test_switch_emits_event()
    test_switch_unknown()
    test_busy_switch_waits()
    test_switch_keeps_documents_dir()
    test_switch_route()
    test_chat_server_same_tools()
    test_chat_server_follows_switch()
    test_chat_server_no_header()
    test_claude_cwd_stays()
    test_tool_switches()
    test_tool_switch_while_busy()
    test_tool_unknown()
    test_tool_offered_read_mode()
    failed = [msg for ok, msg in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)

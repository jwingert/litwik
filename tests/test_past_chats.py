"""Tests for reopening a past chat in the service (service.chat_routes, agents.Sessions): the list of a wiki's past
chats, a chat gone on with in a new session, and one session per chat.

Run:  litwik's Python:  python tests/test_past_chats.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), the documents folder
and Claude Code's folder (CLAUDE_CONFIG_DIR), where the transcripts are written by hand. The Claude SDK's client is a
stand-in and so is the other agents' endpoint (agents._request): no Claude Code is started and nothing goes over the
network. Exit code 0 when every check passes.
"""
from __future__ import annotations

import asyncio
import atexit
import contextlib
import json
import os
import shutil
import sys
import tempfile
import threading
import uuid
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_past_chats_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ["CLAUDE_CONFIG_DIR"] = str(T / "claude")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
for var in ("LITWIK_KB_DIR", "LITWIK_DB", "LITWIK_SPEND_DIR"):
    os.environ.pop(var, None)
for name in ("a", "b"):
    (T / "wikis" / name).mkdir(parents=True)
    (T / "wikis" / name / "wiki.toml").write_text(
        f'name = "{name}"\ntitle = "{name.upper()}"\n\n[kb]\ndir = "{(T / "kb" / name).as_posix()}"\n', encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(T / "wikis" / "a" / "wiki.toml")  # common.py reads the active wiki when it is imported

import claude_agent_sdk  # noqa: E402
from claude_agent_sdk import AssistantMessage, ResultMessage, SystemMessage, TextBlock, UserMessage  # noqa: E402
from starlette.applications import Starlette  # noqa: E402

from litwik import agents, build, chatlog, common, config, remote, service  # noqa: E402

WIKIS = {name: config.load(T / "wikis" / name / "wiki.toml") for name in ("a", "b")}
for wiki in WIKIS.values():
    wiki.kb_dir.mkdir(parents=True, exist_ok=True)
    conn = common.connect(wiki.db_path)
    conn.executescript(build.SCHEMA)
    conn.commit()
    conn.close()
OLD, NEW = "20261220-101500-ab12", "20261221-090000-cd34"
(T / "home").mkdir(exist_ok=True)
(T / "home" / "wikis.toml").write_text('[remotes.lab]\nurl = "https://lab.example"\nwiki = "ac"\n', encoding="utf-8")
STAND_IN = '[agents.stand-in]\nkind = "openai-compatible"\nlabel = "Stand-in"\nbase_url = "http://127.0.0.1:9/v1"\nmodel = "m"\n'
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def agents_toml(text: str) -> None:
    (T / "home" / "agents.toml").write_text(text, encoding="utf-8")


class Control:
    """The SDK's control channel (client._query), as far as a close uses it."""

    def __init__(self, queue: asyncio.Queue):
        self.queue, self.transport = queue, self

    async def end_input(self) -> None:
        self.queue.put_nowait(None)


class Feed:
    """The SDK client, as in test_chat_remote.py: receive_messages() stays open and yields what is put on its queue
    (None ends it). A query is replayed, then answered under the conversation it resumes, else under `conversation`."""
    made: list["Feed"] = []
    conversation = ""

    def __init__(self, options=None, transport=None):
        Feed.made.append(self)
        self.options, self.queries = options, []
        self.queue: asyncio.Queue = asyncio.Queue()
        self._query = Control(self.queue)

    async def connect(self, prompt=None) -> None:
        pass

    async def query(self, prompt, session_id="default") -> None:
        self.queries.append(prompt)
        chat = self.options.resume or Feed.conversation
        self.queue.put_nowait(UserMessage(content=prompt))
        self.queue.put_nowait(SystemMessage(subtype="init", data={"apiKeySource": "none", "session_id": chat}))
        if "wait" in prompt:
            return
        self.queue.put_nowait(AssistantMessage(content=[TextBlock(text="answer")], model="stand-in"))
        self.queue.put_nowait(ResultMessage(subtype="success", duration_ms=5, duration_api_ms=4, is_error=False, num_turns=1,
                                            session_id=chat, total_cost_usd=0.0, usage={}))

    async def receive_messages(self):
        while (message := await self.queue.get()) is not None:
            yield message

    async def interrupt(self) -> None:
        pass

    async def disconnect(self) -> None:
        self.queue.put_nowait(None)


claude_agent_sdk.ClaudeSDKClient = Feed


@contextlib.contextmanager
def endpoint(*answers):
    """Answer each model call with the next of `answers`: its deltas, a callable among them being called in its place.
    Yields the bodies the endpoint was sent."""
    left, sent, real = list(answers), [], agents._request

    @contextlib.contextmanager
    def request(spec, path, body=None, timeout=60):
        sent.append(json.loads(json.dumps(body)))

        def lines():
            for delta in left.pop(0):
                if callable(delta):
                    delta()
                else:
                    yield b"data: " + json.dumps({"choices": [{"delta": delta}]}).encode()
            yield b"data: [DONE]"
        yield lines()

    agents._request = request
    try:
        yield sent
    finally:
        agents._request = real


CALL = {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "no_such_tool", "arguments": '{"q": 1}'}}]}


def service_of() -> tuple[agents.Sessions, Starlette]:
    """A service's chats and their routes, as after a start: no session is open."""
    chats = agents.Sessions(WIKIS, "http://127.0.0.1:9")
    return chats, Starlette(routes=service.chat_routes(chats, WIKIS))


async def request(app, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """One request to `app` in this event loop: (status, JSON body)."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(b"content-type", b"application/json"), (b"host", b"127.0.0.1")],
             "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 80)}
    status, chunks = [0], []

    async def receive():
        return {"type": "http.request", "body": json.dumps(body or {}).encode(), "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            status[0] = message["status"]
        else:
            chunks.append(message.get("body", b""))

    await asyncio.wait_for(app(scope, receive, send), 60)
    return status[0], json.loads(b"".join(chunks))


async def reopen(app, chat, wiki: str = "a", **more) -> tuple[int, dict]:
    return await request(app, "POST", f"/api/wikis/{wiki}/agent/sessions", {"agent": "stand-in", "mode": "read", "resume": chat} | more)


async def ask(session: agents.Session, text: str) -> list[dict]:
    async def read():
        return [event async for event in session.turn(text)]
    return await asyncio.wait_for(read(), 60)


async def a_chat(chats: agents.Sessions, *said: str, wiki: str = "a") -> agents.Session:
    """An open chat with the stand-in agent, each of `said` answered and saved."""
    session = chats.open(wiki, "stand-in")
    with endpoint(*[[{"content": f"To {text}."}] for text in said]):
        for text in said:
            await ask(session, text)
    return session


async def until(cond) -> None:
    for _ in range(1000):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise TimeoutError("nothing happened")


def transcript(folder: Path, text: str = "what is known?", entry: str = "sdk-py") -> str:
    """Write the transcript of a one-turn chat begun in `folder`; its id."""
    chat = str(uuid.uuid4())
    path = agents._claude_dir() / "projects" / agents._project_slug(folder) / f"{chat}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    records = [{"type": "user", "uuid": str(uuid.uuid4()), "message": {"role": "user", "content": text}, "cwd": str(folder),
                "permissionMode": "default", "entrypoint": entry},
               {"type": "assistant", "uuid": str(uuid.uuid4()), "message": {"role": "assistant", "content": [{"type": "text", "text": "Much."}]},
                "cwd": str(folder)}]
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return chat


def said_in(answer: dict) -> list[str]:
    return [e["text"] for e in answer.get("events", []) if e["type"] == "said"]


def test_saved_chat_goes_on() -> None:
    print("test_saved_chat_goes_on")

    async def go():
        chats, _ = service_of()
        session = chats.open("a", "stand-in")
        with endpoint([CALL], [{"content": "One."}], [{"content": "Two."}]) as sent:
            await ask(session, "first")
            await ask(session, "second")
        chat, before = session._runtime.chat_id, [*sent[-1]["messages"][1:], {"role": "assistant", "content": "Two."}]
        await chats.close_all()

        chats, app = service_of()
        status, answer = await reopen(app, chat, agent="claude", model="other", mode="edit")
        check(status == 200 and answer["agent"] == "stand-in" and answer["model"] == "m" and answer["mode"] == "edit",
              f"it is reopened with its own agent and model, and the present permission ({status}, {answer})")
        kinds = [e["type"] for e in answer["events"]]
        check(kinds == ["said", "tool", "tool_result", "text", "said", "text"] and said_in(answer) == ["first", "second"]
              and answer["events"][2]["ok"] is False, f"with what was said ({answer['events']})")
        again = chats.sessions[answer["id"]]
        with endpoint([{"content": "Three."}]) as sent:
            await ask(again, "third")
        messages = sent[0]["messages"]
        check(messages[0]["role"] == "system" and bool(messages[0]["content"]), "the endpoint receives a system message")
        check(len(before) == 6 and messages[1:] == [*before, {"role": "user", "content": "third"}],
              f"then the earlier messages and the new one ({messages[1:]})")
        await chats.close_all()
        saved = json.loads((T / "home" / "chats" / f"{chat}.json").read_text(encoding="utf-8"))
        check(saved["id"] == chat and len(saved["said"]) == 3 and saved["failed"] == [3],
              f"the file keeps its id and has 3 person messages ({saved['said']}, {saved['failed']})")
        check([c["id"] for c in chatlog.chats(chatlog.Place(WIKIS["a"].root))].count(chat) == 1, "and is listed once")

    asyncio.run(go())


def test_claude_chat_resumes() -> None:
    print("test_claude_chat_resumes")
    chat = transcript(WIKIS["a"].root)

    async def go():
        chats, app = service_of()
        status, answer = await reopen(app, chat, agent="claude", mode="auto")
        check(status == 200 and answer["events"] == [{"type": "said", "text": "what is known?", "images": []}, {"type": "text", "delta": "Much."}],
              f"the transcript is reopened ({status}, {answer})")
        session = chats.sessions[answer["id"]]
        check(chats.holding(chat) is session, "its session holds it before a message is sent")
        await ask(session, "go on")
        feed = Feed.made[-1]
        check(feed.options.resume == chat, f"Claude Code resumes it ({feed.options.resume})")
        start = "(Now on the wiki A.) [The user has now given this chat Claude Code's full tools in auto mode"
        check(feed.queries[0].startswith(start) and feed.queries[0].endswith("go on"), f"and is told the wiki and the permission ({feed.queries[0]!r})")
        await ask(session, "more")
        check(feed.queries[1] == "more", f"once ({feed.queries[1]!r})")
        status, answer = await reopen(app, chat, mode="read")
        check(status == 400 and answer["error"] == "a Claude chat needs a Claude agent" and session.id in chats.sessions,
              f"another agent is refused, and its session stays ({status}, {answer})")
        await chats.close_all()

    asyncio.run(go())


def test_claude_chat_known_early() -> None:
    print("test_claude_chat_known_early")

    async def go():
        chats, app = service_of()
        Feed.conversation = transcript(WIKIS["a"].root)
        session = chats.open("a", "claude")
        check(session._runtime.chat_id == "" and chats.holding("") is None, "a new chat has no id, and \"\" is no chat's")
        turn = asyncio.create_task(ask(session, "wait"))
        await until(lambda: session._runtime.chat_id)
        check(chats.holding(Feed.conversation) is session and session._runtime.conversation == "",
              "its id is known as Claude Code starts; what a restart resumes is not set yet")
        status, _ = await reopen(app, Feed.conversation, agent="claude")
        check(status == 409, f"it is refused while it answers ({status})")
        Feed.made[-1].queue.put_nowait(None)
        await turn
        await chats.close_all()

    asyncio.run(go())


def test_one_writer() -> None:
    print("test_one_writer")

    async def go():
        chats, app = service_of()
        first = await a_chat(chats, "one")
        chat = first._runtime.chat_id
        status, answer = await reopen(app, chat)
        check(status == 200 and answer["id"] != first.id and list(chats.sessions) == [answer["id"]]
              and chats.holding(chat) is chats.sessions[answer["id"]], f"1 session holds it, a new one ({status}, {list(chats.sessions)})")

        second, go_on = chats.sessions[answer["id"]], threading.Event()
        with endpoint([{"content": "Tw"}, lambda: go_on.wait(30), {"content": "o."}]):
            turn = second.turn("two")
            while (await asyncio.wait_for(anext(turn), 30))["type"] != "text":
                pass
            status, answer = await reopen(app, chat)
            check(second.busy and status == 409 and answer == {"error": "this chat is still answering"} and list(chats.sessions) == [second.id],
                  f"refused while it answers, and it stays open ({status}, {answer})")
            await turn.aclose()
            status, answer = await reopen(app, chat)
            check(not second.busy and second.working and status == 409 and list(chats.sessions) == [second.id],
                  f"also when nobody reads the answer any more ({status}, {answer})")
            go_on.set()
            await until(lambda: not second.working)

        real, may_close = second.close, asyncio.Event()

        async def slow():
            await may_close.wait()
            await real()
        second.close = slow
        closing = asyncio.create_task(chats.close(second.id))
        await until(lambda: second.id not in chats.sessions)
        check(chats.holding(chat) is second, "a session still closing holds it")
        opening = [asyncio.create_task(reopen(app, chat)) for _ in range(2)]
        await asyncio.sleep(0.3)
        check(not any(o.done() for o in opening) and not chats.sessions, "reopening waits for the close to end")
        may_close.set()
        await closing
        answers = [await o for o in opening]
        check([s for s, _ in answers] == [200, 200] and len(chats.sessions) == 1 and not chats.closing,
              f"then 1 session holds it, also when asked twice at once ({[s for s, _ in answers]}, {len(chats.sessions)})")
        check(all(said_in(a) == ["one", "two"] for _, a in answers), "with the answer that was going on")
        await chats.close_all()

    asyncio.run(go())


def test_unsaved_chat_not_rolled_back() -> None:
    print("test_unsaved_chat_not_rolled_back")
    real = chatlog.save

    def full(*args):
        raise OSError("disk full")

    async def go():
        chats, app = service_of()
        session = await a_chat(chats, "one")
        chat = session._runtime.chat_id
        chatlog.save = full
        try:
            with endpoint([{"content": "Two."}]):
                await ask(session, "two")
            status, answer = await reopen(app, chat)
            check(status == 409 and answer == {"error": "the open chat could not be saved"} and list(chats.sessions) == [session.id]
                  and session._runtime.unsaved, f"when the save fails again, the open chat stays ({status}, {answer})")
        finally:
            chatlog.save = real
        status, answer = await reopen(app, chat)
        check(status == 200 and said_in(answer) == ["one", "two"] and answer["events"][-1] == {"type": "text", "delta": "Two."},
              f"else it is saved first ({status}, {answer})")
        check(list(chats.sessions) == [answer.get("id")] and answer.get("id") != session.id, "and 1 session holds it")
        await chats.close_all()

    asyncio.run(go())


def test_refusals() -> None:
    print("test_refusals")
    terminal = transcript(WIKIS["a"].root, entry="cli")
    of_b = transcript(WIKIS["b"].root)

    async def go():
        chats, _ = service_of()
        saved_b = (await a_chat(chats, "on b", wiki="b"))._runtime.chat_id
        await chats.close_all()
        chats, app = service_of()
        for chat, what in ((str(uuid.uuid4()), "an unknown Claude id"), ("0" * 16, "an unknown saved id"), (terminal, "a terminal session"),
                           ("../x", "a path"), (of_b, "a Claude chat of b"), (saved_b, "a saved chat of b")):
            status, answer = await reopen(app, chat, agent="claude")
            check(status == 404 and answer == {"error": "no such past chat"}, f"404: {what} ({status}, {answer})")
        status, _ = await reopen(app, of_b, wiki="nowhere", agent="claude")
        check(status == 404, f"404: a wiki that is not there ({status})")
        status, _ = await reopen(app, 7)
        check(status == 400, f"400: an id that is no text ({status})")
        check(not chats.sessions, "0 sessions opened")

        held = await a_chat(chats, "one")
        try:
            agents_toml('[agents.stand-in]\nkind = "claude-code"\nlabel = "Stand-in"\n')
            status, answer = await reopen(app, held._runtime.chat_id)
            check(status == 400 and answer == {"error": "this chat's agent is now another kind"}, f"400: its agent is now Claude Code ({status}, {answer})")
            agents_toml("")
            status, answer = await reopen(app, held._runtime.chat_id)
            check(status == 404 and "no agent 'stand-in'" in answer["error"], f"404: its agent is gone ({status}, {answer})")
        finally:
            agents_toml(STAND_IN)
        check(list(chats.sessions) == [held.id], "and its held session is still open")
        await chats.close_all()

    asyncio.run(go())


def test_lab_server_reopen() -> None:
    print("test_lab_server_reopen")
    folder = T / "home" / "remotes" / "lab"
    for release in (OLD, NEW):
        (folder / release).mkdir(parents=True)
    real_mirror, real_read, now = remote.mirror, chatlog.read, [OLD]
    note = {"type": "note", "text": "Pages updated since this chat"}

    def mirror(alias):
        """The server's pages as they are now, held as remote.mirror holds them."""
        pages = folder / now[0]
        with remote._HELD_LOCK:
            remote._HELD[str(pages)] = remote._HELD.get(str(pages), 0) + 1
        return remote.RemoteContext(alias=alias, url="https://lab.example", wiki="ac", title="AC", release=now[0], pages=pages)

    async def go():
        chats, app = service_of()
        session = chats.open("lab", "stand-in")
        with endpoint([{"content": "One."}]):
            await ask(session, "one")
        chat = session._runtime.chat_id
        status, answer = await reopen(app, chat, "lab")
        check(status == 200 and note not in answer["events"] and said_in(answer) == ["one"], f"the same pages: no line ({status}, {answer})")
        check(remote._HELD == {str(folder / OLD): 1}, f"held by the 1 session ({remote._HELD})")
        now[0] = NEW
        status, answer = await reopen(app, chat, "lab")
        check(status == 200 and chats.sessions[answer["id"]].start_root == folder / NEW and answer["events"][-1] == note,
              f"newer pages: the session is on them, and says so ({status}, {answer})")
        check(remote._HELD == {str(folder / NEW): 1}, f"the older pages are let go ({remote._HELD})")
        await chats.close_all()
        check(not remote._HELD, f"and the newer ones with the chat ({remote._HELD})")

        claude = transcript(folder / OLD)
        status, answer = await reopen(app, claude, "lab", agent="claude", mode="edit")
        check(status == 200 and answer["events"][-1] == note, f"a Claude chat says so too ({status}, {answer})")
        await ask(chats.sessions[answer["id"]], "go on")
        feed = Feed.made[-1]
        check(feed.options.resume == claude and feed.options.cwd == str(folder / NEW) and feed.queries[0].startswith(
            "(Now on the wiki AC.) [The user has now allowed this chat to change their documents"), f"and goes on there ({feed.queries})")
        await chats.close_all()

        reads = []

        def fails(place, chat_id):
            reads.append(chat_id)
            return real_read(place, chat_id) if len(reads) == 1 else None
        chatlog.read = fails
        status, _ = await reopen(app, chat, "lab")
        check(status == 404 and len(reads) == 2 and not remote._HELD and not chats.sessions,
              f"a read that fails after the mirror: the folder is let go ({status}, {remote._HELD})")
        chatlog.read = real_read
        status, _ = await reopen(app, claude, "lab")
        check(status == 400 and not remote._HELD, f"so it is when the agent is refused ({status}, {remote._HELD})")

    remote.mirror = mirror
    try:
        asyncio.run(go())
    finally:
        remote.mirror, chatlog.read = real_mirror, real_read


def test_list_route() -> None:
    print("test_list_route")
    shutil.rmtree(T / "claude", ignore_errors=True)
    shutil.rmtree(T / "home" / "chats", ignore_errors=True)

    async def go():
        chats, app = service_of()
        saved = await a_chat(chats, "one")
        saved_id = saved._runtime.chat_id
        await chats.close(saved.id)
        Feed.conversation = transcript(WIKIS["a"].root)
        session = chats.open("a", "claude")
        await ask(session, "what is known?")
        agents_toml("")
        try:
            status, answer = await request(app, "GET", "/api/wikis/a/agent/chats")
        finally:
            agents_toml(STAND_IN)
        listed = {c["id"]: c for c in answer.get("chats", [])}
        check(status == 200 and set(listed) == {Feed.conversation, saved_id}, f"both are listed ({status}, {answer})")
        claude, other = listed.get(Feed.conversation, {}), listed.get(saved_id, {})
        check(claude.get("session") == session.id and claude.get("label") == agents.BUILT_IN["claude"]["label"], f"the held one with its session ({claude})")
        check(other.get("session") == "" and other.get("label") == "stand-in", f"the other with none, and its agent's id ({other})")
        check(set(other) == {"id", "title", "agent", "label", "model", "updated", "session"}, f"the fields ({sorted(other)})")
        status, answer = await request(app, "GET", "/api/wikis/lab/agent/chats")
        check(status == 200 and answer == {"chats": []}, f"a lab server wiki's list needs no request to the server ({status}, {answer})")
        status, _ = await request(app, "GET", "/api/wikis/nowhere/agent/chats")
        check(status == 404, f"404: a wiki that is not there ({status})")
        await chats.close_all()

    asyncio.run(go())


if __name__ == "__main__":
    agents_toml(STAND_IN)
    test_saved_chat_goes_on()
    test_claude_chat_resumes()
    test_claude_chat_known_early()
    test_one_writer()
    test_unsaved_chat_not_rolled_back()
    test_refusals()
    test_lab_server_reopen()
    test_list_route()
    failed_checks = [msg for ok, msg in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed_checks)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed_checks else 0)

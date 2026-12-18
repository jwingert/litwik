"""Tests for a Claude Code chat whose output is read by one reader all the time (agents.ClaudeRuntime._read): the
tab's own turns, and turns sent from another device (Remote Control), which stream to the chat's watchers
(agents.Session.watch).

Run:  litwik's Python:  python tests/test_chat_remote.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), one small wiki `a`
with its knowledge base, and the documents folder. The SDK client is a stand-in whose receive_messages() stays open
and yields what the test feeds it: no Claude Code program is started and no model is loaded. Exit code 0 when every
check passes.
"""
from __future__ import annotations

import asyncio
import atexit
import contextlib
import io
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_chat_remote_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
for var in ("LITWIK_KB_DIR", "LITWIK_DB", "CLAUDE_CONFIG_DIR", "LITWIK_SPEND_DIR"):  # the ledger file stays in the temp LITWIK_HOME
    os.environ.pop(var, None)

ROOT = T / "wikis" / "a"
ROOT.mkdir(parents=True)
KB = T / "kb" / "a"
(ROOT / "wiki.toml").write_text(f'name = "a"\ntitle = "A"\n\n[kb]\ndir = "{KB.as_posix()}"\n', encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(ROOT / "wiki.toml")  # common.py reads the active wiki when it is imported

import claude_agent_sdk  # noqa: E402
from claude_agent_sdk import AssistantMessage, ResultMessage, SystemMessage, TextBlock, UserMessage  # noqa: E402

from litwik import agents, build, common, config  # noqa: E402

ROOT_B = T / "wikis" / "b"
ROOT_B.mkdir(parents=True)
(ROOT_B / "wiki.toml").write_text(f'name = "b"\ntitle = "B"\n\n[kb]\ndir = "{(T / "kb" / "b").as_posix()}"\n', encoding="utf-8")
WIKI = config.load(ROOT / "wiki.toml")
WIKI_B = config.load(ROOT_B / "wiki.toml")
for wiki in (WIKI, WIKI_B):
    wiki.kb_dir.mkdir(parents=True, exist_ok=True)
    conn = common.connect(wiki.db_path)
    conn.executescript(build.SCHEMA)
    conn.commit()
    conn.close()

RESULTS: list[tuple[bool, str]] = []
GONE = "RuntimeError: Claude Code stopped answering; the next message starts it again."


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def said(text: str) -> AssistantMessage:
    return AssistantMessage(content=[TextBlock(text=text)], model="stand-in")


def result(cost: float = 0.0) -> ResultMessage:
    """A turn's end; `cost` is the session's running total in dollars, as Claude Code reports it."""
    return ResultMessage(subtype="success", duration_ms=5, duration_api_ms=4, is_error=False, num_turns=1, session_id="s",
                         total_cost_usd=cost, usage={"input_tokens": 3, "output_tokens": 2})


class Feed:
    """The SDK client: receive_messages() stays open and yields what is put on its queue (None ends it). A query is
    replayed as Claude Code does with --replay-user-messages, then answered with `answers` (the next canned list, or
    "answer" and a ResultMessage); "die" in a query ends receive_messages() after the replay."""
    made = 0

    def __init__(self, options=None, transport=None):
        Feed.made += 1
        self.options = options
        self.queue: asyncio.Queue = asyncio.Queue()
        self.queries: list = []
        self.answers: list[list] = []

    async def connect(self, prompt=None) -> None:
        pass

    async def query(self, prompt, session_id="default") -> None:
        self.queries.append(prompt)
        self.queue.put_nowait(UserMessage(content=prompt) if isinstance(prompt, str) else UserMessage(content=[TextBlock(text="(pictures)")]))
        if isinstance(prompt, str) and "die" in prompt:
            self.queue.put_nowait(None)
            return
        for message in self.answers.pop(0) if self.answers else [said("answer"), result()]:
            self.queue.put_nowait(message)

    async def receive_messages(self):
        while True:
            message = await self.queue.get()
            if message is None:
                return
            if isinstance(message, BaseException):  # the stream fails
                raise message
            yield message

    def feed(self, *messages) -> None:
        for message in messages:
            self.queue.put_nowait(message)

    async def interrupt(self) -> None:
        pass

    async def disconnect(self) -> None:
        self.queue.put_nowait(None)


def opened(mode: str = "read", served: dict | None = None) -> tuple[agents.Session, Feed]:
    """A Claude chat on wiki a whose client is a Feed, its reader running (call from a running event loop)."""
    session = agents.Session("a", WIKI, "claude", agents.BUILT_IN["claude"], "", mode, "http://127.0.0.1:9", served or {"a": WIKI})
    rt, feed = session._runtime, Feed()
    rt.client, rt.billed = feed, False
    rt.full = agents.full_tools(session.mode)
    rt.started = (agents.mode_of(session.mode) == "auto", agents.effort_of(getattr(session, "effort", "")))
    rt._reader = asyncio.create_task(rt._read())
    return session, feed


def watching(session: agents.Session) -> tuple[list[dict], asyncio.Task]:
    got: list[dict] = []

    async def read():
        async for event in session.watch():
            got.append(event)

    return got, asyncio.create_task(read())


async def settle(rounds: int = 40) -> None:
    """Let the reader catch up: the ledger of a turn's end is written in a worker thread."""
    for _ in range(rounds):
        await asyncio.sleep(0.01)


async def until(cond, timeout: float = 10) -> None:
    """Wait for `cond()` (a turn's end: its ledger is written in a worker thread), then settle."""
    for _ in range(int(timeout / 0.01)):
        if cond():
            break
        await asyncio.sleep(0.01)
    await settle(5)


async def tab(session: agents.Session, text: str, **kwargs) -> list[dict]:
    return [event async for event in session.turn(text, **kwargs)]


def texts(events: list[dict]) -> str:
    return "".join(e.get("delta", "") for e in events if e.get("type") == "text")


def test_options_replay() -> None:
    print("test_options_replay")
    seen: list = []

    async def go():
        session = agents.Session("a", WIKI, "claude", agents.BUILT_IN["claude"], "", "read", "http://127.0.0.1:9", {"a": WIKI})
        session._runtime.emit = lambda e: None
        real = claude_agent_sdk.ClaudeSDKClient
        claude_agent_sdk.ClaudeSDKClient = Feed
        try:
            await session._runtime._connect()
        finally:
            claude_agent_sdk.ClaudeSDKClient = real
        seen.append(session._runtime.client.options)
        await session.close()

    asyncio.run(go())
    extra = seen[-1].extra_args if seen else {}
    check("replay-user-messages" in extra and extra["replay-user-messages"] is None,
          f"Claude Code is started with --replay-user-messages, a flag with no value ({extra})")


def test_remote_turn_mirrored() -> None:
    print("test_remote_turn_mirrored")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        feed.feed(SystemMessage(subtype="init", data={"apiKeySource": "none"}), UserMessage(content="hi from phone"), said("answer"), result())
        await until(lambda: any(e["type"] == "done" for e in got))
        kinds = [e["type"] for e in got]
        check(kinds == ["state", "start", "user", "text", "done"], f"the watcher gets the other device's turn in order ({kinds})")
        check(len(got) == 5 and got[1].get("remote") is True and got[1].get("knowledge") == "auto", f"its start says it came from another device ({got[1:2]})")
        check(len(got) > 2 and got[2] == {"type": "user", "text": "hi from phone"}, f"then the message sent there ({got[2:3]})")
        check(texts(got) == "answer", f"then the answer ({texts(got)!r})")
        check(session.busy is False, "the chat is free once the turn has ended")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_idle_system_not_a_turn() -> None:
    print("test_idle_system_not_a_turn")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        feed.feed(SystemMessage(subtype="bridge_state", data={"state": "connected"}), SystemMessage(subtype="post_turn_summary", data={}))
        await settle()
        check([e["type"] for e in got] == ["state"], f"system messages with no turn start none ({got})")
        check(session.busy is False, "the chat stays free")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_local_turn_after_remote() -> None:
    print("test_local_turn_after_remote")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        feed.feed(UserMessage(content="first"), said("remote answer"), result())
        await until(lambda: any(e["type"] == "done" for e in got))
        feed.answers.append([said("local answer"), result(), UserMessage(content="again"), said("remote two"), result()])
        events = await tab(session, "local")
        await until(lambda: sum(e["type"] == "done" for e in got) == 2)
        check(texts(events) == "local answer", f"the tab turn gets its own answer only ({texts(events)!r})")
        check(texts(got) == "remote answerremote two", f"the watcher gets both other-device answers ({texts(got)!r})")
        check(events[-1]["type"] == "done", f"the tab turn ends with its own done ({events[-1:]})")
        check(session.busy is False, "the chat is free afterwards")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_replayed_local_message_dropped() -> None:
    print("test_replayed_local_message_dropped")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        events = await tab(session, "local")
        await settle()
        check(not [e for e in events if e["type"] == "user"], f"the tab's own message is not shown again ({events})")
        check(texts(events) == "answer" and events[-1]["type"] == "done", f"the turn is answered ({events})")
        check([e["type"] for e in got] == ["state"], f"the watcher gets nothing of a tab turn ({got})")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_phone_message_inside_tab_turn() -> None:
    print("test_phone_message_inside_tab_turn")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        feed.answers.append([said("one"), UserMessage(content="from phone"), said("two"), result()])
        events = await tab(session, "local")
        await settle()
        check({"type": "user", "text": "from phone", "remote": True} in events, f"the phone's message shows inside the tab turn ({events})")
        check(not [e for e in got if e["type"] == "start"], f"the watcher gets no start ({got})")
        check(texts(events) == "onetwo", f"the whole answer goes to the tab ({texts(events)!r})")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_remote_turn_busy() -> None:
    print("test_remote_turn_busy")

    async def go():
        session, feed = opened()
        feed.feed(UserMessage(content="from phone"), said("working"))
        await settle()
        check(session.busy, "a chat answering another device is busy")
        events = await tab(session, "x")
        check(events[:1] == [{"type": "error", "message": "This chat is still answering the last message."}],
              f"a tab message meanwhile is refused ({events[:1]})")
        check(feed.queries == [], f"and not sent ({feed.queries})")
        feed.feed(result())
        await until(lambda: not session.busy)
        check(not session.busy, "free once the other turn ends")
        await session.close()

    asyncio.run(go())


def test_remote_turn_approvals() -> None:
    print("test_remote_turn_approvals")
    from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

    async def go():
        session, feed = opened("full")
        got, task = watching(session)
        await settle()
        rt = session._runtime
        shown: list[dict] = []
        rt.emit = shown.append
        rt.owner = "other"
        rt._classified.set()  # (the reader would set it as it starts the other device's turn)
        allowed = await asyncio.wait_for(rt._ask("Write", {"file_path": "notes.md", "content": "x"}, None), 5)
        check(isinstance(allowed, PermissionResultAllow), f"full mode: a change is allowed without asking ({allowed})")
        session.mode = "read"
        denied = await asyncio.wait_for(rt._ask("Write", {"file_path": "notes.md", "content": "x"}, None), 5)
        check(isinstance(denied, PermissionResultDeny) and denied.message.startswith("This chat is read-only at the moment"),
              f"read mode: still refused ({denied})")
        asked = await asyncio.wait_for(rt._ask("AskUserQuestion", {"questions": [{"question": "Which?", "options": [{"label": "a"}]}]}, None), 5)
        check(isinstance(asked, PermissionResultDeny) and asked.message == agents.REMOTE_NO_QUESTIONS
              and asked.message == "The person is on another device and cannot answer questions here: ask in your reply instead.",
              f"a question is turned down: the person cannot answer it here ({asked})")
        await settle()
        check(not [e for e in shown + got if e.get("type") in ("permission", "question")] and not session.pending,
              f"nothing is put to the tab or the watchers ({shown}, {got})")
        rt._unclassify()
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_remote_turn_knowledge_auto() -> None:
    print("test_remote_turn_knowledge_auto")

    async def go():
        session, feed = opened()
        rt = session._runtime
        await tab(session, "local", knowledge="wiki")
        check(rt.knowledge == "wiki", f"the tab turn put its question to the wiki ({rt.knowledge})")
        feed.feed(UserMessage(content="from phone"), said("working"))
        await settle()
        check(rt.owner == "other" and rt.knowledge == "auto", f"the other device's turn runs with knowledge auto ({rt.owner}, {rt.knowledge})")
        feed.feed(result())
        await until(lambda: not session.busy)
        await session.close()

    asyncio.run(go())


def test_reader_gone() -> None:
    print("test_reader_gone")

    async def go():
        session, feed = opened()
        events = await asyncio.wait_for(tab(session, "die now"), 10)
        check(events and events[-1] == {"type": "error", "message": GONE}, f"the tab turn ends with the error ({events[-1:]})")
        made = Feed.made
        real = claude_agent_sdk.ClaudeSDKClient
        claude_agent_sdk.ClaudeSDKClient = Feed
        try:
            again = await asyncio.wait_for(tab(session, "hello"), 10)
        finally:
            claude_agent_sdk.ClaudeSDKClient = real
        check(Feed.made == made + 1 and session._runtime.client is not feed, f"the next message starts Claude Code again ({Feed.made - made})")
        check(texts(again) == "answer" and again[-1]["type"] == "done", f"and is answered ({again})")
        await session.close()

    asyncio.run(go())


def test_reader_end_logged() -> None:
    print("test_reader_end_logged")

    async def go():
        session, feed = opened()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            await asyncio.wait_for(tab(session, "die now"), 10)
        check("litwik: Claude Code's output stopped: the stream ended" in err.getvalue(), f"the end is on stderr ({err.getvalue()!r})")
        await session.close()
        session, feed = opened()
        rt = session._runtime
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            feed.feed(ValueError("bad json " + "x" * 400))
            await until(lambda: rt.broken)
        line = err.getvalue()
        check(line.startswith("litwik: Claude Code's output stopped: ValueError: bad json") and len(line.strip()) == 300,
              f"the failure's type and message are on stderr, capped ({line!r})")
        await session.close()

    asyncio.run(go())


def test_same_text_after_tab_turn() -> None:
    print("test_same_text_after_tab_turn")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        # right after the tab turn's end, a phone message with the very text the tab sent
        feed.answers.append([said("local answer"), result(), UserMessage(content="local"), said("remote answer"), result()])
        events = await tab(session, "local")
        await until(lambda: any(e["type"] == "done" for e in got))
        check(texts(events) == "local answer", f"the tab turn gets its own answer ({texts(events)!r})")
        kinds = [e["type"] for e in got]
        check(kinds == ["state", "start", "user", "text", "done"] and texts(got) == "remote answer",
              f"the phone message with the tab's text is a turn of its own, for the watchers ({got})")
        check(session.busy is False, "the chat is free afterwards")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_broken_closed_before_spend_check() -> None:
    print("test_broken_closed_before_spend_check")

    async def go():
        session, feed = opened()
        rt = session._runtime
        rt.broken, rt.billed = True, True
        real = agents.spend.left
        agents.spend.left = lambda *a, **k: 0
        try:
            events = await asyncio.wait_for(tab(session, "hello"), 10)
        finally:
            agents.spend.left = real
        check(events and events[1]["type"] == "error" and events[1]["message"].startswith("Not sent:"),
              f"the month's limit refuses the message ({events[1:2]})")
        check(rt.client is None and rt._reader is None and rt.broken is False and feed.queries == [],
              f"the broken Claude Code is closed first ({rt.client}, {rt.broken})")
        await session.close()

    asyncio.run(go())


def test_remote_events_while_tab_drains() -> None:
    print("test_remote_events_while_tab_drains")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        rt = session._runtime
        session._turning, rt.owner = True, "other"  # a tab turn still turning its last messages, a remote turn begun
        session._put({"type": "wiki", "wiki": "a", "title": "A"})
        await settle(3)
        check({"type": "wiki", "wiki": "a", "title": "A"} in got and session._events.empty(),
              f"an event of the other device's turn goes to the watchers, not the tab ({got})")
        session._put_tab({"type": "done"})
        await settle(3)
        check(session._events.qsize() == 1 and {"type": "done"} not in got, "the tab's own events still go to the tab")
        session._turning, rt.owner = False, ""
        while not session._events.empty():
            session._events.get_nowait()
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_pending_wiki_after_remote_turn() -> None:
    print("test_pending_wiki_after_remote_turn")

    async def go():
        session, feed = opened(served={"a": WIKI, "b": WIKI_B})
        got, task = watching(session)
        await settle()
        feed.feed(UserMessage(content="from phone"), said("working"))
        await settle()
        chosen = session.switch("b")
        check(chosen.get("pending") is True, f"a wiki chosen during the other device's turn waits ({chosen})")
        feed.feed(result())
        await until(lambda: any(e["type"] == "wiki" for e in got))
        check(session.wiki_name == "b" and session._runtime.owner == "", f"taken once the turn ends ({session.wiki_name})")
        kinds = [e["type"] for e in got]
        check(kinds[-2:] == ["done", "wiki"] and session._events.empty(), f"its event goes to the watchers, after done ({kinds})")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_watch_closed() -> None:
    print("test_watch_closed")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        await session.close()
        await asyncio.wait_for(task, 5)
        check(got and got[-1] == {"type": "closed"}, f"a watcher's last event is closed ({got})")
        check(task.done() and not session._watchers, "and its iterator ends")

    asyncio.run(go())


def test_second_phone_message_in_remote_turn() -> None:
    print("test_second_phone_message_in_remote_turn")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        feed.feed(UserMessage(content="first"), UserMessage(content="second"),
                  UserMessage(content=[TextBlock("third")]), said("answer"), result())
        await until(lambda: any(e["type"] == "done" for e in got))
        users = [e for e in got if e["type"] == "user"]
        check(users == [{"type": "user", "text": "first"}, {"type": "user", "text": "second"}, {"type": "user", "text": "third"}],
              f"every message sent there during the turn reaches the watchers ({users})")
        check([e["type"] for e in got].count("start") == 1, "in the one turn")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_ledger_in_order() -> None:
    print("test_ledger_in_order")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        rt = session._runtime
        logged: list = []
        real = rt._ledger

        async def ledger(message):
            logged.append(message.total_cost_usd)
            await real(message)

        rt._ledger = ledger
        recorded: list = []  # what the ledger writes, in order: (dollars since the last entry, wiki, tool)
        real_record, real_unbilled = agents.spend.record, agents.spend.record_unbilled

        def chat_total() -> float:  # what the ledger file holds for wiki a: billed dollars and the estimate on a plan
            return agents.spend.spent()["by_wiki"].get("a", 0.0) + agents.spend.unbilled(wiki="a")["estimated_usd"]

        def record(wiki, tool, model, input_tokens, output_tokens=0, usd=None, **kwargs):
            recorded.append((usd, wiki, tool))
            real_record(wiki, tool, model, input_tokens, output_tokens, usd, **kwargs)

        def record_unbilled(wiki, tool, model, input_tokens, output_tokens=0, usd=None, **kwargs):
            recorded.append((usd, wiki, tool))
            real_unbilled(wiki, tool, model, input_tokens, output_tokens, usd, **kwargs)

        before = chat_total()
        agents.spend.record, agents.spend.record_unbilled = record, record_unbilled
        try:
            # the tab turn's end (running total 1), then at once a turn from another device (running total 2)
            feed.answers.append([said("local answer"), result(1.0), UserMessage(content="phone"), said("remote answer"), result(2.0)])
            events = await tab(session, "local")
            await until(lambda: any(e["type"] == "done" for e in got) and len(recorded) >= 2)
        finally:
            agents.spend.record, agents.spend.record_unbilled = real_record, real_unbilled
        check(logged == [1.0, 2.0], f"the ledger takes the tab's end first ({logged})")
        check(recorded == [(1.0, "a", "chat"), (1.0, "a", "chat")], f"each turn's cost is recorded once, in order ({recorded})")
        after = chat_total()
        check(abs(after - before - 2.0) < 1e-9, f"the ledger file's total for the chat grows by 2 ({before} -> {after})")
        check(texts(events) == "local answer" and texts(got) == "remote answer", f"each turn its own answer ({texts(events)!r}, {texts(got)!r})")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_remote_starts_before_query() -> None:
    print("test_remote_starts_before_query")

    async def go(restart: bool):
        session, feed = opened()
        rt = session._runtime
        reader = rt._reader
        if restart:  # the tab's turn would start Claude Code again (its tools changed): the restart must not end the other turn
            rt.full = not rt.full
        turn = session.turn("x", knowledge="papers")
        first = await turn.__anext__()  # Session.turn's busy check has passed: its start is out
        rt.owner, rt.knowledge = "other", "auto"  # a turn from another device starts before the tab's message is sent (Do 6)
        events = []

        async def rest():
            async for event in turn:
                events.append(event)

        with contextlib.suppress(asyncio.TimeoutError):  # (a tab turn that waits for an answer never ends)
            await asyncio.wait_for(rest(), 10)
        check(first["type"] == "start", f"the tab turn started ({first})")
        check(events == [{"type": "error", "message": "This chat is still answering the last message."},
                         {"type": "done", "duration_ms": 0, "usage": {}, "stopped": False}],
              f"the tab's events are the refusal and done (restart {restart}: {events})")
        check(feed.queries == [], f"nothing is sent ({feed.queries})")
        check(rt.knowledge == "auto", f"the other device's turn keeps its knowledge (restart {restart}: {rt.knowledge})")
        check(rt.client is feed and rt._reader is reader and not reader.done() and rt.owner == "other",
              f"Claude Code and its reader go on with the other device's turn (restart {restart})")
        rt.owner = ""
        await session.close()

    real = claude_agent_sdk.ClaudeSDKClient
    claude_agent_sdk.ClaudeSDKClient = Feed  # (a restart that went ahead would start a stand-in, never Claude Code)
    try:
        asyncio.run(go(False))
        asyncio.run(go(True))
    finally:
        claude_agent_sdk.ClaudeSDKClient = real


def test_reader_gone_before_query() -> None:
    print("test_reader_gone_before_query")

    async def go():
        session, feed = opened()
        rt = session._runtime
        rt.billed = True
        loop = asyncio.get_running_loop()

        def left(*a, **k):  # the reader ends while the month's limit is read
            loop.call_soon_threadsafe(feed.queue.put_nowait, None)
            for _ in range(200):
                if rt.broken:
                    break
                time.sleep(0.01)
            return 100.0

        real = agents.spend.left
        agents.spend.left = left
        try:
            events = await asyncio.wait_for(tab(session, "hello"), 10)
        finally:
            agents.spend.left = real
        check(events and events[-1] == {"type": "error", "message": GONE}, f"the tab turn ends with the error ({events[-1:]})")
        check(feed.queries == [], f"nothing is sent ({feed.queries})")
        rt.billed = False
        made = Feed.made
        real_client = claude_agent_sdk.ClaudeSDKClient
        claude_agent_sdk.ClaudeSDKClient = Feed
        try:
            again = await asyncio.wait_for(tab(session, "hello"), 10)
        finally:
            claude_agent_sdk.ClaudeSDKClient = real_client
        check(Feed.made == made + 1 and rt.client is not feed, f"the next message starts Claude Code again ({Feed.made - made})")
        check(texts(again) == "answer" and again[-1]["type"] == "done", f"and is answered ({again})")
        await session.close()

    asyncio.run(go())


def test_rate_limit_not_a_turn() -> None:
    print("test_rate_limit_not_a_turn")
    from claude_agent_sdk import RateLimitEvent
    from claude_agent_sdk.types import RateLimitInfo

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        feed.feed(RateLimitEvent(rate_limit_info=RateLimitInfo(status="allowed_warning"), uuid="u", session_id="s"))
        await settle()
        check([e["type"] for e in got] == ["state"], f"a rate-limit event with no turn starts none ({got})")
        check(session.busy is False, "the chat stays free")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_tab_wiki_switch_before_remote_turn() -> None:
    print("test_tab_wiki_switch_before_remote_turn")

    async def go():
        session, feed = opened(served={"a": WIKI, "b": WIKI_B})
        got, task = watching(session)
        await settle()
        rt = session._runtime
        at_start: list = []
        real_start = rt._start_other

        def start_other(text):  # the wiki the chat is on as the other device's turn starts
            at_start.append(session.wiki_name)
            real_start(text)

        rt._start_other = start_other
        # the tab's answer; the person switches to wiki b while it runs (the switch waits: pending); its ResultMessage,
        # then at once a turn from another device
        feed.answers.append([said("local answer")])
        running = asyncio.create_task(tab(session, "local"))
        await until(lambda: rt.owner == "tab")
        chosen = session.switch("b")
        feed.feed(result(), UserMessage(content="phone"), said("remote answer"), result())
        events = await asyncio.wait_for(running, 5)
        await until(lambda: any(e["type"] == "done" for e in got))
        kinds = [e["type"] for e in events]
        check(chosen.get("pending") is True, f"the switch waits for the tab turn's end ({chosen})")
        check("wiki" in kinds and kinds.index("wiki") < kinds.index("done") and kinds[-1] == "done",
              f"the switch's event is on the tab's stream before its done ({kinds})")
        check(at_start == ["b"], f"the wiki is switched before the other device's turn starts ({at_start})")
        check(not [e for e in got if e["type"] == "wiki"], f"the watcher gets no switch event ({got})")
        check(texts(got) == "remote answer", f"the other device's turn is answered ({texts(got)!r})")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_callback_waits_for_turn() -> None:
    print("test_callback_waits_for_turn")
    from claude_agent_sdk import PermissionResultAllow

    async def go():
        session, feed = opened("full")
        got, task = watching(session)
        await settle()
        rt = session._runtime
        shown: list[dict] = []
        rt.emit = shown.append
        asking = asyncio.create_task(rt._ask("Write", {"file_path": "notes.md", "content": "x"}, None))
        await settle()
        check(not asking.done() and rt.owner == "", "the check waits while no turn is known")
        feed.feed(UserMessage(content="from phone"))
        allowed = await asyncio.wait_for(asking, 5)
        check(isinstance(allowed, PermissionResultAllow), f"once the reader reads the other device's message, the change is allowed ({allowed})")
        check(not [e for e in shown if e.get("type") == "permission"] and not session.pending,
              f"no permission event on the tab's stream ({shown})")
        feed.feed(result())
        await until(lambda: rt.owner == "")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_callback_unclassified_denies() -> None:
    print("test_callback_unclassified_denies")
    from claude_agent_sdk import PermissionResultDeny

    async def go():
        session, feed = opened("full")
        rt = session._runtime
        real = agents.CLASSIFY_WAIT_S
        agents.CLASSIFY_WAIT_S = 0.2  # (10 s in the service)
        try:
            denied = await asyncio.wait_for(rt._ask("Write", {"file_path": "notes.md", "content": "x"}, None), 5)
            guarded = await asyncio.wait_for(rt._guard({"tool_name": "Read", "tool_input": {"file_path": "x"}}, None, None), 5)
        finally:
            agents.CLASSIFY_WAIT_S = real
        check(isinstance(denied, PermissionResultDeny) and denied.message == agents.UNCLASSIFIED
              and denied.message == "litwik could not tell which device this turn came from; send the message again.",
              f"a check while no turn is known is denied with the retry note ({denied})")
        out = guarded.get("hookSpecificOutput", {})
        check(out.get("permissionDecision") == "deny" and out.get("permissionDecisionReason") == agents.UNCLASSIFIED,
              f"the guard denies the same way ({guarded})")
        await session.close()

    asyncio.run(go())


def test_ledger_not_awaited_by_reader() -> None:
    print("test_ledger_not_awaited_by_reader")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        rt = session._runtime
        release = asyncio.Event()
        logged: list = []

        async def ledger(message):  # a ledger write that blocks until released
            await release.wait()
            logged.append(message.total_cost_usd)

        rt._ledger = ledger
        feed.answers.append([said("local answer"), result(1.0), UserMessage(content="phone"), said("remote answer"), result(2.0)])
        events = await asyncio.wait_for(tab(session, "local"), 5)
        await until(lambda: any(e["type"] == "done" for e in got))
        check(any(e["type"] == "start" for e in got) and logged == [],
              f"the other device's turn started while the ledger was still blocked ({[e['type'] for e in got]}, {logged})")
        check(texts(events) == "local answer" and texts(got) == "remote answer", "each turn got its answer meanwhile")
        release.set()
        await until(lambda: len(logged) == 2)
        check(logged == [1.0, 2.0], f"after release the ledger holds both costs, the tab's first ({logged})")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


def test_tab_message_taken_into_remote_turn() -> None:
    print("test_tab_message_taken_into_remote_turn")

    async def go():
        session, feed = opened()
        got, task = watching(session)
        await settle()
        rt = session._runtime
        real_query = feed.query

        async def query(prompt, session_id="default"):
            # a message from another device reached Claude Code just before the tab's: it starts its turn first, and
            # the tab's message is taken into that turn
            feed.queries.append(prompt)
            feed.feed(UserMessage(content="from phone"), UserMessage(content=prompt), said("remote answer"), result())

        feed.query = query
        events = await asyncio.wait_for(tab(session, "local"), 5)
        await until(lambda: any(e["type"] == "done" for e in got))
        feed.query = real_query
        check(events[-2:] == [{"type": "error", "message": "This message went into the turn sent from another device; its answer shows there."},
                              {"type": "done", "duration_ms": 0, "usage": {}, "stopped": False}],
              f"the tab's turn ends with the note and done ({events[-2:]})")
        check(agents.TAKEN_IN == events[-2]["message"], "the note is TAKEN_IN")
        users = [e for e in got if e["type"] == "user"]
        check(users == [{"type": "user", "text": "from phone"}, {"type": "user", "text": "local"}],
              f"the watcher gets the tab's text as a user message ({users})")
        check(texts(got) == "remote answer" and not texts(events), f"the answer shows in the other device's turn ({texts(got)!r})")
        check(rt._sent is None and rt.owner == "" and not session.busy, "the replay is used once; the chat is free afterwards")
        await session.close()
        await asyncio.wait_for(task, 5)

    asyncio.run(go())


if __name__ == "__main__":
    test_options_replay()
    test_remote_turn_mirrored()
    test_idle_system_not_a_turn()
    test_local_turn_after_remote()
    test_replayed_local_message_dropped()
    test_phone_message_inside_tab_turn()
    test_remote_turn_busy()
    test_remote_turn_approvals()
    test_remote_turn_knowledge_auto()
    test_reader_gone()
    test_reader_end_logged()
    test_watch_closed()
    test_same_text_after_tab_turn()
    test_broken_closed_before_spend_check()
    test_remote_events_while_tab_drains()
    test_pending_wiki_after_remote_turn()
    test_second_phone_message_in_remote_turn()
    test_ledger_in_order()
    test_remote_starts_before_query()
    test_reader_gone_before_query()
    test_rate_limit_not_a_turn()
    test_tab_wiki_switch_before_remote_turn()
    test_callback_waits_for_turn()
    test_callback_unclassified_denies()
    test_ledger_not_awaited_by_reader()
    test_tab_message_taken_into_remote_turn()
    failed = [msg for ok, msg in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)

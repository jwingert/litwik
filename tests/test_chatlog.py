"""Tests for past chats (chatlog.py): the Claude Code chats litwik started on a wiki, and the chats with other agents it
saved, listed and read back.

Run:  litwik's Python:  python tests/test_chatlog.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), the documents folder
and Claude Code's folder (CLAUDE_CONFIG_DIR), where the transcripts are written by hand. No Claude Code is started and
nothing goes over the network: the other agents' endpoint is a stand-in for agents._request. Exit code 0 when every check passes.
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
import time
import uuid
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_chatlog_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ["CLAUDE_CONFIG_DIR"] = str(T / "claude")
for var in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)
(T / "wikis" / "main").mkdir(parents=True)
(T / "wikis" / "main" / "wiki.toml").write_text(f'name = "main"\ntitle = "Main"\n\n[kb]\ndir = "{(T / "kb").as_posix()}"\n', encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(T / "wikis" / "main" / "wiki.toml")  # common.py reads the active wiki when it is imported

from litwik import agents, chatlog, config, keyfiles, remote, spend  # noqa: E402
from litwik.chatlog import Place  # noqa: E402

RELEASE = "20261220-101500-ab12"
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def said(content, cwd: Path | str, mode="default", entry="sdk-py", **more) -> dict:
    """A user record as Claude Code writes it."""
    return {"type": "user", "uuid": str(uuid.uuid4()), "isSidechain": False, "message": {"role": "user", "content": content},
            "cwd": str(cwd), "permissionMode": mode, "entrypoint": entry, **more}


def answered(*blocks: dict, **more) -> dict:
    return {"type": "assistant", "uuid": str(uuid.uuid4()), "isSidechain": False, "message": {"role": "assistant", "content": list(blocks)}, **more}


def transcript(folder: Path | str, records: list, updated: int = 1_700_000_000) -> str:
    """Write a transcript into the project folder of the working folder `folder`; its chat id. A str is a raw line."""
    chat = str(uuid.uuid4())
    path = agents._claude_dir() / "projects" / agents._project_slug(folder) / f"{chat}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in records), encoding="utf-8")
    os.utime(path, (updated, updated))
    return chat


def ids(place: Place) -> list[str]:
    return [c["id"] for c in chatlog.claude_chats(place)]


def test_lists_only_litwik_chats() -> None:
    print("test_lists_only_litwik_chats")
    root = T / "wikis" / "listed"
    place = Place(root)
    check(chatlog.claude_chats(place) == [], "a wiki with no project folder has no chats")
    queued = {"type": "queue-operation", "operation": "enqueue"}
    older = transcript(root, ["not json", "[1]", queued, said("what is  known\nabout tones? " + "x" * 100, root)], 1_700_000_000)
    newer = transcript(root, [said([{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}], root, "auto")], 1_700_000_100)
    terminal = transcript(root, [said("hello", root, entry="cli")])
    builder = transcript(root, [said("read this paper", root, "dontAsk")])
    transcript(root, [])
    transcript(root, [said("hello", root, mode=None)])
    folder = agents._claude_dir() / "projects" / agents._project_slug(root)
    (folder / "notes.jsonl").write_text(json.dumps(said("hello", root)) + "\n", encoding="utf-8")
    (folder / f"{uuid.uuid4()}.jsonl").mkdir()
    listed = chatlog.claude_chats(place)
    check([c["id"] for c in listed] == [newer, older], "the two litwik chats, newest first")
    check(listed[0] == {"id": newer, "title": "Image", "agent": "claude", "model": "", "updated": 1_700_000_100_000}, "a chat begun with a picture alone")
    check(listed[1]["title"] == ("what is known about tones? " + "x" * 100)[:80], "a title is one line of 80 characters")
    check(chatlog.read_claude(place, terminal) is None, "a terminal session is not read")
    check(chatlog.read_claude(place, builder) is None, "a wiki builder's run is not read")
    check(chatlog.read_claude(place, "notes") is None and chatlog.read_claude(place, f"../{folder.name}/{older}") is None, "nor a name that is no chat id")
    check(chatlog.read_claude(place, older) is not None, "a litwik chat is read")
    for field, value in (("permissionMode", 12), ("permissionMode", None), ("cwd", []), ("cwd", None), ("entrypoint", {}), ("entrypoint", None),
                         ("uuid", []), ("uuid", None), ("isMeta", 1), ("isSidechain", "true"), ("isCompactSummary", None)):
        chat = transcript(root, [{**said("odd", root), field: value}, said("hello", root)])
        titles = [c["title"] for c in chatlog.claude_chats(place) if c["id"] == chat]
        past = chatlog.read_claude(place, chat)
        check(titles == ["hello"] and past is not None and past.events == [{"type": "said", "text": "hello", "images": []}],
              f"a record whose {field} is {value!r} is skipped, in the list and in the chat")
    no_mode = said("hello", root)
    del no_mode["permissionMode"]
    transcript(root, [no_mode, said("hello", root)])
    transcript(root, [said("hello", root, entry="cli"), said("hello", root)])
    check(len(ids(place)) == 13, "a terminal session a litwik message follows is still left out, as is a chat begun with no mode")


def test_other_folder_same_slug() -> None:
    print("test_other_folder_same_slug")
    dash, line = T / "wikis" / "a-b", T / "wikis" / "a_b"
    check(agents._project_slug(dash) == agents._project_slug(line), "the two wikis share a project folder")
    one, other = transcript(dash, [said("one", dash)]), transcript(line, [said("other", line)])
    check(ids(Place(dash)) == [one], "a-b lists its own")
    check(ids(Place(line)) == [other], "a_b lists its own")
    check(chatlog.read_claude(Place(dash), other) is None, "and does not read the other's")
    moved = transcript(dash, [said("before the new name", T / "wikis" / "old")])
    check(moved in ids(Place(dash)), "a chat from the wiki's former name is listed under a-b")
    transcript(dash, [said("odd", "a\0b")])
    check(sorted(ids(Place(dash))) == sorted([one, moved]), "a cwd that is no path is left out")


def lab_chats() -> tuple[str, Path]:
    """A chat on the lab server wiki `lab` and one on `lab-ac`; the id and the release folder of the first."""
    pages = config.home() / "remotes" / "lab" / RELEASE
    other = config.home() / "remotes" / "lab-ac" / RELEASE
    transcript(other, [said("on lab-ac", other)])
    return transcript(pages, [said("on lab", pages)]), pages


def test_lab_server_chats() -> None:
    print("test_lab_server_chats")
    place = Place(None, "lab", "https://lab.example", "ac", RELEASE)
    chat, pages = lab_chats()
    transcript(pages.parent, [said("not in a release", pages.parent)])
    transcript(pages / "wiki", [said("below a release", pages / "wiki")])
    check(ids(place) == [chat], "lab lists its own chat only")
    past = chatlog.read_claude(place, chat)
    check(past is not None and past.release == RELEASE, "with the release it read")
    newer = "20261221-090000-cd34"
    resumed = transcript(pages, [said("on lab", pages), said("go on", pages.parent / newer / "wiki"), said("and on", T)])
    past = chatlog.read_claude(place, resumed)
    check(past is not None and past.release == newer, "a chat that went on has the last release")
    was = os.environ["LITWIK_HOME"]
    os.environ["LITWIK_HOME"] = str(T / ("h" * 120) / ("k" * 120))
    try:
        chat, _ = lab_chats()
        check(ids(place) == [chat], "the same under a home folder whose name is cut and hashed")
    finally:
        os.environ["LITWIK_HOME"] = was


def test_cleaned() -> None:
    print("test_cleaned")
    view = '[The user is writing the document "review" in the app. Also: the document "review" is open; the user has selected this text: "one\n\ntwo [@a-2014-x]"]'
    sent = agents.unmentioned("(Now on the wiki A.) " + agents.CLAUDE_TURN_NOTE["papers"] + "ask @name\n\n" + view)
    check(agents.JOINER in sent, "the message holds a joiner")
    check(chatlog.cleaned(sent) == "ask @name", "the notes, the joiner and the view are dropped")
    notes = [*agents.CLAUDE_TURN_NOTE.values(), *agents.CLAUDE_MODE_NOTE.values(), agents.CLAUDE_REMOTE_EDIT_NOTE]
    check(all(chatlog.cleaned(note + "hello") == "hello" for note in notes), "each note agents.py puts before a message is dropped")
    check(chatlog.cleaned("".join(notes) + "hello") == "hello", "and all of them together")
    check(chatlog.cleaned(agents.unmentioned("/config")) == "/config", "a joiner at the very start is dropped")
    check(chatlog.cleaned("[a list] of mine") == "[a list] of mine", "a typed bracket stays")
    check(chatlog.cleaned(view) == "", "a view alone leaves nothing")
    command = "<command-name>/plan</command-name>\n            <command-message>plan</command-message>\n            <command-args>{}</command-args>"
    check(chatlog.cleaned(command.format("x")) == "/plan x", "a command with its arguments")
    check(chatlog.cleaned(command.format("x\n\n" + view)) == "/plan x", "the view sent with a command is dropped")
    check(chatlog.cleaned(command.format("")) == "/plan", "a command with empty arguments")
    check(chatlog.cleaned("<command-message>echo-word</command-message>\n<command-name>/echo-word</command-name>") == "/echo-word", "a skill")


def test_read_claude_events() -> None:
    print("test_read_claude_events")
    root = T / "wikis" / "read"
    first = said("find tones", root)
    picture = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}
    failed = [{"type": "text", "text": "no " + "x" * 400}]
    chat = transcript(root, [
        said("a mode that is no text", root, mode=12),
        first,
        answered({"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "Searching."}),
        answered({"type": "tool_use", "id": "t1", "name": "Grep", "input": {"pattern": "tone"}}),
        {**said("x", root), "message": "not an object"},  # what was said before it stays
        said([{"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": failed}], root),
        said("a subagent's prompt", root, isSidechain=True),
        answered({"type": "text", "text": "a subagent's answer"}, isSidechain=True),
        said("This session is being continued", root, isCompactSummary=True),
        said("a caveat", root, isMeta=True),
        first,  # the same record again
        said([{"type": "text", "text": 3}], root),
        said(["not a block"], root),
        said([{"type": 5}, {"type": "text", "text": "a block whose type is no text"}], root),
        said([{"type": "image", "source": {"type": None}}], root),
        said([{"type": "tool_result", "tool_use_id": "t1", "is_error": "false", "content": "odd"}], root),
        answered({"type": "text", "text": "a flag that is no boolean"}, isSidechain="true"),
        said("<task-notification>done</task-notification>", root),
        said("<local-command-stdout>ok</local-command-stdout>", root),
        said([{"type": "text", "text": "and "}, {"type": "text", "text": "this"}, picture], root),
        answered({"type": "tool_use", "id": "t2", "name": "Read", "input": {}}),
        said([{"type": "tool_result", "tool_use_id": "t2", "content": "text"}], root),
        said([{"type": "text", "text": "[Request interrupted by user]"}], root),
    ])
    past = chatlog.read_claude(Place(root), chat)
    check(past is not None, "the chat is read")
    if past is None:
        return
    expected = [
        {"type": "said", "text": "find tones", "images": []},
        {"type": "text", "delta": "Searching."},
        {"type": "tool", "id": "t1", "name": "Grep", "input": {"pattern": "tone"}},
        {"type": "tool_result", "id": "t1", "ok": False, "summary": json.dumps(failed)[:300]},
        {"type": "said", "text": "and this", "images": ["data:image/png;base64,QUJD"]},
        {"type": "tool", "id": "t2", "name": "Read", "input": {}},
        {"type": "tool_result", "id": "t2", "ok": True, "summary": "text"},
        {"type": "note", "text": "Stopped"},
    ]
    check(past.events == expected, "its events, in order")
    if past.events != expected:
        print(json.dumps(past.events, indent=1))
    check((past.id, past.kind, past.agent, past.model, past.release) == (chat, "claude-code", "", "", ""), "what the chat is")
    check(past.messages == past.said == past.failed == [], "Claude Code keeps the conversation itself")


# an openai-compatible endpoint that is never reached: endpoint() answers in its place
SPEC = {"kind": "openai-compatible", "label": "stand-in", "base_url": "http://127.0.0.1:9/v1"}
CALL = {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "no_such_tool", "arguments": '{"q": 1}'}}]}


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


def a_wiki(name: str) -> config.Wiki:
    root = T / "wikis" / name
    root.mkdir(parents=True, exist_ok=True)
    (root / "wiki.toml").write_text(f'name = "{name}"\n\n[kb]\ndir = "{(T / "kb" / name).as_posix()}"\n', encoding="utf-8")
    return config.load(root / "wiki.toml")


def a_chat(wikis: dict[str, config.Wiki], name: str, context=None) -> agents.Session:
    return agents.Session(name, wikis.get(name), "stand-in", SPEC, "m", "read", "http://127.0.0.1:9", wikis, remote=context)


async def ask(session: agents.Session, text: str, **more) -> list[dict]:
    async def read():
        return [event async for event in session.turn(text, **more)]
    return await asyncio.wait_for(read(), 60)


def test_turn_is_saved() -> None:
    print("test_turn_is_saved")
    wikis = {"saved": a_wiki("saved")}
    place = Place(wikis["saved"].root)

    async def go():
        session = a_chat(wikis, "saved")
        rt = session._runtime
        check(session.place() == place and not rt.unsaved and not session.working, "a new chat: nothing to save")
        await rt.keep()
        check(chatlog.chats(place) == [], "a chat in which nothing was said is not saved")
        during = []
        with endpoint([lambda: during.append((session.working, rt.unsaved)), CALL], [{"content": "None found."}]):
            await ask(session, "find  tones", images=[{"media": "image/png", "data": "QUJD"}])
        check(during == [(True, True)], f"while it answers it is working, and unsaved ({during})")
        check(not session.working and not rt.unsaved, "afterwards it is neither")
        await session.close()
        return rt

    rt = asyncio.run(go())
    files = list((T / "home" / "chats").iterdir())
    check([p.name for p in files] == [f"{rt.chat_id}.json"], f"one file ({files})")
    if os.name != "nt":
        check(files[0].stat().st_mode & 0o777 == 0o600 and files[0].parent.stat().st_mode & 0o777 == 0o700, "private, in a private folder")
    listed = chatlog.chats(place)
    check(listed == [{"id": rt.chat_id, "title": "find tones", "agent": "stand-in", "model": "m",
                      "updated": files[0].stat().st_mtime_ns // 1_000_000}], f"listed by what was typed ({listed})")
    past = chatlog.read(place, rt.chat_id)
    check(past is not None, "the chat is read")
    if past is None:
        return
    result = past.events[2].get("summary", "") if len(past.events) > 2 else ""
    check(result != "" and past.events == [
        {"type": "said", "text": "find  tones", "images": ["data:image/png;base64,QUJD"]},
        {"type": "tool", "id": "c1", "name": "no_such_tool", "input": {"q": 1}},
        {"type": "tool_result", "id": "c1", "ok": False, "summary": result},
        {"type": "text", "delta": "None found."}], f"its events ({past.events})")
    check((past.kind, past.agent, past.model, past.said, past.failed) == ("openai-compatible", "stand-in", "m", [1], [3]), "what the chat is")
    check(past.messages == [{"role": "system", "content": ""}, *rt.messages[1:]], "the conversation, without the system message's text")
    check(chatlog.read(place, "../" + rt.chat_id) is None and chatlog.read(place, "0" * 16) is None, "any other id is no chat")
    chat = transcript(place.root, [said("in Claude", place.root)])
    check([c["id"] for c in chatlog.chats(place)] == [rt.chat_id, chat], "listed together with Claude's chats, newest first")
    check(chatlog.read(place, chat).kind == "claude-code", "a Claude chat is read by its id")


def test_stopped_call_is_answered() -> None:
    print("test_stopped_call_is_answered")
    wikis = {"stopped": a_wiki("stopped")}

    async def go():
        session = a_chat(wikis, "stopped")
        rt = session._runtime
        with endpoint([CALL, rt.stop.set, {}]):
            await ask(session, "find tones")
        check(rt.messages[-1] == {"role": "tool", "tool_call_id": "c1", "content": "Stopped."}, f"the last message ({rt.messages[-1]})")
        with endpoint([{"content": "Hello."}]) as sent:
            await ask(session, "again")
        check([m["role"] for m in sent[0]["messages"]] == ["system", "user", "assistant", "tool", "user"], "it is answered once")
        await session.close()
        return rt

    rt = asyncio.run(go())
    past = chatlog.read(Place(wikis["stopped"].root), rt.chat_id)
    calls = {c["id"] for m in past.messages for c in m.get("tool_calls", [])}
    open_calls = calls - {m.get("tool_call_id") for m in past.messages}
    check(calls == {"c1"} and len(open_calls) == 0, f"0 open calls in the saved chat ({open_calls})")
    check(past.failed == [3], f"the call did not succeed ({past.failed})")


def test_cut_off_answer_is_saved() -> None:
    print("test_cut_off_answer_is_saved")
    wikis = {"cut": a_wiki("cut")}

    def fails(exc: BaseException):
        def fail():
            raise exc
        return fail

    async def go():
        session = a_chat(wikis, "cut")
        # the connection fails, the endpoint times out, an error no one expects; and one before any text came
        for exc in (OSError("reset"), TimeoutError("timed out"), ValueError("odd"), OSError("refused")):
            begun = [] if str(exc) == "refused" else [{"content": "Half an "}, {"content": "answer"}]
            with endpoint([*begun, fails(exc)]):
                events = await ask(session, str(exc), images=[{"media": "image/png", "data": "QUJD"}])
            check(any(e["type"] == "error" and str(exc) in e["message"] for e in events), f"the failure is said ({events})")
        with endpoint([CALL], [{"content": "It failed: "}, fails(OSError("reset"))]):
            await ask(session, "find tones")
        with endpoint([{"content": "Whole."}]) as sent:
            await ask(session, "again")
        check([m["role"] for m in sent[0]["messages"][1:]] == ["user", "assistant"] * 3 + ["user", "user", "assistant", "tool", "assistant", "user"],
              "the endpoint is sent what was shown")
        await session.close()
        return session._runtime.chat_id

    past = chatlog.read(Place(wikis["cut"].root), asyncio.run(go()))
    check([e["delta"] for e in past.events if e["type"] == "text"] == ["Half an answer"] * 3 + ["It failed: ", "Whole."],
          f"the saved chat holds the text that was shown ({past.events})")


def test_answer_is_saved_while_the_ledger_waits() -> None:
    print("test_answer_is_saved_while_the_ledger_waits")
    wikis = {"ledger": a_wiki("ledger")}
    real_record, real_wait = spend.record, agents.CLOSE_WAIT_S

    async def go(answer: dict) -> str:
        writing, free = threading.Event(), threading.Event()

        def waits(*args, **kwargs):  # another program holds the ledger
            writing.set()
            free.wait(30)

        spend.record = waits
        session = agents.Session("ledger", wikis["ledger"], "stand-in", {**SPEC, "price_in_per_m": 0.001, "price_out_per_m": 0.001}, "m", "read",
                                 "http://127.0.0.1:9", wikis)
        try:
            with endpoint([{"content": "Shown."}, answer]):
                turn = asyncio.create_task(ask(session, "find tones"))
                check(await asyncio.to_thread(writing.wait, 20), "the ledger is being written")
                await session.close()
                turn.cancel()
                await asyncio.gather(turn, return_exceptions=True)
        finally:
            free.set()
        return session._runtime.chat_id

    agents.CLOSE_WAIT_S = 0.2
    try:
        for answer, kinds in (({}, ["said", "text"]), (CALL, ["said", "text", "tool", "tool_result"])):
            past = chatlog.read(Place(wikis["ledger"].root), asyncio.run(go(answer)))
            check([e["type"] for e in past.events] == kinds, f"the saved chat holds the shown answer ({past.events})")
            check(len(kinds) == 2 or past.messages[-1]["content"] == "Stopped.", "its open call is answered")
    finally:
        spend.record, agents.CLOSE_WAIT_S = real_record, real_wait


def test_save_failure_is_said() -> None:
    print("test_save_failure_is_said")
    wikis = {"full": a_wiki("full")}
    real = chatlog.save

    def full(*args):
        raise OSError("disk full")

    async def go():
        session = a_chat(wikis, "full")
        chatlog.save = full
        try:
            with endpoint([{"content": "One."}]):
                events = await ask(session, "first")
        finally:
            chatlog.save = real
        check({"type": "error", "message": "Chat not saved: OSError: disk full"} in events, f"the failure is said ({events})")
        check(session._runtime.unsaved and not session.working, "the chat is unsaved, and free")
        with endpoint([{"content": "Two."}]):
            events = await ask(session, "second")
        check({"type": "text", "delta": "Two."} in events and not any(e["type"] == "error" for e in events), "the next turn is answered")
        check(not session._runtime.unsaved, "and saved")
        await session.close()
        return session._runtime.chat_id

    chat = asyncio.run(go())
    past = chatlog.read(Place(wikis["full"].root), chat)
    check([e["text"] for e in past.events if e["type"] == "said"] == ["first", "second"], "the saved chat holds both turns")


def test_saved_chat_place() -> None:
    print("test_saved_chat_place")
    wikis = {"a": a_wiki("a"), "b": a_wiki("b")}
    contexts = []
    for n in (1, 2):
        pages = T / "home" / "remotes" / f"lab{n}" / RELEASE
        pages.mkdir(parents=True)
        contexts.append(remote.RemoteContext(alias=f"lab{n}", url=f"https://lab{n}.example", wiki="ac", title="AC", release=RELEASE, pages=pages))

    async def go():
        for context in contexts:
            session = a_chat({}, context.alias, context)
            with endpoint([{"content": "Hello."}]):
                await ask(session, f"on {context.alias}")
            check(session.place() == Place(None, context.alias, context.url, "ac", RELEASE), "a lab server chat's place")
            await session.close()
        session = a_chat(wikis, "a")
        with endpoint([{"content": "One."}], [{"content": "Two."}]):
            await ask(session, "moves")
            session.switch("b")
            await ask(session, "moved")
        await session.close()

    asyncio.run(go())
    for context in contexts:
        listed = chatlog.chats(Place(None, "renamed", context.url, "ac"))
        check([c["title"] for c in listed] == [f"on {context.alias}"], f"each server lists 1 ({listed})")
        past = chatlog.read(Place(None, context.alias, context.url, "ac"), listed[0]["id"]) if listed else None
        check(past is not None and past.release == RELEASE, "with the release it read")
    on_a = chatlog.chats(Place(wikis["a"].root))
    check([c["title"] for c in on_a] == ["moves"], f"the moved chat is listed under a ({on_a})")
    check(chatlog.chats(Place(wikis["b"].root)) == [], "and not under b")
    check(bool(on_a) and chatlog.read(Place(wikis["b"].root), on_a[0]["id"]) is None, "nor read there")


def test_refused_replace_keeps_old() -> None:
    print("test_refused_replace_keeps_old")
    path = T / "refused" / "chat.json"
    keyfiles.write_private(path, "old", in_place=False)

    class Windows:
        """The os module of a Windows on which another program holds the file open."""
        name = "nt"

        def __getattr__(self, name):
            return getattr(os, name)

        def replace(self, *args):
            raise PermissionError("held open")

    keyfiles.os = Windows()
    try:
        try:
            keyfiles.write_private(path, "new", in_place=False)
            check(False, "it raises")
        except PermissionError:
            check(True, "it raises")
        check(path.read_text(encoding="utf-8") == "old", "the old file is unchanged")
        check([p.name for p in path.parent.iterdir()] == ["chat.json"], "0 .tmp files are left")
        keyfiles.write_private(path, "new")
        check(path.read_text(encoding="utf-8") == "new", "by default the old file is written over, as before")
    finally:
        keyfiles.os = os


def test_old_files_go() -> None:
    print("test_old_files_go")
    place = Place(T / "wikis" / "old")
    folder = T / "home" / "chats"
    messages = [{"role": "system", "content": ""}, {"role": "user", "content": "hello"}]

    def aged(name: str, days: float, text: str | None = None) -> Path:
        path = folder / name
        if text is None:
            chatlog.save(place, path.stem, "stand-in", "m", messages, [1], [])
        else:
            path.write_text(text, encoding="utf-8")
        then = time.time() - days * 86400
        os.utime(path, (then, then))
        return path

    old, kept = aged("a" * 16 + ".json", 31), aged("b" * 16 + ".json", 29)
    notes, left = aged("notes.json", 31, "{}"), aged("." + "a" * 16 + ".json.x1.tmp", 31, "{")
    good = json.loads(kept.read_text(encoding="utf-8"))
    odd = {"not JSON": "{", "another file's id": json.dumps(good), "no object": "[]"}
    for what, change in {"messages of another type": {"messages": [{"role": "user", "content": 3}]}, "no messages": {"messages": []},
                         "no system message first": {"messages": messages[1:], "said": [0]}, "a said position of no user message": {"said": [0]},
                         "a position past the end": {"said": [2]}, "a failed position of no tool answer": {"failed": [1]},
                         "a title of another type": {"title": None}}.items():
        odd[what] = json.dumps(good | {"id": f"{len(odd):016x}"} | change)
    for i, text in enumerate(odd.values()):
        aged(f"{i:016x}.json", 1, text)
    listed = chatlog.chats(place)
    check(not old.exists(), "the 31-day chat is deleted")
    check(not left.exists(), "and what a cut-off save left")
    check(notes.exists(), "notes.json stays")
    check([c["id"] for c in listed] == [kept.stem], f"1 chat is listed ({listed})")
    for i, what in enumerate(odd):
        check(chatlog.read(place, f"{i:016x}") is None and (folder / f"{i:016x}.json").exists(), f"left out: {what}")


if __name__ == "__main__":
    test_lists_only_litwik_chats()
    test_other_folder_same_slug()
    test_lab_server_chats()
    test_cleaned()
    test_read_claude_events()
    test_turn_is_saved()
    test_stopped_call_is_answered()
    test_cut_off_answer_is_saved()
    test_answer_is_saved_while_the_ledger_waits()
    test_save_failure_is_said()
    test_saved_chat_place()
    test_refused_replace_keeps_old()
    test_old_files_go()
    failed_checks = [msg for ok, msg in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed_checks)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed_checks else 0)

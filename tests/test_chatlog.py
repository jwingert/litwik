"""Tests for past chats (chatlog.py): the Claude Code chats litwik started on a wiki, listed and read back.

Run:  litwik's Python:  python tests/test_chatlog.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), the documents folder
and Claude Code's folder (CLAUDE_CONFIG_DIR), where the transcripts are written by hand. No Claude Code is started and
nothing goes over the network. Exit code 0 when every check passes.
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import sys
import tempfile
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

from litwik import agents, chatlog, config  # noqa: E402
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


if __name__ == "__main__":
    test_lists_only_litwik_chats()
    test_other_folder_same_slug()
    test_lab_server_chats()
    test_cleaned()
    test_read_claude_events()
    failed_checks = [msg for ok, msg in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed_checks)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed_checks else 0)

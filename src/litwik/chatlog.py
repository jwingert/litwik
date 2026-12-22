"""Past chats: the chats started in litwik on one wiki, found again and read back.

A chat with Claude Code is kept by Claude Code itself, as a transcript <config dir>/projects/<folder name>/<chat id>.jsonl
with one JSON record per line; the folder is named after the working folder the chat began in (agents._project_slug).
claude_chats lists the ones litwik started on a wiki, and read_claude gives one as the events the chat pane shows. The
same folders hold the user's terminal sessions and the wiki builder's runs, which are left out. Claude Code's folder is
only read here: nothing in it is written, moved or deleted.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from . import config

CHAT_ID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")  # a Claude Code chat: its transcript's name
TITLE_CHARS = 80
SUMMARY_CHARS = 300  # of a tool's result, as ClaudeRuntime._translate gives it

# What litwik puts around a message before it goes to Claude Code. At its head: the notes of agents.py (CLAUDE_TURN_NOTE,
# CLAUDE_MODE_NOTE, CLAUDE_REMOTE_EDIT_NOTE, wiki_note). At its end: what the user is looking at (web/src/lib/chat.ts,
# viewContext and placeContext).
NOTE = re.compile(r"(?:\[(?:For this question, answer from the |The user has (?:now |made this chat )|This is a setup run )"
                  r"[\s\S]*?\]\n\n|\(Now on the wiki [^\n]*?\.\) )")  # used with .match at the start
VIEW = re.compile(r"(?:^|\n\n)\[(?:The user has |The user is |the document \")[\s\S]*\]$")
# How Claude Code records a message that ran a skill or a command
COMMAND = re.compile(r"<command-name>(/[^<]*)</command-name>")
COMMAND_ARGS = re.compile(r"<command-args>([\s\S]*)</command-args>")
# User records that no person typed: a background task's end, a local command's output, a reminder
NOT_SAID = ("<task-notification>", "<local-command-", "<system-reminder>")
INTERRUPTED = "[Request interrupted"
# The fields of a record used here, by type. A record may lack any of them; one that holds another type (null too) is skipped
FIELD_TYPES = {"uuid": str, "cwd": str, "permissionMode": str, "entrypoint": str,
               "isMeta": bool, "isSidechain": bool, "isCompactSummary": bool}


@dataclass(frozen=True)
class Place:
    """The wiki a chat began on: one of this computer (`root` set), or a lab server wiki (`root` None and `alias` set,
    with the server's `url`, the `wiki`'s name there and the `release` of its pages)."""
    root: Path | None
    alias: str = ""
    url: str = ""
    wiki: str = ""
    release: str = ""


@dataclass(frozen=True)
class Past:
    """A past chat read back. `kind` is "claude-code" or "openai-compatible"; `events` are what the chat pane shows;
    `release` is the lab server wiki's pages it last read. A Claude chat's `agent` and `model` are "", and its
    `messages`, `said` and `failed` are empty: Claude Code keeps the conversation."""
    id: str
    kind: str
    agent: str
    model: str
    release: str
    events: list[dict]
    messages: list[dict]
    said: list[int]
    failed: list[int]


def cleaned(text: str) -> str:
    """What the person typed, from a message as it was sent: without litwik's notes, the view and the word joiners."""
    from . import agents

    text = text.replace(agents.JOINER + "@", "@").removeprefix(agents.JOINER)
    while note := NOTE.match(text):
        text = text[note.end():]
    text = VIEW.sub("", text)
    if command := COMMAND.search(text):
        args = COMMAND_ARGS.search(text)
        # (the view went with the command, so it stands at the end of its arguments)
        text = f"{command[1]} {VIEW.sub('', args[1]).strip() if args else ''}"
    return text.strip()


def _records(path: Path) -> Iterator[dict]:
    """A transcript's records in file order; a line that is not a JSON object, or one with a field of another
    type than FIELD_TYPES names, is skipped."""
    with path.open("rb") as f:
        for line in f:
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(record, dict) and all(isinstance(record[k], t) for k, t in FIELD_TYPES.items() if k in record):
                yield record


def _left_out(record: dict) -> bool:
    return any(record.get(k) for k in ("isMeta", "isSidechain", "isCompactSummary"))


def _parts(record: dict) -> tuple[str | None, list[str], list[dict]] | None:
    """A user or assistant record's content: the text a person sent (None when it is no person's message), the pictures
    with it as data URLs, and its other events. None when a field that is used has another type than Claude Code
    writes: the record is then skipped."""
    message = record.get("message")
    if not isinstance(message, dict):
        return None
    person = record["type"] == "user"
    content = message.get("content")
    if person and isinstance(content, str):
        return content or None, [], []
    if not isinstance(content, list):
        return None
    texts: list[str] = []
    images: list[str] = []
    events: list[dict] = []
    said = False
    for block in content:
        if not isinstance(block, dict):
            return None
        kind = block.get("type")
        if not isinstance(kind, str):
            return None
        if kind == "text":
            if not isinstance(block.get("text"), str):
                return None
            if person:
                said = True
                texts.append(block["text"])
            else:
                events.append({"type": "text", "delta": block["text"]})
        elif kind == "image" and person:
            source = block.get("source")
            if not isinstance(source, dict) or not isinstance(source.get("type"), str):
                return None
            said = True
            if source.get("type") == "base64":
                if not isinstance(source.get("media_type"), str) or not isinstance(source.get("data"), str):
                    return None
                images.append(f"data:{source['media_type']};base64,{source['data']}")
        elif kind == "tool_result" and person:
            if not isinstance(block.get("tool_use_id"), str) or not isinstance(block.get("is_error", False), bool):
                return None
            result = block.get("content")
            summary = result if isinstance(result, str) else json.dumps(result, default=str)
            events.append({"type": "tool_result", "id": block["tool_use_id"], "ok": not block.get("is_error"),
                           "summary": summary[:SUMMARY_CHARS]})
        elif kind == "tool_use" and not person:
            if not isinstance(block.get("id"), str) or not isinstance(block.get("name"), str) or not isinstance(block.get("input"), dict):
                return None
            events.append({"type": "tool", "id": block["id"], "name": block["name"], "input": block["input"]})
    return "".join(texts) if said else None, images, events


def _release(cwd: str | None, alias: str) -> str:
    """The release folder of a lab server wiki that `cwd` is or lies in, by its name; "" when it lies in none."""
    from . import remote

    if not cwd:
        return ""
    try:
        inside = Path(os.path.realpath(cwd)).relative_to(os.path.realpath(config.home() / "remotes" / alias)).parts
    except (OSError, ValueError):  # (in no release folder, or no path at all)
        return ""
    return inside[0] if inside and remote.RELEASE_ID.fullmatch(inside[0]) else ""


def _of_place(cwd: str, folder: str, place: Place) -> bool:
    """Whether a chat that began in `cwd`, its transcript in the project folder named `folder`, is one of this wiki's."""
    from . import agents

    try:
        same_name = agents._project_slug(cwd) == folder
        real = Path(os.path.realpath(cwd))
        if place.root is not None:
            # another wiki whose name gives the same folder name is left out; a cwd that gives another folder name is
            # a chat moved here when its wiki was renamed
            return not same_name or real == Path(os.path.realpath(place.root))
        return same_name and _release(cwd, place.alias) == real.name \
            and real.parent == Path(os.path.realpath(config.home() / "remotes" / place.alias))
    except (OSError, ValueError):  # (a cwd that is no path)
        return False


def _folders(place: Place) -> list[Path]:
    """The project folders that may hold this wiki's chats."""
    from . import agents

    projects = agents._claude_dir() / "projects"
    if place.root is not None:
        return [projects / agents._project_slug(place.root)]
    # one folder per release; a long name is cut to 200 characters and hashed, so the records' cwd decides (_of_place)
    start = agents._project_slug(config.home() / "remotes" / place.alias)[:200]
    try:
        return [p for p in projects.iterdir() if p.name.startswith(start)]
    except OSError:
        return []


def _entry(path: Path, place: Place) -> dict | None:
    """A transcript's entry in the list; None when it is not a chat litwik started on this wiki, or cannot be read."""
    try:
        for record in _records(path):
            if record.get("type") != "user" or _left_out(record):
                continue
            parts = _parts(record)
            if parts is None or parts[0] is None:
                continue
            mode, cwd = record.get("permissionMode"), record.get("cwd")
            # (the wiki builder runs through the SDK too, in the mode dontAsk: harness.py)
            if record.get("entrypoint") != "sdk-py" or not isinstance(mode, str) or mode == "dontAsk" \
                    or not isinstance(cwd, str) or not _of_place(cwd, path.parent.name, place):
                return None
            return {"id": path.stem, "title": " ".join(cleaned(parts[0]).split())[:TITLE_CHARS] or "Image", "agent": "claude",
                    "model": "", "updated": path.stat().st_mtime_ns // 1_000_000}
    except OSError:
        pass
    return None


def _found(place: Place) -> Iterator[Path]:
    """The transcripts that may be this wiki's chats."""
    for folder in _folders(place):
        try:
            yield from [p for p in folder.iterdir() if p.suffix == ".jsonl" and CHAT_ID.fullmatch(p.stem)]
        except OSError:
            continue


def claude_chats(place: Place) -> list[dict]:
    """The Claude Code chats started in litwik on this wiki, newest first: [{"id", "title", "agent", "model", "updated"}]."""
    entries = [entry for path in _found(place) if (entry := _entry(path, place))]
    return sorted(entries, key=lambda e: e["updated"], reverse=True)


def read_claude(place: Place, chat_id: str) -> Past | None:
    """One chat of claude_chats(place) with everything said in it; None when the wiki has no such chat."""
    path = next((p for p in _found(place) if p.stem == chat_id and _entry(p, place)), None)
    if path is None:
        return None
    events: list[dict] = []
    seen: set[str] = set()
    release, last_cwd = "", None
    try:
        for record in _records(path):
            cwd = record.get("cwd")
            if place.root is None and cwd != last_cwd:  # (it is the same on nearly every record)
                release, last_cwd = _release(cwd, place.alias) or release, cwd
            if record.get("type") not in ("user", "assistant") or _left_out(record):
                continue
            uuid = record.get("uuid")
            parts = _parts(record)
            if parts is None or uuid in seen:
                continue
            if uuid is not None:
                seen.add(uuid)
            text, images, others = parts
            events += others
            if text is None or text.startswith(NOT_SAID):
                continue
            events.append({"type": "note", "text": "Stopped"} if text.startswith(INTERRUPTED)
                          else {"type": "said", "text": cleaned(text), "images": images})
    except OSError:
        return None
    return Past(id=chat_id, kind="claude-code", agent="", model="", release=release, events=events, messages=[], said=[], failed=[])

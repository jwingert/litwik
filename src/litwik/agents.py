"""Chat agents for the app: your own Claude Code, or any OpenAI-compatible endpoint.

Two kinds of agent sit behind one interface, so the app's chat pane does not care which is answering:

  claude-code        The Claude Code installed on this machine, driven through the Claude Agent SDK. It runs in the
                     wiki's folder with the wiki's CLAUDE.md and the wiki's knowledge-base tools, as it does in a
                     terminal. litwik never sees a login: the `claude` program uses its own sign-in. A second
                     connection of this kind ("claude-api") runs the SDK's own copy of the program on an
                     Anthropic API key of the user's instead, billed by use.
  openai-compatible  Any Chat Completions endpoint: OpenRouter, Ollama, a llama-server such as the one Unsloth
                     starts, LM Studio. litwik runs the tool loop itself and offers the wiki's lookups as tools.
                     These agents read; they do not edit files.

Agents are listed in ~/.litwik/agents.toml, one table per agent, on top of the built-in ones below:

    [agents.openrouter]
    model = "anthropic/claude-sonnet-4.5"     # the default model for this agent
    models = ["...", "..."]                   # optional: the choices to offer

    [agents.my-server]
    kind = "openai-compatible"
    label = "Lab GPU box"
    base_url = "http://10.0.0.5:8000/v1"
    key_env = "LAB_KEY"                       # or key_file = "keys/lab.txt" (relative to ~/.litwik)

A key is read from the named environment variable or file when a request is sent. It is never logged, returned
by a route, or written anywhere.

A chat is a Session. Each turn yields events (dicts with a "type"): start, text (a delta), tool, tool_result,
permission (the agent wants to do something that needs your yes), question (the agent asks you something, with
options to choose from; you answer in the pane), done, error.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import dataclasses
import functools
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable

from . import SET_HERE as LITWIK_SET_HERE, chatlog, config, keyfiles, owntext, servicetoken, spend

if TYPE_CHECKING:
    from .remote import RemoteContext

BUILT_IN: dict[str, dict] = {
    # Claude, two ways. Both run Anthropic's agent program through the Claude Agent SDK; they differ in whose credential
    # it runs on. "claude": the Claude Code the user installed and signed in to themselves (litwik offers no sign-in and
    # never sees one). "claude-api": the user's own Anthropic API key, given to the program the SDK brings with it, so
    # nothing else has to be installed; billed by use.
    "claude": {"kind": "claude-code", "label": "Claude (your own sign-in)", "models": ["", "opus", "sonnet", "haiku"]},
    "claude-api": {"kind": "claude-code", "auth": "key", "label": "Claude (your own API key)", "models": ["", "opus", "sonnet", "haiku"],
                   "key_env": "ANTHROPIC_API_KEY", "key_file": "keys/anthropic_key.txt", "needs_key": True},
    "openrouter": {"kind": "openai-compatible", "label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1",
                   "key_env": "OPENROUTER_API_KEY", "key_file": "keys/openrouter_key.txt", "needs_key": True,
                   # where its decision models are asked (typed questions, answered with probabilities); alpha at OpenRouter
                   "decisions_url": "https://openrouter.ai/api/alpha/decisions"},
    "ollama": {"kind": "openai-compatible", "label": "Ollama (local models)", "base_url": "http://127.0.0.1:11434/v1"},
    "llama-server": {"kind": "openai-compatible", "label": "llama-server (local, e.g. started by Unsloth)",
                     "base_url": "http://127.0.0.1:8001/v1"},
}
READ_TOOLS = ["Read", "Grep", "Glob"]                    # Claude Code tools a read-only chat may use without asking
# Claude Code's own tools the chat is given (its MCP tools come from litwik's servers): reading, loading litwik's
# tools, asking the user, the two that change files, which the guard refuses unless the chat may edit and then
# asks about, and Skill, which runs the user's and the wiki's skills (a skill's own tool calls are held by the guard
# as any other). Every other tool of Claude Code's is taken away by this list (Claude Code denies what it does not
# name), and CHAT_NEVER names the ones that act without asking once more, for a Claude Code that would read the list
# otherwise.
CHAT_TOOLS = ["Read", "Grep", "Glob", "ToolSearch", "Edit", "Write", "AskUserQuestion", "Skill"]
WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")  # Claude Code lets some of their writes through unasked
JUDGE_S = 20  # seconds the guard may take over one tool call before it refuses it
# Claude Code's tools the chat is never offered, in any mode: what runs commands or code (a shell, PowerShell, a
# monitor's command, a REPL), what starts agents or workflows of its own (they would read and act out of this chat's
# sight), and what acts later or elsewhere (scheduled prompts and wakeups, remote triggers, notifications, messages to
# other sessions, git worktrees, language servers). Several of these need no permission in Claude Code itself, so
# they are taken away rather than asked about; the guard refuses them too. Skills run (Skill is in CHAT_TOOLS): what
# a skill asks for goes through these same rules.
CHAT_NEVER = ("Bash", "PowerShell", "Monitor", "REPL", "Agent", "Task", "Workflow", "LSP", "CronCreate",
              "CronDelete", "CronList", "RemoteTrigger", "ScheduleWakeup", "PushNotification", "SendMessage",
              "EnterWorktree", "ExitWorktree", "DesignSync", "BashOutput", "KillShell")
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")
MAX_ROUNDS = 12                                          # tool rounds per turn for an openai-compatible agent
# A chat the user has given Claude Code's full tools ("full", their choice in the pane) is offered everything but
# these: what acts later or elsewhere, out of the chat's sight and with no permission asked by Claude Code itself.
FULL_NEVER = ("CronCreate", "CronDelete", "CronList", "RemoteTrigger", "ScheduleWakeup", "PushNotification", "SendMessage",
              "EnterWorktree", "ExitWorktree", "DesignSync")
# and these are put to the user each time: Claude Code starts an agent or a workflow of its own without asking
FULL_ASKS = ("Agent", "Task", "Workflow")
SHELL_TOOLS = ("Bash", "PowerShell")
CLAUDE_TURNS = 60                                        # tool rounds per message for Claude Code in the chat
CLAUDE_FULL_TURNS = 300                                  # with its full tools: a task of commands and edits takes more
CLAUDE_SETUP_TURNS = 150                                 # and in a setup run, which tries dozens of searches
def _project_slug(folder: Path | str) -> str:
    """The name Claude Code (2.1) gives a working folder's records under <config dir>/projects: every character that is
    not a plain letter or digit made '-', a long name cut to 200 with a hash of the whole path after it."""
    text = os.path.realpath(folder)
    data = text.encode("utf-16-le")
    units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]  # as JavaScript counts
    slug = "".join(chr(u) if chr(u).isascii() and chr(u).isalnum() else "-" for u in units)
    if len(slug) <= 200:
        return slug
    h = 0
    for u in units:
        h = (h * 31 + u) & 0xFFFFFFFF
    h = abs(h - 2**32 if h >= 2**31 else h)
    digits, out = "0123456789abcdefghijklmnopqrstuvwxyz", ""
    while True:
        h, r = divmod(h, 36)
        out = digits[r] + out
        if not h:
            break
    return f"{slug[:200]}-{out}"


MESSAGE_BYTES = 64 * 1024 * 1024  # the largest message read from Claude Code: a figure image comes back whole (the SDK's 1 MB once
                                  # ended a writer that read one, 2026-11-27, and a chat that looked at a linked figure, 2026-12-17)
NOWHERE = Path("/litwik-refused-path")  # what a path the chat may not even look up stands for: inside no folder
# An "@" that starts a word in a message makes Claude Code (before 2.1.248) read the file or folder it names into the
# message, outside its tools, this chat's guard and the folders it may read (an @-mention); and a message that starts
# with "/" runs one of its own commands (/config writes the user's Claude Code settings). A message's text can come
# from a page, a link or a document. A word joiner put before such an "@", and before a leading "/", keeps Claude Code
# from acting on either, and the model still reads them (a "/name" of a skill or command Claude Code listed, not one of
# its built-in commands, is left to run: is_command). Claude Code's pattern wants the start of the text, whitespace
# in JavaScript's sense (Python's, plus U+FEFF), or one of 。、？！ right before the "@"; any other "@" is left as it
# is, so a citation written [@citekey], as the app asks for, and an e-mail address stay what they are.
JOINER = chr(0x2060)
MENTION = re.compile("(^|[\\s" + "".join(map(chr, (0xFEFF, 0x3002, 0x3001, 0xFF1F, 0xFF01))) + "])@")


def unmentioned(text: str, command: bool = False) -> str:
    """`text` with no @-mention Claude Code would read (MENTION) and, unless it is a command the chat runs (`command`,
    is_command), no leading "/" it would take for one."""
    text = MENTION.sub(lambda m: m.group(1) + JOINER + "@", text)
    return JOINER + text if not command and text.lstrip().startswith("/") else text


def command_names(info: dict | None) -> set[str]:
    """The names a message may start with "/" to run (a skill's or a command's, and their aliases), from what Claude
    Code lists as it starts (get_server_info's "commands"). A name of one of its built-in commands (/config, /model)
    never runs, even as another record's alias."""
    if not isinstance(info, dict) or not isinstance(info.get("commands"), list):
        return set()
    named: set[str] = set()
    blocked: set[str] = set()
    for record in info["commands"]:
        if not isinstance(record, dict):
            continue
        aliases = record.get("aliases")
        names = {n for n in [record.get("name"), *(aliases if isinstance(aliases, list) else [])] if isinstance(n, str) and n}
        (blocked if record.get("builtin") else named).update(names)
    return named - blocked


def is_command(text: str, commands: set[str]) -> bool:
    """Whether a message runs one of `commands` (command_names): it starts "/" and a listed name, nothing before them."""
    m = re.match(r"/([^\s/]+)", text)
    return bool(m) and m.group(1) in commands


# Pictures the person sends with a message (a pasted or dropped screenshot): the kinds both model families take, each
# at most IMAGE_BYTES once decoded, at most IMAGES_MAX to a message
IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")
IMAGE_BYTES = 5 * 1024 * 1024
IMAGES_MAX = 5


def images_of(raw: object) -> list[dict]:
    """The pictures of a message's body, checked: [{"media", "data"}] with `data` base64 as given; ValueError names
    what is wrong with them."""
    if raw is None:
        return []
    shape = 'images is a list of {"media", "data"}'
    if not isinstance(raw, list):
        raise ValueError(shape)
    if len(raw) > IMAGES_MAX:
        raise ValueError(f"at most {IMAGES_MAX} images per message")
    out = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("data"), str):
            raise ValueError(shape)
        media, data = item.get("media"), item["data"]
        if media not in IMAGE_TYPES:
            raise ValueError("an image is png, jpeg, gif or webp")
        try:
            size = len(base64.b64decode(data, validate=True))
        except (binascii.Error, ValueError):  # (ValueError: a string with characters that are not ASCII)
            raise ValueError("an image's data is not base64") from None
        if size > IMAGE_BYTES:
            raise ValueError("an image is at most 5 MB")
        out.append({"media": media, "data": data})
    return out


def openai_user_message(text: str, images: list[dict]) -> dict:
    """The person's message for a Chat Completions endpoint: its text alone, or its text and pictures as parts."""
    if not images:
        return {"role": "user", "content": text}
    return {"role": "user", "content": [*([{"type": "text", "text": text}] if text else []),
                                        *({"type": "image_url", "image_url": {"url": f"data:{i['media']};base64,{i['data']}"}}
                                          for i in images)]}


def claude_user_message(text: str, images: list[dict]) -> dict:
    """The person's message with pictures, as one message of the stream the Claude Agent SDK sends Claude Code."""
    return {"type": "user",
            "message": {"role": "user", "content": [*([{"type": "text", "text": text}] if text else []),
                                                    *({"type": "image", "source": {"type": "base64", "media_type": i["media"],
                                                                                   "data": i["data"]}} for i in images)]},
            "parent_tool_use_id": None, "session_id": "default"}


# JavaScript's whitespace (what its trim() drops), U+FEFF and the no-break spaces among it
JS_SPACE = "".join(map(chr, (0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x20, 0xA0, 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029,
                              0x202F, 0x205F, 0x3000, 0xFEFF)))


def as_claude_reads(text: str) -> str:
    """A path as Claude Code reads one (its expandPath, 2.1): the whitespace around it dropped, "~" and "~/..." from the
    home folder, and on Windows "/c/..." as C:/... . The guard judges what Claude Code will open, not what it was given:
    a path with a space before it would otherwise be taken here for a folder inside the wiki and searched there as
    the absolute path it is."""
    text = str(text).strip(JS_SPACE)
    if text == "~":
        return str(Path.home())
    if text.startswith("~/"):
        return str(Path.home() / text[2:])
    if os.name == "nt" and re.match(r"^/[A-Za-z]/", text):
        return f"{text[1].upper()}:{text[2:]}"
    return text


def _odd_edge(char: str) -> bool:
    """Whether a character at either end of a path is one some JavaScript engines' trim() drops (or might): any space,
    line or paragraph separator, control or format character (U+180E, U+200B and U+FEFF among them)."""
    import unicodedata

    return char.isspace() or unicodedata.category(char) in ("Zs", "Zl", "Zp", "Cc", "Cf")


def _network(text: str) -> bool:
    """A network share or a device path (\\\\server\\share, //server/share, \\\\?\\C:\\..., \\\\.\\...): looking one
    up opens a connection to that computer, with the user's sign-in."""
    return str(text)[:2].replace("\\", "/") == "//"


def _resolved(path: Path) -> Path:
    """`path` with links followed and '..' undone; as written when that fails, or when it is on a network share or a
    device path (a lookup would open a connection)."""
    if _network(str(path)):
        return Path(path)
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError, ValueError):
        return Path(path)


def _claude_dir() -> Path:
    """Claude Code's own folder: CLAUDE_CONFIG_DIR, else ~/.claude."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()


def settings_note(user_dir: Path, wiki_root: Path | None) -> str:
    """The Claude Code settings a chat loads, in one line: each of the user's and (`wiki_root` not None) the wiki
    folder's settings files, instruction files and folders of skills and commands that exists, a link with its target."""
    places = [user_dir / "settings.json", user_dir / "CLAUDE.md", user_dir / "skills", user_dir / "commands"]
    if wiki_root is not None:
        places += [wiki_root / ".claude" / "settings.json", wiki_root / ".claude" / "settings.local.json", wiki_root / "CLAUDE.md",
                   wiki_root / "CLAUDE.local.md", wiki_root / ".claude" / "CLAUDE.md", wiki_root / ".claude" / "skills",
                   wiki_root / ".claude" / "commands"]
    entries = []
    for place in places:
        if not os.path.lexists(place):
            continue
        entry = str(place)
        if os.path.islink(place):  # a target that cannot be read raises: never a link named without its target
            entry += f" → {os.readlink(place)}"
        entries.append(entry)
    return "Claude Code settings: " + ("; ".join(entries) if entries else "none")


def _named_keys(wiki: config.Wiki | None) -> set[Path]:
    """The key files the wiki's settings and the connections of agents.toml name (any names). A chat on a lab server
    wiki has no wiki of this computer (None): the connections' only."""
    named = [] if wiki is None else [Path(wiki.key_file(s)) for s in {"openalex", "typesafe", *wiki.keys}] + [Path(p) for p in wiki.keys.values()]
    try:
        named += [config.home() / str(spec["key_file"]) for spec in agents().values() if spec.get("key_file")]
    except Exception:  # noqa: BLE001 - an unreadable agents.toml names no key files; the rules by name still hold
        pass
    return {_resolved(p) for p in named}


def _secret_path(path: Path, wiki: config.Wiki | None) -> bool:
    """Whether `path` is a key or a credential (keyfiles.py), one the wiki's settings or a connection name, or one in
    litwik's own folder of keys, or the local service's token (servicetoken.py): never read by the chat, wherever it is."""
    home_keys = _resolved(config.home() / "keys")
    return (path in _named_keys(wiki) or path == home_keys or home_keys in path.parents or keyfiles.secret(path)
            or path == _resolved(servicetoken.path()))


def _deny_rules(wiki: config.Wiki | None) -> list[str]:
    """Claude Code's deny rules for keys. By name (unanchored), which Claude Code turns into exclusions in every Grep and
    Glob wherever they look; and by place, anchored at the home folder (its folders and files of keys) or at the named
    key files and litwik's folder of keys, which also hold for an @-mention and for the Read tool outside its working
    folder. (A path with a parenthesis would break Claude Code's reading of the rule, so it is left to the guard.)"""
    rules = [f"Read(**/{glob})" for glob in keyfiles.GLOBS]
    homed = [f"~/{part}**" for part in keyfiles.SECRET_PARTS if part.endswith("/")]
    homed += [f"~/{name}" for name in (".claude/.credentials.json", ".claude.json", ".git-credentials", ".netrc", "_netrc",
                                       ".npmrc", ".pypirc", ".pgpass")]
    placed = [p.as_posix() for p in sorted(_named_keys(wiki)) if not _network(str(p))]
    placed.append(_resolved(config.home() / "keys").as_posix() + "/**")
    placed.append(_resolved(servicetoken.path()).as_posix())
    reads = rules + [f"Read({p})" for p in homed + placed if not any(c in p for c in "()")]
    # and the same for Edit and Write, with the folders the chat never writes in (Claude Code's own, where it would
    # write its memory notes unasked; litwik's; the knowledge base's): Claude Code checks these before it looks at a file
    kb = [] if wiki is None else [Path(wiki.kb_dir)]
    closed = [f"{_resolved(p).as_posix()}/**" for p in (_claude_dir(), config.home(), *kb) if not _network(str(p))]
    return reads + [r.replace("Read(", "Edit(", 1) for r in reads] + [f"Edit({p})" for p in closed if not any(c in p for c in "()")]


def _never_written(target: Path, roots: list[Path]) -> bool:
    """Whether the chat may not write `target` even when it may edit: anything outside the wiki's folder (`roots`: the
    documents are changed with edit_document, which says what it changes, not by writing their files); a file or
    folder whose name starts with a dot (other programs run or load them: .claude/settings.json, .mcp.json, .git);
    Claude Code's instruction files at any depth (CLAUDE.md, CLAUDE.local.md); the wiki's settings (wiki.toml), its
    sources (raw/) or its topic files (config/), as the agent harness holds to (worktools.py). Names are compared as
    Windows and Google Drive take them: any letter case, trailing dots and spaces dropped; a name with a ':' (a
    file's alternate stream) is never written."""
    for root in roots:
        if root in target.parents:
            parts = [part.rstrip(" .").casefold() for part in target.relative_to(root).parts]
            return (any(part.startswith(".") or ":" in part or part in ("claude.md", "claude.local.md") for part in parts)
                    or parts[0] in ("raw", "config") or (len(parts) == 1 and parts[0] == "wiki.toml"))
    return True


def _denied(why: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": why}}
TOOL_RESULT_CHARS = 12_000                               # a tool result is cut to this before it goes to a model
PERMISSION_WAIT_S = 600


def _answer(result: Any) -> dict:
    """A tool's result as an in-process MCP server's answer to Claude Code: an error when it is a dict with "error"."""
    failed = isinstance(result, dict) and "error" in result
    return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)[:TOOL_RESULT_CHARS]}], "is_error": failed}


CLAUDE_APPEND = """You are running inside the litwik app, in a chat pane beside the user's library and reader. \
The working folder is a literature wiki; its CLAUDE.md is the contract to follow. Two knowledge systems answer \
questions here. The wiki (the pages under wiki/, found with search_literature layer="wiki") is a synthesis an agent \
wrote from the papers: best for orientation, what is already concluded on a topic, recorded contradictions and open \
questions, and which papers matter. The papers (search_literature layer="paper", get_passage, find_citations, \
check_draft and the rest) are the papers' own text: best for exact findings, numbers, methods, and anything you \
state as a finding or cite. Unless a message says which to use, choose by the question, and confirm in the papers \
what you take from the wiki before you cite it. Quote \
passages verbatim with their passage IDs (for example schneider-2014-corollary-discharge#p12), and say so when the \
corpus does not cover something. A search hit is one paragraph, and a paragraph often leans on its neighbours. Before \
you rest an answer on a hit, read around it (get_passage with context 2 or 3) whenever the paragraph alone does not \
settle the question: it points at something it does not name ("this effect", "these neurons", "as above"), it gives a \
result without the condition, group, comparison or sample it belongs to, it cites a figure panel, or the question asks \
about a control or a caveat. What was done and to whom is usually in the Methods: search again with `papers` set to \
that paper. If the surrounding text does not settle it either, say what is missing; do not fill it in. The Library (library_overview, list_works, search_works, get_work, similar_works) is \
every work screened into scope with the stage it has reached; most are known by title and abstract only, and such a \
work can be named but not quoted. The app turns passage IDs and [[page-name]] links into links the user can click. \
The documents the user writes in the app are not Markdown: read one with document_outline (blocks with ids) and change it \
with edit_document, never by editing its draft.html yourself. In text for a document, write citations as [@citekey#p12]. \
A document can have folders of the user's own working files linked to it (figures in progress, analysis code, notes): \
document_outline names them, and list_linked_files, read_linked_file, search_linked_files and view_linked_image read \
them. Those files are the user's unpublished work, not the literature: say which file a statement comes from, never \
cite them as papers, and never change them. \
The wiki's setup (what is in scope, each source's searches, the decision model's questions, the tags, the checks of \
the search) is what the app's Build screens edit. Read it with setup_status (what is there and what is still to do), \
read_scope and read_questions; try a search against its source with try_search; change it with save_scope, \
save_questions and save_checks, never by editing the files under config/ yourself: the tools check a change, keep the \
version it replaces, and the app shows the result at once. When someone is setting a wiki up, work from their own \
account of its goal and coverage, and leave pipeline steps and keys to them. In a chat, ask about what they have not \
said and show what you propose before you save it. In a setup run (the request says that it is one) ask nothing: \
decide open points by the stated goal, save each part as you go, and end with start_summary, which shows the \
person on one page what the wiki will hold."""

OPENAI_SYSTEM = """You are a research assistant inside the litwik app, working on the literature wiki "{title}".

Ground rules:
- Use the tools for anything about the papers. Do not answer about the literature from memory.
- Quote passages verbatim and give their passage IDs (for example schneider-2014-corollary-discharge#p12). The app \
turns those IDs into links.
- The corpus is local. If the tools find nothing, say that this corpus does not cover it; do not invent a source.
- A search hit is one paragraph, and a paragraph often leans on its neighbours. Before you rest an answer on a hit, \
read around it (get_passage with context 2 or 3) whenever the paragraph alone does not settle the question: it points \
at something it does not name ("this effect", "these neurons"), it gives a result without the condition, group, \
comparison or sample it belongs to, it cites a figure panel, or the question asks about a control or a caveat. For \
what was done and to whom, search again within that paper. If that does not settle it either, say what is missing.
- search_papers and get_passage read the papers indexed in full text. The Library (library_overview, list_works, \
search_works, get_work) is every work in scope with the stage it has reached; most are known by title and abstract \
only, and such a work can be named but not quoted.
- {knowledge}
- Keep findings and your own interpretation apart. Be concise and technical.
- list_documents and read_document read the drafts the user is writing in the app. When asked for text to put in a \
draft, write it with citations in the form [@citekey#p12], using a passage you have actually read.
- document_outline gives a draft block by block with ids. {editing}
- A document can have folders of the user's own working files linked to it (figures in progress, analysis code, \
notes); document_outline names them. list_linked_files, read_linked_file, search_linked_files and view_linked_image \
read them. They are the user's unpublished work, not the literature: say which file a statement comes from, and \
never cite them as papers.
- The wiki's setup is what the app's Build screens edit: what is in scope, each literature source's searches, the \
questions a decision model answers about each candidate, the tags, and the checks of the search. setup_status says \
what is there and what is still to do; read_scope and read_questions give a part in full; try_search asks a source \
what a search would find. When someone is setting a wiki up, work from their own account of its goal and coverage. \
{setup}"""
READ_ONLY_NOTE = "You can read the wiki, the corpus and the drafts. You cannot change anything in this chat."
EDIT_NOTE = ("In this chat you may change the user's drafts with edit_document: read document_outline first, name blocks by "
             "their ids, and keep each change as small as the request needs. The user is asked to allow every change. You "
             "cannot edit the wiki's own files.")
SETUP_READ_NOTE = ("Ask about what they have not said. This chat cannot change the setup: give what you propose in your answer, "
                   "and say that the user can let the chat make changes with the switch under the message box.")
SETUP_EDIT_NOTE = ("Ask about what they have not said. In this chat you may fill the setup in with save_scope, save_questions and "
                   "save_checks, after showing what you propose; the user is asked to allow every change. Pipeline steps and keys "
                   "stay with the user.")
# A setup run drafts a wiki that has not been built yet: nothing is asked, each part is saved as it is made (every
# version is kept), and the run ends with the summary the person reads on the wiki's start page.
SETUP_RUN_NOTE = "This is a setup run: the user's drafts and the wiki's own files cannot be changed in it."
SETUP_RUN_SETUP_NOTE = ("This is a setup run for a wiki that has not been built yet. Ask nothing and do not wait for an answer: "
                        "decide open points by the person's stated goal, fill the setup in yourself with save_scope and "
                        "save_questions (every version is kept, and nothing is built until the person presses Start), and end by "
                        "calling start_summary.")
SETUP_NO_QUESTIONS = ("Not in this run: nothing is asked while a wiki is drafted. Decide by the person's stated goal and coverage, and "
                      "put at most three choices that stay open into start_summary's questions, each with the option you built "
                      "into the rules as its default.")
SETUP_RUN_ONLY = ("This run only fills in the wiki's setup (save_scope, save_questions, start_summary, and the tools that read): that "
                  "tool is not available in it.")
REMOTE_NO_QUESTIONS = "The person is on another device and cannot answer questions here: ask in your reply instead."
READER_GONE = object()  # put on a tab turn's queue when Claude Code's output stops (ClaudeRuntime._read)
GONE = "Claude Code stopped answering; the next message starts it again."
BUSY = "This chat is still answering the last message."
# a tab message Claude Code took into a running turn from another device (D25)
TAKEN_IN = "This message went into the turn sent from another device; its answer shows there."
# a permission or guard check whose turn the reader had not yet told apart (tab or another device) in CLASSIFY_WAIT_S (D24)
UNCLASSIFIED = "litwik could not tell which device this turn came from; send the message again."
CLASSIFY_WAIT_S = 10
DRAIN_S = 30  # how long ClaudeRuntime.close waits for the reader to read what Claude Code wrote before it exits (D26)
REMOTE_S = 65  # a whole Remote Control request, its write included: the SDK's own 60 s starts only after the write (D15)
INTERRUPT_S = 10  # an interrupt on close; a write Claude Code no longer reads would block it for ever
CLOSE_WAIT_S = 10  # how long Session.close waits for its chat to close before it cancels it (more while a drain runs)
SETUP_ROUNDS = 90  # tool rounds a setup run may take with an openai-compatible agent: it tries dozens of searches
# What a chat may do: only read; make changes, each put to the person first; draft a new wiki's setup in one run; or,
# for Claude Code only and by the person's own choice in the pane, work with Claude Code's full tools ("full": commands,
# code, the web, agents of its own), as a Claude Code session in the wiki's folder would, asking as Claude Code asks;
# or "auto": the full tools in Claude Code's own auto mode, where its safety check decides each action that full mode
# puts to the person (what this chat never allows stays refused).
MODES = ("read", "edit", "setup", "full", "auto")
EFFORTS = ("low", "medium", "high", "xhigh", "max")  # Claude Code's effort levels; "" is the model's own default


def mode_of(value: Any) -> str:
    """One of MODES. True and False are what callers passed before there was a third."""
    return "edit" if value is True else value if value in MODES else "read"


def changes(mode: Any) -> bool:
    """Whether a chat in this mode may change things: each change put to the person first, or (auto) to Claude Code's
    own safety check."""
    return mode_of(mode) in ("edit", "full", "auto")


# what the chat's guard gives back in auto mode for a call full mode would put to the person: nothing decided here, and
# not allowed outright either (a read outside the chat's folders is not), so Claude Code's own check decides it
_LEFT_TO_CLAUDE: dict = {}


def full_tools(mode: Any) -> bool:
    """Whether a chat in this mode has Claude Code's full tools ("full", or "auto")."""
    return mode_of(mode) in ("full", "auto")


def effort_of(value: Any) -> str:
    """One of EFFORTS, or "" for the model's own default."""
    return value if value in EFFORTS else ""

# what a Claude Code chat on a lab server wiki is told besides CLAUDE_APPEND
REMOTE_NOTE = ("This chat is on {title}, a wiki a lab server publishes, and that wiki is read-only. The working folder is a "
               "copy of its pages (index.md and wiki/); its papers, passages and Library answer through the {name} tools. "
               "The user's own documents are read with document_outline and, when the user allows this chat to edit, changed "
               "with edit_document. There are no linked folders or setup tools in this chat.")
BUILD_SERVER = "litwik-setup"  # the in-process tools a Claude Code chat gets for the wiki's setup (buildtools.py)
DOCS_SERVER = "litwik-docs"  # the in-process tools a Claude Code chat gets for the user's documents


def remote_allowed_tools(name: str) -> list[str]:
    """The tools a Claude Code chat on the lab server wiki `name` (its alias) may use without asking: the read tools,
    the server's tools and the outline of the member's documents. edit_document is put to the user."""
    return [*READ_TOOLS, "ToolSearch", "Skill", f"mcp__{name}", f"mcp__{DOCS_SERVER}__document_outline"]


# Which knowledge system a question is put to. The user chooses per message in the chat pane.
KNOWLEDGE = ("auto", "wiki", "papers")
KNOWLEDGE_NOTE = {
    "auto": ("Two knowledge systems answer questions here, and each tool says which it belongs to and what it is best for. "
             "The wiki (search_wiki, read_wiki_page) is a synthesis an agent wrote from the papers: best for orientation, what is "
             "already concluded on a topic, recorded contradictions and open questions, and which papers matter. The papers "
             "(search_papers, get_passage, find_citations) are the papers' own text: best for exact findings, numbers, methods, "
             "and anything you state as a finding or cite. Choose by the question; confirm in the papers what you take from the "
             "wiki before you cite it, and say which you used."),
    "wiki": ("For this question the user asked for an answer from the wiki's own pages only. Use search_wiki, list_wiki_pages "
             "and read_wiki_page; refer to pages as [[page-name]]. The papers' text is not offered in this turn: if the wiki has "
             "no page on it, say so, and say that the papers can be asked instead."),
    "papers": ("For this question the user asked for an answer from the papers' own text only. Use search_papers, get_passage "
               "and the other paper tools, and quote passages with their IDs. The wiki's pages are not offered in this turn."),
}
# what a Claude Code chat is told at the head of a message when the user chose one system for it
CLAUDE_TURN_NOTE = {
    "wiki": ("[For this question, answer from the wiki's own pages only. search_literature is limited to the wiki's pages for "
             "this turn, and you may read files under wiki/. Refer to pages as [[page-name]]. The papers' text is not available "
             "in this turn: if the wiki has no page on it, say so, and say that the papers can be asked instead.]\n\n"),
    "papers": ("[For this question, answer from the papers' own text only. search_literature is limited to the papers for this "
               "turn; use get_passage, find_citations and the other paper tools, and quote passages with their IDs. The wiki's "
               "pages are not available in this turn.]\n\n"),
}
# Whether a chat may change things is the user's switch in the pane, and it can be flipped between two messages.
# Claude Code keeps its conversation, so it is told at the head of the next message.
CLAUDE_MODE_NOTE = {
    "edit": ("[The user has now allowed this chat to make changes: to their documents with edit_document, to the wiki's setup "
             "with save_scope, save_questions and save_checks, and to the wiki's files. Each change is put to them to allow "
             "first.]\n\n"),
    "read": "[The user has made this chat read-only again: change nothing.]\n\n",
    "full": ("[The user has now given this chat Claude Code's full tools, as in a Claude Code session in this folder: "
             "commands, code, the web and agents of your own, besides the wiki's tools. Commands (but the few Claude Code takes "
             "for harmless), changes to files, and reading outside the wiki's folders are put to them to allow first. Keys and sign-in files stay closed, and nothing is "
             "scheduled for later.]\n\n"),
    "setup": "[" + SETUP_RUN_SETUP_NOTE + " " + SETUP_RUN_NOTE + "]\n\n",
    "auto": ("[The user has now given this chat Claude Code's full tools in auto mode: commands, code, the web and agents of "
             "your own, besides the wiki's tools. Claude Code's safety check decides each action instead of the user; a few "
             "it may still put to them. Keys and sign-in files stay closed, and nothing is scheduled for later.]\n\n"),
}
# what a Claude Code chat on a lab server wiki is told when the user lets it edit (CLAUDE_MODE_NOTE's "edit" for one)
CLAUDE_REMOTE_EDIT_NOTE = ("[The user has now allowed this chat to change their documents with edit_document; the lab server wiki "
                           "stays read-only. Each change is put to them to allow first.]\n\n")
# the tools of each system; a tool not listed (the corpus's size, the user's documents) is offered whatever the choice
TOOL_SYSTEM = {
    "search_wiki": "wiki", "list_wiki_pages": "wiki", "read_wiki_page": "wiki",
    "search_papers": "papers", "get_passage": "papers", "get_paper": "papers", "get_figure_legend": "papers", "find_citations": "papers",
    "check_draft": "papers", "related_papers": "papers", "list_papers": "papers", "search_works": "papers", "get_work": "papers",
    "similar_works": "papers", "list_works": "papers",  # library_overview, like corpus_stats, belongs to neither
}
ONLY = {"wiki": "the wiki's own pages", "papers": "the papers' own text"}


def knowledge_of(value: Any) -> str:
    """The knowledge choice a request names, or "auto"."""
    return value if value in KNOWLEDGE else "auto"


# ---------------------------------------------------------------------------------------------- the agents on offer
def agents() -> dict[str, dict]:
    """Built-in agents, changed and extended by [agents.*] in ~/.litwik/agents.toml."""
    out = {name: dict(spec) for name, spec in BUILT_IN.items()}
    path = config.home() / "agents.toml"
    if path.exists():
        with path.open("rb") as f:
            for name, spec in tomllib.load(f).get("agents", {}).items():
                out[name] = out.get(name, {"kind": "openai-compatible", "label": name}) | spec
    return out


def claude_cli() -> str | None:
    """The Claude Code the user installed: the one their sign-in belongs to."""
    for candidate in (Path.home() / ".local" / "bin" / "claude.exe", Path.home() / ".local" / "bin" / "claude"):
        if candidate.is_file():
            return str(candidate)
    return shutil.which("claude")


_CLAUDE_STATUS: list = [0.0, {}]


def claude_status() -> dict:
    """What the installed Claude Code says about its own sign-in, e.g. {"loggedIn": false, "authMethod": "none"}.
    {} when it cannot be asked. Cached for a minute. litwik only reads this answer; signing in is `claude auth login`."""
    if time.time() - _CLAUDE_STATUS[0] < 60:
        return _CLAUDE_STATUS[1]
    cli, status = claude_cli(), {}
    if cli:
        try:
            done = subprocess.run([cli, "auth", "status"], capture_output=True, text=True, timeout=20,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            start = done.stdout.find("{")
            status = json.loads(done.stdout[start:]) if start >= 0 else {}
        except (OSError, subprocess.SubprocessError, ValueError):
            status = {}
    _CLAUDE_STATUS[:] = [time.time(), status if isinstance(status, dict) else {}]
    return _CLAUDE_STATUS[1]


def on_key(spec: dict) -> bool:
    """Whether a Claude connection runs on an API key of the user's (billed by use), not on their own sign-in."""
    return spec.get("kind") == "claude-code" and spec.get("auth") == "key"


def bundled_cli() -> str | None:
    """The agent program the Claude Agent SDK brings with it (its wheel holds one for this system), or None."""
    import importlib.util

    try:
        found = importlib.util.find_spec("claude_agent_sdk")
    except (ImportError, ValueError):
        found = None
    if found is None or not found.origin:
        return None
    program = Path(found.origin).parent / "_bundled" / ("claude.exe" if os.name == "nt" else "claude")
    return str(program) if program.is_file() else None


def claude_program(spec: dict) -> str | None:
    """The program a Claude connection runs. On the user's own sign-in: the Claude Code they installed, which is the one
    their sign-in belongs to. On a key: the SDK's own program, the same for everyone, else an installed one."""
    return (bundled_cli() or claude_cli()) if on_key(spec) else claude_cli()


def claude_env(spec: dict) -> dict[str, str]:
    """What a Claude connection adds to its program's environment: on a key, the key (which the program then uses
    before any sign-in it may also have), and the switch that keeps credentials out of the environment of what the
    program itself starts (a command a chat with full tools runs would otherwise inherit the key); on the user's own
    sign-in, nothing."""
    key = api_key(spec) if on_key(spec) else ""
    return {"ANTHROPIC_API_KEY": key, "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1"} if key else {}


def claude_ready(spec: dict, ask: bool = True) -> str:
    """Why a Claude connection cannot be used right now; '' when it can. `ask` False leaves out the question that takes
    a moment (the program's own answer about its sign-in) and goes by the last answer."""
    if on_key(spec):
        if claude_program(spec) is None:
            return "The agent program is missing from this installation (the Claude Agent SDK brings it). Install litwik again."
        if not api_key(spec):
            where = config.home() / spec.get("key_file", "keys/anthropic_key.txt")
            return f"Needs your Anthropic API key: paste it in under Agents (it is kept in {where}), or set {spec.get('key_env', 'ANTHROPIC_API_KEY')}."
        return ""
    if claude_cli() is None:
        return ("This route uses Claude Code, Anthropic's own program, which is not installed on this computer (no `claude` "
                "program found). Install it and sign in to it yourself, or use Claude with an API key instead (Agents).")
    status = claude_status() if ask else _CLAUDE_STATUS[1]
    if status.get("loggedIn") is False:
        return ("The Claude Code on this computer is not signed in. litwik has no sign-in for Claude: open a terminal, run "
                "`claude auth login` and sign in with your own Claude account. Or use Claude with an API key instead (Agents).")
    return ""


def api_key(spec: dict) -> str:
    """The agent's key from its environment variable or its file under ~/.litwik. '' when there is none."""
    key = os.environ.get(spec.get("key_env") or "", "")
    if not key and spec.get("key_file"):
        path = config.home() / spec["key_file"]
        for candidate in (path, path.with_name(path.name + ".txt")):  # Notepad may add a second .txt
            if candidate.is_file():
                key = candidate.read_text(encoding="utf-8-sig").strip().splitlines()[0].strip() if candidate.stat().st_size else ""
                break
    return key


def _host(url: str) -> str:
    rest = url.split("://", 1)[-1].split("/", 1)[0]
    return rest if rest.startswith("[") else rest.rsplit(":", 1)[0]


def _request(spec: dict, path: str, body: dict | None = None, timeout: float = 60):
    headers = {"Content-Type": "application/json", "User-Agent": "litwik-agent/0.1"}
    key = api_key(spec)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = None if body is None else json.dumps(body).encode("utf-8")
    return urllib.request.urlopen(urllib.request.Request(spec["base_url"].rstrip("/") + path, data=data, headers=headers),
                                  timeout=timeout)


_MODELS: dict[str, tuple[float, list[str]]] = {}


def served_models(name: str, spec: dict) -> list[str]:
    """The models an endpoint lists, cached for a minute. [] when it cannot be reached."""
    cached = _MODELS.get(name)
    if cached and time.time() - cached[0] < 60:
        return cached[1]
    try:
        with _request(spec, "/models", timeout=2.5) as r:
            models = sorted(m["id"] for m in json.load(r).get("data", []) if m.get("id"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError):
        models = []
    _MODELS[name] = (time.time(), models)
    return models


# The models a Claude connection's program offers, as it lists them when it starts (its own model picker's list). Claude
# Code updates often and its list moves, so the service reads it again as it starts (refresh_claude_models) and once a
# day while it runs; claude_models.json, by program and file time, holds the last list for the moments before.
_CLAUDE_MODELS: dict[str, tuple[float, list[dict]]] = {}  # by program|file time: (when read, the list); [] = no answer
_ASKING = threading.Lock()  # one start of the program at a time
CLAUDE_MODELS_RETRY_S = 300  # a program that did not answer is asked again after this
CLAUDE_MODELS_FRESH_S = 24 * 3600  # a list read this long ago is read again, in the background
CLAUDE_MODELS_WAIT_S = 30


def _choice(entry: dict) -> dict | None:
    """One model of Claude Code's list as the pane shows it: its value ("" for Claude Code's own default), its name, a line
    about it, its effort levels, whether auto mode is open to it, and whether Claude Code lists it under more models."""
    value = str(entry.get("value") or "")
    if not value:
        return None
    return {"value": "" if value == "default" else value, "label": str(entry.get("displayName") or value),
            "about": str(entry.get("description") or ""),
            "efforts": [e for e in entry.get("supportedEffortLevels") or [] if e in EFFORTS] if entry.get("supportsEffort") else [],
            "auto": bool(entry.get("supportsAutoMode")), "more": bool(entry.get("overflow"))}


def _ask_models(program: str, spec: dict) -> list[dict]:
    """Start the program once, with no tools and no settings, and read the models it lists as it starts (no message
    is sent, so nothing is billed)."""
    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

    async def ask() -> list[dict]:
        options = ClaudeAgentOptions(cli_path=program, cwd=str(config.home()), tools=[], setting_sources=[], strict_mcp_config=True,
                                     env={"CLAUDE_CODE_SIMPLE": "", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", **claude_env(spec)})
        async with ClaudeSDKClient(options) as client:
            info = await client.get_server_info() or {}
        return [c for c in map(_choice, info.get("models") or []) if c is not None]

    return asyncio.run(asyncio.wait_for(ask(), CLAUDE_MODELS_WAIT_S))


def _models_file() -> Path:
    return config.home() / "claude_models.json"


def _saved_models() -> dict[str, list[dict]]:
    saved: Any = {}
    with contextlib.suppress(OSError, ValueError):
        saved = json.loads(_models_file().read_text(encoding="utf-8"))
    return {k: v for k, v in saved.items() if isinstance(v, list) and v} if isinstance(saved, dict) else {}


def _read_models(program: str, key: str, spec: dict) -> list[dict]:
    """Ask the program for its list now, and keep it (in memory, and in the file when it answered)."""
    with _ASKING:
        try:
            found = _ask_models(program, spec)
        except Exception as exc:  # noqa: BLE001 - not signed in, an old program, or it did not answer in time
            print(f"litwik: could not read the models of {program}: {type(exc).__name__}: {exc}"[:300], file=sys.stderr, flush=True)
            found = []
        had = _CLAUDE_MODELS.get(key, (0.0, []))[1]
        if not found and had:  # a failed read keeps the list it had, and is tried again after CLAUDE_MODELS_RETRY_S
            _CLAUDE_MODELS[key] = (time.time() - CLAUDE_MODELS_FRESH_S + CLAUDE_MODELS_RETRY_S, had)
            return had
        _CLAUDE_MODELS[key] = (time.time(), found)
        if found:
            with contextlib.suppress(OSError, ValueError):
                path = _models_file()
                path.parent.mkdir(parents=True, exist_ok=True)
                # (only the programs on this computer now: an older version's list goes)
                kept = {k: v for k, v in _saved_models().items() if k.split("|")[0] != program}
                path.write_text(json.dumps(kept | {key: found}, indent=1), encoding="utf-8")
        return found


def _program_key(spec: dict) -> tuple[str, str] | None:
    program = claude_program(spec)
    if not program:
        return None
    try:
        return program, f"{program}|{os.stat(program).st_mtime}"  # (a new version is a new file: its own list)
    except OSError:
        return None


def claude_models(spec: dict, fresh: bool = False) -> list[dict]:
    """The models a Claude connection offers (_choice), as its program lists them; [] when it cannot be asked (then the
    connection's fixed list is shown). `fresh`: ask the program now. Otherwise the list read last, from memory or from
    claude_models.json; one read more than a day ago is read again in the background, and the old one given meanwhile."""
    found = _program_key(spec)
    if found is None:
        return []
    program, key = found
    if fresh:
        return _read_models(program, key, spec)
    seen = _CLAUDE_MODELS.get(key)
    if seen is not None:
        age = time.time() - seen[0]
        if seen[1] and age > CLAUDE_MODELS_FRESH_S and not _ASKING.locked():
            threading.Thread(target=_read_models, args=(program, key, spec), daemon=True).start()
        if seen[1] or age < CLAUDE_MODELS_RETRY_S:
            return seen[1]
    saved = _saved_models()
    if key in saved and seen is None:  # the list from before this start, until the start-up read has answered
        _CLAUDE_MODELS[key] = (0.0, saved[key])  # (read at time 0: the next look after this one reads it again)
        return saved[key]
    return _read_models(program, key, spec)


def refresh_claude_models() -> None:
    """Read each ready Claude connection's list from its program now: the service does this as it starts, in the
    background, so the menu follows Claude Code's updates."""
    for spec in agents().values():
        if spec.get("kind") == "claude-code" and not claude_ready(spec):
            claude_models(spec, fresh=True)


def sends_to(spec: dict) -> str:
    """Where what a Claude connection reads is sent, in the app's words."""
    return "Anthropic, with your own API key" if on_key(spec) else "Anthropic, on your own sign-in"


def describe() -> list[dict]:
    """Every agent with whether it can be used right now, and why not when it cannot. Never includes a key."""
    out = []
    for name, spec in agents().items():
        entry = {"id": name, "kind": spec["kind"], "label": spec.get("label", name), "model": spec.get("model", ""),
                 "models": list(spec.get("models", [])), "edits": True, "full": spec["kind"] == "claude-code",
                 "edit_scope": "the wiki, its setup and your documents" if spec["kind"] == "claude-code" else "your documents and this wiki's setup"}
        if spec["kind"] == "claude-code":
            note = claude_ready(spec)
            choices = claude_models(spec) if not note else []
            if choices:  # the program's own list: its values are what the model picker sends
                entry["models"] = [c["value"] for c in choices]
            entry |= {"available": not note, "local": False, "sends_to": sends_to(spec), "note": note, "choices": choices}
        else:
            host = spend.hostname(str(spec.get("base_url", "")))  # as a URL parser reads it (localhost@api... is api...)
            local = host in ("localhost", "127.0.0.1", "::1")
            has_key = bool(api_key(spec))
            listed = served_models(name, spec) if (local or has_key or not spec.get("needs_key")) else []
            entry["models"] = entry["models"] or listed
            if spec.get("needs_key") and not has_key:
                where = config.home() / spec.get("key_file", f"keys/{name}_key.txt")
                note = (f"Needs an API key: paste it in under Agents (it is kept in {where})"
                        + (f", or set {spec['key_env']}" if spec.get("key_env") else "") + ".")
            elif local and not listed:
                note = f"Nothing is answering at {spec.get('base_url')}. Start the model server first."
            else:
                note = ""
            entry |= {"available": not note, "local": local, "note": note,
                      "sends_to": "this computer only" if local else host}
        out.append(entry)
    return out


# ---------------------------------------------------------------------------------------------- tools for our own loop
class WikiTools:
    """The wiki's lookups as Chat Completions tools: the knowledge base's nine, plus the wiki's pages and the wider
    list of works in scope. Schemas come from the same definitions the MCP server publishes."""

    def __init__(self, wiki: config.Wiki):
        from .kb import Kb
        from .works import LibraryTools, Works

        self.wiki, self.kb, self.works = wiki, Kb(wiki), Works(wiki)
        self.library = LibraryTools(self.works)
        # a chat gets one search tool per knowledge system, each saying what it is best for, in place of the
        # knowledge base's single search_literature with its `layer` argument
        self.calls: dict[str, Callable[..., Any]] = {"search_wiki": self.search_wiki, "search_papers": self.search_papers}
        self.calls |= {t.__name__: t for t in self.kb.tools() if t.__name__ not in ("get_figure", "search_literature")}
        self.calls |= {f.__name__: f for f in (self.get_figure_legend, self.list_wiki_pages, self.read_wiki_page,
                                               *self.library.tools(),
                                               self.list_documents, self.read_document, self.document_outline,
                                               self.list_linked_files, self.read_linked_file, self.search_linked_files,
                                               self.view_linked_image, self.switch_wiki)}
        self.writes: dict[str, Callable[..., Any]] = {"edit_document": self.edit_document}  # offered only in a chat that may edit
        from .buildtools import BuildTools

        self.build = BuildTools(wiki)  # the wiki's setup: read by any chat, changed only by one that may edit
        self.calls |= self.build.reads
        self.writes |= self.build.writes
        self.seen: dict | None = None  # the picture view_linked_image last looked at, for the runtime to show the model
        self._schemas: dict[tuple, list[dict]] = {}
        # the chat's own switch (Session.switch) and the wikis it may change to (the service's dict): set by the session,
        # kept by rebind; without them switch_wiki refuses
        self.switcher: Callable[..., dict] | None = None
        self.wikis: dict | None = None

    def offered(self, knowledge: str = "auto") -> list[str]:
        """The read tools a turn gets: every tool when the model chooses, else one system's tools and the ones that
        belong to neither."""
        return [name for name in self.calls if knowledge == "auto" or TOOL_SYSTEM.get(name, knowledge) == knowledge]

    def switch_wiki(self, wiki: str) -> dict:
        """Change which wiki this chat searches and cites from, among the wikis on this computer: {names}. Do it when the user asks, or when the task needs another wiki's papers, without asking first; say in your reply which wiki you are now on. The open document stays the same."""
        if self.switcher is None:
            return {"error": "this chat cannot change wiki"}
        try:
            got = self.switcher(wiki, by="agent")
        except KeyError as exc:
            return {"error": exc.args[0] if exc.args else str(exc)}  # str() of a KeyError would add quotes around the message
        except ValueError as exc:  # a lab server wiki: a chat does not change to it
            return {"error": str(exc)}
        return {"wiki": got["wiki"], "title": got["title"], "note": f"Now searching {got['title']}."}

    def switch_description(self) -> str:
        """switch_wiki's description, with the names of the wikis the chat may change to."""
        return " ".join((WikiTools.switch_wiki.__doc__ or "").split()).replace("{names}", ", ".join(sorted(self.wikis or {})))

    def search_wiki(self, query: str, k: int = 8, page_types: list[str] | None = None) -> list[dict]:
        """THE WIKI. Search the wiki's own pages (overview, concept, debate, hub, synthesis and source pages) by
        section, by meaning and by words. Best for: getting oriented on a topic, what the wiki already concludes,
        where contradictions and open questions are recorded, and which papers bear on a question. Each hit is one
        section with its page name, page type, title and heading; read the whole page with read_wiki_page.
        `page_types` narrows it (for example ['concept', 'debate']). A wiki page is a synthesis an agent wrote from
        the papers, not a source: refer to it as [[page-name]] and cite the papers it cites, not the page."""
        from .search import has_wiki_layer

        if not has_wiki_layer(self.kb.conn()):
            return [{"note": "This wiki's pages are not in the search index yet (a library update puts them there: Manage, Run now). "
                             "Until then, find pages with list_wiki_pages and read them with read_wiki_page."}]
        return self.kb.search_literature(query, k=max(1, min(k, 20)), layer="wiki", page_types=page_types)

    def search_papers(self, query: str, k: int = 8, papers: list[str] | None = None, kinds: list[str] | None = None,
                      filters: dict | None = None, boost: dict | None = None) -> list[dict]:
        """THE PAPERS. Search the papers' own text: full text, figure legends, tables and supplements of the papers read
        in full, by meaning and by words. Best for: exact findings, numbers, sample sizes, methods, a passage to
        quote, checking a statement against its source, and finding what to cite. Each hit is a verbatim passage with
        its passage ID, short citation, section, the references it cites and the figures it mentions. `papers` limits
        it to citekeys; `kinds` to any of abstract, body, figure, table, supplement. Say in the query which study you
        mean (species, area, what was done). `boost` puts papers with some tags a little forward, such as
        {"species": ["mouse"], "area": ["a1"]}; `filters` takes the same and leaves every other paper out, so use it only
        when a hit outside is useless ("year_from" and "year_to" are fields too). Neither is applied unless you ask; an
        unknown tag is an error that lists the tags there are. Quote passages exactly and cite them as (cite, pid).
        Nothing found here means absent from this corpus only."""
        return self.kb.search_literature(query, k=max(1, min(k, 20)), papers=papers, kinds=kinds, layer="paper",
                                         filters=filters, boost=boost)

    def get_figure_legend(self, figure_id: str) -> dict:
        """A figure's legend by ID such as 'schneider-2014-corollary-discharge#fig2'. Returns the verbatim legend."""
        row = self.kb.conn().execute(f"SELECT pid, label, text FROM passages WHERE pid = ? AND {owntext.figures()}", (figure_id,)).fetchone()
        return dict(row) if row else {"error": f"no figure {figure_id}; get_paper lists a paper's figure IDs"}

    def list_wiki_pages(self) -> list[dict]:
        """THE WIKI. Every page of the wiki (overview, debates, concepts, circuits, methods, syntheses, hubs, sources):
        name, type, title. Best for: seeing what the wiki covers, on a small wiki; on a large one search_wiki finds
        the page faster."""
        from .common import frontmatter

        out = []
        for path in sorted((self.wiki.root / "wiki").rglob("*.md")):
            fm = frontmatter(path)
            out.append({"page": path.stem, "type": fm.get("type", ""), "title": fm.get("title", path.stem)})
        return out

    def read_wiki_page(self, page: str) -> dict:
        """THE WIKI. One wiki page's Markdown by its name, as search_wiki or list_wiki_pages gives it. Best for: the
        wiki's full account of a topic, with its evidence, contradictions and open questions. Pages cite source pages
        as [[citekey]] and figure panels as Fig. 2c; those papers' own text is what search_papers and get_passage read."""
        path = next((p for p in (self.wiki.root / "wiki").rglob("*.md") if p.stem == page), None)
        return {"page": page, "markdown": path.read_text(encoding="utf-8")} if path else {"error": f"no page {page}"}

    def list_documents(self) -> list[dict]:
        """The documents the user is writing in the app: name, title, length and when each was last changed."""
        return self._documents().listing()

    def read_document(self, document: str) -> dict:
        """One document's draft by the name list_documents gives, as text: headings, paragraphs, lists and tables in
        Markdown, without the fonts and spacing the document carries. Citations look like [@citekey] or, with the
        supporting passage, [@citekey#p12]. A footnote is written where its number stands, as ^[the note's text]."""
        from . import richdoc
        from .documents import DocumentError

        try:
            d = self._documents().get(document)
        except DocumentError as exc:
            return {"error": str(exc)}
        return {"document": d["id"], "title": d["title"], "markdown": richdoc.to_markdown(richdoc.parse(d["html"])),
                "cited": [r["key"] for r in d["refs"]]}

    def document_outline(self, document: str) -> dict:
        """A document block by block, each with the id that edit_document's operations name: {id, kind, text}. Text is
        Markdown with citations as [@citekey#p12]. A footnote appears twice: where its number stands in its block,
        as ^[the note's text], and right after that block as an entry of its own (kind "footnote 3") whose id names
        the note. An entry inside a text box carries "box": the box's id. Also lists the image files the document holds. Read this before changing a document, and again
        after a change that replaced one block by several."""
        from .documents import DocumentError

        try:
            return self._documents().outline(document)
        except DocumentError as exc:
            return {"error": str(exc)}

    def edit_document(self, document: str, operations: list[dict]) -> dict:
        """Change a document the user is writing. `operations` is a list, applied in order, all or none:
        {"op": "insert", "after": block id or "start" or "end", "markdown": "..."} adds paragraphs, headings, lists or a
        pipe table; {"op": "replace", "block": id, "markdown": "..."} rewrites one block, which keeps its formatting;
        {"op": "delete", "block": id}; {"op": "cite", "block": id, "after": "words of that block", "citation":
        "[@citekey#p12; @other]"} adds a citation after those words; {"op": "footnote", "block": id, "after": "words of
        that block", "markdown": "the note's text"} adds a footnote whose number stands after those words; {"op":
        "figure", "after": id or "start" or "end", "figure": "citekey#fig2" (a figure of the corpus) or "linked":
        "Folder/path/name.png" (a picture of a linked folder, as list_linked_files names it) or "file":
        "figures/name.png", "caption": "...", "width": 60, "wrap": "none", "left" or "right"} inserts a picture with its
        caption; "caption_width": 100 gives the caption its own width (percent of the text), else it is as wide as the
        picture. A footnote has its own id in the outline: "replace" with that id rewrites the note, "delete" removes
        it, "cite" adds a citation inside it. Markdown is plain: **bold**, *italic*, # headings, - lists, citations as
        [@citekey#p12] from passages you have read, and a footnote in place as ^[the note's text]; a block you
        rewrite without its ^[...] loses that note. Equations are written in LaTeX, $...$ in a sentence and $$...$$ on
        a line of their own (numbered); the outline shows them the same way. A text box holds paragraphs and display
        equations in the text flow, at the top level only: {"op": "box", "after": id or "start" or "end", "markdown":
        "...", "width": 50, "align": "center", "wrap": "none", "border": true} adds a box holding the Markdown's
        paragraphs and equations (empty Markdown: one empty paragraph); {"op": "box", "blocks": [id, ...]} moves
        consecutive top-level paragraphs or equations into a new box, ids kept; {"op": "box", "box": id, "width": 30}
        changes only the settings named of that box; {"op": "unbox", "box": id} puts the box's paragraphs and equations
        where it stood, ids kept. Settings are optional: "width" a whole percent of the text width (10-100), "align"
        "left", "center" or "right", "wrap" "none", "left", "right" or "both" (a wrapped box is not aligned), "border"
        true or false. A box op names one of after, blocks or box. Outline entries inside a box carry "box": the box's
        id; "insert" after one of them puts paragraphs and equations into the box; "delete" with a box's id removes the
        box and its text; "replace", "cite" and "footnote" name a paragraph or equation inside the box, not the box.
        Block ids come from document_outline. The draft as it stood is kept in the document's history."""
        from .documents import DocumentError, Documents

        try:
            return Documents(self.wiki).edit(document, operations, "agent")
        except DocumentError as exc:
            return {"error": str(exc)}

    # -- the folders linked to a document: the user's own figures, code and notes
    def _documents(self):
        from .documents import Documents

        return Documents(self.wiki)

    def list_linked_files(self, document: str, folder: str = "", contains: str = "") -> dict:
        """THE USER'S OWN FILES. The files in the folders linked to a document (for example a manuscript's working
        figures and the code of its analysis): each as "Folder/path/name.ext" with its kind (picture, text, notebook,
        pdf, word, other), size and date. `folder` keeps it to one linked folder, `contains` to paths with those
        letters. Best for: finding the figure, script or notes the user means. These are unpublished working files,
        not papers of the corpus."""
        from .documents import DocumentError

        try:
            found = self._documents().linked_files(document, folder, contains, 400)
        except DocumentError as exc:
            return {"error": str(exc)}
        if not found["folders"]:
            return {"folders": [], "note": "No folder is linked to this document. The user links one under Files, beside the page."}
        return found

    def read_linked_file(self, document: str, file: str, start: int = 0) -> dict:
        """THE USER'S OWN FILES. The text of one linked file, named as list_linked_files gives it: code and plain text
        as they are, a notebook's cells with what they printed, a Word document's paragraphs, a PDF's text. Long
        files come in parts: when `more` is true, ask again with `start` set to the `end` you were given. Best for:
        how an analysis was done, what a script computes, numbers and parameters, the user's notes and earlier
        drafts. Say which file a statement comes from."""
        from .documents import DocumentError

        try:
            return self._documents().linked_read(document, file, start)
        except DocumentError as exc:
            return {"error": str(exc)}

    def search_linked_files(self, document: str, query: str, folder: str = "") -> dict:
        """THE USER'S OWN FILES. The lines of the linked text, code and notebook files that contain `query` (plain
        letters, any case), each with its file and line number. Best for: where a variable, a function, a threshold
        or a figure's name is defined or used."""
        from .documents import DocumentError

        try:
            return self._documents().linked_search(document, query, folder)
        except DocumentError as exc:
            return {"error": str(exc)}

    def view_linked_image(self, document: str, file: str) -> dict:
        """THE USER'S OWN FILES. Look at one linked picture (PNG, JPEG, TIFF, SVG, or the first page of a PDF figure),
        named as list_linked_files gives it. You are shown the picture itself when the model in use can take
        pictures; otherwise you are told its size only. Best for: what a figure shows, before describing it in the
        text or writing its caption. To put it in the document, use edit_document's figure operation with "linked"."""
        from .documents import DocumentError

        try:
            seen = self._documents().linked_look(document, file)
        except DocumentError as exc:
            return {"error": str(exc)}
        self.seen = {"file": file, "data": seen["data"], "media": seen["media"]}  # the runtime hands the picture to the model
        return {k: v for k, v in seen.items() if k not in ("data", "media")}

    def describe_edit(self, arguments: dict) -> str:
        """What an edit_document call would do, in words, for the person asked to allow it."""
        from .documents import Documents

        return Documents(self.wiki).describe_edit(str(arguments.get("document", "")), arguments.get("operations") or [])

    def writable(self, mode: Any) -> dict[str, Callable[..., Any]]:
        """The tools that change something, by what the chat may do. A read-only chat has none. One that may make
        changes has the documents' and the setup's (each change put to the person) and the start summary. A setup
        run has the setup's and the start summary, and nothing else."""
        mode = mode_of(mode)
        if changes(mode):
            return self.writes | self.build.frees
        return self.build.writes | self.build.frees if mode == "setup" else {}

    def asks(self, name: str, mode: Any) -> bool:
        """Whether this change is put to the person first: every change of a chat that may make them, except the
        start summary, which changes nothing that is built. A setup run asks nothing."""
        return changes(mode) and name.rsplit("__", 1)[-1] in self.writes

    def refusal(self, name: str, arguments: dict, mode: Any = "edit") -> str:
        """Why a change to the wiki's setup would be refused as it stands, for the agent to correct; "" when it would
        go through, and for any other tool. Asked before the person is, so that they are never asked to allow a
        change that cannot be saved. A setup run changes only a wiki that has not been built yet."""
        from . import builder

        short, mode = name.rsplit("__", 1)[-1], mode_of(mode)
        if short not in self.build.writes and short not in self.build.frees:
            return ""
        if mode == "setup" and short in self.build.writes and builder.counts(self.wiki).get("candidates"):
            return ("Not in this run: this wiki is already being built, so a change to its setup is put to the person. Tell them "
                    "they can ask for it in the chat, with the switch that lets it make changes turned on.")
        problem = self.build.problem(short, arguments)
        if not problem:
            return ""
        start = "Not put to the user, because it" if changes(mode) and short in self.build.writes else "Not saved: it"
        return f"{start} would be refused as it stands: {problem} Correct it and call {short} again."

    def describe_change(self, name: str, arguments: dict) -> tuple[str, str]:
        """What a tool that changes something would do, for the person asked to allow it: (title, description)."""
        if name.endswith("edit_document"):
            return f"Change the document {arguments.get('document', '')}", self.describe_edit(arguments)
        return self.build.describe(name.rsplit("__", 1)[-1], arguments)

    async def schemas(self, mode: Any = "read", knowledge: str = "auto") -> list[dict]:
        """The tools a turn is offered, as Chat Completions tool definitions. `mode` is what the chat may do (MODES)."""
        mode = mode_of(mode)
        key = (mode, knowledge, tuple(sorted(self.wikis or {})))  # the wikis switch_wiki names: the service may add one
        if key not in self._schemas:
            from mcp.server.mcpserver import MCPServer

            server = MCPServer("litwik-agent-tools")
            for fn in (*(self.calls[name] for name in self.offered(knowledge)), *self.writable(mode).values()):
                told = self.switch_description() if fn == self.switch_wiki else " ".join((fn.__doc__ or "").split())
                server.add_tool(fn, description=told)
            self._schemas[key] = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                                                "parameters": t.input_schema}} for t in await server.list_tools()]
        return self._schemas[key]

    def call(self, name: str, arguments: dict, mode: Any = "read", knowledge: str = "auto") -> tuple[bool, str]:
        """Run one tool. Returns (ok, text for the model), cut to a sane length."""
        fn = self.calls.get(name) or self.writable(mode).get(name)
        if fn is None:
            known = name in self.writes or name in self.build.frees
            return False, f"no tool named {name}" + ((" in a read-only chat" if mode_of(mode) == "read" else " in a setup run") if known else "")
        if name in self.calls and name not in self.offered(knowledge):
            return False, f"{name} is not offered in this turn: the user asked for an answer from {ONLY[knowledge]} only"
        try:
            text = json.dumps(fn(**arguments), ensure_ascii=False, default=str)
        except TypeError as exc:  # the model passed arguments the tool does not take
            return False, f"bad arguments for {name}: {exc}"
        except Exception as exc:  # noqa: BLE001 - the model gets the failure and can try something else
            return False, f"{name} failed: {type(exc).__name__}: {exc}"
        if len(text) > TOOL_RESULT_CHARS:
            text = text[:TOOL_RESULT_CHARS] + f' ... [cut: {len(text) - TOOL_RESULT_CHARS} more characters; ask for less at a time]'
        return True, text


@functools.cache
def _read_only_documents() -> type:
    """documents.Documents that never writes (the read tools of a chat on a lab server wiki: the wiki is read-only, and
    the member's documents change only through edit_document in edit mode)."""
    from . import richdoc
    from .documents import SLUG, Documents, pandoc

    class ReadOnlyDocuments(Documents):
        def _html(self, folder: Path) -> str:
            path = folder / "draft.html"
            if path.is_file():
                return path.read_text(encoding="utf-8")
            return richdoc.from_markdown((folder / "draft.md").read_text(encoding="utf-8"), pandoc())

        def draft(self, folder: Path) -> Path:  # (no draft.html made from draft.md)
            return folder / "draft.html"

        def tree(self, folder: Path) -> richdoc.Node:
            return richdoc.parse(self._html(folder))

        @staticmethod
        def _write(path: Path, text: str) -> None:  # (outline's added block ids stay in memory)
            return None

        def listing(self) -> list[dict]:
            out = []
            for folder in sorted(self.root.iterdir()) if self.root.is_dir() else []:
                if folder.is_dir() and SLUG.match(folder.name) and ((folder / "draft.html").is_file() or (folder / "draft.md").is_file()):
                    root = self.tree(folder)
                    changed = folder / "draft.html" if (folder / "draft.html").is_file() else folder / "draft.md"
                    out.append({"id": folder.name, "title": self._meta(folder)["title"], "words": len(re.findall(r"\w+", richdoc.plain_text(root))),
                                "citations": sum(len(g) for g in richdoc.citation_groups(root)),
                                "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(changed.stat().st_mtime))})
            return sorted(out, key=lambda d: d["updated"], reverse=True)

        def get(self, doc: str) -> dict:  # (what read_document reads)
            folder = self.folder(doc)
            refs, meta = self._refs(folder), self._meta(folder)
            return {"id": doc, **meta, "html": self._html(folder), "refs": [{"key": r.get("id", "")} for r in refs]}

    return ReadOnlyDocuments


class RemoteWikiTools(WikiTools):
    """A lab server wiki's lookups for our own loop (remote.RemoteContext): the names and schemas of WikiTools, from the
    same definitions, with the papers' tools run on the server (remote.call), the wiki's pages read from the mirrored
    release, and the member's own documents here. read_document and list_documents only read them; document_outline,
    edit_document and describe_edit run on labdocs.LabDocuments (the outline saves block ids, as a local chat's does),
    and edit_document is offered only to a chat that may change things. The server's wiki stays read-only: no
    switch_wiki, no linked files and no setup tools."""

    def __init__(self, context: RemoteContext):
        from .kb import Kb
        from .works import LibraryTools

        self.context = context
        # the pages are the mirror's; the documents folder is the member's own (as a chat of this computer has it); there
        # is no database here
        self.wiki = config.Wiki(name=context.alias, title=context.title, root=Path(context.pages),
                                config_path=Path(context.pages) / "wiki.toml", kb_dir=Path(context.pages) / ".kb",
                                db_path=Path(context.pages) / ".kb" / "none.sqlite", hf_home=Path(context.pages) / ".hf",
                                embed_model="", rerank_model="", documents_dir=config.documents_root(), read_only=True)
        self.kb = self.works = self.library = None
        defined = Kb(self.wiki)  # (only for the tools' names, descriptions and arguments: they run on the server)
        self.calls: dict[str, Callable[..., Any]] = {"search_wiki": self.search_wiki, "search_papers": self.search_papers}
        self.calls |= {t.__name__: self._forwarded(t) for t in defined.tools() if t.__name__ not in ("get_figure", "search_literature")}
        self.calls |= {f.__name__: f for f in (self.get_figure_legend, self.list_wiki_pages, self.read_wiki_page,
                                               *(self._forwarded(t) for t in LibraryTools(None).tools()),
                                               self.list_documents, self.read_document, self.document_outline)}
        self.writes = {"edit_document": self.edit_document}  # offered only in a chat that may edit
        self.seen = None
        self._schemas = {}
        self.switcher = None
        self.wikis = None

    def _forwarded(self, tool: Callable[..., Any]) -> Callable[..., Any]:
        """The tool, run on the server: its name, description and arguments are the tool's own."""
        @functools.wraps(tool)
        def run(**arguments):
            inspect.signature(tool).bind(**arguments)  # arguments it does not take: TypeError, as a tool run here gives
            from . import remote as remote_mod

            return remote_mod.call(self.context, tool.__name__, arguments)
        return run

    def search_wiki(self, query: str, k: int = 8, page_types: list[str] | None = None) -> list[dict]:
        from . import remote as remote_mod

        return remote_mod.call(self.context, "search_literature",
                               {"query": query, "k": max(1, min(k, 20)), "layer": "wiki", "page_types": page_types})

    search_wiki.__doc__ = WikiTools.search_wiki.__doc__

    def search_papers(self, query: str, k: int = 8, papers: list[str] | None = None, kinds: list[str] | None = None,
                      filters: dict | None = None, boost: dict | None = None) -> list[dict]:
        from . import remote as remote_mod

        return remote_mod.call(self.context, "search_literature", {"query": query, "k": max(1, min(k, 20)), "papers": papers,
                                                                  "kinds": kinds, "layer": "paper", "filters": filters, "boost": boost})

    search_papers.__doc__ = WikiTools.search_papers.__doc__

    def get_figure_legend(self, figure_id: str) -> dict:
        from . import remote as remote_mod

        got = remote_mod.call(self.context, "get_figure", {"figure_id": figure_id})
        if not isinstance(got, list):
            return got if isinstance(got, dict) else {"error": f"no figure {figure_id}"}
        # its text parts only: a picture comes back as a placeholder string (these agents are not shown pictures)
        text = [p for p in got if isinstance(p, str) and not re.fullmatch(r"<[\w.]+ object at 0x[0-9a-fA-F]+>", p)]
        return {"figure": figure_id, "legend": "\n\n".join(text)}

    get_figure_legend.__doc__ = WikiTools.get_figure_legend.__doc__

    def _documents(self):
        """The member's documents, read without writing anything (read_document, list_documents): a draft kept only as
        draft.md is converted in memory."""
        return _read_only_documents()(self.wiki)

    def _lab_documents(self):
        """The member's documents as a document on this lab server wiki writes them (labdocs.LabDocuments)."""
        from .labdocs import LabDocuments

        return LabDocuments(self.context, {})

    def document_outline(self, document: str) -> dict:
        from .documents import DocumentError

        try:
            return self._lab_documents().outline(document)
        except DocumentError as exc:
            return {"error": str(exc)}

    document_outline.__doc__ = WikiTools.document_outline.__doc__

    def edit_document(self, document: str, operations: list[dict]) -> dict:
        from .documents import DocumentError

        try:
            return self._lab_documents().edit(document, operations, "agent")
        except DocumentError as exc:
            return {"error": str(exc)}

    edit_document.__doc__ = WikiTools.edit_document.__doc__

    def describe_edit(self, arguments: dict) -> str:
        return self._lab_documents().describe_edit(str(arguments.get("document", "")), arguments.get("operations") or [])

    describe_edit.__doc__ = WikiTools.describe_edit.__doc__

    def writable(self, mode: Any) -> dict[str, Callable[..., Any]]:
        return self.writes if changes(mode) else {}

    def asks(self, name: str, mode: Any) -> bool:
        return changes(mode) and name in self.writes

    def refusal(self, name: str, arguments: dict, mode: Any = "edit") -> str:
        return ""

    def call(self, name: str, arguments: dict, mode: Any = "read", knowledge: str = "auto") -> tuple[bool, str]:
        if name not in self.calls and name not in self.writes:
            return False, f"no tool named {name} in a chat on a lab server wiki"
        if name in self.writes and not changes(mode):
            return False, "this chat is read-only; switch it to edit to change documents"
        return super().call(name, arguments, mode, knowledge)


# ---------------------------------------------------------------------------------------------- runtimes
Emit = Callable[[dict], None]


class OpenAIRuntime:
    """Our own tool loop against a Chat Completions endpoint, streamed."""

    def __init__(self, session: "Session"):
        self.session = session
        # a chat on a lab server wiki (the wiki is read-only): the server's tools, the mirrored pages and the member's
        # documents, which edit_document changes in edit mode
        remote = getattr(session, "remote", None)
        self.tools = WikiTools(session.wiki) if remote is None else RemoteWikiTools(remote)
        self.knowledge_last = "auto"  # the knowledge choice of the last message, for a system message rebuilt by rebind()
        self.messages: list[dict] = [{"role": "system", "content": self._system("auto")}]
        self.stop = threading.Event()
        self.chat_id = uuid.uuid4().hex[:16]  # the chat's name on disk (chatlog.save)
        self.said: list[int] = []  # where the person's own messages are in `messages`
        self.failed: list[int] = []  # where the answers of tool calls that failed are
        self.unsaved = False  # from the start of a run until a save works

    def go_on(self, past: chatlog.Past) -> None:
        """Take up a saved chat: its messages after the present system message, under its own id."""
        self.chat_id = past.id
        self.messages = [self.messages[0], *past.messages[1:]]
        self.said, self.failed = list(past.said), list(past.failed)

    def rebind(self) -> None:
        """Follow the session to the wiki it now reads (Session.switch): that wiki's tools, and a system message naming it."""
        old, self.tools = self.tools, WikiTools(self.session.wiki)
        self.tools.switcher, self.tools.wikis = old.switcher, old.wikis
        self.messages[0]["content"] = self._system(self.knowledge_last)

    @property
    def may_edit(self) -> bool:
        """Read at every message: the user can let a chat edit, or stop it, without starting the chat again."""
        return self.session.mode == "edit"

    @property
    def mode(self) -> str:
        """What this chat may do, read at every message (MODES)."""
        return mode_of(self.session.mode)

    def _system(self, knowledge: str) -> str:
        editing = {"read": READ_ONLY_NOTE, "edit": EDIT_NOTE, "setup": SETUP_RUN_NOTE}[self.mode]
        setup = {"read": SETUP_READ_NOTE, "edit": SETUP_EDIT_NOTE, "setup": SETUP_RUN_SETUP_NOTE}[self.mode]
        remote = getattr(self.session, "remote", None)
        if remote is not None and self.mode == "edit":  # a lab server wiki has no setup of the member's to change
            editing, setup = EDIT_NOTE, ""
        title = self.session.wiki.title if remote is None else remote.title
        return OPENAI_SYSTEM.format(title=title, editing=editing, knowledge=KNOWLEDGE_NOTE[knowledge], setup=setup)

    async def _permit(self, name: str, arguments: dict, emit: Emit, tools: WikiTools | None = None) -> bool:
        """Ask the user to allow one change (to a document, or to the wiki's setup); wait for the answer in the pane.
        `tools` are the wiki tools the call is made with (the chat may have changed wiki since the turn began)."""
        tools = tools or self.tools
        request_id = uuid.uuid4().hex[:12]
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.session.pending[request_id] = future
        title, description = await asyncio.to_thread(tools.describe_change, name, arguments)
        emit({"type": "permission", "request_id": request_id, "tool": name, "input": arguments,
              "title": title, "description": description})
        try:
            return bool(await asyncio.wait_for(future, PERMISSION_WAIT_S))
        except asyncio.TimeoutError:
            return False
        finally:
            self.session.pending.pop(request_id, None)

    def _shown(self, pictures: list[dict]) -> dict:
        """The message that shows the model the pictures it asked to see."""
        import base64

        parts: list[dict] = [{"type": "text", "text": "The picture" + ("s" if len(pictures) > 1 else "") + " you asked to see: "
                              + ", ".join(p["file"] for p in pictures) + "."}]
        for p in pictures:
            parts.append({"type": "image_url", "image_url": {"url": f"data:{p['media']};base64,{base64.b64encode(p['data']).decode('ascii')}"}})
        return {"role": "user", "content": parts}

    def _stream_once(self, schemas: list[dict], emit: Emit) -> tuple[str, list[dict], dict]:
        """One model call. Text deltas are emitted as they arrive; returns the text, the tool calls and the usage."""
        body = {"model": self.session.model, "messages": self.messages, "tools": schemas, "stream": True}
        text, calls, usage = [], {}, {}
        with _request(self.session.spec, "/chat/completions", body, timeout=300) as response:
            for raw in response:
                if self.stop.is_set():
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except ValueError:
                    continue
                if chunk.get("error"):
                    raise RuntimeError(str(chunk["error"].get("message", chunk["error"]))[:500])
                usage = chunk.get("usage") or usage
                for choice in chunk.get("choices", []):
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        text.append(delta["content"])
                        emit({"type": "text", "delta": delta["content"]})
                    for call in delta.get("tool_calls") or []:
                        slot = calls.setdefault(call.get("index", 0), {"id": "", "name": "", "arguments": ""})
                        slot["id"] = call.get("id") or slot["id"]
                        fn = call.get("function") or {}
                        slot["name"] = fn.get("name") or slot["name"]
                        slot["arguments"] += fn.get("arguments") or ""
        return "".join(text), [calls[i] for i in sorted(calls)], usage

    async def run(self, text: str, emit: Emit, knowledge: str = "auto", images: list[dict] | None = None) -> None:
        self.unsaved = True
        try:
            await self._run(text, emit, knowledge, images)
        finally:
            self._answer_open_calls()

    def _answer_open_calls(self) -> None:
        """Answer the tool calls a turn left open (it was stopped, or it failed): an endpoint refuses a conversation
        with an unanswered call. Only the last assistant message can have them, so the answers go at the end."""
        asked = next((i for i in range(len(self.messages) - 1, -1, -1) if self.messages[i].get("tool_calls")), None)
        if asked is None:
            return
        answered = {m["tool_call_id"] for m in self.messages[asked + 1:] if m["role"] == "tool"}
        for call in self.messages[asked]["tool_calls"]:
            if call["id"] not in answered:
                self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": "Stopped."})
                self.failed.append(len(self.messages) - 1)

    async def keep(self) -> None:
        """Save the chat (chatlog.save), on the wiki it began on. Its system message is made anew when it is reopened,
        so it is saved with no text."""
        if not self.said:
            return
        messages = [{"role": "system", "content": ""}, *self.messages[1:]]
        self.unsaved = False  # (before the save: a turn that starts while it runs, Sessions.release, sets it again)
        try:
            await asyncio.to_thread(chatlog.save, self.session.place(), self.chat_id, self.session.agent, self.session.model,
                                    messages, list(self.said), list(self.failed))
        except BaseException:
            self.unsaved = True
            raise

    async def _run(self, text: str, emit: Emit, knowledge: str, images: list[dict] | None) -> None:
        self.knowledge_last = knowledge
        self.stop.clear()
        self.messages[0] = {"role": "system", "content": self._system(knowledge)}  # the choice holds for this message
        self.messages.append(openai_user_message(text, images or []))
        self.said.append(len(self.messages) - 1)
        asked = len(self.messages) - 1  # where the person's message is, while its pictures may have to go (D17)
        first = True
        mode = self.mode
        schemas = await self.tools.schemas(mode, knowledge)
        writable = self.tools.writable(mode)
        rounds = SETUP_ROUNDS if mode == "setup" else MAX_ROUNDS
        started, usage = time.perf_counter(), {}
        shown: dict | None = None  # the message with pictures sent in the round before, while it is not known to be taken
        # a model billed by use is held to the month's limit (spend.py), and each of its calls is logged
        rate = await asyncio.to_thread(spend.agent_rate, self.session.agent, self.session.spec, self.session.model)
        cost, room = 0.0, None
        if not rate.free:
            # a model billed at a price nobody knows could not be held to the limit at all, so it is not used
            why = f"Not sent: {spend.unpriced_text(rate)}" if not rate.known else ""
            room = await asyncio.to_thread(spend.left) if rate.known else 0.0
            if why or room <= 0:
                self.messages.pop()  # the message was not sent
                self.said.pop()
                emit({"type": "error", "message": why or f"Not sent: {spend.reached_text()}."})
                emit({"type": "done", "duration_ms": 0, "usage": {}, "stopped": False})
                return
        for _ in range(rounds):
            if room is not None and cost >= room:  # the limit is checked before every round, not only before the first
                emit({"type": "error", "message": f"Stopped: {spend.reached_text()}."})
                break
            try:
                sent = sum(len(json.dumps(m, default=str)) for m in self.messages) // 4  # for an endpoint that reports no usage
                heard: list[str] = []  # the text of this answer that was shown

                def hear(event: dict, heard: list[str] = heard) -> None:
                    if event["type"] == "text":
                        heard.append(event["delta"])
                    emit(event)

                try:
                    content, calls, usage = await asyncio.to_thread(self._stream_once, schemas, hear)
                except BaseException:
                    if first and images:  # the message's text stays in the conversation; its pictures go (D17)
                        self.messages[asked] = openai_user_message(text, [])
                    if heard:  # an answer cut off in the middle: what was shown of it stays too
                        self.messages.append({"role": "assistant", "content": "".join(heard)})
                    raise
                finally:
                    first = False
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:400]
                if shown is not None and shown in self.messages and exc.code in (400, 404, 415, 422):
                    # a model that takes no pictures: say so in words in the picture's place, and go on
                    self.messages[self.messages.index(shown)] = {"role": "user", "content": "(The picture could not be shown: the model in "
                                                                 "use does not take pictures. Say so, and work from the file's name, the "
                                                                 "code that made it and what the user tells you.)"}
                    shown = None
                    continue
                emit({"type": "error", "message": f"{self.session.agent} answered {exc.code}: {detail}"})
                return
            except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
                emit({"type": "error", "message": f"{self.session.agent}: {exc}"})
                return
            message: dict = {"role": "assistant", "content": content or None}
            if calls:
                message["tool_calls"] = [{"id": c["id"] or f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                                          "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}} for c in calls]
            self.messages.append(message)
            shown = None
            if not rate.free:  # after the answer is in the conversation: a chat closed while the ledger is written keeps it
                tokens_in = int(usage.get("prompt_tokens") or sent)
                tokens_out = int(usage.get("completion_tokens") or (len(content) + sum(len(c["arguments"]) for c in calls)) // 4)
                stated = usage.get("cost") if isinstance(usage.get("cost"), (int, float)) else None
                price = stated if stated is not None else rate.usd(tokens_in, tokens_out)
                cost += price or 0.0
                with contextlib.suppress(Exception):  # a ledger that cannot be written must not end the chat
                    await asyncio.to_thread(spend.record, self.session.wiki_name, "chat", self.session.model, tokens_in, tokens_out, price,
                                            provider=self.session.agent)
            if not calls or self.stop.is_set():
                break
            pictures: list[dict] = []
            for call in message["tool_calls"]:
                name = call["function"]["name"]
                try:
                    arguments = json.loads(call["function"]["arguments"] or "{}")
                except ValueError:
                    arguments = None
                emit({"type": "tool", "id": call["id"], "name": name, "input": arguments if arguments is not None else {}})
                tools = self.tools  # read once: a switch of wiki between two calls must not split one call across two wikis
                if arguments is None:
                    ok, result = False, "the arguments were not valid JSON"
                elif name in writable and (refused := await asyncio.to_thread(tools.refusal, name, arguments, mode)):
                    ok, result = False, refused
                elif name in writable and tools.asks(name, mode) and not await self._permit(name, arguments, emit, tools):
                    ok, result = False, "The user did not allow this change."
                else:
                    tools.seen = None
                    ok, result = await asyncio.to_thread(tools.call, name, arguments, mode, knowledge)
                    if name == "view_linked_image" and ok and tools.seen:
                        pictures.append(tools.seen)
                emit({"type": "tool_result", "id": call["id"], "ok": ok, "summary": result[:300]})
                self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
                if not ok:
                    self.failed.append(len(self.messages) - 1)
            if pictures:  # after every tool's answer, as the message order of the protocol asks
                shown = self._shown(pictures)
                self.messages.append(shown)
        else:
            emit({"type": "text", "delta": f"\n\n(Stopped after {rounds} rounds of tool use.)"})
        emit({"type": "done", "duration_ms": round((time.perf_counter() - started) * 1000), "usage": usage,
              "stopped": self.stop.is_set(), **({"cost_usd": round(cost, 4)} if cost else {})})

    async def interrupt(self) -> None:
        self.stop.set()

    async def close(self) -> None:
        self.stop.set()


class ClaudeRuntime:
    """The user's Claude Code, in the wiki's folder, with the wiki's knowledge-base tools from this service."""

    def __init__(self, session: "Session"):
        self.session = session
        self.client = None
        self.emit: Emit = lambda event: None
        self.streamed = False
        # a chat on a lab server wiki: the server's tools come through the relay (_connect), and the member's documents
        # are RemoteWikiTools' (document_outline and edit_document, by _remote_document_tools)
        remote = getattr(session, "remote", None)
        self.tools = WikiTools(session.wiki) if remote is None else RemoteWikiTools(remote)
        self.knowledge = "auto"
        self.told_mode = session.mode  # what Claude Code last knew about its permission to change things
        self.full = False         # whether Claude Code was started with its full tools: they are fixed when it starts
        self.started = (False, "")  # and whether in auto mode, and with what effort
        self.conversation = ""    # Claude Code's own id of this conversation, to go on with it after a restart
        # the same id as soon as Claude Code names it, for Sessions.holding: `conversation` waits for a turn's result,
        # since a restart must not resume a conversation Claude Code has not written yet
        self.chat_id = ""
        # whether the program runs on an API key (billed by use): the connection says so, and then the program itself as it starts
        self.billed = on_key(getattr(session, "spec", None) or {})
        self.totals = [0, 0, 0.0]  # the session's running totals when last logged: tokens in, tokens out, dollars
        self.wiki_note = ""  # told at the head of the next message: the chat changed wiki since the last one
        self.commands: set[str] = set()  # the skills and commands a message starting "/name" runs (command_names)
        # One reader takes every message Claude Code writes (_read) and gives it to one turn: the tab's own ("tab"),
        # one sent from another device ("other"), or none yet ("")
        self.owner = ""
        self._sent: str | None = None  # the text of a tab message not yet replayed ("": the next replayed list, a message with pictures)
        self._out: asyncio.Queue = asyncio.Queue()  # the tab turn's events, translated by the reader
        self._reader: asyncio.Task | None = None
        self.broken = False  # the reader ended: the next tab message starts Claude Code again
        self._closing = False  # close() has ended Claude Code's output on purpose: the reader's end is not logged
        # set while the reader knows whose turn runs (owner "tab" or "other"): permission and guard checks wait for it (D24)
        self._classified = asyncio.Event()
        # each turn's ResultMessage, written to the ledger in order by one task, so the reader never waits on disk (D23)
        self._ledger_q: asyncio.Queue = asyncio.Queue()
        self._ledger_task: asyncio.Task | None = None
        self.result_ended = False  # the tab's turn was ended by its ResultMessage (its pending wiki taken by the reader, D22)

    def go_on(self, past: chatlog.Past) -> None:
        """Take up a past chat: Claude Code resumes it as it starts, and the next plain message says what the chat may do
        now and which wiki it is on, whatever they were before."""
        self.conversation = self.chat_id = past.id
        self.told_mode = ""
        self.wiki_note = f"(Now on the wiki {(self._remote or self.session.wiki).title}.) "

    @property
    def _remote(self):
        """The lab server wiki this chat is on (remote.RemoteContext), or None (a stand-in session may not name one)."""
        return getattr(self.session, "remote", None)

    def rebind(self) -> None:
        """Follow the session to the wiki it now reads (Session.switch): that wiki's tools, and a note at the head of
        the next message. Claude Code itself goes on as it is: its knowledge-base server (litwik-kb, /mcp/_chat/) answers
        from the wiki the chat is on, and its working folder stays the one it started in."""
        old, self.tools = self.tools, WikiTools(self.session.wiki)
        self.tools.switcher, self.tools.wikis = old.switcher, old.wikis
        self.wiki_note = f"(Now on the wiki {self.session.wiki.title}.) "

    async def _ledger(self, message: Any) -> None:
        """Log what one message of the chat cost. On an API key: billed dollars, which count against the month's limit.
        On the user's plan: the program's estimate at list prices, kept apart and never counted. The program reports
        running totals of its session, so the part since the last message is what is logged."""
        per_model = message.model_usage if isinstance(message.model_usage, dict) else {}

        def since(now: float, seen: float) -> float:
            return now - seen if now >= seen else now  # totals that fell: the program began counting again

        if per_model:
            tokens_in = sum(int(u.get("inputTokens") or 0) + int(u.get("cacheReadInputTokens") or 0) + int(u.get("cacheCreationInputTokens") or 0)
                            for u in per_model.values())
            tokens_out = sum(int(u.get("outputTokens") or 0) for u in per_model.values())
            model = max(per_model, key=lambda m: float(per_model[m].get("costUSD") or 0.0))
            new_in, new_out = int(since(tokens_in, self.totals[0])), int(since(tokens_out, self.totals[1]))
            self.totals[:2] = [tokens_in, tokens_out]
        else:  # no totals by model: the message's own usage
            usage = message.usage or {}
            new_in = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            new_out, model = int(usage.get("output_tokens") or 0), self.session.model
        total = message.total_cost_usd if message.total_cost_usd is not None else (
            sum(float(u.get("costUSD") or 0.0) for u in per_model.values()) if per_model else None)
        usd = None
        if total is not None:
            usd = round(since(float(total), self.totals[2]), 6)
            self.totals[2] = float(total)
        if not (new_in or new_out or usd):
            return
        with contextlib.suppress(Exception):  # a ledger that cannot be written must not end the chat
            if self.billed:
                await asyncio.to_thread(spend.record, self.session.wiki_name, "chat", model or self.session.model, new_in, new_out, usd,
                                        provider=self.session.agent)
            else:
                await asyncio.to_thread(spend.record_unbilled, self.session.wiki_name, "chat", model or self.session.model, new_in, new_out, usd,
                                        basis="estimate", provider=self.session.agent)

    async def _write_ledger(self) -> None:
        """The one task that writes the ledger: each turn's ResultMessage (put on _ledger_q by _translate), in the order
        Claude Code wrote them (D23). None ends it (close)."""
        while True:
            message = await self._ledger_q.get()
            if message is None:
                return
            with contextlib.suppress(Exception):  # a ledger that cannot be written must not end the chat
                await self._ledger(message)

    async def _turn_known(self) -> bool:
        """Wait until the reader knows whose turn runs (D24): a permission or guard check reads `owner` and `knowledge`
        only then. False when CLASSIFY_WAIT_S passed first. A stand-in runtime with no reader has nothing to wait for."""
        classified = getattr(self, "_classified", None)
        if classified is None:
            return True
        try:
            await asyncio.wait_for(classified.wait(), CLASSIFY_WAIT_S)
        except asyncio.TimeoutError:
            return False
        return True

    async def _guard(self, input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        """Before each tool Claude Code runs (`_judge`, in a thread: it looks at files, and the service's other work
        goes on meanwhile). A guard that fails, or takes longer than JUDGE_S, refuses: Claude Code takes a hook that
        fails for no decision, and Read, Grep and Glob would then be allowed outright, anywhere."""
        if not await ClaudeRuntime._turn_known(self):  # (the guard reads `knowledge`: the turn's, once it is known)
            return _denied(UNCLASSIFIED)
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._judge, input_data), JUDGE_S)
        except Exception as exc:  # noqa: BLE001 - whatever went wrong (a check that took too long too), the call is refused
            return _denied(f"Refused: this chat could not check the request ({type(exc).__name__}). Say so to the user.")

    def _closed(self) -> list[Path]:
        """Folders the chat never writes, and never reads even inside a folder it may read: the knowledge base's,
        litwik's own, and Claude Code's. The read check (`_held`) takes Claude Code's folder off this list and reads all
        of it, keys aside (its skills, commands, settings and every session's records); writes and `_readable_roots`
        keep the whole list."""
        wiki = self.session.wiki
        if wiki is None:  # a lab server wiki: it reads its pages mirrored under litwik's folder (_readable_roots), and Claude Code's
            return [_resolved(_claude_dir())]
        return [_resolved(Path(wiki.kb_dir)), _resolved(config.home()), _resolved(_claude_dir())]

    def _judge(self, input_data: dict) -> dict:
        """Hold each tool to what this chat may do (`_held`). A chat with Claude Code's full tools has Read, Grep and
        Glob allowed here, call by call, inside its own folders (they are not allowed outright for it, so that a read
        elsewhere is put to the user as Claude Code would put it)."""
        out = self._held(input_data)
        if out is _LEFT_TO_CLAUDE:  # auto mode: what full mode would ask about goes to Claude Code's own check
            return {}
        if not out and full_tools(self.session.mode) and str(input_data.get("tool_name", "")) in READ_TOOLS:
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}
        return out

    def _held(self, input_data: dict) -> dict:
        """Never the tools of CHAT_NEVER; reading only in its own folders, and never a key; and the knowledge system
        the user chose for this message. With "auto" nothing more is held back. It never grants what the chat's
        permissions would not.

        A chat with Claude Code's full tools (mode "full", the user's choice) is held to less: never the tools of
        FULL_NEVER, never a key, a network share by a file tool, or a write into Claude Code's, litwik's or the
        knowledge base's folder. A read outside its folders, every write, and an agent of its own are put to the user;
        commands, code and the web are left to Claude Code's own permissions, which ask through this chat."""
        deny = _denied
        full = full_tools(self.session.mode)
        auto = mode_of(self.session.mode) == "auto"

        def ask(why: str) -> dict:
            if auto:  # auto mode: Claude Code's own safety check decides what full mode puts to the person
                return _LEFT_TO_CLAUDE
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": why}}

        def with_input(changed: dict) -> dict:  # only for tools this chat allows outright
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": changed}}

        name, args = str(input_data.get("tool_name", "")), dict(input_data.get("tool_input") or {})
        if full:
            if name in FULL_NEVER:
                return deny("This chat schedules nothing, starts nothing on another machine and sends no messages to other "
                            "sessions, even with Claude Code's full tools. Tell the user so if that is what they asked for.")
            if name in FULL_ASKS:
                return ask("An agent or a workflow of the chat's own: the user is asked first.")
            if name in SHELL_TOOLS:  # as far as a command's own words show it: a key is not read by a command either
                words = re.split(r"[\s\"'`;|&<>()=,]+", str(args.get("command") or ""))
                if any(word and (keyfiles.secret(word) or _secret_path(_resolved(Path(os.path.expanduser(word))), self.session.wiki))
                       for word in words if not _network(word)):
                    return deny("Keys, tokens and credential files are never read in this chat, by a command either.")
        elif name in CHAT_NEVER:
            return deny("This chat does not run commands or code, start agents, or schedule anything: it reads, "
                        "searches and, when allowed, edits documents. Tell the user that they can give this chat Claude "
                        "Code's full tools with the switch in the chat pane, if that is what they asked for.")
        if name in WRITE_TOOLS:  # Claude Code writes some files without asking (its memory notes, plans): never here
            if not changes(self.session.mode):
                return deny("This chat is read-only at the moment, so nothing is written. Tell the user that they can let "
                            "this chat make changes with the switch in the chat pane, and that nothing was changed.")
            given = str(args.get("file_path") or args.get("notebook_path") or "")
            targets = self._read_targets("Read", {"file_path": given}, str(input_data.get("cwd") or "")) if given else [NOWHERE]
            own = _resolved(Path(self.session.wiki.root))  # the wiki's folder (documents change with edit_document)
            writable = [own] if own in self._readable_roots(linked=False) else []
            closed = self._closed()
            if full:  # anywhere the user allows, but a key, and the folders Claude Code, litwik and the knowledge base keep
                if (NOWHERE in targets or any(_secret_path(t, self.session.wiki) for t in targets)
                        or any(t == c or c in t.parents for t in targets for c in closed)):
                    return deny("Not written: a key, a file on a network share, and the folders of Claude Code, litwik and the "
                                "knowledge base are never written by this chat.")
                return ask("A change to a file: the user is asked first.")
            if (any(_secret_path(t, self.session.wiki) for t in targets)
                    or any(t == c or c in t.parents for t in targets for c in closed)
                    or not all(any(t == r or r in t.parents for r in writable) for t in targets)
                    or any(_never_written(t, writable) for t in targets)):
                return deny("Not written: this chat changes only files of the wiki's folder (a document changes with "
                            "edit_document), never a key, a linked folder, the wiki's settings, contract, sources or topic files, "
                            "an instruction file, or a file other programs run.")
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                           "permissionDecisionReason": "A change to a file: the user is asked first."}}
        if name in READ_TOOLS:  # in every mode: the chat reads only its own folders, and never a key
            targets = self._read_targets(name, args, str(input_data.get("cwd") or ""))
            if NOWHERE in targets and any(_network(as_claude_reads(str(v))) for v in (args.get("file_path"), args.get("path"),
                                                                                   args.get("pattern"), input_data.get("cwd")) if v):
                return deny("Files on a network share, or named by a device path, are not read in this chat: looking one up "
                            "would sign in to that computer. The knowledge-base tools still work; say so to the user.")
            # a Grep's glob is cut at commas and spaces into several (Claude Code's own reading of it), braces aside
            aimed = str(args.get("glob") or "") if name == "Grep" else str(args.get("pattern") or "") if name == "Glob" else ""
            pieces = [piece.rstrip("/*\\") for piece in re.split(r"[\s,{}]+", aimed) if piece.strip("/*\\")]
            if any(_secret_path(t, self.session.wiki) for t in targets) or any(keyfiles.secret(piece) for piece in pieces):
                return deny("Keys, tokens and credential files are never read in this chat.")
            if name != "Read" and any(t == k or t in k.parents for t in targets for k in _named_keys(self.session.wiki)):
                return deny("That folder holds a key file the settings name, so it is not searched as a whole: search a "
                            "folder inside it, or read the files by name.")
            own = self._own_results(input_data)
            # all of Claude Code's folder is read (its skills, commands, settings, records), its keys aside (above);
            # nothing in it is written (the write path keeps _closed() whole)
            roots = self._readable_roots() + own + [_resolved(_claude_dir())]
            closed = [c for c in self._closed() if c != _resolved(_claude_dir())]
            if any(not any(t == r or r in t.parents for r in roots)
                   or (any(t == c or c in t.parents for c in closed) and not any(t == o or o in t.parents for o in own))
                   for t in targets):
                if full and NOWHERE not in targets:
                    return ask("Outside the wiki's folder, its documents and the folders linked to one: the user is asked first.")
                return deny("Outside what this chat may read: the wiki's folder, its documents and the folders linked to a "
                            "document. Tell the user that a folder they want read can be linked to a document in the writer.")
        mode = self.knowledge
        if mode == "auto":
            return {}
        other = "papers" if mode == "wiki" else "wiki"
        refused = (f"Not in this turn: the user asked for an answer from {ONLY[mode]} only. If it cannot be answered from there, say so "
                   f"and say that {ONLY[other]} can be asked instead.")
        kb = f"mcp__{self._server_name()}__"
        if name.startswith(kb):
            tool = name[len(kb):]
            if tool == "search_literature":
                layer = "wiki" if mode == "wiki" else "paper"
                if args.get("layer") == layer and not (mode == "wiki" and (args.get("papers") or args.get("kinds"))):
                    return {}
                keep = {k: v for k, v in args.items() if mode == "papers" or k not in ("papers", "kinds")}
                return with_input(keep | {"layer": layer} | ({"page_types": None} if mode == "papers" else {}))
            if tool == "get_passage":
                return {} if str(args.get("pid", "")).startswith("wiki:") == (mode == "wiki") else deny(refused)
            return {} if tool in ("corpus_stats", "library_overview") or mode == "papers" else deny(refused)
        if name in READ_TOOLS:  # judged on what Claude Code will open, as the folder check above
            root = _resolved(Path(self.session.wiki.root if self.session.wiki is not None else self._remote.pages))
            targets = self._read_targets(name, args, str(input_data.get("cwd") or ""))
            by_pattern = name == "Glob" and len(targets) > 1
            if by_pattern:  # a pattern with a folder of its own: Glob searches there, and `path` cannot narrow it
                targets = targets[1:]
            tops = ["" if t == root else t.relative_to(root).parts[0].rstrip(" .").casefold() if root in t.parents else None
                    for t in targets]
            if name != "Read" and tops == [""] and not by_pattern:  # a search of the whole folder: kept to the chosen system's files
                return with_input(args | {"path": str(root / ("wiki" if mode == "wiki" else "raw"))})
            for top in tops:  # (None: outside the wiki's folder, the documents: neither system)
                if top == "" or (mode == "wiki" and top is not None and top not in ("wiki", "index.md", "claude.md", "log.md")):
                    return deny(refused)  # ("": the whole folder by a pattern of its own, which no path can narrow)
                if mode == "papers" and top in ("wiki", "index.md"):
                    return deny(refused)
        return {}

    def _read_targets(self, name: str, args: dict, cwd: str = "") -> list[Path]:
        """The files or folders a Read, Grep or Glob call would look at, resolved (links followed, '..' undone). A
        relative path is taken from Claude Code's working folder (`cwd`, as the hook is told it), else the wiki's
        folder. A path that names a drive but no folder on it (C:notes.txt) is relative to a folder each process
        keeps for itself, so it could be read elsewhere than checked here: it stands for no folder, and is refused."""
        root = Path(cwd or self.session.start_root)
        given = as_claude_reads(str(args.get("file_path") if name == "Read" else args.get("path") or ""))
        pattern = str(args.get("pattern") or "") if name == "Glob" else ""  # (Claude Code takes a pattern as written)
        if given and (_odd_edge(given[0]) or _odd_edge(given[-1])):
            return [NOWHERE]  # a space or an invisible character Claude Code's trim might drop: not judged, refused
        if any(_network(text) for text in (given, pattern, as_claude_reads(pattern), cwd, str(root))):
            return [NOWHERE]  # refused before anything is looked up (see _judge)
        for text in (given, pattern):
            drive, rest = os.path.splitdrive(text)
            if drive and not rest.startswith(("/", "\\")):
                return [Path(drive + "/DRIVE-RELATIVE")]  # outside every root, so refused
        targets = [(root / os.path.expanduser(given)).resolve() if given else root.resolve()]
        fixed = re.split(r"[*?\[{]", pattern, maxsplit=1)[0]
        if fixed and (fixed.startswith(("~", "/", "\\")) or re.match(r"^[A-Za-z]:", fixed) or ".." in Path(fixed).parts):
            base = targets[0] if not Path(os.path.expanduser(fixed)).is_absolute() else Path()
            target = (base / os.path.expanduser(fixed)).resolve()
            targets.append(target if fixed.endswith(("/", "\\")) or target.is_dir() else target.parent)
        return targets

    def _own_results(self, input_data: dict) -> list[Path]:
        """Claude Code's folder of this chat's own saved tool results: a result too long to show (a long search, say)
        is saved there, and the chat reads it back. Only this session's: <config dir>/projects/<the folder's name>/
        <session id>/tool-results, by the transcript the hook is told of, and by the name Claude Code gives the folder."""
        session = str(input_data.get("session_id") or "")
        if not re.fullmatch(r"[0-9A-Za-z-]{8,64}", session):
            return []
        found = []
        transcript = str(input_data.get("transcript_path") or "")
        if transcript:
            found.append(Path(transcript).parent / session / "tool-results")
        config_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
        found.append(config_dir / "projects" / _project_slug(self.session.start_root) / session / "tool-results")
        out = []
        for folder in found:
            with contextlib.suppress(OSError, ValueError):
                out.append(folder.resolve())
        return out

    def _readable_roots(self, linked: bool = True) -> list[Path]:
        """What the chat may read: the wiki's folder, the documents folder, and every folder linked to a document. None
        of them may be a folder linked.refused turns down (a drive, the home folder or one above it, a program's own
        folder, a network share), or lie in the knowledge base's folder, litwik's own or Claude Code's: a wiki.toml or
        a document.json that names one (a shared wiki can carry either) opens nothing. A document.json that cannot be
        read opens nothing either. Nothing on a network share or named by a device path is a root: a device path or a
        share of this computer can name the home folder in another spelling, and a lookup would sign in to another
        computer. `linked` False: the wiki's folder and the documents folder only."""
        from . import linked as links

        wiki = self.session.wiki
        if wiki is None:  # a lab server wiki: the mirror of its pages only
            return [_resolved(Path(self._remote.pages))]
        closed = self._closed()

        def fits(path: Path) -> bool:
            if _network(str(path)) or links.refused(path):
                return False
            real = _resolved(path)
            return not any(real == c or c in real.parents for c in closed)

        roots = [_resolved(Path(wiki.root))] if fits(Path(wiki.root)) else []
        docs = Path(wiki.documents_dir)
        if fits(docs) and docs.is_dir():
            roots.append(_resolved(docs))
            for meta in docs.glob("*/document.json") if linked else []:
                try:
                    folders = links.stored(json.loads(meta.read_text(encoding="utf-8")))
                    roots += [_resolved(Path(f["path"])) for f in folders if f["exists"] and fits(Path(f["path"]))]
                except Exception:  # noqa: BLE001 - a document.json that cannot be read opens nothing
                    continue
        return roots

    def _outline_and_edit(self) -> tuple[Any, Any]:
        """document_outline and edit_document as tools of an in-process MCP server, run on self.tools."""
        from claude_agent_sdk import tool

        @tool("document_outline", " ".join((self.tools.document_outline.__doc__ or "").split()),
              {"type": "object", "properties": {"document": {"type": "string"}}, "required": ["document"]})
        async def outline(args: dict) -> dict:
            return _answer(await asyncio.to_thread(self.tools.document_outline, str(args.get("document", ""))))

        @tool("edit_document", " ".join((self.tools.edit_document.__doc__ or "").split()),
              {"type": "object", "properties": {"document": {"type": "string"}, "operations": {"type": "array", "items": {"type": "object"}}},
               "required": ["document", "operations"]})
        async def change(args: dict) -> dict:
            return _answer(await asyncio.to_thread(self.tools.edit_document, str(args.get("document", "")), args.get("operations") or []))

        return outline, change

    def _remote_document_tools(self):
        """A chat on a lab server wiki's document tools for Claude Code: document_outline and edit_document only, on the
        member's documents (RemoteWikiTools)."""
        from claude_agent_sdk import create_sdk_mcp_server

        return create_sdk_mcp_server(DOCS_SERVER, tools=list(self._outline_and_edit()))

    def _document_tools(self):
        """The document tools as an in-process MCP server for Claude Code: the outline is free to call, a change is not."""
        from claude_agent_sdk import create_sdk_mcp_server, tool

        answer = _answer  # (the linked folders' tools below)
        outline, change = self._outline_and_edit()
        text = {"type": "string"}

        @tool("list_linked_files", " ".join((self.tools.list_linked_files.__doc__ or "").split()),
              {"type": "object", "properties": {"document": text, "folder": text, "contains": text}, "required": ["document"]})
        async def linked_list(args: dict) -> dict:
            return answer(await asyncio.to_thread(self.tools.list_linked_files, str(args.get("document", "")), str(args.get("folder", "")),
                                                  str(args.get("contains", ""))))

        @tool("read_linked_file", " ".join((self.tools.read_linked_file.__doc__ or "").split()),
              {"type": "object", "properties": {"document": text, "file": text, "start": {"type": "integer"}}, "required": ["document", "file"]})
        async def linked_read(args: dict) -> dict:
            return answer(await asyncio.to_thread(self.tools.read_linked_file, str(args.get("document", "")), str(args.get("file", "")),
                                                  int(args.get("start") or 0)))

        @tool("search_linked_files", " ".join((self.tools.search_linked_files.__doc__ or "").split()),
              {"type": "object", "properties": {"document": text, "query": text, "folder": text}, "required": ["document", "query"]})
        async def linked_search(args: dict) -> dict:
            return answer(await asyncio.to_thread(self.tools.search_linked_files, str(args.get("document", "")), str(args.get("query", "")),
                                                  str(args.get("folder", ""))))

        @tool("view_linked_image", " ".join((self.tools.view_linked_image.__doc__ or "").split()),
              {"type": "object", "properties": {"document": text, "file": text}, "required": ["document", "file"]})
        async def linked_view(args: dict) -> dict:
            import base64

            self.tools.seen = None
            told = await asyncio.to_thread(self.tools.view_linked_image, str(args.get("document", "")), str(args.get("file", "")))
            seen, out = self.tools.seen, answer(told)
            if seen and "error" not in told and seen["media"] in ("image/png", "image/jpeg", "image/gif", "image/webp"):
                out["content"].append({"type": "image", "data": base64.b64encode(seen["data"]).decode("ascii"), "mimeType": seen["media"]})
            return out

        @tool("switch_wiki", self.tools.switch_description(),
              {"type": "object", "properties": {"wiki": text}, "required": ["wiki"]})
        async def switch(args: dict) -> dict:
            return answer(await asyncio.to_thread(self.tools.switch_wiki, str(args.get("wiki", ""))))

        return create_sdk_mcp_server(DOCS_SERVER, tools=[outline, change, linked_list, linked_read, linked_search, linked_view, switch])

    async def _setup_tools(self):
        """The wiki's setup tools as an in-process MCP server for Claude Code. Reading and trying a search are free
        to call; a change goes through `_ask`, like any tool that is not allowed outright."""
        from claude_agent_sdk import create_sdk_mcp_server, tool

        defined = {d["function"]["name"]: d["function"] for d in await self.tools.schemas("edit", "auto")}
        made = []
        for name in (self.tools.build.reads | self.tools.build.writes | self.tools.build.frees):
            async def run(args: dict, name=name) -> dict:
                build = self.tools.build  # the wiki the chat is on when the tool is called (it may have changed wiki)
                fn = (build.reads | build.writes | build.frees)[name]
                try:
                    result = await asyncio.to_thread(fn, **args)
                except TypeError as exc:  # arguments the tool does not take
                    result = {"error": f"bad arguments for {name}: {exc}"}
                failed = isinstance(result, dict) and "error" in result
                return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)[:TOOL_RESULT_CHARS]}],
                        "is_error": failed}

            made.append(tool(name, defined[name]["description"], defined[name]["parameters"])(run))
        return create_sdk_mcp_server(BUILD_SERVER, tools=made)

    def _server_name(self) -> str:
        """The knowledge-base server's name for Claude Code: one for every chat, whichever wiki it is on; for a chat on
        a lab server wiki, its name here (the server's tools, through the relay)."""
        return self._remote.alias if self._remote is not None else "litwik-kb"

    def _mcp_config(self) -> dict:
        """The knowledge-base server Claude Code is given by --mcp-config: the chats' server of this service, or, for a
        chat on a lab server wiki, the relay of this service to the server's MCP (/mcp/<alias>/). Both with this
        service's token, never the member's."""
        name = self._server_name()
        if self._remote is not None:
            return {"mcpServers": {name: {"type": "http", "url": f"{self.session.service_url}/mcp/{name}/",
                                          "headers": {"X-Litwik": "1", **servicetoken.header()}}}}
        # the chats' server answers from the wiki this chat is on, named by the chat's id (server.make_chat_server)
        return {"mcpServers": {name: {"type": "http", "url": f"{self.session.service_url}/mcp/_chat/",
                                      "headers": {"X-Litwik": "1", "X-Litwik-Chat": self.session.id, **servicetoken.header()}}}}

    async def _questions(self, input_data: dict) -> Any:
        """Claude Code asks the person something (its AskUserQuestion tool): the questions go to the pane with their
        options, and what was chosen or typed there goes back as the tool's answers. Asking changes nothing, so a
        read-only chat may ask too."""
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

        asked = [q for q in input_data.get("questions") or [] if isinstance(q, dict) and str(q.get("question", "")).strip()]
        if not asked:
            return PermissionResultDeny(message="No question was given. Ask in your reply instead.")
        request_id = uuid.uuid4().hex[:12]
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.session.pending[request_id] = future
        self.emit({"type": "question", "request_id": request_id, "questions": [
            {"question": str(q["question"]), "header": str(q.get("header", "")), "multiSelect": bool(q.get("multiSelect")),
             "options": [{"label": str(o.get("label", "")), "description": str(o.get("description", ""))}
                         for o in q.get("options") or [] if isinstance(o, dict) and str(o.get("label", "")).strip()]} for q in asked]})
        try:
            given = await asyncio.wait_for(future, PERMISSION_WAIT_S)
        except asyncio.TimeoutError:
            given = None
        finally:
            self.session.pending.pop(request_id, None)
        answers = {str(k): v for k, v in given.items() if v not in ("", [], None)} if isinstance(given, dict) else {}
        if not answers:
            return PermissionResultDeny(message="The user did not answer in the form. Ask your questions in plain text in your reply, "
                                                "and go on from what they write back.")
        return PermissionResultAllow(updated_input={"questions": input_data.get("questions", []), "answers": answers})

    async def _ask(self, tool_name: str, input_data: dict, context) -> Any:
        """Claude Code wants to use a tool that is not allowed outright: refuse it in a read-only chat, else ask the user.
        In a turn sent from another device (owner "other") nobody is at the tab to answer: a question is turned down
        (REMOTE_NO_QUESTIONS), the same refusals run, and what a tab turn would ask about is allowed without asking (D9)."""
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

        if not await self._turn_known():  # whose turn this is decides whether anyone is at the tab to ask (D24)
            return PermissionResultDeny(message=UNCLASSIFIED)
        mode, short = mode_of(self.session.mode), tool_name.rsplit("__", 1)[-1]
        # a turn sent from another device: nobody is at the tab to answer, so nothing is asked there (D9)
        other = self.owner == "other"
        if tool_name == "AskUserQuestion" and other:
            return PermissionResultDeny(message=REMOTE_NO_QUESTIONS)
        if tool_name == "AskUserQuestion":  # not a change: the person answers it in the pane, whatever the chat may do
            if mode == "setup":  # except in a setup run, which asks nothing: what stays open goes on the start page
                return PermissionResultDeny(message=SETUP_NO_QUESTIONS)
            return await self._questions(input_data)
        if tool_name.startswith(f"mcp__{BUILD_SERVER}__") and short in self.tools.writable(mode):
            refused = await asyncio.to_thread(self.tools.refusal, tool_name, input_data, mode)
            if refused:  # the agent corrects it first; the person is asked about a change that can be saved
                return PermissionResultDeny(message=refused)
            if not self.tools.asks(short, mode):  # a setup run's saves, and the start summary: nothing to ask
                return PermissionResultAllow()
        if mode == "setup":
            return PermissionResultDeny(message=SETUP_RUN_ONLY)
        if not changes(mode):
            return PermissionResultDeny(message="This chat is read-only at the moment, so that tool is not available. Tell the "
                                                "user that they can let this chat make changes with the switch in the chat "
                                                "pane, and that nothing was changed.")
        if other:  # what a tab turn would put to the person is allowed: the chat's mode already lets it change things
            return PermissionResultAllow()
        request_id = uuid.uuid4().hex[:12]
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.session.pending[request_id] = future
        title, description = getattr(context, "title", None) or "", getattr(context, "description", None) or ""
        if tool_name.endswith("edit_document") or tool_name.startswith(f"mcp__{BUILD_SERVER}__"):
            # say in words what would change, not only the JSON
            title, description = await asyncio.to_thread(self.tools.describe_change, tool_name, input_data)
        self.emit({"type": "permission", "request_id": request_id, "tool": tool_name, "input": input_data,
                   "title": title, "description": description})
        try:
            allowed = await asyncio.wait_for(future, PERMISSION_WAIT_S)
        except asyncio.TimeoutError:
            allowed = False
        finally:
            self.session.pending.pop(request_id, None)
        return PermissionResultAllow() if allowed else PermissionResultDeny(message="The user did not allow this.")

    async def _connect(self) -> None:
        from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, HookMatcher

        wiki, name, remote = self.session.wiki, self._server_name(), self._remote
        # Claude Code loads the user's own settings (its folder's settings, CLAUDE.md, skills, commands, hooks) and, for
        # a wiki of this computer, the wiki folder's, shared and local, as Claude Code itself would there: its .claude
        # settings and settings.local.json, its CLAUDE.md and CLAUDE.local.md (setting_sources). A chat on a lab server
        # wiki loads the user's only: the mirror holds the server's pages. The guard's PreToolUse deny outranks every
        # allow rule those settings carry, so they decide only what the guard leaves to Claude Code.
        # After a wiki switch the chat keeps the project settings of the folder it started in (cwd stays).
        append = CLAUDE_APPEND
        if remote is not None:
            append += "\n\n" + REMOTE_NOTE.format(title=remote.title, name=name)
        # The instructions reach Claude Code in a file it reads as it starts (deleted once it has): on the command line,
        # long instructions would pass Windows' limit on the length of a command (about 32,000 characters).
        folder = Path(tempfile.mkdtemp(prefix="litwik-chat-"))
        instructions = folder / "instructions.md"
        instructions.write_bytes(append.encode("utf-8"))  # as it is: no byte-order mark, no line ends made \r\n
        served = folder / "service_token.json"  # the wiki's own tools: written below, just before Claude Code starts
        mode = mode_of(self.session.mode)
        full = full_tools(mode)
        effort = effort_of(getattr(self.session, "effort", ""))
        # Its own tools by a list, all others taken away. With its full tools (the user's choice) no list is given, so
        # Claude Code offers all of its own, and only FULL_NEVER is taken away.
        offered = {} if full else {"tools": CHAT_TOOLS}
        options = ClaudeAgentOptions(
            **offered, **({"resume": self.conversation} if self.conversation else {}),
            cwd=str(self.session.start_root), cli_path=claude_program(self.session.spec), model=self.session.model or None,
            **({"effort": effort} if effort else {}),
            system_prompt={"type": "preset", "preset": "claude_code"},
            # the wiki's own tools come from this service, so the chat shares the loaded models (`served`, below)
            # replay-user-messages: Claude Code writes back each message it takes, the tab's and another device's,
            # so the reader can tell whose turn follows
            extra_args={"append-system-prompt-file": str(instructions), "mcp-config": str(served), "replay-user-messages": None},
            # (a chat on a lab server wiki: the member's documents' outline and edit_document only; the server's tools
            # come by --mcp-config)
            mcp_servers={DOCS_SERVER: self._document_tools(), BUILD_SERVER: await self._setup_tools()} if remote is None
            else {DOCS_SERVER: self._remote_document_tools()},
            # (MCP servers still come only from litwik's own config: strict_mcp_config)
            strict_mcp_config=True, setting_sources=["user", "project", "local"] if remote is None else ["user"], include_partial_messages=True,
            # a picture the chat looks at (view_linked_image) comes back in one message, often past the SDK's 1 MB
            max_buffer_size=MESSAGE_BYTES,
            max_turns=CLAUDE_SETUP_TURNS if mode == "setup" else CLAUDE_FULL_TURNS if full else CLAUDE_TURNS,
            # the environment as it was before litwik set PYTHONSAFEPATH for its own tools: a script the chat runs
            # keeps its own folder on its import path (empty is unset, for Python)
            # and never Claude Code's bare mode (CLAUDE_CODE_SIMPLE), which turns every hook off, this chat's guard too
            # and no auto memory: Claude Code would load and write notes of its own in its folder for this one
            # and, for a connection that runs on the user's API key, the key
            env={"CLAUDE_CODE_SIMPLE": "", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                 **({"PYTHONSAFEPATH": ""} if "PYTHONSAFEPATH" in LITWIK_SET_HERE else {}), **claude_env(self.session.spec)},
            # documents written in the app live outside the wiki folder: let Claude Code read (and, when the chat
            # may edit, change) them too
            add_dirs=[str(wiki.documents_dir)] if wiki is not None and _resolved(Path(wiki.documents_dir)) in self._readable_roots(linked=False) else [],
            # reading is allowed outright: the wiki, the documents, and the files of the folders the user linked to one
            # ToolSearch only loads the definitions of tools Claude Code holds back until they are needed (ours among them)
            # (with its full tools the guard allows each read inside those folders, and a read elsewhere is asked about)
            # (a chat on a lab server wiki: the read tools, the server's tools and the documents' outline; edit_document
            # is put to the user, as in a chat on a wiki of this computer)
            allowed_tools=[*([] if full else READ_TOOLS), "ToolSearch", "Skill", f"mcp__{name}", *(f"mcp__{DOCS_SERVER}__{t}" for t in (
                "document_outline", "list_linked_files", "read_linked_file", "search_linked_files", "view_linked_image", "switch_wiki")),
                *(f"mcp__{BUILD_SERVER}__{t}" for t in self.tools.build.reads)] if remote is None else remote_allowed_tools(name),
            # its own tools by a list, all others taken away; CHAT_NEVER once more; and keys by name, which Claude
            # Code leaves out of every Grep and Glob
            disallowed_tools=[*(FULL_NEVER if full else CHAT_NEVER), *_deny_rules(wiki)],
            # auto: Claude Code's own safety check decides what it would otherwise ask; this chat's guard still refuses
            # what it never allows, and leaves to the check what it would put to the person in full mode
            permission_mode="auto" if mode == "auto" else "default",
            can_use_tool=self._ask,
            # the user's choice of knowledge system for a message is enforced here, tool call by tool call
            hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[self._guard])]})
        client = ClaudeSDKClient(options)
        try:
            # The service lets in only requests that show its token (servicetoken.py). Given in mcp_servers, the header
            # would go on Claude Code's command line, which on Linux every account can read in the process list; so it
            # goes in a file of this private folder (0o700), deleted once Claude Code has started, and named so that the
            # chat's guard and deny rules never let it be read (keyfiles.secret). Claude Code takes --mcp-config more
            # than once and loads them all.
            keyfiles.write_private(served, json.dumps(self._mcp_config()))
            # the note is made before Claude Code starts: a note that cannot be made then leaves no client running
            note = settings_note(_claude_dir(), Path(self.session.start_root) if remote is None else None)
            # every start lists its own commands: a mode or effort change starts Claude Code again
            self.commands, info = set(), None
            await client.connect()
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        # what Claude Code lists as it starts: its skills and commands, and the permission mode it started in
        with contextlib.suppress(Exception):
            info = await client.get_server_info()
        self.commands = command_names(info)
        self.emit({"type": "note", "text": note})
        self.client = client  # only once it has started: a start that failed is tried again with the next message
        self._reader = asyncio.create_task(self._read())
        self.full = full
        self.started = (mode == "auto", effort)
        if mode == "auto":  # an account or a model without auto mode: Claude Code starts in its default mode instead
            with contextlib.suppress(Exception):
                now = (info if isinstance(info, dict) else {}).get("current_permission_mode")
                if now and now != "auto":
                    self.emit({"type": "error", "message": f"Claude Code did not start in auto mode (it is in '{now}' mode): "
                                                           "it asks before each action, as with full tools."})
        self.totals = [0, 0, 0.0]  # a program that has just started counts its session from nothing
        # Remote Control was on when Claude Code closed (a restart for a mode, effort or tools change, or after its output
        # stopped): it is turned on again under the same name. A failure may still have turned it on, so Claude Code is
        # closed (D27): the turn that started it ends with the error, and the next message starts it with the name cleared.
        if getattr(self.session, "remote_name", ""):
            try:
                url = await self._remote_on(self.session.remote_name)
            except Exception as exc:  # noqa: BLE001 - an exception, a timeout or a bad reply: the same end
                self._set_remote("", "")
                await self.close()
                raise RuntimeError(f"Remote Control could not be turned on again: {self._why(exc)}; "
                                   "Claude Code was closed and starts again with the next message.") from exc
            self._set_remote(self.session.remote_name, url)

    def _set_remote(self, name: str, url: str) -> None:
        """Remote Control's name and link (both "" when off), kept on the session; the watchers are told the link."""
        session = self.session
        session.remote_name, session.remote_url = name, url
        session.broadcast({"type": "remote", "url": url})

    @staticmethod
    def _why(exc: BaseException) -> str:
        return (f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__)[:300]

    async def _remote_on(self, name: str) -> str:
        """Ask Claude Code to turn Remote Control on under `name`; its session link (https://), or ValueError."""
        reply = await asyncio.wait_for(
            self.client._query._send_control_request({"subtype": "remote_control", "enabled": True, "name": name}, timeout=60), REMOTE_S)
        url = reply.get("session_url") if isinstance(reply, dict) else None
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ValueError("Claude Code gave no session link")
        return url

    async def remote_control(self, on: bool, name: str) -> dict:
        """Turn Remote Control on under `name`, or off. A failure of either closes Claude Code, so it is never left on
        unseen (D15); the next message starts it again."""
        if getattr(self, "broken", False):  # Claude Code's output stopped (_read): closed now, started again below
            await self.close()
        try:
            if self.client is None:
                await self._connect()
            if on:
                url = await self._remote_on(name)
            else:
                await asyncio.wait_for(
                    self.client._query._send_control_request({"subtype": "remote_control", "enabled": False}, timeout=60), REMOTE_S)
                name, url = "", ""
        except Exception as exc:  # noqa: BLE001 - an exception, a timeout or a bad reply: the same end
            self._set_remote("", "")
            await self.close()
            raise RuntimeError(f"Remote Control could not be turned {'on' if on else 'off'}: {self._why(exc)}; "
                               "Claude Code was closed and starts again with the next message.") from exc
        self._set_remote(name, url)
        return {"url": self.session.remote_url}

    async def _translate(self, message: Any, emit: Emit) -> None:
        """One message of Claude Code made into the chat's events, for the turn it belongs to (`emit`)."""
        from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage

        if isinstance(message, StreamEvent):
            event = message.event
            if message.parent_tool_use_id is None and event.get("type") == "content_block_delta" \
                    and event.get("delta", {}).get("type") == "text_delta":
                self.streamed = True
                emit({"type": "text", "delta": event["delta"].get("text", "")})
        elif isinstance(message, AssistantMessage):
            if message.parent_tool_use_id is not None:
                return  # a subagent's own chatter
            for block in message.content:
                if isinstance(block, ToolUseBlock):
                    emit({"type": "tool", "id": block.id, "name": block.name, "input": block.input})
                elif isinstance(block, TextBlock) and not self.streamed:
                    emit({"type": "text", "delta": block.text})
            self.streamed = False
        elif isinstance(message, UserMessage) and isinstance(message.content, list):
            for block in message.content:
                if isinstance(block, ToolResultBlock):
                    content = block.content if isinstance(block.content, str) else json.dumps(block.content, default=str)
                    emit({"type": "tool_result", "id": block.tool_use_id, "ok": not block.is_error, "summary": (content or "")[:300]})
        elif isinstance(message, ResultMessage):
            self.conversation = message.session_id or self.conversation
            self.chat_id = message.session_id or self.chat_id
            self._ledger_q.put_nowait(message)  # written by _write_ledger, in order; the reader does not wait (D23)
            if message.subtype == "error_max_turns":  # the session goes on: the next message starts afresh
                emit({"type": "error", "message": "Stopped after the most rounds of tool use one message may take. Ask "
                                                  "the chat to go on, or narrow the question."})
            elif message.is_error:
                emit({"type": "error", "message": message.result or "; ".join(message.errors or []) or message.subtype})
            emit({"type": "done", "duration_ms": message.duration_ms, "usage": message.usage or {},
                  "cost_usd": message.total_cost_usd, "turns": message.num_turns, "stopped": False})

    def _start_other(self, text: str) -> None:
        """A turn sent from another device begins: its events go to the chat's watchers."""
        self.owner = "other"
        self.streamed = False
        self.knowledge = "auto"  # the guard reads it: the other device chose no knowledge system (D11)
        self._classified.set()  # (set after knowledge: a waiting check reads both)
        session = self.session
        session.broadcast({"type": "start", "session": session.id, "agent": session.agent, "model": session.model,
                           "mode": session.mode, "knowledge": "auto", "remote": True})
        if text:
            session.broadcast({"type": "user", "text": text})

    def _end_other(self) -> None:
        """A turn sent from another device has ended. A wiki the person chose meanwhile is taken first, while the turn
        is still the other device's, so its event goes to the watchers."""
        self.session.take_pending_wiki(self.session.broadcast)
        self._unclassify()

    def _unclassify(self) -> None:
        """No turn runs: the next message Claude Code writes tells whose turn follows (D24)."""
        self.owner = ""
        self._classified.clear()

    async def _read(self) -> None:
        """Every message Claude Code writes, all the time, given to exactly one turn: the tab's own (its events by
        `_out`), or one sent from another device (its events to the watchers). This is the one place messages are made
        into events (_translate), in the order Claude Code wrote them, so the ledger and `streamed` see turns in order (D19)."""
        from claude_agent_sdk import ConversationResetMessage, RateLimitEvent, ResultMessage, SystemMessage, TextBlock, UserMessage

        def said_text(message) -> str | None:
            """The text of a message a person sent (plain text, or text blocks only); None for any other message."""
            if not isinstance(message, UserMessage):
                return None
            # [AGENT EDIT START | agent: claude | user: wingertj | reason: final review: a subagent's prompt is not a person's message | date: 2026-12-17]
            if getattr(message, "parent_tool_use_id", None) is not None:
                return None  # a subagent's own prompt: _translate passes over it like the subagent's other chatter
            # [AGENT EDIT END]
            if isinstance(message.content, str):
                return message.content
            if all(isinstance(block, TextBlock) for block in message.content):
                return "".join(block.text for block in message.content)
            return None

        def tab_replay(message) -> bool:
            """Whether `message` is the tab's own message, replayed: its text as sent, or a list while _sent is ""."""
            return isinstance(message, UserMessage) and (
                (isinstance(message.content, str) and self._sent is not None and message.content == self._sent)
                or (isinstance(message.content, list) and self._sent == ""))

        if self._ledger_task is None or self._ledger_task.done():  # the ledger's writer, beside the reader (D23)
            self._ledger_task = asyncio.create_task(self._write_ledger())
        client = self.client
        try:
            async for message in client.receive_messages():
                if isinstance(message, SystemMessage):  # never starts or ends a turn
                    started = (message.data or {}) if message.subtype == "init" else {}
                    self.chat_id = started.get("session_id") or self.chat_id
                    source = started.get("apiKeySource")
                    if source is not None:  # the program itself says whether it runs on a key ("none": the plan's sign-in)
                        self.billed = source not in ("", "none")
                    continue
                if self.owner == "" and isinstance(message, (RateLimitEvent, ConversationResetMessage)):
                    continue  # no turn runs: these start none (D21)
                if self.owner == "":
                    if tab_replay(message):
                        self.owner = "tab"  # the tab's own message, replayed: the tab already shows it
                        self._sent = None  # taken: a later message with the same text is not this turn's
                        self.streamed = False
                        self._classified.set()
                        continue
                    text = said_text(message)
                    if text is not None:
                        self._start_other(text)
                        continue
                    self._start_other("")  # a turn whose text did not come back (A3)
                if self.owner == "tab":
                    text = said_text(message)
                    if text is not None:  # a phone message Claude Code took into this turn (N3)
                        self._out.put_nowait({"type": "user", "text": text, "remote": True})
                        continue
                    if isinstance(message, ResultMessage):
                        # the tab's wiki switch is taken at its turn's end, before any other turn starts; its event
                        # goes ahead of the turn's done (D22)
                        self.result_ended = True
                        self.session.take_pending_wiki(self._out.put_nowait)
                    try:
                        await self._translate(message, self._out.put_nowait)
                    except Exception as exc:  # noqa: BLE001 - the tab's turn is told; the reader goes on
                        self._out.put_nowait({"type": "error", "message": f"{type(exc).__name__}: {exc}"[:600]})
                        if isinstance(message, ResultMessage):  # its done was not made: the tab's turn still ends
                            self._out.put_nowait({"type": "done", "duration_ms": 0, "usage": {}, "stopped": False})
                    if isinstance(message, ResultMessage):
                        self._unclassify()
                    continue
                if tab_replay(message):  # the tab sent while a message from another device was on its way (D25)
                    self._sent = None
                    text = said_text(message)
                    if text:
                        self.session.broadcast({"type": "user", "text": text})
                    self._out.put_nowait({"type": "error", "message": TAKEN_IN})
                    self._out.put_nowait({"type": "done", "duration_ms": 0, "usage": {}, "stopped": False})
                    continue
                text = said_text(message)
                if text is not None:  # another message sent there, taken into this turn: _translate shows no user text
                    if text:
                        self.session.broadcast({"type": "user", "text": text})
                    continue
                try:  # "other"
                    await self._translate(message, self.session.broadcast)
                except Exception as exc:  # noqa: BLE001 - the watchers are told; the reader goes on
                    self.session.broadcast({"type": "error", "message": f"{type(exc).__name__}: {exc}"[:600]})
                    if isinstance(message, ResultMessage):  # its done was not made: the watchers still see the end
                        self.session.broadcast({"type": "done", "duration_ms": 0, "usage": {}, "stopped": False})
                if isinstance(message, ResultMessage):
                    self._end_other()
        except Exception as exc:  # noqa: BLE001 - whatever ended it, the same end below
            if not getattr(self, "_closing", False):
                print(f"litwik: Claude Code's output stopped: {type(exc).__name__}: {exc}"[:300], file=sys.stderr, flush=True)
        else:
            if not getattr(self, "_closing", False):  # (close() ended the stream on purpose)
                print("litwik: Claude Code's output stopped: the stream ended", file=sys.stderr, flush=True)
        # (asyncio.CancelledError is not caught: close() ended the reader on purpose)
        if self.owner == "other":
            self.session.broadcast({"type": "error", "message": GONE})
            self.session.broadcast({"type": "done", "duration_ms": 0, "usage": {}, "stopped": True})
            self._end_other()
        self._out.put_nowait(READER_GONE)
        self.broken = True

    async def run(self, text: str, emit: Emit, knowledge: str = "auto", images: list[dict] | None = None) -> None:
        if getattr(self, "broken", False):  # Claude Code's output stopped (_read): closed now, started again below
            await self.close()
        self.result_ended = False  # (set by the reader when this turn's ResultMessage ends it)
        self.emit = emit  # (_connect's notes go to this turn)
        # a chat billed by use is held to the month's limit, as the other agents' chats are
        if self.billed and await asyncio.to_thread(spend.left) <= 0:
            emit({"type": "error", "message": f"Not sent: {spend.reached_text()}."})
            emit({"type": "done", "duration_ms": 0, "usage": {}, "stopped": False})
            return
        # Claude Code's tools are fixed when it starts: a switch to or from its full tools starts it again, and it goes
        # on with the same conversation
        # (and so does a switch to or from auto mode, or another effort)
        if self.client is not None and (full_tools(self.session.mode) != self.full or self.started != (
                mode_of(self.session.mode) == "auto", effort_of(getattr(self.session, "effort", "")))):
            if self.owner == "other":  # a restart would end a turn from another device that began after the busy check (D20)
                emit({"type": "error", "message": BUSY})
                emit({"type": "done", "duration_ms": 0, "usage": {}, "stopped": False})
                return
            await self.close()
        if self.client is None:
            await self._connect()
        while not self._out.empty():  # what an earlier turn left (a reader that stopped before this start)
            self._out.get_nowait()
        # from here to query, no await: the reader cannot end, or a turn from another device start, unseen
        if self.broken:  # the reader ended during the spend check or the start: nothing is sent (D18)
            raise RuntimeError(GONE)
        if self.owner == "other":  # a turn from another device began after Session.turn's busy check (D20)
            emit({"type": "error", "message": BUSY})
            emit({"type": "done", "duration_ms": 0, "usage": {}, "stopped": False})
            return
        # the tab's turn is admitted: only now its knowledge choice (the guard of a running turn from another device reads it)
        self.knowledge = knowledge
        try:
            # "/name" of a skill or command Claude Code listed (not one of its built-in commands) runs it: it goes as typed,
            # with no note, and the notes wait for the next plain message (D12). A message with pictures is never a command.
            # The reader knows this turn by the text Claude Code replays (_sent).
            command = not images and is_command(text, self.commands)
            if command:
                self._sent = unmentioned(text, command=True)
                await self.client.query(self._sent)
            else:
                note = CLAUDE_TURN_NOTE.get(knowledge, "")
                if self.session.mode != self.told_mode:  # the user flipped the switch since the last message
                    remote_edit = self._remote is not None and self.session.mode == "edit"
                    note += CLAUDE_REMOTE_EDIT_NOTE if remote_edit else CLAUDE_MODE_NOTE[self.session.mode]
                    self.told_mode = self.session.mode
                if self.wiki_note:  # the chat changed wiki since the last message
                    note, self.wiki_note = self.wiki_note + note, ""
                if images:  # the pictures go as one message of the SDK's stream, with the text
                    message = claude_user_message(unmentioned(note + text), images)

                    async def one():
                        yield message

                    self._sent = ""  # the next replayed message whose content is a list
                    await self.client.query(one())
                else:
                    self._sent = unmentioned(note + text)
                    await self.client.query(self._sent)
            while True:  # the events the reader made of this turn's messages, until its done
                event = await self._out.get()
                if event is READER_GONE:
                    raise RuntimeError(GONE)
                emit(event)
                if event.get("type") == "done":
                    break
        finally:
            self._sent = None

    async def interrupt(self) -> None:
        if self.client is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.client.interrupt(), INTERRUPT_S)

    async def close(self) -> None:
        reader, self._reader = self._reader, None
        if reader is not None and not reader.done() and self.client is not None:
            # Claude Code's input is ended first (it writes what it has and exits), and the reader reads to the end what
            # it had written: each message still goes to its turn, a phone turn's ResultMessage, cost record and
            # conversation id included (D26). Query.close() is not called while the reader runs: it cancels the SDK's
            # own reading and drops that output. On the timeout, or when end_input fails, the reader is cancelled below.
            self._closing = True
            try:
                # one deadline for both: end_input waits for the SDK's write lock, which a write blocked on a full pipe
                # can hold for ever, so it counts toward DRAIN_S and the close still reaches disconnect
                deadline = asyncio.get_running_loop().time() + DRAIN_S
                ended = False
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self.client._query.transport.end_input(), DRAIN_S)
                    ended = True
                if ended:
                    await asyncio.wait({reader}, timeout=max(0.0, deadline - asyncio.get_running_loop().time()))
            finally:
                self._closing = False
                if not reader.done():  # (also when this close is cancelled: a later close finds no reader to end)
                    reader.cancel()
                # the reader has ended before anything goes on, so no later close disconnects while it still unwinds
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await reader
        if reader is not None:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await reader
        if self.owner == "other":  # a turn from another device was running: it ends with an error, as when the reader ends
            self.session.broadcast({"type": "error", "message": GONE})
            self.session.broadcast({"type": "done", "duration_ms": 0, "usage": {}, "stopped": True})
            self._end_other()
        if self.client is not None:
            with contextlib.suppress(Exception):
                await self.client.disconnect()
            self.client = None
        # the costs read so far are written before Claude Code starts again (_connect counts its session from nothing)
        writer, self._ledger_task = self._ledger_task, None
        if writer is not None:
            self._ledger_q.put_nowait(None)
            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError, Exception):
                await asyncio.wait_for(writer, 10)
        self._unclassify()
        self.broken = False
        # Remote Control ends with Claude Code; its name stays, so the next start turns it on again (_connect)
        if getattr(self.session, "remote_url", ""):
            self._set_remote(self.session.remote_name, "")


# ---------------------------------------------------------------------------------------------- sessions
class Session:
    """One chat. A task of its own owns the agent, because the Claude client must be used from the task that opened it."""

    def __init__(self, wiki_name: str, wiki: config.Wiki | None, agent: str, spec: dict, model: str, mode: str, service_url: str,
                 served: dict[str, config.Wiki] | None = None, remote: Any = None, past: chatlog.Past | None = None):
        self.id = uuid.uuid4().hex[:16]
        self.wiki_name, self.wiki, self.agent, self.spec = wiki_name, wiki, agent, spec
        # a chat on a lab server wiki (remote.RemoteContext): no wiki of this computer, and it stays on it; it reads, or
        # edits the member's own documents (the server's wiki stays read-only)
        self.remote = remote
        # the wikis this service serves (the service's own dict, so a wiki adopted or reloaded later is seen): the chat
        # may change to any of them (switch). Its documents folder stays the one it was opened with (D27).
        self.served: dict[str, config.Wiki] = served if served is not None else ({wiki_name: wiki} if wiki is not None else {})
        self.start_root = wiki.root if wiki is not None else Path(remote.pages)
        self.documents_dir = wiki.documents_dir if wiki is not None else None
        self.pending_wiki: str | None = None  # a wiki the person chose while a turn ran: taken when the turn ends
        # (a chat on a lab server wiki edits documents when it was asked to change things, else reads)
        self._mode = ("edit" if changes(mode) else "read") if remote is not None else mode
        self.model, self.service_url = model, service_url
        self.effort = ""  # Claude Code's effort level (EFFORTS), "" for the model's default: it may change between messages
        self.pending: dict[str, asyncio.Future] = {}
        self._turning = False  # a tab turn runs (turn)
        # a message is being answered or the chat saved after it (_serve_items). Unlike `busy`, it stays True when the
        # page reading the answer went away.
        self.working = False
        self._watchers: set[asyncio.Queue] = set()  # the queues of watch(): each gets every broadcast event
        # every broadcast event but Remote's link (`state` carries it), numbered (`n`), until the tab has shown it: a tab
        # that opens its live view again says the last it showed (watch), so none is lost however the view ended
        self._said: list[dict] = []
        self._count = 0  # the number of the last of them
        # Remote Control (a Claude Code chat): the name it was turned on under, kept while Claude Code restarts, and its
        # session link while it is on ("" when off). Set by ClaudeRuntime (remote_control, _connect, close).
        self.remote_name = ""
        self.remote_url = ""
        self._asking: asyncio.Future | None = None  # the Remote Control request _serve is answering
        self.created = time.time()
        self._loop = asyncio.get_running_loop()
        self._inbox: asyncio.Queue = asyncio.Queue()
        self._events: asyncio.Queue = asyncio.Queue()
        self.closed = asyncio.Event()  # set once Sessions.close has closed it
        self._runtime = ClaudeRuntime(self) if spec["kind"] == "claude-code" else OpenAIRuntime(self)
        if past is not None:  # a past chat, gone on with
            self._runtime.go_on(past)
        if self._runtime.tools is not None:
            self._runtime.tools.switcher, self._runtime.tools.wikis = self.switch, self.served  # the agent's switch_wiki
        # (a remote's mirror folder comes held by remote.mirror: the chat lets it go when it closes)
        self._task = asyncio.create_task(self._serve())

    @property
    def mode(self) -> str:
        return self._mode

    @mode.setter
    def mode(self, value: str) -> None:
        if self.remote is not None and value not in ("read", "edit"):
            raise ValueError("a chat on a lab server wiki may read, or edit documents only")
        self._mode = value

    @property
    def busy(self) -> bool:
        """A turn runs: the tab's own, or one sent from another device."""
        return self._turning or getattr(self._runtime, "owner", "") == "other"

    def place(self) -> chatlog.Place:
        """The wiki the chat began on, whatever wiki it reads now (switch): its past chats are listed there."""
        if self.remote is None:
            return chatlog.Place(root=self.start_root)
        return chatlog.Place(None, self.remote.alias, self.remote.url, self.remote.wiki, self.remote.release)

    def info(self) -> dict:
        return {"id": self.id, "wiki": self.wiki_name, "agent": self.agent, "model": self.model, "mode": self.mode,
                "effort": self.effort, "busy": self.busy, "remote_url": self.remote_url}

    def switch(self, wiki_name: object, by: str = "person") -> dict:
        """Change the wiki this chat reads and cites from; the conversation and the documents folder stay. A change the
        person asks for while a turn runs waits for the turn to end ("pending": True)."""
        if self.remote is not None or (isinstance(wiki_name, str) and wiki_name not in self.served and wiki_name in config.remotes()):
            raise ValueError("a chat on a lab server wiki stays on it")
        if not isinstance(wiki_name, str) or wiki_name not in self.served:
            raise KeyError(f"no wiki '{wiki_name}' (known: {', '.join(sorted(self.served))})")
        title = self.served[wiki_name].title
        if wiki_name == self.wiki_name:
            self.pending_wiki = None  # the person chose the wiki the chat is on: a change chosen before it is dropped
            return {"wiki": wiki_name, "title": title, "pending": False}
        if by == "person" and self.busy:
            self.pending_wiki = wiki_name
            return {"wiki": wiki_name, "title": title, "pending": True}
        return self._apply_wiki(wiki_name)

    def _apply_wiki(self, wiki_name: str, put: Emit | None = None) -> dict:
        self.wiki = dataclasses.replace(self.served[wiki_name], documents_dir=self.documents_dir)  # D27
        self.wiki_name = wiki_name
        self._runtime.rebind()
        (put or self._put)({"type": "wiki", "wiki": wiki_name, "title": self.wiki.title})
        return {"wiki": wiki_name, "title": self.wiki.title, "pending": False}

    def _put(self, event: dict | None) -> None:
        """Queue an event for the turn that runs now. Safe from a worker thread (the openai-compatible loop streams in
        one). In a turn sent from another device the event goes to the watchers (a switch_wiki call there); else to the
        tab's turn (_put_tab)."""
        if getattr(self._runtime, "owner", "") == "other":
            self._loop.call_soon_threadsafe(self.broadcast, event)
        else:
            self._put_tab(event)

    def _put_tab(self, event: dict | None) -> None:
        """Queue an event for the tab's own turn, whatever turn the reader is in: the tab's run, its failure and its
        end (None) go only this way, so a turn from another device that starts as the tab's turn ends takes none of
        them. Safe from a worker thread, and every event goes the same way so that they keep their order."""
        self._loop.call_soon_threadsafe(self._events.put_nowait, event)

    def broadcast(self, event: dict) -> None:
        """Give an event to every watcher of this chat (watch), and keep it for a tab that is not watching now (a
        hidden tab holds no live view): Claude Code also answers by itself, when a background job ends."""
        if event["type"] != "remote":
            self._count += 1
            event = {**event, "n": self._count}
            self._said.append(event)
        for queue in list(self._watchers):
            queue.put_nowait(event)

    async def watch(self, after: int | None = None) -> AsyncIterator[dict]:
        """The chat's events outside the tab's own turns, for as long as the chat is open: first its state, then, with
        `after`, the kept events numbered above it (those up to it were shown, and are dropped), then each event of a
        turn sent from another device. It ends when the chat closes."""
        queue: asyncio.Queue = asyncio.Queue()
        if after is not None:
            self._said = [event for event in self._said if event["n"] > after]
            for event in self._said:
                queue.put_nowait(event)
        self._watchers.add(queue)
        try:
            yield {"type": "state", "busy": self.busy, "remote_url": self.remote_url}
            while True:
                event = await queue.get()
                if event is None:
                    return
                yield event
        finally:
            self._watchers.discard(queue)

    def take_pending_wiki(self, put: Emit | None = None) -> None:
        """Take a wiki the person chose during a turn, now that it ends; its events go to `put`, the ending turn's
        destination (by default _put)."""
        put = put or self._put
        name, self.pending_wiki = self.pending_wiki, None
        if name is not None and name != self.wiki_name:
            try:
                self._apply_wiki(name, put)
            except Exception as exc:  # noqa: BLE001 - a wiki that went away: say so; the chat stays where it is
                put({"type": "error", "message": f"could not change to wiki '{name}': {type(exc).__name__}: {exc}"[:600]})

    async def _serve(self) -> None:
        try:
            await self._serve_items()
        except asyncio.CancelledError:
            # close() gave up waiting (a request still waits for Claude Code): the caller is answered and Claude Code is
            # closed here, by the task that opened it, so Remote Control is never left on with no chat to turn it off (D15)
            if self._asking is not None and not self._asking.done():
                self._asking.set_exception(RuntimeError("the chat closed"))
            await self._runtime.close()
            raise

    async def _serve_items(self) -> None:
        while True:
            item = await self._inbox.get()
            if item is None:
                await self._runtime.close()
                return
            if len(item) == 4 and item[0] == "remote":  # Remote Control on or off (remote_control)
                _, on, name, future = item
                if future.done():  # settled already (the chat closed): nothing is asked
                    continue
                self._asking = future
                try:
                    answer = await self._runtime.remote_control(on, name)
                except Exception as exc:  # noqa: BLE001 - the caller is given it
                    if not future.done():
                        future.set_exception(exc)
                else:
                    if not future.done():
                        future.set_result(answer)
                self._asking = None  # (kept when cancelled: _serve answers it)
                continue
            text, knowledge, images = item
            self.working = True
            try:
                # (no images: the call a runtime takes without them)
                await self._runtime.run(text, self._put_tab, knowledge, **({"images": images} if images else {}))
            except Exception as exc:  # noqa: BLE001 - the chat reports the failure and stays usable
                self._put_tab({"type": "error", "message": f"{type(exc).__name__}: {exc}"[:600]})
            finally:
                try:
                    if hasattr(self._runtime, "keep"):  # (Claude Code keeps its chats itself)
                        await self._runtime.keep()
                except Exception as exc:  # noqa: BLE001 - said in the chat, which goes on
                    self._put_tab({"type": "error", "message": f"Chat not saved: {type(exc).__name__}: {exc}"[:600]})
                finally:
                    self.working = False
                    # a wiki the person chose during a turn that no ResultMessage ended (an error, a stop) is taken now,
                    # before the turn's end, so its event reaches them; a turn its ResultMessage ended had it taken by the
                    # reader (D22). While a turn from another device runs, it waits for that turn's end (_end_other).
                    if not getattr(self._runtime, "result_ended", False) and getattr(self._runtime, "owner", "") != "other":
                        self.take_pending_wiki(self._put_tab)
                    self._put_tab(None)

    async def turn(self, text: str, knowledge: str = "auto", mode: str | None = None, effort: str | None = None,
                   images: list[dict] | None = None) -> AsyncIterator[dict]:
        """Send one message and yield the agent's events until its turn ends. `knowledge` says which knowledge
        system this message is put to: "wiki", "papers", or "auto" for the agent to choose. `mode` (MODES), when given,
        sets what the chat may do from this message on; `effort` (EFFORTS, or "" for the default) how hard a Claude
        chat thinks; `images` (images_of) go with the text. The conversation goes on."""
        knowledge = knowledge_of(knowledge)
        if self.busy:
            yield {"type": "error", "message": "This chat is still answering the last message."}
            return
        if mode in MODES:
            try:
                self.mode = mode if not full_tools(mode) or self.spec["kind"] == "claude-code" else "edit"
            except ValueError as exc:  # a chat on a lab server wiki reads or edits, nothing more
                yield {"type": "error", "message": str(exc)}
                return
        if effort is not None:
            self.effort = effort_of(effort)
        self._turning = True
        while not self._events.empty():
            self._events.get_nowait()
        yield {"type": "start", "session": self.id, "agent": self.agent, "model": self.model, "mode": self.mode, "knowledge": knowledge}
        await self._inbox.put((text, knowledge, images or []))
        try:
            while True:
                event = await self._events.get()
                if event is None:
                    break
                yield event
        finally:
            self._turning = False

    async def remote_control(self, on: bool, name: str = "") -> dict:
        """Turn Remote Control on under `name` (it is shown in the Claude apps by it), or off: {"url": the session link,
        "" when off}. A request that cannot be met is refused here, before anything is queued (ValueError)."""
        if not isinstance(on, bool):
            raise ValueError("on must be true or false")
        if on and (not isinstance(name, str) or not name.strip() or len(name.strip()) > 120):
            raise ValueError("name the session in 1 to 120 characters")
        if self.spec.get("kind") != "claude-code":
            raise ValueError("Remote Control is for Claude Code chats")
        if mode_of(self.mode) == "setup":
            raise ValueError("a setup run has no Remote Control")
        if on and (on_key(self.spec) or getattr(self._runtime, "billed", False)):  # D13
            raise ValueError("Remote Control is for chats on your Claude sign-in: a chat on an API key keeps its spend limit")
        future: asyncio.Future = self._loop.create_future()
        await self._inbox.put(("remote", on, name.strip() if isinstance(name, str) else "", future))
        return await future

    def answer(self, request_id: str, given: Any) -> bool:
        """Hand the person's answer to whatever is waiting for it: yes or no to a change, or their answers to the
        agent's questions ({question: the option chosen, a list of them, or their own words})."""
        future = self.pending.get(request_id)
        if future is None or future.done():
            return False
        future.set_result(given)
        return True

    async def stop(self) -> None:
        for future in list(self.pending.values()):
            if not future.done():
                future.set_result(False)
        await self._runtime.interrupt()

    async def close(self) -> None:
        try:
            for queue in list(self._watchers):  # the watchers are told, and their streams end
                queue.put_nowait({"type": "closed"})
                queue.put_nowait(None)
            await self.stop()
            for item in list(self._inbox._queue):  # a Remote Control request still queued is answered: the chat closed
                if item is not None and len(item) == 4 and item[0] == "remote" and not item[3].done():
                    item[3].set_exception(RuntimeError("the chat closed"))
            await self._inbox.put(None)
            done, _ = await asyncio.wait({self._task}, timeout=CLOSE_WAIT_S)
            if not done and getattr(self._runtime, "_closing", False):
                # Claude Code is draining what it wrote (D26): it is not cut short; the drain ends by DRAIN_S, the
                # ledger write after it by 10 s
                await asyncio.wait({self._task}, timeout=DRAIN_S + 10 + CLOSE_WAIT_S)
            if not self._task.done():
                self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):  # (its end is taken, an exception included)
                await self._task
        finally:
            if self.remote is not None:  # its mirror folder may go at a later mirror
                from . import remote as remote_mod

                remote_mod.let_go(Path(self.remote.pages))


class Sessions:
    """The chats this service holds. They live in memory and end with the service; what was said in one
    is kept on disk, by Claude Code or by chatlog.save."""

    def __init__(self, wikis: dict[str, config.Wiki], service_url: str):
        self.wikis, self.service_url = wikis, service_url
        self.sessions: dict[str, Session] = {}
        self.closing: dict[str, Session] = {}  # taken out of `sessions`, their close still running
        self.reopening = asyncio.Lock()  # one past chat is reopened at a time, so no chat gets two sessions

    def open(self, wiki_name: str, agent: str, model: str = "", mode: str = "read", remote: Any = None, past: Any = None) -> Session:
        """A new chat on `wiki_name`: a wiki this service serves, or a lab server wiki (config.remotes()), whose pages
        are mirrored first (`remote`: the remote.RemoteContext when the caller has mirrored them already). With `past`
        (a chatlog.Past) it goes on with that chat; the caller has seen to it that no other session holds it (release)."""
        from . import remote as remote_mod

        if wiki_name not in self.wikis and remote is None and wiki_name in config.remotes():
            remote = remote_mod.mirror(wiki_name)
        # the mirror folder comes held (remote.mirror): the session takes it over, or it is let go here
        try:
            session = self._open(wiki_name, agent, model, mode, None if wiki_name in self.wikis else remote, past)
        except BaseException:
            if remote is not None:
                remote_mod.let_go(Path(remote.pages))
            raise
        if remote is not None and session.remote is None:  # (a wiki of this computer by that name: no mirror needed)
            remote_mod.let_go(Path(remote.pages))
        return session

    @staticmethod
    def _spec(agent: str) -> dict:
        specs = agents()
        if agent not in specs:
            raise KeyError(f"no agent '{agent}' (known: {', '.join(specs)})")
        return specs[agent]

    def agent_for(self, past: chatlog.Past, agent: str, model: str) -> tuple[str, str]:
        """The agent and the model a past chat goes on with: a saved chat its own, a Claude chat the ones given.
        ValueError when that agent is not of the kind that had the chat."""
        if past.kind == "openai-compatible":
            if self._spec(past.agent)["kind"] == "claude-code":
                raise ValueError("this chat's agent is now another kind")
            return past.agent, past.model
        if self._spec(agent)["kind"] != "claude-code":
            raise ValueError("a Claude chat needs a Claude agent")
        return agent, model

    def _open(self, wiki_name: str, agent: str, model: str, mode: str, remote: Any, past: chatlog.Past | None) -> Session:
        if wiki_name not in self.wikis and remote is None:
            raise KeyError(f"no wiki '{wiki_name}'")
        if past is not None:
            agent, model = self.agent_for(past, agent, model)
        spec = self._spec(agent)
        if spec["kind"] != "claude-code":  # these agents never edit the wiki's files; in "edit" they may change your documents
            model = model or spec.get("model", "")
            if not model:
                raise ValueError(f"choose a model for {spec.get('label', agent)}")
        mode = mode_of(mode)
        if full_tools(mode) and spec["kind"] != "claude-code":  # only Claude Code has tools of its own to be given in full
            mode = "edit"
        local = wiki_name in self.wikis
        session = Session(wiki_name, self.wikis[wiki_name] if local else None, agent, spec, model or spec.get("model", ""), mode,
                          self.service_url, self.wikis, remote=remote, past=past)
        self.sessions[session.id] = session
        return session

    def holding(self, chat_id: str) -> Session | None:
        """The session that has the past chat `chat_id` (chatlog's id), one still closing included; "" is no chat's."""
        held = [*self.sessions.values(), *self.closing.values()] if chat_id else []
        return next((s for s in held if s._runtime.chat_id == chat_id), None)

    async def release(self, chat_id: str) -> str:
        """Close the session that has the past chat, saved, so that it can be opened again (under `reopening`); "" once
        none has it, else why its session stays open."""
        answering = "this chat is still answering"
        while (session := self.holding(chat_id)) is not None:
            if session.id in self.closing:
                await session.closed.wait()
                continue
            if session.busy or session.working:
                return answering
            if getattr(session._runtime, "unsaved", False):  # its last save failed (Claude Code keeps its chats itself)
                try:
                    await session._runtime.keep()
                except Exception:  # noqa: BLE001 - whatever kept it from being saved, the chat is only in its session
                    return "the open chat could not be saved"
                if session.id not in self.sessions:  # closed meanwhile
                    continue
                if session.busy or session.working:  # a message was sent meanwhile
                    return answering
            await self.close(session.id)
        return ""

    async def close(self, session_id: str) -> bool:
        session = self.sessions.pop(session_id, None)
        if session is None:
            return False
        self.closing[session_id] = session
        try:
            await session.close()
        finally:
            del self.closing[session_id]
            session.closed.set()
        return True

    async def close_all(self) -> None:
        for session_id in list(self.sessions):
            await self.close(session_id)

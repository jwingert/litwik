"""Tests for a Claude Code chat that loads the user's and the wiki's Claude Code settings (agents.ClaudeRuntime._connect,
agents.settings_note).

Run:  litwik's Python:  python tests/test_chat_skills.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME), one small wiki `a`
with its knowledge base, and the documents folder. The SDK client is a stand-in: no Claude Code program is started
and no model is loaded. Exit code 0 when every check passes.
"""
from __future__ import annotations

import asyncio
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_chat_skills_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
for var in ("LITWIK_KB_DIR", "LITWIK_DB", "CLAUDE_CONFIG_DIR"):
    os.environ.pop(var, None)

ROOT = T / "wikis" / "a"
ROOT.mkdir(parents=True)
KB = T / "kb" / "a"
(ROOT / "wiki.toml").write_text(f'name = "a"\ntitle = "A"\n\n[kb]\ndir = "{KB.as_posix()}"\n', encoding="utf-8")
(ROOT / "CLAUDE.md").write_text("# The wiki's rules\n\nMARKER-7731\n", encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(ROOT / "wiki.toml")  # common.py reads the active wiki when it is imported

from litwik import agents, build, common, config  # noqa: E402

WIKI = config.load(ROOT / "wiki.toml")
WIKI.kb_dir.mkdir(parents=True, exist_ok=True)
conn = common.connect(WIKI.db_path)
conn.executescript(build.SCHEMA)
conn.commit()
conn.close()

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def connected(mode: str) -> tuple[object, str, list[dict]]:
    """Start a Claude chat on wiki a in `mode` with the stand-in client: the options it was given, the instructions
    file's text as Claude Code would read it when it starts, and the events the chat emitted."""
    import claude_agent_sdk

    seen: list = []
    told: list[str] = []

    class StandIn:  # the SDK client, as far as _connect uses it: nothing is started
        def __init__(self, options=None, transport=None):
            self.options = options
            self.queue: asyncio.Queue = asyncio.Queue()
            seen.append(options)

        async def connect(self, prompt=None) -> None:
            told.append(Path(self.options.extra_args["append-system-prompt-file"]).read_bytes().decode("utf-8"))

        async def receive_messages(self):  # stays open until disconnect
            while (message := await self.queue.get()) is not None:
                yield message

        async def disconnect(self) -> None:
            self.queue.put_nowait(None)

    events: list[dict] = []

    async def go():
        wikis = {"a": WIKI}
        session = agents.Session("a", WIKI, "claude", agents.BUILT_IN["claude"], "", mode, "http://127.0.0.1:9", wikis)
        session._runtime.emit = events.append
        real = claude_agent_sdk.ClaudeSDKClient
        claude_agent_sdk.ClaudeSDKClient = StandIn
        try:
            await session._runtime._connect()
        finally:
            claude_agent_sdk.ClaudeSDKClient = real
        await session.close()

    asyncio.run(go())
    return seen[-1], told[-1] if told else "", events


def test_options_load_settings() -> None:
    print("test_options_load_settings")
    options, _, events = connected("read")
    check(options.setting_sources == ["user", "project", "local"], f"the user's and the wiki folder's shared and local settings are loaded ({options.setting_sources})")
    check("Skill" in options.tools, f"Skill is among the tools offered ({options.tools})")
    check("Skill" in options.allowed_tools, "Skill is allowed outright")
    check("Skill" not in options.disallowed_tools, "and not taken away")
    check(options.strict_mcp_config is True, "MCP servers still come only from litwik's own config")
    notes = [e for e in events if e.get("type") == "note"]
    check(len(notes) == 1 and notes[0]["text"].startswith("Claude Code settings: ") and str(ROOT / "CLAUDE.md") in notes[0]["text"],
          f"the chat names the settings it loaded in one note ({notes})")


def test_claude_md_not_appended() -> None:
    print("test_claude_md_not_appended")
    _, told, _ = connected("read")
    check(told and "MARKER-7731" not in told, "the wiki's CLAUDE.md is not copied into the chat's instructions (Claude Code loads it)")
    check(told.startswith(agents.CLAUDE_APPEND[:40]), f"the instructions are litwik's own ({told[:60]!r})")


def test_full_mode_offers_skill() -> None:
    print("test_full_mode_offers_skill")
    options, _, _ = connected("full")
    check("Skill" not in options.disallowed_tools, "a chat with Claude Code's full tools is offered Skill")


def test_settings_note() -> None:
    print("test_settings_note")
    user_dir, wiki = T / "note" / "user", T / "note" / "wiki"
    (wiki / "other").mkdir(parents=True)
    user_dir.mkdir(parents=True)
    check(agents.settings_note(user_dir, wiki) == "Claude Code settings: none", "no settings anywhere: none")
    (user_dir / "settings.json").write_text("{}\n", encoding="utf-8")
    (wiki / "other" / "x.md").write_text("rules\n", encoding="utf-8")
    target = "other/x.md"
    try:
        os.symlink(target, wiki / "CLAUDE.md")
    except OSError as exc:  # no link, no check of the link's entry: a failure, never a plain file in its place
        check(False, f"the test's link to {target} is made ({type(exc).__name__}: {exc})")
        return
    want = f"Claude Code settings: {user_dir / 'settings.json'}; {wiki / 'CLAUDE.md'} → {target}"
    got = agents.settings_note(user_dir, wiki)
    check(got == want, f"the user's settings and the wiki's CLAUDE.md, a link with its target ({got!r})")
    alone = agents.settings_note(user_dir, None)
    check(alone == f"Claude Code settings: {user_dir / 'settings.json'}" and str(wiki) not in alone,
          f"a chat with no wiki folder names no wiki path ({alone!r})")
    real_readlink = agents.os.readlink

    def broken(path):  # the link changes between islink and readlink
        raise OSError("link gone")

    agents.os.readlink = broken
    try:
        agents.settings_note(user_dir, wiki)
    except OSError:
        check(True, "a link whose target cannot be read raises")
    else:
        check(False, "a link whose target cannot be read raises, never a bare-path entry")
    finally:
        agents.os.readlink = real_readlink


def test_note_before_connect() -> None:
    print("test_note_before_connect")
    import claude_agent_sdk

    started: list[bool] = []

    class StandIn:  # the SDK client: records a start
        def __init__(self, options=None, transport=None):
            self.options = options
            self.queue: asyncio.Queue = asyncio.Queue()

        async def connect(self, prompt=None) -> None:
            started.append(True)

        async def receive_messages(self):  # stays open until disconnect
            while (message := await self.queue.get()) is not None:
                yield message

        async def disconnect(self) -> None:
            self.queue.put_nowait(None)

    def broken(user_dir, wiki_root):  # the settings note cannot be made (a link changed between islink and readlink)
        raise OSError("link gone")

    raised: list[BaseException] = []

    async def go():
        session = agents.Session("a", WIKI, "claude", agents.BUILT_IN["claude"], "", "read", "http://127.0.0.1:9", {"a": WIKI})
        session._runtime.emit = lambda e: None
        real, real_note = claude_agent_sdk.ClaudeSDKClient, agents.settings_note
        claude_agent_sdk.ClaudeSDKClient, agents.settings_note = StandIn, broken
        try:
            await session._runtime._connect()
        except OSError as exc:
            raised.append(exc)
        finally:
            claude_agent_sdk.ClaudeSDKClient, agents.settings_note = real, real_note
        check(session._runtime.client is None, "a start whose note fails leaves no client")
        await session.close()

    asyncio.run(go())
    check(raised and not started, f"the note is made before Claude Code starts: its failure starts nothing (raised {raised}, started {started})")


def test_command_names() -> None:
    print("test_command_names")
    info = {"commands": [{"name": "plan_artifact"}, {"name": "pdf", "aliases": ["anthropic-skills:pdf"]},
                         {"name": "config", "builtin": True}, {"name": "mine", "aliases": ["config"]},
                         {"name": "s", "aliases": "ab"}, {"name": ""}, "x"]}
    got = agents.command_names(info)
    check(got == {"plan_artifact", "pdf", "anthropic-skills:pdf", "mine", "s"},
          f"the listed names and aliases, with no built-in name even as another record's alias ({got})")
    check(all(agents.command_names(i) == set() for i in (None, "x", {"commands": "x"})), "no list of commands: none")


def test_is_command() -> None:
    print("test_is_command")
    commands = {"plan_artifact"}
    check(agents.is_command("/plan_artifact go", commands) is True, "a listed command is one")
    check(not any(agents.is_command(t, commands) for t in ("/config x", " /plan_artifact", "//plan_artifact", "plan_artifact")),
          "an unlisted name, a space before the /, a double / and no / are not commands")


def ran(text: str, *, commands: set[str] = frozenset(), told_mode: str | None = None, wiki_note: str = "",
        images: list[dict] | None = None, then: str | None = None) -> tuple[list, object]:
    """Send `text` (and then `then`, when given) through a read-mode Claude chat on wiki a whose client is a fake: the
    queries the client was given, and the runtime. Unless set here: told_mode is the session's mode, no wiki note,
    knowledge "auto"."""
    queries: list = []

    from claude_agent_sdk import ResultMessage, TextBlock, UserMessage

    class Fake:  # records each query; Claude Code replays it, and the answer is nothing
        def __init__(self):
            self.queue: asyncio.Queue = asyncio.Queue()

        async def query(self, prompt) -> None:
            if isinstance(prompt, str):
                queries.append(prompt)
            else:
                queries.append([m async for m in prompt])
            self.queue.put_nowait(UserMessage(content=prompt if isinstance(prompt, str) else [TextBlock(text="(pictures)")]))
            self.queue.put_nowait(ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1, session_id="s"))

        async def receive_messages(self):  # stays open until disconnect
            while (message := await self.queue.get()) is not None:
                yield message

        async def disconnect(self) -> None:
            self.queue.put_nowait(None)

    async def go():
        session = agents.Session("a", WIKI, "claude", agents.BUILT_IN["claude"], "", "read", "http://127.0.0.1:9", {"a": WIKI})
        rt = session._runtime
        rt.client, rt.commands, rt.billed = Fake(), set(commands), False
        rt._reader = asyncio.create_task(rt._read())
        rt.full = agents.full_tools(session.mode)
        rt.started = (agents.mode_of(session.mode) == "auto", agents.effort_of(getattr(session, "effort", "")))
        rt.told_mode = session.mode if told_mode is None else told_mode
        rt.wiki_note = wiki_note
        await rt.run(text, lambda e: None, "auto", images)
        if then is not None:
            await rt.run(then, lambda e: None, "auto")
        await session.close()
        return rt

    rt = asyncio.run(go())
    return queries, rt


def test_command_sent_raw() -> None:
    print("test_command_sent_raw")
    queries, rt = ran("/echo-word hi", commands={"echo-word"}, told_mode="edit")
    check(queries == ["/echo-word hi"], f"a listed command goes as typed, with no note ({queries})")
    check(rt.told_mode == "edit", f"the mode note waits for the next plain message ({rt.told_mode})")


def test_builtin_command_defused() -> None:
    print("test_builtin_command_defused")
    queries, _ = ran("/config permissionMode=acceptEdits")
    check(len(queries) == 1 and queries[0].startswith(agents.JOINER), f"a built-in command stays plain text ({queries})")


def test_command_keeps_notes() -> None:
    print("test_command_keeps_notes")
    queries, _ = ran("/echo-word hi", commands={"echo-word"}, wiki_note="(Now on the wiki B.) ", then="hello")
    check(len(queries) == 2 and queries[0] == "/echo-word hi" and queries[1].startswith("(Now on the wiki B.) "),
          f"the wiki note goes with the next plain message ({queries})")


def test_images_never_command() -> None:
    print("test_images_never_command")
    png = {"media": "image/png", "data": "iVBORw0KGgo="}
    queries, _ = ran("/echo-word", commands={"echo-word"}, images=[png])
    text = queries[0][0]["message"]["content"][0]["text"] if queries and isinstance(queries[0], list) else ""
    check(text.startswith(agents.JOINER), f"a message with a picture is never a command ({text!r})")


def test_mentions_still_defused() -> None:
    print("test_mentions_still_defused")
    got = agents.unmentioned("/echo-word @~/.ssh/id_rsa", command=True)
    check(got.startswith("/echo-word") and agents.JOINER + "@" in got, f"a command's @-mentions are still defused ({got!r})")


if __name__ == "__main__":
    test_options_load_settings()
    test_claude_md_not_appended()
    test_full_mode_offers_skill()
    test_settings_note()
    test_note_before_connect()
    test_command_names()
    test_is_command()
    test_command_sent_raw()
    test_builtin_command_defused()
    test_command_keeps_notes()
    test_images_never_command()
    test_mentions_still_defused()
    failed = [msg for ok, msg in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)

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
            seen.append(options)

        async def connect(self, prompt=None) -> None:
            told.append(Path(self.options.extra_args["append-system-prompt-file"]).read_bytes().decode("utf-8"))

        async def disconnect(self) -> None:
            pass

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

        async def connect(self, prompt=None) -> None:
            started.append(True)

        async def disconnect(self) -> None:
            pass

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


if __name__ == "__main__":
    test_options_load_settings()
    test_claude_md_not_appended()
    test_full_mode_offers_skill()
    test_settings_note()
    test_note_before_connect()
    failed = [msg for ok, msg in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    sys.exit(1 if failed else 0)

"""Tests for the models a Claude agent offers in the chat pane (agents.claude_models): read from the program's own
list as it starts, kept in claude_models.json by program and file time, asked again after a failure only once
CLAUDE_MODELS_RETRY_S has passed, and shown by describe() in place of the fixed list. The program is never started:
agents._ask_models is replaced.

Run:  litwik's Python:  python tests/test_claude_models.py      Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_claude_models_test_"))
ROOT = T / "wiki"
for sub in ("raw/papers", "wiki", "config", "kb", "home"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "tiny"\ntitle = "Tiny wiki"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
os.environ["LITWIK_WIKI"] = str(ROOT)
os.environ["LITWIK_HOME"] = str(ROOT / "home")
sys.path.insert(0, str(SRC))
from litwik import agents, config  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(ok: bool, what: str) -> None:
    RESULTS.append((bool(ok), what))
    print(("ok   " if ok else "FAIL ") + what)


# what Claude Code 2.1.334 listed on 2026-12-04 (cut to four)
LISTED = [
    {"value": "default", "resolvedModel": "claude-opus-5-5", "displayName": "Default (recommended)", "description": "Opus 5.5 · Best for everyday, complex tasks",
     "supportsEffort": True, "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"], "supportsAutoMode": True},
    {"value": "sonnet", "displayName": "Sonnet 5.5", "description": "Most efficient for simpler tasks", "supportsEffort": True,
     "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max", "ultra"], "supportsAutoMode": True},
    {"value": "claude-haiku-4-5-20251001", "displayName": "Haiku 4.5", "description": "Fastest for quick answers", "overflow": True},
    {"displayName": "no value"},
]
program = T / "claude"
program.write_text("#!/bin/sh\n", encoding="utf-8")
asked: list[str] = []
answer: list = [LISTED]


def fake_ask(prog: str, spec: dict) -> list[dict]:
    asked.append(prog)
    if isinstance(answer[0], Exception):
        raise answer[0]
    return [c for c in map(agents._choice, answer[0]) if c is not None]


agents._ask_models = fake_ask
agents.claude_program = lambda spec: str(program)
agents.claude_ready = lambda spec, ask=True: ""
SPEC = agents.BUILT_IN["claude"]

got = agents.claude_models(SPEC)
check([c["value"] for c in got] == ["", "sonnet", "claude-haiku-4-5-20251001"],
      f"Claude Code's own list, its default sent as '' and an entry with no value left out ({[c['value'] for c in got]})")
check(got[0] == {"value": "", "label": "Default (recommended)", "about": "Opus 5.5 · Best for everyday, complex tasks",
                 "efforts": ["low", "medium", "high", "xhigh", "max"], "auto": True, "more": False}, f"an entry's name, line, efforts and auto mode ({got[0]})")
check(got[1]["efforts"] == ["low", "medium", "high", "xhigh", "max"], "an effort level litwik does not know is left out")
check(got[2]["efforts"] == [] and got[2]["auto"] is False and got[2]["more"] is True, "a model with no effort or auto mode, under more models")
saved = json.loads((config.home() / "claude_models.json").read_text(encoding="utf-8"))
check(list(saved) == [f"{program}|{os.stat(program).st_mtime}"], f"kept by program and file time ({list(saved)})")

agents._CLAUDE_MODELS.clear()
agents.claude_models(SPEC)
check(asked == [str(program)], f"read from the file after a restart, not asked again at once ({len(asked)} asks)")
answer[0] = LISTED[1:]  # Claude Code's list moved, the program did not change
agents.refresh_claude_models()
claudes = sum(spec.get("kind") == "claude-code" for spec in agents.agents().values())  # (both run the stand-in program here)
check(len(asked) == 1 + claudes and [c["value"] for c in agents.claude_models(SPEC)] == ["sonnet", "claude-haiku-4-5-20251001"],
      "the service's start-up read takes the program's list as it is now, the same program or not")
answer[0] = RuntimeError("no answer")
with contextlib.redirect_stderr(io.StringIO()):
    kept = agents.claude_models(SPEC, fresh=True)
check(len(kept) == 2, "a read that fails keeps the list it had")
answer[0] = LISTED
key0 = f"{program}|{os.stat(program).st_mtime}"
agents._CLAUDE_MODELS[key0] = (agents._CLAUDE_MODELS[key0][0] - agents.CLAUDE_MODELS_FRESH_S - 1, kept)
before = len(asked)
check(len(agents.claude_models(SPEC)) == 2, "a list older than a day is still given at once")
for thread in [t for t in __import__("threading").enumerate() if t.daemon]:
    thread.join(5)
check(len(asked) == before + 1 and len(agents.claude_models(SPEC)) == 3, "and read again in the background")
asked[:] = asked[:1]

os.utime(program, (1, 1))  # another version of the program
agents.claude_models(SPEC)
saved = json.loads((config.home() / "claude_models.json").read_text(encoding="utf-8"))
check(len(asked) == 2 and list(saved) == [f"{program}|1.0"], f"a new version is asked, and the old one's list goes ({list(saved)})")

os.utime(program, (2, 2))
answer[0] = TimeoutError("no answer")
with contextlib.redirect_stderr(io.StringIO()) as err:
    failed = agents.claude_models(SPEC)
check(failed == [] and "could not read the models" in err.getvalue(), "a program that does not answer gives [] and says so on stderr")
answer[0] = LISTED
agents.claude_models(SPEC)
check(len(asked) == 3, f"and is not asked again at once ({len(asked)} asks)")
key = f"{program}|2.0"
agents._CLAUDE_MODELS[key] = (agents._CLAUDE_MODELS[key][0] - agents.CLAUDE_MODELS_RETRY_S - 1, [])
check(len(agents.claude_models(SPEC)) == 3 and len(asked) == 4, "but again once the wait has passed")

entry = next(e for e in agents.describe() if e["id"] == "claude")
check(entry["models"] == ["", "sonnet", "claude-haiku-4-5-20251001"] and len(entry["choices"]) == 3,
      f"describe() offers Claude Code's list ({entry['models']})")
agents._CLAUDE_MODELS.clear()
(config.home() / "claude_models.json").unlink()
answer[0] = RuntimeError("not signed in")
with contextlib.redirect_stderr(io.StringIO()):
    entry = next(e for e in agents.describe() if e["id"] == "claude")
check(entry["models"] == ["", "opus", "sonnet", "haiku"] and entry["choices"] == [], f"and the fixed list when it cannot be read ({entry['models']})")

failed_checks = [what for ok, what in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed_checks)}/{len(RESULTS)} checks passed")
sys.exit(1 if failed_checks else 0)

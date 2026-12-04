"""Tests for a full graphics card: a model that does not fit, or runs out of room while it works, moves to the
processor and the search still answers (search.py); a tool that fails on a full card says so instead of "Error
executing tool" (server.told). No model is loaded: fake SentenceTransformer and CrossEncoder classes raise PyTorch's
out-of-memory text on "cuda" when told to.

Run:  litwik's Python:  python tests/test_card_full.py      Exit code 0 when every check passes.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import os
import sys
import tempfile
import types
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_card_full_test_"))
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
ROOT = T / "wiki"
for sub in ("raw/papers", "wiki", "config", "kb", "home"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "tiny"\ntitle = "Tiny wiki"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(ROOT)
os.environ["LITWIK_HOME"] = str(ROOT / "home")
sys.path.insert(0, str(SRC))
RESULTS: list[tuple[bool, str]] = []


def check(ok: bool, what: str) -> None:
    RESULTS.append((bool(ok), what))
    print(("ok   " if ok else "FAIL ") + what)


OOM = "CUDA out of memory. Tried to allocate 20.00 MiB"
FAIL = {"load": False, "use": False}
MADE: list[str] = []


class _Fake:
    def __init__(self, model, device="cpu", **_):
        MADE.append(device)
        if device == "cuda" and FAIL["load"]:
            raise RuntimeError(OOM)
        self.device = device

    def _run(self, n):
        if self.device == "cuda" and FAIL["use"]:
            raise RuntimeError(OOM)
        return [float(i) for i in range(n)]

    def encode(self, texts, **_):
        return [self._run(3) for _ in texts]

    def predict(self, pairs, **_):
        return self._run(len(pairs))


fake = types.ModuleType("sentence_transformers")
fake.SentenceTransformer = type("SentenceTransformer", (_Fake,), {})
fake.CrossEncoder = type("CrossEncoder", (_Fake,), {})
sys.modules["sentence_transformers"] = fake

from litwik import install, search, server  # noqa: E402

search.device = lambda: "cuda"
install.dtype = lambda on, kind: None
EMBED = search.EMBED_MODEL


def fresh() -> None:
    search.release()
    MADE.clear()


quiet = contextlib.redirect_stderr(io.StringIO())

# 1. the card has room: the model loads there and stays there
fresh()
FAIL.update(load=False, use=False)
check(len(search.embed_query("tuning", EMBED)) == 3 and MADE == ["cuda"], f"room on the card: loaded on cuda ({MADE})")

# 2. no room to load: it loads on the processor, says so, and stays there for the next query
fresh()
FAIL.update(load=True, use=False)
err = io.StringIO()
with contextlib.redirect_stderr(err):
    vec = search.embed_query("tuning", EMBED)
check(len(vec) == 3 and MADE == ["cuda", "cpu"], f"no room to load: cuda then cpu ({MADE})")
check("processor" in err.getvalue(), "the move to the processor is said on stderr")
check(search.on_cpu(EMBED), "on_cpu names the moved model")
search.embed_query("again", EMBED)
check(MADE == ["cuda", "cpu"], f"the next query uses the loaded cpu model ({MADE})")

# 3. loaded on the card, then no room while it works: the query runs again on the processor
fresh()
FAIL.update(load=False, use=True)
with quiet:
    vec = search.embed_query("tuning", EMBED)
check(len(vec) == 3 and MADE == ["cuda", "cpu"], f"no room while embedding: retried on cpu ({MADE})")

# 4. the reranker: every batch size fails on the card, then the processor does them
fresh()
FAIL.update(load=False, use=True)
with quiet:
    scores = search.rerank_scores([("q", "a"), ("q", "b")], batch_size=8)
check(list(scores) == [0.0, 1.0] and MADE == ["cuda", "cpu"], f"reranker: cuda then cpu ({MADE})")

# 5. letting the models go tries the card again
search.release()
FAIL.update(load=False, use=False)
MADE.clear()
search.rerank_scores([("q", "a")], batch_size=8)
check(MADE == ["cuda"] and not search._ON_CPU, f"after release the card is tried again ({MADE})")

# 6. an error that is not a full card is not hidden as one, and does not move the model
fresh()
search.embedder(EMBED)
search._MODELS["embed", EMBED].encode = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("shape mismatch"))
try:
    search.embed_query("x", EMBED)
    check(False, "another RuntimeError is raised")
except RuntimeError as exc:
    check(str(exc) == "shape mismatch" and not search._ON_CPU, "another RuntimeError is raised, the model stays")
fresh()


# 8. the cache is emptied only after the error is let go: the frame that failed held the card memory (its traceback
#    keeps it alive inside the except block), so it must be gone when _empty_cache runs
import gc  # noqa: E402
import weakref  # noqa: E402


class _Card:
    """Stands for the card memory a half-done load or batch holds in its frame."""


HELD: list[weakref.ref] = []
SEEN: list[bool] = []  # at each _empty_cache: was every held piece already freed?


def _hold_and_fail():
    memory = _Card()  # noqa: F841 (kept alive only by this frame, then by the traceback)
    HELD.append(weakref.ref(memory))
    raise RuntimeError(OOM)


real_init, real_run, real_empty = _Fake.__init__, _Fake._run, search._empty_cache


def _init(self, model, device="cpu", **_):
    MADE.append(device)
    if device == "cuda" and FAIL["load"]:
        _hold_and_fail()
    self.device = device


def _run(self, n):
    if self.device == "cuda" and FAIL["use"]:
        _hold_and_fail()
    return [float(i) for i in range(n)]


def _empty():
    gc.collect()
    SEEN.append(all(ref() is None for ref in HELD))


_Fake.__init__, _Fake._run, search._empty_cache = _init, _run, _empty
for what, fail, go in (
        ("load on the card", dict(load=True, use=False), lambda: search.embed_query("q", EMBED)),
        ("embedding on the card", dict(load=False, use=True), lambda: search.embed_query("q", EMBED)),
        ("reranking on the card", dict(load=False, use=True),
         lambda: search.rerank_scores([("q", "a")], batch_size=8)),
        ("passages on the card", dict(load=False, use=True), None)):
    fresh()
    HELD.clear()
    SEEN.clear()
    FAIL.update(fail)
    with quiet:
        if go is None:  # every batch and every single text fails: the long run gives up after its waits
            search._pause = lambda s: None
            with contextlib.suppress(RuntimeError):
                search.encode_passages(["a", "b"], EMBED)
        else:
            go()
    check(HELD and SEEN and all(SEEN), f"{what}: the failed frame's memory is freed before each cache empty ({SEEN})")
_Fake.__init__, _Fake._run, search._empty_cache = real_init, real_run, real_empty
FAIL.update(load=False, use=False)
fresh()


# 7. server.told: a full card is named in the tool's error; other errors are left to MCP to hide
def full_tool(query: str) -> str:
    """Search."""
    raise RuntimeError(OOM)


def broken_tool(query: str) -> str:
    """Search."""
    raise RuntimeError("/home/someone/secret/path failed")


def fine_tool(query: str) -> str:
    """Search."""
    return query.upper()


from mcp.server.mcpserver import MCPServer  # noqa: E402

mcp = MCPServer("t")
for tool in (full_tool, broken_tool, fine_tool):
    mcp.add_tool(server.told(tool))


async def call(name: str) -> str:
    try:
        result = await mcp.call_tool(name, {"query": "q"})
    except Exception as exc:  # noqa: BLE001
        return f"error: {exc}"
    return str(result)


listed = asyncio.run(mcp.list_tools())
check(sorted(t.name for t in listed) == ["broken_tool", "fine_tool", "full_tool"], "told keeps each tool's name")
check(all("query" in t.input_schema["properties"] for t in listed), "told keeps each tool's arguments")
said = asyncio.run(call("full_tool"))
check("graphics card is out of memory" in said, f"a full card is named: {said[:90]}")
said = asyncio.run(call("broken_tool"))
check("secret" not in said and "Error executing tool" in said, f"another error stays hidden: {said[:90]}")
check("Q" in asyncio.run(call("fine_tool")), "a tool that works is unchanged")

failed = [what for ok, what in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

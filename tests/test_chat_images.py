"""Tests for pictures sent with a chat message: agents.images_of checks them, openai_user_message and
claude_user_message put them in each model family's message, Session.turn hands them to the runtime, and
POST /api/agent/sessions/{id}/turn checks them before it looks the chat up.

Run:  litwik's Python:  python tests/test_chat_images.py   (or through tests/run_portable.py)

Everything happens in a temp folder: the home folder (HOME), litwik's own folder (LITWIK_HOME, with an agents.toml
naming an openai-compatible stand-in), one small wiki `a` with its knowledge base, and the documents folder. The chat
is the stand-in, whose model call is replaced: nothing goes over the network, no model is loaded and no Claude Code
program is started. Exit code 0 when every check passes.
"""
from __future__ import annotations

import asyncio
import atexit
import base64
import json
import os
import shutil
import struct
import sys
import tempfile
import zlib
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_chat_images_test_")))
atexit.register(shutil.rmtree, T, ignore_errors=True)
os.environ["HOME"] = str(T / "user")
os.environ["USERPROFILE"] = str(T / "user")
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
for var in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(var, None)


def make_wiki(name: str, title: str) -> Path:
    root = T / "wikis" / name
    root.mkdir(parents=True)
    kb = T / "kb" / name
    (root / "wiki.toml").write_text(f'name = "{name}"\ntitle = "{title}"\n\n[kb]\ndir = "{kb.as_posix()}"\n', encoding="utf-8")
    return root / "wiki.toml"


WIKI_A = make_wiki("a", "A")
os.environ["LITWIK_WIKI"] = str(WIKI_A)  # common.py reads the active wiki when it is imported

# an openai-compatible endpoint nobody listens on, as an agent the service knows (for the route test)
(T / "home").mkdir(parents=True, exist_ok=True)
(T / "home" / "agents.toml").write_text('[agents.stand-in]\nkind = "openai-compatible"\nlabel = "stand-in"\n'
                                         'base_url = "http://127.0.0.1:9/v1"\nmodel = "m"\n', encoding="utf-8")

from litwik import agents, build, common, config, documents  # noqa: E402

documents.coverage = lambda statement, passages, *args, **kwargs: [0.9 for _ in passages]  # no model

_wiki = config.load(WIKI_A)
_wiki.kb_dir.mkdir(parents=True, exist_ok=True)
_conn = common.connect(_wiki.db_path)
_conn.executescript(build.SCHEMA)
_conn.commit()
_conn.close()

SPEC = {"kind": "openai-compatible", "label": "stand-in", "base_url": "http://127.0.0.1:9/v1"}

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def served() -> dict[str, config.Wiki]:
    return {"a": config.load(WIKI_A)}


def open_session() -> agents.Session:
    """A chat on wiki a (call from a running event loop: a Session starts a task of its own)."""
    wikis = served()
    return agents.Session("a", wikis["a"], "stand-in", SPEC, "m", "read", "http://127.0.0.1:9", wikis)


def png_bytes() -> bytes:
    """A 1x1 PNG, built here."""
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b"")


PNG_DATA = base64.b64encode(png_bytes()).decode("ascii")
PNG = {"media": "image/png", "data": PNG_DATA}


def refused(raw: object) -> str:
    try:
        agents.images_of(raw)
    except ValueError as exc:
        return str(exc)
    return "(accepted)"


def test_images_accepted() -> None:
    print("test_images_accepted")
    other = {"media": "image/png", "data": base64.b64encode(png_bytes() + b"\x00").decode("ascii")}
    got = agents.images_of([PNG, other])
    check(len(got) == 2, f"two PNGs are both taken ({len(got)})")
    check([i["data"] for i in got] == [PNG_DATA, other["data"]], "each data is the string as given")
    check(all(i["media"] == "image/png" for i in got), "each media is as given")
    check(agents.images_of(None) == [], "None is no images")


def test_images_refused() -> None:
    print("test_images_refused")
    shape = 'images is a list of {"media", "data"}'
    big = base64.b64encode(bytes(5242881)).decode("ascii")
    cases = [
        ([PNG] * 6, "at most 5 images per message"),
        ([{"media": "image/bmp", "data": PNG_DATA}], "an image is png, jpeg, gif or webp"),
        ([{"media": "image/png", "data": "!!"}], "an image's data is not base64"),
        ([{"media": "image/png", "data": "é"}], "an image's data is not base64"),
        ([{"media": "image/png", "data": big}], "an image is at most 5 MB"),
        (5, shape),
    ]
    for raw, message in cases:
        what = repr(raw)[:60] if not isinstance(raw, list) or len(raw) != 1 else repr(raw[0])[:60]
        got = refused(raw)
        check(got == message, f"{what} → {message!r} ({got!r})")
    check(refused(["x"]) == shape, f"an item that is not a dict → the list message ({refused(['x'])!r})")
    check(refused([{"media": "image/png", "data": 1}]) == shape, "data that is not a string → the list message")

    # the same refusals through the service, on an open chat: status 400, the exact message, and nothing sent
    status, opened = call("POST", "/api/wikis/a/agent/sessions", {"agent": "stand-in"})
    check(status == 200 and isinstance(opened, dict) and opened.get("id"), f"a chat opens for the refusals ({status} {opened})")
    if not (status == 200 and isinstance(opened, dict) and opened.get("id")):
        return
    sent: list = []
    real_turn = agents.Session.turn

    def counted(self, *args, **kwargs):
        sent.append(args)
        return real_turn(self, *args, **kwargs)

    agents.Session.turn = counted
    try:
        for raw, message in cases[:2] + cases[4:5]:  # six images, image/bmp, 5 MB + 1 byte
            status, body = call("POST", f"/api/agent/sessions/{opened['id']}/turn", {"text": "see", "images": raw})
            check(status == 400 and isinstance(body, dict) and body.get("error") == message,
                  f"route: {message!r} → 400 ({status} {str(body)[:80]})")
        check(sent == [], f"route: no refused message reaches the chat ({len(sent)} sent)")
    finally:
        agents.Session.turn = real_turn
        call("DELETE", f"/api/agent/sessions/{opened['id']}")


def test_images_at_limit() -> None:
    print("test_images_at_limit")
    exact = {"media": "image/png", "data": base64.b64encode(bytes(5242880)).decode("ascii")}
    check(len(agents.images_of([exact])) == 1, "an image of exactly 5 MB is taken")
    check(len(agents.images_of([PNG] * 5)) == 5, "five images are taken")


def test_failed_image_turn_keeps_text() -> None:
    print("test_failed_image_turn_keeps_text")

    async def go() -> list:
        session = open_session()
        runtime = session._runtime

        def broken(schemas, emit):
            raise RuntimeError("the model takes no pictures")

        runtime._stream_once = broken
        events: list = []
        await runtime.run("see", events.append, images=[PNG])
        await session.close()
        return [runtime.messages[-1], events]

    last, events = asyncio.run(go())
    check(last == {"role": "user", "content": "see"}, f"the failed turn's message keeps its text without the picture ({str(last)[:120]})")
    check(any(e.get("type") == "error" for e in events), "the failure is reported")


def test_openai_message() -> None:
    print("test_openai_message")
    want = {"role": "user", "content": [{"type": "text", "text": "see"},
                                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PNG_DATA}"}}]}
    check(agents.openai_user_message("see", [PNG]) == want, "text and picture as parts")
    parts = agents.openai_user_message("", [PNG])["content"]
    check(isinstance(parts, list) and parts and all(p["type"] != "text" for p in parts), "no text: no text part")
    check(agents.openai_user_message("see", [])["content"] == "see", "no images: the text alone")


def test_claude_message() -> None:
    print("test_claude_message")
    want = {"type": "user",
            "message": {"role": "user", "content": [{"type": "text", "text": "see"},
                                                    {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                                                 "data": PNG_DATA}}]},
            "parent_tool_use_id": None, "session_id": "default"}
    check(agents.claude_user_message("see", [PNG]) == want, "the SDK stream message with text and picture")


def test_turn_passes_images() -> None:
    print("test_turn_passes_images")

    async def go() -> list:
        session = open_session()
        got: list = []

        async def fake(text, emit, knowledge="auto", images=None):
            got.append(images)
            emit({"type": "done"})

        session._runtime.run = fake
        async for _ in session.turn("see", images=[PNG]):
            pass
        async for _ in session.turn("see"):
            pass
        await session.close()
        return got

    got = asyncio.run(go())
    check(len(got) == 2 and got[0] == [PNG], f"turn(images=[png]) gives the runtime [png] ({str(got[:1])[:80]})")
    check(len(got) == 2 and got[1] is None, f"turn() without images calls the runtime without them ({got[1:]})")


SERVICE: list[str] = []


def call(method: str, path: str, body: dict | None = None) -> tuple[int, object]:
    """One request to a service made by create_app with wiki a alone (started on first use), as the web app sends it."""
    import socket
    import threading
    import time
    import urllib.error
    import urllib.request

    from litwik import service, servicetoken

    if not SERVICE:
        import uvicorn

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        app = service.create_app(served(), port)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        SERVICE.append(f"http://127.0.0.1:{port}")
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(urllib.request.Request(SERVICE[0] + "/api/health", headers={"X-Litwik": "1", **servicetoken.header()}), timeout=5):
                    break
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.2)
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(SERVICE[0] + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        return status, json.loads(raw or b"{}")
    except ValueError:
        return status, {"error": raw.decode("utf-8", "replace")}


def test_route_checks_images_first() -> None:
    print("test_route_checks_images_first")
    status, body = call("POST", "/api/agent/sessions/nope/turn", {"text": "x", "images": [{"media": "image/bmp", "data": ""}]})
    check(status == 400 and isinstance(body, dict) and body.get("error") == "an image is png, jpeg, gif or webp",
          f"a bad image on no such chat → 400 with the image's message ({status} {body})")
    status, body = call("POST", "/api/agent/sessions/nope/turn", {"text": "x", "images": [PNG]})
    check(status == 404, f"a good PNG on no such chat → 404 ({status} {body})")
    status, opened = call("POST", "/api/wikis/a/agent/sessions", {"agent": "stand-in"})
    check(status == 200 and isinstance(opened, dict) and opened.get("id"), f"a chat opens ({status} {opened})")
    if status == 200 and isinstance(opened, dict):
        status, body = call("POST", f"/api/agent/sessions/{opened['id']}/turn", {"text": ""})
        check(status == 400 and isinstance(body, dict) and body.get("error") == 'send JSON with "text"',
              f"empty text and no images on an open chat → 400 ({status} {body})")
        call("DELETE", f"/api/agent/sessions/{opened['id']}")


def main() -> int:
    for test in (test_images_accepted, test_images_refused, test_images_at_limit, test_failed_image_turn_keeps_text,
                 test_openai_message, test_claude_message, test_turn_passes_images, test_route_checks_images_first):
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - a test that raises fails, and the others still run
            import traceback

            traceback.print_exc()
            check(False, f"{test.__name__} raised {type(exc).__name__}: {exc}")
    failed = [msg for ok, msg in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

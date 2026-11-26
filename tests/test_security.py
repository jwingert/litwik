"""Tests for the security fixes of 2026-11-26 (the audit in the shared notes, findings svc-1/2/4/5/8, chat-1/2/3, cwd-1,
spend-1, parse-1/2/4/5/7).

Run:  litwik's Python:  python tests/test_security.py

Everything happens in a temp folder: a small wiki, litwik's own folder (LITWIK_HOME) and a documents folder. No wiki of
this machine is read or written, no model is loaded and nothing is sent outside. The service's request check is tried
through a real HTTP server on a free port, around a small app of its own. Exit code 0 when every check passes.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_security_test_"))
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.pop("PYTHONSAFEPATH", None)  # litwik sets it itself: the check below sees that it does
os.environ.pop("NoDefaultCurrentDirectoryInExePath", None)

ROOT = T / "wikis" / "safe"
ROOT.mkdir(parents=True)
KB = T / "kb"
(ROOT / "wiki.toml").write_text(f'name = "safe"\ntitle = "Security test"\n\n[kb]\ndir = "{KB.as_posix()}"\ndb = "safe.sqlite"\n',
                                encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(ROOT / "wiki.toml")

import litwik  # noqa: E402,F401  (sets the environment for child processes)
from litwik import config  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


# ---------------------------------------------------------------------------------------------------------------- 1
print("== 1. Child processes do not take code or tools from the working folder (cwd-1, parse-1)")
check(os.environ.get("PYTHONSAFEPATH") == "1", "importing litwik sets PYTHONSAFEPATH for the processes it starts")
planted = T / "planted"
planted.mkdir()
(planted / "json.py").write_text("print('PLANTED')\n", encoding="utf-8")
ran = subprocess.run([sys.executable, "-c", "import json; print(json.__file__)"], cwd=planted, capture_output=True, text=True,
                     env=os.environ, timeout=60)
check("PLANTED" not in ran.stdout and str(planted).lower() not in ran.stdout.lower(),
      "a json.py left in the working folder is not imported by a Python that litwik starts there")
if os.name == "nt":
    check(os.environ.get("NoDefaultCurrentDirectoryInExePath") == "1", "on Windows, tools are not looked up in the working folder")
    (planted / "pdftotext.bat").write_text("@echo PLANTED\n", encoding="utf-8")
    here = os.getcwd()
    try:
        os.chdir(planted)
        found = shutil.which("pdftotext")
    finally:
        os.chdir(here)
    check(found is None or Path(found).resolve().parent != planted.resolve(),
          "a pdftotext.bat in the working folder is not the pdftotext shutil.which finds")

from litwik import builder  # noqa: E402

made = builder.create("fresh", "Fresh wiki", str(T / "wikis" / "fresh"), "how sleep changes hearing", str(T / "kb-fresh"))
mcp = json.loads((made.root / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["fresh-kb"]
check(mcp["args"][:3] == ["-P", "-m", "litwik"], "a new wiki's .mcp.json starts its server with python -P")

# ---------------------------------------------------------------------------------------------------------------- 2
print("\n== 2. The service's request check and headers (svc-1, svc-2, svc-5, svc-6, svc-8)")
from starlette.applications import Starlette  # noqa: E402
from starlette.responses import FileResponse, JSONResponse  # noqa: E402
from starlette.routing import Route  # noqa: E402

from litwik import pdfs, service  # noqa: E402

files = T / "files"
files.mkdir()
(files / "a.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', encoding="utf-8")
(files / "a.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
(files / "a.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")


async def ok(request):
    return JSONResponse({"ok": True, "method": request.method})


app = service.LocalOnly(Starlette(routes=[
    Route("/api/echo", ok, methods=["GET", "POST", "PUT", "DELETE"]),
    Route("/mcp/safe/", ok, methods=["GET", "POST"]),
    Route("/api/pdfs/inbox", ok, methods=["POST"]),
    Route("/api/pdfs/match", ok),
    Route("/api/file.svg", lambda r: FileResponse(files / "a.svg")),
    Route("/api/file.png", lambda r: FileResponse(files / "a.png")),
    Route("/api/file.pdf", lambda r: FileResponse(files / "a.pdf", media_type="application/pdf")),
]))
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    PORT = sock.getsockname()[1]
import uvicorn  # noqa: E402

server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning", lifespan="off"))
threading.Thread(target=server.run, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}"


def call(path: str, method: str = "GET", headers: dict | None = None, data: bytes | None = None):
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


deadline = time.time() + 30
while time.time() < deadline:
    try:
        call("/api/echo")
        break
    except (urllib.error.URLError, ConnectionError):
        time.sleep(0.2)

JSONH = {"Content-Type": "application/json"}
APP = {"X-Litwik": "1"}
status, _, body = call("/api/echo", "POST", JSONH, b"{}")
check(status == 403 and b"X-Litwik" in body, "a POST without the app's header is refused, and the answer says why")
check(call("/api/echo", "POST", {"Content-Type": "text/plain"}, b"{}")[0] == 403,
      "a text/plain POST (what a form or a no-cors fetch on another site sends) is refused")
check(call("/api/echo", "POST", JSONH | APP, b"{}")[0] == 200, "with the header it passes")
check(call("/api/echo", "PUT", APP, b"{}")[0] == 200 and call("/api/echo", "DELETE")[0] == 403
      and call("/api/echo", "DELETE", APP)[0] == 200, "PUT and DELETE need it too")
check(call("/api/echo")[0] == 200, "a GET needs no header")
check(call("/api/echo", headers={"Origin": "null"})[0] == 403 and call("/api/echo", "POST", JSONH | APP | {"Origin": "null"}, b"{}")[0] == 403,
      "Origin: null (a sandboxed frame, a file page, a redirect across sites) is refused, with or without the header")
check(call("/api/echo", "POST", JSONH | APP | {"Origin": "https://evil.example"}, b"{}")[0] == 403,
      "another site's origin is refused even with the header")
check(call("/api/echo", "POST", JSONH | APP | {"Origin": "http://localhost:5173"}, b"{}")[0] == 200,
      "the app's development server (a local origin) still works")
check(call("/api/echo", headers={"Host": "evil.example"})[0] == 403, "a request not addressed to this computer is refused")
EXT = {"Origin": pdfs.EXTENSION_ORIGIN}
check(call("/api/pdfs/inbox", "POST", EXT | {"Content-Type": "application/pdf"}, b"%PDF")[0] == 200
      and call("/api/pdfs/match", headers=EXT)[0] == 200,
      "the browser extension's exact origin still hands over PDFs on its two routes without the header")
check(call("/api/echo", "POST", EXT | JSONH, b"{}")[0] == 403, "but on no other route")
check(call("/mcp/safe/", "POST", JSONH, b"{}")[0] == 200 and call("/mcp/safe/", "POST", {"Content-Type": "text/plain"}, b"{}")[0] == 403,
      "the MCP endpoint takes JSON posts from MCP clients, and refuses a text/plain post")
with socket.create_connection(("127.0.0.1", PORT), timeout=10) as raw:
    raw.sendall(b"POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Litwik: 1\r\nContent-Type: application/json\r\n"
                b"Content-Length: 999999999999\r\n\r\n")
    first = raw.recv(200).split(b"\r\n", 1)[0]
check(b" 413" in first, "a body larger than the limit is refused before it is read (413)")

status, headers, _ = call("/api/echo")
low = {k.lower(): v for k, v in headers.items()}
check(low.get("x-content-type-options") == "nosniff" and low.get("x-frame-options") == "SAMEORIGIN"
      and low.get("content-security-policy") == "frame-ancestors 'self'" and low.get("referrer-policy") == "no-referrer",
      "every answer says nosniff, may be framed by the app only, and sends no referrer")
_, headers, _ = call("/api/file.svg")
low = {k.lower(): v for k, v in headers.items()}
check("sandbox" in low.get("content-security-policy", "") and low.get("content-disposition") == "attachment",
      "an SVG served under /api/ is sandboxed and saved rather than shown (it could carry script)")
_, headers, _ = call("/api/file.pdf")
low = {k.lower(): v for k, v in headers.items()}
check("sandbox" not in low.get("content-security-policy", "") and "content-disposition" not in low,
      "a PDF is shown as before (the reader frames it)")
_, headers, _ = call("/api/file.png")
low = {k.lower(): v for k, v in headers.items()}
check("content-disposition" not in low, "a PNG is shown as before")

index = T / "index.html"
inline = "\n      document.documentElement.dataset.theme = 'dark';\n    "
index.write_text(f"<!doctype html><html><head><script>{inline}</script><script type=\"module\" src=\"/assets/a.js\"></script>"
                 f"</head><body></body></html>", encoding="utf-8")
policy = service.app_policy(index)
import base64  # noqa: E402
import hashlib  # noqa: E402

digest = base64.b64encode(hashlib.sha256(inline.encode("utf-8")).digest()).decode()
check(f"'sha256-{digest}'" in policy and "'unsafe-inline'" not in policy.split("script-src", 1)[1].split(";", 1)[0],
      "the app page's policy allows its own inline script by its hash, and no other inline script")
check("img-src 'self' data: blob:" in policy and "connect-src 'self'" in policy and "frame-ancestors 'self'" in policy,
      "pictures and requests stay on the service, and only the app may frame it")
server.should_exit = True

# ---------------------------------------------------------------------------------------------------------------- 3
print("\n== 3. What the app's Claude chat may read (chat-2)")
from litwik import agents  # noqa: E402

wiki = config.load(ROOT / "wiki.toml")
(ROOT / "wiki").mkdir()
(ROOT / "wiki" / "page.md").write_text("# A page\n", encoding="utf-8")
KB.mkdir(parents=True, exist_ok=True)
(KB / "openalex_key.txt").write_text("not a real key\n", encoding="utf-8")
linked_dir = T / "manuscript"
linked_dir.mkdir()
(linked_dir / "draft.txt").write_text("text\n", encoding="utf-8")
doc = Path(wiki.documents_dir) / "paper"
doc.mkdir(parents=True)
(doc / "draft.html").write_text("<p>x</p>", encoding="utf-8")
(doc / "document.json").write_text(json.dumps({"folders": [{"name": "manuscript", "path": str(linked_dir)}]}), encoding="utf-8")
elsewhere = T / "elsewhere"
elsewhere.mkdir()
(elsewhere / "notes.txt").write_text("private\n", encoding="utf-8")

fake = types.SimpleNamespace(session=types.SimpleNamespace(wiki=wiki), knowledge="auto")
fake._read_targets = types.MethodType(agents.ClaudeRuntime._read_targets, fake)
fake._readable_roots = types.MethodType(agents.ClaudeRuntime._readable_roots, fake)
fake._server_name = lambda: "safe-kb"
guard = types.MethodType(agents.ClaudeRuntime._guard, fake)


def verdict(tool: str, **args) -> str:
    import asyncio

    out = asyncio.run(guard({"tool_name": tool, "tool_input": args}, None, None))
    return (out.get("hookSpecificOutput") or {}).get("permissionDecision", "pass")


check(verdict("Read", file_path="wiki/page.md") == "pass" and verdict("Read", file_path=str(ROOT / "wiki" / "page.md")) == "pass",
      "a page of the wiki is read as before")
check(verdict("Read", file_path=str(linked_dir / "draft.txt")) == "pass" and verdict("Read", file_path=str(doc / "draft.html")) == "pass",
      "so are the documents and the folders linked to one")
check(verdict("Read", file_path=str(elsewhere / "notes.txt")) == "deny", "a file elsewhere on the computer is not, in any mode")
check(verdict("Read", file_path="../elsewhere/notes.txt") == "deny", "nor by climbing out of the wiki with '..'")
check(verdict("Read", file_path=str(KB / "openalex_key.txt")) == "deny" and verdict("Read", file_path=str(Path.home() / ".ssh" / "id_ed25519")) == "deny",
      "a key file and anything under ~/.ssh are refused")
(ROOT / "openrouter_key.txt").write_text("x\n", encoding="utf-8")
check(verdict("Read", file_path="openrouter_key.txt") == "deny", "a key file is refused even inside the wiki's folder")
check(verdict("Grep", pattern="x") == "pass" and verdict("Grep", pattern="x", path=str(elsewhere)) == "deny",
      "a search of the wiki passes; a search of another folder does not")
check(verdict("Glob", pattern="**/*.md") == "pass" and verdict("Glob", pattern=str(elsewhere).replace(os.sep, "/") + "/*.txt") == "deny",
      "a Glob whose pattern names another folder is refused")
fake.knowledge = "wiki"
check(verdict("Read", file_path=str(elsewhere / "notes.txt")) == "deny" and verdict("Read", file_path="wiki/page.md") == "pass",
      "the knowledge-mode rules still apply on top")

src = (SRC / "litwik" / "agents.py").read_text(encoding="utf-8")
check('setting_sources=[]' in src and 'setting_sources=["project"]' not in src,
      "the chat no longer loads the wiki folder's own Claude Code settings (chat-3)")
check("max_turns=CLAUDE_TURNS" in src and '"headers": {"X-Litwik": "1"}' in src,
      "the chat has a turn limit, and its MCP connection to the service carries the header")

# ---------------------------------------------------------------------------------------------------------------- 4
print("\n== 4. A model billed at a price nobody knows is not used (spend-1)")
from litwik import spend  # noqa: E402

meter = spend.Meter("safe", "test", "m", spend.Rate(basis="nobody lists it"))
check(meter.unpriced and meter.fits([100.0, 100.0]) == 0, "a run with an unpriced model fits nothing")
check("price_in_per_m" in spend.unpriced_text(spend.Rate(basis="nobody lists it")), "and the reason says how to set a price")
free = spend.Meter("safe", "test", "m", spend.FREE)
check(not free.unpriced and free.fits([1e9]) == 1, "a free model is not held back")
priced = spend.Meter("safe", "test", "m", spend.Rate(1.0, 1.0, False, "a list price"))
check(not priced.unpriced and priced.room is not None, "a priced model is held to the limit as before")

# ---------------------------------------------------------------------------------------------------------------- 5
print("\n== 5. Word files, supplements and an OpenAlex outage (parse-2, parse-4, parse-5, parse-7)")
from litwik import docxread  # noqa: E402

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def docx(body: str, extra: dict | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {W}><w:body>{body}</w:body></w:document>')
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


plain = '<w:p><w:r><w:t>Hello</w:t></w:r></w:p>'
check("Hello" in docxread.read(docx(plain))["html"], "an ordinary .docx still reads")
held = docxread.MAX_PART
docxread.MAX_PART = 200
try:
    docxread.read(docx(plain * 20))
    check(False, "a part that unpacks past the limit is refused")
except docxread.NotWord as exc:
    check("unpacks to" in str(exc), "a part that unpacks past the limit is refused, saying so")
finally:
    docxread.MAX_PART = held
held = docxread.MAX_UNPACKED
docxread.MAX_UNPACKED = 1000
try:
    docxread.read(docx(plain, {"word/media/big.bin": "0" * 5000}))
    check(False, "a file whose parts together unpack past the limit is refused")
except docxread.NotWord:
    check(True, "a file whose parts together unpack past the limit is refused")
finally:
    docxread.MAX_UNPACKED = held
link = '<w:p><w:fldSimple w:instr=\'HYPERLINK "javascript:alert(1)"\'><w:r><w:t>click</w:t></w:r></w:fldSimple></w:p>'
safe = '<w:p><w:fldSimple w:instr=\'HYPERLINK "https://doi.org/10.1/x"\'><w:r><w:t>doi</w:t></w:r></w:fldSimple></w:p>'
html_out = docxread.read(docx(link + safe))["html"]
check("javascript:" not in html_out and "https://doi.org/10.1/x" in html_out,
      "a Word link field to javascript: is dropped, and an https link kept")

from litwik import parse  # noqa: E402

held_run, held_tool = parse.subprocess.run, parse.pdftotext


def slow(*a, **k):
    raise subprocess.TimeoutExpired(cmd="pdftotext", timeout=k.get("timeout"))


parse.subprocess.run, parse.pdftotext = slow, (lambda: "pdftotext")
try:
    check(parse.supplement_text(T / "s.pdf") == "", "a supplement whose reader hangs is given up after a time limit")
finally:
    parse.subprocess.run, parse.pdftotext = held_run, held_tool

from litwik import discover  # noqa: E402

discover.KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
discover.KEY_FILE.write_text("SECRET-KEY-123\n", encoding="utf-8")
held_open, held_sleep = discover.urllib.request.urlopen, discover.time.sleep


def down(*a, **k):
    raise urllib.error.URLError("no route")


discover.urllib.request.urlopen, discover.time.sleep = down, (lambda s: None)
try:
    discover.get("/works", {"filter": "x"})
    check(False, "an OpenAlex outage stops the step")
except SystemExit as exc:
    check("SECRET-KEY-123" not in str(exc) and "api_key" not in str(exc) and "/works" in str(exc),
          "an OpenAlex outage stops the step with the route named, and no key in the message")
finally:
    discover.urllib.request.urlopen, discover.time.sleep = held_open, held_sleep

failed = [m for ok_, m in RESULTS if not ok_]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
for m in failed:
    print("  FAILED:", m)
sys.exit(1 if failed else 0)

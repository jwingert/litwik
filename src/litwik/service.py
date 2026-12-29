"""The local service: one process that keeps the models loaded and serves every wiki on this machine.

Usage:
  litwik service [--port 8765] [--only NAME ...] [--open] [--online] [--idle MINUTES] [--no-schedule]
  litwik open [--print] [--port 8765]     (the app in the browser, which is given the service's token: servicetoken.py)
  litwik stop [--force] [--port 8765]     (stop it: refused while work is running, unless --force; stop.py)
  litwik serve --release DIR --allow CIDR [--allow CIDR ...] [--host 0.0.0.0] [--port 8766]
                                          (a release to lab members: reads, search and MCP only; serve_main)

It serves, on this computer only (127.0.0.1):
  /api/...          JSON for the app: wikis, search, papers, passages, figures, wiki pages, citation checks,
                    and the included works beyond the ingested corpus (list, similar works, citation links)
  /api/agents, /api/agent/...   chat agents for the app: Claude (your own sign-in or API key), or an OpenAI-compatible endpoint
  /                 the app itself, when it has been built (install.app_dir: src/litwik/web, in the wheel)
  /mcp/<wiki>/      the wiki's MCP server over HTTP, the same tools `litwik server` gives over stdio
  /mcp/_chat/       the same tools for the app's Claude chats, answered from the wiki each chat is on (X-Litwik-Chat)

The wikis are the ones registered in ~/.litwik/wikis.toml, plus the one the command was started in. Models are
loaded once and shared by the wikis that use them; a search then costs the query alone, not a 13 s start.
Batch tools (build, discover, dedupe, facets) stay separate commands: they change one wiki and run to an end.
Each wiki's library is updated, and papers are read into its pages, at its set times while the service runs (schedule.py);
`--no-schedule` starts nothing.

Every request must show the service's token (servicetoken.py): other accounts on the same computer can reach
127.0.0.1 too. litwik's own clients send it as `Authorization: Bearer ...`; the browser is given it as a cookie by the
address `litwik open` opens. Requests are also refused unless they are addressed to this computer by a local name
(127.0.0.1, localhost) and, when a browser sends an Origin, that origin is local too. The service sends no cross-origin permission, so a web page
from elsewhere cannot read the corpus through the browser. A search model that is not in the cache yet is downloaded
when the service starts, with its progress in the app; once every model is there the model libraries make no outside
requests. `--online` keeps them asking (a model that is not pinned to a commit then gets its newest files).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import functools
import html
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from . import __version__, config, docxcopy, install, lookup, owntext, pdfs, runs, servicetoken

LOCAL_NAMES = ("127.0.0.1", "localhost", "[::1]")
DEFAULT_PORT = 8765
MODELS: dict[str, str] = {}  # model name -> "downloading ...", "loaded" (here; /api/health says "idle" while it is not in memory) or the error that stopped it
STAY_ONLINE = [False]  # `--online`: the model libraries may keep asking Hugging Face after the models are downloaded

# A request that changes something (any method but GET, HEAD and OPTIONS) must carry this header, or post JSON
# (application/json). The app and litwik's own clients do; a page on another site cannot, because a browser sends a
# header of its own choosing, or a JSON body, across sites only after asking the service first, and the service never
# says yes (it sends no CORS headers). (Litwik's MCP servers of sessions started before this rule post JSON without the
# header: refused, each would load the search models itself.) The MCP endpoint is also open to a client that names its
# MCP session (Mcp-Session-Id, as a client's closing DELETE does), which a browser cannot send across sites either.
REQUEST_HEADER = "X-Litwik"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
MAX_BODY = 200 * 1024 * 1024  # bytes: a larger request body is refused (the PDF hand-over holds to its own 150 MB)
DRAIN = 2 * 1024 * 1024       # bytes of a request's body left unread by its route that are read before the answer ends
DRAIN_S = 2.0                 # seconds waited for it in all (a client that stopped sending is not waited for)
# The referrer policy of every answer: the full address within the service, nothing to another site. ("no-referrer"
# would make Firefox send Origin: null on the app's own requests, which the request check refuses.)
REFERRER_POLICY = b"same-origin"
# What a browser cannot run, whatever the file holds. Anything else served under /api/ or /mcp/ (a document's files, a
# linked folder's, a figure: HTML, SVG, XML of any kind, script, or a type the system's registry made up) is kept from
# running (a sandbox), saved rather than shown when opened on its own, and, unless it is a picture, sent as plain bytes,
# so that it cannot be loaded as a script or a style sheet either (nosniff). A picture keeps its type: the app shows a
# document's SVG figures in <img>, where they cannot run.
PASSIVE_TYPES = frozenset({
    b"application/json", b"text/event-stream", b"text/plain", b"text/csv", b"text/tab-separated-values", b"text/markdown",
    b"application/pdf", b"application/octet-stream", b"application/zip", b"application/gzip", b"application/msword",
    b"application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    b"application/vnd.openxmlformats-officedocument.presentationml.presentation", b"application/vnd.ms-excel",
    b"multipart/byteranges",  # parts of a file asked for by ranges (a PDF in the reader): each part keeps its own type
    b"image/png", b"image/jpeg", b"image/gif", b"image/webp", b"image/avif", b"image/bmp", b"image/tiff",
    b"image/x-icon", b"image/vnd.microsoft.icon"})
FILE_POLICY = b"sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'; frame-ancestors 'none'"
_APP_POLICY: dict = {}


def served_wikis(only: list[str] | None = None, none_is_fine: bool = False) -> dict[str, config.Wiki]:
    """Registered wikis by name, plus the active one when it is not registered. With `none_is_fine`, a machine
    with no wiki yet gives {} (the service then offers to make the first one)."""
    wikis = {}
    for name, path in sorted(config.registry().items()):
        try:
            wikis[name] = config.load(config.find(str(path)))
        except SystemExit as exc:
            print(f"skipping wiki '{name}': {exc}", file=sys.stderr)
    with contextlib.suppress(SystemExit):
        here = config.active()
        if all(w.config_path != here.config_path for w in wikis.values()):
            wikis[here.name] = here
    if only:
        missing = [n for n in only if n not in wikis]
        if missing:
            raise SystemExit(f"no such wiki: {', '.join(missing)} (known: {', '.join(wikis) or 'none'})")
        wikis = {n: wikis[n] for n in only}
    if not wikis and not none_is_fine:
        raise SystemExit(f"no wiki to serve: make one with `litwik new`, register one under [wikis] in "
                         f"{config.home() / 'wikis.toml'}, or start the service inside a wiki folder")
    return wikis


def app_page(rel: str):
    """A file of the built app. Any path that is not a file in it gets index.html, so the app's own addresses reload."""
    from starlette.responses import FileResponse, PlainTextResponse

    app_dir = install.app_dir()
    if app_dir is not None:
        target = (app_dir / rel).resolve()
        if rel and target.is_file() and app_dir.resolve() in target.parents and target.name != "index.html":
            return FileResponse(target)
        return FileResponse(app_dir / "index.html", headers={"Cache-Control": "no-cache",
                                                             "Content-Security-Policy": app_policy(app_dir / "index.html")})
    return PlainTextResponse("The litwik service is running, but the app has not been built.\n"
                             "Build it with `npm ci` and `npm run build` in the repo's web/ folder (it is written to src/litwik/web).\n"
                             "The JSON routes are under /api/ (try /api/wikis).\n")


def app_policy(index: Path) -> str:
    """The Content-Security-Policy of the app's page. Its own scripts and the inline one that sets the theme before the
    first paint (allowed by its hash, read from the built page) run; pictures, fonts and requests stay on this service, so
    a picture in a chat answer or a wiki page cannot send anything to another site; no other site may frame it."""
    import base64
    import hashlib

    stamp = index.stat().st_mtime_ns
    if _APP_POLICY.get("stamp") != stamp:
        html = index.read_text(encoding="utf-8")
        inline = re.findall(r"<script\b(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script>", html, flags=re.S | re.I)
        hashes = "".join(f" 'sha256-{base64.b64encode(hashlib.sha256(s.encode('utf-8')).digest()).decode()}'" for s in inline)
        _APP_POLICY.update(stamp=stamp, value="; ".join([
            "default-src 'self'", f"script-src 'self'{hashes}", "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob:", "font-src 'self' data:", "connect-src 'self'", "media-src 'self' blob:",
            "object-src 'none'", "base-uri 'self'", "form-action 'self'", "frame-ancestors 'self'"]))
    return _APP_POLICY["value"]


def _fail(status: int, message: str):
    from starlette.responses import JSONResponse

    return JSONResponse({"error": message}, status_code=status)


async def _body_of(request) -> dict:
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001 - any unreadable body is the caller's error
        return {}
    return data if isinstance(data, dict) else {}


def chat_routes(chats, wikis: dict[str, config.Wiki], base: str = "/api/wikis/{wiki}") -> list:
    """The chat agents' routes on `chats` (agents.Sessions): the agents, a wiki's past chats, and a chat's open, turn, permission, stop, wiki
    and close, and a Claude Code chat's Remote Control and events. A chat is on a wiki of `wikis` or on a lab server
    wiki (config.remotes()), whose pages are mirrored first; so the first-run service, with no wiki of this computer,
    has them too."""
    from starlette.responses import JSONResponse, StreamingResponse
    from starlette.routing import Route

    from . import agents as agent_mod
    from . import chatlog
    from . import remote as remote_mod

    fail, body_of = _fail, _body_of

    def place_of(name: str) -> chatlog.Place | None:
        """Where the past chats of a wiki are kept (no request to a lab server); None for a name that is no wiki's."""
        if name in wikis:
            return chatlog.Place(wikis[name].root)
        record = config.remotes().get(name)
        return chatlog.Place(None, name, record["url"], record["wiki"]) if record else None

    async def agent_list(request):
        from starlette.concurrency import run_in_threadpool

        return JSONResponse(await run_in_threadpool(agent_mod.describe))  # may probe local model servers

    async def agent_open(request):
        from starlette.concurrency import run_in_threadpool

        data = await body_of(request)
        name = request.path_params["wiki"]
        resume = data.get("resume", "")
        if not isinstance(resume, str):
            return fail(400, "resume is the id of a past chat")
        if resume:
            return await agent_reopen(name, resume, data)
        try:
            # a lab server wiki: its pages are mirrored first, away from the event loop (it waits on the server)
            context = await run_in_threadpool(remote_mod.mirror, name) if name not in wikis and name in config.remotes() else None
            session = chats.open(name, str(data.get("agent", "claude")), str(data.get("model", "")),
                                 str(data.get("mode", "read")), remote=context)
        except KeyError as exc:
            return fail(404, str(exc).strip("'\""))
        except ValueError as exc:
            return fail(400, str(exc))
        return JSONResponse(session.info())

    async def agent_reopen(name: str, chat_id: str, data: dict):
        """Go on with a past chat of the wiki in a new session: info() and the chat's "events" so far. A session that
        has the chat is closed first, so the chat never has two; while it answers, the request is refused (409)."""
        from starlette.concurrency import run_in_threadpool

        place = place_of(name)
        if place is None:
            return fail(404, f"no wiki '{name}'")
        past = await run_in_threadpool(chatlog.read, place, chat_id)
        if past is None:
            return fail(404, "no such past chat")
        context, handed = None, False
        try:
            if place.root is None:
                context = await run_in_threadpool(remote_mod.mirror, name)
            agent, model = str(data.get("agent", "claude")), str(data.get("model", ""))
            async with chats.reopening:
                chats.agent_for(past, agent, model)  # refused before anything is closed
                if why := await chats.release(chat_id):
                    return fail(409, why)
                past = await run_in_threadpool(chatlog.read, place, chat_id)  # with what the closed session said last
                if past is None:
                    return fail(404, "no such past chat")
                handed = True  # chats.open lets the mirror folder go itself when it fails
                session = chats.open(name, agent, model, str(data.get("mode", "read")), remote=context, past=past)
        except KeyError as exc:
            return fail(404, str(exc).strip("'\""))
        except ValueError as exc:
            return fail(400, str(exc))
        finally:
            if context is not None and not handed:
                remote_mod.let_go(context.pages)
        changed = context is not None and past.release not in ("", context.release)
        return JSONResponse(session.info() | {
            "events": [*past.events, *([{"type": "note", "text": "Pages updated since this chat"}] if changed else [])]})

    async def agent_chats(request):
        """The past chats begun on the wiki, newest first, each with the open session that has it ("" for none)."""
        from starlette.concurrency import run_in_threadpool

        name = request.path_params["wiki"]
        place = place_of(name)
        if place is None:
            return fail(404, f"no wiki '{name}'")
        listed, specs = await run_in_threadpool(chatlog.chats, place), agent_mod.agents()
        return JSONResponse({"chats": [
            {**chat, "label": specs.get(chat["agent"], {}).get("label", chat["agent"]),
             "session": held.id if (held := chats.holding(chat["id"])) else ""} for chat in listed]})

    def chat_of(request):
        return chats.sessions.get(request.path_params["session"])

    async def agent_turn(request):
        """Send one message; the answer streams back as server-sent events, one JSON event per `data:` line."""
        data = await body_of(request)
        try:  # the pictures sent with the message (a pasted screenshot) are checked first, whatever chat they are for
            images = agent_mod.images_of(data.get("images"))
        except ValueError as exc:
            return fail(400, str(exc))
        session = chat_of(request)
        if session is None:
            return fail(404, "no such chat (chats end when the service restarts)")
        if session.remote is not None and images:
            return fail(400, "images are not sent to a lab server wiki's chat")
        text = str(data.get("text", "")).strip()
        if not text and not images:  # a message may be pictures alone
            return fail(400, 'send JSON with "text"')
        knowledge = data.get("knowledge", "auto")  # which knowledge system this message is put to
        if knowledge not in agent_mod.KNOWLEDGE:
            return fail(400, f"knowledge is one of {', '.join(agent_mod.KNOWLEDGE)}")
        mode = data.get("mode")  # optional: whether the chat may change things, from this message on
        if mode not in (None, *agent_mod.MODES):
            return fail(400, f"mode is one of {', '.join(agent_mod.MODES)}")
        effort = data.get("effort")  # optional: a Claude chat's effort level from this message on ("" the default)
        if effort not in (None, "", *agent_mod.EFFORTS):
            return fail(400, f"effort is one of {', '.join(agent_mod.EFFORTS)}, or empty")

        async def stream():
            try:
                async for event in session.turn(text, knowledge, mode, effort, images=images):
                    yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
            except asyncio.CancelledError:  # the reader went away: stop the agent too
                await session.stop()
                raise

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    async def agent_permission(request):
        session = chat_of(request)
        data = await body_of(request)
        answers = data.get("answers")  # the person's answers to the agent's questions; else yes or no to a change
        given = answers if isinstance(answers, dict) else bool(data.get("allow"))
        if session is None or not session.answer(str(data.get("request_id", "")), given):
            return fail(404, "no such request waiting for an answer")
        return JSONResponse({"ok": True})

    async def agent_stop(request):
        session = chat_of(request)
        if session is None:
            return fail(404, "no such chat")
        await session.stop()
        return JSONResponse({"ok": True})

    async def agent_wiki(request):
        """Change the wiki a chat reads and cites from; the conversation and its documents stay. While the chat answers,
        the change waits for the answer to end ("pending": true)."""
        session = chat_of(request)
        if session is None:
            return fail(404, "no such chat (chats end when the service restarts)")
        data = await body_of(request)
        try:
            return JSONResponse(session.switch(data.get("wiki")))
        except KeyError as exc:
            return fail(404, str(exc.args[0]) if exc.args else str(exc))
        except ValueError as exc:  # a chat on a lab server wiki stays on it
            return fail(409, str(exc))

    async def agent_remote(request):
        """Turn Remote Control on for a Claude Code chat, under a name ({"on": true, "name": ...}), or off
        ({"on": false}): the chat then shows in the Claude apps, and turns sent there run in it ({"url": its link})."""
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001 - an unreadable body is the caller's error
            data = None
        if not isinstance(data, dict):
            return fail(400, "send a JSON object with on and name")
        session = chat_of(request)
        if session is None:
            return fail(404, "no such chat (chats end when the service restarts)")
        try:
            return JSONResponse(await session.remote_control(data.get("on"), data.get("name", "")))
        except ValueError as exc:
            return fail(400, str(exc))
        except Exception as exc:  # noqa: BLE001 - Claude Code did not do it (it was closed: agents.ClaudeRuntime.remote_control)
            return fail(502, f"{type(exc).__name__}: {exc}"[:300])

    async def agent_events(request):
        """The chat's events outside the tab's own turns, as server-sent events while the chat is open: its state, then
        Remote Control's link and each turn sent from another device (agents.Session.watch). `?after=<n>`: also the
        events numbered above n, the last one the tab showed."""
        session = chat_of(request)
        if session is None:
            return fail(404, "no such chat (chats end when the service restarts)")
        given = request.query_params.get("after")
        if given is not None and not (given.isascii() and given.isdigit()):
            return fail(400, "'after' must be a whole number")
        after = None if given is None else int(given)

        async def stream():
            async for event in session.watch(after):
                yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    async def agent_close(request):
        return JSONResponse({"ok": True}) if await chats.close(request.path_params["session"]) else fail(404, "no such chat")

    return [
        Route("/api/agents", agent_list),
        Route(f"{base}/agent/chats", agent_chats),
        Route(f"{base}/agent/sessions", agent_open, methods=["POST"]),
        Route("/api/agent/sessions/{session}/turn", agent_turn, methods=["POST"]),
        Route("/api/agent/sessions/{session}/permission", agent_permission, methods=["POST"]),
        Route("/api/agent/sessions/{session}/stop", agent_stop, methods=["POST"]),
        Route("/api/agent/sessions/{session}/wiki", agent_wiki, methods=["POST"]),
        Route("/api/agent/sessions/{session}/remote", agent_remote, methods=["POST"]),
        Route("/api/agent/sessions/{session}/events", agent_events),
        Route("/api/agent/sessions/{session}", agent_close, methods=["DELETE"]),
    ]


def connection_routes_for(wikis: dict[str, config.Wiki]) -> list:
    """The routes on this computer's connections (connections.py), with or without a wiki of this computer."""
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    from . import builder as builder_mod
    from . import connections as connections_mod

    fail, body_of = _fail, _body_of

    def connection_route(work, *, body: bool = False):
        """A route on this computer's connections (connections.py). `work(request, data, wiki)` runs in a worker thread.
        The wiki named by ?wiki= goes along for its own key files and numbers; without one, the first wiki served, and
        with no wiki of this computer at all (a member reading lab server wikis only), None: the agents' keys only."""
        async def endpoint(request):
            from starlette.concurrency import run_in_threadpool

            wiki = wikis.get(request.query_params.get("wiki", "")) or next(iter(wikis.values()), None)
            data = await body_of(request) if body else {}
            try:
                return JSONResponse(await run_in_threadpool(work, request, data, wiki))
            except builder_mod.BuilderError as exc:
                return fail(exc.status, str(exc))
        return endpoint

    def connection_save(request, data, wiki):
        connections_mod.save_endpoint(request.path_params["id"], {k: data[k] for k in ("label", "base_url", "model", "needs_key") if k in data})
        return connections_mod.listing(wiki)

    def connection_remove(request, data, wiki):
        connections_mod.remove_endpoint(request.path_params["id"])
        return connections_mod.listing(wiki)

    def connection_key(request, data, wiki):
        # the key arrives in the body and goes straight to its file: it is not logged, echoed or kept in memory
        return connections_mod.save_key(wiki, request.path_params["id"], str(data.get("key", "")), str(data.get("where", "shared")))

    def connection_models(request, data, wiki):
        q = request.query_params
        return connections_mod.catalogue(wiki, request.path_params["id"], q.get("use", "chat"), q.get("q", ""))

    return [
        Route("/api/connections", connection_route(lambda request, data, wiki: connections_mod.listing(wiki))),
        Route("/api/connections/{id}", connection_route(connection_save, body=True), methods=["PUT"]),
        Route("/api/connections/{id}", connection_route(connection_remove), methods=["DELETE"]),
        Route("/api/connections/{id}/key", connection_route(connection_key, body=True), methods=["PUT"]),
        Route("/api/connections/{id}/check", connection_route(lambda request, data, wiki: connections_mod.check(wiki, request.path_params["id"])),
              methods=["POST"]),
        Route("/api/connections/{id}/models", connection_route(connection_models)),
    ]


def number(request, name: str, default: int, low: int, high: int) -> int:
    """The query parameter `name` as an int held to [low, high]; `default` when it is missing or not a number."""
    try:
        return max(low, min(high, int(request.query_params.get(name, default))))
    except ValueError:
        return default


_LAB_DOCUMENTS: dict[tuple[str, str, str, str], object] = {}  # (alias, url, wiki, documents folder) -> LabDocuments


def lab_documents(alias: str, wikis):
    """The member's documents on the lab server wiki `alias` (labdocs.LabDocuments), or None when `alias` is not a lab
    server wiki of `litwik connect`. One is kept per alias, server url, server wiki and documents folder, so an alias
    connected again or a new documents folder gets a new one. `wikis` are the local wikis its citations may come from."""
    record = config.remotes().get(alias)
    if record is None:
        return None
    from . import labdocs, remote

    key = (alias, record["url"], record["wiki"], str(config.documents_root()))
    found = _LAB_DOCUMENTS.get(key)
    if found is None:  # (two threads may each make one: it keeps no state of a call, so either serves)
        found = _LAB_DOCUMENTS.setdefault(key, labdocs.LabDocuments(remote.context_of(alias), wikis))
    return found


def document_routes_for(lookup, fail, body_of, folder_changed) -> list:
    """The writer's routes: a wiki's documents and their review rounds, and PUT /api/documents/folder.
    `lookup(name)` gives the Documents of the wiki `name` (a wiki of this computer, or a lab server wiki's
    labdocs.LabDocuments), or None: the route then answers 404. `folder_changed()` runs after the documents folder is
    set and gives the names of the wikis that kept their old settings (create_app passes its reload_all)."""
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import FileResponse, JSONResponse, Response
    from starlette.routing import Route

    base = "/api/wikis/{wiki}"

    def document_route(work, *, body: bool = False):
        """A route on one wiki's documents. `work(documents, request, data)` runs in a worker thread, since saving,
        looking a DOI up, checking and exporting all take time; a DocumentError becomes its status and message."""
        async def endpoint(request):
            # (imported here: documents.py reads the active wiki when imported, and the first-run service has none)
            from .documents import DocumentError

            name = request.path_params["wiki"]
            d = await run_in_threadpool(lookup, name)
            if d is None:
                return fail(404, f"no wiki '{name}'")
            data = await body_of(request) if body else {}
            try:
                result = await run_in_threadpool(work, d, request, data)
            except DocumentError as exc:
                return fail(exc.status, str(exc))
            return result if isinstance(result, Response) else JSONResponse(result)
        return endpoint

    async def documents_folder(request):
        """PUT /api/documents/folder {"dir": ...}: set the one documents folder (settings.toml), then serve every wiki
        as it now reads. A refusal writes nothing."""
        data = await body_of(request)
        if not isinstance(data.get("dir"), str):
            return fail(400, "dir is a string: a full path, or empty for the default")
        try:
            await run_in_threadpool(config.set_documents_root, data["dir"])
        except config.ConfigError as exc:
            return fail(400, str(exc))
        names = await run_in_threadpool(folder_changed)
        return JSONResponse({"folder": str(config.documents_root()), "not_reloaded": names})

    def doc_id(request) -> str:
        return request.path_params["doc"]

    def document_file(d, request, data):
        path = d.file(doc_id(request), request.query_params.get("path", ""))
        if not request.query_params.get("download"):
            return FileResponse(path)
        # "as" names the download: a round's file is sent.docx on disk, and <document>-round-2.docx for whoever receives it
        name = re.sub(r"[^\w .()-]", "_", Path(request.query_params.get("as", "")).name).strip(" .")
        return FileResponse(path, filename=name if name.lower().endswith(path.suffix.lower()) and len(name) > len(path.suffix) else path.name)

    def document_figure(d, request, data):
        import base64
        import binascii

        from .documents import DocumentError

        try:
            raw = base64.b64decode(data.get("data", ""), validate=True) if data.get("data") else b""
        except (binascii.Error, ValueError):
            raise DocumentError("the uploaded figure is not valid base64")
        return d.add_figure(doc_id(request), figure_id=str(data.get("figure", "")), name=str(data.get("name", "")), data=raw,
                            linked_file=str(data.get("linked", "")))

    def document_linked_file(d, request, data):
        """One file of a linked folder: a picture (no larger than `side` when given), or with text=1 the start of its text."""
        file = request.query_params.get("file", "")
        if request.query_params.get("text"):
            return d.linked_read(doc_id(request), file, number(request, "start", 0, 0, 10**9), 6000)
        shown, media = d.linked_picture(doc_id(request), file, number(request, "side", 0, 0, 4000))
        return Response(shown, media_type=media) if isinstance(shown, bytes) else FileResponse(shown, media_type=media)

    def document_export(d, request, data):
        result = d.export(doc_id(request), str(data.get("format", "docx")))
        return {"name": result["name"], "warnings": result["warnings"], "path": result["file"],
                "url": f"/api/wikis/{request.path_params['wiki']}/documents/{doc_id(request)}/file?path=exports/{result['name']}&download=1"}

    def document_returned(d, request, data):
        import base64
        import binascii

        from .documents import DocumentError

        try:
            raw = base64.b64decode(data.get("data", ""), validate=True)
        except (binascii.Error, ValueError):
            raise DocumentError("the returned file is not valid base64")
        # with no round in the address, the copy is filed under the round it was made from
        return d.receive(doc_id(request), int(request.path_params.get("round", 0)), str(data.get("name", "")), raw)

    def document_import(d, request, data):
        import base64
        import binascii

        from .documents import DocumentError

        try:
            raw = base64.b64decode(data.get("data", ""), validate=True)
        except (binascii.Error, ValueError):
            raise DocumentError("the uploaded file is not valid base64")
        return d.import_word(str(data.get("name", "")), raw)

    def document_send(d, request, data):
        sent = d.send(doc_id(request), str(data.get("note", "")), bool(data.get("tracked")))
        return sent | {"url": f"/api/wikis/{request.path_params['wiki']}/documents/{doc_id(request)}/file?path={sent['file']}&download=1"
                              f"&as={doc_id(request)}-round-{sent['n']}.docx"}

    review_routes = [
        Route(f"{base}/documents/{{doc}}/reviews", document_route(lambda d, r, data: d.rounds(doc_id(r)))),
        Route(f"{base}/documents/{{doc}}/reviews", document_route(document_send, body=True), methods=["POST"]),
        Route(f"{base}/documents/{{doc}}/reviews/returned", document_route(document_returned, body=True), methods=["POST"]),
        # the share copy of each round: every changed snapshot of share/<doc>-round-N.docx is taken in once
        Route(f"{base}/documents/{{doc}}/reviews/shared", document_route(lambda d, r, data: d.check_shared(doc_id(r)), body=True), methods=["POST"]),
        Route(f"{base}/documents/{{doc}}/reviews/{{round:int}}", document_route(lambda d, r, data: d.review_state(doc_id(r), r.path_params["round"]))),
        Route(f"{base}/documents/{{doc}}/reviews/{{round:int}}/marks", document_route(
            lambda d, r, data: d.marks(doc_id(r), r.path_params["round"], number(r, "returned", 0, 0, 10**6)))),
        Route(f"{base}/documents/{{doc}}/reviews/{{round:int}}/returned", document_route(document_returned, body=True), methods=["POST"]),
        Route(f"{base}/documents/{{doc}}/reviews/{{round:int}}/decide", document_route(
            lambda d, r, data: d.decide(doc_id(r), r.path_params["round"], int(data.get("returned", 0)), str(data.get("item", "")),
                                        str(data.get("decision", ""))), body=True), methods=["POST"]),
    ]

    document_routes = [
        Route("/api/documents/folder", documents_folder, methods=["PUT"]),
        Route(f"{base}/documents", document_route(lambda d, r, data: {"folder": str(d.root), "documents": d.listing()})),
        Route(f"{base}/documents", document_route(lambda d, r, data: d.create(str(data.get("title", ""))), body=True), methods=["POST"]),
        Route(f"{base}/documents/import", document_route(document_import, body=True), methods=["POST"]),
        Route(f"{base}/documents/{{doc}}", document_route(lambda d, r, data: d.get(doc_id(r)))),
        Route(f"{base}/documents/{{doc}}", document_route(
            lambda d, r, data: d.save(doc_id(r), None if data.get("html") is None else str(data["html"]), data.get("stamp"), data.get("title"),
                                      data.get("style"), data.get("page") if isinstance(data.get("page"), dict) else None,
                                      data.get("folders") if isinstance(data.get("folders"), list) else None, data.get("docx_copy")),
            body=True), methods=["PUT"]),
        # the folders linked to a document: their files, one file's text or picture, and the system's dialog to choose one
        Route(f"{base}/documents/{{doc}}/linked", document_route(
            lambda d, r, data: d.linked_files(doc_id(r), r.query_params.get("folder", ""), r.query_params.get("contains", "")))),
        Route(f"{base}/documents/{{doc}}/linked/file", document_route(document_linked_file)),
        Route(f"{base}/documents/{{doc}}/cite", document_route(
            lambda d, r, data: d.cite(doc_id(r), str(data.get("citekey", "")), str(data.get("work", "")), str(data.get("doi", ""))),
            body=True), methods=["POST"]),
        # how the citations and the reference list read in the document's citation style, for the editor to show
        Route(f"{base}/documents/{{doc}}/citations", document_route(
            lambda d, r, data: d.citation_preview(doc_id(r), data.get("citations")), body=True), methods=["POST"]),
        Route(f"{base}/documents/{{doc}}/figures", document_route(document_figure, body=True), methods=["POST"]),
        Route(f"{base}/documents/{{doc}}/check", document_route(
            lambda d, r, data: d.check(doc_id(r), data.get("blocks"), str(data.get("text", ""))), body=True), methods=["POST"]),
        Route(f"{base}/documents/{{doc}}/export", document_route(document_export, body=True), methods=["POST"]),
        Route(f"{base}/documents/{{doc}}/file", document_route(document_file)),
        Route(f"{base}/documents/{{doc}}/support", document_route(lambda d, r, data: d.support(doc_id(r), str(data.get("claim", ""))), body=True),
              methods=["POST"]),
        Route(f"{base}/documents/{{doc}}/outline", document_route(lambda d, r, data: d.outline(doc_id(r)))),
        Route(f"{base}/documents/{{doc}}/edit", document_route(lambda d, r, data: d.edit(doc_id(r), data.get("operations"), "edit"), body=True),
              methods=["POST"]),
        Route(f"{base}/documents/{{doc}}/history", document_route(lambda d, r, data: d.history(doc_id(r)))),
        Route(f"{base}/documents/{{doc}}/history/restore", document_route(lambda d, r, data: d.restore(doc_id(r), str(data.get("name", ""))), body=True),
              methods=["POST"]),
    ]
    return [*document_routes, *review_routes]


class FirstRun:
    """The service on a machine that has no wiki yet: the app's pages, and the routes that make or register the
    first wiki, and what needs no wiki of this computer: the connections and the chats on lab server wikis (a member
    who only reads them never makes a wiki). Everything else in the service is built around a wiki (the query code
    reads one when it is imported), so the whole service is made when the first wiki exists, and takes every request
    from then on. No restart is needed, and the new wiki's tools for agents (MCP) are there from the start; the chats
    held here end then (the app opens a new one)."""

    def __init__(self, port: int = DEFAULT_PORT, file_inbox: bool = False, scheduler: bool = False):
        self.port, self.file_inbox, self.scheduler = port, file_inbox, scheduler
        self.full = None  # the whole service, once a wiki exists
        self._held: asyncio.Task | None = None
        self._stop: asyncio.Event | None = None
        self._making = asyncio.Lock()
        from . import agents as agent_mod

        self.chats = agent_mod.Sessions({}, f"http://127.0.0.1:{port}")  # chats on lab server wikis only
        self.setup = self._setup_app()

    def _setup_app(self):
        from starlette.applications import Starlette
        from starlette.concurrency import run_in_threadpool
        from starlette.responses import JSONResponse
        from starlette.routing import Route

        from . import builder as builder_mod
        from . import remote as remote_mod

        def fail(status: int, message: str):
            return JSONResponse({"error": message}, status_code=status)

        async def body_of(request) -> dict:
            try:
                data = await request.json()
            except Exception:  # noqa: BLE001 - any unreadable body is the caller's error
                return {}
            return data if isinstance(data, dict) else {}

        def health(request):
            return JSONResponse({"status": "ok", "version": __version__, "models": {}, "wikis": [], "first_run": True})

        async def stop_first(request):
            stop_soon()
            return JSONResponse({"ok": True, "stopped": []})

        async def listed(request):  # no local wiki yet: the lab server wikis this member is connected to (remote.py)
            return JSONResponse(await remote_mod.entries())

        def wiki_list(request):
            return JSONResponse({"wikis": builder_mod.overview({}), "registry": str(config.home() / "wikis.toml"),
                                 "default_kb": str(config.home() / "kb"), "default_root": str(builder_mod.default_root())})

        def first(make):
            """Make or register the first wiki, then hand the service over to it."""
            async def endpoint(request):
                data = await body_of(request)
                async with self._making:
                    if self.full is not None:  # two requests at once: the second goes to the whole service
                        return fail(409, "a wiki was made a moment ago: reload the page")
                    try:
                        wiki, name = await run_in_threadpool(make, data)
                        await self.take_over(name, wiki)
                    except builder_mod.BuilderError as exc:
                        return fail(exc.status, str(exc))
                return JSONResponse(builder_mod.describe(wiki) | {"name": name, "registered": True, "served": True, "note": ""})
            return endpoint

        def create(data: dict):
            wiki = builder_mod.create(str(data.get("name", "")), str(data.get("title", "")), str(data.get("folder", "")),
                                      str(data.get("topic", "")), str(data.get("kb_dir", "")),
                                      wiki_layer=data.get("wiki_layer") is not False, brief=str(data.get("brief", "")))
            return wiki, wiki.name

        def register(data: dict):
            wiki = builder_mod.register(str(data.get("path", "")), str(data.get("name", "")))
            name = next((n for n, path in config.registry().items() if config._config_file(path) == wiki.config_path), wiki.name)
            return wiki, name

        async def choose_folder(request):
            from . import linked

            data = await body_of(request)
            try:
                return JSONResponse({"path": await run_in_threadpool(linked.choose_folder, str(data.get("start", "")))})
            except linked.LinkError as exc:
                return fail(501, str(exc))

        return Starlette(routes=[
            Route("/api/health", health),
            Route("/api/wikis", listed),
            Route("/api/builder/wikis", wiki_list),
            Route("/api/builder/wikis", first(create), methods=["POST"]),
            Route("/api/builder/wikis/register", first(register), methods=["POST"]),
            Route("/api/choose-folder", choose_folder, methods=["POST"]),
            Route("/api/service/stop", stop_first, methods=["POST"]),
            *connection_routes_for({}),
            *chat_routes(self.chats, {}),
            # a member who writes on a lab server wiki before making a wiki of this computer
            *document_routes_for(lambda name: lab_documents(name, {}), fail, body_of, lambda: []),
            Route("/api/{rest:path}", lambda request: fail(404, "this machine has no wiki yet: make the first one in the app")),
            Route("/{path:path}", lambda request: app_page(request.path_params.get("path", ""))),
        ])

    async def take_over(self, name: str, wiki: config.Wiki) -> None:
        """Build the whole service around the first wiki and start it (its lifespan runs in a task of its own, since
        what it opens must be closed by the task that opened it)."""
        from starlette.concurrency import run_in_threadpool

        full = await run_in_threadpool(create_app, {name: wiki}, self.port, self.file_inbox, docx_copies=True, scheduler=self.scheduler)
        inner = full.app.app  # create_app's wrapping, outside in: LocalOnly → remote.Relay → Starlette
        started, self._stop = asyncio.Event(), asyncio.Event()

        async def hold() -> None:
            async with inner.router.lifespan_context(inner):
                started.set()
                await self._stop.wait()

        self._held = asyncio.create_task(hold())
        waiting = asyncio.create_task(started.wait())
        await asyncio.wait({self._held, waiting}, return_when=asyncio.FIRST_COMPLETED)
        if self._held.done():  # it failed to start
            waiting.cancel()
            self._held.result()
        self.full = full
        await self.chats.close_all()  # (a chat held here would not be found by the whole service)
        print(f"litwik service: now serving '{name}'  (MCP: http://127.0.0.1:{self.port}/mcp/{name}/)", flush=True)

    async def close(self) -> None:
        await self.chats.close_all()
        if self._held is not None and self._stop is not None:
            self._stop.set()
            with contextlib.suppress(Exception):
                await self._held

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await self.close()
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        elif self.full is not None:
            await self.full(scope, receive, send)
        else:
            await self.setup(scope, receive, send)


def _host_name(value: str) -> str:
    value = value.strip().lower()
    if "://" in value:
        value = value.split("://", 1)[1]
    value = value.split("/", 1)[0]
    if value.startswith("["):
        return value[: value.index("]") + 1] if "]" in value else value
    return value.rsplit(":", 1)[0] if ":" in value else value


def refusal(scope: dict, headers: dict[str, str]) -> tuple[int, str]:
    """Why LocalOnly refuses a request, as (status, message); (0, "") when it may pass.
    - It must be addressed to this computer by a local name (which also stops a site that rebinds its own name here).
    - A browser's Origin, when there is one, must be local: not another site and not "null" (what a sandboxed frame, a
      page opened from a file or a redirect across sites sends). The one exception is litwik's own browser extension,
      matched exactly, on the two routes it uses to hand over a PDF (pdfs.extension_may).
    - The routes under /api/ and /mcp/ answer only requests a browser marks as the app's own or as typed in
      (Sec-Fetch-Site same-origin or none; other clients send none): a picture, a link or a no-cors fetch on another
      page, even one served from this computer on another port, sends no Origin, but could start work here. The
      app's own pages stay open to links from anywhere.
    - A request that changes something must carry REQUEST_HEADER or post JSON (or, on the MCP endpoint, name its MCP
      session), so a page on another site cannot make the service act without being able to read the answer either.
    - Its body may not be larger than MAX_BODY, and must say its length: a chunked body is not taken, with or
      without a Content-Length beside it (the chunks would win, and could run past the limit)."""
    origin, path = headers.get("origin"), scope.get("path", "")
    extension = bool(origin) and scope["type"] == "http" and pdfs.extension_may(path, origin)
    if _host_name(headers.get("host", "")) not in LOCAL_NAMES:
        return 403, "this service answers local requests only"
    if origin and not extension and (origin.strip().lower() == "null" or _host_name(origin) not in LOCAL_NAMES):
        return 403, "this service answers local requests only"
    if (headers.get("sec-fetch-site", "").strip().lower() not in ("", "same-origin", "none") and not extension
            and path.startswith(("/api/", "/mcp/"))):
        return 403, "this service answers local requests only"
    if scope["type"] != "http" or scope.get("method", "GET").upper() in SAFE_METHODS:
        return 0, ""
    json_body = headers.get("content-type", "").split(";")[0].strip().lower() == "application/json"
    mcp_session = path.startswith("/mcp/") and "mcp-session-id" in headers
    if REQUEST_HEADER.lower() not in headers and not json_body and not mcp_session and not extension:
        return 403, (f"a request that changes something must come from the litwik app or its tools: send the "
                     f"{REQUEST_HEADER} header (any value)")
    length = headers.get("content-length", "").strip()
    if length.isdigit() and int(length) > MAX_BODY:
        return 413, f"the request is larger than this service takes ({MAX_BODY // (1024 * 1024)} MB)"
    if "transfer-encoding" in headers:
        return 411, "send the request's body with its length (Content-Length) only: a chunked body is not taken"
    return 0, ""


def secured(send, path: str):
    """Add the headers every answer carries: no guessing of content types, no framing by other sites, no referrer sent
    to another site. A file served under /api/ or /mcp/ whose type is not one a browser cannot run (PASSIVE_TYPES) is
    kept from running, saved rather than shown when opened on its own, and sent as plain bytes unless it is a picture;
    what already set its own policy keeps it."""
    api = path.startswith(("/api/", "/mcp/"))

    async def wrapped(message):
        if message["type"] == "http.response.start":
            headers = [(k.lower(), v) for k, v in message.get("headers", [])]
            names = {k for k, _ in headers}

            def add(name: bytes, value: bytes) -> None:
                if name not in names:
                    headers.append((name, value))
                    names.add(name)

            add(b"x-content-type-options", b"nosniff")
            add(b"x-frame-options", b"SAMEORIGIN")
            add(b"referrer-policy", REFERRER_POLICY)
            kind = next((v for k, v in headers if k == b"content-type"), b"").split(b";")[0].strip().lower()
            passive = kind in PASSIVE_TYPES or kind.startswith((b"audio/", b"video/"))
            if api and not passive and message.get("status", 200) < 300:
                add(b"content-security-policy", FILE_POLICY)
                if kind and not kind.startswith(b"image/"):
                    headers = [(k, b"application/octet-stream" if k == b"content-type" else v) for k, v in headers]
                shown = next((v for k, v in headers if k == b"content-disposition"), None)
                if shown is None:
                    add(b"content-disposition", b"attachment")
                elif not shown.strip().lower().startswith(b"attachment"):  # "inline; filename=..." keeps its name
                    rest = shown.split(b";", 1)[1] if b";" in shown else b""
                    saved = (b"attachment;" + rest) if rest else b"attachment"
                    headers = [(k, saved if k == b"content-disposition" else v) for k, v in headers]
            elif api:
                add(b"content-security-policy", b"frame-ancestors 'self'")
            message = {**message, "headers": headers}
        await send(message)
    return wrapped


UNAUTHORIZED = ("this litwik service answers its owner only. Open the app with `litwik open` on the computer the service "
                "runs on (for a browser on another computer, through an SSH tunnel: `litwik open --print`, then change the "
                "port in the address to your end of the tunnel), at the 127.0.0.1 address it gives: a browser keeps the "
                "cookie for that name only, not for localhost. A program sends the token kept in litwik's folder "
                f"({servicetoken.FILE_NAME}) as the header Authorization: Bearer <token>.")


def entry(scope: dict, port: int, token: str) -> tuple[int, list, bytes] | None:
    """The browser's way in: a GET of one of the app's addresses carrying ?token=. With the right token the answer sets
    the cookie named after the service's port and sends the browser on (a page that moves it at once; X-Litwik-Next
    names where) to the same address without the token, so that it leaves the address bar and the history; with a wrong one, 401. None for any other request. Only the app's
    own addresses take it: nothing under /api/ or /mcp/ is ever let through by a token in its address."""
    path = scope.get("path", "")
    if scope["type"] != "http" or scope.get("method", "GET").upper() not in ("GET", "HEAD") or path.startswith(("/api/", "/mcp/")):
        return None
    query = scope.get("query_string", b"").decode("latin-1")
    given = [v for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True) if k == servicetoken.ENTRY_PARAM]
    if not given:
        return None
    if not any(servicetoken.matches(v, token) for v in given):
        return 401, [(b"content-type", b"text/plain; charset=utf-8")], ("Wrong or old token. " + UNAUTHORIZED + "\n").encode()
    raw = (scope.get("raw_path") or path.encode("utf-8")).decode("latin-1").split("?", 1)[0]
    where = servicetoken.without_token(raw, query)
    # A page that sends the browser on, not a redirect: a SameSite=Strict cookie is not sent on a redirect whose chain
    # began on another site, and Linux's way in begins on a file:// page (servicetoken.handoff). The page's own move
    # begins on this service, so the cookie goes with it.
    target = html.escape(where, quote=True)
    body = (f'<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url={target}">'
            f'<title>litwik</title><p>Opening litwik&hellip; <a href="{target}">continue</a></p>\n').encode("utf-8")
    return 200, [(b"set-cookie", servicetoken.set_cookie(port, token).encode("latin-1")), (b"x-litwik-next", where.encode("latin-1")),
                 (b"cache-control", b"no-store"), (b"referrer-policy", b"no-referrer"),
                 (b"content-security-policy", b"default-src 'none'"),
                 (b"content-type", b"text/html; charset=utf-8")], body


def shown(scope: dict, port: int, token: str) -> tuple[int, list, bytes] | None:
    """The service's proof that it holds the token (servicetoken.proof), answered to a GET of PROOF_PATH?nonce= without
    the token: litwik's own clients ask for it before they send the token, so that a program of another account that
    took the port never receives it. The answer tells nothing of the token. None for any other request."""
    if (scope["type"] != "http" or scope.get("path") != servicetoken.PROOF_PATH
            or scope.get("method", "GET").upper() not in ("GET", "HEAD")):
        return None
    query = scope.get("query_string", b"").decode("latin-1")
    nonce = next((v for k, v in urllib.parse.parse_qsl(query) if k == "nonce"), "")
    if not 16 <= len(nonce) <= 128:
        return 400, [(b"content-type", b"application/json")], json.dumps({"error": "send ?nonce= (16 to 128 characters)"}).encode()
    body = json.dumps({"proof": servicetoken.proof(token, port, nonce)}).encode()
    return 200, [(b"content-type", b"application/json"), (b"cache-control", b"no-store")], body


class LocalOnly:
    """Refuse requests not addressed to this computer, browser requests from another site, and requests that change
    something without the app's header (`refusal`); then refuse every request that does not show the service's token
    (servicetoken.py), as an Authorization: Bearer header or as the cookie this service gave (named by the port it
    listens on and the token's fingerprint), but for the browser's way in (`entry`) and the service's proof that it
    holds the token (`shown`). Add the security headers to every answer (`secured`).

    `port`: the one the service was started on. The port a request came in on (the server's own, in the request) is
    used when there is one, so a cookie is looked for by the name the service gave it."""

    def __init__(self, app, port: int = DEFAULT_PORT):
        self.app, self.port = app, port
        servicetoken.ensure()  # made at the start, so `litwik open` and the MCP servers find it before the first request

    def _port(self, scope: dict) -> int:
        server = scope.get("server") or ()
        return server[1] if len(server) > 1 and isinstance(server[1], int) else self.port

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
            status, why = refusal(scope, headers)
            answer = None
            if not status:
                port, token = self._port(scope), servicetoken.current()
                answer = shown(scope, port, token) or entry(scope, port, token)
                if answer is None and not any(servicetoken.matches(v, token) for v in servicetoken.presented(headers, port, token)):
                    status, why = 401, UNAUTHORIZED
            if answer is not None:  # the browser's way in, or the proof (a GET: no body to take in)
                code, extra, body = answer
                await send({"type": "http.response.start", "status": code,
                            "headers": [*extra, (b"content-length", str(len(body)).encode()), (b"x-content-type-options", b"nosniff"),
                                        (b"x-frame-options", b"DENY")]})
                await send({"type": "http.response.body", "body": b"" if scope.get("method") == "HEAD" else body})
                return
            if status:
                # take in what was sent before answering, as `drained` does: closing with the body unread resets the
                # connection on Windows. A body over the size limit or of unknown length is not read, nor one a client
                # holds back until it is told to go on (Expect: 100-continue): the connection is closed instead. What
                # is left past DRAIN is left to the server, which reads and drops it to keep the connection.
                closing = status in (411, 413) or "expect" in headers
                if scope["type"] == "http" and not closing:
                    await _drain(receive, asyncio.get_running_loop().time() + DRAIN_S)
                extra = [(b"connection", b"close")] if closing else []
                # (a page of the app, opened in a browser that has no cookie yet, says how to get one in plain words)
                api = scope.get("path", "").startswith(("/api/", "/mcp/"))
                body = json.dumps({"error": why}).encode() if api or status != 401 else (why + "\n").encode()
                kind = b"application/json" if api or status != 401 else b"text/plain; charset=utf-8"
                if status == 401:
                    extra.append((b"www-authenticate", b'Bearer realm="litwik"'))
                await send({"type": "http.response.start", "status": status,
                            "headers": [(b"content-type", kind), (b"content-length", str(len(body)).encode()),
                                        (b"x-content-type-options", b"nosniff"), *extra]})
                await send({"type": "http.response.body", "body": body})
                return
            if scope["type"] == "http":
                receive, send = drained(receive, secured(send, scope.get("path", "")), expecting="expect" in headers)
        await self.app(scope, receive, send)


async def _drain(receive, until: float) -> bool:
    """Read what is left of a request's body, DRAIN bytes at most and until `until` (the event loop's clock): True when
    all of it was read (or the client went away)."""
    loop, taken = asyncio.get_running_loop(), 0
    while taken <= DRAIN:
        left = until - loop.time()
        if left <= 0:
            return False
        try:
            message = await asyncio.wait_for(receive(), left)
        except asyncio.TimeoutError:
            return False
        if message["type"] != "http.request" or not message.get("more_body"):
            return True
        taken += len(message.get("body", b""))
    return False


def drained(receive, send, expecting: bool = False):
    """`receive` and `send` for a route that may answer before it has read the request's body (a 404 for a tool that
    does not exist, say). Before the answer's headers go out, what is left of the body is read (`_drain`: DRAIN bytes
    and DRAIN_S seconds at most): closed with the body unread, the connection is reset on Windows and the answer is
    lost on the way. What is left past that is left to the server, which reads and drops it to keep the connection (a
    close then would reset it, and lose the answer). A client that holds its body back until it is told to go on
    (`expecting`: Expect: 100-continue), when the route never asked for it, is told the connection closes: it will not
    send that body, so nothing more on the connection could be told from it."""
    state = {"done": False, "asked": False}

    async def counted():
        state["asked"] = True
        message = await receive()
        if message["type"] != "http.request" or not message.get("more_body"):
            state["done"] = True
        return message

    async def finishing(message):
        if message["type"] == "http.response.start" and not state["done"]:
            if expecting and not state["asked"]:
                message = {**message, "headers": [*message.get("headers", []), (b"connection", b"close")]}
            else:
                await _drain(counted, asyncio.get_running_loop().time() + DRAIN_S)
        await send(message)

    return counted, finishing


class HandedOver:
    """PDFs handed over for papers a wiki has not read wait in its full-text store's inbox (pdfs.py). Some minutes after
    the last one came, the step that takes them in and indexes them is started (`litwik ahead index`, the Build page's
    "Index what was fetched"), so a paper saved with the browser extension becomes searchable by itself. While
    another step runs on that wiki it waits, and looks again later. LITWIK_AHEAD_QUIET gives the minutes (3); 0 leaves
    the indexing to the Build page and the weekly run."""

    def __init__(self, wikis: dict[str, config.Wiki], jobs, quiet: float | None = None):
        self.wikis, self.jobs = wikis, jobs
        try:
            minutes = float(os.environ.get("LITWIK_AHEAD_QUIET", "") or 3) if quiet is None else quiet
        except ValueError:
            minutes = 3.0
        self.quiet = max(0.0, minutes) * 60
        self.started: list[dict] = []  # the steps it started, newest last
        self._timers: dict[str, threading.Timer] = {}
        self._lock = threading.Lock()

    def came(self, names) -> None:
        """A PDF was kept for the search in these wikis: (re)start the wait."""
        if not self.quiet:
            return
        for name in names:
            self._arm(name)

    def _arm(self, name: str) -> None:
        with self._lock:
            old = self._timers.pop(name, None)
            if old is not None:
                old.cancel()
            timer = threading.Timer(self.quiet, self._go, [name])
            timer.daemon = True
            self._timers[name] = timer
            timer.start()

    def _go(self, name: str) -> None:
        from . import jobs as jobs_mod

        with self._lock:
            self._timers.pop(name, None)
        wiki = self.wikis.get(name)
        if wiki is None or not pdfs.staged(wiki):
            return
        try:
            self.started.append(self.jobs.start(name, wiki, "ahead-index"))
        except jobs_mod.JobError as exc:
            if exc.status == 409:  # another step is running on this wiki: after it
                self._arm(name)

    def stop(self) -> None:
        with self._lock:
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()


def create_app(wikis: dict[str, config.Wiki], port: int = DEFAULT_PORT, file_inbox: bool = False, docx_copies: bool = False,
               scheduler: bool = False, published: str = "", networks: list[str] | None = None, members_file: Path | None = None, usage_file: Path | None = None):
    """The ASGI app. Imports the query code here, after the process's first wiki is settled (common.py reads it).

    `published` (a release id) makes it the published service `litwik serve` runs: reads, search and MCP only, for
    the lab members in `members_file` on `networks` (members.MembersOnly), and no folder of this computer in its answers.
    The published service logs every member tool call (the tools route and MCP) to `usage_file` (default
    ~/.litwik/usage.sqlite; usage.py); any other app logs nothing. `docx_copies` keeps the switched-on documents' .docx
    copies rebuilt (docxcopy.Copier), and `scheduler` starts each wiki's updates at its set times (schedule.Scheduler);
    only `litwik service` turns them on."""
    if published and (not networks or members_file is None):
        raise ValueError("a published service needs the networks it answers and its members file")
    from starlette.applications import Starlette
    from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
    from starlette.routing import Mount, Route

    os.environ.setdefault("LITWIK_WIKI", str(next(iter(wikis.values())).config_path))
    from .common import figure_path, frontmatter
    from .kb import Kb, _brief
    from .paperindex import FilterError
    from . import search as search_mod
    from .search import tags_to_fields
    from . import agents as agent_mod
    from . import builder as builder_mod
    from . import connections as connections_mod
    from . import jobs as jobs_mod
    from . import members as members_mod
    from . import remote as remote_mod
    from . import schedule as schedule_mod
    from . import spend as spend_mod
    from . import updates as updates_mod
    from . import usage as usage_mod
    from .documents import DocumentError, Documents
    from .server import make_chat_server, make_server
    from .works import Works

    kbs = {name: Kb(wiki) for name, wiki in wikis.items()}
    works = {name: Works(wiki) for name, wiki in wikis.items()}
    chats = agent_mod.Sessions(wikis, f"http://127.0.0.1:{port}")
    docs = {name: Documents(wiki, wikis) for name, wiki in wikis.items()}  # a citation is read in the wiki it came from
    usage_log = usage_mod.Usage(usage_file) if published else None  # only the published service logs (usage.py)
    servers = {name: make_server(wiki, works[name], log=functools.partial(usage_log.record, wiki=name, release=published))
               if usage_log is not None else make_server(wiki, works[name]) for name, wiki in wikis.items()}

    def chat_wiki(chat_id: str):
        """The knowledge base and works of the wiki a chat is on now; None for a chat not held here, or one whose wiki
        is no longer served."""
        session = chats.sessions.get(chat_id)
        if session is None or session.remote is not None:  # a chat on a lab server wiki never uses /mcp/_chat/
            return None
        if session.wiki_name not in wikis or session.wiki_name not in kbs or session.wiki_name not in works:
            return None
        return kbs[session.wiki_name], works[session.wiki_name]

    chat_server = make_chat_server(chat_wiki)  # the Claude chats' one server: it follows a chat that changes wiki
    jobs = jobs_mod.Jobs()
    updates = updates_mod.Updates(jobs)  # at most one update per wiki, each a chain of those steps (updates.py)
    scheduled = schedule_mod.Scheduler(wikis, jobs, updates) if scheduler and not published else None
    # PDFs that land in a wiki's raw/inbox/ are filed as they arrive (pdfs.Watcher). Only the service started by
    # `litwik service` does this: an app made for a test, or by another program, files nothing unless it asks to.
    inbox = pdfs.Watcher(wikis) if file_inbox and not published else None
    # the .docx copies documents keep by themselves (docxcopy.py), also only in the service `litwik service` starts
    # (named find_documents: `lookup` is the module lookup.py here)
    if published:
        find_documents = docs.get
    else:  # a lab server wiki's documents are the member's, written here (labdocs.py)
        find_documents = lambda name: docs.get(name) or lab_documents(name, wikis)  # noqa: E731
    copier = docxcopy.Copier(docs, lookup=find_documents) if docx_copies and not published else None
    handed = HandedOver(wikis, jobs)

    def adopt(name: str, wiki: config.Wiki) -> None:
        """Serve a wiki made or registered while the service runs, or one whose settings changed. Its MCP server
        is mounted when the service starts, so agents get its tools after a restart."""
        wikis[name] = wiki
        kbs[name], works[name], docs[name] = Kb(wiki), Works(wiki), Documents(wiki, wikis)

    def reload_all() -> list[str]:
        """Read every served wiki's wiki.toml again (after the documents folder changed, say) and serve it as it now
        reads. A wiki whose wiki.toml cannot be read (not valid, gone, not readable) keeps the object it had; the
        names of those are returned."""
        kept = []
        for name, wiki in list(wikis.items()):
            try:
                adopt(name, config.load(wiki.config_path))
            except (config.ConfigError, OSError):
                kept.append(name)
        return kept

    def ready(kb: Kb) -> bool:
        """Whether the wiki has a knowledge base to query: a new wiki has none until its first build."""
        if not kb.wiki.db_path.is_file():
            return False
        try:
            tables = {r[0] for r in kb.conn().execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        except Exception:  # noqa: BLE001 - a file that is not a database is not a knowledge base
            return False
        return {"papers", "passages"} <= tables

    def fetch(name: str) -> bool:
        """Download a model that is not in the cache yet, its progress shown as its state. False when it could not be."""
        hf = os.environ.get("HF_HOME")
        if install.cached(name, hf):
            return True
        if os.environ.get("HF_HUB_OFFLINE") == "1":
            MODELS[name] = "failed: not downloaded yet, and HF_HUB_OFFLINE keeps this service from fetching it"
            return False

        def report(done: int, total: int) -> None:
            MODELS[name] = f"downloading {install.gigabytes(done)} of {install.gigabytes(total)}" if total else f"downloading {install.gigabytes(done)}"

        MODELS[name] = "downloading"
        try:
            install.download(name, hf, report)
            return True
        except Exception as exc:  # noqa: BLE001 - report it; the service still answers what it can
            MODELS[name] = f"failed: the download stopped ({type(exc).__name__}: {exc})"[:300]
            return False

    def warm() -> None:
        # The models are downloaded here, not loaded: a search loads them, and they are let go when idle. A process
        # that loaded them at its start held the graphics card from then on, and another litwik on the same card
        # found it full (2026-12-04). /api/health says "idle" for a model that is here and not loaded.
        for name in sorted({w.embed_model for w in wikis.values()} | {w.rerank_model for w in wikis.values()}):
            if fetch(name):
                MODELS[name] = "loaded"
        if not STAY_ONLINE[0] and all(install.cached(m, os.environ.get("HF_HOME")) for m in MODELS):
            install.go_offline()  # every model is here: nothing more is asked of Hugging Face, here or in the steps started
        for w in works.values():  # read the included works into memory, so the first related-works request is quick
            with contextlib.suppress(Exception):
                w.counts()

    def fail(status: int, message: str):
        return JSONResponse({"error": message}, status_code=status)

    def kb_of(request) -> Kb | None:
        return kbs.get(request.path_params["wiki"])

    def describe(name: str) -> dict:
        wiki, row, has, counted = wikis[name], {}, ready(kbs[name]), works[name].counts()
        if has:
            conn = kbs[name].conn()
            row = {"papers": conn.execute("SELECT count(*) FROM papers").fetchone()[0],
                   "passages": conn.execute(f"SELECT count(*) FROM passages WHERE {wiki.searched()}").fetchone()[0]}
        out = {"name": name, "title": wiki.title, "folder": str(wiki.root), "database": has,
               "embed_model": wiki.embed_model, "rerank_model": wiki.rerank_model, "mcp": f"/mcp/{name}/" if name in servers else None, **row,
               "works": counted, "documents_dir": str(wiki.documents_dir), "has_wiki": wiki.builds_wiki(),
               "started": bool(counted.get("candidates")) or pressed(wiki),
               "chat": {k: v for k, v in wiki.seat("chat").items() if k in ("agent", "model")}}
        if published:  # a member is told no folder of this computer
            out = {k: v for k, v in out.items() if k not in ("folder", "documents_dir")} | {"published": True}
        return out

    def pressed(wiki: config.Wiki) -> bool:
        """Whether the person pressed Build on this wiki (buildtools.mark_started). With candidates in, or this, a
        wiki's build has begun, as buildtools.start_state reads it: the app shows Manage and its Wiki page from then on."""
        try:
            start = json.loads((wiki.file("scope").parent / "start.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, KeyError):
            return False
        return isinstance(start, dict) and bool(start.get("started"))

    def health(request):
        # a model that was loaded and has since been let go (idle) is "idle": the next search loads it again
        states = {name: "idle" if state == "loaded" and not search_mod.is_loaded(name) else state for name, state in MODELS.items()}
        out = {"status": "ok", "version": __version__, "models": states, "wikis": list(wikis),
               "idle_minutes": search_mod.IDLE_MINUTES,
               # this service takes tool calls from the sessions' own servers (server.py), and how many it has
               # taken; a server finds its wiki here by its folder, not only by its name
               "tools": True, "tool_calls": TOOL_CALLS[0], "folders": {name: str(w.root) for name, w in wikis.items()}}
        if published:  # the release served, and no folder of this computer
            out = {k: v for k, v in out.items() if k != "folders"} | {"release": published}
        return JSONResponse(out)

    async def list_wikis(request):
        from starlette.concurrency import run_in_threadpool

        listed = await run_in_threadpool(lambda: [describe(name) for name in list(wikis)])
        if not published:  # a member's litwik lists the lab server wikis it relays to (remote.py)
            listed += await remote_mod.entries()
        return JSONResponse(listed)

    def with_kb(handler, empty=None):
        """A route on one wiki's knowledge base. A wiki that has none yet answers `empty(request, kb)` when the
        route has an empty answer (no papers, no hits), and otherwise says what to run."""
        def endpoint(request):
            kb = kb_of(request)
            if kb is None:
                return fail(404, f"no wiki '{request.path_params['wiki']}' (serving: {', '.join(wikis)})")
            if not ready(kb):
                if empty is not None:
                    return JSONResponse(empty(request, kb))
                return fail(409, f"wiki '{kb.wiki.name}' has no knowledge base yet: run `litwik --wiki {kb.wiki.name} build`")
            return handler(request, kb)
        endpoint.__name__ = handler.__name__
        return endpoint

    def or_empty(empty):
        return lambda handler: with_kb(handler, empty)

    def found(result):
        missing = isinstance(result, dict) and "error" in result
        return JSONResponse(result, status_code=404 if missing else 200)

    @or_empty(lambda request, kb: {"papers": 0, "passages": 0, "refs": 0, "claims": 0, "claims_flagged": 0, "figures_with_images": 0, "corpus_citation_edges": 0,
                                   "embed_model_loaded": kb.wiki.embed_model, "empty": True})
    def stats(request, kb):
        return JSONResponse(kb.corpus_stats())

    @or_empty(lambda request, kb: {"query": request.query_params.get("q", "").strip(), "reranked": False, "ms": 0, "hits": [], "empty": True})
    def search(request, kb):
        query = request.query_params.get("q", "").strip()
        if not query:
            return fail(400, "give the query as ?q=...")
        rerank = request.query_params.get("rerank", "1").lower() not in ("0", "false", "no")
        layer = request.query_params.get("layer", "paper")  # the papers' passages, the wiki's pages ("wiki"), or "both"
        if layer not in ("paper", "wiki", "both"):
            return fail(400, "layer is paper, wiki or both")
        # tag=species/mouse (repeated) and year_from, year_to: only papers that match; prefer=area/a1: such papers a little forward
        years = {name: number(request, name, 0, 0, 9999) for name in ("year_from", "year_to") if name in request.query_params}
        # in_wiki=1: only papers that have a source page; in_wiki=0: only the papers indexed ahead of the wiki
        paged = {"in_wiki": request.query_params["in_wiki"]} if request.query_params.get("in_wiki", "") != "" else {}
        started = time.perf_counter()
        try:
            hits = kb.search(query, k=number(request, "k", 8, 1, 50), paper=request.query_params.getlist("paper") or None,
                             kind=request.query_params.getlist("kind") or None, rerank=rerank, layer=layer,
                             page_type=request.query_params.getlist("page_type") or None,
                             filters=tags_to_fields(request.query_params.getlist("tag"), years.get("year_from"), years.get("year_to")) | paged,
                             boost=tags_to_fields(request.query_params.getlist("prefer")))
        except FilterError as exc:
            return fail(400, str(exc))
        out = [_brief(h) | ({"relevance": round(h["relevance"], 4)} if "relevance" in h else {}) for h in hits]
        return JSONResponse({"query": query, "reranked": rerank, "ms": round((time.perf_counter() - started) * 1000),
                             "hits": out})

    @or_empty(lambda request, kb: {"fields": {}, "years": None})
    def search_filters(request, kb):
        """What a search can be limited to or boosted by: the papers' tags, by field, and the years."""
        return JSONResponse(kb.search_filters())

    @or_empty(lambda request, kb: [])
    def papers(request, kb):
        q = request.query_params
        return JSONResponse(kb.list_papers(contains=q.get("contains", ""), species=q.get("species", ""),
                                           area=q.get("area", ""), state=q.get("state", ""),
                                           year_from=number(request, "year_from", 0, 0, 9999),
                                           year_to=number(request, "year_to", 9999, 0, 9999),
                                           in_wiki=None if q.get("in_wiki", "") == "" else q["in_wiki"].lower() not in ("0", "false", "no")))

    CITEKEY = re.compile(r"^[a-z0-9][a-z0-9-]*$")

    def pdf_file(wiki: config.Wiki, citekey: str) -> Path | None:
        """The paper's PDF in raw/papers: the version of record when it is there, else the preprint."""
        if not CITEKEY.match(citekey):
            return None
        for name in (f"{citekey}.pdf", f"{citekey}-preprint.pdf"):
            path = wiki.root / "raw" / "papers" / name
            if path.is_file():
                return path
        return None

    @with_kb
    def paper(request, kb):
        citekey = request.path_params["citekey"]
        result = kb.get_paper(citekey)
        if "error" not in result:
            pdf = pdf_file(kb.wiki, citekey)
            result |= {"work": works[request.path_params["wiki"]].for_citekey(citekey), "pdf": pdf.name if pdf else None}
        return found(result)

    @with_kb
    def paper_pdf(request, kb):
        path = pdf_file(kb.wiki, request.path_params["citekey"])
        if path is None:
            return fail(404, "no PDF on disk for that paper")
        return FileResponse(path, media_type="application/pdf")

    @with_kb
    def paper_similar(request, kb):
        w = works[request.path_params["wiki"]]
        key = w.for_citekey(request.path_params["citekey"])
        return JSONResponse(w.similar(key, number(request, "k", 20, 1, 100)) if key else [])

    @with_kb
    def paper_references(request, kb):
        """The paper's reference list, each entry marked when it is in the corpus or among the screened works."""
        w = works[request.path_params["wiki"]]
        rows = kb.conn().execute("SELECT ref_id, doi, pmid, title, year, source, text, target FROM refs WHERE citekey = ? "
                                 "ORDER BY rowid", (request.path_params["citekey"],)).fetchall()
        return JSONResponse([dict(r) | {"work": w.for_doi(r["doi"]) if r["doi"] else None} for r in rows])

    @with_kb
    def paper_related(request, kb):
        return JSONResponse(kb.related_papers(request.path_params["citekey"]))

    @with_kb
    def paper_passages(request, kb):
        """Every passage of one paper in document order: what the reader shows beside the PDF."""
        rows = kb.conn().execute("SELECT pid, kind, section, label, text, image, ord FROM passages WHERE citekey = ? "
                                 "ORDER BY ord", (request.path_params["citekey"],)).fetchall()
        if not rows:
            return fail(404, f"no paper {request.path_params['citekey']}")
        figs: dict[str, list[str]] = {}  # the figures each paragraph mentions
        for pid, fig in kb.conn().execute("SELECT pid, fig FROM passage_figs WHERE citekey = ?", (request.path_params["citekey"],)):
            figs.setdefault(pid, []).append(fig)
        return JSONResponse([{k: r[k] for k in ("pid", "kind", "section", "label", "text", "ord")}
                             | {"has_image": bool(r["image"]), "figures": figs.get(r["pid"].split(".")[0], [])} for r in rows])

    @with_kb
    def passage(request, kb):
        pid = request.query_params.get("pid", "")
        result = kb.get_passage(pid, context=number(request, "context", 1, 0, 20))
        return JSONResponse(result, status_code=404 if result and "error" in result[0] else 200)

    def figure_row(kb, figure_id: str):
        return kb.conn().execute(
            "SELECT p.pid, p.citekey, p.kind, p.label, p.text, p.image, pa.cite FROM passages p JOIN papers pa "
            f"ON pa.citekey = p.citekey WHERE p.pid = ? AND {owntext.figures('p.')}", (figure_id,)).fetchone()

    def image_file(kb, row) -> Path | None:
        """The figure's image, only when it is a real file inside this wiki's raw/assets folder."""
        assets = kb.wiki.root / "raw" / "assets"
        path = figure_path(row["image"], assets) if row is not None else None  # stored relative, or an older absolute path
        if path is None:
            return None
        path, assets = path.resolve(), assets.resolve()
        return path if path.is_file() and assets in path.parents else None

    @with_kb
    def figure(request, kb):
        row = figure_row(kb, request.query_params.get("id", ""))
        if row is None:
            return fail(404, f"no figure {request.query_params.get('id', '')}")
        return JSONResponse({k: row[k] for k in ("pid", "citekey", "kind", "label", "text", "cite")}
                            | {"has_image": image_file(kb, row) is not None})

    @with_kb
    def figure_image(request, kb):
        path = image_file(kb, figure_row(kb, request.query_params.get("id", "")))
        if path is None:
            return fail(404, "no image for that figure")
        size = number(request, "max", 0, 0, 8000)
        if not size:
            return FileResponse(path)
        import io

        from PIL import Image
        im = Image.open(path).convert("RGB")
        im.thumbnail((size, size))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=85)
        return Response(buf.getvalue(), media_type="image/jpeg")

    async def body_of(request) -> dict:
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001 - any unreadable body is the caller's error
            return {}
        return data if isinstance(data, dict) else {}

    def posted(field: str, method: str, default_k: int):
        async def endpoint(request):
            from starlette.concurrency import run_in_threadpool
            kb = kb_of(request)
            if kb is None:
                return fail(404, f"no wiki '{request.path_params['wiki']}'")
            if not ready(kb):
                return fail(409, f"wiki '{kb.wiki.name}' has no knowledge base yet: run `litwik --wiki {kb.wiki.name} build`")
            data = await body_of(request)
            text = str(data.get(field, "")).strip()
            if not text:
                return fail(400, f'send JSON with "{field}"')
            k = data.get("k", default_k)
            k = k if isinstance(k, int) and 1 <= k <= 20 else default_k
            try:
                result = await run_in_threadpool(getattr(kb, method), text, k)
            except ValueError as exc:  # a draft too long to check (Kb.check_draft)
                return fail(400, str(exc))
            return JSONResponse(result)
        return endpoint

    TOOL_CALLS = [0]

    async def tool_call(request):
        """One tool of a wiki's MCP server, run here for a session's own server (server.py), which then needs no
        models of its own. The tool is the same method the service's MCP server runs; its result goes back as JSON."""
        from starlette.concurrency import run_in_threadpool

        from .server import FORWARDED
        from .works import LibraryTools
        from .writerkb import WriterTools

        name, tool = request.path_params["wiki"], request.path_params["tool"]
        kb = kb_of(request)
        if kb is None:
            return fail(404, f"no wiki '{name}'")
        # a member's litwik relays every read tool; the published service also scores its members' writing (writerkb.py)
        allowed = (*Kb.TOOLS, *LibraryTools.TOOLS, *WriterTools.TOOLS) if published else FORWARDED
        if tool not in allowed:
            return fail(404, f"no tool '{tool}' is run here for another server: {', '.join(allowed)}")
        if not ready(kb):
            return fail(409, f"wiki '{name}' has no knowledge base yet: run `litwik --wiki {name} build`")
        if tool in WriterTools.TOOLS:
            method = getattr(WriterTools(kb, works[name]), tool)
        else:
            method = getattr(kb, tool, None) or getattr(LibraryTools(works[name]), tool)
        # the published service logs the call (usage.py): its member, arguments, status, time and result
        arguments, start, status, result = {}, time.monotonic(), 500, None
        try:
            arguments = await body_of(request)
            try:
                result = await run_in_threadpool(lambda: method(**arguments))
            except (TypeError, ValueError) as exc:
                status = 400
                return fail(400, f"bad arguments for {tool}: {exc}")
            except RuntimeError as exc:
                from .server import CARD_FULL, _card_full
                if not _card_full(exc):
                    raise
                status = 503
                return fail(503, CARD_FULL)
            finally:
                # what the call used on the graphics card goes back to it at once: other processes share the card (the
                # members' server held 4.4 of 6 GB between searches, 2026-12-03). The models stay loaded.
                if "torch" in sys.modules:
                    from . import search
                    await run_in_threadpool(search._empty_cache)
            TOOL_CALLS[0] += 1
            text = json.dumps({"result": result}, ensure_ascii=False, default=lambda o: o.item() if hasattr(o, "item") else str(o))
            status = 200
            return Response(text, media_type="application/json")
        finally:
            if usage_log is not None:
                logged = arguments
                if tool == "writer_check":  # a member's draft is never logged: only how many sentences were checked (D10)
                    sent = arguments.get("sentences") if isinstance(arguments, dict) else None
                    logged = {"sentences": len(sent)} if isinstance(sent, list) else {}
                await run_in_threadpool(usage_log.record, member=request.scope.get("state", {}).get("member", ""),
                                        wiki=name, release=published, via="api", tool=tool, arguments=logged,
                                        status=status, ms=int((time.monotonic() - start) * 1000),
                                        result=result if status == 200 else None)

    def page_files(wiki: config.Wiki) -> list[Path]:
        return sorted((wiki.root / "wiki").rglob("*.md"))

    def pages(request):
        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return fail(404, f"no wiki '{request.path_params['wiki']}'")
        out = []
        for path in page_files(wiki):
            fm = frontmatter(path)
            out.append({"slug": path.stem, "path": path.relative_to(wiki.root).as_posix(), "type": fm.get("type", ""),
                        "title": fm.get("title", path.stem), "updated": fm.get("updated", ""), "tags": fm.get("tags", "")})
        return JSONResponse(out)

    def page(request):
        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return fail(404, f"no wiki '{request.path_params['wiki']}'")
        slug = request.path_params["slug"]
        path = next((p for p in page_files(wiki) if p.stem == slug), None)  # page names are unique in a wiki
        if path is None:
            return fail(404, f"no page {slug}")
        return JSONResponse({"slug": slug, "path": path.relative_to(wiki.root).as_posix(),
                             "frontmatter": frontmatter(path), "markdown": path.read_text(encoding="utf-8")})

    def flag(request, name: str) -> bool | None:
        value = request.query_params.get(name, "").lower()
        return None if not value else value in ("1", "true", "yes")

    def with_works(handler):
        def endpoint(request):
            w = works.get(request.path_params["wiki"])
            if w is None:
                return fail(404, f"no wiki '{request.path_params['wiki']}' (serving: {', '.join(wikis)})")
            return handler(request, w)
        endpoint.__name__ = handler.__name__
        return endpoint

    @with_works
    def work_list(request, w):
        q = request.query_params
        return JSONResponse(w.listing(
            q=q.get("q", ""), contains=q.get("contains", ""), author=q.get("author", ""), tags=q.getlist("tag"), kind=q.get("kind", ""),
            year_from=number(request, "year_from", 0, 0, 9999), year_to=number(request, "year_to", 9999, 0, 9999),
            ingested=flag(request, "ingested"), sort=q.get("sort", ""), pdf=q.get("pdf", ""), stage=q.get("stage", ""),
            limit=number(request, "limit", 50, 1, 200), offset=number(request, "offset", 0, 0, 10_000_000)))

    @with_works
    def work_tags(request, w):
        return JSONResponse({"counts": w.counts(), "tags": w.tag_counts()})

    mapping: dict[str, dict] = {}  # wiki -> the layout being made, or how the last try ended

    @with_works
    def work_map(request, w):
        """The Library's map. A layout older than the works in scope is made again in the background, once for each
        count of works: the map as it was is given meanwhile, with `state` "making"."""
        from . import workmap

        name, out = request.path_params["wiki"], w.map()
        job = mapping.get(name)
        running = bool(job and job["thread"].is_alive())
        if out["unplaced"] and not running and not (job and job["for"] == out["with_embedding"]):
            job = mapping[name] = {"for": out["with_embedding"], "error": ""}

            def run(job=job, wiki=w.wiki):
                try:
                    workmap.make(wiki)
                except Exception as e:  # noqa: BLE001  (the map is an extra: say why it is missing, and serve the rest)
                    job["error"] = f"{type(e).__name__}: {e}"

            job["thread"] = threading.Thread(target=run, daemon=True)
            job["thread"].start()
            running = True
        out["state"] = "making" if running else "failed" if out["unplaced"] and job and job["error"] else "ready"
        out["error"] = job["error"] if job and out["state"] == "failed" else ""
        return JSONResponse(out)

    @with_works
    def work_map_match(request, w):
        q = request.query_params
        return JSONResponse(w.map_match(
            q=q.get("q", ""), contains=q.get("contains", ""), author=q.get("author", ""), tags=q.getlist("tag"), kind=q.get("kind", ""),
            year_from=number(request, "year_from", 0, 0, 9999), year_to=number(request, "year_to", 9999, 0, 9999),
            pdf=q.get("pdf", ""), stage=q.get("stage", "")))

    def work_route(method):
        @with_works
        def endpoint(request, w):
            result = method(w, request.path_params["work"], request)
            return fail(404, f"no work {request.path_params['work']}") if result is None else JSONResponse(result)
        return endpoint

    work_one = work_route(lambda w, key, request: w.get(key))
    work_similar = work_route(lambda w, key, request: w.similar(key, number(request, "k", 20, 1, 100)))
    work_citations = work_route(lambda w, key, request: w.citations(key))

    def asset(request):
        """A figure image by its file name, as wiki pages embed them: ![[<citekey>-fig2.jpg]]."""
        wiki = wikis.get(request.path_params["wiki"])
        name = request.query_params.get("name", "")
        if wiki is None or not name or any(c in name for c in "/\\:") or name.startswith("."):
            return fail(404, "no such image")
        assets = wiki.root / "raw" / "assets"
        for folder in (assets.iterdir() if assets.is_dir() else []):  # images sit in raw/assets/<citekey>/<citekey>-...
            if folder.is_dir() and name.startswith(folder.name + "-") and (folder / name).is_file():
                return FileResponse(folder / name)
        return fail(404, "no such image")

    def app_file(request):
        return app_page(request.path_params.get("path", ""))

    base = "/api/wikis/{wiki}"

    async def choose_folder(request):
        """Open the system's folder dialog on this computer and give back the folder chosen ('' when cancelled)."""
        from starlette.concurrency import run_in_threadpool

        from . import linked

        data = await body_of(request)
        try:
            return JSONResponse({"path": await run_in_threadpool(linked.choose_folder, str(data.get("start", "")))})
        except linked.LinkError as exc:
            return fail(501, str(exc))

    document_routes = document_routes_for(find_documents, fail, body_of, reload_all)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        threading.Thread(target=warm, daemon=True).start()
        if inbox is not None:
            inbox.start()
        if copier is not None:
            copier.start()
        if scheduled is not None:
            scheduled.start()
        async with contextlib.AsyncExitStack() as stack:
            # a published service mounts no chats' server, so it has no session manager to run
            for server in (*(() if published else (chat_server,)), *servers.values()):
                await stack.enter_async_context(server.session_manager.run())
            try:
                yield
            finally:
                if scheduled is not None:  # first: it notes which of its runs the lines below cut off
                    scheduled.stop()
                if inbox is not None:
                    inbox.stop()
                if copier is not None:
                    copier.stop()
                handed.stop()
                updates.stop_all()
                jobs.stop_all()
                await chats.close_all()

    # ------------------------------------------------------------------ the builder: wikis, settings, scope, questions, pipeline
    RESTART = "agents get this wiki's knowledge-base tools (MCP) after the service restarts"

    def builder_route(work, *, body: bool = False, wiki: bool = True):
        """A builder route. `work(request, data, name, wiki)` runs in a worker thread; a BuilderError or JobError
        becomes its status and message."""
        async def endpoint(request):
            from starlette.concurrency import run_in_threadpool

            name = request.path_params.get("wiki", "")
            if wiki and name not in wikis:
                return fail(404, f"no wiki '{name}' (serving: {', '.join(wikis)})")
            data = await body_of(request) if body else {}
            try:
                return JSONResponse(await run_in_threadpool(work, request, data, name, wikis.get(name)))
            except (builder_mod.BuilderError, jobs_mod.JobError, updates_mod.UpdateError, spend_mod.SpendError) as exc:
                return fail(exc.status, str(exc))
        return endpoint

    def wiki_list(request, data, name, wiki):
        return {"wikis": builder_mod.overview(wikis), "registry": str(config.home() / "wikis.toml"),
                "default_kb": str(config.home() / "kb"), "default_root": str(builder_mod.default_root())}

    def wiki_create(request, data, name, wiki):
        made = builder_mod.create(str(data.get("name", "")), str(data.get("title", "")), str(data.get("folder", "")), str(data.get("topic", "")),
                                  str(data.get("kb_dir", "")), wiki_layer=data.get("wiki_layer") is not False, brief=str(data.get("brief", "")))
        adopt(made.name, made)
        return builder_mod.describe(made) | {"registered": True, "served": True, "note": RESTART}

    def wiki_register(request, data, name, wiki):
        found_wiki = builder_mod.register(str(data.get("path", "")), str(data.get("name", "")))
        as_name = next((n for n, path in config.registry().items() if config._config_file(path) == found_wiki.config_path), found_wiki.name)
        adopt(as_name, found_wiki)
        return builder_mod.describe(found_wiki) | {"name": as_name, "registered": True, "served": True, "note": RESTART}

    def wiki_forget(request, data, name, wiki):
        target = request.path_params["name"]
        if jobs.running(target) or updates.running(target):
            raise jobs_mod.JobError("a step is running on this wiki: stop it first", 409)
        builder_mod.forget(target)
        for held in (wikis, kbs, works, docs):
            held.pop(target, None)
        return {"forgotten": target, "note": "the wiki's folder and its knowledge base were not touched"}

    def builder_get(request, data, name, wiki):
        return {"name": name, "settings": builder_mod.settings(wiki), "scope": builder_mod.scope(wiki), "facets": builder_mod.facets(wiki)}

    def builder_settings(request, data, name, wiki):
        before = (wiki.embed_model, wiki.rerank_model)
        changed = builder_mod.save_settings(wiki, data)
        adopt(name, changed)
        if "documents_dir" in data:  # the folder is every wiki's: each is read again
            reload_all()
        note = ("the models changed: restart the service to load them, and rebuild the knowledge base (`litwik build`) after a change of "
                "embedding model") if (changed.embed_model, changed.rerank_model) != before else ""
        return builder_mod.settings(changed) | {"note": note}

    def builder_scope(request, data, name, wiki):
        return builder_mod.save_scope(wiki, data, str(data.get("note", "")))

    def builder_facets(request, data, name, wiki):
        return builder_mod.save_facets(wiki, data, str(data.get("note", "")), str(data.get("version", "")))

    def builder_focus_report(request, data, name, wiki):
        at = [int(x) for x in request.query_params.get("at", "").split(",") if x.strip().isdigit()]
        return builder_mod.focus_report(wiki, at)

    def builder_try(request, data, name, wiki):
        return builder_mod.try_search(wiki, str(data.get("source", "")), str(data.get("query", "")))

    def builder_start(request, data, name, wiki):
        from .buildtools import BuildTools

        return BuildTools(wiki).start_state()

    def builder_begin(request, data, name, wiki):
        """The person pressed Start: note it, and run the wiki's first update, which looks for the papers and goes on
        from there (the decision model's verdict, duplicates, tags, full text, checks: updates.py). What is billed is
        held to the month's limit, and what only the person can supply never stops the rest."""
        from .buildtools import BuildTools

        tools = BuildTools(wiki)
        state = tools.start_state()
        if not state["searches"]["count"]:
            raise builder_mod.BuilderError("no search is saved yet, so there is nothing to find: draft the setup first", 409)
        update = updates.start(name, wiki, search=True)
        tools.mark_started()
        return {"update": {"id": update["id"], "state": update["state"]}, "state": tools.start_state()}

    def builder_setup(request, data, name, wiki):
        return builder_mod.setup(wiki, dict(MODELS))

    def builder_key(request, data, name, wiki):
        # the key arrives in the body and goes straight to its file: it is not logged, echoed or kept in memory
        return builder_mod.save_key(wiki, request.path_params["slot"], str(data.get("key", "")), str(data.get("where", "shared")))

    def builder_key_check(request, data, name, wiki):
        return builder_mod.check_key(wiki, request.path_params["slot"])

    connection_routes = connection_routes_for(wikis)

    def update_start(request, data, name, wiki):
        rebuild = data.get("rebuild") is True
        if rebuild and data.get("confirmed") is not True:  # as a step that rewrites a lot: not on a click alone
            raise updates_mod.UpdateError("A rebuild wants a yes first. It parses every paper again and rebuilds its passages, legends and "
                                          "embeddings, which takes a long time on a large database.", 428)
        updates.start(name, wiki, resume=data.get("resume") is True, search=data.get("search") is True, rebuild=rebuild)
        return updates_mod.overview(updates, name, wiki, dict(MODELS))

    def update_stop(request, data, name, wiki):
        updates.stop(name, wiki)
        return updates_mod.overview(updates, name, wiki, dict(MODELS))

    def spend_state(request):
        """The month's limit for services billed by use and what was spent, for this computer; ?wiki= adds that wiki's share."""
        return spend_mod.state(request.query_params.get("wiki", "")) | {"recent": spend_mod.recent(30)}

    def spend_save(request, data, name, wiki):
        spend_mod.set_limit(data.get("monthly_limit_usd"))
        updates_mod.forget_slow()
        return spend_state(request)

    def job_route(work):
        def endpoint(request):
            try:
                return JSONResponse(work(request.path_params["job"]))
            except jobs_mod.JobError as exc:
                return fail(exc.status, str(exc))
        return endpoint

    builder_routes = [
        Route("/api/builder/wikis", builder_route(wiki_list, wiki=False)),
        Route("/api/builder/wikis", builder_route(wiki_create, body=True, wiki=False), methods=["POST"]),
        Route("/api/builder/wikis/register", builder_route(wiki_register, body=True, wiki=False), methods=["POST"]),
        Route("/api/builder/wikis/{name}", builder_route(wiki_forget, wiki=False), methods=["DELETE"]),
        Route(f"{base}/builder", builder_route(builder_get)),
        Route(f"{base}/builder/settings", builder_route(builder_settings, body=True), methods=["PUT"]),
        Route(f"{base}/builder/scope", builder_route(builder_scope, body=True), methods=["PUT"]),
        Route(f"{base}/builder/facets", builder_route(builder_facets, body=True), methods=["PUT"]),
        Route(f"{base}/builder/try-search", builder_route(builder_try, body=True), methods=["POST"]),
        # the wiki's focus: a core topic and the number of citation ties any other work needs (ties.py)
        Route(f"{base}/builder/focus", builder_route(lambda request, data, name, wiki: builder_mod.focus(wiki))),
        Route(f"{base}/builder/focus", builder_route(lambda request, data, name, wiki: builder_mod.save_focus(wiki, data), body=True), methods=["PUT"]),
        Route(f"{base}/builder/focus/report", builder_route(builder_focus_report)),
        Route(f"{base}/builder/start", builder_route(builder_start)),
        Route(f"{base}/builder/start/begin", builder_route(builder_begin, body=True), methods=["POST"]),
        Route(f"{base}/builder/setup", builder_route(builder_setup)),
        Route(f"{base}/builder/keys/{{slot}}", builder_route(builder_key, body=True), methods=["PUT"]),
        Route(f"{base}/builder/keys/{{slot}}/check", builder_route(builder_key_check), methods=["POST"]),
        Route(f"{base}/pipeline", builder_route(lambda request, data, name, wiki: jobs_mod.pipeline(wiki, jobs, name))),
        Route(f"{base}/jobs", builder_route(
            lambda request, data, name, wiki: jobs.start(name, wiki, str(data.get("step", "")), data.get("options") if isinstance(data.get("options"), dict) else {},
                                                         confirmed=data.get("confirmed") is True),
            body=True), methods=["POST"]),
        # an update: the one chain, the page that shows it, the papers left out for the person, the month's limit
        Route(f"{base}/updates", builder_route(lambda request, data, name, wiki: updates_mod.overview(updates, name, wiki, dict(MODELS)))),
        Route(f"{base}/updates", builder_route(update_start, body=True), methods=["POST"]),
        Route(f"{base}/updates/stop", builder_route(update_stop), methods=["POST"]),
        Route(f"{base}/updates/record/{{line}}", builder_route(
            lambda request, data, name, wiki: updates_mod.record(updates, name, wiki, request.path_params["line"]))),
        Route(f"{base}/updates/log", builder_route(lambda request, data, name, wiki: updates_mod.log_of(wiki, request.query_params.get("file", "")))),
        Route(f"{base}/updates/cut", builder_route(lambda request, data, name, wiki: updates_mod.cut_preview(wiki))),
        Route(f"{base}/updates/held", builder_route(
            lambda request, data, name, wiki: updates_mod.take_in(wiki, str(data.get("openalex", ""))), body=True), methods=["POST"]),
        Route("/api/spend", builder_route(lambda request, data, name, wiki: spend_state(request), wiki=False)),
        Route("/api/spend", builder_route(spend_save, body=True, wiki=False), methods=["PUT"]),
        Route("/api/jobs/{job}", job_route(jobs.get)),
        Route("/api/jobs/{job}/stop", job_route(jobs.stop), methods=["POST"]),
    ]

    def busy_now() -> list[str]:
        """What stopping the service now would cut off, in words for the app and `litwik stop`."""
        busy = []
        for name in wikis:
            job = jobs.running(name)
            if updates.running(name):
                busy.append(f"an update of '{name}'" + (f" ({job['label']})" if job else ""))
            elif job:
                busy.append(f"{job['label']} in '{name}'")
        busy += [f"a chat answering in '{s.wiki_name}'" for s in list(chats.sessions.values()) if s.busy]
        return busy

    async def stop_service(request):
        """Stop the service: refused (409, with what is running) while work is running, unless "force" is true."""
        data = await body_of(request)
        busy = busy_now()
        if busy and data.get("force") is not True:
            return JSONResponse({"ok": False, "busy": busy, "error": "still running: " + "; ".join(busy)}, status_code=409)
        stop_soon()
        return JSONResponse({"ok": True, "stopped": busy})

    read_routes = [
        Route(f"{base}/stats", stats),
        Route(f"{base}/search", search), Route(f"{base}/search/filters", search_filters),
        Route(f"{base}/papers", papers),
        Route(f"{base}/papers/{{citekey}}", paper),
        Route(f"{base}/papers/{{citekey}}/related", paper_related),
        Route(f"{base}/papers/{{citekey}}/passages", paper_passages),
        Route(f"{base}/passage", passage),
        Route(f"{base}/figure", figure),
        Route(f"{base}/figure/image", figure_image),
        Route(f"{base}/tools/{{tool}}", tool_call, methods=["POST"]),
        Route(f"{base}/citations", posted("statement", "find_citations", 5), methods=["POST"]),
        Route(f"{base}/check-draft", posted("text", "check_draft", 3), methods=["POST"]),
        Route(f"{base}/pages", pages),
        Route(f"{base}/pages/{{slug}}", page),
        Route(f"{base}/papers/{{citekey}}/pdf", paper_pdf),
        Route(f"{base}/papers/{{citekey}}/similar", paper_similar),
        Route(f"{base}/papers/{{citekey}}/references", paper_references),
        Route(f"{base}/works", work_list),
        Route(f"{base}/works/tags", work_tags),
        Route(f"{base}/works/map", work_map),
        Route(f"{base}/works/map/match", work_map_match),
        Route(f"{base}/works/{{work}}", work_one),
        Route(f"{base}/works/{{work}}/similar", work_similar),
        Route(f"{base}/works/{{work}}/citations", work_citations),
        Route(f"{base}/asset", asset),
    ]
    class _Chunks(io.RawIOBase):
        """What tarfile writes, kept until the stream takes it."""
        def __init__(self) -> None:
            self.parts: list[bytes] = []

        def writable(self) -> bool:
            return True

        def write(self, data) -> int:
            self.parts.append(bytes(data))
            return len(data)

        def take(self) -> bytes:
            out, self.parts = b"".join(self.parts), []
            return out

    def mirror(request):
        """The release's pages for a member's chat (remote.mirror): index.md and every wiki/**/*.md, regular files only,
        as a tar.gz stream (sent a file at a time), with the release id in x-litwik-release."""
        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return fail(404, f"no wiki '{request.path_params['wiki']}'")
        root = Path(wiki.root)

        def stream():
            found = [root / "index.md"]
            pages = root / "wiki"
            if pages.is_dir() and not pages.is_symlink():
                for folder, subfolders, files in os.walk(pages):  # (links to folders are not followed)
                    found += [Path(folder) / f for f in sorted(files) if f.endswith(".md")]
            out = _Chunks()
            with tarfile.open(fileobj=out, mode="w:gz") as tar:
                for path in found:
                    if path.is_symlink() or not path.is_file():
                        continue
                    info = tar.gettarinfo(str(path), arcname=path.relative_to(root).as_posix())
                    if not info.isreg():
                        continue
                    with open(path, "rb") as fh:
                        tar.addfile(info, fh)
                    if chunk := out.take():
                        yield chunk
            yield out.take()

        return StreamingResponse(stream(), media_type="application/gzip", headers={"x-litwik-release": published})

    async def usage_view(request):
        """The published server's usage of one wiki for the Lab servers tab (usage.Usage.dashboard): counts, tool and
        member names, and the most requested works not yet in it. No query arguments and no result text."""
        from starlette.concurrency import run_in_threadpool

        name = request.path_params["wiki"]
        if name not in wikis:
            return fail(404, f"no wiki '{name}'")

        def ingested(key: str) -> bool:  # in the wiki: indexed for search, or on a wiki page
            work = works[name].get(key)
            return work is not None and work.get("stage") in ("search", "wiki")

        return JSONResponse(await run_in_threadpool(usage_log.dashboard, name, ingested))

    if published:
        # `litwik serve`: reads, search and MCP only. Nothing that writes, runs a step, opens a chat, stops the service
        # or opens a dialog on this computer; no map to lay out (/works/map makes one) and no lookup that goes online.
        from mcp.server.transport_security import TransportSecuritySettings

        # the gate is the lab network and the member's token: the MCP mounts check no Host or Origin
        security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        routes = [Route("/api/health", health), Route("/api/wikis", list_wikis),
                  *[r for r in read_routes if r.path != f"{base}/works/map"], Route(f"{base}/mirror", mirror),
                  Route(f"{base}/usage", usage_view)]
        routes += [Mount(f"/mcp/{name}", app=server.streamable_http_app(streamable_http_path="/", transport_security=security))
                   for name, server in servers.items()]
        routes += [Route("/api/{rest:path}", lambda request: fail(404, "no such route"), methods=["GET", "HEAD", "POST", "DELETE"])]
        return members_mod.MembersOnly(Starlette(routes=routes, lifespan=lifespan), networks, members_file)
    routes = [
        Route("/api/health", health),
        Route("/api/service/stop", stop_service, methods=["POST"]),
        Route("/api/choose-folder", choose_folder, methods=["POST"]),
        Route("/api/wikis", list_wikis),
        *read_routes,
        *document_routes,
        *connection_routes,
        *builder_routes,
        *chat_routes(chats, wikis),
    ]
    routes += [Mount("/mcp/_chat", app=chat_server.streamable_http_app(streamable_http_path="/"))]  # (before a wiki's)
    routes += [Mount(f"/mcp/{name}", app=server.streamable_http_app(streamable_http_path="/"))
               for name, server in servers.items()]
    routes += pdfs.routes(wikis, inbox, handed.came)  # the PDFs a wiki needs, and the browser extension's hand-over (pdfs.py)
    routes += runs.routes(wikis)  # the scheduled weekly run: its limits, its discovery schedule, what it did (runs.py)
    routes += lookup.routes(wikis)  # a work found by its PMID, DOI, PMC id or OpenAlex id, as typed in a search (lookup.py)
    routes += [Route("/api/{rest:path}", lambda request: fail(404, "no such route")),
               Route("/{path:path}", app_file)]
    # the local token check first; then the lab server wikis' reads, search and MCP go to their servers (remote.Relay)
    return LocalOnly(remote_mod.Relay(Starlette(routes=routes, lifespan=lifespan)), port)


def open_when_up(port: int, wait: float = 120.0) -> bool:
    """`litwik service --open`: open the app in the default browser once this service answers with its token."""
    token = servicetoken.ensure()
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        state = servicetoken.probe(port, token)
        if state == "ok":
            if servicetoken.open_in_browser(servicetoken.entry_url(port, token)):
                return True
            print("  --open: no private folder the browser can read was found: run `litwik open --print` and paste "
                  "the address into your browser", flush=True)
            return False
        if state == "other":
            print(f"  --open: {servicetoken.describe(state, port)}", flush=True)
            return False
        time.sleep(0.5)
    return False


SERVER: list = []  # the uvicorn server main() runs, so the stop route can ask it to exit


def stop_soon(delay: float = 0.3) -> None:
    """Ask the running service to exit once the current answer has gone out: the way Ctrl+C does, so open chats end,
    running steps are stopped and the inbox watcher closes (the lifespan's shutdown)."""
    loop = asyncio.get_running_loop()
    if SERVER:
        loop.call_later(delay, setattr, SERVER[0], "should_exit", True)
    else:  # served by something other than main() (a test's server): the signal that server takes as Ctrl+C
        import signal

        loop.call_later(delay, os.kill, os.getpid(), signal.SIGINT)


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve this machine's wikis to the app (JSON) and to agents (MCP).")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--only", action="append", metavar="NAME", help="serve only this wiki (repeatable)")
    parser.add_argument("--open", action="store_true", help="open the app in the default browser once the service is up")
    parser.add_argument("--online", action="store_true",
                        help="keep asking Hugging Face once the models are downloaded (a model that is not pinned then gets its newest files)")
    parser.add_argument("--idle", type=float, metavar="MINUTES",
                        help="let the models go after this many minutes without a search (default 3; 0 keeps them loaded)")
    parser.add_argument("--no-filing", action="store_true",
                        help="leave PDFs that land in a wiki's raw/inbox/ where they are (default: file them as they arrive)")
    parser.add_argument("--no-schedule", action="store_true",
                        help="start no updates at the wikis' set times (default: each wiki's library and pages are updated on their schedules)")
    args = parser.parse_args()
    wikis = served_wikis(args.only, none_is_fine=not args.only)
    STAY_ONLINE[0] = args.online
    # Offline from the start when every model is in the cache (the usual case); otherwise the start-up downloads the
    # missing ones, with their progress in the app, and goes offline after (create_app's warm-up).
    first = next(iter(wikis.values()), None)
    with contextlib.suppress(SystemExit):
        first = config.load(config.find(os.environ["LITWIK_WIKI"])) if os.environ.get("LITWIK_WIKI") else first
    hf = os.environ.get("HF_HOME") or (first.hf_home if first else None)
    if not args.online and wikis and all(install.cached(m, hf) for w in wikis.values() for m in (w.embed_model, w.rerank_model)):
        if "HF_HUB_OFFLINE" not in os.environ:  # (marked as litwik's own, for the models only: get_xpdf.downloads_off)
            os.environ |= {"HF_HUB_OFFLINE": "1", "LITWIK_HF_OFFLINE_SELF": "1"}
    import uvicorn

    from . import agents as agent_mod, remote as remote_mod

    # with no wiki yet, the app opens on making the first one, and the rest of the service starts when it exists; the
    # lab server wikis are read through remote.Relay from the start, and chats on them run here (FirstRun)
    app = (create_app(wikis, args.port, file_inbox=not args.no_filing, docx_copies=True, scheduler=not args.no_schedule) if wikis
           else LocalOnly(remote_mod.Relay(FirstRun(args.port, not args.no_filing, scheduler=not args.no_schedule)), args.port))
    if args.idle is not None:
        from . import search as search_mod

        search_mod.IDLE_MINUTES = max(0.0, args.idle)
    print(f"litwik service {__version__} on http://127.0.0.1:{args.port}  "
          f"(wikis: {', '.join(wikis) or 'none yet: the app opens on making the first one'})", flush=True)
    for name in wikis:
        print(f"  MCP for {name}: http://127.0.0.1:{args.port}/mcp/{name}/", flush=True)
    # (the token itself is never printed here: this output may go to a log that others can read)
    print(f"  every request needs the token in {servicetoken.path()}: open the app with `litwik open`"
          + ("" if args.port == DEFAULT_PORT else f" --port {args.port}")
          + " (`litwik open --print` for a browser on another computer, through an SSH tunnel)", flush=True)
    # the models the installed Claude Code offers move with its updates: read again now, away from the start
    threading.Thread(target=agent_mod.refresh_claude_models, daemon=True).start()
    if args.open:
        # once the service answers: through a private page on Linux and macOS (servicetoken.handoff), never on a
        # browser's command line, which every account can read; the address is not printed (this output may go to a log)
        threading.Thread(target=open_when_up, args=(args.port,), daemon=True).start()
    # an answer still streaming may hold the exit for 5 s at most
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning", timeout_graceful_shutdown=5))
    SERVER[:] = [server]
    server.run()
    return 0


def serve_main(argv: list[str] | None = None) -> int:
    """`litwik serve`: serve the current release in DIR (`litwik release --to DIR`) to the lab members on the networks
    given: reads, search and MCP only, each request with the member's own token (`litwik members`)."""
    parser = argparse.ArgumentParser(prog="litwik serve", description=(
        "Serve the current release of a wiki (made with `litwik release --to DIR`) to lab members: reads, search and "
        "MCP only, from the networks given, each request with a member's token (`litwik members add NAME`)."))
    parser.add_argument("--release", required=True, metavar="DIR", help="the release folder `litwik release --to` wrote")
    parser.add_argument("--allow", required=True, action="append", metavar="CIDR",
                        help="a network the members' computers are on, such as 10.230.10.192/27 (repeatable)")
    parser.add_argument("--host", default="0.0.0.0", help="the address to listen on (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--idle", type=float, metavar="MINUTES",
                        help="let the models go after this many minutes without a search (default 3; 0 keeps them loaded)")
    args = parser.parse_args(argv)
    to = Path(args.release).expanduser()
    # The release becomes the active wiki before anything that reads the active wiki (common.py, which release.py
    # imports) is imported: so `current` is read once here to name it, and release.current then checks that name.
    try:
        named = (to / "current").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        named = ""
    toml = to / "releases" / named / "wiki.toml"
    if not named or "/" in named or "\\" in named or not toml.is_file():
        print(f"no release in {to}: run litwik release --to {to}", file=sys.stderr)
        return 1
    os.environ["LITWIK_WIKI"] = str(toml)
    from . import members, release
    from . import search as search_mod

    rid = release.current(to)
    if rid is None or rid != named:
        print(f"no release in {to}: run litwik release --to {to}", file=sys.stderr)
        return 1
    try:
        wiki = config.load(toml)
    except config.ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if not wiki.read_only:
        print(f"{toml} is not a published release", file=sys.stderr)
        return 1
    fd, temp = tempfile.mkstemp(prefix=".serving.", suffix=".tmp", dir=to)  # so a later release keeps this one
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(rid + "\n")
        os.replace(temp, to / "serving")
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    if args.idle is not None:  # else the default: the models are let go when idle, as in `litwik service`
        search_mod.IDLE_MINUTES = max(0.0, args.idle)
    import uvicorn

    app = create_app({wiki.name: wiki}, args.port, published=rid, networks=args.allow, members_file=members.default_file())
    print(f"serving {wiki.title} (release {rid}) on http://{args.host}:{args.port} to {', '.join(args.allow)}", flush=True)
    server = uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=5))
    SERVER[:] = [server]
    server.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())

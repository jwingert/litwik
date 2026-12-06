"""MCP server exposing a wiki's knowledge base to agents, named `<wiki name>-kb` (`ac-kb` for the AC wiki).

`litwik server` runs it over stdio for one wiki (what a wiki's .mcp.json starts). The HTTP service
(service.py) mounts the same server once for every wiki it serves. The tools are the methods of kb.Kb (the papers'
text, and the wiki's pages in the search) and of works.LibraryTools (every work in scope, read or not).

Where the models are. A search needs the embedding model and the reranker: 2.5 GB of the graphics card and about 8 GB
of memory in the process that loads them, of which 5.7 GB stay for as long as the process lives even after the models
are let go (measured 2026-11-23). Every open Claude session has a server of its own, so:

- A session's server loads no model when it starts. Most sessions never search.
- When the litwik service is running on this computer and serves the same wiki, the server passes the tools that need
  the models (FORWARDED) to it, over the service's `/api/wikis/<wiki>/tools/<name>` route. The service runs the very
  same method and the answer comes back as it is, so an agent sees no difference. One process then holds the models
  for every session, and a session's server stays at about half a gigabyte of memory and nothing on the card.
- When no service answers, or it does not serve this wiki, or a call to it fails, the server does the work itself:
  the first search loads the models (some seconds), and they are let go again after ten idle minutes (search.py).

The service is looked for at LITWIK_SERVICE (default http://127.0.0.1:8765, the port `litwik service` uses; "off"
turns the passing off), with the service's token from litwik's folder (servicetoken.py: every request to the service
must show it), read again at each request and sent only to a program on this computer that has first shown, on the same
connection, that it holds the token (another account could be listening on the port while the service is down). It is asked again at most every half minute, so a service started or
stopped while a session is open is noticed. Everything else (passages, papers, figures, the Library's lists) is read from the database by the
session's own server, which needs no model for it.
"""

from __future__ import annotations

import functools
import inspect
import json
import os
import re
import sys
import time
import typing
import urllib.error
import urllib.parse
from collections.abc import Callable
from pathlib import Path

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from . import servicetoken
from .config import Wiki
from .kb import Kb
from .works import LibraryTools, Works

DEFAULT_SERVICE = "http://127.0.0.1:8765"  # service.DEFAULT_PORT
FORWARDED = ("search_literature", "find_citations", "check_draft", "search_works")  # the tools that need the models
LOOK_EVERY = 30.0     # seconds between two looks for the service
LOOK_TIMEOUT = 2.0    # seconds a look may take: a closed port on this computer answers at once, or within a second
CALL_TIMEOUT = 600.0  # seconds a passed call may take (a long draft checked sentence by sentence)


def _description(method) -> str:
    """A method's docstring with one indent level removed: the exact text agents saw when the tools were
    module-level functions."""
    return re.sub(r"\n    ", "\n", method.__doc__ or "")


class Service:
    """The running litwik service, as a session's server uses it: where it is, whether it serves this wiki, and a
    call passed to it. Nothing here raises: when the service cannot do a call, the caller does it itself."""

    def __init__(self, wiki: Wiki, address: str | None = None):
        given = os.environ.get("LITWIK_SERVICE", DEFAULT_SERVICE) if address is None else address
        self.wiki = wiki
        self.address = "" if given.strip().lower() in ("", "off", "0", "no", "none") else given.strip().rstrip("/")
        self.found: bool | None = None
        self.looked = 0.0
        self.passed = 0  # calls the service answered

    def _where(self) -> tuple[str, int, str] | None:
        """(host, port, path prefix) of the service when it is on this computer; None otherwise. The token is sent only
        there (LITWIK_SERVICE could name another computer, where it would let whoever runs that use the owner's service),
        and even there only to a program that shows it holds the token (servicetoken.request)."""
        split = urllib.parse.urlsplit(self.address)
        host = (split.hostname or "").lower()
        if split.scheme != "http" or host not in ("127.0.0.1", "localhost", "::1"):
            return None
        try:
            return host, split.port or 80, split.path.rstrip("/")
        except ValueError:
            return None

    def _send(self, method: str, path: str, timeout: float, body: bytes | None = None, headers: dict | None = None):
        """One request to the service with the token: its JSON answer. urllib.error.HTTPError for an answer that is not
        200, servicetoken.NotOwner when what answers is not the owner's service, OSError when nothing does."""
        where = self._where()
        if where is None:
            raise servicetoken.NotOwner(f"{self.address} is not on this computer: the service's token is not sent there")
        host, port, prefix = where
        status, data = servicetoken.request(port, method, prefix + path, body=body, timeout=timeout, host=host,
                                            headers={"Accept": "application/json", **(headers or {})})
        if status != 200:
            raise urllib.error.HTTPError(self.address + path, status, data[:200].decode("utf-8", "replace"), None, None)
        return json.loads(data)

    def _get(self, path: str, timeout: float):
        return self._send("GET", path, timeout)

    def serves(self) -> bool:
        """Whether a service is up that serves this very wiki (the same folder, not only the same name) and takes
        tool calls. Looked up at most every LOOK_EVERY seconds."""
        if not self.address:
            return False
        if self.found is not None and time.monotonic() - self.looked < LOOK_EVERY:
            return self.found
        self.looked, was, why = time.monotonic(), self.found, "no litwik service for this wiki"
        try:  # (the health route alone: it answers at once, where /api/wikis counts every wiki's works first)
            health = self._get("/api/health", LOOK_TIMEOUT)
            folder = (health.get("folders") or {}).get(self.wiki.name)
            self.found = bool(health.get("tools")) and bool(folder) and Path(folder).resolve() == self.wiki.root.resolve()
        except servicetoken.NotOwner as exc:  # (its token was not sent)
            self.found, why = False, f"not passing searches to {self.address}: {exc} (another account's program, or a service with another LITWIK_HOME)"
        except urllib.error.HTTPError as exc:
            self.found = False
            if exc.code == 401:
                why = f"the litwik service at {self.address} refused this session's token (its token changed just now?)"
        except Exception:  # noqa: BLE001 - no service, an older one, or something else on that port
            self.found = False
        if self.found != was:  # to the session's log, never to stdout: that is the protocol's
            print(f"litwik server: {'passing searches to the litwik service at ' + self.address if self.found else why + '; searching here'}",
                  file=sys.stderr, flush=True)
        return self.found

    def call(self, name: str, arguments: dict) -> tuple[bool, object]:
        """Pass one tool call to the service: (True, its result), or (False, None) when it could not be passed."""
        if not self.serves():
            return False, None
        body = json.dumps(arguments, ensure_ascii=False).encode("utf-8")
        try:  # (the program on the port shows again that it is the service, on the connection the call then goes over)
            result = self._send("POST", f"/api/wikis/{urllib.parse.quote(self.wiki.name, safe='')}/tools/{name}", CALL_TIMEOUT, body,
                                {"Content-Type": "application/json", "X-Litwik": "1"})["result"]
        except Exception:  # noqa: BLE001 - gone, busy past the wait, or it refused the call: done here instead
            self.found, self.looked = False, time.monotonic()
            return False, None
        self.passed += 1
        return True, result


CARD_FULL = ("the graphics card is out of memory (other programs share it); this search could not run on the "
             "processor either: try again in a minute")


def _card_full(exc: BaseException) -> bool:
    return isinstance(exc, RuntimeError) and "out of memory" in str(exc).lower()


def told(tool):
    """The tool, with a full graphics card named in its error. MCP hides the text of any other error ("Error executing
    tool <name>"), so that file paths do not reach the chat; a full card is the one known cause a chat can act on (wait,
    or search less at once), so it is said (the chats retried blind, 2026-12-03)."""
    @functools.wraps(tool)
    def run(*args, **kwargs):
        try:
            return tool(*args, **kwargs)
        except RuntimeError as exc:
            if _card_full(exc):
                raise ToolError(CARD_FULL) from exc
            raise
    return run


def passed_on(tool, service: Service):
    """The tool, done by the service when it can be and here when it cannot. Its name, description and arguments are
    the tool's own, so the server publishes it unchanged."""
    @functools.wraps(tool)
    def run(*args, **kwargs):
        if not args:  # (a server calls its tools by name; anything else is done here)
            done, result = service.call(tool.__name__, kwargs)
            if done:
                return result
        return tool(*args, **kwargs)
    return run


def _status_of(exc: BaseException) -> int:
    """The usage log's status for a tool call that raised: 503 a full card, 400 bad arguments, 500 anything else."""
    if isinstance(exc, ToolError) and str(exc) == CARD_FULL:
        return 503
    if isinstance(exc, (TypeError, ValueError)):
        return 400
    return 500


def _logged(tool, log: Callable[..., None]):
    """The tool, with each call given to `log` (the published server's usage log, usage.Usage.record): the member, the
    tool, the arguments it received, the status, the time it took and its result. Its signature is the tool's plus
    `ctx` (the request, which MCPServer gives and leaves out of the input schema), so it is published unchanged. A call
    MCP refuses before the tool runs (its input schema) never reaches it and is not logged."""
    name = tool.__name__
    signature = inspect.signature(tool, eval_str=True)
    hints = typing.get_type_hints(inspect.unwrap(tool))

    def run(**kwargs):
        ctx = kwargs.pop("ctx")
        try:
            member = ctx.request_context.request.scope.get("state", {}).get("member", "")
        except (ValueError, AttributeError):  # (a call made outside a request, or with no HTTP request)
            member = ""
        start, status, result = time.monotonic(), 500, None
        try:
            result = tool(**kwargs)
            status = 200
            return result
        except Exception as exc:
            status = _status_of(exc)
            raise
        finally:
            log(member=member, via="mcp", tool=name, arguments=kwargs, status=status,
                ms=int((time.monotonic() - start) * 1000), result=result if status == 200 else None)

    run.__name__ = run.__qualname__ = name
    run.__doc__ = tool.__doc__
    run.__signature__ = signature.replace(parameters=[*signature.parameters.values(),
                                                      inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=Context)])
    run.__annotations__ = dict(hints) | {"ctx": Context}
    return run


def make_server(wiki: Wiki, works: Works | None = None, service: Service | None = None,
                log: Callable[..., None] | None = None) -> MCPServer:
    """An MCP server whose tools answer from this wiki. `works`: the service's own list of the wiki's works, so that
    it is held in memory once. `service`: the running litwik service to pass the tools that need the models to (a
    session's own server gives one; the service's servers do the work themselves). `log`: called once for each tool
    call with member, via, tool, arguments, status, ms and result (the published server's usage log; _logged)."""
    kb = Kb(wiki)
    mcp = MCPServer(f"{wiki.name}-kb")
    for tool in (*kb.tools(), *LibraryTools(works or Works(wiki)).tools()):
        run = told(passed_on(tool, service) if service is not None and tool.__name__ in FORWARDED else tool)
        mcp.add_tool(_logged(run, log) if log is not None else run, description=_description(tool))
    return mcp


CHAT_HEADER = "x-litwik-chat"  # the chat a call to the chats' server is for: ClaudeRuntime._connect sends it
NO_CHAT = {"error": "no such chat"}


def _chat_tool(name: str, method, of_library: bool, current: Callable[[str], tuple[Kb, Works] | None]):
    """One tool of the chats' server: the method `name` of Kb (or of LibraryTools), run on the wiki the chat named in
    the request's X-Litwik-Chat header is on now. Its signature is the method's without `self`, plus `ctx` (the request,
    which MCPServer gives and leaves out of the input schema), so the tool is published as make_server publishes it."""
    signature = inspect.signature(method, eval_str=True)
    hints = typing.get_type_hints(method)

    def run(**kwargs):
        ctx = kwargs.pop("ctx")
        try:
            headers = ctx.headers or {}
        except ValueError:  # (a call made outside a request)
            headers = {}
        found = current(str(headers.get(CHAT_HEADER, "")))
        if found is None:  # an error result: the tool's output schema is not checked against it
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(NO_CHAT))], is_error=True)
        kb, works = found
        return told(getattr(LibraryTools(works) if of_library else kb, name))(**kwargs)

    run.__name__ = run.__qualname__ = name
    run.__doc__ = method.__doc__
    run.__signature__ = signature.replace(parameters=[*list(signature.parameters.values())[1:],
                                                      inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=Context)])
    run.__annotations__ = {k: v for k, v in hints.items() if k != "self"} | {"ctx": Context}
    return run


def make_chat_server(current: Callable[[str], tuple[Kb, Works] | None]) -> MCPServer:
    """The one MCP server the service gives the app's Claude chats, `litwik-kb` (mounted at /mcp/_chat/). Its tools are
    make_server's, with the same names, descriptions and input schemas, but each call answers from the wiki its chat is
    on at that moment: `current(chat id)` gives that wiki's Kb and Works, or None for a chat the service does not hold
    (or whose wiki it no longer serves), which is answered {"error": "no such chat"}. A chat that changes wiki
    (Session.switch) so searches the new wiki without Claude Code being started again."""
    mcp = MCPServer("litwik-kb")
    for names, owner, of_library in ((Kb.TOOLS, Kb, False), (LibraryTools.TOOLS, LibraryTools, True)):
        for name in names:
            method = getattr(owner, name)
            mcp.add_tool(_chat_tool(name, method, of_library, current), description=_description(method))
    return mcp


if __name__ == "__main__":
    from .common import WIKI

    make_server(WIKI, service=Service(WIKI)).run()

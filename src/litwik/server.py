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
turns the passing off). It is asked again at most every half minute, so a service started or stopped while a session
is open is noticed. Everything else (passages, papers, figures, the Library's lists) is read from the database by the
session's own server, which needs no model for it.
"""

from __future__ import annotations

import functools
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from mcp.server.mcpserver import MCPServer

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

    def _get(self, path: str, timeout: float):
        with urllib.request.urlopen(urllib.request.Request(self.address + path, headers={"Accept": "application/json"}), timeout=timeout) as r:
            return json.load(r)

    def serves(self) -> bool:
        """Whether a service is up that serves this very wiki (the same folder, not only the same name) and takes
        tool calls. Looked up at most every LOOK_EVERY seconds."""
        if not self.address:
            return False
        if self.found is not None and time.monotonic() - self.looked < LOOK_EVERY:
            return self.found
        self.looked, was = time.monotonic(), self.found
        try:  # (the health route alone: it answers at once, where /api/wikis counts every wiki's works first)
            health = self._get("/api/health", LOOK_TIMEOUT)
            folder = (health.get("folders") or {}).get(self.wiki.name)
            self.found = bool(health.get("tools")) and bool(folder) and Path(folder).resolve() == self.wiki.root.resolve()
        except Exception:  # noqa: BLE001 - no service, an older one, or something else on that port
            self.found = False
        if self.found != was:  # to the session's log, never to stdout: that is the protocol's
            print(f"litwik server: {'passing searches to the litwik service at ' + self.address if self.found else 'no litwik service for this wiki; searching here'}",
                  file=sys.stderr, flush=True)
        return self.found

    def call(self, name: str, arguments: dict) -> tuple[bool, object]:
        """Pass one tool call to the service: (True, its result), or (False, None) when it could not be passed."""
        if not self.serves():
            return False, None
        body = json.dumps(arguments, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(f"{self.address}/api/wikis/{self.wiki.name}/tools/{name}", data=body,
                                         headers={"Content-Type": "application/json", "X-Litwik": "1"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=CALL_TIMEOUT) as r:
                result = json.load(r)["result"]
        except Exception:  # noqa: BLE001 - gone, busy past the wait, or it refused the call: done here instead
            self.found, self.looked = False, time.monotonic()
            return False, None
        self.passed += 1
        return True, result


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


def make_server(wiki: Wiki, works: Works | None = None, service: Service | None = None) -> MCPServer:
    """An MCP server whose tools answer from this wiki. `works`: the service's own list of the wiki's works, so that
    it is held in memory once. `service`: the running litwik service to pass the tools that need the models to (a
    session's own server gives one; the service's servers do the work themselves)."""
    kb = Kb(wiki)
    mcp = MCPServer(f"{wiki.name}-kb")
    for tool in (*kb.tools(), *LibraryTools(works or Works(wiki)).tools()):
        mcp.add_tool(passed_on(tool, service) if service is not None and tool.__name__ in FORWARDED else tool,
                     description=_description(tool))
    return mcp


if __name__ == "__main__":
    from .common import WIKI

    make_server(WIKI, service=Service(WIKI)).run()

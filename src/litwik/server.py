"""MCP server exposing a wiki's knowledge base to agents, named `<wiki name>-kb` (`ac-kb` for the AC wiki).

`litwik server` runs it over stdio for one wiki (what a wiki's .mcp.json starts). The HTTP service
(service.py) mounts the same server once for every wiki it serves. The tools are the methods of kb.Kb (the papers'
text, and the wiki's pages in the search) and of works.LibraryTools (every work in scope, read or not).
"""

from __future__ import annotations

import re
import threading

from mcp.server.mcpserver import MCPServer

from .config import Wiki
from .kb import Kb
from .search import embedder
from .works import LibraryTools, Works


def _description(method) -> str:
    """A method's docstring with one indent level removed: the exact text agents saw when the tools were
    module-level functions."""
    return re.sub(r"\n    ", "\n", method.__doc__ or "")


def make_server(wiki: Wiki, works: Works | None = None) -> MCPServer:
    """An MCP server whose tools answer from this wiki. `works`: the service's own list of the wiki's works, so that
    it is held in memory once."""
    kb = Kb(wiki)
    mcp = MCPServer(f"{wiki.name}-kb")
    for tool in (*kb.tools(), *LibraryTools(works or Works(wiki)).tools()):
        mcp.add_tool(tool, description=_description(tool))
    return mcp


def _warm(wiki: Wiki) -> None:
    try:
        embedder(wiki.embed_model)
    except Exception:  # noqa: BLE001 - warm-up is best effort; first query loads it otherwise
        pass


if __name__ == "__main__":
    from .common import WIKI

    threading.Thread(target=_warm, args=(WIKI,), daemon=True).start()
    make_server(WIKI).run()

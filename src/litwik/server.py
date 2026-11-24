"""MCP server exposing a wiki's knowledge base to agents, named `<wiki name>-kb` (`ac-kb` for the AC wiki).

`litwik server` runs it over stdio for one wiki (what a wiki's .mcp.json starts). The HTTP service
(service.py) mounts the same server once for every wiki it serves. The tools are the methods of kb.Kb (the papers'
text, and the wiki's pages in the search) and of works.LibraryTools (every work in scope, read or not).

A session's server loads no model when it starts: most sessions never search, and each loaded server held 1.3 GB of the
graphics card and 3.5 GB of memory for as long as its session stayed open. The first search loads the models (some
seconds), and they are let go again after ten idle minutes (search.py, LITWIK_IDLE_MINUTES).
"""

from __future__ import annotations

import re

from mcp.server.mcpserver import MCPServer

from .config import Wiki
from .kb import Kb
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


if __name__ == "__main__":
    from .common import WIKI

    make_server(WIKI).run()

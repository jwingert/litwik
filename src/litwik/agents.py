"""Chat agents for the app: your own Claude Code, or any OpenAI-compatible endpoint.

Two kinds of agent sit behind one interface, so the app's chat pane does not care which is answering:

  claude-code        The Claude Code installed on this machine, driven through the Claude Agent SDK. It runs in the
                     wiki's folder with the wiki's CLAUDE.md and the wiki's knowledge-base tools, as it does in a
                     terminal. litwik never sees a login: the `claude` program uses its own sign-in.
  openai-compatible  Any Chat Completions endpoint: OpenRouter, Ollama, a llama-server such as the one Unsloth
                     starts, LM Studio. litwik runs the tool loop itself and offers the wiki's lookups as tools.
                     These agents read; they do not edit files.

Agents are listed in ~/.litwik/agents.toml, one table per agent, on top of the built-in ones below:

    [agents.openrouter]
    model = "anthropic/claude-sonnet-4.5"     # the default model for this agent
    models = ["...", "..."]                   # optional: the choices to offer

    [agents.my-server]
    kind = "openai-compatible"
    label = "Lab GPU box"
    base_url = "http://10.0.0.5:8000/v1"
    key_env = "LAB_KEY"                       # or key_file = "keys/lab.txt" (relative to ~/.litwik)

A key is read from the named environment variable or file when a request is sent. It is never logged, returned
by a route, or written anywhere.

A chat is a Session. Each turn yields events (dicts with a "type"): start, text (a delta), tool, tool_result,
permission (the agent wants to do something that needs your yes), done, error.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import threading
import time
import tomllib
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from . import config

BUILT_IN: dict[str, dict] = {
    "claude": {"kind": "claude-code", "label": "Claude Code (your own sign-in)", "models": ["", "opus", "sonnet", "haiku"]},
    "openrouter": {"kind": "openai-compatible", "label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1",
                   "key_env": "OPENROUTER_API_KEY", "key_file": "keys/openrouter_key.txt", "needs_key": True},
    "ollama": {"kind": "openai-compatible", "label": "Ollama (local models)", "base_url": "http://127.0.0.1:11434/v1"},
    "llama-server": {"kind": "openai-compatible", "label": "llama-server (local, e.g. started by Unsloth)",
                     "base_url": "http://127.0.0.1:8001/v1"},
}
READ_TOOLS = ["Read", "Grep", "Glob"]                    # Claude Code tools a read-only chat may use without asking
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")
MAX_ROUNDS = 12                                          # tool rounds per turn for an openai-compatible agent
TOOL_RESULT_CHARS = 12_000                               # a tool result is cut to this before it goes to a model
PERMISSION_WAIT_S = 600

CLAUDE_APPEND = """You are running inside the litwik app, in a chat pane beside the user's library and reader. \
The working folder is a literature wiki; its CLAUDE.md is the contract to follow. Use the knowledge-base tools \
(search_literature, get_passage, find_citations, check_draft and the rest) for anything about the papers, quote \
passages verbatim with their passage IDs (for example schneider-2014-corollary-discharge#p12), and say so when the \
corpus does not cover something. The app turns passage IDs and [[page-name]] links into links the user can click. \
The documents the user writes in the app are not Markdown: read one with document_outline (blocks with ids) and change it \
with edit_document, never by editing its draft.html yourself. In text for a document, write citations as [@citekey#p12]."""

OPENAI_SYSTEM = """You are a research assistant inside the litwik app, working on the literature wiki "{title}".

Ground rules:
- Use the tools for anything about the papers. Do not answer about the literature from memory.
- Quote passages verbatim and give their passage IDs (for example schneider-2014-corollary-discharge#p12). The app \
turns those IDs into links.
- The corpus is local. If the tools find nothing, say that this corpus does not cover it; do not invent a source.
- search_literature and get_passage read the papers ingested in full text. search_works covers every work in scope \
by title and abstract only.
- Keep findings and your own interpretation apart. Be concise and technical.
- list_documents and read_document read the drafts the user is writing in the app. When asked for text to put in a \
draft, write it with citations in the form [@citekey#p12], using a passage you have actually read.
- document_outline gives a draft block by block with ids. {editing}"""
READ_ONLY_NOTE = "You can read the wiki, the corpus and the drafts. You cannot change anything in this chat."
EDIT_NOTE = ("In this chat you may change the user's drafts with edit_document: read document_outline first, name blocks by "
             "their ids, and keep each change as small as the request needs. The user is asked to allow every change. You "
             "cannot edit the wiki's own files.")
DOCS_SERVER = "litwik-docs"  # the in-process tools a Claude Code chat gets for the user's documents


# ---------------------------------------------------------------------------------------------- the agents on offer
def agents() -> dict[str, dict]:
    """Built-in agents, changed and extended by [agents.*] in ~/.litwik/agents.toml."""
    out = {name: dict(spec) for name, spec in BUILT_IN.items()}
    path = config.home() / "agents.toml"
    if path.exists():
        with path.open("rb") as f:
            for name, spec in tomllib.load(f).get("agents", {}).items():
                out[name] = out.get(name, {"kind": "openai-compatible", "label": name}) | spec
    return out


def claude_cli() -> str | None:
    """The Claude Code the user installed: the one their sign-in belongs to."""
    for candidate in (Path.home() / ".local" / "bin" / "claude.exe", Path.home() / ".local" / "bin" / "claude"):
        if candidate.is_file():
            return str(candidate)
    return shutil.which("claude")


_CLAUDE_STATUS: list = [0.0, {}]


def claude_status() -> dict:
    """What the installed Claude Code says about its own sign-in, e.g. {"loggedIn": false, "authMethod": "none"}.
    {} when it cannot be asked. Cached for a minute. litwik only reads this answer; signing in is `claude auth login`."""
    if time.time() - _CLAUDE_STATUS[0] < 60:
        return _CLAUDE_STATUS[1]
    cli, status = claude_cli(), {}
    if cli:
        try:
            done = subprocess.run([cli, "auth", "status"], capture_output=True, text=True, timeout=20,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            start = done.stdout.find("{")
            status = json.loads(done.stdout[start:]) if start >= 0 else {}
        except (OSError, subprocess.SubprocessError, ValueError):
            status = {}
    _CLAUDE_STATUS[:] = [time.time(), status if isinstance(status, dict) else {}]
    return _CLAUDE_STATUS[1]


def api_key(spec: dict) -> str:
    """The agent's key from its environment variable or its file under ~/.litwik. '' when there is none."""
    key = os.environ.get(spec.get("key_env") or "", "")
    if not key and spec.get("key_file"):
        path = config.home() / spec["key_file"]
        for candidate in (path, path.with_name(path.name + ".txt")):  # Notepad may add a second .txt
            if candidate.is_file():
                key = candidate.read_text(encoding="utf-8-sig").strip().splitlines()[0].strip() if candidate.stat().st_size else ""
                break
    return key


def _host(url: str) -> str:
    rest = url.split("://", 1)[-1].split("/", 1)[0]
    return rest if rest.startswith("[") else rest.rsplit(":", 1)[0]


def _request(spec: dict, path: str, body: dict | None = None, timeout: float = 60):
    headers = {"Content-Type": "application/json", "User-Agent": "litwik-agent/0.1"}
    key = api_key(spec)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = None if body is None else json.dumps(body).encode("utf-8")
    return urllib.request.urlopen(urllib.request.Request(spec["base_url"].rstrip("/") + path, data=data, headers=headers),
                                  timeout=timeout)


_MODELS: dict[str, tuple[float, list[str]]] = {}


def served_models(name: str, spec: dict) -> list[str]:
    """The models an endpoint lists, cached for a minute. [] when it cannot be reached."""
    cached = _MODELS.get(name)
    if cached and time.time() - cached[0] < 60:
        return cached[1]
    try:
        with _request(spec, "/models", timeout=2.5) as r:
            models = sorted(m["id"] for m in json.load(r).get("data", []) if m.get("id"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError):
        models = []
    _MODELS[name] = (time.time(), models)
    return models


def describe() -> list[dict]:
    """Every agent with whether it can be used right now, and why not when it cannot. Never includes a key."""
    out = []
    for name, spec in agents().items():
        entry = {"id": name, "kind": spec["kind"], "label": spec.get("label", name), "model": spec.get("model", ""),
                 "models": list(spec.get("models", [])), "edits": True,
                 "edit_scope": "the wiki and your documents" if spec["kind"] == "claude-code" else "your documents"}
        if spec["kind"] == "claude-code":
            cli = claude_cli()
            if cli is None:
                note = "Claude Code is not installed on this machine (no `claude` program found)."
            elif claude_status().get("loggedIn") is False:
                note = ("Claude Code is installed but not signed in. Open a terminal, run `claude auth login` and sign in "
                        "with your own Claude account. litwik never handles the sign-in.")
            else:
                note = ""
            entry |= {"available": not note, "local": False, "sends_to": "Anthropic, through your Claude Code", "note": note}
        else:
            host = _host(spec.get("base_url", ""))
            local = host in LOCAL_HOSTS
            has_key = bool(api_key(spec))
            listed = served_models(name, spec) if (local or has_key or not spec.get("needs_key")) else []
            entry["models"] = entry["models"] or listed
            if spec.get("needs_key") and not has_key:
                where = config.home() / spec.get("key_file", f"keys/{name}_key.txt")
                note = (f"Needs an API key: paste it in under Build, Setup (it is kept in {where})"
                        + (f", or set {spec['key_env']}" if spec.get("key_env") else "") + ".")
            elif local and not listed:
                note = f"Nothing is answering at {spec.get('base_url')}. Start the model server first."
            else:
                note = ""
            entry |= {"available": not note, "local": local, "note": note,
                      "sends_to": "this computer only" if local else host}
        out.append(entry)
    return out


# ---------------------------------------------------------------------------------------------- tools for our own loop
class WikiTools:
    """The wiki's lookups as Chat Completions tools: the knowledge base's nine, plus the wiki's pages and the wider
    list of works in scope. Schemas come from the same definitions the MCP server publishes."""

    def __init__(self, wiki: config.Wiki):
        from .kb import Kb
        from .works import Works

        self.wiki, self.kb, self.works = wiki, Kb(wiki), Works(wiki)
        self.calls: dict[str, Callable[..., Any]] = {t.__name__: t for t in self.kb.tools() if t.__name__ != "get_figure"}
        self.calls |= {f.__name__: f for f in (self.get_figure_legend, self.list_wiki_pages, self.read_wiki_page,
                                               self.search_works, self.get_work, self.similar_works,
                                               self.list_documents, self.read_document, self.document_outline)}
        self.writes: dict[str, Callable[..., Any]] = {"edit_document": self.edit_document}  # offered only in a chat that may edit
        self._schemas: dict[bool, list[dict]] = {}

    def get_figure_legend(self, figure_id: str) -> dict:
        """A figure's legend by ID such as 'schneider-2014-corollary-discharge#fig2'. Returns the verbatim legend."""
        row = self.kb.conn().execute("SELECT pid, label, text FROM passages WHERE pid = ? AND kind IN ('figure', 'table')",
                                     (figure_id,)).fetchone()
        return dict(row) if row else {"error": f"no figure {figure_id}; get_paper lists a paper's figure IDs"}

    def list_wiki_pages(self) -> list[dict]:
        """The wiki's own pages (overview, debates, concepts, circuits, methods, syntheses, sources): name, type, title."""
        from .common import frontmatter

        out = []
        for path in sorted((self.wiki.root / "wiki").rglob("*.md")):
            fm = frontmatter(path)
            out.append({"page": path.stem, "type": fm.get("type", ""), "title": fm.get("title", path.stem)})
        return out

    def read_wiki_page(self, page: str) -> dict:
        """One wiki page's Markdown by its name, as list_wiki_pages gives it. Pages cite source pages as [[citekey]]."""
        path = next((p for p in (self.wiki.root / "wiki").rglob("*.md") if p.stem == page), None)
        return {"page": page, "markdown": path.read_text(encoding="utf-8")} if path else {"error": f"no page {page}"}

    def search_works(self, query: str, k: int = 10, tags: list[str] | None = None) -> list[dict]:
        """Works in scope ranked by how close their title and abstract are to the query, including works not yet
        ingested. `tags` narrows the list (for example ['species/mouse', 'state/arousal']). Returns titles, not passages."""
        return self.works.listing(q=query, tags=tags, limit=max(1, min(k, 30)))["items"]

    def get_work(self, work_id: str) -> dict:
        """One work in scope by the id search_works returns: abstract, tags, links and how it was screened."""
        return self.works.get(work_id) or {"error": f"no work {work_id}"}

    def similar_works(self, work_id: str, k: int = 10) -> list[dict]:
        """The works in scope closest to this one by title and abstract."""
        return self.works.similar(work_id, max(1, min(k, 30))) or []

    def list_documents(self) -> list[dict]:
        """The documents the user is writing in the app: name, title, length and when each was last changed."""
        from .documents import Documents

        return Documents(self.wiki).listing()

    def read_document(self, document: str) -> dict:
        """One document's draft by the name list_documents gives, as text: headings, paragraphs, lists and tables in
        Markdown, without the fonts and spacing the document carries. Citations look like [@citekey] or, with the
        supporting passage, [@citekey#p12]. A footnote is written where its number stands, as ^[the note's text]."""
        from . import richdoc
        from .documents import DocumentError, Documents

        try:
            d = Documents(self.wiki).get(document)
        except DocumentError as exc:
            return {"error": str(exc)}
        return {"document": d["id"], "title": d["title"], "markdown": richdoc.to_markdown(richdoc.parse(d["html"])),
                "cited": [r["key"] for r in d["refs"]]}

    def document_outline(self, document: str) -> dict:
        """A document block by block, each with the id that edit_document's operations name: {id, kind, text}. Text is
        Markdown with citations as [@citekey#p12]. A footnote appears twice: where its number stands in its block,
        as ^[the note's text], and right after that block as an entry of its own (kind "footnote 3") whose id names
        the note. Also lists the image files the document holds. Read this before changing a document, and again
        after a change that replaced one block by several."""
        from .documents import DocumentError, Documents

        try:
            return Documents(self.wiki).outline(document)
        except DocumentError as exc:
            return {"error": str(exc)}

    def edit_document(self, document: str, operations: list[dict]) -> dict:
        """Change a document the user is writing. `operations` is a list, applied in order, all or none:
        {"op": "insert", "after": block id or "start" or "end", "markdown": "..."} adds paragraphs, headings, lists or a
        pipe table; {"op": "replace", "block": id, "markdown": "..."} rewrites one block, which keeps its formatting;
        {"op": "delete", "block": id}; {"op": "cite", "block": id, "after": "words of that block", "citation":
        "[@citekey#p12; @other]"} adds a citation after those words; {"op": "footnote", "block": id, "after": "words of
        that block", "markdown": "the note's text"} adds a footnote whose number stands after those words; {"op":
        "figure", "after": id or "start" or "end", "figure": "citekey#fig2" (a figure of the corpus) or "file":
        "figures/name.png", "caption": "...", "width": 60, "wrap": "none", "left" or "right"} inserts a picture with its
        caption. A footnote has its own id in the outline: "replace" with that id rewrites the note, "delete" removes
        it, "cite" adds a citation inside it. Markdown is plain: **bold**, *italic*, # headings, - lists, citations as
        [@citekey#p12] from passages you have read, and a footnote in place as ^[the note's text]; a block you
        rewrite without its ^[...] loses that note. Block ids come from document_outline. The draft as it stood is
        kept in the document's history."""
        from .documents import DocumentError, Documents

        try:
            return Documents(self.wiki).edit(document, operations, "agent")
        except DocumentError as exc:
            return {"error": str(exc)}

    def describe_edit(self, arguments: dict) -> str:
        """What an edit_document call would do, in words, for the person asked to allow it."""
        from .documents import Documents

        return Documents(self.wiki).describe_edit(str(arguments.get("document", "")), arguments.get("operations") or [])

    async def schemas(self, may_edit: bool = False) -> list[dict]:
        if may_edit not in self._schemas:
            from mcp.server.mcpserver import MCPServer

            server = MCPServer("litwik-agent-tools")
            for fn in (*self.calls.values(), *(self.writes.values() if may_edit else ())):
                server.add_tool(fn, description=" ".join((fn.__doc__ or "").split()))
            self._schemas[may_edit] = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                                         "parameters": t.input_schema}} for t in await server.list_tools()]
        return self._schemas[may_edit]

    def call(self, name: str, arguments: dict, may_edit: bool = False) -> tuple[bool, str]:
        """Run one tool. Returns (ok, text for the model), cut to a sane length."""
        fn = self.calls.get(name) or (self.writes.get(name) if may_edit else None)
        if fn is None:
            return False, f"no tool named {name}" + (" in a read-only chat" if name in self.writes else "")
        try:
            text = json.dumps(fn(**arguments), ensure_ascii=False, default=str)
        except TypeError as exc:  # the model passed arguments the tool does not take
            return False, f"bad arguments for {name}: {exc}"
        except Exception as exc:  # noqa: BLE001 - the model gets the failure and can try something else
            return False, f"{name} failed: {type(exc).__name__}: {exc}"
        if len(text) > TOOL_RESULT_CHARS:
            text = text[:TOOL_RESULT_CHARS] + f' ... [cut: {len(text) - TOOL_RESULT_CHARS} more characters; ask for less at a time]'
        return True, text


# ---------------------------------------------------------------------------------------------- runtimes
Emit = Callable[[dict], None]


class OpenAIRuntime:
    """Our own tool loop against a Chat Completions endpoint, streamed."""

    def __init__(self, session: "Session"):
        self.session = session
        self.tools = WikiTools(session.wiki)
        self.may_edit = session.mode == "edit"
        self.messages: list[dict] = [{"role": "system", "content": OPENAI_SYSTEM.format(
            title=session.wiki.title, editing=EDIT_NOTE if self.may_edit else READ_ONLY_NOTE)}]
        self.stop = threading.Event()

    async def _permit(self, name: str, arguments: dict, emit: Emit) -> bool:
        """Ask the user to allow one change to a document; wait for the answer in the pane."""
        request_id = uuid.uuid4().hex[:12]
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.session.pending[request_id] = future
        description = await asyncio.to_thread(self.tools.describe_edit, arguments)
        emit({"type": "permission", "request_id": request_id, "tool": name, "input": arguments,
              "title": f"Change the document {arguments.get('document', '')}", "description": description})
        try:
            return bool(await asyncio.wait_for(future, PERMISSION_WAIT_S))
        except asyncio.TimeoutError:
            return False
        finally:
            self.session.pending.pop(request_id, None)

    def _stream_once(self, schemas: list[dict], emit: Emit) -> tuple[str, list[dict], dict]:
        """One model call. Text deltas are emitted as they arrive; returns the text, the tool calls and the usage."""
        body = {"model": self.session.model, "messages": self.messages, "tools": schemas, "stream": True}
        text, calls, usage = [], {}, {}
        with _request(self.session.spec, "/chat/completions", body, timeout=300) as response:
            for raw in response:
                if self.stop.is_set():
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except ValueError:
                    continue
                if chunk.get("error"):
                    raise RuntimeError(str(chunk["error"].get("message", chunk["error"]))[:500])
                usage = chunk.get("usage") or usage
                for choice in chunk.get("choices", []):
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        text.append(delta["content"])
                        emit({"type": "text", "delta": delta["content"]})
                    for call in delta.get("tool_calls") or []:
                        slot = calls.setdefault(call.get("index", 0), {"id": "", "name": "", "arguments": ""})
                        slot["id"] = call.get("id") or slot["id"]
                        fn = call.get("function") or {}
                        slot["name"] = fn.get("name") or slot["name"]
                        slot["arguments"] += fn.get("arguments") or ""
        return "".join(text), [calls[i] for i in sorted(calls)], usage

    async def run(self, text: str, emit: Emit) -> None:
        self.stop.clear()
        self.messages.append({"role": "user", "content": text})
        schemas = await self.tools.schemas(self.may_edit)
        started, usage = time.perf_counter(), {}
        for _ in range(MAX_ROUNDS):
            try:
                content, calls, usage = await asyncio.to_thread(self._stream_once, schemas, emit)
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:400]
                emit({"type": "error", "message": f"{self.session.agent} answered {exc.code}: {detail}"})
                return
            except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
                emit({"type": "error", "message": f"{self.session.agent}: {exc}"})
                return
            message: dict = {"role": "assistant", "content": content or None}
            if calls:
                message["tool_calls"] = [{"id": c["id"] or f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                                          "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}} for c in calls]
            self.messages.append(message)
            if not calls or self.stop.is_set():
                break
            for call in message["tool_calls"]:
                name = call["function"]["name"]
                try:
                    arguments = json.loads(call["function"]["arguments"] or "{}")
                except ValueError:
                    arguments = None
                emit({"type": "tool", "id": call["id"], "name": name, "input": arguments if arguments is not None else {}})
                if arguments is None:
                    ok, result = False, "the arguments were not valid JSON"
                elif name in self.tools.writes and self.may_edit and not await self._permit(name, arguments, emit):
                    ok, result = False, "The user did not allow this change."
                else:
                    ok, result = await asyncio.to_thread(self.tools.call, name, arguments, self.may_edit)
                emit({"type": "tool_result", "id": call["id"], "ok": ok, "summary": result[:300]})
                self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        else:
            emit({"type": "text", "delta": f"\n\n(Stopped after {MAX_ROUNDS} rounds of tool use.)"})
        emit({"type": "done", "duration_ms": round((time.perf_counter() - started) * 1000), "usage": usage,
              "stopped": self.stop.is_set()})

    async def interrupt(self) -> None:
        self.stop.set()

    async def close(self) -> None:
        self.stop.set()


class ClaudeRuntime:
    """The user's Claude Code, in the wiki's folder, with the wiki's knowledge-base tools from this service."""

    def __init__(self, session: "Session"):
        self.session = session
        self.client = None
        self.emit: Emit = lambda event: None
        self.streamed = False
        self.tools = WikiTools(session.wiki)

    def _document_tools(self):
        """The document tools as an in-process MCP server for Claude Code: the outline is free to call, a change is not."""
        from claude_agent_sdk import create_sdk_mcp_server, tool

        def answer(result: Any) -> dict:
            failed = isinstance(result, dict) and "error" in result
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)[:TOOL_RESULT_CHARS]}], "is_error": failed}

        @tool("document_outline", " ".join((self.tools.document_outline.__doc__ or "").split()),
              {"type": "object", "properties": {"document": {"type": "string"}}, "required": ["document"]})
        async def outline(args: dict) -> dict:
            return answer(await asyncio.to_thread(self.tools.document_outline, str(args.get("document", ""))))

        @tool("edit_document", " ".join((self.tools.edit_document.__doc__ or "").split()),
              {"type": "object", "properties": {"document": {"type": "string"}, "operations": {"type": "array", "items": {"type": "object"}}},
               "required": ["document", "operations"]})
        async def change(args: dict) -> dict:
            return answer(await asyncio.to_thread(self.tools.edit_document, str(args.get("document", "")), args.get("operations") or []))

        return create_sdk_mcp_server(DOCS_SERVER, tools=[outline, change])

    def _server_name(self) -> str:
        return f"{self.session.wiki.name}-kb"

    async def _ask(self, tool_name: str, input_data: dict, context) -> Any:
        """Claude Code wants to use a tool that is not allowed outright: refuse it in a read-only chat, else ask the user."""
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

        if self.session.mode != "edit":
            return PermissionResultDeny(message="This chat is read-only, so that tool is not available. The user can start "
                                                "a chat that may edit from the app.")
        request_id = uuid.uuid4().hex[:12]
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.session.pending[request_id] = future
        title, description = getattr(context, "title", None) or "", getattr(context, "description", None) or ""
        if tool_name.endswith("edit_document"):  # say in words what would change, not only the JSON
            title = f"Change the document {input_data.get('document', '')}"
            description = await asyncio.to_thread(self.tools.describe_edit, input_data)
        self.emit({"type": "permission", "request_id": request_id, "tool": tool_name, "input": input_data,
                   "title": title, "description": description})
        try:
            allowed = await asyncio.wait_for(future, PERMISSION_WAIT_S)
        except asyncio.TimeoutError:
            allowed = False
        finally:
            self.session.pending.pop(request_id, None)
        return PermissionResultAllow() if allowed else PermissionResultDeny(message="The user did not allow this.")

    async def _connect(self) -> None:
        from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

        wiki, name = self.session.wiki, self._server_name()
        options = ClaudeAgentOptions(
            cwd=str(wiki.root), cli_path=claude_cli(), model=self.session.model or None,
            system_prompt={"type": "preset", "preset": "claude_code", "append": CLAUDE_APPEND},
            # the wiki's own tools come from this service, so the chat shares the loaded models
            mcp_servers={name: {"type": "http", "url": f"{self.session.service_url}/mcp/{self.session.wiki_name}/"},
                         DOCS_SERVER: self._document_tools()},
            strict_mcp_config=True, setting_sources=["project"], include_partial_messages=True,
            # documents written in the app live outside the wiki folder: let Claude Code read (and, when the chat
            # may edit, change) them too
            add_dirs=[str(wiki.documents_dir)] if wiki.documents_dir.is_dir() else [],
            allowed_tools=[*READ_TOOLS, f"mcp__{name}", f"mcp__{DOCS_SERVER}__document_outline"], permission_mode="default",
            can_use_tool=self._ask)
        self.client = ClaudeSDKClient(options)
        await self.client.connect()

    async def run(self, text: str, emit: Emit) -> None:
        from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage

        self.emit = emit
        if self.client is None:
            await self._connect()
        await self.client.query(text)
        self.streamed = False
        async for message in self.client.receive_response():
            if isinstance(message, StreamEvent):
                event = message.event
                if message.parent_tool_use_id is None and event.get("type") == "content_block_delta" \
                        and event.get("delta", {}).get("type") == "text_delta":
                    self.streamed = True
                    emit({"type": "text", "delta": event["delta"].get("text", "")})
            elif isinstance(message, AssistantMessage):
                if message.parent_tool_use_id is not None:
                    continue  # a subagent's own chatter
                for block in message.content:
                    if isinstance(block, ToolUseBlock):
                        emit({"type": "tool", "id": block.id, "name": block.name, "input": block.input})
                    elif isinstance(block, TextBlock) and not self.streamed:
                        emit({"type": "text", "delta": block.text})
                self.streamed = False
            elif isinstance(message, UserMessage) and isinstance(message.content, list):
                for block in message.content:
                    if isinstance(block, ToolResultBlock):
                        content = block.content if isinstance(block.content, str) else json.dumps(block.content, default=str)
                        emit({"type": "tool_result", "id": block.tool_use_id, "ok": not block.is_error, "summary": (content or "")[:300]})
            elif isinstance(message, ResultMessage):
                if message.is_error:
                    emit({"type": "error", "message": message.result or "; ".join(message.errors or []) or message.subtype})
                emit({"type": "done", "duration_ms": message.duration_ms, "usage": message.usage or {},
                      "cost_usd": message.total_cost_usd, "turns": message.num_turns, "stopped": False})

    async def interrupt(self) -> None:
        if self.client is not None:
            with contextlib.suppress(Exception):
                await self.client.interrupt()

    async def close(self) -> None:
        if self.client is not None:
            with contextlib.suppress(Exception):
                await self.client.disconnect()
            self.client = None


# ---------------------------------------------------------------------------------------------- sessions
class Session:
    """One chat. A task of its own owns the agent, because the Claude client must be used from the task that opened it."""

    def __init__(self, wiki_name: str, wiki: config.Wiki, agent: str, spec: dict, model: str, mode: str, service_url: str):
        self.id = uuid.uuid4().hex[:16]
        self.wiki_name, self.wiki, self.agent, self.spec = wiki_name, wiki, agent, spec
        self.model, self.mode, self.service_url = model, mode, service_url
        self.pending: dict[str, asyncio.Future] = {}
        self.busy = False
        self.created = time.time()
        self._loop = asyncio.get_running_loop()
        self._inbox: asyncio.Queue = asyncio.Queue()
        self._events: asyncio.Queue = asyncio.Queue()
        self._runtime = ClaudeRuntime(self) if spec["kind"] == "claude-code" else OpenAIRuntime(self)
        self._task = asyncio.create_task(self._serve())

    def info(self) -> dict:
        return {"id": self.id, "wiki": self.wiki_name, "agent": self.agent, "model": self.model, "mode": self.mode, "busy": self.busy}

    def _put(self, event: dict | None) -> None:
        """Queue an event for the reader of this turn. Safe from a worker thread (the openai-compatible loop streams in
        one), and every event goes the same way so that they keep their order. None ends the turn."""
        self._loop.call_soon_threadsafe(self._events.put_nowait, event)

    async def _serve(self) -> None:
        while True:
            text = await self._inbox.get()
            if text is None:
                await self._runtime.close()
                return
            try:
                await self._runtime.run(text, self._put)
            except Exception as exc:  # noqa: BLE001 - the chat reports the failure and stays usable
                self._put({"type": "error", "message": f"{type(exc).__name__}: {exc}"[:600]})
            finally:
                self._put(None)

    async def turn(self, text: str) -> AsyncIterator[dict]:
        """Send one message and yield the agent's events until its turn ends."""
        if self.busy:
            yield {"type": "error", "message": "This chat is still answering the last message."}
            return
        self.busy = True
        while not self._events.empty():
            self._events.get_nowait()
        yield {"type": "start", "session": self.id, "agent": self.agent, "model": self.model, "mode": self.mode}
        await self._inbox.put(text)
        try:
            while True:
                event = await self._events.get()
                if event is None:
                    break
                yield event
        finally:
            self.busy = False

    def answer(self, request_id: str, allow: bool) -> bool:
        future = self.pending.get(request_id)
        if future is None or future.done():
            return False
        future.set_result(allow)
        return True

    async def stop(self) -> None:
        for future in list(self.pending.values()):
            if not future.done():
                future.set_result(False)
        await self._runtime.interrupt()

    async def close(self) -> None:
        await self.stop()
        await self._inbox.put(None)
        with contextlib.suppress(asyncio.TimeoutError, Exception):
            await asyncio.wait_for(self._task, 10)


class Sessions:
    """The chats this service holds. They live in memory and end with the service."""

    def __init__(self, wikis: dict[str, config.Wiki], service_url: str):
        self.wikis, self.service_url = wikis, service_url
        self.sessions: dict[str, Session] = {}

    def open(self, wiki_name: str, agent: str, model: str = "", mode: str = "read") -> Session:
        specs = agents()
        if wiki_name not in self.wikis:
            raise KeyError(f"no wiki '{wiki_name}'")
        if agent not in specs:
            raise KeyError(f"no agent '{agent}' (known: {', '.join(specs)})")
        spec = specs[agent]
        if spec["kind"] != "claude-code":  # these agents never edit the wiki's files; in "edit" they may change your documents
            model = model or spec.get("model", "")
            if not model:
                raise ValueError(f"choose a model for {spec.get('label', agent)}")
        session = Session(wiki_name, self.wikis[wiki_name], agent, spec, model or spec.get("model", ""),
                          "edit" if mode == "edit" else "read", self.service_url)
        self.sessions[session.id] = session
        return session

    async def close(self, session_id: str) -> bool:
        session = self.sessions.pop(session_id, None)
        if session is None:
            return False
        await session.close()
        return True

    async def close_all(self) -> None:
        for session_id in list(self.sessions):
            await self.close(session_id)

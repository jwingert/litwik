"""Tests for the chat agents (agents.py) through the service's routes.

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_agents.py

Nothing here spends anything or needs a sign-in. An OpenAI-compatible agent is tried against a fake endpoint that
this test starts, with the wiki's real tools answering from the AC knowledge base (read only). The Claude Code
agent is tried with a stand-in for the SDK client that plays back real SDK message objects, including a tool that
needs permission. Set LITWIK_TEST_CLAUDE=1 to also send one real, read-only message through your signed-in Claude
Code (it uses your plan). Exit code 0 when every check passes.
"""
from __future__ import annotations

import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
T = Path(tempfile.mkdtemp(prefix="litwik_agents_test_"))
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")  # set before the wiki is read: the document an agent changes lives here
from litwik import config, service, servicetoken  # noqa: E402

AC = config.active()
os.environ["LITWIK_WIKI"] = str(AC.config_path)  # by path from here on: the test moves ~/.litwik, where names are looked up
RESULTS: list[tuple[bool, str]] = []
SECRET = "sk-test-not-a-real-key-7f3a"


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------- a fake OpenAI-compatible endpoint
SEEN: list[dict] = []  # every chat request it received: {"auth": ..., "body": ...}


def sse(handler, chunks: list[dict]) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.end_headers()
    for chunk in chunks:
        handler.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        handler.wfile.flush()
    handler.wfile.write(b"data: [DONE]\n\n")


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        body = json.dumps({"data": [{"id": "fake-1"}, {"id": "fake-2"}]}).encode()
        self.send_response(200 if self.path == "/v1/models" else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append({"auth": self.headers.get("Authorization", ""), "body": body})
        last = body["messages"][-1]
        pictured = any(isinstance(m.get("content"), list) for m in body["messages"])
        if pictured and body["model"] == "fake-2":
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error": {"message": "this model does not support image input"}}')
        elif isinstance(last.get("content"), list):
            sse(self, [{"choices": [{"delta": {"content": f"I see {sum(part['type'] == 'image_url' for part in last['content'])} picture."}}]}])
        elif last["role"] == "user" and "look at the figure" in last["content"]:
            arguments = json.dumps({"document": "agent-draft", "file": "Figures/fig1.png"})
            sse(self, [{"choices": [{"delta": {"role": "assistant", "tool_calls": [
                {"index": 0, "id": "call_view", "type": "function", "function": {"name": "view_linked_image", "arguments": arguments}}]}}]},
                       {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}])
        elif last["role"] == "user" and "could not be shown" in last["content"]:
            sse(self, [{"choices": [{"delta": {"content": "I cannot see pictures."}}]}])
        elif last["role"] == "user" and "boom" in last["content"]:
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error": {"message": "rate limited for the test"}}')
        elif last["role"] == "user" and "search" in last["content"]:
            call = {"index": 0, "id": "call_1", "type": "function", "function": {"name": "search_papers", "arguments": ""}}
            sse(self, [{"choices": [{"delta": {"role": "assistant", "tool_calls": [call]}}]},
                       {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '{"query": "locomotion suppresses'}}]}}]},
                       {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ' tone responses", "k": 2}'}}]}}]},
                       {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}])
        elif last["role"] == "user" and "add a sentence" in last["content"]:
            arguments = json.dumps({"document": "agent-draft", "operations": [
                {"op": "insert", "after": "end", "markdown": "Movement **suppresses** responses [@schneider-2014-corollary-discharge#p7]."}]})
            sse(self, [{"choices": [{"delta": {"role": "assistant", "tool_calls": [
                {"index": 0, "id": "call_edit", "type": "function", "function": {"name": "edit_document", "arguments": arguments}}]}}]},
                       {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}])
        elif last["role"] == "tool" and last.get("tool_call_id") == "call_edit":
            sse(self, [{"choices": [{"delta": {"content": "Changed." if '"applied"' in last["content"] else "Not changed."}}]}])
        elif last["role"] == "tool" and not last["content"].startswith("["):  # the tool was refused: no passages to build on
            sse(self, [{"choices": [{"delta": {"content": "That tool was not available."}}]}])
        elif last["role"] == "tool":
            pid = json.loads(last["content"])[0]["pid"]
            sse(self, [{"choices": [{"delta": {"content": "Locomotion suppresses tone-evoked responses "}}]},
                       {"choices": [{"delta": {"content": f"({pid})."}}]},
                       {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 11, "completion_tokens": 7}}])
        else:
            sse(self, [{"choices": [{"delta": {"content": "You are welcome."}}]}])


FAKE_PORT = free_port()
fake = http.server.ThreadingHTTPServer(("127.0.0.1", FAKE_PORT), Fake)
threading.Thread(target=fake.serve_forever, daemon=True).start()

# agents are read from ~/.litwik/agents.toml: point that home at a temp folder for the test
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["FAKE_KEY"] = SECRET
(T / "home").mkdir()
(T / "home" / "agents.toml").write_text(
    f'[agents.fake]\nkind = "openai-compatible"\nlabel = "Fake endpoint"\nbase_url = "http://127.0.0.1:{FAKE_PORT}/v1"\n'
    'key_env = "FAKE_KEY"\nmodel = "fake-1"\n', encoding="utf-8")

# ---------------------------------------------------------------- the service
PORT = free_port()
BASE = f"http://127.0.0.1:{PORT}"
import uvicorn  # noqa: E402

app = service.create_app({"ac": AC}, PORT)
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
from litwik import agents, keyfiles  # noqa: E402  (after create_app settled the process's wiki)


def call(path: str, body: dict | None = None, method: str | None = None, headers: dict | None = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()} | (headers or {}))
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def turn(session_id: str, text: str, on_event=None, knowledge: str | None = None, mode: str | None = None) -> list[dict]:
    """Send a message and read the event stream to its end."""
    req = urllib.request.Request(f"{BASE}/api/agent/sessions/{session_id}/turn",
                                 data=json.dumps({"text": text} | ({"knowledge": knowledge} if knowledge else {}) | ({"mode": mode} if mode else {})).encode(),
                                 headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
    events = []
    with urllib.request.urlopen(req, timeout=300) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        for raw in r:
            line = raw.decode("utf-8").strip()
            if line.startswith("data:"):
                events.append(json.loads(line[5:]))
                if on_event:
                    on_event(events[-1])
    return events


deadline = time.time() + 60
while time.time() < deadline:
    try:
        call("/api/health")
        break
    except (urllib.error.URLError, ConnectionError):
        time.sleep(0.2)

print("== 1. The agents on offer")
agents.claude_status = lambda: {"loggedIn": False, "authMethod": "none"}
status, listed = call("/api/agents")
by_id = {a["id"]: a for a in listed}
check(status == 200 and {"claude", "openrouter", "ollama", "llama-server", "fake"} <= set(by_id), "built-in agents and the one from agents.toml are listed")
check(by_id["fake"]["available"] and by_id["fake"]["models"] == ["fake-1", "fake-2"] and by_id["fake"]["local"]
      and by_id["fake"]["edit_scope"] == "your documents and this wiki's setup" and by_id["claude"]["edit_scope"] == "the wiki, its setup and your documents",
      "an endpoint that answers is available, with the models it lists and what it may change when allowed to edit")
check(not by_id["openrouter"]["available"] and "openrouter_key.txt" in by_id["openrouter"]["note"] and by_id["openrouter"]["sends_to"] == "openrouter.ai",
      "OpenRouter without a key says where the key goes")
check(not by_id["ollama"]["available"] and "Start the model server" in by_id["ollama"]["note"], "a local server that is not running says so")
check(not by_id["claude"]["available"] and "claude auth login" in by_id["claude"]["note"] and "no sign-in for Claude" in by_id["claude"]["note"]
      and by_id["claude"]["label"] == "Claude (your own sign-in)" and "Claude Code" not in json.dumps([a["label"] for a in listed]),
      "Claude on a Claude Code that is not signed in says how to sign in, and that litwik has no sign-in of its own; no agent is called Claude Code")
check("claude-api" in by_id and by_id["claude-api"]["kind"] == "claude-code" and by_id["claude-api"]["full"]
      and (by_id["claude-api"]["available"] or "API key" in by_id["claude-api"]["note"]) and by_id["claude-api"]["sends_to"] == "Anthropic, with your own API key",
      "Claude with an API key is listed beside it, and says what it needs while it has no key")
agents.claude_status = lambda: {"loggedIn": True, "authMethod": "claude.ai"}
check({a["id"]: a for a in call("/api/agents")[1]}["claude"]["available"], "Claude on a signed-in Claude Code is available")
check(SECRET not in json.dumps(listed), "no key appears in the listing")

print("\n== 2. An OpenAI-compatible agent with the wiki's tools")
status, chat = call("/api/wikis/ac/agent/sessions", {"agent": "fake"})
check(status == 200 and chat["model"] == "fake-1" and chat["mode"] == "read", "a chat opens with the agent's default model, read-only unless asked otherwise")
events = turn(chat["id"], "search what locomotion does to tone responses")
kinds = [e["type"] for e in events]
check(kinds[0] == "start" and kinds[-1] == "done" and "error" not in kinds, f"the turn streams start ... done ({len(events)} events)")
tool = next((e for e in events if e["type"] == "tool"), {})
result = next((e for e in events if e["type"] == "tool_result"), {})
check(tool.get("name") == "search_papers" and tool.get("input") == {"query": "locomotion suppresses tone responses", "k": 2},
      "the tool call is put together from its streamed pieces")
check(result.get("ok") and result.get("id") == tool.get("id") and '"pid"' in result.get("summary", ""), "the tool runs on the real knowledge base")
text = "".join(e["delta"] for e in events if e["type"] == "text")
pid = json.loads(SEEN[1]["body"]["messages"][-1]["content"])[0]["pid"]
check(text == f"Locomotion suppresses tone-evoked responses ({pid})." and "#" in pid, "the answer streams as text, built on the tool's result")
check(SEEN[0]["auth"] == f"Bearer {SECRET}" and SEEN[0]["body"]["model"] == "fake-1" and SEEN[0]["body"]["stream"] is True,
      "the endpoint received the key and the model")
names = [t["function"]["name"] for t in SEEN[0]["body"]["tools"]]
SETUP = {"setup_status", "read_scope", "read_questions", "try_search"}  # the wiki's setup, read by any chat (buildtools.py)
SETUP_CHANGES = {"save_scope", "save_questions", "save_checks"}
check(len(names) == 29 and {"search_papers", "search_wiki", "check_draft", "read_wiki_page", "search_works", "read_document", "document_outline",
                            "list_linked_files", "read_linked_file", "search_linked_files", "view_linked_image",
                            "library_overview", "list_works", "get_work", "similar_works", "switch_wiki"} | SETUP <= set(names)
      and "get_figure" not in names and "search_literature" not in names and "edit_document" not in names and not SETUP_CHANGES & set(names),
      "it was offered the 29 read-only tools, with one search for the papers and one for the wiki, the Library's five, the setup's four, switch_wiki, and none that changes anything")
check("cannot change anything" in SEEN[0]["body"]["messages"][0]["content"], "and told that this chat is read-only")
check(SEEN[0]["body"]["messages"][0]["role"] == "system" and AC.title in SEEN[0]["body"]["messages"][0]["content"], "with a system prompt naming the wiki")
check(events[-1].get("usage") == {"prompt_tokens": 11, "completion_tokens": 7}, "usage is reported at the end")

print("\n== 2b. Which knowledge system a message is put to: the wiki, the papers, or the model's choice")
import asyncio  # noqa: E402

kt = agents.WikiTools(AC)
wiki_set, paper_set = set(kt.offered("wiki")), set(kt.offered("papers"))
LINKED = {"list_linked_files", "read_linked_file", "search_linked_files", "view_linked_image"}
check(wiki_set == {"search_wiki", "list_wiki_pages", "read_wiki_page", "corpus_stats", "library_overview", "list_documents", "read_document",
                   "document_outline", "switch_wiki"} | LINKED | SETUP
      and {"search_papers", "get_passage", "get_paper", "find_citations", "check_draft", "search_works", "list_works", "corpus_stats",
           "read_document"} <= paper_set
      and not paper_set & {"search_wiki", "read_wiki_page", "list_wiki_pages"} and set(kt.offered("auto")) == wiki_set | paper_set
      and len(kt.offered("auto")) == 29, "each choice has its tools: the wiki's three, the papers' twelve, and fourteen that belong to neither")
described = {t["function"]["name"]: t["function"]["description"] for t in asyncio.run(kt.schemas(False, "auto"))}
check(described["search_wiki"].startswith("THE WIKI.") and described["search_papers"].startswith("THE PAPERS.")
      and all("Best for:" in described[n] for n in ("search_wiki", "search_papers", "read_wiki_page", "list_wiki_pages", "search_works")),
      "with the model choosing, each system's tools say which system they are and what they are best for")
# the Library: every work in scope, read or not
over = kt.library.library_overview()
check(over["works_in_scope"] == sum(over["by_stage"].values()) > 0 and set(over["by_stage"]) == set(over["stages"]) == {"scope", "fulltext", "search", "wiki"}
      and over["tags"] and over["years"][0] <= over["years"][1],
      f"the Library's overview counts the works in scope by the stage each has reached ({over['works_in_scope']} works: {over['by_stage']})")
some = kt.library.list_works(stage="wiki", sort="year", limit=5)
from litwik.works import name_words  # noqa: E402

name = max(name_words(some["items"][0]["authors"].split(",")[0].split(" ... ")[0]), key=len) if some["items"] else ""  # a surname
by_author = kt.library.list_works(author=name, limit=40)
check(some["total"] == over["by_stage"]["wiki"] and len(some["items"]) == 5 and all(w["stage"] == "wiki" and w["citekey"] for w in some["items"])
      and [w["year"] for w in some["items"]] == sorted((w["year"] for w in some["items"]), reverse=True)
      and set(some["items"][0]) == {"id", "citekey", "title", "authors", "year", "venue", "cited_by", "stage", "tags"},
      "list_works lists the works at a stage, newest first when asked, each with its id, citekey, authors, stage and tags and no text of the paper")
check(name and by_author["total"] >= 1
      and all(any(word.startswith(name) for a in kt.library.get_work(w["id"])["authors"] for word in name_words(a)) for w in by_author["items"])
      and kt.library.list_works(contains="zzzznotaword")["total"] == 0 and "note" in kt.library.list_works(stage="read")
      and len(kt.library.list_works(limit=500)["items"]) == 40,
      f"it finds the works of an author ({by_author['total']} for {name}), says when nothing matches or a stage is not one, and gives 40 at most")
unread = kt.library.search_works("pupil-linked arousal and sound-evoked responses", k=5, stage="scope")
ok_l, listed_works = kt.call("list_works", {"author": name, "limit": 3}, knowledge="papers")
ok_o, _ = kt.call("library_overview", {}, knowledge="wiki")
ok_x, why = kt.call("list_works", {"author": name}, knowledge="wiki")
check(unread and all(w["stage"] == "scope" and not w["citekey"] and "score" in w for w in unread) and ok_l and json.loads(listed_works)["total"] == by_author["total"]
      and ok_o and not ok_x and "not offered in this turn" in why,
      "search_works can be kept to the works not read yet; the overview is offered whatever the user chose, the lists with the papers")
ok_w, refused = kt.call("search_papers", {"query": "tone"}, knowledge="wiki")
ok_p, found = kt.call("search_papers", {"query": "locomotion suppresses tone responses", "k": 3}, knowledge="papers")
wiki_found = kt.search_wiki("locomotion and tone responses", k=3)
check(not ok_w and "not offered in this turn" in refused and "the wiki's own pages only" in refused and ok_p
      and all(h["layer"] == "paper" for h in json.loads(found)) and wiki_found and all("note" in h or h.get("layer") == "wiki" for h in wiki_found),
      "a tool of the other system is refused with the reason; the papers' search returns passages, the wiki's search pages (or says they are not indexed)")
status, chat_k = call("/api/wikis/ac/agent/sessions", {"agent": "fake"})
at = len(SEEN)
events = turn(chat_k["id"], "search the wiki for what locomotion does", knowledge="wiki")
sent, result = SEEN[at]["body"], next(e for e in events if e["type"] == "tool_result")
check(events[0]["knowledge"] == "wiki" and {t["function"]["name"] for t in sent["tools"]} == wiki_set
      and "the wiki's own pages only" in sent["messages"][0]["content"] and result["ok"] is False and "not offered in this turn" in result["summary"],
      "a message put to the wiki offers the model the wiki's tools only, tells it so, and refuses a paper tool it calls anyway")
at = len(SEEN)
events = turn(chat_k["id"], "search the papers for the same", knowledge="papers")
sent, result = SEEN[at]["body"], next(e for e in events if e["type"] == "tool_result")
check(events[0]["knowledge"] == "papers" and {t["function"]["name"] for t in sent["tools"]} == paper_set
      and "the papers' own text only" in sent["messages"][0]["content"] and result["ok"] is True, "the same chat can put its next message to the papers")
at = len(SEEN)
events = turn(chat_k["id"], "and now you choose")
sent = SEEN[at]["body"]
bad = urllib.request.Request(f"{BASE}/api/agent/sessions/{chat_k['id']}/turn", data=json.dumps({"text": "x", "knowledge": "everything"}).encode(),
                             headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
try:
    urllib.request.urlopen(bad, timeout=30)
    bad_status = 200
except urllib.error.HTTPError as exc:
    bad_status = exc.code
check(events[0]["knowledge"] == "auto" and len(sent["tools"]) == 29 and "Two knowledge systems" in sent["messages"][0]["content"] and bad_status == 400,
      "with no choice the model gets every tool and is told what each system is best for; an unknown choice is refused")


class _Chat:  # the little a runtime reads from its chat
    wiki, wiki_name, mode, pending, service_url = AC, "ac", "read", {}, BASE


guard = agents.ClaudeRuntime(_Chat())
guard.owner = "tab"  # the guard is called as in a turn from the tab, which the reader has told apart (D24)
guard._classified.set()


def held(choice: str, name: str, args: dict) -> tuple[str, dict | None]:
    guard.knowledge = choice
    out = asyncio.run(guard._guard({"tool_name": name, "tool_input": args}, None, None)).get("hookSpecificOutput", {})
    return out.get("permissionDecision", "pass"), out.get("updatedInput")


def why(choice: str, name: str, args: dict) -> str:
    guard.knowledge = choice
    return asyncio.run(guard._guard({"tool_name": name, "tool_input": args}, None, None))["hookSpecificOutput"]["permissionDecisionReason"]


KB = "mcp__litwik-kb__"
page, paper_file = str(AC.root / "wiki" / "overview.md"), str(AC.root / "raw" / "papers" / "x.xml")
check(all(held("auto", n, a) == ("pass", None) for n, a in ((KB + "find_citations", {"statement": "s"}), ("Read", {"file_path": paper_file}), ("Grep", {"pattern": "x"})))
      and held("wiki", KB + "search_literature", {"query": "q", "papers": ["a"]}) == ("allow", {"query": "q", "layer": "wiki"})
      and held("wiki", KB + "search_literature", {"query": "q", "layer": "wiki"}) == ("pass", None)
      and held("wiki", KB + "find_citations", {"statement": "s"})[0] == "deny" and held("wiki", KB + "get_passage", {"pid": "a-2014#p3"})[0] == "deny"
      and held("wiki", KB + "get_passage", {"pid": "wiki:overview#top"}) == ("pass", None) and held("wiki", KB + "corpus_stats", {}) == ("pass", None)
      and held("wiki", "Read", {"file_path": page}) == ("pass", None) and held("wiki", "Read", {"file_path": paper_file})[0] == "deny"
      and held("wiki", "Grep", {"pattern": "x"}) == ("allow", {"pattern": "x", "path": str(AC.root.resolve() / "wiki")}),
      "Claude Code, asked for the wiki only: its search is kept to the wiki's pages, paper tools and paper files are refused, pages are read freely")
check(held("papers", KB + "search_literature", {"query": "q", "layer": "both", "page_types": ["hub"]}) == ("allow", {"query": "q", "layer": "paper", "page_types": None})
      and held("papers", KB + "search_literature", {"query": "q", "layer": "paper"}) == ("pass", None)
      and held("papers", KB + "find_citations", {"statement": "s"}) == ("pass", None) and held("papers", KB + "get_passage", {"pid": "wiki:overview#top"})[0] == "deny"
      and held("papers", "Read", {"file_path": page})[0] == "deny" and held("papers", "Read", {"file_path": paper_file}) == ("pass", None)
      and held("papers", "Glob", {"pattern": "*.md"}) == ("allow", {"pattern": "*.md", "path": str(AC.root.resolve() / "raw")})
      and held("papers", "Write", {"file_path": page, "content": "x"})[0] == "deny" and held("auto", "Bash", {"command": "ls"})[0] == "deny"
      and "can be asked instead" in why("papers", "Read", {"file_path": page}),
      "asked for the papers only: its search is kept to the papers, the wiki's pages are refused; the choice never grants what the chat's permissions would not")
guard.session.mode = "edit"
check(held("auto", "Write", {"file_path": page, "content": "x"})[0] == "ask" and held("auto", "Write", {"file_path": str(AC.root / "CLAUDE.md"), "content": "x"})[0] == "deny",
      "a chat that may edit is asked about every write (Claude Code would let some through unasked), and never writes the wiki's contract")
guard.session.mode = "read"
again = turn(chat["id"], "thanks")
check("".join(e["delta"] for e in again if e["type"] == "text") == "You are welcome."
      and [m["role"] for m in SEEN[-1]["body"]["messages"]] == ["system", "user", "assistant", "tool", "assistant", "user"],
      "a second message carries the whole conversation")
failed = turn(chat["id"], "boom")
check(any(e["type"] == "error" and "429" in e["message"] and "rate limited" in e["message"] for e in failed) and SECRET not in json.dumps(failed),
      "an endpoint error is reported, without the key")
check(call("/api/wikis/ac/agent/sessions", {"agent": "nope"})[0] == 404 and call("/api/wikis/nope/agent/sessions", {"agent": "fake"})[0] == 404,
      "an unknown agent or wiki is 404")
check(call("/api/wikis/ac/agent/sessions", {"agent": "ollama"})[0] == 400, "an endpoint agent without a model is refused")
check(call(f"/api/agent/sessions/{chat['id']}/turn", {"text": ""})[0] == 400 and call("/api/agent/sessions/nope/turn", {"text": "x"})[0] == 404,
      "an empty message or an unknown chat is refused")
check(call(f"/api/agent/sessions/{chat['id']}", method="DELETE")[0] == 200 and call(f"/api/agent/sessions/{chat['id']}", method="DELETE")[0] == 404,
      "a chat can be closed, once")
check(call("/api/wikis/ac/agent/sessions", {"agent": "fake"}, headers={"Origin": "https://evil.example"})[0] == 403,
      "a page from another site cannot open a chat")

print("\n== 3. An agent that changes a document")
from litwik import documents  # noqa: E402

documents.csl_by_doi = lambda doi: None  # no lookup on the network: the entry is built from what the wiki holds
status, made = call("/api/wikis/ac/documents", {"title": "Agent draft"})
DOC = f"/api/wikis/ac/documents/{made['id']}"
draft_file = Path(made["path"]) / "draft.html"
outline = call(f"{DOC}/outline")[1]
check(made["id"] == "agent-draft" and Path(made["path"]).parent == T / "documents" and [b["kind"] for b in outline["blocks"]] == ["paragraph", "paragraph"] and all(b["id"] for b in outline["blocks"]),
      "a document is read block by block, each with an id")
before = draft_file.read_text(encoding="utf-8")
status, reader = call("/api/wikis/ac/agent/sessions", {"agent": "fake"})
events = turn(reader["id"], "add a sentence about movement to my draft")
result = next((e for e in events if e["type"] == "tool_result"), {})
check(not result.get("ok") and "read-only" in result.get("summary", "") and draft_file.read_text(encoding="utf-8") == before
      and not any(e["type"] == "permission" for e in events), "a read-only chat cannot change a document, and does not ask to")
status, editing = call("/api/wikis/ac/agent/sessions", {"agent": "fake", "mode": "edit"})
check(status == 200 and editing["mode"] == "edit", "a chat that may edit can be opened with any agent")
for answer in (False, True):
    asked: list[dict] = []

    def on_edit(event, answer=answer):
        if event["type"] == "permission":
            asked.append(event)
            threading.Thread(target=call, args=(f"/api/agent/sessions/{editing['id']}/permission", {"request_id": event["request_id"], "allow": answer})).start()

    events = turn(editing["id"], "add a sentence about movement to my draft", on_edit)
    text = "".join(e["delta"] for e in events if e["type"] == "text")
    now = draft_file.read_text(encoding="utf-8")
    if not answer:
        check(len(asked) == 1 and asked[0]["tool"] == "edit_document" and asked[0]["title"] == "Change the document agent-draft"
              and "Insert at the end of the document" in asked[0]["description"] and "Movement **suppresses**" in asked[0]["description"],
              f"the change is put to the user in words first: {asked[0]['description'][:70] if asked else ''}...")
        check(text == "Not changed." and now == before, "refused, the draft is left as it was and the agent is told")
    else:
        check(text == "Changed." and "Movement <strong>suppresses</strong> responses" in now
              and 'data-cite="schneider-2014-corollary-discharge#p7"' in now and now.startswith(before.rstrip("\n")),
              "allowed, the paragraph is added with its formatting and its citation")
names = [t["function"]["name"] for t in SEEN[-1]["body"]["tools"]]
check("edit_document" in names and SETUP_CHANGES <= set(names) and "start_summary" in names and len(names) == 33 and "edit_document" in SEEN[-1]["body"]["messages"][0]["content"],
      "only a chat that may edit is offered the tools that change documents and the wiki's setup, and told how to use them")
versions = call(f"{DOC}/history")[1]
refs = json.loads((Path(made["path"]) / "refs.json").read_text(encoding="utf-8"))
check(len(versions) == 1 and versions[0]["why"] == "before an agent's change" and [r["id"] for r in refs] == ["schneider-2014-corollary-discharge"],
      "the draft as it stood is kept in the document's history, and the cited paper joins the reference list")
restored = call(f"{DOC}/history/restore", {"name": versions[0]["name"]})[1]
check(restored["html"] == before and len(call(f"{DOC}/history")[1]) == 2, "going back to that version restores it, and keeps the one it replaced")
tools = agents.WikiTools(AC)
first = json.loads(tools.call("document_outline", {"document": "agent-draft"})[1])["blocks"][0]["id"]
add_note = {"document": "agent-draft", "operations": [{"op": "footnote", "block": first, "after": "", "markdown": "A note from the agent, *with* emphasis."}]}
check('Add a footnote to the paragraph "Agent draft": "A note from the agent, *with* emphasis."' in tools.describe_edit(add_note),
      "a footnote the agent wants to add is put to the user in words")
ok_read, refused = tools.call("edit_document", add_note)
ok_edit, answer = tools.call("edit_document", add_note, mode="edit")
blocks = json.loads(tools.call("document_outline", {"document": "agent-draft"})[1])["blocks"]
check(not ok_read and "read-only" in refused and ok_edit and json.loads(answer)["applied"] == ["added the footnote"]
      and [b["kind"] for b in blocks] == ["paragraph", "footnote 1", "paragraph"] and blocks[0]["text"] == "Agent draft^[A note from the agent, *with* emphasis.]"
      and blocks[1]["text"] == "A note from the agent, *with* emphasis.",
      "the agent's tool adds a footnote; the outline then shows it in its block and as an entry of its own")
note_id = blocks[1]["id"]
ok_edit, answer = tools.call("edit_document", {"document": "agent-draft", "operations": [{"op": "replace", "block": note_id, "markdown": "Rewritten."},
                                                                                         {"op": "delete", "block": note_id}]}, mode="edit")
check(ok_edit and json.loads(answer)["applied"] == ["rewrote the footnote", "deleted the footnote"] and draft_file.read_text(encoding="utf-8") == before,
      "it can rewrite the footnote by its id and take it out again, which leaves the draft as it was")
described = {t["function"]["name"]: t["function"]["description"] for t in SEEN[-1]["body"]["tools"]}
check('"op": "footnote"' in described["edit_document"] and "^[the note's text]" in described["document_outline"] and "^[the note's text]" in described["read_document"],
      "the tools' own descriptions tell a model how footnotes are read and written")

# the same conversation can be allowed to edit, and stopped again, from one message to the next
status, switched = call("/api/wikis/ac/agent/sessions", {"agent": "fake"})
turn(switched["id"], "thank you")
told_read = "cannot change anything" in SEEN[-1]["body"]["messages"][0]["content"] and "edit_document" not in [t["function"]["name"] for t in SEEN[-1]["body"]["tools"]]
asked = []


def on_switch(event):
    if event["type"] == "permission":
        asked.append(event)
        threading.Thread(target=call, args=(f"/api/agent/sessions/{switched['id']}/permission", {"request_id": event["request_id"], "allow": False})).start()


events = turn(switched["id"], "add a sentence about movement to my draft", on_switch, mode="edit")
first_edit = next(s["body"] for s in SEEN[::-1] if s["body"]["messages"][-1]["role"] == "user")
check(told_read and events[0]["mode"] == "edit" and len(asked) == 1 and "edit_document" in [t["function"]["name"] for t in first_edit["tools"]]
      and "edit_document" in first_edit["messages"][0]["content"] and [m["content"] for m in first_edit["messages"] if m["role"] == "user"][0] == "thank you",
      "a read-only chat that is allowed to edit at its second message asks before the change, and keeps its conversation")
events = turn(switched["id"], "add a sentence about movement to my draft", on_switch, mode="read")
result = next((e for e in events if e["type"] == "tool_result"), {})
check(events[0]["mode"] == "read" and len(asked) == 1 and not result.get("ok") and "read-only" in result.get("summary", ""),
      "made read-only again, it is refused without the user being asked")
status, refused = 0, {}
try:
    turn(switched["id"], "hello", mode="everything")
except urllib.error.HTTPError as exc:
    status, refused = exc.code, json.loads(exc.read() or b"{}")
check(status == 400 and "read, edit, setup or full" in refused.get("error", "") and call(f"/api/agent/sessions/{switched['id']}", method="DELETE")[0] == 200,
      "a mode that is none of the four is refused")

print("\n== 3b. The folders linked to a document: the user's own files, for the chat to read")
from PIL import Image  # noqa: E402

WORK = T / "manuscript" / "Figures"
WORK.mkdir(parents=True)
Image.new("RGB", (400, 200), (30, 120, 90)).save(WORK / "fig1.png")
(WORK / "notes.md").write_text("Bout threshold was 2.5 z.\n", encoding="utf-8")
tools = agents.WikiTools(AC)
check("note" in tools.list_linked_files("agent-draft") and tools.list_linked_files("agent-draft")["folders"] == [],
      "with no folder linked, the tool says so and how one is linked")
status, linked_doc = call(DOC, {"html": None, "folders": [{"path": str(WORK)}]}, "PUT")
listed = tools.list_linked_files("agent-draft")
check(status == 200 and {f["file"]: f["kind"] for f in listed["files"]} == {"Figures/fig1.png": "picture", "Figures/notes.md": "text"},
      "a linked folder's files are listed for the agent by name and kind")
check(tools.read_linked_file("agent-draft", "Figures/notes.md")["text"] == "Bout threshold was 2.5 z.\n"
      and tools.search_linked_files("agent-draft", "threshold")["hits"][0]["file"] == "Figures/notes.md"
      and "error" in tools.read_linked_file("agent-draft", "Figures/../../x.txt") and "error" in tools.read_linked_file("no-such-doc", "Figures/notes.md"),
      "it reads and searches them, and nothing outside them")
seen_before = len(SEEN)
status, looker = call("/api/wikis/ac/agent/sessions", {"agent": "fake"})
events = turn(looker["id"], "look at the figure and say what it shows")
result = next((e for e in events if e["type"] == "tool_result"), {})
shown = SEEN[-1]["body"]["messages"][-1]
check(result.get("ok") and '"width": 400' in result.get("summary", "") and "data" not in result.get("summary", ""),
      "a read-only chat may look at a linked picture: the tool answers with its size, not its bytes")
check(shown["role"] == "user" and [part["type"] for part in shown["content"]] == ["text", "image_url"]
      and shown["content"][1]["image_url"]["url"].startswith("data:image/png;base64,iVBOR") and "Figures/fig1.png" in shown["content"][0]["text"]
      and SEEN[-1]["body"]["messages"][-2]["role"] == "tool",
      "the picture itself follows the tool's answer, as a message the model can see")
check("".join(e["delta"] for e in events if e["type"] == "text") == "I see 1 picture." and events[-1]["type"] == "done", "and the model answers from it")
call(f"/api/agent/sessions/{looker['id']}", method="DELETE")
status, blind = call("/api/wikis/ac/agent/sessions", {"agent": "fake", "model": "fake-2"})
events = turn(blind["id"], "look at the figure and say what it shows")
last_sent = SEEN[-1]["body"]["messages"]
check(not any(e["type"] == "error" for e in events) and "".join(e["delta"] for e in events if e["type"] == "text") == "I cannot see pictures."
      and not any(isinstance(m.get("content"), list) for m in last_sent) and "could not be shown" in last_sent[-1]["content"],
      "a model that takes no pictures is told so in words, and the chat goes on")
events = turn(blind["id"], "thanks")
check("".join(e["delta"] for e in events if e["type"] == "text") == "You are welcome.", "and stays usable afterwards")
call(f"/api/agent/sessions/{blind['id']}", method="DELETE")
call(DOC, {"html": None, "folders": []}, "PUT")

print("\n== 4. The Claude Code agent, with a stand-in for the SDK client")
import claude_agent_sdk  # noqa: E402
from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage  # noqa: E402

OPTIONS: list = []
PROMPTS: list[str] = []
TOLD: list[str] = []  # the instructions file as Claude Code would read it, when it starts
SERVED: list[tuple[str, dict]] = []  # the MCP config file with the service's token, as Claude Code would read it


class StandIn:
    """Plays back what the real client would send for: a streamed sentence, a knowledge-base search, a file write."""

    def __init__(self, options=None, transport=None):
        self.options = options
        self.prompts: asyncio.Queue = asyncio.Queue()
        OPTIONS.append(options)

    async def connect(self, prompt=None) -> None:
        self.connected = True
        TOLD.append(Path(self.options.extra_args["append-system-prompt-file"]).read_bytes().decode("utf-8"))
        served = Path(self.options.extra_args["mcp-config"])
        SERVED.append((str(served), json.loads(served.read_text(encoding="utf-8"))))

    async def query(self, prompt, session_id="default") -> None:
        PROMPTS.append(prompt)
        self.prompts.put_nowait(prompt)

    async def receive_messages(self):
        """Stays open until disconnect: each query is replayed (--replay-user-messages), then answered."""
        while (prompt := await self.prompts.get()) is not None:
            self.prompt = prompt
            yield UserMessage(content=prompt)
            async for message in self.answer():
                yield message

    async def answer(self):
        def delta(text):
            return StreamEvent(uuid="u", session_id="s", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}})

        yield delta("Searching. ")
        yield AssistantMessage(content=[TextBlock(text="Searching. "), ToolUseBlock(id="t1", name="mcp__litwik-kb__search_literature", input={"query": "tone"})],
                               model="stand-in")
        yield UserMessage(content=[ToolResultBlock(tool_use_id="t1", content="[passages]", is_error=False)])
        if "write" in self.prompt:
            verdict = await self.options.can_use_tool("Write", {"file_path": "notes.md", "content": "x"}, None)
            yield AssistantMessage(content=[TextBlock(text=f"Write was {verdict.behavior}.")], model="stand-in")
        if "draft" in self.prompt:
            verdict = await self.options.can_use_tool("mcp__litwik-docs__edit_document", {"document": "agent-draft", "operations": [
                {"op": "delete", "block": "nope"}]}, None)
            yield AssistantMessage(content=[TextBlock(text=f"Edit was {verdict.behavior}.")], model="stand-in")
        yield ResultMessage(subtype="success", duration_ms=5, duration_api_ms=4, is_error=False, num_turns=2, session_id="s",
                            total_cost_usd=0.0, usage={"input_tokens": 3, "output_tokens": 2})

    async def interrupt(self) -> None:
        pass

    async def disconnect(self) -> None:
        self.prompts.put_nowait(None)


real_client = claude_agent_sdk.ClaudeSDKClient
claude_agent_sdk.ClaudeSDKClient = StandIn
status, chat = call("/api/wikis/ac/agent/sessions", {"agent": "claude", "model": "sonnet"})
events = turn(chat["id"], "what suppresses tone responses? then write a note")
o = OPTIONS[-1]
RULES = (AC.root / "CLAUDE.md").read_text(encoding="utf-8").splitlines()[0]
check(Path(o.cwd) == AC.root and o.model == "sonnet" and o.setting_sources == ["user", "project", "local"] and TOLD and RULES not in TOLD[-1]
      and o.include_partial_messages and o.max_turns == agents.CLAUDE_TURNS,
      "Claude Code runs in the wiki's folder with the chosen model, loads the user's and the folder's own shared and local settings (the wiki's "
      "CLAUDE.md among them, so it is not copied into the instructions), and has a cap on turns")
check(o.max_buffer_size == agents.MESSAGE_BYTES == 64 * 1024 * 1024,
      f"a chat reads a message up to 64 MB from Claude Code, so a linked figure it looks at does not end it ({o.max_buffer_size})")
told_file = Path(o.extra_args["append-system-prompt-file"])
check("append" not in o.system_prompt and "\r\n" not in TOLD[-1] and not told_file.exists() and not told_file.parent.exists(),
      "the instructions reach it in a file (as written: no \\r\\n), not on the command line, and the file is gone once it has started")
try:
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport
    from claude_agent_sdk.types import _configure_can_use_tool

    told_file.parent.mkdir(parents=True, exist_ok=True)
    told_file.write_text("x", encoding="utf-8")
    command = SubprocessCLITransport(prompt="", options=_configure_can_use_tool(o))._build_command()
    told_file.unlink()
    told_file.parent.rmdir()
    line = subprocess.list2cmdline(command)
    check(servicetoken.read() not in line and command.count("--mcp-config") == 2,
          "the service's token is not on the command that starts Claude Code, which is given two MCP configs (the token's in a file)")
    check(len(line) < 20_000 and "--append-system-prompt-file" in command and "--append-system-prompt" not in command,
          f"the command that starts Claude Code stays well inside Windows' limit of 32,767 characters ({len(line):,}), with instructions of {len(TOLD[-1]):,} characters")
except ImportError as exc:
    print(f"  (the command's length is not measured: {exc})")
served_at, served = SERVED[-1]
check(served == {"mcpServers": {"litwik-kb": {"type": "http", "url": f"{BASE}/mcp/_chat/",
                                              "headers": {"X-Litwik": "1", "X-Litwik-Chat": chat["id"], **servicetoken.header()}}}}
      and servicetoken.read() and not Path(served_at).exists() and keyfiles.secret(served_at),
      "the chat reaches the wiki's tools on the service with its token, from a file Claude Code reads as it starts (named as a "
      "secret and gone once it has), so the token is not on Claude Code's command line")
check(set(o.mcp_servers) == {"litwik-docs", "litwik-setup"} and o.strict_mcp_config
      and o.allowed_tools == ["Read", "Grep", "Glob", "ToolSearch", "mcp__litwik-kb", "mcp__litwik-docs__document_outline", "mcp__litwik-docs__list_linked_files",
                              "mcp__litwik-docs__read_linked_file", "mcp__litwik-docs__search_linked_files", "mcp__litwik-docs__view_linked_image",
                              "mcp__litwik-docs__switch_wiki",
                              "mcp__litwik-setup__setup_status", "mcp__litwik-setup__read_scope", "mcp__litwik-setup__read_questions",
                              "mcp__litwik-setup__try_search"]
      and "mcp__litwik-docs__edit_document" not in o.allowed_tools and "mcp__litwik-setup__save_scope" not in o.allowed_tools,
      "its knowledge-base tools are this service's, it gets the document and setup tools, and only reading is allowed outright: the wiki, the documents, the linked files, the setup")
check(all(t in o.disallowed_tools for t in ("Bash", "PowerShell", "REPL", "Agent", "Monitor", "CronCreate", "ScheduleWakeup", "RemoteTrigger"))
      and f"Read(**/{keyfiles._anycase('.env')})" in o.disallowed_tools and f"Read(**/{keyfiles._anycase('*_key.txt')})" in o.disallowed_tools
      and "Read(~/.ssh/**)" in o.disallowed_tools and o.tools == agents.CHAT_TOOLS and "Bash" not in o.tools and "WebFetch" not in o.tools
      and o.env.get("CLAUDE_CODE_SIMPLE") == "",
      "it is never offered a shell, code to run, agents of its own or anything that acts later; key files are deny rules, which Claude Code also keeps out of Grep and Glob")
check(o.system_prompt["preset"] == "claude_code" and "litwik" in TOLD[-1] and o.cli_path, "it keeps Claude Code's own prompt and the installed program")
check([e["type"] for e in events] == ["start", "text", "tool", "tool_result", "text", "done"], "its messages become the same events")
check("".join(e["delta"] for e in events if e["type"] == "text") == "Searching. Write was deny." and not any(e["type"] == "permission" for e in events),
      "streamed text is not repeated, and a read-only chat refuses a write without asking")
check(events[-1]["cost_usd"] == 0.0 and events[-1]["turns"] == 2, "the result reports cost and turns")
asked_wiki = turn(chat["id"], "what does the wiki conclude?", knowledge="wiki")
check(PROMPTS[-2] == "what suppresses tone responses? then write a note" and PROMPTS[-1].startswith("[For this question, answer from the wiki's own pages only.")
      and PROMPTS[-1].endswith("what does the wiki conclude?") and asked_wiki[0]["knowledge"] == "wiki" and list(o.hooks) == ["PreToolUse"]
      and o.hooks["PreToolUse"][0].matcher is None and o.hooks["PreToolUse"][0].hooks[0].__name__ == "_guard",
      "a message put to the wiki tells Claude Code so at its head, and every tool it runs passes the guard; a message with no choice is sent as typed")

status, chat = call("/api/wikis/ac/agent/sessions", {"agent": "claude", "mode": "edit"})
for answer in (True, False):
    asked: list[dict] = []

    def on_event(event, answer=answer):
        if event["type"] == "permission":
            asked.append(event)
            threading.Thread(target=call, args=(f"/api/agent/sessions/{chat['id']}/permission",
                                                {"request_id": event["request_id"], "allow": answer})).start()

    events = turn(chat["id"], "write a note", on_event)
    text = "".join(e["delta"] for e in events if e["type"] == "text")
    check(len(asked) == 1 and asked[0]["tool"] == "Write" and asked[0]["input"]["file_path"] == "notes.md"
          and text.endswith(f"Write was {'allow' if answer else 'deny'}."),
          f"a chat that may edit asks first, and the answer '{'allow' if answer else 'deny'}' reaches Claude Code")
asked = []


def on_draft(event):
    if event["type"] == "permission":
        asked.append(event)
        threading.Thread(target=call, args=(f"/api/agent/sessions/{chat['id']}/permission", {"request_id": event["request_id"], "allow": True})).start()


events = turn(chat["id"], "tidy my draft", on_draft)
check(len(asked) == 1 and asked[0]["title"] == "Change the document agent-draft" and asked[0]["description"].startswith("Delete block nope")
      and "".join(e["delta"] for e in events if e["type"] == "text").endswith("Edit was allow."),
      "a change to a document by Claude Code is asked about in words too")
check(call(f"/api/agent/sessions/{chat['id']}/permission", {"request_id": "nope", "allow": True})[0] == 404, "an answer to no question is refused")
status, chat = call("/api/wikis/ac/agent/sessions", {"agent": "claude"})
first = turn(chat["id"], "write a note")
asked = []
second = turn(chat["id"], "write a note", on_event, mode="edit")
third = turn(chat["id"], "write a note", on_event)
fourth = turn(chat["id"], "write a note", mode="read")
check("".join(e["delta"] for e in first if e["type"] == "text").endswith("Write was deny.") and PROMPTS[-4] == "write a note"
      and PROMPTS[-3].startswith("[The user has now allowed this chat to make changes") and PROMPTS[-3].endswith("write a note")
      and PROMPTS[-2] == "write a note" and len(asked) == 2 and second[0]["mode"] == "edit" and third[0]["mode"] == "edit"
      and PROMPTS[-1].startswith("[The user has made this chat read-only again") and fourth[0]["mode"] == "read"
      and "".join(e["delta"] for e in fourth if e["type"] == "text").endswith("Write was deny.") and not any(e["type"] == "permission" for e in fourth),
      "Claude Code is told once when the user lets the chat edit or stops it, asks from then on, and keeps the same conversation")
claude_agent_sdk.ClaudeSDKClient = real_client

print("\n== 5. One real message through your signed-in Claude Code")
if os.environ.get("LITWIK_TEST_CLAUDE") != "1":
    print("  skipped: set LITWIK_TEST_CLAUDE=1 to run it (it uses your Claude plan)")
else:
    agents._CLAUDE_STATUS[0] = 0.0
    del agents.claude_status
    status, chat = call("/api/wikis/ac/agent/sessions", {"agent": "claude"})
    events = turn(chat["id"], "Use the search_literature tool once to find what happens to tone-evoked responses during "
                              "locomotion. Answer in one sentence and include one passage ID.")
    kinds = [e["type"] for e in events]
    text = "".join(e["delta"] for e in events if e["type"] == "text")
    check("error" not in kinds and kinds[-1] == "done", f"the turn completes ({kinds.count('text')} text events)"
          + ("" if "error" not in kinds else ": " + next(e["message"] for e in events if e["type"] == "error")[:200]))
    check(any(e["type"] == "tool" and e["name"].endswith("search_literature") for e in events), "it used the knowledge-base search")
    check("#" in text, f"its answer cites a passage: {text[:160]}")
    call(f"/api/agent/sessions/{chat['id']}", method="DELETE")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
server.should_exit = True
fake.shutdown()
time.sleep(0.5)
shutil.rmtree(T, ignore_errors=True)
sys.exit(0 if passed == len(RESULTS) else 1)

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
from litwik import config, service  # noqa: E402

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
        if last["role"] == "user" and "boom" in last["content"]:
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error": {"message": "rate limited for the test"}}')
        elif last["role"] == "user" and "search" in last["content"]:
            call = {"index": 0, "id": "call_1", "type": "function", "function": {"name": "search_literature", "arguments": ""}}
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
from litwik import agents  # noqa: E402  (after create_app settled the process's wiki)


def call(path: str, body: dict | None = None, method: str | None = None, headers: dict | None = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"} | (headers or {}))
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def turn(session_id: str, text: str, on_event=None) -> list[dict]:
    """Send a message and read the event stream to its end."""
    req = urllib.request.Request(f"{BASE}/api/agent/sessions/{session_id}/turn", data=json.dumps({"text": text}).encode(),
                                 headers={"Content-Type": "application/json"})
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
      and by_id["fake"]["edit_scope"] == "your documents" and by_id["claude"]["edit_scope"] == "the wiki and your documents",
      "an endpoint that answers is available, with the models it lists and what it may change when allowed to edit")
check(not by_id["openrouter"]["available"] and "openrouter_key.txt" in by_id["openrouter"]["note"] and by_id["openrouter"]["sends_to"] == "openrouter.ai",
      "OpenRouter without a key says where the key goes")
check(not by_id["ollama"]["available"] and "Start the model server" in by_id["ollama"]["note"], "a local server that is not running says so")
check(not by_id["claude"]["available"] and "claude auth login" in by_id["claude"]["note"], "Claude Code that is not signed in says how to sign in")
agents.claude_status = lambda: {"loggedIn": True, "authMethod": "claude.ai"}
check({a["id"]: a for a in call("/api/agents")[1]}["claude"]["available"], "signed-in Claude Code is available")
check(SECRET not in json.dumps(listed), "no key appears in the listing")

print("\n== 2. An OpenAI-compatible agent with the wiki's tools")
status, chat = call("/api/wikis/ac/agent/sessions", {"agent": "fake"})
check(status == 200 and chat["model"] == "fake-1" and chat["mode"] == "read", "a chat opens with the agent's default model, read-only unless asked otherwise")
events = turn(chat["id"], "search what locomotion does to tone responses")
kinds = [e["type"] for e in events]
check(kinds[0] == "start" and kinds[-1] == "done" and "error" not in kinds, f"the turn streams start ... done ({len(events)} events)")
tool = next((e for e in events if e["type"] == "tool"), {})
result = next((e for e in events if e["type"] == "tool_result"), {})
check(tool.get("name") == "search_literature" and tool.get("input") == {"query": "locomotion suppresses tone responses", "k": 2},
      "the tool call is put together from its streamed pieces")
check(result.get("ok") and result.get("id") == tool.get("id") and '"pid"' in result.get("summary", ""), "the tool runs on the real knowledge base")
text = "".join(e["delta"] for e in events if e["type"] == "text")
pid = json.loads(SEEN[1]["body"]["messages"][-1]["content"])[0]["pid"]
check(text == f"Locomotion suppresses tone-evoked responses ({pid})." and "#" in pid, "the answer streams as text, built on the tool's result")
check(SEEN[0]["auth"] == f"Bearer {SECRET}" and SEEN[0]["body"]["model"] == "fake-1" and SEEN[0]["body"]["stream"] is True,
      "the endpoint received the key and the model")
names = [t["function"]["name"] for t in SEEN[0]["body"]["tools"]]
check(len(names) == 17 and {"search_literature", "check_draft", "read_wiki_page", "search_works", "read_document", "document_outline"} <= set(names)
      and "get_figure" not in names and "edit_document" not in names, "it was offered the 17 read-only tools, and none that changes anything")
check("cannot change anything" in SEEN[0]["body"]["messages"][0]["content"], "and told that this chat is read-only")
check(SEEN[0]["body"]["messages"][0]["role"] == "system" and AC.title in SEEN[0]["body"]["messages"][0]["content"], "with a system prompt naming the wiki")
check(events[-1].get("usage") == {"prompt_tokens": 11, "completion_tokens": 7}, "usage is reported at the end")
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
check("edit_document" in names and len(names) == 18 and "edit_document" in SEEN[-1]["body"]["messages"][0]["content"],
      "only a chat that may edit is offered the tool that changes documents, and told how to use it")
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
ok_edit, answer = tools.call("edit_document", add_note, may_edit=True)
blocks = json.loads(tools.call("document_outline", {"document": "agent-draft"})[1])["blocks"]
check(not ok_read and "read-only" in refused and ok_edit and json.loads(answer)["applied"] == ["added the footnote"]
      and [b["kind"] for b in blocks] == ["paragraph", "footnote 1", "paragraph"] and blocks[0]["text"] == "Agent draft^[A note from the agent, *with* emphasis.]"
      and blocks[1]["text"] == "A note from the agent, *with* emphasis.",
      "the agent's tool adds a footnote; the outline then shows it in its block and as an entry of its own")
note_id = blocks[1]["id"]
ok_edit, answer = tools.call("edit_document", {"document": "agent-draft", "operations": [{"op": "replace", "block": note_id, "markdown": "Rewritten."},
                                                                                         {"op": "delete", "block": note_id}]}, may_edit=True)
check(ok_edit and json.loads(answer)["applied"] == ["rewrote the footnote", "deleted the footnote"] and draft_file.read_text(encoding="utf-8") == before,
      "it can rewrite the footnote by its id and take it out again, which leaves the draft as it was")
described = {t["function"]["name"]: t["function"]["description"] for t in SEEN[-1]["body"]["tools"]}
check('"op": "footnote"' in described["edit_document"] and "^[the note's text]" in described["document_outline"] and "^[the note's text]" in described["read_document"],
      "the tools' own descriptions tell a model how footnotes are read and written")

print("\n== 4. The Claude Code agent, with a stand-in for the SDK client")
import claude_agent_sdk  # noqa: E402
from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage  # noqa: E402

OPTIONS: list = []


class StandIn:
    """Plays back what the real client would send for: a streamed sentence, a knowledge-base search, a file write."""

    def __init__(self, options=None, transport=None):
        self.options = options
        OPTIONS.append(options)

    async def connect(self, prompt=None) -> None:
        self.connected = True

    async def query(self, prompt, session_id="default") -> None:
        self.prompt = prompt

    async def receive_response(self):
        def delta(text):
            return StreamEvent(uuid="u", session_id="s", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}})

        yield delta("Searching. ")
        yield AssistantMessage(content=[TextBlock(text="Searching. "), ToolUseBlock(id="t1", name="mcp__ac-kb__search_literature", input={"query": "tone"})],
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
        pass


real_client = claude_agent_sdk.ClaudeSDKClient
claude_agent_sdk.ClaudeSDKClient = StandIn
status, chat = call("/api/wikis/ac/agent/sessions", {"agent": "claude", "model": "sonnet"})
events = turn(chat["id"], "what suppresses tone responses? then write a note")
o = OPTIONS[-1]
check(Path(o.cwd) == AC.root and o.model == "sonnet" and o.setting_sources == ["project"] and o.include_partial_messages,
      "Claude Code runs in the wiki's folder, with the wiki's own CLAUDE.md and the chosen model")
check(o.mcp_servers["ac-kb"] == {"type": "http", "url": f"{BASE}/mcp/ac/"} and set(o.mcp_servers) == {"ac-kb", "litwik-docs"} and o.strict_mcp_config
      and o.allowed_tools == ["Read", "Grep", "Glob", "mcp__ac-kb", "mcp__litwik-docs__document_outline"],
      "its knowledge-base tools are this service's, it gets the document tools, and only reading is allowed outright")
check(o.system_prompt["preset"] == "claude_code" and "litwik" in o.system_prompt["append"] and o.cli_path, "it keeps Claude Code's own prompt and the installed program")
check([e["type"] for e in events] == ["start", "text", "tool", "tool_result", "text", "done"], "its messages become the same events")
check("".join(e["delta"] for e in events if e["type"] == "text") == "Searching. Write was deny." and not any(e["type"] == "permission" for e in events),
      "streamed text is not repeated, and a read-only chat refuses a write without asking")
check(events[-1]["cost_usd"] == 0.0 and events[-1]["turns"] == 2, "the result reports cost and turns")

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

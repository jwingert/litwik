"""Tests for an update (updates.py), the steps it chains (jobs.py) and the month's spending limit (spend.py).

Run:  litwik's Python:  python tests/test_updates.py

Everything happens in a temp folder: litwik's own folder (LITWIK_HOME), two wikis made for the test, their knowledge
bases, the spending limit and its ledger. No wiki of this machine is read or written, and nothing leaves the
computer. Two kinds of stand-in:

  the steps      In the first part every step of the chain is a small program that notes that it was called, does what
                 the test tells it to (a line of output, a change to the database, an exit code) and ends. That shows
                 the chain's order, what it skips and why, a failure and Try again, a stop, the screening against a
                 stand-in for `litwik.screen`, and that prefilter, calibration, a full build, `rank` and an agents'
                 re-read are never run by an update.
  the model      In the second part the real tools run (`litwik facets ask`, `litwik.screen accept` and `next`,
                 `litwik.ties apply`, `litwik discover report`) against a decision model that is a small server on this computer. With a
                 price put on it in agents.toml it is billed by use, so the limit can be seen to hold: from the
                 command line, in an update, and in the chat.

Exit code 0 when every check passes.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_updates_test_"))
TOOLS = T / "tools"
TOOLS.mkdir()
REAL_HOME = Path.home() / ".litwik"
REAL_BEFORE = {name: (REAL_HOME / name).read_bytes() if (REAL_HOME / name).is_file() else None for name in ("wikis.toml", "spend.toml", "spend.sqlite")}
os.environ.pop("LITWIK_WIKI", None)  # this suite makes its own wikis
os.environ.pop("LITWIK_SPEND_DIR", None)
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ["PYTHONPATH"] = os.pathsep.join([str(SRC), str(TOOLS), os.environ.get("PYTHONPATH", "")])  # the steps run this checkout's tools
os.environ["STANDIN_DIR"] = str(TOOLS)
os.environ.setdefault("HF_HUB_OFFLINE", "1")
from litwik import builder, config, jobs, runs, schedule, service, servicetoken, spend, updates  # noqa: E402

RESULTS: list[tuple[bool, str]] = []
PY = sys.executable


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


# ---------------------------------------------------------------- the stand-in for a step
(TOOLS / "standin.py").write_text('''
"""A step of the chain, stood in for: notes the call, does what standin.json says for it, and ends."""
import json, os, sqlite3, sys, time
from pathlib import Path

T = Path(os.environ["STANDIN_DIR"])
step, argv = sys.argv[1], sys.argv[2:]
with open(T / "calls.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps({"step": step, "argv": argv}) + "\\n")
plan = json.loads((T / "standin.json").read_text(encoding="utf-8"))
todo = plan.get(step, {})
if isinstance(todo, list):  # one answer per call, the last one again after that
    n = sum(1 for line in open(T / "calls.jsonl", encoding="utf-8") if json.loads(line)["step"] == step) - 1
    todo = todo[min(n, len(todo) - 1)]
if todo.get("sql"):
    conn = sqlite3.connect(plan["db"], timeout=60)
    for sql in todo["sql"]:
        conn.executescript(sql)
    conn.commit()
    conn.close()
for path, text in todo.get("write", {}).items():
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")
time.sleep(todo.get("sleep", 0))
for line in todo.get("print", [f"{step}: done"]):
    print(line)
sys.exit(todo.get("exit", 0))
''', encoding="utf-8")
ORIGINAL = {step["id"]: dict(step) for step in jobs.STEPS}


def stand_in(*keep_real: str) -> None:
    """Every step becomes the stand-in, except the ones named."""
    for step in jobs.STEPS:
        name = step["id"]
        step.clear()
        step.update(ORIGINAL[name])
        if name not in keep_real:
            step.update({"module": "standin", "argv": [name, *ORIGINAL[name]["argv"]]})


def plan(db: Path, **steps) -> None:
    """What the stand-ins do from now on, and a fresh list of calls."""
    (TOOLS / "standin.json").write_text(json.dumps({"db": str(db)} | {k.replace("_", "-"): v for k, v in steps.items()}), encoding="utf-8")
    (TOOLS / "calls.jsonl").write_text("", encoding="utf-8")


def calls() -> list[dict]:
    return [json.loads(line) for line in (TOOLS / "calls.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]


def called() -> list[str]:
    return [c["step"] for c in calls()]


# ---------------------------------------------------------------- a decision model and a chat model on this computer
SEEN: list[dict] = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D102 - quiet
        pass

    def do_POST(self):  # noqa: N802 - the name http.server calls
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        SEEN.append({"path": self.path, "stream": bool(body.get("stream"))})
        if body.get("stream"):  # the chat
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for chunk in ({"choices": [{"delta": {"content": "A short answer."}}]},
                          {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1000, "completion_tokens": 10}}):
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return
        sent = json.loads(body["messages"][1]["content"])
        number = int(sent["paper"]["title"].rsplit(" ", 1)[-1])
        strict = "numbered above 30" in body["messages"][1]["content"].lower()  # a wording of the question that lets in only the later studies
        likely = number % 2 == 1 and (number > 30 or not strict)  # "Sleep study 3": the odd ones are in scope, to this model
        reply = {"choices": [{"message": {"content": json.dumps({"answers": {name: 0.9 if likely else 0.05 if strict else 0.2 for name in sent["questions"]}})}}],
                 "usage": {"prompt_tokens": 210, "completion_tokens": 12}}
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


fake = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=fake.serve_forever, daemon=True).start()
(T / "home").mkdir()
(T / "home" / "agents.toml").write_text(
    f'[agents.local]\nkind = "openai-compatible"\nlabel = "A model on this computer"\nbase_url = "http://127.0.0.1:{fake.server_address[1]}/v1"\n\n'
    f'[agents.priced]\nkind = "openai-compatible"\nlabel = "The same, with a price"\nbase_url = "http://127.0.0.1:{fake.server_address[1]}/v1"\n'
    'price_in_per_m = 100.0\nprice_out_per_m = 0.0\n', encoding="utf-8")

# ---------------------------------------------------------------- a wiki, and the service
TOPIC = "How sleep stages and hippocampal replay consolidate memories in the neocortex."
wiki = builder.create("upd", "Update test", str(T / "wikis" / "upd"), TOPIC, str(T / "kb" / "upd"))
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
BASE = f"http://127.0.0.1:{PORT}"
import uvicorn  # noqa: E402

app = service.create_app({"upd": wiki}, PORT)
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
from litwik import common, screen  # noqa: E402  (bound to the wiki the service was given)


def call(path: str, body: dict | None = None, method: str | None = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


deadline = time.time() + 60
while time.time() < deadline:
    try:
        call("/api/health")
        break
    except (urllib.error.URLError, ConnectionError):
        time.sleep(0.2)
W = "/api/wikis/upd"
DB = T / "kb" / "upd" / "upd.sqlite"


def sql(db: Path, *statements: str) -> None:
    conn = sqlite3.connect(db, timeout=60)
    for statement in statements:
        conn.executescript(statement)
    conn.commit()
    conn.close()


def rows(db: Path, query: str) -> list[tuple]:
    conn = sqlite3.connect(db, timeout=60)
    try:
        return conn.execute(query).fetchall()
    finally:
        conn.close()


def candidates(db: Path, first: int, last: int) -> None:
    sql(db, common.CANDIDATES_DDL, *[
        "INSERT INTO candidates (openalex, doi, title, abstract, year, venue, type, status, found_via, round, cited_by) VALUES "
        f"('W{i}', '10.1/s{i}', 'Sleep study {i}', 'Abstract of sleep study {i}: replay during slow-wave sleep.', {2010 + i}, 'Journal of Sleep', 'article', "
        f"'harvested', 'query:core', 0, {i})" for i in range(first, last + 1)])


def update(body: dict | None = None, wiki_path: str = W, wait: float = 180.0) -> tuple[int, dict]:
    """Start an update and wait for its end: (the status of the start, the page as it then is)."""
    status, page = call(f"{wiki_path}/updates", body or {})
    if status != 200:
        return status, page
    until = time.time() + wait
    while time.time() < until:
        status, page = call(f"{wiki_path}/updates")
        if not page["running"]:
            break
        time.sleep(0.3)
    return 200, page


def steps_of(page: dict) -> list[tuple[str, str]]:
    return [(s["step"], s["state"]) for line in page["lines"] for s in line["steps"]]


def line(page: dict, name: str) -> dict:
    return next(x for x in page["lines"] if x["id"] == name)


print("== 1. The chain is fixed, and what left the app is not in it")
chain = [step for _, step in updates.CHAIN]
check(chain == ["seed", "query", "links", "fetch", "abstracts", "authors", "screening", "ties-collect", "focus-tags-ask", "focus-tags", "ties-apply", "embed",
                "dedupe-links", "dedupe-score", "dedupe-plan", "dedupe-apply", "tags-ask", "tags", "ahead-fetch", "ahead-pdf", "ahead-index", "ahead-tidy", "cutoff",
                "status", "wikiindex", "report", "eval", "lint"]
      and [x for x, _ in updates.CHAIN] == sorted([x for x, _ in updates.CHAIN], key=jobs.LINE_IDS.index)
      and {k: v[0] for k, v in updates.ENTRY_STEP.items()} == {"focus-tags-ask": "tags-ask", "focus-tags": "tags"},
      "one chain in a fixed order: find, screen (the model's verdict, the wiki's focus with the tags it goes by, duplicates, tags), make searchable, "
      "the wiki's pages, the checks")
never = {"build", "rank", "prefilter", "calib-sample", "calib-merge", "calib-report", "screen-labeled", "model-test", "shortlist", "screen-cost", "dedupe-cost",
         "tags-cost", "ahead-plan", "dedupe-preview", "shortlist-preview", "screen-next", "screen-status", "import", "batches"}
check(not never & set(chain) and all(step in jobs.STEP or step == "screening" or step in updates.ENTRY_STEP for step in chain) and "prefilter" not in jobs.STEP
      and not any(s["id"].startswith("calib") for s in jobs.STEPS) and not any("prefilter" in " ".join(s["argv"]) for s in jobs.STEPS),
      "a full build and rank are never in it, previews and estimates are not steps, an agents' re-read is not part of it, and the prefilter and the "
      "calibration sample are not steps of the app at all")

print("\n== 2. A first update does everything that is due, in order, and asks nothing")
status, page0 = call(f"{W}/updates")
check(status == 200 and page0["running"] is False and page0["update"] is None and [x["title"] for x in page0["lines"]] ==
      ["Find new papers", "Screen them", "Make them searchable", "Read them into the wiki", "Check the result"]
      and all(x["state"] == "never" and x["steps"] == [] for x in page0["lines"]) and page0["schedule"]["scheduled"] is False and page0["held"] == []
      and page0["coming"] is None and page0["can_resume"] is False,
      "before any update the page has its five lines, none of them run, and says that this wiki has no scheduled run")
check(page0["schedule"]["library"] == {"on": True, "next": None, "why": "no searches in its scope", "outside": ""}
      and page0["schedule"]["pages"]["on"] is True and dt.datetime.fromisoformat(page0["schedule"]["pages"]["next"]) > dt.datetime.now().astimezone()
      and page0["schedule"]["pages"]["why"] == "", "it says when litwik itself starts next, or why it does not")
call(f"{W}/builder/settings", {"seats": {"decision": {"provider": "openai-compatible", "agent": "local", "model": "fake-model"}}}, "PUT")
call(f"{W}/builder/scope", {"queries": {"openalex": {"core": '"sleep" AND "memory consolidation"'}}}, "PUT")
candidates(DB, 1, 6)
stand_in()
QUESTION = builder.qhash(json.loads((wiki.root / "config" / "facets.json").read_text(encoding="utf-8"))["questions"]["holistic_in_scope"])
ANSWERS = [screen.facets.DDL, "INSERT OR REPLACE INTO facet_qa SELECT openalex, 'holistic_in_scope', '" + QUESTION + "', 'fake-model', "
           "'{\"type\": \"noul\", \"noul\": 0.9}', '' FROM candidates WHERE decision IS NULL AND status != 'parked'"]


def word(inside: list[str], said: dict, extra: list[str] | None = None) -> dict:
    """The stand-in for `litwik.screen accept`: these candidates in scope by the model's word, every other answered one parked."""
    ids = ", ".join(f"'{x}'" for x in inside)
    return {"print": [json.dumps({"cut": 0.5, "model": "fake-model", "without": 0, "waiting": 0} | said)], "sql": [
        f"UPDATE candidates SET decision = 'include', status = 'screened', reason = 'fake-model: 0.90', screened_by = 'model:fake-model', score = 0.9, "
        f"paper_kind = 'primary', updated = '2026-11-24 11:00:00' WHERE openalex IN ({ids or chr(39) + chr(39)})",
        "UPDATE candidates SET status = 'parked', score = 0.1, paper_kind = 'review' WHERE decision IS NULL AND status != 'parked' AND openalex IN "
        "(SELECT openalex FROM facet_qa)", *(extra or [])]}


FREE = "spend: " + json.dumps({"tool": "facets ask --set screen", "what": "papers", "done": 8, "left": 0, "left_usd": 0.0, "usd": 0.0, "limit_usd": 10.0,
                               "month_usd": 0.0, "limit_reached": False, "free": True, "priced": True, "basis": "it runs on this computer"})
AHEAD = "CREATE TABLE IF NOT EXISTS ahead (openalex TEXT PRIMARY KEY, citekey TEXT, state TEXT NOT NULL, file TEXT)"
EMBED = {"sql": ["CREATE TABLE IF NOT EXISTS cand_emb (openalex TEXT PRIMARY KEY, model TEXT, vec BLOB)",
                 "INSERT OR REPLACE INTO cand_emb SELECT openalex, 'm', x'00' FROM candidates WHERE decision = 'include'"]}
FETCH = {"sql": [AHEAD, "INSERT OR IGNORE INTO ahead SELECT openalex, 'w-' || openalex, 'fetched', openalex || '.xml' FROM candidates WHERE decision = 'include' "
                        "AND coalesce(pmcid, '') != ''"]}
INDEX = {"sql": ["UPDATE ahead SET state = 'indexed' WHERE state = 'fetched'"]}
plan(DB,
     query={"print": ["query: 2 new records"], "sleep": 1.2, "sql": [
         "INSERT INTO candidates (openalex, doi, title, abstract, year, venue, type, status, found_via, round) VALUES ('W7', '10.1/s7', 'Sleep study 7', 'About replay.', "
         "2020, 'Journal of Sleep', 'article', 'harvested', 'query:core', 1), ('W8', '10.1/s8', 'Sleep study 8', 'About spindles.', 2021, 'Journal of Sleep', 'article', "
         "'harvested', 'query:core', 1)"]},
     screen={"print": ["ask: 8 papers answered, 0 failed, 0.00M input tokens (nothing is billed)", FREE], "sql": ANSWERS},
     screen_accept=word(["W1", "W2", "W3"], {"in": 3, "parked": 5}, [
         "UPDATE candidates SET pmid = '1001' WHERE openalex = 'W1'", "UPDATE candidates SET pmcid = 'PMC2002' WHERE openalex = 'W2'",
         "UPDATE candidates SET oa_pdf = 'https://example.org/w3.pdf' WHERE openalex = 'W3'"]),
     embed=EMBED, ahead_fetch=FETCH, ahead_pdf={"sql": [AHEAD, "INSERT OR REPLACE INTO ahead VALUES ('W3', NULL, 'no-pdf', NULL)"]}, ahead_index=INDEX,
     status={"sql": ["CREATE TABLE IF NOT EXISTS work_status (openalex TEXT PRIMARY KEY, stage TEXT)"]},
     report={"print": ["decision: {'include': 3}"], "write": {str(wiki.root / "discovery" / "candidates.jsonl"): "{}\n"}})
status, started = call(f"{W}/updates", {})
again = call(f"{W}/updates", {})
by_hand = call(f"{W}/jobs", {"step": "report"})
check(status == 200 and started["running"] is True and started["update"]["state"] == "running" and again[0] == 409 and "already running" in again[1]["error"]
      and by_hand[0] == 409 and "an update is running" in by_hand[1]["error"] and call(f"{W}/pipeline")[1]["held"] == "an update is running on this wiki",
      "Update now starts one update; a second one, or a step started by hand, waits until it has finished")
while call(f"{W}/updates")[1]["running"]:
    time.sleep(0.3)
status, page = call(f"{W}/updates")
check(called() == ["query", "screen", "screen-accept", "embed", "dedupe-links", "dedupe-score", "dedupe-plan", "dedupe-apply", "ahead-fetch", "ahead-pdf",
                   "ahead-index", "status", "wikiindex", "report", "lint"]
      and [c["argv"] for c in calls() if c["step"] in ("screen", "screen-accept")] == [["facets", "ask", "--set", "screen", "--sample", "pool"], ["accept", "--json"]],
      "one click runs the whole chain in its order: the search, the in-scope question, the model's word on it, the grouping of records, the full text, "
      "the status, the pages' index and the checks" + f" (ran: {called()})")
ran = steps_of(page)
check(ran == [("seed", "skipped"), ("query", "done"), ("links", "skipped"), ("fetch", "skipped"), ("abstracts", "skipped"), ("authors", "skipped"),
              ("screen", "done"), ("screen-accept", "done"), ("ties-collect", "skipped"), ("tags-ask", "skipped"), ("tags", "skipped"), ("ties-apply", "skipped"),
              ("embed", "done"), ("dedupe-links", "done"),
              ("dedupe-score", "done"), ("dedupe-plan", "done"),
              ("dedupe-apply", "done"), ("tags-ask", "skipped"), ("tags", "skipped"), ("ahead-fetch", "done"), ("ahead-pdf", "done"), ("ahead-index", "done"),
              ("ahead-tidy", "skipped"), ("cutoff", "skipped"), ("status", "done"), ("wikiindex", "done"), ("report", "done"), ("eval", "skipped"), ("lint", "done")],
      "every entry of the chain is in the record, done or skipped; no step waits for an agent" + f" ({[x for x in ran if x[1] not in ('done', 'skipped')]})")
skipped = {s["step"]: s["why"] for x in page["lines"] for s in x["steps"] if s["state"] == "skipped"}
check(all(skipped.values()) and "every source page" in skipped["seed"] and "no included paper" in skipped["links"] and "no work is in scope yet" in skipped["authors"]
      and "no tag questions" in skipped["tags-ask"] and "no calibration statements" in skipped["cutoff"] and "no gold questions" in skipped["eval"]
      and "names no core topic" in skipped["ties-collect"] and "every work in scope is in focus" in skipped["ties-apply"]
      and [s["why"] for x in page["lines"] for s in x["steps"] if s["entry"].startswith("focus-")]
      == ["the wiki has no focus, so its works are tagged once, after their duplicate records are merged"] * 2,
      "a skipped step says why it had nothing to do (a wiki without a focus never reads reference lists or parks anything for it, and tags its works once)")
check(page["update"]["state"] == "done" and page["update"]["failed"] is None and page["can_resume"] is False
      and line(page, "find")["state"] == "done" and line(page, "find")["summary"] == "2 new candidates (8 in all)"
      and line(page, "screen")["state"] == "done" and "+3 in scope (3 in all)" in line(page, "screen")["summary"] and "+5 left out" in line(page, "screen")["summary"]
      and line(page, "search")["state"] == "done" and line(page, "wiki")["state"] == "done" and line(page, "check")["state"] == "done"
      and "8 candidates: 3 in scope, 5 left out, 0 undecided" in line(page, "check")["summary"] and "lint: done" in line(page, "check")["summary"],
      "each of the five lines says what it did: what came in, what was left out, what the checks said")
word_step = next(s for s in line(page, "screen")["steps"] if s["step"] == "screen-accept")
check(word_step["result"] == {"in": 3, "parked": 5, "without": 0, "waiting": 0, "cut": 0.5, "model": "fake-model"}
      and word_step["said"] == "3 in scope by fake-model's word (a probability of 0.5 or more), 5 parked" and "a paper is in at 0.5 or more" in word_step["why"],
      "the decision model's word settles the screening: what it gives the cut or more is in, the rest is parked, and the record says so")
check([i["id"] for i in page["agent"]["items"]] == ["wiki"] and "3 works in scope have no page in the wiki yet" in page["agent"]["items"][0]["text"]
      and page["agent"]["request"] == jobs.AGENT_REQUESTS["wiki"] and not any(c["step"] in ("screen-next", "import") for c in calls()),
      "no agent reads titles and abstracts in an update; what waits for one is reading the papers into the wiki, as one request for the chat")
toml = tomllib.loads((wiki.root / "wiki.toml").read_text(encoding="utf-8"))
kept = T / "kb" / "upd" / "updates"
check(toml["discovery"]["last_run"] == dt.date.today().isoformat() and len((kept / "history.jsonl").read_text(encoding="utf-8").splitlines()) == 1
      and set(json.loads((kept / "lines.json").read_text(encoding="utf-8"))) == {"find", "screen", "search", "wiki", "check"}
      and json.loads((kept / "marks.json").read_text(encoding="utf-8"))["accept_cut"] == 0.5
      and json.loads((kept / "state.json").read_text(encoding="utf-8"))["state"] == "done",
      "the day of the search is written where the scheduled run keeps it, and the update is kept: its state, the history, what each line last did")
status, rec = call(f"{W}/updates/record/find")
status2, rec2 = call(f"{W}/updates/record/screen")
log_name = next(s["log"] for s in line(page, "find")["steps"] if s["step"] == "query")
status3, log = call(f"{W}/updates/log?file={log_name}")
check(status == 200 and rec["candidates"] == 8 and rec["by_source"] == {"query": 8} and rec["last_search"] == dt.date.today().isoformat() and rec["searches"] == {"OpenAlex": 1}
      and rec["history"][0]["summary"] == "2 new candidates (8 in all)" and status3 == 200 and "query: 2 new records" in log["log"]
      and call(f"{W}/updates/record/nope")[0] == 404 and call(f"{W}/updates/log?file=../../wiki.toml")[0] == 404,
      "a line opens to its record: what came in and from where, each step's output; nothing outside the steps' logs can be read")
check(status2 == 200 and rec2["in_scope"] == 3 and rec2["parked"] == 5 and rec2["excluded_n"] == 0 and rec2["cut"] == 0.5 and rec2["model"] == "fake-model"
      and len(rec2["near"]) == 5 and rec2["near"][0]["score"] == 0.1 and rec2["included"][0]["reason"] == "fake-model: 0.90"
      and rec2["included"][0]["screened_by"] == "model:fake-model" and rec2["rounds"] == [],
      "the screening's record says what was left out and why: the papers the model parked, with its probability, and each paper in scope with its reason")
view = page["coming"]
check(view["in_scope"] == 3 and view["left_out"] == 5 and view["in"][0]["kind"] == "primary" and view["in"][0]["n"] == 3
      and [e["title"] for e in view["in"][0]["examples"]] == ["Sleep study 3", "Sleep study 2", "Sleep study 1"]
      and view["out"][0]["kind"] == "review" and view["out"][0]["examples"][0]["reason"] == "the decision model gave it 0.10",
      "after the first screening the page shows what is coming in and what is left out, by kind, with example titles and reasons: a view, not a question")
status, rec3 = call(f"{W}/updates/record/search")
check(rec3["left"] == [{"state": "no-pdf", "n": 1, "why": "no open PDF could be had, or it was another paper's"}] and rec3["in_scope"] == 3,
      "the full text's record says which works are not searchable, and what was tried")

print("\n== 3. The next updates: the follow-ups that became due, and then nothing")
plan(DB, links={"sql": ["UPDATE candidates SET expanded = 1, links_checked = date('now', 'localtime') WHERE openalex = 'W1'"]},
     authors={"sql": ["CREATE TABLE IF NOT EXISTS work_authors (openalex TEXT PRIMARY KEY, authors TEXT NOT NULL, source TEXT, updated TEXT)",
                      "INSERT OR REPLACE INTO work_authors SELECT openalex, '[]', 'none', '' FROM candidates WHERE decision = 'include'"]})
status, page = update()
check(called() == ["links", "fetch", "authors", "status", "report"] and page["update"]["state"] == "done",
      "the citations of the newly included papers are followed and their authors filled in; the screening, the grouping of records and the full text, "
      "unchanged, are left alone" + f" ({called()})")
why = {s["step"]: s["why"] for x in page["lines"] for s in x["steps"] if s["state"] == "skipped"}
check("searched on " + dt.date.today().isoformat() in why["query"] and "every 4 weeks" in why["query"] and "no candidate is waiting to be screened" in why["screen-accept"]
      and "have not changed since their records were last grouped" in why["dedupe-apply"] and "every work in scope can be compared" in why["embed"]
      and "not tried" in why["ahead-fetch"] and "no page has changed" in why["wikiindex"],
      "and each skipped step says why: when the next search is due, that nobody waits to be screened, that nothing changed")
plan(DB)
status, page = update()
check(called() == [] and page["update"]["state"] == "done" and all(state == "skipped" for _, state in steps_of(page)),
      "an update with nothing to do runs nothing at all")
check(line(page, "find")["state"] == "skipped" and line(page, "find")["summary"] == "" and line(page, "find")["last"]["summary"] == "no new candidates"
      and line(page, "screen")["last"]["summary"].startswith("+3 in scope") and line(page, "find")["last"]["when"],
      "a line that had nothing to do still shows the last result it had")

print("\n== 4. A failure names the line and the reason in words, and Try again goes on from there")
MORE = {"print": ["query: 2 new records"], "sql": [
    "INSERT OR IGNORE INTO candidates (openalex, doi, title, abstract, year, venue, type, status, found_via, round, pmcid) VALUES ('W12', '10.1/s12', 'Sleep study 12', "
    "'About replay.', 2022, 'Journal of Sleep', 'article', 'harvested', 'query:core', 2, 'PMC3003'), ('W13', '10.1/s13', 'Sleep study 13', 'About naps.', 2023, "
    "'Journal of Sleep', 'article', 'harvested', 'query:core', 2, NULL)"]}
after = dict(query=MORE, screen={"print": ["ask: 2 papers answered", FREE], "sql": ANSWERS}, screen_accept=word(["W12"], {"in": 1, "parked": 1}), embed=EMBED,
             ahead_fetch=FETCH, ahead_index=INDEX, report={"print": ["decision: {'include': 4}"]})
plan(DB, dedupe_links={"exit": 1, "print": ["links: 2 preprints to ask about", "Traceback (most recent call last):", "sqlite3.OperationalError: database is locked"]}, **after)
status, page = update({"search": True})
failed = page["update"]["failed"]
check(page["update"]["state"] == "failed" and failed["line"] == "screen" and failed["line_title"] == "Screen them" and failed["label"] == "Look up published versions of preprints"
      and "the knowledge base was busy" in failed["reason"] and "database is locked" in failed["reason"] and page["can_resume"] is True
      and line(page, "screen")["state"] == "failed" and called() == ["query", "screen", "screen-accept", "embed", "dedupe-links"],
      "a failed step stops the update; the page names the line, the step and the reason in words, and nothing after it has run" + f" ({called()}; {failed})")
check(steps_of(page)[-1] == ("dedupe-links", "failed") and "Look up published versions of preprints failed" in line(page, "screen")["summary"]
      and line(page, "find")["state"] == "done", "a search that was asked for runs though none is due; the lines before the failure keep what they did")
failed_id = page["update"]["id"]
plan(DB, **after)
status, page = update({"resume": True})
check(status == 200 and page["update"]["state"] == "done" and page["update"]["resumed"] == failed_id
      and called() == ["dedupe-links", "dedupe-score", "dedupe-plan", "dedupe-apply", "ahead-fetch", "ahead-index", "status", "report"],
      "Try again goes on from the step that failed: nothing before it is done again, everything after it follows" + f" ({called()})")
ran = dict(steps_of(page))
check(ran["query"] == "done" and ran["screen-accept"] == "done" and ran["embed"] == "done" and ran["dedupe-apply"] == "done" and ran["tags-ask"] == "skipped"
      and "+1 in scope (4 in all)" in line(page, "screen")["summary"] and "+1 left out" in line(page, "screen")["summary"],
      "the resumed update's record holds the steps it took over and the ones it ran, and the line says what came in and what was left out")
check("dedupe-apply" in called() and jobs.STEP["dedupe-apply"]["asks"] and jobs.STEP["build"]["asks"] and jobs.STEP["screen-accept"]["asks"] and "build" not in called(),
      "an update takes the model's word and merges duplicate records without asking (those steps ask only when started by hand), and never rebuilds the knowledge base")
everything = [json.loads(x)["steps"] for x in (kept / "history.jsonl").read_text(encoding="utf-8").splitlines()]
check(not {s["step"] for steps in everything for s in steps} & never, "in none of these updates did a build, a rank, a prefilter, a calibration step, a preview or a re-read run")

print("\n== 5. What only the person can supply never stops an update")
candidates(DB, 14, 16)
PARTIAL = "spend: " + json.dumps({"tool": "facets ask --set screen", "what": "papers", "done": 1, "left": 2, "left_usd": 0.05, "usd": 0.02, "limit_usd": 10.0,
                                  "month_usd": 10.0, "limit_reached": True, "free": False, "priced": True, "basis": "a list price"})
plan(DB, screen={"print": ["ask: 1 papers answered", PARTIAL], "sql": [ANSWERS[1] + " AND openalex = 'W14'"]},
     screen_accept=word([], {"in": 0, "parked": 1, "without": 2}), report={"print": ["decision: {'include': 4}"]},
     authors={"sql": ["INSERT OR REPLACE INTO work_authors SELECT openalex, '[]', 'none', '' FROM candidates WHERE decision = 'include'"]})
status, page = update()
money = next((n for n in page["needs"] if n["id"] == "money"), {})
ask_step = next(s for s in line(page, "screen")["steps"] if s["step"] == "screen")
check([c["step"] for c in calls() if c["step"].startswith("screen")] == ["screen", "screen-accept"] and page["update"]["state"] == "done"
      and ask_step["state"] == "partial" and ask_step["spend"]["left"] == 2 and "2 candidates still without a probability" in line(page, "screen")["summary"],
      "at the month's limit the question is asked of as many as fit, the model's word is taken on those, and the others wait")
check(money.get("kind") == "money" and "2 papers" in money.get("text", "") and "$0.05" in money.get("text", "") and money.get("raise_to", 0) > 10
      and "Everything that is free went on" in money["text"] and "would cost about $0.05" in line(page, "screen")["summary"] and dict(steps_of(page))["report"] == "done",
      "money past the limit is listed under Needs you with what the rest would cost and a limit to raise it to; the free parts of the update went on")
status, raised = call("/api/spend", {"monthly_limit_usd": money["raise_to"]}, "PUT")
check(status == 200 and raised["monthly_limit_usd"] == money["raise_to"] and raised["is_set"] is True and "limit at the provider" in raised["note"]
      and tomllib.loads((T / "home" / "spend.toml").read_text(encoding="utf-8"))["monthly_limit_usd"] == money["raise_to"]
      and call("/api/spend", {"monthly_limit_usd": -1}, "PUT")[0] == 400 and call("/api/spend", {"monthly_limit_usd": "ten"}, "PUT")[0] == 400
      and call("/api/spend?wiki=upd")[1]["this_wiki_usd"] == 0.0,
      "one click raises the limit: it is written to litwik's own folder, for every wiki, and the page says a limit at the provider is still worth having")
call(f"{W}/builder/settings", {"seats": {"decision": {"provider": "typesafe", "agent": "", "model": "jev-1.14.0"}}}, "PUT")
plan(DB)
status, page = update()
need = next((n for n in page["needs"] if n["id"] == "decision"), {})
looked = {s["step"]: s for s in line(page, "screen")["steps"]}
check(called() == [] and page["update"]["state"] == "done" and need.get("kind") == "key" and "no key yet" in need.get("text", "")
      and "not screened or tagged" in need["text"] and need["to"] == "agents" and looked["screen"]["state"] == "skipped"
      and "candidates have no probability and are not screened" in looked["screen"]["why"] and looked["screen"].get("needs") == "decision"
      and looked["screen-accept"]["state"] == "skipped",
      "a decision model with no key is listed under Needs you: the question is not asked, the candidates wait, and the update goes on")
setup = {i["id"]: i for i in call(f"{W}/builder/setup")[1]["items"]}
check(setup["decision-model"]["state"] == "missing" and setup["decision-model"]["group"] == "Screening" and "no key yet" in setup["decision-model"]["detail"]
      and "A model on this computer needs no key" in setup["decision-model"]["fix"],
      "Setup asks for a decision model: a wiki cannot be screened without one")
call(f"{W}/builder/settings", {"seats": {"decision": {"provider": "openai-compatible", "agent": "local", "model": "fake-model"}}}, "PUT")
check({i["id"]: i for i in call(f"{W}/builder/setup")[1]["items"]}["decision-model"]["state"] == "ok", "and says so when one is there")

print("\n== 6. An update can be stopped, and goes on from the step it was stopped at")
plan(DB, query={"sleep": 30, "print": ["query: never gets this far"]})
status, started = call(f"{W}/updates", {"search": True})
until = time.time() + 30
while time.time() < until and not any(s["state"] == "running" for x in call(f"{W}/updates")[1]["lines"] for s in x["steps"]):
    time.sleep(0.2)
status, page = call(f"{W}/updates/stop", {})
check(status == 200 and page["running"] is False and page["update"]["state"] == "stopped" and steps_of(page)[-1] == ("query", "stopped") and page["can_resume"] is True
      and call(f"{W}/updates/stop", {})[0] == 409, "Stop ends the step that is running and the update with it; nothing after it runs")
plan(DB, query={"print": ["query: 0 new records"]}, screen={"print": ["ask: 2 papers answered", FREE], "sql": ANSWERS}, screen_accept=word([], {"in": 0, "parked": 2}))
status, page = update({"resume": True})
check(page["update"]["state"] == "done" and called()[:3] == ["query", "screen", "screen-accept"] and dict(steps_of(page))["query"] == "done" and page["can_resume"] is False,
      "and going on starts again at that step, as a search that was asked for")

print("\n== 7. Papers that could go either way are left out and listed, with one click to take one in")
(T / "kb" / "upd" / "ingest").mkdir(parents=True, exist_ok=True)
(T / "kb" / "upd" / "ingest" / "held.jsonl").write_text(
    json.dumps({"openalex": "W1", "citekey": "a-2011-sleep", "title": "Sleep study 1", "why": "split, low confidence: one arm only", "batch": "3", "when": "2026-11-23"}) + "\n"
    + json.dumps({"openalex": "W2", "citekey": "b-2012-sleep", "title": "Sleep study 2", "why": "split, low confidence: a review in part", "batch": "3", "when": "2026-11-23"}) + "\n",
    encoding="utf-8")
status, page = call(f"{W}/updates")
check([(h["openalex"], h["state"]) for h in page["held"]] == [("W1", "left out"), ("W2", "left out")] and page["held"][0]["why"].startswith("split, low confidence")
      and not any(n["id"] == "held" for n in page["needs"]), "the held papers are listed with the readers' reason; they are not asked about")
status, took = call(f"{W}/updates/held", {"openalex": "W2"})
queue = call(f"{W}/runs/queue")[1]["items"]
check(status == 200 and [(h["openalex"], h["state"]) for h in took["held"]] == [("W1", "left out"), ("W2", "taken in")]
      and [(q["openalex"], q["state"]) for q in queue] == [("W2", "queued")] and "could go either way" in queue[0]["note"]
      and call(f"{W}/updates/held", {"openalex": "W99"})[0] == 404,
      "one click takes a paper in: it is queued, and the next run reads it as the person's own choice")

print("\n== 7b. What the lean pages read: how far an update is, the cut, each ended update as one line, and a rebuild on a yes")
status, page = call(f"{W}/updates")
ended = [json.loads(x) for x in (T / "kb" / "upd" / "updates" / "history.jsonl").read_text(encoding="utf-8").splitlines()]
check(page["progress"]["done"] == page["progress"]["total"] == len(updates.CHAIN) and page["progress"]["line"] == "" and page["progress"]["rebuild"] is False
      and [(x["id"], x["done"], x["total"]) for x in page["progress"]["lines"]]
      == [(name, n, n) for name in jobs.LINE_IDS for n in [sum(of == name for of, _ in updates.CHAIN)]],
      "after an update that ended well every entry of the chain is done, counted in all and for each line")
check(page["cut"] == {"value": 0.5, "question": "holistic_in_scope", "default": 0.5}, "the wiki's cut on the in-scope probability, and the question it is kept with")
shorter = json.loads((T / "kb" / "upd" / "updates" / "state.json").read_text(encoding="utf-8"))
check(updates.progress(wiki, shorter | {"done": shorter["done"][:5]})["done"] == len(updates.CHAIN)
      and updates.progress(wiki, shorter | {"state": "failed", "done": shorter["done"][:5]})["done"] == 5,
      "an update that ended well is whole, also when the chain has gained entries since it ran; one that failed counts what it finished")
check([h["id"] for h in page["history"]] == [u["id"] for u in reversed(ended)][:50] and page["history"][0]["state"] == "done"
      and set(page["history"][0]["moved"]) == {"candidates", "in_scope", "searchable", "pages"} and page["history"][-1]["moved"]["in_scope"] == 3
      and [x["id"] for x in page["history"][-1]["lines"]] == ["find", "screen", "search", "wiki", "check"]
      and page["history"][-1]["lines"][0]["summary"] == "2 new candidates (8 in all)" and any(h["state"] == "failed" for h in page["history"]),
      "each ended update is one line, newest first: when, how it ended, what it moved; it opens to what each of its lines did")
check(next(w for w in call("/api/wikis")[1] if w["name"] == "upd")["started"] is True, "a wiki with candidates has started its build, as the app is told")
refused = call(f"{W}/updates", {"rebuild": True})
check(refused[0] == 428 and "wants a yes first" in refused[1]["error"] and call(f"{W}/updates")[1]["running"] is False, "a rebuild is not started on a click alone")
plan(DB, ahead_reindex={"print": ["index: 1 paper again"], "sleep": 1.0})
status, started = call(f"{W}/updates", {"rebuild": True, "confirmed": True})
until = time.time() + 30
while time.time() < until and call(f"{W}/updates")[1]["progress"]["line"] != "rebuild":
    time.sleep(0.1)
during = call(f"{W}/updates")[1]["progress"]
while call(f"{W}/updates")[1]["running"]:
    time.sleep(0.3)
status, page = call(f"{W}/updates")
check([(s["step"], s["state"]) for s in line(page, "search")["steps"]][:2] == [("build", "skipped"), ("ahead-reindex", "done")]
      and called()[0] == "ahead-reindex" and "build" not in called()
      and dict((s["step"], s["why"]) for x in page["lines"] for s in x["steps"])["build"] == "no paper has a source page",
      "with the yes, the update begins by indexing every fetched paper again; a full build of source pages is skipped where there are none")
check(during["rebuild"] is True and during["lines"][0]["id"] == "rebuild" and during["lines"][0]["total"] == 2 and during["line"] == "rebuild"
      and next(x for x in during["lines"] if x["id"] == "search")["total"] == sum(of == "search" for of, _ in updates.CHAIN)
      and during["total"] == len(updates.CHAIN) + 2
      and page["progress"]["done"] == page["progress"]["total"] == len(updates.CHAIN) + 2 and page["update"]["state"] == "done",
      "a rebuild is a stretch of its own, in front of the chain's lines, and the update then goes on as always")
plan(DB)
status, page = update()
check("build" not in called() and "ahead-reindex" not in called() and page["progress"]["rebuild"] is False and page["progress"]["total"] == len(updates.CHAIN)
      and not any(s["step"] in ("build", "ahead-reindex") for x in page["lines"] for s in x["steps"]),
      "the update after it is an ordinary one: nothing is rebuilt unless it is asked for again")

print("\n== 7c. The runs litwik did not do, and what page reading has cost since its set time")


def test_scheduled_outside_only() -> None:
    folder = T / "kb" / "upd" / "runs"
    own = {"started": "2026-12-20T07:00:00-08:00", "ended": "2026-12-20T08:00:00-08:00", "state": "done", "by": "litwik", "papers_ingested": 2}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "history.jsonl").write_text(json.dumps(own) + "\n", encoding="utf-8")
    alone = updates.schedule(wiki)
    outside = {"started": "2026-12-13T07:00:00-08:00", "ended": "2026-12-13T08:00:00-08:00", "state": "done", "papers_ingested": 3}
    (folder / "history.jsonl").write_text(json.dumps(outside) + "\n" + json.dumps(own) + "\n", encoding="utf-8")
    both = updates.schedule(wiki)
    (folder / "history.jsonl").unlink()
    check(alone["scheduled"] is False and alone["next_run"] is None and alone["latest"]["papers_ingested"] == 2 and both["scheduled"] is True
          and both["next_run"] is not None, "a wiki that only litwik reads papers into has no outside run; one run litwik did not do, and it has")


def test_schedule_spent() -> None:
    pieces = T / "kb" / "upd" / "builder" / "pieces.jsonl"
    before = pieces.read_bytes() if pieces.is_file() else None
    chosen = runs.read(wiki)["settings"]["schedule"]
    slot = schedule.slot(runs._now(), chosen["pages_day"], chosen["pages_time"]).replace(tzinfo=None)
    pieces.parent.mkdir(parents=True, exist_ok=True)
    pieces.write_text("".join(json.dumps({"piece": "write:x", "usd": usd, "at": (slot + dt.timedelta(seconds=s)).isoformat()}) + "\n" for usd, s in ((9.0, -60), (3.0, 1))),
                      encoding="utf-8")
    got = updates.schedule(wiki)["pages"]
    pieces.unlink()
    pieces.mkdir()  # there, and not to be read
    unread = updates.schedule(wiki)["pages"]
    pieces.rmdir()
    if before is not None:
        pieces.write_bytes(before)
    check(got["spent_usd"] == 3, "of 9 dollars before the set time and 3 since, the pages' use this week is 3")
    check(unread["spent_usd"] is None and unread["on"] is got["on"], "a record of the costs that cannot be read leaves the use open, and the schedule as it is")


test_scheduled_outside_only()
test_schedule_spent()

print("\n== 8. The spending limit holds from the command line (the real tool, a decision model with a price)")
REAL = ("screen", "screen-accept", "screen-rejudge-ask", "screen-rejudge", "screen-next", "screen-status", "report", "ties-apply", "tags-ask", "tags")
stand_in(*REAL)
status, made = call("/api/builder/wikis", {"name": "real", "title": "Real tools", "folder": str(T / "wikis" / "real"), "topic": TOPIC, "kb_dir": str(T / "kb" / "real"),
                                           "wiki_layer": False})
R = "/api/wikis/real"
RDB = T / "kb" / "real" / "real.sqlite"
call(f"{R}/builder/settings", {"seats": {"decision": {"provider": "openai-compatible", "agent": "priced", "model": "fake-model"}}}, "PUT")
candidates(RDB, 1, 5)
real_toml = str(T / "wikis" / "real" / "wiki.toml")


def tool(*argv: str) -> tuple[int, str]:
    done = subprocess.run([PY, "-m", "litwik", "--wiki", real_toml, *argv], capture_output=True, text=True, encoding="utf-8",
                          env=os.environ | {"PYTHONIOENCODING": "utf-8"}, timeout=180)
    return done.returncode, done.stdout + done.stderr


spent_before = call("/api/spend")[1]["spent_usd"]
call("/api/spend", {"monthly_limit_usd": 0.05}, "PUT")
code, dry = tool("facets", "dry", "--set", "screen", "--sample", "pool")
fit = int(m.group(1)) if (m := re.search(r"(\d+) of these 5 papers fit", dry)) else -1
check(code == 0 and spent_before == 0 and fit == 2 and "the month's limit for services billed by use is $0.05" in dry and SEEN == [],
      f"an estimate says how much of the work the month's limit has room for ({fit} of 5 papers), and sends nothing")
code, out = tool("facets", "ask", "--set", "screen", "--sample", "pool")
report = spend.read_report(out) or {}
answered = rows(RDB, "SELECT count(*) FROM facet_qa WHERE model = 'fake-model'")[0][0]
check(code == 0 and len(SEEN) == fit and answered == fit and report.get("done") == fit and report.get("left") == 5 - fit and report.get("limit_reached") is True
      and report.get("left_usd", 0) > 0 and f"{5 - fit} more papers are left unasked" in out and "they would cost about $" in out,
      "the tool does what fits and says what is left and what it would cost" + f" (sent {len(SEEN)}, report {report})")
state = call("/api/spend?wiki=real")[1]
ledger = sqlite3.connect(T / "home" / "spend.sqlite").execute("SELECT wiki, tool, provider, model, ref, input_tokens, usd, priced FROM calls ORDER BY ref").fetchall()
check(len(ledger) == fit and ledger[0] == ("real", "facets ask --set screen", "openai-compatible", "fake-model", "W1", 210, 0.021, 1)
      and abs(state["spent_usd"] - 0.021 * fit) < 1e-9 and state["this_wiki_usd"] == state["spent_usd"] and state["calls"] == fit
      and state["by_tool"] == {"facets ask --set screen": state["spent_usd"]},
      "every billed call is logged with its tokens and its price, and the month's total is their sum")
code, out2 = tool("facets", "ask", "--set", "screen", "--sample", "pool")
report2 = spend.read_report(out2) or {}
check(code == 0 and len(SEEN) == fit and report2.get("done") == 0 and report2.get("left") == 5 - fit and report2.get("limit_reached") is True,
      "at the limit the tool sends nothing more, however it is started")
shown = subprocess.run([PY, "-m", "litwik.spend", "--json"], capture_output=True, text=True, env=os.environ, timeout=60)
told = json.loads(shown.stdout)
check(shown.returncode == 0 and told["monthly_limit_usd"] == 0.05 and abs(told["spent_usd"] - 0.021 * fit) < 1e-9 and told["recent"][0]["calls"] == fit
      and told["recent"][0]["tool"] == "facets ask --set screen", "`python -m litwik.spend` shows the limit, the month's spending and the calls behind it")

print("\n== 9. An update with the real screening module: the limit, the model's word, the cut")


def decided(db: Path) -> dict:
    return {oa: (decision, status_, by) for oa, decision, status_, by in rows(db, "SELECT openalex, decision, status, screened_by FROM candidates ORDER BY openalex")}


plan(RDB)
status, page = update(wiki_path=R)
loop = [(s["step"], s["state"]) for s in line(page, "screen")["steps"] if s["step"].startswith("screen")]
now = decided(RDB)
check(page["update"]["state"] == "done" and loop == [("screen", "partial"), ("screen-accept", "done")] and len(SEEN) == fit and any(n["id"] == "money" for n in page["needs"])
      and now["W1"] == ("include", "screened", "model:fake-model") and now["W2"] == (None, "parked", None) and now["W3"] == (None, "harvested", None),
      "in an update the real tools keep to the limit too: the model's word is taken on the papers it has answered (the likely one in, the unlikely one parked), "
      "and the others wait for money" + f" ({loop}; {now})")
check("wiki" not in [x["id"] for x in page["lines"]] and page["builds_wiki"] is False and page["agent"] == {"items": [], "request": ""}
      and rows(RDB, "SELECT reason, score FROM candidates WHERE openalex = 'W1'")[0] == ("fake-model: 0.90", 0.9),
      "a search-only wiki has four lines and no work for an agent at all; a paper the model took in carries the model and its probability as the reason")
call("/api/spend", {"monthly_limit_usd": 5}, "PUT")
status, page = update(wiki_path=R)
now = decided(RDB)
check(len(SEEN) == 5 and not any(n["id"] == "money" for n in page["needs"]) and dict(steps_of(page))["screen"] == "done"
      and [oa for oa, d in now.items() if d[0] == "include"] == ["W1", "W3", "W5"] and now["W4"] == (None, "parked", None)
      and dict(steps_of(page))["status"] == "done" and dict(steps_of(page))["report"] == "done",
      "with the limit raised the rest is asked and judged, the money is off the list, and what came in is passed on to the status and the report")
report_log = call(f"{R}/updates/log?file={next(s['log'] for s in line(page, 'check')['steps'] if s['step'] == 'report')}")[1]["log"]
check("decision: {'include': 3}" in report_log and (T / "wikis" / "real" / "discovery" / "candidates.jsonl").is_file(), "the real discovery report runs at the end of the update")
status, cut = call(f"{R}/updates/cut")
check(status == 200 and cut["counted"] is True and cut["cut"] == 0.5 and cut["question"] == "holistic_in_scope" and cut["in"] == 0 and cut["parked"] == 2
      and cut["at"]["0.2"] == 2 and cut["at"]["0.3"] == 0,
      "the cut can be seen for what it does: how many of the papers the model has answered each value would take in, counted by the module, changing nothing")
status, saved = call(f"{R}/builder/facets", {"thresholds": {"holistic_in_scope": 0.15}, "note": "the in-scope cut set to 0.15"}, "PUT")
status2, cut = call(f"{R}/updates/cut")
check(status == 200 and saved["thresholds"] == {"holistic_in_scope": 0.15} and cut["cut"] == 0.15 and cut["in"] == 2, "the cut is one number, kept with the questions")
status, page = update(wiki_path=R)
now = decided(RDB)
why = next(s["why"] for s in line(page, "screen")["steps"] if s["step"] == "screen-accept")
check(sorted(oa for oa, d in now.items() if d[0] == "include") == ["W1", "W2", "W3", "W4", "W5"] and "a paper is in at 0.15 or more" in why and len(SEEN) == 5,
      "a lower cut takes in the parked papers at the next update, and nothing is asked again")

print("\n== 9b. The optional re-read by agents, started by hand under Advanced, with the real module")


def step(name: str, options: dict | None = None) -> dict:
    status, job = call(f"{R}/jobs", {"step": name, "options": options or {}, "confirmed": True})
    while status == 200 and call(f"/api/jobs/{job['id']}")[1]["running"]:
        time.sleep(0.3)
    return call(f"/api/jobs/{job['id']}")[1] if status == 200 else job


job = step("screen-next", {"go_on": True})
said = updates.json_in(job["log"]) or {}
status, page = call(f"{R}/updates")
check(job["ok"] and said.get("do") == "read" and said.get("n") == 5 and job["command"] == "python -m litwik.screen next --json --go-on"
      and [i["id"] for i in page["agent"]["items"]] == ["screen"] and "5 papers in 1 batch file" in page["agent"]["items"][0]["text"]
      and "re-read" in page["agent"]["request"].lower(),
      "a re-read hands out the papers the model took in, likeliest first, and the page then says that agents have papers out")
asked_twice = step("screen-next", {"go_on": True})
said_twice = updates.json_in(asked_twice["log"]) or {}
check(asked_twice.get("ok") is True and said_twice.get("do") == "read"
      and [b["name"] for b in said_twice.get("batches", [])] == [b["name"] for b in said.get("batches", [])],
      "asked again while those papers are out, it names the same batch files (the module's own `again`, which the new `rejudge` must not replace)"
      + f" ({said_twice.get('do')}; {asked_twice.get('log', '')[-300:] if not asked_twice.get('ok') else ''})")
status, page = update(wiki_path=R)
check(dict(steps_of(page))["screen-accept"] == "skipped" and all(d[0] == "include" for d in decided(RDB).values()),
      "an update leaves the papers that are out with agents to them")
decisions = T / "kb" / "real" / "decisions"
decisions.mkdir(parents=True, exist_ok=True)
(decisions / f"{said['batches'][0]['name']}.jsonl").write_text("".join(
    json.dumps({"openalex": f"W{i}", "decision": "include" if i % 2 else "exclude", "reason": "replay measured" if i % 2 else "no memory measure"}) + "\n" for i in range(1, 6)),
    encoding="utf-8")
job = step("screen-next", {"go_on": True})
said = updates.json_in(job["log"]) or {}
now = decided(RDB)
status, rec = call(f"{R}/updates/record/screen")
check(job["ok"] and said.get("do") == "done" and said.get("took_in") == 5 and now["W2"][0] == "exclude" and now["W1"] == ("include", "screened", "screen-1")
      and rec["excluded_n"] == 2 and rec["excluded"][0]["reason"] == "no memory measure" and rec["rounds"][0]["state"] == "done" and rec["rounds"][0]["found"] == 3
      and call(f"{R}/updates")[1]["agent"] == {"items": [], "request": ""},
      "the agents' decisions replace the model's, the record names what they left out and why, and when the re-read is done nothing waits for an agent")
status_dry, counting = call(f"{R}/jobs", {"step": "screen-accept", "options": {"dry": True}})
while status_dry == 200 and call(f"/api/jobs/{counting['id']}")[1]["running"]:
    time.sleep(0.3)
counted = call(f"/api/jobs/{counting['id']}")[1] if status_dry == 200 else {}
check(call(f"{R}/jobs", {"step": "screen-accept"})[0] == 428 and status_dry == 200 and counted.get("ok") is True and '"at"' in counted.get("log", "")
      and counted["command"] == "python -m litwik.screen accept --json --dry-run",
      "taking the model's word by hand wants a yes first; a run that only counts does not")

print("\n== 9c. A wiki with a focus: what the model took in stays only on the core topic, or tied to it (the real `litwik.ties apply`)")
SCOPE = T / "wikis" / "real" / "config" / "scope.json"
LINKS = "CREATE TABLE IF NOT EXISTS work_links (citing TEXT, cited TEXT, PRIMARY KEY (citing, cited))"


def focus(ties: int | None, by_tag: bool = False) -> None:
    """Set the wiki's focus in its scope file (None: take it off), as a person's save would. A work is core by the words
    of its title, or (`by_tag`) by a tag alone."""
    data = json.loads(SCOPE.read_text(encoding="utf-8"))
    data.pop("focus", None)
    if ties:
        data["focus"] = ({"core": "the odd studies", "tags": ["topic/core"], "ties": ties} if by_tag else
                         {"core": "the first sleep studies", "words": "study (1|3|21|31)$", "ties": ties})
    SCOPE.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def screen_steps(page: dict) -> dict:
    return {s["step"]: s for s in line(page, "screen")["steps"]}


def screen_entries(page: dict) -> dict:
    """The screening line's steps by their entry of the chain (the tag steps are in it twice for a wiki with a focus)."""
    return {s["entry"] if s["entry"] != "screening" else s["step"]: s for s in line(page, "screen")["steps"]}


def reasons(db: Path) -> dict:
    return dict(rows(db, "SELECT openalex, reason FROM candidates WHERE decision IS NULL AND status = 'parked' AND reason LIKE 'out of focus:%'"))


candidates(RDB, 21, 25)
focus(2)
# the stand-in for `litwik.ties collect` (OpenAlex): W22 is cited by two core works, W23 and W24 by one each, W25 by none
plan(RDB, ties_collect={"print": ["ties: OpenAlex has 8 of 8 works in scope; 4 citations among them"], "sql": [
    LINKS, "INSERT OR IGNORE INTO work_links VALUES ('W1', 'W22'), ('W3', 'W22'), ('W21', 'W23'), ('W3', 'W24')"]})
status, page = update(wiki_path=R)
did, now, out = screen_steps(page), decided(RDB), reasons(RDB)
order = [s["step"] for s in line(page, "screen")["steps"]]
early = screen_entries(page)
check(page["update"]["state"] == "done" and order[:7] == ["screen", "screen-accept", "ties-collect", "tags-ask", "tags", "ties-apply", "embed"]
      and all(early[s]["state"] == "done" for s in ("screen", "screen-accept", "ties-collect", "ties-apply"))
      and early["focus-tags-ask"]["state"] == "skipped" and "no tag questions" in early["focus-tags-ask"]["why"]
      and [c["argv"] for c in calls() if c["step"] == "ties-collect"] == [["collect"]],
      "with a focus the update goes: the model's word, the reference lists of the works in scope, the tags (this wiki has no tag questions), what is "
      "out of focus parked, and only then the rest" + f" ({[(s['entry'], s['state']) for s in line(page, 'screen')['steps']][:7]})")
check(did["ties-apply"].get("result") == {"focus": True, "parked": 3, "kept": 2}
      and did["ties-apply"]["said"] == "3 of the works the decision model took in are out of focus and parked; 2 stay"
      and "the first sleep studies, or has 2 ties to it or more" in did["ties-apply"]["why"]
      and now["W21"] == ("include", "screened", "model:fake-model") and now["W22"][0] == "include" and sorted(out) == ["W23", "W24", "W25"]
      and out["W23"] == "out of focus: 1 ties to the first sleep studies, of 2" and out["W25"].startswith("out of focus: 0 ties")
      and now["W5"] == ("include", "screened", "screen-1"),
      "a work the model took in stays when it is core or tied to the core by enough citations; the others are parked with their ties as the reason, "
      "and what an agent decided is left alone" + f" ({did['ties-apply'].get('result')}; {out})")
status, rec = call(f"{R}/updates/record/screen")
numbers = {n["label"]: n["value"] for n in line(page, "screen")["numbers"]}
marks = json.loads((T / "kb" / "real" / "updates" / "marks.json").read_text(encoding="utf-8"))
check("+2 in scope (5 in all)" in line(page, "screen")["summary"] and "3 of those left out are out of focus" in line(page, "screen")["summary"]
      and numbers.get("of them out of focus") == 3 and rec["focus"]["on"] is True and rec["focus"]["core"] == "the first sleep studies" and rec["focus"]["ties"] == 2
      and rec["focus"]["parked"] == 3 and sorted(w["openalex"] for w in rec["focus"]["works"]) == ["W23", "W24", "W25"]
      and not {w["openalex"] for w in rec["near"]} & {"W23", "W24", "W25"} and marks.get("ties") and marks.get("ties_collect"),
      "the line and its record say how many were left out as out of focus and which, apart from the papers the model itself parked"
      + f" ({line(page, 'screen')['summary']})")
plan(RDB)
status, page = update(wiki_path=R)
did = screen_steps(page)
check(did["screen-accept"]["state"] == "skipped" and did["ties-collect"]["state"] == "skipped" and did["ties-apply"]["state"] == "skipped"
      and "have not changed since their reference lists were read" in did["ties-collect"]["why"]
      and "neither the focus nor the works in scope have changed" in did["ties-apply"]["why"] and sorted(reasons(RDB)) == ["W23", "W24", "W25"],
      "with nothing new in scope and the focus as it was, the parked works are not taken in and looked at again")
candidates(RDB, 31, 31)
plan(RDB, ties_collect={"sql": ["INSERT OR IGNORE INTO work_links VALUES ('W31', 'W23')"]})
status, page = update(wiki_path=R)
did, now, out = screen_steps(page), decided(RDB), reasons(RDB)
check(did["screen-accept"]["result"]["in"] == 4 and did["ties-collect"]["state"] == "done" and did["ties-apply"]["result"] == {"focus": True, "parked": 2, "kept": 4}
      and now["W31"][0] == "include" and now["W23"] == ("include", "screened", "model:fake-model") and sorted(out) == ["W24", "W25"],
      "when a new core work comes in, the model's word takes the parked ones in again, the reference lists are read again, and a work now tied "
      "to the core by enough citations stays" + f" ({did['ties-apply'].get('result')}; {sorted(out)})")
focus(1)
plan(RDB)
sent_focus = len(SEEN)
status, page = update(wiki_path=R)
did, out = screen_steps(page), reasons(RDB)
check("the focus, or what is in scope, has changed: 2 works parked as out of focus are looked at again" in did["screen-accept"]["why"]
      and did["screen-accept"]["result"]["in"] == 2 and did["ties-collect"]["state"] == "skipped" and did["ties-apply"]["result"] == {"focus": True, "parked": 1, "kept": 5}
      and out == {"W25": "out of focus: 0 ties to the first sleep studies, of 1"} and len(SEEN) == sent_focus,
      "a changed focus is applied at the next update: one tie is now enough for W24, and nothing is asked or collected again"
      + f" ({did['screen-accept']['why']}; {out})")
status_by_hand = call(f"{R}/jobs", {"step": "ties-apply"})[0]
job = step("ties-apply", {"dry": True})
check(status_by_hand == 428 and job.get("ok") is True and job["command"] == "python -m litwik.ties apply --json --dry-run"
      and (updates.json_in(job["log"]) or {}).get("parked") == 0 and sorted(reasons(RDB)) == ["W25"],
      "parking by hand wants a yes first; a run that only counts does not, and changes nothing")
focus(None)
status, page = update(wiki_path=R)
did, marks = screen_steps(page), json.loads((T / "kb" / "real" / "updates" / "marks.json").read_text(encoding="utf-8"))
check("the wiki has no focus any more: 1 works parked as out of focus are judged again" in did["screen-accept"]["why"] and reasons(RDB) == {}
      and decided(RDB)["W25"] == ("include", "screened", "model:fake-model") and did["ties-collect"]["state"] == "skipped"
      and "names no core topic" in did["ties-apply"]["why"] and "ties" not in marks,
      "with the focus taken off, what it had parked comes back at the next update, and its steps have nothing to do")
status, page = update(wiki_path=R)
check(screen_steps(page)["screen-accept"]["state"] == "skipped", "and after that nothing waits to be screened")

print("\n== 9d. A work is core by its tags: they are asked before the focus is applied (the real `litwik facets ask --set tags` and `facets tags`)")
FACETS = T / "wikis" / "real" / "config" / "facets.json"
qset = json.loads(FACETS.read_text(encoding="utf-8"))
qset["questions"]["on_core"] = qset["questions"]["holistic_in_scope"] | {"instructions": "Is this one of the odd studies?"}
qset["sets"]["tags"], qset["tag_map"] = ["on_core"], {"topic/core": ["on_core"]}
FACETS.write_text(json.dumps(qset, indent=1) + "\n", encoding="utf-8")
TAGS = T / "wikis" / "real" / "discovery" / "facet-tags.jsonl"


def tagged() -> dict:
    """What `litwik facets tags` last wrote: each work's tags."""
    return {d["openalex"]: sorted(d["tags"]) for d in map(json.loads, TAGS.read_text(encoding="utf-8").splitlines())} if TAGS.is_file() else {}


focus(2, by_tag=True)
candidates(RDB, 41, 42)
NOT_ASKED = "spend: " + json.dumps({"tool": "facets ask --set tags", "what": "papers", "done": 0, "left": 11, "left_usd": 0.23, "usd": 0.0, "limit_usd": 5.0,
                                    "month_usd": 5.0, "limit_reached": True, "free": False, "priced": True, "basis": "a list price"})
stand_in(*[s for s in REAL if s != "tags-ask"])  # the tag questions cannot be asked this time: the month's limit, say
plan(RDB, tags_ask={"print": ["ask: 0 papers answered", NOT_ASKED]})
status, page = update(wiki_path=R)
did = screen_entries(page)
check(page["update"]["state"] == "done" and did["screen-accept"]["result"]["in"] == 2 and did["focus-tags-ask"]["state"] == "partial"
      and did["focus-tags"]["state"] == "skipped" and did["ties-apply"]["state"] == "skipped"
      and "8 works the decision model took in have no tag answers yet" in did["ties-apply"]["why"] and "nothing is parked until they have them" in did["ties-apply"]["why"]
      and reasons(RDB) == {} and decided(RDB)["W42"][0] == "include" and did["embed"]["state"] == "done",
      "while the works the model took in lack their tag answers, nothing is parked as out of focus: a paper is not left out for a tag nobody has asked for"
      + f" ({did['ties-apply']['why']})")
stand_in(*REAL)
plan(RDB)
sent_before = len(SEEN)
status, page = update(wiki_path=R)
did, now, out = screen_entries(page), decided(RDB), reasons(RDB)
entries = [s["entry"] for s in line(page, "screen")["steps"]]
check(entries[entries.index("ties-collect"):entries.index("embed") + 1] == ["ties-collect", "focus-tags-ask", "focus-tags", "ties-apply", "embed"]
      and entries.index("dedupe-apply") < entries.index("tags-ask") < entries.index("tags")
      and did["focus-tags-ask"]["state"] == "done" and did["focus-tags-ask"]["label"] == "Ask the tag questions, before the focus is applied"
      and did["focus-tags-ask"]["step"] == "tags-ask" and did["focus-tags"]["state"] == "done" and len(SEEN) == sent_before + 11,
      "with tag questions the order is: reference lists, the tag questions, the tags, the focus; the same two steps come round again after the duplicates"
      + f" ({entries}; asked {len(SEEN) - sent_before})")
check(did["ties-apply"].get("result") == {"focus": True, "parked": 2, "kept": 6} and sorted(out) == ["W24", "W42"]
      and now["W41"] == ("include", "screened", "model:fake-model") and now["W22"][0] == "include" and out["W42"] == "out of focus: 0 ties to the odd studies, of 2",
      "a new paper stays because its tag says it is core, though nothing in its title does; the others need their ties"
      + f" ({did['ties-apply'].get('result')}; {out})")
check(did["tags-ask"]["state"] == "skipped" and "every work in scope has its tag answers" in did["tags-ask"]["why"] and did["tags"]["state"] == "done"
      and "W41" in tagged() and tagged()["W41"] == ["topic/core"] and tagged()["W22"] == [] and not {"W24", "W42"} & set(tagged()),
      "after the focus the tags are written again for what stayed, and nothing is asked twice" + f" ({tagged()})")
focus(1, by_tag=True)
sent_before = len(SEEN)
status, page = update(wiki_path=R)
did, out = screen_entries(page), reasons(RDB)
check(did["screen-accept"]["result"]["in"] == 2 and did["focus-tags-ask"]["state"] == "skipped" and len(SEEN) == sent_before
      and did["focus-tags"]["state"] == "done" and did["ties-apply"]["result"] == {"focus": True, "parked": 1, "kept": 7} and sorted(out) == ["W42"]
      and decided(RDB)["W24"][0] == "include",
      "a work that comes back keeps the tag answers it had: it is not asked again" + f" ({did['ties-apply'].get('result')}; {out})")

check(updates.MODEL_WORK == screen.MODEL_WORK and updates.MODEL_IN == screen.facets.SAMPLES["model"], "the chain goes by the same works and records as the screening")

print("\n== 9e. The model's word follows the scope: a reworded in-scope question, or a raised cut, judges again what the model took in (the real tools)")
MARKS = T / "kb" / "real" / "updates" / "marks.json"


def reword(more: str) -> str:
    """Word the in-scope question again, as a save of the scope would; returns what the model's word then stands under."""
    data = json.loads(FACETS.read_text(encoding="utf-8"))
    data["questions"]["holistic_in_scope"]["instructions"] += more
    FACETS.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    return f"holistic_in_scope:{builder.qhash(data['questions']['holistic_in_scope'])}:fake-model"


def marks_now() -> dict:
    return json.loads(MARKS.read_text(encoding="utf-8"))


def scores(db: Path) -> dict:
    return {oa: (reason, score) for oa, reason, score in rows(db, "SELECT openalex, reason, score FROM candidates")}


def set_cut(value: float) -> None:
    call(f"{R}/builder/facets", {"thresholds": {"holistic_in_scope": value}, "note": f"the in-scope cut set to {value}"}, "PUT")


focus(None)
plan(RDB)
update(wiki_path=R)  # W42 comes back: eight works in scope are the model's own
kept = marks_now()
recorded = kept.get("accept_under")
MARKS.write_text(json.dumps({k: v for k, v in kept.items() if k not in ("accept_under", "rejudge_cut")}), encoding="utf-8")  # as an older litwik left it
candidates(RDB, 51, 51)
first = reword(" (Worded once more.)")
sent_before = len(SEEN)
status, page = update(wiki_path=R)
did, now = screen_entries(page), decided(RDB)
mine = sorted(oa for oa, d in now.items() if d[2] == "model:fake-model")
check(recorded and recorded.endswith(":fake-model") and "screen-rejudge-ask" not in did and "screen-rejudge" not in did and did["screen"]["state"] == "done"
      and mine == ["W21", "W22", "W23", "W24", "W25", "W31", "W41", "W42", "W51"] and marks_now().get("accept_under") == first and marks_now().get("rejudge_cut") == 0.15
      and len(SEEN) == sent_before + 2,
      "the first update that knows of this only records the wording and the cut: the undecided are asked as always, and what the model took in is not asked again"
      + f" ({mine}; asked {len(SEEN) - sent_before})")
second = reword(" Take only studies numbered above 30.")
sent_before = len(SEEN)
status, page = update(wiki_path=R)
did, now, sc = screen_entries(page), decided(RDB), scores(RDB)
check(did["screen-rejudge-ask"]["state"] == "done" and len(SEEN) == sent_before + 9 and did["screen-accept"]["state"] == "skipped"
      and "the in-scope question was reworded: 9 works the decision model took in" in did["screen-rejudge"]["why"]
      and did["screen-rejudge"].get("result") == {"works": 9, "parked": 6, "stay": 3, "unanswered": 0, "cut": 0.15, "model": "fake-model"}
      and did["screen-rejudge"]["said"] == "of 9 works fake-model took in, 6 are parked again (under 0.15 by the question as now worded) and 3 stay",
      "after the in-scope question is reworded, the works the model took in are asked under the new wording and its word is taken again"
      + f" ({did['screen-rejudge'].get('result')}; asked {len(SEEN) - sent_before})")
check(sorted(oa for oa, d in now.items() if d[0] == "include" and d[2] == "model:fake-model") == ["W31", "W41", "W51"]
      and all(now[oa] == (None, "parked", None) and sc[oa] == (None, 0.05) for oa in ("W21", "W22", "W23", "W24", "W25", "W42"))
      and sc["W31"] == ("fake-model: 0.90", 0.9) and now["W1"] == ("include", "screened", "screen-1") and now["W2"][0] == "exclude"
      and marks_now()["accept_under"] == second and "-6 in scope" in line(page, "screen")["summary"],
      "a work it now gives less than the cut is parked again, one it still takes stays with the new probability as its reason, and what agents decided is left alone"
      + f" ({line(page, 'screen')['summary']})")
status, cut = call(f"{R}/updates/cut")
sent_before = len(SEEN)
status, page = update(wiki_path=R)
did = screen_entries(page)
taken = cut.get("taken_in") or {}  # it may also carry "at", the count at each other cut, which the page reads when it is there
check({k: taken.get(k) for k in ("works", "parked", "stay", "unanswered")} == {"works": 3, "parked": 0, "stay": 3, "unanswered": 0}
      and isinstance(taken.get("at", {}), dict) and did["screen-accept"]["state"] == "skipped"
      and "no candidate is waiting to be screened" in did["screen-accept"]["why"] and "screen-rejudge" not in did and len(SEEN) == sent_before,
      "once every such work is judged under the new wording nothing is asked or judged again; the cut's count says how many of them would stay")
set_cut(0.95)
sent_before = len(SEEN)
status, page = update(wiki_path=R)
did, now = screen_entries(page), decided(RDB)
check("the cut was raised to 0.95: 3 works the decision model took in are judged again" in did["screen-rejudge"]["why"]
      and did["screen-rejudge"]["result"]["parked"] == 3 and did["screen-rejudge"]["result"]["stay"] == 0 and "screen-rejudge-ask" not in did
      and not [oa for oa, d in now.items() if d[2] == "model:fake-model"] and scores(RDB)["W31"] == (None, 0.9) and len(SEEN) == sent_before
      and marks_now()["rejudge_cut"] == 0.95,
      "a raised cut takes out what the model took in below it, and asks nothing" + f" ({did['screen-rejudge'].get('result')})")
set_cut(0.15)
status, page = update(wiki_path=R)
did, now = screen_entries(page), decided(RDB)
check(did["screen-accept"]["result"]["in"] == 3 and "screen-rejudge" not in did and marks_now()["rejudge_cut"] == 0.15
      and sorted(oa for oa, d in now.items() if d[2] == "model:fake-model") == ["W31", "W41", "W51"],
      "and the cut lowered again brings those back: a work parked this way is never dropped")
third = reword(" (Numbered above 30, as before.)")
NOT_ASKED_AGAIN = "spend: " + json.dumps({"tool": "facets ask --set screen", "what": "papers", "done": 0, "left": 3, "left_usd": 0.06, "usd": 0.0, "limit_usd": 5.0,
                                          "month_usd": 5.0, "limit_reached": True, "free": False, "priced": True, "basis": "a list price"})
stand_in(*[s for s in REAL if s != "screen-rejudge-ask"])  # the month's limit has no room for the works the model took in
plan(RDB, screen_rejudge_ask={"print": ["ask: 0 papers answered", NOT_ASKED_AGAIN]})
status, page = update(wiki_path=R)
did, now = screen_entries(page), decided(RDB)
check(page["update"]["state"] == "done" and did["screen-rejudge-ask"]["state"] == "partial" and did["screen-rejudge"]["state"] == "skipped"
      and "none of the 3 works the decision model took in has an answer under the new wording yet" in did["screen-rejudge"]["why"]
      and sorted(oa for oa, d in now.items() if d[0] == "include" and d[2] == "model:fake-model") == ["W31", "W41", "W51"]
      and marks_now()["accept_under"] == second and any(n["id"] == "money" for n in page["needs"]),
      "a work that could not be asked under the new wording keeps its verdict and stays in scope: nothing leaves for want of an answer"
      + f" ({did['screen-rejudge']['why']})")
stand_in(*REAL)
plan(RDB)
sent_before = len(SEEN)
status, page = update(wiki_path=R)
did = screen_entries(page)
by_hand = call(f"{R}/jobs", {"step": "screen-rejudge"})[0]
check(did["screen-rejudge-ask"]["state"] == "done" and len(SEEN) == sent_before + 3 and did["screen-rejudge"]["result"]["stay"] == 3
      and did["screen-rejudge"]["result"]["parked"] == 0 and marks_now()["accept_under"] == third and by_hand == 428,
      "the next update asks them and takes the model's word; by hand that step wants a yes first")

print("\n== 10. The chat's metered models are held to the same limit")
status, chat = call(f"{R}/agent/sessions", {"agent": "priced", "model": "fake-model"})


def turn(session_id: str, text: str) -> list[dict]:
    req = urllib.request.Request(f"{BASE}/api/agent/sessions/{session_id}/turn", data=json.dumps({"text": text}).encode(), headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
    events = []
    with urllib.request.urlopen(req, timeout=120) as r:
        for raw in r:
            if raw.decode("utf-8").strip().startswith("data:"):
                events.append(json.loads(raw.decode("utf-8").strip()[5:]))
    return events


spent_now = call("/api/spend")[1]["spent_usd"]
call("/api/spend", {"monthly_limit_usd": round(spent_now, 2)}, "PUT")
sent_before = len(SEEN)
events = turn(chat["id"], "What does sleep do for memory?")
errors = [e["message"] for e in events if e["type"] == "error"]
check(status == 200 and len(SEEN) == sent_before and errors and "Not sent" in errors[0] and "monthly limit" in errors[0] and "(Manage)" in errors[0],
      "at the limit a message to a model billed by use is not sent, and the chat says where the limit is raised")
call("/api/spend", {"monthly_limit_usd": 5}, "PUT")
events = turn(chat["id"], "What does sleep do for memory?")
done = next(e for e in events if e["type"] == "done")
state = call("/api/spend?wiki=real")[1]
check(len(SEEN) == sent_before + 1 and done.get("cost_usd") == 0.1 and abs(state["by_tool"].get("chat", 0) - 0.1) < 1e-9 and abs(state["spent_usd"] - spent_now - 0.1) < 1e-9,
      "under it the message is sent, its call is logged with its price, and the turn shows what it cost")
status, free_chat = call(f"{R}/agent/sessions", {"agent": "local", "model": "fake-model"})
turn(free_chat["id"], "And for a model on this computer?")
check(abs(call("/api/spend")[1]["spent_usd"] - spent_now - 0.1) < 1e-9, "a model on this computer is not billed and not logged")

print("\n== 11. The page is called Manage everywhere")


def test_no_database_page() -> None:
    top = Path(__file__).resolve().parents[1]
    files = [*(top / "src" / "litwik").rglob("*.py"), *(top / "docs").glob("*.md"), *(p for p in (top / "web" / "src").rglob("*") if p.is_file())]
    old = [str(p.relative_to(top)) for p in files
           if any(name in " ".join(p.read_text(encoding="utf-8", errors="replace").split()) for name in ("Database page", "Database tab", "Database view"))]
    check(len(files) > 100 and not old, f"no text names the Database page, which is Manage now ({len(old)} of {len(files)} files do{': ' + ', '.join(old) if old else ''})")


test_no_database_page()

print("\n== 12. Nothing outside the temp folder was touched")
check(all(((REAL_HOME / name).read_bytes() if (REAL_HOME / name).is_file() else None) == before for name, before in REAL_BEFORE.items()),
      "this machine's own list of wikis, its spending limit and its ledger are as they were")
check(sorted(config.registry()) == ["real", "upd"] and all(T in p.parents for p in config.registry().values()) and call(f"{W}/updates")[1]["running"] is False,
      "the wikis made here are listed only in the temp folder, and no update is left running")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
fake.shutdown()
server.should_exit = True
time.sleep(0.6)
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

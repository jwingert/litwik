"""Tests for setting a wiki up: `litwik new`, a service that starts with no wiki, and the Build setup as chat tools.

Run:  litwik's Python:  python tests/test_setup.py

Everything happens in a temp folder: litwik's own folder (LITWIK_HOME), the wikis, their knowledge bases and their
documents. No wiki of this machine is read or written and nothing leaves the computer: the literature sources are
stood in for by canned answers, and the chat model is a small server on this computer that asks for the tools it
is told to. The service's search models are not needed. Exit code 0 when every check passes.
"""
from __future__ import annotations

import asyncio
import http.server
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_setup_test_"))
REAL_REGISTRY = Path.home() / ".litwik" / "wikis.toml"
REAL_BEFORE = REAL_REGISTRY.read_bytes() if REAL_REGISTRY.is_file() else None
os.environ.pop("LITWIK_WIKI", None)  # this suite makes its own wikis
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ["PYTHONPATH"] = str(SRC) + os.pathsep + os.environ.get("PYTHONPATH", "")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.chdir(T)  # not inside any wiki: a service started here has none to serve
from litwik import builder, config, service, servicetoken  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------- a chat model that asks for the tools it is told to
PLAN: list[dict] = []  # what the fake model does next, one entry per request it gets: {"tool": name, "args": {...}} or {"say": text}
SEEN: list[dict] = []  # the requests it got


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
        self.send_response(200 if self.path == "/v1/models" else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"data": [{"id": "fake-1"}]}).encode())

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append(body)
        step = PLAN.pop(0) if PLAN else {"say": "Done."}
        if "tool" in step:
            sse(self, [{"choices": [{"delta": {"role": "assistant", "tool_calls": [
                {"index": 0, "id": f"call_{len(SEEN)}", "type": "function", "function": {"name": step["tool"], "arguments": json.dumps(step["args"])}}]}}]},
                       {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}])
        else:
            sse(self, [{"choices": [{"delta": {"content": step["say"]}}]}])


FAKE_PORT = free_port()
fake = http.server.ThreadingHTTPServer(("127.0.0.1", FAKE_PORT), Fake)
threading.Thread(target=fake.serve_forever, daemon=True).start()
(T / "home").mkdir()
(T / "home" / "agents.toml").write_text(
    f'[agents.fake]\nkind = "openai-compatible"\nlabel = "Fake endpoint"\nbase_url = "http://127.0.0.1:{FAKE_PORT}/v1"\nmodel = "fake-1"\n', encoding="utf-8")


def canned(url: str) -> bytes:
    """Stands in for the literature sources when a search is tried."""
    parts = urllib.parse.urlsplit(url)
    q = dict(urllib.parse.parse_qsl(parts.query))
    if "esearch" in parts.path:
        if "bad[" in q["term"]:
            return json.dumps({"esearchresult": {"ERROR": "Invalid field tag"}}).encode()
        ids = ["21", "22"] if "broad" in q["term"] else ["13", "14", "15"] if "cortex" in q["term"] else ["11", "12"]
        return json.dumps({"esearchresult": {"count": "412", "idlist": ids, "querytranslation": '"medial geniculate"[Title/Abstract]'}}).encode()
    if "esummary" in parts.path:
        titles = {"11": "Thalamic gating of sound.", "12": "MGB adaptation", "13": "Corticothalamic feedback in hearing", "14": "Thalamic bursts and arousal",
                  "15": "Tuning in the medial geniculate body", "21": "Tinnitus retraining therapy: a trial", "22": "Visual thalamus and attention"}
        return json.dumps({"result": {"uids": q["id"].split(","), **{i: {"title": titles[i], "pubdate": "2020 Jan 3", "source": "J Neurosci"}
                                                                    for i in q["id"].split(",")}}}).encode()
    raise AssertionError(f"a request left the stand-in: {url}")


builder.FETCH_TRIAL[0] = canned

# ---------------------------------------------------------------- the service, started with no wiki at all
PORT = free_port()
BASE = f"http://127.0.0.1:{PORT}"
import uvicorn  # noqa: E402

print("== 1. A machine with no wiki")
check(service.served_wikis(none_is_fine=True) == {}, "with no wiki registered and none in the folder, the service is given none to serve")
try:
    service.served_wikis()
    refused = ""
except SystemExit as exc:
    refused = str(exc)
check("litwik new" in refused, "a caller that needs a wiki is told how to make one")
first_run = service.FirstRun(PORT)
server = uvicorn.Server(uvicorn.Config(service.LocalOnly(first_run), host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()


def call(path: str, body: dict | None = None, method: str | None = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if r.headers.get("content-type", "").startswith("application/json") else raw)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def turn(session_id: str, text: str, on_event=None, mode: str | None = None) -> list[dict]:
    req = urllib.request.Request(f"{BASE}/api/agent/sessions/{session_id}/turn", data=json.dumps({"text": text} | ({"mode": mode} if mode else {})).encode(),
                                 headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
    events = []
    with urllib.request.urlopen(req, timeout=300) as r:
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

status, health = call("/api/health")
check(status == 200 and health.get("first_run") is True and health["wikis"] == [], "the service starts, and says that it is waiting for its first wiki")
check(call("/api/wikis") == (200, []), "it lists no wikis")
status, listing = call("/api/builder/wikis")
check(status == 200 and listing["wikis"] == [] and listing["default_root"] == str(Path.home() / "Wikis") and listing["default_kb"] == str(T / "home" / "kb"),
      "it says where a new wiki and its knowledge base would be made")
status, nothing = call("/api/wikis/any/builder")
check(status == 404 and "no wiki yet" in nothing["error"], "every other route says that there is no wiki yet")
status, page = call("/")
check(status == 200, "the app's page is served, so the first wiki can be made there")
status, bad = call("/api/builder/wikis", {"title": "T", "topic": "too short"})
check(status == 400 and "sentence" in bad["error"] and first_run.full is None, "a first wiki without a sentence on its topic is refused, and nothing is started")

print("\n== 2. The first wiki, made in the app")
TOPIC = "How neurons of the auditory thalamus encode sound, and how brain state shapes that coding."
BRIEF = "Medial geniculate body in any species; recordings and imaging, not clinical audiology. Reviews are fine. From 1990 on."
ROOT = T / "wikis" / "thalamus"
status, made = call("/api/builder/wikis", {"title": "Auditory thalamus", "topic": TOPIC, "brief": BRIEF, "folder": str(ROOT), "wiki_layer": False})
check(status == 200 and made["name"] == "auditory-thalamus" and made["served"] is True and (ROOT / "wiki.toml").is_file(),
      "a title, a sentence and a folder make the wiki; its short name follows the title")
scope_file = ROOT / "config" / "scope.json"
on_disk = json.loads(scope_file.read_text(encoding="utf-8"))
check(on_disk["brief"] == BRIEF and BRIEF in on_disk["rules"] and on_disk["topic"] == TOPIC, "the person's own account of goal and coverage is kept, and the first rules carry it")
status, health = call("/api/health")
check(status == 200 and health["wikis"] == ["auditory-thalamus"] and "first_run" not in health, "the whole service has taken over, without a restart")
status, wikis = call("/api/wikis")
check(status == 200 and wikis[0]["name"] == "auditory-thalamus" and wikis[0]["mcp"] == "/mcp/auditory-thalamus/" and wikis[0]["has_wiki"] is False,
      "the wiki is served, search only as asked, with its tools for agents mounted from the start")
W = "/api/wikis/auditory-thalamus"
status, state = call(f"{W}/builder")
check(status == 200 and state["scope"]["brief"] == BRIEF and state["scope"]["rules"] == on_disk["rules"], "the Build screens read its scope, the brief with it")
status, second = call("/api/builder/wikis", {"title": "Second wiki", "topic": "A second topic, to see that more wikis can be made.", "folder": str(T / "wikis" / "second")})
check(status == 200 and second["name"] == "second-wiki" and len(call("/api/wikis")[1]) == 2, "a second wiki is made by the service that took over")
wiki = config.load(ROOT / "wiki.toml")

print("\n== 3. `litwik new` from a terminal")


def cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "litwik", *args], capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL, cwd=str(T))


made_cli = cli("new", "Sleep and memory (2026)", "--about", "How sleep stages and replay consolidate memories in hippocampus and neocortex.",
               "--coverage", "Rodents and humans; no clinical sleep medicine.", "--folder", str(T / "wikis" / "sleep"))
sleep_scope = json.loads((T / "wikis" / "sleep" / "config" / "scope.json").read_text(encoding="utf-8")) if made_cli.returncode == 0 else {}
check(made_cli.returncode == 0 and "sleep-and-memory-2026" in made_cli.stdout and "litwik service --open" in made_cli.stdout
      and sleep_scope.get("brief") == "Rodents and humans; no clinical sleep medicine." and "sleep-and-memory-2026" in config.registry(),
      "it makes and registers the wiki, names it from the title, keeps the coverage, and says what to do next")
again = cli("new", "Sleep and memory (2026)", "--about", "The same title a second time, which must be refused.", "--folder", str(T / "wikis" / "sleep2"))
check(again.returncode == 2 and "already registered" in again.stderr and not (T / "wikis" / "sleep2").exists(), "a name already in use is refused and nothing is made")
bare = cli("new", "Only a title")
check(bare.returncode == 2 and "--about" in bare.stderr, "run without a terminal to ask in, it says what is missing and stops")
check("new" in cli().stdout and "make a new wiki" in cli().stdout, "`litwik` alone lists it")
check(builder.slug("Sleep and memory (2026)") == "sleep-and-memory-2026" and builder.slug("2026 review") == "wiki-2026-review" and builder.slug("Évolution") == "evolution"
      and builder.slug("!!!") == "", "a short name is made from a title: plain letters, starting with a letter")

print("\n== 4. The setup as the chat reads it")
from litwik import agents, buildtools  # noqa: E402

tools = buildtools.BuildTools(wiki)
status_now = tools.setup_status()
todo = " ".join(status_now["to_do"])
check(status_now["brief"] == BRIEF and status_now["wiki"]["builds"].startswith("search only") and status_now["holds"]["rules_are_first_draft"]
      and "probes" not in status_now["holds"] and status_now["holds"]["searches_by_source"] == {} and status_now["holds"]["tags"] == 0
      and status_now["holds"]["start_summary"] is False,
      "the status says what a new wiki holds: the brief, first-draft rules, no searches, no tags, no start summary")
check("first draft" in todo and "robe" not in todo and "refilter" not in todo and "No source has a search" in todo and "No tags" in todo and "OpenAlex key" in todo
      and todo.index("first draft") < todo.index("No source has a search") < todo.index("No tags"), "and what is still to do, in order")
check(set(status_now["guide"]) == {"rules", "searches", "questions", "tags", "checks", "start"} and "source_pages" not in status_now["pipeline"],
      "it carries a line on what a good version of each part looks like; a search-only wiki has no pages to count")
read = tools.read_scope()
check(read["brief"] == BRIEF and [s["id"] for s in read["sources"]] == list(builder.SOURCES) and all(s["syntax"] and s["searches"] == {} for s in read["sources"]),
      "read_scope gives the brief, the rules, and every source with its own query syntax")
index = tools.read_questions()
check([q["name"] for q in index["questions"]] == ["holistic_in_scope"] and index["questions"][0]["sets"] == ["screen", "scope"] and index["questions"][0]["answered"] == 0
      and tools.read_questions(["holistic_in_scope", "nope"])["not_found"] == ["nope"]
      and BRIEF in tools.read_questions(["holistic_in_scope"])["questions"]["holistic_in_scope"]["criteria"]["true"],
      "read_questions lists the questions, and gives the ones named in full")
tried = tools.try_search("PubMed", '"medial geniculate"[tiab] AND state')
check(tried["total"] == 412 and tried["items"][0]["title"] == "Thalamic gating of sound." and tried["read_as"].startswith('"medial geniculate"'),
      "try_search asks the source what a search finds: the count, the first titles, how the source read it")
check("could not read" in tools.try_search("pubmed", "bad[xx]")["error"] and "no source" in tools.try_search("scholar", "x")["error"],
      "a search the source cannot read, or an unknown source, comes back as an error the agent can act on")
check(json.loads(scope_file.read_text(encoding="utf-8")) == on_disk, "reading and trying change nothing")

print("\n== 5. The setup filled in")
RULES = ("IN SCOPE: studies that record or image the medial geniculate body or the auditory sector of the thalamic reticular nucleus, in any species, "
         "and measure responses to sound; reviews of such work. Borderline, in: thalamocortical slice studies of MGB neurons. "
         "OUT OF SCOPE: clinical audiology and tinnitus treatment trials; studies of auditory cortex with no thalamic recording; visual or somatosensory thalamus.")
change = {"rules": RULES, "queries": {"pubmed": {"mgb-state": '"medial geniculate"[tiab] AND (arousal[tiab] OR sleep[tiab])'},
                                                                   "openalex": {"mgb-core": '"medial geniculate" AND (sound OR auditory)'}},
          "limits": {"pubmed": 500}, "note": "Rules made specific; first searches."}
title, described = tools.describe("save_scope", change)
check(title == "Change this wiki's scope and searches" and "Scope rules, rewritten" in described and RULES[:80] in described
      and "+ pubmed / mgb-state:" in described and "+ openalex / mgb-core:" in described and "pubmed 500" in described and "Why: Rules made specific" in described,
      "a change is put in words for the person asked to allow it: the new rules, the searches added, and why")
check(json.loads(scope_file.read_text(encoding="utf-8")) == on_disk, "describing a change writes nothing")
facets_file = ROOT / "config" / "facets.json"
first_question = json.loads(facets_file.read_text(encoding="utf-8"))["questions"]["holistic_in_scope"]
saved = tools.save_scope(**change)
now = json.loads(scope_file.read_text(encoding="utf-8"))
check(saved.get("saved") is True and now["rules"] == RULES and now["source_queries"]["pubmed"] == change["queries"]["pubmed"]
      and now["queries"] == change["queries"]["openalex"] and now["source_limits"] == {"pubmed": 500} and now["brief"] == BRIEF
      and "Rules made specific" in " ".join(now["changelog"].values()) and len(list((ROOT / "config" / "history").glob("scope-*.json"))) == 1,
      "save_scope writes what changed, leaves the brief, notes why, and keeps the file it replaced")
new_question = json.loads(facets_file.read_text(encoding="utf-8"))["questions"]["holistic_in_scope"]
check(saved.get("also") and new_question != first_question and "medial geniculate body" in new_question["criteria"]["true"] and "tinnitus" in new_question["criteria"]["false"],
      "the in-scope question, still the one made from the first rules, is worded again from the new ones")
merged = tools.save_scope(queries={"pubmed": {"mgb-adapt": '"medial geniculate"[tiab] AND adaptation[tiab]', "mgb-state": None}, "europepmc": {"mgb": '"medial geniculate body"'}})
now = json.loads(scope_file.read_text(encoding="utf-8"))
check(merged.get("saved") and now["source_queries"]["pubmed"] == {"mgb-adapt": '"medial geniculate"[tiab] AND adaptation[tiab]'} and "europepmc" in now["source_queries"]
      and now["queries"] == change["queries"]["openalex"] and now["rules"] == RULES,
      "searches are merged: a named one is added or replaced, one given as null is removed, the rest and the other parts stay")
check(tools.save_scope(rules=RULES) == {"saved": False, "note": "Nothing differs from what is saved."}, "saving what is already there says so and writes nothing")
refused = tools.save_scope(queries={"scholar": {"x": "y"}})
check("no source 'scholar'" in refused.get("error", "") and "Bad Name" in tools.save_scope(queries={"pubmed": {"Bad Name": "x"}}).get("error", "")
      and json.loads(scope_file.read_text(encoding="utf-8")) == now, "an unknown source or a badly named search is refused with the reason, and nothing is written")
hand = json.loads(facets_file.read_text(encoding="utf-8"))
hand["questions"]["holistic_in_scope"]["instructions"] += " Answer for the paper as a whole."
facets_file.write_text(json.dumps(hand, indent=1), encoding="utf-8")
tools.save_scope(rules=RULES + " Borderline, out: cochlear implant studies.")
check(json.loads(facets_file.read_text(encoding="utf-8"))["questions"]["holistic_in_scope"] == hand["questions"]["holistic_in_scope"],
      "an in-scope question someone has worded themselves is left alone when the rules change")

QUESTIONS = {"species": {"type": "choice", "instructions": "Which species does the study mainly record from?",
                         "criteria": {"mouse": "Mice", "rat": "Rats", "primate": "Monkeys or humans", "other": "Any other species, or none"}},
             "awake": {"type": "noul", "instructions": "Are the recordings made in awake animals or people?",
                       "criteria": {"true": "At least part of the data is from awake subjects.", "false": "Only anesthetized or in vitro preparations."}}}
TAGS = {"species/mouse": ["species=mouse"], "species/rat": ["species=rat"], "prep/awake": ["awake"]}
title, described = tools.describe("save_questions", {"questions": QUESTIONS, "tags": TAGS, "note": "A first vocabulary."})
check(title == "Change this wiki's questions and tags" and "+ question species (choice)" in described and "+ question awake (yes/no)" in described
      and "+ tag species/mouse, from species=mouse" in described and "Stored answers" not in described, "new questions and tags are put in words too")
saved = tools.save_questions(questions=QUESTIONS, tags=TAGS, cuts={"awake": 0.6}, note="A first vocabulary.")
facets_now = json.loads(facets_file.read_text(encoding="utf-8"))
check(saved.get("saved") and set(facets_now["questions"]) == {"holistic_in_scope", "species", "awake"} and facets_now["tag_map"] == dict(sorted(TAGS.items()))
      and facets_now["sets"]["tags"] == ["awake", "species"] and facets_now["sets"]["screen"] == ["holistic_in_scope"] and facets_now["thresholds"] == {"awake": 0.6}
      and facets_now["questions"]["holistic_in_scope"] == hand["questions"]["holistic_in_scope"],
      "save_questions adds them beside the questions there are; a question a tag is assigned from joins the set asked with the tags")
check("no option 'cat'" in tools.save_questions(tags={"species/cat": ["species=cat"]}).get("error", "")
      and "yes/no question says" in tools.save_questions(questions={"half": {"type": "noul", "instructions": "Is this a whole question?", "criteria": {"true": "yes"}}}).get("error", "")
      and json.loads(facets_file.read_text(encoding="utf-8")) == facets_now, "a tag from an option that does not exist, or half a question, is refused and nothing is written")
BAD_OPTION = {"questions": {"group": {"type": "choice", "instructions": "Which group of animals does the study use?",
                                      "criteria": {"mammal": "A mammal", "non-mammal": "Anything else"}}}}
check("non_mammalian, not non-mammalian" in tools.problem("save_questions", BAD_OPTION) and tools.problem("save_questions", {"questions": QUESTIONS}) == ""
      and "no source 'scholar'" in tools.problem("save_scope", {"queries": {"scholar": {"x": "y"}}}) and "lowercase letters, digits and hyphens" in tools.problem("save_scope", {"queries": {"pubmed": {"Bad Name": "x"}}})
      and tools.problem("save_scope", {"queries": {"pubmed": {"good-name": "x"}}}) == "" and json.loads(facets_file.read_text(encoding="utf-8")) == facets_now
      and "good-name" not in scope_file.read_text(encoding="utf-8"),
      "a change is checked without writing anything: why it would be refused (an option is named in letters, digits and underscores), or that it would go through")
many = {"queries": {"pubmed": {f"facet-{i}": f"term{i}[tiab]" for i in range(40)}}}
check(tools.describe("save_scope", many)[1].count("+ pubmed / facet-") == 40 and "more" not in tools.describe("save_scope", many)[1],
      "a request to allow searches lists every one of them")
WRAPPED = "IN SCOPE:\n- Recordings from the medial geniculate body anywhere along the\n  pathway, in any species.\n- Reviews of such work.\n\nOUT OF SCOPE:\n- Clinical audiology and\n\ttinnitus trials."
unwrapped = buildtools._unwrap(WRAPPED)
check(unwrapped == "IN SCOPE:\n- Recordings from the medial geniculate body anywhere along the pathway, in any species.\n- Reviews of such work.\n\nOUT OF SCOPE:\n- Clinical audiology and tinnitus trials."
      and buildtools._unwrap(RULES) == RULES, "rules written with wrapped lines are stored with each point on one line; bullets and paragraphs stay")
removed = tools.save_questions(questions={"species": None})
facets_now = json.loads(facets_file.read_text(encoding="utf-8"))
check(removed.get("saved") and "species" not in facets_now["questions"] and facets_now["tag_map"] == {"prep/awake": ["awake"]} and facets_now["sets"]["tags"] == ["awake"],
      "a question given as null is removed with the tags that rest on it")
after = tools.setup_status()
check(not after["holds"]["rules_are_first_draft"] and after["holds"]["searches_by_source"] == {"openalex": 1, "pubmed": 1, "europepmc": 1} and after["holds"]["tags"] == 1
      and "first draft" not in " ".join(after["to_do"]) and "No start summary yet" in " ".join(after["to_do"])
      and "No candidates have been found yet" in " ".join(after["to_do"]),
      "the status follows: the rules are no longer a first draft; what is left is the summary for the start page, and starting")

print("\n== 6. The checks of the search")
check("not a paper of this wiki's search index" in tools.save_checks(gold=[{"q": "How much did responses adapt in the thalamus?", "citekey": "antunes-2010", "must": "42%"}]).get("error", ""),
      "a gold question on a paper that is not indexed is refused")
wiki.kb_dir.mkdir(parents=True, exist_ok=True)
conn = sqlite3.connect(wiki.db_path)
conn.execute("CREATE TABLE IF NOT EXISTS passages (pid TEXT, citekey TEXT, kind TEXT, text TEXT)")
conn.executemany("INSERT INTO passages VALUES (?, ?, ?, ?)", [
    ("antunes-2010#p1", "antunes-2010", "abstract", "Neurons adapted strongly; the common-deviant index was high."),
    ("antunes-2010#p9", "antunes-2010", "body", "Adaptation reduced responses by 42% in the medial division (n = 31 neurons)."),
    ("antunes-2010#p12", "antunes-2010", "body", "The common-deviant index was high in the ventral division too.")])
conn.commit()
conn.close()
gold_file, calibration_file = ROOT / "config" / "gold.jsonl", ROOT / "config" / "calibration.json"
check("no passage of the paper contains" in tools.save_checks(gold=[{"q": "How much did responses adapt in the thalamus?", "citekey": "antunes-2010", "must": "58%"}]).get("error", "")
      and "only in the abstract" in tools.save_checks(gold=[{"q": "Did the neurons of the thalamus adapt strongly?", "citekey": "antunes-2010", "must": "adapted strongly"}]).get("error", "")
      and gold_file.read_text(encoding="utf-8") == "",
      "a gold answer that is not in the paper, or only in its abstract, is refused: nothing is saved")
saved = tools.save_checks(covered=["Neurons of the medial geniculate body adapt to repeated tones."], not_covered=["Hippocampal place cells remap in darkness."],
                          gold=[{"q": "By how much did adaptation reduce responses in the medial division in Antunes 2010?", "citekey": "antunes-2010", "must": "42%", "kind": "results"}])
check(saved.get("saved") and json.loads(calibration_file.read_text(encoding="utf-8")) == {"covered": ["Neurons of the medial geniculate body adapt to repeated tones."],
                                                                                         "not_covered": ["Hippocampal place cells remap in darkness."]}
      and json.loads(gold_file.read_text(encoding="utf-8").strip()) == {"q": "By how much did adaptation reduce responses in the medial division in Antunes 2010?",
                                                                       "citekey": "antunes-2010", "must": "42%", "kind": "results"},
      "save_checks adds calibration statements, and a gold question whose answer string is in the paper's body")
more = tools.save_checks(covered=["Neurons of the medial geniculate body adapt to repeated tones.", "Adaptation is stronger in the medial division of the thalamus."],
                         remove=["Hippocampal place cells remap in darkness."])
check(more.get("calibration_covered") == 2 and more.get("calibration_not_covered") == 0 and more.get("gold_questions") == 1
      and len(list((ROOT / "config" / "history").glob("calibration-*.json"))) == 1,
      "what is on file stays unless removed; a statement given twice is kept once; the file replaced is kept")

print("\n== 7. The chat: a read-only one reads and proposes, one that may edit asks first")
check(agents.BUILD_SERVER == "litwik-setup" and set(buildtools.READS) <= set(agents.WikiTools(wiki).calls) and set(buildtools.WRITES) <= set(agents.WikiTools(wiki).writes),
      "the setup tools sit beside the chat's other tools: reading for any chat, changing for one that may edit")
status, listed = call("/api/agents")
by_id = {a["id"]: a for a in listed}
check(by_id["fake"]["edit_scope"] == "your documents and this wiki's setup" and by_id["claude"]["edit_scope"] == "the wiki, its setup and your documents",
      "each agent says what a chat that may make changes can change")
status, opened = call(f"{W}/agent/sessions", {"agent": "fake", "mode": "read"})
session = opened["id"]
PLAN[:] = [{"tool": "setup_status", "args": {}}, {"say": "Your rules are set; the searches have not run."}]
events = turn(session, "Where does this wiki's setup stand?")
offered = [t["function"]["name"] for t in SEEN[-1]["tools"]]
check(all(name in offered for name in buildtools.READS) and not any(name in offered for name in buildtools.WRITES),
      "a read-only chat is offered the tools that read the setup and try a search, and none that change it")
result = next(e for e in events if e["type"] == "tool_result")
check(result["ok"] and '"to_do"' not in result["summary"][:20] and any(e["type"] == "text" for e in events) and "setup_status says" in SEEN[0]["messages"][0]["content"]
      and "cannot change the setup" in SEEN[0]["messages"][0]["content"], "it reads the status and answers; it is told what the setup tools are for, and that it cannot change it")
before = scope_file.read_text(encoding="utf-8")
PLAN[:] = [{"tool": "save_scope", "args": {"rules": "IN SCOPE: anything at all. OUT OF SCOPE: nothing."}}, {"say": "I cannot save that here."}]
events = turn(session, "Save other rules.")
check(next(e for e in events if e["type"] == "tool_result")["ok"] is False and not any(e["type"] == "permission" for e in events) and scope_file.read_text(encoding="utf-8") == before,
      "a change asked for in a read-only chat is refused outright: nobody is asked, nothing is written")

asked: list[dict] = []


def answer(allow: bool):
    def on_event(event: dict) -> None:
        if event["type"] == "permission":
            asked.append(event)
            call(f"/api/agent/sessions/{session}/permission", {"request_id": event["request_id"], "allow": allow})
    return on_event


ADD = {"queries": {"pubmed": {"mgb-feedback": '"medial geniculate"[tiab] AND corticothalamic[tiab]'}}, "note": "Feedback studies were missing."}
PLAN[:] = [{"tool": "try_search", "args": {"source": "pubmed", "query": ADD["queries"]["pubmed"]["mgb-feedback"]}}, {"tool": "save_scope", "args": ADD}, {"say": "Saved."}]
events = turn(session, "Add a search for corticothalamic feedback.", answer(False), mode="edit")
offered = [t["function"]["name"] for t in SEEN[-1]["tools"]]
check(all(name in offered for name in buildtools.WRITES) and "may fill the setup in" in SEEN[-1]["messages"][0]["content"],
      "switched to a chat that may make changes, it is offered the tools that fill the setup in")
check(len(asked) == 1 and asked[0]["title"] == "Change this wiki's scope and searches" and "+ pubmed / mgb-feedback:" in asked[0]["description"]
      and "Why: Feedback studies were missing." in asked[0]["description"], "the change is put to the person in words before anything is written")
results = [e for e in events if e["type"] == "tool_result"]
check(results[0]["ok"] and results[1]["ok"] is False and scope_file.read_text(encoding="utf-8") == before, "refused, it writes nothing; the search it tried first was only a look")
PLAN[:] = [{"tool": "save_questions", "args": BAD_OPTION}, {"say": "I will rename the option."}]
events = turn(session, "Add a question about the group of animals.", answer(True))
refused_result = next(e for e in events if e["type"] == "tool_result")
check(len(asked) == 1 and refused_result["ok"] is False and "Not put to the user" in refused_result["summary"] and "non_mammalian" in refused_result["summary"],
      "a change the checks would refuse is not put to the person: the agent gets the reason and can correct it")
PLAN[:] = [{"tool": "save_scope", "args": ADD}, {"say": "Saved."}]
events = turn(session, "Go on, add it.", answer(True))
check(len(asked) == 2 and [e for e in events if e["type"] == "tool_result"][0]["ok"]
      and json.loads(scope_file.read_text(encoding="utf-8"))["source_queries"]["pubmed"]["mgb-feedback"] == ADD["queries"]["pubmed"]["mgb-feedback"],
      "allowed, the search is saved")
status, state = call(f"{W}/builder")
check(state["scope"]["sources"][1]["queries"].get("mgb-feedback") and "Feedback studies were missing." in " ".join(state["scope"]["changelog"].values()),
      "and the Build screen reads it back, with the reason in the change log")
call(f"/api/agent/sessions/{session}", method="DELETE")

print("\n== 8. Claude Code: the same tools, and the same question before a change")
stand_in = types.SimpleNamespace(wiki=wiki, wiki_name="auditory-thalamus", mode="read", pending={}, model="", service_url=BASE)
runtime = agents.ClaudeRuntime(stand_in)
runtime.owner = "tab"  # _ask is called as in a turn from the tab
runtime._classified.set()  # (which the reader has told apart: D24)
config_made = asyncio.run(runtime._setup_tools())
check(isinstance(config_made, dict) and config_made.get("name") == agents.BUILD_SERVER, "the setup tools are made into a server of their own for Claude Code")
shown: list[dict] = []
runtime.emit = shown.append
denied = asyncio.run(runtime._ask(f"mcp__{agents.BUILD_SERVER}__save_scope", ADD, None))
check(type(denied).__name__ == "PermissionResultDeny" and not shown, "in a read-only chat a change is turned down without asking")


async def ask_and_allow():
    stand_in.mode = "edit"
    task = asyncio.create_task(runtime._ask(f"mcp__{agents.BUILD_SERVER}__save_questions", {"tags": {"prep/anesthetized": ["awake"]}, "note": "Both sides of the question."}, None))
    for _ in range(200):
        if stand_in.pending:
            break
        await asyncio.sleep(0.01)
    for future in stand_in.pending.values():
        future.set_result(True)
    return await task


shown.clear()
stand_in.mode = "edit"
unsaveable = asyncio.run(runtime._ask(f"mcp__{agents.BUILD_SERVER}__save_questions", BAD_OPTION, None))
check(type(unsaveable).__name__ == "PermissionResultDeny" and "Not put to the user" in unsaveable.message and not shown,
      "a change that could not be saved goes back to Claude Code with the reason, and the person is not asked")
allowed = asyncio.run(ask_and_allow())
check(type(allowed).__name__ == "PermissionResultAllow" and shown and shown[0]["title"] == "Change this wiki's questions and tags"
      and "+ tag prep/anesthetized, from awake" in shown[0]["description"], "in one that may make changes, the person is asked, in words")
check("save_scope" in agents.CLAUDE_APPEND and "never by editing the files under config/" in agents.CLAUDE_APPEND, "Claude Code is told to change the setup through the tools")

print("\n== 9. Claude Code asks the person something: the questions are shown, and the answers go back")
ASKED = {"questions": [{"question": "Which species should the wiki cover?", "header": "Species", "multiSelect": True,
                        "options": [{"label": "Rodents", "description": "Mice, rats, gerbils"}, {"label": "Humans", "description": "EEG, MEG, fMRI"}]},
                       {"question": "Should reviews be in scope?", "header": "Reviews", "multiSelect": False,
                        "options": [{"label": "Yes", "description": "Reviews and primary papers"}, {"label": "No", "description": "Primary papers only"}]}]}


async def ask_questions(given):
    shown.clear()
    task = asyncio.create_task(runtime._ask("AskUserQuestion", ASKED, None))
    for _ in range(200):
        if stand_in.pending:
            break
        await asyncio.sleep(0.01)
    real = agents.Session.answer  # the route hands the answer over through the session
    ok = real(stand_in, next(iter(stand_in.pending)), given)
    return ok, await task


stand_in.mode = "read"
handed, result = asyncio.run(ask_questions({"Which species should the wiki cover?": ["Rodents", "ferrets too"], "Should reviews be in scope?": "Yes"}))
check(handed and shown and shown[0]["type"] == "question" and [q["header"] for q in shown[0]["questions"]] == ["Species", "Reviews"]
      and shown[0]["questions"][0]["multiSelect"] is True and shown[0]["questions"][1]["options"][1] == {"label": "No", "description": "Primary papers only"},
      "the questions are put to the person with their options, in a read-only chat too: asking changes nothing")
check(type(result).__name__ == "PermissionResultAllow" and result.updated_input["questions"] == ASKED["questions"]
      and result.updated_input["answers"] == {"Which species should the wiki cover?": ["Rodents", "ferrets too"], "Should reviews be in scope?": "Yes"},
      "what was chosen and typed goes back to Claude Code as the answers, by question")
handed, result = asyncio.run(ask_questions(False))
check(handed and type(result).__name__ == "PermissionResultDeny" and "plain text" in result.message, "left unanswered, Claude Code is told to ask in its reply instead")
status, opened = call(f"{W}/agent/sessions", {"agent": "fake", "mode": "read"})
check(call(f"/api/agent/sessions/{opened['id']}/permission", {"request_id": "nothing-waiting", "answers": {"q": "a"}})[0] == 404,
      "an answer to a question nobody is waiting on is refused")
call(f"/api/agent/sessions/{opened['id']}", method="DELETE")

print("\n== 10. The start page: a new wiki drafted in one run that asks nothing")
from litwik import facets as facets_tool, jobs as jobs_tool, spend as spend_tool  # noqa: E402

W2, ROOT2 = "/api/wikis/second-wiki", T / "wikis" / "second"
tools2 = buildtools.BuildTools(config.load(ROOT2 / "wiki.toml"))
status, page = call(f"{W2}/builder/start")
check(status == 200 and page["summary"] is None and not page["drafted"] and not page["ready"] and not page["started"] and page["searches"]["count"] == 0,
      "a wiki just made has nothing on its start page yet")
check(call(f"{W2}/builder/start/begin", {})[0] == 409, "and it cannot be started: no search is saved")
check({w["name"]: w["started"] for w in call("/api/wikis")[1]}[W2.rsplit("/", 1)[-1]] is False,
      "the app is told that its build has not started: it shows neither Manage nor a Wiki page for it yet")
check(agents.mode_of(True) == "edit" and agents.mode_of(False) == "read" and agents.mode_of("setup") == "setup" and agents.mode_of("anything") == "read",
      "a chat reads, makes changes that are put to the person, or drafts a setup; anything else reads")
RULES2 = ("IN SCOPE: recordings from the auditory thalamus in any species, and reviews of them. Borderline, in: thalamic slices. "
          "OUT OF SCOPE: tinnitus treatment trials; visual thalamus.")
IN = ["Studies that record from the auditory thalamus, in any species.", "Reviews of such studies."]
OUT = ["Treatment trials for tinnitus.", "Studies of the visual thalamus."]
QUESTION = {"question": "Should work on thalamic slices be in scope?", "options": ["Yes, slices count", "No, only recordings in the living animal"],
            "default": "Yes, slices count", "why": "About a tenth of the records are slice studies."}
GOOD = {"in_scope": IN, "out_of_scope": OUT, "examples_in": ["thalamic gating of sound", "MGB adaptation", "Thalamic bursts and arousal"],
        "examples_out": ["Tinnitus retraining therapy: a trial", "Visual thalamus and attention"], "questions": [QUESTION]}
status, opened = call(f"{W2}/agent/sessions", {"agent": "fake", "mode": "setup"})
drafting = opened["id"]
PLAN[:] = [{"tool": "save_scope", "args": {"rules": RULES2, "queries": {"pubmed": {"thalamus-state": "thalamus state", "thalamus-cortex": "auditory cortex thalamus"}}}},
           {"tool": "try_search", "args": {"source": "pubmed", "query": "thalamus  state"}},
           {"tool": "try_search", "args": {"source": "pubmed", "query": "auditory cortex thalamus"}},
           {"tool": "try_search", "args": {"source": "pubmed", "query": "broad hearing"}},
           {"tool": "save_questions", "args": {"questions": {"awake": QUESTIONS["awake"]}, "tags": {"prep/awake": ["awake"]}}},
           {"tool": "start_summary", "args": GOOD | {"examples_in": ["A title no search returned", "MGB adaptation", "Thalamic bursts and arousal"]}},
           {"tool": "start_summary", "args": GOOD},
           {"say": "The wiki covers recordings from the auditory thalamus; two searches and one tag are saved."}]
at = len(SEEN)
events = turn(drafting, "This is a setup run. Draft this wiki's whole setup now.")
offered = [t["function"]["name"] for t in SEEN[at]["tools"]]
results = [e for e in events if e["type"] == "tool_result"]
check(opened["mode"] == "setup" and {"save_scope", "save_questions", "start_summary", "try_search"} <= set(offered) and "edit_document" not in offered
      and "This is a setup run for a wiki that has not been built yet" in SEEN[at]["messages"][0]["content"] and "Ask nothing" in SEEN[at]["messages"][0]["content"],
      "a setup run is offered the setup's tools and none for documents, and is told to ask nothing")
check(not any(e["type"] in ("permission", "question") for e in events) and [r["ok"] for r in results] == [True, True, True, True, True, False, True]
      and events[-1]["type"] == "done", "it saves the rules, the searches and the tags without one request to the person, in one run")
check("is not a title a tried search returned" in results[5]["summary"] and "Not saved" in results[5]["summary"],
      "an example title that no tried search returned is refused: the examples are real titles")
scope2 = json.loads((ROOT2 / "config" / "scope.json").read_text(encoding="utf-8"))
summary2 = json.loads((ROOT2 / "config" / "start.json").read_text(encoding="utf-8"))
check(scope2["rules"] == RULES2 and scope2["source_queries"]["pubmed"] == {"thalamus-state": "thalamus state", "thalamus-cortex": "auditory cortex thalamus"}
      and summary2["in_scope"] == IN and summary2["examples_in"][0] == "Thalamic gating of sound." and summary2["questions"] == [QUESTION] and "started" not in summary2,
      "what it saved is on disk, and the summary keeps each title as the source gave it")
status, page = call(f"{W2}/builder/start")
asked_tokens = len(json.dumps({k: builder.facets(tools2.wiki)["questions"]["holistic_in_scope"][k] for k in ("instructions", "criteria")})) // 4
check(status == 200 and page["ready"] and page["drafted"] and not page["started"] and page["summary"]["out_of_scope"] == OUT
      and page["searches"] == {"count": 2, "sources": ["PubMed"], "counted": 2, "records": 824} and page["tags"] == 1 and page["tag_groups"] == ["prep"],
      "the start page has it all: in and out in plain words, examples, the searches with the records they bring, the tags")
check(page["cost"]["tokens"] == 824 * (buildtools.PAPER_TOKENS + asked_tokens) and page["cost"]["usd"] == round(page["cost"]["tokens"] / 1e6 * 0.042, 2)
      and spend_tool.TYPESAFE_PER_M == facets_tool.PRICE_PER_MTOK and page["cost"]["provider"] == "typesafe" and page["cost"]["free"] is False,
      "and what the first screening costs at the decision model's list price")
check(page["limit"] == {"monthly_usd": spend_tool.DEFAULT_LIMIT, "spent_usd": 0.0, "left_usd": spend_tool.DEFAULT_LIMIT, "fits": True}
      and page["decision"]["ready"] is False and "no key yet" in page["decision"]["why"] and not (T / "home" / "spend.sqlite").exists(),
      "beside it the month's limit and what is left of it, and that the decision model has no key yet; looking writes nothing")
bad = [GOOD | {"in_scope": ["One sentence only."]}, GOOD | {"examples_out": ["Visual thalamus and attention"]},
       GOOD | {"examples_out": ["MGB adaptation", "Visual thalamus and attention"]}, GOOD | {"questions": [QUESTION | {"default": "Maybe"}]},
       GOOD | {"questions": [QUESTION | {"question": f"Question number {i}, is it open?"} for i in range(4)]}]
check(all("error" in tools2.start_summary(**b) for b in bad) and json.loads((ROOT2 / "config" / "start.json").read_text(encoding="utf-8")) == summary2
      and "save the scope rules and the searches first" in tools.start_summary(**GOOD).get("error", "x") + buildtools.BuildTools(config.load(T / "wikis" / "sleep" / "wiki.toml")).start_summary(**GOOD).get("error", ""),
      "a summary with one sentence, too few examples, a title on both sides, a default that is no option, four questions, or no saved setup behind it is refused")
PLAN[:] = [{"tool": "edit_document", "args": {"document": "x", "operations": []}}, {"tool": "save_scope", "args": {"rules": RULES2 + " Borderline, out: cochlear implants."}},
           {"tool": "start_summary", "args": GOOD | {"questions": []}}, {"say": "Changed."}]
events = turn(drafting, "This is a setup run. On the start page I chose differently from your defaults.")
results = [e for e in events if e["type"] == "tool_result"]
check([r["ok"] for r in results] == [False, True, True] and "in a setup run" in results[0]["summary"] and not any(e["type"] == "permission" for e in events)
      and call(f"{W2}/builder/start")[1]["summary"]["questions"] == [],
      "the same run takes the person's other answers: the rules change, the summary is written again, and nothing but the setup can be touched")
real_steps = [dict(s) for s in jobs_tool.STEPS]
for s in jobs_tool.STEPS:  # Start runs the wiki's first update; here every step is one that sends nothing
    s.pop("module", None)
    s["argv"] = ["wiki"]
status, begun = call(f"{W2}/builder/start/begin", {})
until = time.time() + 120
while status == 200 and time.time() < until and call(f"{W2}/updates")[1].get("running"):
    time.sleep(0.4)
for s, real in zip(jobs_tool.STEPS, real_steps):
    s.clear()
    s.update(real)
update2 = json.loads((tools2.wiki.kb_dir / "updates" / "state.json").read_text(encoding="utf-8"))
ran = [s["step"] for s in update2["steps"] if s["state"] == "done"]
check(status == 200 and begun["update"]["state"] == "running" and begun["state"]["started"] and call(f"{W2}/builder/start")[1]["started"]
      and "started" in json.loads((ROOT2 / "config" / "start.json").read_text(encoding="utf-8")),
      "Start begins the wiki's first update, and the page says that the build has begun")
check({w["name"]: w["started"] for w in call("/api/wikis")[1]}[W2.rsplit("/", 1)[-1]] is True,
      "and the app is told that the build has started, before any candidate is in")
check(update2["search"] is True and update2["state"] == "done" and "query" in ran and call(f"{W2}/builder/start/begin", {})[0] == 200
      and call(f"{W2}/updates/stop", {})[0] in (200, 409),
      f"the update looks for the papers whether or not a search is due, and runs to its end ({len(ran)} steps ran, the rest had nothing to do)")
until = time.time() + 60
while time.time() < until and call(f"{W2}/updates")[1].get("running"):
    time.sleep(0.4)
from litwik import common as common_tool  # noqa: E402  (bound to the first wiki; only its table definition is used)

tools2.wiki.kb_dir.mkdir(parents=True, exist_ok=True)
conn = sqlite3.connect(tools2.wiki.db_path)
conn.executescript(common_tool.CANDIDATES_DDL)
conn.execute("INSERT OR IGNORE INTO candidates (openalex, title, status) VALUES ('W1', 'Thalamic gating of sound.', 'harvested')")
conn.commit()
conn.close()
builder.forget_counts(tools2.wiki.db_path)
PLAN[:] = [{"tool": "save_scope", "args": {"rules": RULES2 + " Borderline, out: imaging in humans."}}, {"say": "It is being built."}]
events = turn(drafting, "This is a setup run. Change the draft.")
late = next(e for e in events if e["type"] == "tool_result")
check(late["ok"] is False and "already being built" in late["summary"] and "imaging in humans" not in (ROOT2 / "config" / "scope.json").read_text(encoding="utf-8"),
      "once candidates are in, a setup run changes nothing: a change is then put to the person, in the chat")
call(f"/api/agent/sessions/{drafting}", method="DELETE")

shown.clear()
stand_in.mode = "setup"
no_questions = asyncio.run(runtime._ask("AskUserQuestion", ASKED, None))
free_save = asyncio.run(runtime._ask(f"mcp__{agents.BUILD_SERVER}__save_scope", {"queries": {"pubmed": {"mgb-bursts": '"medial geniculate"[tiab] AND burst[tiab]'}}}, None))
bad_save = asyncio.run(runtime._ask(f"mcp__{agents.BUILD_SERVER}__save_questions", BAD_OPTION, None))
other = asyncio.run(runtime._ask("Write", {"file_path": "notes.md", "content": "x"}, None))
check(type(no_questions).__name__ == "PermissionResultDeny" and "nothing is asked while a wiki is drafted" in no_questions.message
      and type(free_save).__name__ == "PermissionResultAllow" and type(bad_save).__name__ == "PermissionResultDeny" and "Not saved" in bad_save.message
      and type(other).__name__ == "PermissionResultDeny" and "only fills in the wiki's setup" in other.message and not shown,
      "Claude Code in a setup run: its questions are turned down, a save goes through without asking, a save that cannot be made goes back to it, "
      "and no other tool is given; the person is shown nothing")
stand_in.mode = "read"

server.should_exit = True
fake.shutdown()
time.sleep(0.5)
check(REAL_BEFORE == (REAL_REGISTRY.read_bytes() if REAL_REGISTRY.is_file() else None), "this machine's own list of wikis was not touched")
shutil.rmtree(T, ignore_errors=True)
failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

"""Tests for the builder (tomlfile.py, builder.py, jobs.py, sources.py, and what discover.py and facets.py gained).

Run:  litwik's Python:  python tests/test_builder.py

Everything happens in a temp folder: litwik's own folder (LITWIK_HOME), the wikis made through the routes, their
knowledge bases and their documents. No wiki of this machine is read or written, and nothing leaves the computer:
the other literature sources and OpenAlex are stood in for by functions that answer from canned records, and the
OpenAI-compatible decision model is a small server on this computer. The service's models are not needed and are
not waited for. Exit code 0 when every check passes.
"""
from __future__ import annotations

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
import urllib.error
import tomllib
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_builder_test_"))
REAL_REGISTRY = Path.home() / ".litwik" / "wikis.toml"
REAL_BEFORE = REAL_REGISTRY.read_bytes() if REAL_REGISTRY.is_file() else None
os.environ.pop("LITWIK_WIKI", None)  # this suite makes its own wikis
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ["PYTHONPATH"] = str(SRC) + os.pathsep + os.environ.get("PYTHONPATH", "")  # the steps run this checkout's tools
os.environ.setdefault("HF_HUB_OFFLINE", "1")
from litwik import builder, config, jobs, service, servicetoken, sources, tomlfile  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def raises(kind, work) -> str:
    try:
        work()
    except kind as exc:
        return str(exc) or kind.__name__
    return ""


print("== 1. Changing a settings file without disturbing it")
TOML = '''# Settings for this wiki.
name = "demo"
title = "Demo wiki"   # shown in the app

[kb]                       # derived data
dir = "~/.demo_kb"

[models]
embed = "org/embed-model"  # a comment worth keeping
rerank = "org/rerank"
'''
out = tomlfile.set_value(TOML, "", "title", 'A "new" title')
check('title = "A \\"new\\" title"   # shown in the app' in out and out.count("\n") == TOML.count("\n") and "# Settings for this wiki." in out,
      "a value is changed on its own line; the comment after it and everything else stay")
out = tomlfile.set_value(TOML, "models", "embed", "other/model")
check('embed = "other/model"  # a comment worth keeping' in out and 'rerank = "org/rerank"' in out, "a value inside a table, its comment kept")
out = tomlfile.set_value(TOML, "kb", "db", "demo.sqlite")
check('dir = "~/.demo_kb"\ndb = "demo.sqlite"\n\n[models]' in out, "a new key goes at the end of its table")
out = tomlfile.set_value(TOML, "seats.decision", "provider", "openai-compatible")
check(out.endswith('\n[seats.decision]\nprovider = "openai-compatible"\n') and tomlfile.set_value(out, "seats.decision", "model", "m").endswith('model = "m"\n'),
      "a table that is not there yet is added, and then extended")
check("rerank" not in tomlfile.set_value(TOML, "models", "rerank", None) and tomlfile.set_value(TOML, "models", "absent", None) == TOML, "None removes a key; removing what is not there changes nothing")
check(tomlfile.set_value(TOML, "", "count", 3).splitlines()[3] == "count = 3" and "flag = true" in tomlfile.set_value(TOML, "kb", "flag", True), "numbers and booleans are written as TOML has them")
check("several lines" in raises(tomlfile.TomlEditError, lambda: tomlfile.set_value('list = [\n  "a",\n]\n', "", "list", "x")), "a value that runs over several lines is refused, not half-replaced")

print("\n== 2. A new wiki from a topic")
TOPIC = "How sleep stages and hippocampal replay consolidate memories in the neocortex."
seed = builder.create("seed", "Seed wiki", str(T / "wikis" / "seed"), TOPIC, str(T / "kb" / "seed"))
root = seed.root
check(all((root / p).exists() for p in ("wiki.toml", "CLAUDE.md", "index.md", "log.md", ".mcp.json", "raw/inbox", "raw/papers", "wiki/overview.md", "wiki/sources",
                                        "discovery", "config/scope.json", "config/facets.json", "config/gold.jsonl", "config/pairs.json", "config/calibration.json")),
      "the folder has its manual, its pages, raw/ and its starting config")
manual = (root / "CLAUDE.md").read_text(encoding="utf-8")
check(TOPIC in manual and "{{" not in manual and "litwik --wiki seed" in manual and "seed-kb" in manual, "the manual is written for this wiki: its topic, its name, no placeholder left")
check(seed.name == "seed" and seed.title == "Seed wiki" and seed.kb_dir == T / "kb" / "seed" and seed.kb_dir.is_dir() and seed.db_path.name == "seed.sqlite",
      "its settings read back: name, title, and the knowledge-base folder that was chosen")
facets0 = json.loads((root / "config" / "facets.json").read_text(encoding="utf-8"))
check(facets0["sets"]["screen"] == ["holistic_in_scope"] and TOPIC in facets0["questions"]["holistic_in_scope"]["instructions"]
      and facets0["questions"]["holistic_in_scope"]["criteria"]["false"].startswith("OUT OF SCOPE"), "the first screening question is worded from the topic")
check(config.registry()["seed"] == root and (T / "home" / "wikis.toml").is_file(), "it is on the list of wikis, in litwik's own folder")
check("already registered" in raises(builder.BuilderError, lambda: builder.create("seed", "x", str(T / "wikis" / "x"), TOPIC))
      and "lowercase" in raises(builder.BuilderError, lambda: builder.create("Bad Name", "x", str(T / "wikis" / "x"), TOPIC))
      and "already has files" in raises(builder.BuilderError, lambda: builder.create("other", "x", str(root), TOPIC))
      and "sentence" in raises(builder.BuilderError, lambda: builder.create("other", "x", str(T / "wikis" / "x"), "too short"))
      and "full path" in raises(builder.BuilderError, lambda: builder.create("other", "x", "relative/folder", TOPIC)),
      "a taken name, a bad name, a folder with files in it, no topic, or a relative path is refused")
plain = builder.create("plain", "", str(T / "wikis" / "plain"), TOPIC)
check(plain.kb_dir == T / "home" / "kb" / "plain" and "# dir = " in (plain.root / "wiki.toml").read_text(encoding="utf-8") and plain.title == "plain",
      "with no knowledge-base folder given, it goes under litwik's own folder, and wiki.toml says so in a comment")
builder.forget("plain")
check("plain" not in config.registry() and (plain.root / "wiki.toml").is_file(), "forgetting a wiki takes it off the list and leaves its folder alone")

# ---------------------------------------------------------------- the service, on the seed wiki only
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
BASE = f"http://127.0.0.1:{PORT}"
import uvicorn  # noqa: E402

app = service.create_app({"seed": seed}, PORT)
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()


def call(path: str, body: dict | None = None, method: str | None = None, headers: dict | None = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()} | (headers or {}))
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

print("\n== 3. A wiki with no knowledge base yet, and wikis added while the service runs")
status, listed = call("/api/wikis")
check(status == 200 and [w["name"] for w in listed] == ["seed"] and listed[0]["database"] is False and listed[0]["works"]["included"] == 0, "a new wiki is served, with nothing in it")
check(call("/api/wikis/seed/stats")[1].get("empty") is True and call("/api/wikis/seed/stats")[1]["papers"] == 0
      and call("/api/wikis/seed/search?q=sleep")[1] == {"query": "sleep", "reranked": False, "ms": 0, "hits": [], "empty": True}
      and call("/api/wikis/seed/papers") == (200, []) and call("/api/wikis/seed/works")[0] == 200 and call("/api/wikis/seed/works/tags")[0] == 200,
      "its statistics, search, papers and works answer empty, not with an error")
check(call("/api/wikis/seed/papers/none")[0] == 409 and call("/api/wikis/seed/citations", {"statement": "x"})[0] == 409 and call("/api/wikis/seed/pages")[0] == 200,
      "what needs a knowledge base says there is none yet; its pages are listed")
new = {"name": "sleep", "title": "Sleep and memory", "folder": str(T / "wikis" / "sleep"), "topic": TOPIC, "kb_dir": str(T / "kb" / "sleep")}
status, made = call("/api/builder/wikis", new)
check(status == 200 and made["name"] == "sleep" and made["served"] and "restart" in made["note"] and (T / "wikis" / "sleep" / "wiki.toml").is_file(), "a wiki is made through the app")
check([w["name"] for w in call("/api/wikis")[1]] == ["seed", "sleep"] and call("/api/wikis/sleep/stats")[1].get("empty") is True and call("/api/wikis/sleep/pages")[0] == 200
      and next(w for w in call("/api/wikis")[1] if w["name"] == "sleep")["mcp"] is None, "and is served at once; its agent tools wait for a restart")
check(call("/api/builder/wikis", new)[0] == 409 and call("/api/builder/wikis", new | {"name": "bad name!"})[0] == 400 and call("/api/builder/wikis", new | {"name": "two", "topic": "short"})[0] == 400,
      "the same refusals come back as 409 and 400")
status, third = call("/api/builder/wikis", new | {"name": "third", "title": "Third", "folder": str(T / "wikis" / "third"), "kb_dir": str(T / "kb" / "third")})
status, gone = call("/api/builder/wikis/third", method="DELETE")
check(status == 200 and "not touched" in gone["note"] and "third" not in [w["name"] for w in call("/api/wikis")[1]] and (T / "wikis" / "third" / "CLAUDE.md").is_file()
      and call("/api/builder/wikis/third", method="DELETE")[0] == 404, "forgetting stops serving it and deletes nothing; forgetting twice is 404")
status, back = call("/api/builder/wikis/register", {"path": str(T / "wikis" / "third")})
check(status == 200 and back["name"] == "third" and "third" in [w["name"] for w in call("/api/wikis")[1]], "a folder that is already a wiki is added to the list and served")
check(call("/api/builder/wikis/register", {"path": str(T / "nowhere")})[0] == 400 and call("/api/builder/wikis/register", {"path": "relative"})[0] == 400, "a folder that is not a wiki is refused")
status, overview = call("/api/builder/wikis")
rows = {w["name"]: w for w in overview["wikis"]}
check(status == 200 and set(rows) == {"seed", "sleep", "third"} and all(r["served"] and r["registered"] for r in rows.values()) and rows["sleep"]["pages"] == 3
      and overview["registry"] == str(T / "home" / "wikis.toml"), "the list shows every wiki, where it is, and what it holds")
shutil.rmtree(T / "wikis" / "third")
status, overview = call("/api/builder/wikis")
check("error" in {w["name"]: w for w in overview["wikis"]}["third"], "a wiki whose folder has gone is still listed, with what is wrong")
call("/api/builder/wikis/third", method="DELETE")

W = "/api/wikis/sleep"
wiki_toml = T / "wikis" / "sleep" / "wiki.toml"
print("\n== 4. Settings")
status, state = call(f"{W}/builder")
st = state["settings"]
check(status == 200 and st["title"] == "Sleep and memory" and st["seats"]["decision"] == {"provider": "typesafe", "model": "jev-1.14.0"} and st["seats"]["chat"] == {"agent": "claude"}
      and set(st["seat_notes"]) == {"embed", "rerank", "decision", "reading", "chat"}, "the settings: title, models, and the model in each of the five seats")
check([(k["service"], k["present"]) for k in st["keys"]] == [("openalex", False), ("typesafe", False)] and st["keys"][0]["file"].endswith("openalex_key.txt")
      and not any("key" in k and k != "keys" for k in st), "keys are shown as present or missing with the file each goes in, never their content")
check(all(f["exists"] for f in st["files"].values()) and st["has_kb"] is False, "and the topic files, all there")
status, saved = call(f"{W}/builder/settings", {"title": "Sleep, replay and memory", "seats": {"decision": {"provider": "openai-compatible", "agent": "fake", "model": "fake-model"}}}, "PUT")
text = wiki_toml.read_text(encoding="utf-8")
check(status == 200 and saved["title"] == "Sleep, replay and memory" and saved["seats"]["decision"] == {"provider": "openai-compatible", "model": "fake-model", "agent": "fake"}
      and "# Settings for this wiki" in text and "# derived data" in text and '[seats.decision]\nprovider = "openai-compatible"' in text and saved["note"] == "",
      "a change is written into wiki.toml, with its comments kept")
check(next(w for w in call("/api/wikis")[1] if w["name"] == "sleep")["title"] == "Sleep, replay and memory", "and the running service uses it at once")
status, saved = call(f"{W}/builder/settings", {"embed": "org/another-embedder"}, "PUT")
check(status == 200 and saved["models"]["embed"] == "org/another-embedder" and "rebuild" in saved["note"], "changing the embedding model says what has to be done next")
call(f"{W}/builder/settings", {"embed": config.DEFAULT_EMBED}, "PUT")
check(call(f"{W}/builder/settings", {"embed": "not a model"}, "PUT")[0] == 400 and call(f"{W}/builder/settings", {"name": "x"}, "PUT")[0] == 400
      and call(f"{W}/builder/settings", {"seats": {"cook": {"agent": "x"}}}, "PUT")[0] == 400 and call(f"{W}/builder/settings", {"documents_dir": "relative"}, "PUT")[0] == 400
      and call("/api/wikis/nope/builder")[0] == 404, "a model name that is not one, a setting that cannot be changed here, an unknown seat or wiki is refused")

print("\n== 5. Scope and sources")
sc = state["scope"]
check(sc["topic"] == TOPIC, "a new wiki keeps its topic sentence in the scope file, for the screening prompts")
index_links = (T / "wikis" / "sleep" / "index.md").read_text(encoding="utf-8")
check(all(f"[[{name}]]" in index_links for name in ("overview", "reading-queue", "pdf-checklist")),
      "a new wiki's index lists its overview, reading queue and PDF checklist, so the page checker finds nothing missing")
status, saved = call(f"{W}/builder/scope", {"topic": "  how sleep   consolidates memories. "}, "PUT")
check(status == 200 and saved["topic"] == "how sleep consolidates memories" and saved["rules"] == sc["rules"]
      and json.loads((T / "wikis" / "sleep" / "config" / "scope.json").read_text(encoding="utf-8"))["topic"] == "how sleep consolidates memories",
      "the topic can be reworded on its own; it is tidied and written to the file")
check(sc["rules"].startswith("IN SCOPE") and "probes" not in sc and "probes" not in json.loads((T / "wikis" / "sleep" / "config" / "scope.json").read_text(encoding="utf-8"))
      and [s["id"] for s in sc["sources"]] == ["openalex", "pubmed", "europepmc", "crossref", "arxiv", "biorxiv"]
      and all(s["queries"] == {} and s["syntax"] and s["note"] for s in sc["sources"]), "the scope starts from the topic; six sources are offered, none used yet")
scope_file = T / "wikis" / "sleep" / "config" / "scope.json"
body = {"rules": "IN SCOPE: sleep and memory consolidation. OUT OF SCOPE: sleep disorders without a memory measure.",
        "probes": ["Slow-wave sleep strengthens declarative memories.", "  Hippocampal replay during sleep predicts later recall.  ", ""],
        "queries": {"openalex": {"sleep-memory": '"sleep" AND "memory consolidation"'}, "pubmed": {"replay": "hippocampal replay[tiab] AND sleep[tiab]"}, "arxiv": {"models": "all:sleep AND all:replay"}},
        "limits": {"pubmed": 50}, "note": "First real scope."}
status, saved = call(f"{W}/builder/scope", body, "PUT")
on_disk = json.loads(scope_file.read_text(encoding="utf-8"))
check(status == 200 and on_disk["queries"] == body["queries"]["openalex"] and on_disk["source_queries"] == {"pubmed": body["queries"]["pubmed"], "arxiv": body["queries"]["arxiv"]}
      and on_disk["source_limits"] == {"pubmed": 50} and "probes" not in on_disk and "probes" not in saved,
      "rules and each source's searches are written to the scope file; OpenAlex's stay where the tools expect them; probes, which fed only the prefilter, are no longer taken")
check("First real scope." in next(iter(sorted(on_disk["changelog"].items(), reverse=True)))[1] and "_doc" in on_disk and len(list((scope_file.parent / "history").glob("scope-*.json"))) == 1
      and {s["id"]: len(s["queries"]) for s in saved["sources"]} == {"openalex": 1, "pubmed": 1, "europepmc": 0, "crossref": 0, "arxiv": 1, "biorxiv": 0},
      "the change is logged in the file, what the file held is kept, and the version before is in config/history")
status, saved = call(f"{W}/builder/scope", {"queries": {"arxiv": {}}}, "PUT")
check(status == 200 and "arxiv" not in json.loads(scope_file.read_text(encoding="utf-8"))["source_queries"], "a source whose searches are all removed is no longer used")
check(call(f"{W}/builder/scope", {"rules": "  "}, "PUT")[0] == 400 and call(f"{W}/builder/scope", {"queries": {"pubmed": {"Bad Name": "x"}}}, "PUT")[0] == 400
      and call(f"{W}/builder/scope", {"queries": {"scholar": {"a": "x"}}}, "PUT")[0] == 400 and call(f"{W}/builder/scope", {"limits": {"pubmed": 0}}, "PUT")[0] == 400, "empty rules, a bad search name, an unknown source or a limit of zero is refused")

print("\n== 5a. A changed rule words a made in-scope question again; one with answers only when the person rebuilds")
status, made5 = call("/api/builder/wikis", new | {"name": "reword", "title": "Reword", "folder": str(T / "wikis" / "reword"), "kb_dir": str(T / "kb" / "reword")})
W5 = "/api/wikis/reword"
scope5, facets5 = T / "wikis" / "reword" / "config" / "scope.json", T / "wikis" / "reword" / "config" / "facets.json"
first5 = json.loads(scope5.read_text(encoding="utf-8"))
made_question = builder.screen_question(first5["topic"], first5["rules"])
db5 = Path(call(f"{W5}/builder")[1]["settings"]["db"])
db5.parent.mkdir(parents=True, exist_ok=True)
conn5 = sqlite3.connect(db5)
conn5.execute("CREATE TABLE IF NOT EXISTS facet_qa (openalex TEXT, question TEXT, qhash TEXT, model TEXT, answer TEXT, at TEXT, PRIMARY KEY (openalex, question, qhash, model))")
conn5.execute("INSERT OR REPLACE INTO facet_qa VALUES ('W1', 'holistic_in_scope', ?, 'm', '{}', '')", (builder.qhash(made_question),))
conn5.commit()
conn5.close()
builder.forget_counts(str(db5))
status, left = call(f"{W5}/builder/scope", {"rules": "IN SCOPE: sleep and memory. OUT OF SCOPE: sleep disorders."}, "PUT")
question5 = json.loads(facets5.read_text(encoding="utf-8"))["questions"]["holistic_in_scope"]
check(status == 200 and made5.get("name") == "reword" and question5 == made_question, "a made question that papers have answers to is left when the rules change")
status, again5 = call(f"{W5}/builder/scope", {"rules": "IN SCOPE: sleep and memory; reviews too. OUT OF SCOPE: sleep disorders.", "reword": True}, "PUT")
question5 = json.loads(facets5.read_text(encoding="utf-8"))["questions"]["holistic_in_scope"]
check(status == 200 and question5 == builder.screen_question(first5["topic"], again5["rules"]) and question5["criteria"]["true"] == "IN SCOPE: sleep and memory; reviews too."
      and question5 != made_question,
      "Build's save words it again from the rules as they now are, also when an earlier change had left it as it was")
own5 = json.loads(facets5.read_text(encoding="utf-8"))
own5["questions"]["holistic_in_scope"] = {"type": "noul", "instructions": "Is this a study of sleep and memory?", "criteria": {"true": "yes", "false": "no"}}
facets5.write_text(json.dumps(own5, indent=1), encoding="utf-8")
call(f"{W5}/builder/scope", {"rules": again5["rules"] + " Theses are out.", "reword": True}, "PUT")
check(json.loads(facets5.read_text(encoding="utf-8"))["questions"]["holistic_in_scope"]["instructions"] == "Is this a study of sleep and memory?",
      "a question someone worded themselves is never reworded")
call("/api/builder/wikis/reword", method="DELETE")

print("\n== 5b. The wiki's focus: a core topic and a number of ties, set from the Database page")
status, none = call(f"{W}/builder/focus")
check(status == 200 and none == {"on": False, "core": "", "tags": [], "ties": 0, "questions": 0, "words": False, "keep": 0},
      "a wiki without a focus says so")
check(call(f"{W}/builder/focus", {"core": "sleep", "ties": 5}, "PUT")[0] == 400 and "focus" not in json.loads(scope_file.read_text(encoding="utf-8")),
      "a focus is not turned on without what makes a work core, and nothing is written")
by_hand = json.loads(scope_file.read_text(encoding="utf-8"))
by_hand["focus"] = {"core": "sleep", "questions": ["holistic_in_scope"], "words": "sleep|replay", "ties": 3, "keep": ["a-2011-sleep", "b-2012-sleep"]}
scope_file.write_text(json.dumps(by_hand, indent=1), encoding="utf-8")
status, set_now = call(f"{W}/builder/focus", {"core": "  sleep and   memory ", "tags": ["method/fmri", "species/mouse", "method/fmri"], "ties": 8}, "PUT")
on_disk = json.loads(scope_file.read_text(encoding="utf-8"))
check(status == 200 and set_now == {"on": True, "core": "sleep and memory", "tags": ["method/fmri", "species/mouse"], "ties": 8, "questions": 1, "words": True, "keep": 2}
      and on_disk["focus"] == {"core": "sleep and memory", "questions": ["holistic_in_scope"], "words": "sleep|replay", "ties": 8,
                               "keep": ["a-2011-sleep", "b-2012-sleep"], "tags": ["method/fmri", "species/mouse"]}
      and on_disk["rules"] == by_hand["rules"] and on_disk["queries"] == by_hand["queries"],
      "the page sets the core's name, its tags and the number of ties; the questions, the pattern on titles and the papers kept by hand stay as they are")
check("The focus set in the app: sleep and memory, 8 ties." in "".join(on_disk["changelog"].values())
      and any(json.loads(f.read_text(encoding="utf-8")).get("focus", {}).get("ties") == 3 for f in (scope_file.parent / "history").glob("scope-*.json")),
      "the change is in the scope file's log, and the file it replaced is kept")
status, off = call(f"{W}/builder/focus", {"ties": 0}, "PUT")
check(status == 200 and off["on"] is False and off["tags"] == ["method/fmri", "species/mouse"] and off["keep"] == 2
      and json.loads(scope_file.read_text(encoding="utf-8"))["focus"]["keep"] == ["a-2011-sleep", "b-2012-sleep"],
      "0 ties turns the focus off and keeps its definition and the kept papers")
check(call(f"{W}/builder/focus", {"tags": ["not a tag"]}, "PUT")[0] == 400 and call(f"{W}/builder/focus", {"ties": -1}, "PUT")[0] == 400
      and call(f"{W}/builder/focus", {"ties": True}, "PUT")[0] == 400 and call(f"{W}/builder/focus", {"ties": 2.5}, "PUT")[0] == 400
      and call(f"{W}/builder/focus")[1] == off, "a tag that is not one, or a number of ties that is not a whole number from 0, is refused and changes nothing")
check(call(f"{W}/builder/focus/report?at=3,8")[1] == {"focus": False}, "with the focus off, or no knowledge base yet, there is nothing to count")
by_hand = json.loads(scope_file.read_text(encoding="utf-8"))
by_hand.pop("focus")
scope_file.write_text(json.dumps(by_hand, indent=1), encoding="utf-8")

print("\n== 6. Questions and tags")
fa = state["facets"]
facets_file = T / "wikis" / "sleep" / "config" / "facets.json"
first_version = fa["version"]
check(list(fa["questions"]) == ["holistic_in_scope"] and fa["questions"]["holistic_in_scope"]["answered"] == 0 and fa["tag_map"] == {} and first_version.startswith("v1-"),
      "a new wiki has the one in-scope question and no tags")
before = json.loads(facets_file.read_text(encoding="utf-8"))
kept = before["questions"]["holistic_in_scope"]
check(before["version"].startswith("v3-") and "how sleep consolidates memories" in kept["instructions"] and kept["criteria"]["true"] == "IN SCOPE: sleep and memory consolidation."
      and kept["criteria"]["false"] == "OUT OF SCOPE: sleep disorders without a memory measure." and (facets_file.parent / f"facets-{first_version}.json").is_file(),
      "the in-scope question, still the one made from the topic, was worded again when the topic and then the rules changed")
questions = {"holistic_in_scope": {k: kept[k] for k in ("type", "instructions", "criteria")},
             "sleep_recorded": {"type": "noul", "instructions": "Does the study record sleep with polysomnography or EEG?",
                                "criteria": {"true": "Sleep is recorded and staged.", "false": "Sleep is not recorded, or only reported by the subject."}},
             "species": {"type": "choice", "instructions": "Which species does the study mainly use?", "criteria": {"human": "Humans", "rodent": "Rats or mice", "other": "Anything else"}}}
body = {"questions": questions, "sets": {"screen": ["holistic_in_scope"], "facets": ["sleep_recorded"], "scope": ["holistic_in_scope", "sleep_recorded"], "tags": ["sleep_recorded", "species"]},
        "tag_map": {"method/polysomnography": ["sleep_recorded"], "species/human": ["species=human"], "species/rodent": ["species=rodent"]}, "thresholds": {"sleep_recorded": 0.6},
        "note": "Added the sleep recording question and the species choice."}
status, saved = call(f"{W}/builder/facets", body, "PUT")
on_disk = json.loads(facets_file.read_text(encoding="utf-8"))
check(status == 200 and list(on_disk["questions"]) == list(questions) and on_disk["questions"]["holistic_in_scope"] == kept and on_disk["tag_map"] == body["tag_map"]
      and on_disk["thresholds"] == {"sleep_recorded": 0.6} and saved["groups"] == ["method", "species"], "questions, sets, tags and cuts are written; a question that was not touched is written back exactly as it was")
check(on_disk["version"].startswith("v4-") and on_disk["changes"].startswith("v4 (") and "Added the sleep recording question" in on_disk["changes"]
      and (facets_file.parent / f"facets-{before['version']}.json").is_file(), "the version moves on, the change is noted, and the version before is kept beside the file")
status, same = call(f"{W}/builder/facets", body | {"note": ""}, "PUT")
check(status == 200 and json.loads(facets_file.read_text(encoding="utf-8"))["version"] == on_disk["version"], "saving the same thing again changes nothing")
bad = [body | {"tag_map": {"species/cat": ["species=cat"]}}, body | {"tag_map": {"method/x": ["no_such_question"]}}, body | {"tag_map": {"Method X": ["sleep_recorded"]}},
       body | {"tag_map": {"species/all": ["species"]}}, body | {"sets": {"screen": ["missing"]}}, body | {"thresholds": {"sleep_recorded": 1.5}},
       body | {"questions": questions | {"one_option": {"type": "choice", "instructions": "Which one of these is it?", "criteria": {"only": "one"}}}},
       body | {"questions": questions | {"Bad-Name": questions["sleep_recorded"]}}, body | {"questions": questions | {"no_words": {"type": "noul", "instructions": "", "criteria": {"true": "a", "false": "b"}}}},
       body | {"questions": questions | {"half": {"type": "noul", "instructions": "Is this a complete yes/no question?", "criteria": {"true": "yes"}}}}]
check([call(f"{W}/builder/facets", b, "PUT")[0] for b in bad] == [400] * len(bad),
      "a tag from an option or question that does not exist, a badly named tag or question, a choice tag without its option, a set naming a missing question, a cut "
      "outside 0-1, a choice with one option, or a question without its wording is refused")
check(json.loads(facets_file.read_text(encoding="utf-8")) == on_disk, "and a refused save writes nothing")

print("\n== 7. The steps, under the five lines of an update, and steps run from the app")


def steps_of(pipe: dict) -> dict:
    return {s["id"]: s for line in pipe["lines"] for g in line["groups"] for s in g["steps"]}


def by_line(pipe: dict) -> dict:
    return {line["id"]: [s["id"] for g in line["groups"] for s in g["steps"]] for line in pipe["lines"]}


status, pipe = call(f"{W}/pipeline")
check(status == 200 and [line["id"] for line in pipe["lines"]] == ["find", "screen", "search", "wiki", "check"]
      and [line["title"] for line in pipe["lines"]] == ["Find new papers", "Screen them", "Make them searchable", "Read them into the wiki", "Check the result"]
      and "stages" not in pipe and pipe["has_kb"] is False
      and pipe["running"] is None and pipe["held"] == "" and pipe["decision_seat"]["agent"] == "fake", "the steps are grouped under the five lines of an update, in order")
steps = steps_of(pipe)
check(steps["screen"]["paid"] and not steps["screen-cost"]["paid"] and steps["query"]["command"] == "litwik discover query" and "argv" not in steps["query"]
      and steps["screen-next"]["command"] == "python -m litwik.screen next --json" and "module" not in steps["screen-next"]
      and steps["screen-accept"]["command"] == "python -m litwik.screen accept --json"
      and {g["title"] for line in pipe["lines"] for g in line["groups"] if g["agent_request"]} == {"An optional re-read by agents, from the likeliest down", "Duplicates"}
      and "litwik.screen next" in next(g for g in pipe["lines"][1]["groups"] if "re-read" in g["title"])["agent_request"]
      and [line["id"] for line in pipe["lines"] if line["agent_request"]] == ["wiki"],
      "each step says what it runs, what it calls and whether it is billed; what an agent does carries the request to put to it")
lines_now = by_line(pipe)
check(lines_now["find"] == ["seed", "query", "links", "fetch", "abstracts", "authors"]
      and lines_now["screen"] == ["screen-cost", "screen", "screen-accept", "screen-rejudge-ask", "screen-rejudge", "embed", "ties-collect", "ties-report", "ties-apply",
                                  "screen-next", "screen-status", "import",
                                  "rank", "shortlist-preview", "shortlist", "batches",
                                  "dedupe-links", "dedupe-cost", "dedupe-score", "dedupe-plan", "dedupe-preview", "dedupe-apply", "tags-cost", "tags-ask", "tags"]
      and steps["dedupe-score"]["paid"] and not steps["dedupe-cost"]["paid"] and steps["dedupe-preview"]["command"] == "litwik dedupe apply --dry-run"
      and steps["ties-apply"]["command"] == "python -m litwik.ties apply --json" and steps["ties-collect"]["calls"] == ["OpenAlex"] and not steps["ties-collect"]["paid"],
      "finding, screening (the question and the model's word on it, the wiki's focus, an optional re-read, duplicates, tags) and their billed steps")
gone = {"prefilter", "calib-sample", "calib-merge", "calib-report", "screen-labeled", "model-test"}
check(not gone & set(steps) and all("prefilter" not in s["label"].lower() and "calibration sample" not in s["label"].lower() for s in steps.values())
      and all(call(f"{W}/jobs", {"step": step, "confirmed": True})[0] == 404 for step in sorted(gone)),
      "the prefilter and the calibration sample are not steps of the app any more: nothing lists them and nothing starts them")
check({k for k, s in steps.items() if s["asks"]} == {"build", "ahead-reindex", "rank", "shortlist", "dedupe-apply", "screen-accept", "screen-rejudge", "ties-apply", "pages"}
      and all(len(steps[k]["asks"]) > 40 for k in ("build", "ahead-reindex", "rank", "shortlist", "dedupe-apply", "screen-accept", "screen-rejudge", "ties-apply", "pages"))
      and steps["screen-accept"]["dry"] == "dry" and steps["ties-apply"]["dry"] == "dry" and steps["screen-rejudge"]["dry"] == "dry"
      and steps["screen-rejudge-ask"]["paid"] and steps["screen-rejudge-ask"]["command"] == "litwik facets ask --set screen --sample model",
      "the steps that rewrite a lot say what they rewrite: build, indexing every fetched paper again, rank, the shortlist, the merge of duplicate records, "
      "taking the model's word (the first time and again), and parking what is out of focus, and reading papers into the wiki")
asked_first = {step: call(f"{W}/jobs", {"step": step}) for step in ("build", "rank", "shortlist", "dedupe-apply", "screen-accept", "screen", "dedupe-score", "tags-ask")}
check(all(status == 428 and "yes first" in body["error"] for status, body in asked_first.values()) and call(f"{W}/pipeline")[1]["recent"] == []
      and "rebuilds" in asked_first["build"][1]["error"] and "bills" in asked_first["screen"][1]["error"],
      "a step that rewrites a lot, or that is billed, is not started without a yes, whoever calls the route; it says what it would do")
from litwik import common  # noqa: E402  (bound to the seed wiki, the first one the service was given)

db = T / "kb" / "sleep" / "sleep.sqlite"
conn = sqlite3.connect(db)
conn.executescript(common.CANDIDATES_DDL)
for i in range(1, 7):
    conn.execute("INSERT INTO candidates (openalex, doi, title, abstract, year, venue, type, status, found_via, round) VALUES (?, ?, ?, ?, ?, ?, 'article', 'harvested', 'query:sleep-memory', 0)",
                 (f"W{i}", f"10.1/s{i}", f"Sleep study {i}", f"Abstract of sleep study {i}: replay during slow-wave sleep.", 2015 + i, "Journal of Sleep"))
conn.commit()
conn.close()


def run(step: str, options: dict | None = None, wait: float = 120.0) -> tuple[int, dict]:
    status, job = call(f"{W}/jobs", {"step": step, "options": options or {}, "confirmed": True})
    if status != 200:
        return status, job
    until = time.time() + wait
    while time.time() < until:
        status, job = call(f"/api/jobs/{job['id']}")
        if not job["running"]:
            break
        time.sleep(0.4)
    return status, job


status, first = call(f"{W}/jobs", {"step": "report"})
status2, second = call(f"{W}/jobs", {"step": "lint"})
check(status == 200 and first["running"] and first["command"] == "litwik --wiki sleep discover report" and status2 == 409 and "one runs at a time" in second["error"],
      "a step starts as its own process; a second one on the same wiki waits its turn")
check(call(f"{W}/pipeline")[1]["running"]["id"] == first["id"], "the pipeline shows what is running")
while call(f"/api/jobs/{first['id']}")[1]["running"]:
    time.sleep(0.3)
status, done = call(f"/api/jobs/{first['id']}")
check(done["ok"] is True and done["log"].startswith("$ litwik --wiki sleep discover report") and "status: {'harvested': 6}" in done["log"]
      and (T / "wikis" / "sleep" / "discovery" / "candidates.jsonl").read_text(encoding="utf-8").count("\n") == 6 and list((T / "kb" / "sleep" / "jobs").glob("*-report-*.log")),
      "it finishes, its output is kept and shown, and the tool did its work on that wiki (a wiki that was never built)")
check(call(f"{W}/jobs", {"step": "format-disk"})[0] == 404 and call(f"{W}/jobs", {"step": "shortlist", "options": {"cut": 5}})[0] == 400
      and call(f"{W}/jobs", {"step": "report", "options": {"cut": 0.2}})[0] == 400 and call(f"{W}/jobs", {"step": "query", "options": {"source": "scholar"}})[0] == 400
      and call("/api/jobs/nope")[0] == 404 and call("/api/jobs/nope/stop", {})[0] == 404,
      "only the listed steps can be started, with the options each declares; an unknown job is 404")
status, mock = run("screen", {"backend": "mock", "limit": 4})
rows = sqlite3.connect(db).execute("SELECT model, count(*), min(answer) FROM facet_qa GROUP BY model").fetchall()
check(mock["ok"] is True and "4 papers answered" in mock["log"] and len(rows) == 1 and rows[0][:2] == ("mock", 4) and '"noul"' in rows[0][2],
      "a practice run of the in-scope question stores made-up answers under the model 'mock' and sends nothing")
check(call(f"{W}/builder")[1]["facets"]["questions"]["holistic_in_scope"]["answered"] == 4
      and {n["label"]: n["value"] for n in call(f"{W}/pipeline")[1]["lines"][1]["numbers"]}["with a probability"] == 4 and len(call(f"{W}/pipeline")[1]["recent"]) == 2,
      "the builder then shows how many papers have an answer to that wording")
status, stopped = call(f"/api/jobs/{mock['id']}/stop", {})
check(status == 200 and stopped["running"] is False and stopped["ok"] is True, "stopping a step that has ended leaves it as it ended")

print("\n== 8. The decision seat: a model behind an OpenAI-compatible endpoint (a stand-in on this computer)")
SEEN: list[dict] = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D102 - quiet
        pass

    def do_POST(self):  # noqa: N802 - the name http.server calls
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        SEEN.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        if "response_format" in body and len(SEEN) == 1:  # the first time: an endpoint that does not take the JSON mode
            reply, code = {"error": {"message": "response_format is not supported"}}, 400
        else:
            asked = json.loads(body["messages"][1]["content"])["questions"]
            answers = {name: (0.9 if q["type"] == "noul" else {k: (3 if i == 0 else 1) for i, k in enumerate(q["criteria"])}) for name, q in asked.items()}
            reply, code = {"choices": [{"message": {"content": "```json\n" + json.dumps({"answers": answers}) + "\n```"}}], "usage": {"prompt_tokens": 210, "completion_tokens": 12}}, 200
        data = json.dumps(reply).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


fake = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=fake.serve_forever, daemon=True).start()
(T / "home" / "agents.toml").write_text(f'[agents.fake]\nkind = "openai-compatible"\nlabel = "Stand-in"\nbase_url = "http://127.0.0.1:{fake.server_address[1]}/v1"\n', encoding="utf-8")
status, preview = run("shortlist-preview", {"cut": 0.5, "backend": "mock"})
check(preview["ok"] and '"scored": 4' in preview["log"] and "no calibration sample" in preview["log"] and "dry run" in preview["log"],
      "the shortlist can be previewed on a wiki with no calibration sample, from a practice run's answers, and changes nothing")
check("backend" not in steps_of(call(f"{W}/pipeline")[1])["shortlist"].get("options", {}),
      "made-up answers can be previewed, never applied")
status, ask = run("screen", {"limit": 3})
rows = sqlite3.connect(db).execute("SELECT openalex, answer FROM facet_qa WHERE model = 'fake-model' ORDER BY openalex").fetchall()
check(ask.get("ok") is True and "model fake-model" in ask["log"] and "nothing is billed" in ask["log"] and '"free": true' in ask["log"] and len(rows) == 3
      and all(json.loads(a) == {"type": "noul", "noul": 0.9} for _, a in rows), "the questions go to the model the seat names, and its answers are stored under that model's name"
      + ("" if ask.get("ok") else f": {ask.get('log', ask)[-300:]}"))
sent = SEEN[-1]["body"] if SEEN else {}
paper = json.loads(sent["messages"][1]["content"])["paper"] if sent else {}
check(len(SEEN) == 4 and "response_format" in SEEN[0]["body"] and sum("response_format" not in s["body"] for s in SEEN) == 1 and SEEN[0]["path"] == "/v1/chat/completions"
      and SEEN[0]["auth"] is None,
      "an endpoint that refuses the JSON mode is asked again without it; a local endpoint is sent no key")
check(sent.get("model") == "fake-model" and set(paper) == {"title", "abstract", "journal", "publication_type"} and paper["journal"] == "Journal of Sleep",
      "only the title, abstract, journal and publication type are sent")
check(sqlite3.connect(db).execute("SELECT count(*) FROM facet_qa WHERE model = 'mock'").fetchone()[0] == 4, "the answers stored earlier under another model are untouched")
status, again = run("screen", {"limit": 3})
check(again.get("ok") is True and sqlite3.connect(db).execute("SELECT count(*) FROM facet_qa WHERE model = 'fake-model'").fetchone()[0] == 6 and len(SEEN) == 7,
      "a second run asks only the papers that still lack an answer")
from litwik import facets  # noqa: E402

qs = {"a": {"type": "noul", "criteria": {"true": "", "false": ""}}, "b": {"type": "noul", "criteria": {}}, "c": {"type": "choice", "criteria": {"x": "", "y": "", "z": ""}},
      "d": {"type": "choice", "criteria": {"x": "", "y": ""}}, "e": {"type": "noul", "criteria": {}}}
got = facets.openai_answers('Here you go: {"answers": {"a": 0.25, "b": 1.7, "c": {"x": 2, "y": 6, "q": 9}, "d": "x", "e": true}}', qs)
check(set(got) == {"a", "c"} and got["a"] == {"type": "noul", "noul": 0.25} and got["c"]["choice"] == "y" and got["c"]["probabilities"] == {"x": 0.25, "y": 0.75, "z": 0.0},
      "a reply is checked: a probability outside 0-1, a choice with no probabilities or a bare true is dropped; a choice is made to sum to 1 over its own options")
check(facets.PROVIDER == "typesafe" and facets.MODEL == "jev-1.14.0" and facets.cost(1e6) == "$0.04", "a wiki that names no seat keeps the default model, under the same name as before")
fake.shutdown()

print("\n== 9. The other sources, with the network stood in for")
PAGES: list[str] = []


def canned(url: str) -> bytes:
    PAGES.append(url)
    parts = urllib.parse.urlsplit(url)
    q = dict(urllib.parse.parse_qsl(parts.query))
    if "eutils" in parts.netloc:
        ids = [str(1000 + i) for i in range(5)]
        start = int(q["retstart"])
        return json.dumps({"esearchresult": {"count": "5", "idlist": ids[start:start + int(q["retmax"])]}}).encode()
    if "europepmc" in parts.path:
        if q["cursorMark"] == "*":
            return json.dumps({"hitCount": 3, "nextCursorMark": "next", "resultList": {"result": [{"doi": "https://doi.org/10.1/EPMC1", "pmid": "2001"}, {"pmid": "2002"}, {"id": "PPR9"}]}}).encode()
        return json.dumps({"hitCount": 3, "nextCursorMark": "next", "resultList": {"result": []}}).encode()
    if "crossref" in parts.netloc:
        return json.dumps({"message": {"items": [{"DOI": "10.1/CR1"}, {"DOI": "10.1/cr2"}] if q["offset"] == "0" and q["sort"] == "score" else []}}).encode()
    if "arxiv" in parts.netloc:
        return ('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom"><entry><id>http://arxiv.org/abs/2101.00001v2</id>'
                "<arxiv:doi>10.1/Journal1</arxiv:doi></entry><entry><id>http://arxiv.org/abs/q-bio/0601001v1</id></entry></feed>").encode()
    raise AssertionError(f"a request left the stand-in: {url}")


check(sources.pubmed("sleep[tiab]", 4, canned) == [{"pmid": str(1000 + i)} for i in range(4)] and "tool=litwik" in PAGES[0] and "email" not in PAGES[0] and "api_key" not in PAGES[0],
      "PubMed: PMIDs, up to the limit; the request names the tool and carries no contact details or key")
check(sources.europepmc("sleep", 10, canned) == [{"doi": "10.1/epmc1", "pmid": "2001"}, {"pmid": "2002"}], "Europe PMC: DOIs in lower case and PMIDs, page after page; a hit with neither is left out")
PAGES.clear()
check(sources.biorxiv("sleep AND replay", 5, canned) == [{"doi": "10.1/epmc1", "pmid": "2001"}, {"pmid": "2002"}]
      and "SRC:PPR" in urllib.parse.unquote_plus(PAGES[0]) and 'PUBLISHER:"bioRxiv"' in urllib.parse.unquote_plus(PAGES[0]), "bioRxiv and medRxiv: the same search, limited to those two preprint servers")
check(sources.crossref("sleep replay", 10, canned) == [{"doi": "10.1/cr1"}, {"doi": "10.1/cr2"}], "Crossref: DOIs")
check(sources.arxiv("all:sleep", 10, canned) == [{"doi": "10.48550/arxiv.2101.00001", "also": "10.1/journal1"}, {"doi": "10.48550/arxiv.q-bio/0601001"}],
      "arXiv: its own DOI for each preprint, and the journal's when the authors gave one")
check(sources.identifiers([{"doi": "10.1/a", "pmid": "1"}, {"pmid": "2"}, {"doi": "10.1/a"}, {"doi": "10.1/b", "also": "10.1/c"}, {"pmid": "2"}]) == (["10.1/a", "10.1/b", "10.1/c"], ["2"]),
      "identifiers are counted once: DOIs, and the PMIDs of hits that came without one")
check(set(sources.SEARCH) == set(builder.SOURCES) - {"openalex"} == set(sources.PAUSE) == set(sources.DEFAULT_LIMIT) and sources.PAUSE["arxiv"] >= 3, "every source offered in the app has its search, its wait and its limit")

print("\n== 10. `discover query` with those sources (OpenAlex stood in for as well)")
from litwik import discover  # noqa: E402  (bound to the seed wiki)

builder.save_scope(seed, {"queries": {"openalex": {"own": '"sleep" AND replay'}, "pubmed": {"replay": "replay[tiab]"}, "europepmc": {"sws": "slow wave sleep"}, "arxiv": {"models": "all:sleep"}},
                          "limits": {"pubmed": 3}})
discover.scope.cache_clear()
ASKED: list[str] = []
PAGING: list[bool] = []  # whether each OpenAlex search asked for cursor paging, which needs a key


def work(n: int, doi: str = "", pmid: str = "", kind: str = "article") -> dict:
    return {"id": f"https://openalex.org/W{n}", "doi": f"https://doi.org/{doi}" if doi else None, "display_name": f"Work {n}", "publication_year": 2020, "type": kind,
            "cited_by_count": n, "primary_location": {"source": {"display_name": "A Journal"}}, "ids": {"pmid": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}"} if pmid else {},
            "open_access": {"oa_status": "gold"}, "abstract_inverted_index": {"Sleep": [0], "replay": [1]}, "authorships": [{"author": {"display_name": "A. Author"}}]}


KNOWN = {"doi:10.1/epmc1": work(11, "10.1/epmc1", "2001"), "pmid:2002": work(12, pmid="2002"), "pmid:1000": work(13, "10.1/p0", "1000"), "pmid:1001": work(14, pmid="1001"),
         "pmid:1002": work(15, pmid="1002", kind="editorial"), "doi:10.48550/arxiv.2101.00001": work(16, "10.48550/arxiv.2101.00001", kind="preprint"), "doi:10.1/journal1": work(17, "10.1/journal1")}


def openalex(path: str, params: dict) -> dict:
    flt = params["filter"]
    ASKED.append(flt)
    if flt.startswith("title_and_abstract.search:"):
        PAGING.append("cursor" in params)
        return {"results": [work(10, "10.1/own")], "meta": {"next_cursor": None, "count": 5000}}
    kind, _, values = flt.partition(":")
    return {"results": [KNOWN[f"{kind}:{v}"] for v in values.split("|") if f"{kind}:{v}" in KNOWN]}


discover.get = openalex
discover.fetch_source = lambda url, pause=0.0: canned(url)
seed_db = common.connect(seed.db_path)
seed_db.executescript(common.CANDIDATES_DDL + discover.META_DDL)
common.migrate_candidates(seed_db)
PAGES.clear()
discover.cmd_query(seed_db, None)
found = {r["openalex"]: r["found_via"] for r in seed_db.execute("SELECT openalex, found_via FROM candidates")}
check(found == {"W10": "query:own", "W13": "pubmed:replay", "W14": "pubmed:replay", "W11": "europepmc:sws", "W12": "europepmc:sws", "W16": "arxiv:models", "W17": "arxiv:models"},
      f"each source's hits become candidates with OpenAlex's records, marked with the source and search that found them; an editorial is left out: {found}")
check(any(f.startswith("pmid:1000|1001|1002") for f in ASKED) and any(f == "doi:10.1/epmc1" for f in ASKED) and any(f == "pmid:2002" for f in ASKED)
      and any("retmax=3" in u for u in PAGES) and not any("crossref" in u for u in PAGES),
      "identifiers are looked up in OpenAlex by DOI, or by PMID when there is no DOI; a source's limit is kept; a source with no searches is not asked")
check(PAGING == [False] and not discover.KEY_FILE.exists(), "with no OpenAlex key, a search takes its first page and does not ask for more")
(T / "home" / "keys").mkdir(parents=True, exist_ok=True)
(T / "home" / "keys" / "openalex_key.txt").write_text("not-a-real-key\n", encoding="utf-8")
shared = config.load(seed.config_path)
check(shared.key_file("openalex") == T / "home" / "keys" / "openalex_key.txt" and shared.key_file("typesafe").parent == shared.kb_dir
      and builder.settings(shared)["keys"][0]["present"],
      "a wiki with no key of its own uses the one kept for every wiki on this machine")
(T / "home" / "keys" / "openalex_key.txt").unlink()
row = seed_db.execute("SELECT title, abstract, year, venue, status, pmid FROM candidates WHERE openalex = 'W11'").fetchone()


class Embedder:
    """Stands in for the embedding model: a text is close to the probes when it says "replay"."""

    def encode(self, texts, **options):
        import numpy as np

        return np.array([[1.0, 0.0] if "replay" in t.lower() else [0.2, 0.98] for t in texts], dtype="float32")


from litwik import search as search_module  # noqa: E402

search_module.embedder = lambda *a, **k: Embedder()
discover.cmd_prefilter(seed_db)
states = dict(seed_db.execute("SELECT status, count(*) FROM candidates GROUP BY 1").fetchall())
note = json.loads(seed_db.execute("SELECT value FROM meta WHERE key = 'discovery_prefilter'").fetchone()[0])
check(states == {"pending": 7} and note == {"cutoff": None, "n_known": 0}
      and seed_db.execute("SELECT count(*) FROM candidates WHERE score IS NOT NULL").fetchone()[0] == 7,
      "on a new wiki, with no paper known to be in scope, the prefilter scores every candidate and parks none")
check(tuple(row) == ("Work 11", "Sleep replay", 2020, "A Journal", "harvested", "2001"), "a candidate found by another source looks like any other")
ASKED.clear()
PAGES.clear()
discover.cmd_query(seed_db, "arxiv")
check(len(seed_db.execute("SELECT 1 FROM candidates").fetchall()) == 7 and all("arxiv" in u for u in PAGES) and not any(f.startswith("title_and_abstract") for f in ASKED),
      "one source can be run alone; running a search again adds nothing")
builder.save_scope(seed, {"queries": {"pubmed": {}, "europepmc": {}, "arxiv": {}}})
discover.scope.cache_clear()
ASKED.clear()
PAGES.clear()
discover.cmd_query(seed_db, None)
check(PAGES == [] and len(ASKED) == 1 and ASKED[0].startswith("title_and_abstract.search:"), "with no other source in the scope, the step is the OpenAlex search it always was")
seed_db.close()

print("\n== Trying a search, pasting a key in, and the setup checklist")
os.environ.pop("OPENALEX_API_KEY", None)
os.environ.pop("TYPESAFE_API_KEY", None)
SEEN: list[str] = []


def canned_preview(url: str) -> bytes:
    SEEN.append(url)
    parts = urllib.parse.urlsplit(url)
    q = dict(urllib.parse.parse_qsl(parts.query))
    if "openalex" in parts.netloc:
        return json.dumps({"meta": {"count": 1234}, "results": [
            {"id": "https://openalex.org/W1", "doi": "https://doi.org/10.1/OA1", "display_name": "Sleep <i>replay</i> in rats", "publication_year": 2019,
             "primary_location": {"source": {"display_name": "Neuron"}}},
            {"id": "https://openalex.org/W2", "doi": None, "display_name": None, "publication_year": None, "primary_location": None}]}).encode()
    if "esearch" in parts.path:
        if "bad[" in q["term"]:
            return json.dumps({"esearchresult": {"ERROR": "Invalid field tag"}}).encode()
        return json.dumps({"esearchresult": {"count": "42", "idlist": ["11", "12"], "querytranslation": '"sleep"[Title/Abstract]'}}).encode()
    if "esummary" in parts.path:
        return json.dumps({"result": {"uids": ["11", "12"], "11": {"title": "Sleep spindles.", "pubdate": "2020 Jan 3", "source": "J Neurosci"},
                                      "12": {"title": "Replay", "pubdate": "2018", "source": "Nature"}}}).encode()
    if "europepmc" in parts.path:
        return json.dumps({"hitCount": 7, "resultList": {"result": [
            {"title": "A preprint on sleep", "pubYear": "2024", "doi": "10.1101/X1", "bookOrReportDetails": {"publisher": "bioRxiv"}}]}}).encode()
    if "crossref" in parts.netloc:
        return json.dumps({"message": {"total-results": 90000, "items": [
            {"DOI": "10.1/CR9", "title": ["Sleep and memory"], "issued": {"date-parts": [[2015, 3]]}, "container-title": ["Sleep"]}]}}).encode()
    if "arxiv" in parts.netloc:
        return ('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
                "<opensearch:totalResults>3</opensearch:totalResults><entry><id>http://arxiv.org/abs/2101.00001v2</id><title>Sleep\n  models</title>"
                "<published>2021-01-01T00:00:00Z</published></entry></feed>").encode()
    raise AssertionError(f"a request left the stand-in: {url}")


builder.FETCH_TRIAL[0] = canned_preview
TRY = f"{W}/builder/try-search"
status, tried = call(TRY, {"source": "pubmed", "query": "  sleep[tiab]   AND replay "})
check(status == 200 and tried["total"] == 42 and tried["would_take"] == min(42, tried["limit"]) and tried["query"] == "sleep[tiab] AND replay"
      and [(i["title"], i["year"], i["venue"], i["id"]) for i in tried["items"]] == [("Sleep spindles.", "2020", "J Neurosci", "PMID 11"), ("Replay", "2018", "Nature", "PMID 12")]
      and tried["read_as"] == '"sleep"[Title/Abstract]' and len(SEEN) == 2 and all("api_key" not in u and "email" not in u for u in SEEN),
      "trying a PubMed search gives its hit count, its first titles and how PubMed read it; two requests, no key, nothing saved")
status, tried = call(TRY, {"source": "openalex", "query": '"sleep" AND replay'})
check(status == 200 and tried["total"] == 1234 and tried["would_take"] == 200 and "first 200" in tried["note"]
      and tried["items"][0] == {"title": "Sleep replay in rats", "year": "2019", "venue": "Neuron", "id": "10.1/oa1"} and tried["items"][1]["title"] == "(no title)"
      and "api_key" not in SEEN[-1] and "title_and_abstract.search" in SEEN[-1],
      "trying an OpenAlex search with no key on file says that a run would stop at the first 200 hits")
found = {s: call(TRY, {"source": s, "query": "sleep AND memory"})[1] for s in ("europepmc", "biorxiv", "crossref", "arxiv")}
check(found["europepmc"]["total"] == 7 and found["europepmc"]["items"][0]["venue"] == "bioRxiv" and "SRC%3APPR" in SEEN[-3]
      and found["crossref"]["total"] == 90000 and found["crossref"]["would_take"] == found["crossref"]["limit"] < 90000 and "loosely" in found["crossref"]["note"]
      and found["crossref"]["items"][0] == {"title": "Sleep and memory", "year": "2015", "venue": "Sleep", "id": "10.1/cr9"}
      and found["arxiv"]["total"] == 3 and found["arxiv"]["items"][0] == {"title": "Sleep models", "year": "2021", "venue": "arXiv", "id": "2101.00001v2"},
      "Europe PMC, the bioRxiv route, Crossref and arXiv each give a count and first hits; a limit below the count is said")
bad = call(TRY, {"source": "pubmed", "query": "bad[xx]"})
check(bad[0] == 400 and "PubMed could not read" in bad[1]["error"] and call(TRY, {"source": "scholar", "query": "x"})[0] == 400 and call(TRY, {"source": "pubmed", "query": "   "})[0] == 400,
      "a search the source cannot read, an unknown source or an empty search is refused with the reason")
builder.FETCH_TRIAL[0] = builder._fetch_trial
builder.HTTP[0] = lambda url, **kw: (400, b"<html><b>Bad</b> query   syntax</html>")
refused = call(TRY, {"source": "europepmc", "query": "((("})
builder.HTTP[0] = lambda url, **kw: (401, b'{"error": "no"}')
denied = call(TRY, {"source": "openalex", "query": "sleep"})
check(refused[0] == 400 and "could not read this search (HTTP 400). Bad query syntax" in refused[1]["error"] and denied[0] == 502
      and denied[1]["error"].endswith("refused the request (HTTP 401).") and "api_key" not in json.dumps([refused, denied]),
      "a source's refusal is passed on in plain words, without the address that was asked or the service's own reply to a refused key")
builder.FETCH_TRIAL[0] = canned_preview

KEY = "sk-test-0123456789abcdef"
KEYS_AT = f"{W}/builder/keys"
status, setup0 = call(f"{W}/builder/setup")
slots = {k["id"]: k for k in setup0["keys"]}
check(status == 200 and list(slots)[:2] == ["openalex", "typesafe"] and not slots["openalex"]["present"] and slots["openalex"]["can_be_shared"] and not slots["openalex"]["own_file"]
      and slots["openalex"]["shared"] == str(T / "home" / "keys" / "openalex_key.txt") and all(k["check"] for k in slots.values()),
      "setup lists every key litwik can use, where each is kept and what checking it does")
status, saved = call(f"{KEYS_AT}/openalex", {"key": f"  {KEY}\n", "where": "shared"}, "PUT")
shared = T / "home" / "keys" / "openalex_key.txt"
check(status == 200 and shared.read_text(encoding="utf-8") == KEY + "\n" and saved["in_use"] and saved["saved_to"] == str(shared) and KEY not in json.dumps(saved),
      "a pasted key is written to the shared key file on one line; the answer does not repeat it")
status, tried = call(TRY, {"source": "openalex", "query": "sleep"})
after = len(SEEN)
call(TRY, {"source": "pubmed", "query": "sleep"})
check(tried["would_take"] == 1234 and tried["note"] == "" and f"api_key={KEY}" in SEEN[after - 1] and all(KEY not in u for u in SEEN[after:]),
      "with the key on file an OpenAlex search is read in full; the key goes to OpenAlex and to no other source")
kb_dir = Path(call(f"{W}/builder")[1]["settings"]["kb_dir"])
status, saved = call(f"{KEYS_AT}/typesafe", {"key": KEY + "2", "where": "wiki"}, "PUT")
agent_slot = next((k for k in slots if k.startswith("agent:") and k != "agent:claude-api"), "")  # an endpoint's key; Claude's own has its checks in 10b
agent_before = call(f"{KEYS_AT}/{urllib.parse.quote(agent_slot, safe='')}/check", {}, "POST")[1] if agent_slot else {}
status_a, saved_a = call(f"{KEYS_AT}/{urllib.parse.quote(agent_slot, safe='')}", {"key": KEY + "3"}, "PUT") if agent_slot else (200, {"saved_to": ""})
check(status == 200 and (kb_dir / "typesafe_key.txt").read_text(encoding="utf-8") == KEY + "2\n" and saved["in_use"] and not (T / "home" / "keys" / "typesafe_key.txt").exists()
      and bool(agent_slot) and agent_before == {"id": agent_slot, "ok": False, "detail": "No key is kept yet."} and status_a == 200
      and Path(saved_a["saved_to"]).read_text(encoding="utf-8") == KEY + "3\n" and Path(saved_a["saved_to"]).parent == T / "home" / "keys",
      "a key for this wiki only goes in its knowledge-base folder; a chat agent's key goes in the one file that agent reads")
check(call(f"{KEYS_AT}/openalex", {"key": "two words"}, "PUT")[0] == 400 and call(f"{KEYS_AT}/openalex", {"key": ""}, "PUT")[0] == 400
      and call(f"{KEYS_AT}/openalex", {"key": "x" * 500}, "PUT")[0] == 400 and call(f"{KEYS_AT}/nothing", {"key": KEY}, "PUT")[0] == 404
      and call(f"{KEYS_AT}/openalex", {"key": KEY, "where": "elsewhere"}, "PUT")[0] == 400 and shared.read_text(encoding="utf-8") == KEY + "\n",
      "an empty key, one with spaces, one far too long, an unknown service or an unknown place is refused, and the file is left as it was")
ASKED: list[tuple] = []


def fake_http(url, *, headers=None, data=None, timeout=20.0):
    ASKED.append((url, headers or {}, data))
    if "openalex" in url:
        return (200 if f"api_key={KEY}" in url else 401), b"{}"
    if "typesafe" in url:
        return (422 if (headers or {}).get("Authorization") == f"Bearer {KEY}2" else 401), b"{}"
    return 200, b'{"data": []}'


builder.HTTP[0] = fake_http
ok_oa = call(f"{KEYS_AT}/openalex/check", {}, "POST")[1]
ok_ts = call(f"{KEYS_AT}/typesafe/check", {}, "POST")[1]
call(f"{KEYS_AT}/typesafe", {"key": "wrong-key", "where": "wiki"}, "PUT")
no_ts = call(f"{KEYS_AT}/typesafe/check", {}, "POST")[1]
ok_agent = call(f"{KEYS_AT}/{urllib.parse.quote(agent_slot, safe='')}/check", {}, "POST")[1]
check(ok_oa["ok"] is True and "cursor=*" in ASKED[0][0] and ok_ts["ok"] is True and ASKED[1][2] == b"{}" and "turned down the empty test request" in ok_ts["detail"]
      and no_ts["ok"] is False and "refused" in no_ts["detail"] and ok_agent["ok"] is True and ASKED[-1][1].get("Authorization") == f"Bearer {KEY}3"
      and KEY not in json.dumps([ok_oa, ok_ts, no_ts, ok_agent]),
      "Check asks each service whether it takes the key on file: accepted, refused, and an empty request to the decision model that bills nothing")
builder.HTTP[0] = builder.http
status, setup = call(f"{W}/builder/setup")
by_id = {i["id"]: i for i in setup["items"]}
check(status == 200 and {"gpu", "model-embed", "model-rerank", "kb", "key-openalex", "key-typesafe", "pandoc", "word", "pdfimages", "pdftotext", "web", "mcp"} <= set(by_id)
      and all(i["state"] in ("ok", "missing", "optional", "unknown") and i["label"] and i["used_for"] and i["group"] and (i["state"] != "ok" or i["fix"] == "") for i in setup["items"])
      and by_id["key-openalex"]["state"] == "ok" and str(shared) in by_id["key-openalex"]["detail"] and sum(setup["counts"].values()) == len(setup["items"])
      and any(i["id"].startswith("agent-") for i in setup["items"]),
      "the setup checklist says, piece by piece, what is there, what it is used for and what to do about what is not")
everything = json.dumps([setup, call(f"{W}/builder")[1], call(f"{W}/pipeline")[1], call("/api/builder/wikis")[1]])
check(KEY not in everything and "wrong-key" not in everything and {k["id"]: k["present"] for k in setup["keys"]}["openalex"] is True
      and all(k["present"] for k in call(f"{W}/builder")[1]["settings"]["keys"]), "no screen's data carries a key; each only says that one is on file")
builder.FETCH_TRIAL[0] = builder._fetch_trial

print("\n== 10b. Connections: what this computer can reach, for every wiki")
from litwik import agents as agents_mod  # noqa: E402
from litwik import connections  # noqa: E402
from litwik import spend as spend_mod  # noqa: E402

agents_mod.claude_cli = lambda: "C:/stand-in/claude.exe"
agents_mod.bundled_cli = lambda: "C:/stand-in/sdk/claude.exe"
saved_env = os.environ.pop("ANTHROPIC_API_KEY", None)  # a key of the computer's own is not part of this test
agents_mod.claude_status = lambda: {"loggedIn": False, "authMethod": "none"}
C = "/api/connections"
status, conns = call(f"{C}?wiki=sleep")
by = {c["id"]: c for c in conns["connections"]}
check(status == 200 and list(by)[:6] == ["claude", "claude-api", "openrouter", "typesafe", "ollama", "llama-server"] and conns["file"] == str(T / "home" / "agents.toml")
      and by["claude"]["state"] == "missing" and by["claude"]["installed"] and "auth login" in by["claude"]["sign_in_command"] and by["claude"]["key"] is None
      and "can_sign_in" not in by["claude"] and "no sign-in for Claude" in by["claude"]["fix"] and by["claude"]["label"] == "Claude (your own sign-in)"
      and by["claude"]["used_for"] == ["chat", "reading"] and by["openrouter"]["state"] == "ok" and by["openrouter"]["key"]["id"] == "agent:openrouter"
      and by["openrouter"]["group"] == "hosted" and by["typesafe"]["state"] == "ok" and by["typesafe"]["used_for"] == ["decision"] and by["typesafe"]["key"]["own_file"]
      and by["ollama"]["group"] == "local" and by["ollama"]["local"] and (by["ollama"]["state"] == "ok" or by["ollama"]["steps"])
      and by["fake"]["group"] == "custom" and not by["fake"]["builtin"] and by["fake"]["state"] == "off" and "Nothing is answering" in by["fake"]["detail"]
      and all(c["label"] and c["detail"] and c["sends_to"] and (c["state"] != "ok" or c["fix"] == "") for c in conns["connections"]) and KEY not in json.dumps(conns),
      "the list has Claude (two ways), the hosted services, the servers on this computer and the endpoints added here, each with its state and no key")
before = call(f"{C}/claude/check?wiki=sleep", {}, "POST")[1]
agents_mod.claude_status = lambda: {"loggedIn": True, "authMethod": "claude.ai"}
after = call(f"{C}/claude/check?wiki=sleep", {}, "POST")[1]


def answers_with(path: str) -> int:
    """The status a POST gets, whatever its body is (a route that is not there answers in plain text)."""
    req = urllib.request.Request(BASE + path, data=b"{}", method="POST", headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code


check(answers_with(f"{C}/claude/sign-in") in (404, 405) and not hasattr(connections, "sign_in") and not hasattr(connections, "TERMINAL")
      and before["ok"] is False and after == {"id": "claude", "ok": True, "detail": "The Claude Code on this computer is signed in (claude.ai)."}
      and call(f"{C}?wiki=sleep")[1]["connections"][0]["state"] == "ok",
      "litwik starts no sign-in for Claude (no route, no terminal opened): it shows the command, and Check again asks the Claude Code on this computer")

# an installed Claude Code older than the one litwik is built for: said on its card, with how to update it
from litwik import programs as programs_mod  # noqa: E402

version_was, built_was = programs_mod.version_of, programs_mod.sdk_claude_version
programs_mod.version_of, programs_mod.sdk_claude_version = (lambda program: "2.1.207"), (lambda: "2.1.330")
old_card = call(f"{C}?wiki=sleep")[1]["connections"][0]
programs_mod.version_of = lambda program: "2.1.330"
new_card = call(f"{C}?wiki=sleep")[1]["connections"][0]
programs_mod.version_of, programs_mod.sdk_claude_version = version_was, built_was
check(old_card["state"] == "ok" and old_card["fix"] == "" and "version 2.1.207, older than the 2.1.330" in old_card["detail"] and "claude update" in old_card["detail"]
      and "older" not in new_card["detail"] and programs_mod.older("2.1.207", "2.1.280") and not programs_mod.older("2.1.330", "2.1.280")
      and not programs_mod.older("", "2.1.280") and not programs_mod.older("2.10.0", "2.9.9") and programs_mod.version_of("C:/no/such/program") == "",
      "a signed-in Claude Code older than the one litwik is built for says so on its card, with the command that updates it; versions compare by their numbers")

# Claude on an API key of the user's: its own connection, a key file of its own, and Anthropic asked whether it takes the key
ANTHROPIC_KEY = "sk-ant-test-0123456789"
api = by["claude-api"]
check(api["kind"] == "claude-code" and api["group"] == "claude" and api["state"] == "off" and api["detail"] == "No key yet." and "platform.claude.com" in api["fix"]
      and api["key"]["id"] == "agent:claude-api" and api["key"]["file"] == str(T / "home" / "keys" / "anthropic_key.txt") and api["key"]["env"] == "ANTHROPIC_API_KEY"
      and api["used_for"] == ["chat", "reading"] and api["sends_to"] == "Anthropic, with your own API key" and by["claude"]["sends_to"] == "Anthropic, on your own sign-in",
      "Claude with an API key is a connection of its own: no key yet, where the key goes, and that it is billed to the user's own account")
check(agents_mod.claude_env(agents_mod.agents()["claude-api"]) == {} and "API key" in agents_mod.claude_ready(agents_mod.agents()["claude-api"])
      and agents_mod.claude_env(agents_mod.agents()["claude"]) == {}, "without a key it is not ready and gives its program nothing")
status, kept = call(f"{C}/claude-api/key?wiki=sleep", {"key": ANTHROPIC_KEY}, "PUT")
ASKED: list = []


def anthropic(url, **kw):
    ASKED.append((url, kw.get("headers") or {}))
    return (200 if (kw.get("headers") or {}).get("x-api-key") == ANTHROPIC_KEY else 401), b"{}"


builder.HTTP[0] = anthropic
status2, good = call(f"{C}/claude-api/check?wiki=sleep", {}, "POST")
builder.HTTP[0] = lambda url, **kw: (401, b"{}")
refused = call(f"{C}/claude-api/check?wiki=sleep", {}, "POST")[1]
builder.HTTP[0] = builder.http
api = {c["id"]: c for c in call(f"{C}?wiki=sleep")[1]["connections"]}["claude-api"]
spec_api = agents_mod.agents()["claude-api"]
check(status == 200 and kept["in_use"] and ANTHROPIC_KEY not in json.dumps([kept, good, api])
      and (T / "home" / "keys" / "anthropic_key.txt").read_text(encoding="utf-8").strip() == ANTHROPIC_KEY
      and status2 == 200 and good["ok"] is True and "Anthropic accepts" in good["detail"] and refused["ok"] is False
      and ASKED and ASKED[0][0].startswith("https://api.anthropic.com/v1/models") and ASKED[0][1].get("anthropic-version") and "Authorization" not in ASKED[0][1]
      and api["state"] == "ok" and api["fix"] == "",
      "a pasted key is written to its file and never sent back; the check asks Anthropic for its list of models with the key in Anthropic's own header")
check(agents_mod.claude_env(spec_api) == {"ANTHROPIC_API_KEY": ANTHROPIC_KEY, "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1"} and agents_mod.claude_ready(spec_api) == ""
      and agents_mod.claude_program(spec_api) == "C:/stand-in/sdk/claude.exe" and agents_mod.claude_program(agents_mod.agents()["claude"]) == "C:/stand-in/claude.exe",
      "with a key it is ready: the key goes to the SDK's own program in its environment, and the sign-in route keeps the installed program and gets no key")
api_cat = call(f"{C}/claude-api/models?use=reading&wiki=sleep")[1]
check([m["id"] for m in api_cat["models"]] == ["", "opus", "sonnet", "haiku"] and not any(m["free"] for m in api_cat["models"])
      and all(m["price_note"] == "Anthropic's list price" for m in api_cat["models"]) and "billed to your Anthropic account" in api_cat["assumes"]
      and not spend_mod.agent_rate("claude-api", spec_api, "sonnet").free and spend_mod.agent_rate("claude", agents_mod.agents()["claude"], "sonnet").free
      and call(f"{C}/claude-api?wiki=sleep", {"base_url": "http://127.0.0.1:9/v1"}, "PUT")[0] == 400,
      "its models are billed by use, never shown as free as the plan's are, and it cannot be turned into an endpoint")
if saved_env is not None:
    os.environ["ANTHROPIC_API_KEY"] = saved_env

status, added = call(f"{C}/lab-box?wiki=sleep", {"label": "Lab GPU box", "base_url": "http://127.0.0.1:9/v1/", "model": "qwen-test", "needs_key": True}, "PUT")
toml_text = (T / "home" / "agents.toml").read_text(encoding="utf-8")
lab = {c["id"]: c for c in added["connections"]}.get("lab-box", {})
status_k, saved_k = call(f"{C}/lab-box/key?wiki=sleep", {"key": KEY + "4"}, "PUT")
lab_key = T / "home" / "keys" / "lab-box_key.txt"
check(status == 200 and "[agents.lab-box]" in toml_text and 'base_url = "http://127.0.0.1:9/v1"' in toml_text and 'key_file = "keys/lab-box_key.txt"' in toml_text
      and "[agents.fake]" in toml_text and lab.get("label") == "Lab GPU box" and lab["state"] == "off" and lab["detail"] == "No key yet." and lab["key"]["id"] == "agent:lab-box"
      and lab["model"] == "qwen-test" and lab["group"] == "custom" and status_k == 200 and lab_key.read_text(encoding="utf-8") == KEY + "4\n"
      and saved_k["id"] == "lab-box" and KEY not in json.dumps(saved_k)
      and {c["id"]: c for c in call(f"{C}?wiki=sleep")[1]["connections"]}["lab-box"]["state"] == "ok",
      "an endpoint is added from the app, written to agents.toml beside the ones already there, and its key is pasted in like any other")
check(call(f"{C}/Bad_Name?wiki=sleep", {"base_url": "http://127.0.0.1:9/v1"}, "PUT")[0] == 400 and call(f"{C}/claude?wiki=sleep", {"base_url": "http://127.0.0.1:9/v1"}, "PUT")[0] == 400
      and call(f"{C}/new-one?wiki=sleep", {"label": "no address"}, "PUT")[0] == 400 and call(f"{C}/new-one?wiki=sleep", {"base_url": "ftp://x"}, "PUT")[0] == 400
      and call(f"{C}/openrouter?wiki=sleep", {"base_url": "http://elsewhere.example/v1"}, "PUT")[0] == 400 and call(f"{C}/ollama/key?wiki=sleep", {"key": KEY}, "PUT")[0] == 404
      and call(f"{C}/ollama?wiki=sleep", {"base_url": "http://127.0.0.1:11999/v1", "model": "m1"}, "PUT")[0] == 200
      and 'base_url = "http://127.0.0.1:11999/v1"' in (T / "home" / "agents.toml").read_text(encoding="utf-8"),
      "a bad name, a reserved one, a missing or odd address and a new address for a hosted service are refused; a local server's address can be changed")
status, gone = call(f"{C}/lab-box?wiki=sleep", method="DELETE")
status2, reset = call(f"{C}/ollama?wiki=sleep", method="DELETE")
toml_text = (T / "home" / "agents.toml").read_text(encoding="utf-8")
check(status == 200 and status2 == 200 and "lab-box" not in toml_text and "[agents.ollama]" not in toml_text and "[agents.fake]" in toml_text and tomllib.loads(toml_text)
      and "lab-box" not in {c["id"] for c in gone["connections"]} and {c["id"]: c for c in reset["connections"]}["ollama"]["base_url"] == "http://127.0.0.1:11434/v1"
      and lab_key.is_file() and call(f"{C}/lab-box?wiki=sleep", method="DELETE")[0] == 404,
      "removing an endpoint takes it out of agents.toml and leaves the rest and its key file; a built-in one goes back to its own address")

LISTS: list[tuple] = []


def fake_models(url, *, headers=None, data=None, timeout=20.0):
    LISTS.append((url, headers or {}))
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    if q.get("output_modalities") == "decisions":
        rows = [{"id": "liquid/d1.2-ultra", "name": "LiquidAI: d1.2-ultra", "context_length": 65536, "pricing": {"prompt": "0.000000042", "completion": "0"},
                 "benchmarks": {"artificial_analysis": {"decision_index": 74.8}}},
                {"id": "perplexity/decider:free", "name": "Decider (free)", "pricing": {"prompt": "0", "completion": "0"},
                 "benchmarks": {"artificial_analysis": {"decision_index": 70.4}}}]
    else:
        rows = [{"id": "anthropic/claude-opus-5.5", "name": "Anthropic: Claude Opus 5.5", "context_length": 1000000, "pricing": {"prompt": "0.000004", "completion": "0.00002"}},
                {"id": "x/unpriced", "name": "Unpriced", "pricing": {}}]
    return 200, json.dumps({"data": rows}).encode()


builder.HTTP[0] = fake_models
status, cat = call(f"{C}/openrouter/models?use=decision&wiki=sleep")
offers = {m["id"]: m for m in cat.get("models", [])}
check(status == 200 and list(offers) == ["liquid/d1.2-ultra", "perplexity/decider:free", "anthropic/claude-opus-5.5", "x/unpriced"]
      and offers["liquid/d1.2-ultra"] | {"name": ""} == {"id": "liquid/d1.2-ultra", "name": "", "group": "Decision models", "route": "decisions", "in_per_m": 0.042,
                                                         "out_per_m": 0.0, "context": 65536, "index": 74.8, "estimate_usd": 0.0378, "free": False, "price_note": ""}
      and offers["perplexity/decider:free"]["free"] and offers["perplexity/decider:free"]["estimate_usd"] == 0
      and offers["anthropic/claude-opus-5.5"]["route"] == "chat" and offers["anthropic/claude-opus-5.5"]["estimate_usd"] == 4.8 and offers["anthropic/claude-opus-5.5"]["index"] is None
      and offers["x/unpriced"]["estimate_usd"] is None and offers["x/unpriced"]["price_note"] == "price not listed"
      and cat["unit"] == "1,000 candidates" and "900 tokens" in cat["assumes"] and "alpha" in cat["note"],
      "for the decision seat OpenRouter offers its decision models by their index, then language models, each with its price and what 1,000 candidates would cost")
check(len(LISTS) == 2 and "output_modalities=decisions" in LISTS[0][0] and "sort=decision-high-to-low" in LISTS[0][0] and "supported_parameters=response_format" in LISTS[1][0]
      and all("Authorization" not in h for _, h in LISTS) and KEY not in json.dumps(LISTS),
      "the lists are OpenRouter's public ones, asked for without the key")
status, chat_cat = call(f"{C}/openrouter/models?use=chat&wiki=sleep&q=opus")
status2, read_cat = call(f"{C}/openrouter/models?use=reading&wiki=sleep&q=opus")
asked_lists = len(LISTS)
call(f"{C}/openrouter/models?use=chat&wiki=sleep&q=opus")
check(status == 200 and "supported_parameters=tools" in LISTS[2][0] and "sort=top-weekly" in LISTS[2][0] and "q=opus" in LISTS[2][0]
      and chat_cat["models"][0]["estimate_usd"] == 0.15 and chat_cat["unit"] == "a question with a few searches" and read_cat["models"][0]["estimate_usd"] == 2.8
      and read_cat["unit"] == "a paper read in full" and asked_lists == 3 and len(LISTS) == 3,
      "for the chat and the reading agent it offers the most used models that can use tools; a list is kept for a while, not fetched for every picker")
builder.HTTP[0] = lambda url, **kw: (503, b"")
status, down = call(f"{C}/openrouter/models?use=chat&wiki=sleep&q=another")
builder.HTTP[0] = builder.http
claude_cat = call(f"{C}/claude/models?use=chat&wiki=sleep")[1]
jev = call(f"{C}/typesafe/models?use=decision&wiki=sleep")[1]
check(status == 200 and down["models"] == [] and "HTTP 503" in down["note"] and [m["id"] for m in claude_cat["models"]] == ["", "opus", "sonnet", "haiku"]
      and all(m["free"] and m["price_note"] == "your Claude plan" and m["estimate_usd"] is None for m in claude_cat["models"])
      and call(f"{C}/claude/models?use=decision&wiki=sleep")[1]["models"] == [] and [m["id"] for m in jev["models"]] == ["jev-1.14.0"]
      and jev["models"][0]["in_per_m"] == 0.042 and jev["models"][0]["estimate_usd"] == 0.0378 and call(f"{C}/typesafe/models?use=chat&wiki=sleep")[1]["models"] == []
      and call(f"{C}/nothing/models?use=chat&wiki=sleep")[0] == 404 and call(f"{C}/claude/models?use=cook&wiki=sleep")[0] == 400,
      "a list that cannot be fetched says so; on your own sign-in Claude's models run on your plan; TypeSafe's own service lists its pinned model; odd requests are refused")
check(all(w.get("chat") == {"agent": "claude"} for w in call("/api/wikis")[1]), "each wiki tells the app which agent its chat opens with")

print("\n== 10c. The decision seat through an agent's decisions route (a stand-in for OpenRouter's)")
DECIDED: list[dict] = []


class Decider(BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D102 - quiet
        pass

    def do_POST(self):  # noqa: N802 - the name http.server calls
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        DECIDED.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        answers = {name: {"type": "noul", "noul": 0.8} for name in body["questions"]}
        data = json.dumps({"answers": answers, "id": "gen-dec-1", "model": "typesafe/jev-1.14-20261001", "provider": "TypeSafe",
                           "usage": {"cost": 0.0000126, "input_tokens": 300, "output_tokens": 0}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


decider = ThreadingHTTPServer(("127.0.0.1", 0), Decider)
threading.Thread(target=decider.serve_forever, daemon=True).start()
port = decider.server_address[1]
with (T / "home" / "agents.toml").open("a", encoding="utf-8") as f:
    f.write(f'\n[agents.decider]\nkind = "openai-compatible"\nlabel = "Stand-in decisions"\nbase_url = "http://127.0.0.1:{port}/v1"\n'
            f'decisions_url = "http://127.0.0.1:{port}/api/alpha/decisions"\nneeds_key = true\nkey_file = "keys/decider_key.txt"\n')
call(f"{C}/decider/key?wiki=sleep", {"key": KEY + "5"}, "PUT")
status, seated = call(f"{W}/builder/settings", {"seats": {"decision": {"provider": "decisions", "agent": "decider", "model": "typesafe/jev-1.14"}}}, "PUT")
status2, asked_d = run("screen", {"limit": 2})
rows = sqlite3.connect(db).execute("SELECT answer FROM facet_qa WHERE model = 'typesafe/jev-1.14'").fetchall()
sent = DECIDED[-1] if DECIDED else {"body": {}}
check(status == 200 and seated["seats"]["decision"] == {"provider": "decisions", "model": "typesafe/jev-1.14", "agent": "decider"} and asked_d.get("ok") is True
      and len(DECIDED) == 2 and sent["path"] == "/api/alpha/decisions" and sent["auth"] == f"Bearer {KEY}5" and set(sent["body"]) == {"model", "state", "questions"}
      and sent["body"]["model"] == "typesafe/jev-1.14" and set(sent["body"]["state"]) == {"title", "abstract", "journal", "publication_type"}
      and len(rows) == 2 and all(json.loads(a) == {"type": "noul", "noul": 0.8} for (a,) in rows) and "answered with model typesafe/jev-1.14-20261001" in asked_d["log"],
      "a decision model behind an agent's decisions route is asked the same typed questions, with that agent's key, and its answers are stored under the seat's model"
      + ("" if asked_d.get("ok") else f": {asked_d.get('log', asked_d)[-300:]}"))
check(call(f"{W}/builder/settings", {"seats": {"decision": {"provider": "oracle"}}}, "PUT")[0] == 400, "a provider that is none of the three is refused")
needs = [k["id"] for k in call(f"{W}/pipeline")[1]["keys"]]
call(f"{W}/builder/settings", {"seats": {"decision": {"provider": "typesafe", "agent": "", "model": "jev-1.14.0"}}}, "PUT")
check(needs == ["openalex", "agent:decider"] and [k["id"] for k in call(f"{W}/pipeline")[1]["keys"]] == ["openalex", "typesafe"]
      and KEY not in json.dumps(call(f"{W}/pipeline")[1]),
      "the pipeline names the keys this wiki needs: the index's, and the one of the service its decision seat is given to")
decider.shutdown()

status, indexed_job = run("wikiindex", {"embed": "no"})
pipe_now = call(f"{W}/pipeline")[1]
ingest_steps = {s["id"]: s for line in pipe_now["lines"] if line["id"] == "wiki" for g in line["groups"] for s in g["steps"]}
layer = {i["id"]: i for i in call(f"{W}/builder/setup")[1]["items"]}["wiki-layer"]
check(indexed_job["ok"] is True and "pages indexed" in indexed_job["log"] and "full-text only" in indexed_job["log"]
      and indexed_job["command"] == "python -m litwik.wikiindex --embed no" and ingest_steps["wikiindex"]["command"].startswith("python -m litwik.wikiindex")
      and "module" not in ingest_steps["wikiindex"] and layer["state"] == "ok" and " of " in layer["detail"]
      and call(f"/api/wikis/sleep/search?q=sleep%20memory&layer=wiki&rerank=0")[0] == 200,
      "the wiki's pages are indexed for search by a step of the pipeline, and the setup checklist then says so")

print("\n== 11. Nothing outside the temp folder was touched")
check((REAL_REGISTRY.read_bytes() if REAL_REGISTRY.is_file() else None) == REAL_BEFORE, "this machine's own list of wikis is as it was")
check(sorted(config.registry()) == ["seed", "sleep"] and all(T in p.parents for p in config.registry().values()), "the wikis made here are listed only in the temp folder")
check(jobs.Jobs().listing("sleep") == [] and call(f"{W}/pipeline")[1]["running"] is None, "no step is left running")

# the screening decisions, last, because they take candidates out of the pool the checks above count
status, none = run("import")
check(none["ok"] and "no decision files" in none["log"], "importing decisions with none written says where they go")
some = [r[0] for r in sqlite3.connect(db).execute("SELECT openalex FROM candidates ORDER BY openalex LIMIT 2")]
(T / "kb" / "sleep" / "decisions").mkdir(exist_ok=True)
(T / "kb" / "sleep" / "decisions" / "batch-001.jsonl").write_text(
    json.dumps({"openalex": some[0], "decision": "include", "reason": "measures sleep replay"}) + "\n"
    + json.dumps({"openalex": some[1], "decision": "exclude", "reason": "no sleep data"}) + "\n", encoding="utf-8")
status, imported = run("import")
decided = dict(sqlite3.connect(db).execute("SELECT openalex, decision FROM candidates WHERE decision IS NOT NULL").fetchall())
check(imported["ok"] and "import: 2 decisions" in imported["log"] and decided == {some[0]: "include", some[1]: "exclude"},
      "decision files in the knowledge-base folder are imported by one step, with no file to name")

print("\n== The screening workflow scripts")
node = shutil.which("node") or next((str(c) for c in [Path.home() / "AppData/Local/Programs/nodejs/node.exe"] if c.is_file()), "")
scripts = sorted((SRC / "litwik" / "workflows").glob("*.js"))
if node:
    # each script is the body of an async function with these names in scope: it must parse, and a screening prompt must
    # name the wiki's topic when one is given and the AC wiki's when none is
    probe = """
const fs = require('fs');
const out = {};
(async () => {
  for (const file of process.argv.slice(1)) {
    const src = fs.readFileSync(file, 'utf8').replace(/^export const meta/m, 'const meta');
    const prompts = [];
    const args = {scopeFile: 'S', outDir: 'O', decisionsDir: 'D', dir: 'D', themes: ['a'], change: 'c', tag: 't', adjTag: 'u', defsFile: 'F',
                  topic: process.env.LW_TOPIC || undefined, batches: [{name: 'b', file: 'F', n: 2}], screeners: [{key: 'a', tag: 't'}],
                  pairBatches: [{name: 'p', file: 'F', n: 1}], conflictBatches: [{name: 'c', file: 'F', n: 1}], papers: [], files: []};
    const agent = async (p) => { prompts.push(String(p)); return {batch: 'b', borderline: 1, n: 2, include: 1, exclude: 1, flagged: [], excluded: 1, file_written: 'x'}; };
    const parallel = async (fns) => Promise.all(fns.map((f) => f()));
    const pipeline = async (items, ...stages) => { const r = []; for (const it of items) { let v = it; for (const st of stages) v = await st(v, it); r.push(v); } return r; };
    let parses = true;
    try {
      // the names litwik's host (workflows/host.mjs) gives a script: a script refuses to run where host is not litwik's
      const run = new Function('args', 'agent', 'parallel', 'pipeline', 'phase', 'log', 'host', 'wiki', 'litwik', 'budget',
                               'return (async () => {' + src + '})()');
      try { await run(args, agent, parallel, pipeline, () => {}, () => {}, {name: 'litwik'}, {name: 'w', root: 'R', kb: 'K'},
                      async () => ({exit_code: 0, output: ''}), {total: null, spent: () => 0, remaining: () => Infinity}); }
      catch (e) { /* a stand-in result the script cannot use: it still parsed */ }
    } catch (e) { parses = false; }
    out[file] = {parses, prompts};
  }
  console.log(JSON.stringify(out));
})();
"""

    def run_scripts(topic: str) -> dict:
        got = subprocess.run([node, "-e", probe, *map(str, scripts)], capture_output=True, text=True, encoding="utf-8", env=os.environ | {"LW_TOPIC": topic})
        return json.loads(got.stdout) if got.stdout.strip().startswith("{") else {}

    plain, topical = run_scripts(""), run_scripts("how sleep consolidates memories")
    broken = [Path(f).name for f, r in plain.items() if not r["parses"]]
    check(len(plain) == len(scripts) > 5 and not broken, f"every workflow script parses ({len(scripts)} scripts{'; broken: ' + ', '.join(broken) if broken else ''})")
    screening = [str(f) for f in scripts if f.name in ("screen.js", "dual-screen.js", "adjudicate.js", "screen-adjudicate.js")]
    check(len(screening) == 4 and len(topical) == len(scripts)
          and all(topical[f]["prompts"] and all("knowledge base on how sleep consolidates memories." in t and "non-auditory" not in t for t in topical[f]["prompts"]) for f in screening)
          and all(plain[f]["prompts"] and all("shape auditory cortex" in t and "non-auditory" in t for t in plain[f]["prompts"]) for f in screening),
          "the screening prompts name the wiki's topic when given one, and are the AC wiki's when given none")
else:
    print("  skipped: Node.js is not installed here")

print("\n== Layers: what a wiki builds")
status, s0 = call(f"{W}/builder")
status, p0 = call(f"{W}/pipeline")
layer_of = {line["id"]: line["layer"] for line in p0["lines"]}
check(s0["settings"]["layers"] == {"wiki": True, "chosen": True} and p0["builds_wiki"] is True and p0["wiki_chosen"] is True
      and [(layer["id"], layer["on"]) for layer in p0["layers"]] == [("scope", True), ("search", True), ("wiki", True)],
      "a new wiki builds the search and the wiki, and its wiki.toml says so")
check(layer_of == {"find": "scope", "screen": "scope", "search": "search", "wiki": "wiki", "check": ""},
      "every line belongs to one layer: finding and screening to the scope, making searchable to the search, reading to the wiki")
steps0 = by_line(p0)
check(steps0["search"] == ["ahead-plan", "ahead-fetch", "ahead-pdf", "ahead-index", "ahead-tidy", "ahead-reindex", "build", "cutoff", "status"] and steps0["wiki"] == ["pages", "wikiindex"] and steps0["check"] == ["report", "eval", "lint"]
      and all(layer["about"] and layer["shows"] and layer["cost"] and layer["numbers"] for layer in p0["layers"]),
      "fetching and indexing ahead of the wiki, rebuilding the index, setting the cutoff and writing the status are search steps, reading papers in and indexing the pages wiki steps; each layer says what it holds, shows and costs")
status, off = call(f"{W}/builder/settings", {"wiki_layer": False}, "PUT")
status, p1 = call(f"{W}/pipeline")
status, listed1 = call("/api/wikis")
steps1 = by_line(p1)
check(status == 200 and off["layers"] == {"wiki": False, "chosen": True} and "[layers]" in (T / "wikis" / "sleep" / "wiki.toml").read_text(encoding="utf-8")
      and p1["builds_wiki"] is False and [layer["on"] for layer in p1["layers"]] == [True, True, False],
      "a wiki can be made search only: the setting is written to wiki.toml and the wiki layer is off")
check("wiki" not in steps1 and steps1["check"] == ["report", "eval"] and steps1["search"] == ["ahead-plan", "ahead-fetch", "ahead-pdf", "ahead-index", "ahead-tidy", "ahead-reindex", "build", "cutoff", "status"]
      and next(w for w in listed1 if w["name"] == "sleep")["has_wiki"] is False,
      "a search-only wiki leaves out the line that reads papers into the wiki and the check of the pages, and the app is told it has no wiki")
check(call(f"{W}/builder/settings", {"wiki_layer": "yes"}, "PUT")[0] == 400, "the wiki layer is on or off, nothing else")
call(f"{W}/builder/settings", {"wiki_layer": True}, "PUT")
check(call(f"{W}/pipeline")[1]["builds_wiki"] is True and next(w for w in call("/api/wikis")[1] if w["name"] == "sleep")["has_wiki"] is True,
      "and turned back on")
quick = builder.create("quick", "Quick search", str(T / "wikis" / "quick"), TOPIC, wiki_layer=False)
old = T / "wikis" / "old"
for sub in ("wiki/sources", "raw/papers"):
    (old / sub).mkdir(parents=True)
(old / "wiki.toml").write_text('name = "old"\n', encoding="utf-8")
before_pages = config.load(old / "wiki.toml").builds_wiki()
(old / "wiki" / "sources" / "a-2020-b.md").write_text("---\ntype: source\n---\n", encoding="utf-8")
check(quick.builds_wiki() is False and "wiki = false" in (T / "wikis" / "quick" / "wiki.toml").read_text(encoding="utf-8")
      and builder.settings(quick)["layers"] == {"wiki": False, "chosen": True},
      "a wiki can be created search only")
check(before_pages is False and config.load(old / "wiki.toml").builds_wiki() is True and builder.settings(config.load(old / "wiki.toml"))["layers"]["chosen"] is False,
      "a wiki.toml that does not say is read from the folder: a wiki that has pages builds them, one without is search only")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
server.should_exit = True
time.sleep(0.6)
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

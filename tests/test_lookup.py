"""Tests for finding a work by an identifier typed or pasted into a search (lookup.py).

Run:  litwik's Python:  python tests/test_lookup.py

Everything happens in a temp folder: a small wiki with its own candidates table, and litwik's own folder
(LITWIK_HOME). No wiki of this machine is read or written. The route is checked through the app's own service
(service.create_app) with its start-up work off, so no model is loaded. Exit code 0 when every check passes.
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_lookup_test_"))
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
os.environ.setdefault("HF_HUB_OFFLINE", "1")

root = T / "wikis" / "found"
root.mkdir(parents=True)
(root / "wiki.toml").write_text(f'name = "found"\ntitle = "Lookup test"\n\n[kb]\ndir = "{(T / "kb").as_posix()}"\ndb = "found.sqlite"\n', encoding="utf-8")
os.environ["LITWIK_WIKI"] = str(root / "wiki.toml")  # common.py reads the active wiki when it is imported: this one
from litwik import config, lookup  # noqa: E402
from litwik.common import CANDIDATES_DDL  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


print("== 1. Identifiers in a query, read strictly")
CASES = [
    ("36967108", [("pmid", "36967108")]),
    ("PubMed 36967108", [("pmid", "36967108")]),
    ("PMID: 36967108", [("pmid", "36967108")]),
    ("pmid 1234", [("pmid", "1234")]),
    ("2019", []),
    ("1234", []),
    ("pubmed 2019 review of locomotion", []),
    ("locomotion in 2019 papers", []),
    ("12345678 neurons in auditory cortex", []),
    ("auditory cortex arousal", []),
    ("https://pubmed.ncbi.nlm.nih.gov/36967108/", [("pmid", "36967108")]),
    ("https://www.ncbi.nlm.nih.gov/pubmed/36967108", [("pmid", "36967108")]),
    ("https://europepmc.org/article/MED/36967108", [("pmid", "36967108")]),
    ("https://pmc.ncbi.nlm.nih.gov/articles/PMC10267650/", [("pmcid", "PMC10267650")]),
    ("https://www.ncbi.nlm.nih.gov/pmc/articles/pmc10267650", [("pmcid", "PMC10267650")]),
    ("PMC10267650", [("pmcid", "PMC10267650")]),
    ("https://openalex.org/W4360976106", [("openalex", "W4360976106")]),
    ("W4360976106", [("openalex", "W4360976106")]),
    ("W123456 is short", []),
    ("https://doi.org/10.1093/CerCor/bhad045/", [("doi", "10.1093/cercor/bhad045")]),
    ("see doi:10.1093/cercor/bhad045.", [("doi", "10.1093/cercor/bhad045")]),
    ("https://www.biorxiv.org/content/10.1101/2025.09.10.675423v2.full.pdf", [("doi", "10.1101/2025.09.10.675423")]),
    ("10.1093/cercor/bhad045 and 10.1093/CERCOR/BHAD045", [("doi", "10.1093/cercor/bhad045")]),
    ("PMID 123456 then https://doi.org/10.1000/xyz then PMC42", [("pmid", "123456"), ("doi", "10.1000/xyz"), ("pmcid", "PMC42")]),
    ("10.1/too-short is no DOI", []),
]
for text, want in CASES:
    got = lookup.identifiers_in(text)
    check(got == want, f"{text!r} -> {got}")
check(len(lookup.identifiers_in(" ".join(f"PMC{i}" for i in range(1, 30)))) == lookup.MAX_IDS, "at most ten identifiers are taken from one query")

print("\n== 2. Looking them up among the candidates")
wiki = config.load(root / "wiki.toml")
check(lookup.lookup(wiki, "PMID 111111")["results"] == [
    {"kind": "pmid", "value": "111111", "status": "not-found", "work": None, "via": None, "reason": ""}],
    "a wiki with no knowledge base yet finds nothing, and says so")
wiki.db_path.parent.mkdir(parents=True)
db = sqlite3.connect(wiki.db_path)
db.executescript(CANDIDATES_DDL)
db.executemany("INSERT INTO candidates (openalex, doi, pmid, pmcid, title, year, first_author, venue, decision, reason, screened_by, citekey, "
               "duplicate_of, dup_relation) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
    ("W1", "10.1000/abc", "111111", "222222", "In scope, not read yet", 2023, "Mertens", "Cereb Cortex", "include", "", "llm", None, None, None),
    ("W2", "10.1101/2025.01.01.000001", None, None, "Its preprint", 2022, "Mertens", "bioRxiv", "include", "", "", None, "W1", "preprint"),
    ("W3", "10.2000/out", "333333", "PMC333", "Screened out", 2019, "Jones", "J Neurosci", "exclude", "no state variable", "fulltext", None, None, None),
    ("W4", "10.3000/in", "444444", None, "In the wiki", 2014, "Schneider", "Nature", "include", "", "", "schneider-2014-corollary-discharge", None, None),
    ("W5", "10.4000/new", None, None, "Found, not screened", 2025, "Kim", "eLife", None, "", "", None, None, None),
    ("PMID:555555", None, None, None, "A record PubMed gave", 2001, "Old", "J Physiol", "include", "", "", None, None, None),
])
db.commit()
db.close()
before = (wiki.db_path.read_bytes(), wiki.db_path.stat().st_mtime_ns)


def one(text: str) -> dict:
    found = lookup.lookup(wiki, text)["results"]
    return found[0] if len(found) == 1 else {"found": found}


r = one("PubMed 111111")
check(r["status"] == "included" and r["work"]["id"] == "W1" and r["work"]["status"] == "included" and r["via"] is None,
      "a PMID finds the work: in scope, not read yet")
check(set(r["work"]) == {"id", "title", "first_author", "year", "venue", "type", "cited_by", "doi", "pmid", "citekey", "oa_status", "tags", "status"},
      "the work comes in the shape the app's work rows take")
check(one("PMC222222")["work"]["id"] == "W1" and one("https://pmc.ncbi.nlm.nih.gov/articles/PMC333/")["work"]["id"] == "W3",
      "a PMC id is found whether the table stores it with PMC in front or not")
check(one("https://doi.org/10.1000/ABC")["work"]["id"] == "W1", "a DOI is found whatever its case and resolver")
r = one("https://www.biorxiv.org/content/10.1101/2025.01.01.000001v1")
check(r["work"]["id"] == "W1" and r["via"] == {"id": "W2", "relation": "preprint"} and r["status"] == "included",
      "a preprint's DOI finds the work, through the record kept for it")
r = one("PMID 333333")
check(r["status"] == "excluded" and r["reason"] == "no state variable" and r["screened_by"] == "fulltext", "a work screened out says why")
r = one("PMID 444444")
check(r["status"] == "ingested" and r["work"]["citekey"] == "schneider-2014-corollary-discharge", "a work in the wiki gives its citekey")
check(one("10.4000/new")["status"] == "unscreened" and one("10.4000/new")["work"]["status"] == "not screened", "a work not screened yet says so")
check(one("555555")["work"]["id"] == "PMID:555555", "a record keyed by its PMID is found by that PMID")
check(one("PMID 999999")["status"] == "not-found", "an identifier not among the candidates is reported as such")
both = lookup.lookup(wiki, "PMID 444444 and doi 10.1000/abc")
check([r["work"]["id"] for r in both["results"]] == ["W4", "W1"] and [i["value"] for i in both["identifiers"]] == ["444444", "10.1000/abc"],
      "several identifiers give several results, in the order typed")
check(lookup.lookup(wiki, "pupil-linked arousal in 2019") == {"identifiers": [], "results": []}, "a query with no identifier gives nothing")
check((wiki.db_path.read_bytes(), wiki.db_path.stat().st_mtime_ns) == before, "the database is only read")

print("\n== 3. The route, in the app's own service")
from litwik import service, servicetoken  # noqa: E402

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    PORT = sock.getsockname()[1]
import uvicorn  # noqa: E402

server = uvicorn.Server(uvicorn.Config(service.create_app({"found": wiki}, PORT), host="127.0.0.1", port=PORT, log_level="warning", lifespan="off"))
threading.Thread(target=server.run, daemon=True).start()


def call(path: str, headers: dict | None = None):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", headers=servicetoken.header() | (headers or {}))
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


deadline = time.time() + 60
while time.time() < deadline:
    try:
        call("/api/health")
        break
    except (urllib.error.URLError, ConnectionError):
        time.sleep(0.2)
code, got = call("/api/wikis/found/lookup?q=" + urllib.parse.quote("https://pubmed.ncbi.nlm.nih.gov/111111/"))
check(code == 200 and got["results"][0]["work"]["id"] == "W1", "GET .../lookup?q= finds the work a PubMed link names")
check(call("/api/wikis/found/lookup?q=locomotion")[1] == {"identifiers": [], "results": []}, "and answers empty for a plain query")
check(call("/api/wikis/elsewhere/lookup?q=PMC1")[0] == 404, "a wiki not served is not found")
check(call("/api/wikis/found/lookup?q=PMC1", headers={"Origin": "https://evil.example"})[0] == 403, "a page from another site is refused")


def bare(path: str, headers: dict | None = None, data: bytes | None = None) -> int:
    """A request without the service's token, as another account on the computer could send it with curl."""
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


mcp_post = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "X-Litwik": "1"}
initialize = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}}).encode()
cookie = {"Cookie": f"{servicetoken.cookie_name(PORT, servicetoken.read())}={servicetoken.read()}"}
check([bare("/api/wikis/found/lookup?q=PMC1", {"X-Litwik": "1"}), bare("/api/wikis/found/asset?name=x-fig1.jpg"),
       bare("/mcp/found/", mcp_post, initialize), bare("/api/wikis")] == [401] * 4,
      "the real service refuses the JSON routes, a figure asset and the MCP endpoint without its token (401)")
check(bare("/api/wikis/found/asset?name=x-fig1.jpg", cookie) == 404 and bare("/api/wikis", cookie) == 200,
      "and lets them through with the browser's cookie (the asset is not there: 404, not 401)")
check(bare("/mcp/found/", mcp_post | {"Authorization": "Bearer " + "z" * 43}, initialize) == 401,
      "a wrong Bearer token on the MCP endpoint is refused too (the right one: test_security, and test_service's MCP client)")
server.should_exit = True

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
for m in failed:
    print("  FAILED:", m)
sys.exit(1 if failed else 0)

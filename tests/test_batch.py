"""Tests for ingest batches (litwik batch): which papers are picked, and the citekeys they get.

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_batch.py
Everything happens in a temp folder, with no network: the knowledge base, the wiki's source pages and raw/papers. Nothing
in the real wiki or its knowledge base is read or written. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_batch_test_"))
os.environ["LITWIK_KB_DIR"] = str(T / "kb")
os.environ["LITWIK_DB"] = str(T / "kb" / "ac.sqlite")
os.environ["LITWIK_NO_WIKIINDEX"] = "1"
sys.path.insert(0, str(SRC))
from litwik import batch, build, common  # noqa: E402

assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
VAULT = T / "vault"
SOURCES = VAULT / "wiki" / "sources"
for d in (SOURCES, VAULT / "raw" / "papers", VAULT / "discovery", T / "kb"):
    d.mkdir(parents=True, exist_ok=True)
batch.VAULT, batch.SOURCES = VAULT, SOURCES
batch.WORK, batch.RUNS = T / "kb" / "ingest", T / "kb" / "runs"
batch.s3_listing = lambda pmcid: (pmcid, {"xml": True, "pdf": False, "imgs": 0})  # no network
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg)


def quiet(fn, *args):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args)


conn = common.connect()
conn.executescript(build.SCHEMA)
build.migrate_papers(conn)
conn.executescript(common.CANDIDATES_DDL)


def cand(openalex, doi, pmcid, citekey=None, decision="include", cited=10):
    conn.execute("INSERT INTO candidates (openalex, doi, pmcid, title, year, type, cited_by, decision, paper_kind, citekey, "
                 "found_via) VALUES (?, ?, ?, ?, 2020, 'article', ?, ?, 'primary', ?, '')",
                 (openalex, doi, pmcid, f"Running and tone responses {openalex}", cited, decision, citekey))


cand("W1", "10.1/new", "1")                                                    # never ingested
cand("W2", "10.1/in", "2", citekey="alpha-2020-running")                       # in the wiki: page and index row
cand("W3", "10.1/back", "3", citekey="beta-2020-running")                      # removed earlier, included again
cand("W4", "10.1/out", "4", citekey="gamma-2020-running", decision="exclude")  # removed and still excluded
cand("W5", "10.1/page", "5", citekey="delta-2020-running")                     # a page whose index row is missing
conn.execute("INSERT INTO papers (citekey, doi, pmcid, openalex) VALUES ('alpha-2020-running', '10.1/in', 'PMC2', 'W2')")
conn.commit()
for key in ("alpha-2020-running", "delta-2020-running"):
    (SOURCES / f"{key}.md").write_text(f"---\ntype: source\ncitekey: {key}\n---\n", encoding="utf-8")
for key in ("alpha-2020-running", "beta-2020-running", "gamma-2020-running"):  # raw/ names are permanent
    (VAULT / "raw" / "papers" / f"{key}.xml").write_text("<article/>", encoding="utf-8")
facets = {"auditory_cortex": 0.9, "locomotion": 0.9, "neural_data": 0.9, "awake_behaving": 0.9}
(VAULT / "discovery" / "facet-tags.jsonl").write_text(
    "".join(json.dumps({"openalex": f"W{i}", "facets": facets}) + "\n" for i in range(1, 6)), encoding="utf-8")

print("\n== 1. select: what counts as already in the wiki")
quiet(batch.cmd_select, "t1", 10, ["primary"])
picked = [p["openalex"] for p in batch.load(T / "kb" / "ingest" / "t1" / "selected.json")]
check(sorted(picked) == ["W1", "W3"], f"a new paper and a removed one included again are picked ({sorted(picked)})")
check("W2" not in picked, "an indexed paper is not picked")
check("W5" not in picked, "nor a paper with a source page, indexed or not")
check("W4" not in picked, "nor a removed paper that is still excluded")

print("\n== 2. select: the user's queue")
(T / "kb" / "runs").mkdir(parents=True, exist_ok=True)
(T / "kb" / "runs" / "queue.jsonl").write_text(
    "".join(json.dumps({"op": "add", "openalex": w, "when": "2026-11-23"}) + "\n" for w in ("W2", "W4")), encoding="utf-8")
quiet(batch.cmd_select, "t2", 1, ["primary"])
first = batch.load(T / "kb" / "ingest" / "t2" / "selected.json")
check([p["openalex"] for p in first] == ["W4"] and first[0]["source"] == "queue",
      "a queued paper goes first even when excluded (its reader decides); one already in the wiki is passed over")

print("\n== 3. keys: a re-included paper keeps its name")
META = {"pm_authors": ["Beta B"], "oa_authors": [], "pm_year": "2020", "year": 2020, "pm_title": "Running and tone responses",
        "title": "", "pmcid": None, "pm_pmc": None}
meta = [{**META, "openalex_candidate": "W3", "doi": "10.1/back", "doi_in": "10.1/back", "cand_pmcid": "PMC3"},
        {**META, "openalex_candidate": "W1", "doi": "10.1/new", "doi_in": "10.1/new", "cand_pmcid": "PMC1"},
        {**META, "openalex_candidate": "W2", "doi": "10.1/in", "doi_in": "10.1/in", "cand_pmcid": "PMC2"}]
batch.save(batch.bdir("t3") / "meta.json", meta)
quiet(batch.cmd_keys, "t3")
rows = batch.keys_tsv(T / "kb" / "ingest" / "t3")
check(rows[0] == ["beta-2020-running", "10.1/back", "PMC3"], f"the removed paper gets its own citekey back ({rows[0]})")
check(rows[1][0] not in ("beta-2020-running", "alpha-2020-running") and rows[1][0].startswith("beta-2020-"),
      f"a new paper by the same author never takes a used name ({rows[1][0]})")
check(rows[2][0] != "alpha-2020-running", "a citekey whose page exists is not reused")
check(len({r[0] for r in rows}) == 3 and all(len(r) == 3 for r in rows), "citekeys are unique; each line has three fields")
check((VAULT / "raw" / "papers" / "beta-2020-running.xml").read_text(encoding="utf-8") == "<article/>",
      "the files already in raw/ are left alone")

print("\n== 4. names")
for name, want in (("Aydın Ç", "aydin"), ("de Hoz L", "de-hoz"), ("Batista-Brito R", "batista-brito"), ("Łuczak A", "luczak")):
    check(batch.surname({"pm_authors": [name], "oa_authors": []}) == want, f"{name} -> {want}")

conn.close()
failed = [m for ok_, m in RESULTS if not ok_]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if failed else 0)

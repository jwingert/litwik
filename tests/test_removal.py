"""Tests for a paper excluded on its full text after it was in the wiki: the import guard (discover.py), the removed
state (status.py), and bringing the paper back.

Run:  litwik's Python:  python tests/test_removal.py

The removal itself (editing the topic pages that cite the paper, dropping its links, memberships, claims, findings
and index rows, archiving its page) is the weekly run's; here it is played by plain SQL and a file move, in that
order, to check what the import tool and the status say at each step. Everything happens in one small wiki built in
a temp folder; no real wiki or database is read or written. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_removal_test_"))
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
ROOT = T / "wiki"
os.environ.update({"LITWIK_WIKI": str(ROOT), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1"})
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


for sub in ("raw/papers", "raw/inbox", "raw/assets", "wiki/sources", "wiki/concepts", "wiki/archive", "kb", "discovery"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "rm"\ntitle = "Removal test"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")
(ROOT / "wiki" / "reading-queue.md").write_text("# Reading queue\n", encoding="utf-8")
SOURCES = ROOT / "wiki" / "sources"
PAPERS = ROOT / "raw" / "papers"


def page(key: str, doi: str, openalex: str) -> None:
    fields = {"type": "source", "title": f"The {key} paper", "citekey": key, "authors": "[Alpha A, Beta B]", "year": key.split("-")[1],
              "journal": "Test Journal", "doi": doi, "openalex": openalex, "raw": f"raw/papers/{key}.xml", "figures": "none"}
    (SOURCES / f"{key}.md").write_text("---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items()) + f"---\n\n# {key}\n", encoding="utf-8")


KEEP, GONE, STALE = "p-2020-keep", "r-2021-remove", "s-2022-stale"
page(KEEP, "10.6000/keep", "W1")
page(GONE, "10.6000/remove", "W2")
page(STALE, "10.6000/stale", "W5")
for key in (KEEP, GONE, STALE):
    (PAPERS / f"{key}.xml").write_bytes(f"<article>{key}</article>".encode())
(PAPERS / f"{GONE}.pdf").write_bytes(b"%PDF-1.4 the removed paper's file\n%%EOF\n")
RAW_BEFORE = {p.name: p.read_bytes() for p in PAPERS.iterdir()}

from litwik import config  # noqa: E402

W = config.load(config.find(str(ROOT)))
from litwik.common import CANDIDATES_DDL  # noqa: E402  (after LITWIK_WIKI names the temp wiki)

db = sqlite3.connect(W.db_path)
db.executescript(CANDIDATES_DDL)
db.executemany("INSERT INTO candidates (openalex, doi, pmcid, title, year, type, paper_kind, cited_by, status, decision, duplicate_of, citekey, screened_by) "
               "VALUES (?, ?, ?, ?, ?, 'article', 'primary', 10, ?, ?, ?, ?, ?)", [
    ("W1", "10.6000/keep", "PMC1", "Keep", 2020, "screened", "include", None, KEEP, "corpus"),
    ("W2", "10.6000/remove", "PMC2", "Remove", 2021, "screened", "include", None, GONE, "corpus"),
    ("W3", "10.6000/unread", "PMC3", "Not read", 2021, "pending", None, None, None, None),
    ("W5", "10.6000/stale", "PMC5", "Stale", 2022, "screened", "include", None, STALE, "corpus")])
db.executescript(f"""
CREATE TABLE papers (citekey TEXT PRIMARY KEY, version TEXT, doi TEXT, pmcid TEXT, openalex TEXT);
CREATE TABLE passages (id INTEGER PRIMARY KEY, citekey TEXT);
CREATE TABLE general_findings (id INTEGER PRIMARY KEY, citekey TEXT, verified_evidence INTEGER, verified_support INTEGER);
CREATE TABLE claims (id INTEGER PRIMARY KEY, citekey TEXT, verified_span INTEGER, verified_support INTEGER);
CREATE TABLE topic_members (page TEXT, citekey TEXT, gid TEXT, note TEXT, created TEXT);
CREATE TABLE finding_links (id INTEGER PRIMARY KEY, citekey_a TEXT, gid_a TEXT, citekey_b TEXT, gid_b TEXT, relation TEXT);
INSERT INTO papers VALUES ('{KEEP}', 'published', '10.6000/keep', 'PMC1', 'W1'), ('{GONE}', 'published', '10.6000/remove', 'PMC2', 'W2'),
    ('{STALE}', 'published', '10.6000/stale', 'PMC5', 'W5');
INSERT INTO passages (citekey) VALUES ('{KEEP}'), ('{GONE}'), ('{GONE}'), ('{STALE}');
INSERT INTO general_findings (citekey, verified_evidence, verified_support) VALUES ('{KEEP}', 1, 1), ('{GONE}', 1, 1), ('{GONE}', 1, 0), ('{STALE}', 1, 1);
INSERT INTO claims (citekey, verified_span, verified_support) VALUES ('{KEEP}', 1, 1), ('{GONE}', 1, 1), ('{GONE}', 1, 1), ('{STALE}', 1, 1);
INSERT INTO topic_members (page, citekey, gid) VALUES ('topic', '{KEEP}', 'g1'), ('topic', '{GONE}', 'g1'), ('topic', '{STALE}', 'g1');
INSERT INTO finding_links (citekey_a, gid_a, citekey_b, gid_b, relation) VALUES ('{KEEP}', 'g1', '{GONE}', 'g1', 'conflicts'), ('{GONE}', 'g2', '{KEEP}', 'g1', 'extends'),
    ('{STALE}', 'g1', '{KEEP}', 'g1', 'replicates');
""")
db.commit()
db.close()

from litwik import discover, status  # noqa: E402


def decide(*decisions: dict) -> str:
    """Import these decisions with `litwik discover import`'s own code; gives what it printed."""
    path = T / f"decisions-{len(list(T.glob('decisions-*')))}.jsonl"
    path.write_text("".join(json.dumps(d) + "\n" for d in decisions), encoding="utf-8")
    conn, out = discover.connect(), io.StringIO()
    with contextlib.redirect_stdout(out):
        discover.cmd_import(conn, [str(path)])
    conn.close()
    return out.getvalue()


def row(key: str) -> tuple:
    c = sqlite3.connect(W.db_path)
    got = c.execute("SELECT decision, citekey, screened_by, reason FROM candidates WHERE openalex = ?", (key,)).fetchone()
    c.close()
    return got


def sql(text: str) -> None:
    c = sqlite3.connect(W.db_path)
    c.executescript(text)
    c.commit()
    c.close()


def exclude(key: str, by: str = "fulltext", decision: str = "exclude") -> dict:
    return {"openalex": key, "decision": decision, "reason": f"{decision} by {by}", "screened_by": by}


print("\n== 1. A paper in the wiki is not excluded by an import")
before = status.read(W)
check(before["counts"]["wiki"] == 3 and not before["out_of_step"] and before["removed"] == {}, "three papers are in the wiki, nothing is out of step, nothing is removed")
said = decide(exclude("W2"), exclude("W1", by="screen-2"), exclude("W1", decision="borderline"), exclude("W3", by="screen-1"), exclude("W99"))
check(row("W2") == ("include", GONE, "corpus", None) and "1 full-text exclusion NOT recorded" in said and GONE in said and "still in the wiki" in said,
      "an exclusion on the full text is held back while the paper's source page stands, and the paper is named")
check(row("W1")[0] == "include" and "2 decisions skipped" in said and KEEP in said,
      "a decision from title and abstract, and a 'borderline', leave a work of the corpus alone, and are named as skipped")
check(row("W3")[0] == "exclude" and "import: 1 decisions;" in said and "1 decision for works the candidates table does not have" in said,
      "only what was applied counts as imported; a work without a citekey is screened as before, an unknown one is said to be unknown")

print("\n== 2. Taking it out of the wiki, the page last")
sql(f"DELETE FROM finding_links WHERE citekey_a = '{GONE}' OR citekey_b = '{GONE}'; DELETE FROM topic_members WHERE citekey = '{GONE}';"
    f"DELETE FROM claims WHERE citekey = '{GONE}'; DELETE FROM general_findings WHERE citekey = '{GONE}';"
    f"DELETE FROM passages WHERE citekey = '{GONE}'; DELETE FROM papers WHERE citekey = '{GONE}';")
half = status.read(W)
check(half["works"]["W2"] | {"pdf": 0} == {"citekey": GONE, "stage": "wiki", "fulltext": "xml+pdf", "version": "published", "indexed": False, "passages": 0,
                                           "findings": 0, "claims": 0, "wiki": True, "pdf": 0, "figures": "none"}
      and "NOT recorded" in decide(exclude("W2")) and row("W2")[0] == "include",
      "half way, with its tables emptied and its page still there, the paper is still included and visibly incomplete; the exclusion still waits")
shutil.move(str(SOURCES / f"{GONE}.md"), str(ROOT / "wiki" / "archive" / f"{GONE}.md"))
paged = status.read(W)
check(paged["works"]["W2"]["stage"] == "fulltext" and paged["works"]["W2"]["citekey"] == GONE and not paged["out_of_step"],
      "with its page archived it is a work with its full text on disk, still included")
said = decide(exclude("W2"))
check(row("W2") == ("exclude", GONE, "fulltext", "exclude by fulltext") and "import: 1 decisions;" in said and "NOT recorded" not in said,
      "now the exclusion is recorded, and the record keeps its citekey")
gone = status.read(W)
check("W2" not in gone["works"] and gone["removed"] == {"W2": {"citekey": GONE, "fulltext": "xml+pdf", "version": "published"}} and not gone["out_of_step"]
      and gone["counts"] == {"scope": 0, "fulltext": 0, "search": 0, "wiki": 2},
      "the status lists it as removed, with its files: no longer a work in scope, and nothing is out of step")
done = status.sync(W)
c = sqlite3.connect(W.db_path)
check(c.execute("SELECT citekey, stage, fulltext, indexed, wiki FROM work_status WHERE openalex = 'W2'").fetchone() == (GONE, "removed", "xml+pdf", 0, 0)
      and done["removed"] == 1 and c.execute("SELECT count(*) FROM work_status").fetchone()[0] == 3 and done["citekeys_recorded"] == {},
      "sync writes its row with the stage 'removed'")
c.close()
out = io.StringIO()
with contextlib.redirect_stdout(out):
    status.main([])
check("1 removed from the wiki" in out.getvalue(), "`litwik status` says how many papers were removed")

print("\n== 3. What keeps it removed")
check("1 decisions skipped" in decide(exclude("W2", by="screen-1", decision="include")).replace("decision skipped", "decisions skipped") and row("W2")[0] == "exclude",
      "a later screening by title and abstract does not bring it back")
discover.by_doi = lambda dois: []  # (no lookup at OpenAlex in a test: the pages name their works themselves)
conn, out = discover.connect(), io.StringIO()
with contextlib.redirect_stdout(out):
    discover.cmd_seed(conn)
conn.close()
check(row("W2") == ("exclude", GONE, "fulltext", "exclude by fulltext") and row("W1")[:2] == ("include", KEEP) and "moved" not in out.getvalue(),
      "`discover seed` reads the source pages that exist, so it leaves the removed paper excluded and its citekey where it is")
check({p.name: p.read_bytes() for p in PAPERS.iterdir()} == RAW_BEFORE, "nothing under raw/papers was renamed, changed or deleted")

print("\n== 4. A removal that was not finished shows")
shutil.move(str(SOURCES / f"{STALE}.md"), str(ROOT / "wiki" / "archive" / f"{STALE}.md"))
decide(exclude("W5"))
stale = status.read(W)
left = next((o for o in stale["out_of_step"] if o["citekey"] == STALE), {})
check(row("W5")[0] == "exclude" and left.get("what") == "excluded, but not out of the wiki" and "W5" not in stale["removed"]
      and all(what in left["detail"] for what in ("its index entry", "passages", "claims", "general findings", "topic memberships", "finding links"))
      and len(stale["out_of_step"]) == 1,
      "a paper excluded while its claims, links and index rows are still in the tables is out of step, with what is left of it, and not listed as removed")
sql(f"DELETE FROM finding_links WHERE citekey_a = '{STALE}' OR citekey_b = '{STALE}'; DELETE FROM topic_members WHERE citekey = '{STALE}';"
    f"DELETE FROM claims WHERE citekey = '{STALE}'; DELETE FROM general_findings WHERE citekey = '{STALE}';"
    f"DELETE FROM passages WHERE citekey = '{STALE}'; DELETE FROM papers WHERE citekey = '{STALE}';")
check(set(status.read(W)["removed"]) == {"W2", "W5"} and not status.read(W)["out_of_step"], "once those are gone it is removed like the other")

print("\n== 5. Bringing a removed paper back")
said = decide(exclude("W2", decision="include"))
back = status.read(W)
check(row("W2") == ("include", GONE, "fulltext", "include by fulltext") and "import: 1 decisions;" in said,
      "an inclusion decided on the full text is recorded for a removed paper")
check(back["works"]["W2"] | {"pdf": 0, "figures": 0} == {"citekey": GONE, "stage": "fulltext", "fulltext": "xml+pdf", "version": "published", "indexed": False,
                                                        "passages": 0, "findings": 0, "claims": 0, "wiki": False, "pdf": 0, "figures": 0}
      and set(back["removed"]) == {"W5"} and not back["out_of_step"] and not back["to_record"],
      "it is a work in scope again under the same citekey, with its full text on disk, ready to be indexed and read again")
check({p.name: p.read_bytes() for p in PAPERS.iterdir()} == RAW_BEFORE, "and its files under raw/papers are the same files, under the same names")

print("\n== 6. The batch tools take it up again, under its own name")
from litwik import batch  # noqa: E402

batch.s3_listing = lambda pmcid: (pmcid, {"xml": True, "pdf": False, "imgs": 0})  # no network
facets = {"auditory_cortex": 0.9, "locomotion": 0.9, "neural_data": 0.9, "awake_behaving": 0.9}
(ROOT / "discovery" / "facet-tags.jsonl").write_text(
    "".join(json.dumps({"openalex": key, "facets": facets}) + "\n" for key in ("W1", "W2", "W3", "W5")), encoding="utf-8")
with contextlib.redirect_stdout(io.StringIO()):
    batch.cmd_select("back", 10, ["primary"])
picked = [p["openalex"] for p in batch.load(batch.bdir("back") / "selected.json")]
check(picked == ["W2"], f"`batch select` picks the paper that came back, and neither the one in the wiki nor the one still removed ({picked})")
batch.save(batch.bdir("back") / "meta.json", [{
    "pm_authors": ["Other O"], "oa_authors": [], "pm_year": "2021", "year": 2021, "pm_title": "A title that would give another key", "title": "",
    "pmcid": None, "pm_pmc": None, "openalex_candidate": "W2", "doi": "10.6000/remove", "doi_in": "10.6000/remove", "cand_pmcid": "PMC2"}])
with contextlib.redirect_stdout(io.StringIO()):
    batch.cmd_keys("back")
named = batch.keys_tsv(batch.bdir("back"))
check(named and named[0][0] == GONE, f"`batch keys` gives it its own citekey back, so the files already under raw/ are its files ({named})")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

"""Tests for a wiki's core topic and the works tied to it (litwik.ties).

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_ties.py
Everything happens in a temp folder, with no network. Nothing in the real wiki or its knowledge base is read or
written. Exit code 0 when every check passes.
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
T = Path(tempfile.mkdtemp(prefix="litwik_ties_test_"))
os.environ["LITWIK_KB_DIR"] = str(T / "kb")
os.environ["LITWIK_DB"] = str(T / "kb" / "ac.sqlite")
sys.path.insert(0, str(SRC))
from litwik import build, common, discover, snowball, ties  # noqa: E402

assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
ties.SOURCES, ties.DISCOVERY = T / "sources", T / "discovery"
for d in (ties.SOURCES, ties.DISCOVERY, T / "kb"):
    d.mkdir(parents=True, exist_ok=True)
FOCUS = {"core": "the auditory system", "tags": ["area/a1"], "questions": ["auditory_cortex"], "words": r"\btones?\b", "ties": 3, "keep": ["kept-2020-paper"]}
SCOPE = {"focus": FOCUS}
discover.scope = lambda: SCOPE
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg)


conn = common.connect()
conn.executescript(build.SCHEMA)
build.migrate_papers(conn)
conn.executescript(common.CANDIDATES_DDL + snowball.DDL)


def cand(oa, pmid="", title="Running in the visual cortex", citekey=None, decision="include", doi="", dup=None):
    conn.execute("INSERT INTO candidates (openalex, pmid, doi, title, citekey, decision, duplicate_of) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (oa, pmid, doi, title, citekey, decision, dup))


def cites(a, b):
    conn.execute("INSERT OR IGNORE INTO cite_edges VALUES (?, ?)", (f"MED:{a}", f"MED:{b}"))


# core works: by tag, by answer, by title, by source page; and three more by title
cand("C1", "101", "Cortex and running")
cand("C2", "102", "Cortex and pupil")
cand("C3", "103", "Tone responses")
cand("C4", "104", "Cortex and sleep", citekey="page-2020-core")
for i in range(5, 9):
    cand(f"C{i}", f"10{i}", f"Tones {i}")
(ties.DISCOVERY / "facet-tags.jsonl").write_text(json.dumps({"openalex": "C1", "tags": ["area/a1"], "facets": {}}) + "\n"
                                                  + json.dumps({"openalex": "C2", "tags": [], "facets": {"auditory_cortex": 0.7}}) + "\n"
                                                  + json.dumps({"openalex": "N1", "tags": ["area/v1"], "facets": {"auditory_cortex": 0.2}}) + "\n", encoding="utf-8")
(ties.SOURCES / "page-2020-core.md").write_text("---\ntype: source\ntags: [state/arousal, area/a1]\n---\n", encoding="utf-8")
# others
cand("N1", "201")                                       # three ties, one of them twice
cand("N2", "202")                                       # two
cand("N3", "203", citekey="kept-2020-paper")            # none, but kept
cand("N4", "204", citekey="in-2020-wiki")               # one, and in the wiki
cand("N5", "", doi="10.1/n5")                           # no PMID: three ties by the reference lists of indexed papers
cand("N6", "206", title="Overtones of muscle")          # "tone" inside a word is not the word
cand("N7", "207", decision="exclude")                   # out of scope already
cand("N8", "208", dup="N1")                             # another record of N1
(ties.SOURCES / "in-2020-wiki.md").write_text("---\ntype: source\ntags:\n  - area/v1\n---\n", encoding="utf-8")
cites(201, 101), cites(101, 201), cites(102, 201), cites(201, 103)
cites(202, 101), cites(202, 102), cites(204, 101), cites(202, 203), cites(207, 101)
for k, (ck, oa, pmid) in enumerate((("p-core-5", "C5", "105"), ("p-core-6", "C6", "106"))):  # two indexed core papers cite N5
    conn.execute("INSERT INTO papers (citekey, openalex, pmid, doi) VALUES (?, ?, ?, ?)", (ck, oa, pmid, f"10.2/{k}"))
    conn.execute("INSERT INTO refs (citekey, ref_id, doi, pmid) VALUES (?, 'r1', '10.1/N5', '')", (ck,))
conn.execute("INSERT INTO papers (citekey, openalex, doi) VALUES ('p-n5', 'N5', '10.1/n5')")  # N5 is indexed, and cites a core paper
conn.execute("INSERT INTO refs (citekey, ref_id, doi, pmid) VALUES ('p-n5', 'r1', '', '107')")
conn.commit()

print("\n== 1. what is core")
rows = ties.in_scope(conn)
core = ties.core_works(conn, FOCUS, rows)
check(core == {f"C{i}" for i in range(1, 9)}, f"by a tag, a screening answer, a word of the title, or the tags of the source page ({sorted(core)})")
check({r["openalex"] for r in rows} == {f"C{i}" for i in range(1, 9)} | {"N1", "N2", "N3", "N4", "N5", "N6"}, "works out of scope and duplicate records are not counted")

print("\n== 2. ties")
n = ties.counts(conn, core, rows)
check(n["N1"] == 3 and n["N2"] == 2 and n["N3"] == 0 and n["N4"] == 1, f"core works linked either way, each counted once ({dict(n)})")
check(n["N5"] == 3, "with the reference lists of indexed papers, by DOI or PMID, citing and cited")
check("C1" not in n, "core works have no count")
j = ties.judge(conn)
check({oa for oa, x in j.items() if x["focus"]} == core | {"N1", "N3", "N5"}, "three ties, or kept by the human: in focus")
check(ties.out_of_focus(conn) == {"N2", "N4", "N6"}, "the rest is out of focus")
check(len(ties.out_of_focus(conn)) == 3 and ties.judge(conn, FOCUS | {"ties": 2})["N2"]["focus"], "the number is the wiki's")

print("\n== 3. the report and the exclusions")
text = ties.report(conn, [2, 10])
check("14 works in scope, 8 of them the auditory system; in the wiki 2, 1 core" in text and "core, or 3 ties or more: 11 works in scope, 1 in the wiki   <- the wiki's rule" in text
      and "core, or 2 ties or more: 12 works in scope" in text, "the report counts each rule")
out = T / "decisions" / "focus.jsonl"
check(ties.exclusions(conn, out) == 2, "exclusions are written for works out of focus")
lines = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
check([x["openalex"] for x in lines] == ["N2", "N6"] and lines[0]["decision"] == "exclude" and lines[0]["screened_by"] == "focus"
      and lines[0]["reason"] == "Not on the auditory system, and tied to 2 such works in scope (fewer than 3).", "with the reason; a paper in the wiki is not among them")
check(conn.execute("SELECT count(*) FROM candidates WHERE decision = 'exclude'").fetchone()[0] == 1, "writing the file changes nothing")
with contextlib.redirect_stdout(io.StringIO()):
    discover.cmd_import(conn, [str(out)])
check(conn.execute("SELECT decision FROM candidates WHERE openalex = 'N2'").fetchone()[0] == "exclude", "discover import records them")

print("\n== 4. collecting citations from OpenAlex")
asked = []
WORKS = {  # what OpenAlex holds: id, pmid, doi, the ids it cites
    "W101": ("101", "", ["W204", "W999"]), "W102": ("102", "", []), "W103": ("103", "", ["W204"]), "W104": ("104", "", ["W204"]),
    "W204": ("204", "", ["W101", "W102"]), "W5": ("", "10.1/n5", ["W102"]), "W7": ("", "", ["W204"])}
conn.execute("INSERT INTO candidates (openalex, pmid, doi, title, decision) VALUES ('W7', '', '', 'Tones 7', 'include')")  # known by its OpenAlex id
conn.commit()


def get(path, params):
    field, _, values = params["filter"].partition(":")
    asked.append((field, values.split("|")))
    out = []
    for wid, (pmid, doi, refs) in WORKS.items():
        if {"openalex": wid, "pmid": pmid, "doi": doi}[field] in values.split("|"):
            out.append({"id": f"https://openalex.org/{wid}", "ids": {"pmid": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}"} if pmid else {},
                        "doi": f"https://doi.org/{doi.upper()}" if doi else None, "referenced_works": [f"https://openalex.org/{x}" for x in refs]})
    return {"results": out}


discover.get = get
before = ties.judge(conn)["N4"]["ties"]
with contextlib.redirect_stdout(io.StringIO()) as said:
    ties.collect(conn)
links = {tuple(r) for r in conn.execute("SELECT citing, cited FROM work_links")}
check({f for f, _ in asked} == {"openalex", "pmid", "doi"} and [v for f, v in asked if f == "openalex"] == [["W7"]] and [v for f, v in asked if f == "doi"] == [["10.1/n5"]],
      "works are asked for by OpenAlex id, PMID or DOI, whichever they have")
check(links == {("C1", "N4"), ("C3", "N4"), ("C4", "N4"), ("N4", "C1"), ("N4", "C2"), ("N5", "C2"), ("W7", "N4")},
      f"citations among works in scope are kept, the others not ({sorted(links)})")
check(before == 1 and ties.judge(conn)["N4"]["ties"] == 5 and ties.judge(conn)["N4"]["focus"], "and count as ties, each core work once whichever way it points")
WORKS["W101"] = ("101", "", [])
with contextlib.redirect_stdout(io.StringIO()):
    ties.collect(conn)
check(("C1", "N4") not in {tuple(r) for r in conn.execute("SELECT citing, cited FROM work_links")}, "collecting again replaces what was there")

print("\n== 5. what the decision model took in")
for oa, by, ck in (("M1", "model:jev", None), ("M2", "model:jev", None), ("M3", "agents", None), ("M4", "model:jev", "m4-2020-key")):
    conn.execute("INSERT INTO candidates (openalex, title, decision, status, screened_by, citekey) VALUES (?, 'Running', 'include', 'screened', ?, ?)", (oa, by, ck))
conn.execute("INSERT INTO candidates (openalex, title, decision, status, screened_by) VALUES ('M5', 'Tones and running', 'include', 'screened', 'model:jev')")
for c in ("C1", "C2", "C3"):
    conn.execute("INSERT OR IGNORE INTO work_links VALUES ('M2', ?)", (c,))
conn.commit()
before = conn.execute("SELECT count(*) FROM candidates WHERE decision = 'include'").fetchone()[0]
check(ties.apply(conn, dry_run=True) == {"focus": True, "parked": 1, "kept": 2} and conn.execute("SELECT count(*) FROM candidates WHERE decision = 'include'").fetchone()[0] == before,
      "a dry run counts and changes nothing")
ties.apply(conn)
got = {r[0]: (r[1], r[2], r[3]) for r in conn.execute("SELECT openalex, decision, status, reason FROM candidates WHERE openalex LIKE 'M%'")}
check(got["M1"] == (None, "parked", "out of focus: 0 ties to the auditory system, of 3"), f"a work out of focus is parked, with its ties ({got['M1']})")
check(all(got[x][0] == "include" for x in ("M2", "M3", "M4", "M5")), "a tied work, a core one, an agent's decision and a paper with a citekey stay")
check(ties.apply(conn)["parked"] == 0, "applying again does nothing more")
data = ties.numbers(conn, [2, 10])
check(data["ties"] == 3 and set(data["at"]) == {"2", "3", "10"} and data["core_name"] == "the auditory system" and data["at"]["2"]["works"] >= data["at"]["10"]["works"],
      "the numbers for a setting")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    ties.main(["report", "--json", "--at", "5"])
    ties.main(["apply", "--json"])
first, second = [json.loads(x) for x in out.getvalue().splitlines()]
check(first["at"]["5"]["works"] > 0 and second == {"focus": True, "parked": 0, "kept": 2}, "as JSON, from the command line")

print("\n== 5b. a work with several records")
for oa, dup, by in (("R1", None, "model:jev"), ("R1p", "R1", "model:jev"), ("R2", None, "dedupe"), ("R2p", "R2", "model:jev"), ("R3", None, "dedupe"), ("R3p", "R3", "agents"),
                    ("R4", None, "model:jev"), ("R4p", "R4", "dedupe")):
    conn.execute("INSERT INTO candidates (openalex, title, decision, status, screened_by, duplicate_of) VALUES (?, 'Running', 'include', 'screened', ?, ?)", (oa, by, dup))
for c in ("C1", "C2", "C3"):
    conn.execute("INSERT OR IGNORE INTO work_links VALUES ('R4', ?)", (c,))
conn.commit()
s = ties.apply(conn)
got = {r[0]: (r[1], r[2], r[3]) for r in conn.execute("SELECT openalex, decision, status, reason FROM candidates WHERE openalex LIKE 'R%'")}
why = "out of focus: 0 ties to the auditory system, of 3"
check(s["parked"] == 2 and all(got[x] == (None, "parked", why) for x in ("R1", "R1p", "R2", "R2p")),
      f"a work out of focus is parked with all its records, also where the merge of duplicates took its kept record in ({s})")
check(all(got[x][0] == "include" for x in ("R3", "R3p", "R4", "R4p")), "a work one of whose records an agent decided stays, and a tied one with its records")
check(ties.apply(conn)["parked"] == 0, "applying again does nothing more")

print("\n== 5c. the merge of duplicates does not bring it back")
from litwik import dedupe, facets  # noqa: E402

dedupe.DIR, dedupe.DISCOVERY, dedupe.SOURCES, dedupe.PAIRS_PATH = T / "dedupe", ties.DISCOVERY, ties.SOURCES, T / "pairs.json"
dedupe.DIR.mkdir()
dedupe.PAIRS_PATH.write_text(json.dumps({"questions": {}, "candidates": {"abstract_chars": 1500}}), encoding="utf-8")
conn.execute("DELETE FROM candidates")
conn.executescript(facets.DDL + common.LINKS_DDL + dedupe.PAIR_DDL)
common.migrate_candidates(conn)
for oa, kind, doi in (("D1", "article", "10.1/published"), ("D2", "preprint", "10.1101/preprint")):
    conn.execute("INSERT INTO candidates (openalex, title, type, doi, first_author, year, decision, status, screened_by, reason) VALUES (?, 'Running and the visual cortex in the dark', "
                 "?, ?, 'Ng', 2020, 'include', 'screened', 'model:jev', 'jev: 0.90')", (oa, kind, doi))
conn.commit()


def merge():
    with contextlib.redirect_stdout(io.StringIO()):
        dedupe.cmd_apply(conn, False)
    return [tuple(r) for r in conn.execute("SELECT openalex, decision, duplicate_of, screened_by FROM candidates ORDER BY openalex")]


check(merge() == [("D1", "include", None, "model:jev"), ("D2", "include", "D1", "model:jev")], "a preprint and its published article are one work")
check(ties.apply(conn)["parked"] == 1 and merge() == [("D1", None, None, None), ("D2", None, None, None)], "parked as out of focus, the next merge leaves it out")
conn.execute("UPDATE candidates SET decision = 'include', status = 'screened', screened_by = 'model:jev' WHERE openalex = 'D2'")
conn.commit()
check(merge() == [("D1", "include", None, "dedupe"), ("D2", "include", "D1", "model:jev")] and ties.apply(conn)["parked"] == 1
      and merge() == [("D1", None, None, None), ("D2", None, None, None)], "and a work the model took in by its preprint alone is parked too")

print("\n== 6. a wiki without a focus")
SCOPE.pop("focus")
check(ties.apply(conn) == {"focus": False, "parked": 0, "kept": 0} and ties.numbers(conn, [3]) == {"focus": False}
      and ties.settings() is None and ties.judge(conn) == {} and ties.out_of_focus(conn) == set() and "every work in scope is in focus" in ties.report(conn, [3]), "has nothing out of focus")

conn.close()
failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
for m in failed:
    print("  FAILED: " + m)
shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if failed else 0)

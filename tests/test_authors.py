"""Tests for author lists: every author of a work is kept, filled in where missing, and searched.

Run:  litwik's Python:  python tests/test_authors.py

Everything happens in a temp wiki with its own database. Europe PMC and OpenAlex are stood in for: nothing is sent.
Exit code 0 when every check passes.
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
T = Path(tempfile.mkdtemp(prefix="litwik_authors_test_"))
ROOT = T / "wiki"
os.environ.update({"LITWIK_WIKI": str(ROOT), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1"})
for name in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(name, None)
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def quiet(fn, *args, **kwargs):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = fn(*args, **kwargs)
    return result, out.getvalue()


for sub in ("raw/papers", "raw/inbox", "wiki/sources", "discovery", "kb", "config"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "au"\ntitle = "Authors test"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")

from litwik import common, discover  # noqa: E402  (after LITWIK_WIKI names the temp wiki)
from litwik.works import LibraryTools, Works, author_line  # noqa: E402

W = common.WIKI
assert str(W.db_path).startswith(str(T)), W.db_path
discover.KEY_FILE = T / "no-key.txt"  # no key is read, and none exists

conn = common.connect()
conn.executescript(common.CANDIDATES_DDL + common.AUTHORS_DDL)
rows = [  # openalex, doi, pmid, title, year, first_author, venue, cited_by, decision, duplicate_of
    ("W1", "10.1/a", "111", "Arousal and tone responses", 2018, "Alpha AB", "J Neurosci", 90, "include", None),
    ("PMID:222", "10.1/b", "222", "A consortium study", 2019, "Delta D", "Nature", 80, "include", None),
    ("PPR:PPR333", "10.1101/p", "", "A preprint", 2021, "Epsilon E", "bioRxiv", 70, "include", None),
    ("W4", "10.2/d", "", "Found by its DOI", 2020, "Zeta Z", "eLife", 60, "include", None),
    ("W5", "10.2/e", "", "Only OpenAlex knows it", 2020, "Eta H", "Neuron", 50, "include", None),
    ("W12", "10.6/o", "", "A name that holds another", 2014, "Oliver Jürgens", "Brain", 15, "include", None),
    ("PPR:PPR777", "10.3/g", "", "OpenAlex by DOI", 2022, "Theta T", "bioRxiv", 40, "include", None),
    ("W8", "", "", "No source has its authors", 2017, "Iota I", "Book", 30, "include", None),
    ("W9", "10.4/i", "", "Read in full", 2016, "One A", "Cell", 20, "include", None),
    ("W10", "10.5/x", "555", "Excluded", 2015, "Out O", "J", 10, "exclude", None),
    ("W11", "10.5/y", "556", "Another record of W1", 2018, "Alpha AB", "bioRxiv", 5, "include", "W1")]
conn.executemany("INSERT INTO candidates (openalex, doi, pmid, title, year, first_author, venue, cited_by, decision, duplicate_of) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
conn.executescript("CREATE TABLE papers (citekey TEXT PRIMARY KEY, openalex TEXT, doi TEXT, authors TEXT);"
                   "INSERT INTO papers VALUES ('one-2016-read', 'null', '10.4/I', '[One A, Two B, Three C]');")
conn.commit()

MANY = [f"Member {i}" for i in range(1, 15)]
EPMC = {  # what Europe PMC has: by PubMed id, by preprint id, by DOI
    "111": {"pmid": "111", "doi": "10.1/a", "authorList": {"author": [{"fullName": "Alpha AB"}, {"fullName": "Beta C"}, {"fullName": "Gamma DE"}]}},
    "222": {"pmid": "222", "doi": "10.1/b", "authorList": {"author": [{"fullName": "Delta D"}, {"collectiveName": "The Hearing Consortium"},
                                                                          *({"fullName": m} for m in MANY)]}},
    "555": {"pmid": "555", "authorList": {"author": [{"fullName": "Out O"}, {"fullName": "Side S"}]}},
    "PPR333": {"id": "PPR333", "source": "PPR", "doi": "10.1101/p", "authorList": {"author": [{"fullName": "Epsilon E"}, {"fullName": "Kappa K"}]}},
    "10.2/d": {"id": "9", "doi": "10.2/D", "authorList": {"author": [{"fullName": "Zeta Z"}, {"fullName": "Lambda L"}]}},
}
OPENALEX = {
    "W5": {"id": "https://openalex.org/W5", "doi": "https://doi.org/10.2/e",
           "authorships": [{"author": {"display_name": "Hanna Eta"}}, {"author": {"display_name": "Mu M. Nu"}}, {"author": {}}]},
    "10.3/g": {"id": "https://openalex.org/W777", "doi": "https://doi.org/10.3/G", "authorships": [{"author": {"display_name": "Theo Theta"}},
                                                                                                    {"author": {"display_name": "Xi Omicron"}}]},
}
ASKED: list[tuple[str, str]] = []


def epmc_get(path: str, params: dict) -> dict:
    query = params.get("query", "")
    ASKED.append(("europepmc", query))
    found = [rec for key, rec in EPMC.items() if (f'"{key}"' in query or key in query.replace("(", " ").replace(")", " ").split())
             and (("SRC:PPR" in query) == key.startswith("PPR") or query.startswith("DOI:"))]
    return {"resultList": {"result": found}}


def openalex_get(path: str, params: dict) -> dict:
    ASKED.append(("openalex", params.get("filter", "")))
    kind, _, ids = params.get("filter", "").partition(":")
    return {"results": [OPENALEX[i] for i in ids.split("|") if i in OPENALEX], "meta": {}}


discover.epmc_get, discover.get = epmc_get, openalex_get

print("\n== 1. The names a source gives")
check(discover.epmc_authors(EPMC["222"])[:3] == ["Delta D", "The Hearing Consortium", "Member 1"] and len(discover.epmc_authors(EPMC["222"])) == 16
      and discover.openalex_authors(OPENALEX["W5"]) == ["Hanna Eta", "Mu M. Nu"] and discover.epmc_authors({}) == [],
      "every author in order, as the source spells them; a consortium by its own name; an entry with no name is left out")

print("\n== 2. A record found from now on brings its authors")
new = {"id": "https://openalex.org/W20", "doi": "https://doi.org/10.9/new", "display_name": "A new work", "publication_year": 2023, "type": "article",
       "authorships": [{"author": {"display_name": "Nora New"}}, {"author": {"display_name": "Sam Senior"}}]}
known = {"id": "https://openalex.org/W4", "display_name": "Found by its DOI", "type": "article",
         "authorships": [{"author": {"display_name": "Zed Zeta"}}, {"author": {"display_name": "Lars Lambda"}}]}
n = discover.upsert(conn, [new, known], "query:test", 0)
got = {r[0]: (json.loads(r[1]), r[2]) for r in conn.execute("SELECT openalex, authors, source FROM work_authors")}
check(n == 1 and got == {"W20": (["Nora New", "Sam Senior"], "openalex"), "W4": (["Zed Zeta", "Lars Lambda"], "openalex")}
      and conn.execute("SELECT first_author FROM candidates WHERE openalex = 'W20'").fetchone()[0] == "Nora New",
      "a record OpenAlex returns is stored with all its authors; a record already there, found again, gets the list it lacked")
res = {"pmid": "888", "source": "MED", "title": "From a reference list", "pubYear": "2010", "doi": "10.8/h",
       "authorList": {"author": [{"fullName": "First F"}, {"fullName": "Last L"}]}}
again = dict(res, pmid="111", doi="10.1/a")
added = discover.add_row(conn, discover.epmc_row(res), "refs:W1", 1), discover.add_row(conn, discover.epmc_row(again), "refs:W1", 1)
conn.commit()
check(added == (True, False) and json.loads(conn.execute("SELECT authors FROM work_authors WHERE openalex = 'PMID:888'").fetchone()[0]) == ["First F", "Last L"]
      and conn.execute("SELECT count(*) FROM work_authors WHERE openalex = 'PMID:111'").fetchone()[0] == 0 and "PMID:111" not in discover.SEEN_AUTHORS,
      "a record Europe PMC returns likewise; one that is a work already held under another key adds nothing")
conn.execute("DELETE FROM work_authors WHERE openalex = 'W4'")  # (as it was before the lists were kept, for the next part)
conn.execute("UPDATE candidates SET decision = 'include' WHERE openalex = 'W20'")  # screened into scope since
conn.commit()

print("\n== 3. Filling in the lists that are missing")
ASKED.clear()
_, said = quiet(discover.cmd_authors, conn, 3)
check("3 works in scope without an author list" in said and conn.execute("SELECT count(*) FROM work_authors WHERE source != 'openalex' OR openalex != 'W20'").fetchone()[0] >= 3,
      "--limit takes the first few")
conn.execute("DELETE FROM work_authors WHERE openalex NOT IN ('W20', 'PMID:888')")
conn.commit()
ASKED.clear()
_, said = quiet(discover.cmd_authors, conn)
got = {r[0]: (json.loads(r[1]), r[2]) for r in conn.execute("SELECT openalex, authors, source FROM work_authors")}
check(got["W1"] == (["Alpha AB", "Beta C", "Gamma DE"], "europepmc") and len(got["PMID:222"][0]) == 16 and got["PPR:PPR333"] == (["Epsilon E", "Kappa K"], "europepmc")
      and got["W4"] == (["Zeta Z", "Lambda L"], "europepmc"),
      "Europe PMC answers for PubMed records, its preprint records and DOIs, whatever the letters' case")
check(got["W9"] == (["One A", "Two B", "Three C"], "paper") and got["W5"] == (["Hanna Eta", "Mu M. Nu"], "openalex")
      and got["PPR:PPR777"] == (["Theo Theta", "Xi Omicron"], "openalex") and got["W8"] == ([], "none"),
      "a paper read in full gives its own list; OpenAlex is asked for what is left, by its id and by DOI; a work no source knows is marked so")
sources = [s for s, _ in ASKED]
check("W10" not in got and "W11" not in got and not any("555" in q or "556" in q for _, q in ASKED)
      and [q for s, q in ASKED if s == "openalex"] == ["openalex:W12|W5|W8", "doi:10.3/g|10.6/o"] and sources.index("openalex") > max(i for i, s in enumerate(sources) if s == "europepmc")
      and "filled 7 of 9" in said and "2 have no list at any source" in said,
      "only the works in scope are asked about, Europe PMC first, OpenAlex only for the few left; the count is reported")
ASKED.clear()
_, said = quiet(discover.cmd_authors, conn)
none_asked = list(ASKED)
OPENALEX["W8"] = {"id": "https://openalex.org/W8", "authorships": [{"author": {"display_name": "Ida Iota"}}]}
quiet(discover.cmd_authors, conn, 0, True)
check(none_asked == [] and "0 works in scope without" in said and [s for s, _ in ASKED] == ["europepmc", "openalex", "openalex"]
      and json.loads(conn.execute("SELECT authors FROM work_authors WHERE openalex = 'W8'").fetchone()[0]) == ["Ida Iota"],
      "a second run asks nothing; --retry asks again only about the works no source had a list for")
quiet(discover.cmd_authors, conn, 0, False, True)
check(json.loads(conn.execute("SELECT authors FROM work_authors WHERE openalex = 'W10'").fetchone()[0]) == ["Out O", "Side S"],
      "--all fills in the records out of scope too")
conn.execute("DELETE FROM work_authors WHERE openalex IN ('W1', 'PMID:222')")
conn.commit()
discover.epmc_get = lambda path, params: {}  # Europe PMC does not answer
_, said = quiet(discover.cmd_authors, conn)
down = conn.execute("SELECT count(*) FROM work_authors WHERE openalex IN ('W1', 'PMID:222')").fetchone()[0]
discover.epmc_get = epmc_get
quiet(discover.cmd_authors, conn)
check(down == 0 and "2 were not answered for by Europe PMC" in said and "0 have no list at any source" in said
      and conn.execute("SELECT count(*) FROM work_authors WHERE openalex IN ('W1', 'PMID:222') AND source = 'europepmc'").fetchone()[0] == 2,
      "when a source does not answer, its works are not marked as having no list: the next run asks again and fills them in")

print("\n== 4. Finding a work by any of its authors")
lib = Works(W)
by = {name: sorted(w["id"] for w in lib.listing(author=name, limit=50)["items"]) for name in ("gamma", "Beta C", "consortium", "senior", "Member 14", "nobody")}
check(by == {"gamma": ["W1"], "Beta C": ["W1"], "consortium": ["PMID:222"], "senior": ["W20"], "Member 14": ["PMID:222"], "nobody": []},
      f"a work is found by a later author, a last author or a consortium's name, in any case: {by}")
start = {name: sorted(w["id"] for w in lib.listing(author=name, limit=50)["items"]) for name in ("eta", "et", "jurgens", "Jürgens O", "liver", "sam s", "senior sam", "s s")}
check(start == {"eta": ["W5"], "et": ["W5"], "jurgens": ["W12"], "Jürgens O": ["W12"], "liver": [], "sam s": ["W20"], "senior sam": ["W20"], "s s": ["W20"]},
      f"a name is matched by the start of its words, accents aside and in any order: 'eta' is not Zeta or Theta, 'liver' is not Oliver: {start}")
check(sorted(w["id"] for w in lib.listing(contains="lambda")["items"]) == ["W4"] and sorted(w["id"] for w in lib.listing(contains="tone")["items"]) == ["W1"]
      and [w["id"] for w in lib.listing(author="alpha")["items"]] == ["W1"],
      "words in the box match titles and any author's name; another record of a work is not listed for its authors")
big, small = lib.listing(author="Delta")["items"][0], lib.listing(author="Alpha")["items"][0]
check(big["n_authors"] == 16 and len(big["authors"]) == 10 and big["authors"][-1] == "Member 14" and big["authors"][0] == "Delta D"
      and small["authors"] == ["Alpha AB", "Beta C", "Gamma DE"] and len(lib.get("PMID:222")["authors"]) == 16,
      "a list gives a long author list as its first nine names and its last, with the count; one work in full gives every name")
conn.execute("DELETE FROM work_authors WHERE openalex = 'W5'")
conn.commit()
os.utime(W.db_path)
lib = Works(W)
check([w["id"] for w in lib.listing(author="Eta")["items"]] == ["W5"] and lib.listing(author="Nu")["items"] == []
      and lib.get("W5")["authors"] == ["Eta H"] and lib.counts()["with_authors"] == len(lib.kept) - 2,
      "a work whose list is not filled in yet is found by its first author only, and the count says how many have all their authors")

print("\n== 5. What an agent is given")
tools = LibraryTools(lib)
listed = tools.list_works(author="member 3")
check(listed["total"] == 1 and listed["items"][0]["authors"] == "Delta D, The Hearing Consortium ... Member 14 (16 authors)"
      and tools.list_works(author="gamma")["items"][0]["authors"] == "Alpha AB, Beta C, Gamma DE" and "first_author" not in listed["items"][0]
      and tools.library_overview()["with_all_authors"] == len(lib.kept) - 2 and len(tools.get_work("PMID:222")["authors"]) == 16,
      "list_works finds by any author and shows the first two, the last and the count; get_work gives every name; the overview says how many works have them")
check(author_line(["A", "B"]) == "A, B" and author_line(["A", "B", "C", "D"]) == "A, B, C, D" and author_line(["A", "B", "C", "D", "E"]) == "A, B ... E (5 authors)"
      and author_line([]) == "", "an author line: all of up to four, else the first two, the last and how many")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
conn.close()
shutil.rmtree(T, ignore_errors=True)
sys.exit(0 if passed == len(RESULTS) else 1)

"""Tests for the status of each work (status.py) and its use in the Library (works.py).

Run:  litwik's Python:  python tests/test_status.py

Everything happens in one small wiki built in a temp folder; no real wiki or database is read or written.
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
T = Path(tempfile.mkdtemp(prefix="litwik_status_test_"))
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
ROOT = T / "wiki"
os.environ.update({"LITWIK_WIKI": str(ROOT), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1"})
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


for sub in ("raw/papers", "raw/inbox", "raw/assets", "wiki/sources", "wiki/concepts", "kb"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "st"\ntitle = "Status test"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")


def page(key: str, doi: str, openalex: str = "", figures: str = "none") -> None:
    fields = {"type": "source", "title": f"The {key} paper", "citekey": key, "authors": "[Alpha A, Beta B]", "year": key.split("-")[1],
              "journal": "Test Journal", "doi": doi, "openalex": openalex or "null", "raw": f"raw/papers/{key}.xml", "figures": figures}
    (ROOT / "wiki" / "sources" / f"{key}.md").write_text("---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items()) + f"---\n\n# {key}\n", encoding="utf-8")


page("a-2018-first", "10.4000/one", "W1", figures="images")          # named by its OpenAlex id
page("b-2019-second", "10.4000/TWO")                                 # named by its DOI only
page("c-2020-third", "10.4000/three", "W3")                          # the table has its citekey already
page("g-2023-seventh", "10.4000/seven", "W7")                        # its record is excluded
page("h-2023-eighth", "10.4000/eight")                               # its DOI belongs to two kept records
page("j-2024-tenth", "10.4000/ten", "W10")                           # the table has another citekey on its work
page("k-2024-eleventh", "10.4000/eleven", "W11")                     # the table has this citekey on another record
for name in ("a-2018-first.xml", "a-2018-first.pdf", "b-2019-second.xml", "c-2020-third-preprint.pdf", "d-2021-fourth.xml", "k-2024-eleventh.xml"):
    (ROOT / "raw" / "papers" / name).write_bytes(b"x")

from litwik import config  # noqa: E402

W = config.load(config.find(str(ROOT)))
from litwik.common import CANDIDATES_DDL  # noqa: E402  (after LITWIK_WIKI names the temp wiki)

db = sqlite3.connect(W.db_path)
db.executescript(CANDIDATES_DDL)
db.executemany("INSERT INTO candidates (openalex, doi, title, year, cited_by, decision, duplicate_of, citekey) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
    ("W1", "10.4000/one", "One", 2018, 10, "include", None, None),
    ("W2", "10.4000/two", "Two", 2019, 20, "include", None, None),
    ("W3", "10.4000/three", "Three", 2020, 30, "include", None, "c-2020-third"),
    ("W4", "10.4000/four", "Four", 2021, 40, "include", None, "d-2021-fourth"),      # files on disk, no page, not indexed
    ("W5", "10.4000/five", "Five", 2022, 50, "include", None, "e-2022-fifth"),       # indexed, no page
    ("W6", "10.4000/six", "Six", 2022, 60, "include", None, None),                   # in scope only
    ("W7", "10.4000/seven", "Seven", 2023, 70, "exclude", None, None),
    ("W8", "10.4000/eight", "Eight", 2023, 80, "include", None, None),
    ("W9", "10.4000/eight", "Eight again", 2023, 81, "include", None, None),
    ("W10", "10.4000/ten", "Ten", 2024, 90, "include", None, "x-2024-old"),
    ("W11", "10.4000/eleven", "Eleven", 2024, 91, "include", None, None),
    ("W12", "10.4000/twelve", "Twelve", 2024, 92, "include", None, "k-2024-eleventh"),
    ("W13", "10.4000/thirteen", "A duplicate record", 2024, 1, "include", "W1", None)])
db.executescript("""
CREATE TABLE papers (citekey TEXT PRIMARY KEY, version TEXT);
CREATE TABLE passages (id INTEGER PRIMARY KEY, citekey TEXT);
CREATE TABLE general_findings (id INTEGER PRIMARY KEY, citekey TEXT, verified_evidence INTEGER, verified_support INTEGER);
CREATE TABLE claims (id INTEGER PRIMARY KEY, citekey TEXT, verified_span INTEGER, verified_support INTEGER);
INSERT INTO papers VALUES ('a-2018-first', 'published'), ('c-2020-third', 'preprint'), ('e-2022-fifth', 'published'), ('z-1999-stray', 'published');
INSERT INTO passages (citekey) VALUES ('a-2018-first'), ('a-2018-first'), ('a-2018-first'), ('e-2022-fifth');
INSERT INTO general_findings (citekey, verified_evidence, verified_support) VALUES ('a-2018-first', 1, 1), ('a-2018-first', 1, 0), ('a-2018-first', 1, 1);
INSERT INTO claims (citekey, verified_span, verified_support) VALUES ('a-2018-first', 1, 1), ('a-2018-first', 0, 1);
""")
db.commit()
db.close()

from litwik import status  # noqa: E402
from litwik.works import Works  # noqa: E402

print("\n== 1. Reading the status from where each layer lives")
found = status.read(W)
works = found["works"]
check(set(works) == {f"W{i}" for i in (1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12)}, "every kept work has a status; an excluded record and a duplicate record have none")
check([works[k]["stage"] for k in ("W1", "W2", "W3", "W4", "W5", "W6")] == ["wiki", "wiki", "wiki", "fulltext", "search", "scope"],
      "a work with a source page is in the wiki; one the index holds is searchable; one with files only has its full text on disk; the rest are in scope")
check(found["counts"] == {"scope": 5, "fulltext": 1, "search": 1, "wiki": 4}, f"the counts by stage add up to the kept works: {found['counts']}")
check(works["W1"] == {"citekey": "a-2018-first", "stage": "wiki", "fulltext": "xml+pdf", "version": "published", "indexed": True, "passages": 3,
                      "findings": 2, "claims": 1, "wiki": True, "pdf": "filed", "figures": "images"},
      "beside the stage: its files, its version, its passages, its verified findings and claims (not the flagged ones), its PDF and figures")
check(works["W2"]["citekey"] == "b-2019-second" and works["W2"]["pdf"] == "missing" and works["W2"]["fulltext"] == "xml" and not works["W2"]["indexed"],
      "a page that gives no OpenAlex id names its work by its DOI, whatever its letters' case; its PDF is missing")
check(works["W3"]["fulltext"] == "pdf" and works["W3"]["version"] == "preprint" and works["W4"]["version"] == "published" and works["W5"]["fulltext"] == "",
      "a preprint's files count when the published version's are not there; the index's own word on the version comes first")
check(found["to_record"] == {"W1": "a-2018-first", "W2": "b-2019-second"}, "the citekeys the candidates table does not have yet are listed")
whats = {(o["citekey"], o["what"]) for o in found["out_of_step"]}
check(whats == {("g-2023-seventh", "page of a work that is not kept"), ("h-2023-eighth", "DOI shared by two kept records"),
                ("j-2024-tenth", "two citekeys for one work"), ("x-2024-old", "citekey with nothing behind it"),
                ("k-2024-eleventh", "citekey on another record"), ("z-1999-stray", "indexed, but of no kept work")},
      f"what does not fit is reported, each with what would settle it: {sorted(whats)}")
check(works["W12"]["stage"] == "wiki" and works["W11"]["stage"] == "scope" and works["W10"]["citekey"] == "x-2024-old",
      "until that is settled the table's word stands: a citekey stays with the record that carries it")

print("\n== 2. Writing it to the database")
before = W.db_path.stat()
dry = status.sync(W, write=False)
check((before.st_size, before.st_mtime_ns) == (W.db_path.stat().st_size, W.db_path.stat().st_mtime_ns) and dry["dry_run"]
      and dry["citekeys_recorded"] == {"W1": "a-2018-first", "W2": "b-2019-second"} and "synced" not in dry and status.synced(W) == "",
      "a dry run says what it would record and leaves the database as it was")
quiet = status.sync(W, record=False)
c = sqlite3.connect(W.db_path)
check(quiet["citekeys_recorded"] == {} and quiet["citekeys_missing"] == 2 and "report" not in quiet
      and c.execute("SELECT count(*) FROM work_status").fetchone()[0] == 11
      and c.execute("SELECT citekey, stage FROM work_status WHERE openalex = 'W1'").fetchone() == ("a-2018-first", "wiki")
      and dict(c.execute("SELECT openalex, citekey FROM candidates WHERE openalex IN ('W1', 'W2')")) == {"W1": None, "W2": None},
      "sync can write the table alone (a build ends with this): each work's row is there, and no citekey is recorded on a candidate")
c.close()
done = status.sync(W)
c = sqlite3.connect(W.db_path)
rows = {r[0]: r for r in c.execute("SELECT openalex, citekey, stage, fulltext, version, indexed, passages, findings, claims, wiki, pdf, figures FROM work_status")}
keys = dict(c.execute("SELECT openalex, citekey FROM candidates"))
check(len(rows) == 11 and rows["W1"][1:] == ("a-2018-first", "wiki", "xml+pdf", "published", 1, 3, 2, 1, 1, "filed", "images")
      and rows["W6"][1:] == (None, "scope", None, None, 0, 0, 0, 0, 0, None, None) and rows["W5"][2] == "search" and rows["W4"][2] == "fulltext",
      "sync writes one row for every kept work to work_status")
check(keys["W1"] == "a-2018-first" and keys["W2"] == "b-2019-second", "and records the missing citekeys on their candidates rows")
check(keys["W10"] == "x-2024-old" and keys["W12"] == "k-2024-eleventh" and keys["W11"] is None and keys["W7"] is None and keys["W8"] is None and keys["W9"] is None,
      "it never moves or clears a citekey, and sets none where the page's work is in doubt or not kept")
report = json.loads(Path(done["report"]).read_text(encoding="utf-8"))
check(report["citekeys_recorded"] == {"W1": "a-2018-first", "W2": "b-2019-second"} and status.synced(W) == done["synced"] != "",
      "what it recorded is listed in a report, and the database says when the status was written")
again = status.sync(W)
check(again["citekeys_recorded"] == {} and "report" not in again and c.execute("SELECT count(*) FROM work_status").fetchone()[0] == 11
      and status.read(W)["counts"] == found["counts"], "run again it records nothing new and writes the same table")
(ROOT / "raw" / "papers" / "f-2022-sixth.xml").write_bytes(b"x")
c.execute("UPDATE candidates SET citekey = 'f-2022-sixth' WHERE openalex = 'W6'")
c.commit()
status.sync(W)
check(c.execute("SELECT stage, fulltext FROM work_status WHERE openalex = 'W6'").fetchone() == ("fulltext", "xml"),
      "a work whose files have since arrived moves on at the next sync: the table is replaced, not added to")
c.execute("DELETE FROM work_status")
c.commit()
from litwik import build  # noqa: E402  (after LITWIK_WIKI names the temp wiki)
said = io.StringIO()
with contextlib.redirect_stdout(said):
    build.write_status()
check("status of 11 works written to work_status" in said.getvalue() and "no citekey" not in said.getvalue()
      and c.execute("SELECT count(*) FROM work_status").fetchone()[0] == 11,
      "a build from the command line ends by writing the table, so it follows the index")
c.close()

print("\n== 3. The Library")
lib = Works(W)
counts = lib.counts()
check(counts["stages"] == {"scope": 4, "fulltext": 2, "search": 1, "wiki": 4} == status.read(W)["counts"] and counts["included"] == 11,
      "the Library counts the works at each stage as status does")
by_stage = {stage: sorted(w["id"] for w in lib.listing(stage=stage, limit=50)["items"]) for stage in status.STAGES}
check(by_stage == {"scope": ["W10", "W11", "W8", "W9"], "fulltext": ["W4", "W6"], "search": ["W5"], "wiki": ["W1", "W12", "W2", "W3"]},
      f"and lists them by stage: {by_stage}")
check(all(w["stage"] in status.STAGES for w in lib.listing(limit=50)["items"]) and lib.listing(stage="nonsense")["total"] == 11
      and lib.listing(stage="wiki", contains="two")["total"] == 1, "every work carries its stage; the filter combines with the others, and an unknown stage filters nothing")

print("\n== 4. The command")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    code = status.main(["--json"])
said = json.loads(out.getvalue())
check(code == 0 and said["counts"] == {"scope": 4, "fulltext": 2, "search": 1, "wiki": 4} and said["synced"] and len(said["out_of_step"]) == 6,
      "`litwik status --json` gives the counts, what is out of step, and when the database's record was written")
out = io.StringIO()
with contextlib.redirect_stdout(out):
    status.main([])
text = out.getvalue()
check("in the wiki" in text and "searchable, not in the wiki" in text and "Out of step (6)" in text and "g-2023-seventh" in text,
      "`litwik status` prints the same for a person")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

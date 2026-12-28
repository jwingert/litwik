"""Tests for the dates a candidate record carries (common.migrate_candidates) and for looking up again who cites a
paper (`litwik snowball links`, and when an update has that step to do).

Run:  litwik's Python:  python tests/test_new_records.py

Everything happens in a temp folder, with a small knowledge base for each test and a stand-in for Europe PMC. No wiki
of this machine is read or written, and nothing leaves the computer. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_new_records_test_"))
WIKI = T / "wiki"
WIKI.mkdir()
(WIKI / "wiki.toml").write_text(f"""name = "records"
title = "Test wiki records"

[kb]
dir = "{(T / 'kb').as_posix()}"
db = "records.sqlite"
""", encoding="utf-8")
(T / "kb").mkdir()
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_WIKI"] = str(WIKI)
for name in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(name, None)
os.environ.setdefault("HF_HUB_OFFLINE", "1")
sys.path.insert(0, str(SRC))
from litwik import common, dedupe, discover, snowball, updates  # noqa: E402

assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
RESULTS: list[tuple[bool, str]] = []
# the candidates table as it was before records had dates
OLD_DDL = common.CANDIDATES_DDL.replace(", added TEXT, links_checked TEXT", "")


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def ago(days: int) -> str:
    return (dt.date.today() - dt.timedelta(days=days)).isoformat()


def database(ddl: str = common.CANDIDATES_DDL, migrate: bool = True) -> sqlite3.Connection:
    """The wiki's knowledge base, made anew."""
    common.DB_PATH.unlink(missing_ok=True)
    conn = common.connect()
    conn.executescript(ddl + snowball.DDL)
    if migrate:
        common.migrate_candidates(conn)
    return conn


def papers(conn, checked: dict, expanded: int = 1) -> None:
    """Included papers by PMID, each with the date its citations were last looked up (None: never)."""
    for pmid, date in checked.items():
        conn.execute("INSERT INTO candidates (openalex, pmid, title, decision, expanded, links_checked) VALUES (?, ?, 'Tones', 'include', ?, ?)",
                     (f"W{pmid}", pmid, expanded, date))
    conn.commit()


def dates(conn) -> dict:
    return {r[0]: r[1] for r in conn.execute("SELECT pmid, links_checked FROM candidates")}


def links(conn, fails: tuple = (), **options) -> tuple[list, str]:
    """`litwik snowball links` with a stand-in for Europe PMC, where every paper has the one citing work MED:900:
    (what was asked, what was printed)."""
    asked = []

    def epmc_links(pmid, kind):
        asked.append((pmid, kind))
        if pmid in fails:
            raise OSError("no answer")
        return [("MED", "900")] if kind == "citations" else [("MED", "800")]

    real, snowball.epmc_links = snowball.epmc_links, epmc_links
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said):
            snowball.cmd_links(conn, **options)
    finally:
        snowball.epmc_links = real
    return sorted(asked), said.getvalue()


def due() -> tuple[bool, str]:
    return updates.due("links", updates.Run(common.WIKI, {"steps": []}, {}))[:2]


def test_added_date() -> None:
    conn = database(OLD_DDL, migrate=False)
    columns = {r[1] for r in conn.execute("PRAGMA table_info(candidates)")}
    check(not columns & {"added", "links_checked"}, "the old table has neither date")
    conn.execute("INSERT INTO candidates (openalex, doi, title, type, decision, found_via) VALUES ('W1', '10.1101/1', 'Tones', 'preprint', 'include', 'query:a')")
    conn.commit()
    common.migrate_candidates(conn)
    conn.execute("INSERT INTO candidates (openalex, title) VALUES ('W2', 'Pitch')")

    def added(key):
        return conn.execute("SELECT added FROM candidates WHERE openalex = ?", (key,)).fetchone()[0]

    check(added("W1") == "", "a record from before dates were kept has an empty date")
    check(added("W2") == ago(0), f"a new record has today's date ({added('W2')})")
    old = conn.execute("SELECT * FROM candidates WHERE openalex = 'W1'").fetchone()
    twin = dedupe.split_preprint(conn, old, {"id": "https://openalex.org/W1", "doi": "https://doi.org/10.1/published", "title": "Tones", "type": "article"})
    check(twin != "W1" and added(twin) == "", "a twin copied from the old record is not new")
    conn.commit()
    before = conn.total_changes
    common.migrate_candidates(conn)
    check(conn.total_changes - before == 0, "migrating again changes 0 rows")
    conn.close()
    conn = database()
    conn.execute("INSERT INTO candidates (openalex, title) VALUES ('W3', 'Pitch')")
    check(added("W3") == ago(0), "a table made with the dates dates its records too")
    conn.close()


def test_citations_again() -> None:
    conn = database()
    papers(conn, {"1": ago(27), "2": ago(28), "3": None})
    asked, _ = links(conn)
    check(asked == [("2", "citations"), ("3", "citations")], f"the papers checked 28 days ago and never are asked about, for citations only ({asked})")
    edges = conn.execute("SELECT citing, cited FROM cite_edges ORDER BY cited").fetchall()
    check([tuple(e) for e in edges] == [("MED:900", "MED:2"), ("MED:900", "MED:3")], "and 2 citation links are stored")
    check(dates(conn) == {"1": ago(27), "2": ago(0), "3": ago(0)}, "with today as their date")
    conn.execute("UPDATE candidates SET links_checked = NULL, duplicate_of = 'W1' WHERE pmid = '2'")
    conn.execute("UPDATE candidates SET links_checked = NULL, decision = 'exclude' WHERE pmid = '3'")
    papers(conn, {"4": None}, expanded=0)
    asked, _ = links(conn)
    check(asked == [("4", "citations"), ("4", "references")], "a duplicate and an excluded paper are left alone; a new paper is asked about both ways, once")
    row = conn.execute("SELECT expanded, links_checked FROM candidates WHERE pmid = '4'").fetchone()
    check(tuple(row) == (1, ago(0)), "and is then followed, as of today")
    conn.close()


def test_links_limit() -> None:
    conn = database()
    papers(conn, {"1": ago(30), "2": ago(50), "3": None, "4": ago(40), "5": ago(60)})
    first, _ = links(conn, most=2)
    check([p for p, _ in first] == ["3", "5"], f"2 looked up, the never-checked first and then the oldest ({first})")
    second, _ = links(conn, most=2)
    check([p for p, _ in second] == ["2", "4"], f"the next call takes 2 others ({second})")
    conn.close()


def test_failed_lookup() -> None:
    conn = database()
    papers(conn, {"1": ago(30), "2": ago(31), "3": None})
    _, said = links(conn, fails=("2",))
    check(dates(conn) == {"1": ago(0), "2": ago(31), "3": ago(0)}, "2 dates are set, and the paper whose lookup failed keeps its own")
    check("1 lookup failed" in said, "the failed one is counted in what is printed")
    papers(conn, {"4": None, "5": None}, expanded=0)
    links(conn, fails=("2", "4"))
    left = [r[0] for r in conn.execute("SELECT pmid FROM candidates WHERE expanded = 0")]
    check(left == ["4"] and dates(conn)["5"] == ago(0), "a new paper whose lookup failed waits for the next time; the others go on")
    conn.close()

    # Europe PMC itself: epmc_get gives {} when every try failed, and an answer with no hits still holds its hitCount
    page = {"hitCount": 1001, "citationList": {"citation": [{"id": str(i), "source": "MED"} for i in range(1000)]}}
    answers = {"/MED/1/citations": [{}], "/MED/2/citations": [page, {}], "/MED/3/citations": [{"hitCount": 0}],
               "/MED/4/references": [{}], "/MED/4/citations": [{"hitCount": 0}]}
    conn = database()
    papers(conn, {"1": ago(40), "2": None, "3": ago(40)})
    papers(conn, {"4": None}, expanded=0)
    real, discover.epmc_get = discover.epmc_get, lambda path, params: answers[path][params["page"] - 1]
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said):
            snowball.cmd_links(conn)
    finally:
        discover.epmc_get = real
    check(dates(conn) == {"1": ago(40), "2": None, "3": ago(0), "4": None},
          f"no answer, also for a later page, leaves the date; an answer with no hits is a lookup ({dates(conn)})")
    check(conn.execute("SELECT expanded FROM candidates WHERE pmid = '4'").fetchone()[0] == 0, "a new paper without an answer is still to be followed")
    check("3 lookups failed" in said.getvalue() and "Europe PMC gave no answer" in said.getvalue(), "and the 3 are counted, with the reason")
    check(due()[0], "and the step stays due")
    conn.close()


def test_links_due() -> None:
    conn = database()
    papers(conn, {"1": ago(0), "2": ago(0)})
    check(due() == (False, "no included paper is waiting to have its citations followed"), f"every paper checked today: not due ({due()})")
    conn.execute("UPDATE candidates SET links_checked = ? WHERE pmid = '1'", (ago(28),))
    conn.commit()
    check(due() == (True, "0 included papers whose citations have not been followed; 1 to look up again"), f"one 28 days old: due ({due()})")
    papers(conn, {"3": None}, expanded=0)
    check(due() == (True, "1 included papers whose citations have not been followed; 1 to look up again"), "both groups are counted")
    conn.close()
    conn = database(OLD_DDL, migrate=False)
    conn.execute("INSERT INTO candidates (openalex, pmid, decision, expanded) VALUES ('W1', '1', 'include', 1), ('W2', '2', 'include', 1), ('W3', '', 'include', 1)")
    conn.commit()
    check(due() == (True, "0 included papers whose citations have not been followed; 2 to look up again"), "a table without the dates counts every expanded paper")
    conn.close()


for test in (test_added_date, test_citations_again, test_links_limit, test_failed_lookup, test_links_due):
    print(f"\n== {test.__name__}")
    test()

failed = [m for ok, m in RESULTS if not ok]
print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
for m in failed:
    print("  FAILED:", m)
shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if failed else 0)

"""Tests for the usage store (usage.py): one `calls` row per recorded call, results trimmed to ids, titles, stages and
scores, the hit rule (only search_works, get_work and similar_works items at stage scope or fulltext), and a record
that never raises.

Run:  litwik's Python:  python tests/test_usage.py      Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_usage_test_"))
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
os.environ["LITWIK_HOME"] = str(T / "home")
sys.path.insert(0, str(SRC))
RESULTS: list[tuple[bool, str]] = []


def check(ok: bool, what: str) -> None:
    RESULTS.append((bool(ok), what))
    print(("ok   " if ok else "FAIL ") + what)


from litwik import usage  # noqa: E402

ITEMS = [
    {"id": "W1", "title": "Pupil and arousal", "stage": "scope", "score": 0.9, "abstract": "a", "text": "t"},
    {"id": "W2", "title": "Running mice", "stage": "fulltext", "score": 0.8},
    {"id": "W3", "title": "Found once", "stage": "search", "score": 0.5},
    {"id": "W4", "title": "A wiki page", "stage": "wiki", "score": 0.4},
]


def test_record_round_trip() -> None:
    path = T / "rt" / "usage.sqlite"
    got = usage.Usage(path).record(member="ana", wiki="ac", release="2026-12-01", via="api", tool="search_works",
                                   arguments={"query": "pupil arousal"}, status=200, ms=12, result=ITEMS[:2])
    check(got is None, "record returns None")
    check(path.is_file(), "record makes the folder and the file")
    con = sqlite3.connect(path)
    try:
        rows = con.execute("SELECT member, tool, status, arguments, results FROM calls").fetchall()
        hits = con.execute("SELECT openalex, title, stage FROM hits ORDER BY openalex").fetchall()
    finally:
        con.close()
    check(len(rows) == 1, f"one calls row (got {len(rows)})")
    if rows:
        member, tool, status, arguments, results = rows[0]
        check(member == "ana" and tool == "search_works" and status == 200, "member, tool and status as recorded")
        check(json.loads(arguments)["query"] == "pupil arousal", "arguments hold the query")
        check(len(json.loads(results)) == 2 and "abstract" not in results, "results are the two trimmed items")
    check(hits == [("W1", "Pupil and arousal", "scope"), ("W2", "Running mice", "fulltext")], f"two hits (got {hits})")
    if os.name != "nt":
        check((path.stat().st_mode & 0o777) == 0o600, f"file mode 0600 (got {oct(path.stat().st_mode & 0o777)})")
    usage.Usage(path).record(member="bo", wiki="ac", release="r", via="mcp", tool="list_works", arguments={},
                             status=200, ms=1, result={"items": ITEMS})
    con = sqlite3.connect(path)
    try:
        n = con.execute("SELECT count(*) FROM calls").fetchone()[0]
    finally:
        con.close()
    check(n == 2, f"a second record adds a second row (got {n})")


def test_trimmed_keeps_ids_only() -> None:
    item = {"id": "W9", "title": "T", "stage": "scope", "score": 0.123456, "abstract": "long", "text": "body"}
    got = usage.trimmed([item])
    check(got == [{"id": "W9", "title": "T", "stage": "scope", "score": 0.1235}], f"trimmed keeps ids only (got {got})")
    check(usage.trimmed({"items": [item, "x"]}) == got, "a list_works dict reads its items; non-dicts are dropped")
    check(usage.trimmed({"results": [item]}) == got, "a dict with results reads them")
    check(usage.trimmed({"passages": [{"pid": "p1", "text": "x"}]}) == [{"pid": "p1"}], "a dict with passages reads them")
    check(usage.trimmed(item) == got, "a single dict is one item")
    check(usage.trimmed({"error": "no work W1"}) == [], "an error dict is no items")
    check(usage.trimmed("text") == [] and usage.trimmed(None) == [], "anything else is no items")
    check(usage.trimmed([{"id": 3, "score": float("nan"), "authors": "A"}]) == [{}], "wrong types and NaN are dropped")
    check(usage.trimmed([{"score": True}]) == [{}], "a bool is not a score")


def test_hits_rule() -> None:
    check(len(usage.hits_of("search_works", ITEMS)) == 2, "search_works: scope and fulltext are hits")
    check(len(usage.hits_of("list_works", {"items": ITEMS})) == 0, "list_works: no hits")
    one = usage.hits_of("get_work", {"id": "W1", "title": "T", "stage": "scope", "abstract": "a"})
    check(one == [{"openalex": "W1", "title": "T", "stage": "scope"}], f"get_work at scope: one hit (got {one})")
    check(usage.hits_of("get_work", {"error": "no work W1"}) == [], "get_work error: no hits")
    twice = usage.hits_of("similar_works", [{"id": "W1", "stage": "scope"}, {"id": "W1", "title": "B", "stage": "fulltext"}])
    check(twice == [{"openalex": "W1", "title": "", "stage": "scope"}], f"each id once, the first wins (got {twice})")


def unwritable() -> Path:
    """A path inside a missing, unwritable folder: /proc on POSIX; on Windows (where /proc is an ordinary rooted path)
    a folder whose name is taken by a regular file in the test folder."""
    if os.name != "nt":
        return Path("/proc/litwik-no/usage.sqlite")
    blocker = T / "not_a_folder"
    blocker.write_text("")
    return blocker / "usage.sqlite"


def test_record_never_raises() -> None:
    err = io.StringIO()
    path = unwritable()
    with contextlib.redirect_stderr(err):
        got = usage.Usage(path).record(
            member="ana", wiki="ac", release="r", via="api", tool="search_works", arguments={"query": "q"},
            status=200, ms=1, result=ITEMS)
    check(got is None, "record returns None on a failed write")
    check("litwik usage: not logged:" in err.getvalue(), f"stderr says not logged (got {err.getvalue()!r})")
    check(err.getvalue().count("\n") == 1, "one stderr line")
    closed = io.StringIO()
    closed.close()
    try:
        with contextlib.redirect_stderr(closed):
            got = usage.Usage(path).record(
                member="ana", wiki="ac", release="r", via="api", tool="search_works", arguments={"query": "q"},
                status=200, ms=1, result=ITEMS)
        check(got is None, "record returns None when stderr is closed too")
    except Exception as exc:
        check(False, f"record raised with stderr closed: {type(exc).__name__}: {exc}")


def test_default_file() -> None:
    check(usage.default_file() == T / "home" / "usage.sqlite", "default_file is <litwik home>/usage.sqlite")
    check(usage.Usage().path == T / "home" / "usage.sqlite", "Usage() keeps the default file")


for test in (test_record_round_trip, test_trimmed_keeps_ids_only, test_hits_rule, test_record_never_raises, test_default_file):
    try:
        test()
    except Exception as exc:  # a test that raises is a failed check, and the others still run
        check(False, f"{test.__name__} raised {type(exc).__name__}: {exc}")

failed = [what for ok, what in RESULTS if not ok]
print(f"{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

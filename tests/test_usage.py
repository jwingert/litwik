"""Tests for the usage store (usage.py): one `calls` row per recorded call, results trimmed to ids, titles, stages and
scores, the hit rule (only search_works, get_work and similar_works items at stage scope or fulltext), a record
that never raises, a day's summary, the most-requested works, queuing them, and `litwik usage`.

Run:  litwik's Python:  python tests/test_usage.py      Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import subprocess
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


from litwik import config, runs, usage  # noqa: E402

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


def add_call(con: sqlite3.Connection, day: str, member: str, tool: str = "search_works", status: int = 200,
             ms: int = 10, wiki: str = "ac", hits: tuple = ()) -> None:
    call = con.execute("INSERT INTO calls (at, day, member, wiki, release, via, tool, arguments, status, ms, results)"
                       " VALUES (?, ?, ?, ?, 'r', 'api', ?, ?, ?, ?, '[]')",
                       (f"{day}T12:03:00-08:00", day, member, wiki, tool, json.dumps({"query": f"q {member}"}), status,
                        ms)).lastrowid
    con.executemany("INSERT INTO hits (call, openalex, title, stage) VALUES (?, ?, ?, ?)",
                    [(call, h, f"Title {h}", "scope") for h in hits])


def made(name: str) -> usage.Usage:
    path = T / name / "usage.sqlite"
    path.parent.mkdir(parents=True)
    con = sqlite3.connect(path)
    con.executescript(usage.SCHEMA)
    con.close()
    return usage.Usage(path)


def test_day_summary() -> None:
    u = made("day")
    con = sqlite3.connect(u.path)
    with con:
        add_call(con, "2026-12-05", "alpaca", ms=100)
        add_call(con, "2026-12-05", "potoroo", status=400, ms=300, tool="get_work")
        add_call(con, "2026-12-05", "alpaca", ms=200)
        add_call(con, "2026-12-04", "bilby")
    con.close()
    d = u.day("2026-12-05")
    check(d["day"] == "2026-12-05" and d["requests"] == 3, f"three requests on the day (got {d['requests']})")
    check(d["members"] == {"alpaca": 2, "potoroo": 1}, f"members by count (got {d['members']})")
    check(d["errors"] == 1, f"one error (got {d['errors']})")
    check(d["tools"] == {"search_works": 2, "get_work": 1} and d["median_ms"] == 200, f"tools and median (got {d})")
    check([c["member"] for c in d["calls"]] == ["alpaca", "potoroo", "alpaca"]
          and set(d["calls"][0]) == {"at", "member", "tool", "arguments"}, "calls in order, with at, member, tool, arguments")
    empty = u.day("2026-12-03")
    check(empty == {"day": "2026-12-03", "requests": 0, "members": {}, "tools": {}, "errors": 0, "median_ms": None,
                    "calls": []}, f"a day with no rows (got {empty})")
    for bad in ("2026-12-5", "2026-13-01", "today", "2026-12-05x"):
        try:
            u.day(bad)
            check(False, f"day({bad!r}) raises ValueError")
        except ValueError:
            check(True, f"day({bad!r}) raises ValueError")
    missing = usage.Usage(T / "nowhere" / "usage.sqlite")
    check(missing.day("2026-12-05")["requests"] == 0 and missing.top_works(5) == [], "a missing file reads as no rows")
    check(not missing.path.exists(), "and reading does not make it")
    other = T / "other.sqlite"
    con = sqlite3.connect(other)
    con.execute("CREATE TABLE notes (x)")
    con.close()
    (T / "a_folder").mkdir()
    for what, path in (("a folder", T / "a_folder"), ("a database without the calls table", other)):
        for name, read in (("day", lambda u: u.day("2026-12-05")), ("top_works", lambda u: u.top_works(5)),
                           ("dashboard", lambda u: u.dashboard("ac", lambda _id: False))):
            try:
                read(usage.Usage(path))
                check(False, f"{name} on {what} raises sqlite3.Error")
            except sqlite3.Error:
                check(True, f"{name} on {what} raises sqlite3.Error")


def test_top_works_order() -> None:
    u = usage.Usage(T / "top" / "usage.sqlite")
    def rec(member: str, items: list) -> None:
        u.record(member=member, wiki="ac", release="r", via="api", tool="search_works", arguments={"query": "q"},
                 status=200, ms=1, result=items)
    for _ in range(3):
        rec("ana", [{"id": "W1", "title": "One", "stage": "scope"}])
    rec("ana", [{"id": "W2", "title": "Two", "stage": "scope"}])
    rec("bo", [{"id": "W2", "title": "Two", "stage": "scope"}])
    rec("bo", [{"id": "W2", "title": "Two now", "stage": "fulltext"}, {"id": "W3", "title": "Three", "stage": "search"}])
    top = u.top_works(10)
    check([w["openalex"] for w in top] == ["W2", "W1"], f"order W2, W1 (got {[w['openalex'] for w in top]})")
    if top:
        check(top[0] == {"openalex": "W2", "title": "Two now", "stage": "fulltext", "hits": 3, "members": 2},
              f"title and stage from the latest call (got {top[0]})")
    check([w["openalex"] for w in u.top_works(1)] == ["W2"], "at most n")
    check(u.top_works(10, wiki="other") == [], "only calls of the wiki given")
    try:
        u.top_works(0)
        check(False, "top_works(0) raises ValueError")
    except ValueError:
        check(True, "top_works(0) raises ValueError")


QUEUE_WIKI_TOML = """name = "{name}"
title = "Test wiki {name}"

[kb]
dir = "{kb}"
db = "{name}.sqlite"

[models]
embed = "Qwen/Qwen3-Embedding-0.6B"
rerank = "BAAI/bge-reranker-v2-m3"
"""


def queue_wiki(name: str, extra: tuple = ()) -> config.Wiki:
    """A wiki whose candidates are Q1 (queued), Q2, Q3 and I1 (ingested, with a citekey), plus `extra` rows."""
    root = T / "wikis" / name
    root.mkdir(parents=True)
    (root / "wiki.toml").write_text(QUEUE_WIKI_TOML.format(name=name, kb=(T / "kb" / name).as_posix()), encoding="utf-8")
    wiki = config.load(root / "wiki.toml")
    os.environ["LITWIK_WIKI"] = str(wiki.config_path)
    from litwik.common import CANDIDATES_DDL  # (common reads the active wiki when imported)
    wiki.db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(wiki.db_path)
    db.executescript(CANDIDATES_DDL)
    db.executemany("INSERT INTO candidates (openalex, doi, title, year, decision, citekey, duplicate_of) VALUES (?,?,?,?,?,?,?)", [
        ("Q1", "10.9/q1", "Queued first", 2020, "include", None, None),
        ("Q2", "10.9/q2", "Second", 2021, "include", None, None),
        ("Q3", "10.9/q3", "Third", 2022, "include", None, None),
        ("I1", "10.9/i1", "In the wiki", 2019, "include", "ingested-2019", None),
        *extra,
    ])
    db.commit()
    db.close()
    (wiki.root / "wiki" / "sources").mkdir(parents=True, exist_ok=True)
    (wiki.root / "wiki" / "sources" / "ingested-2019.md").write_text("---\ntype: source\nopenalex: I1\n---\n", encoding="utf-8")
    runs.queue_add(wiki, "Q1")
    return wiki


def test_queue_top_skips_queued() -> None:
    wiki = queue_wiki("qw")
    u = made("queue")
    con = sqlite3.connect(u.path)
    with con:
        for n, work in ((5, "Q1"), (4, "I1"), (3, "Q2"), (1, "Q3")):
            for i in range(n):
                add_call(con, "2026-12-05", f"m{i % 2}", hits=(work,))
    con.close()
    added = usage.queue_top(wiki, 1, u)
    check([e["openalex"] for e in added] == ["Q2"],
          f"Q2 only is added: queued Q1 and ingested I1 skipped (got {[e['openalex'] for e in added]})")
    if added:
        check(added[0]["note"] == "requested 3 times by 2 members on the lab server", f"the note (got {added[0]['note']})")
    keys = [i["openalex"] for i in runs.queue(wiki)["items"]]
    check(keys == ["Q1", "Q2"], f"queue keys in order (got {keys})")
    path = runs.queue_file(wiki)
    before = path.read_bytes()
    path.write_bytes(before + b"\xff\xfe not utf-8\n")
    try:
        usage.queue_top(wiki, 1, u)
        check(False, "an unreadable queue.jsonl raises")
    except runs.RunsError as exc:
        check(exc.status == 500, f"an unreadable queue.jsonl raises RunsError 500 (got {exc.status})")
    check(path.read_bytes() == before + b"\xff\xfe not utf-8\n", "and nothing is added to it")
    path.write_bytes(before)


def test_queue_top_leaves_skipped() -> None:
    wiki = queue_wiki("qk")
    u = made("queue-skip")
    con = sqlite3.connect(u.path)
    with con:
        for i in range(3):
            add_call(con, "2026-12-05", f"m{i}", hits=("Q2",))
    con.close()
    runs.queue_skip(wiki, "Q2")
    check(usage.queue_top(wiki, 1, u) == [], "a paper a person passed over is not queued by the lab's requests")
    runs.queue_add(wiki, "Q2")
    runs.queue_remove(wiki, "Q2")
    check([e["openalex"] for e in usage.queue_top(wiki, 1, u)] == ["Q2"], "a person's own request ends the skip")


def test_queue_top_skips_stage_ingested() -> None:
    wiki = queue_wiki("qs", (("Q4", "10.9/q4", "On a page", 2023, "include", None, None),))
    sources = wiki.root / "wiki" / "sources"
    (sources / "page-2023-q4.md").write_text("---\ntype: source\ntitle: On a page\nopenalex: Q4\ndoi: 10.9/q4\n---\n\nBody.\n",
                                             encoding="utf-8")
    from litwik.works import Works
    work = Works(wiki).get("Q4")
    check(work is not None and work.get("stage") == "wiki", f"Q4 has a source page: stage wiki (got {work and work.get('stage')})")
    u = made("queue_stage")
    con = sqlite3.connect(u.path)
    with con:
        for n, key in ((5, "Q4"), (3, "Q2")):
            for i in range(n):
                add_call(con, "2026-12-05", f"m{i % 2}", hits=(key,))
    con.close()
    added = usage.queue_top(wiki, 1, u)
    check([e["openalex"] for e in added] == ["Q2"], f"Q2 only is added: Q4 at stage wiki skipped (got {[e['openalex'] for e in added]})")


def test_queue_top_from_served() -> None:
    wiki = queue_wiki("qf")
    u = made("queue_from")
    con = sqlite3.connect(u.path)
    with con:
        for served, n, key in (("a", 3, "Q2"), ("b", 5, "Q3")):
            for i in range(n):
                add_call(con, "2026-12-05", f"m{i % 2}", wiki=served, hits=(key,))
    con.close()
    added = usage.queue_top(wiki, 1, u, served="a")
    check([e["openalex"] for e in added] == ["Q2"], f"served a: Q2 is added (got {[e['openalex'] for e in added]})")
    added = usage.queue_top(wiki, 1, u, served="")
    check([e["openalex"] for e in added] == ["Q3"], f"every served wiki: Q3 is added (got {[e['openalex'] for e in added]})")


def test_cli_bad_from() -> None:
    home = T / "from_home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("LITWIK_")}
    env |= {"LITWIK_HOME": str(home), "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}
    done = subprocess.run([sys.executable, "-m", "litwik", "usage", "--queue", "1", "--from", "a b"], env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    check(done.returncode == 2 and "--from is a served wiki name" in done.stderr,
          f"--from 'a b' exits 2 with its message (got {done.returncode} {done.stderr[-300:]!r})")


def test_cli_no_file() -> None:
    home = T / "empty_home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("LITWIK_")}
    env |= {"LITWIK_HOME": str(home), "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}
    done = subprocess.run([sys.executable, "-m", "litwik", "usage"], env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=120)
    check(done.returncode == 0 and done.stdout == "no usage recorded yet (~/.litwik/usage.sqlite)\n",
          f"`litwik usage` with no file: exit 0, no usage recorded yet (got {done.returncode} {done.stdout!r} {done.stderr[-300:]!r})")
    check(not (home / "usage.sqlite").exists(), "and it makes no file")
    plain = {k: v for k, v in env.items() if k != "LITWIK_HOME"} | {"HOME": str(home), "USERPROFILE": str(home)}
    for args in ([], ["--json"]):
        done = subprocess.run([sys.executable, "-m", "litwik", "usage", *args], env=plain, capture_output=True, text=True,
                              encoding="utf-8", timeout=120)
        check(done.returncode == 0 and done.stdout == "no usage recorded yet (~/.litwik/usage.sqlite)\n",
              f"`litwik usage {' '.join(args)}` at the default home prints the exact line (got {done.returncode} {done.stdout!r})")
    done = subprocess.run([sys.executable, "-m", "litwik", "usage", "--queue", "0"], env=env, capture_output=True,
                          text=True, encoding="utf-8", timeout=120)
    check(done.returncode == 2 and "--queue needs a number from 1" in done.stderr, f"--queue 0 exits 2 (got {done.returncode})")
    for args, says in ((["--day", "2026-02-30"], "--day is a date YYYY-MM-DD"),
                       (["--top", "101"], "--top needs a number from 1 to 100")):
        done = subprocess.run([sys.executable, "-m", "litwik", "usage", *args], env=env, capture_output=True,
                              text=True, encoding="utf-8", timeout=120)
        check(done.returncode == 2 and says in done.stderr, f"{' '.join(args)} exits 2 with its message (got {done.returncode} {done.stderr!r})")


def test_cli_prints_day() -> None:
    u = made("cli_home")
    con = sqlite3.connect(u.path)
    with con:
        add_call(con, "2026-12-05", "alpaca", ms=180, hits=("W2041",))
        add_call(con, "2026-12-05", "potoroo", ms=180, status=500, hits=("W2041",))
    con.close()
    env = {k: v for k, v in os.environ.items() if not k.startswith("LITWIK_")}
    env |= {"LITWIK_HOME": str(u.path.parent), "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}
    done = subprocess.run([sys.executable, "-m", "litwik", "usage", "--day", "2026-12-05"], env=env, capture_output=True,
                          text=True, encoding="utf-8", timeout=120)
    lines = done.stdout.splitlines()
    check(done.returncode == 0 and lines[:2] == ["litwik usage · 2026-12-05", "requests 2 · members 2 · median 180 ms · errors 1"],
          f"the day's header (got {lines[:2]})")
    check("  12:03 alpaca search_works {\"query\": \"q alpaca\"}" in lines, "one line per call")
    check("  W2041 · 2 hits · 2 members · scope · Title W2041" in lines, f"the most requested works (got {lines[-2:]})")
    done = subprocess.run([sys.executable, "-m", "litwik", "usage", "--day", "2026-12-01", "--json"], env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    got = json.loads(done.stdout) if done.returncode == 0 else {}
    check(got.get("day", {}).get("median_ms", 0) is None and got.get("top_works", [{}])[0].get("openalex") == "W2041",
          "--json gives the day and the most requested works")


def fulltext_wiki(name: str, extra: tuple = ()) -> config.Wiki:
    """queue_wiki with I1's source page written: I1 is at stage wiki, and Q1, Q2, Q3 (and `extra`) are the scope works."""
    wiki = queue_wiki(name, extra)
    sources = wiki.root / "wiki" / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    (sources / "ingested-2019.md").write_text("---\ntype: source\ntitle: In the wiki\nopenalex: I1\ndoi: 10.9/i1\n---\n\nBody.\n",
                                              encoding="utf-8")
    return wiki


def set_rows(wiki: config.Wiki, sql: str, rows: list[tuple]) -> None:
    db = sqlite3.connect(wiki.db_path)
    with db:
        db.executemany(sql, rows)
    db.close()


@contextlib.contextmanager
def litwik_home(path: Path):
    """LITWIK_HOME set to `path` while inside: the default usage file is <path>/usage.sqlite."""
    before = os.environ["LITWIK_HOME"]
    os.environ["LITWIK_HOME"] = str(path)
    try:
        yield
    finally:
        os.environ["LITWIK_HOME"] = before


def home_with_hits(name: str, hits: list[tuple[str, int, str]]) -> Path:
    """A LITWIK_HOME whose usage file holds `n` calls hitting each work, each call to the served wiki given."""
    home = T / "homes" / name
    home.mkdir(parents=True)
    con = sqlite3.connect(home / "usage.sqlite")
    con.executescript(usage.SCHEMA)
    with con:
        for key, n, served in hits:
            for i in range(n):
                add_call(con, "2026-12-05", f"m{i % 2}", wiki=served, hits=(key,))
    con.close()
    return home


def fulltext_listing(wiki: config.Wiki, home: Path, **kw) -> dict:
    from litwik.works import Works
    with litwik_home(home):
        return Works(wiki).listing(pdf="fulltext", **kw)


def test_fulltext_lists_scope_only() -> None:
    wiki = fulltext_wiki("ft_scope")
    got = fulltext_listing(wiki, T / "homes" / "none_scope")
    ids = [w["id"] for w in got["items"]]
    check("I1" not in ids and {"Q1", "Q2", "Q3"} <= set(ids), f"scope works only: I1 left out (got {ids})")
    check(all(isinstance(w.get("fulltext", {}).get("links"), dict) and isinstance(w["fulltext"].get("requests"), int)
              for w in got["items"]) and got["items"], "each item has fulltext.links and fulltext.requests")


def test_fulltext_order() -> None:
    wiki = fulltext_wiki("ft_order")
    set_rows(wiki, "UPDATE candidates SET cited_by = ? WHERE openalex = ?", [(100, "Q1"), (5, "Q2"), (5, "Q3")])
    home = home_with_hits("order", [("Q2", 3, "ac"), ("Q3", 1, "ac")])
    got = fulltext_listing(wiki, home)
    ids = [w["id"] for w in got["items"]]
    check(ids == ["Q2", "Q3", "Q1"], f"most requested first, then most cited (got {ids})")
    check(got["ranked_by"] == "requests", f"ranked_by requests (got {got['ranked_by']})")
    cited = fulltext_listing(wiki, home, sort="cited")
    check([w["id"] for w in cited["items"]][:1] == ["Q1"] and cited["ranked_by"] == "cited",
          f"sort=cited: Q1 first (got {[w['id'] for w in cited['items']]})")


def test_no_usage_file_orders_by_cited() -> None:
    wiki = fulltext_wiki("ft_nofile")
    set_rows(wiki, "UPDATE candidates SET cited_by = ? WHERE openalex = ?", [(10, "Q1"), (30, "Q2"), (20, "Q3")])
    home = T / "homes" / "nofile"
    got = fulltext_listing(wiki, home)
    ids = [w["id"] for w in got["items"]]
    check(ids == ["Q2", "Q3", "Q1"], f"no usage file: most cited first (got {ids})")
    check(all(w["fulltext"]["requests"] == 0 for w in got["items"]), "every requests == 0")
    check(not (home / "usage.sqlite").exists(), "and no usage file is made")


def test_requests_follow_duplicate() -> None:
    wiki = fulltext_wiki("ft_dup", (("D2", "10.9/d2", "Preprint of Q3", 2022, "include", None, "Q3"),))
    home = home_with_hits("dup", [("D2", 4, "ac")])
    got = fulltext_listing(wiki, home)
    by = {w["id"]: w for w in got["items"]}
    check("Q3" in by and by["Q3"]["fulltext"]["requests"] == 4, f"Q3 requests == 4 (got {by.get('Q3', {}).get('fulltext')})")
    check([w["id"] for w in got["items"]][:1] == ["Q3"], f"Q3 first (got {[w['id'] for w in got['items']]})")


def test_requests_from_served() -> None:
    wiki = fulltext_wiki("ft_served")
    with wiki.config_path.open("a", encoding="utf-8") as f:
        f.write('\n[runs]\nqueue_requested_from = "b"\n')
    home = home_with_hits("served", [("Q2", 3, "a"), ("Q3", 2, "b")])
    by = {w["id"]: w["fulltext"]["requests"] for w in fulltext_listing(wiki, home)["items"]}
    check(by.get("Q3", 0) > 0 and by.get("Q2") == 0, f"only requests to served wiki b count (got {by})")


def test_requests_not_truncated() -> None:
    wiki = fulltext_wiki("ft_many")
    home = home_with_hits("many", [*((f"X{i}", 10, "ac") for i in range(6)), ("Q3", 1, "ac")])
    by = {w["id"]: w["fulltext"]["requests"] for w in fulltext_listing(wiki, home)["items"]}
    check(by.get("Q3") == 1, f"Q3 requests == 1 behind six other works (got {by})")


def test_pmcid_normalized() -> None:
    wiki = fulltext_wiki("ft_pmcid")
    set_rows(wiki, "UPDATE candidates SET pmcid = ? WHERE openalex = ?", [("pmc123", "Q2"), ("../x", "Q3")])
    by = {w["id"]: w["fulltext"]["links"] for w in fulltext_listing(wiki, T / "homes" / "none_pmcid")["items"]}
    q2, q3 = by.get("Q2", {}), by.get("Q3", {})
    check(q2.get("pmc", "").endswith("/PMC123/"), f"Q2 pmc link ends /PMC123/ (got {q2})")
    check(q2.get("europe_pmc") == "https://europepmc.org/articles/PMC123?pdf=render", f"Q2 europe_pmc link (got {q2})")
    check("Q3" in by and "pmc" not in q3 and "europe_pmc" not in q3, f"Q3 has no pmc and no europe_pmc link (got {q3})")


def test_other_listings_skip_usage() -> None:
    wiki = fulltext_wiki("ft_skip")
    home = T / "homes" / "folder"
    (home / "usage.sqlite").mkdir(parents=True)
    from litwik.works import Works
    with litwik_home(home):
        plain = Works(wiki).listing()
        check(len(plain["items"]) == 4, f"listing() returns items with a folder for the usage file (got {len(plain['items'])})")
        try:
            Works(wiki).listing(pdf="fulltext")
            check(False, "listing(pdf='fulltext') raises sqlite3.Error")
        except sqlite3.Error:
            check(True, "listing(pdf='fulltext') raises sqlite3.Error")


for test in (test_record_round_trip, test_trimmed_keeps_ids_only, test_hits_rule, test_record_never_raises, test_default_file,
             test_day_summary, test_top_works_order, test_queue_top_skips_queued, test_queue_top_leaves_skipped,
             test_queue_top_skips_stage_ingested, test_queue_top_from_served, test_cli_bad_from, test_cli_no_file,
             test_cli_prints_day, test_fulltext_lists_scope_only, test_fulltext_order, test_no_usage_file_orders_by_cited,
             test_requests_follow_duplicate, test_requests_from_served, test_requests_not_truncated, test_pmcid_normalized,
             test_other_listings_skip_usage):
    try:
        test()
    except Exception as exc:  # a test that raises is a failed check, and the others still run
        check(False, f"{test.__name__} raised {type(exc).__name__}: {exc}")

failed = [what for ok, what in RESULTS if not ok]
print(f"{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed")
sys.exit(1 if failed else 0)

"""The lab server's usage log: every member tool call that `litwik serve` answers, in ~/.litwik/usage.sqlite.

Standard library only. Only the published server (`litwik serve`, `create_app(..., published=...)`) writes this file;
`litwik service` writes none. Schema, made with CREATE TABLE IF NOT EXISTS each time the file is opened to write:

    CREATE TABLE IF NOT EXISTS calls (
      id INTEGER PRIMARY KEY,
      at TEXT NOT NULL,         -- local time, ISO 8601 with offset, seconds
      day TEXT NOT NULL,        -- local date YYYY-MM-DD
      member TEXT NOT NULL,
      wiki TEXT NOT NULL,
      release TEXT NOT NULL,
      via TEXT NOT NULL,        -- 'api' or 'mcp'
      tool TEXT NOT NULL,
      arguments TEXT NOT NULL,  -- JSON object, as sent
      status INTEGER NOT NULL,  -- 200 answered; 400 bad arguments; 503 card full; 500 any other error
      ms INTEGER NOT NULL,
      results TEXT NOT NULL     -- JSON list from trimmed()
    );
    CREATE TABLE IF NOT EXISTS hits (
      call INTEGER NOT NULL REFERENCES calls(id),
      openalex TEXT NOT NULL,
      title TEXT NOT NULL,
      stage TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS calls_day ON calls(day);
    CREATE INDEX IF NOT EXISTS hits_openalex ON hits(openalex);

A hit (hits_of) is a work that search_works, get_work or similar_works returned at stage `scope` or `fulltext`.

`litwik usage` (main) prints a day's calls and the works members asked for most; `--queue N` adds the most requested
works that are not yet in the active wiki to its ingest queue (queue_top, through runs.queue_add), and `--from NAME`
counts only the requests to one served wiki. Usage.dashboard is
what the published server's GET /api/wikis/<wiki>/usage answers (service.py) and the app's Lab servers tab shows.

The dashboard reads neither `arguments` nor `results`. The `results` column has no reader in litwik: it is kept for
audits with `sqlite3`.

Failure model: a row is written once and never updated or deleted. Usage.record is the only writer; a failed write
prints one line `litwik usage: not logged: <reason>` to stderr and does not raise, so the member's call still answers
as it would have. Readers open the file read-only (`file:<path>?mode=ro`): a missing file reads as no rows.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import sqlite3
import statistics
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

from . import config, runs

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,
  day TEXT NOT NULL,
  member TEXT NOT NULL,
  wiki TEXT NOT NULL,
  release TEXT NOT NULL,
  via TEXT NOT NULL,
  tool TEXT NOT NULL,
  arguments TEXT NOT NULL,
  status INTEGER NOT NULL,
  ms INTEGER NOT NULL,
  results TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hits (
  call INTEGER NOT NULL REFERENCES calls(id),
  openalex TEXT NOT NULL,
  title TEXT NOT NULL,
  stage TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS calls_day ON calls(day);
CREATE INDEX IF NOT EXISTS hits_openalex ON hits(openalex);
"""

DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
ARGUMENTS_SHOWN = 120  # characters of a call's stored arguments that `litwik usage` prints
QUEUE_READ = 200  # most-requested works queue_top and dashboard read
DASHBOARD_TOOLS = 5  # top tools the dashboard shows
DASHBOARD_WORKS = 10  # most wanted works not yet in the wiki the dashboard shows
TEXT_KEYS = ("id", "pid", "citekey", "title", "stage")
HIT_TOOLS = ("search_works", "get_work", "similar_works")
HIT_STAGES = ("scope", "fulltext")


def default_file() -> Path:
    return config.home() / "usage.sqlite"


def trimmed(result: object) -> list[dict]:
    """The items of a tool's result, each with only its ids, title, stage and score: no text of a work is kept."""
    if isinstance(result, list):
        items = result
    elif isinstance(result, dict) and isinstance(result.get("items"), list):
        items = result["items"]
    elif isinstance(result, dict) and isinstance(result.get("results"), list):
        items = result["results"]
    elif isinstance(result, dict) and isinstance(result.get("passages"), list):
        items = result["passages"]
    elif isinstance(result, dict) and "error" not in result:
        items = [result]
    else:
        items = []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        kept = {key: item[key] for key in TEXT_KEYS if isinstance(item.get(key), str)}
        score = item.get("score")
        # (a bool is an int to Python, but not a score)
        if (isinstance(score, int) and not isinstance(score, bool)) or (isinstance(score, float) and math.isfinite(score)):
            kept["score"] = round(score, 4)
        out.append(kept)
    return out


def hits_of(tool: str, result: object) -> list[dict]:
    """The works a call found in the wiki: items of search_works, get_work or similar_works at stage scope or fulltext."""
    if tool not in HIT_TOOLS:
        return []
    hits, seen = [], set()
    for item in trimmed(result):
        if item.get("stage") in HIT_STAGES and "id" in item and item["id"] not in seen:
            seen.add(item["id"])
            hits.append({"openalex": item["id"], "title": item.get("title") or "", "stage": item["stage"]})
    return hits


class Usage:
    """The usage file. record() is its only writer; each call opens its own connection (calls come from many threads)."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else default_file()

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            # made 0600: the file holds what members asked (another thread may make it first)
            with contextlib.suppress(FileExistsError):
                os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        con = sqlite3.connect(self.path, timeout=10)
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)
        except Exception:
            con.close()
            raise
        return con

    def record(self, *, member: str, wiki: str, release: str, via: str, tool: str, arguments: dict, status: int,
               ms: int, result: object) -> None:
        try:
            now = datetime.now().astimezone()
            row = (now.isoformat(timespec="seconds"), now.date().isoformat(), member, wiki, release, via, tool,
                   json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str), int(status), int(ms),
                   json.dumps(trimmed(result), ensure_ascii=False))
            hits = hits_of(tool, result)
            con = self._open()
            try:
                with con:
                    call = con.execute("INSERT INTO calls (at, day, member, wiki, release, via, tool, arguments, status,"
                                       " ms, results) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row).lastrowid
                    con.executemany("INSERT INTO hits (call, openalex, title, stage) VALUES (?, ?, ?, ?)",
                                    [(call, h["openalex"], h["title"], h["stage"]) for h in hits])
            finally:
                con.close()
        except Exception as exc:
            try:  # stderr itself may be closed or broken: record still never raises
                reason = " ".join(str(exc).split()) or type(exc).__name__
                print(f"litwik usage: not logged: {reason}", file=sys.stderr, flush=True)
            except Exception:
                pass
        return None

    @contextlib.contextmanager
    def _read(self):
        """The file opened read-only, or None when there is no file (no rows). A path that is not a usage file (a
        folder, a database without the calls table) raises sqlite3.Error: it is not read as no activity."""
        if not self.path.exists():
            yield None
            return
        con = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
        try:
            if con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'calls'").fetchone() is None:
                raise sqlite3.OperationalError(f"{self.path} has no calls table: it is not a usage file")
            yield con
        finally:
            con.close()

    def day(self, day: str) -> dict:
        """One day's calls (local date YYYY-MM-DD): counts by member and tool, errors (status not 200), median time,
        and each call in order with its stored arguments."""
        if not isinstance(day, str) or not DAY.fullmatch(day):
            raise ValueError(f"a day is a date YYYY-MM-DD, not {day!r}")
        date.fromisoformat(day)  # (raises ValueError for a date that is not one, such as 2026-02-30)
        with self._read() as con:
            rows = [] if con is None else con.execute(
                "SELECT at, member, tool, arguments, status, ms FROM calls WHERE day = ? ORDER BY id", (day,)).fetchall()
        members: dict[str, int] = {}
        tools: dict[str, int] = {}
        for _, member, tool, *_rest in rows:
            members[member] = members.get(member, 0) + 1
            tools[tool] = tools.get(tool, 0) + 1
        def by_count(counts: dict[str, int]) -> dict[str, int]:
            return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
        return {"day": day, "requests": len(rows), "members": by_count(members), "tools": by_count(tools),
                "errors": sum(1 for row in rows if row[4] != 200),
                "median_ms": statistics.median(row[5] for row in rows) if rows else None,
                "calls": [{"at": at, "member": member, "tool": tool, "arguments": arguments}
                          for at, member, tool, arguments, _, _ in rows]}

    def top_works(self, n: int, wiki: str = "") -> list[dict]:
        """The works the most calls returned at scope or fulltext (all days), at most n: each with the title and stage
        of its latest hit, the number of calls (hits) and of distinct members. Whether a work is still not ingested is
        for the caller to check."""
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise ValueError(f"n is a number from 1, not {n!r}")
        where, params = ("WHERE c.wiki = ?", [wiki]) if wiki else ("", [])
        with self._read() as con:
            if con is None:
                return []
            rows = con.execute(
                "SELECT h.openalex, count(DISTINCT h.call) AS hits, count(DISTINCT c.member) AS members, max(c.id) AS last"
                f" FROM hits h JOIN calls c ON c.id = h.call {where} GROUP BY h.openalex"
                " ORDER BY hits DESC, members DESC, h.openalex LIMIT ?", [*params, n]).fetchall()
            out = []
            for openalex, hits, members, last in rows:
                title, stage = con.execute("SELECT title, stage FROM hits WHERE call = ? AND openalex = ? LIMIT 1",
                                           (last, openalex)).fetchone()
                out.append({"openalex": openalex, "title": title, "stage": stage, "hits": hits, "members": members})
        return out

    def requests(self, wiki: str = "") -> dict[str, int]:
        """Every work any call returned at scope or fulltext (all days), with its number of calls (hits, as top_works
        counts them); only the calls to the served wiki `wiki` when it is given. No file: {}."""
        where, params = ("WHERE c.wiki = ?", [wiki]) if wiki else ("", [])
        with self._read() as con:
            if con is None:
                return {}
            return dict(con.execute("SELECT h.openalex, count(DISTINCT h.call) FROM hits h JOIN calls c ON c.id = h.call"
                                    f" {where} GROUP BY h.openalex", params).fetchall())

    def dashboard(self, wiki: str, ingested: Callable[[str], bool], days: int = 14) -> dict:
        """The Lab servers tab's usage block for one wiki: requests per local day (the last `days`, oldest first, zero
        days included), all-time requests and distinct members, the top tools, the most requested works that
        `ingested(id)` says are not yet in the wiki (the first 10 of top_works(200, wiki)), and every member by
        requests. Reads no `arguments` and no `results`: counts, tool and member names, ids, titles and stages only."""
        if isinstance(days, bool) or not isinstance(days, int) or days < 1:
            raise ValueError(f"days is a number from 1, not {days!r}")
        today = date.today()
        shown = [(today - timedelta(days=back)).isoformat() for back in range(days - 1, -1, -1)]
        per_day: dict[str, int] = {}
        requests, members, tools, leaderboard = 0, 0, [], []
        with self._read() as con:
            if con is not None:
                per_day = dict(con.execute("SELECT day, count(*) FROM calls WHERE wiki = ? AND day >= ? GROUP BY day",
                                           (wiki, shown[0])).fetchall())
                requests, members = con.execute("SELECT count(*), count(DISTINCT member) FROM calls WHERE wiki = ?",
                                                (wiki,)).fetchone()
                tools = [{"tool": tool, "calls": calls} for tool, calls in con.execute(
                    "SELECT tool, count(*) AS calls FROM calls WHERE wiki = ? GROUP BY tool ORDER BY calls DESC, tool"
                    " LIMIT ?", (wiki, DASHBOARD_TOOLS))]
                leaderboard = [{"member": member, "requests": n} for member, n in con.execute(
                    "SELECT member, count(*) AS n FROM calls WHERE wiki = ? GROUP BY member ORDER BY n DESC, member",
                    (wiki,))]
        works = []
        for w in self.top_works(QUEUE_READ, wiki):
            if len(works) >= DASHBOARD_WORKS:
                break
            if not ingested(w["openalex"]):
                works.append({"id": w["openalex"], "title": w["title"], "stage": w["stage"], "hits": w["hits"],
                              "members": w["members"]})
        return {"days": [{"day": day, "requests": per_day.get(day, 0)} for day in shown], "requests": requests,
                "members": members, "tools": tools, "works": works, "leaderboard": leaderboard}


def queue_top(wiki: config.Wiki, n: int, usage: Usage | None = None, served: str = "") -> list[dict]:
    """Add up to n of the most requested works (on the server wiki `served`; empty = every server wiki) to the wiki's
    ingest queue, skipping those already queued, passed over by a person (runs.queue_skip), in the wiki (runs.in_wiki, or
    the stage search or wiki), removed from it and not included again, or not among its candidates. Returns the added events. A file that cannot be read or written (RunsError 500) raises, and the
    adds already made stay."""
    added: list[dict] = []
    if n < 1:
        return added
    top = (usage or Usage()).top_works(QUEUE_READ, served)
    works, skipped = None, set()
    if top:
        from .works import Works  # (works imports common, which reads the active wiki)

        works, skipped = Works(wiki), runs.skipped(wiki)
    for work in top:
        if len(added) >= n:
            break
        try:
            canonical = runs.resolve(wiki, work["openalex"])["openalex"]
            queued = runs.queue(wiki)
            unread = [p for p in queued["problems"] if p.startswith("queue.jsonl cannot be read")]
            if unread:
                raise runs.RunsError(unread[0], 500)
            if canonical in skipped or canonical in {item["openalex"] for item in queued["items"]}:
                continue
            known = works.get(canonical)
            if known is not None and known.get("stage") in ("search", "wiki"):  # in the wiki (as the usage route's ingested)
                continue
            added.append(runs.queue_add(wiki, work["openalex"], note=f"requested {work['hits']} times by "
                                                                       f"{work['members']} members on the lab server"))
        except runs.RunsError as exc:
            if exc.status not in (400, 404, 409):
                raise
    return added


def _shown(counts: dict[str, int]) -> str:
    return ", ".join(f"{name} {count}" for name, count in counts.items()) or "–"


SERVED_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")  # a served wiki's name, as `--from` takes it
NO_USAGE = "no usage recorded yet (~/.litwik/usage.sqlite)"


def _whole(value: str, low: int, high: int | None) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= low and (high is None or number <= high) else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik usage", description=(
        "The lab server's use: a day's calls, and the works members asked for most at scope or fulltext. "
        "--queue N adds the most requested works not yet in the wiki to its ingest queue "
        "(`litwik --wiki W usage --queue N`)."))
    parser.add_argument("--day", default=date.today().isoformat(), help="the day, YYYY-MM-DD (default: today)")
    parser.add_argument("--top", default="10", help="how many of the most requested works to show (1 to 100; default 10)")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--queue", metavar="N", help="queue the N most requested works not yet in the active wiki")
    parser.add_argument("--from", dest="served", metavar="NAME",
                        help="with --queue: count only the requests to this served wiki (its name as the server lists it)")
    args = parser.parse_args(argv)
    u = Usage()
    if args.queue is not None:
        count = _whole(args.queue, 1, None)
        if count is None:
            print("--queue needs a number from 1", file=sys.stderr)
            return 2
        if args.served is not None and not SERVED_NAME.fullmatch(args.served):
            print("--from is a served wiki name", file=sys.stderr)
            return 2
        if not u.path.exists():
            print("[]" if args.json else NO_USAGE)
            return 0
        from .common import WIKI

        try:
            added = queue_top(WIKI, count, u, served=args.served or "")
        except runs.RunsError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(added, ensure_ascii=False, indent=2))
        for event in [] if args.json else added:
            print(f"queued {event['openalex']} · {event['note']} · {event['title']}")
        return 0
    top = _whole(args.top, 1, 100)
    if top is None:
        print("--top needs a number from 1 to 100", file=sys.stderr)
        return 2
    try:
        day = u.day(args.day)
    except ValueError:
        print("--day is a date YYYY-MM-DD", file=sys.stderr)
        return 2
    if not u.path.exists():
        print(NO_USAGE)
        return 0
    works = u.top_works(top)
    if args.json:
        print(json.dumps({"day": day, "top_works": works}, ensure_ascii=False, indent=2))
        return 0
    median = "–" if day["median_ms"] is None else f"{round(day['median_ms'])} ms"
    print(f"litwik usage · {day['day']}")
    print(f"requests {day['requests']} · members {len(day['members'])} · median {median} · errors {day['errors']}")
    print(f"by member: {_shown(day['members'])}")
    print(f"by tool: {_shown(day['tools'])}")
    print("calls:")
    for call in day["calls"]:
        print(f"  {call['at'][11:16]} {call['member']} {call['tool']} {call['arguments'][:ARGUMENTS_SHOWN]}")
    print("most requested at scope or fulltext (all days):")
    for work in works:
        print(f"  {work['openalex']} · {work['hits']} hits · {work['members']} members · {work['stage']} · {work['title']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

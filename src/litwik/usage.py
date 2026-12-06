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

The `results` column has no reader in litwik: it is kept for audits with `sqlite3`.

Failure model: a row is written once and never updated or deleted. Usage.record is the only writer; a failed write
prints one line `litwik usage: not logged: <reason>` to stderr and does not raise, so the member's call still answers
as it would have. Readers open the file read-only (`file:<path>?mode=ro`): a missing file reads as no rows.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from . import config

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


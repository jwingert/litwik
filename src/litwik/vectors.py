"""Embedding vectors: kept on disk, searched in memory by their signs, scored exactly from disk.

A vector is stored twice beside the row it belongs to: its sign bits (128 bytes for 1024 dimensions) in
`<space>_codes`, and the vector itself in half precision (2 KB) in `<space>_vecs`. A search compares the query's signs
with every stored one in memory (Hamming distance), keeps the nearest few thousand, and scores those exactly with the
vectors read from disk.

Why not sqlite-vec's own search: it compares the query with every full vector. Measured 2026-11-23 on this machine at
400,674 vectors of 1024 dimensions: 1,080 ms a query; this way about 40 ms (23 ms for the comparison of signs, 16 ms to
read and score 1,600 vectors), with 51 MB of memory for the signs. On the AC wiki's passages the nearest 1,600 by sign
hold 99.7% of the exact top 50. The signs are read once per process and again when the stored vectors change.

A space is a name for one kind of row: "passage" (the papers' passages) and "paperdoc" (the paper index, paperindex.py).
Row ids are the ids of the rows the vectors belong to.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterable
from pathlib import Path

import numpy as np

RESCORE = 2000  # how many of the nearest by sign are scored exactly
EXACT = 4000    # with no more rows than this to choose from, all of them are


def ddl(space: str) -> str:
    return (f"CREATE TABLE IF NOT EXISTS {space}_codes (id INTEGER PRIMARY KEY, code BLOB);\n"
            f"CREATE TABLE IF NOT EXISTS {space}_vecs (id INTEGER PRIMARY KEY, vec BLOB);\n")


def exists(conn: sqlite3.Connection, space: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (f"{space}_codes",)).fetchone() is not None


def stamp(conn: sqlite3.Connection, space: str) -> None:
    """Mark the space as changed, so that processes holding its signs read them again."""
    conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (f"vectors:{space}", str(time.time_ns())))


def _signs(vecs: np.ndarray) -> np.ndarray:
    return np.packbits(vecs > 0, axis=-1)


def put(conn: sqlite3.Connection, space: str, ids: Iterable[int], vecs: np.ndarray) -> None:
    """Store vectors (one row each) under these row ids. They are normalised here: a model's own normalising is only as
    exact as its half precision, and similarities are compared to the third decimal."""
    vecs = np.asarray(vecs, dtype="float32")
    vecs = vecs / np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-9)
    codes, half = _signs(vecs), vecs.astype("float16")
    rows = list(zip(ids, codes, half))
    conn.executemany(f"INSERT OR REPLACE INTO {space}_codes VALUES (?, ?)", ((int(i), c.tobytes()) for i, c, _ in rows))
    conn.executemany(f"INSERT OR REPLACE INTO {space}_vecs VALUES (?, ?)", ((int(i), v.tobytes()) for i, _, v in rows))
    stamp(conn, space)


def drop(conn: sqlite3.Connection, space: str, ids: Iterable[int]) -> None:
    ids = [(int(i),) for i in ids]
    if ids and exists(conn, space):
        conn.executemany(f"DELETE FROM {space}_codes WHERE id = ?", ids)
        conn.executemany(f"DELETE FROM {space}_vecs WHERE id = ?", ids)
        stamp(conn, space)


class Signs:
    """The sign bits of a space's vectors, in memory: `ids` (ascending) and one row of 64-bit words each."""

    def __init__(self, ids: np.ndarray, words: np.ndarray):
        self.ids, self.words = ids, words

    def __len__(self) -> int:
        return len(self.ids)

    def positions(self, ids: Iterable[int]) -> np.ndarray:
        """Where these row ids are, those that have a vector."""
        wanted = np.unique(np.fromiter((int(i) for i in ids), dtype=np.int64))
        at = np.searchsorted(self.ids, wanted)
        ok = at < len(self.ids)
        return at[ok][self.ids[at[ok]] == wanted[ok]]

    def ranges(self, spans: Iterable[tuple[int, int]]) -> np.ndarray:
        """Positions of every id in these (first, last) spans of ids."""
        parts = [np.arange(np.searchsorted(self.ids, a, "left"), np.searchsorted(self.ids, b, "right")) for a, b in spans]
        return np.concatenate(parts) if parts else np.zeros(0, dtype=np.int64)

    def nearest(self, query: np.ndarray, n: int, at: np.ndarray | None = None) -> np.ndarray:
        """Positions of the n vectors whose signs differ least from the query's (in no order), among `at` if given."""
        words = self.words if at is None else self.words[at]
        if n >= len(words):
            return np.arange(len(words)) if at is None else at
        q = np.frombuffer(_signs(np.asarray(query, dtype="float32")).tobytes(), dtype=np.uint64)
        distance = np.empty(len(words), dtype=np.uint16)
        for a in range(0, len(words), 8192):  # in pieces that stay in the processor's cache
            distance[a:a + 8192] = np.bitwise_count(words[a:a + 8192] ^ q).sum(1, dtype=np.uint16)
        near = np.argpartition(distance, n)[:n]
        return near if at is None else at[near]


_LOCK = threading.Lock()
_SIGNS: dict[tuple[str, str], tuple[str, Signs]] = {}


def signs(conn: sqlite3.Connection, space: str) -> Signs:
    """The space's signs, read once per process and again after the stored vectors change."""
    where = (str(conn.execute("PRAGMA database_list").fetchone()[2]), space)
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (f"vectors:{space}",)).fetchone()
    now = row[0] if row else ""
    with _LOCK:
        held = _SIGNS.get(where)
        if held is None or held[0] != now:
            rows = conn.execute(f"SELECT id, code FROM {space}_codes ORDER BY id").fetchall()
            ids = np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))
            width = len(rows[0][1]) if rows else 8
            words = np.frombuffer(b"".join(r[1] for r in rows), dtype=np.uint64).reshape(len(rows), max(width // 8, 1))
            held = _SIGNS[where] = (now, Signs(ids, words))
        return held[1]


def forget(path: Path | str | None = None) -> None:
    """Let go of the signs held for a database (or all of them)."""
    with _LOCK:
        for key in [k for k in _SIGNS if path is None or k[0] == str(path)]:
            del _SIGNS[key]


def score(conn: sqlite3.Connection, space: str, query: np.ndarray, ids: list[int]) -> list[tuple[int, float]]:
    """These rows with their exact similarity to the query (cosine, for normalised vectors), best first."""
    got: list[tuple[int, bytes]] = []
    for a in range(0, len(ids), 500):
        part = ids[a:a + 500]
        got += conn.execute(f"SELECT id, vec FROM {space}_vecs WHERE id IN ({','.join('?' * len(part))})", part).fetchall()
    if not got:
        return []
    q = np.asarray(query, dtype="float32")
    vecs = np.frombuffer(b"".join(v for _, v in got), dtype="float16").reshape(len(got), len(q)).astype("float32")
    sims = vecs @ q
    order = np.argsort(-sims, kind="stable")
    return [(int(got[i][0]), float(sims[i])) for i in order]


def nearest(conn: sqlite3.Connection, space: str, query: np.ndarray, n: int, at: np.ndarray | None = None,
            held: Signs | None = None, rescore: int = RESCORE) -> list[tuple[int, float]]:
    """The n rows most similar to the query: (id, similarity), best first. `at` limits the search to these positions of
    `held`, the signs they were looked up in (positions change when the stored vectors do)."""
    held = held if held is not None else signs(conn, space)
    among = len(held) if at is None else len(at)
    near = held.nearest(query, max(rescore, 4 * n) if among > EXACT else among, at)
    return score(conn, space, query, sorted(held.ids[near].tolist()))[:n]

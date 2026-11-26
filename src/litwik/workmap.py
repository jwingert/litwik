"""The map of the works in scope: each work a point, placed so that works with close titles and abstracts sit together.

Usage:
  litwik workmap            lay the works out again if any has no place yet, and say how many have one
  litwik workmap --again    lay them all out from nothing

What is laid out is the Library: every included work (one record per work) that has a title-and-abstract embedding
(the table cand_emb, the same vectors the Library ranks by). It is a map of the works in scope, whatever layer each
has reached (status.py). It is not a map of passages or of wiki pages.

The layout is UMAP (umap-learn) on cosine distance, kept in the table work_map as x and y between 0 and 1. A map
shows who is near whom; distances across it mean little, so a work's nearest works are always asked of the vectors
themselves (Works.similar), never read off the map.

A new layout starts from the last one: a work that had a place starts there, and a new work starts among the works
closest to it. The map therefore keeps its shape as works are added. `--again` forgets the last layout.
"""

from __future__ import annotations

import argparse
import sys

import numpy as np

from .common import connect
from .config import Wiki

DDL = "CREATE TABLE IF NOT EXISTS work_map (openalex TEXT PRIMARY KEY, x REAL, y REAL);"
KEPT = "c.decision = 'include' AND c.duplicate_of IS NULL"  # one record per included work, as works.py reads them
NEIGHBOURS = 15
MIN_DIST = 0.15
FEW = 5  # with fewer works than this there is nothing to lay out: they go on a line


def read(conn) -> dict[str, tuple[float, float]]:
    """Each placed work's x and y; nothing when no map has been made."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'work_map'").fetchone() is None:
        return {}
    return {r[0]: (r[1], r[2]) for r in conn.execute("SELECT openalex, x, y FROM work_map")}


def vectors(conn, model: str) -> tuple[list[str], np.ndarray]:
    """The works to place and their vectors, one row each, normalised."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"candidates", "cand_emb"} <= tables:
        return [], np.zeros((0, 0), dtype="float32")
    ids, vecs = [], []
    for key, blob in conn.execute(f"SELECT e.openalex, e.vec FROM cand_emb e JOIN candidates c ON c.openalex = e.openalex "
                                  f"WHERE e.model = ? AND {KEPT} ORDER BY e.openalex", (model,)):
        ids.append(key)
        vecs.append(np.frombuffer(blob, dtype="float32"))
    if not vecs:
        return [], np.zeros((0, 0), dtype="float32")
    m = np.vstack(vecs)
    return ids, m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)


def start(ids: list[str], matrix: np.ndarray, old: dict[str, tuple[float, float]]) -> np.ndarray | None:
    """Where each work starts: its last place, or for a new work the middle of the placed works closest to it.
    None when fewer than half the works had a place: the layout then starts from nothing."""
    had = np.array([i for i, key in enumerate(ids) if key in old], dtype=int)
    if len(had) < max(len(ids) / 2, FEW):
        return None
    init = np.zeros((len(ids), 2), dtype="float32")
    init[had] = np.array([old[ids[i]] for i in had], dtype="float32")
    new = np.array([i for i, key in enumerate(ids) if key not in old], dtype=int)
    if len(new):
        near = np.argsort(-(matrix[new] @ matrix[had].T), axis=1)[:, :FEW]
        rng = np.random.default_rng(0)
        init[new] = init[had][near].mean(axis=1) + rng.normal(0, 0.005, (len(new), 2))
    return init * 10  # UMAP's own starting layouts span about ten units


def layout(matrix: np.ndarray, init: np.ndarray | None = None) -> np.ndarray:
    """x and y for each row, between 0 and 1, the longer side filling the range."""
    n = len(matrix)
    if n < FEW:
        return np.column_stack([np.linspace(0.3, 0.7, n) if n > 1 else np.full(n, 0.5), np.full(n, 0.5)])
    import umap  # umap-learn; heavy to import (numba), so only when a layout is made

    reducer = umap.UMAP(n_neighbors=min(NEIGHBOURS, n - 1), min_dist=MIN_DIST, metric="cosine", random_state=0,
                        init="spectral" if init is None else init)
    y = reducer.fit_transform(matrix).astype("float64")
    y -= y.min(axis=0)
    return y / max(float(y.max()), 1e-9)


def make(wiki: Wiki, again: bool = False) -> dict:
    """Lay the works out if any has no place (or `again`), and store the layout. Says how many were placed and how
    many of them were new."""
    conn = connect(wiki.db_path)
    try:
        ids, matrix = vectors(conn, wiki.embed_model)
        old = {} if again else read(conn)
        new = [key for key in ids if key not in old]
        gone = [key for key in old if key not in set(ids)]
        if not ids or (not new and not again):
            if gone:  # works that left the scope leave the map; the others stay where they are
                conn.executemany("DELETE FROM work_map WHERE openalex = ?", ((key,) for key in gone))
                conn.commit()
            return {"works": len(ids), "new": 0, "made": False}
        xy = layout(matrix, start(ids, matrix, old))
        conn.executescript(DDL)
        with conn:
            conn.execute("DELETE FROM work_map")
            conn.executemany("INSERT INTO work_map VALUES (?, ?, ?)",
                             ((key, round(float(x), 5), round(float(y), 5)) for key, (x, y) in zip(ids, xy)))
        return {"works": len(ids), "new": len(new), "made": True}
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    from . import config

    parser = argparse.ArgumentParser(prog="litwik workmap", description=__doc__.split("\n\n")[0])
    parser.add_argument("--again", action="store_true", help="lay every work out from nothing")
    args = parser.parse_args(argv)
    done = make(config.active(), again=args.again)
    if not done["works"]:
        print("no work in scope has an embedding yet: nothing to lay out")
    elif done["made"]:
        print(f"laid out {done['works']:,} works ({done['new']:,} new)")
    else:
        print(f"{done['works']:,} works all have a place: nothing to do (--again lays them out from nothing)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

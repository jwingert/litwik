"""Hybrid retrieval over the knowledge base: BM25 + embeddings, fused by reciprocal rank, then reranked.

Usage:
  litwik search "locomotion suppresses tone responses in L2/3" [-k 8] [--paper CITEKEY]
      [--kind figure] [--no-rerank]

Every hit is a verbatim passage with its stable ID, paper, section, cited references
and figure links. Nothing is paraphrased here.
"""

from __future__ import annotations

import argparse
import re
import sys
import threading

# Imported here, by the thread that starts the process, before any worker thread exists. Opening the database
# imports sqlite_vec, which imports numpy; loading a model imports torch, which imports numpy too. When a tool
# thread and the warm-up thread ran those two imports at the same moment, numpy was left half-initialised and
# every later search in that process failed (RecursionError in numpy.__getattr__).
import numpy  # noqa: F401
import sqlite_vec  # noqa: F401

from .common import EMBED_MODEL, EMBED_MODELS, RERANK_MODEL, connect

RRF_K = 60
STOP = set("a an and are as at be by for from has have in is it its of on or that the this to was were with "
           "which what when where who how does did do not no than then there these those into about".split())


# One process can serve several wikis (service.py). Models are loaded once per model name and shared by the
# wikis that use them. Loading and GPU work each run one call at a time, so two threads never import the model
# libraries at once (see the note on the imports above).
_GPU = threading.Lock()
_LOADING = threading.Lock()
_MODELS: dict[tuple[str, str], object] = {}


def embedder(model: str | None = None):
    model = model or EMBED_MODEL
    with _LOADING:
        if ("embed", model) not in _MODELS:
            from sentence_transformers import SentenceTransformer
            _MODELS["embed", model] = SentenceTransformer(model, device="cuda")
        return _MODELS["embed", model]


def reranker(model: str | None = None):
    model = model or RERANK_MODEL
    with _LOADING:
        if ("rerank", model) not in _MODELS:
            import torch
            from sentence_transformers import CrossEncoder
            # Half precision: 3.4x faster than fp32 on the gold set (2.3 s -> 0.67 s for 50 passages) with the
            # same hit@1/5/10 (measured 2026-11-21). Passages are not truncated: max_length stays the model's.
            _MODELS["rerank", model] = CrossEncoder(model, device="cuda", model_kwargs={"torch_dtype": torch.float16})
        return _MODELS["rerank", model]


def embed_query(query: str, model: str = EMBED_MODEL):
    """The query's embedding, marked the way this model expects queries to be marked."""
    style = EMBED_MODELS[model][1]
    with _GPU:
        if "prompt_name" in style:
            return embedder(model).encode([query], prompt_name=style["prompt_name"], normalize_embeddings=True)[0]
        return embedder(model).encode([style["prefix"] + query], normalize_embeddings=True)[0]


def rerank_scores(pairs: list[tuple[str, str]], model: str = RERANK_MODEL, batch_size: int = 32):
    """Cross-encoder relevance (0-1) of each (query, passage) pair."""
    with _GPU:
        return reranker(model).predict(pairs, batch_size=batch_size)


def fts_query(query: str) -> str:
    terms = [t for t in re.findall(r"[A-Za-z0-9/+\-]+", query.lower()) if t not in STOP and len(t) > 1]
    return " OR ".join(f'"{t}"' for t in terms)


def filters(paper: list[str] | None, kind: list[str] | None, alias: str = "p") -> tuple[str, list]:
    sql, args = [], []
    if paper:
        sql.append(f"{alias}.citekey IN ({','.join('?' * len(paper))})")
        args += paper
    if kind:
        sql.append(f"{alias}.kind IN ({','.join('?' * len(kind))})")
        args += kind
    return (" AND " + " AND ".join(sql)) if sql else "", args


def bm25(conn, query: str, n: int, paper=None, kind=None) -> list[int]:
    q = fts_query(query)
    if not q:
        return []
    where, args = filters(paper, kind)
    rows = conn.execute(
        f"SELECT p.id FROM passages_fts f JOIN passages p ON p.id = f.rowid "
        f"WHERE passages_fts MATCH ?{where} ORDER BY bm25(passages_fts, 1.0, 0.3, 0.5) LIMIT ?",
        [q, *args, n]).fetchall()
    return [r[0] for r in rows]


def dense(conn, query: str, n: int, paper=None, kind=None, model: str = EMBED_MODEL) -> list[int]:
    if conn.execute("SELECT value FROM meta WHERE key = 'embed_model'").fetchone()[0] == "none":
        return []
    vec = embed_query(query, model).astype("float32").tobytes()
    where, args = filters(paper, kind)
    pool = n * 4 if (paper or kind) else n  # vec0 KNN runs before the filter, so over-fetch
    rows = conn.execute(
        f"SELECT p.id FROM (SELECT rowid, distance FROM passages_vec WHERE embedding MATCH ? AND k = ?) v "
        f"JOIN passages p ON p.id = v.rowid WHERE 1=1{where} ORDER BY v.distance LIMIT ?",
        [vec, pool, *args, n]).fetchall()
    return [r[0] for r in rows]


def hydrate(conn, ids: list[int]) -> list[dict]:
    out = []
    for rid in ids:
        r = conn.execute(
            "SELECT p.*, pa.cite, pa.title, pa.journal, pa.year, pa.doi FROM passages p "
            "JOIN papers pa ON pa.citekey = p.citekey WHERE p.id = ?", (rid,)).fetchone()
        anchor = r["pid"].split(".")[0]
        refs = conn.execute(
            "SELECT r.ref_id, r.doi, r.title, r.year, r.target FROM passage_refs x JOIN refs r "
            "ON r.citekey = x.citekey AND r.ref_id = x.ref_id WHERE x.pid = ?", (anchor,)).fetchall()
        figs = [f[0] for f in conn.execute("SELECT fig FROM passage_figs WHERE pid = ?", (anchor,))]
        out.append({
            "pid": r["pid"], "citekey": r["citekey"], "cite": r["cite"], "journal": r["journal"],
            "year": r["year"], "doi": r["doi"], "kind": r["kind"], "section": r["section"],
            "label": r["label"], "text": r["text"], "image": r["image"] or None,
            "figures_mentioned": figs,
            "cites": [{"ref": x["ref_id"], "doi": x["doi"], "title": x["title"], "year": x["year"],
                       "in_corpus": x["target"]} for x in refs],
        })
    return out


def search(query: str, k: int = 8, paper: list[str] | None = None, kind: list[str] | None = None,
           rerank: bool = True, pool: int = 50, conn=None, wiki=None) -> list[dict]:
    """`wiki` (a config.Wiki) names the wiki to search; without it, the wiki this process started on."""
    embed_model = wiki.embed_model if wiki else EMBED_MODEL
    rerank_model = wiki.rerank_model if wiki else RERANK_MODEL
    conn = conn or (connect(wiki.db_path) if wiki else connect())
    lists = [bm25(conn, query, pool, paper, kind), dense(conn, query, pool, paper, kind, embed_model)]
    scores: dict[int, float] = {}
    for ranked in lists:
        for rank, rid in enumerate(ranked):
            scores[rid] = scores.get(rid, 0.0) + 1.0 / (RRF_K + rank + 1)
    fused = sorted(scores, key=scores.get, reverse=True)[: max(pool, k)]
    hits = hydrate(conn, fused)
    for h, rid in zip(hits, fused):
        h["score"] = scores[rid]
    if rerank and hits:
        # The cross-encoder's order is fused with the first-stage order (equal-weight RRF):
        # on the gold set this keeps the reranker's top-5 gain without losing first-place precision.
        rr = rerank_scores([(query, h["text"]) for h in hits], rerank_model)
        rerank_rank = {id(h): r for r, (h, _) in enumerate(sorted(zip(hits, rr), key=lambda x: -x[1]))}
        for h, s in zip(hits, rr):
            h["relevance"] = float(s)  # cross-encoder relevance (0-1); used for coverage flags
        for first_rank, h in enumerate(hits):
            h["score"] = 1.0 / (RRF_K + first_rank + 1) + 1.0 / (RRF_K + rerank_rank[id(h)] + 1)
        hits.sort(key=lambda h: h["score"], reverse=True)
    return hits[:k]


def main() -> int:
    parser = argparse.ArgumentParser(description="Search the knowledge base.")
    parser.add_argument("query")
    parser.add_argument("-k", type=int, default=8)
    parser.add_argument("--paper", action="append")
    parser.add_argument("--kind", action="append")
    parser.add_argument("--no-rerank", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    for h in search(args.query, args.k, args.paper, args.kind, rerank=not args.no_rerank):
        print(f"[{h['score']:.3f}] {h['pid']}  ({h['cite']}, {h['section'][:50]})")
        print(f"    {h['text'][:300]}")
        if h["image"]:
            print(f"    image: {h['image']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

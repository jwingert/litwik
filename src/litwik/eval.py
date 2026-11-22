"""Measure retrieval accuracy against the gold set (the wiki's gold file).

Usage:
  litwik eval               score search (hit@1, hit@5, hit@10, MRR)
  litwik eval --validate    check that every gold answer string exists in its paper
  litwik eval --no-rerank   score without the reranker

Each gold item is {"q": question, "citekey": paper, "must": distinctive substring of the
correct passage, or a list of alternatives when several passages answer it}. A hit at k means
a top-k result from that paper contains the substring.
Questions are written so the answer is in the body or a figure legend, not the abstract
(after LitQA2, Skarlinski et al. 2024). Matching ignores case, whitespace and minus-sign variants.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

from .common import WIKI, connect
from .search import search

GOLD = WIKI.file("gold")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("−", "-").replace("–", "-").replace(" ", " ")).lower()


def load() -> list[dict]:
    items = [json.loads(line) for line in GOLD.read_text(encoding="utf-8").splitlines() if line.strip()]
    for it in items:
        it["must"] = [it["must"]] if isinstance(it["must"], str) else it["must"]
    return items


def answers(it: dict, text: str) -> bool:
    return any(norm(m) in norm(text) for m in it["must"])


def validate(conn, items: list[dict]) -> int:
    bad = 0
    for i, it in enumerate(items, 1):
        texts = [r[0] for r in conn.execute("SELECT text FROM passages WHERE citekey = ?", (it["citekey"],))]
        n = sum(answers(it, t) for t in texts)
        flag = "OK " if 1 <= n <= 3 else ("MISSING" if n == 0 else f"LOOSE({n})")
        bad += n == 0
        if flag != "OK ":
            print(f"{i:3d} {flag} {it['citekey']}: {it['must']!r}")
    print(f"{len(items)} items, {bad} missing")
    return bad


def score(conn, items: list[dict], rerank: bool) -> dict:
    hits = {1: 0, 5: 0, 10: 0}
    rr = 0.0
    misses = []
    for it in items:
        results = search(it["q"], k=10, rerank=rerank, conn=conn)
        rank = next((i for i, h in enumerate(results, 1)
                     if h["citekey"] == it["citekey"] and answers(it, h["text"])), None)
        for k in hits:
            hits[k] += rank is not None and rank <= k
        rr += 1 / rank if rank else 0
        if rank is None or rank > 5:
            misses.append((rank, it["q"], [h["pid"] for h in results[:3]]))
    n = len(items)
    out = {f"hit@{k}": round(v / n, 3) for k, v in hits.items()} | {"mrr": round(rr / n, 3), "n": n}
    for rank, q, top in misses:
        print(f"  miss (rank {rank}): {q}\n      top: {top}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Retrieval accuracy on the gold set.")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--no-rerank", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    items = load()
    if args.validate:
        return 1 if validate(conn, items) else 0
    result = score(conn, items, rerank=not args.no_rerank)
    print(json.dumps(result))
    with conn:
        conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                     ("eval_" + ("rerank" if not args.no_rerank else "fused"), json.dumps(result)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

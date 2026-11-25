"""Measure retrieval accuracy against the gold set (the wiki's gold file).

Usage:
  litwik eval               score search: passage and paper recall, by group of questions, and the time a query takes
  litwik eval --validate    check that every gold answer string exists in its paper, and not in its abstract
  litwik eval --no-rerank   score without the reranker
  litwik eval --misses      also list the questions whose passage is not among the first five
  litwik eval --md          also print the scores as Markdown for a digest, against the run before
  litwik eval --set v2      only the questions of one set

Each gold item is {"q": question, "citekey": paper, "must": distinctive substring of the
correct passage, or a list of alternatives when several passages answer it}. A hit at k means
a top-k result from that paper contains the substring. Optional: "set" (a name for a group of
questions scored apart; questions without one are "v1") and "kind" (results, methods, legend, ...).
Questions are written so the answer is in the body or a figure legend, not the abstract
(after LitQA2, Skarlinski et al. 2024). Matching ignores case, whitespace and minus-sign variants.

What the scores say:
  hit@k     the passage that answers is among the first k results
  mrr       the mean of 1/rank of that passage (0 beyond the tenth)
  near@10   it, or the passage right before or after it, is among the first 10: one get_passage away
  paper@k   some passage of the right paper is among the first k
A run's scores are kept in the database (corpus_stats shows the last) and, with the size of the corpus, in
<kb dir>/eval-history.jsonl. Run it after every rebuild.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time

from . import paperindex, vectors
from .common import KB_DIR, SOURCES, WIKI, connect
from .search import search

GOLD = WIKI.file("gold")
HISTORY = KB_DIR / "eval-history.jsonl"
KS = (1, 5, 10)
SHOWN = ("hit@1", "hit@5", "hit@10", "mrr", "near@10", "paper@1", "paper@5", "paper@10")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("−", "-").replace("–", "-").replace(" ", " ")).lower()


def load(only: str | None = None) -> list[dict]:
    items = [json.loads(line) for line in GOLD.read_text(encoding="utf-8").splitlines() if line.strip()]
    for it in items:
        it["must"] = [it["must"]] if isinstance(it["must"], str) else it["must"]
        it["set"] = it.get("set") or "v1"
    return [it for it in items if only in (None, it["set"])]


def current(conn, items: list[dict]) -> tuple[list[dict], list[dict]]:
    """The questions the corpus can answer, and those on a paper that has left the wiki (no source page, not indexed). A
    paper that has a page and is not indexed still counts: that its question misses is what a run is for."""
    indexed = {r[0] for r in conn.execute("SELECT citekey FROM papers")}
    left = [it for it in items if it["citekey"] not in indexed and not (SOURCES / f"{it['citekey']}.md").exists()]
    return [it for it in items if it not in left], left


def answers(it: dict, text: str) -> bool:
    return any(norm(m) in norm(text) for m in it["must"])


def validate(conn, items: list[dict]) -> int:
    bad = 0
    for i, it in enumerate(items, 1):
        every = conn.execute("SELECT kind, text FROM passages WHERE citekey = ?", (it["citekey"],)).fetchall()
        rows = [r for r in every if r["kind"] not in WIKI.left_out]
        n = sum(answers(it, r["text"]) for r in rows)
        flag = "OK " if 1 <= n <= 3 * len(it["must"]) else ("MISSING" if n == 0 else f"LOOSE({n})")
        if n == 0 and any(answers(it, r["text"]) for r in every):
            flag = "NOT SEARCHED"  # it stands in a review or in back matter
        if flag == "OK " and any(r["kind"] == "abstract" and answers(it, r["text"]) for r in rows):
            flag = "IN THE ABSTRACT"
        bad += n == 0
        if flag != "OK ":
            print(f"{i:3d} {flag} {it['set']} {it['citekey']}: {it['must']!r}")
    print(f"{len(items)} items, {bad} missing")
    return bad


def judge(conn, it: dict, results: list[dict]) -> dict:
    """One question's results as scores: each name in SHOWN, as 1 or 0 (mrr: 1/rank)."""
    right = [h["citekey"] == it["citekey"] for h in results]
    rank = next((i for i, h in enumerate(results, 1) if right[i - 1] and answers(it, h["text"])), None)
    paper = right.index(True) + 1 if True in right else None
    near = rank is not None and rank <= 10
    if not near and paper is not None:
        rows = conn.execute(f"SELECT pid, ord, text FROM passages WHERE citekey = ? AND {WIKI.searched()}", (it["citekey"],)).fetchall()
        at = {r["pid"]: r["ord"] for r in rows}
        beside = {r["ord"] + d for r in rows if answers(it, r["text"]) for d in (-1, 0, 1)}
        near = any(ok and at.get(h["pid"]) in beside for h, ok in zip(results[:10], right))
    out = {f"hit@{k}": float(rank is not None and rank <= k) for k in KS}
    out |= {f"paper@{k}": float(paper is not None and paper <= k) for k in KS}
    return out | {"mrr": 1 / rank if rank is not None and rank <= 10 else 0.0, "near@10": float(near), "rank": rank}


def _means(rows: list[dict]) -> dict:
    return {name: round(statistics.fmean(r[name] for r in rows), 3) for name in SHOWN} | {"n": len(rows)}


def score(conn, items: list[dict], rerank: bool, misses: bool = False) -> dict:
    """The scores over all items, by set and by kind, and the milliseconds a query takes."""
    search(items[0]["q"], k=10, rerank=rerank, conn=conn)  # loads the models, so that no question pays for it
    rows, took, missed = [], [], []
    for it in items:
        started = time.perf_counter()
        results = search(it["q"], k=10, rerank=rerank, conn=conn)
        took.append((time.perf_counter() - started) * 1000)
        got = judge(conn, it, results)
        rows.append(got)
        if got["rank"] is None or got["rank"] > 5:
            missed.append((got["rank"], it["q"], [h["pid"] for h in results[:3]]))
    if misses:
        for rank, q, top in missed:
            print(f"  miss (rank {rank}): {q}\n      top: {top}")
    took.sort()
    out = _means(rows)
    out["ms"] = {"median": round(took[len(took) // 2]), "p95": round(took[min(len(took) - 1, int(0.95 * len(took)))])}
    for field, name in (("sets", "set"), ("kinds", "kind")):
        groups: dict[str, list[dict]] = {}
        for it, row in zip(items, rows):
            if it.get(name):
                groups.setdefault(it[name], []).append(row)
        if len(groups) > 1 or field == "sets":
            out[field] = {g: _means(r) for g, r in sorted(groups.items())}
    return out


def warnings(conn) -> list[str]:
    """What would make the scores lower than the search deserves: part of the corpus not indexed."""
    out = []
    if vectors.exists(conn, "passage"):
        n = conn.execute(f"SELECT count(*) FROM passages p LEFT JOIN passage_codes c ON c.id = p.id WHERE c.id IS NULL AND {WIKI.searched('p.kind')}").fetchone()[0]
        if n:
            out.append(f"{n} passages have no vector: run litwik build --index-only")
    if paperindex.exists(conn):
        n = conn.execute("SELECT count(*) FROM papers p LEFT JOIN paper_docs_state s ON s.citekey = p.citekey WHERE s.citekey IS NULL").fetchone()[0]
        if n:
            out.append(f"{n} papers are not in the paper index: run litwik paperindex")
    else:
        out.append("there is no paper index yet: run litwik build --index-only")
    return out


def line(name: str, s: dict) -> str:
    return f"{name:<14} n={s['n']:<4} " + "  ".join(f"{k} {s[k]:.3f}" for k in SHOWN)


def markdown(result: dict, before: dict | None) -> str:
    """The scores as a table for a digest, and how they moved since the run before."""
    def cell(s: dict, name: str, old: dict | None) -> str:
        moved = s[name] - old[name] if old and name in old else 0.0
        return f"{s[name]:.3f}" + (f" ({moved:+.3f})" if abs(moved) >= 0.0005 else "")

    head = ["", *SHOWN]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    groups = [("all", result, before), *((f"set {g}", s, ((before or {}).get("sets") or {}).get(g)) for g, s in result.get("sets", {}).items()),
              *((g, s, ((before or {}).get("kinds") or {}).get(g)) for g, s in result.get("kinds", {}).items())]
    for name, s, old in groups:
        out.append(f"| {name} (n={s['n']}) | " + " | ".join(cell(s, k, old) for k in SHOWN) + " |")
    out.append("")
    out.append(f"{result['papers']} papers, {result['passages']} passages; a query took {result['ms']['median']} ms (median; 95%: {result['ms']['p95']} ms)."
               + (f" In brackets: the change since {before['at']} ({before['papers']} papers)." if before else ""))
    return "\n".join(out)


def earlier(key: str) -> dict | None:
    """The last run kept in the history that measured the same thing."""
    if not HISTORY.exists():
        return None
    runs = [json.loads(x) for x in HISTORY.read_text(encoding="utf-8").splitlines() if x.strip()]
    return next((r for r in reversed(runs) if r.get("run") == key), None)


def main() -> int:
    parser = argparse.ArgumentParser(description="Retrieval accuracy on the gold set.")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--no-rerank", action="store_true")
    parser.add_argument("--misses", action="store_true", help="list the questions whose passage is not among the first five")
    parser.add_argument("--md", action="store_true", help="print the scores as Markdown for a digest, against the run before")
    parser.add_argument("--set", dest="only", help="only the questions of this set")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    items, left = current(conn, load(args.only))
    if left:
        print(f"  note: {len(left)} question{'s' if len(left) > 1 else ''} left out, on papers that have left the wiki: "
              + ", ".join(sorted({it["citekey"] for it in left})))
    if not items:
        print(f"no gold questions{f' in the set {args.only}' if args.only else ''} ({GOLD})")
        return 1
    if args.validate:
        return 1 if validate(conn, items) else 0
    for problem in warnings(conn):
        print(f"  note: {problem}")
    result = score(conn, items, rerank=not args.no_rerank, misses=args.misses)
    result |= {"papers": conn.execute("SELECT count(*) FROM papers").fetchone()[0],
               "passages": conn.execute(f"SELECT count(*) FROM passages WHERE {WIKI.searched()}").fetchone()[0]}
    print(line("all", result))
    for field in ("sets", "kinds"):
        for name, s in result.get(field, {}).items():
            print(line(name, s))
    print(f"{result['papers']} papers, {result['passages']} passages; a query: median {result['ms']['median']} ms, 95% {result['ms']['p95']} ms")
    key = "eval_" + ("rerank" if not args.no_rerank else "fused")
    if args.md:
        print("\n" + markdown(result, earlier(key)))
    if not args.only:  # a part of the gold set is not comparable with the runs before it
        with conn:
            conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(result)))
        with HISTORY.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"run": key, "at": time.strftime("%Y-%m-%d %H:%M")} | result) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Calibrate check_draft's "no close passage in corpus" cutoff.

The signal is the reranker's relevance score (0-1) for the best passage, which separates
covered from uncovered statements better than raw embedding cosine. Positives are statements
and questions the corpus answers (gold questions plus the `covered` claims taken from it);
negatives are statements from the same field that it does not cover (`not_covered`). Both lists
are the wiki's own: its calibration file (`[files] calibration` in wiki.toml) holds
{"covered": [...], "not_covered": [...]}. The cutoff sits midway between the 10th percentile of
positives and the 90th percentile of negatives and is stored in meta as `novelty_cutoff`.
Rerun after changing models or growing the corpus a lot.
"""

from __future__ import annotations

import json
import sys

import numpy as np

from .common import EMBED_MODEL, RERANK_MODEL, WIKI, connect
from .eval import load
from .search import search


def statements() -> tuple[list[str], list[str]]:
    path = WIKI.file("calibration")
    if not path.exists():
        sys.exit(f"no calibration file at {path}: it needs {{\"covered\": [...], \"not_covered\": [...]}}, about ten "
                 "statements each (claims this corpus supports, and claims from the same field that it does not)")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("covered") or not data.get("not_covered"):
        sys.exit(f"{path}: both \"covered\" and \"not_covered\" need at least one statement")
    return data["covered"], data["not_covered"]


def top_relevance(conn, sentences: list[str]) -> np.ndarray:
    return np.array([max((h.get("relevance", 0.0) for h in search(s, k=5, conn=conn)), default=0.0)
                     for s in sentences])


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    covered, not_covered = statements()
    conn = connect()
    pos = top_relevance(conn, [it["q"] for it in load()] + covered)
    neg = top_relevance(conn, not_covered)
    lo, hi = float(np.percentile(pos, 10)), float(np.percentile(neg, 90))
    cutoff = round((lo + hi) / 2, 3)
    report = {"embed": EMBED_MODEL, "rerank": RERANK_MODEL, "signal": "reranker relevance",
              "positives_p10": round(lo, 3), "negatives_p90": round(hi, 3),
              "negatives_max": round(float(neg.max()), 3), "separated": lo > hi, "novelty_cutoff": cutoff}
    print(json.dumps(report))
    with conn:
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('novelty_cutoff', ?)", (str(cutoff),))
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('novelty_calibration', ?)", (json.dumps(report),))
    return 0


if __name__ == "__main__":
    sys.exit(main())

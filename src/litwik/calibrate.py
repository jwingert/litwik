"""Calibrate check_draft's "no close passage in corpus" cutoff.

The signal is the reranker's score (0-1) of the statement against the best passage's own text
(search.coverage), which separates covered from uncovered statements better than raw embedding
cosine. The passages are the ones check_draft would read for it. Positives are statements
and questions the corpus answers (gold questions plus the `covered` claims taken from it);
negatives are statements it does not cover (`not_covered`). Both lists are the wiki's own: its
calibration file (`[files] calibration` in wiki.toml) holds {"covered": [...], "not_covered": [...]}.
The cutoff sits midway between the 10th percentile of positives and the 90th percentile of negatives
and is stored in meta as `novelty_cutoff`. When the two overlap it is the positives' 5th percentile:
one covered statement in twenty is flagged, whatever the negatives do.
Rerun after changing models or growing the corpus: the more papers, the closer the closest passage to a
statement they do not cover (90th percentile 0.07 at 11 papers, 0.62 at 281). A growing corpus also comes
to cover statements that were listed as not covered: those above the cutoff are printed, to be read against
their passages and replaced when they are covered. Statements the scope rules keep out last longest.
"""

from __future__ import annotations

import json
import sys

import numpy as np

from .common import EMBED_MODEL, RERANK_MODEL, WIKI, connect
from .eval import current, load
from .search import coverage, search

READ = 10  # passages check_draft reads for a sentence


def statements() -> tuple[list[str], list[str]]:
    path = WIKI.file("calibration")
    if not path.exists():
        sys.exit(f"no calibration file at {path}: it needs {{\"covered\": [...], \"not_covered\": [...]}}, about ten "
                 "statements each (claims this corpus supports, and claims from the same field that it does not)")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("covered") or not data.get("not_covered"):
        sys.exit(f"{path}: both \"covered\" and \"not_covered\" need at least one statement")
    return data["covered"], data["not_covered"]


def top_coverage(conn, sentences: list[str]) -> np.ndarray:
    return np.array([max(coverage(s, search(s, k=READ, rerank=False, conn=conn)), default=0.0) for s in sentences])


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    covered, not_covered = statements()
    conn = connect()
    pos = top_coverage(conn, [it["q"] for it in current(conn, load())[0]] + covered)
    neg = top_coverage(conn, not_covered)
    lo, hi = float(np.percentile(pos, 10)), float(np.percentile(neg, 90))
    separated = lo > hi
    cutoff = round((lo + hi) / 2 if separated else float(np.percentile(pos, 5)), 3)
    report = {"embed": EMBED_MODEL, "rerank": RERANK_MODEL, "signal": "reranker, the passage's own text",
              "positives_p10": round(lo, 3), "negatives_p90": round(hi, 3),
              "negatives_max": round(float(neg.max()), 3), "separated": separated, "novelty_cutoff": cutoff,
              "positives_below": int((pos < cutoff).sum()), "positives": len(pos), "negatives_above": int((neg >= cutoff).sum()),
              "negatives": len(neg), "papers": conn.execute("SELECT count(*) FROM papers").fetchone()[0]}
    print(json.dumps(report))
    for score, s in sorted(((float(v), s) for v, s in zip(neg, not_covered) if v >= cutoff), reverse=True):
        print(f"  listed as not covered, and {score:.3f} close to a passage (replace it if the corpus covers it by now): {s}")
    with conn:
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('novelty_cutoff', ?)", (str(cutoff),))
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('novelty_calibration', ?)", (json.dumps(report),))
    return 0


if __name__ == "__main__":
    sys.exit(main())

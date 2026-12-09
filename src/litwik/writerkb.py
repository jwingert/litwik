"""The scoring a writer's claim check and support panel use, shared by `Documents` on this computer and by the writer
tools a published service runs for members (WriterTools).

A sentence is scored against a passage's own text with `coverage` (the reranker's relevance, 0 to 1), read against the
wiki's calibrated cutoff (`cutoff_of`). These functions retrieve and score; whether a passage supports a sentence is the
author's to judge by reading it. Every function's `score=None` means `coverage`, read when it is called, so tests can
replace `writerkb.coverage` (and `Documents` passes its own module's `coverage`).

This module imports nothing from `documents`: `documents` imports it."""
from __future__ import annotations

import contextlib
import sqlite3

from .config import Wiki
from .kb import Kb, _brief, _whole
from .search import coverage  # a statement against a passage's own text: what the calibrated cutoff is set on
from .works import Works

NOT_READ = "not read in full text, so it cannot be checked here"
MAX_SENTENCES = 50
SENTENCE_KEYS = {"sentence", "previous", "cited", "suggest"}


def _no_table(exc: sqlite3.OperationalError) -> bool:
    """A database the build has not filled yet: its tables are missing. Any other error (locked, unreadable) is not this."""
    return str(exc).startswith("no such table")


def cutoff_of(conn) -> float:
    """The wiki's calibrated cutoff (meta novelty_cutoff), 0.5 when it has none or its database has no tables yet."""
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'novelty_cutoff'").fetchone()
    except sqlite3.OperationalError as exc:
        if not _no_table(exc):  # a locked or unreadable database is an error, never the default cutoff
            raise
        return 0.5  # a database with no tables yet: the build has not run
    return float(row[0]) if row else 0.5


def _best(sentence: str, pool: list[dict], wiki: Wiki, score) -> tuple[dict, float]:
    scores = (score or coverage)(sentence, pool, wiki.rerank_model)
    hit, s = max(zip(pool, scores), key=lambda x: x[1])
    return hit, float(s)


def score_cited(wiki: Wiki, kb: Kb, conn, citekey: str, pid: str, sentence: str, previous: str, score=None) -> dict:
    """A sentence against the paper it cites: the named passage when `pid` is one of the paper's, else the paper's best
    passage for it (`suggested`). A paper not in the corpus is said so. The result never holds the sentence."""
    if conn.execute("SELECT 1 FROM papers WHERE citekey = ?", (citekey,)).fetchone() is None:
        return {"in_corpus": False, "note": NOT_READ}
    out: dict = {"in_corpus": True}
    if pid:
        full = f"{citekey}#{pid}"
        row = conn.execute("SELECT text FROM passages WHERE pid = ?", (full,)).fetchone()
        if row is not None:
            out |= {"pid": full, "relevance": round(float((score or coverage)(sentence, [{"text": row[0]}], wiki.rerank_model)[0]), 3)}
            return out
        out["missing_pid"] = full
    inner = kb.search(f"{previous} {sentence}".strip(), k=3, paper=[citekey], rerank=False, conn=conn)
    if inner:
        hit, s = _best(sentence, inner, wiki, score)
        out |= {"pid": hit["pid"], "relevance": round(s, 3), "suggested": True}
    return out


def flags_for(key: str, entry: dict, cutoff: float) -> list[str]:
    """The flags a scored citation (`score_cited`) raises: a passage that does not exist, a relevance below the cutoff."""
    flags = []
    if entry.get("missing_pid"):
        flags.append(f"{entry['missing_pid']}: no such passage")
    if entry.get("relevance", 1.0) < cutoff:
        what = "any passage of the cited paper" if entry.get("suggested") else "the cited passage"
        flags.append(f"{key}: this sentence does not clearly match {what} (relevance {entry['relevance']:.2f} < {cutoff:.2f})")
    return flags


def suggest(wiki: Wiki, kb: Kb, conn, sentence: str, previous: str, cutoff: float, score=None) -> dict | None:
    """The closest passage for an uncited sentence, when it reaches the cutoff; else None."""
    pool = kb.search(f"{previous} {sentence}".strip(), k=8, rerank=False, conn=conn)
    if not pool:
        return None
    hit, s = _best(sentence, pool, wiki, score)
    return _brief(hit, 300) | {"relevance": round(s, 3)} if s >= cutoff else None


def support_passages(wiki: Wiki, kb: Kb, conn, claim: str, k: int, listed: set[str], cutoff: float, score=None) -> list[dict]:
    """Passages that could be cited for a claim, at most 2 per paper and `k` in all, best first, each with its
    relevance and fit (`strong` at max(0.8, cutoff), `plausible` at the cutoff, else `weak`)."""
    pool = kb.search(claim[:1200], k=24, rerank=False, conn=conn)
    scores = (score or coverage)(claim[:1200], pool, wiki.rerank_model)
    passages, per_paper = [], {}
    for hit, s in sorted(zip(pool, scores), key=lambda x: x[1], reverse=True):
        key = hit["pid"].split("#")[0]
        if per_paper.get(key, 0) >= 2:
            continue
        per_paper[key] = per_paper.get(key, 0) + 1
        relevance = round(float(s), 3)
        passages.append(_brief(hit, 700) | {"citekey": key, "relevance": relevance, "in_bibliography": key in listed,
                                            "fit": "strong" if relevance >= max(0.8, cutoff) else "plausible" if relevance >= cutoff else "weak"})
        if len(passages) >= k:
            break
    return passages


def _checked(sentences) -> list[dict]:
    """`writer_check`'s sentences as given, or ValueError naming the first bad item."""
    if not isinstance(sentences, list):
        raise ValueError("sentences must be a list of {sentence, previous, cited, suggest}")
    if len(sentences) > MAX_SENTENCES:
        raise ValueError(f"at most {MAX_SENTENCES} sentences per call")
    for i, item in enumerate(sentences):
        where = f"sentences[{i}]"
        if not isinstance(item, dict) or set(item) != SENTENCE_KEYS:
            raise ValueError(f"{where} must be {{sentence, previous, cited, suggest}}")
        if not isinstance(item["sentence"], str) or not isinstance(item["previous"], str):
            raise ValueError(f"{where}: sentence and previous must be text")
        if not isinstance(item["suggest"], bool):
            raise ValueError(f"{where}: suggest must be true or false")
        if not isinstance(item["cited"], list):
            raise ValueError(f"{where}: cited must be a list of {{citekey, pid}}")
        for j, c in enumerate(item["cited"]):
            if (not isinstance(c, dict) or set(c) != {"citekey", "pid"} or not isinstance(c["citekey"], str) or not c["citekey"]
                    or not isinstance(c["pid"], str)):
                raise ValueError(f"{where}.cited[{j}] must be {{citekey: text, pid: text ('' for none)}}")
    return sentences


class WriterTools:
    """What a member's writer asks of a published wiki: its corpus, passages for a claim, and a check of cited and
    uncited sentences. Scored here, on the server that holds the passages; no result echoes a sentence."""

    TOOLS = ("writer_corpus", "writer_support", "writer_check")

    def __init__(self, kb: Kb, works: Works):
        self.kb = kb
        self.works = works
        self.wiki = kb.wiki

    def writer_corpus(self) -> dict:
        """The calibrated cutoff and the citekeys of the papers read in full text."""
        with contextlib.closing(self.kb.conn()) as conn:
            return {"cutoff": cutoff_of(conn), "citekeys": sorted(r[0] for r in conn.execute("SELECT citekey FROM papers"))}

    def writer_support(self, claim: str, k: int = 8, listed: list[str] | None = None) -> dict:
        """Passages that could be cited for a claim (`support_passages`), and close works not read in full text."""
        claim = " ".join(str(claim).split())
        if len(claim.split()) < 3:
            raise ValueError("select a claim of at least a few words")
        if listed is not None and not (isinstance(listed, list) and all(isinstance(c, str) for c in listed)):
            raise ValueError("listed must be a list of citekeys")
        k = _whole(k, 1, 20, "k")
        with contextlib.closing(self.kb.conn()) as conn:
            cutoff = cutoff_of(conn)
            passages = support_passages(self.wiki, self.kb, conn, claim, k, set(listed or ()), cutoff)
        works = [w for w in self.works.listing(q=claim[:600], limit=14)["items"] if not w.get("citekey")][:5]
        return {"cutoff": cutoff, "passages": passages, "works": works}

    def writer_check(self, sentences: list) -> dict:
        """Each sentence's citations scored (`score_cited`), and for one with `suggest` the closest passage (`suggest`),
        in input order."""
        items = _checked(sentences)
        with contextlib.closing(self.kb.conn()) as conn:
            cutoff = cutoff_of(conn)
            results = []
            for item in items:
                citations = [{"citekey": c["citekey"]} | score_cited(self.wiki, self.kb, conn, c["citekey"], c["pid"],
                                                                     item["sentence"], item["previous"])
                             for c in item["cited"]]
                found = suggest(self.wiki, self.kb, conn, item["sentence"], item["previous"], cutoff) if item["suggest"] else None
                results.append({"citations": citations, "suggestion": found})
        return {"cutoff": cutoff, "results": results}

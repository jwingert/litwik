"""The paper index: which papers a question is about, and what each paper is tagged with.

Usage:
  litwik paperindex [CITEKEY ...] [--all] [--no-embed]

Every paper in the knowledge base has a few short documents here: its title with its abstract, and each of its verified
general findings (claims.py). A search asks them first which papers the question is about, and the passages of the best
papers join its candidates (search.py, "two stages"). The whole corpus stays in the search beside them, so a paper
these documents miss is still found by its passages.

The search has ranked papers by their own passages since 2026-11-23 (search.about), which treats papers indexed ahead
of the wiki like any other; these documents are kept to compare the two on the first thousand real papers.

The index also holds each paper's tags, read from its source page (`tags:` in the frontmatter, set from the full
text): what search filters and boosts go by. A paper indexed ahead of the wiki (ahead.py) has no source page yet; its
tags are the provisional ones kept in the table `ahead`, until a page takes over. The filter `in_wiki` keeps a search
to the papers that have a source page, or to those that have none.

Only papers whose title, abstract or verified findings changed are done again (--all does every paper). It is brought up
to date by `litwik build` and `litwik claims publish`; run it by hand after importing claims without publishing.
Nothing here is shown as evidence: what a search returns is always a verbatim passage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np

from . import vectors

SPACE = "paperdoc"
DOCS = 600   # documents each half of the ranking reads from
RRF_K = 60
EMBED_CHARS = 8000
DDL = f"""
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS paper_docs (id INTEGER PRIMARY KEY, citekey TEXT, kind TEXT, ref TEXT, text TEXT);
CREATE INDEX IF NOT EXISTS paper_docs_citekey ON paper_docs(citekey);
CREATE VIRTUAL TABLE IF NOT EXISTS paper_docs_fts USING fts5(text, content='', contentless_delete=1, tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS paper_docs_state (citekey TEXT PRIMARY KEY, hash TEXT, embedded TEXT);
CREATE TABLE IF NOT EXISTS paper_tags (citekey TEXT, tag TEXT, PRIMARY KEY (citekey, tag));
CREATE INDEX IF NOT EXISTS paper_tags_tag ON paper_tags(tag);
{vectors.ddl(SPACE)}"""


def exists(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'paper_docs'").fetchone() is not None


def has_tags(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'paper_tags'").fetchone() is not None


# ------------------------------------------------------------------------------------------------ keeping it up to date
def documents(conn: sqlite3.Connection, citekey: str) -> list[tuple[str, str, str]]:
    """A paper's documents as (kind, reference, text): its title and abstract, then its verified general findings."""
    row = conn.execute("SELECT title FROM papers WHERE citekey = ?", (citekey,)).fetchone()
    if row is None:
        return []
    abstract = " ".join(r[0] for r in conn.execute("SELECT text FROM passages WHERE citekey = ? AND kind = 'abstract' ORDER BY ord", (citekey,)))
    title = (row[0] or "").strip()
    out = [("abstract", "", " ".join(f"{title}{'' if title.endswith(('.', '?', '!')) else '.'} {abstract}".split()))]
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'verified_findings'").fetchone():
        out += [("finding", r[0] or "", r[1]) for r in conn.execute(
            "SELECT gid, statement FROM verified_findings WHERE citekey = ? ORDER BY id", (citekey,)) if (r[1] or "").strip()]
    return out


def page_tags(path: Path) -> list[str]:
    """The tags in a page's frontmatter: 'tags: [state/arousal, species/mouse]', on one line or wrapped."""
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8-sig")
    end = text.find("\n---", 3)
    m = re.search(r"^tags:\s*\[(.*?)\]", text[:end if end > 0 else 0], re.M | re.S)
    return sorted({t.strip().strip("\"'") for t in m.group(1).split(",") if t.strip().strip("\"'")}) if m else []


def tags_of(conn: sqlite3.Connection, citekey: str, sources: Path) -> list[str]:
    """A paper's tags: its source page's, or, for a paper indexed ahead of the wiki, the provisional ones in `ahead`."""
    path = sources / f"{citekey}.md"
    if path.exists():
        return page_tags(path)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ahead'").fetchone():
        return []
    row = conn.execute("SELECT tags FROM ahead WHERE citekey = ?", (citekey,)).fetchone()
    try:
        return sorted({str(t) for t in json.loads(row[0] or "[]")}) if row else []
    except ValueError:
        return []


def drop(conn: sqlite3.Connection, citekey: str) -> None:
    """Take a paper out of the index (its tags too)."""
    if not exists(conn):
        return
    ids = [r[0] for r in conn.execute("SELECT id FROM paper_docs WHERE citekey = ?", (citekey,))]
    conn.executemany("DELETE FROM paper_docs_fts WHERE rowid = ?", [(i,) for i in ids])
    vectors.drop(conn, SPACE, ids)
    for table in ("paper_docs", "paper_docs_state", "paper_tags"):
        conn.execute(f"DELETE FROM {table} WHERE citekey = ?", (citekey,))


def update(citekeys: list[str] | None = None, force: bool = False, embed: bool = True, conn: sqlite3.Connection | None = None,
           encode=None) -> dict:
    """Bring the index up to date with the knowledge base and the source pages: {"papers", "indexed", "unchanged",
    "removed", "documents", "embedded"}. `citekeys` limits the run to those papers. `encode` (texts -> vectors) stands
    in for the embedding model, for tests."""
    from .common import EMBED_MODEL, SOURCES, connect

    conn = conn or connect()
    conn.executescript(DDL)
    was = conn.execute("SELECT value FROM meta WHERE key = 'paperdoc_embed_model'").fetchone()
    model_now = EMBED_MODEL if embed else "none"
    if was is None or (embed and was[0] != model_now):  # the first run, another model, or the first with embeddings: every paper
        force, citekeys = True, None
    papers = [r[0] for r in conn.execute("SELECT citekey FROM papers ORDER BY citekey")]
    known = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT citekey, hash, embedded FROM paper_docs_state")}
    wanted = set(citekeys) if citekeys else None
    todo, unchanged = [], 0
    for key in papers:
        if wanted is not None and key not in wanted:
            continue
        docs = documents(conn, key)
        digest = hashlib.sha1(json.dumps(docs).encode("utf-8")).hexdigest()
        if not force and (known.get(key) == (digest, model_now) or (not embed and known.get(key, ("",))[0] == digest)):
            unchanged += 1
        else:
            todo.append((key, docs, digest))
    removed = [k for k in known if k not in set(papers) and (wanted is None or k in wanted)]
    vecs: dict[int, np.ndarray] = {}
    if embed and todo:
        texts = [(n, text[:EMBED_CHARS]) for n, text in enumerate(t for _, docs, _ in todo for _, _, t in docs)]
        texts.sort(key=lambda x: len(x[1]))  # texts of a length share a batch
        if encode is None:
            from .search import encode_passages as encode
        made = encode([t for _, t in texts])
        vecs = {n: v for (n, _), v in zip(texts, made)}
    n = 0
    with conn:
        for key in removed:
            drop(conn, key)
        for key, docs, digest in todo:
            drop(conn, key)
            ids = []
            for kind, ref, text in docs:
                cur = conn.execute("INSERT INTO paper_docs (citekey, kind, ref, text) VALUES (?, ?, ?, ?)", (key, kind, ref, text))
                conn.execute("INSERT INTO paper_docs_fts (rowid, text) VALUES (?, ?)", (cur.lastrowid, text))
                ids.append(cur.lastrowid)
            if vecs:
                vectors.put(conn, SPACE, ids, np.vstack([vecs[n + j] for j in range(len(docs))]))
            n += len(docs)
            conn.execute("INSERT OR REPLACE INTO paper_docs_state VALUES (?, ?, ?)", (key, digest, model_now))
        for key in papers:  # tags are cheap to read: always brought up to date
            if wanted is None or key in wanted:
                conn.execute("DELETE FROM paper_tags WHERE citekey = ?", (key,))
                conn.executemany("INSERT OR IGNORE INTO paper_tags VALUES (?, ?)", [(key, t) for t in tags_of(conn, key, SOURCES)])
        if embed or was is None:  # a run without embeddings leaves the vectors of the other papers in use
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('paperdoc_embed_model', ?)", (model_now,))
        vectors.stamp(conn, SPACE)
    return {"papers": len(papers), "indexed": len(todo), "unchanged": unchanged, "removed": len(removed),
            "documents": conn.execute("SELECT count(*) FROM paper_docs").fetchone()[0], "embedded": embed}


def refresh(citekeys: list[str]) -> None:
    """Bring these papers up to date, and say so rather than stop when it cannot be done (no GPU free, say). Off with
    LITWIK_NO_WIKIINDEX, which the tests set."""
    if not citekeys or os.environ.get("LITWIK_NO_WIKIINDEX"):
        return
    try:
        done = update(citekeys)
        print(f"  paper index: {done['indexed']} papers done")
    except Exception as exc:  # noqa: BLE001 - what was published stands either way; the next run catches up
        print(f"  paper index not updated ({exc.__class__.__name__}: {exc}); run litwik paperindex")


# ------------------------------------------------------------------------------------------------------- what it answers
def rank(conn: sqlite3.Connection, fts: str, vec: np.ndarray | None, n: int) -> list[str]:
    """The papers most about a question, best first: `fts` is its full-text query and `vec` its embedding. Each half
    ranks papers by their best document; the two orders are fused by reciprocal rank."""
    lists: list[list[str]] = []
    if fts:
        rows = conn.execute("SELECT rowid FROM paper_docs_fts WHERE paper_docs_fts MATCH ? ORDER BY bm25(paper_docs_fts) LIMIT ?", (fts, DOCS)).fetchall()
        lists.append(_papers(conn, [r[0] for r in rows]))
    made = conn.execute("SELECT value FROM meta WHERE key = 'paperdoc_embed_model'").fetchone()
    if vec is not None and made is not None and made[0] != "none":
        lists.append(_papers(conn, [i for i, _ in vectors.nearest(conn, SPACE, vec, DOCS)]))
    scores: dict[str, float] = {}
    for ranked in lists:
        for place, key in enumerate(ranked):
            scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + place + 1)
    return sorted(scores, key=scores.get, reverse=True)[:n]


def _papers(conn: sqlite3.Connection, ids: list[int]) -> list[str]:
    """The papers of these documents, in the documents' order, each once."""
    of: dict[int, str] = {}
    for a in range(0, len(ids), 500):
        part = ids[a:a + 500]
        of.update(conn.execute(f"SELECT id, citekey FROM paper_docs WHERE id IN ({','.join('?' * len(part))})", part).fetchall())
    return list(dict.fromkeys(of[i] for i in ids if i in of))


# ------------------------------------------------------------------------------------------------------ filters and boosts
class FilterError(ValueError):
    """A filter names a field or a tag this wiki does not have; the message says what it does have."""


YEARS = ("year_from", "year_to")
IN_WIKI = "in_wiki"  # a filter, not a tag: true keeps the papers that have a source page, false those that have none


def fields(conn: sqlite3.Connection) -> dict[str, dict[str, int]]:
    """The tags papers carry, by field ('species': {'mouse': 170, ...}), most papers first."""
    out: dict[str, dict[str, int]] = {}
    if has_tags(conn):
        for tag, count in conn.execute("SELECT t.tag, count(*) FROM paper_tags t JOIN papers p ON p.citekey = t.citekey "
                                       "GROUP BY t.tag ORDER BY count(*) DESC, t.tag"):
            field, _, value = tag.partition("/")
            if value:
                out.setdefault(field, {})[value] = count
    return out


def years(conn: sqlite3.Connection) -> tuple[int, int] | None:
    row = conn.execute("SELECT min(year), max(year) FROM papers WHERE year IS NOT NULL").fetchone()
    return (int(row[0]), int(row[1])) if row and row[0] is not None else None


def in_wiki(asked: dict | None) -> bool | None:
    """What a filter says about source pages: True (only papers that have one), False (only papers that have none),
    None (it does not say)."""
    for field, wanted in (asked or {}).items():
        if str(field).strip().lower() == IN_WIKI and wanted not in (None, "", [], ()):
            if isinstance(wanted, (list, tuple)) and len(wanted) == 1:  # as an agent sends it, or `--tag in_wiki/true`
                wanted = wanted[0]
            if isinstance(wanted, bool):
                return wanted
            word = str(wanted).strip().lower()
            if word in ("true", "1", "yes"):
                return True
            if word in ("false", "0", "no"):
                return False
            raise FilterError(f"{IN_WIKI} is true or false, not {wanted!r}")
    return None


def only_in_wiki(asked: dict | None) -> bool:
    """Whether a filter asks for the papers that have a source page and for nothing else. Such a search still has
    the wiki's own pages in it; any other filter is about papers' tags and years, which pages do not have."""
    rest = [k for k, v in (asked or {}).items() if str(k).strip().lower() != IN_WIKI and v not in (None, "", [], ())]
    return in_wiki(asked) is True and not rest


def wiki_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """How many papers of the index have a source page, and how many were indexed ahead of the wiki."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(papers)")}
    if "source_page" not in cols:
        return {"true": conn.execute("SELECT count(*) FROM papers").fetchone()[0] if cols else 0, "false": 0}
    row = conn.execute("SELECT sum(coalesce(source_page, '') != ''), sum(coalesce(source_page, '') = '') FROM papers").fetchone()
    return {"true": int(row[0] or 0), "false": int(row[1] or 0)}


def parse(conn: sqlite3.Connection, asked: dict | None) -> tuple[dict[str, set[str]], int | None, int | None]:
    """A filter or boost as asked for ({'species': ['mouse'], 'year_from': 2015}) as (tags by field, first year, last
    year). A value may be written with its field ('species/mouse') and in any case. An unknown field or tag is an error
    that lists what there is: a filter that silently matches nothing looks like an empty corpus. (`in_wiki` is read
    apart, by in_wiki().)"""
    known = fields(conn)
    tags: dict[str, set[str]] = {}
    bounds: dict[str, int | None] = {"year_from": None, "year_to": None}
    for field, wanted in (asked or {}).items():
        if wanted in (None, "", [], ()):
            continue
        field = str(field).strip().lower()
        if field == IN_WIKI:
            continue
        if field in YEARS:
            try:
                bounds[field] = int(wanted)
            except (TypeError, ValueError):
                raise FilterError(f"{field} is a year, not {wanted!r}") from None
            continue
        if field not in known:
            raise FilterError(f"no filter field '{field}': use {', '.join([*known, *YEARS, IN_WIKI])}")
        for value in [wanted] if isinstance(wanted, str) else list(wanted):
            name = str(value).strip().lower().removeprefix(f"{field}/")
            if name not in known[field]:
                raise FilterError(f"no {field} '{value}': use {', '.join(known[field])}")
            tags.setdefault(field, set()).add(name)
    return tags, bounds["year_from"], bounds["year_to"]


def matching(conn: sqlite3.Connection, asked: dict | None) -> set[str] | None:
    """The papers a filter lets through: at least one of the tags asked for in every field, and the years. None: no
    filter was asked for, so every paper is."""
    tags, first, last = parse(conn, asked)
    paged = in_wiki(asked)
    if not tags and first is None and last is None and paged is None:
        return None
    papers = {r[0] for r in conn.execute("SELECT citekey FROM papers WHERE coalesce(year, 0) BETWEEN ? AND ?", (first or 0, last or 9999))} \
        if first is not None or last is not None else {r[0] for r in conn.execute("SELECT citekey FROM papers")}
    if paged is not None:
        papers &= {r[0] for r in conn.execute(f"SELECT citekey FROM papers WHERE coalesce(source_page, '') {'!=' if paged else '='} ''")}
    for field, values in tags.items():
        names = [f"{field}/{v}" for v in values]
        papers &= {r[0] for r in conn.execute(f"SELECT citekey FROM paper_tags WHERE tag IN ({','.join('?' * len(names))})", names)}
    return papers


def boosted(conn: sqlite3.Connection, asked: dict | None) -> dict[str, float]:
    """How well each paper fits a boost: the share of the fields asked for (and of the years) that it matches, for the
    papers that match any."""
    if in_wiki(asked) is not None:
        raise FilterError(f"{IN_WIKI} is a filter, not a boost: it leaves papers out, it does not put them forward")
    tags, first, last = parse(conn, asked)
    parts = len(tags) + (1 if first is not None or last is not None else 0)
    share: dict[str, float] = {}
    for field, values in tags.items():
        names = [f"{field}/{v}" for v in values]
        for (key,) in conn.execute(f"SELECT DISTINCT citekey FROM paper_tags WHERE tag IN ({','.join('?' * len(names))})", names):
            share[key] = share.get(key, 0.0) + 1.0 / parts
    if first is not None or last is not None:
        for (key,) in conn.execute("SELECT citekey FROM papers WHERE year BETWEEN ? AND ?", (first or 0, last or 9999)):
            share[key] = share.get(key, 0.0) + 1.0 / parts
    return share


def main() -> int:
    parser = argparse.ArgumentParser(prog="litwik paperindex", description="The paper index: which papers a question is about, and their tags.")
    parser.add_argument("citekeys", nargs="*", help="papers to bring up to date; default: every paper")
    parser.add_argument("--all", action="store_true", help="index every paper again, changed or not")
    parser.add_argument("--no-embed", action="store_true", help="make no vectors in this run (no model is loaded); those there are stay in use")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    done = update(args.citekeys or None, force=args.all, embed=not args.no_embed)
    print(f"paperindex: {done['indexed']} of {done['papers']} papers indexed ({done['unchanged']} unchanged, {done['removed']} removed); "
          f"{done['documents']} documents{'' if done['embedded'] else ', full-text only'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Build (or rebuild) the knowledge base from the vault. Everything here is derived; raw/ is truth.

Usage:
  litwik build                 rebuild every paper with a source page; remove papers whose page is gone
                                           or whose page's version has no XML (PDF-only papers are not indexed yet)
  litwik build <citekey> ...   rebuild only these papers
  litwik build --no-embed      skip embeddings (text search only)

Writes the wiki's database (`[kb]` in wiki.toml; keep it outside Google Drive, because sync can corrupt a live
SQLite file). Safe to rerun: each paper's rows are replaced as a unit.

Each paper is indexed from the version its source page was read from (parse.py); papers.version
records it. When that version changes (a preprint page re-read from the version of record), the
paper's claims are dropped, because passage IDs then point at different text. When the page's
version has no XML, the paper's old rows are removed rather than left serving the other version.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from .common import (CANDIDATES_DDL, DB_PATH, EMBED_DIM, EMBED_MODEL, KB_DIR, SOURCES, connect, frontmatter,
                    short_cite)
from .parse import Paper, parse

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS papers (
  citekey TEXT PRIMARY KEY, title TEXT, authors TEXT, year INTEGER, journal TEXT, doi TEXT, pmid TEXT,
  pmcid TEXT, openalex TEXT, cite TEXT, species TEXT, areas TEXT, state_variables TEXT, methods TEXT,
  evidence_basis TEXT, figures_status TEXT, source_page TEXT, built TEXT, version TEXT, parsed_file TEXT);
CREATE TABLE IF NOT EXISTS passages (
  id INTEGER PRIMARY KEY, pid TEXT UNIQUE, citekey TEXT, kind TEXT, section TEXT, label TEXT,
  text TEXT, image TEXT, ord INTEGER);
CREATE INDEX IF NOT EXISTS passages_citekey ON passages(citekey);
CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(
  text, section, label, content='passages', content_rowid='id', tokenize='porter unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS passages_vec USING vec0(embedding float[{EMBED_DIM}] distance_metric=cosine);
CREATE TABLE IF NOT EXISTS refs (
  citekey TEXT, ref_id TEXT, doi TEXT, pmid TEXT, title TEXT, year TEXT, source TEXT, text TEXT,
  target TEXT, PRIMARY KEY (citekey, ref_id));
CREATE TABLE IF NOT EXISTS passage_refs (pid TEXT, citekey TEXT, ref_id TEXT);
CREATE TABLE IF NOT EXISTS passage_figs (pid TEXT, citekey TEXT, fig TEXT);
CREATE INDEX IF NOT EXISTS passage_refs_pid ON passage_refs(pid);
CREATE INDEX IF NOT EXISTS passage_figs_pid ON passage_figs(pid);
-- Claims are filled by claims.py (extraction and both checks); relations by a later stage.
CREATE TABLE IF NOT EXISTS claims (
  id INTEGER PRIMARY KEY, citekey TEXT, claim TEXT, span TEXT, pid TEXT, figure TEXT,
  species TEXT, area TEXT, layer TEXT, cell_type TEXT, state_variable TEXT, direction TEXT,
  verified_span INTEGER, verified_support INTEGER, model TEXT, created TEXT,
  kind TEXT, cid TEXT, context_pids TEXT, span_note TEXT, support_verdict TEXT, support_problems TEXT,
  support_note TEXT, verifier TEXT, version TEXT);
CREATE TABLE IF NOT EXISTS claim_relations (
  claim_a INTEGER, claim_b INTEGER, relation TEXT, score REAL, evidence TEXT, source TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
""" + CANDIDATES_DDL


def migrate_papers(conn) -> None:
    """Add papers columns introduced after the table was first created (2026-11-21: version, parsed_file)."""
    have = {r[1] for r in conn.execute("PRAGMA table_info(papers)")}
    for col in ("version", "parsed_file"):
        if col not in have:
            conn.execute(f"ALTER TABLE papers ADD COLUMN {col} TEXT")
    conn.commit()


def drop_claims(conn, citekey: str) -> int:
    """Delete a paper's claims, its general findings and the relations that involve them; returns the number of
    claims."""
    ids = [r[0] for r in conn.execute("SELECT id FROM claims WHERE citekey = ?", (citekey,))]
    for cid in ids:
        conn.execute("DELETE FROM claim_relations WHERE claim_a = ? OR claim_b = ?", (cid, cid))
    conn.execute("DELETE FROM claims WHERE citekey = ?", (citekey,))
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'general_findings'").fetchone():
        conn.execute("DELETE FROM general_findings WHERE citekey = ?", (citekey,))
    return len(ids)


def paper_row(citekey: str, paper: Paper) -> dict:
    fm = frontmatter(SOURCES / f"{citekey}.md")
    return {
        "citekey": citekey, "title": fm.get("title", ""), "authors": fm.get("authors", ""),
        "year": int(fm["year"]) if fm.get("year", "").isdigit() else None, "journal": fm.get("journal", ""),
        "doi": fm.get("doi", "").lower(), "pmid": fm.get("pmid", ""), "pmcid": fm.get("pmcid", ""),
        "openalex": fm.get("openalex", ""), "cite": short_cite(fm.get("authors", ""), fm.get("year", "")),
        "species": fm.get("species", ""), "areas": fm.get("areas", ""),
        "state_variables": fm.get("state_variables", ""), "methods": fm.get("methods", ""),
        "evidence_basis": fm.get("evidence_basis", ""), "figures_status": fm.get("figures", ""),
        "source_page": f"wiki/sources/{citekey}.md", "built": time.strftime("%Y-%m-%d %H:%M"),
        "version": paper.version, "parsed_file": paper.xml,
    }


def delete_paper(conn, citekey: str) -> None:
    ids = [r[0] for r in conn.execute("SELECT id FROM passages WHERE citekey = ?", (citekey,))]
    for rid in ids:
        old = conn.execute("SELECT text, section, label FROM passages WHERE id = ?", (rid,)).fetchone()
        conn.execute("INSERT INTO passages_fts(passages_fts, rowid, text, section, label) VALUES('delete', ?, ?, ?, ?)",
                     (rid, old["text"], old["section"], old["label"]))
        conn.execute("DELETE FROM passages_vec WHERE rowid = ?", (rid,))
    for table in ("passages", "refs", "passage_refs", "passage_figs", "papers"):
        conn.execute(f"DELETE FROM {table} WHERE citekey = ?", (citekey,))


def embed_text(row) -> str:
    head = f"{row['label']}. " if row["label"] else ""
    return f"{row['section']}: {head}{row['text']}" if row["section"] else head + row["text"]


LONG_PASSAGE = 4000  # characters; longer passages are embedded a few at a time


def _encode(model, texts: list[str]):
    """Embed passages in full (not truncated), in batches of 64, except long ones, which go two at a time.
    The encoder pads each batch to its longest text, so a 27,000-character legend (otazu-2009, Supplementary Fig. 8)
    in a batch of 64 asked for 6 GB of GPU memory and stopped the build (2026-11-22)."""
    import numpy as np
    vecs = np.zeros((len(texts), EMBED_DIM), dtype="float32")
    for idx, size in (([i for i, t in enumerate(texts) if len(t) <= LONG_PASSAGE], 64),
                      ([i for i, t in enumerate(texts) if len(t) > LONG_PASSAGE], 2)):
        if idx:
            vecs[idx] = model.encode([texts[i] for i in idx], batch_size=size, normalize_embeddings=True)
    return vecs


def remove_paper(conn, citekey: str, old_version: str, why: str) -> None:
    with conn:
        n = drop_claims(conn, citekey)
        delete_paper(conn, citekey)
    print(f"  {citekey}: removed from the knowledge base ({old_version} rows, {n} claims); {why}")


def build(citekeys: list[str], embed: bool, full: bool = False) -> None:
    """full: the run covers the whole corpus, so papers already indexed are checked too (their page may be gone, or
    may now read a version with no XML)."""
    KB_DIR.mkdir(parents=True, exist_ok=True)
    conn = connect()
    conn.executescript(SCHEMA)
    migrate_papers(conn)
    from . import claims as claim_checks  # here, not at import: claims.py imports this module
    claim_cfg = claim_checks.settings()  # a broken claims file stops the build here, before any paper is touched
    claim_checks.migrate(conn)
    if full:
        citekeys = sorted({*citekeys, *(r[0] for r in conn.execute("SELECT citekey FROM papers"))})
    previous = conn.execute("SELECT value FROM meta WHERE key = 'embed_model'").fetchone()
    if embed and previous and previous[0] not in (EMBED_MODEL, "none"):
        # A new model means new vector dimensions: drop all vectors and re-embed every paper.
        print(f"  embedding model changed ({previous[0]} -> {EMBED_MODEL}); re-embedding the whole corpus")
        conn.execute("DROP TABLE passages_vec")
        conn.executescript(SCHEMA)
        citekeys = sorted({*citekeys, *(r[0] for r in conn.execute("SELECT citekey FROM papers"))})
    model = None
    skipped = []
    for key in citekeys:
        old = conn.execute("SELECT version FROM papers WHERE citekey = ?", (key,)).fetchone()
        old_version = (old["version"] or "published") if old else None  # rows built before 2026-11-21 are published
        if not (SOURCES / f"{key}.md").exists():
            if old:
                remove_paper(conn, key, old_version, "its source page no longer exists")
            else:
                skipped.append(key)
            continue
        paper = parse(key)
        if paper is None:
            if old:  # the page now reads a version with no XML: don't keep serving the other version's text
                remove_paper(conn, key, old_version, "no XML for the version its page was read from")
            else:
                skipped.append(key)
            continue
        with conn:
            if old and old_version != paper.version:
                n = drop_claims(conn, key)
                print(f"  {key}: version changed ({old_version} -> {paper.version}); {n} claims dropped")
            delete_paper(conn, key)
            row = paper_row(key, paper)
            conn.execute(f"INSERT INTO papers ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
            for order, p in enumerate(paper.passages):
                cur = conn.execute(
                    "INSERT INTO passages (pid, citekey, kind, section, label, text, image, ord) VALUES (?,?,?,?,?,?,?,?)",
                    (p.pid, key, p.kind, p.section, p.label, p.text, p.image, order))
                conn.execute("INSERT INTO passages_fts(rowid, text, section, label) VALUES (?, ?, ?, ?)",
                             (cur.lastrowid, p.text, p.section, p.label))
                anchor = p.pid.split(".")[0]  # chunk -> paragraph
                conn.executemany("INSERT INTO passage_refs VALUES (?, ?, ?)", [(anchor, key, r) for r in p.refs])
                conn.executemany("INSERT INTO passage_figs VALUES (?, ?, ?)", [(anchor, key, f) for f in p.figs])
            conn.executemany(
                "INSERT OR REPLACE INTO refs (citekey, ref_id, doi, pmid, title, year, source, text) VALUES (?,?,?,?,?,?,?,?)",
                [(key, r.ref_id, r.doi, r.pmid, r.title, r.year, r.source, r.text) for r in paper.references])
        # Same version, re-indexed: its claims' spans must still be in their passages (a parser change can move text).
        n_claims, failing = claim_checks.recheck(conn, key, claim_cfg)
        if failing:
            print(f"  {key}: {failing} of {n_claims} claims no longer pass the span check (litwik claims report {key})")
        if embed:
            if model is None:
                from sentence_transformers import SentenceTransformer
                model = SentenceTransformer(EMBED_MODEL, device="cuda")
            rows = conn.execute("SELECT id, section, label, text FROM passages WHERE citekey = ?", (key,)).fetchall()
            vecs = _encode(model, [embed_text(r) for r in rows])
            with conn:
                conn.executemany("INSERT INTO passages_vec(rowid, embedding) VALUES (?, ?)",
                                 [(r["id"], v.astype("float32").tobytes()) for r, v in zip(rows, vecs)])
        n = conn.execute("SELECT count(*) FROM passages WHERE citekey = ?", (key,)).fetchone()[0]
        print(f"  {key}: {n} passages, {len(paper.references)} refs")
    if skipped:
        print(f"  not indexed ({len(skipped)}): no source page, or no XML for the version its page was read from: "
              f"{', '.join(skipped)}")
    with conn:  # resolve citation edges inside the corpus (by DOI, then PMID)
        conn.execute("UPDATE refs SET target = (SELECT p.citekey FROM papers p WHERE p.doi != '' AND p.doi = refs.doi)")
        conn.execute("UPDATE refs SET target = (SELECT p.citekey FROM papers p WHERE p.pmid != '' AND p.pmid = refs.pmid) "
                     "WHERE target IS NULL AND pmid != ''")
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('embed_model', ?)", (EMBED_MODEL if embed else "none",))
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('built', ?)", (time.strftime("%Y-%m-%d %H:%M"),))
    stats = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("papers", "passages", "refs")}
    stats["corpus_citation_edges"] = conn.execute("SELECT count(*) FROM refs WHERE target IS NOT NULL").fetchone()[0]
    print(json.dumps(stats))


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the knowledge base.")
    parser.add_argument("citekeys", nargs="*")
    parser.add_argument("--no-embed", action="store_true")
    args = parser.parse_args()
    keys = args.citekeys or sorted(p.stem for p in SOURCES.glob("*.md"))
    print(f"building {len(keys)} papers into {DB_PATH}")
    build(keys, embed=not args.no_embed, full=not args.citekeys)
    return 0


if __name__ == "__main__":
    sys.exit(main())

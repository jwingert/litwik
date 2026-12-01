"""Build (or rebuild) the knowledge base from the vault. Everything here is derived; raw/ is truth.

Usage:
  litwik build                 rebuild every paper with a source page; remove papers whose page is gone
                                           or whose page's version has no XML (PDF-only papers are not indexed yet)
                               A paper indexed ahead of the wiki (ahead.py: no source page, `source_page` empty) is
                               left as it is; `litwik ahead index` builds those.
  litwik build <citekey> ...   rebuild only these papers
  litwik build --no-embed      make no vectors in this run: its papers are found by their words until a run that does
  litwik build --index-only    parse nothing: bring the full-text index, the vectors and the paper index up to date with
                               the passages already there (after a change to how they are made, or a failed run)
  litwik build --mark [<citekey> ...]
                               parse, and build nothing: give the passages already there the kinds that keep them out of
                               the search (below), in all papers or these

Writes the wiki's database (`[kb]` in wiki.toml; keep it outside Google Drive, because sync can corrupt a live
SQLite file). Safe to rerun: each paper's rows are replaced as a unit. A run from the command line that parses papers
ends by writing where each work stands to the table work_status (status.py).

Each paper is indexed from the version its source page was read from (parse.py); papers.version
records it. When that version changes (a preprint page re-read from the version of record), the
paper's claims are dropped, because passage IDs then point at different text. When the page's
version has no XML, the paper's old rows are removed rather than left serving the other version.

A passage is indexed for full-text search and embedded with a line saying which paper it is from (passagetext.py). Its
vector is kept by vectors.py. Every run ends by making the vectors that are missing (a run that stopped half way, or
another model or text since) and by bringing the paper index (paperindex.py) up to date.

Passages that are not the paper's own text, or not about its work (owntext.py: reviews, replies and forms; back matter),
are rows like any other, read by their IDs, with no full-text entry and no vector: no search returns them. The run says,
paper by paper, which files and sections it took for such. [search] leave_out in wiki.toml says which kinds; after a
change of it, --index-only takes out or puts back what it names. --mark gives the passages of an older index their
kinds without building anything again.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from . import paperindex, vectors
from .common import CANDIDATES_DDL, DB_PATH, EMBED_MODEL, KB_DIR, SOURCES, WIKI, connect, frontmatter, short_cite
from .owntext import MARKED
from .parse import Paper, SupplementUnread, parse
from .passagetext import CONTEXT, embed_text, paper_context

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS papers (
  citekey TEXT PRIMARY KEY, title TEXT, authors TEXT, year INTEGER, journal TEXT, doi TEXT, pmid TEXT,
  pmcid TEXT, openalex TEXT, cite TEXT, species TEXT, areas TEXT, state_variables TEXT, methods TEXT,
  evidence_basis TEXT, figures_status TEXT, source_page TEXT, built TEXT, version TEXT, parsed_file TEXT);
CREATE TABLE IF NOT EXISTS passages (
  id INTEGER PRIMARY KEY, pid TEXT UNIQUE, citekey TEXT, kind TEXT, section TEXT, label TEXT,
  text TEXT, image TEXT, ord INTEGER, was TEXT);
CREATE INDEX IF NOT EXISTS passages_citekey ON passages(citekey);
CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(
  text, section, label, context, content='', contentless_delete=1, tokenize='porter unicode61');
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
-- a reference is resolved to the paper that has its DOI or PMID: with thousands of papers, not by reading them all
CREATE INDEX IF NOT EXISTS papers_doi ON papers(doi);
CREATE INDEX IF NOT EXISTS papers_pmid ON papers(pmid);
{vectors.ddl("passage")}""" + CANDIDATES_DDL


def migrate_papers(conn) -> None:
    """Add columns introduced after the tables were first created (2026-11-21: papers.version, parsed_file; 2026-11-24:
    passages.was, the passage a text stood in before the parser changed)."""
    for table, cols in (("papers", ("version", "parsed_file")), ("passages", ("was",))):
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col in cols:
            if have and col not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
    conn.commit()


def migrate_index(conn) -> None:
    """Bring a knowledge base made before 2026-11-23 to the full-text table that also matches a passage's paper (its
    `context` column). The passages are untouched; the table is made again from them."""
    if "context" in [r[1] for r in conn.execute("PRAGMA table_info(passages_fts)")]:
        return
    n = conn.execute("SELECT count(*) FROM passages").fetchone()[0]
    print(f"  full-text index: made again with each passage's paper ({n} passages)")
    contexts = {r["citekey"]: paper_context(r["title"], r["cite"], r["species"], r["areas"]) for r in conn.execute("SELECT * FROM papers")}
    rows = conn.execute(f"SELECT id, citekey, text, section, label FROM passages WHERE {WIKI.searched()}").fetchall()
    ddl = next(x for x in SCHEMA.split(";") if "passages_fts" in x)
    with conn:
        conn.execute("DROP TABLE passages_fts")
        conn.execute(ddl)
        conn.executemany("INSERT INTO passages_fts (rowid, text, section, label, context) VALUES (?, ?, ?, ?, ?)",
                         ((r["id"], r["text"], r["section"], r["label"], contexts.get(r["citekey"], "")) for r in rows))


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


def put_paper(conn, key: str, row: dict, paper: Paper) -> None:
    """Replace a paper's rows: its `papers` row, its passages with their full-text entries, and its references. The
    caller holds the transaction. The vectors are made afterwards (embed_paper, or finish for all that are missing)."""
    delete_paper(conn, key)
    context = paper_context(row["title"], row["cite"], row["species"], row["areas"])
    conn.execute(f"INSERT INTO papers ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
    for order, p in enumerate(paper.passages):
        cur = conn.execute(
            "INSERT INTO passages (pid, citekey, kind, section, label, text, image, ord, was) VALUES (?,?,?,?,?,?,?,?,?)",
            (p.pid, key, p.kind, p.section, p.label, p.text, p.image, order, p.was or None))
        if p.kind not in WIKI.left_out:
            conn.execute("INSERT INTO passages_fts(rowid, text, section, label, context) VALUES (?, ?, ?, ?, ?)",
                         (cur.lastrowid, p.text, p.section, p.label, context))
        anchor = p.pid.split(".")[0]  # chunk -> paragraph
        conn.executemany("INSERT INTO passage_refs VALUES (?, ?, ?)", [(anchor, key, r) for r in p.refs])
        conn.executemany("INSERT INTO passage_figs VALUES (?, ?, ?)", [(anchor, key, f) for f in p.figs])
    conn.executemany(
        "INSERT OR REPLACE INTO refs (citekey, ref_id, doi, pmid, title, year, source, text) VALUES (?,?,?,?,?,?,?,?)",
        [(key, r.ref_id, r.doi, r.pmid, r.title, r.year, r.source, r.text) for r in paper.references])


def say_left_out(key: str, paper: Paper) -> None:
    """What of a paper's files is not its own text and is not searched, in the run's output. (Back matter is only
    counted: nearly every paper has some.)"""
    if paper.left_out:
        print(f"  {key}: not searched, not the paper's own text: {'; '.join(str(x) for x in paper.left_out)}", flush=True)


def resolve_refs(conn) -> None:
    """Citation edges inside the corpus: each reference's `target` is the paper that has its DOI, else its PMID."""
    with conn:
        conn.execute("UPDATE refs SET target = (SELECT p.citekey FROM papers p WHERE p.doi != '' AND p.doi = refs.doi)")
        conn.execute("UPDATE refs SET target = (SELECT p.citekey FROM papers p WHERE p.pmid != '' AND p.pmid = refs.pmid) "
                     "WHERE target IS NULL AND pmid != ''")


def take_out(conn, ids: list[int]) -> None:
    """Take these passages out of the search: their full-text entries and their vectors. The caller holds the transaction."""
    conn.executemany("DELETE FROM passages_fts WHERE rowid = ?", [(rid,) for rid in ids])
    vectors.drop(conn, "passage", ids)
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'passages_vec'").fetchone():
        # vectors as they were kept until 2026-11-23: a program that still reads them must not find these rows, nor
        # later other passages under their ids
        conn.executemany("DELETE FROM passages_vec WHERE rowid = ?", [(rid,) for rid in ids])


def settle(conn) -> tuple[int, int]:
    """Make the full-text table and the vectors hold the passages this wiki searches and no others: (taken out, put
    back). The vectors of those put back are made by finish_vectors."""
    entries = {r[0] for r in conn.execute("SELECT id FROM passages_fts_docsize")}
    vecs = {r[0] for r in conn.execute("SELECT id FROM passage_codes")}
    out, back = [], []
    for rid, searched in conn.execute(f"SELECT id, {WIKI.searched()} FROM passages"):
        if not searched and (rid in entries or rid in vecs):
            out.append(rid)
        elif searched and rid not in entries:
            back.append(rid)
    with conn:
        take_out(conn, out)
        contexts: dict[str, str] = {}
        for rid in back:
            r = conn.execute("SELECT citekey, text, section, label FROM passages WHERE id = ?", (rid,)).fetchone()
            if r["citekey"] not in contexts:
                pa = conn.execute("SELECT title, cite, species, areas FROM papers WHERE citekey = ?", (r["citekey"],)).fetchone()
                contexts[r["citekey"]] = paper_context(pa["title"], pa["cite"], pa["species"], pa["areas"]) if pa else ""
            conn.execute("INSERT INTO passages_fts(rowid, text, section, label, context) VALUES (?, ?, ?, ?, ?)",
                         (rid, r["text"], r["section"], r["label"], contexts[r["citekey"]]))
    return len(out), len(back)


def delete_paper(conn, citekey: str) -> None:
    take_out(conn, [r[0] for r in conn.execute("SELECT id FROM passages WHERE citekey = ?", (citekey,))])
    for table in ("passages", "refs", "passage_refs", "passage_figs", "papers") + (("supp_readers",) if has_readers(conn) else ()):
        conn.execute(f"DELETE FROM {table} WHERE citekey = ?", (citekey,))


def has_readers(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'supp_readers'").fetchone() is not None


def supplement_reader(conn, citekey: str) -> str:
    """The pdftotext a paper's PDF supplements were read with: "poppler" where recorded, else "xpdf" (every paper indexed
    before 2026-12-01, and every one indexed where Xpdf was found). parse.supplement_reader reads it with the same one
    again, or not at all: the other lays the text out otherwise, and the claims citing those passages would lose their
    words. The table is made only when a paper is first read with Poppler, so a builder with Xpdf never has it."""
    if not has_readers(conn):
        return "xpdf"
    row = conn.execute("SELECT reader FROM supp_readers WHERE citekey = ?", (citekey,)).fetchone()
    return row[0] if row else "xpdf"


def record_reader(conn, citekey: str, reader: str) -> None:
    """Note a paper's supplement reader after put_paper (which cleared it): only Poppler's needs a row. The caller holds
    the transaction."""
    if reader == "poppler":
        conn.execute("CREATE TABLE IF NOT EXISTS supp_readers (citekey TEXT PRIMARY KEY, reader TEXT)")
        conn.execute("INSERT OR REPLACE INTO supp_readers VALUES (?, ?)", (citekey, reader))


def missing_vectors(conn) -> dict[str, int]:
    """Papers with passages to search that have no vector, and how many each."""
    return dict(conn.execute("SELECT p.citekey, count(*) FROM passages p LEFT JOIN passage_codes c ON c.id = p.id "
                             f"WHERE c.id IS NULL AND {WIKI.searched('p.kind')} GROUP BY p.citekey ORDER BY p.citekey").fetchall())


def embed_paper(conn, citekey: str, encode=None, missing: bool = False) -> int:
    """Make a paper's passage vectors (with `missing`, only those there are none of); returns how many. `encode` (texts
    -> vectors) stands in for the model."""
    if encode is None:
        from .search import encode_passages as encode
    pa = conn.execute("SELECT * FROM papers WHERE citekey = ?", (citekey,)).fetchone()
    context = paper_context(pa["title"], pa["cite"], pa["species"], pa["areas"])
    rows = conn.execute(f"SELECT id, section, label, text FROM passages WHERE citekey = ? AND {WIKI.searched()}"
                        f"{' AND id NOT IN (SELECT id FROM passage_codes)' if missing else ''} ORDER BY id", (citekey,)).fetchall()
    if rows:
        vecs = encode([embed_text(r, context) for r in rows])
        with conn:
            vectors.put(conn, "passage", [r["id"] for r in rows], vecs)
    return len(rows)


def forget_stale(conn, embed: bool) -> None:
    """Delete the vectors when all of them have to be made again: another model, or another text than is embedded now.
    finish_vectors makes them."""
    if not embed:
        return
    meta = dict(conn.execute("SELECT key, value FROM meta WHERE key IN ('embed_model', 'embed_text')").fetchall())
    why = ""
    if meta.get("embed_model", "none") not in (EMBED_MODEL, "none"):
        why = f"embedding model changed ({meta['embed_model']} -> {EMBED_MODEL})"
    elif meta.get("embed_text", CONTEXT) != CONTEXT:
        why = f"the text that is embedded changed ({meta['embed_text']} -> {CONTEXT})"
    with conn:
        if why:
            print(f"  {why}; every passage is embedded again")
            conn.execute("DELETE FROM passage_codes")
            conn.execute("DELETE FROM passage_vecs")
            vectors.stamp(conn, "passage")
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('embed_text', ?)", (CONTEXT,))


def finish_vectors(conn, encode=None) -> int:
    """Embed every passage that has no vector; returns how many papers that took."""
    left = missing_vectors(conn)
    if left:
        print(f"  embedding {sum(left.values())} passages of {len(left)} papers that have no vectors", flush=True)
    for n, key in enumerate(left, 1):
        embed_paper(conn, key, encode, missing=True)
        if n % 25 == 0 or n == len(left):
            print(f"    {n} of {len(left)} papers", flush=True)
    return len(left)


def finish(conn, citekeys: list[str] | None, embed: bool, encode=None) -> None:
    """What every run ends with: the vectors that are missing, and the paper index (of these papers; None: all). A run
    without embeddings makes none and leaves those there are in use."""
    from .search import has_vectors  # here: building needs the search only now

    if embed:
        finish_vectors(conn, encode)
    if embed or has_vectors(conn) is None:
        with conn:
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('embed_model', ?)", (EMBED_MODEL if embed else "none",))
    try:
        done = paperindex.update(citekeys, embed=embed, conn=conn, encode=encode)
        print(f"  paper index: {done['indexed']} papers done, {done['documents']} documents in all")
    except Exception as exc:  # noqa: BLE001 - the passages are searchable without it; the next run catches up
        print(f"  paper index not updated ({exc.__class__.__name__}: {exc}); run litwik paperindex")


def index_only(embed: bool = True, encode=None) -> None:
    """The indexes brought up to date with the passages in the database, without parsing anything."""
    conn = connect()
    conn.executescript(SCHEMA)
    migrate_papers(conn)
    migrate_index(conn)
    out, back = settle(conn)
    if out or back:
        print(f"  the search: {out} passages taken out, {back} put back (kinds left out: {', '.join(WIKI.left_out) or 'none'})")
    forget_stale(conn, embed)
    finish(conn, None, embed, encode)


def remove_paper(conn, citekey: str, old_version: str, why: str) -> None:
    with conn:
        n = drop_claims(conn, citekey)
        delete_paper(conn, citekey)
        paperindex.drop(conn, citekey)
    print(f"  {citekey}: removed from the knowledge base ({old_version} rows, {n} claims); {why}")


def build(citekeys: list[str], embed: bool, full: bool = False, encode=None) -> None:
    """full: the run covers the whole corpus, so papers already indexed are checked too (their page may be gone, or
    may now read a version with no XML)."""
    KB_DIR.mkdir(parents=True, exist_ok=True)
    conn = connect()
    conn.executescript(SCHEMA)
    migrate_papers(conn)
    migrate_index(conn)
    from . import claims as claim_checks  # here, not at import: claims.py imports this module
    claim_cfg = claim_checks.settings()  # a broken claims file stops the build here, before any paper is touched
    claim_checks.migrate(conn)
    if full:  # (a paper indexed ahead of the wiki has no source page and never had one: `litwik ahead` keeps those)
        citekeys = sorted({*citekeys, *(r[0] for r in conn.execute("SELECT citekey FROM papers WHERE coalesce(source_page, '') != ''"))})
    forget_stale(conn, embed)
    skipped, kept = [], []
    for key in citekeys:
        old = conn.execute("SELECT version, source_page FROM papers WHERE citekey = ?", (key,)).fetchone()
        old_version = (old["version"] or "published") if old else None  # rows built before 2026-11-21 are published
        if not (SOURCES / f"{key}.md").exists():
            if old and not (old["source_page"] or ""):
                print(f"  {key}: indexed ahead of the wiki, left as it is (litwik ahead index --all rebuilds those)")
            elif old:
                remove_paper(conn, key, old_version, "its source page no longer exists")
            else:
                skipped.append(key)
            continue
        try:
            paper = parse(key, strict=old is not None, was=supplement_reader(conn, key))
        except SupplementUnread as exc:  # its passages stay as they were, under the IDs its claims cite
            print(f"  {key}: not built again, kept as it was ({exc}); a later build tries it again")
            kept.append(key)
            continue
        if paper is None:
            if old:  # the page now reads a version with no XML: don't keep serving the other version's text
                remove_paper(conn, key, old_version, "no XML for the version its page was read from")
            else:
                skipped.append(key)
            continue
        say_left_out(key, paper)
        with conn:
            if old and old_version != paper.version:
                n = drop_claims(conn, key)
                print(f"  {key}: version changed ({old_version} -> {paper.version}); {n} claims dropped")
            put_paper(conn, key, paper_row(key, paper), paper)
            record_reader(conn, key, paper.supp_reader)
        # Same version, re-indexed: its claims' spans must still be in their passages (a parser change can move text).
        n_claims, failing = claim_checks.recheck(conn, key, claim_cfg)
        if failing:
            print(f"  {key}: {failing} of {n_claims} claims no longer pass the span check (litwik claims report {key})")
        if embed:
            embed_paper(conn, key, encode)
        n = len(paper.passages)
        out = sum(p.kind in WIKI.left_out for p in paper.passages)
        print(f"  {key}: {n} passages{f' ({out} not searched)' if out else ''}, {len(paper.references)} refs")
    if skipped:
        print(f"  not indexed ({len(skipped)}): no source page, or no XML for the version its page was read from: "
              f"{', '.join(skipped)}")
    if kept:
        print(f"  not built again ({len(kept)}), kept as they were: a supplement could not be read as before "
              f"(too slow, or not the pdftotext that read it first; see the lines above): {', '.join(kept)}")
    resolve_refs(conn)
    with conn:
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('built', ?)", (time.strftime("%Y-%m-%d %H:%M"),))
    finish(conn, None if full else citekeys, embed, encode)
    stats = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("papers", "passages", "refs")}
    stats["corpus_citation_edges"] = conn.execute("SELECT count(*) FROM refs WHERE target IS NOT NULL").fetchone()[0]
    print(json.dumps(stats))


def mark(citekeys: list[str] | None = None) -> dict[str, int]:
    """Give the passages already there the kinds the parser gives them now, and take out of the search, or put back,
    what that changes; nothing is built or embedded again and no claim is touched. Marked passages that a build of
    2026-11-24 had dropped come back under their IDs. A passage whose text the parser reads otherwise now keeps its text
    (and takes its kind): `litwik build` gives it the new one."""
    from . import ahead  # here, not at import: ahead.py is built on this module

    conn = connect()
    conn.executescript(SCHEMA)
    migrate_papers(conn)
    migrate_index(conn)
    known = {r["citekey"]: r for r in conn.execute("SELECT citekey, source_page, version FROM papers")}
    unknown = sorted(set(citekeys or []) - set(known))
    if unknown:
        print(f"  not in the knowledge base: {', '.join(unknown)}")
    counts = {"papers": 0, "changed": 0, "marked": 0, "unmarked": 0, "back again": 0}
    differing: dict[str, int] = {}
    unread, kept = [], []
    for key in sorted(known) if not citekeys else [k for k in citekeys if k in known]:
        try:
            paper = parse(key, strict=True, was=supplement_reader(conn, key)) if known[key]["source_page"] else ahead.parsed(conn, key)
        except SupplementUnread as exc:
            print(f"  {key}: left as it is ({exc})")
            kept.append(key)
            continue
        if paper is None or paper.version != (known[key]["version"] or "published"):  # (the other version's text is another text)
            unread.append(key)
            continue
        counts["papers"] += 1
        here = {r["pid"]: r for r in conn.execute("SELECT id, pid, kind, text FROM passages WHERE citekey = ?", (key,))}
        now = {p.pid: p for p in paper.passages}
        changes = [(p.kind, here[p.pid]["id"]) for p in paper.passages if p.pid in here and here[p.pid]["kind"] != p.kind
                   and (p.kind in MARKED or here[p.pid]["kind"] in MARKED)]
        lost = [p for p in paper.passages if p.pid not in here and p.kind in MARKED]
        others = [pid for pid, p in now.items() if p.kind not in MARKED and (pid not in here or here[pid]["text"] != p.text)] + [pid for pid in here if pid not in now]
        if others:
            differing[key] = len(others)
        with conn:
            conn.executemany("UPDATE passages SET kind = ? WHERE id = ?", changes)
            for p in lost:
                conn.execute("INSERT INTO passages (pid, citekey, kind, section, label, text, image, ord, was) VALUES (?,?,?,?,?,?,?,?,?)",
                             (p.pid, key, p.kind, p.section, p.label, p.text, p.image, 0, p.was or None))
                anchor = p.pid.split(".")[0]
                conn.executemany("INSERT INTO passage_refs VALUES (?, ?, ?)", [(anchor, key, r) for r in p.refs])
                conn.executemany("INSERT INTO passage_figs VALUES (?, ?, ?)", [(anchor, key, f) for f in p.figs])
            if lost:  # the document's order, with those back in their places; one the parser does not give follows its neighbour
                place = {pid: n for n, pid in enumerate(now)}
                at, order = -1.0, []
                for pid, rid in conn.execute("SELECT pid, id FROM passages WHERE citekey = ? ORDER BY ord, id", (key,)).fetchall():
                    at = float(place[pid]) if pid in place else at + 0.001
                    order.append((at, rid))
                conn.executemany("UPDATE passages SET ord = ? WHERE id = ?", [(n, rid) for n, (_, rid) in enumerate(sorted(order))])
        counts["changed"] += bool(changes or lost)
        counts["marked"] += sum(k in MARKED for k, _ in changes)
        counts["unmarked"] += sum(k not in MARKED for k, _ in changes)
        counts["back again"] += len(lost)
        said = [x for x in paper.left_out if not x.what.startswith("a copy")]
        if said and (changes or lost):
            print(f"  {key}: not searched, not the paper's own text: {'; '.join(str(x) for x in said)}", flush=True)
    out, back = settle(conn)
    print(f"  {counts['papers']} papers read: {counts['marked']} passages marked, {counts['back again']} back under their IDs, {counts['unmarked']} no longer marked, "
          f"in {counts['changed']} papers; taken out of the search {out}, put back {back} (kinds left out: {', '.join(WIKI.left_out) or 'none'})")
    if unread:
        print(f"  left as they are ({len(unread)}): no file of the version that is indexed: {', '.join(unread)}")
    if kept:
        print(f"  left as they are ({len(kept)}): a supplement's reader took too long: {', '.join(kept)}")
    if differing:
        print(f"  the parser reads {sum(differing.values())} passages of {len(differing)} papers otherwise than they are stored, which is left as it is (litwik build, or "
              f"litwik ahead index, of these papers): {', '.join(f'{k} {n}' for k, n in sorted(differing.items()))}")
    return counts | {"out": out, "back": back, "differing": len(differing)}


def write_status() -> None:
    """Where each work now stands, written to the table work_status once a build has changed what is indexed
    (status.py). Only that table: recording a citekey on a candidates row stays with `litwik status sync`."""
    try:
        from . import status  # here, not at import: status reads the wiki's pages and files
        from .common import WIKI
        done = status.sync(WIKI, record=False)
        behind = (f"; {done['citekeys_missing']} works have a page and no citekey on their record (litwik status sync)"
                  if done["citekeys_missing"] else "")
        print(f"  status of {done['works']} works written to work_status{behind}")
    except Exception as exc:  # noqa: BLE001 - the index is built; the status can be written at any time
        print(f"  status not written ({exc.__class__.__name__}: {exc}); run litwik status sync")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the knowledge base.")
    parser.add_argument("citekeys", nargs="*")
    parser.add_argument("--no-embed", action="store_true")
    parser.add_argument("--index-only", action="store_true", help="parse nothing: bring the indexes up to date with the passages already there")
    parser.add_argument("--mark", action="store_true", help="build nothing: mark what of the passages already there is not the paper's own text or is back "
                                                            "matter, and leave it out of the search")
    args = parser.parse_args()
    if args.mark:
        print(f"marking passages in {DB_PATH}")
        if mark(args.citekeys or None)["back"]:  # what was put back has no vector yet
            index_only(embed=not args.no_embed)
        write_status()
        return 0
    if args.index_only:
        print(f"bringing the indexes in {DB_PATH} up to date")
        index_only(embed=not args.no_embed)
        return 0
    keys = args.citekeys or sorted(p.stem for p in SOURCES.glob("*.md"))
    print(f"building {len(keys)} papers into {DB_PATH}")
    build(keys, embed=not args.no_embed, full=not args.citekeys)
    write_status()
    return 0


if __name__ == "__main__":
    sys.exit(main())

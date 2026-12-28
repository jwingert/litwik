"""Shared paths and database helpers for the knowledge base (CLAUDE.md section 9)."""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

from . import config
from .config import EMBED_MODELS, active
from .dbio import connect, figure_path  # noqa: F401 - opened and found here for every caller (dbio.py)

WIKI = active()  # the wiki this process works on (config.py); read once, at import
VAULT = WIKI.root
RAW = VAULT / "raw"
PAPERS = RAW / "papers"
ASSETS = RAW / "assets"
SOURCES = VAULT / "wiki" / "sources"
KB_DIR = WIKI.kb_dir
DB_PATH = WIKI.db_path
os.environ.setdefault("HF_HOME", str(WIKI.hf_home))

# Chosen 2026-11-18 on the 50-question gold set (top-10 0.92 with fused reranking). Qwen3 also
# reads up to 32k tokens per passage, where bge truncates at 512, which matters for long legends.
EMBED_MODEL = WIKI.embed_model
if EMBED_MODEL not in EMBED_MODELS:
    raise SystemExit(f"{WIKI.config_path}: embedding model '{EMBED_MODEL}' is not one this code knows how to "
                     f"query ({', '.join(EMBED_MODELS)}); add it to EMBED_MODELS in config.py")
EMBED_DIM, QUERY_STYLE = EMBED_MODELS[EMBED_MODEL]
RERANK_MODEL = WIKI.rerank_model

DISCOVERY = VAULT / "discovery"  # audit record of every candidate decision (synced with the vault)
CANDIDATES_DDL = """
CREATE TABLE IF NOT EXISTS candidates (
  openalex TEXT PRIMARY KEY, doi TEXT, pmid TEXT, pmcid TEXT, title TEXT, abstract TEXT, year INTEGER,
  venue TEXT, type TEXT, cited_by INTEGER, first_author TEXT, oa_status TEXT, oa_pdf TEXT,
  found_via TEXT, round INTEGER, score REAL, status TEXT, audit INTEGER DEFAULT 0, audit_of TEXT,
  decision TEXT, reason TEXT, themes TEXT, species TEXT, areas TEXT, paper_kind TEXT, screened_by TEXT,
  expanded INTEGER DEFAULT 0, citekey TEXT, updated TEXT, duplicate_of TEXT, dup_relation TEXT, added TEXT, links_checked TEXT);
CREATE INDEX IF NOT EXISTS candidates_status ON candidates(status);
"""
# audit = 1 marks a random sample drawn below a screening cut; audit_of names the cut: 'prefilter' (embedding
# prefilter, discover.py) or 'jev' (Jev in-scope verdict, facets.py shortlist; score holds Jev's probability).
# added is the day the record came in (set by a trigger, migrate_candidates; '' = before days were kept), links_checked
# the day its citing works were last looked up (snowball.py links).

# Every author of a candidate record, in the paper's order and as the source spells them (the candidates table itself has
# room for the first author only). `authors` is a JSON list of names. `source` says where the list is from: openalex,
# europepmc, paper (the paper's own list, from its index entry), or none (asked, and no source had one). Names are text,
# not people: nothing here says that two spellings are one author, or that one spelling is two.
AUTHORS_DDL = """CREATE TABLE IF NOT EXISTS work_authors (openalex TEXT PRIMARY KEY, authors TEXT NOT NULL, source TEXT,
  updated TEXT);"""

# Preprint -> published-version links. Sources: 'epmc' and 'crossref' (publisher links), 'openalex' (the preprint DOI
# is filed under its published version's work: DOI only), 'openalex-copy' (filed under another server's copy, which is
# not a published version), 'openalex-upgrade' (our ingested preprint is itself the merged work: flags the page), all
# from dedupe.py links; and 'page-upgrade', written by discover.py seed when a page moves to its version of record.
# A row with a DOI or PMID is a dedupe edge to the records in the table that carry it (an openalex* edge yields to a
# checker verdict, and goes to the checkers when Jev scores it below merge_at). apply adds a missing published version
# for the other sources, but not for a copy or an upgrade row. A row with neither records a lookup that found nothing;
# links asks again about that preprint on every run.
LINKS_DDL = """CREATE TABLE IF NOT EXISTS preprint_links (preprint TEXT, published_doi TEXT, published_pmid TEXT,
  source TEXT, at TEXT, PRIMARY KEY (preprint, published_doi, published_pmid, source));"""


def migrate_candidates(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the candidates table was first created."""
    have = {r[1] for r in conn.execute("PRAGMA table_info(candidates)")}
    if not have:
        return
    if "audit_of" not in have:
        conn.execute("ALTER TABLE candidates ADD COLUMN audit_of TEXT")
        # Samples drawn before 2026-11-20 came from the round-1 prefilter; the Jev cut's sample was screened as snow3.
        conn.execute("UPDATE candidates SET audit_of = CASE WHEN screened_by LIKE 'snow3-%' THEN 'jev' "
                     "ELSE 'prefilter' END WHERE audit = 1")
    # duplicate_of points a record at the record kept for the same work (dedupe.py); dup_relation says how
    # they relate: preprint, preprint-version, same-record, correction, conference-abstract, repository-copy, translation,
    # or published-version (a published article whose work stays kept as an already-ingested preprint; apply flags it)
    for col in ("duplicate_of", "dup_relation"):
        if col not in have:
            conn.execute(f"ALTER TABLE candidates ADD COLUMN {col} TEXT")
    if "links_checked" not in have:
        conn.execute("ALTER TABLE candidates ADD COLUMN links_checked TEXT")
    if "added" not in have:
        conn.execute("ALTER TABLE candidates ADD COLUMN added TEXT")
        # '' and not NULL: a record copied from one of these (dedupe.split_preprint) is then not dated today
        conn.execute("UPDATE candidates SET added = ''")
    conn.execute("CREATE TRIGGER IF NOT EXISTS candidates_added AFTER INSERT ON candidates WHEN NEW.added IS NULL "
                 "BEGIN UPDATE candidates SET added = date('now', 'localtime') WHERE rowid = NEW.rowid; END")
    conn.execute("CREATE INDEX IF NOT EXISTS candidates_duplicate_of ON candidates(duplicate_of)")
    conn.commit()


def figure_value(path: Path, assets: Path | None = None) -> str:
    """What passages.image stores for a figure file under raw/assets: its path relative to raw/assets, with forward
    slashes."""
    return Path(path).relative_to(ASSETS if assets is None else assets).as_posix()

from .programs import POPPLER_GLOB, tool  # noqa: E402,F401 - where outside programs are found (programs.py)


def frontmatter(path: Path) -> dict[str, str]:
    """Top-level `key: value` pairs of a wiki page's YAML frontmatter, values as raw strings."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    fields = {}
    for line in text[3:end].splitlines():
        m = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
        if m:
            fields[m.group(1)] = m.group(2).strip().strip('"')
    return fields


def short_cite(authors: str, year: str | int) -> str:
    """'[Schneider DM, Nelson A]' + 2014 -> 'Schneider 2014'; three or more authors get 'et al.'"""
    names = [a.strip() for a in authors.strip("[]").split(",") if a.strip()]
    if not names:
        return str(year)
    first = names[0].split()[0]
    if len(names) == 2:
        return f"{first} & {names[1].split()[0]} {year}"
    return f"{first}{' et al.' if len(names) > 2 else ''} {year}"

"""Shared paths and database helpers for the knowledge base (CLAUDE.md section 9)."""

from __future__ import annotations

import os
import re
import sqlite3
import urllib.parse
from pathlib import Path

from . import config
from .config import active

WIKI = active()  # the wiki this process works on (config.py); read once, at import
VAULT = WIKI.root
RAW = VAULT / "raw"
PAPERS = RAW / "papers"
ASSETS = RAW / "assets"
SOURCES = VAULT / "wiki" / "sources"
KB_DIR = WIKI.kb_dir
DB_PATH = WIKI.db_path
os.environ.setdefault("HF_HOME", str(WIKI.hf_home))

# Embedding models: dimension and how queries are marked (prefix string, or a named prompt).
EMBED_MODELS = {
    "BAAI/bge-base-en-v1.5": (768, {"prefix": "Represent this sentence for searching relevant passages: "}),
    "BAAI/bge-large-en-v1.5": (1024, {"prefix": "Represent this sentence for searching relevant passages: "}),
    "Qwen/Qwen3-Embedding-0.6B": (1024, {"prompt_name": "query"}),
}
# Chosen 2026-11-18 on the 50-question gold set (top-10 0.92 with fused reranking). Qwen3 also
# reads up to 32k tokens per passage, where bge truncates at 512, which matters for long legends.
EMBED_MODEL = WIKI.embed_model
if EMBED_MODEL not in EMBED_MODELS:
    raise SystemExit(f"{WIKI.config_path}: embedding model '{EMBED_MODEL}' is not one this code knows how to "
                     f"query ({', '.join(EMBED_MODELS)}); add it to EMBED_MODELS in common.py")
EMBED_DIM, QUERY_STYLE = EMBED_MODELS[EMBED_MODEL]
RERANK_MODEL = WIKI.rerank_model

DISCOVERY = VAULT / "discovery"  # audit record of every candidate decision (synced with the vault)
CANDIDATES_DDL = """
CREATE TABLE IF NOT EXISTS candidates (
  openalex TEXT PRIMARY KEY, doi TEXT, pmid TEXT, pmcid TEXT, title TEXT, abstract TEXT, year INTEGER,
  venue TEXT, type TEXT, cited_by INTEGER, first_author TEXT, oa_status TEXT, oa_pdf TEXT,
  found_via TEXT, round INTEGER, score REAL, status TEXT, audit INTEGER DEFAULT 0, audit_of TEXT,
  decision TEXT, reason TEXT, themes TEXT, species TEXT, areas TEXT, paper_kind TEXT, screened_by TEXT,
  expanded INTEGER DEFAULT 0, citekey TEXT, updated TEXT, duplicate_of TEXT, dup_relation TEXT);
CREATE INDEX IF NOT EXISTS candidates_status ON candidates(status);
"""
# audit = 1 marks a random sample drawn below a screening cut; audit_of names the cut: 'prefilter' (embedding
# prefilter, discover.py) or 'jev' (Jev in-scope verdict, facets.py shortlist; score holds Jev's probability).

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
    conn.execute("CREATE INDEX IF NOT EXISTS candidates_duplicate_of ON candidates(duplicate_of)")
    conn.commit()


# passages.image names a figure's file. Since 2026-12-01 it is stored relative to the wiki's raw/assets with forward
# slashes ("<citekey>/<citekey>-fig2.jpg"), so a database copied to another machine or system still finds its figures.
# Older rows hold the absolute path of the machine that built them (C:\Users\...\raw\assets\...); figure_path reads both.
_ABSOLUTE = re.compile(r"^(?:[A-Za-z]:[\\/]|[\\/])")  # a Windows or POSIX absolute path, on either system
_IN_ASSETS = re.compile(r"^.*[\\/]raw[\\/]assets[\\/](.+)$", re.I)


def figure_path(stored: str | None, assets: Path | None = None) -> Path | None:
    """The file a stored passages.image value names, for the wiki whose raw/assets is `assets` (default: this process's
    wiki; a service serving several wikis passes the right one). A relative value is under raw/assets. An absolute
    value with a raw/assets segment (either kind of slash) is first moved onto this wiki's raw/assets, and that file
    wins when it is there: a stale copy left in the old folder (the G: vault after the move, or the original of a
    local clone) must not be read in place of the active wiki's own file. The stored path itself is used only when the
    moved one is missing and the stored one exists. None for an empty value or a path that climbs out with '..'. The
    file may still be missing: callers check."""
    if not stored:
        return None
    assets = ASSETS if assets is None else assets
    text = str(stored)
    if _ABSOLUTE.match(text):
        m = _IN_ASSETS.match(text)
        if not m:
            return Path(text)
        mapped = _under_assets(m.group(1), assets)
        if mapped is not None and mapped.exists():
            return mapped
        if Path(text).is_absolute() and Path(text).exists():
            return Path(text)
        return mapped
    return _under_assets(text, assets)


def _under_assets(text: str, assets: Path) -> Path | None:
    """`text`, a path relative to raw/assets with either kind of slash, under `assets`; None if empty or it climbs out."""
    parts = [p for p in re.split(r"[\\/]", text) if p and p != "."]
    if not parts or ".." in parts:
        return None
    return assets.joinpath(*parts)


def figure_value(path: Path, assets: Path | None = None) -> str:
    """What passages.image stores for a figure file under raw/assets: its path relative to raw/assets, with forward
    slashes."""
    return Path(path).relative_to(ASSETS if assets is None else assets).as_posix()

from .programs import POPPLER_GLOB, tool  # noqa: E402,F401 - where outside programs are found (programs.py)


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    import sqlite_vec

    resolved = Path(path).resolve()
    if str(resolved) in config.READ_ONLY:  # a published wiki's database (wiki.toml mode = "published") is never written
        conn = sqlite3.connect(f"file:{urllib.parse.quote(resolved.as_posix())}?mode=ro&immutable=1", uri=True, timeout=120)
    else:
        conn = sqlite3.connect(path, timeout=120)  # long-running discovery steps can hold brief write locks
    conn.row_factory = sqlite3.Row
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute("PRAGMA temp_store = MEMORY")  # a search keeps the passages it is limited to in a temporary table
    return conn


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

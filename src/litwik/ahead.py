"""Full text ahead of the wiki: papers the search reads before any source page is written about them.

Usage:
  litwik ahead                       where it stands: what could be fetched, is fetched, is indexed (also: status)
  litwik ahead plan [--limit N]      the works a fetch would take next, and why the others are left; fetches nothing
  litwik ahead fetch [--limit N] [--retry]
                                     fetch each work's JATS XML from PMC into the full-text store, under a citekey
                                     reserved for it
  litwik ahead fetch --pdf [--limit N] [--retry]
                                     for the works PMC gives no XML for: the open PDF their record names
  litwik ahead fetch --locations [--limit N] [--retry]
                                     for the works PMC gives no XML for and no open PDF was had from: ask OpenAlex now for
                                     every open PDF address it lists for the work, and try them
  litwik ahead add FILE.pdf ... [--work ID]
                                     a PDF you have, for the work in scope it belongs to (found by the DOI it names)
  litwik ahead add --staged          the PDFs the browser extension handed over (index does this by itself)
  litwik ahead index [CITEKEY ...] [--limit N] [--no-embed] [--all]
                                     parse and index what was fetched (--all: every paper of the store again; CITEKEY:
                                     these again, after a change to the parser). Says what of a paper's file is not its
                                     own text and is left out (the reviews a journal prints with it: parse.py)
  litwik ahead tidy [--dry-run]      drop what no longer belongs here (below)
  litwik ahead drop CITEKEY ... | --all
                                     take papers out of the index and the store again

A wiki's knowledge is built in layers (status.py): scope, full text, search, wiki. The wiki layer costs an agent's
reading of every paper; the search layer costs a download and this computer's graphics card. This tool fills the
search layer without the wiki layer, for every work in scope whose full text PMC gives as XML: a search-only wiki is
filled this way, and a wiki that builds pages has the rest of its literature searchable long before an agent gets to it.

What it keeps, and where.
- The text goes to the full-text store, `<kb dir>/fulltext/<citekey>.xml` (a preprint's: `<citekey>-preprint.xml`),
  outside the wiki's folder: it is the publisher's XML, fetched again at any time, and thousands of files do not
  belong in a synced folder. No figure images and no PDF are fetched. raw/ stays what it was: the files of the papers
  the wiki has read.
- The table `ahead` has one row per work tried: its kept record (`openalex`), the citekey reserved for it, the DOI the
  XML names, the PMC id, the version, the file, the work's provisional tags, and a state:
    fetched    the XML is in the store
    indexed    its passages are in the search
    no-xml     PMC's open dataset has no XML for it (most often: not in the open-access subset)
    mismatch   the PMC record is another article than this work: nothing was kept
    no-text    the XML has no body text, only front matter: kept, not indexed
    failed     the download did not come through; `fetch --retry` tries these and the no-xml ones again
    no-pdf     PMC had no XML, and the open PDF on record could not be had or was not this work's: nothing was kept;
               `fetch --pdf --retry` tries again
- Its row in `papers` has `source_page = ''`. That is how every tool tells a paper indexed ahead from a paper of the
  wiki: no source page, so no claims, no findings, and nothing the wiki's own pages may cite.
- It never writes `candidates.citekey`. Several tools read a citekey there as "this work has been ingested" (dedupe,
  lookup, the run's queue). The reserved name lives in `ahead` only; `litwik batch keys` gives the work that name when
  it is ingested, and no other paper gets it.

The name. A citekey is `<first author>-<year>-<two title words>`, as `litwik batch keys` makes them, from the XML's own
front matter. Passage IDs carry it (`<citekey>#p12`), and a document written in the app cites by it, so it must not
change when the paper is later ingested: the same XML then gives the same paragraph numbers.

Which record a PMC file is. A PMC record is the article its own XML names, whatever a database attached it to. The
file is kept only when the XML names a DOI of this work (the kept record's, or one of the records dedupe grouped
under it), or, when neither side has a DOI to compare, when the titles agree. The XML's own word decides the version:
PMC marks preprints 'status: preprint'.

When a paper indexed ahead is ingested, nothing here has to run first: `litwik fetch_paper <citekey>` files the full
set under raw/, the source page is written, and `litwik build <citekey>` replaces the paper's rows from raw/ the
ordinary way. `tidy` then drops the store's copy and the row. `tidy` also takes out a paper whose work has left scope
(excluded, or now another record's duplicate) or was ingested under another name.

PDFs. Where PMC gives no XML (no PMC copy, or a publisher that does not allow the download), the full text there
is a PDF. One reaches the store in two ways: `fetch --pdf` asks the open-access address the work's record names, and
keeps what comes back only if it is a PDF; `fetch --locations` asks OpenAlex again, now, for each such work's open
locations and tries the PDF addresses they list (the record keeps one address from discovery, often a landing page and
not a PDF, and copies appear after it), only locations OpenAlex marks as open, the version of record first and a
preprint last; `add` takes a file you downloaded yourself. Either way the file is kept
only when it names a DOI of this work, or, naming none, shows the work's title on its first page. A PDF says nothing
of itself the way XML does, so the paper's title, authors and year are the record's, and its version is the kept
record's. It is read by pdftext.py (paragraphs, legends, references), and the reading is kept beside it as
`<file>.json`: the paper's passage IDs stay what they were however the reader changes later. A scan (no text) or a
poorly OCR'd PDF is OCR'd first (ocr.py) when Tesseract is installed, and checked by its OCR'd text; its original is
kept beside it as `<file>.original`. Without Tesseract a scan is not kept: `litwik get-tesseract` installs it.

A third way needs no command: the browser extension. On a paper's page, its button sends the PDF, fetched with your
own browser session, to the running service, which keeps it in `<kb dir>/fulltext/inbox/<work, percent-encoded>.pdf`
when the paper is a work in scope that the wiki has not read (pdfs.py). `litwik ahead index` takes what waits there into the store
first, by the same rule as `add`, and the service starts that step a few minutes after the last PDF came.

Requests name the tool honestly (fetch_paper.UA). XML comes from PMC's open dataset on AWS, which is there for
programs; a PDF from the address the record gives, once, and a site that answers a program with a web page or a
refusal is left alone (no-pdf): after three refusals in a row the rest of that site's addresses are not asked in
that run.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import fetch_paper, status
from .common import SOURCES, VAULT, WIKI, connect, short_cite
from .parse import parse_jats, text_of

STORE = WIKI.fulltext_dir
KEPT = status.KEPT
DDL = """CREATE TABLE IF NOT EXISTS ahead (
    openalex TEXT PRIMARY KEY,  -- the work's kept record in candidates
    citekey TEXT UNIQUE,        -- the name reserved for the work; NULL when nothing was kept of it
    doi TEXT,                   -- the DOI the XML names
    pmcid TEXT,
    version TEXT,               -- 'published' or 'preprint', as the XML declares
    file TEXT,                  -- the file's name in the full-text store
    tags TEXT,                  -- JSON list: the work's provisional tags, which the search's filters go by
    state TEXT NOT NULL,        -- fetched, indexed, no-xml, mismatch, no-text, failed (the module's head)
    note TEXT,
    fetched TEXT,
    indexed TEXT
)"""
HELD = ("fetched", "indexed", "no-text")  # states in which a file is in the store
AGAIN = ("failed", "no-xml")              # states `fetch --retry` tries again
NO_XML = ("no-xml", "mismatch", "failed")  # states in which PMC's XML is not to be had: an open PDF is the next thing to try
MAX_PDF = 80 * 1024 * 1024                # a larger file is not a paper
REFUSALS = 3                              # after this many refusals in a row, a site's other addresses are not asked in that run
RESOLVERS = ("doi.org", "dx.doi.org", "hdl.handle.net", "linkinghub.elsevier.com")  # they pass on to many sites: never given up on
WORKERS = 4                               # downloads at a time
EMBED_BATCH = 25                          # papers whose vectors are written together (each write makes searches re-read)
BASIS = "not read: indexed ahead of the wiki"
LOCATIONS_DDL = """CREATE TABLE IF NOT EXISTS ahead_locations (
    openalex TEXT PRIMARY KEY,  -- a work whose open locations OpenAlex was asked for (fetch --locations)
    asked TEXT NOT NULL,        -- when
    pdfs INTEGER NOT NULL       -- how many open PDF addresses OpenAlex listed for it then
)"""
MAX_LOCATIONS = 3                         # open PDF addresses tried per work
OPENALEX_CHUNK = 50                       # works per OpenAlex request (its filter takes up to 100 IDs)
OPENALEX_ID = re.compile(r"W\d+")         # a work ID OpenAlex knows; other sources' records are keyed DOI:... or PMID:...


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def open_db(write: bool = True) -> sqlite3.Connection:
    """The wiki's database. A step that only reports (plan, status) asks for write=False and creates nothing in it."""
    conn = connect()
    if write:
        conn.execute(DDL)
        conn.execute(LOCATIONS_DDL)
    return conn


def _has(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


# ------------------------------------------------------------------------------------------------- what the XML says
def front(root: ET.Element) -> dict:
    """A JATS article's own front matter: title, authors as 'Surname IN', year, journal and identifiers."""
    meta = root.find(".//article-meta")
    meta = root if meta is None else meta
    authors = []
    for contrib in meta.iter("contrib"):
        if contrib.get("contrib-type", "author") != "author":
            continue
        name = contrib.find("name")
        if name is None:
            name = contrib.find(".//name")
        surname = text_of(name.find("surname")) if name is not None else ""
        if surname:
            given = text_of(name.find("given-names"))
            authors.append(f"{surname} {''.join(w[0] for w in re.split(r'[^A-Za-zÀ-ÿ]+', given) if w).upper()}".strip())
        elif contrib.find("collab") is not None:
            authors.append(text_of(contrib.find("collab")))
    years = [int(y.text) for date in meta.iter("pub-date") for y in date.iter("year") if (y.text or "").strip().isdigit()]
    ids: dict[str, str] = {}
    for e in meta.iter("article-id"):
        if e.get("specific-use") != "version":
            ids.setdefault(e.get("pub-id-type") or "", (e.text or "").strip())
    return {"title": text_of(meta.find(".//article-title")), "authors": [a.replace(",", " ") for a in authors if a],
            "year": min(years) if years else None, "journal": text_of(root.find(".//journal-title")),
            "doi": fetch_paper.norm_doi(ids.get("doi")), "pmid": ids.get("pmid", ""),
            "pmcid": fetch_paper.norm_pmcid(ids.get("pmcid") or ids.get("pmc")) or ""}


def identity(root: ET.Element) -> dict:
    """The DOIs a PMC record's XML names, and whether it calls itself a preprint (as fetch_paper.pmc_identity)."""
    meta = root.find(".//article-meta")
    dois = [fetch_paper.norm_doi(e.text) for e in (meta.iter("article-id") if meta is not None else []) if e.get("pub-id-type") == "doi"]
    states = {e.get("article-version-type"): (e.text or "").strip().lower() for e in root.iter("article-version")}
    return {"dois": [d for d in dois if d], "preprint": states.get("status") == "preprint"}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2}


def _xml_form(name: str) -> str:
    """'David M. Schneider' -> 'Schneider DM', the form a JATS file gives; a name already in that form stays."""
    parts = (name or "").replace(",", " ").split()
    if len(parts) < 2 or re.fullmatch(r"[A-Z]{1,4}", parts[-1]):
        return " ".join(parts)
    return f"{parts[-1]} {''.join(q[0] for q in parts[:-1] if q[:1].isalpha()).upper()}"


def record_meta(conn: sqlite3.Connection, work: sqlite3.Row, doi: str = "") -> dict:
    """What the work's own record says of it, in the shape front() gives for an XML file: for a paper read from a PDF,
    which states nothing of itself."""
    authors: list[str] = []
    if _has(conn, "work_authors"):
        row = conn.execute("SELECT authors FROM work_authors WHERE openalex = ?", (work["openalex"],)).fetchone()
        authors = [_xml_form(a) for a in json.loads(row[0] or "[]")] if row else []
    if not authors and work["first_author"]:
        authors = [_xml_form(work["first_author"])]
    return {"title": work["title"] or "", "authors": [a for a in authors if a], "year": work["year"], "journal": work["venue"] or "",
            "doi": fetch_paper.norm_doi(doi or work["doi"]), "pmid": work["pmid"] or "",
            "pmcid": fetch_paper.norm_pmcid(work["pmcid"]) or ""}


def pdf_is(conn: sqlite3.Connection, work: sqlite3.Row, data: bytes) -> tuple[str, str]:
    """('', the DOI it goes by) when a PDF is this work's, else (why not, ''). It is the work's when it names one of
    the work's DOIs as its own; when it names none, when its first page shows the work's title."""
    from . import pdfs

    if not data.startswith(b"%PDF"):
        return "not a PDF", ""
    read = pdfs.pdf_read(data)
    if read is None:
        return "Poppler is not installed, so a PDF cannot be checked", ""
    if not read.get("readable") or not read.get("pages"):
        return f"Poppler cannot open it ({(read.get('why') or 'no pages')[:120]})", ""
    why, doi = pdfs.pdf_names(read, work_dois(conn, work["openalex"], work["doi"]), work["title"] or "")
    return why, "" if why else (doi or fetch_paper.norm_doi(work["doi"]))


def same_work(named: list[str], title: str, dois: set[str], cand_title: str) -> str:
    """'' when a PMC record is this work, else why not. `dois`: every DOI the work's records carry."""
    stems = {fetch_paper.elife_stem(d) for d in dois}
    if named and dois:
        if any(d in dois or fetch_paper.elife_stem(d) in stems for d in named):
            return ""
        return f"the PMC record names {', '.join(named)}, not a DOI of this work ({', '.join(sorted(dois))})"
    a, b = _words(title), _words(cand_title)
    if a and b and len(a & b) / len(a | b) >= 0.6:
        return ""
    return f"no DOI to compare, and the titles differ: the PMC record is '{title[:90]}'"


# ------------------------------------------------------------------------------------------------------------ names
def _surname(first: str) -> str:
    from .batch import _ascii

    name = (first or "").strip()
    if not name:
        return "anon"
    if re.search(r"consortium|laborator|collaboration|group|network", name, re.I):
        return "".join(w[0] for w in re.findall(r"[A-Z][a-z]+", name)).lower() or "group"
    parts = name.split()
    if len(parts) > 1 and re.fullmatch(r"[A-Z]{1,4}", parts[-1]):  # 'Schneider DM', the XML's form: the surname comes first
        name = " ".join(parts[:-1])
    elif len(parts) > 1:                                           # 'David M. Schneider', a display name: it comes last
        name = parts[-1]
    return re.sub(r"[^a-z-]", "", re.sub(r"\s+", "-", _ascii(name).lower())).strip("-") or "anon"


def name_for(meta: dict, used: set[str]) -> str:
    """A citekey for a work, as `litwik batch keys` makes them: surname, year, two title words; a third word, then a
    letter, when the name is taken."""
    from .batch import title_words

    words = title_words(meta["title"])
    stem = f"{_surname(meta['authors'][0] if meta['authors'] else '')}-{meta['year'] or 0}"
    key = f"{stem}-{'-'.join(words[:2]) or 'paper'}"
    if key in used and len(words) > 2:
        key = f"{stem}-{'-'.join(words[:3])}"
    base, n = key, 0
    while key in used:
        n += 1
        key = f"{base}-{chr(ord('a') + n)}"
    return key


def used_names(conn: sqlite3.Connection) -> set[str]:
    """Every citekey that is taken: the wiki's pages and files, the candidates table, the names reserved here, the index."""
    from .batch import taken_keys

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    names = taken_keys() | {r[0] for r in conn.execute("SELECT citekey FROM ahead WHERE citekey IS NOT NULL")}
    return names | ({r[0] for r in conn.execute("SELECT citekey FROM papers")} if "papers" in tables else set())


# ------------------------------------------------------------------------------------------------------------- tags
def work_tags() -> dict[str, dict]:
    """Each work's provisional tags (discovery/facet-tags.jsonl): {key: {"tags": [...], "methods": [...]}}."""
    path = VAULT / "discovery" / "facet-tags.jsonl"
    out: dict[str, dict] = {}
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    out[rec.get("openalex", "")] = {"tags": sorted(rec.get("tags") or {}),
                                                    "methods": list((rec.get("fields") or {}).get("methods") or [])}
    return out


def tag_words(tags: list[str], prefix: str) -> str:
    """Tags of one kind as the words a source page's frontmatter would give: ['area/a1', 'area/basal-forebrain'] ->
    '[A1, basal forebrain]'. An area's short code is written in capitals (A1, IC, MGB); a species is not (rat)."""
    names = [t.split("/", 1)[1].replace("-", " ") for t in tags if t.startswith(prefix + "/")]
    return "[" + ", ".join(n.upper() if prefix == "area" and len(n) <= 3 else n for n in names) + "]" if names else ""


def paper_row(citekey: str, meta: dict, work: sqlite3.Row, tags: dict, version: str, file: str) -> dict:
    """The `papers` row of a paper indexed ahead: what its XML says of itself, the work's record where the XML is
    silent, and its provisional tags as words. `source_page` is empty: that is what marks it."""
    authors = "[" + ", ".join(meta["authors"]) + "]" if meta["authors"] else f"[{work['first_author'] or ''}]"
    year = meta["year"] or work["year"]
    return {
        "citekey": citekey, "title": meta["title"] or work["title"] or "", "authors": authors, "year": year,
        "journal": meta["journal"] or work["venue"] or "", "doi": meta["doi"] or (work["doi"] or "").lower(),
        "pmid": meta["pmid"] or work["pmid"] or "", "pmcid": meta["pmcid"] or fetch_paper.norm_pmcid(work["pmcid"]) or "",
        "openalex": work["openalex"], "cite": short_cite(authors, year or ""),
        "species": tag_words(tags.get("tags", []), "species"), "areas": tag_words(tags.get("tags", []), "area"),
        "state_variables": tag_words(tags.get("tags", []), "state"),
        "methods": "[" + ", ".join(tags.get("methods", [])) + "]" if tags.get("methods") else "",
        "evidence_basis": BASIS, "figures_status": "none", "source_page": "", "built": time.strftime("%Y-%m-%d %H:%M"),
        "version": version, "parsed_file": f"fulltext/{file}",
    }


# ------------------------------------------------------------------------------------------------- what to fetch
def eligible(conn: sqlite3.Connection, retry: bool = False) -> tuple[list[sqlite3.Row], dict[str, int]]:
    """The works a fetch would take, the most cited for their age first, and how many are left and why."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "candidates" not in tables:
        return [], {}
    found = status.read(WIKI)["works"]
    state = dict(conn.execute("SELECT openalex, state FROM ahead").fetchall()) if "ahead" in tables else {}
    left = {"in the wiki": 0, "being ingested (their files are under raw/)": 0, "without a PMC id": 0,
            "in the store already": 0, "tried, and PMC had nothing to keep": 0}
    out = []
    for r in conn.execute("SELECT openalex, doi, pmid, pmcid, title, year, venue, first_author, cited_by, citekey "
                          f"FROM candidates WHERE {KEPT}"):
        work, was = found.get(r["openalex"], {}), state.get(r["openalex"])
        if work.get("wiki"):
            left["in the wiki"] += 1
        elif r["citekey"]:
            left["being ingested (their files are under raw/)"] += 1
        elif was in HELD:
            left["in the store already"] += 1
        elif was is not None and not (retry and was in AGAIN):
            left["tried, and PMC had nothing to keep"] += 1
        elif not fetch_paper.norm_pmcid(r["pmcid"]):
            left["without a PMC id"] += 1
        else:
            out.append(r)
    this_year = int(time.strftime("%Y"))
    out.sort(key=lambda r: (-(r["cited_by"] or 0) / max(1, this_year + 1 - (r["year"] or this_year)), r["openalex"]))
    return out, left


def eligible_pdf(conn: sqlite3.Connection, retry: bool = False) -> list[sqlite3.Row]:
    """The works an open PDF would be asked for, the most cited for their age first: in scope, not in the wiki, nothing
    of them in the store, PMC's XML not to be had (it was tried, or the work has no PMC id), and an open PDF's address
    on their record."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "candidates" not in tables:
        return []
    found = status.read(WIKI)["works"]
    state = dict(conn.execute("SELECT openalex, state FROM ahead").fetchall()) if "ahead" in tables else {}
    out = []
    for r in conn.execute(f"SELECT * FROM candidates WHERE {KEPT} AND coalesce(oa_pdf, '') != ''"):
        was = state.get(r["openalex"])
        if found.get(r["openalex"], {}).get("wiki") or r["citekey"] or was in HELD:
            continue
        untried = was is None and not fetch_paper.norm_pmcid(r["pmcid"])
        if untried or was in NO_XML or (retry and was == "no-pdf"):
            out.append(r)
    this_year = int(time.strftime("%Y"))
    out.sort(key=lambda r: (-(r["cited_by"] or 0) / max(1, this_year + 1 - (r["year"] or this_year)), r["openalex"]))
    return out


def work_dois(conn: sqlite3.Connection, key: str, doi: str | None) -> set[str]:
    """Every DOI the work's records carry: the kept record's, and those of the records dedupe grouped under it."""
    found = {fetch_paper.norm_doi(doi)} | {fetch_paper.norm_doi(r[0]) for r in conn.execute(
        "SELECT doi FROM candidates WHERE duplicate_of = ?", (key,))}
    return found - {""}


def download(pmcid: str) -> tuple[str, bytes | None, str]:
    """A work's XML from PMC's open dataset: (state, body, note)."""
    files = fetch_paper.pmc_files(pmcid)
    if not files:
        return "no-xml", None, f"{pmcid} is not in PMC's open dataset (or the listing did not answer)"
    version = next(iter(files)).split("/")[0]
    key = f"{version}/{version}.xml"
    if key not in files:
        return "no-xml", None, f"{pmcid}: the PMC record has no XML"
    code, body = fetch_paper.request(f"{fetch_paper.S3}/{key}")
    if code != 200 or not body:
        return "failed", None, f"{pmcid}: the XML did not come (HTTP {code or 'no response'})"
    return "fetched", body, ""


def cmd_fetch(limit: int, retry: bool = False, get=download) -> int:
    """`get` (pmcid -> (state, body, note)) stands in for the download, for tests."""
    conn = open_db()
    todo, _ = eligible(conn, retry)
    todo = todo[:limit] if limit else todo
    if not todo:
        print("ahead fetch: nothing to fetch")
        return 0
    tags = work_tags()
    used = used_names(conn)
    STORE.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    print(f"ahead fetch: {len(todo)} works, into {STORE}", flush=True)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        got = pool.map(lambda r: get(fetch_paper.norm_pmcid(r["pmcid"])), todo)
        for n, (r, (state, body, note)) in enumerate(zip(todo, got), 1):
            pmcid = fetch_paper.norm_pmcid(r["pmcid"])
            row = {"openalex": r["openalex"], "citekey": None, "doi": None, "pmcid": pmcid, "version": None, "file": None,
                   "tags": json.dumps(tags.get(r["openalex"], {}).get("tags", [])), "state": state, "note": note,
                   "fetched": now(), "indexed": None}
            if body is not None:
                try:
                    root = ET.fromstring(body)
                except ET.ParseError as exc:
                    root, row["state"], row["note"] = None, "failed", f"{pmcid}: the XML does not parse ({exc})"
                if root is not None:
                    meta, said = front(root), identity(root)
                    why = same_work(said["dois"], meta["title"], work_dois(conn, r["openalex"], r["doi"]), r["title"] or "")
                    if why:
                        row |= {"state": "mismatch", "note": why}
                    else:
                        version = "preprint" if said["preprint"] else "published"
                        citekey = name_for(meta | {"year": meta["year"] or r["year"],
                                                   "authors": meta["authors"] or [r["first_author"] or ""]}, used)
                        used.add(citekey)
                        file = f"{citekey}{'-preprint' if version == 'preprint' else ''}.xml"
                        (STORE / file).write_bytes(body)
                        row |= {"citekey": citekey, "doi": meta["doi"] or None, "version": version, "file": file}
            with conn:
                conn.execute("INSERT OR REPLACE INTO ahead VALUES (:openalex, :citekey, :doi, :pmcid, :version, :file, :tags, :state, "
                             ":note, :fetched, :indexed)", row)
            counts[row["state"]] = counts.get(row["state"], 0) + 1
            if n % 50 == 0 or n == len(todo):
                print(f"  {n} of {len(todo)}: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())), flush=True)
    print("ahead fetch done: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) + ". Next: litwik ahead index")
    return 0


def download_pdf(url: str) -> tuple[str, bytes | None, str]:
    """An open PDF from the address a work's record gives: (state, body, note). Only the host goes in the note."""
    host = urllib.parse.urlsplit(url).hostname or "the address on record"
    code, body = fetch_paper.request(url)
    if code != 200 or not body:
        return "no-pdf", None, f"{host} did not give the file (HTTP {code or 'no response'})"
    if not body.startswith(b"%PDF"):
        return "no-pdf", None, f"{host} answered with a web page, not a PDF"
    if len(body) > MAX_PDF:
        return "no-pdf", None, f"{host} gave a file of {len(body) // 1_000_000} MB: not kept"
    return "fetched", body, f"open PDF from {host}"


def keep_pdf(conn: sqlite3.Connection, work: sqlite3.Row, data: bytes, where: str, used: set[str], tags: dict) -> dict:
    """The row of `ahead` for a PDF offered for a work: kept in the store under a name reserved for the work when it is
    the work's, else the reason it is not."""
    row = {"openalex": work["openalex"], "citekey": None, "doi": None, "pmcid": fetch_paper.norm_pmcid(work["pmcid"]),
           "version": None, "file": None, "tags": json.dumps(tags.get(work["openalex"], {}).get("tags", [])),
           "state": "no-pdf", "note": "", "fetched": now(), "indexed": None}
    from . import ocr

    original, said = None, ""
    with tempfile.TemporaryDirectory(prefix="litwik_keep_") as tmp:
        given = Path(tmp) / "given.pdf"
        given.write_bytes(data)
        try:
            need = ocr.needs_ocr(given)
        except ocr.Failed:
            need = ""  # not a PDF Poppler can read: pdf_is says why
        q = None
        if need:
            try:  # a scan waits for Tesseract (ocr.Missing goes to the caller); poor text is kept as it is without OCR
                q = ocr.ocr_pdf(given, Path(tmp) / "ocr.pdf")
                before = ocr.pdf_quality(given)
            except (ocr.Missing, ocr.Failed) as exc:
                if need == "no text":
                    if isinstance(exc, ocr.Missing):
                        raise
                    return row | {"note": f"{where}: OCR failed ({exc})"}
                q = None  # its own text was readable before OCR existed: keep it
        if q is not None:
            if q["ok"] is True and q["clean"] > before["clean"]:
                original, data = data, (Path(tmp) / "ocr.pdf").read_bytes()
                said = f" · text by OCR ({q['engine']}, clean words {q['clean']:.2f})"
            elif need == "no text":
                return row | {"note": f"{where}: OCR text failed the lint (clean words {q['clean']:.2f})"}
    why, doi = pdf_is(conn, work, data)
    if why:
        return row | {"note": f"{where}: {why}"}
    # the version is the record's whose DOI the PDF goes by: a published paper's open copy is often its preprint
    named = conn.execute("SELECT type, dup_relation FROM candidates WHERE lower(doi) = ? AND (openalex = ? OR duplicate_of = ?)",
                         (doi, work["openalex"], work["openalex"])).fetchone() if doi else None
    preprint = (named["type"] or "") == "preprint" or (named["dup_relation"] or "").startswith("preprint") if named is not None \
        else (work["type"] or "") == "preprint"
    version = "preprint" if preprint else "published"
    citekey = name_for(record_meta(conn, work), used)
    used.add(citekey)
    file = f"{citekey}{'-preprint' if version == 'preprint' else ''}.pdf"
    STORE.mkdir(parents=True, exist_ok=True)
    if original is None:
        (STORE / file).write_bytes(data)
    else:  # the original first, then the OCR'd PDF; neither over an existing file, and nothing half-kept
        wrote: list[Path] = []
        try:
            for path, body in ((STORE / (file + ".original"), original), (STORE / file, data)):
                with open(path, "xb") as handle:
                    wrote.append(path)
                    handle.write(body)
        except BaseException:
            for path in wrote:
                path.unlink(missing_ok=True)
            raise
    return row | {"citekey": citekey, "doi": doi or None, "version": version, "file": file, "state": "fetched", "note": where + said}


def _put(conn: sqlite3.Connection, row: dict) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO ahead VALUES (:openalex, :citekey, :doi, :pmcid, :version, :file, :tags, :state, "
                     ":note, :fetched, :indexed)", row)


def cmd_fetch_pdf(limit: int, retry: bool = False, get=download_pdf) -> int:
    """`get` (address -> (state, body, note)) stands in for the download, for tests."""
    conn = open_db()
    todo = eligible_pdf(conn, retry)
    todo = todo[:limit] if limit else todo
    if not todo:
        print("ahead fetch --pdf: no work is waiting for an open PDF")
        return 0
    tags, used, counts = work_tags(), used_names(conn), {}
    refused: dict[str, int] = {}
    guard = threading.Lock()

    def ask(r: sqlite3.Row) -> tuple[str, bytes | None, str]:
        host = urllib.parse.urlsplit(r["oa_pdf"]).hostname or ""
        with guard:
            if host not in RESOLVERS and refused.get(host, 0) >= REFUSALS:
                return "no-pdf", None, f"{host} refuses programs: not asked"
        state, body, note = get(r["oa_pdf"])
        with guard:
            refused[host] = 0 if body is not None else refused.get(host, 0) + 1
        return state, body, note

    print(f"ahead fetch --pdf: {len(todo)} works, into {STORE}", flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        got = pool.map(ask, todo)
        for n, (r, (state, body, note)) in enumerate(zip(todo, got), 1):
            if body is None:
                row = {"openalex": r["openalex"], "citekey": None, "doi": None, "pmcid": fetch_paper.norm_pmcid(r["pmcid"]),
                       "version": None, "file": None, "tags": json.dumps(tags.get(r["openalex"], {}).get("tags", [])),
                       "state": state, "note": note, "fetched": now(), "indexed": None}
            else:
                from . import ocr

                try:
                    row = keep_pdf(conn, r, body, note, used, tags)
                except ocr.Missing:
                    row = {"openalex": r["openalex"], "citekey": None, "doi": None, "pmcid": fetch_paper.norm_pmcid(r["pmcid"]),
                           "version": None, "file": None, "tags": json.dumps(tags.get(r["openalex"], {}).get("tags", [])),
                           "state": "no-pdf", "note": f"{note}: a scan, and Tesseract is not installed", "fetched": now(), "indexed": None}
            _put(conn, row)
            counts[row["state"]] = counts.get(row["state"], 0) + 1
            if n % 25 == 0 or n == len(todo):
                print(f"  {n} of {len(todo)}: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())), flush=True)
    print("ahead fetch --pdf done: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) + ". Next: litwik ahead index")
    return 0


def eligible_locations(conn: sqlite3.Connection, retry: bool = False) -> list[sqlite3.Row]:
    """The works OpenAlex would be asked about for open PDF addresses, the most cited for their age first: in scope, not
    in the wiki, nothing of them in the store, PMC's XML not to be had, and no open PDF had from the address on their
    record (it gave none, or there is none). A work OpenAlex was asked about already waits for --retry."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "candidates" not in tables:
        return []
    found = status.read(WIKI)["works"]
    state = dict(conn.execute("SELECT openalex, state FROM ahead").fetchall()) if "ahead" in tables else {}
    asked = {r[0] for r in conn.execute("SELECT openalex FROM ahead_locations")} if "ahead_locations" in tables else set()
    out = []
    for r in conn.execute(f"SELECT * FROM candidates WHERE {KEPT}"):
        was = state.get(r["openalex"])
        if found.get(r["openalex"], {}).get("wiki") or r["citekey"] or was in HELD or (r["openalex"] in asked and not retry):
            continue
        untried = was is None and not fetch_paper.norm_pmcid(r["pmcid"])
        no_address = was in NO_XML and not (r["oa_pdf"] or "")  # fetch --pdf has nothing to ask for these
        if (untried and not (r["oa_pdf"] or "")) or no_address or was == "no-pdf":
            out.append(r)
    this_year = int(time.strftime("%Y"))
    out.sort(key=lambda r: (-(r["cited_by"] or 0) / max(1, this_year + 1 - (r["year"] or this_year)), r["openalex"]))
    return out


def open_pdf_urls(work: dict) -> list[str]:
    """The PDF addresses of an OpenAlex work's open locations, the version of record first, a preprint last."""
    def rank(loc: dict) -> int:
        preprint = loc.get("version") == "submittedVersion" or bool(fetch_paper.PREPRINT_HOSTS.search(loc.get("pdf_url") or ""))
        return 9 if preprint else fetch_paper.VERSION_RANK.get(loc.get("version") or "", 3)

    out: list[str] = []
    for loc in sorted((w for w in work.get("locations") or [] if w.get("is_oa") and w.get("pdf_url")), key=rank):
        if loc["pdf_url"] not in out:
            out.append(loc["pdf_url"])
    return out


def ask_openalex(ids: list[str]) -> dict[str, list[str]]:
    """{work ID: its open PDF addresses} for up to OPENALEX_CHUNK works, in one request (discover.get: the wiki's own
    key when it has one, the tool named honestly, a wait between requests, backing off when OpenAlex is busy)."""
    from . import discover

    ids = [i for i in ids if OPENALEX_ID.fullmatch(i)]  # a record from another source ('DOI:...', 'PMID:...') has no OpenAlex work
    if not ids:
        return {}
    page = discover.get("/works", {"filter": "openalex:" + "|".join(ids), "select": "id,locations", "per-page": len(ids)})
    return {w["id"].rsplit("/", 1)[-1]: open_pdf_urls(w) for w in page.get("results") or []}


def cmd_fetch_locations(limit: int, retry: bool = False, get=download_pdf, ask=ask_openalex) -> int:
    """`get` (address -> (state, body, note)) and `ask` (work IDs -> {ID: addresses}) stand in for the network, for tests."""
    conn = open_db()
    todo = eligible_locations(conn, retry)
    todo = todo[:limit] if limit else todo
    if not todo:
        print("ahead fetch --locations: no work is waiting for OpenAlex's open locations")
        return 0
    tags, used, counts = work_tags(), used_names(conn), {"no open PDF listed": 0}
    refused: dict[str, int] = {}
    guard = threading.Lock()

    def try_urls(item: tuple[sqlite3.Row, list[str]]) -> tuple[str, bytes | None, str]:
        """The first of the work's addresses that gives a PDF; else the last refusal."""
        r, urls = item
        last = ("no-pdf", None, "no open PDF address answered")
        for url in urls[:MAX_LOCATIONS]:
            host = urllib.parse.urlsplit(url).hostname or ""
            with guard:
                if host not in RESOLVERS and refused.get(host, 0) >= REFUSALS:
                    last = ("no-pdf", None, f"{host} refuses programs: not asked")
                    continue
            state, body, note = get(url)
            with guard:
                refused[host] = 0 if body is not None else refused.get(host, 0) + 1
            if body is not None:
                return state, body, note
            last = (state, body, note)
        return last

    print(f"ahead fetch --locations: {len(todo)} works; asking OpenAlex for their open locations, PDFs into {STORE}", flush=True)
    done = 0
    for i in range(0, len(todo), OPENALEX_CHUNK):
        chunk = todo[i:i + OPENALEX_CHUNK]
        listed = ask([r["openalex"] for r in chunk])
        when = now()
        with conn:
            conn.executemany("INSERT OR REPLACE INTO ahead_locations VALUES (?, ?, ?)",
                             [(r["openalex"], when, len(listed.get(r["openalex"], []))) for r in chunk])
        items = []
        for r in chunk:
            tried = r["oa_pdf"] or ""
            urls = [u for u in listed.get(r["openalex"], []) if u != tried]  # the record's own address was asked already
            if urls:
                items.append((r, urls))
            else:
                counts["no open PDF listed"] += 1
        with ThreadPoolExecutor(max_workers=2) as pool:
            for (r, _), (state, body, note) in zip(items, pool.map(try_urls, items)):
                note = f"OpenAlex location: {note}"
                if body is None:
                    row = {"openalex": r["openalex"], "citekey": None, "doi": None, "pmcid": fetch_paper.norm_pmcid(r["pmcid"]),
                           "version": None, "file": None, "tags": json.dumps(tags.get(r["openalex"], {}).get("tags", [])),
                           "state": state, "note": note, "fetched": now(), "indexed": None}
                else:
                    row = keep_pdf(conn, r, body, note, used, tags)
                _put(conn, row)
                counts[row["state"]] = counts.get(row["state"], 0) + 1
        done += len(chunk)
        print(f"  {done} of {len(todo)}: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items()) if v), flush=True)
    print("ahead fetch --locations done: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items()) if v)
          + ". Next: litwik ahead index")
    return 0


def take_staged(conn: sqlite3.Connection) -> dict[str, int]:
    """The PDFs the browser extension handed over (pdfs.py keeps them in the store's inbox, named by their work) go into
    the store, by the same rule as a PDF added by hand. One that is not kept is set aside as `<name>.refused` (or
    `<name>.2.refused` …, never over an earlier one), with the reason in its row. A scan, while Tesseract is not
    installed, waits where it is."""
    from . import ocr, pdfs

    folder = pdfs.staged_dir(WIKI)
    files = sorted(folder.glob("*.pdf")) if folder.is_dir() else []
    counts: dict[str, int] = {}
    if not files:
        return counts
    found = status.read(WIKI)["works"]
    tags, used = work_tags(), used_names(conn)
    for path in files:
        work_id = pdfs.work_of_file(path)
        work = conn.execute(f"SELECT * FROM candidates WHERE openalex = ? AND {KEPT}", (work_id,)).fetchone()
        was = conn.execute("SELECT state FROM ahead WHERE openalex = ?", (work_id,)).fetchone()
        if work is None or found.get(work_id, {}).get("wiki") or work["citekey"]:
            what = "not for a work the search is waiting for"  # it left scope, or the wiki has read it since
            pdfs.set_aside(path)
        elif was is not None and was["state"] in HELD:
            what = "in the store already"
            path.unlink()
        else:
            try:
                row = keep_pdf(conn, work, path.read_bytes(), "a PDF saved with the browser extension", used, tags)
            except ocr.Missing:
                what = "waiting for Tesseract (run litwik get-tesseract)"  # left in the inbox: the next run after installing takes it
                counts[what] = counts.get(what, 0) + 1
                continue
            _put(conn, row)
            if row["state"] == "fetched":
                what = "taken in"
                path.unlink()
            else:
                what = "not kept"
                pdfs.set_aside(path)
        counts[what] = counts.get(what, 0) + 1
    return counts


def cmd_add(files: list[str], work_id: str = "", staged: bool = False) -> int:
    """PDFs from disk, each for the work in scope it belongs to: the one named, or the one whose DOI the PDF gives as
    its own. The file is copied; yours stays where it is. `staged`: the PDFs the browser extension handed over."""
    from . import ocr, pdfs

    conn = open_db()
    if staged:
        counts = take_staged(conn)
        print("ahead add --staged: " + (", ".join(f"{v} {k}" for k, v in sorted(counts.items())) or "no PDF is waiting") + ". Next: litwik ahead index")
        return 0
    found = status.read(WIKI)["works"]
    tags, used, bad = work_tags(), used_names(conn), 0
    for name in files:
        path = Path(name)
        if not path.is_file():
            print(f"  {name}: no such file")
            bad += 1
            continue
        data = path.read_bytes()
        work = conn.execute(f"SELECT * FROM candidates WHERE openalex = ? AND {KEPT}", (work_id,)).fetchone() if work_id else None
        if work is None and not work_id:
            read = pdfs.pdf_read(data) if data.startswith(b"%PDF") else {}
            for doi in [fetch_paper.norm_doi(d) for d in (read or {}).get("own", [])]:
                hit = conn.execute("SELECT openalex, duplicate_of FROM candidates WHERE lower(doi) = ? AND decision = 'include'", (doi,)).fetchone()
                if hit:
                    work = conn.execute(f"SELECT * FROM candidates WHERE openalex = ? AND {KEPT}", (hit["duplicate_of"] or hit["openalex"],)).fetchone()
                    break
        if work is None:
            print(f"  {path.name}: " + (f"{work_id} is not a work in scope" if work_id else "it names no DOI of a work in scope (name the work with --work)"))
            bad += 1
            continue
        was = conn.execute("SELECT state, citekey FROM ahead WHERE openalex = ?", (work["openalex"],)).fetchone()
        if found.get(work["openalex"], {}).get("wiki") or work["citekey"]:
            print(f"  {path.name}: its work is in the wiki ({work['citekey'] or found[work['openalex']].get('citekey')}): a PDF for it goes in raw/inbox")
            bad += 1
        elif was is not None and was["state"] in HELD:
            print(f"  {path.name}: its work is in the store already, as {was['citekey']}")
        else:
            try:
                row = keep_pdf(conn, work, data, "a PDF added from a file", used, tags)
            except ocr.Missing:
                print(f"  {path.name}: a scan, and Tesseract is not installed: run litwik get-tesseract")
                bad += 1
                continue
            if row["state"] == "fetched":
                _put(conn, row)
                print(f"  {path.name}: kept as {row['file']}")
            else:
                print(f"  {path.name}: not kept ({row['note']})")
                bad += 1
    print("ahead add done. Next: litwik ahead index")
    return 1 if bad else 0


# ----------------------------------------------------------------------------------------------------------- index
def _embed(conn: sqlite3.Connection, keys: list[str], encode=None) -> int:
    """Vectors for the passages of these papers, written in one go."""
    from . import vectors
    from .passagetext import embed_text, paper_context

    if encode is None:
        from .search import encode_passages as encode
    ids, texts = [], []
    for key in keys:
        pa = conn.execute("SELECT title, cite, species, areas FROM papers WHERE citekey = ?", (key,)).fetchone()
        context = paper_context(pa["title"], pa["cite"], pa["species"], pa["areas"])
        for r in conn.execute(f"SELECT id, section, label, text FROM passages WHERE citekey = ? AND {WIKI.searched()} ORDER BY id", (key,)):
            ids.append(r["id"])
            texts.append(embed_text(r, context))
    if ids:
        vecs = encode(texts)
        with conn:
            vectors.put(conn, "passage", ids, vecs)
    return len(ids)


def _parsed(a: sqlite3.Row, work: sqlite3.Row):
    """The paper of one row of the store: (parse.Paper or None, why it cannot be read)."""
    path = STORE / a["file"]
    if path.suffix.lower() == ".pdf":
        from . import pdftext

        try:
            paper = pdftext.parse_pdf(a["citekey"], path, work["abstract"] or "", kept=path.with_name(path.name + ".json"))
        except pdftext.Unreadable as exc:
            return None, str(exc)
    else:
        paper = parse_jats(a["citekey"], path, a["version"] == "preprint")
    if not any(p.kind == "body" for p in paper.passages):
        return None, f"the {'PDF' if path.suffix.lower() == '.pdf' else 'XML'} has no body text"
    paper.version, paper.xml = a["version"], f"fulltext/{a['file']}"
    return paper, ""


def parsed(conn: sqlite3.Connection, citekey: str):
    """A paper indexed ahead of the wiki as the parser reads it now; None when its file cannot be read."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"ahead", "candidates"} <= tables:
        return None
    a = conn.execute("SELECT * FROM ahead WHERE citekey = ? AND file IS NOT NULL", (citekey,)).fetchone()
    work = conn.execute("SELECT * FROM candidates WHERE openalex = ?", (a["openalex"],)).fetchone() if a is not None else None
    if work is None or not (STORE / a["file"]).exists():
        return None
    return _parsed(a, work)[0]


def cmd_index(limit: int, embed: bool = True, everything: bool = False, encode=None, citekeys: list[str] | None = None) -> int:
    """Parse and index the fetched papers, or `citekeys` again. `encode` (texts -> vectors) stands in for the embedding
    model, for tests."""
    from . import build, paperindex

    conn = open_db()
    conn.executescript(build.SCHEMA)
    build.migrate_papers(conn)
    build.migrate_index(conn)
    build.forget_stale(conn, embed)
    taken = take_staged(conn)
    if taken:
        print("ahead index: PDFs handed over by the browser extension: " + ", ".join(f"{v} {k}" for k, v in sorted(taken.items())), flush=True)
    states = HELD if everything or citekeys else ("fetched",)
    rows = conn.execute(f"SELECT * FROM ahead WHERE state IN ({','.join('?' * len(states))}) AND file IS NOT NULL ORDER BY fetched, openalex",
                        states).fetchall()
    if citekeys:
        unknown = sorted(set(citekeys) - {r["citekey"] for r in rows})
        rows = [r for r in rows if r["citekey"] in set(citekeys)]
        if unknown:
            print(f"ahead index: not in the store: {', '.join(unknown)}")
    rows = rows[:limit] if limit else rows
    if not rows:
        print("ahead index: nothing to index (litwik ahead fetch gets the text)")
        return 0
    tags = work_tags()
    done, counts, waiting = [], {"indexed": 0, "no-text": 0, "left to the wiki": 0, "no file": 0, "not kept": 0}, []
    indexed, documents, behind = 0, 0, []
    print(f"ahead index: {len(rows)} papers into {WIKI.db_path}", flush=True)
    for n, a in enumerate(rows, 1):
        key, path = a["citekey"], STORE / a["file"]
        work = conn.execute(f"SELECT * FROM candidates WHERE openalex = ? AND {KEPT}", (a["openalex"],)).fetchone()
        if work is None:
            counts["not kept"] += 1  # tidy takes it out
        elif (SOURCES / f"{key}.md").exists():
            counts["left to the wiki"] += 1  # it has a source page now: litwik build indexes it from raw/
        elif not path.exists():
            counts["no file"] += 1
            with conn:
                conn.execute("UPDATE ahead SET state = 'failed', note = ? WHERE openalex = ?", (f"{a['file']} is not in the store", a["openalex"]))
        else:
            paper, unread = _parsed(a, work)
            if unread:
                counts["no-text"] += 1
                with conn:
                    conn.execute("UPDATE ahead SET state = 'no-text', note = ? WHERE openalex = ?", (unread, a["openalex"]))
            else:
                mine = tags.get(a["openalex"]) or {"tags": json.loads(a["tags"] or "[]"), "methods": []}
                meta = record_meta(conn, work, a["doi"] or "") if path.suffix.lower() == ".pdf" else front(ET.parse(path).getroot())
                row = paper_row(key, meta, work, mine, a["version"], a["file"])
                build.say_left_out(key, paper)
                was = a["note"] or ""
                kept = was[was.index(" · text by OCR"):] if " · text by OCR" in was else None
                with conn:
                    build.put_paper(conn, key, row, paper)
                    conn.execute("UPDATE ahead SET state = 'indexed', indexed = ?, tags = ?, note = ? WHERE openalex = ?",
                                 (now(), json.dumps(mine["tags"]), kept, a["openalex"]))
                done.append(key)
                waiting.append(key)
                counts["indexed"] += 1
        if len(waiting) >= EMBED_BATCH or (n == len(rows) and waiting):
            if embed:
                _embed(conn, waiting, encode)
            # the paper index (and with it the tags a search filters by) batch by batch as well: a run that stops
            # later leaves the papers it had done whole
            try:
                kept = paperindex.update(waiting, embed=embed, conn=conn, encode=encode)
                indexed, documents = indexed + kept["indexed"], kept["documents"]
            except Exception as exc:  # noqa: BLE001 - the passages are searchable without it; the run's end catches up
                print(f"  paper index not updated for {len(waiting)} papers ({exc.__class__.__name__}: {exc})", flush=True)
                behind += waiting
            waiting = []
        if n % 25 == 0 or n == len(rows):
            print(f"  {n} of {len(rows)}: " + ", ".join(f"{v} {k}" for k, v in counts.items() if v), flush=True)
    if done:
        build.resolve_refs(conn)
        told = io.StringIO()
        with contextlib.redirect_stdout(told):  # (its count of the paper index would be of the papers left behind only)
            build.finish(conn, behind or done[-1:], embed, encode)
        for line in told.getvalue().splitlines():
            if "paper index:" not in line:
                print(line)
        print(f"  paper index: {indexed} papers done, {documents or paperindex.update(done[-1:], embed=embed, conn=conn, encode=encode)['documents']} documents in all")
        build.write_status()
    print("ahead index done: " + ", ".join(f"{v} {k}" for k, v in counts.items() if v))
    return 0


# ------------------------------------------------------------------------------------------------- taking things out
def _remove(conn: sqlite3.Connection, a: sqlite3.Row, forget: bool = True) -> None:
    """Take one paper out of the index (only while its row is still the one made here) and out of the store; with
    `forget`, its row in `ahead` too, which frees its name."""
    from . import build, paperindex

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    with conn:
        if a["citekey"] and "papers" in tables:
            row = conn.execute("SELECT source_page FROM papers WHERE citekey = ?", (a["citekey"],)).fetchone()
            if row is not None and not (row[0] or ""):
                build.delete_paper(conn, a["citekey"])
                paperindex.drop(conn, a["citekey"])
        if forget:
            conn.execute("DELETE FROM ahead WHERE openalex = ?", (a["openalex"],))
    for name in ([a["file"], a["file"] + ".json", a["file"] + ".original"] if a["file"] else []):  # (a PDF's reading, and an OCR'd PDF's original, are kept beside it)
        if (STORE / name).exists():
            (STORE / name).unlink()


def cmd_tidy(dry_run: bool = False) -> int:
    conn = open_db()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    kept = {r[0]: r[1] for r in conn.execute(f"SELECT openalex, citekey FROM candidates WHERE {KEPT}")} if "candidates" in tables else {}
    found = status.read(WIKI)["works"]
    out = []
    for a in conn.execute("SELECT * FROM ahead").fetchall():
        key, work = a["openalex"], found.get(a["openalex"])
        if key not in kept:
            out.append((a, "its work is no longer in scope (excluded, or another record of its work is kept)", True))
        elif work and work["wiki"] and work["citekey"] != a["citekey"]:
            out.append((a, f"its work is in the wiki as {work['citekey']}", True))
        elif work and work["wiki"]:
            row = conn.execute("SELECT source_page FROM papers WHERE citekey = ?", (a["citekey"],)).fetchone() if "papers" in tables else None
            if row is not None and (row[0] or ""):
                out.append((a, "the wiki has indexed it from raw/: the store's copy is not needed", True))
            # else: the page is written and `litwik build <citekey>` has not run yet: the search keeps this copy until then
    for a, why, _ in out:
        print(f"  {a['citekey'] or a['openalex']}: {why}")
        if not dry_run:
            _remove(conn, a)
    if out and not dry_run:
        from . import build

        build.write_status()
    print(f"ahead tidy: {len(out)} {'would be ' if dry_run else ''}taken out")
    return 0


def cmd_drop(citekeys: list[str], everything: bool = False) -> int:
    conn = open_db()
    rows = (conn.execute("SELECT * FROM ahead").fetchall() if everything
            else [r for k in citekeys for r in conn.execute("SELECT * FROM ahead WHERE citekey = ?", (k,)).fetchall()])
    unknown = sorted(set(citekeys) - {r["citekey"] for r in rows})
    for a in rows:
        _remove(conn, a)
    if rows:
        from . import build

        build.write_status()
    print(f"ahead drop: {len(rows)} taken out of the index and the store" + (f"; not known here: {', '.join(unknown)}" if unknown else ""))
    return 1 if unknown else 0


# ----------------------------------------------------------------------------------------------------------- report
def summary(wiki=WIKI) -> dict:
    """Where the work stands, for `litwik ahead` and the app."""
    store = wiki.fulltext_dir
    files = [p for p in store.iterdir() if p.suffix.lower() in (".xml", ".pdf")] if store.is_dir() else []
    out = {"store": str(store), "files": len(files), "megabytes": round(sum(p.stat().st_size for p in files) / 1e6, 1), "states": {},
           "staged": len(list((store / "inbox").glob("*.pdf"))) if (store / "inbox").is_dir() else 0}
    if not wiki.db_path.is_file():
        return out
    conn = sqlite3.connect(f"file:{wiki.db_path.as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ahead'").fetchone():
            out["states"] = dict(conn.execute("SELECT state, count(*) FROM ahead GROUP BY state").fetchall())
    finally:
        conn.close()
    return out


def cmd_plan(limit: int, retry: bool = False) -> int:
    conn = open_db(write=False)
    todo, left = eligible(conn, retry)
    print(f"ahead plan: {len(todo)} works could be fetched from PMC" + (f"; the next {min(limit, len(todo))}:" if limit and todo else ""))
    for r in todo[:limit]:
        print(f"  {fetch_paper.norm_pmcid(r['pmcid'])}  {r['year'] or ''}  {(r['first_author'] or '')[:24]}: {(r['title'] or '')[:90]}")
    for why, n in left.items():
        if n:
            print(f"  left: {n} {why}")
    pdf = eligible_pdf(conn, retry)
    if pdf:
        hosts: dict[str, int] = {}
        for r in pdf:
            host = urllib.parse.urlsplit(r["oa_pdf"]).hostname or "?"
            hosts[host] = hosts.get(host, 0) + 1
        top = ", ".join(f"{h} {n}" for h, n in sorted(hosts.items(), key=lambda x: -x[1])[:6])
        print(f"  {len(pdf)} works without XML have an open PDF on record (litwik ahead fetch --pdf): {top}")
    loc = len(eligible_locations(conn, retry))
    if loc:
        print(f"  {loc} works without XML or an open PDF could be asked of OpenAlex for open locations (litwik ahead fetch --locations)")
    return 0


def cmd_status() -> int:
    s = summary()
    conn = open_db(write=False)
    todo, left = eligible(conn)
    print(f"{WIKI.name}: full text ahead of the wiki")
    print(f"  store: {s['store']} ({s['files']} files, {s['megabytes']} MB)")
    if s["staged"]:
        print(f"  {s['staged']:>6}  PDFs handed over by the browser extension, waiting (litwik ahead index takes them in)")
    for state in ("indexed", "fetched", "no-text", "no-xml", "no-pdf", "mismatch", "failed"):
        if s["states"].get(state):
            print(f"  {s['states'][state]:>6}  {state}")
    print(f"  {len(todo):>6}  could be fetched next (litwik ahead plan)")
    pdf = len(eligible_pdf(conn))
    if pdf:
        print(f"  {pdf:>6}  without XML, with an open PDF on record (litwik ahead fetch --pdf)")
    for why, n in left.items():
        if n and why not in ("in the store already",):
            print(f"  {n:>6}  {why}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik ahead", description="Full text ahead of the wiki: papers in the search "
                                     "that have no source page yet.")
    sub = parser.add_subparsers(dest="step")
    sub.add_parser("status")
    p = sub.add_parser("plan")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--retry", action="store_true")
    p = sub.add_parser("fetch")
    p.add_argument("--limit", type=int, default=0, help="at most this many works (default: all that could be fetched)")
    p.add_argument("--retry", action="store_true", help="also the works a fetch failed for, or PMC had no XML for")
    p.add_argument("--pdf", action="store_true", help="for the works PMC gives no XML for: the open PDF their record names")
    p.add_argument("--locations", action="store_true", help="for the works PMC gives no XML for and no open PDF was had "
                   "from: every open PDF address OpenAlex lists for them now")
    p = sub.add_parser("add")
    p.add_argument("files", nargs="*", help="PDFs you have, each for a work in scope")
    p.add_argument("--work", default="", help="the work's ID (W...), when the PDF names no DOI")
    p.add_argument("--staged", action="store_true", help="the PDFs the browser extension handed over")
    p = sub.add_parser("index")
    p.add_argument("citekeys", nargs="*", help="index these papers of the store again (default: what was newly fetched)")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--no-embed", action="store_true", help="full text only: no vectors are made")
    p.add_argument("--all", action="store_true", help="every paper of the store again, not only the newly fetched")
    p = sub.add_parser("tidy")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("drop")
    p.add_argument("citekeys", nargs="*")
    p.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if args.step == "plan":
        return cmd_plan(args.limit, args.retry)
    if args.step == "fetch":
        if args.pdf and args.locations:
            parser.error("--pdf and --locations are two steps: run --pdf first, then --locations")
        if args.locations:
            return cmd_fetch_locations(args.limit, args.retry)
        return cmd_fetch_pdf(args.limit, args.retry) if args.pdf else cmd_fetch(args.limit, args.retry)
    if args.step == "add":
        if not args.files and not args.staged:
            parser.error("name the PDFs to add, or --staged")
        return cmd_add(args.files, args.work, args.staged)
    if args.step == "index":
        return cmd_index(args.limit, embed=not args.no_embed, everything=args.all, citekeys=args.citekeys)
    if args.step == "tidy":
        return cmd_tidy(args.dry_run)
    if args.step == "drop":
        if not args.citekeys and not args.all:
            parser.error("name the citekeys to take out, or --all")
        return cmd_drop(args.citekeys, args.all)
    return cmd_status()


if __name__ == "__main__":
    sys.exit(main())

"""Papers' PDFs: which ones a wiki still needs, and bringing them in through your own browser.

Usage:
  litwik pdfs            the papers whose PDF is still needed, the most cited by the topic pages first
  litwik pdfs --all      also the PDFs waiting in raw/inbox/, and filed PDFs whose figures are still to extract
  litwik pdfs --json     the same, as JSON
  litwik pdfs file [CITEKEY ...] [--dry-run]
                         file the PDFs waiting in raw/inbox/ (all of them, or these): see "Filing" below

A paper needs its PDF when its source page has no raw/papers/<citekey>.pdf: the version of record or the accepted
manuscript, as CLAUDE.md section 3 names them. A page read from a preprint that has no published version wants
raw/papers/<citekey>-preprint.pdf instead. Most of these papers have full-text XML and figure legends but no figure
images, because their publishers refuse scripts (wiki/pdf-checklist.md). The list is ranked by how often the topic
pages (wiki/concepts, circuits, methods and debates) cite the paper outside their generated regions.

The local service (service.py) serves:
  GET  /api/wikis/<wiki>/pdfs             the list, what is in raw/inbox/, and what was filed lately
  GET  /api/wikis/<wiki>/pdfs/<citekey>   one paper: its state, and where to get it (doi.org, PMC, open access)
  POST /api/wikis/<wiki>/pdfs/file        file the waiting PDFs now, as `litwik pdfs file`
  GET  /api/pdfs/match?doi=<doi>          the papers of the served wikis a DOI belongs to
  POST /api/pdfs/inbox?doi=<doi>          a PDF, saved as raw/inbox/<citekey>.pdf in each wiki that needs it
(A POST carries the header X-Litwik, as every request that changes something must, service.refusal; the browser
extension's own origin is let through on /api/pdfs/inbox and /api/pdfs/match without it, extension_may.)

In the app the list is a filter of the Library, "Missing PDFs" (works.py takes the papers from `library` below).

Filing by itself. Whoever puts a PDF in raw/inbox/ means it for the wiki, so the service files it without being
asked (Watcher below, started by `litwik service`): it looks at each served wiki's inbox every few seconds, and at
once when the extension has saved a file. A PDF is filed when it has stopped changing between two looks. One the
wiki cannot place stays in the inbox and is tried again only when the inbox changes. Only one process files a
wiki's inbox at a time. The PDFs filed this way on one day share one entry in log.md.

A paper the wiki has not read can be handed over too. When a DOI is no source page's but is a work in scope (the
candidates table), its PDF is not for raw/: it goes to `<kb dir>/fulltext/inbox/<work, percent-encoded>.pdf`, where
`litwik ahead index` takes it into the full-text store and the search (ahead.py). The file is kept only when it names
a DOI of that work as its own or, naming none, shows the work's title on its first page.

The match and inbox routes are for litwik's Chrome extension, which lives in a repository of its own (EXTENSION_URL).
It fetches a paper's PDF with your own browser session, only when you click its button, one paper at a time. The service lets that one extension's origin
through on those two routes and nowhere else (LocalOnly in service.py). The citekey a PDF is saved under always
comes from matching its DOI against the source pages, never from the request.

Filing is the mechanical half of the vault's "process inbox" step, for PDFs named after their paper. For each:
  - the PDF is checked again (whole, opens, and does not give another paper's DOI as its own), then moved to
    raw/papers/, never over a file;
  - each figure the paper's XML labels (Figure N, Figure SN, Extended Data Figure N, eLife figure supplements) whose
    legend is found in the PDF's text gets an image: the PDF page that holds it (or the image-only page beside a
    text-only legend page), rendered at 150 dpi under the name the parser looks for (figures.py's rules). An image
    already there is kept;
  - the source page's `figures:` goes up to `images` when every main figure has an image, else to `pdf-only`; it is
    never lowered, and nothing else on the page changes;
  - the paper's row leaves wiki/pdf-checklist.md and a line goes under "Filed from the inbox".
A supplement (<citekey>-supp-<N>.pdf, or a file whose first words say it is one) is filed as <citekey>-supp-<N>.pdf
and changes nothing else. A preprint of the work, beside a page read from the published version, is filed as
<citekey>-preprint.pdf with <citekey>-preprint-... images (labels from <citekey>-preprint.xml), and leaves the page
and the checklist alone; the published PDF of a page read from its preprint is left for the upgrade (CLAUDE.md).
Each run that files or leaves anything writes a JSON report to <kb dir>/pdfs/file-<time>.json and one `ingest` entry
to log.md (a run of the watcher: only when it filed something), for the agent that then re-reads each paper (CLAUDE.md, Process inbox, step 2): re-reading the PDF,
correcting the page and its Figures section, `raw:`, and rebuilding the paper stay with that agent.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

from . import config, ocr

# The extension's ID follows from the public key in its manifest.json ("key"), so it is the same wherever its folder
# is loaded from. LocalOnly lets this exact origin through on EXTENSION_PATHS only.
EXTENSION_ID = "njhaofimhealchhomadlbilkmijmgcfg"
EXTENSION_ORIGIN = f"chrome-extension://{EXTENSION_ID}"
# The extension's own page (its repository), where the app sends people to get and install it. litwik carries no
# copy of the extension.
EXTENSION_URL = "https://github.com/jwingert/litwik-extension"
EXTENSION_PATHS = frozenset({"/api/pdfs/match", "/api/pdfs/inbox"})

MAX_BYTES = 150 * 2**20  # an article with its figures is rarely above 30 MB
TOPIC_FOLDERS = ("concepts", "circuits", "methods", "debates")
CITEKEY = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# a generated region, as wikiindex.py reads it: <!-- litwik:generated start: findings --> ... <!-- litwik:generated end -->
GENERATED = re.compile(r"<!--\s*litwik:generated start(?::\s*[\w-]+)?\s*-->.*?<!--\s*litwik:generated end\s*-->", re.S)
LINK = re.compile(r"(?<!!)\[\[([^\[\]|#\n]+)")  # [[target]], [[target|alias]], [[target#section]]; not ![[embeds]]
DOI = re.compile(r"10\.\d{4,9}/[^\s\"'<>\[\]{}|\\^`]+", re.I)
# preprint servers: bioRxiv and medRxiv, arXiv, Research Square, SSRN, Preprints.org, OSF's servers, Authorea, ChemRxiv
PREPRINT_DOI = re.compile(r"^10\.(1101|48550|21203|2139|20944|31234|31219|31222|22541|26434)/")
# what a publisher's address adds after the DOI: /full, /pdf, .pdf, .full.pdf ...
URL_TAIL = re.compile(r"(?:/(?:full|abstract|pdf|epdf|pdfdirect|meta|summary|figures|references|html)"
                      r"|\.(?:pdf|full|abstract|short|long|html?))+$")


def extension_may(path: str, origin: str) -> bool:
    """Whether a request with this browser Origin may pass LocalOnly: only the pinned extension, matched exactly,
    and only on the two routes it uses."""
    return origin == EXTENSION_ORIGIN and path in EXTENSION_PATHS


# ---------------------------------------------------------------- DOIs
def plain_doi(value: str) -> str:
    """The DOI in `value` (a DOI, 'doi:...', a doi.org link or another address that holds one), bare and in lower
    case; '' when there is none."""
    m = DOI.search(urllib.parse.unquote(str(value or "")))
    if not m:
        return ""
    doi = re.split(r"[?#&\s]", m.group(0))[0].lower().rstrip(".,;:")
    while doi.endswith(")") and doi.count(")") > doi.count("("):  # a sentence's closing bracket, not the DOI's
        doi = doi[:-1].rstrip(".,;:")
    return doi


def doi_forms(doi: str) -> list[str]:
    """A DOI as read from a page or an address, then the DOIs it may stand for: without the tail a publisher's
    address adds, without a bioRxiv version (v2), and an eLife version's or figure's DOI as the article's."""
    forms = [doi]

    def add(form: str) -> None:
        if form and "/" in form and form not in forms:
            forms.append(form)

    add(URL_TAIL.sub("", doi))
    for form in list(forms):
        for pattern in (r"^(10\.1101/[\d.]+)v\d+$", r"^(10\.7554/elife\.\d+)\.\d+$"):
            m = re.match(pattern, form)
            if m:
                add(m.group(1))
    return forms


def shorter(doi: str) -> list[str]:
    """A DOI read from an address that goes on after it ('10.1126/science.aav7893/suppl_file/sm.pdf', a supplement's
    address) with its last segments taken off one at a time, longest first. Only ever compared with known DOIs."""
    prefix, _, rest = doi.partition("/")
    parts = rest.split("/")
    return [f"{prefix}/{'/'.join(parts[:i])}" for i in range(len(parts) - 1, 0, -1)]


def dois_in(text: str) -> list[str]:
    """The DOIs a text gives, in order, once each. A DOI broken over two lines is also read joined."""
    joined = re.sub(r"(10\.\d{4,9}/\S*[./-])\s*\n\s*(\S)", r"\1\2", text)
    out: list[str] = []
    for source in (text, joined):
        for m in DOI.finditer(source):
            doi = plain_doi(m.group(0))
            if doi and doi not in out:
                out.append(doi)
    return out


# ---------------------------------------------------------------- the wiki's pages
def head_fields(path: Path) -> dict[str, str]:
    """Top-level `key: value` pairs of a page's YAML frontmatter, values as raw strings (as common.frontmatter, but
    reading only the head of the file)."""
    fields: dict[str, str] = {}
    with path.open(encoding="utf-8") as f:
        if f.readline().strip() != "---":
            return fields
        for line in f:
            if line.rstrip() == "---":
                break
            m = re.match(r"^([A-Za-z_]+):\s*(.*)$", line.rstrip("\n"))
            if m:
                fields[m.group(1)] = m.group(2).strip()
    return fields


def field(fm: dict[str, str], key: str) -> str:
    """A frontmatter value without quotes; '' for YAML's null. ('none' stays: it is a value of `figures`.)"""
    value = fm.get(key, "").strip().strip("'\"").strip()
    return "" if value.lower() in ("null", "~") else value


def raw_of(fm: dict[str, str]) -> str:
    """The raw: path, without quotes or a note after it (as lint.raw_path)."""
    value = fm.get("raw", "").strip()
    if value[:1] in ("'", '"'):
        end = value.find(value[0], 1)
        value = value[1:end] if end > 0 else value[1:]
    value = re.sub(r"\s+#.*$", "", value).strip()
    return value.split()[0] if value.startswith("raw/") else value


def version_of(citekey: str, raw: str) -> str:
    """'preprint' when raw: names a <citekey>-preprint file, 'published' when it names another file of the paper,
    else '' (the rule of lint.version_of and parse.page_version)."""
    if not raw.startswith("raw/"):
        return ""
    name = Path(raw).name
    for version, stem in (("preprint", f"{citekey}-preprint"), ("published", citekey)):
        if Path(name).stem == stem or name.startswith(f"{stem}-supp-"):
            return version
    return ""


def short_cite(authors: str, year: str) -> str:
    """'[Niell CM, Stryker MP]' and 2010 -> 'Niell & Stryker 2010' (as common.short_cite)."""
    names = [a.strip().strip("'\"") for a in authors.strip("[]").split(",") if a.strip()]
    if not names:
        return str(year)
    first = names[0].split()[0]
    if len(names) == 2:
        return f"{first} & {names[1].split()[0]} {year}"
    return f"{first}{' et al.' if len(names) > 2 else ''} {year}"


def _names(folder: Path) -> set[str]:
    """The files of a folder by name, leaving out a `.` name: a PDF still being written waits as `.<name>.part`."""
    return {p.name for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")} if folder.is_dir() else set()


def _stamp(*folders: Path) -> tuple:
    """The files of these folders with their times and sizes: what the cached readings below depend on. One listing
    per folder; on Windows the listing carries the times, so nothing is opened."""
    out = []
    for folder in folders:
        try:
            with os.scandir(folder) as entries:
                out.append(tuple(sorted((e.name, e.stat().st_mtime_ns, e.stat().st_size) for e in entries if e.is_file())))
        except OSError:
            out.append(())
    return tuple(out)


_CACHE: dict[tuple[str, str], tuple[tuple, object]] = {}  # (what, wiki folder) -> (stamp, value)


def _cached(what: str, wiki: config.Wiki, stamp: tuple, make):
    """A reading of the wiki's files, made again only when their stamp changes (the app asks every few seconds)."""
    key = (what, str(wiki.root))
    held = _CACHE.get(key)
    if held is None or held[0] != stamp:
        held = (stamp, make())
        _CACHE[key] = held
    return held[1]


def papers(wiki: config.Wiki) -> list[dict]:
    """Every source page of the wiki: the PDF it wants, and whether that PDF is filed, waiting in raw/inbox/, or
    missing. A filed PDF whose page still says `figures: none` or `pdf-only` has figures to extract. Each call gets
    its own copies, which callers may add to."""
    folders = (wiki.root / "wiki" / "sources", wiki.root / "raw" / "papers", wiki.root / "raw" / "inbox")
    return [dict(p) for p in _cached("papers", wiki, _stamp(*folders), lambda: _read_papers(wiki))]


def _read_papers(wiki: config.Wiki) -> list[dict]:
    have, inbox = _names(wiki.root / "raw" / "papers"), _names(wiki.root / "raw" / "inbox")
    out = []
    for path in sorted((wiki.root / "wiki" / "sources").glob("*.md")):
        key = path.stem
        if not CITEKEY.match(key):
            continue
        fm = head_fields(path)
        if field(fm, "type") not in ("", "source"):
            continue
        version, doi = version_of(key, raw_of(fm)), plain_doi(field(fm, "doi"))
        want = f"{key}-preprint.pdf" if version == "preprint" and PREPRINT_DOI.match(doi) else f"{key}.pdf"
        figures = field(fm, "figures")
        status = (("extract" if figures in ("none", "pdf-only") else "filed") if want in have
                  else "waiting" if want in inbox else "missing")
        pmcid = field(fm, "pmcid").upper()
        note = ""
        if version == "preprint" and want == f"{key}.pdf":
            note = "read from a preprint: the published PDF starts an upgrade (CLAUDE.md, Upgrade a preprint page)"
        openalex = field(fm, "openalex").rsplit("/", 1)[-1]  # (W123..., as the candidates table has it)
        out.append({
            "citekey": key, "openalex": openalex, "title": field(fm, "title"), "cite": short_cite(field(fm, "authors"), field(fm, "year")),
            "year": field(fm, "year"), "journal": field(fm, "journal"), "doi": doi, "pmid": field(fm, "pmid"),
            "pmcid": pmcid if pmcid.startswith("PMC") else (f"PMC{pmcid}" if pmcid.isdigit() else ""),
            "figures": figures, "version": version, "want": want, "status": status, "note": note,
            "preprint_pdf": want != f"{key}-preprint.pdf" and f"{key}-preprint.pdf" in have})
    return out


def topic_citations(wiki: config.Wiki) -> dict[str, dict]:
    """How often each page is cited ([[citekey...]]) by the topic pages, outside their generated regions."""
    folders = [wiki.root / "wiki" / folder for folder in TOPIC_FOLDERS]
    return _cached("citations", wiki, _stamp(*folders), lambda: _count_citations(wiki))


def _count_citations(wiki: config.Wiki) -> dict[str, dict]:
    counts: dict[str, int] = {}
    pages: dict[str, set[str]] = {}
    for folder in TOPIC_FOLDERS:
        for path in sorted((wiki.root / "wiki" / folder).glob("*.md")):
            text = GENERATED.sub("", path.read_text(encoding="utf-8"))
            for m in LINK.finditer(text):
                key = m.group(1).strip().lower()
                counts[key] = counts.get(key, 0) + 1
                pages.setdefault(key, set()).add(path.stem)
    return {key: {"count": n, "pages": sorted(pages[key])} for key, n in counts.items()}


def _db(wiki: config.Wiki) -> sqlite3.Connection | None:
    """The knowledge base, read-only, when it has a candidates table; None otherwise (a new wiki, a locked file)."""
    if not wiki.db_path.is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{urllib.parse.quote(wiki.db_path.as_posix(), safe='/:')}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("SELECT doi, oa_pdf, duplicate_of, dup_relation FROM candidates LIMIT 1")
        return conn
    except sqlite3.Error:
        return None


def open_access(wiki: config.Wiki) -> dict[str, str]:
    """DOI -> the open-access address OpenAlex gave at discovery, when it is not PMC's or doi.org's own (the
    links already offer those)."""
    stamp = tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in (wiki.db_path, Path(f"{wiki.db_path}-wal")))
    return _cached("open_access", wiki, stamp, lambda: _read_open_access(wiki))


def _read_open_access(wiki: config.Wiki) -> dict[str, str]:
    conn = _db(wiki)
    if conn is None:
        return {}
    try:
        rows = conn.execute("SELECT doi, oa_pdf FROM candidates WHERE doi != '' AND oa_pdf != ''").fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    skip = re.compile(r"^https?://([^/]*\.)?(ncbi\.nlm\.nih\.gov|europepmc\.org|doi\.org)/", re.I)
    return {plain_doi(r["doi"]): r["oa_pdf"] for r in rows if r["oa_pdf"].startswith("http") and not skip.match(r["oa_pdf"])}


def links(item: dict, oa: dict[str, str]) -> dict[str, str]:
    """Where to get the paper: its publisher's page (doi.org), an open-access copy, PMC, Europe PMC's PDF of a
    free-to-read article (it opens in the browser, where the extension saves it), PubMed."""
    out = {}
    if item["doi"]:
        out["doi"] = "https://doi.org/" + urllib.parse.quote(item["doi"], safe="/:;()._-")
    if oa.get(item["doi"]):
        out["open_access"] = oa[item["doi"]]
    if item["pmcid"]:
        out["pmc"] = f"https://pmc.ncbi.nlm.nih.gov/articles/{item['pmcid']}/"
        out["europe_pmc"] = f"https://europepmc.org/articles/{item['pmcid']}?pdf=render"
    if item["pmid"].isdigit():
        out["pubmed"] = f"https://pubmed.ncbi.nlm.nih.gov/{item['pmid']}/"
    return out


def _filled(wiki: config.Wiki, items: list[dict]) -> list[dict]:
    cites, oa = topic_citations(wiki), open_access(wiki)
    for item in items:
        cited = cites.get(item["citekey"], {"count": 0, "pages": []})
        item |= {"citations": cited["count"], "cited_on": cited["pages"], "links": links(item, oa)}
    return items


def needs(wiki: config.Wiki) -> dict:
    """The papers whose PDF is not filed (missing, or waiting in raw/inbox/), and filed ones whose figures are
    still to extract, each with its links; ranked by how often the topic pages cite it. Also the other PDFs waiting
    under a paper's name (supplements, a preprint beside a published page), and the files in raw/inbox/ named for
    no paper."""
    every = papers(wiki)
    counts = {status: sum(p["status"] == status for p in every) for status in ("missing", "waiting", "extract", "filed")}
    items = _filled(wiki, [p for p in every if p["status"] != "filed"])
    items.sort(key=lambda p: (-p["citations"], -len(p["cited_on"]), p["citekey"]))
    files, unmatched = inbox_scan(wiki, every)
    by_item, others = {p["citekey"]: p for p in items}, []
    for f in files:
        if f["kind"] != "article":
            others.append({"citekey": f["page"]["citekey"], "cite": f["page"]["cite"], "file": f["name"], "kind": f["kind"]}
                          | ({"identified": f["identified"]} if f.get("identified") else {}))
        elif f.get("identified"):  # the paper's PDF under a name of its own: the paper waits, with that file
            item = by_item.get(f["page"]["citekey"])
            if item is not None and item["status"] == "missing":
                item |= {"status": "waiting", "waiting_file": f["name"], "identified": f["identified"]}
                counts["missing"], counts["waiting"] = counts["missing"] - 1, counts["waiting"] + 1
            else:
                unmatched.append({"file": f["name"], "why": f"it is {f['page']['cite']}'s PDF, which is filed or waiting already"})
    named = {f["name"] for f in files} | {u["file"] for u in unmatched}
    other = sorted(n for n in _names(wiki.root / "raw" / "inbox") if n not in named and not n.startswith("."))
    return {"wiki": wiki.name, "counts": counts | {"sources": len(every)}, "items": items, "others_waiting": others,
            "inbox_unmatched": unmatched, "inbox_other": other, "extension_id": EXTENSION_ID, "extension": extension_info(wiki)}


def library(wiki: config.Wiki) -> dict[str, dict]:
    """For the Library's "Missing PDFs" filter: the papers whose PDF is neither filed nor waiting, by citekey, each with
    its place in the ranking (the most cited by the topic pages first) and the links to get it."""
    listed = [p for p in needs(wiki)["items"] if p["status"] == "missing"]
    return {p["citekey"]: {"rank": i, "figures": p["figures"], "links": p["links"], "note": p["note"],
                           "citations": p["citations"], "cited_on": len(p["cited_on"])} for i, p in enumerate(listed, 1)}


def extension_info(wiki: config.Wiki) -> dict:
    """What the app's link to the extension needs: its page. How to get and install it is written there, not in the
    app."""
    return {"id": EXTENSION_ID, "url": EXTENSION_URL}


def one(wiki: config.Wiki, citekey: str) -> dict | None:
    """One paper's PDF state and links, or None when the wiki has no source page by that name."""
    found = [p for p in papers(wiki) if p["citekey"] == citekey]
    return _filled(wiki, found)[0] if found else None


# ---------------------------------------------------------------- which paper a DOI is
def _related(wiki: config.Wiki, forms: list[str], by_doi: dict[str, dict]) -> list[dict]:
    """Other records of a work the wiki has a page for: the work's preprint, a correction, a conference abstract.
    The candidates table says which (dedupe.py: duplicate_of and dup_relation)."""
    conn = _db(wiki)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "SELECT d.doi, d.dup_relation, k.doi AS kept FROM candidates d JOIN candidates k ON k.openalex = d.duplicate_of "
            f"WHERE lower(d.doi) IN ({','.join('?' * len(forms))})", forms).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [{"relation": r["dup_relation"] or "another record", "kept_doi": plain_doi(r["kept"]), "page": by_doi[plain_doi(r["kept"])]}
            for r in rows if plain_doi(r["kept"]) in by_doi]


# ---------------------------------------------------------------- a work in scope that the wiki has not read
SCOPE_TAKES = ("", "same-record", "repository-copy", "preprint", "preprint-version")  # the records of a work whose PDF is its text
STORED = ("fetched", "indexed", "no-text")  # ahead.py's states in which the work's full text is in the store


def staged_dir(wiki: config.Wiki) -> Path:
    """Where a PDF handed over for a work the wiki has not read waits; `litwik ahead index` takes it from there."""
    return wiki.fulltext_dir / "inbox"


def work_file_name(work_id: str) -> str:
    """The name a work's PDF waits under in staged_dir. A record ID (`W…`, `PMID:…`, `PPR:PPR…`, `DOI:10.…/…`) may hold
    `:` or `/`, which Windows or any file system refuses in a name, so the ID is percent-encoded. The encoding is
    reversible (work_of_file), and a name without `%` decodes to itself."""
    return urllib.parse.quote(work_id, safe="") + ".pdf"


def work_of_file(path: Path) -> str:
    """The record ID of the work a PDF in staged_dir waits for: its name, percent-decoded (work_file_name). A record ID
    may hold `:` or `/`, which Windows or any file system refuses in a name; a name without `%` decodes to itself."""
    return urllib.parse.unquote(path.stem)


def staged(wiki: config.Wiki) -> list[str]:
    """The PDFs waiting there, by the work they are for."""
    folder = staged_dir(wiki)
    return sorted(work_of_file(p) for p in folder.glob("*.pdf")) if folder.is_dir() else []


def _work_cite(conn: sqlite3.Connection, tables: set[str], work: sqlite3.Row) -> str:
    names: list[str] = []
    if "work_authors" in tables:
        row = conn.execute("SELECT authors FROM work_authors WHERE openalex = ?", (work["openalex"],)).fetchone()
        try:
            names = [n for n in json.loads(row[0] or "[]") if isinstance(n, str)] if row else []
        except ValueError:
            names = []
    names = names or ([work["first_author"]] if work["first_author"] else [])

    def surname(name: str) -> str:
        parts = name.replace(",", " ").split()
        if not parts:
            return ""
        return " ".join(parts[:-1]) if len(parts) > 1 and re.fullmatch(r"[A-Z]{1,4}", parts[-1]) else parts[-1]

    who = surname(names[0]) if names else ""
    who += " et al." if len(names) > 2 else f" & {surname(names[1])}" if len(names) == 2 else ""
    return f"{who} {work['year'] or ''}".strip() or (work["title"] or "")[:60]


def scope_works(wiki: config.Wiki, forms: list[str]) -> list[dict]:
    """The works in scope that the wiki has not read and that one of these DOIs is a record of. Each says which record
    the DOI is (`relation`: '' for the work's kept record, else what dedupe called it), whether its PDF is wanted
    (`status`: wanted, waiting in the inbox, stored already, or other when the DOI is a record whose PDF is not the
    work's text, a conference abstract or a correction), and every DOI the work goes by (`dois`)."""
    conn = _db(wiki)
    if conn is None or not forms:
        return []
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        waiting, out, seen = set(staged(wiki)), [], set()
        rows: list = []
        for form in forms:  # the DOI as it was read first, then what it may stand for: the first that is a record's decides
            rows = conn.execute("SELECT openalex, duplicate_of, dup_relation FROM candidates WHERE lower(doi) = ?", (form,)).fetchall()
            if rows:
                break
        for r in rows:
            work = conn.execute("SELECT openalex, doi, title, year, venue, first_author, type, citekey FROM candidates "
                                "WHERE openalex = ? AND decision = 'include' AND duplicate_of IS NULL", (r["duplicate_of"] or r["openalex"],)).fetchone()
            if work is None or (work["citekey"] or "") or work["openalex"] in seen:
                continue  # out of scope; or the wiki's own (it has a source page, or a batch is reading it)
            stage = conn.execute("SELECT stage FROM work_status WHERE openalex = ?", (work["openalex"],)).fetchone() if "work_status" in tables else None
            if stage is not None and stage[0] in ("wiki", "removed"):
                continue
            seen.add(work["openalex"])
            relation = (r["dup_relation"] or "another record") if r["duplicate_of"] else ""
            held = conn.execute("SELECT state, citekey FROM ahead WHERE openalex = ?", (work["openalex"],)).fetchone() if "ahead" in tables else None
            dois = {plain_doi(work["doi"])} | {plain_doi(d[0]) for d in conn.execute("SELECT doi FROM candidates WHERE duplicate_of = ?", (work["openalex"],))}
            status = ("other" if relation not in SCOPE_TAKES else "stored" if held is not None and held["state"] in STORED
                      else "waiting" if work["openalex"] in waiting else "wanted")
            out.append({"openalex": work["openalex"], "doi": plain_doi(work["doi"]), "title": work["title"] or "",
                        "cite": _work_cite(conn, tables, work), "year": work["year"], "journal": work["venue"] or "", "relation": relation,
                        "version": "preprint" if (work["type"] or "") == "preprint" or relation.startswith("preprint") else "published",
                        "status": status, "stored_as": (held["citekey"] or "") if held is not None and held["state"] in STORED else "",
                        "wanted_link": "https://doi.org/" + plain_doi(work["doi"]) if plain_doi(work["doi"]) else "", "dois": sorted(dois - {""})})
        return out
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def pdf_names(read: dict, dois: set[str], title: str) -> tuple[str, str]:
    """('', the DOI it goes by) when a PDF Poppler has read (pdf_read) is this work's, else (why not, ''). It is the
    work's when it names one of the work's DOIs as its own; when it names none at all, when its first page shows the
    work's title ('' is then the DOI it goes by)."""
    known = {f for d in dois for f in doi_forms(d)}
    own = [plain_doi(d) for d in read.get("own") or []]
    for d in own:
        if set(doi_forms(d)) & known:
            return "", d
    if own and dois:
        return f"the PDF names {', '.join(own[:3])}, not a DOI of this work ({', '.join(sorted(dois))})", ""
    words = {w for w in re.findall(r"[a-z0-9]+", (title or "").lower()) if len(w) > 2}
    shown = set(re.findall(r"[a-z0-9]+", (read.get("page1") or "").lower()))
    if len(words) >= 4 and len(words & shown) >= 0.8 * len(words):
        return "", ""
    return "the PDF names no DOI, and its first page does not show the work's title", ""


Catalogue = dict[str, tuple[config.Wiki, dict[str, dict]]]


def catalogue(wikis: dict[str, config.Wiki], only: str = "") -> Catalogue:
    """Each served wiki (or only the one named) with its source pages by DOI."""
    return {name: (wiki, {p["doi"]: p for p in papers(wiki) if p["doi"]})
            for name, wiki in wikis.items() if not only or name == only}


def match(wikis: dict[str, config.Wiki], value: str, only: str = "", books: Catalogue | None = None, fill: bool = True,
          scope: bool = False) -> dict:
    """The served wikis' papers whose DOI this is. A DOI that is another record of a paper's work (its preprint, a
    correction) is not a match: it comes back under "related", with the DOI the wiki wants. "same-record" (the same
    document under a second DOI) is a match. `fill` adds each match's citations and links. `scope` adds, under
    "scope", the works in scope that a wiki has not read and that the DOI is a record of (scope_works)."""
    doi = plain_doi(value)
    out: dict = {"doi": doi, "matches": [], "related": [], "scope": []}
    if not doi:
        return out
    forms = doi_forms(doi)
    for name, (wiki, by_doi) in (catalogue(wikis, only) if books is None else books).items():
        hit = next((f for f in forms + shorter(forms[-1]) if f in by_doi), None)
        found = [by_doi[hit]] if hit else []
        for rel in ([] if hit else _related(wiki, forms, by_doi)):
            if rel["relation"] == "same-record":
                found.append(rel["page"])
            else:
                out["related"].append({"wiki": name, "relation": rel["relation"], "citekey": rel["page"]["citekey"],
                                       "cite": rel["page"]["cite"], "title": rel["page"]["title"], "wanted_doi": rel["kept_doi"],
                                       "wanted_link": "https://doi.org/" + rel["kept_doi"]})
        for page in (_filled(wiki, found) if fill else found):
            out["matches"].append({"wiki": name, "wiki_title": wiki.title} | page)
        if scope and not found and not any(r["wiki"] == name for r in out["related"]):
            for work in scope_works(wiki, forms) or scope_works(wiki, shorter(forms[-1])):  # the DOI itself before a shorter form of it
                out["scope"].append({"wiki": name, "wiki_title": wiki.title} | {k: v for k, v in work.items() if k != "dois"})
    return out


# ---------------------------------------------------------------- receiving a PDF
def poppler(name: str) -> str | None:
    """A Poppler tool (pdfinfo, pdftotext) on PATH or in its install folder (programs.py)."""
    from .programs import tool

    return tool(name)


def pdf_problem(data: bytes) -> str:
    """Why these bytes are not a whole PDF ('' when they are)."""
    if not data:
        return "nothing was sent"
    head = data[:1024]
    if b"%PDF-" not in head:
        if re.search(rb"<(!doctype|html|head|body|script)\b", head, re.I):
            return ("this is a web page, not a PDF: the publisher sent a page (a sign-in, a paywall or a browser check) "
                    "instead of the file")
        return "this is not a PDF: it does not start as a PDF file does"
    if b"%%EOF" not in data[-8192:]:
        return "the PDF is incomplete (it has no end-of-file marker): the download may have been cut short"
    return ""


SUPPLEMENT = re.compile(r"\b(?:(?:supplementary|supplemental|supporting) (?:materials?|information|info|data|methods|figures?|"
                        r"tables?|text|notes|appendix|experimental procedures)|si appendix)\b")


def is_supplement(read: dict | None) -> bool:
    """Whether a PDF is a paper's supplement, not the paper: its first words (the title area) name it so, as
    "Supplementary Materials for", "Supplemental Information" or "Supporting Information" do. A paper that mentions
    its supplement does so later on the page."""
    return bool(read and read.get("readable") and SUPPLEMENT.search(read.get("head", "")))


def by_title(books: Catalogue, read: dict | None) -> list[dict]:
    """The papers whose title (five words or more) stands on the PDF's first page: for a PDF that prints no DOI, as
    a supplement often does not."""
    text = (read or {}).get("page1", "")
    out = []
    for _, (_, by_doi) in books.items():
        for page in by_doi.values():
            title = _plain(page["title"])
            if len(title.split()) >= 5 and title in text:
                out.append(page)
    return out


def pdf_read(data: bytes) -> dict | None:
    """What Poppler reads from the file: whether it opens, its page count, the DOIs it gives as its own (`own`: those
    in its metadata, else those on its first page), every DOI of its metadata and first two pages (`dois`), and its
    first page as plain words (`page1`; `head`, the first 30 of them). None when Poppler is not installed."""
    pdfinfo, pdftotext = poppler("pdfinfo"), poppler("pdftotext")
    if not pdfinfo or not pdftotext:
        return None
    fd, tmp = tempfile.mkstemp(prefix="litwik-pdf-", suffix=".pdf")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)

        def run(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)

        info = run(pdfinfo, "-enc", "UTF-8", tmp)
        pages = re.search(r"^Pages:\s+(\d+)", info.stdout, re.M)
        if info.returncode != 0 or not pages:
            return {"readable": False, "why": (info.stderr or info.stdout).strip()[:300]}
        meta = dois_in(info.stdout + "\n" + run(pdfinfo, "-meta", tmp).stdout)  # Subject, Keywords, XMP (prism:doi)
        page1 = run(pdftotext, "-enc", "UTF-8", "-f", "1", "-l", "1", tmp, "-").stdout
        page2 = run(pdftotext, "-enc", "UTF-8", "-f", "2", "-l", "2", tmp, "-").stdout if int(pages.group(1)) > 1 else ""
        first, words = dois_in(page1), _plain_page(page1)
        return {"readable": True, "pages": int(pages.group(1)), "own": meta or first,
                "dois": list(dict.fromkeys(meta + first + dois_in(page2))), "page1": words,
                "head": " ".join(_plain(page1).split()[:30])}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"readable": True, "pages": None, "own": [], "dois": [], "page1": "", "head": "", "why": f"Poppler failed: {exc}"}
    finally:
        os.unlink(tmp)


def _host(value: str) -> str:
    """Only the host of where the PDF came from is kept: an address can carry a session's token."""
    host = urllib.parse.urlsplit(value if "://" in value else f"https://{value}").hostname or ""
    return host if re.fullmatch(r"[a-z0-9.-]{1,253}", host) else ""


STALE_PART_S = 300  # a .part file older than this with no target was left by a write that was cut off


def _stale_part(part: Path) -> bool:
    try:
        return time.time() - part.stat().st_mtime > STALE_PART_S
    except OSError:
        return False


def _write_new(target: Path, data: bytes) -> str:
    """Write a file that must not exist yet. '' when written; else why not (an existing file is never touched). The
    bytes go to `.<name>.part` first and are linked in under the name only when complete, so no reader sees half a
    file."""
    target.parent.mkdir(exist_ok=True)
    part = target.with_name("." + target.name + ".part")
    for retry in (False, True):
        try:
            f = open(part, "xb")
            break
        except FileExistsError:  # "exists" means the target itself: callers read it then
            if target.exists():
                return "exists"
            if not retry and _stale_part(part):  # a write cut off long ago: no live writer owns it
                part.unlink(missing_ok=True)
                continue
            return f"could not write {target.name}: another write of it is in progress or was cut off ({part.name})"
        except OSError as exc:
            return f"could not write {target.name}: {exc}"
    try:
        with f:
            f.write(data)
        os.link(part, target)
    except FileExistsError:
        return "exists"
    except OSError as exc:
        return f"could not write {target.name}: {exc}"
    finally:
        part.unlink(missing_ok=True)  # our own part file, never another: "xb" made it
    return ""


def set_aside(path: Path) -> Path:
    """Rename a refused file to the first of `<name>.refused`, `<name>.2.refused`, `<name>.3.refused`, … that does not
    exist; linked, then unlinked, so an earlier refused file is never replaced. The new path."""
    n = 1
    while True:
        new = path.with_name(f"{path.name}.refused" if n == 1 else f"{path.name}.{n}.refused")
        try:
            os.link(path, new)
        except FileExistsError:
            n += 1
            continue
        path.unlink()
        return new


def _save(wiki: config.Wiki, page: dict, data: bytes) -> tuple[bool, str]:
    """Write the PDF as raw/inbox/<the page's own name>; never over an existing file."""
    if (wiki.root / "raw" / "papers" / page["want"]).exists():
        return False, f"already filed as raw/papers/{page['want']}"
    why = _write_new(wiki.root / "raw" / "inbox" / page["want"], data)
    if why:
        return False, f"already waiting in raw/inbox/{page['want']}" if why == "exists" else why
    return True, f"raw/inbox/{page['want']}"


def supplement_name(wiki: config.Wiki, page: dict, data: bytes, exclude: Path | None = None) -> tuple[str | None, str]:
    """The name a supplement of the page takes: <stem>-supp-<N>.pdf (CLAUDE.md section 1), N one more than the
    highest supplement number the paper has in raw/papers or raw/inbox, of any file type. None, with the reason, when
    the same file is there already. `exclude` is a file not to count (the one being filed)."""
    import hashlib

    stem = page["want"].removesuffix(".pdf")
    pattern = re.compile(rf"^{re.escape(stem)}-supp-(\d+)\.[A-Za-z0-9]+$")
    digest, numbers = hashlib.sha256(data).hexdigest(), [0]
    for folder in (wiki.root / "raw" / "papers", wiki.root / "raw" / "inbox"):
        for name in sorted(_names(folder)):
            m, path = pattern.match(name), folder / name
            if not m or path == exclude:
                continue
            numbers.append(int(m[1]))
            if name.lower().endswith(".pdf") and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                return None, f"already there as raw/{folder.name}/{name}"
    return f"{stem}-supp-{max(numbers) + 1}.pdf", ""


def _save_supplement(wiki: config.Wiki, page: dict, data: bytes) -> tuple[bool, str]:
    """Write a supplement as raw/inbox/<citekey>-supp-<N>.pdf, the next number free; never over a file."""
    for _ in range(3):  # another save may take the number between the look and the write
        name, why = supplement_name(wiki, page, data)
        if name is None:
            return False, why
        why = _write_new(wiki.root / "raw" / "inbox" / name, data)
        if why != "exists":
            return (False, why) if why else (True, f"raw/inbox/{name}")
    return False, "could not find a free supplement number"


def _log(wiki: config.Wiki, record: dict) -> None:
    """One line per saved PDF in <kb dir>/pdf-inbox.jsonl, for the batch digest. A failure to log never undoes a save."""
    try:
        wiki.kb_dir.mkdir(parents=True, exist_ok=True)
        with (wiki.kb_dir / "pdf-inbox.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _papers(works) -> list[set[str]]:
    """The papers these works are, each as the DOIs it goes by. Each wiki keys its works by its own record ID (an
    OpenAlex ID in one, a PMID in another), so works are one paper when their DOIs meet, not when their IDs do."""
    papers: list[set[str]] = []
    for work in works:
        dois = (set(work["dois"]) | {work["doi"]}) - {""}
        met = [p for p in papers if p & dois] if dois else []
        papers = [p for p in papers if p not in met] + [dois.union(*met)]
    return papers


SCAN_WARNING = ("This PDF has no text on its first page: litwik ahead add --staged reads it with OCR, then checks that it "
                "is this work's.")


def receive(wikis: dict[str, config.Wiki], data: bytes, doi: str = "", only: str = "", source: str = "") -> tuple[int, dict]:
    """Take a PDF sent with the DOI of the page it came from (or none, from a tab showing the PDF itself), and save
    it as raw/inbox/<citekey>.pdf in every served wiki that has a page with that DOI and lacks its PDF. Gives the HTTP
    status and the answer.

    Refuses what is not a whole PDF, a DOI no page has, another record of a paper's work (its preprint), and a file
    that gives another of the wikis' papers as its own. When the DOI sent matches no page, or none was sent, the DOI
    the PDF gives as its own (in its metadata, else the only one on its first page) can name the paper; a first page
    that gives several DOIs, as a commentary citing its subject does, names none. A PDF that gives no DOI at all can
    be named by a paper's title on its first page.

    A supplement (its first words say "Supplementary Materials for", "Supplemental Information" ...) is saved as
    raw/inbox/<citekey>-supp-<N>.pdf, never under the paper's own name, unless the same file is there already.

    A DOI that is no page's but is a work in scope that the wiki has not read: the PDF is kept for the search, in
    <kb dir>/fulltext/inbox/, when it is that work's (pdf_names). Its answer has kind "ahead". A scan (fewer than 20
    words on a first page Poppler read) sent with such a work's DOI is kept without that check, with a warning:
    `litwik ahead add --staged` reads it with OCR, then checks that it is this work's."""
    if len(data) > MAX_BYTES:
        return 413, {"error": f"the file is larger than {MAX_BYTES // 2**20} MB"}
    problem = pdf_problem(data)
    if problem:
        return 400, {"error": problem}
    read = pdf_read(data)
    if read is not None and not read["readable"]:
        return 400, {"error": f"the file does not open as a PDF ({read['why'] or 'Poppler could not read it'})"}
    supplement = is_supplement(read)
    claimed, books = plain_doi(doi), catalogue(wikis, only)
    found = match(wikis, claimed, only, books) if claimed else {"doi": "", "matches": [], "related": []}
    how = "the DOI of the page it came from"
    own = list({doi_forms(d)[-1]: d for d in (read["own"] if read else [])}.values())  # one per work

    def related_error(related: list[dict], what: str) -> tuple[int, dict]:
        r = related[0]
        return 409, {"error": f"{what} is the {r['relation']} of {r['cite']}; the wiki wants the PDF of {r['wanted_doi']}",
                     "related": related}

    def to_search() -> tuple[int, dict] | None:
        """The PDF of a work in scope that the wiki has not read: it waits for the search. None when the DOI is no such
        work's."""
        hits: dict[tuple[str, str], dict] = {}
        for d in ([claimed] if claimed else own):
            forms = doi_forms(d)
            for name, (wiki, _) in books.items():
                for work in scope_works(wiki, forms) or scope_works(wiki, shorter(forms[-1])):
                    hits[name, work["openalex"]] = work
        if not hits:
            return None
        if len(_papers(hits.values())) > 1:
            return 409, {"error": ("the PDF's first page gives several DOIs (" + ", ".join(own) + "), so it is not clear which paper it is"
                                   if not claimed else f"the DOI {claimed} is a record of several papers in the wikis")
                         + "; save it from the paper's own page"}
        if read is None:
            return 409, {"error": "without Poppler the service cannot check the PDF of a paper the wiki has not read"}
        saved, skipped, notes = [], [], []
        # a scan: Poppler read the file, but its first page holds fewer than 20 words (no text layer to check yet)
        scan = (read["readable"] is True and isinstance(read["pages"], int) and not read.get("why")
                and len(read["page1"].split(" | ")[0].split()) < 20)
        for (name, _), work in hits.items():
            row = {"wiki": name, "citekey": work["stored_as"], "cite": work["cite"], "title": work["title"], "kind": "ahead"}
            why = "" if scan and claimed else pdf_names(read, set(work["dois"]), work["title"])[0]
            if work["status"] == "other":
                skipped.append(row | {"reason": f"this is the {work['relation']} of the paper, not its text; its PDF is at {work['wanted_link']}"})
            elif supplement:
                skipped.append(row | {"reason": "this is a supplement, and the wiki has not read the paper yet: only the paper itself is kept for the search"})
            elif work["status"] == "stored":
                skipped.append(row | {"reason": f"its full text is in the search already, as {work['stored_as']}"})
            elif why:
                skipped.append(row | {"reason": why})
            else:
                target = staged_dir(wikis[name]) / work_file_name(work["openalex"])
                target.parent.parent.mkdir(parents=True, exist_ok=True)
                problem = _write_new(target, data)
                if problem == "exists":
                    same = target.stat().st_size == len(data) and target.read_bytes() == data
                    skipped.append(row | {"reason": "this PDF is already waiting for the search" if same else "another PDF is already waiting for it"})
                elif problem:
                    skipped.append(row | {"reason": problem})
                else:
                    saved.append(row | {"path": "the search's inbox", "bytes": len(data), "pages": read["pages"], "version": work["version"]})
                    if scan and claimed and SCAN_WARNING not in notes:
                        notes.append(SCAN_WARNING)
                    if work["relation"].startswith("preprint"):
                        notes.append(f"This is the preprint of {work['cite']}: it is kept for the search as the preprint. "
                                     f"The published paper is at {work['wanted_link']}.")
                    _log(wikis[name], {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "citekey": None, "work": work["openalex"],
                                       "file": f"fulltext/inbox/{target.name}", "kind": "ahead", "doi": work["doi"], "bytes": len(data),
                                       "matched_by": "the DOI of the page it came from" if claimed else "the DOI printed in the PDF",
                                       "source": _host(source), "warnings": notes})
        work = next(iter(hits.values()))
        body = {"doi": work["doi"], "matched_by": "the DOI of the page it came from" if claimed else "the DOI printed in the PDF",
                "kind": "ahead", "saved": saved, "skipped": skipped, "warnings": notes}
        if not saved:
            return 409, body | {"error": "; ".join(f"{s['cite']}: {s['reason']}" for s in skipped) or "nothing to save"}
        return 200, body

    if not found["matches"]:
        if found["related"]:
            return related_error(found["related"], claimed)
        where = f"the wiki '{only}'" if only else "the served wikis"
        if claimed and set(doi_forms(claimed)) & {f for d in own for f in doi_forms(d)}:
            return to_search() or (404, {"error": f"no paper in {where} has the DOI {claimed}, which this PDF gives as its own", "doi": claimed})
        by_own = [match(wikis, d, only, books, fill=False) for d in own]
        known = [m for m in by_own if m["matches"]]
        if known and len(own) > 1:
            return 409, {"error": "the PDF's first page gives several DOIs (" + ", ".join(own) + "), so it is not clear which "
                         "paper it is; save it from the paper's own page"}
        if not known:
            related = [r for m in by_own for r in m["related"]]
            if related:
                return related_error(related, "this PDF")
            titled = [] if own else by_title(books, read)  # a PDF that gives a DOI of its own is not named by a title
            if len({p["doi"] for p in titled}) > 1:
                return 409, {"error": "the PDF's first page carries the titles of several of the wikis' papers; save it from "
                                      "the paper's own page"}
            if titled:
                found, how = match(wikis, titled[0]["doi"], only, books), "the paper's title on the PDF's first page"
            elif claimed:
                return to_search() or (404, {"error": f"no paper in {where} has the DOI {claimed}"
                                             + ("" if read is None else ", and the PDF gives none of theirs either"), "doi": claimed})
            else:
                return to_search() or (404, {"error": "no DOI came with the PDF" + (", and its first page names no paper of the wikis" if read else
                                             ", and without Poppler the service cannot look for one in the file")})
        else:
            found, how = match(wikis, known[0]["doi"], only, books), "the DOI printed in the PDF"
    wanted = {m["doi"] for m in found["matches"]} | set(doi_forms(found["doi"]))
    warnings = []
    if read is not None and how.startswith("the DOI of the page") and not wanted & set(read["dois"]):
        others = [m for m in (match(wikis, d, only, books, fill=False) for d in own if d not in wanted) if m["matches"]]
        if others:
            other = others[0]["matches"][0]
            return 409, {"error": f"this PDF gives the DOI {other['doi']} ({other['cite']}) as its own, not {found['doi']}: "
                                  "it looks like another paper's PDF"}
        if not supplement:
            warnings.append("The PDF's first pages do not show this paper's DOI: check that it is the article itself, "
                            "not a supplement or another version.")
    if how.startswith("the paper's title"):
        warnings.append(f"The PDF gives no DOI; it was matched by the title on its first page: check that it is this paper's "
                        f"{'supplement' if supplement else 'PDF'}.")
    kind = "supplement" if supplement else "article"
    saved, skipped = [], []
    for page in found["matches"]:
        wiki = wikis[page["wiki"]]
        ok, said = (_save_supplement if supplement else _save)(wiki, page, data)
        row = {"wiki": page["wiki"], "citekey": page["citekey"], "cite": page["cite"], "title": page["title"], "kind": kind}
        if ok:
            saved.append(row | {"path": said, "bytes": len(data), "pages": read["pages"] if read else None})
            _log(wiki, {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "citekey": page["citekey"], "file": said, "kind": kind,
                        "doi": page["doi"], "matched_by": how, "bytes": len(data), "source": _host(source), "warnings": warnings})
        else:
            skipped.append(row | {"reason": said})
    body = {"doi": found["doi"], "matched_by": how, "kind": kind, "saved": saved, "skipped": skipped, "warnings": warnings}
    if not saved:
        return 409, body | {"error": "; ".join(f"{s['cite']}: {s['reason']}" for s in skipped) or "nothing to save"}
    return 200, body


# ---------------------------------------------------------------- filing what waits in raw/inbox
FIGURE_KINDS = re.compile(r"fig\d+|figS\d+|edfig\d+|fig\d+-supp\d+")
FIGURE_RANK = {"none": 0, "pdf-only": 1, "images": 2}
FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".gif": "GIF", ".tif": "TIFF", ".tiff": "TIFF"}
DPI = 150
_FILING = threading.Lock()  # one filing at a time: the app's button and the command line may meet


def xml_figures(wiki: config.Wiki, citekey: str, preprint: bool = False) -> list[dict]:
    """The figures the paper's XML labels, each with the image name the parser looks for: <stem>-<slug><ext>, slug by
    figures.py's rules and ext that of the XML's graphic (.jpg when it has none), as figures.figures() names them."""
    from .figures import slug, text_of  # the vault's naming rules for figure images

    stem = f"{citekey}-preprint" if preprint else citekey
    xml = wiki.root / "raw" / "papers" / f"{stem}.xml"
    if not xml.is_file():
        return []
    xlink = "{http://www.w3.org/1999/xlink}href"
    out, seen = [], set()
    for fig in ET.parse(xml).getroot().iter("fig"):
        label = text_of(fig.find("label")).rstrip(".")
        name = slug(label) if label else ""
        if not FIGURE_KINDS.fullmatch(name) or name in seen:
            continue
        seen.add(name)
        graphic, caption = fig.find(".//graphic"), fig.find("caption")
        href = graphic.get(xlink, "") if graphic is not None else ""
        out.append({"label": label, "slug": name, "image": f"{stem}-{name}{Path(href).suffix.lower() or '.jpg'}",
                    "title": text_of(caption.find("title")) if caption is not None else "",
                    "caption": text_of(caption) if caption is not None else ""})
    return out


def _plain(text: str) -> str:
    """Text as words only, to compare a legend's words in: ligatures undone, lower case, letters and digits."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKC", text).lower()).split())


HYPHEN = re.compile(r"(\w)[-‐‑]\s*(\w)")  # a hyphen between letters, within a line or at its end


def _plain_page(text: str) -> str:
    """A page's text as words, read three ways side by side: a word broken at a line end joined (a soft hyphen:
    'loco-' 'motion'), every hyphen a space (a real one: 'state-' 'dependent'), and every hyphen dropped ('multi-
    dimensional' as 'multidimensional'), so a legend matches its XML title however either spells the word."""
    readings = (_plain(re.sub(r"(\w)-[ \t]*\r?\n\s*(\w)", r"\1\2", text)), _plain(text), _plain(HYPHEN.sub(r"\1\2", text)))
    return " | ".join(dict.fromkeys(readings))


def _label(slug_: str) -> re.Pattern:
    """A figure's label in _plain text: 'figure 2' or 'fig 2' (not 'extended data figure 2', 'supplementary figure 2'
    or eLife's 'figure 2 figure supplement 1'), 'figure s4', 'extended data fig 3', 'figure 1 figure supplement 2'."""
    if m := re.fullmatch(r"fig(\d+)-supp(\d+)", slug_):
        return re.compile(rf"\bfig(?:ure)? {m[1]} figure supplement {m[2]}\b")
    if m := re.fullmatch(r"edfig(\d+)", slug_):
        return re.compile(rf"\bextended data fig(?:ure)? {m[1]}\b")
    if m := re.fullmatch(r"figS(\d+)", slug_):
        return re.compile(rf"\b(?:(?:supplementary|supplemental) fig(?:ure)? s? ?{m[1]}|fig(?:ure)? s ?{m[1]})\b")
    n = re.fullmatch(r"fig(\d+)", slug_)[1]
    return re.compile(rf"(?<!data )(?<!supplementary )(?<!supplemental )\bfig(?:ure)? {n}\b(?! figure supplement)")


def legend_pages(plain_pages: list[str], fig: dict) -> list[int]:
    """The pages (0-based) whose text has this figure's label followed at once by the first words of its title (or of
    its caption): where the legend is. The longest phrase found decides; [] when none is. A hyphenated title word is
    tried as two words and as one ('Multi-dimensional', 'Multidimensional')."""
    label, source = _label(fig["slug"]), fig["title"] or fig["caption"]
    spellings = [w.split() for w in dict.fromkeys((_plain(source), _plain(HYPHEN.sub(r"\1\2", source))))]
    for n in (5, 4, 3, 2):
        phrases = [" ".join(words[:n]) for words in spellings if len(words) >= n]
        found = [i for i, text in enumerate(plain_pages)
                 if any(p in text[m.end(): m.end() + 25 + len(p)] for p in phrases for m in label.finditer(text))]
        if found:
            return found
    return []


def figure_page(plain_pages: list[str], pages: list[str], with_images: set[int], fig: dict, hits: list[int],
                legends: set[int], claimed: set[int]) -> tuple[int, str] | None:
    """The page to show for a figure, and why, given the pages that hold its legend (`hits`), those that hold any
    figure's legend (`legends`) and the image pages other figures already took (`claimed`, added to here):
      1. a legend page that has an image;
      2. a page with an image, few words and the figure's bare label (an author manuscript's figure page);
      3. an image-only page just after a text-only legend page, when no other legend is on it and no figure took it;
      4. the legend page itself (a figure drawn as lines has no image).
    None when the legend is not found."""
    if not hits:
        return None
    for i in hits:
        if i in with_images:
            return i, f"legend and figure on page {i + 1}"
    first, label = hits[0], _label(fig["slug"])
    for j, text in enumerate(plain_pages):
        if j not in legends and j not in claimed and j in with_images and len(pages[j].split()) < 40 and label.search(text):
            claimed.add(j)
            return j, f"figure alone on page {j + 1} under its label; its legend is on page {first + 1}"
    j = first + 1
    if j < len(pages) and j in with_images and j not in legends and j not in claimed and len(pages[j].split()) < 40:
        claimed.add(j)
        return j, f"figure on page {j + 1}, after its legend's page {first + 1}, which has no image"
    return first, f"page {first + 1} holds the legend; no image was found on it or after it (a figure drawn as lines?)"


def _run(*args: str, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def page_texts(pdf: Path) -> list[str]:
    """The text of each page (pdftotext ends each page with a form feed)."""
    pages = _run(poppler("pdftotext") or "pdftotext", "-enc", "UTF-8", str(pdf), "-").stdout.split("\f")
    return pages[:-1] if pages and not pages[-1].strip() else pages


def image_pages(pdf: Path) -> set[int]:
    """The pages (0-based) that hold an image of at least 200 x 200 pixels: logos and icons are smaller."""
    tool, out = poppler("pdfimages"), set()
    if not tool:
        return out
    for line in _run(tool, "-list", str(pdf)).stdout.splitlines()[2:]:
        cols = line.split()
        if len(cols) > 4 and cols[0].isdigit() and cols[2] == "image" and cols[3].isdigit() and cols[4].isdigit() \
                and int(cols[3]) * int(cols[4]) >= 200 * 200:
            out.add(int(cols[0]) - 1)
    return out


def render(pdf: Path, index: int, folder: Path, name: str) -> str:
    """Page `index` of the PDF as an image named `name` in `folder`, in the format its extension names (a name with
    an extension no image has becomes .jpg). Never writes over a file. Gives the name written."""
    import io

    from PIL import Image

    tool = poppler("pdftoppm")
    if not tool:
        raise RuntimeError("Poppler's pdftoppm was not found")
    fmt = FORMATS.get(Path(name).suffix.lower())
    if fmt is None:
        name, fmt = f"{Path(name).stem}.jpg", "JPEG"
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory(prefix="litwik-render-") as tmp:
        base = Path(tmp) / "page"
        done = _run(tool, "-f", str(index + 1), "-l", str(index + 1), "-r", str(DPI), "-png", "-singlefile", str(pdf), str(base))
        if done.returncode != 0:
            raise RuntimeError(f"pdftoppm failed: {done.stderr.strip()[:200]}")
        with Image.open(base.with_suffix(".png")) as page:
            image = page.convert("RGB")
        if fmt == "JPEG":
            image.save(buf, fmt, quality=88, optimize=True)
        elif fmt == "TIFF":
            image.save(buf, fmt, compression="tiff_lzw")
        elif fmt == "GIF":
            image.convert("P", palette=Image.Palette.ADAPTIVE).save(buf, fmt)
        else:
            image.save(buf, fmt, optimize=True)
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / name, "xb") as f:
        f.write(buf.getvalue())
    return name


def _move(src: Path, dest: Path) -> None:
    """Move a file without ever replacing one: Windows' rename refuses an existing target; elsewhere a hard link
    refuses one too, then the old name goes."""
    if os.name == "nt":
        os.rename(src, dest)
        return
    try:
        os.link(src, dest)
    except OSError:
        if dest.exists():
            raise
        os.rename(src, dest)
        return
    os.unlink(src)


def _read(path: Path) -> str:
    with path.open(encoding="utf-8", newline="") as f:  # line endings kept as they are
        return f.read()


def _write(path: Path, text: str) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        f.write(text)


def _field_set(head: str, key: str, value: str) -> str:
    return re.sub(rf"(?m)^{key}:[^\r\n]*", lambda m: f"{key}: {value}", head, count=1)


def raise_figures(page: Path, value: str, today: str) -> str | None:
    """Raise the page's `figures:` to `value` (none < pdf-only < images; never lowered) and set `updated:`. Nothing
    else on the page changes. Gives the old value, or None when the page stays as it was."""
    text = _read(page)
    end = text.find("\n---", 3) if text.startswith("---") else -1
    if end < 0:
        return None
    head = text[:end]
    m = re.search(r"(?m)^figures:[ \t]*([^\r\n]*)", head)
    old = m.group(1).strip().strip("'\"") if m else ""
    if not m or FIGURE_RANK.get(value, -1) <= FIGURE_RANK.get(old, -1):
        return None
    _write(page, _field_set(_field_set(head, "figures", value), "updated", today) + text[end:])
    return old


FILED_HEADING = "## Filed from the inbox"


def update_checklist(wiki: config.Wiki, citekey: str, line: str, today: str) -> bool:
    """Take the paper's row out of wiki/pdf-checklist.md, count the rows still needed again, and add `line` under
    "Filed from the inbox". True when a row was taken out; False when there was none, or no checklist."""
    path = wiki.root / "wiki" / "pdf-checklist.md"
    if not path.is_file():
        return False
    text = _read(path)
    nl = "\r\n" if "\r\n" in text else "\n"
    every = text.split(nl)
    lines = [x for x in every if not (x.lstrip().startswith("|") and f"[[{citekey}]]" in x)]
    removed = len(every) - len(lines)
    for i, x in enumerate(lines):
        if re.match(r"^## Still needed \(\d+\)\s*$", x):
            j, n = i + 1, 0
            while j < len(lines) and not lines[j].startswith("## "):
                n += lines[j].lstrip().startswith("| [[")
                j += 1
            lines[i] = f"## Still needed ({n})"
            break
    if FILED_HEADING in lines:
        k = lines.index(FILED_HEADING) + 1
        while k < len(lines) and not lines[k].startswith("## "):
            k += 1
        while lines[k - 1].strip() == "":
            k -= 1
        lines.insert(k, line)
    else:
        at = next((i for i, x in enumerate(lines) if x.startswith("## Filed automatically")), len(lines))
        lines[at:at] = [FILED_HEADING, "",
                        "PDFs saved with the browser extension, or dropped in `raw/inbox/` under their citekey, and filed by "
                        "`litwik pdfs file`. Each figure image is the PDF page that holds the figure, rendered at "
                        f"{DPI} dpi and named by its label.", "", line, ""]
    text = nl.join(lines)
    end = text.find(f"{nl}---", 3) if text.startswith("---") else -1
    if end > 0:
        text = _field_set(text[:end], "updated", today) + text[end:]
    _write(path, text)
    return removed > 0


def _saved_record(wiki: config.Wiki, citekey: str) -> dict | None:
    """The extension's latest save of this paper, from <kb dir>/pdf-inbox.jsonl."""
    path, last = wiki.kb_dir / "pdf-inbox.jsonl", None
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if record.get("citekey") == citekey:
                last = record
    return last


INBOX_NAME = re.compile(r"^(?P<key>[a-z0-9][a-z0-9-]*?)(?P<pre>-preprint)?(?:-supp-(?P<supp>\d+))?\.pdf$")


_IDENTIFIED: dict[tuple, dict] = {}  # (file, size, time) -> what a PDF under a name of its own was found to be


def identify(wiki: config.Wiki, name: str, books: Catalogue) -> dict:
    """What a PDF dropped in raw/inbox/ under a name of its own (a publisher's download, 'science.aav7893.pdf') is,
    read from the file as the extension's saves are: {"citekey", "kind", "how"} for a paper of the wiki, else {"why"}.
    Remembered by the file's size and time, as the app asks every few seconds."""
    path = wiki.root / "raw" / "inbox" / name
    try:
        stat = path.stat()
    except OSError as exc:
        return {"why": f"it cannot be read: {exc}"}
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _IDENTIFIED:
        _IDENTIFIED[key] = _identify(wiki, path, books)
    return _IDENTIFIED[key]


def _identify(wiki: config.Wiki, path: Path, books: Catalogue) -> dict:
    """The DOI the PDF gives as its own names the paper: a page's DOI names the page's PDF, a DOI the candidates table
    files as the work's preprint names the work's preprint. A PDF that gives no DOI can be named by a paper's title on
    its first page. A supplement is known by its first words."""
    data = path.read_bytes()
    problem = pdf_problem(data)
    if problem:
        return {"why": problem}
    read = pdf_read(data)
    if read is None:
        return {"why": "Poppler is not installed, so the file cannot be read to find which paper it is"}
    if not read["readable"]:
        return {"why": f"it does not open as a PDF ({read['why']})"}
    paper_kind = "supplement" if is_supplement(read) else "article"
    own = list({doi_forms(d)[-1]: d for d in read["own"]}.values())  # one per work
    found = [match({wiki.name: wiki}, d, "", books, fill=False) for d in own]
    known = [m for m in found if m["matches"]]
    if known and len(own) > 1:
        return {"why": "its first page gives several DOIs (" + ", ".join(own) + "), so it is not clear which paper it is"}
    if known:
        return {"citekey": known[0]["matches"][0]["citekey"], "kind": paper_kind, "how": f"the DOI it gives, {known[0]['doi']}"}
    for r in (r for m in found for r in m["related"]):
        if r["relation"] in ("preprint", "preprint-version"):
            return {"citekey": r["citekey"], "kind": "supplement" if paper_kind == "supplement" else "preprint",
                    "how": f"its DOI, the {r['relation']} of the work"}
        if r["relation"] == "published-version":
            return {"citekey": r["citekey"], "kind": "published", "how": "its DOI, the published version of a page read from its preprint"}
        return {"why": f"it is the {r['relation']} of {r['cite']}, not the paper"}
    if own:
        return {"why": f"its DOI, {own[0]}, is none of the wiki's papers (not ingested yet?)"}
    titled = {p["citekey"]: p for p in by_title(books, read)}
    if len(titled) == 1:
        return {"citekey": next(iter(titled)), "kind": paper_kind, "how": "the paper's title on its first page"}
    if titled:
        return {"why": "its first page carries the titles of several of the wiki's papers"}
    return {"why": "it gives no DOI, and no title of the wiki's papers stands on its first page"}


def inbox_scan(wiki: config.Wiki, every: list[dict] | None = None) -> tuple[list[dict], list[dict]]:
    """The PDFs in raw/inbox/ for a paper of the wiki ({page, name, kind}, and `identified` for one found by its
    content), and the PDFs for none ({file, why}). A file named for a paper is taken at its name's word:
      article     the PDF the page wants: <citekey>.pdf, or <citekey>-preprint.pdf for a page read from a preprint that has
                  no published version;
      supplement  <citekey>-supp-<N>.pdf (a preprint's: <citekey>-preprint-supp-<N>.pdf);
      preprint    <citekey>-preprint.pdf beside a page that wants the published PDF;
      published   <citekey>.pdf for a page that wants its preprint's: an upgrade of the page, not a filing.
    A PDF under any other name (as a browser downloads it) is read to find which paper it is (identify). Files that are
    not PDFs are left out of both lists: "process inbox" reads them."""
    every = papers(wiki) if every is None else every
    by_key, books = {p["citekey"]: p for p in every}, None
    files, unmatched = [], []
    for name in sorted(_names(wiki.root / "raw" / "inbox")):
        m = INBOX_NAME.match(name)
        page = by_key.get(m["key"]) if m else None
        if page is not None:
            kind = ("supplement" if m["supp"] else "article" if name == page["want"] else "preprint" if m["pre"] else "published")
            files.append({"page": page, "name": name, "kind": kind})
            continue
        if name.startswith(".") or not name.lower().endswith(".pdf"):
            continue
        if books is None:
            books = {wiki.name: (wiki, {p["doi"]: p for p in every if p["doi"]})}
        found = identify(wiki, name, books)
        if found.get("citekey") in by_key:
            files.append({"page": by_key[found["citekey"]], "name": name, "kind": found["kind"], "identified": found["how"]})
        else:
            unmatched.append({"file": name, "why": found.get("why", "it names no paper of the wiki")})
    return files, unmatched


def inbox_files(wiki: config.Wiki, every: list[dict] | None = None) -> list[dict]:
    """The PDFs in raw/inbox/ for a paper of the wiki (inbox_scan)."""
    return inbox_scan(wiki, every)[0]


def _is_preprint(wiki: config.Wiki, page: dict, read: dict) -> bool:
    """Whether a PDF named for a page that wants the published version gives as its own a preprint of the page's work:
    a DOI the candidates table files as the work's preprint, or a preprint server's DOI."""
    for d in read["own"]:
        if PREPRINT_DOI.match(d) and not PREPRINT_DOI.match(page["doi"]):
            return True
        if any(r["relation"] in ("preprint", "preprint-version") for r in _related(wiki, doi_forms(d), {page["doi"]: page})):
            return True
    return False


def _file_one(wiki: config.Wiki, item: dict, books: Catalogue, write: bool, today: str) -> dict:
    """File one PDF from raw/inbox/. Its content can make it other than its name says: a supplement under the paper's
    own name is filed as a supplement, and a preprint of the work as <citekey>-preprint.pdf. A scan or a poorly OCR'd
    article or preprint is filed OCR'd (_ocr_for_filing), its original kept in raw/originals/ under the same name."""
    page, name, kind = item["page"], item["name"], item["kind"]
    key, src, papers_dir = page["citekey"], wiki.root / "raw" / "inbox" / item["name"], wiki.root / "raw" / "papers"
    out: dict = {"citekey": key, "cite": page["cite"], "inbox": f"raw/inbox/{name}", "kind": kind, "filed": False, "figures": []}
    if item.get("identified"):
        out["identified"] = item["identified"]  # a file under a name of its own, found by what it says
    if kind == "published":
        out["why"] = ("the published PDF of a page read from its preprint: filing it upgrades the page (CLAUDE.md, Upgrade a "
                      "preprint page), which is the agent's")
        return out
    data = src.read_bytes()
    problem = pdf_problem(data)
    read = None if problem else pdf_read(data)
    if problem or read is None or not read["readable"]:
        out["why"] = problem or ("Poppler is not installed, so the PDF can be neither checked nor drawn from" if read is None
                                 else f"the file does not open as a PDF ({read['why']})")
        return out
    out["pages"] = read["pages"]
    if kind == "article" and is_supplement(read):
        kind = out["kind"] = "supplement"
    elif kind == "article" and page["want"] == f"{key}.pdf" and _is_preprint(wiki, page, read):
        kind = out["kind"] = "preprint"
    mine = set(doi_forms(page["doi"])) if page["doi"] else set()
    if mine & set(read["dois"]):
        out["doi"] = f"the PDF gives the page's DOI, {page['doi']}"
    else:
        others = [m["matches"][0] for m in (match({wiki.name: wiki}, d, "", books, fill=False) for d in read["own"] if d not in mine)
                  if m["matches"] and m["matches"][0]["citekey"] != key]
        if others:
            out["why"] = f"the PDF gives {others[0]['doi']} ({others[0]['cite']}) as its own: it looks like another paper's PDF"
            return out
        out["doi"] = {"preprint": "the PDF gives its preprint's DOI", "supplement": "the supplement does not show the page's DOI"}.get(
            kind, "the PDF's first pages do not show the page's DOI: check that it is the article itself")
    if kind == "supplement":
        free, why = supplement_name(wiki, page, data, exclude=src)
        if free is None:
            out["why"] = why
            return out
        named = INBOX_NAME.match(name)
        dest_name = name if named and named["supp"] and named["key"] == key and not (papers_dir / name).exists() else free
    else:
        dest_name = f"{key}-preprint.pdf" if kind == "preprint" else page["want"]
    dest = papers_dir / dest_name
    if dest.exists():
        out["why"] = f"raw/papers/{dest_name} is there already"
        return out
    made, used = _ocr_for_filing(wiki, src, dest_name, out, write) if kind in ("article", "preprint") else (None, "")
    try:
        if made is not None:  # the OCR'd copy is filed; the scan itself is kept, byte for byte, in raw/originals/
            original = wiki.root / "raw" / "originals" / dest_name
            why = _write_new(original, data)
            if why:
                out["why"] = f"raw/originals/{dest_name} is there already" if why == "exists" else why
                return out
            try:
                _move(made, dest)
            except BaseException:  # nothing was filed: the original written above goes too, so a rerun is not refused
                original.unlink(missing_ok=True)
                raise
            src.unlink()
            out["ocr"] = used
        elif write:
            _move(src, dest)
    finally:
        if made is not None:
            shutil.rmtree(made.parent, ignore_errors=True)
    out |= {"filed": True, "file": f"raw/papers/{dest_name}"}
    if kind == "supplement":
        out["figures_value"] = "figures: unchanged (a supplement)"
        return out
    try:
        _figures_and_page(wiki, page, out, dest if write else src, write, today, dest_name.endswith("-preprint.pdf"), kind == "article")
    except Exception as exc:  # noqa: BLE001 - the PDF is filed: say what stopped, so the rest can be done by hand
        out["error"] = f"{type(exc).__name__}: {exc}"
        out.setdefault("figures_value", "figures: not changed (stopped before it)")
    return out


OCR_MISSING = "a scan: install Tesseract (litwik get-tesseract) and file it again to place its figures"


def _ocr_for_filing(wiki: config.Wiki, src: Path, dest_name: str, out: dict, write: bool) -> tuple[Path | None, str]:
    """A scan or a poorly OCR'd PDF is OCR'd before it is filed, so its figures' legends can be found in its text. The
    OCR'd copy (in a folder of its own under raw/, which the caller removes) and the note to set as out["ocr"], when the
    copy passes the text lint and is cleaner than the PDF's own text; else (None, "") and out["ocr"] says why, if it
    needs saying. With `write` False nothing is OCR'd: out["ocr"] says it would be."""
    try:
        reason = ocr.needs_ocr(src)
        if not reason:
            return None, ""
        if not write:
            out["ocr"] = f"would OCR ({reason})"
            return None, ""
        scratch = Path(tempfile.mkdtemp(prefix=".litwik-ocr-", dir=wiki.root / "raw"))  # beside raw/papers: moved by a link
        try:
            got = ocr.ocr_pdf(src, scratch / "ocr.pdf")
            before = ocr.pdf_quality(src)
        except BaseException:
            shutil.rmtree(scratch, ignore_errors=True)
            raise
    except ocr.Missing:
        out["ocr"] = OCR_MISSING
        return None, ""
    except ocr.Failed as exc:
        out["ocr"] = f"OCR failed ({exc})"
        return None, ""
    if got["ok"] and got["clean"] > before["clean"]:
        return scratch / "ocr.pdf", (f"text by OCR ({got['engine']}, clean words {got['clean']:.2f}); "
                                     f"original in raw/originals/{dest_name}")
    shutil.rmtree(scratch, ignore_errors=True)
    return None, ""


def _figures_and_page(wiki: config.Wiki, page: dict, out: dict, pdf: Path, write: bool, today: str, preprint: bool,
                      the_page: bool) -> None:
    """After the move: the figure images (a preprint's named <citekey>-preprint-...), and, for the PDF the page wants
    (`the_page`), the page's `figures:` and the checklist. A preprint beside a page read from the published version
    changes neither."""
    key, want = page["citekey"], out["file"].removeprefix("raw/papers/")
    assets = wiki.root / "raw" / "assets" / key
    have = {p.stem: p.name for p in assets.iterdir() if p.is_file() and p.suffix.lower() in FORMATS} if assets.is_dir() else {}
    pages = page_texts(pdf)
    plain, with_images = [_plain_page(t) for t in pages], image_pages(pdf)
    figs = xml_figures(wiki, key, preprint)
    if not figs:
        out["note"] = f"raw/papers/{key}{'-preprint' if preprint else ''}.xml labels no figures, so none were made"
    hits = {fig["slug"]: legend_pages(plain, fig) for fig in figs}
    legends, claimed = {i for found in hits.values() for i in found}, set()
    for fig in figs:
        entry = {"label": fig["label"], "slug": fig["slug"]}
        if Path(fig["image"]).stem in have:
            out["figures"].append(entry | {"kept": have[Path(fig["image"]).stem]})
            continue
        placed = figure_page(plain, pages, with_images, fig, hits[fig["slug"]], legends, claimed)
        if placed is None:
            out["figures"].append(entry | {"missing": "its legend was not found in the PDF's text"})
            continue
        entry |= {"page": placed[0] + 1, "how": placed[1]}
        if write:
            try:
                entry["made"] = render(pdf, placed[0], assets, fig["image"])
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                entry["missing"] = f"the page could not be drawn: {exc}"
        else:
            entry["made"] = fig["image"]
        out["figures"].append(entry)
    if write and any("made" in f for f in out["figures"]):
        _link_figures(wiki, key, out)
    if not the_page:
        out["figures_value"] = "figures: unchanged (a preprint PDF beside a page read from the published version)"
        return
    main = [f for f in out["figures"] if re.fullmatch(r"fig\d+", f["slug"])]
    value = "images" if main and all("made" in f or "kept" in f for f in main) else "pdf-only"
    if not write:
        out["figures_value"] = f"figures: would become {value} (if that raises it)"
        return
    old = raise_figures(wiki.root / "wiki" / "sources" / f"{key}.md", value, today)
    if old is not None:
        out["figures_value"] = f"figures: {old} -> {value}"
    elif value == "images":
        out["figures_value"] = "figures: already images"
    else:
        out["figures_value"] = f"figures: left as it was (not lowered to {value})"
    made = [f["label"] for f in out["figures"] if "made" in f]
    line = (f"- [[{key}]] ({today}): `{want}` filed; "
            + (f"{len(made)} figure image{'' if len(made) == 1 else 's'} made from its pages" if made else "no new figure images")
            + f"; `figures: {value if old is not None else 'unchanged'}`.")
    out["checklist"] = update_checklist(wiki, key, line, today)


def _link_figures(wiki: config.Wiki, key: str, out: dict) -> None:
    """Images drawn after the paper's last build: fill its empty images in the knowledge base (figures_link.py), so they
    show before the next build. A paper not built yet takes them at its build."""
    from . import figures_link

    try:
        done = figures_link.after_filing(wiki, key)
    except sqlite3.Error as exc:
        out["linked"] = f"not linked in the knowledge base ({exc}): `litwik figures-link {key} --apply`"
        return
    if done is not None:
        out["linked"] = f"{done.get('linked', 0)} linked in the knowledge base" + (
            f"; {len(done['missing'])} figures still without an image" if done["missing"] else "")


def _run_report(wiki: config.Wiki, result: dict) -> str:
    """<kb dir>/pdfs/file-<time>.json: what one run filed and left, for the agent that re-reads each paper."""
    folder = wiki.kb_dir / "pdfs"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path, n = folder / f"file-{stamp}.json", 2
    while path.exists():
        path, n = folder / f"file-{stamp}-{n}.json", n + 1

    def filed(r: dict) -> dict:
        saved = _saved_record(wiki, r["citekey"])
        return {"citekey": r["citekey"], "kind": r["kind"], "file": r["file"], "from": r["inbox"], "pages": r.get("pages"),
                "doi": r.get("doi"), "saved_with_extension": {k: saved.get(k) for k in ("at", "source")} if saved else None,
                "figures_placed": [{"label": f["label"], "image": f["made"], "page": f["page"], "how": f["how"]}
                                   for f in r["figures"] if "made" in f],
                "figures_kept": [{"label": f["label"], "image": f["kept"]} for f in r["figures"] if "kept" in f],
                "figures_skipped": [{"label": f["label"], "why": f["missing"]} for f in r["figures"] if "missing" in f],
                "figures_value": r.get("figures_value"), "checklist_row_removed": bool(r.get("checklist")),
                **({"figures_linked": r["linked"]} if r.get("linked") else {}),
                **({"identified_by": r["identified"]} if r.get("identified") else {}),
                **({"ocr": r["ocr"]} if r.get("ocr") else {}),
                **({"note": r["note"]} if r.get("note") else {}), **({"error": r["error"]} if r.get("error") else {})}

    record = {"run": time.strftime("%Y-%m-%dT%H:%M:%S"), "wiki": wiki.name, "filed": [filed(r) for r in result["filed"]],
              "left": [{"citekey": r["citekey"], "from": r["inbox"], "kind": r["kind"], "why": r["why"]} for r in result["not_filed"]],
              "next": "re-read each filed paper against its figures (CLAUDE.md, Process inbox, step 2)"}
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return str(path)


AUTO_TITLE = "PDFs filed from raw/inbox as they arrived"


def _log_run(wiki: config.Wiki, result: dict, report: str, today: str, auto: bool = False) -> bool:
    """One `ingest` entry in the wiki's log.md for the run (CLAUDE.md section 7), appended. False with no log.md.

    The watcher files PDFs one at a time as they land, and a day of that should not be a page of entries: its runs of
    one day share an entry. While that entry is still the last one in the log, a run adds its lines under it; once
    anything else has been logged, the next run starts a new entry. Either way the log is only added to at its end."""
    path = wiki.root / "log.md"
    if not path.is_file():
        return False
    filed, left = result["filed"], result["not_filed"]
    head = (f"## [{today}] ingest | {AUTO_TITLE}" if auto else
            f"## [{today}] ingest | PDFs filed from raw/inbox: {len(filed)}" + (f", {len(left)} left there" if left else ""))
    lines = [head]
    if auto:
        lines.append(f"- Filed by the litwik service when each PDF landed, one line each, with its report in `{wiki.kb_dir / 'pdfs'}`. "
                     "Each paper's re-read against its figures is next (CLAUDE.md, Process inbox, step 2).")
    for r in filed:
        made, kept, skipped = (sum(k in f for f in r["figures"]) for k in ("made", "kept", "missing"))
        if r["kind"] == "supplement":
            lines.append(f"- [[{r['citekey']}]]: `{r['file']}`, a supplement.")
        elif r["kind"] == "preprint":
            lines.append(f"- [[{r['citekey']}]]: `{r['file']}`, the work's preprint; {made} `-preprint` figure images made; "
                         "the page and the checklist unchanged.")
        else:
            lines.append(f"- [[{r['citekey']}]]: `{r['file']}`; {made} figure image{'' if made == 1 else 's'} made from its pages"
                         + (f", {kept} kept" if kept else "") + (f", {skipped} not found" if skipped else "") + f"; {r['figures_value']}.")
        if r.get("error"):
            lines.append(f"  - Stopped part way: {r['error']}.")
    text = _read(path)
    nl = "\r\n" if "\r\n" in text else "\n"
    if auto:  # (what the watcher leaves in the inbox is in the app, and is tried again; it is not logged each time)
        lines[2:] = [f"{line} Report: `{Path(report).name}`." if line.startswith("- ") else line for line in lines[2:]]
        entries = [line.strip() for line in text.splitlines() if line.startswith("## [")]
        if entries and entries[-1] == head:  # today's entry is still the last one: add to it
            with path.open("a", encoding="utf-8", newline="") as f:
                f.write(("" if text.endswith(nl) else nl) + nl.join(lines[2:]) + nl)
            return True
    else:
        lines += [f"- Left in raw/inbox: `{r['inbox']}` ({r['why']})." for r in left]
        lines.append(f"- Report: `{report}`. Each filed paper's re-read against its figures is next (CLAUDE.md, Process inbox, step 2).")
    lead = "" if not text else nl if text.endswith(nl) else nl * 2
    with path.open("a", encoding="utf-8", newline="") as f:  # appended, as the log is: other sessions write to it too
        f.write(lead + nl + nl.join(lines) + nl)
    return True


def file_waiting(wiki: config.Wiki, only: list[str] | None = None, write: bool = True, today: str = "", auto: bool = False) -> dict:
    """File the PDFs waiting in raw/inbox/ under their paper's name: all of them, or those of the citekeys in `only`.
    Gives what was done for each. A run that files or leaves anything writes a JSON report to <kb dir>/pdfs/ and
    one `ingest` entry to log.md. With write=False nothing is moved or written. `auto` is the watcher's run: it
    reports and logs only when it filed something, and its log lines join the day's entry (_log_run)."""
    today = today or time.strftime("%Y-%m-%d")
    with _FILING:
        every = papers(wiki)
        books: Catalogue = {wiki.name: (wiki, {p["doi"]: p for p in every if p["doi"]})}
        todo = [f for f in inbox_files(wiki, every) if not only or f["page"]["citekey"] in only]
        done = [_file_one(wiki, f, books, write, today) for f in todo]
        result = {"wiki": wiki.name, "dry_run": not write, "filed": [d for d in done if d["filed"]],
                  "not_filed": [d for d in done if not d["filed"]],
                  "not_waiting": sorted(set(only or []) - {f["page"]["citekey"] for f in todo})}
        if write and done and (result["filed"] or not auto):
            result["report"] = _run_report(wiki, result)
            result["logged"] = _log_run(wiki, result, result["report"], today, auto)
    return result


# ---------------------------------------------------------------- filing by itself, as PDFs land
WATCH_EVERY = 10.0  # seconds between two looks at raw/inbox/


def _inbox_pdfs(wiki: config.Wiki) -> tuple:
    """The PDFs in raw/inbox/ with their sizes and times: what one look at the inbox is compared with the next by."""
    try:
        with os.scandir(wiki.root / "raw" / "inbox") as entries:
            return tuple(sorted((e.name, e.stat().st_size, e.stat().st_mtime_ns) for e in entries
                                if e.is_file() and e.name.lower().endswith(".pdf") and not e.name.startswith(".")))
    except OSError:
        return ()


def _hold(path: Path):
    """A hold on a file that no other process can take while this one lives; the system lets go of it when the process
    ends, however it ends. None when another process has it."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a+b")
    except OSError:
        return None
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


class Watcher:
    """Files the PDFs that land in the served wikis' raw/inbox/ folders, without being asked.

    `look` is one look at one wiki's inbox; `start` looks at every wiki every `every` seconds on a thread of its own;
    `nudge` has it look now, taking what is there as whole (the service wrote it itself). A PDF is filed once two
    looks in a row find the inbox the same, so a file still being copied in is left alone. After a filing, the inbox
    as it then is (what could not be placed) is remembered and not tried again until it changes.

    Two services on one wiki must not both file its inbox: each wiki's watcher holds <kb dir>/pdfs/watch.lock, and a
    second one stands by."""

    def __init__(self, wikis: dict[str, config.Wiki], every: float = WATCH_EVERY):
        self.wikis, self.every = wikis, every
        self._state: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._whole: set[str] = set()
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None

    def _of(self, name: str) -> dict:
        return self._state.setdefault(name, {"hold": None, "elsewhere": False, "seen": None, "tried": None, "looked": "",
                                             "recent": [], "left": [], "error": ""})

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="litwik-inbox", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        for s in self._state.values():
            if s["hold"] is not None:
                s["hold"].close()
                s["hold"] = None

    def nudge(self, names) -> None:
        """Look now at these wikis' inboxes: this service has just written a whole PDF into each."""
        with self._lock:
            self._whole |= set(names)
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(self.every)
            self._wake.clear()
            if self._stop.is_set():
                break
            with self._lock:
                whole, self._whole = self._whole, set()
            for name in list(self.wikis):
                try:
                    self.look(name, name in whole)
                except Exception as exc:  # one look that fails must not end the watching
                    self._of(name)["error"] = f"{type(exc).__name__}: {exc}"

    def look(self, name: str, whole: bool = False) -> dict | None:
        """One look at a wiki's inbox. Gives the filing's result when it filed or tried to, else None."""
        wiki, s = self.wikis[name], self._of(name)
        if s["hold"] is None:
            s["hold"] = _hold(wiki.kb_dir / "pdfs" / "watch.lock")
            s["elsewhere"] = s["hold"] is None
            if s["hold"] is None:
                return None
        s["looked"], s["error"] = time.strftime("%Y-%m-%dT%H:%M:%S"), ""
        now = _inbox_pdfs(wiki)
        if now == s["tried"] or not now:  # nothing there, or nothing new since the last try
            s["seen"] = s["tried"] = now
            if not now:
                s["left"] = []
            return None
        if now != s["seen"] and not whole:  # new, or still growing: look once more before touching it
            s["seen"] = now
            return None
        result = file_waiting(wiki, auto=True)
        s["seen"] = s["tried"] = _inbox_pdfs(wiki)
        at = time.strftime("%Y-%m-%dT%H:%M:%S")
        for r in result["filed"]:
            s["recent"].insert(0, {"at": at, "citekey": r["citekey"], "cite": r["cite"], "kind": r["kind"], "file": r.get("file", ""),
                                   "figures": sum("made" in f for f in r["figures"]), "figures_value": r.get("figures_value", "")})
        del s["recent"][20:]
        s["left"] = [{"file": r["inbox"], "citekey": r["citekey"], "cite": r["cite"], "why": r.get("why", "")} for r in result["not_filed"]]
        return result

    def status(self, name: str) -> dict:
        """For the app: whether this service files the wiki's inbox, what it filed lately, and what it had to leave."""
        s = self._of(name)
        return {"on": s["hold"] is not None or not s["elsewhere"], "elsewhere": s["elsewhere"], "every": self.every,
                "looked": s["looked"], "recent": s["recent"][:8], "left": s["left"], "error": s["error"]}


# ---------------------------------------------------------------- the service's routes
def routes(wikis: dict[str, config.Wiki], watcher: Watcher | None = None, on_ahead=None) -> list:
    """The routes above, for service.py. `wikis` is the service's own dict, so wikis it adopts later are served too.
    `watcher` is the service's inbox watcher, when it runs one: the list says what it did, and a PDF the extension
    hands over is filed at once. `on_ahead` (names of wikis) is told when a PDF was kept for the search, for a paper
    a wiki has not read: the service then sees to its indexing."""
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    from . import __version__

    def fail(status: int, message: str) -> JSONResponse:
        return JSONResponse({"error": message}, status_code=status)

    def wiki_of(request) -> config.Wiki | None:
        return wikis.get(request.path_params["wiki"])

    async def wiki_list(request):
        wiki = wiki_of(request)
        if wiki is None:
            return fail(404, f"no wiki '{request.path_params['wiki']}' (serving: {', '.join(wikis)})")
        filing = watcher.status(wiki.name) if watcher is not None else {"on": False}
        return JSONResponse(await run_in_threadpool(needs, wiki) | {"filing": filing, "for_search": len(staged(wiki))})

    async def wiki_one(request):
        wiki, citekey = wiki_of(request), request.path_params["citekey"]
        if wiki is None:
            return fail(404, f"no wiki '{request.path_params['wiki']}' (serving: {', '.join(wikis)})")
        found = await run_in_threadpool(one, wiki, citekey) if CITEKEY.match(citekey) else None
        return JSONResponse(found) if found else fail(404, f"no source page {citekey}")

    async def wiki_file(request):
        """File the waiting PDFs: the app's button. JSON body, optional: {"citekeys": [...], "dry_run": true}."""
        wiki = wiki_of(request)
        if wiki is None:
            return fail(404, f"no wiki '{request.path_params['wiki']}' (serving: {', '.join(wikis)})")
        try:
            data = json.loads(await request.body() or b"{}")
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        keys = data.get("citekeys")
        only = [k for k in keys if isinstance(k, str) and CITEKEY.match(k)] if isinstance(keys, list) else None
        return JSONResponse(await run_in_threadpool(file_waiting, wiki, only or None, not data.get("dry_run")))

    async def match_route(request):
        q = request.query_params
        only = q.get("wiki", "")
        if only and only not in wikis:
            return fail(404, f"no wiki '{only}' (serving: {', '.join(wikis)})")
        result = await run_in_threadpool(match, wikis, q.get("doi", ""), only, None, True, True)
        return JSONResponse(result | {"service": "litwik", "version": __version__, "wikis": list(wikis)})

    async def inbox_route(request):
        q = request.query_params
        only = q.get("wiki", "")
        size, data = 0, bytearray()
        async for chunk in request.stream():  # read it all, so the connection closes cleanly, but keep no more than the cap
            size += len(chunk)
            if size <= MAX_BYTES:
                data += chunk
        if size > MAX_BYTES:
            return fail(413, f"the file is larger than {MAX_BYTES // 2**20} MB")
        if only and only not in wikis:
            return fail(404, f"no wiki '{only}' (serving: {', '.join(wikis)})")
        status, body = await run_in_threadpool(receive, wikis, bytes(data), q.get("doi", ""), only, q.get("source", ""))
        ahead = {s["wiki"] for s in body.get("saved") or [] if s.get("kind") == "ahead"}
        if watcher is not None and body.get("saved") and not ahead:
            watcher.nudge(s["wiki"] for s in body["saved"])
        if on_ahead is not None and ahead:
            on_ahead(ahead)
        return JSONResponse(body, status_code=status)

    return [
        Route("/api/wikis/{wiki}/pdfs", wiki_list),
        Route("/api/wikis/{wiki}/pdfs/file", wiki_file, methods=["POST"]),
        Route("/api/wikis/{wiki}/pdfs/{citekey}", wiki_one),
        Route("/api/pdfs/match", match_route),
        Route("/api/pdfs/inbox", inbox_route, methods=["POST"]),
    ]


# ---------------------------------------------------------------- command line
def file_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="litwik pdfs file", description="File the PDFs waiting in raw/inbox/ under their paper's name.")
    parser.add_argument("citekeys", nargs="*", help="only these papers (default: every waiting PDF)")
    parser.add_argument("--dry-run", action="store_true", help="say what would be done; move and write nothing")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    result = file_waiting(config.active(), args.citekeys or None, write=not args.dry_run)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0 if not result["not_filed"] else 1
    verb = "would file" if args.dry_run else "filed"
    for r in result["filed"]:
        made, kept = sum("made" in f for f in r["figures"]), sum("kept" in f for f in r["figures"])
        missing = [f for f in r["figures"] if "missing" in f]
        what = "" if r["kind"] == "article" else f" ({'a supplement' if r['kind'] == 'supplement' else 'the preprint'})"
        print(f"{verb}  {r['citekey']}{what}: {r['inbox']} -> {r['file']}, {r['pages']} pages; {made} figure images "
              f"{'to make' if args.dry_run else 'made'}, {kept} kept, {len(missing)} without; {r['figures_value']}")
        for f in r["figures"]:
            if "page" in f or "missing" in f:
                print(f"    {f['label']}: {f.get('how') or f.get('missing')}")
        if r.get("ocr"):
            print(f"    {r['ocr']}")
        if r.get("error"):
            print(f"    stopped part way: {r['error']}")
    for r in result["not_filed"]:
        print(f"left   {r['citekey']}: {r['why']}")
    for key in result["not_waiting"]:
        print(f"none   {key}: no PDF named for it is waiting in raw/inbox/")
    if not (result["filed"] or result["not_filed"] or result["not_waiting"]):
        print("Nothing is waiting in raw/inbox/ under a paper's name.")
    if result.get("report"):
        print(f"report {result['report']}" + ("; entry added to log.md" if result.get("logged") else ""))
    return 0 if not result["not_filed"] else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if argv[:1] == ["file"]:
        return file_main(argv[1:])
    parser = argparse.ArgumentParser(prog="litwik pdfs", description="The papers whose PDF the wiki still needs, most cited first.")
    parser.add_argument("--all", action="store_true", help="also PDFs waiting in raw/inbox/ and filed PDFs whose figures are still to extract")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    result = needs(config.active())
    items = result["items"] if args.all else [p for p in result["items"] if p["status"] == "missing"]
    if args.json:
        print(json.dumps(result | {"items": items}, ensure_ascii=False, indent=1))
        return 0
    c = result["counts"]
    print(f"{c['sources']} source pages: {c['filed']} with their PDF, {c['missing']} missing, {c['waiting']} waiting in raw/inbox/, "
          f"{c['extract']} filed with figures still to extract")
    width = max((len(p["citekey"]) for p in items), default=10)
    for n, p in enumerate(items, 1):
        status = "" if p["status"] == "missing" else f" [{p['status']}]"
        print(f"{n:4}  {p['citations']:3} cites  {p['citekey'].ljust(width)}  {p['links'].get('doi', '(no DOI)')}{status}")
    if result["others_waiting"]:
        print("\nAlso waiting in raw/inbox/ (`litwik pdfs file` files them): "
              + ", ".join(f"{o['file']} ({o['kind']})" for o in result["others_waiting"]))
    for u in result["inbox_unmatched"]:
        print(f"\nIn raw/inbox/ for no paper: {u['file']} ({u['why']})")
    if result["inbox_other"]:
        print(f"\nOther files in raw/inbox/ (file them with \"process inbox\"): {', '.join(result['inbox_other'])}")
    print(f"\nOpen a paper's link, then save its PDF with the browser extension ({EXTENSION_URL}), "
          "or drop the PDF in raw/inbox/ and say \"process inbox\".")
    return 0


if __name__ == "__main__":
    sys.exit(main())

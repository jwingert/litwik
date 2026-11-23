"""Papers' PDFs: which ones a wiki still needs, and bringing them in through your own browser.

Usage:
  litwik pdfs            the papers whose PDF is still needed, the most cited by the topic pages first
  litwik pdfs --all      also the PDFs waiting in raw/inbox/, and filed PDFs whose figures are still to extract
  litwik pdfs --json     the same, as JSON

A paper needs its PDF when its source page has no raw/papers/<citekey>.pdf: the version of record or the accepted
manuscript, as CLAUDE.md section 3 names them. A page read from a preprint that has no published version wants
raw/papers/<citekey>-preprint.pdf instead. Most of these papers have full-text XML and figure legends but no figure
images, because their publishers refuse scripts (wiki/pdf-checklist.md). The list is ranked by how often the topic
pages (wiki/concepts, circuits, methods and debates) cite the paper outside their generated regions.

The local service (service.py) serves:
  GET  /api/wikis/<wiki>/pdfs             the list, for the app's "PDFs to get" view
  GET  /api/wikis/<wiki>/pdfs/<citekey>   one paper: its state, and where to get it (doi.org, PMC, open access)
  GET  /api/pdfs/match?doi=<doi>          the papers of the served wikis a DOI belongs to
  POST /api/pdfs/inbox?doi=<doi>          a PDF, saved as raw/inbox/<citekey>.pdf in each wiki that needs it

The last two are for the Chrome extension in the repo's extension/ folder. It fetches a paper's PDF with your own
browser session, only when you click its button, one paper at a time. The service lets that one extension's origin
through on those two routes and nowhere else (LocalOnly in service.py). The citekey a PDF is saved under always
comes from matching its DOI against the source pages, never from the request. Moving a PDF from raw/inbox/ into
raw/papers/ is the vault's "process inbox" step.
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
import time
import urllib.parse
from pathlib import Path

from . import config

# The extension's ID follows from the public key in extension/manifest.json ("key"), so it is the same wherever the
# folder is loaded from. LocalOnly lets this exact origin through on EXTENSION_PATHS only.
EXTENSION_ID = "njhaofimhealchhomadlbilkmijmgcfg"
EXTENSION_ORIGIN = f"chrome-extension://{EXTENSION_ID}"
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
POPPLER_GLOB = "Microsoft/WinGet/Packages/oschwartz10612.Poppler_*/poppler-*/Library/bin"  # as in common.py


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
    return {p.name for p in folder.iterdir() if p.is_file()} if folder.is_dir() else set()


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
        out.append({
            "citekey": key, "title": field(fm, "title"), "cite": short_cite(field(fm, "authors"), field(fm, "year")),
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
    """Where to get the paper: its publisher's page (doi.org), an open-access copy, PMC, PubMed."""
    out = {}
    if item["doi"]:
        out["doi"] = "https://doi.org/" + urllib.parse.quote(item["doi"], safe="/:;()._-")
    if oa.get(item["doi"]):
        out["open_access"] = oa[item["doi"]]
    if item["pmcid"]:
        out["pmc"] = f"https://pmc.ncbi.nlm.nih.gov/articles/{item['pmcid']}/"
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
    still to extract, each with its links; ranked by how often the topic pages cite it."""
    every = papers(wiki)
    counts = {status: sum(p["status"] == status for p in every) for status in ("missing", "waiting", "extract", "filed")}
    items = _filled(wiki, [p for p in every if p["status"] != "filed"])
    items.sort(key=lambda p: (-p["citations"], -len(p["cited_on"]), p["citekey"]))
    waiting = {p["want"] for p in every if p["status"] == "waiting"}
    other = sorted(n for n in _names(wiki.root / "raw" / "inbox") if n not in waiting and not n.startswith("."))
    return {"wiki": wiki.name, "counts": counts | {"sources": len(every)}, "items": items, "inbox_other": other,
            "extension_id": EXTENSION_ID}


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


Catalogue = dict[str, tuple[config.Wiki, dict[str, dict]]]


def catalogue(wikis: dict[str, config.Wiki], only: str = "") -> Catalogue:
    """Each served wiki (or only the one named) with its source pages by DOI."""
    return {name: (wiki, {p["doi"]: p for p in papers(wiki) if p["doi"]})
            for name, wiki in wikis.items() if not only or name == only}


def match(wikis: dict[str, config.Wiki], value: str, only: str = "", books: Catalogue | None = None, fill: bool = True) -> dict:
    """The served wikis' papers whose DOI this is. A DOI that is another record of a paper's work (its preprint, a
    correction) is not a match: it comes back under "related", with the DOI the wiki wants. "same-record" (the same
    document under a second DOI) is a match. `fill` adds each match's citations and links."""
    doi = plain_doi(value)
    out: dict = {"doi": doi, "matches": [], "related": []}
    if not doi:
        return out
    forms = doi_forms(doi)
    for name, (wiki, by_doi) in (catalogue(wikis, only) if books is None else books).items():
        hit = next((f for f in forms if f in by_doi), None)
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
    return out


# ---------------------------------------------------------------- receiving a PDF
def poppler(name: str) -> str | None:
    """A Poppler tool (pdfinfo, pdftotext) on PATH or in its WinGet folder (as common.tool)."""
    found = shutil.which(name)
    if found:
        return found
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    for folder in sorted(local.glob(POPPLER_GLOB)) + [Path(r"C:\Program Files\Git\mingw64\bin")]:
        exe = folder / f"{name}.exe"
        if exe.exists():
            return str(exe)
    return None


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


def pdf_read(data: bytes) -> dict | None:
    """What Poppler reads from the file: whether it opens, its page count, the DOIs it gives as its own (`own`: those
    in its metadata, else those on its first page) and every DOI of its metadata and first two pages (`dois`). None
    when Poppler is not installed."""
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
        first = dois_in(page1)
        return {"readable": True, "pages": int(pages.group(1)), "own": meta or first,
                "dois": list(dict.fromkeys(meta + first + dois_in(page2)))}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"readable": True, "pages": None, "own": [], "dois": [], "why": f"Poppler failed: {exc}"}
    finally:
        os.unlink(tmp)


def _host(value: str) -> str:
    """Only the host of where the PDF came from is kept: an address can carry a session's token."""
    host = urllib.parse.urlsplit(value if "://" in value else f"https://{value}").hostname or ""
    return host if re.fullmatch(r"[a-z0-9.-]{1,253}", host) else ""


def _save(wiki: config.Wiki, page: dict, data: bytes) -> tuple[bool, str]:
    """Write the PDF as raw/inbox/<the page's own name>; never over an existing file."""
    if (wiki.root / "raw" / "papers" / page["want"]).exists():
        return False, f"already filed as raw/papers/{page['want']}"
    folder = wiki.root / "raw" / "inbox"
    target = folder / page["want"]
    if target.exists():
        return False, f"already waiting in raw/inbox/{page['want']}"
    folder.mkdir(exist_ok=True)
    try:
        with open(target, "xb") as f:
            f.write(data)
    except FileExistsError:
        return False, f"already waiting in raw/inbox/{page['want']}"
    except OSError as exc:
        if target.exists() and target.stat().st_size != len(data):
            target.unlink()  # our own partial write, never another file: "xb" made it
        return False, f"could not write raw/inbox/{page['want']}: {exc}"
    return True, f"raw/inbox/{page['want']}"


def _log(wiki: config.Wiki, record: dict) -> None:
    """One line per saved PDF in <kb dir>/pdf-inbox.jsonl, for the batch digest. A failure to log never undoes a save."""
    try:
        wiki.kb_dir.mkdir(parents=True, exist_ok=True)
        with (wiki.kb_dir / "pdf-inbox.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def receive(wikis: dict[str, config.Wiki], data: bytes, doi: str = "", only: str = "", source: str = "") -> tuple[int, dict]:
    """Take a PDF sent with the DOI of the page it came from (or none, from a tab showing the PDF itself), and save
    it as raw/inbox/<citekey>.pdf in every served wiki that has a page with that DOI and lacks its PDF. Gives the HTTP
    status and the answer.

    Refuses what is not a whole PDF, a DOI no page has, another record of a paper's work (its preprint), and a file
    that gives another of the wikis' papers as its own. When the DOI sent matches no page, or none was sent, the DOI
    the PDF gives as its own (in its metadata, else the only one on its first page) can name the paper; a first page
    that gives several DOIs, as a commentary citing its subject does, names none."""
    if len(data) > MAX_BYTES:
        return 413, {"error": f"the file is larger than {MAX_BYTES // 2**20} MB"}
    problem = pdf_problem(data)
    if problem:
        return 400, {"error": problem}
    read = pdf_read(data)
    if read is not None and not read["readable"]:
        return 400, {"error": f"the file does not open as a PDF ({read['why'] or 'Poppler could not read it'})"}
    claimed, books = plain_doi(doi), catalogue(wikis, only)
    found = match(wikis, claimed, only, books) if claimed else {"doi": "", "matches": [], "related": []}
    how = "the DOI of the page it came from"
    own = list({doi_forms(d)[-1]: d for d in (read["own"] if read else [])}.values())  # one per work

    def related_error(related: list[dict], what: str) -> tuple[int, dict]:
        r = related[0]
        return 409, {"error": f"{what} is the {r['relation']} of {r['cite']}; the wiki wants the PDF of {r['wanted_doi']}",
                     "related": related}

    if not found["matches"]:
        if found["related"]:
            return related_error(found["related"], claimed)
        where = f"the wiki '{only}'" if only else "the served wikis"
        if claimed and set(doi_forms(claimed)) & {f for d in own for f in doi_forms(d)}:
            return 404, {"error": f"no paper in {where} has the DOI {claimed}, which this PDF gives as its own", "doi": claimed}
        by_own = [match(wikis, d, only, books, fill=False) for d in own]
        known = [m for m in by_own if m["matches"]]
        if known and len(own) > 1:
            return 409, {"error": "the PDF's first page gives several DOIs (" + ", ".join(own) + "), so it is not clear which "
                         "paper it is; save it from the paper's own page"}
        if not known:
            related = [r for m in by_own for r in m["related"]]
            if related:
                return related_error(related, "this PDF")
            if claimed:
                return 404, {"error": f"no paper in {where} has the DOI {claimed}"
                             + ("" if read is None else ", and the PDF gives none of theirs either"), "doi": claimed}
            return 404, {"error": "no DOI came with the PDF" + (", and its first page names no paper of the wikis" if read else
                         ", and without Poppler the service cannot look for one in the file")}
        found, how = match(wikis, known[0]["doi"], only, books), "the DOI printed in the PDF"
    wanted = {m["doi"] for m in found["matches"]} | set(doi_forms(found["doi"]))
    warnings = []
    if read is not None and how.startswith("the DOI of the page") and not wanted & set(read["dois"]):
        others = [m for m in (match(wikis, d, only, books, fill=False) for d in own if d not in wanted) if m["matches"]]
        if others:
            other = others[0]["matches"][0]
            return 409, {"error": f"this PDF gives the DOI {other['doi']} ({other['cite']}) as its own, not {found['doi']}: "
                                  "it looks like another paper's PDF"}
        warnings.append("The PDF's first pages do not show this paper's DOI: check that it is the article itself, "
                        "not a supplement or another version.")
    saved, skipped = [], []
    for page in found["matches"]:
        wiki = wikis[page["wiki"]]
        ok, said = _save(wiki, page, data)
        row = {"wiki": page["wiki"], "citekey": page["citekey"], "cite": page["cite"], "title": page["title"]}
        if ok:
            saved.append(row | {"path": said, "bytes": len(data), "pages": read["pages"] if read else None})
            _log(wiki, {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "citekey": page["citekey"], "file": said, "doi": page["doi"],
                        "matched_by": how, "bytes": len(data), "source": _host(source), "warnings": warnings})
        else:
            skipped.append(row | {"reason": said})
    body = {"doi": found["doi"], "matched_by": how, "saved": saved, "skipped": skipped, "warnings": warnings}
    if not saved:
        return 409, body | {"error": "; ".join(f"{s['cite']}: {s['reason']}" for s in skipped) or "nothing to save"}
    return 200, body


# ---------------------------------------------------------------- the service's routes
def routes(wikis: dict[str, config.Wiki]) -> list:
    """The routes above, for service.py. `wikis` is the service's own dict, so wikis it adopts later are served too."""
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
        return JSONResponse(await run_in_threadpool(needs, wiki))

    async def wiki_one(request):
        wiki, citekey = wiki_of(request), request.path_params["citekey"]
        if wiki is None:
            return fail(404, f"no wiki '{request.path_params['wiki']}' (serving: {', '.join(wikis)})")
        found = await run_in_threadpool(one, wiki, citekey) if CITEKEY.match(citekey) else None
        return JSONResponse(found) if found else fail(404, f"no source page {citekey}")

    async def match_route(request):
        q = request.query_params
        only = q.get("wiki", "")
        if only and only not in wikis:
            return fail(404, f"no wiki '{only}' (serving: {', '.join(wikis)})")
        result = await run_in_threadpool(match, wikis, q.get("doi", ""), only)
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
        return JSONResponse(body, status_code=status)

    return [
        Route("/api/wikis/{wiki}/pdfs", wiki_list),
        Route("/api/wikis/{wiki}/pdfs/{citekey}", wiki_one),
        Route("/api/pdfs/match", match_route),
        Route("/api/pdfs/inbox", inbox_route, methods=["POST"]),
    ]


# ---------------------------------------------------------------- command line
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik pdfs", description="The papers whose PDF the wiki still needs, most cited first.")
    parser.add_argument("--all", action="store_true", help="also PDFs waiting in raw/inbox/ and filed PDFs whose figures are still to extract")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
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
    if result["inbox_other"]:
        print(f"\nOther files in raw/inbox/ (file them with \"process inbox\"): {', '.join(result['inbox_other'])}")
    print("\nOpen a paper's link, then save its PDF with the browser extension (extension/README.md in the litwik repo), "
          "or drop the PDF in raw/inbox/ and say \"process inbox\".")
    return 0


if __name__ == "__main__":
    sys.exit(main())

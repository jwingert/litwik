"""Find a work by an identifier typed or pasted wherever a search is: a PMID, a DOI, a PMC id, an OpenAlex id, or a
link to PubMed, PubMed Central, Europe PMC, doi.org or OpenAlex. The app's Search and Library show what this finds
above their own results, so that a paper the user already knows is found whatever its wording (2026-11-22: a search
for "PubMed 36967108" found nothing, though the paper was in scope and waiting to be read).

Each identifier is looked up among the wiki's candidates: pmid; doi (lower case); pmcid, with or without "PMC"; and
the candidate's own key (an OpenAlex id, or DOI:... and PMID:... for records OpenAlex did not give). A record that is
another version of a work (duplicate_of) is followed to the record kept for it. Each answer says where the work
stands:
  ingested     in the wiki, under its citekey
  included     in scope, not read in full yet: it can be queued for ingest (runs.py)
  excluded     screened out, with the reason
  unscreened   found by discovery, not screened yet
  not-found    not among the candidates: discovery has not found it

Standard library only; `routes` imports Starlette for the service.
"""

from __future__ import annotations

import re
import sqlite3

from . import config

MAX_TEXT = 2_000  # a query longer than this is a paragraph, not an identifier
MAX_IDS = 10

# links first, so that the identifier inside a link is not read a second time as a bare one
LINKS = [
    ("pmid", re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d{1,9})\b", re.IGNORECASE)),
    ("pmid", re.compile(r"ncbi\.nlm\.nih\.gov/pubmed/(\d{1,9})\b", re.IGNORECASE)),
    ("pmid", re.compile(r"europepmc\.org/(?:abstract|article)/MED/(\d{1,9})\b", re.IGNORECASE)),
    ("pmcid", re.compile(r"(?:pmc\.ncbi\.nlm\.nih\.gov/articles|ncbi\.nlm\.nih\.gov/pmc/articles|europepmc\.org/(?:abstract|article)/PMC)/(PMC\d{1,9})\b",
                         re.IGNORECASE)),
    ("openalex", re.compile(r"openalex\.org/(?:works/)?(W\d{4,12})\b", re.IGNORECASE)),
]
DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>]+)", re.IGNORECASE)
PREPRINT_DOI = re.compile(r"^(10\.1101/(?:\d{4}\.\d{2}\.\d{2}\.)?\d+)")  # bioRxiv and medRxiv: no v1, .full or .pdf after it
# Identifiers that cannot be mistaken for anything else count anywhere in a query: a PMID only with its label.
LABELLED = [
    ("pmid", re.compile(r"\bPMID\s*:?\s*(\d{1,9})\b", re.IGNORECASE)),
    ("pmcid", re.compile(r"\b(PMC\d{1,9})\b", re.IGNORECASE)),
    ("openalex", re.compile(r"\b(W\d{7,12})\b")),
]
# A bare number, or "PubMed 36967108", is a PMID only when it is the whole query, and a bare number only when it is
# longer than a year, so that "2019" or "pubmed 2019 review of locomotion" never turns into a lookup.
WHOLE_PMID = [re.compile(r"^\s*(\d{5,9})\s*$"), re.compile(r"^\s*PubMed(?:\s*ID)?\s*:?\s*(\d{1,9})\s*$", re.IGNORECASE)]


class LookupError_(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def identifiers_in(text: str) -> list[tuple[str, str]]:
    """The identifiers in a query, in the order they appear, each once: (kind, value) with kind pmid, pmcid, doi or
    openalex; a DOI lower case and without its resolver, a PMC id with "PMC" in front, an OpenAlex id upper case."""
    text = (text or "")[:MAX_TEXT]
    found: list[tuple[int, str, str]] = []
    taken: list[tuple[int, int]] = []

    def add(kind: str, m: re.Match, value: str) -> None:
        if any(a < m.end() and m.start() < b for a, b in taken):
            return
        taken.append((m.start(), m.end()))
        found.append((m.start(), kind, value))

    for kind, rx in LINKS:
        for m in rx.finditer(text):
            add(kind, m, m.group(1).upper() if kind in ("pmcid", "openalex") else m.group(1))
    for m in DOI.finditer(text):
        doi = m.group(1).rstrip(".,;:)]}>/").lower()
        preprint = PREPRINT_DOI.match(doi)
        add("doi", m, preprint.group(1) if preprint else doi)
    for kind, rx in LABELLED:
        for m in rx.finditer(text):
            add(kind, m, m.group(1).upper() if kind in ("pmcid", "openalex") else m.group(1))
    for rx in WHOLE_PMID:
        m = rx.match(text)
        if m:
            add("pmid", m, m.group(1))
    out, seen = [], set()
    for _, kind, value in sorted(found):
        if (kind, value) not in seen:
            seen.add((kind, value))
            out.append((kind, value))
    return out[:MAX_IDS]


def _rows(conn: sqlite3.Connection, kind: str, value: str) -> list[sqlite3.Row]:
    if kind == "pmid":
        return conn.execute("SELECT * FROM candidates WHERE pmid = ? OR openalex = ?", (value, f"PMID:{value}")).fetchall()
    if kind == "pmcid":
        digits = value.upper().removeprefix("PMC")
        return conn.execute("SELECT * FROM candidates WHERE pmcid IN (?, ?, ?)", (f"PMC{digits}", digits, f"pmc{digits}")).fetchall()
    if kind == "doi":
        return conn.execute("SELECT * FROM candidates WHERE lower(doi) = ? OR lower(openalex) = ?", (value, f"doi:{value}")).fetchall()
    return conn.execute("SELECT * FROM candidates WHERE openalex = ?", (value,)).fetchall()


def _brief(row: dict) -> dict:
    """A work as the app's work rows take it (works.py's brief), without tags."""
    status = ("included" if row.get("decision") == "include" and not row.get("duplicate_of")
              else "duplicate" if row.get("duplicate_of") else row.get("decision") or "not screened")
    return {"id": row["openalex"], "title": row.get("title") or "", "first_author": row.get("first_author"), "year": row.get("year"),
            "venue": row.get("venue"), "type": row.get("type"), "cited_by": row.get("cited_by"), "doi": row.get("doi"),
            "pmid": row.get("pmid"), "citekey": row.get("citekey"), "oa_status": row.get("oa_status"), "tags": [], "status": status}


def lookup(wiki: config.Wiki, text: str) -> dict:
    """Every identifier in `text`, each with the work it names and where that work stands."""
    found = identifiers_in(text)
    if not found:
        return {"identifiers": [], "results": []}
    results = []
    conn = None
    if wiki.db_path.is_file():
        conn = sqlite3.connect(f"{wiki.db_path.as_uri()}?mode=ro", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'candidates'").fetchone() is None:
            conn.close()
            conn = None
    try:
        for kind, value in found:
            rows = _rows(conn, kind, value) if conn else []
            if not rows:
                results.append({"kind": kind, "value": value, "status": "not-found", "work": None, "via": None, "reason": ""})
                continue
            row = dict(next((r for r in rows if not r["duplicate_of"]), rows[0]))
            via = None
            seen = {row["openalex"]}
            while row.get("duplicate_of") and row["duplicate_of"] not in seen:
                kept = conn.execute("SELECT * FROM candidates WHERE openalex = ?", (row["duplicate_of"],)).fetchone()
                if kept is None:
                    break
                via = via or {"id": row["openalex"], "relation": row.get("dup_relation") or ""}
                seen.add(kept["openalex"])
                row = dict(kept)
            status = ("ingested" if row.get("citekey") else "included" if row.get("decision") == "include"
                      else "excluded" if row.get("decision") == "exclude" else "unscreened")
            results.append({"kind": kind, "value": value, "status": status, "work": _brief(row), "via": via,
                            "reason": row.get("reason") or "", "screened_by": row.get("screened_by") or ""})
    finally:
        if conn is not None:
            conn.close()
    return {"identifiers": [{"kind": k, "value": v} for k, v in found], "results": results}


def routes(wikis: dict[str, config.Wiki]) -> list:
    """GET /api/wikis/{wiki}/lookup?q=...: the works the identifiers in q name. `wikis` is the service's own dict."""
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    async def find(request):
        wiki = wikis.get(request.path_params["wiki"])
        if wiki is None:
            return JSONResponse({"error": f"no wiki '{request.path_params['wiki']}' (serving: {', '.join(wikis)})"}, status_code=404)
        try:
            return JSONResponse(await run_in_threadpool(lookup, wiki, request.query_params.get("q", "")))
        except sqlite3.Error as exc:
            return JSONResponse({"error": f"the candidates could not be read ({exc})"}, status_code=500)

    return [Route("/api/wikis/{wiki}/lookup", find)]

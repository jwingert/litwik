"""Places to search for candidates besides OpenAlex. Standard library only.

A source answers one question: which works match this query? It returns identifiers (DOI, PMID), nothing more.
The record itself (title, abstract, year, venue, type) always comes from OpenAlex, which `litwik discover query`
asks for those identifiers, so a candidate looks the same whatever source found it and is found once.

  pubmed     NCBI E-utilities (esearch)
  europepmc  Europe PMC REST search
  crossref   Crossref REST API (free-text, relevance-ranked: keep its limit low)
  arxiv      arXiv API
  biorxiv    bioRxiv and medRxiv preprints, searched through Europe PMC's preprint index, because bioRxiv's own API
             lists by date and has no keyword search

Each function takes the query in that source's own syntax and the most hits to take, and a `fetch(url) -> bytes`
(the caller's: it identifies the tool honestly, waits between requests and retries). Requests carry no contact
details and no key. Each source's terms ask for restraint: at most three requests a second for NCBI, one every
three seconds for arXiv; `PAUSE` holds the wait the caller should leave after each request.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Callable

Fetch = Callable[[str], bytes]
PAUSE = {"pubmed": 0.4, "europepmc": 0.2, "crossref": 0.5, "arxiv": 3.0, "biorxiv": 0.2}
DEFAULT_LIMIT = {"pubmed": 5000, "europepmc": 5000, "crossref": 500, "arxiv": 1000, "biorxiv": 5000}
PREPRINT_SERVERS = '(PUBLISHER:"bioRxiv" OR PUBLISHER:"medRxiv")'
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"


def _doi(value: str | None) -> str:
    return re.sub(r"^\s*(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value or "", flags=re.I).strip().lower()


def _url(base: str, params: dict) -> str:
    return f"{base}?{urllib.parse.urlencode(params)}"


def pubmed(query: str, limit: int, fetch: Fetch) -> list[dict]:
    """PMIDs matching a PubMed query, most relevant first. esearch returns at most 10,000."""
    out: list[dict] = []
    limit = min(limit, 10000)
    while len(out) < limit:
        page = json.loads(fetch(_url("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", {
            "db": "pubmed", "term": query, "retmode": "json", "sort": "relevance", "retstart": len(out),
            "retmax": min(1000, limit - len(out)), "tool": "litwik"})))
        result = page.get("esearchresult", {})
        if result.get("ERROR") or result.get("errorlist", {}).get("phrasesnotfound") and not result.get("idlist"):
            break
        ids = result.get("idlist", [])
        out += [{"pmid": i} for i in ids]
        if not ids or len(out) >= int(result.get("count", 0)):
            break
    return out[:limit]


def europepmc(query: str, limit: int, fetch: Fetch) -> list[dict]:
    """DOIs and PMIDs matching a Europe PMC query."""
    out: list[dict] = []
    cursor = "*"
    while cursor and len(out) < limit:
        page = json.loads(fetch(_url("https://www.ebi.ac.uk/europepmc/webservices/rest/search", {
            "query": query, "format": "json", "resultType": "lite", "pageSize": min(1000, limit - len(out)), "cursorMark": cursor})))
        results = page.get("resultList", {}).get("result", [])
        for r in results:
            found = {"doi": _doi(r.get("doi")), "pmid": r.get("pmid") or ""}
            if found["doi"] or found["pmid"]:
                out.append({k: v for k, v in found.items() if v})
        following = page.get("nextCursorMark")
        cursor = following if results and following != cursor else None
    return out[:limit]


def biorxiv(query: str, limit: int, fetch: Fetch) -> list[dict]:
    """bioRxiv and medRxiv preprints matching a query, through Europe PMC's preprint index."""
    return europepmc(f"({query}) AND SRC:PPR AND {PREPRINT_SERVERS}", limit, fetch)


def crossref(query: str, limit: int, fetch: Fetch) -> list[dict]:
    """DOIs of journal articles and preprints matching free text, most relevant first. Pages are taken by offset
    with the results sorted by score: Crossref's cursor paging does not keep the order of relevance (seen on a live
    check, 2026-11-21), and a free-text search is only worth its first few hundred hits. Offsets stop at 10,000."""
    out: list[dict] = []
    limit = min(limit, 10000)
    while len(out) < limit:
        page = json.loads(fetch(_url("https://api.crossref.org/works", {
            "query.bibliographic": query, "filter": "type:journal-article,type:posted-content", "select": "DOI", "sort": "score",
            "order": "desc", "rows": min(1000, limit - len(out)), "offset": len(out)}))).get("message", {})
        items = page.get("items", [])
        out += [{"doi": _doi(i.get("DOI"))} for i in items if i.get("DOI")]
        if len(items) < min(1000, limit):
            break
    return out[:limit]


def arxiv(query: str, limit: int, fetch: Fetch) -> list[dict]:
    """arXiv preprints matching an arXiv query: the journal DOI when the authors gave one, and arXiv's own DOI."""
    out: list[dict] = []
    while len(out) < limit:
        feed = ET.fromstring(fetch(_url("https://export.arxiv.org/api/query", {
            "search_query": query, "start": len(out), "max_results": min(200, limit - len(out)), "sortBy": "relevance"})))
        entries = feed.findall(f"{ATOM}entry")
        for entry in entries:
            m = re.search(r"arxiv\.org/abs/(.+?)(?:v\d+)?$", entry.findtext(f"{ATOM}id") or "")
            if not m:
                continue
            found = {"doi": f"10.48550/arxiv.{m.group(1).lower()}"}
            journal = _doi(entry.findtext(f"{ARXIV}doi"))
            if journal:
                found["also"] = journal  # the published version, when there is one: a second record of the same work
            out.append(found)
        if len(entries) < 200:
            break
    return out[:limit]


SEARCH: dict[str, Callable[[str, int, Fetch], list[dict]]] = {
    "pubmed": pubmed, "europepmc": europepmc, "crossref": crossref, "arxiv": arxiv, "biorxiv": biorxiv}


def identifiers(found: list[dict]) -> tuple[list[str], list[str]]:
    """The distinct DOIs, and the PMIDs of hits that came without a DOI."""
    dois, pmids, seen = [], [], set()
    for f in found:
        for doi in (f.get("doi"), f.get("also")):
            if doi and doi not in seen:
                seen.add(doi)
                dois.append(doi)
        if not f.get("doi") and f.get("pmid") and f["pmid"] not in seen:
            seen.add(f["pmid"])
            pmids.append(f["pmid"])
    return dois, pmids

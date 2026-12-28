"""Map the field (CLAUDE.md section 6, Discovery): harvest candidates from OpenAlex, prefilter
them locally against the scope, hand them to screening, and snowball from what gets included.

Usage (each step is safe to rerun):
  litwik discover seed                corpus papers (included) + reading-queue DOIs
  litwik discover query [--source S]  the scope file's searches: OpenAlex's, and each other source's (PubMed,
                                      Europe PMC, Crossref, arXiv, bioRxiv and medRxiv); S runs one source only
  litwik discover snowball            references + citing works of included, unexpanded papers
  litwik discover abstracts           backfill missing abstracts from Europe PMC (free)
  litwik discover prefilter           embedding score vs scope probes; low scorers parked
  litwik discover batches [--size 80] pending candidates -> <kb dir>/batches/*.jsonl
  litwik discover import [FILE...]    screening decisions (JSONL) into the candidates table; with no file,
                                      every file in <kb dir>/decisions
  litwik discover embed               embeddings of the included works that lack one (for "similar works")
  litwik discover report              counts, and discovery/candidates.jsonl (audit record)
  litwik discover map                 wiki/field-map.md: themes, species, decades, reachability

Statuses: harvested -> pending (scored above the cutoff, or an audit sample below it) or
parked (below the cutoff) -> screened (decision include | exclude | borderline). Bibliographic
data comes only from OpenAlex: another source says which works match a query (their DOIs and PMIDs,
sources.py), and OpenAlex supplies each record, so a candidate looks the same whatever found it.
Requests identify the tool honestly and back off on rate limits.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path

from . import sources
from .config import shared_key_file
from .common import (AUTHORS_DDL, CANDIDATES_DDL, DISCOVERY, KB_DIR, LINKS_DDL, QUERY_STYLE, SOURCES, VAULT, WIKI, connect,
                     frontmatter, migrate_candidates)

API = "https://api.openalex.org"
UA = {"User-Agent": "litwik-discover/0.1 (personal research wiki; Python urllib)"}
FIELDS = ("id,doi,display_name,publication_year,type,cited_by_count,primary_location,ids,open_access,"
          "abstract_inverted_index,referenced_works,authorships")
TYPES = sources.OPENALEX_TYPES
BATCH_DIR = KB_DIR / "batches"
KEY_FILE = WIKI.key_file("openalex")  # the user's own OpenAlex key ($1/day free tier); never printed
META_DDL = "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);"  # the same table build.py makes
AUDIT_FRACTION = 0.03  # share of parked candidates still sent to screening, to measure what the prefilter loses
MIN_KNOWN = 20  # included papers needed before the prefilter sets a cutoff from them
_last = [0.0]


@lru_cache(maxsize=1)
def scope() -> dict:
    """The wiki's scope file: the rules the screeners apply, prefilter probes and discovery queries."""
    return json.loads(WIKI.file("scope").read_text(encoding="utf-8"))


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


def get(path: str, params: dict) -> dict:
    if KEY_FILE.exists():
        params = {**params, "api_key": KEY_FILE.read_text(encoding="utf-8-sig").strip()}
    url = f"{API}{path}?{urllib.parse.urlencode(params, safe=':|,*')}"
    for attempt in range(6):
        wait = 0.15 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                body = exc.read().decode("utf-8", "replace")[:300]
                raise SystemExit(f"OpenAlex refused the request (HTTP {exc.code}): {body}\n"
                                 "If the key is pending, click the activation link OpenAlex emailed you. "
                                 "Without a key the shared free budget is about 100 requests a day.")
            if exc.code not in (429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(3 * (attempt + 1))
    # the address carries the key, so the message names the route only (a log is what people paste when asking for help)
    raise SystemExit(f"OpenAlex unavailable for {API}{path} (tried 6 times)")


def paged(filter_: str, limit: int = 20000) -> list[dict]:
    if not KEY_FILE.exists():
        # without a key OpenAlex gives a search's first page and no more (seen 2026-11-21): take it, most relevant
        # first, and say what was left
        page = get("/works", {"filter": filter_, "select": FIELDS, "per-page": min(200, max(1, limit))})
        total = int(page.get("meta", {}).get("count") or len(page["results"]))
        if total > len(page["results"]):
            print(f"  no OpenAlex key: took the first {len(page['results'])} of {total} hits. With a key in {KEY_FILE} "
                  f"(or, for every wiki, {shared_key_file('openalex')}) a search is read in full.", flush=True)
        return page["results"]
    out, cursor = [], "*"
    while cursor and len(out) < limit:
        page = get("/works", {"filter": filter_, "select": FIELDS, "per-page": 200, "cursor": cursor})
        out += page["results"]
        cursor = page["meta"].get("next_cursor")
        if not page["results"]:
            break
    return out


def by_ids(ids: list[str]) -> list[dict]:
    out = []
    for i in range(0, len(ids), 50):
        chunk = [x.rsplit("/", 1)[-1] for x in ids[i:i + 50]]
        out += get("/works", {"filter": "openalex:" + "|".join(chunk), "select": FIELDS, "per-page": 50})["results"]
    return out


def by_doi(dois: list[str]) -> list[dict]:
    out = []
    for i in range(0, len(dois), 50):
        chunk = dois[i:i + 50]
        out += get("/works", {"filter": "doi:" + "|".join(chunk), "select": FIELDS, "per-page": 50})["results"]
    return out


def by_pmid(pmids: list[str]) -> list[dict]:
    out = []
    for i in range(0, len(pmids), 50):
        chunk = pmids[i:i + 50]
        out += get("/works", {"filter": "pmid:" + "|".join(chunk), "select": FIELDS, "per-page": 50})["results"]
    return out


def fetch_source(url: str, pause: float = 0.3) -> bytes:
    """One request to a source other than OpenAlex: the tool named honestly, no key, no contact details, a wait
    after each request (each source's own terms set it) and a few retries when the source is busy."""
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                data = r.read()
            time.sleep(pause)
            return data
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise RuntimeError(f"HTTP {exc.code} from {urllib.parse.urlsplit(url).netloc}") from None
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 3:
                raise RuntimeError(f"{urllib.parse.urlsplit(url).netloc} could not be reached ({exc})") from None
        time.sleep(max(pause, 3 * (attempt + 1)))
    raise RuntimeError("unreachable")


def abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    pos = {p: w for w, ps in inv.items() for p in ps}
    return " ".join(pos[i] for i in sorted(pos))


# ------------------------------------------------------------------------------------------------------------ authors
# Both sources send a record's whole author list; the candidates table keeps the first name only. row() and epmc_row()
# note the list of each record they read here, and upsert() and add_row() store it for the records they insert, so no
# caller has to carry it.
SEEN_AUTHORS: dict[str, tuple[list[str], str]] = {}


def openalex_authors(w: dict) -> list[str]:
    """A work's authors as OpenAlex names them, in order (it gives the first hundred of a longer list)."""
    return [name for a in w.get("authorships") or [] if (name := ((a.get("author") or {}).get("display_name") or "").strip())]


def epmc_authors(res: dict) -> list[str]:
    """A record's authors as Europe PMC names them ('Schneider DM'), in order; a consortium by its own name."""
    return [name for a in (res.get("authorList") or {}).get("author") or []
            if (name := (a.get("fullName") or a.get("collectiveName") or "").strip())]


def put_authors(conn, key: str, names: list[str], source: str, replace: bool = False) -> None:
    """Record a work's author list. A list already there is left alone unless `replace`."""
    conn.execute(AUTHORS_DDL)  # (per call, not once per process: a process may open several wikis' databases)
    conn.execute(f"INSERT OR {'REPLACE' if replace else 'IGNORE'} INTO work_authors VALUES (?, ?, ?, ?)",
                 (key, json.dumps(names, ensure_ascii=False), source, now()))


def keep_authors(conn, key: str) -> None:
    """Store the list noted for a record that was just inserted."""
    names, source = SEEN_AUTHORS.pop(key, ([], ""))
    if names:
        put_authors(conn, key, names, source)


def row(w: dict) -> dict:
    loc = w.get("primary_location") or {}
    oa = w.get("open_access") or {}
    ids = w.get("ids") or {}
    auth = (w.get("authorships") or [{}])[0].get("author") or {}
    SEEN_AUTHORS[w["id"].rsplit("/", 1)[-1]] = (openalex_authors(w), "openalex")
    return {
        "openalex": w["id"].rsplit("/", 1)[-1], "doi": (w.get("doi") or "").replace("https://doi.org/", "").lower(),
        "pmid": (ids.get("pmid") or "").rsplit("/", 1)[-1], "pmcid": (ids.get("pmcid") or "").rsplit("/", 1)[-1],
        "title": w.get("display_name") or "", "abstract": abstract(w.get("abstract_inverted_index")),
        "year": w.get("publication_year"), "venue": ((loc.get("source") or {}).get("display_name") or ""),
        "type": w.get("type") or "", "cited_by": w.get("cited_by_count") or 0,
        "first_author": auth.get("display_name") or "", "oa_status": oa.get("oa_status") or "",
        "oa_pdf": oa.get("oa_url") or "",
    }


def upsert(conn, works: list[dict], via: str, rnd: int, status: str = "harvested") -> int:
    """Insert new works; for known ones only append `via` to found_via. Returns the number of new rows."""
    new = 0
    for w in works:
        if not w.get("id") or (w.get("type") or "") not in TYPES.split("|"):
            continue
        r = row(w)
        old = conn.execute("SELECT found_via FROM candidates WHERE openalex = ?", (r["openalex"],)).fetchone()
        if old:
            vias = set(filter(None, (old[0] or "").split(";"))) | {via}
            conn.execute("UPDATE candidates SET found_via = ? WHERE openalex = ?", (";".join(sorted(vias)), r["openalex"]))
            keep_authors(conn, r["openalex"])  # (a record found before its authors were kept gets them now)
            continue
        r |= {"found_via": via, "round": rnd, "status": status, "updated": now()}
        conn.execute(f"INSERT INTO candidates ({','.join(r)}) VALUES ({','.join('?' * len(r))})", list(r.values()))
        keep_authors(conn, r["openalex"])
        new += 1
    conn.commit()
    return new


def norm_doi(doi: str | None) -> str:
    return re.sub(r"^\s*(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", doi or "", flags=re.I).strip().lower()


def version_link(conn, old, new) -> str | None:
    """How a record that carried a page's citekey relates to the record the page now names: 'linked' when dedupe already
    treats them as one work (same DOI or PMID, a preprint link either way, or one marked a duplicate of the other),
    'page-upgrade' when a preprint gave way to a published version (CLAUDE.md, Upgrade a preprint page), else None."""
    if (norm_doi(old["doi"]) and norm_doi(old["doi"]) == norm_doi(new["doi"])) or (old["pmid"] and old["pmid"] == new["pmid"]):
        return "linked"
    if old["duplicate_of"] == new["openalex"] or new["duplicate_of"] == old["openalex"] \
            or (old["duplicate_of"] and old["duplicate_of"] == new["duplicate_of"]):
        return "linked"
    for a, b in ((old, new), (new, old)):
        if conn.execute("SELECT 1 FROM preprint_links WHERE preprint = ? AND ((published_doi != '' AND published_doi = ?) "
                        "OR (published_pmid != '' AND published_pmid = ?))",
                        (a["openalex"], norm_doi(b["doi"]), b["pmid"] or "")).fetchone():
            return "linked"
    if old["type"] == "preprint" and new["type"] != "preprint":
        return "page-upgrade"
    return None


def cmd_seed(conn) -> None:
    conn.executescript(LINKS_DDL)
    corpus, page_oa = {}, {}
    for page in SOURCES.glob("*.md"):
        fm = frontmatter(page)
        if norm_doi(fm.get("doi")) not in ("", "null", "none"):
            corpus[norm_doi(fm["doi"])] = page.stem
        if fm.get("openalex", "").startswith("W"):
            page_oa[page.stem] = fm["openalex"]
    works = by_doi(sorted(corpus))
    upsert(conn, works, "seed:corpus", 0)
    found: dict[str, list[str]] = {}  # citekey -> the records OpenAlex returns for its page's DOI
    for w in works:
        if corpus.get(norm_doi(w.get("doi"))):
            found.setdefault(corpus[norm_doi(w.get("doi"))], []).append(w["id"].rsplit("/", 1)[-1])
    for ck, oa in page_oa.items():  # OpenAlex filed the page's DOI under another work (merged versions): the page's own ID
        if ck not in found and conn.execute("SELECT 1 FROM candidates WHERE openalex = ?", (oa,)).fetchone():
            found[ck] = [oa]
    # One record per page. OpenAlex can hold several works for one DOI: the citekey stays where it is, else goes to the
    # best-documented one; dedupe.py apply groups the others by the shared DOI.
    held: dict[str, str] = {}
    for ck, keys in sorted(found.items()):
        recs = conn.execute(f"SELECT openalex, citekey, pmcid, pmid, cited_by FROM candidates WHERE openalex IN "
                            f"({','.join('?' * len(keys))})", keys).fetchall()
        if not recs:
            continue
        best = min(recs, key=lambda r: (r["citekey"] != ck, not r["pmcid"], not r["pmid"], -(r["cited_by"] or 0), r[0]))
        conn.execute("UPDATE candidates SET status = 'screened', decision = 'include', reason = 'already ingested', "
                     "screened_by = 'corpus', citekey = ? WHERE openalex = ?", (ck, best["openalex"]))
        held[ck] = best["openalex"]
    # A page that now names another record (a preprint page upgraded to the version of record, CLAUDE.md section 6):
    # its citekey leaves the old record, and the two are linked so dedupe.py apply groups them, whatever their titles.
    # Records nothing links keep the citekey and are reported: a corrected DOI or a different work needs a decision.
    moved, unlinked = 0, []
    for ck, key in sorted(held.items()):
        new = conn.execute("SELECT * FROM candidates WHERE openalex = ?", (key,)).fetchone()
        for old in conn.execute("SELECT * FROM candidates WHERE citekey = ? AND openalex != ?", (ck, key)).fetchall():
            how = version_link(conn, old, new)
            if how is None:
                unlinked.append(f"{ck}: page names {key} ({new['doi'] or 'no DOI'}, {new['type']}); {old['openalex']} "
                                f"({old['doi'] or 'no DOI'}, {old['type']}) still carries the citekey")
                continue
            if how == "page-upgrade":
                conn.execute("INSERT OR IGNORE INTO preprint_links VALUES (?, ?, ?, 'page-upgrade', ?)",
                             (old["openalex"], norm_doi(new["doi"]), new["pmid"] or "", now()))
            conn.execute("UPDATE candidates SET citekey = NULL, reason = ?, updated = ? WHERE openalex = ?",
                         (f"citekey {ck} moved to {key}, the version its page now reads ({how})", now(), old["openalex"]))
            moved += 1
    missing = sorted(set(corpus.values()) - set(held))
    if missing:
        print(f"seed: {len(missing)} source pages got no candidate record, so their citekeys were not placed (OpenAlex "
              f"did not return their DOI or openalex ID, or typed it outside {TYPES}): {', '.join(missing)}")
    if moved:
        print(f"seed: {moved} citekeys moved to the record their page now reads; run dedupe.py apply next")
    for line in unlinked:
        print(f"seed: unlinked: {line}. Nothing shows they are one work. If the page's DOI was corrected, clear the "
              "old record's citekey; if they are two versions of one work, link them (CLAUDE.md, Upgrade a preprint page)")
    queue_text = (VAULT / "wiki" / "reading-queue.md").read_text(encoding="utf-8")
    dois = sorted({d.rstrip(".").lower() for d in re.findall(r"doi:(10\.\S+?)(?=[\s)]|\.\s|\.$)", queue_text)} - set(corpus))
    n = upsert(conn, by_doi(dois), "seed:queue", 0)
    conn.commit()
    print(f"seed: {len(works)} corpus papers (included), {n} new from the reading queue ({len(dois)} DOIs)")


def cmd_query(conn, source: str | None = None) -> None:
    """Run the scope file's searches: OpenAlex's own ('queries'), then each other source's ('source_queries').
    Another source gives identifiers only; the records are OpenAlex's. `source` runs one source alone."""
    sc = scope()
    if source in (None, "", "openalex"):
        for name, q in sc.get("queries", {}).items():
            works = paged(f"title_and_abstract.search:{q},type:{TYPES}", int(sc.get("source_limits", {}).get("openalex", 20000)))
            n = upsert(conn, works, f"query:{name}", 0)
            print(f"query {name}: {len(works)} hits, {n} new")
    limits = sc.get("source_limits", {})
    for src, queries in sc.get("source_queries", {}).items():
        if source not in (None, "", src):
            continue
        if src not in sources.SEARCH:
            print(f"{src}: not a source this tool knows ({', '.join(sources.SEARCH)}); skipped")
            continue
        for name, q in queries.items():
            limit = int(limits.get(src, sources.DEFAULT_LIMIT[src]))
            try:
                found = sources.SEARCH[src](q, limit, lambda url, pause=sources.PAUSE[src]: fetch_source(url, pause))
            except Exception as exc:  # noqa: BLE001 - one source being down must not stop the others
                print(f"{src} {name}: failed ({type(exc).__name__}: {str(exc)[:200]})")
                continue
            dois, pmids = sources.identifiers(found)
            dois = [d for d in dois if not any(c in d for c in ",|")]  # OpenAlex's filter cannot carry these
            works = {w["id"]: w for w in by_doi(dois) + by_pmid(pmids) if w.get("id")}
            n = upsert(conn, list(works.values()), f"{src}:{name}", 0)
            print(f"{src} {name}: {len(found)} hits, {len(works)} found in OpenAlex, {n} new")


EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
SKIP_PUBTYPES = ("editorial", "comment", "erratum", "retraction", "news", "letter")


def epmc_get(path: str, params: dict) -> dict:
    url = f"{EPMC}{path}?{urllib.parse.urlencode(params)}"
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                time.sleep(0.1)
                return json.load(r)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            time.sleep(2 * (attempt + 1))
    return {}


def epmc_links(pmid: str, kind: str) -> list[tuple[str, str]]:
    """(source, id) of a PubMed record's references or citing works, from Europe PMC (free). Raises when
    it does not answer, so that a paper is not taken for one without links (an answer with no hits is never empty)."""
    key, item = ("referenceList", "reference") if kind == "references" else ("citationList", "citation")
    out, page = [], 1
    while True:
        res = epmc_get(f"/MED/{pmid}/{kind}", {"format": "json", "pageSize": 1000, "page": page})
        if not res:
            raise RuntimeError(f"Europe PMC gave no answer ({kind}, page {page})")
        items = (res.get(key) or {}).get(item) or []
        out += [(it.get("source"), str(it.get("id"))) for it in items if it.get("id") and it.get("source") in ("MED", "PPR")]
        if len(items) < 1000:
            return out
        page += 1


def epmc_records(ids: list[tuple[str, str]]) -> list[dict]:
    """Core metadata (with abstracts) for Europe PMC records, 40 per query."""
    out = []
    for src in ("MED", "PPR"):
        group = [i for s, i in ids if s == src]
        for k in range(0, len(group), 40):
            q = f"EXT_ID:({' OR '.join(group[k:k + 40])}) AND SRC:{src}"
            out += (epmc_get("/search", {"query": q, "resultType": "core", "format": "json", "pageSize": 100})
                    .get("resultList") or {}).get("result") or []
    return out


def epmc_row(res: dict) -> dict | None:
    types = " ".join((res.get("pubTypeList") or {}).get("pubType") or []).lower()
    if any(t in types for t in SKIP_PUBTYPES) and "research" not in types and "review" not in types:
        return None
    pmid, source = res.get("pmid") or "", res.get("source", "")
    authors = ((res.get("authorList") or {}).get("author") or [{}])
    SEEN_AUTHORS[f"PMID:{pmid}" if pmid else f"{source}:{res.get('id')}"] = (epmc_authors(res), "europepmc")
    return {
        "openalex": f"PMID:{pmid}" if pmid else f"{source}:{res.get('id')}", "doi": (res.get("doi") or "").lower(),
        "pmid": pmid, "pmcid": res.get("pmcid") or "", "title": res.get("title") or "",
        "abstract": re.sub(r"<[^>]+>", "", res.get("abstractText") or "").strip(),
        "year": int(res["pubYear"]) if str(res.get("pubYear", "")).isdigit() else None,
        "venue": ((res.get("journalInfo") or {}).get("journal") or {}).get("title", ""),
        "type": "preprint" if source == "PPR" else ("review" if "review" in types else "article"),
        "cited_by": int(res.get("citedByCount") or 0), "first_author": authors[0].get("fullName", ""),
        "oa_status": "oa" if res.get("isOpenAccess") == "Y" else "", "oa_pdf": "",
    }


def add_row(conn, r: dict, via: str, rnd: int) -> bool:
    """Insert unless the same work is already a candidate (by key, PMID or DOI); then just record `via`."""
    old = conn.execute("SELECT openalex, found_via FROM candidates WHERE openalex = ? OR (pmid != '' AND pmid = ?) "
                       "OR (doi != '' AND doi = ?)", (r["openalex"], r["pmid"], r["doi"])).fetchone()
    if old:
        vias = set(filter(None, (old["found_via"] or "").split(";"))) | {via}
        conn.execute("UPDATE candidates SET found_via = ? WHERE openalex = ?", (";".join(sorted(vias)), old["openalex"]))
        SEEN_AUTHORS.pop(r["openalex"], None)  # (the same work under another key: its record's own list stands)
        return False
    r = r | {"found_via": via, "round": rnd, "status": "harvested", "updated": now()}
    conn.execute(f"INSERT INTO candidates ({','.join(r)}) VALUES ({','.join('?' * len(r))})", list(r.values()))
    keep_authors(conn, r["openalex"])
    return True


def cmd_snowball(conn) -> None:
    """References and citing works of every included, unexpanded paper. PubMed records go through
    Europe PMC (free); papers without a PMID fall back to OpenAlex (paid per call)."""
    todo = conn.execute("SELECT openalex, pmid FROM candidates WHERE decision = 'include' AND expanded = 0").fetchall()
    rnd = (conn.execute("SELECT max(round) FROM candidates").fetchone()[0] or 0) + 1
    known = {r[0] for r in conn.execute("SELECT pmid FROM candidates WHERE pmid != ''")}
    total = fallback = 0
    for n, row_ in enumerate(todo, 1):
        key, pmid = row_["openalex"], row_["pmid"]
        if pmid:
            for kind in ("references", "citations"):
                label = f"{'refs' if kind == 'references' else 'cites'}:{key}"
                links = epmc_links(pmid, kind)
                fresh = [(s, i) for s, i in links if not (s == "MED" and i in known)]
                for res in epmc_records(fresh):
                    r = epmc_row(res)
                    if r and add_row(conn, r, label, rnd):
                        total += 1
                        known.add(r["pmid"])
                for s, i in links:  # already-known works still get the edge recorded
                    if s == "MED" and i in known:
                        conn.execute("UPDATE candidates SET found_via = found_via || ? WHERE pmid = ? AND instr(found_via, ?) = 0",
                                     (f";{label}", i, label))
        elif key.startswith("W"):
            fallback += 1
            w = get(f"/works/{key}", {"select": "id,referenced_works"})
            refs = w.get("referenced_works") or []
            total += upsert(conn, by_ids(refs), f"refs:{key}", rnd) if refs else 0
            total += upsert(conn, paged(f"cites:{key},type:{TYPES}"), f"cites:{key}", rnd)
        conn.execute("UPDATE candidates SET expanded = 1 WHERE openalex = ?", (key,))
        conn.commit()
        if n % 50 == 0:
            print(f"  expanded {n}/{len(todo)}, {total} new so far", flush=True)
    print(f"snowball round {rnd}: expanded {len(todo)} included papers ({fallback} via OpenAlex), {total} new candidates")


def cmd_abstracts(conn) -> None:
    """Backfill missing abstracts from Europe PMC (PubMed records), by PMID then DOI; free, no key.
    Backfilled candidates go back to 'harvested' so the prefilter rescores them with the abstract."""
    base = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
    rows = conn.execute("SELECT openalex, pmid, doi FROM candidates WHERE (abstract IS NULL OR abstract = '') "
                        "AND status IN ('pending', 'parked', 'harvested')").fetchall()
    filled = 0
    for field, key in (("EXT_ID", "pmid"), ("DOI", "doi")):
        todo = [r for r in rows if r[key]]
        for i in range(0, len(todo), 40):
            chunk = todo[i:i + 40]
            terms = " OR ".join(f'"{r[key]}"' for r in chunk)
            query = f"{field}:({terms})" + (" AND SRC:MED" if key == "pmid" else "")
            url = f"{base}?{urllib.parse.urlencode({'query': query, 'resultType': 'core', 'format': 'json', 'pageSize': 100})}"
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                    results = json.load(r)["resultList"]["result"]
            except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError):
                continue
            found = {(res.get("pmid") if key == "pmid" else (res.get("doi") or "").lower()): res.get("abstractText", "")
                     for res in results}
            for r in chunk:
                text = re.sub(r"<[^>]+>", "", found.get(r[key], "") or "").strip()
                if text:
                    conn.execute("UPDATE candidates SET abstract = ?, status = CASE WHEN status = 'pending' AND audit = 1 "
                                 "THEN 'pending' ELSE 'harvested' END WHERE openalex = ?", (text, r["openalex"]))
                    filled += 1
            conn.commit()
            time.sleep(0.2)
        rows = conn.execute("SELECT openalex, pmid, doi FROM candidates WHERE (abstract IS NULL OR abstract = '') "
                            "AND status IN ('pending', 'parked', 'harvested')").fetchall()
    print(f"abstracts: filled {filled} from Europe PMC; {len(rows)} candidates still without an abstract")


def cmd_authors(conn, limit: int = 0, retry: bool = False, everything: bool = False) -> None:
    """Fill in the author lists that are missing: for the works in scope, or with `everything` for every candidate.

    In order: a paper read in full has its own list in the index; Europe PMC answers for PubMed records, its preprint
    records and DOIs (free, no key); OpenAlex for what is left that it knows. A record no source had a list for is
    marked, and asked about again only with `retry`."""
    conn.execute(AUTHORS_DDL)
    have = dict(conn.execute("SELECT openalex, source FROM work_authors").fetchall())
    where = "1" if everything else "decision = 'include' AND duplicate_of IS NULL"
    left = {r["openalex"]: r for r in conn.execute(f"SELECT openalex, pmid, doi FROM candidates WHERE {where} ORDER BY openalex")
            if r["openalex"] not in have or (retry and have[r["openalex"]] == "none")}
    if limit:
        left = dict(list(left.items())[:limit])
    asked, counts = len(left), {}
    print(f"authors: {asked} {'records' if everything else 'works in scope'} without an author list", flush=True)

    def keep(key: str | None, names: list[str], source: str) -> None:
        if key in left and names:
            put_authors(conn, key, names, source, replace=True)
            del left[key]
            counts[source] = counts.get(source, 0) + 1

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "papers" in tables and left:  # read in full: the paper's own list ('[Schneider DM, Nelson A]')
        by_doi_ = {(r["doi"] or "").lower(): key for key, r in left.items() if r["doi"]}
        for p in conn.execute("SELECT openalex, doi, authors FROM papers WHERE coalesce(authors, '') != ''").fetchall():
            names = [a.strip() for a in (p["authors"] or "").strip().strip("[]").split(",") if a.strip()]
            keep(p["openalex"] if p["openalex"] in left else by_doi_.get((p["doi"] or "").lower()), names, "paper")
    unanswered: set[str] = set()  # works a source was asked about and gave no answer for (not: answered, and had none)

    def epmc(query: str, keys: list[str]) -> list[dict]:
        res = epmc_get("/search", {"query": query, "resultType": "core", "format": "json", "pageSize": 100})
        if not res:
            unanswered.update(keys)
        return (res.get("resultList") or {}).get("result") or []

    pmids = {r["pmid"]: key for key, r in left.items() if r["pmid"]}
    for n in range(0, len(pmids), 40):
        chunk = list(pmids)[n:n + 40]
        for res in epmc(f"EXT_ID:({' OR '.join(chunk)}) AND SRC:MED", [pmids[p] for p in chunk]):
            keep(pmids.get(res.get("pmid") or ""), epmc_authors(res), "europepmc")
        if (n // 40) % 10 == 9 or n + 40 >= len(pmids):
            conn.commit()
            print(f"  Europe PMC, by PubMed id: {min(n + 40, len(pmids))} of {len(pmids)} asked, {counts.get('europepmc', 0)} lists", flush=True)
    preprints = {key.split(":", 1)[1]: key for key in left if key.startswith("PPR:")}
    for n in range(0, len(preprints), 40):
        chunk = list(preprints)[n:n + 40]
        for res in epmc(f"EXT_ID:({' OR '.join(chunk)}) AND SRC:PPR", [preprints[i] for i in chunk]):
            keep(preprints.get(str(res.get("id") or "")), epmc_authors(res), "europepmc")
    dois = {r["doi"].lower(): key for key, r in left.items() if r["doi"]}
    for n in range(0, len(dois), 40):
        chunk = list(dois)[n:n + 40]
        for res in epmc("DOI:(" + " OR ".join(f'"{d}"' for d in chunk) + ")", [dois[d] for d in chunk]):
            keep(dois.get((res.get("doi") or "").lower()), epmc_authors(res), "europepmc")
    conn.commit()
    known = [key for key in left if key.startswith("W")]
    if known:
        print(f"  OpenAlex, by its id: {len(known)} asked", flush=True)
        for w in by_ids(known):
            keep(w["id"].rsplit("/", 1)[-1], openalex_authors(w), "openalex")
    dois = {r["doi"].lower(): key for key, r in left.items() if r["doi"]}
    if dois:
        print(f"  OpenAlex, by DOI: {len(dois)} asked", flush=True)
        for w in by_doi(list(dois)):
            keep(dois.get((w.get("doi") or "").replace("https://doi.org/", "").lower()), openalex_authors(w), "openalex")
    again = unanswered & set(left)
    for key in left:  # asked everywhere, nothing found: said so, so that the next run does not ask again
        if key not in again:
            put_authors(conn, key, [], "none", replace=True)
    conn.commit()
    SEEN_AUTHORS.clear()
    got = ", ".join(f"{n} from {'the papers read in full' if s == 'paper' else 'Europe PMC' if s == 'europepmc' else 'OpenAlex'}"
                    for s, n in counts.items())
    print(f"authors: filled {asked - len(left)} of {asked}" + (f" ({got})" if got else "")
          + f"; {len(left) - len(again)} have no list at any source"
          + (f"; {len(again)} were not answered for by Europe PMC and are asked about again on the next run" if again else ""))


def cmd_prefilter(conn) -> None:
    import numpy as np
    from .search import embedder

    rows = conn.execute("SELECT openalex, title, abstract FROM candidates WHERE status = 'harvested'").fetchall()
    known = conn.execute("SELECT openalex, title, abstract FROM candidates WHERE decision = 'include'").fetchall()
    if not rows:
        print("prefilter: nothing new")
        return
    model = embedder()
    kw = {"prompt_name": QUERY_STYLE["prompt_name"]} if "prompt_name" in QUERY_STYLE else {}
    statements = scope().get("probes") or [scope()["topic"]]  # a wiki made since 2026-11-24 has no probes: its topic sentence stands in
    probes = model.encode(statements if kw else [QUERY_STYLE["prefix"] + p for p in statements], normalize_embeddings=True, **kw)

    def scores(items) -> np.ndarray:
        docs = [f"{r['title']}. {r['abstract'][:3000]}" for r in items]
        return (model.encode(docs, batch_size=32, normalize_embeddings=True) @ probes.T).max(axis=1)

    s = scores(rows)
    if len(known) < MIN_KNOWN:
        # a new wiki: no papers are known to be in scope yet, so there is nothing to set a cutoff from. Every
        # candidate is scored and goes on; the cutoff starts to park the off-topic ones once enough are included.
        for r, sc in zip(rows, s):
            conn.execute("UPDATE candidates SET score = ?, status = 'pending', audit = 0, audit_of = NULL WHERE openalex = ?", (float(sc), r["openalex"]))
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('discovery_prefilter', ?)", (json.dumps({"cutoff": None, "n_known": len(known)}),))
        conn.commit()
        print(f"prefilter: {len(rows)} candidates scored against the probes (median {float(np.median(s)):.3f}); all go on to screening. "
              f"No cutoff yet: one is set from the papers known to be in scope once there are {MIN_KNOWN} ({len(known)} so far).")
        return
    pos = scores(known)
    cutoff = float(np.percentile(pos, 2)) - 0.03  # keep ~all known in-scope papers, with margin
    rng = random.Random(len(rows))
    passed = parked = audit = 0
    for r, sc in zip(rows, s):
        no_abs = not r["abstract"]
        keep = sc >= cutoff - (0.05 if no_abs else 0.0)  # titles alone score lower; be lenient
        sampled = not keep and rng.random() < AUDIT_FRACTION
        status = "pending" if keep or sampled else "parked"
        conn.execute("UPDATE candidates SET score = ?, status = ?, audit = ?, audit_of = ? WHERE openalex = ?",
                     (float(sc), status, int(sampled), "prefilter" if sampled else None, r["openalex"]))
        passed += keep
        parked += status == "parked"
        audit += sampled
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('discovery_prefilter', ?)", (json.dumps(
        {"cutoff": round(cutoff, 4), "known_p2": round(float(np.percentile(pos, 2)), 4),
         "known_min": round(float(pos.min()), 4), "n_known": len(known)}),))
    conn.commit()
    print(f"prefilter: cutoff {cutoff:.3f} (known in-scope: min {pos.min():.3f}, n={len(known)}); "
          f"{passed} pending, {audit} audit samples, {parked} parked")


def cmd_embed(conn) -> None:
    """Store an embedding of title and abstract for every included work that lacks one (the same text and model
    as the prefilter and the snowball ranking). The library's "similar works" and its ranking by a description
    read these; on a wiki that has not run the snowball ranking, nothing else makes them."""
    from .common import EMBED_MODEL
    from .search import embedder

    conn.execute("CREATE TABLE IF NOT EXISTS cand_emb (openalex TEXT PRIMARY KEY, model TEXT, vec BLOB)")
    rows = conn.execute("SELECT c.openalex, c.title, c.abstract FROM candidates c LEFT JOIN cand_emb e ON e.openalex = c.openalex AND e.model = ? "
                        "WHERE c.decision = 'include' AND e.openalex IS NULL", (EMBED_MODEL,)).fetchall()
    if not rows:
        print("embed: every included work already has its embedding")
        return
    model = embedder()
    for i in range(0, len(rows), 512):
        part = rows[i:i + 512]
        vecs = model.encode([f"{r['title']}. {(r['abstract'] or '')[:3000]}" for r in part], batch_size=32, normalize_embeddings=True)
        conn.executemany("INSERT OR REPLACE INTO cand_emb VALUES (?, ?, ?)", [(r["openalex"], EMBED_MODEL, v.astype("float32").tobytes()) for r, v in zip(part, vecs)])
        conn.commit()
        print(f"  embedded {min(i + 512, len(rows))}/{len(rows)}", flush=True)
    print(f"embed: {len(rows)} included works embedded with {EMBED_MODEL}")


def cmd_batches(conn, size: int, prefix: str = "batch", borderline: bool = False) -> None:
    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    for old in BATCH_DIR.glob(f"{prefix}-*.jsonl"):
        old.unlink()
    where = "decision = 'borderline'" if borderline else "status = 'pending'"
    rows = conn.execute("SELECT openalex, title, abstract, year, venue, type, found_via, reason FROM candidates "
                        f"WHERE {where} ORDER BY score DESC").fetchall()
    for i in range(0, len(rows), size):
        path = BATCH_DIR / f"{prefix}-{i // size + 1:03d}.jsonl"
        with path.open("w", encoding="utf-8") as f:
            for r in rows[i:i + size]:
                f.write(json.dumps({"openalex": r["openalex"], "title": r["title"], "year": r["year"],
                                    "venue": r["venue"], "type": r["type"],
                                    "abstract": (r["abstract"] or "(no abstract available)")[:2500],
                                    **({"first_screener_reason": r["reason"]} if borderline else {})}) + "\n")
    print(f"batches: {len(rows)} {'borderline' if borderline else 'pending'} candidates in "
          f"{-(-len(rows) // size)} files under {BATCH_DIR}")


def cmd_import(conn, files: list[str]) -> None:
    """First-pass files first, then '-adjudicated' files, so second-pass decisions win.

    A work that carries a citekey is in the corpus: its files, and usually its source page, bear that name. Screening
    by title and abstract never changes such a work. A decision made on its full text (`screened_by` beginning
    "fulltext") does:
      include   is recorded, and the citekey stays. This is also how a removed paper comes back.
      exclude   is recorded only once the paper is out of the wiki: once wiki/sources/<citekey>.md is gone
                (`litwik removal` takes it out of the topic pages, the tables and the index first, and archives the
                page last). Until then nothing changes, and the paper is named as still in the wiki.
                The record keeps its citekey, because its files under raw/ keep their names.
    Any other decision for such a work is skipped. What was skipped or held back is counted and named apart, never
    as imported."""
    n, unknown, skipped, held = 0, 0, [], []
    files = sorted(files, key=lambda f: ("-adjudicated" in f, f))
    for f in files:
        for line in Path(f).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            if d.get("decision") not in ("include", "exclude", "borderline"):
                continue
            row = conn.execute("SELECT citekey FROM candidates WHERE openalex = ?", (d["openalex"],)).fetchone()
            if row is None:
                unknown += 1
                continue
            citekey, by = row[0], d.get("screened_by", "screen-1")
            if citekey:
                if not by.startswith("fulltext") or d["decision"] == "borderline":
                    skipped.append(citekey)
                    continue
                if d["decision"] == "exclude" and (SOURCES / f"{citekey}.md").exists():
                    held.append(citekey)
                    continue
            # What the reader noted about the work replaces what was noted before; what a decision leaves out stays as
            # it was. (A full-text decision often gives the verdict alone, and a paper that comes back needs the
            # paper_kind it had, or `batch select` passes it over.)
            noted = {"themes": ";".join(d["themes"]) if "themes" in d else None, "species": ";".join(d["species"]) if "species" in d else None,
                     "areas": ";".join(d["areas"]) if "areas" in d else None, "paper_kind": d.get("paper_kind")}
            noted = {k: v for k, v in noted.items() if v is not None}
            conn.execute(
                "UPDATE candidates SET status = 'screened', decision = ?, reason = ?, screened_by = ?, updated = ?"
                + "".join(f", {k} = ?" for k in noted) + " WHERE openalex = ?",
                (d["decision"], d.get("reason", ""), by, now(), *noted.values(), d["openalex"]))
            n += 1
    conn.commit()
    left = conn.execute("SELECT count(*) FROM candidates WHERE status = 'pending'").fetchone()[0]
    still = conn.execute("SELECT count(*) FROM candidates WHERE decision = 'borderline'").fetchone()[0]
    print(f"import: {n} decisions; {left} pending candidates still without a decision; {still} still borderline")

    def names(keys: list[str]) -> str:
        keys = sorted(set(keys))
        return ", ".join(keys[:12]) + (f" and {len(keys) - 12} more" if len(keys) > 12 else "")
    if held:
        print(f"import: {len(set(held))} full-text exclusion{'' if len(set(held)) == 1 else 's'} NOT recorded, the paper is still in the "
              f"wiki: {names(held)}. Take it out of the wiki first (`litwik removal`: topic pages, tables and index, then the "
              "source page), then import the decision again.")
    if skipped:
        print(f"import: {len(skipped)} decision{'' if len(skipped) == 1 else 's'} skipped, the work is already in the corpus and the "
              f"decision was not made on its full text: {names(skipped)}")
    if unknown:
        print(f"import: {unknown} decision{'' if unknown == 1 else 's'} for works the candidates table does not have")


def surname(name: str | None) -> str:
    """Family name from 'Mathis A' (PubMed style), 'Risto Näätänen' (OpenAlex style) or 'Turishcheva, Polina'."""
    if name and "," in name:
        return name.split(",", 1)[0].strip() or "?"
    parts = (name or "?").split()
    last = parts[-1].replace(".", "")
    if len(parts) > 1 and last.isupper() and len(last) <= 3:
        return " ".join(parts[:-1])
    return parts[-1]


def cut_audit(conn) -> dict | None:
    """In-scope rate among the random audit sample below the Jev cut (Wilson 95% interval), and the parked count it
    extrapolates to. None before a Jev shortlist has been applied and its audit sample screened."""
    row = conn.execute("SELECT value FROM meta WHERE key = 'jev_shortlist'").fetchone()
    if not row:
        return None
    cut = json.loads(row[0])["cut"]
    dec = [r[0] for r in conn.execute("SELECT decision FROM candidates WHERE audit = 1 AND audit_of = 'jev' AND score < ? "
                                      "AND decision IN ('include', 'exclude')", (cut,))]
    n, k = len(dec), dec.count("include")
    if not n:
        return None
    z, p = 1.96, k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    parked = conn.execute("SELECT count(*) FROM candidates WHERE status = 'parked' AND score < ?", (cut,)).fetchone()[0]
    return {"cut": cut, "n": n, "k": k, "p": p, "lo": max(0.0, centre - half), "hi": centre + half, "parked": parked}


def stop_rule(conn) -> list[str]:
    """What screening from the likeliest down found, round by round (screen.py): how many were read and found in scope,
    where reading stopped, and what the random sample of the unread papers (audit_of = 'stop') says was missed."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'screen_rounds'").fetchone() is None:
        return []
    from . import screen  # here, not at import: screen imports this module

    out = []
    for r in screen.status(conn, screen.facets.MODEL):
        said = f"screening round {r['round']} ({r['state']}): {r['read']} of {r['pool']} candidates read, {r['found']} in scope"
        if r["floor"] is not None:
            said += f", down to a probability of {r['floor']:.2f}"
        said += f"; {r['left']} left unread"
        if r["checked"]:
            said += (f"; check: {r['check_found']} of {r['checked']} sampled from the rest in scope, est. {r['missed']} missed "
                     f"(95% CI {r['missed_low']}-{r['missed_high']}), {r['share_missed']:.0%} of all in scope")
        if r["skipped"]:
            said += f"; {r['skipped']} got no decision"
        out.append(said)
    return out


def cmd_report(conn) -> None:
    q = lambda sql: conn.execute(sql).fetchall()  # noqa: E731
    print("status:", dict(q("SELECT status, count(*) FROM candidates GROUP BY status")))
    print("decision:", dict(q("SELECT decision, count(*) FROM candidates WHERE decision IS NOT NULL GROUP BY decision")))
    print("included works (one record each):",
          q("SELECT count(*) FROM candidates WHERE decision = 'include' AND duplicate_of IS NULL")[0][0],
          "| duplicate records:", dict(q("SELECT dup_relation, count(*) FROM candidates WHERE duplicate_of IS NOT NULL "
                                        "GROUP BY dup_relation")))
    audit = q("SELECT audit_of, decision, count(*) FROM candidates WHERE audit = 1 AND decision IS NOT NULL "
              "GROUP BY audit_of, decision")
    if audit:
        print("audit samples below a cut:", ", ".join(f"{a or '?'} {d} {n}" for a, d, n in audit))
    ca = cut_audit(conn)
    if ca:
        print(f"Jev cut {ca['cut']}: {ca['k']} of {ca['n']} audit papers included; est. {ca['p'] * ca['parked']:.0f} in-scope "
              f"(95% CI {ca['lo'] * ca['parked']:.0f}-{ca['hi'] * ca['parked']:.0f}) among {ca['parked']} parked")
    for line in stop_rule(conn):
        print(line)
    DISCOVERY.mkdir(exist_ok=True)
    cols = ["openalex", "doi", "pmid", "pmcid", "title", "year", "venue", "type", "cited_by", "first_author",
            "oa_status", "found_via", "round", "score", "status", "audit", "audit_of", "decision", "reason", "themes",
            "species", "areas", "paper_kind", "screened_by", "citekey", "updated", "duplicate_of", "dup_relation"]
    with (DISCOVERY / "candidates.jsonl").open("w", encoding="utf-8") as f:
        for r in conn.execute(f"SELECT {','.join(cols)} FROM candidates ORDER BY decision, cited_by DESC"):
            f.write(json.dumps(dict(r), ensure_ascii=False) + "\n")
    print(f"wrote {DISCOVERY / 'candidates.jsonl'}")


def cmd_map(conn) -> None:
    """Write wiki/field-map.md: what the screened-in literature looks like and how much is reachable."""
    inc = conn.execute("SELECT * FROM candidates WHERE decision = 'include' AND duplicate_of IS NULL").fetchall()
    dups = dict(conn.execute("SELECT dup_relation, count(*) FROM candidates WHERE duplicate_of IS NOT NULL "
                             "GROUP BY dup_relation").fetchall())
    exc = conn.execute("SELECT count(*) FROM candidates WHERE decision = 'exclude'").fetchone()[0]
    parked = conn.execute("SELECT count(*) FROM candidates WHERE status = 'parked'").fetchone()[0]
    pending = conn.execute("SELECT count(*) FROM candidates WHERE status = 'pending'").fetchone()[0]
    audit = dict(conn.execute("SELECT decision, count(*) FROM candidates WHERE audit = 1 AND decision IS NOT NULL "
                              "GROUP BY decision").fetchall())
    ca = cut_audit(conn)
    if ca:
        miss = ca["p"] * ca["parked"]
        audit_line = (f"- **Audit of the Jev cut** (in-scope probability at or above {ca['cut']}): {ca['k']} of {ca['n']} "
                      f"papers sampled at random below the cut were included ({ca['p']:.1%}). That puts about {miss:,.0f} "
                      f"in-scope papers (95% CI {ca['lo'] * ca['parked']:,.0f}-{ca['hi'] * ca['parked']:,.0f}) among the "
                      f"{ca['parked']:,} parked, so the included set holds about {len(inc) / (len(inc) + miss):.0%} of the "
                      "in-scope papers among all harvested candidates. The earlier estimate from the calibration sample is in "
                      "`discovery/calib-report.md`.")
    else:
        audit_line = (f"- **Audit of the cut:** of candidates sampled at random below the cut and screened so far, "
                      f"{audit.get('include', 0)} included vs {audit.get('exclude', 0)} excluded"
                      f"{' (borderline: ' + str(audit['borderline']) + ')' if audit.get('borderline') else ''}. "
                      "This estimates how much the cut loses. The in-scope estimate for the snowball pool is in "
                      "`discovery/calib-report.md`.")

    def tally(field: str) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for r in inc:
            for v in filter(None, (r[field] or "").split(";")):
                counts[v.strip()] = counts.get(v.strip(), 0) + 1
        return sorted(counts.items(), key=lambda kv: -kv[1])

    decades: dict[str, int] = {}
    for r in inc:
        d = f"{(r['year'] or 0) // 10 * 10}s" if r["year"] else "unknown"
        decades[d] = decades.get(d, 0) + 1
    kinds = dict(conn.execute("SELECT paper_kind, count(*) FROM candidates WHERE decision = 'include' "
                              "AND duplicate_of IS NULL GROUP BY paper_kind"))
    with_pmc = sum(1 for r in inc if r["pmcid"])
    oa = sum(1 for r in inc if r["oa_status"] and r["oa_status"] != "closed")
    today = time.strftime("%Y-%m-%d")
    lines = ["---", "type: meta", "title: Field map", f"created: {today}", f"updated: {today}", "tags: []", "---", "",
             "# Field map", "",
             "Generated by `litwik discover map` from the discovery candidates table (audit record: "
             "`discovery/candidates.jsonl`). It describes what the screened-in literature looks like and how much of it "
             "can be fetched automatically. Screening reads titles and abstracts only; inclusion is not a quality judgment.",
             "",
             "## Status",
             f"- **Included:** {len(inc)} works ({', '.join(f'{v} {k or 'unlabeled'}' for k, v in sorted(kinds.items(), key=lambda kv: -kv[1]))}).",
             *([f"- **Duplicates merged:** {sum(dups.values())} further records of included works point to the record "
                "kept for each work, the version of record where one exists "
                f"({', '.join(f'{v} {k}' for k, v in sorted(dups.items(), key=lambda kv: -kv[1]))}; "
                "`discovery/dedupe-report.md`)."] if dups else []),
             f"- **Excluded:** {exc}. **Parked below the screening cut:** {parked}. "
             f"**Awaiting screening:** {pending}.",
             audit_line,
             f"- **Reachable full text:** {with_pmc} of {len(inc)} have a PMC ID (XML text, often figures, fetched automatically); "
             f"{oa} are open access somewhere. The rest need a browser download for figures.",
             "", "## Included papers by theme", "", "| Theme | Papers |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in tally("themes")]
    lines += ["", "## By species", "", "| Species | Papers |", "|---|---|"] + [f"| {k} | {v} |" for k, v in tally("species")[:15]]
    lines += ["", "## By decade", "", "| Decade | Papers |", "|---|---|"] + [f"| {k} | {v} |" for k, v in sorted(decades.items())]
    lines += ["", "## Most-cited included papers per theme", ""]
    for theme, _ in tally("themes"):
        top = sorted((r for r in inc if theme in (r["themes"] or "").split(";")), key=lambda r: -(r["cited_by"] or 0))[:5]
        lines.append(f"**{theme}:** " + "; ".join(
            f"{surname(r['first_author'])} {r['year']}, *{r['title'][:90]}* (doi:{r['doi']}, cited {r['cited_by']})"
            for r in top))
        lines.append("")
    reasons = conn.execute("SELECT reason FROM candidates WHERE decision = 'exclude' ORDER BY random() LIMIT 8").fetchall()
    lines += ["## Sample exclusion reasons", ""] + [f"- {r[0]}" for r in reasons]
    (VAULT / "wiki" / "field-map.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote wiki/field-map.md: {len(inc)} included, {exc} excluded, {parked} parked, {pending} pending")


def main() -> int:
    parser = argparse.ArgumentParser(description="Map the field via OpenAlex.")
    parser.add_argument("step", choices=["seed", "query", "snowball", "abstracts", "authors", "prefilter", "batches", "import", "embed", "report",
                                         "map"])
    parser.add_argument("files", nargs="*")
    parser.add_argument("--size", type=int, default=80)
    parser.add_argument("--prefix", default="batch")
    parser.add_argument("--borderline", action="store_true", help="batch the borderline decisions for adjudication")
    parser.add_argument("--source", choices=["openalex", *sources.SEARCH], help="query: run only this source's searches")
    parser.add_argument("--limit", type=int, default=0, help="authors: at most this many records")
    parser.add_argument("--retry", action="store_true", help="authors: ask again about the records no source had a list for")
    parser.add_argument("--all", action="store_true", help="authors: every candidate record, not only the works in scope")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    conn.executescript(CANDIDATES_DDL + META_DDL + AUTHORS_DDL)  # a wiki that has never been built has no meta table yet
    migrate_candidates(conn)
    {"seed": cmd_seed, "snowball": cmd_snowball, "abstracts": cmd_abstracts,
     "prefilter": cmd_prefilter, "embed": cmd_embed,
     "report": cmd_report, "map": cmd_map}.get(args.step, lambda c: None)(conn)
    if args.step == "query":
        cmd_query(conn, args.source)
    if args.step == "authors":
        cmd_authors(conn, args.limit, args.retry, args.all)
    if args.step == "batches":
        cmd_batches(conn, args.size, args.prefix, args.borderline)
    if args.step == "import":
        files = args.files or sorted(str(p) for p in (KB_DIR / "decisions").glob("*.jsonl"))  # with none named: every decisions file
        if not files:
            print(f"import: no decision files in {KB_DIR / 'decisions'}. The screening agents write them there, one JSON object "
                  'per line: {"openalex": "W...", "decision": "include" | "exclude" | "borderline", "reason": "..."}')
        else:
            cmd_import(conn, files)
    return 0


if __name__ == "__main__":
    sys.exit(main())

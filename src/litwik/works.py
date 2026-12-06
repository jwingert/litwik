"""A wiki's included works: every paper screened into scope, whether or not it has been ingested.

The knowledge base indexes the full text of ingested papers only. The candidates table also holds the title,
abstract, embedding, tags and citation links of every included work, and this module serves them: the library's
wider list, "related works" for an open paper, and the citation links between works. Everything here reads; the
database is never written.

A work is named by its key in the candidates table (`openalex`: an OpenAlex ID such as W2937274403, or PMID:..., or
PPR:... for some preprints). An ingested work also has a citekey.

Authors. The candidates table records a work's first author; the table `work_authors` holds every author, in order and
as the source spells them (`litwik discover authors` fills it). A work is found by any of them. Names are text, not
people: "Dombeck DA" and "Daniel A. Dombeck" are both found by "Dombeck", and nothing merges or separates them.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import unicodedata

import numpy as np

from .common import connect
from .config import Wiki
from . import pdfs, status, workmap
from .search import embed_query

KEPT = "decision = 'include' AND duplicate_of IS NULL"  # one record per included work (dedupe.py)
BRIEF = ("openalex", "title", "first_author", "year", "venue", "type", "cited_by", "doi", "pmid", "citekey", "oa_status", "stage")
SHOWN_AUTHORS = 10  # names a list gives of a work: the first nine and the last of a longer list; one work in full gives all
PMCID = re.compile(r"(PMC)?(\d+)", re.I)
SORTS = {"cited": lambda w: -(w["cited_by"] or 0), "year": lambda w: -(w["year"] or 0), "title": lambda w: (w["title"] or "").lower()}


def name_words(text: str) -> list[str]:
    """A name as the words it is matched by: lower case, accents aside ('Jürgens U' -> ['jurgens', 'u'])."""
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z0-9]+", plain)


def names_match(authors: list[list[str]], asked: list[str]) -> bool:
    """Whether one of these authors has, for every word asked for, a word of the name that starts with it: 'schneider d'
    finds 'Schneider DM' and 'David M. Schneider'; 'li' finds Li and Lin, and not Oliver."""
    return any(all(any(word.startswith(t) for word in words) for t in asked) for words in authors)


def pmcid_of(value: object) -> str:
    """A PMC id as PMC and its digits ('pmc123' and '123' -> 'PMC123'); anything else -> ''."""
    found = PMCID.fullmatch(value) if isinstance(value, str) else None
    return f"PMC{found.group(2)}" if found else ""


def edge_key(row) -> str | None:
    """How cite_edges names a work: MED:<pmid>, or the record's own PPR: key for a preprint without a PMID."""
    if row["pmid"]:
        return f"MED:{row['pmid']}"
    return row["openalex"] if row["openalex"].startswith("PPR:") else None


class Works:
    def __init__(self, wiki: Wiki):
        self.wiki = wiki
        self._lock = threading.Lock()
        self._stamp: tuple | None = None
        self.kept: dict[str, dict] = {}       # included works by key, with their tags
        self.known: dict[str, dict] = {}      # every candidate by key: the short fields a citation list shows
        self.by_edge: dict[str, str] = {}     # cite_edges key -> candidate key
        self.by_doi: dict[str, str] = {}
        self.by_citekey: dict[str, str] = {}
        self._db_keys: dict[str, str] = {}    # the citekeys the candidates table records
        self._indexed: set[str] = set()       # the citekeys the index holds (the papers table)
        self._ahead: dict[str, str] = {}      # work -> the citekey reserved for it by `litwik ahead` (no source page yet)
        self._pages: tuple | None = None      # the source pages and raw files the status was last read from
        self.cites: dict[str, list[str]] = {}
        self.cited_by: dict[str, list[str]] = {}
        self.ids: list[str] = []              # rows of the embedding matrix
        self.row: dict[str, int] = {}
        self.matrix = np.zeros((0, 0), dtype="float32")
        self.xy: dict[str, tuple[float, float]] = {}  # each placed work's spot on the map (workmap.py)

    # ------------------------------------------------------------------ loading
    def _tags_file(self):
        return self.wiki.root / "discovery" / "facet-tags.jsonl"

    def _current(self) -> "Works":
        """Reload when the database or the tags file has changed since the last look, and read each work's status
        again when the wiki's source pages or the files under raw/papers/ have."""
        stamp = tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in (self.wiki.db_path, self._tags_file()))
        pages = pdfs.papers(self.wiki)
        names = frozenset(pdfs._names(self.wiki.root / "raw" / "papers") | pdfs._names(self.wiki.fulltext_dir))
        mark = (tuple((p["citekey"], p["openalex"], p["doi"]) for p in pages), names)
        with self._lock:
            if stamp != self._stamp:
                self._load()
                self._stamp, self._pages = stamp, None
            if mark != self._pages:
                self._read_pages(pages, names)
                self._pages = mark
        return self

    def _read_pages(self, pages: list[dict], names: frozenset[str]) -> None:
        """Each work's citekey and stage (status.py): in scope only, full text on disk, searchable, in the wiki.

        The candidates table records a citekey only once `discover seed` or `status sync` has run since the work's
        page was written, so the pages themselves are asked too: a page names its work by its OpenAlex id, or by its
        DOI. A work is in the wiki when it has a source page, searchable when the index holds it, and has its full
        text on disk when raw/papers/ holds a file under its citekey."""
        self.by_citekey = {}
        for key, work in self.kept.items():
            work["citekey"] = self._db_keys.get(key)
            if work["citekey"]:
                self.by_citekey[work["citekey"]] = key
        placed = status.place(pages, {key: work["doi"] or "" for key, work in self.kept.items()})[0]
        for citekey, key in placed.items():
            if citekey not in self.by_citekey and not self.kept[key]["citekey"]:
                self.kept[key]["citekey"] = citekey
                self.by_citekey[citekey] = key
        for key, citekey in self._ahead.items():  # fetched ahead of the wiki: the name reserved for the work
            if key in self.kept and not self.kept[key]["citekey"] and citekey not in self.by_citekey:
                self.kept[key]["citekey"] = citekey
                self.by_citekey[citekey] = key
        on_page = {p["citekey"] for p in pages}
        for work in self.kept.values():
            citekey = work["citekey"] or ""
            fulltext = status.files_of(names, citekey)[0] if citekey else ""
            work["stage"] = status.stage_of(citekey in on_page, citekey in self._indexed, fulltext)

    def _load(self) -> None:
        self.kept, self.known, self.by_edge, self.by_doi, self.by_citekey, self._db_keys = {}, {}, {}, {}, {}, {}
        self._indexed, self._ahead = set(), {}
        self.cites, self.cited_by, self.ids, self.row = {}, {}, [], {}
        self.matrix = np.zeros((0, 0), dtype="float32")
        self.xy = {}
        self.with_authors = 0
        if not self.wiki.db_path.exists():
            return
        conn = connect(self.wiki.db_path)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "candidates" not in tables:
            return
        if "papers" in tables:
            self._indexed = {r[0] for r in conn.execute("SELECT citekey FROM papers")}
        if "ahead" in tables:
            self._ahead = dict(conn.execute("SELECT openalex, citekey FROM ahead WHERE citekey IS NOT NULL").fetchall())
        for r in conn.execute("SELECT openalex, doi, pmid, pmcid, title, year, first_author, venue, type, cited_by, citekey, "
                              "oa_status, decision, duplicate_of FROM candidates"):
            work = dict(r) | {"pmcid": pmcid_of(r["pmcid"])}
            self.known[r["openalex"]] = work
            key = edge_key(r)
            if key:
                self.by_edge.setdefault(key, r["openalex"])
            if r["decision"] == "include" and r["duplicate_of"] is None:
                self.kept[r["openalex"]] = work | {"tags": [], "basis": ""}
                if r["doi"]:
                    self.by_doi[r["doi"].lower()] = r["openalex"]
                if r["citekey"]:
                    self._db_keys[r["openalex"]] = r["citekey"]
        for r in conn.execute("SELECT openalex, doi FROM candidates WHERE doi != ''"):  # a kept record wins a shared DOI
            self.by_doi.setdefault(r["doi"].lower(), r["openalex"])
        if "work_authors" in tables:  # every author of a work, where the first author is all the candidates table has
            for key, names in conn.execute("SELECT openalex, authors FROM work_authors"):
                if key in self.kept:
                    try:
                        self.kept[key]["authors"] = [str(n) for n in json.loads(names or "[]")]
                    except ValueError:
                        pass
        for work in self.kept.values():
            if work.get("authors"):
                self.with_authors += 1
            else:
                work["authors"] = [work["first_author"]] if work["first_author"] else []
            work["_names"] = [name_words(name) for name in work["authors"]]  # what a search by author reads
        if self._tags_file().exists():
            with self._tags_file().open(encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        rec = json.loads(line)
                        if rec.get("openalex") in self.kept:
                            self.kept[rec["openalex"]] |= {"tags": sorted(rec.get("tags") or {}), "basis": rec.get("basis", "")}
        if "cite_edges" in tables:
            for citing, cited in conn.execute("SELECT citing, cited FROM cite_edges"):
                self.cites.setdefault(citing, []).append(cited)
                self.cited_by.setdefault(cited, []).append(citing)
        if "cand_emb" in tables:
            vecs = []
            for key, blob in conn.execute(f"SELECT e.openalex, e.vec FROM cand_emb e JOIN candidates c ON c.openalex = e.openalex "
                                          f"WHERE e.model = ? AND c.{KEPT.replace(' AND ', ' AND c.')}", (self.wiki.embed_model,)):
                self.ids.append(key)
                vecs.append(np.frombuffer(blob, dtype="float32"))
            if vecs:
                m = np.vstack(vecs)
                self.matrix = m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)
                self.row = {key: i for i, key in enumerate(self.ids)}
        self.xy = workmap.read(conn)

    # ------------------------------------------------------------------ shaping
    @staticmethod
    def _brief(work: dict, score: float | None = None) -> dict:
        out = {k: work.get(k) for k in BRIEF}
        out["id"] = out.pop("openalex")
        out["tags"] = work.get("tags", [])
        names = work.get("authors") or ([work["first_author"]] if work.get("first_author") else [])
        out["authors"] = names if len(names) <= SHOWN_AUTHORS else [*names[:SHOWN_AUTHORS - 1], names[-1]]
        out["n_authors"] = len(names)
        out["status"] = ("included" if work.get("decision") == "include" and work.get("duplicate_of") is None
                         else "duplicate" if work.get("duplicate_of") else work.get("decision") or "not screened")
        if score is not None:
            out["score"] = round(float(score), 4)
        return out

    # ------------------------------------------------------------------ lookups
    def counts(self) -> dict:
        s = self._current()
        stages = {stage: sum(w.get("stage") == stage for w in s.kept.values()) for stage in status.STAGES}
        return {"included": len(s.kept), "ingested": stages["wiki"], "with_embedding": len(s.ids),
                "candidates": len(s.known), "stages": stages, "with_authors": s.with_authors}

    def tag_counts(self) -> list[dict]:
        s, counts = self._current(), {}
        for w in s.kept.values():
            for t in w["tags"]:
                counts[t] = counts.get(t, 0) + 1
        return [{"tag": t, "count": n} for t, n in sorted(counts.items(), key=lambda x: (x[0].split("/")[0], -x[1]))]

    def listing(self, q: str = "", contains: str = "", tags: list[str] | None = None, year_from: int = 0,
                year_to: int = 9999, ingested: bool | None = None, kind: str = "", sort: str = "",
                limit: int = 50, offset: int = 0, pdf: str = "", stage: str = "", author: str = "") -> dict:
        """Included works, filtered. With `q` they are ranked by how close their title and abstract are to it
        (embedding similarity); otherwise sorted by `sort`: cited (default), year or title.

        `contains` keeps the works with this text in the title or the journal, or with an author of that name;
        `author` the works with an author whose name has, for each word given, a word starting with it, accents aside
        (any author once `litwik discover authors` has filled the lists in; the first author until then).

        `stage` keeps the works that stand at one stage (status.py): scope, fulltext, search or wiki.
        `pdf="missing"` keeps the papers read in full text whose PDF the wiki does not have yet (pdfs.py). Each comes
        with `pdf`: the links to get it and whether its figures are images already. Unless another order is asked
        for, the papers the topic pages cite most come first: the PDFs the wiki would gain most from.
        `pdf="fulltext"` keeps the works known by abstract only (stage scope), each with `fulltext`: the links to get
        it and how many calls on the lab server asked for it; most requested first, then most cited, unless `q` ranks
        them by similarity or `sort` is given."""
        s = self._current()
        needle, want, who = contains.strip().lower(), set(tags or []), name_words(author)
        named = name_words(contains)
        need = pdfs.library(self.wiki) if pdf == "missing" else None
        requests: dict[str, int] | None = None
        if pdf == "fulltext":
            from . import runs, usage

            served = runs.read(self.wiki)["settings"]["runs"]["queue_requested_from"]
            requests = {}
            for key, n in usage.Usage().requests(served).items():
                if key in s.known:
                    key = s.known[key]["duplicate_of"] or key
                    requests[key] = requests.get(key, 0) + n
            oa = pdfs.open_access(self.wiki)

        def keep(w: dict) -> bool:
            return ((requests is None or w.get("stage") == "scope")
                    and (not want or want <= set(w["tags"])) and year_from <= (w["year"] or 0) <= year_to
                    and (ingested is None or (w.get("stage") == "wiki") == ingested) and (not kind or w["type"] == kind)
                    and (need is None or w["citekey"] in need) and (stage not in status.STAGES or w.get("stage") == stage)
                    and (not needle or needle in f"{w['title']} {w['venue']}".lower() or (named and names_match(w["_names"], named)))
                    and (not who or names_match(w["_names"], who)))

        def brief(w: dict, score: float | None = None) -> dict:
            out = self._brief(w, score) | ({} if need is None else {"pdf": need[w["citekey"]]})
            if requests is not None:
                item = {"doi": w["doi"] or "", "pmcid": w["pmcid"], "pmid": str(w["pmid"] or "")}
                out["fulltext"] = {"links": pdfs.links(item, oa), "requests": requests.get(w["openalex"], 0)}
            return out

        if q.strip() and len(s.ids):
            scores = s.matrix @ embed_query(q.strip(), self.wiki.embed_model).astype("float32")
            ranked = [(s.ids[i], scores[i]) for i in np.argsort(-scores)]
            hits = [(k, sc) for k, sc in ranked if keep(s.kept[k])]
            return {"total": len(hits), "ranked_by": "similarity",
                    "items": [brief(s.kept[k], sc) for k, sc in hits[offset:offset + limit]]}
        by_use = need is not None and sort not in SORTS
        by_requests = requests is not None and sort not in SORTS
        if by_use:
            order = lambda w: need[w["citekey"]]["rank"]
        elif by_requests:
            order = lambda w: (-requests.get(w["openalex"], 0), -(w["cited_by"] or 0))
        else:
            order = SORTS.get(sort, SORTS["cited"])
        hits = sorted((w for w in s.kept.values() if keep(w)), key=order)
        ranked_by = "use" if by_use else "requests" if by_requests else sort if sort in SORTS else "cited"
        return {"total": len(hits), "ranked_by": ranked_by,
                "items": [brief(w) for w in hits[offset:offset + limit]]}

    def map(self) -> dict:
        """The map of the works in scope (workmap.py): each placed work as a point with what the map shows of it.

        `unplaced` counts the works that have an embedding and no place yet: the layout is older than they are."""
        s = self._current()
        points = [{"id": key, "x": xy[0], "y": xy[1], "title": w["title"] or "", "author": w["first_author"] or "", "year": w["year"],
                   "type": w["type"] or "", "stage": w.get("stage") or "scope", "citekey": w.get("citekey"), "tags": w["tags"]}
                  for key, xy in s.xy.items() if (w := s.kept.get(key))]
        return {"points": points, "unplaced": sum(key not in s.xy for key in s.ids), "with_embedding": len(s.ids)}

    def map_match(self, q: str = "", top: int = 100, **filters) -> dict:
        """Which works the Library's filters keep, for the map to light up: their keys. With `q`, the `top` closest
        of them, closest first."""
        found = self.listing(q=q, limit=top if q.strip() else len(self._current().kept) + 1, **filters)
        return {"total": found["total"], "ranked_by": found["ranked_by"], "ids": [w["id"] for w in found["items"]]}

    def get(self, key: str) -> dict | None:
        """One work in full: abstract, how it was screened, tags and links. Any candidate can be read this way."""
        s = self._current()
        if key not in s.known:
            return None
        conn = connect(self.wiki.db_path)
        r = conn.execute("SELECT * FROM candidates WHERE openalex = ?", (key,)).fetchone()
        work = s.kept.get(key) or s.known[key]
        links = {}
        if r["doi"]:
            links["doi"] = f"https://doi.org/{r['doi']}"
        if r["pmid"]:
            links["pubmed"] = f"https://pubmed.ncbi.nlm.nih.gov/{r['pmid']}/"
        if r["pmcid"]:  # stored with or without the PMC prefix
            links["pmc"] = f"https://pmc.ncbi.nlm.nih.gov/articles/PMC{r['pmcid'].upper().removeprefix('PMC')}/"
        if key.startswith("W"):
            links["openalex"] = f"https://openalex.org/{key}"
        if r["oa_pdf"]:
            links["open_access_pdf"] = r["oa_pdf"]
        return self._brief(work) | {
            "authors": work.get("authors") or ([work["first_author"]] if work.get("first_author") else []),
            "abstract": r["abstract"] or "", "pmcid": r["pmcid"], "links": links, "basis": work.get("basis", ""),
            "screening": {"decision": r["decision"], "reason": r["reason"], "by": r["screened_by"], "themes": r["themes"],
                          "duplicate_of": r["duplicate_of"], "relation": r["dup_relation"]},
            "has_embedding": key in s.row,
            "n_cites": len(s.cites.get(edge_key(r) or "", [])), "n_cited_by": len(s.cited_by.get(edge_key(r) or "", []))}

    def similar(self, key: str, k: int = 20) -> list[dict] | None:
        """The included works closest to this one by title-and-abstract embedding."""
        s = self._current()
        if key not in s.known:
            return None
        if key in s.row:
            vec = s.matrix[s.row[key]]
        else:
            try:
                blob = connect(self.wiki.db_path).execute("SELECT vec FROM cand_emb WHERE openalex = ? AND model = ?",
                                                          (key, self.wiki.embed_model)).fetchone()
            except sqlite3.OperationalError:
                blob = None
            if blob is None or not len(s.ids):
                return []
            vec = np.frombuffer(blob[0], dtype="float32")
            vec = vec / max(float(np.linalg.norm(vec)), 1e-9)
        if not len(s.ids):
            return []
        scores = s.matrix @ vec
        order = [i for i in np.argsort(-scores) if s.ids[i] != key][:k]
        return [self._brief(s.kept[s.ids[i]], scores[i]) for i in order]

    def citations(self, key: str) -> dict | None:
        """Works this one cites and works citing it, as far as the citation links collected in discovery reach."""
        s = self._current()
        if key not in s.known:
            return None
        ek = edge_key(s.known[key])

        def resolve(keys: list[str]) -> list[dict]:
            found = [s.kept.get(c) or s.known[c] for c in {s.by_edge[x] for x in keys if x in s.by_edge}]
            return [self._brief(w) for w in sorted(found, key=lambda w: (w.get("decision") != "include", -(w["year"] or 0)))]

        cites, cited_by = s.cites.get(ek or "", []), s.cited_by.get(ek or "", [])
        return {"cites": resolve(cites), "cited_by": resolve(cited_by),
                "unresolved": {"cites": sum(x not in s.by_edge for x in cites), "cited_by": sum(x not in s.by_edge for x in cited_by)}}

    def years(self) -> tuple[int, int] | None:
        """The earliest and latest year among the included works."""
        found = [w["year"] for w in self._current().kept.values() if w["year"]]
        return (min(found), max(found)) if found else None

    def for_citekey(self, citekey: str) -> str | None:
        return self._current().by_citekey.get(citekey)

    def for_doi(self, doi: str) -> dict | None:
        s = self._current()
        key = s.by_doi.get((doi or "").lower())
        return self._brief(s.kept.get(key) or s.known[key]) if key else None


# ------------------------------------------------------------------------------------------------- for agents
STAGE_MEANS = {
    "scope": "screened into scope and known by title, abstract and tags only: not read, its text cannot be searched or quoted",
    "fulltext": "its full text is on disk but not indexed yet",
    "search": "its full text is indexed: search_literature finds its passages, and they can be quoted",
    "wiki": "it has a source page in the wiki (and its full text is indexed when the page was read from XML)",
}
ROW = ("id", "citekey", "title", "authors", "year", "venue", "cited_by", "stage", "tags")  # what a list gives of a work


def author_line(names: list[str], total: int | None = None) -> str:
    """Authors in one line: all of up to four, else the first two, the last (often the senior author) and how many."""
    total = total or len(names)
    if total <= 4 and len(names) == total:
        return ", ".join(names)
    return f"{', '.join(names[:2])} ... {names[-1]} ({total} authors)" if names else ""


class LibraryTools:
    """What an agent can ask of the Library: every work screened into scope, whichever layers hold it (status.py).
    The MCP server (server.py) and the app's chat (agents.py) publish these methods; a method's docstring is the
    description an agent reads, so it says what the tool is for and what it is not."""

    TOOLS = ("library_overview", "list_works", "search_works", "get_work", "similar_works")

    def __init__(self, works: Works):
        self.works = works

    def tools(self) -> list:
        return [getattr(self, name) for name in self.TOOLS]

    @staticmethod
    def _row(work: dict) -> dict:
        row = {k: work.get(k) for k in ROW} | ({"score": work["score"]} if "score" in work else {})
        return row | {"authors": author_line(work.get("authors") or [], work.get("n_authors"))}

    def library_overview(self) -> dict:
        """THE LIBRARY. How many works are in scope and how far each has come: known by title and abstract only, full
        text on disk, searchable, in the wiki. Also the tags in use with how many works carry each, and the years
        covered. Best for: how big the literature in scope is, how much of it has been read, and which tags
        list_works and search_works can be narrowed by. The Library is wider than the papers the search reads: most
        works in it are known by title and abstract only. `with_all_authors` says for how many works every author
        is recorded; the others are found by their first author only."""
        counts = self.works.counts()
        years = self.works.years()
        return {"works_in_scope": counts["included"], "by_stage": counts["stages"], "stages": STAGE_MEANS,
                "years": list(years) if years else None, "tags": self.works.tag_counts(),
                "with_all_authors": counts["with_authors"], "records_screened": counts["candidates"]}

    def list_works(self, contains: str = "", author: str = "", tags: list[str] | None = None, year_from: int = 0,
                   year_to: int = 9999, stage: str = "", sort: str = "cited", limit: int = 20, offset: int = 0) -> dict:
        """THE LIBRARY. List the works in scope by what is recorded about them: `contains` (words in the title, an
        author's name or the journal), `author` (a name of any of its authors, first to last: each word given must
        start a word of the name, accents aside, so 'schneider' or 'schneider d' finds both 'Schneider DM' and 'David
        M. Schneider', which is how two sources write one person; a surname alone is the safe thing to give), `tags` (all
        of them, such as ['species/mouse', 'state/arousal']), `year_from` and `year_to`, and `stage`: one of scope
        (known by title and abstract only), fulltext (text on disk, not indexed), search (indexed, its passages can
        be searched), wiki (has a source page). Sorted by `sort`: cited (most cited first), year (newest first) or
        title. Returns `total`, the number that match, and up to `limit` of them (40 at most) from `offset`: id,
        citekey when it has one, title, authors (all of up to four, else the first two, the last and the count; get_work
        gives every name), year, journal, citations, stage and tags. Best for: which works by an author, a lab's
        senior author or a journal are in scope, how many there are on something, what has not been read yet. It
        matches words exactly, and a name is text: two people who share a surname are both found. To find works by
        topic use search_works. It returns no text of a paper."""
        found = self.works.listing(contains=contains, author=author, tags=tags, year_from=year_from, year_to=year_to,
                                   stage=stage if stage in status.STAGES else "", sort=sort,
                                   limit=max(1, min(int(limit), 40)), offset=max(0, int(offset)))
        return {"total": found["total"], "sorted_by": found["ranked_by"], "offset": max(0, int(offset)),
                "items": [self._row(w) for w in found["items"]]} | (
                   {} if not stage or stage in status.STAGES else {"note": f"no stage '{stage}': use one of {', '.join(status.STAGES)}"})

    def search_works(self, query: str, k: int = 10, tags: list[str] | None = None, stage: str = "",
                     year_from: int = 0, year_to: int = 9999) -> list[dict]:
        """THE LIBRARY, by topic. Works in scope ranked by how close their title and abstract are to the query,
        including the many not read in full. Best for: whether the literature in scope has work on something the
        full-text search does not find, and what to read next. `tags`, `stage`, `year_from` and `year_to` narrow it
        as in list_works. Returns titles with each work's stage, not passages: a work at the stage scope or fulltext
        cannot be quoted, only named."""
        found = self.works.listing(q=query, tags=tags, stage=stage if stage in status.STAGES else "", year_from=year_from,
                                   year_to=year_to, limit=max(1, min(int(k), 30)))
        return [self._row(w) for w in found["items"]]

    def get_work(self, work_id: str) -> dict:
        """THE LIBRARY. One work in scope by the id list_works or search_works returns: every author, abstract, tags,
        stage, links and how it was screened. The abstract is all there is to read of a work that is not indexed."""
        return self.works.get(work_id) or {"error": f"no work {work_id}"}

    def similar_works(self, work_id: str, k: int = 10) -> list[dict]:
        """THE LIBRARY. The works in scope closest to this one by title and abstract, each with its stage."""
        return [self._row(w) for w in self.works.similar(work_id, max(1, min(int(k), 30))) or []]

"""A wiki's knowledge base as one object: the nine lookups that agents and the app use.

`Kb(wiki)` binds them to one wiki, so a process can hold several (service.py). The MCP server (server.py)
registers these methods as its tools, and the HTTP service returns the same results as JSON. Every method
returns verbatim text with stable passage IDs (`<citekey>#p12`, `#fig2`, `#figS4`) and short citations, so
answers can be checked against raw/ and cited precisely. The corpus is local: a miss here means "not in
this corpus", not "never published".
"""

from __future__ import annotations

import io
import re

from mcp.server.mcpserver import Image
from PIL import Image as PILImage  # at import, not in a tool thread: see search.py

from . import owntext, paperindex, vectors
from .common import connect, figure_path
from .config import Wiki
from .search import coverage, has_wiki_layer, hydrate, rerank_scores, search, wiki_hydrate

# A claim that passed both checks. Anything that serves claim rows filters on this (or reads the verified_claims
# view, which has the same condition): flagged claims never reach the wiki or an answer.
VERIFIED_CLAIM = "verified_span = 1 AND verified_support = 1"

CITATION = re.compile(r"\b([A-Z][A-Za-z'\-]+)(?: et al\.?| (?:and|&) [A-Z][A-Za-z'\-]+)?,? \(?((?:19|20)\d{2})[a-z]?\)?")


def _brief(hit: dict, chars: int | None = None) -> dict:
    text = hit["text"] if chars is None else hit["text"][:chars]
    if hit.get("layer") == "wiki":  # a section of one of the wiki's own pages: synthesis, not a source to cite
        return {"pid": hit["pid"], "layer": "wiki", "type": hit["type"], "page": hit["page"], "title": hit["title"],
                "section": hit["section"], "text": text, "score": round(hit.get("score", 0), 4)}
    out = {"pid": hit["pid"], "layer": "paper", "cite": hit["cite"], "journal": hit["journal"], "doi": hit["doi"],
           "kind": hit["kind"], "section": hit["section"], "text": text, "score": round(hit.get("score", 0), 4)}
    if hit.get("label"):
        out["label"] = hit["label"]
    if hit.get("image"):
        out["image"] = hit["image"]
    if hit.get("figures_mentioned"):
        out["figures_mentioned"] = hit["figures_mentioned"]
    if hit.get("cites"):
        out["cites"] = hit["cites"]
    if hit.get("boosted"):
        out["boosted"] = hit["boosted"]
    if hit.get("in_wiki") is False:  # said only when it is so: the paper was indexed ahead of the wiki (ahead.py)
        out["in_wiki"] = False
    return out


def _whole(value, low: int, high: int, name: str) -> int:
    """`value` as a whole number held to low..high. A bool, or anything int() cannot read exactly (3.5, "many"), is
    refused: the tools take their arguments from agents and from lab members, not only from litwik's own app."""
    if isinstance(value, bool):
        raise ValueError(f"{name} is a whole number")
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name} is a whole number") from None
    if not isinstance(value, str) and n != value:
        raise ValueError(f"{name} is a whole number")
    return max(low, min(high, n))


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z(])", " ".join(text.split()))
    return [s for s in parts if len(s.split()) >= 5]


class _Reranker:
    """The wiki's cross-encoder, with GPU calls taken one at a time (search.rerank_scores)."""

    def __init__(self, model: str):
        self.model = model

    def predict(self, pairs, batch_size: int | None = None):
        return rerank_scores(pairs, self.model, batch_size)


class Kb:
    TOOLS = ("search_literature", "get_passage", "get_paper", "get_figure", "find_citations", "check_draft", "related_papers", "list_papers", "corpus_stats")

    def __init__(self, wiki: Wiki):
        self.wiki = wiki

    def conn(self):
        return connect(self.wiki.db_path)

    def search(self, query: str, **options) -> list[dict]:
        hits = search(query, wiki=self.wiki, **options)
        if not self.wiki.builds_wiki():  # a search-only wiki has no papers "outside the wiki": none of its papers has a page
            for h in hits:
                h.pop("in_wiki", None)
        return hits

    def reranker(self) -> _Reranker:
        return _Reranker(self.wiki.rerank_model)

    def tools(self) -> list:
        """The methods agents call, in the order the MCP server lists them."""
        return [getattr(self, name) for name in self.TOOLS]

    def search_literature(self, query: str, k: int = 8, papers: list[str] | None = None,
                          kinds: list[str] | None = None, layer: str = "both",
                          page_types: list[str] | None = None, filters: dict | None = None,
                          boost: dict | None = None) -> list[dict]:
        """Hybrid search (BM25 + embeddings) over the papers' full text, figure legends, tables and
        supplements, and over the wiki's own pages.

        Each hit says its `layer`. A "paper" hit is a verbatim passage with its passage ID, short citation,
        section, the references it cites, figures it mentions, and an image path for figure legends: quote it
        exactly and cite it as (cite, pid). A "wiki" hit is one section of a wiki page (ID wiki:<page>#<section>,
        with the page's `type` and `title`): the wiki's synthesis, the way to find the page on a topic. Read
        the page, and cite the papers it cites, never the page.
        Best for, by layer: the wiki layer to get oriented, to see what is already concluded on a topic, its
        recorded contradictions and open questions, and which papers matter; the paper layer for exact findings,
        numbers, methods, wording to quote, and anything you state as a finding or cite.
        `layer` is "both" (default), "paper" or "wiki". `papers` limits to citekeys and `kinds` to any of
        abstract, body, figure, table, supplement (either makes it a search of the papers only); `page_types`
        limits wiki hits to page types such as concept, debate, hub, source.
        Say in the query what study you mean: species, area, preparation, what was done. Passages are found by
        what they say and by which paper they are from.
        A hit is one paragraph. When it does not settle the question by itself (it points at something it does not
        name, or gives a result without its condition, comparison or sample), read around it with get_passage
        (`context` 2 or 3), or search again with `papers` set to that paper, before you state anything from it.
        `boost` puts papers with some tags a little forward, such as {"species": ["mouse"], "area": ["a1"]}: the
        safe way to say what you care about, because nothing is left out. `filters` takes the same and searches
        only papers that match (any value in a field, every field; "year_from" and "year_to" are fields too): use
        it when a hit outside is useless, since papers' tags can be incomplete, and search again without it before
        saying that nothing was found. Neither is applied unless you ask. Fields are species, area, state, cell,
        mod and method; corpus_stats lists the tags, and an unknown one is an error that lists them.
        A hit with "in_wiki": false is from a paper indexed ahead of the wiki: its text is the paper's own and can
        be quoted and cited by passage ID, but the paper has no source page, no verified claims and no place in the
        wiki's pages. When writing or checking a wiki page, which may cite only papers that have a source page, pass
        filters={"in_wiki": true}; {"in_wiki": false} gives only the papers the wiki has not read.
        Absence here means absent from this corpus only.
        """
        k = _whole(k, 1, 50, "k")
        if papers is not None and len(papers) > 50:
            raise ValueError("at most 50 papers")
        if layer not in ("both", "paper", "wiki"):
            return [{"error": "layer is 'both', 'paper' or 'wiki'"}]
        try:
            hits = self.search(query, k=k, paper=papers, kind=kinds, rerank=True, layer=layer, page_type=page_types,
                               filters=filters, boost=boost)
        except paperindex.FilterError as exc:
            return [{"error": str(exc)}]
        return [_brief(h) for h in hits]

    def search_filters(self) -> dict:
        """What a search can be limited to or boosted by: {"fields": {field: {tag: papers}}, "years": [first, last],
        "in_wiki": {"true": papers with a source page, "false": papers indexed ahead of the wiki}}."""
        conn = self.conn()
        first_last = paperindex.years(conn)
        return {"fields": paperindex.fields(conn), "years": list(first_last) if first_last else None} | (
            {"in_wiki": paperindex.wiki_counts(conn)} if self.wiki.builds_wiki() else {})  # (a search-only wiki has no such split)

    def get_passage(self, pid: str, context: int = 1) -> list[dict]:
        """A passage by ID plus `context` neighboring passages on each side, in document order: the way to read
        what a search hit leans on (what "this effect" refers to, the condition or group a result belongs to, the
        control in the next paragraph). A wiki section's ID (wiki:<page>#<section>) gives that section with its neighbours on the same page.
        A passage of kind "review" (a peer-review file, a reply to the reviewers, a reporting form) is not the paper's
        own text and is never quoted as the paper's words; one of kind "back" is back matter (funding, data
        statements). Neither is found by a search."""
        conn = self.conn()
        if pid.startswith("wiki:"):
            if not has_wiki_layer(conn):
                return [{"error": f"no passage {pid}: this knowledge base has no wiki pages indexed (litwik wikiindex)"}]
            row = conn.execute("SELECT id, page, ord FROM wiki_sections WHERE pid = ?", (pid,)).fetchone()
            if row is None:
                return [{"error": f"no passage {pid}"}]
            ids = [r[0] for r in conn.execute("SELECT id FROM wiki_sections WHERE page = ? AND ord BETWEEN ? AND ? ORDER BY ord",
                                              (row["page"], row["ord"] - context, row["ord"] + context))]
            return [_brief(h) | {"target": h["pid"] == pid} for h in wiki_hydrate(conn, ids)]
        row = conn.execute("SELECT id, citekey, ord FROM passages WHERE pid = ?", (pid,)).fetchone()
        if row is None:
            return [{"error": f"no passage {pid}"}]
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM passages WHERE citekey = ? AND ord BETWEEN ? AND ? ORDER BY ord",
            (row["citekey"], row["ord"] - context, row["ord"] + context))]
        return [_brief(h) | {"target": h["pid"] == pid} for h in hydrate(conn, ids, self.wiki.root / "raw" / "assets")]

    def get_paper(self, citekey: str) -> dict:
        """Bibliographic data, abstract, figure list, wiki page and in-corpus citation links for one paper.
        "in_wiki": false and no "wiki_page" mean the paper was indexed ahead of the wiki: its text can be searched
        and quoted, but no source page has been written about it. (In a search-only wiki no paper has one.)"""
        conn = self.conn()
        p = conn.execute("SELECT * FROM papers WHERE citekey = ?", (citekey,)).fetchone()
        if p is None:
            return {"error": f"no paper {citekey}; try list_papers"}
        abstract = [r[0] for r in conn.execute(
            "SELECT text FROM passages WHERE citekey = ? AND kind = 'abstract' ORDER BY ord", (citekey,))]
        figs = [{"id": r["pid"], "label": r["label"], "legend_start": r["text"][:160], "has_image": bool(r["image"])}
                for r in conn.execute("SELECT pid, label, text, image FROM passages WHERE citekey = ? AND kind = 'figure' "
                                      "ORDER BY ord", (citekey,))]
        cites = [r[0] for r in conn.execute("SELECT DISTINCT target FROM refs WHERE citekey = ? AND target IS NOT NULL", (citekey,))]
        cited_by = [r[0] for r in conn.execute("SELECT DISTINCT citekey FROM refs WHERE target = ?", (citekey,))]
        n_refs = conn.execute("SELECT count(*) FROM refs WHERE citekey = ?", (citekey,)).fetchone()[0]
        return {**{k: p[k] for k in p.keys()}, "abstract": abstract, "figures": figs, "n_references": n_refs,
                "cites_in_corpus": cites, "cited_by_in_corpus": cited_by, "in_wiki": bool(p["source_page"]),
                "wiki_page": str(self.wiki.root / p["source_page"]) if p["source_page"] else None}

    def get_figure(self, figure_id: str) -> list:
        """A figure's legend and image, by ID such as 'schneider-2014-corollary-discharge#fig2' or '#figS4'.

        Returns the legend (verbatim) and the image, downscaled for display. Figures without an image
        file in raw/assets (see wiki/pdf-checklist.md) return the legend only.
        """
        conn = self.conn()
        row = conn.execute("SELECT p.pid, p.label, p.text, p.image, pa.cite FROM passages p JOIN papers pa "
                           f"ON pa.citekey = p.citekey WHERE p.pid = ? AND {owntext.figures('p.')}",
                           (figure_id,)).fetchone()
        if row is None:
            return [f"No figure {figure_id}. Use get_paper(citekey) to list figure IDs."]
        path = figure_path(row["image"], self.wiki.root / "raw" / "assets")  # stored relative, or an older absolute path
        head = f"{row['cite']}, {row['label'] or row['pid']} ({row['pid']})\nImage file: {path or 'none'}\n\n{row['text']}"
        if path is None or not path.is_file():
            return [head]
        im = PILImage.open(path).convert("RGB")
        im.thumbnail((1600, 1600))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=85)
        return [head, Image(data=buf.getvalue(), format="jpeg")]

    def find_citations(self, statement: str, k: int = 5, in_wiki: bool | None = None) -> list[dict]:
        """Best-fit citations for a statement: the strongest passage from each matching paper.

        Use for 'what should I cite for this?' and 'has this been done?'. Each result gives the paper,
        the supporting passage verbatim and its ID. Read the passage before citing it: high rank means
        topical match, not proof of support.
        `in_wiki=true` keeps it to papers that have a source page, which is all a wiki page may cite; a result
        marked "in_wiki": false is from a paper indexed ahead of the wiki. Not given, every indexed paper counts.
        """
        k = _whole(k, 1, 50, "k")
        hits = self.search(statement, k=40, rerank=True, filters=None if in_wiki is None else {"in_wiki": bool(in_wiki)})
        best: dict[str, dict] = {}
        for h in hits:
            best.setdefault(h["citekey"], h)
        return [_brief(h) for h in list(best.values())[:k]]

    def check_draft(self, text: str, k: int = 3) -> list[dict]:
        """Check each sentence of a draft against the corpus.

        For every sentence: the closest passages (verbatim, with IDs) with a reranker relevance score
        (0-1, the sentence against the passage's own text), any author-year citations found in the sentence and whether those papers are in the
        corpus and among the matches. Flags sentences whose best passage falls below the calibrated
        relevance cutoff ('possibly uncited, or outside this corpus') and citations whose paper did
        not match. The caller must read the passages to judge support or contradiction; this tool
        retrieves, it does not decide.
        """
        if len(text) > 20000:
            raise ValueError("a draft of at most 20000 characters")
        conn = self.conn()
        papers = conn.execute("SELECT citekey, cite, authors, year FROM papers").fetchall()
        cutoff_row = conn.execute("SELECT value FROM meta WHERE key = 'novelty_cutoff'").fetchone()
        cutoff = float(cutoff_row[0]) if cutoff_row else 0.5  # set per model by calibrate.py
        out = []
        sentences = _sentences(text)
        for i, sent in enumerate(sentences):
            # Candidates come from the sentence alone and with the previous sentence (which resolves
            # "This suppression..."), but every candidate is scored against the sentence alone, so
            # context cannot lend relevance to an unsupported sentence.
            pool = {h["pid"]: h for h in self.search(sent, k=10, rerank=False, conn=conn)}
            if i:
                pool.update({h["pid"]: h for h in self.search(f"{sentences[i - 1]} {sent}", k=10, rerank=False, conn=conn)})
            cands = list(pool.values())
            for h, s in zip(cands, coverage(sent, cands, self.wiki.rerank_model)):
                h["relevance"] = s
            hits = sorted(cands, key=lambda h: h["relevance"], reverse=True)[:k]
            cited = []
            for surname, year in CITATION.findall(sent):
                match = [p["citekey"] for p in papers if str(p["year"]) == year
                         and p["authors"].strip("[]").split(",")[0].strip().split()[0].lower() == surname.lower()]
                entry = {"citation": f"{surname} {year}", "in_corpus": match}
                if match:
                    # The cited paper's own best passage, scored against this sentence.
                    inner = self.search(f"{sentences[i - 1]} {sent}" if i else sent,
                                   k=3, paper=match, rerank=False, conn=conn)
                    if inner:
                        top = max(zip(inner, coverage(sent, inner, self.wiki.rerank_model)), key=lambda x: x[1])
                        entry["best_passage_in_cited_paper"] = _brief(top[0], 400) | {"relevance": round(float(top[1]), 3)}
                cited.append(entry)
            best = max((h.get("relevance", 0.0) for h in hits), default=0.0)
            flags = []
            if best < cutoff:
                flags.append(f"no close passage in corpus (best relevance {best:.2f} < {cutoff:.2f}): "
                             "possibly uncited, or outside this corpus")
            for c in cited:
                if not c["in_corpus"]:
                    flags.append(f"{c['citation']}: not in corpus, cannot verify here")
                elif c.get("best_passage_in_cited_paper", {}).get("relevance", 0.0) < cutoff:
                    flags.append(f"{c['citation']}: no passage in the cited paper clearly matches this sentence")
            out.append({"sentence": sent, "flags": flags, "citations_in_sentence": cited,
                        "closest": [_brief(h, 400) | {"relevance": round(h.get("relevance", 0.0), 3)} for h in hits]})
        return out

    def related_papers(self, citekey: str) -> dict:
        """In-corpus citation links and bibliographic coupling (shared references) for one paper."""
        conn = self.conn()
        cites = [r[0] for r in conn.execute("SELECT DISTINCT target FROM refs WHERE citekey = ? AND target IS NOT NULL", (citekey,))]
        cited_by = [r[0] for r in conn.execute("SELECT DISTINCT citekey FROM refs WHERE target = ?", (citekey,))]
        coupling = conn.execute(
            "SELECT b.citekey, count(*) AS shared FROM refs a JOIN refs b ON a.doi = b.doi AND a.doi != '' "
            "WHERE a.citekey = ? AND b.citekey != ? GROUP BY b.citekey ORDER BY shared DESC", (citekey, citekey)).fetchall()
        return {"cites": cites, "cited_by": cited_by,
                "shared_references": [{"citekey": r["citekey"], "shared": r["shared"]} for r in coupling]}

    def list_papers(self, contains: str = "", species: str = "", area: str = "", state: str = "",
                    year_from: int = 0, year_to: int = 9999, in_wiki: bool | None = None) -> list[dict]:
        """Papers in the corpus, optionally filtered (substring match on title/authors and metadata fields). In a wiki
        that builds pages these are the papers of the wiki: read in full, each with a source page; `in_wiki=false`
        lists instead the papers indexed ahead of the wiki (searchable, no source page; their species and areas are
        provisional tags). In a search-only wiki every indexed paper is listed."""
        if in_wiki is None and self.wiki.builds_wiki():
            in_wiki = True
        paged = "" if in_wiki is None else f" AND coalesce(source_page, '') {'!=' if in_wiki else '='} ''"
        conn = self.conn()
        rows = conn.execute(
            "SELECT citekey, cite, title, journal, year, species, areas, state_variables, evidence_basis, figures_status "
            "FROM papers WHERE (title LIKE ? OR authors LIKE ?) AND species LIKE ? AND areas LIKE ? "
            f"AND state_variables LIKE ? AND year BETWEEN ? AND ?{paged} ORDER BY year",
            (f"%{contains}%", f"%{contains}%", f"%{species}%", f"%{area}%", f"%{state}%", year_from, year_to)).fetchall()
        return [dict(r) for r in rows]

    def corpus_stats(self) -> dict:
        """Size of the corpus, models in use, last build time and the latest retrieval-accuracy scores.

        "papers" counts the papers of the wiki (read in full, each with a source page). "papers_ahead" counts the
        papers indexed ahead of the wiki: searchable, with no source page and no claims; "passages" includes theirs
        ("passages_ahead"). In a search-only wiki there is no such split: "papers" counts every indexed paper.
        "passages_not_searched" counts the passages that are only read by their IDs: reviews, replies and forms, and
        back matter. "passages" leaves them out.
        "claims" counts only the claims that passed both checks (the span is in the paper, and a second reader found
        that it supports the claim): the ones the wiki and answers may use. "claims_flagged" counts the rest, which
        failed a check or have not been checked yet."""
        conn = self.conn()
        stats = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("papers", "passages", "refs")}
        searched = conn.execute(f"SELECT count(*) FROM passages WHERE {self.wiki.searched()}").fetchone()[0]
        if searched < stats["passages"]:
            stats |= {"passages": searched, "passages_not_searched": stats["passages"] - searched}
        ahead = paperindex.wiki_counts(conn)["false"] if self.wiki.builds_wiki() else 0
        if ahead:
            stats["papers"] -= ahead
            stats["papers_ahead"] = ahead
            stats["passages_ahead"] = conn.execute("SELECT count(*) FROM passages p JOIN papers pa ON pa.citekey = p.citekey "
                                                   f"WHERE coalesce(pa.source_page, '') = '' AND {self.wiki.searched('p.kind')}").fetchone()[0]
        # the condition is on the table, not the verified_claims view: every claims table has these two columns,
        # and the view exists only in a knowledge base where claim extraction has been set up
        stats["claims"] = conn.execute(f"SELECT count(*) FROM claims WHERE {VERIFIED_CLAIM}").fetchone()[0]
        stats["claims_flagged"] = conn.execute("SELECT count(*) FROM claims").fetchone()[0] - stats["claims"]
        # the wiki's own pages in the search (wikiindex.py): counted apart, never among the papers' passages
        wiki_layer = has_wiki_layer(conn)
        stats["wiki_pages"] = conn.execute("SELECT count(*) FROM wiki_pages").fetchone()[0] if wiki_layer else 0
        stats["wiki_sections"] = conn.execute("SELECT count(*) FROM wiki_sections").fetchone()[0] if wiki_layer else 0
        stats["figures_with_images"] = conn.execute("SELECT count(*) FROM passages WHERE kind = 'figure' AND image != ''").fetchone()[0]
        stats["corpus_citation_edges"] = conn.execute("SELECT count(*) FROM refs WHERE target IS NOT NULL").fetchone()[0]
        # a passage without a vector is found by its words only: a build that stopped half way (litwik build --index-only)
        stats["passages_without_vectors"] = conn.execute(
            f"SELECT count(*) FROM passages p LEFT JOIN passage_codes c ON c.id = p.id WHERE c.id IS NULL AND {self.wiki.searched('p.kind')}"
        ).fetchone()[0] if vectors.exists(conn, "passage") else 0
        stats["search_filters"] = paperindex.fields(conn)  # the tags a search can be limited to or boosted by, with papers each
        stats |= {r[0]: r[1] for r in conn.execute("SELECT key, value FROM meta WHERE key NOT LIKE 'vectors:%'")}
        stats["embed_model_loaded"] = self.wiki.embed_model
        return stats

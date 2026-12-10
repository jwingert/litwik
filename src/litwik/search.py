"""Hybrid retrieval over the knowledge base: BM25 + embeddings, fused by reciprocal rank, then reranked.

Usage:
  litwik search "locomotion suppresses tone responses in L2/3" [-k 8] [--paper CITEKEY]
      [--kind figure] [--no-rerank] [--layer paper|wiki|both]
      [--tag species/mouse ...] [--prefer area/a1 ...] [--from YEAR] [--to YEAR]

Every hit is a verbatim passage with its stable ID, paper, section, cited references
and figure links. Nothing is paraphrased here.

The knowledge base has two layers. The paper layer holds the papers' own text: ground truth, and the only layer
anything is cited from. The wiki layer holds the wiki's pages by section (wikiindex.py): the wiki's synthesis,
there so that an agent finds the page on a topic by searching for it. `search(..., layer=)` takes "paper" (the
default, and what every citation tool uses), "wiki" or "both"; with "both" each layer is retrieved on its own
and the candidates are reranked together. Every hit says which layer it is from.

How the paper layer finds its candidates (README, "Search at scale"):
- every passage is matched and embedded with a line saying which paper it is from (passagetext.py);
- two stages: the best passages of a search over the whole corpus say which papers the question is about, and more
  passages of those papers join the candidates. Every paper counts alike: it is known by its own passages, whether the
  wiki has read it or it was indexed ahead;
- filters and boosts by the papers' tags and years only when they are asked for.
"""

from __future__ import annotations

import argparse
import contextlib
import gc
import os
import re
import sys
import threading
import time

# Imported here, by the thread that starts the process, before any worker thread exists. Opening the database
# imports sqlite_vec, which imports numpy; loading a model imports torch, which imports numpy too. When a tool
# thread and the warm-up thread ran those two imports at the same moment, numpy was left half-initialised and
# every later search in that process failed (RecursionError in numpy.__getattr__).
import numpy as np
import sqlite_vec  # noqa: F401

from . import install, paperindex, vectors
from .config import EMBED_MODELS, MODEL_REVISIONS
from .dbio import connect, figure_path
from .install import device
from .passagetext import paper_context, rerank_texts

RRF_K = 60
DEPTH = 50         # how far down each list of the first stage counts
MAX_TERMS = 16     # a question of more words is matched by its rarest
STAGE1_PAPERS = 30  # papers of the first stage whose passages join the candidates
STAGE1_DEPTH = 300  # passages of each whole-corpus list that the first stage takes its papers from
RERANK_WEIGHT = 4  # the cross-encoder's place in the order counts this much against the first stage's
REPEAT = 0.95      # each further passage of a paper is worth this much of the one before it, so one paper does not fill a page
BOOST = 0.15 / RRF_K  # what a paper that fits all of a boost gets, against 2 / RRF_K for a first place in every list
BOOST_LISTS = 1000    # a boost that fits more papers than this gets no lists of its own: their passages are in the others
MAX_TOKENS = 1024  # the reranker's input is cut here: a 139,000-character legend once filled the GPU (2026-11-23)
RERANK_BATCH = 8   # passages the reranker reads at a time: 0.52 s a query against 0.65 s for 32, and 1.7 GB less held
FTS_WEIGHTS = {"text": 1.0, "section": 0.3, "label": 0.5, "context": 0.6}  # columns of passages_fts, for bm25()


def _model(name: str) -> str:
    """The active wiki's EMBED_MODEL or RERANK_MODEL (common.py), read when a call needs it: common reads the active wiki
    when it is imported, and a process with no wiki of this computer imports this module too (a member who writes on a
    lab server wiki)."""
    from . import common

    return getattr(common, name)


def __getattr__(name: str):
    """search.EMBED_MODEL and search.RERANK_MODEL: the active wiki's (_model), read when asked for."""
    if name in ("EMBED_MODEL", "RERANK_MODEL"):
        return _model(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
STOP = set("a an and are as at be by for from has have in is it its of on or that the this to was were with "
           "which what when where who how does did do not no than then there these those into about".split())


# One process can serve several wikis (service.py). Models are loaded once per model name and shared by the
# wikis that use them. Loading and GPU work each run one call at a time, so two threads never import the model
# libraries at once (see the note on the imports above).
_GPU = threading.Lock()
_LOADING = threading.Lock()
_MODELS: dict[tuple[str, str], object] = {}

# A model is loaded when it is first needed and let go when none has been used for a while. A process that serves
# searches (the MCP server of every open Claude session, the app's service) otherwise holds graphics and system memory
# for as long as it lives, used or not: five idle servers held 17.7 GB on a 16 GB machine (2026-11-23). The next
# search loads the models again, which takes some seconds. LITWIK_IDLE_MINUTES sets the wait; 0 keeps them loaded.
# Three minutes, so that two processes sharing one card (the lab server and the app's service on a 6 GB card,
# 2026-12-04) seldom hold it at the same time.
IDLE_MINUTES = float(os.environ.get("LITWIK_IDLE_MINUTES", "") or 3)
RELEASED = [0]            # how many times this process has let its models go
_RESTING: dict[tuple[str, str], int] = {}  # each model's reference count when no caller holds it (taken at its load)
_USED = [0.0]             # when a model was last asked for (time.monotonic)
_WATCHING: list[threading.Thread] = []
# Models that did not fit on the graphics card (other programs fill it: two litwik processes on a 6 GB card, 2026-12-03)
# run on the processor until they are let go; the next load tries the card again.
_ON_CPU: set[tuple[str, str]] = set()


def _use() -> None:
    """Note that a model is being asked for, and start the watch that lets idle models go. Called under _LOADING."""
    _USED[0] = time.monotonic()
    if not _WATCHING:
        _WATCHING.append(threading.Thread(target=_watch, name="litwik-idle-models", daemon=True))
        _WATCHING[0].start()


def _watch() -> None:
    while True:
        time.sleep(20)
        if IDLE_MINUTES > 0:
            release(IDLE_MINUTES * 60)


def is_loaded(model: str) -> bool:
    """Whether this model is in memory now (it is loaded at its first use, and again after it was let go)."""
    return any(name == model for _, name in list(_MODELS))


def _held() -> bool:
    """Whether a caller still holds one of the models. Some tools take the model once and encode with it in a long
    loop (discover's prefilter, the snowball ranking, the wiki index). Forgetting such a model would free nothing, and
    the next call would load a second copy beside it."""
    return any(sys.getrefcount(_MODELS[key]) > _RESTING.get(key, 2) for key in list(_MODELS))


def release(idle_seconds: float = 0.0) -> bool:
    """Let the models go when none was used for `idle_seconds` (0: now): their memory on the graphics card and in the
    process is given back, and the next call loads them again. Returns whether anything was let go. A GPU call that
    is running finishes first, and a model a caller still holds is kept. (The graphics driver's own share for the
    process stays until the process ends.)"""
    with _GPU:  # the order every caller takes them in: _GPU, then _LOADING
        with _LOADING:
            if not _MODELS or time.monotonic() - _USED[0] < idle_seconds or _held():
                return False
            _MODELS.clear()
            _RESTING.clear()
            _ON_CPU.clear()
        gc.collect()
        with contextlib.suppress(Exception):
            _empty_cache()
    RELEASED[0] += 1
    return True


def _empty_cache() -> None:
    """Give the graphics card the memory PyTorch holds for this process and no longer uses. Nothing to do without one."""
    import torch

    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def _load(key: tuple[str, str], make):
    """The model `key` (kind, name), loaded with `make(device)` when it is not in memory: on this process's device, or
    on the processor when the card has no room for it (then it stays there until it is let go). Called under _LOADING."""
    _use()
    if key not in _MODELS:
        on = "cpu" if key in _ON_CPU else device()
        full = False
        try:
            _MODELS[key] = make(on)
        except RuntimeError as exc:
            if on == "cpu" or not _card_full(exc):
                raise
            full = True
        # Outside the except block: while the error is alive, its traceback keeps the half-loaded model's frames, and
        # the card memory they hold can't be given back (1.2 GB kept on hyena, 2026-12-03).
        if full:
            gc.collect()
            _empty_cache()
            _ON_CPU.add(key)
            print(f"litwik: the graphics card has no room for {key[1]}: it runs on the processor until it is let go",
                  file=sys.stderr, flush=True)
            _MODELS[key] = make("cpu")
        _RESTING[key] = sys.getrefcount(_MODELS[key])
    return _MODELS[key]


def _to_cpu(key: tuple[str, str]) -> None:
    """The card ran out of room while the model `key` worked: it is let go, and loaded on the processor at its next
    use. Called under _GPU, never under _LOADING."""
    with _LOADING:
        _MODELS.pop(key, None)
        _RESTING.pop(key, None)
        _ON_CPU.add(key)
    gc.collect()
    _empty_cache()
    print(f"litwik: the graphics card ran out of room for {key[1]}: it runs on the processor until it is let go",
          file=sys.stderr, flush=True)


def on_cpu(model: str) -> bool:
    """Whether this model was moved to the processor because the card had no room for it."""
    return any(name == model for _, name in list(_ON_CPU))


def embedder(model: str | None = None):
    model = model or _model("EMBED_MODEL")

    def make(on: str):
        from sentence_transformers import SentenceTransformer
        # The precision for this device (install.dtype): fp32 on the processor and on cards without bf16; a card
        # with bf16 keeps what the model's config asks for.
        precision = install.dtype(on, "embed")
        return SentenceTransformer(model, device=on, revision=MODEL_REVISIONS.get(model),
                                   model_kwargs={"dtype": precision} if precision is not None else {})

    with _LOADING:
        return _load(("embed", model), make)


def reranker(model: str | None = None):
    model = model or _model("RERANK_MODEL")

    def make(on: str):
        from sentence_transformers import CrossEncoder
        # Half precision on a card of capability 7.0 or newer: 3.4x faster than fp32 on the gold set (2.3 s -> 0.67 s
        # for 50 passages) with the same hit@1/5/10 (measured 2026-11-21). Older cards and the processor: full
        # precision (install.dtype).
        precision = install.dtype(on, "rerank")
        return CrossEncoder(model, device=on, max_length=MAX_TOKENS, revision=MODEL_REVISIONS.get(model),
                            model_kwargs={"torch_dtype": precision} if precision is not None else {})

    with _LOADING:
        return _load(("rerank", model), make)


def embed_query(query: str, model: str | None = None):
    """The query's embedding, marked the way this model expects queries to be marked (default model: the active
    wiki's). When the card runs out of room for it, the model goes to the processor and the query is embedded there."""
    model = model or _model("EMBED_MODEL")
    style = EMBED_MODELS[model][1]

    def run():
        if "prompt_name" in style:
            return embedder(model).encode([query], prompt_name=style["prompt_name"], normalize_embeddings=True)[0]
        return embedder(model).encode([style["prefix"] + query], normalize_embeddings=True)[0]

    with _GPU:
        try:
            return run()
        except RuntimeError as exc:
            if not _card_full(exc) or ("embed", model) in _ON_CPU:
                raise
        # after the except block, so the error's traceback no longer holds the card memory (_load)
        _to_cpu(("embed", model))
        return run()


def _card_full(exc: BaseException) -> bool:
    """Whether an error means that the graphics card is full. PyTorch has two for it (torch.cuda.OutOfMemoryError, and
    torch.AcceleratorError when the driver says so): both are RuntimeErrors that name it."""
    return isinstance(exc, RuntimeError) and "out of memory" in str(exc).lower()


WAITS = (5, 20, 60)  # seconds a long run waits for room on a card that other programs fill, before it gives up
_pause = time.sleep


def _when_there_is_room(work):
    """What `work` returns; a full card is emptied of what this process does not need, and asked again after a wait."""
    for wait in (*WAITS, None):
        try:
            return work()
        except RuntimeError as exc:
            if wait is None or not _card_full(exc):
                raise
        _empty_cache()  # after the except block (_load)
        _pause(wait)


def encode_passages(texts: list[str], model: str | None = None) -> np.ndarray:
    """The embeddings of texts to be found, in order: texts of a length go together, long ones a few at a time. When the
    GPU runs out of memory on a batch, its texts are done one by one, waiting for room if there is none."""
    model = model or _model("EMBED_MODEL")
    out = np.zeros((len(texts), EMBED_MODELS[model][0]), dtype="float32")
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    at = 0
    while at < len(order):
        longest = len(texts[order[min(at + 63, len(order) - 1)]])
        size = 64 if longest <= 2500 else 16 if longest <= 4500 else 4
        batch = order[at:at + size]
        at += size
        with _GPU:
            try:
                made = embedder(model).encode([texts[i] for i in batch], batch_size=size, normalize_embeddings=True,
                                              show_progress_bar=False)
            except RuntimeError as exc:
                if not _card_full(exc):
                    raise
                made = None
            if made is None:  # after the except block: the error's traceback no longer holds the batch's memory
                _empty_cache()
                made = np.vstack([_when_there_is_room(lambda i=i: embedder(model).encode([texts[i]], normalize_embeddings=True, show_progress_bar=False))
                                  for i in batch])
        out[batch] = made
    return out


def rerank_scores(pairs: list[tuple[str, str]], model: str | None = None, batch_size: int | None = None):
    """Cross-encoder relevance (0-1) of each (query, text) pair, `batch_size` at a time (by default RERANK_BATCH, or
    fewer on an old card: install.rerank_batch). When the GPU runs out of memory (several litwik processes share it),
    the pairs are done again a few at a time, never more than `batch_size`."""
    model = model or _model("RERANK_MODEL")
    if batch_size is None:
        batch_size = install.rerank_batch(device(), RERANK_BATCH)
    with _GPU:
        try:
            # Each card-full error is let go before the cache is emptied (_load): its traceback holds what the batch used.
            for size in sorted({s for s in (batch_size, RERANK_BATCH, 2) if s <= batch_size}, reverse=True):
                try:
                    return reranker(model).predict(pairs, batch_size=size, show_progress_bar=False)
                except RuntimeError as exc:
                    if not _card_full(exc):
                        raise
                _empty_cache()
            try:
                return reranker(model).predict(pairs, batch_size=1, show_progress_bar=False)
            except RuntimeError as exc:  # no room even for one pair: the processor does them
                if not _card_full(exc) or ("rerank", model) in _ON_CPU:
                    raise
            _to_cpu(("rerank", model))
            return reranker(model).predict(pairs, batch_size=batch_size, show_progress_bar=False)
        finally:
            # what the batches used is given back to the card at once: other processes share it (the members' server
            # held 4.4 of 6 GB between searches, 2026-12-03). The model itself stays.
            with contextlib.suppress(Exception):
                _empty_cache()


def _best_piece(query: str, read: list[list[str]], model: str) -> list[float]:
    """The cross-encoder's best score among each entry's texts (0-1)."""
    pairs = [(query, text) for texts in read for text in texts]
    scores = iter(rerank_scores(pairs, model) if pairs else [])
    return [max((float(next(scores)) for _ in texts), default=0.0) for texts in read]


def relevance(query: str, hits: list[dict], model: str | None = None) -> list[float]:
    """How relevant each hit is to the query (0-1), to put hits in order. The reranker reads a passage with its paper's
    line and its heading, and a long passage in pieces, of which the best counts (passagetext.py)."""
    model = model or _model("RERANK_MODEL")
    return _best_piece(query, [rerank_texts(h, h.get("context", "")) for h in hits], model)


def coverage(statement: str, hits: list[dict], model: str | None = None) -> list[float]:
    """How well each hit's own text matches a statement (0-1), to say whether the corpus covers it. Not `relevance`: the
    paper's line makes any passage of a paper on the topic look close. On the statements litwik calibrate uses, the ones
    281 papers do not cover scored up to 0.86 with the line and 0.63 without it (2026-11-23)."""
    model = model or _model("RERANK_MODEL")
    return _best_piece(statement, [rerank_texts({"section": "", "label": "", "text": h["text"]}) for h in hits], model)


def fts_terms(query: str) -> list[str]:
    return list(dict.fromkeys(t for t in re.findall(r"[A-Za-z0-9/+\-]+", query.lower()) if t not in STOP and len(t) > 1))


def fts_query(query: str) -> str:
    """The full-text query for a question: any of its words."""
    return " OR ".join(f'"{t}"' for t in fts_terms(query))


_DF: dict[tuple[str, str], int] = {}  # in how many passages a word is, by database; asked once per process


def passage_query(conn, query: str) -> str:
    """The full-text query for a question put to the passages: any of its words, or, of a longer one, its rarest. Each
    common word costs as much as it has passages and tells little: at 400,674 passages the 16 rarest words of a
    sentence found the same passages as all of them in a third of the time (2026-11-23)."""
    terms = fts_terms(query)
    if len(terms) > MAX_TERMS:
        db = str(conn.execute("PRAGMA database_list").fetchone()[2])
        for t in terms:
            if (db, t) not in _DF:
                _DF[db, t] = conn.execute("SELECT count(*) FROM passages_fts WHERE passages_fts MATCH ?", (f'"{t}"',)).fetchone()[0]
        terms = sorted(terms, key=lambda t: _DF[db, t] or float("inf"))[:MAX_TERMS]
    return " OR ".join(f'"{t}"' for t in terms)


# ------------------------------------------------------------------------------------------------ the paper layer's lists
def _weights(conn) -> str:
    """bm25()'s column weights for this database's full-text table (built before 2026-11-23, it has no context column)."""
    columns = [r[1] for r in conn.execute("PRAGMA table_info(passages_fts)")]
    return ", ".join(str(FTS_WEIGHTS.get(c, 1.0)) for c in columns)


@contextlib.contextmanager
def _limited(conn, papers: set[str] | None, kind: list[str] | None):
    """For the length of a query, the ids of the passages of these papers and kinds in a temporary table (temp.allow);
    gives False when nothing is limited. Filling the table starts a transaction, which would keep every writer out for
    as long as the connection is used: it is ended here, unless the caller is in one of its own."""
    if papers is None and not kind:
        yield False
        return
    own = not conn.in_transaction
    try:
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS allow (id INTEGER PRIMARY KEY)")
        conn.execute("DELETE FROM temp.allow")
        kinds = f" AND kind IN ({','.join('?' * len(kind))})" if kind else ""
        if papers is None:
            conn.execute(f"INSERT INTO temp.allow SELECT id FROM passages WHERE 1=1{kinds}", list(kind or []))
        keys = sorted(papers or [])
        for a in range(0, len(keys), 400):
            part = keys[a:a + 400]
            conn.execute(f"INSERT INTO temp.allow SELECT id FROM passages WHERE citekey IN ({','.join('?' * len(part))}){kinds}",
                         [*part, *(kind or [])])
        yield True
    finally:
        if own:
            conn.commit()


def bm25(conn, query: str, n: int, papers: set[str] | None = None, kind: list[str] | None = None) -> list[int]:
    """The n best passages by words. With `papers` or `kind`, among those only (and then only those are scored)."""
    q = passage_query(conn, query)
    if not q:
        return []
    with _limited(conn, papers, kind) as limited:
        return [r[0] for r in conn.execute(
            f"SELECT f.rowid FROM passages_fts f {'CROSS JOIN temp.allow a ' if limited else ''}WHERE passages_fts MATCH ?"
            f"{' AND a.id = f.rowid' if limited else ''} ORDER BY bm25(passages_fts, {_weights(conn)}) LIMIT ?", [q, n]).fetchall()]


def has_vectors(conn) -> str | None:
    """Where this knowledge base's passage vectors are: "signs" (vectors.py), "vec0" (a knowledge base not built since
    2026-11-23), or None when it was built without embeddings."""
    built = conn.execute("SELECT value FROM meta WHERE key = 'embed_model'").fetchone()
    if built is None or built[0] == "none":
        return None
    if vectors.exists(conn, "passage") and conn.execute("SELECT 1 FROM passage_codes LIMIT 1").fetchone():
        return "signs"
    return "vec0" if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'passages_vec'").fetchone() else None


def _positions(conn, held: vectors.Signs, papers: set[str] | None, kind: list[str] | None):
    """Where the passages of these papers and kinds are among the signs; None when nothing is limited."""
    if papers is None and not kind:
        return None
    if kind:
        with _limited(conn, papers, kind):
            return held.positions(r[0] for r in conn.execute("SELECT id FROM temp.allow").fetchall())
    spans, loose = [], []
    keys = sorted(papers)
    for a in range(0, len(keys), 400):
        part = keys[a:a + 400]
        for key, first, last, count in conn.execute("SELECT citekey, min(id), max(id), count(*) FROM passages WHERE citekey IN "
                                                    f"({','.join('?' * len(part))}) GROUP BY citekey", part):
            if last - first + 1 == count:  # a paper's passages are written together, so their ids follow each other
                spans.append((first, last))
            else:
                loose += [r[0] for r in conn.execute("SELECT id FROM passages WHERE citekey = ?", (key,))]
    at = held.ranges(spans)
    return np.concatenate([at, held.positions(loose)]) if loose else at


def dense(conn, query: str, n: int, papers: set[str] | None = None, kind: list[str] | None = None, model: str | None = None,
          vec=None) -> list[int]:
    """The n best passages by meaning. With `papers` or `kind`, among those only."""
    model = model or _model("EMBED_MODEL")
    where = has_vectors(conn)
    if where is None:
        return []
    vec = np.asarray(vec if vec is not None else embed_query(query, model), dtype="float32")
    if where == "signs":
        held = vectors.signs(conn, "passage")
        return [i for i, _ in vectors.nearest(conn, "passage", vec, n, _positions(conn, held, papers, kind), held)]
    with _limited(conn, papers, kind) as limited:  # vec0 answers before a filter is applied, so more are fetched
        allowed = {r[0] for r in conn.execute("SELECT id FROM temp.allow")} if limited else None
    rows = conn.execute("SELECT rowid FROM passages_vec WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                        [vec.tobytes(), min(n * 8, 4096) if limited else n]).fetchall()
    return [r[0] for r in rows if allowed is None or r[0] in allowed][:n]


def hydrate(conn, ids: list[int], assets=None) -> list[dict]:
    """The passages' hits. `assets` is the raw/assets folder of the wiki the database belongs to (default: this
    process's wiki): a figure's "image" is the file there, as a full path, whatever form the database stores it in."""
    out = []
    for rid in ids:
        r = conn.execute(
            "SELECT p.*, pa.cite, pa.title, pa.journal, pa.year, pa.doi, pa.species, pa.areas, pa.source_page FROM passages p "
            "JOIN papers pa ON pa.citekey = p.citekey WHERE p.id = ?", (rid,)).fetchone()
        anchor = r["pid"].split(".")[0]
        refs = conn.execute(
            "SELECT r.ref_id, r.doi, r.title, r.year, r.target FROM passage_refs x JOIN refs r "
            "ON r.citekey = x.citekey AND r.ref_id = x.ref_id WHERE x.pid = ?", (anchor,)).fetchall()
        figs = [f[0] for f in conn.execute("SELECT fig FROM passage_figs WHERE pid = ?", (anchor,))]
        out.append({
            "layer": "paper",
            "pid": r["pid"], "citekey": r["citekey"], "cite": r["cite"], "journal": r["journal"],
            "year": r["year"], "doi": r["doi"], "kind": r["kind"], "section": r["section"],
            "label": r["label"], "text": r["text"], "image": str(figure_path(r["image"], assets) or "") or None,
            "context": paper_context(r["title"], r["cite"], r["species"], r["areas"]),
            # False: indexed ahead of the wiki (ahead.py). The paper has no source page, so the wiki's pages cannot cite it
            "in_wiki": bool(r["source_page"]),
            "figures_mentioned": figs,
            "cites": [{"ref": x["ref_id"], "doi": x["doi"], "title": x["title"], "year": x["year"],
                       "in_corpus": x["target"]} for x in refs],
        })
    return out


# ------------------------------------------------------------------------------------------------------- the wiki layer
def has_wiki_layer(conn) -> bool:
    """Whether this knowledge base has wiki pages indexed (wikiindex.py)."""
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'wiki_sections'").fetchone() is not None


def _types(page_type: list[str] | None) -> tuple[str, list]:
    return (f" AND s.type IN ({','.join('?' * len(page_type))})", list(page_type)) if page_type else ("", [])


def wiki_bm25(conn, query: str, n: int, page_type=None) -> list[int]:
    q = fts_query(query)
    if not q:
        return []
    where, args = _types(page_type)
    rows = conn.execute(
        f"SELECT s.id FROM wiki_fts f JOIN wiki_sections s ON s.id = f.rowid "
        f"WHERE wiki_fts MATCH ?{where} ORDER BY bm25(wiki_fts, 1.0, 0.4, 0.8) LIMIT ?", [q, *args, n]).fetchall()
    return [r[0] for r in rows]


def wiki_dense(conn, query: str, n: int, page_type=None, model: str | None = None, vec=None) -> list[int]:
    model = model or _model("EMBED_MODEL")
    built = conn.execute("SELECT value FROM meta WHERE key = 'wiki_embed_model'").fetchone()
    if built is None or built[0] != model:  # indexed full-text only, or with another model's vectors
        return []
    vec = np.asarray(vec if vec is not None else embed_query(query, model), dtype="float32")
    where, args = _types(page_type)
    rows = conn.execute(
        f"SELECT s.id FROM (SELECT rowid, distance FROM wiki_vec WHERE embedding MATCH ? AND k = ?) v "
        f"JOIN wiki_sections s ON s.id = v.rowid WHERE 1=1{where} ORDER BY v.distance LIMIT ?",
        [vec.tobytes(), n * 4 if page_type else n, *args, n]).fetchall()
    return [r[0] for r in rows]


def wiki_hydrate(conn, ids: list[int]) -> list[dict]:
    """Wiki entries as hits. They carry the keys a paper's hit has, empty where a wiki page has no such thing, so
    code that lists hits needs no second shape; `layer` tells them apart."""
    out = []
    for rid in ids:
        r = conn.execute("SELECT * FROM wiki_sections WHERE id = ?", (rid,)).fetchone()
        out.append({"layer": "wiki", "pid": r["pid"], "page": r["page"], "type": r["type"], "title": r["title"],
                    "citekey": None, "cite": r["title"], "journal": None, "year": None, "doi": None, "kind": "wiki",
                    "section": r["section"], "label": "", "text": r["text"], "image": None,
                    "context": f"{r['title']} ({r['type']} page)", "figures_mentioned": [], "cites": []})
    return out


# ---------------------------------------------------------------------------------------------------------- the search
def _fused(lists: list[list[int]], keep: int, bonus: dict[int, float] | None = None,
           half: list[list[int]] | None = None) -> tuple[list[int], dict[int, float]]:
    """The lists as one order, by reciprocal rank, and everything's score. `half` are lists that count half. However many
    lists there are, they count as two together, so that the two layers' scores can be compared."""
    scores: dict[int, float] = {}
    one = 2.0 / max(sum(bool(x) for x in lists), 1)
    for weight, ranked in [*((one, x) for x in lists), *((one / 2, x) for x in half or [])]:
        for rank, rid in enumerate(ranked):
            scores[rid] = scores.get(rid, 0.0) + weight / (RRF_K + rank + 1)
    for rid, extra in (bonus or {}).items():
        if rid in scores:
            scores[rid] += extra
    return sorted(scores, key=scores.get, reverse=True)[:keep], scores


def _bonus(conn, ids: set[int], share: dict[str, float]) -> dict[int, float]:
    """What each of these passages gets from a boost: its paper's share of it."""
    out, wanted = {}, sorted(ids)
    for a in range(0, len(wanted), 500):
        part = wanted[a:a + 500]
        for rid, key in conn.execute(f"SELECT id, citekey FROM passages WHERE id IN ({','.join('?' * len(part))})", part):
            if key in share:
                out[rid] = BOOST * share[key]
    return out


def about(conn, *lists: list[int]) -> list[str]:
    """The papers a question is about, best first: each list of passages ranks papers by their best one, and the orders
    are fused by reciprocal rank. Until 2026-11-23 papers were ranked by their abstract and verified findings, which put
    papers indexed ahead of the wiki at a disadvantage: the right one was among the first 30 of 4,000 for 76% of the
    gold questions without its findings and 99% with them. By their best passages it is 99%, and the same for all."""
    wanted = sorted({rid for ranked in lists for rid in ranked})
    of: dict[int, str] = {}
    for a in range(0, len(wanted), 500):
        part = wanted[a:a + 500]
        of.update(conn.execute(f"SELECT id, citekey FROM passages WHERE id IN ({','.join('?' * len(part))})", part).fetchall())
    scores: dict[str, float] = {}
    for ranked in lists:
        for place, key in enumerate(dict.fromkeys(of[rid] for rid in ranked if rid in of)):
            scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + place + 1)
    return sorted(scores, key=scores.get, reverse=True)[:STAGE1_PAPERS]


def paper_candidates(conn, query: str, n: int, papers: set[str] | None = None, kind: list[str] | None = None,
                     share: dict[str, float] | None = None, model: str | None = None, vec=None) -> tuple[list[int], dict[int, float]]:
    """The paper layer's n candidates and their first-stage scores: the whole corpus (or `papers`) by words and by
    meaning, and the same within the papers whose passages come first there."""
    depth = max(DEPTH, n)
    words = bm25(conn, query, max(STAGE1_DEPTH, depth), papers, kind)
    meaning = dense(conn, query, max(STAGE1_DEPTH, depth), papers, kind, model, vec)
    lists = [words[:depth], meaning[:depth]]
    if papers is None or len(papers) > STAGE1_PAPERS:
        first = set(about(conn, words, meaning))
        if first:
            lists += [bm25(conn, query, depth, first, kind), dense(conn, query, depth, first, kind, model, vec)]
    bonus, half = None, []
    if share:  # the best passages of the papers asked for come in, even from below the depth of the lists above
        near = {key for key, s in share.items() if s > 0.999 and (papers is None or key in papers)}
        if 0 < len(near) <= BOOST_LISTS:
            half = [bm25(conn, query, depth // 2, near, kind), dense(conn, query, depth // 2, near, kind, model, vec)]
        bonus = _bonus(conn, {rid for ranked in lists + half for rid in ranked}, share)
    return _fused(lists, n, bonus, half)


def search(query: str, k: int = 8, paper: list[str] | None = None, kind: list[str] | None = None,
           rerank: bool = True, pool: int = 50, conn=None, wiki=None, layer: str = "paper",
           page_type: list[str] | None = None, filters: dict | None = None, boost: dict | None = None) -> list[dict]:
    """`wiki` (a config.Wiki) names the wiki to search; without it, the wiki this process started on.

    `layer` is "paper" (the papers' passages), "wiki" (the wiki's pages, by section) or "both". A search limited
    to some papers, passage kinds or tags is a search of the paper layer, whatever `layer` says, unless it says "wiki".
    `page_type` limits wiki hits to those page types (concept, debate, hub, ...). With "both", the wiki layer
    contributes half as many candidates as the papers, and all of them are reranked together.

    `filters` keeps the search to papers with these tags ({"species": ["mouse"], "area": ["a1"], "year_from": 2015}:
    any of the values in a field, all of the fields; {"in_wiki": true} keeps it to papers that have a source page, false
    to those indexed ahead of the wiki). `boost` takes the same, without in_wiki, and only puts such papers a little
    forward. Neither is ever applied unless asked for. An unknown field or tag raises paperindex.FilterError."""
    if layer not in ("paper", "wiki", "both"):
        raise ValueError("layer is 'paper', 'wiki' or 'both'")
    embed_model = wiki.embed_model if wiki else _model("EMBED_MODEL")
    rerank_model = wiki.rerank_model if wiki else _model("RERANK_MODEL")
    conn = conn or (connect(wiki.db_path) if wiki else connect())
    papers = paperindex.matching(conn, filters) if filters else None
    # "only papers that have a source page" (in_wiki) leaves the wiki's own pages in the search; a filter by tag or year does not
    wiki_too = (papers is None or paperindex.only_in_wiki(filters)) and not paper
    if paper:
        papers = set(paper) if papers is None else papers & set(paper)
    share = paperindex.boosted(conn, boost) if boost else None
    want_paper = layer != "wiki"
    want_wiki = layer != "paper" and has_wiki_layer(conn) and (layer == "wiki" or (wiki_too and not kind))
    vec = None
    if (want_paper and has_vectors(conn)) or (
            want_wiki and (conn.execute("SELECT value FROM meta WHERE key = 'wiki_embed_model'").fetchone() or ["none"])[0] == embed_model):
        vec = np.asarray(embed_query(query, embed_model), dtype="float32")  # once, for both layers
    hits: list[dict] = []
    if want_paper:
        fused, scores = paper_candidates(conn, query, max(pool, k), papers, kind, share, embed_model, vec)
        found = hydrate(conn, fused, wiki.root / "raw" / "assets" if wiki else None)
        for h, rid in zip(found, fused):
            h["score"] = scores[rid]
        hits += found
    if want_wiki:
        n = pool if layer == "wiki" else max(pool // 2, k)
        fused, scores = _fused([wiki_bm25(conn, query, n, page_type), wiki_dense(conn, query, n, page_type, embed_model, vec)], max(n, k))
        found = wiki_hydrate(conn, fused)
        for h, rid in zip(found, fused):
            h["score"] = scores[rid]
        hits += found
    hits.sort(key=lambda h: h["score"], reverse=True)
    if rerank and hits:
        # The cross-encoder's order is fused with the first-stage order, its place counting four times as much: a
        # passage that both find stays ahead of one the cross-encoder alone prefers (README, "Search at scale").
        for h, s in zip(hits, relevance(query, hits, rerank_model)):
            h["relevance"] = s  # what hits are put in order by; whether the corpus covers a statement is coverage()
        worth, seen = {}, {}
        for h in sorted(hits, key=lambda h: -h["relevance"]):
            of = h["citekey"] or h.get("page")
            worth[id(h)] = h["relevance"] * REPEAT ** seen.get(of, 0)
            seen[of] = seen.get(of, 0) + 1
        rerank_rank = {id(h): r for r, h in enumerate(sorted(hits, key=lambda h: -worth[id(h)]))}
        for first_rank, h in enumerate(hits):
            h["score"] = 1.0 / (RRF_K + first_rank + 1) + RERANK_WEIGHT / (RRF_K + rerank_rank[id(h)] + 1)
            if share and h["citekey"] in share:
                h["score"] += BOOST * share[h["citekey"]]
        hits.sort(key=lambda h: h["score"], reverse=True)
    for h in hits if share else []:
        if h["citekey"] in share:
            h["boosted"] = round(share[h["citekey"]], 3)
    return hits[:k]


def tags_to_fields(tags: list[str] | None, year_from: int | None = None, year_to: int | None = None) -> dict:
    """['species/mouse', 'area/a1'] and years as a filter: {'species': ['mouse'], 'area': ['a1'], 'year_from': 2015}."""
    out: dict = {}
    for tag in tags or []:
        field, _, value = str(tag).partition("/")
        out.setdefault(field, []).append(value)
    return out | ({"year_from": year_from} if year_from else {}) | ({"year_to": year_to} if year_to else {})


def main() -> int:
    parser = argparse.ArgumentParser(description="Search the knowledge base.")
    parser.add_argument("query")
    parser.add_argument("-k", type=int, default=8)
    parser.add_argument("--paper", action="append")
    parser.add_argument("--kind", action="append")
    parser.add_argument("--no-rerank", action="store_true")
    parser.add_argument("--layer", choices=["paper", "wiki", "both"], default="paper", help="papers' passages (default), the wiki's pages, or both")
    parser.add_argument("--tag", action="append", help="only papers with this tag, such as species/mouse (repeat: any in a field, all fields)")
    parser.add_argument("--prefer", action="append", help="put papers with this tag a little forward")
    parser.add_argument("--from", dest="year_from", type=int, help="only papers of this year or later")
    parser.add_argument("--to", dest="year_to", type=int, help="only papers of this year or earlier")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        hits = search(args.query, args.k, args.paper, args.kind, rerank=not args.no_rerank, layer=args.layer,
                      filters=tags_to_fields(args.tag, args.year_from, args.year_to), boost=tags_to_fields(args.prefer))
    except paperindex.FilterError as exc:
        print(exc, file=sys.stderr)
        return 2
    for h in hits:
        print(f"[{h['score']:.3f}] {h['pid']}  ({'wiki ' + h['type'] + ' page: ' if h['layer'] == 'wiki' else ''}{h['cite']}, {h['section'][:50]})")
        print(f"    {h['text'][:300]}")
        if h["image"]:
            print(f"    image: {h['image']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

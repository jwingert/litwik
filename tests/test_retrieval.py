"""Tests for retrieval: the text of passages, vectors, the paper index, filters and boosts, the search, the build's
indexes and the eval (passagetext, vectors, paperindex, search, build, eval, kb).

Run:  litwik's Python:  python tests/test_retrieval.py
Everything happens in a temp folder with a small wiki made here; no model is loaded and no GPU is used: a text's
"embedding" is the sum of fixed random vectors of its words, and the "reranker" counts shared words. Exit code 0 when
every check passes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import zlib
from pathlib import Path

import numpy as np

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_retrieval_test_"))
for sub in ("raw/papers", "raw/assets", "wiki/sources", "config", "kb", "home"):
    (T / "wiki" / sub).mkdir(parents=True)
ROOT = T / "wiki"
(ROOT / "wiki.toml").write_text(f'name = "tiny"\ntitle = "Tiny wiki"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
os.environ["LITWIK_WIKI"] = str(ROOT)
os.environ["LITWIK_HOME"] = str(ROOT / "home")
sys.path.insert(0, str(SRC))
from litwik import build, calibrate, common, config, kb, paperindex, passagetext, search, vectors  # noqa: E402
from litwik import eval as evaluate  # noqa: E402

assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def quiet(fn, *args, **kwargs):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = fn(*args, **kwargs)
    return result, out.getvalue()


# --------------------------------------------------------------------------------------------- models that need no GPU
_WORDS: dict[str, np.ndarray] = {}
ENCODED: list[str] = []


def word(w: str) -> np.ndarray:
    if w not in _WORDS:
        _WORDS[w] = np.random.default_rng(zlib.crc32(w.encode())).normal(size=common.EMBED_DIM).astype("float32")
    return _WORDS[w]


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in search.STOP]


def embed(text: str) -> np.ndarray:
    v = sum((word(w) for w in words(text)), np.zeros(common.EMBED_DIM, dtype="float32"))
    return v / max(np.linalg.norm(v), 1e-9)


def encode(texts: list[str]) -> np.ndarray:
    ENCODED.extend(texts)
    return np.vstack([embed(t) for t in texts])


def overlap(pairs, model=None, batch_size=32):
    out = []
    for q, text in pairs:
        a, b = set(words(q)), set(words(text))
        out.append(len(a & b) / max(1, len(a)))
    return out


search.embed_query = lambda query, model=None: embed(query)
search.encode_passages, ENCODE = (lambda texts, model=None: encode(texts)), search.encode_passages
search.rerank_scores, SCORES = overlap, search.rerank_scores


# -------------------------------------------------------------------------------------------------- a small wiki of papers
def jats(title: str, abstract: str, paragraphs: list[tuple[str, str]], legends: list[tuple[str, str]] = ()) -> str:
    secs = "".join(f"<sec><title>{s}</title><p>{p}</p></sec>" for s, p in paragraphs)
    figs = "".join(f'<fig id="F{i}"><label>{label}</label><caption><p>{text}</p></caption></fig>' for i, (label, text) in enumerate(legends, 1))
    return (f'<article><front><article-meta><title-group><article-title>{title}</article-title></title-group>'
            f"<abstract><p>{abstract}</p></abstract></article-meta></front><body>{secs}{figs}</body><back></back></article>")


def page(key: str, title: str, year: int, species: str, areas: str, tags: str) -> None:
    (ROOT / "wiki" / "sources" / f"{key}.md").write_text("\n".join([
        "---", "type: source", f'title: "{title}"', f"tags: [{tags}]", f"citekey: {key}", f"authors: [{key.split('-')[0].title()} A, Other B, Third C]",
        f"year: {year}", "journal: Journal", f"doi: 10.1/{key}", f"species: [{species}]", f"areas: [{areas}]", "state_variables: [locomotion]",
        f"raw: raw/papers/{key}.xml", "evidence_basis: full-text", "figures: none", "---", "", f"# {title}", ""]), encoding="utf-8")


PAPERS = {
    "alder-2014-running-a1": ("Running suppresses tone responses in mouse auditory cortex", 2014, "mouse", "A1", "species/mouse, area/a1, state/locomotion,\n  method/ephys"),
    "birch-2018-running-v1": ("Running increases visual responses in mouse visual cortex", 2018, "mouse", "V1", "species/mouse, area/v1, state/locomotion, method/two-photon"),
    "cedar-2020-ferret-engagement": ("Task engagement reshapes ferret auditory cortex", 2020, "ferret", "A1", "species/ferret, area/a1, state/engagement, method/ephys"),
    "dogwood-2021-bat-echo": ("Echolocating bats attend to sounds", 2021, "bat", "IC", "species/bat, area/ic, state/attention"),
}
TEXTS = {
    "alder-2014-running-a1": [("Results", "The drop in firing was twenty percent during treadmill bouts and rose again at rest."),
                              ("Methods", "Extracellular probes recorded for one hour. Speed was sampled with an encoder.")],
    "birch-2018-running-v1": [("Results", "The rise in firing was forty percent during treadmill bouts and fell again at rest."),
                              ("Methods", "Calcium imaging ran for one hour. Speed was sampled with an encoder.")],
    "cedar-2020-ferret-engagement": [("Results", "Firing changed within seconds of the block switch, in both directions."),
                                     ("Methods", "Animals licked a spout to report targets. Speed was not measured.")],
    "dogwood-2021-bat-echo": [("Results", "Calls preceded spiking by ten milliseconds in every session."), ("Methods", "Microphones surrounded the flight room.")],
}
for key, (title, year, species, areas, tags) in PAPERS.items():
    page(key, title, year, species, areas, tags)
    legend = [("Figure 1", "Firing during treadmill bouts. " + "Panel text goes on and on with many words about axes. " * 90 + "The zebrafinchmarker is in panel z.")] if key.startswith("alder") else []
    (ROOT / "raw" / "papers" / f"{key}.xml").write_text(jats(title, f"We studied {title.lower()}.", TEXTS[key], legend), encoding="utf-8")

print(f"temp folder: {T}")
print("== 1. The text of a passage")
line = passagetext.paper_context("A title", "Alder et al. 2014", "[mouse, rat]", "[A1, M2]")
check(line == "A title (Alder et al. 2014; mouse, rat; A1, M2)", f"a paper's line: {line}")
check(passagetext.paper_context("A title", "", "", "") == "A title", "a paper with nothing but a title")
many = passagetext.paper_context("T", "X 2020", "", "[" + ", ".join(f"area number {i}" for i in range(40)) + "]")
check(len(many) < 150 and many.endswith(")") and "area number 7)" in many, f"a long list of areas is cut between areas: {many[-30:]}")
row = {"section": "Results > Sounds", "label": "", "text": "Firing fell."}
check(passagetext.embed_text(row, line) == f"{line}. Results > Sounds: Firing fell." and passagetext.embed_text(row) == "Results > Sounds: Firing fell.",
      "what is embedded: the paper's line, the heading, the passage")
check(passagetext.rerank_texts(row, line) == [f"{line}. Results > Sounds: Firing fell."], "what the reranker reads of a short passage")
long = {"section": "Figures", "label": "Figure 2", "text": " ".join(f"word{i}" for i in range(1100))}
pieces = passagetext.rerank_texts(long, "T (X 2020)")
check(1 < len(pieces) <= passagetext.WINDOWS and all(p.startswith("T (X 2020). Figures: Figure 2. word") for p in pieces)
      and max(map(len, pieces)) <= passagetext.WINDOW + 60 and "word0 " in pieces[0] and "word400" in " ".join(pieces),
      f"a long legend is read in {len(pieces)} pieces, each with the paper's line and cut between words")
check(set(pieces[0].split()) & set(pieces[1].split()) - set("T (X 2020). Figures: Figure 2.".split()), "pieces overlap")
check(len(passagetext.embed_text({"section": "", "label": "", "text": "x" * 50_000}, "T")) == passagetext.EMBED_CHARS, "a very long passage is cut before it is embedded")

from litwik import parse as reader  # noqa: E402

from litwik import pdftext  # noqa: E402

kept_xpdf, kept_download, kept_poppler = reader.xpdf, reader._download_xpdf, pdftext.poppler
reader.xpdf, pdftext.poppler = (lambda: (str(Path(__file__)), "4.06")), (lambda: ("poppler", "25.07"))
reader._download_xpdf = lambda: None  # no Xpdf to be had: not downloaded, and not Git for Windows' copy (test_get_xpdf covers those)
check(reader.pdftotext() == str(Path(__file__)), "supplements are read with Xpdf's pdftotext wherever a build is started")
reader.xpdf = lambda: None
check(reader.pdftotext() == "poppler", "a new paper is read with Poppler's where there is no Xpdf")
try:
    reader.pdftotext(strict=True)
    check(False, "an indexed paper read with Xpdf is not re-read with Poppler")
except reader.SupplementUnread:
    check(True, "an indexed paper read with Xpdf is not re-read with Poppler")
reader.xpdf, reader._download_xpdf, pdftext.poppler = kept_xpdf, kept_download, kept_poppler

print("\n== 2. Vectors: signs in memory, exact scores from disk")
conn = common.connect()
conn.executescript("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);" + vectors.ddl("toy"))
rng = np.random.default_rng(1)
centres = rng.normal(size=(40, 1024))
X = (centres[rng.integers(0, 40, 6000)] + 0.9 * rng.normal(size=(6000, 1024))).astype("float32")
X /= np.linalg.norm(X, axis=1, keepdims=True)
with conn:
    vectors.put(conn, "toy", range(1, 6001), X * 3)  # stored normalised, whatever comes in
q = X[123] + 0.3 * rng.normal(size=1024).astype("float32") / 32
q /= np.linalg.norm(q)
exact = list(np.argsort(-(X @ q))[:20] + 1)
got = vectors.nearest(conn, "toy", q, 20)
check([i for i, _ in got][:1] == exact[:1] and len(set(exact) & {i for i, _ in got}) >= 19, f"the nearest 20 of 6,000: {len(set(exact) & {i for i, _ in got})} of the exact 20")
check(abs(got[0][1] - float(X[got[0][0] - 1] @ q)) < 2e-3, "similarities are exact to half precision")
held = vectors.signs(conn, "toy")
check(held is vectors.signs(conn, "toy"), "the signs are read once")
at = held.ranges([(100, 150), (5990, 9999)])
check(len(at) == 51 + 11 and set(held.ids[at]) == set(range(100, 151)) | set(range(5990, 6001)), "positions of spans of ids")
few = vectors.nearest(conn, "toy", q, 5, at, held)
check(len(few) == 5 and {i for i, _ in few} <= set(held.ids[at].tolist()) and [i for i, _ in few] == [i for i, _ in sorted(
    ((int(i), float(X[i - 1] @ q)) for i in held.ids[at]), key=lambda x: -x[1])][:5], "a search limited to some rows is exact among them")
check(held.positions([5, 70000, 7]).tolist() == [4, 6], "ids without a vector are left out")
with conn:
    vectors.drop(conn, "toy", [got[0][0]])
again = vectors.nearest(conn, "toy", q, 20)
check(vectors.signs(conn, "toy") is not held and got[0][0] not in {i for i, _ in again}, "a dropped vector leaves the search, in a process that had read the signs")
vectors.forget()
check(len(vectors.signs(conn, "toy")) == 5999, "signs can be let go of and read again")

print("\n== 3. Build: passages, vectors, paper index")
_, out = quiet(build.build, sorted(PAPERS), True, True, encode)
conn = common.connect()
n_passages = conn.execute("SELECT count(*) FROM passages").fetchone()[0]
check(n_passages == 13 and conn.execute("SELECT count(*) FROM passage_codes").fetchone()[0] == 13 and build.missing_vectors(conn) == {}, f"{n_passages} passages, each with a vector")
check(any(t.startswith("Running suppresses tone responses in mouse auditory cortex (Alder et al. 2014; mouse; A1). Results: The drop") for t in ENCODED),
      "a passage is embedded with its paper's line")
check([r[0] for r in conn.execute("SELECT rowid FROM passages_fts WHERE passages_fts MATCH 'context:ferret'")] != []
      and conn.execute("SELECT count(*) FROM passages_fts WHERE passages_fts MATCH 'text:ferret AND section:results'").fetchone()[0] == 0,
      "words of a paper's line find its passages")
check(conn.execute("SELECT value FROM meta WHERE key = 'embed_text'").fetchone()[0] == passagetext.CONTEXT, "the database says which text its vectors are of")
check(conn.execute("SELECT count(*) FROM paper_docs").fetchone()[0] == 4 and conn.execute("SELECT count(*) FROM paper_tags").fetchone()[0] == 15,
      "the paper index has a document per paper, and the tags of the source pages (one page's are wrapped over two lines)")
before = list(ENCODED)
ENCODED.clear()
quiet(build.build, ["birch-2018-running-v1"], True, False, encode)
check(len([t for t in ENCODED if "visual" in t]) == 3 + 0 and conn.execute("SELECT count(*) FROM passages").fetchone()[0] == 13
      and conn.execute("SELECT count(*) FROM passage_codes").fetchone()[0] == 13
      and conn.execute("SELECT count(*) FROM passages_fts WHERE passages_fts MATCH 'calcium'").fetchone()[0] == 1,
      "rebuilding one paper replaces its passages, their words and their vectors, and nothing else")
ENCODED.clear()
quiet(build.build, ["birch-2018-running-v1"], False, False, encode)
hits = search.search("treadmill bouts", k=13, rerank=False, conn=conn)
check(ENCODED == [] and search.has_vectors(conn) == "signs" and build.missing_vectors(conn) == {"birch-2018-running-v1": 3}
      and conn.execute("SELECT value FROM meta WHERE key = 'embed_model'").fetchone()[0] == common.EMBED_MODEL
      and conn.execute("SELECT value FROM meta WHERE key = 'paperdoc_embed_model'").fetchone()[0] == common.EMBED_MODEL
      and conn.execute("SELECT count(*) FROM paperdoc_codes").fetchone()[0] == 4 and "birch-2018-running-v1" in {h["citekey"] for h in hits},
      "a run without embeddings leaves the vectors there are in use: its paper is found by words meanwhile")
quiet(build.index_only, True, encode)
check(build.missing_vectors(conn) == {}, "and the next run with embeddings makes its vectors")
with conn:
    conn.execute("DELETE FROM passage_codes WHERE id IN (SELECT id FROM passages WHERE citekey LIKE 'cedar%')")
check(build.missing_vectors(conn) == {"cedar-2020-ferret-engagement": 3} and any("3 passages have no vector" in w for w in evaluate.warnings(conn)),
      "passages that lost their vectors are noticed")
_, out = quiet(build.index_only, True, encode)
check(build.missing_vectors(conn) == {} and "3 passages of 1 papers" in out, "and a run without parsing makes them")
(ROOT / "wiki" / "sources" / "dogwood-2021-bat-echo.md").rename(ROOT / "dogwood.md")
quiet(build.build, [], True, True, encode)
check(conn.execute("SELECT count(*) FROM papers").fetchone()[0] == 3 and conn.execute("SELECT count(*) FROM paper_docs").fetchone()[0] == 3
      and conn.execute("SELECT count(*) FROM paper_tags WHERE citekey LIKE 'dogwood%'").fetchone()[0] == 0
      and conn.execute("SELECT count(*) FROM passage_vecs").fetchone()[0] == 10, "a paper whose page is gone leaves every index")
(ROOT / "dogwood.md").rename(ROOT / "wiki" / "sources" / "dogwood-2021-bat-echo.md")
quiet(build.build, ["dogwood-2021-bat-echo"], True, False, encode)

print("\n== 4. A knowledge base from before: full-text table and vectors as they were")
old = T / "old.sqlite"
was = common.connect(old)
was.executescript(build.SCHEMA)
was.executescript("""DROP TABLE passages_fts; DROP TABLE passage_codes; DROP TABLE passage_vecs;
CREATE VIRTUAL TABLE passages_fts USING fts5(text, section, label, content='passages', content_rowid='id', tokenize='porter unicode61');
CREATE VIRTUAL TABLE passages_vec USING vec0(embedding float[1024] distance_metric=cosine);""")
for table in ("papers", "passages", "refs", "passage_refs", "passage_figs"):
    rows = conn.execute(f"SELECT * FROM {table}").fetchall()
    if rows:
        was.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(rows[0]))})", [tuple(r) for r in rows])
for r in conn.execute("SELECT id, text, section, label FROM passages"):
    was.execute("INSERT INTO passages_fts(rowid, text, section, label) VALUES (?, ?, ?, ?)", tuple(r))
    was.execute("INSERT INTO passages_vec(rowid, embedding) VALUES (?, ?)", (r["id"], embed(r["text"]).tobytes()))
was.execute(f"INSERT INTO meta VALUES ('embed_model', '{common.EMBED_MODEL}')")
was.commit()
hits = search.search("drop in firing during treadmill bouts", k=3, conn=was)
check(search.has_vectors(was) == "vec0" and hits and hits[0]["pid"] == "alder-2014-running-a1#p1", "it is searched as before")
check(search.search("firing", k=3, conn=was, paper=["cedar-2020-ferret-engagement"])[0]["citekey"] == "cedar-2020-ferret-engagement", "also within some papers")
_, out = quiet(build.migrate_index, was)
check("made again" in out and was.execute("SELECT count(*) FROM passages_fts WHERE passages_fts MATCH 'context:ferret'").fetchone()[0] == 3
      and was.execute("SELECT count(*) FROM passages_fts WHERE passages_fts MATCH 'treadmill'").fetchone()[0] >= 2, "migrating makes the full-text table again, with the papers' lines")
check(quiet(build.migrate_index, was)[1] == "", "and only once")
was.executescript(build.SCHEMA)
with was:
    build.delete_paper(was, "alder-2014-running-a1")
check(was.execute("SELECT count(*) FROM passages_vec").fetchone()[0] == 9 and was.execute("SELECT count(*) FROM passages_fts WHERE passages_fts MATCH 'twenty'").fetchone()[0] == 0,
      "a deleted paper's rows leave the vectors of before too")
quiet(build.forget_stale, was, True)
quiet(build.finish_vectors, was, encode)
check(search.has_vectors(was) == "signs" and build.missing_vectors(was) == {}, "its passages get vectors of the new kind")
with was:
    was.execute("INSERT OR REPLACE INTO meta VALUES ('embed_text', 'context-0')")
_, out = quiet(build.forget_stale, was, True)
check("every passage is embedded again" in out and len(build.missing_vectors(was)) == 3, "vectors of another text are all made again")

print("\n== 5. The paper index")
from litwik import claims  # noqa: E402

claims.migrate(conn)
conn.execute("INSERT INTO general_findings (citekey, gid, statement, verified_evidence, verified_support) VALUES "
             "('cedar-2020-ferret-engagement', 'G1', 'Switching blocks of a quokkatask alters spiking within seconds', 1, 1), "
             "('cedar-2020-ferret-engagement', 'G2', 'A flagged narwhalfinding', 1, 0)")
conn.commit()
ENCODED.clear()
done, _ = quiet(paperindex.update, None, False, True, conn, encode)
check(done["indexed"] == 1 and done["unchanged"] == 3 and done["documents"] == 5 and len(ENCODED) == 2, "only the paper whose findings changed is done again")
check(conn.execute("SELECT count(*) FROM paper_docs WHERE text LIKE '%narwhalfinding%'").fetchone()[0] == 0, "a finding that failed a check is not in it")
check(paperindex.rank(conn, search.fts_query("quokkatask"), embed("quokkatask"), 5)[0] == "cedar-2020-ferret-engagement", "a paper is found by what it found")
check(paperindex.rank(conn, search.fts_query("running in visual cortex"), None, 5)[0] == "birch-2018-running-v1", "by words alone when there is no embedding")
check(quiet(paperindex.update, None, False, True, conn, encode)[0]["indexed"] == 0, "a second run has nothing to do")
codes = lambda: conn.execute("SELECT count(*) FROM paperdoc_codes").fetchone()[0]  # noqa: E731
conn.execute("INSERT INTO general_findings (citekey, gid, statement, verified_evidence, verified_support) VALUES "
             "('alder-2014-running-a1', 'G1', 'An axolotlword effect', 1, 1)")
conn.commit()
off, _ = quiet(paperindex.update, None, False, False, conn, encode)
check(off["indexed"] == 1 and off["unchanged"] == 3 and codes() == 4 and paperindex.rank(conn, search.fts_query("axolotlword"), None, 5)[0] == "alder-2014-running-a1",
      "a run without embeddings does the paper that changed by words, and the others keep their vectors")
check(paperindex.rank(conn, "", embed("quokkatask"), 5)[0] == "cedar-2020-ferret-engagement", "which are still searched")
on, _ = quiet(paperindex.update, None, False, True, conn, encode)
check(on["indexed"] == 1 and codes() == 6, "the next run with embeddings makes what was left")
with conn:
    conn.execute("DELETE FROM general_findings WHERE gid = 'G1' AND citekey LIKE 'alder%'")
    conn.execute("UPDATE meta SET value = 'none' WHERE key = 'paperdoc_embed_model'")
check(quiet(paperindex.update, None, False, True, conn, encode)[0]["indexed"] == 4 and codes() == 5, "the first run with embeddings does every paper")
check(paperindex.page_tags(ROOT / "nothing.md") == [] and paperindex.page_tags(ROOT / "wiki" / "sources" / "alder-2014-running-a1.md")
      == ["area/a1", "method/ephys", "species/mouse", "state/locomotion"], "tags are read from the frontmatter only, wrapped or not")

print("\n== 6. Filters and boosts")
check(paperindex.fields(conn)["species"] == {"mouse": 2, "bat": 1, "ferret": 1} and paperindex.years(conn) == (2014, 2021), "what a search can be limited to")
check(paperindex.matching(conn, None) is None and paperindex.matching(conn, {"species": []}) is None, "nothing asked for limits nothing")
check(paperindex.matching(conn, {"species": ["mouse", "ferret"], "area": "a1"}) == {"alder-2014-running-a1", "cedar-2020-ferret-engagement"}, "any value in a field, every field")
check(paperindex.matching(conn, {"species": "Species/Mouse", "year_from": 2016}) == {"birch-2018-running-v1"}, "written with its field, in any case, and with years")
for asked, words_in in (({"species": ["unicorn"]}, "mouse"), ({"planet": ["mars"]}, "species"), ({"year_from": "soon"}, "year")):
    try:
        paperindex.matching(conn, asked)
        check(False, f"{asked} should be refused")
    except paperindex.FilterError as exc:
        check(words_in in str(exc), f"refused: {exc}")
share = paperindex.boosted(conn, {"species": ["mouse"], "area": ["a1"]})
check(share == {"alder-2014-running-a1": 1.0, "birch-2018-running-v1": 0.5, "cedar-2020-ferret-engagement": 0.5}, f"a boost counts the fields a paper matches: {share}")
check(paperindex.boosted(conn, {"year_from": 2020}) == {"cedar-2020-ferret-engagement": 1.0, "dogwood-2021-bat-echo": 1.0}, "years count as a field of a boost")

print("\n== 7. The search")


def found(query: str, **options) -> list[str]:
    return [h["pid"] for h in search.search(query, conn=conn, **options)]


first = search.search("Running in mouse auditory cortex: how much did firing drop during treadmill bouts?", k=3, conn=conn)
check(first[0]["pid"] == "alder-2014-running-a1#p1" and first[0]["text"].startswith("The drop in firing") and "relevance" in first[0] and first[0]["layer"] == "paper",
      "the study named in the question decides between two papers that say the same; the text is the passage, verbatim")
check(search.search("Running in mouse visual cortex: how much did firing change during treadmill bouts?", k=1, conn=conn)[0]["citekey"] == "birch-2018-running-v1", "and the other way round")
check(found("treadmill bouts", filters={"area": ["v1"]}) and all(p.startswith("birch") for p in found("treadmill bouts", filters={"area": ["v1"]})), "a filter leaves every other paper out")
check(found("treadmill bouts", filters={"species": ["ferret"], "year_to": 2010}) == [], "a filter that nothing passes finds nothing")
check({p.split("#")[0] for p in found("treadmill bouts", paper=["birch-2018-running-v1", "nobody"])} == {"birch-2018-running-v1"}, "limited to some papers")
check({p.split("#")[0] for p in found("treadmill bouts", paper=["birch-2018-running-v1", "alder-2014-running-a1"], filters={"area": ["a1"]})} == {"alder-2014-running-a1"}, "papers and a filter together")
check(found("treadmill bouts", kind=["figure"]) == ["alder-2014-running-a1#fig1"], "limited to a kind of passage")
check(found("zebrafinchmarker", k=1) == ["alder-2014-running-a1#fig1"], "a long legend is found by its last words")
plain = found("firing during treadmill bouts", k=13, rerank=False)
pushed = search.search("firing during treadmill bouts", k=13, rerank=False, conn=conn, boost={"area": ["v1"]})
check(set(plain) == {h["pid"] for h in pushed} and len(plain) == 13 and pushed[0]["citekey"] == "birch-2018-running-v1" and plain[0].startswith("alder")
      and all(h["boosted"] == 1.0 for h in pushed if h["citekey"].startswith("birch")) and all("boosted" not in h for h in pushed if not h["citekey"].startswith("birch")),
      "a boost puts some papers forward, says so, and leaves nothing out")
check(not conn.in_transaction, "a search limited to some passages leaves no transaction open (it would keep every writer out)")
strong = search.search("Running in mouse auditory cortex: how much did firing drop during treadmill bouts?", k=1, conn=conn, boost={"species": ["bat"]})
check(strong[0]["pid"] == "alder-2014-running-a1#p1", "a boost for other papers does not bury the answer")
try:
    search.search("x", conn=conn, filters={"species": ["unicorn"]})
    check(False, "an unknown tag should be refused")
except paperindex.FilterError:
    check(True, "an unknown tag is refused, not an empty result")
with conn:  # the paper index knows nothing of a paper: its passages are still found
    paperindex.drop(conn, "dogwood-2021-bat-echo")
check(found("calls preceded spiking by ten milliseconds", k=1) == ["dogwood-2021-bat-echo#p1"], "a paper missing from the paper index is found by its passages")
quiet(paperindex.update, None, False, True, conn, encode)
with conn:  # no paper index at all, as in a knowledge base that has not been built since
    conn.execute("ALTER TABLE paper_docs RENAME TO paper_docs_away")
check(found("calls preceded spiking by ten milliseconds", k=1) == ["dogwood-2021-bat-echo#p1"], "a search needs no paper index")
with conn:
    conn.execute("ALTER TABLE paper_docs_away RENAME TO paper_docs")
real_relevance, real_candidates, real_hydrate = search.relevance, search.paper_candidates, search.hydrate
search.paper_candidates = lambda *a, **k: (list(range(8)), {i: 1 - i / 100 for i in range(8)})
search.hydrate = lambda c, ids, assets=None: [{"layer": "paper", "pid": f"{'one' if i < 6 else 'two'}#p{i}", "citekey": "one" if i < 6 else "two", "text": "t"} for i in ids]
search.relevance = lambda q, hits, model=None: [0.9] * 6 + [0.85] * 2
broad = [h["citekey"] for h in search.search("a topic", k=8, conn=conn)]
check(broad.index("two") <= 3 and set(broad) == {"one", "two"} and [h["relevance"] for h in search.search("a topic", k=1, conn=conn)] == [0.9],
      f"passages of a second paper that are nearly as relevant come before the fourth of the first ({broad})")
search.relevance = lambda q, hits, model=None: [0.9] * 6 + [0.2] * 2
check([h["citekey"] for h in search.search("one study", k=8, conn=conn)] == ["one"] * 6 + ["two"] * 2, "and passages that are much less relevant do not")
search.relevance, search.paper_candidates, search.hydrate = real_relevance, real_candidates, real_hydrate
calls: list[set | None] = []
real_bm25 = search.bm25
search.bm25 = lambda c, q, n, papers=None, kind=None: (calls.append(papers), real_bm25(c, q, n, papers, kind))[1]
found("task engagement in ferret auditory cortex")
check(len(calls) == 2 and calls[0] is None and calls[1] and "cedar-2020-ferret-engagement" in calls[1], "two stages: the whole corpus, and the papers the question is about")
by_words = real_bm25(conn, "firing during treadmill bouts", 50)
check(search.about(conn, by_words)[:2] == ["alder-2014-running-a1", "birch-2018-running-v1"] and search.about(conn, real_bm25(conn, "licked a spout", 50), [])[0] == "cedar-2020-ferret-engagement"
      and search.about(conn, [], []) == [], "which are those of the best passages, in the order of each one's best")
check(search.about(conn, real_bm25(conn, "quokkatask", 50), []) == [], "a paper's findings give it no place of its own: every paper counts by its passages")
calls.clear()
found("task engagement", paper=["cedar-2020-ferret-engagement"])
check(calls == [{"cedar-2020-ferret-engagement"}], "a search within a few papers needs no first stage")
search.bm25 = real_bm25
with conn:
    conn.execute("UPDATE meta SET value = 'none' WHERE key = 'embed_model'")
check(search.has_vectors(conn) is None and found("twenty percent", k=1) == ["alder-2014-running-a1#p1"], "a knowledge base without embeddings is searched by words")
with conn:
    conn.execute("UPDATE meta SET value = ? WHERE key = 'embed_model'", (common.EMBED_MODEL,))
check(search.fts_query("Firing and firing in the A1") == '"firing" OR "a1"', "a word counts once, and little words do not")
asked = search.passage_query(conn, "firing speed was sampled during treadmill bouts with an encoder while probes recorded for one hour and microphones surrounded animals licking spouts twenty forty percent zzzmissing")
check(asked.count(" OR ") == search.MAX_TERMS - 1 and '"microphones"' in asked and '"firing"' not in asked and '"zzzmissing"' not in asked,
      "a long question is matched by its rarest words, and not by one that no passage has")
check(search.passage_query(conn, "firing during treadmill bouts") == search.fts_query("firing during treadmill bouts"), "a short one by all of them")
huge = [{"section": "Figures", "label": "Figure 1", "text": "filler words here " * 4000 + "needleword", "context": "T"}, {"section": "", "label": "", "text": "needleword", "context": "T"}]
sizes: list[int] = []
search.rerank_scores = lambda pairs, model=None, batch_size=32: (sizes.extend(len(t) for _, t in pairs), overlap(pairs))[1]
scores = search.relevance("needleword", huge)
check(len(scores) == 2 and scores[1] == 1.0 and max(sizes) < 2300 and len(sizes) == passagetext.WINDOWS + 1, f"a 72,000-character passage asks the reranker for {len(sizes) - 1} pieces of at most {max(sizes)} characters")
search.rerank_scores = overlap


class Crowded:
    """A reranker on a GPU that has room for two pairs at a time."""

    tried: list[int] = []

    def predict(self, pairs, batch_size, show_progress_bar):
        import torch

        self.tried.append(batch_size)
        if batch_size > 2:
            raise torch.cuda.OutOfMemoryError("CUDA out of memory")
        return overlap(pairs)


class FullCard:
    """An embedder on a card that is full: it fails on every batch, and twice on a text alone before there is room."""

    def __init__(self, error, alone: int = 2):
        self.error, self.alone, self.batches = error, alone, []

    def encode(self, texts, **options):
        self.batches.append(len(texts))
        if len(texts) > 1 or self.alone > 0:
            self.alone -= len(texts) == 1
            raise self.error
        return np.vstack([embed(t) for t in texts])


waited: list[float] = []
search._pause = waited.append
search._MODELS["embed", common.EMBED_MODEL] = full = FullCard(RuntimeError("CUDA error: out of memory"))
made = ENCODE(["firing at rest", "probes"])
check(np.allclose(made[0], embed("firing at rest")) and full.batches == [2, 1, 1, 1, 1] and waited == [search.WAITS[0], search.WAITS[1]],
      "a build on a card that other programs fill does its texts one by one, and waits for room")
search._MODELS["embed", common.EMBED_MODEL] = FullCard(RuntimeError("CUDA error: device-side assert triggered"))
try:
    ENCODE(["a", "b"])
    check(False, "another error of the card should not be taken for a full one")
except RuntimeError as exc:
    check("assert" in str(exc), "another error of the card is not taken for a full one")
search._pause = search.time.sleep
del search._MODELS["embed", common.EMBED_MODEL]
search._MODELS["rerank", "crowded"] = Crowded()
check(SCORES([("firing", "firing"), ("firing", "probes")], "crowded") == [1.0, 0.0] and Crowded.tried == [search.RERANK_BATCH, 2], "a GPU out of memory is asked again, a few passages at a time")
check(search.tags_to_fields(["species/mouse", "species/rat", "area/a1"], 2010, None) == {"species": ["mouse", "rat"], "area": ["a1"], "year_from": 2010}, "tags and years as a filter")

print("\n== 8. What agents and the app are given")
wiki = config.active()
lookup = kb.Kb(wiki)
got = lookup.search_literature("firing during treadmill bouts", k=3, layer="paper", boost={"area": ["v1"]})
check(got and "context" not in got[0] and got[0]["boosted"] == 1.0, "a hit says it was boosted, and carries the passage only")
check("use mouse" in lookup.search_literature("x", filters={"species": ["unicorn"]})[0]["error"], "an unknown tag comes back as an error that lists the tags")
n_papers = conn.execute("SELECT count(*) FROM papers").fetchone()[0]
check(lookup.search_filters() == {"fields": paperindex.fields(conn), "years": [2014, 2021], "in_wiki": {"true": n_papers, "false": 0}},
      "the filters there are: tags by field, the years, and how many papers have a source page")
stats = lookup.corpus_stats()
check(stats["passages_without_vectors"] == 0 and stats["search_filters"]["species"]["mouse"] == 2 and not any(k.startswith("vectors:") for k in stats), "corpus_stats lists the tags and any passage without a vector")
draft = lookup.check_draft("The drop in firing was twenty percent during treadmill bouts in mouse auditory cortex.")
check(draft[0]["closest"][0]["pid"] == "alder-2014-running-a1#p1", "check_draft finds the passage for a sentence")
line = {"section": "Results", "label": "", "text": "Calls preceded spiking.", "context": "Bats attend to sounds"}
check(search.relevance("bats attend", [line]) == [1.0] and search.coverage("bats attend", [line]) == [0.0] and search.coverage("bats", []) == [],
      "whether a passage covers a statement is judged by its own text, not by its paper's line")
check(draft[0]["closest"][0]["relevance"] == 0.7 and calibrate.top_coverage(conn, [draft[0]["sentence"]]).round(3).tolist() == [0.7],
      "check_draft and the cutoff it is read against are measured the same way")

print("\n== 9. Eval")
gold = ROOT / "config" / "gold.jsonl"
items = [{"q": "Running in mouse auditory cortex: how much did firing drop during treadmill bouts?", "citekey": "alder-2014-running-a1", "must": "twenty percent"},
         {"q": "How long were calls before spiking in bats?", "citekey": "dogwood-2021-bat-echo", "must": ["ten milliseconds"], "set": "v2", "kind": "results"},
         {"q": "How did ferrets report targets during task engagement?", "citekey": "cedar-2020-ferret-engagement", "must": "licked a spout", "set": "v2", "kind": "methods"}]
gold.write_text("\n".join(json.dumps(i) for i in items) + "\n", encoding="utf-8")
loaded = evaluate.load()
check([i["set"] for i in loaded] == ["v1", "v2", "v2"] and len(evaluate.load("v2")) == 2 and isinstance(loaded[0]["must"], list), "questions without a set are v1")
check(quiet(evaluate.validate, conn, loaded)[0] == 0 and "IN THE ABSTRACT" in quiet(evaluate.validate, conn, [dict(loaded[0], must=["we studied"])])[1]
      and quiet(evaluate.validate, conn, [dict(loaded[0], must=["no such words"])])[0] == 1, "answers are checked: there, and not in the abstract")
ok = evaluate.judge(conn, loaded[0], [{"citekey": "birch-2018-running-v1", "pid": "x", "text": "y"}, {"citekey": "alder-2014-running-a1", "pid": "alder-2014-running-a1#p1", "text": "was twenty  percent"}])
check(ok["rank"] == 2 and ok["mrr"] == 0.5 and ok["hit@1"] == 0 and ok["hit@5"] == 1 and ok["paper@1"] == 0 and ok["paper@5"] == 1 and ok["near@10"] == 1, "the passage at the second place")
beside = evaluate.judge(conn, loaded[0], [{"citekey": "alder-2014-running-a1", "pid": "alder-2014-running-a1#p2", "text": "Extracellular probes"}])
check(beside["rank"] is None and beside["hit@10"] == 0 and beside["paper@1"] == 1 and beside["near@10"] == 1, "the paragraph beside it: the paper is found, and the passage is near")
away = evaluate.judge(conn, loaded[0], [{"citekey": "alder-2014-running-a1", "pid": "alder-2014-running-a1#fig1", "text": "a legend"}])
check(away["near@10"] == 0 and away["paper@1"] == 1, "a passage far from it is not near")
result = evaluate.score(conn, loaded, rerank=True)
check(result["n"] == 3 and result["hit@1"] == 1.0 and set(result["sets"]) == {"v1", "v2"} and result["sets"]["v2"]["n"] == 2 and set(result["kinds"]) == {"results", "methods"} and result["ms"]["median"] >= 0,
      "scores over all questions, by set and by kind, with the time a query takes")
(ROOT / "config" / "calibration.json").write_text(json.dumps({"covered": ["The drop in firing was twenty percent during treadmill bouts."],
                                                              "not_covered": ["Enzymes fold slowly in yeast."]}), encoding="utf-8")
code, out = quiet(calibrate.main)
cutoff = json.loads(conn.execute("SELECT value FROM meta WHERE key = 'novelty_calibration'").fetchone()[0])
check(code == 0 and cutoff["separated"] and cutoff["papers"] == 4 and 0 < cutoff["novelty_cutoff"] < 1 and cutoff["negatives_above"] == 0 and "listed as not covered" not in out,
      "the cutoff is calibrated, and says for how many papers")
(ROOT / "config" / "calibration.json").write_text(json.dumps({"covered": ["The drop in firing was twenty percent during treadmill bouts."],
                                                              "not_covered": ["The rise in firing was forty percent during treadmill bouts.", "Enzymes fold slowly in yeast."]}), encoding="utf-8")
code, out = quiet(calibrate.main)
grown = json.loads(conn.execute("SELECT value FROM meta WHERE key = 'novelty_calibration'").fetchone()[0])
check(code == 0 and not grown["separated"] and grown["novelty_cutoff"] <= grown["positives_p10"] and grown["positives_below"] <= 1 and grown["negatives_above"] == 1
      and "forty percent" in out and "Enzymes" not in out, "a statement the corpus came to cover is named, and the cutoff then follows the covered ones")
sys.argv = ["litwik eval", "--md"]
code, out = quiet(evaluate.main)
kept = json.loads(conn.execute("SELECT value FROM meta WHERE key = 'eval_rerank'").fetchone()[0])
check(code == 0 and "| all (n=3) | 1.000" in out and kept["hit@1"] == 1.0 and kept["papers"] == 4 and evaluate.HISTORY.exists(), "a run prints a table, and keeps its scores in the database and the history")
gold.write_text("\n".join(json.dumps(i) for i in [dict(items[0], must="no such words"), *items[1:]]) + "\n", encoding="utf-8")
code, out = quiet(evaluate.main)
check("0.667 (-0.333)" in out and "the change since" in out, "the next run shows what moved")
gold.write_text("\n".join(json.dumps(i) for i in [*items, dict(items[0], citekey="elm-2001-gone")]) + "\n", encoding="utf-8")
code, out = quiet(evaluate.main)
check("1 question left out, on papers that have left the wiki: elm-2001-gone" in out and "| all (n=3) | 1.000" in out, "a question on a paper that has left the wiki is left out, and the run says so")
page("elm-2001-gone", "A paper with a page and no text", 2001, "cat", "A1", "species/cat")
code, out = quiet(evaluate.main)
check("left out" not in out and "| all (n=4) | 0.750" in out, "one on a paper that has a page and is not indexed counts as a miss")
(ROOT / "wiki" / "sources" / "elm-2001-gone.md").unlink()
sys.argv = ["litwik eval", "--set", "v2"]
before_runs = evaluate.HISTORY.read_text(encoding="utf-8").count("\n")
quiet(evaluate.main)
check(evaluate.HISTORY.read_text(encoding="utf-8").count("\n") == before_runs, "a run on part of the questions is not kept")

print("\n== Models are let go when idle")
import time as _time  # noqa: E402

search._MODELS.clear()
search._MODELS["embed", "stand-in"] = object()
search._USED[0] = _time.monotonic()
kept_while_used = search.release(60) is False and search.is_loaded("stand-in")
search._USED[0] = _time.monotonic() - 120
before = search.RELEASED[0]
check(kept_while_used and search.release(60) is True and not search.is_loaded("stand-in") and not search._MODELS
      and search.RELEASED[0] == before + 1 and search.release() is False,
      "a model used a moment ago is kept; one idle past the wait is let go, once, and the next use loads it again")
check(search.IDLE_MINUTES == 3 and callable(search._watch), "three idle minutes is the wait unless LITWIK_IDLE_MINUTES says otherwise")
search._MODELS["embed", "stand-in"] = object()
mine = search._MODELS["embed", "stand-in"]  # as a tool that takes the model once and encodes with it in a long loop
search._USED[0] = _time.monotonic() - 3600
kept_while_held = search.release(60) is False and search.is_loaded("stand-in")
del mine
check(kept_while_held and search.release(60) is True and not search._MODELS,
      "a model a running tool still holds is kept however long it is, so no second copy is loaded beside it; it goes once the tool is done")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
conn.close()
was.close()
if passed == len(RESULTS):
    import gc
    import shutil

    gc.collect()  # connections left open: Windows keeps a folder whose database is open
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

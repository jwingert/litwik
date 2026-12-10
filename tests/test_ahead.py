"""Tests for full text ahead of the wiki (ahead.py): papers in the search that have no source page.

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_ahead.py

The fixtures are real JATS XML files in that wiki's raw/papers, which are only read. Everything else happens in a temp
wiki with its own database and full-text store; the download from PMC and the embedding model are stood in for. Nothing
is fetched and no model is loaded. The PDFs of sections 8 and 10 are made here and read with Poppler; without Poppler
those sections are skipped. Section 10 OCRs a scan with the Tesseract programs.tesseract() finds (litwik get-tesseract);
without it that check FAILs. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import paperpdf  # noqa: E402  (a paper as a PDF, made here)
from litwik import config  # noqa: E402

REAL = config.load(config.find(os.environ.get("LITWIK_WIKI", "ac-state-behavior"))).root / "raw" / "papers"  # read only
T = Path(tempfile.mkdtemp(prefix="litwik_ahead_test_"))
ROOT = T / "wiki"
os.environ.update({"LITWIK_WIKI": str(ROOT), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1", "LITWIK_NO_WIKIINDEX": "1"})
for name in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(name, None)
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


def quiet(fn, *args, **kwargs):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = fn(*args, **kwargs)
    return result, out.getvalue()


for sub in ("raw/papers", "raw/inbox", "raw/assets", "wiki/sources", "wiki/concepts", "discovery", "kb"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "ah"\ntitle = "Ahead test"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")

import numpy as np  # noqa: E402

from litwik import ahead, batch, build, common, paperindex, search, status  # noqa: E402  (after LITWIK_WIKI names the temp wiki)
from litwik.kb import Kb, _brief  # noqa: E402
from litwik.works import Works  # noqa: E402

W = common.WIKI
STORE = W.fulltext_dir
assert str(W.db_path).startswith(str(T)) and str(STORE).startswith(str(T)), (W.db_path, STORE)


def encode(texts: list[str]) -> np.ndarray:
    """Stands in for the embedding model: a fixed random vector per text."""
    return np.vstack([np.random.default_rng(zlib.crc32(t.encode())).normal(size=common.EMBED_DIM).astype("float32") for t in texts]) \
        if texts else np.zeros((0, common.EMBED_DIM), dtype="float32")


# four real articles: a DOI, a title, an author and body text each
FIX: list[dict] = []
for path in sorted(REAL.glob("*.xml")):
    if path.stem.endswith("-preprint") or "-supp-" in path.stem:
        continue
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        continue
    meta = ahead.front(root)
    if meta["doi"] and meta["title"] and meta["authors"] and meta["year"] and root.find("body") is not None \
            and not ahead.identity(root)["preprint"] and meta["doi"] not in {f["doi"] for f in FIX}:
        FIX.append(meta | {"path": path, "bytes": path.read_bytes()})
    if len(FIX) == 4:
        break
if len(FIX) < 4:
    print("skipped: the wiki named by LITWIK_WIKI has fewer than four XML files to use as fixtures")
    sys.exit(0)
A, B, C, D = FIX

db = sqlite3.connect(W.db_path)
db.executescript(common.CANDIDATES_DDL)
rows = [  # openalex, doi, pmcid, title, year, first_author, cited_by, decision, duplicate_of, citekey
    ("WA", A["doi"], "PMC0000001", A["title"], 2020, A["authors"][0], 900, "include", None, None),      # its DOI matches
    ("WB", "10.1101/a.preprint.of.b", "8000002", "A preprint of B", 2015, B["authors"][0], 80, "include", None, None),
    ("WB2", B["doi"], None, B["title"], B["year"], B["authors"][0], 5, "include", "WB", None),              # the same work's other record
    ("WC", None, "PMC0000003", C["title"].upper(), 2015, C["authors"][0], 60, "include", None, None),    # no DOI: the titles agree
    ("WD", "10.9999/something.else", "PMC0000004", "An unrelated study of something else", 2020, "Nobody N", 30, "include", None, None),
    ("WE", "10.9999/no.pmc", None, "No PMC id", 2019, "Nobody N", 20, "include", None, None),
    ("WF", "10.9999/in.the.wiki", "PMC0000006", "Already in the wiki", 2018, "Reader R", 10, "include", None, "reader-2018-wiki"),
    ("WG", "10.9999/being.ingested", "PMC0000007", "Being ingested", 2021, "Batch B", 10, "include", None, "batch-2021-ingested"),
    ("WH", "10.9999/excluded", "PMC0000008", "Excluded", 2021, "Out O", 99, "exclude", None, None),
    ("WI", "10.9999/not.open", "PMC0000009", "Not in the open dataset", 2022, "Closed C", 60, "include", None, None),
    ("WJ", "10.9999/did.not.come", "PMC0000010", "The download fails", 2022, "Flaky F", 55, "include", None, None)]
db.executemany("INSERT INTO candidates (openalex, doi, pmcid, title, year, first_author, cited_by, decision, duplicate_of, citekey) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
db.commit()
db.close()
(ROOT / "wiki" / "sources" / "reader-2018-wiki.md").write_text(
    "---\ntype: source\ntitle: Already in the wiki\ncitekey: reader-2018-wiki\nauthors: [Reader R]\nyear: 2018\njournal: J\n"
    "doi: 10.9999/in.the.wiki\nopenalex: WF\nraw: none (read from PMC full text)\nfigures: none\ntags: [species/rat]\n---\n\n# x\n", encoding="utf-8")
(ROOT / "raw" / "papers" / "batch-2021-ingested.xml").write_bytes(b"x")  # WG: a batch has fetched its files
(ROOT / "discovery" / "facet-tags.jsonl").write_text(
    json.dumps({"openalex": "WA", "tags": {"species/mouse": 1.0, "area/a1": 0.9, "area/basal-forebrain": 0.8, "state/arousal": 0.9},
                "fields": {"methods": ["two-photon"]}}) + "\n" + json.dumps({"openalex": "WB", "tags": {"species/ferret": 1.0}}) + "\n", encoding="utf-8")

SERVED = {"PMC0000001": A, "PMC8000002": B, "PMC0000003": C, "PMC0000004": D}
ASKED: list[str] = []


def get(pmcid: str):
    """Stands in for the download from PMC."""
    ASKED.append(pmcid)
    if pmcid in SERVED:
        return "fetched", SERVED[pmcid]["bytes"], ""
    if pmcid == "PMC0000010":
        return "failed", None, f"{pmcid}: the XML did not come (HTTP 503)"
    return "no-xml", None, f"{pmcid} is not in PMC's open dataset (or the listing did not answer)"


print("\n== 1. What the XML says, and which record it is")
check(A["authors"][0].split()[-1].isupper() and " " in A["authors"][0] and isinstance(A["year"], int) and A["journal"],
      f"a JATS file's own front matter gives its title, authors as 'Surname IN', year and journal ({A['authors'][0]}, {A['year']}, {A['journal'][:30]})")
check(ahead.same_work([A["doi"]], A["title"], {A["doi"]}, "") == "" and ahead.same_work(["10.7554/elife.12345.3"], "", {"10.7554/elife.12345"}, "") == ""
      and "not a DOI of this work" in ahead.same_work([A["doi"]], A["title"], {"10.1/other"}, A["title"])
      and ahead.same_work([A["doi"]], A["title"], set(), A["title"].upper()) == "" and "titles differ" in ahead.same_work([], "One thing", set(), "Another matter"),
      "a PMC record is this work when its XML names one of the work's DOIs; with no DOI to compare, when the titles agree")
key = ahead.name_for(A, set())
check(key.count("-") >= 2 and key.split("-")[1] == str(A["year"]) and ahead.name_for(A, {key}) != key and ahead.name_for(A, {key}) not in {key}
      and ahead._surname("Schneider DM") == "schneider" and ahead._surname("David M. Schneider") == "schneider"
      and ahead._surname("van der Heijden M") == "van-der-heijden",
      f"a citekey is made as batch keys makes them, and a taken name gets another ({key})")
check(ahead.tag_words(["area/a1", "area/basal-forebrain", "species/mouse"], "area") == "[A1, basal forebrain]"
      and ahead.tag_words(["species/mouse", "species/rat"], "species") == "[mouse, rat]" and ahead.tag_words(["species/mouse"], "area") == "",
      "a work's provisional tags become the words a source page would give: [A1, basal forebrain]")

print("\n== 2. Plan and fetch")
_, said = quiet(ahead.cmd_plan, 3)
_, told = quiet(ahead.cmd_status)
conn = ahead.open_db(write=False)
check(said.startswith("ahead plan: 6 works could be fetched from PMC") and "6  could be fetched next" in told and not ahead._has(conn, "ahead")
      and not STORE.exists(), "the plan and the status report without writing anything: not even the empty table")
conn = ahead.open_db()
todo, left = ahead.eligible(conn)
check([r["openalex"] for r in todo] == ["WA", "WI", "WJ", "WB", "WC", "WD"] and left["in the wiki"] == 1 and left["without a PMC id"] == 1
      and left["being ingested (their files are under raw/)"] == 1,
      f"a fetch would take the kept works with a PMC id and no source page, the most cited for their age first; the rest are left with the reason: {left}")
_, said = quiet(ahead.cmd_plan, 3)
check(said.startswith("ahead plan: 6 works could be fetched from PMC") and not STORE.exists() and not ASKED, "the plan says so and fetches nothing")
_, said = quiet(ahead.cmd_fetch, 0, False, get)
got = {r["openalex"]: dict(r) for r in conn.execute("SELECT * FROM ahead")}
check({k: v["state"] for k, v in got.items()} == {"WA": "fetched", "WB": "fetched", "WC": "fetched", "WD": "mismatch", "WI": "no-xml", "WJ": "failed"}
      and sorted(ASKED) == ["PMC0000001", "PMC0000003", "PMC0000004", "PMC0000009", "PMC0000010", "PMC8000002"],
      "fetch asks PMC for each by its PMC id and records what came: three kept, one mismatch, one not in the dataset, one failed download")
ka, kb_, kc = got["WA"]["citekey"], got["WB"]["citekey"], got["WC"]["citekey"]
check(sorted(p.name for p in STORE.glob("*")) == sorted(f"{k}.xml" for k in (ka, kb_, kc)) and (STORE / f"{ka}.xml").read_bytes() == A["bytes"]
      and [p.name for p in (ROOT / "raw" / "papers").glob("*")] == ["batch-2021-ingested.xml"] and got["WA"]["version"] == "published" and got["WA"]["doi"] == A["doi"],
      "the XML goes to the full-text store beside the database, named by the reserved citekey; nothing is written under raw/")
check(got["WB"]["doi"] == B["doi"] and "not a DOI of this work" in got["WD"]["note"] and got["WD"]["citekey"] is None and got["WD"]["file"] is None
      and got["WC"]["state"] == "fetched",
      "a record is kept when its XML names a DOI of any record of the work, or its title when there is no DOI; another article's file is not kept")
check(conn.execute("SELECT count(*) FROM candidates WHERE citekey IS NOT NULL").fetchone()[0] == 2
      and batch.reserved(conn) == {"WA": ka, "WB": kb_, "WC": kc} and {ka, kb_, kc} <= batch.taken_keys()
      and json.loads(got["WA"]["tags"]) == ["area/a1", "area/basal-forebrain", "species/mouse", "state/arousal"],
      "no citekey is written on a candidates row: the names are reserved in `ahead`, where batch keys reads them, with the work's tags")
found = status.read(W)
check(found["works"]["WA"]["stage"] == "fulltext" and found["works"]["WA"]["citekey"] == ka and found["works"]["WA"]["fulltext"] == "xml"
      and found["works"]["WD"]["stage"] == "scope" and found["counts"] == {"scope": 4, "fulltext": 4, "search": 0, "wiki": 1} and not found["to_record"]
      and not found["out_of_step"],
      f"the status counts a fetched work as full text on disk, under its reserved name: {found['counts']}")
ASKED.clear()
quiet(ahead.cmd_fetch, 0, False, get)
again = len(ASKED)
quiet(ahead.cmd_fetch, 0, True, get)
check(again == 0 and sorted(ASKED) == ["PMC0000009", "PMC0000010"],
      "a second fetch has nothing to do; --retry asks again for the ones that failed or were not in the dataset, never for a mismatch")

print("\n== 3. Index")
_, said = quiet(ahead.cmd_index, 0, True, False, encode)
conn = ahead.open_db()
conn.row_factory = sqlite3.Row
pa = {r["citekey"]: dict(r) for r in conn.execute("SELECT * FROM papers")}
n_pass = dict(conn.execute("SELECT citekey, count(*) FROM passages GROUP BY citekey").fetchall())
check(set(pa) == {ka, kb_, kc} and all(pa[k]["source_page"] == "" and pa[k]["evidence_basis"] == ahead.BASIS for k in pa)
      and pa[ka]["openalex"] == "WA" and pa[ka]["doi"] == A["doi"] and pa[ka]["title"] == A["title"] and pa[ka]["parsed_file"] == f"fulltext/{ka}.xml"
      and all(n_pass[k] > 10 for k in pa),
      f"each fetched paper is indexed with an empty source_page, its record's key and what its XML says of itself ({n_pass[ka]} passages for {ka})")
check(pa[ka]["species"] == "[mouse]" and pa[ka]["areas"] == "[A1, basal forebrain]" and pa[ka]["state_variables"] == "[arousal]"
      and pa[ka]["methods"] == "[two-photon]" and pa[ka]["cite"].endswith(str(A["year"])) and pa[ka]["authors"].startswith("[" + A["authors"][0]),
      f"its species, areas and methods are the work's provisional tags in words, for the paper's line in the search ({pa[ka]['cite']}; {pa[ka]['areas']})")
vec = conn.execute("SELECT count(*) FROM passages p JOIN passage_codes c ON c.id = p.id").fetchone()[0]
ctx = conn.execute("SELECT count(*) FROM passages_fts WHERE passages_fts MATCH 'context: \"basal forebrain\"'").fetchone()[0]
searched = dict(conn.execute(f"SELECT citekey, count(*) FROM passages WHERE {W.searched()} GROUP BY 1").fetchall())  # (back matter is not)
check(vec == sum(searched.values()) and ctx == searched[ka] and 0 < sum(n_pass.values()) - vec < 40 and conn.execute("SELECT count(*) FROM passages WHERE pid LIKE ?", (f"{ka}#p%",)).fetchone()[0] > 5
      and {r[0] for r in conn.execute("SELECT state FROM ahead WHERE citekey IS NOT NULL")} == {"indexed"},
      "every passage that is searched has its vector and its paper's line in the full-text index; paragraph IDs are <citekey>#p<N>")
tags = {r[0] for r in conn.execute("SELECT tag FROM paper_tags WHERE citekey = ?", (ka,))}
check(tags == {"area/a1", "area/basal-forebrain", "species/mouse", "state/arousal"} and paperindex.fields(conn)["species"] == {"ferret": 1, "mouse": 1}
      and conn.execute("SELECT count(*) FROM paper_docs WHERE citekey = ?", (ka,)).fetchone()[0] == 1
      and conn.execute("SELECT value FROM meta WHERE key = 'status_synced'").fetchone() is not None,
      "the paper index has the paper with its provisional tags, so filters and boosts work for it; the status table was written")
before = dict(conn.execute("SELECT pid, id FROM passages").fetchall())
_, said = quiet(ahead.cmd_index, 0, True, False, encode, [kb_, "nobody-1999-nothing"])
after = dict(conn.execute("SELECT pid, id FROM passages").fetchall())
check(set(after) == set(before) and all((after[p] == before[p]) != p.startswith(f"{kb_}#") for p in before) and "not in the store: nobody-1999-nothing" in said
      and "1 of 1: 1 indexed" in said and not build.missing_vectors(conn),
      "a paper named is parsed and indexed again, its passage IDs the same, and no other; a name that is not in the store is said")
found = status.read(W)
lib = Works(W)
check(found["works"]["WA"]["stage"] == "search" and found["works"]["WA"]["indexed"] and found["works"]["WA"]["passages"] == searched[ka]
      and found["counts"] == {"scope": 4, "fulltext": 1, "search": 3, "wiki": 1} and not found["out_of_step"]
      and lib.counts()["stages"] == found["counts"] and lib.counts()["ingested"] == 1
      and sorted(w["citekey"] for w in lib.listing(stage="search")["items"]) == sorted((ka, kb_, kc))
      and [w["id"] for w in lib.listing(ingested=True)["items"]] == ["WF"],
      f"the status and the Library show them as searchable, not in the wiki: {found['counts']}")

print("\n== 4. What agents and the search are told")
kb = Kb(W)
paper, stats = kb.get_paper(ka), kb.corpus_stats()
check(paper["in_wiki"] is False and paper["wiki_page"] is None and paper["abstract"] and stats["papers"] == 0 and stats["papers_ahead"] == 3
      and stats["passages_ahead"] == stats["passages"] == sum(searched.values()) and stats["passages"] + stats["passages_not_searched"] == sum(n_pass.values()),
      "get_paper says the paper has no source page; corpus_stats counts papers of the wiki and papers ahead of it apart")
check(kb.list_papers() == [] and sorted(p["citekey"] for p in kb.list_papers(in_wiki=False)) == sorted((ka, kb_, kc))
      and kb.search_filters()["in_wiki"] == {"true": 0, "false": 3},
      "list_papers lists the wiki's papers unless asked for those ahead; the search's filters say how many there are of each")
hit = search.hydrate(conn, [conn.execute("SELECT id FROM passages WHERE citekey = ? AND kind = 'body' LIMIT 1", (ka,)).fetchone()[0]])[0]
check(hit["in_wiki"] is False and _brief(hit)["in_wiki"] is False and "in_wiki" not in _brief(hit | {"in_wiki": True})
      and hit["context"].startswith(A["title"][:20]) and "A1" in hit["context"],
      "a hit from such a paper says in_wiki false (a hit from a paper of the wiki says nothing), and carries its paper's line")
import dataclasses  # noqa: E402

alone = Kb(dataclasses.replace(W, layers={"wiki": False}))  # the same knowledge base, read as a search-only wiki's
check(sorted(p["citekey"] for p in alone.list_papers()) == sorted((ka, kb_, kc)) and alone.corpus_stats()["papers"] == 3
      and "papers_ahead" not in alone.corpus_stats() and "in_wiki" not in alone.search_filters() and alone.list_papers(in_wiki=True) == [],
      "in a search-only wiki there is no such split: every indexed paper is listed and counted, and the filters do not offer in_wiki")
check(paperindex.matching(conn, {"in_wiki": ["false"]}) == {ka, kb_, kc} and paperindex.in_wiki({"in_wiki": ["true"]}) is True,
      "in_wiki may come as a one-element list, as an agent or `litwik search --tag in_wiki/true` sends it")
check(paperindex.matching(conn, {"in_wiki": False}) == {ka, kb_, kc} and paperindex.matching(conn, {"in_wiki": True}) == set()
      and paperindex.matching(conn, {"in_wiki": "true", "species": ["mouse"]}) == set() and paperindex.matching(conn, {"species": ["mouse"]}) == {ka}
      and paperindex.matching(conn, None) is None,
      "the filter in_wiki keeps a search to the papers that have a source page, or to those that have none")
errors = []
for bad in (lambda: paperindex.boosted(conn, {"in_wiki": True}), lambda: paperindex.matching(conn, {"in_wiki": "maybe"}),
            lambda: paperindex.matching(conn, {"nofield": ["x"]})):
    try:
        bad()
        errors.append("")
    except paperindex.FilterError as exc:
        errors.append(str(exc))
check("not a boost" in errors[0] and "true or false" in errors[1] and "in_wiki" in errors[2],
      "in_wiki is refused as a boost and must be true or false; an unknown field's error names it among the fields")

print("\n== 5. A build of the wiki leaves them alone")
(ROOT / "raw" / "papers" / "reader-2018-wiki.xml").write_bytes(D["bytes"])
_, said = quiet(build.build, ["reader-2018-wiki"], True, True, encode)  # as `litwik build`: every source page, full
conn = ahead.open_db()
conn.row_factory = sqlite3.Row
check({r[0]: r[1] for r in conn.execute("SELECT citekey, source_page FROM papers")} ==
      {ka: "", kb_: "", kc: "", "reader-2018-wiki": "wiki/sources/reader-2018-wiki.md"} and "removed from the knowledge base" not in said
      and dict(conn.execute("SELECT citekey, count(*) FROM passages GROUP BY citekey").fetchall()).get(ka) == n_pass[ka],
      "a full build indexes the paper that has a source page and neither rebuilds nor removes the papers indexed ahead")
_, said = quiet(build.build, [ka], True, False, encode)
check("indexed ahead of the wiki, left as it is" in said and conn.execute("SELECT source_page FROM papers WHERE citekey = ?", (ka,)).fetchone()[0] == "",
      "naming one in a build leaves it too, and says who rebuilds it")
check(paperindex.matching(conn, {"in_wiki": True}) == {"reader-2018-wiki"} and Kb(W).corpus_stats()["papers"] == 1
      and {r[0] for r in conn.execute("SELECT tag FROM paper_tags WHERE citekey = 'reader-2018-wiki'")} == {"species/rat"},
      "the wiki's own paper takes its tags from its source page and is the one in_wiki keeps")

print("\n== 6. The paper is ingested: the wiki takes over")
shutil.copy(STORE / f"{ka}.xml", ROOT / "raw" / "papers" / f"{ka}.xml")
(ROOT / "wiki" / "sources" / f"{ka}.md").write_text(
    f"---\ntype: source\ntitle: Read now\ncitekey: {ka}\nauthors: [Alpha A, Beta B, Gamma G]\nyear: {A['year']}\njournal: J\ndoi: {A['doi']}\n"
    f"openalex: WA\nraw: raw/papers/{ka}.xml\nfigures: none\nspecies: [mouse]\nareas: [A1]\ntags: [species/mouse, area/a1, state/locomotion]\n---\n\n# x\n",
    encoding="utf-8")
_, said = quiet(ahead.cmd_tidy, True)
check("0 would be taken out" in said, "with the page written and the build not yet run, tidy leaves the store's copy: the search still needs it")
ids_before = [r[0] for r in conn.execute("SELECT pid FROM passages WHERE citekey = ? AND pid LIKE '%#p%' ORDER BY ord", (ka,))]
quiet(build.build, [ka], True, False, encode)
row = conn.execute("SELECT source_page, title, parsed_file FROM papers WHERE citekey = ?", (ka,)).fetchone()
ids_after = [r[0] for r in conn.execute("SELECT pid FROM passages WHERE citekey = ? AND pid LIKE '%#p%' ORDER BY ord", (ka,))]
check(tuple(row) == (f"wiki/sources/{ka}.md", "Read now", f"raw/papers/{ka}.xml") and ids_before == ids_after and ids_after
      and {r[0] for r in conn.execute("SELECT tag FROM paper_tags WHERE citekey = ?", (ka,))} == {"species/mouse", "area/a1", "state/locomotion"},
      "litwik build then replaces the paper's rows from raw/ under the same citekey: the paragraph IDs are the same, the tags are the page's")
_, said = quiet(ahead.cmd_tidy)
check("1 taken out" in said and not (STORE / f"{ka}.xml").exists() and conn.execute("SELECT count(*) FROM ahead WHERE openalex = 'WA'").fetchone()[0] == 0
      and conn.execute("SELECT count(*) FROM passages WHERE citekey = ?", (ka,)).fetchone()[0] >= len(ids_after)
      and status.read(W)["works"]["WA"]["stage"] == "wiki",
      "tidy then drops the store's copy and the row, and leaves the wiki's index entry: the work is in the wiki")

print("\n== 7. A work leaves scope, or is taken out by hand")
conn.execute("UPDATE candidates SET decision = 'exclude' WHERE openalex = 'WB'")
conn.commit()
out = [o for o in status.read(W)["out_of_step"] if o["citekey"] == kb_]
check(len(out) == 1 and out[0]["what"] == "indexed ahead, but no longer wanted" and "litwik ahead tidy" in out[0]["detail"],
      "the status reports a paper indexed ahead whose work is no longer in scope, and names the tool")
_, said = quiet(ahead.cmd_tidy)
check("1 taken out" in said and conn.execute("SELECT count(*) FROM papers WHERE citekey = ?", (kb_,)).fetchone()[0] == 0
      and conn.execute("SELECT count(*) FROM passages WHERE citekey = ?", (kb_,)).fetchone()[0] == 0
      and conn.execute("SELECT count(*) FROM paper_tags WHERE citekey = ?", (kb_,)).fetchone()[0] == 0 and not (STORE / f"{kb_}.xml").exists()
      and not status.read(W)["out_of_step"] and kb_ not in batch.taken_keys(),
      "tidy takes it out of the index, the paper index and the store, and frees its name")
code, said = quiet(ahead.cmd_drop, [kc, "no-such-paper"])
check(code == 1 and "not known here: no-such-paper" in said and conn.execute("SELECT count(*) FROM papers WHERE citekey = ?", (kc,)).fetchone()[0] == 0
      and not list(STORE.glob("*.xml")) and conn.execute("SELECT count(*) FROM papers WHERE citekey = ?", (ka,)).fetchone()[0] == 1,
      "drop takes named papers out again and says which names it does not know; a paper of the wiki is never touched")
quiet(ahead.cmd_fetch, 0, False, get)
check({r[0]: r[1] for r in conn.execute("SELECT openalex, state FROM ahead WHERE state = 'fetched'")} == {"WC": "fetched"}
      and conn.execute("SELECT citekey FROM ahead WHERE openalex = 'WC'").fetchone()[0] == kc,
      "a dropped work can be fetched again and gets the same name; one in the wiki or out of scope is not fetched")

print("\n== 8. PDFs, for the works PMC gives no XML for")
from litwik import pdftext  # noqa: E402

if pdftext.poppler() is None:
    print("  skipped: Poppler's pdftotext is not installed")
else:
    conn.executescript(common.AUTHORS_DDL)
    conn.executemany("UPDATE candidates SET oa_pdf = ?, abstract = ?, type = ? WHERE openalex = ?", [
        ("https://papers.example.org/we.pdf", paperpdf.ABSTRACT, "article", "WE"),         # no PMC id: its PDF names its DOI
        ("https://journal.example.com/wi.pdf", paperpdf.ABSTRACT, "article", "WI"),        # PMC had no XML: its PDF names no DOI, but shows the title
        ("https://blocked.example.net/wj.pdf", "", "article", "WJ"),                       # the site answers a program with a web page
        ("https://papers.example.org/wd.pdf", "", "article", "WD")])                       # the PDF there is another paper's
    conn.executemany("INSERT INTO candidates (openalex, doi, pmcid, title, year, first_author, cited_by, decision, type, oa_pdf) VALUES (?, ?, ?, ?, ?, ?, ?, 'include', ?, ?)", [
        ("WK", "10.9999/nothing.open", None, "Nothing open at all", 2019, "Closed C", 5, "article", None),                    # no address on record
        ("WL", "10.9999/xml.first", "PMC0000012", "Its XML comes first", 2019, "First F", 5, "article", "https://papers.example.org/wl.pdf"),
        ("WM", "10.1101/2024.01.01.000001", None, "A preprint with an open PDF and nothing else", 2024, "Pre P", 3, "preprint", "https://papers.example.org/wm.pdf")])
    conn.execute("INSERT INTO work_authors (openalex, authors, source, updated) VALUES ('WE', ?, 'openalex', '2026-11-24')",
                 (json.dumps(["Ada B. Lovelace", "Charles Babbage", "Grace M. Hopper"]),))
    conn.commit()
    PDFS = {"https://papers.example.org/we.pdf": paperpdf.article(doi="10.9999/no.pmc", title="No PMC id"),
            "https://journal.example.com/wi.pdf": paperpdf.article(title="Not in the open dataset", name_doi=False),
            "https://papers.example.org/wd.pdf": paperpdf.article(doi="10.5555/another.paper", title="Another paper"),
            "https://papers.example.org/wm.pdf": paperpdf.article(doi="10.1101/2024.01.01.000001", title="A preprint with an open PDF and nothing else")}
    WENT: list[str] = []

    def get_pdf(url: str):
        """Stands in for the download of an open PDF."""
        WENT.append(url)
        if url in PDFS:
            return "fetched", PDFS[url], f"open PDF from {url.split('/')[2]}"
        return "no-pdf", None, f"{url.split('/')[2]} answered with a web page, not a PDF"

    check([r["openalex"] for r in ahead.eligible_pdf(conn)] == ["WI", "WJ", "WD", "WE", "WM"],
          "an open PDF is asked for when PMC's XML is not to be had: tried and refused, or no PMC id; a work whose XML was not tried yet waits, "
          "and so does one with no address on record")
    _, said = quiet(ahead.cmd_plan, 0)
    check("5 works without XML have an open PDF on record (litwik ahead fetch --pdf): papers.example.org 3" in said and not WENT,
          "the plan counts them, by the site that has the PDF, and fetches nothing")
    quiet(ahead.cmd_fetch_pdf, 0, False, get_pdf)
    got = {r["openalex"]: dict(r) for r in conn.execute("SELECT * FROM ahead")}
    ke, ki, km = got["WE"]["citekey"], got["WI"]["citekey"], got["WM"]["citekey"]
    check({k: got[k]["state"] for k in ("WE", "WI", "WJ", "WD", "WM")} == {"WE": "fetched", "WI": "fetched", "WJ": "no-pdf", "WD": "no-pdf", "WM": "fetched"}
          and sorted(WENT) == sorted(list(PDFS) + ["https://blocked.example.net/wj.pdf"]),
          "each address is asked once: a PDF of the work is kept, a web page or another paper's PDF is not")
    check(got["WE"]["file"] == f"{ke}.pdf" and (STORE / f"{ke}.pdf").read_bytes() == PDFS["https://papers.example.org/we.pdf"]
          and ke.startswith("lovelace-2019-") and got["WE"]["doi"] == "10.9999/no.pmc" and got["WE"]["version"] == "published"
          and got["WE"]["note"] == "open PDF from papers.example.org",
          "the PDF is in the store under a name made from the work's record, which is also where its DOI and version come from")
    check(got["WI"]["file"] == f"{ki}.pdf" and got["WI"]["doi"] == "10.9999/not.open" and got["WM"]["file"] == f"{km}-preprint.pdf" and got["WM"]["version"] == "preprint",
          "a PDF that names no DOI is the work's when its first page shows the title; a preprint's file carries -preprint")
    check("not a DOI of this work" in got["WD"]["note"] and "10.5555/another.paper" in got["WD"]["note"] and got["WD"]["citekey"] is None
          and "web page" in got["WJ"]["note"] and "blocked.example.net" in got["WJ"]["note"] and "wj.pdf" not in got["WJ"]["note"],
          "what was not kept says why, and names only the site, never the address")
    check([r["openalex"] for r in ahead.eligible_pdf(conn)] == [] and [r["openalex"] for r in ahead.eligible_pdf(conn, True)] == ["WJ", "WD"]
          and conn.execute("SELECT count(*) FROM candidates WHERE citekey IS NOT NULL").fetchone()[0] == 2,
          "a refused work is asked again only with --retry; nothing was written to the candidates' citekeys")

    mine, stray, forwiki, nodoi = T / "mine.pdf", T / "stray.pdf", T / "forwiki.pdf", T / "nodoi.pdf"
    mine.write_bytes(paperpdf.article(doi="10.9999/did.not.come", title="The download fails"))
    stray.write_bytes(paperpdf.article(doi="10.5555/not.in.scope", title="Not in scope"))
    forwiki.write_bytes(paperpdf.article(doi="10.9999/in.the.wiki", title="Already in the wiki"))
    nodoi.write_bytes(paperpdf.article(title="Something else entirely here", name_doi=False))
    code, said = quiet(ahead.cmd_add, [str(mine)])
    kj = conn.execute("SELECT citekey FROM ahead WHERE openalex = 'WJ'").fetchone()[0]
    check(code == 0 and f"mine.pdf: kept as {kj}.pdf" in said and (STORE / f"{kj}.pdf").is_file() and mine.is_file()
          and conn.execute("SELECT state, note FROM ahead WHERE openalex = 'WJ'").fetchone()[:] == ("fetched", "a PDF added from a file"),
          "a PDF you have is added for the work whose DOI it names: copied into the store, yours left where it is")
    code, said = quiet(ahead.cmd_add, [str(stray), str(forwiki), str(T / "none.pdf")])
    check(code == 1 and "stray.pdf: it names no DOI of a work in scope" in said and "forwiki.pdf: its work is in the wiki (reader-2018-wiki)" in said
          and "raw/inbox" in said and "none.pdf: no such file" in said,
          "a PDF of no work in scope is refused, and one of a paper of the wiki is sent to raw/inbox")
    code, said = quiet(ahead.cmd_add, [str(nodoi)], "WD")
    check(code == 1 and "nodoi.pdf: not kept" in said and "does not show the work's title" in said
          and conn.execute("SELECT state FROM ahead WHERE openalex = 'WD'").fetchone()[0] == "no-pdf",
          "a PDF named for a work is still checked: one that shows neither the work's DOI nor its title is not kept")

    quiet(ahead.cmd_index, 0, True, False, encode)
    pa = {r["citekey"]: dict(r) for r in conn.execute("SELECT * FROM papers WHERE citekey IN (?, ?, ?, ?)", (ke, ki, km, kj))}
    check(set(pa) == {ke, ki, km, kj} and all(v["source_page"] == "" and v["evidence_basis"] == ahead.BASIS for v in pa.values())
          and pa[ke]["parsed_file"] == f"fulltext/{ke}.pdf" and pa[km]["version"] == "preprint",
          "the PDFs are indexed like the XML files: papers with no source page, each with the file it was read from")
    check(pa[ke]["title"] == "No PMC id" and pa[ke]["authors"] == "[Lovelace AB, Babbage C, Hopper GM]" and pa[ke]["cite"] == "Lovelace et al. 2019"
          and pa[ke]["doi"] == "10.9999/no.pmc" and pa[ke]["year"] == 2019,
          "a PDF states nothing of itself, so the paper's title, authors and year are its record's, the authors in the form XML gives")
    pids = [r[0].split("#")[1] for r in conn.execute("SELECT pid FROM passages WHERE citekey = ? ORDER BY ord", (ke,))]
    check(pids == ["a1", "p1", "p2", "p3", "fig1", "p4", "p5", "p6", "fig2"]
          and conn.execute("SELECT text FROM passages WHERE pid = ?", (f"{ke}#a1",)).fetchone()[0] == paperpdf.ABSTRACT
          and conn.execute("SELECT count(*) FROM passages WHERE citekey = ? AND text LIKE '%Author3%'", (ke,)).fetchone()[0] == 0,
          "its passages are the abstract, the paragraphs and the legends, with the IDs a paper read from XML has; no reference is among them")
    check((STORE / f"{ke}.pdf.json").is_file() and pdftext.load(STORE / f"{ke}.pdf.json")["reader"] == pdftext.READER
          and conn.execute("SELECT count(*) FROM passages p LEFT JOIN passage_codes c ON c.id = p.id WHERE p.citekey = ? AND c.id IS NULL", (ke,)).fetchone()[0] == 0,
          "the reading is kept beside the PDF, and every passage has its vector")
    found = status.read(W)["works"]
    check(found["WE"]["stage"] == "search" and found["WE"]["citekey"] == ke and found["WE"]["fulltext"] == "pdf" and Kb(W).get_paper(ke)["in_wiki"] is False,
          "the status counts the work as searchable, its full text a PDF, and agents are told it is not in the wiki")
    (STORE / f"{ke}.pdf").write_bytes(paperpdf.article(doi="10.9999/no.pmc", title="No PMC id", references=3))
    quiet(ahead.cmd_index, 0, True, True, encode)
    check([r[0].split("#")[1] for r in conn.execute("SELECT pid FROM passages WHERE citekey = ? ORDER BY ord", (ke,))] == pids
          and conn.execute("SELECT count(*) FROM refs WHERE citekey = ?", (ke,)).fetchone()[0] == 10,
          "indexing everything again takes the kept reading: the paper's passage IDs stay what they were")
    quiet(ahead.cmd_drop, [ke])
    check(not (STORE / f"{ke}.pdf").exists() and not (STORE / f"{ke}.pdf.json").exists()
          and conn.execute("SELECT count(*) FROM papers WHERE citekey = ?", (ke,)).fetchone()[0] == 0 and (STORE / f"{ki}.pdf").exists(),
          "drop takes the PDF, its reading and the paper out again")
    s8 = ahead.summary(W)
    check(s8["files"] == len([q for q in STORE.iterdir() if q.suffix in (".xml", ".pdf")]) and s8["files"] >= 3 and s8["states"].get("no-pdf") == 1,
          "the summary counts the store's XML files and PDFs, not the readings kept beside them")

if pdftext.poppler() is not None:
    conn.executemany("INSERT INTO candidates (openalex, doi, title, year, first_author, cited_by, decision, type, oa_pdf) VALUES (?, ?, ?, ?, ?, ?, 'include', 'article', ?)",
                     [(f"WR{n}", f"10.9999/refused.{n}", f"Refused number {n}", 2018, "Shut S", 9 - n, f"https://refuses.example.net/r{n}.pdf") for n in range(8)]
                     + [(f"WX{n}", f"10.9999/resolver.{n}", f"Through a resolver {n}", 2018, "Pass P", 9 - n, f"https://doi.org/10.9999/resolver.{n}") for n in range(5)])
    conn.commit()
    WENT.clear()
    quiet(ahead.cmd_fetch_pdf, 0, False, get_pdf)
    asked = [u for u in WENT if "refuses.example.net" in u]
    notes = [r[0] for r in conn.execute("SELECT note FROM ahead WHERE openalex LIKE 'WR%'")]
    check(3 <= len(asked) <= 4 and sum("refuses programs: not asked" in n for n in notes) == 8 - len(asked)
          and len([u for u in WENT if "doi.org" in u]) == 5 and conn.execute("SELECT count(*) FROM ahead WHERE openalex LIKE 'WR%' AND state = 'no-pdf'").fetchone()[0] == 8,
          "a site that has refused three times in a row is not asked for its other papers in that run; a resolver, which passes on to many sites, always is")
    conn.execute("UPDATE candidates SET abstract = ? WHERE openalex = 'WK'", (paperpdf.ABSTRACT,))
    conn.commit()
    (STORE / "inbox").mkdir(exist_ok=True)
    (STORE / "inbox" / "WK.pdf").write_bytes(paperpdf.article(doi="10.9999/nothing.open", title="Nothing open at all"))
    _, said = quiet(ahead.cmd_index, 0, True, False, encode)
    kk = conn.execute("SELECT citekey, state, note FROM ahead WHERE openalex = 'WK'").fetchone()
    check("PDFs handed over by the browser extension: 1 taken in" in said and tuple(kk)[1:] == ("indexed", None) and not (STORE / "inbox" / "WK.pdf").exists()
          and (STORE / f"{kk[0]}.pdf").is_file() and conn.execute("SELECT count(*) FROM passages WHERE citekey = ?", (kk[0],)).fetchone()[0] == 9
          and ahead.summary(W)["staged"] == 0,
          "a PDF the browser extension handed over is taken into the store by the index step and indexed with the rest")

print("\n== 8b. Open locations OpenAlex lists now (fetch --locations)")
if pdftext.poppler() is None:
    print("  skipped: Poppler's pdftotext is not installed")
else:
    conn.executemany("INSERT INTO candidates (openalex, doi, title, year, first_author, cited_by, decision, type, oa_pdf) VALUES (?, ?, ?, ?, ?, ?, 'include', 'article', ?)", [
        ("WL1", "10.9999/located.one", "Located one", 2017, "Loc L", 40, None),                            # no address on record
        ("WL2", "10.9999/located.two", "Located two", 2017, "Loc L", 30, "https://landing.example.org/wl2"), # its address gave a web page
        ("WL3", "10.9999/located.three", "Located three", 2017, "Loc L", 20, None)])                        # OpenAlex lists no open PDF
    conn.execute("INSERT INTO ahead (openalex, state, note, fetched) VALUES ('WL2', 'no-pdf', 'landing.example.org answered with a web page, not a PDF', '2026-12-01')")
    conn.commit()
    LISTED = {"WL1": [{"is_oa": False, "pdf_url": "https://closed.example.com/wl1.pdf", "version": "publishedVersion"},
                      {"is_oa": True, "pdf_url": "https://www.biorxiv.org/wl1.full.pdf", "version": "acceptedVersion"},
                      {"is_oa": True, "pdf_url": "https://repo.example.edu/wl1.pdf", "version": "publishedVersion"}],
              "WL2": [{"is_oa": True, "pdf_url": "https://landing.example.org/wl2", "version": "publishedVersion"}],
              "WL3": [{"is_oa": True, "pdf_url": None, "version": "publishedVersion"}]}
    PDFS["https://repo.example.edu/wl1.pdf"] = paperpdf.article(doi="10.9999/located.one", title="Located one")
    ASKED_IDS: list[list[str]] = []

    def ask(ids: list[str]) -> dict:
        """Stands in for OpenAlex: the open PDF addresses of the works it knows."""
        ASKED_IDS.append(list(ids))
        return {i: ahead.open_pdf_urls({"locations": LISTED[i]}) for i in ids if i in LISTED}

    check(ahead.open_pdf_urls({"locations": LISTED["WL1"]}) == ["https://repo.example.edu/wl1.pdf", "https://www.biorxiv.org/wl1.full.pdf"],
          "only open locations with a PDF address are used, the version of record first and a preprint server last")
    el = [r["openalex"] for r in ahead.eligible_locations(conn)]
    check({"WL1", "WL2", "WL3"} <= set(el) and not {"WK", "WF", "WE"} & set(el),
          "OpenAlex is asked about works with no open PDF had: none on record, or the one on record gave none; not about works in the store or the wiki")
    _, said = quiet(ahead.cmd_plan, 0)
    check(f"{len(el)} works without XML or an open PDF could be asked of OpenAlex" in said, "the plan counts them")
    WENT.clear()
    quiet(ahead.cmd_fetch_locations, 0, False, get_pdf, ask)
    got = {r["openalex"]: dict(r) for r in conn.execute("SELECT * FROM ahead WHERE openalex LIKE 'WL%'")}
    check(got["WL1"]["state"] == "fetched" and got["WL1"]["note"] == "OpenAlex location: open PDF from repo.example.edu"
          and (STORE / got["WL1"]["file"]).read_bytes() == PDFS["https://repo.example.edu/wl1.pdf"],
          "the version of record's open PDF is kept, under a name made from the work's record")
    check("https://closed.example.com/wl1.pdf" not in WENT and "https://www.biorxiv.org/wl1.full.pdf" not in WENT
          and "https://landing.example.org/wl2" not in WENT,
          "a location OpenAlex does not mark open is never asked; once a PDF is had the preprint is not; the record's own address is not asked twice")
    check(got["WL2"]["state"] == "no-pdf" and "WL3" not in got
          and dict(conn.execute("SELECT openalex, pdfs FROM ahead_locations WHERE openalex LIKE 'WL%'").fetchall()) == {"WL1": 2, "WL2": 1, "WL3": 0},
          "every work asked about is remembered with how many open PDFs OpenAlex listed; a work with none keeps no row in ahead")
    check(sum(len(c) for c in ASKED_IDS) == len(el) and all(len(c) <= ahead.OPENALEX_CHUNK for c in ASKED_IDS)
          and [r["openalex"] for r in ahead.eligible_locations(conn)] == []
          and {"WL2", "WL3"} <= {r["openalex"] for r in ahead.eligible_locations(conn, True)},
          "OpenAlex is asked once per work, in chunks; again only with --retry")
    code, said = quiet(ahead.cmd_fetch_locations, 0, False, get_pdf, ask)
    check(code == 0 and "no work is waiting" in said, "a second run has nothing to do")
    import litwik.discover as discover_mod
    SENT: list[str] = []
    was_get = discover_mod.get
    discover_mod.get = lambda path, params: SENT.append(params["filter"]) or {"results": []}
    try:
        none_sent = ahead.ask_openalex(["PMID:123", "DOI:10.1/x"])
        mixed = ahead.ask_openalex(["W12", "PMID:123"])
    finally:
        discover_mod.get = was_get
    check(none_sent == {} and mixed == {} and SENT == ["openalex:W12"],
          "only OpenAlex work IDs are sent to OpenAlex; a record from another source is left out of the request")

print("\n== 9. A run that stops half way")
keys = [r[0] for r in conn.execute("SELECT citekey FROM ahead WHERE state = 'indexed' ORDER BY fetched, openalex")]
for k in keys:
    paperindex.drop(conn, k)
conn.commit()
CALLS: list[int] = []


def flaky(texts: list[str]) -> np.ndarray:
    """An embedding model whose card fills up at the third call: the second paper's passages."""
    CALLS.append(len(texts))
    if len(CALLS) > 2:
        raise RuntimeError("CUDA error: out of memory")
    return encode(texts)


ahead.EMBED_BATCH, batch_was = 1, ahead.EMBED_BATCH
try:
    quiet(ahead.cmd_index, 0, True, True, flaky)
    stopped = False
except RuntimeError:
    stopped = True
ahead.EMBED_BATCH = batch_was
have = {r[0] for r in conn.execute("SELECT citekey FROM paper_docs_state")}
check(len(keys) >= 2 and stopped and keys[0] in have and keys[1] not in have,
      "the papers done before the stop are whole: each batch's paper index is written with its vectors")
quiet(ahead.cmd_index, 0, True, True, encode)
have = {r[0] for r in conn.execute("SELECT citekey FROM paper_docs_state")}
check(set(keys) <= have and not build.missing_vectors(conn),
      "the next run finishes the rest: every paper is in the paper index and every passage has its vector")

print("\n== 10. A scan is OCR'd before it is checked")
from litwik import ocr, programs  # noqa: E402

SCAN_TITLE = "Pupil-linked arousal sharpens tone responses in mouse auditory cortex"


def scanned(name: str, doi: str) -> Path:
    """paperpdf.article(doi=doi) rendered at 150 dpi and saved by Pillow as a PDF of images only: a scan, no text layer."""
    import subprocess

    from PIL import Image

    src, pages = T / f"{name}.text.pdf", T / f"{name}_pages"
    src.write_bytes(paperpdf.article(doi=doi))
    pages.mkdir()
    pdftoppm = Path(pdftext.poppler()[0]).with_name("pdftoppm" + (".exe" if os.name == "nt" else ""))
    subprocess.run([str(pdftoppm), "-r", "150", "-png", str(src), str(pages / "p")], check=True, timeout=300)
    images = [Image.open(p).convert("RGB") for p in sorted(pages.glob("p-*.png"), key=lambda p: int(p.stem.rsplit("-", 1)[1]))]
    scan = T / f"{name}.pdf"
    images[0].save(scan, save_all=True, append_images=images[1:], resolution=150)
    return scan


def first_page(pdf: Path) -> str:
    import subprocess

    done = subprocess.run([pdftext.poppler()[0], "-enc", "UTF-8", "-l", "1", str(pdf), "-"], capture_output=True, timeout=120)
    return " ".join(done.stdout.decode("utf-8", "replace").split())


def test_scan_stored() -> str | None:
    """The OCR'd paper's file, for test_drop_removes_original."""
    path = scanned("scan_ws", "10.9999/a.scan")
    code, said = quiet(ahead.cmd_add, [str(path)], "WS")
    a = conn.execute("SELECT * FROM ahead WHERE openalex = 'WS'").fetchone()
    file = a["file"] if a is not None else None
    check(code == 0 and a is not None and a["state"] == "fetched" and file and SCAN_TITLE in first_page(STORE / file)
          and (STORE / (file + ".original")).read_bytes() == path.read_bytes() and "text by OCR" in (a["note"] or ""),
          f"test_scan_stored: a scan added for its work is stored with OCR text, its original beside it ({said.strip()[:200]!r}, "
          f"note {a['note'] if a is not None else None!r})")
    quiet(ahead.cmd_index, 0, True, False, encode)
    b = conn.execute("SELECT state, note FROM ahead WHERE openalex = 'WS'").fetchone()
    check(b is not None and b["state"] == "indexed" and "text by OCR" in (b["note"] or ""),
          f"test_scan_stored: after the index the note still says the text is by OCR ({tuple(b) if b is not None else None})")
    return file


def test_better_text_kept() -> None:
    path = T / "clean_wu.pdf"
    path.write_bytes(paperpdf.article(doi="10.9999/clean.text", title="A clean text paper about cortical gain control"))
    was_needs, was_ocr = ocr.needs_ocr, ocr.ocr_pdf
    ocr.needs_ocr = lambda pdf: "poor text"
    ocr.ocr_pdf = lambda pdf, out: {"words": 900, "letters": 5000, "latin": 1.0, "clean": 0.5, "ok": True, "engine": "Tesseract 5"}
    try:
        code, said = quiet(ahead.cmd_add, [str(path)], "WU")
    finally:
        ocr.needs_ocr, ocr.ocr_pdf = was_needs, was_ocr
    a = conn.execute("SELECT file, note FROM ahead WHERE openalex = 'WU'").fetchone()
    check(code == 0 and a is not None and a["file"] and (STORE / a["file"]).read_bytes() == path.read_bytes()
          and not (STORE / (a["file"] + ".original")).exists() and "text by OCR" not in (a["note"] or ""),
          f"test_better_text_kept: an OCR text less clean than the PDF's own leaves the PDF as it was ({said.strip()[:200]!r})")


def test_poor_text_kept_without_ocr() -> None:
    path = T / "poor_wv.pdf"
    path.write_bytes(paperpdf.article(doi="10.9999/poor.text", title="A poorly scanned paper about cortical gain control"))
    was_needs, was_ocr = ocr.needs_ocr, ocr.ocr_pdf

    def missing(pdf, out):
        raise ocr.Missing("Tesseract is not installed")
    ocr.needs_ocr, ocr.ocr_pdf = (lambda pdf: "poor text"), missing
    try:
        code, said = quiet(ahead.cmd_add, [str(path)], "WV")
    finally:
        ocr.needs_ocr, ocr.ocr_pdf = was_needs, was_ocr
    a = conn.execute("SELECT file, note FROM ahead WHERE openalex = 'WV'").fetchone()
    check(code == 0 and a is not None and a["file"] and (STORE / a["file"]).read_bytes() == path.read_bytes()
          and not (STORE / (a["file"] + ".original")).exists(),
          f"test_poor_text_kept_without_ocr: a readable PDF with poor text is kept as it is when Tesseract is missing ({said.strip()[:200]!r})")


def test_no_tesseract_waits() -> None:
    (STORE / "inbox").mkdir(exist_ok=True)
    staged = STORE / "inbox" / "WT.pdf"
    shutil.copyfile(scanned("scan_wt", "10.9999/waits.for.ocr"), staged)
    was = programs.tesseract
    programs.tesseract = lambda *args, **kwargs: None
    try:
        counts = ahead.take_staged(conn)
    finally:
        programs.tesseract = was
    check(staged.is_file() and not list((STORE / "inbox").glob("WT.pdf*.refused"))
          and counts == {"waiting for Tesseract (run litwik get-tesseract)": 1}
          and conn.execute("SELECT count(*) FROM ahead WHERE openalex = 'WT'").fetchone()[0] == 0,
          f"test_no_tesseract_waits: without Tesseract a staged scan stays in the inbox, not set aside ({counts})")
    staged.unlink(missing_ok=True)


def test_drop_removes_original(file: str | None) -> None:
    a = conn.execute("SELECT * FROM ahead WHERE openalex = 'WS'").fetchone()
    had = a is not None and file is not None and (STORE / file).is_file() and (STORE / (file + ".original")).is_file()
    if a is not None:
        ahead._remove(conn, a)
    check(had and not (STORE / file).exists() and not (STORE / (file + ".original")).exists(),
          "test_drop_removes_original: _remove takes the OCR'd PDF and its original out of the store")


if pdftext.poppler() is None:
    print("  skipped: Poppler's pdftotext is not installed")
else:
    conn.executemany("INSERT INTO candidates (openalex, doi, title, year, first_author, cited_by, decision, type) VALUES (?, ?, ?, ?, ?, ?, 'include', 'article')", [
        ("WS", "10.9999/a.scan", SCAN_TITLE, 2019, "Lovelace AB", 4),
        ("WU", "10.9999/clean.text", "A clean text paper about cortical gain control", 2019, "Lovelace AB", 4),
        ("WT", "10.9999/waits.for.ocr", SCAN_TITLE, 2019, "Lovelace AB", 4),
        ("WV", "10.9999/poor.text", "A poorly scanned paper about cortical gain control", 2019, "Lovelace AB", 4)])
    conn.commit()
    check(programs.tesseract() is not None, "Tesseract is installed (test_scan_stored needs it: litwik get-tesseract)")
    scan_file = test_scan_stored()
    test_better_text_kept()
    test_poor_text_kept_without_ocr()
    test_no_tesseract_waits()
    test_drop_removes_original(scan_file)

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
conn.close()
shutil.rmtree(T, ignore_errors=True)
sys.exit(0 if passed == len(RESULTS) else 1)

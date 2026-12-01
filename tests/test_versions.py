"""Tests for the preprint / version-of-record file convention and the preprint-page upgrade (a wiki's CLAUDE.md,
sections 3 and 6).

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_versions.py

The fixtures are real JATS XML and one supplement PDF in that wiki's raw/papers, which are only read. Everything
else happens in a temp folder: module paths are patched there, the databases are temp files, and the network
(OpenAlex, PMC, Crossref, Europe PMC, PDF hosts) is faked. Nothing in the wiki or its real knowledge base is
written. Exit code 0 when every check passes.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
T = Path(tempfile.mkdtemp(prefix="litwik_versions_test_"))
os.environ["LITWIK_KB_DIR"] = str(T / "kb")
os.environ["LITWIK_SPEND_DIR"] = str(T / "spend")  # the stand-in decision model's calls are not logged as real spending
os.environ["LITWIK_DB"] = str(T / "kb" / "ac.sqlite")
sys.path.insert(0, str(SRC))
from litwik import common  # noqa: E402
from litwik import figures  # noqa: E402
from litwik import fetch_paper  # noqa: E402
from litwik import jats_text  # noqa: E402
from litwik import parse  # noqa: E402
from litwik import build  # noqa: E402
from litwik import discover  # noqa: E402
from litwik import dedupe  # noqa: E402

VAULT = common.VAULT  # the wiki whose raw/papers supplies the fixtures
REAL = VAULT / "raw" / "papers"

PAPERS, ASSETS, SOURCES = T / "raw" / "papers", T / "raw" / "assets", T / "wiki" / "sources"
for d in (PAPERS, ASSETS, SOURCES, T / "kb", T / "dedupe", T / "wiki" / "concepts", T / "raw" / "notes"):
    d.mkdir(parents=True, exist_ok=True)
assert str(common.DB_PATH).startswith(str(T)), common.DB_PATH
for mod in (figures, fetch_paper, jats_text, parse):
    for k, v in (("PAPERS", PAPERS), ("ASSETS", ASSETS)):
        if hasattr(mod, k):
            setattr(mod, k, v)
fetch_paper.ROOT = T
parse.SOURCES = build.SOURCES = discover.SOURCES = SOURCES
dedupe.DIR, dedupe.DISCOVERY = T / "dedupe", T

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg)


def run(fn, argv: list[str]):
    sys.argv = argv
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            code = fn()
        except SystemExit as e:
            code = e.code
    return code, out.getvalue()


def hrefs(xml: Path) -> list[str]:
    root = ET.parse(xml).getroot()
    return [Path(el.get(figures.XLINK)).name for el in root.iter()
            if el.tag in ("graphic", "media") and (el.get(figures.XLINK) or "").lower().endswith(figures.IMAGE_EXT)]


def snapshot() -> dict[str, str]:
    return {str(p.relative_to(T)): hashlib.md5(p.read_bytes()).hexdigest() for p in (T / "raw").rglob("*") if p.is_file()}


def retag(src: Path, doi: str, manuscript: str = "", version_doi: str = "", state: str = "") -> bytes:
    """A real PMC XML with its article IDs replaced: the record then names `doi` (and a version DOI, an author
    manuscript ID) and declares its state ('preprint' or 'vor') the way PMC's own XML does."""
    text = src.read_text(encoding="utf-8")
    ids = f'<article-id pub-id-type="doi">{doi}</article-id>'
    ids += f'<article-id pub-id-type="doi" specific-use="version">{version_doi}</article-id>' if version_doi else ""
    ids += f'<article-id pub-id-type="manuscript-id">{manuscript}</article-id>' if manuscript else ""
    ids += {"preprint": '<article-version article-version-type="status">preprint</article-version>',
            "vor": '<article-version article-version-type="publication-state">version of record</article-version>',
            "": ""}[state]
    text = re.sub(r'<article-id pub-id-type="manuscript-id[^"]*">[^<]*</article-id>', "", text)
    text, n = re.subn(r'<article-id pub-id-type="doi"[^>]*>[^<]*</article-id>', ids, text, count=1)
    assert n == 1, src
    return text.encode("utf-8")


# ---------------------------------------------------------------- fake network
CONTENT: dict[str, bytes] = {}
LISTINGS: dict[str, dict[str, int]] = {}
WORKS: dict[str, dict] = {}  # fetch_paper: requested DOI -> the work OpenAlex answers with
BYDOI: dict[str, list[dict]] = {}  # discover.by_doi: page DOI -> works OpenAlex returns


def pmc(pmcid: str, xml_bytes: bytes, images_from: Path) -> None:
    v = f"{pmcid}.1"
    files = {f"{v}/{v}.pdf": b"%PDF-1.4 main " + pmcid.encode(), f"{v}/{v}.xml": xml_bytes,
             f"{v}/media-1.pdf": b"%PDF-1.4 supplement " + pmcid.encode()}
    files |= {f"{v}/{h}": b"image " + h.encode() + pmcid.encode() for h in hrefs(images_from)}
    LISTINGS[pmcid] = {k: len(b) for k, b in files.items()}
    CONTENT.update({f"{fetch_paper.S3}/{k}": b for k, b in files.items()})


def work(wid, doi, typ, pmcid=None, year=2021, locations=(), returned_doi=None, title=None, author="Jane Smith"):
    return {"id": f"https://openalex.org/{wid}", "doi": f"https://doi.org/{returned_doi or doi}", "type": typ,
            "ids": {"pmcid": f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmcid}"} if pmcid else {},
            "display_name": title or "Motor cortex predicts the sounds of self-generated movements",
            "publication_year": year, "cited_by_count": 0,
            "primary_location": {"source": {"display_name": "bioRxiv" if typ == "preprint" else "Fake J"}},
            "authorships": [{"author": {"display_name": author}}],
            "open_access": {"oa_status": "green", "oa_url": ""}, "abstract_inverted_index": None,
            "locations": list(locations)}


def fake_request(url, method="GET"):
    if url in CONTENT:
        return 200, CONTENT[url] if method == "GET" else b""
    return 404, b""


fetch_paper.openalex_work = lambda doi: WORKS.get(doi.lower(), {})
fetch_paper.pmc_files = lambda pmcid: LISTINGS.get(pmcid, {})
fetch_paper.request = fake_request
fetch_paper.publisher_pdf = lambda doi: (None, "publisher page: not asked in tests")
discover.by_doi = lambda dois: [w for d in dois for w in BYDOI.get(d, [])]
dedupe.get = lambda path, params: {}  # OpenAlex lookups in dedupe answer 'unknown' unless a section fakes them
dedupe.SOURCES = SOURCES


def no_network(*args, **kwargs):
    raise AssertionError(f"a test reached the network: {args[0] if args else kwargs}")


import urllib.request  # noqa: E402

urllib.request.urlopen = no_network  # anything not faked fails at once instead of calling a real API

CK = "smith-2021-motor"
PRE_DOI, VOR_DOI = "10.1101/2021.01.01.000001", "10.1016/j.fake.2022.000001"
PRE_XML, VOR_XML = REAL / "schneider-2018-learned-suppression.xml", REAL / "schneider-2014-corollary-discharge.xml"
pmc("PMC900001", retag(PRE_XML, PRE_DOI, state="preprint"), PRE_XML)
pmc("PMC900002", retag(VOR_XML, VOR_DOI, manuscript="NIHMS900002"), VOR_XML)
CONTENT["https://www.biorxiv.org/content/x.full.pdf"] = b"%PDF-1.4 biorxiv"
CONTENT["https://journal.example/vor.pdf"] = b"%PDF-1.4 journal"
WORKS[PRE_DOI] = work("W_P", PRE_DOI, "preprint", "PMC900001", 2021, [
    {"pdf_url": "https://www.biorxiv.org/content/x.full.pdf", "version": "submittedVersion"},
    {"pdf_url": "https://journal.example/vor.pdf", "version": "publishedVersion"}])
WORKS[VOR_DOI] = work("W_A", VOR_DOI, "article", "PMC900002", 2022)
WORKS["10.1101/2021.09.09.999999"] = work("W_X", "10.1101/2021.09.09.999999", "preprint",
                                          returned_doi="10.1101/2021.09.09.888888")
BYDOI[PRE_DOI], BYDOI[VOR_DOI] = [WORKS[PRE_DOI]], [WORKS[VOR_DOI]]


def page(ck, doi, raw, kind, figs="images", year=2021, body="", root=SOURCES, extra=""):
    (root / f"{ck}.md").write_text(
        f"---\ntype: source\ntitle: Test {ck}\ncreated: 2026-11-21\nupdated: 2026-11-21\ntags: []\ncitekey: {ck}\n"
        f"authors: [Smith J]\nyear: {year}\njournal: X\ndoi: {doi}\nsource_kind: {kind}\nraw: {raw}\n{extra}"
        f"evidence_basis: full-text\nfigures: {figs}\nhuman_reviewed: false\n---\n\n# Test\n\nSee [[test-concept]].\n{body}\n",
        encoding="utf-8")


FP = fetch_paper.main
print(f"temp folder: {T}")

print("\n== 1. Fetch guard: nothing is written when the version can't be confirmed")
before = snapshot()
code, out = run(FP, ["fetch_paper.py", CK, "--doi", PRE_DOI])
check(code == 1 and "add --preprint" in out, "preprint DOI without --preprint: stopped")
code, out = run(FP, ["fetch_paper.py", CK, "--doi", VOR_DOI, "--preprint"])
check(code == 1 and "'article'" in out, "--preprint on a version-of-record DOI: stopped")
code, out = run(FP, ["fetch_paper.py", CK, "--doi", "10.9999/not.in.openalex"])
check(code == 1 and "no answer" in out, "DOI OpenAlex doesn't know: stopped")
code, out = run(FP, ["fetch_paper.py", CK, "--doi", "10.1101/2021.09.09.999999", "--preprint"])
check(code == 1 and "under the work" in out and "merged" in out, "OpenAlex files the DOI under another work: stopped")
code, out = run(FP, ["fetch_paper.py", CK, "--doi", PRE_DOI, "--dry-run"])
check(code == 1 and "would stop" in out, "dry run with a disputed version: lists, exits 1")
code, out = run(FP, ["fetch_paper.py", CK, "--doi", "10.1101/2021.09.09.999999", "--preprint", "--dry-run", "--force"])
check(code == 0 and "warning" in out, "dry run with --force: exits 0 with a warning")
for form in (f"https://dx.doi.org/{VOR_DOI}", f"doi:{VOR_DOI.upper()}", f"HTTPS://DOI.ORG/{VOR_DOI}"):
    code, out = run(FP, ["fetch_paper.py", CK, "--doi", form, "--dry-run"])
    check(code == 0 and "would stop" not in out, f"DOI written as {form.split('10.')[0] or 'bare'}...: accepted")
check(snapshot() == before, "no file was written by any refused or dry run")

print("\n== 2. Fetch a kept preprint: every file carries -preprint")
code, out = run(FP, ["fetch_paper.py", CK, "--doi", PRE_DOI, "--preprint"])
names = sorted(p.name for p in PAPERS.iterdir())
check(code == 0, f"exit 0 (got {code})")
check(names == [f"{CK}-preprint-supp-1.pdf", f"{CK}-preprint.pdf", f"{CK}-preprint.xml"], f"paper files: {names}")
imgs = sorted(p.name for p in (ASSETS / CK).iterdir())
check(imgs and all(n.startswith(f"{CK}-preprint-") for n in imgs), f"{len(imgs)} images, all named {CK}-preprint-*")
check(f"{CK}-preprint-edfig1.jpg" in imgs, "images named by label (edfig1)")
check("not fetched  https://journal.example/vor.pdf" in out, "a published-looking location is reported, not saved")
check(b"journal" not in (PAPERS / f"{CK}-preprint.pdf").read_bytes(), "the preprint PDF is not the journal copy")
check((PAPERS / f"{CK}-preprint.xml").read_bytes() == CONTENT[f"{fetch_paper.S3}/PMC900001.1/PMC900001.1.xml"],
      "the XML checked for identity is the XML saved")

print("\n== 3. Parse and build the preprint page")
page(CK, PRE_DOI, f"raw/papers/{CK}-preprint.xml", "preprint")
p = parse.parse(CK)
check(p and p.version == "preprint" and p.xml == f"raw/papers/{CK}-preprint.xml", f"parsed {p and p.version}, {p and p.xml}")
check(not any("preprint" in x.pid for x in p.passages), "no passage ID mentions 'preprint' (IDs are version-independent)")
figs_ = [x for x in p.passages if x.kind == "figure"]
check(figs_ and all(x.image and x.image.startswith(f"{CK}/{CK}-preprint-") and (ASSETS / x.image).exists() for x in figs_),
      f"{len(figs_)} figure passages, each with its -preprint image, stored relative to raw/assets")
TWIN = "twin-2021-motor"  # the same document filed as a version of record must parse the same
(PAPERS / f"{TWIN}.xml").write_bytes((PAPERS / f"{CK}-preprint.xml").read_bytes())
(ASSETS / TWIN).mkdir()
for f in figures.figures(TWIN):
    (ASSETS / TWIN / f["name"]).write_bytes(b"x")
page(TWIN, "10.0/twin", f"raw/papers/{TWIN}.xml", "primary")
q = parse.parse(TWIN)
same = len(p.passages) == len(q.passages) and all(
    a.pid == b.pid.replace(TWIN, CK) and a.text == b.text and a.figs == b.figs and a.refs == b.refs and a.kind == b.kind
    and Path(a.image).name.replace(f"{CK}-preprint-", "") == Path(b.image).name.replace(f"{TWIN}-", "")
    for a, b in zip(p.passages, q.passages))
check(same, f"preprint parse == version-of-record parse of the same XML ({len(p.passages)} passages)")
body_figs = {f for x in p.passages if x.kind == "body" for f in x.figs}
fig_ids = {x.pid.split("#")[1] for x in p.passages if x.kind in ("figure", "table")}
check(body_figs and body_figs <= fig_ids, "body figure references resolve to figure IDs")
(SOURCES / f"{TWIN}.md").unlink()
shutil.rmtree(ASSETS / TWIN)
(PAPERS / f"{TWIN}.xml").unlink()
shutil.copy(REAL / "zhou-2014-scaling-down-supp-1.pdf", PAPERS / "supp-2020-test-preprint-supp-1.pdf")
pre_s = parse.parse_supplements("supp-2020-test", [], preprint=True)
vor_s = parse.parse_supplements("supp-2020-test", [], preprint=False)
check(pre_s and not vor_s and all("preprint-supp" in x.section for x in pre_s), "supplements are read only for their version")
(PAPERS / "supp-2020-test-preprint-supp-1.pdf").unlink()
build.build([CK], embed=False)
conn = common.connect()
row = conn.execute("SELECT version, parsed_file FROM papers WHERE citekey = ?", (CK,)).fetchone()
check(row and tuple(row) == ("preprint", f"raw/papers/{CK}-preprint.xml"), f"papers row: {row and tuple(row)}")
conn.execute("INSERT INTO claims (citekey, claim, pid) VALUES (?, 'a claim read from the preprint', ?)", (CK, f"{CK}#p1"))
cid = conn.execute("SELECT max(id) FROM claims").fetchone()[0]
conn.execute("INSERT INTO claim_relations (claim_a, claim_b, relation) VALUES (?, 999, 'replicates')", (cid,))
conn.commit()

print("\n== 4. Candidates: the work is kept as the ingested preprint and flagged")
common.migrate_candidates(conn)
conn.executescript(common.LINKS_DDL)
run(lambda: discover.cmd_seed(conn), ["seed"])
r = discover.row(WORKS[VOR_DOI]) | {"found_via": "test", "round": 1, "status": "screened", "decision": "include",
                                    "reason": "abstract screen", "screened_by": "screen-1", "updated": "now"}
conn.execute(f"INSERT INTO candidates ({','.join(r)}) VALUES ({','.join('?' * len(r))})", list(r.values()))
conn.commit()
code, out = run(lambda: dedupe.cmd_apply(conn, False), ["apply"])
check(f"kept as the ingested preprint {CK}" in out and "Upgrade a preprint page" in out, "dedupe flags it, naming the procedure")
rows = {x["openalex"]: dict(x) for x in conn.execute("SELECT openalex, citekey, duplicate_of, dup_relation FROM candidates")}
check(rows["W_P"]["citekey"] == CK and rows["W_A"]["duplicate_of"] == "W_P" and rows["W_A"]["dup_relation"] == "published-version",
      "W_P holds the citekey; W_A -> W_P as published-version")

print("\n== 5. Upgrade: fetch the version of record beside the preprint")
before = snapshot()
code, out = run(FP, ["fetch_paper.py", CK, "--doi", VOR_DOI])
after = snapshot()
check(code == 0, f"exit 0 (got {code})")
check(all(after.get(k) == v for k, v in before.items()), "every preprint file unchanged (nothing overwritten)")
new = sorted(set(after) - set(before))
check(any(k.endswith(f"{CK}.pdf") for k in new) and any(k.endswith(f"{CK}.xml") for k in new)
      and any(k.endswith(f"{CK}-supp-1.pdf") for k in new), "version-of-record PDF, XML and supplement added")
new_imgs = [Path(k).name for k in new if "assets" in k]
check(new_imgs and not any("-preprint-" in n for n in new_imgs), f"{len(new_imgs)} new images under plain names")

print("\n== 6. Rewrite the page, rebuild: the knowledge base follows raw:, preprint claims are dropped")
check(parse.parse(CK).version == "preprint", "before the page is rewritten, the KB still reads the preprint (raw: decides)")
page(CK, VOR_DOI, f"raw/papers/{CK}.xml", "primary", year=2022)
code, out = run(lambda: build.build([CK], embed=False), ["build"])
check("version changed (preprint -> published); 1 claims dropped" in out, "build reports the version change")
row = conn.execute("SELECT version, parsed_file FROM papers WHERE citekey = ?", (CK,)).fetchone()
check(tuple(row) == ("published", f"raw/papers/{CK}.xml"), f"papers row: {tuple(row)}")
check(conn.execute("SELECT count(*) FROM claims WHERE citekey = ?", (CK,)).fetchone()[0] == 0, "claims dropped")
check(conn.execute("SELECT count(*) FROM claim_relations WHERE claim_a = ?", (cid,)).fetchone()[0] == 0, "their relations dropped")

print("\n== 7. Move the citekey: seed, then dedupe apply")
code, out = run(lambda: discover.cmd_seed(conn), ["seed"])
check("1 citekeys moved" in out, "seed reports the move")
rows = {x["openalex"]: dict(x) for x in conn.execute("SELECT openalex, citekey, reason FROM candidates")}
check(rows["W_A"]["citekey"] == CK and rows["W_P"]["citekey"] is None, "citekey now on W_A only")
check("moved to W_A" in rows["W_P"]["reason"], f"W_P's reason records the move: {rows['W_P']['reason']}")
code, out = run(lambda: dedupe.cmd_apply(conn, False), ["apply"])
rows = {x["openalex"]: dict(x) for x in conn.execute("SELECT openalex, duplicate_of, dup_relation FROM candidates")}
check(rows["W_A"]["duplicate_of"] is None and rows["W_P"]["duplicate_of"] == "W_A" and rows["W_P"]["dup_relation"] == "preprint",
      "W_A kept; W_P -> W_A as preprint")
check("flagged against the one-kept-record rule: 0" in out and "unique included works now: 1" in out, "no flags, one work")

print("\n== 8. Stale citekey: seed skipped after a page switch")
conn.execute("UPDATE candidates SET citekey = ? WHERE openalex = 'W_P'", (CK,))
conn.commit()
code, out = run(lambda: dedupe.cmd_apply(conn, True), ["apply"])
check("sits on W_A, W_P; run discover.py seed" in out, "dedupe names the stale citekey and the fix")
run(lambda: discover.cmd_seed(conn), ["seed"])
check(conn.execute("SELECT citekey FROM candidates WHERE openalex = 'W_P'").fetchone()[0] is None, "seed clears it")

print("\n== 9. The knowledge base drops a paper whose page's version has no XML, or whose page is gone")
J = "jones-2020-y"
shutil.copy(REAL / "zhou-2014-scaling-down.xml", PAPERS / f"{J}-preprint.xml")
(PAPERS / f"{J}-preprint.pdf").write_bytes(b"%PDF-1.4 jones preprint")
page(J, "10.1101/2020.02.02.000002", f"raw/papers/{J}-preprint.xml", "preprint", figs="none", year=2020)
run(lambda: build.build([J], embed=False), ["build"])
check(conn.execute("SELECT version FROM papers WHERE citekey = ?", (J,)).fetchone()[0] == "preprint", "jones indexed as preprint")
(PAPERS / f"{J}.pdf").write_bytes(b"%PDF-1.4 jones vor")
page(J, "10.1016/j.fake.2021.2", f"raw/papers/{J}.pdf", "primary", figs="none", year=2021)
keys = sorted(x.stem for x in SOURCES.glob("*.md"))
code, out = run(lambda: build.build(keys, embed=False, full=True), ["build"])
check(f"{J}: removed from the knowledge base" in out, "a full rebuild removes it, with a message")
check(conn.execute("SELECT count(*) FROM passages WHERE citekey = ?", (J,)).fetchone()[0] == 0, "no passages left")
check(parse.main_xml(J) is None and parse.main_xml(CK)[1] == "published", "main_xml follows raw: for both pages")
page(J, "10.1101/2020.02.02.000002", "none (read from PMC full text)", "preprint", figs="none", year=2020)
check(parse.main_xml(J)[1] == "preprint", "raw: none -> version of record if present, else the preprint")
G = "gone-2019-page"
shutil.copy(REAL / "zhou-2014-scaling-down.xml", PAPERS / f"{G}.xml")
page(G, "10.1016/j.fake.2019.9", f"raw/papers/{G}.xml", "primary", figs="none", year=2019)
run(lambda: build.build([G], embed=False), ["build"])
(SOURCES / f"{G}.md").unlink()
code, out = run(lambda: build.build(sorted(x.stem for x in SOURCES.glob("*.md")), embed=False, full=True), ["build"])
check(f"{G}: removed from the knowledge base" in out and "no longer exists" in out, "a full rebuild removes a deleted page's paper")
page(J, "10.1101/2020.02.02.000002", f"raw/papers/{J}-preprint.xml", "preprint", figs="none", year=2020)

print("\n== 10. jats_text and figures.py on the preprint's files")
code, out = run(jats_text.main, ["jats_text.py", f"{CK}-preprint", "--out", str(T / "txt")])
txt = T / "txt" / f"{CK}-preprint.txt"
check(txt.exists() and txt.stat().st_size > 1000, "jats_text reads <citekey>-preprint.xml")
code, out = run(figures.main, ["figures.py", CK, "--list", "--preprint"])
check(code == 0 and f"{CK}-preprint-edfig1.jpg" in out and "not in raw/assets" not in out, "figures --list --preprint")
code, out = run(figures.main, ["figures.py", CK, "--list"])
check(code == 0 and "-preprint-" not in out, "figures --list (version of record) names no preprint image")

print("\n== 11. Lint on a fake vault")
(T / "wiki.toml").write_text('name = "test"\ntitle = "Test wiki"\n', encoding="utf-8")
LINT_ENV = os.environ | {"LITWIK_WIKI": str(T), "PYTHONPATH": str(SRC)}
pre_img = sorted(n.name for n in (ASSETS / CK).iterdir() if "-preprint-" in n.name)[0]
vor_img = sorted(n.name for n in (ASSETS / CK).iterdir() if "-preprint-" not in n.name)[0]


def concept(embeds):
    (T / "wiki" / "concepts" / "test-concept.md").write_text(
        "---\ntype: concept\ntitle: T\ncreated: 2026-11-21\nupdated: 2026-11-21\ntags: []\nsources: []\n---\n\n"
        f"[[{CK}]] [[{J}]]\n" + "".join(f"![[{e}]]\n" for e in embeds), encoding="utf-8")


(T / "index.md").write_text(f"[[test-concept]] [[{CK}]] [[{J}]]\n", encoding="utf-8")
LABELS = ("source_kind", "embeds a", "no images of the version", "same doi", "raw file missing")


def lint() -> list[str]:
    out = subprocess.run([sys.executable, "-m", "litwik", "lint"], capture_output=True, text=True, env=LINT_ENV).stdout
    lines, cur = [], None
    for ln in out.splitlines():
        if ln.startswith("PROBLEM:"):
            cur = ln if any(k in ln for k in LABELS) else None
        elif cur and ln.strip().startswith("- "):
            lines.append(f"{cur.split(': ', 1)[1]} {ln.strip()}")
    return lines


page(CK, VOR_DOI, f"raw/papers/{CK}.xml", "primary", year=2022)
concept([vor_img])
check(lint() == [], f"consistent pages: no version problems ({lint()})")
concept([pre_img])
check(any("embeds a preprint figure" in x for x in lint()), "stale preprint embed on a concept page: problem")
concept([vor_img])
page(CK, VOR_DOI, f"raw/papers/{CK}.xml", "primary", year=2022, body=f"## Figures\n![[{pre_img}]]\n")
check(any("embeds a preprint figure" in x for x in lint()), "stale preprint embed in the page's own Figures section: problem")
page(CK, VOR_DOI, f"raw/papers/{CK}.xml", "primary", year=2022,
     body=f"## Figures\n![[{vor_img}]]\n\n## Changes from the preprint\nFig. 2 was split.\n![[{pre_img}]]\n\n## Connections\n")
check(lint() == [], "own preprint figure under '## Changes from the preprint': allowed")
page(CK, VOR_DOI, f"raw/papers/{CK}.xml", "preprint", year=2022)
check(any("source_kind: preprint but raw: is not a preprint file" in x for x in lint()), "half-upgraded page: problem")
page(CK, VOR_DOI, f"raw/papers/{CK}.xml", "banana", year=2022)
check(any("invalid source_kind" in x for x in lint()), "invalid source_kind: problem")
page(CK, VOR_DOI, f"raw/papers/{CK}.xml", "primary", year=2022)
page(J, "10.1101/2020.02.02.000002", f"raw/papers/{J}-preprint.xml", "primary", figs="none", year=2020)
check(any("raw: is a preprint file but source_kind is not preprint" in x for x in lint()), "preprint raw with primary kind: problem")
page(CK, PRE_DOI, f"raw/papers/{CK}-preprint.xml", "preprint")
page(J, "10.1101/2020.02.02.000002", f"raw/papers/{J}-preprint.xml", "preprint", figs="none", year=2020)
concept([vor_img])
check(any("embeds a version-of-record figure" in x for x in lint()), "VOR embed while the page reads the preprint: problem")
concept([])
(ASSETS / J).mkdir(exist_ok=True)
(ASSETS / J / f"{J}-fig1.jpg").write_bytes(b"x")
page(J, "10.1101/2020.02.02.000002", f"raw/papers/{J}-preprint.xml", "preprint", figs="images", year=2020)
check(any("no images of the version read" in x for x in lint()), "figures: images with only VOR images on a preprint page: problem")
page(J, "10.1101/2020.02.02.000002", f"raw/papers/{J}-preprint.xml", "preprint", figs="none", year=2020)
page(CK, VOR_DOI, f"raw/papers/{CK}.xml", "primary", year=2022)
(T / "raw" / "notes" / "SfN 2026 talk notes.md").write_text("notes", encoding="utf-8")
page("talk-2026-sfn", "null", "raw/notes/SfN 2026 talk notes.md", "talk", figs="none")
(T / "index.md").write_text(f"[[test-concept]] [[{CK}]] [[{J}]] [[talk-2026-sfn]]\n", encoding="utf-8")
check(lint() == [], "raw: with spaces (a talk's notes file): no false 'raw file missing'")
page("talk-2026-sfn", "null", f'"raw/papers/{CK}.xml"   # the file you read', "talk", figs="none")
check(lint() == [], "quoted raw: with a trailing comment: no false 'raw file missing'")
page("talk-2026-sfn", VOR_DOI, "none (talk)", "talk", figs="none")
check(any("same doi" in x for x in lint()), "two source pages with one DOI: problem")
(SOURCES / "talk-2026-sfn.md").unlink()

print("\n== 12. Fetch: a PMC record is the article its own XML names")
M_PRE, M_VOR = "10.1038/npre.2010.0001.1", "10.1038/nn.0001"
pmc("PMC900003", retag(VOR_XML, M_VOR, manuscript="NIHMS244823"), VOR_XML)
CONTENT["https://www.nature.com/articles/npre.2010.0001.1.pdf"] = b"%PDF-1.4 npre preprint"
WORKS[M_PRE] = work("W_M", M_PRE, "preprint", "PMC900003", 2010,
                    [{"pdf_url": "https://www.nature.com/articles/npre.2010.0001.1.pdf", "version": "publishedVersion"}])
WORKS[M_VOR] = WORKS[M_PRE]  # OpenAlex merged the published article into the preprint's work
before = snapshot()
code, out = run(FP, ["fetch_paper.py", "npre-2010-merged", "--doi", M_PRE, "--preprint"])
check(code == 1 and "not the preprint" in out and snapshot() == before,
      "merged work, --preprint: the published article's PMC record is refused, nothing written")
code, out = run(FP, ["fetch_paper.py", "npre-2010-merged", "--doi", M_PRE, "--preprint", "--force"])
files = sorted(p.name for p in PAPERS.glob("npre-2010-merged*"))
check(code == 0 and files == ["npre-2010-merged-preprint.pdf"] and not (ASSETS / "npre-2010-merged").exists(),
      f"with --force: only the preprint's own PDF (URL names the DOI), never the PMC record ({files})")
check((PAPERS / "npre-2010-merged-preprint.pdf").read_bytes() == b"%PDF-1.4 npre preprint", "and it is the npre PDF")
code, out = run(FP, ["fetch_paper.py", "nn-2011-vor", "--doi", M_VOR])
check(code == 1 and "under the work" in out, "the published DOI that OpenAlex merged: stopped")
code, out = run(FP, ["fetch_paper.py", "nn-2011-vor", "--doi", M_VOR, "--force"])
files = sorted(p.name for p in PAPERS.glob("nn-2011-vor*"))
check(code == 0 and "nn-2011-vor.pdf" in files and "nn-2011-vor.xml" in files and "not using OpenAlex's PDF locations" in out,
      f"with --force: PMC record names the DOI, filed under plain names; merged work's PDFs unused ({files})")
E_UMB = "10.7554/elife.99999"  # like PMC11810104: the XML names only the umbrella DOI and says 'version of record'
pmc("PMC900004", retag(VOR_XML, E_UMB, state="vor"), VOR_XML)
WORKS[E_UMB] = work("W_E", E_UMB, "preprint", "PMC900004", 2025)
WORKS[E_UMB + ".4"] = work("W_E4", E_UMB + ".4", "article", None, 2025)
code, out = run(FP, ["fetch_paper.py", "elife-2025-x", "--doi", E_UMB])
check(code == 1 and "eLife umbrella" in out, "eLife umbrella DOI typed preprint: advice names the version DOI")
code, out = run(FP, ["fetch_paper.py", "elife-2025-x", "--doi", E_UMB, "--preprint", "--force"])
check(code == 1 and "calls itself the version of record" in out and not list(PAPERS.glob("elife-2025-x*")),
      "eLife umbrella with --preprint (even --force): the version of record's PMC record is never filed as -preprint")
code, out = run(FP, ["fetch_paper.py", "elife-2025-x", "--doi", E_UMB + ".4", "--pmcid", "PMC900004"])
check(code == 0 and (PAPERS / "elife-2025-x.xml").exists(), "eLife version DOI with --pmcid: matches the umbrella, plain names")
Q = "10.1016/j.fake.2024.000004"
pmc("PMC900005", retag(PRE_XML, "10.1101/2023.05.05.000005", state="preprint"), PRE_XML)
WORKS[Q] = work("W_Q", Q, "article", "PMC900005", 2024)
code, out = run(FP, ["fetch_paper.py", "qi-2024-vor", "--doi", Q])
check(code == 1 and "10.1101/2023.05.05.000005" in out and not list(PAPERS.glob("qi-2024-vor*")),
      "version-of-record DOI whose PMC record is the preprint: refused, nothing filed under VOR names")
R7 = "10.1101/2023.07.07.000007"  # a preprint DOI OpenAlex types 'article'
pmc("PMC900006", retag(PRE_XML, R7, state="preprint"), PRE_XML)
WORKS[R7] = work("W_R7", R7, "article", "PMC900006", 2023)
code, out = run(FP, ["fetch_paper.py", "ray-2023-typed", "--doi", R7, "--force"])
check(code == 1 and "calls itself a preprint" in out and not list(PAPERS.glob("ray-2023-typed*")),
      "a record that calls itself a preprint is never filed under version-of-record names, even with --force")
R8 = "10.1101/2023.08.08.000008"  # a preprint record without PMC's status marker: a doubt, not a contradiction
pmc("PMC900007", retag(PRE_XML, R8), PRE_XML)
WORKS[R8] = work("W_R8", R8, "preprint", "PMC900007", 2023)
code, out = run(FP, ["fetch_paper.py", "ash-2023-unmarked", "--doi", R8, "--preprint"])
check(code == 1 and "does not call itself a preprint" in out and not list(PAPERS.glob("ash-2023-unmarked*")),
      "a preprint record without PMC's preprint marker: stopped")
code, out = run(FP, ["fetch_paper.py", "ash-2023-unmarked", "--doi", R8, "--preprint", "--force"])
check(code == 0 and (PAPERS / "ash-2023-unmarked-preprint.xml").exists(), "and filed as -preprint with --force once checked")
X3 = "10.1016/j.fake.2023.000003"
CONTENT["https://www.biorxiv.org/content/fallback.full.pdf"] = b"%PDF-1.4 fallback"
WORKS[X3] = work("W_X3", X3, "article", None, 2023,
                 [{"pdf_url": "https://www.biorxiv.org/content/fallback.full.pdf", "version": "submittedVersion"}])
code, out = run(FP, ["fetch_paper.py", "lee-2023-fallback", "--doi", X3])
check(code == 3 and "fallback page" in out and (PAPERS / "lee-2023-fallback-preprint.pdf").exists(),
      "version of record unobtainable, preprint copy saved: exit 3 with the fallback-page advice")

print("\n== 13. seed and dedupe on a separate candidates table")
S = common.connect(T / "kb" / "seed.sqlite")
S.executescript(common.CANDIDATES_DDL)
S.executescript(common.LINKS_DDL)
common.migrate_candidates(S)
SP = T / "seedpages"
SP.mkdir()
discover.SOURCES = SP


def insert(conn_, w, **extra):
    r_ = discover.row(w) | {"found_via": "test", "round": 1, "status": "screened", "decision": "include",
                            "reason": "abstract screen", "screened_by": "screen-1", "updated": "now"} | extra
    if "cited_by" in extra:
        r_["cited_by"] = extra["cited_by"]
    conn_.execute(f"INSERT INTO candidates ({','.join(r_)}) VALUES ({','.join('?' * len(r_))})", list(r_.values()))


wa_p = work("W_SP", "10.1101/2020.03.03.000010", "preprint", year=2020, author="Ana Diaz",
            title="Licking modulates gustatory cortex responses in mice")
wa_v = work("W_SV", "10.1016/j.fake.2021.000010", "article", year=2021, author="Ana Diaz",
            title="Orofacial movements gate taste coding in insular cortex")
insert(S, wa_p, citekey="diaz-2020-licking", screened_by="corpus", reason="already ingested")
insert(S, wa_v)
page("diaz-2020-licking", wa_v["doi"][16:], "raw/papers/diaz-2020-licking.pdf", "primary", root=SP)
BYDOI[wa_v["doi"][16:]] = [wa_v]
w_t1 = work("W_T1", "10.1016/j.fake.2019.000020", "article", pmcid="PMC1", title="Two records one DOI")
w_t2 = work("W_T2", "10.1016/j.fake.2019.000020", "article", title="Two records one DOI")
page("roe-2019-two", "10.1016/j.fake.2019.000020", "raw/papers/roe-2019-two.pdf", "primary", root=SP)
BYDOI["10.1016/j.fake.2019.000020"] = [w_t2, w_t1]
w_uo = work("W_UO", "10.1016/j.fake.2018.000030", "article", title="Whisking and barrel cortex state", author="Kim Lee")
w_un = work("W_UN", "10.1016/j.fake.2018.000031", "article", title="Pupil dynamics in visual thalamus", author="Kim Lee")
insert(S, w_uo, citekey="kim-2018-u", screened_by="corpus", reason="already ingested")
page("kim-2018-u", "10.1016/j.fake.2018.000031", "raw/papers/kim-2018-u.pdf", "primary", root=SP)
BYDOI["10.1016/j.fake.2018.000031"] = [w_un]
w_pm = work("W_PM", "10.1038/npre.2016.0002.1", "preprint", title="Merged preprint and article")
insert(S, w_pm)
page("poe-2017-merged", "10.1038/nn.0002", "raw/papers/poe-2017-merged.xml", "primary", root=SP, extra="openalex: W_PM\n")
BYDOI["10.1038/nn.0002"] = [w_pm]  # OpenAlex answers the article DOI with the merged work, whose DOI is the npre one
w_or = work("W_OR", "10.1016/j.fake.2015.000050", "article", title="An orphaned corpus record")
insert(S, w_or, screened_by="corpus", reason="citekey x moved to W_Z, the version its page now reads")
S.commit()
code, out = run(lambda: discover.cmd_seed(S), ["seed"])
c = {x["openalex"]: dict(x) for x in S.execute("SELECT * FROM candidates")}
check(c["W_SV"]["citekey"] == "diaz-2020-licking" and c["W_SP"]["citekey"] is None and "(page-upgrade)" in c["W_SP"]["reason"],
      "retitled published version: citekey moved, old record noted as a page upgrade")
check(S.execute("SELECT count(*) FROM preprint_links WHERE preprint = 'W_SP' AND source = 'page-upgrade'").fetchone()[0] == 1,
      "seed links the preprint record to the published one")
check(c["W_T1"]["citekey"] == "roe-2019-two" and not c["W_T2"]["citekey"], "two works for one DOI: citekey on one (the one with a PMCID)")
check(c["W_UN"]["citekey"] == "kim-2018-u" and c["W_UO"]["citekey"] == "kim-2018-u" and "unlinked: kim-2018-u" in out,
      "nothing links the old record: it keeps the citekey and seed reports it")
check(c["W_PM"]["citekey"] == "poe-2017-merged" and "poe-2017-merged" not in out.split("got no candidate record")[-1][:300]
      if "got no candidate record" in out else c["W_PM"]["citekey"] == "poe-2017-merged",
      "DOI filed under a merged work: placed through the page's openalex ID")
code, out = run(lambda: dedupe.cmd_apply(S, False), ["apply"])
c = {x["openalex"]: dict(x) for x in S.execute("SELECT * FROM candidates")}
check(c["W_SP"]["duplicate_of"] == "W_SV" and c["W_SP"]["dup_relation"] == "preprint", "apply groups the retitled pair")
check(c["W_T2"]["duplicate_of"] == "W_T1" and c["W_T2"]["dup_relation"] == "same-record", "the other work of the DOI: same-record")
check("kim-2018-u sits on W_UN, W_UO, which dedupe does not group" in out, "apply flags the unlinked citekey")
check("W_OR: lost its page's citekey" in out, "apply flags a corpus record that lost its citekey but is still kept")
check("diaz-2020-licking" not in out and "roe-2019-two" not in out, "no flag for the resolved works")
code2, out2 = run(lambda: dedupe.cmd_apply(S, False), ["apply"])
c2 = {x["openalex"]: dict(x) for x in S.execute("SELECT * FROM candidates")}
check(c2 == c, "a second apply gives the same table")
insert(S, work("W_C1", "10.1101/2020.04.04.000070", "preprint", title="Conflicting screening decisions on one work", author="Bo Chen"))
insert(S, work("W_C2", "10.1016/j.fake.2021.000070", "article", title="Conflicting screening decisions on one work",
               author="Bo Chen"), decision="exclude")
S.commit()
code, out = run(lambda: dedupe.cmd_apply(S, True), ["apply"])
check("WARNING: 1 works have records screened include and exclude" in out,
      "apply warns when the include default would settle a conflict no adjudicator saw")
# The focus rule judges the work, and `litwik.ties exclusions` records it on the record kept for the work. Its other
# record still says include: on the AC wiki, 305 of 2,731 works excluded this way came back at the next apply.
S.execute("UPDATE candidates SET screened_by = 'focus', reason = 'Not on the core topic, and tied to 2 such works in scope "
          "(fewer than 8).' WHERE openalex = 'W_C2'")
S.commit()
code, out = run(lambda: dedupe.cmd_apply(S, False), ["apply"])
c = {x["openalex"]: dict(x) for x in S.execute("SELECT * FROM candidates")}
check("WARNING" not in out and c["W_C2"]["decision"] == "exclude" and c["W_C2"]["screened_by"] == "focus"
      and c["W_C1"]["decision"] == "exclude" and c["W_C1"]["screened_by"] == "dedupe" and "out of focus" in c["W_C1"]["reason"],
      "an exclusion by the focus rule on one record settles the work, and its other record follows")
code, out = run(lambda: dedupe.cmd_apply(S, False), ["apply"])
check({x["openalex"]: dict(x) for x in S.execute("SELECT * FROM candidates")} == c, "and a second apply leaves it so")
(dedupe.DIR / "conflicts-090-adjudicated.jsonl").write_text(json.dumps(
    {"group": "W_C1|W_C2", "decision": "include", "reason": "an adjudicator read both abstracts"}) + "\n", encoding="utf-8")
code, out = run(lambda: dedupe.cmd_apply(S, False), ["apply"])
c = {x["openalex"]: dict(x) for x in S.execute("SELECT * FROM candidates")}
check(c["W_C1"]["decision"] == "exclude" and c["W_C2"]["decision"] == "exclude", "an adjudication does not bring it back")
(dedupe.DIR / "conflicts-090-adjudicated.jsonl").unlink()
S.execute("UPDATE candidates SET decision = 'include', screened_by = 'fulltext', reason = 'Full text: in scope' WHERE openalex = 'W_C1'")
S.commit()
code, out = run(lambda: dedupe.cmd_apply(S, False), ["apply"])
c = {x["openalex"]: dict(x) for x in S.execute("SELECT * FROM candidates")}
check(c["W_C1"]["decision"] == "include" and c["W_C2"]["decision"] == "include" and c["W_C2"]["screened_by"] == "dedupe",
      "a decision on the full text still comes first")
discover.SOURCES = SOURCES

print("\n== 14. dedupe links asks again about preprints with no published version yet")
L = common.connect(T / "kb" / "links.sqlite")
L.executescript(common.CANDIDATES_DDL)
common.migrate_candidates(L)
insert(L, work("W_L1", "10.1101/2022.01.01.000060", "preprint", title="Found later"))
insert(L, work("W_L2", "10.1101/2022.01.01.000061", "preprint", title="Never published"))
L.execute("INSERT INTO candidates (openalex, doi, type, decision, title) VALUES ('PPR:PPR999', '', 'preprint', 'include', 'EPMC')")
L.commit()
calls = {"crossref": [], "epmc": []}


def fake_crossref(doi):
    calls["crossref"].append(doi)
    if doi == "10.1101/2022.01.01.000060":
        return {"relation": {"is-preprint-of": [{"id-type": "doi", "id": "10.1016/j.fake.2023.000060"}]}}
    return {}


def fake_epmc(ids):
    if ids:
        calls["epmc"].append(sorted(ids))
    return []


dedupe.crossref, dedupe.epmc_records = fake_crossref, fake_epmc
run(lambda: dedupe.cmd_links(L), ["links"])
first = {k: list(v) for k, v in calls.items()}
calls["crossref"].clear()
calls["epmc"].clear()
run(lambda: dedupe.cmd_links(L), ["links"])
check(len(first["crossref"]) == 2 and calls["crossref"] == ["10.1101/2022.01.01.000061"],
      f"Crossref: both asked first, then only the one with no published version ({calls['crossref']})")
check(first["epmc"] and calls["epmc"] == [[("PPR", "PPR999")]], "Europe PMC: a negative is asked again")
check(L.execute("SELECT count(*) FROM preprint_links WHERE published_doi = '10.1016/j.fake.2023.000060'").fetchone()[0] == 1,
      "the found link is kept")

print("\n== 15. Dedupe through OpenAlex merges and Jev pair scores")
import urllib.error  # noqa: E402

import numpy as np  # noqa: E402

from litwik import facets  # noqa: E402

D = common.connect(T / "kb" / "pairs.sqlite")
D.executescript(common.CANDIDATES_DDL)
D.executescript(common.LINKS_DDL)
D.execute("CREATE TABLE cand_emb (openalex TEXT PRIMARY KEY, model TEXT, vec BLOB)")
common.migrate_candidates(D)
rng = np.random.default_rng(7)


def unit(v):
    return (v / np.linalg.norm(v)).astype(np.float32)


base = {k: unit(rng.normal(size=1024)) for k in "ABCDEFG"}


def near(v, cos):  # a unit vector at the given cosine from v
    o = unit(rng.normal(size=1024))
    o = unit(o - (o @ v) * v)
    return unit(cos * v + np.sqrt(1 - cos ** 2) * o)


def put(w, vec, **extra):
    insert(D, w, **extra)
    D.execute("INSERT INTO cand_emb VALUES (?, ?, ?)", (w["id"].rsplit("/", 1)[-1], common.EMBED_MODEL, vec.tobytes()))


w_p1 = work("W_Q1", "10.1101/2022.02.02.000101", "preprint", title="Whisker touch signals in barrel cortex during foraging", author="Ann Lee")
w_a1 = work("W_QA1", "10.1016/j.fake.2023.000101", "article", title="Active touch reorganizes somatosensory coding", author="Ann Lee")
w_b1 = work("W_QB1", "10.1016/j.fake.2023.000102", "article", title="A companion study of whisking kinematics", author="Ann Lee")
w_c1 = work("W_QC1", "10.1016/j.fake.2020.000103", "article", title="Pupil and locomotion in visual cortex", author="Raj Patel")
w_c2 = work("W_QC2", "10.1016/j.fake.2020.000104", "article", title="Corrigendum: Pupil and locomotion in visual cortex", author="Raj Patel")
w_p2 = work("W_Q2", "10.1101/2022.02.02.000201", "preprint", title="Licking and gustatory cortex", author="Bo Kim")
w_p3 = work("W_Q3", "10.1101/2022.02.02.000301", "preprint", title="Facial movements predict intention", author="Cy Wu")
w_p4 = work("W_Q4", "10.1101/2022.02.02.000401", "preprint", title="Unknown to OpenAlex", author="Di Ng")
put(w_p1, base["A"])
put(w_a1, near(base["A"], 0.93))
put(w_b1, near(base["A"], 0.88))
put(w_c1, base["C"])
put(w_c2, near(base["C"], 0.97))
put(w_p2, base["D"])
put(w_p3, base["E"])
put(w_p4, base["F"])
D.commit()
w_v2 = work("W_QV2", "10.1016/j.fake.2024.000201", "article", title="Licking gates taste coding in insular cortex", author="Bo Kim")
w_v3 = work("W_Q3", "10.1016/j.fake.2024.000301", "article", title="Spectral envelopes of facial movement", author="Cy Wu")
OA = {"10.1101/2022.02.02.000201": w_v2, "10.1101/2022.02.02.000301": w_v3}


def fake_get(path, params):
    doi = urllib.parse.unquote(path.split("/works/doi:", 1)[1])
    if doi in OA:
        return OA[doi]
    if doi == "10.1101/2022.02.02.000401":
        raise urllib.error.HTTPError(path, 404, "not found", {}, None)
    return {"id": f"https://openalex.org/X{doi}", "doi": f"https://doi.org/{doi}"}


dedupe.get = fake_get
dedupe.by_doi = lambda dois: [w for w in (w_v2,) if w["doi"][16:] in dois]
dedupe.epmc_records = lambda ids: []
dedupe.crossref = lambda doi: {}
code, out = run(lambda: dedupe.cmd_links(D), ["links"])
c = {x["openalex"]: dict(x) for x in D.execute("SELECT * FROM candidates")}
links = {(x[0], x[1], x[3]) for x in D.execute("SELECT * FROM preprint_links WHERE published_doi != ''")}
check(("W_Q2", "10.1016/j.fake.2024.000201", "openalex") in links, "OpenAlex merge with another work: linked")
check(c["W_Q3"]["type"] == "article" and c["W_Q3"]["doi"] == "10.1016/j.fake.2024.000301" and "DOI:10.1101/2022.02.02.000301" in c
      and c["DOI:10.1101/2022.02.02.000301"]["type"] == "preprint" and c["DOI:10.1101/2022.02.02.000301"]["decision"] == "include",
      "record that is the merged work: takes the published metadata; the preprint becomes its own record")
check(("DOI:10.1101/2022.02.02.000301", "10.1016/j.fake.2024.000301", "openalex") in links, "and the two are linked")
check(D.execute("SELECT count(*) FROM cand_emb WHERE openalex = 'DOI:10.1101/2022.02.02.000301'").fetchone()[0] == 1,
      "the preprint record keeps the embedding")
check(D.execute("SELECT count(*) FROM preprint_links WHERE preprint = 'W_Q4' AND source = 'openalex'").fetchone()[0] == 1,
      "a DOI OpenAlex doesn't know: recorded as checked, no link")
P = {("Active touch reorganizes somatosensory coding", "Whisker touch signals in barrel cortex during foraging"): 0.97,
     ("A companion study of whisking kinematics", "Active touch reorganizes somatosensory coding"): 0.03,
     ("A companion study of whisking kinematics", "Whisker touch signals in barrel cortex during foraging"): 0.04,
     ("Corrigendum: Pupil and locomotion in visual cortex", "Pupil and locomotion in visual cortex"): 0.95,
     ("Facial movements predict intention", "Spectral envelopes of facial movement"): 0.96}  # the split pair: clear
asked = []


def fake_post(payload, key, attempts=7, url=None):  # (the signature of facets.post)
    st = payload["state"]
    pair = tuple(sorted((st["record_a"]["title"], st["record_b"]["title"])))
    asked.append(pair)
    return {"answers": {"same_work": {"type": "noul", "noul": P.get(pair, 0.5)}}, "usage": {"input_tokens": 100}}


facets.post, facets.api_key = fake_post, (lambda: "test")
code, out = run(lambda: dedupe.cmd_score(D, False, 2, None), ["score"])
scores = dedupe.pair_probs(D)
check(all(dedupe.pid(a, b) in scores for a, b in (("W_QA1", "W_Q1"), ("W_QB1", "W_Q1"), ("W_QC1", "W_QC2"))),
      f"candidate pairs from embeddings were scored ({len(scores)} pairs)")
check(not any("Licking" in t for pr in asked for t in pr) or ("W_Q2~W_QV2" not in scores),
      "only records in the table are scored")
n_asked = len(asked)
run(lambda: dedupe.cmd_score(D, False, 2, None), ["score"])
check(len(asked) == n_asked, "a second score run asks nothing again")
code, out = run(lambda: dedupe.cmd_apply(D, True), ["apply"])
check("Jev" not in out and "unique included works" in out, "without thresholds, Jev scores are recorded but not used")
cfg = json.loads(dedupe.PAIRS_PATH.read_text(encoding="utf-8"))
cfg["thresholds"] = {"merge_at": 0.9, "drop_below": 0.1}
tmp_cfg = T / "pairs.json"
tmp_cfg.write_text(json.dumps(cfg), encoding="utf-8")
real_cfg, dedupe.PAIRS_PATH = dedupe.PAIRS_PATH, tmp_cfg
rows_, inc_, cert_, unc_ = dedupe.build(D)
k_a, k_b = tuple(sorted(("W_QA1", "W_Q1"))), tuple(sorted(("W_QB1", "W_Q1")))
check(cert_.get(k_a, "").startswith("Jev same work"), "Jev >= merge_at with a preprint: a certain edge")
check(k_b not in cert_ and k_b not in unc_, "Jev < drop_below: left apart")
check(("W_QC1", "W_QC2") in unc_ and "two published records" in unc_[("W_QC1", "W_QC2")],
      "two published records, even at 0.95: to the checkers")
code, out = run(lambda: dedupe.cmd_calib(D, 6, 40), ["calib"])
calib_files = sorted(dedupe.DIR.glob("pairs-*.jsonl"))
check(calib_files and "calibration sample" in calib_files[-1].read_text(encoding="utf-8"), "calib writes a checker batch")
code, out = run(lambda: dedupe.cmd_calib(D, 0, 40), ["calib"])
check("Jev band" in out, "calib reports per band")
for f in calib_files:
    f.unlink()
code, out = run(lambda: dedupe.cmd_apply(D, False), ["apply"])
c = {x["openalex"]: dict(x) for x in D.execute("SELECT * FROM candidates")}
check(c["W_Q1"]["duplicate_of"] == "W_QA1" and c["W_Q1"]["dup_relation"] == "preprint", "apply merges the Jev pair")
check(c["W_QB1"]["duplicate_of"] is None, "and leaves the companion study apart")
check(c["DOI:10.1101/2022.02.02.000301"]["duplicate_of"] == "W_Q3", "the split preprint points to the published record")
check(c.get("W_QV2", {}).get("decision") == "include" and c["W_Q2"]["duplicate_of"] == "W_QV2",
      "the published version OpenAlex named is added, and the preprint points to it")
check("1 uncertain pairs have no verdict yet" in out, "the two published records wait for the checkers")
no = json.dumps({"pair": dedupe.pid("W_Q2", "W_QV2"), "same_work": False, "relation": "different", "which": "neither",
                 "reason": "companion analyses"})
for r_ in "ab":
    (dedupe.DIR / f"pairs-099-{r_}.jsonl").write_text(no + "\n", encoding="utf-8")
rows_, inc_, cert_, unc_ = dedupe.build(D)
k_oa = tuple(sorted(("W_Q2", "W_QV2")))
check(k_oa not in cert_ and k_oa in unc_, "an OpenAlex link the checkers both judged different is no longer certain")
code, out = run(lambda: dedupe.cmd_apply(D, False), ["apply"])
check(D.execute("SELECT duplicate_of FROM candidates WHERE openalex = 'W_Q2'").fetchone()[0] is None,
      "and apply leaves the two records apart")
for r_ in "ab":
    (dedupe.DIR / f"pairs-099-{r_}.jsonl").unlink()

print("\n== 16. The 2026-11-21 review fixes")
check([discover.surname(n) for n in ("Mathis A", "Risto Näätänen", "Turishcheva, Polina")] == ["Mathis", "Näätänen", "Turishcheva"],
      "surname reads 'Surname A', 'Given Surname' and 'Surname, Given'")
G = common.connect(T / "kb" / "fixes.sqlite")
G.executescript(common.CANDIDATES_DDL)
G.executescript(common.LINKS_DDL)
G.executescript(dedupe.PAIR_DDL)
common.migrate_candidates(G)
q_, qh_ = dedupe.pair_question(dedupe.pairs_cfg())


def score(conn_, a, b, p):
    conn_.execute("INSERT OR REPLACE INTO pair_qa VALUES (?, 'same_work', ?, ?, ?, 'now')",
                  (dedupe.pid(a, b), qh_, facets.MODEL, json.dumps({"type": "noul", "noul": p})))


def verdict(n, a, b, same):
    line = json.dumps({"pair": dedupe.pid(a, b), "same_work": same, "relation": "preprint" if same else "different",
                       "which": "neither", "reason": "test"})
    for r_ in "ab":
        (dedupe.DIR / f"pairs-{n}-{r_}.jsonl").write_text(line + "\n", encoding="utf-8")


def rec(conn_, oa):
    return dict(conn_.execute("SELECT * FROM candidates WHERE openalex = ?", (oa,)).fetchone())


# (a) a hub record must not join two preprints the checkers separated
insert(G, work("W_H", "10.1016/j.fake.2020.000900", "article", title="Hub article on cortical state", author="Ed Fox"))
insert(G, work("W_H1", "10.1101/2019.01.01.000901", "preprint", title="An earlier broader manuscript", author="Ed Fox"))
insert(G, work("W_H2", "10.1101/2019.01.01.000902", "preprint", title="A later split-off preprint", author="Ed Fox"))
score(G, "W_H", "W_H1", 0.97)
score(G, "W_H", "W_H2", 0.97)
verdict("201", "W_H1", "W_H2", False)
# (b) an OpenAlex link keyed on its DOI; the merged work carries the preprint's own PMID
insert(G, work("W_B", "10.1101/2021.03.03.000910", "preprint", title="NIH pilot preprint", author="Fa Ng"), pmid="999001")
G.execute("INSERT INTO preprint_links VALUES ('W_B', '10.1016/j.fake.2022.000910', '999001', 'openalex', 'now')")
G.execute("INSERT INTO preprint_links VALUES ('W_H2', '10.9999/never.found', '', 'openalex', 'now')")
w_bv = work("W_BV", "10.1016/j.fake.2022.000910", "article", title="NIH pilot preprint, published", author="Fa Ng")
w_bv["ids"] = {"pmid": "https://pubmed.ncbi.nlm.nih.gov/999001"}
dedupe.by_doi = lambda dois: [w for w in (w_bv,) if w["doi"][16:] in dois]
dedupe.epmc_records = lambda ids: []
# (c) an eLife record typed preprint outranks the bioRxiv preprint
insert(G, work("W_E1", "10.1101/2023.01.01.000920", "preprint", title="Reviewed preprint about whisking and touch",
               author="Gu Ma"), cited_by=5)
insert(G, work("W_E2", "10.7554/elife.123456", "preprint", title="Reviewed preprint about whisking and touch",
               author="Gu Ma"), cited_by=1)
# (d) a similar-title pair stays with the checkers even when Jev scores it low
insert(G, work("W_S1", "10.1101/2018.05.05.000930", "preprint", title="Unconsciously implanted visuoauditory memory in mice",
               author="Hu Li", year=2018))
insert(G, work("W_S2", "10.1016/j.fake.2020.000930", "article", title="Visuoauditory memory implanted unconsciously in mice",
               author="Hu Li", year=2020))
score(G, "W_S1", "W_S2", 0.30)
# (e) a record apply aligned gets its own screening back when the merge is withdrawn
insert(G, work("W_R1", "10.1101/2020.06.06.000940", "preprint", title="Preprint whose link is later withdrawn", author="Io Re"))
insert(G, work("W_R2", "10.1016/j.fake.2021.000940", "article", title="Article OpenAlex merged with it", author="Io Re"),
       decision=None, status="harvested", screened_by=None)
G.execute("INSERT INTO preprint_links VALUES ('W_R1', '10.1016/j.fake.2021.000940', '', 'openalex', 'now')")
# (f, g) OpenAlex answers: another server's copy, and an ingested preprint merged in place
insert(G, work("W_C", "10.1101/2022.07.07.000950", "preprint", title="Preprint with an SSRN copy", author="Jo Su"))
insert(G, work("W_U", "10.1101/2022.08.08.000960", "preprint", title="Ingested preprint", author="Ka Wu"),
       citekey="wu-2022-ingested", screened_by="corpus")
page("wu-2022-ingested", "10.1101/2022.08.08.000960", "raw/papers/wu-2022-ingested-preprint.pdf", "preprint")
G.commit()
OA2 = {"10.1101/2022.07.07.000950": {"id": "https://openalex.org/W_CX", "doi": "https://doi.org/10.2139/ssrn.000950",
                                      "type": "preprint"},
       "10.1101/2022.08.08.000960": work("W_U", "10.1016/j.fake.2023.000960", "article", title="Ingested, published",
                                         author="Ka Wu")}
asked_oa = []


def fake_get2(path, params):
    doi = urllib.parse.unquote(path.split("/works/doi:", 1)[1])
    asked_oa.append(doi)
    return OA2.get(doi, {"id": f"https://openalex.org/X{doi}", "doi": f"https://doi.org/{doi}"})


dedupe.get, dedupe.crossref = fake_get2, (lambda doi: {})
dedupe.PAIRS_PATH = tmp_cfg
run(lambda: dedupe.cmd_links(G), ["links"])
srcs = {(x[0], x[3]) for x in G.execute("SELECT * FROM preprint_links WHERE published_doi != ''")}
check(("W_C", "openalex-copy") in srcs, "OpenAlex answering with another server's copy: an 'openalex-copy' link")
check(("W_U", "openalex-upgrade") in srcs and rec(G, "W_U")["type"] == "preprint",
      "ingested preprint merged in place while its page reads the preprint: an 'openalex-upgrade' row, no split")
n_before = asked_oa.count("10.1101/2022.07.07.000950")
run(lambda: dedupe.cmd_links(G), ["links"])
check(asked_oa.count("10.1101/2022.07.07.000950") == n_before + 1, "a preprint with only a copy found is asked again")
dedupe.migrate_links(G)
check(G.execute("SELECT published_pmid FROM preprint_links WHERE preprint = 'W_B' AND source = 'openalex'").fetchone()[0] == "",
      "migrate_links drops the PMID from OpenAlex links")
code, out = run(lambda: dedupe.cmd_plan(G, 40, 25), ["plan"])
batch_text = "\n".join(f.read_text(encoding="utf-8") for f in dedupe.DIR.glob("pairs-[0-9][0-9][0-9].jsonl")
                       if not any(dedupe.DIR.glob(f"{f.stem}-a.jsonl")))
check(dedupe.pid("W_H", "W_H2") in batch_text, "the refused hub edge goes to the checkers")
check(dedupe.pid("W_S1", "W_S2") in batch_text, "the similar-title pair Jev scored 0.30 goes to the checkers")
check("Jev p=" not in batch_text, "batches for the checkers show no Jev score")
code, out = run(lambda: dedupe.cmd_apply(G, False), ["apply"])
c = {x: rec(G, x) for x in ("W_H1", "W_H2", "W_E1", "W_E2", "W_B", "W_R1", "W_R2")}
check(c["W_H1"]["duplicate_of"] == "W_H" and c["W_H2"]["duplicate_of"] is None,
      "apply: one preprint joins the hub, the one the checkers separated from it stays apart")
check(c["W_E1"]["duplicate_of"] == "W_E2" and c["W_E1"]["dup_relation"] == "preprint",
      "eLife record kept over the better-cited bioRxiv preprint; the bioRxiv record is its 'preprint'")
bv = G.execute("SELECT openalex, pmid FROM candidates WHERE doi = '10.1016/j.fake.2022.000910'").fetchone()
check(bv and bv[1] == "" and c["W_B"]["duplicate_of"] == bv[0],
      "the published version is fetched by DOI, added without the preprint's PMID, and grouped")
check("10.9999/never.found" in out, "a linked version that cannot be fetched is reported")
check(c["W_R2"]["decision"] == "include" and c["W_R2"]["screened_by"] == "dedupe", "the merged article was aligned to include")
check("wu-2022-ingested" in out and "upgrade the page" in out, "apply flags the ingested preprint for a page upgrade")
verdict("202", "W_R1", "W_R2", False)
code, out = run(lambda: dedupe.cmd_apply(G, False), ["apply"])
r2 = rec(G, "W_R2")
check(r2["duplicate_of"] is None and r2["decision"] is None and r2["status"] == "harvested" and "got their own" in out,
      "withdrawn merge: the aligned article gets its own (unscreened) state back")
for t_, name in (("W_T1", "preprint"), ("W_T2", "article")):
    insert(G, work(t_, f"10.1101/2016.01.01.00097{t_[-1]}" if name == "preprint" else "10.1016/j.fake.2017.000970", name,
                   title="An identical generic title for two works", author="Li Po"))
G.commit()
(dedupe.DIR / "overrides.jsonl").write_text(json.dumps({"pair": dedupe.pid("W_T1", "W_T2"), "same_work": False,
                                                        "reason": "test override"}) + "\n", encoding="utf-8")
code, out = run(lambda: dedupe.cmd_apply(G, False), ["apply"])
check(rec(G, "W_T1")["duplicate_of"] is None, "an override separates an identical-title pair the title rule would merge")
(dedupe.DIR / "overrides.jsonl").unlink()
code, out = run(lambda: dedupe.cmd_calib(G, 2, 40), ["calib"])
calib_file = sorted(f for f in dedupe.DIR.glob("pairs-[0-9][0-9][0-9].jsonl") if dedupe.CALIB_WHY in f.read_text(encoding="utf-8"))
run(lambda: dedupe.cmd_plan(G, 40, 25), ["plan"])
check(calib_file and calib_file[-1].exists(), "plan keeps an unjudged calibration batch")
# (i) an OpenAlex link merges on its own only when Jev puts it at or above merge_at (0.9 here); below, the checkers decide
for t_, p_ in (("W_L1", 0.85), ("W_L2", 0.95)):
    insert(G, work(t_, f"10.1101/2015.01.01.00098{t_[-1]}", "preprint", title=f"OpenAlex-linked preprint {t_}", author="Ni Ko"))
    insert(G, work(t_ + "P", f"10.1016/j.fake.2016.00098{t_[-1]}", "article", title=f"Retitled article {t_}", author="Ni Ko"))
    G.execute("INSERT INTO preprint_links VALUES (?, ?, '', 'openalex', 'now')", (t_, f"10.1016/j.fake.2016.00098{t_[-1]}"))
    score(G, t_, t_ + "P", p_)
G.commit()
_, _, cert_, unc_ = dedupe.build(G)
check(("W_L1", "W_L1P") in unc_ and ("W_L2", "W_L2P") in cert_,
      "an OpenAlex link Jev scores below merge_at goes to the checkers; at or above, it merges")
for f in list(dedupe.DIR.glob("pairs-*.jsonl")) + list(dedupe.DIR.glob("conflicts-*.jsonl")):
    f.unlink()
# (h) a stopped score run sends no more requests
H = common.connect(T / "kb" / "stop.sqlite")
H.executescript(common.CANDIDATES_DDL)
H.executescript(common.LINKS_DDL)
common.migrate_candidates(H)
for i in range(40):
    insert(H, work(f"W_K{i:02d}", f"10.1016/j.fake.2010.{i:06d}", "article", title=f"Kept {i}", author="Mo Ra"))
    insert(H, work(f"W_P{i:02d}", f"10.1101/2009.{i:06d}", "preprint", title=f"Preprint {i}", author="Mo Ra"),
           duplicate_of=f"W_K{i:02d}", dup_relation="preprint")
H.commit()
sent = []


def bad_post(payload, key, attempts=7, url=None):  # (the signature of facets.post)
    sent.append(1)
    time.sleep(0.05)  # a request takes time; an instant fake lets the one worker drain the queue before the stop
    return {"answers": {"same_work": {"type": "noul", "noul": None}}, "usage": {"input_tokens": 10}}


facets.post = bad_post
code, out = run(lambda: dedupe.cmd_score(H, False, 1, None), ["score"])
check(code and "stopped" in str(code) and len(sent) < 40,
      f"score stops sending after repeated failures ({len(sent)} of 40 requests sent)")
check(H.execute("SELECT count(*) FROM facet_requests").fetchone()[0] == len(sent), "and records the tokens of every answer")
for c_ in (G, H):
    c_.close()
dedupe.PAIRS_PATH = real_cfg

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
for c_ in (conn, S, L, D):
    c_.close()
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

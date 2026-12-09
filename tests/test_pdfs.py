"""Tests for the PDFs a wiki needs and the browser extension's hand-over (pdfs.py, and its routes in service.py).

Run:  litwik's Python:  python tests/test_pdfs.py

Everything happens in two small wikis built in a temp folder; no real wiki is read or written. The service app is
the real one (service.create_app) served without its start-up step, so no model is loaded and no GPU is needed.
PDFs are made here, small and valid, and read with the real Poppler when it is installed (the DOI checks need it).
Exit code 0 when every check passes.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))
T = Path(tempfile.mkdtemp(prefix="litwik_pdfs_test_"))
for name in [k for k in os.environ if k.startswith("LITWIK_")]:
    del os.environ[name]
os.environ.update({"LITWIK_WIKI": str(T / "one"), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1"})
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


# ---------------------------------------------------------------- two small wikis
def source(folder: Path, key: str, doi: str, figures: str, raw: str = "", **more: str) -> None:
    fields = {"type": "source", "title": f"The {key} paper", "created": "2026-11-22", "updated": "2026-11-22",
              "citekey": key, "authors": "[Alpha A, Beta B, Gamma C]",
              "year": key.split("-")[1], "journal": "Test Journal", "doi": doi, "pmid": "null", "pmcid": "null",
              "raw": raw or f"raw/papers/{key}.xml", "evidence_basis": "full-text", "figures": figures, "human_reviewed": "false"} | more
    (folder / "wiki" / "sources" / f"{key}.md").write_text(
        "---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items()) + f"---\n\n# {key}\n", encoding="utf-8")


def wiki_folder(name: str) -> Path:
    root = T / name
    for sub in ("raw/papers", "raw/inbox", "raw/assets", "wiki/sources", "wiki/concepts", "wiki/circuits", "wiki/hubs", "kb"):
        (root / sub).mkdir(parents=True)
    (root / "wiki.toml").write_text(f'name = "{name}"\ntitle = "Wiki {name}"\n[kb]\ndir = "{(root / "kb").as_posix()}"\n', encoding="utf-8")
    return root


ONE, TWO = wiki_folder("one"), wiki_folder("two")
source(ONE, "a-2010-alpha", "10.1000/alpha.1", "none", pmid='"111"', pmcid="PMC111")
source(ONE, "b-2011-beta", "10.1000/beta.2", "images")
source(ONE, "c-2012-gamma", "10.1000/gamma.3", "none")
source(ONE, "d-2013-delta", "10.1000/delta.4", "none")
source(ONE, "e-2014-epsilon", "https://doi.org/10.1000/EPSILON.5", "images")
source(ONE, "f-2015-zeta", "10.1101/2015.01.01.000001", "images", raw="raw/papers/f-2015-zeta-preprint.xml", source_kind="preprint")
source(ONE, "g-2016-eta", "10.1000/eta.7", "none", raw="raw/papers/g-2016-eta-preprint.xml", source_kind="preprint")
source(TWO, "alpha-2010-shared", "10.1000/alpha.1", "none")
for name in ("b-2011-beta.pdf", "c-2012-gamma.pdf", "g-2016-eta-preprint.pdf", "a-2010-alpha.xml"):
    (ONE / "raw" / "papers" / name).write_bytes(b"%PDF-1.4 filed\n%%EOF\n")
(ONE / "raw" / "inbox" / "d-2013-delta.pdf").write_bytes(b"%PDF-1.4 waiting\n%%EOF\n")
(ONE / "raw" / "inbox" / "dropped by hand.pdf").write_bytes(b"%PDF-1.4 other\n%%EOF\n")
GEN = "<!-- litwik:generated start: findings -->\n" + "| [[e-2014-epsilon]] |\n" * 5 + "<!-- litwik:generated end -->\n"
(ONE / "wiki" / "concepts" / "state.md").write_text(
    "---\ntype: concept\nsources: [a-2010-alpha, e-2014-epsilon]\n---\n# State\n"
    "Alpha ([[a-2010-alpha|Alpha 2010]]); again [[a-2010-alpha]] and [[a-2010-alpha#Results]]. Epsilon ([[e-2014-epsilon]]).\n"
    "![[a-2010-alpha-fig1.jpg]]\n" + GEN, encoding="utf-8")
(ONE / "wiki" / "circuits" / "loop.md").write_text(
    "# Loop\n[[e-2014-epsilon|E]] and [[e-2014-epsilon]]; [[a-2010-alpha]].\n", encoding="utf-8")
(ONE / "wiki" / "hubs" / "hub.md").write_text("# Hub\n" + "[[g-2016-eta]]\n" * 9, encoding="utf-8")  # not a topic page

from litwik import config  # noqa: E402

W1, W2 = config.load(config.find(str(ONE))), config.load(config.find(str(TWO)))
from litwik.common import CANDIDATES_DDL  # noqa: E402  (after LITWIK_WIKI names the temp wiki)

db = sqlite3.connect(W1.db_path)
db.executescript(CANDIDATES_DDL)
db.executemany("INSERT INTO candidates (openalex, doi, oa_pdf, decision, duplicate_of, dup_relation) VALUES (?, ?, ?, ?, ?, ?)", [
    ("W1", "10.1000/alpha.1", "http://www.example.org/alpha/pdf", "include", None, None),
    ("W2", "10.1101/2009.01.01.111", "", "include", "W1", "preprint"),
    ("W3", "10.1000/beta.2", "https://pmc.ncbi.nlm.nih.gov/articles/PMC222/", "include", None, None),
    ("W5", "10.1000/epsilon.5", "", "include", None, None),
    ("W6", "10.9999/epsilon-copy", "", "include", "W5", "same-record"),
    ("W7", "10.1000/alpha.1.correction", "", "include", "W1", "correction")])
db.commit()
db.close()

from litwik import pdfs, service, servicetoken  # noqa: E402


def make_pdf(*lines: str, pages: int = 2) -> bytes:
    """A small valid PDF whose first page shows these lines."""
    return make_doc([(lines, False)] + [((f"Page {p + 1} of a test PDF",), False) for p in range(1, pages)])


def make_doc(specs: list[tuple[tuple[str, ...], bool]]) -> bytes:
    """A small valid PDF, one page per (lines, with an image) pair; the image is 300 x 300 pixels of grey."""
    import zlib

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    pixels = zlib.compress(bytes(i % 256 for i in range(300 * 300)))
    objects = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               4: b"<< /Type /XObject /Subtype /Image /Width 300 /Height 300 /ColorSpace /DeviceGray /BitsPerComponent 8 "
                  b"/Filter /FlateDecode /Length %d >>\nstream\n" % len(pixels) + pixels + b"\nendstream"}
    kids, n = [], 5
    for text, image in specs:
        data = (("q 300 0 0 300 150 330 cm /Im1 Do Q " if image else "") + "BT /F1 11 Tf 72 720 Td 14 TL "
                + " ".join(f"({esc(t)}) Tj T*" for t in text) + " ET").encode("latin-1")
        objects[n] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> "
                      b"/XObject << /Im1 4 0 R >> >> /Contents %d 0 R >>" % (n + 1))
        objects[n + 1] = b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"
        kids.append(n)
        n += 2
    objects[2] = b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids) + b"] /Count %d >>" % len(kids)
    out, offsets = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), {}
    for i in sorted(objects):
        offsets[i] = len(out)
        out += b"%d 0 obj\n" % i + objects[i] + b"\nendobj\n"
    xref, size = len(out), max(objects) + 1
    out += b"xref\n0 %d\n0000000000 65535 f \n" % size + b"".join(b"%010d 00000 n \n" % offsets[i] for i in range(1, size))
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, xref)
    return bytes(out)


POPPLER = pdfs.poppler("pdfinfo") is not None and pdfs.poppler("pdftotext") is not None
ALPHA_PDF = make_pdf("The alpha paper", "https://doi.org/10.1000/alpha.1")
BLANK_PDF = make_pdf("A paper that prints no identifier")

print("== 1. DOIs as pages and addresses give them")
check(pdfs.plain_doi("doi:10.1523/JNEUROSCI.0065-12.2012.") == "10.1523/jneurosci.0065-12.2012"
      and pdfs.plain_doi("https://journals.plos.org/x/article?id=10.1371/journal.pbio.1002345&type=printable") == "10.1371/journal.pbio.1002345"
      and pdfs.plain_doi("(see 10.1016/S0896-6273(00)80524-4)") == "10.1016/s0896-6273(00)80524-4"
      and pdfs.plain_doi("https://doi.org/10.1000%2Falpha.1") == "10.1000/alpha.1" and pdfs.plain_doi("no identifier here") == "",
      "a DOI is read bare and in lower case from a DOI, a doi: note, a link, a query string or a sentence")
check(pdfs.doi_forms("10.1101/2020.01.01.123456v2.full.pdf")[-1] == "10.1101/2020.01.01.123456"
      and "10.3389/fnins.2019.00001" in pdfs.doi_forms("10.3389/fnins.2019.00001/full")
      and "10.7554/elife.60153" in pdfs.doi_forms("10.7554/elife.60153.3")
      and pdfs.shorter("10.1126/science.aav7893/suppl_file/sm") == ["10.1126/science.aav7893/suppl_file", "10.1126/science.aav7893"],
      "an address's tail, a bioRxiv version and an eLife version give way to the work's DOI; a supplement's address is cut back")
check(pdfs.dois_in("doi: 10.1016/j.neuron.\n2010.01.033 and https://doi.org/10.1000/beta.2.") == ["10.1016/j.neuron", "10.1000/beta.2", "10.1016/j.neuron.2010.01.033"],
      "the DOIs of a text are found once each, a DOI broken over two lines read joined too")

print("\n== 2. The PDFs a wiki needs, most cited first")
need = pdfs.needs(W1)
by = {p["citekey"]: p for p in need["items"]}
check(need["counts"] == {"missing": 4, "waiting": 1, "extract": 1, "filed": 1, "sources": 7},
      f"each page is missing, waiting in raw/inbox, filed with figures to extract, or filed: {need['counts']}")
check([p["citekey"] for p in need["items"]][:2] == ["a-2010-alpha", "e-2014-epsilon"] and by["a-2010-alpha"]["citations"] == 4
      and by["a-2010-alpha"]["cited_on"] == ["loop", "state"] and by["e-2014-epsilon"]["citations"] == 3 and by["g-2016-eta"]["citations"] == 0,
      "ranked by topic-page citations: aliases and sections count, generated tables, figure embeds and hubs do not")
check("b-2011-beta" not in by and by["c-2012-gamma"]["status"] == "extract" and by["d-2013-delta"]["status"] == "waiting",
      "a filed PDF leaves the list; one whose page still says figures: none stays, to have its figures extracted")
check(by["a-2010-alpha"]["links"] == {"doi": "https://doi.org/10.1000/alpha.1", "open_access": "http://www.example.org/alpha/pdf",
                                      "pmc": "https://pmc.ncbi.nlm.nih.gov/articles/PMC111/",
                                      "europe_pmc": "https://europepmc.org/articles/PMC111?pdf=render", "pubmed": "https://pubmed.ncbi.nlm.nih.gov/111/"}
      and "open_access" not in pdfs.one(W1, "b-2011-beta")["links"] and by["e-2014-epsilon"]["doi"] == "10.1000/epsilon.5",
      "links: the publisher's page by DOI, an open-access copy (not PMC's, which is linked as PMC), PMC and PubMed")
check(by["f-2015-zeta"]["want"] == "f-2015-zeta-preprint.pdf" and by["g-2016-eta"]["want"] == "g-2016-eta.pdf"
      and "upgrade" in by["g-2016-eta"]["note"] and by["g-2016-eta"]["preprint_pdf"],
      "a page read from a preprint with no published version wants the preprint PDF; one kept as the published version wants that")
check([u["file"] for u in need["inbox_unmatched"]] == ["dropped by hand.pdf"] and need["inbox_unmatched"][0]["why"]
      and need["inbox_other"] == [] and pdfs.one(W1, "nope") is None and need["extension_id"] == pdfs.EXTENSION_ID,
      "a PDF in raw/inbox that is for no paper is listed apart, with why; a page that does not exist is None")

print("\n== 3. Which paper a DOI is")
WIKIS = {"one": W1, "two": W2}
m = pdfs.match(WIKIS, "https://doi.org/10.1000/ALPHA.1")
check(sorted((x["wiki"], x["citekey"]) for x in m["matches"]) == [("one", "a-2010-alpha"), ("two", "alpha-2010-shared")]
      and m["matches"][0]["citations"] == 4 and [x["wiki"] for x in pdfs.match(WIKIS, "10.1000/alpha.1", "two")["matches"]] == ["two"],
      "a DOI matches the page with that DOI in each served wiki, or in the one named")
pre = pdfs.match(WIKIS, "10.1101/2009.01.01.111v3")
check(not pre["matches"] and pre["related"][0]["relation"] == "preprint" and pre["related"][0]["wanted_doi"] == "10.1000/alpha.1",
      "the preprint of a paper is no match: it is named as related, with the DOI the wiki wants")
check([x["citekey"] for x in pdfs.match(WIKIS, "10.9999/epsilon-copy")["matches"]] == ["e-2014-epsilon"]
      and pdfs.match(WIKIS, "10.1000/alpha.1.correction")["related"][0]["relation"] == "correction"
      and pdfs.match(WIKIS, "10.5555/unknown") == {"doi": "10.5555/unknown", "matches": [], "related": [], "scope": []},
      "the same document under a second DOI is a match; a correction is not; an unknown DOI matches nothing")

print("\n== 4. Receiving a PDF")
source(ONE, "h-2017-theta", "10.1000/theta.8", "none")
inbox1, inbox2 = ONE / "raw" / "inbox", TWO / "raw" / "inbox"
before = sorted(p.name for p in inbox1.iterdir())
status, body = pdfs.receive(WIKIS, b"<!DOCTYPE html><html><body>Please sign in</body></html>", "10.1000/alpha.1")
check(status == 400 and "web page" in body["error"], f"a web page is refused as not a PDF: {body.get('error')}")
check(pdfs.receive(WIKIS, b"just some bytes", "10.1000/alpha.1")[0] == 400 and pdfs.receive(WIKIS, b"", "10.1000/alpha.1")[0] == 400,
      "bytes that are not a PDF, and an empty upload, are refused")
status, body = pdfs.receive(WIKIS, ALPHA_PDF[:-40], "10.1000/alpha.1")
check(status == 400 and "incomplete" in body["error"], "a PDF cut short is refused")
status, body = pdfs.receive(WIKIS, BLANK_PDF, "10.5555/unknown")
check(status == 404 and "10.5555/unknown" in body["error"], f"a DOI no page has is refused: {body.get('error')}")
status, body = pdfs.receive(WIKIS, ALPHA_PDF, "10.1101/2009.01.01.111")
check(status == 409 and "preprint" in body["error"] and body["related"][0]["wanted_doi"] == "10.1000/alpha.1",
      "the preprint's DOI is refused, pointing at the version the wiki wants")
check(sorted(p.name for p in inbox1.iterdir()) == before and not any(inbox2.iterdir()), "nothing was written by a refused upload")

status, body = pdfs.receive(WIKIS, ALPHA_PDF, "https://doi.org/10.1000/alpha.1", "one", "https://www.example.org/alpha/pdf?token=SECRET")
saved = inbox1 / "a-2010-alpha.pdf"
check(status == 200 and [s["path"] for s in body["saved"]] == ["raw/inbox/a-2010-alpha.pdf"] and saved.read_bytes() == ALPHA_PDF
      and not any(inbox2.iterdir()) and body["warnings"] == [] and (not POPPLER or body["saved"][0]["pages"] == 2),
      "a PDF for a needed paper is saved as raw/inbox/<citekey>.pdf of the wiki named, byte for byte")
log = [json.loads(line) for line in (W1.kb_dir / "pdf-inbox.jsonl").read_text(encoding="utf-8").splitlines()]
check(log[-1]["citekey"] == "a-2010-alpha" and log[-1]["source"] == "www.example.org" and "SECRET" not in json.dumps(log),
      "the save is logged in the kb folder, with only the host it came from (an address can carry a token)")
status, body = pdfs.receive(WIKIS, make_pdf("A second copy", "https://doi.org/10.1000/alpha.1"), "10.1000/alpha.1", "one")
check(status == 409 and "already waiting" in body["error"] and saved.read_bytes() == ALPHA_PDF, "a PDF already waiting is never overwritten")
status, body = pdfs.receive(WIKIS, ALPHA_PDF, "10.1000/alpha.1")
check(status == 200 and [s["wiki"] for s in body["saved"]] == ["two"] and [s["wiki"] for s in body["skipped"]] == ["one"]
      and (inbox2 / "alpha-2010-shared.pdf").read_bytes() == ALPHA_PDF,
      "with no wiki named, every wiki that has the paper and lacks its PDF gets it; the others say why not")
status, body = pdfs.receive(WIKIS, make_pdf("Beta", "doi:10.1000/beta.2"), "10.1000/beta.2")
check(status == 409 and "already filed" in body["error"] and not (inbox1 / "b-2011-beta.pdf").exists(), "a paper whose PDF is filed gets no second one")
status, body = pdfs.receive(WIKIS, BLANK_PDF, "10.9999/epsilon-copy")
check(status == 200 and (inbox1 / "e-2014-epsilon.pdf").exists() and (not POPPLER or "do not show this paper's DOI" in body["warnings"][0]),
      "a PDF that prints no DOI is saved by the page's DOI, with a warning to check it")
if POPPLER:
    status, body = pdfs.receive(WIKIS, make_pdf("Some other paper", "DOI: 10.1000/ETA.7"))
    check(status == 200 and body["matched_by"] == "the DOI printed in the PDF" and (inbox1 / "g-2016-eta.pdf").exists(),
          "with no DOI sent (a tab showing the PDF itself), the DOI printed on its first page names the paper")
    status, body = pdfs.receive(WIKIS, make_pdf("Delta", "https://doi.org/10.1000/delta.4"), "10.1000/zeta.9")
    check(status == 409 and "already waiting" in body["error"],
          "a DOI from the page that matches nothing gives way to the one the PDF prints (here a paper already waiting)")
    status, body = pdfs.receive(WIKIS, ALPHA_PDF, "10.1000/theta.8")
    check(status == 409 and "another paper" in body["error"] and not (inbox1 / "h-2017-theta.pdf").exists(),
          f"a PDF that gives another paper's DOI as its own is refused: {body.get('error')}")
    status, body = pdfs.receive(WIKIS, BLANK_PDF)
    check(status == 404 and "no DOI came with the PDF" in body["error"], "a PDF with no DOI, sent with none, names no paper")
    commentary = make_pdf("News and views on the theta paper", "doi:10.5555/news.1", "Theta et al. https://doi.org/10.1000/theta.8")
    status, body = pdfs.receive(WIKIS, commentary, "10.5555/news.1")
    check(status == 404 and "as its own" in body["error"], "a commentary sent with its own DOI is not filed as the paper it cites")
    status, body = pdfs.receive(WIKIS, commentary)
    check(status == 409 and "several" in body["error"] and not (inbox1 / "h-2017-theta.pdf").exists(),
          "nor when it comes with no DOI: a first page giving several DOIs names no paper")
    status, body = pdfs.receive(WIKIS, b"%PDF-1.4\nthis is not really a PDF\n%%EOF\n", "10.1000/theta.8")
    check(status == 400 and "does not open" in body["error"], "a file that only looks like a PDF is refused when Poppler cannot open it")
    SUPP_A = make_pdf("Supplementary Materials for", "The a-2010-alpha paper", "https://doi.org/10.1000/alpha.1", "Materials and Methods")
    status, body = pdfs.receive(WIKIS, SUPP_A, "10.1000/alpha.1", "one")
    check(status == 200 and body["kind"] == "supplement" and [s["path"] for s in body["saved"]] == ["raw/inbox/a-2010-alpha-supp-1.pdf"]
          and body["warnings"] == [] and (inbox1 / "a-2010-alpha.pdf").read_bytes() == ALPHA_PDF,
          "a supplement is saved as <citekey>-supp-1.pdf, never under the paper's own name")
    status, body = pdfs.receive(WIKIS, SUPP_A, "10.1000/alpha.1", "one")
    check(status == 409 and "already there as raw/inbox/a-2010-alpha-supp-1.pdf" in body["error"], "the same supplement twice is refused")
    status, body = pdfs.receive(WIKIS, make_pdf("Supplemental Information", "The a-2010-alpha paper", "Figures S1 to S4"), "", "one")
    check(status == 200 and body["saved"][0]["path"] == "raw/inbox/a-2010-alpha-supp-2.pdf" and body["matched_by"].startswith("the paper's title")
          and "matched by the title" in body["warnings"][0],
          "a supplement that prints no DOI is named by the paper's title on its first page, and numbered on")
    status, body = pdfs.receive(WIKIS, make_pdf("Supporting Information", "Table S1"),
                                "https://www.science.org/doi/suppl/10.1000/alpha.1/suppl_file/alpha_sm.pdf", "one")
    check(status == 200 and body["saved"][0]["path"] == "raw/inbox/a-2010-alpha-supp-3.pdf", "a supplement's own address gives its paper's DOI")
    late = make_pdf("Theta et al. 2017", *[f"Line {i} of the abstract with several words in it." for i in range(6)],
                    "This article contains supplemental material.")
    check(not pdfs.is_supplement(pdfs.pdf_read(late)) and pdfs.is_supplement(pdfs.pdf_read(SUPP_A)),
          "a paper that mentions its supplemental material lower on its first page is not a supplement")
else:
    print("  skipped: Poppler is not installed, so the checks that read a PDF's text were not run")
cap = pdfs.MAX_BYTES
pdfs.MAX_BYTES = 1000
check(pdfs.receive(WIKIS, make_pdf("x" * 900), "10.1000/theta.8")[0] == 413, "a file over the size cap is refused")
pdfs.MAX_BYTES = cap

print("\n== 5. Through the service")
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
BASE = f"http://127.0.0.1:{PORT}"
import uvicorn  # noqa: E402

app = service.create_app(WIKIS, PORT)
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning", lifespan="off"))  # no models
threading.Thread(target=server.run, daemon=True).start()


def call(path: str, data: bytes | None = None, headers: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/pdf", "X-Litwik": "1", **servicetoken.header()} | (headers or {}),
                                 method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


deadline = time.time() + 30
while time.time() < deadline:
    try:
        call("/api/health")
        break
    except (urllib.error.URLError, ConnectionError):
        time.sleep(0.2)
status, listing = call("/api/wikis/one/pdfs")
check(status == 200 and listing["items"][0]["citekey"] == "a-2010-alpha" and listing["counts"]["waiting"] >= 2,
      "GET /api/wikis/<wiki>/pdfs gives the ranked list, with the PDFs now waiting")
check(call("/api/wikis/one/pdfs/a-2010-alpha")[0] == 200 and call("/api/wikis/one/pdfs/nope")[0] == 404
      and call("/api/wikis/three/pdfs")[0] == 404, "one paper's state by citekey; an unknown page or wiki is 404")
status, found = call("/api/pdfs/match?doi=10.1000/eta.7")
check(status == 200 and found["matches"][0]["citekey"] == "g-2016-eta" and found["service"] == "litwik" and found["wikis"] == ["one", "two"],
      "GET /api/pdfs/match names the paper and says which service answered")
ETA = make_pdf("Theta", "https://doi.org/10.1000/theta.8")
status, body = call("/api/pdfs/inbox?doi=10.1000%2Ftheta.8&wiki=one", ETA)
check(status == 200 and (inbox1 / "h-2017-theta.pdf").read_bytes() == ETA, "POST /api/pdfs/inbox saves the PDF sent as the request body")
check(call("/api/pdfs/inbox?doi=10.1000/theta.8&wiki=three", ETA)[0] == 404 and call("/api/pdfs/inbox?doi=10.1000/theta.8", b"<html></html>")[0] == 400,
      "an unknown wiki is 404; a web page is 400")
pdfs.MAX_BYTES = 1000
status, body = call("/api/pdfs/inbox?doi=10.1000/theta.8", make_pdf("y" * 2000))
pdfs.MAX_BYTES = cap
check(status == 413, "an upload over the cap is 413")

print("\n== 6. Who may call: the extension's own origin, on its two routes only")
EXT, OTHER = {"Origin": pdfs.EXTENSION_ORIGIN}, {"Origin": "chrome-extension://" + "a" * 32}
check(call("/api/pdfs/match?doi=10.1000/alpha.1", headers=EXT)[0] == 200 and call("/api/pdfs/inbox?wiki=one", b"<html></html>", EXT)[0] == 400,
      "the pinned extension reaches the DOI lookup and the inbox (which then judges the file)")
check(all(call(p, headers=EXT)[0] == 403 for p in ("/api/health", "/api/wikis", "/api/wikis/one/pdfs", "/api/wikis/one/pdfs/a-2010-alpha", "/api/pdfs/match/"))
      and call("/api/wikis/one/documents", b"{}", EXT)[0] == 403, "the extension's origin is refused on every other route")
check(call("/api/pdfs/match", headers=OTHER)[0] == 403 and call("/api/pdfs/inbox?wiki=one", ALPHA_PDF, OTHER)[0] == 403
      and call("/api/pdfs/match", headers={"Origin": pdfs.EXTENSION_ORIGIN + "x"})[0] == 403
      and call("/api/pdfs/match", headers={"Origin": "https://evil.example"})[0] == 403,
      "another extension, a longer ID and another site are refused on the two routes too")
check(call("/api/pdfs/match", headers={"Origin": "http://127.0.0.1:5173"})[0] == 200 and call("/api/pdfs/match")[0] == 200,
      "the app's own local origin, and a request with no origin, are served as before")

print("\n== 7. Filing what waits in raw/inbox (`litwik pdfs file`)")
TODAY = time.strftime("%Y-%m-%d")
THREE = wiki_folder("three")
W3 = config.load(config.find(str(THREE)))
WIKIS["three"] = W3  # served from here on: the routes read the service's own dict


def fig_xml(fid: str, label: str, title: str, href: str) -> str:
    return f'<fig id="{fid}"><label>{label}</label><caption><title>{title}</title><p>(A) Panel text.</p></caption><graphic xlink:href="{href}"/></fig>'


def article(*figs: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><article xmlns:xlink="http://www.w3.org/1999/xlink"><body>{"".join(figs)}</body></article>'


source(THREE, "k-2018-kappa", "10.2000/kappa.1", "none")
(THREE / "raw" / "papers" / "k-2018-kappa.xml").write_text(article(
    fig_xml("F1", "Figure 1", "Running raises visual gain in layer 2/3", "nihms1f1"),
    fig_xml("F2", "Figure 2", "Pupil dilation tracks arousal across sessions", "nihms1f2.tif"),
    fig_xml("F3", "Figure 3", "A model of state-dependent gain in cortex", "nihms1f3"),
    fig_xml("F4", "Figure 4", "A legend the PDF never prints", "nihms1f4"),
    fig_xml("F5", "Figure 5", "Locomotion and whisking share a code", "nihms1f5"),
    fig_xml("E1", "Extended Data Fig. 1", "Histology of the recording sites", "nihms1e1")), encoding="utf-8")
KAPPA = make_doc([
    (("Kappa et al. 2018", "https://doi.org/10.2000/kappa.1", "As Figure 2 shows, pupil dilation was large."), False),
    (("Figure 1. Running raises visual gain in layer 2/3.", "(A) Panel text."), True),
    (("Figure 2. Pupil dilation tracks arousal across sessions.", "(A) Panel text."), False),
    ((), True),  # Figure 2's image, alone on the page after its legend
    (("Figure 3. A model of state-", "dependent gain in cortex.", "(A) Panel text."), False),  # drawn as lines: no image
    (("Figure 5. Loco-", "motion and whisking share a code.", "(A) Panel text."), False),  # a word broken at a soft hyphen
    (tuple("Discussion of the results in some words here and there." for _ in range(8)), False),
    (("Extended Data Fig. 1 | Histology of the recording sites.",), True)])
source(THREE, "m-2019-mu", "10.2000/mu.2", "none")
page_m = THREE / "wiki" / "sources" / "m-2019-mu.md"
page_m.write_bytes(page_m.read_bytes().replace(b"\n", b"\r\n"))  # a page with Windows line endings
(THREE / "raw" / "papers" / "m-2019-mu.xml").write_text(article(fig_xml("F1", "Figure 1", "Licking suppresses auditory responses", "f1")), encoding="utf-8")
MU = make_doc([(("Mu et al. 2019", "doi:10.2000/mu.2", "Figure 1. Licking suppresses auditory responses in A1."), True)])
source(THREE, "n-2020-nu", "10.2000/nu.3", "images")
(THREE / "raw" / "papers" / "n-2020-nu.xml").write_text(article(fig_xml("F1", "Figure 1", "Whisking opens a window", "f1")), encoding="utf-8")
(THREE / "raw" / "assets" / "n-2020-nu").mkdir(parents=True)
OLD_IMAGE = b"\xff\xd8\xff\xe0 an image from PMC"
(THREE / "raw" / "assets" / "n-2020-nu" / "n-2020-nu-fig1.jpg").write_bytes(OLD_IMAGE)
NU = make_doc([(("Nu et al. 2020", "doi:10.2000/nu.3"), False), (("Figure 1. Whisking opens a window.",), True)])
source(THREE, "p-2021-pi", "10.2000/pi.4", "none")
PI = make_pdf("Mu et al. 2019", "doi:10.2000/mu.2")  # Mu's PDF, saved under Pi's name
source(THREE, "q-2022-qoppa", "10.2000/qoppa.5", "none")  # read from the published version; a preprint arrives
(THREE / "raw" / "papers" / "q-2022-qoppa.xml").write_text(article(fig_xml("F1", "Figure 1", "Qoppa cells fire before a lick", "f1")), encoding="utf-8")
(THREE / "raw" / "papers" / "q-2022-qoppa-preprint.xml").write_text(
    article(fig_xml("F1", "Figure 1", "Qoppa cells fire before licking starts", "f1")), encoding="utf-8")
QOPPA_PRE = make_doc([(("bioRxiv preprint doi: https://doi.org/10.1101/2021.01.01.000005",
                        "Figure 1. Qoppa cells fire before licking starts."), True)])
source(THREE, "r-2023-rho", "10.2000/rho.6", "none")
RHO_SUPP = make_pdf("Supplementary Materials for", "The r-2023-rho paper", "DOI: 10.2000/rho.6", "Materials and Methods")  # under the paper's name
SUPP_M = make_pdf("Supplemental Information", "The m-2019-mu paper", "Figures S1 to S3")
NU_PRE = make_pdf("bioRxiv preprint doi: https://doi.org/10.1101/2020.02.02.000003", "Nu et al.")
source(THREE, "s-2024-sigma", "10.1101/2024.01.01.000007", "images", raw="raw/papers/s-2024-sigma-preprint.xml", source_kind="preprint")
SIGMA_PUB = make_pdf("Sigma et al. 2025", "https://doi.org/10.2000/sigma.7")  # its published version: an upgrade
inbox3 = THREE / "raw" / "inbox"
for name, data in (("k-2018-kappa.pdf", KAPPA), ("m-2019-mu.pdf", MU), ("n-2020-nu.pdf", NU), ("p-2021-pi.pdf", PI),
                   ("q-2022-qoppa.pdf", QOPPA_PRE), ("r-2023-rho.pdf", RHO_SUPP), ("m-2019-mu-supp-1.pdf", SUPP_M),
                   ("n-2020-nu-preprint.pdf", NU_PRE), ("s-2024-sigma.pdf", SIGMA_PUB)):
    (inbox3 / name).write_bytes(data)
LOG3 = THREE / "log.md"
LOG3.write_text("# Log\n\n## [2026-11-01] setup | Started\n- A first entry.\n", encoding="utf-8")
CHECKLIST = THREE / "wiki" / "pdf-checklist.md"
CHECKLIST.write_bytes("\r\n".join([
    "---", "type: meta", "title: PDF checklist", "created: 2026-10-28", "updated: 2026-11-01", "tags: []", "---", "",
    "# PDF checklist", "", "## Still needed (6)", "", "| Citekey | Filed | Missing |", "|---|---|---|",
    "| [[k-2018-kappa]] | XML | PDF |", "| [[m-2019-mu]] | XML | PDF |", "| [[p-2021-pi]] | XML | PDF |",
    "| [[q-2022-qoppa]] | XML | PDF |", "| [[r-2023-rho]] | XML | PDF |", "",
    "### Figures present, published PDF missing", "", "| Citekey | Filed | Missing |", "|---|---|---|", "| [[n-2020-nu]] | XML, images | PDF |", "",
    "## Filed automatically (2026-11-03)", "- [[old-2001-paper]]: earlier.", ""]).encode("utf-8"))
checklist_before, page_m_before, inbox_before = CHECKLIST.read_bytes(), page_m.read_bytes(), sorted(p.name for p in inbox3.iterdir())
listing = pdfs.needs(W3)
check(sorted((o["file"], o["kind"]) for o in listing["others_waiting"])
      == [("m-2019-mu-supp-1.pdf", "supplement"), ("n-2020-nu-preprint.pdf", "preprint"), ("s-2024-sigma.pdf", "published")]
      and listing["inbox_other"] == [], "the list names the other PDFs waiting for a paper: supplements, a preprint, a published version")

if POPPLER and pdfs.poppler("pdftoppm") and pdfs.poppler("pdfimages"):
    plan = pdfs.file_waiting(W3, write=False)
    k = next(r for r in plan["filed"] if r["citekey"] == "k-2018-kappa")
    check(plan["dry_run"] and sorted((r["citekey"], r["kind"]) for r in plan["filed"])
          == [("k-2018-kappa", "article"), ("m-2019-mu", "article"), ("m-2019-mu", "supplement"), ("n-2020-nu", "article"),
              ("n-2020-nu", "preprint"), ("q-2022-qoppa", "preprint"), ("r-2023-rho", "supplement")]
          and sorted(r["citekey"] for r in plan["not_filed"]) == ["p-2021-pi", "s-2024-sigma"]
          and sorted(p.name for p in inbox3.iterdir()) == inbox_before and not (THREE / "raw" / "assets" / "k-2018-kappa").exists()
          and CHECKLIST.read_bytes() == checklist_before and page_m.read_bytes() == page_m_before and not (W3.kb_dir / "pdfs").exists()
          and LOG3.read_text(encoding="utf-8").count("## [") == 1,
          "a dry run says what it would file and moves, draws and writes nothing")
    check({f["label"]: f.get("page") for f in k["figures"]}
          == {"Figure 1": 2, "Figure 2": 4, "Figure 3": 5, "Figure 4": None, "Figure 5": 6, "Extended Data Fig. 1": 8},
          f"each figure is found by its legend: on its page, on the image page after a text-only legend, drawn as lines, "
          f"across a word broken at a line end, or not at all: {[(f['label'], f.get('page')) for f in k['figures']]}")
    only = pdfs.file_waiting(W3, ["m-2019-mu", "zzz-2000-none"], write=False)
    check(sorted(r["kind"] for r in only["filed"]) == ["article", "supplement"] and only["not_waiting"] == ["zzz-2000-none"],
          "named papers only; a name with nothing waiting is said")
    check(call("/api/wikis/three/pdfs/file", b"{}", EXT)[0] == 403, "the extension's origin may not file")
    status, done = call("/api/wikis/three/pdfs/file", b"{}", {"Content-Type": "application/json"})
    by = {(r["citekey"], r["kind"]): r for r in done.get("filed", [])}
    left = {r["citekey"]: r["why"] for r in done.get("not_filed", [])}
    check(status == 200 and len(by) == 7 and sorted(left) == ["p-2021-pi", "s-2024-sigma"] and "another paper" in left["p-2021-pi"]
          and "upgrade" in left["s-2024-sigma"], "POST /api/wikis/<wiki>/pdfs/file files what waits; another paper's PDF and an upgrade stay")
    papers3, assets_k = THREE / "raw" / "papers", THREE / "raw" / "assets" / "k-2018-kappa"
    check((papers3 / "k-2018-kappa.pdf").read_bytes() == KAPPA and (papers3 / "m-2019-mu.pdf").read_bytes() == MU
          and sorted(p.name for p in inbox3.iterdir()) == ["p-2021-pi.pdf", "s-2024-sigma.pdf"],
          "filed PDFs moved to raw/papers byte for byte; the ones left stay in the inbox")
    check((papers3 / "m-2019-mu-supp-1.pdf").read_bytes() == SUPP_M and (papers3 / "r-2023-rho-supp-1.pdf").read_bytes() == RHO_SUPP
          and not (papers3 / "r-2023-rho.pdf").exists() and pdfs.head_fields(THREE / "wiki" / "sources" / "r-2023-rho.md")["figures"] == "none",
          "supplements are filed as <citekey>-supp-<N>.pdf, one saved under the paper's own name too, and change nothing else")
    check((papers3 / "q-2022-qoppa-preprint.pdf").read_bytes() == QOPPA_PRE and not (papers3 / "q-2022-qoppa.pdf").exists()
          and sorted(p.name for p in (THREE / "raw" / "assets" / "q-2022-qoppa").iterdir()) == ["q-2022-qoppa-preprint-fig1.jpg"]
          and pdfs.head_fields(THREE / "wiki" / "sources" / "q-2022-qoppa.md")["figures"] == "none"
          and (papers3 / "n-2020-nu-preprint.pdf").read_bytes() == NU_PRE and by[("n-2020-nu", "preprint")]["figures"] == [],
          "a preprint of a published page is filed as <citekey>-preprint.pdf with -preprint images (from its own XML), "
          "and the page's figures: stays")
    made = sorted(p.name for p in assets_k.iterdir())
    check(made == ["k-2018-kappa-edfig1.jpg", "k-2018-kappa-fig1.jpg", "k-2018-kappa-fig2.tif", "k-2018-kappa-fig3.jpg", "k-2018-kappa-fig5.jpg"]
          and (assets_k / "k-2018-kappa-fig1.jpg").read_bytes()[:3] == b"\xff\xd8\xff"
          and (assets_k / "k-2018-kappa-fig2.tif").read_bytes()[:4] in (b"II*\x00", b"MM\x00*"),
          f"images named as the parser looks for them, in the format the name says: {made}")
    from PIL import Image  # noqa: E402

    with Image.open(assets_k / "k-2018-kappa-fig1.jpg") as im:
        check(im.size == (1275, 1650), f"a figure image is its whole page at 150 dpi: {im.size}")
    fm_k = pdfs.head_fields(THREE / "wiki" / "sources" / "k-2018-kappa.md")
    fm_m = pdfs.head_fields(page_m)
    check(fm_k["figures"] == "pdf-only" and fm_m["figures"] == "images" and fm_m["updated"] == TODAY
          and pdfs.head_fields(THREE / "wiki" / "sources" / "n-2020-nu.md")["figures"] == "images",
          "figures: images when every main figure has an image, pdf-only when one is missing (Figure 4)")
    raw_m = page_m.read_bytes()
    check(raw_m.count(b"\r\n") == page_m_before.count(b"\r\n") and b"\n" not in raw_m.replace(b"\r\n", b"")
          and raw_m.replace(b"figures: images", b"figures: none").replace(f"updated: {TODAY}".encode(), b"updated: 2026-11-22") == page_m_before,
          "only figures: and updated: change on the page, and its Windows line endings stay")
    check((THREE / "raw" / "assets" / "n-2020-nu" / "n-2020-nu-fig1.jpg").read_bytes() == OLD_IMAGE
          and by[("n-2020-nu", "article")]["figures"][0].get("kept") == "n-2020-nu-fig1.jpg"
          and by[("n-2020-nu", "article")]["figures_value"] == "figures: already images",
          "an image already there is kept, never drawn over")
    check(pdfs.raise_figures(page_m, "pdf-only", TODAY) is None and pdfs.head_fields(page_m)["figures"] == "images",
          "figures: is never lowered")
    text = CHECKLIST.read_bytes().decode("utf-8")
    filed_at = text.index("## Filed from the inbox")
    check("## Still needed (3)" in text and all(f"| [[{c}]]" in text for c in ("p-2021-pi", "q-2022-qoppa", "r-2023-rho"))
          and not any(f"| [[{c}]]" in text for c in ("k-2018-kappa", "m-2019-mu", "n-2020-nu"))
          and filed_at < text.index("## Filed automatically") and text.index("[[k-2018-kappa]]", filed_at) < text.index("[[n-2020-nu]]", filed_at)
          and "[[q-2022-qoppa]]" not in text[filed_at:] and f"updated: {TODAY}" in text and "\n" not in text.replace("\r\n", ""),
          "the checklist loses only the rows of papers whose own PDF was filed, counts again, and keeps its line endings")
    report = json.loads(Path(done["report"]).read_text(encoding="utf-8"))
    rk = next(r for r in report["filed"] if r["citekey"] == "k-2018-kappa")
    check(Path(done["report"]).parent == W3.kb_dir / "pdfs" and Path(done["report"]).name.startswith("file-")
          and rk["file"] == "raw/papers/k-2018-kappa.pdf" and [f["label"] for f in rk["figures_skipped"]] == ["Figure 4"]
          and {f["label"]: f["page"] for f in rk["figures_placed"]}["Figure 2"] == 4 and rk["figures_value"] == "figures: none -> pdf-only"
          and rk["checklist_row_removed"] and sorted(r["citekey"] for r in report["left"]) == ["p-2021-pi", "s-2024-sigma"]
          and not next(r for r in report["filed"] if r["citekey"] == "q-2022-qoppa")["checklist_row_removed"],
          "one JSON report for the run goes to <kb dir>/pdfs/: each file, its figures placed, kept and skipped, and the value set")
    log3 = LOG3.read_text(encoding="utf-8")
    entry = log3[log3.index(f"## [{TODAY}] ingest | PDFs filed from raw/inbox: 7, 2 left there"):]
    check(log3.count("## [") == 2 and "- [[k-2018-kappa]]: `raw/papers/k-2018-kappa.pdf`; 5 figure images made" in entry
          and "`raw/papers/r-2023-rho-supp-1.pdf`, a supplement" in entry and "`raw/papers/q-2022-qoppa-preprint.pdf`, the work's preprint" in entry
          and "Left in raw/inbox: `raw/inbox/p-2021-pi.pdf`" in entry and Path(done["report"]).name in entry,
          "one ingest entry for the run is appended to log.md, listing the files")
    status, after = call("/api/wikis/three/pdfs")
    states = {p["citekey"]: p["status"] for p in after["items"]}
    check(states == {"k-2018-kappa": "extract", "p-2021-pi": "waiting", "q-2022-qoppa": "missing", "r-2023-rho": "missing", "s-2024-sigma": "missing"},
          f"afterwards Kappa has a figure still to get, Pi still waits, and Qoppa and Rho still want their own PDF: {states}")
    env3 = {k: v for k, v in os.environ.items() if not k.startswith("LITWIK_")} | {"PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}
    cli = subprocess.run([sys.executable, "-m", "litwik", "--wiki", str(THREE), "pdfs", "file", "--dry-run"],
                         capture_output=True, text=True, encoding="utf-8", env=env3, cwd=str(T))
    check(cli.returncode == 1 and "left   p-2021-pi: the PDF gives 10.2000/mu.2" in cli.stdout and "left   s-2024-sigma: the published PDF" in cli.stdout,
          f"`litwik pdfs file` says what it leaves, and why: {cli.stdout.strip()[:160]}")

    import io  # noqa: E402
    import textwrap  # noqa: E402

    import paperpdf as _paper  # noqa: E402  (a paper as a PDF, made here)
    from litwik import programs  # noqa: E402

    def scan_of_mu() -> bytes:
        """A 2-page paper for m-2019-mu whose page 2 shows `Figure 1. Licking suppresses auditory responses`, its pages
        drawn by Poppler at 200 dpi and saved by Pillow as a PDF of images only: a scan, with no text layer."""
        from PIL import Image

        prose = ("Neurons in the auditory cortex respond to sounds, and their responses change when the animal licks "
                 "for water. We recorded from many cells while mice heard short tones and licked a spout for a reward. "
                 "Most cells fired less when the mouse was licking than when it sat still, and the change was largest "
                 "for the sounds the cell liked best. ")

        def lines_of(head: list[str], words: str) -> list[tuple[float, float, float, str]]:
            rows = head + textwrap.wrap(words, 78)
            return [(54, 740 - 16 * i, 11, row) for i, row in enumerate(rows)]
        page1 = lines_of(["Mu et al. 2019", "Licking and hearing in the mouse"], prose * 4)
        page2 = lines_of(["Figure 1. Licking suppresses auditory responses in A1.", "(A) Panel text."], prose * 3)
        text_pdf = T / "mu_text.pdf"
        text_pdf.write_bytes(_paper.pdf([page1, page2]))
        drawn = T / "mu_scan_pages"
        shutil.rmtree(drawn, ignore_errors=True)
        drawn.mkdir()
        subprocess.run([pdfs.poppler("pdftoppm"), "-r", "200", "-png", str(text_pdf), str(drawn / "p")], check=True, timeout=300)
        images = [Image.open(p).convert("RGB") for p in sorted(drawn.glob("p-*.png"))]
        out = io.BytesIO()
        images[0].save(out, format="PDF", save_all=True, append_images=images[1:], resolution=200)
        return out.getvalue()

    MU_SCAN = scan_of_mu()
    held_mu = T / "held_mu"

    def mu_fresh() -> None:
        """m-2019-mu as before its PDF came: no raw/papers/m-2019-mu.pdf, no image, no original; the scan waits."""
        for p in (papers3 / "m-2019-mu.pdf", THREE / "raw" / "originals" / "m-2019-mu.pdf"):
            p.unlink(missing_ok=True)
        shutil.rmtree(THREE / "raw" / "assets" / "m-2019-mu", ignore_errors=True)
        (inbox3 / "m-2019-mu.pdf").write_bytes(MU_SCAN)

    held_mu.mkdir()  # what section 7 filed for m-2019-mu, put back after these two tests
    shutil.move(str(papers3 / "m-2019-mu.pdf"), str(held_mu / "m-2019-mu.pdf"))
    shutil.move(str(THREE / "raw" / "assets" / "m-2019-mu"), str(held_mu / "assets"))

    def test_scan_figures_placed() -> None:
        mu_fresh()
        done = pdfs.file_waiting(W3, ["m-2019-mu"])
        r = next((r for r in done["filed"] if r["citekey"] == "m-2019-mu" and r["kind"] == "article"), {})
        filed = papers3 / "m-2019-mu.pdf"
        text = pdfs.page_texts(filed) if filed.is_file() else []
        report = json.loads(Path(done["report"]).read_text(encoding="utf-8")) if done.get("report") else {"filed": []}
        rm = next((x for x in report["filed"] if x["citekey"] == "m-2019-mu"), {})
        fig1 = next((f for f in rm.get("figures_placed", []) if f["label"] == "Figure 1"), {})
        check(len(" ".join(text).split()) >= 200 and "Licking suppresses auditory responses" in " ".join(" ".join(text).split())
              and (THREE / "raw" / "originals" / "m-2019-mu.pdf").read_bytes() == MU_SCAN and not (inbox3 / "m-2019-mu.pdf").exists()
              and fig1.get("page") == 2 and r.get("ocr", "").startswith("text by OCR (Tesseract ")
              and "original in raw/originals/m-2019-mu.pdf" in r.get("ocr", ""),
              f"test_scan_figures_placed: a filed scan is OCR'd, its original kept in raw/originals, and Figure 1 placed on "
              f"page 2 ({r.get('ocr')}; {r.get('figures')}; {r.get('why')})")

    def test_scan_files_without_tesseract() -> None:
        mu_fresh()
        real = programs.tesseract
        programs.tesseract = lambda: None
        try:
            done = pdfs.file_waiting(W3, ["m-2019-mu"])
        finally:
            programs.tesseract = real
        r = next((r for r in done["filed"] if r["citekey"] == "m-2019-mu" and r["kind"] == "article"), {})
        check((papers3 / "m-2019-mu.pdf").read_bytes() == MU_SCAN and not (THREE / "raw" / "originals" / "m-2019-mu.pdf").exists()
              and not (inbox3 / "m-2019-mu.pdf").exists() and "litwik get-tesseract" in r.get("ocr", ""),
              f"test_scan_files_without_tesseract: without Tesseract the scan is filed as before, and says to run "
              f"litwik get-tesseract ({r.get('ocr')}; {r.get('why')})")

    def test_scan_failed_move_leaves_no_original() -> None:
        mu_fresh()
        real = pdfs._move

        def refuse(src, dest):
            raise OSError("move refused (test)")
        pdfs._move = refuse
        try:
            pdfs.file_waiting(W3, ["m-2019-mu"])
            raised = ""
        except OSError as exc:
            raised = str(exc)
        finally:
            pdfs._move = real
        check(raised == "move refused (test)" and not (THREE / "raw" / "originals" / "m-2019-mu.pdf").exists()
              and (inbox3 / "m-2019-mu.pdf").read_bytes() == MU_SCAN and not (papers3 / "m-2019-mu.pdf").exists(),
              f"test_scan_failed_move_leaves_no_original: a failed move of the OCR'd copy removes the original it wrote to "
              f"raw/originals, so a rerun is not refused ({raised!r})")

    test_scan_figures_placed()
    test_scan_files_without_tesseract()
    test_scan_failed_move_leaves_no_original()
    mu_fresh()
    (inbox3 / "m-2019-mu.pdf").unlink()
    shutil.move(str(held_mu / "m-2019-mu.pdf"), str(papers3 / "m-2019-mu.pdf"))
    shutil.move(str(held_mu / "assets"), str(THREE / "raw" / "assets" / "m-2019-mu"))
else:
    print("  skipped: Poppler (pdftotext, pdfimages, pdftoppm) is not installed, so filing was not tried")

print("\n== 8. PDFs dropped in raw/inbox under a name of their own")
check(pdfs.legend_pages([pdfs._plain_page("Fig. 2 Multidimensional behavior predicts neural activity. (A) Frames")],
                        {"slug": "fig2", "title": "Multi-dimensional behavior predicts neural activity.", "caption": ""}) == [0]
      and pdfs.legend_pages([pdfs._plain_page("Figure 2. Multi-dimensional behavior predicts neural activity.")],
                            {"slug": "fig2", "title": "Multidimensional behavior predicts neural activity", "caption": ""}) == [0],
      "a legend is found however the XML and the PDF hyphenate a title word (Stringer 2019's Figure 2)")
if POPPLER and pdfs.poppler("pdftoppm") and pdfs.poppler("pdfimages"):
    drops = {"download (1).pdf": make_pdf("Rho et al. 2023", "DOI: 10.2000/rho.6"),
             "Qoppa SM.pdf": make_pdf("Supplementary Materials for", "The q-2022-qoppa paper", "Figures S1 to S2"),
             "nobody.pdf": make_pdf("Somebody 2020", "doi:10.9999/nobody"),
             "Kappa again.pdf": make_pdf("Kappa et al.", "https://doi.org/10.2000/kappa.1"),
             "page.pdf": b"<!doctype html><html><body>Sign in</body></html>"}
    for name, data in drops.items():
        (inbox3 / name).write_bytes(data)
    (inbox3 / "notes.txt").write_text("a note", encoding="utf-8")
    listing = pdfs.needs(W3)
    rho = next(p for p in listing["items"] if p["citekey"] == "r-2023-rho")
    why = {u["file"]: u["why"] for u in listing["inbox_unmatched"]}
    check(rho["status"] == "waiting" and rho["waiting_file"] == "download (1).pdf" and rho["identified"] == "the DOI it gives, 10.2000/rho.6",
          "a paper's PDF under a name of its own (a browser's download) waits for the paper, known by the DOI it gives")
    check(any(o["file"] == "Qoppa SM.pdf" and o["kind"] == "supplement" and o["identified"] == "the paper's title on its first page"
              for o in listing["others_waiting"]), "a supplement under a name of its own is known by its paper's title")
    check(sorted(why) == ["Kappa again.pdf", "nobody.pdf", "page.pdf"] and "10.9999/nobody" in why["nobody.pdf"]
          and "already" in why["Kappa again.pdf"] and "web page" in why["page.pdf"] and listing["inbox_other"] == ["notes.txt"],
          f"PDFs for no paper, or for one already filed, are listed with why; other files apart: {why}")
    done8 = pdfs.file_waiting(W3)
    filed8 = {(r["citekey"], r["kind"]): r for r in done8["filed"]}
    check((THREE / "raw" / "papers" / "r-2023-rho.pdf").read_bytes() == drops["download (1).pdf"] and not (inbox3 / "download (1).pdf").exists()
          and filed8[("r-2023-rho", "article")]["identified"] == "the DOI it gives, 10.2000/rho.6"
          and (THREE / "raw" / "papers" / "q-2022-qoppa-supp-1.pdf").read_bytes() == drops["Qoppa SM.pdf"]
          and "| [[r-2023-rho]]" not in CHECKLIST.read_bytes().decode("utf-8"),
          "File moves them to their paper's names in raw/papers, and the paper leaves the checklist")
    check(all((inbox3 / n).exists() for n in ("nobody.pdf", "page.pdf", "Kappa again.pdf", "notes.txt"))
          and "is there already" in next(r["why"] for r in done8["not_filed"] if r["inbox"] == "raw/inbox/Kappa again.pdf"),
          "what is for no paper stays in raw/inbox, and so does a second copy of a filed PDF")
    report8 = json.loads(Path(done8["report"]).read_text(encoding="utf-8"))
    r8 = next(r for r in report8["filed"] if r["citekey"] == "r-2023-rho")
    check(r8["identified_by"] == "the DOI it gives, 10.2000/rho.6" and r8["from"] == "raw/inbox/download (1).pdf",
          "the run's report says which file it was and how it was known")
else:
    print("  skipped: Poppler is not installed, so PDFs under names of their own were not tried")

print("\n== 9. The Library's Missing PDFs filter, and PDFs that file themselves as they land")
FOUR = wiki_folder("four")
source(FOUR, "s-2024-sigma", "10.3000/sigma.1", "none", openalex="W41")
source(FOUR, "t-2024-tau", "10.3000/tau.2", "none")  # no OpenAlex id on the page: known by its DOI
source(FOUR, "u-2024-upsilon", "10.3000/upsilon.3", "none", openalex="https://openalex.org/W43")
source(FOUR, "v-2024-phi", "10.3000/phi.4", "images", openalex="W44")
source(FOUR, "x-2024-omega", "10.3000/omega.6", "none", openalex="W46")
source(FOUR, "y-2024-psi", "10.3000/psi.7", "none", openalex="W47")
(FOUR / "raw" / "papers" / "v-2024-phi.pdf").write_bytes(make_pdf("Phi et al.", "doi:10.3000/phi.4"))
(FOUR / "wiki" / "concepts" / "topic.md").write_text("# Topic\n[[u-2024-upsilon]] and [[u-2024-upsilon]]; [[s-2024-sigma]].\n", encoding="utf-8")
LOG4 = FOUR / "log.md"
LOG4.write_text("# Log\n\n## [2026-01-01] setup | start\n- made\n", encoding="utf-8")
W4 = config.load(config.find(str(FOUR)))
db = sqlite3.connect(W4.db_path)
db.executescript(CANDIDATES_DDL)
db.executemany("INSERT INTO candidates (openalex, doi, title, year, cited_by, decision, duplicate_of, citekey) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
    ("W41", "10.3000/sigma.1", "Sigma", 2024, 5, "include", None, None),
    ("W42", "10.3000/TAU.2", "Tau", 2024, 50, "include", None, None),
    ("W43", "10.3000/upsilon.3", "Upsilon", 2024, 1, "include", None, None),
    ("W44", "10.3000/phi.4", "Phi", 2024, 9, "include", None, "v-2024-phi"),
    ("W45", "10.3000/chi.5", "Chi, not read", 2024, 99, "include", None, None),
    ("W46", "10.3000/omega.6", "Omega", 2024, 2, "include", None, None),
    ("W47", "10.3000/psi.7", "Psi", 2024, 3, "include", None, None)])
db.commit()
db.close()
from litwik.works import Works  # noqa: E402

lib = Works(W4)
read = lib.listing(ingested=True)
check(read["total"] == 6 and {w["citekey"] for w in read["items"]} == {"s-2024-sigma", "t-2024-tau", "u-2024-upsilon", "v-2024-phi", "x-2024-omega", "y-2024-psi"}
      and lib.counts()["ingested"] == 6 and lib.listing(ingested=False)["total"] == 1,
      "the Library knows a work is read from its source page (by OpenAlex id, or by DOI), not only from the database's record of it")
miss = lib.listing(pdf="missing")
check([w["citekey"] for w in miss["items"]][:2] == ["u-2024-upsilon", "s-2024-sigma"] and miss["total"] == 5 and miss["ranked_by"] == "use"
      and all(w["pdf"]["links"].get("doi", "").startswith("https://doi.org/10.3000/") for w in miss["items"])
      and miss["items"][0]["pdf"] | {"links": 0} == {"rank": 1, "figures": "none", "links": 0, "note": "", "citations": 2, "cited_on": 1},
      "Missing PDFs keeps the papers read in full text without their PDF, the ones the topic pages cite most first, each with its links")
check([w["citekey"] for w in lib.listing(pdf="missing", sort="cited")["items"]][0] == "t-2024-tau"
      and lib.listing(pdf="missing", contains="sigma")["total"] == 1 and all("pdf" not in w for w in lib.listing()["items"]),
      "the filter combines with the others and with another order; without it a work carries no PDF links")
info = pdfs.needs(W4)["extension"]
check(info == {"id": pdfs.EXTENSION_ID, "url": pdfs.EXTENSION_URL} and pdfs.EXTENSION_URL.startswith("https://")
      and not (Path(pdfs.__file__).resolve().parents[2] / "extension").exists() and call("/api/extension.zip")[0] == 404,
      "the list gives the app the extension's page; litwik carries no copy of the extension, and the service hands none out")
status, plain = call("/api/wikis/one/pdfs")
check(status == 200 and plain["filing"] == {"on": False}, "an app made without the watcher (a test's, another program's) files nothing by itself and says so")

if POPPLER:
    inbox4, papers4 = FOUR / "raw" / "inbox", FOUR / "raw" / "papers"
    today = time.strftime("%Y-%m-%d")
    watch = pdfs.Watcher({"four": W4}, every=0.2)
    (inbox4 / "s-2024-sigma.pdf").write_bytes(make_pdf("Sigma et al.", "doi:10.3000/sigma.1"))
    first = watch.look("four")
    check(first is None and (inbox4 / "s-2024-sigma.pdf").exists(), "a PDF first seen in the inbox is left for one more look: it may still be arriving")
    second = watch.look("four")
    log4 = LOG4.read_text(encoding="utf-8")
    check(second is not None and [r["citekey"] for r in second["filed"]] == ["s-2024-sigma"] and (papers4 / "s-2024-sigma.pdf").is_file()
          and not (inbox4 / "s-2024-sigma.pdf").exists(), "at the next look, unchanged, it is filed: nobody asked")
    check(log4.count("## [") == 2 and f"## [{today}] ingest | {pdfs.AUTO_TITLE}" in log4 and "- [[s-2024-sigma]]" in log4 and "Report: `file-" in log4
          and "Process inbox, step 2" in log4, "the filing is logged, with its report, under an entry for the day's arrivals")
    (inbox4 / "download.pdf").write_bytes(make_pdf("Tau et al.", "doi:10.3000/tau.2"))
    watch.look("four")
    third = watch.look("four")
    log4 = LOG4.read_text(encoding="utf-8")
    check(third is not None and [r["citekey"] for r in third["filed"]] == ["t-2024-tau"] and (papers4 / "t-2024-tau.pdf").is_file()
          and log4.count("## [") == 2 and log4.count(pdfs.AUTO_TITLE) == 1 and "- [[t-2024-tau]]" in log4 and log4.count("Filed by the litwik service") == 1,
          "a PDF under a browser's own name is filed too, and the same day's second filing adds a line to that entry, not an entry")
    (inbox4 / "stranger.pdf").write_bytes(make_pdf("Nobody 2020", "doi:10.9999/nobody"))
    watch.look("four")
    tried = watch.look("four")
    reports = sorted(p.name for p in (W4.kb_dir / "pdfs").glob("file-*.json"))
    again = [watch.look("four") for _ in range(3)]
    state = watch.status("four")
    check(tried is not None and not tried["filed"] and again == [None, None, None] and (inbox4 / "stranger.pdf").exists()
          and sorted(p.name for p in (W4.kb_dir / "pdfs").glob("file-*.json")) == reports and len(reports) == 2 and LOG4.read_text(encoding="utf-8") == log4,
          "a PDF for no paper stays in the inbox; it is tried once, not at every look, and leaves no report or log line")
    check(state["on"] and not state["elsewhere"] and [r["citekey"] for r in state["recent"]] == ["t-2024-tau", "s-2024-sigma"]
          and [u["file"] for u in pdfs.needs(W4)["inbox_unmatched"]] == ["stranger.pdf"],
          "the app can show what was filed lately, newest first, and what lies in the inbox for no paper")
    other = pdfs.Watcher({"four": W4})
    check(other.look("four") is None and other.status("four") == other.status("four") | {"on": False, "elsewhere": True},
          "a second service on the same wiki stands by: only one files an inbox")
    with LOG4.open("a", encoding="utf-8") as f:
        f.write(f"\n## [{today}] query | something else\n- asked\n")
    (inbox4 / "u-2024-upsilon.pdf").write_bytes(make_pdf("Upsilon et al.", "doi:10.3000/upsilon.3"))
    at_once = watch.look("four", whole=True)
    log4 = LOG4.read_text(encoding="utf-8")
    check(at_once is not None and [r["citekey"] for r in at_once["filed"]] == ["u-2024-upsilon"] and log4.count(pdfs.AUTO_TITLE) == 2,
          "a PDF the service wrote itself is filed at the first look; once something else was logged, the filing starts a new entry")
    left = Works(W4).listing(pdf="missing")
    check({w["citekey"] for w in left["items"]} == {"x-2024-omega", "y-2024-psi"}, "the papers whose PDFs arrived have left the Missing PDFs list")
    watch.every = 0.2
    watch.start()
    (inbox4 / "x-2024-omega.pdf").write_bytes(make_pdf("Omega et al.", "doi:10.3000/omega.6"))
    deadline = time.time() + 20
    while time.time() < deadline and not (papers4 / "x-2024-omega.pdf").is_file():
        time.sleep(0.2)
    check((papers4 / "x-2024-omega.pdf").is_file(), "started, the watcher looks by itself every few seconds and files what has landed")
    watch.every = 600
    time.sleep(0.6)  # (the thread is now in its long wait)
    (inbox4 / "y-2024-psi.pdf").write_bytes(make_pdf("Psi et al.", "doi:10.3000/psi.7"))
    watch.nudge(["four"])
    deadline = time.time() + 20
    while time.time() < deadline and not (papers4 / "y-2024-psi.pdf").is_file():
        time.sleep(0.2)
    check((papers4 / "y-2024-psi.pdf").is_file(), "told that the service has just saved a PDF, it files it at once, without waiting for its next look")
    watch.stop()
    check(other.look("four") is None and other.status("four")["on"] and not other.status("four")["elsewhere"],
          "when the first watcher stops, the one standing by takes over")
    other.stop()
else:
    print("  skipped: Poppler is not installed, so filing by itself was not tried")

print("\n== 10. A paper the wiki has not read: its PDF goes to the search")
doi_name = pdfs.work_file_name("DOI:10.1101/2025.11.15.688660")
check(doi_name == "DOI%3A10.1101%2F2025.11.15.688660.pdf" and pdfs.work_of_file(Path(doi_name)) == "DOI:10.1101/2025.11.15.688660",
      "test_doi_id_name: a DOI record ID is percent-encoded into one file name, and decodes back to itself")
half = T / "half"
half.mkdir()
seen_at_link: list[list[str]] = []
real_link = os.link


def watching_link(src, dst):
    seen_at_link.append(sorted(p.name for p in half.iterdir()))
    return real_link(src, dst)


os.link = watching_link
try:
    half_why = pdfs._write_new(half / "S9.pdf", b"%PDF-1.4 whole\n%%EOF\n")
finally:
    os.link = real_link
check(half_why == "" and len(seen_at_link) == 1 and ".S9.pdf.part" in seen_at_link[0] and "S9.pdf" not in seen_at_link[0]
      and (half / "S9.pdf").read_bytes() == b"%PDF-1.4 whole\n%%EOF\n" and not any(p.name.endswith(".part") for p in half.iterdir()),
      "test_no_half_pdf: an inbox PDF is written under a hidden .part name and shows under its own name only when complete")
(half / ".S8.pdf.part").write_bytes(b"cut off")
stale_why = pdfs._write_new(half / "S8.pdf", b"%PDF-1.4 whole\n%%EOF\n")
check(stale_why.startswith("could not write S8.pdf:") and ".S8.pdf.part" in stale_why and not (half / "S8.pdf").exists()
      and (half / ".S8.pdf.part").read_bytes() == b"cut off",
      "test_no_half_pdf: a .part file left by another write is reported, never called 'exists', and is left as it is")
old_part = half / ".S7.pdf.part"
old_part.write_bytes(b"cut off long ago")
os.utime(old_part, (time.time() - pdfs.STALE_PART_S - 60,) * 2)
old_why = pdfs._write_new(half / "S7.pdf", b"%PDF-1.4 whole\n%%EOF\n")
check(old_why == "" and (half / "S7.pdf").read_bytes() == b"%PDF-1.4 whole\n%%EOF\n" and not old_part.exists(),
      "test_stale_part_cleared: a .part file older than STALE_PART_S with no target is removed and the write goes through")
listed = T / "listed" / "raw" / "inbox"
listed.mkdir(parents=True)
(listed / ".x.pdf.part").write_bytes(b"%PDF-1.4 half")
(listed / "y.pdf").write_bytes(b"%PDF-1.4 whole\n%%EOF\n")
check(pdfs._names(listed) == {"y.pdf"}, "test_part_not_listed: a .part file being written is never listed in raw/inbox")
import contextlib  # noqa: E402
import io  # noqa: E402

import paperpdf  # noqa: E402  (a paper as a PDF, made here)

from litwik import ahead, jobs as jobs_mod  # noqa: E402  (LITWIK_WIKI names wiki one)

db = sqlite3.connect(W1.db_path)
db.execute(ahead.DDL)
db.executemany("INSERT INTO candidates (openalex, doi, title, year, first_author, type, decision, duplicate_of, dup_relation) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
    ("S1", "10.7000/scope.1", "A study the wiki has not read at all", 2021, "Sam Scope", "article", "include", None, None),
    ("S2", "10.1101/2021.02.02.222222", "A study the wiki has not read at all", 2021, "Sam Scope", "preprint", "include", "S1", "preprint"),
    ("S3", "10.7000/scope.1.abstract", "A study, as a poster", 2020, "Sam Scope", "article", "include", "S1", "conference-abstract"),
    ("S4", "10.7000/excluded.4", "A study out of scope", 2021, "Out O", "article", "exclude", None, None),
    ("S5", "10.7000/stored.5", "A study whose text the search has", 2020, "Kept K", "article", "include", None, None),
    ("S6", "10.7000/scope.6", "A second study nobody has read so far", 2022, "Tess Two", "article", "include", None, None),
    ("S7", "10.7000/scope.7", "A third study with a preprint of its own", 2023, "Una Three", "article", "include", None, None),
    ("S8", "10.1101/2023.03.03.333333", "A third study with a preprint of its own", 2023, "Una Three", "preprint", "include", "S7", "preprint")])
db.execute("INSERT INTO ahead (openalex, citekey, state) VALUES ('S5', 'kept-2020-study-whose', 'indexed')")
db.commit()
db.close()
scope1 = pdfs.match(WIKIS, "https://doi.org/10.7000/SCOPE.1", scope=True)["scope"]
check(len(scope1) == 1 and {k: scope1[0][k] for k in ("wiki", "openalex", "doi", "cite", "relation", "version", "status")} ==
      {"wiki": "one", "openalex": "S1", "doi": "10.7000/scope.1", "cite": "Scope 2021", "relation": "", "version": "published", "status": "wanted"}
      and "dois" not in scope1[0] and pdfs.match(WIKIS, "10.7000/scope.1")["scope"] == [],
      "a DOI that is no page's but is a work in scope is found as such, and its PDF is wanted; only when asked for")
pre = pdfs.match(WIKIS, "10.1101/2021.02.02.222222", scope=True)["scope"]
check(pre[0]["openalex"] == "S1" and pre[0]["relation"] == "preprint" and pre[0]["version"] == "preprint" and pre[0]["status"] == "wanted"
      and pre[0]["wanted_link"] == "https://doi.org/10.7000/scope.1",
      "the work's preprint is named as that, with where the published paper is: its PDF is taken, as the preprint")
other = pdfs.match(WIKIS, "10.7000/scope.1.abstract", scope=True)["scope"]
stored = pdfs.match(WIKIS, "10.7000/stored.5", scope=True)["scope"]
check(other[0]["status"] == "other" and stored[0]["status"] == "stored" and stored[0]["stored_as"] == "kept-2020-study-whose"
      and pdfs.match(WIKIS, "10.7000/excluded.4", scope=True)["scope"] == []
      and pdfs.match(WIKIS, "10.1000/alpha.1", scope=True)["scope"] == [] and pdfs.match(WIKIS, "10.1101/2009.01.01.111", scope=True)["scope"] == [],
      "a conference abstract is not the work's text, a work whose text is in the store wants nothing, and a work out of scope or a "
      "paper of the wiki is not listed")
status, found = call("/api/pdfs/match?doi=10.7000/scope.1")
check(status == 200 and found["matches"] == [] and found["scope"][0]["openalex"] == "S1" and found["scope"][0]["wiki_title"] == "Wiki one",
      "the match route tells the extension so")
if POPPLER:
    S1 = paperpdf.article(doi="10.7000/scope.1", title="A study the wiki has not read at all")
    waiting_before = sorted(q.name for q in (ONE / "raw" / "inbox").iterdir())
    status, got = call("/api/pdfs/inbox?doi=10.7000/scope.1&source=https://journal.example.com/doi/pdf/10.7000/scope.1?token=secret", S1)
    held = W1.fulltext_dir / "inbox" / "S1.pdf"
    check(status == 200 and got["kind"] == "ahead" and got["doi"] == "10.7000/scope.1" and got["saved"][0] | {"bytes": 0} ==
          {"wiki": "one", "citekey": "", "cite": "Scope 2021", "title": "A study the wiki has not read at all", "kind": "ahead",
           "path": "the search's inbox", "bytes": 0, "pages": 3, "version": "published"}
          and held.read_bytes() == S1 and sorted(q.name for q in (ONE / "raw" / "inbox").iterdir()) == waiting_before,
          "its PDF is kept for the search, beside the database, and nothing is put in raw/inbox")
    logged = [json.loads(line) for line in (W1.kb_dir / "pdf-inbox.jsonl").read_text(encoding="utf-8").splitlines()][-1]
    check(logged["kind"] == "ahead" and logged["work"] == "S1" and logged["file"] == "fulltext/inbox/S1.pdf" and logged["source"] == "journal.example.com"
          and "secret" not in json.dumps(logged),
          "the save is logged with the host it came from, never the address")
    status, again = call("/api/pdfs/inbox?doi=10.7000/scope.1", S1)
    check(status == 409 and "already waiting for the search" in again["error"]
          and pdfs.match(WIKIS, "10.7000/scope.1", scope=True)["scope"][0]["status"] == "waiting"
          and call("/api/wikis/one/pdfs")[1]["for_search"] == 1,
          "a second save of it is refused; the work is then waiting, and the app's list counts it")
    wrong = paperpdf.article(doi="10.5555/another.paper", title="Another paper altogether")
    status, bad = call("/api/pdfs/inbox?doi=10.7000/scope.6", wrong)
    check(status == 409 and "not a DOI of this work" in bad["error"] and not (W1.fulltext_dir / "inbox" / "S6.pdf").exists(),
          "a PDF that names another paper's DOI is not kept for this work")
    status, no_doi = call("/api/pdfs/inbox", paperpdf.article(doi="10.7000/scope.6", title="A second study nobody has read so far"))
    check(status == 200 and no_doi["matched_by"] == "the DOI printed in the PDF" and (W1.fulltext_dir / "inbox" / "S6.pdf").is_file(),
          "from a tab that shows the PDF itself, the DOI the PDF prints names the work")
    status, sup = call("/api/pdfs/inbox?doi=10.7000/scope.7", make_pdf("Supplementary Materials for", "A third study", "doi:10.7000/scope.7"))
    status2, abstract = call("/api/pdfs/inbox?doi=10.7000/scope.1.abstract", S1)
    status3, have = call("/api/pdfs/inbox?doi=10.7000/stored.5", paperpdf.article(doi="10.7000/stored.5", title="A study whose text the search has"))
    check((status, status2, status3) == (409, 409, 409) and "supplement" in sup["error"] and "not its text" in abstract["error"]
          and "in the search already, as kept-2020-study-whose" in have["error"],
          "a supplement, a conference abstract's page and a work whose text the search has are each refused, with the reason")
    status, prep = call("/api/pdfs/inbox?doi=10.1101/2023.03.03.333333",
                        paperpdf.article(doi="10.1101/2023.03.03.333333", title="A third study with a preprint of its own"))
    check(status == 200 and prep["saved"][0]["version"] == "preprint" and "kept for the search as the preprint" in prep["warnings"][0]
          and "https://doi.org/10.7000/scope.7" in prep["warnings"][0],
          "a preprint's PDF is kept as the preprint, and the answer says where the published paper is")
    status, _ = call("/api/pdfs/inbox?doi=10.7000/scope.1", S1, {"Origin": pdfs.EXTENSION_ORIGIN})
    check(status == 409 and call("/api/pdfs/match?doi=10.7000/scope.1", headers={"Origin": pdfs.EXTENSION_ORIGIN})[0] == 200,
          "the extension's origin reaches both routes for such a paper as for one of the wiki")

    # The same paper in two wikis under each wiki's own record ID (an OpenAlex ID in one, a PMID in the other).
    db = sqlite3.connect(W1.db_path)
    db.execute("INSERT INTO candidates (openalex, doi, title, year, first_author, type, decision) VALUES "
               "('S9', '10.7000/scope.9', 'A study two wikis keep under two record IDs', 2019, 'Ida Twice', 'article', 'include')")
    db.commit()
    db.close()
    db = sqlite3.connect(W2.db_path)
    db.executescript(CANDIDATES_DDL)
    db.execute(ahead.DDL)
    db.execute("INSERT INTO candidates (openalex, doi, title, year, first_author, type, decision) VALUES "
               "('PMID:9', '10.7000/scope.9', 'A study two wikis keep under two record IDs', 2019, 'Ida Twice', 'article', 'include')")
    db.commit()
    db.close()
    S9 = paperpdf.article(doi="10.7000/scope.9", title="A study two wikis keep under two record IDs")
    status, twice = call("/api/pdfs/inbox?doi=10.7000/scope.9", S9)
    in_one, in_two = W1.fulltext_dir / "inbox" / "S9.pdf", W2.fulltext_dir / "inbox" / "PMID%3A9.pdf"
    check(status == 200 and sorted(x["wiki"] for x in twice["saved"]) == ["one", "two"]
          and in_one.read_bytes() == S9 and in_two.read_bytes() == S9,
          "one paper that two wikis keep under different record IDs (an OpenAlex ID, a PMID) is one paper: each wiki keeps its PDF")
    check(in_two.is_file() and not (W2.fulltext_dir / "inbox" / "PMID:9.pdf").exists() and pdfs.staged(W2) == ["PMID:9"],
          "test_pmid_staged_name: a PMID's PDF waits as PMID%3A9.pdf (a name Windows accepts), never PMID:9.pdf, and is staged for PMID:9")
    status, both = call("/api/pdfs/inbox", make_pdf("Commentary", "On doi:10.7000/scope.9 and doi:10.7000/scope.6"))
    check(status == 409 and "several DOIs" in both["error"] and "10.7000/scope.6" in both["error"],
          "a first page that gives the DOIs of two different papers still names neither")
    in_one.unlink()
    in_two.unlink()

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = ahead.cmd_add([], "", True)
    conn = sqlite3.connect(W1.db_path)
    conn.row_factory = sqlite3.Row
    rows = {r["openalex"]: dict(r) for r in conn.execute("SELECT * FROM ahead WHERE openalex IN ('S1', 'S6', 'S7')")}
    check(code == 0 and "3 taken in" in out.getvalue() and pdfs.staged(W1) == []
          and all(rows[k]["state"] == "fetched" and rows[k]["note"] == "a PDF saved with the browser extension" for k in rows)
          and (W1.fulltext_dir / rows["S1"]["file"]).read_bytes() == S1 and rows["S1"]["citekey"].startswith("scope-2021-"),
          "`litwik ahead add --staged` takes what waits into the store, each under a name reserved for its work")
    conn.execute("INSERT INTO candidates (openalex, doi, title, year, first_author, type, decision) VALUES "
                 "('PMID:10', '10.7000/scope.10', 'A study the wiki keeps under its PMID', 2020, 'Pim Med', 'article', 'include')")
    conn.commit()
    S10 = paperpdf.article(doi="10.7000/scope.10", title="A study the wiki keeps under its PMID")
    waiting10 = W1.fulltext_dir / "inbox" / "PMID%3A10.pdf"
    waiting10.write_bytes(S10)
    taken10 = ahead.take_staged(conn)
    row10 = conn.execute("SELECT state FROM ahead WHERE openalex = 'PMID:10'").fetchone()
    check(taken10 == {"taken in": 1} and row10 is not None and row10["state"] == "fetched" and not waiting10.exists(),
          "test_take_staged_decodes: a PDF waiting as PMID%3A10.pdf is taken in for the work PMID:10")
    check(rows["S7"]["version"] == "preprint" and rows["S7"]["file"].endswith("-preprint.pdf") and rows["S7"]["doi"] == "10.1101/2023.03.03.333333"
          and rows["S1"]["version"] == "published",
          "a PDF that goes by the preprint's DOI is the work's preprint, whatever its kept record is")
    stray = W1.fulltext_dir / "inbox" / "S4.pdf"  # (a work that left scope after its PDF was handed over)
    stray.write_bytes(S1)
    with contextlib.redirect_stdout(io.StringIO()):
        ahead.cmd_add([], "", True)
    check(not stray.exists() and stray.with_name("S4.pdf.refused").is_file() and conn.execute("SELECT count(*) FROM ahead WHERE openalex = 'S4'").fetchone()[0] == 0
          and pdfs.match(WIKIS, "10.7000/scope.1", scope=True)["scope"][0]["status"] == "stored",
          "a waiting PDF whose work has left scope is set aside, not taken in; a work taken in wants nothing more")
    first_refused = stray.with_name("S4.pdf.refused")
    first_refused.write_bytes(b"first")
    stray.write_bytes(b"second")
    refused_again = ahead.take_staged(conn)
    check(refused_again == {"not for a work the search is waiting for": 1} and not stray.exists()
          and first_refused.read_bytes() == b"first" and stray.with_name("S4.pdf.2.refused").read_bytes() == b"second",
          "test_refused_kept: a second refusal of S4.pdf is set aside as S4.pdf.2.refused; the first S4.pdf.refused is kept")
    conn.execute("INSERT INTO candidates (openalex, doi, title, year, first_author, type, decision) VALUES "
                 "('S11', '10.7000/scope.11', 'A study that came as a scan', 2018, 'Ima Scan', 'article', 'include')")
    conn.commit()
    conn.close()

    def image_only_pdf() -> bytes:
        """One page of grey bars saved by Pillow as a PDF: an image, no text layer (a scan)."""
        from PIL import Image, ImageDraw
        page = Image.new("L", (850, 1100), 255)
        draw = ImageDraw.Draw(page)
        for y in range(100, 1000, 40):
            draw.rectangle((80, y, 770, y + 14), fill=60)
        out = io.BytesIO()
        page.save(out, format="PDF", resolution=100)
        return out.getvalue()

    SCAN = image_only_pdf()
    held11 = W1.fulltext_dir / "inbox" / "S11.pdf"

    def test_scan_handed_over() -> None:
        status, got = call("/api/pdfs/inbox?doi=10.7000/scope.11", SCAN)
        check(status == 200 and held11.is_file() and held11.read_bytes() == SCAN and any("OCR" in w for w in got.get("warnings", [])),
              f"test_scan_handed_over: a scan sent with its work's DOI waits in wiki one's inbox, with a warning about OCR ({status}, {got})")
        held11.unlink(missing_ok=True)
        real = pdfs.pdf_read
        pdfs.pdf_read = lambda data: {"readable": True, "pages": None, "own": [], "dois": [], "page1": "", "head": "",
                                      "why": "Poppler failed: x"}
        try:
            status, got = call("/api/pdfs/inbox?doi=10.7000/scope.11", SCAN)
        finally:
            pdfs.pdf_read = real
        check(status == 409 and not held11.exists(),
              f"test_scan_handed_over: a PDF Poppler failed to read is not taken for a scan, and is refused ({status}, {got})")

    def test_scan_without_doi_refused() -> None:
        status, got = call("/api/pdfs/inbox", SCAN)
        check(status == 404 and not held11.exists(),
              f"test_scan_without_doi_refused: a scan sent with no DOI is refused ({status}, {got})")

    test_scan_handed_over()
    test_scan_without_doi_refused()

    class FakeJobs:
        """Stands in for the service's job runner: the first start finds another step running."""
        def __init__(self):
            self.calls: list[tuple] = []

        def start(self, name, wiki, step, options=None):
            self.calls.append((name, step))
            if len(self.calls) == 1:
                raise jobs_mod.JobError("a step is already running on this wiki", 409)
            return {"id": "j1", "step": step}

    (W1.fulltext_dir / "inbox" / "S6.pdf").write_bytes(S1)  # something waits again
    fake = FakeJobs()
    handed = service.HandedOver(WIKIS, fake, quiet=0.002)
    handed.came(["one", "two"])
    deadline = time.time() + 10
    while time.time() < deadline and len(fake.calls) < 2:
        time.sleep(0.05)
    time.sleep(0.5)
    check(fake.calls == [("one", "ahead-index"), ("one", "ahead-index")] and handed.started == [{"id": "j1", "step": "ahead-index"}],
          "after a quiet while the service starts the step that indexes what was handed over; while another step runs it waits and tries again; "
          "a wiki with nothing waiting is left alone")
    off = service.HandedOver(WIKIS, fake, quiet=0)
    off.came(["one"])
    time.sleep(0.3)
    handed.stop()
    check(len(fake.calls) == 2, "with the wait set to 0 the service starts nothing: the Build page and the weekly run index")
else:
    print("  skipped: Poppler is not installed, so no PDF could be checked")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
server.should_exit = True
time.sleep(0.5)
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

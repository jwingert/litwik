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
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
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
    fields = {"type": "source", "title": f"The {key} paper", "citekey": key, "authors": "[Alpha A, Beta B, Gamma C]",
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

from litwik import pdfs, service  # noqa: E402


def make_pdf(*lines: str, pages: int = 2) -> bytes:
    """A small valid PDF whose first page shows these lines."""
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    objects = {1: b"<< /Type /Catalog /Pages 2 0 R >>", 3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"}
    kids, n = [], 4
    for p in range(pages):
        text = lines if p == 0 else (f"Page {p + 1} of a test PDF",)
        data = ("BT /F1 11 Tf 72 720 Td 14 TL " + " ".join(f"({esc(t)}) Tj T*" for t in text) + " ET").encode("latin-1")
        objects[n] = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (n + 1)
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
      and "10.7554/elife.60153" in pdfs.doi_forms("10.7554/elife.60153.3"),
      "an address's tail, a bioRxiv version and an eLife version give way to the work's DOI")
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
                                      "pmc": "https://pmc.ncbi.nlm.nih.gov/articles/PMC111/", "pubmed": "https://pubmed.ncbi.nlm.nih.gov/111/"}
      and "open_access" not in pdfs.one(W1, "b-2011-beta")["links"] and by["e-2014-epsilon"]["doi"] == "10.1000/epsilon.5",
      "links: the publisher's page by DOI, an open-access copy (not PMC's, which is linked as PMC), PMC and PubMed")
check(by["f-2015-zeta"]["want"] == "f-2015-zeta-preprint.pdf" and by["g-2016-eta"]["want"] == "g-2016-eta.pdf"
      and "upgrade" in by["g-2016-eta"]["note"] and by["g-2016-eta"]["preprint_pdf"],
      "a page read from a preprint with no published version wants the preprint PDF; one kept as the published version wants that")
check(need["inbox_other"] == ["dropped by hand.pdf"] and pdfs.one(W1, "nope") is None and need["extension_id"] == pdfs.EXTENSION_ID,
      "other files in raw/inbox are listed apart; a page that does not exist is None")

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
      and pdfs.match(WIKIS, "10.5555/unknown") == {"doi": "10.5555/unknown", "matches": [], "related": []},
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
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/pdf"} | (headers or {}),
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

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
server.should_exit = True
time.sleep(0.5)
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

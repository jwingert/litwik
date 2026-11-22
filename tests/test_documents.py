"""Tests for the writer (documents.py, richdoc.py, docxwrite.py) through the service's routes.

Run:  litwik's Python, with LITWIK_WIKI naming the AC wiki:  python tests/test_documents.py

Documents are written in a temp folder. The AC knowledge base is only read: citations, figures and the sentence
check use its real papers. The lookup of bibliographic records by DOI is replaced by a stand-in, so nothing is
fetched. Export writes real .docx files, formats citations with the real Pandoc, and has the real Word open the
result when it is installed. Needs the GPU models (the check scores sentences with the reranker). Exit code 0
when every check passes.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
T = Path(tempfile.mkdtemp(prefix="litwik_documents_test_"))
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
from litwik import config, richdoc, service  # noqa: E402

AC = config.active()
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


KEY = "schneider-2014-corollary-discharge"
print("== 1. The document format, on its own")
SAMPLE = (f'<h1 data-id="b1">Results</h1>\n<p data-id="b2" style="text-align: justify; text-indent: 36pt">Movement <strong>suppresses</strong> '
          f'responses <span data-cite="{KEY}#p7;zhou-2014-scaling-down"></span>. <em>Second</em> sentence.</p>\n'
          '<ul><li><p data-id="b3">First item</p></li><li><p data-id="b4">Second item</p></li></ul>\n'
          '<figure data-id="b5" data-width="80"><img src="figures/a.png"><figcaption>The caption.</figcaption></figure>\n'
          '<table data-id="b6"><tbody><tr><th><p data-id="b7">Head</p></th></tr><tr><td><p data-id="b8">Cell</p></td></tr></tbody></table>\n')
root = richdoc.parse(SAMPLE)
check(richdoc.serialize(root) == SAMPLE, "reading a document and writing it back gives the same file")
check([(u["id"], u["kind"]) for u in richdoc.units(root)] == [("b1", "heading"), ("b2", "paragraph"), ("b3", "list item"), ("b4", "list item"),
                                                               ("b5", "caption"), ("b7", "cell"), ("b8", "cell")], "the blocks a reader sees, each with its id")
check(richdoc.citation_groups(root) == [[(KEY, "p7"), ("zhou-2014-scaling-down", None)]], "the citations, with the passage each rests on")
text = richdoc.to_markdown(root)
check(f"Movement **suppresses** responses [@{KEY}#p7; @zhou-2014-scaling-down]. *Second* sentence." in text and text.startswith("# Results\n")
      and "- First item\n- Second item" in text and "![The caption.](figures/a.png)" in text and "| Head |\n|---|\n| Cell |" in text,
      "the text an agent reads: Markdown with citations written out, no fonts or spacing")
two = richdoc.parse('<p data-id="b1">One</p><p data-id="b1">Copy</p><p>New</p>')
check(richdoc.ensure_ids(two) and len({n.attrs["data-id"] for n in two.find("p")}) == 3 and two.find("p")[0].attrs["data-id"] == "b1",
      "a block without an id, or with one already taken, gets a new one")
holder = richdoc.parse(f'<p>Movement <strong>strongly <em>and</em></strong> so <span data-cite="{KEY}"></span>.</p>').find("p")[0]
flat = richdoc.flatten(holder)
check([leaf if isinstance(leaf, str) else "cite" for leaf, _ in flat] == ["Movement ", "strongly ", "and", " so ", "cite", "."]
      and [len(marks) for _, marks in flat] == [0, 1, 2, 0, 0, 0], "inline content as leaves with the formatting around each")
again = richdoc.Node("p", {}, richdoc.rebuild(flat))
check(richdoc.serialize(again, inner=False) == richdoc.serialize(holder, inner=False), "and built up again unchanged")
check(richdoc.length_pt("1in") == 72 and round(richdoc.length_pt("2.54cm"), 1) == 72 and richdoc.length_pt("48px") == 36, "lengths in points")

with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    PORT = s.getsockname()[1]
BASE = f"http://127.0.0.1:{PORT}"
DOCS = "/api/wikis/ac/documents"
import uvicorn  # noqa: E402

app = service.create_app({"ac": AC}, PORT)
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
from litwik import documents  # noqa: E402

LOOKUPS: list[str] = []


def stand_in(doi: str):
    """What doi.org would answer: a full record for one DOI, nothing for the rest. The type is the registry's own
    name for a journal article, as doi.org gives it."""
    LOOKUPS.append(doi)
    if doi == "10.1038/nature13724":
        return {"type": documents.CSL_TYPE.get("journal-article"), "title": "A synaptic and circuit basis for corollary discharge in the auditory cortex",
                "author": [{"family": "Schneider", "given": "David M."}, {"family": "Nelson", "given": "Anders"},
                           {"family": "Mooney", "given": "Richard"}],
                "issued": {"date-parts": [[2014, 9, 11]]}, "container-title": "Nature", "volume": "513", "page": "189-194",
                "DOI": "10.1038/nature13724"}
    return None


documents.csl_by_doi = stand_in


def call(path: str, body: dict | None = None, method: str | None = None, raw: bool = False):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            payload, status, headers = r.read(), r.status, r.headers
    except urllib.error.HTTPError as exc:
        payload, status, headers = exc.read(), exc.code, exc.headers
    return status, (payload if raw else json.loads(payload or b"{}")), headers


deadline = time.time() + 60
while time.time() < deadline:
    try:
        call("/api/health")
        break
    except (urllib.error.URLError, ConnectionError):
        time.sleep(0.2)

print("\n== 2. Documents are folders")
status, listing, _ = call(DOCS)
check(status == 200 and listing["documents"] == [] and Path(listing["folder"]) == T / "documents", "an empty documents folder lists nothing")
status, doc, _ = call(DOCS, {"title": "Motor signals in auditory cortex: a review"})
D = f"{DOCS}/{doc['id']}"
folder = Path(doc["path"])
check(status == 200 and doc["id"] == "motor-signals-in-auditory-cortex-a-review" and 'data-style="title"' in doc["html"] and "Motor signals" in doc["html"]
      and all((folder / n).exists() for n in ("draft.html", "document.json", "refs.json", "figures", "context", "exports")),
      "a new document gets its folder, its draft with the title on it, its bibliography and subfolders")
check(doc["page"] == documents.PAGE and doc["can_export"]["docx"], "and the usual page: Letter, one-inch margins, 12-point Times, 1.5 lines")
check(call(DOCS, {"title": "Motor signals in auditory cortex: a review"})[1]["id"].endswith("-2"), "a second document of the same title gets its own folder")
check(call(f"{DOCS}/no-such-document")[0] == 404 and call(f"{DOCS}/..%2F..")[0] == 404, "an unknown or unsafe name is 404")

print("\n== 3. Citations and the bibliography")
status, cited, _ = call(f"{D}/cite", {"citekey": KEY})
check(status == 200 and cited["key"] == KEY and cited["label"] == "Schneider et al. 2014" and LOOKUPS == ["10.1038/nature13724"],
      "citing a paper of the corpus looks its record up by DOI once")
call(f"{D}/cite", {"citekey": KEY})
refs = json.loads((folder / "refs.json").read_text(encoding="utf-8"))
check(len(refs) == 1 and LOOKUPS == ["10.1038/nature13724"] and refs[0]["type"] == "article-journal", "citing it again adds nothing; the entry has the type a citation processor knows")
status, works, _ = call("/api/wikis/ac/works?ingested=0&limit=1")
other = works["items"][0]
status, cited2, _ = call(f"{D}/cite", {"work": other["id"]})
check(status == 200 and cited2["key"] and cited2["incomplete"], "a work in scope that is not ingested is cited from what the wiki holds, marked incomplete")
check(call(f"{D}/cite", {"citekey": "no-such-paper"})[0] == 404 and call(f"{D}/cite", {})[0] == 400, "an unknown paper, or nothing to cite, is refused")

print("\n== 4. Saving, and page setup")
status, hits, _ = call(f"/api/wikis/ac/search?q={urllib.request.quote('motor cortex inputs suppress auditory cortical responses during movement')}&k=3&paper={KEY}")
hit = next(h for h in hits["hits"] if h["kind"] != "figure")
sentence = re.split(r"(?<=[.!?])\s+", hit["text"].strip())[0]
pid = hit["pid"].split("#")[1]
BODY = (f'<p data-style="title" data-id="t1">Motor signals in auditory cortex</p>\n<h1 data-id="h1">Introduction</h1>\n'
        f'<p data-id="p1" style="text-align: justify; text-indent: 36pt">{sentence} <span data-cite="{KEY}#{pid}"></span></p>\n'
        f'<p data-id="p2" style="margin-left: 36pt; margin-right: 18pt; margin-top: 6pt; margin-bottom: 12pt; line-height: 2">The French revolution began in 1789 and '
        f'changed European politics for decades <span data-cite="{KEY}#{pid}"></span>. Locomotion and other movements reduce sound-evoked responses in mouse auditory cortex.</p>\n'
        '<p data-id="p3" style="margin-left: 36pt; text-indent: -36pt"><span style="font-family: Arial; font-size: 10pt; color: #c00000">Red Arial</span> with '
        '<span style="background-color: #ffff00">a highlight</span>, H<sub>2</sub>O, x<sup>2</sup>, <u>underlined</u>, <s>struck</s> and a '
        '<a href="https://example.org/page">link</a>.</p>\n'
        '<ol><li><p data-id="l1">First numbered</p><ul><li><p data-id="l2">Nested bullet</p></li></ul></li><li><p data-id="l3">Second numbered</p></li></ol>\n'
        '<div data-page-break="true"></div>\n'
        '<table data-id="tb"><tbody><tr><th><p data-id="c1">Study</p></th><th colspan="2"><p data-id="c2">Finding</p></th></tr>'
        '<tr><td><p data-id="c3">A</p></td><td><p data-id="c4">B</p></td><td><p data-id="c5">C</p></td></tr></tbody></table>\n')
status, saved, _ = call(D, {"html": BODY, "stamp": doc["stamp"]}, "PUT")
check(status == 200 and not saved["conflict"] and (folder / "draft.html").read_text(encoding="utf-8") == BODY, "the draft is saved as the editor wrote it")
status, stale, _ = call(D, {"html": "<p>overwrite</p>", "stamp": doc["stamp"]}, "PUT")
check(stale["conflict"] and stale["html"] == BODY, "a save from a stale copy is refused and the current text comes back")
page = {"size": "a4", "orientation": "landscape", "margins": {"top": 54, "right": 90, "bottom": 54, "left": 5000}, "font": "Arial", "font_size": 11,
        "line_spacing": 2, "space_after": 6, "unit": "cm", "junk": "ignored"}
status, set_page, _ = call(D, {"html": None, "stamp": None, "page": page, "style": "nature", "title": "Motor signals"}, "PUT")
got = set_page["page"]
check(status == 200 and got["size"] == "a4" and got["orientation"] == "landscape" and got["font"] == "Arial" and got["line_spacing"] == 2
      and got["margins"]["top"] == 54 and got["margins"]["left"] < 400 and "junk" not in got and set_page["stamp"] == saved["stamp"]
      and set_page["title"] == "Motor signals" and set_page["style"] == "nature",
      "page setup, title and citation style are saved without touching the draft; a margin wider than the page is cut back")
check(call(D, {"html": None, "style": "../../etc"}, "PUT")[0] == 400, "a citation style that is not a plain name is refused")
status, listing, _ = call(DOCS)
row = next(d for d in listing["documents"] if d["id"] == doc["id"])
check(row["title"] == "Motor signals" and row["citations"] == 2 and row["words"] > 40, "the list shows the title, the words and the citations")

print("\n== 5. An earlier Markdown draft")
old = T / "documents" / "an-older-draft"
old.mkdir()
(old / "draft.md").write_text(f"# An older draft\n\nMovement *suppresses* responses [@{KEY}#p7; @zhou-2014-scaling-down].\n\n- one\n- two\n", encoding="utf-8")
(old / "refs.json").write_text("[]\n", encoding="utf-8")
status, opened, _ = call(f"{DOCS}/an-older-draft")
check(status == 200 and "<em>suppresses</em>" in opened["html"] and f'data-cite="{KEY}#p7;zhou-2014-scaling-down"' in opened["html"]
      and "<li>" in opened["html"] and (old / "draft.md").is_file() and (old / "draft.html").is_file(),
      "is converted the first time it is opened, with its citations; the Markdown file is left where it was")
check(all(re.search(r'data-id="\w+"', part) for part in re.findall(r"<(?:h1|p)[^>]*>", opened["html"])), "and every block has its id")

print("\n== 6. Figures")
status, paper, _ = call(f"/api/wikis/ac/papers/{KEY}")
fig = next(f for f in paper["figures"] if f["has_image"])
status, added, _ = call(f"{D}/figures", {"figure": fig["id"]})
check(status == 200 and added["file"].startswith("figures/") and (folder / added["file"]).is_file() and "Schneider" in added["caption"],
      "a figure of a cited paper is copied into the document, with a caption naming its source")
PNG = base64.b64encode(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c4944415408d763f8ffff3f0005fe02fedccc59e70000000049454e44ae426082")).decode()
status, up, _ = call(f"{D}/figures", {"name": "my plot.png", "data": PNG})
check(status == 200 and up["file"] == "figures/my-plot.png" and call(f"{D}/file?path=figures/my-plot.png", raw=True)[0] == 200, "an uploaded image is stored under a safe name and served")
check(call(f"{D}/figures", {"name": "evil.exe", "data": PNG})[0] == 400 and call(f"{D}/file?path=../../wiki.toml", raw=True)[0] == 404,
      "a file that is not an image, or a path outside the document, is refused")
WITH_FIGURE = BODY + f'<figure data-id="f1" data-width="60"><img src="{added["file"]}"><figcaption>{added["caption"]}</figcaption></figure>\n'
status, saved, _ = call(D, {"html": WITH_FIGURE, "stamp": saved["stamp"]}, "PUT")

print("\n== 7. The sentence check")
status, report, _ = call(f"{D}/check", {})
by = {s["sentence"][:30]: s for s in report["sentences"]}
good, bad = by.get(sentence[:30]), by.get("The French revolution began in")
check(status == 200 and good and good["citations"][0]["relevance"] >= report["cutoff"] and not good["flags"],
      f"a sentence that says what its passage says passes (relevance {good['citations'][0]['relevance'] if good else '?'})")
check(bad and bad["flags"] and "does not clearly match" in bad["flags"][0], "a sentence its passage does not support is flagged")
free = next((s for s in report["sentences"] if s["sentence"].startswith("Locomotion and other movements")), None)
check(free and free["suggestion"] and free["suggestion"]["pid"], "an uncited sentence the corpus covers gets a passage it could cite")
check(not any(s["sentence"].startswith(("Motor signals", "Introduction", "Study")) for s in report["sentences"]), "titles, headings and table cells are not checked")

print("\n== 8. Export to Word")
status, exported, _ = call(f"{D}/export", {"format": "docx"})
path = Path(exported.get("path", ""))
ok = status == 200 and path.is_file()
check(ok, "export writes the .docx" + ("" if ok else f": {exported}"))
if ok:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        xml = z.read("word/document.xml").decode("utf-8")
        styles = z.read("word/styles.xml").decode("utf-8")
        rels = z.read("word/_rels/document.xml.rels").decode("utf-8")
    check('<w:pgSz w:w="16838" w:h="11906" w:orient="landscape"/>' in xml and 'w:top="1080"' in xml and 'w:right="1800"' in xml,
          "the page is A4 landscape with the margins set")
    check('w:ascii="Arial"' in styles and '<w:sz w:val="22"/>' in styles and 'w:line="480"' in styles and 'w:after="120"' in styles,
          "the body text is the document's font, size, line spacing and space after")
    check('<w:pStyle w:val="Title"/>' in xml and '<w:pStyle w:val="Heading1"/>' in xml and '<w:ind w:firstLine="720"/><w:jc w:val="both"/>' in xml,
          "styles, justification and the first-line indent are carried over")
    check('<w:spacing w:before="120" w:after="240" w:line="480" w:lineRule="auto"/><w:ind w:left="720" w:right="360"/>' in xml
          and '<w:ind w:left="720" w:hanging="720"/>' in xml, "indents, a hanging indent, space before and after, and line spacing too")
    check(all(x in xml for x in ('<w:color w:val="C00000"/><w:sz w:val="20"/>', 'w:fill="FFFF00"', '<w:vertAlign w:val="subscript"/>', '<w:vertAlign w:val="superscript"/>',
                                 '<w:u w:val="single"/>', "<w:strike/>", 'w:ascii="Arial"')), "fonts, sizes, colours, highlight, sub- and superscript, underline and strike")
    check("<w:hyperlink r:id=" in xml and 'Target="https://example.org/page" TargetMode="External"' in rels, "a link is a link")
    check(xml.count("<w:numPr>") == 3 and '<w:ilvl w:val="1"/>' in xml and '<w:br w:type="page"/>' in xml, "lists with their levels, and the page break")
    check("<w:tbl>" in xml and '<w:gridSpan w:val="2"/>' in xml and xml.count("<w:tc>") == 5, "the table, with its merged cell")
    check("<w:drawing>" in xml and any(n.startswith("word/media/image1") for n in names), "the picture is embedded")
    plain = re.sub(r"<[^>]+>", "", xml)
    check("data-cite" not in xml and f"#{pid}" not in plain and KEY not in plain, "no citation key or passage id reaches the page")
    check(plain.count("References") == 1 and "Nature" in plain and "Schneider" in plain, "the reference list is there")
    check("<w:vertAlign w:val=\"superscript\"/></w:rPr><w:t xml:space=\"preserve\">1" in xml or re.search(r"\b1\b", plain) is not None,
          "citations are formatted in the chosen style (Nature: numbers)")
    check("_lw_" not in xml, "a plain export carries no bookmarks")
call(D, {"html": None, "style": ""}, "PUT")
status, exported, _ = call(f"{D}/export", {"format": "docx"})
plain = re.sub(r"<[^>]+>", "", zipfile.ZipFile(exported["path"]).read("word/document.xml").decode("utf-8")) if status == 200 else ""
check("(Schneider et al. 2014)" in plain and "In Nature" not in plain, "with the default style, citations read (Schneider et al. 2014) and the journal is a journal")
if os.name == "nt" and any(Path(p, "Microsoft Office").is_dir() for p in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")) if p):
    status, pdf, _ = call(f"{D}/export", {"format": "pdf"})
    check(status == 200 and Path(pdf["path"]).is_file() and Path(pdf["path"]).read_bytes()[:4] == b"%PDF", "Word opens the file and makes the PDF")
else:
    print("  skipped: Microsoft Word was not found, so the PDF was not made")
check(call(f"{D}/export", {"format": "odt"})[0] == 400, "another format is refused")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
server.should_exit = True
time.sleep(0.5)
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

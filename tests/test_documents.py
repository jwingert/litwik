"""Tests for the writer (documents.py, richdoc.py, docxwrite.py) through the service's routes.

Covers the document format, page setup with header, footer and page numbers, footnotes, citations, figures, the
sentence check, edits block by block, versions, and export.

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
import subprocess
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
from litwik import config, richdoc, service, servicetoken  # noqa: E402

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
NOTED = (f'<p data-id="n0">A claim.<span data-footnote="true" data-id="fn1">A <em>note</em> citing <span data-cite="{KEY}#p7"></span>.</span> More text'
         '<span data-footnote="true">Second note.</span>.</p>\n<ul><li><p data-id="n3">An item<span data-footnote="true" data-id="fn3">Third.</span></p></li></ul>\n')
noted = richdoc.parse(NOTED)
check(richdoc.serialize(noted) == NOTED and len(richdoc.notes(noted)) == 3, "a footnote is kept where its number stands, with its own text, and written back unchanged")
check(richdoc.ensure_ids(noted) and richdoc.notes(noted)[0].attrs["data-id"] == "fn1" and re.fullmatch(r"b[0-9a-f]{8}", richdoc.notes(noted)[1].attrs["data-id"]),
      "a footnote without an id gets one")
check([(u["kind"], " ".join(richdoc.inline_text(u["node"]).split())) for u in richdoc.units(noted)]
      == [("paragraph", "A claim. More text."), ("footnote", f"A note citing [@{KEY}#p7]."), ("footnote", "Second note."), ("list item", "An item"), ("footnote", "Third.")],
      "each footnote is a unit of its own, after the block its number stands in, and is not part of that block's text")
check(richdoc.to_markdown(noted).startswith(f"A claim.^[A *note* citing [@{KEY}#p7].] More text^[Second note.].") and "- An item^[Third.]" in richdoc.to_markdown(noted),
      "the text an agent reads has each footnote in place, as ^[...]")
check(richdoc.plain_text(noted) == "A claim. More text.\nAn item" and "Second note." in richdoc.plain_text(noted, footnotes=True)
      and richdoc.citation_groups(noted) == [[(KEY, "p7")]], "a word count leaves footnotes out; a citation inside one counts as a citation")
leaves = richdoc.flatten(noted.find("p")[0])
check([leaf if isinstance(leaf, str) else "note" for leaf, _ in leaves] == ["A claim.", "note", " More text", "note", "."]
      and richdoc.serialize(richdoc.Node("p", {"data-id": "n0"}, richdoc.rebuild(leaves)), inner=False) == richdoc.serialize(noted.find("p")[0], inner=False),
      "in a block's inline content a footnote is one leaf, carried whole")
target = richdoc.parse("<p>First words, then more. And a last sentence.</p>").find("p")[0]
richdoc.insert_inline(target, "First words", richdoc.Node("span", {"data-footnote": "true"}, ["On the words."]))
richdoc.insert_inline(target, "", richdoc.Node("span", {"data-footnote": "true"}, ["At the end."]))
check(richdoc.serialize(target, inner=False) == '<p>First words,<span data-footnote="true">On the words.</span> then more. And a last sentence.'
      '<span data-footnote="true">At the end.</span></p>', "a footnote's number is put against the words named, after their comma, or after the closing full stop")
from litwik.documents import pandoc as find_pandoc  # noqa: E402

if find_pandoc():
    made = richdoc.parse(richdoc.from_markdown(f"A claim.^[A *note* with [@{KEY}].] More[^a].\n\n[^a]: Second note.\n", find_pandoc()))
    check([" ".join(richdoc.inline_text(n).split()) for n in richdoc.notes(made)] == [f"A note with [@{KEY}].", "Second note."] and len(made.children) == 1
          and richdoc.inline_text(made.children[0]) == "A claim. More." and all(n.attrs.get("data-id") for n in richdoc.notes(made)),
          "Markdown's footnotes (^[...] and [^a]) come in as footnotes where their numbers stand")
else:
    print("  skipped: Pandoc was not found, so footnotes from Markdown were not tried")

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
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json", "X-Litwik": "1", **servicetoken.header()})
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
        '<tr><td><p data-id="c3">A</p></td><td><p data-id="c4">B</p></td><td><p data-id="c5">C</p></td></tr></tbody></table>\n'
        '<table data-id="tb2"><tbody><tr><td rowspan="2" colwidth="120"><p data-id="d1">Tall</p></td><td colwidth="240"><p data-id="d2">Top</p></td></tr>'
        '<tr><td><p data-id="d3">Bottom</p></td></tr></tbody></table>\n')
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
WITH_FIGURE = (BODY + f'<figure data-id="f1" data-width="60" data-wrap="left"><img src="{added["file"]}"><figcaption>{added["caption"]}</figcaption></figure>\n'
               + f'<figure data-id="f2" data-width="50" data-align="right"><img src="{up["file"]}"><figcaption>My own plot.</figcaption></figure>\n')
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
check(not any("[" in s["sentence"] or "@" in s["sentence"] for s in report["sentences"]) and bad["sentence"].endswith("for decades."),
      "a checked sentence reads as on the page, with nothing left where its citation stood")
# the check of a part: what is selected in the editor, or the paragraph the cursor is in
starts = lambda r: [s["sentence"][:22] for s in r["sentences"]]  # noqa: E731
status, one, _ = call(f"{D}/check", {"blocks": ["p2"], "text": "Locomotion and other movements reduce sound-evoked responses in mouse auditory cortex."})
status2, para, _ = call(f"{D}/check", {"blocks": ["p2"]})
check(status == 200 and report["scope"] == "document" and one["scope"] == "selection" and starts(one) == ["Locomotion and other m"] and one["sentences"][0]["suggestion"]
      and status2 == 200 and starts(para) == ["The French revolution ", "Locomotion and other m"] and para["summary"]["sentences"] == 2,
      "the check can be kept to the selected sentence, or to the paragraph the cursor is in")
# a selection that starts in one sentence and ends in the next, as the editor reads it (no citation, a space before the full stop)
status, across, _ = call(f"{D}/check", {"blocks": ["p1", "p2"], "text": "politics for decades . Locomotion and other"})
status2, inside, _ = call(f"{D}/check", {"blocks": ["p2"], "text": "revolution began in 1789"})
status3, none, _ = call(f"{D}/check", {"blocks": ["h1"], "text": "Introduction"})
check(status == 200 and starts(across) == ["The French revolution ", "Locomotion and other m"] and starts(inside) == ["The French revolution "]
      and across["sentences"][0]["flags"] and status3 == 200 and none["sentences"] == [] and none["scope"] == "selection",
      "a selection touches the sentences it starts and ends in, and one inside a sentence checks that sentence; a heading alone gives nothing to check")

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
    check(xml.count("<w:tbl>") == 2 and '<w:gridSpan w:val="2"/>' in xml and xml.count("<w:tc>") == 9, "the tables, with a cell merged across")
    check('<w:vMerge w:val="restart"/>' in xml and "<w:vMerge/>" in xml and '<w:gridCol w:w="1800"/><w:gridCol w:w="3600"/>' in xml,
          "a cell merged downwards, and the column widths set by dragging")
    check(xml.count("<w:drawing>") == 2 and any(n.startswith("word/media/image1") for n in names), "the pictures are embedded")
    check(xml.count('w:wrap="around"') == 2 and 'w:xAlign="left"' in xml and re.search(r'<w:framePr w:w="(\d+)"', xml)
          and abs(int(re.search(r'<w:framePr w:w="(\d+)"', xml).group(1)) - round((841.9 - got["margins"]["left"] - 90) * 0.6 * 20)) <= 2,
          "a picture with text wrapping is a frame of its own width, with its caption, that the text flows around")
    check(re.search(r'<w:jc w:val="right"/></w:pPr><w:r><w:drawing>', xml) and re.search(r'<w:pStyle w:val="Caption"/><w:ind w:left="\d+" w:right="0"/>', xml),
          "a picture placed on the right keeps its caption under it")
    plain = re.sub(r"<[^>]+>", "", xml)
    check("data-cite" not in xml and f"#{pid}" not in plain and KEY not in plain, "no citation key or passage id reaches the page")
    check(plain.count("References") == 1 and "Nature" in plain and "Schneider" in plain, "the reference list is there")
    check("<w:vertAlign w:val=\"superscript\"/></w:rPr><w:t xml:space=\"preserve\">1" in xml or re.search(r"\b1\b", plain) is not None,
          "citations are formatted in the chosen style (Nature: numbers)")
    check("_lw_" not in xml, "a plain export carries no bookmarks")
    if find_pandoc() is not None:
        entry = re.search(r'<w:p><w:pPr><w:pStyle w:val="Bibliography"/></w:pPr>(.*?)</w:p>', xml)
        check(entry is not None and entry.group(1).startswith('<w:r><w:t xml:space="preserve">1.</w:t></w:r><w:r><w:tab/></w:r><w:r><w:t xml:space="preserve">Schneider')
              and not entry.group(1).endswith('<w:t xml:space="preserve"> </w:t></w:r>'),
              "in a numbered style each entry is its number, a tab, and the entry, which so stands at the hanging indent")
        status, numbered, _ = call(f"{D}/citations", {})
        check(status == 200 and numbered["style"] == "nature" and numbered["citations"][0] == "<sup>1</sup>" and numbered["bibliography"][0].startswith("1.\tSchneider"),
              "and the editor gets the same: a raised number for the citation, and the entry with the tab after its number")
call(D, {"html": None, "style": ""}, "PUT")
status, exported, _ = call(f"{D}/export", {"format": "docx"})
plain = re.sub(r"<[^>]+>", "", zipfile.ZipFile(exported["path"]).read("word/document.xml").decode("utf-8")) if status == 200 else ""
check("(Schneider et al. 2014)" in plain and "In Nature" not in plain, "with the default style, citations read (Schneider et al. 2014) and the journal is a journal")
# the same, for the editor to show while writing: each citation as the style sets it, and the reference list
status, shown, _ = call(f"{D}/citations", {})
check(status == 200 and shown["style"] == "" and shown["processor"] is (find_pandoc() is not None) and len(shown["citations"]) == len(shown["cites"]) >= 1
      and "Schneider et al. 2014" in shown["citations"][0] and any("Schneider" in e and "<i>Nature</i>" in e for e in shown["bibliography"]),
      "the editor can ask how the saved draft's citations and its reference list read in the document's style")
asked = [f"{KEY}#{pid}", "", f"{KEY}; no-such-work"]
status, live, _ = call(f"{D}/citations", {"citations": asked})
check(status == 200 and live["cites"] == asked and len(live["citations"]) == 3 and "Schneider" in live["citations"][0] and live["citations"][1] == ""
      and "Schneider" in live["citations"][2] and not any("<script" in c or "data-cite" in c or "href" in c for c in live["citations"] + live["bibliography"]),
      "or the citations as they stand in the editor: one answer for each, in order, an empty one for a citation that names nothing")
check(call(f"{D}/citations", {"citations": asked})[1] == live and call(f"{D}/citations", {"citations": "all"})[0] == 400
      and call(f"{D}/citations", {"citations": [1, 2]})[0] == 400, "asked twice it answers the same; anything but a list of citations is refused")
if os.name == "nt" and any(Path(p, "Microsoft Office").is_dir() for p in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")) if p):
    status, pdf, _ = call(f"{D}/export", {"format": "pdf"})
    check(status == 200 and Path(pdf["path"]).is_file() and Path(pdf["path"]).read_bytes()[:4] == b"%PDF", "Word opens the file and makes the PDF")
else:
    print("  skipped: Microsoft Word was not found, so the PDF was not made")
check(call(f"{D}/export", {"format": "odt"})[0] == 400, "another format is refused")

print("\n== 9. What could be cited for a claim")
status, found, _ = call(f"{D}/support", {"claim": sentence})
top = found["passages"][0] if status == 200 and found["passages"] else {}
check(status == 200 and top.get("relevance", 0) >= found["cutoff"] and top.get("fit") in ("strong", "plausible") and top.get("citekey") == KEY
      and top.get("in_bibliography") and [x["relevance"] for x in found["passages"]] == sorted((x["relevance"] for x in found["passages"]), reverse=True),
      f"a claim the corpus covers gets its passages, best first, each with how well it fits ({top.get('fit')} {top.get('relevance')})")
check(all(sum(1 for x in found["passages"] if x["citekey"] == k) <= 2 for k in {x["citekey"] for x in found["passages"]}), "at most two passages from one paper")
status, off, _ = call(f"{D}/support", {"claim": "The French revolution began in 1789 and changed European politics for decades."})
check(status == 200 and (not off["passages"] or off["passages"][0]["fit"] == "weak"), "a claim the corpus does not cover gets only weak matches")
check(call(f"{D}/support", {"claim": "too short"})[0] == 400, "a claim of two words is not looked up")

print("\n== 10. Changing the draft block by block, and its history")
status, outline, _ = call(f"{D}/outline")
ids = {b["id"]: b for b in outline["blocks"]}
check(status == 200 and ids["p2"]["text"].startswith("The French revolution") and f"[@{KEY}#{pid}]" in ids["p2"]["text"] and ids["h1"]["kind"] == "heading 1"
      and added["file"] in outline["figure_files"], "the outline gives each block's id, kind and text, and the picture files")
ops = [{"op": "replace", "block": "p2", "markdown": f"Movement *reduces* sound-evoked responses [@{KEY}#{pid}]."},
       {"op": "cite", "block": "l3", "after": "Second", "citation": f"[@{KEY}]"},
       {"op": "insert", "after": "l1", "markdown": "A new numbered item"},
       {"op": "insert", "after": "h1", "markdown": "## A new section\n\n| a | b |\n|---|---|\n| 1 | 2 |"},
       {"op": "delete", "block": "p3"},
       {"op": "figure", "after": "end", "file": up["file"], "caption": "Placed by a tool.", "width": 40, "wrap": "right"}]
status, edited, _ = call(f"{D}/edit", {"operations": ops})
now = (folder / "draft.html").read_text(encoding="utf-8")
check(status == 200 and len(edited["applied"]) == 6, "a list of operations is applied" + ("" if status == 200 else f": {edited}"))
check(f'<p data-id="p2" style="margin-left: 36pt; margin-right: 18pt; margin-top: 6pt; margin-bottom: 12pt; line-height: 2">Movement <em>reduces</em> sound-evoked responses '
      f'<span data-cite="{KEY}#{pid}"></span>.</p>' in now, "a rewritten block keeps its id and its paragraph formatting")
check(f'Second <span data-cite="{KEY}"></span> numbered' in now and '<li><p data-id="l1">First numbered</p>' in now and "A new numbered item</p></li>" in now,
      "a citation goes in after the words named, and a paragraph after a list item becomes the next item")
check(re.search(r'<h1 data-id="h1">Introduction</h1>\n<h2 data-id="\w+">A new section</h2>\n<table', now) and 'data-id="p3"' not in now,
      "headings and a table come in from Markdown, and a deleted block is gone")
check(re.search(r'<figure data-id="\w+" data-width="40" data-wrap="right"><img src="figures/my-plot.png"><figcaption>Placed by a tool.</figcaption></figure>\n$', now),
      "a picture is placed with its width, wrapping and caption")
before = now
status, bad, _ = call(f"{D}/edit", {"operations": [{"op": "delete", "block": "h1"}, {"op": "replace", "block": "nope", "markdown": "x"}]})
check(status == 404 and "operation 2" in bad["error"] and (folder / "draft.html").read_text(encoding="utf-8") == before, "one bad operation stops the call and nothing is changed")
status, versions, _ = call(f"{D}/history")
check(status == 200 and len(versions) >= 2 and versions[0]["why"].startswith("before a change") and versions[-1]["why"] == "while you wrote" and versions[0]["words"] > 40,
      f"versions of the draft are kept while you write and before a tool changes it ({[v['why'] for v in versions]})")
status, back, _ = call(f"{D}/history/restore", {"name": versions[0]["name"]})
check(status == 200 and 'data-id="p3"' in back["html"] and call(f"{D}/history/restore", {"name": "../../x.html"})[0] == 404,
      "an earlier version can be brought back; a name that is not a kept version is refused")

print("\n== 11. Header, footer and page numbers")
furniture = {"size": "letter", "orientation": "portrait", "margins": {"top": 72, "right": 72, "bottom": 72, "left": 72}, "font": "Times New Roman", "font_size": 12,
             "line_spacing": 1.5, "space_after": 8, "unit": "in",
             "header": {"left": "  Running   title ", "center": "", "right": "x" * 300, "junk": "dropped"}, "footer": {"left": "Lab & <Co>", "center": "", "right": ""},
             "page_number": {"place": "footer", "align": "right", "format": "of", "start": "3"}, "first_page_different": True}
status, set_page, _ = call(D, {"html": None, "stamp": None, "page": furniture}, "PUT")
got = set_page["page"]
check(status == 200 and got["header"] == {"left": "Running title", "center": "", "right": "x" * 200} and got["footer"]["left"] == "Lab & <Co>"
      and got["page_number"] == {"place": "footer", "align": "right", "format": "of", "start": 3} and got["first_page_different"] is True,
      "header and footer text, the page number's place and format and the first page's number are saved, tidied")
status, odd, _ = call(D, {"html": None, "page": furniture | {"page_number": {"place": "margin", "align": "top", "format": "roman", "start": -4}, "header": "text",
                                                               "first_page_different": "yes"}}, "PUT")
check(status == 200 and odd["page"]["page_number"] == {"place": "none", "align": "center", "format": "n", "start": 0} and odd["page"]["header"] == documents.PAGE["header"]
      and odd["page"]["first_page_different"] is False, "settings that are not ones the page has fall back to none")
meta_file = folder / "document.json"
older = json.loads(meta_file.read_text(encoding="utf-8"))
for name in ("header", "footer", "page_number", "first_page_different"):
    older["page"].pop(name)
meta_file.write_text(json.dumps(older), encoding="utf-8")
status, opened, _ = call(D)
check(status == 200 and opened["page"]["page_number"] == documents.PAGE["page_number"] and opened["page"]["header"] == documents.PAGE["header"],
      "a document saved before these settings existed opens with none of them set")
status, set_page, _ = call(D, {"html": None, "page": furniture | {"header": {"left": "Running title", "center": "", "right": "Draft"}}}, "PUT")

print("\n== 12. Footnotes")
status, current, _ = call(D)
NOTES_BODY = (f'<p data-style="title" data-id="t1">Motor signals in auditory cortex</p>\n'
              f'<p data-id="q1">{sentence}<span data-footnote="true" data-id="fa">Locomotion and other movements reduce sound-evoked responses in mouse auditory cortex '
              f'<span data-cite="{KEY}#{pid}"></span>, see <a href="https://example.org/note">this page</a>.</span> And the text goes on.</p>\n'
              + "".join(f'<p data-id="g{i}">Filler paragraph {i} that takes up a line or two so that the document runs over several pages when Word lays it out.</p>\n' for i in range(50))
              + '<p data-id="q2">A last paragraph<span data-footnote="true" data-id="fb">A <strong>second</strong> note.</span>.</p>\n')
status, saved, _ = call(D, {"html": NOTES_BODY, "stamp": current["stamp"]}, "PUT")
status, listing, _ = call(DOCS)
row = next(d for d in listing["documents"] if d["id"] == doc["id"])
body_words = len(re.findall(r"\w+", richdoc.plain_text(richdoc.parse(NOTES_BODY))))
check(status == 200 and row["words"] == body_words and row["citations"] == 1, "the list counts the words of the text, footnotes left out, and a citation inside a footnote")
status, outline, _ = call(f"{D}/outline")
blocks = outline["blocks"]
at = next(i for i, b in enumerate(blocks) if b["id"] == "q1")
check(status == 200 and blocks[at + 1]["id"] == "fa" and blocks[at + 1]["kind"] == "footnote 1" and blocks[at + 1]["text"].startswith("Locomotion and other movements")
      and "^[Locomotion and other movements" in blocks[at]["text"] and blocks[-1]["kind"] == "footnote 2" and blocks[-1]["text"] == "A **second** note.",
      "the outline shows each footnote in its block, as ^[...], and as an entry of its own with its number and id")
status, report, _ = call(f"{D}/check", {})
in_note = next((s for s in report["sentences"] if s["sentence"].startswith("Locomotion and other movements")), None)
check(status == 200 and in_note and in_note["citations"] and in_note["citations"][0]["key"] == KEY
      and not any("Locomotion and other movements" in s["sentence"] for s in report["sentences"] if s is not in_note),
      "a sentence in a footnote is checked against what it cites, apart from the sentence its number stands in")
status, with_note, _ = call(f"{D}/check", {"blocks": ["q1"]})
status2, other, _ = call(f"{D}/check", {"blocks": ["g0"]})
check(status == 200 and any(s["sentence"].startswith("Locomotion and other movements") for s in with_note["sentences"])
      and status2 == 200 and [s["sentence"][:18] for s in other["sentences"]] == ["Filler paragraph 0"],
      "the check of a paragraph takes in the footnotes that stand in it, and no others")
ops = [{"op": "footnote", "block": "g3", "after": "Filler paragraph 3", "markdown": f"Added by a tool, with *emphasis* [@{KEY}]."},
       {"op": "replace", "block": "fb", "markdown": "The second note, rewritten."},
       {"op": "cite", "block": "fb", "after": "rewritten", "citation": f"[@{KEY}#{pid}]"},
       {"op": "insert", "after": "g5", "markdown": "A new paragraph with a note of its own.^[Written in place.]"}]
described = documents.Documents(AC).describe_edit(doc["id"], ops)
check('Add a footnote to the paragraph "Filler paragraph 3' in described and 'Rewrite the footnote "A **second** note."' in described
      and 'to the footnote "A **second** note."' in described, "what an edit would do to a footnote is said in words")
status, edited, _ = call(f"{D}/edit", {"operations": ops})
now = (folder / "draft.html").read_text(encoding="utf-8")
check(status == 200 and edited["applied"] == ["added the footnote", "rewrote the footnote", "added the citation", "inserted 1 block"],
      "an agent's operations add a footnote, rewrite one and cite inside one" + ("" if status == 200 else f": {edited}"))
check(re.search(rf'Filler paragraph 3<span data-footnote="true" data-id="\w+">Added by a tool, with <em>emphasis</em> <span data-cite="{KEY}"></span>\.</span> that takes', now)
      and f'<span data-footnote="true" data-id="fb">The second note, rewritten <span data-cite="{KEY}#{pid}"></span>.</span>' in now
      and re.search(r'note of its own\.<span data-footnote="true" data-id="\w+">Written in place\.</span></p>', now),
      "the new note stands after the words named; a rewritten note keeps its id and place; ^[...] in Markdown makes a note")
before = now
status, bad, _ = call(f"{D}/edit", {"operations": [{"op": "footnote", "block": "fa", "markdown": "A note in a note."}]})
status2, bad2, _ = call(f"{D}/edit", {"operations": [{"op": "replace", "block": "fa", "markdown": "Two\n\nparagraphs."}]})
status3, bad3, _ = call(f"{D}/edit", {"operations": [{"op": "replace", "block": "fa", "markdown": "With ^[its own note]."}]})
check(status == 400 and "cannot hold another footnote" in bad["error"] and status2 == 400 and "one paragraph" in bad2["error"] and status3 == 400
      and (folder / "draft.html").read_text(encoding="utf-8") == before, "a footnote inside a footnote, or one of two paragraphs, is refused and nothing is changed")
status, edited, _ = call(f"{D}/edit", {"operations": [{"op": "delete", "block": "fa"}]})
now = (folder / "draft.html").read_text(encoding="utf-8")
check(status == 200 and edited["applied"] == ["deleted the footnote"] and 'data-id="fa"' not in now and re.search(r'<p data-id="q1">[^<]* And the text goes on\.</p>', now),
      "deleting a footnote takes its number and its text out and leaves the paragraph")
status, back, _ = call(f"{D}/history/restore", {"name": call(f"{D}/history")[1][0]["name"]})
check(status == 200 and 'data-id="fa"' in back["html"], "and the version before brings it back")

print("\n== 13. Header, footer, page numbers and footnotes in Word")
status, exported, _ = call(f"{D}/export", {"format": "docx"})
path = Path(exported.get("path", ""))
ok = status == 200 and path.is_file()
check(ok, "export writes the .docx" + ("" if ok else f": {exported}"))
if ok:
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        part = {n: z.read(n).decode("utf-8") for n in names if n.endswith((".xml", ".rels"))}
    xml, notes_xml = part["word/document.xml"], part.get("word/footnotes.xml", "")
    wml = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    check({"word/footnotes.xml", "word/header1.xml", "word/footer1.xml", "word/header2.xml", "word/footer2.xml", "word/_rels/footnotes.xml.rels"} <= names
          and all(f'PartName="/word/{n}" ContentType="{wml}.{kind}+xml"' in part["[Content_Types].xml"]
                  for n, kind in (("footnotes.xml", "footnotes"), ("header1.xml", "header"), ("footer1.xml", "footer"), ("header2.xml", "header"), ("footer2.xml", "footer")))
          and all(f'/{kind}" Target="{n}"' in part["word/_rels/document.xml.rels"] for n, kind in (("footnotes.xml", "footnotes"), ("header1.xml", "header"), ("footer2.xml", "footer"))),
          "the file has its footnotes, header and footer parts, each declared and linked from the document")
    count = len(richdoc.notes(richdoc.parse(back["html"])))
    refs_in_text = re.findall(r'<w:footnoteReference w:id="(\d+)"/>', xml)
    check(count == 4 and refs_in_text == [str(i) for i in range(1, count + 1)]
          and re.findall(r'<w:footnote w:id="(\d+)">', notes_xml) == refs_in_text and 'w:type="separator" w:id="-1"' in notes_xml
          and notes_xml.count("<w:footnoteRef/>") == count and '<w:pStyle w:val="FootnoteText"/>' in notes_xml
          and 'w:styleId="FootnoteText"' in part["word/styles.xml"] and 'w:styleId="FootnoteReference"' in part["word/styles.xml"]
          and "<w:footnotePr>" in part["word/settings.xml"], "each footnote has its number in the text and its paragraph in the footnotes part, in order")
    plain_notes = re.sub(r"<[^>]+>", "", notes_xml)
    check("(Schneider et al. 2014)" in plain_notes and KEY not in plain_notes and "data-cite" not in notes_xml and "<w:i/>" in notes_xml
          and "Locomotion and other movements" not in re.sub(r"<[^>]+>", "", xml), "a footnote's citation is formatted, its italic is italic, and its words are not in the text")
    check("<w:hyperlink r:id=" in notes_xml and 'Target="https://example.org/note" TargetMode="External"' in part["word/_rels/footnotes.xml.rels"]
          and "example.org/note" not in part["word/_rels/document.xml.rels"], "a link in a footnote is a link of the footnotes part")
    head, foot = part["word/header1.xml"], part["word/footer1.xml"]
    check(re.sub(r"<[^>]+>", "|", head).replace("|", " ").split() == ["Running", "title", "Draft"] and head.count("<w:tab/>") == 2 and '<w:tab w:val="right" w:pos="9360"/>' in head
          and '<w:pStyle w:val="Header"/>' in head, "the header has its text at the left and at the right of the text width")
    check("Lab &amp; &lt;Co&gt;" in foot and foot.count("<w:tab/>") == 2 and re.findall(r"<w:instrText[^>]*> (\w+) </w:instrText>", foot) == ["PAGE", "NUMPAGES"]
          and "> of <" in foot, "the footer has its text and, at the right, the page number as fields Word fills in: 1 of N")
    sect = re.search(r"<w:sectPr>.*</w:sectPr>", xml).group(0)
    check(re.match(r'<w:sectPr><w:headerReference w:type="default" r:id="rId5"/><w:footerReference w:type="default" r:id="rId6"/>'
                   r'<w:headerReference w:type="first" r:id="rId7"/><w:footerReference w:type="first" r:id="rId8"/><w:pgSz ', sect)
          and sect.endswith('<w:pgNumType w:start="3"/><w:titlePg/></w:sectPr>') and "<w:t" not in part["word/header2.xml"] and "<w:t" not in part["word/footer2.xml"],
          "the section names them, starts numbering at 3, and gives the first page an empty header and footer")
    check("_lw_" not in notes_xml, "a plain export carries no bookmarks in the footnotes either")
    if os.name == "nt" and any(Path(p, "Microsoft Office").is_dir() for p in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")) if p):
        script = ("$ErrorActionPreference = 'Stop'; $w = New-Object -ComObject Word.Application; $w.Visible = $false; $w.DisplayAlerts = 0; try { "
                  "$d = $w.Documents.Open($env:LW_DOCX, $false, $true); $s = $d.Sections.Item(1); "
                  "\"notes=$($d.Footnotes.Count)\"; \"pages=$($d.ComputeStatistics(2))\"; \"first=$($s.PageSetup.DifferentFirstPageHeaderFooter)\"; "
                  "\"start=$($s.Footers.Item(1).PageNumbers.StartingNumber)\"; \"header=$($s.Headers.Item(1).Range.Text.Trim())\"; "
                  "\"footer=$($s.Footers.Item(1).Range.Text.Trim())\"; \"firsthead=[$($s.Headers.Item(2).Range.Text.Trim())]\"; "
                  "\"note1=$($d.Footnotes.Item(1).Range.Text)\"; $d.Close($false) } finally { $w.Quit() }")
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, timeout=240,
                              env=os.environ | {"LW_DOCX": str(path)})
        facts = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
        pages = int(facts.get("pages", "0") or 0)
        check(done.returncode == 0 and facts.get("notes") == str(count) and pages >= 3 and facts.get("note1", "").strip().startswith("Locomotion and other movements"),
              f"Word opens the file without complaint and finds its {count} footnotes ({pages} pages)" + ("" if done.returncode == 0 else f": {done.stderr[-300:]}"))
        check(facts.get("first") == "-1" and facts.get("start") == "3" and facts.get("firsthead") == "[]" and facts.get("header", "").split("\t") == ["Running title", "", "Draft"]
              and re.fullmatch(rf"Lab & <Co>\t\t\d+ of {pages}", facts.get("footer", "")),
              f"Word shows the header and the footer with the page number, none on the first page, numbering from 3 ({facts.get('footer')!r})")
        status, pdf, _ = call(f"{D}/export", {"format": "pdf"})
        check(status == 200 and Path(pdf["path"]).is_file() and Path(pdf["path"]).read_bytes()[:4] == b"%PDF", "and makes the PDF from it")
    else:
        print("  skipped: Microsoft Word was not found, so the file was not opened in Word")
status, none, _ = call(D, {"html": '<p data-id="z1">No notes, no header.</p>\n', "stamp": call(D)[1]["stamp"], "page": documents.PAGE}, "PUT")
status, exported, _ = call(f"{D}/export", {"format": "docx"})
with zipfile.ZipFile(exported["path"]) as z:
    bare = set(z.namelist())
    bare_xml = z.read("word/document.xml").decode("utf-8")
check(not any("footnotes" in n or "header" in n or "footer" in n for n in bare) and "Reference" not in bare_xml and "titlePg" not in bare_xml and "pgNumType" not in bare_xml,
      "a document with no footnotes, header or footer has none of these parts")

print("\n== Folders linked to a document: the user's own files, read where they are")
from urllib.parse import quote  # noqa: E402

from PIL import Image  # noqa: E402

from litwik import linked  # noqa: E402

WORK = T / "manuscript"
(WORK / "Figures" / "fig 2").mkdir(parents=True)
(WORK / "code" / ".git").mkdir(parents=True)
(WORK / "code" / "__pycache__").mkdir()
Image.new("RGB", (640, 320), (40, 90, 160)).save(WORK / "Figures" / "fig1.png")
Image.new("RGBA", (300, 200), (200, 60, 30, 128)).save(WORK / "Figures" / "fig 2" / "panel-a.tif")
(WORK / "Figures" / "raw.mat").write_bytes(b"MATLAB 5.0\x00\x00\x01\x02" * 40)
(WORK / "code" / "analysis.py").write_text("THRESHOLD = 2.5  # z-score for locomotion bouts\n\ndef bouts(speed):\n    return speed > THRESHOLD\n" + "# filler line\n" * 900,
                                           encoding="utf-8")
(WORK / "code" / ".git" / "config").write_text("[core]\n", encoding="utf-8")
(WORK / "code" / "__pycache__" / "analysis.cpython-312.pyc").write_bytes(b"\x00\x01")
(WORK / "code" / "run.ipynb").write_text(json.dumps({"cells": [
    {"cell_type": "markdown", "source": ["# Bout detection"]},
    {"cell_type": "code", "source": ["print(n_bouts)"], "outputs": [{"output_type": "stream", "text": ["412\n"]}]}]}), encoding="utf-8")
(T / "secret.txt").write_text("outside the linked folders", encoding="utf-8")
SNAPSHOT = sorted((str(f.relative_to(WORK)), f.stat().st_size, f.stat().st_mtime_ns) for f in WORK.rglob("*") if f.is_file())

status, opened, _ = call(D)
check(status == 200 and opened["folders"] == [], "a document starts with no folder linked")
status, saved, _ = call(D, {"html": None, "folders": [{"path": str(WORK / "Figures")}, {"name": "Analysis code", "path": str(WORK / "code")}]}, "PUT")
check(status == 200 and [(f["name"], f["exists"]) for f in saved["folders"]] == [("Figures", True), ("Analysis code", True)]
      and json.loads((folder / "document.json").read_text(encoding="utf-8"))["folders"][1] == {"name": "Analysis code", "path": str((WORK / "code").resolve())},
      "folders are linked by path, each under a name: the folder's own, or one you give")
check(call(D, {"html": None, "folders": [{"path": str(WORK / "no-such-folder")}]}, "PUT")[0] == 400
      and call(D, {"html": None, "folders": [{"path": "Figures"}]}, "PUT")[0] == 400
      and call(D, {"html": None, "folders": [{"path": WORK.anchor}]}, "PUT")[0] == 400
      and len(call(D)[1]["folders"]) == 2, "a folder that does not exist, a path that is not full, or a whole drive is refused, and the links stay")
status, files, _ = call(f"{D}/linked")
names = {f["file"]: f["kind"] for f in files["files"]}
check(status == 200 and names == {"Figures/fig1.png": "picture", "Figures/raw.mat": "other", "Figures/fig 2/panel-a.tif": "picture",
                                   "Analysis code/analysis.py": "text", "Analysis code/run.ipynb": "notebook"} and not files["more"],
      "the files of the linked folders are listed with their kind; .git and caches are left out")
check([f["file"] for f in call(f"{D}/linked?folder=figures&contains=panel")[1]["files"]] == ["Figures/fig 2/panel-a.tif"]
      and call(f"{D}/linked?folder=nowhere")[0] == 400, "the list can be kept to one folder and to part of a name")
status, text, _ = call(f"{D}/linked/file?text=1&file={quote('Analysis code/analysis.py')}")
check(status == 200 and text["text"].startswith("THRESHOLD = 2.5") and text["more"] and text["end"] == 6000 and text["chars"] > 6000,
      "a text file is read in parts, from the start")
tools_docs = documents.Documents(AC)
doc_name = D.rsplit("/", 1)[-1]
part = tools_docs.linked_read(doc_name, "Analysis code/analysis.py", start=text["end"])
check(part["start"] == text["end"] and part["text"].startswith(("# filler", "filler", " filler", "\n")) or "filler" in part["text"][:20], "and on from where the last part ended")
book = tools_docs.linked_read(doc_name, "Analysis code/run.ipynb")
check("## cell 1 (markdown)\n# Bout detection" in book["text"] and "print(n_bouts)" in book["text"] and "-> 412" in book["text"],
      "a notebook is read as its cells, with what they printed")
found = tools_docs.linked_search(doc_name, "threshold")
check([(h["file"], h["line"]) for h in found["hits"]] == [("Analysis code/analysis.py", 1), ("Analysis code/analysis.py", 4)] and found["files_searched"] == 2,
      "a search finds the lines that hold a word, in any case, with file and line")
for bad in ("Figures/../../secret.txt", "../secret.txt", "Figures/" + str(T / "secret.txt"), "Elsewhere/x.png", "Figures", "Figures/missing.png"):
    if call(f"{D}/linked/file?text=1&file={quote(bad)}")[0] != 400:
        check(False, f"a file outside the linked folders is refused: {bad}")
        break
else:
    check(True, "a file outside the linked folders, or not there, is refused")
check(call(f"{D}/linked/file?text=1&file={quote('Figures/raw.mat')}")[0] == 400 and call(f"{D}/linked/file?text=1&file={quote('Figures/fig1.png')}")[0] == 400,
      "a data file or a picture is not read as text, and says why")
status, small, headers = call(f"{D}/linked/file?side=120&file={quote('Figures/fig 2/panel-a.tif')}", raw=True)
check(status == 200 and headers["Content-Type"] == "image/jpeg" and small[:3] == b"\xff\xd8\xff", "a TIFF is shown as a small picture a browser can draw")
status, whole, headers = call(f"{D}/linked/file?file={quote('Figures/fig1.png')}", raw=True)
check(status == 200 and whole == (WORK / "Figures" / "fig1.png").read_bytes(), "a PNG is served as it is")
look = tools_docs.linked_look(doc_name, "Figures/fig1.png")
check(look["width"] == 640 and look["height"] == 320 and look["media"] == "image/png" and look["data"][:8] == b"\x89PNG\r\n\x1a\n",
      "a picture a model asks to see comes with its size")
big = T / "look" / "wide.png"
big.parent.mkdir(exist_ok=True)
Image.new("RGB", (4000, 1000), "white").save(big)
data, media = linked.for_model(big, T / "look-cache")
check(media == "image/png" and Image.open(__import__("io").BytesIO(data)).size == (2576, 644) and linked.LOOK_SIDE == 2576,
      "a model is shown a picture up to 2576 px on its longer side, as Claude 4.7 and later read it")
noisy = T / "look" / "noise.png"
Image.frombytes("RGB", (2600, 2600), os.urandom(2600 * 2600 * 3)).save(noisy)
data, media = linked.for_model(noisy, T / "look-cache")
check(media == "image/jpeg" and len(data) <= linked.LOOK_BYTES == 7_000_000,
      f"a picture too large as a PNG is sent as a JPEG under the API's 10 MB per image ({len(data):,} bytes)")
status, added, _ = call(f"{D}/figures", {"linked": "Figures/fig 2/panel-a.tif"})
copied = folder / added.get("file", "none")
check(status == 200 and added["file"] == "figures/panel-a.png" and copied.is_file() and Image.open(copied).size == (300, 200) and added["from"] == "Figures/fig 2/panel-a.tif",
      "a linked picture put in the document is copied to the document's own figures, a TIFF as a PNG")
check(call(f"{D}/figures", {"linked": "Figures/fig 2/panel-a.tif"})[1]["file"] == "figures/panel-a.png" and len(list((folder / "figures").glob("panel-a*"))) == 1,
      "putting it in again uses the same copy")
check(call(f"{D}/figures", {"linked": "Analysis code/analysis.py"})[0] == 400, "a file that is not a picture cannot be put in as one")
status, edited, _ = call(f"{D}/edit", {"operations": [{"op": "figure", "after": "end", "linked": "Figures/fig1.png", "caption": "Figure 1. Bouts.", "width": 70}]}, "POST")
after = call(D)[1]
check(status == 200 and '<img src="figures/fig1.png">' in after["html"] and "Figure 1. Bouts." in after["html"] and (folder / "figures" / "fig1.png").is_file(),
      "an agent's edit can insert a linked picture by its name")
outline = call(f"{D}/outline")[1]
check(outline["linked_folders"] == ["Figures", "Analysis code"], "the outline an agent reads names the linked folders")
check(sorted((str(f.relative_to(WORK)), f.stat().st_size, f.stat().st_mtime_ns) for f in WORK.rglob("*") if f.is_file()) == SNAPSHOT,
      "nothing in the linked folders was written, changed or deleted")
shutil.rmtree(WORK / "code")
gone = call(D)[1]["folders"]
check([(f["name"], f["exists"]) for f in gone] == [("Figures", True), ("Analysis code", False)] and call(f"{D}/linked")[0] == 200
      and all(f["file"].startswith("Figures/") for f in call(f"{D}/linked")[1]["files"]), "a linked folder that has gone is still named, and marked as missing")
status, saved, _ = call(D, {"html": None, "folders": []}, "PUT")
check(status == 200 and saved["folders"] == [] and call(f"{D}/linked")[1]["files"] == [] and (folder / "figures" / "fig1.png").is_file(),
      "unlinking the folders leaves the pictures already in the document")
check(linked.clean([{"path": str(WORK / "Figures")}, {"path": str(WORK / "Figures")}, {"name": "Figures", "path": str(T)}]) ==
      [{"name": "Figures", "path": str((WORK / "Figures").resolve())}, {"name": "Figures 2", "path": str(T.resolve())}],
      "the same folder is linked once, and two folders of one name are told apart")

print("\n== A wiki whose knowledge base is not built yet")
import dataclasses  # noqa: E402

bare_wiki = dataclasses.replace(AC, db_path=T / "not-built.sqlite", documents_dir=T / "bare-documents")
bare = documents.Documents(bare_wiki)
made = bare.create("No papers yet")
bare.save(made["id"], '<p data-id="k1">A first paragraph.</p>\n', None)
check(bare._corpus() == set() and Path(bare.export(made["id"], "docx")["file"]).is_file(), "a document can be exported before any paper is in the knowledge base")
check("applied" in bare.edit(made["id"], [{"op": "insert", "after": "end", "markdown": "A second paragraph."}]) and "A second paragraph." in bare.get(made["id"])["html"],
      "and an edit block by block works there too")
import sqlite3  # noqa: E402

sqlite3.connect(bare_wiki.db_path).close()  # a database file with nothing in it, as an unfinished build leaves
empty = documents.Documents(bare_wiki)
check(bare_wiki.db_path.is_file() and empty.get(made["id"])["cutoff"] == 0.5 and empty._corpus() == set()
      and Path(empty.export(made["id"], "docx")["file"]).is_file(), "a database file with no tables yet is treated the same: the document opens and exports")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
server.should_exit = True
time.sleep(0.5)
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

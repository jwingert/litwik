"""Tests for reading a Word document into the writer (docxread.py) and making a document from it.

Run:  litwik's Python:  python tests/test_docxread.py

Everything happens in a temp folder: a temp wiki with no knowledge base, documents written there. Two kinds of file
are read: ones the writer's own export made (so everything it can write must come back), and ones put together here
from the XML Word writes for what the writer does not make itself (tracked changes, fields, style inheritance, merged
cells, text boxes). When Microsoft Word is installed, a file it saves is read too. Exit code 0 when every check passes.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
T = Path(tempfile.mkdtemp(prefix="litwik_docxread_test_"))
ROOT = T / "wiki"
os.environ.update({"LITWIK_WIKI": str(ROOT), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1"})
for name in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(name, None)
RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


for sub in ("raw/papers", "wiki/sources", "kb"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "dx"\ntitle = "Word import test"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")

from PIL import Image  # noqa: E402

from litwik import config, docxread, docxwrite, programs, richdoc  # noqa: E402
from litwik.documents import PAGE, DocumentError, Documents  # noqa: E402

W = config.load(config.find(str(ROOT)))
docs = Documents(W)
PIC = T / "plot.png"
Image.new("RGB", (400, 200), (30, 90, 160)).save(PIC, dpi=(100, 100))  # 288 pt wide

print("\n== 1. What the writer's own export writes comes back")
DRAFT = """<p data-style="title" data-id="t1">Arousal and sound</p>
<p data-style="subtitle" data-id="t2">A test manuscript</p>
<h1 data-id="h1">Introduction</h1>
<p data-id="p1" style="text-align: justify; margin-left: 36pt; text-indent: 18pt; margin-top: 6pt; margin-bottom: 12pt; line-height: 2">Plain, <strong>bold</strong>, <em>italic</em>, <u>underlined</u>, <s>struck</s>, H<sub>2</sub>O, x<sup>2</sup>, <span style="font-family: Arial; font-size: 14pt; color: #c00000; background-color: #ffff00">styled</span> and a <a href="https://example.org/paper">link</a>.<span data-footnote="true" data-id="n1">A note with <em>emphasis</em>.</span></p>
<h2 data-id="h2">Methods</h2>
<ul><li><p data-id="l1">First point</p><ol><li><p data-id="l2">Numbered inside</p></li></ol></li><li><p data-id="l3">Second point</p></li></ul>
<blockquote><p data-id="q1">A quoted line.</p></blockquote>
<figure data-id="f1" data-width="50" data-align="right"><img src="figures/plot.png"><figcaption>Figure 1. A blue plot.</figcaption></figure>
<table data-id="tb1"><tbody><tr><th colspan="2">Group</th><th rowspan="2">n</th></tr><tr><td>mouse</td><td>A1</td></tr><tr><td>rat</td><td>MGB</td><td>4</td></tr></tbody></table>
<hr>
<div data-page-break="true"></div>
<h3 data-id="h3">A third level</h3>
<pre data-id="c1">code stays</pre>
<p data-id="p9">The end.</p>
"""
page = PAGE | {"size": "a4", "orientation": "landscape", "margins": {"top": 54.0, "right": 90.0, "bottom": 54.0, "left": 90.0}, "font": "Georgia",
               "font_size": 11.0, "line_spacing": 1.5, "space_after": 6.0, "header": {"left": "Wingert", "center": "", "right": "Draft"},
               "page_number": {"place": "footer", "align": "center", "format": "page", "start": 3}, "first_page_different": True}
out = T / "export.docx"
docxwrite.write(out, richdoc.parse(DRAFT), page, "Arousal and sound", files=lambda src: PIC if src == "figures/plot.png" else None)
back = docxread.read(out.read_bytes(), "export.docx")
root = richdoc.parse(back["html"])
tags = [n.tag for n in root.children if isinstance(n, richdoc.Node)]
by = {n.tag: n for n in root.walk()}
text = richdoc.plain_text(root)
check(back["title"] == "Arousal and sound" and tags == ["p", "p", "h1", "p", "h2", "ul", "blockquote", "figure", "table", "hr", "div", "h3", "p", "p"]
      and [n.attrs.get("data-style") for n in root.children if isinstance(n, richdoc.Node)][:2] == ["title", "subtitle"],
      f"the blocks come back in order with their kinds: title, subtitle, three levels of heading, list, quote, figure, table, rule, page break ({tags})")
body = [n for n in root.children if isinstance(n, richdoc.Node) and n.tag == "p"][2]
css = body.style()
marks = {n.tag for n in body.walk()}
styled = next(n for n in body.walk() if n.tag == "span" and "font-family" in n.attrs.get("style", ""))
check(css == {"text-align": "justify", "margin-left": "36pt", "text-indent": "18pt", "margin-top": "6pt", "margin-bottom": "12pt", "line-height": "2"}
      and {"strong", "em", "u", "s", "sub", "sup", "a", "span"} <= marks and next(n for n in body.walk() if n.tag == "a").attrs["href"] == "https://example.org/paper"
      and styled.style() == {"font-family": "Arial", "font-size": "14pt", "color": "#c00000", "background-color": "#ffff00"},
      "a paragraph keeps its alignment, indents, spacing and line spacing, and its text keeps every mark, the font, size, colour, highlight and link")
note = next(n for n in root.walk() if richdoc.is_note(n))
check(richdoc.inline_text(note).strip() == "A note with emphasis." and any(c.tag == "em" for c in note.walk()) and note.attrs.get("data-id")
      and "A note with" not in richdoc.plain_text(root), "the footnote stands where its number was, with its own formatting")
ul = by["ul"]
items = [richdoc.inline_text(li.children[0]).strip() for li in ul.children if isinstance(li, richdoc.Node)]
inner = next(n for n in ul.walk() if n.tag == "ol")
check(items == ["First point", "Second point"] and richdoc.inline_text(inner).strip() == "Numbered inside" and inner in list(ul.children[0].walk()),
      "a bulleted list with a numbered list inside its first item comes back nested the same way")
fig = by["figure"]
check(fig.attrs.get("data-width") == "50" and fig.attrs.get("data-align") == "right" and next(iter(fig.find("img"))).attrs["src"] == "figures/image1.png"
      and richdoc.inline_text(next(iter(fig.find("figcaption")))).strip() == "Figure 1. A blue plot." and list(back["pictures"]) == ["image1.png"]
      and Image.open(io.BytesIO(back["pictures"]["image1.png"])).size == (400, 200),
      "the figure keeps its picture, its share of the text width, its side and its caption")
rows = [[(c.tag, c.attrs.get("colspan"), c.attrs.get("rowspan"), richdoc.inline_text(c).strip()) for c in tr.children if isinstance(c, richdoc.Node)]
        for tr in by["table"].find("tr")]
check(rows == [[("td", "2", None, "Group"), ("td", None, "2", "n")], [("td", None, None, "mouse"), ("td", None, None, "A1")],
               [("td", None, None, "rat"), ("td", None, None, "MGB"), ("td", None, None, "4")]]
      and all(c.attrs.get("colwidth") for c in by["table"].walk() if c.tag == "td") and next(n for n in by["table"].walk() if n.tag == "strong") is not None,
      "the table keeps its merged cells, across and down, its column widths, and the bold of its heading cells")
p = back["page"]
check(p["size"] == "a4" and p["orientation"] == "landscape" and p["margins"] == {"top": 54.0, "right": 90.0, "bottom": 54.0, "left": 90.0}
      and p["font"] == "Georgia" and p["font_size"] == 11.0 and p["line_spacing"] == 1.5 and p["space_after"] == 6.0 and p["first_page_different"] is True
      and p["header"] == {"left": "Wingert", "center": "", "right": "Draft"} and p["page_number"] == {"place": "footer", "align": "center", "format": "page", "start": 3},
      "the page comes back: paper, orientation, margins, body font and size, spacing, header, and where and how the page number stands")
check(back["notes"] == [] and "code stays" in text and "The end." in text and all(n.attrs.get("data-id") for n in root.walk() if n.tag in richdoc.IDENTIFIED),
      "nothing was left out, so nothing is noted; every block has an id")

print("\n== 1b. A cropped picture")
check(richdoc.crop_of("10 0 12.5 5") == (10.0, 0.0, 12.5, 5.0) and richdoc.crop_of(" 10,0, 12.5 ,5 ") == (10.0, 0.0, 12.5, 5.0)
      and all(richdoc.crop_of(v) is None for v in (None, "", "0 0 0 0", "10 0 12", "a b c d", "10 -2 0 0", "10 0 nan 0", "inf 0 0 0"))
      and richdoc.crop_of("70 60 70 60") == (70.0, 60.0, 25.0, 35.0) and richdoc.crop_of("120 0 0 0") == (95.0, 0.0, 0.0, 0.0),
      "a figure's crop is four amounts, read as the editor reads them: nothing is cut twice, and something of the picture is always left")
check(richdoc.crop_text((10.0, 0.0, 12.5, 5.0)) == "10 0 12.5 5" and richdoc.crop_text((33.33333, 0.004, 0, 0)) == "33.33 0 0 0"
      and richdoc.crop_text(None) == "" and richdoc.crop_text((0, 0, 0, 0)) == "", "and written as it is read; a crop of nothing is no crop")
CROPPED = ('<p data-id="c0">Before.</p>\n<figure data-id="c1" data-width="40" data-crop="25 10 25 0"><img src="figures/plot.png">'
           '<figcaption>The middle of the plot.</figcaption></figure>\n<p data-id="c2">After.</p>\n')
cropped = T / "cropped.docx"
docxwrite.write(cropped, richdoc.parse(CROPPED), PAGE, "Cropped", files=lambda src: PIC if src == "figures/plot.png" else None)
with zipfile.ZipFile(cropped) as z:
    cxml = z.read("word/document.xml").decode("utf-8")
    whole = Image.open(io.BytesIO(z.read(next(n for n in z.namelist() if n.startswith("word/media/image1"))))).size
extent = re.search(r'<wp:extent cx="(\d+)" cy="(\d+)"/>', cxml)
text_width = docxread.PAPER[PAGE["size"]][0] - PAGE["margins"]["left"] - PAGE["margins"]["right"]
check('<a:blip r:embed="rId' in cxml and re.search(r'<a:blip r:embed="\w+"/><a:srcRect l="25000" t="10000" r="25000" b="0"/><a:stretch>', cxml) is not None,
      "the export writes the crop as the picture's source rectangle, where Word keeps a crop")
check(extent is not None and abs(int(extent.group(1)) / int(extent.group(2)) - (400 * 0.5) / (200 * 0.9)) < 0.01
      and abs(int(extent.group(1)) / 12700 - text_width * 0.4) < 1.5,
      "the picture is as wide as the figure says, and as high as the part that is kept makes it")
check(whole == (400, 200), "the file in the Word document is the whole picture: the crop can be changed there, or taken back")
back_c = docxread.read(cropped.read_bytes(), "cropped.docx")
fig_c = next(n for n in richdoc.parse(back_c["html"]).walk() if n.tag == "figure")
check(fig_c.attrs.get("data-crop") == "25 10 25 0" and fig_c.attrs.get("data-width") == "40"
      and Image.open(io.BytesIO(back_c["pictures"]["image1.png"])).size == (400, 200),
      "read back, the figure has the same crop and the same width, and its picture is whole")
check("data-crop" not in back["html"] and "srcRect" not in zipfile.ZipFile(out).read("word/document.xml").decode("utf-8"),
      "a picture that is not cropped carries no crop, in the document or in the Word file")

print("\n== 1c. A picture the text flows around")
WRAPPED = "".join(f'<figure data-id="w{i}" data-width="40" data-wrap="{wrap}"><img src="figures/plot.png"><figcaption>Wrapped {wrap}.</figcaption></figure>\n'
                  f'<p data-id="wp{i}">Text that flows.</p>\n' for i, wrap in enumerate(("left", "right", "both")))
wrapped = T / "wrapped.docx"
docxwrite.write(wrapped, richdoc.parse(WRAPPED), PAGE, "Wrapped", files=lambda src: PIC if src == "figures/plot.png" else None)
wxml = zipfile.ZipFile(wrapped).read("word/document.xml").decode("utf-8")
frames = re.findall(r'<w:framePr [^>]*w:wrap="around"[^>]*w:xAlign="(\w+)"', wxml)
check(frames == ["left", "left", "right", "right", "center", "center"],
      f"the export frames a wrapped picture and its caption at the left, at the right, or in the middle for text on both sides ({frames})")
back_w = [n.attrs.get("data-wrap") for n in richdoc.parse(docxread.read(wrapped.read_bytes(), "wrapped.docx")["html"]).walk() if n.tag == "figure"]
check(back_w == ["left", "right", "both"], f"read back, each picture has its wrapping again ({back_w})")

print("\n== 2. What Word writes that the writer does not")
NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
      'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"')


def run(text: str, pr: str = "") -> str:
    return f'<w:r>{"<w:rPr>" + pr + "</w:rPr>" if pr else ""}<w:t xml:space="preserve">{text}</w:t></w:r>'


def field(code: str, shown: str) -> str:
    return (f'<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve">{code[:12]}</w:instrText></w:r>'
            f'<w:r><w:instrText xml:space="preserve">{code[12:]}</w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>{shown}'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def docx(body: str, parts: dict[str, str] | None = None, sect: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {NS}><w:body>{body}<w:sectPr>{sect}<w:pgSz w:w="12240" w:h="15840"/>'
                                        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body></w:document>')
        for name, xml in (parts or {}).items():
            z.writestr(name, xml if xml.startswith("<?xml") else f'<?xml version="1.0"?>{xml}')
    return buf.getvalue()


STYLES = f'''<w:styles {NS}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:asciiTheme="minorHAnsi" w:hAnsiTheme="minorHAnsi"/><w:sz w:val="22"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="160" w:line="259" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Heading4"><w:name w:val="heading 4"/><w:basedOn w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="MyHead"><w:name w:val="My Section"/><w:basedOn w:val="Heading2"/></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:rPr><w:b/><w:sz w:val="26"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="BodyText"><w:name w:val="Body Text"/><w:basedOn w:val="Normal"/><w:pPr><w:ind w:firstLine="720"/><w:jc w:val="both"/></w:pPr><w:rPr><w:i/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="BodyTight"><w:name w:val="Body Tight"/><w:basedOn w:val="BodyText"/><w:pPr><w:spacing w:after="0"/></w:pPr></w:style>
<w:style w:type="paragraph" w:styleId="ListBullet"><w:name w:val="List Bullet"/><w:basedOn w:val="Normal"/><w:pPr><w:numPr><w:numId w:val="2"/></w:numPr></w:pPr></w:style>
<w:style w:type="character" w:styleId="Strong"><w:name w:val="Strong"/><w:rPr><w:b/></w:rPr></w:style>
<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/><w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr></w:style></w:styles>'''
THEME = ('<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:themeElements><a:fontScheme name="x"><a:majorFont><a:latin typeface="Calibri Light"/>'
         '</a:majorFont><a:minorFont><a:latin typeface="Calibri"/></a:minorFont></a:fontScheme></a:themeElements></a:theme>')
NUMBERING = f'''<w:numbering {NS}><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/></w:lvl><w:lvl w:ilvl="1"><w:numFmt w:val="lowerLetter"/></w:lvl></w:abstractNum>
<w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl></w:abstractNum>
<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num><w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num></w:numbering>'''
RELS = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId9" Type="x/hyperlink" Target="https://example.org/a" TargetMode="External"/>'
        '<Relationship Id="rId10" Type="x/footer" Target="footer1.xml"/></Relationships>')
ZOTERO = 'ADDIN ZOTERO_ITEM CSL_CITATION {"citationItems":[{"itemData":{"DOI":"10.1/x","title":"A paper"}}]}'


def numbered(text: str, num: int, level: int) -> str:
    return f'<w:p><w:pPr><w:numPr><w:ilvl w:val="{level}"/><w:numId w:val="{num}"/></w:numPr></w:pPr>{run(text)}</w:p>'


BODY = (
    f'<w:p><w:pPr><w:pStyle w:val="MyHead"/></w:pPr>{run("A heading by a style of the author", "<w:b/><w:i/>")}</w:p>'
    f'<w:p><w:pPr><w:pStyle w:val="Heading4"/></w:pPr>{run("A fourth-level heading")}</w:p>'
    f'<w:p><w:pPr><w:pStyle w:val="BodyTight"/><w:ind w:left="360"/></w:pPr>{run("Kept ")}<w:ins w:id="1" w:author="Ann" w:date="2026-01-02T00:00:00Z">{run("inserted ")}</w:ins>'
    f'<w:del w:id="2" w:author="Ann" w:date="2026-01-02T00:00:00Z"><w:r><w:delText>deleted </w:delText></w:r></w:del>'
    f'<w:commentRangeStart w:id="0"/>{run("text", "<w:rStyle w:val=" + chr(34) + "Strong" + chr(34) + "/>")}<w:commentRangeEnd w:id="0"/>'
    f'<w:r><w:commentReference w:id="0"/></w:r>{run(" as cited ")}{field(ZOTERO, run("(Smith 2020)"))}{run(" and ")}'
    f'{field("HYPERLINK " + chr(34) + "https://example.org/f" + chr(34), run("a field link", "<w:rStyle w:val=" + chr(34) + "Hyperlink" + chr(34) + "/>"))}'
    f'{run(", ")}<w:hyperlink r:id="rId9">{run("a link", "<w:rStyle w:val=" + chr(34) + "Hyperlink" + chr(34) + "/>")}</w:hyperlink>'
    f'{run(", marked", "<w:highlight w:val=" + chr(34) + "yellow" + chr(34) + "/>")}{run(" x", "<w:b w:val=" + chr(34) + "0" + chr(34) + "/><w:i w:val=" + chr(34) + "0" + chr(34) + "/>")}'
    '<m:oMath><m:r><m:t>E=mc2</m:t></m:r></m:oMath><w:r><w:endnoteReference w:id="1"/></w:r></w:p>'
    + numbered("one", 1, 0) + numbered("one a", 1, 1) + numbered("two", 1, 0)
    + f'<w:p><w:pPr><w:pStyle w:val="ListBullet"/></w:pPr>{run("a bullet by its style")}</w:p>'
    + f'<w:sdt><w:sdtContent><w:p>{run("Inside a content control.")}</w:p></w:sdtContent></w:sdt>'
    + f'<w:p><w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wps:txbx><w:txbxContent><w:p>{run("In a text box.")}</w:p></w:txbxContent></wps:txbx></w:drawing>'
      f'</mc:Choice><mc:Fallback><w:pict><w:txbxContent><w:p>{run("In a text box.")}</w:p></w:txbxContent></w:pict></mc:Fallback></mc:AlternateContent></w:r>{run("Beside the box.")}</w:p>'
    + f'<w:p><w:pPr><w:pStyle w:val="TOC1"/></w:pPr>{field("TOC " + chr(92) + "o", run("Introduction ..... 1"))}</w:p>'
    + '<w:tbl><w:tblGrid><w:gridCol w:w="2880"/><w:gridCol w:w="1440"/></w:tblGrid>'
      f'<w:tr><w:trPr><w:tblHeader/></w:trPr><w:tc><w:tcPr><w:vMerge w:val="restart"/></w:tcPr><w:p>{run("Tall")}</w:p></w:tc><w:tc><w:p>{run("a")}</w:p></w:tc></w:tr>'
      f'<w:tr><w:tc><w:tcPr><w:vMerge/></w:tcPr><w:p/></w:tc><w:tc><w:p>{run("b")}</w:p><w:tbl><w:tr><w:tc><w:p>{run("in")}</w:p></w:tc><w:tc><w:p>{run("side")}</w:p></w:tc></w:tr></w:tbl></w:tc></w:tr></w:tbl>'
    + f'<w:p><w:pPr><w:pStyle w:val="Caption"/></w:pPr>{run("Table 1. A caption with no picture.")}</w:p>'
    + f'<w:p><w:pPr><w:pageBreakBefore/></w:pPr>{run("On a new page.")}</w:p>')
PARTS = {"word/styles.xml": STYLES, "word/theme/theme1.xml": THEME, "word/numbering.xml": NUMBERING, "word/_rels/document.xml.rels": RELS,
         "word/comments.xml": f'<w:comments {NS}><w:comment w:id="0" w:author="Ann"><w:p>{run("Check this.")}</w:p></w:comment></w:comments>',
         "word/endnotes.xml": f'<w:endnotes {NS}><w:endnote w:type="separator" w:id="-1"><w:p/></w:endnote><w:endnote w:id="1"><w:p><w:r><w:endnoteRef/></w:r>{run(" An endnote.")}</w:p></w:endnote></w:endnotes>',
         "word/footer1.xml": f'<w:ftr {NS}><w:p><w:pPr><w:jc w:val="right"/></w:pPr>{run("Page ")}{field("PAGE", run("2"))}{run(" of ")}{field("NUMPAGES", run("9"))}</w:p></w:ftr>',
         "docProps/core.xml": '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>From the properties</dc:title></cp:coreProperties>'}
found_pandoc = programs.pandoc
programs.pandoc = lambda: None  # without Pandoc Word's equations stay their plain text (test_equations.py reads them as equations)
try:
    got = docxread.read(docx(BODY, PARTS, '<w:footerReference w:type="default" r:id="rId10"/><w:cols w:num="2"/>'), "a_draft.docx")
finally:
    programs.pandoc = found_pandoc
root = richdoc.parse(got["html"])
tops = [n for n in root.children if isinstance(n, richdoc.Node)]
check([n.tag for n in tops[:2]] == ["h2", "h3"] and not any(c.tag == "strong" for c in tops[0].walk()) and any(c.tag == "em" for c in tops[0].walk())
      and got["title"] == "From the properties",
      "a style based on Heading 2 makes a second-level heading, a fourth level becomes the third; a heading's own bold is the writer's, its italic is kept; "
      "with no Title paragraph the title is the file's own")
para = tops[2]
words = richdoc.inline_text(para)
check(para.style() == {"text-align": "justify", "margin-left": "18pt", "text-indent": "36pt", "margin-bottom": "0pt"}
      and words.startswith("Kept inserted text as cited (Smith 2020) and a field link, a link, marked x") and "deleted" not in words and "ZOTERO" not in words
      and "E=mc2" in words,
      "a style's formatting is read through the styles it is based on and the paragraph's own; an insertion is kept, a deletion dropped, a field shows its "
      "result and never its code")
links = [(richdoc.inline_text(a), a.attrs["href"]) for a in para.walk() if a.tag == "a"]
plain = [n for n in para.walk() if n.tag == "span" and "background" in n.attrs.get("style", "")]
check(links == [("a field link", "https://example.org/f"), ("a link", "https://example.org/a")] and "0563c1" not in got["html"].lower() and "<u>" not in richdoc.serialize(para)
      and any(richdoc.inline_text(n) == "text" for n in para.walk() if n.tag == "strong") and len(plain) == 1
      and [richdoc.inline_text(n) for n in para.walk() if n.tag == "em"][-1].endswith(", marked") and richdoc.inline_text(next(n for n in para.walk() if richdoc.is_note(n))).strip() == "An endnote.",
      "links come from a relationship and from a HYPERLINK field, without Word's blue; a character style gives bold; a toggle set to 0 turns the style's italic off; "
      "an endnote becomes a footnote")
ol = next(n for n in tops if n.tag == "ol")
ul = next(n for n in tops if n.tag == "ul")
check([richdoc.inline_text(li.children[0]).strip() for li in ol.children if isinstance(li, richdoc.Node)] == ["one", "two"]
      and richdoc.inline_text(next(n for n in ol.walk() if n.tag == "ol" and n is not ol)).strip() == "one a" and richdoc.inline_text(ul).strip() == "a bullet by its style",
      "numbered and bulleted lists are told apart by the numbering part, nested by level, and found when the list is the style's")
order = [richdoc.inline_text(n).strip() for n in tops if n.tag == "p"]
boxes = [n for n in tops if richdoc.is_text_box(n)]
beside = next(i for i, n in enumerate(tops) if n.tag == "p" and richdoc.inline_text(n).strip() == "Beside the box.")
check("Inside a content control." in order and len(boxes) == 1 and tops[beside + 1] is boxes[0] and "In a text box." not in order
      and [richdoc.inline_text(n).strip() for n in boxes[0].children if isinstance(n, richdoc.Node)] == ["In a text box."]
      and not any("Introduction ....." in o for o in order),
      "a content control's text is read, a text box becomes a data-text-box div after the paragraph it was anchored in (once), a table of contents is left out")
table = next(n for n in tops if n.tag == "table")
cells = [(c.tag, c.attrs.get("rowspan"), c.attrs.get("colwidth"), [richdoc.inline_text(p).strip() for p in c.find("p")]) for c in table.walk() if c.tag in ("td", "th")]
check(cells == [("th", "2", "192", ["Tall"]), ("th", None, "96", ["a"]), ("td", None, "96", ["b", "in | side"])]
      and next(n for n in tops if n.attrs.get("data-style") == "caption") is not None
      and tops[-2].attrs.get("data-page-break") == "true" and richdoc.inline_text(tops[-1]) == "On a new page.",
      "a cell merged downwards, a header row, column widths, a table inside a table as a line of text, a caption on its own, a page break before a paragraph")
check(got["page"]["font"] == "Calibri" and got["page"]["font_size"] == 11.0 and got["page"]["line_spacing"] == 1.08 and got["page"]["space_after"] == 8.0
      and got["page"]["size"] == "letter" and got["page"]["page_number"] == {"place": "footer", "align": "right", "format": "of"},
      "the body font comes from the theme, the size and spacing from the document's defaults, the page number from the footer's fields")
said = " ".join(got["notes"])
check(all(x in said for x in ("1 insertions kept, 1 deletions dropped", "1 comments were left out", "1 citations from a reference manager", "1 equations became plain text",
                              "1 text boxes kept as text boxes.", "table of contents was left out", "1 endnotes became footnotes",
                              "1 tables inside tables", "columns")),
      f"everything that was not carried over as it was is said: {len(got['notes'])} notes")

print("\n== 3. A document made from a Word file")
made = docs.import_word("C:\\\\somewhere\\\\My draft (v2).docx", out.read_bytes())
folder = Path(made["path"])
meta = json.loads((folder / "document.json").read_text(encoding="utf-8"))
check(made["id"] == "arousal-and-sound" and made["title"] == "Arousal and sound" and (folder / "imported" / "My draft (v2).docx").read_bytes() == out.read_bytes()
      and (folder / "figures" / "image1.png").is_file() and made["figures"] == ["image1.png"] and meta["imported_from"] == "My draft (v2).docx"
      and made["imported"] == {"file": "My draft (v2).docx", "notes": [], "pictures": 1},
      "the document is named by its title, its pictures are in figures/, and the Word file is kept beside it")
check(made["page"]["size"] == "a4" and made["page"]["orientation"] == "landscape" and made["page"]["font"] == "Georgia"
      and made["page"]["margins"]["left"] == 90.0 and made["page"]["unit"] == PAGE["unit"] and made["page"]["header"]["right"] == "Draft"
      and [d["id"] for d in docs.listing()] == ["arousal-and-sound"] and docs.listing()[0]["words"] > 30,
      "its page setup is the Word file's, what the file does not say keeps the writer's default, and it is listed with the others")
again = docs.import_word("My draft (v2).docx", out.read_bytes())
exported = docs.export(again["id"], "docx")
second = docxread.read((Path(again["path"]) / exported["file"]).read_bytes()) if "file" in exported else {"html": ""}
check(again["id"] == "arousal-and-sound-2" and [n.tag for n in richdoc.parse(second["html"]).children if isinstance(n, richdoc.Node)] == tags
      and second.get("page", {}).get("margins") == made["page"]["margins"],
      "a second import of the same file is a second document; exported to Word and read again, it is the same document")
errors = []
for name, data in (("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 64), ("notes.docx", b"just text"), ("empty.docx", b""),
                   ("sheet.docx", docx("")[:0] or io.BytesIO().getvalue())):
    try:
        if name == "sheet.docx":
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("xl/workbook.xml", "<x/>")
            data = buf.getvalue()
        docs.import_word(name, data)
        errors.append("")
    except DocumentError as exc:
        errors.append(str(exc))
check("save it as a Word Document (.docx)" in errors[0] and "not a Word document" in errors[1] and "empty" in errors[2] and "word/document.xml" in errors[3]
      and len(docs.listing()) == 2,
      "an old .doc, a file that is not a Word file, an empty one and another Office file are each refused with what they are, and make no document")

print("\n== 4. A file Microsoft Word saved")
WORD = r"""
$doc = $word.Documents.Add()
$sel = $word.Selection
$sel.Style = $doc.Styles.Item(-63); $sel.TypeText('A title from Word'); $sel.TypeParagraph()
$sel.Style = $doc.Styles.Item(-2); $sel.TypeText('Background'); $sel.TypeParagraph()
$sel.Style = $doc.Styles.Item(-1)
$sel.TypeText('Word wrote this, with '); $sel.Font.Bold = 1; $sel.TypeText('bold'); $sel.Font.Bold = 0; $sel.TypeText(' and ')
$sel.Font.Italic = 1; $sel.TypeText('italic'); $sel.Font.Italic = 0; $sel.TypeText(' words.')
[void]$doc.Footnotes.Add($sel.Range, [Type]::Missing, 'A footnote Word made.')
$sel.EndKey(6) | Out-Null; $sel.TypeParagraph()
$sel.Range.ListFormat.ApplyBulletDefault(); $sel.TypeText('first bullet'); $sel.TypeParagraph(); $sel.TypeText('second bullet'); $sel.TypeParagraph()
$sel.Range.ListFormat.RemoveNumbers()
$t = $doc.Tables.Add($sel.Range, 2, 2); $t.Cell(1,1).Range.Text = 'r1c1'; $t.Cell(1,2).Range.Text = 'r1c2'; $t.Cell(2,1).Range.Text = 'r2c1'; $t.Cell(2,2).Range.Text = 'r2c2'
$doc.PageSetup.LeftMargin = 90; $doc.PageSetup.RightMargin = 90
$doc.SaveAs2($env:LW_OUT, 16); $doc.Close($false)
"""
by_word = T / "from-word.docx"
problem = Documents._word(WORD, {"out": str(by_word)}) if os.name == "nt" else "not on Windows"  # ($env:LW_OUT in the script)
if problem or not by_word.is_file():
    print(f"  skipped: Microsoft Word did not write the file ({(problem or 'no file')[:160]})")
else:
    real = docs.import_word(by_word.name, by_word.read_bytes())
    root = richdoc.parse(real["html"])
    tops = [n for n in root.children if isinstance(n, richdoc.Node)]
    words = richdoc.plain_text(root)
    cells = [richdoc.inline_text(c).strip() for c in root.walk() if c.tag in ("td", "th")]
    check(real["title"] == "A title from Word" and tops[0].attrs.get("data-style") == "title" and tops[1].tag == "h1" and richdoc.inline_text(tops[1]) == "Background"
          and "Word wrote this, with bold and italic words." in " ".join(words.split())
          and [richdoc.inline_text(n) for n in root.walk() if n.tag == "strong"] == ["bold"] and [richdoc.inline_text(n) for n in root.walk() if n.tag == "em"] == ["italic"],
          "Word's own file: the title, a heading, and a sentence with one bold and one italic word")
    check([richdoc.inline_text(n).strip() for n in root.walk() if richdoc.is_note(n)] == ["A footnote Word made."]
          and [richdoc.inline_text(li).strip() for li in next(n for n in root.walk() if n.tag == "ul").children if isinstance(li, richdoc.Node)] == ["first bullet", "second bullet"]
          and cells == ["r1c1", "r1c2", "r2c1", "r2c2"] and real["page"]["margins"]["left"] == 90.0 and real["page"]["margins"]["right"] == 90.0
          and real["page"]["font"] and real["page"]["size"] in ("letter", "a4"),
          f"its footnote, its bulleted list, its table and its margins ({real['page']['font']} {real['page']['font_size']} pt; notes: {real['imported']['notes']})")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
shutil.rmtree(T, ignore_errors=True)
sys.exit(0 if passed == len(RESULTS) else 1)

"""Tests for text boxes in the document model (richdoc.py), in an agent's edits and outline (documents.py), and in Word (docxwrite.py, docxread.py).
Run:  litwik's Python:  python tests/test_textboxes.py
Needs Pandoc (programs.pandoc(): on PATH, or litwik's own) for Markdown that gives a list; a missing Pandoc fails the
script. The documents are made in a temp wiki with no knowledge base. Exit code 0 when every check passes.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

T = Path(tempfile.mkdtemp(prefix="litwik_textboxes_test_"))
ROOT = T / "wiki"
os.environ.update({"LITWIK_WIKI": str(ROOT), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1"})
for name in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(name, None)
for sub in ("raw/papers", "wiki/sources", "kb"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "tb"\ntitle = "Text boxes test"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")

from litwik import config, documents, programs, richdoc  # noqa: E402

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


PANDOC = programs.pandoc()
check(PANDOC, f"Pandoc is found ({PANDOC})")
DOCS: list = []


def docs() -> documents.Documents:
    if not DOCS:
        DOCS.append(documents.Documents(config.load(config.find(str(ROOT)))))
    return DOCS[0]


def outline_of(doc: str) -> list[dict]:
    return docs().outline(doc)["blocks"]


def root_of(doc: str) -> richdoc.Node:
    return richdoc.parse(docs().get(doc)["html"])


def tops(root: richdoc.Node) -> list[richdoc.Node]:
    return [c for c in root.children if isinstance(c, richdoc.Node)]


def refused(doc: str, ops: list) -> str:
    try:
        docs().edit(doc, ops)
    except documents.DocumentError as exc:
        return str(exc)
    return ""


def test_box_storage_roundtrip() -> None:
    text = ('<div data-text-box="true" data-id="t1" data-width="40" data-align="right" data-border="none">'
            '<div data-id="e1" data-math-display="x"></div></div>')
    first = richdoc.serialize(richdoc.parse(text))
    second = richdoc.serialize(richdoc.parse(first))
    root = richdoc.parse(second)
    box = tops(root)[0] if tops(root) else None
    check(first == second == text + "\n",
          f"a box holding one display equation reads and writes back as given, twice ({first!r}, {second!r})")
    check(box is not None and richdoc.is_text_box(box) and len(box.children) == 1 and richdoc.is_display_math(box.children[0]),
          f"the box holds 1 child, the equation ({box and box.children})")
    check(box is not None and box.attrs == {"data-text-box": "true", "data-id": "t1", "data-width": "40", "data-align": "right", "data-border": "none"},
          f"the box keeps its attributes ({box and box.attrs})")


def test_agent_box_ops() -> None:
    doc = docs().create("Box ops")["id"]
    docs().edit(doc, [{"op": "box", "after": "end", "markdown": "One.\n\nTwo."}])
    blocks = outline_of(doc)
    inside = [b for b in blocks if b.get("box")]
    check(len(inside) == 2 and all(b["kind"] == "paragraph" for b in inside) and inside[0]["box"] == inside[1]["box"]
          and [b["text"] for b in inside] == ["One.", "Two."], f"the outline shows two paragraph entries with the same box id ({blocks})")
    check(all("box" not in b for b in blocks if b not in inside), "entries outside a box have no box key")
    boxes = [n for n in root_of(doc).walk() if richdoc.is_text_box(n)]
    check(len(boxes) == 1 and boxes[0].attrs.get("data-width") == "50" and "data-border" not in boxes[0].attrs
          and "data-align" not in boxes[0].attrs and "data-wrap" not in boxes[0].attrs,
          f"the new box is 50 wide, centred, not wrapped, with a border ({boxes and boxes[0].attrs})")
    if not inside or not boxes:
        return
    box_id = inside[0]["box"]
    check(boxes[0].attrs.get("data-id") == box_id, "the outline's box id is the box's data-id")
    ids = [b["id"] for b in inside]
    docs().edit(doc, [{"op": "box", "box": box_id, "width": 30, "align": "right", "border": False}])
    box = next(n for n in root_of(doc).walk() if richdoc.is_text_box(n))
    check(box.attrs.get("data-width") == "30" and box.attrs.get("data-align") == "right" and box.attrs.get("data-border") == "none",
          f'the settings op gives data-width="30" data-align="right" data-border="none" ({box.attrs})')
    docs().edit(doc, [{"op": "box", "box": box_id, "wrap": "left"}])
    box = next(n for n in root_of(doc).walk() if richdoc.is_text_box(n))
    check(box.attrs.get("data-wrap") == "left" and "data-align" not in box.attrs and box.attrs.get("data-width") == "30"
          and box.attrs.get("data-border") == "none", f"a wrap drops the align and leaves the other settings ({box.attrs})")
    docs().edit(doc, [{"op": "unbox", "box": box_id}])
    root = root_of(doc)
    paras = [n for n in tops(root) if n.tag == "p" and n.attrs.get("data-id") in ids]
    check(not any(richdoc.is_text_box(n) for n in root.walk()), "unbox leaves no box")
    check([n.attrs.get("data-id") for n in paras] == ids and [richdoc.inline_text(n) for n in paras] == ["One.", "Two."],
          f"unbox gives two root <p> with the ids they had in the box, texts One. and Two. ({[richdoc.serialize(n, False) for n in paras]})")


def test_agent_box_from_blocks() -> None:
    doc = docs().create("Box from blocks")["id"]
    docs().save(doc, '<p data-id="a">A</p>\n<p data-id="b">B</p>\n<p data-id="c">C</p>\n', None)
    docs().edit(doc, [{"op": "box", "blocks": ["a", "b"]}])
    kids = tops(root_of(doc))
    held = [n.attrs.get("data-id") for n in kids[0].children if isinstance(n, richdoc.Node)] if kids else []
    check(len(kids) == 2 and richdoc.is_text_box(kids[0]) and held == ["a", "b"] and kids[1].attrs.get("data-id") == "c",
          f"the root holds a box with a and b, then c ({[richdoc.serialize(n, False) for n in kids]})")
    docs().edit(doc, [{"op": "insert", "after": "b", "markdown": "D"}])
    kids = tops(root_of(doc))
    inner = [n for n in kids[0].children if isinstance(n, richdoc.Node)] if kids else []
    check(len(kids) == 2 and [n.attrs.get("data-id") for n in inner][:2] == ["a", "b"] and len(inner) == 3
          and richdoc.inline_text(inner[2]) == "D", f"a paragraph inserted after b goes into the box after b ({[richdoc.serialize(n, False) for n in kids]})")
    new = inner[2].attrs.get("data-id") if len(inner) == 3 else ""
    docs().edit(doc, [{"op": "delete", "block": "a"}, {"op": "delete", "block": "b"}, {"op": "delete", "block": new}])
    root = root_of(doc)
    check(not any(richdoc.is_text_box(n) for n in root.walk()) and [n.attrs.get("data-id") for n in tops(root)] == ["c"],
          f"deleting what the box holds leaves no box ({richdoc.serialize(root)!r})")


def test_agent_box_refusals() -> None:
    doc = docs().create("Box refusals")["id"]
    docs().save(doc, '<p data-id="a">A</p>\n<p data-id="b">B</p>\n<p data-id="c">C</p>\n', None)
    before = docs().get(doc)["html"]
    said = refused(doc, [{"op": "box", "after": "end", "markdown": "- item"}])
    check("a text box holds paragraphs and equations only" in said, f"a box of a list is refused ({said})")
    check(docs().get(doc)["html"] == before, "the refused op leaves the draft unchanged")
    said = refused(doc, [{"op": "box", "blocks": ["a", "c"]}])
    check("name consecutive paragraphs or equations outside lists, tables and boxes" in said, f"blocks that are not consecutive are refused ({said})")
    said = refused(doc, [{"op": "box", "after": "end", "blocks": ["a"]}])
    check("a box op names one of after, blocks or box" in said, f"a box op naming both after and blocks is refused ({said})")
    docs().edit(doc, [{"op": "box", "blocks": ["b"]}])
    box_id = next(n.attrs["data-id"] for n in root_of(doc).walk() if richdoc.is_text_box(n))
    said = refused(doc, [{"op": "replace", "block": box_id, "markdown": "New."}])
    check("name a paragraph or equation inside the box" in said, f"replace naming a box id is refused ({said})")
    said = refused(doc, [{"op": "box", "box": box_id, "width": "wide"}])
    check("width is a whole number" in said, f"a width that is not a whole number is refused ({said})")
    check(docs().get(doc)["html"].count('data-text-box="true"') == 1, "the refusals left the one box as it was")
    for selector in ("blocks", "box"):
        said = refused(doc, [{"op": "box", "after": "end", "markdown": "X.", selector: None}])
        check("a box op names one of after, blocks or box" in said, f"a box op with after and a null {selector} is refused ({said})")
    check(docs().get(doc)["html"].count('data-text-box="true"') == 1, "the null-selector refusals added no box")


def test_unbox_keeps_text() -> None:
    doc = docs().create("Unbox text")["id"]
    docs().save(doc, '<div data-text-box="true" data-id="t"><p data-id="a">A</p>Important words.</div>\n', None)
    docs().edit(doc, [{"op": "unbox", "box": "t"}])
    html = docs().get(doc)["html"]
    check("Important words." in html and 'data-id="a"' in html and "data-text-box" not in html,
          f"unbox keeps text held directly in the box, and the paragraph ({html!r})")


def test_unknown_wrap_keeps_align() -> None:
    doc = docs().create("Unknown wrap")["id"]
    docs().save(doc, '<div data-text-box="true" data-id="t" data-wrap="unknown" data-align="right"><p data-id="a">A</p></div>\n', None)
    docs().edit(doc, [{"op": "box", "box": "t", "border": False}])
    box = next(n for n in root_of(doc).walk() if richdoc.is_text_box(n))
    check(box.attrs.get("data-align") == "right" and box.attrs.get("data-border") == "none",
          f"an unknown wrap value is no wrap: a border edit keeps the align ({box.attrs})")


def test_delete_keeps_loose_box_text() -> None:
    doc = docs().create("Delete loose text")["id"]
    docs().save(doc, '<div data-text-box="true" data-id="t"><p data-id="a">A</p>Important words.</div>\n', None)
    docs().edit(doc, [{"op": "delete", "block": "a"}])
    html = docs().get(doc)["html"]
    check("Important words." in html, f"deleting the last paragraph keeps text held directly in the box ({html!r})")


def test_markdown_box_html_refused() -> None:
    doc = docs().create("Raw box")["id"]
    docs().save(doc, '<ul><li><p data-id="a">A</p></li></ul>\n', None)
    try:
        docs().edit(doc, [{"op": "replace", "block": "a", "markdown": '<div data-text-box="true"><p>x</p></div>'}])
        said = ""
    except documents.DocumentError as exc:
        said = str(exc)
    check("box operation" in said and "data-text-box" not in docs().get(doc)["html"],
          f"a raw box div in Markdown is refused and the list is unchanged ({said})")


# ------------------------------------------------------------------------------------------ boxes in Word (docxwrite.py)
# The draft's page is the writer's default, Letter with 72 pt side margins: the text is 468 pt (9360 twips) wide.
def document_xml(path) -> str:
    import zipfile

    with zipfile.ZipFile(path) as z:
        return z.read("word/document.xml").decode("utf-8")


def paragraphs_of(xml: str) -> list[str]:
    import re

    return re.findall(r"<w:p>.*?</w:p>", xml, re.S)


def exported(title: str, html_text: str) -> list[str]:
    """The paragraphs of the Word file a draft with this HTML exports to."""
    doc = docs().create(title)["id"]
    docs().save(doc, html_text, None)
    return paragraphs_of(document_xml(docs().export(doc)["file"]))


def test_export_box_frame() -> None:
    import re

    paras = exported("Box frame", '<p>Before.</p>\n<div data-text-box="true" data-width="50" data-align="right"><p>One.</p><p>Two.</p></div>\n'
                                  '<p>After.</p>\n')
    framed = [p for p in paras if "<w:framePr" in p]
    frames = [re.search(r"<w:framePr [^>]*/>", p).group(0) for p in framed]
    check(len(framed) == 2, f"exactly 2 paragraphs have a w:framePr ({len(framed)})")
    check(len(frames) == 2 and frames[0] == frames[1] and 'w:w="4680"' in frames[0] and 'w:xAlign="right"' in frames[0]
          and 'w:wrap="notBeside"' in frames[0], f"the two w:framePr are the same, w:w 4680, xAlign right, wrap notBeside ({frames})")
    check(len(framed) == 2 and all("<w:pBdr>" in p for p in framed), "both framed paragraphs hold a w:pBdr")
    outside = [p for p in paras if "Before." in p or "After." in p]
    check(len(outside) == 2 and not any("<w:framePr" in p for p in outside), "Before. and After. have no w:framePr")


def test_export_box_no_border_wrap() -> None:
    paras = exported("Box wrap", '<div data-text-box="true" data-width="50" data-wrap="left" data-border="none"><p>Words.</p>'
                                 '<div data-math-display="x"></div></div>\n')
    framed = [p for p in paras if "<w:framePr" in p]
    check(len(framed) == 2 and all('w:wrap="around"' in p and 'w:xAlign="left"' in p and 'w:w="4680"' in p for p in framed),
          f"both paragraphs carry w:wrap around, w:xAlign left, w:w 4680 ({framed})")
    check(not any("<w:pBdr>" in p for p in framed), "no w:pBdr")
    eq = [p for p in framed if "(1)" in p]
    check(len(eq) == 1 and '<w:tab w:val="center" w:pos="2340"/>' in eq[0] and '<w:tab w:val="right" w:pos="4680"/>' in eq[0],
          f"the numbered equation's tab stops are at 2340 and 4680 ({eq})")


def test_review_box_paragraph() -> None:
    import io
    import zipfile

    doc = docs().create("Review a box")["id"]
    docs().save(doc, '<div data-text-box="true" data-id="t1" data-width="50"><p data-id="p1">The cat sat.</p></div>\n', None)
    sent = docs().send(doc)["path"]
    xml = document_xml(sent)
    source = docs().folder(doc) / "reviews" / "round-1" / "sent.docx"
    out = io.BytesIO()
    with zipfile.ZipFile(source) as z, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as w:
        for name in z.namelist():
            w.writestr(name, xml.replace("cat", "dog").encode("utf-8") if name == "word/document.xml" else z.read(name))
    items = docs().receive(doc, 1, "back.docx", out.getvalue())["returned"][-1]["items"]
    check(len(items) == 1 and items[0].get("unit") == "p1", f"one item, for block p1 ({items})")
    if len(items) != 1:
        return
    got = docs().decide(doc, 1, 0, items[0]["id"], "accept")
    root = root_of(doc)
    box = next((n for n in root.walk() if richdoc.is_text_box(n)), None)
    held = [n for n in box.children if isinstance(n, richdoc.Node)] if box is not None else []
    check(got.get("outcome") == "accepted" and len(held) == 1 and held[0].attrs.get("data-id") == "p1" and richdoc.inline_text(held[0]) == "The dog sat.",
          f"accepting leaves p1 in the box, text The dog sat. ({got.get('outcome')}, {richdoc.serialize(root)!r})")


# ------------------------------------------------------------------------------------------ boxes from Word (docxread.py)
def held_texts(box: richdoc.Node) -> list[str]:
    return [richdoc.inline_text(n) for n in box.children if isinstance(n, richdoc.Node)]


def box_attrs(box: richdoc.Node) -> dict:
    return {k: v for k, v in box.attrs.items() if k != "data-id"}


def test_import_box_round_trip() -> None:
    from litwik import docxread

    doc = docs().create("Box round trip")["id"]
    docs().save(doc, '<div data-text-box="true" data-width="40" data-wrap="right"><p>One.</p><p>Two.</p></div>\n<p>Between.</p>\n'
                     '<div data-text-box="true" data-width="60" data-align="left" data-border="none"><p>Three.</p></div>\n'
                     '<div data-text-box="true" data-width="50"><p></p></div>\n', None)
    with open(docs().export(doc)["file"], "rb") as f:
        got = docxread.read(f.read(), "box.docx")
    root = richdoc.parse(got["html"])
    boxes = [n for n in tops(root) if richdoc.is_text_box(n)]
    check(len(boxes) == 3 and len([n for n in root.walk() if richdoc.is_text_box(n)]) == 3, f"three boxes, all at the top level ({got['html']!r})")
    if len(boxes) != 3:
        return
    check(box_attrs(boxes[0]) == {"data-text-box": "true", "data-width": "40", "data-wrap": "right"} and held_texts(boxes[0]) == ["One.", "Two."],
          f"the first box is 40 wide, wrapped right, holding One. and Two. ({box_attrs(boxes[0])}, {held_texts(boxes[0])})")
    check(box_attrs(boxes[1]) == {"data-text-box": "true", "data-width": "60", "data-align": "left", "data-border": "none"}
          and held_texts(boxes[1]) == ["Three."], f"the second box is 60 wide, at the left, without a border, holding Three. ({box_attrs(boxes[1])}, {held_texts(boxes[1])})")
    third = [n for n in boxes[2].children if isinstance(n, richdoc.Node)]
    check(box_attrs(boxes[2]) == {"data-text-box": "true", "data-width": "50"} and [n.tag for n in third] == ["p"] and richdoc.inline_text(third[0]) == ""
          and "<hr" not in got["html"], f"the third box holds one empty paragraph, and there is no rule ({richdoc.serialize(boxes[2])!r})")
    between = [n for n in tops(root) if n.tag == "p" and richdoc.inline_text(n) == "Between."]
    check(len(between) == 1, "Between. is a paragraph at the top level")
    check("3 text boxes kept as text boxes." in got["notes"], f"the notes say 3 text boxes kept as text boxes. ({got['notes']})")


WORD_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
           'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
           'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"')


def word_p(text: str) -> str:
    return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def test_import_word_text_box() -> None:
    import io
    import zipfile

    from litwik import docxread

    shape = ('<wp:anchor distT="0" distB="0" distL="114300" distR="114300" simplePos="0" relativeHeight="1" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
             '<wp:simplePos x="0" y="0"/><wp:positionH relativeFrom="margin"><wp:align>right</wp:align></wp:positionH>'
             '<wp:positionV relativeFrom="paragraph"><wp:posOffset>0</wp:posOffset></wp:positionV><wp:extent cx="2743200" cy="914400"/>'
             '<wp:wrapSquare wrapText="bothSides"/><wp:docPr id="1" name="Text Box 1"/><a:graphic>'
             '<a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"><wps:wsp><wps:spPr><a:ln w="6350"><a:solidFill/></a:ln></wps:spPr>'
             f'<wps:txbx><w:txbxContent>{word_p("Box one.")}{word_p("Box two.")}<w:tbl><w:tr><w:tc>{word_p("Cell.")}</w:tc></w:tr></w:tbl></w:txbxContent></wps:txbx>'
             '</wps:wsp></a:graphicData></a:graphic></wp:anchor>')
    body = (f'<w:p><w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing>{shape}</w:drawing></mc:Choice><mc:Fallback/></mc:AlternateContent></w:r>'
            '<w:r><w:t>Anchored here.</w:t></w:r></w:p>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {WORD_NS}><w:body>{body}<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
                                        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body></w:document>')
    got = docxread.read(buf.getvalue(), "box.docx")
    root = richdoc.parse(got["html"])
    top = tops(root)
    boxes = [n for n in top if richdoc.is_text_box(n)]
    width = round(100 * 216 / 468.0)  # 2743200 EMU = 216 pt of a 468 pt text width (Letter, 72 pt margins)
    check(len(boxes) == 1 and boxes[0].attrs.get("data-wrap") == "right" and boxes[0].attrs.get("data-width") == str(width)
          and "data-align" not in boxes[0].attrs and held_texts(boxes[0]) == ["Box one.", "Box two."],
          f"one box, wrapped right, {width} wide, holding the two paragraphs ({got['html']!r})")
    if len(boxes) == 1:
        at = top.index(boxes[0])
        check(at + 1 < len(top) and top[at + 1].tag == "table" and "Cell." in richdoc.inline_text(top[at + 1]),
              f"the table follows the box ({[n.tag for n in top]})")
    check("1 text boxes held lists, tables or pictures; those follow their box." in got["notes"], f"the notes say the table follows its box ({got['notes']})")


def word_docx(body: str, files: dict[str, bytes] | None = None) -> bytes:
    """A hand-made .docx with this body on a Letter page with 72 pt margins (468 pt of text width)."""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {WORD_NS} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                                        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                                        f'<w:body>{body}<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
                                        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body></w:document>')
        for name, data in (files or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def word_drawing(cx: int, side: str, wrap: bool, line: str, text: str) -> str:
    """A Word text box's drawing: cx EMU wide at `side`, square wrapping or none, its a:ln as given."""
    return ('<w:drawing><wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="1" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
            f'<wp:simplePos x="0" y="0"/><wp:positionH relativeFrom="margin"><wp:align>{side}</wp:align></wp:positionH>'
            f'<wp:positionV relativeFrom="paragraph"><wp:posOffset>0</wp:posOffset></wp:positionV><wp:extent cx="{cx}" cy="914400"/>'
            + ('<wp:wrapSquare wrapText="bothSides"/>' if wrap else '<wp:wrapTopAndBottom/>')
            + '<wp:docPr id="1" name="Text Box"/><a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
            f'<wps:wsp><wps:spPr>{line}</wps:spPr><wps:txbx><w:txbxContent>{word_p(text)}</w:txbxContent></wps:txbx></wps:wsp>'
            '</a:graphicData></a:graphic></wp:anchor></w:drawing>')


def test_import_two_shapes_own_settings() -> None:
    from litwik import docxread

    # two drawings in one Choice: each box takes its own drawing's width, side and border
    first = word_drawing(1371600, "left", False, '<a:ln><a:noFill/></a:ln>', "First.")    # 108 pt, aligned left, no border
    second = word_drawing(2743200, "right", True, '<a:ln w="6350"><a:solidFill/></a:ln>', "Second.")  # 216 pt, wrapped right, a border
    body = f'<w:p><w:r><mc:AlternateContent><mc:Choice Requires="wps">{first}{second}</mc:Choice><mc:Fallback/></mc:AlternateContent></w:r></w:p>'
    got = docxread.read(word_docx(body), "two.docx")
    boxes = [n for n in tops(richdoc.parse(got["html"])) if richdoc.is_text_box(n)]
    check(len(boxes) == 2, f"two boxes ({got['html']!r})")
    if len(boxes) == 2:
        a, b = box_attrs(boxes[0]), box_attrs(boxes[1])
        check(held_texts(boxes[0]) == ["First."] and a.get("data-width") == str(round(100 * 108 / 468)) and a.get("data-align") == "left"
              and "data-wrap" not in a and a.get("data-border") == "none", f"the first box keeps its own settings ({a})")
        check(held_texts(boxes[1]) == ["Second."] and b.get("data-width") == str(round(100 * 216 / 468)) and b.get("data-wrap") == "right"
              and "data-align" not in b and "data-border" not in b, f"the second box keeps its own settings ({b})")


def test_import_empty_frame_page_break() -> None:
    from litwik import docxread

    body = ('<w:p><w:r><w:t>Before.</w:t></w:r></w:p>'
            '<w:p><w:pPr><w:pageBreakBefore/><w:framePr w:w="4680" w:wrap="around" w:xAlign="right"/>'
            '<w:pBdr><w:top w:val="single" w:sz="4"/><w:left w:val="single" w:sz="4"/><w:bottom w:val="single" w:sz="4"/></w:pBdr></w:pPr></w:p>')
    got = docxread.read(word_docx(body), "empty.docx")
    boxes = [n for n in tops(richdoc.parse(got["html"])) if richdoc.is_text_box(n)]
    check(len(boxes) == 1 and held_texts(boxes[0]) == [""] and "<hr" not in got["html"],
          f"an empty framed paragraph after a page break is one empty box, no rule ({got['html']!r})")
    check("1 text boxes kept as text boxes." in got["notes"], f"the notes count the box ({got['notes']})")


def test_import_framed_picture_note() -> None:
    from litwik import docxread

    pic = ('<w:drawing><wp:inline><wp:extent cx="635000" cy="635000"/><wp:docPr id="2" name="Picture"/><a:graphic>'
           '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:blipFill><a:blip r:embed="rId9"/></pic:blipFill></pic:pic>'
           '</a:graphicData></a:graphic></wp:inline></w:drawing>')
    body = f'<w:p><w:pPr><w:framePr w:w="4680" w:wrap="around" w:xAlign="left"/></w:pPr><w:r><w:t>Words and </w:t></w:r><w:r>{pic}</w:r></w:p>'
    rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/a.png"/></Relationships>')
    got = docxread.read(word_docx(body, {"word/_rels/document.xml.rels": rels, "word/media/a.png": b"\x89PNG\r\n\x1a\n"}), "pic.docx")
    check("<img" in got["html"], f"the picture is kept ({got['html']!r})")
    check("1 text boxes held lists, tables or pictures; those follow their box." in got["notes"],
          f"the notes say the framed box's picture paragraph follows it ({got['notes']})")


def test_import_box_in_table_cell_noted() -> None:
    from litwik import docxread

    # a Word text box and a framed paragraph in one table cell: a box stands at the top level only, so both become
    # paragraphs of the cell, and the notes say so
    drawing = word_drawing(1371600, "left", False, '<a:ln w="6350"><a:solidFill/></a:ln>', "Boxed.")
    cell = (f'{word_p("Cell.")}<w:p><w:r><mc:AlternateContent><mc:Choice Requires="wps">{drawing}</mc:Choice><mc:Fallback/></mc:AlternateContent></w:r></w:p>'
            '<w:p><w:pPr><w:framePr w:w="4680" w:wrap="around" w:xAlign="right"/></w:pPr><w:r><w:t>Framed in cell.</w:t></w:r></w:p>')
    got = docxread.read(word_docx(f'<w:tbl><w:tr><w:tc>{cell}</w:tc></w:tr></w:tbl>'), "cell.docx")
    root = richdoc.parse(got["html"])
    check(not any(richdoc.is_text_box(n) for n in root.walk()) and all(t in got["html"] for t in ("Cell.", "Boxed.", "Framed in cell.")),
          f"no box in the cell, its text kept ({got['html']!r})")
    check("2 text boxes inside tables became ordinary paragraphs." in got["notes"], f"the notes count the boxes in the cell ({got['notes']})")


def test_import_framed_quote_boxed() -> None:
    from litwik import docxread

    body = ('<w:p><w:pPr><w:pStyle w:val="Quote"/><w:framePr w:w="4680" w:wrap="notBeside" w:xAlign="right"/></w:pPr>'
            '<w:r><w:t>Quoted in frame.</w:t></w:r></w:p>')
    got = docxread.read(word_docx(body + word_p("After.")), "quote.docx")
    boxes = [n for n in richdoc.parse(got["html"]).walk() if richdoc.is_text_box(n)]
    check(len(boxes) == 1 and held_texts(boxes[0]) == ["Quoted in frame."] and "<blockquote" not in got["html"],
          f"a framed Quote paragraph is one box that holds it ({got['html']!r})")
    check(not any("held lists" in n for n in got["notes"]), f"no note of content put after the box ({got['notes']})")


def test_docxread_unchanged() -> None:
    import subprocess

    done = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "test_docxread.py")], capture_output=True, text=True, timeout=900)
    tail = (done.stdout + done.stderr).strip().splitlines()[-3:]
    check(done.returncode == 0, f"tests/test_docxread.py exits 0 ({done.returncode}: {tail})")


if PANDOC:
    for test in (test_box_storage_roundtrip, test_agent_box_ops, test_agent_box_from_blocks, test_agent_box_refusals, test_unbox_keeps_text,
                 test_unknown_wrap_keeps_align, test_delete_keeps_loose_box_text, test_markdown_box_html_refused,
                 test_export_box_frame, test_export_box_no_border_wrap, test_review_box_paragraph,
                 test_import_box_round_trip, test_import_word_text_box, test_import_two_shapes_own_settings,
                 test_import_empty_frame_page_break, test_import_framed_picture_note, test_import_box_in_table_cell_noted,
                 test_import_framed_quote_boxed, test_docxread_unchanged):
        print(f"== {test.__name__}")
        try:
            test()
        except Exception as exc:  # one test that raises fails, the others still run
            check(False, f"{test.__name__} raised {type(exc).__name__}: {exc}")

passed = sum(ok for ok, _ in RESULTS)
print(f"\n{passed}/{len(RESULTS)} checks passed")
if passed == len(RESULTS):
    shutil.rmtree(T, ignore_errors=True)
else:
    print(f"temp folder kept for inspection: {T}")
sys.exit(0 if passed == len(RESULTS) else 1)

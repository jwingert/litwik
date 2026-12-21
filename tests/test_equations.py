"""Tests for the batch conversion between LaTeX and Word's equations (equations.py), for the writer's equation
palette (web/src/lib/equationPalette.json), each entry of which Pandoc must be able to convert, and for equations in
the document model (richdoc.py), in an agent's edits and in the Word file (documents.py, docxwrite.py).
Run:  litwik's Python:  python tests/test_equations.py
Needs Pandoc (programs.pandoc(): on PATH, or litwik's own); a missing Pandoc fails the script. The documents are made
in a temp wiki with no knowledge base. Exit code 0 when every check passes.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

T = Path(tempfile.mkdtemp(prefix="litwik_equations_test_"))
ROOT = T / "wiki"
os.environ.update({"LITWIK_WIKI": str(ROOT), "LITWIK_DOCUMENTS": str(T / "documents"), "HF_HUB_OFFLINE": "1"})
for name in ("LITWIK_KB_DIR", "LITWIK_DB"):
    os.environ.pop(name, None)
for sub in ("raw/papers", "wiki/sources", "kb"):
    (ROOT / sub).mkdir(parents=True)
(ROOT / "wiki.toml").write_text(f'name = "eq"\ntitle = "Equations test"\n[kb]\ndir = "{(ROOT / "kb").as_posix()}"\n', encoding="utf-8")

from litwik import config, docxread, documents, equations, programs, review, richdoc  # noqa: E402

PALETTE = Path(__file__).resolve().parents[1] / "web" / "src" / "lib" / "equationPalette.json"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"

RESULTS: list[tuple[bool, str]] = []


def check(cond, msg: str) -> None:
    RESULTS.append((bool(cond), msg))
    print(("  ok    " if cond else "  FAIL  ") + msg, flush=True)


PANDOC = programs.pandoc()
check(PANDOC, f"Pandoc is found ({PANDOC})")
GOOD: list = []


def test_to_omml_inline_and_display() -> None:
    out = equations.to_omml([("\\frac{a}{b}", False), ("\\sum_i x_i", True)], PANDOC)
    check(len(out) == 2 and isinstance(out[0], str) and out[0].startswith("<m:oMath>"), f"an in-line equation becomes <m:oMath> ({str(out[0])[:40]})")
    check(len(out) == 2 and isinstance(out[1], str) and out[1].startswith("<m:oMathPara>"), f"a display equation becomes <m:oMathPara> ({str(out[1])[:40]})")
    GOOD[:] = out


def test_bad_latex_alone() -> None:
    out = equations.to_omml([("a", False), ("\\frac{a}{", False), ("b", True)], PANDOC)
    check(len(out) == 3 and isinstance(out[0], str) and out[1] is None and isinstance(out[2], str),
          f"LaTeX Pandoc cannot convert is None, and only it ({[None if x is None else x[:14] for x in out]})")


def test_from_omml_round_trip() -> None:
    out = equations.from_omml(list(GOOD), PANDOC) if len(GOOD) == 2 and all(GOOD) else None
    check(out == [("\\frac{a}{b}", False), ("\\sum_{i}^{}x_{i}", True)], f"Word's equations come back as LaTeX ({out})")


def test_from_omml_refuses() -> None:
    good = GOOD[0] if GOOD and GOOD[0] else "<m:oMath/>"
    two = (f'<m:oMathPara xmlns:m="{M}"><m:oMath><m:r><m:t>a</m:t></m:r></m:oMath>'
           f'<m:oMath><m:r><m:t>b</m:t></m:r></m:oMath></m:oMathPara>')
    out = equations.from_omml(["<m:oMath", good, two], PANDOC)
    check(out == [None, ("\\frac{a}{b}", False), None], f"broken XML and a block of two equations are None, the good one comes back ({out})")


def test_no_pandoc() -> None:
    check(equations.to_omml([("x", False)], None) == [None], "without Pandoc to_omml gives None")
    good = GOOD[0] if GOOD and GOOD[0] else "<m:oMath/>"
    check(equations.from_omml([good], None) == [None], "without Pandoc from_omml gives None")


def test_palette_converts() -> None:
    groups = json.loads(PALETTE.read_text(encoding="utf-8"))
    items = [item for group in groups for item in group["items"]]
    check(len(items) == 58, f"the palette holds 58 items ({len(items)})")
    check(all(isinstance(g["group"], str) and all(isinstance(i["label"], str) and isinstance(i["latex"], str) for i in g["items"]) for g in groups),
          "every palette group and item has its fields")
    out = equations.to_omml([(item["latex"].replace("\\placeholder{}", "x"), False) for item in items], PANDOC)
    bad = [item["latex"] for item, o in zip(items, out) if o is None]
    check(len(out) == len(items) and not bad, f"Pandoc converts every palette item ({bad})")


# ------------------------------------------------------------------------------------------ the document model
TRICKY = '\\begin{pmatrix}1&2\\\\3<4\\end{pmatrix}"'
DOCS: list = []


def docs() -> documents.Documents:
    if not DOCS:
        DOCS.append(documents.Documents(config.load(config.find(str(ROOT)))))
    return DOCS[0]


def outline_of(doc: str) -> list[dict]:
    return docs().outline(doc)["blocks"]


def test_latex_attribute_roundtrip() -> None:
    span = richdoc.Node("p", {"data-id": "p1"}, ["A ", richdoc.Node("span", {"data-math": TRICKY}), "."])
    div = richdoc.Node("div", {"data-id": "d1", "data-math-display": TRICKY})
    text = richdoc.serialize(richdoc.Node("body", {}, [span, div]))
    for _ in range(2):
        root = richdoc.parse(text)
        text = richdoc.serialize(root)
    root = richdoc.parse(text)
    got = [n.attrs.get("data-math") for n in root.walk() if richdoc.is_math(n)] + [n.attrs.get("data-math-display") for n in root.walk() if richdoc.is_display_math(n)]
    check(got == [TRICKY, TRICKY], f"the LaTeX of an in-line and a display equation reads back unchanged after two round trips ({got})")


def test_review_merge_keeps_equation() -> None:
    block = richdoc.parse('<p>Energy is <span data-math="E=mc^2"></span> here.</p>').find("p")[0]
    skipped = review.merge_inline(block, "Energy is  here.", "Energy is  there.")
    out = richdoc.serialize(block, inner=False)
    check('data-math="E=mc^2"' in out and "there." in out and not skipped, f"a reviewer's edit beside an equation keeps the equation whole ({out}, {skipped})")


def test_agent_markdown_equations() -> None:
    doc = docs().create("Agent equations")["id"]
    docs().edit(doc, [{"op": "insert", "after": "end", "markdown": "Let $x^2  +1$ be.\n\n$$\\sum_i x_i$$"}])
    root = richdoc.parse(docs().get(doc)["html"])
    spans = [n for n in root.walk() if richdoc.is_math(n)]
    divs = [n for n in root.walk() if richdoc.is_display_math(n)]
    check([n.attrs["data-math"] for n in spans] == ["x^2  +1"], f"an agent's $...$ becomes an in-line equation, its LaTeX as written ({[n.attrs for n in spans]})")
    check(len(divs) == 1 and divs[0].attrs.get("data-id") and divs[0].attrs["data-math-display"] == "\\sum_i x_i",
          f"an agent's $$...$$ on its own line becomes one display equation with an id ({[n.attrs for n in divs]})")
    blocks = outline_of(doc)
    check(any(b["text"] == "Let $x^2  +1$ be." for b in blocks), f"the outline shows the in-line equation as $...$, its spaces kept ({blocks})")
    check(any(b["kind"] == "equation (1)" and b["text"] == "$$\\sum_i x_i$$" for b in blocks), f"the outline shows the display equation as 'equation (1)' ({blocks})")


def test_agent_refusals() -> None:
    doc = docs().create("Refusals")["id"]
    found = documents.pandoc
    documents.pandoc = lambda: None
    try:
        try:
            docs().edit(doc, [{"op": "insert", "after": "end", "markdown": "Let $x$ be."}])
            said = ""
        except documents.DocumentError as exc:
            said = str(exc)
    finally:
        documents.pandoc = found
    check("equations need Pandoc, which was not found: litwik get-pandoc installs it" in said, f"without Pandoc an edit holding $...$ is refused ({said})")
    documents.pandoc = lambda: sys.executable  # a "Pandoc" whose run fails: Python exits non-zero on --from
    try:
        try:
            docs().edit(doc, [{"op": "insert", "after": "end", "markdown": "Let $x$ be."}])
            said = ""
        except documents.DocumentError as exc:
            said = str(exc)
    finally:
        documents.pandoc = found
    check("equations need Pandoc, and its run failed" in said, f"a failed Pandoc run refuses an edit holding $...$ ({said})")
    check(not any("$x$" in b["text"] for b in outline_of(doc)), "the failed edit stored nothing")
    docs().edit(doc, [{"op": "insert", "after": "end", "markdown": "$$a+b$$"}])
    block = next(b["id"] for b in outline_of(doc) if b["kind"].startswith("equation"))
    for op in ({"op": "cite", "block": block, "after": "", "citation": "[@some-key]"}, {"op": "footnote", "block": block, "after": "", "markdown": "A note."}):
        try:
            docs().edit(doc, [op])
            said = ""
        except documents.DocumentError as exc:
            said = str(exc)
        check("that block is an equation: citations and footnotes go in a paragraph" in said, f"a {op['op']} op on an equation is refused ({said})")


def test_replace_keeps_equation_identity() -> None:
    doc = docs().create("Replace")["id"]
    docs().save(doc, '<div data-id="eq1" data-number="none" data-math-display="x"></div>\n', None)
    docs().edit(doc, [{"op": "replace", "block": "eq1", "markdown": "$$y$$"}])
    divs = [n for n in richdoc.parse(docs().get(doc)["html"]).walk() if richdoc.is_display_math(n)]
    check(len(divs) == 1 and divs[0].attrs.get("data-id") == "eq1" and divs[0].attrs.get("data-number") == "none"
          and divs[0].attrs.get("data-math-display") == "y",
          f"an unnumbered equation rewritten keeps its id and stays unnumbered ({[n.attrs for n in divs]})")
    check(any(b["kind"] == "equation, unnumbered" for b in outline_of(doc)), "the outline calls it 'equation, unnumbered'")


def test_equations_in_order() -> None:
    root = richdoc.parse('<p data-id="p1">Let <span data-math="a"></span> be.</p>\n<div data-id="d1" data-math-display="b"></div>\n'
                         '<p data-id="p2">A claim.<span data-footnote="true" data-id="f1">See <span data-math="y"></span>.</span></p>\n')
    got = richdoc.equations(root)
    check(got == [("a", False), ("b", True), ("y", False)], f"every equation in document order, a footnote's where its number stands ({got})")


# ------------------------------------------------------------------------------------------ the Word file
def document_xml(path) -> str:
    import zipfile

    with zipfile.ZipFile(path) as z:
        return z.read("word/document.xml").decode("utf-8")


def paragraphs_of(xml: str) -> list[str]:
    import re

    return re.findall(r"<w:p>.*?</w:p>|<w:p\s[^>]*>.*?</w:p>", xml, re.S)


def exported(title: str, html_text: str) -> tuple[str, list[str]]:
    doc = docs().create(title)["id"]
    docs().save(doc, html_text, None)
    done = docs().export(doc)
    return document_xml(done["file"]), done["warnings"]


def test_export_native_equations() -> None:
    xml, warnings = exported("Native", '<p data-id="p1">Let <span data-math="x^2"></span> be.</p>\n'
                                       '<div data-id="d1" data-number="none" data-math-display="\\sum_i x_i"></div>\n')
    import re

    outside = re.sub(r"<m:oMathPara>.*?</m:oMathPara>", "", xml, flags=re.S)
    check(outside.count("<m:oMath>") == 1, f"one <m:oMath> outside any m:oMathPara ({outside.count('<m:oMath>')})")
    check(xml.count("<m:oMathPara>") == 1, f"one <m:oMathPara> ({xml.count('<m:oMathPara>')})")
    check("$" not in xml, "no $ in word/document.xml")
    import xml.etree.ElementTree as ET

    try:
        ET.fromstring(xml.encode("utf-8"))
        formed = True
    except ET.ParseError:
        formed = False
    check(formed, "word/document.xml is well-formed XML")
    check('xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"' in xml, "the math namespace is declared")
    check(not any("equation" in w for w in warnings), f"no equation warning ({warnings})")


def test_display_numbering() -> None:
    import re

    xml, _ = exported("Numbering", '<div data-id="d1" data-math-display="a+b"></div>\n'
                                   '<div data-id="d2" data-number="none" data-math-display="c"></div>\n'
                                   '<div data-id="d3" data-math-display="\\frac{a}{"></div>\n')
    paras = [p for p in paragraphs_of(xml) if "m:oMath" in p or "$$" in p]
    check(len(paras) == 3, f"three equation paragraphs ({len(paras)})")
    if len(paras) != 3:
        return
    first, second, third = paras
    check("<m:oMath>" in first and "<m:oMathPara>" not in first and first.index("<m:oMath>") < first.index("(1)"),
          "the first equation is an in-line <m:oMath> in its paragraph with the text (1) after it")
    check('w:val="center"' in first and 'w:val="right"' in first and first.count("<w:tab/>") == 2, "a centre and a right tab stop, two tabs")
    check(xml.index("(1)") < xml.index("<m:oMathPara>"), "(1) stands before the next equation")
    check("<m:oMathPara>" in second and not re.search(r">\(\d+\)</w:t>", second), "the second is an <m:oMathPara> with no number")
    check("$$\\frac{a}{$$" in third and "(2)" in third, f"the third is written $$\\frac{{a}}{{$$ and numbered (2) ({third[-200:]})")
    check("(3)" not in xml, "no (3)")


def test_bad_latex_warns() -> None:
    xml, warnings = exported("Bad", '<p data-id="p1">Good <span data-math="y"></span> and bad <span data-math="\\frac{a}{"></span>.</p>\n')
    check(xml.count("<m:oMath>") == 1, f"one native equation ({xml.count('<m:oMath>')})")
    check("$\\frac{a}{$" in xml, "the bad one is the text $\\frac{a}{$")
    said = [w for w in warnings if "equations" in w]
    check(said == ["1 equations could not be made Word equations and are written as LaTeX: \\frac{a}{"], f"the warning ({said})")


def test_export_without_pandoc() -> None:
    found = documents.pandoc
    documents.pandoc = lambda: None
    try:
        xml, warnings = exported("No Pandoc", '<p data-id="p1">Let <span data-math="x^2"></span> be.</p>\n'
                                              '<div data-id="d1" data-math-display="y"></div>\n')
    finally:
        documents.pandoc = found
    check("$x^2$" in xml and "<m:oMath" not in xml, "without Pandoc $x^2$ is text")
    said = [w for w in warnings if "equations" in w]
    check(said == ["Pandoc was not found, so 2 equations are written as LaTeX (litwik get-pandoc installs it)"], f"one warning ({said})")


# ------------------------------------------------------------------------------------------ a Word file read back
def test_import_round_trip() -> None:
    doc = docs().create("Read back")["id"]
    docs().save(doc, '<p data-id="p1">Let <span data-math="x^2"></span> be.</p>\n'
                     '<div data-id="d1" data-math-display="a+b"></div>\n'
                     '<div data-id="d2" data-number="none" data-math-display="\\sum_i x_i"></div>\n', None)
    got = docxread.read(Path(docs().export(doc)["file"]).read_bytes(), "read_back.docx")
    root = richdoc.parse(got["html"])
    spans = [n.attrs["data-math"] for n in root.walk() if richdoc.is_math(n)]
    divs = [n.attrs for n in root.walk() if richdoc.is_display_math(n)]
    check(spans == ["x^{2}"], f"one in-line equation, x^{{2}} ({spans})")
    check(len(divs) == 2 and "data-number" not in divs[0] and divs[1].get("data-number") == "none",
          f"two display equations, the second unnumbered ({divs})")
    check(len(divs) == 2 and not divs[0]["data-math-display"].startswith("\\displaystyle"),
          f"the numbered one's LaTeX does not start with \\displaystyle ({divs[:1]})")
    check(not any(n.tag == "p" and richdoc.inline_text(n).strip() in ("(1)", "") for n in root.walk()), "no number or empty line is left as a paragraph")
    check("3 equations were kept as equations." in got["notes"] and not any("plain text" in n for n in got["notes"]), f"the notes ({got['notes']})")


def test_import_without_pandoc() -> None:
    doc = docs().create("Read back without Pandoc")["id"]
    docs().save(doc, '<p data-id="p1">Let <span data-math="y"></span> be.</p>\n', None)
    data = Path(docs().export(doc)["file"]).read_bytes()
    found = programs.pandoc
    programs.pandoc = lambda: None
    try:
        got = docxread.read(data, "no_pandoc.docx")
    finally:
        programs.pandoc = found
    root = richdoc.parse(got["html"])
    check(not any(richdoc.is_math(n) or richdoc.is_display_math(n) for n in root.walk()) and "Let y be." in richdoc.inline_text(root),
          f"without Pandoc the equation is plain text ({got['html'][:200]})")
    check("1 equations became plain text." in got["notes"], f"the note says so ({got['notes']})")


# ------------------------------------------------------------------------------------------ a reviewer's equation edits
def sent_round(title: str, html_text: str) -> tuple[str, str]:
    """A document saved with this HTML and sent for review: (its id, the sent file's word/document.xml)."""
    doc = docs().create(title)["id"]
    docs().save(doc, html_text, None)
    return doc, document_xml(docs().send(doc)["path"])


def returned_copy(doc: str, xml: str) -> bytes:
    """Round 1's sent file of `doc` with its word/document.xml replaced by `xml`, as the bytes of a .docx."""
    import io
    import zipfile

    source = docs().folder(doc) / "reviews" / "round-1" / "sent.docx"
    out = io.BytesIO()
    with zipfile.ZipFile(source) as z, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as w:
        for name in z.namelist():
            w.writestr(name, xml.encode("utf-8") if name == "word/document.xml" else z.read(name))
    return out.getvalue()


def first_omml(xml: str, block: str) -> str:
    """The first <m:oMath> of the paragraph that carries a block's bookmark."""
    import re

    para = next(p for p in paragraphs_of(xml) if f'w:name="_lw_{block}"' in p)
    return re.search(r"<m:oMath>.*?</m:oMath>", para, re.S).group(0)


EQ_DRAFT = '<p data-id="p1">Let <span data-math="x^2"></span> be.</p>\n<div data-id="d1" data-math-display="y"></div>\n'


def test_review_equation_item() -> None:
    doc, xml = sent_round("Review an equation", EQ_DRAFT)
    cube = equations.to_omml([("x^3", False)], PANDOC)[0]
    old = first_omml(xml, "p1")
    data = returned_copy(doc, xml.replace(old, cube, 1))
    items = docs().receive(doc, 1, "back.docx", data)["returned"][-1]["items"]
    eq = [i for i in items if i["kind"] == "equation"]
    check(len(eq) == 1 and eq[0]["unit"] == "p1" and eq[0]["index"] == 0 and eq[0]["sent"] == "x^2" and eq[0]["revised"] == "x^{3}",
          f"one equation item: index 0, sent x^2, revised x^{{3}} ({eq})")
    check(len(eq) == 1 and "sent_xml" not in eq[0] and "revised_xml" not in eq[0], "the item keeps no XML")
    if len(eq) != 1:
        return
    got = docs().decide(doc, 1, 0, eq[0]["id"], "accept")
    html_now = docs().get(doc)["html"]
    check(got["outcome"] == "accepted" and 'data-math="x^{3}"' in html_now and 'data-math-display="y"' in html_now and 'data-id="d1"' in html_now,
          f"accepting sets the draft's equation to x^{{3}}, $$y$$ unchanged ({got['outcome']}, {html_now})")
    docs().save(doc, EQ_DRAFT.replace('data-math="x^2"', 'data-math="z"'), None)
    items = docs().receive(doc, 1, "back again.docx", data)["returned"][-1]["items"]
    eq = [i for i in items if i["kind"] == "equation"]
    got = docs().decide(doc, 1, 1, eq[0]["id"], "accept") if len(eq) == 1 else {}
    check(got.get("outcome") == "by hand" and got.get("why") == "this equation has changed in the draft since it was sent"
          and 'data-math="z"' in docs().get(doc)["html"], f"after the draft's x^2 became z, accepting is left by hand ({got.get('outcome')}, {got.get('why')})")


# [AGENT EDIT START | agent: claude | user: wingertj | reason: fix round 1 task 5, Word-rewritten unchanged equation gives no item | date: 2026-12-20]
def test_review_equation_word_rewrite() -> None:
    doc, xml = sent_round("Review a Word-saved equation", EQ_DRAFT)
    old = first_omml(xml, "p1")
    font = '<m:r><w:rPr><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/></w:rPr>'
    check(old.count("<m:r>") > 0, f"the sent equation has math runs ({old})")
    data = returned_copy(doc, xml.replace(old, old.replace("<m:r>", font), 1))
    items = docs().receive(doc, 1, "back.docx", data)["returned"][-1]["items"]
    eq = [i for i in items if i["kind"] == "equation"]
    check(not eq, f"an equation Word only re-wrote (fonts added to its runs) gives no item ({eq})")


# [AGENT EDIT END]
def test_review_equation_added() -> None:
    doc, xml = sent_round("Review an added equation", EQ_DRAFT)
    extra = equations.to_omml([("w", False)], PANDOC)[0]
    old = first_omml(xml, "p1")
    data = returned_copy(doc, xml.replace(old, old + extra, 1))
    items = docs().receive(doc, 1, "back.docx", data)["returned"][-1]["items"]
    eq = [i for i in items if i["kind"] == "equation"]
    check(len(eq) == 1 and eq[0]["unit"] == "p1" and eq[0]["index"] is None, f"one equation item with index None ({eq})")
    if len(eq) != 1:
        return
    got = docs().decide(doc, 1, 0, eq[0]["id"], "accept")
    check(got["outcome"] == "by hand" and got["why"] == "equations were added or removed in Word" and 'data-math="x^2"' in docs().get(doc)["html"],
          f"accepting is left by hand ({got['outcome']}, {got['why']})")


if PANDOC:
    for test in (test_to_omml_inline_and_display, test_bad_latex_alone, test_from_omml_round_trip, test_from_omml_refuses, test_no_pandoc,
                 test_palette_converts, test_latex_attribute_roundtrip, test_review_merge_keeps_equation, test_agent_markdown_equations,
                 test_agent_refusals, test_replace_keeps_equation_identity, test_equations_in_order, test_export_native_equations,
                 test_display_numbering, test_bad_latex_warns, test_export_without_pandoc, test_import_round_trip,
                 test_import_without_pandoc, test_review_equation_item, test_review_equation_added,
                 test_review_equation_word_rewrite):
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

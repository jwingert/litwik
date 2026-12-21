"""Tests for the batch conversion between LaTeX and Word's equations (equations.py), for the writer's equation
palette (web/src/lib/equationPalette.json), each entry of which Pandoc must be able to convert, and for equations in
the document model (richdoc.py) and in an agent's edits (documents.py).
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

from litwik import config, documents, equations, programs, review, richdoc  # noqa: E402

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


if PANDOC:
    for test in (test_to_omml_inline_and_display, test_bad_latex_alone, test_from_omml_round_trip, test_from_omml_refuses, test_no_pandoc,
                 test_palette_converts, test_latex_attribute_roundtrip, test_review_merge_keeps_equation, test_agent_markdown_equations,
                 test_agent_refusals, test_replace_keeps_equation_identity, test_equations_in_order):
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

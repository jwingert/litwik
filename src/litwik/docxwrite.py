"""Write a document (richdoc.py's tree) as a Word file, with its formatting. Standard library, plus Pillow for
image sizes.

A .docx is a zip of XML parts defined by a published standard (ECMA-376, Office Open XML). This writes the parts
a manuscript needs:

  word/document.xml   paragraphs and runs with their direct formatting, lists, tables, pictures, page breaks, and
                      the section's paper size and margins
  word/styles.xml     the body text (font, size, line spacing, space after) and the named styles: Title, Subtitle,
                      Heading 1-3, Caption, Bibliography. The same styles are drawn by the app's stylesheet
                      (web/src/styles.css, ".sheet"): change both together.
  word/numbering.xml  bullets and numbers; every numbered list starts again at 1
  word/footnotes.xml  the footnotes, when the document has any: Word numbers them and sets them at the foot of the
                      page each is on
  word/header1.xml, word/footer1.xml   the header and the footer of every page, when page setup gives them text or
                      the page number (a PAGE field, so Word counts the pages); header2.xml and footer2.xml are
                      the empty ones of a first page that is set to differ

What the editor shows is what Word shows: fonts, sizes, colours, alignment, indents, spacing and margins are
carried over as they are. Page breaks fall where Word puts them, and so do page numbers and footnotes.

`write` takes the citations already formatted (as inline HTML, from a citation processor) and the reference list;
`anchors=True` puts a hidden bookmark at the start of each block that has an id (`_lw_<id>`), which is how a
reviewed copy is matched back to the draft (review.py).

Equations are Word's own (OMML), given by `math(latex, display)` (documents.py converts them with equations.py). An
equation in a sentence is an `m:oMath` among the runs. One on its own line is a paragraph of its own: unnumbered, a
centred `m:oMathPara`; numbered, an in-line `m:oMath` set as on its own line (\\displaystyle) at a centre tab stop, and
its number "(n)" at a right tab stop at the text width, as Word lays out a numbered equation. An equation `math` cannot
give is written as its LaTeX in text, `$LATEX$` or `$$LATEX$$`; the caller says so.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from . import figsize, richdoc
from .richdoc import Node

W_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
        'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"')
PAPER = {"letter": (612.0, 792.0), "a4": (595.3, 841.9), "legal": (612.0, 1008.0)}
ALIGN = {"left": "left", "center": "center", "right": "right", "justify": "both"}
PSTYLE = {"h1": "Heading1", "h2": "Heading2", "h3": "Heading3", "h4": "Heading3", "h5": "Heading3", "h6": "Heading3", "title": "Title",
          "subtitle": "Subtitle", "caption": "Caption"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".tif": "image/tiff", ".tiff": "image/tiff",
               ".bmp": "image/bmp"}
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
ANCHOR = "_lw_"
SLOTS = ("left", "center", "right")


def twips(points: float) -> int:
    return int(round(points * 20))


def text_xml(text: str) -> str:
    return escape(CONTROL.sub("", text))


def colour(value: str | None) -> str | None:
    """A CSS colour as Word's six hex digits: '#c00000', 'rgb(192, 0, 0)'."""
    value = (value or "").strip().lower()
    m = re.fullmatch(r"#([0-9a-f]{6})", value)
    if m:
        return m.group(1).upper()
    m = re.fullmatch(r"#([0-9a-f])([0-9a-f])([0-9a-f])", value)
    if m:
        return "".join(c * 2 for c in m.groups()).upper()
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,[^)]*)?\)", value)
    if m:
        return "".join(f"{min(255, int(n)):02X}" for n in m.groups())
    return None


class _Writer:
    def __init__(self, page: dict, cite, files, anchors: bool, math=None):
        self.page, self.cite, self.files, self.anchors = page, cite, files, anchors
        self.math = math or (lambda latex, display: None)
        self.equation_number = 0  # numbered display equations written so far
        self.rels: list[tuple[str, str, str, bool]] = []  # id, type, target, external
        self.media: dict[str, bytes] = {}
        self.lists: list[str] = []  # the kind of each numbering instance: "bullet" | "number"
        self.bookmarks = 0
        self.pictures = 0
        self.cite_index = 0
        self.notes: list[str] = []  # each footnote's paragraph, in the order of their numbers
        self.note_rels: list[tuple[str, str, str, bool]] = []  # links and pictures inside footnotes: that part has its own
        self.in_note = False
        self.warnings: list[str] = []
        self.frame = ""  # the w:pPr children that put a paragraph in the text box being written; "" outside a box
        self.frame_width: float | None = None  # that box's width in points
        size = PAPER.get(page.get("size", "letter"), PAPER["letter"])
        self.paper = size if page.get("orientation") != "landscape" else size[::-1]
        m = page.get("margins", {})
        self.text_width = self.paper[0] - float(m.get("left", 72)) - float(m.get("right", 72))
        self.text_height = self.paper[1] - float(m.get("top", 72)) - float(m.get("bottom", 72))

    # -- relationships
    def rel(self, kind: str, target: str, external: bool = False) -> str:
        rid = f"rId{len(self.rels) + 10}"
        self.rels.append((rid, kind, target, external))
        return rid

    # -- runs
    def rpr(self, f: dict) -> str:
        out = []
        if f.get("link"):
            out.append('<w:rStyle w:val="Hyperlink"/>')
        font = "Courier New" if f.get("code") else f.get("font")
        if font:
            name = escape(font, {'"': "&quot;"})
            out.append(f'<w:rFonts w:ascii="{name}" w:hAnsi="{name}" w:cs="{name}" w:eastAsia="{name}"/>')
        if f.get("bold"):
            out.append("<w:b/><w:bCs/>")
        if f.get("italic"):
            out.append("<w:i/><w:iCs/>")
        if f.get("strike"):
            out.append("<w:strike/>")
        if f.get("color"):
            out.append(f'<w:color w:val="{f["color"]}"/>')
        if f.get("size"):
            half = int(round(float(f["size"]) * 2))
            out.append(f'<w:sz w:val="{half}"/><w:szCs w:val="{half}"/>')
        if f.get("underline"):
            out.append('<w:u w:val="single"/>')
        if f.get("fill"):
            out.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{f["fill"]}"/>')
        if f.get("vert"):
            out.append(f'<w:vertAlign w:val="{f["vert"]}"/>')
        return f"<w:rPr>{''.join(out)}</w:rPr>" if out else ""

    def run(self, text: str, f: dict) -> str:
        if not text:
            return ""
        parts = []
        for i, piece in enumerate(text.split("\n")):
            if i:
                parts.append("<w:br/>")
            if piece:
                parts.append(f'<w:t xml:space="preserve">{text_xml(piece)}</w:t>')
        return f"<w:r>{self.rpr(f)}{''.join(parts)}</w:r>"

    def inline(self, node, f: dict, pre: bool = False) -> str:
        """The runs of inline content, with the formatting in force."""
        if isinstance(node, str):
            return self.run(node if pre else re.sub(r"[ \t\r\n]+", " ", node), f)
        if richdoc.is_cite(node):
            parts = richdoc.cite_parts(node.attrs["data-cite"])
            shown = self.cite(self.cite_index, parts) if parts else []
            self.cite_index += 1 if parts else 0
            return "".join(self.inline(c, f) for c in shown)
        if richdoc.is_note(node):
            return self.note(node)
        if richdoc.is_math(node):
            latex = node.attrs["data-math"]
            return self.math(latex, False) or self.run(f"${latex}$", f)
        tag = node.tag
        if tag == "br":
            return f"<w:r>{self.rpr(f)}<w:br/></w:r>"
        if tag == "tab":  # (after the number of a reference entry: the entry stands at its hanging indent)
            return "<w:r><w:tab/></w:r>"
        if tag == "img":
            return self.picture(node.attrs.get("src", ""), 100.0, "text")
        g = dict(f)
        if tag in ("strong", "b"):
            g["bold"] = True
        elif tag in ("em", "i"):
            g["italic"] = True
        elif tag == "u":
            g["underline"] = True
        elif tag in ("s", "del", "strike"):
            g["strike"] = True
        elif tag == "sub":
            g["vert"] = "subscript"
        elif tag == "sup":
            g["vert"] = "superscript"
        elif tag == "code":
            g["code"] = True
        elif tag == "mark":
            g["fill"] = "FFFF00"
        style = node.style()
        if style.get("font-family"):
            g["font"] = style["font-family"].split(",")[0].strip().strip("'\"")
        if style.get("font-size"):
            size = richdoc.length_pt(style["font-size"])
            if size:
                g["size"] = size
        if colour(style.get("color")):
            g["color"] = colour(style.get("color"))
        if colour(style.get("background-color")):
            g["fill"] = colour(style.get("background-color"))
        if style.get("font-weight") in ("bold", "700", "600"):
            g["bold"] = True
        if style.get("font-style") == "italic":
            g["italic"] = True
        inner = "".join(self.inline(c, g, pre) for c in node.children)
        href = node.attrs.get("href", "") if tag == "a" else ""
        if href and re.match(r"^(https?://|mailto:)", href):
            g["link"] = True
            inner = "".join(self.inline(c, g, pre) for c in node.children)
            return f'<w:hyperlink r:id="{self.rel("hyperlink", href, True)}">{inner}</w:hyperlink>'
        return inner

    def note(self, node: Node) -> str:
        """A footnote: its number in the text, and its words kept for word/footnotes.xml. The words are written now,
        so that the citations in them are counted where the note stands."""
        if self.in_note:  # a note inside a note has no place in Word: its words stay in the outer note
            return "".join(self.inline(c, {}) for c in node.children)
        number = len(self.notes) + 1
        self.notes.append("")
        self.in_note, self.rels, body_rels = True, self.note_rels, self.rels
        try:
            runs = "".join(self.inline(c, {}) for c in node.children)
        finally:
            self.in_note, self.rels = False, body_rels
        reference = '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>{}</w:r>'
        self.notes[number - 1] = (f'<w:footnote w:id="{number}"><w:p><w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr>{self.anchor(node)}'
                                  f'{reference.format("<w:footnoteRef/>")}<w:r><w:t xml:space="preserve"> </w:t></w:r>{runs}</w:p></w:footnote>')
        return reference.format(f'<w:footnoteReference w:id="{number}"/>')

    # -- paragraphs
    def ppr(self, node: Node | None, style: str = "", lst: tuple[int, int] | None = None, extra: str = "") -> str:
        css = node.style() if node is not None else {}
        out = [f'<w:pStyle w:val="{style}"/>'] if style else []
        out.append(extra)
        out.append(self.frame)
        if lst:
            out.append(f'<w:numPr><w:ilvl w:val="{lst[1]}"/><w:numId w:val="{lst[0]}"/></w:numPr>')
        spacing = []
        if "margin-top" in css:
            spacing.append(f'w:before="{twips(richdoc.length_pt(css["margin-top"]))}"')
        if "margin-bottom" in css:
            spacing.append(f'w:after="{twips(richdoc.length_pt(css["margin-bottom"]))}"')
        if css.get("line-height"):
            try:
                spacing.append(f'w:line="{int(round(float(css["line-height"]) * 240))}" w:lineRule="auto"')
            except ValueError:
                pass
        if spacing:
            out.append(f"<w:spacing {' '.join(spacing)}/>")
        ind = []
        left, right, first = (richdoc.length_pt(css.get(k)) for k in ("margin-left", "margin-right", "text-indent"))
        if left or first < 0:
            ind.append(f'w:left="{twips(left)}"')
        if right:
            ind.append(f'w:right="{twips(right)}"')
        if first > 0:
            ind.append(f'w:firstLine="{twips(first)}"')
        elif first < 0:
            ind.append(f'w:hanging="{twips(-first)}"')
        if ind and not lst:
            out.append(f"<w:ind {' '.join(ind)}/>")
        if css.get("text-align") in ALIGN:
            out.append(f'<w:jc w:val="{ALIGN[css["text-align"]]}"/>')
        inner = "".join(out)
        return f"<w:pPr>{inner}</w:pPr>" if inner else ""

    def anchor(self, node: Node | None) -> str:
        block = (node.attrs.get("data-id") if node is not None else "") or ""
        if not self.anchors or not block:
            return ""
        self.bookmarks += 1
        return f'<w:bookmarkStart w:id="{self.bookmarks}" w:name="{ANCHOR}{block}"/><w:bookmarkEnd w:id="{self.bookmarks}"/>'

    def paragraph(self, node: Node, style: str = "", lst: tuple[int, int] | None = None, f: dict | None = None, anchor_from: Node | None = None) -> str:
        named = PSTYLE.get(node.tag) or PSTYLE.get(node.attrs.get("data-style", "")) or style
        pre = node.tag == "pre"
        runs = "".join(self.inline(c, dict(f or {}), pre) for c in node.children)
        return f"<w:p>{self.ppr(node, 'SourceCode' if pre else named, lst)}{self.anchor(anchor_from or node)}{runs}</w:p>"

    def picture(self, src: str, width_percent: float, inline_in: str | None = None, crop: tuple[float, float, float, float] | None = None,
                room: float | None = None) -> str:
        """A picture as a drawing. `crop` (percent cut from the left, top, right and bottom) is written as the
        picture's source rectangle, which is how Word itself crops: the file is embedded whole, and Word can change
        the crop or take it back."""
        path = self.files(src)
        if path is None or path.suffix.lower() not in IMAGE_TYPES:
            self.warnings.append(f"the picture {src} was left out: {'no such file' if path is None else 'Word does not take this kind of image'}")
            return self.run(f"[picture: {src}]", {"italic": True})
        try:
            from PIL import Image

            with Image.open(path) as im:
                px_w, px_h = im.size
                dpi = figsize.dpi_of(im.info)
        except Exception:  # noqa: BLE001 - an unreadable image is left out, with a note
            self.warnings.append(f"the picture {src} could not be read and was left out")
            return self.run(f"[picture: {src}]", {"italic": True})
        # the part of the picture that shows: all of it, or what the crop leaves
        kept_w, kept_h = (1 - (crop[0] + crop[2]) / 100, 1 - (crop[1] + crop[3]) / 100) if crop else (1.0, 1.0)
        cut = (f'<a:srcRect l="{round(crop[0] * 1000)}" t="{round(crop[1] * 1000)}" r="{round(crop[2] * 1000)}" b="{round(crop[3] * 1000)}"/>'
               if crop else "")
        natural = px_w * kept_w * 72 / dpi
        # a figure takes the share of the text width the editor shows it at; a picture in a line of text keeps its own size
        width = min(self.text_width, self.text_width * max(5.0, min(100.0, width_percent)) / 100 if inline_in is None else natural)
        height = width * (px_h * kept_h) / (px_w * kept_w)
        if room is not None:  # a figure: no taller than its page holds with its caption, as in the editor (figsize.py)
            width, height = figsize.fit(width, height, self.text_width, room)
        self.pictures += 1
        name = f"image{self.pictures}{path.suffix.lower()}"
        self.media[name] = path.read_bytes()
        rid = self.rel("image", f"media/{name}")
        cx, cy, n = int(width * 12700), int(height * 12700), self.pictures
        return (f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/>'
                f'<wp:docPr id="{n}" name="Picture {n}"/><wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
                f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr>'
                f'<pic:cNvPr id="{n}" name="{escape(path.name)}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="{rid}"/>{cut}'
                f'<a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
                f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')

    # -- blocks
    def new_list(self, kind: str) -> int:
        self.lists.append(kind)
        return len(self.lists)

    def blocks(self, parent: Node, lst: tuple[int, int] | None = None, f: dict | None = None, quote: bool = False) -> str:
        out: list[str] = []
        first_in_item = True
        for node in parent.children:
            if isinstance(node, str):
                if node.strip():
                    out.append(f"<w:p>{self.ppr(None, 'ListParagraph' if lst else '', lst if first_in_item else None)}{self.run(node.strip(), dict(f or {}))}</w:p>")
                    first_in_item = False
                continue
            tag = node.tag
            if tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "pre"):
                if lst and tag == "p":
                    # the first paragraph of a list item carries the bullet or number; later ones sit under it
                    marker = lst if first_in_item else None
                    extra = "" if first_in_item else f'<w:ind w:left="{twips(36 * (lst[1] + 1))}"/>'
                    runs = "".join(self.inline(c, dict(f or {})) for c in node.children)
                    out.append(f"<w:p>{self.ppr(node, 'ListParagraph', marker, extra)}{self.anchor(node)}{runs}</w:p>")
                else:
                    out.append(self.paragraph(node, "Quote" if quote else "", f=f))
                first_in_item = False
            elif tag in ("ul", "ol"):
                num = (lst[0] if lst and self.lists[lst[0] - 1] == ("bullet" if tag == "ul" else "number") else self.new_list("bullet" if tag == "ul" else "number"))
                level = lst[1] + 1 if lst else 0
                for item in node.children:
                    if isinstance(item, Node) and item.tag == "li":
                        out.append(self.blocks(item, (num, min(level, 8)), f))
                first_in_item = False
            elif tag == "blockquote":
                out.append(self.blocks(node, lst, f, True))
            elif richdoc.is_text_box(node):
                out.append(self.text_box(node))
            elif tag == "figure":
                out.append(self.figure(node))
            elif tag == "table":
                out.append(self.table(node))
            elif tag == "hr":
                out.append('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="999999"/></w:pBdr></w:pPr></w:p>')
            elif richdoc.is_display_math(node):
                out.append(self.display_math(node))
                first_in_item = False
            elif tag == "div" and "data-page-break" in node.attrs:
                out.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
            else:
                out.append(self.blocks(node, lst, f, quote))
        return "".join(out)

    def display_math(self, node: Node) -> str:
        """An equation on its own line: a centred m:oMathPara, or, numbered, the equation at a centre tab stop and
        "(n)" at a right tab stop. n counts the numbered ones from 1, whether converted or not."""
        latex = node.attrs["data-math-display"]
        if node.attrs.get("data-number") == "none":
            body = self.math(latex, True) or self.run(f"$${latex}$$", {})
            return f'<w:p><w:pPr>{self.frame}<w:jc w:val="center"/></w:pPr>{self.anchor(node)}{body}</w:p>'
        self.equation_number += 1
        body = self.math("\\displaystyle " + latex, False) or self.run(f"$${latex}$$", {})
        width = self.text_width if self.frame_width is None else self.frame_width  # in a box, the box's width
        tabs = f'<w:tabs><w:tab w:val="center" w:pos="{twips(width / 2)}"/><w:tab w:val="right" w:pos="{twips(width)}"/></w:tabs>'
        tab = "<w:r><w:tab/></w:r>"
        return f'<w:p><w:pPr>{self.frame}{tabs}</w:pPr>{self.anchor(node)}{tab}{body}{tab}{self.run(f"({self.equation_number})", {})}</w:p>'

    def text_box(self, node: Node) -> str:
        """A text box: each of its paragraphs and equations carries the same frame (w:framePr), which Word draws as one
        box, with a border on all four sides unless the box has none. The frame is its share of the text width wide,
        placed at the margin by its wrap side, or by its align when it is not wrapped. Boxes stand at the top level."""
        try:
            share = min(100, max(10, int(node.attrs.get("data-width", "50"))))
        except ValueError:  # an unreadable width is the new box's 50
            share = 50
        wrap = node.attrs.get("data-wrap", "")
        wrapped = wrap in ("left", "right", "both")  # an unknown wrap is no wrap
        x = ({"left": "left", "right": "right", "both": "center"}[wrap] if wrapped
             else {"left": "left", "right": "right"}.get(node.attrs.get("data-align", ""), "center"))
        width = share / 100 * self.text_width
        frame = (f'<w:framePr w:w="{twips(width)}" w:hSpace="180" w:vSpace="60" w:wrap="{"around" if wrapped else "notBeside"}" '
                 f'w:vAnchor="text" w:hAnchor="margin" w:xAlign="{x}" w:y="1"/>')
        if node.attrs.get("data-border") != "none":
            side = 'w:val="single" w:sz="4" w:space="4" w:color="auto"'
            frame += f"<w:pBdr><w:top {side}/><w:left {side}/><w:bottom {side}/><w:right {side}/></w:pBdr>"
        self.frame, self.frame_width = frame, width
        try:
            return self.blocks(node)
        finally:
            self.frame, self.frame_width = "", None

    def figure(self, node: Node) -> str:
        """A picture and its caption. The picture takes its share of the text width; the caption is as wide as the
        picture, or has a width of its own (data-caption-width), as a figure locked or unlocked in the editor. The
        figure, as wide as the wider of the two, sits left, centred or right, and the narrower one lines up with the
        other the same way. With wrapping, both paragraphs go in one frame, which Word lets the text flow around: past
        its other side for a frame at the left or the right, on both sides for a frame in the middle (each line goes on
        beyond the picture; seen in Word's own PDF at 30, 50 and 70 percent of the text width, 2026-11-26)."""
        img = next(iter(node.find("img")), None)
        caption = next(iter(node.find("figcaption")), None)

        def share_of(name: str, default: float | None) -> float | None:
            try:
                return max(5.0, min(100.0, float(node.attrs[name]))) if node.attrs.get(name) else default
            except ValueError:
                return default

        share = share_of("data-width", 100.0)
        words = share_of("data-caption-width", None) or share
        wrap, align = node.attrs.get("data-wrap", "none"), node.attrs.get("data-align", "center")
        wide, said_wide = self.text_width * share / 100, self.text_width * words / 100
        box = max(wide, said_wide)
        jc = align if align in ("left", "right") and wrap == "none" else "center"

        def indent(width: float, within: float) -> str:  # a paragraph `width` wide in `within`, lined up as the figure
            spare = within - width
            if spare < 0.5:
                return ""
            left = 0.0 if jc == "left" else spare if jc == "right" else spare / 2
            return f'<w:ind w:left="{twips(left)}" w:right="{twips(spare - left)}"/>'

        frame = ""
        if wrap in ("left", "right", "both"):  # both: in the middle, and Word flows the text past it on either side
            frame = (f'<w:framePr w:w="{twips(box)}" w:hSpace="180" w:vSpace="60" w:wrap="around" w:vAnchor="text" w:hAnchor="margin" '
                     f'w:xAlign="{"center" if wrap == "both" else wrap}" w:y="1"/>')
            ind = indent(said_wide, box)
        else:  # the caption sits under the picture at its own width, not across the page
            ind = indent(said_wide, self.text_width)
        # the room the caption and the space around it keep on the page under the picture
        said = richdoc.inline_text(caption) if caption is not None else ""
        room = self.text_height - figsize.caption_room(said, said_wide, float(self.page.get("font_size", 12)), float(self.page.get("space_after", 8)))
        out = []
        if img is not None:
            out.append(f'<w:p><w:pPr><w:keepNext/>{frame}<w:spacing w:after="0" w:line="240" w:lineRule="auto"/><w:jc w:val="{jc}"/></w:pPr>'
                       f'{self.picture(img.attrs.get("src", ""), share, crop=richdoc.crop_of(node.attrs.get("data-crop")), room=room)}</w:p>')
        if caption is not None and (richdoc.inline_text(caption).strip() or self.anchors):
            runs = "".join(self.inline(c, {}) for c in caption.children)
            out.append(f'<w:p><w:pPr><w:pStyle w:val="Caption"/>{frame}{ind}</w:pPr>{self.anchor(node)}{runs}</w:p>')
        return "".join(out)

    def table(self, node: Node) -> str:
        rows = [[c for c in tr.children if isinstance(c, Node) and c.tag in ("td", "th")] for tr in node.find("tr")]
        rows = [r for r in rows if r]
        if not rows:
            return ""

        def count(cell: Node, name: str) -> int:
            value = str(cell.attrs.get(name, "1") or "1")
            return max(1, int(value)) if value.isdigit() else 1

        columns = max(sum(count(c, "colspan") for c in r) for r in rows)
        # column widths: the ones set by dragging in the editor (pixels), the rest sharing what is left
        set_widths: dict[int, float] = {}
        for r in rows:
            col = 0
            for c in r:
                given = [float(x) * 0.75 for x in re.split(r"[,\s]+", str(c.attrs.get("colwidth", ""))) if re.fullmatch(r"\d+(\.\d+)?", x)]
                for i, width in enumerate(given[:count(c, "colspan")]):
                    set_widths.setdefault(col + i, width)
                col += count(c, "colspan")
        free = [i for i in range(columns) if i not in set_widths]
        left = max(self.text_width - sum(set_widths.values()), 24.0 * len(free))
        widths = [set_widths.get(i, left / len(free) if free else 0.0) for i in range(columns)]
        scale = min(1.0, self.text_width / sum(widths)) if sum(widths) else 1.0
        cols = [twips(w * scale) for w in widths]
        grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in cols)
        body, carried = [], {}  # carried: a cell merged downwards still fills its column: {column: (rows left, columns it spans)}
        for r in rows:
            cells, col, waiting = [], 0, list(r)
            while col < columns:
                if col in carried:
                    rows_left, span = carried[col]
                    merged = f'<w:gridSpan w:val="{span}"/>' if span > 1 else ""
                    cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{sum(cols[col:col + span])}" w:type="dxa"/>{merged}<w:vMerge/></w:tcPr><w:p/></w:tc>')
                    if rows_left <= 1:
                        del carried[col]
                    else:
                        carried[col] = (rows_left - 1, span)
                    col += span
                    continue
                if not waiting:
                    break
                c = waiting.pop(0)
                span, down = min(count(c, "colspan"), columns - col), count(c, "rowspan")
                inner = self.blocks(c, f={"bold": True} if c.tag == "th" else None) or "<w:p/>"
                merged = (f'<w:gridSpan w:val="{span}"/>' if span > 1 else "") + ('<w:vMerge w:val="restart"/>' if down > 1 else "")
                cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{sum(cols[col:col + span])}" w:type="dxa"/>{merged}</w:tcPr>{inner}</w:tc>')
                if down > 1:
                    carried[col] = (down - 1, span)
                col += span
            # a row stays whole on one page, as the editor shows it (Word would otherwise divide a tall row)
            body.append(f"<w:tr><w:trPr><w:cantSplit/></w:trPr>{''.join(cells)}</w:tr>")
        # the space around a cell's text is the editor's (.sheet td in styles.css): 3 pt above and below, 5 pt at the sides
        margins = ('<w:tblCellMar><w:top w:w="60" w:type="dxa"/><w:left w:w="100" w:type="dxa"/><w:bottom w:w="60" w:type="dxa"/>'
                   '<w:right w:w="100" w:type="dxa"/></w:tblCellMar>')
        return (f'<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="{sum(cols)}" w:type="dxa"/><w:tblLayout w:type="fixed"/>'
                f'{margins}<w:tblLook w:val="04A0"/></w:tblPr><w:tblGrid>{grid}</w:tblGrid>{"".join(body)}</w:tbl>')


def _styles(page: dict) -> str:
    font = escape(str(page.get("font", "Times New Roman")), {'"': "&quot;"})
    size = int(round(float(page.get("font_size", 12)) * 2))
    line = int(round(float(page.get("line_spacing", 1.5)) * 240))
    after = twips(float(page.get("space_after", 8)))

    def style(sid: str, name: str, ppr: str = "", rpr: str = "", based: str = "Normal", nxt: str = "Normal", kind: str = "paragraph", default: bool = False) -> str:
        first = ' w:default="1"' if default else ""
        return (f'<w:style w:type="{kind}"{first} w:styleId="{sid}"><w:name w:val="{name}"/>'
                + (f'<w:basedOn w:val="{based}"/>' if based and not default else "")
                + (f'<w:next w:val="{nxt}"/>' if kind == "paragraph" else "") + "<w:qFormat/>"
                + (f"<w:pPr>{ppr}</w:pPr>" if ppr else "") + (f"<w:rPr>{rpr}</w:rPr>" if rpr else "") + "</w:style>")

    def sz(points: float) -> str:
        return f'<w:sz w:val="{int(points * 2)}"/><w:szCs w:val="{int(points * 2)}"/>'

    tight = '<w:spacing w:before="{b}" w:after="{a}" w:line="288" w:lineRule="auto"/>'
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {W_NS}>'
            f'<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:cs="{font}" w:eastAsia="{font}"/>'
            f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/><w:lang w:val="en-US"/></w:rPr></w:rPrDefault>'
            f'<w:pPrDefault><w:pPr><w:spacing w:after="{after}" w:line="{line}" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
            + style("Normal", "Normal", default=True, based="")
            + style("Title", "Title", '<w:spacing w:before="0" w:after="240" w:line="288" w:lineRule="auto"/><w:jc w:val="center"/>', "<w:b/><w:bCs/>" + sz(20))
            + style("Subtitle", "Subtitle", '<w:spacing w:before="0" w:after="240" w:line="288" w:lineRule="auto"/><w:jc w:val="center"/>',
                    '<w:color w:val="444444"/>' + sz(14))
            + style("Heading1", "heading 1", "<w:keepNext/>" + tight.format(b=240, a=120) + '<w:outlineLvl w:val="0"/>', "<w:b/><w:bCs/>" + sz(16))
            + style("Heading2", "heading 2", "<w:keepNext/>" + tight.format(b=240, a=120) + '<w:outlineLvl w:val="1"/>', "<w:b/><w:bCs/>" + sz(13))
            + style("Heading3", "heading 3", "<w:keepNext/>" + tight.format(b=240, a=120) + '<w:outlineLvl w:val="2"/>', "<w:b/><w:bCs/><w:i/><w:iCs/>" + sz(12))
            + style("Caption", "caption", '<w:spacing w:before="80" w:line="312" w:lineRule="auto"/>', sz(10))
            + style("Quote", "Quote", '<w:ind w:left="720" w:right="720"/>', "<w:i/><w:iCs/>")
            + style("ListParagraph", "List Paragraph", "<w:contextualSpacing/>")
            + style("Bibliography", "Bibliography", '<w:spacing w:line="288" w:lineRule="auto"/><w:ind w:left="720" w:hanging="720"/>')
            + style("SourceCode", "Source Code", '<w:shd w:val="clear" w:color="auto" w:fill="F3F3F3"/><w:spacing w:line="312" w:lineRule="auto"/>',
                    '<w:rFonts w:ascii="Courier New" w:hAnsi="Courier New" w:cs="Courier New"/>' + sz(10))
            + style("Header", "header", '<w:spacing w:after="0" w:line="240" w:lineRule="auto"/>', nxt="Header")
            + style("Footer", "footer", '<w:spacing w:after="0" w:line="240" w:lineRule="auto"/>', nxt="Footer")
            + style("FootnoteText", "footnote text", '<w:spacing w:after="0" w:line="240" w:lineRule="auto"/>', sz(10), nxt="FootnoteText")
            + '<w:style w:type="character" w:styleId="FootnoteReference"><w:name w:val="footnote reference"/><w:rPr><w:vertAlign w:val="superscript"/></w:rPr></w:style>'
            + '<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/><w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr></w:style>'
            + '<w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/><w:tblPr><w:tblInd w:w="0" w:type="dxa"/>'
              '<w:tblCellMar><w:top w:w="60" w:type="dxa"/><w:left w:w="100" w:type="dxa"/><w:bottom w:w="60" w:type="dxa"/><w:right w:w="100" w:type="dxa"/>'
              "</w:tblCellMar></w:tblPr></w:style>"
            + '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:basedOn w:val="TableNormal"/><w:pPr><w:spacing w:after="0" '
              'w:line="264" w:lineRule="auto"/></w:pPr><w:tblPr><w:tblBorders>'
            + "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="000000"/>' for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
            + "</w:tblBorders></w:tblPr></w:style></w:styles>")


def _numbering(lists: list[str]) -> str:
    def levels(kind: str) -> str:
        out = []
        for i in range(9):
            if kind == "bullet":
                glyph, font = [("•", "Symbol"), ("o", "Courier New"), ("▪", "Arial")][i % 3]
                fmt = (f'<w:numFmt w:val="bullet"/><w:lvlText w:val="{glyph}"/><w:lvlJc w:val="left"/>')
                rpr = f'<w:rPr><w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:hint="default"/></w:rPr>' if font != "Symbol" else ""
            else:
                kind_fmt, text = [("decimal", f"%{i + 1}."), ("lowerLetter", f"%{i + 1}."), ("lowerRoman", f"%{i + 1}.")][i % 3]
                fmt, rpr = f'<w:numFmt w:val="{kind_fmt}"/><w:lvlText w:val="{text}"/><w:lvlJc w:val="left"/>', ""
            out.append(f'<w:lvl w:ilvl="{i}"><w:start w:val="1"/>{fmt}<w:pPr><w:ind w:left="{720 * (i + 1)}" w:hanging="360"/></w:pPr>{rpr}</w:lvl>')
        return "".join(out)

    nums = "".join(f'<w:num w:numId="{n}"><w:abstractNumId w:val="{0 if kind == "bullet" else 1}"/>'
                   + ('<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride>' if kind == "number" else "") + "</w:num>"
                   for n, kind in enumerate(lists, 1))
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:numbering {W_NS}>'
            f'<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>{levels("bullet")}</w:abstractNum>'
            f'<w:abstractNum w:abstractNumId="1"><w:multiLevelType w:val="hybridMultilevel"/>{levels("number")}</w:abstractNum>{nums}</w:numbering>')


def _field(code: str) -> str:
    """A field Word fills in: PAGE (this page's number), NUMPAGES (how many pages there are)."""
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve"> {code} </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>')


def _band(w: _Writer, page: dict, which: str) -> str:
    """The one paragraph of the header or the footer: its text at the left, the centre and the right, with the page
    number where page setup puts it. "" when there is nothing to show."""
    given = page.get(which) if isinstance(page.get(which), dict) else {}
    texts = {slot: " ".join(str(given.get(slot) or "").split()) for slot in SLOTS}
    runs = {slot: w.run(texts[slot], {}) for slot in SLOTS}
    number = page.get("page_number") if isinstance(page.get("page_number"), dict) else {}
    if number.get("place") == which:
        slot = number.get("align") if number.get("align") in SLOTS else "center"
        kind = number.get("format")
        runs[slot] += ((w.run(" ", {}) if texts[slot] else "") + (w.run("Page ", {}) if kind == "page" else "") + _field("PAGE")
                       + (w.run(" of ", {}) + _field("NUMPAGES") if kind == "of" else ""))
    if not any(runs.values()):
        return ""
    tabs = f'<w:tabs><w:tab w:val="center" w:pos="{twips(w.text_width / 2)}"/><w:tab w:val="right" w:pos="{twips(w.text_width)}"/></w:tabs>'
    tab = "<w:r><w:tab/></w:r>"
    body = runs["left"] + (tab + runs["center"] if runs["center"] or runs["right"] else "") + (tab + runs["right"] if runs["right"] else "")
    return f'<w:p><w:pPr><w:pStyle w:val="{which.capitalize()}"/>{tabs}</w:pPr>{body}</w:p>'


def write(out: Path, root: Node, page: dict, title: str = "", cite=None, bibliography: list[Node] | None = None, files=None,
          anchors: bool = False, references_title: str = "References", math=None) -> list[str]:
    """Write `root` to `out` as a .docx. `cite(index, parts)` gives a citation's inline content (strings and inline
    nodes); `bibliography` holds one node per entry; `files(src)` gives the path of an embedded file, or None;
    `math(latex, display)` gives an equation's OMML, or None to write its LaTeX as text (no note is made of that here).
    Returns notes about anything left out."""
    cite = cite or (lambda index, parts: ["(" + "; ".join(k for k, _ in parts) + ")"])
    w = _Writer(page, cite, files or (lambda src: None), anchors, math)
    body = w.blocks(root)
    if bibliography:
        body += f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>{w.run(references_title, {})}</w:p>'
        body += "".join(f'<w:p><w:pPr><w:pStyle w:val="Bibliography"/></w:pPr>{"".join(w.inline(c, {}) for c in entry.children)}</w:p>' for entry in bibliography)
    m = page.get("margins", {})
    orient = ' w:orient="landscape"' if page.get("orientation") == "landscape" else ""
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    wml = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    # the other parts of the document, each with the id document.xml names it by: (file, kind, id, XML)
    extra: list[tuple[str, str, str, str]] = []
    if w.notes:
        quiet = '<w:p><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/></w:pPr><w:r><w:{}/></w:r></w:p>'
        extra.append(("footnotes.xml", "footnotes", "rId4",
                      f'{head}<w:footnotes {W_NS}><w:footnote w:type="separator" w:id="-1">{quiet.format("separator")}</w:footnote>'
                      f'<w:footnote w:type="continuationSeparator" w:id="0">{quiet.format("continuationSeparator")}</w:footnote>{"".join(w.notes)}</w:footnotes>'))
    bands, refs = {"header": _band(w, page, "header"), "footer": _band(w, page, "footer")}, ""
    tags = {"header": "hdr", "footer": "ftr"}
    for n, which in enumerate(("header", "footer")):
        if bands[which]:
            extra.append((f"{which}1.xml", which, f"rId{5 + n}", f'{head}<w:{tags[which]} {W_NS}>{bands[which]}</w:{tags[which]}>'))
            refs += f'<w:{which}Reference w:type="default" r:id="rId{5 + n}"/>'
    first = bool(page.get("first_page_different")) and any(bands.values())
    if first:  # a first page that differs has a header and a footer of its own, with nothing in them
        for n, which in enumerate(("header", "footer")):
            extra.append((f"{which}2.xml", which, f"rId{7 + n}",
                          f'{head}<w:{tags[which]} {W_NS}><w:p><w:pPr><w:pStyle w:val="{which.capitalize()}"/></w:pPr></w:p></w:{tags[which]}>'))
            refs += f'<w:{which}Reference w:type="first" r:id="rId{7 + n}"/>'
    number = page.get("page_number") if isinstance(page.get("page_number"), dict) else {}
    try:
        start = max(0, int(number.get("start") or 1))
    except (TypeError, ValueError):
        start = 1
    edge = {side: twips(min(36.0, float(m.get(side, 72)) / 2)) for side in ("top", "bottom")}  # where the header and the footer stand
    sect = (f'<w:sectPr>{refs}<w:pgSz w:w="{twips(w.paper[0])}" w:h="{twips(w.paper[1])}"{orient}/>'
            f'<w:pgMar w:top="{twips(float(m.get("top", 72)))}" w:right="{twips(float(m.get("right", 72)))}" w:bottom="{twips(float(m.get("bottom", 72)))}" '
            f'w:left="{twips(float(m.get("left", 72)))}" w:header="{edge["top"]}" w:footer="{edge["bottom"]}" w:gutter="0"/>'
            + (f'<w:pgNumType w:start="{start}"/>' if start != 1 else "") + ("<w:titlePg/>" if first else "") + "</w:sectPr>")
    document = f'{head}<w:document {W_NS}><w:body>{body or "<w:p/>"}{sect}</w:body></w:document>'
    kinds = {"hyperlink": "hyperlink", "image": "image"}
    base = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

    def links(found: list) -> str:
        return "".join(f'<Relationship Id="{rid}" Type="{base}/{kinds[kind]}" Target="{escape(target, {chr(34): "&quot;"})}"'
                       + (' TargetMode="External"' if external else "") + "/>" for rid, kind, target, external in found)

    opening = f'{head}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    rels = (f'{opening}<Relationship Id="rId1" Type="{base}/styles" Target="styles.xml"/><Relationship Id="rId2" Type="{base}/numbering" Target="numbering.xml"/>'
            f'<Relationship Id="rId3" Type="{base}/settings" Target="settings.xml"/>'
            + "".join(f'<Relationship Id="{rid}" Type="{base}/{kind}" Target="{name}"/>' for name, kind, rid, _ in extra)
            + links(w.rels) + "</Relationships>")
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
             + "".join(f'<Default Extension="{ext[1:]}" ContentType="{kind}"/>' for ext, kind in IMAGE_TYPES.items())
             + '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
               '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
               '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
               '<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>'
             + "".join(f'<Override PartName="/word/{name}" ContentType="{wml}.{kind}+xml"/>' for name, kind, _, _ in extra)
             + '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>')
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:title>{text_xml(title)}</dc:title></cp:coreProperties>")
    package = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
               f'<Relationship Id="rId1" Type="{base}/officeDocument" Target="word/document.xml"/>'
               '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
               "</Relationships>")
    settings = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:settings {W_NS}><w:defaultTabStop w:val="720"/>'
                + ('<w:footnotePr><w:footnote w:id="-1"/><w:footnote w:id="0"/></w:footnotePr>' if w.notes else "") +
                '<w:compat><w:compatSetting w:name="compatibilityMode" w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat></w:settings>')
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", package)
        z.writestr("docProps/core.xml", core)
        z.writestr("word/document.xml", document)
        z.writestr("word/styles.xml", _styles(page))
        z.writestr("word/numbering.xml", _numbering(w.lists))
        z.writestr("word/settings.xml", settings)
        z.writestr("word/_rels/document.xml.rels", rels)
        for name, _, _, xml in extra:
            z.writestr(f"word/{name}", xml)
        if w.note_rels:
            z.writestr("word/_rels/footnotes.xml.rels", f"{opening}{links(w.note_rels)}</Relationships>")
        for name, data in w.media.items():
            z.writestr(f"word/media/{name}", data)
    return w.warnings

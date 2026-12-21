"""Read a Word document into the writer's own form (richdoc.py): the reverse of docxwrite.py.

A .docx is a zip of XML defined by a published standard (ECMA-376, Office Open XML), read here directly, with the
standard library (Pillow only turns a picture a browser cannot show into a PNG).

    read(data, name="") -> {"title", "html", "page", "pictures": {file name: bytes}, "notes": [...], "counts": {...}}

What is carried over, because the writer has a place for it:

  paragraphs      with their alignment, indents, spacing before and after, and line spacing
  styles          Title, Subtitle, Heading 1 to 3 (deeper headings become level 3), Caption, Quote; any other style is
                  read for the formatting it gives and the paragraph becomes body text with that formatting
  text            bold, italic, underline, strike-through, superscript and subscript, font, size, colour, highlight
  lists           bulleted and numbered, nested by level
  tables          with merged cells and column widths; a table inside a table becomes lines of text
  pictures        a picture alone in its paragraph becomes a figure at its share of the text width, with the Caption
                  paragraph after it as its caption; a picture in a line of text stays in the line
  footnotes       and endnotes, which become footnotes
  links           to web addresses
  equations       Word's own (in document.xml and footnotes.xml) become the writer's, through Pandoc (equations.py): a
                  paragraph holding one equation alone (and perhaps its number "(n)") becomes an equation on its own
                  line, numbered when the number is there; any other stays in its sentence. Without Pandoc, or one it
                  cannot convert, an equation becomes its plain text, and the notes say how many
  page            paper size, orientation, margins, the body font and its size, line spacing, space after a paragraph,
                  a simple header and footer, and the page number
  text boxes      framed text (paragraphs in a w:framePr, as the writer's own export sets a box) and Word's text boxes
                  become the writer's text boxes, with their width, side, wrapping and border; what a box cannot hold
                  (a list, a table, a picture) follows it; a box inside a table becomes its paragraphs; the notes say both

What is not, and is said in `notes` so that nothing changes without a word:

  tracked changes are taken as accepted (insertions kept, deletions dropped), comments are left out
  citations a reference manager put in (Zotero, Mendeley, EndNote, Word's own) stay as the text Word showed
  a table of contents is left out (the writer has none to keep up to date)
  columns, section-by-section page setups, drawn shapes, charts and embedded objects
"""

from __future__ import annotations

import html
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import PurePosixPath

from . import equations, programs, richdoc

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
V = "{urn:schemas-microsoft-com:vml}"
REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
DC = "{http://purl.org/dc/elements/1.1/}"

ET.register_namespace("w", W[1:-1])  # an equation's XML is written with Word's own prefixes (m:, w:) for Pandoc
ET.register_namespace("m", M[1:-1])
NUMBER = re.compile(r"^\(\d+\)$")  # a numbered equation's number, as Word and docxwrite.py set it

PAPER = {"letter": (612.0, 792.0), "a4": (595.3, 841.9), "legal": (612.0, 1008.0)}  # points, as docxwrite.py
SHOWN = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")  # pictures a browser shows as they are
HIGHLIGHT = {"yellow": "ffff00", "green": "00ff00", "cyan": "00ffff", "magenta": "ff00ff", "blue": "0000ff", "red": "ff0000",
             "darkBlue": "000080", "darkCyan": "008080", "darkGreen": "008000", "darkMagenta": "800080", "darkRed": "800000",
             "darkYellow": "808000", "darkGray": "808080", "lightGray": "c0c0c0", "black": "000000", "white": "ffffff"}
ALIGN = {"left": "left", "start": "left", "center": "center", "right": "right", "end": "right", "both": "justify", "distribute": "justify"}
CITED = re.compile(r"ZOTERO_ITEM|CSL_CITATION|EN\.CITE|Mendeley Citation|^\s*CITATION\b", re.I)
LISTED = re.compile(r"ZOTERO_BIBL|Mendeley Bibliography|EN\.REFLIST|^\s*BIBLIOGRAPHY\b", re.I)


MAX_PART = 64 * 2**20        # bytes: one part of a Word file (its text, its notes), unpacked
MAX_PICTURE = 50 * 2**20     # bytes: one picture in it, unpacked
MAX_UNPACKED = 400 * 2**20   # bytes: all its parts together, unpacked (a file can be made to unpack to far more)


class NotWord(ValueError):
    """The file is not a Word document this can read; the message says what it is instead."""


def part(z: zipfile.ZipFile, name: str, cap: int | None = None) -> bytes:
    """One part of a Word file, refused when it unpacks to more than `cap` (MAX_PART). (zipfile stops at the size a
    part declares, so the declared size is what is checked.)"""
    cap = MAX_PART if cap is None else cap
    size = z.getinfo(name).file_size
    if size > cap:
        raise NotWord(f"This Word document's {name} unpacks to {size / 2**20:,.0f} MB, more than is read ({cap // 2**20} MB).")
    return z.read(name)


def check_size(z: zipfile.ZipFile) -> None:
    """Refuse a Word file whose parts together unpack to more than MAX_UNPACKED."""
    total = sum(info.file_size for info in z.infolist())
    if total > MAX_UNPACKED:
        raise NotWord(f"This Word document unpacks to {total / 2**20:,.0f} MB, more than is read ({MAX_UNPACKED // 2**20} MB).")


def _val(el, name: str = "val") -> str:
    return el.get(f"{W}{name}", "") if el is not None else ""


def _on(el) -> bool | None:
    """A toggle such as <w:b/>: on when it is there (unless it says 0 or false), None when it is not there."""
    if el is None:
        return None
    return _val(el) not in ("0", "false", "off")


def _pt(twips: str) -> float | None:
    try:
        return round(int(float(twips)) / 20, 2)
    except (TypeError, ValueError):
        return None


def _num(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


class _Reader:
    def __init__(self, z: zipfile.ZipFile):
        self.z = z
        self.names = set(z.namelist())
        self.notes: list[str] = []
        self.counts: Counter = Counter()
        self.pictures: dict[str, bytes] = {}
        self._filed: dict[str, str] = {}   # a picture's part in the zip -> its file under figures/ ('' when it cannot be shown)
        self.fields: list[dict] = []       # the fields that are open (a field can run across runs and paragraphs)
        self.in_note = False
        self._after: list[tuple] = []      # blocks to put after the paragraph being read (Word's text boxes in it)
        self._hidden = False               # the paragraph being read had text that is left out (a table of contents' lines)
        self._styles()
        self._numbering()
        self.rels = {part: self._rels(part) for part in ("document", "footnotes", "endnotes")}
        self.foot = self._notes("footnotes", "footnote")
        self.end = self._notes("endnotes", "endnote")
        self.page: dict = {}
        self.text_width = 468.0
        self.converted: dict = {}  # an equation element -> (latex, display), or None where it was not converted

    def convert_equations(self, body) -> None:
        """Every equation of the body and the footnotes (an m:oMathPara, or an m:oMath not inside one), in document
        order, converted to LaTeX in one Pandoc run."""
        found: list = []

        def collect(node) -> None:
            for child in node:
                if child.tag in (f"{M}oMathPara", f"{M}oMath"):
                    found.append(child)
                else:
                    collect(child)

        collect(body)
        for note in self.foot.values():
            collect(note)
        if found:
            done = equations.from_omml([ET.tostring(el, encoding="unicode") for el in found], programs.pandoc())
            self.converted = dict(zip(found, done))

    # -- the parts of the file
    def xml(self, name: str):
        return ET.fromstring(part(self.z, name)) if name in self.names else None

    def _rels(self, part: str) -> dict[str, tuple[str, bool]]:
        root = self.xml(f"word/_rels/{part}.xml.rels")
        if root is None:
            return {}
        return {r.get("Id", ""): (r.get("Target", ""), r.get("TargetMode") == "External") for r in root.iter(f"{REL}Relationship")}

    def _notes(self, part: str, tag: str) -> dict[str, ET.Element]:
        root = self.xml(f"word/{part}.xml")
        if root is None:
            return {}
        return {_val(n, "id"): n for n in root.iter(f"{W}{tag}") if _val(n, "type") in ("", "normal")}

    # -- styles: what kind of paragraph a style makes, and the formatting it gives
    def _styles(self) -> None:
        self.style: dict[str, dict] = {}
        self.normal, default_r, default_p = "", None, None
        root = self.xml("word/styles.xml")
        if root is not None:
            default_r = root.find(f"{W}docDefaults/{W}rPrDefault/{W}rPr")
            default_p = root.find(f"{W}docDefaults/{W}pPrDefault/{W}pPr")
            for s in root.iter(f"{W}style"):
                sid = _val(s, "styleId")
                self.style[sid] = {"name": _val(s.find(f"{W}name")).lower(), "based": _val(s.find(f"{W}basedOn")), "type": _val(s, "type"),
                                   "ppr": s.find(f"{W}pPr"), "rpr": s.find(f"{W}rPr")}
                if _val(s, "type") == "paragraph" and _val(s, "default") in ("1", "true"):
                    self.normal = sid
        self.normal = self.normal or "Normal"
        normal = self.style.get(self.normal, {})
        # the document's body text: what a paragraph with no formatting of its own looks like
        font, size = "", None
        for rpr in (default_r, normal.get("rpr")):
            if rpr is not None:
                font = self._font(rpr) or font
                size = float(_val(rpr.find(f"{W}sz")) or 0) / 2 or size
        self.font, self.size = font, size or 10.0
        line, after = 1.0, 0.0
        for ppr in (default_p, normal.get("ppr")):
            spacing = ppr.find(f"{W}spacing") if ppr is not None else None
            if spacing is not None:
                if _val(spacing, "line") and _val(spacing, "lineRule") in ("", "auto"):
                    line = round(int(_val(spacing, "line")) / 240, 2)
                if _val(spacing, "after"):
                    after = _pt(_val(spacing, "after")) or 0.0
        self.line, self.after = line, after

    def _font(self, rpr) -> str:
        fonts = rpr.find(f"{W}rFonts")
        if fonts is None:
            return ""
        name = _val(fonts, "ascii") or _val(fonts, "hAnsi")
        if not name and (_val(fonts, "asciiTheme") or _val(fonts, "hAnsiTheme")):
            theme = self.xml("word/theme/theme1.xml")
            which = "major" if "major" in (_val(fonts, "asciiTheme") or _val(fonts, "hAnsiTheme")) else "minor"
            latin = theme.find(f".//{A}{which}Font/{A}latin") if theme is not None else None
            name = latin.get("typeface", "") if latin is not None else ""
        return name

    def chain(self, sid: str) -> list[dict]:
        """A style and the styles it is based on, the base first, without the document's body style (its formatting is
        the page's own)."""
        out, seen = [], set()
        while sid and sid in self.style and sid not in seen and sid != self.normal:
            seen.add(sid)
            out.append(self.style[sid])
            sid = self.style[sid]["based"]
        return out[::-1]

    def kind(self, sid: str) -> str:
        """What a paragraph style is to the writer: h1 to h3, title, subtitle, caption, quote, toc, or '' (body text)."""
        seen = set()
        while sid and sid not in seen:
            seen.add(sid)
            name = self.style.get(sid, {}).get("name") or re.sub(r"(?<=[A-Za-z])(?=\d)", " ", sid).lower()
            m = re.fullmatch(r"heading ?(\d)", name)
            if m:
                return f"h{min(int(m.group(1)), 3)}"
            if name in ("title", "subtitle", "caption"):
                return name
            if name in ("quote", "intense quote", "block text"):
                return "quote"
            if name.startswith("toc ") or name in ("toc heading", "table of figures"):
                return "toc"
            sid = self.style.get(sid, {}).get("based", "")
        return ""

    # -- numbering: whether a list is bulleted or numbered
    def _numbering(self) -> None:
        self.lists: dict[str, dict[str, str]] = {}
        root = self.xml("word/numbering.xml")
        if root is None:
            return
        abstract = {_val(a, "abstractNumId"): {_val(lvl, "ilvl"): _val(lvl.find(f"{W}numFmt")) for lvl in a.iter(f"{W}lvl")}
                    for a in root.iter(f"{W}abstractNum")}
        for num in root.iter(f"{W}num"):
            self.lists[_val(num, "numId")] = abstract.get(_val(num.find(f"{W}abstractNumId")), {})

    def listed(self, ppr, sid: str) -> tuple[str, int] | None:
        """(ul or ol, level) when the paragraph is a list item."""
        found = ppr.find(f"{W}numPr") if ppr is not None else None
        if found is None:
            for style in reversed(self.chain(sid)):
                if style["ppr"] is not None and style["ppr"].find(f"{W}numPr") is not None:
                    found = style["ppr"].find(f"{W}numPr")
                    break
        if found is None:
            return None
        num, level = _val(found.find(f"{W}numId")), _val(found.find(f"{W}ilvl")) or "0"
        if num in ("", "0"):
            return None
        fmt = self.lists.get(num, {}).get(level, "bullet")
        return ("ul" if fmt in ("bullet", "none", "") else "ol"), min(int(level) if level.isdigit() else 0, 8)

    # -- formatting
    def run_format(self, layers: list, heading: bool = False) -> dict:
        """The formatting of a run from its layers of <w:rPr>, the later ones winning. In a heading or a title the
        writer's own style gives the weight, the font, the size and the colour."""
        f: dict = {}
        for rpr in layers:
            if rpr is None:
                continue
            for key, tag in (("bold", "b"), ("italic", "i"), ("strike", "strike")):
                state = _on(rpr.find(f"{W}{tag}"))
                if state is not None:
                    f[key] = state
            if _on(rpr.find(f"{W}dstrike")):
                f["strike"] = True
            u = rpr.find(f"{W}u")
            if u is not None:
                f["underline"] = _val(u) not in ("none", "")
            vert = _val(rpr.find(f"{W}vertAlign"))
            if vert:
                f["vert"] = {"superscript": "sup", "subscript": "sub"}.get(vert, "")
            font = self._font(rpr)
            if font:
                f["font"] = font
            if _val(rpr.find(f"{W}sz")):
                f["size"] = float(_val(rpr.find(f"{W}sz"))) / 2
            colour = _val(rpr.find(f"{W}color"))
            if colour:
                f["color"] = "" if colour == "auto" else colour.lower()
            mark = _val(rpr.find(f"{W}highlight"))
            if mark:
                f["fill"] = HIGHLIGHT.get(mark, "")
            shade = _val(rpr.find(f"{W}shd"), "fill")
            if shade and shade != "auto" and not mark:
                f["fill"] = shade.lower()
        if f.get("font") == self.font:
            f.pop("font")
        if f.get("size") == self.size:
            f.pop("size")
        if f.get("color") in ("000000",):
            f.pop("color")
        if heading:
            for key in ("bold", "font", "size", "color"):
                f.pop(key, None)
        return {k: v for k, v in f.items() if v}

    def para_css(self, layers: list) -> str:
        """A paragraph's inline style from its layers of <w:pPr>, as the editor writes it."""
        css: dict[str, str] = {}
        for ppr in layers:
            if ppr is None:
                continue
            jc = _val(ppr.find(f"{W}jc"))
            if jc in ALIGN:
                css["text-align"] = ALIGN[jc]
            ind = ppr.find(f"{W}ind")
            if ind is not None:
                left = _pt(_val(ind, "left") or _val(ind, "start"))
                right = _pt(_val(ind, "right") or _val(ind, "end"))
                first, hanging = _pt(_val(ind, "firstLine")), _pt(_val(ind, "hanging"))
                if left is not None:
                    css["margin-left"] = f"{_num(left)}pt"
                if right is not None:
                    css["margin-right"] = f"{_num(right)}pt"
                if hanging:
                    css["text-indent"] = f"-{_num(hanging)}pt"
                elif first is not None:
                    css["text-indent"] = f"{_num(first)}pt"
            spacing = ppr.find(f"{W}spacing")
            if spacing is not None:
                before, after = _pt(_val(spacing, "before")), _pt(_val(spacing, "after"))
                if before is not None:
                    css["margin-top"] = f"{_num(before)}pt"
                if after is not None:
                    css["margin-bottom"] = f"{_num(after)}pt"
                if _val(spacing, "line") and _val(spacing, "lineRule") in ("", "auto"):
                    css["line-height"] = _num(int(_val(spacing, "line")) / 240)
        if css.get("text-align") == "left":
            css.pop("text-align")
        for name in ("margin-left", "margin-right", "text-indent"):
            if css.get(name) in ("0pt", "-0pt"):
                css.pop(name)
        if css.get("margin-bottom") == f"{_num(self.after)}pt":
            css.pop("margin-bottom")
        if css.get("line-height") == _num(self.line):
            css.pop("line-height")
        order = ("text-align", "margin-left", "margin-right", "text-indent", "margin-top", "margin-bottom", "line-height")
        return "; ".join(f"{k}: {css[k]}" for k in order if k in css)

    # -- pictures
    def picture(self, drawing, part: str) -> dict | None:
        """A picture of the document: its file under figures/, its width in points, how it sits, and its crop (what
        Word cut from each side: the file in the document is whole, and the crop is kept as a crop)."""
        blip = drawing.find(f".//{A}blip")
        rid = blip.get(f"{R}embed", "") if blip is not None else ""
        if not rid:  # an older picture: <v:imagedata r:id>
            data = drawing.find(f".//{V}imagedata")
            rid = data.get(f"{R}id", "") if data is not None else ""
        target, external = self.rels.get(part, {}).get(rid, ("", False))
        if not target or external:
            self.counts["shapes"] += 1
            return None
        member = target.lstrip("/") if target.startswith("/") else str(PurePosixPath("word") / target)
        if member not in self._filed:
            self._filed[member] = self._file(member)
        if not self._filed[member]:
            return None
        extent = drawing.find(f".//{WP}extent")
        width = int(extent.get("cx", "0")) / 12700 if extent is not None else 0.0
        if not width:  # (VML gives its size in a style: width:234pt)
            shape = drawing.find(f".//{V}shape")
            m = re.search(r"width:\s*([\d.]+)pt", shape.get("style", "")) if shape is not None else None
            width = float(m.group(1)) if m else 0.0
        anchor = drawing.find(f"{WP}anchor")
        wrap = ""
        if anchor is not None and (anchor.find(f"{WP}wrapSquare") is not None or anchor.find(f"{WP}wrapTight") is not None):
            side = anchor.findtext(f"{WP}positionH/{WP}align") or ""
            # at a side the text flows past the other side; in the middle, on both (where the picture is placed by a
            # distance and not by a side, it is not known which, and the text is left above and below)
            wrap = side if side in ("left", "right") else "both" if side == "center" else ""
        rect = drawing.find(f".//{A}srcRect")
        crop = ""
        if rect is not None:  # in thousandths of a percent; a negative amount adds a margin, which is none here
            try:
                cut = [max(0.0, int(rect.get(side) or 0) / 1000) for side in ("l", "t", "r", "b")]
            except ValueError:
                cut = []
            crop = richdoc.crop_text(richdoc.crop_of(" ".join(str(x) for x in cut)))
        return {"src": f"figures/{self._filed[member]}", "width": width, "wrap": wrap, "crop": crop}

    def _file(self, member: str) -> str:
        """Keep a picture for the document's figures/ folder; one a browser cannot show is made a PNG. '' when it
        cannot be read."""
        if member not in self.names or self.z.getinfo(member).file_size > MAX_PICTURE:
            self.counts["pictures lost"] += 1
            return ""
        data, name = self.z.read(member), PurePosixPath(member).name
        if PurePosixPath(name).suffix.lower() not in SHOWN:
            try:
                from PIL import Image

                with Image.open(io.BytesIO(data)) as im:
                    out = io.BytesIO()
                    im.convert("RGBA" if im.mode in ("P", "LA", "RGBA") else "RGB").save(out, format="PNG")
                data, name = out.getvalue(), f"{PurePosixPath(name).stem}.png"
            except Exception:  # noqa: BLE001 - a drawing format nothing here reads (EMF, WMF): said, not guessed
                self.counts["pictures lost"] += 1
                return ""
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or "picture.png"
        self.pictures[name] = data
        return name

    # -- the text of a paragraph
    def _field(self) -> dict | None:
        return self.fields[-1] if self.fields else None

    def _started(self, field: dict) -> None:
        """A field's code is complete: say what the field is."""
        code = field["code"].strip()
        m = re.match(r'HYPERLINK\s+"([^"]+)"', code)
        if m and r"\l" not in code:
            if re.match(r"(https?://|mailto:)", m.group(1)):  # as for a link of the document's relationships: no other schemes
                field["href"] = m.group(1)
        elif re.match(r"TOC\b", code):
            field["skip"] = True
            self.counts["contents"] += 1
        elif CITED.search(code):
            self.counts["citations"] += 1
        elif LISTED.search(code):
            self.counts["reference lists"] += 1

    def inline(self, node, layers: list, part: str, heading: bool = False, href: str = "") -> list[tuple]:
        """The inline content under `node` as items: ("text", text, format), ("br",), ("img", picture), ("note", html),
        ("pagebreak",), ("math", latex, display)."""
        out: list[tuple] = []
        for child in node:
            tag = child.tag
            if tag == f"{W}r":
                out += self.run(child, layers, part, heading, href)
            elif tag == f"{W}hyperlink":
                target, external = self.rels.get(part, {}).get(child.get(f"{R}id", ""), ("", False))
                out += self.inline(child, layers, part, heading, target if external and re.match(r"(https?://|mailto:)", target) else href)
            elif tag in (f"{W}ins", f"{W}moveTo"):
                self.counts["insertions"] += 1
                out += self.inline(child, layers, part, heading, href)
            elif tag in (f"{W}del", f"{W}moveFrom"):
                self.counts["deletions"] += 1
            elif tag == f"{W}sdt":
                content = child.find(f"{W}sdtContent")
                out += self.inline(content, layers, part, heading, href) if content is not None else []
            elif tag in (f"{W}smartTag", f"{W}customXml"):
                out += self.inline(child, layers, part, heading, href)
            elif tag == f"{W}fldSimple":
                field = {"code": _val(child, "instr"), "result": True}
                self._started(field)
                if not field.get("skip"):
                    out += self.inline(child, layers, part, heading, field.get("href", href))
            elif tag in (f"{M}oMath", f"{M}oMathPara"):
                done = self.converted.get(child)
                if done is not None and not href:
                    self.counts["equations kept"] += 1
                    out.append(("math", done[0], done[1]))
                    continue
                self.counts["equations"] += 1
                text = "".join(t.text or "" for t in child.iter(f"{M}t"))
                if text:
                    out.append(("text", text, self._href({}, href)))
        return out

    @staticmethod
    def _href(f: dict, href: str) -> dict:
        return f | {"href": href} if href else f

    def run(self, r, layers: list, part: str, heading: bool, href: str) -> list[tuple]:
        rpr = r.find(f"{W}rPr")
        char = self.chain(_val(rpr.find(f"{W}rStyle"))) if rpr is not None and rpr.find(f"{W}rStyle") is not None else []
        if any(s["name"] == "hyperlink" for s in char):
            char = []  # a link's blue and its underline are the link's own look
        f = self.run_format([*layers, *(s["rpr"] for s in char), rpr], heading)
        out: list[tuple] = []
        for el in r:
            tag = el.tag
            field = self._field()
            if tag == f"{W}fldChar":
                kind = _val(el, "fldCharType")
                if kind == "begin":
                    self.fields.append({"code": "", "result": False})
                elif kind == "separate" and field is not None:
                    field["result"] = True
                    self._started(field)
                elif kind == "end" and self.fields:
                    done = self.fields.pop()
                    if not done["result"]:
                        self._started(done)
                continue
            if tag == f"{W}instrText":
                if field is not None and not field["result"]:
                    field["code"] += el.text or ""
                continue
            if field is not None and (not field["result"] or any(x.get("skip") for x in self.fields)):
                self._hidden = self._hidden or any(x.get("skip") for x in self.fields)
                continue  # a field's code, or the lines of a table of contents
            link = next((x["href"] for x in reversed(self.fields) if x.get("href")), href)
            if tag == f"{W}t":
                if el.text:
                    out.append(("text", el.text, self._href(f, link)))
            elif tag == f"{W}tab":
                out.append(("text", " ", self._href(f, link)))
            elif tag in (f"{W}br", f"{W}cr"):
                out.append(("pagebreak",) if _val(el, "type") == "page" else ("br",))
            elif tag == f"{W}noBreakHyphen":
                out.append(("text", "‑", self._href(f, link)))
            elif tag in (f"{W}drawing", f"{W}pict", f"{W}object"):
                found = self.picture(el, part)
                if found:
                    out.append(("img", found))
            elif tag == f"{MC}AlternateContent":
                use = el.find(f"{MC}Choice")
                use = use if use is not None else el.find(f"{MC}Fallback")
                boxes = list(use.iter(f"{W}txbxContent")) if use is not None else []
                if boxes:
                    # each box takes the settings of the drawing it is in (the nearest wp:anchor or wp:inline)
                    shape_of = {}
                    for anchor in use.iter():
                        if anchor.tag in (f"{WP}anchor", f"{WP}inline"):
                            attrs = self.shape_box(anchor)
                            for inner in anchor.iter(f"{W}txbxContent"):
                                shape_of[id(inner)] = attrs
                    for box in boxes:  # each box's paragraphs are read apart, so two boxes in one paragraph stay two
                        attrs = shape_of.get(id(box)) or self.shape_box(None)
                        saved, self._after = self._after, []
                        try:
                            held = self.blocks(box, part)
                        finally:
                            self._after = saved
                        self._after.append(("box", attrs, held))
                elif use is not None:
                    for drawing in use.iter(f"{W}drawing"):
                        found = self.picture(drawing, part)
                        if found:
                            out.append(("img", found))
            elif tag in (f"{W}footnoteReference", f"{W}endnoteReference"):
                note = (self.foot if tag == f"{W}footnoteReference" else self.end).get(_val(el, "id"))
                if tag == f"{W}endnoteReference":
                    self.counts["endnotes"] += 1
                if note is not None and not self.in_note:
                    out.append(("note", self.note(note, "footnotes" if tag == f"{W}footnoteReference" else "endnotes")))
        return out

    def shape_box(self, anchor) -> tuple[int, str, str, bool]:
        """(width share, align, wrap, border) of a Word text box, from the wp:anchor or wp:inline of its drawing: the
        share of the text width its extent takes; at a side (wp:positionH/wp:align) with square or tight wrapping, it is
        wrapped on that side, without, aligned to it; a border unless its line (a:ln) has no fill. What is not said
        (or no drawing, `anchor` None) is the new box's: 50, centred, a border."""
        share, align, wrap = 50, "", ""
        if anchor is not None:
            extent = anchor.find(f"{WP}extent")
            try:
                cx = int(extent.get("cx", "")) if extent is not None else 0
            except ValueError:
                cx = 0
            if cx > 0:
                share = max(10, min(100, round(100 * (cx / 12700) / self.text_width)))
            side = anchor.findtext(f"{WP}positionH/{WP}align") or ""
            wrapped = anchor.find(f"{WP}wrapSquare") is not None or anchor.find(f"{WP}wrapTight") is not None
            if side in ("left", "right"):
                wrap, align = (side, "") if wrapped else ("", side)
        line = anchor.find(f".//{A}ln") if anchor is not None else None
        border = not (line is not None and line.find(f"{A}noFill") is not None)
        return share, align, wrap, border

    def note(self, note, part: str) -> str:
        """A footnote's words as inline HTML: its paragraphs, a line break between them."""
        self.in_note = True
        try:
            lines = [self.to_html(self.inline(p, [], part)).strip() for p in note.iter(f"{W}p")]
        finally:
            self.in_note = False
        return "<br>".join(line for line in lines if line)

    @staticmethod
    def to_html(items: list[tuple]) -> str:
        """Inline items as HTML. Runs of the same formatting are written as one."""
        merged: list[tuple] = []
        for item in items:
            if item[0] == "text" and merged and merged[-1][0] == "text" and merged[-1][2] == item[2]:
                merged[-1] = ("text", merged[-1][1] + item[1], item[2])
            else:
                merged.append(item)
        out = []
        for item in merged:
            if item[0] == "br":
                out.append("<br>")
            elif item[0] == "img":
                out.append(f'<img src="{html.escape(item[1]["src"])}">')
            elif item[0] == "note":
                out.append(f'<span data-footnote="true" data-id="{richdoc.new_id()}">{item[1]}</span>')
            elif item[0] == "math":  # in a sentence: one Word set on its own line keeps that look
                out.append(f'<span data-math="{html.escape(("\\displaystyle " if item[2] else "") + item[1])}"></span>')
            elif item[0] == "text":
                f, text = item[2], html.escape(item[1], quote=False)
                if f.get("vert"):
                    text = f"<{f['vert']}>{text}</{f['vert']}>"
                for key, tag in (("strike", "s"), ("underline", "u"), ("italic", "em"), ("bold", "strong")):
                    if f.get(key):
                        text = f"<{tag}>{text}</{tag}>"
                css = [f"font-family: {f['font']}"] if f.get("font") else []
                css += [f"font-size: {_num(f['size'])}pt"] if f.get("size") else []
                css += [f"color: #{f['color']}"] if f.get("color") else []
                css += [f"background-color: #{f['fill']}"] if f.get("fill") else []
                if css:
                    text = f'<span style="{html.escape("; ".join(css))}">{text}</span>'
                if f.get("href"):
                    text = f'<a href="{html.escape(f["href"])}">{text}</a>'
                out.append(text)
        return "".join(out)

    # -- blocks
    def paragraph(self, p, part: str) -> list[tuple]:
        """One paragraph as blocks: ("html", text), ("li", kind, level, text), ("figure", picture), ("caption", text),
        ("quote", text), ("break",); a framed one (not a heading, a caption or a picture alone) as ("boxed", key, block)
        with key (w:w, w:xAlign, w:wrap, bordered); then a ("box", attrs, blocks) for each of Word's text boxes in it."""
        ppr = p.find(f"{W}pPr")
        sid = _val(ppr.find(f"{W}pStyle")) if ppr is not None and ppr.find(f"{W}pStyle") is not None else ""
        kind = self.kind(sid)
        known = kind in ("h1", "h2", "h3", "title", "subtitle", "caption")
        styles = [] if known else self.chain(sid)
        self._hidden = False
        items = self.inline(p, [s["rpr"] for s in styles], part, heading=kind in ("h1", "h2", "h3", "title", "subtitle"))
        after, self._after = self._after, []
        if kind == "toc" or (not items and (self._hidden or any(x.get("skip") for x in self.fields))):
            return after
        out: list[tuple] = []
        if ppr is not None and _on(ppr.find(f"{W}pageBreakBefore")):
            out.append(("break",))
        while items and items[0][0] == "pagebreak":
            out.append(("break",))
            items = items[1:]
        trailing = 0
        while items and items[-1][0] == "pagebreak":
            trailing += 1
            items = items[:-1]
        items = [("br",) if item[0] == "pagebreak" else item for item in items]
        pictures = [item[1] for item in items if item[0] == "img"]
        display = self.display(items)
        words = "".join(item[1] for item in items if item[0] == "text").strip()
        css = self.para_css([*(s["ppr"] for s in styles), ppr])
        align = re.search(r"text-align: (\w+)", css)
        framepr = ppr.find(f"{W}framePr") if ppr is not None else None
        framed = framepr is not None and kind not in ("h1", "h2", "h3", "caption")  # text in a frame: a text box
        pictured = False
        if display and kind not in ("h1", "h2", "h3", "title", "subtitle", "caption"):
            latex, numbered = display
            attrs = f'data-math-display="{html.escape(latex)}"' + ("" if numbered else ' data-number="none"')
            listed = None if known or kind == "quote" else self.listed(ppr, sid)
            if listed:
                out.append(("li", listed[0], listed[1], f"<div {attrs}></div>"))
            else:
                out.append(("quote" if kind == "quote" else "html", f"<div {attrs}></div>"))
        elif pictures and not words and not any(item[0] in ("note", "math") for item in items):
            # a picture in a frame the text flows around (as the writer's own export sets a wrapped picture)
            pictured = True
            frame = ppr.find(f"{W}framePr") if ppr is not None else None
            framed = ""
            if frame is not None and _val(frame, "wrap") == "around":
                framed = {"left": "left", "right": "right", "center": "both"}.get(_val(frame, "xAlign"), "")
            out += [("figure", pic | {"align": align.group(1) if align else "left", "wrap": pic.get("wrap") or framed}) for pic in pictures]
        elif not words and not items:
            border = ppr.find(f"{W}pBdr/{W}bottom") if ppr is not None else None
            if border is not None and _val(border) not in ("", "nil", "none") and not framed:  # (a box's border is not a rule)
                out.append(("html", "<hr>"))
            elif framed or (not out and not trailing):  # (a framed one is a box, its page breaks kept outside it)
                out.append(("html", "<p></p>"))  # an empty line is part of how the page was laid out
        else:
            inner = self.to_html(items)
            listed = None if known or kind == "quote" else self.listed(ppr, sid)
            attr = f' style="{html.escape(css)}"' if css else ""
            if listed:
                # (a list item's indents are the list's own)
                mine = "; ".join(x for x in css.split("; ") if x and not x.startswith(("margin-left", "text-indent")))
                out.append(("li", listed[0], listed[1], f'<p{" style=" + chr(34) + html.escape(mine) + chr(34) if mine else ""}>{inner}</p>'))
            elif kind in ("h1", "h2", "h3"):
                out.append(("html", f"<{kind}{attr}>{inner}</{kind}>"))
            elif kind == "caption":
                # how wide the caption is: its frame's width (or the text's) less its indents
                frame = ppr.find(f"{W}framePr") if ppr is not None else None
                margins = [float(m) for m in re.findall(r"margin-(?:left|right): (-?[\d.]+)pt", css)]
                out.append(("caption", inner, {"frame": _pt(_val(frame, "w")) if frame is not None else None, "margins": sum(margins)}))
            elif kind in ("title", "subtitle"):
                out.append(("html", f'<p data-style="{kind}"{attr}>{inner}</p>'))
            elif kind == "quote":
                out.append(("quote", f"<p{attr}>{inner}</p>"))
            else:
                out.append(("html", f"<p{attr}>{inner}</p>"))
        if framed and not pictured:
            # consecutive paragraphs with the same frame and border are one box (render() gathers them)
            sides = ppr.find(f"{W}pBdr")
            bordered = sides is not None and any(
                sides.find(f"{W}{side}") is not None and _val(sides.find(f"{W}{side}")) not in ("", "nil", "none") for side in ("left", "top"))
            key = (_val(framepr, "w"), _val(framepr, "xAlign"), _val(framepr, "wrap"), bordered)
            out = [b if b[0] in ("break", "li") else ("boxed", key, b) for b in out]
        out += [("break",)] * trailing
        return out + after

    @staticmethod
    def display(items: list[tuple]) -> tuple[str, bool] | None:
        """(latex, numbered) when a paragraph's items, text of only spaces and tabs aside, are one equation, or one
        equation and then its number "(n)": the paragraph is an equation on its own line. Else None."""
        kept = [item for item in items if not (item[0] == "text" and not item[1].strip(" \t"))]
        if not kept or kept[0][0] != "math":
            return None
        if len(kept) == 1:
            return kept[0][1], False
        rest = kept[1:]  # the number, perhaps over several runs
        if all(item[0] == "text" for item in rest) and NUMBER.match("".join(item[1] for item in rest).strip()):
            latex = kept[0][1]
            return (latex[len("\\displaystyle "):] if latex.startswith("\\displaystyle ") else latex), True
        return None

    def table(self, tbl, part: str, nested: bool) -> list[tuple]:
        if nested:  # the writer's tables do not hold tables: its rows become lines
            self.counts["tables in tables"] += 1
            lines = []
            for tr in tbl.findall(f"{W}tr"):
                cells = [" ".join("".join(t.text or "" for t in tc.iter(f"{W}t")).split()) for tc in tr.findall(f"{W}tc")]
                lines.append(("html", f"<p>{html.escape(' | '.join(c for c in cells if c), quote=False)}</p>"))
            return lines
        grid = [(_pt(_val(col, "w")) or 0.0) for col in tbl.findall(f"{W}tblGrid/{W}gridCol")]
        rows = []
        for tr in tbl.findall(f"{W}tr"):
            header = tr.find(f"{W}trPr/{W}tblHeader") is not None
            cells, col = [], 0
            for tc in tr.findall(f"{W}tc"):
                pr = tc.find(f"{W}tcPr")
                span = int(_val(pr.find(f"{W}gridSpan")) or 1) if pr is not None and pr.find(f"{W}gridSpan") is not None else 1
                merge = pr.find(f"{W}vMerge") if pr is not None else None
                state = "" if merge is None else ("start" if _val(merge) == "restart" else "more")
                cells.append({"col": col, "span": span, "merge": state, "header": header, "tc": tc, "down": 1})
                col += span
            rows.append(cells)
        for i, cells in enumerate(rows):  # a cell merged downwards covers the cells under it that say "more"
            for cell in cells:
                if cell["merge"] == "start":
                    for below in rows[i + 1:]:
                        under = next((c for c in below if c["col"] == cell["col"] and c["merge"] == "more"), None)
                        if under is None:
                            break
                        cell["down"] += 1
        body = []
        for cells in rows:
            line = []
            for cell in cells:
                if cell["merge"] == "more":
                    continue
                inner = self.render(self.blocks(cell["tc"], part, nested=True), top=False) or "<p></p>"
                tag = "th" if cell["header"] else "td"
                attrs = (f' colspan="{cell["span"]}"' if cell["span"] > 1 else "") + (f' rowspan="{cell["down"]}"' if cell["down"] > 1 else "")
                widths = [round(w / 0.75) for w in grid[cell["col"]:cell["col"] + cell["span"]] if w]
                if len(widths) == cell["span"]:
                    attrs += f' colwidth="{",".join(str(w) for w in widths)}"'
                line.append(f"<{tag}{attrs}>{inner}</{tag}>")
            if line:
                body.append(f"<tr>{''.join(line)}</tr>")
        return [("html", f"<table><tbody>{''.join(body)}</tbody></table>")] if body else []

    def blocks(self, parent, part: str, nested: bool = False) -> list[tuple]:
        out: list[tuple] = []
        for child in parent:
            if child.tag == f"{W}p":
                out += self.paragraph(child, part)
            elif child.tag == f"{W}tbl":
                out += self.table(child, part, nested)
            elif child.tag == f"{W}sdt":
                content = child.find(f"{W}sdtContent")
                out += self.blocks(content, part, nested) if content is not None else []
            elif child.tag in (f"{W}ins", f"{W}moveTo", f"{W}customXml", f"{W}smartTag"):
                out += self.blocks(child, part, nested)
        return out

    def render(self, blocks: list[tuple], top: bool = True) -> str:
        """Blocks as HTML: list items gathered into lists by level, a caption joined to the figure before it, quotes
        gathered, framed paragraphs with the same frame gathered into a text box. A text box stands at the top level
        only: below it (`top` False, in a table's cell) a box's blocks are written as they are, and counted for the notes."""
        out: list[str] = []
        i = 0
        while i < len(blocks):
            b = blocks[i]
            if b[0] == "boxed":
                run = []
                while i < len(blocks) and blocks[i][0] == "boxed" and blocks[i][1] == b[1]:
                    run.append(blocks[i][2])
                    i += 1
                if not top:
                    self.counts["text boxes in tables"] += 1
                    out.append(self.render(run, top))
                    continue
                w, x, wrap, bordered = b[1]
                width = _pt(w) if w else None
                share = 100 if not w else 50 if width is None else max(10, min(100, round(100 * width / self.text_width)))
                side = {"left": "left", "right": "right", "center": "both"}.get(x, "") if wrap == "around" else ""
                text, more = self._box((share, x if not side and x in ("left", "right") else "", side, bordered), run)
                self.counts["text boxes with more"] += more  # (as for Word's text boxes: what follows its box is said)
                out.append(text)
                continue
            if b[0] == "box":
                if top:
                    text, more = self._box(b[1], b[2])
                    self.counts["text boxes with more"] += more
                    out.append(text)
                else:
                    self.counts["text boxes in tables"] += 1
                    out.append(self.render(b[2], top))
                i += 1
                continue
            if b[0] == "li":
                run = []
                while i < len(blocks) and blocks[i][0] == "li":
                    run.append(blocks[i])
                    i += 1
                out.append(self._list(run, min(item[2] for item in run)))
                continue
            if b[0] == "figure":
                pic, caption = b[1], ""
                said = None
                if i + 1 < len(blocks) and blocks[i + 1][0] == "caption":
                    caption, said = blocks[i + 1][1], blocks[i + 1][2]
                    i += 1
                share = max(5, min(100, round(100 * pic["width"] / self.text_width))) if pic["width"] else 100
                attrs = f' data-width="{share}"'
                if said is not None:  # a caption wider or narrower than its picture keeps its own width
                    words = max(10, min(100, round(100 * ((said["frame"] or self.text_width) - said["margins"]) / self.text_width)))
                    if abs(words - share) > 1:
                        attrs += f' data-caption-width="{words}"'
                if pic["wrap"]:
                    attrs += f' data-wrap="{pic["wrap"]}"'
                elif pic["align"] in ("left", "right") and share < 100:
                    attrs += f' data-align="{pic["align"]}"'
                if pic.get("crop"):
                    attrs += f' data-crop="{pic["crop"]}"'
                out.append(f'<figure{attrs}><img src="{html.escape(pic["src"])}"><figcaption>{caption}</figcaption></figure>')
            elif b[0] == "caption":  # a caption with no picture before it (a table's, say)
                out.append(f'<p data-style="caption">{b[1]}</p>')
            elif b[0] == "quote":
                run = []
                while i < len(blocks) and blocks[i][0] == "quote":
                    run.append(blocks[i][1])
                    i += 1
                out.append(f"<blockquote>{''.join(run)}</blockquote>")
                continue
            elif b[0] == "break":
                out.append('<div data-page-break="true"></div>')
            else:
                out.append(b[1])
            i += 1
        return "\n".join(out)

    @staticmethod
    def _held(block: tuple) -> bool:
        """Whether a block can stand in a text box: a paragraph (a quotation's too) without a picture, or an equation
        on its own line."""
        if block[0] not in ("html", "quote"):
            return False
        text = block[1]
        return (text.startswith("<p") and not text.startswith("<pre") and "<img" not in text) or text.startswith("<div data-math-display")

    def _box(self, attrs: tuple[int, str, str, bool], blocks: list[tuple]) -> tuple[str, bool]:
        """A text box of `attrs` (width share, align, wrap, border) holding the paragraphs and equations of `blocks`
        (one empty paragraph when there are none); the other blocks are written after it. Returns the HTML and whether
        there were other blocks."""
        share, align, wrap, bordered = attrs
        held = [b[1] for b in blocks if self._held(b)]
        rest = [b for b in blocks if not self._held(b)]
        tag = f'<div data-text-box="true" data-width="{share}"'
        if wrap:  # a wrapped box is not aligned
            tag += f' data-wrap="{wrap}"'
        elif align in ("left", "right"):
            tag += f' data-align="{align}"'
        if not bordered:
            tag += ' data-border="none"'
        self.counts["text boxes"] += 1
        text = f"{tag}>{''.join(held) or '<p></p>'}</div>"
        return (text + "\n" + self.render(rest) if rest else text), bool(rest)

    def _list(self, items: list[tuple], level: int) -> str:
        """A run of list items at `level` and deeper as one list; deeper items go inside the item before them."""
        out, done, i, kind = [], [], 0, items[0][1]
        while i < len(items):
            _, this, lvl, text = items[i]
            if lvl == level and this != kind:  # bullets after numbers, or the reverse: another list
                done.append(f"<{kind}>{''.join(out)}</{kind}>")
                out, kind = [], this
            if lvl > level:  # (a list that starts deeper than its first item's level)
                j = i
                while j < len(items) and items[j][2] > level:
                    j += 1
                out.append(f"<li>{self._list(items[i:j], min(x[2] for x in items[i:j]))}</li>")
                i = j
                continue
            j = i + 1
            while j < len(items) and items[j][2] > level:
                j += 1
            inner = self._list(items[i + 1:j], min(x[2] for x in items[i + 1:j])) if j > i + 1 else ""
            out.append(f"<li>{text}{inner}</li>")
            i = j
        return "".join(done) + f"<{kind}>{''.join(out)}</{kind}>"

    # -- the page
    def setup(self, body) -> None:
        sections = list(body.iter(f"{W}sectPr"))
        sect = body.find(f"{W}sectPr")
        sect = sect if sect is not None else (sections[-1] if sections else None)
        page: dict = {"line_spacing": self.line, "space_after": self.after, "font_size": self.size}
        if self.font:
            page["font"] = self.font
        if len(sections) > 1:
            self.counts["sections"] = len(sections)
        if sect is not None:
            size, margins = sect.find(f"{W}pgSz"), sect.find(f"{W}pgMar")
            if size is not None:
                w, h = _pt(_val(size, "w")) or 612.0, _pt(_val(size, "h")) or 792.0
                page["orientation"] = "landscape" if w > h or _val(size, "orient") == "landscape" else "portrait"
                short, long = min(w, h), max(w, h)
                name = min(PAPER, key=lambda k: abs(PAPER[k][0] - short) + abs(PAPER[k][1] - long))
                if abs(PAPER[name][0] - short) + abs(PAPER[name][1] - long) > 8:
                    self.notes.append(f"The paper is {_num(round(short / 72, 2))} by {_num(round(long / 72, 2))} inches, which the writer does not have: "
                                      f"{name.upper() if name == 'a4' else name.capitalize()} was taken.")
                page["size"] = name
            if margins is not None:
                page["margins"] = {side: _pt(_val(margins, side)) or 72.0 for side in ("top", "right", "bottom", "left")}
            if sect.find(f"{W}titlePg") is not None:
                page["first_page_different"] = True
            if sect.find(f"{W}cols") is not None and _val(sect.find(f"{W}cols"), "num") not in ("", "1"):
                self.counts["columns"] += 1
            start = _val(sect.find(f"{W}pgNumType"), "start")
            number: dict = {}
            for which in ("header", "footer"):
                ref = next((r for r in sect.findall(f"{W}{which}Reference") if _val(r, "type") == "default"), None)
                target = self.rels["document"].get(ref.get(f"{R}id", ""), ("", False))[0] if ref is not None else ""
                band = self.xml(str(PurePosixPath("word") / target)) if target else None
                if band is not None:
                    slots, numbered = self.band(band)
                    if any(slots.values()):
                        page[which] = slots
                    if numbered and not number:
                        number = {"place": which} | numbered
            if number:
                page["page_number"] = number | ({"start": int(start)} if start.isdigit() else {})
        width, height = PAPER[page.get("size", "letter")]
        if page.get("orientation") == "landscape":
            width, height = height, width
        m = page.get("margins", {})
        self.text_width = max(72.0, width - float(m.get("left", 72)) - float(m.get("right", 72)))
        self.page = page

    def band(self, root) -> tuple[dict, dict | None]:
        """A header or a footer as the writer keeps one: a line of text at the left, the centre and the right, and
        where the page number stands in it."""
        slots, number = {"left": "", "center": "", "right": ""}, None
        for p in root.iter(f"{W}p"):
            parts, codes = [""], [""]
            for run in p.iter():  # the text between the tabs (a tab stop in the paragraph's settings is not a tab)
                if run.tag == f"{W}fldSimple":
                    codes[-1] += _val(run, "instr")
                if run.tag != f"{W}r":
                    continue
                for el in run:
                    if el.tag in (f"{W}tab", f"{W}ptab"):
                        parts.append("")
                        codes.append("")
                    elif el.tag == f"{W}t":
                        parts[-1] += el.text or ""
                    elif el.tag == f"{W}instrText":
                        codes[-1] += el.text or ""
                    elif el.tag == f"{W}fldChar" and _val(el, "fldCharType") == "begin":
                        codes[-1] += " "  # (two fields side by side are two codes)
            if not any(x.strip() for x in parts + codes):
                continue
            jc = ALIGN.get(_val(p.find(f"{W}pPr/{W}jc")), "left")
            # where each part stands: the paragraph's tab stops say (Word's header has a centre stop, then a right one)
            stops = [_val(t) for t in p.findall(f"{W}pPr/{W}tabs/{W}tab") if _val(t) in ("center", "right")]
            where = [jc if jc != "justify" else "left"] if len(parts) == 1 else ["left", *(stops or ["center", "right"])]
            for slot, text, code in zip(where, parts, codes):
                if re.search(r"\bPAGE\b", code):
                    # the number itself is the field's result: what is around it says how it reads
                    number = {"align": slot, "format": "of" if "NUMPAGES" in code else "page" if re.search(r"page\s", text, re.I) else "n"}
                elif text.strip() and not slots[slot]:
                    slots[slot] = " ".join(text.split())[:200]
        return slots, number


def read(data: bytes, name: str = "") -> dict:
    """A Word document (.docx, as bytes) as the writer's HTML, with its page setup, its pictures and notes on what was
    not carried over."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        old = data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
        raise NotWord("This is a Word 97-2003 file (.doc). Open it in Word and save it as a Word Document (.docx) first." if old
                      else "This is not a Word document (.docx).") from None
    with z:
        if "word/document.xml" not in z.namelist():
            raise NotWord("This is not a Word document (.docx): it has no word/document.xml.")
        check_size(z)
        r = _Reader(z)
        body = r.xml("word/document.xml").find(f"{W}body")
        if body is None:
            raise NotWord("This Word document has no body.")
        r.setup(body)
        r.convert_equations(body)
        blocks = r.blocks(body, "document")
        text = r.render(blocks)
        core = r.xml("docProps/core.xml")
        comments = r.xml("word/comments.xml")
        r.counts["comments"] = len(list(comments.iter(f"{W}comment"))) if comments is not None else 0
    root = richdoc.parse(text or "<p></p>")
    richdoc.ensure_ids(root)
    title = next((" ".join(richdoc.inline_text(n).split()) for n in root.walk() if n.attrs.get("data-style") == "title"), "")
    if not title and core is not None:
        title = (core.findtext(f"{DC}title") or "").strip()
    title = title or next((" ".join(richdoc.inline_text(n).split()) for n in root.walk() if n.tag == "h1"), "")
    title = title or PurePosixPath(name.replace("\\", "/")).stem.replace("_", " ").strip()
    c = r.counts
    said = [
        (c["insertions"] or c["deletions"], f"Tracked changes were taken as accepted: {c['insertions']} insertions kept, {c['deletions']} deletions dropped."),
        (c["comments"], f"{c['comments']} comments were left out."),
        (c["citations"], f"{c['citations']} citations from a reference manager were kept as the text Word showed; they are not linked to this wiki's papers."),
        (c["reference lists"], "The reference list a reference manager made was kept as text."),
        (c["equations"], f"{c['equations']} equations became plain text."),
        (c["equations kept"], f"{c['equations kept']} equations were kept as equations."),
        (c["text boxes"], f"{c['text boxes']} text boxes kept as text boxes."),
        (c["text boxes with more"], f"{c['text boxes with more']} text boxes held lists, tables or pictures; those follow their box."),
        (c["text boxes in tables"], f"{c['text boxes in tables']} text boxes inside tables became ordinary paragraphs."),
        (c["contents"], "The table of contents was left out."),
        (c["endnotes"], f"{c['endnotes']} endnotes became footnotes."),
        (c["tables in tables"], f"{c['tables in tables']} tables inside tables became lines of text."),
        (c["pictures lost"], f"{c['pictures lost']} pictures could not be read (a drawing format such as EMF) and were left out."),
        (c["shapes"], f"{c['shapes']} drawn shapes, charts or linked pictures were left out."),
        (c["sections"], f"The document has {c['sections']} sections; the page setup of the last one was taken for all of it."),
        (c["columns"], "The text was in columns; here it runs in one."),
    ]
    return {"title": title[:200], "html": richdoc.serialize(root), "page": r.page, "pictures": r.pictures,
            "notes": r.notes + [text for count, text in said if count], "counts": {k: v for k, v in c.items() if v}}

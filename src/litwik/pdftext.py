"""A paper read from its PDF: paragraphs, figure legends and references, in the shape parse.py gives for JATS XML.

For the papers no XML can be had for: PMC has no copy, or the publisher does not allow the XML to be downloaded
(most J Neurosci and PNAS articles). The PDF is then the only full text there is.

What this is, said plainly. JATS XML states what a paragraph, a legend and a reference are. A PDF only places words
on pages. Poppler's pdftotext gives the words in blocks with their positions (-bbox-layout), in reading order, and
this module decides from that what each block is:

- running heads, page numbers and margin print are dropped: short blocks whose text recurs from page to page;
- text inside figures (axis labels, tick values, panel letters) is dropped: blocks too short or too numeric to be
  prose;
- a block that opens with "Figure 2." or "Table 1 |" is that figure's or table's legend;
- the reference list is found by its heading, or by a long run of numbered entries, and kept as references, not
  as passages;
- a short line followed by a paragraph is a heading, and names the section of what follows;
- everything else of eight words or more is a paragraph. One broken by a column or a page end is put together
  again when its first part does not end a sentence and its second begins in lower case;
- what a journal prints of the paper's review (eLife's reviewed preprints: the assessment, the public reviews and the
  reply to them) is known by its headings (owntext.py) and marked `review`: it keeps its numbers and is no passage.

The text is the PDF's own words, in order. Two things are restored: ligatures (fi, fl) become letters, and a word
broken by a hyphen at a line end is joined. Whether that hyphen belonged to the word ("tone-evoked") or only to the
line ("contribu-tion") is decided by how the word is written elsewhere in the same paper.

The limits. Blocks are numbered in the order Poppler reads them, so a paragraph's number depends on the file, on
Poppler's version and on the rules here. A reading is therefore kept (`save`, `load`): a paper's passage IDs stay
what they were until someone reads the paper again on purpose. READER is raised when the rules change a numbering.
Nothing is known of bold or italic, so a heading set in the paragraph's own type and line is missed, and with it
the name of the section. Equations and tables come through as fragments or not at all. A scanned PDF has no text
and is refused (Unreadable).
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

READER = 1
XHTML = "{http://www.w3.org/1999/xhtml}"
POPPLER_GLOB = "Microsoft/WinGet/Packages/oschwartz10612.Poppler_*/poppler-*/Library/bin"  # as in common.py
MIN_WORDS = 8  # a paragraph has at least this many words, as a supplement's paragraphs do (parse.py)
LIGATURES = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st"})
HYPHENS = ("-", "\u00ad", "\u2010", "\u2011")
ENDS = (".", "!", "?", ":", ";", ")", "]", "\u201d", '"', "\u2019")

TOP = (r"abstract|summary|significance(?: statement)?|introduction|background|results(?: and discussion)?|discussion|"
       r"conclusions?|(?:materials and |online |star[ \u2605+*]*|experimental )?methods(?: and materials)?|"
       r"experimental procedures|acknowledge?ments?|author contributions|data(?: and code)? availability|code availability|"
       r"competing interests?|declaration of interests?|conflicts? of interest|funding|supplement(?:ary|al) (?:information|materials?)|"
       r"key resources table|resource availability|quantification and statistical analysis|extended data")
REFS = r"references(?: and notes| cited)?|literature cited|bibliography"
HEAD_TOP = re.compile(rf"^(?:\d+(?:\.\d+)*\.?\s+)?({TOP})\s*[:.]?$", re.I)
HEAD_REFS = re.compile(rf"^(?:\d+\.?\s+)?({REFS})\s*[:.]?$", re.I)
FORM = re.compile(r"wishes to improve the reproducibility of the work that we publish", re.I)  # a publisher's form, after the paper
WATERMARK = re.compile(r"^downloaded from \S+", re.I)  # a download stamp: it names the reader's institution
AUTHOR = re.compile(r"[A-Z][\w'\u2019-]+,\s+(?:[A-Z]\.[\s-]?){1,4}|(?:[A-Z]\.[\s-]?){1,4}\s?[A-Z][\w'\u2019-]+(?:\set\sal\.)?,|[A-Z][\w'\u2019-]+\s[A-Z]{1,3}[,.]")
INLINE = re.compile(r"(?<=\(\d{4}\)\.)\s+(?=[A-Z])|(?<=[.\d])\s+(?=\d{1,3}\.\s+[A-Z])")
RUN_IN = re.compile(r"^(Abstract|Summary|Significance|Introduction|Results|Discussion|Materials and Methods|Methods)\s+(?=[A-Z])")
LEGEND = re.compile(
    r"^(?P<label>(?:Extended Data |Supplementa(?:ry|l) |EXTENDED DATA |SUPPLEMENTA(?:RY|L) )?"
    r"(?:Fig(?:ure|\.)?|FIG(?:URE|\.)?|Table|TABLE)\s*S?\d+"
    r"(?:\s*[\u2014\u2013-]\s*figure supplement\s*\d+)?)"
    r"(?:\s*[.:|]\s*|\s+(?=[A-Z][a-z]))(?P<rest>.*)$", re.S)
NUMBERED = re.compile(r"^\[?(\d{1,3})[\].]\s+\S")
DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)
YEAR = re.compile(r"\b(?:19|20)\d\d[a-z]?\b")
MENTION = re.compile(r"\b(Extended Data |Supplementa(?:ry|l) )?Fig(?:ure|s|ures|\.|s\.)?\s*(S?\d+)", re.I)


class Unreadable(Exception):
    """The PDF gives no text to read: no Poppler here, a file Poppler cannot open, or a scan."""


@lru_cache(maxsize=1)
def poppler() -> tuple[str, str] | None:
    """(program, version) of Poppler's pdftotext. Xpdf's program of the same name is passed over (Git for Windows
    brings one): it lays text out differently and has no -bbox-layout."""
    found = shutil.which("pdftotext")
    places = [Path(found)] if found else []
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        places += [folder / "pdftotext.exe" for folder in sorted(Path(local).glob(POPPLER_GLOB), reverse=True)]
    for exe in places:
        if not exe.exists():
            continue
        try:
            said = subprocess.run([str(exe), "-v"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        banner = said.stderr + said.stdout
        version = re.search(r"pdftotext version (\d+\.\d+(?:\.\d+)?)", banner)
        if version and "poppler" in banner.lower():  # (Xpdf's banner names xpdfreader.com; both name Glyph & Cog)
            return str(exe), version.group(1)
    return None


@dataclass
class Line:
    x0: float
    y0: float
    x1: float
    y1: float
    words: list[str]


@dataclass
class Block:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    height: float  # of the page
    lines: list[Line]

    def words(self) -> int:
        return sum(len(line.words) for line in self.lines)

    def size(self) -> float:
        """The height of its lines (the middle one's): how large its type is."""
        heights = sorted(line.y1 - line.y0 for line in self.lines)
        return heights[len(heights) // 2]


def layout(pdf: Path, timeout: int = 300) -> list[Block]:
    """The PDF's text as Poppler's blocks, in reading order."""
    tool = poppler()
    if tool is None:
        raise Unreadable("Poppler's pdftotext is not installed")
    try:
        out = subprocess.run([tool[0], "-enc", "UTF-8", "-bbox-layout", str(pdf), "-"], capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Unreadable(f"Poppler did not finish reading {pdf.name}") from None
    if out.returncode != 0 or not out.stdout:
        raise Unreadable(f"Poppler could not read {pdf.name}: {out.stderr.decode('utf-8', 'replace').strip()[:200]}")
    data = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", out.stdout)
    data = re.sub(rb"<!DOCTYPE[^>]*>", b"", data, count=1)
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise Unreadable(f"Poppler's reading of {pdf.name} does not parse ({exc})") from None

    def box(el: ET.Element) -> tuple[float, float, float, float]:
        return tuple(float(el.get(k, "0")) for k in ("xMin", "yMin", "xMax", "yMax"))  # type: ignore[return-value]

    blocks = []
    for number, page in enumerate(root.iter(f"{XHTML}page"), 1):
        height = float(page.get("height", "0")) or 1.0
        for block in page.iter(f"{XHTML}block"):
            lines = []
            for line in block.iter(f"{XHTML}line"):
                words = [(w.text or "").translate(LIGATURES) for w in line.iter(f"{XHTML}word")]
                words = [w for w in words if w.strip()]
                if words:
                    lines.append(Line(*box(line), words))
            if lines:
                blocks.append(Block(number, *box(block), height, lines))
    return blocks


def _key(word: str) -> str:
    return word.strip(".,;:!?()[]{}\"'\u201c\u201d\u2018\u2019").lower()


def _vocabulary(blocks: list[Block]) -> set[str]:
    """The words of the paper as they are written inside lines, where no line end has broken them."""
    return {_key(w) for b in blocks for line in b.lines for w in line.words[:-1]} - {""}


def _mend(head: str, tail: str, vocab: set[str]) -> str:
    """`head` ends a line with a hyphen and `tail` opens the next: the word they make."""
    stem = head.rstrip("".join(HYPHENS))
    joined, compound = stem + tail, f"{stem}-{tail}"
    if _key(joined) in vocab:
        return joined
    if _key(compound) in vocab or "-" in stem:
        return compound
    if len(stem) >= 4 and len(_key(tail)) >= 4 and _key(stem) in vocab and _key(tail) in vocab:
        return compound
    return joined


def _text(lines: list[Line], vocab: set[str]) -> str:
    words: list[str] = []
    for line in lines:
        rest = line.words
        if words and words[-1].endswith(HYPHENS) and len(words[-1]) > 1 and rest and rest[0][:1].islower():
            words[-1] = _mend(words[-1], rest[0], vocab)
            rest = rest[1:]
        words += rest
    return " ".join(words)


def _alphabetic(words: list[str]) -> int:
    return sum(1 for w in words if len(re.findall(r"[^\W\d_]", w)) >= 2)


def _prose(block: Block, text: str) -> bool:
    """A paragraph, not print inside a figure or a table: enough words, most of them words, in lines of some length."""
    words = text.split()
    if len(words) < MIN_WORDS:
        return False
    return _alphabetic(words) >= 0.55 * len(words) and len(words) >= 3.5 * len(block.lines)


def _recurring(blocks: list[Block], texts: list[str]) -> set[int]:
    """Running heads, page numbers and margin print: short blocks whose text, numbers aside, comes back on other
    pages."""
    pages = max((b.page for b in blocks), default=0)
    need = max(2, math.ceil(pages * 0.25))
    seen: dict[str, list[int]] = {}
    for i, (b, text) in enumerate(zip(blocks, texts)):
        if len(text.split()) <= 25:
            key = re.sub(r"[\W_]+", " ", re.sub(r"\d+", "#", text.lower())).strip()
            seen.setdefault(key, []).append(i)
    out: set[int] = set()
    for key, where in seen.items():
        margin = sum(1 for i in where if blocks[i].y1 < 0.09 * blocks[i].height or blocks[i].y0 > 0.91 * blocks[i].height)
        on = len({blocks[i].page for i in where})
        if on >= need and (margin >= 0.6 * len(where) or len(key.split()) <= 8 or on >= 0.5 * pages) and not HEAD_TOP.match(texts[where[0]]):
            out.update(where)
    for i, (b, text) in enumerate(zip(blocks, texts)):  # a lone page number in the margin
        if re.fullmatch(r"(?:page\s*)?\d{1,5}", text.strip(), re.I) and (b.y1 < 0.09 * b.height or b.y0 > 0.91 * b.height):
            out.add(i)
        elif WATERMARK.match(text) and len(text.split()) <= 30:
            out.add(i)
    return out


def _entries(block: Block, vocab: set[str]) -> list[str]:
    """The references of one block of a reference list: a numbered line, or one that stands out to the left of the
    others (a hanging indent), opens a new one."""
    left = min(line.x0 for line in block.lines)
    hanging = any(line.x0 > left + 4 for line in block.lines)
    groups: list[list[Line]] = []
    for line in block.lines:
        opens = bool(NUMBERED.match(" ".join(line.words))) or (hanging and line.x0 <= left + 1.5)
        if opens or not groups:
            groups.append([])
        groups[-1].append(line)
    out = []
    for text in (_text(g, vocab) for g in groups):
        out += [e.strip() for e in INLINE.split(text) if e.strip()] if len(text.split()) > 80 else [text] if text else []
    return out


def _citations(text: str) -> bool:
    """A block of a reference list, by what it holds: authors' names with their initials, densely, and a year. Running
    text cites by "Zhou et al., 2014" and has almost none."""
    names = len(AUTHOR.findall(text))
    return names >= 2 and YEAR.search(text) is not None and names * 40 >= len(text.split())


def _numbered_list(blocks: list[Block], texts: list[str], skip: set[int]) -> set[int]:
    """The blocks of a numbered reference list, found without its heading (PNAS prints none): those that hold the
    entries of the longest run that counts upwards from 1. A list in two parts (Nature: the main text's references,
    then the Methods' ones) is one run, and what stands between its parts is not in it."""
    best: tuple[int, set[int]] = (0, set())
    expect, count, held = 0, 0, set()
    for i, block in enumerate(blocks):
        if i in skip:
            continue
        for line in block.lines:
            m = NUMBERED.match(" ".join(line.words))
            if not m:
                continue
            n = int(m.group(1))
            if n == 1 and YEAR.search(texts[i]):
                expect, count, held = 2, 1, {i}
            elif expect and expect <= n <= expect + 2:
                expect, count, held = n + 1, count + 1, held | {i}
            if count > best[0]:
                best = (count, set(held))
    return best[1] if best[0] >= 8 else set()


def _reference(n: int, text: str) -> dict:
    doi = DOI.search(text)
    pmid = re.search(r"\bPMID:?\s*(\d{4,9})", text)
    year = YEAR.search(text)
    return {"ref_id": f"r{n}", "doi": doi.group(1).rstrip(".,;)").lower() if doi else "", "pmid": pmid.group(1) if pmid else "",
            "title": "", "year": year.group(0)[:4] if year else "", "source": "", "text": text[:500]}


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def read(pdf: Path, abstract: str = "") -> dict:
    """The paper's blocks, classified: {"reader", "poppler", "pages", "items": [...], "references": [...]}.

    An item is {"kind": abstract | body | figure | table, "section", "text", "label", "page"}, in reading order.
    `abstract` is the paper's abstract as a database gives it, when one is known: the blocks that repeat it are the
    abstract, and what stands before them on the first page (title, authors, addresses) is left out."""
    from .figures import slug  # (needs an active wiki, like parse.py)
    from .owntext import OWN_HEADING, REVIEW_HEADING

    blocks = layout(pdf)
    if sum(b.words() for b in blocks) < 200:
        raise Unreadable(f"{pdf.name} has no text to speak of: a scan, or an empty file")
    vocab = _vocabulary(blocks)
    texts = [_text(b.lines, vocab) for b in blocks]
    skip = _recurring(blocks, texts)
    sized = sorted((b.size(), b.words()) for i, b in enumerate(blocks) if i not in skip and _prose(b, texts[i]))
    half, body_size = sum(w for _, w in sized) / 2, 0.0
    for size, words in sized:  # the type most of the words are set in
        half -= words
        body_size = size
        if half <= 0:
            break
    for i in range(len(blocks) - 1):  # a drop capital is a block of its own: it goes back in front of its paragraph
        if re.fullmatch(r"[A-Z]", texts[i]) and blocks[i].size() > 1.6 * body_size and texts[i + 1][:1].islower() and blocks[i + 1].page == blocks[i].page:
            texts[i + 1] = texts[i] + texts[i + 1]
            skip.add(i)
    prose = [i not in skip and _prose(b, t) for i, (b, t) in enumerate(zip(blocks, texts))]
    order = [i for i in range(len(blocks)) if i not in skip]

    def neighbour(i: int, step: int) -> int | None:
        at = order.index(i) + step
        return order[at] if 0 <= at < len(order) else None

    def heading(i: int) -> bool:
        text, block = texts[i], blocks[i]
        words = text.split()
        if HEAD_TOP.match(text) or HEAD_REFS.match(text):
            return True
        if len(block.lines) > 2 or not 1 <= len(words) <= 16 or text.endswith((".", ",", ";", "!", "?")) or LEGEND.match(text):
            return False
        if _alphabetic(words) < max(2, 0.6 * len(words)) or not (text[0].isupper() or text[0].isdigit()):
            return False
        after = neighbour(i, 1)
        if after is None or not prose[after] or LEGEND.match(texts[after]) or blocks[after].page != block.page:
            return False
        # a line or two with no full stop, then a paragraph that opens with a capital: a heading, not the last
        # lines of a paragraph that goes on overleaf
        return texts[after][:1].isupper() and (not prose[i] or block.size() >= body_size * 0.98)

    hint = _squash(abstract)
    listed = _numbered_list(blocks, texts, skip)
    items: list[dict] = []
    references: list[dict] = []
    top = sub = ""
    in_refs = in_review = False
    for i in order:
        block, text = blocks[i], texts[i]
        if FORM.search(text):
            break
        if i in listed or (_citations(text) and not LEGEND.match(text)):
            references += [_reference(len(references) + n, t) for n, t in enumerate(_entries(block, vocab), 1)]
            continue
        legend = LEGEND.match(text)
        if legend and len(text.split()) >= 6:
            in_refs = False
            label = " ".join(legend.group("label").split())
            kind = "table" if "table" in label.lower() else "figure"
            fid = slug(label)
            if not any(it["kind"] == kind and it["id"] == fid for it in items):
                items.append({"kind": kind, "id": fid, "section": "Figures" if kind == "figure" else "Tables", "text": text,
                              "label": label.rstrip("."), "page": block.page})
                continue
        if REVIEW_HEADING.match(text) and len(block.lines) <= 2:
            in_review = True
            continue
        if heading(i):
            if in_review and OWN_HEADING.match(text):
                in_review = False
            if HEAD_REFS.match(text):
                in_refs = True
            elif HEAD_TOP.match(text):
                top, sub, in_refs = text.rstrip(":. "), "", False
            elif not in_refs:
                sub = text
            continue
        if in_refs and prose[i] and len(text.split()) >= 25 and not AUTHOR.search(text):
            in_refs = False  # running text again: what a journal prints after its references
        if in_refs:
            references += [_reference(len(references) + n, t) for n, t in enumerate(_entries(block, vocab), 1)]
            continue
        if not prose[i]:
            continue
        run_in = RUN_IN.match(text)
        if run_in:
            top, sub = run_in.group(1), ""
        section = " > ".join(s for s in (top, sub) if s)
        mine = _squash(text)
        probe = mine[len(mine) // 2 - 30:len(mine) // 2 + 30]
        kind = "abstract" if (hint and len(mine) >= 80 and probe in hint) or (not hint and top.lower() in ("abstract", "summary")) else "body"
        in_review = in_review and not (kind == "abstract" and hint)  # (an assessment printed before the abstract ends there)
        items.append({"kind": kind, "id": "", "section": "Abstract" if kind == "abstract" else section, "text": text,
                      "label": "", "page": block.page, "size": block.size()} | ({"review": True} if in_review else {}))

    # what stands before the abstract is the title, the authors and their addresses (and a publisher's cover page)
    first = next((n for n, it in enumerate(items) if it["kind"] == "abstract"), None)
    if first and items[first]["page"] <= 3:
        items = [it for n, it in enumerate(items) if n >= first or it["kind"] != "body"]
    # a paragraph broken by the end of a column or a page: its first part does not end a sentence, its second begins
    # in lower case, and between them stand only legends and print of another size (the footnotes under a column)
    joined: list[dict] = []
    for it in items:
        last = None
        if it["kind"] == "body" and it["text"][:1].islower():
            for back in reversed(joined[-6:]):
                if back["kind"] == "body" and back.get("review") == it.get("review") and abs(back["size"] - it["size"]) <= 0.06 * body_size:
                    last = back
                    break
                if back["kind"] == "abstract" or (back["kind"] == "body" and back["text"].endswith(ENDS) and abs(back["size"] - it["size"]) <= 0.06 * body_size):
                    break
        if last is not None and not last["text"].endswith(ENDS) and it["page"] - last["page"] <= 1:
            head = last["text"].split()
            if head[-1].endswith(HYPHENS) and len(head[-1]) > 1:
                tail = it["text"].split(None, 1)
                last["text"] = " ".join(head[:-1] + [_mend(head[-1], tail[0], vocab)] + tail[1:])
            else:
                last["text"] += " " + it["text"]
            continue
        joined.append(it)
    for it in joined:
        it.pop("size", None)
    if not any(it["kind"] == "body" for it in joined):
        raise Unreadable(f"{pdf.name}: no paragraph could be made out")
    return {"reader": READER, "poppler": (poppler() or ("", ""))[1], "pages": max(b.page for b in blocks),
            "items": joined, "references": references}


def save(reading: dict, path: Path) -> None:
    path.write_text(json.dumps(reading, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def paper(citekey: str, reading: dict):
    """A reading as parse.Paper: `#a<N>` for the abstract, `#p<N>` for paragraphs in order, `#fig2` and `#table1`
    for legends, long paragraphs in windows (`#p12.1`), as for a paper read from XML."""
    from . import owntext
    from .parse import LeftOut, Paper, Passage, Reference, windows

    legends = {it["id"] for it in reading["items"] if it["kind"] in ("figure", "table")}
    passages = []
    counts = {"abstract": 0, "body": 0}
    reviewed = 0
    over: set[str] = set()  # sections of back matter that other text follows without a heading of its own
    for it in reading["items"]:
        if it["kind"] in ("figure", "table"):
            passages.append(Passage(f"{citekey}#{it['id']}", it["kind"], it["section"], it["text"], label=it["label"]))
            continue
        counts[it["kind"]] += 1
        prefix, n = ("a", counts["abstract"]) if it["kind"] == "abstract" else ("p", counts["body"])
        figs = sorted({("edfig" if (m.group(1) or "").lower().startswith("extended") else "figS" if m.group(1) or m.group(2)[:1] in "sS" else "fig")
                       + m.group(2).lstrip("sS") for m in MENTION.finditer(it["text"])} & legends)
        chunks = windows(it["text"])
        kind = it["kind"]
        if it.get("review"):
            kind = owntext.THEIRS
            reviewed += len(chunks)
        elif owntext.stamp(it["text"]):
            kind = owntext.BACK
        elif kind == "body" and it["section"] not in over and owntext.back_matter(it["section"].split(" > "), it["text"]):
            if owntext.BACK_SAYS.search(it["text"]) and not owntext.REFERENCE.search(it["text"]):
                kind = owntext.BACK
            else:
                over.add(it["section"])
        for c, chunk in enumerate(chunks, 1):
            passages.append(Passage(f"{citekey}#{prefix}{n}" + (f".{c}" if len(chunks) > 1 else ""), kind, it["section"], chunk, figs=figs))
    references = [Reference(**r) for r in reading["references"]]
    return Paper(citekey, passages, references, left_out=[LeftOut("reviews printed with the paper", "peer review", reviewed)] if reviewed else [])


def parse_pdf(citekey: str, pdf: Path, abstract: str = "", kept: Path | None = None):
    """The paper of a PDF. With `kept`, the reading is taken from that file when it is there, and written to it when
    not: the paper's passage IDs then stay the same for as long as the file does."""
    if kept is not None and kept.is_file():
        reading = load(kept)
    else:
        reading = read(pdf, abstract)
        if kept is not None:
            save(reading, kept)
    return paper(citekey, reading)


if __name__ == "__main__":
    import sys

    for name in sys.argv[1:]:
        try:
            got = read(Path(name))
        except Unreadable as exc:
            print(f"{name}: {exc}")
            continue
        kinds: dict[str, int] = {}
        for item in got["items"]:
            kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
        print(f"{name}: {got['pages']} pages, {kinds}, {len(got['references'])} references (Poppler {got['poppler']})")

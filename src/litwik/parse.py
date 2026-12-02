"""Parse one paper's raw files into passages, figures and references with stable IDs.

Passage IDs are `<citekey>#a<N>` (abstract), `#p<N>` (body and back-matter
paragraphs, in document order), `#fig...` (figure legends, named like the image
files: fig2, edfig3, fig1-supp1, figS4, graphical-abstract), `#table<N>` and
`#s<N>` (supplement paragraphs). Long paragraphs are split into ~300-word
windows, `#p12.1`, `#p12.2`, keeping the paragraph ID as the citation anchor.

Ground truth only: text comes verbatim from raw/ (JATS XML, supplement PDFs via
pdftotext, Word supplements via antiword). Nothing here is model-generated.

What is not the paper's own text, or not about its work, is marked by its kind
(owntext.py): it is read by its ID like any other passage, and left out of the
search. "review": supplements that are a peer-review file, a reply to the
reviewers or a reporting form; review sections in the XML's back matter, and the
figures and tables of its sub-articles (author responses). "back": funding,
contributions, competing interests, data statements and the like, and a preprint
server's page stamps. Paper.left_out lists the first kind, file by file. A
supplement that is a copy of the article makes no passages. Formulas are read
without their LaTeX source, Word supplements without their field codes.

Numbers stay. A claim and a document cite a passage by its ID, so what is marked
keeps the numbers it had, and a file that turns out to be the paper's own only
changes its kind. Text that used to stand in another passage (the end of a legend
that went on into the next section) is numbered after everything else, and
Passage.was names the passage it stood in, so that a claim that rests on it finds
its words (claims.py).

Versions: a work can have a preprint and a version of record under one citekey
(<citekey>-preprint.xml beside <citekey>.xml, CLAUDE.md section 3). The parser
indexes the version the source page was read from, as its raw: field names it;
when raw: names no file of the paper, the version of record, else the preprint.
IDs are the same for both versions (#fig2, not #preprint-fig2), so the paper
records which version it came from.
"""

from __future__ import annotations

import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import figures as figure_names
from . import owntext
from .common import ASSETS, PAPERS, SOURCES, frontmatter, tool
from .owntext import text_of  # an element's text, its formulas read once (ahead.py takes it from here)

XLINK = "{http://www.w3.org/1999/xlink}href"
WINDOW, OVERLAP = 300, 50  # words; ~512 tokens per chunk
SUPP_LEGEND = re.compile(
    r"^\s*\|?\s*(?:Supplementary|Supplemental|Suppl\.)\s+Fig(?:ure)?\.?\s*S?(\d+)\.?\s*\|?\s*$|"
    r"^\s*(?:Supplementary|Supplemental|Suppl\.)\s+Fig(?:ure)?\.?\s*S?(\d+)\.\s+(.+)$",
    re.I)


@dataclass
class Passage:
    pid: str
    kind: str  # abstract | body | figure | table | supplement, or (owntext.MARKED) review | back
    section: str
    text: str
    label: str = ""
    image: str = ""  # "<citekey>/<file>", relative to raw/assets so a copied database still finds it (common.figure_path)
    refs: list[str] = field(default_factory=list)  # reference IDs cited in this passage
    figs: list[str] = field(default_factory=list)  # figure IDs mentioned in this passage
    was: str = ""  # the passage this text stood in until 2026-11-24, when it was another one


@dataclass
class Reference:
    ref_id: str
    doi: str
    pmid: str
    title: str
    year: str
    source: str
    text: str


@dataclass
class LeftOut:
    """Something in a paper's files that is not its own text: where it stands, what it is, and how many passages it has
    (a copy of the article: would have had)."""
    where: str
    what: str
    passages: int

    def __str__(self) -> str:
        return f"{self.where} ({self.what}, {self.passages} passage{'' if self.passages == 1 else 's'})"


@dataclass
class Paper:
    citekey: str
    passages: list[Passage]
    references: list[Reference]
    version: str = "published"  # or "preprint": which version's files were parsed
    xml: str = ""  # the main file parsed, relative to the vault (raw/papers/...)
    left_out: list[LeftOut] = field(default_factory=list)  # what of its files is not the paper's own text, and not searched
    supp_reader: str = ""  # "xpdf" or "poppler": the pdftotext its PDF supplements were read with ("" when it has none)


def windows(text: str) -> list[str]:
    words = text.split()
    if len(words) <= WINDOW + OVERLAP:
        return [text]
    return [" ".join(words[i:i + WINDOW]) for i in range(0, len(words) - OVERLAP, WINDOW - OVERLAP)]


def figure_id(name: str, stem: str) -> str:
    """'schneider-2014-corollary-discharge-fig2.jpg' -> 'fig2'. stem is the citekey, or '<citekey>-preprint' for a
    preprint's images, so both versions give the same IDs."""
    return Path(name).stem.removeprefix(f"{stem}-")


def _xml_fig_ids(root: ET.Element, by_file: dict[str, str], stem: str) -> dict[str, str]:
    """XML id (F1, fig1s1) -> our figure ID (fig1, fig1-supp1), for the figures and tables whose graphic has a name."""
    parent = {child: p for p in root.iter() for child in p}
    ids: dict[str, str] = {}
    for el in root.iter():
        href = el.get(XLINK) or ""
        if el.tag == "graphic" and href in by_file:
            owner = el
            while owner in parent and owner.tag not in ("fig", "table-wrap"):
                owner = parent[owner]
            if owner.get("id"):
                ids[owner.get("id")] = figure_id(by_file[href], stem)
    return ids


def jats_floats(citekey: str, root: ET.Element, other: set, preprint: bool = False, papers: Path | None = None):
    """The figures and tables of a JATS article as parse_jats indexes them, in its order, one per ID: (element, ID,
    kind, label, caption, image, href). `image` is "<citekey>/<standard name>" whether or not the file is there (the
    caller checks); "" for a table or a figure whose graphic has no name. figures-link reads the same, so a figure filed
    after the build gets the image the build would have given it."""
    stem = figure_names.stem(citekey, preprint)
    by_file = {fig["file"]: fig["name"] for fig in figure_names.figures(citekey, preprint, papers)}
    xml_fig_ids = _xml_fig_ids(root, by_file, stem)
    seen: set[str] = set()
    floats = [*root.iter("fig"), *root.iter("table-wrap")]
    # the paper's own first: a reply's "Author response table 1" never takes the place of the paper's Table 1
    for el in [*(el for el in floats if el not in other), *(el for el in floats if el in other)]:
        label = text_of(el.find("label")).rstrip(".")
        caption = text_of(el.find("caption"))
        graphic = el.find(".//graphic")
        href = graphic.get(XLINK) if graphic is not None else ""
        if el.tag == "fig":
            fid = xml_fig_ids.get(el.get("id", ""), "")
            if not fid and href in by_file:
                fid = figure_id(by_file[href], stem)
            fid = fid or (figure_names.slug(label) if label else el.get("id", "fig"))
            image = f"{citekey}/{by_file[href]}" if href in by_file else ""  # relative to raw/assets (common.figure_path)
            kind = "figure"
        else:
            fid = figure_names.slug(label) if label else el.get("id", "table")
            cells = " ".join(" | ".join(text_of(c) for c in row) for row in el.iter("tr"))
            caption = f"{caption} {cells}".strip()
            image, kind = "", "table"
        if fid in seen or not (caption or image):
            continue
        seen.add(fid)
        yield el, fid, kind, label, caption, image, href or ""


def parse_jats(citekey: str, xml: Path, preprint: bool = False) -> Paper:
    stem = figure_names.stem(citekey, preprint)
    root = ET.parse(xml).getroot()
    other = owntext.outside(root)  # sub-articles and review sections: not this article's text
    left_out: list[LeftOut] = []
    by_file = {fig["file"]: fig["name"] for fig in figure_names.figures(citekey, preprint)}
    xml_fig_ids = _xml_fig_ids(root, by_file, stem)

    passages: list[Passage] = []

    def add(kind: str, section: str, el: ET.Element, prefix: str, n: int) -> None:
        refs = [x.get("rid", "") for x in el.iter("xref") if x.get("ref-type") == "bibr"]
        refs = [r for rid in refs for r in rid.split()]
        figs = [xml_fig_ids.get(r, r) for x in el.iter("xref") if x.get("ref-type") == "fig"
                for r in (x.get("rid") or "").split()]
        chunks = windows(text_of(el))
        for i, chunk in enumerate(chunks, 1):
            pid = f"{citekey}#{prefix}{n}" + (f".{i}" if len(chunks) > 1 else "")
            passages.append(Passage(pid, kind, section, chunk, refs=sorted(set(refs)), figs=sorted(set(figs))))

    for i, p in enumerate(p for ab in root.iter("abstract") if ab.get("abstract-type") != "graphical" and ab not in other
                          for p in ab.iter("p")):
        add("abstract", "Abstract", p, "a", i + 1)

    counter = [0]

    def walk(el: ET.Element, path: list[str]) -> None:
        for child in el:
            if child.tag == "sec":
                before = len(passages)
                walk(child, path + [text_of(child.find("title"))])
                if child in other and el not in other:  # a review section
                    left_out.append(LeftOut(f"section '{text_of(child.find('title'))}'", owntext.review_section(child), len(passages) - before))
                    for passage in passages[before:]:
                        passage.kind = owntext.THEIRS
            elif child.tag == "p":
                kept = ET.Element("p")  # paragraph text without nested figures and tables
                kept.text = child.text
                for sub in child:
                    if sub.tag not in ("fig", "fig-group", "table-wrap"):
                        kept.append(sub)
                counter[0] += 1
                add(owntext.BACK if owntext.back_matter(path, text_of(kept)) else "body", " > ".join(t for t in path if t), kept, "p", counter[0])
            elif child.tag in ("list", "disp-quote", "boxed-text"):
                walk(child, path)

    for part in (root.find("body"), root.find("back")):
        if part is not None:
            walk(part, [])

    theirs = 0
    for el, fid, kind, label, caption, image, _href in jats_floats(citekey, root, other, preprint):
        if image and not (ASSETS / image).exists():
            image = ""
        theirs += el in other
        passages.append(Passage(f"{citekey}#{fid}", owntext.THEIRS if el in other else kind, "Figures" if kind == "figure" else "Tables",
                                caption, label=label or (fid if el in other else ""), image=image))
    if theirs:
        left_out.append(LeftOut("figures and tables of reviews and replies", "peer review", theirs))

    references = []
    for ref in root.iter("ref"):
        if ref in other:
            continue
        ids = {p.get("pub-id-type"): (p.text or "").strip() for p in ref.iter("pub-id")}
        references.append(Reference(
            ref_id=ref.get("id", ""), doi=ids.get("doi", "").lower(), pmid=ids.get("pmid", ""),
            title=text_of(ref.find(".//article-title")), year=text_of(ref.find(".//year")),
            source=text_of(ref.find(".//source")), text=text_of(ref)[:500]))
    return Paper(citekey, passages, references, left_out=left_out)


XPDF = Path("C:/Program Files/Git/mingw64/bin/pdftotext.exe")  # Xpdf 4, which Git for Windows brings (programs.xpdf() looks there)
SUPPLEMENT_S = 180  # seconds pdftotext or antiword may take over one supplement
NO_XPDF = ("no Xpdf 4 pdftotext here, and its PDF supplements were read with Xpdf's: Poppler's lays the text out otherwise and "
           "the claims citing those passages would lose their words. `litwik get-xpdf` installs Xpdf 4 (litwik downloads it "
           "by itself unless LITWIK_NO_DOWNLOADS or HF_HUB_OFFLINE is set)")
NO_POPPLER = ("its PDF supplements were read with Poppler's pdftotext (no Xpdf was there when it was first indexed), and there is "
              "no Poppler here: Xpdf's lays the text out otherwise and the claims citing those passages would lose their words. "
              "Install Poppler (poppler-utils)")
_TOLD: set[str] = set()  # the notes supplement_reader printed this process, each once


class SupplementUnread(RuntimeError):
    """A supplement could not be read as it was before, for a paper already indexed (`strict`): its reader did not
    finish in time, or the pdftotext its PDF supplements were read with (Xpdf's, or Poppler's where there was no Xpdf:
    build.supplement_reader records which) is not on this machine. The paper is then not parsed at all: leaving the
    supplement out, or reading it with the other program, would number or word the supplement passages differently,
    and their passage IDs and words, which claims cite, would move. A paper not yet indexed is parsed without it, or
    with Poppler when there is no Xpdf (nothing cites its IDs yet)."""


def xpdf() -> tuple[str, str] | None:
    """(program, version) of the Xpdf 4 pdftotext on this machine, or None (programs.xpdf, which needs no wiki)."""
    from .programs import xpdf as found

    return found()


def _download_xpdf() -> tuple[str, str] | None:
    """Xpdf 4 downloaded into litwik's folder when there is none and downloads are allowed (get_xpdf.ensure, which says
    in one line what it did); None otherwise, and the caller goes on as with no Xpdf."""
    from .get_xpdf import ensure

    return ensure()


def supplement_reader(strict: bool = False, was: str = "xpdf") -> tuple[str, str] | None:
    """("xpdf" or "poppler", program): the pdftotext a paper's PDF supplements are read with. Xpdf's, wherever a build
    is started from: under Git Bash it is the first on PATH and made every supplement passage indexed before 2026-12-01;
    a build started by the app or from PowerShell would find Poppler's, which lays text out differently: a third of those
    passages would come out otherwise (measured 2026-11-24 on 24 files), and the claims that rest on them would no longer
    find their words. So a paper already indexed (`strict`) is read with the program that read it first (`was`, which
    build.supplement_reader recorded), or not at all (SupplementUnread). A new one is read with Xpdf's, or with Poppler's
    where there is no Xpdf (nothing cites its IDs yet), and keeps that reader from then on."""
    from .pdftext import poppler

    if strict and was == "poppler":
        other = poppler()
        if other:
            return "poppler", other[0]
        raise SupplementUnread(NO_POPPLER)
    found = xpdf() or _download_xpdf()
    if found:
        return "xpdf", found[0]
    if strict:
        raise SupplementUnread(NO_XPDF)
    other = poppler()
    if other and "poppler" not in _TOLD:
        _TOLD.add("poppler")
        print(f"  no Xpdf 4 pdftotext here: new papers' PDF supplements are read with Poppler's ({other[0]}) and stay read with "
              "it. `litwik get-xpdf` installs Xpdf 4 to read them as on the other "
              "builders", file=sys.stderr, flush=True)
    return ("poppler", other[0]) if other else None


def pdftotext(strict: bool = False, was: str = "xpdf") -> str | None:
    """The program of supplement_reader (which says why it matters), or None when there is no pdftotext at all."""
    found = supplement_reader(strict, was)
    return found[1] if found else None


def supplement_text(path: Path, strict: bool = False, reader: str | None = None) -> str:
    """Plain text of a supplement: PDF via pdftotext, .doc via antiword, .docx as zipped XML. In a .docx the instructions
    of Word's fields (a reference manager's data, the page numbers of a contents list) stand between owntext.FIELD's
    marks: without_fields leaves them out, with_fields gives the text as it was read until 2026-11-24. `reader`: the
    pdftotext parse chose for this paper (supplement_reader); else the one for a paper read the first time."""
    suffix = path.suffix.lower()
    reader = (reader or pdftotext(strict)) if suffix == ".pdf" else None  # (strict, with no Xpdf: SupplementUnread)
    command = ([reader, "-layout", str(path), "-"] if reader else
               [tool("antiword"), "-w", "0", str(path)] if suffix == ".doc" and tool("antiword") else None)
    if command:
        try:  # a malformed file can keep these tools busy for ever: a build would wait on it
            return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=SUPPLEMENT_S).stdout
        except subprocess.TimeoutExpired:
            if strict:
                raise SupplementUnread(f"the reader of {path.name} took over {SUPPLEMENT_S} s") from None
            print(f"  {path.name}: not read (its reader took over {SUPPLEMENT_S} s)", file=sys.stderr, flush=True)
            return ""
    if suffix == ".docx":
        import zipfile

        from .docxread import NotWord, part
        try:
            with zipfile.ZipFile(path) as z:
                xml = part(z, "word/document.xml").decode("utf-8", "replace")
        except NotWord as exc:
            print(f"  {path.name}: not read ({exc})", file=sys.stderr, flush=True)
            return ""
        mark = lambda m: m[1] + re.sub(r"[^\r\n]+", lambda line: f"{owntext.FIELD[0]}{line[0]}{owntext.FIELD[1]}", m[3]) + m[4]  # noqa: E731 (its lines stay lines)
        xml = re.sub(r"(<w:(instrText|fldData)\b[^>]*>)([^<]*)(</w:\2>)", mark, xml)
        return re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", xml))
    return ""


def is_boilerplate(text: str) -> bool:
    """The forms that were recognised until 2026-11-24, by a phrase near the top. Their paragraphs never had numbers, so
    none are kept for them; what is left out is owntext.supplement_is's word."""
    head = text[:3000].lower()
    return any(k in head for k in ("reporting summary", "reporting checklist", "# main figures",
                                   "life sciences reporting", "nature research wishes"))


def squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


MIN_WORDS = 8         # a paragraph of a supplement has at least this many words
LEGEND_CHARS = 6000   # a supplement's legend ends here at the latest (what is embedded of a passage: passagetext.py)
SEGMENT_WORDS = 200   # text that stood in a legend: a new piece starts at a paragraph's end after this many words
RUNNING = 4           # a line that stands this often in a file is a page's running head, not a heading
# Where a legend in a supplement ends: at the next figure's label, the label of a table or a note, or a heading. The
# label or heading opens a paragraph, and the paragraph before it does not break off in mid-sentence ("... (see").
_SUPP = r"(?:supplementa(?:ry|l)|suppl?\.?|supporting|extended data)"
NEXT_FIGURE = re.compile(rf"^(?:{_SUPP}\s+fig(?:ure)?\.?|fig(?:ure)?\.?(?=\s*S\d))\s*S?\s*(\d+)"
                         r"(?:\s*[:.|]\s*|\s*$|\s+(?=\(|(?-i:[A-Z])|[a-z][\s,.)]))(.*)$", re.I)
NEXT_LABEL = re.compile(rf"^(?:{_SUPP}\s+(?:tables?|notes?|movies?|videos?|methods?|texts?|data|discussions?|audio|files?|software)|(?:table|movie|video|note)(?=\s*S?\d+\s*[:.|]))"
                        r"\s*\.?\s*S?\d+\b", re.I)
NEXT_HEADING = re.compile(
    rf"^(?:{_SUPP}\s+(?:online\s+)?(?:materials?(?:\s+and\s+methods)?|methods?|information|texts?|notes?|discussions?|results?|tables?|references|bibliography|"
    r"data|analys[ei]s|(?:experimental\s+)?procedures|figures?(?:\s+and\s+legends)?|legends?|videos?|movies?|equations?|models?)|"
    r"references(?:\s+(?:and\s+notes|cited))?|bibliography|literature\s+cited|materials?\s+and\s+methods|methods|experimental\s+procedures|"
    r"acknowledge?ments?|author\s+contributions?)\s*[:.]?$", re.I)
BREAKS_OFF = re.compile(r"(?:\b(?:see|in|and|also|of|to|with|from|as|the|by|or|than|for|on|per|via|cf|both|between|like|versus|vs|e\.g|i\.e|our|their|this)\.?"
                        r"|[,(/–-])$", re.I)


def _paragraphs(lines: list[str]) -> list[list[int]]:
    """The paragraphs of these lines (runs between empty ones), as their positions."""
    out: list[list[int]] = [[]]
    for i, line in enumerate(lines):
        if line:
            out[-1].append(i)
        elif out[-1]:
            out.append([])
    return [p for p in out if p]


def _join(lines: list[str], at: list[int]) -> str:
    return " ".join(" ".join(lines[i] for i in at).split())


def _counts(text: str) -> bool:
    return len(text.split()) >= MIN_WORDS and text != "[pic]"


def numbered_windows(marked: str) -> list[str]:
    """A supplement's paragraph in windows, each of which has a number: the windows its text had with Word's field
    instructions in it, now without them. A window that held little else is left empty, and its number unused."""
    words: list[str] = []
    for word in marked.split():
        if words and not owntext.with_fields(words[-1]):  # a mark that stands alone belongs to the word after it
            words[-1] += word
        else:
            words.append(word)
    if len(words) > 1 and not owntext.with_fields(words[-1]):  # and one at the end to the word before it
        words[-2:] = [words[-2] + words[-1]]
    old = windows(" ".join(words))
    if owntext.FIELD[0] not in marked:
        return old
    out, inside, at = [], False, 0
    starts = [0] if len(old) == 1 else list(range(0, len(words) - OVERLAP, WINDOW - OVERLAP))
    for first, text in zip(starts, old):
        for word in words[at:first]:
            for char in word:
                inside = True if char == owntext.FIELD[0] else False if char == owntext.FIELD[1] else inside
        at = first
        text = owntext.without_fields((owntext.FIELD[0] if inside else "") + text + owntext.FIELD[1])
        text = " ".join(owntext.with_fields(text).split())
        out.append(text if _counts(text) else "")
    return out


_FUNCTION_WORDS = set("the a an of and in to for with is are was were from by on as that this these each between during not or at than both using shown".split())


def _prose(paragraphs: list[str]) -> int:
    """How much running text these paragraphs hold, by its small words: print inside a figure has hardly any."""
    return sum(word.lower() in _FUNCTION_WORDS for text in paragraphs for word in re.findall(r"[A-Za-z]+", text))


def split_legend(number: str, lines: list[str], running: frozenset[str] = frozenset()) -> list[tuple[str, list[str]]]:
    """The text that follows a figure's label in a supplement, cut where the legend ends: [(figure number, paragraphs),
    ('', paragraphs of what follows), (the next figure's number, its legend), ...]. The first is the figure's own.
    `running` holds the file's running heads (lower case): "Supplementary Information" on every page is no heading."""
    out: list[tuple[str, list[str]]] = [(number, [])]
    before = ""
    for at in _paragraphs(lines):
        first, text = lines[at[0]], _join(lines, at)
        whole = not BREAKS_OFF.search(before)
        figure = NEXT_FIGURE.match(first) if whole else None
        if figure and figure.group(1) != out[-1][0]:
            out.append((figure.group(1), []))
            text = " ".join(" ".join([figure.group(2), *(lines[i] for i in at[1:])]).split())
        elif not figure and whole and first.lower() not in running and (NEXT_HEADING.match(first) or NEXT_LABEL.match(first)):
            out.append(("", []))
        elif out[-1][0] and _counts(text) and sum(len(x) + 1 for x in out[-1][1]) + len(text) > LEGEND_CHARS and out[-1][1]:
            out.append(("", []))  # longer than any legend: the rest is text
        if _counts(text):
            out[-1][1].append(text)
        before = text or before
    kept: list[tuple[str, list[str]]] = []
    for n, paragraphs in out:
        if n and paragraphs and len(paragraphs[0]) > LEGEND_CHARS:  # one paragraph too long to be a legend: cut at a sentence
            cut = max(paragraphs[0].rfind(". ", 0, LEGEND_CHARS) + 1, paragraphs[0].rfind(" ", 0, LEGEND_CHARS) if ". " not in paragraphs[0][:LEGEND_CHARS] else 0)
            kept += [(n, [paragraphs[0][:cut].strip()]), ("", [paragraphs[0][cut:].strip(), *paragraphs[1:]])]
        else:
            kept.append((n, paragraphs))
    return kept


def _segments(paragraphs: list[str]) -> list[str]:
    """Running text in pieces to cite: a new one starts where a paragraph ends a sentence and the piece is long enough."""
    out: list[list[str]] = [[]]
    for text in paragraphs:
        out[-1].append(text)
        if sum(len(x.split()) for x in out[-1]) >= SEGMENT_WORDS and text.endswith((".", "!", "?", ".)", ").")):
            out.append([])
    return [" ".join(x) for x in out if x]


def parse_supplements(citekey: str, abstract: list[str], preprint: bool = False, left_out: list[LeftOut] | None = None,
                      strict: bool = False, reader: str | None = None) -> list[Passage]:
    """Supplementary figure legends (matched to figS images) and other supplement paragraphs, of one version. What is
    not the paper's own (owntext.supplement_is) is marked by its kind; that, and a copy of the article, is noted in
    `left_out`.

    Paragraphs are numbered as they always were, over all the paper's supplements (except the forms and copies that
    never had numbers, and have no passages); the text that a legend used to swallow is numbered after them."""
    stem = figure_names.stem(citekey, preprint)
    probes = [squash(a)[:80] for a in abstract if len(squash(a)) >= 80]
    n = 0
    items: list[dict] = []    # in the files' order: numbered text, legends, and text still to be numbered
    for path in sorted(PAPERS.glob(f"{stem}-supp-*")):
        marked = supplement_text(path, strict, reader)
        text = owntext.with_fields(marked)
        if not text.strip():
            continue
        copied = any(p in squash(text) for p in probes)
        numbered = not (is_boilerplate(text) or copied)
        what = owntext.supplement_is(text) or ("a copy of the article" if copied else "")
        raw = marked.splitlines()
        tidy = lambda line: re.sub(r"\s{2,}", " ", line.strip(" |"))  # noqa: E731
        lines = [tidy(owntext.with_fields(line)) for line in raw]         # as passages are numbered
        running = frozenset(line for line, times in Counter(line.lower() for line in lines if line).items() if times >= RUNNING)
        blocks: list[tuple[str, list[str], list[str]]] = [("", [], [])]  # a figure's number, its lines, and the same marked
        for line, marks in zip(lines, raw):
            m = SUPP_LEGEND.match(line)
            if m:
                mine = SUPP_LEGEND.match(tidy(owntext.without_fields(marks)))
                blocks.append((m.group(1) or m.group(2), [m.group(3) or ""], [(mine.group(3) if mine else m.group(3)) or ""]))
            else:
                blocks[-1][1].append(line)
                blocks[-1][2].append(tidy(marks))
        made = 0
        for number, body, read in blocks:
            if number:
                legend = " ".join(text for text in (_join(body, at) for at in _paragraphs(body)) if _counts(text))
                made += bool(legend)
                if what:
                    if legend and numbered:
                        items.append({"path": path, "theirs": number, "legend": legend})
                    continue
                for k, (figure, paragraphs) in enumerate(split_legend(number, [tidy(owntext.without_fields(x)) for x in read], running)):
                    if paragraphs:
                        items.append({"path": path, "figure": figure, "paragraphs": paragraphs,
                                      "was": "" if k == 0 else f"{citekey}#figS{number}"})
                continue
            for at in _paragraphs(body):
                before = _join(body, at)
                if not _counts(before):
                    continue
                places = len(windows(before))
                made += places
                if not what or numbered:
                    items.append({"path": path, "chunks": numbered_windows(_join(read, at)), "first": n + 1 if numbered else 0,
                                  "kind": owntext.THEIRS if what else "supplement"})
                n += places if numbered else 0
        if what and left_out is not None:
            left_out.append(LeftOut(path.name, what, made))
    best: dict[str, dict] = {}  # a figure labelled more than once (a contents list, a page's head): its legend is the one with most to read
    for item in items:
        if item.get("figure"):
            held = best.get(item["figure"])
            if held is None or _prose(item["paragraphs"]) > _prose(held["paragraphs"]):
                best[item["figure"]] = item
    passages: list[Passage] = []
    used: set[str] = set(best)

    def add(section: str, chunks: list[str], first: int, was: str = "", kind: str = "supplement") -> None:
        nonlocal n
        if first:  # each window has a number of its own
            passages.extend(Passage(f"{citekey}#s{first + i}", kind, section, chunk) for i, chunk in enumerate(chunks) if chunk)
            return
        chunks = [chunk for chunk in chunks if chunk]
        if not chunks:
            return
        n += 1     # numbered after everything else: one number, with the windows of a long piece under it
        passages.extend(Passage(f"{citekey}#s{n}" + (f".{i}" if len(chunks) > 1 else ""), "supplement", section, chunk, was=was)
                        for i, chunk in enumerate(chunks, 1))

    for item in items:
        section = f"Supplement ({item['path'].name})"
        if "chunks" in item:
            add(section, item["chunks"], item["first"], kind=item["kind"])
            continue
        if "theirs" in item:  # a figure's label in a letter: a figure of the paper's own with that number comes first
            if item["theirs"] not in used:
                used.add(item["theirs"])
                passages.append(Passage(f"{citekey}#figS{item['theirs']}", owntext.THEIRS, section, item["legend"], label=f"Supplementary Fig. {item['theirs']}"))
            continue
        figure, paragraphs = item["figure"], item["paragraphs"]
        if figure and best[figure] is item:
            image = next(iter(sorted((ASSETS / citekey).glob(f"{stem}-figS{figure}.*"))), None)
            pid = f"{citekey}#figS{figure}"
            passages.append(Passage(pid, "figure", section, " ".join(paragraphs), label=f"Supplementary Fig. {figure}",
                                    image=f"{citekey}/{image.name}" if image else "", was=item["was"] if item["was"] != pid else ""))
            continue
        if figure and squash(" ".join(paragraphs)).rstrip("0123456789") in squash(" ".join(best[figure]["paragraphs"])):
            continue  # a line of a contents list: the legend says it
        for piece in _segments(paragraphs):
            add(section, windows(piece), 0, item["was"] or f"{citekey}#figS{figure}")
    return passages


def page_version(citekey: str) -> str | None:
    """The version the source page was read from, from its raw: field: 'preprint' when raw: names a
    <citekey>-preprint file, 'published' when it names another file of the paper, None when it names neither
    (no page, 'none (read from PMC full text)', or another paper's file)."""
    page = SOURCES / f"{citekey}.md"
    raw = frontmatter(page).get("raw", "").strip("'\"") if page.exists() else ""
    if not raw.startswith("raw/"):
        return None
    name = Path(raw.split()[0]).name
    for version in ("preprint", "published"):  # preprint first: its names also start with '<citekey>-'
        stem = figure_names.stem(citekey, version == "preprint")
        if Path(name).stem == stem or name.startswith(f"{stem}-supp-"):
            return version
    return None


def main_xml(citekey: str) -> tuple[Path, str] | None:
    """The JATS XML the knowledge base indexes for a citekey, and its version. When the page names its version,
    only that version's XML counts: indexing the other one would put text and figure numbers in the knowledge base
    that the page doesn't use. Otherwise the version of record, then the preprint."""
    want = page_version(citekey)
    for version in [want] if want else ["published", "preprint"]:
        xml = PAPERS / f"{figure_names.stem(citekey, version == 'preprint')}.xml"
        if xml.exists():
            return xml, version
    return None


def parse(citekey: str, strict: bool = False, was: str = "xpdf") -> Paper | None:
    """A paper's text from its XML and supplements. `strict`: the paper is indexed already, so a supplement that cannot
    be read in time, or not with the pdftotext that read it first (`was`, see supplement_reader), stops the parse
    (SupplementUnread) rather than move the passage IDs of those after it or change their words."""
    found = main_xml(citekey)
    if found is None:
        return None
    xml, version = found
    preprint = version == "preprint"
    paper = parse_jats(citekey, xml, preprint)
    paper.version, paper.xml = version, xml.relative_to(PAPERS.parent.parent).as_posix()
    have = {p.pid for p in paper.passages}
    abstract = [p.text for p in paper.passages if p.kind == "abstract"]
    reader = None  # one pdftotext for all of a paper's PDF supplements, decided before any is read
    if any(p.suffix.lower() == ".pdf" for p in PAPERS.glob(f"{figure_names.stem(citekey, preprint)}-supp-*")):
        chosen = supplement_reader(strict, was)
        if chosen:
            paper.supp_reader, reader = chosen
    paper.passages += [p for p in parse_supplements(citekey, abstract, preprint, paper.left_out, strict, reader) if p.pid not in have]
    return paper


if __name__ == "__main__":
    for key in sys.argv[1:]:
        paper = parse(key)
        if paper is None:
            print(f"{key}: no XML for the version its page was read from")
            continue
        kinds: dict[str, int] = {}
        for p in paper.passages:
            kinds[p.kind] = kinds.get(p.kind, 0) + 1
        imgs = sum(1 for p in paper.passages if p.image)
        print(f"{key} ({paper.version}, {paper.xml}): {kinds}, {imgs} with images, {len(paper.references)} refs")
        for what in paper.left_out:
            print(f"  not searched: {what}")

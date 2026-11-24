"""Parse one paper's raw files into passages, figures and references with stable IDs.

Passage IDs are `<citekey>#a<N>` (abstract), `#p<N>` (body and back-matter
paragraphs, in document order), `#fig...` (figure legends, named like the image
files: fig2, edfig3, fig1-supp1, figS4, graphical-abstract), `#table<N>` and
`#s<N>` (supplement paragraphs). Long paragraphs are split into ~300-word
windows, `#p12.1`, `#p12.2`, keeping the paragraph ID as the citation anchor.

Ground truth only: text comes verbatim from raw/ (JATS XML, supplement PDFs via
pdftotext, Word supplements via antiword). Nothing here is model-generated.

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
from dataclasses import dataclass, field
from pathlib import Path

from . import figures as figure_names
from .common import ASSETS, PAPERS, SOURCES, frontmatter, tool

XLINK = "{http://www.w3.org/1999/xlink}href"
WINDOW, OVERLAP = 300, 50  # words; ~512 tokens per chunk
SUPP_LEGEND = re.compile(
    r"^\s*\|?\s*(?:Supplementary|Supplemental|Suppl\.)\s+Fig(?:ure)?\.?\s*S?(\d+)\.?\s*\|?\s*$|"
    r"^\s*(?:Supplementary|Supplemental|Suppl\.)\s+Fig(?:ure)?\.?\s*S?(\d+)\.\s+(.+)$",
    re.I)


@dataclass
class Passage:
    pid: str
    kind: str  # abstract | body | figure | table | supplement
    section: str
    text: str
    label: str = ""
    image: str = ""
    refs: list[str] = field(default_factory=list)  # reference IDs cited in this passage
    figs: list[str] = field(default_factory=list)  # figure IDs mentioned in this passage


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
class Paper:
    citekey: str
    passages: list[Passage]
    references: list[Reference]
    version: str = "published"  # or "preprint": which version's files were parsed
    xml: str = ""  # the main file parsed, relative to the vault (raw/papers/...)


def text_of(el: ET.Element | None) -> str:
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def windows(text: str) -> list[str]:
    words = text.split()
    if len(words) <= WINDOW + OVERLAP:
        return [text]
    return [" ".join(words[i:i + WINDOW]) for i in range(0, len(words) - OVERLAP, WINDOW - OVERLAP)]


def figure_id(name: str, stem: str) -> str:
    """'schneider-2014-corollary-discharge-fig2.jpg' -> 'fig2'. stem is the citekey, or '<citekey>-preprint' for a
    preprint's images, so both versions give the same IDs."""
    return Path(name).stem.removeprefix(f"{stem}-")


def parse_jats(citekey: str, xml: Path, preprint: bool = False) -> Paper:
    stem = figure_names.stem(citekey, preprint)
    root = ET.parse(xml).getroot()
    parent = {child: p for p in root.iter() for child in p}
    by_file = {fig["file"]: fig["name"] for fig in figure_names.figures(citekey, preprint)}
    xml_fig_ids: dict[str, str] = {}  # XML id (F1, fig1s1) -> our figure ID (fig1, fig1-supp1)
    for el in root.iter():
        href = el.get(XLINK) or ""
        if el.tag == "graphic" and href in by_file:
            owner = el
            while owner in parent and owner.tag not in ("fig", "table-wrap"):
                owner = parent[owner]
            if owner.get("id"):
                xml_fig_ids[owner.get("id")] = figure_id(by_file[href], stem)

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

    for i, p in enumerate(p for ab in root.iter("abstract") if ab.get("abstract-type") != "graphical"
                          for p in ab.iter("p")):
        add("abstract", "Abstract", p, "a", i + 1)

    counter = [0]

    def walk(el: ET.Element, path: list[str]) -> None:
        for child in el:
            if child.tag == "sec":
                walk(child, path + [text_of(child.find("title"))])
            elif child.tag == "p":
                kept = ET.Element("p")  # paragraph text without nested figures and tables
                kept.text = child.text
                for sub in child:
                    if sub.tag not in ("fig", "fig-group", "table-wrap"):
                        kept.append(sub)
                counter[0] += 1
                add("body", " > ".join(t for t in path if t), kept, "p", counter[0])
            elif child.tag in ("list", "disp-quote", "boxed-text"):
                walk(child, path)

    for part in (root.find("body"), root.find("back")):
        if part is not None:
            walk(part, [])

    seen: set[str] = set()
    for el in list(root.iter("fig")) + list(root.iter("table-wrap")):
        label = text_of(el.find("label")).rstrip(".")
        caption = text_of(el.find("caption"))
        graphic = el.find(".//graphic")
        href = graphic.get(XLINK) if graphic is not None else ""
        if el.tag == "fig":
            fid = xml_fig_ids.get(el.get("id", ""), "")
            if not fid and href in by_file:
                fid = figure_id(by_file[href], stem)
            fid = fid or (figure_names.slug(label) if label else el.get("id", "fig"))
            image = str(ASSETS / citekey / by_file[href]) if href in by_file else ""
            kind = "figure"
        else:
            fid = figure_names.slug(label) if label else el.get("id", "table")
            cells = " ".join(" | ".join(text_of(c) for c in row) for row in el.iter("tr"))
            caption = f"{caption} {cells}".strip()
            image, kind = "", "table"
        if fid in seen or not (caption or image):
            continue
        seen.add(fid)
        if image and not Path(image).exists():
            image = ""
        passages.append(Passage(f"{citekey}#{fid}", kind, "Figures" if kind == "figure" else "Tables",
                                caption, label=label, image=image))

    references = []
    for ref in root.iter("ref"):
        ids = {p.get("pub-id-type"): (p.text or "").strip() for p in ref.iter("pub-id")}
        references.append(Reference(
            ref_id=ref.get("id", ""), doi=ids.get("doi", "").lower(), pmid=ids.get("pmid", ""),
            title=text_of(ref.find(".//article-title")), year=text_of(ref.find(".//year")),
            source=text_of(ref.find(".//source")), text=text_of(ref)[:500]))
    return Paper(citekey, passages, references)


XPDF = Path("C:/Program Files/Git/mingw64/bin/pdftotext.exe")  # Xpdf 4, which Git for Windows brings


def pdftotext() -> str | None:
    """The pdftotext that supplements are read with: Xpdf's, wherever a build is started from. Under Git Bash it is the
    first on PATH and made every supplement passage there is; a build started by the app or from PowerShell would find
    Poppler's, which lays text out differently: a third of those passages would come out otherwise (measured 2026-11-24 on
    24 files), and the claims that rest on them would no longer find their words."""
    return str(XPDF) if XPDF.exists() else tool("pdftotext")


def supplement_text(path: Path) -> str:
    """Plain text of a supplement: PDF via pdftotext, .doc via antiword, .docx as zipped XML."""
    suffix = path.suffix.lower()
    if suffix == ".pdf" and pdftotext():
        return subprocess.run([pdftotext(), "-layout", str(path), "-"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace").stdout
    if suffix == ".doc" and tool("antiword"):
        return subprocess.run([tool("antiword"), "-w", "0", str(path)], capture_output=True,
                              text=True, encoding="utf-8", errors="replace").stdout
    if suffix == ".docx":
        import zipfile
        xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8", "replace")
        return re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", xml))
    return ""


def is_boilerplate(text: str) -> bool:
    """Reporting checklists and summaries carry no findings."""
    head = text[:3000].lower()
    return any(k in head for k in ("reporting summary", "reporting checklist", "# main figures",
                                   "life sciences reporting", "nature research wishes"))


def squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def parse_supplements(citekey: str, abstract: list[str], preprint: bool = False) -> list[Passage]:
    """Supplementary figure legends (matched to figS images) and other supplement paragraphs, of one version.

    Skips reporting checklists and supplements that repeat the abstract (a copy of the article).
    """
    stem = figure_names.stem(citekey, preprint)
    passages = []
    n = 0
    probes = [squash(a)[:80] for a in abstract if len(squash(a)) >= 80]
    for path in sorted(PAPERS.glob(f"{stem}-supp-*")):
        text = supplement_text(path)
        if not text.strip() or is_boilerplate(text):
            continue
        if any(p in squash(text) for p in probes):
            continue
        lines = [re.sub(r"\s{2,}", " ", ln.strip(" |")) for ln in text.splitlines()]
        blocks: list[tuple[str, list[str]]] = [("", [])]
        for line in lines:
            m = SUPP_LEGEND.match(line)
            if m:
                blocks.append((m.group(1) or m.group(2), [m.group(3) or ""]))
            else:
                blocks[-1][1].append(line)
        for number, body in blocks:
            paragraphs = [" ".join(p.split()) for p in "\n".join(body).split("\n\n")]
            paragraphs = [p for p in paragraphs if len(p.split()) >= 8 and p != "[pic]"]
            if number:
                image = next(iter(sorted((ASSETS / citekey).glob(f"{stem}-figS{number}.*"))), None)
                legend = " ".join(paragraphs)
                if legend:
                    passages.append(Passage(f"{citekey}#figS{number}", "figure", f"Supplement ({path.name})",
                                            legend, label=f"Supplementary Fig. {number}",
                                            image=str(image) if image else ""))
            else:
                for para in paragraphs:
                    for chunk in windows(para):
                        n += 1
                        passages.append(Passage(f"{citekey}#s{n}", "supplement", f"Supplement ({path.name})", chunk))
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


def parse(citekey: str) -> Paper | None:
    found = main_xml(citekey)
    if found is None:
        return None
    xml, version = found
    preprint = version == "preprint"
    paper = parse_jats(citekey, xml, preprint)
    paper.version, paper.xml = version, xml.relative_to(PAPERS.parent.parent).as_posix()
    have = {p.pid for p in paper.passages}
    abstract = [p.text for p in paper.passages if p.kind == "abstract"]
    paper.passages += [p for p in parse_supplements(citekey, abstract, preprint) if p.pid not in have]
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

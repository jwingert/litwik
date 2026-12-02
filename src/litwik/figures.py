"""Name a paper's figure images by their figure labels. Standard library only.

Usage:
  litwik figures <citekey>            rename raw/assets/<citekey>/* to standard names
  litwik figures <citekey> --dry-run  show the renames without doing them
  litwik figures <citekey> --list     print a Figures list for the source page
  add --preprint to any of these for the preprint's files (raw/papers/<citekey>-preprint.xml)

Names come from the labels in raw/papers/<citekey>.xml (JATS):
  Figure 2                        -> <citekey>-fig2.jpg
  Figure 1—figure supplement 1    -> <citekey>-fig1-supp1.jpg   (eLife)
  Extended Data Figure 3          -> <citekey>-edfig3.jpg       (Nature)
  Figure S4 / Supplementary Fig 4 -> <citekey>-figS4.jpg
  graphical abstract              -> <citekey>-graphical-abstract.jpg
  Table 1                         -> <citekey>-table1.jpg
  uncaptioned supplementary file  -> <citekey>-suppfile<label>.jpg
A preprint's images carry -preprint after the citekey (<citekey>-preprint-fig2.jpg),
in the same folder, so both versions of a work can sit side by side (CLAUDE.md
section 3). Every name starts with the citekey, so names are unique across the
vault and Obsidian can embed them as ![[<name>]]. Existing files are never overwritten.
"""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from .config import active

ROOT = active().root
PAPERS = ROOT / "raw" / "papers"
ASSETS = ROOT / "raw" / "assets"
XLINK = "{http://www.w3.org/1999/xlink}href"
IMAGE_EXT = (".jpg", ".jpeg", ".gif", ".png", ".tif", ".tiff")
LABEL_RULES = [
    (re.compile(r"figure\s*(\d+)\W+figure\s*supplement\s*(\d+)", re.I), "fig{0}-supp{1}"),
    (re.compile(r"extended\s*data\s*fig(?:ure)?\.?\s*(\d+)", re.I), "edfig{0}"),
    (re.compile(r"supplement(?:ary|al)\s*fig(?:ure)?\.?\s*S?(\d+)", re.I), "figS{0}"),
    (re.compile(r"fig(?:ure)?\.?\s*S(\d+)", re.I), "figS{0}"),
    (re.compile(r"fig(?:ure)?\.?\s*(\d+)", re.I), "fig{0}"),
    # Extended Data and supplementary tables get their own IDs, so they never collide with main Table N.
    (re.compile(r"extended\s*data\s*table\s*(\d+)", re.I), "edtable{0}"),
    (re.compile(r"(?:supplement(?:ary|al)\s*table\s*S?|table\s*S)(\d+)", re.I), "tableS{0}"),
    (re.compile(r"table\s*(\d+)", re.I), "table{0}"),
]


def text_of(el: ET.Element | None) -> str:
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def slug(label: str) -> str:
    for pattern, fmt in LABEL_RULES:
        m = pattern.search(label)
        if m and (fmt != "table{0}" or not label.lower().startswith("supplementary data")):
            return fmt.format(*m.groups())
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def stem(citekey: str, preprint: bool = False) -> str:
    """File-name stem of one version of a paper: '<citekey>' or '<citekey>-preprint'."""
    return f"{citekey}-preprint" if preprint else citekey


def figures(citekey: str, preprint: bool = False, papers: Path | None = None) -> list[dict]:
    """One entry per image the XML references: original file, new name, label, title. `papers`: the raw/papers folder
    (default: the active wiki's)."""
    xml = (PAPERS if papers is None else papers) / f"{stem(citekey, preprint)}.xml"
    if not xml.exists():
        return []
    root = ET.parse(xml).getroot()
    parent = {child: p for p in root.iter() for child in p}
    out = []
    for el in root.iter():
        href = el.get(XLINK) or ""
        if el.tag not in ("graphic", "media") or not href:
            continue
        if el.tag == "media" and not href.lower().endswith(IMAGE_EXT):
            continue
        owner = el
        while owner in parent and owner.tag not in ("fig", "table-wrap", "supplementary-material"):
            owner = parent[owner]
        label = text_of(owner.find("label")).rstrip(".")
        caption = owner.find("caption")
        title = text_of(caption.find("title")) if caption is not None else ""
        if not title and caption is not None:
            title = text_of(caption).split(". ")[0]
        in_graphical = any(a.tag == "abstract" and a.get("abstract-type") == "graphical"
                           for a in _ancestors(el, parent))
        if in_graphical:
            name = "graphical-abstract"
        elif owner.tag == "supplementary-material" and (not label or label.isdigit()):
            name = f"suppfile{label or len(out) + 1}"
        elif label:
            name = slug(label)
        else:
            name = Path(href).stem.lower()
        ext = Path(href).suffix.lower() or ".jpg"
        out.append({"file": Path(href).name, "name": f"{stem(citekey, preprint)}-{name}{ext}",
                    "label": label or ("Graphical abstract" if in_graphical else ""),
                    "title": title.rstrip(".")})
    return out


def _ancestors(el: ET.Element, parent: dict) -> list[ET.Element]:
    chain = []
    while el in parent:
        el = parent[el]
        chain.append(el)
    return chain


def rename(citekey: str, dry_run: bool = False, preprint: bool = False) -> list[str]:
    folder = ASSETS / citekey  # both versions share the citekey's folder
    messages = []
    for fig in figures(citekey, preprint):
        src, dest = folder / fig["file"], folder / fig["name"]
        if src == dest or not src.exists():
            continue
        if dest.exists():
            messages.append(f"  skip  {fig['file']} -> {fig['name']} (target exists)")
            continue
        if not dry_run:
            src.rename(dest)
        messages.append(f"  {'would ' if dry_run else ''}rename  {fig['file']} -> {fig['name']}")
    return messages


def main() -> int:
    parser = argparse.ArgumentParser(description="Name figure images by their figure labels.")
    parser.add_argument("citekey")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--list", action="store_true", help="print a Figures list for the source page")
    parser.add_argument("--preprint", action="store_true", help="the preprint's XML and image names")
    args = parser.parse_args()

    figs = figures(args.citekey, args.preprint)
    if not figs:
        print(f"{args.citekey}: no XML or no figures in raw/papers/{stem(args.citekey, args.preprint)}.xml")
        return 1
    if args.list:
        folder = ASSETS / args.citekey
        for fig in figs:
            have = "" if (folder / fig["name"]).exists() else "  (image not in raw/assets)"
            label = fig["label"] if fig["label"] and not fig["label"].isdigit() else "Supplementary file"
            title = f"{fig['title']}." if fig["title"] else "no caption in the XML; legend is in the supplement PDF."
            print(f"- **{label}**: {title} `{fig['name']}`{have}")
        return 0
    print(args.citekey)
    lines = rename(args.citekey, args.dry_run, args.preprint)
    for line in lines or ["  nothing to rename"]:
        print(line)
    if lines and not args.dry_run:
        link_after(args.citekey)
    return 0


def link_after(citekey: str) -> None:
    """Images named or filed after the paper's last build: fill its empty images in the knowledge base
    (figures_link.py). Silent when the paper is not built yet."""
    import sqlite3

    from . import figures_link
    from .config import active

    try:
        done = figures_link.after_filing(active(), citekey)
    except sqlite3.Error as exc:
        print(f"  not linked in the knowledge base ({exc}): `litwik figures-link {citekey} --apply`")
        return
    if done is not None and done.get("linked"):
        print(f"  {done['linked']} image{'' if done['linked'] == 1 else 's'} linked in the knowledge base")


if __name__ == "__main__":
    sys.exit(main())

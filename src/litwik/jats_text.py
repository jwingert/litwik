"""Turn a paper's JATS XML into readable text for ingest. Standard library only.

Usage:
  litwik jats_text <citekey>              print to stdout
  litwik jats_text <citekey> --out DIR    write DIR/<citekey>.txt

Reads raw/papers/<citekey>.xml and prints, in order: title, abstracts, body
sections with headings (methods included when they are in the body or back
matter), every figure and table legend (with figure supplements and table
cells), and the supplementary-material captions. References are left out.
For a preprint's XML, give <citekey>-preprint as the citekey: it reads
raw/papers/<citekey>-preprint.xml and writes <citekey>-preprint.txt.
Never writes into raw/: point --out at a scratch folder.
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from .config import active

ROOT = active().root
PAPERS = ROOT / "raw" / "papers"
FLOATS = ("fig", "fig-group", "table-wrap")


def text_of(el: ET.Element | None) -> str:
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def body_lines(el: ET.Element, depth: int, floats: list[ET.Element]) -> list[str]:
    """Section headings and paragraphs; figures and tables are collected for the legend block."""
    lines = []
    for child in el:
        if child.tag == "sec":
            lines.append("\n" + "#" * min(depth + 1, 6) + " " + text_of(child.find("title")))
            lines += body_lines(child, depth + 1, floats)
        elif child.tag == "p":
            for nested in [n for n in child if n.tag in FLOATS]:
                floats.append(nested)
                child.remove(nested)
            lines.append(text_of(child))
        elif child.tag in FLOATS:
            floats.append(child)
        elif child.tag == "list":
            lines += ["- " + text_of(item) for item in child.iter("list-item")]
    return lines


def legend(el: ET.Element) -> str:
    if el.tag == "fig-group":
        return "\n".join(legend(fig) for fig in el if fig.tag == "fig")
    parts = [f"[{text_of(el.find('label')) or el.get('id')}] {text_of(el.find('caption'))}"]
    for child in el.iter("fig"):
        if child is not el:  # eLife figure supplements nest inside their parent figure
            parts.append(f"  [{text_of(child.find('label'))}] {text_of(child.find('caption'))}")
    if el.tag == "table-wrap":
        parts += ["  | " + " | ".join(text_of(cell) for cell in row) + " |" for row in el.iter("tr")]
    return "\n".join(parts)


def jats_text(xml: Path) -> str:
    root = ET.parse(xml).getroot()
    lines = [f"TITLE: {text_of(root.find('.//article-title'))}"]
    for abstract in root.iter("abstract"):
        lines.append(f"\n## ABSTRACT ({abstract.get('abstract-type') or 'main'})\n{text_of(abstract)}")
    floats: list[ET.Element] = []
    body = root.find("body")
    if body is not None:
        lines += body_lines(body, 1, floats)
    back = root.find("back")
    if back is not None:
        for sec in back.iter("sec"):
            lines.append("\n## BACK: " + text_of(sec.find("title")))
            lines += [text_of(p) for p in sec.findall("p")]
        lines += ["FOOTNOTE: " + text_of(fn) for fn in back.iter("fn")]
    lines.append("\n\n## FIGURE AND TABLE LEGENDS")
    seen: set[int] = set()
    for el in floats + list(root.iter("fig")) + list(root.iter("table-wrap")):
        if id(el) in seen:
            continue
        seen.update(id(fig) for fig in el.iter("fig"))
        seen.add(id(el))
        lines.append(legend(el) + "\n")
    lines.append("\n## SUPPLEMENTARY MATERIAL")
    lines += [f"- {sm.get('id')}: {text_of(sm)}" for sm in root.iter("supplementary-material")]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Readable text from a paper's JATS XML.")
    parser.add_argument("citekey")
    parser.add_argument("--out", type=Path, help="folder to write <citekey>.txt into (not raw/)")
    args = parser.parse_args()

    xml = PAPERS / f"{args.citekey}.xml"
    if not xml.exists():
        print(f"no XML at {xml.relative_to(ROOT).as_posix()}", file=sys.stderr)
        return 1
    text = jats_text(xml)
    if args.out is None:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
        return 0
    out = args.out.resolve()
    if out == ROOT / "raw" or ROOT / "raw" in out.parents:
        print("refusing to write into raw/", file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    dest = out / f"{args.citekey}.txt"
    dest.write_text(text, encoding="utf-8")
    print(f"{dest}  ({len(text) // 1000} kB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

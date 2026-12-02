"""Link figure images filed after a paper's last build to its legends.

Usage:
  litwik figures-link [<citekey> ...]           say, paper by paper, which empty images would be linked (nothing is written)
  litwik figures-link [<citekey> ...] --apply   link them

A build stores a figure's image only when the file is in raw/assets at the time (parse.py). Images made later (pdfs.py
draws them from the PDF's pages, `litwik figures` names them, fetch_paper files PMC's) are not seen until the paper is
built again. This fills those images in place: passages.image, as "<citekey>/<file>", by the parser's own matching:

  - a figure of the XML: the image its graphic names, under its standard name (figures.py), when the legend stored is
    the XML's legend still;
  - a supplementary figure (figS<n>, legend read from a supplement): <stem>-figS<n>.<ext>.

A paper is matched in the version it was built from (papers.version), so a preprint's images go with the preprint's
legends and never with the version of record's. Only an empty image is filled. Text, IDs, order, claims, findings and
vectors are not changed, and a stored image is never replaced. What is still missing is reported with why: no XML for
the version, a label whose file is not in raw/assets (or is there under the XML's own name: `litwik figures <citekey>`
renames it), a legend that is no longer the XML's (build the paper again), or a file that no legend names.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from . import figures as figure_names
from . import owntext
from .figures import IMAGE_EXT

FIGURE_FILE = re.compile(r"(?:ed)?fig(?:S?\d+|\d+-supp\d+)")  # names of figures, not of tables or files


def _version(row: sqlite3.Row | tuple) -> str:
    version, parsed = row[1] or "", row[2] or ""
    if version in ("published", "preprint"):
        return version
    return "preprint" if Path(parsed).stem.endswith("-preprint") else "published"


def _wanted(citekey: str, preprint: bool, papers: Path) -> tuple[dict[str, tuple[str, str, str]], bool]:
    """What the parser links for the figures of the XML: pid -> (image, its caption, the XML's own file name). False
    when the version has no XML."""
    xml = papers / f"{figure_names.stem(citekey, preprint)}.xml"
    if not xml.is_file():
        return {}, False
    from .parse import jats_floats

    root = ET.parse(xml).getroot()
    out = {}
    for _el, fid, kind, _label, caption, image, href in jats_floats(citekey, root, owntext.outside(root), preprint, papers):
        if kind == "figure":
            out[f"{citekey}#{fid}"] = (image, caption, Path(href).name if href else "")
    return out, True


def _supplement_image(citekey: str, stem: str, pid: str, assets: Path) -> str:
    """parse_supplements' image for a figS<n> legend: the first <stem>-figS<n>.* in the paper's folder."""
    m = re.fullmatch(rf"{re.escape(citekey)}#figS(\w+)", pid)
    if not m:
        return ""
    found = next(iter(sorted((assets / citekey).glob(f"{stem}-figS{m.group(1)}.*"))), None)
    return f"{citekey}/{found.name}" if found else ""


def _files(citekey: str, stem: str, assets: Path) -> set[str]:
    """This version's figure images in the paper's folder (a preprint's are <citekey>-preprint-..., and the version of
    record's are the others), as "<citekey>/<file>"."""
    folder = assets / citekey
    if not folder.is_dir():
        return set()
    other = f"{citekey}-preprint-"
    out = set()
    for path in folder.iterdir():
        if not path.is_file() or path.suffix.lower() not in IMAGE_EXT or not path.name.startswith(f"{stem}-"):
            continue
        if stem == citekey and path.name.startswith(other):
            continue
        if FIGURE_FILE.fullmatch(Path(path.name).stem.removeprefix(f"{stem}-")):
            out.add(f"{citekey}/{path.name}")
    return out


def plan(conn: sqlite3.Connection, citekey: str, assets: Path, papers: Path) -> dict:
    """What linking would do for one paper: {"citekey", "version", "link": [(pid, image)], "had": n, "missing":
    [(pid, why)], "unnamed": [file], "note": str}. Reads only."""
    row = conn.execute("SELECT citekey, version, parsed_file, source_page FROM papers WHERE citekey = ?", (citekey,)).fetchone()
    out = {"citekey": citekey, "version": "", "link": [], "had": 0, "missing": [], "unnamed": [], "note": ""}
    if row is None:
        out["note"] = "not in the knowledge base"
        return out
    if not row[3]:
        out["note"] = "indexed ahead of the wiki (no source page): its figures come with its next build"
        return out
    version = out["version"] = _version(row)
    preprint = version == "preprint"
    stem = figure_names.stem(citekey, preprint)
    wanted, has_xml = _wanted(citekey, preprint, papers)
    if not has_xml:
        out["note"] = f"no XML for the {version} version (raw/papers/{stem}.xml)"
    rows = conn.execute("SELECT pid, kind, section, text, coalesce(image, '') FROM passages WHERE citekey = ? "
                        "AND (kind = 'figure' OR (kind = ? AND section = 'Figures')) ORDER BY ord, id",
                        (citekey, owntext.THEIRS)).fetchall()
    named = set()
    for pid, kind, section, text, image in rows:
        if image:
            out["had"] += 1
            named.add(image)
            continue
        why, value = "", ""
        if section == "Figures":
            if not has_xml:
                why = "no XML"
            elif pid not in wanted:
                why = "the XML has no figure of this ID (build the paper again)"
            else:
                value, caption, original = wanted[pid]
                if not value:
                    why = "the XML names no image for it"
                elif caption != text:
                    why, value = "its legend is no longer the XML's (build the paper again)", ""
                elif not (assets / value).is_file():
                    why = (f"its file is there under the XML's name {original}: `litwik figures {citekey}"
                           f"{' --preprint' if preprint else ''}` renames it" if original and (assets / citekey / original).is_file()
                           else f"a label without a file: {Path(value).name} is not in raw/assets")
                    value = ""
        elif section.startswith("Supplement"):
            value = _supplement_image(citekey, stem, pid, assets)
            if not value:
                m = re.search(r"#figS(\w+)$", pid)
                why = f"a label without a file: no {stem}-figS{m.group(1) if m else '?'}.* in raw/assets"
        else:
            why = f"a figure in section {section!r}, which is not linked"
        if value:
            out["link"].append((pid, value))
            named.add(value)
        elif kind == "figure":
            out["missing"].append((pid, why))
    out["unnamed"] = sorted(f.split("/", 1)[1] for f in _files(citekey, stem, assets) - named)
    return out


def link(conn: sqlite3.Connection, citekeys: list[str] | None, assets: Path, papers: Path, apply: bool = False) -> list[dict]:
    """plan() for these papers (None: every paper of the wiki), and with apply the empty images filled. Committed here."""
    if citekeys is None:
        citekeys = [r[0] for r in conn.execute("SELECT citekey FROM papers ORDER BY citekey")]
    plans = [plan(conn, key, assets, papers) for key in citekeys]
    if apply:
        with conn:
            for p in plans:
                done = 0
                for pid, value in p["link"]:
                    done += conn.execute("UPDATE passages SET image = ? WHERE pid = ? AND coalesce(image, '') = ''",
                                         (value, pid)).rowcount
                p["linked"] = done
    return plans


def after_filing(wiki, citekey: str) -> dict | None:
    """Link a paper's new images in a wiki's knowledge base, after they are filed (pdfs.py, figures.py, fetch_paper).
    None when the wiki has no knowledge base or the paper is not in it yet (its build takes the images)."""
    db = Path(wiki.db_path)
    if not db.is_file():
        return None
    conn = sqlite3.connect(db, timeout=120)
    try:
        if conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'passages'").fetchone() is None:
            return None
        if conn.execute("SELECT 1 FROM papers WHERE citekey = ?", (citekey,)).fetchone() is None:
            return None
        return link(conn, [citekey], wiki.root / "raw" / "assets", wiki.root / "raw" / "papers", apply=True)[0]
    finally:
        conn.close()


def say(p: dict, apply: bool) -> list[str]:
    """Lines for one paper; none when there is nothing to say."""
    n = p.get("linked", len(p["link"])) if apply else len(p["link"])
    if not (n or p["missing"] or p["unnamed"] or p["note"]):
        return []
    head = f"{p['citekey']}" + (f" ({p['version']})" if p["version"] else "") + ": "
    parts = [f"{'linked' if apply else 'would link'} {n}"] if n else []
    if p["had"]:
        parts.append(f"{p['had']} linked before")
    if p["missing"]:
        parts.append(f"{len(p['missing'])} still missing")
    if p["unnamed"]:
        parts.append(f"{len(p['unnamed'])} file{'s' if len(p['unnamed']) != 1 else ''} without a legend")
    lines = [head + ("; ".join(parts) or p["note"])]
    if p["note"] and parts:
        lines.append(f"  {p['note']}")
    for why, count in Counter(_reason(w) for _pid, w in p["missing"]).most_common():
        pids = [pid.split("#", 1)[1] for pid, w in p["missing"] if _reason(w) == why]
        lines.append(f"  missing {count}: {why} ({', '.join(pids[:12])}{', ...' if len(pids) > 12 else ''})")
    if p["unnamed"]:
        lines.append(f"  no legend names: {', '.join(p['unnamed'][:8])}{', ...' if len(p['unnamed']) > 8 else ''}")
    return lines


def _reason(why: str) -> str:
    """A reason without the file it names, so the figures of a paper are counted under one line each."""
    return "a label without a file in raw/assets" if why.startswith("a label without a file") else why


def totals(plans: list[dict], apply: bool) -> str:
    linked = sum(p.get("linked", len(p["link"])) if apply else len(p["link"]) for p in plans)
    papers = sum(1 for p in plans if (p.get("linked", len(p["link"])) if apply else len(p["link"])))
    why = Counter(_reason(w) for p in plans for _pid, w in p["missing"])
    return (f"{len(plans)} papers: {linked} images {'linked' if apply else 'to link'} in {papers} papers; "
            f"{sum(len(p['missing']) for p in plans)} figures still without one"
            + (" (" + ", ".join(f"{w} {n}" for w, n in why.most_common()) + ")" if why else "")
            + f"; {sum(len(p['unnamed']) for p in plans)} files no legend names; "
            f"{sum(1 for p in plans if p['note'].startswith('no XML'))} papers with no XML for their version; "
            f"{sum(1 for p in plans if p['note'].startswith('indexed ahead'))} indexed ahead of the wiki, left to their build")


def main() -> int:
    parser = argparse.ArgumentParser(description="Link figure images filed after a paper's last build to its legends: "
                                                 "only empty images are filled. Without --apply, nothing is written.")
    parser.add_argument("citekeys", nargs="*", help="these papers (default: every paper of the wiki)")
    parser.add_argument("--apply", action="store_true", help="fill the empty images (default: say what would be done)")
    args = parser.parse_args()
    from .common import ASSETS, DB_PATH, PAPERS

    if not DB_PATH.exists():
        print(f"no knowledge base at {DB_PATH}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(DB_PATH, timeout=120)
    try:
        plans = link(conn, args.citekeys or None, ASSETS, PAPERS, apply=args.apply)
    finally:
        conn.close()
    for p in plans:
        for line in say(p, args.apply) if (args.citekeys or p["link"] or p["missing"] or p["unnamed"]) else []:
            print(line)
    print(totals(plans, args.apply))
    if not args.apply and any(p["link"] for p in plans):
        print("nothing written: run again with --apply to link them")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Structural lint for a wiki. Standard library only.

Usage:  litwik lint            (run from the vault root, or anywhere)
Problems (exit code 1): broken wikilinks and figure embeds, orphan pages,
missing/invalid frontmatter, pages missing from index.md (source pages: in no
hub, once the wiki has hub pages), raw files that don't exist, `figures:
images` with no images in raw/assets/<citekey>/.
Notes (informational): (uncited) markers, abstract-only sources, inbox
files waiting to be processed, sources without a local PDF, sources without
figure images.
Versions (CLAUDE.md section 3): a source page read from a preprint names a
<citekey>-preprint file in raw:. Problems: source_kind that disagrees with
raw:, `figures: images` with no images of the version read, a figure embed of
the other version (a half-finished preprint upgrade; a page may embed its own
preprint figures only under '## Changes from the preprint'), and two source
pages with the same doi. The local-PDF note looks for the version read.
Not checked: figure numbers cited in text, file names in code spans, index.md
lines, and whether a page's doi agrees with the candidates table.
Content-level checks (contradictions, stale claims) are the LLM's job;
see CLAUDE.md section 6.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path

from .config import active

_ACTIVE = active()
ROOT = _ACTIVE.root
TITLE = _ACTIVE.title
WIKI = ROOT / "wiki"
INDEX = ROOT / "index.md"
INBOX = ROOT / "raw" / "inbox"
PAPERS = ROOT / "raw" / "papers"
ASSETS = ROOT / "raw" / "assets"
IMAGE_EXT = (".jpg", ".jpeg", ".gif", ".png", ".tif", ".tiff", ".svg")

# Inside markdown tables the alias pipe is escaped: [[target\|alias]].
WIKILINK = re.compile(r"\[\[([^\]|#\\]+)\\?(?:#[^\]|]*)?(?:\\?\|[^\]]*)?\]\]")
CODE_SPAN = re.compile(r"```.*?```|`[^`\n]*`", re.S)
TYPES = {"source", "concept", "circuit", "method", "debate", "synthesis", "hub", "overview", "meta"}
REQUIRED = ["type", "title", "created", "updated"]
SOURCE_REQUIRED = ["citekey", "authors", "year", "doi", "evidence_basis", "figures", "human_reviewed"]
FIGURES = {"images", "pdf-only", "none"}
SOURCE_KINDS = {"primary", "review", "preprint", "commentary", "talk", "notes"}
# Pages that are entry points and need no inbound links.
ROOTS = {"overview", "reading-queue", "pdf-checklist", "field-map"}


CHANGES = re.compile(r"^(#+)\s*\**\s*changes from the preprint\b", re.I | re.M)


def raw_path(fm: dict[str, str]) -> str:
    """The raw: value read as a YAML scalar: a quoted value up to its closing quote, otherwise without a trailing
    comment. A note after the path ('raw/papers/x.pdf (accepted manuscript)') is dropped when only the path exists."""
    value = fm.get("raw", "").strip()
    if value[:1] in ("'", '"'):
        end = value.find(value[0], 1)
        return value[1:end] if end > 0 else value[1:]
    value = re.sub(r"\s+#.*$", "", value).strip()
    if value.startswith("raw/") and not (ROOT / value).exists() and (ROOT / value.split()[0]).exists():
        return value.split()[0]
    return value


def without_changes(text: str) -> str:
    """A page without its 'Changes from the preprint' section, the one place a page read from the version of record
    may embed its own preprint figures (CLAUDE.md, Upgrade a preprint page)."""
    m = CHANGES.search(text)
    if not m:
        return text
    end = re.compile(rf"^#{{1,{len(m.group(1))}}}\s", re.M).search(text, m.end())
    return text[:m.start()] + (text[end.start():] if end else "")


def version_of(name: str, raw: str) -> str | None:
    """'preprint' when raw: names a <citekey>-preprint file, 'published' when it names another file of the paper,
    else None. The same rule as page_version in parse.py."""
    if not raw.startswith("raw/"):
        return None
    file = Path(raw).name
    for version, stem in (("preprint", f"{name}-preprint"), ("published", name)):
        if Path(file).stem == stem or file.startswith(f"{stem}-supp-"):
            return version
    return None


def has_images(name: str, version: str | None) -> bool:
    """Images of the version read: <citekey>-preprint-* for a preprint, the others for the version of record."""
    folder = ASSETS / name
    files = [p.name for p in folder.glob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXT] if folder.exists() else []
    preprint = {f for f in files if f.startswith(f"{name}-preprint-")}
    if version == "preprint":
        return bool(preprint)
    if version == "published":
        return any(f not in preprint for f in files)
    return bool(files)


def frontmatter(text: str) -> dict[str, str] | None:
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end == -1:
        return None
    fields = {}
    for line in text[3:end].splitlines():
        m = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
        if m:
            fields[m.group(1)] = m.group(2).strip()
    return fields


def links_in(text: str) -> set[str]:
    return {m.strip() for m in WIKILINK.findall(CODE_SPAN.sub("", text))}


def main() -> int:
    pages = {p.stem: p for p in WIKI.rglob("*.md")}
    vault_names = set(pages) | {p.stem for p in ROOT.glob("*.md")}
    asset_names = {p.name for p in ASSETS.rglob("*") if p.is_file()} if ASSETS.exists() else set()
    asset_owner = {p.name: p.parent.name for p in ASSETS.rglob("*") if p.is_file()} if ASSETS.exists() else {}
    versions = {}  # source page -> the version it was read from (embeds on any page are checked against it)
    by_doi = defaultdict(list)
    for name, path in pages.items():
        fm = frontmatter(path.read_text(encoding="utf-8")) or {}
        if fm.get("type") == "source":
            versions[name] = version_of(name, raw_path(fm))
            doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", fm.get("doi", "").strip().strip("'\""), flags=re.I)
            if doi.lower() not in ("", "null", "none", "~"):
                by_doi[doi.lower()].append(name)
    problems: dict[str, list[str]] = defaultdict(list)
    for doi, names in sorted(by_doi.items()):  # one work, two pages: ingested twice
        if len(names) > 1:
            problems["source pages with the same doi"].append(f"{doi}: {', '.join(sorted(names))}")
    notes: dict[str, list[str]] = defaultdict(list)
    inbound: dict[str, set[str]] = defaultdict(set)

    dupes = defaultdict(list)
    for p in WIKI.rglob("*.md"):
        dupes[p.stem].append(p)
    for name, paths in dupes.items():
        if len(paths) > 1:
            problems["duplicate filename"].append(f"{name}: {[str(x.relative_to(ROOT)) for x in paths]}")

    page_types: dict[str, str] = {}
    for name, path in sorted(pages.items()):
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        fm = frontmatter(text)
        page_types[name] = (fm or {}).get("type", "")
        if fm is None:
            problems["missing frontmatter"].append(rel)
        else:
            missing = [k for k in REQUIRED if not fm.get(k)]
            if missing:
                problems["frontmatter fields missing"].append(f"{rel}: {', '.join(missing)}")
            if fm.get("type") and fm["type"] not in TYPES:
                problems["unknown page type"].append(f"{rel}: {fm['type']}")
            if fm.get("type") == "source":
                missing = [k for k in SOURCE_REQUIRED if k not in fm]
                if missing:
                    problems["source fields missing"].append(f"{rel}: {', '.join(missing)}")
                if fm.get("citekey") and fm["citekey"] != name:
                    problems["citekey != filename"].append(f"{rel}: {fm['citekey']}")
                if fm.get("evidence_basis") == "abstract-only":
                    notes["abstract-only sources (weaker evidence)"].append(rel)
                raw = raw_path(fm)
                if raw.startswith("raw/") and not (ROOT / raw).exists():
                    problems["raw file missing"].append(f"{rel}: {raw}")
                kind, version = fm.get("source_kind", ""), versions.get(name)
                if kind and kind not in SOURCE_KINDS:
                    problems["invalid source_kind"].append(f"{rel}: {kind}")
                elif version == "preprint" and kind and kind != "preprint":
                    problems["raw: is a preprint file but source_kind is not preprint"].append(f"{rel}: {kind}")
                elif version == "published" and kind == "preprint":
                    problems["source_kind: preprint but raw: is not a preprint file"].append(f"{rel}: {raw}")
                if not (PAPERS / f"{name}{'-preprint' if version == 'preprint' else ''}.pdf").exists():
                    notes["sources without a local PDF (see wiki/pdf-checklist.md)"].append(name)
                figs = fm.get("figures", "")
                if figs and figs not in FIGURES:
                    problems["invalid figures value"].append(f"{rel}: {figs}")
                elif figs == "images" and not has_images(name, version):
                    problems["figures: images but no images of the version read in raw/assets/<citekey>/"].append(rel)
                elif figs in ("pdf-only", "none"):
                    notes[f"sources without figure images (figures: {figs})"].append(name)
        outside_changes = links_in(without_changes(text)) if name in versions else set()
        for target in links_in(text):
            if target.lower().endswith(IMAGE_EXT):
                if target not in asset_names:
                    problems["broken figure embed"].append(f"{rel} -> [[{target}]]")
                    continue
                owner = asset_owner.get(target, "")
                preprint_image = target.startswith(f"{owner}-preprint-")
                if versions.get(owner) == "published" and preprint_image and (name != owner or target in outside_changes):
                    problems["embeds a preprint figure; that page now reads the version of record"].append(
                        f"{rel} -> [[{target}]]")
                elif versions.get(owner) == "preprint" and not preprint_image:
                    problems["embeds a version-of-record figure; that page still reads the preprint"].append(
                        f"{rel} -> [[{target}]]")
                continue
            if target not in vault_names:
                problems["broken link"].append(f"{rel} -> [[{target}]]")
            elif target != name:
                inbound[target].add(name)
        n_uncited = text.count("(uncited)")
        if n_uncited:
            notes["(uncited) markers"].append(f"{rel}: {n_uncited}")

    index_text = INDEX.read_text(encoding="utf-8") if INDEX.exists() else ""
    indexed = links_in(index_text)
    for name in indexed:
        inbound[name].add("index")
    # Since 2026-11-22 index.md is a root index of hubs and topic pages; source pages are listed in the hubs.
    hubs = {n for n, t in page_types.items() if t == "hub"}
    for name, path in sorted(pages.items()):
        rel = path.relative_to(ROOT).as_posix()
        if hubs and page_types.get(name) == "source":
            if not inbound[name] & hubs:
                problems["source page in no hub"].append(rel)
        elif name not in indexed and name != "reading-queue":
            problems["not in index.md"].append(rel)
        # Orphan = nothing but index.md links here. Hubs are entry points, like the overview.
        if name not in ROOTS and page_types.get(name) != "hub" and not (inbound[name] - {"index"}):
            problems["orphan (no inbound links from wiki pages)"].append(rel)
    for name in sorted(indexed - vault_names):
        problems["broken link"].append(f"index.md -> [[{name}]]")

    if INBOX.exists():
        for f in sorted(INBOX.iterdir()):
            if f.is_file() and not f.name.startswith("."):
                notes["inbox files waiting to be processed"].append(f.name)

    print(f"{TITLE} lint: {len(pages)} pages under wiki/")
    if not problems:
        print("No problems found.")
    for kind in sorted(problems):
        print(f"\nPROBLEM: {kind} ({len(problems[kind])})")
        for item in problems[kind]:
            print(f"  - {item}")
    for kind in sorted(notes):
        print(f"\nnote: {kind} ({len(notes[kind])})")
        for item in notes[kind]:
            print(f"  - {item}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

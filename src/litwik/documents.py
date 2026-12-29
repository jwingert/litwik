"""Documents written in the app: drafts that cite the wiki's corpus, exported to Word and PDF.

A document is a folder under litwik's documents folder (`~/.litwik/settings.toml` `[documents] dir`; by default
<Documents>/litwik), shared by every wiki, outside any wiki so that a manuscript is yours and the wiki stays the agent's:

    <slug>/
      draft.html      the document as the editor writes it: text and formatting (richdoc.py describes the format)
      document.json   title, dates, citation style, page setup (paper, margins, body font and spacing, header, footer
                      and page numbers)
      refs.json       the bibliography: one CSL-JSON entry per cited work
      figures/        images the draft embeds: ![caption](figures/name.png)
      context/        other files you add for the agent to read

A document can also link folders that lie elsewhere (a manuscript's figures, the code of its analysis): document.json
names them, and linked.py reads them where they are, never writing to them.
      exports/        the .docx and .pdf files produced; <doc>.docx carries the newer modification time of draft.html and
                      document.json, as read before the build (docxcopy.stamp)
      reviews/        one folder per round sent to co-authors: what was sent, what came back, what was decided

The editor is what-you-see-is-what-you-get: fonts, sizes, indents, spacing and margins are set with its toolbar and
kept in the file, and the Word export carries them over (docxwrite.py). A document made before this, with a
draft.md in Markdown, is converted the first time it is opened; its draft.md is left where it was.

A citation names one or more works of refs.json, and can record the passage each rests on (key#p12). The passage
is litwik's own: it is used to check the sentence against that passage and to link to it, and it never appears in
an export. In text an agent reads or writes, the same citation is written [@key#p12; @other-key].

Bibliographic data for refs.json comes from a lookup by DOI (doi.org's CSL-JSON, the registry's own record), never
from memory. When the lookup cannot be made, the entry is built from what the wiki holds and marked incomplete.

Every wiki writes into the same folders, so a change that reads a document's files and writes them back holds that
document's lock (lock_for) while it does, and a file is written whole or not at all (a temp file, then a rename). A
document.json or refs.json that cannot be read is never taken as empty: the change is refused and the file is left as
it is.
"""

from __future__ import annotations

import collections
import contextlib
import functools
import hashlib
import mimetypes
import html
import itertools
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Mapping
from pathlib import Path
from xml.etree import ElementTree

from . import docxcopy, docxread, docxwrite, equations, figsize, linked, remote, review, richdoc, writerkb
from .dbio import connect, figure_path
from . import config
from .config import Wiki, home
from .kb import Kb, _sentences
from .search import coverage  # a statement against a passage's own text: what the calibrated cutoff is set on
from .works import Works

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
CITATION = re.compile(r"(?<![\w.])@(?P<key>[A-Za-z0-9](?:[A-Za-z0-9_:.-]*[A-Za-z0-9])?)(?:#(?P<pid>[A-Za-z0-9][A-Za-z0-9_.-]*))?")
MATH = re.compile(r"\$[^$\s][^$]*\$")  # an equation in an agent's Markdown: $...$ or $$...$$
EQUATION_BLOCK = "that block is an equation: citations and footnotes go in a paragraph"
BOX_CONTENT = "a text box holds paragraphs and equations only"
BOX_BLOCKS = "name consecutive paragraphs or equations outside lists, tables and boxes"
BOX_SETTINGS = "width is a whole number; align is left, center or right; wrap is none, left, right or both; border is true or false"
BOX_INSIDE = "name a paragraph or equation inside the box"
NOT_A_BOX = "that block is not a text box"
GROUP = re.compile(r"\[[^\[\]]*@[^\[\]]*\]")  # a bracketed citation group: [@a; see @b, p. 3]


_no_table = writerkb._no_table  # a database the build has not filled yet: its tables are missing


def _written_keys(op) -> set[str]:
    """The citekeys an edit operation's own text cites: the bracketed [@key] groups of its Markdown or caption, and
    every @key of a "cite" operation's citation."""
    if not isinstance(op, dict):
        return set()
    keys = {m.group("key") for m in CITATION.finditer(str(op.get("citation") or ""))}
    for field in ("markdown", "caption"):
        for group in GROUP.finditer(str(op.get(field) or "")):
            keys |= {m.group("key") for m in CITATION.finditer(group.group(0))}
    return keys
REVISION_AUTHOR = "Your revision (litwik)"  # the author Word gives the changes between two rounds
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".tif", ".tiff", ".webp")
CSL_FIELDS = ("type", "title", "author", "issued", "container-title", "container-title-short", "volume", "issue", "page",
              "DOI", "URL", "publisher", "editor", "PMID", "PMCID")
STYLE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
HISTORY_KEEP = 80        # kept versions of a draft; the oldest go first
AUTO_SNAPSHOT_S = 600    # while you write, a version is kept at most this often
PAPER = {"letter": (612.0, 792.0), "a4": (595.3, 841.9), "legal": (612.0, 1008.0)}  # points
SLOTS = ("left", "center", "right")
# header and footer: a line of text at the left, the centre and the right of every page. page_number: where the number
# stands ("none", "header" or "footer", and which side), how it reads ("n": 1, "page": Page 1, "of": 1 of 9) and the
# number of the first page. first_page_different: the first page has no header, footer or number.
PAGE = {"size": "letter", "orientation": "portrait", "margins": {"top": 72.0, "right": 72.0, "bottom": 72.0, "left": 72.0},
        "font": "Times New Roman", "font_size": 12.0, "line_spacing": 1.5, "space_after": 8.0, "unit": "in",
        "header": {"left": "", "center": "", "right": ""}, "footer": {"left": "", "center": "", "right": ""},
        "page_number": {"place": "none", "align": "center", "format": "n", "start": 1}, "first_page_different": False}
NESTED = ("margins", "header", "footer", "page_number")  # the settings of PAGE that are groups of their own
UA = "litwik-writer/0.1 (personal research wiki; Python urllib)"
# doi.org's CSL-JSON often carries the registry's own name for a type; a citation processor needs the CSL one, or it
# formats a journal article as a chapter ("In Nature, vol. 513")
CSL_TYPE = {"journal-article": "article-journal", "proceedings-article": "paper-conference", "book-chapter": "chapter", "posted-content": "article",
            "monograph": "book", "edited-book": "book", "reference-book": "book", "dissertation": "thesis", "report-component": "report",
            "journal-issue": "article-journal", "peer-review": "review", "book-section": "chapter", "book-part": "chapter"}


_LOCKS: dict[Path, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def lock_for(folder: Path) -> threading.RLock:
    """The one lock of a document's folder, whichever wiki asks: held while its files are read and written back.
    It holds within one process only. Two litwik services writing one document at the same instant can drop an
    entry: an accepted risk, since one service serves every wiki."""
    key = Path(folder).resolve()
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = _LOCKS[key] = threading.RLock()
        return lock


def _holding(method):
    """The method runs holding the lock of the document it names (lock_for its folder). A name that is not a
    document's is left for the method to refuse."""
    @functools.wraps(method)
    def run(self, doc, *args, **kwargs):
        if not isinstance(doc, str) or not SLUG.match(doc):
            return method(self, doc, *args, **kwargs)
        with lock_for(self.root / doc):
            return method(self, doc, *args, **kwargs)
    return run


class DocumentError(Exception):
    """Something the person can act on: a missing document, a bad name, a failed export."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------------------------------ where things are
def pandoc() -> str | None:
    from .programs import pandoc as found

    return found()


def _trimmed(parts: list) -> list:
    """Inline content without the white space at its two ends."""
    parts = list(parts)
    for at, strip in ((0, str.lstrip), (-1, str.rstrip)):
        while parts and isinstance(parts[at], str) and not parts[at].strip():
            parts.pop(at)
        if parts and isinstance(parts[at], str):
            parts[at] = strip(parts[at])
    return parts


def _shown_html(parts, top: bool = True) -> str:
    """Inline content as the citation processor gave it, as HTML for the editor to show: italics, bold, raised and
    lowered text and small capitals are kept, and a link as linked text without its address; anything else is kept as
    its text alone. The tab after an entry's number (a numbered style) is kept as a tab."""
    kept = {"i": "i", "em": "i", "b": "b", "strong": "b", "sup": "sup", "sub": "sub"}
    out = []
    for part in parts:
        if isinstance(part, str):
            out.append(html.escape(part, quote=False))
            continue
        inner = _shown_html(part.children, False)
        if part.tag in kept:
            out.append(f"<{kept[part.tag]}>{inner}</{kept[part.tag]}>")
        elif part.tag == "span" and "smallcaps" in part.attrs.get("class", "").split():
            out.append(f'<span style="font-variant: small-caps">{inner}</span>')
        elif part.tag == "a":  # shown as a link, as the Word file has it, but it leads nowhere from the editor
            out.append(f"<a>{inner}</a>")
        elif part.tag == "br":
            out.append(" ")
        elif part.tag == "tab":
            out.append("\t")
        else:
            out.append(inner)
    text = "".join(out)
    return re.sub(r" ?\t ?", "\t", re.sub(r"[^\S\t]+", " ", text)).strip() if top else text


def slugify(title: str) -> str:
    text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60].strip("-") or "document"


# ------------------------------------------------------------------------------------------ the bibliography
def label(entry: dict) -> str:
    """'Doe 1999', 'Doe & Smith 1999', 'Doe et al. 1999' from a CSL entry."""
    names = [a.get("family") or a.get("literal") or "" for a in entry.get("author") or []]
    names = [n for n in names if n]
    year = ((entry.get("issued") or {}).get("date-parts") or [[None]])[0][0]
    who = names[0] if len(names) == 1 else f"{names[0]} & {names[1]}" if len(names) == 2 else f"{names[0]} et al." if names else ""
    return " ".join(str(x) for x in (who, year) if x) or entry.get("id", "")


def csl_by_doi(doi: str) -> dict | None:
    """The registry's own CSL-JSON record for a DOI, or None when it cannot be fetched."""
    request = urllib.request.Request(f"https://doi.org/{urllib.parse.quote(doi)}",
                                     headers={"Accept": "application/vnd.citationstyles.csl+json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(request, timeout=20) as r:
            record = json.load(r)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    if not isinstance(record, dict) or not record.get("title"):
        return None
    entry = {k: record[k] for k in CSL_FIELDS if record.get(k)}
    entry["type"] = CSL_TYPE.get(str(entry.get("type", "")), entry.get("type") or "article-journal")
    return entry


def _authors(text: str) -> list[dict]:
    """'[Schneider DM, Nelson A]' (how source pages list authors) as CSL names."""
    out = []
    for name in (n.strip() for n in text.strip("[]").split(",") if n.strip()):
        family, _, given = name.partition(" ")
        out.append({"family": family, "given": given} if given else {"literal": family})
    return out


# ------------------------------------------------------------------------------------------ documents
def _words(text: str) -> list[str]:
    """The words of a text, for comparing a selection with a sentence whatever the spacing and punctuation between them."""
    return re.findall(r"\w+", text.lower())


def _within(part: list[str], whole: list[str]) -> bool:
    n = len(part)
    return n > 0 and any(whole[i:i + n] == part for i in range(len(whole) - n + 1))


def _touches(sentence: str, selected: list[str]) -> bool:
    """Whether a sentence is part of what was selected: all of it, a selection inside it, or a selection that starts or
    ends in it by two words or more."""
    words = _words(sentence)
    if not words or not selected:
        return False
    if _within(words, selected) or _within(selected, words):
        return True
    most = min(len(words), len(selected))
    return any(words[-n:] == selected[:n] or words[:n] == selected[-n:] for n in range(2, most + 1))


def _block_equations(block: richdoc.Node) -> list[richdoc.Node]:
    """The equation nodes of one block, in order, as Word has them in that block's paragraph: a footnote's equations
    are in the footnote's own paragraph, so they are left out (unless the block is the footnote)."""
    out: list[richdoc.Node] = []

    def visit(node: richdoc.Node) -> None:
        if richdoc.is_math(node) or richdoc.is_display_math(node):
            out.append(node)
            return
        for child in node.children:
            if isinstance(child, richdoc.Node) and not richdoc.is_note(child):
                visit(child)

    visit(block)
    return out


def _math_latex(node: richdoc.Node) -> str:
    return node.attrs.get("data-math-display", "") if richdoc.is_display_math(node) else node.attrs.get("data-math", "")


class Documents:
    def __init__(self, wiki: Wiki, wikis: Mapping[str, Wiki] | None = None):
        self.wiki = wiki
        self.wikis = wikis  # the wikis the app serves: where a citation from another wiki is looked up first (_other)
        self.root = wiki.documents_dir
        self.kb, self.works = Kb(wiki), Works(wiki)
        self._previews: dict[tuple, dict] = {}  # the last few citation previews: the same citations in the same style are not set twice

    # -- the wiki each citation comes from
    def _other(self, name: str) -> Wiki | None:
        """The wiki of that name: this one, one the app serves, or one registered on this computer; None when absent."""
        return self.wiki if name == self.wiki.name else config.wiki_named(name, self.wikis)

    def wiki_of(self, entry: dict, meta: dict) -> str:
        """The wiki a refs.json entry was cited from: its own "wiki"; for an entry saved before entries had one, the
        wiki that made the document (document.json "wiki"); else this one."""
        for value in (entry.get("wiki"), meta.get("wiki")):
            if isinstance(value, str) and value:
                return value
        return self.wiki.name

    # -- folders and files
    def folder(self, doc: str) -> Path:
        if not SLUG.match(doc or ""):
            raise DocumentError("a document is named by lowercase letters, digits and hyphens", 404)
        folder = self.root / doc
        if not (folder / "draft.html").is_file() and not (folder / "draft.md").is_file():
            raise DocumentError(f"no document '{doc}'", 404)
        return folder

    def draft(self, folder: Path) -> Path:
        """The document's draft.html. A document that only has an earlier Markdown draft gets one made from it (under
        the document's lock, so a draft written meanwhile is never replaced by the converted Markdown)."""
        path = folder / "draft.html"
        if not path.is_file():
            with lock_for(folder):
                if not path.is_file():
                    self._readable(folder)  # an unreadable document.json or refs.json refuses before anything is written
                    self._write(path, richdoc.from_markdown((folder / "draft.md").read_text(encoding="utf-8"), pandoc()))
        return path

    def tree(self, folder: Path) -> richdoc.Node:
        return richdoc.parse(self.draft(folder).read_text(encoding="utf-8"))

    @staticmethod
    def _json(folder: Path, name: str, kind: type, what: str):
        """A JSON file of the document, or None when there is none. One that cannot be read, is not JSON or is not
        `what` refuses the action (409) and is left as it is."""
        def refused(why: str) -> DocumentError:
            return DocumentError(f"{name} of '{folder.name}' cannot be read ({why}); fix or remove it", 409)

        try:
            text = (folder / name).read_text(encoding="utf-8")
        except FileNotFoundError:
            if (folder / name).is_symlink():  # a link whose file cannot be reached is there, and unreadable: never no file
                raise refused("a link to a file that cannot be reached") from None
            return None
        except OSError as exc:
            raise refused(exc.strerror or type(exc).__name__) from None
        except UnicodeDecodeError:
            raise refused("not UTF-8 text") from None
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise refused(f"not valid JSON: {exc}") from None
        if not isinstance(data, kind) or (kind is list and not all(isinstance(r, dict) for r in data)):
            raise refused(f"not {what}")
        return data

    def _meta(self, folder: Path) -> dict:
        meta = self._json(folder, "document.json", dict, "a JSON object") or {}
        page = PAGE | {k: v for k, v in dict(meta.get("page") or {}).items() if k in PAGE}
        for group in NESTED:  # a document saved before a setting existed takes its default
            given = page.get(group) if isinstance(page.get(group), dict) else {}
            page[group] = PAGE[group] | {k: v for k, v in given.items() if k in PAGE[group]}
        return {"title": folder.name, "created": "", "style": "", "template": ""} | meta | {"page": page}

    def _corpus(self) -> set[str]:
        """The citekeys of the papers in the knowledge base. A wiki whose knowledge base is not built yet has none."""
        import sqlite3

        if not self.wiki.db_path.is_file():
            return set()
        try:
            return {r[0] for r in connect(self.wiki.db_path).execute("SELECT citekey FROM papers")}
        except sqlite3.OperationalError:
            return set()

    # -- what the corpus holds: hooks a lab server wiki's documents (labdocs.LabDocuments) read from its server
    def _paper(self, citekey: str) -> dict | None:
        """The corpus's `papers` row of a citekey, as a dict; None when the corpus has no such paper (or no database)."""
        if not self.wiki.db_path.is_file():
            return None
        conn = connect(self.wiki.db_path)
        try:
            row = conn.execute("SELECT * FROM papers WHERE citekey = ?", (citekey,)).fetchone()
        finally:
            conn.close()
        return dict(row) if row is not None else None

    def _work(self, work: str) -> dict | None:
        """A work in scope, by its key."""
        return self.works.get(work)

    def _figure(self, figure_id: str) -> tuple[bytes, str, str]:
        """A figure of the corpus: its image's bytes, the image's file name and the caption a document gives it."""
        row = self.kb.conn().execute("SELECT p.pid, p.label, p.text, p.image, pa.cite FROM passages p JOIN papers pa ON pa.citekey = "
                                     "p.citekey WHERE p.pid = ? AND p.kind IN ('figure', 'table')", (figure_id,)).fetchone()
        source = figure_path(row["image"], self.kb.wiki.root / "raw" / "assets") if row is not None else None
        if source is None or not source.is_file():
            raise DocumentError(f"no image on disk for {figure_id}", 404)
        return source.read_bytes(), source.name, f"{row['label'] or figure_id} of {row['cite']}, reproduced."

    def _cutoff_now(self) -> float:
        """The calibrated cutoff of this wiki as it stands now (0.5 before its knowledge base is built)."""
        return self._cutoff(self.kb.conn()) if self.wiki.db_path.is_file() else 0.5

    def _refs(self, folder: Path) -> list[dict]:
        refs = self._json(folder, "refs.json", list, "a list of objects")
        return [] if refs is None else refs

    def _readable(self, folder: Path) -> dict:
        """The document's settings, once document.json and refs.json are known to be readable: a change checks this
        before it writes anything, so an unreadable file refuses it with nothing changed."""
        self._refs(folder)
        return self._meta(folder)

    @staticmethod
    def _write(path: Path, text: str) -> None:
        """Write a file whole: a temp file beside it, then a rename over it. On any error the temp file is removed and
        the file is as it was."""
        handle, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
        tmp = Path(name)
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    @staticmethod
    def _stamp(path: Path) -> str:
        return str(path.stat().st_mtime_ns)

    def listing(self) -> list[dict]:
        out = []
        for folder in sorted(self.root.iterdir()) if self.root.is_dir() else []:
            if folder.is_dir() and SLUG.match(folder.name) and ((folder / "draft.html").is_file() or (folder / "draft.md").is_file()):
                draft = self.draft(folder)
                root = richdoc.parse(draft.read_text(encoding="utf-8"))
                out.append({"id": folder.name, "title": self._meta(folder)["title"], "words": len(re.findall(r"\w+", richdoc.plain_text(root))),
                            "citations": sum(len(g) for g in richdoc.citation_groups(root)),
                            "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(draft.stat().st_mtime))})
        return sorted(out, key=lambda d: d["updated"], reverse=True)

    def create(self, title: str, fill=None) -> dict:
        """A new, empty document. Its folder is claimed by mkdir, which only one caller (thread or process) can win for a
        name: the losers take the next free name. The folder's lock is held from the claim until the document is whole,
        and through `fill(folder)` when given (import_word), so no other writer meets a half-made document."""
        title = " ".join(title.split()) or "Untitled document"
        base = slugify(title)
        self.root.mkdir(parents=True, exist_ok=True)
        for n in itertools.count(1):
            slug = base if n == 1 else f"{base}-{n}"
            folder = self.root / slug
            with lock_for(folder):
                try:
                    folder.mkdir()
                except FileExistsError:
                    continue
                for sub in ("figures", "context", "exports"):
                    (folder / sub).mkdir()
                self._write(folder / "draft.html", f'<p data-style="title" data-id="{richdoc.new_id()}">{html.escape(title, quote=False)}</p>\n'
                                                   f'<p data-id="{richdoc.new_id()}"></p>\n')
                self._write(folder / "document.json", json.dumps({"title": title, "created": time.strftime("%Y-%m-%d"), "wiki": self.wiki.name,
                                                                  "style": "", "template": "", "page": PAGE}, indent=2) + "\n")
                self._write(folder / "refs.json", "[]\n")
                if fill is not None:
                    fill(folder)
                return self.get(slug)

    def import_word(self, name: str, data: bytes) -> dict:
        """A new document made from a Word file (docxread.py): its text and formatting as the draft, its pictures in
        figures/, its page setup, and the file itself kept in imported/ for reference. Comes back as `get` gives a
        document, with `imported`: what was not carried over, in sentences."""
        clean = re.sub(r"[^\w .()-]", "_", Path(name.replace("\\", "/")).name).strip(" .") or "document.docx"
        if not data:
            raise DocumentError("the uploaded file is empty")
        try:
            read = docxread.read(data, clean)
        except docxread.NotWord as exc:
            raise DocumentError(str(exc)) from None
        except Exception as exc:  # noqa: BLE001 - a damaged file, or XML this does not expect: said, with what went wrong
            raise DocumentError(f"this Word file could not be read ({type(exc).__name__}: {exc})") from None
        def fill(folder: Path) -> None:  # runs inside create, under the new folder's lock, before anyone can open it
            self._write(folder / "draft.html", read["html"] + "\n")
            for file, picture in read["pictures"].items():
                (folder / "figures" / file).write_bytes(picture)
            (folder / "imported").mkdir(exist_ok=True)
            (folder / "imported" / clean).write_bytes(data)
            # what was not carried over as it was, kept beside the file: the app says it once, when the document first opens
            self._write(folder / "imported" / f"{Path(clean).stem}.notes.txt", "\n".join(read["notes"] or ["Everything in the file was carried over."]) + "\n")
            meta = self._meta(folder)
            page = dict(meta["page"])
            for key, value in read["page"].items():  # what the Word file says; the rest keeps the writer's defaults
                page[key] = (page[key] | value) if key in NESTED and isinstance(value, dict) else value
            meta |= {"page": self._page(page), "imported_from": clean}
            self._write(folder / "document.json", json.dumps(meta, indent=2) + "\n")

        made = self.create(read["title"] or Path(clean).stem, fill=fill)
        return made | {"imported": {"file": clean, "notes": read["notes"], "pictures": len(read["pictures"])}}

    @_holding  # the HTML and its stamp are of the same version
    def get(self, doc: str) -> dict:
        folder = self.folder(doc)
        draft = self.draft(folder)
        refs = self._refs(folder)
        meta = self._meta(folder)
        return {"id": doc, **meta, "path": str(folder), "html": draft.read_text(encoding="utf-8"),
                "stamp": self._stamp(draft),
                "refs": [{"key": r.get("id", ""), "label": label(r), "title": r.get("title", ""), "incomplete": bool(r.get("note")),
                          "wiki": self.wiki_of(r, meta), "citekey": r.get("citekey") or r.get("id", "")} for r in refs],
                "figures": sorted(p.name for p in (folder / "figures").glob("*") if p.suffix.lower() in IMAGE_EXT) if (folder / "figures").is_dir() else [],
                "context": sorted(p.name for p in (folder / "context").glob("*") if p.is_file()) if (folder / "context").is_dir() else [],
                "folders": linked.stored(meta),
                "can_export": {"docx": True, "pdf": os.name == "nt"}, "citation_styles": pandoc() is not None,
                "cutoff": self._cutoff_now(),
                "docx_copy": meta.get("docx_copy") is True, "docx_copy_state": (copy_state := docxcopy.state(folder, meta)),
                "docx_copy_warnings": list(docxcopy.WARNINGS.get(str(folder), (0, []))[1]) if copy_state == "warnings" else []}

    @_holding
    def save(self, doc: str, text: str | None, stamp: str | None = None, title: str | None = None, style: str | None = None,
             page: dict | None = None, folders: list | None = None, docx_copy: bool | None = None) -> dict:
        """Write the draft (its HTML) and any changed settings. `stamp` is the one the caller last read: when the file
        has changed since (the agent, or another window, wrote it), nothing is written and the current text comes
        back with conflict set. `text` None leaves the draft alone. `folders` is the list of folders linked to the
        document ({name, path}); each must exist. `docx_copy` switches the .docx copy kept by itself (docxcopy.py)."""
        folder = self.folder(doc)
        meta = self._readable(folder)
        if docx_copy is not None and not isinstance(docx_copy, bool):
            raise DocumentError("docx_copy is true or false")
        draft = self.draft(folder)
        if text is not None:
            if stamp is not None and stamp != self._stamp(draft):
                return self.get(doc) | {"conflict": True}
            self._keep_if_stale(folder, "auto", AUTO_SNAPSHOT_S)
            self._write(draft, text)
        if title is not None or style is not None or page is not None or folders is not None or docx_copy is not None:
            if style is not None and style and not STYLE.match(style):
                raise DocumentError("a citation style is named like 'nature' or 'apa' (letters, digits, hyphens)")
            meta |= {k: v for k, v in (("title", title), ("style", style)) if v is not None}
            if page is not None:
                meta["page"] = self._page(page)
            if folders is not None:
                meta["folders"] = self._linked(linked.clean, folders, linked.stored(meta))
            if docx_copy is not None:
                meta["docx_copy"] = docx_copy
            self._write(folder / "document.json", json.dumps(meta, indent=2) + "\n")
        return {"id": doc, "stamp": self._stamp(draft), "conflict": False, **meta, "folders": linked.stored(meta),
                "docx_copy": meta.get("docx_copy") is True}

    # -- folders linked to the document (linked.py): the user's own figures, code and notes, read where they are
    @staticmethod
    def _linked(work, *args, **kwargs):
        try:
            return work(*args, **kwargs)
        except linked.LinkError as exc:
            raise DocumentError(str(exc))

    def folders(self, doc: str) -> list[dict]:
        return [f for f in linked.stored(self._meta(self.folder(doc))) if f["exists"]]

    def linked_files(self, doc: str, folder: str = "", contains: str = "", limit: int = linked.MAX_FILES) -> dict:
        meta = linked.stored(self._meta(self.folder(doc)))
        found = self._linked(linked.listing, [f for f in meta if f["exists"]], folder, contains, limit)
        return found | {"folders": meta}

    def linked_read(self, doc: str, file: str, start: int = 0, limit: int = linked.CHUNK) -> dict:
        return self._linked(linked.read, self.folders(doc), file, start, limit)

    def linked_search(self, doc: str, query: str, folder: str = "") -> dict:
        return self._linked(linked.search, self.folders(doc), query, folder)

    def linked_picture(self, doc: str, file: str, side: int = 0, fmt: str = "JPEG") -> tuple[bytes | Path, str]:
        """A linked picture for showing: the file itself (or the PNG made from it), or bytes no larger than `side`."""
        path = self._linked(linked.resolve, self.folders(doc), file)
        cache = self.wiki.kb_dir / "linked-cache"
        if side:
            return self._linked(linked.small, path, cache, side, fmt)
        shown = self._linked(linked.picture, path, cache)
        return shown, mimetypes.guess_type(shown.name)[0] or "application/octet-stream"

    def linked_look(self, doc: str, file: str) -> dict:
        """What a model is told about a linked picture it asks to see, with the picture itself, small enough to send."""
        path = self._linked(linked.resolve, self.folders(doc), file)
        cache = self.wiki.kb_dir / "linked-cache"
        data, media = self._linked(linked.for_model, path, cache)
        size = linked.size_of(path, cache)
        return {"file": file, "bytes": path.stat().st_size, "width": size[0] if size else None, "height": size[1] if size else None,
                "data": data, "media": media}

    def _keep_if_stale(self, folder: Path, why: str, seconds: float) -> None:
        """Keep a version of the draft unless one was kept in the last `seconds`."""
        newest = max((p.stat().st_mtime for p in (folder / "history").glob("*.html")), default=0.0) if (folder / "history").is_dir() else 0.0
        if time.time() - newest > seconds:
            self.snapshot(folder, why)

    @staticmethod
    def _page(page: dict) -> dict:
        """Page setup as sent by the app, checked: paper, orientation, margins and body text within what a printer takes."""
        out = dict(PAGE)
        if page.get("size") in PAPER:
            out["size"] = page["size"]
        if page.get("orientation") in ("portrait", "landscape"):
            out["orientation"] = page["orientation"]
        if page.get("unit") in ("in", "cm"):
            out["unit"] = page["unit"]
        font = " ".join(str(page.get("font") or "").split())
        if font and re.fullmatch(r"[\w .'-]{1,60}", font):
            out["font"] = font

        def number(value, low: float, high: float, default: float) -> float:
            try:
                return min(high, max(low, round(float(value), 2)))
            except (TypeError, ValueError):
                return default

        out["font_size"] = number(page.get("font_size"), 6, 72, PAGE["font_size"])
        out["line_spacing"] = number(page.get("line_spacing"), 0.8, 4, PAGE["line_spacing"])
        out["space_after"] = number(page.get("space_after"), 0, 72, PAGE["space_after"])
        width, height = PAPER[out["size"]] if out["orientation"] == "portrait" else PAPER[out["size"]][::-1]
        margins = dict(page.get("margins") or {})
        out["margins"] = {side: number(margins.get(side), 0, (height if side in ("top", "bottom") else width) / 2 - 36, PAGE["margins"][side])
                          for side in ("top", "right", "bottom", "left")}
        for band in ("header", "footer"):
            given = page.get(band) if isinstance(page.get(band), dict) else {}
            out[band] = {slot: " ".join(str(given.get(slot) or "").split())[:200] for slot in SLOTS}
        given = page.get("page_number") if isinstance(page.get("page_number"), dict) else {}
        out["page_number"] = {"place": given.get("place") if given.get("place") in ("none", "header", "footer") else "none",
                              "align": given.get("align") if given.get("align") in SLOTS else "center",
                              "format": given.get("format") if given.get("format") in ("n", "page", "of") else "n",
                              "start": int(number(given.get("start"), 0, 9999, 1))}
        out["first_page_different"] = page.get("first_page_different") is True
        return out

    def file(self, doc: str, relative: str) -> Path:
        """A file inside the document's folder (an embedded image), and nothing outside it."""
        folder = self.folder(doc).resolve()
        target = (folder / relative).resolve()
        if folder not in target.parents or not target.is_file():
            raise DocumentError("no such file in this document", 404)
        return target

    # -- the bibliography
    @_holding
    def cite(self, doc: str, citekey: str = "", work: str = "", doi: str = "") -> dict:
        """Make sure refs.json has an entry for a paper of the corpus (citekey), a work in scope (work) or any DOI,
        and return its key and label. The entry comes from a lookup by DOI."""
        folder = self.folder(doc)
        meta = self._readable(folder)
        refs = self._refs(folder)
        known: dict = {}
        if citekey:
            row = self._paper(citekey)
            if row is None:
                raise DocumentError(f"no paper {citekey} in the corpus", 404)
            known = {"title": row.get("title"), "author": _authors(row.get("authors") or ""), "issued": {"date-parts": [[row.get("year")]]},
                     "container-title": row.get("journal"), "DOI": row.get("doi"), "type": "article-journal"}
            doi, key = row.get("doi") or "", citekey
        elif work:
            w = self._work(work)
            if w is None:
                raise DocumentError(f"no work {work}", 404)
            if w.get("citekey") and self._paper(w["citekey"]) is not None:
                return self.cite(doc, citekey=w["citekey"])  # (a work with a name but no index entry is cited as a work)
            known = {"title": w["title"], "author": [{"literal": w["first_author"]}] if w.get("first_author") else [],
                     "issued": {"date-parts": [[w["year"]]]}, "container-title": w.get("venue") or "", "DOI": w.get("doi") or "",
                     "type": "article-journal"}
            doi, key = w.get("doi") or "", ""
        elif doi:
            doi, key = doi.strip().removeprefix("https://doi.org/").lower(), ""
        else:
            raise DocumentError("name a paper (citekey), a work or a DOI to cite")
        # a citekey cite matches only entries cited from this wiki: the same citekey in another wiki is another paper;
        # a DOI-only or work-only cite reads no passages, so the entry with its DOI is that paper whatever wiki it came from
        here = [r for r in refs if not key or self.wiki_of(r, meta) == self.wiki.name]
        existing = next((r for r in here if (key and (r.get("citekey") or r.get("id")) == key)
                         or (doi and (r.get("DOI") or "").lower() == doi.lower())), None)
        if existing is None:
            entry = (csl_by_doi(doi) if doi else None)
            if entry is None:
                if not known:
                    raise DocumentError(f"the DOI {doi} could not be looked up, so there is nothing to cite it by", 502)
                entry = {k: v for k, v in known.items() if v} | {"note": "incomplete: the lookup by DOI could not be made"}
            taken = {r.get("id") for r in refs}
            if key:  # a paper of this wiki's corpus: tagged with the wiki, and its id is its citekey unless another wiki's entry has it
                entry["id"] = self._free(key, taken)
                entry |= {"wiki": self.wiki.name, "citekey": key}
            else:
                entry["id"] = self._new_key(entry, taken)
            refs.append(entry)
            self._write(folder / "refs.json", json.dumps(refs, indent=1, ensure_ascii=False) + "\n")
            existing = entry
        return {"key": existing["id"], "label": label(existing), "title": existing.get("title", ""), "incomplete": bool(existing.get("note"))}

    @staticmethod
    def _new_key(entry: dict, taken: set) -> str:
        author = (entry.get("author") or [{}])[0]
        family = slugify(author.get("family") or author.get("literal", "").split()[-1] if author else "") or "anon"
        year = ((entry.get("issued") or {}).get("date-parts") or [[""]])[0][0] or "nd"
        words = [w for w in re.findall(r"[a-z]+", slugify(str(entry.get("title", ""))).replace("-", " ")) if len(w) > 3]
        return Documents._free(f"{family}-{year}-{words[0] if words else 'work'}", taken)

    @staticmethod
    def _free(base: str, taken: set) -> str:
        """`base`, or the first of base-2, base-3, ... that no entry has."""
        key, n = base, 1
        while key in taken:
            n += 1
            key = f"{base}-{n}"
        return key

    # -- figures
    @_holding
    def add_figure(self, doc: str, figure_id: str = "", name: str = "", data: bytes = b"", linked_file: str = "") -> dict:
        """Put an image in figures/: a figure of the corpus by its ID, a picture of a linked folder by its name
        ("Figures/fig2.png"; a TIFF or a PDF's first page becomes a PNG), or an uploaded file. The document keeps
        its own copy, so it stays whole without the folder."""
        folder = self.folder(doc)
        self._readable(folder)
        (folder / "figures").mkdir(exist_ok=True)
        if linked_file:
            source = self._linked(linked.resolve, self.folders(doc), linked_file)
            shown = self._linked(linked.picture, source, self.wiki.kb_dir / "linked-cache")
            name, data = f"{source.stem}{shown.suffix.lower()}", shown.read_bytes()
            clean = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or f"figure{shown.suffix.lower()}"
            target, n = folder / "figures" / clean, 1
            while target.exists() and target.read_bytes() != data:
                n += 1
                target = folder / "figures" / f"{Path(clean).stem}-{n}{Path(clean).suffix}"
            if not target.exists():
                target.write_bytes(data)
            return {"file": f"figures/{target.name}", "caption": "", "from": linked_file, "width": self._true_share(folder, target)}
        if figure_id:
            data, file_name, caption = self._figure(figure_id)
            # another wiki's figure of the same file name may be there already: it is used only when it is this one
            stem, suffix = Path(file_name).stem, Path(file_name).suffix
            target, n = folder / "figures" / file_name, 1
            while target.exists() and target.read_bytes() != data:
                n += 1
                target = folder / "figures" / f"{stem}-{n}{suffix}"
            if not target.exists():
                target.write_bytes(data)
            return {"file": f"figures/{target.name}", "caption": caption, "from": figure_id, "width": self._true_share(folder, target)}
        clean = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(name).name).strip("-.")
        if not clean or Path(clean).suffix.lower() not in IMAGE_EXT:
            raise DocumentError("an uploaded figure needs an image file name (.png, .jpg, .svg, .tif, .gif, .webp)")
        if not data:
            raise DocumentError("the uploaded file is empty")
        target, n = folder / "figures" / clean, 1
        while target.exists() and target.read_bytes() != data:
            n += 1
            target = folder / "figures" / f"{Path(clean).stem}-{n}{Path(clean).suffix}"
        target.write_bytes(data)
        return {"file": f"figures/{target.name}", "caption": "", "from": "upload", "width": self._true_share(folder, target)}

    def _true_share(self, folder: Path, picture: Path) -> int:
        """The share of the text width a new figure of this picture takes: its own size, within the page (figsize.py)."""
        page = self._meta(folder)["page"]
        width, height = PAPER[page["size"]] if page["orientation"] != "landscape" else PAPER[page["size"]][::-1]
        m = page["margins"]
        return figsize.true_share(picture, width - m["left"] - m["right"], height - m["top"] - m["bottom"])

    # -- checking the draft against the corpus
    def _own_source(self) -> dict | None:
        """This wiki's knowledge base as `check` reads it: {"wiki", "kb", "conn", "corpus", "cutoff"}. None when it has
        none on this computer (a lab server wiki's documents): its citations are then scored on its server."""
        conn = self.kb.conn()
        cutoff_row = conn.execute("SELECT value FROM meta WHERE key = 'novelty_cutoff'").fetchone()
        cutoff = float(cutoff_row[0]) if cutoff_row else 0.5
        corpus = {r[0] for r in conn.execute("SELECT citekey FROM papers")}
        return {"wiki": self.wiki, "kb": self.kb, "conn": conn, "corpus": corpus, "cutoff": cutoff}

    def _suggest_batch(self, items: list[dict]) -> list[dict | None]:
        """For each uncited sentence ({"sentence", "previous"}), the closest passage of this wiki when it reaches the
        cutoff, else None."""
        conn = self.kb.conn()
        cutoff = self._cutoff(conn)
        return [writerkb.suggest(self.wiki, self.kb, conn, i["sentence"], i["previous"], cutoff, score=coverage) for i in items]

    _lab_cutoffs: dict[str, float] = {}  # the last cutoff each lab server wiki's writer tools gave in this process

    def _writer_tool(self, alias: str, name: str, arguments: dict) -> dict:
        """One writer tool of a lab server wiki (writerkb.WriterTools), run on its server: its answer. A server that
        cannot be reached, or that refuses, raises DocumentError 502 before anything is written."""
        try:
            got = remote.call(remote.context_of(alias), name, arguments)
        except ValueError as exc:  # (disconnected since the citation was read)
            got = {"error": str(exc)}
        if isinstance(got, dict) and "error" in got:
            raise DocumentError(f"the lab server wiki {alias}: {got['error']}; editing and export still work", 502)
        if not isinstance(got, dict) or not isinstance(got.get("cutoff"), (int, float)) or isinstance(got.get("cutoff"), bool):
            raise DocumentError(f"the lab server wiki {alias}: its answer to {name} could not be read; editing and export still work", 502)
        Documents._lab_cutoffs[alias] = float(got["cutoff"])
        return got

    def check(self, doc: str, blocks: list | None = None, text: str = "") -> dict:
        """Each sentence of the draft against the corpus. A cited sentence is scored against the passage or the paper it
        cites; an uncited one gets the closest passage, as a suggestion. Scores are the reranker's relevance (0-1), and
        the cutoff is the calibrated one. This retrieves and scores; whether a passage supports a sentence is for the
        author to judge by reading it.

        A citation is read in the wiki it was cited from: this one, another wiki of this computer, or a lab server wiki
        (config.remotes()), whose citations are scored on its server (its writer_check tool, at most
        writerkb.MAX_SENTENCES sentences per call); one cited from a wiki this computer has neither way is flagged.

        `blocks` (ids from the outline) keeps the check to those blocks and the footnotes that stand in them; `text`
        (what the user selected) keeps it to the sentences the selection touches. With neither, the whole draft."""
        wanted = {str(b) for b in blocks if b} if isinstance(blocks, list) else set()
        chosen = _words(str(text or ""))
        host = False  # whether the block a footnote stands in is one of the wanted ones
        folder = self.folder(doc)
        root = self.tree(folder)
        own = self._own_source()
        meta = self._meta(folder)
        listed = {r.get("id"): r for r in self._refs(folder)}
        refs = set(listed)
        lab = config.remotes()

        # each cited paper is read in the wiki it was cited from: that wiki's knowledge base, reranker and cutoff
        opened: dict[str, dict | None] = {self.wiki.name: own}

        def source(name: str) -> dict | None:
            if name not in opened:
                wiki = self._other(name)
                if wiki is None:
                    opened[name] = None
                elif not wiki.db_path.is_file():  # a wiki whose knowledge base is not built yet has no papers
                    opened[name] = {"wiki": wiki, "kb": Kb(wiki), "conn": None, "corpus": set(), "cutoff": 0.5}
                else:
                    kb = Kb(wiki)
                    try:  # a knowledge base that cannot be read refuses the check: it is never taken for one with no papers
                        other = kb.conn()
                        try:
                            papers = {r[0] for r in other.execute("SELECT citekey FROM papers")}
                        except sqlite3.OperationalError as exc:
                            if not _no_table(exc):
                                raise
                            papers = set()  # a database with no tables yet: the build has not run
                        wcut = self._cutoff(other)
                    except sqlite3.Error as exc:
                        raise DocumentError(f"the knowledge base of wiki '{name}' could not be read ({exc}), so its "
                                            f"citations could not be checked", 503)
                    opened[name] = {"wiki": wiki, "kb": kb, "conn": other, "corpus": papers, "cutoff": wcut}
            return opened[name]

        out = []
        uncited: list[tuple[dict, dict]] = []  # (item, {"sentence", "previous"}) for this wiki's suggestions
        # per lab server wiki: the sentences sent to its writer_check, each with where its answers go: (item, the
        # indexes of its placeholders in item["citations"], the keys they cite)
        pending: dict[str, list[tuple[dict, dict, list[tuple[int, str]]]]] = {}
        for unit in richdoc.units(root):
            if unit["kind"] != "footnote":
                host = unit["id"] in wanted
            if wanted and not (host or unit["id"] in wanted):
                continue
            if unit["kind"] not in ("paragraph", "list item", "footnote") or unit["node"].attrs.get("data-style") in ("title", "subtitle", "caption"):
                continue
            block = " ".join(richdoc.inline_text(unit["node"]).split())  # citations read [@key#p7]
            previous = ""
            for raw in _sentences(GROUP.sub(lambda m: f" {m.group(0)}", block)):
                cited = [(m.group("key"), m.group("pid")) for m in CITATION.finditer(raw)]
                plain = re.sub(r"\s+([.,;:])", r"\1", " ".join(CITATION.sub("", GROUP.sub("", raw)).split()))
                if len(plain.split()) < 5 or (chosen and not _touches(plain, chosen)):
                    previous = plain
                    continue
                item: dict = {"sentence": plain, "citations": [], "flags": [], "suggestion": None}
                asked: dict[str, tuple[dict, dict, list[tuple[int, str]]]] = {}  # this sentence's request to each lab server wiki
                for key, pid in cited:
                    if key in listed:
                        name = self.wiki_of(listed[key], meta)
                        corpus_key = listed[key].get("citekey") or key
                    else:
                        name, corpus_key = self.wiki.name, key
                    src = own if name == self.wiki.name else source(name)
                    if src is None and name in lab:  # a lab server wiki: scored on its server, after the loop
                        if key not in refs:
                            item["flags"].append(f"{key}: not in this document's bibliography yet")
                        if name not in asked:
                            asked[name] = (item, {"sentence": plain, "previous": previous, "cited": [], "suggest": False}, [])
                        asked[name][1]["cited"].append({"citekey": corpus_key, "pid": pid or ""})
                        asked[name][2].append((len(item["citations"]), key))
                        item["citations"].append(None)  # (its placeholder)
                        continue
                    if src is None:
                        item["flags"].append(f"{key}: cited from wiki '{name}', which is not on this computer")
                        item["citations"].append({"key": key, "in_corpus": False, "in_bibliography": key in refs, "wiki": name, "cutoff": None})
                        continue
                    wiki, kb, wconn, wcutoff = src["wiki"], src["kb"], src["conn"], src["cutoff"]
                    entry: dict = {"key": key, "in_corpus": corpus_key in src["corpus"], "in_bibliography": key in refs,
                                   "wiki": name, "cutoff": wcutoff}
                    if key not in refs:
                        item["flags"].append(f"{key}: not in this document's bibliography yet")
                    if corpus_key in src["corpus"]:
                        scored = writerkb.score_cited(wiki, kb, wconn, corpus_key, pid or "", plain, previous, score=coverage)
                        item["flags"] += writerkb.flags_for(key, scored, wcutoff)
                        entry |= {k: v for k, v in scored.items() if k in ("pid", "relevance", "suggested")}
                    else:
                        entry["note"] = "not read in full text, so it cannot be checked here"
                    item["citations"].append(entry)
                if not cited:
                    if own is not None:
                        uncited.append((item, {"sentence": plain, "previous": previous}))
                    elif self.wiki.name in lab:  # this wiki's own suggestions come from its server, in the same batches
                        asked[self.wiki.name] = (item, {"sentence": plain, "previous": previous, "cited": [], "suggest": True}, [])
                for name, request in asked.items():
                    pending.setdefault(name, []).append(request)
                out.append(item)
                previous = plain
        if uncited:
            for (item, _), found in zip(uncited, self._suggest_batch([u for _, u in uncited])):
                item["suggestion"] = found
        for alias, requests in pending.items():
            for at in range(0, len(requests), writerkb.MAX_SENTENCES):
                batch = requests[at:at + writerkb.MAX_SENTENCES]
                got = self._writer_tool(alias, "writer_check", {"sentences": [r[1] for r in batch]})
                results, cutoff = got.get("results"), float(got["cutoff"])
                if not isinstance(results, list) or len(results) != len(batch) or not all(
                        isinstance(r, dict) and isinstance(r.get("citations"), list) and len(r["citations"]) == len(b[2])
                        and all(isinstance(c, dict) for c in r["citations"]) for r, b in zip(results, batch)):
                    raise DocumentError(f"the lab server wiki {alias}: its answer to writer_check could not be read; "
                                        f"editing and export still work", 502)
                for (item, request, places), result in zip(batch, results):
                    for (index, key), scored in zip(places, result["citations"]):
                        entry = {"key": key, "in_corpus": scored.get("in_corpus") is True, "in_bibliography": key in refs,
                                 "wiki": alias, "cutoff": cutoff}
                        if entry["in_corpus"]:
                            entry |= {k: v for k, v in scored.items() if k in ("pid", "relevance", "suggested")}
                            item["flags"] += writerkb.flags_for(key, scored, cutoff)
                        else:
                            entry["note"] = writerkb.NOT_READ
                        item["citations"][index] = entry
                    if request["suggest"]:
                        found = result.get("suggestion")
                        item["suggestion"] = found if isinstance(found, dict) else None
        return {"cutoff": self._cutoff_now(), "sentences": out, "scope": "selection" if wanted or chosen else "document",
                "summary": {"sentences": len(out), "cited": sum(bool(s["citations"]) for s in out),
                            "flagged": sum(bool(s["flags"]) for s in out), "could_cite": sum(s["suggestion"] is not None for s in out)}}

    # -- export
    def _style_file(self, style: str) -> Path | None:
        """The CSL style by name, fetched once from the Citation Style Language project's repository."""
        if not style:
            return None
        if not STYLE.match(style):
            raise DocumentError("a citation style is named like 'nature' or 'apa'")
        path = home() / "csl" / f"{style}.csl"
        if not path.is_file():
            url = f"https://raw.githubusercontent.com/citation-style-language/styles/master/{style}.csl"
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=20) as r:
                    data = r.read()
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise DocumentError(f"the citation style '{style}' could not be fetched ({exc}); check its name at citationstyles.org", 502)
            if b"<style" not in data[:2000]:
                raise DocumentError(f"'{style}' is not a citation style")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return path

    def export(self, doc: str, fmt: str = "docx", unless_open=None) -> dict:
        """Write exports/<doc>.docx (and .pdf through Word). Returns the file and notes about anything left out.

        The Word file is written whole or not at all: it is built in a temp file in exports/, then put in place with
        os.replace. On any failure the temp file is removed and the previous .docx stays as it was. unless_open, when
        given, is called with the final .docx path right before the swap; its exception (a file open in Word) stops
        the export the same way. The .docx's modification time is docxcopy.stamp (the newer of the draft's and
        document.json's) as read before the build, so a draft or settings change saved during the build is newer than
        the copy."""
        if fmt not in ("docx", "pdf"):
            raise DocumentError("export to docx or pdf")
        from . import get_pandoc

        get_pandoc.ensure()  # before any lock is taken: a download never holds the document's lock
        folder = self.folder(doc)
        (folder / "exports").mkdir(exist_ok=True)
        out = folder / "exports" / f"{doc}.docx"
        self.draft(folder)  # a missing draft fails here, as before
        drafted = docxcopy.stamp(folder)
        root = self.tree(folder)
        handle, name = tempfile.mkstemp(dir=folder / "exports", prefix=f".{doc}.", suffix=".docx")
        os.close(handle)
        tmp = Path(name)
        try:
            warnings = self._docx(doc, folder, root, tmp)
            os.utime(tmp, ns=(drafted, drafted))
            if unless_open is not None:
                unless_open(out)
            os.replace(tmp, out)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        docxcopy.record(folder, out, warnings)  # a Download's clean copy clears an automatic rebuild's warnings
        if fmt == "pdf":
            out = self._pdf_through_word(out)
        return {"file": str(out), "name": out.name, "warnings": warnings}

    def _docx(self, doc: str, folder: Path, root: richdoc.Node, out: Path, anchors: bool = False,
              corpus: set[str] | None = None) -> list[str]:
        """The document as a Word file: its own formatting (docxwrite.py), citations and reference list in the
        document's citation style, pictures embedded, equations as Word's own (one warning names those written as
        LaTeX instead). With `anchors`, each block carries a hidden bookmark. A key cited
        by hand that is in the corpus (`corpus`, else `_corpus()`) gets its refs.json entry first."""
        meta = self._meta(folder)
        groups = richdoc.citation_groups(root)
        corpus = self._corpus() if corpus is None else corpus
        have = {r.get("id") for r in self._refs(folder)}
        for key in sorted({k for g in groups for k, _ in g} - have):
            if key in corpus:  # cited by hand or by an agent, by citekey: add its entry
                self.cite(doc, citekey=key)
        shown, entries, notes = self._citations(folder, meta, groups)

        def embedded(src: str) -> Path | None:
            try:
                return self.file(doc, src)
            except DocumentError:
                return None

        def cite(index: int, parts: list) -> list:
            return shown[index] if index < len(shown) else ["(" + "; ".join(k for k, _ in parts) + ")"]

        # equations as Word's own (equations.py): each as it stands, and a numbered display equation as an in-line one
        # set as on its own line, which docxwrite puts between tab stops with its number
        asked: list[tuple[tuple[str, bool], str]] = []  # each equation as docxwrite asks for it, with its LaTeX as written
        numbered: list[tuple[str, bool]] = []
        for node in root.walk():
            if richdoc.is_math(node):
                asked.append(((node.attrs["data-math"], False), node.attrs["data-math"]))
            elif richdoc.is_display_math(node):
                latex = node.attrs["data-math-display"]
                key = (latex, True) if node.attrs.get("data-number") == "none" else ("\\displaystyle " + latex, False)
                if not key[1]:
                    numbered.append(key)
                asked.append((key, latex))
        pairs = richdoc.equations(root) + numbered
        found: dict[tuple[str, bool], str] = {}
        said: list[str] = []
        if pairs:
            exe = pandoc()
            omml = equations.to_omml(pairs, exe)
            found = {pair: xml for pair, xml in zip(pairs, omml) if xml is not None}
            missed = [latex for key, latex in asked if key not in found]
            if missed and exe is None:
                said.append(f"Pandoc was not found, so {len(missed)} equations are written as LaTeX (litwik get-pandoc installs it)")
            elif missed:
                named = "; ".join(latex[:60] for latex in missed[:10]) + (f" and {len(missed) - 10} more" if len(missed) > 10 else "")
                said.append(f"{len(missed)} equations could not be made Word equations and are written as LaTeX: {named}")
        return notes + docxwrite.write(out, root, meta["page"], meta["title"], cite=cite, bibliography=entries, files=embedded, anchors=anchors,
                                       math=lambda latex, display: found.get((latex, display))) + said

    def _citations(self, folder: Path, meta: dict, groups: list) -> tuple[list[list], list[richdoc.Node], list[str]]:
        """Each citation as it reads in the document's style (inline content), the reference list (one node per
        entry), and notes. Pandoc's citation processor formats them from refs.json, with any CSL style. Without
        Pandoc, citations read "(Author Year)" and the list is plain."""
        if not groups:
            return [], [], []
        with lock_for(folder):
            return self._citations_held(folder, meta, groups)

    def _citations_held(self, folder: Path, meta: dict, groups: list) -> tuple[list[list], list[richdoc.Node], list[str]]:
        listed = self._refs(folder)
        if any(r.get("type") in CSL_TYPE for r in listed):  # entries saved before types were put right
            for r in listed:
                r["type"] = CSL_TYPE.get(str(r.get("type", "")), r.get("type"))
            self._write(folder / "refs.json", json.dumps(listed, indent=1, ensure_ascii=False) + "\n")
        refs = {r.get("id"): r for r in listed}
        plain: list[list] = [["(" + "; ".join(label(refs[k]) if k in refs else f"{k}?" for k, _ in g) + ")"] for g in groups]
        cited = [refs[k] for k in dict.fromkeys(k for g in groups for k, _ in g) if k in refs]

        def simple(entry: dict) -> richdoc.Node:
            names = "; ".join(" ".join(x for x in (a.get("family") or a.get("literal") or "", a.get("given") or "") if x) for a in entry.get("author") or [])
            year = ((entry.get("issued") or {}).get("date-parts") or [[None]])[0][0]
            title = str(entry.get("title", "")).rstrip(".")
            tail = ". ".join(str(x) for x in (entry.get("container-title"), entry.get("DOI") and f"https://doi.org/{entry['DOI']}") if x)
            return richdoc.Node("p", {}, [f"{names} ({year}). {title}. {tail}".strip()])

        exe = pandoc()
        if exe is None:
            return plain, [simple(e) for e in sorted(cited, key=label)], [
                "Pandoc was not found and could not be downloaded, so citations are in a plain author-year form and the "
                "citation style was not applied (`litwik get-pandoc` installs it)"]
        source = "".join(richdoc.cite_markdown(g, passages=False) + "\n\n" for g in groups) + "::: {#refs}\n:::\n"
        cmd = [exe, "--from", "markdown", "--to", "html", "--wrap=none", "--citeproc", "--bibliography", str(folder / "refs.json"),
               "--metadata", "link-citations=false"]
        style = self._style_file(meta.get("style", ""))
        if style:
            cmd += ["--csl", str(style)]
        try:
            done = subprocess.run(cmd, input=source, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, cwd=str(folder),
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            return plain, [simple(e) for e in cited], [f"the citation processor did not run ({type(exc).__name__}); citations are in a plain form"]
        if done.returncode != 0:
            return plain, [simple(e) for e in cited], [f"the citation processor failed; citations are in a plain form: {done.stderr.strip()[:300]}"]
        tree = richdoc.parse(done.stdout)
        paragraphs = [c for c in tree.children if isinstance(c, richdoc.Node) and c.tag == "p"]
        shown: list[list] = []
        for i in range(len(groups)):
            if i >= len(paragraphs):
                shown.append(plain[i])
                continue
            span = next((n for n in paragraphs[i].walk() if n.tag == "span" and "citation" in n.attrs.get("class", "").split()), None)
            shown.append(list((span if span is not None else paragraphs[i]).children))
        entries = []
        for entry in (n for n in tree.walk() if n.tag == "div" and "csl-entry" in n.attrs.get("class", "").split()):
            blocks = [c for c in entry.children if isinstance(c, richdoc.Node) and c.tag == "div"]
            parts: list = []
            for child in entry.children if not blocks else blocks:
                if not blocks:
                    parts.append(child)
                elif "csl-left-margin" in child.attrs.get("class", "").split():
                    # a numbered style: the number, then a tab to the entry, which stands at the hanging indent
                    parts += [*_trimmed(child.children), richdoc.Node("tab")]
                else:
                    parts += [*_trimmed(child.children), " "]
            entries.append(richdoc.Node("p", {}, _trimmed(parts)))
        return shown, entries, [line.strip() for line in done.stderr.splitlines() if line.strip()]

    def citation_preview(self, doc: str, cites: list | None = None) -> dict:
        """How each citation reads in the document's citation style, and the reference list, as the export sets
        them: for the editor to show while the text is written. `cites` are the citations as they stand in the
        editor now (each a `data-cite` value, in the order of the text); without it, those of the saved draft. The
        answer names them again, so that the editor can tell which text it was made for."""
        folder = self.folder(doc)
        meta = self._meta(folder)
        if cites is None:
            values = [n.attrs["data-cite"] for n in self.tree(folder).walk() if richdoc.is_cite(n)]
        elif isinstance(cites, list) and len(cites) <= 5000 and all(isinstance(c, str) and len(c) <= 2000 for c in cites):
            values = list(cites)
        else:
            raise DocumentError("citations: a list of the citations as written, e.g. ['schneider-2014#p7; zhou-2014']")
        parsed = [richdoc.cite_parts(v) for v in values]
        groups = [g for g in parsed if g]
        have = {r.get("id") for r in self._refs(folder)}
        missing = {k for g in groups for k, _ in g} - have
        if missing:
            for key in sorted(missing & self._corpus()):  # cited by its citekey, by hand or by an agent: add its entry, as the export does
                self.cite(doc, citekey=key)
        refs = folder / "refs.json"
        exe = pandoc()  # in the key: a Pandoc installed since (an export downloads one) sets the citations again
        key = (str(folder), meta.get("style", ""), refs.stat().st_mtime_ns if refs.is_file() else 0, tuple(values), exe)
        cached = self._previews.get(key)
        if cached is None:
            shown, entries, notes = self._citations(folder, meta, groups)
            each = iter(shown)
            cached = {"citations": [_shown_html(next(each, [])) if g else "" for g in parsed],
                      "bibliography": [_shown_html(e.children) for e in entries], "notes": notes}
            if len(self._previews) >= 16:
                self._previews.pop(next(iter(self._previews)))
            self._previews[key] = cached
        return {"style": meta.get("style", ""), "cites": values, "title": "References", "processor": exe is not None} | cached

    # -- what could be cited for a claim
    def support(self, doc: str, claim: str, k: int = 8) -> dict:
        """Passages that could be cited for a claim, each with how well it fits: the reranker's relevance (0 to 1),
        read against the calibrated cutoff below which the corpus does not clearly cover a statement. Also works in
        scope that are close by abstract but not read in full text. This retrieves and scores; whether a passage
        supports the claim is the author's to judge by reading it."""
        claim = " ".join(str(claim).split())
        if len(claim.split()) < 3:
            raise DocumentError("select a claim of at least a few words")
        folder = self.folder(doc)
        conn = self.kb.conn()
        cutoff = self._cutoff(conn)
        listed = {r.get("id") for r in self._refs(folder)}
        passages = writerkb.support_passages(self.wiki, self.kb, conn, claim, k, listed, cutoff, score=coverage)
        works = [w for w in self.works.listing(q=claim[:600], limit=14)["items"] if not w.get("citekey")][:5]
        return {"claim": claim, "cutoff": cutoff, "passages": passages, "works": works}

    _cutoff = staticmethod(writerkb.cutoff_of)

    # -- versions of the draft
    def snapshot(self, folder: Path, why: str) -> str | None:
        """Keep a copy of the draft as it stands in history/, unless the newest copy is the same. Returns its name."""
        draft = folder / "draft.html"
        if not draft.is_file():
            return None
        kept = folder / "history"
        kept.mkdir(exist_ok=True)
        existing = sorted(kept.glob("*.html"))
        text = draft.read_text(encoding="utf-8")
        if existing and existing[-1].read_text(encoding="utf-8") == text:
            return None
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{re.sub(r'[^a-z0-9]+', '-', why.lower()).strip('-') or 'copy'}.html"
        self._write(kept / name, text)
        for old in existing[:max(0, len(existing) + 1 - HISTORY_KEEP)]:
            old.unlink(missing_ok=True)
        return name

    def history(self, doc: str) -> list[dict]:
        """The kept versions of a draft, newest first: when each was kept, why, and how long it was."""
        folder = self.folder(doc)
        out = []
        for path in sorted((folder / "history").glob("*.html"), reverse=True) if (folder / "history").is_dir() else []:
            m = re.match(r"(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)-(.*)$", path.stem)
            if m:
                words = len(re.findall(r"\w+", richdoc.plain_text(richdoc.parse(path.read_text(encoding="utf-8")))))
                out.append({"name": path.name, "at": f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}:{m.group(5)}",
                            "why": {"auto": "while you wrote", "agent": "before an agent's change", "review": "before a review change",
                                    "restore": "before going back to an earlier version", "edit": "before a change through the edit tools"}.get(m.group(7), m.group(7).replace("-", " ")), "words": words})
        return out

    @_holding
    def restore(self, doc: str, name: str) -> dict:
        """Make a kept version the draft again. The draft as it stood is kept first, so this can be undone."""
        folder = self.folder(doc)
        if not re.fullmatch(r"\d{8}-\d{6}-[a-z0-9-]+\.html", name) or not (folder / "history" / name).is_file():
            raise DocumentError("no such kept version of this document", 404)
        self._readable(folder)
        self.snapshot(folder, "restore")
        self._write(self.draft(folder), (folder / "history" / name).read_text(encoding="utf-8"))
        return self.get(doc)

    # -- the draft as an agent reads and changes it
    @_holding
    def outline(self, doc: str) -> dict:
        """The draft block by block, each with the id that operations of `edit` name: {id, kind, text}. Text is
        Markdown with citations written [@key#p7]. A footnote is shown twice: where its number stands in its block,
        as ^[the note's text], and after that block as an entry of its own ("footnote 3", with its id). An entry
        inside a text box carries "box": the box's id."""
        folder = self.folder(doc)
        self._readable(folder)
        root = self.tree(folder)
        if richdoc.ensure_ids(root):
            self._write(self.draft(folder), richdoc.serialize(root))
        blocks, notes, numbered = [], 0, 0
        for u in richdoc.units(root):
            notes += u["kind"] == "footnote"
            kind = f"heading {u['level']}" if u["kind"] == "heading" else f"footnote {notes}" if u["kind"] == "footnote" else u["kind"]
            if u["kind"] == "equation":
                numbered += u["node"].attrs.get("data-number") != "none"
                kind = "equation, unnumbered" if u["node"].attrs.get("data-number") == "none" else f"equation ({numbered})"
            blocks.append({"id": u["id"], "kind": kind, "text": richdoc.flat_text(u["node"], marks=True, note=richdoc.note_markdown)})
            if u["box"]:  # a paragraph or equation inside a text box names the box
                blocks[-1]["box"] = u["box"]
        figures = sorted(p.name for p in (folder / "figures").glob("*") if p.suffix.lower() in IMAGE_EXT) if (folder / "figures").is_dir() else []
        out = {"document": doc, "title": self._meta(folder)["title"], "blocks": blocks, "figure_files": [f"figures/{n}" for n in figures]}
        names = [f["name"] for f in self.folders(doc)]
        if names:  # the user's own working files for this document: list_linked_files shows what is in them
            out["linked_folders"] = names
        return out

    def _content(self, markdown: str) -> list:
        """Markdown from an agent as blocks of the document (citations [@key#p7] become citations, $...$ and $$...$$
        equations). Equations need Pandoc: without it, or when its run fails, Markdown holding one is refused rather
        than kept as text."""
        exe, math = pandoc(), bool(MATH.search(str(markdown)))
        if exe is None and math:
            raise DocumentError("equations need Pandoc, which was not found: litwik get-pandoc installs it")
        try:
            converted = richdoc.from_markdown(str(markdown), exe, strict=math)
        except RuntimeError as exc:
            raise DocumentError(f"equations need Pandoc, and its run failed: {exc}") from exc
        nodes = [n for n in richdoc.parse(converted).children if isinstance(n, richdoc.Node)]
        if not nodes:
            raise DocumentError("that operation has no content")

        def boxes(node: richdoc.Node) -> bool:
            return richdoc.is_text_box(node) or any(isinstance(c, richdoc.Node) and boxes(c) for c in node.children)

        if any(boxes(n) for n in nodes):  # a raw box div in Markdown could land inside a list or another box
            raise DocumentError("make a text box with the box operation, not with HTML in Markdown")
        return nodes

    def describe_edit(self, doc: str, operations: list) -> str:
        """What a set of operations would do, in words, for the person asked to allow it."""
        try:
            listed = self.outline(doc)["blocks"]
        except DocumentError:
            listed = []
        where = {b["id"]: b["text"] for b in listed}
        notes = {b["id"] for b in listed if b["kind"].startswith("footnote")}

        def at(block: str) -> str:
            if block in ("start", "end"):
                return f"at the {block} of the document"
            text = where.get(block, "")
            what = "footnote" if block in notes else "paragraph"
            return f'the {what} "{text[:60]}{"..." if len(text) > 60 else ""}"' if text else f"block {block}"

        lines = []
        for op in operations if isinstance(operations, list) else []:
            kind, text = str(op.get("op", "")), " ".join(str(op.get("markdown") or op.get("caption") or op.get("citation") or "").split())
            shown = f': "{text[:160]}{"..." if len(text) > 160 else ""}"' if text else ""
            if kind == "insert":
                lines.append(f"Insert after {at(str(op.get('after', 'end')))}{shown}" if op.get("after") not in ("start", "end", None) else
                             f"Insert {at(str(op.get('after') or 'end'))}{shown}")
            elif kind == "replace":
                lines.append(f"Rewrite {at(str(op.get('block', '')))} as{shown}")
            elif kind == "delete":
                lines.append(f"Delete {at(str(op.get('block', '')))}")
            elif kind == "cite":
                lines.append(f"Add the citation {text} to {at(str(op.get('block', '')))}")
            elif kind == "footnote":
                lines.append(f"Add a footnote to {at(str(op.get('block', '')))}{shown}")
            elif kind == "figure":
                lines.append(f"Insert the figure {op.get('figure') or op.get('linked') or op.get('file')}{shown}")
            elif kind == "box" and op.get("blocks") is not None:
                count = len(op["blocks"]) if isinstance(op["blocks"], list) else 0
                lines.append(f"Put {count} block{'s' if count != 1 else ''} in a text box")
            elif kind == "box" and op.get("box") is not None:
                lines.append("Change a text box")
            elif kind == "box":
                after = str(op.get("after") or "end")
                lines.append(f"Add a text box {at(after)}{shown}" if after in ("start", "end") else f"Add a text box after {at(after)}{shown}")
            elif kind == "unbox":
                lines.append("Remove a text box, keeping its text")
            else:
                lines.append(f"(an operation litwik does not know: {kind})")
        return "\n".join(lines) or "No change."

    @_holding
    def edit(self, doc: str, operations: list, by: str = "agent") -> dict:
        """Change the draft block by block. Each operation is one of:

          {"op": "insert",  "after": block id | "start" | "end", "markdown": "..."}   new paragraphs, headings, lists, tables
          {"op": "replace", "block": id, "markdown": "..."}                            rewrite one block (it keeps its formatting)
          {"op": "delete",  "block": id}
          {"op": "cite",    "block": id, "after": "words of the block", "citation": "[@key#p7; @other]"}
          {"op": "footnote", "block": id, "after": "words of the block", "markdown": "the note's text"}
          {"op": "figure",  "after": id | "start" | "end", "figure": "citekey#fig2" or "file": "figures/x.png" or
                            "linked": "Folder/path/x.png", "caption": "...", "width": 60, "caption_width": 100, "wrap": "none" | "left" | "right" | "both"}
          {"op": "box",     "after": id | "start" | "end", "markdown": "...", "width": 50, "align": "center", "wrap": "none", "border": true}
                            a new text box there holding the Markdown's paragraphs and equations (empty: one empty paragraph)
          {"op": "box",     "blocks": [id, ...], ...settings}    consecutive top-level paragraphs or equations into a new box, ids kept
          {"op": "box",     "box": id, ...settings}              change only the settings named of that box
          {"op": "unbox",   "box": id}                           the box's paragraphs and equations stand where it stood, ids kept

        A text box holds paragraphs and display equations only and stands at the top level. Its settings are optional:
        "width" a whole percent of the text width (10-100, default 50), "align" "left" | "center" | "right" (default
        center), "wrap" "none" | "left" | "right" | "both" (default none; a wrapped box is not aligned), "border" true |
        false (default true). A box op names one of after, blocks or box. The outline gives each paragraph or equation
        inside a box "box": the box's id; "insert" after one of them puts paragraphs and equations into the box, other
        blocks after it; "delete" with a box's id removes the box and what it holds; "replace", "cite" and "footnote"
        name a paragraph or equation inside the box, not the box.

        Markdown is plain: **bold**, *italic*, # headings, - lists, pipe tables, citations as [@key#p7], and a
        footnote where its number stands as ^[the note's text]. Equations are written in LaTeX, $...$ in a sentence
        and $$...$$ on a line of their own (numbered); the outline shows them the same way. A footnote has an id of its own in the outline:
        "replace" with that id rewrites the note, "delete" takes it out, "cite" adds a citation inside it. A block
        rewritten without its ^[...] loses that note. All the operations are applied or none is: a bad one stops the
        call and the draft is left as it was. The draft as it stood is kept in the document's history first. Cited
        papers of the corpus join the reference list."""
        if not isinstance(operations, list) or not operations:
            raise DocumentError("give a list of operations")
        if len(operations) > 40:
            raise DocumentError("at most 40 operations in one call")
        folder = self.folder(doc)
        meta = self._readable(folder)
        draft = self.draft(folder)
        root = richdoc.parse(draft.read_text(encoding="utf-8"))
        richdoc.ensure_ids(root)
        def counts() -> collections.Counter:
            return collections.Counter(k for g in richdoc.citation_groups(root) for k, _ in g)

        applied, inserted = [], set()
        for n, op in enumerate(operations, 1):
            before = counts()
            try:
                applied.append(self._edit_one(doc, root, dict(op)))
            except DocumentError as exc:
                raise DocumentError(f"operation {n}: {exc}; nothing was changed", exc.status)
            inserted |= set(counts() - before)  # each operation's own new citations: a delete in one cannot hide an insert in another
            inserted |= _written_keys(op)  # and every key its new text cites: a replace that keeps a key's count still writes it
        self._refuse_clash(doc, folder, meta, inserted)
        self.snapshot(folder, by)
        richdoc.ensure_ids(root)
        self._write(draft, richdoc.serialize(root))
        have = {r.get("id") for r in self._refs(folder)}
        new = sorted({k for g in richdoc.citation_groups(root) for k, _ in g} - have)
        corpus = self._corpus() if new else set()  # an edit that cites nothing new needs no corpus (nor a lab server)
        for key in new:
            if key in corpus:
                with contextlib.suppress(DocumentError):
                    self.cite(doc, citekey=key)
        return {"document": doc, "applied": applied, "stamp": self._stamp(draft)}

    def _refuse_clash(self, doc: str, folder: Path, meta: dict, inserted) -> None:
        """An inserted [@key] that the document's refs.json gives to another wiki, while this wiki's corpus has a paper
        of that citekey with another DOI, is refused: the agent means this wiki's paper, the document names the other."""
        listed = {r.get("id"): r for r in self._refs(folder)}
        clashing = [k for k in sorted(inserted) if k in listed and self.wiki_of(listed[k], meta) != self.wiki.name]
        if not clashing:
            return
        try:  # a knowledge base that cannot be read refuses the edit: the guard is never skipped
            rows = {key: self._paper(key) for key in clashing}
        except sqlite3.Error as exc:
            raise DocumentError(f"the knowledge base of wiki '{self.wiki.name}' could not be read ({exc}), so the citations "
                                f"{', '.join(clashing)} could not be checked; nothing was changed", 503)
        for key, row in rows.items():
            if row is not None and (row.get("doi") or "").lower() != (listed[key].get("DOI") or "").lower():
                other = self.wiki_of(listed[key], meta)
                # agents have no cite tool: the refusal adds this wiki's entry itself and names its key, so a retry works
                mine = self.cite(doc, citekey=key)["key"]
                raise DocumentError(f"{key} in this document is a paper of wiki '{other}'; this wiki's {key} is "
                                    f"[@{mine}] in this document: cite it by that key", 409)

    def _edit_one(self, doc: str, root: richdoc.Node, op: dict) -> str:
        kind = str(op.get("op", ""))

        def path(block) -> list:
            found = richdoc.path_to(root, str(block or ""))
            if found is None:
                raise DocumentError(f"there is no block '{block}' (read the outline again: ids change when a block is replaced by several)", 404)
            return found

        def place(after, nodes: list) -> None:
            after = str(after or "end")
            if after == "start":
                root.children[0:0] = nodes
            elif after == "end":
                root.children.extend(nodes)
            else:
                found = path(after)
                if len(nodes) == 1 and nodes[0].tag == "p" and found[-2].tag == "li":
                    richdoc.insert_after(found, nodes[0])  # one paragraph after a list item: the next item
                elif len(found) > 2 and richdoc.is_text_box(found[1]) and all(boxable(n) for n in nodes):
                    box = found[1]  # paragraphs and equations after a block inside a box: into the box, right after it
                    at = box.children.index(found[2]) + 1
                    box.children[at:at] = nodes
                else:
                    top = found[1]  # after the whole list, table or figure the block is in
                    at = root.children.index(top) + 1
                    root.children[at:at] = nodes

        def boxable(node) -> bool:
            """What a text box can hold: a paragraph or a display equation."""
            return isinstance(node, richdoc.Node) and (node.tag == "p" or richdoc.is_display_math(node))

        def in_box(found: list) -> bool:
            """Whether the block at the end of `found` is a paragraph or equation inside a text box."""
            return len(found) > 2 and richdoc.is_text_box(found[1])

        def a_box(block) -> list:
            found = path(block)
            if not richdoc.is_text_box(found[-1]):
                raise DocumentError(NOT_A_BOX)
            return found

        def settings(box: richdoc.Node) -> None:
            """Set the box settings the operation names, and only those: all are checked before any is set."""
            width, align, wrap, border = op.get("width"), op.get("align"), op.get("wrap"), op.get("border")
            if ("width" in op and (isinstance(width, bool) or not isinstance(width, int))) or ("align" in op and align not in ("left", "center", "right")) \
                    or ("wrap" in op and wrap not in ("none", "left", "right", "both")) or ("border" in op and not isinstance(border, bool)):
                raise DocumentError(BOX_SETTINGS)
            if "width" in op:
                box.attrs["data-width"] = str(min(100, max(10, width)))
            if "align" in op:
                box.attrs.pop("data-align", None)
                if align != "center":
                    box.attrs["data-align"] = align
            if "wrap" in op:
                box.attrs.pop("data-wrap", None)
                if wrap != "none":
                    box.attrs["data-wrap"] = wrap
            if "border" in op:
                box.attrs.pop("data-border", None)
                if not border:
                    box.attrs["data-border"] = "none"
            if box.attrs.get("data-wrap") in ("left", "right", "both"):  # a wrapped box is not aligned (the Word export
                # ignores align when wrapped); an unknown wrap value is no wrap, so it keeps the align
                box.attrs.pop("data-align", None)

        def note_text(markdown) -> list:
            """One paragraph of Markdown as the inline content of a footnote."""
            nodes = self._content(markdown)
            if len(nodes) != 1 or nodes[0].tag not in richdoc.TEXT_BLOCKS:
                raise DocumentError("a footnote is one paragraph of text")
            if any(richdoc.is_note(n) for n in nodes[0].walk()):
                raise DocumentError("a footnote cannot hold another footnote")
            return nodes[0].children

        def holder(found: list) -> richdoc.Node:
            """The element of a block that holds its words; a table has none of its own."""
            if found[-1].tag == "table":
                raise DocumentError("name the paragraph of a cell, not the table")
            return richdoc.text_holder(found[-1])

        if kind == "insert":
            nodes = self._content(op.get("markdown", ""))
            place(op.get("after"), nodes)
            return f"inserted {len(nodes)} block{'s' if len(nodes) != 1 else ''}"
        if kind == "box":
            named = [k for k in ("after", "blocks", "box") if k in op]  # by presence: a null selector still counts
            if len(named) != 1:
                raise DocumentError("a box op names one of after, blocks or box")
            if named == ["box"]:
                settings(a_box(op["box"])[-1])
                return "changed the text box"
            box = richdoc.Node("div", {"data-text-box": "true", "data-id": richdoc.new_id(), "data-width": "50"})
            settings(box)
            if named == ["after"]:
                markdown = str(op.get("markdown") or "")
                nodes = self._content(markdown) if markdown.strip() else [richdoc.Node("p", {"data-id": richdoc.new_id()})]
                if not all(boxable(n) for n in nodes):
                    raise DocumentError(BOX_CONTENT)
                box.children = nodes
                place(op.get("after"), [box])
                return f"added a text box holding {len(nodes)} block{'s' if len(nodes) != 1 else ''}"
            ids = op["blocks"]
            if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
                raise DocumentError(BOX_BLOCKS)
            founds = [path(i) for i in ids]
            tops = [c for c in root.children if isinstance(c, richdoc.Node)]
            if any(len(f) != 2 for f in founds):
                raise DocumentError(BOX_BLOCKS)
            at = [next(n for n, c in enumerate(tops) if c is f[-1]) for f in founds]
            if at != list(range(at[0], at[0] + len(at))):
                raise DocumentError(BOX_BLOCKS)
            if not all(boxable(f[-1]) for f in founds):
                raise DocumentError(BOX_CONTENT)
            box.children = [f[-1] for f in founds]
            start = root.children.index(box.children[0])
            for node in box.children:
                root.children.remove(node)
            root.children.insert(start, box)
            return f"put {len(ids)} block{'s' if len(ids) != 1 else ''} in a text box"
        if kind == "unbox":
            found = a_box(op.get("box"))
            box, parent = found[-1], found[-2]
            at = parent.children.index(box)
            parent.children[at:at + 1] = list(box.children)  # every child, text too, in order
            return "removed the text box, keeping its text"
        if kind == "footnote":
            found = path(op.get("block"))
            if richdoc.is_text_box(found[-1]):
                raise DocumentError(BOX_INSIDE)
            if richdoc.is_display_math(found[-1]):
                raise DocumentError(EQUATION_BLOCK)
            if any(richdoc.is_note(n) for n in found):
                raise DocumentError("a footnote cannot hold another footnote")
            note = richdoc.Node("span", {"data-footnote": "true", "data-id": richdoc.new_id()}, note_text(op.get("markdown", "")))
            if not richdoc.insert_inline(holder(found), str(op.get("after", "")), note):
                raise DocumentError(f"the words \"{str(op.get('after', ''))[:60]}\" are not in that block")
            return "added the footnote"
        if kind == "replace":
            found = path(op.get("block"))
            if richdoc.is_text_box(found[-1]):
                raise DocumentError(BOX_INSIDE)
            if richdoc.is_note(found[-1]):
                found[-1].children = note_text(op.get("markdown", ""))  # same note, same id and place, new words
                return "rewrote the footnote"
            nodes = self._content(op.get("markdown", ""))
            if in_box(found) and not all(boxable(n) for n in nodes):
                raise DocumentError(BOX_CONTENT)
            block = found[-1]
            if len(nodes) == 1 and richdoc.is_display_math(nodes[0]) and richdoc.is_display_math(block):
                block.attrs["data-math-display"] = nodes[0].attrs["data-math-display"]  # same equation block: id and numbering kept
                return "rewrote the equation"
            if len(nodes) == 1 and nodes[0].tag in richdoc.TEXT_BLOCKS and block.tag in (*richdoc.TEXT_BLOCKS, "figure"):
                richdoc.text_holder(block).children = nodes[0].children  # same block, same id and formatting, new words
                if block.tag != "figure" and nodes[0].tag.startswith("h") and block.tag != nodes[0].tag and found[-2].tag not in ("li", "td", "th"):
                    block.tag = nodes[0].tag
                return "rewrote the block"
            parent = found[-2]
            at = parent.children.index(block)
            parent.children[at:at + 1] = nodes
            return f"replaced the block with {len(nodes)} blocks"
        if kind == "delete":
            found = path(op.get("block"))
            richdoc.remove(found)
            return "deleted the footnote" if richdoc.is_note(found[-1]) else "deleted the text box" if richdoc.is_text_box(found[-1]) else "deleted the block"
        if kind == "cite":
            found = path(op.get("block"))
            if richdoc.is_text_box(found[-1]):
                raise DocumentError(BOX_INSIDE)
            if richdoc.is_display_math(found[-1]):
                raise DocumentError(EQUATION_BLOCK)
            parts = [(m.group("key"), m.group("pid")) for m in CITATION.finditer(str(op.get("citation", "")))]
            if not parts:
                raise DocumentError("a citation is written [@citekey] or [@citekey#p12]")
            node = richdoc.Node("span", {"data-cite": ";".join(f"{k}#{p}" if p else k for k, p in parts)})
            if not richdoc.insert_inline(holder(found), str(op.get("after", "")), node):
                raise DocumentError(f"the words \"{str(op.get('after', ''))[:60]}\" are not in that block")
            return "added the citation"
        if kind == "figure":
            if op.get("figure"):
                added = self.add_figure(doc, figure_id=str(op["figure"]))
            elif op.get("linked"):
                added = self.add_figure(doc, linked_file=str(op["linked"]))
            else:
                src = str(op.get("file", ""))
                added = {"file": src, "caption": "", "width": self._true_share(self.folder(doc), self.file(doc, src))}
            caption = self._content(str(op.get("caption") or added["caption"] or "Figure."))[0].children
            # a width the operation gives, else the picture's own size within the page
            attrs = {"data-id": richdoc.new_id(), "data-width": str(int(min(100, max(10, float(op.get("width") or added.get("width") or 100)))))}
            if op.get("caption_width"):  # the caption's own width; without it, as wide as the picture
                attrs["data-caption-width"] = str(int(min(100, max(10, float(op["caption_width"])))))
            if op.get("wrap") in ("left", "right", "both"):  # both: text on both sides, which Word lays out
                attrs["data-wrap"] = str(op["wrap"])
            place(op.get("after"), [richdoc.Node("figure", attrs, [richdoc.Node("img", {"src": added["file"]}), richdoc.Node("figcaption", {}, caption)])])
            return f"inserted {added['file']}"
        raise DocumentError(f"'{kind}' is not an operation: use insert, replace, delete, cite, footnote, figure, box or unbox")

    # -- rounds of review in Word
    def _round(self, doc: str, n: int) -> tuple[Path, dict]:
        folder = self.folder(doc) / "reviews" / f"round-{int(n)}"
        try:
            return folder, json.loads((folder / "round.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise DocumentError(f"no review round {n} for this document", 404)

    def _save_round(self, folder: Path, data: dict) -> None:
        self._write(folder / "round.json", json.dumps(data, indent=1, ensure_ascii=False) + "\n")

    def rounds(self, doc: str) -> list[dict]:
        out = []
        for folder in sorted((self.folder(doc) / "reviews").glob("round-*"), key=lambda p: int(p.name.split("-")[1])) \
                if (self.folder(doc) / "reviews").is_dir() else []:
            with contextlib.suppress(OSError, ValueError):
                data = json.loads((folder / "round.json").read_text(encoding="utf-8"))
                back = [{"name": r["name"], "received": r["received"], "items": len(r["items"]), "open": self._open(r)} for r in data["returned"]]
                out.append({"n": data["n"], "sent": data["sent"], "note": data["note"], "file": data["file"], "tracked": data["tracked"],
                            "returned": back, "open": sum(r["open"] for r in back), "shared": data.get("shared", {}).get("file", "")})
        return out

    @staticmethod
    def _open(returned: dict) -> int:
        """Items still waiting: not decided, or accepted with all or part of the change left to apply by hand."""
        return sum(1 for i in returned["items"] if returned["decisions"].get(i["id"], {}).get("outcome", "by hand") in ("by hand", "in part"))

    @_holding
    def send(self, doc: str, note: str = "", tracked: bool = False) -> dict:
        """Start a round: write the .docx to send, with a hidden bookmark on every block, and keep what was sent.
        With `tracked`, the file shows the changes since the previous round as tracked changes (made by Word's own
        Compare), so co-authors see what is new. The file sent is also written once to share/<doc>-round-N.docx, the
        copy a co-author edits in place (check_shared takes it back in); litwik never rewrites or deletes it."""
        folder = self.folder(doc)
        self._readable(folder)
        previous = self.rounds(doc)
        n = (previous[-1]["n"] + 1) if previous else 1
        share = folder / "share" / f"{doc}-round-{n}.docx"
        if share.exists() or share.is_symlink():  # checked before anything is written (draft() may write the draft)
            raise DocumentError(f"share/{share.name} is already there; move it away and send again", 409)
        draft = self.draft(folder)
        root = richdoc.parse(draft.read_text(encoding="utf-8"))
        if richdoc.ensure_ids(root):  # every block needs its id before it goes out
            self._write(draft, richdoc.serialize(root))
        if tracked and not previous:
            raise DocumentError("there is no earlier round to show changes against")
        here = folder / "reviews" / f"round-{n}"
        here.mkdir(parents=True)
        self._write(here / "sent.html", richdoc.serialize(root))
        warnings = self._docx(doc, folder, root, here / "sent.docx", anchors=True)
        file = "sent.docx"
        if tracked:
            self._compare(folder / "reviews" / f"round-{previous[-1]['n']}" / "sent.docx", here / "sent.docx", here / "tracked.docx")
            file = "tracked.docx"
        share.parent.mkdir(exist_ok=True)
        data = (here / file).read_bytes()
        handle, name = tempfile.mkstemp(dir=share.parent, prefix="." + share.name + ".", suffix=".tmp")
        tmp = Path(name)
        try:
            with os.fdopen(handle, "wb") as f:
                f.write(data)
            os.link(tmp, share)  # never os.replace: a link refuses a name taken meanwhile, so no file is overwritten
        except FileExistsError:
            shutil.rmtree(here)
            raise DocumentError(f"share/{share.name} is already there; move it away and send again", 409) from None
        finally:
            tmp.unlink(missing_ok=True)
        sha = hashlib.sha256(data).hexdigest()
        units = [{"id": u["id"], "kind": u["kind"]} for u in richdoc.units(root) if u["id"]]
        data = {"n": n, "sent": time.strftime("%Y-%m-%d %H:%M"), "note": note, "file": file, "tracked": tracked, "units": units,
                "returned": [], "warnings": warnings, "shared": {"file": f"share/{share.name}", "sent": sha, "taken": []}}
        self._save_round(here, data)
        return {"n": n, "file": f"reviews/round-{n}/{file}", "path": str(here / file), "units": len(units), "warnings": warnings,
                "shared": f"share/{share.name}"}

    @staticmethod
    def _word(script: str, values: dict[str, str], timeout: int = 240) -> str:
        """Run a PowerShell script that drives Microsoft Word; returns "" or what went wrong. The values reach the
        script as environment variables ($env:LW_OLD, ...), so a path or a name with spaces, quotes or brackets is
        never read as PowerShell."""
        shell = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        # Quit([ref]0) leaves without saving. A plain Quit() after a step failed with a changed document open leaves a
        # hidden Word running, holding the file; Quit(0) is refused by Windows PowerShell 5 (seen 2026-11-21).
        script = ("$ErrorActionPreference = 'Stop'; $word = New-Object -ComObject Word.Application; $word.Visible = $false; "
                  f"$word.DisplayAlerts = 0; try {{ {script} }} finally {{ $word.Quit([ref]0) }}")
        try:
            done = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, timeout=timeout,
                                  env=os.environ | {f"LW_{k.upper()}": str(v) for k, v in values.items()},
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            return type(exc).__name__
        return "" if done.returncode == 0 else re.sub(r"\x1b\[[0-9;]*m", "", (done.stderr or done.stdout).strip())[:400] or "PowerShell failed"

    @staticmethod
    def _compare(old: Path, new: Path, out: Path) -> None:
        """Word's own comparison of two files, saved as a document with tracked changes."""
        if os.name != "nt":
            raise DocumentError("showing changes as tracked changes goes through Microsoft Word, which this system does not have", 501)
        out.unlink(missing_ok=True)
        # CompareDocuments(original, revised, destination: new document = 2, granularity: word level = 1, formatting off,
        #                  then case, whitespace, tables, headers, footnotes, textboxes, fields, comments on, moves on, author)
        wrong = Documents._word("$a = $word.Documents.Open($env:LW_OLD, $false, $true); $b = $word.Documents.Open($env:LW_NEW, $false, $true); "
                                "$c = $word.CompareDocuments($a, $b, 2, 1, $false, $true, $true, $true, $true, $true, $true, $true, $true, $true, "
                                "$env:LW_AUTHOR, $true); $c.SaveAs2($env:LW_OUT, 16); $c.Close($false); $a.Close($false); $b.Close($false)",
                                {"old": old, "new": new, "out": out, "author": REVISION_AUTHOR})
        if wrong or not out.is_file():
            raise DocumentError(f"Word did not produce the comparison: {wrong or 'no file was written'}", 500)

    @_holding
    def receive(self, doc: str, n: int, name: str, data: bytes, shared: str = "") -> dict:
        """Read a reviewed copy that came back: its single edits, added and removed paragraphs, comments. Text at the
        end of a paragraph that only repeats the paragraph's own ending is left out, and listed in "repeats".
        With n = 0 the copy is filed under the round whose text it starts from (the latest, when they are equal).
        `shared` is the sha256 of a share-file snapshot (check_shared): it is stamped as taken in that round."""
        if not data[:2] == b"PK":
            raise DocumentError("that is not a .docx file")
        self._readable(self.folder(doc))
        rounds = [self._round(doc, n)] if n else [self._round(doc, r["n"]) for r in self.rounds(doc)]
        if not rounds:
            raise DocumentError("nothing has been sent for review from this document yet", 404)
        incoming = self.folder(doc) / "reviews" / "_incoming.docx"
        incoming.write_bytes(data)
        try:
            fits = []
            for here, state in rounds:
                sent = review.read(here / "sent.docx")
                # in a round sent as tracked changes, our own revision marks are not the reviewer's: they are the text sent
                back = review.read(incoming, accept={REVISION_AUTHOR} if state["tracked"] else frozenset())
                was = {p["anchor"]: " ".join(p["original"].split()) for p in sent if p["anchor"]}
                same = sum(1 for p in back if p["anchor"] and was.get(p["anchor"]) == " ".join(p["original"].split()))
                fits.append((same / max(len(was), 1), state["n"], here, state, sent, back))
        except Exception as exc:  # noqa: BLE001 - a file Word wrote oddly should not take the service down
            incoming.unlink(missing_ok=True)
            raise DocumentError(f"the file could not be read as a Word document ({type(exc).__name__}: {exc})")
        _, n, here, state, sent, back = max(fits, key=lambda f: (f[0], f[1]))
        saved = here / f"returned-{len(state['returned']) + 1}.docx"
        incoming.replace(saved)
        items = review.review(sent, back, state["units"])
        self._read_equations(here, items)
        where = {p["anchor"]: " ".join(p["original"].split()) for p in sent if p["anchor"]}
        for item in items:
            if item["kind"] == "edit":
                runs = [{"op": "del", "text": item.pop("old")}, {"op": "ins", "text": item.pop("new")}]
                item["diff"] = [run for run in runs if run["text"]]
            item["where"] = where.get(item.get("unit") or item.get("after") or "", "")[:160]  # the paragraph it is at
        state["returned"].append({"file": saved.name, "name": Path(name).name or saved.name, "received": time.strftime("%Y-%m-%d %H:%M"),
                                  "items": items, "decisions": {},
                                  "repeats": [{"unit": p["anchor"], "text": p["repeat"]} for p in back if p.get("repeat")]})
        if shared and "shared" in state:
            state["shared"]["taken"].append(shared)
        self._save_round(here, state)
        return self.review_state(doc, n)

    @staticmethod
    def _read_equations(here: Path, items: list[dict]) -> None:
        """Give each equation item its LaTeX: "revised", the reviewer's equation read from Word (None when it could not
        be read), and "sent", the equation as the round's draft held it; the Word XML is then dropped. An item whose
        sent and returned XML both read as the same LaTeX is dropped from `items`: Word only re-wrote it (fonts, m:ctrlPr)."""
        found = [i for i in items if i["kind"] == "equation"]
        if not found:
            return
        as_sent = richdoc.parse((here / "sent.html").read_text(encoding="utf-8")) if (here / "sent.html").is_file() else None
        changed = [i for i in found if i.get("index") is not None]
        read = equations.from_omml([i["revised_xml"] for i in changed] + [i["sent_xml"] for i in changed], pandoc()) if changed else []
        same: list[dict] = []
        for item, got, was in zip(changed, read, read[len(changed):]):
            item["revised"] = got[0].removeprefix("\\displaystyle ") if got else None
            if got and was and item["revised"] == was[0].removeprefix("\\displaystyle "):
                same.append(item)
        if same:
            items[:] = [i for i in items if not any(i is s for s in same)]
            found = [i for i in found if not any(i is s for s in same)]
        for item in found:
            path = richdoc.path_to(as_sent, item["unit"]) if as_sent is not None and item.get("index") is not None else None
            held = _block_equations(path[-1]) if path else []
            item["sent"] = _math_latex(held[item["index"]]) if path and item["index"] < len(held) else None
            item.setdefault("revised", None)
            item.pop("sent_xml", None)
            item.pop("revised_xml", None)

    @_holding
    def check_shared(self, doc: str) -> dict:
        """Take in each changed snapshot of every round's share file (share/<doc>-round-N.docx) through receive, never
        the same bytes twice. Each round is decided on its own: missing, unreadable (with why), unchanged (the bytes
        sent), seen (bytes already taken) or taken (with the index of the new returned copy and its item count). A
        file that cannot be read stamps nothing, so the next check tries it again. A round sent before share files
        existed is skipped."""
        self._readable(self.folder(doc))
        out = []
        for r in self.rounds(doc):
            _, state = self._round(doc, r["n"])
            if "shared" not in state:
                continue
            n = state["n"]
            row = {"n": n, "file": state["shared"]["file"]}
            path = self.folder(doc) / "share" / f"{doc}-round-{n}.docx"  # derived, never read from round.json
            try:  # is_symlink raises too (PermissionError) when the share folder cannot be searched
                if path.is_symlink():
                    out.append(row | {"state": "unreadable", "why": "a link, not a file"})
                    continue
                data = path.read_bytes()
            except FileNotFoundError:
                out.append(row | {"state": "missing"})
                continue
            except OSError as exc:
                out.append(row | {"state": "unreadable", "why": str(exc)})
                continue
            sha = hashlib.sha256(data).hexdigest()
            if sha == state["shared"]["sent"]:
                out.append(row | {"state": "unchanged"})
            elif sha in state["shared"]["taken"]:
                out.append(row | {"state": "seen"})
            else:
                try:
                    result = self.receive(doc, n, Path(state["shared"]["file"]).name, data, shared=sha)
                except DocumentError as exc:
                    out.append(row | {"state": "unreadable", "why": str(exc)})
                    continue
                out.append(row | {"state": "taken", "returned": len(result["returned"]) - 1, "items": len(result["returned"][-1]["items"])})
        return {"rounds": out}

    def review_state(self, doc: str, n: int) -> dict:
        _, state = self._round(doc, n)
        # the paragraph before and after an accepted edit is kept for its undo only
        returned = [r | {"decisions": {k: {x: y for x, y in v.items() if x not in ("was", "now")} for k, v in r["decisions"].items()}}
                    for r in state["returned"]]
        return {"n": state["n"], "sent": state["sent"], "note": state["note"], "file": f"reviews/round-{state['n']}/{state['file']}",
                "tracked": state["tracked"], "returned": returned}

    def marks(self, doc: str, n: int, returned: int) -> dict:
        """Where each item of a returned copy is in the draft as it stands: {"stamp": the draft's, "marks": {item id:
        {"block": the block's id or None, "size": its units, "runs": [{"from", "to", "new"}] in units (review.edges),
        "whole": the block itself is the change, "after": a new paragraph comes after the block (before the first one
        when "block" is None), "why": why the item, or a part of it, has no certain place}}}. A decided item has its
        block and no runs. What is drawn is what `decide` would do: both go by _place and review._changes."""
        folder = self.folder(doc)
        with lock_for(folder):
            draft = self.draft(folder)
            text, stamp = draft.read_text(encoding="utf-8"), self._stamp(draft)
            here, state = self._round(doc, n)
        try:
            back = state["returned"][int(returned)]
        except (IndexError, ValueError):
            raise DocumentError("no such returned copy in this round", 404)
        root = richdoc.parse(text)
        as_sent = self._as_sent(here)
        said: dict[str, str] = {}  # each paragraph's text in the Word file sent: a comment's place is in that
        if any(i["kind"] == "comment" and "start" in i and i["id"] not in back["decisions"] for i in back["items"]):
            with contextlib.suppress(OSError, KeyError, ValueError, zipfile.BadZipFile, ElementTree.ParseError):  # then it is at its block's end
                said = {p["anchor"]: p["original"] for p in review.read(here / "sent.docx") if p["anchor"]}
        held: dict[str, list[tuple]] = {}
        out = {}
        for item in back["items"]:
            path, why = self._place(root, as_sent, item, back)
            mark = {"block": None, "size": 0, "runs": [], "whole": False, "after": False, "why": why}
            out[item["id"]] = mark
            block = path[-1].attrs["data-id"] if path else None
            if block:
                if block not in held:
                    held[block] = review.cells(richdoc.text_holder(path[-1]))
                mark |= {"block": block, "size": review.edges(held[block])[-1]}
            if item["id"] in back["decisions"]:
                mark["why"] = "" if block else why
            elif why:
                pass
            elif item["kind"] == "added":
                mark["after"] = True
            elif item["kind"] == "removed":
                mark["whole"] = True
            elif item["kind"] == "equation":
                node = _block_equations(path[-1])[item["index"]]
                if node is path[-1]:
                    mark["whole"] = True
                else:
                    at, k = review.edges(held[block]), next(k for k, c in enumerate(held[block]) if c[2] is node)
                    mark["runs"] = [{"from": at[k], "to": at[k + 1], "new": ""}]
            elif item["kind"] == "comment":
                place = review.span(held[block], said[block], item["start"], item["end"]) if "start" in item and block in said else None
                start, end = place or (mark["size"], mark["size"])
                mark["runs"] = [{"from": start, "to": end, "new": ""}]
            else:
                mark["runs"], skipped = review.spots(held[block], item["sent"], item["revised"])
                mark["why"] = self._unplaced(skipped)
        return {"stamp": stamp, "marks": out}

    @_holding
    def decide(self, doc: str, n: int, returned: int, item_id: str, decision: str) -> dict:
        """Accept or reject one item of a returned copy. Accepting an edit carries it into the draft, word by word,
        keeping the paragraph's formatting. What has no certain place there (a change inside a citation, say) is not
        guessed at: the outcome is then "in part", with the rest named for you to apply by hand, or "by hand" when
        nothing could be placed and the draft is as it was. An item whose change is in the draft is not decided again:
        `reopen` takes an accepted edit or added paragraph back out of the draft (_undo), or refuses."""
        if decision not in ("accept", "reject", "resolve", "reopen"):
            raise DocumentError("decide accept, reject, resolve or reopen")
        self._readable(self.folder(doc))
        here, state = self._round(doc, n)
        try:
            back = state["returned"][int(returned)]
            item = next(i for i in back["items"] if i["id"] == item_id)
        except (IndexError, StopIteration, ValueError):
            raise DocumentError("no such item in this round", 404)
        folder = self.folder(doc)
        draft = self.draft(folder)
        outcome, why = {"accept": "accepted", "reject": "rejected", "resolve": "resolved"}.get(decision, ""), ""
        text = draft.read_text(encoding="utf-8")
        old = back["decisions"].get(item_id, {})
        # a record made before "applied" was kept says it by its outcome
        applied = item["kind"] != "comment" and (old.get("applied", False) or old.get("outcome") in ("accepted", "in part"))
        if applied and decision != "reopen" and not (decision == "resolve" and old["outcome"] != "accepted"):
            raise DocumentError("already accepted", 409)
        root, changed, kept = None, False, {}
        if decision == "reopen":
            if applied:
                root = richdoc.parse(text)
                changed, why = self._undo(root, item, old, back.setdefault("left", {}))
            back["decisions"].pop(item_id, None)
        elif decision == "accept" and item["kind"] != "comment":
            root = richdoc.parse(text)
            back.setdefault("left", {})
            changed, why, outcome, kept = self._apply(root, self._as_sent(here), item, back)
        elif applied:  # what was applied in part is marked done: its change is still in the draft
            kept = {"applied": True} | {k: old[k] for k in ("was", "now", "block") if k in old}
        if decision != "reopen":
            back["decisions"][item_id] = {"outcome": outcome, "why": why, "at": time.strftime("%Y-%m-%d %H:%M")} | kept
        written = False
        try:  # the draft and the record change together, or not at all
            if changed:
                self._keep_if_stale(folder, "review", 120)
                self._write(draft, richdoc.serialize(root))
                written = True
            self._save_round(here, state)
        except OSError as exc:
            if written:
                self._write(draft, text)
            raise DocumentError(f"the decision could not be saved ({exc})", 500)
        return {"item": item_id, "outcome": outcome, "why": why, "stamp": self._stamp(draft), "html": draft.read_text(encoding="utf-8")}

    @staticmethod
    def _as_sent(here: Path) -> richdoc.Node | None:
        """The draft as a round sent it, or None for a round that did not keep it."""
        return richdoc.parse((here / "sent.html").read_text(encoding="utf-8")) if (here / "sent.html").is_file() else None

    @staticmethod
    def _unplaced(skipped: list[str]) -> str:
        """The changes that have no certain place in the draft, named, and why; "" when there are none."""
        return f"{'; '.join(skipped)} ({'these fall' if len(skipped) > 1 else 'this falls'} {review.UNPLACED})" if skipped else ""

    @staticmethod
    def _unedited(path: list[richdoc.Node], as_sent: richdoc.Node | None, unit: str) -> bool:
        """Whether the block at the end of `path` has the text it was sent with, but for spaces the editor drops when it saves."""
        before = richdoc.path_to(as_sent, unit) if as_sent is not None else None
        reads = lambda block: " ".join(richdoc.inline_text(richdoc.text_holder(block)).split())  # noqa: E731
        return before is None or reads(before[-1]) == reads(path[-1])

    @staticmethod
    def _sibling(root: richdoc.Node, item: dict, back: dict) -> list[richdoc.Node] | None:
        """The path to the paragraph that an added one goes after when the copy `back` has more added at the same place:
        that of the nearest one before it that is accepted and still in the draft."""
        before = back["items"][:next(k for k, i in enumerate(back["items"]) if i["id"] == item["id"])]
        for other in reversed(before):
            block = back["decisions"].get(other["id"], {}).get("block")
            if other["kind"] == "added" and other.get("after") == item.get("after") and block and (path := richdoc.path_to(root, block)):
                return path
        return None

    @classmethod
    def _place(cls, root: richdoc.Node, as_sent: richdoc.Node | None, item: dict, back: dict) -> tuple[list[richdoc.Node] | None, str]:
        """The path to the block an item of the copy `back` is about (for an added paragraph, the one it goes after;
        None before the first block), and why the item cannot be applied, "" when it can. A block is found by its id, which
        stays with it while it is edited."""
        gone = "this paragraph is no longer in the draft, so the change has no certain place"
        if item["kind"] == "added":
            path = richdoc.path_to(root, item["after"]) if item.get("after") else None
            if item.get("note"):
                return path, ("this is a new footnote. Its number is marked in the paragraph it was added to; put the note in there "
                              "yourself (Insert, Footnote) and paste these words")
            path = cls._sibling(root, item, back) or path
            return path, gone if path is None and item.get("after") else ""
        if not item.get("unit"):
            return None, "this change is outside the paragraphs of the draft (in the reference list, say), so it is not matched to the draft"
        path = richdoc.path_to(root, item["unit"])
        if path is None:
            return None, gone
        if item["kind"] == "equation":
            if item.get("index") is None:
                return path, "equations were added or removed in Word"
            held = _block_equations(path[-1])
            if item["index"] >= len(held) or item.get("sent") is None or _math_latex(held[item["index"]]) != item["sent"]:
                return path, "this equation has changed in the draft since it was sent"
            if item.get("revised") is None:
                return path, "the returned equation could not be read"
        if item["kind"] == "removed" and not cls._unedited(path, as_sent, item["unit"]):
            return path, "this paragraph has been edited in the draft since it was sent: remove it by hand if you agree"
        return path, ""

    @classmethod
    def _apply(cls, root: richdoc.Node, as_sent: richdoc.Node | None, item: dict, back: dict) -> tuple[bool, str, str, dict]:
        """Apply one accepted item of the copy `back` to the draft's tree. Returns whether the tree changed, a note, the
        outcome ("accepted", "in part" or "by hand"), and what the decision keeps for the undo (see _undo).
        back["left"] is the copy's record of the text that its last accepted item left in each block, updated here: a
        block with that text was changed by this copy only, not by its author or another copy."""
        since = "applied to the paragraph as it now stands in the draft, which has been edited since it was sent: check the result"
        path, refused = cls._place(root, as_sent, item, back)
        if refused:
            return False, refused, "by hand", {}
        if item["kind"] == "added":
            new = richdoc.Node("p", {"data-id": richdoc.new_id()}, [item["text"]])
            if path:
                richdoc.insert_after(path, new)
            else:
                root.children.insert(0, new)
            return True, "", "accepted", {"applied": True, "block": new.attrs["data-id"]}
        if item["kind"] == "removed":
            richdoc.remove(path)
            return True, "", "accepted", {"applied": True}
        target = richdoc.text_holder(path[-1])
        text = richdoc.inline_text(target)
        ours = cls._unedited(path, as_sent, item["unit"]) or back["left"].get(item["unit"]) == " ".join(text.split())
        note, outcome, kept = "", "accepted", {"applied": True}
        if item["kind"] == "equation":
            node = _block_equations(path[-1])[item["index"]]
            node.attrs["data-math-display" if richdoc.is_display_math(node) else "data-math"] = item["revised"]
        else:
            was, before = richdoc.serialize(target), review.content(target)
            skipped = review.merge_inline(target, item["sent"], item["revised"])
            left = cls._unplaced(skipped)
            if skipped and review.content(target) == before:  # not by the text: a footnote reads as nothing in it
                return False, left, "by hand", {}
            note = ". ".join(x for x in (f"left for you: {left}" if left else "", "" if ours else since) if x)
            outcome, kept = "in part" if skipped else "accepted", {"applied": True, "was": was, "now": richdoc.serialize(target)}
        if ours:
            back["left"][item["unit"]] = " ".join(richdoc.inline_text(target).split())
        return True, note, outcome, kept

    @classmethod
    def _undo(cls, root: richdoc.Node, item: dict, decision: dict, left_as: dict[str, str]) -> tuple[bool, str]:
        """Take the change of an accepted item back out of the draft's tree. Returns whether the tree changed, and a note.
        An edit's paragraph becomes what it was when it still is as the edit left it (but for spaces the editor drops
        when it saves); otherwise the edit is undone word by word. A change that is no longer in the draft (an earlier
        version was restored, say) leaves the tree as it is, so no words are put back twice. An undo with no certain
        place is refused. `left_as` is the copy's "left" (see _apply)."""
        changed = DocumentError("the paragraph has changed since: undo this by hand", 409)
        if item["kind"] in ("removed", "equation"):
            if not cls._place(root, None, item, {})[1]:  # the paragraph is back, or the equation is as it was sent
                return False, ""
            raise DocumentError("restore it from Versions", 409)
        block = decision.get("block") if item["kind"] == "added" else item["unit"]
        path = richdoc.path_to(root, block) if block else None
        if path is None:
            if item["kind"] == "added" and block:
                return False, ""
            raise changed
        target = richdoc.text_holder(path[-1])
        text = " ".join(richdoc.inline_text(target).split())
        if item["kind"] == "added":
            own = any(atom is not None and atom.tag != "br" for _, _, atom in review.cells(target))  # a footnote or picture of the author's
            if own or text != " ".join(item["text"].split()):
                raise changed
            richdoc.remove(path)
            return True, ""
        note = ""
        # in a <p>: parse drops a lone space at its root
        was, now = (richdoc.parse(f"<p>{decision[k]}</p>").children[0] if k in decision else None for k in ("was", "now"))
        if now and review.content(target) == review.content(now):
            target.children = was.children
        elif was and review.content(target) == review.content(was):
            return False, ""
        elif decision["outcome"] != "accepted":
            raise changed
        else:
            sent, revised = (review.without_lost_spaces(item[k]) for k in ("sent", "revised"))
            reads = review.reads_as(review.cells(target), sent, revised)
            if reads == "sent":
                return False, ""
            if reads == "both" or review.merge_inline(target, revised, sent):
                raise changed
            note = "put back word by word: check its formatting"
        if left_as.get(item["unit"]) == text:
            left_as[item["unit"]] = " ".join(richdoc.inline_text(target).split())
        return True, note

    @staticmethod
    def _pdf_through_word(docx: Path) -> Path:
        """The PDF Word itself makes from the .docx, so the pages are the ones Word would print."""
        if os.name != "nt":
            raise DocumentError("PDF export goes through Microsoft Word, which this system does not have", 501)
        pdf = docx.with_suffix(".pdf")
        pdf.unlink(missing_ok=True)
        wrong = Documents._word("$doc = $word.Documents.Open($env:LW_DOCX, $false, $true); $doc.ExportAsFixedFormat($env:LW_PDF, 17); $doc.Close($false)",
                                {"docx": docx, "pdf": pdf}, timeout=180)
        if wrong or not pdf.is_file():
            raise DocumentError(f"Word did not produce the PDF: {wrong or 'no file was written'}; the .docx is at {docx}", 500)
        return pdf

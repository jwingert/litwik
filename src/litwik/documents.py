"""Documents written in the app: drafts that cite the wiki's corpus, exported to Word and PDF.

A document is a folder under the wiki's documents root (wiki.toml `[writer] dir`; by default
<Documents>/litwik/<wiki name>, outside the wiki so that a manuscript is yours and the wiki stays the agent's):

    <slug>/
      draft.html      the document as the editor writes it: text and formatting (richdoc.py describes the format)
      document.json   title, dates, citation style, page setup (paper, margins, body font and spacing)
      refs.json       the bibliography: one CSL-JSON entry per cited work
      figures/        images the draft embeds: ![caption](figures/name.png)
      context/        other files you add for the agent to read
      exports/        the .docx and .pdf files produced
      reviews/        one folder per round sent to co-authors: what was sent, what came back, what was decided

The editor is what-you-see-is-what-you-get: fonts, sizes, indents, spacing and margins are set with its toolbar and
kept in the file, and the Word export carries them over (docxwrite.py). A document made before this, with a
draft.md in Markdown, is converted the first time it is opened; its draft.md is left where it was.

A citation names one or more works of refs.json, and can record the passage each rests on (key#p12). The passage
is litwik's own: it is used to check the sentence against that passage and to link to it, and it never appears in
an export. In text an agent reads or writes, the same citation is written [@key#p12; @other-key].

Bibliographic data for refs.json comes from a lookup by DOI (doi.org's CSL-JSON, the registry's own record), never
from memory. When the lookup cannot be made, the entry is built from what the wiki holds and marked incomplete.
"""

from __future__ import annotations

import contextlib
import html
import json
import os
import re
import shutil
import subprocess
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import docxwrite, review, richdoc
from .common import connect
from .config import Wiki, home
from .kb import Kb, _brief, _sentences
from .search import rerank_scores
from .works import Works

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
CITATION = re.compile(r"(?<![\w.])@(?P<key>[A-Za-z0-9](?:[A-Za-z0-9_:.-]*[A-Za-z0-9])?)(?:#(?P<pid>[A-Za-z0-9][A-Za-z0-9_.-]*))?")
GROUP = re.compile(r"\[[^\[\]]*@[^\[\]]*\]")  # a bracketed citation group: [@a; see @b, p. 3]
REVISION_AUTHOR = "Your revision (litwik)"  # the author Word gives the changes between two rounds
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".tif", ".tiff", ".webp")
CSL_FIELDS = ("type", "title", "author", "issued", "container-title", "container-title-short", "volume", "issue", "page",
              "DOI", "URL", "publisher", "editor", "PMID", "PMCID")
STYLE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
PAPER = {"letter": (612.0, 792.0), "a4": (595.3, 841.9), "legal": (612.0, 1008.0)}  # points
PAGE = {"size": "letter", "orientation": "portrait", "margins": {"top": 72.0, "right": 72.0, "bottom": 72.0, "left": 72.0},
        "font": "Times New Roman", "font_size": 12.0, "line_spacing": 1.5, "space_after": 8.0, "unit": "in"}
UA = "litwik-writer/0.1 (personal research wiki; Python urllib)"
# doi.org's CSL-JSON often carries the registry's own name for a type; a citation processor needs the CSL one, or it
# formats a journal article as a chapter ("In Nature, vol. 513")
CSL_TYPE = {"journal-article": "article-journal", "proceedings-article": "paper-conference", "book-chapter": "chapter", "posted-content": "article",
            "monograph": "book", "edited-book": "book", "reference-book": "book", "dissertation": "thesis", "report-component": "report",
            "journal-issue": "article-journal", "peer-review": "review", "book-section": "chapter", "book-part": "chapter"}


class DocumentError(Exception):
    """Something the person can act on: a missing document, a bad name, a failed export."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------------------------------ where things are
def pandoc() -> str | None:
    found = shutil.which("pandoc")
    if found:
        return found
    for exe in (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "pandoc" / "pandoc.exe",
                Path(os.environ.get("LOCALAPPDATA", "")) / "Pandoc" / "pandoc.exe", Path(r"C:\Program Files\Pandoc\pandoc.exe")):
        if exe.is_file():
            return str(exe)
    return None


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
class Documents:
    def __init__(self, wiki: Wiki):
        self.wiki = wiki
        self.root = wiki.documents_dir
        self.kb, self.works = Kb(wiki), Works(wiki)

    # -- folders and files
    def folder(self, doc: str) -> Path:
        if not SLUG.match(doc or ""):
            raise DocumentError("a document is named by lowercase letters, digits and hyphens", 404)
        folder = self.root / doc
        if not (folder / "draft.html").is_file() and not (folder / "draft.md").is_file():
            raise DocumentError(f"no document '{doc}'", 404)
        return folder

    def draft(self, folder: Path) -> Path:
        """The document's draft.html. A document that only has an earlier Markdown draft gets one made from it."""
        path = folder / "draft.html"
        if not path.is_file():
            self._write(path, richdoc.from_markdown((folder / "draft.md").read_text(encoding="utf-8"), pandoc()))
        return path

    def tree(self, folder: Path) -> richdoc.Node:
        return richdoc.parse(self.draft(folder).read_text(encoding="utf-8"))

    def _meta(self, folder: Path) -> dict:
        try:
            meta = json.loads((folder / "document.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        page = PAGE | {k: v for k, v in dict(meta.get("page") or {}).items() if k in PAGE}
        page["margins"] = PAGE["margins"] | {k: v for k, v in dict(page.get("margins") or {}).items() if k in PAGE["margins"]}
        return {"title": folder.name, "created": "", "style": "", "template": ""} | meta | {"page": page}

    def _refs(self, folder: Path) -> list[dict]:
        try:
            refs = json.loads((folder / "refs.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            refs = []
        return refs if isinstance(refs, list) else []

    @staticmethod
    def _write(path: Path, text: str) -> None:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, path)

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

    def create(self, title: str) -> dict:
        title = " ".join(title.split()) or "Untitled document"
        slug, n = slugify(title), 1
        base = slug
        while (self.root / slug).exists():
            n += 1
            slug = f"{base}-{n}"
        folder = self.root / slug
        for sub in ("figures", "context", "exports"):
            (folder / sub).mkdir(parents=True)
        self._write(folder / "draft.html", f'<p data-style="title" data-id="{richdoc.new_id()}">{html.escape(title, quote=False)}</p>\n'
                                           f'<p data-id="{richdoc.new_id()}"></p>\n')
        self._write(folder / "document.json", json.dumps({"title": title, "created": time.strftime("%Y-%m-%d"), "wiki": self.wiki.name,
                                                          "style": "", "template": "", "page": PAGE}, indent=2) + "\n")
        self._write(folder / "refs.json", "[]\n")
        return self.get(slug)

    def get(self, doc: str) -> dict:
        folder = self.folder(doc)
        draft = self.draft(folder)
        refs = self._refs(folder)
        return {"id": doc, **self._meta(folder), "path": str(folder), "html": draft.read_text(encoding="utf-8"),
                "stamp": self._stamp(draft),
                "refs": [{"key": r.get("id", ""), "label": label(r), "title": r.get("title", ""), "incomplete": bool(r.get("note"))} for r in refs],
                "figures": sorted(p.name for p in (folder / "figures").glob("*") if p.suffix.lower() in IMAGE_EXT) if (folder / "figures").is_dir() else [],
                "context": sorted(p.name for p in (folder / "context").glob("*") if p.is_file()) if (folder / "context").is_dir() else [],
                "can_export": {"docx": True, "pdf": os.name == "nt"}, "citation_styles": pandoc() is not None}

    def save(self, doc: str, text: str | None, stamp: str | None = None, title: str | None = None, style: str | None = None,
             page: dict | None = None) -> dict:
        """Write the draft (its HTML) and any changed settings. `stamp` is the one the caller last read: when the file
        has changed since (the agent, or another window, wrote it), nothing is written and the current text comes
        back with conflict set. `text` None leaves the draft alone."""
        folder = self.folder(doc)
        draft = self.draft(folder)
        if text is not None:
            if stamp is not None and stamp != self._stamp(draft):
                return self.get(doc) | {"conflict": True}
            self._write(draft, text)
        meta = self._meta(folder)
        if title is not None or style is not None or page is not None:
            if style is not None and style and not STYLE.match(style):
                raise DocumentError("a citation style is named like 'nature' or 'apa' (letters, digits, hyphens)")
            meta |= {k: v for k, v in (("title", title), ("style", style)) if v is not None}
            if page is not None:
                meta["page"] = self._page(page)
            self._write(folder / "document.json", json.dumps(meta, indent=2) + "\n")
        return {"id": doc, "stamp": self._stamp(draft), "conflict": False, **meta}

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
        return out

    def file(self, doc: str, relative: str) -> Path:
        """A file inside the document's folder (an embedded image), and nothing outside it."""
        folder = self.folder(doc).resolve()
        target = (folder / relative).resolve()
        if folder not in target.parents or not target.is_file():
            raise DocumentError("no such file in this document", 404)
        return target

    # -- the bibliography
    def cite(self, doc: str, citekey: str = "", work: str = "", doi: str = "") -> dict:
        """Make sure refs.json has an entry for a paper of the corpus (citekey), a work in scope (work) or any DOI,
        and return its key and label. The entry comes from a lookup by DOI."""
        folder = self.folder(doc)
        refs = self._refs(folder)
        known: dict = {}
        if citekey:
            row = connect(self.wiki.db_path).execute("SELECT * FROM papers WHERE citekey = ?", (citekey,)).fetchone()
            if row is None:
                raise DocumentError(f"no paper {citekey} in the corpus", 404)
            known = {"title": row["title"], "author": _authors(row["authors"]), "issued": {"date-parts": [[row["year"]]]},
                     "container-title": row["journal"], "DOI": row["doi"], "type": "article-journal"}
            doi, key = row["doi"], citekey
        elif work:
            w = self.works.get(work)
            if w is None:
                raise DocumentError(f"no work {work}", 404)
            if w.get("citekey"):
                return self.cite(doc, citekey=w["citekey"])
            known = {"title": w["title"], "author": [{"literal": w["first_author"]}] if w.get("first_author") else [],
                     "issued": {"date-parts": [[w["year"]]]}, "container-title": w.get("venue") or "", "DOI": w.get("doi") or "",
                     "type": "article-journal"}
            doi, key = w.get("doi") or "", ""
        elif doi:
            doi, key = doi.strip().removeprefix("https://doi.org/").lower(), ""
        else:
            raise DocumentError("name a paper (citekey), a work or a DOI to cite")
        existing = next((r for r in refs if (key and r.get("id") == key) or (doi and (r.get("DOI") or "").lower() == doi.lower())), None)
        if existing is None:
            entry = (csl_by_doi(doi) if doi else None)
            if entry is None:
                if not known:
                    raise DocumentError(f"the DOI {doi} could not be looked up, so there is nothing to cite it by", 502)
                entry = {k: v for k, v in known.items() if v} | {"note": "incomplete: the lookup by DOI could not be made"}
            entry["id"] = key or self._new_key(entry, {r.get("id") for r in refs})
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
        base = f"{family}-{year}-{words[0] if words else 'work'}"
        key, n = base, 1
        while key in taken:
            n += 1
            key = f"{base}-{n}"
        return key

    # -- figures
    def add_figure(self, doc: str, figure_id: str = "", name: str = "", data: bytes = b"") -> dict:
        """Put an image in figures/: a figure of the corpus by its ID, or an uploaded file. Returns the Markdown to embed it."""
        folder = self.folder(doc)
        (folder / "figures").mkdir(exist_ok=True)
        if figure_id:
            row = self.kb.conn().execute("SELECT p.pid, p.label, p.text, p.image, pa.cite FROM passages p JOIN papers pa ON pa.citekey = "
                                         "p.citekey WHERE p.pid = ? AND p.kind IN ('figure', 'table')", (figure_id,)).fetchone()
            if row is None or not row["image"] or not Path(row["image"]).is_file():
                raise DocumentError(f"no image on disk for {figure_id}", 404)
            source = Path(row["image"])
            target = folder / "figures" / source.name
            if not target.exists():
                shutil.copyfile(source, target)
            caption = f"{row['label'] or figure_id} of {row['cite']}, reproduced."
            return {"file": f"figures/{target.name}", "caption": caption, "from": figure_id}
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
        return {"file": f"figures/{target.name}", "caption": "", "from": "upload"}

    # -- checking the draft against the corpus
    def check(self, doc: str) -> dict:
        """Each sentence of the draft against the corpus. A cited sentence is scored against the passage or the paper it
        cites; an uncited one gets the closest passage, as a suggestion. Scores are the reranker's relevance (0-1), and
        the cutoff is the calibrated one. This retrieves and scores; whether a passage supports a sentence is for the
        author to judge by reading it."""
        folder = self.folder(doc)
        root = self.tree(folder)
        conn = self.kb.conn()
        cutoff_row = conn.execute("SELECT value FROM meta WHERE key = 'novelty_cutoff'").fetchone()
        cutoff = float(cutoff_row[0]) if cutoff_row else 0.5
        corpus = {r[0] for r in conn.execute("SELECT citekey FROM papers")}
        refs = {r.get("id") for r in self._refs(folder)}
        out = []
        for unit in richdoc.units(root):
            if unit["kind"] not in ("paragraph", "list item") or unit["node"].attrs.get("data-style") in ("title", "subtitle", "caption"):
                continue
            block = " ".join(richdoc.inline_text(unit["node"]).split())  # citations read [@key#p7]
            previous = ""
            for raw in _sentences(GROUP.sub(lambda m: f" {m.group(0)}", block)):
                cited = [(m.group("key"), m.group("pid")) for m in CITATION.finditer(raw)]
                plain = re.sub(r"\s+([.,;:])", r"\1", " ".join(GROUP.sub("", CITATION.sub("", raw)).split()))
                if len(plain.split()) < 5:
                    previous = plain
                    continue
                item: dict = {"sentence": plain, "citations": [], "flags": [], "suggestion": None}
                for key, pid in cited:
                    entry: dict = {"key": key, "in_corpus": key in corpus, "in_bibliography": key in refs}
                    if key not in refs:
                        item["flags"].append(f"{key}: not in this document's bibliography yet")
                    if key in corpus:
                        full_pid = f"{key}#{pid}" if pid else None
                        row = conn.execute("SELECT text FROM passages WHERE pid = ?", (full_pid,)).fetchone() if full_pid else None
                        if full_pid and row is None:
                            item["flags"].append(f"{full_pid}: no such passage")
                        if row is not None:
                            entry |= {"pid": full_pid, "relevance": round(float(rerank_scores([(plain, row["text"])], self.wiki.rerank_model)[0]), 3)}
                        else:
                            inner = self.kb.search(f"{previous} {plain}".strip(), k=3, paper=[key], rerank=False, conn=conn)
                            if inner:
                                scores = rerank_scores([(plain, h["text"]) for h in inner], self.wiki.rerank_model)
                                best = max(zip(inner, scores), key=lambda x: x[1])
                                entry |= {"pid": best[0]["pid"], "relevance": round(float(best[1]), 3), "suggested": True}
                        if entry.get("relevance", 1.0) < cutoff:
                            what = "the cited passage" if pid and row is not None else "any passage of the cited paper"
                            item["flags"].append(f"{key}: this sentence does not clearly match {what} (relevance {entry['relevance']:.2f} < {cutoff:.2f})")
                    else:
                        entry["note"] = "not read in full text, so it cannot be checked here"
                    item["citations"].append(entry)
                if not cited:
                    pool = self.kb.search(f"{previous} {plain}".strip(), k=8, rerank=False, conn=conn)
                    if pool:
                        scores = rerank_scores([(plain, h["text"]) for h in pool], self.wiki.rerank_model)
                        best = max(zip(pool, scores), key=lambda x: x[1])
                        if best[1] >= cutoff:
                            item["suggestion"] = _brief(best[0], 300) | {"relevance": round(float(best[1]), 3)}
                out.append(item)
                previous = plain
        return {"cutoff": cutoff, "sentences": out,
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

    def export(self, doc: str, fmt: str = "docx") -> dict:
        """Write exports/<doc>.docx (and .pdf through Word). Returns the file and notes about anything left out."""
        if fmt not in ("docx", "pdf"):
            raise DocumentError("export to docx or pdf")
        folder = self.folder(doc)
        (folder / "exports").mkdir(exist_ok=True)
        out = folder / "exports" / f"{doc}.docx"
        warnings = self._docx(doc, folder, self.tree(folder), out)
        if fmt == "pdf":
            out = self._pdf_through_word(out)
        return {"file": str(out), "name": out.name, "warnings": warnings}

    def _docx(self, doc: str, folder: Path, root: richdoc.Node, out: Path, anchors: bool = False) -> list[str]:
        """The document as a Word file: its own formatting (docxwrite.py), citations and reference list in the
        document's citation style, pictures embedded. With `anchors`, each block carries a hidden bookmark."""
        meta = self._meta(folder)
        groups = richdoc.citation_groups(root)
        corpus = {r[0] for r in connect(self.wiki.db_path).execute("SELECT citekey FROM papers")}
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

        return notes + docxwrite.write(out, root, meta["page"], meta["title"], cite=cite, bibliography=entries, files=embedded, anchors=anchors)

    def _citations(self, folder: Path, meta: dict, groups: list) -> tuple[list[list], list[richdoc.Node], list[str]]:
        """Each citation as it reads in the document's style (inline content), the reference list (one node per
        entry), and notes. Pandoc's citation processor formats them from refs.json, with any CSL style. Without
        Pandoc, citations read "(Author Year)" and the list is plain."""
        if not groups:
            return [], [], []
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
                "Pandoc was not found, so citations are in a plain author-year form and the citation style was not applied"]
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
            parts: list = []
            for child in entry.children:
                if isinstance(child, richdoc.Node) and child.tag == "div":  # a numbered style: the number, then the entry
                    parts += [*child.children, " "]
                else:
                    parts.append(child)
            while parts and isinstance(parts[0], str) and not parts[0].strip():
                parts.pop(0)
            if parts and isinstance(parts[0], str):
                parts[0] = parts[0].lstrip()
            entries.append(richdoc.Node("p", {}, parts))
        return shown, entries, [line.strip() for line in done.stderr.splitlines() if line.strip()]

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
                            "returned": back, "open": sum(r["open"] for r in back)})
        return out

    @staticmethod
    def _open(returned: dict) -> int:
        """Items still waiting: not decided, or accepted with all or part of the change left to apply by hand."""
        return sum(1 for i in returned["items"] if returned["decisions"].get(i["id"], {}).get("outcome", "by hand") in ("by hand", "in part"))

    def send(self, doc: str, note: str = "", tracked: bool = False) -> dict:
        """Start a round: write the .docx to send, with a hidden bookmark on every block, and keep what was sent.
        With `tracked`, the file shows the changes since the previous round as tracked changes (made by Word's own
        Compare), so co-authors see what is new."""
        folder = self.folder(doc)
        draft = self.draft(folder)
        root = richdoc.parse(draft.read_text(encoding="utf-8"))
        if richdoc.ensure_ids(root):  # every block needs its id before it goes out
            self._write(draft, richdoc.serialize(root))
        previous = self.rounds(doc)
        n = (previous[-1]["n"] + 1) if previous else 1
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
        units = [{"id": u["id"], "kind": u["kind"]} for u in richdoc.units(root) if u["id"]]
        data = {"n": n, "sent": time.strftime("%Y-%m-%d %H:%M"), "note": note, "file": file, "tracked": tracked, "units": units,
                "returned": [], "warnings": warnings}
        self._save_round(here, data)
        return {"n": n, "file": f"reviews/round-{n}/{file}", "path": str(here / file), "units": len(units), "warnings": warnings}

    @staticmethod
    def _word(script: str, values: dict[str, str], timeout: int = 240) -> str:
        """Run a PowerShell script that drives Microsoft Word; returns "" or what went wrong. The values reach the
        script as environment variables ($env:LW_OLD, ...), so a path or a name with spaces, quotes or brackets is
        never read as PowerShell."""
        shell = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        script = ("$ErrorActionPreference = 'Stop'; $word = New-Object -ComObject Word.Application; $word.Visible = $false; "
                  f"$word.DisplayAlerts = 0; try {{ {script} }} finally {{ $word.Quit() }}")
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

    def receive(self, doc: str, n: int, name: str, data: bytes) -> dict:
        """Read a reviewed copy that came back: its tracked changes, added and removed paragraphs, comments.
        With n = 0 the copy is filed under the round whose text it starts from (the latest, when they are equal)."""
        if not data[:2] == b"PK":
            raise DocumentError("that is not a .docx file")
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
        where = {p["anchor"]: " ".join(p["original"].split()) for p in sent if p["anchor"]}
        for item in items:
            if item["kind"] == "edit":
                item["diff"] = review.inline_diff(item["sent"], item["revised"])
            item["where"] = where.get(item.get("unit") or item.get("after") or "", "")[:160]  # the paragraph it is at
        state["returned"].append({"file": saved.name, "name": Path(name).name or saved.name, "received": time.strftime("%Y-%m-%d %H:%M"),
                                  "items": items, "decisions": {}})
        self._save_round(here, state)
        return self.review_state(doc, n)

    def review_state(self, doc: str, n: int) -> dict:
        _, state = self._round(doc, n)
        return {"n": state["n"], "sent": state["sent"], "note": state["note"], "file": f"reviews/round-{state['n']}/{state['file']}",
                "tracked": state["tracked"], "returned": state["returned"]}

    def decide(self, doc: str, n: int, returned: int, item_id: str, decision: str) -> dict:
        """Accept or reject one item of a returned copy. Accepting an edit carries it into the draft, word by word,
        keeping the paragraph's formatting. What has no certain place there (a change inside a citation, say) is not
        guessed at: the outcome is then "in part", with the rest named for you to apply by hand, or "by hand" when
        nothing could be placed and the draft is as it was."""
        if decision not in ("accept", "reject", "resolve", "reopen"):
            raise DocumentError("decide accept, reject, resolve or reopen")
        here, state = self._round(doc, n)
        try:
            back = state["returned"][int(returned)]
            item = next(i for i in back["items"] if i["id"] == item_id)
        except (IndexError, StopIteration, ValueError):
            raise DocumentError("no such item in this round", 404)
        folder = self.folder(doc)
        draft = self.draft(folder)
        outcome, why = {"accept": "accepted", "reject": "rejected", "resolve": "resolved"}.get(decision, ""), ""
        if decision == "reopen":
            back["decisions"].pop(item_id, None)
        elif decision == "accept" and item["kind"] != "comment":
            root = richdoc.parse(draft.read_text(encoding="utf-8"))
            as_sent = richdoc.parse((here / "sent.html").read_text(encoding="utf-8")) if (here / "sent.html").is_file() else None
            changed, why, outcome = self._apply(root, as_sent, item)
            if changed:
                self._write(draft, richdoc.serialize(root))
        if decision != "reopen":
            back["decisions"][item_id] = {"outcome": outcome, "why": why, "at": time.strftime("%Y-%m-%d %H:%M")}
        self._save_round(here, state)
        return {"item": item_id, "outcome": outcome, "why": why, "stamp": self._stamp(draft), "html": draft.read_text(encoding="utf-8")}

    @staticmethod
    def _apply(root: richdoc.Node, as_sent: richdoc.Node | None, item: dict) -> tuple[bool, str, str]:
        """Apply one accepted item to the draft's tree. Returns whether the tree changed, a note, and the outcome:
        "accepted", "in part" or "by hand". A block is found by its id, which stays with it while it is edited."""
        gone = "this paragraph is no longer in the draft, so the change has no certain place"
        since = "applied to the paragraph as it now stands in the draft, which has been edited since it was sent: check the result"
        if item["kind"] == "added":
            new = richdoc.Node("p", {"data-id": richdoc.new_id()}, [item["text"]])
            if not item.get("after"):
                root.children.insert(0, new)
                return True, "", "accepted"
            path = richdoc.path_to(root, item["after"])
            if path is None:
                return False, gone, "by hand"
            richdoc.insert_after(path, new)
            return True, "", "accepted"
        if not item.get("unit"):
            return False, "this change is outside the paragraphs of the draft (in the reference list, say), so it is not matched to the draft", "by hand"
        path = richdoc.path_to(root, item["unit"])
        if path is None:
            return False, gone, "by hand"
        target = richdoc.text_holder(path[-1])
        before = richdoc.path_to(as_sent, item["unit"]) if as_sent is not None else None
        same = before is None or richdoc.inline_text(richdoc.text_holder(before[-1])) == richdoc.inline_text(target)
        if item["kind"] == "removed":
            if not same:
                return False, "this paragraph has been edited in the draft since it was sent: remove it by hand if you agree", "by hand"
            richdoc.remove(path)
            return True, "", "accepted"
        was = richdoc.inline_text(target)
        skipped = review.merge_inline(target, item["sent"], item["revised"])
        left = f"{'; '.join(skipped)} ({'these fall' if len(skipped) > 1 else 'this falls'} {review.UNPLACED})" if skipped else ""
        if skipped and richdoc.inline_text(target) == was:
            return False, left, "by hand"
        note = ". ".join(x for x in (f"left for you: {left}" if left else "", "" if same else since) if x)
        return True, note, "in part" if skipped else "accepted"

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

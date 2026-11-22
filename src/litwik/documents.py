"""Documents written in the app: drafts that cite the wiki's corpus, exported to Word and PDF.

A document is a folder under the wiki's documents root (wiki.toml `[writer] dir`; by default
<Documents>/litwik/<wiki name>, outside the wiki so that a manuscript is yours and the wiki stays the agent's):

    <slug>/
      draft.md        the text, in Pandoc Markdown
      document.json   title, dates, citation style, Word template
      refs.json       the bibliography: one CSL-JSON entry per cited work
      figures/        images the draft embeds: ![caption](figures/name.png)
      context/        other files you add for the agent to read
      exports/        the .docx and .pdf files produced

Citations are Pandoc's: [@schneider-2014-corollary-discharge], several as [@a; @b]. A citation can also record
the passage it rests on: [@schneider-2014-corollary-discharge#p12]. The passage part is litwik's own; it is used to
check the sentence against that passage and to link to it, and it is removed before export.

Bibliographic data for refs.json comes from a lookup by DOI (doi.org's CSL-JSON, the registry's own record), never
from memory. When the lookup cannot be made, the entry is built from what the wiki holds and marked incomplete.
"""

from __future__ import annotations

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

from .common import connect
from .config import Wiki, home
from .kb import Kb, _brief, _sentences
from .search import rerank_scores
from .works import Works

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
CITATION = re.compile(r"(?<![\w.])@(?P<key>[A-Za-z0-9](?:[A-Za-z0-9_:.-]*[A-Za-z0-9])?)(?:#(?P<pid>[A-Za-z0-9][A-Za-z0-9_.-]*))?")
GROUP = re.compile(r"\[[^\[\]]*@[^\[\]]*\]")  # a bracketed citation group: [@a; see @b, p. 3]
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".tif", ".tiff", ".webp")
CSL_FIELDS = ("type", "title", "author", "issued", "container-title", "container-title-short", "volume", "issue", "page",
              "DOI", "URL", "publisher", "editor", "PMID", "PMCID")
STYLE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
UA = "litwik-writer/0.1 (personal research wiki; Python urllib)"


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


# ------------------------------------------------------------------------------------------ citations in a draft
def citations(markdown: str) -> list[tuple[str, str | None]]:
    """Every citation in the text, in order: (key, passage part or None). Code spans and fences are skipped."""
    out, fenced = [], False
    for line in markdown.split("\n"):
        if re.match(r"\s*(```|~~~)", line):
            fenced = not fenced
            continue
        if fenced:
            continue
        for part in re.split(r"(`[^`]*`)", line):
            if not part.startswith("`"):
                out += [(m.group("key"), m.group("pid")) for m in CITATION.finditer(part)]
    return out


def without_passages(markdown: str) -> str:
    """The text as Pandoc should see it: [@key#p12] becomes [@key]."""
    return CITATION.sub(lambda m: f"@{m.group('key')}", markdown)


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
    return {k: record[k] for k in CSL_FIELDS if record.get(k)} if isinstance(record, dict) and record.get("title") else None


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
        if not (folder / "draft.md").is_file():
            raise DocumentError(f"no document '{doc}'", 404)
        return folder

    def _meta(self, folder: Path) -> dict:
        try:
            meta = json.loads((folder / "document.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        return {"title": folder.name, "created": "", "style": "", "template": ""} | meta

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
            draft = folder / "draft.md"
            if folder.is_dir() and draft.is_file() and SLUG.match(folder.name):
                text = draft.read_text(encoding="utf-8")
                out.append({"id": folder.name, "title": self._meta(folder)["title"], "words": len(re.findall(r"\w+", text)),
                            "citations": len(citations(text)),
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
        self._write(folder / "draft.md", f"# {title}\n\n")
        self._write(folder / "document.json", json.dumps({"title": title, "created": time.strftime("%Y-%m-%d"), "wiki": self.wiki.name,
                                                          "style": "", "template": ""}, indent=2) + "\n")
        self._write(folder / "refs.json", "[]\n")
        return self.get(slug)

    def get(self, doc: str) -> dict:
        folder = self.folder(doc)
        draft = folder / "draft.md"
        refs = self._refs(folder)
        return {"id": doc, **self._meta(folder), "path": str(folder), "markdown": draft.read_text(encoding="utf-8"),
                "stamp": self._stamp(draft),
                "refs": [{"key": r.get("id", ""), "label": label(r), "title": r.get("title", ""), "incomplete": bool(r.get("note"))} for r in refs],
                "figures": sorted(p.name for p in (folder / "figures").glob("*") if p.suffix.lower() in IMAGE_EXT) if (folder / "figures").is_dir() else [],
                "context": sorted(p.name for p in (folder / "context").glob("*") if p.is_file()) if (folder / "context").is_dir() else [],
                "can_export": {"docx": pandoc() is not None, "pdf": pandoc() is not None and os.name == "nt"}}

    def save(self, doc: str, markdown: str, stamp: str | None = None, title: str | None = None, style: str | None = None) -> dict:
        """Write the draft. `stamp` is the one the caller last read: when the file has changed since (the agent, or
        another window, wrote it), nothing is written and the current text comes back with conflict set."""
        folder = self.folder(doc)
        draft = folder / "draft.md"
        if stamp is not None and stamp != self._stamp(draft):
            return self.get(doc) | {"conflict": True}
        self._write(draft, markdown)
        meta = self._meta(folder)
        if title is not None or style is not None:
            if style is not None and style and not STYLE.match(style):
                raise DocumentError("a citation style is named like 'nature' or 'apa' (letters, digits, hyphens)")
            meta |= {k: v for k, v in (("title", title), ("style", style)) if v is not None}
            self._write(folder / "document.json", json.dumps(meta, indent=2) + "\n")
        return {"id": doc, "stamp": self._stamp(draft), "conflict": False, **meta}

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
            citekey = figure_id.split("#")[0]
            caption = f"{row['label'] or figure_id} of {row['cite']}, reproduced [@{citekey}#{figure_id.split('#')[1]}]."
            return {"file": f"figures/{target.name}", "markdown": f"![{caption}](figures/{target.name})", "from": figure_id}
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
        return {"file": f"figures/{target.name}", "markdown": f"![Figure caption](figures/{target.name})", "from": "upload"}

    # -- checking the draft against the corpus
    def check(self, doc: str) -> dict:
        """Each sentence of the draft against the corpus. A cited sentence is scored against the passage or the paper it
        cites; an uncited one gets the closest passage, as a suggestion. Scores are the reranker's relevance (0-1), and
        the cutoff is the calibrated one. This retrieves and scores; whether a passage supports a sentence is for the
        author to judge by reading it."""
        folder = self.folder(doc)
        text = (folder / "draft.md").read_text(encoding="utf-8")
        conn = self.kb.conn()
        cutoff_row = conn.execute("SELECT value FROM meta WHERE key = 'novelty_cutoff'").fetchone()
        cutoff = float(cutoff_row[0]) if cutoff_row else 0.5
        corpus = {r[0] for r in conn.execute("SELECT citekey FROM papers")}
        refs = {r.get("id") for r in self._refs(folder)}
        out, in_code = [], False
        for block in re.split(r"\n\s*\n", text):
            first = block.lstrip().split("\n", 1)[0]
            if re.match(r"(```|~~~)", first):
                in_code = not in_code if block.count("```") % 2 or block.count("~~~") % 2 else in_code
                continue
            if in_code or re.match(r"(#{1,6}\s|!\[|\||:::|<!--|---\s*$)", first):
                continue
            previous = ""
            for raw in _sentences(GROUP.sub(lambda m: f" {m.group(0)}", block)):
                cited = citations(raw)
                plain = " ".join(GROUP.sub("", CITATION.sub("", raw)).split())
                plain = re.sub(r"\s+([.,;:])", r"\1", re.sub(r"[*_`]|\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", plain))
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
        """Write exports/<doc>.docx (and .pdf through Word). Returns the file and anything Pandoc warned about."""
        if fmt not in ("docx", "pdf"):
            raise DocumentError("export to docx or pdf")
        exe = pandoc()
        if exe is None:
            raise DocumentError("Pandoc is not installed, and it does the conversion to Word (https://pandoc.org/installing.html)", 501)
        folder = self.folder(doc)
        meta = self._meta(folder)
        text = (folder / "draft.md").read_text(encoding="utf-8")
        corpus = {r[0] for r in connect(self.wiki.db_path).execute("SELECT citekey FROM papers")}
        have = {r.get("id") for r in self._refs(folder)}
        for key in sorted({k for k, _ in citations(text)} - have):
            if key in corpus:  # cited by hand, by citekey: add its entry
                self.cite(doc, citekey=key)
        (folder / "exports").mkdir(exist_ok=True)
        prepared = folder / "exports" / "_draft.md"
        self._write(prepared, without_passages(text))
        out = folder / "exports" / f"{doc}.docx"
        cmd = [exe, str(prepared), "--from", "markdown", "--to", "docx", "--output", str(out), "--citeproc",
               "--bibliography", str(folder / "refs.json"), "--resource-path", str(folder),
               "--metadata", "link-citations=true", "--metadata", "reference-section-title=References"]
        style = self._style_file(meta.get("style", ""))
        if style:
            cmd += ["--csl", str(style)]
        if meta.get("template") and Path(meta["template"]).is_file():
            cmd += ["--reference-doc", meta["template"]]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, cwd=str(folder),
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        finally:
            prepared.unlink(missing_ok=True)
        if done.returncode != 0 or not out.is_file():
            raise DocumentError(f"Pandoc could not write the document: {done.stderr.strip()[:600]}", 500)
        warnings = [line.strip() for line in done.stderr.splitlines() if line.strip()]
        if fmt == "pdf":
            out = self._pdf_through_word(out)
        return {"file": str(out), "name": out.name, "warnings": warnings}

    @staticmethod
    def _pdf_through_word(docx: Path) -> Path:
        """The PDF Word itself makes from the .docx, so the pages are the ones Word would print."""
        if os.name != "nt":
            raise DocumentError("PDF export goes through Microsoft Word, which this system does not have", 501)
        pdf = docx.with_suffix(".pdf")
        pdf.unlink(missing_ok=True)
        script = ("$ErrorActionPreference = 'Stop'; $word = New-Object -ComObject Word.Application; $word.Visible = $false; "
                  "$word.DisplayAlerts = 0; try { $doc = $word.Documents.Open($args[0], $false, $true); "
                  "$doc.ExportAsFixedFormat($args[1], 17); $doc.Close($false) } finally { $word.Quit() }")
        shell = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        try:
            done = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", f"& {{ {script} }}", str(docx), str(pdf)],
                                  capture_output=True, text=True, timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DocumentError(f"Word did not produce the PDF ({type(exc).__name__}); the .docx is at {docx}", 500)
        if done.returncode != 0 or not pdf.is_file():
            raise DocumentError(f"Word did not produce the PDF: {(done.stderr or done.stdout).strip()[:400]}; the .docx is at {docx}", 500)
        return pdf

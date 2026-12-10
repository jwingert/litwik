"""A member's documents written on a lab server wiki: the member's own documents folder, with the corpus read from the
server.

`LabDocuments` is `Documents` (documents.py) for a lab server wiki of `litwik connect` (remote.py). The documents are
the member's, in config.documents_root(), and are written only as `Documents` writes them. What a document reads of the
corpus comes from the server with the member's token: a paper's record to cite it (papers/<citekey>), a work
(works/<work>), a figure and its image (figure, figure/image), the corpus's citekeys (writer_corpus), passages for a
claim (writer_support) and the scoring of cited and uncited sentences (writer_check). Nothing is written on the
server, and nothing of the corpus is kept on this computer: the Wiki this class works with names a database
(writer-cache/none.sqlite) that is never created.

A server that cannot be reached (or that refuses) makes the call that needed it fail with DocumentError 502, raised
before anything is written, so a retry fixes it. Opening, editing and exporting a document never need the server: an
edit that cites nothing new asks it nothing, and an export made while it is away leaves citations not yet in
refs.json as they are written, with a warning.

One LabDocuments is shared by the threads of the service, so it keeps no state of a call on the object."""
from __future__ import annotations

import re
import urllib.parse
from collections.abc import Mapping
from pathlib import Path

from . import config, remote, richdoc
from .config import Wiki
from .documents import Documents, DocumentError

# the image types a lab server's figure may have, with the file extension it is saved under
FIGURE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp",
                "image/tiff": ".tif", "image/svg+xml": ".svg"}


class _Unreachable(DocumentError):
    """A lab server wiki that could not be read (remote.Unreachable, or a tool's error): status 502."""


class LabDocuments(Documents):
    """The member's documents, with the corpus of the lab server wiki `context` (remote.context_of). `wikis` are the
    service's local wikis: a citation from one of them is read there, as `Documents` reads it."""

    def __init__(self, context: remote.RemoteContext, wikis: Mapping[str, Wiki] | None = None):
        self.context = context
        cache = config.home() / "remotes" / context.alias / "writer-cache"
        wiki = Wiki(name=context.alias, title=context.alias, root=cache, config_path=cache / "wiki.toml", kb_dir=cache,
                    db_path=cache / "none.sqlite", hf_home=cache / "hf", embed_model="", rerank_model="",
                    documents_dir=config.documents_root(), read_only=True)
        super().__init__(wiki, wikis)

    # -- the server
    def _failed(self, reason: str) -> DocumentError:
        return _Unreachable(f"the lab server wiki {self.context.alias}: {reason}; editing and export still work", 502)

    def _get_json(self, rest: str, params: dict | None = None) -> object:
        try:
            return remote.get_json(self.context, rest, params)
        except remote.Unreachable as exc:
            raise self._failed(str(exc)) from None

    # -- the corpus, read from the server
    def _paper(self, citekey: str) -> dict | None:
        got = self._get_json(f"papers/{urllib.parse.quote(citekey, safe='')}")
        return got if isinstance(got, dict) and "error" not in got else None

    def _work(self, work: str) -> dict | None:
        got = self._get_json(f"works/{urllib.parse.quote(work, safe='')}")
        return got if isinstance(got, dict) and "error" not in got else None

    def _corpus_or_reason(self) -> tuple[set[str], str]:
        """The citekeys of the server's corpus (writer_corpus), and "" ; or no citekeys and why they could not be read."""
        try:
            got = remote.call(self.context, "writer_corpus", {})
        except ValueError as exc:
            return set(), str(exc)
        if isinstance(got, dict) and "error" in got:
            return set(), str(got["error"])
        keys = got.get("citekeys") if isinstance(got, dict) else None
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            return set(), "its answer to writer_corpus could not be read"
        if isinstance(got.get("cutoff"), (int, float)) and not isinstance(got["cutoff"], bool):
            Documents._lab_cutoffs[self.context.alias] = float(got["cutoff"])
        return set(keys), ""

    def _corpus(self) -> set[str]:
        return self._corpus_or_reason()[0]

    def _docx(self, doc: str, folder: Path, root: richdoc.Node, out: Path, anchors: bool = False,
              corpus: set[str] | None = None) -> list[str]:
        reason = ""
        if corpus is None:  # the server is asked only when a cited key is not yet in refs.json: export needs no server
            have = {r.get("id") for r in self._refs(folder)}
            if {k for g in richdoc.citation_groups(root) for k, _ in g} - have:
                corpus, reason = self._corpus_or_reason()
            else:
                corpus = set()
        warnings = super()._docx(doc, folder, root, out, anchors, corpus=corpus)
        if reason:
            have = {r.get("id") for r in self._refs(folder)}
            if {k for g in richdoc.citation_groups(root) for k, _ in g} - have:
                warnings.insert(0, f"the lab server wiki {self.context.alias}: {reason}, so citations not yet in refs.json "
                                   f"were left as written")
        return warnings

    def _refuse_clash(self, doc: str, folder: Path, meta: dict, inserted) -> None:
        """As `Documents`, with the corpus read from the server; a server that cannot be read skips the guard, so an
        edit never needs it."""
        try:
            super()._refuse_clash(doc, folder, meta, inserted)
        except _Unreachable:
            return

    def _figure(self, figure_id: str) -> tuple[bytes, str, str]:
        found = self._get_json("figure", {"id": figure_id})
        if not isinstance(found, dict) or not found.get("has_image"):
            raise DocumentError(f"no image on disk for {figure_id}", 404)
        try:
            image = remote.get_bytes(self.context, "figure/image", {"id": figure_id})
        except remote.Unreachable as exc:
            raise self._failed(str(exc)) from None
        if image is None:
            raise DocumentError(f"no image on disk for {figure_id}", 404)
        data, media = image[0], image[1].split(";")[0].strip().lower()
        if media not in FIGURE_TYPES:
            raise DocumentError(f"the lab server sent a figure of type {media}", 502)
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", figure_id).strip("-.") + FIGURE_TYPES[media]
        return data, name, f"{found.get('label') or figure_id} of {found.get('cite')}, reproduced."

    def _cutoff_now(self) -> float:
        return Documents._lab_cutoffs.get(self.context.alias, 0.5)

    # -- checking and support, scored on the server
    def _own_source(self) -> dict | None:
        return None  # no knowledge base on this computer: this wiki's citations go to its server (Documents.check)

    def _suggest_batch(self, items: list[dict]) -> list[dict | None]:
        # never called: with no own source, Documents.check sends uncited sentences in its writer_check batches
        # with suggest: true
        return [None for _ in items]

    def support(self, doc: str, claim: str, k: int = 8) -> dict:
        claim = " ".join(str(claim).split())
        if len(claim.split()) < 3:
            raise DocumentError("select a claim of at least a few words")
        folder = self.folder(doc)
        meta = self._meta(folder)
        listed = sorted({str(r.get("citekey") or r.get("id")) for r in self._refs(folder)
                         if self.wiki_of(r, meta) == self.wiki.name and (r.get("citekey") or r.get("id"))})
        got = self._writer_tool(self.context.alias, "writer_support", {"claim": claim, "k": k, "listed": listed})
        return {"claim": claim, "cutoff": got["cutoff"], "passages": got.get("passages") or [], "works": got.get("works") or []}

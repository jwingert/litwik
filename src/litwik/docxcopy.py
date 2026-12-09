"""The .docx copy a document keeps by itself: exports/<doc>.docx, rebuilt from the draft without pressing Download.

A document opts in with the `docx_copy` switch (document.json "docx_copy": true). The copy follows the draft and the
document's settings (document.json: citation style, page setup): its stamp (`stamp`) is the newer modification time of
draft.html and document.json. The copy is rebuilt once that stamp is 30 s old (QUIET_S), so it is never built while
someone is typing or changing settings, and it is looked at every 10 s (EVERY). A copy whose modification time is the
stamp or later is current (Documents.export stamps the copy with `stamp`). A rebuild whose export returned warnings
(something left out of the copy) keeps them in WARNINGS; the state is then "warnings" instead of "current". Every
successful .docx export records its warnings there (`record`), a Download included, so the state describes the file on
disk whoever wrote it.

A copy open in Word or LibreOffice is never replaced: Word keeps an owner file beside it (~$<name>, with the first one
or two letters of the name dropped for longer names), LibreOffice a lock file (.~lock.<name>#). While one is there,
the copy is left as it is and tried again at a later look.

The copier runs only in the service `litwik service` starts (service.create_app with docx_copies=True); an app made by a
test or by `litwik serve` keeps no copy.
"""
from __future__ import annotations

import sys
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .documents import Documents

QUIET_S = 30.0  # the draft must be this long unchanged before its copy is rebuilt
EVERY = 10.0  # seconds between looks

# folder path → "open" (the copy was open in Word or LibreOffice) or the text of the error of the last rebuild
ERRORS: dict[str, str] = {}
# folder path → (the copy's st_mtime_ns after the rebuild, the warnings the rebuild's export returned)
WARNINGS: dict[str, tuple[int, list[str]]] = {}


def stamp(folder: Path) -> int:
    """The time the copy follows: the newer st_mtime_ns of draft.html and document.json (a missing document.json is 0)."""
    meta = folder / "document.json"
    return max((folder / "draft.html").stat().st_mtime_ns, meta.stat().st_mtime_ns if meta.is_file() else 0)


def record(folder: Path, out: Path, warnings: list[str]) -> None:
    """Keep the warnings of the export that just wrote `out` (the copy's time with them), or forget them when there are
    none. Documents.export calls it after every .docx it puts in place."""
    if warnings:
        WARNINGS[str(folder)] = (out.stat().st_mtime_ns, list(warnings))
    else:
        WARNINGS.pop(str(folder), None)


def owner_file(out: Path) -> Path | None:
    """The file Word or LibreOffice keeps beside `out` while it has `out` open; None when there is none."""
    name = out.name
    for candidate in (out.parent / f"~${name}", out.parent / f"~${name[1:]}", out.parent / f"~${name[2:]}",  # Word
                      out.parent / f".~lock.{name}#"):  # LibreOffice
        if candidate.exists():
            return candidate
    return None


def state(folder: Path, meta: dict) -> str:
    """The copy's state for the editor: off, open, current, warnings, failed or waiting. Never fails: a document read
    does not fail over its copy."""
    if meta.get("docx_copy") is not True:
        return "off"
    out = folder / "exports" / f"{folder.name}.docx"
    try:
        if owner_file(out) is not None:
            return "open"
        if out.is_file() and (copied := out.stat().st_mtime_ns) >= stamp(folder):
            held = WARNINGS.get(str(folder))
            if held is not None and held[0] == copied:
                return "warnings"
            return "current"  # a copy made current by Download counts, whatever ERRORS holds
    except OSError:
        return "waiting"
    if ERRORS.get(str(folder)) == "open":
        return "open"
    if str(folder) in ERRORS:
        return "failed"
    return "waiting"


class Copier:
    """Rebuilds the switched-on documents' copies. `docs` is the service's own mapping of wiki name → Documents, read
    at each look, so a wiki adopted later counts. `start` looks every `every` seconds on a thread of its own.
    `lookup(name)` gives the Documents of a wiki that is not in `docs` (a lab server wiki's labdocs.LabDocuments), or
    None: a document written on it is exported by it when its folder is the same."""

    def __init__(self, docs: Mapping[str, Documents], every: float = EVERY, lookup=None):
        self.docs, self.every, self.lookup = docs, every, lookup
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="litwik-docx-copy", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.every):
            try:
                self.look()
            except Exception as exc:  # one look that fails must not end the copying
                print(f"  docx copy look failed: {exc}", file=sys.stderr, flush=True)

    def look(self, now: float | None = None) -> list[str]:
        """One look at every served documents folder. Gives the names of the documents whose copy was rebuilt."""
        from .documents import SLUG, DocumentError, Documents

        if now is None:
            now = time.time()
        by_root: dict[Path, list[tuple[str, Documents]]] = {}
        for name, d in list(self.docs.items()):  # a wiki kept after a failed reload can hold an older root
            by_root.setdefault(d.root, []).append((name, d))
        made: list[str] = []
        for root, served in by_root.items():
            if not root.is_dir():
                continue
            for folder in sorted(root.iterdir()):
                if not SLUG.match(folder.name):
                    continue
                try:
                    if not (folder / "draft.html").is_file():
                        continue
                    try:
                        meta = Documents._json(folder, "document.json", dict, "a JSON object")
                    except DocumentError:
                        continue  # unreadable: skipped, never written
                    if meta is None or meta.get("docx_copy") is not True:
                        continue
                    out = folder / "exports" / f"{folder.name}.docx"
                    stamped = stamp(folder)
                    if out.is_file() and stamped <= out.stat().st_mtime_ns:
                        ERRORS.pop(str(folder), None)
                        continue
                    if now - stamped / 1e9 < QUIET_S:
                        continue
                    if owner_file(out) is not None:
                        ERRORS[str(folder)] = "open"
                        continue
                    wiki = meta.get("wiki")
                    exporter = next((d for name, d in served if isinstance(wiki, str) and name == wiki), None)
                    if exporter is None and isinstance(wiki, str) and self.lookup is not None:
                        found = self.lookup(wiki)  # a lab server wiki's documents, when they are kept in this folder
                        exporter = found if found is not None and found.root == root else None
                    if exporter is None:
                        exporter = served[0][1]

                    def check(path: Path) -> None:
                        if owner_file(path) is not None:
                            raise PermissionError(f"{path.name} is open in Word or LibreOffice")

                    try:
                        result = exporter.export(folder.name, unless_open=check)
                    except PermissionError:
                        ERRORS[str(folder)] = "open"
                        continue
                    ERRORS.pop(str(folder), None)
                    warnings = list(result.get("warnings") or []) if isinstance(result, dict) else []
                    record(folder, out, warnings)  # export() records too; a spy standing in for it does not
                    if warnings:
                        print(f"  docx copy of {folder.name} has warnings: {'; '.join(warnings)}", file=sys.stderr, flush=True)
                    made.append(folder.name)
                except Exception as exc:  # OSError included: one document's failure never stops the look
                    ERRORS[str(folder)] = str(exc)
                    print(f"  docx copy of {folder.name} failed: {exc}", file=sys.stderr, flush=True)
        return made

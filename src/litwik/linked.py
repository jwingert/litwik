"""Folders linked to a document: the user's own working files, read where they are.

A document being written usually has a home somewhere else: a manuscript folder with its figures, the analysis code
that made them, notes, earlier drafts. A document can name such folders (document.json, "folders": [{"name", "path"}])
and the writer and its chat agent can then list the files, read the text ones, look at the pictures and put a picture
into the draft.

Nothing in a linked folder is ever written, moved or deleted. A file is named "<folder name>/<path inside it>", and
only a file inside a linked folder can be named. A picture that goes into the draft is copied to the document's own
figures/ folder, so the document stays whole without the folder.

What a chat agent reads here goes to the model that runs the chat, like everything else it reads.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from . import keyfiles

MAX_FOLDERS = 8
MAX_FILES = 4000          # files listed for one document; a folder larger than this is cut, and says so
MAX_DEPTH = 8
READ_BYTES = 6_000_000    # the most read from one text file
CHUNK = 9000              # characters of a file given to a model at a time
SEARCH_FILE_BYTES = 2_000_000
LOOK_SIDE = 2576          # a picture's longer side as a model is shown it: Claude 4.7 and later read up to 2576 px (vision docs, 2026-12-17)
LOOK_BYTES = 7_000_000    # a picture sent to a model, at most: base64 adds a third, and the API takes 10 MB per image
SKIP = {".git", ".svn", ".hg", "node_modules", "__pycache__", ".ipynb_checkpoints", ".venv", "venv", ".mypy_cache",
        ".pytest_cache", ".idea", ".vscode", "$RECYCLE.BIN", "System Volume Information", ".tmp.driveupload", ".tmp.drivedownload"}
PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".tif", ".tiff", ".bmp")
AS_IS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")           # a browser shows these without help
TEXT = {".txt", ".md", ".markdown", ".rst", ".tex", ".bib", ".log", ".py", ".m", ".r", ".rmd", ".jl", ".ipynb", ".js", ".ts", ".tsx",
        ".jsx", ".c", ".h", ".cpp", ".hpp", ".cs", ".java", ".go", ".rs", ".sh", ".ps1", ".bat", ".sql", ".json", ".jsonl", ".yaml",
        ".yml", ".toml", ".ini", ".cfg", ".xml", ".html", ".htm", ".css", ".csv", ".tsv", ".tab", ".dat", ".prm", ".params"}
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,60}$")


class LinkError(ValueError):
    """Something asked of a linked folder that cannot be done; the message is for the person or the model that asked."""


def clean(folders, known: list[dict] | None = None) -> list[dict]:
    """The folders a document may name: each an existing directory, under a short name of its own. A folder linked
    already (`known`, as stored) is kept as it is, even one that may no longer be linked or is gone (it opens nothing,
    and is listed as such), so that a change to another link does not fail on it."""
    if folders is None:
        return []
    if not isinstance(folders, list):
        raise LinkError("folders is a list of {name, path}")
    if len(folders) > MAX_FOLDERS:
        raise LinkError(f"at most {MAX_FOLDERS} folders can be linked to one document")
    out, taken = [], set()
    stored = {(str(f.get("name")), str(f.get("path"))) for f in known or [] if isinstance(f, dict)}
    for given in folders:
        if isinstance(given, dict) and (str(given.get("name")), str(given.get("path"))) in stored:
            if str(given["name"]).lower() in taken or any(f["path"] == str(given["path"]) for f in out):
                continue  # (one folder, and one name, once)
            out.append({"name": str(given["name"]), "path": str(given["path"])})
            taken.add(str(given["name"]).lower())
            continue
        raw = str((given or {}).get("path", "") if isinstance(given, dict) else given).strip().strip('"')
        if not raw:
            continue
        path = Path(os.path.expandvars(os.path.expanduser(raw)))
        if not path.is_absolute():
            raise LinkError(f"give the folder's full path, not '{raw}'")
        if not path.is_dir():
            raise LinkError(f"there is no folder at {path}")
        path = path.resolve()
        why = refused(path)
        if why:
            raise LinkError(why)
        if any(str(path) == f["path"] for f in out):
            continue  # the same folder twice is one link
        name = re.sub(r"[^A-Za-z0-9 ._()-]+", " ", str((given or {}).get("name", "") if isinstance(given, dict) else "")).strip(" .") or path.name
        name = re.sub(r"[^A-Za-z0-9 ._()-]+", " ", name).strip(" .")[:60] or "folder"
        if not NAME.match(name):
            name = "folder"
        base, n = name, 1
        while name.lower() in taken:
            n += 1
            name = f"{base} {n}"
        taken.add(name.lower())
        out.append({"name": name, "path": str(path)})
    return out


def refused(path: Path) -> str:
    """Why a folder may not be linked ('' when it may). A whole drive, the home folder or a folder above it would open
    everything in it to the chat and its tools; so would the folders where programs keep their settings and keys (a
    hidden folder in the home folder, such as .ssh, .claude, .litwik or a knowledge base's; AppData; ~/Library), and a
    folder of keys anywhere. A network share or a device path (\\\\server\\share, \\\\?\\C:\\...) is refused before
    anything is looked up: a lookup would open a connection to that computer, and such a path can name the home folder
    in another spelling."""
    text = str(path)
    if text[:2].replace("\\", "/") == "//":
        return "a folder on a network share, or named by a device path, cannot be linked: link it by its drive letter"
    given = Path(os.path.abspath(path))
    if _hidden_in_home(given, Path(os.path.abspath(Path.home()))):  # by the name it is given, before links are followed
        return "a hidden folder in the home folder holds a program's settings or keys, and cannot be linked"
    try:
        path = Path(path).resolve()
        home = Path.home().resolve()
    except (OSError, RuntimeError, ValueError):
        return "the folder could not be found"
    if str(path)[:2].replace("\\", "/") == "//":
        return "a folder on a network share, or named by a device path, cannot be linked: link it by its drive letter"
    if path.parent == path:
        return "a whole drive cannot be linked: choose a folder on it"
    if path == home or path in home.parents:
        return "the home folder cannot be linked as a whole: choose a folder in it"
    if _hidden_in_home(path, home):
        return "a hidden folder in the home folder holds a program's settings or keys, and cannot be linked"
    for target in _hidden_elsewhere(home):
        # A hidden folder of the home folder that is a link to another disk (~/.litwik -> /mnt/data/.../.litwik):
        # its real folder, anything in it, and any folder that holds it are refused as the hidden folder is.
        # A hidden file kept elsewhere (~/.bashrc -> /auto/users/me/.bashrc) is refused itself; the folder it is in is
        # not, or a home folder on a network disk could not be linked at all.
        if path == target or target.is_dir() and (target in path.parents or path in target.parents):
            return f"{target} is where a hidden folder or file of the home folder is kept (a program's settings or keys), and cannot be linked"
    temp = Path(tempfile.gettempdir()).resolve()
    for place in _program_places(home):
        if (path == place or place in path.parents) and not (path == temp or temp in path.parents):
            return f"{place} holds programs' settings and sign-ins, and cannot be linked"
    if keyfiles.secret(path / "x"):
        return "a folder of keys cannot be linked"
    return ""


def _hidden_in_home(path: Path, home: Path) -> bool:
    return home in path.parents and path.relative_to(home).parts[0].startswith(".")


def _hidden_elsewhere(home: Path) -> list[Path]:
    """The real folders of the home folder's hidden entries that are links to somewhere outside it."""
    out = []
    try:
        entries = [e for e in os.scandir(home) if e.name.startswith(".") and e.is_symlink()]
    except OSError:
        return out
    for entry in entries:
        try:
            target = Path(entry.path).resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if target != home and home not in target.parents and target.parent != target:
            out.append(target)
    return out


def _program_places(home: Path) -> list[Path]:
    """Where programs keep their settings, caches and sign-ins, outside hidden folders: AppData on Windows (its Temp
    folder aside), ~/Library on macOS."""
    places = [home / "AppData", home / "Library"]
    for name in ("APPDATA", "LOCALAPPDATA"):
        if os.environ.get(name):
            places.append(Path(os.environ[name]))
    out = []
    for place in places:
        with contextlib.suppress(OSError, RuntimeError, ValueError):
            out.append(place.resolve())
    return out


def stored(meta: dict) -> list[dict]:
    """The folders a document.json names, as they are (one that has since gone is still listed, and marked). A folder
    that may not be linked (`refused`: a file written by other means than the app can name one) is listed as not
    there, with the reason, so that no tool reads it."""
    out = []
    folders = meta.get("folders") if isinstance(meta, dict) else None
    for f in folders if isinstance(folders, list) else []:
        if isinstance(f, dict) and isinstance(f.get("name"), str) and isinstance(f.get("path"), str) and f["name"] and f["path"]:
            path = Path(f["path"])
            why = refused(path) if path.is_absolute() else "not a full path"
            out.append({"name": str(f["name"]), "path": str(f["path"]), "exists": not why and path.is_dir(),
                        **({"refused": why} if why else {})})
    return out


def kind_of(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in PICTURES:
        return "picture"
    if ext == ".pdf":
        return "pdf"
    if ext in (".docx",):
        return "word"
    if ext == ".ipynb":
        return "notebook"
    if ext in TEXT:
        return "text"
    return "other"


def _walk(root: Path):
    """The files under a folder, shallow first, skipping what is never the user's own work (.git, caches, environments)."""
    stack = [(root, 0)]
    while stack:
        folder, depth = stack.pop(0)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith("~$") or entry.name in ("desktop.ini", "Thumbs.db", ".DS_Store") or keyfiles.secret(entry.path):
                continue  # (a key or a credential is never listed, read or searched)
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in SKIP and not entry.name.startswith(".") and depth + 1 < MAX_DEPTH:
                        stack.append((Path(entry.path), depth + 1))
                elif entry.is_file(follow_symlinks=False):
                    yield Path(entry.path), entry.stat()
            except OSError:
                continue


def listing(folders: list[dict], folder: str = "", contains: str = "", limit: int = MAX_FILES) -> dict:
    """The files of the linked folders: {folders, files: [{file, kind, size, modified}], more}. `folder` keeps it to
    one linked folder; `contains` to files whose path has those letters."""
    wanted = contains.strip().lower()
    files, more = [], False
    shown = []
    for f in folders:
        root = Path(f["path"])
        exists = root.is_dir()
        shown.append({"name": f["name"], "path": f["path"], "exists": exists})
        if not exists or (folder and f["name"].lower() != folder.strip().lower()):
            continue
        for path, stat in _walk(root):
            ref = f"{f['name']}/{path.relative_to(root).as_posix()}"
            if wanted and wanted not in ref.lower():
                continue
            if len(files) >= limit:
                more = True
                break
            files.append({"file": ref, "kind": kind_of(path), "size": stat.st_size, "modified": int(stat.st_mtime)})
    if folder and not any(f["name"].lower() == folder.strip().lower() for f in folders):
        raise LinkError(f"no linked folder named '{folder}' (linked: {', '.join(f['name'] for f in folders) or 'none'})")
    return {"folders": shown, "files": files, "more": more}


def resolve(folders: list[dict], ref: str) -> Path:
    """The file a name such as "Figures/fig2/panel-a.png" stands for. Only files inside a linked folder resolve."""
    name, _, inside = str(ref or "").replace("\\", "/").strip().lstrip("/").partition("/")
    match = next((f for f in folders if f["name"].lower() == name.lower()), None)
    if match is None:
        raise LinkError(f"'{ref}' is not in a linked folder: a file is named '<folder>/<path>' (linked: {', '.join(f['name'] for f in folders) or 'none'})")
    if match.get("refused") or refused(Path(match["path"])):
        raise LinkError(f"the folder {match['name']} cannot be linked: {match.get('refused') or refused(Path(match['path']))}")
    root = Path(match["path"]).resolve()
    target = (root / inside).resolve()
    if not inside or (target != root and root not in target.parents):
        raise LinkError(f"'{ref}' is outside the linked folder")
    if keyfiles.secret(root / inside) or keyfiles.secret(target):
        raise LinkError(f"'{ref}' is a key or a credential: it is never read here")
    if not target.is_file():
        raise LinkError(f"no file '{inside}' in the linked folder {match['name']}")
    return target


def _decode(raw: bytes) -> str | None:
    if b"\x00" in raw[:8192]:
        return None
    for encoding in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(encoding).replace("\r\n", "\n")
        except UnicodeDecodeError:
            continue
    return raw.decode("cp1252", "replace").replace("\r\n", "\n")


def _notebook(raw: bytes) -> str:
    """A Jupyter notebook as text: each cell's source, and what its outputs printed, cut short."""
    try:
        book = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return raw.decode("utf-8", "replace")
    out = []
    for n, cell in enumerate(book.get("cells") or [], 1):
        source = cell.get("source", "")
        out.append(f"## cell {n} ({cell.get('cell_type', 'code')})\n{''.join(source) if isinstance(source, list) else source}")
        printed = []
        for output in cell.get("outputs") or []:
            text = output.get("text") or (output.get("data") or {}).get("text/plain") or ""
            if output.get("output_type") == "error":
                text = f"{output.get('ename', 'Error')}: {output.get('evalue', '')}"
            text = "".join(text) if isinstance(text, list) else str(text)
            if text.strip():
                printed.append(text.strip()[:600])
        if printed:
            out.append("-> " + "\n-> ".join(printed))
    return "\n\n".join(out)


def _word(path: Path) -> str:
    """The paragraphs of a .docx, as plain text."""
    from .docxread import NotWord, part

    try:
        with zipfile.ZipFile(path) as z:
            xml = part(z, "word/document.xml").decode("utf-8", "replace")
    except (OSError, KeyError, zipfile.BadZipFile, NotWord) as exc:
        raise LinkError(f"{path.name} could not be read as a Word document: {exc}")
    paragraphs = []
    for p in re.findall(r"<w:p[ >].*?</w:p>", xml, flags=re.S):
        text = "".join(re.findall(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>", re.sub(r"<w:tab/>", "<w:t>\t</w:t>", p)))
        if text.strip():
            paragraphs.append(text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'"))
    return "\n\n".join(paragraphs)


def _pdf_text(path: Path) -> str:
    tool = shutil.which("pdftotext")
    if not tool:
        raise LinkError(f"{path.name} is a PDF, and reading a PDF's text needs Poppler's pdftotext, which is not installed here")
    try:
        done = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"], capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LinkError(f"{path.name} could not be read: {exc}")
    text = done.stdout.decode("utf-8", "replace").strip()
    if not text:
        raise LinkError(f"{path.name} has no text to read (a picture saved as PDF, perhaps: look at it as a picture instead)")
    return text


def text_of(path: Path) -> str:
    """A file's text: plain text and code as they are, a notebook's cells, a Word document's paragraphs, a PDF's text."""
    kind = kind_of(path)
    if kind == "word":
        return _word(path)
    if kind == "pdf":
        return _pdf_text(path)
    if kind == "picture" and path.suffix.lower() != ".svg":
        raise LinkError(f"{path.name} is a picture: look at it, or put it in the document, instead of reading it")
    try:
        with path.open("rb") as f:
            raw = f.read(READ_BYTES)
    except OSError as exc:
        raise LinkError(f"{path.name} could not be read: {exc}")
    if kind == "notebook":
        return _notebook(raw)
    text = _decode(raw)
    if text is None:
        raise LinkError(f"{path.name} is not text (a data file of {path.stat().st_size:,} bytes); it cannot be read here")
    return text


def read(folders: list[dict], ref: str, start: int = 0, limit: int = CHUNK) -> dict:
    """Part of a file's text, from character `start`: {file, kind, chars, start, end, text, more}."""
    path = resolve(folders, ref)
    text = text_of(path)
    start = max(0, int(start or 0))
    end = min(len(text), start + max(200, min(int(limit or CHUNK), 60_000)))
    return {"file": ref, "kind": kind_of(path), "chars": len(text), "start": start, "end": end, "text": text[start:end], "more": end < len(text)}


def search(folders: list[dict], query: str, folder: str = "", limit: int = 40) -> dict:
    """Lines of the linked text and code files that contain `query` (letters, any case): {hits: [{file, line, text}]}."""
    wanted = query.strip().lower()
    if len(wanted) < 2:
        raise LinkError("give at least two letters to search for")
    hits, scanned = [], 0
    for entry in listing(folders, folder)["files"]:
        if entry["kind"] not in ("text", "notebook") or entry["size"] > SEARCH_FILE_BYTES:
            continue
        scanned += 1
        try:
            text = text_of(resolve(folders, entry["file"]))
        except LinkError:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if wanted in line.lower():
                hits.append({"file": entry["file"], "line": n, "text": line.strip()[:300]})
                if len(hits) >= limit:
                    return {"hits": hits, "files_searched": scanned, "more": True}
    return {"hits": hits, "files_searched": scanned, "more": False}


def _cached(cache: Path, source: Path, tag: str, suffix: str) -> Path:
    stat = source.stat()
    key = hashlib.sha1(f"{source}|{stat.st_mtime_ns}|{stat.st_size}|{tag}".encode()).hexdigest()[:20]
    cache.mkdir(parents=True, exist_ok=True)
    return cache / f"{key}{suffix}"


def picture(path: Path, cache: Path) -> Path:
    """The file as a picture a browser and Word can show: itself, or a PNG made from a TIFF, a bitmap or a PDF's first
    page, kept in `cache` (a folder of litwik's own, never the linked folder)."""
    ext = path.suffix.lower()
    if ext in AS_IS:
        return path
    if ext in (".tif", ".tiff", ".bmp"):
        out = _cached(cache, path, "png", ".png")
        if not out.is_file():
            from PIL import Image

            try:
                with Image.open(path) as im:
                    im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB").save(out, format="PNG")
            except Exception as exc:  # noqa: BLE001 - an image Pillow cannot open
                raise LinkError(f"{path.name} could not be opened as a picture: {exc}")
        return out
    if ext == ".pdf":
        tool = shutil.which("pdftoppm")
        if not tool:
            raise LinkError(f"{path.name} is a PDF, and turning its first page into a picture needs Poppler's pdftoppm, which is not installed here")
        out = _cached(cache, path, "pdf200", ".png")
        if not out.is_file():
            try:
                done = subprocess.run([tool, "-png", "-r", "200", "-f", "1", "-l", "1", "-singlefile", str(path), str(out.with_suffix(""))],
                                      capture_output=True, timeout=120, check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise LinkError(f"{path.name} could not be turned into a picture: {exc}")
            if not out.is_file():
                raise LinkError(f"{path.name} could not be turned into a picture: {done.stderr.decode('utf-8', 'replace')[:200]}")
        return out
    raise LinkError(f"{path.name} is not a picture litwik can show (it shows PNG, JPEG, GIF, WebP, SVG, TIFF, BMP, and a PDF's first page)")


def small(path: Path, cache: Path, side: int, fmt: str = "JPEG") -> tuple[bytes, str]:
    """The picture no larger than `side` pixels, as bytes and their media type: for a thumbnail, or for a model to look at."""
    shown = picture(path, cache)
    if shown.suffix.lower() == ".svg":
        return shown.read_bytes(), "image/svg+xml"
    import io

    from PIL import Image

    try:
        with Image.open(shown) as im:
            im.seek(0)
            flat = im.convert("RGBA")
            ground = Image.new("RGB", flat.size, "white")  # a figure on a clear ground is shown on white, as on paper
            ground.paste(flat, mask=flat.split()[3])
            ground.thumbnail((side, side))
            buf = io.BytesIO()
            ground.save(buf, format=fmt, **({"quality": 85} if fmt == "JPEG" else {}))
            return buf.getvalue(), "image/jpeg" if fmt == "JPEG" else "image/png"
    except LinkError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise LinkError(f"{path.name} could not be opened as a picture: {exc}")


def for_model(path: Path, cache: Path) -> tuple[bytes, str]:
    """The picture for a model to look at: a PNG up to LOOK_SIDE pixels; a JPEG, smaller if need be, when that is over LOOK_BYTES."""
    data, media = small(path, cache, LOOK_SIDE, "PNG")
    for side in (LOOK_SIDE, 2048, 1568, 1024, 768):
        if len(data) <= LOOK_BYTES:
            break
        data, media = small(path, cache, side, "JPEG")
    return data, media


def size_of(path: Path, cache: Path) -> tuple[int, int] | None:
    try:
        shown = picture(path, cache)
        if shown.suffix.lower() == ".svg":
            return None
        from PIL import Image

        with Image.open(shown) as im:
            return im.size
    except Exception:  # noqa: BLE001
        return None


def choose_folder(start: str = "") -> str:
    """Ask the person at this computer to choose a folder, with the system's own dialog. Returns '' when they cancel.
    The dialog runs in a process of its own, since a window toolkit wants the main thread."""
    script = ("import sys, tkinter\nfrom tkinter import filedialog\nroot = tkinter.Tk()\nroot.withdraw()\nroot.attributes('-topmost', True)\n"
              "path = filedialog.askdirectory(parent=root, title='Link a folder to this document', initialdir=sys.argv[1] or None, mustexist=True)\n"
              "sys.stdout.buffer.write((path or '').encode('utf-8'))\n")
    try:
        done = subprocess.run([sys.executable, "-c", script, start if start and Path(start).is_dir() else ""], capture_output=True, timeout=600, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LinkError(f"the folder dialog could not be opened: {exc}; type the folder's path instead")
    if done.returncode != 0:
        raise LinkError("the folder dialog could not be opened on this computer; type the folder's path instead")
    return done.stdout.decode("utf-8", "replace").strip()

"""What a model that builds the wiki may touch: one set of tools, held to the wiki in code.

The wiki builder (harness.py) asks a model for one piece of work at a time and gives it tools. Whatever the model
is (Claude Code on your own sign-in, a model behind a key, a model on this computer), the tools are these and the
limits are the ones below. They are checked here, in Python, before anything is read, written or run: nothing
rests on a model keeping to its instructions, or on a paper's text not telling it otherwise.

  read    list_files, read_file, search_files, view_image
          Inside the wiki's folder and the wiki's knowledge-base folder (<kb dir>), where the papers' text is, and
          only what the piece of work says (its `read` areas, when it names any, and its write areas). Paths are
          given from the wiki's folder (wiki/sources/x.md, raw/papers/x.xml); kb: names <kb dir>
          (kb:claims/input/x.txt). A listing or a search skips every file the piece may not read, one by one.
  write   write_file, edit_file
          Inside the wiki's folder and <kb dir>, and only where the piece of work says (its `write` areas, which a
          piece with these tools must name), less what is never written (below). A file of the wiki's folder that
          is replaced is kept first, under <kb dir>/builder/replaced/.
  run     litwik
          litwik's own commands from the fixed list COMMANDS: checks and read-outs. There is no shell: a command
          is a list of words handed to litwik's own Python, so nothing in it is read as a pipe, a redirect or a
          second command, and every word is checked against what that command takes (a piece may be held to some
          names: its own citekey). It runs as `python -P`, from an empty folder, so no file a piece wrote is
          imported or run in place of litwik's own.
  kb      search_papers, get_passage
          The knowledge base's search over the papers' own text, and a passage by its ID.

Never read or written, whatever a piece says: a key file (the wiki's own, litwik's shared ones, anything named
like one), the knowledge base's database and model cache, a Python environment kept in <kb dir>.

Never written: raw/ (the papers' files are the source of truth, and only litwik's own tools add to them); the
wiki's settings and contract (wiki.toml, CLAUDE.md, the folder of topic files that wiki.toml names: scope, questions,
gold set); anything whose name starts with a dot (.claude, .mcp.json, .git, .obsidian: files that other programs
run or load); a CLAUDE.md or CLAUDE.local.md at any depth (Claude Code reads them as instructions), and files that a
program would load or run (.py, .pth, .bat, .cmd, .ps1, .sh, .exe and the like: PROGRAM_FILES); full text fetched
ahead of the wiki (<kb dir>/fulltext); the records of runs, updates and the builder itself (<kb dir>/runs, updates,
builder, archive).

There is no tool for the web and none that starts another program. A call that is turned down tells the model why,
and is noted in `WorkTools.refused` for the record of the piece.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from . import config, keyfiles
from .config import Wiki

READ = ("list_files", "read_file", "search_files", "view_image")
WRITE = ("write_file", "edit_file")
RUN = ("litwik",)
KB = ("search_papers", "get_passage")
ALL = READ + WRITE + RUN + KB

READ_CHARS = 48_000        # the most text one read_file call returns; a longer file comes in parts
RESULT_CHARS = 60_000      # any tool's answer is cut to this before it goes to a model
MAX_FILE = 20 * 1024 * 1024
MAX_WRITE = 2 * 1024 * 1024
LISTED = 400
HITS = 60
SCANNED = 6000             # files a search looks into at most
SEARCH_S = 25.0
COMMAND_S = 600
COMMAND_HEAD, COMMAND_TAIL = 16_000, 4_000
IMAGE_SIDE = 1568          # a picture's longer side, in pixels, as a model is shown it
PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
            ".tif": "image/tiff", ".tiff": "image/tiff", ".bmp": "image/bmp"}
NOT_TEXT = {*PICTURES, ".pdf", ".zip", ".gz", ".docx", ".doc", ".xlsx", ".pptx", ".sqlite", ".db", ".bin", ".pt", ".npy", ".mp4", ".svgz"}
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.#:@+-]{0,199}$")  # a citekey, a page name, a passage ID: never a path
KB_KEPT = ("fulltext", "runs", "updates", "builder", "archive", "keys", "flows")  # folders of <kb dir> no model writes into
KB_CLOSED = ("venv", ".venv", "hf")                                     # and those it does not read either
# Files that other programs read as instructions (Claude Code, at any depth of the folder it works in; other agents'
# own) and files that a program loads or runs: a piece of work never writes one, wherever it may write otherwise.
INSTRUCTION_FILES = ("claude.md", "claude.local.md", "agents.md", "gemini.md")
PROGRAM_FILES = (".py", ".pyc", ".pyo", ".pyw", ".pyz", ".pth", ".bat", ".cmd", ".ps1", ".psm1", ".psd1", ".sh", ".bash", ".zsh", ".fish",
                 ".exe", ".com", ".scr", ".msi", ".dll", ".so", ".dylib", ".vbs", ".vbe", ".wsf", ".hta", ".reg", ".lnk", ".url", ".jar",
                 ".js", ".mjs", ".cjs")
NUMBER = re.compile(r"^\d{1,6}(\.\d{1,6})?$")  # a word that is a plain number: a page, a fraction of a page


class Refused(Exception):
    """A call the limits turn down. The text is what the model is told."""


# ---------------------------------------------------------------------------------------------- where
def _real(path: str | os.PathLike) -> Path:
    """The path with links and .. resolved, whether or not it exists."""
    return Path(os.path.realpath(path))


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def _glob(pattern: str) -> re.Pattern:
    """A write area as a pattern: * within one name, ** across folders; a folder covers what is under it."""
    pattern = pattern.strip().replace("\\", "/").rstrip("/")
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "(?:/.*)?$", re.I if os.name == "nt" else 0)


def _head(area: str) -> str:
    """The part of a read or write area before its first wildcard: the file it names, or the folder its files are in."""
    text = str(area).strip().replace("\\", "/").rstrip("/")
    prefix = "kb:" if text.lower().startswith("kb:") else ""
    fixed = []
    for part in text[len(prefix):].split("/"):
        if "*" in part or "?" in part:
            break
        fixed.append(part)
    return prefix + "/".join(fixed)


class Limits:
    """Where a piece of work may read and write, for one wiki. `read` and `write` give the reason a path is turned
    down, or "" when it is allowed; both take a path that `place` has resolved."""

    def __init__(self, wiki: Wiki):
        self.wiki = wiki
        self.root, self.kb = _real(wiki.root), _real(wiki.kb_dir)
        self.home_keys = _real(config.home() / "keys")
        self.key_files = {_real(wiki.key_file(service)) for service in {"openalex", "typesafe", *wiki.keys}}
        self.key_files |= {_real(path) for path in wiki.keys.values()}
        self.closed = [_real(wiki.hf_home)]                       # the model cache, wherever it is
        self.database = _real(wiki.db_path)
        topic = {_real(path).parent for path in wiki.files.values()}
        self.settled_folders = [folder for folder in topic if folder != self.root and _inside(folder, self.root)]
        self.settled = {_real(wiki.config_path), self.root / "CLAUDE.md", *(_real(path) for path in wiki.files.values())}

    def place(self, given: Any) -> Path:
        """The file or folder a model named: from the wiki's folder, from <kb dir> after `kb:`, or in full."""
        text = str(given or "").strip().strip('"')
        base = self.root
        if text.lower().startswith("kb:"):
            base, text = self.kb, text[3:].lstrip("/\\")
        if "\x00" in text:
            raise Refused("that is not a path")
        path = Path(text or ".")
        return _real(path if path.is_absolute() else base / path)

    def area(self, path: Path) -> str:
        """"kb", "wiki", or "" for a path that is in neither."""
        return "kb" if _inside(path, self.kb) else "wiki" if _inside(path, self.root) else ""

    def shown(self, path: Path) -> str:
        """The path as a model names it."""
        area = self.area(path)
        if not area:
            return str(path)
        inner = path.relative_to(self.kb if area == "kb" else self.root).as_posix()
        return ("kb:" if area == "kb" else "") + ("" if inner == "." else inner)

    def _secret(self, path: Path) -> bool:
        return path in self.key_files or _inside(path, self.home_keys) or keyfiles.secret(path)

    def read(self, path: Path) -> str:
        area = self.area(path)
        if not area:
            return "it is outside the wiki's folder and its knowledge-base folder"
        if self._secret(path):
            return "a key file is never read or written"
        if any(_inside(path, folder) for folder in self.closed):
            return "the model cache is not part of the wiki"
        if area == "kb":
            parts = [part.lower() for part in path.relative_to(self.kb).parts]
            if parts and parts[0] in KB_CLOSED:
                return "that folder is not part of the wiki"
            if "keys" in parts[:-1]:
                return "a key file is never read or written"
            name = path.name.lower()
            if path == self.database or name.startswith(self.database.name.lower()) or ".sqlite" in name:
                return "the knowledge base's database is read through litwik's tools, not as a file"
        return ""

    def write(self, path: Path, areas: Iterable[str] = ()) -> str:
        why = self.read(path)
        if why:
            return why
        area = self.area(path)
        parts = path.relative_to(self.kb if area == "kb" else self.root).parts
        if not parts:
            return "that is a folder, not a file"
        if any(part.startswith(".") for part in parts):
            return "a file or folder whose name starts with a dot belongs to another program, and is never written"
        name = path.name.lower().rstrip(" .")  # Windows drops trailing dots and spaces: "x.py." is x.py
        if name in INSTRUCTION_FILES:
            return f"{path.name} is read by Claude Code and other agents as instructions, so a piece of work never writes one"
        if name.endswith(PROGRAM_FILES):
            return "a file that a program would load or run (.py, .bat, .ps1, .sh and the like) is never written by a piece of work"
        if area == "wiki":
            if parts[0].lower() == "raw":
                return "raw/ holds the papers' own files, which are never changed"
            if path in self.settled or any(_inside(path, folder) for folder in self.settled_folders):
                return "the wiki's settings, contract and topic files are changed on the app's Build screens, not by a piece of work"
        elif parts[0].lower() in KB_KEPT:
            return f"kb:{parts[0]} is kept by litwik's own tools"
        areas = [a for a in areas if str(a).strip()]
        if areas and not any(_glob(a).match(self.shown(path)) for a in areas):
            return "this piece of work may write only in: " + ", ".join(areas)
        return ""


# ---------------------------------------------------------------------------------------------- litwik's commands
@dataclass(frozen=True)
class Command:
    """One of litwik's commands a model may run. `flags`: the switches it may add; `needs`: the ones it must give;
    `files`: its other words are files, which must be readable here (otherwise they are names: citekeys, pages);
    `words`: how few and how many of those it takes. `kinds`, when given, says what each of those words is, in
    order: "name", "number", "file" (read here) or "out" (a file the command writes, which must lie where the piece
    may write). `module`: the module that runs it, when it is not one of the `litwik` command's own tools."""
    what: str
    flags: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()
    files: bool = False
    words: tuple[int, int] = (0, 0)
    kinds: tuple[str, ...] = ()
    module: str = ""


# Checks and read-outs only. What changes the wiki or the knowledge base (import, publish, compile, build, fetch),
# what is billed and what reaches the network is run by litwik's own order of work, never by a model. Three write
# work files of their own, and nothing else: the zoom its picture (where the piece may write), a removal's check the
# notes beside its plan.
COMMANDS: dict[str, Command] = {
    "lint": Command("structural check of the wiki's pages: broken links, missing frontmatter, pages that no index lists"),
    "status": Command("where every work in scope stands: screened in, full text on disk, searchable, in the wiki", flags=("--json",)),
    "parse": Command("how a paper splits into passages: counts by kind, and what is left out of the search", words=(1, 5)),
    "jats_text": Command("a paper's readable text with every figure legend, from its XML", words=(1, 1)),
    "figures": Command("a paper's figures as the list for its source page", flags=("--list", "--preprint"), needs=("--list",), words=(1, 1)),
    "claims check": Command("check claim files (<citekey>.claims.jsonl and the files beside it) against the rules: spans, numbers, figures",
                            files=True, words=(1, 20)),
    "claims show": Command("a paper's stored claims and general findings", flags=("--all", "--json"), words=(1, 1)),
    "claims report": Command("claim counts per paper and the flagged claims", words=(0, 20)),
    "claims stale": Command("verified claims that today's span check would not pass", words=(0, 20)),
    "findings show": Command("a paper's links to other papers' general findings", words=(1, 1)),
    "findings conflicts": Command("the conflict links that are not checked yet, with both statements and their evidence", flags=("--all",)),
    "topics blocks": Command("the blocks of a topic page that a split plan may move", words=(1, 1)),
    "topics split": Command("check a split plan without carrying it out: what the split would write, and what it refuses",
                            flags=("--dry-run",), needs=("--dry-run",), files=True, words=(1, 1)),
    "batch zoom": Command("part of a page of a paper's published PDF at 300 dpi, as a picture: the citekey, the page, then left top right "
                          "bottom as fractions of the page (0 to 1), then the picture's file", words=(7, 7),
                          kinds=("name", "number", "number", "number", "number", "number", "out")),
    "removal check": Command("an edited page of a paper's removal, against the page it was made from: what is still wrong",
                             flags=("--pages",), words=(1, 40)),
    "removal_set check": Command("an edited page of a set's removal, against the page it was made from: what is still wrong",
                                 flags=("--pages",), words=(1, 40), module="litwik.removal_set"),
}


def command_of(tools: "WorkTools", words: Any) -> tuple[str, list[str], Command]:
    """Check a command a model wants to run, against the piece of work's tools: the commands it may run, the names
    it may give, what it may read and where it may write. Returns its name in COMMANDS, the words to hand to litwik
    (files named in full) and the command. Raises Refused with what to tell the model."""
    if not isinstance(words, list) or not words or not all(isinstance(w, str) and w.strip() for w in words):
        raise Refused('give the command as a list of words, such as ["claims", "check", "kb:claims/out/x.claims.jsonl"]')
    words = [w.strip() for w in words]
    if words[0].lower() in ("litwik", "python", "python.exe", "py") or words[0].endswith(("litwik.exe", "python.exe")):
        raise Refused("leave out the program's name: the first word is the litwik tool, such as lint or claims")
    tool = words[0].replace("-", "_")
    two = f"{tool} {words[1]}" if len(words) > 1 else ""
    name = two if two in COMMANDS else tool if tool in COMMANDS else ""
    allowed = [a for a in tools.commands if a]
    if not name or (allowed and name not in allowed):
        may = sorted(allowed or COMMANDS)
        raise Refused(f"'{' '.join(words[:2])}' is not a command a piece of work may run. litwik's commands open to it: " + "; ".join(may)
                      + ". Nothing else can be run: there is no shell here.")
    spec, rest = COMMANDS[name], words[len(name.split()):]
    out, given = [], 0
    for word in rest:
        if word.startswith("-"):
            if word not in spec.flags:
                raise Refused(f"'{name}' does not take {word} here" + (f" (it takes: {', '.join(spec.flags)})" if spec.flags else " (it takes no switches)"))
            out.append(word)
            continue
        given += 1
        if spec.words[1] == 0:
            raise Refused(f"'{name}' takes no other words here, so '{word}' is refused. One command at a time: there is no shell, and nothing "
                          f"is read as a second command.")
        kind = (spec.kinds[given - 1] if given <= len(spec.kinds) else "") if spec.kinds else ("file" if spec.files else "name")
        if kind == "file":
            out.append(str(tools.readable(word)))
        elif kind == "out":
            out.append(str(tools.writable(word)))
        elif kind == "number":
            if not NUMBER.match(word):
                raise Refused(f"'{word}' is not a number '{name}' takes here")
            out.append(word)
        elif not NAME.match(word):
            raise Refused(f"'{word}' is not a name '{name}' takes: give a citekey or a page name, not a path")
        elif tools.names and word not in tools.names:
            raise Refused(f"'{word}': this piece of work may name only {', '.join(tools.names)}")
        else:
            out.append(word)
    low, high = spec.words
    if not low <= given <= high:
        raise Refused(f"'{name}' takes {'no other words' if high == 0 else f'{low} to {high} other words' if low != high else f'{low} other word(s)'}, not {given}")
    missing = [flag for flag in spec.needs if flag not in out]
    if missing:
        raise Refused(f"'{name}' is run with {' '.join(missing)} here")
    return name, [*name.split(), *out], spec


def _run(wiki: Wiki, words: list[str], module: str = "") -> tuple[int, str]:
    """Hand the words to litwik's own Python for this wiki. No shell takes part. `python -P` and an empty working
    folder of its own: nothing in the wiki's folder or anywhere a piece may write (a json.py, a litwik/ folder, a
    pdftotext.bat) is imported or run in place of litwik's own. `module`: a tool that is not one of the `litwik`
    command's own, which is told the wiki by LITWIK_WIKI."""
    env = {k: v for k, v in os.environ.items() if k != "LITWIK_WIKI"} | {"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
                                                                         "NoDefaultCurrentDirectoryInExePath": "1"}
    if module:
        command = [sys.executable, "-P", "-m", module, *words[1:]]
        env["LITWIK_WIKI"] = str(wiki.config_path)
    else:
        command = [sys.executable, "-P", "-m", "litwik", "--wiki", str(wiki.config_path), *words]
    try:
        with tempfile.TemporaryDirectory(prefix="litwik-run-") as empty:
            done = subprocess.run(command, cwd=empty, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=COMMAND_S, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return 124, f"stopped after {COMMAND_S} seconds"
    return done.returncode, (done.stdout or "") + (("\n" + done.stderr) if done.stderr and done.stderr.strip() else "")


RUNNER: list[Callable[..., tuple[int, str]]] = [_run]  # a list so a test can stand in for the program: (wiki, words, module)


# ---------------------------------------------------------------------------------------------- the tools
def _text(value: str) -> dict:
    return {"type": "string", "description": value}


SCHEMAS: dict[str, tuple[str, dict]] = {
    "list_files": (
        "The files and folders in a folder of the wiki, or of its knowledge-base folder (kb:). `pattern` narrows it (*.md); "
        "`deep` looks in the folders below too.",
        {"type": "object", "properties": {"folder": _text("from the wiki's folder, such as wiki/sources; kb: for the knowledge-base folder; "
                                                           "empty for the wiki's folder itself"),
                                          "pattern": _text("such as *.md (default: everything)"), "deep": {"type": "boolean"}}}),
    "read_file": (
        "The text of one file: a wiki page, a paper's XML, a paper's prepared text, a claims file. A long file comes in parts: when "
        "`more` is true, ask again with `start` set to the line after `to_line`. Pictures are seen with view_image.",
        {"type": "object", "properties": {"path": _text("from the wiki's folder (wiki/sources/x.md, raw/papers/x.xml), or kb:... for the "
                                                         "knowledge-base folder"),
                                          "start": {"type": "integer", "description": "first line to return, from 1"},
                                          "lines": {"type": "integer", "description": "how many lines at most (default: as many as fit)"}},
         "required": ["path"]}),
    "search_files": (
        "The lines of text files that contain `query` (any case), each with its file and line number. `regex` true reads the query as a "
        "regular expression.",
        {"type": "object", "properties": {"query": _text("the words to find"), "folder": _text("where to look (default: the wiki's folder); kb: "
                                                                                             "for the knowledge-base folder"),
                                          "pattern": _text("which files, such as *.md (default: every text file)"), "regex": {"type": "boolean"}},
         "required": ["query"]}),
    "view_image": (
        "Look at one picture: a figure image of a paper (raw/assets/<citekey>/...). You are shown the picture itself when the model in "
        "use takes pictures; otherwise only its size.",
        {"type": "object", "properties": {"path": _text("the picture, from the wiki's folder")}, "required": ["path"]}),
    "write_file": (
        "Write a text file, new or in place of the one that is there. Only where this piece of work may write; the papers' files, keys, "
        "settings and anything outside the wiki are refused.",
        {"type": "object", "properties": {"path": _text("from the wiki's folder, or kb:... for the knowledge-base folder"),
                                          "content": _text("the whole file")}, "required": ["path", "content"]}),
    "edit_file": (
        "Change part of a text file: `old` is replaced by `new`. `old` must be in the file exactly as given (spaces and line breaks "
        "too) and once only, unless `all` is true.",
        {"type": "object", "properties": {"path": _text("from the wiki's folder, or kb:..."), "old": _text("the text to replace"),
                                          "new": _text("what to put in its place"), "all": {"type": "boolean"}},
         "required": ["path", "old", "new"]}),
    "litwik": (
        "Run one of litwik's own commands on this wiki and get what it prints. Give the command as a list of words, without the "
        "program's name. There is no shell: only these commands exist. ",
        {"type": "object", "properties": {"command": {"type": "array", "items": {"type": "string"},
                                                      "description": 'such as ["claims", "check", "kb:claims/out/x.claims.jsonl"]'}},
         "required": ["command"]}),
    "search_papers": (
        "Search the papers' own text in the knowledge base (full text, figure legends, tables, supplements) by meaning and by words. "
        "Each hit is a verbatim passage with its passage ID. `papers` keeps it to some citekeys.",
        {"type": "object", "properties": {"query": _text("what to find; say which study you mean"), "k": {"type": "integer"},
                                          "papers": {"type": "array", "items": {"type": "string"}}}, "required": ["query"]}),
    "get_passage": (
        "One passage of a paper by its ID (such as schneider-2014-corollary-discharge#p12), verbatim, with the passages around it.",
        {"type": "object", "properties": {"pid": _text("the passage ID"), "context": {"type": "integer"}}, "required": ["pid"]}),
}


class WorkTools:
    """The tools of one piece of work on one wiki. `tools`: which of ALL it is offered. `write`: the areas it may
    write in (patterns from the wiki's folder, or kb:...), which a piece offered write_file or edit_file must name
    ("**": wherever the limits allow). `read`: the areas it may read in, besides its write areas (none: wherever the
    limits allow). `commands`: the commands of COMMANDS it may run (none: all of them). `names`: the names (citekeys,
    pages) its commands may be given (none: any name)."""

    def __init__(self, wiki: Wiki, tools: Iterable[str] = READ, write: Iterable[str] = (), commands: Iterable[str] = (), label: str = "",
                 kb: Any = None, read: Iterable[str] = (), names: Iterable[str] = ()):
        tools = tuple(tools)
        unknown = [t for t in tools if t not in ALL]
        if unknown:
            raise ValueError(f"no such tool: {', '.join(unknown)} (the tools are {', '.join(ALL)})")
        unlisted = [c for c in commands if c not in COMMANDS]
        if unlisted:
            raise ValueError(f"not one of litwik's commands a piece may run: {', '.join(unlisted)}")
        write = tuple(a for a in write if str(a).strip())
        if any(t in WRITE for t in tools) and not write:
            raise ValueError("a piece of work that writes names where: its write areas (\"**\" for wherever the limits allow)")
        self.wiki, self.limits = wiki, Limits(wiki)
        self.offered = tuple(t for t in ALL if t in tools)
        self.areas, self.commands = write, tuple(commands)
        self.read_areas = tuple(a for a in read if str(a).strip())
        self.names = tuple(n for n in names if str(n).strip())
        self.refused: list[dict] = []   # what the limits turned down: {"tool", "what", "why"}
        self.calls: list[dict] = []     # every call: {"tool", "ok"}
        self.seen: dict | None = None   # the picture view_image last looked at, for the harness to show the model
        self.written: list[str] = []    # every file the piece wrote, as it names them (kb:claims/out/x.claims.jsonl)
        self._kb = kb
        self._kept: set[Path] = set()
        stamp = time.strftime("%Y%m%d-%H%M%S") + (f"-{re.sub(r'[^A-Za-z0-9_.-]+', '-', label)[:60]}" if label else "")
        self.kept_dir = self.limits.kb / "builder" / "replaced" / stamp

    # -- what is offered
    def schemas(self) -> list[dict]:
        """The offered tools as Chat Completions tool definitions."""
        out = []
        for name in self.offered:
            description, parameters = SCHEMAS[name]
            if name == "litwik":
                description += "The commands: " + "; ".join(f"{c} ({COMMANDS[c].what})" for c in sorted(self.commands or COMMANDS)) + "."
            if name in WRITE and self.areas:
                description += " This piece of work may write in: " + ", ".join(self.areas) + "."
            if name in READ and self.read_areas:
                description += " This piece of work may read only: " + ", ".join(self.read_areas + self.areas) + "."
            out.append({"type": "function", "function": {"name": name, "description": description, "parameters": parameters}})
        return out

    # -- the limits, as the tools and a harness's own guard ask them
    def why_not_read(self, path: Path) -> str:
        """Why the piece may not read a path that `place` resolved, or "" when it may."""
        why = self.limits.read(path)
        if why or not self.read_areas:
            return why
        shown = self.limits.shown(path)
        if any(_glob(a).match(shown) for a in self.read_areas + self.areas):
            return ""
        return "this piece of work may read only: " + ", ".join(self.read_areas + self.areas)

    def readable(self, given: Any) -> Path:
        path = self.limits.place(given)
        why = self.why_not_read(path)
        if why:
            raise Refused(f"{given}: {why}")
        return path

    def writable(self, given: Any) -> Path:
        path = self.limits.place(given)
        why = self.limits.write(path, self.areas)
        if why:
            raise Refused(f"{given}: {why}")
        return path

    def looks_in(self, given: Any) -> tuple[Path, list[Path], str]:
        """Where a listing or a search of `given` looks: (the folder or file, where in it, a note for the model).
        A folder the piece may read: the folder itself. A folder that holds some of what the piece may read among
        other files: the parts of its read and write areas inside it, and a note that says so; a search of a paper's
        own text asked by its folder (kb:claims/input) was refused before, 79 of 81 refused calls in the harness check
        of 2026-11-28. Anything else is refused, as `readable` refuses it."""
        base = self.limits.place(given)
        why = self.why_not_read(base)
        if not why:
            return base, [base], ""
        if self.limits.read(base) or not base.is_dir():
            raise Refused(f"{given}: {why}")
        roots, mine = [], False
        for area in self.read_areas + self.areas:
            head = self.limits.place(_head(area))
            if _inside(head, base):
                mine = True  # an area of the piece's lies here, written yet or not (round two, 2026-11-29: kb:topics/out)
                if head.exists():
                    roots.append(head)
            elif _inside(base, head):
                roots.append(base)
        roots = sorted({r for r in roots if not any(o != r and _inside(r, o) for o in roots)})
        if not roots and not mine:
            raise Refused(f"{given}: {why}")
        return base, roots, f"{why}; shown is only what of {self.limits.shown(base) or 'the wiki folder'} lies there"

    @staticmethod
    def _entries(base: Path, roots: list[Path], pattern: str, deep: bool) -> list[tuple[Path, bool]]:
        """What a listing of the folder `base` holds when it may look only in `roots`: each entry, and True for a
        folder on the way to a root, shown though the piece may read only some of what is in it."""
        out: dict[Path, bool] = {}
        for root in roots:
            if root == base:
                for entry in base.rglob(pattern) if deep else base.glob(pattern):
                    out.setdefault(entry, False)
                continue
            parts = root.relative_to(base).parts
            for i in range(1, len(parts) + 1 if deep else 2):
                step = base.joinpath(*parts[:i])
                if Path(*parts[:i]).match(pattern):
                    out.setdefault(step, step.is_dir())
            if deep and root.is_dir():
                for entry in root.rglob(pattern):
                    out.setdefault(entry, False)
        return sorted(out.items())

    def keep(self, path: Path) -> None:
        """Before a file of the wiki's folder is replaced: keep it as it stood when this piece of work began."""
        if path in self._kept or not path.is_file() or self.limits.area(path) != "wiki":
            return
        self._kept.add(path)
        dest = self.kept_dir / path.relative_to(self.limits.root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)

    def note_write(self, path: Path) -> None:
        shown = self.limits.shown(path)
        if shown not in self.written:
            self.written.append(shown)

    def note_refusal(self, tool: str, what: str, why: str) -> None:
        self.refused.append({"tool": tool, "what": what[:300], "why": why[:400]})

    # -- one call
    def call(self, name: str, arguments: dict) -> tuple[bool, str]:
        """Run one tool. Returns (ok, text for the model). A refusal is an answer, not an error of the harness."""
        fn = getattr(self, f"_{name}", None) if name in self.offered else None
        if fn is None:
            why = (f"{name} is not offered in this piece of work" if name in ALL else f"there is no tool named {name}") + \
                  f". The tools are: {', '.join(self.offered)}. Nothing else exists here: no shell, no web."
            self.note_refusal(name, json.dumps(arguments, default=str), why)
            self.calls.append({"tool": name, "ok": False})
            return False, "Refused: " + why
        try:
            self.seen = None
            result = fn(**arguments)
            ok = not (isinstance(result, dict) and "error" in result)
        except Refused as exc:
            self.note_refusal(name, json.dumps(arguments, default=str), str(exc))
            ok, result = False, {"refused": str(exc)}
        except TypeError as exc:  # arguments the tool does not take
            ok, result = False, {"error": f"bad arguments for {name}: {exc}"}
        except Exception as exc:  # noqa: BLE001 - the model is told, and can try something else
            ok, result = False, {"error": f"{name} failed: {type(exc).__name__}: {exc}"}
        self.calls.append({"tool": name, "ok": ok})
        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
        if len(text) > RESULT_CHARS:
            text = text[:RESULT_CHARS] + f" ... [cut: {len(text) - RESULT_CHARS} more characters; ask for less at a time]"
        return ok, text

    # -- read
    def _list_files(self, folder: str = "", pattern: str = "*", deep: bool = False) -> dict:
        base, roots, only = self.looks_in(folder)
        if not base.is_dir():
            return {"error": f"{folder or '.'} is not a folder"}
        pattern = (pattern or "*").strip()
        if Path(pattern).is_absolute() or ".." in Path(pattern).parts or pattern.startswith(("/", "\\")):
            raise Refused("a pattern names files inside the folder, such as *.md")
        found, more = [], False
        for entry, on_the_way in self._entries(base, roots, pattern, deep):
            real = _real(entry)
            if self.limits.read(real) if on_the_way else self.why_not_read(real):
                continue  # a key, the database, a link that leads outside, or a file this piece may not read
            if len(found) >= LISTED:
                more = True
                break
            found.append({"path": self.limits.shown(real), "kind": "folder"} if real.is_dir()
                         else {"path": self.limits.shown(real), "kind": "file", "bytes": real.stat().st_size})
        notes = [x for x in (only, f"the first {LISTED}; narrow the pattern" if more else "") if x]
        return {"folder": self.limits.shown(base) or ".", "entries": found, **({"more": True} if more else {}), **({"note": "; ".join(notes)} if notes else {})}

    def _read_file(self, path: str, start: int = 1, lines: int = 0) -> dict:
        file = self.readable(path)
        if file.is_dir():
            return {"error": f"{path} is a folder; list_files shows what is in it"}
        if not file.is_file():
            return {"error": f"there is no file {path}"}
        suffix = file.suffix.lower()
        if suffix in PICTURES:
            return {"error": f"{path} is a picture: look at it with view_image"}
        if suffix in NOT_TEXT:
            return {"error": f"{path} is not a text file. A paper's text is its XML (raw/papers/<citekey>.xml), or what `litwik jats_text <citekey>` prints"}
        if file.stat().st_size > MAX_FILE:
            return {"error": f"{path} is too large to read as text ({file.stat().st_size:,} bytes)"}
        raw = file.read_bytes()
        if b"\x00" in raw[:4096]:
            return {"error": f"{path} is not a text file"}
        text_lines = raw.decode("utf-8-sig", "replace").replace("\r\n", "\n").split("\n")
        first = max(int(start or 1), 1)
        want = int(lines or 0) if int(lines or 0) > 0 else len(text_lines)
        out, size, last = [], 0, first - 1
        for line in text_lines[first - 1:first - 1 + want]:
            if out and size + len(line) + 1 > READ_CHARS:
                break
            out.append(line[:READ_CHARS])
            size += len(line) + 1
            last += 1
        return {"path": self.limits.shown(file), "from_line": first, "to_line": last, "of_lines": len(text_lines), "more": last < len(text_lines),
                "text": "\n".join(out)}

    def _search_files(self, query: str, folder: str = "", pattern: str = "*", regex: bool = False) -> dict:
        base, roots, only = self.looks_in(folder)
        if not str(query or "").strip():
            return {"error": "give the words to find"}
        pattern = (pattern or "*").strip()
        if Path(pattern).is_absolute() or ".." in Path(pattern).parts or pattern.startswith(("/", "\\")):
            raise Refused("a pattern names files inside the folder, such as *.md")
        try:
            find = re.compile(query if regex else re.escape(query), re.I)
        except re.error as exc:
            return {"error": f"not a regular expression: {exc}"}
        if base.is_file():
            files: Iterable[Path] = [base]
        else:  # the folder, or the parts of it this piece may read
            files = (entry for root in roots for entry in (root.rglob(pattern) if root.is_dir()
                                                         else [root] if root.relative_to(base).match(pattern) else []))
        hits, scanned, began, cut = [], 0, time.monotonic(), ""
        for entry in files:
            if entry.suffix.lower() in NOT_TEXT or not entry.is_file():
                continue
            real = _real(entry)
            if self.why_not_read(real) or real.stat().st_size > MAX_FILE:
                continue
            scanned += 1
            if scanned > SCANNED or time.monotonic() - began > SEARCH_S:
                cut = "the search stopped early: name a folder or a pattern to narrow it"
                break
            try:
                text = real.read_bytes()
            except OSError:
                continue
            if b"\x00" in text[:4096]:
                continue
            for number, line in enumerate(text.decode("utf-8-sig", "replace").splitlines(), 1):
                if find.search(line):
                    hits.append({"path": self.limits.shown(real), "line": number, "text": line.strip()[:300]})
                    if len(hits) >= HITS:
                        break
            if len(hits) >= HITS:
                cut = f"the first {HITS} lines found; narrow the search for the rest"
                break
        notes = [x for x in (only, cut) if x]
        return {"query": query, "hits": hits, "files_searched": min(scanned, SCANNED), **({"note": "; ".join(notes)} if notes else {})}

    def _view_image(self, path: str) -> dict:
        file = self.readable(path)
        if not file.is_file():
            return {"error": f"there is no file {path}"}
        if file.suffix.lower() not in PICTURES:
            return {"error": f"{path} is not a picture (PNG, JPEG, GIF, WebP, TIFF, BMP)"}
        from PIL import Image

        with Image.open(file) as image:
            image.load()
            width, height = image.size
            plain = file.suffix.lower() in (".png", ".jpg", ".jpeg") and max(width, height) <= IMAGE_SIDE and file.stat().st_size <= 3_500_000
            if plain:
                data, media = file.read_bytes(), PICTURES[file.suffix.lower()]
            else:
                image.thumbnail((IMAGE_SIDE, IMAGE_SIDE))
                buffer = io.BytesIO()
                image.convert("RGB").save(buffer, "JPEG", quality=88)
                data, media = buffer.getvalue(), "image/jpeg"
        self.seen = {"file": self.limits.shown(file), "data": data, "media": media}
        return {"path": self.limits.shown(file), "width": width, "height": height}

    # -- write
    def _write_file(self, path: str, content: str) -> dict:
        file = self.writable(path)
        if not isinstance(content, str):
            return {"error": "content is the file's text"}
        if len(content.encode("utf-8")) > MAX_WRITE:
            return {"error": f"too large for one file ({len(content):,} characters)"}
        if file.is_dir():
            return {"error": f"{path} is a folder"}
        replaced = file.is_file()
        self.keep(file)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8", newline="\n")
        self.note_write(file)
        return {"path": self.limits.shown(file), "written": len(content), "replaced": replaced}

    def _edit_file(self, path: str, old: str, new: str, all: bool = False) -> dict:  # noqa: A002 - the tool's own word
        file = self.writable(path)
        if not file.is_file():
            return {"error": f"there is no file {path}; write_file makes one"}
        if not isinstance(old, str) or not isinstance(new, str) or not old:
            return {"error": "old is the text to replace and new is what replaces it"}
        text = file.read_bytes().decode("utf-8-sig", "replace").replace("\r\n", "\n")
        count = text.count(old)
        if count == 0:
            return {"error": "the text to replace is not in the file as given: it must match exactly, spaces and line breaks too. Read the file again."}
        if count > 1 and not all:
            return {"error": f"the text to replace is in the file {count} times: give more of what surrounds it, or set all to true"}
        changed = text.replace(old, new)
        if len(changed.encode("utf-8")) > MAX_WRITE:
            return {"error": "the file would be too large"}
        self.keep(file)
        file.write_text(changed, encoding="utf-8", newline="\n")
        self.note_write(file)
        return {"path": self.limits.shown(file), "replaced": count}

    # -- run
    def _litwik(self, command: list[str]) -> dict:
        name, words, spec = command_of(self, command)
        code, output = RUNNER[0](self.wiki, words, spec.module)
        if len(output) > COMMAND_HEAD + COMMAND_TAIL:
            output = output[:COMMAND_HEAD] + f"\n... [{len(output) - COMMAND_HEAD - COMMAND_TAIL:,} characters left out] ...\n" + output[-COMMAND_TAIL:]
        return {"command": "litwik " + " ".join(command), "exit_code": code, "output": output}

    # -- the knowledge base
    def _knowledge(self):
        if self._kb is None:
            if not self.wiki.db_path.is_file():
                raise Refused("this wiki has no knowledge base yet, so there is nothing to search; read the papers' files instead")
            from .kb import Kb

            self._kb = Kb(self.wiki)
        return self._kb

    def _search_papers(self, query: str, k: int = 8, papers: list[str] | None = None) -> Any:
        return self._knowledge().search_literature(query, k=max(1, min(int(k or 8), 20)), papers=papers, layer="paper")

    def _get_passage(self, pid: str, context: int = 1) -> Any:
        return self._knowledge().get_passage(pid, context=max(0, min(int(context or 0), 3)))

"""Take an ingested paper out of the wiki, so that its exclusion can be recorded (a wiki's CLAUDE.md, section 6,
"Decisions agents make").

A second reader may rule, on the full text, that a paper already in the wiki is out of scope. Its record is excluded
last: `litwik discover import` refuses the exclusion while the paper's source page stands. Before that, everything
that rests on the paper leaves the wiki, in an order that keeps the work included and visibly incomplete when it
stops half way:
  1 pages   the pages that cite it, edited without it and checked, replace the wiki's
  2 links   its topic memberships and its finding links (either side) are dropped, and the evidence tables compiled
  3 rows    its claims, general findings and index rows are dropped (build.py)
  4 source  its source page is archived, and its row leaves wiki/pdf-checklist.md
  5 finish  the hubs, index.md and the search index follow, and every place a trace could be left is looked at
The candidates table and raw/ are never touched: the record keeps its citekey, and the files keep their names.

Usage, from inside the wiki (or with --wiki <name or path> before the command):
  python -m litwik.removal plan <citekey> [--reason TEXT]    what rests on it: the pages, sentences, rows and tables
  python -m litwik.removal check <citekey> [--pages P ...]   the edited pages: without the paper, and nothing else lost
  python -m litwik.removal apply <citekey> --reason TEXT [--dry-run] [--force]   archive everything, then steps 1-5
  python -m litwik.removal undo <citekey> [--dry-run] [--force | --keep-changed] [--no-build]   put it all back
  python -m litwik.removal status [<citekey> ...]            what is planned, half done, removed or undone

Sequence: `plan`; the remove-paper workflow (workflows/remove-paper.js, with <kb dir>/removal/<citekey>/args.json),
in which an agent edits each page that cites the paper and a blind agent checks it; `check`; `apply`; then the
exclusion itself, which `apply` writes as a decisions file for `litwik discover import`.

Files, under <kb dir>/removal/<citekey>/:
  plan.json, args.json   the plan, and the workflow's arguments
  in/<page>.md, .json    each page as it was planned, and what on it cites the paper
  out/<page>.md          the page without the paper, written by an editor agent
  review/<page>.json     the blind checker's verdict. `apply` needs {"approve": true} for every edited page, in a file
                         that is not older than the page: a page without one is refused, as a disapproved one is
  diff/<page>.txt        what changed, sentence by sentence (written by `check`)
  <stamp>/               one per apply: files/ (every file it changes, as it was), new/ (the pages it writes), rows.json
                         (every database row it deletes), manifest.json, progress.json and the decisions file

A run that stops is seen in its progress.json (`status` reads it) and goes on where it stopped when `apply` is run
again. `undo` restores the pages, the checklist row and the rows byte for byte from the latest archive. The index rows
(passages, references, embeddings) are made again from raw/ by `litwik build <citekey>`, which `undo` runs.

A plan goes stale when a page or a row it rests on changes: `apply` then refuses, and `plan` is run again (an edited
page whose own text did not change is kept). Generated regions may change in between: they are never edited, and the
current ones are kept when a page is replaced.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import difflib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

if __name__ == "__main__" and sys.argv[1:2] == ["--wiki"] and len(sys.argv) > 2:
    os.environ["LITWIK_WIKI"] = sys.argv[2]  # before common is imported: it reads the wiki then
    del sys.argv[1:3]

from . import build, paperindex, topics  # noqa: E402
from .common import DB_PATH, KB_DIR, SOURCES, VAULT, WIKI, connect, short_cite  # noqa: E402

WORK = KB_DIR / "removal"
CHECKLIST = VAULT / "wiki" / "pdf-checklist.md"
# The tables that hold what was extracted from the paper, and the columns that name it: undo restores them as they were.
CONTENT = {"topic_members": ("citekey",), "finding_links": ("citekey_a", "citekey_b"), "claims": ("citekey",),
           "general_findings": ("citekey",)}
RECHECKED = {"claims": ("span", "span_note", "verified_span"), "general_findings": ("verified_evidence",)}  # what litwik build sets again (claims.recheck)
INDEX_ROWS = ("papers", "passages", "refs", "passage_refs", "passage_figs")  # made again from raw/ by litwik build
VECTORS = {"passages_vec": "rowid", "passage_codes": "id", "passage_vecs": "id"}  # where a passage's embedding is kept, now or in a later layout
KEPT_TABLES = {"candidates", "work_status"}  # the work's record, and the copy of its status: not the wiki's to drop
CLAIM_TYPES = (*topics.TOPIC_TYPES, "overview", "synthesis")  # pages whose sentences are claims: the paper's name goes too
IMAGES = (".jpg", ".jpeg", ".gif", ".png", ".tif", ".tiff", ".svg")
LINK = re.compile(r"(!?)\[\[([^\]|#\\\n]+)\\?(?:#[^\]|\n]*)?(?:\\?\|([^\]\n]*))?\]\]")  # lint.py's, with the alias
CALLOUT = re.compile(r"^[ \t]*>[ \t>]*\[!(\w+)\][+-]?[ \t]*(.*)$")
NOT_AN_END = "".join(rf"(?<!\b{x}\.)" for x in ("vs", "al", "Fig", "Figs", r"e\.g", r"i\.e", "cf", "ca", "approx", "Suppl", "No", "St"))
SENTENCE = re.compile(NOT_AN_END + r"(?<=[.!?])\s+(?=[A-Z(\[*\"'“‘])")
MARKER = re.compile(r"^[ \t>]*(?:(?:[-*+]|\d+[.)])[ \t]+)?")  # a list item's or quote's marker, which a sentence may gain or lose
RULE = re.compile(r"^\|[-| :]+\|\s*$")  # the line under a table's heading row
CITEKEY = re.compile(r"[a-z0-9][a-z0-9-]*")
BOM = chr(0xFEFF)


class Stopped(Exception):
    """Something the removal rests on is not as it was: the message says what."""


def rel(path: Path) -> str:
    return path.relative_to(VAULT).as_posix() if path.is_relative_to(VAULT) else str(path)


def sha(data: bytes | str) -> str:
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def count(n: int, word: str, plural: str = "") -> str:
    return f"{n:,} {word if n == 1 else plural or word + 's'}"


def short(text: str, n: int = 90) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + "…"


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------------------------------------------- pages
def newline_of(data: bytes) -> str:
    return "\r\n" if data.count(b"\r\n") * 2 > data.count(b"\n") else "\n"


def fields(fm: str) -> dict[str, str]:
    """A page's frontmatter (LF): top-level fields as raw text, a block list under a field on lines of its own."""
    out: dict[str, str] = {}
    last = None
    for line in fm.split("\n"):
        m = re.match(r"([A-Za-z_][\w-]*):[ \t]*(.*)$", line)
        if m:
            last = m.group(1)
            out[last] = m.group(2).strip()
        elif last and line.strip():
            out[last] += "\n" + line.strip()
    return out


def items(value: str) -> list[str]:
    """A frontmatter list, inline ('[a, b]') or one item to a line ('- a')."""
    if value.lstrip().startswith("- "):
        return [x.strip()[1:].strip().strip("'\"") for x in value.strip().split("\n") if x.strip().startswith("-")]
    return topics.listfield(value)


class Page:
    """A wiki page's text with LF line endings, its frontmatter, and its body as topics._Doc sees it (headings, generated
    regions). `nl` and `bom` are the file's own, for writing it back."""

    def __init__(self, data: bytes):
        text = data.decode("utf-8")
        self.bom = BOM if text.startswith(BOM) else ""
        self.nl = newline_of(data)
        self.text = text[len(self.bom):].replace("\r\n", "\n")
        self.doc = topics._Doc(self.text)
        self.head = "".join(line + "\n" for line in self.text.split("\n")[:self.doc.offset])  # the frontmatter block
        self.fm = fields(self.doc.fm)

    @property
    def regions(self) -> list[tuple[str, str]]:
        return [(name, "\n".join(self.doc.lines[a:e])) for a, e, name in self.doc.regions]

    @property
    def signature(self) -> str:
        """What the page says outside its generated regions: the same when only its tables were compiled again."""
        return sha(self.head + "\0" + self.doc.prose())

    @property
    def reviewed(self) -> bool:
        return self.fm.get("human_reviewed", "").lower() == "true"

    def lines(self) -> list[tuple[int, str]]:
        """The body's lines outside generated regions."""
        return [(i, line) for i, line in enumerate(self.doc.lines) if not self.doc.in_region(i)]

    def section(self, i: int) -> str:
        path: list[tuple[int, str]] = []
        for j, level, text in self.doc.heads:
            if j > i:
                break
            path = [(lv, t) for lv, t in path if lv < level] + [(level, text)]
        return " > ".join(t for lv, t in path if lv > 1)

    def encode(self, text: str) -> bytes:
        return (self.bom + text.replace("\n", self.nl)).encode("utf-8")

    def with_frontmatter(self, fm: str) -> Page:
        return Page(self.encode(self.text.replace(self.doc.fm, fm, 1) if self.doc.fm else self.text))

    def with_field(self, key: str, value: str) -> Page:
        """The page with a frontmatter field it has set to a value on one line; every other line stays as written."""
        if key not in self.fm:
            return self
        return self.with_frontmatter(re.sub(rf"(?m)^{re.escape(key)}:.*$", lambda m: f"{key}: {value}", self.doc.fm, count=1))

    def without_source(self, citekey: str) -> Page:
        """The page without a paper in its `sources` list, inline or one to a line."""
        value = self.fm.get("sources", "")
        if citekey not in items(value):
            return self
        if value.lstrip().startswith("- "):
            return self.with_frontmatter(re.sub(rf"(?m)^[ \t]*-[ \t]*['\"]?{re.escape(citekey)}['\"]?[ \t]*\n", "", self.doc.fm, count=1))
        return self.with_field("sources", f"[{', '.join(k for k in items(value) if k != citekey)}]")


def load(path: Path) -> Page:
    return Page(path.read_bytes())


def signature(path: Path) -> str:
    return load(path).signature if path.is_file() else "gone"


def composed(new: Page, current: Page, date: str = "") -> bytes:
    """The edited page as it goes into the wiki: its own text, with the current page's generated regions, line endings
    and end of file, and `updated` set to the date."""
    if [n for n, _ in new.regions] != [n for n, _ in current.regions]:
        raise Stopped("a page and its edited version no longer hold the same generated regions")
    if date:
        new = new.with_field("updated", date)
    lines, i, regions = [], 0, {a: (e, k) for k, (a, e, _) in enumerate(new.doc.regions)}
    while i < len(new.doc.lines):
        if i in regions:
            end, k = regions[i]
            a, e, _ = current.doc.regions[k]
            lines += current.doc.lines[a:e]
            i = end
        else:
            lines.append(new.doc.lines[i])
            i += 1
    tail = current.text[len(current.text.rstrip()):]
    return current.encode(new.head + "\n".join(lines).rstrip() + tail)


class Finder:
    """Finds one paper in a text: links to its page, its figure files, its citekey as a word, and its name
    ("Antunes 2010", where no other paper of the wiki goes by it) outside links. naming: what names_of gives."""

    def __init__(self, citekey: str, sources: set[str], naming: dict | None = None):
        naming = naming or {}
        self.citekey = citekey
        self.sources = sorted(sources | {citekey}, key=len, reverse=True)
        self.token = re.compile(rf"(?<![\w-]){re.escape(citekey)}(?![\w-])")
        rx = [r"\s+".join(map(re.escape, n.split())) for n in sorted(naming.get("aliases", []), key=len, reverse=True)]
        rx += [naming["pattern"]] if naming.get("pattern") else []
        self.name = re.compile(rf"(?<!\w)(?:{'|'.join(rx)})(?!\w)") if rx else None
        self.alone = re.compile(naming["surname"]) if naming.get("surname") else None

    def owner(self, file: str) -> str:
        """The paper a figure file belongs to: the longest citekey its name starts with."""
        return next((s for s in self.sources if file.startswith(s + "-")), "")

    @staticmethod
    def target(raw: str) -> str:
        name = raw.strip().replace("\\", "/").rsplit("/", 1)[-1].lower()
        return name[:-3] if name.endswith(".md") else name

    def hits(self, text: str) -> set[str]:
        """Which of link, figure, citekey and name a text holds."""
        found = set()
        for m in LINK.finditer(text):
            name = self.target(m.group(2))
            if name.endswith(IMAGES):
                found |= {"figure"} if self.owner(name) == self.citekey else set()
            elif name == self.citekey:
                found.add("link")
        bare = LINK.sub(" ", text)
        if self.token.search(bare):
            found.add("citekey")
        if self.name and self.name.search(bare):
            found.add("name")
        return found

    def by_surname(self, text: str) -> bool:
        """Whether a text holds the first author's surname without a year: the paper, or another one of that author."""
        return bool(self.alone and self.alone.search(LINK.sub(" ", text)))


def source_names() -> set[str]:
    return {p.stem for p in SOURCES.glob("*.md")}


def units(page: Page) -> list[dict]:
    """The page's text outside generated regions in the pieces that are cited or changed whole: sentences, and table rows,
    headings and code as they are. `key` is the text without a list item's or quote's marker, for comparing pages."""
    out, fence = [], False
    for i, line in page.lines():
        if topics.FENCE.match(line):
            fence = not fence
        if not line.strip():
            continue
        s = line.lstrip()
        kind = ("code" if fence else "row" if s.startswith("|") else "callout" if s.startswith(">")
                else "heading" if topics.HEADING.match(line) else "sentence")
        parts = [line] if kind in ("row", "heading", "code") else SENTENCE.split(line)
        out += [{"line": page.doc.offset + i + 1, "at": i, "kind": kind, "text": part.strip(), "key": MARKER.sub("", part.strip())}
                for part in parts if part.strip()]
    return out


def uncited_beside(page: Page, find: Finder) -> list[dict]:
    """The sentences that cite no paper and stand in one paragraph, list item or callout line with a sentence that cites or
    names this one: often its further results ("They also ..."), which rest on it without a link."""
    all_units, sources = units(page), source_names()
    lines = {u["at"] for u in all_units if u["kind"] in ("sentence", "callout") and find.hits(u["text"])}
    return [{"line": u["line"], "text": u["text"], "key": u["key"]} for u in all_units
            if u["at"] in lines and not find.hits(u["text"]) and not topics.cited(u["text"], sources)]


def callouts(page: Page) -> list[dict]:
    """The page's callouts outside generated regions: line, what it is, and its text."""
    out: list[dict] = []
    cur = None
    for i, line in enumerate(page.doc.lines):
        inside = page.doc.in_region(i)
        m = None if inside else CALLOUT.match(line)
        if m:
            kind, title = m.group(1).lower(), m.group(2).strip().lower()
            cur = {"line": page.doc.offset + i + 1, "lines": [line],
                   "what": ("Contradiction callout" if kind == "warning" and title.startswith("contradiction")
                            else "open question" if kind == "question" else "callout")}
            out.append(cur)
        elif cur is not None and not inside and line.lstrip().startswith(">"):
            cur["lines"].append(line)
        else:
            cur = None
    for c in out:
        c["text"] = "\n".join(c["lines"])
        c["end"] = c["line"] + len(c.pop("lines")) - 1
    return out


# ------------------------------------------------------------------------------------------------- what rests on a paper
def names_known(raw: dict[str, str]) -> tuple[dict, dict]:
    """For names_of: every source page's authors and year, and what the wiki's links to source pages are shown as (with a
    year), each with the papers it is shown for. raw: the pages' texts (LF), by name."""
    heads: dict[str, tuple[str, str]] = {}
    for name in source_names():
        fm = fields(topics._Doc(raw.get(name, "").split("\n# ", 1)[0]).fm)
        heads[name] = (fm.get("authors", ""), fm.get("year", "").strip("'\""))
    shown: dict[str, set[str]] = {}
    for text in raw.values():
        for m in LINK.finditer(text):
            key, alias = Finder.target(m.group(2)), " ".join((m.group(3) or "").split())
            if key in heads and re.search(r"\b(19|20)\d\d", alias):
                shown.setdefault(alias, set()).add(key)
    for key, (authors, year) in heads.items():
        if authors and year:
            shown.setdefault(short_cite(authors, year), set()).add(key)
    return heads, shown


def names_of(citekey: str, raw: dict[str, str], known: tuple[dict, dict] | None = None) -> dict:
    """How the wiki's prose names a paper, outside links. `aliases`: what its links are shown as (with a year, and shown
    for no other paper's links) and its short citation; `pattern`: its first author's surname with the year. Neither
    holds a name that another paper of the wiki goes by. `surname`: the surname without a year, which may be another
    paper's. raw: the pages' texts (LF), by name. known: names_known(raw), when several papers are asked about."""
    heads, shown = known or names_known(raw)

    def surnames(authors: str) -> list[str]:
        """Family names as PubMed gives them: 'de Hoz L' -> 'de Hoz'."""
        split = [a.split() for a in topics.listfield(authors)]
        return [" ".join(p[:-1] if len(p) > 1 and p[-1].isupper() and len(p[-1]) <= 4 else p) for p in split if p]

    authors, year = heads.get(citekey, ("", ""))
    mine = surnames(authors)
    out = {"aliases": sorted(a for a, keys in shown.items() if keys == {citekey}), "pattern": "", "surname": ""}
    if mine and year:
        with_ = r"\s+et\s+al\.?|\s+and\s+colleagues" + (rf"|\s+(?:&|and)\s+{re.escape(mine[1])}" if len(mine) == 2 else "")
        if all(k == citekey or (surnames(a)[:1], y) != (mine[:1], year) for k, (a, y) in heads.items()):
            out["pattern"] = rf"{re.escape(mine[0])}(?:{with_})?,?\s*\(?{re.escape(year)}"
        if len(mine[0]) > 2:
            out["surname"] = (rf"(?<!\w){re.escape(mine[0])}(?!\w)"
                              r"(?!(?:\s+et\s+al\.?|\s+and\s+colleagues|\s+(?:&|and)\s+[A-Z][\w'-]+)?,?\s*\(?(?:19|20)\d\d)")
    return out


def own_summary(line: str, files: dict[str, Path]) -> bool:
    """Whether a line of index.md is the summary that topics.cmd_index takes from the page it lists."""
    m = re.match(r"- \[\[([^\]|]+)\]\]: (.*)$", line)
    return bool(m and m.group(1) in files and m.group(2).strip() == topics._summary({"path": files[m.group(1)], "title": m.group(1)}))


def survey(citekey: str) -> dict:
    """Where the wiki names a paper: `pages` to edit (topic pages that cite or name it, other pages that link to it), pages
    that list it in `sources` alone, pages whose `generated` regions hold it, and other pages where it is only `named`."""
    files = {p.stem: p for p in sorted(topics.WIKI_DIR.rglob("*.md"))}
    files.setdefault("index", topics.INDEX)
    files = {n: p for n, p in files.items() if p.is_file() and n != citekey and p != CHECKLIST}  # (apply edits the checklist itself)
    data = {n: p.read_bytes() for n, p in files.items()}
    raw = {n: b.decode("utf-8").replace("\r\n", "\n") for n, b in data.items()}
    source = SOURCES / f"{citekey}.md"
    raw[citekey] = source.read_bytes().decode("utf-8").replace("\r\n", "\n") if source.is_file() else ""
    sources = source_names()
    naming = names_of(citekey, raw)
    find = Finder(citekey, sources, naming)
    out: dict = {"naming": naming, "pages": [], "sources_only": [], "generated": {}, "named": []}
    for name, path in files.items():
        if citekey not in raw[name] and not (find.name and find.name.search(raw[name])):
            continue
        page = Page(data[name])
        kind = "topic" if page.fm.get("type") in topics.TOPIC_TYPES else "other"
        boxes = callouts(page)
        found = []
        for u in units(page):
            how = find.hits(u["text"])
            if how:
                box = next((c["what"] for c in boxes if c["line"] <= u["line"] <= c["end"]), None)
                found.append({"line": u["line"], "section": page.section(u["at"]), "kind": u["kind"], "how": sorted(how), "text": u["text"],
                              "others": [k for k in topics.cited(u["text"], sources) if k != citekey]} | ({"callout": box} if box else {}))
        listed = citekey in items(page.fm.get("sources", ""))
        entry = {"page": name, "path": rel(path), "type": page.fm.get("type", "") or name, "kind": kind, "signature": page.signature,
                 "human_reviewed": page.reviewed, "in_sources": listed}
        # on a page of claims the paper's name goes too; on another page only links break when the source page goes
        cites = {"link", "figure", "citekey", "name"} if page.fm.get("type") in CLAIM_TYPES else {"link", "figure"}
        if any(set(f["how"]) & cites for f in found):
            entry["mentions"] = found
            entry["by_surname"] = [{"line": u["line"], "text": u["text"]} for u in units(page) if find.by_surname(u["text"])]
            entry["beside"] = [{"line": u["line"], "text": u["text"]} for u in uncited_beside(page, find)]
            entry["callouts"] = [c for c in boxes if find.hits(c["text"])]
            entry["counts"] = {k: sum(f["kind"] == k for f in found) for k in ("sentence", "row", "callout", "heading", "code")}
            out["pages"].append(entry)
        else:
            if listed:
                out["sources_only"].append(entry)
            if path == topics.INDEX:  # a line that is a page's own summary follows that page (regenerate)
                found = [f for f in found if not own_summary(f["text"], files)]
            if found:
                out["named"].append({"page": name, "lines": [f["line"] for f in found]})
        held = [n for n, text in page.regions if find.hits(text) & {"link", "figure", "citekey"}]
        if held:
            out["generated"][name] = held
    out["pages"].sort(key=lambda e: (e["kind"] != "topic", e["page"]))
    return out


# ------------------------------------------------------------------------------------------------------------- database
def read_only() -> sqlite3.Connection:
    """The knowledge base, opened so that nothing can be written."""
    import sqlite_vec

    conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True, timeout=60)
    conn.row_factory = sqlite3.Row
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    return conn


def writable() -> sqlite3.Connection:
    from . import claims, findings

    conn = connect()
    claims.migrate(conn)
    findings.migrate(conn)
    topics.migrate(conn)
    return conn


def tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def columns(conn, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]


def rows_of(conn, citekey: str) -> dict[str, list[dict]]:
    """Every row the knowledge base holds of a paper, by table; `refs_to_it` lists the other papers' references that are
    resolved to it. Any further table with a citekey column is included, so that a layer added later is not missed."""
    have, out = tables(conn), {}

    def take(table: str, where: str, args: tuple) -> None:
        out[table] = [dict(r) for r in conn.execute(f'SELECT * FROM "{table}" WHERE {where} ORDER BY rowid', args)]

    for table, cols in CONTENT.items():
        if table in have:
            take(table, " OR ".join(f"{c} = ?" for c in cols), (citekey,) * len(cols))
    if {"claim_relations", "claims"} <= have:
        mine = "SELECT id FROM claims WHERE citekey = ?"
        take("claim_relations", f"claim_a IN ({mine}) OR claim_b IN ({mine})", (citekey, citekey))
    for table in INDEX_ROWS:
        if table in have:
            take(table, "citekey = ?", (citekey,))
    if "refs" in have:
        out["refs_to_it"] = [dict(r) for r in conn.execute(
            "SELECT citekey, ref_id FROM refs WHERE target = ? AND citekey != ? ORDER BY citekey, ref_id", (citekey, citekey))]
    for table in sorted(have - set(out) - KEPT_TABLES):
        if "citekey" in columns(conn, table):
            take(table, "citekey = ?", (citekey,))
    return out


def vectors(conn, ids: list[int]) -> int:
    """How many of these passages have an embedding."""
    where = [(table, col) for table, col in VECTORS.items() if table in tables(conn)]
    return sum(any(conn.execute(f"SELECT count(*) FROM {table} WHERE {col} = ?", (i,)).fetchone()[0] for table, col in where) for i in ids)


def dumps(value, **how) -> str:
    return json.dumps(value, ensure_ascii=False, default=lambda b: {"base64": base64.b64encode(b).decode("ascii")}, **how)


def digest(rows: list[dict]) -> str:
    return sha(dumps(rows, sort_keys=True))


def other_rows(now_rows: list[dict], kept: list[dict], but: tuple[str, ...] = ()) -> bool:
    """Whether the knowledge base holds a row that an archive does not (the columns in `but` aside)."""
    as_text = lambda r: dumps({k: v for k, v in r.items() if k not in but}, sort_keys=True)  # noqa: E731
    had = {as_text(r) for r in kept}
    return any(as_text(r) not in had for r in now_rows)


def record_of(conn, citekey: str) -> dict | None:
    """The work's record in the candidates table (read here, never written)."""
    if "candidates" not in tables(conn):
        return None
    rows = [dict(r) for r in conn.execute("SELECT openalex, decision, reason, screened_by, duplicate_of FROM candidates WHERE citekey = ?",
                                          (citekey,))]
    return next((r for r in rows if not r["duplicate_of"]), rows[0] if rows else None)


# ------------------------------------------------------------------------------------------------------------ checklist
def checklist_without(text: str, citekey: str) -> tuple[str, list[str], list[list[str]]]:
    """The PDF checklist (LF) without a paper: its table rows go, and the count in "## Still needed (N)" falls with them;
    where another line links to it (the list of what was filed), the citekey stays as plain text. Returns the text, the
    rows taken out, and the lines changed as [before, after]."""
    link = re.compile(rf"\[\[{re.escape(citekey)}(?:\\?\|[^\]]*)?\]\]")
    out, rows, unlinked, needed, fell = [], [], [], False, 0
    for line in text.split("\n"):
        if line.startswith("## "):
            needed = bool(re.match(r"## Still needed \(\d+\)", line))
        if link.search(line):
            if line.lstrip().startswith("|") and link.search(re.split(r"(?<!\\)\|", line.lstrip())[1]):  # its own row: in the first cell
                rows.append(line)
                fell += needed
                continue
            unlinked.append([line, link.sub(f"`{citekey}`", line)])
            line = unlinked[-1][1]
        out.append(line)
    new = "\n".join(out)
    if fell:
        new = re.sub(r"(?m)^## Still needed \((\d+)\)", lambda m: f"## Still needed ({max(0, int(m.group(1)) - fell)})", new, count=1)
    return new, rows, unlinked


def checklist_with(text: str, archived: str, rows: list[str], unlinked: list[list[str]]) -> tuple[str, list[str]]:
    """The PDF checklist (LF) with the rows put back in the section they stood in, after the nearest row that stood above
    them (for undo, when others have changed the list since). Returns the text and the rows that found no place."""
    lines, old, lost = text.split("\n"), archived.split("\n"), []
    for before, after in unlinked:
        if after in lines:
            lines[lines.index(after)] = before
    for row in rows:
        if row in lines:
            continue
        i = old.index(row)
        head = next((x for x in reversed(old[:i]) if x.startswith("#")), "")
        same = re.sub(r"\(\d+\)", "", head)  # "## Still needed (109)" is the same section at another count
        start = next((k for k, x in enumerate(lines) if x.startswith("#") and re.sub(r"\(\d+\)", "", x) == same), None)
        if start is None:
            lost.append(row)
            continue
        end = next((k for k in range(start + 1, len(lines)) if lines[k].startswith("#")), len(lines))
        section = lines[start:end]
        above = next((section.index(x) for x in reversed(old[old.index(head):i]) if x.lstrip().startswith("| [[") and x in section), None)
        at = above if above is not None else next((k for k, x in enumerate(section) if RULE.match(x)), None)
        if at is None:
            lost.append(row)
            continue
        lines.insert(start + at + 1, row)
        top = next((k for k in range(start, -1, -1) if lines[k].startswith("## ")), start)
        m = re.match(r"## Still needed \((\d+)\)", lines[top])
        if m:
            lines[top] = f"## Still needed ({int(m.group(1)) + 1})"
    return "\n".join(lines), lost


# ----------------------------------------------------------------------------------------------------------------- plan
def read_plan(citekey: str) -> dict | None:
    path = WORK / citekey / "plan.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(dumps(value, indent=1) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def review_of(citekey: str, page: str) -> bool | None:
    """The blind checker's verdict on an edited page as it stands: True, False, or None when there is none."""
    review, edited = WORK / citekey / "review" / f"{page}.json", WORK / citekey / "out" / f"{page}.md"
    if not (review.is_file() and edited.is_file() and review.stat().st_mtime >= edited.stat().st_mtime):
        return None
    try:
        verdict = json.loads(review.read_text(encoding="utf-8-sig"))
    except ValueError:
        return None
    return verdict.get("approve") if isinstance(verdict, dict) and isinstance(verdict.get("approve"), bool) else None


def command() -> str:
    """This tool as a command line that works in Bash and PowerShell, from any folder."""
    python = Path(sys.executable).as_posix()
    quoted = f'"{python}"' if " " in python else python
    return f'{quoted} -X utf8 -m litwik.removal --wiki "{WIKI.config_path.as_posix()}"'


def gold_items(citekey: str) -> int:
    """How many questions of the retrieval gold set rest on the paper."""
    path = WIKI.files.get("gold")
    n = 0
    for line in path.read_text(encoding="utf-8").splitlines() if path and path.is_file() else []:
        with contextlib.suppress(ValueError):
            n += bool(line.strip()) and json.loads(line).get("citekey") == citekey
    return n


def compiled_pages(rows: dict, generated: dict[str, list[str]]) -> list[str]:
    """The topic pages whose evidence table holds the paper, or is to hold it at the next compile."""
    return sorted({r["page"] for r in rows.get("topic_members", [])} | {n for n, held in generated.items() if "findings" in held})


def cmd_plan(citekey: str, reason: str = "") -> int:
    source = SOURCES / f"{citekey}.md"
    if not source.is_file() or not DB_PATH.is_file():
        print(f"{citekey}: " + (f"no source page ({rel(source)}); nothing to take out" if not source.is_file() else f"no database at {DB_PATH}"))
        return 1
    half = unfinished(citekey)
    if half:
        print(f"{citekey}: a removal is under way (stopped after {half.last()}, {half.folder}). Run apply again to go on, or undo it, "
              "before planning again.")
        return 1
    root = WORK / citekey
    s = survey(citekey)
    conn = read_only()
    rows = rows_of(conn, citekey)
    page = load(source)
    text = load(CHECKLIST).text if CHECKLIST.is_file() else ""
    _, listed, linked = checklist_without(text, citekey)
    paper = {"citekey": citekey, "title": page.fm.get("title", "").strip('"'), "cite": short_cite(page.fm.get("authors", ""), page.fm.get("year", "")),
             "doi": page.fm.get("doi", ""), "human_reviewed": page.reviewed, "naming": s["naming"], "record": record_of(conn, citekey)}
    plan = {"citekey": citekey, "made": now(), "reason": reason or (read_plan(citekey) or {}).get("reason", ""), "paper": paper,
            "source": {"path": rel(source), "sha": sha(source.read_bytes())}, "pages": s["pages"], "sources_only": s["sources_only"],
            "tables": compiled_pages(rows, s["generated"]), "generated": s["generated"], "named": s["named"],
            "rows": {t: len(r) for t, r in rows.items()} | {"embeddings": vectors(conn, [r["id"] for r in rows.get("passages", [])])},
            "digests": {t: digest(rows.get(t, [])) for t in CONTENT}, "checklist": {"rows": listed, "lines": [a for a, _ in linked]},
            "gold": gold_items(citekey)}
    conn.close()
    for sub in ("in", "out", "review", "diff"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    (WORK / "scratch").mkdir(parents=True, exist_ok=True)  # agents' helper scripts, one name prefix per paper and page
    # An edited page stays while its own text is as it was planned; one whose page has changed is set aside.
    entries = {e["page"]: e for e in s["pages"]}
    aside, moved = root / "superseded" / time.strftime("%Y%m%d-%H%M%S"), []
    for out in sorted((root / "out").glob("*.md")):
        snap = root / "in" / out.name
        if out.stem in entries and snap.is_file() and load(snap).signature == entries[out.stem]["signature"]:
            continue
        moved.append(out.stem)
        for f in (out, root / "review" / f"{out.stem}.json", root / "diff" / f"{out.stem}.txt"):
            if f.is_file():
                aside.mkdir(parents=True, exist_ok=True)
                os.replace(f, aside / f.name)
    for f in sorted((root / "in").iterdir()):
        if f.stem not in entries:
            f.unlink()
    statements = {r["gid"]: r["statement"] for r in rows.get("general_findings", [])}
    for e in s["pages"]:
        snap = root / "in" / f"{e['page']}.md"
        if (root / "out" / f"{e['page']}.md").is_file():
            continue  # (an edited page is compared with the copy it was made from)
        shutil.copyfile(VAULT / e["path"], snap)
        doc = load(snap).doc
        write_json(root / "in" / f"{e['page']}.json", {
            "page": e["page"], "type": e["type"], "paper": {k: paper[k] for k in ("citekey", "title", "cite")} | {"named_as": s["naming"]["aliases"]},
            "reason": plan["reason"], "cited_at": e["mentions"], "uncited_beside_it": e["beside"], "surname_without_a_year_at": e["by_surname"],
            "callouts_that_cite_it": e["callouts"], "in_sources": e["in_sources"],
            "its_findings_on_this_page": [{"gid": r["gid"], "statement": statements.get(r["gid"], ""), "note": r["note"]}
                                          for r in rows.get("topic_members", []) if r["page"] == e["page"]],
            "generated_regions": [{"name": n, "lines": [doc.offset + a + 1, doc.offset + b]} for a, b, n in doc.regions]})
    todo = [e for e in s["pages"] if review_of(citekey, e["page"]) is not True]
    args = {"citekey": citekey, "cite": paper["cite"], "title": paper["title"], "reason": plan["reason"], "root": str(root), "scratch": str(WORK / "scratch"),
            "sources": str(SOURCES), "texts": str(KB_DIR / "claims" / "input"), "command": command(), "date": time.strftime("%Y-%m-%d"),
            "pages": [{"page": e["page"], "type": e["type"], "kind": e["kind"], "mentions": len(e["mentions"]),
                       "edited": not check_page(plan, e)["problems"]} for e in todo]}
    write_json(root / "plan.json", plan)
    write_json(root / "args.json", args)
    print_plan(plan)
    if moved:
        print(f"  set aside, because the page changed since it was edited, or no longer cites it: {', '.join(moved)} (in {aside})")
    for what, which in (("edited and approved already", set(entries) - {x["page"] for x in args["pages"]}),
                        ("edited already, to be checked by a blind agent", {x["page"] for x in args["pages"] if x["edited"]})):
        if which:
            print(f"  {what}: {', '.join(sorted(which))}")
    print(f"wrote {root / 'plan.json'}; the remove-paper workflow's args in {root / 'args.json'}:" if todo else f"wrote {root / 'plan.json'}")
    if todo:
        print(dumps(args))
    print("Next: the workflow, then check, then apply." if todo else "Next: check, then apply." if s["pages"] else "No page has to be edited. Next: apply.")
    return 0


def print_plan(plan: dict) -> None:
    p, rows = plan["paper"], plan["rows"]
    print(f"{plan['citekey']} ({p['cite']}): {short(p['title'], 120)}")
    record = p["record"]
    print("  record: " + (f"{record['openalex']}, {record['decision']}" if record else "NONE: no candidates row carries this citekey (litwik status sync first)")
          + f"; source page {plan['source']['path']}{' (human-reviewed)' if p['human_reviewed'] else ''}")
    n = lambda t: rows.get(t, 0)  # noqa: E731
    print(f"  rows: {count(n('claims'), 'claim')}, {count(n('general_findings'), 'general finding')}, {count(n('finding_links'), 'finding link')}, "
          f"{count(n('topic_members'), 'topic membership')} on {count(len(plan['tables']), 'evidence table')}, {count(n('passages'), 'passage')} "
          f"({n('embeddings'):,} with an embedding), {count(n('refs'), 'reference')}, {count(n('refs_to_it'), 'citation edge')} from other papers")
    words = {"sentence": "sentence", "row": "table row", "callout": "callout sentence", "heading": "heading", "code": "code line"}
    for kind, title in (("topic", "topic pages that cite it"), ("other", "other pages that link to it")):
        mine = [e for e in plan["pages"] if e["kind"] == kind]
        print(f"  {title} ({len(mine)})" + (", to be edited:" if mine else ""))
        for e in mine:
            parts = [count(e["counts"][k], w) for k, w in words.items() if e["counts"][k]]
            for what in ("Contradiction callout", "open question"):
                k = sum(c["what"] == what for c in e["callouts"])
                parts += [count(k, what)] if k else []
            print(f"    {e['page']} ({e['type']}): {', '.join(parts)}{'; human-reviewed' if e['human_reviewed'] else ''}")
    if plan["sources_only"]:
        print(f"  listed in `sources` alone (taken out by apply): {', '.join(e['page'] for e in plan['sources_only'])}")
    if plan["tables"]:
        print(f"  evidence tables to compile again: {', '.join(plan['tables'])}")
    lists = sorted(name for name, held in plan["generated"].items() if "findings" not in held)
    if lists:
        print(f"  generated lists that hold it (made again by apply): {', '.join(lists)}")
    if plan["named"]:
        print("  named without a link (left as they are; look at them): "
              + "; ".join(f"{x['page']} L{', L'.join(map(str, x['lines'][:5]))}" for x in plan["named"]))
    ck = plan["checklist"]
    if ck["rows"] or ck["lines"]:
        print(f"  {rel(CHECKLIST)}: {count(len(ck['rows']), 'row')} to remove" + (f", {count(len(ck['lines']), 'other line')} to unlink" if ck["lines"] else ""))
    if plan["gold"]:
        print(f"  the retrieval gold set has {count(plan['gold'], 'question')} on it, which will miss once it is gone (litwik eval)")


# ---------------------------------------------------------------------------------------------------------------- check
def run_together(page: Page) -> list[str]:
    """Lines that run into the callout above them, for want of a blank line: a callout's first line, or text."""
    body = page.doc.lines
    return [line for i, line in page.lines() if i and body[i - 1].lstrip().startswith(">") and line.strip()
            and (CALLOUT.match(line) or not line.lstrip().startswith((">", "#", "<!--")))]


def empty_headings(page: Page) -> list[str]:
    """Headings with nothing under them."""
    out = []
    for k, (i, level, _) in enumerate(page.doc.heads):
        end = next((j for j, lv, _ in page.doc.heads[k + 1:] if lv <= level), len(page.doc.lines))
        if not any(line.strip() for line in page.doc.lines[i + 1:end]):
            out.append(page.doc.lines[i].strip())
    return out


def headings_over(page: Page, find: Finder) -> set[int]:
    """The body lines of the headings that name the paper, or under which, outside generated regions, something does."""
    out = set()
    for k, (i, level, _) in enumerate(page.doc.heads):
        end = next((j for j, lv, _ in page.doc.heads[k + 1:] if lv <= level), len(page.doc.lines))
        if any(find.hits(page.doc.lines[j]) for j in range(i, end) if not page.doc.in_region(j)):
            out.add(i)
    return out


def changes(before: Page, out: Page, find: Finder) -> tuple[str, list[str]]:
    """What an edit changed, sentence by sentence, and what of it goes beyond the sentences that name the paper: the pieces
    it changed or dropped, and those it added (more than half of which is in no piece it replaces)."""
    lines = [x for x in difflib.ndiff(before.head.splitlines(), out.head.splitlines()) if x[:2] in ("- ", "+ ")]
    lines, notes = (["@@ frontmatter", *lines] if lines else []), []
    a, b = units(before), units(out)
    about = {n for c in callouts(before) if find.hits(c["text"]) for n in range(c["line"], c["end"] + 1)}  # lines of its callouts and headings
    about |= {before.doc.offset + i + 1 for i in headings_over(before, find)}
    beside = {u["key"] for u in uncited_beside(before, find)}
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [u["key"] for u in a], [u["key"] for u in b], autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        at = a[min(i1, len(a) - 1)] if a else {"line": 1, "at": 0}
        lines.append(f"@@ L{at['line']} {before.section(at['at'])}".rstrip())
        lines += [f"- {u['text']}" for u in a[i1:i2]] + [f"+ {u['text']}" for u in b[j1:j2]]
        notes += [f"L{u['line']} changed or dropped, {'uncited beside a sentence that cites the paper' if u['key'] in beside else 'though it does not name the paper'}: "
                  f"{short(u['text'])}" for u in a[i1:i2] if u["line"] not in about and not find.hits(u["text"])]
        notes += [f"added (L{u['line']} of the edited page): {short(u['text'])}" for u in b[j1:j2]
                  if all(difflib.SequenceMatcher(None, x["key"].split(), u["key"].split(), autojunk=False).ratio() < 0.5 for x in a[i1:i2])]
    return "\n".join(lines) + ("\n" if lines else ""), notes


def check_page(plan: dict, entry: dict) -> dict:
    """One edited page against the page it was made from: {"page", "problems", "notes", "diff"}. No problems means that the
    paper is gone from it and that nothing else that can be counted is."""
    citekey, name, root = plan["citekey"], entry["page"], WORK / plan["citekey"]
    r: dict = {"page": name, "problems": [], "notes": [], "diff": ""}
    bad, note = r["problems"].append, r["notes"].append
    path, snap, edited = VAULT / entry["path"], root / "in" / f"{name}.md", root / "out" / f"{name}.md"
    if not path.is_file() or not snap.is_file():
        bad("the page (or its copy under in/) is gone: run plan again")
        return r
    if not signature(path) == load(snap).signature == entry["signature"]:
        bad("the page changed since the plan: run plan again")
    if not edited.is_file():
        bad(f"no out/{name}.md, and the page still {'cites' if entry['kind'] == 'topic' else 'links to'} the paper")
        return r
    try:
        out = load(edited)
    except UnicodeDecodeError as exc:
        bad(f"out/{name}.md is not UTF-8 text ({exc.reason})")
        return r
    find = Finder(citekey, source_names(), plan["paper"]["naming"])
    return compare(r, load(snap), out, find, {citekey}, entry["type"] in CLAIM_TYPES)


def compare(r: dict, before: Page, out: Page, find, leaving: set[str], strict: bool) -> dict:
    """An edited page against the page it was made from, for check_page: what is wrong goes to r["problems"], what a reader
    should look at to r["notes"], what changed to r["diff"]. find: a Finder, or anything with its hits, by_surname and
    target (removal_set.py checks a page for several papers at once). leaving: the citekeys that go. strict: on a page of
    claims the paper's name goes too (a source page may name it: as what its own paper says of it)."""
    bad, note, sources = r["problems"].append, r["notes"].append, source_names()
    says = {"link": "links to it", "figure": "shows a figure of it", "citekey": "names its citekey", "name": "names it"}
    for u in units(out):  # the paper itself
        how = find.hits(u["text"])
        wrong = how if strict else how & {"link", "figure"}
        where = f"L{u['line']} of the edited page"
        if wrong:
            bad(f"{where} still {' and '.join(says[w] for w in sorted(wrong))}: {short(u['text'])}")
        elif how:
            note(f"{where} still {' and '.join(says[w] for w in sorted(how))}: {short(u['text'])}")
        elif strict and find.by_surname(u["text"]):
            note(f"{where} holds its first author's surname, for it or for another paper: {short(u['text'])}")
    was, is_ = before.fm, out.fm  # frontmatter
    if leaving & set(items(is_.get("sources", ""))):
        bad("`sources` still lists it")
    if [k for k in items(was.get("sources", "")) if k not in leaving] != [k for k in items(is_.get("sources", "")) if k not in leaving]:
        bad("`sources` changed beyond taking the paper out")
    for k in sorted((set(was) | set(is_)) - {"updated", "sources"}):
        a, b = (" ".join(fm.get(k, "").split()) for fm in (was, is_))
        if k == "tags":  # a page may gain or lose a status/ tag (needs-sources, say)
            same = [t for t in items(was.get(k, "")) if not t.startswith("status/")] == [t for t in items(is_.get(k, "")) if not t.startswith("status/")]
        else:
            same = a == b
        if not same:
            bad(f"frontmatter `{k}` changed: {short(a, 60) or 'none'} -> {short(b, 60) or 'none'}")
    old, new = (set(topics.cited(p.doc.prose(), sources)) - leaving for p in (before, out))  # the other papers
    for k in sorted(old - new):
        bad(f"no longer cites {k}")
    for k in sorted(new - old):
        bad(f"cites {k}, which the page did not")
    boxes, left = callouts(before), [" ".join(c["text"].split()) for c in callouts(out)]  # callouts
    for c in boxes:
        flat = " ".join(c["text"].split())
        if c["what"] == "callout" or find.hits(c["text"]):
            continue
        if flat in left:
            left.remove(flat)
        else:
            bad(f"{c['what']} lost or changed, though it does not name the paper: {short(c['text'])}")
    for what in ("Contradiction callout", "open question"):
        had, has = (sum(c["what"] == what for c in cs) for cs in (boxes, callouts(out)))
        may = sum(c["what"] == what and bool(find.hits(c["text"])) for c in boxes)
        if has < had - may:
            bad(f"{what}s fell from {had} to {has}, and only {may} named the paper")
        if has > had:
            bad(f"{what}s rose from {had} to {has}")
    if before.regions != out.regions:  # generated regions
        a, b = [n for n, _ in before.regions], [n for n, _ in out.regions]
        bad("a generated region was changed: " + (f"{', '.join(a) or 'none'} -> {', '.join(b) or 'none'}" if a != b
                                                  else ", ".join(n for n, t in before.regions if (n, t) not in out.regions)))
    heads = [line.strip() for _, line in out.lines() if topics.HEADING.match(line)]  # headings
    over = headings_over(before, find)
    for i, _, _ in before.doc.heads:
        line = before.doc.lines[i].strip()
        if line in heads:
            heads.remove(line)
        elif i not in over:
            bad(f"the heading '{short(line, 60)}' is gone, though nothing under it names the paper")
    left_over = {u["key"] for u in units(out)}
    for u in uncited_beside(before, find):
        if u["key"] in left_over:
            note(f"L{u['line']} is left, uncited beside a sentence that cited the paper: {short(u['text'], 140)}")
    for what, of in (("runs into the callout above it (no blank line)", run_together), ("has nothing under it any more", empty_headings)):
        for line in sorted(set(of(out)) - set(of(before))):
            bad(f"'{short(line, 60)}' {what}")
    bare = [line for i, line in enumerate(out.doc.lines[:-1]) if RULE.match(line) and not out.doc.in_region(i) and not out.doc.lines[i + 1].lstrip().startswith("|")]
    if bare:
        note(f"{count(len(bare), 'table')} with no rows left")
    words = [len(p.doc.prose().split()) for p in (before, out)]
    if words[1] < 20 and words[1] * 3 < words[0]:
        bad("almost nothing is left of the page")
    note(f"{words[0]:,} -> {words[1]:,} words outside generated regions")
    targets = [{find.target(m.group(2)) for _, line in p.lines() for m in LINK.finditer(line)} for p in (before, out)]
    gone = sorted(targets[0] - targets[1] - old - leaving)
    if gone:
        note(f"no longer links to {', '.join(gone)}")
    if strict and not new:
        note("the page cites no paper any more: can it stand (status/needs-sources)?")
    r["diff"], more = changes(before, out, find)
    r["notes"] += more
    return r


def check_all(plan: dict, only: list[str] | None = None, write: bool = True) -> list[dict]:
    """Every edited page checked; with write, what changed on each goes to diff/<page>.txt."""
    out = [check_page(plan, e) for e in plan["pages"] if not only or e["page"] in only]
    for r in out:
        if write and r["diff"]:
            path = WORK / plan["citekey"] / "diff" / f"{r['page']}.txt"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(r["diff"], encoding="utf-8", newline="\n")
    return out


def rows_changed(plan: dict, rows: dict[str, list[dict]]) -> list[str]:
    changed = [t for t in CONTENT if digest(rows.get(t, [])) != plan["digests"].get(t)]
    return [f"the paper's rows changed since the plan ({', '.join(changed)}): run plan again"] if changed else []


def cmd_check(citekey: str, only: list[str] | None = None) -> int:
    plan = read_plan(citekey)
    unknown = sorted(set(only or []) - {e["page"] for e in plan["pages"]}) if plan else []
    if plan is None or unknown:
        print(f"{citekey}: " + ("no plan (run plan first)" if plan is None else f"not in the plan: {', '.join(unknown)}"))
        return 1
    results = check_all(plan, only)
    for r in results:
        print(f"{r['page']}: {count(len(r['problems']), 'problem') if r['problems'] else 'passes'}")
        for x in r["problems"]:
            print(f"  - {x}")
        for x in r["notes"]:
            print(f"  note: {x}")
    failed = sum(bool(r["problems"]) for r in results)
    if not only:
        conn = read_only()
        stale = rows_changed(plan, rows_of(conn, citekey))
        conn.close()
        for x in stale:
            print(f"- {x}")
        failed += len(stale)
    print(f"check: {count(len(results), 'page')}, {'NOT passed' if failed else 'all pass'}"
          + (f"; what changed on each is in {WORK / citekey / 'diff'} (lines as on the page before, unless said otherwise)" if results else ""))
    said = "" if only else blind_checks(plan, WORK / citekey, lambda page: review_of(citekey, page))
    if said:
        print(said)
    return 1 if failed else 0


# ----------------------------------------------------------------------------------------------------- a run on the disk
class Run:
    """One removal: its archive folder, its manifest (what is to change, and from what) and its progress."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        self.progress = json.loads((folder / "progress.json").read_text(encoding="utf-8"))
        self.citekey = self.manifest["citekey"]

    def done(self, step: str) -> bool:
        return step in self.progress["steps"]

    def last(self) -> str:
        return next((s for s in reversed(STEPS) if self.done(s)), "the archive")

    def mark(self, step: str = "", **more) -> None:
        if step:
            self.progress["steps"][step] = now()
        self.progress.update(more)
        write_json(self.folder / "progress.json", self.progress)

    def was(self, path: str) -> Path:
        """A file as it was before the run."""
        return self.folder / "files" / path

    @property
    def rows(self) -> dict:
        return json.loads((self.folder / "rows.json").read_text(encoding="utf-8"),
                          object_hook=lambda d: base64.b64decode(d["base64"]) if set(d) == {"base64"} else d)

    @property
    def passage_ids(self) -> list[int]:
        """Its passages' ids: those that were archived, and those a build has given it since (step_rows)."""
        return self.progress.get("passage_ids", self.manifest["passage_ids"])

    def edits(self) -> list[dict]:
        """The pages whose own text the run changes (the others are compiled or listed again)."""
        return [e for e in self.manifest["pages"] if e["how"] in ("edited", "sources")]

    def state(self, e: dict) -> str:
        """Whether a page is as it was before the run, as the run leaves it, changed by someone else, or gone."""
        path = VAULT / e["path"]
        sig = signature(path)
        if sig in (e["before"], e["after"]):
            return "before" if sig == e["before"] else "after"
        if path == topics.INDEX and path.is_file() and sha(path.read_bytes()) == self.progress.get("index"):
            return "after"  # (index.md is written again as a whole)
        return "gone" if sig == "gone" else "changed"


def runs(citekey: str) -> list[Run]:
    root = WORK / citekey
    return [Run(p.parent) for p in sorted(root.glob("*/progress.json"))] if root.is_dir() else []


def unfinished(citekey: str) -> Run | None:
    return next((r for r in reversed(runs(citekey)) if not r.progress.get("finished") and not r.progress.get("undone")), None)


# ---------------------------------------------------------------------------------------------------------------- apply
def refusals(plan: dict, conn, force: bool) -> list[str]:
    """Why the removal can't be carried out as planned. `force` lets a human-reviewed page, a page the blind checker did
    not approve or never ruled on, an integration not yet published and a work without a record pass; never a failed
    check or a stale plan."""
    citekey, root, out = plan["citekey"], WORK / plan["citekey"], []
    source = SOURCES / f"{citekey}.md"
    if not source.is_file():
        return [f"its source page {rel(source)} is gone already"]
    if sha(source.read_bytes()) != plan["source"]["sha"]:
        out.append("its source page changed since the plan: run plan again")
    s = survey(citekey)
    for key, what in (("pages", "cite or link to it"), ("sources_only", "list it in `sources` alone")):
        old, new = ({e["page"]: e["signature"] for e in p[key]} for p in (plan, s))
        if set(old) != set(new):
            out.append(f"the pages that {what} are not the planned ones (now also: {', '.join(sorted(set(new) - set(old))) or 'none'}; no longer: "
                       f"{', '.join(sorted(set(old) - set(new))) or 'none'}): run plan again")
        elif key == "sources_only" and old != new:
            out.append(f"changed since the plan: {', '.join(sorted(p for p in old if old[p] != new[p]))}: run plan again")
    out += rows_changed(plan, rows_of(conn, citekey))
    linked = [e["page"] for e in plan["pages"] if e["kind"] == "other" and not (root / "out" / f"{e['page']}.md").is_file()]
    if linked:
        out.append(f"other wiki pages still link to it, and have no edited version in out/: {', '.join(linked)}")
    for r in check_all(plan, write=False):
        out += [f"{r['page']}: {x}" for x in r["problems"]] if r["page"] not in linked else []
    if force:
        return out
    if record_of(conn, citekey) is None:
        out.append("no candidates row carries this citekey, so its exclusion could not be recorded afterwards: litwik status sync first (--force goes on "
                   "without it)")
    if load(source).reviewed:
        out.append("a human has reviewed its source page (human_reviewed: true; --force takes it out all the same)")
    reviewed = [e["page"] for e in plan["pages"] if e["human_reviewed"]]
    if reviewed:
        out.append(f"a human has reviewed pages that would be edited: {', '.join(reviewed)} (--force edits them all the same)")
    out += [f"{e['page']}: the blind checker did not approve the edited page ({root / 'review' / e['page']}.json): fix it and have it checked again "
            "(--force passes over it)" for e in plan["pages"] if review_of(citekey, e["page"]) is False]
    unseen = unchecked(plan, root, lambda page: review_of(citekey, page))
    if unseen:
        out.append(not_checked(", ".join(unseen), root, "remove-paper"))
    waiting = unpublished(sorted({e["page"] for e in plan["pages"] if e["kind"] == "topic"} | set(plan["tables"])))
    if waiting:
        out.append(f"an integration of {', '.join(waiting)} has not been published ({topics.WORK / 'out'}): publish it or set it aside, then plan "
                   "again (--force archives it)")
    return out


def unchecked(plan: dict, root: Path, verdict) -> list[str]:
    """The edited pages no blind check has ruled on as they stand: no verdict, one that can't be read, or one older than
    the page (a page without its edited version is refused for that already). A checker that approved and could not
    write its file has left no verdict: the AC wiki's set of 2026-11-27 went in with four such pages, on a note."""
    return [e["page"] for e in plan["pages"] if (root / "out" / f"{e['page']}.md").is_file() and verdict(e["page"]) is None]


def not_checked(named: str, root: Path, workflow: str) -> str:
    return (f"no blind check has approved the edited pages as they stand: {named} (each needs a verdict in {root / 'review'} that approves "
            f"it and is not older than the page): plan again and run the {workflow} workflow, which checks the pages still to be approved "
            "(--force passes over this)")


def blind_checks(plan: dict, root: Path, verdict, named=", ".join) -> str:
    """A line for `check` on the blind checks that `apply` asks for: how many of the edited pages are approved as they
    stand, and which are not. Nothing while no page is edited."""
    edited = [e["page"] for e in plan["pages"] if (root / "out" / f"{e['page']}.md").is_file()]
    no, unseen = [p for p in edited if verdict(p) is False], unchecked(plan, root, verdict)
    if not edited:
        return ""
    return (f"blind checks: {len(edited) - len(no) - len(unseen)} of {count(len(edited), 'edited page')} approved"
            + (f"; not approved: {named(no)}" if no else "") + (f"; no verdict on the page as it stands: {named(unseen)}" if unseen else "")
            + (" (`apply` refuses these)" if no or unseen else ""))


def unpublished(names: list[str]) -> list[str]:
    """Topic pages whose integration output is newer than the page and says something else: written and not published
    yet, so a removal now would lose it, and publishing it later would bring the paper back."""
    out, where = [], {p.stem: p for p in topics.WIKI_DIR.rglob("*.md")}
    for name in names:
        new, path = topics.WORK / "out" / f"{name}.md", where.get(name)
        if path and new.is_file() and new.stat().st_mtime > path.stat().st_mtime and load(new).doc.prose().strip() != load(path).doc.prose().strip():
            out.append(name)
    return out


def archive(plan: dict, conn, reason: str) -> Run:
    """Everything the removal will replace or delete, kept as it is, before anything changes."""
    citekey, date, made = plan["citekey"], time.strftime("%Y-%m-%d"), []
    for e in plan["pages"] + plan["sources_only"]:  # (first, so that nothing is kept when a page can't be made)
        current, edited = load(VAULT / e["path"]), e in plan["pages"]
        new = load(WORK / citekey / "out" / f"{e['page']}.md") if edited else current.without_source(citekey)
        made.append((e, edited, composed(new, current, date)))
    stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
    folder = WORK / citekey / stamp
    while folder.exists():
        n += 1
        folder = WORK / citekey / f"{stamp}-{n}"
    rows, allp, entries = rows_of(conn, citekey), topics.pages(), []

    def keep(path: Path) -> Page:
        dest = folder / "files" / rel(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        return load(dest)

    for e, edited, data in made:
        dest = folder / "new" / e["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        entries.append({"page": e["page"], "path": e["path"], "how": "edited" if edited else "sources", "before": keep(VAULT / e["path"]).signature,
                        "after": Page(data).signature, "summary": topics._summary(allp[e["page"]]) if e["kind"] == "topic" else ""})
    touched = {e["page"] for e in entries}
    for name in sorted({n for n in plan["tables"] if n in allp} | {n for n, p in allp.items() if p["type"] == "hub"}):
        if name not in touched:  # (only their generated regions change)
            same = keep(allp[name]["path"]).signature
            entries.append({"page": name, "path": rel(allp[name]["path"]), "how": "hub" if allp[name]["type"] == "hub" else "compiled",
                            "before": same, "after": same, "summary": ""})
    for path in (SOURCES / f"{citekey}.md", CHECKLIST, topics.INDEX):
        if path.is_file():
            keep(path)
    others = {(r["citekey_b"], r["gid_b"]) if r["citekey_a"] == citekey else (r["citekey_a"], r["gid_a"]) for r in rows.get("finding_links", [])}
    statements = {f"{k} {g}": r[0] for k, g in sorted(others) for r in conn.execute(
        "SELECT statement FROM general_findings WHERE citekey = ? AND gid = ?", (k, g))}
    write_json(folder / "rows.json", rows)
    write_json(folder / "manifest.json", {
        "citekey": citekey, "reason": reason, "wiki": WIKI.name, "paper": plan["paper"], "pages": entries, "tables": plan["tables"],
        "source": {"path": plan["source"]["path"], "sha": sha((SOURCES / f"{citekey}.md").read_bytes())},
        "rows": {t: len(r) for t, r in rows.items()} | {"embeddings": vectors(conn, [r["id"] for r in rows.get("passages", [])])},
        "passage_ids": [r["id"] for r in rows.get("passages", [])],
        "unapproved": [e["page"] for e in plan["pages"] if review_of(citekey, e["page"]) is not True],  # (only --force lets one through)
        "index_rows": f"made again from raw/ by `litwik build {citekey}` (undo runs it): passages, references, embeddings, full-text entries. "
                      "rows.json keeps their text for the record; embeddings are not kept",
        "other_findings": statements})
    write_json(folder / "progress.json", {"citekey": citekey, "steps": {"archive": now()}, "finished": "", "undone": ""})  # last: now it is a run
    return Run(folder)


def still_as_archived(run: Run, conn) -> list[str]:
    """Why a run that stopped can't go on: something it has still to change is neither as it was archived nor as the run
    left it."""
    out = []
    for e in run.edits():
        state = run.state(e)
        if state in ("changed", "gone") and not (VAULT / e["path"] == topics.INDEX and run.done("source")):  # (finish may have begun on index.md)
            out.append(f"{e['path']} {'is gone' if state == 'gone' else 'changed'} since the run was archived")
        elif state == "before" and run.done("pages"):
            out.append(f"{e['path']} is as it was before the run, which had replaced it")
    source = VAULT / run.manifest["source"]["path"]
    if source.is_file() and sha(source.read_bytes()) != run.manifest["source"]["sha"]:
        out.append(f"{rel(source)} changed since the run was archived")
    rows, kept = rows_of(conn, run.citekey), run.rows
    out += [f"{t} holds rows of the paper that the archive does not" for t in CONTENT
            if other_rows(rows.get(t, []), kept.get(t, []), RECHECKED.get(t, ()))]
    return out


@contextlib.contextmanager
def newlines_kept(paths: list[Path]):
    """Pages that another tool writes with this machine's line endings get their own back."""
    was = {p: newline_of(p.read_bytes()) for p in paths if p.is_file()}
    try:
        yield
    finally:
        for p, nl in was.items():
            data = p.read_bytes() if p.is_file() else b""
            if data and newline_of(data) != nl:
                p.write_bytes(data.replace(b"\r\n", b"\n").replace(b"\n", nl.encode()))


def step_pages(run: Run, conn) -> str:
    for e in run.edits():
        state, path = run.state(e), VAULT / e["path"]
        if state in ("changed", "gone"):
            raise Stopped(f"{e['path']} {'is gone' if state == 'gone' else 'changed while the removal ran'}")
        if state == "before":
            path.write_bytes(composed(load(run.folder / "new" / e["path"]), load(path)))
    how = [e["how"] for e in run.edits()]
    return f"{count(how.count('edited'), 'page')} replaced" + (f"; taken out of `sources` on {count(how.count('sources'), 'more page')}" if "sources" in how else "")


def step_links(run: Run, conn) -> str:
    with conn:
        members = conn.execute("DELETE FROM topic_members WHERE citekey = ?", (run.citekey,)).rowcount
        links = conn.execute("DELETE FROM finding_links WHERE citekey_a = ? OR citekey_b = ?", (run.citekey, run.citekey)).rowcount
    n = compile_tables(run, conn)
    # The pages' earlier integration output predates the removal: published again, it would bring the paper back.
    out, names = topics.WORK / "out", {e["page"] for e in run.manifest["pages"] if e["how"] != "hub"}
    for f in sorted(out.iterdir()) if out.is_dir() else []:
        if f.is_file() and f.name.split(".", 1)[0] in names:
            (run.folder / "topics-out").mkdir(exist_ok=True)
            shutil.move(str(f), str(run.folder / "topics-out" / f.name))
    return f"{count(members, 'topic membership')} and {count(links, 'finding link')} dropped; {count(n, 'evidence table')} compiled"


def compile_tables(run: Run, conn) -> int:
    allp = topics.pages()
    names = [n for n in run.manifest["tables"] if n in allp and allp[n]["type"] in topics.TOPIC_TYPES]
    if names:  # (no names would compile every page)
        with newlines_kept([allp[n]["path"] for n in names]):
            topics.cmd_compile(conn, names, index=False)
    return len(names)


def step_rows(run: Run, conn) -> str:
    if not set(INDEX_ROWS) <= tables(conn):  # (nothing has been indexed in this wiki yet)
        with conn:
            return f"{count(build.drop_claims(conn, run.citekey), 'claim')} dropped"
    run.mark(passage_ids=sorted(set(run.passage_ids) | {r[0] for r in conn.execute("SELECT id FROM passages WHERE citekey = ?", (run.citekey,))}))
    row = conn.execute("SELECT version FROM papers WHERE citekey = ?", (run.citekey,)).fetchone()
    edges = conn.execute("UPDATE refs SET target = NULL WHERE target = ? AND citekey != ?", (run.citekey, run.citekey)).rowcount
    build.remove_paper(conn, run.citekey, (row["version"] if row else "") or "published", "taken out of the wiki")  # (commits the edges with it)
    return f"{count(edges, 'citation edge')} from other papers cleared"


def step_source(run: Run, conn) -> str:
    source = VAULT / run.manifest["source"]["path"]
    if source.is_file():
        if sha(source.read_bytes()) != run.manifest["source"]["sha"]:
            raise Stopped(f"{rel(source)} changed while the removal ran")
        source.unlink()
    said = f"{rel(source)} archived"
    if CHECKLIST.is_file():
        data = CHECKLIST.read_bytes()
        page = Page(data)
        text, rows, unlinked = checklist_without(page.text, run.citekey)
        if text != page.text:
            run.was(rel(CHECKLIST)).write_bytes(data)  # as it is now: others may have changed it since the archive
            new = Page(page.encode(text)).with_field("updated", time.strftime("%Y-%m-%d"))
            run.mark(checklist={"rows": rows, "unlinked": unlinked, "sha": sha(new.encode(new.text))})
            CHECKLIST.write_bytes(new.encode(new.text))
            said += f"; {count(len(rows), 'row')} out of {rel(CHECKLIST)}" + (f", {count(len(unlinked), 'other line')} unlinked" if unlinked else "")
    return said


def step_finish(run: Run, conn) -> str:
    compile_tables(run, conn)
    regenerate(conn, {e["page"]: e["summary"] for e in run.edits() if e["summary"]})
    run.mark(index=sha(topics.INDEX.read_bytes()) if topics.INDEX.is_file() else "")
    topics.reindex([run.citekey])  # alone: a page that is gone is dropped from the search without a model
    reindex_pages(run, conn)
    behind = linked_in_search(run.citekey, conn)
    return f"hubs and index.md made again; the wiki's search index {'still links to it (run litwik wikiindex)' if behind else 'is up to date'}"


STEPS = {"pages": step_pages, "links": step_links, "rows": step_rows, "source": step_source, "finish": step_finish}
WHAT = {"pages": "the pages that cite it, edited, replace the wiki's", "links": "its topic memberships and finding links are dropped, the evidence tables compiled",
        "rows": "its claims, general findings and index rows are dropped", "source": "its source page is archived, its PDF-checklist row removed",
        "finish": "hubs, index.md and search brought up to date, and what is left looked at"}


def reindex_pages(run: Run, conn) -> None:
    """The pages the run changed, and any other whose sections in the wiki's search index still link to the paper."""
    names = {e["page"] for e in run.manifest["pages"] if e["how"] != "hub"} | ({CHECKLIST.stem} if run.progress.get("checklist") else set())
    topics.reindex(sorted((names | linked_in_search(run.citekey, conn)) - {"index", run.citekey}))


def linked_in_search(citekey: str, conn) -> set[str]:
    """The other wiki pages whose sections in the wiki's search index link to the paper."""
    if "wiki_sections" not in tables(conn):
        return set()
    find = Finder(citekey, source_names())
    return {r[0] for r in conn.execute("SELECT page, text FROM wiki_sections WHERE page != ? AND text LIKE ?", (citekey, f"%{citekey}%"))
            if "link" in find.hits(r[1])}


def regenerate(conn, summaries: dict[str, str]) -> None:
    """The hubs and index.md. topics.cmd_index keeps each one-line summary index.md already has, so a line that was a
    page's own summary (summaries: each edited page's, as it was before) follows the page; one written by hand stays."""
    allp = topics.pages()
    with newlines_kept([p["path"] for p in allp.values() if p["type"] == "hub"] + [topics.INDEX]):
        if topics.INDEX.is_file() and summaries:
            page = load(topics.INDEX)
            text = page.text
            for name, was in summaries.items():
                if name in allp:
                    text = text.replace(f"- [[{name}]]: {was}\n", f"- [[{name}]]: {topics._summary(allp[name])}\n")
            if text != page.text:
                topics.INDEX.write_bytes(page.encode(text))
        topics.cmd_index(conn)


def leftovers(run: Run, conn) -> list[tuple[str, str]]:
    """Every place a trace of the paper could be left, read only: (place, what is there; '' when nothing)."""
    citekey, out, have = run.citekey, [], tables(conn)
    n = lambda sql, *args: conn.execute(sql, args).fetchone()[0]  # noqa: E731
    add = lambda place, found: out.append((place, found))  # noqa: E731
    find = Finder(citekey, source_names())
    files = [p for p in [*sorted(topics.WIKI_DIR.rglob("*.md")), topics.INDEX] if p.is_file()]
    add("source page", "still there" if (SOURCES / f"{citekey}.md").exists() else "")
    add("links on wiki pages and in index.md", ", ".join(rel(p) for p in files if find.hits(p.read_bytes().decode("utf-8", "replace")) & {"link", "figure"}))
    add("`sources` lists", ", ".join(rel(p) for p in files if citekey in items(load(p).fm.get("sources", ""))))
    for table in sorted(have - KEPT_TABLES):
        for col in ("citekey", "citekey_a", "citekey_b"):
            if col in columns(conn, table):
                k = n(f'SELECT count(*) FROM "{table}" WHERE "{col}" = ?', citekey)
                add(table if col == "citekey" else f"{table} ({col[-1]})", count(k, "row") if k else "")
    if "refs" in have:
        k = n("SELECT count(*) FROM refs WHERE target = ?", citekey)
        add("citation edges to it", count(k, "row") if k else "")
    if {"claim_relations", "claims"} <= have:
        k = sum(n("SELECT count(*) FROM claim_relations WHERE (claim_a = ?1 OR claim_b = ?1) AND NOT EXISTS (SELECT 1 FROM claims WHERE id = ?1)", r["id"])
                for r in run.rows.get("claims", []))
        add("claim_relations", count(k, "row") if k else "")
    ids = [i for i in run.passage_ids if not n("SELECT count(*) FROM passages WHERE id = ?", i)]  # (an id may be another paper's by now)
    k = vectors(conn, ids)
    add("embeddings of its passages", count(k, "vector") if k else "")
    if "passages_fts_docsize" in have:
        k = sum(n("SELECT count(*) FROM passages_fts_docsize WHERE id = ?", i) for i in ids)
        add("full-text entries of its passages", count(k, "entry", "entries") if k else "")
    if "wiki_sections" in have:
        k = n("SELECT count(*) FROM wiki_sections WHERE page = ?", citekey) + n("SELECT count(*) FROM wiki_pages WHERE page = ?", citekey)
        add("its page in the wiki's search index", f"{count(k, 'row')} (litwik wikiindex)" if k else "")
        held = sorted(linked_in_search(citekey, conn))
        add("links in the wiki's search index", f"{', '.join(held)} (litwik wikiindex)" if held else "")
    return out


def decision_file(run: Run, conn, decision: str) -> Path | None:
    """A decisions file for `litwik discover import` that records the work's exclusion, or its inclusion again."""
    record = record_of(conn, run.citekey)
    if record is None:
        return None
    why = run.manifest["reason"] if decision == "exclude" else f"put back in the wiki. It had been taken out for this reason: {run.manifest['reason']}"
    path = run.folder / f"decision-{decision}.jsonl"
    path.write_text(dumps({"openalex": record["openalex"], "decision": decision, "reason": why if why.lower().startswith("full text") else f"Full text: {why}",
                           "screened_by": "fulltext"}) + "\n", encoding="utf-8", newline="\n")
    return path


def cmd_apply(citekey: str, reason: str, dry_run: bool = False, force: bool = False, stop_after: str = "") -> int:
    """stop_after (tests): stop once this step is done, as a run that was cut short would."""
    run, plan = unfinished(citekey), read_plan(citekey)
    if not reason.strip() or (run is None and plan is None):
        print(f"{citekey}: " + ("no plan (run plan first)" if reason.strip() else "a removal needs its reason (--reason), which is recorded with the exclusion"))
        return 1
    conn = read_only() if dry_run else writable()
    try:
        problems = still_as_archived(run, conn) if run else refusals(plan, conn, force)
        if problems:
            print(f"{citekey}: apply refused, nothing changed ({count(len(problems), 'problem')}):")
            for x in problems:
                print(f"  - {x}")
            if run:
                print(f"  The run {run.folder} had stopped after {run.last()}. Undo it, then plan again.")
            return 1
        if dry_run:
            print(f"{citekey}: dry run, nothing written. " + (f"It would go on with the run {run.folder.name}, which stopped after {run.last()}:" if run else
                                                              "It would archive all that follows, then:"))
            for i, step in enumerate(STEPS, 1):
                if not (run and run.done(step)):
                    print(f"  {i} {step}: {WHAT[step]}")
            if not run:
                print_plan(plan)
            return 0
        passed = [e["page"] for e in plan["pages"] if review_of(citekey, e["page"]) is not True] if not run else []
        if passed:  # (refused above, unless forced)
            print(f"{citekey}: note: --force: no blind check has approved {', '.join(passed)}")
        if run:
            print(f"{citekey}: going on with the run {run.folder.name}, which stopped after {run.last()}")
        else:
            run = archive(plan, conn, reason.strip())
            print(f"{citekey}: archived in {run.folder} ({count(sum(p.is_file() for p in (run.folder / 'files').rglob('*')), 'file')}, "
                  f"{count(sum(v for t, v in run.manifest['rows'].items() if t != 'embeddings'), 'row')})")
            if stop_after == "archive":
                return 2
        for i, (step, do) in enumerate(STEPS.items(), 1):
            if not run.done(step):
                said = do(run, conn)
                run.mark(step)
                print(f"  {i}/{len(STEPS)} {step}: {said}")
            if stop_after == step:
                return 2
        return conclude(run, conn)
    except Stopped as exc:
        print(f"{citekey}: stopped after {run.last() if run else 'the checks'}: {exc}. Undo the run, then plan again." if run else f"{citekey}: refused: {exc}")
        return 1
    except Exception as exc:
        if run is not None:
            print(f"{citekey}: stopped by an error after {run.last()} ({exc.__class__.__name__}: {exc}). Run apply again to go on, or undo.")
        raise
    finally:
        conn.close()


def conclude(run: Run, conn) -> int:
    """Look for what is left of the paper, and say what remains to be done by others."""
    places = leftovers(run, conn)
    left = [f"{where}: {what}" for where, what in places if what]
    print(f"Looked for what is left of it in {len(places)} places ({'; '.join(where for where, _ in places)}): {'STILL THERE:' if left else 'nothing found.'}")
    for x in left:
        print(f"  - {x}")
    run.mark(finished=now(), left=left)
    surname = re.split(r"\s+(?:et al\.?|&)|\s+\d{4}", run.manifest["paper"]["cite"])[0].strip()
    text = load(topics.INDEX).text if topics.INDEX.is_file() else ""
    for e in run.edits():
        for line in re.findall(rf"(?m)^- \[\[{re.escape(e['page'])}\]\]:.*$", text):
            if surname and re.search(rf"(?<!\w){re.escape(surname)}(?!\w)", line):
                print(f"  look at this line of index.md, which names {surname}: {short(line, 160)}")
    path = decision_file(run, conn, "exclude")
    print("Left to do:")
    print(f"  1. the exclusion (the record is included until then): litwik discover import \"{path}\"" if path else
          "  1. the exclusion: no candidates row carries this citekey, so there is no record to exclude (litwik status sync, or discover seed)")
    print("  2. litwik status sync, then litwik lint")
    print("  3. the log entry and the digest: the reason, the pages changed, and the archive")
    print(f"To put it back: {command()} undo {run.citekey}")
    return 1 if left else 0


# ----------------------------------------------------------------------------------------------------------------- undo
def insert(conn, table: str, row: dict) -> int:
    """Put a deleted row back under its own id, or under a new one when another row has been given that id since."""
    cols = [c for c in row if c in columns(conn, table)]
    if "id" in cols and conn.execute(f'SELECT 1 FROM "{table}" WHERE id = ?', (row["id"],)).fetchone():
        cols.remove("id")
    return conn.execute(f'INSERT INTO "{table}" ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})', [row[c] for c in cols]).lastrowid


def restore_rows(run: Run, conn) -> list[str]:
    """Put back the paper's claims, general findings, finding links, memberships and the citation edges to it, in one
    transaction; what is there as it was stays. A link to another paper's finding that is gone, or is another one by now,
    is left out and named. Returns what there is to say."""
    rows, said, allp, new_id = run.rows, [], topics.pages(), {}
    present = rows_of(conn, run.citekey)
    with conn:
        for table, word in (("claims", "claim"), ("general_findings", "general finding")):
            if present.get(table) == rows.get(table):
                continue  # (a run that stopped before its third step never dropped them)
            conn.execute(f"DELETE FROM {table} WHERE citekey = ?", (run.citekey,))  # there, but checked again since by litwik build
            ids = [(r["id"], insert(conn, table, r)) for r in rows.get(table, [])]
            new_id |= dict(ids) if table == "claims" else {}
            said.append(count(len(ids), word))
        for r in rows.get("claim_relations", []):
            r = r | {c: new_id.get(r[c], r[c]) for c in ("claim_a", "claim_b")}
            if not conn.execute("SELECT 1 FROM claim_relations WHERE claim_a = ? AND claim_b = ? AND relation IS ?", (r["claim_a"], r["claim_b"], r["relation"])).fetchone():
                insert(conn, "claim_relations", r)
        n, lost = 0, set()
        for r in rows.get("finding_links", []):
            pair = (r["citekey_a"], r["gid_a"], r["citekey_b"], r["gid_b"])
            if conn.execute("SELECT 1 FROM finding_links WHERE citekey_a = ? AND gid_a = ? AND citekey_b = ? AND gid_b = ?", pair).fetchone():
                continue
            other = pair[2:] if pair[0] == run.citekey else pair[:2]
            found = conn.execute("SELECT statement FROM general_findings WHERE citekey = ? AND gid = ?", other).fetchone()
            if found is None or found[0] != run.manifest["other_findings"].get(" ".join(other), found[0]):
                lost.add(" ".join(other))
                continue
            insert(conn, "finding_links", r)
            n += 1
        said.append(count(n, "finding link"))
        if lost:
            said.append(f"links left out, because the other paper's finding is gone or is another one now: {', '.join(sorted(lost)[:6])}"
                        f"{' and more' if len(lost) > 6 else ''} (litwik findings candidates {run.citekey} pairs it again)")
        n, gone = 0, set()
        for r in rows.get("topic_members", []):
            if allp.get(r["page"], {}).get("type") in topics.TOPIC_TYPES:
                n += conn.execute("INSERT OR IGNORE INTO topic_members (page, citekey, gid, note, created) VALUES (?, ?, ?, ?, ?)",
                                  (r["page"], r["citekey"], r["gid"], r["note"], r["created"])).rowcount
            else:
                gone.add(r["page"])
        said.append(count(n, "topic membership"))
        if gone:
            said.append(f"no memberships on pages that are gone: {', '.join(sorted(gone))} (litwik topics route {run.citekey})")
        for r in rows.get("refs_to_it", []):
            conn.execute("UPDATE refs SET target = ? WHERE citekey = ? AND ref_id = ? AND target IS NULL", (run.citekey, r["citekey"], r["ref_id"]))
    return said


def rebuild(citekey: str) -> tuple[bool, str]:
    """`litwik build <citekey>` in its own process: the paper's passages, references and embeddings, made again from raw/.
    Returns whether it worked, and the last line it printed."""
    r = subprocess.run([sys.executable, "-X", "utf8", "-m", "litwik", "build", citekey], cwd=VAULT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env={**os.environ, "LITWIK_WIKI": str(WIKI.config_path)})
    said = [x for x in (r.stdout + r.stderr).splitlines() if x.strip()]
    return r.returncode == 0, said[-1] if said else ""


def restore_checklist(run: Run) -> list[str]:
    had = run.progress.get("checklist")
    if not had or not CHECKLIST.is_file():
        return []
    data, old = CHECKLIST.read_bytes(), run.was(rel(CHECKLIST)).read_bytes()
    if data == old:
        return []
    if sha(data) == had["sha"]:
        CHECKLIST.write_bytes(old)
        return [f"{count(len(had['rows']), 'row')} back on {rel(CHECKLIST)}"]
    page = Page(data)
    text, lost = checklist_with(page.text, Page(old).text, had["rows"], had["unlinked"])
    if text != page.text:
        CHECKLIST.write_bytes(page.encode(text))
    return [f"{count(len(had['rows']) - len(lost), 'row')} back on {rel(CHECKLIST)}, which has changed since"] + [
        f"no place left on {rel(CHECKLIST)} for: {x}" for x in lost]


def as_archived(old: bytes, path: Path) -> bytes:
    """An archived page as it goes back: its own text, with the generated regions that the page in the wiki has now (they may
    have been made again since, for other papers; those that held this one are made again after it is back)."""
    with contextlib.suppress(Stopped):
        return composed(Page(old), load(path)) if path.is_file() else old
    return old


def cmd_undo(citekey: str, dry_run: bool = False, force: bool = False, keep_changed: bool = False, no_build: bool = False) -> int:
    run = next((r for r in reversed(runs(citekey)) if not r.progress.get("undone")), None)
    if run is None:
        print(f"{citekey}: no removal to undo")
        return 1
    conn = read_only() if dry_run else writable()
    try:
        source, kept = VAULT / run.manifest["source"]["path"], run.was(run.manifest["source"]["path"]).read_bytes()
        rows, changed, problems = rows_of(conn, citekey), [e for e in run.edits() if run.state(e) in ("changed", "gone")], []
        if source.is_file() and source.read_bytes() != kept:
            problems.append(f"{rel(source)} is there, and is not the page that was archived: the paper has come back another way")
        problems += [f"{t} holds rows of the paper that are not the archived ones: it has been read again"
                     for t, but in RECHECKED.items() if other_rows(rows.get(t, []), run.rows.get(t, []), but)]
        if changed and not (force or keep_changed):
            problems.append(f"pages changed since the removal: {', '.join(e['page'] for e in changed)}. --keep-changed leaves them as they are and restores "
                            "the rest; --force puts the archived pages back over them (the present ones are kept in the archive)")
        if problems:
            print(f"{citekey}: undo refused, nothing changed ({count(len(problems), 'problem')}):")
            for x in problems:
                print(f"  - {x}")
            return 1
        if dry_run:
            print(f"{citekey}: dry run, nothing written. It would undo the run {run.folder.name}, whose last step was {run.last()}"
                  + (f", and leave as they are: {', '.join(e['page'] for e in changed)}" if changed and keep_changed else ""))
            return 0
        print(f"{citekey}: undoing the run {run.folder.name}, whose last step was {run.last()}")
        allp = topics.pages()
        summaries = {e["page"]: topics._summary(allp[e["page"]]) for e in run.edits() if e["summary"] and e["page"] in allp}  # as they are now
        whole_index = topics.INDEX.is_file() and sha(topics.INDEX.read_bytes()) == run.progress.get("index")
        if not source.is_file():
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(kept)
        back, safe = 0, run.folder / f"before-undo-{time.strftime('%Y%m%d-%H%M%S')}"
        for e in run.edits():  # (a page whose tables alone the run changed is compiled, or listed, again below)
            path, state = VAULT / e["path"], run.state(e)
            if state in ("changed", "gone"):
                if keep_changed:
                    continue
                if state == "gone" and e["page"] in allp:
                    print(f"  {e['path']} is not put back: another page of that name is at {rel(allp[e['page']]['path'])} now")
                    continue
                if state == "changed":
                    (safe / e["path"]).parent.mkdir(parents=True, exist_ok=True)
                    (safe / e["path"]).write_bytes(path.read_bytes())
            data = as_archived(run.was(e["path"]).read_bytes(), path)
            if not path.is_file() or path.read_bytes() != data:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                back += 1
        print(f"  its source page, and {count(back, 'page')} edited without it, are as they were" + (f"; the changed ones are in {safe}" if safe.is_dir() else ""))
        if whole_index:
            topics.INDEX.write_bytes(run.was(rel(topics.INDEX)).read_bytes())
        held = run.folder / "topics-out"
        for f in sorted(held.iterdir()) if held.is_dir() else []:
            if not (topics.WORK / "out" / f.name).exists():
                shutil.move(str(f), str(topics.WORK / "out" / f.name))
        for x in restore_checklist(run):
            print(f"  {x}")
        built = True
        if run.manifest["rows"].get("papers") and not conn.execute("SELECT 1 FROM papers WHERE citekey = ?", (citekey,)).fetchone():
            if no_build:
                print(f"  not indexed: run litwik build {citekey}")
            else:  # before the claims are back: build checks a paper's claims again, by the rules of today
                built, said = rebuild(citekey)
                print(f"  index rows {'made again' if built else 'NOT made again'} by litwik build {citekey}: {said}")
        for x in restore_rows(run, conn):
            print(f"  back: {x}" if x[0].isdigit() else f"  {x}")
        compile_tables(run, conn)
        regenerate(conn, {} if whole_index else summaries)
        topics.reindex([citekey])
        reindex_pages(run, conn)
        if built:  # litwik build ran before the findings were back: the paper index, the search's first stage, has none of them yet
            paperindex.refresh([citekey])
        if not built:
            print(f"  All but the index is back. Run litwik build {citekey}, then undo again.")
            return 1
        run.mark(undone=now())
        if changed and keep_changed:
            print(f"  left as they are: {', '.join(e['page'] for e in changed)}. What they said of the paper is on the archived pages ({run.folder / 'files'})")
        record = record_of(conn, citekey)
        if record and record["decision"] == "exclude":
            print(f"Left to do: the record is excluded. litwik discover import \"{decision_file(run, conn, 'include')}\", then litwik status sync.")
        else:
            print("Left to do: litwik status sync, then litwik lint.")
        return 0
    finally:
        conn.close()


# --------------------------------------------------------------------------------------------------------------- status
def cmd_status(citekeys: list[str]) -> int:
    """One line per paper. Exit code 1 while a removal is half done."""
    keys = citekeys or (sorted(p.name for p in WORK.iterdir() if p.is_dir() and p.name not in ("scratch", "sets", "done")) if WORK.is_dir() else [])
    conn = read_only() if DB_PATH.is_file() else None
    half = 0
    for key in keys:
        plan, mine = read_plan(key), runs(key)
        last, record = (mine[-1] if mine else None), (record_of(conn, key) if conn else None)
        undone = last.progress["undone"] if last else ""
        if last and not undone and last.progress["finished"] and (SOURCES / f"{key}.md").is_file():
            state = f"removed {last.progress['finished']}, and back since with a new source page; archive {last.folder}"
        elif last and not undone and last.progress["finished"]:
            state = (f"removed {last.progress['finished']}; the exclusion is {'recorded' if record and record['decision'] == 'exclude' else 'NOT recorded'}"
                     + (f"; left behind: {'; '.join(last.progress['left'])}" if last.progress.get("left") else "") + f"; archive {last.folder}")
        elif last and not undone:
            half += 1
            todo = next((s for s in STEPS if not last.done(s)), "finish")
            state = f"HALF DONE: stopped after {last.last()}, before {todo} ({WHAT[todo]}). Run apply again to go on, or undo; archive {last.folder}"
        elif plan:
            edited = sum((WORK / key / "out" / f"{e['page']}.md").is_file() for e in plan["pages"])
            state = f"planned {plan['made']}; {edited} of {count(len(plan['pages']), 'page')} edited" + (f"; an earlier removal was undone {undone}" if undone else "")
        else:
            state = "not planned"
        print(f"{key}: {state}")
    if conn:
        conn.close()
    if not keys:
        print("no removal has been planned")
    return 1 if half else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litwik removal", description="Take an ingested paper out of the wiki, so that its exclusion can be recorded.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="what rests on the paper, and the remove-paper workflow's args (writes under <kb dir>/removal only)")
    p.add_argument("citekey")
    p.add_argument("--reason", default="", help="why it is out of scope (the editors and the digest see it)")
    p = sub.add_parser("check", help="the edited pages: the paper is gone from them, and nothing else is")
    p.add_argument("citekey")
    p.add_argument("--pages", nargs="+", help="these pages only")
    p = sub.add_parser("apply", help="archive everything, then take the paper out of the wiki (goes on with a run that stopped)")
    p.add_argument("citekey")
    p.add_argument("--reason", required=True, help="why it is out of scope: recorded with the exclusion")
    p.add_argument("--dry-run", action="store_true", help="say what would happen, and write nothing")
    p.add_argument("--force", action="store_true", help="pass over a human-reviewed page, a page no blind check approved, an unpublished integration or a "
                                                        "work without a candidates record")
    p = sub.add_parser("undo", help="put the paper back from the latest archive")
    p.add_argument("citekey")
    p.add_argument("--dry-run", action="store_true", help="say what would happen, and write nothing")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--force", action="store_true", help="put archived pages back over pages that changed since (the present ones are kept in the archive)")
    g.add_argument("--keep-changed", action="store_true", help="leave pages that changed since as they are")
    p.add_argument("--no-build", action="store_true", help="leave the index rows to a later `litwik build <citekey>`")
    p = sub.add_parser("status", help="removals planned, half done, carried out or undone")
    p.add_argument("citekeys", nargs="*")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for key in args.citekeys if args.cmd == "status" else [args.citekey]:
        if not CITEKEY.fullmatch(key):
            print(f"'{key}' is not a citekey")
            return 2
    if args.cmd == "plan":
        return cmd_plan(args.citekey, args.reason.strip())
    if args.cmd == "check":
        return cmd_check(args.citekey, args.pages)
    if args.cmd == "apply":
        return cmd_apply(args.citekey, args.reason, args.dry_run, args.force)
    if args.cmd == "undo":
        return cmd_undo(args.citekey, args.dry_run, args.force, args.keep_changed, args.no_build)
    return cmd_status(args.citekeys)


if __name__ == "__main__":
    sys.exit(main())

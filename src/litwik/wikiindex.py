"""Wiki pages in the knowledge-base search, by section.

Usage:
  litwik wikiindex [PAGE ...] [--all] [--no-embed | --embed no]
  python -m litwik.wikiindex ...        (the same, where the tool is not registered in the CLI)

Every page under wiki/ is split at its headings, and each section becomes one entry that search.py can find
beside the papers' passages: full-text (FTS5) and, unless --no-embed, an embedding from the wiki's embedding
model. Long sections are cut into windows of about the size of a paper's passages. index.md is a catalogue, not a
page, and is not indexed.

  ID       wiki:<page>#<section-slug>   later windows of a long section: #<slug>.2, #<slug>.3
           the text before a page's first sub-heading is #top
  carries  the page's frontmatter `type` and `title`, and the section's heading path
  skips    text between <!-- litwik:generated start --> and <!-- litwik:generated end --> (tables a tool compiles);
           the start marker may name its block, as in <!-- litwik:generated start: findings -->

Only pages whose content changed since they were last indexed are done again (a hash of the page with generated
blocks removed), and pages that are gone are dropped; --all does every page again. Page names given as arguments
limit the run to those pages.

The entries live in tables of their own (wiki_pages, wiki_sections, wiki_fts, wiki_vec), so rebuilding papers
never touches them, and the paper-level lookups never see them. Wiki text is the wiki's own synthesis: a hit from
this layer is labelled as such and is never offered as a citation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time

WINDOW = 300  # words in one entry; a paper's passages are cut at about this size too (parse.py)
# a start marker may name its block: <!-- litwik:generated start: findings -->
GENERATED = re.compile(r"<!--\s*litwik:generated start(?::\s*[\w-]+)?\s*-->.*?<!--\s*litwik:generated end\s*-->", re.S)
FRONT = re.compile(r"\A---\n(.*?)\n---\n?", re.S)
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS wiki_pages (page TEXT PRIMARY KEY, path TEXT, type TEXT, title TEXT, hash TEXT, sections INTEGER, indexed TEXT);
CREATE TABLE IF NOT EXISTS wiki_sections (
  id INTEGER PRIMARY KEY, pid TEXT UNIQUE, page TEXT, type TEXT, title TEXT, section TEXT, text TEXT, plain TEXT, ord INTEGER);
CREATE INDEX IF NOT EXISTS wiki_sections_page ON wiki_sections(page);
CREATE VIRTUAL TABLE IF NOT EXISTS wiki_fts USING fts5(plain, section, title, tokenize='porter unicode61');
"""


def plain(text: str) -> str:
    """Markdown as words: what is searched and embedded. Links keep their visible text; embeds, comments and
    markup go."""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"!\[\[[^\]]*\]\]", " ", text)  # an embedded figure
    text = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", text)  # [[page|shown]]
    text = re.sub(r"\[\[([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [shown](address)
    text = re.sub(r"^\s*>\s*\[!\w+\]\s*", "", text, flags=re.M)  # a callout's marker; its title stays
    text = re.sub(r"^\s*>\s?", "", text, flags=re.M)
    text = re.sub(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$", " ", text, flags=re.M)  # a table's rule
    text = text.replace("|", " ").replace("\\", " ")
    text = re.sub(r"(\*\*|__|\*|`|~~)", "", text)
    return " ".join(text.split())


def slug(heading: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", plain(heading).lower()).strip("-")[:60] or "section"


def front(text: str) -> tuple[dict, str]:
    """A page's frontmatter (top-level `key: value` pairs, as raw strings) and the rest of the page."""
    m = FRONT.match(text)
    if not m:
        return {}, text
    fields = {}
    for line in m.group(1).splitlines():
        pair = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
        if pair:
            fields[pair.group(1)] = pair.group(2).strip().strip('"').strip("'")
    return fields, text[m.end():]


def sections(body: str) -> list[tuple[str, str, str]]:
    """A page's body as (slug, heading path, text) for each heading's own text, in order. The page's title
    heading and whatever comes before the first sub-heading are 'top'. Headings inside code fences do not count;
    a section with no text of its own (only sub-headings) is left out."""
    out: list[tuple[str, str, list[str]]] = [("top", "", [])]
    path: list[tuple[int, str]] = []
    seen: dict[str, int] = {"top": 1}
    fenced = False
    for line in body.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        m = None if fenced else HEADING.match(line)
        if m is None:
            out[-1][2].append(line)
            continue
        level, title = len(m.group(1)), plain(m.group(2))
        if level == 1 and not any(t.strip() for _, _, lines in out for t in lines) and len(out) == 1:
            continue  # the page's own title line: its text is 'top'
        path = [(lv, t) for lv, t in path if lv < level] + [(level, title)]
        base = slug(title)
        seen[base] = seen.get(base, 0) + 1
        out.append((base if seen[base] == 1 else f"{base}-{seen[base]}", " > ".join(t for _, t in path), []))
    return [(s, label, "\n".join(lines).strip()) for s, label, lines in out if plain("\n".join(lines))]


def windows(text: str) -> list[str]:
    """A section's text in pieces of at most about WINDOW words, cut between lines so a table row or a list item
    stays whole. A single line longer than that is cut between words."""
    if len(text.split()) <= WINDOW + 50:
        return [text]
    out, current, count = [], [], 0
    for line in text.splitlines():
        words = line.split()
        while len(words) > WINDOW:  # one very long paragraph
            if current:
                out.append("\n".join(current))
                current, count = [], 0
            out.append(" ".join(words[:WINDOW]))
            words = words[WINDOW:]
            line = " ".join(words)
        if count and count + len(words) > WINDOW:
            out.append("\n".join(current))
            current, count = [], 0
        current.append(line)
        count += len(words)
    if plain("\n".join(current)):
        out.append("\n".join(current))
    return [w.strip() for w in out if plain(w)]


def entries(page: str, text: str) -> tuple[dict, str, list[dict]]:
    """One page as its frontmatter, the hash that says whether it changed, and its entries."""
    fields, body = front(text.replace("\r\n", "\n"))
    body = GENERATED.sub("\n", body)
    kind, title = fields.get("type", "") or "page", fields.get("title", "") or page
    digest = hashlib.sha1(json.dumps([kind, title, body]).encode("utf-8")).hexdigest()
    out = []
    for name, label, own in sections(body):
        for n, piece in enumerate(windows(own), 1):
            out.append({"pid": f"wiki:{page}#{name}" + (f".{n}" if n > 1 else ""), "section": label, "text": piece, "plain": plain(piece)})
    return {"type": kind, "title": title}, digest, out


def embed_text(title: str, kind: str, row: dict) -> str:
    head = f"{title} ({kind} page)"
    return f"{head}. {row['section']}: {row['plain']}" if row["section"] else f"{head}: {row['plain']}"


def _drop(conn, page: str) -> None:
    ids = [r[0] for r in conn.execute("SELECT id FROM wiki_sections WHERE page = ?", (page,))]
    for rid in ids:
        conn.execute("DELETE FROM wiki_fts WHERE rowid = ?", (rid,))
        if _has(conn, "wiki_vec"):
            conn.execute("DELETE FROM wiki_vec WHERE rowid = ?", (rid,))
    conn.execute("DELETE FROM wiki_sections WHERE page = ?", (page,))
    conn.execute("DELETE FROM wiki_pages WHERE page = ?", (page,))


def _has(conn, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone() is not None


def index(pages: list[str] | None = None, force: bool = False, embed: bool = True, conn=None) -> dict:
    """Bring the wiki layer of the active wiki's knowledge base up to date with its pages: {"pages": pages on
    disk, "indexed": pages done now, "unchanged", "removed", "sections": entries in all, "embedded": whether the
    entries carry embeddings}. `pages` limits the run to those page names; `force` does pages again whether or not
    they changed."""
    from .common import EMBED_DIM, EMBED_MODEL, VAULT, connect

    conn = conn or connect()
    conn.executescript(DDL)
    if not _has(conn, "papers"):  # a wiki with no paper built yet: give the other lookups their (empty) tables
        from . import build

        conn.executescript(build.SCHEMA)
        conn.execute("INSERT OR IGNORE INTO meta VALUES ('embed_model', 'none')")
    was = conn.execute("SELECT value FROM meta WHERE key = 'wiki_embed_model'").fetchone()
    model_now = EMBED_MODEL if embed else "none"
    if was is None or was[0] != model_now:  # another model, or embeddings switched on or off: every entry again
        if _has(conn, "wiki_vec"):
            conn.execute("DROP TABLE wiki_vec")
        force, pages = True, None
    if embed:
        conn.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS wiki_vec USING vec0(embedding float[{EMBED_DIM}] distance_metric=cosine)")
    files = {p.stem: p for p in sorted((VAULT / "wiki").rglob("*.md"))}
    known = {r["page"]: r["hash"] for r in conn.execute("SELECT page, hash FROM wiki_pages")}
    wanted = set(pages) if pages else None
    todo, unchanged = [], 0
    for page, path in files.items():
        if wanted is not None and page not in wanted:
            continue
        fields, digest, rows = entries(page, path.read_text(encoding="utf-8-sig"))
        if not force and known.get(page) == digest:
            unchanged += 1
            continue
        todo.append((page, path, fields, digest, rows))
    removed = [page for page in known if page not in files and (wanted is None or page in wanted)]
    model = None
    if embed and any(rows for *_, rows in todo):
        from .search import embedder

        model = embedder(EMBED_MODEL)
    with conn:
        for page in removed:
            _drop(conn, page)
        for page, path, fields, digest, rows in todo:
            _drop(conn, page)
            vecs = model.encode([embed_text(fields["title"], fields["type"], r) for r in rows], batch_size=32, normalize_embeddings=True) if model and rows else []
            for n, row in enumerate(rows):
                cur = conn.execute("INSERT INTO wiki_sections (pid, page, type, title, section, text, plain, ord) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                   (row["pid"], page, fields["type"], fields["title"], row["section"], row["text"], row["plain"], n))
                conn.execute("INSERT INTO wiki_fts (rowid, plain, section, title) VALUES (?, ?, ?, ?)", (cur.lastrowid, row["plain"], row["section"], fields["title"]))
                if model:
                    conn.execute("INSERT INTO wiki_vec (rowid, embedding) VALUES (?, ?)", (cur.lastrowid, vecs[n].astype("float32").tobytes()))
            conn.execute("INSERT INTO wiki_pages VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (page, path.relative_to(VAULT).as_posix(), fields["type"], fields["title"], digest, len(rows), time.strftime("%Y-%m-%d %H:%M")))
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('wiki_embed_model', ?)", (model_now,))
    return {"pages": len(files), "indexed": len(todo), "unchanged": unchanged, "removed": len(removed),
            "sections": conn.execute("SELECT count(*) FROM wiki_sections").fetchone()[0], "embedded": embed}


def main() -> int:
    parser = argparse.ArgumentParser(description="Wiki pages in the knowledge-base search, by section: index what changed.")
    parser.add_argument("pages", nargs="*", help="page names (file names without .md); default: every page under wiki/")
    parser.add_argument("--all", action="store_true", help="index every page again, changed or not")
    parser.add_argument("--no-embed", action="store_true", help="full-text only, no embeddings (no model is loaded)")
    parser.add_argument("--embed", choices=["yes", "no"], default="yes", help="the same choice with a value: 'no' is --no-embed")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    done = index(args.pages or None, force=args.all, embed=not args.no_embed and args.embed == "yes")
    print(f"wikiindex: {done['indexed']} of {done['pages']} pages indexed ({done['unchanged']} unchanged, {done['removed']} removed); "
          f"{done['sections']} sections in the search{'' if done['embedded'] else ', full-text only'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
